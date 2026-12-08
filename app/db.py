"""Connexion à la base de données (SQLAlchemy 2)."""

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    pass


def make_engine(url: str, settings=None):
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    settings = settings or get_settings()
    # Neon met la base en veille après 5 minutes sans activité et coupe alors les connexions.
    # Une connexion de moins de 4 minutes a donc forcément servi pendant que la base était active :
    # pool_recycle=240 suffit, sans « ping » avant chaque requête (un aller-retour réseau de moins).
    # Taille du pool : DB_POOL_SIZE / DB_MAX_OVERFLOW (5 + 5 par défaut, adapté à Vercel où plusieurs copies
    # de l'API se partagent la charge ; plus grand sur Railway, où une seule copie reçoit tous les votes).
    return create_engine(
        url, pool_pre_ping=False, pool_recycle=240, pool_size=settings.db_pool_size, max_overflow=settings.db_max_overflow
    )


engine = make_engine(get_settings().sqlalchemy_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """Dépendance FastAPI : une session par requête, toujours refermée."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
