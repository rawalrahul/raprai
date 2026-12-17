"""
helm/computer_runners/local_native.py — Free Tier 2 runner on a local model.

The same fast loop the Claude / Gemini / OpenAI runners use (a fresh
screenshot after every action, no CLI in between), but on a model running
on this computer, so it costs nothing and the screen never leaves the PC.
It is RAPR's free answer to paid screen agents such as OpenAI's Skydive.

Two places to run the model, both through the OpenAI-compatible
``/v1/chat/completions`` endpoint, so no SDK is needed:

  • Ollama (ai = "ollama"): any installed model that has both vision and
    tool calling. Qwen3-VL (``ollama pull qwen3-vl``) is the recommended
    one; Mistral Small 3.1 / 3.2 also work.
  • Local AI (ai = "local_ai"): LM Studio, llama.cpp, Jan or vLLM serving a
    computer-use model such as Holo3.1 or UI-TARS. Set LOCAL_AI_VISION=true
    to say the served model can see images.

Local models are small, so the loop is kept light: the screenshot is
scaled down (COMPUTER_USE_LOCAL_MAX_WIDTH, default 1280 px), only the most
recent screenshots stay in the conversation, and the tool list is limited
to the actions that need the screen.

Coordinates: models trained like Qwen3-VL answer on a 0-1000 grid, others
in pixels of the image they were shown. Both are scaled back to real screen
pixels here. COMPUTER_USE_COORDS=pixels|1000 overrides the guess.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import urllib.request

from helm.config import logger

MAX_TURNS = 25
DEFAULT_MAX_WIDTH = 1280
KEEP_SCREENSHOTS = 2          # how many recent screenshots the model still sees
REQUEST_TIMEOUT = 300         # seconds; a local model on a CPU can be slow

# Model families that answer with coordinates on a 0-1000 grid.
_NORMALIZED_1000_FAMILIES = ("qwen3-vl", "qwen3vl")

# Only the actions that work from what the model sees. The screenshot is
# attached automatically after every step, so it is not offered as a tool.
_LOCAL_TOOLS = (
    "computer_click",
    "computer_double_click",
    "computer_right_click",
    "computer_move",
    "computer_type",
    "computer_key",
    "computer_scroll",
    "computer_open_app",
    "computer_get_windows",
    "computer_focus_window",
)
_POINT_TOOLS = {
    "computer_click", "computer_double_click", "computer_right_click",
    "computer_move", "computer_scroll",
}


# ---------------------------------------------------------------------------
# Which AI and model
# ---------------------------------------------------------------------------

def resolve_model(ai: str, model: str | None = None) -> str:
    """The model this run uses: the session's, else the AI's default."""
    if model:
        return model
    try:
        import helm.state as _st
        dm = _st.default_models.get(ai, "")
        if dm:
            return dm
    except (ImportError, AttributeError):
        pass
    if ai == "local_ai":
        return os.environ.get("LOCAL_AI_MODEL", "").strip() or "local-model"
    return os.environ.get("OLLAMA_MODEL", "").strip()


def can_run(ai: str, model: str | None = None) -> bool:
    """True when this AI and model can see the screen and call tools."""
    if ai == "ollama":
        m = resolve_model(ai, model)
        if not m:
            return False
        from helm.ai_runner.ollama import (
            ollama_model_supports_tools, ollama_model_supports_vision,
        )
        return ollama_model_supports_vision(m) and ollama_model_supports_tools(m) is True
    if ai == "local_ai":
        return os.environ.get("LOCAL_AI_VISION", "false").lower() == "true"
    return False


def _endpoint(ai: str) -> tuple[str, str]:
    """(base URL ending in /v1, API key or "") for the local server."""
    if ai == "local_ai":
        url = os.environ.get("LOCAL_AI_URL", "http://localhost:1234").rstrip("/")
        key = os.environ.get("LOCAL_AI_API_KEY", "").strip()
    else:
        url = (os.environ.get("OLLAMA_HOST", "").strip() or "http://localhost:11434").rstrip("/")
        if "://" not in url:
            url = "http://" + url
        key = ""
    if not url.endswith("/v1"):
        url += "/v1"
    return url, key


# ---------------------------------------------------------------------------
# Coordinates and screenshots
# ---------------------------------------------------------------------------

def coord_mode(model: str) -> str:
    """'1000' when the model answers on a 0-1000 grid, else 'pixels'."""
    forced = os.environ.get("COMPUTER_USE_COORDS", "").strip().lower()
    if forced in ("pixels", "1000"):
        return forced
    m = (model or "").lower()
    return "1000" if any(f in m for f in _NORMALIZED_1000_FAMILIES) else "pixels"


def to_screen(x, y, mode: str, image_size: tuple[int, int],
              screen_size: tuple[int, int]) -> tuple[int, int]:
    """Map a point the model gave into real screen pixels (clamped on screen)."""
    iw, ih = image_size
    sw, sh = screen_size
    fx, fy = float(x), float(y)
    if mode == "1000":
        sx, sy = fx * sw / 1000.0, fy * sh / 1000.0
    else:
        sx, sy = fx * sw / iw, fy * sh / ih
    return (min(max(int(round(sx)), 0), sw - 1),
            min(max(int(round(sy)), 0), sh - 1))


def _max_width() -> int:
    try:
        return max(320, int(os.environ.get("COMPUTER_USE_LOCAL_MAX_WIDTH", DEFAULT_MAX_WIDTH)))
    except ValueError:
        return DEFAULT_MAX_WIDTH


def shrink(png_b64: str, max_width: int) -> tuple[str, tuple[int, int], tuple[int, int]]:
    """Scale a PNG screenshot down to *max_width*; return (jpeg_b64, image_size, screen_size)."""
    from PIL import Image

    img = Image.open(io.BytesIO(base64.b64decode(png_b64))).convert("RGB")
    screen_size = img.size
    if img.width > max_width:
        h = max(1, round(img.height * max_width / img.width))
        img = img.resize((max_width, h), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("ascii"), img.size, screen_size


async def _screen() -> tuple[str, tuple[int, int], tuple[int, int]]:
    from .base import _capture_b64
    png = await asyncio.to_thread(_capture_b64)
    return await asyncio.to_thread(shrink, png, _max_width())


# ---------------------------------------------------------------------------
# Prompt and tools
# ---------------------------------------------------------------------------

def _coord_words(mode: str, image_size: tuple[int, int]) -> str:
    if mode == "1000":
        return ("x and y are on a 0-1000 grid over the screenshot: (0,0) is the "
                "top-left corner and (1000,1000) the bottom-right.")
    w, h = image_size
    return (f"x and y are pixels of the screenshot you are shown ({w}x{h}): "
            "(0,0) is the top-left corner.")


def build_tools(mode: str, image_size: tuple[int, int]) -> list[dict]:
    """OpenAI-style tool list for the local model, with the coordinate rule spelled out."""
    from helm.builtin_tools import COMPUTER_USE_TOOLS

    note = _coord_words(mode, image_size)
    tools = []
    for t in COMPUTER_USE_TOOLS:
        if t["name"] not in _LOCAL_TOOLS:
            continue
        desc = t["desc"] + (f" {note}" if t["name"] in _POINT_TOOLS else "")
        tools.append({
            "type": "function",
            "function": {"name": t["name"], "description": desc,
                         "parameters": t["schema"]},
        })
    return tools


def system_prompt(mode: str, image_size: tuple[int, int]) -> str:
    return (
        "You operate this computer for the user. After every step you get a new "
        "screenshot of the whole screen. Look at it, then call one tool for the next "
        "step. Prefer the keyboard when it is simpler (shortcuts, typing into a "
        "focused field). " + _coord_words(mode, image_size) + " Aim for the centre "
        "of the thing you want to click. If a step did not work, look again and try "
        "another way instead of repeating it. Before any step that sends a message, "
        "posts, buys, pays or deletes something, stop and ask the user in plain text "
        "instead of doing it. When the task is done, or you cannot go on, answer in "
        "plain text with what you did and what you see, and call no tool."
    )


def _image_part(b64: str) -> dict:
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}


def _forget_old_screenshots(messages: list[dict], keep: int = KEEP_SCREENSHOTS) -> None:
    """Replace all but the last *keep* screenshots with a short note (small context)."""
    seen = 0
    for msg in reversed(messages):
        content = msg.get("content")
        if msg.get("role") != "user" or not isinstance(content, list):
            continue
        if not any(p.get("type") == "image_url" for p in content):
            continue
        seen += 1
        if seen > keep:
            msg["content"] = [p for p in content if p.get("type") != "image_url"] + [
                {"type": "text", "text": "(older screenshot removed)"}]


# ---------------------------------------------------------------------------
# Talking to the local server
# ---------------------------------------------------------------------------

def _post(url: str, key: str, payload: dict) -> dict:
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url + "/chat/completions",
                                 data=json.dumps(payload).encode(),
                                 headers=headers, method="POST")
    # The model runs on this machine or the local network: never via a proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=REQUEST_TIMEOUT) as resp:
        return json.loads(resp.read())


def _tool_calls(message: dict) -> list[dict]:
    """Structured tool calls, or ones a small model wrote into its text."""
    calls = []
    for tc in message.get("tool_calls") or []:
        fn = tc.get("function") or {}
        calls.append({"id": tc.get("id") or f"call_{len(calls)}",
                      "name": fn.get("name", ""), "arguments": fn.get("arguments")})
    if calls:
        return calls
    content = message.get("content") or ""
    if not content or "computer_" not in content:
        return []
    try:
        from helm.ai_runner.ollama_tools import _parse_content_tool_calls
    except Exception:
        return []
    for i, tc in enumerate(_parse_content_tool_calls(content)):
        fn = tc.get("function") or {}
        if str(fn.get("name", "")).startswith("computer_"):
            calls.append({"id": f"text_call_{i}", "name": fn["name"],
                          "arguments": fn.get("arguments")})
    return calls


def _args(raw) -> dict:
    if isinstance(raw, dict):
        return dict(raw)
    try:
        val = json.loads(raw or "{}")
        return val if isinstance(val, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def scale_args(name: str, args: dict, mode: str, image_size: tuple[int, int],
               screen_size: tuple[int, int]) -> dict:
    """Turn the model's x/y into real screen pixels for point actions."""
    if name not in _POINT_TOOLS or "x" not in args or "y" not in args:
        return args
    try:
        x, y = to_screen(args["x"], args["y"], mode, image_size, screen_size)
    except (TypeError, ValueError):
        return args
    return {**args, "x": x, "y": y}


