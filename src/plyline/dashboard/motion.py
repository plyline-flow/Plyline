"""What moves on the page right now

It only colors lines the views have drawn, so that a frame costs the few lines that move and not the whole page.
Nothing here imports Textual or reads a clock. What there was when the dashboard opened doesn't light up."""
from typing import Dict, List, NamedTuple, Sequence, Tuple

from .board import BASE, TASK, Board, Stage, TaskRow
from .detail_view import ARROW
from .drawing import DIM, GOLD, GREEN, RED, Line, length, takes_unicode, widens_signs
from .effects import (ASCII_SIGNS, FIREWORKS_LAST, FLASH, SIGNS, SWEEP_TAKES, Places, blank, breathe, fireworks, flash,
                      stream, sweep, sweep_lasts)
from .news import SETBACKS, Fresh
from .quest_view import reached
from .words import STAGES

# How long a row takes to fade once it lit up. One that needs the person takes longer, so that they notice it
FADES, NEED_FADES = 1, 2
EVERY = 1 / 15  # seconds between two frames
# The stages a task lights up on its way to, and those in which something goes on that a light can run to
AHEAD = (Stage.REVIEW, Stage.QUEUED, Stage.CHECKING)


class Flash(NamedTuple):
    color: str
    since: float
    lasts: float


class Sweep(NamedTuple):
    """The light that runs along with a task from one box to the other. Its row shows when it arrives"""
    stage: Stage
    since: float
    source: int  # the line the task stood on
    arrived: bool = False


def is_on(since, lasts, now):
    return 0 <= now - since < lasts


