"""Kelvin, always around: starts with Windows, stays awake while you're at your
PC, speaks up in a bubble, and answers when you click him (no screen needed)."""
import asyncio
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import helm.autostart as au
import helm.desktop_kelvin as dk
import helm.kelvin_voice as kv
from helm.kelvin_status import KelvinStatus

ROOT = Path(__file__).resolve().parent.parent


# ── Start with Windows ───────────────────────────────────────────────────────

def test_powershell_install_starts_through_its_launcher_in_the_background(tmp_path):
    app = tmp_path / "rapr-ai" / "app"
    app.mkdir(parents=True)
    (tmp_path / "rapr-ai" / "launch.pyw").write_text("")
    scripts = tmp_path / "venv" / "Scripts"
    scripts.mkdir(parents=True)
    (scripts / "python.exe").write_text("")
    (scripts / "pythonw.exe").write_text("")
    cmd = au.command(str(scripts / "python.exe"), root=app, bundled=False)
    assert cmd == f'"{scripts / "pythonw.exe"}" "{tmp_path / "rapr-ai" / "launch.pyw"}" --background'


def test_other_installs_start_in_the_background_too(tmp_path):
    assert au.command(r"C:\RAPR\RAPR AI.exe", root=tmp_path, bundled=True) == '"C:\\RAPR\\RAPR AI.exe" --background'
    cmd = au.command("/usr/bin/python3", root=tmp_path, bundled=False)
    assert cmd == f'"/usr/bin/python3" "{tmp_path / "web_app.py"}" --background'


def test_old_entries_that_skip_the_launcher_get_fixed():
    wanted = r'"C:\x\venv\Scripts\pythonw.exe" "C:\x\launch.pyw" --background'
    old = r'"C:\x\venv\Scripts\pythonw.exe" "C:\x\app\web_app.py"'
    assert au.needs_repair(old, wanted)
    assert not au.needs_repair(wanted, wanted)
    assert not au.needs_repair(None, wanted)          # nothing there: nothing to fix


def test_background_start_is_recognised(monkeypatch):
    monkeypatch.delenv("RAPR_BACKGROUND", raising=False)
    assert au.started_in_background(["web_app.py", "--background"])
    assert not au.started_in_background(["web_app.py"])
    monkeypatch.setenv("RAPR_BACKGROUND", "1")
    assert au.started_in_background(["web_app.py"])


def test_on_by_default_once_and_your_choice_sticks(monkeypatch, tmp_path):
    monkeypatch.setattr(au, "user_data_dir", lambda: tmp_path)
    assert au._load_choice() is None
    assert au.should_turn_on(None, False)
    assert not au.should_turn_on(None, True)          # RAPR_NO_AUTOSTART=1
    au._save_choice(False)
    assert au._load_choice() is False
    assert not au.should_turn_on(au._load_choice(), False)   # turned off: never back on


def test_opt_out(monkeypatch):
    monkeypatch.setenv("RAPR_NO_AUTOSTART", "1")
    assert au.opted_out()
    monkeypatch.setenv("RAPR_NO_AUTOSTART", "")
    assert not au.opted_out()


def test_nothing_happens_off_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(au.sys, "platform", "linux")
    monkeypatch.setattr(au, "user_data_dir", lambda: tmp_path)
    assert au.ensure_default() is False
    assert au.set_enabled(True) is False
    assert au._load_choice() is None


def test_launcher_and_app_honour_background():
    ps1 = (ROOT / "scripts" / "install-windows.ps1").read_text(encoding="utf-8")
    assert "'--background' in sys.argv" in ps1 and "RAPR_BACKGROUND" in ps1
    web = (ROOT / "web_app.py").read_text(encoding="utf-8")
    assert "started_in_background()" in web
    tray = (ROOT / "helm" / "tray.py").read_text(encoding="utf-8")
    assert "autostart.ensure_default()" in tray and "winreg" not in tray
    assert "CurrentVersion\\Run' -Name 'RAPR AI'" in ps1           # rapr uninstall removes it


def test_autostart_tip_only_once(monkeypatch, tmp_path):
    import helm.kelvin_tips as tips
    monkeypatch.setattr(tips, "user_data_dir", lambda: tmp_path)
    shown = []
    notify = lambda title, msg: shown.append(title)  # noqa: E731
    assert tips.autostart_on_tip(notify) is True
    assert tips.autostart_on_tip(notify) is False
    assert shown == ["Kelvin starts with Windows"]


