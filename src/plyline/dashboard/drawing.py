"""Lines of text measured in terminal columns, where a Chinese character takes two, and frames around them

Pieces of a line are plain text next to a style. Nothing reads markup in them, so a title may hold [red] or [link]."""
from typing import List, Sequence, Tuple

from rich.cells import cell_len, set_cell_size

TEXT, DIM, FRAME = "#eef2f4", "#9aa5ae", "#4d5761"
YELLOW, GREEN, RED = "#ffd84a", "#8fdcb4", "#ff7a62"
# With TEXT for white, what games color items with, from common to legendary: the closer to done, the rarer. Apart from
# YELLOW and RED, which say that something needs the person
GRAY, BLUE, PURPLE, ORANGE = "#bcc5cc", "#74b6ff", "#c99bff", "#ffa033"
GOLD = "#ffd27a"
BACKGROUND, SELECTED, ALARM = "#14181d", "#2b343d", "#2c1f22"

Line = List[Tuple[str, str]]  # (text, Rich style)
ASCII_FRAME = str.maketrans("╭╮╰╯├┤│─", "++++++|-")
ASCII_SIGNS = {"★": "*", "✓": "+"}  # only for encodings without them: Big5 has the star


def bold(color):
    return f"bold {color}"


def cut(text, width):
    """The text in at most this many columns, with dots where the end is missing"""
    if cell_len(text) <= width:
        return text
    if width <= 3:
        return set_cell_size(text, max(0, width))
    return f"{set_cell_size(text, width - 3).rstrip()}..."


def cell(text, width, right=False):
    """The text in exactly this many columns"""
    short = cut(text, width)
    blank = " " * (width - cell_len(short))
    return blank + short if right else short + blank


def wrap(text, width) -> List[str]:
    """The whole text in lines of at most this many columns, broken at spaces where there are any"""
    lines, line = [], ""
    for word in text.split(" "):
        joined = f"{line} {word}" if line else word
        if cell_len(joined) <= width:
            line = joined
            continue
        if line:
            lines.append(line)
        while cell_len(word) > width:
            # set_cell_size puts a space where only half of a wide character would fit
            head = set_cell_size(word, width)
            head = head if word.startswith(head) else head[:-1]
            if not head:
                break
            lines.append(head)
            word = word[len(head):]
        line = word
    return [*lines, line]


def length(line: Line):
    return sum(cell_len(text) for text, _ in line)


def fill(line: Line, width) -> Line:
    """The line in exactly this many columns"""
    done, left = [], width
    for text, style in line:
        short = cut(text, left)
        done.append((short, style))
        left -= cell_len(short)
        if short != text:
            break
    return [*done, (" " * left, TEXT)] if left else done


def ends(left: Line, right: Line, width) -> Line:
    """One part at each end; the left one gives way when they don't fit"""
    room = max(0, width - length(right))
    return fill([*fill(left, room), *right], width)


def on(line: Line, background) -> Line:
    return [(text, f"{style} on {background}") for text, style in line]


def sweep(line: Line, part) -> Line:
    """The line while a light passes over it from left to right; part is how far that got, from 0 to 1"""
    beam = max(8, length(line) // 6)
    head = part * (length(line) + beam)
    done, at = [], 0
    for text, style in line:
        for piece in pieces(text):
            behind = head - at
            if 0 < behind <= beam:
                lit = f"bold {BACKGROUND} on {GOLD if behind <= beam / 2 else ORANGE}"
            else:
                lit = style
            if done and done[-1][1] == lit:
                done[-1] = (done[-1][0] + piece, lit)
            else:
                done.append((piece, lit))
            at += cell_len(piece)
    return done


def pieces(text) -> List[str]:
    """The text in the smallest parts that take the same columns apart as together. An accent or a joined emoji isn't
    one. Rich has a function for it, but not yet in the oldest version Textual takes"""
    found: List[str] = []
    for char in text:
        if found and (not cell_len(char) or cell_len(found[-1] + char) != cell_len(found[-1]) + cell_len(char)):
            found[-1] += char
        else:
            found.append(char)
    return found


def frame(title: Line, lines: Sequence[Line], width, style=FRAME, right="", below="") -> List[Line]:
    """The lines in a box, with room for one column on each side"""
    note: Line = [(f" {right} ", DIM), ("─", style)] if right else []
    head = fill(title, min(length(title), max(0, width - 7 - length(note))))
    rule = width - 5 - length(head) - length(note)
    foot = f" {below} " if below else ""
    return [[("╭─ ", style), *head, (" " + "─" * rule, style), *note, ("╮", style)],
            *([("│ ", style), *fill(line, width - 4), (" │", style)] for line in lines),
            [("╰", style), ("─" * (width - 3 - cell_len(foot)), style), (foot, DIM), ("─╯", style)]]


def light_frame(lines: Sequence[Line], color) -> List[Line]:
    """What frame made, with the frame itself lit in this color"""
    lit = f"bold {BACKGROUND} on {color}"
    head, *rows, foot = lines
    return [[(text, lit) for text, _ in head],
            *([(row[0][0], lit), *row[1:-1], (row[-1][0], lit)] for row in rows),
            [(text, lit) for text, _ in foot]]


def rule(width, style=FRAME) -> Line:
    """A line across a box, to stand between the lines given to frame"""
    return [("─" * (width - 4), style)]


def encodable(text, encoding):
    """The text as a terminal with this encoding can show it, in as many columns"""
    if encoding.lower().replace("-", "").replace("_", "") in ("utf8", "utf8sig", "cp65001"):
        return text
    done = []
    for char in text.translate(ASCII_FRAME):
        try:
            char.encode(encoding)
            done.append(char)
        except (UnicodeEncodeError, LookupError):
            done.append(ASCII_SIGNS.get(char, "?" * cell_len(char)))
    return "".join(done)
