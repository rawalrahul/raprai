"""The web UI works in a real browser (headless Chromium, through Playwright).

The safety net for splitting frontend2/js/complete.js (docs/code-health-plan.md,
step B1): a function that moves to the wrong file or loads too late shows up
here as a page error, a missing handler or a chat that stops working.

Runs in CI's "ui" job. Skipped where Playwright isn't installed.
"""
import os
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


# Stands in for the Codex CLI: runs the shell command after the last "RUN:" of its prompt.
FAKE_CODEX = '''#!{py}
import re, subprocess, sys
prompt = " ".join(sys.argv[1:]) + ("" if sys.stdin.isatty() else sys.stdin.read())
found = re.findall(r"RUN:([^\\n]*)", prompt)
if found:
    subprocess.run(["sh", "-c", found[-1]], stdin=subprocess.DEVNULL)
'''


@pytest.fixture(scope="module")
def rapr_url(tmp_path_factory):
    data = tmp_path_factory.mktemp("data")
    (data / ".env").write_text("RAPR_HEADLESS=1\n")
    (data / "bin").mkdir()
    (data / "skills").mkdir()
    fake = data / "bin" / "codex"
    fake.write_text(FAKE_CODEX.format(py=sys.executable))
    fake.chmod(0o755)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # No PIN: some tests set PIN_* in os.environ, and a PIN would send the page to /login.
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("PIN_")},
           "RAPR_HEADLESS": "1", "RAPR_DATA_DIR": str(data), "HOME": str(data),   # separate copies go there
           "PATH": f"{data / 'bin'}{os.pathsep}{os.environ['PATH']}",
           "SKILLS_DIR": str(data / "skills"),      # new skills don't land in the repo
           "AI_AUTO_SWITCH": "0",                   # only the fake Codex answers
           "RAPR_LIVE_PROGRESS": "0",               # it has no --json, so it would run twice
           "WEB_HOST": "127.0.0.1", "WEB_PORT": str(port),
           "OUTPUT_IDLE_TIMEOUT": "0.5",            # a shell reply is done after 0.5s of quiet
           "RAPR_RATE_LIMIT": "2000"}               # every test loads the page (~25 API calls)
    log = open(data / "server.log", "w")
    proc = subprocess.Popen([sys.executable, "web_app.py"], cwd=ROOT, env=env,
                            stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(120):
            try:
                urllib.request.urlopen(url + "/health", timeout=1)
                break
            except OSError:
                if proc.poll() is not None:
                    break
                time.sleep(0.5)
        else:
            pytest.fail("RAPR didn't start: " + (data / "server.log").read_text()[-2000:])
        if proc.poll() is not None:
            pytest.fail("RAPR exited: " + (data / "server.log").read_text()[-2000:])
        yield url
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        log.close()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def page(browser, rapr_url):
    """The UI, loaded, with every page error and failed request collected."""
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.problems = []
    page.on("pageerror", lambda e: page.problems.append(f"page error: {e}"))
    page.on("console", lambda m: m.type == "error" and page.problems.append(f"console: {m.text}"))
    page.on("response", lambda r: r.status >= 400 and page.problems.append(f"{r.status} {r.url}"))
    page.goto(rapr_url, wait_until="networkidle")
    yield page
    page.close()


def test_the_page_loads_without_errors(page):
    page.wait_for_timeout(1000)                     # late scripts and the first state message
    assert page.problems == []


def test_the_fonts_ship_with_rapr(page):
    """Inter and JetBrains Mono load from RAPR itself, not Google Fonts."""
    loaded = page.evaluate("""async () => [
        (await document.fonts.load('16px Inter')).length,
        (await document.fonts.load('16px "JetBrains Mono"')).length]""")
    assert loaded == [1, 1]
    assert page.problems == []


def test_every_button_calls_a_function_that_exists(page):
    missing = page.evaluate(r"""() => {
        const names = new Set();
        for (const el of document.querySelectorAll('[onclick],[onchange],[oninput],[onkeydown],[onsubmit]'))
            for (const a of ['onclick', 'onchange', 'oninput', 'onkeydown', 'onsubmit']) {
                const code = el.getAttribute(a) || '';
                for (const m of code.matchAll(/(?:^|[;\s(!&|])([A-Za-z_$][\w$]*)\s*\(/g)) names.add(m[1]);
            }
        const builtins = ['if', 'event', 'return', 'function', 'alert', 'confirm', 'setTimeout', 'fetch'];
        return [...names].filter(n => !builtins.includes(n) && typeof window[n] !== 'function').sort();
    }""")
    assert missing == []


def test_a_message_goes_to_the_session_and_its_reply_shows(page):
    page.evaluate("cmd('new_session:shell')")
    page.wait_for_function("() => _focusedId !== null", timeout=10000)
    page.fill("#inp", "echo PONYTAIL-$((40+2))")
    page.press("#inp", "Enter")
    page.wait_for_selector("text=PONYTAIL-42", timeout=20000)
    assert page.problems == []


def test_the_agent_builder_opens_and_adds_a_step(page):
    """The builder's code is spread over agents.js and the agent_*.js files it loads."""
    page.evaluate("openAgentBuilder(null)")
    page.wait_for_selector("#agent-builder-wrapper.open", timeout=5000)
    workers = "_builderNodes.filter(n => (n.type || 'ai') !== 'manager').length"
    before = page.evaluate(workers)
    page.evaluate("agentAddNode()")                 # the first step also adds the manager step
    assert page.evaluate(workers) == before + 1
    page.wait_for_selector(".agent-mic-btn", state="attached", timeout=5000)
    page.evaluate("closeAgentBuilder()")
    assert page.problems == []


def test_kelvin_draws_and_switches_to_still(page):
    """Kelvin's drawing is in kelvin.js and his moods in kelvin_ui.js; the still
    switch has to reach the drawing code."""
    assert page.locator("#kelvin-header svg").count() == 1
    page.evaluate("""() => {
        window.__still = [];
        const real = Kelvin.setStill;
        Kelvin.setStill = v => { window.__still.push(v); real(v); };
    }""")
    page.evaluate("KelvinUI.setMode('still')")
    assert page.evaluate("document.documentElement.dataset.kelvin") == "still"
    page.evaluate("KelvinUI.setMode('animated')")
    assert page.evaluate("window.__still") == [True, False]
    assert page.problems == []


def test_the_packages_panel_lists_and_switches_tabs(page):
    """The panel's code is spread over packages.js and the packages_*.js files."""
    page.evaluate("togglePackagesPanel()")
    page.wait_for_selector("button.rp-tab:has-text('Browse')", state="visible", timeout=5000)
    page.evaluate("loadPackagesSection()")
    page.wait_for_function("() => !document.querySelector('#rp-list .rp-loading')", timeout=10000)
    page.click("button.rp-tab:has-text('Browse')")
    page.wait_for_function("() => _rpTab === 'browse'", timeout=5000)
    page.wait_for_timeout(1000)
    page.click("button.rp-tab:has-text('Installed')")
    page.wait_for_timeout(1000)
    assert page.problems == []



def test_page_reloads_itself_when_its_files_failed_to_load(browser, rapr_url):
    """RAPR still starting (e.g. after an update) can leave the page loaded without its
    CSS and JS: a bare page stuck on "Loading…". It must reload until they arrive."""
    ctx = browser.new_context(service_workers="block")
    page = ctx.new_page()
    failed = set()

    def fail_first_time(route):                   # the first load misses a CSS and a JS file
        name = route.request.url.split("?")[0].rsplit("/", 1)[-1]
        if name in failed:
            route.continue_()
        else:
            failed.add(name)
            route.abort()

    page.route("**/css/design-system.css*", fail_first_time)
    page.route("**/js/core.js*", fail_first_time)
    try:
        page.goto(rapr_url, wait_until="load")
        ready = "() => getComputedStyle(document.documentElement).getPropertyValue('--font-sans') !== ''" \
                " && typeof connect === 'function'"
        for _ in range(30):                       # the page's CSP blocks wait_for_function's eval
            try:
                if page.evaluate(ready):
                    break
            except sync_api.Error:                # evaluated mid-reload
                pass
            page.wait_for_timeout(500)
        else:
            pytest.fail("the page never reloaded with its CSS and JS")
    finally:
        ctx.close()


def test_settings_shows_the_telegram_status(page):
    """No bot set up in the test server: Settings says so, and how to fix it."""
    page.evaluate("() => openSettings()")
    status = page.locator("#tg-status")
    sync_api.expect(status).to_have_text("Not set up", timeout=5000)
    sync_api.expect(page.locator("#tg-msg")).to_contain_text("/setup")


def _codex_in(page, cwd):
    page.evaluate("localStorage.setItem('helmOnboarded', '1')")      # no welcome tour in the way
    page.reload(wait_until="networkidle")
    before = page.evaluate("() => _focusedId")
    page.evaluate("c => cmd('new_session:codex|' + c)", str(cwd))
    page.wait_for_function("b => _focusedId !== null && _focusedId !== b", arg=before, timeout=10000)


def _say(page, text):
    page.fill("#inp", text)
    page.press("#inp", "Enter")


def test_messages_wait_while_the_ai_works(page, tmp_path):
    _codex_in(page, tmp_path)
    _say(page, "RUN:sleep 4; echo FIRST-$((40+1))")
    sync_api.expect(page.locator("#send")).to_have_attribute("data-mode", "stop", timeout=5000)
    _say(page, "RUN:echo SECOND-$((40+2))")
    _say(page, "RUN:echo EDITME")
    _say(page, "RUN:echo REMOVEME-$((40+4))")
    rows = page.locator("#queue-list .queue-row")
    sync_api.expect(rows).to_have_count(3)
    rows.nth(2).get_by_role("button", name="Remove this message").click()
    sync_api.expect(rows).to_have_count(2)
    rows.nth(1).get_by_role("button", name="Edit").click()
    sync_api.expect(page.locator("#inp")).to_have_value("RUN:echo EDITME")
    sync_api.expect(rows).to_have_count(1)
    page.wait_for_selector("text=SECOND-42", timeout=20000)
    sync_api.expect(page.locator("#queue-list")).to_be_hidden()
    assert page.locator("text=REMOVEME-44").count() == 0

    page.fill("#inp", "")                           # ↑ brings back what was sent, newest first
    page.press("#inp", "ArrowUp")
    sync_api.expect(page.locator("#inp")).to_have_value("RUN:echo SECOND-$((40+2))")
    page.press("#inp", "ArrowUp")
    sync_api.expect(page.locator("#inp")).to_have_value("RUN:sleep 4; echo FIRST-$((40+1))")
    page.press("#inp", "ArrowDown")
    page.press("#inp", "ArrowDown")
    sync_api.expect(page.locator("#inp")).to_have_value("")
    assert page.problems == []


def test_a_messages_changes_can_be_reviewed_and_undone(page, tmp_path):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                       cwd=tmp_path, check=True, capture_output=True)
    note = tmp_path / "note.txt"
    note.write_text("one\ntwo\n")
    git("init"), git("add", "."), git("commit", "-m", "start")
    _codex_in(page, tmp_path)
    _say(page, "RUN:echo '<b>three</b>' >> note.txt; echo hi > new.txt")
    card = page.locator(".turn-card")
    sync_api.expect(card).to_contain_text("2 files changed", timeout=20000)
    card.get_by_role("button", name="Review").click()
    review = page.locator("#changes-modal")
    sync_api.expect(review.locator(".turn-diff .add")).to_have_text(["+hi", "+<b>three</b>"])
    review.get_by_role("button", name="Undo").click()
    sync_api.expect(review.get_by_role("button", name="Redo")).to_be_visible()
    assert note.read_text() == "one\ntwo\n" and not (tmp_path / "new.txt").exists()
    page.keyboard.press("Escape")
    sync_api.expect(review).to_have_count(0)
    sync_api.expect(card).to_contain_text("Undone")
    page.reload(wait_until="networkidle")            # the card is still there, still undone
    card.get_by_role("button", name="Redo").click()
    sync_api.expect(card.get_by_role("button", name="Undo")).to_be_visible()
    assert "three" in note.read_text() and (tmp_path / "new.txt").exists()
    assert page.problems == []


