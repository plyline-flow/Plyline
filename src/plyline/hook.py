"""The pre-commit hook init installs: an agent that never read the rules meets them at its first commit"""
import os
from pathlib import Path

from . import tasks
from .errors import Stop
from .git import Git
from .settings import Settings

MARK = "# plyline pre-commit hook"
# Calls whichever plyline is installed, so an upgrade changes what the hook does without touching the file. Only exit 1
# is plyline hook's verdict: a missing plyline, one from before the hook, or one that fails, is no sign of an agent
# going around Plyline, and stopping on it would stop every commit, a task's too
SCRIPT = f"""#!/bin/sh
{MARK}: stops commits made outside a task's worktree. Delete this file to turn it off.
if ! command -v plyline >/dev/null 2>&1; then
  echo "plyline: command not found, so plyline's pre-commit hook let this commit through" >&2
  exit 0
fi
plyline hook
status=$?
if [ "$status" -eq 1 ]; then
  exit 1
fi
if [ "$status" -ne 0 ]; then
  echo "plyline hook ended with $status, so plyline's pre-commit hook let this commit through" >&2
fi
exit 0
"""
LINE = 'if command -v plyline >/dev/null 2>&1; then plyline hook; [ "$?" -ne 1 ] || exit 1; fi'


def check(git: Git, settings: Settings):
    """Passes in the worktree plyline start made for the branch checked out there, and while Plyline is off"""
    # init tells a person with an empty repo to commit first: the integration branch can only start from a commit
    if not settings.checks or not git.ok("rev-parse", "--verify", "-q", "HEAD"):
        return
    branch = git.current_branch()
    if branch == settings.base:
        reason = f"{branch} is the integration branch, which takes commits only through plyline wait"
    elif branch is None:
        reason = "no branch is checked out here"
    elif Path(git.out("rev-parse", "--show-toplevel")).resolve() == tasks.worktree_path(git, branch).resolve():
        return
    else:
        reason = f"{branch} is not a task: plyline start didn't make this worktree for it"
    raise Stop(1, f"plyline: commit stopped. This repo uses Plyline, and {reason}.\n"
                  "Run `plyline rules` and follow them: they start a task with plyline start, and its commits go in"
                  " the worktree it prints.")


def install(git: Git, add):
    """Brings plyline's hook up to date where it is; with add, also writes it unless the repo already runs hooks of its
    own. Says what it did"""
    path = Path(git.common_dir()) / "hooks" / "pre-commit"
    text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else None
    if text is not None and MARK in text:
        if text != SCRIPT:
            _write(path)
            print(f"\nUpdated plyline's pre-commit hook in {path}.")
        return
    if not add:
        return
    if git.config("core.hooksPath"):
        print(f"\nThis repo runs its hooks from {git.config('core.hooksPath')}, so plyline installed none. To stop"
              f" commits made outside a task, add this line to its pre-commit hook:\n  {LINE}")
        return
    if text is not None:
        print(f"\n{path} is the repo's own, so plyline left it alone. To stop commits made outside a task, add"
              f" this line to it:\n  {LINE}")
        return
    _write(path)
    print(f"\nInstalled a pre-commit hook in {path}: it stops a commit made anywhere but the worktree of a task, and"
          " points to plyline rules. To commit outside Plyline yourself, use git commit --no-verify. To turn it off,"
          " delete the file; plyline init installs it again only with --rules.")


def _write(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    # The sh that runs hooks on Windows too reads only LF line endings
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        file.write(SCRIPT)
    os.chmod(path, 0o755)
