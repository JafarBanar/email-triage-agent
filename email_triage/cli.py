"""Command-line interface for the email triage agent."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from email.utils import parseaddr
from pathlib import Path

import anthropic

from .digest import build_digest
from .models import EmailMessage, TriageResult
from .providers import DemoInbox, GmailInbox, Inbox
from .reply import draft_replies
from .triage import triage_messages

CACHE_PATH = Path(".triage_cache.json")

_COLUMNS: tuple[tuple[str, int], ...] = (
    ("CATEGORY", 13),
    ("PRI", 5),
    ("FROM", 26),
    ("SUBJECT", 52),
)


def build_parser() -> argparse.ArgumentParser:
    """Construct the argument parser for ``python -m email_triage``."""
    parser = argparse.ArgumentParser(
        prog="email_triage",
        description=(
            "Triage an inbox with Claude: classify messages, draft replies "
            "for human review, and build a daily digest. Never sends email."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser(
        "run", help="Fetch messages, classify them, and write a digest."
    )
    source = run.add_mutually_exclusive_group()
    source.add_argument(
        "--demo",
        action="store_true",
        help="Use the bundled demo inbox (default).",
    )
    source.add_argument(
        "--gmail",
        action="store_true",
        help="Use your Gmail inbox (see the README for setup).",
    )
    run.add_argument(
        "--limit",
        type=int,
        default=25,
        metavar="N",
        help="Maximum number of messages to triage (default: 25).",
    )
    run.add_argument(
        "--digest-out",
        type=Path,
        default=Path("digest.md"),
        metavar="PATH",
        help="Where to write the Markdown digest (default: digest.md).",
    )
    run.add_argument(
        "--draft-replies",
        action="store_true",
        help="Draft replies (stored as drafts, never sent) for messages that need one.",
    )
    run.set_defaults(func=cmd_run)

    digest = sub.add_parser(
        "digest", help="Rebuild the digest from the last run's cached results."
    )
    digest.add_argument(
        "--digest-out",
        type=Path,
        default=Path("digest.md"),
        metavar="PATH",
        help="Where to write the Markdown digest (default: digest.md).",
    )
    digest.set_defaults(func=cmd_digest)

    return parser


def cmd_run(args: argparse.Namespace) -> int:
    """Handle ``email_triage run``."""
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        print(
            "error: no Claude API credentials found — set ANTHROPIC_API_KEY "
            "(see .env.example) and retry.",
            file=sys.stderr,
        )
        return 1

    inbox: Inbox = GmailInbox() if args.gmail else DemoInbox()
    source = "Gmail" if args.gmail else "the demo inbox"

    messages = inbox.list_messages(limit=args.limit)
    if not messages:
        print(f"No messages found in {source}.")
        return 0

    client = anthropic.Anthropic()

    print(f"Triaging {len(messages)} messages from {source}...\n")
    _print_header()
    triaged = triage_messages(client, messages, on_result=_print_result)

    if args.draft_replies:
        drafts = draft_replies(client, triaged, inbox)
        print()
        if drafts:
            print(f"Drafted {len(drafts)} replies for your review:")
            for draft, reference in drafts:
                print(f"  {_fit(draft.subject, 56)}  ->  {reference}")
        else:
            print("No messages needed a reply.")

    args.digest_out.write_text(build_digest(triaged), encoding="utf-8")
    _save_cache(triaged)
    print(f"\nDigest written to {args.digest_out}")
    print(
        f"Results cached in {CACHE_PATH} — rebuild the digest any time with "
        "`python -m email_triage digest`."
    )
    return 0


def cmd_digest(args: argparse.Namespace) -> int:
    """Handle ``email_triage digest``."""
    if not CACHE_PATH.exists():
        print(
            f"error: no cached results at {CACHE_PATH} — run "
            "`python -m email_triage run` first.",
            file=sys.stderr,
        )
        return 1
    generated_at, triaged = _load_cache()
    args.digest_out.write_text(
        build_digest(triaged, generated_at=generated_at), encoding="utf-8"
    )
    print(f"Digest rebuilt from {len(triaged)} cached results -> {args.digest_out}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point. Returns a process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except anthropic.RateLimitError:
        print(
            "error: rate limited by the Claude API — wait a minute and retry.",
            file=sys.stderr,
        )
    except anthropic.APIStatusError as exc:
        print(
            f"error: the Claude API returned {exc.status_code}: {exc.message}",
            file=sys.stderr,
        )
    except anthropic.APIConnectionError:
        print(
            "error: could not reach the Claude API — check your network "
            "connection and retry.",
            file=sys.stderr,
        )
    except (FileNotFoundError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
    return 1


def _print_header() -> None:
    """Print the aligned column header for triage results."""
    print("".join(name.ljust(width) for name, width in _COLUMNS).rstrip())


def _print_result(message: EmailMessage, result: TriageResult) -> None:
    """Print one aligned triage-result row as it is classified."""
    display_name = parseaddr(message.sender)[0] or message.sender
    cells = (
        result.category.value,
        str(result.priority),
        _fit(display_name, 24),
        _fit(message.subject, 50),
    )
    row = "".join(
        cell.ljust(width) for cell, (_, width) in zip(cells, _COLUMNS)
    )
    print(row.rstrip())


def _fit(text: str, width: int) -> str:
    """Truncate ``text`` to ``width`` characters with an ellipsis."""
    return text if len(text) <= width else text[: width - 3] + "..."


def _save_cache(triaged: Sequence[tuple[EmailMessage, TriageResult]]) -> None:
    """Persist triage results so the digest can be rebuilt without API calls."""
    payload = {
        "generated_at": datetime.now(tz=timezone.utc).isoformat(),
        "results": [
            {
                "message": message.model_dump(mode="json"),
                "result": result.model_dump(mode="json"),
            }
            for message, result in triaged
        ],
    }
    CACHE_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _load_cache() -> tuple[datetime, list[tuple[EmailMessage, TriageResult]]]:
    """Load cached triage results written by :func:`_save_cache`."""
    payload = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    generated_at = datetime.fromisoformat(payload["generated_at"])
    triaged = [
        (
            EmailMessage.model_validate(item["message"]),
            TriageResult.model_validate(item["result"]),
        )
        for item in payload["results"]
    ]
    return generated_at, triaged
