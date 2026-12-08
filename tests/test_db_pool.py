"""Taille du pool de connexions à la base, réglable selon l'hébergement.

Sur Vercel, plusieurs copies de l'API se partagent la charge : 5 + 5 connexions chacune suffisent.
Sur Railway, une seule copie reçoit tout : la simulation de charge a saturé ce pool au pic de 400 votes.
"""

from app.config import Settings
from app.db import make_engine

URL = "postgresql+psycopg://user:pass@example.invalid/db"  # aucune connexion n'est ouverte par create_engine


def test_pool_par_defaut_inchange():
    engine = make_engine(URL, Settings(database_url="postgresql://x/y"))
    assert engine.pool.size() == 5 and engine.pool._max_overflow == 5


def test_pool_reglable_par_variables():
    engine = make_engine(URL, Settings(database_url="postgresql://x/y", db_pool_size=20, db_max_overflow=20))
    assert engine.pool.size() == 20 and engine.pool._max_overflow == 20


def test_sqlite_sans_pool_reglable():
    engine = make_engine("sqlite://", Settings(db_pool_size=20))
    assert engine.dialect.name == "sqlite"
