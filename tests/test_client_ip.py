"""Adresse IP du visiteur (limitation anti-abus) : seuls les en-têtes posés par une source de confiance comptent."""

from types import SimpleNamespace

import pytest

from app import security
from app.config import Settings

SECRET = "r" * 40


def requete(headers: dict[str, str], hote: str = "10.0.0.9"):
    return SimpleNamespace(headers={k.lower(): v for k, v in headers.items()}, client=SimpleNamespace(host=hote))


@pytest.fixture
def relais(monkeypatch):
    """Configure le secret de relais et simule un hébergement hors Vercel."""

    def _set(secret: str | None):
        monkeypatch.delenv("VERCEL", raising=False)
        monkeypatch.setattr(security, "get_settings", lambda: Settings(relay_secret=secret))

    return _set


def test_relais_authentifie_transmet_ip_du_visiteur(relais):
    relais(SECRET)
    r = requete({"x-relais-secret": SECRET, "x-client-ip": "41.207.1.2", "x-real-ip": "76.76.21.1"})
    assert security.client_ip(r) == "41.207.1.2"


def test_relais_avec_mauvais_secret_est_ignore(relais):
    relais(SECRET)
    r = requete({"x-relais-secret": "faux", "x-client-ip": "1.2.3.4", "x-real-ip": "203.0.113.7"})
    assert security.client_ip(r) == "203.0.113.7"


def test_sans_secret_configure_x_client_ip_est_ignore(relais):
    relais(None)
    r = requete({"x-relais-secret": "", "x-client-ip": "1.2.3.4", "x-real-ip": "203.0.113.7"})
    assert security.client_ip(r) == "203.0.113.7"


def test_en_tetes_falsifiables_ignores_hors_vercel(relais):
    """Un appel direct à l'API ne peut pas choisir son adresse avec x-vercel-forwarded-for ou x-forwarded-for."""
    relais(SECRET)
    r = requete({"x-vercel-forwarded-for": "1.1.1.1", "x-forwarded-for": "2.2.2.2"}, hote="198.51.100.4")
    assert security.client_ip(r) == "198.51.100.4"


def test_sur_vercel_l_en_tete_de_la_plateforme_reste_utilise(relais, monkeypatch):
    relais(None)
    monkeypatch.setenv("VERCEL", "1")
    r = requete({"x-vercel-forwarded-for": "41.207.1.2", "x-real-ip": "76.76.21.1"})
    assert security.client_ip(r) == "41.207.1.2"


def test_production_hors_vercel_exige_le_secret_de_relais(monkeypatch):
    monkeypatch.delenv("VERCEL", raising=False)
    base = dict(environment="production", database_url="postgresql://x/y", session_secret="s" * 40, cors_origins=["https://a.example"])
    with pytest.raises(RuntimeError, match="RELAY_SECRET"):
        Settings(**base).check_production()
    with pytest.raises(RuntimeError, match="RELAY_SECRET"):
        Settings(**base, relay_secret="court").check_production()
    Settings(**base, relay_secret=SECRET).check_production()
