"""Text an agent wrote, shown so that a person can go by what they see: nothing in it moves the cursor or turns the
reading direction, and whatever a terminal would act on or leave out shows as a mark in its place"""
import re
from typing import List

from rich.cells import cell_len

from .drawing import BACKGROUND, RED, Line, append, length, pieces

MARK = f"bold {BACKGROUND} on {RED}"
TAB = 4
NAMES = {"\0": "NUL", "\n": "LF", "\r": "CR", "\x1b": "ESC", "\x7f": "DEL"}
# Python calls these printable, and a terminal shows a blank or nothing for them
UNSEEN = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]")
# Not printable to Python, though it is the usual space of Chinese and Japanese texts and as wide as it looks
WIDE_SPACE = "\u3000"


def mark(char):
    """What stands for the character, or None for one that shows as it is"""
    if char == WIDE_SPACE or (char.isprintable() and not UNSEEN.match(char)):
        return None
    if "\udc80" <= char <= "\udcff":
        return f"<0x{ord(char) - 0xdc00:02X}>"  # a byte that isn't UTF-8, as git.as_text keeps it
    return f"<{NAMES.get(char) or f'U+{ord(char):04X}'}>"


def reveal(text, style) -> Line:
    text = text.expandtabs(TAB)
    marks = {} if text.isascii() and text.isprintable() else {char: mark(char) for char in set(text) if mark(char)}
    if not marks:
        return [(text, style)]
    # The marked ones are every second piece
    parts = re.split(f"([{re.escape(''.join(marks))}]+)", text)
    return [("".join(marks[char] for char in part), MARK) if at % 2 else (part, style)
            for at, part in enumerate(parts) if part]


def plain(text):
    """The same for where one style goes for all of it"""
    return "".join(piece for piece, _ in reveal(text, ""))


def fold(line: Line, width) -> List[Line]:
    """The line in as many as it takes, cut wherever one is full, so that not even a space goes missing"""
    if length(line) <= width:
        return [line]
    rows: List[Line] = [[]]
    left = width
    for text, style in line:
        # Cutting letter by letter would take seconds for a file that is all one line
        for part in _slices(text, left, width) if text.isascii() else pieces(text):
            size = cell_len(part)
            if size > left:
                rows.append([])
                left = width
            append(rows[-1], part, style)
            left -= size
    return rows


def _slices(text, first, width):
    return [text[:first], *(text[at:at + width] for at in range(first, len(text), width))]
