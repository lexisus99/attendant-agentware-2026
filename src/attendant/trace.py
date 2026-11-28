"""Execution trace + live monitoring.

Every run writes:
  - trace.jsonl — one JSON object per event (perception, decision,
    tool_call, tool_result, guardrail, kill_switch, outcome), with
    ISO-8601 timestamps. This is the audit trail (safety bonus #4).
  - trace.md — human-readable rendering of the same events.
  - status.json — live status a human can watch (safety bonus #2):
    current step, tool calls so far, state RUNNING/DONE/KILLED/FAILED.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Trace:
    def __init__(self, run_dir: str, verbose: bool = False):
        self.run_dir = run_dir
        self.verbose = verbose
        os.makedirs(run_dir, exist_ok=True)
        self.jsonl_path = os.path.join(run_dir, "trace.jsonl")
        self.md_path = os.path.join(run_dir, "trace.md")
        self.status_path = os.path.join(run_dir, "status.json")
        self._seq = 0
        self._tool_calls = 0
        self._state = "RUNNING"
        self._step = "starting"
        with open(self.md_path, "w", encoding="utf-8") as f:
            f.write("# Attendant execution trace\n\n")
            f.write(f"Run started: {now_iso()} (UTC)\n\n")
        self._write_status()

    def _write_status(self) -> None:
        status = {
            "state": self._state,
            "step": self._step,
            "tool_calls": self._tool_calls,
            "events": self._seq,
            "updated_at": now_iso(),
        }
        with open(self.status_path, "w", encoding="utf-8") as f:
            json.dump(status, f, indent=2)

    def set_step(self, step: str) -> None:
        self._step = step
        self._write_status()

    def set_state(self, state: str) -> None:
        self._state = state
        self._write_status()

    def event(self, kind: str, summary: str, detail: dict | None = None) -> dict:
        self._seq += 1
        ev = {
            "seq": self._seq,
            "ts": now_iso(),
            "kind": kind,
            "summary": summary,
            "detail": detail or {},
        }
        with open(self.jsonl_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        if self.verbose:
            print(f"[{ev['ts'][11:19]}] {kind}: {summary}", flush=True)
        with open(self.md_path, "a", encoding="utf-8") as f:
            f.write(f"## {self._seq}. [{kind}] {summary}\n\n")
            f.write(f"_ts: {ev['ts']}_\n\n")
            if detail:
                f.write("```json\n" + json.dumps(detail, indent=2, ensure_ascii=False) + "\n```\n\n")
        if kind == "tool_call":
            self._tool_calls += 1
        self._write_status()
        return ev

    def close(self, state: str) -> None:
        self.set_state(state)
        with open(self.md_path, "a", encoding="utf-8") as f:
            f.write(f"\nRun finished: {now_iso()} (UTC) — state: {state}\n")
        self._write_status()
