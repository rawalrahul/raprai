"""
helm/usage_forecast.py — will a plan window run out before it resets?

A plan window (Claude's 5-hour and weekly, Codex's, Gemini's daily) says how much is used
and when it resets. From that and the window's length, the pace so far gives a forecast:

    used 60% of the 5-hour window, 2 hours in   →  30% an hour
    the 40% left lasts 1h 20m, the reset is 3 hours away  →  "full in 1h 20m at this pace"

The pace is the average since the window started, the same figure each AI's own usage page
implies. It's a guide: a quiet hour after a busy one makes the next reading calmer.

forecast(window, now) → {"state", "runs_out_at", "text"} or None when it can't tell:
  full     the limit is reached
  over     at this pace it runs out before it resets (runs_out_at says when)
  on_pace  using it about as fast as the window allows
  calm     plenty left
The same rules are in claude-code-plugin/hooks/register.tsx (pace()), for the Claude Code band.
"""

from __future__ import annotations

import re
import time
from typing import Optional

HOUR, DAY = 3600, 86400

# Windows whose key names their length (when the label doesn't).
_KEY_SECONDS = {"five_hour": 5 * HOUR, "primary": 5 * HOUR, "secondary": 7 * DAY}

# Too early in a window (under 4% of it) for the pace to mean anything.
MIN_ELAPSED = 0.04
# Within this many points of an even pace counts as "on pace".
ON_PACE_POINTS = 10.0


def window_seconds(w: dict) -> Optional[int]:
    """How long a window lasts: its own figure, else from its label ("5h", "week", "Flash today")
    or key ("seven_day_opus")."""
    given = w.get("window_seconds")
    if isinstance(given, (int, float)) and given > 0:
        return int(given)
    label = str(w.get("label") or "").lower()
    key = str(w.get("key") or "").lower()
    if "week" in label or key.startswith("seven_day"):
        return 7 * DAY
    if "today" in label:
        return DAY
    m = re.search(r"\b(\d+)\s*h\b", label)
    if m:
        return int(m.group(1)) * HOUR
    m = re.search(r"\b(\d+)\s*d\b", label)
    if m:
        return int(m.group(1)) * DAY
    return _KEY_SECONDS.get(key)


def fmt_span(seconds: float) -> str:
    """1d 5h, 3h 20m, 45m."""
    s = max(0, int(seconds))
    d, h, m = s // DAY, s % DAY // HOUR, s % HOUR // 60
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m}m"
    return f"{max(1, m)}m"


def forecast(w: dict, now: Optional[float] = None) -> Optional[dict]:
    now = time.time() if now is None else now
    resets_at = w.get("resets_at")
    length = window_seconds(w)
    pct = w.get("pct")
    if not isinstance(pct, (int, float)) or not isinstance(resets_at, (int, float)) or not length:
        return None
    left = resets_at - now
    if left <= 0:
        return None
    if pct >= 100:
        return {"state": "full", "runs_out_at": None, "text": "limit reached"}
    elapsed = min(1.0, max(0.0, 1 - left / length))
    if elapsed < MIN_ELAPSED or pct < 1:
        return {"state": "calm", "runs_out_at": None, "text": "plenty left"}
    rate = pct / (elapsed * length)                 # % a second, on average so far
    to_full = (100 - pct) / rate
    if to_full < left:
        return {"state": "over", "runs_out_at": int(now + to_full),
                "text": f"full in {fmt_span(to_full)} at this pace"}
    if elapsed * 100 - pct <= ON_PACE_POINTS:
        return {"state": "on_pace", "runs_out_at": None, "text": "on pace to use it all"}
    return {"state": "calm", "runs_out_at": None, "text": "plenty left"}


def with_forecast(w: dict, now: Optional[float] = None) -> dict:
    """The window with its forecast added (None when there isn't one)."""
    return {**w, "forecast": forecast(w, now)}
