"""Connexion de l'administrateur CEEI : mot de passe, puis code TOTP (§10.3, §16).

Cookies httpOnly signés : `ceei_pre` (5 min, entre les deux étapes) et `ceei_session` (30 min).
Mêmes routes et mêmes réponses que le faux backend du frontend.
"""

import uuid

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import AdminUser, AuditLog
from app.schemas import AccountOut, LoginIn, TotpIn
from app.security import DUMMY_HASH, issue_signed, login_limiter, totp_limiter, verify_password, verify_signed, verify_totp

router = APIRouter(prefix="/api/ceei", tags=["ceei"])

PRE_COOKIE, SESSION_COOKIE = "ceei_pre", "ceei_session"
PRE_TTL, SESSION_TTL = 5 * 60, 30 * 60


def csrf_guard(request: Request) -> None:
    """Protection CSRF : JSON obligatoire (impossible depuis un formulaire d'un autre site sans pré-vol CORS)
    et, si le navigateur l'indique, origine autorisée."""
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise HTTPException(415, detail="json_requis")
    origin = request.headers.get("origin")
    if origin and origin not in get_settings().cors_origins:
        raise HTTPException(403, detail="origine_refusee")


def _set_cookie(response: Response, name: str, value: str, max_age: int) -> None:
    settings = get_settings()
    response.set_cookie(name, value, max_age=max_age, httponly=True, secure=settings.is_production, samesite="strict", path="/")


def _client(request: Request) -> str:
    return request.client.host if request.client else "inconnu"


def account_out(a: AdminUser) -> AccountOut:
    return AccountOut(id=str(a.id), email=a.email, first_name=a.first_name, last_name=a.last_name, role=a.role, permissions=list(a.permissions or []))


def current_admin(db: Session = Depends(get_db), ceei_session: str | None = Cookie(default=None)) -> AdminUser:
    """Dépendance des routes CEEI : session signée valide et compte actif."""
    subject = verify_signed(ceei_session, "ses")
    admin = db.get(AdminUser, uuid.UUID(subject)) if subject else None
    if admin is None or not admin.is_active:
        raise HTTPException(401, detail="non_connecte")
    return admin


@router.post("/login", dependencies=[Depends(csrf_guard)])
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    if not login_limiter.hit(_client(request)):
        raise HTTPException(429, detail="trop_de_tentatives")
    admin = db.scalar(select(AdminUser).where(AdminUser.email == body.email.strip().lower()))
    # Vérification même pour un compte inexistant : le temps de réponse ne révèle rien.
    ok = verify_password(admin.password_hash if admin else DUMMY_HASH, body.password)
    if not admin or not ok or not admin.is_active:
        raise HTTPException(401, detail="identifiants_invalides")
    _set_cookie(response, PRE_COOKIE, issue_signed("pre", str(admin.id), PRE_TTL), PRE_TTL)
    return {"step": "2fa"}


@router.post("/2fa", dependencies=[Depends(csrf_guard)])
def second_factor(body: TotpIn, response: Response, db: Session = Depends(get_db), ceei_pre: str | None = Cookie(default=None)):
    subject = verify_signed(ceei_pre, "pre")
    admin = db.get(AdminUser, uuid.UUID(subject)) if subject else None
    if admin is None:
        raise HTTPException(401, detail="code_invalide")
    if not totp_limiter.hit(ceei_pre or ""):  # 5 codes au plus par étape de connexion
        raise HTTPException(429, detail="trop_de_tentatives")
    if not verify_totp(admin.totp_secret, body.code):
        raise HTTPException(401, detail="code_invalide")
    response.delete_cookie(PRE_COOKIE, path="/")
    _set_cookie(response, SESSION_COOKIE, issue_signed("ses", str(admin.id), SESSION_TTL), SESSION_TTL)
    db.add(AuditLog(actor=f"{admin.first_name} {admin.last_name}", action="Connexion", detail="Connexion avec double authentification."))
    db.commit()
    return {"ok": True}


@router.post("/logout", dependencies=[Depends(csrf_guard)])
def logout(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me", response_model=AccountOut, response_model_by_alias=True)
def me(admin: AdminUser = Depends(current_admin)):
    return account_out(admin)
