"""What each message changed in the project, and undoing it (helm/turn_changes.py)."""
import asyncio
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest  # noqa: E402

from helm import turn_changes as tc  # noqa: E402


def git(repo, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=repo,
                          check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q")
    (r / "a.txt").write_text("one\ntwo\n")
    (r / "gone.txt").write_text("bye\n")
    (r / ".gitignore").write_text(".env\nbig/\n")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "start")
    return r


def turn(repo, work, monkeypatch=None):
    """Run `work` as if an AI did it, and return (session, turn)."""
    sess = {"id": "s1", "name": "Codex #1", "ai": "codex", "cwd": str(repo), "status": "running"}

    async def go():
        t = await tc.begin(sess, "do it", "web")
        work()
        await tc.finish(sess, t, "web")
    asyncio.run(go())
    return sess, (sess.get("_turns") or [None])[-1]


def undo(sess, t, undone=True):
    asyncio.run(tc.set_undone(sess, t, undone))


def files(t):
    return {f["path"]: f["status"] for f in t["files"]}


def test_only_what_the_ai_changed_is_listed_and_undone(repo):
    (repo / "a.txt").write_text("one\ntwo\nmine\n")       # your work, not committed
    (repo / "mine.txt").write_text("mine\n")
    git(repo, "add", "mine.txt")
    staged = git(repo, "status", "--porcelain")

    def work():
        (repo / "a.txt").write_text("one\nTWO\nmine\n")
        (repo / "gone.txt").unlink()
        (repo / "new dir").mkdir()
        (repo / "new dir" / "né w.txt").write_text("hi\n")
    sess, t = turn(repo, work)
    assert files(t) == {"a.txt": "modified", "gone.txt": "deleted", "new dir/né w.txt": "added"}
    d = tc.file_diff(t, "a.txt")["diff"]
    assert "-two" in d and "+TWO" in d and "+mine" not in d

    undo(sess, t)
    assert (repo / "a.txt").read_text() == "one\ntwo\nmine\n"
    assert (repo / "gone.txt").read_text() == "bye\n"
    assert not (repo / "new dir").exists()
    assert git(repo, "status", "--porcelain") == staged    # nothing staged or unstaged for you

    undo(sess, t, False)                                   # and put them back
    assert "TWO" in (repo / "a.txt").read_text()
    assert (repo / "new dir" / "né w.txt").read_text() == "hi\n"
    assert not (repo / "gone.txt").exists()


def test_a_file_edited_since_stops_the_undo(repo):
    def work():
        (repo / "a.txt").write_text("ai\n")
        (repo / "b.txt").write_text("ai\n")
    sess, t = turn(repo, work)
    (repo / "a.txt").write_text("ai, then me\n")
    with pytest.raises(tc.CantUndo, match="a.txt"):
        undo(sess, t)
    assert (repo / "a.txt").read_text() == "ai, then me\n"
    assert (repo / "b.txt").exists() and t["undone"] is False


def test_gitignore_changes_never_delete_your_files(repo):
    """Un-ignoring .env makes it look new to git; undo must not remove it."""
    (repo / ".env").write_text("SECRET=1\n")
    (repo / "big").mkdir()
    (repo / "big" / "data.bin").write_text("data\n")
    (repo / "notes.txt").write_text("notes\n")
    sess, t = turn(repo, lambda: (repo / ".gitignore").write_text("notes.txt\n"))
    assert files(t) == {".gitignore": "modified"}
    undo(sess, t)
    assert (repo / ".env").exists() and (repo / "big" / "data.bin").exists() and (repo / "notes.txt").exists()
    assert (repo / ".gitignore").read_text() == ".env\nbig/\n"


def test_undo_doesnt_overwrite_a_file_you_made_since(repo):
    sess, t = turn(repo, lambda: (repo / "gone.txt").unlink())
    (repo / "gone.txt").write_text("a new one of mine\n")
    with pytest.raises(tc.CantUndo, match="gone.txt"):
        undo(sess, t)
    assert (repo / "gone.txt").read_text() == "a new one of mine\n"


def test_windows_line_endings_and_binary_files_come_back_exactly(repo):
    crlf, blob = b"a\r\nb\r\n", bytes(range(256))
    (repo / "crlf.txt").write_bytes(crlf)
    (repo / "x.bin").write_bytes(blob)

    def work():
        (repo / "crlf.txt").write_bytes(b"changed\r\n")
        (repo / "x.bin").write_bytes(b"\0\1")
    sess, t = turn(repo, work)
    assert [f["binary"] for f in t["files"] if f["path"] == "x.bin"] == [True]
    undo(sess, t)
    assert (repo / "crlf.txt").read_bytes() == crlf and (repo / "x.bin").read_bytes() == blob


