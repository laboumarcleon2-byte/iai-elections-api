"""Import des étudiants depuis un ou plusieurs fichiers Excel (cahier des charges §4.2 et §4.3).

Contrôles : champs obligatoires, e-mail valide, téléphone togolais, filière et niveau existants
et compatibles (TC en L1-L2, GLSI et ASR en L3), doublons dans les fichiers et avec la base.
Les UUID sont générés par la base : ils ne doivent pas figurer dans les fichiers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.importer.normalize import (
    normalize_email,
    normalize_filiere,
    normalize_first_names,
    normalize_last_name,
    normalize_niveau,
    normalize_phone,
    simplify,
)
from app.models import AuditLog, Student
from app.referentiel import FILIERES, is_valid_combo

FIELDS = ("last_name", "first_names", "phone", "email", "filiere", "niveau")
LABELS = {
    "last_name": "Nom",
    "first_names": "Prénoms",
    "phone": "Contact",
    "email": "Adresse e-mail",
    "filiere": "Filière",
    "niveau": "Niveau",
}


@dataclass
class Issue:
    file: str
    row: int | None
    field: str | None
    message: str
    severity: str = "erreur"  # erreur : ligne rejetée ; avertissement : ligne gardée, à vérifier


@dataclass
class StudentRow:
    file: str
    row: int
    last_name: str
    first_names: str
    phone: str
    email: str
    filiere: str
    niveau: str
    is_ceei_member: bool = False


@dataclass
class ImportReport:
    files: list[str] = field(default_factory=list)
    rows_read: int = 0
    valid: list[StudentRow] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    inserted: int = 0
    applied: bool = False

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "erreur"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "avertissement"]

    @property
    def rejected_rows(self) -> int:
        return len({(i.file, i.row) for i in self.errors if i.row is not None})


def _header_field(header: object) -> str | None:
    """Reconnaît une colonne d'après son titre, quelle que soit la façon de l'écrire."""
    h = simplify(header)
    if not h:
        return None
    if h.startswith("prenom"):
        return "first_names"
    if h in {"nom", "noms", "nom de famille", "nom famille"}:
        return "last_name"
    if "mail" in h:
        return "email"
    if any(k in h for k in ("contact", "telephone", "tel", "numero", "whatsapp")):
        return "phone"
    if "filiere" in h or "specialite" in h:
        return "filiere"
    if "niveau" in h or "classe" in h or "annee" in h:
        return "niveau"
    if h in {"uuid", "id", "identifiant"}:
        return "ignored_id"
    return None


def _find_header(rows: list[tuple]) -> tuple[int, dict[str, int]] | None:
    """Cherche la ligne de titres dans les 10 premières lignes (certains fichiers ont un titre au-dessus)."""
    for index, row in enumerate(rows[:10]):
        mapping: dict[str, int] = {}
        for col, value in enumerate(row):
            name = _header_field(value)
            if name and name not in mapping:
                mapping[name] = col
        if sum(1 for f in FIELDS if f in mapping) >= 4:
            return index, mapping
    return None


def read_files(paths: list[Path]) -> ImportReport:
    """Lit et contrôle les fichiers, sans rien écrire en base."""
    report = ImportReport()
    seen_emails: dict[str, StudentRow] = {}
    seen_names: dict[tuple[str, str], StudentRow] = {}

    for path in paths:
        name = path.name
        report.files.append(name)
        try:
            workbook = load_workbook(path, read_only=True, data_only=True)
        except Exception as exc:  # fichier corrompu, mauvais format…
            report.issues.append(Issue(name, None, None, f"Fichier illisible : {exc.__class__.__name__}"))
            continue

        for sheet in workbook.worksheets:
            rows = [tuple(r) for r in sheet.iter_rows(values_only=True)]
            found = _find_header(rows)
            if not found:
                if any(any(c not in (None, "") for c in r) for r in rows):
                    report.issues.append(
                        Issue(name, None, None, f"Feuille « {sheet.title} » : colonnes Nom, Prénoms, Contact, E-mail, Filière, Niveau introuvables")
                    )
                continue
            header_index, mapping = found
            if "ignored_id" in mapping:
                report.issues.append(
                    Issue(name, None, None, "Colonne d'identifiant ignorée : les UUID sont générés par la plateforme.", "avertissement")
                )
            missing = [LABELS[f] for f in FIELDS if f not in mapping]
            if missing:
                report.issues.append(Issue(name, None, None, f"Feuille « {sheet.title} » : colonnes manquantes : {', '.join(missing)}"))
                continue

            for offset, raw in enumerate(rows[header_index + 1 :], start=header_index + 2):
                values = {f: (raw[mapping[f]] if mapping[f] < len(raw) else None) for f in FIELDS}
                if all(v in (None, "") or str(v).strip() == "" for v in values.values()):
                    continue  # ligne vide
                report.rows_read += 1
                row_issues: list[Issue] = []

                def bad(f: str, msg: str) -> None:
                    row_issues.append(Issue(name, offset, LABELS[f], msg))

                last_name = normalize_last_name(values["last_name"])
                first_names = normalize_first_names(values["first_names"])
                if not last_name:
                    bad("last_name", "Nom manquant")
                if not first_names:
                    bad("first_names", "Prénoms manquants")

                email = normalize_email(values["email"])
                if not str(values["email"] or "").strip():
                    bad("email", "Adresse e-mail manquante")
                elif email is None:
                    bad("email", f"Adresse e-mail invalide : « {values['email']} »")

                phone = normalize_phone(values["phone"])
                if not str(values["phone"] or "").strip():
                    bad("phone", "Numéro de téléphone manquant")
                elif phone is None:
                    bad("phone", f"Numéro de téléphone invalide (8 chiffres attendus) : « {values['phone']} »")

                filiere = normalize_filiere(values["filiere"])
                niveau = normalize_niveau(values["niveau"])
                if filiere is None:
                    bad("filiere", f"Filière inconnue : « {values['filiere'] or ''} » (attendu : {', '.join(FILIERES)})")
                if niveau is None:
                    bad("niveau", f"Niveau inconnu : « {values['niveau'] or ''} » (attendu : Licence 1, 2 ou 3)")
                if filiere and niveau and not is_valid_combo(filiere, niveau):
                    bad("niveau", f"{filiere} n'existe pas en {niveau} (TC : Licence 1-2 ; GLSI et ASR : Licence 3)")

                if email and email in seen_emails:
                    first = seen_emails[email]
                    bad("email", f"Doublon : même e-mail que {first.file}, ligne {first.row}")

                if row_issues:
                    report.issues.extend(row_issues)
                    continue

                student = StudentRow(name, offset, last_name, first_names, phone, email, filiere, niveau)  # type: ignore[arg-type]
                key = (last_name, simplify(first_names))
                if key in seen_names:
                    other = seen_names[key]
                    report.issues.append(
                        Issue(name, offset, "Nom", f"Même nom et prénoms que {other.file}, ligne {other.row} (e-mail différent) : à vérifier", "avertissement")
                    )
                seen_names.setdefault(key, student)
                seen_emails[email] = student  # type: ignore[index]
                report.valid.append(student)
        workbook.close()
    return report


def read_ceei_members(path: Path) -> set[str]:
    """Liste des e-mails des membres de la CEEI (fichier texte, une adresse par ligne, ou Excel)."""
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        workbook = load_workbook(path, read_only=True, data_only=True)
        cells = [c for ws in workbook.worksheets for r in ws.iter_rows(values_only=True) for c in r]
        workbook.close()
    else:
        cells = path.read_text(encoding="utf-8").splitlines()
    return {e for e in (normalize_email(c) for c in cells) if e}


def check_against_database(report: ImportReport, db: Session) -> None:
    """Rejette les étudiants dont l'e-mail existe déjà en base."""
    emails = [s.email for s in report.valid]
    existing: set[str] = set()
    for chunk in range(0, len(emails), 500):
        existing |= set(db.scalars(select(Student.email).where(Student.email.in_(emails[chunk : chunk + 500]))))
    if not existing:
        return
    kept = []
    for s in report.valid:
        if s.email in existing:
            report.issues.append(Issue(s.file, s.row, "Adresse e-mail", "Déjà présent dans la base (import précédent)"))
        else:
            kept.append(s)
    report.valid = kept


def apply_ceei_members(report: ImportReport, members: set[str]) -> None:
    found = set()
    for s in report.valid:
        if s.email in members:
            s.is_ceei_member = True
            found.add(s.email)
    for email in sorted(members - found):
        report.issues.append(
            Issue("membres CEEI", None, "Adresse e-mail", f"{email} ne correspond à aucun étudiant importé", "avertissement")
        )


def save(report: ImportReport, db: Session, actor: str = "Script d'import") -> None:
    """Enregistre les étudiants valides en une seule transaction (tout ou rien)."""
    try:
        db.add_all(
            Student(
                last_name=s.last_name,
                first_names=s.first_names,
                phone=s.phone,
                email=s.email,
                filiere=s.filiere,
                niveau=s.niveau,
                is_ceei_member=s.is_ceei_member,
            )
            for s in report.valid
        )
        ceei = sum(1 for s in report.valid if s.is_ceei_member)
        db.add(
            AuditLog(
                actor=actor,
                action="Import des étudiants",
                detail=f"{len(report.valid)} étudiants importés depuis {len(report.files)} fichier(s), dont {ceei} membres de la CEEI ; {report.rejected_rows} ligne(s) rejetée(s).",
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    report.inserted = len(report.valid)
    report.applied = True
