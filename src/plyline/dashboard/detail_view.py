"""The page about one task or agent. It has no frame around it, so that a path can be copied as it stands"""
from typing import List, Optional, Sequence, Union

from ..wait_status import duration
from .board import Board, DoneRow, Event, Step, Steps, TaskRow
from .claude_source import Agent
from .drawing import BLUE, DIM, FRAME, GREEN, TEXT, YELLOW, Line, bold, cell, cut, ends, fill, length, wrap
from .words import (AGENTS, STAGES, STEPS, agent_key, agent_name, agent_note, agent_time, clock, event_line, name)

WIDEST = 120
LABEL_WIDTH = 10
ARROW = " -> "

Item = Union[TaskRow, DoneRow, Agent]


def find(board: Board, key) -> Optional[Item]:
    for row in (*board.tasks, *board.done):
        if row.key == key:
            return row
    return next((agent for agent in board.unmatched if agent_key(agent) == key), None)


def draw(board: Board, key, seen, width, now) -> List[Line]:
    """All the lines, however many: the screen scrolls them"""
    width = min(WIDEST, width) - 2
    item = find(board, key)
    if isinstance(item, TaskRow):
        lines = task(item, board, seen, width, now)
    elif isinstance(item, DoneRow):
        lines = done(item, board, seen, width, now)
    elif item is not None:
        lines = agent(item, board, seen, width, now)
    else:
        lines = [[("This isn't listed any more", bold(TEXT))], [],
                 [("The task was dropped or delivered, or the agent ended a while ago.", DIM)]]
    return [[(" ", TEXT), *line] for line in lines]


def task(row: TaskRow, board: Board, seen, width, now) -> List[Line]:
    color = STAGES[row.stage]
    lines = [ends([(name(row), bold(TEXT))], [(row.stage.value, bold(color))], width)]
    lines += [[(text, DIM)] for text in wrap(row.note, width)]
    lines += [[], *flow(row.steps, base_name(row.base), width), []]
    if row.reason:
        lines += fact("Reason", row.reason, width, color)
    if row.log:
        lines += fact("Log", row.log, width)
    lines += fact("Branch", row.branch, width)
    lines += fact("Base", row.base or "not known", width)
    lines += fact("Commit", row.head or "none: the branch is gone from the remote", width)
    lines += fact("Status", row.status or "none given", width)
    lines += fact("Scope", row.scope or "none given", width)
    if row.elapsed is not None:
        lines += fact("Elapsed", f"{duration(row.elapsed)} since the first agent started", width)
    if row.unsure:
        lines += fact("Agent", "can't tell whether one still runs", width)
    return lines + agents(row.agents, board.problem, width, now) + history(own_events(board, row.key), seen, width, now)


def done(row: DoneRow, board: Board, seen, width, now) -> List[Line]:
    lines = [ends([(name(row), bold(TEXT))], [("done", bold(GREEN))], width)]
    unchecked = any(step is Step.SKIPPED for _, step in row.steps)
    lines.append([(f"Merged into {row.into}{' without a check' if unchecked else ''}", YELLOW if unchecked else DIM)])
    lines += [[], *flow(row.steps, base_name(row.into), width), []]
    lines += fact("Branch", row.branch, width)
    lines += fact("Base", row.into, width)
    lines += fact("Commit", row.commit, width)
    # Git has the time the check began, and none of when the merge landed
    lines += fact("Merged", f"~{duration(now - row.time)} ago,{clock(row.time, now, about=True).replace('~', ' ~')}",
                  width)
    if row.elapsed is not None:
        lines += fact("Took", f"~{duration(row.elapsed)} from the first agent on", width)
    return lines + agents(row.agents, board.problem, width, now) + history(own_events(board, row.key), seen, width, now)


