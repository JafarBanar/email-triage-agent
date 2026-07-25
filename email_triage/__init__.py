"""Email triage agent: classify an inbox, draft replies for review, build a digest.

The agent never sends email. It reads messages, classifies them with Claude,
and creates drafts that a human reviews, edits, and sends (or deletes).
"""

from typing import Final

MODEL: Final[str] = "claude-opus-4-8"
"""The Claude model used for both classification and reply drafting."""

__version__ = "0.1.0"
