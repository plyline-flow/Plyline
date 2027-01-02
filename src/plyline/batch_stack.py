"""The stack: one merge commit per task of a batch, each on top of the one before, so that one check of the last covers
them all and the base still gets one merge per task"""
from typing import Dict, List, NamedTuple, Optional, Tuple

from .deliver import BATCH, MERGE_SUBJECT
from .gate import Gate
from .git import Git, GitError
from .tasks import Record


class Member(NamedTuple):
    branch: str
    head: str
    record: Record
    refs: Dict[str, str]  # those of the task on the remote, as they were when it was vetted
    message: str  # of its merge


class Merged(NamedTuple):
    member: Member
    before: str  # the commit it was merged into
    commit: str


def order(git: Git, base_sha, members: List[Member]) -> List[Member]:
    """As given, but a task whose commit another one holds goes before that one, so that the merge of each shows what
    it brings itself. Those the base has already bring nothing and go last"""
    brings = {member.head: set(git.out("rev-list", member.head, f"^{base_sha}").split()) for member in members}
    found = []

    def place(member):
        if member in found:
            return
        for other in members:
            if other.head != member.head and other.head in brings[member.head]:
                place(other)
        found.append(member)
    for member in members:
        place(member)
    return sorted(found, key=lambda member: not brings[member.head])


def stack(gate: Gate, git: Git, base_sha, members: List[Member]) -> Tuple[List[Merged], List[Member]]:
    """The merges, the last of which the gate then holds, and the tasks that don't fit on top of the others"""
    own = members[0]
    tip, merges, left = base_sha, [], []

    def add(member):
        nonlocal tip
        try:
            commit, _ = gate.merge(tip, member.head, member.message, stacking=True)
        except GitError:
            # Of the own task its merge alone will say what is wrong
            commit = None
        if commit in (None, tip):
            return False
        merges.append(Merged(member, tip, commit))
        tip = commit
        return True
    for member in order(git, base_sha, members):
        if not add(member):
            left.append(member)
            if member is own:
                return [], left
    # A task that conflicts with the base can be part of one that solved the conflict
    left = [member for member in left if not (git.is_ancestor(member.head, tip) and add(member))]
    gate.put_at(tip)
    return merges, left


def batch_merge(git: Git, base_sha, head, branch) -> Optional[str]:
    """The merge on the base's first-parent line that brought this commit of the branch as part of a batch, if any"""
    lines = git.out("log", "--no-show-signature", "--first-parent", "--merges", "--grep=^batch: ", "--format=%H %P",
                    base_sha, f"^{head}").splitlines()
    for commit, *parents in map(str.split, lines):
        if parents[1:] == [head]:
            subject, _, body = git.message(commit).partition("\n")
            named = MERGE_SUBJECT.match(subject)
            if named and named[1] == branch and BATCH.search(body):
                return commit
    return None
