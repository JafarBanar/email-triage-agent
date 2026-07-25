"""Pydantic models shared across the triage pipeline."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class TriageCategory(str, Enum):
    """The bucket an incoming email is sorted into."""

    URGENT = "urgent"
    NEEDS_REPLY = "needs_reply"
    FYI = "fyi"
    NEWSLETTER = "newsletter"
    SPAM = "spam"


class EmailMessage(BaseModel):
    """A single email, normalised across inbox providers."""

    id: str = Field(description="Provider-specific message identifier.")
    sender: str = Field(description='Sender, e.g. "Ada Lovelace <ada@example.com>".')
    subject: str
    date: datetime
    body: str = Field(description="Plain-text body of the message.")
    provider_metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Opaque provider data (thread ids, labels, headers, ...).",
    )


class TriageResult(BaseModel):
    """Claude's classification of a single email."""

    category: TriageCategory = Field(
        description="Which triage bucket the email belongs to."
    )
    priority: int = Field(
        ge=1,
        le=5,
        description="How soon the owner must act: 1 = immediately, 5 = never.",
    )
    reasoning: str = Field(
        description="One or two sentences explaining the classification."
    )
    suggested_action: str = Field(
        description="A single short imperative next step for the human."
    )


class DraftReply(BaseModel):
    """A reply drafted by the agent, awaiting human review. Never sent."""

    email_id: str = Field(description="Id of the email this draft responds to.")
    subject: str
    body: str
