"""What goes on in a repo, as data: tasks, merge locks, and merges not yet delivered. Prints nothing and changes no
ref, setting or worktree. Times are the committer's, in seconds since the epoch."""
import enum
from typing import Dict, List, NamedTuple, Optional

from . import deliver
from .approval import APPROVALS
from .git import Git
from .settings import NO_CHECK, Settings
from .tasks import LOCKS, WORK, Record

HEADS = "refs/heads/"
# How many commits of a base's and of its target's first-parent line are looked at. This runs every few seconds: git
# reads 1000 in about 10 ms, and few repos have as many in all on that line. Beyond it, older merges are left out, and
# a squash that lies further back in the target no longer counts, so what it delivered shows as undelivered again.
LOOK_BACK = 1000
# With log.showSignature set, git would put what it says about a signature between the fields
LOG = ("log", "-z", "--no-show-signature")


class Approval(NamedTuple):
    """The newest approval of the branch. It may be of earlier changes, or of an earlier task with the same name"""
    sha: str
    time: Optional[int]  # None when it couldn't be fetched


class Task(NamedTuple):
    branch: str
    base: Optional[str]
    title: str
    scope: str
    status: str
    recorded: int  # when the record, and so perhaps the status, last changed
    head: Optional[str]  # None when the branch is gone from the remote
    changed: int  # the later of the record's and the head's time, which plyline list counts idle time from
    approval: Optional[Approval]
    record: Optional[str] = None  # the commit its record is at
    # When the agent last gave the status, which other updates of the record leave as it is. None when nobody looked
    said: Optional[int] = None


class History(NamedTuple):
    """What the versions of a task's record tell that the newest one alone doesn't"""
    began: int  # when the task did
    said: int  # when its status was last given


class Held(NamedTuple):
    """A merge lock. The times come from the holder's clock"""
    base: str
    holder: Optional[str]  # None, like the times, when the lock couldn't be fetched
    acquired: Optional[int]
    renewed: Optional[int]


class Merge(NamedTuple):
    """A task plyline wait merged. The commit is its key, since a branch name can be used again"""
    commit: str
    branch: str
    into: str  # another branch than the base when the base grew out of that one
    title: str
    time: int  # when its check began, minutes before it landed: the check runs on the commit that then lands
    unchecked: bool = False  # whether plyline.check was none, so that nothing tested it


class Delivery(enum.Enum):
    KNOWN = "known"  # merges holds what the target lacks
    NO_BASE = "no base"  # the remote has no such base
    UNKNOWN_TARGET = "unknown target"  # none was named, and the remote doesn't tell its default branch
    NO_TARGET = "no target"  # the remote has no branch of the target's name
    IS_TARGET = "is target"  # tasks merge straight into the target, so nothing is left to deliver
    UNREAD = "unread"  # commits are missing here because the fetch failed; the next read may bring them


class Base(NamedTuple):
    name: str
    sha: Optional[str]
    target: Optional[str]
    target_sha: Optional[str]
    delivery: Delivery
    merges: List[Merge]  # newest first; without a target to compare with, all of them, delivered or not
    more: bool  # whether older ones were left out


class Overview(NamedTuple):
    tasks: List[Task]
    unread: List[str]  # branches of tasks whose record couldn't be fetched, such as one that just moved
    locks: List[Held]
    bases: List[Base]


def read_commits(git: Git, shas, field):
    """{sha: field} for those of the commits this repo has, in one git command: one or more for each adds up on
    Windows"""
    if not shas:
        return {}
    out = git.run(*LOG, "--no-walk=unsorted", "--ignore-missing", f"--format=%H%x00{field}", *shas).stdout
    return dict(zip(*[iter(out.split("\0"))] * 2))


def read_times(git: Git, shas) -> Dict[str, int]:
    return {sha: int(time) for sha, time in read_commits(git, shas, "%ct").items()}


def read_histories(git: Git, records, known: Dict[str, History]):
    """Adds the history of each record commit to known, in one git command for those it lacks. Each version of a
    record has the one before as its parent"""
    missing = {record for record in records if record not in known}
    if not missing:
        return
    out = git.run(*LOG, "--format=%H%x00%P%x00%ct%x00%B", *missing).stdout
    versions = {sha: (parent, int(time), message.strip())
                for sha, parent, time, message in zip(*[iter(out.split("\0"))] * 4)}
    for record in missing:
        said = None
        parent, time, message = versions[record]
        while parent:
            older, earlier, before = versions[parent]
            # plyline status with the same text again is a new word of the agent, and changes nothing in the record
            if said is None and (message == before or _status(message) != _status(before)):
                said = time
            parent, time, message = older, earlier, before
        known[record] = History(time, time if said is None else said)


