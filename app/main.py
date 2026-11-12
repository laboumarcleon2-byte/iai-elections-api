"""Point d'entrée de l'API IAI-Togo Élections."""

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.routers import ceei, ceei_auth, public, taches, vote
from app.security import client_ip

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


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """Erreurs au format attendu par le frontend : {"error": "code"} (et "detail", format FastAPI)."""
    code = exc.detail if isinstance(exc.detail, str) else "erreur"
    return JSONResponse({"error": code, "detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Pas de renvoi des valeurs reçues (elles peuvent contenir un jeton ou un mot de passe).
    champs = [".".join(str(p) for p in e.get("loc", [])[1:]) for e in exc.errors()]
    return JSONResponse({"error": "requete_invalide", "detail": "requete_invalide", "champs": champs}, status_code=422)


app.include_router(public.router)
app.include_router(vote.router)
app.include_router(ceei_auth.router)
app.include_router(ceei.router)
app.include_router(taches.router)


@app.get("/api/sante", tags=["diagnostic"])
def sante(request: Request, db: Session = Depends(get_db)) -> dict:
    """Vérifie que l'API répond et que la base de données est joignable.

    « votre_ip » : l'adresse sous laquelle l'API voit le visiteur (celle utilisée par la limitation
    anti-abus). Elle doit être celle du visiteur, pas celle du relais Vercel.
    """
    db.execute(text("SELECT 1"))
    return {"api": "ok", "base": "ok", "environnement": settings.environment, "votre_ip": client_ip(request)}
