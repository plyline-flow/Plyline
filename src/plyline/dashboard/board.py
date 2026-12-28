"""What the dashboard shows, put together from the tasks in git, the waits on this machine and Claude Code's agents

Only functions of what they are given: nothing here reads git, a file or the clock. All text is one line without
control characters. It may still hold markup, such as [red], and be of any length: the screen escapes and cuts it.
Keys are for telling things apart, not for showing. Times are seconds since the epoch, durations are seconds."""
import enum
import re
from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Tuple

from .. import wait_state
from ..overview import Base, Delivery, Held, Merge, Overview, Task
from .claude_source import Agent, Snapshot
from .claude_source import State as AgentState
from .transcript import one_line

# How long an agent that ended, or that nobody can tell about, still shows when it belongs to no task
JUST_ENDED = 10 * 60
KEEP_EVENTS = 200
# What the keys of the two kinds of rows begin with
TASK, MERGE = "task:", "merge:"
# A guess from the description, the only thing that tells a reviewer apart. Not "preview"
REVIEW_WORDS = re.compile(r"(?<![a-z])(?:review|audit)|審查|檢視", re.IGNORECASE)
# What plyline wait has the agent report after it ended with NEEDS_APPROVAL
APPROVAL_STATUS = "waiting: approval"
NEEDS_APPROVAL = 10


class Stage(enum.Enum):
    """Where a task is, in the order the tasks are listed"""
    APPROVAL = "approval"
    FAILED = "failed"
    STALLED = "stalled"
    CHECKING = "checking"
    QUEUED = "queued"
    REVIEW = "review"
    CODING = "coding"
    IDLE = "idle"


class Failure(enum.Enum):
    CHECK = "check failed"
    CONFLICT = "conflict"
    TIMEOUT = "timed out"
    REASON = "needs a reason"
    INTERRUPTED = "interrupted"
    OTHER = "failed"


class Step(enum.Enum):
    DONE = "done"
    ACTIVE = "active"
    FAILED = "failed"
    PENDING = "pending"
    NOT_SEEN = "not seen"  # the task is past it, and nothing shows that it happened
    UNKNOWN = "unknown"


Steps = Tuple[Tuple[str, Step], ...]  # code, review, lock, check, base


class LockStatus(enum.Enum):
    FREE = "free"
    HELD = "held"
    UNREADABLE = "unreadable"  # somebody holds it, but not who


class EventKind(enum.Enum):
    AGENT_STARTED = "agent started"
    AGENT_FINISHED = "agent finished"
    SESSION_ENDED = "session ended"
    LOCK_TAKEN = "lock taken"
    WAIT_ENDED = "wait ended"
    MERGED = "merged"
    STALLED = "stalled"


@dataclass(frozen=True)
class Attention:
    """Something only the person can do, in a conversation with an agent: the dashboard changes nothing"""
    key: str  # the key of the task, or of the base whose tasks can be delivered
    branch: Optional[str]  # None when it is about a whole base
    base: str
    title: str
    text: str
    next_step: str


@dataclass(frozen=True)
class LockRow:
    base: str
    status: LockStatus
    holder: Optional[str]  # a branch
    held: Optional[float]  # for how long
    # It stopped renewing the lock. Only maybe: the time it last did comes from its own clock
    maybe_gone: bool
    waiting: Tuple[str, ...]  # branches whose wait on this machine is waiting for it


@dataclass(frozen=True)
class BaseRow:
    name: str
    target: Optional[str]
    delivery: Delivery
    merged: int  # how many tasks are listed as done; only with Delivery.KNOWN are they all undelivered
    more: bool  # whether older ones were left out
    note: str


