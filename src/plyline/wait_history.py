"""One line of JSON for each plyline wait that ended on this machine, in .git/plyline/history.jsonl, for plyline stats
and for whatever else a person points at the file.

A side note only, like wait_state: a wait that can't write its line goes on without. Lines are only ever added, so a
tool that follows the file reads each once. Once the file is full it is renamed, taking the place of the one renamed
before it, and a new one begins.

A killed wait leaves no line, since nothing of it is left to write one.
"""
import contextlib
import json
import math
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import List, NamedTuple, Optional, Tuple

from . import gate as gates

# Goes up only when a field changes its meaning or goes away; readers pass over fields they don't know
FORMAT = 1
# Some thousand waits. With the older file, twice as much is the most the history takes
FULL = 1_000_000
LOCK_LIMIT = 1  # seconds
LOCK_PAUSE = 0.02


class Phase(NamedTuple):
    name: str  # wait_state.WAITING, CHECKING or APPROVAL
    start: float  # in seconds since the epoch, as all times here
    end: float


class Entry(NamedTuple):
    id: str
    branch: str
    base: Optional[str]  # None, as head, when the wait ended before it read them
    head: Optional[str]
    start: float
    end: float
    code: int  # the exit code
    merged: Optional[str]  # the merge commit; None with code 0 when another wait had merged the task
    phases: Tuple[Phase, ...]
    clone: Optional[str] = None  # which clone it ran in; only shared_history sets it, and no file holds it

    def spent(self, name):
        """Seconds in all phases of this name, or None when there was none"""
        found = [phase for phase in self.phases if phase.name == name]
        # A clock set back makes a phase end before it began
        return sum(max(0.0, phase.end - phase.start) for phase in found) if found else None


def files(common_dir):
    """The older file and the one that grows"""
    folder = Path(common_dir) / "plyline"
    return folder / "history.1.jsonl", folder / "history.jsonl"


def _written(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _read_time(text):
    # Python 3.9 doesn't know the Z
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise ValueError(f"{text} names no time zone")
    return moment.timestamp()


def as_line(entry: Entry):
    phases = [{"phase": phase.name, "start": _written(phase.start), "end": _written(phase.end)}
              for phase in entry.phases]
    data = {"v": FORMAT, **entry._asdict(), "start": _written(entry.start), "end": _written(entry.end),
            "phases": phases}
    if entry.clone is None:
        del data["clone"]
    return json.dumps(data)


def _parse(line) -> Optional[Entry]:
    """None for a line cut off by a full disk or a power cut, or of a format this plyline doesn't know"""
    try:
        data = json.loads(line)
        if data["v"] != FORMAT:
            return None
        phases = tuple(Phase(str(phase["phase"]), _read_time(phase["start"]), _read_time(phase["end"]))
                       for phase in data["phases"])
        given = {name: data[name] for name in Entry._fields if name != "clone"}
        entry = Entry(**{**given, "start": _read_time(data["start"]), "end": _read_time(data["end"]), "phases": phases})
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, OSError, RecursionError):
        return None
    texts = [entry.id, entry.branch, *(text for text in (entry.base, entry.head, entry.merged) if text is not None)]
    return entry if all(isinstance(text, str) for text in texts) and type(entry.code) is int else None


@contextlib.contextmanager
def locked(path, limit):
    """Raises OSError when another process has the file locked for this many seconds"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+") as handle:
        deadline = time.monotonic() + limit
        while True:
            try:
                gates.lock_file(handle)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(LOCK_PAUSE)
        # Closing the file lets the lock go
        yield


def add(common_dir, **fields):
    """Raises OSError or ValueError when the line can't be written; fields are those of Entry without its id"""
    older, current = files(common_dir)
    line = as_line(Entry(id=uuid.uuid4().hex, **fields)).encode() + b"\n"
    # Keeps waits that end at the same moment from renaming the file under each other
    with locked(current.with_name("history.lock"), LOCK_LIMIT):
        with contextlib.suppress(OSError):  # none yet, or on Windows one that somebody reads: it goes on growing
            if current.stat().st_size >= FULL:
                os.replace(current, older)
        with open(current, "a+b") as file:
            if file.tell():
                file.seek(-1, os.SEEK_END)
                if file.read(1) != b"\n":
                    line = b"\n" + line
            file.write(line)


def parse(text, since=-math.inf) -> List[Entry]:
    """The waits these lines hold that ended at or after this time"""
    entries = (_parse(line) for line in text.splitlines())
    return [entry for entry in entries if entry is not None and entry.end >= since]


def read(common_dir, since=-math.inf) -> List[Entry]:
    """The waits that ended at or after this time, in the order they ended"""
    found = {}
    for path in files(common_dir):
        with contextlib.suppress(FileNotFoundError):
            for entry in parse(path.read_text(encoding="utf-8", errors="replace"), since):
                # Renamed between the two reads, the same file would count twice
                found[entry.id] = entry
    return sorted(found.values(), key=lambda entry: entry.end)
