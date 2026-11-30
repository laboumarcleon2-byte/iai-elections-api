"""Préparation des fichiers « INFOS ETUDIANTS » envoyés par classe (un fichier par classe : TC1-A, GLSI3-B…).

Ces fichiers n'ont pas de colonnes Filière et Niveau : on les déduit du nom du fichier
(« TC1 » → Tronc Commun, Licence 1). La lettre de la classe (A, B, C…) n'est pas conservée.
Les colonnes inutiles à la plateforme (quartier de résidence, contact parent) sont écartées.
Le résultat est un classeur au format attendu par `python -m app.importer`.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from openpyxl import Workbook, load_workbook

from app.importer.normalize import clean_spaces, simplify

OUTPUT_HEADER = ("Nom", "Prénoms", "Contact", "Adresse e-mail", "Filière", "Niveau")

_CLASS_IN_NAME = re.compile(r"\b(TC|GLSI|ASR)\s*-?\s*([123])", re.IGNORECASE)

# Fautes de frappe fréquentes dans le domaine des adresses Gmail.
_DOMAIN_TYPOS = {
    "gamil.com": "gmail.com",
    "gmial.com": "gmail.com",
    "gmai.com": "gmail.com",
    "gmail.co": "gmail.com",
    "gmail.con": "gmail.com",
    "gmail.cm": "gmail.com",
    "gmaill.com": "gmail.com",
    "gmail.om": "gmail.com",
}


@dataclass(frozen=True)
class Correction:
    file: str
    row: int
    field: str
    before: str
    after: str
    reason: str


def class_from_filename(name: str) -> tuple[str, str] | None:
    """« GLSI 3-A_INFOS… » → (« GLSI », « Licence 3 »). None si le nom ne contient pas de classe."""
    match = _CLASS_IN_NAME.search(name)
    if not match:
        return None
    return match.group(1).upper(), f"Licence {match.group(2)}"


def fix_email(value: object) -> tuple[str, str | None]:
    """Corrige ce qui peut l'être sans risque. Renvoie (adresse, raison de la correction ou None)."""
    raw = clean_spaces(value).replace(" ", "").lower()
    if "@" not in raw:
        return raw, None
    local, _, domain = raw.rpartition("@")
    reasons = []
    if "," in domain:
        domain = domain.replace(",", ".")
        reasons.append("virgule au lieu d'un point")
    if domain in _DOMAIN_TYPOS:
        domain = _DOMAIN_TYPOS[domain]
        reasons.append("faute de frappe dans le domaine")
    ascii_local = unicodedata.normalize("NFKD", local).encode("ascii", "ignore").decode()
    if ascii_local != local:
        local = ascii_local
        reasons.append("accents retirés (refusés par Gmail)")
    return f"{local}@{domain}", "; ".join(reasons) or None


def _column_map(header: tuple) -> dict[str, int]:
    """Repère Nom, Prénoms, E-mail et Contact (de l'étudiant, pas celui du parent)."""
    mapping: dict[str, int] = {}
    for col, value in enumerate(header):
        h = simplify(value)
        if h.startswith("prenom"):
            key = "first_names"
        elif h == "nom":
            key = "last_name"
        elif "mail" in h:
            key = "email"
        elif "contact" in h and "parent" not in h:
            key = "phone"
        else:
            continue
        mapping.setdefault(key, col)
    return mapping


def _cell(row: tuple, col: int | None) -> object:
    return row[col] if col is not None and col < len(row) else None


def _phone_text(value: object) -> tuple[str, str | None]:
    """Excel stocke souvent le numéro en nombre (93486048 ou 93486048.0).
    Si l'étudiant a mis deux numéros (« 99… / 71… »), on garde le premier."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value)), None
    text = clean_spaces(value)
    parts = [p.strip() for p in re.split(r"[/;]|\bou\b", text) if p.strip()]
    if len(parts) > 1:
        return parts[0], "plusieurs numéros : le premier est gardé"
    return text, None


def _read_rows(name: str, data: list[tuple], filiere: str, niveau: str) -> tuple[list[list[str]], list[Correction]]:
    mapping = _column_map(data[0])
    rows: list[list[str]] = []
    corrections: list[Correction] = []
    for number, raw in enumerate(data[1:], start=2):
        last = clean_spaces(_cell(raw, mapping.get("last_name")))
        first = clean_spaces(_cell(raw, mapping.get("first_names")))
        if not last and not first:
            continue
        original = clean_spaces(_cell(raw, mapping.get("email"))).lower()
        email, reason = fix_email(original)
        if reason:
            corrections.append(Correction(name, number, "Adresse e-mail", original, email, reason))
        phone, phone_reason = _phone_text(_cell(raw, mapping.get("phone")))
        if phone_reason:
            before = clean_spaces(_cell(raw, mapping.get("phone")))
            corrections.append(Correction(name, number, "Contact", before, phone, phone_reason))
        rows.append([last, first, phone, email, filiere, niveau])
    return rows, corrections


def read_class_file(path: Path) -> tuple[list[list[str]], list[Correction], list[str]]:
    """Lit un fichier de classe. Renvoie (lignes au format de sortie, corrections, problèmes de fichier)."""
    found = class_from_filename(path.name)
    if not found:
        return [], [], [f"{path.name} : classe introuvable dans le nom du fichier"]
    filiere, niveau = found
    rows: list[list[str]] = []
    corrections: list[Correction] = []
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        for sheet in workbook.worksheets:
            data = [tuple(r) for r in sheet.iter_rows(values_only=True)]
            if not any(any(c not in (None, "") for c in r) for r in data):
                continue  # feuille vide
            if not {"last_name", "first_names"} <= _column_map(data[0]).keys():
                return [], [], [f"{path.name}, feuille « {sheet.title} » : colonnes Nom / Prénoms introuvables"]
            sheet_rows, sheet_corrections = _read_rows(path.name, data, filiere, niveau)
            rows += sheet_rows
            corrections += sheet_corrections
    finally:
        workbook.close()
    return rows, corrections, []


def write_output(rows: list[list[str]], out: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Liste électorale"
    sheet.append(list(OUTPUT_HEADER))
    for row in rows:
        sheet.append(row)
    out.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(out)
