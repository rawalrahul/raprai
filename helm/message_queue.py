"""
helm/message_queue.py — Messages sent while a session's AI is still working.

They used to be refused ("already processing a task. Please wait.") after the
web UI had already emptied the message box, so what you typed was lost. Now
they wait, in order, and each one runs when the task before it finishes.

The queue goes on hold when you stop the AI or its run fails, so the next
message isn't sent into a task you just called off. Sending a new message (or
Resume) carries on. It lives with the session, in memory only.

A message that ran into the AI's usage limit goes back to the front, and the queue
waits until the limit resets (helm/usage_limit.py), if no other AI can take over.

process_message(..., queue=True) opts in; callers that need an answer now
(pipelines, agents, schedules) keep the old "already processing" reply.
"""

import asyncio
import time
import uuid

import helm.state as _st
from helm.config import logger

MAX_QUEUED = 20
MAX_LIMIT_TRIES = 3        # the same message, sent again after a reset
REMOVED = "🗑️ Removed from the queue."


def _items(sess: dict) -> list:
    return sess.setdefault("_queue", [])


def payload(sess: dict) -> dict:
    """What the web UI shows above the message box."""
    return {"paused": bool(sess.get("_queue_paused")),
            "until": sess.get("_queue_until"),         # unix time: waiting for a usage limit to reset
            "items": [{"id": i["id"], "text": i["text"], "source": i["source"]}
                      for i in sess.get("_queue") or []]}


def should_wait(sess: dict) -> bool:
    """True when a new message has to queue: the AI is working, or older messages go first."""
    lock = sess.get("_lock")
    if lock is not None and lock.locked():
        return True
    return bool(sess.get("_queue_draining") or sess.get("_queue_until")
                or (sess.get("_queue") and not sess.get("_queue_paused")))


async def wait_turn(sess: dict, text: str, source: str) -> str:
    """Queue a message and return its AI's reply once it has run."""
    from helm.broadcast import push_message, push_state
    items = _items(sess)
    if len(items) >= MAX_QUEUED:
        msg = (f"⏳ **{sess['name']}** already has {MAX_QUEUED} messages waiting. "
               f"This one wasn't queued:\n\n{text}")
        await push_message("system", msg, source=source, session_id=sess["id"])
        return msg
    item = _new_item(text, source)
    items.append(item)
    place = len(items)
    drain_soon(sess)          # nothing to do while a task runs: its end calls this again
    await push_state()
    if source != "web":       # the web UI shows the queue itself
        ahead = f"after {place - 1} other{'s' if place > 2 else ''}" if place > 1 else "next"
        until = sess.get("_queue_until")
        why = f"is waiting for its usage limit ({_clock(until)})" if until else "is still working"
        await _tell(source, f"⏳ {sess['name']} {why}. Your message is queued and runs {ahead}.")
    return await item["reply"]


def _new_item(text: str, source: str) -> dict:
    return {"id": uuid.uuid4().hex[:8], "text": text, "source": source,
            "reply": asyncio.get_running_loop().create_future()}


def _clock(at: float) -> str:
    from helm.usage_limit import clock
    return clock(at)


async def hold_for_limit(sess: dict, text: str, source: str) -> str:
    """A message hit the AI's usage limit: run it again after the reset. Returns that run's reply."""
    item = _new_item(text, source)
    await _hold(sess, item)
    return await item["reply"]


async def _hold(sess: dict, item: dict) -> None:
    """Put a message back at the front, until sess["_queue_until"] (set by process_message)."""
    from helm.broadcast import push_message, push_state
    item["tries"] = item.get("tries", 0) + 1
    item["again"] = True
    _items(sess).insert(0, item)
    until = sess.get("_queue_until")
    if item["tries"] >= MAX_LIMIT_TRIES or not until:
        sess["_queue_until"] = None
        pause(sess)
        note = (f"⏳ **{sess['name']}** is still over its usage limit, so your message is on hold. "
                "Press Resume to send it again, or switch to another AI.")
    else:
        _start_timer(sess)
        from helm.ai_runner.core import _auto_switch_enabled
        alone = " and no other AI could take over" if _auto_switch_enabled() else ""
        note = (f"⏳ **{sess['name']}** reached its usage limit{alone}. Your message runs again by itself at "
                f"{_clock(until)}, when the limit has reset (RAPR has to be running). "
                "To go on now, switch this chat to another AI.")
    await push_message("system", note, source=item["source"], session_id=sess["id"])
    await push_state()
    if item["source"] != "web":
        await _tell(item["source"], note.replace("**", ""))


