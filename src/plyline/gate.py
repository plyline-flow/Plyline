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
# Seconds the git of a wait that was stopped gets to finish in the gate
LEAVE_LIMIT = 60
# What the index.lock of a submodule is renamed to until the submodule is reset: a wait that is stopped in between would
# otherwise leave no sign that the submodule needs it
TO_RESET = "plyline-to-reset.lock"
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
    """Lets the lock go also for a daemon that inherited the handle. On Windows none does, and closing it is enough"""
    if sys.platform != "win32":
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _within_limit(act):
    """Whether act worked in time; it raises OSError while a git of an earlier wait is in the way"""
    deadline = time.monotonic() + LEAVE_LIMIT
    while True:
        try:
            act()
            return True
        except FileNotFoundError:
            return True  # the git that had the file is done with it
        except OSError:
            if time.monotonic() > deadline:
                return False
            time.sleep(POLL)


def _locks_in(folder):
    return sorted(path for path in folder.rglob("*.lock") if path.is_file())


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
        self._mark = Path(git.common_dir()) / "plyline" / f"git-{safe}.lock"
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
        """Yields the lock that each git in the gate has to inherit, once none of an earlier wait is at work there.

        A git can outlive a wait that was killed, and what git started can outlive a git that was stopped; both then
        still hold the lock. The lock's file is also the mark that the gate wasn't left clean, see _mark_clean"""
        unclean = self._mark.exists()
        with self._take_git_lock() if unclean else self._new_git_lock() as handle:
            if unclean:
                self._recover(handle)
            try:
                yield handle
            except Exception:
                _unlock_file(handle)
                raise
            _unlock_file(handle)

    def _mark_clean(self):
        """Without the mark, the next wait removes no lock it finds in the gate, since a git elsewhere in the clone,
        such as git gc, may hold it. So the mark stays unless the merge conflicted or passed its checks: whatever else
        ended the wait may have killed a git, its own or the checks', and left a lock or a garbled index"""
        with contextlib.suppress(OSError):
            self._mark.unlink()

    def _new_git_lock(self):
        handle = open(self._mark, "a+")
        lock_file(handle)
        return handle

    def _take_git_lock(self):
        """The lock an earlier wait left, or a new one when only a daemon still holds that"""
        handle = open(self._mark, "a+")
        if _within_limit(lambda: lock_file(handle)):
            return handle
        handle.close()
        folder = self._git_dir()
        # git worktree add removes what it made so far when it is stopped, but not the git it started to fill the gate
        blocking = _locks_in(folder) if folder else [self._mark]
        if blocking:
            raise self._in_use(blocking)
        # git at work has nearly always locked something, so what is still there is taken for a daemon that git or a
        # hook started
        self._mark.unlink()
        return self._new_git_lock()

    def _gate_git(self, cwd, handle, *options):
        # The file system monitor is a daemon that would inherit the lock and outlive the wait. Empty, since git before
        # 2.36 takes "false" for the name of a program
        return Git(cwd, self.git.remote, options=("-c", "core.fsmonitor=", *options),
                   inherited=() if sys.platform == "win32" else (handle.fileno(),))

    def _git_dir(self):
        """The gate's own git directory, or None when there is no gate or it is of no use"""
        if not self._belongs_to_repo():
            return None
        return Path(Git(self.path, self.git.remote).out("rev-parse", "--absolute-git-dir"))

    def _recover(self, handle):
        """Clears what a git that was killed, or a crash of the machine, left in the gate's git directory"""
        folder = self._git_dir()
        if folder is None:
            return
        submodules = set()
        for lock in _locks_in(folder):
            if lock.parent != folder and lock.name in ("index.lock", TO_RESET):
                self._clear(lock, lambda: lock.replace(lock.with_name(TO_RESET)))
                submodules.add(lock.parent)
            else:
                self._remove(lock)
        self._reset(self._gate_git(self.path, handle), folder)
        for submodule in sorted(submodules):
            # The git that held this lock may have written part of a commit's files, over which git submodule update
            # refuses to check out, and nothing that is done to the gate itself reaches into submodules
            git = self._gate_git(submodule, handle, "--git-dir", ".")
            self._reset(git, submodule)
            git.run("clean", "-fdq", check=False)
            self._remove(submodule / TO_RESET)

    def _reset(self, git: Git, folder):
        """Leaves an index that git can read. Files that match the index aren't written again"""
        # Without a HEAD to compare with, a reset would remove every file, so then only see if the index can be read
        if not git.ok(*(("reset", "-q", "--hard") if git.has("HEAD") else ("ls-files", "--unmerged"))):
            # A crash can leave the index empty or garbled, and git then refuses every command that reads it. It has to
            # name what was there again, or checkout wouldn't remove tracked files that clean leaves as ignored
            self._remove(folder / "index")
            git.run("reset", "-q", "--hard", check=False)

    def _remove(self, path):
        self._clear(path, path.unlink)

    def _clear(self, path, act):
        # Windows neither removes nor renames a file that a running git has open
        if not _within_limit(act):
            raise self._in_use([path])

    def _in_use(self, files):
        listed = "".join(f"\n  {path}" for path in files)
        return GitError(f"something that an earlier wait started, such as git, may still run in {self.path}, since these"
                        f" files are still there or in use:{listed}\nOnce you made sure that nothing runs in that"
                        " folder, delete them and wait again")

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
        with self._git_to_itself() as handle:
            merged, conflicts = self._merge(base_sha, head_sha, message, handle)
        if merged is None:
            self._mark_clean()
        return merged, conflicts

    def _merge(self, base_sha, head_sha, message, handle):
        gate = self._gate_git(self.path, handle)
        if not self._belongs_to_repo():
            self._remove_left_over()
            self.git.run("worktree", "prune")
            # Forced twice, since git keeps a worktree it was stopped from making marked as locked
            self._gate_git(self.git.cwd, handle).run("worktree", "add", "-q", "-f", "-f", "--detach", str(self.path),
                                                     base_sha)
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
        self._mark_clean()
        return CheckResult(True)


def tail(path, lines=TAIL_LINES):
    text = Path(path).read_text(errors="replace").splitlines()
    return "\n".join(text[-lines:])


def require_free(git: Git, base):
    """With no remote, git refuses to move a branch some worktree has checked out"""
    if git.local and base in git.checked_out():
        raise Stop(8, f"{base} is checked out in a worktree of this repo, and git won't move a checked-out branch;"
                      f" switch that worktree to another branch, then wait again")
