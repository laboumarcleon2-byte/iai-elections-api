from html import unescape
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

    def quit(self):
        pass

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
    monkeypatch.setattr(mailer.time, "sleep", lambda s: None)  # pas d'attente réelle dans les tests
    yield FakeSMTP
    get_settings.cache_clear()


def test_contenu_de_l_invitation(smtp):
    msg = mailer.build_invitation(
        "afi@example.com", "Afi", "JETON-SECRET", "Élections du Comité des étudiants 2027", 1, datetime(2027, 3, 3, 18, 0, tzinfo=UTC)
    )
    text = msg.get_body(("plain",)).get_content()
    html = msg.get_body(("html",)).get_content()
    # Le lien n'est jamais écrit en clair : il est seulement derrière le bouton.
    assert "JETON-SECRET" not in text
    assert html.count("JETON-SECRET") == 1 and 'href="https://vote.example/vote#JETON-SECRET"' in html
    assert "copiez ce lien" not in html
    assert "JETON-SECRET" not in msg["Subject"]  # jamais de jeton dans le sujet
    assert "mercredi 3 mars 2027 à 18:00" in text
    assert "Bonjour Afi" in text and "NE TRANSFÉREZ PAS CE MESSAGE" in text and "Ne transférez pas ce message" in html


def test_invitation_envoyee_avant_l_ouverture(smtp):
    # Les jetons partent quelques jours avant le vote : le message dit qu'il ne servira qu'à l'ouverture.
    msg = mailer.build_invitation(
        "afi@example.com",
        "Afi",
        "JETON",
        "Élections du Comité des étudiants 2027",
        1,
        datetime(2027, 3, 3, 18, 0, tzinfo=UTC),
        opens_at=datetime(2027, 3, 2, 8, 0, tzinfo=UTC),
        sent_at=datetime(2027, 2, 27, 10, 0, tzinfo=UTC),
    )
    text = msg.get_body(("plain",)).get_content()
    html = unescape(msg.get_body(("html",)).get_content())  # apostrophes encodées en &#x27;
    for body in (text, html):
        assert "mardi 2 mars 2027 à 08:00" in body  # date d'ouverture annoncée
        assert "qu'à partir de l'ouverture du scrutin" in body
        assert "conservez ce message" in body.lower()
        assert "est ouvert" not in body
        assert "de l'élections" not in body  # titre au pluriel : plus de faute d'accord


def test_invitation_scrutin_deja_ouvert_sans_avertissement(smtp):
    msg = mailer.build_invitation(
        "afi@example.com",
        "Afi",
        "JETON",
        "Élections du Comité des étudiants 2027",
        1,
        datetime(2027, 3, 3, 18, 0, tzinfo=UTC),
        opens_at=datetime(2027, 3, 2, 8, 0, tzinfo=UTC),
        sent_at=datetime(2027, 3, 2, 9, 0, tzinfo=UTC),
    )
    text = msg.get_body(("plain",)).get_content()
    assert "est ouvert" in text and "qu'à partir de l'ouverture" not in text
    assert "de l'élections" not in text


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
    assert res["demoLink"].split("#")[1] in msg.get_body(("html",)).get_content()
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


def test_logo_par_adresse_sans_piece_jointe(smtp):
    for msg in (
        mailer.build_invitation("a@example.com", "Afi", "JETON", "Élections 2027", 1, datetime(2027, 3, 3, 18, 0, tzinfo=UTC)),
        mailer.build_login_code("a@example.com", "Marc", "123456", 10),
    ):
        html = msg.get_body(("html",)).get_content()
        assert 'src="https://vote.example/logo-email.png"' in html
        assert not [p for p in msg.walk() if p.get_content_maintype() == "image"]  # aucune image jointe


# ---------------------------------------------------------------- Validation de la liste et envoi depuis l'espace CEEI


