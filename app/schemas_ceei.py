"""Formats de l'espace CEEI : identiques à frontend/src/lib/types-ceei.ts."""

from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas import CamelModel, CandidateOut, PositionOut, PositionResult, RoundStatus


class GroupTurnoutOut(CamelModel):
    """Participation d'une filière à un niveau (jamais les choix : seulement qui a voté, en nombre)."""

    filiere: str
    niveau: str
    eligible: int
    voted: int


class DashboardOut(CamelModel):
    eligible: int
    invitations_sent: int
    invitation_issues: int
    voted: int
    not_voted: int
    ceei_members_excluded: int
    by_group: list[GroupTurnoutOut] = []


class ScoresOut(CamelModel):
    taken_at: datetime
    next_at: datetime
    interval_minutes: int
    threshold: int
    ballots_counted: int
    below_threshold: bool
    positions: list[PositionResult]


class InvitationRowOut(CamelModel):
    student_id: str
    last_name: str
    first_names: str
    email: str
    filiere: str
    niveau: str
    email_status: Literal["envoyee", "rejetee", "erreur", "non_envoyee"]
    sent_at: datetime | None
    reissues: int
    has_voted: bool


class AuditEntryOut(CamelModel):
    id: str
    at: datetime
    actor: str
    action: str
    detail: str


class AdminCandidateOut(CandidateOut):
    withdrawn: bool
    student_id: str | None = None


class StudentPickOut(CamelModel):
    """Étudiant proposé lors de la saisie d'une candidature (liste électorale uniquement)."""

    id: str
    last_name: str
    first_names: str
    email: str
    filiere: str
    niveau: str
    # Poste auquel il est déjà candidat dans cette élection, sinon None.
    candidate_for: str | None = None


class RoundSummaryOut(CamelModel):
    number: int
    opens_at: datetime
    closes_at: datetime
    status: RoundStatus
    position_ids: list[str]
    candidates: list[CandidateOut]


class ElectionAdminOut(CamelModel):
    election_title: str
    election_description: str = ""
    election_year: int = 0
    # L'élection est terminée (résultats définitifs ou tours annulés) : une nouvelle peut être créée.
    can_create_new: bool = False
    # Titre, description et postes modifiables (avant l'ouverture du 1er tour).
    settings_editable: bool = False
    rounds: list[RoundSummaryOut]
    positions: list[PositionOut]
    candidates: list[AdminCandidateOut]
    editable: bool
    # Début de la suspension en cours du tour actuel (§7.5), sinon None.
    suspended_at: datetime | None = None


class PublishedOut(CamelModel):
    status: Literal["provisoire", "definitif"]
    at: datetime


class RoundDetailOut(CamelModel):
    number: int
    opens_at: datetime
    closes_at: datetime
    status: RoundStatus
    published: PublishedOut | None
    published_by: str | None


class SecondRoundNeedOut(CamelModel):
    position_ids: list[str]
    candidate_ids: list[str]


class RoundResultsOut(CamelModel):
    election_title: str
    current_round: int
    round: RoundDetailOut
    registered: int
    voters: int
    all_positions: list[PositionOut]
    positions: list[PositionOut]
    candidates: list[CandidateOut]
    results: list[PositionResult]
    second_round_need: SecondRoundNeedOut | None
    second_round_position_ids: list[str] | None
    incidents: list[AuditEntryOut]


# ---------------------------------------------------------------- Requêtes


class ReissueIn(CamelModel):
    student_id: str = Field(max_length=40)
    reason: str = Field(default="", max_length=200)
    identity_verified: bool


class CandidateIn(CamelModel):
    """Candidature : l'étudiant est choisi dans la liste électorale (§5.4) ; son nom, sa filière et son
    niveau viennent de sa fiche, jamais d'une saisie libre."""

    id: str | None = Field(default=None, max_length=40)
    student_id: str = Field(max_length=40)
    position_id: str = Field(max_length=40)
    slogan: str = Field(default="", max_length=120)
    programme: list[str] = Field(default_factory=list, max_length=20)
    # Absent : photo inchangée ; null : photo retirée ; texte : nouvelle photo (data URL).
    photo_url: str | None = Field(default="__inchangee__", max_length=300_000)


class ScheduleIn(CamelModel):
    """Dates d'ouverture et de clôture du tour en cours, fixées par l'administrateur CEEI avant l'ouverture."""

    opens_at: datetime
    closes_at: datetime


class InvitationsStatusOut(CamelModel):
    """État de la liste électorale et des envois pour le tour en cours."""

    round_number: int
    round_status: str
    list_validated_at: datetime | None = None
    list_validated_by: str | None = None
    list_validated_count: int | None = None
    eligible: int
    ceei_excluded: int
    to_send: int  # électeurs sans invitation pour ce tour
    to_send_by_niveau: dict[str, int] = {}  # même chose, par niveau (envoi d'un niveau par jour)
    sent: int
    rejected: int  # adresse refusée par le serveur de messagerie
    errors: int  # échec temporaire : peut être renvoyé
    mail_enabled: bool
    daily_quota_left: int = 0  # invitations encore envoyables sur 24 h (limite Gmail)


class SendBatchIn(CamelModel):
    # « nouvelles » : électeurs sans invitation ; « erreurs » : nouvel essai des envois en erreur.
    mode: Literal["nouvelles", "erreurs"] = "nouvelles"
    # Facultatif, pour les nouvelles invitations : un seul niveau (ex. Licence 1 le premier jour). Absent : tous.
    niveau: Literal["Licence 1", "Licence 2", "Licence 3"] | None = None


class SendBatchOut(CamelModel):
    sent: int
    rejected: int
    errors: int
    remaining: int


class DataRetentionOut(CamelModel):
    """Conservation des données personnelles de l'élection en cours (§16.1)."""

    students: int
    participations: int
    tokens: int
    allowed: bool
    reason: str | None = None
    definitive_at: datetime | None = None
    deadline: datetime | None = None
    purged_at: datetime | None = None


class ElectionCreateIn(CamelModel):
    """Nouvelle élection (§5.1) : intitulé, description, année, période du 1er tour, postes à pourvoir."""

    title: str = Field(min_length=5, max_length=200)
    description: str = Field(default="", max_length=2000)
    year: int = Field(ge=2020, le=2100)
    opens_at: datetime
    closes_at: datetime
    position_ids: list[str] = Field(min_length=1, max_length=20)


class ElectionSettingsIn(CamelModel):
    title: str = Field(min_length=5, max_length=200)
    description: str = Field(default="", max_length=2000)
    position_ids: list[str] | None = Field(default=None, min_length=1, max_length=20)


class IncidentIn(CamelModel):
    """Suspension, reprise ou prolongation du scrutin (§7.5), toujours motivée."""

    action: Literal["suspendre", "reprendre", "prolonger", "annuler"]
    reason: str = Field(min_length=5, max_length=500)
    # reprendre : prolonger la clôture d'une durée égale à l'interruption.
    compensate: bool = True
    # prolonger : nouvelle heure de clôture.
    closes_at: datetime | None = None


class WithdrawIn(CamelModel):
    id: str = Field(max_length=40)
    withdrawn: bool


class ApproveIn(CamelModel):
    action: Literal["publier_resultats", "resultats_definitifs", "declencher_second_tour"]
    opens_at: datetime | None = None
    closes_at: datetime | None = None
