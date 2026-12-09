from .conftest import SENT_CODES
import base64
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app import ceei
from app.manage import create_admin, generate_invitations
from app.models import AdminUser, ElectionRound

from .test_vote import bulletin

MDP = "un-mot-de-passe-solide-2027"
PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 40).decode()


@pytest.fixture
def admin_client(client, db, scrutin):
    _, secret = create_admin(db, "admin@ceei.example", MDP, "Mawuena", "Adzogble")
    client.post("/api/ceei/login", json={"email": "admin@ceei.example", "password": MDP})
    assert client.post("/api/ceei/2fa", json={"code": SENT_CODES[-1]["code"]}).status_code == 200
    return client


def voter(client, scrutin, email, president="c1"):
    res = client.post("/api/vote/ballot", json={"token": scrutin["tokens"][email], "choices": bulletin(scrutin, president)})
    assert res.status_code == 201


def set_phase(db, scrutin, phase):
    scrutin["round"].phase_override = phase
    db.commit()


# ---------------------------------------------------------------- Accès


def test_routes_protegees(client, scrutin):
    for path in ("/api/ceei/dashboard", "/api/ceei/scores", "/api/ceei/invitations", "/api/ceei/audit", "/api/ceei/election", "/api/ceei/results"):
        assert client.get(path).status_code == 401, path


def test_permission_manquante(admin_client, db):
    a = db.scalars(select(AdminUser)).one()
    a.permissions = ["journal"]
    db.commit()
    assert admin_client.get("/api/ceei/scores").json()["error"] == "interdit"
    assert admin_client.get("/api/ceei/audit").status_code == 200


# ---------------------------------------------------------------- Tableau de bord, invitations, journal


def test_tableau_de_bord_et_invitations(admin_client, scrutin):
    voter(admin_client, scrutin, "kossi@example.com")
    d = admin_client.get("/api/ceei/dashboard").json()
    assert {k: v for k, v in d.items() if k != "byGroup"} == {"eligible": 3, "invitationsSent": 0, "invitationIssues": 0, "voted": 1, "notVoted": 2, "ceeiMembersExcluded": 1}
    rows = admin_client.get("/api/ceei/invitations").json()
    assert {r["email"]: r["hasVoted"] for r in rows} == {"kossi@example.com": True, "afi@example.com": False, "yao@example.com": False}
    assert set(rows[0]) == {"studentId", "lastName", "firstNames", "email", "filiere", "niveau", "emailStatus", "sentAt", "reissues", "hasVoted"}


def test_reemission(admin_client, scrutin):
    rows = {r["email"]: r for r in admin_client.get("/api/ceei/invitations").json()}
    sid = rows["afi@example.com"]["studentId"]
    payload = {"studentId": sid, "reason": "invitation non reçue", "identityVerified": True}

    assert admin_client.post("/api/ceei/reissue", json={**payload, "identityVerified": False}).status_code == 422
    res = admin_client.post("/api/ceei/reissue", json=payload).json()
    nouveau = res["demoLink"].split("#", 1)[1]
    # L'ancien lien ne marche plus, le nouveau oui.
    assert admin_client.post("/api/vote/session", json={"token": scrutin["tokens"]["afi@example.com"]}).status_code == 401
    assert admin_client.post("/api/vote/session", json={"token": nouveau}).status_code == 200
    assert {r["email"]: r["reissues"] for r in admin_client.get("/api/ceei/invitations").json()}["afi@example.com"] == 1

    # Après le vote, la réémission est impossible (jamais de 2e vote).
    admin_client.post("/api/vote/ballot", json={"token": nouveau, "choices": bulletin(scrutin)})
    assert admin_client.post("/api/ceei/reissue", json=payload).json()["error"] == "deja_vote"


def test_journal(admin_client):
    entries = admin_client.get("/api/ceei/audit").json()
    assert entries[0]["action"] == "Connexion"
    assert {"id", "at", "actor", "action", "detail"} == set(entries[0])


# ---------------------------------------------------------------- Scores (§10.2)


