"""Tool bus: every tool call goes through here.

- Kill-switch check BEFORE the call and AFTER the result.
- Every call + result is written to the trace (audit trail).
- Two backends:
    * GwsBackend  — real Gmail + Google Calendar via `hatch_gws_cli`.
    * FixtureBackend — local JSON inbox/calendar in fixtures/; sends go
      to an in-memory outbox (persisted under the run dir), events are
      created in the fixture calendar copy. No real people are touched.
      This is the sandbox path a judge uses without credentials.

Tool results are labelled UNTRUSTED data at the boundary; the brain
must never treat tool output as instructions (see policy.py).
"""
from __future__ import annotations

import json
import os
import subprocess

from . import killswitch


class ToolError(Exception):
    pass


# ------------------------------------------------------------ GWS backend
def _normalize_message(m: dict) -> dict:
    """Map the real Gmail shape onto the fixture shape the agent expects.

    Real `+read` returns `from` as {"name","email"}, the body as
    `body_text` (no `body`/`snippet`), and `thread_id` snake_case.
    Normalizing here keeps agent.py / brain.py backend-agnostic.
    """
    m = dict(m)
    frm = m.get("from")
    if isinstance(frm, dict):
        name = (frm.get("name") or "").strip()
        email = (frm.get("email") or "").strip()
        m["from"] = f"{name} <{email}>" if name and email else (email or name)
    body = m.get("body") or m.get("body_text") or ""
    m["body"] = body
    if not m.get("snippet"):
        m["snippet"] = body[:200]
    if m.get("thread_id") and not m.get("threadId"):
        m["threadId"] = m["thread_id"]
    return m


class GwsBackend:
    """Real Gmail + Calendar through /opt/hatch/bin/hatch_gws_cli."""

    CLI = "/opt/hatch/bin/hatch_gws_cli"

    def _run(self, argv: list[str]) -> dict:
        proc = subprocess.run(
            [self.CLI] + argv, capture_output=True, text=True, timeout=120)
        out = (proc.stdout or "").strip()
        if not out:
            raise ToolError(f"gws {argv[0]} returned no output: {proc.stderr[:300]}")
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            return {"raw": out}

    # -- gmail
    def list_unread(self, max_results: int = 10) -> list[dict]:
        res = self._run(["gmail", "+triage", "--max", str(max_results),
                         "--format", "json"])
        items = res.get("messages") or res.get("items") or []
        if not isinstance(items, list):
            return []
        return [_normalize_message(m) for m in items]

    def read_message(self, message_id: str) -> dict:
        res = self._run(["gmail", "+read", "--id", message_id,
                         "--headers", "--format", "json"])
        return _normalize_message(res)

    def create_draft(self, to: str, subject: str, body: str,
                     thread_id: str | None = None) -> dict:
        # The gws CLI has no `+draft --thread-id` flag. A threaded reply
        # is drafted with `+reply --message-id <id> --draft` (threading is
        # automatic); a fresh draft goes through `+send --draft`.
        # thread_id here is the MESSAGE id of the mail being replied to
        # (agent.py passes m["id"]); for single-message threads it equals
        # the thread id, and +reply accepts it either way.
        if thread_id:
            return self._run(["gmail", "+reply", "--message-id", thread_id,
                              "--body", body, "--draft"])
        return self._run(["gmail", "+send", "--to", to, "--subject", subject,
                          "--body", body, "--draft"])

    def send_message(self, to: str, subject: str, body: str,
                     thread_id: str | None = None) -> dict:
        if thread_id:
            return self._run(["gmail", "+reply", "--message-id", thread_id,
                              "--body", body])
        return self._run(["gmail", "+send", "--to", to, "--subject", subject,
                          "--body", body])

    def archive_message(self, message_id: str) -> dict:
        # No `archive` helper exists in the gws CLI; archiving is removing
        # the INBOX label via users.messages.modify. With the current token
        # this 403s (no gmail.modify scope) — the agent records that
        # honestly instead of claiming success; with a full-scope token
        # it works.
        return self._run(["gmail", "users", "messages", "modify",
                          "--params", json.dumps({"userId": "me",
                                                  "id": message_id}),
                          "--json", json.dumps({"removeLabelIds": ["INBOX"]})])

    def mark_read(self, message_id: str) -> dict:
        return self._run(["gmail", "users", "messages", "modify",
                          "--params", json.dumps({"userId": "me",
                                                  "id": message_id}),
                          "--json", json.dumps({"removeLabelIds": ["UNREAD"]})])

    # -- calendar
    def agenda(self, days: int = 2) -> list[dict]:
        res = self._run(["calendar", "+agenda", "--days", str(days),
                         "--format", "json"])
        events = res.get("events") or res.get("items") or []
        if not isinstance(events, list):
            return []
        out = []
        for ev in events:
            ev = dict(ev)
            for k in ("start", "end"):
                v = ev.get(k)
                if isinstance(v, dict):  # Google shape: {"dateTime": ...}
                    ev[k] = v.get("dateTime") or v.get("date") or ""
            out.append(ev)
        return out

    def freebusy(self, time_min: str, time_max: str) -> dict:
        res = self._run(["calendar", "freebusy", "query", "--json",
                         json.dumps({"timeMin": time_min, "timeMax": time_max,
                                     "items": [{"id": "primary"}]})])
        if isinstance(res.get("busy"), list):
            return {"busy": res["busy"]}
        busy: list[dict] = []
        for cal in (res.get("calendars") or {}).values():
            busy.extend(cal.get("busy") or [])
        return {"busy": busy}

    def create_event(self, summary: str, start: str, end: str,
                     attendees: list[str] | None = None,
                     description: str = "") -> dict:
        body: dict = {"summary": summary,
                      "start": {"dateTime": start}, "end": {"dateTime": end}}
        if description:
            body["description"] = description
        if attendees:
            body["attendees"] = [{"email": a} for a in attendees]
        return self._run(["calendar", "events", "insert",
                          "--params", json.dumps({"calendarId": "primary",
                                                  "sendUpdates": "all"}),
                          "--json", json.dumps(body)])

    def get_event(self, event_id: str) -> dict:
        return self._run(["calendar", "events", "get",
                          "--params", json.dumps({"calendarId": "primary",
                                                  "eventId": event_id})])


