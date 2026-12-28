"""How the dashboard names and colors things, the same on every page"""
import time

from ..wait_status import duration
from .board import Board, EventKind, Stage, Step, TaskRow
from .claude_source import Agent, State
from .drawing import (BLUE, DIM, GRAY, GREEN, ORANGE, PURPLE, RED, TEXT, YELLOW, bold, cell, cut, fill, length,
                      sweep)

CODE, REVIEW, LOCK, CHECK, MERGED = STEPS = GRAY, TEXT, BLUE, PURPLE, ORANGE  # in the order of a row's steps
STAGES = {Stage.APPROVAL: YELLOW, Stage.FAILED: RED, Stage.STALLED: RED, Stage.CHECKING: CHECK, Stage.QUEUED: LOCK,
          Stage.REVIEW: REVIEW, Stage.CODING: CODE, Stage.IDLE: DIM}
AGENTS = {State.RUNNING: ("running", BLUE), State.FINISHED: ("finished", DIM), State.STOPPED: ("stopped", RED),
          State.SESSION_GONE: ("cut off", RED), State.UNKNOWN: ("unknown", DIM)}
EVENTS = {EventKind.MERGED: bold(MERGED), EventKind.WAIT_ENDED: YELLOW, EventKind.STALLED: RED,
          EventKind.AGENT_STOPPED: RED, EventKind.SESSION_ENDED: RED}
SIGNS = {EventKind.MERGED: ("★", bold(MERGED)), EventKind.AGENT_FINISHED: ("✓", GREEN)}
ALARMS = (Stage.FAILED, Stage.STALLED)


def step_style(step: Step, color):
    """How a step whose own color this is shows its state"""
    return {Step.DONE: color, Step.ACTIVE: bold(color), Step.FAILED: RED, Step.SKIPPED: YELLOW}.get(step, DIM)


def plural(count, noun):
    return f"{count} {noun}{'' if count == 1 else 's'}"


def name(row):
    """What a task goes by, in progress or done"""
    return row.title or row.branch


def names(board: Board):
    """{key: name} of everything an event or a lock can be about"""
    return {row.key: name(row) for row in (*board.tasks, *board.done)}


def unseen(board: Board, seen):
    """How many events are new to the person"""
    return sum(event.key not in seen for event in board.events)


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


def event_line(event, now, new, width, light=None, owner=None, owner_width=0):
    """The owner, in this many columns, only where events of several tasks stand together. light is how far the one
    that passes over a new merge got"""
    line = [("* " if new else "  ", bold(YELLOW)),
            (f"{clock(event.time, now, event.kind is EventKind.MERGED)}  ", DIM)]
    if owner_width:
        line.append((f"{cell(owner or '-', owner_width)}  ", TEXT if new else DIM))
    # A column of its own, so that all the texts begin in the same one
    sign, style = SIGNS.get(event.kind, (" ", DIM))
    after = f" {sign}" if event.kind is EventKind.MERGED else ""
    line.append((f"{sign} ", style))
    line.append((cut(event.text, width - length(line) - len(after)), EVENTS.get(event.kind, TEXT if new else DIM)))
    line = fill([*line, (after, style)], width)
    return line if light is None else sweep(line, light)
