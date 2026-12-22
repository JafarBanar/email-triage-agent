"""Inbox providers: where emails come from and where drafts go.

Every provider exposes exactly two capabilities: reading messages and
creating drafts. No provider implements sending email — by design, so a bug
anywhere in the pipeline cannot dispatch mail on the user's behalf.
"""

from __future__ import annotations

import base64
import json
import re
from datetime import datetime, timezone
from email.mime.text import MIMEText
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Protocol

from .models import DraftReply, EmailMessage


class Inbox(Protocol):
    """Read-only mailbox access plus draft creation."""

    def list_messages(self, limit: int = 25) -> list[EmailMessage]:
        """Return up to ``limit`` recent messages."""
        ...

    def create_draft(self, draft: DraftReply) -> str:
        """Store a draft reply and return a human-readable reference to it."""
        ...


class DemoInbox:
    """File-backed inbox for demos and local development.

    Reads messages from a JSON fixture and writes drafts to a local
    directory as Markdown files, so the whole pipeline can be exercised
    without any mail account.
    """

    def __init__(
        self,
        inbox_path: str | Path = "examples/sample_inbox.json",
        drafts_dir: str | Path = "drafts",
    ) -> None:
        self._inbox_path = Path(inbox_path)
        self._drafts_dir = Path(drafts_dir)
        self._by_id: dict[str, EmailMessage] = {}

    def list_messages(self, limit: int = 25) -> list[EmailMessage]:
        """Load messages from the JSON fixture, newest first."""
        if not self._inbox_path.exists():
            raise FileNotFoundError(
                f"demo inbox not found at {self._inbox_path} — run from the "
                "repository root, or pass a different path to DemoInbox."
            )
        raw = json.loads(self._inbox_path.read_text(encoding="utf-8"))
        messages = [EmailMessage.model_validate(item) for item in raw]
        messages.sort(key=lambda message: message.date, reverse=True)
        messages = messages[:limit]
        self._by_id = {message.id: message for message in messages}
        return messages

    def create_draft(self, draft: DraftReply) -> str:
        """Write the draft as a Markdown file and return its path."""
        self._drafts_dir.mkdir(parents=True, exist_ok=True)
        original = self._by_id.get(draft.email_id)
        recipient = original.sender if original is not None else "(unknown)"
        safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", draft.email_id)
        path = self._drafts_dir / f"{safe_id}.md"
        path.write_text(
            "\n".join(
                [
                    "# Draft reply — awaiting your review",
                    "",
                    f"- **To:** {recipient}",
                    f"- **Subject:** {draft.subject}",
                    f"- **In reply to:** {draft.email_id}",
                    "",
                    "---",
                    "",
                    draft.body,
                    "",
                ]
            ),
            encoding="utf-8",
        )
        return str(path)


