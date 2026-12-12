"""
helm/kelvin_status.py — Kelvin on the desktop.

Watches the same events the web UI gets (helm.broadcast calls observe()) and
boils them down to one mood for the whole app:

    approval > error > working > done > idle

The tray (helm/tray.py) subscribes to show a Kelvin badge next to the RAPR
logo, a status line in its menu, and a Windows notification when an approval
is waiting. The startup banner for console launches also lives here.
"""

import logging
import os
import sys
import threading
import time
from typing import Callable, Optional

from helm.paths import PROJECT_ROOT

logger = logging.getLogger(__name__)

ASSET_DIR = PROJECT_ROOT / "frontend2" / "assets" / "kelvin"

MOODS = ("idle", "working", "approval", "done", "error")
DONE_SECONDS = 8
STEP_SECONDS = 20     # an AI that ran a step (a command, a file edit) this recently is "working"
ERROR_SECONDS = 30

# Badge background per mood: idle navy, working amber, approval blue, done green, error red.
BADGE_COLORS = {
    "idle": (58, 71, 96, 255),
    "working": (242, 179, 61, 255),
    "approval": (91, 156, 245, 255),
    "done": (52, 211, 153, 255),
    "error": (248, 113, 113, 255),
}


class KelvinStatus:
    """Thread-safe summary of what RAPR's agents are doing right now."""

    def __init__(self):
        self._lock = threading.Lock()
        self._busy: set[str] = set()
        self._approvals: dict[str, str] = {}
        self._pipelines: set[str] = set()
        self._groups: set[str] = set()      # group chats with a room turn running
        self._steps: dict[str, float] = {}  # session -> when its AI last ran a step
        self.started_at = time.time()
        self._last_event = time.time()
        self._done_until = 0.0
        self._error_until = 0.0
        self._listeners: list[Callable[[str, Optional[dict]], None]] = []
        self._watchers: list[Callable[[dict], None]] = []
        self._last_mood = "idle"

    # -- input ---------------------------------------------------------------

    def observe(self, data: dict) -> None:
        """Feed every broadcast payload here. Never raises."""
        try:
            self._observe(data)
        except Exception:
            logger.debug("Kelvin status: couldn't read an event", exc_info=True)
        for fn in list(self._watchers):
            try:
                fn(data)
            except Exception:
                logger.debug("Kelvin status: a watcher failed", exc_info=True)

    def _observe(self, data: dict) -> None:
        kind = data.get("type")
        now = time.time()
        new_approval = None
        with self._lock:
            if kind == "thinking":
                sid = data.get("session_id") or "_"
                if data.get("active"):
                    self._busy.add(sid)
                else:
                    self._busy.discard(sid)
                    self._steps.pop(sid, None)
            elif kind == "activity":
                # Live progress from Codex, Antigravity and Gemini: "run command", "write to file"…
                sid = data.get("session_id") or "_"
                if data.get("phase") == "step":
                    self._steps[sid] = now
                elif data.get("phase") == "done":
                    self._steps.pop(sid, None)
            elif kind == "approval_request":
                req = data.get("approval") or {}
                rid = str(req.get("id") or len(self._approvals))
                self._approvals[rid] = req.get("description") or "An action needs your approval"
                new_approval = {"id": rid, "description": self._approvals[rid]}
            elif kind == "approval_resolved":
                req = data.get("approval") or {}
                self._approvals.pop(str(req.get("id")), None)
            elif kind == "agent_error":
                self._error_until = now + ERROR_SECONDS
            elif kind == "message" and data.get("role") == "assistant":
                self._done_until = now + DONE_SECONDS
                self._error_until = 0.0
            elif kind == "group_status":
                gid = str(data.get("group_id"))
                if data.get("status") == "running":
                    self._groups.add(gid)
                elif gid in self._groups:
                    self._groups.discard(gid)
                    self._done_until = now + DONE_SECONDS
            elif kind == "pipeline_update":
                pl = data.get("pipeline") or {}
                status = pl.get("status")
                if status == "running":
                    self._pipelines.add(str(pl.get("id")))
                else:
                    self._pipelines.discard(str(pl.get("id")))
                if status == "completed":
                    self._done_until = now + DONE_SECONDS
                elif status == "failed":
                    self._error_until = now + ERROR_SECONDS
            else:
                return
            self._last_event = now
        self._notify(new_approval)

    # -- output --------------------------------------------------------------

    def mood(self, now: Optional[float] = None) -> str:
        now = now or time.time()
        with self._lock:
            if self._approvals:
                return "approval"
            if now < self._error_until:
                return "error"
            if self._busy or self._groups:
                return "working"
            if now < self._done_until:
                return "done"
            return "idle"

    def acting(self, now: Optional[float] = None) -> bool:
        """True while a busy AI is running steps (commands, edits), not just thinking."""
        now = now or time.time()
        with self._lock:
            return any(sid in self._busy and now - t < STEP_SECONDS for sid, t in self._steps.items())

    def active(self) -> bool:
        """True while there is real work in flight (busy sessions, running pipelines, waiting approvals)."""
        with self._lock:
            return bool(self._busy or self._pipelines or self._approvals or self._groups)

    def idle_seconds(self, now: Optional[float] = None) -> float:
        """Seconds since the last agent event (used to let Kelvin doze off)."""
        with self._lock:
            return (now or time.time()) - self._last_event

    def counts(self) -> dict:
        with self._lock:
            return {"busy": len(self._busy), "pipelines": len(self._pipelines), "approvals": len(self._approvals),
                    "groups": len(self._groups),
                    "approval_texts": list(self._approvals.values())}

    def describe(self, now: Optional[float] = None) -> str:
        mood = self.mood(now)
        with self._lock:
            busy, approvals, groups = len(self._busy), len(self._approvals), len(self._groups)
        if mood == "approval":
            return "Kelvin: waiting for your approval" if approvals == 1 else f"Kelvin: {approvals} approvals waiting"
        if mood == "error":
            return "Kelvin: something went wrong"
        if mood == "working":
            if groups and not busy:
                return "Kelvin: group chat answering" if groups == 1 else f"Kelvin: {groups} group chats answering"
            if groups:
                return f"Kelvin: {busy} session{'s' if busy != 1 else ''} + {groups} group chat{'s' if groups != 1 else ''} working"
            return "Kelvin: working" if busy == 1 else f"Kelvin: {busy} sessions working"
        if mood == "done":
            return "Kelvin: done"
        return "Kelvin: idle"

    def subscribe(self, fn: Callable[[str, Optional[dict]], None]) -> None:
        """fn(mood, new_approval_or_None) runs whenever the mood changes or an approval arrives."""
        self._listeners.append(fn)

    def watch(self, fn: Callable[[dict], None]) -> None:
        """fn(payload) runs for every broadcast payload (desktop Kelvin's speech bubble)."""
        self._watchers.append(fn)

    def tick(self) -> None:
        """Call periodically so timed moods (done, error) expire on screen."""
        self._notify(None)

    def _notify(self, new_approval: Optional[dict]) -> None:
        mood = self.mood()
        if mood == self._last_mood and new_approval is None:
            return
        self._last_mood = mood
        for fn in list(self._listeners):
            try:
                fn(mood, new_approval)
            except Exception:
                logger.debug("Kelvin status: a listener failed", exc_info=True)


