"""An AI that ran out of usage: the message waits for the reset (helm/usage_limit.py)."""
import asyncio
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest  # noqa: E402

from helm import ai_switch, usage_limit as ul  # noqa: E402
from helm import message_queue as mq  # noqa: E402

NOW = datetime(2026, 3, 10, 13, 0).timestamp()      # a Tuesday, 13:00 local time


@pytest.mark.parametrize("said, at", [
    ("Claude AI usage limit reached|1773150000", 1773150000),
    ("You've hit your limit · resets 3pm", datetime(2026, 3, 10, 15, 0).timestamp()),
    ("You’ve hit your session limit · resets 3:30pm", datetime(2026, 3, 10, 15, 30).timestamp()),
    ("5-hour limit reached ∙ resets 12am", datetime(2026, 3, 11, 0, 0).timestamp()),
    ("You've hit your limit · resets 6pm (UTC)", None),
    ("You've hit your weekly limit · resets Mar 12, 5pm", datetime(2026, 3, 12, 17, 0).timestamp()),
    ("You've hit your usage limit. Upgrade to Pro or try again in 2 hours 5 minutes.", NOW + 7500),
    ("You've hit your usage limit. Try again at 3:15 PM.", datetime(2026, 3, 10, 15, 15).timestamp()),
    ("You have exhausted your capacity on this model. Your quota will reset after 3h24m10s.", NOW + 12250),
])
def test_reads_when_the_limit_resets(said, at):
    if at is None:
        from datetime import timezone
        at = datetime.fromtimestamp(NOW, timezone.utc).replace(hour=18, minute=0, second=0).timestamp()
    text = ul.limit_text(said)
    assert text and ul.reset_time("claude", text, NOW) == at


@pytest.mark.parametrize("said", [
    "I added a check for when users have reached your plan's limit. " + "It counts requests per hour. " * 20,
    "Done. The rate limiter now resets at 3pm.",
    "", "(codex exited 1)",
])
def test_an_answer_about_limits_isnt_a_limit(said):
    assert ul.limit_text(said) == ""


def test_the_ais_own_numbers_when_the_message_doesnt_say(monkeypatch):
    from helm import mcp_usage
    soon = time.time() + 3600
    monkeypatch.setattr(mcp_usage, "limits", lambda: {"claude": {"windows": [
        {"key": "5h", "pct": 100, "resets_at": soon}, {"key": "7d", "pct": 40, "resets_at": soon + 9e5}]}})
    assert ul.wait_until("claude", "You've hit your limit") == soon + ul.MARGIN
    assert ul.wait_until("codex", "You've hit your usage limit") is None


def test_too_long_a_wait_or_turned_off(monkeypatch):
    said = "You've hit your usage limit. Try again in 3 days 2 hours."
    assert ul.wait_until("codex", said) is None
    said = "You've hit your usage limit. Try again in 2 hours."
    assert ul.wait_until("codex", said)
    monkeypatch.setenv("LIMIT_WAIT_HOURS", "0")
    assert ul.wait_until("codex", said) is None


def out_of_usage(rapr, ai="codex", wait="2 hours"):
    # What Codex prints when it fails: your whole message, then the error.
    rapr.reply(ai, "user\nadd a page\n" + "log line\n" * 300
               + f"ERROR: You've hit your usage limit. Upgrade to Pro or try again in {wait}.", exit=1)


async def until(check):
    async with asyncio.timeout(15):
        while not check():
            await asyncio.sleep(0.01)


def waiting(sess):
    return [i["text"] for i in mq.payload(sess)["items"]]


def test_the_message_waits_and_runs_after_the_reset(rapr, monkeypatch):
    from helm.ai_runner.core import process_message
    monkeypatch.setattr(ul, "MARGIN", 1)
    monkeypatch.setenv("AI_MAX_RETRIES", "3")
    sess = rapr.session("codex")
    out_of_usage(rapr, wait="1 second")

    async def go():
        first = asyncio.create_task(process_message("add a page", session_id=sess["id"], queue=True))
        await until(lambda: sess.get("_queue_until"))
        rapr.reply("codex", "Fixed.")
        assert waiting(sess) == ["add a page"] and not sess["busy"]
        assert mq.payload(sess)["until"] > time.time()
        second = asyncio.create_task(process_message("and test it", session_id=sess["id"], queue=True))
        return await first, await second
    assert asyncio.run(go()) == ("Fixed.", "Fixed.")
    calls = [rapr.prompt(c) for c in rapr.calls("codex")]
    assert len(calls) == 3                               # no retries, no other AI
    assert ul.AGAIN_NOTE.strip() in calls[1] and "add a page" in calls[1]
    assert ul.AGAIN_NOTE.strip() not in calls[2]
    assert [c for _, c in rapr.messages("user")] == ["add a page", "add a page", "and test it"]
    assert any("reached its usage limit" in c for _, c in rapr.messages("system"))
    assert waiting(sess) == [] and sess["_queue_until"] is None


