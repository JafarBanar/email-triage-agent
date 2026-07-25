"""Markdown daily-digest generation from triage results."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Sequence

from .models import EmailMessage, TriageCategory, TriageResult

CATEGORY_ORDER: tuple[TriageCategory, ...] = (
    TriageCategory.URGENT,
    TriageCategory.NEEDS_REPLY,
    TriageCategory.FYI,
    TriageCategory.NEWSLETTER,
    TriageCategory.SPAM,
)

CATEGORY_TITLES: dict[TriageCategory, str] = {
    TriageCategory.URGENT: "Urgent",
    TriageCategory.NEEDS_REPLY: "Needs a reply",
    TriageCategory.FYI: "FYI",
    TriageCategory.NEWSLETTER: "Newsletters",
    TriageCategory.SPAM: "Spam",
}


def build_digest(
    triaged: Sequence[tuple[EmailMessage, TriageResult]],
    generated_at: datetime | None = None,
) -> str:
    """Render triage results as a Markdown digest.

    Messages are grouped by category (most actionable first) and sorted by
    priority within each group.
    """
    when = generated_at or datetime.now(tz=timezone.utc)
    lines: list[str] = [f"# Inbox digest — {when:%Y-%m-%d}", ""]

    counts = {category: 0 for category in CATEGORY_ORDER}
    for _, result in triaged:
        counts[result.category] += 1
    summary = ", ".join(
        f"{CATEGORY_TITLES[category].lower()}: {counts[category]}"
        for category in CATEGORY_ORDER
        if counts[category]
    )
    lines.append(f"{len(triaged)} messages triaged — {summary}.")
    lines.append("")

    for category in CATEGORY_ORDER:
        group = sorted(
            (item for item in triaged if item[1].category == category),
            key=lambda item: (item[1].priority, item[0].date),
        )
        if not group:
            continue
        lines.append(f"## {CATEGORY_TITLES[category]} ({len(group)})")
        lines.append("")
        for message, result in group:
            lines.append(f"### {message.subject}")
            lines.append(f"- **From:** {message.sender}")
            lines.append(f"- **Received:** {message.date:%Y-%m-%d %H:%M}")
            lines.append(f"- **Priority:** {result.priority}/5")
            lines.append(f"- **Why:** {result.reasoning}")
            lines.append(f"- **Suggested action:** {result.suggested_action}")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"
