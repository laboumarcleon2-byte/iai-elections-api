from sqlalchemy import func, select

from app.models import Ballot, BallotChoice, Participation, VotingToken


def bulletin(scrutin, president="c1"):
    """Un choix par poste : candidat pour président, blanc ailleurs."""
    from app.referentiel import POSTES

    choix = [{"positionId": p["id"], "candidateId": None} for p in POSTES]
    if president:
        choix[0]["candidateId"] = str(scrutin[president].id)
    return choix


def test_les_membres_ceei_ne_recoivent_pas_d_invitation(scrutin):
    assert set(scrutin["tokens"]) == {"kossi@example.com", "afi@example.com", "yao@example.com"}


def test_le_jeton_n_est_stocke_que_sous_forme_d_empreinte(db, scrutin):
    stored = set(db.scalars(select(VotingToken.token_hash)))
    assert not (stored & set(scrutin["tokens"].values()))
    assert all(len(h) == 64 for h in stored)


def test_ouvrir_le_lien_ne_consomme_pas_le_jeton(client, scrutin):
    token = scrutin["tokens"]["afi@example.com"]
    for _ in range(2):
        res = client.post("/api/vote/session", json={"token": token})
        assert res.status_code == 200
    data = res.json()
    assert data["voter"] == {"firstName": "Afi"}
    assert data["election"]["round"]["status"] == "ouvert"
    assert [p["id"] for p in data["positions"]] == ["president"]  # seul poste du scénario avec des candidats
    assert {c["lastName"] for c in data["candidates"]} == {"KPODAR", "AYITE"}


def test_vote_puis_double_vote_refuse(client, db, scrutin):
    token = scrutin["tokens"]["kossi@example.com"]
    assert client.post("/api/vote/ballot", json={"token": token, "choices": bulletin(scrutin)}).status_code == 201
    assert client.post("/api/vote/ballot", json={"token": token, "choices": bulletin(scrutin, "c2")}).json()["detail"] == "deja_vote"
    assert client.post("/api/vote/session", json={"token": token}).status_code == 409
    assert db.scalar(select(func.count()).select_from(Ballot)) == 1
    assert db.scalar(select(func.count()).select_from(Participation)) == 1


def test_bulletin_mal_forme_refuse(client, scrutin):
    token = scrutin["tokens"]["yao@example.com"]
    incomplet = bulletin(scrutin)[1:]  # sans le poste de président, le seul avec des candidats
    autre_poste = bulletin(scrutin)
    autre_poste[1]["candidateId"] = str(scrutin["c1"].id)  # candidat président proposé au poste de vice-président
    inconnu = bulletin(scrutin)
    inconnu[0]["candidateId"] = "00000000-0000-0000-0000-000000000000"
    for choix in (incomplet, autre_poste, inconnu):
        res = client.post("/api/vote/ballot", json={"token": token, "choices": choix})
        assert res.status_code == 422 and res.json()["detail"] == "bulletin_invalide"
    # Aucun de ces essais n'a consommé le droit de vote.
    assert client.post("/api/vote/ballot", json={"token": token, "choices": bulletin(scrutin)}).status_code == 201


def test_jeton_invalide_puis_limitation(client):
    for _ in range(50):
        assert client.post("/api/vote/session", json={"token": "faux"}).status_code == 401
    assert client.post("/api/vote/session", json={"token": "faux"}).status_code == 429


def test_jeton_revoque(client, db, scrutin):
    from datetime import UTC, datetime

    token = scrutin["tokens"]["afi@example.com"]
    vt = db.scalars(select(VotingToken)).first()
    for v in db.scalars(select(VotingToken)):
        v.revoked_at = datetime.now(UTC)
    db.commit()
    assert vt is not None
    assert client.post("/api/vote/session", json={"token": token}).json()["detail"] == "jeton_invalide"


def test_scrutin_ferme(client, db, scrutin):
    scrutin["round"].phase_override = "cloture"
    db.commit()
    res = client.post("/api/vote/session", json={"token": scrutin["tokens"]["afi@example.com"]})
    assert res.status_code == 423 and res.json()["detail"] == "scrutin_ferme"


def test_l_urne_reste_anonyme_apres_le_vote(client, db, scrutin):
    client.post("/api/vote/ballot", json={"token": scrutin["tokens"]["afi@example.com"], "choices": bulletin(scrutin)})
    ballot = db.scalars(select(Ballot)).one()
    assert set(vars(ballot)) - {"_sa_instance_state"} == {"id", "round_id"}
    choix = db.scalars(select(BallotChoice)).all()
    # Seul le poste avec des candidats est enregistré : les blancs des postes vacants sont ignorés.
    assert len(choix) == 1 and sum(c.candidate_id is not None for c in choix) == 1


def test_resultats_publies_seulement_apres_publication(client, db, scrutin):
    for email, president in (("kossi@example.com", "c1"), ("afi@example.com", "c1"), ("yao@example.com", None)):
        client.post("/api/vote/ballot", json={"token": scrutin["tokens"][email], "choices": bulletin(scrutin, president)})
    assert client.get("/api/results").json() == {"published": False}

    scrutin["round"].published_status = "provisoire"
    db.commit()
    res = client.get("/api/results").json()
    assert res["published"] is True and res["round"] == 1 and res["status"] == "provisoire"
    assert res["registered"] == 3 and res["voters"] == 3  # le membre de la CEEI n'est pas inscrit
    president = next(p for p in res["positions"] if p["positionId"] == "president")
    votes = {c["candidateId"]: c["votes"] for c in president["candidates"]}
    assert votes == {str(scrutin["c1"].id): 2, str(scrutin["c2"].id): 0}
    assert president["blankVotes"] == 1


def test_en_tetes_de_securite_et_de_cache(client, scrutin):
    vote = client.post("/api/vote/session", json={"token": scrutin["tokens"]["afi@example.com"]})
    assert vote.headers["Cache-Control"] == "no-store"  # jamais de bulletin ni de prénom en cache
    assert vote.headers["X-Content-Type-Options"] == "nosniff" and vote.headers["X-Frame-Options"] == "DENY"
    assert vote.headers["Server-Timing"].startswith("app;dur=")
    public = client.get("/api/election")
    assert "s-maxage=10" in public.headers["Cache-Control"]
    assert client.get("/api/ceei/dashboard").headers["Cache-Control"] == "no-store"


def test_garde_de_production():
    import pytest

    from app.config import Settings

    with pytest.raises(RuntimeError, match="SESSION_SECRET"):
        Settings(environment="production", database_url="postgresql://x/y", session_secret="court", cors_origins=["https://a.example"]).check_production()
    with pytest.raises(RuntimeError, match="CORS_ORIGINS"):
        Settings(environment="production", database_url="postgresql://x/y", session_secret="s" * 40, cors_origins=["*"]).check_production()
    Settings(
        environment="production", database_url="postgresql://x/y", session_secret="s" * 40, cors_origins=["https://a.example"], relay_secret="r" * 40
    ).check_production()
