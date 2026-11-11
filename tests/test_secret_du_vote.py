"""Garde-fous du secret du vote (cahier des charges §9).

Ces tests échouent si quelqu'un ajoute un jour à l'urne une colonne qui permettrait
de relier un bulletin à un étudiant (identifiant, jeton, participation ou heure de dépôt).
"""

from sqlalchemy import DateTime

from app.models import Ballot, BallotChoice, Participation

TABLES_IDENTIFIANTES = {"students", "voting_tokens", "participations", "admin_users"}


def colonnes(model):
    return {c.name for c in model.__table__.columns}


def cibles_des_cles_etrangeres(model):
    return {fk.column.table.name for c in model.__table__.columns for fk in c.foreign_keys}


def test_le_bulletin_ne_contient_que_son_identifiant_et_son_tour():
    assert colonnes(Ballot) == {"id", "round_id"}


def test_les_choix_ne_contiennent_que_poste_et_candidat():
    assert colonnes(BallotChoice) == {"ballot_id", "position_id", "candidate_id"}


def test_aucun_lien_de_l_urne_vers_l_identite_des_electeurs():
    for model in (Ballot, BallotChoice):
        assert not (cibles_des_cles_etrangeres(model) & TABLES_IDENTIFIANTES), model.__tablename__


def test_aucune_heure_dans_l_urne_ni_dans_la_participation():
    for model in (Ballot, BallotChoice, Participation):
        assert not any(isinstance(c.type, DateTime) for c in model.__table__.columns), model.__tablename__


def test_participation_sans_lien_vers_le_bulletin():
    assert "ballots" not in cibles_des_cles_etrangeres(Participation)
    assert colonnes(Participation) == {"round_id", "student_id"}
