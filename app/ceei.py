"""Logique de l'espace CEEI (cahier des charges §5, §6.3, §8, §10, §11).

Un seul administrateur gère la plateforme : chaque action sensible est confirmée par lui
et inscrite au journal d'audit.
"""

import base64
import binascii
import re
import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.elections import (
    _aware,
    candidate_out,
    count_votes,
    current_election,
    current_round,
    now,
    position_out,
    registered_voters,
    round_candidates,
    round_positions,
    round_registered,
    round_status,
    rounds_of,
)
from app.models import (
    AdminUser,
    AuditLog,
    Ballot,
    Candidate,
    Election,
    ElectionRound,
    Participation,
    Position,
    RoundCandidate,
    RoundPosition,
    ScoreSnapshot,
    Student,
    VotingToken,
)
from app.referentiel import is_valid_combo
from app.schemas import PositionResult
from app.schemas_ceei import (
    AdminCandidateOut,
    AuditEntryOut,
    CandidateIn,
    DashboardOut,
    ElectionAdminOut,
    GroupTurnoutOut,
    InvitationRowOut,
    PublishedOut,
    RoundDetailOut,
    RoundResultsOut,
    RoundSummaryOut,
    ScoresOut,
    SecondRoundNeedOut,
    InvitationsStatusOut,
    SendBatchOut,
    StudentPickOut,
)
from app.security import hash_voting_token, new_voting_token


class ActionError(Exception):
    """Refus métier, renvoyé au frontend sous forme de code (ex. « verrouille »)."""

    def __init__(self, code: str, status: int = 409):
        self.code, self.status = code, status


def name_of(admin: AdminUser) -> str:
    return f"{admin.first_name} {admin.last_name}"


def log(db: Session, actor: str, action: str, detail: str = "") -> None:
    db.add(AuditLog(actor=actor, action=action, detail=detail))


def _context(db: Session) -> tuple[Election, ElectionRound]:
    election = current_election(db)
    r = current_round(db, election) if election else None
    if not election or not r:
        raise ActionError("aucune_election", 404)
    return election, r


# ---------------------------------------------------------------- Tableau de bord et invitations


def dashboard(db: Session) -> DashboardOut:
    _, r = _context(db)
    eligible = registered_voters(db)
    active = select(VotingToken).where(VotingToken.round_id == r.id, VotingToken.revoked_at.is_(None)).subquery()
    by_status = dict(db.execute(select(active.c.email_status, func.count()).group_by(active.c.email_status)).all())
    voted = db.scalar(select(func.count()).select_from(Participation).where(Participation.round_id == r.id)) or 0
    ceei = db.scalar(select(func.count()).select_from(Student).where(Student.is_ceei_member.is_(True))) or 0
    return DashboardOut(
        eligible=eligible,
        invitations_sent=by_status.get("envoyee", 0),
        invitation_issues=by_status.get("rejetee", 0) + by_status.get("erreur", 0),
        voted=voted,
        not_voted=eligible - voted,
        ceei_members_excluded=ceei,
        by_group=turnout_by_group(db, r),
    )


def turnout_by_group(db: Session, r: ElectionRound) -> list[GroupTurnoutOut]:
    """Participation par filière et niveau, dans l'ordre du référentiel (TC L1, TC L2, GLSI L3, ASR L3).

    Seul le registre de participation est lu, jamais l'urne : les scores, eux, ne sont jamais ventilés (§10.2).
    """
    from app.referentiel import FILIERES

    voted_ids = select(Participation.student_id).where(Participation.round_id == r.id)
    rows = db.execute(
        select(Student.filiere, Student.niveau, func.count(), func.count().filter(Student.id.in_(voted_ids)))
        .where(Student.is_ceei_member.is_(False))
        .group_by(Student.filiere, Student.niveau)
    ).all()
    found = {(f, n): (e, v) for f, n, e, v in rows}
    return [
        GroupTurnoutOut(filiere=f, niveau=n, eligible=found.get((f, n), (0, 0))[0], voted=found.get((f, n), (0, 0))[1])
        for f, spec in FILIERES.items()
        for n in spec["niveaux"]
    ]


def invitations(db: Session) -> list[InvitationRowOut]:
    """Suivi des invitations du tour en cours. « hasVoted » dit seulement SI l'étudiant a voté."""
    _, r = _context(db)
    tokens = {
        t.student_id: t
        for t in db.scalars(select(VotingToken).where(VotingToken.round_id == r.id, VotingToken.revoked_at.is_(None)))
    }
    voted = set(db.scalars(select(Participation.student_id).where(Participation.round_id == r.id)))
    students = db.scalars(select(Student).where(Student.is_ceei_member.is_(False)).order_by(Student.last_name, Student.first_names))
    rows = []
    for s in students:
        t = tokens.get(s.id)
        rows.append(
            InvitationRowOut(
                student_id=str(s.id),
                last_name=s.last_name,
                first_names=s.first_names,
                email=s.email,
                filiere=s.filiere,
                niveau=s.niveau,
                email_status=t.email_status if t else "non_envoyee",  # type: ignore[arg-type]
                sent_at=_aware(t.sent_at) if t and t.sent_at else None,
                reissues=t.reissue_count if t else 0,
                has_voted=s.id in voted,
            )
        )
    return rows


