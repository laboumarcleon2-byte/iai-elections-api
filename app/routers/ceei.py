"""Routes de l'espace CEEI. Chaque route exige une session valide et la permission correspondante.

Mêmes chemins, formats et codes d'erreur que le faux backend du frontend (frontend/src/app/api/mock/ceei).
"""

from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import ceei
from app.config import get_settings
from app.db import get_db
from app.models import AdminUser
from app.routers.ceei_auth import csrf_guard, current_admin
from app.schemas_ceei import (
    ApproveIn,
    DataRetentionOut,
    ElectionCreateIn,
    ElectionSettingsIn,
    AuditEntryOut,
    CandidateIn,
    DashboardOut,
    ElectionAdminOut,
    IncidentIn,
    InvitationsStatusOut,
    SendBatchIn,
    SendBatchOut,
    ScheduleIn,
    InvitationRowOut,
    ReissueIn,
    RoundResultsOut,
    ScoresOut,
    StudentPickOut,
    WithdrawIn,
)

router = APIRouter(prefix="/api/ceei", tags=["ceei"])


def require(permission: str | None = None) -> Callable[..., AdminUser]:
    def dependency(admin: AdminUser = Depends(current_admin)) -> AdminUser:
        if permission and permission not in (admin.permissions or []):
            raise HTTPException(403, detail="interdit")
        return admin

    return dependency


def run(fn: Callable, *args):
    try:
        return fn(*args)
    except ceei.ActionError as exc:
        raise HTTPException(exc.status, detail=exc.code) from None


OUT = {"response_model_by_alias": True}


@router.get("/dashboard", response_model=DashboardOut, **OUT)
def dashboard(db: Session = Depends(get_db), _: AdminUser = Depends(require())):
    return run(ceei.dashboard, db)


@router.get("/scores", response_model=ScoresOut, **OUT)
def scores(db: Session = Depends(get_db), _: AdminUser = Depends(require("scores"))):
    return run(ceei.scores, db)


@router.get("/invitations", response_model=list[InvitationRowOut], **OUT)
def invitations(db: Session = Depends(get_db), _: AdminUser = Depends(require("invitations"))):
    return run(ceei.invitations, db)


@router.post("/reissue", dependencies=[Depends(csrf_guard)])
def reissue(body: ReissueIn, db: Session = Depends(get_db), admin: AdminUser = Depends(require("invitations"))):
    if not body.identity_verified:
        raise HTTPException(422, detail="identite_non_verifiee")
    token = run(ceei.reissue, db, admin, body.student_id, body.reason)
    email = ceei.send_reissued_invitation(db, body.student_id, token)
    # Le lien part par e-mail à l'étudiant. Hors production seulement, il est aussi renvoyé
    # à l'écran pour pouvoir tester ; en production, l'administrateur ne le voit jamais.
    if get_settings().is_production:
        return {"ok": True, "emailStatus": email}
    return {"ok": True, "emailStatus": email, "demoLink": f"/vote#{token}"}


@router.get("/audit", response_model=list[AuditEntryOut], **OUT)
def audit(db: Session = Depends(get_db), _: AdminUser = Depends(require("journal"))):
    return run(ceei.audit, db)


@router.get("/election", response_model=ElectionAdminOut, **OUT)
def election(db: Session = Depends(get_db), admin: AdminUser = Depends(require())):
    if not {"election", "candidatures"} & set(admin.permissions or []):
        raise HTTPException(403, detail="interdit")
    return run(ceei.election_admin, db)


@router.post("/candidates", dependencies=[Depends(csrf_guard)])
def save_candidate(body: CandidateIn, db: Session = Depends(get_db), admin: AdminUser = Depends(require("candidatures"))):
    run(ceei.save_candidate, db, admin, body)
    return {"ok": True}


@router.post("/candidates/withdraw", dependencies=[Depends(csrf_guard)])
def withdraw(body: WithdrawIn, db: Session = Depends(get_db), admin: AdminUser = Depends(require("candidatures"))):
    run(ceei.set_withdrawn, db, admin, body.id, body.withdrawn)
    return {"ok": True}


