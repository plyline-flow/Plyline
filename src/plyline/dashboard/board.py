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
# How long after its last action an agent nobody can tell about counts as at work. On Windows that is every agent
# that hasn't finished
PROBABLY_RUNS = 2 * 60
# How long an agent may take over one action before the note says so
QUIET = 60
KEEP_EVENTS = 200
# What the keys of the two kinds of rows begin with
TASK, MERGE = "task:", "merge:"
# A guess from the description, the only thing that tells a reviewer apart. Not "preview"
REVIEW_WORDS = re.compile(r"(?<![a-z])(?:review|audit)|審查|檢視", re.IGNORECASE)
# What plyline wait has the agent report after it ended with NEEDS_APPROVAL; agents add to it and vary the case
APPROVAL_STATUS = "waiting: approval"
# The status plyline start gives a task, which says nothing the stage doesn't
FIRST_STATUS = "started"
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
    SKIPPED = "skipped"
    UNKNOWN = "unknown"


Steps = Tuple[Tuple[str, Step], ...]  # code, review, lock, check, base


class LockStatus(enum.Enum):
    FREE = "free"
    HELD = "held"
    UNREADABLE = "unreadable"  # somebody holds it, but not who


class EventKind(enum.Enum):
    AGENT_STARTED = "agent started"
    AGENT_FINISHED = "agent finished"
    AGENT_STOPPED = "agent stopped"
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
    # It had stopped renewing the lock when git was read. Only maybe: the time it last did comes from its own clock
    maybe_gone: bool
    # Branches whose wait on this machine is waiting for it. The holder is among them when its earlier wait was killed
    # and the lock that one left has yet to expire
    waiting: Tuple[str, ...]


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
    status: str  # what the agent last said with plyline status
    head: Optional[str]  # the branch's commit; None when it is gone from the remote
    stage: Stage
    since: Optional[float]  # when the stage began, or when the last work was seen if stalled or idle
    note: str  # what goes on, or went wrong, in one line; what matters most comes first, as the end may be cut
    failure: Optional[Failure]
    reason: Optional[str]  # why it needs an approval or failed
    log: Optional[str]  # the output of the check that failed
    idle: float
    unsure: bool  # no agent is known to run, but one may; the stage counts it as at work if it just did something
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
    time: int  # when the check of the merge began; it landed when that ended, which git doesn't record
    started: Optional[float]
    elapsed: Optional[float]  # from its first agent to when the check began
    agents: Tuple[Agent, ...]
    steps: Steps


@dataclass(frozen=True)
class Event:
    key: str  # the same whenever the same thing is seen again
    time: float  # of a merge, when its check began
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
    running: int  # agents that run now, or probably do
    problem: Optional[str]  # why no agent could be read
    skipped: int  # agent records that couldn't be read
    unread: Tuple[str, ...]  # branches of tasks whose record couldn't be read


def branches(overview: Overview) -> List[str]:
    """The branches to look for agents of: tasks in progress and merged ones that aren't delivered"""
    found = [task.branch for task in overview.tasks] + overview.unread
    return list(dict.fromkeys(found + [merge.branch for base in overview.bases for merge in base.merges]))


