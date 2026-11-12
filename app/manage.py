"""Commandes d'administration technique (rôle du développeur, cahier des charges §3.1).

    python -m app.manage init-election --annee 2027 --ouverture 2027-03-10T08:00 --cloture 2027-03-12T18:00
    python -m app.manage creer-admin --email admin@... --prenom Mawuena --nom ADZOGBLE
    python -m app.manage invitations --sortie rapports/liens.csv --base-url https://iai-togo-elections.vercel.app

Les heures sont celles du Togo (UTC+0).
"""

import argparse
import csv
import getpass
import secrets
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionLocal
from app.elections import _aware, current_election, current_round
from app.mailer import MailNotConfigured, build_invitation, deliver_invitations, send_all
from app.models import AdminUser, AuditLog, Election, ElectionRound, Position, RoundPosition, Student, VotingToken
from app.referentiel import POSTES
from app.security import hash_password, hash_voting_token, new_totp_secret, new_voting_token, totp_uri

ALL_PERMISSIONS = ["scores", "invitations", "journal", "resultats", "election", "candidatures"]


def parse_local(value: str) -> datetime:
    """« 2027-03-10T08:00 » en heure du Togo (UTC+0)."""
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def init_election(db: Session, year: int, opens_at: datetime, closes_at: datetime, title: str | None = None) -> Election:
    """Crée (ou met à jour) les postes, l'élection de l'année et son 1er tour."""
    for order, p in enumerate(POSTES, start=1):
        pos = db.get(Position, p["id"])
        if pos is None:
            db.add(Position(id=p["id"], title=p["title"], description=p["description"], sort_order=order))
        else:
            pos.title, pos.description, pos.sort_order = p["title"], p["description"], order
    election = db.scalar(select(Election).where(Election.year == year))
    if election is None:
        election = Election(
            title=title or f"Élections du Comité des étudiants {year}",
            description="Élisez les représentants qui porteront la voix des étudiants de l'IAI-Togo pendant l'année académique.",
            year=year,
        )
        db.add(election)
        db.flush()
    r1 = db.scalar(select(ElectionRound).where(ElectionRound.election_id == election.id, ElectionRound.number == 1))
    if r1 is None:
        r1 = ElectionRound(election_id=election.id, number=1, opens_at=opens_at, closes_at=closes_at)
        db.add(r1)
        db.flush()
        db.add_all(RoundPosition(round_id=r1.id, position_id=p["id"]) for p in POSTES)
    else:
        r1.opens_at, r1.closes_at = opens_at, closes_at
    db.add(AuditLog(actor="Administrateur technique", action="Configuration de l'élection", detail=f"{election.title} — tour 1 du {opens_at:%d/%m/%Y %H:%M} au {closes_at:%d/%m/%Y %H:%M}."))
    db.commit()
    return election


def create_admin(db: Session, email: str, password: str, first_name: str, last_name: str) -> tuple[AdminUser, str]:
    if len(password) < 12:
        raise ValueError("Le mot de passe doit contenir au moins 12 caractères.")
    if db.scalar(select(AdminUser).where(AdminUser.email == email.lower())):
        raise ValueError("Un compte existe déjà avec cette adresse.")
    secret = new_totp_secret()
    admin = AdminUser(
        email=email.lower(),
        password_hash=hash_password(password),
        totp_secret=secret,
        first_name=first_name,
        last_name=last_name.upper(),
        permissions=ALL_PERMISSIONS,
    )
    db.add(admin)
    db.add(AuditLog(actor="Administrateur technique", action="Création du compte administrateur CEEI", detail=email.lower()))
    db.commit()
    return admin, secret