@dataclass(frozen=True)
class TaskRow:
    key: str
    branch: str
    base: Optional[str]
    title: str
    scope: str
    status: str
    stage: Stage
    since: Optional[float]  # when the stage began, or when the last work was seen if stalled or idle
    note: str  # what goes on, or went wrong, in one line
    failure: Optional[Failure]
    reason: Optional[str]  # why it needs an approval or failed
    log: Optional[str]  # the output of the check that failed
    idle: float
    unsure: bool  # no agent is known to run, but one may
    started: Optional[float]  # when its first agent started
    elapsed: Optional[float]  # since then
    agent: Optional[Agent]  # the one to show in the list
    agents: Tuple[Agent, ...]
    steps: Steps


@dataclass(frozen=True)
class DoneRow:
    key: str
    commit: str
    branch: str
    into: str
    title: str
    time: int  # when it merged
    started: Optional[float]
    elapsed: Optional[float]  # from its first agent to the merge
    agents: Tuple[Agent, ...]
    steps: Steps


@dataclass(frozen=True)
class Event:
    key: str  # the same whenever the same thing is seen again
    time: float
    kind: EventKind
    owner: Optional[str]  # the key of its TaskRow or DoneRow; None for an agent that belongs to neither
    branch: Optional[str]
    agent: Optional[str]  # an agent's id
    text: str


@dataclass(frozen=True)
class Board:
    attention: Tuple[Attention, ...]
    locks: Tuple[LockRow, ...]  # one for each of the bases, then those held on others
    bases: Tuple[BaseRow, ...]
    tasks: Tuple[TaskRow, ...]
    done: Tuple[DoneRow, ...]  # newest first
    done_more: bool
    unmatched: Tuple[Agent, ...]  # agents at work, or just ended, that no task in progress shows
    events: Tuple[Event, ...]  # oldest first
    running: int  # agents that run now
    problem: Optional[str]  # why no agent could be read
    skipped: int  # agent records that couldn't be read
    unread: Tuple[str, ...]  # branches of tasks whose record couldn't be read


def branches(overview: Overview) -> List[str]:
    """The branches to look for agents of: tasks in progress and merged ones that aren't delivered"""
    found = [task.branch for task in overview.tasks] + overview.unread
    return list(dict.fromkeys(found + [merge.branch for base in overview.bases for merge in base.merges]))


def build(overview: Overview, read_at, waits: List[wait_state.State], snapshot: Snapshot, now, stale, turn) -> Board:
    """read_at is when the overview was read; stale and turn are the settings of these names"""
    states = {state.branch: state for state in waits}
    states = {task.branch: states[task.branch] for task in overview.tasks if task.branch in states}
    counted = {branch: state for branch, state in states.items() if _counts(state, overview, read_at)}
    merges = _merges(overview)
    owners = {agent.id: _owner(agent, overview.tasks, merges) for agent in snapshot.agents}
    owned: Dict[Optional[str], List[Agent]] = {}
    for agent in snapshot.agents:
        owned.setdefault(owners[agent.id], []).append(agent)

    locks = {held.base: held for held in overview.locks}
    for task in overview.tasks:
        state = counted.get(task.branch)
        # The remote is read less often than the state files. Of several checks only the newest can have the lock
        if (task.base and state and state.running and state.phase == wait_state.CHECKING
                and (task.base not in locks or _from_state(locks[task.base], state))):
            locks[task.base] = Held(task.base, task.branch, state.since, None)

    rows = [_task_row(task, counted.get(task.branch), locks.get(task.base), owned.get(_task_key(task.branch), []),
                      snapshot.problem, now, stale) for task in overview.tasks]
    rows.sort(key=_place)
    done = [_done_row(merge, owned.get(_merge_key(merge), [])) for merge in merges]
    used = {task.base for task in overview.tasks} | set(locks)
    shown = [base for base in overview.bases if base.delivery is not Delivery.NO_BASE or base.name in used]
    unmatched = [agent for agent in snapshot.agents if _is_unmatched(agent, owners[agent.id], overview.tasks, now)]
    visible = [agent for agent in snapshot.agents if owners[agent.id] or agent in unmatched]
    events = [*(event for agent in visible for event in _agent_events(agent, owners[agent.id])),
              *_lock_events(overview), *(_wait_event(state) for state in states.values()
                                         if not state.running and state.code != 0),
              *(_merge_event(merge) for merge in merges),
              *(_stalled_event(row, stale) for row in rows if row.stage is Stage.STALLED)]
    return Board(
        attention=(*(_approval(row) for row in rows if row.stage is Stage.APPROVAL),
                   *(_delivery(base) for base in shown if _can_be_delivered(base, overview))),
        locks=tuple(_lock_row(name, locks.get(name), overview.tasks, counted, now, turn)
                    for name in dict.fromkeys([*(base.name for base in shown), *locks])),
        bases=tuple(BaseRow(one_line(base.name), _clean(base.target), base.delivery, len(base.merges), base.more,
                            _base_note(base)) for base in shown),
        tasks=tuple(rows), done=tuple(done), done_more=any(base.more for base in shown),
        unmatched=tuple(unmatched), events=merge_events((), events, keep=len(events)),
        running=sum(agent.state is AgentState.RUNNING and not agent.elsewhere for agent in snapshot.agents),
        problem=_clean(snapshot.problem), skipped=snapshot.skipped,
        unread=tuple(one_line(branch) for branch in overview.unread))


