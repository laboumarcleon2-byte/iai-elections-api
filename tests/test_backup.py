"""Sauvegarde chiffrée et restauration de contrôle (§18 : tester la restauration avant le scrutin)."""

import pytest
from sqlalchemy import create_engine, select

from app import backup
from app.models import Ballot, BallotChoice, Candidate, Student

from .test_vote import bulletin

PHRASE = "une-phrase-de-passe-solide"


def test_chiffrement_aller_retour_et_mauvaise_phrase(db, scrutin):
    payload = backup.snapshot(db)
    blob = backup.encrypt(payload, PHRASE)
    assert blob.startswith(backup.MAGIC)
    assert b"afi@example.com" not in blob and b"MENSAH" not in blob  # illisible sans la phrase
    assert backup.counts_of(backup.decrypt(blob, PHRASE)) == backup.counts_of(payload)
    with pytest.raises(backup.BackupError, match="Phrase de passe incorrecte"):
        backup.decrypt(blob, "une-autre-phrase-de-passe")
    with pytest.raises(backup.BackupError):
        backup.encrypt(payload, "courte")


def test_restauration_complete_et_identique(client, db, scrutin, tmp_path):
    token = scrutin["tokens"]["afi@example.com"]
    assert client.post("/api/vote/ballot", json={"token": token, "choices": bulletin(scrutin)}).status_code == 201
    payload = backup.decrypt(backup.encrypt(backup.snapshot(db), PHRASE), PHRASE)

    engine = create_engine(f"sqlite:///{(tmp_path / 'restauree.db').as_posix()}")
    restored = backup.restore(payload, engine)
    assert restored == backup.counts_of(payload) and restored["ballots"] == 1
    with engine.connect() as conn:
        assert {r.email for r in conn.execute(select(Student))} == {s.email for s in db.scalars(select(Student))}
        assert conn.execute(select(Candidate.last_name).order_by(Candidate.last_name)).scalars().all() == ["AYITE", "KPODAR"]
        assert len(conn.execute(select(BallotChoice)).all()) == len(db.scalars(select(BallotChoice)).all())
        assert conn.execute(select(Ballot.id)).scalar() == db.scalar(select(Ballot.id))

    # Jamais par-dessus une base qui contient déjà des données.
    with pytest.raises(backup.BackupError, match="déjà des données"):
        backup.restore(payload, engine)
