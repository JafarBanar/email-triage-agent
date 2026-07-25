"""Reply drafting for messages that need a human response.

Drafts are stored through the inbox provider and are never sent. A human
reviews, edits, and sends (or deletes) every draft.
"""

from __future__ import annotations

from typing import Sequence

import anthropic

from . import MODEL
from .models import DraftReply, EmailMessage, TriageCategory, TriageResult
from .providers import Inbox
from .triage import format_email

REPLY_CATEGORIES = frozenset({TriageCategory.URGENT, TriageCategory.NEEDS_REPLY})
"""Categories that warrant a drafted reply."""

SYSTEM_PROMPT = """\
You draft email replies for a busy professional to review before sending.

Rules:
- Write in the same language the sender used, and mirror their register:
  formal stays formal, casual stays casual.
- Be concise. Most replies fit in three to six sentences.
- Never invent facts, prices, dates, availability, or commitments. Whenever
  the reply depends on something only the owner knows, insert a placeholder
  in square brackets, e.g. [YOUR AVAILABILITY THURSDAY], [CONFIRM BUDGET],
  [CORRECTED INVOICE ATTACHED].
- Acknowledge urgency where the sender expressed it, without overpromising.
- Output only the body of the reply: no subject line, no commentary, and no
  signature beyond a simple sign-off ending in [YOUR NAME].
"""


def draft_reply(client: anthropic.Anthropic, message: EmailMessage) -> DraftReply:
    """Draft a reply to one email. Returns the draft without storing it."""
    response = client.messages.create(
        model=MODEL,
        max_tokens=1024,
        system=SYSTEM_PROMPT,
        messages=[
            {
                "role": "user",
                "content": "Draft a reply to the following email:\n\n"
                + format_email(message),
            }
        ],
    )
    body = "".join(
        block.text for block in response.content if block.type == "text"
    ).strip()
    subject = (
        message.subject
        if message.subject.lower().startswith("re:")
        else f"Re: {message.subject}"
    )
    return DraftReply(email_id=message.id, subject=subject, body=body)


def draft_replies(
    client: anthropic.Anthropic,
    triaged: Sequence[tuple[EmailMessage, TriageResult]],
    inbox: Inbox,
) -> list[tuple[DraftReply, str]]:
    """Draft and store replies for every message in a reply-worthy category.

    Returns ``(draft, provider_reference)`` pairs — the reference is a file
    path for :class:`~email_triage.providers.DemoInbox` or a draft id for
    :class:`~email_triage.providers.GmailInbox`. Nothing is ever sent.
    """
    created: list[tuple[DraftReply, str]] = []
    for message, result in triaged:
        if result.category not in REPLY_CATEGORIES:
            continue
        draft = draft_reply(client, message)
        reference = inbox.create_draft(draft)
        created.append((draft, reference))
    return created
