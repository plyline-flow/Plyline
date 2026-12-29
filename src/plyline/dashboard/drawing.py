"""Lines of text measured in terminal columns, where a Chinese character takes two, and frames around them

Pieces of a line are plain text next to a style. Nothing reads markup in them, so a title may hold [red] or [link]."""
from typing import List, Optional, Sequence, Tuple

from rich.cells import cell_len, set_cell_size

TEXT, DIM, FRAME = "#eef2f4", "#9aa5ae", "#5f5444"
GREEN, RED = "#8fdcb4", "#ff7a62"
# With TEXT for white, what games color items with, from common to legendary: the closer to done, the rarer. Apart from
# RED for what went wrong
GRAY, BLUE, PURPLE, ORANGE = "#bcc5cc", "#74b6ff", "#c99bff", "#ffa033"
# Only for what needs the person, so that nothing else draws the eye there
GOLD = "#ffd100"
BACKGROUND, SELECTED = "#14181d", "#2b343d"

Line = List[Tuple[str, str]]  # (text, Rich style)
ASCII_FRAME = str.maketrans("╔╗╚╝║═╭╮╰╯│─", "++++|=++++|-")
ASCII_SIGNS = {"✓": "+"}


def bold(color):
    return f"bold {color}"


def cut(text, width):
    """The text in at most this many columns, with dots where the end is missing"""
    if cell_len(text) <= width:
        return text
    if width <= 3:
        return set_cell_size(text, max(0, width))
    return f"{set_cell_size(text, width - 3).rstrip()}..."


def cut_middle(text, width):
    """The text in at most this many columns, with dots between how it begins and how it ends"""
    if cell_len(text) <= width:
        return text
    parts = pieces(text)
    head = tail = ""
    for first, last in zip(parts, reversed(parts)):
        if cell_len(head + first + tail) > width - 3:
            break
        head += first
        if cell_len(head + last + tail) > width - 3:
            break
        tail = last + tail
    return f"{head}...{tail}"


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
    """The line on this color, apart from what has one of its own"""
    return [(text, style if " on " in style else f"{style} on {background}") for text, style in line]


def mix(color, part):
    """That much of the color in the background"""
    pairs = [(int(color[at:at + 2], 16), int(BACKGROUND[at:at + 2], 16)) for at in (1, 3, 5)]
    return "#" + "".join(f"{round(front * part + back * (1 - part)):02x}" for front, back in pairs)


def paint(line: Line, backgrounds: Sequence[Optional[str]]) -> Line:
    """The line in as many columns as there are colors, each column on its own; None leaves one as it is"""
    done: Line = []
    at = 0
    for text, style in fill(line, len(backgrounds)):
        for piece in pieces(text):
            behind = backgrounds[min(at, len(backgrounds) - 1)]
            append(done, piece, f"{style} on {behind}" if behind else style)
            at += cell_len(piece)
    return done


def append(line: Line, text, style):
    """Adds the text, to the last piece if that looks the same"""
    if line and line[-1][1] == style:
        line[-1] = line[-1][0] + text, style
    else:
        line.append((text, style))


def sweep(line: Line, part) -> Line:
    """The line while a light passes over it from left to right; part is how far that got, from 0 to 1"""
    beam = max(8, length(line) // 6)
    head = part * (length(line) + beam)
    done: Line = []
    at = 0
    for text, style in line:
        for piece in pieces(text):
            behind = head - at
            if 0 < behind <= beam:
                lit = f"bold {BACKGROUND} on {GOLD if behind <= beam / 2 else ORANGE}"
            else:
                lit = style
            append(done, piece, lit)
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


def frame(title: Line, lines: Sequence[Line], width, right="", below="", lead="") -> List[Line]:
    """The lines in a box, with room for one column on each side. lead goes before the title where there is room"""
    note: Line = [(f" {right} ", DIM), ("═", FRAME)] if right else []
    most = max(0, width - 7 - length(note))
    whole = [(f"{lead}   ", bold(TEXT)), *title]
    head = whole if lead and length(whole) <= most else fill(title, min(length(title), most))
    rule = width - 5 - length(head) - length(note)
    foot = f" {below} " if below else ""
    return [[("╔═ ", FRAME), *head, (" " + "═" * rule, FRAME), *note, ("╗", FRAME)],
            *([("║ ", FRAME), *fill(line, width - 4), (" ║", FRAME)] for line in lines),
            [("╚", FRAME), ("═" * (width - 3 - cell_len(foot)), FRAME), (foot, DIM), ("═╝", FRAME)]]


def rule(width) -> Line:
    """A line across a box, to stand between the lines given to frame"""
    return [("─" * (width - 4), FRAME)]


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
