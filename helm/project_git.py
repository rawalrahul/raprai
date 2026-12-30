"""
helm/project_git.py — Commit, push and pull requests from a chat, and separate copies.

Commit, push and pull request happen only when you press the button, for the files you
ticked, never with force. RAPR uses git and the GitHub CLI (gh) with your own sign-ins;
without gh it opens GitHub's own "new pull request" page, filled in.

A separate copy is a git worktree in ~/.rapr-copies on a branch of its own, so AIs in
the same project don't get in each other's way. "Add to project" brings its changes into
your project folder, uncommitted. RAPR notes what it already brought over as a ref
(refs/rapr/copy/<id>). The list of copies is project_copies.json in RAPR's data folder.
"""

import asyncio
import json
import os
import re
import shutil
import subprocess
import threading
import uuid
from pathlib import Path
from urllib.parse import urlencode

import helm.state as _st
from helm import turn_changes as tc
from helm.config import logger
from helm.subprocess_utils import hidden_kwargs

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
MAX_FILES = 2000
SLOW = 600                                 # commit and push run your git hooks, which may run tests
REBUILT = {"node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache",
           "dist", "build", "target", ".next", ".cache"}


class GitError(Exception):
    """Something to tell the user; nothing was lost."""


def _run(cwd: str, *cmd: str, stdin: str | None = None, timeout: int = 120) -> str:
    # In its own session it has no terminal, so git and ssh can't sit there asking for a password.
    own = {} if os.name == "nt" else {"start_new_session": True}
    try:
        r = subprocess.run(cmd, cwd=cwd, input=stdin or "", capture_output=True, encoding="utf-8",
                           errors="surrogateescape", timeout=timeout,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1"},
                           **own, **hidden_kwargs())
    except FileNotFoundError as exc:
        raise GitError(f"{cmd[0]} isn't installed on this computer.") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"{cmd[0]} took too long. It may be waiting for a password: "
                       "try it once in a terminal.") from exc
    if r.returncode != 0:
        said = (r.stderr.strip() or r.stdout.strip())[-600:]
        raise GitError(said.encode("utf-8", "replace").decode() or f"{cmd[0]} didn't say what went wrong.")
    return r.stdout


def _git(cwd: str, *args: str, **kw) -> str:
    return _run(cwd, "git", "-c", "core.quotePath=false", *args, **kw)


def _try(cwd: str, *args: str) -> str:
    try:
        return _git(cwd, *args).strip()
    except GitError:
        return ""


def _top(cwd: str) -> str:
    top = tc.repo_top(cwd)
    if not top:
        raise GitError("This project isn't in a git repository.")
    return top


def in_git(cwd: str) -> bool:
    """Cheap enough for every state update: no git process."""
    try:
        path = Path(cwd)
        return any((p / ".git").exists() for p in (path, *path.parents))
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Commit, push, pull request
# ---------------------------------------------------------------------------

def _files(top: str) -> list[dict]:
    if tc._too_big(top):
        raise GitError("There are too many new files here. Add the ones that don't belong in git to .gitignore.")
    head = "HEAD" if _try(top, "rev-parse", "--verify", "-q", "HEAD") else EMPTY_TREE
    return tc.changed_files(top, head, tc.snapshot(top))


def _remote(top: str, branch: str) -> str:
    remotes = _try(top, "remote").split()
    own = _try(top, "config", f"branch.{branch}.remote") if branch else ""
    if own in remotes:
        return own
    return "origin" if "origin" in remotes else (remotes[0] if remotes else "")


def _github(url: str) -> str:
    """owner/name of a github.com remote, or ''."""
    m = re.search(r"github\.com(?::\d+)?[:/]+([\w.-]+/[\w.-]+?)(?:\.git)?/?$", url)
    return m[1] if m else ""


def _pr_target(top: str, remote: str) -> tuple[str, str]:
    """(remote, owner/name) that pull requests go to: `upstream` when this is a fork that has it."""
    for name in ("upstream", remote):
        slug = _github(_try(top, "remote", "get-url", name)) if name else ""
        if slug:
            return name, slug
    return "", ""


def _default_branch(top: str, remote: str) -> str:
    head = _try(top, "symbolic-ref", "--short", "-q", f"refs/remotes/{remote}/HEAD") if remote else ""
    if head:
        return head.removeprefix(remote + "/")
    for name in ("main", "master"):
        if _try(top, "rev-parse", "--verify", "-q", f"refs/remotes/{remote}/{name}" if remote else f"refs/heads/{name}"):
            return name
    return ""


