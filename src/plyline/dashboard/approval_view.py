"""What a task asks a person to approve, as its page shows it: the same as plyline approve lists at a terminal, and
below it the whole change to the test files"""
import re
from typing import Iterator, List, Optional, Tuple

from rich.cells import cell_len

from ..approval import sections, summary
from .approver import Page, Phase
from .detail_view import Part, heading
from .drawing import DIM, FRAME, GOLD, GREEN, RED, TEXT, Line, bold, cell, cut, cut_middle, wrap
from .verbatim import fold, plain, reveal

LABEL_WIDTH = 11
# Stands before what goes on from the line above. Nothing of a file ever gets into its column, so that no line of one
# passes for the start of another
GOES_ON = "| "
SIGNS = {"+": GREEN, "-": RED, " ": TEXT}
HUNK = re.compile(r"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")
# How much of a low window the line at its bottom may take
SHARE = 3
# The branch in the question gives way to the rest of it, though not to less than this
SHORTEST = 20


def parts(page: Page, width) -> List[Part]:
    """All of it, however long, in parts that are the same at any width"""
    if page.phase is Phase.STOPPED:
        return [[[], heading("Can't be approved now", width)], [[(line, GOLD)] for line in wrap(page.said, width)]]
    if page.asked is None:
        return [[[], heading("Needs your approval", width, color=GOLD)],
                [[("Reading what there is to approve", DIM)]]]
    asked = page.asked
    found = [[[], heading("Needs your approval", width, asked.digest, GOLD)],
             labelled("Allows", f"merging with {summary(asked.tests)}", width, bold(TEXT)),
             labelled("The agent", asked.reason or "gave no reason yet; plyline wait asks it for one", width)]
    lost = asked.tests.lost()
    for title, items in sections(asked.tests):
        color = RED if items == lost else TEXT
        found.append([[], *([(line, TEXT)] for line in wrap(plain(title), width))])
        found += [[[("  ", TEXT), *line] for line in fold(reveal(f"{path}: {name}", color), width - 2)]
                  for path, name in items]
    found.append([[], heading("Changes to the test files", width, asked.head[:7])])
    return found + [diff_line(sign, text, width) for sign, text in diff_lines(asked.diff)]


def labelled(label, text, width, style=TEXT) -> Part:
    lines = wrap(plain(text), width - LABEL_WIDTH)
    return [[(cell(label if at == 0 else "", LABEL_WIDTH), DIM), (line, style)] for at, line in enumerate(lines)]


def lines_of(diff) -> List[str]:
    return (diff[:-1] if diff.endswith("\n") else diff).split("\n")


def diff_lines(diff) -> Iterator[Tuple[Optional[str], str]]:
    """(the sign of a line of a file, or None for a line of git's own, the text without the sign)"""
    old = new = 0  # how many lines of each side the hunk has left; a file may hold what looks like git's own lines
    for line in lines_of(diff):
        sign = line[:1] or " "
        if (old or new) and sign in SIGNS:
            old -= sign != "+"
            new -= sign != "-"
            yield sign, line[1:]
            continue
        hunk = HUNK.match(line)
        if hunk:
            old, new = (int(count or 1) for count in hunk.groups())
        yield None, line


def diff_line(sign, text, width) -> Part:
    if sign is None:
        begins = text.startswith("diff --git ")
        lines = fold(reveal(text, bold(TEXT) if begins else DIM), width - len(GOES_ON))
        before: Part = [[]] if begins else []
        return before + [lines[0], *([(GOES_ON, FRAME), *line] for line in lines[1:])]
    style = SIGNS[sign]
    lines = fold(reveal(text, style), width - len(GOES_ON))
    return [[(f"{sign} ", style) if at == 0 else (GOES_ON, FRAME), *line] for at, line in enumerate(lines)]


def question(asked, unseen, width, most) -> List[str]:
    lines: List[str] = []
    branch = plain(asked.branch)
    much = "last line" if unseen == 1 else f"last {unseen} lines"
    note = f" You haven't seen the {much} of the changes." if unseen else ""
    for room in range(max(SHORTEST, cell_len(branch)), SHORTEST - 1, -1):
        name = cut_middle(branch, room)
        lines = wrap(f"Approve {summary(asked.tests)} ({asked.digest}) for {name}?{note}", width)
        if len(lines) <= most:
            break
    return lines


def bottom(page: Optional[Page], asking, width, height, unseen=0) -> List[Line]:
    """What has to be in view however far the page is scrolled: the question, or how the last try went"""
    if page is None:
        return []
    most = max(2, height // SHARE)
    if asking:
        return [[(" ", TEXT), (line, bold(GOLD))] for line in question(page.asked, unseen, width - 2, most)]
    if page.phase is Phase.SENDING:
        text, style = "Recording your approval", bold(TEXT)
    elif page.phase in (Phase.READY, Phase.APPROVED) and page.said:
        text, style = page.said, GREEN if page.phase is Phase.APPROVED else GOLD
    else:
        return []
    lines = wrap(text, width - 2)
    if len(lines) > most:
        lines = [*lines[:most - 1], cut(" ".join(lines[most - 1:]), width - 2)]
    return [[(" ", TEXT), (line, style)] for line in lines]


def keys(page: Optional[Page], asking) -> List[Tuple[str, str]]:
    if asking:
        return [("y", "approve"), ("Esc or n", "cancel")]
    return [("a", "approve")] if page and page.phase is Phase.READY else []