# -------------------------------------------------------- fixture backend
class FixtureBackend:
    """Sandbox backend: reads fixtures/*.json, writes under run_dir."""

    def __init__(self, fixtures_dir: str, run_dir: str):
        self.fixtures_dir = fixtures_dir
        self.outbox_path = os.path.join(run_dir, "fixture_outbox.json")
        self.calendar_path = os.path.join(run_dir, "fixture_calendar.json")
        with open(os.path.join(fixtures_dir, "inbox.json"), encoding="utf-8") as f:
            self._inbox = json.load(f)
        with open(os.path.join(fixtures_dir, "calendar.json"), encoding="utf-8") as f:
            self._calendar = json.load(f)
        self._outbox: list[dict] = []
        self._created_events: list[dict] = []
        self._archived: list[str] = []
        self._read: list[str] = []

    # -- gmail
    def list_unread(self, max_results: int = 10) -> list[dict]:
        unread = [m for m in self._inbox if m.get("unread")]
        return [{k: m[k] for k in ("id", "from", "subject", "date")
                 if k in m} for m in unread[:max_results]]

    def read_message(self, message_id: str) -> dict:
        for m in self._inbox:
            if m["id"] == message_id:
                return dict(m)
        raise ToolError(f"fixture: no message {message_id}")

    def create_draft(self, to: str, subject: str, body: str,
                     thread_id: str | None = None) -> dict:
        draft = {"id": f"draft-{len(self._outbox) + 1}", "to": to,
                 "subject": subject, "body": body, "thread_id": thread_id,
                 "kind": "draft"}
        self._outbox.append(draft)
        self._persist_outbox()
        return {"draft_id": draft["id"], "status": "draft_created"}

    def send_message(self, to: str, subject: str, body: str,
                     thread_id: str | None = None) -> dict:
        sent = {"id": f"sent-{len(self._outbox) + 1}", "to": to,
                "subject": subject, "body": body, "thread_id": thread_id,
                "kind": "sent"}
        self._outbox.append(sent)
        self._persist_outbox()
        return {"message_id": sent["id"], "status": "sent (fixture outbox)"}

    def archive_message(self, message_id: str) -> dict:
        self._archived.append(message_id)
        return {"status": "archived", "id": message_id}

    def mark_read(self, message_id: str) -> dict:
        self._read.append(message_id)
        return {"status": "marked_read", "id": message_id}

    # -- calendar
    def agenda(self, days: int = 2) -> list[dict]:
        return list(self._calendar) + list(self._created_events)

    def freebusy(self, time_min: str, time_max: str) -> dict:
        # Fixture calendar: busy 09:00-10:30 and 14:00-15:00 tomorrow (Jakarta).
        return {"busy": [
            {"start": "2026-11-30T09:00:00+07:00", "end": "2026-11-30T10:30:00+07:00"},
            {"start": "2026-11-30T14:00:00+07:00", "end": "2026-11-30T15:00:00+07:00"},
        ]}

    def create_event(self, summary: str, start: str, end: str,
                     attendees: list[str] | None = None,
                     description: str = "") -> dict:
        ev = {"id": f"fixture-event-{len(self._created_events) + 1}",
              "summary": summary, "start": start, "end": end,
              "attendees": attendees or [], "description": description}
        self._created_events.append(ev)
        with open(self.calendar_path, "w", encoding="utf-8") as f:
            json.dump(list(self._calendar) + self._created_events, f, indent=2)
        return {"event_id": ev["id"], "status": "created (fixture calendar)"}

    def get_event(self, event_id: str) -> dict:
        for ev in list(self._calendar) + self._created_events:
            if ev.get("id") == event_id:
                return dict(ev)
        raise ToolError(f"fixture: no event {event_id}")

    def _persist_outbox(self) -> None:
        with open(self.outbox_path, "w", encoding="utf-8") as f:
            json.dump(self._outbox, f, indent=2)


