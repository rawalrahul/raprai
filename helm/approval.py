"""
helm/approval.py — Approval queue for destructive & sensitive actions.

When an AI or pipeline step wants to perform a destructive action
(delete files, modify system settings, etc.), Helm creates an approval
request visible in both the Web UI and Telegram.

The user can approve or deny from either interface.
"""

import asyncio
import re
import time
import uuid

import helm.state as _st
from helm.config import logger


# ── Destructive pattern detection ─────────────────────────────────────────

_DESTRUCTIVE_KEYWORDS = re.compile(
    r'\b(?:delete|remove|rm\b|rmdir|unlink|shutil\.rmtree|os\.remove|'
    r'drop\s+table|truncate|destroy|wipe|erase|purge|overwrite\s+all|'
    r'format\s+disk|clean\s+all)\b',
    re.IGNORECASE,
)


def looks_destructive(text: str) -> bool:
    """Return True if text suggests destructive file/data operations."""
    return bool(_DESTRUCTIVE_KEYWORDS.search(text))


# ── Approval request lifecycle ────────────────────────────────────────────

def create_request(
    session_id: str,
    action: str,
    description: str,
    details: list[str] | None = None,
    pipeline_id: str | None = None,
    step_id: str | None = None,
) -> dict:
    """Create a new pending approval request."""
    req_id = f"appr-{uuid.uuid4().hex[:8]}"
    req = {
        "id": req_id,
        "session_id": session_id,
        "pipeline_id": pipeline_id,
        "step_id": step_id,
        "action": action,
        "description": description,
        "details": details or [],
        "status": "pending",
        "created_at": time.time(),
        "resolved_at": None,
        "resolved_by": None,
        "_event": asyncio.Event(),
    }
    _st.approval_queue[req_id] = req
    logger.info("Approval request created: %s — %s", req_id, description)

    # Your own rules can decide without asking (deny / allow); "ask" is the default.
    from helm import approval_rules, audit
    rule = approval_rules.evaluate(f"{description} {' '.join(req['details'])}")
    if rule and rule["action"] in ("deny", "allow"):
        req["status"] = "denied" if rule["action"] == "deny" else "approved"
        req["resolved_at"] = time.time()
        req["resolved_by"] = f"rule:{rule['id']}"
        req["_event"].set()
        audit.record("rule_applied", id=req_id, action=req["status"], description=description,
                     rule=rule["id"], session_id=session_id)
        logger.info("Approval %s decided by rule %s: %s", req_id, rule["id"], req["status"])
        return req

    audit.record("approval_requested", id=req_id, action=action, description=description,
                 session_id=session_id)
    return req


def resolve(req_id: str, status: str, source: str = "web") -> bool:
    """Resolve an approval: status = 'approved' | 'denied'. Returns True on success."""
    req = _st.approval_queue.get(req_id)
    if not req or req["status"] != "pending":
        return False
    req["status"] = status
    req["resolved_at"] = time.time()
    req["resolved_by"] = source
    req["_event"].set()
    logger.info("Approval %s %s (via %s)", req_id, status, source)
    from helm import audit
    audit.record("approval_resolved", id=req_id, action=status, description=req.get("description"),
                 source=source, session_id=req.get("session_id"))
    _announce(req)
    return True


def withdraw(req_id: str, why: str = "") -> bool:
    """Take back a request nobody needs to answer any more (an AI answered it some other way,
    e.g. in its own terminal). Logged and announced like a decision, so every screen drops it."""
    req = _st.approval_queue.get(req_id)
    if not req or req["status"] != "pending":
        return False
    req["status"] = "withdrawn"
    req["resolved_at"] = time.time()
    req["resolved_by"] = "system"
    req["_event"].set()
    logger.info("Approval %s withdrawn%s", req_id, f" ({why})" if why else "")
    from helm import audit
    audit.record("approval_resolved", id=req_id, action="withdrawn", description=req.get("description"),
                 source="system", reason=why, session_id=req.get("session_id"))
    _announce(req)
    return True


