"""Free computer use on a local vision model (helm/computer_runners/local_native.py)."""

import asyncio
import base64
import io

import pytest

import helm.computer_runners as cr
import helm.computer_runners.local_native as ln


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in ("COMPUTER_USE_COORDS", "COMPUTER_USE_LOCAL_MAX_WIDTH", "LOCAL_AI_VISION",
              "OLLAMA_MODEL", "OLLAMA_HOST", "LOCAL_AI_URL", "LOCAL_AI_API_KEY"):
        monkeypatch.delenv(k, raising=False)


def _png(w, h):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (20, 40, 60)).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


# ── coordinates ────────────────────────────────────────────────────────────

def test_qwen3_vl_answers_on_a_1000_grid_and_others_in_pixels():
    assert ln.coord_mode("qwen3-vl:8b") == "1000"
    assert ln.coord_mode("mistral-small3.1") == "pixels"
    assert ln.coord_mode("holo3.1-35b") == "pixels"


def test_the_coordinate_setting_wins(monkeypatch):
    monkeypatch.setenv("COMPUTER_USE_COORDS", "1000")
    assert ln.coord_mode("mistral-small3.1") == "1000"
    monkeypatch.setenv("COMPUTER_USE_COORDS", "pixels")
    assert ln.coord_mode("qwen3-vl") == "pixels"
    monkeypatch.setenv("COMPUTER_USE_COORDS", "auto")
    assert ln.coord_mode("qwen3-vl") == "1000"


def test_points_are_scaled_back_to_the_real_screen():
    # The model saw a 1280x720 copy of a 2560x1440 screen.
    assert ln.to_screen(640, 360, "pixels", (1280, 720), (2560, 1440)) == (1280, 720)
    assert ln.to_screen(500, 500, "1000", (1280, 720), (2560, 1440)) == (1280, 720)
    # Off-screen answers are kept on the screen.
    assert ln.to_screen(1200, -5, "1000", (1280, 720), (2560, 1440)) == (2559, 0)


def test_only_point_actions_are_scaled():
    size, screen = (1000, 500), (2000, 1000)
    assert ln.scale_args("computer_click", {"x": 10, "y": 20}, "pixels", size, screen) == {"x": 20, "y": 40}
    assert ln.scale_args("computer_type", {"text": "hi"}, "pixels", size, screen) == {"text": "hi"}
    assert ln.scale_args("computer_scroll", {"amount": -3}, "pixels", size, screen) == {"amount": -3}


def test_big_screenshots_are_shrunk_for_a_small_model():
    b64, image_size, screen_size = ln.shrink(_png(2560, 1440), 1280)
    assert screen_size == (2560, 1440)
    assert image_size == (1280, 720)
    assert base64.b64decode(b64)[:2] == b"\xff\xd8"   # JPEG
    _, small, _ = ln.shrink(_png(800, 600), 1280)
    assert small == (800, 600)                        # never scaled up


# ── which AI and model ─────────────────────────────────────────────────────

def test_ollama_needs_a_model_that_sees_and_calls_tools():
    assert ln.can_run("ollama", "qwen3-vl:8b")
    assert ln.can_run("ollama", "mistral-small3.2")
    assert not ln.can_run("ollama", "llama3.1")      # tools, no vision
    assert not ln.can_run("ollama", "qwen2.5vl")     # vision, no tools
    assert not ln.can_run("claude", "qwen3-vl")


def test_a_local_server_runs_when_its_model_can_see(monkeypatch):
    assert not ln.can_run("local_ai")
    monkeypatch.setenv("LOCAL_AI_VISION", "true")
    assert ln.can_run("local_ai")


def test_fast_desktop_control_now_covers_local_models(monkeypatch):
    monkeypatch.setenv("COMPUTER_USE", "true")
    monkeypatch.setenv("COMPUTER_USE_TIER2", "true")
    assert cr.should_use_tier2("ollama")
    assert cr.should_use_tier2("local_ai")
    monkeypatch.setenv("COMPUTER_USE_TIER2", "false")
    assert not cr.should_use_tier2("ollama")


