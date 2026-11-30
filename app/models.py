"""Modèle de données (cahier des charges §15).

SECRET DU VOTE (§9) : trois registres strictement séparés :
  1. Électeurs  : `students` (identité) et `voting_tokens` (invitations, jeton stocké haché).
  2. Participation : `participations` : indique seulement QUE l'étudiant a voté à un tour,
     sans heure ni lien vers son bulletin.
  3. Urne : `ballots` et `ballot_choices` : AUCUNE colonne ne renvoie à un étudiant, à un jeton,
     à une participation ni à une heure. Les identifiants sont des UUID aléatoires (pas de compteur
     qui révélerait l'ordre de dépôt).
Le test tests/test_secret_du_vote.py vérifie automatiquement cette séparation.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

COMBO_FILIERE_NIVEAU = (
    "(filiere = 'TC' AND niveau IN ('Licence 1', 'Licence 2'))"
    " OR (filiere IN ('GLSI', 'ASR') AND niveau = 'Licence 3')"
)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------------------------------------------------------------- Registre des électeurs


class Student(TimestampMixin, Base):
    """Étudiant importé depuis les fichiers Excel (§4). Les membres de la CEEI ne votent pas (§4.5)."""

    __tablename__ = "students"
    __table_args__ = (CheckConstraint(COMBO_FILIERE_NIVEAU, name="ck_students_filiere_niveau"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    last_name: Mapped[str] = mapped_column(String(80))
    first_names: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(20))
    email: Mapped[str] = mapped_column(String(254), unique=True)
    filiere: Mapped[str] = mapped_column(String(8))
    niveau: Mapped[str] = mapped_column(String(16))
    is_ceei_member: Mapped[bool] = mapped_column(Boolean, default=False)


class AdminUser(TimestampMixin, Base):
    """Administrateur de la plateforme CEEI (un seul compte en pratique, §10.3)."""

    __tablename__ = "admin_users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))  # Argon2
    totp_secret: Mapped[str] = mapped_column(String(64))  # double authentification
    first_name: Mapped[str] = mapped_column(String(80))
    last_name: Mapped[str] = mapped_column(String(80))
    role: Mapped[str] = mapped_column(String(120), default="Administrateur(trice) de la plateforme CEEI")
    permissions: Mapped[list[str]] = mapped_column(JSON, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


# ---------------------------------------------------------------- Élection, tours, postes, candidats


class Election(TimestampMixin, Base):
    __tablename__ = "elections"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    year: Mapped[int] = mapped_column(Integer)
    # Liste électorale arrêtée et validée par la CEEI avant l'envoi des invitations (§4.5).
    list_validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    list_validated_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    list_validated_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Données personnelles (étudiants, participation, jetons) supprimées après le délai de recours (§16.1).
    personal_data_purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Position(Base):
    """Poste à pourvoir (§5.2). Identifiant lisible : « president », « vice-caca »…"""

    __tablename__ = "positions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    title: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    sort_order: Mapped[int] = mapped_column(Integer)


class ElectionRound(TimestampMixin, Base):
    """Tour de scrutin (§8) : chaque tour a sa période, ses jetons, sa participation et son urne."""

    __tablename__ = "election_rounds"
    __table_args__ = (
        UniqueConstraint("election_id", "number", name="uq_round_number"),
        CheckConstraint("number IN (1, 2)", name="ck_round_number"),
        CheckConstraint("closes_at > opens_at", name="ck_round_dates"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    election_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("elections.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer)
    opens_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closes_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Suspension / clôture anticipée décidées par la CEEI (§7.5) ; sinon : selon les dates.
    phase_override: Mapped[str | None] = mapped_column(String(16), nullable=True)
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_status: Mapped[str | None] = mapped_column(String(16), nullable=True)  # provisoire | definitif
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Passage au statut « définitif » (fin du délai de recours) : point de départ des 3 mois de conservation.
    definitive_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Nombre d'inscrits figé à la publication : les résultats restent justes après suppression des étudiants.
    registered_count: Mapped[int | None] = mapped_column(Integer, nullable=True)


class RoundPosition(Base):
    """Postes soumis au vote pendant un tour (tous au 1er tour, les postes à égalité au 2nd)."""

    __tablename__ = "round_positions"

    round_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("election_rounds.id", ondelete="CASCADE"), primary_key=True)
    position_id: Mapped[str] = mapped_column(ForeignKey("positions.id"), primary_key=True)


class Candidate(TimestampMixin, Base):
    """Candidature (§5.3, §5.4). Rattachée à la fiche étudiant quand elle existe."""

    __tablename__ = "candidates"
    __table_args__ = (
        CheckConstraint(COMBO_FILIERE_NIVEAU, name="ck_candidates_filiere_niveau"),
        # Un étudiant ne se présente qu'à un seul poste par élection (§5.4).
        Index("uq_candidate_student", "election_id", "student_id", unique=True,
              postgresql_where=text("student_id IS NOT NULL"), sqlite_where=text("student_id IS NOT NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    election_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("elections.id", ondelete="CASCADE"))
    position_id: Mapped[str] = mapped_column(ForeignKey("positions.id"))
    student_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("students.id"), nullable=True)
    first_name: Mapped[str] = mapped_column(String(80))
    last_name: Mapped[str] = mapped_column(String(80))
    filiere: Mapped[str] = mapped_column(String(8))
    niveau: Mapped[str] = mapped_column(String(16))
    slogan: Mapped[str] = mapped_column(String(120), default="")
    programme: Mapped[list[str]] = mapped_column(JSON, default=list)
    photo_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    withdrawn: Mapped[bool] = mapped_column(Boolean, default=False)


class RoundCandidate(Base):
    """Candidatures qualifiées pour un tour donné (utilisé au second tour)."""

    __tablename__ = "round_candidates"

    round_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("election_rounds.id", ondelete="CASCADE"), primary_key=True)
    candidate_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("candidates.id"), primary_key=True)


# ---------------------------------------------------------------- Invitations et participation


class VotingToken(TimestampMixin, Base):
    """Invitation d'un étudiant pour un tour (§6). Le jeton n'est JAMAIS stocké en clair : SHA-256 seulement.

    Une réémission révoque le jeton précédent (revoked_at) et en crée un nouveau.
    """

    __tablename__ = "voting_tokens"
    __table_args__ = (
        # Un seul jeton actif par étudiant et par tour.
        Index(
            "uq_token_active",
            "round_id",
            "student_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
            sqlite_where=text("revoked_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    round_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("election_rounds.id", ondelete="CASCADE"))
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    email_status: Mapped[str] = mapped_column(String(16), default="non_envoyee")  # envoyee | rejetee | erreur
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reissue_count: Mapped[int] = mapped_column(Integer, default=0)


class Participation(Base):
    """Registre de participation : l'étudiant a voté à ce tour. Pas d'heure, pas de lien vers le bulletin."""

    __tablename__ = "participations"

    round_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("election_rounds.id", ondelete="CASCADE"), primary_key=True)
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), primary_key=True)


# ---------------------------------------------------------------- Urne (anonyme)


class Ballot(Base):
    """Bulletin anonyme. Seule référence : le tour. Ni étudiant, ni jeton, ni heure (§9)."""

    __tablename__ = "ballots"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    round_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("election_rounds.id", ondelete="CASCADE"), index=True)


class BallotChoice(Base):
    """Choix d'un bulletin pour un poste. candidate_id vide = vote blanc (§7.2)."""

    __tablename__ = "ballot_choices"

    ballot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ballots.id", ondelete="CASCADE"), primary_key=True)
    position_id: Mapped[str] = mapped_column(ForeignKey("positions.id"), primary_key=True)
    candidate_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("candidates.id"), nullable=True)


