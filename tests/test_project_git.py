"""Commit, push and pull requests from a chat, and separate copies (helm/project_git.py)."""
import asyncio
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest  # noqa: E402

import helm.state as st  # noqa: E402
from helm import project_git as pg  # noqa: E402

FAKE_GH = '''#!/bin/sh
printf '%s\\n' "$@" > "$GH_LOG"
if [ -n "$GH_FAIL" ]; then echo "$GH_FAIL" >&2; exit 1; fi
echo https://github.com/me/shop/pull/7
'''


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def shop(rapr, monkeypatch, tmp_path):
    """A project with a remote that looks like GitHub, and a session in it."""
    for k in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{k}_NAME", "t")
        monkeypatch.setenv(f"GIT_{k}_EMAIL", "t@example.com")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GH_LOG", str(tmp_path / "gh.log"))
    gh = tmp_path / "fake" / "bin" / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(0o755)
    monkeypatch.setattr(pg, "_copies", None)
    hub = tmp_path / "hub.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(hub))
    git(tmp_path, "config", "--global", f"url.{hub}.insteadOf", "https://github.com/me/shop.git")
    p = rapr.root / "project"
    git(p, "init", "-q", "-b", "main")
    (p / "a.txt").write_text("one\n")
    (p / "gone.txt").write_text("bye\n")
    (p / ".gitignore").write_text(".env\nnode_modules/\n")
    git(p, "add", "-A")
    git(p, "commit", "-qm", "start")
    git(p, "remote", "add", "origin", "https://github.com/me/shop.git")
    git(p, "push", "-qu", "origin", "main")
    # `remote get-url` applies insteadOf, so say what GitHub's address would be.
    real = pg._try
    monkeypatch.setattr(pg, "_try", lambda cwd, *a: "https://github.com/me/shop.git"
                        if a[:2] == ("remote", "get-url") and a[2] == "origin" else real(cwd, *a))
    real_git = pg._git
    monkeypatch.setattr(pg, "_git", lambda cwd, *a, **kw: "https://github.com/me/shop.git\n"
                        if a == ("remote", "get-url", "origin") else real_git(cwd, *a, **kw))
    return p


def publish(sess, files, message="Change", **kw):
    return asyncio.run(pg.publish(sess, files, message, **kw))


def change(p):
    (p / "a.txt").write_text("one\ntwo\n")
    (p / "gone.txt").unlink()
    (p / "sub").mkdir()
    (p / "sub" / "né w*.txt").write_text("new\n")


def test_commit_only_what_you_ticked(rapr, shop):
    sess = rapr.session("codex")
    change(shop)
    (shop / "staged.txt").write_text("mine\n")
    git(shop, "add", "staged.txt")
    d = pg.overview(sess)
    assert {f["path"]: f["status"] for f in d["files"]} == {
        "a.txt": "modified", "gone.txt": "deleted", "sub/né w*.txt": "added", "staged.txt": "added"}
    assert (d["branch"], d["default_branch"], d["pr_into"], d["unpushed"]) == ("main", "main", "me/shop", 0)
    r = publish(sess, ["a.txt", "gone.txt", "sub/né w*.txt"], "Tidy up\n\nMore")
    assert r == {"branch": "main", "committed": 3, "pushed": False}
    assert git(shop, "-c", "core.quotePath=false", "show", "--name-only", "--format=%s", "HEAD").split("\n") == [
        "Tidy up", "", "a.txt", "gone.txt", "sub/né w*.txt"]
    assert git(shop, "diff", "--cached", "--name-only") == "staged.txt"
    assert pg.overview(sess)["unpushed"] == 1


def test_push_and_open_a_pull_request(rapr, shop, tmp_path):
    sess = rapr.session("codex")
    change(shop)
    with pytest.raises(pg.GitError, match="branch of its own"):
        publish(sess, ["a.txt"], pr=True)
    r = publish(sess, ["a.txt"], "Add two", new_branch="two", pr=True)
    assert r["pushed"] and r["pr"] == {"url": "https://github.com/me/shop/pull/7", "created": True}
    assert git(tmp_path / "hub.git", "log", "-1", "--format=%s", "two") == "Add two"
    asked = (tmp_path / "gh.log").read_text().split("\n")
    assert asked[:8] == ["pr", "create", "--repo", "me/shop", "--head", "two", "--title", "Add two"]
    assert "- Add two" in asked and asked[asked.index("--base") + 1] == "main"
    assert git(shop, "log", "-1", "--format=%s", "main") == "start"


def test_without_gh_githubs_own_page_opens(rapr, shop, monkeypatch):
    sess = rapr.session("codex")
    change(shop)
    monkeypatch.setenv("GH_FAIL", "not logged in")
    r = publish(sess, ["a.txt"], "Add two", new_branch="two", pr=True)
    assert not r["pr"]["created"]
    assert r["pr"]["url"].startswith("https://github.com/me/shop/compare/main...two?expand=1&title=Add+two")
    monkeypatch.setenv("GH_FAIL", "a pull request for branch already exists:\nhttps://github.com/me/shop/pull/3")
    assert publish(sess, ["gone.txt"], "More", pr=True)["pr"]["url"].endswith("/pull/3")


