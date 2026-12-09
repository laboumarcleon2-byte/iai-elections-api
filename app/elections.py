"""Règles du scrutin : tour en cours, statut, candidatures, dépouillement (§7, §8, §11)."""

import hashlib
import time
from datetime import UTC, datetime

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app.models import (
    Ballot,
    BallotChoice,
    Candidate,
    Election,
    ElectionRound,
    Position,
    RoundCandidate,
    RoundPosition,
    Student,
)
from app.schemas import (
    CandidateOut,
    CandidateVotes,
    ElectionOut,
    PositionOut,
    PositionResult,
    PublicElection,
    Results,
    RoundOut,
)


def now() -> datetime:
    return datetime.now(UTC)


def _aware(dt: datetime) -> datetime:
    """SQLite renvoie des dates sans fuseau : on les considère en UTC (heure du Togo, §17.5)."""
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def current_election(db: Session) -> Election | None:
    return db.scalars(select(Election).order_by(Election.year.desc(), Election.created_at.desc())).first()


def current_context(db: Session) -> tuple[Election | None, ElectionRound | None]:
    """Élection en cours et son dernier tour, en UNE requête (chemin du vote)."""
    row = db.execute(
        select(Election, ElectionRound)
        .outerjoin(ElectionRound, ElectionRound.election_id == Election.id)
        .order_by(Election.year.desc(), Election.created_at.desc(), ElectionRound.number.desc().nulls_last())
        .limit(1)
    ).first()
    return (row[0], row[1]) if row else (None, None)


def rounds_of(db: Session, election: Election) -> list[ElectionRound]:
    return list(db.scalars(select(ElectionRound).where(ElectionRound.election_id == election.id).order_by(ElectionRound.number)))


def current_round(db: Session, election: Election) -> ElectionRound | None:
    rounds = rounds_of(db, election)
    return rounds[-1] if rounds else None


def round_status(r: ElectionRound, at: datetime | None = None) -> str:
    if r.published_status:
        return "resultats_publies"
    if r.phase_override:
        return r.phase_override
    at = at or now()
    if at < _aware(r.opens_at):
        return "a_venir"
    if at > _aware(r.closes_at):
        return "cloture"
    return "ouvert"


def round_positions(db: Session, r: ElectionRound) -> list[Position]:
    return list(
        db.scalars(
            select(Position).join(RoundPosition, RoundPosition.position_id == Position.id).where(RoundPosition.round_id == r.id).order_by(Position.sort_order)
        )
    )


def round_candidates(db: Session, r: ElectionRound) -> list[Candidate]:
    """Candidatures actives des postes du tour ; au second tour, seulement les candidats qualifiés."""
    position_ids = select(RoundPosition.position_id).where(RoundPosition.round_id == r.id)
    query = select(Candidate).where(
        Candidate.election_id == r.election_id,
        Candidate.withdrawn.is_(False),
        Candidate.position_id.in_(position_ids),
    )
    qualified = select(RoundCandidate.candidate_id).where(RoundCandidate.round_id == r.id)
    # En une seule requête : s'il existe une liste de qualifiés pour ce tour, on s'y limite.
    query = query.where(or_(~exists(qualified), Candidate.id.in_(qualified)))
    return list(db.scalars(query.order_by(Candidate.last_name, Candidate.first_name)))


def position_out(p: Position) -> PositionOut:
    return PositionOut(id=p.id, title=p.title, description=p.description, order=p.sort_order)


def photo_path(c: Candidate) -> str | None:
    """Adresse de la photo, servie à part : l'empreinte change avec l'image, le navigateur la garde en cache."""
    if not c.photo_url:
        return None
    version = hashlib.sha256(c.photo_url.encode()).hexdigest()[:12]
    return f"/api/candidats/{c.id}/photo?v={version}"


def candidate_out(c: Candidate) -> CandidateOut:
    return CandidateOut(
        id=str(c.id),
        position_id=c.position_id,
        first_name=c.first_name,
        last_name=c.last_name,
        filiere=c.filiere,
        niveau=c.niveau,
        slogan=c.slogan,
        programme=list(c.programme or []),
        photo_url=photo_path(c),
    )


# Postes et candidats d'un tour, gardés en mémoire une fois le vote ouvert : à partir de là, candidatures,
# retraits et postes sont verrouillés, donc ces données ne peuvent plus changer. Évite des requêtes à
# chaque ouverture de bulletin quand des centaines d'étudiants votent en même temps.
CONTENT_TTL = 60.0
_content_cache: dict = {}


VICE_PREFIX = "vice-"


