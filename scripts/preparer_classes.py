"""Fusionne les fichiers « INFOS ETUDIANTS » par classe en un seul classeur importable.

    python scripts/preparer_classes.py donnees/2026-2027/brut donnees/2026-2027/liste-electorale.xlsx

Puis contrôler (rien n'est écrit en base) :
    python -m app.importer donnees/2026-2027/liste-electorale.xlsx

Les corrections automatiques sont listées dans rapports/ (dossier exclu de Git : données personnelles).
"""

import csv
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.importer.preparation import read_class_file, write_output  # noqa: E402


def main(source: Path, out: Path, rapports: Path = Path("rapports")) -> int:
    files = sorted(f for f in source.glob("*.xlsx") if not f.name.startswith("~$"))
    if not files:
        print(f"Aucun fichier .xlsx dans {source}", file=sys.stderr)
        return 2

    all_rows, all_corrections, problems = [], [], []
    for path in files:
        rows, corrections, file_problems = read_class_file(path)
        all_rows += rows
        all_corrections += corrections
        problems += file_problems
        print(f"  {path.name:<45} {len(rows):>3} étudiant(s)")

    write_output(all_rows, out)
    rapports.mkdir(parents=True, exist_ok=True)
    log = rapports / f"preparation-{datetime.now():%Y%m%d-%H%M%S}.csv"
    with log.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(["Fichier", "Ligne", "Champ", "Avant", "Après", "Raison"])
        for c in all_corrections:
            writer.writerow([c.file, c.row, c.field, c.before, c.after, c.reason])

    print(f"\n{len(files)} fichier(s), {len(all_rows)} étudiant(s) : {out}")
    print(f"{len(all_corrections)} correction(s) automatique(s) : {log}")
    for p in problems:
        print(f"  PROBLÈME : {p}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
