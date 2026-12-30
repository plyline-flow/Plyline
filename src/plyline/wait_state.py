"""What plyline wait is doing for each task on this machine, one JSON file per task under .git/plyline/waits/, for
plyline list and plyline dashboard to show.

A side note only: nothing plyline does depends on these files, so a wait that can't write them goes on without. Whether
a task merged and who holds the lock is in the refs. A wait that merges its task removes the file, and so do plyline
drop and plyline start, but a file can outlast its task, such as when another clone merges it: a state counts only
while the task's record is there.

The wait whose state the file holds keeps an OS lock on a second file while it runs. The system lets that lock go
however the process ends, so a reader can tell a killed wait from a live one where a process id couldn't: another
process may have it by then, and Windows has no signal 0 to ask with.
"""
import contextlib
import hashlib
import json
import math
import os
import signal
import sys
import time
from pathlib import Path
from typing import List, NamedTuple, Optional

from . import gate as gates, wait_history
from .errors import Stop
from .git import Git, GitError

# In APPROVAL the wait stays until a person approves the task, and takes no part in the queue for the lock
WAITING, CHECKING, APPROVAL, ENDED = PHASES = ("waiting", "checking", "approval", "ended")
# What can go wrong with a file or with asking git where it goes; none of it may reach the wait
IGNORED = (OSError, ValueError, GitError)
# Windows refuses to replace a file in the moment a reader has it open, and to open it in the moment it is replaced
REPLACE_TRIES = 5
REPLACE_PAUSE = 0.02
# Exit codes as the cli, the shell for Ctrl-C and Python for an unexpected error give them
FAILED, INTERRUPTED, CRASHED = 8, 130, 1


class State(NamedTuple):
    branch: str
    base: Optional[str]  # None when the wait ended before it read the task's record
    head: Optional[str]  # the task's commit on the remote as the wait last read it, None when it never did
    phase: str  # one of PHASES
    since: float  # when the phase began, in seconds since the epoch
    pid: int
    code: Optional[int] = None  # the exit code, once ended
    reason: Optional[str] = None  # one line, once ended or why it needs an approval
    log: Optional[str] = None  # the output of the check that failed
    running: bool = False  # whether the wait still runs; only read() sets it
    refused: Optional[str] = None  # the approval, as a commit, that the wait found to be of other changes
    digest: Optional[str] = None  # of the changes that need an approval
    began: Optional[int] = None  # when its task did, which is in no file; only wait_status.with_history sets it


TYPES = {"branch": str, "base": (str, type(None)), "head": (str, type(None)), "phase": str, "since": (int, float),
         "pid": int, "code": (int, type(None)), "reason": (str, type(None)), "log": (str, type(None)),
         "refused": (str, type(None)), "digest": (str, type(None))}


class _Files:
    def __init__(self, common_dir, name):
        folder = Path(common_dir) / "plyline" / "waits"
        self.state, self.draft, self.lock = (folder / f"{name}.{kind}" for kind in ("json", "tmp", "lock"))

    @classmethod
    def of(cls, common_dir, branch):
        # A hash, since branch names may hold slashes, differ only in case or be names Windows keeps for devices
        return cls(common_dir, hashlib.sha256(branch.encode()).hexdigest()[:32])

    def remove_state(self):
        for path in (self.state, self.draft):
            with contextlib.suppress(OSError):
                path.unlink()


def _take(path):
    """The lock file, open and locked, or None while another wait has it"""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+")
    try:
        gates.lock_file(handle)
        # Whoever had the lock may have removed the file after this opened it, and a lock on a removed file keeps
        # nobody out. Windows removes no open file
        if sys.platform == "win32" or os.path.samestat(os.fstat(handle.fileno()), os.stat(path)):
            return handle
    except OSError:
        pass
    handle.close()
    return None


def _give_back(handle, path):
    # Elsewhere than on Windows the file goes first: once unlocked, it could already be another wait's
    if sys.platform == "win32":
        handle.close()
    with contextlib.suppress(OSError):
        path.unlink()
    handle.close()


def _replace(source, target):
    for _ in range(REPLACE_TRIES - 1):
        try:
            return os.replace(source, target)
        except PermissionError:
            time.sleep(REPLACE_PAUSE)
    return os.replace(source, target)


def _one_line(message):
    lines = message.strip().splitlines() or [""]
    # What such a line announces is on the next one
    return f"{lines[0]} {lines[1].strip()}" if lines[0].endswith(":") and len(lines) > 1 else lines[0]


def _outcome(error):
    """The exit code and the reason of a wait this exception ends"""
    if isinstance(error, Stop):
        return error.code, _one_line(error.message)
    if isinstance(error, (GitError, ValueError)):
        return FAILED, _one_line(str(error))
    if isinstance(error, KeyboardInterrupt):
        return INTERRUPTED, "stopped by Ctrl-C"
    if isinstance(error, SystemExit):
        return error.code, f"stopped by {signal.Signals(error.code - 128).name}"
    return CRASHED, _one_line(f"{type(error).__name__}: {error}")