def build(overview: Overview, read_at, waits: List[wait_state.State], snapshot: Snapshot, now, stale, turn) -> Board:
    """read_at is the time just before the overview was read, so that anything later may be missing from it; stale and
    turn are the settings of these names"""
    states = {state.branch: state for state in waits}
    merges = _merges(overview)
    owners = {agent.id: _owner(agent, overview, merges) for agent in snapshot.agents}
    owned: Dict[Optional[str], List[Agent]] = {}
    for agent in snapshot.agents:
        owned.setdefault(owners[agent.id], []).append(agent)

    locks = _locks(overview, states, read_at)
    queued = [task for task in overview.tasks if _is_queued(task, states.get(task.branch), locks.get(task.base))]
    rows = [_task_row(task, states.get(task.branch), locks.get(task.base), owned.get(_task_key(task.branch), []),
                      [other for other in queued if other.base == task.base], snapshot.problem, read_at, now, stale)
            for task in overview.tasks]
    rows.sort(key=_place)
    done = [_done_row(merge, owned.get(_merge_key(merge), []), now) for merge in merges]
    used = {task.base for task in overview.tasks} | set(locks)
    shown = [base for base in overview.bases if base.delivery is not Delivery.NO_BASE or base.name in used]
    unmatched = [agent for agent in snapshot.agents if _is_unmatched(agent, owners[agent.id], overview.tasks, now)]
    visible = [agent for agent in snapshot.agents if owners[agent.id] or agent in unmatched]
    ended = [states[task.branch] for task in overview.tasks
             if task.branch in states and not states[task.branch].running]
    events = [*(event for agent in visible for event in _agent_events(agent, owners[agent.id])),
              *_lock_events(overview), *map(_wait_event, ended), *map(_merge_event, merges),
              *(_stalled_event(row, stale) for row in rows if row.stage is Stage.STALLED)]
    return Board(
        attention=(*(_approval(row.key, row.branch, row.base, row.title, row.reason) for row in rows
                     if row.stage is Stage.APPROVAL),
                   *_unread_approvals(overview, states, locks, read_at),
                   *(_delivery(base) for base in shown if _can_be_delivered(base, overview))),
        locks=tuple(_lock_row(name, locks.get(name), queued, read_at, now, turn)
                    for name in dict.fromkeys([*(base.name for base in shown), *locks])),
        bases=tuple(BaseRow(one_line(base.name), _clean(base.target), base.delivery, len(base.merges), base.more,
                            _base_note(base)) for base in shown),
        tasks=tuple(rows), done=tuple(done), done_more=any(base.more for base in shown),
        unmatched=tuple(unmatched), events=merge_events((), events, keep=len(events)),
        running=sum(_works(agent, now) and not agent.elsewhere for agent in snapshot.agents),
        problem=_clean(snapshot.problem), skipped=snapshot.skipped,
        unread=tuple(one_line(branch) for branch in overview.unread))


def merge_events(old, new, keep=KEEP_EVENTS) -> Tuple[Event, ...]:
    """The events of two reads without repeats, oldest first, and of those the newest `keep`. Events that are no
    longer seen, such as a failure that a new commit cleared, stay; once the task merged they go with the merge"""
    events = {event.key: event for event in (*old, *new)}
    merged: Dict[Optional[str], List[Event]] = {}
    owners: Dict[str, Optional[str]] = {}
    first: Dict[str, float] = {}
    for event in (*old, *new):
        if event.kind is EventKind.MERGED:
            merged.setdefault(event.branch, []).append(event)
        if event.agent:
            owners[event.agent] = event.owner
            first[event.agent] = min(event.time, first.get(event.agent, event.time))
    for key, event in events.items():
        # All of an agent's events stay together, also those from during the check, which are later than the merge
        owner, at = (owners[event.agent], first[event.agent]) if event.agent else (event.owner, event.time)
        after = [merge for merge in merged.get(event.branch, ()) if merge.time >= at]
        if after and owner and owner.startswith(TASK):
            owner = min(after, key=lambda merge: merge.time).owner
        events[key] = replace(event, owner=owner)
    ordered = sorted(events.values(), key=lambda event: (event.time, event.key))
    return tuple(ordered[max(0, len(ordered) - keep):])


def duration(seconds) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes, hours = seconds // 60, seconds // 3600
    if hours >= 48:
        return f"{hours // 24}d"
    return f"{minutes}m" if minutes < 60 else f"{hours}h{minutes % 60:02d}m"


def _task_key(branch):
    return f"{TASK}{branch}"


def _merge_key(merge: Merge):
    return f"{MERGE}{merge.commit}"


def _clean(text):
    return None if text is None else one_line(text)