class Motion:
    def __init__(self, possible, encoding):
        self.on = self.possible = possible
        self._signs = SIGNS if takes_unicode(encoding) else ASCII_SIGNS
        if widens_signs():
            self._signs = self._signs.replace("★", "*")
        self._steps: Dict[str, float] = {}  # {key: the step a task is at}
        self._rows: Dict[str, TaskRow] = {}  # {key: the task as last seen}
        self._flashes: Dict[str, Flash] = {}
        self._sweeps: Dict[str, Sweep] = {}
        self._cleared: Dict[str, float] = {}  # {key of a base: when all its tasks were merged}
        self._lines: Sequence[Line] = ()
        self._places = Places()
        self._moved: Dict[int, Line] = {}  # those of the last frame that differ from the page at rest

    def toggle(self):
        self.on = self.possible and not self.on
        self._flashes, self._sweeps, self._cleared = {}, {}, {}

    def read(self, board: Board, fresh: Fresh, now):
        """What the last look brought"""
        ahead = self._went_ahead(board)
        moved, failed = self._came_and_went(board)
        if not self.on:
            return
        self._flashes.update({row.key: Flash(STAGES[row.stage], now, FADES) for row in ahead})
        self._flashes.update({key: Flash(RED, now, FADES) for key in failed})
        self._sweeps = {key: light for key, light in self._sweeps.items()
                        if key in self._rows and self._rows[key].stage is light.stage}
        # Where they stood until now, as the new page isn't drawn yet
        stood = {key: y for y, key in self._places.heads.items()}
        for key in moved:
            stage = self._rows[key].stage
            if key in stood:
                self._sweeps[key] = Sweep(stage, now, stood[key])
                self._flashes.pop(key, None)
            else:
                self._flashes[key] = Flash(STAGES[stage], now, FADES)
        # Not in the color a merged task keeps, which is too quiet to be noticed
        self._flashes.update({key: Flash(GREEN, now, FADES) for key in fresh.merged})
        for key in fresh.needs:
            is_base = key.startswith(BASE)
            self._flashes[key] = Flash(GOLD, now, FADES if is_base else NEED_FADES)
            if is_base:
                self._cleared[key] = now

    def _went_ahead(self, board: Board) -> List[TaskRow]:
        before, self._steps = self._steps, {}
        ahead = []
        for row in board.tasks:
            known = before.get(row.key)
            at = reached(row)
            if at is None:
                # Nobody can tell where it is, so it is where it was. As long as agents can't be read, a new task may
                # be anywhere
                at = known if known is not None or board.problem else 0
            if at is None:
                continue
            if row.stage is Stage.APPROVAL:
                # It waits at the step of the queue, and getting there once it has the approval is a step ahead
                at -= 0.5
            self._steps[row.key] = at
            if known is not None and at > known and row.stage in AHEAD:
                ahead.append(row)
        # A task that can't be read for a moment didn't start over
        unread = {f"{TASK}{branch}" for branch in board.unread}
        self._steps.update({key: at for key, at in before.items() if key in unread})
        return ahead

    def _came_and_went(self, board: Board) -> Tuple[List[str], List[str]]:
        """The keys of the tasks that moved to Merge to be checked or back as that failed, and of those whose wait
        failed where they stand. One that failed in the check before may come at the step it was at"""
        before = self._rows
        self._rows = {row.key: row for row in board.tasks}
        self._rows.update({key: before[key] for key in (f"{TASK}{branch}" for branch in board.unread)
                           if key in before})
        moved, failed = [], []
        for row in board.tasks:
            was = before.get(row.key)
            if was is None:
                continue
            if row.stage is Stage.CHECKING and was.stage is not Stage.CHECKING:
                moved.append(row.key)
            elif (row.stage is Stage.FAILED and (was.stage, was.since) != (row.stage, row.since)
                  and (was.stage is Stage.CHECKING or row.failure in SETBACKS)):
                (moved if was.stage is Stage.CHECKING else failed).append(row.key)
        return moved, failed

    def lay(self, lines: Sequence[Line], places: Places, now):
        """The page at rest, as it is until the next call"""
        if [len(lines), length(lines[0])] != [len(self._lines), length(self._lines[0]) if self._lines else 0]:
            # Where a task stood at another size is nowhere on this page
            self.land(now)
        self._lines, self._places, self._moved = lines, places, {}

    def land(self, now):
        """Has the tasks that are on their way arrive at once"""
        self._flashes.update({key: Flash(STAGES[light.stage], now, FADES) for key, light in self._sweeps.items()
                              if not light.arrived})
        self._sweeps = {}

    def frame(self, now) -> Dict[int, Line]:
        """{line number: the line} of all that may have changed since the last frame"""
        if not self.on:
            return {}
        self._forget(now)
        lines, places = self._lines, self._places
        moved = {y: breathe(lines[y], breath, now) for y, breath in places.breaths.items()}
        targets = {key: y for y, key in places.heads.items()}
        for key in (key for key, light in self._sweeps.items() if not light.arrived):
            y = targets[key]
            while places.rows.get(y) == key:
                moved[y] = blank(lines[y], places.rows_width)
                y += 1
        for y, lit in self._lit().items():
            part = FLASH * (1 - (now - lit.since) / lit.lasts)
            moved[y] = flash(moved.get(y, lines[y]), lit.color, part)
        for key, light in self._sweeps.items():
            moved.update(sweep({**dict(enumerate(lines)), **moved}, light.source, targets[key], places.rows_width,
                               STAGES[light.stage], now - light.since))
        for since in self._bursts():
            lit = fireworks([moved.get(y, lines[y]) for y in places.sky], now - since, self._signs)
            moved.update({places.sky[at]: line for at, line in lit.items()})
        if places.stream:
            moved.update(stream(lines, places, now))
        before, self._moved = self._moved, moved
        return {**{y: lines[y] for y in before}, **moved}

    def goes_on(self) -> bool:
        """Whether the next frame can differ from the last one"""
        return self.on and bool(self._places.breaths or self._places.stream or self._lit() or self._sweeps
                                or self._bursts())

    def _forget(self, now):
        """Drops what is over, and what began later than now: the clock was set back, and would come to it again"""
        targets = {key: y for y, key in self._places.heads.items()}
        going: Dict[str, Sweep] = {}
        for key, light in self._sweeps.items():
            age, target = now - light.since, targets.get(key)
            runs = age >= 0 and target not in (None, light.source)
            arrives = light.since + SWEEP_TAKES if runs else now
            if not light.arrived and now >= arrives:
                self._flashes[key] = Flash(STAGES[light.stage], arrives, FADES)
                light = light._replace(arrived=True)
            if runs and age < sweep_lasts(light.source, target):
                going[key] = light
        self._sweeps = going
        self._flashes = {key: lit for key, lit in self._flashes.items() if is_on(lit.since, lit.lasts, now)}
        self._cleared = {key: since for key, since in self._cleared.items() if is_on(since, FIREWORKS_LAST, now)}

    def _lit(self) -> Dict[int, Flash]:
        return {y: self._flashes[key] for y, key in self._places.heads.items() if key in self._flashes}

    def _bursts(self) -> List[float]:
        """When those that go on began, each once however many bases it is for"""
        return sorted({self._cleared[key] for key in self._places.heads.values() if key in self._cleared})


def arrows(lines: Sequence[Line], item) -> Tuple[Sequence[Tuple[int, int]], str]:
    """(where the arrows on the way to the step this task is at stand on its page, the color of that step). None while
    it waits for somebody, failed, or nothing goes on"""
    if not isinstance(item, TaskRow) or item.stage not in AHEAD:
        return (), ""
    found = [(y, at) for y, line in enumerate(lines) for at, piece in enumerate(line) if piece == (ARROW, DIM)]
    return found[:reached(item)], STAGES[item.stage]
