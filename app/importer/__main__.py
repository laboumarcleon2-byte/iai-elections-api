"""Ligne de commande d'import des étudiants.

Exemples :
    python -m app.importer donnees/                          # contrôle seulement (rien n'est écrit)
    python -m app.importer donnees/ --membres-ceei ceei.txt  # marque les membres de la CEEI
    python -m app.importer donnees/ --appliquer              # écrit en base après contrôle

Le compte rendu détaillé (CSV) est écrit dans rapports/, dossier exclu de Git :
il contient des données personnelles.
"""

import argparse
import csv
import sys
from datetime import datetime
from pathlib import Path

from app.db import SessionLocal
from app.importer.excel import apply_ceei_members, check_against_database, read_ceei_members, read_files, save


def collect(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            files += sorted(f for f in p.iterdir() if f.suffix.lower() in {".xlsx", ".xlsm"} and not f.name.startswith("~$"))
        elif p.exists():
            files.append(p)
        else:
            print(f"Introuvable : {p}", file=sys.stderr)
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.importer", description="Importe les étudiants depuis des fichiers Excel.")
    parser.add_argument("chemins", nargs="+", help="fichiers .xlsx ou dossiers qui en contiennent")
    parser.add_argument("--membres-ceei", type=Path, help="liste des e-mails des membres de la CEEI (.txt ou .xlsx)")
    parser.add_argument("--appliquer", action="store_true", help="écrit les étudiants valides en base (sinon : contrôle seulement)")
    parser.add_argument("--motif", help="obligatoire si la liste électorale est déjà validée : raison de l'ajout (inscrite au journal)")
    parser.add_argument("--rapport", type=Path, default=Path("rapports"), help="dossier du compte rendu CSV")
    args = parser.parse_args(argv)

    files = collect(args.chemins)
    if not files:
        print("Aucun fichier Excel à importer.", file=sys.stderr)
        return 2

    report = read_files(files)
    if args.membres_ceei:
        apply_ceei_members(report, read_ceei_members(args.membres_ceei))

    with SessionLocal() as db:
        check_against_database(report, db)
        if args.appliquer and report.valid:
            from sqlalchemy import select

            from app.models import Election

            validated = db.scalar(select(Election).where(Election.list_validated_at.is_not(None)))
            if validated is not None:
                # §4.5 : après validation, tout ajout est une procédure exceptionnelle, motivée et tracée.
                if not (args.motif and len(args.motif.strip()) >= 5):
                    print("La liste électorale est déjà validée : ajoutez --motif \"…\" (raison de l'ajout, inscrite au journal).", file=sys.stderr)
                    return 1
                save(report, db, actor=f"Script d'import (après validation de la liste) — motif : {args.motif.strip()[:120]}")
            else:
                save(report, db)

    args.rapport.mkdir(parents=True, exist_ok=True)
    out = args.rapport / f"import-{datetime.now():%Y%m%d-%H%M%S}.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig : lisible directement dans Excel
        writer = csv.writer(f, delimiter=";")
        writer.writerow(["Gravité", "Fichier", "Ligne", "Champ", "Message"])
        for i in report.issues:
            writer.writerow([i.severity, i.file, i.row or "", i.field or "", i.message])

    ceei = sum(1 for s in report.valid if s.is_ceei_member)
    print("\nCOMPTE RENDU D'IMPORT")
    print(f"  Fichiers lus           : {len(report.files)}")
    print(f"  Lignes lues            : {report.rows_read}")
    print(f"  Étudiants valides      : {len(report.valid)} (dont {ceei} membres de la CEEI)")
    print(f"  Lignes rejetées        : {report.rejected_rows}")
    print(f"  Erreurs / avertissements : {len(report.errors)} / {len(report.warnings)}")
    if report.applied:
        print(f"  ÉCRITS EN BASE         : {report.inserted}")
    else:
        print("  Rien n'a été écrit en base (ajoutez --appliquer après vérification).")
    print(f"  Détail                 : {out}")
    for i in report.issues[:15]:
        where = f"{i.file}" + (f", ligne {i.row}" if i.row else "")
        print(f"   - [{i.severity}] {where} — {i.field or ''} : {i.message}")
    if len(report.issues) > 15:
        print(f"   … et {len(report.issues) - 15} autre(s), voir le fichier de détail.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
