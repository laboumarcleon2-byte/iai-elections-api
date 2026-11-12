"""Prépare (ou nettoie) une simulation de charge sur la base de .env (Neon).

    python scripts/simulation_preparer.py --electeurs 1200     # crée l'élection « Simulation de charge »
    python scripts/simulation_preparer.py --nettoyer           # supprime TOUT ce qu'a créé la simulation

- Élection de l'année 2099 (jamais confondue avec une vraie), ouverte tout de suite pour 3 heures.
- Étudiants FICTIFS aux adresses « simNNNN@simulation.invalid » : le domaine .invalid n'existe pas,
  et aucun e-mail n'est envoyé (les liens sont générés directement dans rapports/, exclu de Git).
- Refuse de s'exécuter si une vraie élection est en cours.
"""

import argparse
import random
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import delete, func, select  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.elections import current_round  # noqa: E402
from app.manage import generate_invitations, init_election  # noqa: E402
from app.models import (  # noqa: E402
    AuditLog,
    Ballot,
    BallotChoice,
    Candidate,
    Election,
    ElectionRound,
    Participation,
    RateLimitHit,
    RoundCandidate,
    RoundPosition,
    ScoreSnapshot,
    Student,
    VotingToken,
)
from app.referentiel import POSTES  # noqa: E402

YEAR = 2099
TITLE = "Simulation de charge"
DOMAIN = "simulation.invalid"
TOKENS = ROOT / "rapports" / "simulation-jetons.txt"
START = ROOT / "rapports" / "simulation-debut.txt"
GROUPES = [("TC", "Licence 1", 0.35), ("TC", "Licence 2", 0.30), ("GLSI", "Licence 3", 0.20), ("ASR", "Licence 3", 0.15)]
NOMS = ["AGBEKO", "MENSAH", "KPODAR", "DOGBE", "ATTISSO", "LAWSON", "KOUDJO", "TCHALLA", "AMOUZOU", "ADJOVI", "AKAKPO", "AYITE"]
PRENOMS = ["Kossi", "Komlan", "Kodjo", "Yao", "Koffi", "Edem", "Elom", "Afi", "Ama", "Akossiwa", "Abla", "Essi", "Dzifa", "Kafui"]


def preparer(n: int) -> None:
    with SessionLocal() as db:
        # Refus dès qu'il existe de vraies données (étudiants, liens, bulletins ou tour non terminé d'une vraie élection).
        real_students = db.scalar(select(func.count()).select_from(Student).where(Student.email.not_like(f"%@{DOMAIN}")))
        real_rounds = db.scalars(
            select(ElectionRound).join(Election, Election.id == ElectionRound.election_id).where(Election.year != YEAR)
        ).all()
        from app.elections import round_status

        active = [r for r in real_rounds if round_status(r) in ("a_venir", "ouvert", "suspendu", "cloture")]
        if real_students or active or db.scalar(select(func.count()).select_from(Ballot)):
            sys.exit("Refusé : la base contient de vraies données (étudiants, tour en cours ou bulletins). Simulation impossible.")
        if db.scalar(select(func.count()).select_from(Election).where(Election.year == YEAR)):
            sys.exit("Une simulation existe déjà : lancez d'abord --nettoyer.")
        START.parent.mkdir(exist_ok=True)
        START.write_text(datetime.now(UTC).isoformat(), encoding="utf-8")

        now = datetime.now(UTC).replace(microsecond=0)
        election = init_election(db, YEAR, now - timedelta(minutes=1), now + timedelta(hours=3), TITLE)
        random.seed(2099)
        students = []
        for i in range(1, n + 1):
            filiere, niveau, _ = random.choices(GROUPES, weights=[g[2] for g in GROUPES])[0]
            students.append(Student(
                last_name=random.choice(NOMS), first_names=f"{random.choice(PRENOMS)} (simulation)",
                phone=f"+2289{i:07d}", email=f"sim{i:04d}@{DOMAIN}", filiere=filiere, niveau=niveau,
            ))
        db.add_all(students)
        db.flush()
        for k, p in enumerate(POSTES):
            for st in students[2 * k: 2 * k + 2]:  # 2 candidats par poste, pris dans la liste
                db.add(Candidate(election_id=election.id, position_id=p["id"], student_id=st.id, first_name=st.first_names,
                                 last_name=st.last_name, filiere=st.filiere, niveau=st.niveau, slogan="Candidat de simulation"))
        election.list_validated_at, election.list_validated_by, election.list_validated_count = now, "Simulation", n
        db.commit()
        issued = generate_invitations(db, current_round(db, election))
        TOKENS.write_text("\n".join(t for _, t in issued), encoding="utf-8")
        print(f"Simulation prête : {n} électeurs fictifs, {2 * len(POSTES)} candidats, {len(issued)} liens dans {TOKENS.relative_to(ROOT)}.")


def nettoyer() -> None:
    with SessionLocal() as db:
        election = db.scalar(select(Election).where(Election.year == YEAR))
        start = datetime.fromisoformat(START.read_text(encoding="utf-8")) if START.exists() else None
        if election is not None:
            rounds = select(ElectionRound.id).where(ElectionRound.election_id == election.id)
            ballots = select(Ballot.id).where(Ballot.round_id.in_(rounds))
            db.execute(delete(BallotChoice).where(BallotChoice.ballot_id.in_(ballots)))
            for model in (Ballot, Participation, VotingToken, ScoreSnapshot, RoundCandidate, RoundPosition):
                db.execute(delete(model).where(model.round_id.in_(rounds)))
            db.execute(delete(Candidate).where(Candidate.election_id == election.id))
            db.execute(delete(ElectionRound).where(ElectionRound.election_id == election.id))
            db.delete(election)
        n = db.execute(delete(Student).where(Student.email.like(f"%@{DOMAIN}"))).rowcount
        db.execute(delete(RateLimitHit))
        if start is not None:  # journal produit pendant la simulation
            db.execute(delete(AuditLog).where(AuditLog.at >= start))
        db.add(AuditLog(actor="Administrateur technique", action="Simulation de charge supprimée",
                        detail=f"Élection de simulation, {n} électeur(s) fictif(s), bulletins et journal de la simulation supprimés."))
        db.commit()
    for f in (TOKENS, START):
        f.unlink(missing_ok=True)
    print(f"Simulation supprimée ({n} électeurs fictifs).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python scripts/simulation_preparer.py")
    parser.add_argument("--electeurs", type=int, default=1200)
    parser.add_argument("--nettoyer", action="store_true")
    args = parser.parse_args()
    nettoyer() if args.nettoyer else preparer(args.electeurs)
