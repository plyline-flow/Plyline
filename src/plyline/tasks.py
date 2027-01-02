"""Tasks: each is a branch plus a record under refs/plyline/work/, so everyone sees who is doing what"""
import sys
import time
from pathlib import Path
from typing import Dict, NamedTuple

from . import agent_section, wait_state
from .errors import Stop
from .git import Git, GitError, Push
from .settings import Settings

WORK = "refs/plyline/work/"
LOCKS = "refs/plyline/lock/"
STATUS_TRIES = 3
# git resolves a short name to refs/plyline/<name> before refs/heads/<name>, and the default base lives under plyline/
RESERVED = "plyline/"


class Record(NamedTuple):
    title: str
    fields: Dict[str, str]

    def text(self):
        return "\n".join([self.title, ""] + [f"{key}: {value}" for key, value in self.fields.items()])

    @classmethod
    def parse(cls, text):
        lines = text.splitlines()
        fields = dict(line.split(": ", 1) for line in lines[1:] if ": " in line)
        return cls(lines[0] if lines else "", fields)


def require_one_line(**values):
    """A line break in a value would start a line of its own in the record, which reads back as another field"""
    for name, value in values.items():
        if value and value.splitlines() != [value]:
            raise Stop(1, f"the {name} can't contain a line break")


def worktree_path(git: Git, branch):
    return git.worktrees_dir() / branch.replace("/", "-")


def start(git: Git, settings: Settings, branch, title, scope, base):
    require_one_line(title=title, scope=scope)
    if not git.ok("check-ref-format", "--branch", branch):
        raise Stop(1, f"{branch} isn't a valid branch name")
    if branch.startswith(RESERVED):
        raise Stop(1, f"{branch}: names under {RESERVED} are kept for plyline; pick another")
    if branch.startswith(f"{base}/") or base.startswith(f"{branch}/"):
        raise Stop(1, f"git can't keep {branch} beside the integration branch {base}, since one would be a folder of"
                      " the other; pick another")
    head_ref, work_ref, base_ref = f"refs/heads/{branch}", f"{WORK}{branch}", f"refs/heads/{base}"
    refs = git.remote_refs(base_ref, head_ref, work_ref)
    base_sha = refs.get(base_ref)
    if base_sha is None:
        hint = f"commit first if the repo has no commits, then git branch {base}" if git.local else "create it first"
        raise Stop(1, f"{base} doesn't exist on {git.remote}; {hint}, or pass --base")
    taken = f"{branch} is taken: another task or branch already has that name; pick another"
    # Where the name was found decides what the agent can do about it
    local = head_ref in refs if git.local else git.ok("rev-parse", "--verify", "-q", head_ref)
    if work_ref in refs:
        raise Stop(1, f"{branch} is taken: another task has that name; pick another")
    if head_ref in refs and not git.local:
        raise Stop(1, f"{branch} is taken: a branch with that name exists on {git.remote}; pick another")
    if local:
        raise Stop(1, f"{branch} is taken: a local branch with that name exists; if it is a leftover, delete it with"
                      f" git branch -D {branch}, or pick another")
    path = worktree_path(git, branch)
    if path.exists():
        raise Stop(1, f"{path} already exists; remove it or pick another branch name")
    git.fetch(base_ref)
    record = git.note(Record(title, {"scope": scope, "base": base, "status": "started"}).text())
    # The branch and its record come into being together, and only if neither exists yet
    pushed = git.push(f"{base_sha}:{head_ref}", f"{record}:{work_ref}", leases=[(head_ref, None), (work_ref, None)])
    if pushed is Push.REJECTED:
        raise Stop(1, taken)
    if pushed is Push.FAILED:
        raise GitError(f"can't reach {git.remote} to register {branch}")
    wait_state.forget(git, branch)
    if git.local:
        git.run("worktree", "add", "-q", str(path), branch)
    else:
        git.run("worktree", "add", "-q", "-b", branch, str(path), base_sha)
        git.run("config", f"branch.{branch}.remote", git.remote)
        git.run("config", f"branch.{branch}.merge", head_ref)
    print(f"Started {branch} from {base} {base_sha[:7]}")
    print(f"Worktree: {path}")
    main = git.main_checkout()
    copied = agent_section.carry(main, path) if main else []
    if copied:
        print(f"Wrote the section that points agents to `plyline rules` into {' and '.join(copied)} there, since {base}"
              " lacks it: commit it with this task, or leave it untracked if your scope leaves it out.")


def set_status(git: Git, branch, **fields):
    """Updates fields of the branch's record, leased on the record as read so no other update is lost"""
    require_one_line(**fields)
    ref = f"{WORK}{branch}"
    for _ in range(STATUS_TRIES):
        old = git.remote_sha(ref)
        if old is None:
            raise Stop(1, f"no task is registered for {branch}; start one with plyline start")
        git.fetch(ref)
        record = Record.parse(git.message(old))
        new = git.note(Record(record.title, {**record.fields, **fields}).text(), parent=old)
        pushed = git.push(f"{new}:{ref}", leases=[(ref, old)])
        if pushed is Push.OK:
            return
        if pushed is Push.FAILED:
            raise GitError(f"can't reach {git.remote} to update {branch}")
    raise Stop(8, f"the record of {branch} kept changing while updating it; try again")