# ---------------------------------------------------------------- Journal d'audit


class AuditLog(Base):
    """Journal des actions sensibles (§10.3). Ne contient jamais de jeton ni de choix de vote."""

    __tablename__ = "audit_log"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    actor: Mapped[str] = mapped_column(String(200))
    action: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str] = mapped_column(Text, default="")


# ---------------------------------------------------------------- Scores en temps réel


class ScoreSnapshot(Base):
    """Photo des scores agrégés, prise une seule fois par intervalle de 15 minutes (§10.2).

    Stockée en base pour que tous les serveurs affichent exactement les mêmes chiffres pendant
    l'intervalle : on ne peut pas suivre l'arrivée des bulletins un par un.
    """

    __tablename__ = "score_snapshots"

    round_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("election_rounds.id", ondelete="CASCADE"), primary_key=True)
    bucket_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    ballots_counted: Mapped[int] = mapped_column(Integer)
    data: Mapped[list] = mapped_column(JSON)


class RateLimitHit(Base):
    """Tentative comptée par la limitation anti-abus (§6.4, §16).

    En base et non en mémoire : sur Vercel, plusieurs instances de l'API tournent en parallèle et
    doivent partager les mêmes compteurs. La clé (adresse IP, cookie de connexion…) n'est stockée
    qu'à l'état d'empreinte. Les tentatives de plus d'un jour sont effacées au fil de l'eau.
    Aucun lien avec les bulletins : seuls les échecs de jeton sont comptés côté vote.
    """

    __tablename__ = "rate_limit_hits"
    __table_args__ = (Index("ix_rate_limit_lookup", "bucket", "key_hash", "at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    bucket: Mapped[str] = mapped_column(String(16))
    key_hash: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
