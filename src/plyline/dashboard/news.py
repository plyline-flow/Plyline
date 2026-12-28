"""What came up while the dashboard is open and deserves a sound or a light, and how many merges in a row it saw

Nothing here imports Textual, draws or reads a clock. What there was when the dashboard opened is no news."""
import math
from typing import List, NamedTuple, Optional, Set

from ..overview import Delivery
from ..wait_status import Failure
from .board import BASE, TASK, Board, DoneRow

# The other ways a wait ends say nothing about whether the work goes well: it lacks a word from somebody, or was stopped
SETBACKS = (Failure.CHECK, Failure.CONFLICT, Failure.TIMEOUT)


class Fresh(NamedTuple):
    """What the last look brought"""
    merged: List[str]  # keys of done rows
    needs: List[str]  # keys of what began to need the person


class News:
    def __init__(self):
        self._begun: Set[str] = set()  # branches seen in progress
        # Keys of the merges seen; the events drop old ones that still wait for their delivery
        self._known: Set[str] = set()
        self._needs: Optional[Set[str]] = None  # keys of what needed the person at the last look; None before the first
        self._old_setbacks: Set[str] = set()  # keys of the events there were at the first look
        self._merges: List[int] = []  # when each merge since then began its check
        self._setback = -math.inf  # when the last one was

    @property
    def combo(self):
        """How many tasks merged since the last setback. By their times and not in the order they were seen, as this
        machine is read more often than the remote. git keeps whole seconds, and a merge in the second of a setback
        came after it: the next task gets the lock once a check failed"""
        return sum(self._setback == -math.inf or time >= int(self._setback) for time in self._merges)

    def read(self, board: Board, last_read) -> Fresh:
        """last_read is when the remote was read for the look before this one"""
        first = self._needs is None
        merged = [] if first else [row for row in board.done if self._is_new(row, last_read)]
        self._merges += [row.time for row in merged]
        self._known.update(row.key for row in board.done)
        self._begun.update(row.branch for row in board.tasks)
        self._begun.update(board.unread)
        self._count_setbacks(board, first)
        return Fresh([row.key for row in merged], self._new_needs(board, merged, first))

    def _is_new(self, row: DoneRow, last_read):
        """A merge can also be old and only now read, when its base or its commits couldn't be before"""
        return row.key not in self._known and (row.branch in self._begun or row.time > last_read)

    def _count_setbacks(self, board: Board, first):
        setbacks = {event.key: event.time for event in board.events if event.failure in SETBACKS}
        if first:
            self._old_setbacks = set(setbacks)
        self._setback = max([self._setback, *(time for key, time in setbacks.items() if key not in self._old_setbacks)])

    def _new_needs(self, board: Board, merged: List[DoneRow], first) -> List[str]:
        needs = [item.key for item in board.attention]
        # Of these nobody can tell right now whether they need the person, so they count as before
        unread = {f"{TASK}{branch}" for branch in board.unread}
        # A task that can't be read may be of any base, so none counts as ready to deliver next to one
        unread.update(f"{BASE}{base.name}" for base in board.bases if board.unread or base.delivery is Delivery.UNREAD)
        before = unread if first else self._needs
        self._needs = {*needs, *(before & unread)}
        if first:
            return []
        # A task may have begun and merged since the last look, so that nobody saw the base wait for it
        again = {f"{BASE}{row.into}" for row in merged}
        return [key for key in needs if key not in before or key in again]