def test_endpoints(monkeypatch):
    assert ln._endpoint("ollama") == ("http://localhost:11434/v1", "")
    monkeypatch.setenv("OLLAMA_HOST", "0.0.0.0:11435")
    assert ln._endpoint("ollama")[0] == "http://0.0.0.0:11435/v1"
    monkeypatch.setenv("LOCAL_AI_URL", "http://localhost:1234/")
    monkeypatch.setenv("LOCAL_AI_API_KEY", "k")
    assert ln._endpoint("local_ai") == ("http://localhost:1234/v1", "k")


def test_tools_explain_the_grid_and_leave_out_the_screenshot():
    tools = ln.build_tools("1000", (1280, 720))
    names = {t["function"]["name"] for t in tools}
    assert "computer_click" in names and "computer_screenshot" not in names
    click = next(t for t in tools if t["function"]["name"] == "computer_click")
    assert "0-1000" in click["function"]["description"]


# ── the loop ───────────────────────────────────────────────────────────────

def _fake_screen(monkeypatch, png):
    import helm.computer_runners.base as base
    monkeypatch.setattr(base, "_capture_b64", lambda: png)


def test_the_loop_clicks_where_the_model_points_then_reports(monkeypatch):
    _fake_screen(monkeypatch, _png(2560, 1440))
    import helm.computer_runners.base as base
    done = []

    async def execute(name, args, cwd):
        done.append((name, args))
        return {"text": f"{name} ok", "screenshot_b64": ""}
    monkeypatch.setattr(base, "execute_action", execute)

    sent = []
    replies = iter([
        {"choices": [{"message": {"content": "", "tool_calls": [{
            "id": "c1", "type": "function",
            "function": {"name": "computer_click", "arguments": '{"x": 500, "y": 250}'}}]}}]},
        {"choices": [{"message": {"content": "Opened Settings."}}]},
    ])

    def post(url, key, payload):
        sent.append(payload)
        return next(replies)
    monkeypatch.setattr(ln, "_post", post)

    out = asyncio.run(ln.run("ollama", "open settings", ".", "s1", model="qwen3-vl:8b"))
    assert out == "Opened Settings."
    assert done == [("computer_click", {"x": 1280, "y": 360})]
    assert sent[0]["model"] == "qwen3-vl:8b"
    roles = [m["role"] for m in sent[1]["messages"]]
    assert roles == ["system", "user", "assistant", "tool", "user"]


def test_a_tool_call_written_as_text_still_runs(monkeypatch):
    _fake_screen(monkeypatch, _png(1000, 500))
    import helm.computer_runners.base as base
    done = []

    async def execute(name, args, cwd):
        done.append((name, args))
        return {"text": "ok", "screenshot_b64": ""}
    monkeypatch.setattr(base, "execute_action", execute)
    replies = iter([
        {"choices": [{"message": {"content":
            '<tool_call>{"name": "computer_key", "arguments": {"keys": "ctrl+l"}}</tool_call>'}}]},
        {"choices": [{"message": {"content": "Done."}}]},
    ])
    monkeypatch.setattr(ln, "_post", lambda u, k, p: next(replies))
    assert asyncio.run(ln.run("ollama", "focus the address bar", ".", "s1",
                              model="mistral-small3.1")) == "Done."
    assert done == [("computer_key", {"keys": "ctrl+l"})]


def test_only_recent_screenshots_stay_in_the_conversation():
    img = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA"}}
    msgs = [{"role": "user", "content": [{"type": "text", "text": f"s{i}"}, dict(img)]}
            for i in range(4)]
    ln._forget_old_screenshots(msgs, keep=2)
    with_images = [m for m in msgs if any(p["type"] == "image_url" for p in m["content"])]
    assert len(with_images) == 2 and with_images == msgs[2:]


def test_throwing_the_mouse_into_a_corner_stops_the_run(monkeypatch):
    _fake_screen(monkeypatch, _png(1000, 500))
    import helm.computer_runners.base as base

    async def execute(name, args, cwd):
        return {"text": "Error: PyAutoGUI fail-safe triggered (mouse moved to corner).",
                "screenshot_b64": ""}
    monkeypatch.setattr(base, "execute_action", execute)
    calls = iter([{"choices": [{"message": {"tool_calls": [{
        "id": "c1", "function": {"name": "computer_click", "arguments": {"x": 1, "y": 1}}}]}}]}])
    monkeypatch.setattr(ln, "_post", lambda u, k, p: next(calls))
    out = asyncio.run(ln.run("ollama", "click", ".", "s1", model="qwen3-vl"))
    assert out.startswith("Stopped")
