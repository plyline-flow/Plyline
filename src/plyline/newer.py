"""What merged into the integration branch since a task last took it in: where the agent looks first when the merge
conflicts or its check fails. All of it comes from the commits, so no agent has to leave a note for another."""
from typing import List, NamedTuple

from .changes import changed_files
from .deliver import WITHOUT_WAIT, fields, wait_merge
from .git import Git, GitError

# Enough to find the cause; more would push the check's own output out of what the agent reads
MOST = 5
MOST_FILES = 3
MOST_CONFLICTS = 20
EVERYTHING = [":/"]


class Newer(NamedTuple):
    title: str
    shared: List[str]  # its files that the task changes too, or that conflict


def cut(items, most):
    """At most this many items, and how many were left out"""
    return items[:most] + ([f"and {len(items) - most} more"] if len(items) > most else [])


def describe(git: Git, commit):
    subject, _, body = git.message(commit).partition("\n")
    merged = wait_merge(subject, fields(body), git.out("log", "-1", "--format=%P", commit).split())
    if not merged:
        return f"{commit[:7]} {WITHOUT_WAIT} {subject}"
    title = next((line for line in body.splitlines() if line.strip()), merged[1])
    return f"{commit[:7]} {title} ({merged[1]})"


def newer_merges(git: Git, base_sha, head, conflicts=()):
    """Newest first. A task that merged the base into its branch has those merges already, so they aren't listed"""
    commits = git.out("rev-list", "--first-parent", base_sha, f"^{head}").split()
    changed = {commit: set(changed_files(git, f"{commit}^1", commit, EVERYTHING)) for commit in commits}
    files = set(conflicts)
    if not any(files & paths for paths in changed.values()):
        files = set(changed_files(git, git.out("merge-base", base_sha, head), head, EVERYTHING))
    return [Newer(describe(git, commit), sorted(files & changed[commit])) for commit in commits]


def lines(found, heading):
    listed = [title + (f": {', '.join(cut(shared, MOST_FILES))}" if shared else "") for title, shared in found]
    return [heading] + [f"  {line}" for line in cut(listed, MOST)] if found else []


def report(git: Git, base, base_sha, head, conflicts=None):
    """The lines wait adds to a conflict, when given its files, or to a failed check. They only help the agent look, so
    failing to work them out leaves them away and never changes how the wait ends"""
    conflicted = conflicts is not None
    out = []
    if conflicts:
        out += ["Files that conflict:"] + [f"  {path}" for path in cut(conflicts, MOST_CONFLICTS)]
    try:
        found = newer_merges(git, base_sha, head, conflicts or ())
    except (GitError, ValueError):
        return out
    since = f"merged into {base} since your branch last had it"
    if not found:
        if conflicted:
            return out
        return [f"Your branch already has everything in {base}, so no newer task caused this."]
    near, far = [one for one in found if one.shared], [one for one in found if not one.shared]
    conflicting = conflicted and any(set(one.shared) & set(conflicts) for one in near)
    shared = "files that conflict" if conflicting else "files your task changes too"
    out += lines(near, f"M{since[1:]}, with {shared}:")
    # A conflict comes from shared files; a check can also fail on a file only the other task touched
    if not conflicted or not near:
        out += lines(far, f"{'Also m' if near else 'M'}{since[1:]}:")
    return out
