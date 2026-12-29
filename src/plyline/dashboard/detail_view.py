"""The page about one task or agent. It has no frame around it, so that a path can be copied as it stands"""
from typing import List, Optional, Sequence, Union

from ..wait_status import duration
from .board import Board, DoneRow, Event, Stage, Step, Steps, TaskRow
from .claude_source import Agent
from .drawing import DIM, FRAME, GOLD, TEXT, Line, bold, cell, cut, ends, fill, length, wrap
from .quest_view import squares
from .words import (AGENTS, MERGED, STAGES, STEPS, Marks, agent_key, agent_name, agent_note, agent_time, block, clock,
                    event_line, link, name, step_style, worker)

LABEL_WIDTH = 10
ARROW = " -> "

Item = Union[TaskRow, DoneRow, Agent]
Part = List[Line]  # what belongs together: at any width a page has the same parts, though not as many lines
# How many parts of a task's page say what it is about, before what it asks for
ABOUT = 3


def find(board: Board, key) -> Optional[Item]:
    for row in (*board.tasks, *board.done):
        if row.key == key:
            return row
    return next((agent for agent in board.unmatched if agent_key(agent) == key), None)


def draw(board: Board, key, seen, width, now, marks: Marks, approval: Sequence[Part] = ()) -> List[Part]:
    """All of it, however long: the screen scrolls it. approval is what the task asks the person to approve"""
    width -= 2
    item = find(board, key)
    if isinstance(item, TaskRow):
        parts = task(item, board, seen, width, now, marks)
    elif isinstance(item, DoneRow):
        parts = done(item, board, seen, width, now)
    elif item is not None:
        parts = agent(item, board, seen, width, now)
    else:
        parts = [[[("This isn't listed any more", bold(TEXT))], [],
                  [("The task was dropped or delivered, or the agent ended a while ago.", DIM)]]]
    parts = [[[(" ", TEXT), *line] for line in part] for part in parts]
    return [*parts[:ABOUT], *approval, *parts[ABOUT:]]


def task(row: TaskRow, board: Board, seen, width, now, marks: Marks) -> List[Part]:
    color = STAGES[row.stage]
    parts = [title(link(name(row)), TEXT, row.stage.value, color, width),
             about(row.branch, None if row.agent is None else worker(row, board.problem), row.elapsed, width),
             note(row, marks, width),
             [[], *flow(row.steps, base_name(row.base), width), []]]
    if row.reason:
        parts.append(fact("Reason", row.reason, width, color))
    if row.log:
        parts.append(fact("Log", row.log, width))
    parts.append(fact("Branch", row.branch, width))
    parts.append(fact("Base", row.base or "not known", width))
    parts.append(fact("Commit", row.head or "none: the branch is gone from the remote", width))
    parts.append(fact("Status", row.status or "none given", width))
    parts.append(fact("Scope", row.scope or "none given", width))
    if row.elapsed is not None:
        parts.append(fact("Elapsed", f"{duration(row.elapsed)} since the first agent started", width))
    if row.unsure:
        parts.append(fact("Agent", "can't tell whether one still runs", width))
    return [*parts, *agents(row.agents, board.problem, width, now),
            *history(board, row.key, seen, width, now, name(row))]


def done(row: DoneRow, board: Board, seen, width, now) -> List[Part]:
    last = max(row.agents, key=lambda agent: agent.last_active or 0, default=None)
    parts = [title(link(name(row)), MERGED, "done", MERGED, width),
             about(row.branch, last and (last.kind or "agent"), row.elapsed, width)]
    unchecked = any(step is Step.SKIPPED for _, step in row.steps)
    parts.append([[(f"Merged into {row.into}{' without a check' if unchecked else ''}",
                    TEXT if unchecked else DIM)]])
    parts.append([[], *flow(row.steps, base_name(row.into), width), []])
    parts.append(fact("Branch", row.branch, width))
    parts.append(fact("Base", row.into, width))
    parts.append(fact("Commit", row.commit, width))
    # Git has the time the check began, and none of when the merge landed
    at = clock(row.time, now, about=True).replace("~", " ~")
    parts.append(fact("Merged", f"~{duration(now - row.time)} ago,{at}", width))
    if row.elapsed is not None:
        parts.append(fact("Took", f"~{duration(row.elapsed)} from the first agent on", width))
    return [*parts, *agents(row.agents, board.problem, width, now),
            *history(board, row.key, seen, width, now, name(row))]


def agent(item: Agent, board: Board, seen, width, now) -> List[Part]:
    state, color = AGENTS[item.state]
    parts = [title(agent_name(item), TEXT, state, color, width),
             [[("An agent that belongs to no task in progress", DIM)], []]]
    parts.append(fact("Kind", item.kind or "not known", width))
    parts.append(fact("Model", item.model or "not known", width))
    parts.append(fact("Branch", item.branch or "not known", width))
    parts.append(fact("Last", agent_note(item, now) or "nothing yet", width))
    if item.started is not None:
        parts.append(fact("Started", f"{duration(now - item.started)} ago; worked {agent_time(item, now)}", width))
    return parts + history(board, agent_key(item), seen, width, now)


