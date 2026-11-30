"""Briques de sécurité (cahier des charges §6.1, §6.4, §10.3, §16).

- Mots de passe : Argon2id.
- Double authentification : TOTP (application Google Authenticator, Aegis…).
- Jetons d'invitation : 256 bits aléatoires, seule leur empreinte SHA-256 est stockée.
- Sessions de l'administrateur : jetons signés HMAC-SHA256, portant compte et expiration.
- Limitation des tentatives (anti-force brute).
"""

import base64
import hashlib
import hmac
import os
import secrets
import time

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.config import get_settings

# ---------------------------------------------------------------- Mots de passe

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


# Empreinte factice : on vérifie quand même un mot de passe pour un compte inexistant,
# pour que le temps de réponse ne révèle pas si l'adresse existe.
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


# ---------------------------------------------------------------- Double authentification (TOTP)


def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="IAI-Togo Élections (CEEI)")


def verify_totp(secret: str, code: str) -> bool:
    code = "".join(ch for ch in code if ch.isdigit())
    # valid_window=1 : tolère un décalage d'horloge de 30 secondes.
    return len(code) == 6 and pyotp.TOTP(secret).verify(code, valid_window=1)


# ---------------------------------------------------------------- Jetons d'invitation


def new_voting_token() -> str:
    """Jeton envoyé dans le lien d'invitation (§6.1) : 256 bits, imprévisible."""
    return secrets.token_urlsafe(32)


def hash_voting_token(token: str) -> str:
    """Seule cette empreinte est stockée : une fuite de la base ne donne aucun lien utilisable."""
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------------- Jetons de session signés


def _sign(payload: str) -> str:
    key = get_settings().session_secret.encode()
    return base64.urlsafe_b64encode(hmac.new(key, payload.encode(), hashlib.sha256).digest()).rstrip(b"=").decode()


def new_login_code() -> str:
    """Code de connexion à 6 chiffres envoyé par e-mail."""
    return f"{secrets.randbelow(1_000_000):06d}"


def login_code_tag(admin_id: str, salt: str, code: str) -> str:
    """Empreinte du code liée au compte et à cette tentative : sans la clé du serveur, impossible de la
    retrouver, même en essayant le million de codes possibles."""
    return _sign(f"code:{admin_id}:{salt}:{code}")


def issue_signed(kind: str, subject: str, ttl_seconds: int) -> str:
    """« type.sujet.expiration.aléa.signature » : vérifiable par n'importe quel serveur, infalsifiable."""
    payload = f"{kind}.{subject}.{int(time.time()) + ttl_seconds}.{secrets.token_urlsafe(9)}"
    return f"{payload}.{_sign(payload)}"


def verify_signed(token: str | None, kind: str) -> str | None:
    if not token:
        return None
    parts = token.split(".")
    if len(parts) != 5:
        return None
    k, subject, exp, _nonce, signature = parts
    expected = _sign(".".join(parts[:4]))
    if k != kind or not hmac.compare_digest(signature, expected):
        return None
    if not exp.isdigit() or int(exp) < time.time():
        return None
    return subject


# ---------------------------------------------------------------- Limitation des tentatives


class RateLimiter:
    """Fenêtre glissante partagée par toutes les instances de l'API (compteurs en base)."""

    def __init__(self, bucket: str, max_attempts: int, window_seconds: int):
        self.bucket = bucket
        self.max_attempts = max_attempts
        self.window = window_seconds

    def hit(self, db, key: str) -> bool:
        """Enregistre une tentative ; renvoie False si la limite est dépassée."""
        from datetime import UTC, datetime, timedelta

        from sqlalchemy import delete, func, select

        from app.models import RateLimitHit

        now = datetime.now(UTC)
        key_hash = hashlib.sha256(f"{self.bucket}:{key}".encode()).hexdigest()
        recent = db.scalar(
            select(func.count())
            .select_from(RateLimitHit)
            .where(RateLimitHit.bucket == self.bucket, RateLimitHit.key_hash == key_hash, RateLimitHit.at > now - timedelta(seconds=self.window))
        )
        if recent >= self.max_attempts:
            return False
        db.add(RateLimitHit(bucket=self.bucket, key_hash=key_hash, at=now))
        db.execute(delete(RateLimitHit).where(RateLimitHit.at < now - timedelta(days=1)))
        db.commit()
        return True


RELAY_SECRET_HEADER = "x-relais-secret"
RELAY_CLIENT_IP_HEADER = "x-client-ip"


def _first(value: str | None) -> str | None:
    return (value.split(",")[0].strip() or None) if value else None


def client_ip(request) -> str:
    """Adresse IP du visiteur, utilisée par la limitation anti-abus.

    Le navigateur passe par le relais Next.js (/api/backend) : vue de l'API, l'adresse est celle du relais,
    la même pour tous. Le relais transmet donc l'adresse du visiteur dans x-client-ip, avec le secret
    RELAY_SECRET pour prouver qu'il est bien le relais. Sinon, seuls comptent les en-têtes que la
    plateforme d'hébergement réécrit elle-même (impossibles à falsifier par un appel direct) :
    x-vercel-forwarded-for sur Vercel, x-real-ip sur Railway. x-forwarded-for n'est jamais lu :
    un client peut y ajouter ce qu'il veut.
    """
    headers = request.headers
    secret = get_settings().relay_secret
    sent = headers.get(RELAY_SECRET_HEADER)
    if secret and sent and hmac.compare_digest(sent, secret):
        relayed = _first(headers.get(RELAY_CLIENT_IP_HEADER))
        if relayed:
            return relayed
    trusted = ("x-vercel-forwarded-for", "x-real-ip") if os.environ.get("VERCEL") else ("x-real-ip",)
    for header in trusted:
        value = _first(headers.get(header))
        if value:
            return value
    return request.client.host if request.client else "inconnu"


# §6.4 : tentatives de lien invalide par adresse IP. Tout le campus peut sortir sur Internet par la MÊME
# adresse IP : 10 essais (exemple du cahier) bloqueraient tous les étudiants après quelques liens mal copiés.
# 50 par 15 minutes reste sans effet sur une attaque : un lien compte 256 bits, impossibles à deviner.
token_limiter = RateLimiter("jeton", 50, 15 * 60)
# Connexion administrateur : 10 essais de mot de passe par 15 minutes et par IP, 5 codes par étape.
login_limiter = RateLimiter("connexion", 10, 15 * 60)
totp_limiter = RateLimiter("code", 5, 10 * 60)
