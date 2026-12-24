"""What a task needs before it merges: a reason for risky changes, and for lost tests a person's approval, or the
agent's reason alone where plyline.selfApprove is on"""
import sys
from collections import Counter
from typing import NamedTuple, Optional

from . import risk
from .errors import Stop
from .git import Git, Push
from .settings import SELF_APPROVE, Settings
from .tasks import WORK, Record

APPROVALS = "refs/plyline/approved/"
# Marks an approval the person gave in a conversation and their agent recorded, for whoever reads the merge
RELAYED = "relayed by an agent"
# Marks a merge no person approved: the agent's reason stood for the approval, and deliver points the person to it
SELF_APPROVED = "self-approved by the task's agent"
# wait otherwise names only how to get the change through, and an agent follows it for a change it made by accident
UNDO = "If the task doesn't need these changes, undo them, commit and run plyline wait again."
# With wait --head the commit that undoes them has to be released first, which the end of the output says
UNDO_WITH_HEAD = "If the task doesn't need these changes, undo them and commit."


class Vetted(NamedTuple):
    head: str  # the commit vetted; a newer one is vetted again
    approval: Optional[str]  # the line the merge commit carries about a person's approval


def plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def summary(tests: risk.Tests):
    parts = []
    if tests.lost():
        parts.append(f"{plural(len(tests.lost()), 'test')} lost")
    if tests.markers:
        parts.append(f"{plural(len(tests.markers), 'marker')} added")
    if tests.hollow:
        parts.append(f"{plural(len(tests.hollow), 'hollow test')}")
    return ", ".join(parts) or "tests changed"


def listing(tests: risk.Tests):
    lost = tests.lost()
    # Nets names out the way lost() does, so a test moved to another file shows on neither list
    again = Counter(name for _, name in tests.removed)
    fresh = []
    for path, name in tests.added:
        if again[name]:
            again[name] -= 1
        else:
            fresh.append((path, name))
    # A rename or a rewrite shows as a test removed and another added in the same file
    losing = Counter(path for path, _ in lost)
    added = [(path, name) for path, name in fresh if path in losing]
    gained = Counter(path for path, _ in added)
    renames = "".join(f"\n{path} adds as many tests as it removes, so these may be renames. A renamed test counts as"
                      f" removed; keeping the old names can spare the task the reason or the approval."
                      for path in losing if losing[path] == gained[path])
    removed = "".join(f"\n  {path}: {name}" for path, name in lost)
    new = "".join(f"\n  {path}: {name}" for path, name in added)
    markers = "".join(f"\n  {path}: {line}" for path, line in tests.markers)
    hollow = "".join(f"\n  {path}: {item}" for path, item in tests.hollow)
    return ((f"\nTests removed:{removed}" if removed else "")
            + (f"\nTests added:{new}" if new else "") + renames
            + (f"\nMarkers added:{markers}" if markers else "")
            + (f"\nHollow tests:{hollow}" if hollow else ""))


def approve_commands(branch, digest):
    return (f"  plyline approve {branch} --digest {digest}\n"
            f"Or they approve at a terminal with:\n"
            f"  plyline approve {branch}")


