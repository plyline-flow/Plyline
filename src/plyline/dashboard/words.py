"""How the dashboard names and colors things, the same on every page"""
import time
from typing import NamedTuple, Tuple

from ..wait_status import Failure, duration
from .board import Board, Event, EventKind, Stage, Step, TaskRow
from .claude_source import Agent, State
from .drawing import (BACKGROUND, BLUE, DIM, GOLD, GRAY, GREEN, ORANGE, PURPLE, RED, TEXT, Line, bold, cell, cut,
                      fill, length, takes_unicode, widens_signs)

CODE, REVIEW, LOCK, CHECK, MERGED = STEPS = GRAY, TEXT, BLUE, PURPLE, ORANGE  # in the order of a row's steps
STAGES = {Stage.APPROVAL: GOLD, Stage.FAILED: RED, Stage.STALLED: RED, Stage.CHECKING: CHECK, Stage.QUEUED: LOCK,
          Stage.REVIEW: REVIEW, Stage.CODING: CODE, Stage.IDLE: DIM}
# The blocks behind these two are darker than their colors, so that they don't stand out like the others
CODING, IDLE = "#59636c", "#3a434b"
BLOCKS = {CODE: (TEXT, CODING), DIM: (TEXT, IDLE)}
SIGN_WIDTH, STATE_WIDTH = 3, 10  # the columns a row begins with: what marks it, and its state
AGENTS = {State.RUNNING: ("running", CODE), State.FINISHED: ("finished", DIM), State.STOPPED: ("stopped", RED),
          State.SESSION_GONE: ("cut off", RED), State.UNKNOWN: ("unknown", DIM)}
# Those that show without being asked for, along with every wait that failed
NEWS = (EventKind.MERGED, EventKind.NEEDS_APPROVAL, EventKind.STALLED, EventKind.AGENT_STOPPED,
        EventKind.SESSION_ENDED)


class Marks(NamedTuple):
    """The signs for a task's steps, most of them with their color"""
    past: Tuple[str, str]
    here: str  # in the color of the task's stage
    ahead: Tuple[str, str]  # also for the steps nobody can tell about


def marks(no_color, encoding) -> Marks:
    if not takes_unicode(encoding) or no_color and widens_signs():
        past, here, ahead = "#>-"
    elif no_color:
        past, here, ahead = "■◆·"
    else:
        past = here = ahead = "▪" if widens_signs() else "■"
    # A gray that is too dark to read says nothing where no other sign has a color
    return Marks((past, DIM if no_color else "#7b8794"), here, (ahead, DIM if no_color else "#38424c"))


def step_style(step: Step, color):
    """How a step whose own color this is shows its state"""
    return {Step.DONE: color, Step.ACTIVE: bold(color), Step.FAILED: RED, Step.SKIPPED: TEXT}.get(step, DIM)


def plural(count, noun):
    return f"{count} {noun}{'' if count == 1 else 's'}"


def name(row):
    """What a task goes by, in progress or done"""
    return row.title or row.branch


def link(text, width=None):
    """A task's name as everything writes it, in at most this many columns"""
    return f"[{text if width is None else cut(text, width - 2)}]"


def block(text, color):
    """A state on a block of its color"""
    ink, behind = BLOCKS.get(color, (BACKGROUND, color))
    return cell(f" {text}", STATE_WIDTH), f"{bold(ink)} on {behind}"


def names(board: Board):
    """{key: name} of everything an event or a lock can be about"""
    return {row.key: name(row) for row in (*board.tasks, *board.done)}


def listed(board: Board, every):
    """The events the main page lists: every one, or only those that matter to somebody who just looks in"""
    return [event for event in board.events
            if every or event.kind in NEWS or event.failure]


def unseen(events, seen):
    """How many of them are new to the person"""
    return sum(event.key not in seen for event in events)


def agent_key(agent: Agent):
    return f"agent:{agent.id}"


def agent_name(agent: Agent):
    return agent.description or agent.kind or agent.id


def worker(row: TaskRow, problem):
    """The kind of agent on a task, with a question mark when nobody can tell whether it runs"""
    if row.agent is None:
        return "can't read" if problem else "-"
    return f"{row.agent.kind or 'agent'}{'?' if row.unsure else ''}"


def agent_time(agent: Agent, now):
    """For how long it worked"""
    until = now if agent.state in (State.RUNNING, State.UNKNOWN) else agent.last_active
    return "" if agent.started is None or until is None else duration(until - agent.started)


def agent_note(agent: Agent, now):
    if agent.last_active is None:
        return agent.action
    ago = f"{duration(now - agent.last_active)} ago"
    if agent.state in (State.RUNNING, State.UNKNOWN):
        return f"{agent.action}; {ago}" if agent.action else f"last seen {ago}"
    return f"{AGENTS[agent.state][0]} {ago}"


def clock(moment, now, about=False):
    """The time of day, or the day when it was another one"""
    then = time.localtime(moment)
    same_day = then[:3] == time.localtime(now)[:3]
    return ("~" if about else " ") + time.strftime("%H:%M" if same_day else "%m-%d", then)


def event_line(event: Event, now, new, width, owner, several, own_page=False) -> Line:
    """owner is the name of the task it is about, if any, which goes without saying on that task's own page; several is
    whether tasks merge into more than one branch"""
    line: Line = [("* " if new else "  ", bold(TEXT)),
                  (f"{clock(event.time, now, event.kind is EventKind.MERGED)}  ", DIM)]
    if event.kind is EventKind.MERGED:
        after = f" {event.text if several else 'merged'}"
    else:
        after = f" {'failed its check' if event.failure is Failure.CHECK else event.text}"
        owner = None if own_page else owner
    # Where not all of it fits the name gives way first, though not beyond a third of the line
    room = max(16, width // 3, width - length([*line, (after, "")]))
    line += [(link(owner, room) if owner else "", DIM)]
    if event.kind is EventKind.AGENT_FINISHED:
        line += [(" " if owner else "", DIM), ("✓", GREEN)]
    line.append((after if owner or event.kind is EventKind.AGENT_FINISHED else after[1:], DIM))
    return fill(line, width)
