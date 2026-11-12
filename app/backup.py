"""Sauvegarde chiffrée et restauration de contrôle de la base (cahier des charges §16, §18, §19).

Le fichier contient des données personnelles : il est chiffré (Fernet = AES-128 + HMAC, clé dérivée de la
phrase de passe par PBKDF2-SHA256, 600 000 itérations). Sans la phrase de passe, il est illisible.

Format : « IAIBAK1 » + sel (16 octets) + jeton Fernet d'un JSON compressé :
{"format": 1, "cree_le": …, "revision": "0007", "tables": {"students": [{…}, …], …}}
"""

import base64
import gzip
import json
import os
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import Engine, MetaData, func, insert, inspect, select, text
from sqlalchemy.orm import Session

from app.db import Base

MAGIC = b"IAIBAK1"
ITERATIONS = 600_000


class BackupError(RuntimeError):
    pass


# ---------------------------------------------------------------- Chiffrement


def _fernet(passphrase: str, salt: bytes):
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    if len(passphrase) < 12:
        raise BackupError("La phrase de passe doit contenir au moins 12 caractères.")
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITERATIONS)
    return Fernet(base64.urlsafe_b64encode(kdf.derive(passphrase.encode())))


def encrypt(payload: dict, passphrase: str) -> bytes:
    salt = os.urandom(16)
    raw = gzip.compress(json.dumps(payload, ensure_ascii=False, default=_json_default).encode())
    return MAGIC + salt + _fernet(passphrase, salt).encrypt(raw)


def decrypt(blob: bytes, passphrase: str) -> dict:
    from cryptography.fernet import InvalidToken

    if not blob.startswith(MAGIC):
        raise BackupError("Ce fichier n'est pas une sauvegarde IAI-Togo Élections.")
    salt, token = blob[len(MAGIC) : len(MAGIC) + 16], blob[len(MAGIC) + 16 :]
    try:
        return json.loads(gzip.decompress(_fernet(passphrase, salt).decrypt(token)))
    except InvalidToken:
        raise BackupError("Phrase de passe incorrecte, ou fichier modifié ou abîmé.") from None


def _json_default(value):
    if isinstance(value, datetime):
        return {"__dt__": (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()}
    if isinstance(value, date):
        return {"__date__": value.isoformat()}
    if isinstance(value, uuid.UUID):
        return {"__uuid__": str(value)}
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, bytes):
        return {"__b64__": base64.b64encode(value).decode()}
    raise TypeError(f"Type non sauvegardable : {type(value)}")


def _revive(value):
    if isinstance(value, dict):
        if "__dt__" in value:
            return datetime.fromisoformat(value["__dt__"])
        if "__date__" in value:
            return date.fromisoformat(value["__date__"])
        if "__uuid__" in value:
            return uuid.UUID(value["__uuid__"])
        if "__b64__" in value:
            return base64.b64decode(value["__b64__"])
    return value


# ---------------------------------------------------------------- Sauvegarde et restauration


def _tables():
    return Base.metadata.sorted_tables  # ordre compatible avec les clés étrangères


def snapshot(db: Session) -> dict:
    """Copie de toutes les tables de l'application, dans l'ordre des dépendances."""
    try:
        revision = db.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except Exception:  # base créée sans Alembic (tests, base de test locale)
        db.rollback()
        revision = None
    tables = {t.name: [dict(row._mapping) for row in db.execute(select(t))] for t in _tables()}
    return {"format": 1, "cree_le": datetime.now(UTC).isoformat(), "revision": revision, "tables": tables}


def counts_of(payload: dict) -> dict[str, int]:
    return {name: len(rows) for name, rows in payload["tables"].items()}


def database_counts(engine: Engine) -> dict[str, int]:
    with engine.connect() as conn:
        return {t.name: conn.execute(select(func.count()).select_from(t)).scalar() or 0 for t in _tables()}


def restore(payload: dict, engine: Engine) -> dict[str, int]:
    """Restaure la sauvegarde dans une base VIDE (refus si elle contient déjà des données)."""
    if payload.get("format") != 1:
        raise BackupError("Format de sauvegarde inconnu.")
    existing = set(inspect(engine).get_table_names())
    if existing & {t.name for t in _tables()} and any(database_counts(engine).values()):
        raise BackupError("La base de destination contient déjà des données : restauration refusée.")
    Base.metadata.create_all(engine)
    meta = MetaData()
    meta.reflect(engine)
    with engine.begin() as conn:
        for t in _tables():
            rows = payload["tables"].get(t.name, [])
            if rows:
                conn.execute(insert(t), [{k: _revive(v) for k, v in row.items()} for row in rows])
        if payload.get("revision"):
            conn.execute(text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)"))
            conn.execute(text("DELETE FROM alembic_version"))
            conn.execute(text("INSERT INTO alembic_version (version_num) VALUES (:v)"), {"v": payload["revision"]})
    return database_counts(engine)