@router.get("/results", response_model=RoundResultsOut, **OUT)
def results(tour: int | None = None, db: Session = Depends(get_db), _: AdminUser = Depends(require("resultats"))):
    return run(ceei.round_results, db, tour)


@router.post("/approve", dependencies=[Depends(csrf_guard)])
def approve(body: ApproveIn, db: Session = Depends(get_db), admin: AdminUser = Depends(require("resultats"))):
    run(ceei.confirm, db, admin, body.action, body.opens_at, body.closes_at)
    return {"ok": True}


@router.post("/incident", dependencies=[Depends(csrf_guard)])
def incident(body: IncidentIn, db: Session = Depends(get_db), admin: AdminUser = Depends(require("election"))):
    """Suspension, reprise ou prolongation du scrutin (§7.5)."""
    run(ceei.incident, db, admin, body.action, body.reason, body.compensate, body.closes_at)
    return {"ok": True}


@router.post("/schedule", dependencies=[Depends(csrf_guard)])
def schedule(body: ScheduleIn, db: Session = Depends(get_db), admin: AdminUser = Depends(require("election"))):
    """Dates d'ouverture et de clôture du tour en cours (avant son ouverture)."""
    run(ceei.schedule, db, admin, body.opens_at, body.closes_at)
    return {"ok": True}


@router.get("/students", response_model=list[StudentPickOut], **OUT)
def students(q: str = "", db: Session = Depends(get_db), _: AdminUser = Depends(require("candidatures"))):
    """Recherche d'un étudiant de la liste électorale pour une candidature (§5.4)."""
    return run(ceei.search_students, db, q[:80])


@router.get("/invitations/status", response_model=InvitationsStatusOut, **OUT)
def invitations_status(db: Session = Depends(get_db), _: AdminUser = Depends(require("invitations"))):
    return run(ceei.invitations_status, db)


@router.post("/electoral-list/validate", dependencies=[Depends(csrf_guard)])
def validate_list(db: Session = Depends(get_db), admin: AdminUser = Depends(require("invitations"))):
    """Arrêt de la liste électorale par la CEEI, préalable à l'envoi des invitations (§4.5)."""
    run(ceei.validate_list, db, admin)
    return {"ok": True}


@router.post("/invitations/send", response_model=SendBatchOut, dependencies=[Depends(csrf_guard)], **OUT)
def send_invitations(body: SendBatchIn, db: Session = Depends(get_db), admin: AdminUser = Depends(require("invitations"))):
    """Envoie un lot d'invitations ; l'écran rappelle tant que « remaining » est supérieur à 0."""
    return run(ceei.send_invitations_batch, db, admin, body.mode, ceei.SEND_BATCH, None, body.niveau)


@router.get("/donnees", response_model=DataRetentionOut, **OUT)
def data_retention(db: Session = Depends(get_db), _: AdminUser = Depends(require("election"))):
    from app import retention

    return retention.personal_data_status(db)


@router.post("/donnees/supprimer", dependencies=[Depends(csrf_guard)])
def purge_personal_data(db: Session = Depends(get_db), admin: AdminUser = Depends(require("election"))):
    """Suppression des données personnelles à la fin du délai de recours (§16.1). Irréversible."""
    from app import retention

    try:
        counts = retention.purge_personal_data(db, ceei.name_of(admin))
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from None
    return {"ok": True, **counts}


@router.post("/elections", dependencies=[Depends(csrf_guard)])
def create_election(body: ElectionCreateIn, db: Session = Depends(get_db), admin: AdminUser = Depends(require("election"))):
    """Création d'une élection et de son 1er tour (§5.1)."""
    run(ceei.create_election, db, admin, body)
    return {"ok": True}


@router.post("/election/settings", dependencies=[Depends(csrf_guard)])
def election_settings(body: ElectionSettingsIn, db: Session = Depends(get_db), admin: AdminUser = Depends(require("election"))):
    """Intitulé, description et postes de l'élection, avant l'ouverture du 1er tour."""
    run(ceei.update_election_settings, db, admin, body)
    return {"ok": True}