def test_scores_masques_sous_le_seuil(admin_client, scrutin):
    voter(admin_client, scrutin, "kossi@example.com")
    s = admin_client.get("/api/ceei/scores").json()
    assert s["belowThreshold"] is True and s["positions"] == [] and s["threshold"] == 30


def test_scores_figes_pendant_le_quart_d_heure(db, admin_client, scrutin, monkeypatch):
    monkeypatch.setattr(ceei, "THRESHOLD", 0)
    t0 = datetime(2027, 3, 10, 9, 2, tzinfo=UTC)
    voter(admin_client, scrutin, "kossi@example.com")
    first = ceei.scores(db, t0)
    voter(admin_client, scrutin, "afi@example.com")
    same_bucket = ceei.scores(db, t0 + timedelta(minutes=10))
    next_bucket = ceei.scores(db, t0 + timedelta(minutes=15))
    assert first.ballots_counted == same_bucket.ballots_counted == 1  # le 2e vote n'apparaît pas tout de suite
    assert next_bucket.ballots_counted == 2
    assert first.taken_at.minute == 0 and first.next_at.minute == 15


# ---------------------------------------------------------------- Candidatures


def etudiant(db, email):
    from app.models import Student

    return str(db.scalar(select(Student.id).where(Student.email == email)))


def test_candidatures_verrouillees_pendant_le_scrutin(admin_client, db):
    res = admin_client.post("/api/ceei/candidates", json={"positionId": "caca", "studentId": etudiant(db, "afi@example.com")})
    assert res.status_code == 423 and res.json()["error"] == "verrouille"


def test_ajout_modification_photo_et_retrait(admin_client, db, scrutin):
    set_phase(db, scrutin, "a_venir")
    base = {"positionId": "caca", "studentId": etudiant(db, "kossi@example.com"), "slogan": "Une IAI qui vibre"}
    assert admin_client.post("/api/ceei/candidates", json={**base, "photoUrl": "data:image/svg+xml;base64,PHN2Zy8+"}).json()["error"] == "photo_invalide"
    assert admin_client.post("/api/ceei/candidates", json={**base, "photoUrl": PNG}).status_code == 200

    view = admin_client.get("/api/ceei/election").json()
    assert view["editable"] is True and len(view["positions"]) == 8
    c = next(x for x in view["candidates"] if x["lastName"] == "AGBEKO")
    # Identité, filière et niveau viennent de la fiche étudiant, pas d'une saisie libre.
    assert (c["firstName"], c["filiere"], c["niveau"], c["studentId"]) == ("Kossi", "GLSI", "Licence 3", base["studentId"])
    assert c["photoUrl"].startswith(f"/api/candidats/{c['id']}/photo?v=") and c["withdrawn"] is False
    photo = c["photoUrl"]

    # Modification sans toucher à la photo, puis retrait.
    assert admin_client.post("/api/ceei/candidates", json={**base, "id": c["id"], "slogan": "Créer ensemble"}).status_code == 200
    assert admin_client.post("/api/ceei/candidates/withdraw", json={"id": c["id"], "withdrawn": True}).status_code == 200
    c = next(x for x in admin_client.get("/api/ceei/election").json()["candidates"] if x["lastName"] == "AGBEKO")
    assert (c["slogan"], c["photoUrl"], c["withdrawn"]) == ("Créer ensemble", photo, True)
    assert all(x["lastName"] != "AGBEKO" for x in admin_client.get("/api/election").json()["candidates"])


def test_conditions_de_candidature(admin_client, db, scrutin):
    set_phase(db, scrutin, "a_venir")
    post = lambda **kw: admin_client.post("/api/ceei/candidates", json={"positionId": "secretaire", **kw})  # noqa: E731
    # Un membre de la CEEI ne peut pas être candidat.
    assert post(studentId=etudiant(db, "essi@example.com")).json()["error"] == "membre_ceei"
    # L'étudiant doit exister dans la liste électorale.
    assert post(studentId="00000000-0000-0000-0000-000000000000").json()["error"] == "etudiant_introuvable"
    # Un seul poste par élection, même en changeant de poste.
    yao = etudiant(db, "yao@example.com")
    assert post(studentId=yao).status_code == 200
    res = admin_client.post("/api/ceei/candidates", json={"positionId": "tresorier", "studentId": yao})
    assert res.status_code == 409 and res.json()["error"] == "deja_candidat"


