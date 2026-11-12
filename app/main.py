"""Point d'entrée de l'API IAI-Togo Élections."""

import time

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
settings.check_production()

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


# Pages publiques (élection, résultats) : le CDN de Vercel garde la réponse 10 s, 1 000 visiteurs ne
# déclenchent donc pas 1 000 requêtes. Jamais pour le vote, l'espace CEEI ni les tâches (données personnelles).
PUBLIC_CACHE = ("/api/election", "/api/results")
PRIVATE = ("/api/vote", "/api/ceei", "/api/taches")


@app.middleware("http")
async def headers(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    # Temps passé dans l'API (sans le réseau) : mesuré par les simulations de charge.
    response.headers["Server-Timing"] = f"app;dur={(time.perf_counter() - start) * 1000:.1f}"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    path = request.url.path
    if path.startswith(PRIVATE):
        response.headers["Cache-Control"] = "no-store"
    elif path in PUBLIC_CACHE and response.status_code == 200:
        response.headers["Cache-Control"] = "public, max-age=0, s-maxage=10, stale-while-revalidate=20"
    return response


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