status = KelvinStatus()


# ---------------------------------------------------------------------------
# Tray icon: RAPR logo with a Kelvin badge in the corner
# ---------------------------------------------------------------------------

def tray_icon_image(mood: str, logo=None, size: int = 64):
    """Return a PIL image: the RAPR logo with a coloured Kelvin badge (bottom right)."""
    from PIL import Image, ImageDraw

    if logo is None:
        logo_path = PROJECT_ROOT / "rapr-logo.png"
        logo = Image.open(logo_path).convert("RGBA") if logo_path.exists() else Image.new("RGBA", (size, size), (106, 99, 255, 255))
    base = logo.convert("RGBA").resize((size, size), Image.LANCZOS)

    badge = int(size * 0.56)
    x0, y0 = size - badge, size - badge
    ring = max(2, size // 32)
    draw = ImageDraw.Draw(base)
    draw.ellipse((x0, y0, size - 1, size - 1), fill=(15, 13, 11, 255))  # dark outline ring
    draw.ellipse((x0 + ring, y0 + ring, size - 1 - ring, size - 1 - ring), fill=BADGE_COLORS.get(mood, BADGE_COLORS["idle"]))

    face_path = ASSET_DIR / f"tray-{mood}.png"
    if face_path.exists():
        face = Image.open(face_path).convert("RGBA")
        inner = badge - 2 * ring
        face = face.resize((inner, inner), Image.LANCZOS)
        mask = Image.new("L", (inner, inner), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, inner - 1, inner - 1), fill=255)
        clipped = Image.new("RGBA", (inner, inner), (0, 0, 0, 0))
        clipped.paste(face, (0, 0), Image.composite(face.getchannel("A"), mask, mask))
        base.alpha_composite(clipped, (x0 + ring, y0 + ring))
    return base


# ---------------------------------------------------------------------------
# Startup banner (only when RAPR is launched from a real console)
# ---------------------------------------------------------------------------

BANNER = "\n".join([
    '       (@)',
    '   .-"""""""-.',
    '  /===========\\',
    '  |  o     o  |',
    '  |     v     |',
    "   \\ '-...-' /",
    "    '-.___.-'",
])


def startup_banner(url: str, stream=None) -> Optional[str]:
    """Print a small ASCII Kelvin with the app URL. Plain ASCII so any console can show it."""
    stream = stream or sys.stdout
    try:
        if stream is None or not stream.isatty():
            return None
    except Exception:
        return None
    art = BANNER
    color = not os.environ.get("NO_COLOR") and (sys.platform != "win32" or os.environ.get("WT_SESSION"))
    amber, dim, reset = ("\033[38;2;242;179;61m", "\033[2m", "\033[0m") if color else ("", "", "")
    text = (
        f"{amber}{art}{reset}\n\n"
        f"   RAPR AI is running at {url}\n"
        f"   {dim}Kelvin is keeping an eye on your sessions.{reset}\n"
    )
    try:
        stream.write(text + "\n")
        stream.flush()
    except Exception:
        return None
    return text