def vet(git: Git, settings: Settings, branch, base_sha, head, record: Optional[Record], approved_sha, undo=UNDO):
    """Ends with 11 when risky changes have no reason with their digest, with 10 when lost tests, new markers or
    hollow tests have no approval of their digest and the reason doesn't stand for one; otherwise what the merge
    records about it"""
    review = risk.review(git, base_sha, head, settings.risk_paths, settings.commands)
    reason = record.fields.get("risk") if record else None
    wanted = f"{risk.APPROVED} {review.approval_digest}"
    needs_approval = bool(review.approval_digest) and (
        approved_sha is None or git.message(approved_sha).splitlines()[0] != wanted)
    # Removed tests and skip markers can be legitimate in unattended runs; hollow tests can be fixed on the spot
    can_self_approve = settings.self_approve and not review.tests.hollow
    if review.reason_digest and not risk.reason_given(reason, review.reason_digest):
        files = "".join(f"\n  {line}" for line in review.record.values())
        # The person's yes comes after the reason anyway, so the agent can ask for both in one turn
        if not needs_approval:
            # Removed tests the gate lets through still show with their replacements, so a rename reads as one
            also = listing(review.tests) if review.tests.lost() else ""
        elif can_self_approve:
            also = (f"\nThis task removes tests or adds markers that skip them.{listing(review.tests)}\n"
                    f"{SELF_APPROVE} is on here, so your reason stands for a person's approval and nobody reads it"
                    f" before the merge; plyline deliver marks the merge [self-approved]. In the reason, say for each"
                    f" removed test which test replaces it, or that none does, and for each marker why the test"
                    f" can't run.")
        else:
            note = (f" ({SELF_APPROVE} doesn't cover hollow tests; replace them with real assertions or remove them)"
                    if settings.self_approve and review.tests.hollow else "")
            also = (f"\nAfter the reason, a person also approves this task, because it removes tests, adds skip"
                    f" markers, or leaves hollow tests{note}.{listing(review.tests)}\n"
                    f"{approve_commands(branch, review.approval_digest)}")
        raise Stop(11, f"{branch} changes files whose reason goes on record before it merges:{files}\n"
                       f"{undo} Otherwise write why the task needs them, then run plyline wait again:\n"
                       f'  plyline status --risk "{review.reason_digest} <reason>"{also}')
    if not review.approval_digest:
        return Vetted(head, None)
    if needs_approval and can_self_approve:
        # The reason was asked for above: every file that makes a person approve is among those it covers
        return Vetted(head, f"approved: {review.approval_digest} ({summary(review.tests)}) {SELF_APPROVED}")
    if needs_approval:
        why = []
        tests = review.tests
        if len(tests.removed) > len(tests.added):
            why.append(f"removes more tests than it adds (removed {len(tests.removed)}, added {len(tests.added)})")
        if tests.markers:
            why.append("adds markers that skip tests or run only some")
        if tests.hollow:
            why.append("leaves hollow tests")
        note = (f" ({SELF_APPROVE} doesn't cover hollow tests)"
                if settings.self_approve and tests.hollow else "")
        raise Stop(10, f"{branch} {' and '.join(why)}, so a person approves it before it merges{note}.{listing(tests)}\n"
                       f"{undo} Otherwise, once the person who gave you the task approves it in the conversation,"
                       f" record their approval with:\n"
                       f"{approve_commands(branch, review.approval_digest)}\nThen run plyline wait again")
    who = git.out("log", "-1", "--format=%an", approved_sha)
    relayed = f" {RELAYED}" if RELAYED in git.message(approved_sha).splitlines() else ""
    return Vetted(head, f"approved: {review.approval_digest} ({summary(review.tests)}) by {who}{relayed}")


def approve(git: Git, settings: Settings, branch, digest=None):
    """Records a person's yes for exactly these changes: asked at a terminal, or relayed by their agent with the
    digest of the changes the person was shown"""
    if digest is None and not sys.stdin.isatty():
        raise Stop(1, "plyline approve needs a person at a terminal, or --digest <digest> when the person approved"
                      " in a conversation with their agent")
    head_ref, work_ref, approval_ref = f"refs/heads/{branch}", f"{WORK}{branch}", f"{APPROVALS}{branch}"
    found = git.remote_refs(head_ref, work_ref, approval_ref)
    if work_ref not in found or head_ref not in found:
        raise Stop(1, f"no task is registered for {branch}")
    git.fetch(work_ref, head_ref)
    record = Record.parse(git.message(found[work_ref]))
    base = record.fields.get("base", settings.base)
    base_ref = f"refs/heads/{base}"
    base_sha = git.remote_sha(base_ref)
    git.fetch(base_ref)
    review = risk.review(git, base_sha, found[head_ref], settings.risk_paths, settings.commands)
    if not review.approval_digest:
        raise Stop(1, f"{branch} loses no tests, adds no markers and leaves no hollow tests, so there is nothing to approve")
    print(f"{branch}: {record.title}\n{summary(review.tests)}{listing(review.tests)}")
    if digest is None:
        try:
            answer = input(f"Approve these changes ({review.approval_digest}) for {branch}? [y/N] ")
        except EOFError:
            # Ctrl-D answers no; the prompt has no newline yet
            print()
            answer = "n"
        if answer.strip().lower() not in ("y", "yes"):
            raise Stop(1, "Not approved")
    elif digest != review.approval_digest:
        raise Stop(1, f"{branch}'s changes have the digest {review.approval_digest} now, not {digest}: they changed"
                      f" since the person saw them. Run plyline wait, show the person what it lists, and ask again")
    old = found.get(approval_ref)
    lines = [f"{path}: {name}" for path, name in review.tests.lost() + review.tests.markers + review.tests.hollow]
    if digest is not None:
        lines.append(RELAYED)
    note = git.note("\n".join([f"{risk.APPROVED} {review.approval_digest}", ""] + lines), parent=old)
    if git.push(f"{note}:{approval_ref}", leases=[(approval_ref, old)]) is not Push.OK:
        raise Stop(8, f"the approval of {branch} changed meanwhile, or {git.remote} can't be reached; try again")
    print(f"Approved {review.approval_digest}. If {branch} changes its tests again, it needs another approval.")
