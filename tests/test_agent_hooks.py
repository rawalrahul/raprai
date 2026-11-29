"""Terminal Claude Code / Codex sessions: hooks in their own settings, prompts on your phone."""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import helm.agent_hooks as hooks
import helm.approval as appr
import helm.approval_rules as rules
import helm.audit as audit
import helm.state as _st


@pytest.fixture
def data(tmp_path, monkeypatch):
    import helm.paths as paths
    monkeypatch.setattr(paths, "user_data_dir", lambda: tmp_path / "rapr")
    monkeypatch.setattr(rules, "_path", lambda: tmp_path / "approval_rules.json")
    monkeypatch.setattr(audit, "_path", lambda: tmp_path / "audit.jsonl")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("TERMINAL_APPROVALS_WHEN", "always")
    monkeypatch.delenv("OUTWARD_WAIT_MINUTES", raising=False)
    monkeypatch.setattr(_st, "approval_queue", {}, raising=False)
    monkeypatch.setattr(_st, "telegram_app", None, raising=False)
    monkeypatch.setattr(_st, "gate_url", "http://127.0.0.1:8765", raising=False)

    async def quiet(*a, **k):
        return None
    monkeypatch.setattr(appr, "broadcast_approval", quiet)
    monkeypatch.setattr(appr, "broadcast_resolution", quiet)
    return tmp_path


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


# ── Installing in the AI's own settings ──────────────────────────────────

def test_install_keeps_the_users_settings_and_hooks(data):
    path = hooks.claude_settings_path()
    path.parent.mkdir(parents=True)
    mine = {"type": "command", "command": "my-linter"}
    path.write_text(json.dumps({"model": "opus", "hooks": {"PostToolUse": [{"matcher": "Edit", "hooks": [mine]}]}}))

    assert hooks.set_installed("claude", True) is None
    s = _read(path)
    assert s["model"] == "opus"
    assert set(s["hooks"]) == {"PermissionRequest", "PostToolUse", "Stop", "UserPromptSubmit"}
    assert s["hooks"]["PostToolUse"][0] == {"matcher": "Edit", "hooks": [mine]}
    assert "rapr-claude-continued.curl" in s["hooks"]["PostToolUse"][1]["hooks"][0]["command"]
    assert "matcher" not in s["hooks"]["Stop"][0]
    assert hooks.installed("claude")
    assert (path.parent / "settings.json.rapr.bak").exists()
    # the key never goes into the AI's settings; it's in RAPR's own owner-only file
    assert hooks.token() not in path.read_text()
    assert (hooks.hooks_dir() / "rapr-claude-permission.curl").exists()

    # installing again changes nothing
    before = path.read_text()
    assert hooks.set_installed("claude", True) is None
    assert path.read_text() == before

    assert hooks.set_installed("claude", False) is None
    s = _read(path)
    assert s == {"model": "opus", "hooks": {"PostToolUse": [{"matcher": "Edit", "hooks": [mine]}]}}
    assert not hooks.installed("claude")


def test_codex_gets_only_the_permission_hook(data):
    assert hooks.set_installed("codex", True) is None
    s = _read(hooks.codex_hooks_path())
    assert list(s["hooks"]) == ["PermissionRequest"]
    assert "rapr-codex-permission.curl" in s["hooks"]["PermissionRequest"][0]["hooks"][0]["command"]
    assert hooks.set_installed("codex", False) is None
    assert _read(hooks.codex_hooks_path()) == {}


def test_a_broken_settings_file_is_left_alone(data):
    path = hooks.claude_settings_path()
    path.parent.mkdir(parents=True)
    path.write_text("{ not json")
    err = hooks.set_installed("claude", True)
    assert err and "Couldn't read" in err
    assert path.read_text() == "{ not json"

    path.write_text(json.dumps({"hooks": ["odd"]}))
    assert "not a JSON object" in hooks.set_installed("claude", True)


def test_install_needs_a_local_address(data, monkeypatch):
    monkeypatch.setattr(_st, "gate_url", "")
    assert "127.0.0.1" in hooks.set_installed("claude", True)
    assert not hooks.claude_settings_path().exists()


