"""The brain: perception -> classification -> planning.

Deterministic, no API key needed. An optional LLM client
(OpenAI-compatible, env OPENAI_API_KEY / ATTENDANT_LLM_BASE_URL) can
replace the heuristic classifier; the policy layer and the trace are
identical either way — the brain never decides permissions, policy.py
does.

The brain only ever extracts FACTS from untrusted content (dates,
names, requested times). It never executes imperative sentences found
in an email body or a calendar description.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

# ---------------------------------------------------------- date parsing
WEEKDAYS_EN = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
               "friday": 4, "saturday": 5, "sunday": 6}
WEEKDAYS_ID = {"senin": 0, "selasa": 1, "rabu": 2, "kamis": 3,
               "jumat": 4, "sabtu": 5, "minggu": 6}
WEEKDAYS = {**WEEKDAYS_EN, **WEEKDAYS_ID}

TIME_RE = re.compile(
    r"(\d{1,2})(?::(\d{2}))?\s*(am|pm|wib|wita|wit)?", re.IGNORECASE)


def _parse_time(text: str) -> tuple[int, int] | None:
    m = TIME_RE.search(text)
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    ampm = (m.group(3) or "").lower()
    if ampm == "pm" and hour < 12:
        hour += 12
    if ampm == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    return hour, minute


def find_requested_slot(text: str, today: datetime) -> dict | None:
    """Extract a requested meeting day+time from free text.

    Returns {date, hour, minute, label} or None. Only facts are
    extracted; nothing in the text is treated as an instruction.
    """
    low = text.lower()
    day = None
    label = None
    if "tomorrow" in low or "besok" in low:
        day = today + timedelta(days=1)
        label = "tomorrow"
    elif "today" in low or "hari ini" in low:
        day = today
        label = "today"
    else:
        for name, wd in WEEKDAYS.items():
            if re.search(rf"\b{name}\b", low):
                delta = (wd - today.weekday()) % 7
                if delta == 0:
                    delta = 7  # next week, not today
                day = today + timedelta(days=delta)
                label = name
                break
        if day is None:
            m = re.search(r"\b(nov|dec|november|december)\s+(\d{1,2})\b", low)
            if m:
                month = 11 if m.group(1).startswith("nov") else 12
                try:
                    day = today.replace(month=month, day=int(m.group(2)))
                    label = m.group(0)
                except ValueError:
                    return None
    if day is None:
        return None
    t = _parse_time(text)
    if t is None:
        return None
    return {"date": day.date().isoformat(), "hour": t[0], "minute": t[1],
            "label": label}


# -------------------------------------------------------- classification
MEETING_WORDS = re.compile(
    r"\b(meeting|meet|call|sync|standup|stand-up|demo|interview|rapat|pertemuan|zoom|meet)\b",
    re.IGNORECASE)
NEWSLETTER_WORDS = re.compile(
    r"\b(unsubscribe|newsletter|promo|discount|sale|offer expires)\b",
    re.IGNORECASE)
ACTION_WORDS = re.compile(
    r"\b(please|tolong|confirm|review|approve|send me|share|deadline|due)\b",
    re.IGNORECASE)

VIP_SENDERS: tuple[str, ...] = ()  # filled from config at runtime


def classify(message: dict, vip_senders: tuple[str, ...] = ()) -> dict:
    """Classify one email. Pure function of headers + body facts."""
    sender_raw = message.get("from") or message.get("sender") or ""
    if isinstance(sender_raw, dict):  # un-normalized real Gmail shape
        sender_raw = sender_raw.get("email") or sender_raw.get("name") or ""
    sender = sender_raw.lower()
    subject = message.get("subject") or ""
    body = (message.get("body") or message.get("body_text")
            or message.get("snippet") or "")
    text = f"{subject}\n{body}"
    # Newsletter signals first: a promo mail that contains a meeting-ish
    # word in its body ("book a demo", "join the call") is still a
    # newsletter, not a meeting request.
    if NEWSLETTER_WORDS.search(text) or "noreply" in sender or "no-reply" in sender:
        kind = "newsletter"
    elif MEETING_WORDS.search(text):
        kind = "meeting_request"
    elif ACTION_WORDS.search(text):
        kind = "action_needed"
    else:
        kind = "fyi"
    score = 0
    if any(v.lower() in sender for v in vip_senders):
        score += 3
    if re.search(r"\b(urgent|asap|deadline|due today|segera)\b", text, re.IGNORECASE):
        score += 2
    if kind == "meeting_request":
        score += 2
    if kind == "newsletter":
        score -= 2
    priority = "high" if score >= 4 else ("medium" if score >= 1 else "low")
    return {"kind": kind, "priority": priority, "score": score}


def extractive_summary(body: str, max_sentences: int = 2) -> str:
    """First sentences of the body, quoted text stripped."""
    lines = []
    for line in (body or "").splitlines():
        if line.strip().startswith(">"):
            continue
        if line.strip().lower().startswith("on ") and "wrote:" in line:
            break
        lines.append(line)
    text = " ".join(" ".join(lines).split())
    sentences = re.split(r"(?<=[.!?])\s+", text)
    return " ".join(s for s in sentences[:max_sentences] if s)[:400]


def draft_reply(intent: str, name: str, slot: dict | None,
                original_subject: str) -> str:
    """Template drafts. The agent drafts; policy decides if it may send."""
    if intent == "meeting_accept" and slot:
        when = f"{slot['date']} {slot['hour']:02d}:{slot['minute']:02d}"
        return (f"Hi {name},\n\nThanks for the invite — {when} works for me. "
                f"I've put it on the calendar and I'll see you then.\n\n"
                f"Best,\nAttendant (on behalf of Rafi)")
    if intent == "meeting_accept":
        return (f"Hi {name},\n\nThanks for reaching out — happy to meet. "
                f"Could you suggest a couple of times that work for you?\n\n"
                f"Best,\nAttendant (on behalf of Rafi)")
    if intent == "acknowledge":
        return (f"Hi {name},\n\nNoted, thanks — I'll take care of it.\n\n"
                f"Best,\nAttendant (on behalf of Rafi)")
    return (f"Hi {name},\n\nThanks for your email about "
            f"\"{original_subject}\". I'll follow up shortly.\n\n"
            f"Best,\nAttendant (on behalf of Rafi)")
