"""
helm/ai_switch.py — Change a chat's AI and keep the conversation.

Each AI keeps its own memory: Claude its Claude Code conversation, Ollama its
messages, and the command-line AIs get the recent exchanges in front of every
message (ai_runner/cli_runner.py). RAPR notes who answered what, so an AI that
comes in later, or comes back, first gets the exchanges it wasn't there for.
"""

import asyncio
import re

import helm.state as _st
from helm.config import logger

CATCH_UP_CHARS = 16000


def identity(sess: dict) -> dict:
    """The fields that say which AI a session is, for putting them back."""
    return {k: sess.get(k) for k in ("ai", "name", "emoji", "color", "model")}


def become(sess: dict, ai: str | None) -> None:
    """Make this session a session of another AI, with that AI's own model."""
    from helm.session_mgr import ai_look, default_model
    old_label = ai_look(sess.get("ai"))[1]
    ai, label, emoji, color = ai_look(ai)
    if ai == sess.get("ai"):
        return
    numbered = re.fullmatch(re.escape(old_label) + r"( #\d+)", sess["name"])
    if numbered:                              # keep a name you chose yourself
        sess["name"] = label + numbered[1]
    sess.update(ai=ai, emoji=emoji, color=color, model=default_model(ai) if ai else None)
    if not sess.get("_integration_history"):
        sess["_integration_history"] = _from_log(sess)


def _from_log(sess: dict) -> list[dict]:
    """The exchanges a session was reopened with."""
    out: list[dict] = []
    for m in sess.get("history") or []:
        if m.get("role") == "user":
            out.append({"q": str(m.get("content") or ""), "a": "", "ai": None})
        elif m.get("role") == "assistant" and out:
            out[-1].update(a=str(m.get("content") or ""), ai=m.get("ai"))
    return [_trimmed(h) for h in out if h["a"]][-_keep():]


def _keep() -> int:
    from helm.ai_runner.cli_runner import HISTORY_KEEP
    return HISTORY_KEEP


def _trimmed(h: dict) -> dict:
    from helm.ai_runner.cli_runner import HISTORY_A_CHARS, HISTORY_Q_CHARS
    return {**h, "q": h["q"][:HISTORY_Q_CHARS], "a": h["a"][:HISTORY_A_CHARS]}


def remember(sess: dict, ai: str | None, q: str, a: str) -> None:
    """Note an exchange, and who answered it."""
    from helm.ai_runner.core import _is_failure
    if not ai or ai == "shell" or not a or a == "(stopped)" or _is_failure(a):
        return
    hist = sess.setdefault("_integration_history", [])
    hist.append(_trimmed({"q": q, "a": a, "ai": ai}))
    del hist[:-_keep()]


def forget(sess: dict) -> None:
    """Clear chat: no AI gets any of the conversation back."""
    sess["claude_msgs"] = []
    sess["ollama_messages"] = None
    sess["_integration_history"] = []
    sess["history"] = []


def catch_up(sess: dict, ai: str | None) -> str:
    """What was said with other AIs since `ai` last answered here, to put in front of its message."""
    from helm.ai_runner.cli_runner import history_block
    if not ai or (ai in _st.integrations and ai != "ollama"):
        return ""                             # these always get the recent conversation
    missed: list[dict] = []
    for h in reversed(sess.get("_integration_history") or []):
        if h.get("ai") == ai:
            break
        missed.insert(0, h)
    return history_block(missed, CATCH_UP_CHARS)


async def leave(sess: dict) -> None:
    """Close the ACP agent of the AI you're leaving, if it was one."""
    client = sess.pop("_acp_client", None)
    if client is not None:
        try:
            await client.close()
        except Exception:
            logger.debug("Couldn't close the ACP agent of %s", sess["id"], exc_info=True)


async def switch(sess: dict, ai: str, source: str = "web") -> bool:
    """You chose another AI for this chat."""
    from helm import message_queue
    from helm.broadcast import push_message, push_state
    from helm.session_mgr import ai_look
    target, label, emoji, _ = ai_look(ai)
    if target is None and ai not in ("", "shell"):
        await push_message("system", f"❌ {ai} isn't set up.", source=source, session_id=sess["id"])
        return False
    if target == sess.get("ai"):
        return True
    lock = sess.get("_lock")
    if lock is not None and lock.locked():
        await push_message("system", f"⏳ {sess['name']} is still working. Stop it or wait for it to finish, "
                                     f"then switch to {label}.", source=source, session_id=sess["id"])
        return False
    await leave(sess)
    become(sess, target)
    if target is None and not sess["terminal"].is_alive():
        await asyncio.to_thread(sess["terminal"].launch, sess["cwd"])
    if target and sess["_integration_history"]:
        note = f"Switched to {emoji} {label}. It gets your recent conversation with your next message."
    else:
        note = f"Switched to {emoji} {label}."
    if sess.get("_queue_until"):              # only the other AI was out of usage
        message_queue.resume(sess)
    await push_message("system", note, source=source, session_id=sess["id"])
    await push_state()
    return True
