# email-triage-agent

An AI agent that reads your inbox so you only have to answer the mail that matters. It classifies, drafts, and summarizes — and by design it can never hit send.

## The problem

Knowledge workers lose an hour or more a day deciding what in their inbox deserves attention, and the expensive part is not answering email — it's the constant re-reading and re-prioritizing. Fully automated email tools solve this by sending mail on your behalf, which is exactly the failure mode nobody can afford with clients. This project takes the other trade: the agent does all the reading and all the drafting, and a human makes every irreversible decision.

## What it does

- **Classifies** every message into `urgent` / `needs_reply` / `fyi` / `newsletter` / `spam` with a 1–5 priority, a one-line rationale, and a suggested next action — one structured Claude call per email, validated against a Pydantic schema.
- **Drafts replies** for messages that need one. Drafts match the sender's language and tone, stay concise, never invent facts or commitments, and leave `[BRACKETED PLACEHOLDERS]` for anything only you can know.
- **Builds a daily digest** in Markdown, grouped by category and sorted by priority.
- **Works against two backends**: a bundled demo inbox (JSON fixture, drafts written as local `.md` files) and Gmail (read-only + drafts-only OAuth scopes).
- **Caches results** in `.triage_cache.json`, so the digest can be rebuilt without re-spending API calls.

```text
$ python -m email_triage run --demo --draft-replies
Triaging 10 messages from the demo inbox...

CATEGORY     PRI  FROM                      SUBJECT
urgent       1    Marta Kowalski            URGENT: checkout broken for our EU customers si...
needs_reply  2    Anneke de Vries           Question about invoice #2026-041
needs_reply  3    David Chen                Intro call next week re: data pipeline project?
needs_reply  3    Sam Okafor                quick thing
needs_reply  4    Ines Marchetti            Senior Backend Engineer — Berlin fintech, up to...
fyi          4    Lena Fischer              Re: Website relaunch timeline (FYI)
fyi          4    StatusWatch               [RESOLVED] api.banar.dev — elevated response ti...
newsletter   4    Python Weekly             Python Weekly #712 — free-threading lands in pr...
newsletter   4    The Freelance Stack       How to raise your rates without losing clients...
spam         5    PayPaI Security           Your account has been limited — verify within 2...

Drafted 5 replies for your review:
  Re: URGENT: checkout broken for our EU customers si...  ->  drafts/demo-001.md
  Re: Question about invoice #2026-041  ->  drafts/demo-003.md
  Re: Intro call next week re: data pipeline project?  ->  drafts/demo-002.md
  Re: quick thing  ->  drafts/demo-004.md
  Re: Senior Backend Engineer — Berlin fintech, up to...  ->  drafts/demo-005.md

Digest written to digest.md
Results cached in .triage_cache.json — rebuild the digest any time with `python -m email_triage digest`.
```

And the top of the generated `digest.md`:

```markdown
# Inbox digest — 2026-07-24

10 messages triaged — urgent: 1, needs a reply: 4, fyi: 2, newsletters: 2, spam: 1.

## Urgent (1)

### URGENT: checkout broken for our EU customers since 07:40
- **From:** Marta Kowalski <marta.kowalski@heliostechnologies.io>
- **Received:** 2026-07-24 08:12
- **Priority:** 1/5
- **Why:** A paying client reports a live payment outage with direct revenue impact and has asked for immediate contact.
- **Suggested action:** Call Marta now and confirm you are investigating the checkout failure.
```

## Safety model

The agent **never sends email**. This is enforced structurally, not by prompt:

1. **No send code path.** The inbox interface (`email_triage/providers.py`) exposes exactly two operations: `list_messages` and `create_draft`. There is no send function anywhere in the codebase for a bug — or a model — to reach.
2. **Minimal OAuth scopes.** The Gmail provider requests only `gmail.readonly` and `gmail.compose` (drafts). The `gmail.send` scope is never requested, so Google's own authorization layer would reject a send attempt even if one existed.
3. **Human in the loop.** Every draft lands where you review it — a local Markdown file in demo mode, your Gmail Drafts folder in Gmail mode. You edit, send, or delete. Anything the model can't know is left as a `[BRACKETED PLACEHOLDER]` rather than guessed.

## Quickstart

