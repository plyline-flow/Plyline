"""The main page: the tasks in progress, what merges and what is done, and what happened"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set

from ..overview import Delivery
from ..wait_status import duration
from .board import MERGE, BaseRow, Board, DoneRow, Event, LockStatus, Step
from .drawing import DIM, GOLD, RED, TEXT, Line, bold, cell, ends, fill, frame, length, wrap
from .effects import CHECK_BREATH, Places
from .feed import Look
from .lists import Row, plain, select, visible
from .quest_view import FEWEST_ROWS, Quests
from .top_view import Setting, footer, header, notices, with_motion
from .words import CHECK, MERGED, event_line, link, listed, name, names, plural, unseen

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
    above: int = 0  # how many of those stood in the first box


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
    merging = merging_rows(board, left - 4)
    notes = [line for base in board.bases for line in base_note(base, left - 4)]
    # Whoever opens all events gets them before anything but what needs the person and one task, or isn't offered them
    events_least = 2 + min(FEWEST_EVENTS, len(board.events))
    # However little room there is, what is being checked never goes without a word
    merge_line = min(1, len(merging))
    can_open_events = bool(board.events) and (bool(right) or room - quests.least - merge_line >= events_least)
    all_events = choice.all_events and can_open_events
    if right or not all_events:
        events_least = 0
    events = listed(board, all_events)
    events_whole = 2 + max(1, len(events) if all_events else min(MOST_EVENTS, len(events)))

    spare = room - quests.least - events_least
    merging_size = min(len(merging), max(1, min(room // 4, spare - SMALLEST_BOX)))
    can_open_done = bool(board.done) and spare >= SMALLEST_BOX + merging_size
    all_done = choice.all_done and can_open_done
    if all_done:
        merge_least = min(3 + merging_size + len(notes) + min(FEWEST_DONE, len(board.done)), spare)
    elif merging and spare >= 2 + merging_size:
        merge_least = 2 + merging_size
    else:
        merge_least = max(merge_line, min(1 + merge_line, spare))
    if events_least:
        spare -= merge_least + max(0, min(FEWEST_ROWS, quests.others_count) - 1)
        # With both open they share what is left
        events_least = min(events_whole, events_least + max(0, spare // 2 if all_done else spare))
    form, quests_size = quests.fit(room - events_least - merge_least)

    spare = room - quests_size
    if all_done:
        shown = len(board.done)
        merge_size = min(2 + merging_size + len(notes) + shown, spare - events_least)
        events_size = 0 if right else events_fit(events_whole, spare - merge_size)
    else:
        events_size = 0 if right else events_fit(events_whole, spare - merge_least)
        shown, merge_size = merge_fit(len(board.done), merging_size, len(notes), spare - events_size)
    opened = board.done[:shown]

    order = quests.keys + [key for _, key in merging if key] + [row.key for row in opened]
    if choice.key not in order:
        choice.key = nearest(choice.key, board, choice, order)
    choice.order, choice.above = order, len(quests.keys)

    rows: List[Row] = quests.box(form, choice, quests_size)
    boxed = merge_size >= SMALLEST_BOX
    if boxed:
        rows += merge_box(board, capped(merging, merging_size, left - 4, choice.key), opened, notes, choice, left,
                          merge_size, now, combo)
    else:
        summary = [one_of(merging, left, choice.key, [(" Merge", bold(TEXT))])] if merging else []
        rows += [*summary, *plain([fill(done_summary(board, combo, can_open_done), left)])][:merge_size]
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
                {key for key, _ in keys},
                places(quests.places, len(top), rows, left, {row.key for row in board.checking} if boxed else set()))


def places(quests: Places, below, rows: List[Row], width, checking: Set[str]) -> Places:
    """Where something may move on the page. The box with the tasks is the first, below that many lines, and fireworks
    may use all but the first line and the last. checking has the keys of the tasks that Merge has in its box"""
    checked = {below + at: key for at, (_, key) in enumerate(rows) if key in checking}
    done = {below + at: key for at, (_, key) in enumerate(rows) if key and key.startswith(MERGE)}
    return Places({**{below + y: key for y, key in quests.heads.items()}, **checked, **done},
                  {below + at: key for at, (_, key) in enumerate(rows) if key}, width,
                  {**{below + y: breath for y, breath in quests.breaths.items()},
                   **dict.fromkeys(checked, CHECK_BREATH)},
                  range(1, below + len(rows)))


def events_fit(whole, room):
    return min(whole, room) if room >= SMALLEST_BOX else 0


def merge_fit(count, merging, notes, room):
    """(how many done tasks to list in at most this many lines, how many lines that takes with what stands above
    them)"""
    whole = 2 + merging + notes + count
    if whole > 2 and whole <= room:
        return count, whole
    # One line tells how many more there are
    shown = room - 2 - merging - notes - 1
    if count and shown >= min(FEWEST_DONE, count):
        return shown, room
    if merging and room >= 2 + merging:
        return 0, min(2 + merging + notes + min(1, count), room)
    return 0, max(0, min(2 if merging else 1, room))


def nearest(key, board: Board, before: Choice, order: List[str]) -> Optional[str]:
    """What to select instead of something that isn't listed any more: the row next to it, in the same box if there is
    one, or the last row when it is a done one that was only folded away"""
    if key and order and any(row.key == key for row in board.done):
        return order[-1]
    if key not in before.order:
        return order[0] if order else None
    at = before.order.index(key)
    left = [((there < before.above) != (at < before.above), abs(there - at), there < at, other)
            for there, other in enumerate(before.order) if other in order]
    return min(left)[-1] if left else order[0] if order else None


def one_of(rows: List[Row], width, key, before: Line = ()) -> Row:
    """The selected line, or else the first, which tells how many more there are"""
    line, about = next((row for row in rows if key and row[1] == key), rows[0])
    more = [(f"  +{len(rows) - 1} more", TEXT)] if len(rows) > 1 else []
    whole = ends([*before, *line], more, width)
    return select(whole, width) if key and about == key else whole, about


def capped(rows: List[Row], room, width, key) -> List[Row]:
    """At most this many lines, with the selected one among them"""
    if room == 1 < len(rows):
        return [one_of(rows, width, key)]
    shown = rows if len(rows) <= room else rows[:room - 1]
    if shown is not rows:
        chosen = [row for row in rows[room - 1:] if key and row[1] == key]
        shown = [*shown[:len(shown) - len(chosen)], *chosen]
    lines = [(select(line, width), about) if key and about == key else (line, about) for line, about in shown]
    return lines + plain([[(f"  +{len(rows) - len(shown)} more", TEXT)]] * (shown is not rows))


# What is being checked, and what is wrong with a lock

def merging_rows(board: Board, width) -> List[Row]:
    """A line for each task that is being checked, with its branch where there could be another, and one for each lock
    the person should know about"""
    several = {lock.base for lock in board.locks} | {base.name for base in board.bases}
    locks = {(lock.base, lock.holder): lock for lock in board.locks}
    lines = []  # (base, name, whether it may be gone, what it does, key)
    for row in board.checking:
        lock = locks.get((row.base, row.branch))
        lines.append((row.base, name(row), bool(lock and lock.maybe_gone), row.note, row.key))
    for lock in board.strangers:
        note = "has the lock" if lock.held is None else f"checking for {duration(lock.held)}"
        waiting = sum(branch != lock.holder for branch in lock.waiting)
        note += f"; {plural(waiting, 'task')} waiting behind it" if waiting else ""
        note += "; can't read this task yet" if lock.holder in board.unread else ""
        lines.append((lock.base, lock.holder, lock.maybe_gone, note, None))
    listed_here = {(row.base, row.branch) for row in board.checking} | {
        (lock.base, lock.holder) for lock in board.strangers}
    for lock in board.locks:
        if lock.status is LockStatus.UNREADABLE:
            lines.append((lock.base, None, False, "taken, but can't read by whom", None))
        elif lock.maybe_gone and (lock.base, lock.holder) not in listed_here:
            # Its task stands among those in progress, and in one box only
            lines.append((lock.base, None, True, "", None))
    # Where not all of them fit, a task can still be selected, but nothing else brings up what is wrong with a lock
    lines.sort(key=lambda line: line[1] is not None and not line[2])
    widest = max((length([(base, "")]) for base, *_ in lines), default=0) if len(several) > 1 else 0
    return [(merging_line(base, called, gone, note, min(widest, width // 3), width), key)
            for base, called, gone, note, key in lines]


def merging_line(base, called, gone, note, base_width, width) -> Line:
    line: Line = [("  ", TEXT)]
    if base_width:
        line.append((f"{cell(base, base_width)}  ", DIM))
    # First, as the end may be cut
    rest: Line = []
    if gone:
        who = "" if called else "The task that has the lock "
        rest.append((f"{who}may be gone: it stopped renewing the lock", RED))
    if note:
        rest.append((f"; {note}" if gone else note, TEXT))
    if called:
        room = width - length([*line, *rest]) - 2
        line += [(link(called, max(SHORTEST_NAME, room)), bold(CHECK)), ("  ", TEXT)]
    return [*line, *rest]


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


def merge_box(board: Board, merging: List[Row], rows: Sequence[DoneRow], notes: List[Line], choice: Choice, width, size,
              now, combo) -> List[Row]:
    """Only what is below the first lines, with what is being checked, scrolls"""
    unchecked = any(is_unchecked(row) for row in rows)
    made = [(done_line(row, len(board.bases) > 1, unchecked, width - 4, now), row.key) for row in rows]
    # The same number of lines whether there is one more or many
    rest = len(board.done) - len(rows)
    more = [[(f"  +{rest} more", TEXT), ("   d shows them", DIM)]] if rest > 0 else []
    room = size - 2 - len(merging)
    shown, left_out = [], ""
    if room:
        choice.done_top, shown, left_out = visible([*plain(notes), *made, *plain(more)], room, choice.done_top,
                                                   choice.key)
    lines = [select(line, width - 4) if key and key == choice.key else line for line, key in shown]
    boxed = frame(done_title(board, combo), [*(line for line, _ in merging), *lines], width,
                  right=not_delivered(board), below=left_out, lead="Merge")
    return list(zip(boxed, [None, *(key for _, key in (*merging, *shown)), None]))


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
