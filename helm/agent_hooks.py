"""
helm/agent_hooks.py — approve Claude Code and Codex sessions you started yourself.

RAPR already asks before the AIs it starts act in your apps (helm/outward.py).
This module covers the sessions it didn't start: the ones you run in a terminal.
Turned on in Settings → Approvals & audit, it adds hooks to

  - Claude Code: ~/.claude/settings.json (or $CLAUDE_CONFIG_DIR/settings.json)
      PermissionRequest            → RAPR shows the prompt in the app, Telegram,
                                     WhatsApp and your phone; Allow / Deny goes back
      PostToolUse, Stop,
      UserPromptSubmit             → the prompt was answered in the terminal, so
                                     RAPR takes its copy away
  - Codex: ~/.codex/hooks.json (or $CODEX_HOME/hooks.json)
      PermissionRequest            → the same. Codex asks you to trust a new hook
                                     once, from /hooks.

The terminal keeps its own prompt the whole time. Nothing ever waits on RAPR:
with no answer (RAPR closed, nobody answers in time, you're at the computer
with "only when I'm away" on) the hook prints nothing, and the terminal prompt
decides as usual.

The hook is a curl command that reads its address and key from a small curl
config file RAPR writes on every start (hooks_dir()). The settings files never
hold the key or the port, and the command stays the same when RAPR's port
changes. curl ships with Windows 10+, macOS and Linux, so the hook needs no
Python (packaged builds have none to run).

Your approval rules (helm/approval_rules.py) apply as for every other request,
and each decision goes to the audit log.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Awaitable, Callable, Optional

import helm.state as _st
from helm.config import logger

AGENTS = ("claude", "codex")
LABELS = {"claude": "Claude Code", "codex": "Codex"}

# Events whose hook takes a request away once it was answered in the terminal (Claude Code only;
# Codex has no such events yet). PostToolUse withdraws only the request for that call; Stop and
# UserPromptSubmit mean the turn moved on, so every request of the session goes.
CONTINUED_EVENTS = ("PostToolUse", "Stop", "UserPromptSubmit")

# Tools whose permission prompt RAPR can't answer with Allow / Deny: a question to the user.
_NOT_ASKED = frozenset({"AskUserQuestion"})

AWAY_AFTER_SECONDS = 60
MAX_WAIT_SECONDS = 3600


# ── Where things live ────────────────────────────────────────────────────

def hooks_dir() -> Path:
    from helm.paths import user_data_dir
    return user_data_dir() / "agent_hooks"


def claude_settings_path() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"


def codex_hooks_path() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "hooks.json"


def target_path(agent: str) -> Path:
    return claude_settings_path() if agent == "claude" else codex_hooks_path()


def _config_name(agent: str, kind: str) -> str:
    """The curl config file of one hook; its name is also how RAPR knows its own entries."""
    return f"rapr-{agent}-{kind}.curl"


def _endpoint(agent: str, kind: str) -> str:
    return f"/agent-hooks/{agent}/{kind}"


def _kinds(agent: str) -> tuple[str, ...]:
    return ("permission", "continued") if agent == "claude" else ("permission",)


# ── Settings ─────────────────────────────────────────────────────────────

def wait_seconds() -> float:
    """How long a terminal prompt stays open on your phone (Settings → Wait for my answer)."""
    from helm.outward import wait_seconds as outward_wait
    return min(float(MAX_WAIT_SECONDS), outward_wait())


def only_when_away() -> bool:
    return os.environ.get("TERMINAL_APPROVALS_WHEN", "away").strip().lower() != "always"


# ── The key the hooks send ────────────────────────────────────────────────

def _token_path() -> Path:
    return hooks_dir() / "key"


def token() -> str:
    """The key terminal hooks send. Kept on disk (owner-only) so a restart doesn't break them."""
    path = _token_path()
    try:
        text = path.read_text(encoding="utf-8").strip()
        if len(text) >= 32:
            return text
    except OSError:
        pass
    text = secrets.token_urlsafe(32)
    _write_private(path, text)
    return text


def check_token(header: str) -> bool:
    if not header.startswith("Bearer "):
        return False
    try:
        expected = _token_path().read_text(encoding="utf-8").strip()
    except OSError:
        return False
    return len(expected) >= 32 and secrets.compare_digest(header[7:].strip(), expected)


