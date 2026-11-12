"""Durées de conservation des données (cahier des charges §16.1, page « Données personnelles »).

- liens de vote (jetons) : supprimés à la clôture du tour ;
- étudiants, registre de participation : supprimés à la fin du délai de recours (résultats définitifs),
  au plus tard 3 mois après — sur action de l'administrateur CEEI, ou automatiquement passé ce délai ;
- bulletins anonymes et résultats : conservés (nombre d'inscrits figé à la publication) ;
- journal d'audit : 12 mois, puis supprimé.
"""

from datetime import timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.elections import _aware, current_election, now, registered_voters, round_status, rounds_of
from app.models import AuditLog, Candidate, Election, Participation, Student, VotingToken

AUDIT_RETENTION = timedelta(days=365)
PERSONAL_DATA_DEADLINE = timedelta(days=90)
CLOSED = ("cloture", "resultats_publies", "annule")


def purge_closed_round_tokens(db: Session) -> int:
    """Supprime les jetons des tours clos, publiés ou annulés : ils ne servent plus à rien."""
    closed = []
    for election in db.scalars(select(Election)):
        closed += [r.id for r in rounds_of(db, election) if round_status(r) in CLOSED]
    if not closed:
        return 0
    n = db.execute(delete(VotingToken).where(VotingToken.round_id.in_(closed))).rowcount or 0
    if n:
        db.add(AuditLog(actor="Tâche automatique (conservation)", action="Suppression des liens de vote", detail=f"{n} lien(s) de tours clos supprimé(s)."))
    db.commit()
    return n


def purge_old_audit(db: Session) -> int:
    n = db.execute(delete(AuditLog).where(AuditLog.at < now() - AUDIT_RETENTION)).rowcount or 0
    db.commit()
    return n


def personal_data_status(db: Session) -> dict:
    """Où en est la conservation des données personnelles pour l'élection en cours."""
    from app.ceei import second_round_need

    election = current_election(db)
    students = db.scalar(select(func.count()).select_from(Student)) or 0
    base = {
        "students": students,
        "participations": db.scalar(select(func.count()).select_from(Participation)) or 0,
        "tokens": db.scalar(select(func.count()).select_from(VotingToken)) or 0,
        "purged_at": _aware(election.personal_data_purged_at) if election and election.personal_data_purged_at else None,
        "definitive_at": None,
        "deadline": None,
    }
    if election is None:
        return {**base, "allowed": False, "reason": "aucune_election"}
    rounds = rounds_of(db, election)
    definitive = [_aware(r.definitive_at) for r in rounds if r.published_status == "definitif" and r.definitive_at]
    if definitive:
        base["definitive_at"] = max(definitive)
        base["deadline"] = max(definitive) + PERSONAL_DATA_DEADLINE
    if students == 0 and base["participations"] == 0 and base["tokens"] == 0:
        return {**base, "allowed": False, "reason": "deja_supprimees"}
    if not rounds or any(r.published_status != "definitif" and round_status(r) != "annule" for r in rounds):
        return {**base, "allowed": False, "reason": "resultats_non_definitifs"}
    if second_round_need(db, election) is not None:
        return {**base, "allowed": False, "reason": "second_tour_a_organiser"}
    return {**base, "allowed": True, "reason": None}


def purge_personal_data(db: Session, actor: str) -> dict:
    """Supprime étudiants, participation et jetons ; détache les candidatures de la fiche étudiant.

    Bulletins anonymes et résultats sont conservés ; le nombre d'inscrits de chaque tour est figé avant.
    """
    status = personal_data_status(db)
    if not status["allowed"]:
        raise ValueError(status["reason"])
    election = current_election(db)
    registered = registered_voters(db)
    for r in rounds_of(db, election):
        if r.registered_count is None:
            r.registered_count = registered
    db.execute(update(Candidate).values(student_id=None))
    counts = {
        "participations": db.execute(delete(Participation)).rowcount or 0,
        "tokens": db.execute(delete(VotingToken)).rowcount or 0,
    }
    counts["students"] = db.execute(delete(Student)).rowcount or 0
    election.personal_data_purged_at = now()
    db.add(AuditLog(
        actor=actor,
        action="Suppression des données personnelles",
        detail=f"{counts['students']} étudiant(s), {counts['participations']} participation(s) et {counts['tokens']} lien(s) supprimé(s). "
        "Bulletins anonymes et résultats conservés.",
    ))
    db.commit()
    return counts


def auto_purge_if_due(db: Session) -> dict | None:
    """Suppression automatique 3 mois après les résultats définitifs, si l'administrateur ne l'a pas faite."""
    status = personal_data_status(db)
    if status["allowed"] and status["deadline"] and now() >= status["deadline"]:
        return purge_personal_data(db, "Tâche automatique (conservation, délai de 3 mois atteint)")
    return None