def _git_project(folder):
    subprocess.run("git init -q -b main && git config user.name t && git config user.email t@example.com && "
                   "echo one > note.txt && git add . && git commit -qm start",
                   shell=True, cwd=folder, check=True)


def _log(folder, *args):
    return subprocess.run(["git", "log", "--format=%s", *args], cwd=folder, check=True, capture_output=True,
                          text=True).stdout.split("\n")[:-1]


def test_commit_from_the_app(page, tmp_path):
    _git_project(tmp_path)
    _codex_in(page, tmp_path)
    _say(page, "RUN:echo two >> note.txt; echo hi > '<b>new.txt'; echo hi > skip.txt")
    page.wait_for_selector(".turn-card", timeout=20000)
    page.locator("#git-btn").click()
    box = page.locator("#git-modal")
    sync_api.expect(box.locator(".git-files .git-file")).to_have_count(3)
    box.locator(".git-file", has_text="skip.txt").locator("input").uncheck()
    box.get_by_label("Message").fill("Second line")
    box.get_by_label("New branch").fill("second")
    sync_api.expect(box.get_by_role("button", name="Commit & push")).to_have_count(0)     # no remote
    box.get_by_role("button", name="Commit", exact=True).click()
    sync_api.expect(box.locator(".git-said")).to_have_text("Committed 2 files to second.", timeout=10000)
    page.keyboard.press("Escape")
    sync_api.expect(box).to_have_count(0)
    assert _log(tmp_path, "second") == ["Second line", "start"] and _log(tmp_path, "main") == ["start"]
    assert page.problems == []


