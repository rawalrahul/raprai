"""
helm/kelvin_voice.py — What desktop Kelvin says, and when.

Kelvin on the desktop doesn't only show a mood: like an assistant who's always
around, he speaks up in a small speech bubble when something is for you, and
answers when you ask him something (click him).

  your brief / check-in   "Your brief is in: 3 things need you. First: …"
  an approval waiting     "Needs your OK: …"
  finished work, errors   only while no RAPR window is open (in the app you'd
                          see them anyway), and not for chats you're having on
                          Telegram, WhatsApp, Discord or Slack

line_for() turns one broadcast payload into a Say (or None); it has no screen
and no state of its own, so it's easy to test. desktop_kelvin.py shows it.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Optional

NEEDS_PATH = "/#needs"
DONE_LINGER = 10 * 60          # finished work / errors fade after this long
SHORT_LINGER = 2 * 60
MAX_CHARS = 220
CHAT_APPS = ("telegram", "whatsapp", "discord", "slack")

AI_LABELS = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini", "antigravity": "Antigravity",
             "grok": "Grok", "cursor": "Cursor", "kiro": "Kiro", "ollama": "Ollama",
             "openrouter": "OpenRouter", "copilot": "Copilot"}


@dataclass
class Say:
    text: str
    kind: str                         # brief | approval | done | error | reply | thinking
    open_path: str = ""               # where clicking the bubble takes you in RAPR
    linger: Optional[float] = None    # seconds on screen; None = until you click or close it
    key: str = ""                     # e.g. the approval id, so it can be taken back
    at: float = field(default_factory=time.time)

    def expired(self, now: Optional[float] = None) -> bool:
        return self.linger is not None and (now or time.time()) - self.at > self.linger


def short(text: str, limit: int = MAX_CHARS) -> str:
    """One readable line: no Markdown marks, code blocks or extra spaces, cut at a word."""
    text = re.sub(r"```.*?```", " (code) ", text or "", flags=re.S)
    text = re.sub(r"[`*_#>|]+", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)      # [label](link) → label
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",.;:")
    return cut + "…"


def _ai_label(data: dict) -> str:
    name = data.get("session_name")
    if name:
        return re.sub(r"\s+", " ", str(name)).strip()[:40]
    ai = (data.get("ai") or "").lower()
    return AI_LABELS.get(ai, ai.title() or "Your AI")


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def brief_line(brief: Optional[dict]) -> Optional[Say]:
    """The morning brief or a check-in that found something new. Not briefs you ran yourself."""
    if not brief or brief.get("trigger") not in ("schedule", "check-in"):
        return None
    open_items = [i for i in brief.get("items") or [] if i.get("status", "open") == "open"]
    if brief["trigger"] == "check-in":
        if not brief.get("new") or not open_items:
            return None
        lead = f"Check-in: {_plural(brief['new'], 'new thing')} for you."
    elif not open_items:
        return Say("Your brief is in. Nothing needs you right now.", "brief", NEEDS_PATH,
                   linger=SHORT_LINGER, key=str(brief.get("id", "")))
    else:
        lead = f"Your brief is in: {_plural(len(open_items), 'thing')} need{'s' if len(open_items) == 1 else ''} you."
    first = short(open_items[0].get("title") or "", 90)
    text = f"{lead} First: {first}" if first else lead
    return Say(text, "brief", NEEDS_PATH, key=str(brief.get("id", "")))


def line_for(data: dict, windows_open: bool) -> Optional[Say]:
    """What Kelvin should say about one broadcast payload, if anything."""
    kind = data.get("type")
    if kind == "brief":
        return brief_line(data.get("brief"))
    if kind == "approval_request":
        req = data.get("approval") or {}
        desc = short(req.get("description") or "An action needs your approval", 160)
        return Say(f"Needs your OK: {desc}", "approval", NEEDS_PATH, key=str(req.get("id", "")))
    if windows_open:
        return None                     # RAPR is open: you see it there
    if kind == "message" and data.get("role") == "assistant":
        if (data.get("source") or "").lower() in CHAT_APPS:
            return None                 # you're chatting there already
        body = short(data.get("content") or "", 140)
        if not body:
            return None
        return Say(f"{_ai_label(data)} answered: {body}", "done", linger=DONE_LINGER)
    if kind == "agent_error":
        msg = short(data.get("message") or "", 140)
        return Say(f"Something went wrong: {msg}" if msg else "Something went wrong in a session.",
                   "error", linger=DONE_LINGER)
    if kind == "pipeline_update":
        pl = data.get("pipeline") or {}
        name = short(pl.get("name") or "A pipeline", 60)
        if pl.get("status") == "completed":
            return Say(f"{name} finished.", "done", linger=DONE_LINGER)
        if pl.get("status") == "failed":
            return Say(f"{name} failed. Open RAPR to see why.", "error", linger=DONE_LINGER)
    return None


def takes_back(data: dict, current: Optional[Say]) -> bool:
    """True if this payload makes the bubble on screen out of date (an approval answered)."""
    if not current or current.kind != "approval" or data.get("type") != "approval_resolved":
        return False
    rid = str((data.get("approval") or {}).get("id", ""))
    return not current.key or rid == current.key


def reply_line(reply: Optional[str]) -> Say:
    """Kelvin's answer to something you asked him on the desktop."""
    text = short(reply or "", MAX_CHARS)
    if not text:
        text = "Done. Open RAPR to see it."
    elif len(reply or "") > MAX_CHARS or text.endswith("…"):
        text += " (click to read it all)"
    return Say(text, "reply", linger=DONE_LINGER)


async def ask(text: str) -> str:
    """Send what you typed to Kelvin: the open session answers, or Auto picks an AI.

    "@codex …" or "ask Gemini …" goes to that AI, as anywhere else in RAPR.
    """
    from helm.mention_router import parse_kelvin, route
    msg = (text or "").strip()
    if not msg:
        return ""
    if parse_kelvin(msg) is None:
        msg = f"Hey Kelvin, {msg}"
    reply = await route(msg, "web")
    return reply or ""
