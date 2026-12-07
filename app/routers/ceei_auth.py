"""Connexion de l'administrateur CEEI : mot de passe, puis code à 6 chiffres reçu par e-mail (§10.3, §16).

Cookies httpOnly signés : `ceei_pre` (10 min, entre les deux étapes ; il porte l'empreinte du code,
jamais le code) et `ceei_session` (30 min). Aucun état côté serveur : fonctionne sur plusieurs instances.
Mêmes routes et mêmes réponses que le faux backend du frontend.
"""

import hmac
import secrets
import time
import uuid

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import AdminUser, AuditLog
from app.schemas import AccountOut, LoginIn, TotpIn
from app import mailer
from app.security import (
    client_ip,
    DUMMY_HASH,
    issue_signed,
    login_code_tag,
    login_limiter,
    new_login_code,
    totp_limiter,
    verify_password,
    verify_signed,
)

router = APIRouter(prefix="/api/ceei", tags=["ceei"])

PRE_COOKIE, SESSION_COOKIE = "ceei_pre", "ceei_session"
PRE_TTL, SESSION_TTL = 10 * 60, 30 * 60
# La session se prolonge tant que l'administrateur est actif, mais jamais au-delà de 8 h après la connexion.
SESSION_MAX_AGE = 8 * 3600


def _session_parts(token: str | None) -> tuple[str, int] | None:
    """Session signée « compte_heure de connexion » ; None si absente, falsifiée ou expirée.

    Séparateur « _ » : le serveur Next.js réencode les cookies qu'il relaie (« : » deviendrait « %3A »
    et la signature ne correspondrait plus) ; « _ » n'est jamais réencodé."""
    subject = verify_signed(token, "ses")
    if not subject:
        return None
    admin_id, _, auth_time = subject.partition("_")
    return admin_id, int(auth_time) if auth_time.isdigit() else 0


def _issue_session(response: Response, admin_id: str, auth_time: int) -> None:
    _set_cookie(response, SESSION_COOKIE, issue_signed("ses", f"{admin_id}_{auth_time}", SESSION_TTL), SESSION_TTL)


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


def account_out(a: AdminUser) -> AccountOut:
    return AccountOut(id=str(a.id), email=a.email, first_name=a.first_name, last_name=a.last_name, role=a.role, permissions=list(a.permissions or []))


def current_admin(db: Session = Depends(get_db), ceei_session: str | None = Cookie(default=None)) -> AdminUser:
    """Dépendance des routes CEEI : session signée valide et compte actif."""
    parts = _session_parts(ceei_session)
    try:
        admin = db.get(AdminUser, uuid.UUID(parts[0])) if parts else None
    except ValueError:
        admin = None
    if admin is None or not admin.is_active:
        raise HTTPException(401, detail="non_connecte")
    return admin


@router.post("/login", dependencies=[Depends(csrf_guard)])
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    if not login_limiter.hit(db, client_ip(request)):
        raise HTTPException(429, detail="trop_de_tentatives")
    admin = db.scalar(select(AdminUser).where(AdminUser.email == body.email.strip().lower()))
    # Vérification même pour un compte inexistant : le temps de réponse ne révèle rien.
    ok = verify_password(admin.password_hash if admin else DUMMY_HASH, body.password)
    if not admin or not ok or not admin.is_active:
        raise HTTPException(401, detail="identifiants_invalides")
    from app.ceei import daily_quota_left, record_mail_sent

    if daily_quota_left(db) <= 0:  # même limite quotidienne que les invitations (Brevo : 300 e-mails par jour)
        raise HTTPException(429, detail="limite_journaliere")
    code, salt = new_login_code(), secrets.token_urlsafe(9)
    if not mailer.deliver_login_code(admin.email, admin.first_name, code, PRE_TTL // 60):
        raise HTTPException(503, detail="envoi_code_impossible")
    record_mail_sent(db, "code_connexion")
    subject = f"{admin.id}:{salt}:{login_code_tag(str(admin.id), salt, code)}"
    _set_cookie(response, PRE_COOKIE, issue_signed("pre", subject, PRE_TTL), PRE_TTL)
    return {"step": "2fa"}


@router.post("/2fa", dependencies=[Depends(csrf_guard)])
def second_factor(body: TotpIn, response: Response, db: Session = Depends(get_db), ceei_pre: str | None = Cookie(default=None)):
    parts = (verify_signed(ceei_pre, "pre") or "").split(":")
    if len(parts) != 3:
        raise HTTPException(401, detail="code_invalide")
    admin_id, salt, tag = parts
    try:
        admin = db.get(AdminUser, uuid.UUID(admin_id))
    except ValueError:
        admin = None
    if admin is None or not admin.is_active:
        raise HTTPException(401, detail="code_invalide")
    if not totp_limiter.hit(db, ceei_pre or ""):  # 5 codes au plus par étape de connexion
        raise HTTPException(429, detail="trop_de_tentatives")
    code = "".join(ch for ch in body.code if ch.isdigit())
    if not hmac.compare_digest(login_code_tag(admin_id, salt, code), tag):
        raise HTTPException(401, detail="code_invalide")
    response.delete_cookie(PRE_COOKIE, path="/")
    _issue_session(response, str(admin.id), int(time.time()))
    db.add(AuditLog(actor=f"{admin.first_name} {admin.last_name}", action="Connexion", detail="Connexion avec double authentification (code reçu par e-mail)."))
    db.commit()
    return {"ok": True}


@router.post("/logout", dependencies=[Depends(csrf_guard)])
def logout(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me", response_model=AccountOut, response_model_by_alias=True)
def me(admin: AdminUser = Depends(current_admin)):
    return account_out(admin)


@router.post("/session/refresh", dependencies=[Depends(csrf_guard)])
def refresh_session(response: Response, admin: AdminUser = Depends(current_admin), ceei_session: str | None = Cookie(default=None)):
    """Prolonge la session de 30 minutes après une activité de l'administrateur (clic, saisie…).

    Appelée par l'écran, jamais par les actualisations automatiques : sans activité, la session expire.
    """
    _, auth_time = _session_parts(ceei_session)  # type: ignore[misc]  # current_admin a validé la session
    if time.time() - auth_time > SESSION_MAX_AGE:
        response.delete_cookie(SESSION_COOKIE, path="/")
        raise HTTPException(401, detail="session_trop_longue")
    _issue_session(response, str(admin.id), auth_time)
    return {"ok": True, "expiresIn": SESSION_TTL}
