"""Vote par invitation (cahier des charges §6, §7).

- Ouvrir le lien ne consomme pas le jeton (§6.2) : /vote/session vérifie seulement.
- /vote/ballot enregistre, dans UNE SEULE transaction, la participation de l'étudiant et un bulletin
  anonyme. La clé primaire (tour, étudiant) de la participation rend le double vote impossible,
  même avec deux envois simultanés (§7.4).
- Codes d'erreur identiques au faux backend du frontend : 401 jeton_invalide, 409 deja_vote,
  423 scrutin_ferme, 422 bulletin_invalide, 429 trop_de_tentatives.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import get_db
from app.elections import current_context, public_election, round_content, round_positions, round_status
from app.models import Ballot, BallotChoice, Participation, Student, VotingToken
from app.schemas import BallotIn, TokenIn, VoterOut, VoteSession
from app.security import client_ip, hash_voting_token, token_limiter

router = APIRouter(prefix="/api/vote", tags=["vote"])


def _fail(request: Request, db: Session, status: int, code: str):
    if code == "jeton_invalide":
        db.rollback()  # aucun verrou ni écriture en cours ne doit être validé avec le compteur
        if not token_limiter.hit(db, client_ip(request)):  # §6.4 : anti-force brute
            raise HTTPException(429, detail="trop_de_tentatives")
    raise HTTPException(status, detail=code)


def _check(request: Request, db: Session, token: str, lock: bool = False):
    """Jeton, étudiant et participation en UNE requête, puis le tour en cours en une autre."""
    query = (
        select(VotingToken, Student, Participation.student_id)
        .join(Student, Student.id == VotingToken.student_id)
        .outerjoin(
            Participation,
            (Participation.round_id == VotingToken.round_id) & (Participation.student_id == VotingToken.student_id),
        )
        .where(VotingToken.token_hash == hash_voting_token(token))
    )
    if lock and db.bind and db.bind.dialect.name == "postgresql":
        query = query.with_for_update(of=VotingToken)  # sérialise deux envois simultanés du même jeton
    row = db.execute(query).first()
    election, r = current_context(db)
    if row is None or r is None or row[0].revoked_at is not None or row[0].round_id != r.id:
        _fail(request, db, 401, "jeton_invalide")
    vt, student, voted = row
    if voted is not None:
        _fail(request, db, 409, "deja_vote")
    if round_status(r) != "ouvert":
        _fail(request, db, 423, "scrutin_ferme")
    if student.is_ceei_member:
        _fail(request, db, 401, "jeton_invalide")
    return election, r, vt, student


@router.post("/session", response_model=VoteSession, response_model_by_alias=True)
def session(body: TokenIn, request: Request, db: Session = Depends(get_db)):
    election, r, _vt, student = _check(request, db, body.token)
    data = public_election(db, election, r)
    return VoteSession(**data.model_dump(), voter=VoterOut(first_name=student.first_names.split(" ")[0]))


@router.post("/ballot", status_code=201)
def ballot(body: BallotIn, request: Request, db: Session = Depends(get_db)):
    _election, r, vt, _student = _check(request, db, body.token, lock=True)

    # Un choix (candidat qualifié ou blanc) pour chaque poste soumis au vote, et rien d'autre.
    # Un blanc sur un poste du tour sans candidat (ancien bulletin) est toléré mais n'est pas enregistré.
    positions_out, candidates_out = round_content(db, r)
    positions = {p.id for p in positions_out}
    vacant = {p.id for p in round_positions(db, r)} - positions
    allowed = {(c.position_id, c.id) for c in candidates_out}
    by_position = {c.position_id: c.candidate_id for c in body.choices}
    ignored = {pid for pid, cid in by_position.items() if pid in vacant and cid is None}
    by_position = {pid: cid for pid, cid in by_position.items() if pid not in ignored}
    valid = (
        len(body.choices) == len(positions) + len(ignored)
        and set(by_position) == positions
        and all(cid is None or (pid, cid) in allowed for pid, cid in by_position.items())
    )
    if not valid:
        raise HTTPException(422, detail="bulletin_invalide")

    try:
        # Participation (registre nominatif) et bulletin (urne anonyme) dans la même transaction.
        db.add(Participation(round_id=r.id, student_id=vt.student_id))
        ballot_ = Ballot(id=uuid.uuid4(), round_id=r.id)
        db.add(ballot_)
        db.flush()
        db.add_all(
            BallotChoice(ballot_id=ballot_.id, position_id=pid, candidate_id=uuid.UUID(cid) if cid else None)
            for pid, cid in by_position.items()
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, detail="deja_vote") from None
    return {"ok": True}