def change_password(db: Session, email: str, password: str) -> AdminUser:
    """Remplace le mot de passe d'un compte administrateur (la double authentification est conservée)."""
    if len(password) < 12:
        raise ValueError("Le mot de passe doit contenir au moins 12 caractères.")
    admin = db.scalar(select(AdminUser).where(AdminUser.email == email.lower()))
    if admin is None:
        raise ValueError("Aucun compte administrateur avec cette adresse.")
    admin.password_hash = hash_password(password)
    db.add(AuditLog(actor="Administrateur technique", action="Changement du mot de passe administrateur", detail=email.lower()))
    db.commit()
    return admin


def generate_invitations(db: Session, round_: ElectionRound) -> list[tuple[Student, str]]:
    """Crée un jeton pour chaque électeur éligible qui n'en a pas encore pour ce tour.

    Renvoie les jetons EN CLAIR (à envoyer par e-mail) : ils ne sont stockés qu'à l'état d'empreinte.
    """
    has_token = select(VotingToken.student_id).where(VotingToken.round_id == round_.id, VotingToken.revoked_at.is_(None))
    students = db.scalars(select(Student).where(Student.is_ceei_member.is_(False), Student.id.not_in(has_token)).order_by(Student.last_name)).all()
    issued = []
    for s in students:
        token = new_voting_token()
        db.add(VotingToken(round_id=round_.id, student_id=s.id, token_hash=hash_voting_token(token)))
        issued.append((s, token))
    db.add(AuditLog(actor="Administrateur technique", action="Génération des invitations", detail=f"Tour {round_.number} : {len(issued)} jeton(s) créé(s)."))
    db.commit()
    return issued


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.manage")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init-election", help="crée les postes, l'élection et son 1er tour")
    p.add_argument("--annee", type=int, required=True)
    p.add_argument("--ouverture", required=True, help="AAAA-MM-JJTHH:MM, heure du Togo")
    p.add_argument("--cloture", required=True)
    p.add_argument("--titre")

    p = sub.add_parser("creer-admin", help="crée le compte administrateur CEEI (mot de passe demandé au clavier)")
    p.add_argument("--email", required=True)
    p.add_argument("--prenom", required=True)
    p.add_argument("--nom", required=True)
    p.add_argument(
        "--generer-mot-de-passe",
        action="store_true",
        help="génère un mot de passe solide et l'affiche une seule fois (au lieu de le demander au clavier)",
    )

    p = sub.add_parser("changer-mot-de-passe", help="change le mot de passe d'un compte administrateur (saisi au clavier, non affiché)")
    p.add_argument("--email", required=True)

    p = sub.add_parser("invitations", help="génère les jetons du tour en cours et les envoie par e-mail (ou les écrit dans un CSV local)")
    p.add_argument("--envoyer", action="store_true", help="envoie les invitations par e-mail (sinon : liens écrits dans un CSV local)")
    p.add_argument("--sortie", type=Path, default=Path("rapports/liens-invitation.csv"))
    p.add_argument("--base-url", default=None, help="adresse du site (par défaut : FRONTEND_URL)")

    p = sub.add_parser("test-email", help="envoie une invitation d'exemple (lien non valide) pour vérifier l'envoi et la mise en page")
    p.add_argument("--a", dest="destinataire", required=True)

    args = parser.parse_args(argv)
    with SessionLocal() as db:
        if args.cmd == "init-election":
            e = init_election(db, args.annee, parse_local(args.ouverture), parse_local(args.cloture), args.titre)
            print(f"Élection prête : {e.title} (tour 1). {len(POSTES)} postes.")
        elif args.cmd == "creer-admin":
            if args.generer_mot_de_passe:
                pw = secrets.token_urlsafe(15)  # 20 caractères aléatoires
            else:
                pw = getpass.getpass("Mot de passe (12 caractères minimum, non affiché) : ")
                if pw != getpass.getpass("Confirmez le mot de passe : "):
                    print("Les deux saisies diffèrent.", file=sys.stderr)
                    return 1
            try:
                admin, secret = create_admin(db, args.email, pw, args.prenom, args.nom)
            except ValueError as exc:
                print(exc, file=sys.stderr)
                return 1
            if args.generer_mot_de_passe:
                print(f"\nMot de passe généré (notez-le dans un gestionnaire de mots de passe) : {pw}")
            print("\nCompte créé. Ajoutez-le MAINTENANT dans votre application d'authentification")
            print("(Google Authenticator, Aegis, Microsoft Authenticator…) :")
            print(f"  Lien à ouvrir ou à transformer en QR code : {totp_uri(secret, admin.email)}")
            print(f"  Ou clé à saisir à la main : {secret}")
            print("Le mot de passe et cette clé ne seront plus jamais affichés. Fermez ensuite ce terminal.")
        elif args.cmd == "changer-mot-de-passe":
            if sys.stdin.isatty():
                pw = getpass.getpass("Nouveau mot de passe (12 caractères minimum, non affiché) : ")
                if pw != getpass.getpass("Confirmez le mot de passe : "):
                    print("Les deux saisies diffèrent.", file=sys.stderr)
                    return 1
            else:  # mot de passe transmis par un tube (jamais en argument : il resterait visible)
                pw = sys.stdin.readline().rstrip("\r\n")
            try:
                change_password(db, args.email, pw)
            except ValueError as exc:
                print(exc, file=sys.stderr)
                return 1
            print("Mot de passe changé. La double authentification est inchangée.")
        elif args.cmd == "invitations":
            election = current_election(db)
            r = current_round(db, election) if election else None
            if not r:
                print("Aucune élection : lancez d'abord init-election.", file=sys.stderr)
                return 1
            if args.envoyer and not get_settings().mail_enabled:
                print("Envoi impossible : SMTP_HOST, SMTP_USER et SMTP_PASSWORD manquent dans .env.", file=sys.stderr)
                return 1
            if args.envoyer:
                try:
                    send_all([], pause_seconds=0)  # se connecte et s'authentifie AVANT de créer les jetons
                except MailNotConfigured as exc:
                    print(f"{exc}\nAucun jeton n'a été créé.", file=sys.stderr)
                    return 1
            issued = generate_invitations(db, r)
            if args.envoyer:
                counts = deliver_invitations(db, r, issued, election.title)
                db.add(AuditLog(actor="Administrateur technique", action="Envoi des invitations", detail=f"Tour {r.number} : {counts['envoyee']} envoyée(s), {counts['rejetee']} rejetée(s), {counts['erreur']} en erreur."))
                db.commit()
                print(f"Tour {r.number} : {counts['envoyee']} invitation(s) envoyée(s), {counts['rejetee']} rejetée(s), {counts['erreur']} en erreur.")
                return 0
            base_url = (args.base_url or get_settings().frontend_url).rstrip("/")
            args.sortie.parent.mkdir(parents=True, exist_ok=True)
            with args.sortie.open("w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow(["Nom", "Prénoms", "E-mail", "Lien d'invitation"])
                for s, token in issued:
                    w.writerow([s.last_name, s.first_names, s.email, f"{base_url}/vote#{token}"])
            print(f"{len(issued)} invitation(s) générée(s) pour le tour {r.number}. Liens : {args.sortie} (fichier sensible, ne pas partager).")
        elif args.cmd == "test-email":
            election = current_election(db)
            r = current_round(db, election) if election else None
            title = election.title if election else "Élections du Comité des étudiants"
            closes = _aware(r.closes_at) if r else datetime.now(UTC)
            msg = build_invitation(args.destinataire, "Test", "exemple-de-lien-non-valide", title, r.number if r else 1, closes)
            msg.replace_header("Subject", "[TEST] " + msg["Subject"])
            try:
                (_, error), = send_all([msg], pause_seconds=0)
            except MailNotConfigured as exc:
                print(exc, file=sys.stderr)
                return 1
            print("E-mail de test envoyé." if error is None else f"Échec : {error}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