def overview(sess: dict) -> dict:
    """What the Commit dialog shows."""
    top = _top(sess["cwd"])
    branch = _try(top, "symbolic-ref", "--short", "-q", "HEAD")
    remote = _remote(top, branch)
    files = _files(top)
    unpushed = _try(top, "rev-list", "--count", "HEAD", "--not", f"--remotes={remote}") if remote else ""
    turns = [t for t in sess.get("_turns") or [] if not t["undone"] and t["top"] == top]
    copy = copy_of(top)
    return {
        "project": Path(copy["project"] if copy else top).name, "branch": branch,
        "default_branch": _default_branch(top, remote),
        "remote": remote, "pr_into": _pr_target(top, remote)[1] if remote and _github(
            _try(top, "remote", "get-url", remote)) else "",
        "files": files[:MAX_FILES], "more_files": max(0, len(files) - MAX_FILES),
        "unpushed": int(unpushed or 0),
        "message": _title(turns[-1]["prompt"]) if turns else "",
        "copy": bool(copy),
    }


def _title(prompt: str) -> str:
    line = next((ln.strip() for ln in prompt.splitlines() if ln.strip()), "")
    return line if len(line) <= 72 else line[:71].rsplit(" ", 1)[0] + "…"


def _commit(top: str, files: list[str], message: str) -> None:
    if not message.strip():
        raise GitError("Write a short message that says what changed.")
    known = {f["path"]: f["status"] for f in _files(top)}
    gone = [f for f in files if f not in known]
    if gone:
        raise GitError(f"{gone[0]} has no changes any more. Open this window again to see the current list.")
    listed = ("--pathspec-from-file=-", "--pathspec-file-nul")
    new = [f for f in files if known[f] == "added"]
    if new:
        _git(top, "--literal-pathspecs", "add", *listed, stdin="\0".join(new))
    # --only: files you staged yourself but didn't tick stay staged, and out of this commit.
    _git(top, "--literal-pathspecs", "commit", "--only", "-m", message.strip(), *listed, stdin="\0".join(files), timeout=SLOW)


def _push(top: str, branch: str, remote: str) -> None:
    if not remote:
        raise GitError("This project has no remote (such as GitHub) to push to yet.")
    try:
        _git(top, "push", "-u", remote, f"HEAD:refs/heads/{branch}", timeout=SLOW)
    except GitError as exc:
        if "fetch first" in str(exc) or "non-fast-forward" in str(exc):
            raise GitError(f"{branch} has newer commits on {remote}. Pull them first, then push again.") from exc
        raise


def _pull_request(top: str, branch: str, remote: str, title: str) -> dict:
    own = _github(_git(top, "remote", "get-url", remote).strip())
    if not own:
        raise GitError("Pull requests from here work for projects on github.com. "
                       "Open this one on your git host's website.")
    into, slug = _pr_target(top, remote)
    base = _default_branch(top, into)
    head = branch if slug == own else f"{own.split('/')[0]}:{branch}"
    title = title.strip() or _git(top, "log", "-1", "--format=%s").strip()
    span = f"{into}/{base}..HEAD" if base else "-1"
    body = _try(top, "log", "--reverse", "--format=- %s", span)[:4000]
    if shutil.which("gh"):
        try:
            out = _run(top, "gh", "pr", "create", "--repo", slug, "--head", head, "--title", title,
                       "--body", body, *(("--base", base) if base else ()))
            return {"url": out.strip().splitlines()[-1], "created": True}
        except GitError as exc:
            exists = re.search(r"already exists:\s*(https://\S+)", str(exc))
            if exists:
                return {"url": exists[1], "created": True, "existed": True}
            logger.info("gh pr create didn't work, opening GitHub's page instead: %s", exc)
        except IndexError:
            pass
    where = f"{base}...{head}" if base else head
    query = urlencode({"expand": 1, "title": title, "body": body})
    return {"url": f"https://github.com/{slug}/compare/{where}?{query}", "created": False}


