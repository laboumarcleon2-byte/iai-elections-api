"""Données publiques : élection en cours et résultats publiés (§3.4, §11)."""

import base64
import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.elections import current_election, current_round, public_election, public_results
from app.models import Candidate
from app.schemas import PublicElection, Results

router = APIRouter(prefix="/api", tags=["public"])

# Même format que celui accepté à l'enregistrement (app.ceei.valid_photo).
_DATA_URL = re.compile(r"^data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/]+={0,2})$")


@router.get("/election", response_model=PublicElection, response_model_by_alias=True)
def election(db: Session = Depends(get_db)):
    e = current_election(db)
    r = current_round(db, e) if e else None
    if not e or not r:
        raise HTTPException(404, detail="aucune_election")
    return public_election(db, e, r)


@router.get("/candidats/{candidate_id}/photo", include_in_schema=False)
def candidate_photo(candidate_id: str, db: Session = Depends(get_db)):
    """Photo d'un candidat. L'adresse porte une empreinte (?v=…) : la réponse peut être gardée en cache un an."""
    try:
        cid = uuid.UUID(candidate_id)
    except ValueError:
        raise HTTPException(404, detail="photo_introuvable") from None
    data_url = db.scalar(select(Candidate.photo_url).where(Candidate.id == cid))
    match = _DATA_URL.match(data_url or "")
    if not match:
        raise HTTPException(404, detail="photo_introuvable")
    return Response(
        content=base64.b64decode(match.group(2)),
        media_type=f"image/{match.group(1)}",
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


@router.get("/results", response_model=Results, response_model_by_alias=True, response_model_exclude_none=True)
def results(tour: int | None = None, db: Session = Depends(get_db)):
    """Résultats d'un tour, uniquement après publication par la CEEI (§11)."""
    e = current_election(db)
    if not e:
        return Results(published=False)
    return public_results(db, e, tour)
