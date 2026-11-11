"""Données publiques : élection en cours et résultats publiés (§3.4, §11)."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db import get_db
from app.elections import current_election, current_round, public_election, public_results
from app.schemas import PublicElection, Results

router = APIRouter(prefix="/api", tags=["public"])


@router.get("/election", response_model=PublicElection, response_model_by_alias=True)
def election(db: Session = Depends(get_db)):
    e = current_election(db)
    r = current_round(db, e) if e else None
    if not e or not r:
        raise HTTPException(404, detail="aucune_election")
    return public_election(db, e, r)


@router.get("/results", response_model=Results, response_model_by_alias=True, response_model_exclude_none=True)
def results(tour: int | None = None, db: Session = Depends(get_db)):
    """Résultats d'un tour, uniquement après publication par la CEEI (§11)."""
    e = current_election(db)
    if not e:
        return Results(published=False)
    return public_results(db, e, tour)
