"""Envoi des invitations, avec un faux serveur SMTP (aucun e-mail réel n'est envoyé)."""

from .conftest import SENT_CODES
import smtplib
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app import mailer
from app.config import get_settings
from app.models import VotingToken

VRAI_ENVOI_DU_CODE = mailer.deliver_login_code  # capturée avant toute substitution


class FakeSMTP:
    sent: list = []
    refuse: set[str] = set()

    def __init__(self, host, port, timeout=None):
        assert host == "smtp.test" and port == 587

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        self.tls = True

    def login(self, user, password):
        assert (user, password) == ("ceei@test", "secret")

    def send_message(self, msg):
        if msg["To"] in self.refuse:
            raise smtplib.SMTPRecipientsRefused({msg["To"]: (550, b"inconnu")})
        FakeSMTP.sent.append(msg)
        return {}


@pytest.fixture
def smtp(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.test")
    monkeypatch.setenv("SMTP_USER", "ceei@test")
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.setenv("FRONTEND_URL", "https://vote.example")
    get_settings.cache_clear()
    FakeSMTP.sent, FakeSMTP.refuse = [], set()
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    yield FakeSMTP
    get_settings.cache_clear()


def test_contenu_de_l_invitation(smtp):
    msg = mailer.build_invitation(
        "afi@example.com", "Afi", "JETON-SECRET", "Élections du Comité des étudiants 2027", 1, datetime(2027, 3, 3, 18, 0, tzinfo=UTC)
    )
    text = msg.get_body(("plain",)).get_content()
    html = msg.get_body(("html",)).get_content()
    assert "https://vote.example/vote#JETON-SECRET" in text and "https://vote.example/vote#JETON-SECRET" in html
    assert "JETON-SECRET" not in msg["Subject"]  # jamais de jeton dans le sujet
    assert "mercredi 3 mars 2027 à 18:00" in text
    assert "Bonjour Afi" in text and "ne le transférez à personne" in text


def test_envoi_des_invitations_et_statuts(db, scrutin, smtp):
    from app.manage import generate_invitations

    # On révoque les jetons du scénario pour en régénérer et les envoyer.
    for vt in db.scalars(select(VotingToken)):
        vt.revoked_at = datetime.now(UTC)
    db.commit()
    issued = generate_invitations(db, scrutin["round"])
    smtp.refuse = {"yao@example.com"}
    counts = mailer.deliver_invitations(db, scrutin["round"], issued, "Élections 2027", pause_seconds=0)
    assert counts == {"envoyee": 2, "rejetee": 1, "erreur": 0}
    assert {m["To"] for m in smtp.sent} == {"kossi@example.com", "afi@example.com"}
    statuts = {vt.email_status for vt in db.scalars(select(VotingToken).where(VotingToken.revoked_at.is_(None)))}
    assert statuts == {"envoyee", "rejetee"}


def test_reemission_envoie_le_nouveau_lien(client, db, scrutin, smtp):
    from app.manage import create_admin

    _, secret = create_admin(db, "admin@ceei.example", "un-mot-de-passe-solide-2027", "A", "B")
    client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": "un-mot-de-passe-solide-2027"})
    client.post("/api/ceei/2fa", json={"code": SENT_CODES[-1]["code"]})
    sid = next(r["studentId"] for r in client.get("/api/ceei/invitations").json() if r["email"] == "afi@example.com")
    res = client.post("/api/ceei/reissue", json={"studentId": sid, "reason": "non reçue", "identityVerified": True}).json()
    assert res["emailStatus"] == "envoyee"
    (msg,) = smtp.sent
    assert msg["To"] == "afi@example.com" and msg["Subject"].startswith("Nouvelle invitation")
    assert res["demoLink"].split("#")[1] in msg.get_body(("plain",)).get_content()
    row = next(r for r in client.get("/api/ceei/invitations").json() if r["email"] == "afi@example.com")
    assert row["emailStatus"] == "envoyee" and row["sentAt"]


def test_sans_configuration_pas_d_envoi(db, scrutin):
    with pytest.raises(mailer.MailNotConfigured):
        mailer.send_all([])


def test_contenu_du_code_de_connexion(smtp):
    msg = mailer.build_login_code("admin@ceei.example", "Marc", "042917", 10)
    text = msg.get_body(("plain",)).get_content()
    assert "042917" in text and "10 minutes" in text and "Ne communiquez jamais ce code" in text
    assert msg["To"] == "admin@ceei.example"


def test_envoi_reel_du_code_via_smtp(smtp):
    # Fonction d'origine (les autres tests la remplacent par une capture) et faux serveur SMTP.
    assert VRAI_ENVOI_DU_CODE("admin@ceei.example", "Marc", "123456", 10) is True
    assert smtp.sent[-1]["Subject"] == "Code de connexion CEEI : 123456"


def test_logo_integre_aux_emails(smtp):
    for msg in (
        mailer.build_invitation("a@example.com", "Afi", "JETON", "Élections 2027", 1, datetime(2027, 3, 3, 18, 0, tzinfo=UTC)),
        mailer.build_login_code("a@example.com", "Marc", "123456", 10),
    ):
        html = msg.get_body(("html",)).get_content()
        assert f"cid:{mailer.LOGO_CID}" in html
        images = [p for p in msg.walk() if p.get_content_type() == "image/png"]
        assert len(images) == 1 and images[0]["Content-ID"] == f"<{mailer.LOGO_CID}>"
        assert images[0].get_content() == mailer.LOGO_PNG