def _announce(req: dict) -> None:
    """Tell the web UI a request was decided, whichever channel decided it (web, Telegram,
    WhatsApp/Discord/Slack /approve). Callers don't broadcast it themselves."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return   # no event loop (e.g. a sync test): nobody to tell
    task = loop.create_task(broadcast_resolution(req))
    _announcing.add(task)
    task.add_done_callback(_announcing.discard)


_announcing: set = set()   # keeps announcement tasks alive until they finish


async def wait(req_id: str, timeout: float = 300.0) -> str:
    """Block until the request is resolved. Returns 'approved', 'denied', or 'timeout'."""
    req = _st.approval_queue.get(req_id)
    if not req:
        return "denied"
    try:
        await asyncio.wait_for(req["_event"].wait(), timeout=timeout)
    except asyncio.TimeoutError:
        if req["status"] != "pending":   # resolved just as the wait ran out
            return req["status"]
        req["status"] = "timeout"
        req["resolved_at"] = time.time()
        req["resolved_by"] = "system"
        logger.warning("Approval %s timed out after %.0fs", req_id, timeout)
        # Logged and announced like any other outcome: the audit log covers every
        # decision, and the banner / Needs-you list must drop the expired request.
        from helm import audit
        audit.record("approval_resolved", id=req_id, action="timeout", description=req.get("description"),
                     source="system", session_id=req.get("session_id"))
        _announce(req)
        return "timeout"
    return req["status"]


def payload(req: dict) -> dict:
    """Serialisable version (strips internal asyncio.Event)."""
    return {k: v for k, v in req.items() if not k.startswith("_")}


def pending() -> list[dict]:
    """All currently pending requests (serialisable)."""
    return [
        payload(r) for r in _st.approval_queue.values()
        if r["status"] == "pending"
    ]


def cleanup(max_age: float = 3600.0) -> int:
    """Remove resolved requests older than max_age seconds. Returns count removed."""
    now = time.time()
    expired = [
        rid for rid, r in _st.approval_queue.items()
        if r["status"] != "pending" and (now - r.get("resolved_at", now)) > max_age
    ]
    for rid in expired:
        del _st.approval_queue[rid]
    return len(expired)


# ── Broadcast helpers ─────────────────────────────────────────────────────

async def broadcast_approval(req: dict):
    """Send an approval request to both Web UI (WebSocket) and Telegram."""
    from helm.broadcast import broadcast
    if req.get("status") != "pending":
        return  # decided by one of your rules; nothing to ask

    await broadcast({
        "type": "approval_request",
        "approval": payload(req),
    })

    # Send to Telegram with inline keyboard
    try:
        await _send_approval_to_telegram(req)
    except Exception as exc:
        logger.debug("Could not send approval to Telegram: %s", exc)

    # ... and to your phone (Web Push), if you've turned on phone notifications
    try:
        from helm import push
        await asyncio.to_thread(push.notify_approval, req["description"][:160], req["id"])
    except Exception as exc:
        logger.debug("Could not send approval to phones: %s", exc)

    # ... and to WhatsApp, as text commands (when it's linked and connected)
    try:
        from helm.whatsapp_bridge import notify_approval
        await notify_approval(req)
    except Exception as exc:
        logger.debug("Could not send approval to WhatsApp: %s", exc)


async def broadcast_resolution(req: dict):
    """Notify the web UI that an approval was resolved. resolve() and wait() call this."""
    from helm.broadcast import broadcast

    try:
        await broadcast({
            "type": "approval_resolved",
            "approval": payload(req),
        })
    except Exception as exc:
        logger.debug("Couldn't announce approval %s: %s", req.get("id"), exc)


async def _send_approval_to_telegram(req: dict):
    """Send an approval request to Telegram with Approve/Deny inline buttons."""
    if not _st.telegram_app or not _st.telegram_chat_id:
        return

    try:
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    except ImportError:
        return

    req_id = req["id"]
    action_icon = {
        "pipeline_step": "🔧",
        "file_delete": "🗑️",
        "destructive_command": "⚠️",
        "outward_action": "📤",
        "terminal_permission": "🖥️",
    }.get(req["action"], "❓")

    text = (
        f"{action_icon} **Approval Required**\n\n"
        f"{req['description']}\n"
    )
    if req.get("details"):
        details_text = "\n".join(f"  • {d[:100]}" for d in req["details"][:5])
        text += f"\n{details_text}\n"

    text += "\nApprove or deny this action:"

    from helm.kelvin_stickers import send_kelvin_sticker
    await send_kelvin_sticker("approval")  # no-op unless the user opted in

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Approve", callback_data=f"appr:approve:{req_id}"),
            InlineKeyboardButton("❌ Deny", callback_data=f"appr:deny:{req_id}"),
        ],
    ])

    await _st.telegram_app.bot.send_message(
        chat_id=_st.telegram_chat_id,
        text=text,
        parse_mode="Markdown",
        reply_markup=keyboard,
    )
