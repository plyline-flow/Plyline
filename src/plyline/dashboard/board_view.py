"""The main page: the tasks in progress, what merges and what is done, and what happened"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set

from ..overview import Delivery
from ..wait_status import duration
from .board import MERGE, BaseRow, Board, DoneRow, Event, LockRow, LockStatus, Step
from .drawing import DIM, GOLD, RED, TEXT, Line, bold, cell, cut, ends, fill, frame, length, wrap
from .effects import Places
from .feed import Look
from .lists import Row, plain, select, visible
from .quest_view import FEWEST_ROWS, Quests
from .top_view import Setting, footer, header, notices, with_motion
from .words import CHECK, LOCK, MERGED, event_line, link, listed, name, names, unseen

FEWEST_DONE = 3
FEWEST_EVENTS, MOST_EVENTS = 3, 5  # when all of them are asked for, and when they aren't
SMALLEST_BOX = 3  # with one line in it
SHORTEST_NAME = 14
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
    events_top: int = 0
    seen: Set[str] = field(default_factory=set)  # keys of the events that were on the screen at a key press
    order: List[str] = field(default_factory=list)  # what could be selected the last time


@dataclass
class Page:
    lines: List[Line]
    rows: Dict[int, str]  # the key each line is about
    rows_width: int  # beyond that column the lines are about something else
    order: List[str]  # the keys that can be selected, from top to bottom
    events: Sequence[Event]  # those the box with the events lists, on the screen or a scroll away; none without a box
    events_rows: range  # the lines of that box, where it scrolls
    offers: Set[str]  # the keys that open or fold something here
    places: Places

    def over_events(self, x, y):
        beside = self.rows_width < length(self.lines[0])
        return y in self.events_rows and (x >= self.rows_width or not beside)


def draw(look: Look, setting: Setting, choice: Choice, width, height, now, combo) -> Page:
    """combo is how many tasks merged in a row"""
    board = look.board
    beside = width >= NARROWEST_LEFT + 1 + NARROWEST_RIGHT
    left = max(min(LEFT, width - NARROWEST_RIGHT - 1), width * LEFT // (LEFT + 1 + RIGHT)) if beside else width
    right = width - left - 1 if beside else 0
    said = notices(look, setting, width, height, now)
    room = height - len(said) - 2

    quests = Quests(board, left - 4, now, setting.marks)
    whole_locks = lock_lines(board, left - 4)
    notes = [line for base in board.bases for line in base_note(base, left - 4)]
    # Whoever opens all events gets them before anything but what needs the person and one task, or isn't offered them
    events_least = 2 + min(FEWEST_EVENTS, len(board.events))
    can_open_events = bool(board.events) and (bool(right) or room - quests.least >= events_least)
    all_events = choice.all_events and can_open_events
    if right or not all_events:
        events_least = 0
    events = listed(board, all_events)
    events_whole = 2 + max(1, len(events) if all_events else min(MOST_EVENTS, len(events)))

    spare = room - quests.least - events_least
    locks = capped(whole_locks, max(1, min(room // 4, spare - SMALLEST_BOX)), left - 4)
    can_open_done = bool(board.done) and spare >= SMALLEST_BOX + len(locks)
    all_done = choice.all_done and can_open_done
    if all_done:
        merge_least = min(3 + len(locks) + len(notes) + min(FEWEST_DONE, len(board.done)), spare)
    elif locks and (not events_least or spare >= 2 + len(locks)):
        merge_least = 2 + len(locks)
    else:
        merge_least = max(0, min(2 if locks else 1, spare))
    if events_least:
        spare -= merge_least + max(0, min(FEWEST_ROWS, quests.others_count) - 1)
        # With both open they share what is left
        events_least = min(events_whole, events_least + max(0, spare // 2 if all_done else spare))
    form, quests_size = quests.fit(room - events_least - merge_least)

    spare = room - quests_size
    if all_done:
        shown = len(board.done)
        merge_size = min(2 + len(locks) + len(notes) + shown, spare - events_least)
        events_size = 0 if right else events_fit(events_whole, spare - merge_size)
    else:
        events_size = 0 if right else events_fit(events_whole, spare - merge_least)
        shown, merge_size = merge_fit(len(board.done), len(locks), len(notes), spare - events_size)
    opened = board.done[:shown]

    order = quests.keys + [row.key for row in opened]
    if choice.key not in order:
        choice.key = nearest(choice.key, board, choice.order, order)
    choice.order = order

    rows: List[Row] = quests.box(form, choice, quests_size)
    if merge_size >= SMALLEST_BOX:
        rows += merge_box(board, locks, opened, notes, choice, left, merge_size, now, combo)
    else:
        summary = [first_of(whole_locks, left, [(" Merge", bold(TEXT))])] if locks else []
        rows += plain([*summary, fill(done_summary(board, combo, can_open_done), left)][:merge_size])
    events_at = 0 if right else len(rows)
    if events_size:
        rows += plain(events_box(board, events, choice, all_events, all_events, left, events_size, now))
    rows += plain([fill([], left)] * (room - len(rows)))

    lines = [line for line, _ in rows]
    if right:
        events_size = room
        others = events_box(board, events, choice, all_events, True, right, room, now)
        others += [fill([], right)] * (room - len(others))
        lines = [[*line, (" ", TEXT), *other] for line, other in zip(lines, others)]
    keys = [("Up/Down", "select"), ("Enter", "details")] if order else []
    if can_open_done and (all_done or len(board.done) > len(opened)):
        keys.append(("d", "fewer done" if all_done else "all done"))
    if can_open_events:
        keys.append(("e", "fewer events" if all_events else "all events"))
    top = [header(look, setting, width, now, 0 if events_size else unseen(events, choice.seen)), *said]
    scrolls = events_size and (right or all_events)
    end = footer(with_motion([*keys, ("q", "quit")], width, setting), width)
    return Page([*(fill(line, width) for line in (*top, *lines)), end],
                {len(top) + at: key for at, (_, key) in enumerate(rows) if key}, left, order,
                events if events_size else (),
                range(len(top) + events_at, len(top) + events_at + events_size) if scrolls else range(0),
                {key for key, _ in keys}, places(quests.places, len(top), rows))


def places(quests: Places, below, rows: List[Row]) -> Places:
    """Where something may move on the page. The box with the tasks is the first, below that many lines, and fireworks
    may use all but the first line and the last"""
    done = {below + at: key for at, (_, key) in enumerate(rows) if key and key.startswith(MERGE)}
    return Places({**{below + y: key for y, key in quests.heads.items()}, **done},
                  {below + y: breath for y, breath in quests.breaths.items()},
                  range(1, below + len(rows)))


def events_fit(whole, room):
    return min(whole, room) if room >= SMALLEST_BOX else 0


def merge_fit(count, locks, notes, room):
    """(how many done tasks to list in at most this many lines, how many lines that takes with what stands above
    them)"""
    whole = 2 + locks + notes + count
    if whole > 2 and whole <= room:
        return count, whole
    # One line tells how many more there are
    shown = room - 2 - locks - notes - 1
    if count and shown >= min(FEWEST_DONE, count):
        return shown, room
    if locks and room >= 2 + locks:
        return 0, min(2 + locks + notes + min(1, count), room)
    return 0, max(0, min(2 if locks else 1, room))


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


def first_of(lines: List[Line], width, before: Line = ()) -> Line:
    """The first line, which tells how many more there are"""
    more = [(f"  +{len(lines) - 1} more", TEXT)] if len(lines) > 1 else []
    return ends([*before, *lines[0]], more, width)


def capped(lines: List[Line], room, width) -> List[Line]:
    if len(lines) <= room:
        return lines
    if room == 1:
        return [first_of(lines, width)]
    shown = room - 1
    return [*lines[:shown], [(f"  +{len(lines) - shown} more", TEXT)]]


# Who merges now, and who comes next

def lock_lines(board: Board, width) -> List[Line]:
    """One for each lock that somebody has or waits for, with its branch where there could be another"""
    locks = [lock for lock in board.locks if lock.status is not LockStatus.FREE or lock.waiting]
    # Those somebody has come first, as the others may be cut
    locks.sort(key=lambda lock: lock.status is LockStatus.FREE)
    several = {lock.base for lock in board.locks} | {base.name for base in board.bases}
    widest = max((length([(lock.base, "")]) for lock in locks), default=0) if len(several) > 1 else 0
    return [lock_line(lock, board, min(widest, width // 3), width) for lock in locks]


def lock_line(lock: LockRow, board: Board, base_width, width) -> Line:
    called = {(row.base, row.branch): name(row) for row in board.tasks}
    waiting = [called.get((lock.base, branch), branch) for branch in lock.waiting if branch != lock.holder]
    line: Line = [("  ", TEXT)]
    if base_width:
        line.append((f"{cell(lock.base, base_width)}  ", DIM))
    if lock.status is LockStatus.FREE:
        first, color, state = waiting.pop(0), LOCK, [("  next", TEXT)]
    elif lock.status is LockStatus.UNREADABLE:
        first, color, state = None, TEXT, [("taken, but can't read by whom", TEXT)]
    else:
        first, color = called.get((lock.base, lock.holder), lock.holder), CHECK
        state = [("  has it" if lock.held is None else f"  checking for {duration(lock.held)}", TEXT)]
        if lock.maybe_gone:
            state.append((", may be gone: it stopped renewing the lock", RED))
    then: Line = [("   then ", DIM)] if waiting else []
    if first is not None:
        following = min(length([(link(waiting[0]), "")]), max(SHORTEST_NAME, width // 4)) if waiting else 0
        room = width - length([*line, *state, *then]) - following
        line.append((link(first, max(SHORTEST_NAME, room)), bold(color)))
    line += [*state, *then]
    if waiting:
        room = width - length(line)
        line += as_fit([link(each) for each in waiting], room) if room >= 8 else [(f"{len(waiting)}", DIM)]
    return line


def as_fit(items: List[str], width) -> Line:
    """As many of those that wait as fit, and how many more there are"""
    for shown in range(len(items), 0, -1):
        line = [piece for item in items[:shown] for piece in ((", ", DIM), (item, bold(LOCK)))][1:]
        if shown < len(items):
            line.append((f" +{len(items) - shown} more", DIM))
        if length(line) <= width:
            return line
    return [(f"{cut(items[0][:-1], width - 1)}]", bold(LOCK))]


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


def done_summary(board: Board, combo, can_open) -> Line:
    where = not_delivered(board)
    line: Line = [(" ", TEXT), *done_title(board, combo), (f"  {where}" if where else "", DIM)]
    if board.done:
        return [*line, ("   d shows them" if can_open else "", DIM)]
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


def merge_box(board: Board, locks: List[Line], rows: Sequence[DoneRow], notes: List[Line], choice: Choice, width, size,
              now, combo) -> List[Row]:
    """Only what is below the locks scrolls"""
    unchecked = any(is_unchecked(row) for row in rows)
    made = [(done_line(row, len(board.bases) > 1, unchecked, width - 4, now), row.key) for row in rows]
    # The same number of lines whether there is one more or many
    rest = len(board.done) - len(rows)
    more = [[(f"  +{rest} more", TEXT), ("   d shows them", DIM)]] if rest > 0 else []
    room = size - 2 - len(locks)
    shown, left_out = [], ""
    if room:
        choice.done_top, shown, left_out = visible([*plain(notes), *made, *plain(more)], room, choice.done_top,
                                                   choice.key)
    lines = [select(line, width - 4) if key and key == choice.key else line for line, key in shown]
    boxed = frame(done_title(board, combo), [*locks, *lines], width, right=not_delivered(board), below=left_out,
                  lead="Merge")
    return list(zip(boxed, [None] * (1 + len(locks)) + [key for _, key in shown] + [None]))


# What happened

def events_box(board: Board, events: List[Event], choice: Choice, opened, scrolls, width, size,
               now) -> List[Line]:
    """events are those to list, oldest first; opened is whether these are all there are"""
    new = unseen(events, choice.seen)
    called = names(board)
    room = size - 2
    if scrolls:
        choice.events_top = max(0, min(choice.events_top, len(events) - room))
    top = choice.events_top if scrolls else 0
    lines = [event_line(event, now, event.key not in choice.seen, width - 4, called.get(event.owner, event.branch),
                        len(board.bases) > 1)
             for event in events[::-1][top:top + room]]
    if not board.events:
        nothing = "Nothing happened yet"
    else:
        # What only the status of a task tells has no time, so it isn't among the events
        nothing = f"No {'merge or failure' if board.attention else 'merge, failure or approval'} yet"
    right = [f"{new} new" if new else "", f"e shows {'fewer' if opened else 'all'}" if board.events else ""]
    left_out = ((top, "newer"), (len(events) - top - room, "older")) if scrolls else ()
    below = ", ".join(f"{count} {which}" for count, which in left_out if count > 0)
    return frame([("Events", bold(TEXT))], lines or [[(nothing, DIM)]], width, right="   ".join(filter(None, right)),
                 below=f"{below}   PgUp/PgDn" if below and opened else below, lead="Combat log")
