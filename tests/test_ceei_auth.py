from .conftest import SENT_CODES
import pytest

from app.manage import create_admin

MDP = "un-mot-de-passe-solide-2027"


@pytest.fixture
def admin(db):
    account, secret = create_admin(db, "admin@ceei.example", MDP, "Mawuena", "adzogble")
    return account, secret


def connecter(client, secret):
    assert client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": MDP}).json() == {"step": "2fa"}
    return client.post("/api/ceei/2fa", json={"code": SENT_CODES[-1]["code"]})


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
    assert client.post("/api/ceei/2fa", json={"code": "123456"}).status_code == 401


def test_code_envoye_par_email(client, admin):
    client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": MDP})
    (envoi,) = SENT_CODES
    assert envoi["to"] == "admin@ceei.example" and envoi["code"].isdigit() and len(envoi["code"]) == 6
    # Le cookie intermédiaire ne contient jamais le code en clair.
    assert envoi["code"] not in (client.cookies.get("ceei_pre") or "")
    assert client.post("/api/ceei/2fa", json={"code": f"{envoi['code'][:3]} {envoi['code'][3:]}"}).status_code == 200


def test_code_d_une_autre_connexion_refuse(client, admin):
    client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": MDP})
    ancien = SENT_CODES[-1]["code"]
    client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": MDP})
    if SENT_CODES[-1]["code"] != ancien:  # un nouveau code remplace le précédent
        assert client.post("/api/ceei/2fa", json={"code": ancien}).status_code == 401


def test_envoi_du_code_impossible(client, admin, monkeypatch):
    from app import mailer

    monkeypatch.setattr(mailer, "deliver_login_code", lambda *a: False)
    res = client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": MDP})
    assert res.status_code == 503 and res.json()["error"] == "envoi_code_impossible"
    assert client.cookies.get("ceei_pre") is None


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
    from app.manage import change_password, create_admin

    _, secret = create_admin(db, "admin@ceei.example", "ancien-mot-de-passe-2027", "A", "B")
    with pytest.raises(ValueError):
        change_password(db, "admin@ceei.example", "court")
    change_password(db, "Admin@ceei.example", "nouveau-mot-de-passe-2027")
    assert client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": "ancien-mot-de-passe-2027"}).status_code == 401
    assert client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": "nouveau-mot-de-passe-2027"}).status_code == 200
    assert client.post("/api/ceei/2fa", json={"code": SENT_CODES[-1]["code"]}).status_code == 200


def test_limitation_par_ip_reelle_derriere_le_relais(client, admin):
    # Derrière Vercel / Next.js, chaque visiteur est identifié par l'en-tête posé par la plateforme :
    # les échecs d'un visiteur ne bloquent pas les autres.
    for _ in range(10):
        client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": "faux"}, headers={"x-real-ip": "203.0.113.1"})
    bloque = client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": MDP}, headers={"x-real-ip": "203.0.113.1"})
    autre = client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": MDP}, headers={"x-real-ip": "203.0.113.2"})
    assert bloque.status_code == 429 and autre.status_code == 200


def test_compteurs_partages_et_empreintes(db):
    from app.models import RateLimitHit
    from app.security import RateLimiter

    lim = RateLimiter("essai", 2, 60)
    assert lim.hit(db, "198.51.100.7") and lim.hit(db, "198.51.100.7")
    assert not RateLimiter("essai", 2, 60).hit(db, "198.51.100.7")  # autre « instance », même base
    assert all("198.51.100.7" not in h.key_hash for h in db.query(RateLimitHit))


def test_session_prolongee_par_l_activite_et_limitee_a_8h(client, admin, monkeypatch):
    from app.routers import ceei_auth

    connecter(client, None)
    avant = client.cookies.get("ceei_session")
    res = client.post("/api/ceei/session/refresh", json={})
    assert res.status_code == 200 and res.json()["expiresIn"] == 30 * 60
    assert client.cookies.get("ceei_session") != avant  # nouveau cookie, 30 min de plus
    assert client.get("/api/ceei/me").status_code == 200

    # 8 h après la connexion, plus de prolongation : il faut se reconnecter.
    monkeypatch.setattr(ceei_auth, "SESSION_MAX_AGE", -1)  # comme si la connexion datait de plus de 8 h
    res = client.post("/api/ceei/session/refresh", json={})
    assert res.status_code == 401 and res.json()["error"] == "session_trop_longue"


def test_prolongation_sans_session_refusee(client, admin):
    assert client.post("/api/ceei/session/refresh", json={}).status_code == 401


def test_cookie_de_session_sans_caractere_reencode(client, admin):
    # Le relais Next.js réencode les cookies : la session ne doit contenir aucun caractère qu'il modifierait.
    from urllib.parse import quote

    connecter(client, None)
    valeur = client.cookies.get("ceei_session")
    assert quote(valeur, safe="") == valeur.replace("=", "%3D")  # seuls « = » éventuels seraient touchés
    assert "=" not in valeur