def reissue(db: Session, admin: AdminUser, student_id: str, reason: str) -> str:
    """Réémission après vérification d'identité (§6.3) : révoque l'ancien jeton, en crée un nouveau.

    Renvoie le nouveau jeton en clair, à transmettre par e-mail (il n'est stocké qu'haché).
    """
    _, r = _context(db)
    try:
        sid = uuid.UUID(student_id)
    except ValueError:
        raise ActionError("introuvable", 404) from None
    student = db.get(Student, sid)
    if student is None or student.is_ceei_member:
        raise ActionError("introuvable", 404)
    if db.get(Participation, (r.id, sid)) is not None:
        raise ActionError("deja_vote", 409)  # la réémission ne doit jamais permettre un 2e vote
    old = db.scalar(select(VotingToken).where(VotingToken.round_id == r.id, VotingToken.student_id == sid, VotingToken.revoked_at.is_(None)))
    count = 0
    if old is not None:
        old.revoked_at = now()
        count = old.reissue_count
        db.flush()  # libère l'index « un seul jeton actif » avant d'insérer le nouveau
    token = new_voting_token()
    db.add(VotingToken(round_id=r.id, student_id=sid, token_hash=hash_voting_token(token), reissue_count=count + 1))
    log(
        db,
        name_of(admin),
        "Réémission d'invitation",
        f"Tour {r.number} : {student.first_names} {student.last_name}, identité vérifiée. Motif : {reason or 'non précisé'}. Ancien jeton révoqué.",
    )
    db.commit()
    return token


def audit(db: Session, limit: int = 500) -> list[AuditEntryOut]:
    return [
        AuditEntryOut(id=str(e.id), at=_aware(e.at), actor=e.actor, action=e.action, detail=e.detail)
        for e in db.scalars(select(AuditLog).order_by(AuditLog.at.desc()).limit(limit))
    ]


# ---------------------------------------------------------------- Scores en temps réel (§10.2)

INTERVAL_MINUTES = 15
THRESHOLD = 30


def scores(db: Session, at: datetime | None = None) -> ScoresOut:
    """Une seule photo des scores par quart d'heure, stockée en base et partagée par tous les serveurs."""
    _, r = _context(db)
    at = at or now()
    start = at.replace(minute=at.minute - at.minute % INTERVAL_MINUTES, second=0, microsecond=0)
    snap = db.get(ScoreSnapshot, (r.id, start))
    if snap is None:
        voters, results = count_votes(db, r)
        snap = ScoreSnapshot(round_id=r.id, bucket_start=start, ballots_counted=voters, data=[p.model_dump() for p in results])
        db.add(snap)
        try:
            db.commit()
        except IntegrityError:  # un autre serveur l'a créée au même instant : on lit la sienne
            db.rollback()
            snap = db.get(ScoreSnapshot, (r.id, start))
    below = snap.ballots_counted < THRESHOLD
    return ScoresOut(
        taken_at=start,
        next_at=start + timedelta(minutes=INTERVAL_MINUTES),
        interval_minutes=INTERVAL_MINUTES,
        threshold=THRESHOLD,
        ballots_counted=snap.ballots_counted,
        below_threshold=below,
        positions=[] if below else [PositionResult(**p) for p in snap.data],
    )


# ---------------------------------------------------------------- Candidatures (§5.3, §5.4)

_PHOTO = re.compile(r"^data:image/(jpeg|png|webp);base64,[A-Za-z0-9+/]+={0,2}$")
PHOTO_MAX_CHARS = 260_000


def valid_photo(data_url: str) -> bool:
    """Image JPEG, PNG ou WebP (SVG refusé), taille limitée, signature des premiers octets vérifiée."""
    if len(data_url) > PHOTO_MAX_CHARS or not _PHOTO.match(data_url):
        return False
    try:
        head = base64.b64decode(data_url.split(",", 1)[1][:24])
    except (binascii.Error, ValueError):
        return False
    return head[:3] == b"\xff\xd8\xff" or head[:4] == b"\x89PNG" or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")


def candidacies_editable(db: Session) -> bool:
    election = current_election(db)
    r = current_round(db, election) if election else None
    return bool(r and r.number == 1 and round_status(r) == "a_venir")


