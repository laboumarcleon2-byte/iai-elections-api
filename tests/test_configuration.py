"""Configuration des élections depuis l'espace CEEI (§5.1)."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import Election, RoundPosition

from .test_ceei import admin_client, set_phase, voter  # noqa: F401
from .test_conservation import publier_definitif

DANS_10J = datetime.now(UTC) + timedelta(days=10)


def nouvelle(c, **kw):
    body = {
        "title": "Élections du Comité des étudiants 2028",
        "description": "Nouvelle année électorale.",
        "year": 2028,
        "opensAt": DANS_10J.isoformat(),
        "closesAt": (DANS_10J + timedelta(days=2)).isoformat(),
        "positionIds": ["president", "secretaire", "tresorier"],
        **kw,
    }
    return c.post("/api/ceei/elections", json=body)


def test_creation_depuis_une_base_vide(client, db):
    from app.manage import create_admin

    from .conftest import SENT_CODES

    create_admin(db, "a@ceei.example", "un-mot-de-passe-solide-2027", "A", "B")
    client.post("/api/ceei/login", json={"email": "a@ceei.example", "password": "un-mot-de-passe-solide-2027"})
    client.post("/api/ceei/2fa", json={"code": SENT_CODES[-1]["code"]})
    assert client.get("/api/election").status_code == 404
    assert nouvelle(client).status_code == 200
    pub = client.get("/api/election").json()
    assert pub["election"]["title"] == "Élections du Comité des étudiants 2028"
    assert pub["election"]["round"]["status"] == "a_venir"
    assert pub["positions"] == []  # aucun candidat encore : aucun poste soumis au vote
    vue = client.get("/api/ceei/election").json()
    assert vue["rounds"][0]["positionIds"] == ["president", "secretaire", "tresorier"]
    assert vue["electionYear"] == 2028 and vue["settingsEditable"] is True and vue["canCreateNew"] is False
    assert client.get("/api/ceei/audit").json()[0]["action"] == "Création de l'élection"


def test_creation_refusee_pendant_une_election(admin_client, db, scrutin):  # noqa: F811
    assert nouvelle(admin_client).json()["error"] == "election_en_cours"


def test_controles_de_saisie(admin_client, db, scrutin):  # noqa: F811
    set_phase(db, scrutin, "cloture")
    publier_definitif(admin_client)  # élection terminée : une nouvelle est possible
    assert admin_client.get("/api/ceei/election").json()["canCreateNew"] is True
    hier = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    assert nouvelle(admin_client, opensAt=hier).json()["error"] == "dates_invalides"
    assert nouvelle(admin_client, positionIds=["inconnu"]).json()["error"] == "postes_invalides"
    assert nouvelle(admin_client, positionIds=[]).status_code == 422
    assert nouvelle(admin_client).status_code == 200
    # La nouvelle élection devient l'élection en cours.
    assert admin_client.get("/api/election").json()["election"]["year"] == 2028
    assert db.scalars(select(Election)).all().__len__() == 2


def test_parametres_modifiables_avant_ouverture(admin_client, db, scrutin):  # noqa: F811
    set_phase(db, scrutin, "a_venir")
    body = {"title": "Élections 2027, Comité des étudiants", "description": "Texte revu.", "positionIds": ["secretaire", "caca"]}
    # Le poste de président a des candidats : il ne peut pas être retiré.
    assert admin_client.post("/api/ceei/election/settings", json=body).json()["error"] == "candidats_sur_poste"
    body["positionIds"] = ["president", "secretaire"]
    assert admin_client.post("/api/ceei/election/settings", json=body).status_code == 200
    r = scrutin["round"]
    assert {rp.position_id for rp in db.scalars(select(RoundPosition).where(RoundPosition.round_id == r.id))} == {"president", "secretaire"}
    assert admin_client.get("/api/election").json()["election"]["title"] == "Élections 2027, Comité des étudiants"
    # Une candidature ne peut viser qu'un poste soumis au vote.
    from app.models import Student

    sid = str(db.scalar(select(Student.id).where(Student.email == "afi@example.com")))
    assert admin_client.post("/api/ceei/candidates", json={"positionId": "caca", "studentId": sid}).json()["error"] == "invalide"
    # Après l'ouverture : plus de modification.
    set_phase(db, scrutin, "ouvert")
    assert admin_client.post("/api/ceei/election/settings", json=body).json()["error"] == "non_disponible"


def test_election_sans_tour_remplacable(admin_client, db, scrutin):  # noqa: F811
    # Élection laissée sans tour (incident) : elle ne bloque pas la création d'une nouvelle.
    from app.models import ElectionRound

    for r in db.scalars(select(ElectionRound)):
        db.delete(r)
    db.commit()
    assert nouvelle(admin_client).status_code == 200


def test_incidents_limites_a_l_election_en_cours(admin_client, db, scrutin):  # noqa: F811
    # Une annulation inscrite au journal avant la création de l'élection (élection précédente) n'apparaît pas.
    from app.models import AuditLog

    election = db.scalars(select(Election)).one()
    avant = election.created_at - timedelta(days=1)
    db.add(AuditLog(at=avant, actor="X", action="Annulation du tour", detail="Tour 1 annulé (ancienne élection)."))
    db.commit()
    assert admin_client.post("/api/ceei/incident", json={"action": "suspendre", "reason": "Coupure réseau"}).status_code in (200, 409)
    incidents = admin_client.get("/api/ceei/results").json()["incidents"]
    assert all("ancienne élection" not in e["detail"] for e in incidents)