def test_a_chat_in_a_separate_copy(page, tmp_path):
    _git_project(tmp_path)
    _codex_in(page, tmp_path)
    before = page.evaluate("() => _focusedId")
    page.locator("#ai-picker").click()
    page.locator("#new-in-copy").check()
    page.locator('.ai-menu-item[data-new-ai="codex"]').click()
    page.wait_for_function("b => _focusedId !== b", arg=before, timeout=15000)
    sync_api.expect(page.locator("#copy-tag")).to_be_visible()
    _say(page, "RUN:echo two > note.txt")
    page.wait_for_selector(".turn-card", timeout=20000)
    assert (tmp_path / "note.txt").read_text() == "one\n"
    page.locator("#git-btn").click()
    page.locator("#git-modal").get_by_role("button", name="Add to project").click()
    sync_api.expect(page.locator("#git-modal .git-said")).to_contain_text("Added 1 changed file", timeout=10000)
    assert (tmp_path / "note.txt").read_text() == "two\n"
    copy = page.locator("#cwd-display").inner_text()
    page.keyboard.press("Escape")
    page.evaluate("cmd('delete_session')")
    page.wait_for_function("b => _focusedId === b || _focusedId === null", arg=before, timeout=10000)
    deadline = time.time() + 10
    while os.path.exists(copy) and time.time() < deadline:
        time.sleep(0.1)
    assert ".rapr-copies" in copy and not os.path.exists(copy)
    assert page.problems == []


