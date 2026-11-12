"""Configuration des tests : base SQLite en mémoire, jamais la base Neon."""

import os

os.environ["DATABASE_URL"] = "sqlite://"  # avant tout import de l'application
# Jamais d'envoi réel d'e-mail pendant les tests, même si .env contient des identifiants Gmail.
os.environ["SMTP_HOST"] = ""
os.environ["SMTP_USER"] = ""
os.environ["SMTP_PASSWORD"] = ""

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


# ---------------------------------------------------------------- Scénario d'élection complet

from datetime import UTC, datetime, timedelta  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.db import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Candidate, Student  # noqa: E402
from app.security import login_limiter, token_limiter, totp_limiter  # noqa: E402


# Codes de connexion « envoyés » pendant les tests (aucun e-mail réel) : le dernier est SENT_CODES[-1].
SENT_CODES: list[dict] = []


@pytest.fixture(autouse=True)
def _codes_de_connexion(monkeypatch):
    from app import mailer

    SENT_CODES.clear()

    def capture(to, first_name, code, minutes):
        SENT_CODES.append({"to": to, "code": code, "minutes": minutes})
        return True

    monkeypatch.setattr(mailer, "deliver_login_code", capture)
    yield


@pytest.fixture(autouse=True)
def _reset_limiters():
    for limiter in (token_limiter, login_limiter, totp_limiter):
        limiter.reset()
    yield


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def scrutin(db):
    """Élection 2027 ouverte, 4 étudiants (dont 1 membre de la CEEI), 2 candidats président, jetons générés."""
    from app.manage import generate_invitations, init_election
    from app.elections import current_election, current_round

    now = datetime.now(UTC)
    election = init_election(db, 2027, now - timedelta(hours=1), now + timedelta(days=1))
    students = [
        Student(last_name="AGBEKO", first_names="Kossi", phone="+22890000001", email="kossi@example.com", filiere="GLSI", niveau="Licence 3"),
        Student(last_name="MENSAH", first_names="Afi Ama", phone="+22890000002", email="afi@example.com", filiere="TC", niveau="Licence 1"),
        Student(last_name="DOGBE", first_names="Yao", phone="+22890000003", email="yao@example.com", filiere="ASR", niveau="Licence 3"),
        Student(last_name="LAWSON", first_names="Essi", phone="+22890000004", email="essi@example.com", filiere="TC", niveau="Licence 2", is_ceei_member=True),
    ]
    db.add_all(students)
    c1 = Candidate(election_id=election.id, position_id="president", first_name="Edem", last_name="KPODAR", filiere="GLSI", niveau="Licence 3")
    c2 = Candidate(election_id=election.id, position_id="president", first_name="Selom", last_name="AYITE", filiere="ASR", niveau="Licence 3")
    db.add_all([c1, c2])
    db.commit()
    r = current_round(db, current_election(db))
    tokens = {s.email: t for s, t in generate_invitations(db, r)}
    return {"election": election, "round": r, "tokens": tokens, "c1": c1, "c2": c2}