def search_students(db: Session, q: str, limit: int = 20) -> list[StudentPickOut]:
    """Étudiants de la liste électorale (hors membres de la CEEI) dont le nom, les prénoms ou l'e-mail
    contiennent le texte cherché ; indique s'ils sont déjà candidats dans l'élection en cours."""
    election, _ = _context(db)
    query = select(Student).where(Student.is_ceei_member.is_(False))
    for word in q.split()[:4]:
        like = f"%{word}%"
        query = query.where(Student.last_name.ilike(like) | Student.first_names.ilike(like) | Student.email.ilike(like))
    students = db.scalars(query.order_by(Student.last_name, Student.first_names).limit(limit)).all()
    taken = {
        sid: title
        for sid, title in db.execute(
            select(Candidate.student_id, Position.title)
            .join(Position, Position.id == Candidate.position_id)
            .where(Candidate.election_id == election.id, Candidate.student_id.in_([st.id for st in students]))
        )
    }
    return [
        StudentPickOut(
            id=str(st.id), last_name=st.last_name, first_names=st.first_names, email=st.email,
            filiere=st.filiere, niveau=st.niveau, candidate_for=taken.get(st.id),
        )
        for st in students
    ]


def save_candidate(db: Session, admin: AdminUser, data: CandidateIn) -> None:
    """Candidature rattachée à un étudiant de la liste électorale (§5.4) : identité, filière et niveau
    viennent de sa fiche ; un membre de la CEEI ne peut pas être candidat ; un seul poste par élection."""
    if not candidacies_editable(db):
        raise ActionError("verrouille", 423)
    election, _ = _context(db)
    r1 = next((x for x in rounds_of(db, election) if x.number == 1), None)
    if db.get(Position, data.position_id) is None or db.get(RoundPosition, (r1.id, data.position_id)) is None:
        raise ActionError("invalide", 422)
    try:
        student = db.get(Student, uuid.UUID(data.student_id))
    except ValueError:
        student = None
    if student is None:
        raise ActionError("etudiant_introuvable", 422)
    if student.is_ceei_member:
        raise ActionError("membre_ceei", 422)
    if not is_valid_combo(student.filiere, student.niveau):
        raise ActionError("invalide", 422)
    current = _uuid(data.id) if data.id else None
    same_student = select(Candidate).where(Candidate.election_id == election.id, Candidate.student_id == student.id)
    if current:
        same_student = same_student.where(Candidate.id != current)
    if db.scalar(same_student) is not None:
        raise ActionError("deja_candidat", 409)
    photo_changed = data.photo_url != "__inchangee__"
    if photo_changed and data.photo_url and not valid_photo(data.photo_url):
        raise ActionError("photo_invalide", 422)
    first = student.first_names.strip()
    last = student.last_name.strip().upper()
    fields = dict(
        student_id=student.id,
        position_id=data.position_id,
        first_name=first,
        last_name=last,
        filiere=student.filiere,
        niveau=student.niveau,
        slogan=data.slogan.strip(),
        programme=[line.strip()[:160] for line in data.programme if line.strip()][:8],
    )
    if photo_changed:
        fields["photo_url"] = data.photo_url or None
    if current:
        c = db.get(Candidate, current)
        if c is None or c.election_id != election.id:
            raise ActionError("introuvable", 404)
        for k, v in fields.items():
            setattr(c, k, v)
        log(db, name_of(admin), "Modification d'une candidature", f"{first} {last}")
    else:
        db.add(Candidate(election_id=election.id, **fields))
        log(db, name_of(admin), "Ajout d'une candidature", f"{first} {last} ({db.get(Position, data.position_id).title})")
    try:
        db.commit()
    except IntegrityError:  # deux enregistrements simultanés pour le même étudiant
        db.rollback()
        raise ActionError("deja_candidat", 409) from None


def set_withdrawn(db: Session, admin: AdminUser, candidate_id: str, withdrawn: bool) -> None:
    if not candidacies_editable(db):
        raise ActionError("verrouille", 423)
    c = db.get(Candidate, _uuid(candidate_id))
    if c is None:
        raise ActionError("introuvable", 404)
    c.withdrawn = withdrawn
    log(db, name_of(admin), "Retrait d'une candidature" if withdrawn else "Réactivation d'une candidature", f"{c.first_name} {c.last_name}")
    db.commit()


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise ActionError("introuvable", 404) from None