def _start_timer(sess: dict) -> None:
    async def wait(until: float) -> None:
        # Short sleeps against the clock: a long one stands still while the computer sleeps.
        while (left := until - time.time()) > 0:
            await asyncio.sleep(min(30.0, left))
            if sess.get("_queue_until") != until:
                return
        from helm.broadcast import push_state
        sess["_queue_until"] = None
        drain_soon(sess)
        await push_state()
    sess["_queue_timer"] = asyncio.create_task(wait(sess["_queue_until"]))


async def _tell(source: str, text: str) -> None:
    """A note to the chat app a message came from."""
    try:
        if source == "telegram":
            if _st.telegram_app and _st.telegram_chat_id:
                await _st.telegram_app.bot.send_message(chat_id=_st.telegram_chat_id, text=text)
            return
        import helm.groupchat as gc
        send = gc._channel_senders.get(source)
        if send:
            await send({}, text)
    except Exception:
        logger.debug("Couldn't tell %s about the queue", source, exc_info=True)


def _finish(item: dict, reply: str) -> None:
    try:
        if not item["reply"].done():
            item["reply"].set_result(reply)
    except RuntimeError:      # its event loop is gone (RAPR is closing)
        logger.debug("Nobody is waiting for queued message %s any more", item["id"])


def pause(sess: dict) -> None:
    """Put waiting messages on hold (you stopped the AI, or its run failed)."""
    if sess.get("_queue"):
        sess["_queue_paused"] = True


def clear(sess: dict, reason: str = "The session was closed before this message ran.") -> None:
    for item in sess.get("_queue") or []:
        _finish(item, reason)
    sess["_queue"] = []
    sess["_queue_paused"] = False
    sess["_queue_until"] = None


def take(sess: dict, item_id: str) -> dict | None:
    """Remove one waiting message and return it; None when it already ran."""
    for i, item in enumerate(sess.get("_queue") or []):
        if item["id"] == item_id:
            del sess["_queue"][i]
            if not sess["_queue"]:
                sess["_queue_paused"] = False
                sess["_queue_until"] = None
            _finish(item, REMOVED)
            return item
    return None


def resume(sess: dict) -> None:
    sess["_queue_paused"] = False
    sess["_queue_until"] = None
    drain_soon(sess)


def send_now(sess: dict, item_id: str) -> bool:
    """Stop the running task and run this message next."""
    items = sess.get("_queue") or []
    item = next((i for i in items if i["id"] == item_id), None)
    if item is None:
        return False
    items.remove(item)
    items.insert(0, item)
    lock = sess.get("_lock")
    if lock is not None and lock.locked():
        from helm.ai_runner import kill_session_proc
        sess["_queue_send_now"] = True     # this stop is not "call everything off"
        if sess.get("ai"):
            kill_session_proc(sess)
        else:
            sess["terminal"].send_interrupt()
    resume(sess)
    return True


def task_ended(sess: dict, failed: bool) -> None:
    """Called when a session's run ends, after its lock is released."""
    if failed and not sess.get("_queue_send_now"):
        pause(sess)
    sess.pop("_queue_send_now", None)
    drain_soon(sess)


def _can_run(sess: dict) -> bool:
    lock = sess.get("_lock")
    return bool(sess.get("_queue") and not sess.get("_queue_paused") and not sess.get("_queue_until")
                and _st.sessions.get(sess["id"]) is sess and sess["status"] != "stopped"
                and not (lock is not None and lock.locked()))


def drain_soon(sess: dict) -> None:
    if sess.get("_queue_draining") or not _can_run(sess):
        return
    sess["_queue_draining"] = True
    sess["_queue_task"] = asyncio.create_task(_drain(sess))   # kept: tasks can be garbage-collected


async def _drain(sess: dict) -> None:
    from helm.ai_runner.core import process_message
    from helm.broadcast import push_message, push_state
    try:
        while _can_run(sess):
            blocked = _over_budget(sess)
            if blocked:
                pause(sess)
                await push_message("system", f"🚫 **Budget limit reached** — {blocked}\n"
                                             "Your queued messages are on hold.",
                                   source="web", session_id=sess["id"])
                break
            item = sess["_queue"].pop(0)
            try:
                reply = await process_message(item["text"], source=item["source"],
                                              session_id=sess["id"], from_queue=True,
                                              again=bool(item.get("again")))
            except Exception as exc:
                logger.warning("Queued message failed: %s", exc, exc_info=True)
                pause(sess)
                reply = f"⚠️ Error: {exc}"
            if sess.pop("_limit_hit", None):
                await _hold(sess, item)
                continue
            _finish(item, reply)
    finally:
        sess["_queue_draining"] = False
        await push_state()


def _over_budget(sess: dict) -> str:
    if not sess.get("ai"):
        return ""
    from helm.web_routes.usage_routes import check_budget
    budget = check_budget(sess["ai"])
    return "" if budget["allowed"] else str(budget["reason"])
