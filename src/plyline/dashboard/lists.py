"""Rows that can be selected, and the part of a list that a box has room for"""
from typing import List, Optional, Sequence, Tuple

from .drawing import DIM, SELECTED, TEXT, Line, bold, fill, on

Row = Tuple[Line, Optional[str]]  # a line, and the key it selects


def plain(lines: Sequence[Line]) -> List[Row]:
    return [(line, None) for line in lines]


def visible(rows: Sequence[tuple], room, top, key):
    """(the first row to show so that the selected one is in view, moving no further than needed, the rows from there
    on that fit, what is left out). The key comes last in each row"""
    keys = [row[-1] for row in rows]
    if key and key in keys:
        at = keys.index(key)
        selectable = [n for n, other in enumerate(keys) if other]
        # No other row would bring what stands before the first and after the last into view
        first, last = 0 if at == selectable[0] else at, len(rows) - 1 if at == selectable[-1] else at
        top = min(max(min(top, first), last - room + 1), at)
    top = max(0, min(top, len(rows) - room))
    shown = list(rows[top:top + room])
    # A heading without the first row it is about says nothing
    if room > 1 and shown[-1][-1] is None and any(keys[top + room:top + room + 1]):
        return top, [*shown[:-1], ([], None)], beyond(len(rows), room - 1, top)
    return top, shown, beyond(len(rows), room, top)


def beyond(count, room, top):
    """What a box that scrolls leaves out"""
    parts = [f"{number} {where}" for number, where in ((top, "above"), (count - top - room, "below")) if number > 0]
    return ", ".join(parts)


def select(line: Line, width) -> Line:
    """The marker and the bold title are for whoever sees no colors. The first piece of a row begins with a space"""
    (first, first_style), *others = fill(line, width)
    rest = [(text, style if style == DIM or style.startswith("bold") else bold(style)) for text, style in others]
    marker = first_style if " on " in first_style else bold(TEXT)
    return on([(">", marker), (first[1:], first_style), *rest], SELECTED)
