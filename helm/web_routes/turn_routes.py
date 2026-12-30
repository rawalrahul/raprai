"""helm/web_routes/turn_routes.py — a session's waiting messages, and what each message changed."""

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse

import helm.message_queue as mq
import helm.state as _st
import helm.turn_changes as tc
from helm.broadcast import push_state
from helm.config import logger

router = APIRouter()

_NO_SESSION = "That session is closed."
_ALREADY_RAN = "That message has already been sent."
_NO_TURN = "RAPR no longer has these changes (it keeps the latest ones, until it restarts)."


def _error(message: str, status: int) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


@router.delete("/sessions/{sid}/queue/{item_id}")
async def remove_queued(sid: str, item_id: str):
    """Take a waiting message out of the queue. Returns its text, for editing."""
    sess = _st.sessions.get(sid)
    if not sess:
        return _error(_NO_SESSION, 404)
    item = mq.take(sess, item_id)
    if not item:
        return _error(_ALREADY_RAN, 409)
    await push_state()
    return {"text": item["text"]}


@router.post("/sessions/{sid}/queue/{item_id}/now")
async def send_queued_now(sid: str, item_id: str):
    """Stop the running task and send this message next."""
    sess = _st.sessions.get(sid)
    if not sess:
        return _error(_NO_SESSION, 404)
    if not mq.send_now(sess, item_id):
        return _error(_ALREADY_RAN, 409)
    await push_state()
    return {"ok": True}


@router.post("/sessions/{sid}/queue/resume")
async def resume_queue(sid: str):
    sess = _st.sessions.get(sid)
    if not sess:
        return _error(_NO_SESSION, 404)
    mq.resume(sess)
    await push_state()
    return {"ok": True}


def _turn(sid: str, turn_id: str):
    sess = _st.sessions.get(sid)
    return sess, (tc.find(sess, turn_id) if sess else None)


@router.get("/sessions/{sid}/changes/{turn_id}")
async def turn_files(sid: str, turn_id: str):
    _, turn = _turn(sid, turn_id)
    if not turn:
        return _error(_NO_TURN, 404)
    return {**tc.summary(turn), "files": turn["files"]}


@router.get("/sessions/{sid}/changes/{turn_id}/file")
async def turn_file_diff(sid: str, turn_id: str, path: str):
    _, turn = _turn(sid, turn_id)
    if not turn:
        return _error(_NO_TURN, 404)
    try:
        return await asyncio.to_thread(tc.file_diff, turn, path)
    except KeyError:
        return _error("That file isn't part of these changes.", 404)
    except Exception as exc:
        logger.warning("Couldn't read the diff of %s: %s", path, exc)
        return _error("Couldn't read this file's changes.", 500)


async def _set_undone(sid: str, turn_id: str, undone: bool):
    sess, turn = _turn(sid, turn_id)
    if not turn:
        return _error(_NO_TURN, 404)
    try:
        await tc.set_undone(sess, turn, undone)
    except tc.CantUndo as exc:
        return _error(str(exc), 409)
    except Exception as exc:
        logger.warning("Undo of turn %s failed: %s", turn_id, exc, exc_info=True)
        return _error(f"That didn't work: {exc}", 500)
    return tc.summary(turn)


@router.post("/sessions/{sid}/changes/{turn_id}/undo")
async def undo_turn(sid: str, turn_id: str):
    return await _set_undone(sid, turn_id, True)


@router.post("/sessions/{sid}/changes/{turn_id}/redo")
async def redo_turn(sid: str, turn_id: str):
    return await _set_undone(sid, turn_id, False)