def _status(message):
    return Record.parse(message).fields.get("status")


def read_notes(git: Git, refs, known) -> Dict[str, str]:
    """The messages of the task records and locks. Only plyline writes those; a message a person wrote may hold bytes
    this system can't decode, which would end the whole read, so no other commit's message is read here"""
    shas = [sha for ref, sha in refs.items() if ref.startswith((WORK, LOCKS)) and sha in known]
    return {sha: message.strip() for sha, message in read_commits(git, shas, "%B").items()}


def bring(git: Git, refs, names, known):
    """Adds the commits the named refs are at to known, as {sha: time}. Fetches only the refs whose commit this repo
    lacks, all in one fetch: one per ref takes a second or more each on a hosted remote"""
    wanted = [name for name in names if name in refs and refs[name] not in known]
    known.update(read_times(git, [refs[name] for name in wanted]))
    missing = [name for name in wanted if refs[name] not in known]
    if missing:
        git.fetch(*missing)
        known.update(read_times(git, [refs[name] for name in missing]))


def task_branches(refs):
    return [ref[len(WORK):] for ref in sorted(refs) if ref.startswith(WORK)]


def locked_bases(refs):
    return [ref[len(LOCKS):] for ref in sorted(refs) if ref.startswith(LOCKS)]


def read_task(refs, known, notes, branch) -> Optional[Task]:
    """None when the record isn't here: it moved between the look at the refs and the fetch"""
    sha = refs[f"{WORK}{branch}"]
    if sha not in known:
        return None
    record = Record.parse(notes[sha])
    head = refs.get(f"{HEADS}{branch}")
    changed = max(known[commit] for commit in (sha, head) if commit in known)
    approval = refs.get(f"{APPROVALS}{branch}")
    return Task(branch, record.fields.get("base"), record.title, record.fields.get("scope", ""),
                record.fields.get("status", ""), known[sha], head, changed,
                Approval(approval, known.get(approval)) if approval else None, sha)


def lock_holder(refs, notes, base) -> Optional[str]:
    words = notes.get(refs[f"{LOCKS}{base}"], "").split()
    return words[1] if len(words) > 1 else None


def read_lock(git: Git, refs, known, notes, base) -> Held:
    sha = refs[f"{LOCKS}{base}"]
    if sha not in known:
        return Held(base, None, None, None)
    # Each renewal has the one before as its parent, and whoever takes the lock, also from a holder that is gone,
    # starts without one
    times = git.out("log", "--no-show-signature", "--format=%ct", sha).split()
    return Held(base, lock_holder(refs, notes, base), int(times[-1]), int(times[0]))


def delivery_target(git: Git) -> Optional[str]:
    """The branch the bases are delivered to unless one is named, or None when that can't be told"""
    if not git.local:
        return deliver.default_target(git)
    # In a worktree HEAD names the task's branch; the HEAD in the shared .git is the one of the person's own checkout
    head = git.run(f"--git-dir={git.common_dir()}", "symbolic-ref", "-q", "HEAD", check=False).stdout.strip()
    # Not --short, which answers heads/<name> when a tag has the same name
    return head[len(HEADS):] if head.startswith(HEADS) else None