def title(text, color, state, state_color, width) -> List[Line]:
    return [ends([(text, bold(color))], [block(state, state_color)], width)]


def about(branch, agent_kind, elapsed, width) -> List[Line]:
    """Where, who and for how long, for whoever only wants to know what this is"""
    known = [branch, agent_kind, None if elapsed is None else duration(elapsed)]
    return [[(line, TEXT)] for line in wrap("   ".join(filter(None, known)), width)]


def note(row: TaskRow, marks: Marks, width) -> Part:
    """With the squares of the main page where the changes to approve push the boxes of the steps out of view"""
    steps: Line = [*squares(row, marks), ("  ", TEXT)] if row.stage is Stage.APPROVAL else []
    lines = wrap(row.note, width - length(steps))
    return [[*(steps if at == 0 else [(" " * length(steps), TEXT)]), (line, DIM)] for at, line in enumerate(lines)]


def fact(label, text, width, style=TEXT) -> List[Line]:
    first, *others = wrap(text, width - LABEL_WIDTH)
    return [[(cell(label, LABEL_WIDTH), DIM), (first, style)],
            *([(" " * LABEL_WIDTH, DIM), (line, style)] for line in others)]


def heading(text, width, right="", color=TEXT) -> Line:
    end: Line = [(f" {right} ", DIM), ("═", FRAME)] if right else []
    start: Line = [("═ ", FRAME), (f"{text} ", bold(color))]
    return [*start, ("═" * (width - length([*start, *end])), FRAME), *end]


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
        return flow_in_words(list(zip([*labels[:-1], base], states, STEPS)), width)
    lines: List[Line] = [[], [], [], []]
    for at, (label, state, own) in enumerate(zip(labels, states, STEPS)):
        room = max(length([(label, "")]), len(state.value))
        style = step_style(state, own)
        edge = style if state in (Step.ACTIVE, Step.FAILED, Step.DONE) else FRAME
        gap = " " * len(ARROW) if at else ""
        lines[0] += [(gap, TEXT), (f"╭{'─' * (room + 2)}╮", edge)]
        lines[1] += [(ARROW if at else "", DIM), ("│ ", edge),
                     (cell(label, room), style), (" │", edge)]
        lines[2] += [(gap, TEXT), ("│ ", edge), (cell(state.value, room), style), (" │", edge)]
        lines[3] += [(gap, TEXT), (f"╰{'─' * (room + 2)}╯", edge)]
    return lines


def flow_in_words(steps, width) -> List[Line]:
    """The steps where there isn't room for boxes"""
    lines: List[Line] = [[]]
    for label, state, own in steps:
        first, *others = wrap(f"{label}: {state.value}", width - len(ARROW))
        if lines[-1] and length([*lines[-1], (first, "")]) + 2 * len(ARROW) > width:
            lines[-1].append((ARROW, DIM))
            lines.append([])
        elif lines[-1]:
            lines[-1].append((ARROW, DIM))
        lines[-1].append((first, step_style(state, own)))
        lines += [[(text, step_style(state, own))] for text in others]
    return lines


def agents(items: Sequence[Agent], problem, width, now) -> List[Part]:
    parts = [[[], heading(f"Agents {len(items)}", width, "worked" if items else "")]]
    if not items:
        return [*parts, [[(f"Can't read them: {problem}" if problem else "None seen on this machine",
                           GOLD if problem else DIM)]]]
    kind_width = min(18, max(length([(item.kind or "agent", "")]) for item in items))
    for item in sorted(items, key=lambda item: -(item.started or 0)):
        state, color = AGENTS[item.state]
        end: Line = [(f"  {cut(item.model, 24)}" if item.model else "", DIM), (f"  {cell(state, 8)}", color),
                     (cell(agent_time(item, now), 7, right=True), DIM)]
        start: Line = [(f"{cell(item.kind or 'agent', kind_width)}  ", TEXT), (agent_name(item), TEXT)]
        parts.append([ends(start, end, width),
                      fill([(" " * (kind_width + 2), DIM), (agent_note(item, now), DIM)], width)])
    return parts


def own_events(board: Board, key) -> List[Event]:
    """Those the page about this key shows"""
    return [event for event in board.events if key in (event.owner, f"agent:{event.agent}")]


def history(board: Board, key, seen, width, now, called="") -> List[Part]:
    parts = [[[], heading("Events", width)]]
    items = own_events(board, key)
    if not items:
        return [*parts, [[("None yet", DIM)]]]
    several = len(board.bases) > 1
    return parts + [[event_line(event, now, event.key not in seen, width, called, several, own_page=True)]
                    for event in reversed(items)]