def _publish(sess: dict, files: list[str], message: str, new_branch: str, push: bool, pr: bool) -> dict:
    top = _top(sess["cwd"])
    branch = _try(top, "symbolic-ref", "--short", "-q", "HEAD")
    remote = _remote(top, branch)
    new_branch = new_branch.strip()
    if files and not message.strip():
        raise GitError("Write a short message that says what changed.")
    if pr and not new_branch and branch == _default_branch(top, remote):
        raise GitError(f"A pull request needs a branch of its own. Fill in a new branch name instead of {branch}.")
    if new_branch and new_branch != branch:
        if not _try(top, "check-ref-format", "--branch", new_branch):
            raise GitError(f"'{new_branch}' can't be a branch name. Use letters, digits, - and /.")
        _git(top, "switch", "-c", new_branch)
        branch = new_branch
    elif not branch:
        raise GitError("This project isn't on a branch. Fill in a new branch name first.")
    done = {"branch": branch, "committed": 0, "pushed": False}
    try:
        if files:
            _commit(top, files, message)
            done["committed"] = len(files)
        if push or pr:
            _push(top, branch, remote)
            done["pushed"] = True
        if pr:
            done["pr"] = _pull_request(top, branch, remote, message.splitlines()[0] if message.strip() else "")
    except GitError as exc:
        if not done["committed"]:
            raise
        # Say what did work, so nobody commits twice.
        done["problem"] = f"Committed{' and pushed' if done['pushed'] else ''}, but then: {exc}"
    return done


async def _alone(sess: dict, tops: list[str], work, *args):
    """Run `work` while no AI is changing these folders."""
    lock = sess.get("_lock") or asyncio.Lock()
    if lock.locked():
        raise GitError(f"{sess['name']} is still working. Wait for it to finish, or stop it first.")
    async with lock:
        for top in tops:
            busy = await asyncio.to_thread(tc.others_working, sess, top)
            if busy:
                raise GitError(f"{', '.join(busy)} is working in this project. Wait for it to finish first.")
        try:
            result = await asyncio.to_thread(work, *args)
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            raise GitError(str(exc)) from exc
    from helm import message_queue
    message_queue.drain_soon(sess)            # a message sent meanwhile
    return result


async def publish(sess: dict, files: list[str], message: str, new_branch: str = "",
                  push: bool = False, pr: bool = False) -> dict:
    from helm.broadcast import push_message
    top = await asyncio.to_thread(_top, sess["cwd"])
    done = await _alone(sess, [top], _publish, sess, files, message, new_branch, push, pr)
    said = []
    if done["committed"]:
        said.append(f"Committed {done['committed']} file{'s' if done['committed'] != 1 else ''} to {done['branch']}")
    if done["pushed"]:
        said.append("pushed" if said else f"Pushed {done['branch']}")
    text = " and ".join(said) + "." if said else ""
    if (done.get("pr") or {}).get("created"):
        text += f" Pull request: {done['pr']['url']}"
    if text:
        await push_message("system", "✅ " + text.strip(), source="web", session_id=sess["id"])
    return done


# ---------------------------------------------------------------------------
# Separate copies
# ---------------------------------------------------------------------------

_copies: dict[str, dict] | None = None        # {folder: {id, project, branch}}
_copies_lock = threading.Lock()


def _copies_file() -> Path:
    from helm.paths import user_data_dir
    return user_data_dir() / "project_copies.json"


def _load() -> dict[str, dict]:
    global _copies
    if _copies is None:
        try:
            _copies = json.loads(_copies_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _copies = {}
    return _copies


def _keep_copy(top: str, copy: dict | None) -> None:
    with _copies_lock:
        copies = _load()
        if copy:
            copies[top] = copy
        else:
            copies.pop(top, None)
        path = _copies_file()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(copies, indent=1), encoding="utf-8")
        os.replace(tmp, path)


def copy_of(cwd: str) -> dict | None:
    """The separate copy `cwd` is in: {top, id, project, branch}."""
    for top, copy in _load().items():
        if cwd == top or Path(cwd).is_relative_to(top):
            return {"top": top, **copy}
    return None


def make_copy(cwd: str) -> dict:
    """A separate copy of cwd's project, as of its last commit. Returns {cwd, branch, left_out}."""
    top = _top(cwd)
    copy = copy_of(top)
    if copy:                                   # from inside a copy: another copy of the project itself
        cwd = str(Path(copy["project"]) / Path(cwd).relative_to(copy["top"]))
        top = copy["project"]
    if not _try(top, "rev-parse", "--verify", "-q", "HEAD"):
        raise GitError("This project has no commits yet. Commit once, then a separate copy can start from that.")
    cid = uuid.uuid4().hex[:6]
    name = re.sub(r"[^\w.-]+", "-", Path(top).name).strip("-.") or "project"
    root = Path.home() / ".rapr-copies"
    root.mkdir(parents=True, exist_ok=True)
    dest = str(root.resolve() / f"{name}-{cid}")
    branch = f"rapr/{cid}"
    _git(top, "worktree", "add", "-q", "-b", branch, dest, "HEAD")
    dest = tc.repo_top(dest) or dest           # spelled the way git spells it
    _git(top, "update-ref", f"refs/rapr/copy/{cid}", "HEAD")
    _keep_copy(dest, {"id": cid, "project": top, "branch": branch})
    inside = Path(dest) / Path(cwd).resolve().relative_to(Path(top).resolve())
    left_out = [ln for ln in _try(top, "status", "--porcelain").splitlines() if ln]
    return {"cwd": str(inside if inside.is_dir() else dest), "branch": branch, "left_out": len(left_out)}


