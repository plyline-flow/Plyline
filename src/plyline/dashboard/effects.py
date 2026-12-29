"""How a line looks while something moves on it: a row that lights up once, a sign that breathes, fireworks, the light
that runs along with a task from one box to another, and the one along the arrows between a task's steps

Each takes a line of the page at rest and changes its colors. Only fireworks add characters, and only where nothing
stands."""
import math
import random
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, List, NamedTuple, Sequence, Tuple

from rich.cells import cell_len

from .drawing import BACKGROUND, FRAME, GOLD, ORANGE, PURPLE, TEXT, Line, append, bold, length, mix, pieces
from .words import SIGN_WIDTH, STATE_WIDTH

# How much of its color a row has as it lights up
FLASH = 0.85
# What WCAG 2 asks for between a text and what stands behind it
READABLE = 4.5
WHITE, BLACK = "#ffffff", "#000000"
AMBER = "#ffd27a"
# The light that runs along with a task: how long it takes, how bright it is, and how many lines behind it still glow
SWEEP_TAKES, SWEEP, TAIL = 0.45, 0.7, 4
STEPS = " ■▪"  # what the steps are drawn with, whose colors tell how far a task is
SPARKS, SPARK_LASTS = 34, 1.6
SIGNS, ASCII_SIGNS = "*·+★", "*.+*"
# In a sky of this size a burst has this reach, and it shrinks along with a smaller one
SKY, REACH = (116, 26), (30, 9)
STREAM_SPEED, STREAM_PAUSE = 8, 4  # columns a second, and how many pass between two lights
STREAM = FLASH, 0.36  # how bright the light is, and the column behind it


class Breath(NamedTuple):
    """What gets darker and brighter on a line: what tells the state of its task and has this color"""
    color: str
    period: float  # seconds from one breath to the next
    darkest: float  # how much of the color there is at the darkest moment
    darkest_selected: float  # the same on the background of the selected row
    until: float = SIGN_WIDTH + STATE_WIDTH  # the column from which on that color stands for something else


# On a row's first line and on the one with its steps. A word has to stay readable. A step only has to be seen
NEED_BREATHS = Breath(GOLD, 3, 0.58, 0.75), Breath(GOLD, 3, 0.5, 0.5)
# On the name of a task in Merge, wherever it stands on its line. It takes more of purple than of the brighter gold
CHECK_BREATH = Breath(PURPLE, 2, 0.7, 0.85, math.inf)


@dataclass
class Places:
    """Where on a page something may move, by the number of the line"""
    heads: Dict[int, str] = field(default_factory=dict)  # the key each row's first line is about
    rows: Dict[int, str] = field(default_factory=dict)  # the same for each of its lines
    rows_width: int = 0  # beyond that column stands something else
    breaths: Dict[int, Breath] = field(default_factory=dict)
    sky: range = range(0)  # the lines fireworks may use
    # (line, piece of it) of each arrow on the way to the step a task is at
    stream: Sequence[Tuple[int, int]] = ()
    stream_color: str = WHITE


class Spark(NamedTuple):
    born: float
    x: float  # where its burst is, as a share of the sky
    y: float
    color: str
    angle: float
    speed: float
    sign: int


def _sparks() -> List[Spark]:
    dice = random.Random(5)  # the same ones each time, as somebody chose them by eye
    return [Spark(born, x, y, color, 2 * math.pi * n / SPARKS + dice.uniform(-0.1, 0.1),
                  dice.uniform(0.45, 1), dice.randrange(len(SIGNS)))
            for born, x, y, color in ((0, 0.53, 0.5, GOLD), (0.6, 0.79, 0.4, ORANGE), (1.2, 0.28, 0.6, AMBER))
            for n in range(SPARKS)]


BURSTS = _sparks()
FIREWORKS_LAST = max(spark.born for spark in BURSTS) + SPARK_LASTS