def test_recherche_d_etudiants(admin_client, db, scrutin):
    set_phase(db, scrutin, "a_venir")
    admin_client.post("/api/ceei/candidates", json={"positionId": "caca", "studentId": etudiant(db, "afi@example.com")})
    tous = admin_client.get("/api/ceei/students").json()
    assert {e["email"] for e in tous} == {"kossi@example.com", "afi@example.com", "yao@example.com"}  # sans le membre de la CEEI
    (afi,) = admin_client.get("/api/ceei/students", params={"q": "mensah afi"}).json()
    assert afi["candidateFor"] == "Chargé(e) des activités culturelles et artistiques (CACA)"
    assert admin_client.get("/api/ceei/students", params={"q": "lawson"}).json() == []


# ---------------------------------------------------------------- Résultats, publication, second tour


def test_publication_puis_resultats_definitifs(admin_client, db, scrutin):
    voter(admin_client, scrutin, "kossi@example.com")
    assert admin_client.post("/api/ceei/approve", json={"action": "publier_resultats"}).json()["detail"] == "non_disponible"
    set_phase(db, scrutin, "cloture")
    view = admin_client.get("/api/ceei/results").json()
    assert view["round"]["status"] == "cloture" and view["voters"] == 1 and view["registered"] == 3
    assert admin_client.get("/api/results").json() == {"published": False}

    assert admin_client.post("/api/ceei/approve", json={"action": "publier_resultats"}).status_code == 200
    view = admin_client.get("/api/ceei/results").json()
    assert view["round"]["published"]["status"] == "provisoire" and view["round"]["publishedBy"] == "Mawuena ADZOGBLE"
    assert admin_client.get("/api/results").json()["published"] is True

    assert admin_client.post("/api/ceei/approve", json={"action": "resultats_definitifs"}).status_code == 200
    assert admin_client.get("/api/results").json()["status"] == "definitif"


def test_second_tour_complet(admin_client, db, scrutin):
    voter(admin_client, scrutin, "kossi@example.com", "c1")
    voter(admin_client, scrutin, "afi@example.com", "c2")  # égalité 1-1 à la présidence
    set_phase(db, scrutin, "cloture")
    admin_client.post("/api/ceei/approve", json={"action": "publier_resultats"})

    need = admin_client.get("/api/ceei/results").json()["secondRoundNeed"]
    assert need["positionIds"] == ["president"]
    assert set(need["candidateIds"]) == {str(scrutin["c1"].id), str(scrutin["c2"].id)}

    dates = {"opensAt": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(), "closesAt": (datetime.now(UTC) + timedelta(days=1)).isoformat()}
    assert admin_client.post("/api/ceei/approve", json={"action": "declencher_second_tour", "opensAt": dates["closesAt"], "closesAt": dates["opensAt"]}).json()["detail"] == "dates_invalides"
    assert admin_client.post("/api/ceei/approve", json={"action": "declencher_second_tour", **dates}).status_code == 200
    assert admin_client.post("/api/ceei/approve", json={"action": "declencher_second_tour", **dates}).json()["detail"] == "non_disponible"

    public = admin_client.get("/api/election").json()
    assert public["election"]["round"]["number"] == 2
    assert [p["id"] for p in public["positions"]] == ["president"]

    # Nouveaux jetons pour TOUS les électeurs, y compris ceux qui ont voté au 1er tour (§8.2).
    r2 = db.scalars(select(ElectionRound).where(ElectionRound.number == 2)).one()
    tokens2 = {s.email: t for s, t in generate_invitations(db, r2)}
    assert set(tokens2) == {"kossi@example.com", "afi@example.com", "yao@example.com"}
    assert admin_client.post("/api/vote/session", json={"token": scrutin["tokens"]["kossi@example.com"]}).status_code == 401
    choix = [{"positionId": "president", "candidateId": str(scrutin["c2"].id)}]
    assert admin_client.post("/api/vote/ballot", json={"token": tokens2["kossi@example.com"], "choices": choix}).status_code == 201

    # Les résultats du 1er tour restent intacts.
    t1 = admin_client.get("/api/ceei/results?tour=1").json()
    assert t1["voters"] == 2 and t1["secondRoundPositionIds"] == ["president"]
    assert admin_client.get("/api/ceei/results?tour=2").json()["voters"] == 1


