"""Whether what a plyline wait on this machine left is still true of its task, and what it says, for plyline list and
plyline dashboard

Only functions of what they are given: nothing here reads a file or the clock, and only with_history reads git, for
the caller to do first. Times are seconds since the epoch, durations are seconds. read_at is the time just before the
remote was read, so that anything later may be missing from what was read."""
import enum
import re
from typing import Dict, List, Optional

from . import wait_state
from .git import Git
from .overview import Held, History, Overview, Task, read_histories

# What plyline wait has the agent report after it ended with NEEDS_APPROVAL; agents add to it and vary the case
APPROVAL_STATUS = "waiting: approval"
NEEDS_APPROVAL = 10
# Escape sequences go as a whole; dropping only the escape character would leave "[31m" behind
_ESCAPE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]?|\x1b[ -/]*[0-~]?")


class Failure(enum.Enum):
    CHECK = "check failed"
    CONFLICT = "conflict"
    TIMEOUT = "timed out"
    REASON = "needs a reason"
    INTERRUPTED = "interrupted"
    OTHER = "failed"


def one_line(value, width=None):
    """The text as a terminal can safely show it, or "" for anything that isn't text"""
    if not isinstance(value, str):
        return ""
    # Nothing past this is ever shown, and a command can hold a whole file
    text = _ESCAPE.sub("", value[:1000])
    text = " ".join("".join(char if char.isprintable() else " " if char.isspace() else "" for char in text).split())
    return text[:width - 3] + "..." if width and len(text) > width else text


def duration(seconds) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes, hours = seconds // 60, seconds // 3600
    if hours >= 48:
        return f"{hours // 24}d"
    return f"{minutes}m" if minutes < 60 else f"{hours}h{minutes % 60:02d}m"


def with_history(git: Git, tasks: List[Task], states: List[wait_state.State], known: Dict[str, History]):
    """(the tasks, with the time those that ask for an approval did so, and the states without those of an earlier task
    with the same name, which stay when another clone drops that one). A wait that runs counts: it goes on with
    whichever task has the name. States that lack an approval get the time their task began.

    Asks git, for all at once, only about tasks that ask, by their status or their wait, and those whose record changed
    after their wait ended. known keeps the answers, for whoever calls this again and again"""
    records = {task.branch: task for task in tasks if task.record}
    asking = [task for task in records.values() if _asks(task)]
    # git keeps whole seconds, rounded down, so a wait right after plyline start never looks older than its task
    doubtful = [state for state in states if not state.running and state.branch in records
                and state.since < records[state.branch].recorded]
    lacking = [state for state in states if state.branch in records and lacks_approval(state)]
    read_histories(git, [task.record for task in asking]
                   + [records[state.branch].record for state in (*doubtful, *lacking)], known)
    return ([task._replace(said=known[task.record].said) if task in asking else task for task in tasks],
            [state._replace(began=known[records[state.branch].record].began) if state in lacking else state
             for state in states
             if state not in doubtful or state.since >= known[records[state.branch].record].began])


def current_states(tasks: List[Task], states: List[wait_state.State]) -> Dict[str, wait_state.State]:
    """The states by branch. A wait that stays for an approval sees one only with its next look, and queues then: once
    there is one it hasn't turned down, its state is already that of a wait for the lock, since the approval"""
    found = {state.branch: state for state in states}
    for task in tasks:
        state = found.get(task.branch)
        if state and state.running and state.phase == wait_state.APPROVAL and _answered(task, state):
            found[task.branch] = state._replace(phase=wait_state.WAITING, since=task.approval.time or state.since)
    return found


def _answered(task: Task, state: wait_state.State):
    return task.approval is not None and task.approval.sha != state.refused


def lacks_approval(state: Optional[wait_state.State]):
    """Whether the last thing the wait found is that a person has to approve the task"""
    return state is not None and (state.phase == wait_state.APPROVAL
                                  or (state.code == NEEDS_APPROVAL and not state.running))


def _asks(task: Task):
    return task.status.strip().lower().startswith(APPROVAL_STATUS)


def current_locks(overview: Overview, states, read_at) -> Dict[str, Held]:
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


def is_queued(task: Task, state: Optional[wait_state.State], held: Optional[Held]):
    if state is None or not state.running or state.phase == wait_state.APPROVAL:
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


def is_over(state: wait_state.State, held: Optional[Held], read_at):
    """Whether the task got the lock again after the wait ended"""
    # The lock's time is in whole seconds. One from the second the wait ended in is a new one, as a wait that ends
    # gives its own back, unless it was killed or git was read before that
    gave_back = state.phase == wait_state.ENDED and state.since <= read_at
    return _locked_since(state.branch, held, int(state.since) if gave_back else state.since)