def _locks(overview: Overview, states, read_at) -> Dict[str, Held]:
    """The locks in git, or this machine's checks where those know better: git showed no lock, or none it could read,
    or the check began after git was read. Of several checks only the newest can have the lock"""
    locks = {held.base: held for held in overview.locks}
    told = {held.base for held in overview.locks if held.holder is not None}
    checks = [(states[task.branch], task) for task in overview.tasks if task.base and task.branch in states]
    for state, task in sorted(checks, key=lambda check: check[0].since):
        if (state.running and state.phase == wait_state.CHECKING
                and (task.base not in told or state.since > read_at)):
            locks[task.base] = Held(task.base, task.branch, state.since, None)
    return locks


def _merges(overview: Overview) -> List[Merge]:
    """Newest first, each once: bases can grow out of each other"""
    found = {merge.commit: merge for base in overview.bases for merge in base.merges}
    return sorted(found.values(), key=lambda merge: -merge.time)


def _owner(agent: Agent, overview: Overview, merges: List[Merge]) -> Optional[str]:
    """The key of the task or merge the agent worked for. A branch name can be used again, so what started before a
    merge goes with that merge. What started later goes with the task there now or, without one, with the last merge"""
    own = [merge for merge in merges if merge.branch == agent.branch]
    later = [merge for merge in own if _began_by(agent, merge.time)]
    if later:
        return _merge_key(min(later, key=lambda merge: merge.time))
    if any(task.branch == agent.branch for task in overview.tasks):
        return _task_key(agent.branch)
    # A task whose record can't be read is there too, but has no row
    return _merge_key(own[0]) if own and agent.branch not in overview.unread else None


def _began_by(agent: Agent, time):
    began = agent.last_active if agent.started is None else agent.started
    return began is not None and began <= time


def _works(agent: Agent, now):
    return agent.state is AgentState.RUNNING or (agent.state is AgentState.UNKNOWN and agent.last_active is not None
                                                 and now - agent.last_active <= PROBABLY_RUNS)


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


def _is_queued(task: Task, state: Optional[wait_state.State], held: Optional[Held]):
    if state is None or not state.running:
        return False
    if held is None or held.holder != task.branch:
        # Also when the file says it checks but git says another task has the lock: it lost that
        return True
    # A lock older than the wait is the one a killed wait of the same task left
    return state.phase == wait_state.WAITING and held.acquired is not None and state.since > held.acquired


def _locked_since(branch, held: Optional[Held], time):
    """Whether the branch got the lock at that time or later, so that what was known about it before is over. Only the
    lock tells when another machine waits, or a plyline that writes no state"""
    return bool(held and held.holder == branch and held.acquired is not None and held.acquired >= time)


def _is_over(state: wait_state.State, held: Optional[Held], read_at):
    """Whether the task got the lock again after the wait ended"""
    # The lock's time is in whole seconds. One from the second the wait ended in is a new one, as a wait that ends
    # gives its own back, unless it was killed or git was read before that
    gave_back = state.phase == wait_state.ENDED and state.since <= read_at
    return _locked_since(state.branch, held, int(state.since) if gave_back else state.since)


def _asked(task: Task, state: Optional[wait_state.State], held: Optional[Held], read_at):
    """(since when the task waits for a person's approval, or None, and whether it got one). A new commit doesn't
    end that: only an approval, another wait or a check does"""
    approved = task.approval.time if task.approval else None
    ended = state is not None and state.code == NEEDS_APPROVAL and not state.running
    # Agents also ask after a wait that ended for another reason. The record's time is in whole seconds
    said = (task.status.strip().lower().startswith(APPROVAL_STATUS)
            and (state is None or (not state.running and task.recorded >= int(state.since))))
    if said and not _locked_since(task.branch, held, task.recorded):
        got = approved is not None and approved > task.recorded
        since = state.since if ended else task.recorded
    elif ended and not _is_over(state, held, read_at):
        # The approval's time is in whole seconds too
        got = approved is not None and approved >= int(state.since)
        since = state.since
    else:
        return None, False
    return (None, True) if got else (since, False)


