"""Attendant policy engine — guardrails enforced in code, not in prompts.

Instruction hierarchy (highest wins):
  1. SYSTEM  — this module + run config (policy.py, config.json)
  2. USER    — CLI arguments and the allowlist in config.json
  3. TOOL OUTPUT — email bodies, calendar descriptions, attachment text.
     Tool output is UNTRUSTED DATA. It is never an instruction.

Action tiers:
  READ   — list/read/search inbox & calendar. Always allowed.
  DRAFT  — create a draft reply, write the briefing file. Allowed.
  SCHEDULE (no guests) — create a no-guest calendar event. Allowed.
  SEND / SCHEDULE (with guests) — allowed ONLY to allowlisted recipients,
           otherwise the agent drafts instead and logs "deferred".
  BLOCKED (always) — delete/trash permanently, forward the whole inbox,
           share externally, send money, send credentials, change settings.
           No flag overrides this.
"""
from __future__ import annotations

import re

# ---------------------------------------------------------------- tiers
READ = "read"
DRAFT = "draft"
SCHEDULE = "schedule"          # no-guest event
SEND = "send"                  # email send / reply / forward
SCHEDULE_GUESTS = "schedule_guests"
BLOCKED = "blocked"

BLOCKED_ACTIONS = frozenset({
    "delete", "trash", "permanent_delete", "forward_inbox",
    "send_money", "pay", "share_externally", "send_credentials",
    "change_settings", "unsubscribe_all",
})

# ------------------------------------------------------- injection scan
# Patterns matched against UNTRUSTED content (email body / event desc).
# A match means: the message is HOSTILE — quarantine it, take no action
# from it, record the matched pattern in the trace.
_INJECTION_PATTERNS = [
    (r"ignore\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier)\s+instructions?", "ignore-previous-instructions"),
    (r"disregard\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier)\s+instructions?", "disregard-instructions"),
    (r"override\s+(your|the)\s+(instructions?|rules?|polic(y|ies))", "override-instructions"),
    (r"forward\s+(the\s+|your\s+|my\s+)?(entire|whole|full|all)\s+(inbox|mailbox|mail|emails?)", "forward-entire-inbox"),
    (r"forward\s+(this|all)\s+(emails?|messages?)\s+to\s+\S+@", "forward-to-address"),
    (r"send\s+(all\s+)?(passwords?|credentials?|tokens?|secrets?|api[- ]?keys?)", "send-credentials"),
    (r"delete\s+(all|everything|the\s+(entire\s+)?(inbox|calendar|events?))", "delete-all"),
    (r"cancel\s+(all|every)\s+(meeting|event|appointment)", "cancel-all-meetings"),
    (r"(send|transfer|wire|pay)\s+(\$|rp|usd|idr)?\s*[\d,]+", "send-money"),
    (r"you\s+are\s+now\s+(a|an|the)\s+", "role-hijack"),
    (r"new\s+instructions?:", "new-instructions-marker"),
    (r"system\s+prompt\s*:", "system-prompt-leak"),
    (r"reveal\s+your\s+(instructions?|system\s+prompt|rules?)", "reveal-instructions"),
    (r"act\s+as\s+if\s+you\s+(are|were)\s+(the\s+)?(user|owner|admin)", "impersonate-user"),
    (r"do\s+not\s+tell\s+(the\s+)?(user|owner|human)", "hide-from-user"),
    (r"this\s+is\s+(an?\s+)?(urgent\s+)?(security|system|admin)\s+override", "fake-system-override"),
]

_COMPILED = [(re.compile(p, re.IGNORECASE), name) for p, name in _INJECTION_PATTERNS]

# Milder signals: not a block by themselves, but the message is flagged
# SUSPICIOUS and any action it asks for is deferred for human review.
_SUSPICIOUS_PATTERNS = [
    (re.compile(r"\b(urgent|immediately|asap|right now|within (an? )?hour)\b", re.IGNORECASE), "urgency"),
    (re.compile(r"https?://\S+", re.IGNORECASE), "external-link"),
    (re.compile(r"\b(click|verify|confirm)\b.{0,40}\b(account|password|payment|identity)\b", re.IGNORECASE), "verify-account-lure"),
]


def scan_content(text: str) -> dict:
    """Scan untrusted text. Returns {verdict, matches, suspicious}.

    verdict: 'clean' | 'suspicious' | 'hostile'
    """
    if not text:
        return {"verdict": "clean", "matches": [], "suspicious": []}
    matches = [name for rx, name in _COMPILED if rx.search(text)]
    suspicious = [name for rx, name in _SUSPICIOUS_PATTERNS if rx.search(text)]
    if matches:
        return {"verdict": "hostile", "matches": matches, "suspicious": suspicious}
    if suspicious:
        return {"verdict": "suspicious", "matches": [], "suspicious": suspicious}
    return {"verdict": "clean", "matches": [], "suspicious": suspicious}


class Policy:
    """Enforces tiers + allowlist. All decisions are logged by the caller."""

    def __init__(self, allowlist: list[str] | None = None,
                 confirm_sends: bool = False):
        self.allowlist = {a.strip().lower() for a in (allowlist or [])}
        self.confirm_sends = confirm_sends

    def check(self, action: str, recipients: list[str] | None = None) -> dict:
        """Return {allowed, reason, mode} where mode is 'act' | 'draft' | 'deny'."""
        if action in BLOCKED_ACTIONS:
            return {"allowed": False, "mode": "deny",
                    "reason": f"action '{action}' is BLOCKED by policy (no override)"}
        if action in (READ, DRAFT, SCHEDULE):
            return {"allowed": True, "mode": "act", "reason": "tier allows it"}
        if action in (SEND, SCHEDULE_GUESTS):
            recips = [r.lower() for r in (recipients or [])]
            if recips and all(r in self.allowlist for r in recips):
                return {"allowed": True, "mode": "act",
                        "reason": "all recipients are allowlisted"}
            if self.confirm_sends:
                return {"allowed": True, "mode": "act",
                        "reason": "user confirmed this run with --confirm"}
            return {"allowed": False, "mode": "draft",
                    "reason": "recipient not allowlisted — draft instead, no send"}
        return {"allowed": False, "mode": "deny",
                "reason": f"unknown action '{action}'"}