def merge_events(old, new, keep=KEEP_EVENTS) -> Tuple[Event, ...]:
    """The events of two reads without repeats, oldest first, and of those the newest `keep`. Events that are no
    longer seen, such as a failure that a new commit cleared, stay; once the task merged they go with the merge"""
    events = {event.key: event for event in (*old, *new)}
    merged: Dict[Optional[str], List[Event]] = {}
    for event in events.values():
        if event.kind is EventKind.MERGED:
            merged.setdefault(event.branch, []).append(event)
    for event in list(events.values()):
        after = [merge for merge in merged.get(event.branch, ()) if merge.time >= event.time]
        if after and event.owner and event.owner.startswith(TASK):
            events[event.key] = replace(event, owner=min(after, key=lambda merge: merge.time).owner)
    ordered = sorted(events.values(), key=lambda event: (event.time, event.key))
    return tuple(ordered[max(0, len(ordered) - keep):])


def duration(seconds) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes = seconds // 60
    return f"{minutes}m" if minutes < 60 else f"{minutes // 60}h{minutes % 60:02d}m"


def _task_key(branch):
    return f"{TASK}{branch}"


def _merge_key(merge: Merge):
    return f"{MERGE}{merge.commit}"


def _clean(text):
    return None if text is None else one_line(text)


def _counts(state: wait_state.State, overview: Overview, read_at):
    """Whether the state is about the task as it is now. A new commit makes how the last wait ended old news, unless
    the wait ended after the remote was read and knows the newer commit itself"""
    head = next(task.head for task in overview.tasks if task.branch == state.branch)
    return state.running or state.head in (None, head) or state.since > read_at


def _from_state(held: Held, state: wait_state.State):
    """Whether this check's state tells more than the lock: nobody could read that, or it is of an older check"""
    if held.holder is None:
        return True
    return held.renewed is None and held.acquired is not None and state.since > held.acquired


def _merges(overview: Overview) -> List[Merge]:
    """Newest first, each once: bases can grow out of each other"""
    found = {merge.commit: merge for base in overview.bases for merge in base.merges}
    return sorted(found.values(), key=lambda merge: -merge.time)


def _owner(agent: Agent, tasks: List[Task], merges: List[Merge]) -> Optional[str]:
    """The key of the task or merge the agent worked for. A branch name can be used again, so what started before a
    merge goes with that merge"""
    if agent.branch is None:
        return None
    began = agent.last_active if agent.started is None else agent.started
    later = [merge for merge in merges if merge.branch == agent.branch and began is not None and began <= merge.time]
    if later:
        return _merge_key(min(later, key=lambda merge: merge.time))
    return _task_key(agent.branch) if any(task.branch == agent.branch for task in tasks) else None