def election_admin(db: Session) -> ElectionAdminOut:
    election, _ = _context(db)
    rounds = rounds_of(db, election)
    candidates = db.scalars(select(Candidate).where(Candidate.election_id == election.id).order_by(Candidate.last_name))
    return ElectionAdminOut(
        election_title=election.title,
        election_description=election.description or "",
        election_year=election.year,
        can_create_new=election_finished(db, election),
        settings_editable=settings_editable(db, election),
        rounds=[
            RoundSummaryOut(
                number=r.number,
                opens_at=_aware(r.opens_at),
                closes_at=_aware(r.closes_at),
                status=round_status(r),
                position_ids=[p.id for p in round_positions(db, r)],
                candidates=[candidate_out(c) for c in round_candidates(db, r)],
            )
            for r in rounds
        ],
        positions=[position_out(p) for p in db.scalars(select(Position).order_by(Position.sort_order))],
        candidates=[
            AdminCandidateOut(**candidate_out(c).model_dump(), withdrawn=c.withdrawn, student_id=str(c.student_id) if c.student_id else None)
            for c in candidates
        ],
        editable=candidacies_editable(db),
        suspended_at=_aware(rounds[-1].suspended_at) if rounds and rounds[-1].suspended_at else None,
    )


# ---------------------------------------------------------------- Dates du scrutin (§3.2)


def schedule(db: Session, admin: AdminUser, opens_at: datetime, closes_at: datetime) -> None:
    """Fixe la période de vote du tour en cours. Possible uniquement tant que le tour n'est pas ouvert ;
    ensuite, seules la suspension et la prolongation (§7.5) peuvent modifier l'heure de clôture."""
    _, r = _context(db)
    if round_status(r) != "a_venir":
        raise ActionError("non_disponible")
    opens, closes = _aware(opens_at), _aware(closes_at)
    if opens <= now() or closes <= opens:
        raise ActionError("dates_invalides", 422)
    before = f"{_aware(r.opens_at):%d/%m/%Y %H:%M} → {_aware(r.closes_at):%d/%m/%Y %H:%M}"
    r.opens_at, r.closes_at = opens, closes
    sent = db.scalar(select(func.count()).select_from(VotingToken).where(VotingToken.round_id == r.id, VotingToken.sent_at.is_not(None)))
    detail = f"Tour {r.number} : du {opens:%d/%m/%Y %H:%M} au {closes:%d/%m/%Y %H:%M} (heure du Togo). Précédemment : {before}."
    if sent:
        detail += f" {sent} invitation(s) déjà envoyée(s) mentionnent l'ancienne clôture : informer les électeurs."
    log(db, name_of(admin), "Configuration des dates du scrutin", detail)
    db.commit()


# ---------------------------------------------------------------- Incidents pendant le scrutin (§7.5)


def _duree(d: timedelta) -> str:
    minutes = max(1, round(d.total_seconds() / 60))
    h, m = divmod(minutes, 60)
    return f"{h} h {m:02d}" if h else f"{m} min"


def incident(db: Session, admin: AdminUser, action: str, reason: str, compensate: bool = True, closes_at: datetime | None = None) -> None:
    """Suspension, reprise ou prolongation du tour en cours, motivée et inscrite au journal.

    Les bulletins déjà déposés ne sont jamais touchés : seules les heures et l'état du tour changent.
    """
    _, r = _context(db)
    who = name_of(admin)
    status = round_status(r)
    at = now()
    reason = reason.strip().rstrip(".") + "."
    if action == "suspendre":
        if status != "ouvert":
            raise ActionError("non_disponible")
        r.phase_override, r.suspended_at = "suspendu", at
        log(db, who, "Suspension du scrutin", f"Tour {r.number} suspendu. Motif : {reason}")
    elif action == "reprendre":
        if status != "suspendu":
            raise ActionError("non_disponible")
        pause = at - _aware(r.suspended_at) if r.suspended_at else timedelta(0)
        r.phase_override, r.suspended_at = None, None
        detail = f"Tour {r.number} repris après {_duree(pause)} d'interruption. Motif : {reason}"
        if compensate and pause > timedelta(0):
            r.closes_at = _aware(r.closes_at) + pause
            detail += f" Clôture reportée au {_aware(r.closes_at):%d/%m/%Y à %H:%M} (durée équivalente à l'interruption)."
        elif at >= _aware(r.closes_at):
            detail += " L'heure de clôture étant dépassée, le scrutin est clôturé."
        log(db, who, "Reprise du scrutin", detail)
    elif action == "annuler":
        # Cas les plus graves (§7.5) : le tour est clos définitivement, sans publication possible.
        # Les bulletins déjà déposés restent conservés et ne sont jamais modifiés.
        if status not in ("a_venir", "ouvert", "suspendu", "cloture"):
            raise ActionError("non_disponible")
        ballots = db.scalar(select(func.count()).select_from(Ballot).where(Ballot.round_id == r.id)) or 0
        r.phase_override, r.suspended_at = "annule", None
        log(db, who, "Annulation du tour", f"Tour {r.number} annulé. Motif : {reason} {ballots} bulletin(s) déjà déposé(s), conservé(s) sans modification.")
    elif action == "prolonger":
        if status not in ("ouvert", "suspendu"):
            raise ActionError("non_disponible")
        if closes_at is None or _aware(closes_at) <= max(_aware(r.closes_at), at):
            raise ActionError("dates_invalides", 422)
        old = _aware(r.closes_at)
        r.closes_at = _aware(closes_at)
        log(db, who, "Prolongation du scrutin", f"Tour {r.number} : clôture reportée du {old:%d/%m/%Y %H:%M} au {r.closes_at:%d/%m/%Y %H:%M}. Motif : {reason}")
    else:
        raise ActionError("action_inconnue", 422)
    db.commit()


