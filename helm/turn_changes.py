"""
helm/turn_changes.py — What an AI changed in your project, message by message.

Before and after each message to an AI, RAPR takes a snapshot of the project as
a git tree. Comparing the two gives exactly what that message changed (new files
included, your own earlier uncommitted work left out), and lets you undo it.

A snapshot uses a throwaway copy of git's index, so your staged files, branches
and commits are never touched; git clears the snapshots away by itself later.
Only for projects in a git repo. TURN_REVIEW=0 turns it off.

Undo only puts back files that still look the way the AI left them. If one has
been edited since, nothing is changed and you're told which.
"""

import asyncio
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import helm.state as _st
from helm.config import logger
from helm.subprocess_utils import hidden_kwargs

KEEP = 30                                 # turns remembered per session
MAX_NEW_BYTES = 100 * 1024 * 1024         # untracked files bigger than this in total: no snapshot
MAX_NEW_FILES = 20_000
MAX_DIFF_BYTES = 200_000                  # of one file's diff sent to the browser
_TIMEOUT = 20
_DIFF = ("--no-renames", "--no-ext-diff", "--ignore-submodules=all")

_skip: set[str] = set()                   # projects too big to snapshot (until RAPR restarts)


class CantUndo(Exception):
    """Undoing would lose something; the message says what."""


def _git(top: str, *args: str, index: str | None = None, stdin: bytes | None = None) -> bytes:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    if index:
        env["GIT_INDEX_FILE"] = index
    r = subprocess.run(["git", "-c", "core.quotePath=false", "-c", "core.safecrlf=false",
                        "-c", "advice.addEmbeddedRepo=false", *args],
                       cwd=top, env=env, input=stdin if stdin is not None else b"",
                       capture_output=True, timeout=_TIMEOUT, **hidden_kwargs())
    if r.returncode != 0:
        raise RuntimeError(f"git {args[0]}: {r.stderr.decode(errors='replace').strip()[:300]}")
    return r.stdout


def _path(raw: bytes) -> str:
    return raw.decode("utf-8", "surrogateescape")


def _paths(raw: bytes) -> list[str]:
    return [_path(p) for p in raw.split(b"\0") if p]


def repo_top(cwd: str) -> str | None:
    """The project's top folder, or None when it isn't in a git repo."""
    try:
        return _path(_git(cwd, "rev-parse", "--show-toplevel")).rstrip("\r\n") or None
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return None


def _too_big(top: str) -> bool:
    new = _paths(_git(top, "ls-files", "--others", "--exclude-standard", "-z"))
    if len(new) > MAX_NEW_FILES:
        return True
    total = 0
    for name in new:
        try:
            total += os.lstat(os.path.join(top, name)).st_size
        except OSError:
            continue
        if total > MAX_NEW_BYTES:
            return True
    return False


