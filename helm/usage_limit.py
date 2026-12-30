"""
helm/usage_limit.py — An AI that ran into its plan's usage limit, and when that resets.

Another AI takes over first, as after any failure (ai_runner/core.py). When there is
none, it's out of usage too, or AI_AUTO_SWITCH is off, your message waits at the front
of the session's queue (helm/message_queue.py) and runs by itself after the reset.
Only for messages you sent yourself: agents, pipelines and schedules don't wait.

LIMIT_WAIT_HOURS (default 6, enough for the 5-hour windows) is the longest wait; after
that, or when the AI doesn't say when it resets, RAPR does what it did before. 0 is off.
"""

import os
import re
import time
from datetime import datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from helm.config import logger

_LIMIT = re.compile(
    r"(?:hit|reached|exceeded) your [\w\s-]{0,30}limit"
    r"|usage limit reached"
    r"|(?:\d+-hour|weekly|daily|session|opus|sonnet) limit reached"
    r"|exhausted your (?:capacity|[\w\s-]{0,20}quota)"
    r"|quota will reset", re.IGNORECASE)
_UNIX = re.compile(r"limit reached\|(\d{10})(?:\d{3})?\b", re.IGNORECASE)
_SPAN = re.compile(r"(?:resets?|try again)\s+(?:in|after)\s+((?:\d+\s*[a-z]+[\s,]*(?:and\s+)?)+)", re.IGNORECASE)
_UNIT = re.compile(r"(\d+)\s*(d|h|m|s)", re.IGNORECASE)
_CLOCK = re.compile(
    r"(?:resets?|try again)\s*(?:at|on|:)?\s*"
    r"(?:(?P<month>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?"
    r"(?:,?\s+(?P<year>\d{4}))?,?\s*(?:at\s+)?)?"
    r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<half>am|pm)?(?:\s*\((?P<zone>[\w/+-]+)\))?", re.IGNORECASE)
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_SECONDS = {"d": 86400, "h": 3600, "m": 60, "s": 1}

SHORT = 400        # a longer reply that only mentions limits is an answer, not an error
MARGIN = 60        # start a little after the reset, not on the dot

AGAIN_NOTE = ("[Your usage limit cut this task off earlier, and it's being sent again. Part of it may "
              "already be done: check first, then carry on from there.]\n\n")


def wait_hours() -> float:
    try:
        return max(0.0, float(os.environ.get("LIMIT_WAIT_HOURS", "6")))
    except ValueError:
        return 6.0


def limit_text(output: str, failed: bool = False) -> str:
    """The part of an AI's output that says it hit its usage limit, or ''."""
    text = (output or "").strip().replace("’", "'")
    if failed:
        text = text[-2000:]          # Codex prints your whole message before its error
    elif len(text) > SHORT:
        return ""
    found = list(_LIMIT.finditer(text))
    return text[max(0, found[-1].start() - 20):] if found else ""


def _clock(m: re.Match, now: float) -> Optional[float]:
    if not m["half"] and not m["minute"]:
        return None                  # "resets 5" says nothing
    try:
        zone = ZoneInfo(m["zone"]) if m["zone"] else None
    except Exception:
        zone = None
    here = datetime.fromtimestamp(now, zone) if zone else datetime.fromtimestamp(now).astimezone()
    hour = int(m["hour"])
    if m["half"]:
        hour = hour % 12 + (12 if m["half"].lower() == "pm" else 0)
    try:
        at = here.replace(hour=hour, minute=int(m["minute"] or 0), second=0, microsecond=0)
        if m["month"]:
            at = at.replace(month=_MONTHS.index(m["month"].lower()) + 1, day=int(m["day"]),
                            year=int(m["year"] or here.year))
            if not m["year"] and at < here - timedelta(days=30):
                at = at.replace(year=here.year + 1)
        elif at < here - timedelta(minutes=10):
            at += timedelta(days=1)
    except ValueError:
        return None
    return at.timestamp()


def reset_time(ai: str, text: str, now: Optional[float] = None) -> Optional[float]:
    """When the limit in `text` (from limit_text) ends, as unix time; None when nobody says."""
    now = now or time.time()
    m = _UNIX.search(text)
    if m:
        return float(m[1])
    m = _SPAN.search(text)
    if m:
        span = sum(int(n) * _SECONDS[u.lower()] for n, u in _UNIT.findall(m[1]))
        if span:
            return now + span
    m = _CLOCK.search(text)
    if m:
        at = _clock(m, now)
        if at:
            return at
    # The AI's own usage numbers (the ones in the usage ribbon).
    try:
        from helm import mcp_usage
        full = [w["resets_at"] for w in (mcp_usage.limits().get(ai) or {}).get("windows", [])
                if (w.get("pct") or 0) >= 99 and (w.get("resets_at") or 0) > now]
        return float(max(full)) if full else None
    except Exception:
        logger.debug("Couldn't read %s's usage windows", ai, exc_info=True)
        return None


def wait_until(ai: str, output: str, failed: bool = False) -> Optional[float]:
    """When to send a message again that ran into a usage limit; None: don't wait for it."""
    text = limit_text(output, failed)
    if not text or not wait_hours():
        return None
    now = time.time()
    at = reset_time(ai, text, now)
    if at is None or at - now > wait_hours() * 3600:
        return None
    return max(at, now) + MARGIN


def clock(at: float) -> str:
    """15:05, or Thu 15:05 when that isn't today."""
    t = datetime.fromtimestamp(at)
    return t.strftime("%H:%M" if t.date() == datetime.now().date() else "%a %H:%M")
