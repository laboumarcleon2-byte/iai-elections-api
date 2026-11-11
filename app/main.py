"""Point d'entrée de l'API IAI-Togo Élections."""

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.routers import ceei, ceei_auth, public, vote

settings = get_settings()

app = FastAPI(
    title="IAI-Togo Élections — API",
    version="0.1.0",
    # La documentation interactive n'est pas exposée en production.
    docs_url=None if settings.is_production else "/api/docs",
    redoc_url=None,
    openapi_url=None if settings.is_production else "/api/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,  # cookie de session de l'administrateur CEEI
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
)


app.include_router(public.router)
app.include_router(vote.router)
app.include_router(ceei_auth.router)
app.include_router(ceei.router)


@app.get("/api/sante", tags=["diagnostic"])
def sante(db: Session = Depends(get_db)) -> dict:
    """Vérifie que l'API répond et que la base de données est joignable."""
    db.execute(text("SELECT 1"))
    return {"api": "ok", "base": "ok", "environnement": settings.environment}
