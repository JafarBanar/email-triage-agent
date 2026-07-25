"""Email classification: one structured Claude call per message."""

from __future__ import annotations

from typing import Callable, Sequence

import anthropic

from . import MODEL
from .models import EmailMessage, TriageResult

SYSTEM_PROMPT = """\
You are an email triage assistant working on behalf of a busy professional.
For each email you receive, classify it into exactly one category and assess
how quickly the owner needs to act.

Categories:
- urgent: time-critical and high-stakes. Production incidents, escalating
  clients, hard deadlines within ~48 hours — anything where delay causes
  real damage.
- needs_reply: a real person is waiting on an answer, but nothing is on
  fire. Meeting requests, questions, negotiations, warm introductions.
- fyi: informational. Worth skimming, but nobody expects a response. CC'd
  threads, status updates, and automated reports or monitoring alerts that
  call for awareness rather than a reply.
- newsletter: bulk mailings, digests, marketing, and product announcements.
- spam: unsolicited junk, scams, and phishing. Treat urgent-sounding
  requests to "verify your account", look-alike or mismatched sender
  domains, and unexpected payment demands as strong phishing signals.

Priority is a 1-5 scale of how soon the owner must act:
1 = act immediately, 2 = today, 3 = this week, 4 = when convenient,
5 = never. Keep category and priority consistent: spam is always 5, and
urgent is 1 or 2.

Base your judgement only on the email's content and metadata; do not assume
facts that are not present. Keep reasoning to one or two sentences. Make
suggested_action a single short imperative sentence, e.g. "Reply with two
time slots for Thursday." For spam, suggest deleting or reporting — never
engaging with the sender.
"""


def format_email(message: EmailMessage) -> str:
    """Render an email as plain text for the model."""
    return (
        f"From: {message.sender}\n"
        f"Subject: {message.subject}\n"
        f"Date: {message.date.isoformat()}\n"
        f"\n"
        f"{message.body}"
    )


def triage_email(client: anthropic.Anthropic, message: EmailMessage) -> TriageResult:
    """Classify a single email into a validated :class:`TriageResult`."""
    response = client.messages.parse(
        model=MODEL,
        max_tokens=2048,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": format_email(message)}],
        output_format=TriageResult,
    )
    result = response.parsed_output
    if result is None:
        raise RuntimeError(
            f"the model returned no structured output for email {message.id!r}"
        )
    return result


def triage_messages(
    client: anthropic.Anthropic,
    messages: Sequence[EmailMessage],
    on_result: Callable[[EmailMessage, TriageResult], None] | None = None,
) -> list[tuple[EmailMessage, TriageResult]]:
    """Classify each message in order.

    ``on_result`` is invoked after each classification, which lets callers
    (like the CLI) show progress while the batch runs.
    """
    triaged: list[tuple[EmailMessage, TriageResult]] = []
    for message in messages:
        result = triage_email(client, message)
        triaged.append((message, result))
        if on_result is not None:
            on_result(message, result)
    return triaged
