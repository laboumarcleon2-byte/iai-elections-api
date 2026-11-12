"""Environnement de test LOCAL : base SQLite (dev-local.db) remplie de données FICTIVES.

    python scripts/local.py preparer            # crée la base : étudiants fictifs, candidats, compte admin de test
    python scripts/local.py preparer --ouvert   # idem, avec le scrutin déjà ouvert (pour tester le vote)
    python scripts/local.py serveur             # lance l'API sur http://127.0.0.1:8000 avec cette base

Ne touche JAMAIS à Neon : la base est forcée ici, avant tout import de l'application,
et l'envoi d'e-mails est désactivé (les adresses fictives ne doivent rien recevoir).
Le frontend se branche dessus avec API_URL=http://127.0.0.1:8000/api (fichier frontend/.env.development.local).
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_FILE = ROOT / "dev-local.db"

os.environ.update(
    DATABASE_URL=f"sqlite:///{DB_FILE.as_posix()}",
    DATABASE_URL_DIRECT="",
    SMTP_HOST="",
    SMTP_USER="",
    SMTP_PASSWORD="",
    FRONTEND_URL="http://localhost:3000",
    ENVIRONMENT="development",
)
sys.path.insert(0, str(ROOT))

import argparse  # noqa: E402
import csv  # noqa: E402
import secrets  # noqa: E402
from datetime import UTC, datetime, timedelta  # noqa: E402

CANDIDATS = {
    "president": [("Edem", "KPODAR", "GLSI", "Licence 3", "Une voix pour chaque étudiant"), ("Selom", "AYITE", "ASR", "Licence 3", "Agir ensemble, maintenant")],
    "vice-president": [("Akossiwa", "ADJOVI", "TC", "Licence 2", "À votre écoute"), ("Komlan", "TCHALLA", "GLSI", "Licence 3", "Le sérieux avant tout")],
    "secretaire": [("Dzifa", "AMOUZOU", "TC", "Licence 2", "Informer, toujours"), ("Kodjo", "AKAKPO", "ASR", "Licence 3", "Des comptes rendus clairs")],
    "vice-secretaire": [("Sena", "LAWSON", "TC", "Licence 1", "Prête à servir")],
    "tresorier": [("Elom", "ATTISSO", "GLSI", "Licence 3", "Chaque franc compte"), ("Abla", "KOUDJO", "TC", "Licence 2", "Transparence totale")],
    "vice-tresorier": [("Koffi", "DOGBE", "ASR", "Licence 3", "Rigueur et confiance")],
    "caca": [("Kafui", "MENSAH", "TC", "Licence 2", "La culture pour tous"), ("Yao", "AGBEKO", "TC", "Licence 1", "Sport, art et amitié")],
    "vice-caca": [("Ama", "AYITE", "GLSI", "Licence 3", "Des activités pour chacun")],
}


def preparer(ouvert: bool) -> None:
    from app import models  # noqa: F401
    from app.config import get_settings
    from app.db import Base, SessionLocal, make_engine
    from app.importer.excel import apply_ceei_members, read_ceei_members, read_files, save
    from app.manage import create_admin, generate_invitations, init_election
    from app.models import Candidate

    if DB_FILE.exists():
        DB_FILE.unlink()
    Base.metadata.create_all(make_engine(get_settings().sqlalchemy_url))

    exemple = ROOT / "donnees" / "exemple"
    if not exemple.exists():
        from scripts.generer_exemple import main as generer

        generer(exemple)

    now = datetime.now(UTC).replace(second=0, microsecond=0)
    opens, closes = (now - timedelta(hours=1), now + timedelta(days=2)) if ouvert else (now + timedelta(days=7), now + timedelta(days=9))
    with SessionLocal() as db:
        election = init_election(db, 2027, opens, closes)
        report = read_files(sorted(exemple.glob("*.xlsx")))
        apply_ceei_members(report, read_ceei_members(exemple / "membres-ceei.txt"))
        save(report, db, actor="Script de test local")
        # Candidats rattachés à des étudiants fictifs de la liste (hors CEEI), un poste chacun (§5.4).
        from sqlalchemy import select

        from app.models import Student

        electeurs = iter(db.scalars(select(Student).where(Student.is_ceei_member.is_(False)).order_by(Student.email)).all())
        for poste, liste in CANDIDATS.items():
            for *_, slogan in liste:
                st = next(electeurs)
                db.add(Candidate(election_id=election.id, position_id=poste, student_id=st.id, first_name=st.first_names,
                                 last_name=st.last_name, filiere=st.filiere, niveau=st.niveau, slogan=slogan,
                                 programme=["Proposition fictive n° 1", "Proposition fictive n° 2"]))
        db.commit()

        password = secrets.token_urlsafe(12)
        create_admin(db, "admin@ceei.test", password, "Admin", "TEST")

        from app.elections import current_round

        issued = generate_invitations(db, current_round(db, election))
        out = ROOT / "rapports" / "liens-test-local.csv"
        out.parent.mkdir(exist_ok=True)
        with out.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["Nom", "Prénoms", "E-mail", "Lien d'invitation"])
            for s, token in issued:
                w.writerow([s.last_name, s.first_names, s.email, f"http://localhost:3000/vote#{token}"])

    print(f"Base de test prête : {DB_FILE.name} — {len(report.valid)} étudiants fictifs, {sum(map(len, CANDIDATS.values()))} candidats.")
    print(f"Scrutin {'OUVERT' if ouvert else 'à venir'} : du {opens:%d/%m/%Y %H:%M} au {closes:%d/%m/%Y %H:%M} (UTC).")
    print(f"Liens de vote fictifs : {out.relative_to(ROOT)}")
    print("\nCompte administrateur de TEST (base locale uniquement) :")
    print("  E-mail       : admin@ceei.test")
    print(f"  Mot de passe : {password}")
    print("  Code à 6 chiffres : affiché dans la console du serveur local à chaque connexion (pas d'e-mail ici).")
    # Copie dans rapports/ (exclu de Git) pour les tests automatisés ; compte fictif, base locale seulement.
    (ROOT / "rapports" / "compte-test-local.txt").write_text(f"admin@ceei.test\n{password}\n", encoding="utf-8")


def serveur() -> None:
    import uvicorn

    if not DB_FILE.exists():
        sys.exit("Lancez d'abord : python scripts/local.py preparer")
    os.chdir(ROOT)
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python scripts/local.py")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("preparer", help="crée la base de test locale avec des données fictives")
    p.add_argument("--ouvert", action="store_true", help="scrutin ouvert dès maintenant")
    sub.add_parser("serveur", help="lance l'API sur la base de test locale")
    args = parser.parse_args()
    preparer(args.ouvert) if args.cmd == "preparer" else serveur()
