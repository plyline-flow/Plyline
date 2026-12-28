"""The gate: a worktree kept per base on this machine, where a branch is merged with the base and checked.

It stays between merges so that files git ignores, such as installed dependencies and build caches, are still there.
"""
import contextlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import NamedTuple, Optional

from .errors import Stop
from .git import Git, GitError

TAIL_LINES = 20
POLL = 0.2
# Seconds the git of an earlier wait gets to finish in the gate before this wait gives up on it
LEAVE_LIMIT = 60
GUARD = Path(__file__).with_name("guard.py")


class CheckResult(NamedTuple):
    passed: bool
    lost_lock: bool = False
    command: Optional[str] = None
    log: Optional[Path] = None
    status: Optional[int] = None


def lock_file(handle):
    """An OS lock on an open file: the kernel lets it go when the process ends, however it ends"""
    if sys.platform == "win32":
        import msvcrt
        # Windows locks a byte range from the current position, so every process must lock the same byte
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_file(handle):
    """Lets the lock go also for the processes that inherited the handle. On Windows none do, and closing it is enough"""
    if sys.platform != "win32":
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _start(command, cwd, env, log):
    """Starts the check under a guard that stops it, and everything it started, when this process lets go of the
    guard's stdin; the system does that however this process ends"""
    # Its own session or process group keeps a Ctrl-C or a kill aimed at the wait's group from taking the guard
    # along before it has stopped the check; -I keeps PYTHONPATH and the package's own modules from shadowing
    # the standard ones it imports
    flags = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == "win32"
             else {"start_new_session": True})
    return subprocess.Popen([sys.executable, "-I", str(GUARD), command], cwd=cwd, env=env, stdin=subprocess.PIPE,
                            stdout=log, stderr=subprocess.STDOUT, **flags)


def _stop(guard):
    """Stops the check and everything it started, such as a test runner's workers"""
    guard.stdin.close()
    guard.wait()