def clear_carried(git: Git):
    """Takes the section start carried into this worktree back out, if the task left it as start wrote it, so that
    git worktree remove finds nothing to lose there. Returns the worktree's Git"""
    root = Git(git.out("rev-parse", "--show-toplevel"))

    def committed(name):
        shown = root.run("show", f"HEAD:{name}", check=False)
        return shown.stdout if shown.returncode == 0 else None

    cleared = agent_section.retract(Path(root.cwd), committed)
    # git writes the file back with the line endings it was checked out with
    tracked = [name for name in cleared if committed(name) is not None]
    if tracked:
        root.run("checkout", "HEAD", "--", *tracked)
    if cleared:
        print(f"Took the section plyline start wrote out of {' and '.join(cleared)} in the worktree again.")
    return root


def drop(git: Git, branch):
    """Deletes the branch and its record, each only if it is still what was read"""
    head_ref, work_ref = f"refs/heads/{branch}", f"{WORK}{branch}"
    refs = git.remote_refs(head_ref, work_ref)
    if work_ref not in refs:
        raise Stop(1, f"no task is registered for {branch}")
    if git.local:
        # git won't delete a branch a worktree has checked out
        git.run("switch", "-q", "--detach")
    pushed = git.push(*[f":{ref}" for ref in refs], leases=list(refs.items()))
    if pushed is not Push.OK:
        if git.local:
            git.run("switch", "-q", branch)
        raise Stop(8, f"{branch} changed while dropping it, or {git.remote} can't be reached; try again")
    wait_state.forget(git, branch)
    root = clear_carried(git)
    print(f"Dropped {branch}. From outside the worktree, run:")
    print(f"  git worktree remove {root.cwd}")
    if not git.local:
        # The worktree still has the local branch checked out, so it can only be deleted after the worktree is gone
        print(f"  git branch -D {branch}")


def current_task(git: Git):
    branch = git.current_branch()
    if branch is None:
        raise Stop(8, "run this in the worktree of your task, with its branch checked out")
    return branch


def idle_text(seconds):
    return f"{int(seconds // 3600)}h" if seconds >= 3600 else f"{int(seconds // 60)}m"


def history(git: Git, branch):
    """Each version of the task's record, oldest first, with only the fields that version changed"""
    ref = f"{WORK}{branch}"
    sha = git.remote_sha(ref)
    if sha is None:
        raise Stop(1, f"no task is registered for {branch}")
    git.fetch(ref)
    lines = []
    previous = {}
    for version in git.out("rev-list", "--reverse", sha).split():
        record = Record.parse(git.message(version))
        if not lines:
            lines.append(f"{branch}: {record.title}")
        changed = {key: value for key, value in record.fields.items() if previous.get(key) != value}
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(git.commit_time(version)))
        lines.append(f"{when} {'; '.join(f'{key}: {value}' for key, value in changed.items())}")
        previous = record.fields
    print("\n".join(lines))


def printable(text):
    """The text with whatever stdout can't encode escaped: a file name in a side note must not end the whole list"""
    encoding = sys.stdout.encoding or "utf-8"
    return text.encode(encoding, "backslashreplace").decode(encoding)


def list_tasks(git: Git, settings: Settings):
    from . import overview, wait_status  # they import this module, so at the top they would wait for each other
    from .approval import APPROVALS
    read_at = time.time()
    refs = git.remote_refs(f"{WORK}*", f"{LOCKS}*", f"{APPROVALS}*", "refs/heads/*")
    states = {state.branch: state for state in wait_state.read(git.common_dir())}
    branches, locked = overview.task_branches(refs), overview.locked_bases(refs)
    known = {}
    overview.bring(git, refs, [f"{prefix}{branch}" for branch in branches for prefix in (WORK, "refs/heads/")]
                   + [f"{APPROVALS}{branch}" for branch in branches if branch in states]
                   + [f"{LOCKS}{base}" for base in locked], known)
    notes = overview.read_notes(git, refs, known)
    # One that moved between the listing and the fetch is left out; the next list shows it
    found = [task for task in (overview.read_task(refs, known, notes, branch) for branch in branches) if task]
    if states:
        found, left = wait_status.with_history(git, found, list(states.values()), {})
        states = wait_status.current_states(found, left)
    held = wait_status.current_locks(
        overview.Overview(found, [], [overview.read_lock(git, refs, known, notes, base) for base in locked], []),
        states, read_at) if states else {}
    now = time.time()
    lines = []
    any_stalled = False
    for task in found:
        idle = now - task.changed
        stalled = idle > settings.stale
        any_stalled = any_stalled or stalled
        mark = f"[stalled {idle_text(idle)}]" if stalled else "[in progress]"
        base = "?" if task.base is None else task.base
        told = wait_status.told(task, states.get(task.branch), held.get(task.base), read_at, now)
        lines.append(f"{mark} {task.branch} -> {base} | {task.title} | {task.scope} | {task.status}"
                     f" | idle {idle_text(idle)}" + (f" | {printable(told)}" if told else ""))
    for base in locked:
        lines.append(f"[merging] {overview.lock_holder(refs, notes, base) or '?'} into {base}")
    print("\n".join(lines) if lines else f"nothing in progress; tasks merge into {settings.base}")
    if any_stalled:
        print("Agents: a task marked [stalled ...] is still taken: never take it over on your own. Tell the person who"
              " gave you your task its branch, status and idle time, once for each such task; only they can tell"
              " whether its agent is gone.")
