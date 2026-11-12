"""Tâches planifiées, appelées par Vercel Cron (vercel.json) avec la clé CRON_SECRET.

- relance quotidienne des invitations restées « en erreur » après un échec temporaire (§6.5) ;
- conservation des données (§16.1) : liens des tours clos, journal de plus de 12 mois, données
  personnelles 3 mois après les résultats définitifs.
"""

import hmac

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app import ceei
from app.config import get_settings
from app.db import get_db
from app.elections import round_status

router = APIRouter(prefix="/api/taches", tags=["taches"])

ACTOR = "Tâche automatique (relance quotidienne)"
MAX_BATCHES = 5  # au plus 100 messages par passage, pour rester dans la durée d'une requête


def _check(authorization: str | None) -> None:
    secret = get_settings().cron_secret
    if not secret:
        raise HTTPException(404, detail="introuvable")  # tâches désactivées : la route n'existe pas
    if not authorization or not hmac.compare_digest(authorization, f"Bearer {secret}"):
        raise HTTPException(401, detail="non_autorise")


@router.get("/relance-invitations")
def relance_invitations(db: Session = Depends(get_db), authorization: str | None = Header(default=None)):
    _check(authorization)
    try:
        election, r = ceei._context(db)
    except ceei.ActionError:
        return {"ok": True, "ignore": "aucune_election"}
    if election.list_validated_at is None:
        return {"ok": True, "ignore": "liste_non_validee"}
    if round_status(r) not in ("a_venir", "ouvert", "suspendu"):
        return {"ok": True, "ignore": "tour_clos"}
    if not get_settings().mail_enabled:
        return {"ok": True, "ignore": "envoi_non_configure"}
    total = {"envoyees": 0, "rejetees": 0, "erreurs": 0}
    for _ in range(MAX_BATCHES):
        try:
            res = ceei.send_invitations_batch(db, None, "erreurs", actor=ACTOR)
        except ceei.ActionError as exc:
            return {"ok": exc.code == "limite_journaliere", "erreur": exc.code, **total}
        total["envoyees"] += res.sent
        total["rejetees"] += res.rejected
        total["erreurs"] += res.errors
        if res.remaining == 0 or res.sent == 0:
            break
    return {"ok": True, **total}


@router.get("/conservation")
def conservation(db: Session = Depends(get_db), authorization: str | None = Header(default=None)):
    from app import retention

    _check(authorization)
    tokens = retention.purge_closed_round_tokens(db)
    audit = retention.purge_old_audit(db)
    personal = retention.auto_purge_if_due(db)
    return {"ok": True, "liens_supprimes": tokens, "journal_supprime": audit, "donnees_personnelles": personal}