class Gate:
    def __init__(self, git: Git, base):
        safe = base.replace("/", "-")
        self.git = git
        self.path = git.worktrees_dir() / "_gate" / safe
        self.logs = Path(git.common_dir()) / "plyline" / "logs"
        self._lock_path = Path(git.common_dir()) / "plyline" / f"gate-{safe}.lock"
        self._git_lock_path = Path(git.common_dir()) / "plyline" / f"git-{safe}.lock"
        self._no_hooks = Path(git.common_dir()) / "plyline" / "no-hooks"
        self._handle = None

    def __enter__(self):
        """Takes the gate on this machine; a wait that lost the base's lock may still be leaving it"""
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = open(self._lock_path, "a+")
        while True:
            try:
                lock_file(self._handle)
                break
            except OSError:
                time.sleep(POLL)
        return self

    def __exit__(self, *_):
        self._handle.close()

    @contextlib.contextmanager
    def _git_to_itself(self):
        """Yields the file descriptors to start git with, once no git of an earlier wait is left in the gate. A git
        can outlive a wait that was killed, and what git started can outlive a git that was stopped. Each of them
        keeps the file, and with it the OS lock on it, open, which tells how long they run"""
        with open(self._git_lock_path, "a+") as handle:
            self._once_git_left(lambda: lock_file(handle))
            try:
                yield () if sys.platform == "win32" else (handle.fileno(),)
            except Exception:
                _unlock_file(handle)
                raise
            # Otherwise a daemon that git or a hook started would keep the lock. Not done when a signal ends the wait,
            # since git may still be at work then
            _unlock_file(handle)

    def _once_git_left(self, act):
        deadline = time.monotonic() + LEAVE_LIMIT
        while True:
            try:
                return act()
            except OSError as error:
                if time.monotonic() > deadline:
                    raise GitError(f"git, or something it started, still runs in {self.path} for an earlier wait:"
                                   f" {error}\nWait again once it is done; if it hangs, stop it") from error
                time.sleep(POLL)

    def _remove_left_locks(self, gate: Git):
        """git never removes the lock of a git that was killed, and fails at it every time"""
        for lock in Path(gate.out("rev-parse", "--absolute-git-dir")).rglob("*.lock"):
            # Windows doesn't remove a file that a running git has open
            self._once_git_left(lambda: lock.unlink(missing_ok=True))

    def _belongs_to_repo(self):
        """Whether the folder holds a worktree of this repo: a repo that was deleted or moved leaves its gate behind,
        and the next repo in its place finds it"""
        if not (self.path / ".git").exists():
            return False
        found = Git(self.path, self.git.remote).run("rev-parse", "--path-format=absolute", "--git-common-dir",
                                                    check=False)
        return found.returncode == 0 and os.path.samefile(found.stdout.strip(), self.git.common_dir())

    def _remove_left_over(self):
        if not self.path.is_dir():
            return
        try:
            shutil.rmtree(self.path)
        except OSError as error:
            raise GitError(f"{self.path} is left over from another repo and can't be removed: {error}\n"
                           "The gate holds nothing but files of past checks; delete it by hand") from error

    def merge(self, base_sha, head_sha, message):
        """The merge commit of head into base_sha, or None when they conflict, with the files that conflict"""
        with self._git_to_itself() as inherited:
            return self._merge(base_sha, head_sha, message, inherited)

    def _merge(self, base_sha, head_sha, message, inherited):
        gate = Git(self.path, self.git.remote, inherited)
        if self._belongs_to_repo():
            self._remove_left_locks(gate)
        else:
            self._remove_left_over()
            self.git.run("worktree", "prune")
            # Forced twice, since git keeps a worktree it was stopped from making marked as locked
            Git(self.git.cwd, self.git.remote, inherited).run("worktree", "add", "-q", "-f", "-f", "--detach",
                                                              str(self.path), base_sha)
        gate.run("merge", "--abort", check=False)
        gate.run("checkout", "-q", "--detach", "--force", base_sha)
        # -x is left out on purpose: ignored files are the dependencies and caches worth keeping
        gate.run("clean", "-fdq")
        # Hooks are the repo's rules for commits people write; plyline writes this message, and the checks vet the merge.
        # An empty hooks folder keeps out every hook, also the ones --no-verify still runs, such as prepare-commit-msg
        self._no_hooks.mkdir(parents=True, exist_ok=True)
        merged = gate.run("-c", f"core.hooksPath={self._no_hooks}", "merge", "-q", "--no-ff", "--no-edit", "-m", message,
                          head_sha, check=False)
        if merged.returncode:
            unmerged = gate.run("ls-files", "--unmerged", "-z").stdout.split("\0")
            # One entry per side of a conflict: "<mode> <blob> <stage>\t<path>"
            conflicts = sorted({entry.split("\t", 1)[1] for entry in unmerged if entry})
            gate.run("merge", "--abort", check=False)
            if not conflicts:
                raise GitError(f"merging {head_sha[:7]} into {base_sha[:7]} failed without a conflict:\n"
                               f"{(merged.stdout + merged.stderr).strip()}")
            return None, conflicts
        return gate.out("rev-parse", "HEAD"), []

    def check(self, commands, env, lost, branch):
        """Runs the commands in order until one fails; stops them as soon as the lock is lost"""
        self.logs.mkdir(parents=True, exist_ok=True)
        environ = {**os.environ, **env}
        for index, command in enumerate(commands, 1):
            log_path = self.logs / f"{branch.replace('/', '-')}-check{index}.log"
            with open(log_path, "w") as log:
                guard = _start(command, self.path, environ, log)
                try:
                    while guard.poll() is None:
                        if lost.wait(POLL):
                            return CheckResult(False, lost_lock=True)
                finally:
                    _stop(guard)
            if guard.returncode != 0:
                return CheckResult(False, command=command, log=log_path, status=guard.returncode)
        return CheckResult(True)


def tail(path, lines=TAIL_LINES):
    text = Path(path).read_text(errors="replace").splitlines()
    return "\n".join(text[-lines:])


def require_free(git: Git, base):
    """With no remote, git refuses to move a branch some worktree has checked out"""
    if git.local and base in git.checked_out():
        raise Stop(8, f"{base} is checked out in a worktree of this repo, and git won't move a checked-out branch;"
                      f" switch that worktree to another branch, then wait again")
