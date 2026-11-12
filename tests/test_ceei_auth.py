import pyotp
import pytest

from app.manage import create_admin

MDP = "un-mot-de-passe-solide-2027"


@pytest.fixture
def admin(db):
    account, secret = create_admin(db, "admin@ceei.example", MDP, "Mawuena", "adzogble")
    return account, secret


def connecter(client, secret):
    assert client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": MDP}).json() == {"step": "2fa"}
    return client.post("/api/ceei/2fa", json={"code": pyotp.TOTP(secret).now()})


def test_mot_de_passe_court_refuse(db):
    with pytest.raises(ValueError):
        create_admin(db, "x@example.com", "court", "A", "B")


def test_mot_de_passe_stocke_hache(admin):
    account, _ = admin
    assert account.password_hash.startswith("$argon2") and MDP not in account.password_hash


def test_connexion_complete(client, admin):
    _, secret = admin
    assert client.get("/api/ceei/me").status_code == 401
    res = connecter(client, secret)
    assert res.status_code == 200
    me = client.get("/api/ceei/me").json()
    assert me["email"] == "admin@ceei.example" and me["lastName"] == "ADZOGBLE"
    assert "resultats" in me["permissions"]
    client.post("/api/ceei/logout", json={})
    assert client.get("/api/ceei/me").status_code == 401


def test_mauvais_identifiants_meme_reponse(client, admin):
    a = client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": "faux"})
    b = client.post("/api/ceei/login", json={"email": "inconnu@ceei.example", "password": "faux"})
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json() and a.json()["error"] == "identifiants_invalides"


def test_code_2fa_faux_puis_limitation(client, admin):
    client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": MDP})
    for _ in range(5):
        assert client.post("/api/ceei/2fa", json={"code": "000000"}).status_code == 401
    assert client.post("/api/ceei/2fa", json={"code": "000000"}).status_code == 429


def test_2fa_sans_etape_mot_de_passe(client, admin):
    _, secret = admin
    assert client.post("/api/ceei/2fa", json={"code": pyotp.TOTP(secret).now()}).status_code == 401


def test_cookie_de_session_falsifie(client, admin):
    _, secret = admin
    connecter(client, secret)
    vrai = client.cookies.get("ceei_session")
    client.cookies.set("ceei_session", vrai.rsplit(".", 1)[0] + ".signatureFalsifiee")
    assert client.get("/api/ceei/me").status_code == 401


def test_protection_csrf(client, admin):
    formulaire = client.post("/api/ceei/login", data={"email": "admin@ceei.example", "password": MDP})
    assert formulaire.status_code == 415
    autre_site = client.post(
        "/api/ceei/login",
        json={"email": "admin@ceei.example", "password": MDP},
        headers={"Origin": "https://site-malveillant.example"},
    )
    assert autre_site.status_code == 403


def test_limitation_des_tentatives_de_mot_de_passe(client, admin):
    for _ in range(10):
        client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": "faux"})
    assert client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": MDP}).status_code == 429


def test_changement_de_mot_de_passe(client, db):
    import pyotp

    from app.manage import change_password, create_admin

    _, secret = create_admin(db, "admin@ceei.example", "ancien-mot-de-passe-2027", "A", "B")
    with pytest.raises(ValueError):
        change_password(db, "admin@ceei.example", "court")
    change_password(db, "Admin@ceei.example", "nouveau-mot-de-passe-2027")
    assert client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": "ancien-mot-de-passe-2027"}).status_code == 401
    assert client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": "nouveau-mot-de-passe-2027"}).status_code == 200
    assert client.post("/api/ceei/2fa", json={"code": pyotp.TOTP(secret).now()}).status_code == 200