# ── Awake while you're there ─────────────────────────────────────────────────

def test_kelvin_stays_awake_while_you_use_the_pc():
    st = KelvinStatus()
    later = time.time() + dk.SLEEP_AFTER_SECONDS + 60       # the AIs have been quiet a long time
    assert dk.pet_mood(st, later, away=5) == "idle"          # ...but you're at the keyboard
    assert dk.pet_mood(st, later, away=dk.SLEEP_AFTER_SECONDS + 1) == "sleeping"
    st.observe({"type": "thinking", "active": True, "session_id": "a"})
    assert dk.pet_mood(st, away=dk.SLEEP_AFTER_SECONDS + 1) == "thinking"   # never naps mid-task


def test_away_time_is_unknown_off_windows(monkeypatch):
    monkeypatch.setattr(dk.sys, "platform", "linux")
    assert dk.user_away_seconds() is None


def test_kelvin_comes_out_to_speak_in_working_mode():
    assert not dk.should_show("working", "idle", False)
    assert dk.should_show("working", "idle", False, speaking=True)
    assert not dk.should_show("off", "idle", False, speaking=True)
    assert not dk.should_show("always", "idle", True, speaking=True)    # on a break


# ── What he says ─────────────────────────────────────────────────────────────

def _brief(trigger, titles, new=None):
    b = {"id": "b1", "trigger": trigger, "items": [{"title": t, "status": "open"} for t in titles]}
    if new is not None:
        b["new"] = new
    return {"type": "brief", "brief": b}


def test_morning_brief_and_check_ins():
    say = kv.line_for(_brief("schedule", ["Reply to Priya about the contract", "Sign the form"]), True)
    assert say.text == "Your brief is in: 2 things need you. First: Reply to Priya about the contract"
    assert say.kind == "brief" and say.open_path == "/#needs" and say.linger is None
    one = kv.line_for(_brief("schedule", ["Sign the form"]), False)
    assert one.text.startswith("Your brief is in: 1 thing needs you.")
    empty = kv.line_for(_brief("schedule", []), False)
    assert "Nothing needs you" in empty.text and empty.linger
    assert kv.line_for(_brief("check-in", ["x"], new=0), False) is None      # nothing new: quiet
    assert kv.line_for(_brief("check-in", ["x", "y"], new=1), False).text.startswith("Check-in: 1 new thing")
    assert kv.line_for(_brief("manual", ["x"]), False) is None               # you ran it yourself


def test_approvals_and_taking_them_back():
    say = kv.line_for({"type": "approval_request", "approval": {"id": "r1", "description": "Send email to Sam"}}, True)
    assert say.text == "Needs your OK: Send email to Sam" and say.key == "r1"
    assert kv.takes_back({"type": "approval_resolved", "approval": {"id": "r1"}}, say)
    assert not kv.takes_back({"type": "approval_resolved", "approval": {"id": "r2"}}, say)
    assert not kv.takes_back({"type": "approval_resolved", "approval": {"id": "r1"}}, None)


def test_finished_work_only_while_rapr_is_closed():
    msg = {"type": "message", "role": "assistant", "content": "**All 42 tests** pass now.",
           "ai": "codex", "source": "web", "session_name": "Codex 1"}
    assert kv.line_for(msg, windows_open=True) is None
    say = kv.line_for(msg, windows_open=False)
    assert say.text == "Codex 1 answered: All 42 tests pass now." and say.kind == "done" and say.linger
    assert kv.line_for(dict(msg, source="telegram"), False) is None           # you're chatting there
    assert kv.line_for(dict(msg, role="user"), False) is None
    err = kv.line_for({"type": "agent_error", "message": "Claude timed out"}, False)
    assert err.kind == "error" and "Claude timed out" in err.text
    done = kv.line_for({"type": "pipeline_update", "pipeline": {"name": "Nightly", "status": "completed"}}, False)
    assert done.text == "Nightly finished."
    assert kv.line_for({"type": "pipeline_update", "pipeline": {"status": "running"}}, False) is None


def test_short_lines():
    assert kv.short("Use `pytest`:\n```\npytest -q\n```\nthen [docs](http://x)") == "Use pytest: (code) then docs"
    long = "word " * 100
    out = kv.short(long, 50)
    assert len(out) <= 51 and out.endswith("…")
    assert kv.reply_line("").text == "Done. Open RAPR to see it."
    assert kv.reply_line("x " * 300).text.endswith("(click to read it all)")
    assert kv.reply_line("Hi!").text == "Hi!"


