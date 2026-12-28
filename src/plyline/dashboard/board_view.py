"""The main page: the tasks in progress, the merge locks, what is done, and what happened"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set

from ..overview import Delivery
from ..wait_status import duration
from .board import MERGE, BaseRow, Board, DoneRow, Event, LockRow, LockStatus, Step
from .drawing import DIM, GOLD, RED, TEXT, Line, bold, cell, cut, fill, frame, length, sweep, wrap
from .feed import Look
from .lists import Row, plain, select, visible
from .quest_view import Quests
from .top_view import Setting, footer, header, notices
from .words import MERGED, event_line, link, listed, name, names, unseen

FEWEST_DONE = 3
MOST_EVENTS = 5
SMALLEST_BOX = 3  # with one line in it
# Where both of these fit the events get a column of their own, as longer lines would only spread the tasks out. In a
# narrower one the events are cut before they say what happened
NARROWEST_LEFT, NARROWEST_RIGHT = 100, 72
# The tasks get this much before the events get more than they need, and beyond both the two grow alike
LEFT, RIGHT = 120, 90


@dataclass
class Choice:
    """What the person chose to see"""
    key: Optional[str] = None
    all_done: bool = False
    all_events: bool = False
    pins_top: int = 0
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


def draw(look: Look, setting: Setting, choice: Choice, width, height, now, lights: Dict[str, float], combo) -> Page:
    """lights has how far the light got on each thing that just came up, by its key; combo is how many tasks merged
    in a row"""
    board = look.board
    beside = width >= NARROWEST_LEFT + 1 + NARROWEST_RIGHT
    left = max(min(LEFT, width - NARROWEST_RIGHT - 1), width * LEFT // (LEFT + 1 + RIGHT)) if beside else width
    right = width - left - 1 if beside else 0
    said = notices(look, setting, width, height, now)
    room = height - len(said) - 2

    quests = Quests(board, left - 4, now, lights)
    locks = lock_lines(board, left - 4)
    notes = [line for base in board.bases for line in base_note(base, left - 4)]
    all_done = choice.all_done and bool(board.done)
    events = listed(board, choice.all_events)
    events_whole = 2 + max(1, len(events) if choice.all_events else min(MOST_EVENTS, len(events)))

    # The tasks come first. But whoever pressed d or e wants to see something open, also where the tasks fill the window
    locks_size = 2 + min(len(locks), max(1, min(room // 4, room - quests.least - 3)))
    spare = room - locks_size - quests.least
    asked_events = choice.all_events and not right and spare >= SMALLEST_BOX
    events_least = min(events_whole, max(SMALLEST_BOX, min(room // 3, spare))) if asked_events else 0
    done_least = 3 + len(notes) + min(FEWEST_DONE, len(board.done)) if all_done else 1
    done_least = max(0, min(done_least, spare - events_least))
    form, quests_size = quests.fit(room - locks_size - events_least - done_least)

    spare = room - locks_size - quests_size
    if all_done:
        shown = len(board.done)
        done_size = min(2 + len(notes) + shown, spare - events_least)
        done_size = done_size if done_size >= SMALLEST_BOX else min(1, done_size)
        events_size = 0 if right else events_fit(events_whole, spare - done_size)
    else:
        events_size = 0 if right else events_fit(events_whole, spare - done_least)
        shown, done_size = done_fit(len(board.done), len(notes), spare - events_size)
    opened = board.done[:shown] if done_size > 1 else ()

    order = quests.keys + [row.key for row in opened]
    if choice.key not in order:
        choice.key = nearest(choice.key, board, choice.order, order)
    choice.order = order

    rows: List[Row] = quests.box(form, choice, quests_size)
    rows += plain(frame([("Merge lock", bold(TEXT))], capped(locks, locks_size - 2), left))
    if done_size > 1:
        rows += done_box(board, opened, notes, choice, left, done_size, now, lights, combo)
    elif done_size:
        rows.append((fill(done_summary(board, combo), left), None))
    if events_size:
        rows += plain(events_box(board, events, choice, left, events_size, now, lights))
    rows += plain([fill([], left)] * (room - len(rows)))

    lines = [line for line, _ in rows]
    if right:
        others = events_box(board, events, choice, right, room, now, lights)
        others += [fill([], right)] * (room - len(others))
        lines = [[*line, (" ", TEXT), *other] for line, other in zip(lines, others)]
    keys = [("Up/Down", "select"), ("Enter", "details")] if order else []
    if len(board.done) > len(opened) or choice.all_done:
        keys.append(("d", "fewer done" if choice.all_done else "all done"))
    if board.events:
        keys.append(("e", "fewer events" if choice.all_events else "all events"))
    shows_events = bool(right or events_size)
    top = [header(look, setting, width, now, 0 if shows_events else unseen(events, choice.seen)), *said]
    return Page([*(fill(line, width) for line in (*top, *lines)), footer([*keys, ("q", "quit")], width)],
                {len(top) + at: key for at, (_, key) in enumerate(rows) if key}, left, order,
                shows_events)


def events_fit(whole, room):
    return min(whole, room) if room >= SMALLEST_BOX else 0


def done_fit(count, notes, room):
    """(how many done tasks to list in at most this many lines, how many lines that takes)"""
    whole = 2 + notes + count
    if whole > 2 and whole <= room:
        return count, whole
    # One line tells how many more there are
    shown = room - 2 - notes - 1
    return (shown, room) if count and shown >= min(FEWEST_DONE, count) else (0, min(1, max(0, room)))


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


def capped(lines: List[Line], room) -> List[Line]:
    if len(lines) <= room:
        return lines
    shown = max(0, room - 1)
    return [*lines[:shown], [(f"  +{len(lines) - shown} more", TEXT)]]


# The merge locks

def lock_lines(board: Board, width) -> List[Line]:
    # Those somebody has come first, as the others may be cut
    locks = sorted(board.locks, key=lambda lock: lock.status is LockStatus.FREE)
    widest = max((length([(lock.base, "")]) for lock in locks), default=0)
    return [lock_line(lock, board, min(widest, width // 3), width) for lock in locks] or [[("No base", DIM)]]


def lock_line(lock: LockRow, board: Board, base_width, width) -> Line:
    called = {(row.base, row.branch): name(row) for row in board.tasks}
    line: Line = [(f"{cell(lock.base, base_width)}  ", DIM)]
    if lock.status is LockStatus.FREE:
        line.append(("free", DIM))
    elif lock.status is LockStatus.UNREADABLE:
        line.append(("taken, but can't read by whom", TEXT))
    else:
        line.append((link(called.get((lock.base, lock.holder), lock.holder), max(14, width // 4)), bold(TEXT)))
        line.append(("  has it" if lock.held is None else f"  checking for {duration(lock.held)}", DIM))
        if lock.maybe_gone:
            line.append((", may be gone: it stopped renewing the lock", RED))
    waiting = [link(called.get((lock.base, branch), branch)) for branch in lock.waiting if branch != lock.holder]
    if waiting:
        line.append((", then " if lock.status is LockStatus.HELD else "  next: ", DIM))
        room = width - length(line)
        line.append((as_fit(waiting, room) if room >= 8 else f"{len(waiting)}", DIM))
    return line


def as_fit(items: List[str], width):
    """As many of the items as fit, and how many more there are"""
    for shown in range(len(items), 0, -1):
        rest = f" +{len(items) - shown} more" if shown < len(items) else ""
        text = ", ".join(items[:shown]) + rest
        if length([(text, "")]) <= width:
            return text
    return cut(items[0], width)


# What is done

def base_note(base: BaseRow, width) -> List[Line]:
    if base.delivery is Delivery.KNOWN:
        return []
    color = DIM if base.delivery in (Delivery.IS_TARGET, Delivery.UNREAD) else GOLD
    return [[(text, color)] for text in wrap(f"{base.name}: {base.note}", width)]


def done_title(board: Board, combo) -> Line:
    title = [(f"Done {len(board.done)}{'+' if board.done_more else ''}", bold(TEXT))]
    return [*title, ("   ", TEXT), (f"x{combo} COMBO", bold(TEXT))] if combo > 1 else title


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
    end: Line = [(cell("no check" if is_unchecked(row) else "", 8 if unchecked else 0), TEXT),
                 (cell("" if row.elapsed is None else f"took ~{duration(row.elapsed)}", 13, right=True), DIM),
                 (cell(f"~{duration(now - row.time)} ago", 13, right=True), DIM)]
    room = width - 2 - length(end) - 2
    called = link(name(row), min(50, room * 60 // 100))
    where = f"{row.branch} -> {row.into}" if several else row.branch
    return [("  ", TEXT), (called, bold(MERGED)),
            (f"  {cell(where, room - 2 - length([(called, '')]))}  ", DIM), *end]


def done_box(board: Board, rows: Sequence[DoneRow], notes: List[Line], choice: Choice, width, size, now, lights,
             combo) -> List[Row]:
    unchecked = any(is_unchecked(row) for row in rows)
    made = [(done_line(row, len(board.bases) > 1, unchecked, width - 4, now), row.key) for row in rows]
    # The same number of lines whether there is one more or many
    rest = len(board.done) - len(rows)
    more = [[(f"  +{rest} more", TEXT), ("   d shows them", DIM)]] if rest > 0 else []
    choice.done_top, shown, left_out = visible([*plain(notes), *made, *plain(more)], size - 2, choice.done_top,
                                               choice.key)
    lines = [select(line, width - 4) if key and key == choice.key else line for line, key in shown]
    lines = [sweep(fill(line, width - 4), lights[key]) if key in lights else line
             for line, (_, key) in zip(lines, shown)]
    boxed = frame(done_title(board, combo), lines, width, right=not_delivered(board), below=left_out, lead="Loot")
    return list(zip(boxed, [None, *(key for _, key in shown), None]))


# What happened

def events_box(board: Board, events: List[Event], choice: Choice, width, size, now, lights) -> List[Line]:
    """events are those to list, oldest first"""
    new = unseen(events, choice.seen)
    called = names(board)
    lines = [event_line(event, now, event.key not in choice.seen, width - 4, called.get(event.owner, event.branch),
                        len(board.bases) > 1, lights.get(event.key))
             for event in reversed(events)][:size - 2]
    nothing = "No merge, failure or approval yet" if board.events else "Nothing happened yet"
    right = [f"{new} new" if new else "", f"e shows {'fewer' if choice.all_events else 'all'}" if board.events else ""]
    return frame([("Events", bold(TEXT))], lines or [[(nothing, DIM)]], width, right="   ".join(filter(None, right)),
                 lead="Combat log")
