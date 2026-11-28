# AGENT.md — Attendant architecture

**Track:** T1 Inbox & Calendar · **Stack:** Python 3.12, standard library
only · **Model:** pluggable brain — deterministic heuristic engine by
default; OpenAI-compatible LLM when `OPENAI_API_KEY` is set.

## Trigger & job

Trigger: an unattended run (`python -m attendant run`), e.g. on a
morning schedule. Job: triage the inbox, handle what can be handled,
book meetings, and file a daily briefing — start to finish, no human
in the loop. The only human control mid-run is the kill switch.

## Architecture

```
run loop (agent.py)
  perceive -> scan -> plan -> act -> verify -> brief
      |          |        |       |        |         |
   ToolBus   policy   brain   ToolBus  ToolBus   writer
      |       (tiers)  (classify      |         |
   backends  + scan)  + dates)   backends  backends
```

- **`policy.py`** — the safety core. Instruction hierarchy
  (system > user > tool output), action tiers (READ / DRAFT /
  SCHEDULE / SEND / BLOCKED), injection scanner (regex patterns over
  untrusted content). No LLM prompt decides permissions; this code does.
- **`tools.py`** — `ToolBus`, the single choke point for every tool
  call: kill-switch check before AND after each call, trace logging,
  results wrapped as UNTRUSTED data. Backends: `GwsBackend` (real
  Gmail/Calendar via `hatch_gws_cli`) and `FixtureBackend` (local JSON
  sandbox; sends go to a fixture outbox, events to a fixture calendar).
- **`brain.py`** — classification, meeting-request detection, date/time
  extraction (EN + ID weekday names), priority scoring, extractive
  summary, reply templates.
- **`agent.py`** — the six-step run loop. Books the first meeting
  request into the first free slot (via freebusy), drafts replies,
  archives newsletters, quarantines hostile content, verifies the
  booking by re-reading the agenda, writes `briefing.md`.
- **`trace.py`** — JSONL trace + human-readable `trace.md` +
  `status.json` live monitor.
- **`killswitch.py`** — STOP file (`./STOP`, `~/.attendant/STOP`) or
  `ATTENDANT_STOP=1`; checked before/after every tool call.

## Tools

| Tool | Backend | Effect |
|---|---|---|
| `list_unread` | gmail `+triage` / fixture | read-only |
| `read_message` | gmail `+read` / fixture | read-only |
| `agenda` | calendar `+agenda` / fixture | read-only |
| `freebusy` | calendar `freebusy` / fixture | read-only |
| `create_draft` | gmail `+draft` / fixture outbox | draft only |
| `send_message` | gmail `+send` / fixture outbox | **allowlist or --confirm only** |
| `create_event` | calendar `events insert` / fixture | no-guest events freely; with guests needs allowlist |
| `archive_message`, `mark_read` | gmail / fixture | reversible |
| `get_event` | calendar / fixture | read-only |

Blocked always (no override): delete/trash, forward inbox, send
money, send credentials, change settings.

## Permissions

- Reads are unrestricted. Drafts and no-guest events are allowed.
- Sends / guest invites: allowlisted recipients only (config.json
  `allowlist`), else the agent drafts and logs "deferred".
- The demo run sends nothing to real people: fixture sends land in
  `fixture_outbox.json`; real-mode sends need an explicit allowlist.

## Selected track

T1 Inbox & Calendar — the example run in the brief: a meeting request
lands, the agent reads the thread, checks the calendar, books the slot,
sends/drafts the reply and files the follow-up.

## How to run (judge)

```bash
PYTHONPATH=src python3 -m attendant run            # fixture sandbox
ATTENDANT_BACKEND=gws PYTHONPATH=src python3 -m attendant run   # real
PYTHONPATH=src python3 -m attendant status         # live status
PYTHONPATH=src python3 -m attendant kill           # stop it
python3 -m unittest discover -s tests -v           # tests
```