def _bring_in(copy: dict) -> int:
    top, project, ref = copy["top"], copy["project"], f"refs/rapr/copy/{copy['id']}"
    if not Path(project).is_dir():
        raise GitError(f"The project folder {project} isn't there any more.")
    tree = tc.snapshot(top)
    files = tc.changed_files(top, ref, tree)
    if not files:
        raise GitError("Your project already has everything from this copy.")
    patch = tc._git(top, "diff", "--binary", "--full-index", *tc._DIFF, ref, tree)
    try:                                       # all or nothing
        tc._git(project, "apply", "--whitespace=nowarn", "-", stdin=patch)
    except RuntimeError as exc:
        clash = sorted({m.strip() for m in re.findall(r"error: (.+?): (?:patch does not apply|already exists)", str(exc))})
        raise GitError("Your project changed in the same places, so nothing was added"
                       + (f": {', '.join(clash[:5])}" if clash else "")
                       + ". Commit and push the copy's branch instead, and merge it with git.") from exc
    mark = _git(top, "-c", "user.name=RAPR", "-c", "user.email=rapr@localhost", "commit-tree", tree,
                "-p", "HEAD", "-m", "Added to the project by RAPR").strip()
    _git(top, "update-ref", ref, mark)
    return len(files)


async def bring_in(sess: dict) -> int:
    """Add what a copy changed to the project itself, as uncommitted changes."""
    from helm.broadcast import push_message
    copy = copy_of(sess["cwd"])
    if not copy:
        raise GitError("This chat works in the project itself, not in a separate copy.")
    n = await _alone(sess, [copy["top"], copy["project"]], _bring_in, copy)
    await push_message("system", f"✅ Added {n} changed file{'s' if n != 1 else ''} to {copy['project']}, not committed yet.",
                       source="web", session_id=sess["id"])
    return n


def _all_safe(copy: dict) -> bool:
    """True when throwing the copy away loses nothing."""
    top = copy["top"]
    if any(Path(p).name not in REBUILT for p in tc._ignored(top)):
        return False                           # something git ignores, such as .env or a database
    tree = tc.snapshot(top)
    if not tc.changed_files(top, f"refs/rapr/copy/{copy['id']}", tree):
        return True
    clean = not tc.changed_files(top, "HEAD", tree)
    remote = _remote(top, copy["branch"])
    return bool(clean and remote and _try(top, "rev-list", "--count", "HEAD", "--not", f"--remotes={remote}") == "0")


def _remove_copy(copy: dict) -> None:
    if Path(copy["top"]).exists():
        _git(copy["project"], "worktree", "remove", "--force", copy["top"])
    _try(copy["project"], "worktree", "prune")
    _try(copy["project"], "branch", "-D", copy["branch"])
    _try(copy["project"], "update-ref", "-d", f"refs/rapr/copy/{copy['id']}")
    _keep_copy(copy["top"], None)


async def session_closed(sess: dict) -> None:
    """After a chat is deleted: remove its copy when everything in it is safe elsewhere."""
    copy = copy_of(sess["cwd"])
    if not copy or any(s is not sess and copy_of(s["cwd"]) == copy for s in _st.sessions.values()):
        return
    from helm.broadcast import push_message
    try:
        if await asyncio.to_thread(_all_safe, copy):
            await asyncio.to_thread(_remove_copy, copy)
            _st.last_cwd = copy["project"]     # new chats start in the project again
            return
    except Exception as exc:
        logger.info("Kept the copy %s: %s", copy["top"], exc)
    _st.last_cwd = copy["project"]
    await push_message("system", f"📁 {sess['name']}'s separate copy has work that isn't in your project or on "
                                 f"GitHub, so it's still there: {copy['top']} (branch {copy['branch']}). "
                                 "Start a chat in that folder to go on with it.", source="web")