def test_switch_a_chat_to_another_ai(page, tmp_path):
    _codex_in(page, tmp_path)
    page.locator("#ai-picker").click()
    page.locator("#switch-ai summary").click()
    page.locator("#switch-ai-list").get_by_role("menuitem", name="Shell").click()
    sync_api.expect(page.locator("#ai-label")).to_contain_text("Shell", timeout=5000)
    _say(page, "pwd")
    sync_api.expect(page.locator("#messages")).to_contain_text(f"{tmp_path}\n", timeout=10000)
    page.locator("#ai-picker").click()
    page.locator("#switch-ai summary").click()
    page.locator("#switch-ai-list").get_by_role("menuitem", name="Codex", exact=False).first.click()
    sync_api.expect(page.locator("#ai-label")).to_contain_text("Codex", timeout=5000)
    assert page.problems == []


def test_a_message_that_hit_the_usage_limit_shows_when_it_continues(page, tmp_path):
    _codex_in(page, tmp_path)
    _say(page, "RUN:test -f go && echo ALL-$((40+2)) || echo \"You've hit your usage limit. It resets in 2 hours.\"")
    box = page.locator("#queue-list")
    sync_api.expect(box.locator(".queue-head")).to_contain_text("reached its usage limit. Continues at", timeout=20000)
    (tmp_path / "go").touch()
    box.get_by_role("button", name="Try now").click()
    page.wait_for_selector("text=ALL-42", timeout=20000)
    sync_api.expect(box).to_be_hidden()
    assert page.problems == []