@pytest.fixture
def admin_ceei(client, db):
    from app.manage import create_admin

    from .conftest import SENT_CODES

    create_admin(db, "admin@ceei.example", "un-mot-de-passe-solide-2027", "A", "B")
    client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": "un-mot-de-passe-solide-2027"})
    client.post("/api/ceei/2fa", json={"code": SENT_CODES[-1]["code"]})
    return client


def _sans_invitations(db):
    for vt in db.scalars(select(VotingToken)):
        db.delete(vt)
    db.commit()


def test_validation_puis_envoi_par_lots(admin_ceei, db, scrutin, smtp):
    _sans_invitations(db)
    c = admin_ceei
    st = c.get("/api/ceei/invitations/status").json()
    assert (st["eligible"], st["ceeiExcluded"], st["toSend"], st["listValidatedAt"], st["mailEnabled"]) == (3, 1, 3, None, True)
    # Pas d'envoi avant la validation de la liste (§4.5).
    assert c.post("/api/ceei/invitations/send", json={}).json()["error"] == "liste_non_validee"
    assert c.post("/api/ceei/electoral-list/validate", json={}).status_code == 200
    assert c.post("/api/ceei/electoral-list/validate", json={}).json()["error"] == "deja_validee"
    st = c.get("/api/ceei/invitations/status").json()
    assert st["listValidatedCount"] == 3 and st["listValidatedAt"]

    smtp.refuse = {"yao@example.com"}
    res = c.post("/api/ceei/invitations/send", json={"mode": "nouvelles"}).json()
    assert res == {"sent": 2, "rejected": 1, "errors": 0, "remaining": 0}
    assert {m["To"] for m in smtp.sent} == {"kossi@example.com", "afi@example.com"}
    assert "essi@example.com" not in {m["To"] for m in smtp.sent}  # membre de la CEEI
    # Un second appel ne renvoie rien : chacun n'est invité qu'une fois.
    assert c.post("/api/ceei/invitations/send", json={}).json()["sent"] == 0
    journal = [e["action"] for e in c.get("/api/ceei/audit").json()]
    assert "Validation de la liste électorale" in journal and "Envoi des invitations" in journal


def test_envoi_par_niveau(admin_ceei, db, scrutin, smtp):
    # Un niveau par jour (Licence 1 le 1er jour, etc.) : chaque niveau tient dans la limite quotidienne.
    _sans_invitations(db)
    c = admin_ceei
    c.post("/api/ceei/electoral-list/validate", json={})
    st = c.get("/api/ceei/invitations/status").json()
    assert st["toSendByNiveau"] == {"Licence 1": 1, "Licence 2": 0, "Licence 3": 2}  # Essi (L2) est de la CEEI

    res = c.post("/api/ceei/invitations/send", json={"mode": "nouvelles", "niveau": "Licence 3"}).json()
    assert res == {"sent": 2, "rejected": 0, "errors": 0, "remaining": 0}
    assert {m["To"] for m in smtp.sent} == {"kossi@example.com", "yao@example.com"}
    st = c.get("/api/ceei/invitations/status").json()
    assert (st["toSend"], st["toSendByNiveau"]["Licence 3"], st["toSendByNiveau"]["Licence 1"]) == (1, 0, 1)
    journal = c.get("/api/ceei/audit").json()
    assert any("Licence 3" in e["detail"] for e in journal if e["action"] == "Envoi des invitations")

    assert c.post("/api/ceei/invitations/send", json={"niveau": "Master 1"}).status_code == 422
    # Sans niveau : tous les électeurs restants, comme avant.
    assert c.post("/api/ceei/invitations/send", json={}).json()["sent"] == 1


