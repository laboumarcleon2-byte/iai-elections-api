import pytest

from app.importer.normalize import (
    normalize_email,
    normalize_filiere,
    normalize_first_names,
    normalize_last_name,
    normalize_niveau,
    normalize_phone,
)


@pytest.mark.parametrize(
    ("saisie", "attendu"),
    [
        ("90 12 34 56", "+22890123456"),
        ("+228 99-12-34-56", "+22899123456"),
        ("0022870123456", "+22870123456"),
        (90123456, "+22890123456"),
        ("90123456.0", "+22890123456"),  # nombre converti par Excel
        ("22212345", "+22822212345"),  # fixe
        ("1234", None),
        ("80123456", None),  # préfixe inexistant
        ("", None),
    ],
)
def test_telephone(saisie, attendu):
    assert normalize_phone(saisie) == attendu


@pytest.mark.parametrize(
    ("saisie", "attendu"),
    [
        ("glsi", "GLSI"),
        ("Génie Logiciel et Systèmes d'Information", "GLSI"),
        ("génie-logiciel", "GLSI"),
        ("ASR", "ASR"),
        ("Administration système et réseau", "ASR"),
        ("tronc commun", "TC"),
        ("TC", "TC"),
        ("Médecine", None),
        ("", None),
    ],
)
def test_filiere(saisie, attendu):
    assert normalize_filiere(saisie) == attendu


@pytest.mark.parametrize(
    ("saisie", "attendu"),
    [
        ("L1", "Licence 1"),
        ("licence 2", "Licence 2"),
        ("Licence3", "Licence 3"),
        ("3", "Licence 3"),
        ("1ère année", "Licence 1"),
        ("L4", None),
        ("Master 1", None),
        (None, None),
    ],
)
def test_niveau(saisie, attendu):
    assert normalize_niveau(saisie) == attendu


def test_email():
    assert normalize_email("  Kossi.AGBEKO@Example.COM ") == "kossi.agbeko@example.com"
    assert normalize_email("pas-une-adresse") is None
    assert normalize_email("kossi@") is None
    assert normalize_email("") is None


def test_noms():
    assert normalize_last_name("  agbeko ") == "AGBEKO"
    assert normalize_first_names("kossi   edem") == "Kossi Edem"
    assert normalize_first_names("jean-marc") == "Jean-Marc"