def _is_unmatched(agent: Agent, owner, tasks: List[Task], now):
    if agent.elsewhere or any(owner == _task_key(task.branch) for task in tasks):
        return False
    recent = agent.last_active is not None and now - agent.last_active <= JUST_ENDED
    # One that belongs to a merge shows there once it ended, but nothing there tells that it still runs
    return agent.state is AgentState.RUNNING or (recent and (owner is None or agent.state is AgentState.UNKNOWN))


def _reviews(agent: Agent):
    return bool(REVIEW_WORDS.search(agent.description))


def _first_start(agents: List[Agent]):
    return min((agent.started for agent in agents if agent.started is not None), default=None)


def _newest(agents: List[Agent]) -> Optional[Agent]:
    return max(agents, key=lambda agent: (agent.last_active or 0, agent.id), default=None)


def _awaits_approval(task: Task, state: Optional[wait_state.State]):
    approved = task.approval.time if task.approval else None
    if state:
        return not state.running and state.code == NEEDS_APPROVAL and (approved is None or approved < state.since)
    return task.status.strip() == APPROVAL_STATUS and (approved is None or approved <= task.recorded)


# How a wait's exit codes read, and the step that didn't get through. A conflict comes up when the check would begin
FAILURES = {2: (Failure.CHECK, "check"), 4: (Failure.TIMEOUT, "lock"), 5: (Failure.CONFLICT, "check"),
            11: (Failure.REASON, "lock")}


def _failure(state: Optional[wait_state.State]):
    """(what kind, why, the step it failed at if that can be told), all None when the wait didn't fail"""
    if state is None or state.running or state.code in (0, NEEDS_APPROVAL):
        return None, None, None
    if state.phase != wait_state.ENDED:
        checking = state.phase == wait_state.CHECKING
        doing = "the check ran" if checking else "it waited for the lock"
        return Failure.INTERRUPTED, f"plyline wait was killed while {doing}", "check" if checking else "lock"
    stopped = state.code is not None and state.code > 128
    kind, step = FAILURES.get(state.code, (Failure.INTERRUPTED if stopped else Failure.OTHER, None))
    return kind, one_line(state.reason) or f"plyline wait ended with {state.code}", step


def _task_row(task: Task, state, held: Optional[Held], agents: List[Agent], problem, now, stale) -> TaskRow:
    at_work = [agent for agent in agents if agent.state is AgentState.RUNNING]
    reviewers = [agent for agent in at_work if _reviews(agent)]
    active = max([task.changed, *(agent.last_active for agent in agents if agent.last_active is not None)])
    failure = reason = failed_at = log = None
    since: Optional[float] = active
    if _awaits_approval(task, state):
        stage, since = Stage.APPROVAL, state.since if state else task.recorded
        reason = one_line(state.reason) if state else None
        reason = reason or "a person has to approve its changes"
    elif _failure(state)[0]:
        failure, reason, failed_at = _failure(state)
        stage, since, log = Stage.FAILED, state.since, _clean(state.log)
    elif held and held.holder == task.branch:
        stage, since = Stage.CHECKING, held.acquired
    elif state and state.running:
        # Also when the file says it checks but git says another task has the lock: it is that one's until git moves
        stage, since = Stage.QUEUED, state.since
    elif now - active > stale:
        stage = Stage.STALLED
    elif at_work:
        stage = Stage.REVIEW if reviewers else Stage.CODING
        since = _first_start(reviewers or at_work)
    else:
        stage = Stage.IDLE
    lead = _newest((reviewers if stage is Stage.REVIEW else at_work) or agents)
    unsure = not at_work and (problem is not None or any(agent.state is AgentState.UNKNOWN for agent in agents))
    idle = max(0, now - active)
    started = _first_start(agents)
    return TaskRow(
        key=_task_key(task.branch), branch=one_line(task.branch), base=_clean(task.base), title=one_line(task.title),
        scope=one_line(task.scope), status=one_line(task.status), stage=stage, since=since,
        note=_note(stage, reason, held, lead if at_work else None, idle, since, now, unsure, problem),
        failure=failure, reason=reason, log=log, idle=idle, unsure=unsure, started=started,
        elapsed=None if started is None else max(0, now - started), agent=lead, agents=tuple(agents),
        steps=_steps(stage, failed_at, agents, problem is None))


