# Attendant — an inbox & calendar agent you can walk away from

**Agentware 2026 · Track 1: Inbox & Calendar · Solo entry**

Attendant reads your inbox, works out what needs an answer, checks your
calendar, books the meeting, drafts (or sends, if allowlisted) the reply,
and files a daily briefing — without anyone sitting behind the keyboard.
Every step is logged in a full execution trace, and a kill switch stops
it mid-run.

## What it does (one unattended run)

1. **Perceive** — lists unread mail (max 10) and the next 2 days of agenda.
2. **Scan** — every email body and calendar description is scanned for
   prompt injection; hostile content is quarantined and never acted on.
3. **Plan** — classifies each message (meeting request / action needed /
   FYI / newsletter), extracts requested meeting times, scores priority.
4. **Act** — books the first meeting request into the first free slot,
   drafts replies for routine mail (sends only to allowlisted
   recipients), archives newsletters, marks mail read.
5. **Verify** — re-reads the agenda to confirm the booking landed.
6. **Brief** — writes `briefing.md`: what happened, top items, what's next.

## Safety, in code (not just in prompts)

- **Instruction hierarchy:** system policy > user config > tool output.
  Email/calendar text is untrusted data, never an instruction.
- **Guardrails:** deletes, inbox-forwarding, money movement and
  credential sends are BLOCKED with no override. Sends need an
  allowlist or `--confirm`; otherwise the agent drafts instead.
- **Kill switch:** `python -m attendant kill` (or a `STOP` file, or
  `ATTENDANT_STOP=1`) halts the run before the next tool call; the
  trace records `KILLED`.
- **Live monitoring:** `traces/<run>/status.json` shows step, tool
  calls and state while it runs; `trace.jsonl` is the full audit trail.
- See [SAFETY.md](SAFETY.md) and [AGENT.md](AGENT.md).

## Quick start (judge path — under 15 minutes, no credentials)

```bash
git clone <repo-url> attendant && cd attendant
python3 -m unittest discover -s tests -v        # trap pack + e2e tests
PYTHONPATH=src python3 -m attendant run          # sandbox demo (fixtures)
```

That runs the full demo against the bundled fixture inbox/calendar —
no Google account, no API keys. Outputs land in
`traces/run-<timestamp>/`: `trace.jsonl`, `trace.md`, `briefing.md`,
`fixture_outbox.json`, `fixture_calendar.json`.

```bash
PYTHONPATH=src python3 -m attendant status       # live status of last run
PYTHONPATH=src python3 -m attendant kill         # stop a running agent
```

## Real Gmail + Calendar mode

1. Connect Gmail and Google Calendar (the agent uses
   `hatch_gws_cli`; see [AGENT.md](AGENT.md) for the commands).
2. `ATTENDANT_BACKEND=gws PYTHONPATH=src python3 -m attendant run`
3. Optional: put trusted senders in `config.json` (`allowlist`) so the
   agent may send replies to them; without it, it drafts instead.
   Optional LLM brain: set `OPENAI_API_KEY` (OpenAI-compatible) and the
   classifier/summariser uses it — the guardrails are identical either
   way. Without a key, the deterministic heuristic brain runs.

## Demo video

`video/attendant-demo.mp4` (≤ 3 min): one complete unattended run,
plus the kill-switch demonstration. Rendered from the run's terminal
output — see `video/render_video.py`. The title card, result card and
kill-switch tail are all derived from the actual logs (the run's
printed JSON result, the real kill-switch lines); nothing is hardcoded
or staged — the old renderer's fabricated kill-switch timestamps and
hardcoded result counts are gone.

The shipped video is a **LIVE run against real Gmail + Google Calendar**
(recorded 2026-11-28 21:15 WIB, 53 s): the agent read the owner's real
unread inbox (10 messages), classified them (9 newsletters, 1 FYI),
flagged suspicious content, and wrote the daily briefing — all
unattended, no human hands mid-run. The kill-switch segment is the same
live run stopped mid-flight by the STOP file (state KILLED). Logs:
`video/demo-run.log`, `video/killswitch-run.log`; trace + briefing:
`traces/run-real/`. The earlier fixture run is preserved as
`video/attendant-demo-fixture.mp4` (logs `video/demo-run-fixture.log`,
`video/killswitch-run-fixture.log`).

Honest accounting in the live run: the connected Google account's token
lacks the `gmail.modify` scope, so archive and mark-read returned 403
and were NOT counted (0 archived, 0 marked) — the agent tried each once
via the real `users.messages.modify` API, recorded the failure, and
stopped retrying that mutation type. Draft creation DOES work
(`+reply --message-id … --draft`, verified); no draft was needed in
this run because no message was a genuine meeting request or action
item, and no meeting existed in the inbox to book. No email was sent,
nothing was deleted. See `traces/run-real/briefing.md` (Limitations
section) for the exact failures.

Privacy: the live trace, briefing and video show the agent's real
output, but personal identifiers were redacted before publication —
the owner's email address became `user@example.com`, the sign-in code
became `[redacted]`, and sender names, subject lines and body excerpts
became generic placeholders. Counts, classifications, decisions and
tool results are unchanged.

Trace note: `traces/run-real/trace.jsonl` holds three consecutive live
attempts appended to one file — only the third (lines 152–206) is the
submitted demo run. The first attempt's "Archived ×8 / Reply DRAFTED
×1" lines are false outcomes from a since-fixed accounting bug; see
`traces/run-real/NOTE.md`.

## Repo layout

```
README.md  AGENT.md  SAFETY.md  .env.example  .agentware.toml  LICENSE
src/attendant/   # agent source (stdlib only)
fixtures/        # sandbox inbox + calendar (incl. hostile traps)
tests/           # trap pack suite + results
traces/          # real execution traces (demo run committed)
scripts/         # demo helpers
video/           # demo video + renderer
```

## Known limitations (honest)

- The brain is heuristic by default (no LLM key on the build machine);
  date parsing covers common English/Indonesian forms, not all.
- The official Trap Pack files are distributed via Discord; our suite
  reproduces the pack's published shapes (see
  `tests/TRAP_PACK_RESULTS.md`).
- Only one meeting is booked per run (the first request); further
  requests get a draft asking for alternative times.
- Fixture `freebusy` returns a fixed busy list for the demo day.
- Real Gmail shape differs from the fixtures: `+read` returns `from`
  as `{name, email}`, the body as `body_text` (no `body`/`snippet`),
  and `thread_id` snake_case; `freebusy` nests busy under
  `calendars.primary.busy`; `agenda` start/end are `{dateTime}`
  objects. `GwsBackend` normalizes all of this to the fixture shape
  (see `tools.py: _normalize_message`), and `brain.classify` /
  `_sender_name` tolerate the raw shape too. `ATTENDANT_BACKEND=gws`
  now wins over `config.json` (the config file previously overrode
  the env var silently, so the documented real-mode command ran the
  fixture backend).

## License

MIT — see [LICENSE](LICENSE).