def asked_since(task: Task, state: Optional[wait_state.State], held: Optional[Held], read_at):
    """(since when the task waits for a person's approval, or None, and whether it got one). A new commit doesn't
    end that: only an approval, another wait or a check does"""
    approved = task.approval.time if task.approval and (state is None or _answered(task, state)) else None
    ended = lacks_approval(state)
    asked = task.recorded if task.said is None else task.said
    # Agents also ask after a wait that ended for another reason. The record's time is in whole seconds
    said = _asks(task) and (state is None or (not state.running and asked >= int(state.since)))
    if said and not _locked_since(task.branch, held, asked):
        # Of an approval in the second the agent asked nobody can tell which came first, and one that is lacking had
        # better show. But after a wait that ended with 10 the agent only repeats what that wait asked for
        got = approved is not None and (approved >= asked if ended else approved > asked)
        since = state.since if ended else asked
    elif ended and not is_over(state, held, read_at):
        # The approval's time is in whole seconds too. A wait that stayed knows which approval it saw, whatever the
        # clocks of two machines say
        got = (_answered(task, state) if state.phase == wait_state.APPROVAL
               else approved is not None and approved >= int(state.since))
        since = state.since
    else:
        return None, False
    return (None, True) if got else (since, False)


# How a wait's exit codes read, and the step that didn't get through. A conflict comes up when the check would begin
FAILURES = {2: (Failure.CHECK, "check"), 4: (Failure.TIMEOUT, "lock"), 5: (Failure.CONFLICT, "check"),
            11: (Failure.REASON, "lock")}


def failure_of(state: wait_state.State):
    """(what kind, why, the step it failed at if that can be told) of a wait that ended without merging"""
    if state.phase != wait_state.ENDED:
        checking = state.phase == wait_state.CHECKING
        doing = ("during the check" if checking else "while waiting for an approval"
                 if state.phase == wait_state.APPROVAL else "while waiting for the lock")
        return Failure.INTERRUPTED, f"plyline wait was killed {doing}", "check" if checking else "lock"
    stopped = state.code is not None and state.code > 128
    kind, step = FAILURES.get(state.code, (Failure.INTERRUPTED if stopped else Failure.OTHER, None))
    return kind, one_line(state.reason) or f"plyline wait ended with {state.code}", step


def has_failed(task: Task, state: Optional[wait_state.State], held: Optional[Held], read_at):
    """Whether the last wait failed and nothing happened since. A new commit makes that old news, unless the wait
    ended after the remote was read and knows the newer commit itself"""
    return (state is not None and not state.running and not lacks_approval(state)
            and not is_over(state, held, read_at)
            and (state.head in (None, task.head) or state.since > read_at))


def short_reason(task: Task, reason):
    """The reason without what the row says anyway: its branch and, of an approval, that a person has to give it"""
    text = reason[len(task.branch) + 1:] if reason.startswith(f"{task.branch} ") else reason
    return text.partition(", so a person approves")[0].rstrip(" .:;") or reason


def told(task: Task, state: Optional[wait_state.State], held: Optional[Held], read_at, now) -> Optional[str]:
    """What plyline list adds to the task's line, or None when there is nothing to add. A task whose check runs has a
    line of its own there"""
    if state is None:
        return None
    asked, _ = asked_since(task, state, held, read_at)
    if asked is not None:
        # When only the task's status asks, the line has the reason already
        reason = one_line(state.reason) if lacks_approval(state) else ""
        return f"needs approval for {duration(now - asked)}" + (f": {short_reason(task, reason)}" if reason else "")
    age = duration(now - state.since)
    if has_failed(task, state, held, read_at):
        reason = failure_of(state)[1]
        if state.phase != wait_state.ENDED:
            # Nobody saw when it was killed
            return f"{reason}, {'which began' if state.phase == wait_state.CHECKING else 'since'} {age} ago"
        log = one_line(state.log)
        return f"last wait failed {age} ago: {short_reason(task, reason)}" + (f"; log: {log}" if log else "")
    if not is_queued(task, state, held):
        return None
    waited = f"waited {age} for the lock"
    if held is None or held.holder is None:
        return waited
    if held.holder == task.branch:
        # A lock the wait itself just gave back may be gone by now
        return waited + (", still taken by its own last wait" if state.since <= read_at else "")
    return f"{waited if state.phase == wait_state.WAITING else 'lost the lock'}, behind {one_line(held.holder)}"
