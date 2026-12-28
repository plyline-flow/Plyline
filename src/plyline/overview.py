"""What goes on in a repo, as data: tasks, merge locks, and merges not yet delivered. Prints nothing and changes no
ref, setting or worktree. Times are the committer's, in seconds since the epoch."""
import enum
from typing import Dict, List, NamedTuple, Optional

from . import deliver
from .approval import APPROVALS
from .git import Git
from .settings import Settings
from .tasks import LOCKS, WORK, Record

HEADS = "refs/heads/"
# How many commits of a base's and of its target's first-parent line are looked at. This runs every few seconds: git
# reads 1000 in about 10 ms, and few repos have as many in all on that line. Beyond it, older merges are left out, and
# a squash that lies further back in the target no longer counts, so what it delivered shows as undelivered again.
LOOK_BACK = 1000
# With log.showSignature set, git would put what it says about a signature between the fields
LOG = ("log", "-z", "--no-show-signature")


class Commit(NamedTuple):
    time: int
    message: str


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
    time: int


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


def read_commits(git: Git, shas) -> Dict[str, Commit]:
    """Those of the commits this repo has, in one git command: one or more for each adds up on Windows"""
    if not shas:
        return {}
    out = git.run(*LOG, "--no-walk=unsorted", "--ignore-missing", "--format=%H%x00%ct%x00%B", *shas).stdout
    parts = out.split("\0")
    return {sha: Commit(int(time), message.strip()) for sha, time, message in zip(*[iter(parts)] * 3)}


def bring(git: Git, refs, names, known):
    """Adds the commits the named refs are at to known, fetching only the refs whose commit this repo lacks, all in
    one fetch: one per ref takes a second or more each on a hosted remote"""
    wanted = [name for name in names if name in refs and refs[name] not in known]
    known.update(read_commits(git, [refs[name] for name in wanted]))
    missing = [name for name in wanted if refs[name] not in known]
    if missing:
        git.fetch(*missing)
        known.update(read_commits(git, [refs[name] for name in missing]))


def task_branches(refs):
    return [ref[len(WORK):] for ref in sorted(refs) if ref.startswith(WORK)]


def locked_bases(refs):
    return [ref[len(LOCKS):] for ref in sorted(refs) if ref.startswith(LOCKS)]


def read_task(refs, known, branch) -> Optional[Task]:
    """None when the record isn't here: it moved between the look at the refs and the fetch"""
    recorded = known.get(refs[f"{WORK}{branch}"])
    if recorded is None:
        return None
    record = Record.parse(recorded.message)
    head = refs.get(f"{HEADS}{branch}")
    changed = max(commit.time for commit in (recorded, known.get(head)) if commit)
    approval = refs.get(f"{APPROVALS}{branch}")
    approved = known.get(approval)
    return Task(branch, record.fields.get("base"), record.title, record.fields.get("scope", ""),
                record.fields.get("status", ""), recorded.time, head, changed,
                Approval(approval, approved.time if approved else None) if approval else None)


def lock_holder(refs, known, base) -> Optional[str]:
    lock = known.get(refs[f"{LOCKS}{base}"])
    words = lock.message.split() if lock else []
    return words[1] if len(words) > 1 else None


def read_lock(git: Git, refs, known, base) -> Held:
    sha = refs[f"{LOCKS}{base}"]
    if sha not in known:
        return Held(base, None, None, None)
    # Each renewal has the one before as its parent, and whoever takes the lock, also from a holder that is gone,
    # starts without one
    times = git.out("log", "--no-show-signature", "--format=%ct", sha).split()
    return Held(base, lock_holder(refs, known, base), int(times[-1]), int(times[0]))


def delivery_target(git: Git) -> Optional[str]:
    """The branch the bases are delivered to unless one is named, or None when that can't be told"""
    if not git.local:
        return deliver.default_target(git)
    # In a worktree HEAD names the task's branch; the HEAD in the shared .git is the one of the person's own checkout
    head = git.run(f"--git-dir={git.common_dir()}", "symbolic-ref", "-q", "--short", "HEAD", check=False)
    return head.stdout.strip() or None


def undelivered(git: Git, base_sha, target_sha=None):
    """The merges plyline wait made on the base's first-parent line that the target lacks, newest first, and whether
    older ones were left out. Without a target, all of them count.

    The target has a commit when the commit is its ancestor. A squash, or a target with a history of its own, holds
    only the same files, so a base commit whose tree is also that of a commit of the target counts as delivered, along
    with all before it. That misses a squash onto a target that has changes the base lacks: no tree of the base is
    equal to the result, and its merges stay undelivered until a later delivery that git can tell."""
    exclude = [f"^{target_sha}"] if target_sha else []
    out = git.run(*LOG, "--first-parent", f"--max-count={LOOK_BACK + 1}",
                  "--format=%H%x00%P%x00%T%x00%ct%x00%B", base_sha, *exclude).stdout
    commits = list(zip(*[iter(out.split("\0"))] * 5))
    trees = set()
    if target_sha:
        trees.update(git.out("log", "--no-show-signature", "--first-parent", f"--max-count={LOOK_BACK}", "--format=%T",
                             target_sha).split())
    merges = []
    for commit, parents, tree, time, message in commits[:LOOK_BACK]:
        if tree in trees:
            return merges, False
        subject, _, body = message.strip().partition("\n")
        merged = deliver.wait_merge(subject, deliver.fields(body), parents.split())
        if merged:
            merges.append(Merge(commit, merged[1], merged[2], deliver.merge_title(body, merged[1]), int(time)))
    return merges, len(commits) > LOOK_BACK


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


def read(git: Git, settings: Settings, bases=None, into=None) -> Overview:
    """Everything at once. The bases are plyline.base and those of the tasks and locks unless given; into is the
    target, looked up on the remote unless given, which takes one more round trip. Raises GitError when the remote
    can't be read; anything else that is missing shows in the data"""
    target = into or delivery_target(git)
    # In one look, or a task that merges in between would show both as a task and as merged, or as neither
    refs = git.remote_refs(f"{WORK}*", f"{LOCKS}*", f"{APPROVALS}*", f"{HEADS}*")
    branches, locked = task_branches(refs), locked_bases(refs)
    known: Dict[str, Commit] = {}
    names = [f"{prefix}{branch}" for branch in branches for prefix in (WORK, HEADS, APPROVALS)]
    names += [f"{LOCKS}{base}" for base in locked]
    likely = bases if bases is not None else [settings.base, *locked]
    bring(git, refs, names + [f"{HEADS}{name}" for name in [*likely, *([target] if target else [])]], known)
    read_tasks = {branch: read_task(refs, known, branch) for branch in branches}
    tasks = [task for task in read_tasks.values() if task]
    if bases is None:
        bases = [*likely, *(task.base for task in tasks if task.base)]
        # Only the records name these, so a base no other task or lock had takes a fetch of its own the first time
        bring(git, refs, [f"{HEADS}{name}" for name in bases], known)
    return Overview(tasks, [branch for branch, task in read_tasks.items() if task is None],
                    [read_lock(git, refs, known, base) for base in locked],
                    [read_base(git, refs, known, name, target) for name in dict.fromkeys(bases)])
