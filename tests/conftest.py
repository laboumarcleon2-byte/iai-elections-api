"""Configuration des tests : base SQLite en mémoire, jamais la base Neon."""

import os

os.environ["DATABASE_URL"] = "sqlite://"  # avant tout import de l'application

from pathlib import Path

import pytest
from openpyxl import Workbook
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models  # noqa: F401
from app.db import Base


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _fk_on(conn, _):  # SQLite n'applique les clés étrangères que si on le demande
        conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture
def xlsx(tmp_path: Path):
    """Fabrique un fichier Excel : xlsx("nom.xlsx", [en-têtes], [lignes], titre=None)."""

    def make(name: str, headers: list, rows: list[list], title: str | None = None) -> Path:
        wb = Workbook()
        ws = wb.active
        if title:
            ws.append([title])
            ws.append([])
        ws.append(headers)
        for r in rows:
            ws.append(r)
        path = tmp_path / name
        wb.save(path)
        return path

    return make


HEADERS = ["Nom", "Prénoms", "Contact", "Adresse e-mail", "Filière", "Niveau"]