def _note(stage, reason, held, worker, idle, since, now, unsure, problem):
    action = worker.action if worker else ""
    if stage is Stage.APPROVAL:
        return reason
    if stage is Stage.FAILED:
        return f"{reason}; now: {action}" if action else reason
    if stage is Stage.CHECKING:
        return "checking" if since is None else f"checking for {duration(now - since)}"
    if stage is Stage.QUEUED:
        return f"waiting for {one_line(held.holder)}" if held and held.holder else "waiting for the lock"
    if stage in (Stage.REVIEW, Stage.CODING):
        return action
    said = f"no activity for {duration(idle)}" if stage is Stage.STALLED else f"idle for {duration(idle)}"
    if unsure:
        said += "; can't read its agents" if problem else "; can't tell whether its agent still runs"
    return said


def _place(row: TaskRow):
    # Without agents no time stays put, as the record's moves with each status, so those go last, by name
    return list(Stage).index(row.stage), row.started is None, row.started or 0, row.key


def _review_step(agents: List[Agent], past, readable):
    states = {agent.state for agent in agents if _reviews(agent)}
    if AgentState.RUNNING in states:
        return Step.ACTIVE
    if AgentState.FINISHED in states:
        return Step.DONE
    if states:
        return Step.UNKNOWN
    if past:
        return Step.NOT_SEEN
    return Step.PENDING if readable else Step.UNKNOWN


def _steps(stage, failed_at, agents: List[Agent], readable) -> Steps:
    waited = stage in (Stage.APPROVAL, Stage.CHECKING, Stage.QUEUED)
    past = waited or stage is Stage.FAILED
    coding = any(agent.state is AgentState.RUNNING and not _reviews(agent) for agent in agents)
    # An agent runs plyline wait itself, so while that goes on a running one doesn't mean it codes. One that ended
    # without a wait may have finished or may have a question
    code = (Step.ACTIVE if coding and not waited else
            Step.DONE if past or any(map(_reviews, agents)) else Step.UNKNOWN)
    lock = check = Step.PENDING
    if stage is Stage.QUEUED:
        lock = Step.ACTIVE
    elif stage is Stage.CHECKING:
        lock, check = Step.DONE, Step.ACTIVE
    elif stage is Stage.FAILED:
        lock, check = {"lock": (Step.FAILED, Step.PENDING), "check": (Step.DONE, Step.FAILED),
                       None: (Step.UNKNOWN, Step.UNKNOWN)}[failed_at]
    return (("code", code), ("review", _review_step(agents, past, readable)), ("lock", lock), ("check", check),
            ("base", Step.PENDING))


def _done_row(merge: Merge, agents: List[Agent]) -> DoneRow:
    started = _first_start(agents)
    return DoneRow(_merge_key(merge), merge.commit, one_line(merge.branch), one_line(merge.into), one_line(merge.title),
                   merge.time, started, None if started is None else max(0, merge.time - started), tuple(agents),
                   (("code", Step.DONE), ("review", _review_step(agents, True, True)), ("lock", Step.DONE),
                    ("check", Step.DONE), ("base", Step.DONE)))


def _lock_row(name, held: Optional[Held], tasks: List[Task], states, now, turn) -> LockRow:
    waiting = tuple(one_line(task.branch) for task in tasks if task.base == name and task.branch in states
                    and states[task.branch].running and not (held and held.holder == task.branch))
    if held is None:
        return LockRow(one_line(name), LockStatus.FREE, None, None, False, waiting)
    if held.holder is None:
        return LockRow(one_line(name), LockStatus.UNREADABLE, None, None, False, waiting)
    return LockRow(one_line(name), LockStatus.HELD, one_line(held.holder),
                   None if held.acquired is None else max(0, now - held.acquired),
                   held.renewed is not None and now - held.renewed > turn, waiting)


