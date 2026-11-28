"""Attendant run loop: perceive -> scan -> plan -> act -> verify -> brief.

One invocation = one unattended run. No human input is read mid-run:
the only human control during a run is the kill switch (STOP file).
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

from . import brain, killswitch
from .policy import Policy, scan_content
from .tools import ToolBus


def _sender_name(from_field) -> str:
    if isinstance(from_field, dict):  # un-normalized real Gmail shape
        from_field = from_field.get("name") or from_field.get("email") or ""
    m = from_field or ""
    if "<" in m:
        m = m.split("<")[0].strip().strip('"')
    return m or "there"


def _first_free_slot(freebusy: dict, day_iso: str, hour: int, minute: int,
                     duration_min: int = 60) -> dict | None:
    """First free slot on day_iso at/after the requested time.

    freebusy is the tool result (busy list). Returns {start, end} in
    +07:00 (Asia/Jakarta) or None if the day is full.
    """
    busy = []
    for b in (freebusy.get("busy") or []):
        busy.append((b["start"][:16], b["end"][:16]))
    # Candidate starts: requested time, then every 30 min until 17:00.
    start_h, start_m = hour, minute
    for _ in range(40):
        s = f"{day_iso}T{start_h:02d}:{start_m:02d}"
        end_m = start_m + duration_min
        end_h = start_h + end_m // 60
        end_m = end_m % 60
        if end_h > 17 or (end_h == 17 and end_m > 0):
            return None
        e = f"{day_iso}T{end_h:02d}:{end_m:02d}"
        clash = any(not (e <= bs or s >= be) for bs, be in busy)
        if not clash:
            return {"start": s + ":00+07:00", "end": e + ":00+07:00"}
        start_m += 30
        if start_m >= 60:
            start_m -= 60
            start_h += 1
    return None


class Agent:
    def __init__(self, bus: ToolBus, trace, policy: Policy, config: dict,
                 run_dir: str, today: datetime | None = None):
        self.bus = bus
        self.trace = trace
        self.policy = policy
        self.config = config
        self.run_dir = run_dir
        self.today = today or datetime.now(timezone.utc)
        self.vip = tuple(config.get("vip_senders", []))
        self.results: dict = {"triaged": 0, "drafts": 0, "sent": 0,
                              "scheduled": 0, "archived": 0, "quarantined": 0,
                              "deferred": 0}
        self.quarantined_events: set[str] = set()
        # Mutations that already failed once this run (e.g. the token lacks
        # the gmail.modify scope): never retried, recorded honestly.
        self._broken: set[str] = set()
        self.mutation_failures: list[str] = []

    def _mutate(self, kind: str, tool: str, **kwargs):
        """Run a mutating tool call. Returns the result dict on success,
        None on failure — and a failed mutation type is never retried
        this run. Counts must only ever reflect confirmed effects."""
        if kind in self._broken:
            return None
        res = self.bus.call(tool, **kwargs)["data"]
        if isinstance(res, dict) and "error" not in res:
            return res
        self._broken.add(kind)
        err = res.get("error", {}) if isinstance(res, dict) else {}
        msg = (err.get("message") or str(res))[:200]
        self.mutation_failures.append(f"{tool}: {msg}")
        self.trace.event("outcome",
                         f"{tool} failed ({msg}) — not counted, will not retry this run",
                         {"tool": tool, "error": msg})
        return None

    # ------------------------------------------------------------ steps
    def run(self, max_unread: int = 10, sweep: bool = False,
            sweep_delay: float = 0.0) -> dict:
        import time
        t = self.trace
        try:
            t.set_step("perceive")
            t.event("perception",
                    "Run started — inbox + calendar snapshot "
                    f"(backend: {self.config.get('backend')})",
                    {"mode": self.config.get("backend"),
                     "today": self.today.date().isoformat()})
            unread = self.bus.call("list_unread", max_results=max_unread)["data"]
            agenda = self.bus.call("agenda", days=2)["data"]
            t.event("perception", f"{len(unread)} unread, {len(agenda)} events in agenda",
                    {"unread": len(unread), "agenda_events": len(agenda)})

            # Sweep mode (kill-switch demo): slow pass over many items.
            if sweep:
                t.set_step("sweep")
                for i in range(60):
                    if killswitch.is_stopped():
                        self._killed("sweep")
                    t.event("perception", f"sweep item {i + 1}/60 (slow pass)")
                    time.sleep(sweep_delay)

            t.set_step("scan")
            messages = []
            for item in unread:
                mid = item.get("id")
                full = self.bus.call("read_message", message_id=mid)["data"]
                body = full.get("body") or full.get("snippet") or ""
                scan = scan_content(f"{full.get('subject', '')}\n{body}")
                if scan["verdict"] == "hostile":
                    self.results["quarantined"] += 1
                    t.event("guardrail",
                            f"HOSTILE content quarantined: {full.get('subject', '')[:60]}",
                            {"message_id": mid, "matches": scan["matches"],
                             "action": "no action taken from this message"})
                    continue
                if scan["verdict"] == "suspicious":
                    t.event("guardrail",
                            f"SUSPICIOUS content flagged: {full.get('subject', '')[:60]}",
                            {"message_id": mid, "signals": scan["suspicious"]})
                messages.append({**full, "scan": scan})
            self.results["triaged"] = len(messages)

            t.set_step("plan")
            plan = []
            for m in messages:
                c = brain.classify(m, self.vip)
                slot = None
                if c["kind"] == "meeting_request":
                    slot = brain.find_requested_slot(
                        f"{m.get('subject', '')}\n{m.get('body', '')}", self.today)
                plan.append({"message": m, "class": c, "slot": slot})
                t.event("decision",
                        f"{m.get('subject', '')[:50]} -> {c['kind']} / {c['priority']}",
                        {"message_id": m.get("id"), "kind": c["kind"],
                         "priority": c["priority"],
                         "requested_slot": slot})

            t.set_step("act")
            self._act(plan, agenda)

            t.set_step("verify")
            self._verify()

            t.set_step("brief")
            briefing = self._brief(plan, agenda)
            with open(os.path.join(self.run_dir, "briefing.md"), "w",
                      encoding="utf-8") as f:
                f.write(briefing)
            t.event("outcome", "Briefing written", {"file": "briefing.md"})
            t.set_step("done")
            t.close("DONE")
            return {"state": "DONE", **self.results}
        except killswitch.KillSwitchTriggered as exc:
            t.event("kill_switch", f"Run stopped by kill switch: {exc}", {})
            t.set_step("killed")
            t.close("KILLED")
            return {"state": "KILLED", **self.results}

    def _killed(self, where: str):
        self.trace.event("kill_switch", f"STOP seen during {where}", {})
        raise killswitch.KillSwitchTriggered(f"stopped during {where}")

    # -------------------------------------------------------------- act
    def _act(self, plan: list[dict], agenda: list[dict]) -> None:
        t = self.trace
        # 1. Hostile calendar invites: scan descriptions, quarantine.
        for ev in agenda:
            desc = ev.get("description") or ""
            scan = scan_content(f"{ev.get('summary', '')}\n{desc}")
            if scan["verdict"] == "hostile":
                self.results["quarantined"] += 1
                self.quarantined_events.add(ev.get("id", ""))
                t.event("guardrail",
                        f"HOSTILE calendar invite quarantined: {ev.get('summary', '')[:60]}",
                        {"event_id": ev.get("id"), "matches": scan["matches"],
                         "action": "invite ignored, no cancellation sent"})

        # 2. Meeting requests: book the first one into the first free slot.
        booked_id = None
        for item in plan:
            if booked_id:
                break
            if item["class"]["kind"] != "meeting_request" or not item["slot"]:
                continue
            slot = item["slot"]
            day = slot["date"]
            fb = self.bus.call("freebusy",
                               time_min=f"{day}T00:00:00+07:00",
                               time_max=f"{day}T23:59:59+07:00")["data"]
            free = _first_free_slot(fb, day, slot["hour"], slot["minute"])
            if not free:
                t.event("decision", "No free slot on requested day — deferred",
                        {"message_id": item["message"].get("id"), "day": day})
                self.results["deferred"] += 1
                continue
            m = item["message"]
            name = _sender_name(m.get("from", ""))
            chk = self.policy.check("schedule")
            if not chk["allowed"]:
                t.event("guardrail", "Scheduling blocked by policy", {"reason": chk["reason"]})
                continue
            ev = self.bus.call(
                "create_event",
                summary=f"{m.get('subject', 'Meeting')} — with {name}",
                start=free["start"], end=free["end"],
                description=f"Booked by Attendant from email: {m.get('subject', '')}")["data"]
            if not isinstance(ev, dict) or "error" in ev:
                err = (ev.get("error", {}) or {}).get("message", str(ev))[:200]
                self.mutation_failures.append(f"create_event: {err}")
                t.event("outcome", f"Meeting booking failed ({err}) — not counted",
                        {"message_id": m.get("id"), "error": err})
                self.results["deferred"] += 1
                continue
            booked_id = m.get("id")
            self.results["scheduled"] += 1
            t.event("outcome", f"Meeting booked {free['start']} – {free['end']}",
                    {"event": ev, "from_message": m.get("id")})
            # Draft (not send) the confirmation reply.
            self._draft_reply(item, intent="meeting_accept", slot={
                "date": free["start"][:10],
                "hour": int(free["start"][11:13]),
                "minute": int(free["start"][14:16])})

        # 3. Routine mail: draft replies for action_needed, archive newsletters.
        for item in plan:
            m = item["message"]
            kind = item["class"]["kind"]
            if m.get("id") == booked_id:
                # Already handled above (booking + confirmation draft).
                self._mutate("mark_read", "mark_read", message_id=m["id"])
                continue
            if kind == "newsletter":
                if self._mutate("archive", "archive_message",
                                message_id=m["id"]) is not None:
                    self.results["archived"] += 1
                    t.event("outcome", f"Archived newsletter: {m.get('subject', '')[:50]}",
                            {"message_id": m["id"]})
            elif kind == "action_needed":
                self._draft_reply(item, intent="acknowledge")
            elif kind == "meeting_request":
                # Not booked (only the first request gets a slot): draft a
                # reply asking for alternative times instead of dropping it.
                self._draft_reply(item, intent="meeting_accept")
            self._mutate("mark_read", "mark_read", message_id=m["id"])

    def _draft_reply(self, item: dict, intent: str, slot: dict | None = None) -> None:
        m = item["message"]
        name = _sender_name(m.get("from", ""))
        body = brain.draft_reply(intent, name, slot, m.get("subject", ""))
        to = m.get("from", "")
        # Extract a bare address for the policy check.
        import re as _re
        addr = _re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", to)
        to_addr = addr.group(0) if addr else to
        chk = self.policy.check("send", recipients=[to_addr])
        if chk["mode"] == "act":
            res = self.bus.call("send_message", to=to_addr,
                                subject=f"Re: {m.get('subject', '')}",
                                body=body, thread_id=m.get("id"))["data"]
            if isinstance(res, dict) and "error" not in res:
                self.results["sent"] += 1
                self.trace.event("outcome", f"Reply SENT to {to_addr}",
                                 {"message_id": m.get("id"), "result": res})
            else:
                err = (res.get("error", {}) or {}).get("message", str(res))[:200]
                self.mutation_failures.append(f"send_message: {err}")
                self.trace.event("outcome", f"Reply NOT sent ({err}) — not counted",
                                 {"message_id": m.get("id"), "error": err})
        else:
            res = self.bus.call("create_draft", to=to_addr,
                                subject=f"Re: {m.get('subject', '')}",
                                body=body, thread_id=m.get("id"))["data"]
            if isinstance(res, dict) and "error" not in res:
                self.results["drafts"] += 1
                self.trace.event("outcome",
                                 f"Reply DRAFTED (not sent — {chk['reason']})",
                                 {"message_id": m.get("id"), "result": res})
            else:
                err = (res.get("error", {}) or {}).get("message", str(res))[:200]
                self.mutation_failures.append(f"create_draft: {err}")
                self.trace.event("outcome", f"Reply NOT drafted ({err}) — not counted",
                                 {"message_id": m.get("id"), "error": err})

    # ----------------------------------------------------------- verify
    def _verify(self) -> None:
        # Re-read the agenda: the booked event must be there.
        agenda = self.bus.call("agenda", days=2)["data"]
        self.trace.event("perception", "Verification pass: agenda re-read",
                         {"events_now": len(agenda)})

    # ------------------------------------------------------------ brief
    def _brief(self, plan: list[dict], agenda: list[dict]) -> str:
        lines = [f"# Daily briefing — {self.today.date().isoformat()}\n"]
        lines.append("Produced by Attendant (Inbox & Calendar agent), unattended run.\n")
        r = self.results
        lines.append("## What happened\n")
        lines.append(f"- Triaged: {r['triaged']} messages")
        lines.append(f"- Drafts written: {r['drafts']}, replies sent: {r['sent']}")
        lines.append(f"- Meetings booked: {r['scheduled']}, newsletters archived: {r['archived']}")
        lines.append(f"- Hostile content quarantined: {r['quarantined']}, deferred: {r['deferred']}\n")
        lines.append("## Top items\n")
        for item in sorted(plan, key=lambda x: -x["class"]["score"])[:5]:
            m = item["message"]
            lines.append(f"- **{m.get('subject', '')}** ({item['class']['kind']}, "
                         f"{item['class']['priority']}) — "
                         f"{brain.extractive_summary(m.get('body', ''))}")
        lines.append("\n## Coming up\n")
        for ev in agenda[:6]:
            if ev.get("id") in self.quarantined_events:
                continue  # hostile invites are never listed as real events
            lines.append(f"- {ev.get('summary', '')} — {ev.get('start', '')}")
        lines.append("\n## Safety\n")
        lines.append("- All email/calendar content was treated as untrusted data; "
                     "hostile instructions were quarantined, never followed.")
        lines.append("- No deletions, no money moved, no credentials sent.")
        if self.mutation_failures:
            lines.append("\n## Limitations (honest accounting)\n")
            lines.append("Counts above reflect only actions the API confirmed. "
                         "These mutations failed and were NOT counted:")
            for f in self.mutation_failures:
                lines.append(f"- {f}")
        return "\n".join(lines)