def principal_of(position_id: str) -> str | None:
    """Poste principal d'un poste adjoint : « vice-tresorier » → « tresorier ». None pour un poste principal."""
    return position_id.removeprefix(VICE_PREFIX) if position_id.startswith(VICE_PREFIX) else None


def _ballot_positions(positions: list[Position], candidates: list[CandidateOut]) -> list[PositionOut]:
    """Postes soumis au vote : ceux qui ont au moins un candidat.

    Un poste adjoint sans candidature (ex. vice-trésorier) est pourvu par le second du poste principal :
    la règle est annoncée aux électeurs sur le poste principal, s'il compte au moins deux candidats.
    """
    per_position: dict[str, int] = {}
    for c in candidates:
        per_position[c.position_id] = per_position.get(c.position_id, 0) + 1
    vacant = {p.id: p for p in positions if not per_position.get(p.id)}
    out = []
    for p in positions:
        if p.id in vacant:
            continue
        vice = vacant.get(VICE_PREFIX + p.id)
        note = None
        if vice and per_position[p.id] >= 2:
            note = (
                f"Aucune candidature au poste de {vice.title} : "
                f"le ou la second(e) à ce poste y sera désigné(e) automatiquement."
            )
        out.append(position_out(p).model_copy(update={"note": note}))
    return out


def round_content(db: Session, r: ElectionRound) -> tuple[list[PositionOut], list[CandidateOut]]:
    cacheable = round_status(r) != "a_venir"
    hit = _content_cache.get(r.id) if cacheable else None
    if hit and hit[0] > time.monotonic():
        return hit[1], hit[2]
    all_positions = round_positions(db, r)
    candidates = [candidate_out(c) for c in round_candidates(db, r)]
    positions = _ballot_positions(all_positions, candidates)
    if cacheable:
        _content_cache[r.id] = (time.monotonic() + CONTENT_TTL, positions, candidates)
    return positions, candidates


def public_election(db: Session, election: Election, r: ElectionRound) -> PublicElection:
    return PublicElection(
        election=ElectionOut(
            id=str(election.id),
            title=election.title,
            description=election.description,
            year=election.year,
            round=RoundOut(number=r.number, opens_at=_aware(r.opens_at), closes_at=_aware(r.closes_at), status=round_status(r)),
        ),
        positions=round_content(db, r)[0],
        candidates=round_content(db, r)[1],
    )


def registered_voters(db: Session) -> int:
    """Électeurs inscrits : tous les étudiants sauf les membres de la CEEI (§4.5)."""
    return db.scalar(select(func.count()).select_from(Student).where(Student.is_ceei_member.is_(False))) or 0


def round_registered(db: Session, r: ElectionRound) -> int:
    """Inscrits d'un tour : nombre figé à la publication s'il existe, sinon la liste actuelle."""
    return r.registered_count if r.registered_count is not None else registered_voters(db)


def count_votes(db: Session, r: ElectionRound) -> tuple[int, list[PositionResult]]:
    """Dépouillement agrégé d'un tour : ne lit que l'urne anonyme."""
    voters = db.scalar(select(func.count()).select_from(Ballot).where(Ballot.round_id == r.id)) or 0
    rows = db.execute(
        select(BallotChoice.position_id, BallotChoice.candidate_id, func.count())
        .join(Ballot, Ballot.id == BallotChoice.ballot_id)
        .where(Ballot.round_id == r.id)
        .group_by(BallotChoice.position_id, BallotChoice.candidate_id)
    ).all()
    counts = {(p, str(c) if c else None): n for p, c, n in rows}
    candidates = round_candidates(db, r)
    results = [
        PositionResult(
            position_id=p.id,
            candidates=[CandidateVotes(candidate_id=str(c.id), votes=counts.get((p.id, str(c.id)), 0)) for c in candidates if c.position_id == p.id],
            blank_votes=counts.get((p.id, None), 0),
        )
        for p in round_positions(db, r)
    ]
    return voters, results


def public_results(db: Session, election: Election, tour: int | None = None) -> Results:
    published = [r for r in rounds_of(db, election) if r.published_status]
    if not published:
        return Results(published=False)
    r = next((x for x in published if x.number == tour), published[-1])
    voters, positions = count_votes(db, r)
    return Results(
        published=True,
        round=r.number,
        published_rounds=[x.number for x in published],
        status=r.published_status,  # type: ignore[arg-type]
        registered=round_registered(db, r),
        voters=voters,
        valid_ballots=voters,
        positions=positions,
        positions_meta=[position_out(p) for p in round_positions(db, r)],
        candidates=[candidate_out(c) for c in round_candidates(db, r)],
    )
