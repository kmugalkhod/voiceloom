"""Merge conflicts on a team run: what conflicts and with which task, and a way for a person to fix one by hand.

The lead calls report() while a failed merge is still in progress (before `git merge --abort`), and stores the result
on the board as meta `conflict:<KEY>`. The board shows it, the developer's next prompt includes it, and a person can
click "Fix it myself": start_fix() makes a worktree with the conflict ready to edit, finish_fix() commits the fix,
moves the task's branch to it and removes the worktree.

CLI (from the project root):
  python3 .sdlc/bin/conflicts.py fix KEY      # prepare the worktree and print where it is
  python3 .sdlc/bin/conflicts.py done KEY     # after fixing: commit, move the branch, hand it back to the lead
"""
from __future__ import annotations

import os as _os, sys as _sys  # noqa: E401,E402  sdlc-kit-trampoline
if __name__ == "__main__" and _os.environ.get("SDLC_KIT"):  # a teammate: run the team's current kit, not this branch's copy
    _kit = _os.path.join(_os.environ["SDLC_KIT"], _os.path.basename(__file__))
    if _os.path.isfile(_kit) and _os.path.realpath(_kit) != _os.path.realpath(__file__):
        import subprocess as _sp
        _sys.exit(_sp.call([_sys.executable, _kit, *_sys.argv[1:]]))

import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

MARKER = re.compile(r"^(<{7}|>{7})( |$)", re.M)


def sh(cmd: list[str], cwd: Path, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=600, env=env)


def out(cmd: list[str], cwd: Path) -> str:
    r = sh(cmd, cwd)
    return r.stdout.strip() if r.returncode == 0 else ""


def keys_of(subject: str) -> list[str]:
    """Task keys from a lead merge commit subject: 'T-3: title (…)' or 'T-3, T-4: title (+1)'."""
    head = subject.split(":", 1)[0] if ":" in subject else ""
    return [k.strip() for k in head.split(",") if re.fullmatch(r"[A-Za-z][\w.-]*-\d+", k.strip())]


def unmerged(wt: Path) -> list[str]:
    return [f for f in out(["git", "diff", "--name-only", "--diff-filter=U"], wt).splitlines() if f]


def report(wt: Path, src: str, into: str, error: str = "") -> dict:
    """Call while the failed merge of `src` into the checkout at `wt` (on `into`) is still in progress."""
    files = unmerged(wt)
    base = out(["git", "merge-base", "HEAD", src], wt)
    info = []
    for f in files[:20]:
        with_ = []
        if base:
            for s in out(["git", "log", "--first-parent", "--format=%s", f"{base}..HEAD", "--", f], wt).splitlines():
                with_ += [k for k in keys_of(s) if k not in with_]
        try:
            places = len(re.findall(r"^<{7}( |$)", (wt / f).read_text(encoding="utf-8", errors="replace"), re.M))
        except OSError:
            places = 0
        info.append({"path": f, "with": with_[:5], "places": places})
    msg = "" if files else " ".join((error or "").split())[:300]
    return {"branch": src, "into": into, "files": info, "error": msg}


def describe(c: dict, title_of=lambda k: "") -> str:
    """One readable paragraph: which files, and which already-merged task changed each one."""
    if not isinstance(c, dict):
        return "the merge failed"
    if not c.get("files"):
        return c.get("error") or "the merge failed"
    parts = []
    for f in c["files"]:
        who = ", ".join(f"{k} ({title_of(k)})" if title_of(k) else k for k in f["with"])
        where = f" ({f['places']} places)" if f.get("places", 0) > 1 else ""
        parts.append(f"{f['path']}{where}" + (f" — also changed by {who}" if who else ""))
    return "; ".join(parts)


