"""A message sent while the AI is working waits its turn instead of being thrown away
(helm/message_queue.py). Before, the web UI emptied the message box and RAPR answered
"already processing a task. Please wait." """
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest  # noqa: E402

from helm import message_queue as mq  # noqa: E402


@pytest.fixture
def slow_ai(rapr, monkeypatch):
    """Codex, but each run waits until the test lets it finish. Records what ran."""
    import helm.ai_runner.core as core
    ran, gates = [], {}

    async def run(ai, sess, text, *a, **kw):
        ran.append(text)
        gate = gates.setdefault(text, asyncio.Event())
        await gate.wait()
        return "(codex exited 1)" if text.startswith("fail") else f"did {text}"
    monkeypatch.setattr(core, "_run_single_ai", run)

    class Slow:
        sess = rapr.session("codex")

        def send(self, text, **kw):
            kw.setdefault("queue", True)
            return asyncio.create_task(core.process_message(text, session_id=self.sess["id"], **kw))

        def finish(self, text):
            gates.setdefault(text, asyncio.Event()).set()

        async def until(self, check):
            async with asyncio.timeout(10):
                while not check():
                    await asyncio.sleep(0.01)

        def waiting(self):
            return [i["text"] for i in mq.payload(self.sess)["items"]]
    s = Slow()
    s.ran = ran
    return s


def test_messages_wait_and_run_in_order(slow_ai, rapr):
    async def go():
        tasks = [slow_ai.send("one")]
        await slow_ai.until(lambda: slow_ai.ran == ["one"])
        tasks += [slow_ai.send("two"), slow_ai.send("three")]
        await slow_ai.until(lambda: slow_ai.waiting() == ["two", "three"])
        assert slow_ai.ran == ["one"]
        for t in ("one", "two", "three"):
            slow_ai.finish(t)
        return await asyncio.gather(*tasks)
    # Each sender gets the reply to their own message (Telegram and WhatsApp rely on it).
    assert asyncio.run(go()) == ["did one", "did two", "did three"]
    assert [c for r, c in rapr.messages("user")] == ["one", "two", "three"]
    assert slow_ai.waiting() == []


def test_a_message_sent_between_two_queued_ones_doesnt_jump_ahead(slow_ai):
    async def go():
        tasks = [slow_ai.send("one")]
        await slow_ai.until(lambda: slow_ai.ran == ["one"])
        tasks.append(slow_ai.send("two"))
        await slow_ai.until(lambda: slow_ai.waiting() == ["two"])
        slow_ai.finish("one")
        await tasks[0]
        tasks.append(slow_ai.send("three"))
        slow_ai.finish("two")
        slow_ai.finish("three")
        await asyncio.gather(*tasks)
    asyncio.run(go())
    assert slow_ai.ran == ["one", "two", "three"]


def test_stopping_puts_the_queue_on_hold_and_a_new_message_carries_on(slow_ai):
    from helm.ai_runner import kill_session_proc

    async def go():
        first = slow_ai.send("one")
        await slow_ai.until(lambda: slow_ai.ran == ["one"])
        second = slow_ai.send("two")
        await slow_ai.until(lambda: slow_ai.waiting() == ["two"])
        kill_session_proc(slow_ai.sess)                 # what Stop does
        slow_ai.finish("one")
        await first
        await asyncio.sleep(0.05)
        assert slow_ai.ran == ["one"] and mq.payload(slow_ai.sess)["paused"]
        slow_ai.finish("new")
        slow_ai.finish("two")
        assert await slow_ai.send("new") == "did new"
        assert await second == "did two"
    asyncio.run(go())
    assert slow_ai.ran == ["one", "new", "two"]


def test_a_command_while_on_hold_doesnt_block_the_session(slow_ai):
    """/model answers without running the AI, so it must leave the hold as it was."""
    async def go():
        first = slow_ai.send("one")
        await slow_ai.until(lambda: slow_ai.ran == ["one"])
        second = slow_ai.send("two")
        await slow_ai.until(lambda: slow_ai.waiting() == ["two"])
        mq.pause(slow_ai.sess)
        slow_ai.finish("one")
        await first
        await asyncio.wait_for(slow_ai.send("/model default"), 5)
        assert mq.payload(slow_ai.sess)["paused"]
        slow_ai.finish("two")
        mq.resume(slow_ai.sess)
        assert await asyncio.wait_for(second, 5) == "did two"
    asyncio.run(go())


def test_a_failed_run_puts_the_queue_on_hold(slow_ai):
    async def go():
        first = slow_ai.send("fail one")
        await slow_ai.until(lambda: slow_ai.ran == ["fail one"])
        second = slow_ai.send("two")
        await slow_ai.until(lambda: slow_ai.waiting() == ["two"])
        slow_ai.finish("fail one")
        await first
        await asyncio.sleep(0.05)
        assert slow_ai.waiting() == ["two"] and mq.payload(slow_ai.sess)["paused"]
        slow_ai.finish("two")
        mq.resume(slow_ai.sess)
        assert await second == "did two"
    asyncio.run(go())


