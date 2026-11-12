"""Durées de conservation des données (§16.1)."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app import retention
from app.models import AuditLog, Ballot, Candidate, Participation, Student, VotingToken

from .test_ceei import admin_client, set_phase, voter  # noqa: F401  (fixture réutilisée)


def compte(db, model):
    return db.scalar(select(func.count()).select_from(model))


def publier_definitif(c):
    assert c.post("/api/ceei/approve", json={"action": "publier_resultats"}).status_code == 200
    assert c.post("/api/ceei/approve", json={"action": "resultats_definitifs"}).status_code == 200


def test_liens_supprimes_a_la_cloture(db, scrutin):
    assert retention.purge_closed_round_tokens(db) == 0  # tour encore ouvert : on n'y touche pas
    set_phase(db, scrutin, "cloture")
    assert retention.purge_closed_round_tokens(db) == 3
    assert compte(db, VotingToken) == 0


def test_journal_conserve_douze_mois(db):
    db.add_all([
        AuditLog(actor="A", action="Ancienne", detail="", at=datetime.now(UTC) - timedelta(days=400)),
        AuditLog(actor="A", action="Récente", detail="", at=datetime.now(UTC) - timedelta(days=10)),
    ])
    db.commit()
    assert retention.purge_old_audit(db) == 1
    assert [e.action for e in db.scalars(select(AuditLog))] == ["Récente"]


def test_suppression_refusee_avant_les_resultats_definitifs(admin_client, db, scrutin):  # noqa: F811
    st = admin_client.get("/api/ceei/donnees").json()
    assert st["allowed"] is False and st["reason"] == "resultats_non_definitifs"
    assert admin_client.post("/api/ceei/donnees/supprimer", json={}).json()["error"] == "resultats_non_definitifs"
    assert compte(db, Student) == 4


def test_suppression_apres_les_resultats_definitifs(admin_client, db, scrutin):  # noqa: F811
    db.add(Candidate(election_id=scrutin["election"].id, position_id="caca", first_name="Afi", last_name="MENSAH",
                     filiere="TC", niveau="Licence 1", student_id=db.scalar(select(Student.id).where(Student.email == "afi@example.com"))))
    db.commit()
    voter(admin_client, scrutin, "kossi@example.com")
    voter(admin_client, scrutin, "yao@example.com")  # même candidat : aucun second tour en attente
    set_phase(db, scrutin, "cloture")
    publier_definitif(admin_client)
    avant = admin_client.get("/api/results").json()

    st = admin_client.get("/api/ceei/donnees").json()
    assert st["allowed"] is True and st["definitiveAt"] and st["deadline"]
    res = admin_client.post("/api/ceei/donnees/supprimer", json={}).json()
    assert res["students"] == 4 and res["participations"] == 2

    # Plus aucune donnée personnelle ; bulletins et résultats intacts, inscrits figés.
    assert (compte(db, Student), compte(db, Participation), compte(db, VotingToken)) == (0, 0, 0)
    assert compte(db, Ballot) == 2
    apres = admin_client.get("/api/results").json()
    assert apres["registered"] == avant["registered"] == 3 and apres["voters"] == 2
    assert apres["positions"] == avant["positions"]
    assert all(c.student_id is None for c in db.scalars(select(Candidate)))
    assert admin_client.get("/api/ceei/donnees").json()["reason"] == "deja_supprimees"
    assert admin_client.get("/api/ceei/audit").json()[0]["action"] == "Suppression des données personnelles"


def test_suppression_automatique_apres_trois_mois(admin_client, db, scrutin):  # noqa: F811
    set_phase(db, scrutin, "cloture")
    publier_definitif(admin_client)
    assert retention.auto_purge_if_due(db) is None  # délai de 3 mois pas encore atteint
    scrutin["round"].definitive_at = datetime.now(UTC) - timedelta(days=91)
    db.commit()
    assert retention.auto_purge_if_due(db)["students"] == 4


def test_tache_quotidienne_de_conservation(client, db, scrutin, monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("CRON_SECRET", "cle")
    get_settings.cache_clear()
    set_phase(db, scrutin, "cloture")
    res = client.get("/api/taches/conservation", headers={"Authorization": "Bearer cle"}).json()
    assert res["ok"] and res["liens_supprimes"] == 3 and res["donnees_personnelles"] is None
    get_settings.cache_clear()


def test_suppression_refusee_si_second_tour_a_organiser(admin_client, db, scrutin):  # noqa: F811
    voter(admin_client, scrutin, "kossi@example.com")
    voter(admin_client, scrutin, "yao@example.com", "c2")  # égalité au poste de président
    set_phase(db, scrutin, "cloture")
    publier_definitif(admin_client)
    assert admin_client.get("/api/ceei/donnees").json()["reason"] == "second_tour_a_organiser"
