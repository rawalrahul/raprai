"""Changing a chat's AI keeps the conversation (helm/ai_switch.py)."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from helm import ai_switch  # noqa: E402


def switch(sess, ai):
    return asyncio.run(ai_switch.switch(sess, ai))


def test_the_new_ai_gets_the_conversation_and_so_does_claude_when_it_comes_back(rapr):
    sess = rapr.session("claude")
    number = sess["name"].split("#")[1]
    rapr.claude_reply("I'd call it Zebra.", session_id="abc")
    rapr.send("Name my app", sess)
    assert switch(sess, "codex")
    assert sess["ai"] == "codex" and sess["name"].endswith("#" + number) and "Claude" not in sess["name"]
    rapr.reply("codex", "Made a Quagga logo.")
    rapr.send("Make a logo for it", sess)
    assert "Zebra" in rapr.prompt(rapr.calls("codex")[0])

    assert switch(sess, "claude")
    rapr.claude_reply("Nice logo.", session_id="abc")
    rapr.send("What do you think?", sess)
    rapr.send("Sure?", sess)
    back, after = (rapr.prompt(c) for c in rapr.calls("claude")[1:])
    assert "Quagga" in back and "Zebra" not in back      # only what it wasn't there for
    assert "Quagga" not in after                         # and only once


def test_clear_chat_clears_it_for_every_ai(rapr):
    sess = rapr.session("codex")
    rapr.reply("codex", "It's Zebra.")
    rapr.send("Name my app", sess)
    ai_switch.forget(sess)
    rapr.reply("codex", "Hello.")
    for ai in ("codex", "claude"):
        switch(sess, ai)
        rapr.send("And now?", sess)
        assert "Zebra" not in rapr.prompt(rapr.calls(ai)[-1])


def test_a_reopened_chats_conversation_comes_along(rapr):
    sess = rapr.session("claude")
    sess["history"] = [{"role": "user", "content": "Name my app"},
                       {"role": "assistant", "content": "Zebra", "ai": "claude"}]
    switch(sess, "gemini")
    rapr.send("Logo?", sess)
    assert "Zebra" in rapr.prompt(rapr.calls("gemini")[0])


def test_your_own_name_stays_and_an_unknown_or_busy_ai_doesnt_switch(rapr):
    sess = rapr.session("codex")
    sess["name"] = "Website"
    assert not switch(sess, "nosuchai")

    async def busy():
        async with sess["_lock"]:
            return await ai_switch.switch(sess, "claude")
    assert not asyncio.run(busy())
    assert sess["ai"] == "codex"
    sess["model"] = "gpt-x"
    assert switch(sess, "claude") and sess["name"] == "Website" and sess["model"] != "gpt-x"


def test_a_shell_starts_in_the_project_and_follows_it(rapr, tmp_path):
    from helm.ai_runner.helpers import change_cwd
    from helm.session_mgr import make_session
    sess = make_session(None, cwd=str(rapr.root / "project"))
    other = tmp_path / "it's other"
    other.mkdir()
    shell = sess["terminal"]

    def pwd():
        shell.write("pwd")
        return shell.drain(idle_timeout=0.5, no_output_timeout=5)
    try:
        assert str(rapr.root / "project") in pwd()
        import helm.state as st
        st.focused_id = sess["id"]
        assert asyncio.run(change_cwd(str(other)))
        assert str(other) in pwd()
    finally:
        shell.stop()
