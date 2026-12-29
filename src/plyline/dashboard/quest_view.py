"""The box with the tasks in progress: what needs the person pinned to its top, and below it the other tasks and
agents. A task that is being checked stands in Merge instead

A task takes two lines where all of them fit that way. The second one begins with five signs for the steps on the way
to the integration branch. Lines that are left over go to the notes that take more than one."""
from dataclasses import replace
from typing import List, NamedTuple, Optional, Tuple

from ..wait_status import duration
from .board import ANSWER_AGENT, READ_AND_APPROVE, Attention, Board, Stage, Step, TaskRow
from .claude_source import Agent
from .drawing import DIM, GOLD, SELECTED, TEXT, Line, bold, cell, cut, fill, frame, length, on, rule, wrap
from .effects import NEED_BREATHS, Places
from .lists import Row, plain, select, visible
from .words import (AGENTS, SIGN_WIDTH, STAGES, STATE_WIDTH, Marks, agent_key, agent_name, agent_note, agent_time, link,
                    name, plural, worker)

NAME_AT = SIGN_WIDTH + STATE_WIDTH + 2  # the column of a row where its name begins, and the note below it
# The rows that show at least before the line about the selected one takes room from them
FEWEST_ROWS = 3
# The next step of both kinds of approvals in one line of the smallest window, where two would push out another row
EITHER_WAY = f"{READ_AND_APPROVE}, or answer in the conversation"
APPROVED_AT = 2  # the step a task without an approval waits at, among those of a row


class Pin(NamedTuple):
    """Something that needs the person"""
    item: Attention
    row: Optional[TaskRow]  # None for a base, and for a task whose record can't be read
    key: Optional[str]  # what it selects


class Form(NamedTuple):
    """One way to write the list"""
    pins: List[Row]
    rest: List[Row]
    tall: bool  # whether each task has a line for its note