Demo mode needs a Python 3.10+ environment and an Anthropic API key — nothing else:

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...
python -m email_triage run --demo --draft-replies
```

That triages the ten bundled sample emails, writes drafts to `drafts/`, and produces `digest.md`. Then point it at your real inbox:

```bash
pip install -r requirements-gmail.txt
python -m email_triage run --gmail --limit 25 --draft-replies
```

The first Gmail run opens a browser window for OAuth consent (setup below) and caches the token in `token.json`; subsequent runs are non-interactive.

## Gmail setup

One-time setup, roughly five minutes:

1. **Create a Google Cloud project** at [console.cloud.google.com](https://console.cloud.google.com) (or reuse an existing one).
2. **Enable the Gmail API**: APIs & Services → Library → search "Gmail API" → Enable.
3. **Configure the OAuth consent screen**: APIs & Services → OAuth consent screen. Choose *External*, fill in the app name and your email, and add your own Google account under *Test users*. The app can stay in "Testing" status — you are the only user.
4. **Create credentials**: APIs & Services → Credentials → Create Credentials → *OAuth client ID* → application type *Desktop app*. Download the JSON and save it as `credentials.json` in the repository root.
5. **Install the Gmail dependencies and run**:

   ```bash
   pip install -r requirements-gmail.txt
   python -m email_triage run --gmail
   ```

   Your browser opens; sign in and grant the two requested scopes (read mail, manage drafts). The token is cached in `token.json`. Both `credentials.json` and `token.json` are gitignored.

## Architecture

```mermaid
flowchart LR
    subgraph providers["Inbox providers (read + draft only)"]
        demo["DemoInbox<br/>JSON fixture"]
        gmail["GmailInbox<br/>readonly + compose scopes"]
    end
    demo --> triage
    gmail --> triage
    triage["triage.py<br/>one structured Claude call per email"] --> results["(EmailMessage, TriageResult) pairs"]
    results --> digest["digest.py<br/>Markdown digest"]
    results --> reply["reply.py<br/>Claude drafts for urgent / needs_reply"]
    reply -- "create_draft only" --> drafts["drafts/*.md or Gmail Drafts"]
    digest --> out["digest.md"]
    results --> cache[".triage_cache.json"]
    drafts --> human["Human reviews, edits, sends"]
```

Classification uses the SDK's structured-output helper (`client.messages.parse` with a Pydantic `output_format`), so a malformed model response fails loudly instead of producing a silently wrong digest. Reply drafting is a plain text generation call with a constrained system prompt.

## Project structure

```text
email-triage-agent/
├── email_triage/
│   ├── __init__.py          # package docstring, MODEL constant
│   ├── __main__.py          # `python -m email_triage`
│   ├── cli.py               # argparse CLI: run / digest subcommands
│   ├── models.py            # EmailMessage, TriageCategory, TriageResult, DraftReply
│   ├── providers.py         # Inbox protocol, DemoInbox, GmailInbox
│   ├── triage.py            # classification (structured outputs)
│   ├── reply.py             # reply drafting (drafts only, never sent)
│   └── digest.py            # Markdown digest builder
├── examples/
│   └── sample_inbox.json    # 10 realistic demo emails
├── requirements.txt         # anthropic, pydantic
├── requirements-gmail.txt   # optional Google API dependencies
├── .env.example
├── LICENSE
└── README.md
```

## Configuration

| Setting | Where | Notes |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | environment | Required. Copy `.env.example` to `.env` and `export` it, or set it in your shell. |
| Model | `email_triage/__init__.py` (`MODEL`) | Defined once; used for both classification and drafting. |
| `--demo` / `--gmail` | `run` flags | Inbox backend. Demo is the default. |
| `--limit N` | `run` flag | Max messages to triage per run (default 25). |
| `--digest-out PATH` | `run` / `digest` flags | Digest destination (default `digest.md`). |
| `--draft-replies` | `run` flag | Also draft replies for `urgent` and `needs_reply` messages. |
| `credentials.json` / `token.json` | repository root | Gmail OAuth client secret and cached token. Gitignored. |

Notes on behavior:

- Replies are drafted for both `needs_reply` and `urgent` messages — an escalation is precisely the mail you want a head start on. Adjust `REPLY_CATEGORIES` in `email_triage/reply.py` to change this.
- `python -m email_triage digest` rebuilds the digest from `.triage_cache.json` without any API calls.
- API failures exit non-zero with a specific message (rate limit, connectivity, or API error), so the tool is safe to run from cron or a scheduler.

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 Jafar Banar.