# ---------------------------------------------------------------- Résultats, publication, second tour (§8, §11)


def _tie(result: PositionResult) -> list[str]:
    """Candidats à égalité en tête (avec au moins une voix), sinon liste vide."""
    if not result.candidates:
        return []
    top = max(c.votes for c in result.candidates)
    tied = [c.candidate_id for c in result.candidates if c.votes == top]
    return tied if top > 0 and len(tied) > 1 else []


def second_round_need(db: Session, election: Election) -> SecondRoundNeedOut | None:
    rounds = rounds_of(db, election)
    if len(rounds) != 1 or not rounds[0].published_status:
        return None
    _, results = count_votes(db, rounds[0])
    ties = [(r.position_id, _tie(r)) for r in results]
    ties = [(p, ids) for p, ids in ties if ids]
    if not ties:
        return None
    return SecondRoundNeedOut(position_ids=[p for p, _ in ties], candidate_ids=[i for _, ids in ties for i in ids])


INCIDENT = re.compile(r"suspension|prolongation|incident|annulation", re.IGNORECASE)


def election_incidents(db: Session, election: Election) -> list[AuditEntryOut]:
    """Incidents (suspension, prolongation, annulation) de cette élection seulement : le journal est commun à
    toutes les élections, on ne garde que ce qui a été inscrit depuis sa création."""
    since = _aware(election.created_at)
    rows = db.scalars(select(AuditLog).where(AuditLog.at >= since).order_by(AuditLog.at.desc()).limit(500))
    return [
        AuditEntryOut(id=str(e.id), at=_aware(e.at), actor=e.actor, action=e.action, detail=e.detail)
        for e in rows
        if INCIDENT.search(e.action)
    ]


def round_results(db: Session, tour: int | None) -> RoundResultsOut:
    election, current = _context(db)
    rounds = rounds_of(db, election)
    r = next((x for x in rounds if x.number == tour), current)
    voters, results = count_votes(db, r)
    second = next((x for x in rounds if x.number == 2), None)
    incidents = election_incidents(db, election)
    return RoundResultsOut(
        election_title=election.title,
        current_round=current.number,
        round=RoundDetailOut(
            number=r.number,
            opens_at=_aware(r.opens_at),
            closes_at=_aware(r.closes_at),
            status=round_status(r),
            published=PublishedOut(status=r.published_status, at=_aware(r.published_at)) if r.published_status and r.published_at else None,  # type: ignore[arg-type]
            published_by=r.published_by,
        ),
        registered=round_registered(db, r),
        voters=voters,
        all_positions=[position_out(p) for p in db.scalars(select(Position).order_by(Position.sort_order))],
        positions=[position_out(p) for p in round_positions(db, r)],
        candidates=[candidate_out(c) for c in round_candidates(db, r)],
        results=results,
        second_round_need=second_round_need(db, election) if r.number == 1 else None,
        second_round_position_ids=[p.id for p in round_positions(db, second)] if second else None,
        incidents=incidents,
    )


def confirm(db: Session, admin: AdminUser, action: str, opens_at: datetime | None = None, closes_at: datetime | None = None) -> None:
    """Action sensible confirmée par l'administrateur unique, inscrite au journal (§10.3)."""
    election, r = _context(db)
    who = name_of(admin)
    status = round_status(r)
    if action == "publier_resultats":
        if status != "cloture":
            raise ActionError("non_disponible")
        r.published_status, r.published_at, r.published_by = "provisoire", now(), who
        r.registered_count = registered_voters(db)  # figé : la suppression ultérieure des données n'y touche pas
        log(db, who, "Publication des résultats", f"Tour {r.number} : résultats vérifiés et publiés (provisoires). Ouverture du délai de recours.")
    elif action == "resultats_definitifs":
        if r.published_status != "provisoire":
            raise ActionError("non_disponible")
        r.published_status, r.definitive_at = "definitif", now()
        log(db, who, "Résultats définitifs", f"Tour {r.number} : résultats déclarés définitifs.")
    elif action == "declencher_second_tour":
        need = second_round_need(db, election)
        if need is None:
            raise ActionError("non_disponible")
        if not opens_at or not closes_at or closes_at <= opens_at:
            raise ActionError("dates_invalides", 422)
        r2 = ElectionRound(election_id=election.id, number=2, opens_at=_aware(opens_at), closes_at=_aware(closes_at))
        db.add(r2)
        db.flush()
        db.add_all(RoundPosition(round_id=r2.id, position_id=p) for p in need.position_ids)
        db.add_all(RoundCandidate(round_id=r2.id, candidate_id=uuid.UUID(c)) for c in need.candidate_ids)
        titles = ", ".join(db.get(Position, p).title for p in need.position_ids)
        log(db, who, "Second tour organisé", f"Postes : {titles}. Tous les électeurs éligibles recevront une nouvelle invitation.")
    else:
        raise ActionError("action_inconnue", 422)
    db.commit()



