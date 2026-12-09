"""Poste « vice-… » sans candidature : absent du bulletin, le second du poste principal y est désigné.

Dans le scénario de test, seul le poste de président a des candidats (c1, c2) : les sept autres sont vacants.
"""

from sqlalchemy import select

from app.models import BallotChoice


def test_les_postes_sans_candidat_ne_sont_pas_au_bulletin(client, scrutin):
    data = client.get("/api/election").json()
    assert [p["id"] for p in data["positions"]] == ["president"]
    # Le poste principal annonce la règle aux électeurs.
    note = data["positions"][0]["note"]
    assert "Vice-président(e)" in note and "second" in note


def test_la_note_n_apparait_que_si_un_second_existe(client, db, scrutin):
    scrutin["c2"].withdrawn = True  # un seul candidat restant : pas de second à désigner
    db.commit()
    data = client.get("/api/election").json()
    assert data["positions"][0]["note"] is None


def test_bulletin_limite_aux_postes_avec_candidats(client, db, scrutin):
    token = scrutin["tokens"]["afi@example.com"]
    choix = [{"positionId": "president", "candidateId": str(scrutin["c1"].id)}]
    assert client.post("/api/vote/ballot", json={"token": token, "choices": choix}).status_code == 201
    assert [c.position_id for c in db.scalars(select(BallotChoice))] == ["president"]


def test_blanc_sur_un_poste_vacant_accepte_mais_ignore(client, db, scrutin):
    token = scrutin["tokens"]["kossi@example.com"]
    choix = [
        {"positionId": "president", "candidateId": None},
        {"positionId": "vice-tresorier", "candidateId": None},
    ]
    assert client.post("/api/vote/ballot", json={"token": token, "choices": choix}).status_code == 201
    assert [c.position_id for c in db.scalars(select(BallotChoice))] == ["president"]


def test_bulletin_refuse_sans_les_postes_avec_candidats(client, scrutin):
    token = scrutin["tokens"]["yao@example.com"]
    choix = [{"positionId": "vice-tresorier", "candidateId": None}]
    res = client.post("/api/vote/ballot", json={"token": token, "choices": choix})
    assert res.status_code == 422 and res.json()["error"] == "bulletin_invalide"


def test_bulletin_refuse_un_poste_inconnu(client, scrutin):
    token = scrutin["tokens"]["yao@example.com"]
    choix = [
        {"positionId": "president", "candidateId": None},
        {"positionId": "poste-inexistant", "candidateId": None},
    ]
    assert client.post("/api/vote/ballot", json={"token": token, "choices": choix}).status_code == 422
