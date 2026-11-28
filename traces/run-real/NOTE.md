# Note on `trace.jsonl` in this directory

This file contains **three consecutive live runs** against the real Gmail/Calendar backends, appended to one file (206 lines; sequence numbers restart at 1 at the start of each run):

- **Run 1 — lines 1–96, started 21:12 WIB.** An early attempt with a bug in outcome accounting. Its `outcome` lines "Archived newsletter" ×8 and "Reply DRAFTED" ×1 are **false**: every one of those mutation calls actually failed, but the agent counted failed calls as successes. No message was archived and no draft was created. The bug was found and fixed (commit `8a839ec`); later runs count only API-confirmed effects.
- **Run 2 — lines 97–151, started 21:14 WIB.** Intermediate attempt with the fix in place. Failed mutations are recorded as failed and not counted (e.g. `mark_read` → 403, "not counted, will not retry this run").
- **Run 3 — lines 152–206, started 21:14 WIB, finished 21:15 WIB. This is the submitted demo run** — the run shown in `video/attendant-demo.mp4` and summarised in `briefing.md` and `trace.md`: 10 unread triaged (9 newsletters, 1 FYI), 0 drafts, 0 sent, 0 booked, 0 archived, 0 quarantined. Its archive/mark-read attempts failed with 403 (the token lacks the `gmail.modify` scope) and were correctly recorded as failed, not counted.

The authoritative outcomes for the submission are `briefing.md`, `trace.md`, and the video. This file is kept as-is (not rewritten) so the record stays complete; only personal identifiers were redacted before publication (see the Privacy note in the README).
