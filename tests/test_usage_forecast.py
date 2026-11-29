"""Will a plan window run out before it resets? (helm/usage_forecast.py)"""
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from helm import mcp_usage
from helm.usage_forecast import forecast, window_seconds
from helm.usage_readers import codex_windows_from_snapshot

NOW = 1_000_000.0
H, D = 3600, 86400


def win(pct, left, label="5h", key="five_hour", **extra):
    return {"key": key, "label": label, "pct": pct, "resets_at": NOW + left, **extra}


@pytest.mark.parametrize("w,seconds", [
    ({"key": "five_hour", "label": "5h"}, 5 * H),
    ({"key": "seven_day_opus", "label": "week Opus"}, 7 * D),
    ({"key": "secondary", "label": "week"}, 7 * D),
    ({"key": "gemini-2.5-pro", "label": "2.5 Pro today"}, D),
    ({"key": "GPT-5primary", "label": "GPT-5 5h"}, 5 * H),
    ({"key": "x", "label": "3d"}, 3 * D),
    ({"key": "primary", "label": "primary"}, 5 * H),
    ({"key": "x", "label": "x", "window_seconds": 600}, 600),
    ({"key": "spend_limit", "label": "spend"}, None),
])
def test_window_length(w, seconds):
    assert window_seconds(w) == seconds


def test_runs_out_before_the_reset():
    # 60% used 2 hours into 5: 30% an hour, the 40% left lasts 1h 20m; the reset is 3 hours away
    f = forecast(win(60, 3 * H), NOW)
    assert f == {"state": "over", "runs_out_at": int(NOW + 80 * 60), "text": "full in 1h 20m at this pace"}


def test_weekly_window_in_days():
    # 80% used 4 days into the week: the 20% left lasts a day; the reset is 3 days away
    f = forecast(win(80, 3 * D, label="week", key="seven_day"), NOW)
    assert f["state"] == "over" and f["text"] == "full in 1d 0h at this pace"


@pytest.mark.parametrize("pct,left,state", [
    (100, H, "full"),
    (35, 3 * H, "on_pace"),      # 40% of the window gone, 35% used
    (10, 3 * H, "calm"),
    (50, 5 * H - 60, "calm"),    # a minute in: too early to tell
    (0.5, 2 * H, "calm"),
])
def test_states(pct, left, state):
    assert forecast(win(pct, left), NOW)["state"] == state


def test_no_forecast_without_what_it_needs():
    assert forecast({"key": "five_hour", "label": "5h", "pct": 50}, NOW) is None          # no reset time
    assert forecast(win(50, -10), NOW) is None                                            # already reset
    assert forecast(win(50, H, label="spend", key="spend_limit"), NOW) is None            # unknown length


def test_every_window_carries_its_forecast():
    soon = time.time() + 3 * H
    mcp_usage.set_limits("claude", "Claude", [
        {"key": "five_hour", "label": "5h", "pct": 60.0, "resets_at": soon},
        {"key": "seven_day", "label": "week", "pct": 70.0, "resets_at": 1},           # past its reset
    ], "test")
    five, week = mcp_usage.limits()["claude"]["windows"]
    assert five["forecast"]["state"] == "over"
    assert week["pct"] == 0.0 and week["forecast"] is None
    line = next(x for x in mcp_usage.limits_lines() if x.startswith("- Claude"))
    assert "5h 60% (resets in 2h 59m" in line or "5h 60% (resets in 3h" in line
    assert ", full in 1h 2" in line


def test_codex_windows_know_their_length():
    wins = codex_windows_from_snapshot({"primary": {"usedPercent": 10, "windowDurationMins": 300, "resetsAt": 5},
                                        "secondary": {"usedPercent": 10, "resetsAt": 5}})
    assert wins[0]["window_seconds"] == 5 * H
    assert "window_seconds" not in wins[1] and window_seconds(wins[1]) == 7 * D
    assert mcp_usage.codex_windows({"primary": {"used_percent": 1, "window_minutes": 60, "resets_at": 5}})[0]["window_seconds"] == H