def _write_private(path: Path, text: str) -> None:
    """Write a file only its owner can read, replacing it in one step."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


# ── curl configs and hook commands ────────────────────────────────────────

def _curl_config(port: int, agent: str, kind: str) -> str:
    # The permission hook waits for your answer; the others only report and must never slow a turn.
    max_time = int(wait_seconds()) + 30 if kind == "permission" else 3
    return "\n".join([
        "# Written by RAPR AI on each start: where this terminal hook asks. Safe to delete.",
        f'url = "http://127.0.0.1:{port}{_endpoint(agent, kind)}"',
        'request = "POST"',
        'header = "Content-Type: application/json"',
        f'header = "Authorization: Bearer {token()}"',
        # never through a proxy: the request carries the command and paths the AI asks about
        'noproxy = "*"',
        f"max-time = {max_time}",
        "silent",
        "fail",
        "",
    ])


def write_curl_configs(port: int) -> None:
    for agent in AGENTS:
        for kind in _kinds(agent):
            _write_private(hooks_dir() / _config_name(agent, kind), _curl_config(port, agent, kind))


def remove_curl_configs() -> None:
    for agent in AGENTS:
        for kind in _kinds(agent):
            try:
                (hooks_dir() / _config_name(agent, kind)).unlink()
            except OSError:
                pass


def hook_command(agent: str, kind: str) -> str:
    """The hook's shell command. "|| exit 0": with RAPR closed curl fails, and the AI must
    not show that as a hook error; no output means the terminal decides. The same text works
    in sh, bash and cmd. Forward slashes work everywhere, curl.exe included."""
    curl = "curl.exe" if sys.platform == "win32" else "curl"
    config = str(hooks_dir() / _config_name(agent, kind)).replace("\\", "/")
    return f'{curl} -K "{config}" --data-binary @- || exit 0'


def _hook_timeout(kind: str) -> int:
    return int(wait_seconds()) + 60 if kind == "permission" else 10


# ── Install / remove in the AI's own settings ────────────────────────────

def _is_ours(hook, agent: str, kind: str) -> bool:
    return (isinstance(hook, dict) and isinstance(hook.get("command"), str)
            and _config_name(agent, kind) in hook["command"])


def _set_event(hooks: dict, event: str, agent: str, kind: str, install: bool) -> None:
    """Drop RAPR's entry for one event (and groups left empty), then add it back when installing.
    A value of another shape is the user's: it's left alone and the event skipped."""
    groups = hooks.get(event, [])
    if not isinstance(groups, list):
        return
    kept = []
    for group in groups:
        if isinstance(group, dict) and isinstance(group.get("hooks"), list):
            inner = [h for h in group["hooks"] if not _is_ours(h, agent, kind)]
            if not inner:
                continue
            group = {**group, "hooks": inner}
        kept.append(group)
    if install:
        entry = {"type": "command", "command": hook_command(agent, kind), "timeout": _hook_timeout(kind)}
        group = {"hooks": [entry]}
        if event in ("PermissionRequest", "PostToolUse"):    # Stop and UserPromptSubmit take no matcher
            group = {"matcher": "*", **group}
        kept.append(group)
    if kept:
        hooks[event] = kept
    else:
        hooks.pop(event, None)


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} is not a JSON object")
    return data


def configure(agent: str, install: bool) -> Optional[str]:
    """Add (or remove) RAPR's hooks in the AI's settings, keeping everything else and a backup
    next to the file. Returns None, or what went wrong in words for people."""
    if agent not in AGENTS:
        return f"Unknown AI: {agent}"
    path = target_path(agent)
    try:
        data = _read_json(path)
    except (OSError, ValueError) as exc:
        return f"Couldn't read {path}: {exc}. Fix the file, then try again."
    hooks = data.get("hooks", {})
    if not isinstance(hooks, dict):
        return f'"hooks" in {path} is not a JSON object; RAPR left the file alone.'
    if not path.exists() and not install:
        return None

    before = json.dumps(data, sort_keys=True)
    hooks = dict(hooks)
    _set_event(hooks, "PermissionRequest", agent, "permission", install)
    if agent == "claude":
        for event in CONTINUED_EVENTS:
            _set_event(hooks, event, agent, "continued", install)
    if hooks:
        data["hooks"] = hooks
    else:
        data.pop("hooks", None)
    if json.dumps(data, sort_keys=True) == before:
        return None

    try:
        if path.exists():
            _write_private(path.with_name(path.name + ".rapr.bak"), path.read_text(encoding="utf-8"))
        _write_private(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    except OSError as exc:
        return f"Couldn't write {path}: {exc}"
    logger.info("agent_hooks: %s RAPR's %s hooks in %s", "added" if install else "removed", agent, path)
    return None


def installed(agent: str) -> bool:
    try:
        hooks = _read_json(target_path(agent)).get("hooks", {})
    except (OSError, ValueError):
        return False
    groups = hooks.get("PermissionRequest") if isinstance(hooks, dict) else None
    return isinstance(groups, list) and any(
        isinstance(g, dict) and isinstance(g.get("hooks"), list)
        and any(_is_ours(h, agent, "permission") for h in g["hooks"])
        for g in groups)


def available(agent: str) -> bool:
    """The AI is on this computer: its command or its config folder is."""
    return bool(shutil.which(agent)) or target_path(agent).parent.is_dir()


def status() -> dict:
    return {
        "serving": bool(getattr(_st, "gate_url", "")),
        "curl": bool(shutil.which("curl.exe" if sys.platform == "win32" else "curl")),
        "when": "away" if only_when_away() else "always",
        "agents": [{"id": a, "name": LABELS[a], "installed": installed(a), "available": available(a),
                    "path": str(target_path(a))} for a in AGENTS],
    }


def set_installed(agent: str, install: bool) -> Optional[str]:
    """Turn one AI's terminal approvals on or off, from Settings."""
    if install:
        port = _port()
        if port is None:
            return ("RAPR isn't serving on this computer's own address (127.0.0.1), so a terminal "
                    "hook couldn't reach it.")
        write_curl_configs(port)
    return configure(agent, install)


