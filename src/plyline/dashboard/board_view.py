"""The main page: what needs the person, the merge locks, the tasks, what is done, and what happened"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from ..overview import Delivery
from ..wait_status import duration
from .board import MERGE, Attention, BaseRow, Board, DoneRow, LockRow, LockStatus, Stage, Step, TaskRow
from .claude_source import Agent
from .drawing import (ALARM, DIM, GOLD, RED, SELECTED, TEXT, YELLOW, Line, bold, cell, cut, fill, frame, length,
                      light_frame, on, rule, sweep, wrap)
from .feed import Look
from .top_view import Setting, footer, header, notices
from .words import (AGENTS, ALARMS, CHECK, MERGED, STAGES, agent_key, agent_name, agent_note, agent_time, event_line,
                    name, names, plural, unseen, worker)

NEWEST_DONE = 3
FEWEST_EVENTS = 3  # a box with one line in it
STAGE_WIDTH = 10
# Where both of these fit the events get a column of their own, as longer lines would only spread the tasks out. In a
# narrower one the events are cut before they say what happened
NARROWEST_LEFT, NARROWEST_RIGHT = 100, 72
# The tasks get this much before the events get more than they need, and beyond both the two grow alike
LEFT, RIGHT = 120, 90
FEWEST_TASKS = 3
# How often the frame lights up while the light is on it. More than three times a second can set off a seizure
FLASHES = 3


@dataclass
class Choice:
    """What the person chose to see"""
    key: Optional[str] = None
    all_done: bool = False
    tasks_top: int = 0
    done_top: int = 0
    seen: Set[str] = field(default_factory=set)  # keys of the events that were on the screen at a key press
    order: List[str] = field(default_factory=list)  # what could be selected the last time


@dataclass
class Page:
    lines: List[Line]
    rows: Dict[int, str]  # the key each line is about
    rows_width: int  # beyond that column the lines are about something else
    order: List[str]  # the keys that can be selected, from top to bottom
    shows_events: bool


Row = Tuple[Line, Optional[str]]  # a line, and the key it selects


def draw(look: Look, setting: Setting, choice: Choice, width, height, now, lights: Dict[str, float], combo) -> Page:
    """lights has how far the light got on each thing that just came up, by its key; combo is how many tasks merged
    in a row"""
    board = look.board
    beside = width >= NARROWEST_LEFT + 1 + NARROWEST_RIGHT
    left = max(min(LEFT, width - NARROWEST_RIGHT - 1), width * LEFT // (LEFT + 1 + RIGHT)) if beside else width
    right = width - left - 1 if beside else 0
    said = notices(look, setting, width, height, now)
    room = height - len(said) - 2

    done = board.done if choice.all_done else board.done[:NEWEST_DONE]
    unchecked = any(is_unchecked(row) for row in done)
    done_rows = [(done_line(row, len(board.bases) > 1, unchecked, left - 4, now), row.key) for row in done]
    notes = [line for base in board.bases for line in base_note(base, left - 4)]
    # The same number of lines whether there is one more or many
    rest = len(board.done) - len(done)
    more = [[(f"  +{rest} more", TEXT), ("   d shows them", DIM)]] if rest > 0 else []
    done_size = 2 + len(notes) + len(done_rows) + len(more) if board.done or notes else 1

    tasks = task_rows(board, left - 4, now)
    task_keys = [key for _, key in tasks if key]
    tasks_size = 2 + len(tasks) + (2 if task_keys else 0)
    locks = lock_lines(board, left - 4)
    asked_least = 4 if board.attention else 1
    locks_size = min(len(locks), max(1, min(room // 4, room - asked_least - 2 - FEWEST_TASKS - 1))) + 2

    # Whoever pressed d wants to see something open, also where the tasks fill the window
    done_least = 1 if not choice.all_done or not done_rows else min(done_size, 3 + len(notes) + min(3, len(done_rows)))
    asked = attention_box(board, left, max(asked_least, room - locks_size - done_least - min(tasks_size, 6)), lights)
    asked_size = len(asked)
    spare = room - asked_size - locks_size - tasks_size
    if spare < done_size:
        done_size = max(done_least, min(done_size, spare)) if choice.all_done else 1
    tasks_size = min(tasks_size, room - asked_size - locks_size - done_size)
    if tasks_size < 4:
        done_size, tasks_size = 0, tasks_size + done_size
    events_size = 0 if right else room - asked_size - locks_size - tasks_size - done_size
    shows_events = bool(right) or events_size >= FEWEST_EVENTS

    order = task_keys + ([key for _, key in done_rows] if done_size > 1 else [])
    if choice.key not in order:
        choice.key = nearest(choice.key, board, choice.order, order)
    choice.order = order

    rows: List[Row] = plain(asked)
    rows += plain(frame([("Merge lock", TEXT)], capped(locks, locks_size - 2), left))
    rows += tasks_box(board, tasks, bool(task_keys), choice, left, tasks_size, now)
    if done_size > 1:
        rows += done_box(board, [(line, None) for line in notes] + done_rows + plain(more), choice, left, done_size,
                         lights, combo)
    elif done_size:
        rows.append((fill(done_summary(board, combo), left), None))
    if shows_events and not right:
        rows += plain(events_box(board, choice.seen, left, events_size, now, lights))
    rows += plain([fill([], left)] * (room - len(rows)))

    lines = [line for line, _ in rows]
    if right:
        others = events_box(board, choice.seen, right, room, now, lights)
        others += [fill([], right)] * (room - len(others))
        lines = [[*line, (" ", TEXT), *other] for line, other in zip(lines, others)]
    keys = [("Up/Down", "select"), ("Enter", "details")] if order else []
    if len(board.done) > NEWEST_DONE or choice.all_done:
        keys.append(("d", "fewer done" if choice.all_done else "all done"))
    top = [header(look, setting, width, now, 0 if shows_events else unseen(board, choice.seen)), *said]
    return Page([*(fill(line, width) for line in (*top, *lines)), footer([*keys, ("q", "quit")], width)],
                {len(top) + at: key for at, (_, key) in enumerate(rows) if key}, left, order,
                shows_events)


def nearest(key, board: Board, before: List[str], order: List[str]) -> Optional[str]:
    """What to select instead of something that isn't listed any more: the row next to it, in the same box if there is
    one, or the last row when it is a done one that was only folded away"""
    if key and order and any(row.key == key for row in board.done):
        return order[-1]
    if key not in before:
        return order[0] if order else None
    at, is_done = before.index(key), key.startswith(MERGE)
    left = [(other.startswith(MERGE) != is_done, abs(there - at), there < at, other)
            for there, other in enumerate(before) if other in order]
    return min(left)[-1] if left else order[0] if order else None


def plain(lines: Sequence[Line]) -> List[Row]:
    return [(line, None) for line in lines]


def capped(lines: List[Line], room) -> List[Line]:
    if len(lines) <= room:
        return lines
    shown = max(0, room - 1)
    return [*lines[:shown], [(f"  +{len(lines) - shown} more", TEXT)]]


def visible(rows: List[Row], room, top, key):
    """(the first row to show so that the selected one is in view, moving no further than needed, the rows from there
    on that fit, what is left out)"""
    keys = [key for _, key in rows]
    if key and key in keys:
        at = keys.index(key)
        selectable = [n for n, other in enumerate(keys) if other]
        # No other row would bring what stands before the first and after the last into view
        first, last = 0 if at == selectable[0] else at, len(rows) - 1 if at == selectable[-1] else at
        top = min(max(min(top, first), last - room + 1), at)
    top = max(0, min(top, len(rows) - room))
    shown = rows[top:top + room]
    # A heading without the first row it is about says nothing
    if room > 1 and shown[-1][1] is None and any(keys[top + room:top + room + 1]):
        shown = shown[:-1]
        return top, [*shown, ([], None)], beyond(len(rows), room - 1, top)
    return top, shown, beyond(len(rows), room, top)


def beyond(count, room, top):
    """What a box that scrolls leaves out"""
    parts = [f"{number} {where}" for number, where in ((top, "above"), (count - top - room, "below")) if number > 0]
    return ", ".join(parts)


# What needs the person

def attention_box(board: Board, width, most, lights) -> List[Line]:
    """In at most this many lines. A person can act without the whole reason, but not without the next step"""
    count = len(board.attention)
    if not count:
        return [fill([(" Nothing needs you", DIM)], width)]
    tries = [(count, count, False), *((count, reasons, True) for reasons in range(count, -1, -1)),
             *((shown, 0, True) for shown in range(count - 1, 0, -1))]
    for shown, reasons, brief in tries:
        lines = attention_lines(board, width - 4, shown, reasons, brief, lights)
        if len(lines) <= most - 2:
            break
    box = frame([(f"Needs you {count}", bold(YELLOW))], lines, width, YELLOW,
                below=f"+{count - shown} more" if shown < count else "")
    asked = [lights[item.key] for item in board.attention if item.branch and item.key in lights]
    return light_frame(box, YELLOW) if asked and is_lit(min(asked)) else box


def is_lit(part):
    """Whether a light that goes on and off is on, this far through; it begins and ends with it on"""
    return int(part * (2 * FLASHES - 1)) % 2 == 0


def attention_lines(board: Board, width, shown, reasons, brief, lights) -> List[Line]:
    """The first items, of which only the first `reasons` may take more than one line. Items that need the same next
    step name it once, after the last one"""
    lines: List[Line] = []
    indent = 2 if width >= 64 else 0
    items = board.attention[:shown]
    # A task's note says the same as the item in fewer words, and since when
    notes = {row.key: row.note for row in board.tasks}
    for at, item in enumerate(items):
        if item.branch:
            title, what, color = item.title or item.branch, notes.get(item.key, item.text), YELLOW
        else:
            title, what, color = *cleared(item, board), MERGED
        line = [(title, bold(color)), (f"  {what}" if what else "", YELLOW)]
        whole = length(line) <= width or at >= reasons
        head = fill(line if whole else line[:1], width)
        lines.append(sweep(head, lights[item.key]) if not item.branch and item.key in lights else head)
        if not whole:
            lines += [[("  ", TEXT), (text, YELLOW)] for text in wrap(what, width - 2)]
        if at + 1 == len(items) or items[at + 1].next_step != item.next_step:
            step = "Ask your agent to deliver it" if brief and item.branch is None else item.next_step
            lines += [[(" " * indent, TEXT), (text, TEXT)] for text in wrap(step, width - indent)]
    return lines


def cleared(item: Attention, board: Board):
    """(what to celebrate about a base that can be delivered, what else to know about it)"""
    base = next(base for base in board.bases if base.name == item.base)
    count = f"{'at least ' if base.more else ''}{plural(base.merged, 'task')}"
    known = [base.name] if len(board.bases) > 1 else []
    if base.unchecked:
        known.append(f"{base.unchecked} of them without a check")
    return f"★ STAGE CLEAR  {count} merged ★", "; ".join(known)


# The merge locks

def lock_lines(board: Board, width) -> List[Line]:
    # Those somebody has come first, as the others may be cut
    locks = sorted(board.locks, key=lambda lock: lock.status is LockStatus.FREE)
    widest = max((length([(lock.base, "")]) for lock in locks), default=0)
    return [lock_line(lock, board, min(widest, width // 3), width) for lock in locks] or [[("No base", DIM)]]


def lock_line(lock: LockRow, board: Board, base_width, width) -> Line:
    called = {(row.base, row.branch): name(row) for row in board.tasks}
    line: Line = [(f"{cell(lock.base, base_width)}  ", TEXT)]
    if lock.status is LockStatus.FREE:
        line.append(("free", DIM))
    elif lock.status is LockStatus.UNREADABLE:
        line.append(("taken, but can't read by whom", YELLOW))
    else:
        holder = called.get((lock.base, lock.holder), lock.holder)
        line.append((cut(holder, max(12, width // 4)), bold(CHECK)))
        line.append(("  has it" if lock.held is None else f"  checking for {duration(lock.held)}", TEXT))
        if lock.maybe_gone:
            line.append((", may be gone: it stopped renewing the lock", RED))
    waiting = [called.get((lock.base, branch), branch) for branch in lock.waiting if branch != lock.holder]
    if waiting:
        line.append((f"   {len(waiting)} waiting", DIM))
        room = width - length(line) - 2
        if room >= 8:
            line += [(": ", DIM), (listed(waiting, room), TEXT)]
    return line


def listed(items: List[str], width):
    """As many of the items as fit, and how many more there are"""
    for shown in range(len(items), 0, -1):
        rest = f" +{len(items) - shown} more" if shown < len(items) else ""
        text = ", ".join(items[:shown]) + rest
        if length([(text, "")]) <= width:
            return text
    return cut(items[0], width)


# The tasks and agents in progress

def task_rows(board: Board, width, now) -> List[Row]:
    rows: List[Row] = [(task_line(row, board.problem, width), row.key) for row in board.tasks]
    rows += plain([[("  ", TEXT), ("Can't read this task yet: ", YELLOW), (branch, TEXT)] for branch in board.unread])
    if not rows:
        rows = plain([[("No tasks in progress", TEXT)],
                      [('An agent begins one with plyline start <branch> "<title>" "<scope>"', DIM)]])
    if board.unmatched:
        rows.append(([(f"Other agents {len(board.unmatched)}", DIM)], None))
        rows += [(agent_line(agent, width, now), agent_key(agent)) for agent in board.unmatched]
    if board.problem:
        rows += plain([[("! ", bold(YELLOW)), (f"Agents don't show: {board.problem}", YELLOW)]])
    elif board.skipped:
        rows += plain([[(f"  {plural(board.skipped, 'agent record')} couldn't be read, so an agent may be missing",
                         DIM)]])
    return rows


def columns(stage, stage_style, title, agent, note, note_style, elapsed, width) -> Line:
    title_width = min(40, max(16, width * 22 // 100))
    agent_width = min(18, max(11, width // 8)) if width >= 66 else 0
    note_width = width - 2 - STAGE_WIDTH - title_width - 2 - (agent_width + 2 if agent_width else 0) - 7
    line: Line = [("  ", TEXT), (cell(stage, STAGE_WIDTH), bold(stage_style)), (f"{cell(title, title_width)}  ", TEXT)]
    if agent_width:
        line.append((f"{cell(agent, agent_width)}  ", DIM))
    return [*line, (cell(note, note_width), note_style), (cell(elapsed, 7, right=True), DIM)]


def task_line(row: TaskRow, problem, width) -> Line:
    color = STAGES[row.stage]
    return columns(row.stage.value, color, name(row), worker(row, problem), row.note,
                   color if row.stage in (*ALARMS, Stage.APPROVAL) else DIM,
                   "" if row.elapsed is None else duration(row.elapsed), width)


def agent_line(agent: Agent, width, now) -> Line:
    state, color = AGENTS[agent.state]
    return columns(state, color, agent_name(agent), agent.kind or "agent", agent_note(agent, now), DIM,
                   agent_time(agent, now), width)


def select(line: Line, width) -> Line:
    """The marker and the bold title are there for whoever sees no colors"""
    rest = [(text, style if style == DIM or style.startswith("bold") else bold(style))
            for text, style in fill(line, width)[1:]]
    return on([(">", bold(TEXT)), (" ", TEXT), *rest], SELECTED)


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


def tasks_box(board: Board, rows: List[Row], selectable, choice: Choice, width, size, now) -> List[Row]:
    title = [(f"In progress {len(board.tasks) + len(board.unread)}", bold(TEXT))]
    room = size - 2
    extra: List[Row] = []
    if selectable and room > 1:
        extra = plain([about(choice.key, board, now)])
        # The line between is the first to go
        if room - 1 > len(rows):
            extra = plain([rule(width)]) + extra
    choice.tasks_top, shown, left_out = visible(rows, room - len(extra), choice.tasks_top, choice.key)
    alarms = {row.key for row in board.tasks if row.stage in ALARMS}
    lines = [select(line, width - 4) if key and key == choice.key else on(line, ALARM) if key in alarms else line
             for line, key in shown]
    boxed = frame(title, [*lines, *(line for line, _ in extra)], width, right="elapsed" if selectable else "",
                  below=left_out)
    return list(zip(boxed, [None, *(key for _, key in shown), *[None] * (len(extra) + 1)]))


# What is done

def base_note(base: BaseRow, width) -> List[Line]:
    if base.delivery is Delivery.KNOWN:
        return []
    color = DIM if base.delivery in (Delivery.IS_TARGET, Delivery.UNREAD) else YELLOW
    return [[(text, color)] for text in wrap(f"{base.name}: {base.note}", width)]


def done_title(board: Board, combo) -> Line:
    title = [(f"Done {len(board.done)}{'+' if board.done_more else ''}", bold(MERGED))]
    return [*title, ("  ", TEXT), (f"x{combo} COMBO", bold(GOLD))] if combo > 1 else title


def not_delivered(board: Board):
    targets = {base.target for base in board.bases if base.delivery is Delivery.KNOWN and base.merged}
    return f"not in {targets.pop()} yet" if len(targets) == 1 and board.done else ""


def done_summary(board: Board, combo) -> Line:
    where = not_delivered(board)
    line: Line = [(" ", TEXT), *done_title(board, combo), (f"  {where}" if where else "", DIM)]
    if board.done:
        return [*line, ("   d shows them", DIM)]
    return [*line, (f"  {'; '.join(base.note for base in board.bases)}" if board.bases else "", DIM)]


def is_unchecked(row: DoneRow):
    return any(step is Step.SKIPPED for _, step in row.steps)


def done_line(row: DoneRow, several, unchecked, width, now) -> Line:
    """several bases and an unchecked row take room on every line, so that the columns stay in place"""
    end: Line = [(cell("no check" if is_unchecked(row) else "", 8 if unchecked else 0), YELLOW),
                 (cell("" if row.elapsed is None else f"took ~{duration(row.elapsed)}", 13, right=True), DIM),
                 (cell(f"~{duration(now - row.time)} ago", 13, right=True), DIM)]
    room = width - 2 - length(end) - 2
    title_width = min(48, room * 55 // 100)
    where = f"{row.branch} -> {row.into}" if several else row.branch
    return [("  ", TEXT), (f"{cell(row.title or row.branch, title_width)}  ", TEXT),
            (f"{cell(where, room - title_width - 2)}  ", DIM), *end]


def done_box(board: Board, rows: List[Row], choice: Choice, width, size, lights, combo) -> List[Row]:
    choice.done_top, shown, left_out = visible(rows, size - 2, choice.done_top, choice.key)
    lines = [select(line, width - 4) if key and key == choice.key else line for line, key in shown]
    lines = [sweep(fill(line, width - 4), lights[key]) if key in lights else line
             for line, (_, key) in zip(lines, shown)]
    boxed = frame(done_title(board, combo), lines, width, right=not_delivered(board), below=left_out)
    return list(zip(boxed, [None, *(key for _, key in shown), None]))


# What happened

def events_box(board: Board, seen, width, size, now, lights) -> List[Line]:
    new = unseen(board, seen)
    called = names(board)
    owner_width = min(30, width // 5)
    lines = [event_line(event, now, event.key not in seen, width - 4, lights.get(event.key),
                        called.get(event.owner, event.branch), owner_width)
             for event in reversed(board.events)][:size - 2]
    return frame([("Events", TEXT)], lines or [[("Nothing happened yet", DIM)]], width,
                 right=f"{new} new" if new else "")
