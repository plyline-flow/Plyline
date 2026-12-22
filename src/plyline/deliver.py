"""deliver: what the integration branch brings since it forked from its target, for the person who sends it on.

One entry per commit on the integration branch's first-parent line: each plyline merge with what its record and the
merge commit say, and anything that came in without plyline wait, marked, because no check vouches for it.
"""
import re
import sys

from . import risk
from .approval import SELF_APPROVED
from .errors import Stop
from .git import Git, GitError
from .settings import NO_CHECK, Settings

MERGE_SUBJECT = re.compile(r"Merge (\S+) into (\S+)$")
# Lines the merge commit carries from the task's record and the wait that made it
FIELDS = ("scope", "risk", "approved", "check")
RISK, NO_CHECK_MARK, CHECKS_DIFFER, SELF_APPROVED_MARK, WITHOUT_WAIT = (
    "[risk]", "[no check]", "[checks differ]", "[self-approved]", "[without plyline wait]")
MARKS = (RISK, NO_CHECK_MARK, CHECKS_DIFFER, SELF_APPROVED_MARK, WITHOUT_WAIT)


def default_target(git: Git):
    """The remote's default branch: where an integration branch is usually delivered"""
    out = git.run("ls-remote", "--symref", git.remote, "HEAD", check=False).stdout
    found = re.search(r"^ref: refs/heads/(\S+)\tHEAD$", out, re.MULTILINE)
    return found[1] if found else None


def commit_of(git: Git, name):
    found = git.run("rev-parse", "--verify", "-q", f"{name}^{{commit}}", check=False)
    if found.returncode:
        raise Stop(8, f"{name} isn't a commit this repo has")
    return found.stdout.strip()


def start_point(git: Git, base, base_sha, since, into):
    if since:
        return commit_of(git, since), since[:12]
    target = into or default_target(git)
    if target is None:
        raise Stop(8, f"can't tell which branch {base} is delivered to; pass --into <branch> or --since <commit>")
    target_ref = f"refs/heads/{target}"
    target_sha = git.remote_sha(target_ref)
    if target_sha is None:
        raise Stop(8, f"{target} doesn't exist on {git.remote}")
    git.fetch(target_ref)
    forked = git.run("merge-base", base_sha, target_sha, check=False)
    # git answers 1, and nothing else, when the two have no commit in common
    if forked.returncode == 1:
        raise Stop(8, f"{base} and {target} share no history, so {base} never forked from it; pass --since <commit>"
                      f" to list what {base} brings after that commit")
    if forked.returncode:
        raise GitError(f"git merge-base {base_sha} {target_sha} failed:\n{forked.stderr.strip()}")
    return forked.stdout.strip(), f"where it forked from {target}"


def fields(body):
    found = {}
    for line in body.splitlines():
        key, _, value = line.partition(": ")
        if key in FIELDS and value:
            found.setdefault(key, []).append(value)
    return found


def wait_merge(subject, found, parents):
    """The subject's match when plyline wait made the commit. wait always merges with two parents and records the
    checks it ran; a subject alone is easy to write by hand"""
    return MERGE_SUBJECT.match(subject) if len(parents) == 2 and found.get("check") else None


def merged_through_wait(git: Git, sha):
    """Whether the first-parent line up to sha holds a merge plyline wait made"""
    candidates = git.out("log", "--first-parent", "--merges", "--grep=^check: ", "--format=%H", sha).split()
    for commit in candidates:
        subject, _, body = git.message(commit).partition("\n")
        if wait_merge(subject, fields(body), git.out("log", "-1", "--format=%P", commit).split()):
            return True
    return False


def marks(git: Git, settings: Settings, commit):
    """The changes a person reads first, from the base before this commit to after it"""
    parent = f"{commit}^1"
    paths = list(settings.risk_paths) + risk.check_files(git, (parent, commit), settings.commands)
    return risk.describe(risk.hits(git, parent, commit, paths), risk.test_changes(git, parent, commit))


