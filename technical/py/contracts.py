"""Local contracts. An editorial rating is never an authorization."""

import json
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)

ID = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}$")]
Text = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=8000,
        pattern=r"^[^\x00-\x08\x0b\x0c\x0e-\x1f]+$",
    ),
]
Email = Annotated[
    str,
    StringConstraints(
        to_lower=True, pattern=r"^[^\s@,;<>]+@[^\s@,;<>]+\.[a-zA-Z]{2,63}$"
    ),
]
Rating = Annotated[int, Field(strict=True, ge=0, le=5)]
WEIGHTS = {
    "facts": 15,
    "personalization": 15,
    "relevance": 15,
    "naturalness": 10,
    "empathy": 10,
    "clarity": 10,
    "subject": 5,
    "narrative": 5,
    "voice": 5,
    "cta": 5,
    "continuity": 5,
}


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Sender(Contract):
    name: Text
    account: Email
    brand: Text
    voice: Text
    offer: Text
    signature: Text


class Campaign(Contract):
    id: ID
    goal: Text
    sender: Sender
    segment: Text
    language: Text = "en-US"
    cadence: Literal["standard", "creative"] = "standard"
    max_age_days: int = Field(default=90, ge=1, le=365)
    daily_limit: int = Field(default=10, ge=1)
    domain_limit: int = Field(default=2, ge=1)
    experiment: ID | None = None
    variable: (
        Literal["subject", "hook", "angle", "cta", "timing", "length", "link"] | None
    ) = None

    @model_validator(mode="after")
    def paired(self):
        if bool(self.experiment) != bool(self.variable):
            raise ValueError("Specify one variable per experiment")
        return self


class Recipient(Contract):
    id: ID
    name: Text
    address: Email
    company: Text
    zone: Text
    suppressed: StrictBool
    eligibility_checked: StrictBool


class Evidence(Contract):
    fact: Text
    source: Text
    checked_on: date
    verified: StrictBool
    ratings: Annotated[list[Rating], Field(min_length=5, max_length=5)]


class Strategy(Contract):
    angle: Text
    rationale: Text
    alternative: Text
    hypothesis: Text
    observation: int = Field(ge=0)
    subject_rationale: Text


class Conversation(Contract):
    thread: ID
    event_id: ID
    event: ID
    occurred: AwareDatetime
    summary: Text
    commitment: Text | None = None
    resume: date | None = None
    holidays: list[date] = []
    weekend: list[Annotated[int, Field(ge=0, le=6)]] = [5, 6]


class Asset(Contract):
    reference: Text
    version: Text
    access_checked: StrictBool


class Message(Contract):
    subject: Text
    alternate_subject: Text | None = None
    body: Text
    cta: Text
    assets: list[Asset] = []
    ratings: dict[str, Rating]
    blockers: list[Text]

    @model_validator(mode="after")
    def check(self):
        if set(self.ratings) != set(WEIGHTS):
            raise ValueError("Incomplete editorial rubric")
        if any(c in self.subject + (self.alternate_subject or "") for c in "\r\n"):
            raise ValueError("Invalid subject")
        return self


class Sequence(Contract):
    trigger: Text
    timing: Text
    cancel_if: Text
    draft: Text


class Packet(Contract):
    campaign: Campaign
    recipient: Recipient
    conversation: Conversation
    evidence: list[Evidence] = Field(min_length=1)
    strategy: Strategy
    message: Message
    sequence: list[Sequence]
    icp_batch: ID | None = None

    @model_validator(mode="after")
    def check(self):
        if self.strategy.observation >= len(self.evidence):
            raise ValueError("Unknown observation")
        return self


class Approval(Contract):
    version: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    action: Literal[
        "copy", "draft", "schedule", "send", "share", "book", "sheet", "form"
    ]
    authorization: Text
    scope: Text
    scheduled_for: AwareDatetime | None = None

    @model_validator(mode="after")
    def check(self):
        if (self.action == "schedule") != (self.scheduled_for is not None):
            raise ValueError("Schedule needs an exact timestamp")
        return self


class Preflight(Contract):
    version: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    action: Literal["draft", "schedule", "send", "share", "book", "sheet", "form"]
    checked_at: AwareDatetime
    latest_event: ID
    account: Email
    recipient: Email
    scope: Text
    thread_current: StrictBool
    no_duplicate: StrictBool
    exclusions_clear: StrictBool
    policy_checked: StrictBool
    assets_checked: StrictBool
    sender_ready: StrictBool


class Performance(Contract):
    version: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    window_end: date
    outcomes: set[
        Literal[
            "sent",
            "delivered",
            "human_reply",
            "positive",
            "qualified",
            "meeting",
            "proposal",
            "conversion",
            "unique_click",
            "bounce",
            "opt_out",
            "complaint",
            "revision",
        ]
    ]
    correction: Text | None = None
    measured: set[str] = Field(default_factory=set)

    @model_validator(mode="after")
    def check(self):
        o = self.outcomes
        if (
            ("bounce" in o and "delivered" in o)
            or ("sent" not in o and o - {"revision"})
            or (o & {"positive", "qualified"} and "human_reply" not in o)
            or (o - {"sent", "bounce", "revision"} and "delivered" not in o)
        ):
            raise ValueError("Inconsistent outcome cohort")
        return self


if __name__ == "__main__":
    folder = Path(__file__).resolve().parents[1] / "schemas"
    for m in (
        Campaign,
        Recipient,
        Sender,
        Evidence,
        Conversation,
        Strategy,
        Message,
        Sequence,
        Approval,
        Preflight,
        Performance,
        Packet,
    ):
        (folder / (m.__name__.lower() + ".schema.json")).write_text(
            json.dumps(m.model_json_schema(), indent=2), encoding="utf8"
        )
