from openpyxl import Workbook, load_workbook

from app.importer.preparation import class_from_filename, fix_email, read_class_file, write_output


def test_class_from_filename_reads_filiere_and_niveau_without_group_letter():
    assert class_from_filename("GLSI 3-A_INFOS ETUDIANTS 2026-2027.xlsx") == ("GLSI", "Licence 3")
    assert class_from_filename("TC1-B_INFOS_ETUDIANTS_2026-2027.xlsx") == ("TC", "Licence 1")
    assert class_from_filename("ASR3-B_INFOS ETUDIANTS 2026-2027.xlsx") == ("ASR", "Licence 3")
    assert class_from_filename("liste.xlsx") is None


def test_fix_email_corrects_domain_typo_and_accents():
    assert fix_email(" Kossi@gamil.com ") == ("kossi@gmail.com", "faute de frappe dans le domaine")
    email, reason = fix_email("bénédicte01@gmail.com")
    assert email == "benedicte01@gmail.com"
    assert "accents" in reason
    assert fix_email("ok@gmail.com") == ("ok@gmail.com", None)
    assert fix_email("kossi@gmail,com")[0] == "kossi@gmail.com"


def test_phone_with_two_numbers_keeps_the_first():
    from app.importer.preparation import _phone_text

    assert _phone_text("90000000 / 91000000") == ("90000000", "plusieurs numéros : le premier est gardé")
    assert _phone_text(90000000.0) == ("90000000", None)


def test_read_class_file_drops_parent_contact_quartier_and_group(tmp_path):
    path = tmp_path / "GLSI3-C_INFOS ETUDIANTS 2026-2027 .xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["NOM", "PRENOM(S)", "ADRESSE MAIL", "CLASSE (TC1-A)", "CONTACT", "CONTACT PARENT", "QUARTIER DE RESIDENCE"])
    ws.append(["DUPONT ", " Kossi", "kossi@gamil.com", "GLSI3-C", 90000000.0, 91000000, "Quartier"])
    ws.append([None, None, None, None, None, None, None])
    wb.save(path)

    rows, corrections, problems = read_class_file(path)

    assert problems == []
    assert rows == [["DUPONT", "Kossi", "90000000", "kossi@gmail.com", "GLSI", "Licence 3"]]
    assert len(corrections) == 1


def test_write_output_uses_importer_header(tmp_path):
    out = tmp_path / "liste.xlsx"
    write_output([["DUPONT", "Kossi", "90000000", "kossi@gmail.com", "TC", "Licence 1"]], out)
    header = next(load_workbook(out).active.iter_rows(values_only=True))
    assert header == ("Nom", "Prénoms", "Contact", "Adresse e-mail", "Filière", "Niveau")