def send_reissued_invitation(db: Session, student_id: str, token: str) -> str:
    """Envoie le nouveau lien à l'étudiant (si l'envoi d'e-mails est configuré). Renvoie le statut d'envoi."""
    from app.config import get_settings
    from app.mailer import build_invitation, send_all

    if not get_settings().mail_enabled:
        return "non_envoyee"
    election, r = _context(db)
    student = db.get(Student, uuid.UUID(student_id))
    vt = db.scalar(select(VotingToken).where(VotingToken.token_hash == hash_voting_token(token)))
    msg = build_invitation(
        student.email,
        student.first_names.split(" ")[0],
        token,
        election.title,
        r.number,
        _aware(r.closes_at),
        reissue=True,
        opens_at=_aware(r.opens_at),
    )
    try:
        ((_, error),) = send_all([msg], pause_seconds=0)
    except Exception:  # serveur d'e-mail injoignable : la réémission reste valable, on la signale
        error = "erreur"
    status = "envoyee" if error is None else ("rejetee" if error == "rejetee" else "erreur")
    vt.email_status, vt.sent_at = status, now()
    db.commit()
    return status


# ---------------------------------------------------------------- Liste électorale et envoi des invitations (§3.2, §4.5, §6)

SEND_BATCH = 20  # messages par appel : reste sous la durée maximale d'une requête et ménage Gmail


def _eligible_without_invitation(r: ElectionRound, niveau: str | None = None):
    """Électeurs à qui aucune invitation n'est encore partie pour ce tour : sans jeton, ou avec un jeton
    jamais envoyé par e-mail (lien généré en CSV par l'outil technique). Ce dernier sera remplacé.
    Avec un niveau (ex. « Licence 1 ») : seulement les électeurs de ce niveau."""
    delivered = select(VotingToken.student_id).where(
        VotingToken.round_id == r.id, VotingToken.revoked_at.is_(None), VotingToken.email_status != "non_envoyee"
    )
    query = select(Student).where(Student.is_ceei_member.is_(False), Student.id.not_in(delivered))
    return query.where(Student.niveau == niveau) if niveau else query


def _to_send_by_niveau(db: Session, r: ElectionRound) -> dict[str, int]:
    from app.referentiel import NIVEAUX

    pending = _eligible_without_invitation(r).subquery()
    counts = dict(db.execute(select(pending.c.niveau, func.count()).group_by(pending.c.niveau)).all())
    return {n: counts.get(n, 0) for n in NIVEAUX}


# Autres e-mails que les invitations (codes de connexion CEEI), comptés dans la même limite quotidienne.
# Enregistrés dans rate_limit_hits (catégorie « courriel ») : les lignes de plus d'un jour y sont purgées.
MAIL_BUCKET = "courriel"


def record_mail_sent(db: Session, kind: str) -> None:
    """Compte un e-mail envoyé hors invitations (ex. code de connexion) dans le quota du jour."""
    import hashlib

    from app.models import RateLimitHit

    db.add(RateLimitHit(bucket=MAIL_BUCKET, key_hash=hashlib.sha256(kind.encode()).hexdigest(), at=now()))
    db.commit()


def daily_quota_left(db: Session) -> int:
    """E-mails encore envoyables sur 24 h glissantes : invitations ET codes de connexion partagent la limite
    (MAIL_DAILY_LIMIT ; Brevo gratuit : 300 par jour au total)."""
    from app.config import get_settings
    from app.models import RateLimitHit

    since = now() - timedelta(hours=24)
    invitations = db.scalar(select(func.count()).select_from(VotingToken).where(VotingToken.sent_at >= since)) or 0
    others = db.scalar(select(func.count()).select_from(RateLimitHit).where(RateLimitHit.bucket == MAIL_BUCKET, RateLimitHit.at >= since)) or 0
    return max(0, get_settings().mail_daily_limit - invitations - others)