def test_a_push_that_fails_says_the_commit_worked(rapr, shop, tmp_path):
    sess = rapr.session("codex")
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(tmp_path / "hub.git"), str(other))
    (other / "b.txt").write_text("b")
    git(other, "add", "."), git(other, "commit", "-qm", "theirs"), git(other, "push", "-q")
    change(shop)
    r = publish(sess, ["a.txt"], push=True)
    assert r["committed"] == 1 and not r["pushed"] and "newer commits" in r["problem"]
    assert git(tmp_path / "hub.git", "log", "-1", "--format=%s", "main") == "theirs"      # never forced


def test_clear_refusals(rapr, shop, tmp_path):
    sess = rapr.session("codex")
    change(shop)
    for kw, said in (({"files": ["a.txt"], "message": " "}, "short message"),
                     ({"files": ["../x"], "message": "m"}, "no changes any more"),
                     ({"files": ["a.txt"], "message": "m", "new_branch": "a b"}, "branch name"),
                     ({"files": ["a.txt"], "message": "m", "new_branch": "--force"}, "branch name")):
        with pytest.raises(pg.GitError, match=said):
            publish(sess, **kw)

    async def busy():
        async with sess["_lock"]:
            await pg.publish(sess, ["a.txt"], "m")
    with pytest.raises(pg.GitError, match="still working"):
        asyncio.run(busy())
    (tmp_path / "plain").mkdir()
    assert not pg.in_git(str(tmp_path / "plain")) and pg.in_git(str(shop / "sub"))


# ── Separate copies ──────────────────────────────────────────────────────

@pytest.fixture
def copied(rapr, shop):
    from helm.session_mgr import make_session
    (shop / "a.txt").write_text("not committed\n")
    made = pg.make_copy(str(shop))
    git(shop, "checkout", "-q", "a.txt")
    return make_session("codex", cwd=made["cwd"]), Path(made["cwd"]), made


def close(sess):
    st.sessions.pop(sess["id"])
    asyncio.run(pg.session_closed(sess))


def test_a_copy_doesnt_touch_the_project_until_you_add_it(shop, copied):
    sess, copy, made = copied
    assert made["left_out"] == 1 and (copy / "a.txt").read_text() == "one\n"
    assert pg.overview(sess)["copy"] and pg.overview(sess)["project"] == "project"
    (copy / "a.txt").write_text("one\ntwo\n")
    (copy / "new.txt").write_text("new\n")
    assert (shop / "a.txt").read_text() == "one\n"
    assert asyncio.run(pg.bring_in(sess)) == 2
    assert (shop / "a.txt").read_text() == "one\ntwo\n" and (shop / "new.txt").exists()
    assert git(shop, "diff", "--cached", "--name-only") == "" and git(shop, "branch", "--show-current") == "main"
    with pytest.raises(pg.GitError, match="already has everything"):
        asyncio.run(pg.bring_in(sess))
    (copy / "a.txt").write_text("one\ntwo\nthree\n")                 # only what's new since
    assert asyncio.run(pg.bring_in(sess)) == 1
    assert (shop / "a.txt").read_text() == "one\ntwo\nthree\n"
    close(sess)
    assert not copy.exists() and "rapr/" not in git(shop, "branch") and pg.copy_of(str(copy)) is None
    assert git(shop, "for-each-ref", "refs/rapr") == "" and st.last_cwd == str(shop)


def test_a_clash_adds_nothing(shop, copied):
    sess, copy, _ = copied
    (copy / "a.txt").write_text("theirs\n")
    (copy / "new.txt").write_text("new\n")
    (shop / "a.txt").write_text("mine\n")
    with pytest.raises(pg.GitError, match="a.txt"):
        asyncio.run(pg.bring_in(sess))
    assert (shop / "a.txt").read_text() == "mine\n" and not (shop / "new.txt").exists()
    close(sess)
    assert (copy / "a.txt").read_text() == "theirs\n"                # unsaved work stays


@pytest.mark.parametrize("ignored, stays", [(".env", True), ("node_modules/x.js", False)])
def test_files_git_ignores_count_as_unsaved_unless_they_can_be_rebuilt(copied, ignored, stays):
    sess, copy, _ = copied
    (copy / ignored).parent.mkdir(exist_ok=True)
    (copy / ignored).write_text("x")
    close(sess)
    assert copy.exists() == stays


def test_a_pushed_copy_can_go_but_a_committed_one_stays(rapr, copied, shop):
    from helm.session_mgr import make_session
    sess, copy, made = copied
    (copy / "a.txt").write_text("two\n")
    publish(sess, ["a.txt"])
    close(sess)
    assert copy.exists()
    async def reopen():                                  # inside a loop: it sends the old chat to the browser
        return make_session("codex", cwd=str(copy))
    sess = asyncio.run(reopen())
    publish(sess, [], push=True)
    close(sess)
    assert not copy.exists()


def test_a_copy_from_inside_a_copy_or_a_subfolder(shop, copied):
    _, copy, made = copied
    again = pg.make_copy(str(copy))
    assert pg.copy_of(again["cwd"])["project"] == str(shop) and again["branch"] != made["branch"]
    (shop / "web").mkdir()
    (shop / "web" / "i.html").write_text("x")
    git(shop, "add", "."), git(shop, "commit", "-qm", "web")
    assert Path(pg.make_copy(str(shop / "web"))["cwd"]).name == "web"