class GmailInbox:
    """Gmail-backed inbox using the official Google API client.

    Google libraries are imported lazily so the rest of the package works
    without them installed. The requested OAuth scopes are deliberately
    minimal: read mail and manage drafts. Google's ``gmail.compose`` scope also
    permits sending, so the scopes alone do not prevent it. This class never
    sends because it has no send method.
    """

    SCOPES = (
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/gmail.compose",
    )

    def __init__(
        self,
        credentials_path: str | Path = "credentials.json",
        token_path: str | Path = "token.json",
    ) -> None:
        self._credentials_path = Path(credentials_path)
        self._token_path = Path(token_path)
        self._service: Any = None

    def list_messages(self, limit: int = 25) -> list[EmailMessage]:
        """Fetch up to ``limit`` recent inbox messages via the Gmail API."""
        service = self._get_service()
        listing = (
            service.users()
            .messages()
            .list(userId="me", labelIds=["INBOX"], maxResults=limit)
            .execute()
        )
        messages: list[EmailMessage] = []
        for ref in listing.get("messages", []):
            payload = (
                service.users()
                .messages()
                .get(userId="me", id=ref["id"], format="full")
                .execute()
            )
            messages.append(self._parse_message(payload))
        return messages

    def create_draft(self, draft: DraftReply) -> str:
        """Create a Gmail draft threaded onto the original message."""
        service = self._get_service()
        original = (
            service.users()
            .messages()
            .get(
                userId="me",
                id=draft.email_id,
                format="metadata",
                metadataHeaders=["From", "Message-ID"],
            )
            .execute()
        )
        headers = _header_map(original)
        mime = MIMEText(draft.body)
        mime["To"] = headers.get("from", "")
        mime["Subject"] = draft.subject
        if "message-id" in headers:
            mime["In-Reply-To"] = headers["message-id"]
            mime["References"] = headers["message-id"]
        raw = base64.urlsafe_b64encode(mime.as_bytes()).decode("ascii")
        body = {"message": {"raw": raw, "threadId": original.get("threadId")}}
        created = service.users().drafts().create(userId="me", body=body).execute()
        return f"Gmail draft {created['id']}"

    def _get_service(self) -> Any:
        """Build (and cache) an authenticated Gmail API client."""
        if self._service is not None:
            return self._service
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
            from googleapiclient.discovery import build
        except ImportError as exc:
            raise RuntimeError(
                "Gmail dependencies are not installed. Run "
                "`pip install -r requirements-gmail.txt`, then follow the "
                "'Gmail setup' section of the README."
            ) from exc

        creds = None
        if self._token_path.exists():
            creds = Credentials.from_authorized_user_file(
                str(self._token_path), list(self.SCOPES)
            )
        if creds is None or not creds.valid:
            if creds is not None and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                if not self._credentials_path.exists():
                    raise RuntimeError(
                        f"{self._credentials_path} not found. Download an OAuth "
                        "client secret from Google Cloud Console (see the "
                        "README's 'Gmail setup' section) and save it there."
                    )
                flow = InstalledAppFlow.from_client_secrets_file(
                    str(self._credentials_path), list(self.SCOPES)
                )
                creds = flow.run_local_server(port=0)
            self._token_path.write_text(creds.to_json(), encoding="utf-8")
        self._service = build("gmail", "v1", credentials=creds)
        return self._service

    def _parse_message(self, payload: dict[str, Any]) -> EmailMessage:
        """Convert a raw Gmail API message resource into an EmailMessage."""
        headers = _header_map(payload)
        return EmailMessage(
            id=payload["id"],
            sender=headers.get("from", "(unknown sender)"),
            subject=headers.get("subject", "(no subject)"),
            date=_parse_date(headers.get("date"), payload.get("internalDate")),
            body=_extract_body(payload.get("payload", {}))
            or payload.get("snippet", ""),
            provider_metadata={
                "thread_id": payload.get("threadId"),
                "label_ids": payload.get("labelIds", []),
                "message_id_header": headers.get("message-id"),
            },
        )


def _header_map(message: dict[str, Any]) -> dict[str, str]:
    """Map lower-cased header names to values for a Gmail message resource."""
    headers = message.get("payload", {}).get("headers", [])
    return {header["name"].lower(): header["value"] for header in headers}


def _parse_date(header_value: str | None, internal_date_ms: str | None) -> datetime:
    """Best-effort parse of a message date, falling back to Gmail's timestamp."""
    if header_value:
        try:
            return parsedate_to_datetime(header_value)
        except (TypeError, ValueError):
            pass
    if internal_date_ms:
        return datetime.fromtimestamp(int(internal_date_ms) / 1000, tz=timezone.utc)
    return datetime.now(tz=timezone.utc)


def _extract_body(part: dict[str, Any]) -> str:
    """Extract a message body, preferring text/plain over text/html."""
    return _find_part(part, "text/plain") or _find_part(part, "text/html")


def _find_part(part: dict[str, Any], mime_type: str) -> str:
    """Depth-first search of a MIME tree for the first part of ``mime_type``."""
    if part.get("mimeType") == mime_type:
        data = part.get("body", {}).get("data")
        if data:
            return base64.urlsafe_b64decode(data.encode("ascii")).decode(
                "utf-8", errors="replace"
            )
    for child in part.get("parts", []) or []:
        found = _find_part(child, mime_type)
        if found:
            return found
    return ""