class Reporter:
    """Keeps the state of one wait while its with block runs; how the block ends becomes how the wait ended.

    When two waits run for one task, the file stays with the first one until that ends. The second takes it over at its
    next enter(), which the loops that wait for the lock and for an approval call on every look at the remote."""

    def __init__(self, git: Git, branch):
        self.git, self.branch = git, branch
        self.base: Optional[str] = None
        self.head: Optional[str] = None
        self.failed_log: Optional[Path] = None
        self.task_gone = False  # whether the task has no record, such as once it is dropped: then it has no state
        self.merged: Optional[str] = None  # the merge commit, once this wait landed it
        self.phases: List[wait_history.Phase] = []  # those that are over, all of them once the with block ended
        self._began = time.time()
        self._phase = self._since = None
        self._files: Optional[_Files] = None
        self._held = None
        self._written: Optional[State] = None

    def __enter__(self):
        return self

    def __exit__(self, _kind, error, _trace):
        self._close_phase(time.time())
        with contextlib.suppress(*IGNORED):
            wait_history.add(self.git.common_dir(), branch=self.branch, base=self.base, head=self.head,
                             start=self._began, end=time.time(), code=_outcome(error)[0] if error else 0,
                             merged=self.merged, phases=tuple(self.phases))
        with contextlib.suppress(*IGNORED):
            if error is None or self.task_gone:
                self._clear()
            # Whoever stops the wait answers nothing, so the file stays as a kill leaves it: the task still asks
            elif self._phase != APPROVAL or not isinstance(error, (KeyboardInterrupt, SystemExit)):
                code, reason = _outcome(error)
                self._write(State(self.branch, self.base, self.head, ENDED, time.time(), os.getpid(), code, reason,
                                  str(self.failed_log) if self.failed_log else None,
                                  # Of an Unapproved, whose module can't be imported here as it needs this one
                                  digest=getattr(error, "digest", None)))
        with contextlib.suppress(*IGNORED):
            if self._held:
                _give_back(self._held, self._files.lock)
                self._held = None

    def enter(self, phase, reason=None, refused=None, digest=None):
        """Writes only when something changed since the last time, so it costs nothing in a loop"""
        if phase != self._phase:
            now = time.time()
            self._close_phase(now)
            self._phase, self._since = phase, now
        with contextlib.suppress(*IGNORED):
            if self.task_gone:
                self._clear()
            else:
                self._write(State(self.branch, self.base, self.head, phase, self._since, os.getpid(),
                                  reason=reason and _one_line(reason), refused=refused, digest=digest))

    def _close_phase(self, now):
        if self._phase:
            self.phases.append(wait_history.Phase(self._phase, self._since, now))

    def spent(self, phase):
        """Seconds in all phases of this name that are over"""
        return sum(max(0.0, past.end - past.start) for past in self.phases if past.name == phase)

    def _owns(self):
        if self._files is None:
            self._files = _Files.of(self.git.common_dir(), self.branch)
        if self._held is None:
            self._held = _take(self._files.lock)
        return self._held is not None

    def _clear(self):
        if self._owns():
            self._files.remove_state()
            self._written = None

    def _write(self, state: State):
        if state == self._written or not self._owns():
            return
        # Dropped meanwhile: a check runs on without a look at the remote, and its end isn't news about any task now
        if self._written and not self._files.state.exists():
            return
        data = state._asdict()
        del data["running"], data["began"]
        self._files.draft.write_text(json.dumps(data), encoding="utf-8")
        _replace(self._files.draft, self._files.state)
        self._written = state


def forget(git: Git, branch):
    """Removes what a task of this name left here, once it is dropped or before a new one begins. A wait still
    running for it finds out by itself"""
    with contextlib.suppress(*IGNORED):
        files = _Files.of(git.common_dir(), branch)
        files.remove_state()
        if files.lock.exists():
            held = _take(files.lock)
            if held:
                _give_back(held, files.lock)


def _load(path):
    """The state in the file, or None when it is gone or holds something else. Raises PermissionError, which on
    Windows can mean that the wait is just replacing it"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        # An older plyline leaves out what it didn't know yet
        state = State(**{name: data[name] for name in TYPES if name in data})
        # JSON as Python reads it can hold NaN, infinity and numbers no time can be told from
        if not math.isfinite(state.since):
            return None
    except PermissionError:
        raise
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
        return None
    fits = all(isinstance(getattr(state, name), kind) for name, kind in TYPES.items())
    return state if fits and state.phase in PHASES else None


def _is_locked(path) -> Optional[bool]:
    """Whether a wait has the lock, or None when that can't be told"""
    try:
        # Over NFS only a file opened for writing can be locked; nothing is written
        handle, may_write = open(path, "r+b"), True
    except FileNotFoundError:
        return False
    except OSError:
        # Whoever may only read the repo can still try the lock on most file systems
        try:
            handle, may_write = open(path, "rb"), False
        except FileNotFoundError:
            return False
        except OSError:
            return None
    with handle:
        try:
            gates.lock_file(handle)
        except OSError as error:
            # What says that another process has it; with a file opened for reading it can also be NFS that refuses
            return True if may_write or isinstance(error, (BlockingIOError, PermissionError)) else None
    return False


def _look(files: _Files):
    state = _load(files.state)
    while state is not None:
        locked = _is_locked(files.lock)
        # A wait that ended or took over between the two reads would otherwise look killed
        again = _load(files.state)
        if again == state:
            if state.phase == ENDED:
                return state
            # A guess would call a wait that runs killed
            return None if locked is None else state._replace(running=locked)
        state = again
    return None


def read(common_dir) -> List[State]:
    """The states waits on this machine left, by branch; the caller leaves out those whose task has no record any more.
    Changes no file, and passes over those it can't read and those of a wait that may or may not still run. common_dir
    is the repo's .git, as Git.common_dir() gives it"""
    try:
        names = [path.stem for path in (Path(common_dir) / "plyline" / "waits").glob("*.json")]
    except OSError:
        return []
    found, denied = [], [_Files(common_dir, name) for name in names]
    for tried in range(REPLACE_TRIES):
        if tried:
            # Once for all of them, so that many files nobody may read hold up the dashboard no longer than one
            time.sleep(REPLACE_PAUSE)
        left, denied = denied, []
        for files in left:
            try:
                found.append(_look(files))
            except PermissionError:
                denied.append(files)
        if not denied:
            break
    return sorted((state for state in found if state is not None), key=lambda state: state.branch)