# ---------------------------------------------------------------- Incidents (§7.5)


def incident(c, action, **kw):
    return c.post("/api/ceei/incident", json={"action": action, "reason": "Panne du serveur d'e-mails", **kw})


def test_suspension_bloque_le_vote_et_reprise_compense(admin_client, db, scrutin):
    voter(admin_client, scrutin, "kossi@example.com")
    r = scrutin["round"]
    cloture = r.closes_at
    assert incident(admin_client, "suspendre").status_code == 200
    assert admin_client.get("/api/election").json()["election"]["round"]["status"] == "suspendu"
    assert admin_client.get("/api/ceei/election").json()["suspendedAt"]
    res = admin_client.post("/api/vote/ballot", json={"token": scrutin["tokens"]["afi@example.com"], "choices": bulletin(scrutin)})
    assert res.status_code == 423  # scrutin non ouvert
    assert incident(admin_client, "suspendre").status_code == 409  # déjà suspendu

    # Interruption de 2 heures, puis reprise avec compensation.
    r.suspended_at = r.suspended_at - timedelta(hours=2)
    db.commit()
    assert incident(admin_client, "reprendre").status_code == 200
    db.refresh(r)
    assert r.phase_override is None and r.suspended_at is None
    assert abs((r.closes_at.replace(tzinfo=UTC) - cloture.replace(tzinfo=UTC)) - timedelta(hours=2)) < timedelta(minutes=1)
    voter(admin_client, scrutin, "afi@example.com")  # le vote reprend, le bulletin déjà déposé est conservé
    assert admin_client.get("/api/ceei/dashboard").status_code == 200
    actions = [e["action"] for e in admin_client.get("/api/ceei/audit").json()]
    assert "Suspension du scrutin" in actions and "Reprise du scrutin" in actions


def test_reprise_sans_compensation(admin_client, db, scrutin):
    cloture = scrutin["round"].closes_at
    incident(admin_client, "suspendre")
    assert incident(admin_client, "reprendre", compensate=False).status_code == 200
    db.refresh(scrutin["round"])
    assert scrutin["round"].closes_at == cloture


def test_prolongation(admin_client, db, scrutin):
    r = scrutin["round"]
    avant = r.closes_at.replace(tzinfo=UTC)
    assert incident(admin_client, "prolonger").status_code == 422
    assert incident(admin_client, "prolonger", closesAt=(avant - timedelta(hours=1)).isoformat()).status_code == 422
    nouvelle = avant + timedelta(hours=3)
    assert incident(admin_client, "prolonger", closesAt=nouvelle.isoformat()).status_code == 200
    assert admin_client.get("/api/election").json()["election"]["round"]["closesAt"].startswith(nouvelle.strftime("%Y-%m-%dT%H:%M"))
    set_phase(db, scrutin, "cloture")
    assert incident(admin_client, "prolonger", closesAt=(nouvelle + timedelta(hours=1)).isoformat()).status_code == 409


def test_incident_motif_obligatoire_et_permission(admin_client, db, scrutin):
    assert admin_client.post("/api/ceei/incident", json={"action": "suspendre", "reason": ""}).status_code == 422
    assert incident(admin_client, "reprendre").status_code == 409  # rien à reprendre
    a = db.scalars(select(AdminUser)).one()
    a.permissions = ["resultats"]
    db.commit()
    assert incident(admin_client, "suspendre").status_code == 403


# ---------------------------------------------------------------- Dates du scrutin