def guide(c: dict, title_of=lambda k: "") -> str:
    """What a developer agent needs to resolve it."""
    into = c.get("into", "the integration branch") if isinstance(c, dict) else "the integration branch"
    return (f"YOUR BRANCH CONFLICTS with {into}: {describe(c, title_of)}.\n"
            f"Run `git merge {into}`. In each conflicted file keep BOTH sides' behaviour — the other task is already "
            "merged and QA-passed, so do not drop its changes; fit yours around them. Remove every <<<<<<< ======= "
            ">>>>>>> line, run `git diff --name-only --diff-filter=U` (must print nothing), run verify, commit, "
            "submit again.\n")


# ---------------------------------------------------------------- a person fixes it by hand
def fix_dir(root: Path, wt_root: Path, key: str) -> Path:
    return (wt_root if wt_root.is_absolute() else root / wt_root) / f"fix-{key}"


def start_fix(root: Path, wt_root: Path, key: str, c: dict, keys: list[str] | None = None) -> dict:
    """A worktree on the task's branch with QA's tests (qa/<KEY> branches) and `into` merged in, the conflicts left
    in the files to edit."""
    branch, into = c["branch"], c["into"]
    p = fix_dir(root, wt_root, key)
    if (p / ".git").exists():
        return {"path": str(p), "files": unmerged(p), "ready": not unmerged(p)}
    p.parent.mkdir(parents=True, exist_ok=True)
    r = sh(["git", "worktree", "add", "-q", "--detach", str(p), branch], root)
    if r.returncode:
        return {"error": f"could not make a worktree for {branch}: {r.stderr.strip()[:200]}"}
    for k in keys or [key]:
        if out(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/qa/{k}"], root):
            sh(["git", "merge", "-q", "--no-edit", f"qa/{k}"], p, env=_who(root))
            if unmerged(p):  # QA's tests no longer fit the branch: leave them out, QA adds them again
                sh(["git", "merge", "--abort"], p)
    m = sh(["git", "merge", "--no-ff", "--no-edit", into], p, env=_who(root))
    files = unmerged(p)
    if m.returncode and not files:
        return {"path": str(p), "error": f"git merge {into} failed: {(m.stderr or m.stdout).strip()[:200]}"}
    return {"path": str(p), "files": files, "ready": not files}


def _who(root: Path) -> dict:
    env = dict(os.environ)
    if not out(["git", "config", "user.name"], root):
        env.update(GIT_AUTHOR_NAME="human", GIT_COMMITTER_NAME="human")
    if not out(["git", "config", "user.email"], root):
        env.update(GIT_AUTHOR_EMAIL="human@sdlc.local", GIT_COMMITTER_EMAIL="human@sdlc.local")
    return env


def open_editor(path: str, files: list[str]) -> bool:
    """Open the fix worktree (and its conflicted files) in VS Code, if it is installed."""
    code = shutil.which("code") or shutil.which("code.cmd")
    try:
        if code:
            subprocess.Popen([code, path, *[str(Path(path) / f) for f in files]], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            return True
        if platform.system() == "Darwin" and Path("/Applications/Visual Studio Code.app").exists():
            subprocess.Popen(["open", "-a", "Visual Studio Code", path], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            return True
    except OSError:
        pass
    return False


def finish_fix(root: Path, wt_root: Path, key: str, c: dict) -> dict:
    """Commit the person's fix, move the task's branch to it and remove the worktree. Refuses while anything is
    still conflicted or a conflict marker is left in a file."""
    import merge_gate
    branch, into = c["branch"], c["into"]
    p = fix_dir(root, wt_root, key)
    if not (p / ".git").exists():
        return {"error": "click Fix it myself first"}
    sh(["git", "add", "-A"], p)
    staged = out(["git", "diff", "--cached", "--name-only"], p).splitlines()
    marked = [f for f in staged if MARKER.search(_read(p / f))]
    if marked:
        return {"error": "still has conflict markers: " + ", ".join(marked[:6])}
    merging = (p / out(["git", "rev-parse", "--git-path", "MERGE_HEAD"], p)).exists()
    if merging or staged:
        r = sh(["git", "commit", "-q", "--no-edit", "-m", f"{key}: merge {into}, conflicts fixed by hand"], p,
               env=_who(root))
        if r.returncode:
            return {"error": f"commit failed: {(r.stderr or r.stdout).strip()[:200]}"}
    sha = out(["git", "rev-parse", "HEAD"], p)
    still = merge_gate.conflicts(root, into, sha)
    if still:
        return {"error": f"it still conflicts with {into} (it moved on meanwhile): {still}. Click Fix it myself again."}
    for wt in _checked_out(root, branch):  # a developer's idle worktree still on the branch: step it off first
        if out(["git", "status", "--porcelain", "--untracked-files=no"], wt):
            return {"error": f"{wt} has uncommitted changes on {branch}; commit or discard them first"}
        sh(["git", "checkout", "-q", "--detach"], wt)
    r = sh(["git", "update-ref", f"refs/heads/{branch}", sha], root)
    if r.returncode:
        return {"error": f"could not move {branch}: {r.stderr.strip()[:200]}"}
    sh(["git", "worktree", "remove", "--force", str(p)], root)
    return {"ok": True, "sha": sha}


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _checked_out(root: Path, branch: str) -> list[Path]:
    found, cur = [], None
    for line in out(["git", "worktree", "list", "--porcelain"], root).splitlines():
        if line.startswith("worktree "):
            cur = Path(line[9:])
        elif line == f"branch refs/heads/{branch}" and cur:
            found.append(cur)
    return found


def mark_resolved(board, key: str, actor: str = "human") -> list[str]:
    """After finish_fix: every task on that branch goes back to the lead to merge (QA again if it had not passed)."""
    c = board.meta().get(f"conflict:{key}") or {}
    branch = c.get("branch") if isinstance(c, dict) else None
    items = [t for t in board.items() if branch and t.get("branch") == branch] or [board.item(key) or {"key": key}]
    keys = [t["key"] for t in items]
    esc = [k for k in board.meta().get("escalated", []) if k not in keys]
    resets = sorted(set(board.meta().get("reset_attempts") or []) | set(keys))
    board.set_meta(escalated=esc, reset_attempts=resets, **{f"conflict:{k}": False for k in keys})
    for t in items:
        board.event(t["key"], actor, "comment", f"CONFLICT FIXED by {actor}: merged {c.get('into', '')} into {branch}")
        board.update(t["key"], actor, note=f"conflict fixed by {actor} — back to the lead to merge",
                     status="review" if t.get("type") == "design" else "in_qa")
    return keys


def main() -> int:
    import argparse
    from board import Board
    from sdlc_core import find_root, load_config, main_checkout
    ap = argparse.ArgumentParser(description="Fix a team merge conflict by hand.")
    ap.add_argument("cmd", choices=["fix", "done"])
    ap.add_argument("key")
    a = ap.parse_args()
    root = main_checkout(find_root(Path.cwd()))
    cfg = load_config(root)
    wt_root = Path(cfg.get("team", {}).get("worktree_dir") or ".sdlc/worktrees")
    b = Board()
    c = b.meta().get(f"conflict:{a.key}")
    if not isinstance(c, dict) or not c.get("branch"):
        print(f"{a.key} has no recorded merge conflict.")
        return 2
    if a.cmd == "fix":
        r = start_fix(root, wt_root, a.key, c, [t["key"] for t in b.items() if t.get("branch") == c["branch"]])
        if r.get("error"):
            print(r["error"])
            return 1
        print(f"Fix it in: {r['path']}\nConflicted: {', '.join(r['files']) or 'nothing (it merged cleanly)'}\n"
              f"Then: python3 .sdlc/bin/conflicts.py done {a.key}")
        return 0
    r = finish_fix(root, wt_root, a.key, c)
    if r.get("error"):
        print(r["error"])
        return 1
    print(f"Fixed. {', '.join(mark_resolved(b, a.key))} go back to the lead to merge.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