def test_lots_et_nouvel_essai_des_erreurs(admin_ceei, db, scrutin, smtp, monkeypatch):
    import smtplib

    from app import ceei
    from app.models import AdminUser

    _sans_invitations(db)
    admin_ceei.post("/api/ceei/electoral-list/validate", json={})
    admin = db.scalars(select(AdminUser)).one()
    # Lot d'un seul message : il en reste 2.
    assert ceei.send_invitations_batch(db, admin, "nouvelles", batch=1).remaining == 2

    original = smtp.send_message

    def panne(self, msg):
        if msg["To"] == "afi@example.com":  # Kossi (AGBEKO) est parti dans le 1er lot
            raise smtplib.SMTPDataError(451, b"essayez plus tard")
        return original(self, msg)

    monkeypatch.setattr(smtp, "send_message", panne)
    res = ceei.send_invitations_batch(db, admin, "nouvelles")
    assert (res.errors, res.remaining) == (1, 0)
    assert admin_ceei.get("/api/ceei/invitations/status").json()["errors"] == 1

    monkeypatch.setattr(smtp, "send_message", original)
    res = admin_ceei.post("/api/ceei/invitations/send", json={"mode": "erreurs"}).json()
    assert (res["sent"], res["remaining"]) == (1, 0)
    # L'ancien jeton du message en erreur est révoqué : un seul jeton actif par électeur.
    actifs = db.scalars(select(VotingToken).where(VotingToken.revoked_at.is_(None))).all()
    assert len(actifs) == 3


def test_envoi_impossible_sans_gmail_ne_consomme_personne(admin_ceei, db, scrutin, monkeypatch):
    _sans_invitations(db)
    admin_ceei.post("/api/ceei/electoral-list/validate", json={})
    res = admin_ceei.post("/api/ceei/invitations/send", json={})
    assert res.status_code == 503 and res.json()["error"] == "envoi_impossible"
    assert admin_ceei.get("/api/ceei/invitations/status").json()["toSend"] == 3


def test_liens_csv_jamais_envoyes_comptes_a_envoyer(admin_ceei, db, scrutin, smtp):
    # Le scénario a généré des liens (comme la commande CSV) sans les envoyer : ils restent « à envoyer ».
    st = admin_ceei.get("/api/ceei/invitations/status").json()
    assert (st["toSend"], st["sent"]) == (3, 0)
    admin_ceei.post("/api/ceei/electoral-list/validate", json={})
    assert admin_ceei.post("/api/ceei/invitations/send", json={}).json()["sent"] == 3
    # L'ancien lien CSV ne fonctionne plus : seul le lien envoyé par e-mail est valable.
    ancien = scrutin["tokens"]["afi@example.com"]
    assert admin_ceei.post("/api/vote/session", json={"token": ancien}).status_code == 401
    actifs = db.scalars(select(VotingToken).where(VotingToken.revoked_at.is_(None))).all()
    assert len(actifs) == 3 and {t.email_status for t in actifs} == {"envoyee"}


def test_mention_donnees_personnelles_dans_l_invitation(smtp):
    msg = mailer.build_invitation("a@example.com", "Afi", "JETON", "Élections 2027", 1, datetime(2027, 3, 3, 18, 0, tzinfo=UTC))
    for part in (msg.get_body(("plain",)).get_content(), msg.get_body(("html",)).get_content()):
        assert "2019-014" in part and "https://vote.example/donnees-personnelles" in part
        assert "3 mois" in part and "secret" in part


# ---------------------------------------------------------------- Nouvel essai automatique (§6.5)


def _invitation(to="afi@example.com"):
    return mailer.build_invitation(to, "Afi", "JETON", "Élections 2027", 1, datetime(2027, 3, 3, 18, 0, tzinfo=UTC))


def test_echec_temporaire_puis_reussite(smtp, monkeypatch):
    original, essais = smtp.send_message, []

    def occupe_deux_fois(self, msg):
        essais.append(1)
        if len(essais) <= 2:
            raise smtplib.SMTPDataError(421, b"service occupe, reessayez")
        return original(self, msg)

    monkeypatch.setattr(smtp, "send_message", occupe_deux_fois)
    ((_, erreur),) = mailer.send_all([_invitation()], pause_seconds=0)
    assert erreur is None and len(essais) == 3 and len(smtp.sent) == 1