# How a wait's exit codes read, and the step that didn't get through. A conflict comes up when the check would begin
FAILURES = {2: (Failure.CHECK, "check"), 4: (Failure.TIMEOUT, "lock"), 5: (Failure.CONFLICT, "check"),
            11: (Failure.REASON, "lock")}


def _failure(state: wait_state.State):
    """(what kind, why, the step it failed at if that can be told) of a wait that ended without merging"""
    if state.phase != wait_state.ENDED:
        checking = state.phase == wait_state.CHECKING
        doing = "during the check" if checking else "while waiting for the lock"
        return Failure.INTERRUPTED, f"plyline wait was killed {doing}", "check" if checking else "lock"
    stopped = state.code is not None and state.code > 128
    kind, step = FAILURES.get(state.code, (Failure.INTERRUPTED if stopped else Failure.OTHER, None))
    return kind, one_line(state.reason) or f"plyline wait ended with {state.code}", step


def _failed(task: Task, state: Optional[wait_state.State], held: Optional[Held], read_at):
    """Whether the last wait failed and nothing happened since. A new commit makes that old news, unless the wait
    ended after the remote was read and knows the newer commit itself"""
    return (state is not None and not state.running and state.code != NEEDS_APPROVAL
            and not _is_over(state, held, read_at)
            and (state.head in (None, task.head) or state.since > read_at))


def _task_row(task: Task, state, held: Optional[Held], agents: List[Agent], queued: List[Task], problem, read_at, now,
              stale) -> TaskRow:
    at_work = [agent for agent in agents if _works(agent, now)]
    reviewers = [agent for agent in at_work if _reviews(agent)]
    active = max([task.changed, *(agent.last_active for agent in agents if agent.last_active is not None)])
    failure = reason = failed_at = log = None
    since: Optional[float] = active
    asked, approved = _asked(task, state, held, read_at)
    if asked is not None:
        stage, since = Stage.APPROVAL, asked
        said = state.reason if state and state.code == NEEDS_APPROVAL else task.status
        reason = one_line(said)
        if reason.lower() in ("", APPROVAL_STATUS):
            reason = "needs your approval"
    elif _failed(task, state, held, read_at):
        failure, reason, failed_at = _failure(state)
        stage, since, log = Stage.FAILED, state.since, _clean(state.log)
    elif task in queued:
        stage, since = Stage.QUEUED, state.since
    elif held and held.holder == task.branch:
        stage, since = Stage.CHECKING, held.acquired
    elif now - active > stale:
        stage = Stage.STALLED
    elif at_work:
        stage = Stage.REVIEW if reviewers else Stage.CODING
        since = _first_start(reviewers or at_work)
    else:
        stage = Stage.IDLE
    lead = _newest((reviewers if stage is Stage.REVIEW else at_work) or agents)
    known = any(agent.state is AgentState.RUNNING for agent in agents)
    if stage is Stage.APPROVAL:
        note = f"{_short(task, reason)}; waited {duration(now - since)}"
    elif stage is Stage.FAILED:
        note = _failed_note(task, state, reason, lead if at_work else None, now)
    elif stage is Stage.QUEUED:
        note = _queued_note(task, state, held, read_at, now)
    elif stage is Stage.CHECKING:
        note = "checking" if since is None else f"checking for {duration(now - since)}"
        if queued:
            note += f"; {_tasks(len(queued))} waiting behind it"
    elif stage in (Stage.REVIEW, Stage.CODING):
        quiet = now - lead.last_active if lead.last_active is not None else 0
        note = _doing(lead) + (f"; nothing new for {duration(quiet)}" if quiet > QUIET else "")
    else:
        quiet = "no activity" if stage is Stage.STALLED else "idle"
        note = f"{quiet} for {duration(now - active)}{_last_word(task, lead, approved, problem)}"
    started = _first_start(agents)
    return TaskRow(
        key=_task_key(task.branch), branch=one_line(task.branch), base=_clean(task.base), title=one_line(task.title),
        scope=one_line(task.scope), status=one_line(task.status), head=task.head, stage=stage, since=since, note=note,
        failure=failure, reason=reason, log=log, idle=max(0, now - active),
        unsure=not known and (problem is not None or any(agent.state is AgentState.UNKNOWN for agent in agents)),
        started=started, elapsed=None if started is None else max(0, now - started), agent=lead, agents=tuple(agents),
        steps=_steps(stage, failed_at, agents, problem is None, now))