def undelivered(git: Git, base_sha, target_sha=None):
    """The merges plyline wait made on the base's first-parent line that the target lacks, newest first, and whether
    older ones were left out. Without a target, all of them count.

    The target has a commit when the commit is its ancestor. A squash, or a target with a history of its own, holds
    only the same files, so a base commit also counts as delivered, along with all before it, when a commit of the
    target that isn't older has the same tree. An older one with that tree only shows that the task went back to what
    the target had, such as by a revert, which is still to be delivered.

    What can't be told is listed though it was delivered, since a task nobody gets to see is worse: a squash onto a
    target that has changes the base lacks, a squash whose clock is behind that of the wait, and a task merged after
    the squash that changes nothing. They go with a later delivery that git can tell. Only a target whose clock ran
    ahead of the wait's can still hide a revert."""
    exclude = [f"^{target_sha}"] if target_sha else []
    line = [*LOG, "--first-parent", base_sha, *exclude]
    out = git.run(*line, f"--max-count={LOOK_BACK + 1}", "--format=%H%x00%P%x00%T%x00%ct").stdout
    commits = list(zip(*[iter(out.split("\0"))] * 4))
    # Read apart, and only of merges that name a check: see read_notes
    messages = dict(zip(*[iter(git.run(*line, f"--max-count={LOOK_BACK}", "--merges", "--basic-regexp",
                                       "--grep=^check: ", "--format=%H%x00%B").stdout.split("\0"))] * 2))
    delivered = tree_times(git, target_sha) if target_sha else {}
    merges = []
    for commit, parents, tree, time in commits[:LOOK_BACK]:
        if delivered.get(tree, -1) >= int(time):
            return merges, False
        subject, _, body = messages.get(commit, "").strip().partition("\n")
        found = deliver.fields(body)
        merged = deliver.wait_merge(subject, found, parents.split())
        if merged:
            merges.append(Merge(commit, merged[1], merged[2], deliver.merge_title(body, merged[1]), int(time),
                                found["check"] == [NO_CHECK]))
    return merges, len(commits) > LOOK_BACK


def tree_times(git: Git, sha) -> Dict[str, int]:
    """When the branch last got each of the trees on its first-parent line"""
    found: Dict[str, int] = {}
    for line in git.out("log", "--no-show-signature", "--first-parent", f"--max-count={LOOK_BACK}", "--format=%T %ct",
                        sha).splitlines():
        tree, time = line.split()
        found[tree] = max(int(time), found.get(tree, 0))
    return found


def read_base(git: Git, refs, known, name, target) -> Base:
    sha = refs.get(f"{HEADS}{name}")
    target_sha = refs.get(f"{HEADS}{target}") if target else None

    def base(delivery, merges=(), more=False):
        return Base(name, sha, target, target_sha, delivery, list(merges), more)

    if sha is None:
        return base(Delivery.NO_BASE)
    if name == target:
        return base(Delivery.IS_TARGET)
    if sha not in known or (target_sha and target_sha not in known):
        return base(Delivery.UNREAD)
    delivery = Delivery.KNOWN if target_sha else Delivery.NO_TARGET if target else Delivery.UNKNOWN_TARGET
    return base(delivery, *undelivered(git, sha, target_sha))


def may_have_more_to_show(base: Base, unread) -> bool:
    """Whether to go on with a base that no task or lock names any more"""
    if base.delivery is Delivery.NO_BASE:
        return False
    # A task that can't be read may be of this base
    return bool(base.merges or unread or base.delivery is Delivery.UNREAD)


def read(git: Git, settings: Settings, bases=None, into=None, seen=()) -> Overview:
    """Everything at once. The bases are plyline.base and those of the tasks and locks unless given, and of those seen
    before the ones with merges still to deliver; into is the target, looked up on the remote unless given, which takes
    one more round trip. Raises GitError when the remote can't be read; anything else that is missing shows in the
    data"""
    target = into or delivery_target(git)
    # In one look, or a task that merges in between would show both as a task and as merged, or as neither
    refs = git.remote_refs(f"{WORK}*", f"{LOCKS}*", f"{APPROVALS}*", f"{HEADS}*")
    branches, locked = task_branches(refs), locked_bases(refs)
    known: Dict[str, int] = {}
    names = [f"{prefix}{branch}" for branch in branches for prefix in (WORK, HEADS, APPROVALS)]
    names += [f"{LOCKS}{base}" for base in locked]
    likely = bases if bases is not None else [settings.base, *locked, *seen]
    bring(git, refs, names + [f"{HEADS}{name}" for name in [*likely, *([target] if target else [])]], known)
    notes = read_notes(git, refs, known)
    read_tasks = {branch: read_task(refs, known, notes, branch) for branch in branches}
    tasks = [task for task in read_tasks.values() if task]
    unread = [branch for branch, task in read_tasks.items() if task is None]
    named = bases
    if bases is None:
        named = [settings.base, *locked, *(task.base for task in tasks if task.base)]
        bases = [*likely, *named]
        # Only the records name these, so a base no other task or lock had takes a fetch of its own the first time
        bring(git, refs, [f"{HEADS}{name}" for name in bases], known)
    found = [read_base(git, refs, known, name, target) for name in dict.fromkeys(bases)]
    return Overview(tasks, unread, [read_lock(git, refs, known, notes, base) for base in locked],
                    [base for base in found if base.name in named or may_have_more_to_show(base, unread)])