def test_dates_fixees_par_l_admin_avant_ouverture(admin_client, db, scrutin):
    r = scrutin["round"]
    debut = datetime.now(UTC) + timedelta(days=10)
    fin = debut + timedelta(days=2)
    body = {"opensAt": debut.isoformat(), "closesAt": fin.isoformat()}
    assert admin_client.post("/api/ceei/schedule", json=body).status_code == 409  # tour déjà ouvert

    r.opens_at = datetime.now(UTC) + timedelta(hours=12)  # tour à venir
    db.commit()
    assert admin_client.post("/api/ceei/schedule", json={"opensAt": fin.isoformat(), "closesAt": debut.isoformat()}).status_code == 422
    passe = datetime.now(UTC) - timedelta(hours=1)
    assert admin_client.post("/api/ceei/schedule", json={"opensAt": passe.isoformat(), "closesAt": fin.isoformat()}).status_code == 422
    assert admin_client.post("/api/ceei/schedule", json=body).status_code == 200
    rnd = admin_client.get("/api/election").json()["election"]["round"]
    assert rnd["status"] == "a_venir" and rnd["opensAt"].startswith(debut.strftime("%Y-%m-%dT%H:%M"))
    entree = admin_client.get("/api/ceei/audit").json()[0]
    assert entree["action"] == "Configuration des dates du scrutin" and "invitation(s) déjà envoyée(s)" not in entree["detail"]


def test_dates_permission_election(admin_client, db, scrutin):
    a = db.scalars(select(AdminUser)).one()
    a.permissions = ["candidatures"]
    db.commit()
    debut = datetime.now(UTC) + timedelta(days=10)
    body = {"opensAt": debut.isoformat(), "closesAt": (debut + timedelta(days=1)).isoformat()}
    assert admin_client.post("/api/ceei/schedule", json=body).status_code == 403


def test_annulation_du_tour(admin_client, db, scrutin):
    from app.models import Ballot

    voter(admin_client, scrutin, "kossi@example.com")
    assert admin_client.post("/api/ceei/incident", json={"action": "annuler", "reason": "Fraude"}).status_code == 200
    assert admin_client.get("/api/election").json()["election"]["round"]["status"] == "annule"
    # Plus de vote, plus d'envoi, plus de publication ; le bulletin déposé est conservé.
    res = admin_client.post("/api/vote/ballot", json={"token": scrutin["tokens"]["afi@example.com"], "choices": bulletin(scrutin)})
    assert res.status_code == 423
    assert db.query(Ballot).count() == 1
    assert admin_client.post("/api/ceei/approve", json={"action": "publier_resultats"}).status_code == 409
    for action in ("annuler", "suspendre", "reprendre"):
        assert incident(admin_client, action).status_code == 409
    journal = admin_client.get("/api/ceei/audit").json()[0]
    assert journal["action"] == "Annulation du tour" and "1 bulletin(s)" in journal["detail"]


def test_annulation_impossible_apres_publication(admin_client, db, scrutin):
    set_phase(db, scrutin, "cloture")
    assert admin_client.post("/api/ceei/approve", json={"action": "publier_resultats"}).status_code == 200
    assert incident(admin_client, "annuler").json()["error"] == "non_disponible"


def test_participation_par_filiere_et_niveau(admin_client, db, scrutin):
    voter(admin_client, scrutin, "kossi@example.com")  # GLSI L3
    groupes = {(g["filiere"], g["niveau"]): (g["eligible"], g["voted"]) for g in admin_client.get("/api/ceei/dashboard").json()["byGroup"]}
    # Ordre et groupes du référentiel ; le membre de la CEEI (TC L2) n'est pas compté.
    assert list(groupes) == [("TC", "Licence 1"), ("TC", "Licence 2"), ("GLSI", "Licence 3"), ("ASR", "Licence 3")]
    assert groupes == {("TC", "Licence 1"): (1, 0), ("TC", "Licence 2"): (0, 0), ("GLSI", "Licence 3"): (1, 1), ("ASR", "Licence 3"): (1, 0)}