def _port() -> Optional[int]:
    m = re.search(r":(\d+)$", getattr(_st, "gate_url", "") or "")
    return int(m.group(1)) if m else None


def sync_on_start() -> None:
    """On every start: point installed hooks at this run's port, and refresh their commands
    when RAPR's folder moved. Without a local address the configs go, so the hooks step aside."""
    agents = [a for a in AGENTS if installed(a)]
    if not agents:
        return
    port = _port()
    if port is None:
        remove_curl_configs()
        return
    try:
        write_curl_configs(port)
        for agent in agents:
            err = configure(agent, True)
            if err:
                logger.warning("agent_hooks: %s", err)
    except Exception:
        logger.warning("agent_hooks: couldn't refresh the terminal hooks", exc_info=True)


# ── Is the person at the computer? ───────────────────────────────────────

def idle_seconds() -> Optional[float]:
    """Seconds since the last keyboard or mouse input, or None when this computer can't say
    (a server, Wayland without xprintidle)."""
    try:
        if sys.platform == "win32":
            import ctypes

            class _LastInput(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

            info = _LastInput()
            info.cbSize = ctypes.sizeof(info)
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
                return None
            return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0
        if sys.platform == "darwin":
            out = subprocess.run(["ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True,
                                 text=True, timeout=3).stdout
            m = re.search(r'"HIDIdleTime" = (\d+)', out)
            return int(m.group(1)) / 1e9 if m else None
        if os.environ.get("DISPLAY") and shutil.which("xprintidle"):
            out = subprocess.run(["xprintidle"], capture_output=True, text=True, timeout=3).stdout
            return int(out.strip()) / 1000.0
    except Exception:
        logger.debug("agent_hooks: couldn't read idle time", exc_info=True)
    return None


def at_computer() -> bool:
    idle = idle_seconds()
    return idle is not None and idle < AWAY_AFTER_SECONDS


# ── The requests ─────────────────────────────────────────────────────────

def _fingerprint(tool: str, tool_input) -> str:
    return json.dumps([tool, tool_input], sort_keys=True, default=str)


def _project(cwd: str) -> str:
    return os.path.basename(cwd.rstrip("/\\")) or cwd or "a folder"


def _clip(text: str, limit: int = 300) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + "…"


_TITLES = {"Bash": "run a command", "PowerShell": "run a command", "Edit": "edit a file",
           "MultiEdit": "edit a file", "Write": "write a file", "NotebookEdit": "edit a notebook",
           "WebFetch": "fetch a web page", "WebSearch": "search the web", "Read": "read a file",
           "ExitPlanMode": "start on its plan"}


def describe(agent: str, tool: str, tool_input: dict, cwd: str) -> tuple[str, list[str]]:
    """The request's one line and its details, as RAPR shows every approval."""
    if tool.startswith("mcp__"):
        from helm.outward import app_label, split_tool
        app, name = split_tool(tool)
        what = f"use {name.replace('_', ' ')} in {app_label(app)}"
    else:
        what = _TITLES.get(tool, f"use {tool or 'a tool'}")
    description = f"{LABELS[agent]} in {_project(cwd)} wants to {what} (terminal session)"
    details: list[str] = []
    first = {"Bash": "command", "PowerShell": "command", "WebFetch": "url", "WebSearch": "query",
             "ExitPlanMode": "plan"}.get(tool)
    if first and isinstance(tool_input.get(first), str):
        details.append(f"{first}: {_clip(tool_input[first], 600)}")
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if isinstance(path, str):
        details.append(f"file: {path}")
    if not details:
        for key, value in list(tool_input.items())[:6]:
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
            details.append(f"{key}: {_clip(text, 160)}")
    if cwd:
        details.append(f"folder: {cwd}")
    details.append(f"tool: {tool}")
    return description, details


def _output(decision: str) -> dict:
    behavior = {"behavior": "allow"} if decision == "allow" else \
        {"behavior": "deny", "message": "Denied from RAPR AI."}
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": behavior}}


async def ask(agent: str, event: dict,
              gone: Optional[Callable[[], Awaitable[bool]]] = None) -> Optional[dict]:
    """One PermissionRequest from a terminal session. Returns the hook's JSON output, or None
    for "no decision here" (the terminal prompt decides)."""
    from helm import approval as appr

    if agent not in AGENTS or not isinstance(event, dict):
        return None
    tool = str(event.get("tool_name") or "")
    if tool in _NOT_ASKED:
        return None
    if only_when_away() and at_computer():
        logger.debug("agent_hooks: %s asks in the terminal: you're at the computer", agent)
        return None
    tool_input = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    cwd = str(event.get("cwd") or "")
    session = str(event.get("session_id") or "")
    description, details = describe(agent, tool, tool_input, cwd)

    req = appr.create_request("", "terminal_permission", description, details=details)
    req["_hook"] = {"agent": agent, "session": session, "fingerprint": _fingerprint(tool, tool_input)}
    if req["status"] == "pending":
        await appr.broadcast_approval(req)
        waiting = asyncio.ensure_future(appr.wait(req["id"], timeout=wait_seconds()))
        try:
            while not waiting.done():
                await asyncio.wait({waiting}, timeout=1.0)
                if not waiting.done() and gone and await gone():
                    # the AI stopped waiting: answered (or cancelled) in the terminal
                    appr.withdraw(req["id"], "answered in the terminal")
        finally:
            if not waiting.done():
                waiting.cancel()
        outcome = waiting.result() if not waiting.cancelled() else "withdrawn"
    else:
        outcome = req["status"]

    if outcome == "approved":
        return _output("allow")
    if outcome == "denied":
        return _output("deny")
    return None   # timeout or withdrawn: the terminal decides


def continued(agent: str, event: dict) -> int:
    """The AI went on without RAPR's answer: take away the requests it no longer waits for.
    Returns how many were withdrawn."""
    from helm import approval as appr

    if not isinstance(event, dict):
        return 0
    session = str(event.get("session_id") or "")
    if not session:
        return 0
    only = None
    if event.get("hook_event_name") == "PostToolUse":
        tool_input = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
        only = _fingerprint(str(event.get("tool_name") or ""), tool_input)
    count = 0
    for req in list(getattr(_st, "approval_queue", {}).values()):
        hook = req.get("_hook")
        if (req.get("status") == "pending" and hook and hook["agent"] == agent
                and hook["session"] == session and (only is None or hook["fingerprint"] == only)):
            if appr.withdraw(req["id"], "answered in the terminal"):
                count += 1
    return count