def _ignored(top: str) -> list[str]:
    """Files and folders git ignores ("node_modules/", ".env")."""
    return _paths(_git(top, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z"))


def snapshot(top: str) -> str:
    """The project's files as they are now, as a git tree id."""
    with tempfile.TemporaryDirectory(prefix="rapr-index-") as tmp:
        index = os.path.join(tmp, "index")
        real = Path(top, _path(_git(top, "rev-parse", "--git-path", "index")).rstrip("\r\n"))
        if real.is_file():
            shutil.copy2(real, index)        # so git only reads the files that changed; its date matters to git
        _git(top, "add", "-A", index=index)
        return _git(top, "write-tree", index=index).decode().strip()


def changed_files(top: str, before: str, after: str) -> list[dict]:
    """[{path, status: added|modified|deleted, added, removed, binary}]"""
    kinds = {"A": "added", "D": "deleted"}
    raw = _git(top, "diff", "--name-status", *_DIFF, "-z", before, after).split(b"\0")
    status = {_path(raw[i + 1]): kinds.get(raw[i].decode(), "modified") for i in range(0, len(raw) - 1, 2)}
    out = []
    for row in _git(top, "diff", "--numstat", *_DIFF, "-z", before, after).split(b"\0"):
        if not row:
            continue
        added, removed, name = row.split(b"\t", 2)
        binary = added == b"-"
        path = _path(name)
        out.append({"path": path, "status": status.get(path, "modified"), "binary": binary,
                    "added": 0 if binary else int(added), "removed": 0 if binary else int(removed)})
    return out


def file_diff(turn: dict, path: str) -> dict:
    if path not in {f["path"] for f in turn["files"]}:
        raise KeyError(path)
    raw = _git(turn["top"], "--literal-pathspecs", "diff", *_DIFF, "--no-color",
               turn["before"], turn["after"], "--", path)
    return {"diff": raw[:MAX_DIFF_BYTES].decode("utf-8", "replace"), "cut": len(raw) > MAX_DIFF_BYTES}


def _put_back(top: str, frm: str, to: str, paths: list[str]) -> None:
    """Turn `paths` from how tree `frm` has them into how tree `to` has them."""
    now = snapshot(top)
    edited = sorted(set(_paths(_git(top, "diff", "--name-only", *_DIFF, "-z", frm, now)))
                    & set(paths))
    had = set(_paths(_git(top, "ls-tree", "-r", "-z", "--name-only", "--full-tree", frm)))
    edited += [p for p in paths if p not in had and p not in edited and os.path.lexists(os.path.join(top, p))]
    if edited:
        more = f" and {len(edited) - 5} more" if len(edited) > 5 else ""
        raise CantUndo("Changed again since, so nothing was touched: " + ", ".join(edited[:5]) + more)
    wanted = set(_paths(_git(top, "ls-tree", "-r", "-z", "--name-only", "--full-tree", to)))
    for name in paths:
        if name in wanted:
            continue
        target = Path(top, name)
        target.unlink(missing_ok=True)
        for parent in target.parents:        # git doesn't keep empty folders, so neither do we
            if parent == Path(top):
                break
            try:
                parent.rmdir()
            except OSError:
                break
    restore = [p for p in paths if p in wanted]
    if restore:
        with tempfile.TemporaryDirectory(prefix="rapr-index-") as tmp:
            index = os.path.join(tmp, "index")
            _git(top, "read-tree", to, index=index)
            _git(top, "checkout-index", "-f", "-z", "--stdin", index=index,
                 stdin=b"\0".join(os.fsencode(p) for p in restore) + b"\0")


def _really_changed(turn: dict, files: list[dict]) -> list[dict]:
    """Leave out files that only look added or deleted because .gitignore changed: they
    were there all along, and undoing must not delete them."""
    files_before = {p for p in turn["ignored"] if not p.endswith("/")}
    folders_before = tuple(p for p in turn["ignored"] if p.endswith("/"))
    out = []
    for f in files:
        if f["status"] == "added" and (f["path"] in files_before or f["path"].startswith(folders_before)):
            continue
        if f["status"] == "deleted" and os.path.lexists(os.path.join(turn["top"], f["path"])):
            continue
        out.append(f)
    return out


# ---------------------------------------------------------------------------
# Around a message (called from ai_runner/core.py)
# ---------------------------------------------------------------------------

def enabled() -> bool:
    return os.environ.get("TURN_REVIEW", "1") != "0"


def others_working(sess: dict, top: str) -> list[str]:
    """Other sessions whose AI is working in the same project right now."""
    return [s["name"] for s in list(_st.sessions.values())
            if s is not sess and s.get("busy") and s.get("ai") and repo_top(s["cwd"]) == top]


async def begin(sess: dict, text: str, source: str) -> dict | None:
    """Snapshot the project before an AI works on it. None: nothing to compare later."""
    sess.pop("_turn", None)
    if not enabled() or not sess.get("ai") or sess.get("read_only") or source == "agent":
        return None

    def _begin():
        top = repo_top(sess["cwd"])
        if not top or top in _skip:
            return None
        if _too_big(top):
            _skip.add(top)
            logger.info("turn changes: %s has too many new files to snapshot", top)
            return None
        try:
            return {"id": uuid.uuid4().hex[:8], "top": top, "before": snapshot(top), "ignored": _ignored(top),
                    "prompt": text[:200], "undone": False, "shared": others_working(sess, top)}
        except subprocess.TimeoutExpired:
            _skip.add(top)                  # don't hold up every message
            raise
    try:
        turn = await asyncio.to_thread(_begin)
    except Exception as exc:
        logger.info("turn changes: no snapshot of %s: %s", sess.get("cwd"), exc)
        return None
    sess["_turn"] = turn                    # file_tracker leaves the summary to us
    return turn


async def finish(sess: dict, turn: dict | None, source: str) -> None:
    """Compare with the project now, and show the result in the chat."""
    sess.pop("_turn", None)
    if not turn:
        return

    def _finish():
        turn["after"] = snapshot(turn["top"])
        turn["files"] = ([] if turn["after"] == turn["before"]
                         else _really_changed(turn, changed_files(turn["top"], turn["before"], turn["after"])))
        del turn["ignored"]
        turn["shared"] = sorted({*turn["shared"], *others_working(sess, turn["top"])})
    try:
        await asyncio.to_thread(_finish)
    except Exception as exc:
        logger.info("turn changes: couldn't compare %s: %s", turn["top"], exc)
        return
    if not turn["files"]:
        return
    turn["ts"] = time.time()
    turns = sess.setdefault("_turns", [])
    turns.append(turn)
    del turns[:-KEEP]
    from helm.broadcast import push_message
    info = summary(turn)
    n = len(turn["files"])
    await push_message("system", f"📝 {n} file{'s' if n != 1 else ''} changed "
                                 f"(+{info['added']} −{info['removed']})",
                       source=source, session_id=sess["id"], extra={"changes": info})


def summary(turn: dict) -> dict:
    return {"turn": turn["id"], "prompt": turn["prompt"], "undone": turn["undone"], "shared": turn["shared"],
            "count": len(turn["files"]),
            "names": [f["path"] for f in turn["files"][:3]],
            "added": sum(f["added"] for f in turn["files"]),
            "removed": sum(f["removed"] for f in turn["files"])}


def find(sess: dict, turn_id: str) -> dict | None:
    return next((t for t in sess.get("_turns") or [] if t["id"] == turn_id), None)


async def set_undone(sess: dict, turn: dict, undone: bool) -> None:
    """Undo a message's changes, or put them back. Raises CantUndo when that isn't safe."""
    if turn["undone"] == undone:
        return
    lock = sess.get("_lock") or asyncio.Lock()
    if lock.locked():
        raise CantUndo(f"{sess['name']} is still working. Wait for it to finish, or stop it first.")
    async with lock:                        # nothing runs in this session meanwhile
        busy = await asyncio.to_thread(others_working, sess, turn["top"])
        if busy:
            raise CantUndo(f"{', '.join(busy)} is working in this project. Wait for it to finish first.")
        frm, to = (turn["after"], turn["before"]) if undone else (turn["before"], turn["after"])
        await asyncio.to_thread(_put_back, turn["top"], frm, to, [f["path"] for f in turn["files"]])
        turn["undone"] = undone
    for msg in _st.chat_history:            # a reloaded page shows the right button
        if (msg.get("changes") or {}).get("turn") == turn["id"]:
            msg["changes"]["undone"] = undone
    from helm import message_queue
    from helm.broadcast import broadcast
    await broadcast({"type": "turn_changes", "session_id": sess["id"], "changes": summary(turn)})
    message_queue.drain_soon(sess)          # a message sent during the undo
