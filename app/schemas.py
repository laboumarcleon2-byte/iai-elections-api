"""Formats d'échange avec le frontend.

Noms en camelCase pour coller exactement aux types TypeScript du frontend
(frontend/src/lib/types.ts et types-ceei.ts).
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

RoundStatus = Literal["a_venir", "ouvert", "suspendu", "cloture", "resultats_publies", "annule"]


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


class RoundOut(CamelModel):
    number: int
    opens_at: datetime
    closes_at: datetime
    status: RoundStatus


class ElectionOut(CamelModel):
    id: str
    title: str
    description: str
    year: int
    round: RoundOut


class PositionOut(CamelModel):
    id: str
    title: str
    description: str
    order: int
    # Règle propre à ce tour, ex. « le second à ce poste sera désigné vice-trésorier(ère) » (poste vice vacant).
    note: str | None = None


class CandidateOut(CamelModel):
    id: str
    position_id: str
    first_name: str
    last_name: str
    filiere: str
    niveau: str
    slogan: str
    programme: list[str]
    photo_url: str | None = None


class PublicElection(CamelModel):
    election: ElectionOut
    positions: list[PositionOut]
    candidates: list[CandidateOut]


class VoterOut(CamelModel):
    first_name: str


class VoteSession(PublicElection):
    voter: VoterOut


class CandidateVotes(CamelModel):
    candidate_id: str
    votes: int


class PositionResult(CamelModel):
    position_id: str
    candidates: list[CandidateVotes]
    blank_votes: int


class Results(CamelModel):
    published: bool
    round: int | None = None
    published_rounds: list[int] | None = None
    status: Literal["provisoire", "definitif"] | None = None
    registered: int | None = None
    voters: int | None = None
    valid_ballots: int | None = None
    positions: list[PositionResult] | None = None
    positions_meta: list[PositionOut] | None = None
    candidates: list[CandidateOut] | None = None


# ---------------------------------------------------------------- Requêtes


class TokenIn(CamelModel):
    token: str = Field(max_length=200)


class BallotChoiceIn(CamelModel):
    position_id: str = Field(max_length=40)
    candidate_id: str | None = Field(default=None, max_length=40)  # None = vote blanc


class BallotIn(CamelModel):
    token: str = Field(max_length=200)
    choices: list[BallotChoiceIn] = Field(max_length=20)


class LoginIn(CamelModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class TotpIn(CamelModel):
    code: str = Field(max_length=12)


class AccountOut(CamelModel):
    id: str
    email: str
    first_name: str
    last_name: str
    role: str
    permissions: list[str]