def invitations_status(db: Session) -> InvitationsStatusOut:
    from app.config import get_settings

    election, r = _context(db)
    active = select(VotingToken).where(VotingToken.round_id == r.id, VotingToken.revoked_at.is_(None)).subquery()
    by_status = dict(db.execute(select(active.c.email_status, func.count()).group_by(active.c.email_status)).all())
    return InvitationsStatusOut(
        round_number=r.number,
        round_status=round_status(r),
        list_validated_at=_aware(election.list_validated_at) if election.list_validated_at else None,
        list_validated_by=election.list_validated_by,
        list_validated_count=election.list_validated_count,
        eligible=registered_voters(db),
        ceei_excluded=db.scalar(select(func.count()).select_from(Student).where(Student.is_ceei_member.is_(True))) or 0,
        to_send=db.scalar(select(func.count()).select_from(_eligible_without_invitation(r).subquery())) or 0,
        to_send_by_niveau=_to_send_by_niveau(db, r),
        sent=by_status.get("envoyee", 0),
        rejected=by_status.get("rejetee", 0),
        errors=by_status.get("erreur", 0),
        mail_enabled=get_settings().mail_enabled,
        daily_quota_left=daily_quota_left(db),
    )


def validate_list(db: Session, admin: AdminUser) -> None:
    """Arrêt de la liste électorale par la CEEI (§4.5) : tous les étudiants moins les membres de la CEEI."""
    election, _ = _context(db)
    if election.list_validated_at is not None:
        raise ActionError("deja_validee", 409)
    eligible = registered_voters(db)
    if eligible == 0:
        raise ActionError("liste_vide", 422)
    ceei = db.scalar(select(func.count()).select_from(Student).where(Student.is_ceei_member.is_(True))) or 0
    who = name_of(admin)
    election.list_validated_at, election.list_validated_by, election.list_validated_count = now(), who, eligible
    log(db, who, "Validation de la liste électorale", f"{eligible} électeur(s) ; {ceei} membre(s) de la CEEI exclu(s).")
    db.commit()


def send_invitations_batch(
    db: Session,
    admin: AdminUser | None,
    mode: str = "nouvelles",
    batch: int = SEND_BATCH,
    actor: str | None = None,
    niveau: str | None = None,
) -> SendBatchOut:
    """Envoie un lot d'invitations pour le tour en cours ; l'écran rappelle tant qu'il en reste.

    Le jeton en clair n'existe qu'au moment de l'envoi : il est créé, envoyé, puis seule son empreinte reste.
    Si Gmail refuse la connexion, les jetons du lot sont supprimés pour que les électeurs restent « à envoyer ».
    """
    from app.config import get_settings
    from app.mailer import MailNotConfigured, deliver_invitations

    election, r = _context(db)
    if election.list_validated_at is None:
        raise ActionError("liste_non_validee", 409)
    if round_status(r) not in ("a_venir", "ouvert", "suspendu"):
        raise ActionError("non_disponible", 409)
    if not get_settings().mail_enabled:
        raise ActionError("envoi_impossible", 503)
    quota = daily_quota_left(db)
    if quota <= 0:
        raise ActionError("limite_journaliere", 429)
    batch = min(batch, quota)

    issued: list[tuple[Student, str]] = []
    if mode == "erreurs":
        retry = db.execute(
            select(VotingToken, Student)
            .join(Student, Student.id == VotingToken.student_id)
            .where(VotingToken.round_id == r.id, VotingToken.revoked_at.is_(None), VotingToken.email_status == "erreur")
            .order_by(Student.last_name, Student.first_names)
            .limit(batch)
        ).all()
        for old, st in retry:
            old.revoked_at = now()
        db.flush()  # libère l'index « un seul jeton actif » avant d'insérer les nouveaux
        for old, st in retry:
            token = new_voting_token()
            db.add(VotingToken(round_id=r.id, student_id=st.id, token_hash=hash_voting_token(token), reissue_count=old.reissue_count))
            issued.append((st, token))
    else:
        students = db.scalars(_eligible_without_invitation(r, niveau).order_by(Student.last_name, Student.first_names).limit(batch)).all()
        # Un éventuel lien jamais envoyé (CSV) est révoqué : seul le lien envoyé par e-mail restera valable.
        for old in db.scalars(
            select(VotingToken).where(
                VotingToken.round_id == r.id, VotingToken.revoked_at.is_(None), VotingToken.student_id.in_([st.id for st in students])
            )
        ):
            old.revoked_at = now()
        db.flush()
        for st in students:
            token = new_voting_token()
            db.add(VotingToken(round_id=r.id, student_id=st.id, token_hash=hash_voting_token(token)))
            issued.append((st, token))
    try:
        db.commit()
    except IntegrityError:  # un autre envoi simultané a déjà traité ces électeurs : on recommencera au prochain appel
        db.rollback()
        issued = []

    counts = {"envoyee": 0, "rejetee": 0, "erreur": 0}
    if issued:
        try:
            counts = deliver_invitations(db, r, issued, election.title, pause_seconds=0.5)
        except MailNotConfigured:
            hashes = [hash_voting_token(t) for _, t in issued]
            db.query(VotingToken).filter(VotingToken.token_hash.in_(hashes)).delete(synchronize_session=False)
            db.commit()
            raise ActionError("envoi_impossible", 503) from None
        log(
            db,
            actor or name_of(admin),  # type: ignore[arg-type]
            "Envoi des invitations" if mode == "nouvelles" else "Nouvel envoi des invitations en erreur",
            f"Tour {r.number}{f' ({niveau})' if niveau and mode == 'nouvelles' else ''} : "
            f"{counts['envoyee']} envoyée(s), {counts['rejetee']} rejetée(s), {counts['erreur']} en erreur.",
        )
        db.commit()
    status = invitations_status(db)
    if mode == "erreurs":
        remaining = status.errors
    else:
        remaining = status.to_send_by_niveau.get(niveau, 0) if niveau else status.to_send
    return SendBatchOut(sent=counts["envoyee"], rejected=counts["rejetee"], errors=counts["erreur"], remaining=remaining)


