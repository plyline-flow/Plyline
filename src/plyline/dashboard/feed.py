"""Reads what the dashboard shows, again and again, in threads of its own, so that the screen never waits

Nothing here imports Textual. Whatever a read raises becomes a line to show, and the next read tries again."""
import threading
import time
from dataclasses import dataclass, replace
from typing import Dict, Optional, Tuple

from .. import overview, wait_state
from ..git import GitError
from ..overview import Delivery, Overview
from ..settings import Settings
from ..wait_status import one_line, with_history
from .approver import Approver
from .background_git import BackgroundGit
from .board import Board, Event, branches, build, merge_events
from .checks import Checks
from .claude_source import ClaudeSource, Snapshot

LOCAL_EVERY = 2
# plyline.every may be 0, and git would then run without a pause
SHORTEST = 0.5
# How long a task's agents are remembered. A shorter time would make a long task look younger than it is
RECENT = 7 * 24 * 3600


@dataclass(frozen=True)
class Look:
    """What is known at one moment"""
    board: Optional[Board] = None  # None until the remote was read for the first time
    read_at: Optional[float] = None  # when the last read of the remote that worked began
    target: Optional[str] = None  # None when no branch is known to deliver to
    missing: Tuple[str, ...] = ()  # bases that were asked for and aren't on the remote
    trouble: Optional[str] = None  # why the remote couldn't be read the last time
    local_trouble: Optional[str] = None  # why something on this machine couldn't


def _why(error):
    if not isinstance(error, GitError):
        return one_line(f"{type(error).__name__}: {error}")
    lines = [line for line in str(error).splitlines() if line.strip()] or ["git failed"]
    # What such a line announces is on the next one; git's advice after that would only push it off the screen
    return one_line(" ".join(lines[:2] if lines[0].endswith(":") else lines[:1]))


class Feed:
    """look is the newest Look; it is replaced, never changed. bases and into are what the command was given"""

    def __init__(self, git: BackgroundGit, settings: Settings, bases=None, into=None, clock=time.time):
        self.git, self.settings, self.clock = git, settings, clock
        self.bases = tuple(bases or [settings.base])
        self.remote_every = LOCAL_EVERY if git.local else max(SHORTEST, settings.every)
        self.began = clock()
        self.look = Look(target=into)
        self._given = list(bases) if bases else None
        self._into = into
        self._remote: Tuple[Optional[Overview], Optional[float], Optional[str]] = (None, None, None)
        self._folders = self._claude = None
        self._events: Tuple[Event, ...] = ()
        self._histories: Dict[str, overview.History] = {}
        self._checks = Checks(git)
        self._stopping, self._news, self._due = threading.Event(), threading.Event(), threading.Event()
        # With a git of its own, so that no slow read of the remote is ended together with an approval
        self.approver = Approver(BackgroundGit(git.cwd, git.remote), self._due.set)

    def start(self):
        for watch in (self._watch_remote, self._watch_local):
            # Daemons, so that neither a slow read nor a git that won't end keeps the command from ending
            threading.Thread(target=watch, daemon=True).start()

    def stop(self):
        self._stopping.set()
        self._news.set()
        self._due.set()
        self.git.close()
        self.approver.stop()

    def _watch_remote(self):
        while True:
            # Before the read, as an approval that comes while it goes on may be missing from it, and before the look
            # at whether to stop, which would otherwise be forgotten here
            self._due.clear()
            if self._stopping.is_set():
                return
            self.read_remote()
            self._news.set()
            self._due.wait(self.remote_every)

    def _watch_local(self):
        while not self._stopping.is_set():
            self._news.clear()
            self.read_local()
            self._news.wait(LOCAL_EVERY)

    def read_remote(self):
        # Anything that changes while git reads may be missing from what it read
        began = self.clock()
        last = self._remote[0]
        # The record that names a task's base goes with the merge, so only the last read still knows that base
        seen = [base.name for base in last.bases] if last else []
        try:
            found = overview.read(self.git, self.settings, self._given, self._into, seen)
        except Exception as error:  # noqa: BLE001 - a screen left open for hours has to outlive whatever comes up
            self._remote = (*self._remote[:2], _why(error))
            return
        # Kept once it is known, so that switching branches in the main checkout doesn't change what is compared
        self._into = self._into or next((base.target for base in found.bases if base.target), None)
        self._remote = found, began, None

    def read_local(self):
        """Reads this machine's side and puts it together with the last read of the remote"""
        found, read_at, trouble = self._remote
        self.look = replace(self.look, trouble=trouble)
        try:
            snapshot = self._agents(found)
            if found is None:
                return
            left = wait_state.read(self._folders[0])
            tasks, waits = with_history(self.git, found.tasks, left, self._histories)
            # Asked for only while something can be checked, as each base costs a git command once it moved
            typical = {base.name: self._checks.typical(base.name, base.sha) for base in found.bases if found.tasks}
            made = build(found._replace(tasks=tasks), read_at, waits, snapshot, self.clock(), self.settings.stale,
                         self.settings.turn, typical)
            self._events = merge_events(self._events, made.events)
        except Exception as error:  # noqa: BLE001 - as above
            self.look = replace(self.look, local_trouble=_why(error))
            return
        self.look = Look(replace(made, events=self._events), read_at, self._into, self._missing(found, made), trouble)

    def _agents(self, found):
        if self._claude is None:
            self._folders = self.git.common_dir(), self.git.worktrees_dir()
            self._claude = ClaudeSource(*self._folders, recent=RECENT)
        try:
            return self._claude.read(branches(found) if found else [], self.clock())
        except Exception as error:  # noqa: BLE001 - the tasks still show without their agents
            return Snapshot((), f"can't read Claude Code's records: {_why(error)}", 0)

    def _missing(self, found, made):
        """The board leaves out a base without a branch that no task uses, which is all there is after a typing error"""
        gone = [one_line(base.name) for base in found.bases if base.delivery is Delivery.NO_BASE]
        return tuple(gone) if self._given or not made.bases else ()