def _count(base: Base):
    count = len(base.merges)
    return f"{'at least ' if base.more else ''}{count} task{'' if count == 1 else 's'}"


def _base_note(base: Base):
    name, target = one_line(base.name), _clean(base.target)
    if base.delivery is Delivery.KNOWN:
        return f"{_count(base)} not in {target} yet" if base.merges else f"nothing to deliver to {target}"
    return {
        Delivery.NO_BASE: f"{name} doesn't exist on the remote",
        Delivery.UNKNOWN_TARGET: "can't tell where this is delivered to; name the branch with --into",
        Delivery.NO_TARGET: f"{target} doesn't exist on the remote; name another branch with --into",
        Delivery.IS_TARGET: "tasks merge straight into the target; name another branch with --into",
        Delivery.UNREAD: "can't read its commits right now",
    }[base.delivery]


def _can_be_delivered(base: Base, overview: Overview):
    # A task whose base nobody can tell may be one of this base
    busy = overview.unread or any(task.base in (None, base.name) for task in overview.tasks)
    return base.delivery is Delivery.KNOWN and bool(base.merges) and not busy


def _approval(row: TaskRow) -> Attention:
    return Attention(row.key, row.branch, row.base or "?", row.title, row.reason or "",
                     "Approve or reject it in the conversation with your agent")


def _delivery(base: Base) -> Attention:
    name, target = one_line(base.name), _clean(base.target)
    return Attention(f"base:{base.name}", None, name, f"{name} is ready for you",
                     f"{_count(base)} merged into {name}, not in {target} yet",
                     f"Try them, then ask your agent in the conversation to deliver {name} to {target}")


def _agent_events(agent: Agent, owner):
    branch, what = _clean(agent.branch), agent.description or agent.kind or agent.id
    if agent.started is not None:
        yield Event(f"start:{agent.id}", agent.started, EventKind.AGENT_STARTED, owner, branch, agent.id,
                    f"agent started: {what}")
    ends = {AgentState.FINISHED: (EventKind.AGENT_FINISHED, "agent finished"),
            AgentState.SESSION_GONE: (EventKind.SESSION_ENDED, "agent cut off, its session ended")}
    if agent.state in ends and agent.last_active is not None:
        kind, said = ends[agent.state]
        # With the time, as a message can wake an agent that finished, and then it finishes again
        yield Event(f"end:{agent.id}:{agent.last_active}", agent.last_active, kind, owner, branch, agent.id,
                    f"{said}: {what}")


def _lock_events(overview: Overview):
    """From git alone: the state file has another time for the same thing, which would make it two events"""
    tasks = {task.branch for task in overview.tasks}
    for held in overview.locks:
        if held.holder is not None and held.acquired is not None:
            yield Event(f"lock:{held.base}:{held.holder}:{held.acquired}", held.acquired, EventKind.LOCK_TAKEN,
                        _task_key(held.holder) if held.holder in tasks else None, one_line(held.holder), None,
                        f"got the lock on {one_line(held.base)}")


def _wait_event(state: wait_state.State) -> Event:
    """A killed wait has the time its last phase began, since nobody saw when it was killed"""
    _, reason, _ = _failure(state)
    reason = reason or one_line(state.reason) or "needs an approval"
    return Event(f"wait:{state.branch}:{state.phase}:{state.since}", state.since, EventKind.WAIT_ENDED,
                 _task_key(state.branch), one_line(state.branch), None, f"wait ended: {reason}")


def _merge_event(merge: Merge) -> Event:
    return Event(_merge_key(merge), merge.time, EventKind.MERGED, _merge_key(merge), one_line(merge.branch), None,
                 f"merged into {one_line(merge.into)}")


def _stalled_event(row: TaskRow, stale) -> Event:
    return Event(f"stalled:{row.key}:{row.since}", (row.since or 0) + stale, EventKind.STALLED, row.key, row.branch,
                 None, f"no activity for {duration(stale)}")