def test_a_subfolder_session_and_a_repo_without_commits(tmp_path):
    r = tmp_path / "fresh"
    (r / "sub").mkdir(parents=True)
    git(r, "init", "-q")
    sess, t = turn(r / "sub", lambda: (r / "sub" / "n.txt").write_text("n\n"))
    assert files(t) == {"sub/n.txt": "added"}
    assert "+n" in tc.file_diff(t, "sub/n.txt")["diff"]
    undo(sess, t)
    assert not (r / "sub" / "n.txt").exists()


def test_nothing_to_show(repo, tmp_path, monkeypatch):
    assert turn(repo, lambda: None)[1] is None                       # no change
    plain = tmp_path / "plain"
    plain.mkdir()
    assert turn(plain, lambda: (plain / "f").write_text("x"))[1] is None   # not a git repo
    monkeypatch.setenv("TURN_REVIEW", "0")
    assert turn(repo, lambda: (repo / "z").write_text("x"))[1] is None     # turned off


def test_a_project_with_huge_new_files_isnt_snapshotted(repo, monkeypatch):
    monkeypatch.setattr(tc, "MAX_NEW_BYTES", 10)
    monkeypatch.setattr(tc, "_skip", set())
    (repo / "video.mp4").write_text("x" * 50)
    assert turn(repo, lambda: (repo / "a.txt").write_text("x"))[1] is None


def test_no_undo_while_an_ai_works_in_the_project(repo, monkeypatch):
    import helm.state as st
    sess, t = turn(repo, lambda: (repo / "a.txt").write_text("x\n"))
    monkeypatch.setattr(st, "sessions", {"s2": {"name": "Claude #2", "ai": "claude", "busy": True,
                                                "cwd": str(repo)}})
    with pytest.raises(tc.CantUndo, match="Claude #2"):
        undo(sess, t)
    sess["_lock"] = asyncio.Lock()

    async def locked():
        async with sess["_lock"]:
            await tc.set_undone(sess, t, True)
    with pytest.raises(tc.CantUndo, match="still working"):
        asyncio.run(locked())
    assert (repo / "a.txt").read_text() == "x\n"


WRITES = '''#!{py}
import sys
sys.stdin.read()
open("made.txt", "w").write("by codex\\n")
open("a.txt", "w").write("changed\\n")
print("done")
'''


def test_a_message_through_rapr_shows_a_card_and_the_routes_work(rapr):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from helm.web_routes.turn_routes import router
    project = rapr.root / "project"
    git(project, "init", "-q")
    (project / "a.txt").write_text("one\n")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "start")
    (rapr.fake_dir / "bin" / "codex").write_text(WRITES.format(py=sys.executable))
    sess = rapr.session("codex")
    rapr.send("change things", sess)

    cards = [m for m in rapr.tab.sent if m.get("changes")]
    assert len(cards) == 1
    c = cards[0]["changes"]
    assert (c["count"], c["added"], c["removed"], c["undone"]) == (2, 2, 1, False)
    # The old "git diff --stat" of everything uncommitted isn't shown as well.
    assert not any(text.startswith("📝 Changes:") for _, text in rapr.messages("system"))

    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    base = f"/sessions/{sess['id']}/changes/{c['turn']}"
    assert {f["path"] for f in client.get(base).json()["files"]} == {"a.txt", "made.txt"}
    assert "+changed" in client.get(base + "/file", params={"path": "a.txt"}).json()["diff"]
    assert client.get(base + "/file", params={"path": "../../etc/passwd"}).status_code == 404
    assert client.post(base + "/undo").json()["undone"] is True
    assert (project / "a.txt").read_text() == "one\n" and not (project / "made.txt").exists()
    assert rapr.events("turn_changes")[-1]["changes"]["undone"] is True
    assert client.post(base + "/redo").json()["undone"] is False
    (project / "a.txt").write_text("me\n")
    r = client.post(base + "/undo")
    assert r.status_code == 409 and "a.txt" in r.json()["error"]
    assert client.get(f"/sessions/{sess['id']}/changes/nope").status_code == 404


def test_an_edit_right_after_a_checkout_is_seen(repo):
    """Same second, same size: git tells these apart by the date of its index file."""
    import time
    time.sleep(1.05 - time.time() % 1)                    # start of a second
    (repo / "a.txt").write_text("ONE\nTWO\n")
    git(repo, "add", "a.txt")
    (repo / "a.txt").write_text("one\ntwo\n")
    time.sleep(1.05)
    assert tc.changed_files(str(repo), git(repo, "write-tree").strip(), tc.snapshot(str(repo)))
