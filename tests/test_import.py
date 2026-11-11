import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.importer.excel import apply_ceei_members, check_against_database, read_files, save
from app.models import AuditLog, Student

from .conftest import HEADERS

VALIDES = [
    ["agbeko", "kossi", "90123456", "kossi.agbeko@example.com", "GLSI", "L3"],
    ["MENSAH", "Afi", "+228 91 23 45 67", "afi.mensah@example.com", "Tronc commun", "Licence 1"],
    ["Dogbe", "Ama", "70123456", "ama.dogbe@example.com", "asr", "3"],
]


def messages(report):
    return [(i.row, i.field, i.message) for i in report.issues]


def test_lignes_valides_normalisees(xlsx):
    report = read_files([xlsx("promo.xlsx", HEADERS, VALIDES)])
    assert report.rows_read == 3
    assert not report.errors
    s = report.valid[0]
    assert (s.last_name, s.first_names, s.phone, s.email, s.filiere, s.niveau) == (
        "AGBEKO",
        "Kossi",
        "+22890123456",
        "kossi.agbeko@example.com",
        "GLSI",
        "Licence 3",
    )


def test_chaque_erreur_est_signalee_avec_sa_ligne(xlsx):
    rows = [
        VALIDES[0],
        ["", "Yao", "90123457", "yao@example.com", "TC", "L1"],  # ligne 3 : nom manquant
        ["KOUDJO", "Yao", "90123458", "pas-un-email", "TC", "L1"],  # 4 : e-mail invalide
        ["LAWSON", "Essi", "1234", "essi@example.com", "TC", "L2"],  # 5 : téléphone invalide
        ["TCHALLA", "Akossiwa", "90123459", "ako@example.com", "TC", "L3"],  # 6 : TC n'existe pas en L3
        ["ADJOVI", "Sena", "90123460", "sena@example.com", "GLSI", "L2"],  # 7 : GLSI n'existe pas en L2
        ["AKAKPO", "Enyonam", "90123461", "eny@example.com", "Médecine", "L1"],  # 8 : filière inconnue
        ["AYITE", "Kodjo", "90123462", "KOSSI.AGBEKO@example.com", "TC", "L1"],  # 9 : doublon d'e-mail
        [None, None, None, None, None, None],  # ligne vide : ignorée
    ]
    report = read_files([xlsx("promo.xlsx", HEADERS, rows)])
    msgs = messages(report)
    assert report.rows_read == 8
    assert len(report.valid) == 1
    assert report.rejected_rows == 7
    assert (3, "Nom", "Nom manquant") in msgs
    assert any(r == 4 and f == "Adresse e-mail" and "invalide" in m for r, f, m in msgs)
    assert any(r == 5 and f == "Contact" for r, f, m in msgs)
    assert any(r == 6 and "TC n'existe pas en Licence 3" in m for r, f, m in msgs)
    assert any(r == 7 and "GLSI n'existe pas en Licence 2" in m for r, f, m in msgs)
    assert any(r == 8 and "Filière inconnue" in m for r, f, m in msgs)
    assert any(r == 9 and "Doublon" in m and "ligne 2" in m for r, f, m in msgs)


def test_plusieurs_fichiers_titres_varies_et_colonne_uuid(xlsx):
    f1 = xlsx("glsi.xlsx", HEADERS, [VALIDES[0]])
    f2 = xlsx(
        "tc.xlsx",
        ["UUID", "NOM", "Prénom(s)", "Téléphone", "E-mail", "Filière", "Classe"],
        [["x", "MENSAH", "Afi", "91234567", "afi.mensah@example.com", "TC", "L1"]],
        title="Liste des étudiants TC — à remplir",
    )
    report = read_files([f1, f2])
    assert len(report.valid) == 2
    assert not report.errors
    assert any("UUID sont générés par la plateforme" in i.message for i in report.warnings)


def test_doublon_doublon_de_nom_signale_en_avertissement(xlsx):
    rows = [VALIDES[0], ["AGBEKO", "Kossi", "90999999", "autre.kossi@example.com", "GLSI", "L3"]]
    report = read_files([xlsx("promo.xlsx", HEADERS, rows)])
    assert len(report.valid) == 2
    assert any("Même nom et prénoms" in i.message for i in report.warnings)


def test_colonnes_manquantes(xlsx):
    report = read_files([xlsx("incomplet.xlsx", ["Nom", "Prénoms", "Adresse e-mail", "Filière"], [["A", "B", "a@example.com", "TC"]])])
    assert not report.valid
    assert report.errors


def test_membres_ceei_marques(xlsx):
    report = read_files([xlsx("promo.xlsx", HEADERS, VALIDES)])
    apply_ceei_members(report, {"ama.dogbe@example.com", "inconnu@example.com"})
    assert [s.email for s in report.valid if s.is_ceei_member] == ["ama.dogbe@example.com"]
    assert any("inconnu@example.com" in i.message for i in report.warnings)


def test_enregistrement_et_reimport(db, xlsx):
    path = xlsx("promo.xlsx", HEADERS, VALIDES)
    report = read_files([path])
    check_against_database(report, db)
    save(report, db)
    assert report.inserted == 3
    students = db.scalars(select(Student)).all()
    assert len(students) == 3
    assert all(s.id is not None for s in students)  # UUID généré automatiquement
    assert db.scalars(select(AuditLog)).one().action == "Import des étudiants"

    # Un 2e import du même fichier n'ajoute personne.
    again = read_files([path])
    check_against_database(again, db)
    assert not again.valid
    assert sum("Déjà présent" in i.message for i in again.errors) == 3


def test_la_base_refuse_un_couple_filiere_niveau_impossible(db):
    db.add(Student(last_name="X", first_names="Y", phone="+22890000000", email="x@example.com", filiere="TC", niveau="Licence 3"))
    with pytest.raises(IntegrityError):
        db.commit()