class Quests:
    """What the box has to show, in lines of this width"""

    def __init__(self, board: Board, width, now, marks: Marks):
        self.board, self.width, self.now, self.marks = board, width, now, marks
        tasks = {row.key: row for row in board.tasks}
        self.pins = [Pin(item, tasks.get(item.key), item.key if item.key in tasks else None)
                     for item in board.attention]
        self.fixed = {pin.item.key for pin in self.pins if pin.key is None}  # of rows that can't be selected
        self.places = Places()  # with the lines of the box as last drawn, from 0 on
        self.spare = 0  # how many more lines the notes may take than one each
        lowest = self.form(False, False)
        self.keys = [key for key in dict.fromkeys(key for _, key in (*lowest.pins, *lowest.rest))
                     if key and key not in self.fixed]
        self.others_count = len(lowest.rest)
        self.least = 2 + len(lowest.pins) + min(1, len(lowest.rest))

    def form(self, tall_pins, tall, spare=0) -> Form:
        # In the order they are read, so that what needs the person gets the spare lines first
        self.spare = spare
        pins = self.pinned(self.pins, tall_pins)
        return Form(pins, self.others(tall), tall)

    def fit(self, room) -> Tuple[Form, int]:
        """(how to write the list in a box of at most this many lines, how many of them it takes)"""
        for given in ((True, True), (True, False), (False, False)):
            form = self.form(*given)
            left = room - 2 - len(form.pins) - len(form.rest)
            if left >= 0:
                break
        about = 2 if self.keys and not form.tall else 0
        if left > about:
            form = self.form(*given, left - about)
        return form, min(room, 2 + len(form.pins) + len(form.rest) + about)

    # What needs the person

    def pinned(self, pins: List[Pin], tall) -> List[Row]:
        """What several need as their next step stands once, below the last of them, unless each has room for it"""
        rows: List[Row] = []
        both = {READ_AND_APPROVE, ANSWER_AGENT}
        if not tall and both <= {pin.item.next_step for pin in pins}:
            pins = [pin._replace(item=replace(pin.item, next_step=EITHER_WAY)) if pin.item.next_step in both else pin
                    for pin in pins]
        for at, pin in enumerate(pins):
            step = pin.item.next_step
            if pin.item.branch is None:
                lines, told = self.complete(pin.item, tall), False
                step = step if tall else "Ask your agent to deliver it"
            else:
                lines, told = self.approval(pin, tall)
            rows += [(line, pin.item.key) for line in lines]
            following = pins[at + 1].item.next_step if at + 1 < len(pins) else None
            if not told and following != pin.item.next_step:
                indent = next(indent for indent in (NAME_AT, SIGN_WIDTH, 0)
                              if not indent or indent + length([(step, "")]) <= self.width)
                rows += plain([[(" " * indent, TEXT), (text, bold(TEXT))] for text in wrap(step, self.width - indent)])
        return rows

    def approval(self, pin: Pin, tall) -> Tuple[List[Line], bool]:
        """(its lines, whether they have the next step)"""
        item, row, _ = pin
        called = item.title or item.branch
        who = worker(row, self.board.problem) if row else ""
        elapsed = "" if row is None or row.elapsed is None else duration(row.elapsed)
        note = row.note if row else item.text
        color = STAGES[Stage.APPROVAL]
        if not tall:
            return [self.short("!", Stage.APPROVAL.value, color, link, called, who, note, elapsed)], False
        whole: Line = [(f"{note}.  ", TEXT), (item.next_step, bold(TEXT))]
        told = length(whole) <= self.width - NAME_AT
        return [self.head("!", Stage.APPROVAL.value, color, link, called, who, elapsed),
                *([self.below(whole, row)] if told else self.note(note, TEXT, row))], told

    def complete(self, item: Attention, tall) -> List[Line]:
        """A base whose tasks all merged"""
        base = next(base for base in self.board.bases if base.name == item.base)
        count = f"{'at least ' if base.more else ''}{plural(base.merged, 'task')}"
        known = [base.name] if len(self.board.bases) > 1 else []
        if base.unchecked:
            known.append(f"{base.unchecked} of them without a check")
        line: Line = [(" ? ", bold(GOLD)), (f"QUEST COMPLETE  {count} merged", bold(GOLD))]
        more = "; ".join(known)
        whole = [*line, (f"  {more}" if more else "", TEXT)]
        apart = tall and length(whole) > self.width
        head = fill(line if apart else whole, self.width)
        rest = wrap(more, self.width - SIGN_WIDTH) if apart else []
        return [head, *([(" " * SIGN_WIDTH, TEXT), (text, TEXT)] for text in rest)]

    # The others

    def others(self, tall) -> List[Row]:
        board = self.board
        asking = {item.key for item in board.attention}
        rows: List[Row] = []
        for row in board.tasks:
            if row.key not in asking and row.stage is not Stage.CHECKING:
                rows += [(line, row.key) for line in self.task(row, tall)]
        named = {item.branch for item in board.attention}
        rows += plain([[(" " * SIGN_WIDTH, TEXT), ("Can't read this task yet: ", DIM), (link(branch), TEXT)]
                       for branch in board.elsewhere if branch not in named])
        if not self.count():
            rows = plain([[("No other tasks in progress", DIM)]] if board.checking or board.strangers else
                         [[("No tasks in progress", TEXT)],
                          [('An agent begins one with plyline start <branch> "<title>" "<scope>"', DIM)]])
        if board.unmatched:
            rows.append(([(f"Other agents {len(board.unmatched)}", DIM)], None))
            rows += [(line, agent_key(agent)) for agent in board.unmatched for line in self.agent(agent, tall)]
        if board.problem:
            rows += plain([[("! ", bold(GOLD)), (f"Agents don't show: {board.problem}", GOLD)]])
        elif board.skipped:
            rows += plain([[(f"  {plural(board.skipped, 'agent record')} couldn't be read, so an agent may be missing",
                             DIM)]])
        return rows

    def task(self, row: TaskRow, tall) -> List[Line]:
        given = "", row.stage.value, STAGES[row.stage], link, name(row), worker(row, self.board.problem)
        elapsed = "" if row.elapsed is None else duration(row.elapsed)
        if not tall:
            return [self.short(*given, row.note, elapsed)]
        return [self.head(*given, elapsed), *self.note(row.note, TEXT, row)]

    def agent(self, agent: Agent, tall) -> List[Line]:
        given = "", *AGENTS[agent.state], cut, agent_name(agent), agent.kind or "agent"
        note, elapsed = agent_note(agent, self.now), agent_time(agent, self.now)
        if not tall:
            return [self.short(*given, note, elapsed)]
        return [self.head(*given, elapsed), *self.note(note, DIM, None)]

    # One row

    def start(self, sign, state, color) -> Line:
        return [(f" {sign or ' '} ", bold(GOLD)), (cell(f" {state}", STATE_WIDTH), bold(color)), ("  ", TEXT)]

    def short(self, sign, state, color, write, called, who, note, elapsed) -> Line:
        """In one line; write puts the name in a width"""
        width = self.width
        title_width = min(42, max(18, width * 22 // 100))
        agent_width = min(18, max(11, width // 8)) if width >= 66 else 0
        note_width = width - NAME_AT - title_width - 2 - (agent_width + 2 if agent_width else 0) - 7
        line = [*self.start(sign, state, color),
                (f"{cell(write(called, title_width), title_width)}  ", bold(GOLD if sign else TEXT))]
        if agent_width:
            line.append((f"{cell(who, agent_width)}  ", DIM))
        return [*line, (cell(note, note_width), DIM), (cell(elapsed, 7, right=True), DIM)]

    def head(self, sign, state, color, write, called, who, elapsed) -> Line:
        """The first of two lines"""
        width = self.width
        agent_width = min(18, max(11, width // 8))
        title_width = width - NAME_AT - 2 - agent_width - 7
        return [*self.start(sign, state, color), (cell(write(called, title_width), title_width + 2),
                                                  bold(GOLD if sign else TEXT)),
                (cell(who, agent_width, right=True), DIM), (cell(elapsed, 7, right=True), DIM)]

    def below(self, line: Line, row: Optional[TaskRow] = None) -> Line:
        """A line under the first one, which begins with how far the task is if there is one"""
        steps = squares(row, self.marks) if row else []
        start: Line = [(" " * (SIGN_WIDTH + 1), TEXT), *steps]
        return [*start, (" " * (NAME_AT - length(start)), TEXT), *fill(line, self.width - NAME_AT)]

    def note(self, text, color, row: Optional[TaskRow]) -> List[Line]:
        """In as many lines as it takes and there are"""
        width = self.width - NAME_AT
        parts = wrap(text, width)
        count = min(len(parts), 1 + self.spare)
        self.spare -= count - 1
        if count < len(parts):
            parts = [*parts[:count - 1], cut(" ".join(parts[count - 1:]), width)]
        return [self.below([(part, color)], None if at else row) for at, part in enumerate(parts)]

    # The box

    def box(self, form: Form, choice, size) -> List[Row]:
        """choice is what the person chose; where its lists begin moves along with what is selected"""
        room = size - 2
        selected_below = any(key == choice.key for _, key in form.rest if key)
        pins, hidden = self.pins_in(form, room - selected_below, choice)
        room -= len(pins)
        extra: List[Row] = []
        if self.keys and not form.tall and room > min(len(form.rest), FEWEST_ROWS):
            extra = plain([about(choice.key, self.board, self.now)])
            # The line between is the first to go
            if room > 1 + len(form.rest):
                extra = plain([rule(self.width + 4)]) + extra
        shown: List[Row] = []
        left_out = f"{len(form.rest)} below" if form.rest else ""
        if room > len(extra) and form.rest:
            choice.tasks_top, shown, left_out = visible(form.rest, room - len(extra), choice.tasks_top, choice.key)
        shown = [*pins, *shown]
        lines: List[Line] = []
        before = None
        for line, key in shown:
            if key and key == choice.key:
                line = on(line, SELECTED) if key == before else select(line, self.width)
            lines.append(line)
            before = key
        more = [f"+{hidden} more need you" if hidden else "", left_out]
        boxed = frame(self.title(), [*lines, *(line for line, _ in extra)], self.width + 4, lead="Quest log",
                      right="elapsed" if self.keys else "", below=", ".join(filter(None, more)))
        self.places = self.moving([key for _, key in shown])
        return list(zip(boxed, [None, *(None if key in self.fixed else key for _, key in shown),
                                *[None] * (len(extra) + 1)]))

    def moving(self, keys: List[Optional[str]]) -> Places:
        """Where something may move, given the key each line in the box is about"""
        places = Places()
        breaths = {pin.item.key: NEED_BREATHS for pin in self.pins if pin.item.branch is not None}
        before, at = None, 0  # at counts the lines of a row
        for y, key in enumerate(keys, 1):
            at = at + 1 if key == before else 0
            if key and not at:
                places.heads[y] = key
            if key in breaths and at < len(breaths[key]):
                places.breaths[y] = breaths[key][at]
            before = key
        return places

    def pins_in(self, form: Form, room, choice) -> Tuple[List[Row], int]:
        """(what shows of what needs the person, how many are left out). Without its next step nothing helps them, so
        that comes with as many as fit"""
        if len(form.pins) <= room or len(self.pins) < 2:
            return form.pins[:room], 0
        rows: List[Row] = []
        for count in range(len(self.pins) - 1, 0, -1):
            choice.pins_top, shown, _ = visible(self.pins, count, choice.pins_top, choice.key)
            rows = self.pinned(shown, False)
            if len(rows) <= room:
                return rows, len(self.pins) - count
        return rows[:room], len(self.pins) - 1

    def count(self):
        """How many tasks are in progress, without those Merge lists"""
        return len(self.board.tasks) - len(self.board.checking) + len(self.board.elsewhere)

    def title(self) -> Line:
        line = [(f"In progress {self.count()}", bold(TEXT))]
        count = len(self.board.attention)
        if count:
            line += [("   ", TEXT), (f"! {count} need{'s' if count == 1 else ''} you", bold(GOLD))]
        return line


def reached(row: TaskRow) -> Optional[int]:
    """Which of its steps a task is at, or None when nobody can tell"""
    steps = [step for _, step in row.steps]
    if row.stage is Stage.APPROVAL:
        return APPROVED_AT
    # An agent may still work on a task that failed, which doesn't tell where it failed
    looked_for = Step.FAILED if row.stage is Stage.FAILED else Step.ACTIVE
    return max((at for at, step in enumerate(steps) if step is looked_for), default=None)


def squares(row: TaskRow, marks: Marks) -> Line:
    """A sign for each of its steps"""
    at, line = reached(row), []
    for n, (_, step) in enumerate(row.steps):
        mark = ((marks.here, STAGES[row.stage]) if n == at else
                marks.past if step in (Step.DONE, Step.ACTIVE) else marks.ahead)
        line += [(" ", TEXT), mark] if n else [mark]
    return line


def about(key, board: Board, now) -> Line:
    """The selected row's branch and its note, which the row itself may cut"""
    for row in board.tasks:
        if row.key == key:
            return [(row.branch, TEXT), (f"  {row.note}", DIM)]
    for agent in board.unmatched:
        if agent_key(agent) == key:
            return [(agent.branch or "No branch known", TEXT),
                    (f"  {agent_name(agent)}; {agent_note(agent, now)}", DIM)]
    for row in board.done:
        if row.key == key:
            return [(row.branch, TEXT), (f"  merged into {row.into} as {row.commit[:7]}", DIM)]
    return []