def only(monkeypatch, *others):
    import helm.ai_runner.core as core
    monkeypatch.setenv("AI_AUTO_SWITCH", "1")
    monkeypatch.setenv("AI_MAX_RETRIES", "3")
    monkeypatch.setattr(core, "_find_available_ais", lambda ai: list(others))


@pytest.mark.parametrize("ai", ["codex", "claude"])
def test_another_ai_takes_over_first(rapr, monkeypatch, ai):
    from helm.ai_runner.core import process_message
    only(monkeypatch, "gemini")
    sess = rapr.session(ai)
    out_of_usage(rapr)
    rapr.claude_reply("You've hit your limit · resets in 2 hours", is_error=True)
    rapr.reply("gemini", "Gemini made it.")
    reply = asyncio.run(process_message("add a page", session_id=sess["id"], queue=True))
    assert "Gemini made it." in reply and sess["ai"] == "gemini"
    assert len(rapr.calls(ai)) == 1 and not sess.get("_queue_until")      # no pointless retries


@pytest.mark.parametrize("others", [(), ("gemini",), ("gemini", "claude")])
def test_waits_when_no_other_ai_can_take_over(rapr, monkeypatch, others):
    """None set up, or they're out of usage or broken too: wait for the first reset."""
    from helm.ai_runner.core import process_message
    only(monkeypatch, *others)
    sess = rapr.session("codex")
    out_of_usage(rapr)
    rapr.reply("gemini", "Error: connection refused", exit=1)
    rapr.claude_reply("You've hit your limit · resets in 1 hour", is_error=True)

    async def go():
        task = asyncio.create_task(process_message("add a page", session_id=sess["id"], queue=True))
        await until(lambda: sess.get("_queue_until"))
        left = sess["_queue_until"] - time.time()
        mq.clear(sess)
        await task
        return left
    hours = 1 if "claude" in others else 2
    assert abs(asyncio.run(go()) - hours * 3600 - ul.MARGIN) < 30
    assert sess["ai"] == "codex" and [len(rapr.calls(a)) for a in others] == [1] * len(others)


def test_still_out_of_usage_goes_on_hold(rapr, monkeypatch):
    from helm.ai_runner.core import process_message
    monkeypatch.setattr(ul, "MARGIN", 0)
    sess = rapr.session("codex")
    out_of_usage(rapr, wait="1 second")

    async def go():
        task = asyncio.create_task(process_message("add a page", session_id=sess["id"], queue=True))
        await until(lambda: sess.get("_queue_paused"))
        assert waiting(sess) == ["add a page"] and len(rapr.calls("codex")) == mq.MAX_LIMIT_TRIES
        rapr.reply("codex", "Fixed.")
        mq.resume(sess)
        return await task
    assert asyncio.run(go()) == "Fixed."


def test_switching_to_another_ai_goes_on_at_once(rapr):
    from helm.ai_runner.core import process_message
    sess = rapr.session("codex")
    out_of_usage(rapr)
    rapr.reply("gemini", "Gemini fixed it.")

    async def go():
        task = asyncio.create_task(process_message("add a page", session_id=sess["id"], queue=True))
        await until(lambda: sess.get("_queue_until"))
        assert await ai_switch.switch(sess, "gemini")
        return await task
    assert "Gemini fixed it." in asyncio.run(go())
    assert "add a page" in rapr.prompt(rapr.calls("gemini")[0])


def test_deleting_the_waiting_message_ends_the_wait(rapr):
    from helm.ai_runner.core import process_message
    sess = rapr.session("codex")
    out_of_usage(rapr)

    async def go():
        task = asyncio.create_task(process_message("add a page", session_id=sess["id"], queue=True))
        await until(lambda: sess.get("_queue_until"))
        mq.take(sess, mq.payload(sess)["items"][0]["id"])
        await task
        rapr.reply("codex", "Hello.")
        return await process_message("hi", session_id=sess["id"], queue=True)
    assert asyncio.run(go()) == "Hello."


def test_agents_and_schedules_dont_wait(rapr):
    sess = rapr.session("codex")
    out_of_usage(rapr)
    assert "usage limit" in rapr.send("add a page", sess, source="agent")
    assert waiting(sess) == [] and not sess.get("_queue_until")


def test_claude_out_of_usage(rapr):
    from helm.ai_runner.core import process_message
    sess = rapr.session("claude")
    rapr.claude_reply("You've hit your limit · resets in 2 hours", is_error=True)

    async def go():
        task = asyncio.create_task(process_message("add a page", session_id=sess["id"], queue=True))
        await until(lambda: sess.get("_queue_until"))
        mq.clear(sess)
        await task
    asyncio.run(go())
    assert len(rapr.calls("claude")) == 1