@lru_cache(maxsize=1024)
def luminance(color):
    """As WCAG 2 defines it"""
    parts = [int(color[at:at + 2], 16) / 255 for at in (1, 3, 5)]
    red, green, blue = (part / 12.92 if part <= 0.03928 else ((part + 0.055) / 1.055) ** 2.4 for part in parts)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(one, other):
    light, dark = sorted((luminance(one), luminance(other)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def readable(ink, behind):
    """The ink if it can be read there, or else one that can. Against any color, white or black can"""
    return next(color for color in (ink, BACKGROUND, WHITE, BLACK) if contrast(color, behind) >= READABLE)


@lru_cache(maxsize=1024)
def parts(style):
    """(whether bold, the color of the text, the one behind it or None) of a style as this package writes them"""
    front, _, behind = style.partition(" on ")
    return front.startswith("bold "), front.rpartition(" ")[2], behind or None


def styled(is_bold, ink, behind):
    front = bold(ink) if is_bold else ink
    return f"{front} on {behind}" if behind else front


def inside(line: Line) -> slice:
    """The pieces in the box the line begins with, without its frame. Another box may stand to the right of it"""
    return slice(1, line.index((" ║", FRAME)))


def flash(line: Line, color, part) -> Line:
    """The row in that much of the color"""
    return _shine(line, inside(line), color, part)


def _shine(line: Line, within: slice, color, part) -> Line:
    lit: Line = []
    for text, style in line[within]:
        is_bold, ink, behind = parts(style)
        now = mix(color, part, behind or BACKGROUND)
        stays = ink == FRAME or not text.strip(STEPS)
        lit.append((text, styled(is_bold, ink if stays else readable(ink, now), now)))
    return [*line[:within.start], *lit, *line[within.stop:]]


def _across(line: Line, width) -> slice:
    """The pieces in the first columns of the page, without the frame at both ends of a row"""
    at = column = 0
    while column < width and at < len(line):
        column += cell_len(line[at][0])
        at += 1
    return slice(1, at - 1) if line[0] == ("║ ", FRAME) else slice(0, at)


def blank(line: Line, width) -> Line:
    """The line with nothing in its row yet"""
    within = _across(line, width)
    return [*line[:within.start], *((" " * cell_len(text), TEXT) for text, _ in line[within]), *line[within.stop:]]


def sweep_lasts(source, target):
    """How many seconds until the last glow is gone, for a light that runs from one line to another"""
    return SWEEP_TAKES * (1 + (TAIL - 1) / abs(target - source))


def sweep(lines: Dict[int, Line], source, target, width, color, since) -> Dict[int, Line]:
    """{line number: the line} of those the light is on, this many seconds after it left. The line it runs to isn't
    among them, as that one lights up by itself"""
    way = 1 if target > source else -1
    head = abs(target - source) * since / SWEEP_TAKES
    done = {}
    for passed, y in enumerate(range(source, target, way)):
        behind = head - passed
        part = 1 - behind / TAIL if behind >= 0 else 1 + behind
        if part > 0:
            done[y] = _shine(lines[y], _across(lines[y], width), color, SWEEP * part)
    return done


def breathe(line: Line, breath: Breath, now) -> Line:
    level = (1 - math.cos(2 * math.pi * now / breath.period)) / 2
    within = inside(line)
    done: Line = []
    column = 0
    for text, style in line[within]:
        is_bold, ink, behind = parts(style)
        # The name after it has the same color where the task needs the person
        if ink == breath.color and column < breath.until:
            darkest = breath.darkest_selected if behind else breath.darkest
            style = styled(is_bold, mix(ink, darkest + (1 - darkest) * level, behind or BACKGROUND), behind)
        done.append((text, style))
        column += cell_len(text)
    return [*line[:within.start], *done, *line[within.stop:]]


def fireworks(lines: Sequence[Line], since, signs) -> Dict[int, Line]:
    """{which of the lines: the line} of those with something in the sky this many seconds after the first burst"""
    width, height = length(lines[0]) if lines else 0, len(lines)
    reach_x, reach_y = (most * min(1, size / whole) for most, size, whole in zip(REACH, (width, height), SKY))
    found: Dict[int, Dict[int, Tuple[str, str]]] = {}
    for spark in BURSTS:
        age = (since - spark.born) / SPARK_LASTS
        if 0 <= age < 1:
            far = spark.speed * (1 - (1 - age) ** 2)
            y = round(spark.y * height + reach_y * far * math.sin(spark.angle))
            if 0 <= y < height:
                x = round(spark.x * width + reach_x * far * math.cos(spark.angle))
                found.setdefault(y, {})[x] = signs[spark.sign], bold(mix(spark.color, 1 - 0.85 * age))
    return {y: _scatter(lines[y], sparks) for y, sparks in found.items()}


def _scatter(line: Line, sparks: Dict[int, Tuple[str, str]]) -> Line:
    """The line with these signs, by their column, where it is empty and has no color behind it"""
    empty = _empty(tuple(text for text, _ in line))
    found: Dict[int, List[Tuple[int, Tuple[str, str]]]] = {}
    for column in sorted(empty.keys() & sparks.keys()):
        piece, at = empty[column]
        found.setdefault(piece, []).append((at, sparks[column]))
    done: Line = []
    for n, (text, style) in enumerate(line):
        start = 0
        for at, spark in found.get(n, ()) if not parts(style)[2] else ():
            done += [(text[start:at], style), spark]
            start = at + 1
        done.append((text[start:], style))
    return done


# Taking the texts apart is what would cost the most in a frame, and they stay the same from one to the next
@lru_cache(maxsize=256)
def _empty(texts: Tuple[str, ...]) -> Dict[int, Tuple[int, int]]:
    """{column: (which of the texts, which character of it)} of where a line is empty. The space between two words isn't
    such a place, nor is one next to a frame"""
    column, cells = 0, []
    for n, text in enumerate(texts):
        at = 0
        for piece in pieces(text):
            cells.append((column, n, at, piece == " "))
            column += cell_len(piece)
            at += len(piece)
    return {column: (n, at) for i, (column, n, at, _) in enumerate(cells)
            if all(is_blank for *_, is_blank in cells[max(0, i - 1):i + 2])}


def stream(lines: Sequence[Line], places: Places, now) -> Dict[int, Line]:
    """{line number: the line} of those the light is on as it runs along the arrows. Its background moves and not a
    sign, so that the arrows stay as they are"""
    columns = [(y, piece, at) for y, piece in places.stream for at in range(cell_len(lines[y][piece][0]))]
    head = int(now * STREAM_SPEED) % (len(columns) + STREAM_PAUSE)
    lit: Dict[Tuple[int, int], Dict[int, float]] = {}
    for behind, part in enumerate(STREAM):
        if 0 <= head - behind < len(columns):
            y, piece, at = columns[head - behind]
            lit.setdefault((y, piece), {})[at] = part
    done: Dict[int, Line] = {}
    # From the right, as a piece that is taken apart moves those after it
    for (y, piece), found in sorted(lit.items(), reverse=True):
        line = done.get(y, lines[y])
        text, style = line[piece]
        run: Line = []
        for at, char in enumerate(text):
            color = mix(places.stream_color, found[at]) if at in found else None
            append(run, char, styled(True, readable(parts(style)[1], color), color) if color else style)
        done[y] = [*line[:piece], *run, *line[piece + 1:]]
    return done