def agent(item: Agent, board: Board, seen, width, now) -> List[Line]:
    state, color = AGENTS[item.state]
    lines = [ends([(agent_name(item), bold(TEXT))], [(state, bold(color))], width),
             [("An agent that belongs to no task in progress", DIM)], []]
    lines += fact("Kind", item.kind or "not known", width)
    lines += fact("Model", item.model or "not known", width)
    lines += fact("Branch", item.branch or "not known", width)
    lines += fact("Last", agent_note(item, now) or "nothing yet", width)
    if item.started is not None:
        lines += fact("Started", f"{duration(now - item.started)} ago; worked {agent_time(item, now)}", width)
    return lines + history(own_events(board, agent_key(item)), seen, width, now)


def fact(label, text, width, style=TEXT) -> List[Line]:
    first, *others = wrap(text, width - LABEL_WIDTH)
    return [[(cell(label, LABEL_WIDTH), DIM), (first, style)],
            *([(" " * LABEL_WIDTH, DIM), (line, style)] for line in others)]


def heading(text, width, right="") -> Line:
    title, note = f"{text} ", f" {right}" if right else ""
    return [(title, bold(TEXT)), ("─" * (width - len(title) - len(note)), FRAME), (note, DIM)]


def base_name(base):
    return base or "base"


def flow(steps: Steps, base, width) -> List[Line]:
    """The steps as boxes. The state is written in each, so that it doesn't take colors to tell them apart"""
    states = [state for _, state in steps]
    most = width - len(ARROW) * (len(steps) - 1) - sum(max(len(label), len(state.value)) + 4
                                                      for label, state in steps[:-1]) - 4
    short = base if length([(base, "")]) <= most else base.rpartition("/")[2]
    labels = [*(label for label, _ in steps[:-1]), cut(short, max(most, len(states[-1].value)))]
    if most < len(states[-1].value):
        return [[(text, TEXT)] for text in wrap(ARROW.join(f"{label}: {state.value}" for label, state in
                                                           zip([*labels[:-1], base], states)), width)]
    lines: List[Line] = [[], [], [], []]
    for at, (label, state) in enumerate(zip(labels, states)):
        room = max(length([(label, "")]), len(state.value))
        color = STEPS[state]
        edge = color if state in (Step.ACTIVE, Step.FAILED, Step.DONE) else FRAME
        gap = " " * len(ARROW) if at else ""
        lines[0] += [(gap, TEXT), (f"╭{'─' * (room + 2)}╮", edge)]
        lines[1] += [(ARROW if at else "", DIM), ("│ ", edge),
                     (cell(label, room), bold(TEXT) if state is Step.ACTIVE else TEXT), (" │", edge)]
        lines[2] += [(gap, TEXT), ("│ ", edge), (cell(state.value, room), color), (" │", edge)]
        lines[3] += [(gap, TEXT), (f"╰{'─' * (room + 2)}╯", edge)]
    return lines


def agents(items: Sequence[Agent], problem, width, now) -> List[Line]:
    lines = [[], heading(f"Agents {len(items)}", width, "worked" if items else "")]
    if not items:
        return [*lines, [(f"Can't read them: {problem}" if problem else "None seen on this machine",
                          YELLOW if problem else DIM)]]
    kind_width = min(18, max(length([(item.kind or "agent", "")]) for item in items))
    for item in sorted(items, key=lambda item: -(item.started or 0)):
        state, color = AGENTS[item.state]
        end: Line = [(f"  {cut(item.model, 24)}" if item.model else "", DIM), (f"  {cell(state, 8)}", color),
                     (cell(agent_time(item, now), 7, right=True), DIM)]
        start: Line = [(f"{cell(item.kind or 'agent', kind_width)}  ", BLUE), (agent_name(item), TEXT)]
        lines.append(ends(start, end, width))
        lines.append(fill([(" " * (kind_width + 2), DIM), (agent_note(item, now), DIM)], width))
    return lines


def own_events(board: Board, key) -> List[Event]:
    """Those the page about this key shows"""
    return [event for event in board.events if key in (event.owner, f"agent:{event.agent}")]


def history(items, seen, width, now) -> List[Line]:
    lines = [[], heading("Events", width)]
    if not items:
        return [*lines, [("None yet", DIM)]]
    return lines + [fill(event_line(event, now, event.key not in seen), width) for event in reversed(items)]
