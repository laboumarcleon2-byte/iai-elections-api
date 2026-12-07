"""Quota quotidien d'e-mails commun aux invitations et aux codes de connexion CEEI (Brevo : 300 par jour au total)."""

import pytest

from app.ceei import daily_quota_left
from app.config import get_settings
from app.manage import create_admin

from .conftest import SENT_CODES

MDP = "un-mot-de-passe-solide-2027"


@pytest.fixture
def admin(db):
    return create_admin(db, "admin@ceei.example", MDP, "Mawuena", "adzogble")


@pytest.fixture
def limite(monkeypatch):
    def _set(n: int):
        monkeypatch.setenv("MAIL_DAILY_LIMIT", str(n))
        get_settings.cache_clear()

    yield _set
    get_settings.cache_clear()


def _login(client, ip):
    return client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": MDP}, headers={"x-real-ip": ip})


def test_chaque_code_de_connexion_reduit_le_quota_des_invitations(client, admin, db, limite):
    limite(10)
    assert daily_quota_left(db) == 10

    assert _login(client, "203.0.113.1").json() == {"step": "2fa"}
    assert _login(client, "203.0.113.2").json() == {"step": "2fa"}

    assert daily_quota_left(db) == 8


def test_code_refuse_quand_le_quota_du_jour_est_epuise(client, admin, limite):
    limite(1)
    assert _login(client, "203.0.113.1").status_code == 200
    envoyes = len(SENT_CODES)

    res = _login(client, "203.0.113.2")

    assert res.status_code == 429 and res.json()["detail"] == "limite_journaliere"
    assert len(SENT_CODES) == envoyes  # aucun e-mail tenté au-delà de la limite


def test_mot_de_passe_faux_ne_consomme_pas_le_quota(client, admin, db, limite):
    limite(5)
    client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": "faux"}, headers={"x-real-ip": "203.0.113.9"})
    assert daily_quota_left(db) == 5
