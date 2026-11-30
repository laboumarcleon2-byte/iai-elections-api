"""Envoi par l'API HTTPS de Brevo (hébergeurs qui bloquent le SMTP, comme Railway). Aucun appel réseau réel."""

import io
import json
import urllib.error
from datetime import UTC, datetime

import pytest

from app import mail_brevo, mailer
from app.config import get_settings

VRAI_ENVOI_DU_CODE = mailer.deliver_login_code  # capturée avant la substitution faite par conftest.py


class FakeBrevo:
    """Remplace urllib.request.urlopen : enregistre les requêtes et renvoie les réponses programmées."""

    def __init__(self):
        self.requests: list = []
        self.responses: list = []  # (code HTTP, corps JSON) ou exception, consommés dans l'ordre ; défaut : 201

    def __call__(self, request, timeout=None):
        body = json.loads(request.data) if request.data else None
        self.requests.append({"url": request.full_url, "method": request.get_method(), "headers": dict(request.header_items()), "body": body})
        outcome = self.responses.pop(0) if self.responses else (201, {"messageId": "<x@brevo>"})
        if isinstance(outcome, Exception):
            raise outcome
        code, payload = outcome
        data = json.dumps(payload).encode()
        if code >= 400:
            raise urllib.error.HTTPError(request.full_url, code, "erreur", {}, io.BytesIO(data))
        return io.BytesIO(data)


@pytest.fixture
def brevo(monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "xkeysib-test")
    monkeypatch.setenv("MAIL_FROM", "CEEI IAI-Togo <ceei@example.com>")
    monkeypatch.setenv("SMTP_HOST", "")
    monkeypatch.setenv("SMTP_USER", "")
    monkeypatch.setenv("SMTP_PASSWORD", "")
    monkeypatch.setenv("FRONTEND_URL", "https://vote.example")
    get_settings.cache_clear()
    fake = FakeBrevo()
    monkeypatch.setattr(mail_brevo.urllib.request, "urlopen", fake)
    monkeypatch.setattr(mailer.time, "sleep", lambda s: None)
    yield fake
    get_settings.cache_clear()


def _invitation(to="afi@example.com"):
    return mailer.build_invitation(to, "Afi", "jeton-secret", "Élections du Comité 2027", 1, datetime(2027, 3, 10, 18, tzinfo=UTC))


def test_brevo_active_l_envoi_sans_smtp(brevo):
    assert get_settings().mail_enabled


def test_envoi_reussi_par_l_api(brevo):
    ((_, erreur),) = mailer.send_all([_invitation()], pause_seconds=0)

    assert erreur is None
    req = brevo.requests[0]
    assert req["url"] == "https://api.brevo.com/v3/smtp/email" and req["method"] == "POST"
    assert req["headers"]["Api-key"] == "xkeysib-test"
    body = req["body"]
    assert body["sender"] == {"name": "CEEI IAI-Togo", "email": "ceei@example.com"}
    assert body["to"] == [{"email": "afi@example.com"}]
    assert body["subject"].startswith("Votre invitation à voter")
    assert "https://vote.example/vote#jeton-secret" in body["htmlContent"]
    assert "NE TRANSFÉREZ PAS" in body["textContent"]


def test_adresse_refusee_est_rejetee_sans_nouvel_essai(brevo):
    brevo.responses = [(400, {"code": "invalid_parameter", "message": "email is not valid in to"})]

    ((_, erreur),) = mailer.send_all([_invitation("pas-une-adresse")], pause_seconds=0)

    assert erreur == "rejetee" and len(brevo.requests) == 1


def test_echec_temporaire_puis_reussite(brevo):
    brevo.responses = [(429, {"message": "too many requests"}), (502, {}), (201, {"messageId": "<ok>"})]

    ((_, erreur),) = mailer.send_all([_invitation()], pause_seconds=0)

    assert erreur is None and len(brevo.requests) == 3


def test_echec_temporaire_persistant(brevo):
    brevo.responses = [urllib.error.URLError("hors ligne")] * 3

    ((_, erreur),) = mailer.send_all([_invitation()], pause_seconds=0)

    assert erreur.startswith("erreur:")


@pytest.mark.parametrize("code,payload", [(401, {"code": "unauthorized"}), (400, {"code": "invalid_parameter", "message": "sender is not valid"})])
def test_cle_ou_expediteur_refuses_arretent_tout(brevo, code, payload):
    brevo.responses = [(code, payload)]

    with pytest.raises(mailer.MailNotConfigured):
        mailer.send_all([_invitation(), _invitation("kossi@example.com")], pause_seconds=0)


def test_liste_vide_verifie_la_cle(brevo):
    brevo.responses = [(401, {"code": "unauthorized"})]

    with pytest.raises(mailer.MailNotConfigured):
        mailer.send_all([])
    assert brevo.requests[0]["url"] == "https://api.brevo.com/v3/account"


def test_code_de_connexion_par_brevo(brevo, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    get_settings.cache_clear()

    assert VRAI_ENVOI_DU_CODE("admin@example.com", "Ama", "123456", 10) is True
    assert "123456" in brevo.requests[0]["body"]["subject"]


def test_code_de_connexion_echec_brevo(brevo):
    brevo.responses = [urllib.error.URLError("hors ligne")] * 3

    assert VRAI_ENVOI_DU_CODE("admin@example.com", "Ama", "123456", 10) is False