def test_remove_and_close_answer_whoever_was_waiting(slow_ai):
    from helm.session_mgr import close_session

    async def go():
        first = slow_ai.send("one")
        await slow_ai.until(lambda: slow_ai.ran == ["one"])
        second, third = slow_ai.send("two"), slow_ai.send("three")
        await slow_ai.until(lambda: slow_ai.waiting() == ["two", "three"])
        item = mq.payload(slow_ai.sess)["items"][0]["id"]
        assert mq.take(slow_ai.sess, item)["text"] == "two"
        assert mq.take(slow_ai.sess, item) is None       # only once
        assert await second == mq.REMOVED
        await close_session(slow_ai.sess)
        assert "closed" in await third
        slow_ai.finish("one")
        await first
    asyncio.run(go())
    assert slow_ai.ran == ["one"]


def test_over_budget_the_queue_is_kept(slow_ai, monkeypatch):
    from helm.session_mgr import record_usage_task

    async def go():
        first = slow_ai.send("one")
        await slow_ai.until(lambda: slow_ai.ran == ["one"])
        second = slow_ai.send("two")
        await slow_ai.until(lambda: slow_ai.waiting() == ["two"])
        monkeypatch.setenv("BUDGET_DAILY_CODEX", "1")
        record_usage_task("codex", 120.0)
        slow_ai.finish("one")
        await first
        await slow_ai.until(lambda: mq.payload(slow_ai.sess)["paused"])
        assert slow_ai.waiting() == ["two"]
        second.cancel()
    asyncio.run(go())


def test_callers_that_need_an_answer_now_are_still_told_to_wait(slow_ai):
    async def go():
        first = slow_ai.send("one")
        await slow_ai.until(lambda: slow_ai.ran == ["one"])
        out = await slow_ai.send("from a schedule", source="schedule", queue=False)
        assert "already processing" in out
        slow_ai.finish("one")
        await first
    asyncio.run(go())


def test_telegram_is_told_its_message_is_queued(slow_ai, monkeypatch):
    told = []

    async def tell(source, text):
        told.append((source, text))
    monkeypatch.setattr(mq, "_tell", tell)

    async def go():
        first = slow_ai.send("one")
        await slow_ai.until(lambda: slow_ai.ran == ["one"])
        second = slow_ai.send("two", source="telegram")
        await slow_ai.until(lambda: told)
        slow_ai.finish("one")
        slow_ai.finish("two")
        await first
        assert await second == "did two"
    asyncio.run(go())
    assert told[0][0] == "telegram" and "queued" in told[0][1]


SLEEPY = '''#!{py}
import os, time
if not os.path.exists("started"):      # the first run hangs
    open("started", "w").close()
    time.sleep(30)
print("finished")
'''


def test_send_now_stops_the_running_ai_for_real(rapr, monkeypatch):
    """With a real process: it's killed, not retried, and the queued message runs."""
    monkeypatch.setenv("AI_MAX_RETRIES", "3")
    import helm.ai_runner.core as core
    monkeypatch.setattr(core, "RETRY_DELAY", 0)
    exe = rapr.fake_dir / "bin" / "codex"
    exe.write_text(SLEEPY.format(py=sys.executable))
    sess = rapr.session("codex")

    async def go():
        first = asyncio.create_task(core.process_message("slow", session_id=sess["id"], queue=True))
        async with asyncio.timeout(20):
            while not (rapr.root / "project" / "started").exists():
                await asyncio.sleep(0.02)
            second = asyncio.create_task(core.process_message("quick", session_id=sess["id"], queue=True))
            while not sess.get("_queue"):
                await asyncio.sleep(0.02)
            assert mq.send_now(sess, sess["_queue"][0]["id"])
            return await asyncio.gather(first, second)
    first, second = asyncio.run(go())
    assert first == "(stopped)"
    assert "finished" in second
    assert not any("Retrying" in c for _, c in rapr.messages("system"))


def test_the_routes(slow_ai):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from helm.web_routes.turn_routes import router
    app = FastAPI()
    app.include_router(router)
    sid = slow_ai.sess["id"]

    async def go():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            first = slow_ai.send("one")
            await slow_ai.until(lambda: slow_ai.ran == ["one"])
            second = slow_ai.send("two")
            await slow_ai.until(lambda: slow_ai.waiting() == ["two"])
            item = mq.payload(slow_ai.sess)["items"][0]["id"]
            assert (await c.delete(f"/sessions/{sid}/queue/{item}")).json() == {"text": "two"}
            assert (await c.delete(f"/sessions/{sid}/queue/{item}")).status_code == 409
            assert (await c.post(f"/sessions/{sid}/queue/{item}/now")).status_code == 409
            assert (await c.post(f"/sessions/{sid}/queue/resume")).status_code == 200
            assert (await c.post("/sessions/nope/queue/resume")).status_code == 404
            await second
            slow_ai.finish("one")
            await first
    asyncio.run(go())
