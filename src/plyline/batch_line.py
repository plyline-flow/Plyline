"""The line: which waits on this machine stand ready to merge into a base, in files under
.git/plyline/batch/<base>/line/, so that the wait that gets the base's lock can take the others along.

The lock on the remote still decides who merges, and the leases of its push what merges. These files only tell one wait
about the others, so a wait that can't write them merges on its own, and one that believes a wrong one at worst checks
again.

Each wait keeps an OS lock on a file of its own while it stands in line, as wait_state does: a killed wait is out.
"""
import contextlib
import hashlib
import json
import secrets
import time
from pathlib import Path
from typing import List, NamedTuple, Optional

from .git import Git
from .wait_state import IGNORED, REPLACE_PAUSE, REPLACE_TRIES, give_back, is_locked, replace, take


class Entry(NamedTuple):
    branch: str
    head: str  # the commit the wait wants merged
    began: str  # the task's record, as a commit, when the wait began: another task can get the name later
    joined: float  # seconds since the epoch
    token: str  # tells this wait from an earlier or later one of the same task
    checking: List[str]  # while the wait checks a batch: the tokens of those in it


class Verdict(NamedTuple):
    """What the wait that checked a batch tells another one in it"""
    token: str
    head: str
    merged: bool
    message: str = ""  # why nothing merged
    log: str = ""


def _name(text):
    # As in wait_state: branch names may hold slashes, differ only in case or be names Windows keeps for devices
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def _load(path, kind):
    """What the file holds, or None when it is gone or holds something else"""
    for tried in range(REPLACE_TRIES):
        if tried:
            time.sleep(REPLACE_PAUSE)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            found = kind(**data)
        except PermissionError:
            continue  # on Windows, somebody may just be replacing it
        except (OSError, ValueError, TypeError, RecursionError):
            return None
        fits = all(type(value) is type(like) for value, like in zip(found, _LIKE[kind]))
        return found if fits else None
    return None


_LIKE = {Entry: Entry("", "", "", 0.0, "", []), Verdict: Verdict("", "", True)}


def _draft(path):
    return path.with_name(f"{path.name}.tmp")


def _save(path, value):
    _draft(path).write_text(json.dumps(value._asdict()), encoding="utf-8")
    replace(_draft(path), path)


class Line:
    def __init__(self, git: Git, base, branch, began):
        self.folder = Path(git.common_dir()) / "plyline" / "batch" / _name(base) / "line"
        self.branch, self.began, self._name = branch, began, _name(branch)
        self.token = secrets.token_hex(8)
        self.joined: Optional[float] = None
        self.entry: Optional[Entry] = None  # as it stands in the line; None while this wait isn't in it
        self._held = None

    def _files(self, name):
        return [self.folder / f"{name}.{kind}" for kind in ("json", "verdict", "lock")]

    def join(self, head):
        """Stands in line with this commit, in the place it had before. While another wait of the same task is there,
        this one stays out"""
        # Also counts for a wait that stays out, which can still get the base's lock
        self.joined = self.joined or time.time()
        if self.entry and self.entry.head == head:
            return
        with contextlib.suppress(*IGNORED):
            if self._held is None:
                lock = self._files(self._name)[2]
                self._held = take(lock)
                if self._held is None:
                    return
                self._clear(self._name)
            self._write(Entry(self.branch, head, self.began, self.joined, self.token, []))

    def _write(self, entry):
        _save(self._files(self._name)[0], entry)
        self.entry = entry

    def leave(self):
        with contextlib.suppress(*IGNORED):
            self.entry = None
            if self._held:
                self._clear(self._name)
                give_back(self._held, self._files(self._name)[2])
                self._held = None

    def _clear(self, name):
        """Takes out what the wait with this name left. Only for whoever has its lock"""
        for path in self._files(name)[:2]:
            for file in (path, _draft(path)):
                with contextlib.suppress(FileNotFoundError):
                    file.unlink()

    def others(self) -> List[Entry]:
        """The other waits in line that are still there and await no verdict, in the order they joined"""
        found = []
        with contextlib.suppress(*IGNORED):
            for path in self.folder.glob("*.json"):
                if path.stem == self._name and self._held:
                    continue
                entry = _load(path, Entry)
                locked = is_locked(path.with_suffix(".lock"))
                if locked is False:
                    self._remove_killed(path.stem)
                elif locked and entry and not self._verdict_on(entry):
                    found.append(entry)
        return sorted(found, key=lambda entry: (entry.joined, entry.branch))

    def _remove_killed(self, name):
        lock = self._files(name)[2]
        held = take(lock)
        if held:
            try:
                self._clear(name)
            finally:
                give_back(held, lock)

    def set_checking(self, entries: List[Entry]):
        """Tells the waits of these entries that a check runs for them, until called without any"""
        if self.entry:
            with contextlib.suppress(*IGNORED):
                self._write(self.entry._replace(checking=[entry.token for entry in entries]))

    def is_checked(self):
        """Whether another wait, which is still there, checks this one's commit along with its own"""
        return any(self.token in entry.checking for entry in self.others())

    def tell(self, entry: Entry, merged, message="", log=""):
        with contextlib.suppress(*IGNORED):
            _save(self._files(_name(entry.branch))[1], Verdict(entry.token, entry.head, merged, message, log))

    def verdict(self) -> Optional[Verdict]:
        """What the wait that checked this one's commit found"""
        return self._verdict_on(self.entry) if self.entry else None

    def _verdict_on(self, entry: Entry) -> Optional[Verdict]:
        """Not one on an earlier commit, which the wait never acts on and leaves there"""
        found = _load(self._files(_name(entry.branch))[1], Verdict)
        return found if found and (found.token, found.head) == (entry.token, entry.head) else None

    def forget_verdict(self):
        """Back in line, with the word of the other wait acted on"""
        with contextlib.suppress(OSError):
            self._files(self._name)[1].unlink()