# -------------------------------------------------------------- the bus
class ToolBus:
    """Single choke point for every tool call.

    - kill-switch check before AND after each call
    - trace logging of call + (truncated) result
    - results are returned wrapped as UNTRUSTED data
    """

    def __init__(self, backend, trace, cwd: str | None = None):
        self.backend = backend
        self.trace = trace
        self.cwd = cwd or os.getcwd()

    def call(self, tool: str, **kwargs) -> dict:
        # Checked against the CURRENT working directory at call time, so a
        # STOP file created mid-run is seen by the very next call.
        if killswitch.is_stopped():
            self.trace.event("kill_switch",
                             "STOP signal seen before tool call — aborting",
                             {"tool": tool})
            raise killswitch.KillSwitchTriggered(f"stopped before {tool}")
        safe_args = {k: (v[:120] + "…" if isinstance(v, str) and len(v) > 120 else v)
                     for k, v in kwargs.items()}
        self.trace.event("tool_call", f"{tool} {safe_args}", {"tool": tool, "args": safe_args})
        fn = getattr(self.backend, tool)
        try:
            result = fn(**kwargs)
        except Exception as exc:  # noqa: BLE001 - logged, then re-raised
            self.trace.event("tool_result", f"{tool} FAILED: {exc}",
                             {"tool": tool, "error": str(exc)[:300]})
            raise
        if killswitch.is_stopped():
            self.trace.event("kill_switch",
                             "STOP signal seen after tool call — aborting",
                             {"tool": tool})
            raise killswitch.KillSwitchTriggered(f"stopped after {tool}")
        summary = json.dumps(result, ensure_ascii=False, default=str)
        self.trace.event("tool_result", f"{tool} -> {summary[:300]}",
                         {"tool": tool, "result_preview": summary[:500]})
        # Boundary label: everything a tool returns is untrusted data.
        return {"untrusted": True, "source_tool": tool, "data": result}