async def _progress(text: str, session_id: str) -> None:
    try:
        from helm.broadcast import push_message
        await push_message("system", text, source="web", session_id=session_id)
    except Exception:
        logger.debug("push_message failed in local_native loop", exc_info=True)


# ---------------------------------------------------------------------------
# The loop
# ---------------------------------------------------------------------------

async def run(ai: str, prompt: str, cwd: str, session_id: str,
              model: str | None = None) -> str:
    """Run one user prompt to completion on a local vision model."""
    from .base import execute_action

    use_model = resolve_model(ai, model)
    if not use_model:
        raise RuntimeError("No local model chosen for computer use")
    url, key = _endpoint(ai)
    mode = coord_mode(use_model)

    shot, image_size, screen_size = await _screen()
    tools = build_tools(mode, image_size)
    messages: list[dict] = [
        {"role": "system", "content": system_prompt(mode, image_size)},
        {"role": "user", "content": [{"type": "text", "text": prompt}, _image_part(shot)]},
    ]

    for turn in range(MAX_TURNS):
        resp = await asyncio.to_thread(_post, url, key, {
            "model": use_model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "temperature": 0,
            "stream": False,
        })
        msg = ((resp.get("choices") or [{}])[0]).get("message") or {}
        calls = _tool_calls(msg)
        if not calls:
            return (msg.get("content") or "").strip() or "(no response)"

        messages.append({
            "role": "assistant",
            "content": msg.get("content") or "",
            "tool_calls": [{
                "id": c["id"], "type": "function",
                "function": {"name": c["name"], "arguments": json.dumps(_args(c["arguments"]))},
            } for c in calls],
        })

        for c in calls:
            if c["name"] not in _LOCAL_TOOLS:
                text = f"Unknown tool: {c['name']}"
            else:
                args = scale_args(c["name"], _args(c["arguments"]), mode,
                                  image_size, screen_size)
                result = await execute_action(c["name"], args, cwd)
                text = result["text"]
                if "fail-safe" in text.lower():
                    # The user threw the mouse into a screen corner: stop now.
                    return "Stopped: you moved the mouse into a corner of the screen."
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": text})

        # One fresh screenshot after the batch: the local server only needs the last.
        shot, image_size, screen_size = await _screen()
        messages.append({"role": "user", "content": [
            {"type": "text", "text": "The screen now:"}, _image_part(shot)]})
        _forget_old_screenshots(messages)

        await _progress(
            f"Computer use ({use_model}, on this PC): step {turn + 1}, "
            f"{len(calls)} action(s)", session_id)

    return f"(Computer use on {use_model}: stopped after {MAX_TURNS} steps without finishing)"