# ---------------------------------------------------------------- Configuration des élections (§5.1)


def election_finished(db: Session, election: Election) -> bool:
    """Tous les tours ont des résultats définitifs ou sont annulés, et aucun second tour n'est attendu."""
    rounds = rounds_of(db, election)
    if not rounds:
        return True  # élection sans tour (incomplète) : rien à protéger, une nouvelle peut la remplacer
    if any(r.published_status != "definitif" and round_status(r) != "annule" for r in rounds):
        return False
    return second_round_need(db, election) is None


def settings_editable(db: Session, election: Election) -> bool:
    r = current_round(db, election)
    return bool(r and r.number == 1 and round_status(r) == "a_venir")


def _ensure_positions(db: Session) -> None:
    from app.referentiel import POSTES

    for order, p in enumerate(POSTES, start=1):
        if db.get(Position, p["id"]) is None:
            db.add(Position(id=p["id"], title=p["title"], description=p["description"], sort_order=order))
    db.flush()


def _check_positions(db: Session, position_ids: list[str]) -> list[str]:
    ids = list(dict.fromkeys(position_ids))  # sans doublon, dans l'ordre reçu
    if not ids or any(db.get(Position, pid) is None for pid in ids):
        raise ActionError("postes_invalides", 422)
    return ids


def create_election(db: Session, admin: AdminUser, data) -> None:
    """Crée l'élection et son 1er tour. Refusé si l'élection en cours n'est pas terminée."""
    current = current_election(db)
    if current is not None and not election_finished(db, current):
        raise ActionError("election_en_cours", 409)
    opens, closes = _aware(data.opens_at), _aware(data.closes_at)
    if opens <= now() or closes <= opens:
        raise ActionError("dates_invalides", 422)
    _ensure_positions(db)
    ids = _check_positions(db, data.position_ids)
    election = Election(title=data.title.strip(), description=data.description.strip(), year=data.year)
    db.add(election)
    db.flush()
    r1 = ElectionRound(election_id=election.id, number=1, opens_at=opens, closes_at=closes)
    db.add(r1)
    db.flush()
    db.add_all(RoundPosition(round_id=r1.id, position_id=pid) for pid in ids)
    log(
        db,
        name_of(admin),
        "Création de l'élection",
        f"{election.title} ({election.year}), tour 1 du {opens:%d/%m/%Y %H:%M} au {closes:%d/%m/%Y %H:%M} ; {len(ids)} poste(s).",
    )
    db.commit()


def update_election_settings(db: Session, admin: AdminUser, data) -> None:
    """Intitulé, description et postes, tant que le 1er tour n'est pas ouvert."""
    election, r = _context(db)
    if not settings_editable(db, election):
        raise ActionError("non_disponible")
    changes = []
    title, description = data.title.strip(), data.description.strip()
    if title != election.title:
        changes.append(f"intitulé : « {title} »")
    if description != (election.description or ""):
        changes.append("description modifiée")
    election.title, election.description = title, description
    if data.position_ids is not None:
        ids = _check_positions(db, data.position_ids)
        current = {rp.position_id for rp in db.scalars(select(RoundPosition).where(RoundPosition.round_id == r.id))}
        removed = current - set(ids)
        if removed and db.scalar(
            select(func.count()).select_from(Candidate).where(Candidate.election_id == election.id, Candidate.position_id.in_(removed))
        ):
            raise ActionError("candidats_sur_poste", 409)
        for pid in removed:
            db.delete(db.get(RoundPosition, (r.id, pid)))
        db.add_all(RoundPosition(round_id=r.id, position_id=pid) for pid in set(ids) - current)
        if set(ids) != current:
            changes.append(f"{len(ids)} poste(s) à pourvoir")
    if changes:
        log(db, name_of(admin), "Paramètres de l'élection", "; ".join(changes) + ".")
    db.commit()
