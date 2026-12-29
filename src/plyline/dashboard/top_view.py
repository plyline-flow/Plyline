"""The first lines of every page, and the pages there are before anything was read"""
from typing import List, NamedTuple, Tuple

from ..wait_status import duration
from .drawing import DIM, GOLD, RED, TEXT, Line, bold, cut, ends, fill, length, wrap
from .feed import Look
from .words import Marks, clock, plural

MIN_WIDTH, MIN_HEIGHT = 60, 14
ROOMY = 20  # lines from which on trouble may take two


class Setting(NamedTuple):
    """What stays the same while the dashboard is open"""
    repo: str
    remote: str
    bases: Tuple[str, ...]  # shown until the remote was read
    every: float  # seconds between two reads of the remote
    began: float
    no_color: bool
    marks: Marks


def header(look: Look, setting: Setting, width, now, new=0) -> Line:
    """new is the number of new events that show nowhere else on the page"""
    board = look.board
    bases = [base.name for base in board.bases] if board and board.bases else list(setting.bases)
    target = look.target or "?"
    # (what goes first when there isn't room for all, the part)
    parts = []
    if new:
        parts.append((3, (f"{new} new", bold(TEXT))))
    if board and board.problem:
        parts.append((4, ("can't read agents", GOLD)))
    elif board:
        parts.append((0, (f"{plural(board.running, 'agent')} running", DIM)))
    if look.read_at is not None:
        parts.append((1, (f"updated {duration(now - look.read_at)} ago", bold(RED) if look.trouble else DIM)))
    parts.append((2, (clock(now, now).strip(), DIM)))
    # The target tells what done means, so the rest makes room for it
    room = width - len(" -> ") - length([(target, "")]) - 20
    while len(parts) > 1 and length([part for _, part in parts]) + 3 * (len(parts) - 1) > room:
        parts.remove(min(parts))
    right: Line = [piece for _, part in parts for piece in (("   ", DIM), part)][1:]
    room = width - length(right) - 3
    where = f"{', '.join(bases)} -> {target}"
    if length([(where, "")]) > room:
        most = max(3, room - length([(f" -> {target}", "")]))
        where = f"{cut(bases[0] if len(bases) == 1 else plural(len(bases), 'base'), most)} -> {target}"
    left: Line = [(f" {where}", bold(TEXT)), (f"   {setting.repo}", DIM)]
    if length(left) + 3 > width - length(right) - 1:
        left.pop()
    return ends(left, [*right, (" ", DIM)], width)


def notices(look: Look, setting: Setting, width, height, now) -> List[Line]:
    """What keeps the page from being true or complete"""
    found = []
    if look.trouble:
        old = f"No update for {duration(now - look.read_at)}" if look.read_at is not None else "No update"
        if height >= ROOMY:
            found += [(f"{old}. Trying again every {setting.every:g}s", RED),
                      (look.trouble[:1].upper() + look.trouble[1:], RED)]
        else:
            found.append((f"{old}: {look.trouble}", RED))
    if look.local_trouble:
        found.append((f"Can't put this machine's side together: {look.local_trouble}. Trying again", RED))
    if look.missing:
        found.append((f"{', '.join(look.missing)} doesn't exist on {setting.remote}. Push it, or name another branch"
                      " with --base", GOLD))
    if height < ROOMY:
        found = found[:2]  # with more, the smallest window has no room for the tasks
    return [fill([(" ! ", bold(color)), (cut(text, width - 4), color)], width)
            for text, color in found]


def message(title, paragraphs, width, height) -> List[Line]:
    """A page with nothing but text on it"""
    lines: List[Line] = [[], [(title, bold(TEXT))]]
    for text in paragraphs:
        lines += [[], *([(line, DIM)] for line in wrap(text, max(1, width - 4)))]
    page = [fill([("  ", TEXT), *line], width) for line in lines[:height]]
    return page + [fill([], width)] * (height - len(page))


def before(look: Look, setting: Setting, width, height, now) -> List[Line]:
    """The page as long as the remote was never read"""
    where = "this repo" if setting.remote == "." else setting.remote
    if look.trouble or look.local_trouble:
        help_ = ("Check that git can read this repo" if setting.remote == "." else
                 f"Check that git ls-remote {setting.remote} works here without asking for a password")
        body = message("No tasks to show yet",
                       [look.trouble or look.local_trouble, f"{help_}.",
                        f"Trying again every {setting.every:g}s."],
                       width, height - 2)
    else:
        waited = now - setting.began
        body = message(f"Reading the tasks from {where}",
                       [f"{duration(waited)} so far."] if waited >= 3 else [], width, height - 2)
    return [header(look, setting, width, now), *body, footer([("q", "quit")], width)]


def too_small(width, height) -> List[Line]:
    text = f"The window is {width}x{height}. The dashboard needs {MIN_WIDTH}x{MIN_HEIGHT} or more. q quits"
    lines = [fill([(line, TEXT)], width) for line in wrap(text, max(1, width))][:height]
    return lines + [fill([], width)] * (height - len(lines))


def with_motion(keys, width, setting: Setting):
    """The keys with the one that turns motion off and on before the last, unless another would have to go for it"""
    every = [*keys[:-1], ("m", "motion"), *keys[-1:]]
    return keys if setting.no_color or length(offered(every)) > width else every


def offered(keys) -> Line:
    line: Line = []
    for key, does in keys:
        line += [("   " if line else " ", DIM), (key, bold(TEXT)), (f" {does}", DIM)]
    return line


def footer(keys, width) -> Line:
    """The first keys go where there isn't room for all, as the arrows are what anybody tries"""
    line = offered(keys)
    return footer(keys[1:], width) if len(keys) > 1 and length(line) > width else fill(line, width)