def test_bubble_expires():
    say = kv.Say("hi", "done", linger=10, at=100.0)
    assert not say.expired(105) and say.expired(111)
    assert not kv.Say("hi", "brief").expired(10 ** 10)    # the brief waits for you


# ── The desktop window's logic ───────────────────────────────────────────────

def test_status_passes_every_payload_to_watchers():
    st = KelvinStatus()
    seen = []
    st.watch(seen.append)
    st.observe({"type": "brief", "brief": None})
    st.observe({"type": "thinking", "active": True})
    assert [d["type"] for d in seen] == ["brief", "thinking"]


def _pet(**kw):
    st = KelvinStatus()
    return st, dk.DesktopKelvin(st, open_ui=lambda *a: None, **kw)


def _queued(pet):
    out = []
    while not pet._says.empty():
        out.append(pet._says.get_nowait())
    return out


def test_pet_queues_what_to_say_from_the_server_thread():
    st, pet = _pet(has_windows=lambda: False)
    st.observe({"type": "approval_request", "approval": {"id": "r", "description": "Merge PR 12"}})
    st.observe({"type": "message", "role": "assistant", "content": "Done", "ai": "claude"})
    says = _queued(pet)
    assert [s.kind for s in says] == ["approval", "done"]
    pet._bubble = says[0]
    st.observe({"type": "approval_resolved", "approval": {"id": "r"}})
    assert _queued(pet) == [None]                  # the approval bubble goes away


def test_answer_to_your_question_replaces_the_finished_bubble():
    st, pet = _pet(has_windows=lambda: False)
    pet._asking = True
    st.observe({"type": "message", "role": "assistant", "content": "Done", "ai": "claude"})
    assert _queued(pet) == []


def test_asking_needs_the_server_loop():
    _, pet = _pet(get_loop=lambda: None)
    say = pet.ask("what's on today?")
    assert say.kind == "error" and not pet._asking


def test_asking_runs_on_the_server_loop_and_the_reply_arrives():
    loop = asyncio.new_event_loop()
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()
    asked = []

    async def fake_ask(text):
        asked.append(text)
        return "You have **2 meetings** today."

    try:
        _, pet = _pet(get_loop=lambda: loop, ask_fn=fake_ask)
        first = pet.ask("what's on today?")
        assert first.kind == "thinking"
        deadline = time.time() + 5
        while pet._says.empty() and time.time() < deadline:
            time.sleep(0.01)
        reply = pet._says.get_nowait()
        assert reply.kind == "reply" and reply.text == "You have 2 meetings today."
        assert asked == ["what's on today?"] and not pet._asking
    finally:
        loop.call_soon_threadsafe(loop.stop)
        t.join(2)
        loop.close()


def test_take_says_without_a_screen(monkeypatch):
    _, pet = _pet()
    toasts = []
    pet.notify = lambda title, msg: toasts.append(msg)
    pet.say(kv.Say("Your brief is in", "brief"))
    pet._take_says("off", "idle", False)            # Kelvin hidden: the brief becomes a toast
    assert toasts == ["Your brief is in"] and pet._bubble is None
    pet.say(kv.Say("Codex answered: ok", "done", linger=60))
    pet._take_says("off", "idle", False)            # ...other news waits for the app
    assert pet._bubble is None
    pet.say(kv.Say("Codex answered: ok", "done", linger=60))
    pet._take_says("always", "idle", False)
    assert pet._bubble.text == "Codex answered: ok"
    pet._bubble.at -= 120
    pet._take_says("always", "idle", False)         # lingered long enough
    assert pet._bubble is None


def test_ask_prefixes_kelvin(monkeypatch):
    import helm.mention_router as mr
    got = []

    async def fake_route(text, channel):
        got.append((text, channel))
        return "hi"

    monkeypatch.setattr(mr, "route", fake_route)
    assert asyncio.run(kv.ask("what's the date?")) == "hi"
    assert asyncio.run(kv.ask("@kelvin ping")) == "hi"
    assert asyncio.run(kv.ask("   ")) == ""
    assert got == [("Hey Kelvin, what's the date?", "web"), ("@kelvin ping", "web")]
