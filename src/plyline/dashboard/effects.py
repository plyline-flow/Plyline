"""How a line looks while something moves on it: a row that lights up once, a light that breathes, fireworks, and the
light that runs along the arrows between a task's steps

Each takes a line of the page at rest and changes its colors. Only fireworks add characters, and only where nothing
stands."""
import enum
import math
import random
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, List, NamedTuple, Sequence, Tuple

from rich.cells import cell_len

from .drawing import BACKGROUND, FRAME, GOLD, ORANGE, PURPLE, Line, append, bold, mix, pieces

# How much of its color a row has as it lights up
FLASH = 0.85
# What WCAG 2 asks for between a text and what stands behind it
READABLE = 4.5
WHITE, BLACK = "#ffffff", "#000000"
AMBER = "#ffd27a"
REACHED = 0.36  # how much of a stage's color stands behind the step a task is at while nothing moves
APPROVAL_PERIOD, CHECK_PERIOD = 3, 2  # seconds from one breath to the next
# How much of the color there is from the darkest to the brightest moment
CELL_BREATH, APPROVAL_BREATH, SIGN_BREATH = (0.20, 0.52), (0.68, 1), (0.58, 1)
# Purple is darker than gold, so the text on it needs more of the color
CHECK_BREATH = 0.72, 1
# Behind a selected row the darkest moments of the others would be too close to its background
SELECTED_SIGN_BREATH = 0.75, 1
SPARKS, SPARK_LASTS = 34, 1.6
SIGNS, ASCII_SIGNS = "*·+★", "*.+*"
# In a sky of this size a burst has this reach, and it shrinks along with a smaller one
SKY, REACH = (116, 10), (24, 5)
STREAM_SPEED, STREAM_PAUSE = 8, 4  # columns a second, and how many pass between two lights
STREAM = FLASH, REACHED  # how bright the light is, and the column behind it


class Breath(enum.Enum):
    """What breathes on a line"""
    APPROVAL = "approval"
    CHECK_CELL = "check cell"
    CHECK_BLOCK = "check block"  # where the row has no cells


@dataclass
class Places:
    """Where on a page something may move, by the number of the line"""
    heads: Dict[int, str] = field(default_factory=dict)  # the key each row's first line is about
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
    return [Spark(born, x / SKY[0], y / SKY[1], color, 2 * math.pi * n / SPARKS + dice.uniform(-0.1, 0.1),
                  dice.uniform(0.45, 1), dice.randrange(len(SIGNS)))
            for born, x, y, color in ((0, 62, 5, GOLD), (0.6, 92, 4, ORANGE), (1.2, 32, 6, AMBER))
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
    within = inside(line)
    lit: Line = []
    for text, style in line[within]:
        is_bold, ink, behind = parts(style)
        now = mix(color, part, behind or BACKGROUND)
        lit.append((text, styled(is_bold, readable(ink, now), now)))
    return [*line[:within.start], *lit, *line[within.stop:]]


def breathe(line: Line, breath: Breath, now) -> Line:
    if breath is Breath.APPROVAL:
        return _breathe(line, GOLD, GOLD, APPROVAL_BREATH, _level(now, APPROVAL_PERIOD), "!")
    level = _level(now, CHECK_PERIOD)
    if breath is Breath.CHECK_CELL:
        return _breathe(line, PURPLE, mix(PURPLE, REACHED), CELL_BREATH, level)
    return _breathe(line, PURPLE, PURPLE, CHECK_BREATH, level)


def _level(now, period):
    """From 0 to 1 and back"""
    return (1 - math.cos(2 * math.pi * now / period)) / 2


def _between(ends, level):
    low, high = ends
    return low + (high - low) * level


def _breathe(line: Line, color, at_rest, ends, level, sign=None) -> Line:
    """at_rest is the background to change; sign is a text to change along with it"""
    within = inside(line)
    done: Line = []
    for text, style in line[within]:
        is_bold, ink, behind = parts(style)
        if behind == at_rest:
            style = styled(is_bold, ink, mix(color, _between(ends, level)))
        elif sign and text.strip() == sign:
            breath = SELECTED_SIGN_BREATH if behind else SIGN_BREATH
            style = styled(is_bold, mix(color, _between(breath, level)), behind)
        done.append((text, style))
    return [*line[:within.start], *done, *line[within.stop:]]


def fireworks(lines: Sequence[Line], since, signs) -> List[Line]:
    """The lines of a box with what is in the sky this many seconds after the first burst"""
    width = sum(cell_len(text) for text, _ in lines[0][inside(lines[0])]) if lines else 0
    height = len(lines)
    reach_x, reach_y = (most * min(1, size / whole) for most, size, whole in zip(REACH, (width, height), SKY))
    found: List[Dict[int, Tuple[str, str]]] = [{} for _ in lines]
    for spark in BURSTS:
        age = (since - spark.born) / SPARK_LASTS
        if 0 <= age < 1:
            far = spark.speed * (1 - (1 - age) ** 2)
            y = round(spark.y * height + reach_y * far * math.sin(spark.angle))
            if 0 <= y < height:
                x = round(spark.x * width + reach_x * far * math.cos(spark.angle))
                found[y][x] = signs[spark.sign], bold(mix(spark.color, 1 - 0.85 * age))
    return [_scatter(line, sparks) if sparks else line for line, sparks in zip(lines, found)]


def _scatter(line: Line, sparks: Dict[int, Tuple[str, str]]) -> Line:
    """The line with these signs, by their column in the box, where nothing stands. The space between two words isn't
    such a place, nor is one with a color behind it"""
    within = inside(line)
    cells = [(piece, style) for text, style in line[within] for piece in pieces(text)]
    done: Line = []
    column = 0
    for at, (piece, style) in enumerate(cells):
        around = "".join(text for text, _ in cells[max(0, at - 1):at + 2])
        if column in sparks and not around.strip(" ") and not parts(style)[2]:
            append(done, *sparks[column])
        else:
            append(done, piece, style)
        column += cell_len(piece)
    return [*line[:within.start], *done, *line[within.stop:]]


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
