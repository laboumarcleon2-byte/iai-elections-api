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
import secrets
import threading
import time
from collections import defaultdict, deque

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
    """Fenêtre glissante en mémoire. Suffit pour un seul serveur ; à déplacer dans Redis si l'API est répliquée."""

    def __init__(self, max_attempts: int, window_seconds: int):
        self.max_attempts = max_attempts
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str) -> bool:
        """Enregistre une tentative ; renvoie False si la limite est dépassée."""
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            if len(hits) >= self.max_attempts:
                return False
            hits.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


# §6.4 : 10 tentatives de jeton invalide par 15 minutes et par adresse IP.
token_limiter = RateLimiter(10, 15 * 60)
# Connexion administrateur : 10 essais de mot de passe par 15 minutes et par IP, 5 codes 2FA par étape.
login_limiter = RateLimiter(10, 15 * 60)
totp_limiter = RateLimiter(5, 5 * 60)
