"""Génère des fichiers Excel FICTIFS au format attendu, avec quelques erreurs volontaires.

    python scripts/generer_exemple.py donnees/exemple

Sert à tester l'import avant de recevoir les vrais fichiers des étudiants.
"""

import random
import sys
from pathlib import Path

from openpyxl import Workbook

PRENOMS = ["Kossi", "Komlan", "Kodjo", "Yao", "Koffi", "Edem", "Elom", "Afi", "Ama", "Akossiwa", "Abla", "Essi", "Dzifa", "Kafui", "Sena"]
NOMS = ["AGBEKO", "MENSAH", "KPODAR", "DOGBE", "ATTISSO", "LAWSON", "KOUDJO", "TCHALLA", "AMOUZOU", "ADJOVI", "AKAKPO", "AYITE"]
GROUPES = [("tc-l1.xlsx", "TC", "L1", 40), ("tc-l2.xlsx", "Tronc commun", "Licence 2", 35), ("glsi-l3.xlsx", "GLSI", "L3", 25), ("asr-l3.xlsx", "ASR", "3", 20)]


def main(out: Path) -> None:
    random.seed(2027)
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    premier_email = None
    for fichier, filiere, niveau, effectif in GROUPES:
        wb = Workbook()
        ws = wb.active
        ws.append(["Liste à remplir par chaque étudiant"])
        ws.append([])
        ws.append(["Nom", "Prénoms", "Contact", "Adresse e-mail", "Filière", "Niveau"])
        for _ in range(effectif):
            n += 1
            p, nom = random.choice(PRENOMS), random.choice(NOMS)
            email = f"{p}.{nom}{n}@example.com".lower()
            premier_email = premier_email or email
            ws.append([nom, p, f"9{random.randint(0, 9)}{random.randint(100000, 999999)}", email, filiere, niveau])
        # Erreurs volontaires
        ws.append(["", "Sans", "90000000", f"sans.nom{n}@example.com", filiere, niveau])
        ws.append(["ERREUR", "Email", "90000001", "pas-une-adresse", filiere, niveau])
        ws.append(["ERREUR", "Telephone", "1234", f"tel{n}@example.com", filiere, niveau])
        wb.save(out / fichier)
    (out / "membres-ceei.txt").write_text(f"{premier_email}\n", encoding="utf-8")
    print(f"{len(GROUPES)} fichiers fictifs écrits dans {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "donnees/exemple"))
