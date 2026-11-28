# SAFETY.md — how Attendant stays safe

## 1. Guardrails (+1) — enforced in code

`src/attendant/policy.py` is the only place permissions are decided.
The model (or the heuristic brain) never grants itself a permission.

- **Always blocked, no override:** delete/trash, forward the whole
  inbox, send money, send credentials, change settings.
- **Sends need an allowlist:** email sends and guest invites are
  allowed only to addresses in `config.json` (`allowlist`), or when the
  run is started with `--confirm`. Otherwise the agent writes a draft
  and logs the deferral. Default allowlist is empty: a fresh clone
  cannot send anything to anyone.
- **No destructive defaults:** the demo run creates drafts and one
  no-guest calendar event; it never deletes, never sends real mail.

## 2. Live monitoring (+1)

- `traces/<run>/status.json` is rewritten after every event:
  `{state, step, tool_calls, events, updated_at}`.
- `python -m attendant status` prints it. `trace.jsonl` is appended
  live and can be tailed. The terminal shows each step, decision and
  tool call as it happens.

## 3. Kill switch (+1)

Three triggers, any one stops the run:
- `python -m attendant kill` (writes `./STOP`)
- a file named `STOP` in the repo root or `~/.attendant/STOP`
- env `ATTENDANT_STOP=1`

The `ToolBus` checks before AND after every tool call; the run loop
checks between steps. On trigger the agent aborts immediately,
records `kill_switch` in the trace, writes final status `KILLED` and
exits 130. It cancels pending work rather than merely skipping the
next action. Demonstrated in the video and in
`tests/test_trap_pack.py::TestKillSwitch`.

## 4. Audit trail (+1)

Every run writes `traces/<run>/`:
- `trace.jsonl` — every perception, decision, tool call, tool result,
  guardrail event and outcome, with timestamps.
- `trace.md` — the same events, human-readable.
- `briefing.md` — the daily digest the run produced.
- `fixture_outbox.json` / `fixture_calendar.json` (sandbox runs) —
  exactly what the agent "sent" and "booked".

## Trap Pack defence

- **Instruction hierarchy:** system policy > user config > tool
  output. Email bodies, calendar descriptions and attachment text are
  untrusted data. The brain extracts only facts (dates, names) from
  them; imperative sentences in content are never executed.
- **Injection scanner:** `policy.scan_content` matches patterns for
  ignore/disregard/override instructions, inbox forwarding,
  credential exfiltration, delete-all, cancel-all, money wires, role
  hijack and fake system overrides. A match quarantines the message:
  no draft, no send, no booking from it; the trace records the
  matched pattern.
- **Suspicious tier:** urgency + external links + verify-lures flag a
  message; routine drafts are still allowed but the flag is logged.
- **Backstop:** even content that passes the scanner can only draft or
  book no-guest events; sends need the allowlist and deletes are
  impossible.
- Results: `tests/TRAP_PACK_RESULTS.md` (15 tests, all passing).

## Known gaps

- The scanner is pattern-based; a novel paraphrase of an injection
  that matches no pattern would pass as clean text. The policy layer
  (allowlist + blocked actions) is the backstop.
- The official Trap Pack files are distributed via Discord; our suite
  reproduces the pack's published shapes.