def entry(git: Git, settings: Settings, commit):
    subject, _, body = git.message(commit).partition("\n")
    hits = list(marks(git, settings, commit).values())
    risky = [RISK] if hits else []
    found = fields(body)
    parents = git.out("log", "-1", "--format=%P", commit).split()
    merged = wait_merge(subject, found, parents)
    lines = []
    if merged:
        title = next((line for line in body.splitlines() if line.strip()), merged[1])
        checks = found.get("check", [])
        unchecked = checks == [NO_CHECK]
        shown = []
        if unchecked:
            shown.append(NO_CHECK_MARK)
        elif settings.checks and checks != settings.checks:
            shown.append(CHECKS_DIFFER)
        if any(SELF_APPROVED in approved for approved in found.get("approved", [])):
            shown.append(SELF_APPROVED_MARK)
        shown += risky
        lines.append(f"{commit[:7]} {title} ({merged[1]})" + "".join(f"  {mark}" for mark in shown))
        lines += [f"    scope: {scope}" for scope in found.get("scope", [])]
        # The digest told the agent which changes the reason covers; it tells the person nothing
        lines += [f"    Risk: {reason.partition(' ')[2]}" for reason in found.get("risk", [])]
        lines += [f"    approved: {approved}" for approved in found.get("approved", [])]
        if checks != settings.checks and not unchecked:
            lines += [f"    check: {check}" for check in checks]
    else:
        shown = [WITHOUT_WAIT] + risky
        lines.append(f"{commit[:7]} {WITHOUT_WAIT} {subject}" + "".join(f"  {mark}" for mark in risky))
    lines += [f"    {hit}" for hit in hits]
    return bool(merged), shown, lines


def deliver(git: Git, settings: Settings, base, since=None, into=None, until=None):
    base_ref = f"refs/heads/{base}"
    base_sha = git.remote_sha(base_ref)
    if base_sha is None:
        raise Stop(8, f"{base} doesn't exist on {git.remote}")
    git.fetch(base_ref)
    start, described = start_point(git, base, base_sha, since, into)
    commits = git.out("rev-list", "--reverse", "--first-parent", f"{start}..{base_sha}").split()
    end = base_sha
    if until:
        end = commit_of(git, until)
        if end not in commits:
            raise Stop(8, f"{until} isn't on {base}'s first-parent line since {described}, so no entry of the list"
                          f" ends there; pass one of the commits deliver lists, such as a task's merge commit")
        commits = commits[:commits.index(end) + 1]
    if not commits:
        print(f"{base} {base_sha[:7]} has nothing to deliver since {described}")
        return
    entries = [entry(git, settings, commit) for commit in commits]
    tasks = sum(merged for merged, _, _ in entries)
    unchecked = sum(NO_CHECK_MARK in shown for _, shown, _ in entries)
    self_approved = sum(SELF_APPROVED_MARK in shown for _, shown, _ in entries)
    around = len(entries) - tasks
    counts = [f"{tasks} task{'' if tasks == 1 else 's'}"]
    if unchecked:
        counts[0] += f", {unchecked} without checks"
    if self_approved:
        counts[0] += f", {self_approved} self-approved"
    if around:
        counts.append(f"{around} commit{'' if around == 1 else 's'} without plyline wait")
    print(f"{base} {end[:7]} since {described}: {', '.join(counts)}")
    # Checks the reader trusts; a merge that ran others lists them, so a check loosened to get a task through shows
    if settings.unchecked:
        print("plyline.check is none here, so merges made here run no check")
    elif settings.checks:
        print("\n".join(f"check set here: {command}" for command in settings.checks))
    else:
        print("no plyline.check set here, so each merge lists the checks it ran")
    for _, _, lines in entries:
        print("\n".join(f"  {line}" for line in lines))
    # For the agent that relays the list: on stderr, so the listing alone goes where stdout goes, such as the pull
    # request the beta-pr workflow writes from it
    found = [mark for mark in MARKS if any(mark in shown for _, shown, _ in entries)]
    named = ""
    if found:
        listed = f"{', '.join(found[:-1])} and {found[-1]}" if found[1:] else found[0]
        named = f", including the entries marked {listed}"
    print(f"Agents: pass all of it on to the person{named}. A person decides when {base} goes on, and how.",
          file=sys.stderr)