def test_start_points_the_hooks_at_the_new_port(data, monkeypatch):
    hooks.set_installed("claude", True)
    monkeypatch.setattr(_st, "gate_url", "http://127.0.0.1:9999")
    hooks.sync_on_start()
    assert "127.0.0.1:9999/agent-hooks/claude/permission" in \
        (hooks.hooks_dir() / "rapr-claude-permission.curl").read_text()
    monkeypatch.setattr(_st, "gate_url", "")
    hooks.sync_on_start()
    assert not (hooks.hooks_dir() / "rapr-claude-permission.curl").exists()
    assert hooks.installed("claude")      # the AI's settings stay; the hook just steps aside


def test_check_token(data):
    t = hooks.token()
    assert hooks.check_token(f"Bearer {t}")
    assert not hooks.check_token("Bearer nope")
    assert not hooks.check_token("")
    assert hooks.token() == t


# ── Asking ───────────────────────────────────────────────────────────────

EVENT = {"hook_event_name": "PermissionRequest", "session_id": "abc", "cwd": "/home/me/shop",
         "tool_name": "Bash", "tool_input": {"command": "rm -rf build"}}


async def _answer_when_asked(status):
    for _ in range(100):
        pending = appr.pending()
        if pending:
            appr.resolve(pending[0]["id"], status, source="test")
            return pending[0]
        await asyncio.sleep(0.01)
    raise AssertionError("nothing was asked")


@pytest.mark.parametrize("status,behavior", [("approved", "allow"), ("denied", "deny")])
def test_answer_goes_back_to_the_terminal(data, status, behavior):
    async def go():
        task = asyncio.ensure_future(hooks.ask("claude", EVENT))
        req = await _answer_when_asked(status)
        return req, await task
    req, out = asyncio.run(go())
    assert out["hookSpecificOutput"]["hookEventName"] == "PermissionRequest"
    assert out["hookSpecificOutput"]["decision"]["behavior"] == behavior
    assert req["description"] == "Claude Code in shop wants to run a command (terminal session)"
    assert "command: rm -rf build" in req["details"]
    assert req["action"] == "terminal_permission"
    assert "_hook" not in req          # internal; never broadcast


def test_no_answer_leaves_it_to_the_terminal(data, monkeypatch):
    monkeypatch.setattr(hooks, "wait_seconds", lambda: 0.05)
    assert asyncio.run(hooks.ask("claude", EVENT)) is None
    assert list(_st.approval_queue.values())[0]["status"] == "timeout"


def test_questions_are_not_asked(data):
    ev = {**EVENT, "tool_name": "AskUserQuestion", "tool_input": {"questions": []}}
    assert asyncio.run(hooks.ask("claude", ev)) is None
    assert not _st.approval_queue


def test_at_the_computer_the_terminal_asks(data, monkeypatch):
    monkeypatch.setenv("TERMINAL_APPROVALS_WHEN", "away")
    monkeypatch.setattr(hooks, "idle_seconds", lambda: 5.0)
    assert asyncio.run(hooks.ask("claude", EVENT)) is None
    assert not _st.approval_queue
    # can't tell (a server): ask
    monkeypatch.setattr(hooks, "idle_seconds", lambda: None)
    monkeypatch.setattr(hooks, "wait_seconds", lambda: 0.05)
    asyncio.run(hooks.ask("claude", EVENT))
    assert _st.approval_queue


def test_your_rules_decide_without_asking(data):
    rules.save_rules([{"id": "no-rm", "match": r"rm -rf", "action": "deny"}])
    out = asyncio.run(hooks.ask("codex", EVENT))
    assert out["hookSpecificOutput"]["decision"]["behavior"] == "deny"
    assert not appr.pending()


# ── Answered in the terminal ─────────────────────────────────────────────