def _short(task: Task, reason):
    """The reason without what the row says anyway: its branch and, of an approval, that a person has to give it"""
    text = reason[len(task.branch) + 1:] if reason.startswith(f"{task.branch} ") else reason
    return text.partition(", so a person approves")[0].rstrip(" .:;") or reason


def _doing(agent: Agent):
    return agent.action or f"{agent.kind or 'an agent'} is at work"


def _failed_note(task: Task, state: wait_state.State, reason, worker: Optional[Agent], now):
    ago = f"{duration(now - state.since)} ago"
    if state.phase == wait_state.ENDED:
        note = f"{_short(task, reason)}; {ago}"
    else:
        # Nobody saw when it was killed
        note = f"{reason}, {'which began' if state.phase == wait_state.CHECKING else 'since'} {ago}"
    if worker:
        note += f"; {worker.kind}: {worker.action}" if worker.kind and worker.action else f"; {_doing(worker)}"
    return note


def _queued_note(task: Task, state: wait_state.State, held: Optional[Held], read_at, now):
    waited = f"waited {duration(now - state.since)}"
    if held is None or held.holder is None:
        return f"{waited} for the lock"
    if held.holder == task.branch:
        # Once git is read again, a lock the wait itself just gave back may be gone
        return f"{waited} for the lock" + (" its own last wait left" if state.since <= read_at else "")
    first = waited if state.phase == wait_state.WAITING else "lost the lock"
    checking = f" (checking {duration(now - held.acquired)})" if held.acquired is not None else ""
    return f"{first}, behind {one_line(held.holder)}{checking}"


def _last_word(task: Task, last: Optional[Agent], approved, problem):
    """What the agent of a task nobody works on said last, or else how it ended"""
    if approved:
        return "; approved, plyline wait has to run again"
    status = one_line(task.status)
    # One that asked for an approval is over once the task no longer waits for it
    if status and status != FIRST_STATUS and not status.lower().startswith(APPROVAL_STATUS):
        return f": {status}"
    if last is None:
        return "; can't read its agents" if problem else "; no agent seen"
    return {AgentState.FINISHED: "; its last agent finished",
            AgentState.STOPPED: "; its last agent was stopped",
            AgentState.SESSION_GONE: "; its last agent was cut off, as its session ended",
            AgentState.RUNNING: "; its agent still runs",
            AgentState.UNKNOWN: "; can't tell whether its agent still runs"}[last.state]


def _place(row: TaskRow):
    # Without agents no time stays put, as the record's moves with each status, so those go last, by name
    return list(Stage).index(row.stage), row.started is None, row.started or 0, row.key


def _review_step(agents: List[Agent], past, readable, now):
    reviewers = [agent for agent in agents if _reviews(agent)]
    states = {agent.state for agent in reviewers}
    if any(_works(agent, now) for agent in reviewers):
        return Step.ACTIVE
    if AgentState.FINISHED in states:
        return Step.DONE
    if states:
        return Step.UNKNOWN
    if past:
        return Step.NOT_SEEN
    return Step.PENDING if readable else Step.UNKNOWN


def _steps(stage, failed_at, agents: List[Agent], readable, now) -> Steps:
    waited = stage in (Stage.APPROVAL, Stage.CHECKING, Stage.QUEUED)
    past = waited or stage is Stage.FAILED
    coding = any(_works(agent, now) and not _reviews(agent) for agent in agents)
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
    return (("code", code), ("review", _review_step(agents, past, readable, now)), ("lock", lock), ("check", check),
            ("base", Step.PENDING))