def test_refus_definitif_sans_nouvel_essai(smtp, monkeypatch):
    essais = []

    def adresse_inconnue(self, msg):
        essais.append(1)
        raise smtplib.SMTPDataError(550, b"adresse inconnue")

    monkeypatch.setattr(smtp, "send_message", adresse_inconnue)
    ((_, erreur),) = mailer.send_all([_invitation()], pause_seconds=0)
    assert erreur == "rejetee" and len(essais) == 1


def test_connexion_coupee_puis_reconnexion(smtp, monkeypatch):
    original, connexions = smtp.send_message, []
    init = smtp.__init__

    def compter(self, *a, **k):
        connexions.append(1)
        init(self, *a, **k)

    def coupe_une_fois(self, msg):
        if len(connexions) == 1:
            raise smtplib.SMTPServerDisconnected("connexion perdue")
        return original(self, msg)

    monkeypatch.setattr(smtp, "__init__", compter)
    monkeypatch.setattr(smtp, "send_message", coupe_une_fois)
    resultats = mailer.send_all([_invitation(), _invitation("kossi@example.com")], pause_seconds=0)
    assert [e for _, e in resultats] == [None, None] and len(connexions) == 2


def test_echec_persistant_reste_en_erreur(smtp, monkeypatch):
    def toujours_occupe(self, msg):
        raise smtplib.SMTPDataError(451, b"plus tard")

    monkeypatch.setattr(smtp, "send_message", toujours_occupe)
    ((_, erreur),) = mailer.send_all([_invitation()], pause_seconds=0)
    assert erreur.startswith("erreur")


def test_tache_quotidienne_de_relance(client, admin_ceei, db, scrutin, smtp, monkeypatch):
    route = "/api/taches/relance-invitations"
    assert client.get(route).status_code == 404  # pas de clé configurée : la route n'existe pas
    monkeypatch.setenv("CRON_SECRET", "cle-des-taches")
    get_settings.cache_clear()
    monkeypatch.setattr(mailer, "get_settings", get_settings)
    assert client.get(route, headers={"Authorization": "Bearer mauvaise"}).status_code == 401
    ok = {"Authorization": "Bearer cle-des-taches"}
    assert client.get(route, headers=ok).json()["ignore"] == "liste_non_validee"

    _sans_invitations(db)
    admin_ceei.post("/api/ceei/electoral-list/validate", json={})
    original = smtp.send_message

    def en_panne(self, msg):
        raise smtplib.SMTPDataError(451, b"plus tard")

    monkeypatch.setattr(smtp, "send_message", en_panne)
    admin_ceei.post("/api/ceei/invitations/send", json={})
    assert admin_ceei.get("/api/ceei/invitations/status").json()["errors"] == 3

    monkeypatch.setattr(smtp, "send_message", original)
    res = client.get(route, headers=ok).json()
    assert res == {"ok": True, "envoyees": 3, "rejetees": 0, "erreurs": 0}
    assert admin_ceei.get("/api/ceei/invitations/status").json()["errors"] == 0
    journal = admin_ceei.get("/api/ceei/audit").json()[0]
    assert journal["actor"] == "Tâche automatique (relance quotidienne)"


def test_limite_journaliere_gmail(admin_ceei, db, scrutin, smtp, monkeypatch):
    # 3 e-mails par jour, dont 1 déjà utilisé par le code de connexion de l'administrateur (quota commun).
    monkeypatch.setenv("MAIL_DAILY_LIMIT", "3")
    get_settings.cache_clear()
    _sans_invitations(db)
    admin_ceei.post("/api/ceei/electoral-list/validate", json={})
    assert admin_ceei.get("/api/ceei/invitations/status").json()["dailyQuotaLeft"] == 2
    res = admin_ceei.post("/api/ceei/invitations/send", json={}).json()
    assert res["sent"] == 2 and res["remaining"] == 1  # arrêt à la limite, le reste attend
    res = admin_ceei.post("/api/ceei/invitations/send", json={})
    assert res.status_code == 429 and res.json()["error"] == "limite_journaliere"
