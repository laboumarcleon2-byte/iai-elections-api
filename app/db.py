"""Connexion à la base de données (SQLAlchemy 2)."""

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    pass


def make_engine(url: str):
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    # Neon met la base en veille après 5 minutes sans activité et coupe alors les connexions.
    # Une connexion de moins de 4 minutes a donc forcément servi pendant que la base était active :
    # pool_recycle=240 suffit, sans « ping » avant chaque requête (un aller-retour réseau de moins).
    return create_engine(url, pool_pre_ping=False, pool_recycle=240, pool_size=5, max_overflow=5)


engine = make_engine(get_settings().sqlalchemy_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """Dépendance FastAPI : une session par requête, toujours refermée."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