def test_post_tool_use_withdraws_only_that_request(data, monkeypatch):
    other = {**EVENT, "tool_input": {"command": "ls"}}

    async def go():
        a = asyncio.ensure_future(hooks.ask("claude", EVENT))
        b = asyncio.ensure_future(hooks.ask("claude", other))
        elsewhere = asyncio.ensure_future(hooks.ask("claude", {**EVENT, "session_id": "zzz"}))
        while len(appr.pending()) < 3:
            await asyncio.sleep(0.01)
        assert hooks.continued("claude", {**EVENT, "hook_event_name": "PostToolUse"}) == 1
        assert await a is None
        assert len(appr.pending()) == 2
        assert hooks.continued("claude", {"hook_event_name": "Stop", "session_id": "abc"}) == 1
        assert await b is None
        assert [p["details"] for p in appr.pending()] and appr.pending()[0]["status"] == "pending"
        appr.resolve(appr.pending()[0]["id"], "approved")
        return await elsewhere
    assert asyncio.run(go())["hookSpecificOutput"]["decision"]["behavior"] == "allow"
    statuses = sorted(r["status"] for r in _st.approval_queue.values())
    assert statuses == ["approved", "withdrawn", "withdrawn"]
    assert any(e.get("action") == "withdrawn" for e in audit.read(limit=50))


def test_hook_that_stops_waiting_withdraws_its_request(data):
    calls = {"n": 0}

    async def gone():
        calls["n"] += 1
        return calls["n"] > 1
    out = asyncio.run(hooks.ask("codex", EVENT, gone=gone))
    assert out is None
    assert list(_st.approval_queue.values())[0]["status"] == "withdrawn"


def test_withdraw_only_pending(data):
    req = appr.create_request("", "terminal_permission", "x")
    assert appr.resolve(req["id"], "approved")
    assert not appr.withdraw(req["id"])
    assert req["status"] == "approved"


# ── The real hook command, with curl ──────────────────────────────────────

@pytest.mark.skipif(not shutil.which("curl"), reason="needs curl")
def test_hook_command_with_curl(data, monkeypatch):
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["path"] = self.path
            seen["auth"] = self.headers.get("Authorization")
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            body = json.dumps({"hookSpecificOutput": {"decision": {"behavior": "allow"}}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(_st, "gate_url", f"http://127.0.0.1:{server.server_port}")
        assert hooks.set_installed("claude", True) is None
        cmd = _read(hooks.claude_settings_path())["hooks"]["PermissionRequest"][0]["hooks"][0]["command"]
        out = subprocess.run(cmd, shell=True, input=json.dumps(EVENT), capture_output=True, text=True, timeout=20)
        assert out.returncode == 0
        assert json.loads(out.stdout)["hookSpecificOutput"]["decision"]["behavior"] == "allow"
        assert seen["path"] == "/agent-hooks/claude/permission"
        assert seen["auth"] == f"Bearer {hooks.token()}"
        assert seen["body"]["tool_input"] == {"command": "rm -rf build"}
    finally:
        server.shutdown()
        server.server_close()

    # RAPR closed: no output, no error; the terminal decides
    out = subprocess.run(cmd, shell=True, input=json.dumps(EVENT), capture_output=True, text=True, timeout=20)
    assert (out.returncode, out.stdout) == (0, "")


# ── Through the web app: only this computer, only with the hook key ───────

def test_routes_need_localhost_and_the_key(data, monkeypatch):
    from fastapi.testclient import TestClient
    from helm.web_routes import app
    web = sys.modules["helm.web_routes.app"]     # the module; the package's "app" is the FastAPI object

    question = {**EVENT, "tool_name": "AskUserQuestion"}
    key = {"Authorization": f"Bearer {hooks.token()}"}
    client = TestClient(app)
    monkeypatch.setattr(web, "_is_localhost", lambda request: True)
    assert client.post("/agent-hooks/claude/permission", json=question).status_code == 401
    assert client.post("/agent-hooks/claude/permission", json=question,
                       headers={"Authorization": "Bearer wrong"}).status_code == 401

    r = client.post("/agent-hooks/claude/permission", json=question, headers=key)
    assert (r.status_code, r.content) == (200, b"")
    r = client.post("/agent-hooks/claude/continued", json={"hook_event_name": "Stop", "session_id": "abc"}, headers=key)
    assert (r.status_code, r.content) == (200, b"")
    assert client.post("/agent-hooks/gemini/permission", json=question, headers=key).status_code == 404

    # the right key from anywhere else (e.g. through the cloud tunnel's address) is still refused
    monkeypatch.setattr(web, "_is_localhost", lambda request: False)
    assert client.post("/agent-hooks/claude/permission", json=question, headers=key).status_code == 401