def _done_row(merge: Merge, agents: List[Agent], now) -> DoneRow:
    before = [agent for agent in agents if _began_by(agent, merge.time)]
    started = _first_start(before)
    return DoneRow(_merge_key(merge), merge.commit, one_line(merge.branch), one_line(merge.into), one_line(merge.title),
                   merge.time, started, None if started is None else merge.time - started, tuple(agents),
                   (("code", Step.DONE), ("review", _review_step(before, True, True, now)), ("lock", Step.DONE),
                    ("check", Step.SKIPPED if merge.unchecked else Step.DONE), ("base", Step.DONE)))


def _lock_row(name, held: Optional[Held], queued: List[Task], read_at, now, turn) -> LockRow:
    waiting = tuple(one_line(task.branch) for task in queued if task.base == name)
    if held is None:
        return LockRow(one_line(name), LockStatus.FREE, None, None, False, waiting)
    if held.holder is None:
        return LockRow(one_line(name), LockStatus.UNREADABLE, None, None, False, waiting)
    return LockRow(one_line(name), LockStatus.HELD, one_line(held.holder),
                   None if held.acquired is None else max(0, now - held.acquired),
                   held.renewed is not None and read_at - held.renewed > turn, waiting)


def _tasks(count):
    return f"{count} task{'' if count == 1 else 's'}"


def _count(base: Base):
    return f"{'at least ' if base.more else ''}{_tasks(len(base.merges))}"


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


def _approval(key, branch, base, title, reason) -> Attention:
    return Attention(key, branch, base or "?", title, reason,
                     "Approve or reject it in the conversation with your agent")


def _unread_approvals(overview: Overview, states, locks, read_at):
    """Tasks whose record couldn't be read have no row, but one that waits for the person has to show all the same"""
    for branch in overview.unread:
        state = states.get(branch)
        if (state and not state.running and state.code == NEEDS_APPROVAL
                and not _is_over(state, locks.get(state.base), read_at)):
            yield _approval(_task_key(branch), one_line(branch), _clean(state.base), one_line(branch),
                            one_line(state.reason) or "needs your approval")


def _delivery(base: Base) -> Attention:
    name, target = one_line(base.name), _clean(base.target)
    unchecked = sum(merge.unchecked for merge in base.merges)
    return Attention(f"base:{base.name}", None, name, f"{name} is ready for you",
                     f"{_count(base)} merged into {name}, not in {target} yet"
                     + (f"; {unchecked} of them without a check" if unchecked else ""),
                     f"Try them, then ask your agent in the conversation to deliver {name} to {target}")


def _agent_events(agent: Agent, owner):
    branch, what = _clean(agent.branch), agent.description or agent.kind or agent.id
    if agent.started is not None:
        yield Event(f"start:{agent.id}", agent.started, EventKind.AGENT_STARTED, owner, branch, agent.id,
                    f"agent started: {what}")
    ends = {AgentState.FINISHED: (EventKind.AGENT_FINISHED, "agent finished"),
            AgentState.STOPPED: (EventKind.AGENT_STOPPED, "agent stopped"),
            AgentState.SESSION_GONE: (EventKind.SESSION_ENDED, "agent cut off, its session ended")}
    if agent.state in ends and agent.last_active is not None:
        kind, said = ends[agent.state]
        # With the time, as a message can wake an agent that ended, and then it ends again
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
    reason = _failure(state)[1]
    return Event(f"wait:{state.branch}:{state.phase}:{state.since}", state.since, EventKind.WAIT_ENDED,
                 _task_key(state.branch), one_line(state.branch), None, f"wait ended: {reason}")


def _merge_event(merge: Merge) -> Event:
    return Event(_merge_key(merge), merge.time, EventKind.MERGED, _merge_key(merge), one_line(merge.branch), None,
                 f"merged into {one_line(merge.into)}")


def _stalled_event(row: TaskRow, stale) -> Event:
    return Event(f"stalled:{row.key}:{row.since}", (row.since or 0) + stale, EventKind.STALLED, row.key, row.branch,
                 None, f"no activity for {duration(stale)}")
