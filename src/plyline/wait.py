"""wait: merges the current task into its base once the merge passes the checks, one task at a time per base.

Exit codes: 0 merged  2 a check failed  4 timed out  5 conflict  8 plyline failed or can't go on (the message says why)
            10 it loses tests or adds skip markers, and no person approved that  11 risky changes have no reason
With --for-approval it stays until a person approves instead of ending with 10.
"""
import contextlib
import os
import signal
import time
from pathlib import Path
from typing import Optional

from . import approval, deliver, newer, shared_history
from . import gate as gates
from .approval import APPROVALS, Unapproved, Vetted
from .batch_stack import batch_merge
from .errors import Stop
from .git import Git, GitError, Push
from .guard import invalid_checks
from .lock import Lock
from .settings import NO_CHECK, Settings
from .stats import clock
from .tasks import WORK, Record, clear_carried, current_task
from .wait_state import APPROVAL, CHECKING, WAITING, Reporter

# Seconds between looks at the remote after a push whose answer never came
CONFIRM_TRIES = 5
CONFIRM_WAIT = 2.0
# How long the remote may stay out of reach while waiting for the lock before the wait gives up with 8
OUTAGE_LIMIT = 300
# plyline.every may be 0, and a wait that stays for an approval, perhaps for hours, would then run git without a pause
SHORTEST = 0.5
# The exit status a shell, and the guard, give a command that isn't there
NOT_FOUND = 127
# Exit code for anything plyline itself can't do, as the cli names it
FAILED = 8
NEEDS_APPROVAL = 10
TELL = "tell the person who gave you the task"
# What the agent does when --head names another commit than the worktree or the branch is at
OTHER_COMMIT = [f"Next: stop and {TELL} both commits. Run plyline wait --head only with the commit they then release."]
GONE = [f"Next: unless this was your own doing, {TELL} what is gone, and stop."]
REPLACED = [f"Next: {TELL} that, and stop. Leave the branch and the record of the other task alone."]


def merge_message(branch, base, record: Optional[Record], vetted: Vetted, checks, batch=None):
    lines = [f"Merge {branch} into {base}", ""]
    if record is not None:
        lines += [record.title, ""] + [f"{key}: {value}" for key, value in record.fields.items() if key != "status"]
    if vetted.approval:
        lines.append(vetted.approval)
    lines += [f"check: {command}" for command in checks]
    if batch:
        lines.append(f"batch: {batch}")
    return "\n".join(lines)


class Waiter:
    def __init__(self, git: Git, settings: Settings, root, named=None, for_approval=False):
        self.git, self.settings = git, settings
        self.named = named  # the commit --head names, as given
        self.for_approval = for_approval  # whether to stay until a person approves instead of ending with 10
        self.pinned: Optional[str] = None  # its full id, once the worktree turned out to be at it
        self.landed: Optional[str] = None  # the task's commit this wait merged
        self.root = Path(root)
        self.branch = current_task(git)
        self.state = Reporter(git, self.branch)
        self.base = self.base_ref = None
        self.head_ref = f"refs/heads/{self.branch}"
        self.work_ref = f"{WORK}{self.branch}"
        self.approval_ref = f"{APPROVALS}{self.branch}"
        self.began: Optional[str] = None  # the task's record, as a commit, when this wait began
        self.vetted: Optional[Vetted] = None
        self.unchecked = False  # whether the merge ran without a check, which the agent then tells the person
        self.end = None  # when it has waited for its turn long enough, on the monotonic clock

    def look(self, lock: Lock):
        """Everything one look needs, in one read of the remote"""
        refs = self.git.remote_refs(self.base_ref, self.head_ref, self.work_ref, self.approval_ref, lock.ref)
        if self.base_ref not in refs:
            raise Stop(8, f"{self.base} doesn't exist on {self.git.remote}")
        self.state.head, self.state.task_gone = refs.get(self.head_ref), self.work_ref not in refs
        return refs

    def read(self, lock: Lock):
        refs = self.look(lock)
        self.git.fetch(*self.vetted_by(refs))
        return refs

    def vetted_by(self, refs):
        """Those of the refs that decide whether the task may merge"""
        deciding = (self.base_ref, self.head_ref, self.work_ref, self.approval_ref)
        return {ref: refs[ref] for ref in deciding if ref in refs}

    def pin(self):
        """Compares prefixes instead of asking git what --head means, since git would also take a branch or tag that
        has such a name"""
        if self.named is None:
            return
        local = self.git.out("rev-parse", "HEAD")
        if not local.startswith(self.named):
            raise Stop(8, f"this worktree is at {local}, and --head names {self.named}: this wait pushed and merged"
                          " nothing", OTHER_COMMIT)
        self.pinned = local

    def require_pinned(self, head):
        """Whoever named the commit hasn't seen another one, so the wait ends instead of merging that"""
        if self.pinned and head and head != self.pinned:
            raise Stop(8, f"{self.branch} is at {head} now, and --head names {self.pinned}: this wait merged nothing",
                       OTHER_COMMIT)

    def local_head(self):
        return self.pinned or self.git.out("rev-parse", "HEAD")

    def record(self, refs):
        sha = refs.get(self.work_ref)
        return Record.parse(self.git.message(sha)) if sha else None

    def vet(self, refs):
        """Reasons and approvals are settled before taking the lock, so nobody waits on a task that can't merge"""
        head = refs.get(self.head_ref)
        if head is None or (self.vetted and self.vetted.head == head):
            return
        self.vetted = None
        self.vetted = approval.vet(self.git, self.settings, self.branch, refs[self.base_ref], head, self.record(refs),
                                   refs.get(self.approval_ref), approval.UNDO_WITH_HEAD if self.named else approval.UNDO)

    def approved(self, lock: Lock, refs):
        """vet, but with --for-approval it lasts until a person approved the task or the task is gone. It holds no
        lock, so other tasks merge meanwhile, and the time doesn't count towards plyline.timeout. Returns the refs it
        went by"""
        began = listed = None
        while self.is_there(refs):
            self.require_pinned(refs.get(self.head_ref))
            try:
                self.vet(refs)
                break
            except Unapproved as lacking:
                if not self.for_approval:
                    raise
                began = began or time.monotonic()
                if lacking.digest != listed:
                    listed = lacking.digest
                    print(f"{lacking.message}\nWaiting for that approval; {self.branch} merges once it is there")
                refs = self.next_change(lock, refs, lacking)
        if began:
            self.end += time.monotonic() - began
        return refs

    def next_change(self, lock: Lock, refs, lacking: Unapproved):
        """The refs once one that decides whether the task may merge is no longer as given"""
        # Relative, so that a worktree removed and made again under the same name doesn't pass for the one this runs in
        marker = os.path.join(self.git.out("rev-parse", "--show-cdup"), ".git")
        while True:
            # Again after each look, since another wait of this task may have kept the state until it ended
            self.state.enter(APPROVAL, lacking.message, lacking.approved_sha, lacking.digest)
            time.sleep(max(SHORTEST, self.settings.every))
            if not os.path.exists(marker):
                raise Stop(FAILED, f"the worktree of {self.branch} is gone, so this wait can't go on", GONE)
            # However long the remote is out of reach, this holds up no other task
            with contextlib.suppress(GitError, OSError):
                now = self.look(lock)
                if self.vetted_by(now) == self.vetted_by(refs):
                    continue
                self.git.fetch(*self.vetted_by(now))
                if all(self.git.has(sha) for sha in self.vetted_by(now).values()):
                    return now

    def is_there(self, refs):
        """Whether the task this wait began with still has its branch and record. That they are gone matters only to a
        wait that may stay for long: any other finds out once it has the lock"""
        return not self.is_replaced(refs) and (
            not self.for_approval or (self.head_ref in refs and self.work_ref in refs))

    def is_replaced(self, refs):
        """Whether another task has the name now. Each update of a record has the one before as its parent, and only
        plyline start makes one without"""
        record = refs.get(self.work_ref)
        # One that couldn't be fetched tells nothing, and nothing merges without reading it
        return (record not in (None, self.began) and self.git.has(record)
                and not self.git.is_ancestor(self.began, record))

    def wait(self):
        if not self.settings.checks:
            raise Stop(8, "no check is set, so nothing would test the merge. Set one or more, run in order:\n"
                          '  git config --add plyline.check "<command that exits 0 when all is well>"\n'
                          "Or merge without checks, each merge marked as such: plyline init --no-check")
        if NO_CHECK in self.settings.checks and not self.settings.unchecked:
            raise Stop(8, f"plyline.check holds {NO_CHECK}, which means no check, beside other checks; keep one or the"
                          f" other: plyline init --check \"<command>\" or plyline init --no-check")
        invalid = invalid_checks(self.settings.checks)
        if invalid:
            raise Stop(8, "\n  ".join(["plyline.check holds a command that can't run as written:", *invalid])
                       + '\nplyline init --check "<command>" corrects it. That replaces every check, so it takes one'
                         " --check for each check to keep.",
                       [f"Next: {TELL} which check is wrong and why, and ask them to correct it with plyline init"
                        " --check. Don't change the setting yourself, and leave your task as it is; run"
                        f" {command(self.named, self.for_approval)} again once they say it's corrected."])
        if self.git.out("rev-parse", "--is-shallow-repository") == "true":
            raise Stop(8, "this clone is shallow, so the task's changes can't be compared with its base:"
                          " run git fetch --unshallow")
        self.pin()
        if not self.identify():
            return 0
        gates.require_free(self.git, self.base)
        self.require_committed()
        self.push_local_commits()
        lock = Lock(self.git, self.base, self.branch, self.settings.turn)
        self.end = time.monotonic() + self.settings.timeout
        waiting_said = False
        out_of_reach = None
        while self.has_time():
            # What the last wait left says that the task needs an approval, which holds until this one knows better
            if self.vetted or not self.for_approval:
                self.state.enter(WAITING)
            try:
                refs = self.read(lock)
                out_of_reach = None
            except GitError:
                # A moment without network shouldn't cost an agent its place; a long outage still ends the wait
                out_of_reach = out_of_reach or time.monotonic()
                if time.monotonic() - out_of_reach > OUTAGE_LIMIT:
                    raise
                self.pause()
                continue
            if self.merged_with_others(refs):
                return 0
            refs = self.approved(lock, refs)
            if not self.is_there(refs):
                return self.over(refs)
            self.state.enter(WAITING)
            self.line_up(refs)
            if not lock.acquire(refs.get(lock.ref)):
                if not waiting_said:
                    print(f"Another task is merging into {self.base}; waiting for the lock")
                    waiting_said = True
                self.pause()
                continue
            try:
                code = self.attempt(lock)
            finally:
                lock.release()
            if code is not None:
                return code
        return self.out_of_time(lock)

    # What batch_wait does differently, with plyline.batch on
    def has_time(self):
        return time.monotonic() < self.end

    def pause(self):
        """Between two looks at the remote"""
        time.sleep(self.settings.every)

    def line_up(self, refs):
        """Called with a task that may merge, before each try to get the lock"""

    def merged_with_others(self, refs):
        """Whether the wait of another task merged this one along with its own"""
        return False

    def out_of_time(self, lock: Lock):
        raise Stop(4, f"timed out after {self.settings.timeout / 60:.0f} minutes waiting to merge {self.branch}")

    def identify(self):
        """Sets the base the task's record names; False when the task already merged. Without a record the branch
        isn't a task, and merging it would delete it from the remote"""
        refs = self.git.remote_refs(self.head_ref, self.work_ref)
        self.state.head, self.state.task_gone = refs.get(self.head_ref), self.work_ref not in refs
        if self.work_ref in refs:
            self.git.fetch(self.work_ref)
            self.began = refs[self.work_ref]
            base = self.record(refs).fields.get("base")
            if not base:
                raise Stop(8, f"the record of {self.branch} names no integration branch")
            self.base, self.base_ref = base, f"refs/heads/{base}"
            self.state.base = base
            return True
        if self.head_ref not in refs:
            merged = self.merged_into()
            if merged:
                print(f"{self.branch} is already merged into {merged}")
                return False
        elif self.git.local and self.left_by_a_batch(refs[self.head_ref]):
            return False
        raise Stop(8, f"{self.branch} isn't a task registered with plyline start, so plyline wait won't merge it:"
                      f" run plyline wait in the worktree of your task")

    def merged_into(self):
        """The remote branch that holds the worktree's last commit, if any. The record, and the base it named, went
        away with the merge, so plyline.base is fetched and looked at first, then the branches whose commits this
        repo has, such as an integration branch another worktree of it merged into"""
        local = self.local_head()
        heads = self.git.remote_refs("refs/heads/*")
        first = f"refs/heads/{self.settings.base}"
        if first in heads:
            self.git.fetch(first)
        for ref in sorted(heads, key=lambda ref: ref != first):
            if self.git.is_ancestor(local, heads[ref]):
                return f"{ref[len('refs/heads/'):]} {heads[ref][:7]}"
        return None

    def left_by_a_batch(self, head):
        """Whether the wait of another task merged this one, and this task's own wait was killed before it deleted the
        branch, which with no remote only it could do"""
        heads = self.git.remote_refs("refs/heads/*")
        for ref in sorted(heads, key=lambda ref: ref != f"refs/heads/{self.settings.base}"):
            if batch_merge(self.git, heads[ref], head, self.branch):
                print(f"{self.branch} is already merged into {ref[len('refs/heads/'):]} {heads[ref][:7]}")
                self.landed = head
                self.delete_own_branch(head)
                return True
        return False

    def delete_own_branch(self, head):
        # The task has merged, whatever comes of its branch, which another wait of it may be deleting just now
        with contextlib.suppress(GitError):
            detached = self.detach_for_local_merge(head)
            if self.git.push(f":{self.head_ref}", leases=[(self.head_ref, head)]) is not Push.OK and detached:
                self.git.run("switch", "-q", self.branch)

    def require_committed(self):
        """wait merges commits only: changes left in the worktree would silently stay out of the merge"""
        changed = self.git.run("status", "--porcelain", "--untracked-files=no").stdout.splitlines()
        if changed:
            listed = "".join(f"\n  {line}" for line in changed)
            raise Stop(8, f"{self.branch} has changes that aren't committed, and plyline wait merges only commits:"
                          f"{listed}\nCommit them, or stash them{'.' if self.named else ', then run plyline wait again'}")
        untracked = self.git.run("ls-files", "--others", "--exclude-standard").stdout.splitlines()
        if untracked:
            listed = "".join(f"\n  {name}" for name in untracked)
            print(f"Left out of the merge, since git doesn't track them:{listed}")

    def push_local_commits(self):
        """What the agent committed but didn't push yet would otherwise be left out of the merge"""
        if self.git.local:
            return
        local = self.local_head()
        remote = self.git.remote_sha(self.head_ref)
        if remote is None or remote == local:
            return
        pushed, reason = self.git.push_with_reason(f"{self.pinned or 'HEAD'}:{self.head_ref}")
        if pushed is not Push.OK:
            if self.git.has(remote) and self.git.is_ancestor(remote, local):
                raise Stop(8, f"{self.git.remote} didn't take the commits of {self.branch}; git says:\n{reason}\n"
                              f"Fix what it names{'.' if self.named else ', then wait again'}")
            self.require_pinned(remote)
            raise Stop(8, f"{self.branch} on {self.git.remote} has commits this worktree lacks; pull them, then"
                          " wait again")
        print(f"Pushed {self.branch} {local[:7]}")

    def attempt(self, lock: Lock):
        """One try while holding the lock: an exit code, or None to queue again"""
        self.state.enter(CHECKING)
        refs = self.read(lock)
        if self.merged_with_others(refs):
            return 0
        if self.is_replaced(refs):
            return self.over(refs)
        base_sha, head = refs[self.base_ref], refs.get(self.head_ref)
        if head is None:
            return self.gone(base_sha)
        self.require_pinned(head)
        if self.vetted is None or self.vetted.head != head:
            return None  # the branch moved since it was vetted: vet it again before merging
        return self.merge(lock, refs)

    def merge(self, lock: Lock, refs):
        """Merges the vetted task, if the checks pass on that"""
        base_sha, head = refs[self.base_ref], refs[self.head_ref]
        record = self.record(refs)
        message = merge_message(self.branch, self.base, record, self.vetted, self.settings.checks)
        with gates.Gate(self.git, self.base) as gate:
            merged, conflicts = gate.merge(base_sha, head, message)
            if merged is None:
                raise Stop(5, "\n".join([f"{self.branch} conflicts with {self.base}",
                                         *newer.report(self.git, self.base, base_sha, head, conflicts)]))
            if self.settings.unchecked:
                print(f"Warning: plyline.check is none, so nothing tests {self.branch} {head[:7]} merged with"
                      f" {self.base} {base_sha[:7]}; the merge records that it ran no check")
                self.unchecked = True
                result = gate.check([], {}, lock.lost, self.branch)
            else:
                print(f"Checking {self.branch} {head[:7]} merged with {self.base} {base_sha[:7]}")
                result = self.check(gate, lock, base_sha, head)
        if result.lost_lock:
            print(f"{self.branch}: lost the lock while checking; queueing again")
            return None
        if not result.passed:
            self.state.failed_log = result.log
            merges = "".join(f"\n{line}" for line in newer.report(self.git, self.base, base_sha, head))
            raise Stop(2, f"check failed: {result.command}\nOutput: {result.log}\n{gates.tail(result.log)}{merges}"
                          + self.bootstrap_hint(result, base_sha))
        return self.land(lock, refs, merged)

    def check(self, gate: gates.Gate, lock: Lock, base_sha, head):
        env = {"PLYLINE_BASE": self.base, "PLYLINE_BRANCH": self.branch, "PLYLINE_BASE_SHA": base_sha,
               "PLYLINE_HEAD_SHA": head, "PLYLINE_ROOT": str(self.root)}
        return gate.check(self.settings.checks, env, lock.lost, self.branch)

    def bootstrap_hint(self, result, base_sha):
        """In a new repo the check may fail only because the task that brings what it runs hasn't merged yet, which
        the agent can't fix in its own task"""
        if result.status == NOT_FOUND:
            return ("\nThe check command was not found on the merge result. If another task brings it, that task has"
                    " to merge first; then run plyline wait again.")
        if not deliver.merged_through_wait(self.git, base_sha):
            return (f"\nNothing has merged into {self.base} through plyline wait yet. If the check command itself,"
                    f" such as its Makefile, script or test runner config, isn't on {self.base} yet, the task that"
                    " brings it has to merge first, and this one waits for it; then run plyline wait again.")
        return ""

    def gone(self, base_sha):
        """The branch is no longer there: fine if its last commit is already in the base"""
        if self.landed_elsewhere(base_sha):
            return 0
        raise Stop(8, f"{self.branch} is gone from {self.git.remote} without being merged into {self.base}")

    def landed_elsewhere(self, base_sha):
        local = self.local_head()
        landed = self.git.has(local) and self.git.is_ancestor(local, base_sha)
        if landed:
            print(f"{self.branch} is already merged into {self.base} {base_sha[:7]}")
        return landed

    def over(self, refs):
        """The task went away, or another one has its name: fine if another wait merged it before"""
        replaced = self.is_replaced(refs)
        # How this wait ends says nothing about the other task, which the state would show under the same name
        self.state.task_gone = self.state.task_gone or replaced
        # With no remote, a branch deleted by hand leaves the worktree without a commit
        if ((replaced or self.head_ref not in refs) and self.git.ok("rev-parse", "--verify", "-q", "HEAD")
                and self.landed_elsewhere(refs[self.base_ref])):
            return 0
        if replaced:
            raise Stop(FAILED, f"{self.branch} was dropped, and another task has its name now: this wait merged"
                               " nothing", REPLACED)
        if self.head_ref not in refs and self.work_ref not in refs:
            raise Stop(FAILED, f"{self.branch} was dropped: its branch and its record are gone from {self.git.remote}",
                       GONE)
        lost = "record" if self.head_ref in refs else "branch"
        raise Stop(FAILED, f"the {lost} of {self.branch} is gone from {self.git.remote}", GONE)

    def land(self, lock: Lock, refs, merged, tip=None, along=()):
        """Moves the base to the checked merge commit, and cleans up, in one push that holds only if nothing moved. tip
        is the last merge of a batch, and along has (refspec, (ref, lease)) for each other ref the push takes along"""
        tip = tip or merged
        lock.stop_heartbeat()
        if lock.lost.is_set():
            print(f"{self.branch}: lost the lock while checking; queueing again")
            return None
        head = refs[self.head_ref]
        refspecs = [f"{tip}:{self.base_ref}", f":{lock.ref}", *(refspec for refspec, _ in along)]
        leases = [(self.base_ref, refs[self.base_ref]), (lock.ref, lock.sha), *(lease for _, lease in along)]
        for ref in (self.head_ref, self.work_ref, self.approval_ref):
            if ref in refs:
                refspecs.append(f":{ref}")
                leases.append((ref, refs[ref]))
        detached = self.detach_for_local_merge(head)
        pushed, said = self.git.push_with_reason(*refspecs, leases=leases)
        if pushed is Push.FAILED:
            pushed = self.confirm(tip)
        if pushed is Push.OK:
            lock.sha = None  # the push took the lock away with it
            self.landed, self.state.merged = head, merged
            print(f"{self.branch} merged into {self.base} as {merged[:7]}")
            return 0
        if detached:
            self.git.run("switch", "-q", self.branch)
        if pushed is Push.REJECTED and self.unmoved(leases):
            return self.refused(said, along)
        print(f"{self.branch}: {self.base}, the branch or the lock moved before the merge landed; queueing again")
        return None

    def refused(self, said, along):
        """The remote turned the push down for a reason of its own"""
        raise Stop(8, f"{self.git.remote} refused to move {self.base} although nothing changed since it was read:"
                      f" a protected branch or a ruleset keeps pushes off it, and plyline wait pushes to it"
                      f" directly. Allow that, or merge into another integration branch"
                      + (f"\n{self.git.remote} said:\n{said}" if said else ""))

    def unmoved(self, leases):
        """Whether every ref the push leased is still as read, so the remote turned the push down for another reason"""
        now = self.git.remote_refs(*[ref for ref, _ in leases])
        return all(now.get(ref) == sha for ref, sha in leases)

    def detach_for_local_merge(self, head):
        """With no remote, git won't delete a branch a worktree has checked out, so this worktree lets go of it"""
        if not self.git.local or self.git.current_branch() != self.branch:
            return False
        if self.git.out("rev-parse", "HEAD") != head:
            return False  # new commits since the check: the lease on the branch turns this try down anyway
        self.git.run("switch", "-q", "--detach")
        return True

    def confirm(self, merged):
        """The push got no answer: look whether it landed before deciding"""
        for _ in range(CONFIRM_TRIES):
            time.sleep(CONFIRM_WAIT)
            try:
                return Push.OK if self.git.remote_sha(self.base_ref) == merged else Push.REJECTED
            except GitError:
                continue
        raise GitError(f"can't reach {self.git.remote} to learn whether the merge of {self.branch} landed")


def merge_base_command(waiter: Waiter):
    """How the agent brings the base into its branch from where the refs live"""
    git = waiter.git
    return f"git merge {waiter.base}" if git.local else f"git pull --no-rebase {git.remote} {waiter.base}"


def command(named, for_approval=False):
    return "plyline wait" + (f" --head {named}" if named else "") + (" --for-approval" if for_approval else "")


def approval_steps(named):
    return [f'Next: run plyline status "waiting: approval", and {TELL} what is listed and why each test goes or is'
            " skipped. Then run this in the background, and stop until it ends or they answer. It merges the task once"
            " their approval is recorded:",
            f"  {command(named, for_approval=True)}",
            "If they say no, end that command before you change the task: it merges whatever the branch holds as soon"
            " as nothing there needs an approval.",
            "If you can't run it in the background, stop until they answer, and run it once they approved."]


def steps_with_head(code, waiter: Optional[Waiter], named, for_approval):
    """next_steps for a wait that names its commit: a new commit goes back to whoever released this one, so the steps
    that take one end there instead of in another wait"""
    again = command(named, for_approval or code == NEEDS_APPROVAL)
    if code == FAILED:
        steps = [f"Next: fix what it names if that is yours to fix. Otherwise run {again} once more, and if it"
                 f" ends with 8 again, {TELL} and include the output."]
    elif code == 2:
        steps = ["Next: if your change caused it, fix it.",
                 f"If a task merged before yours caused it, merge {waiter.base} into your branch and fix it there:",
                 f"  {merge_base_command(waiter)}",
                 "If it looks unrelated to any change, such as a flaky test or one that depends on the machine, run"
                 f" {again} once more; if it fails again, {TELL} and include the output.",
                 "Don't change other tasks' tests to get through."]
    elif code == 5:
        steps = [f"Next: merge {waiter.base} into your branch and resolve the conflicts:",
                 f"  {merge_base_command(waiter)}"]
    elif code == NEEDS_APPROVAL:
        steps = approval_steps(named)
    else:
        steps = next_steps(code, waiter)
    return steps + until_released(named, for_approval or code == NEEDS_APPROVAL)


def until_released(named, for_approval):
    again = command(named, for_approval)
    return [f"To run plyline wait again without a new commit, use {again}.",
            f"After a new commit, don't run it yet: test and push it, {TELL} the new commit, and stop until"
            " they release it for --head."]


def next_steps(code, waiter: Optional[Waiter], named=None, for_approval=False):
    """What the agent does after wait ends with this code. Agents often read only the end of the output, so this
    comes last, after whichever message ended the wait. Only 8 can come before the waiter knows its task"""
    if named and code:
        return steps_with_head(code, waiter, named, for_approval)
    if code == FAILED:
        return ["Next: if what it names is yours to fix, such as uncommitted changes or commits on the remote branch"
                " your worktree lacks, fix it and run plyline wait again.",
                "Otherwise, such as when the remote refuses your commits because the token may not change workflow"
                f" files, run plyline wait once more, and if it ends with 8 again, {TELL} and include the output."]
    if code == 0:
        tell = (f"Next: {TELL} what to try now"
                + (", and that nothing tested the merge since plyline.check is none." if waiter.unchecked else "."))
        # Without either, the worktree's own commit was found merged
        merged = waiter.landed or waiter.pinned
        if merged:
            left = waiter.git.out("rev-parse", "HEAD")
            if not waiter.git.is_ancestor(left, merged):
                return [tell, f"The worktree is at {left}, which didn't merge: don't remove the worktree, and tell them"
                        " about that commit too. To merge it, start a new task and bring it there."]
        # A section start carried in and the task left untracked would stop git worktree remove
        top = clear_carried(waiter.git).cwd
        lines = [tell, "Then remove the worktree from outside it:", f"  git worktree remove {top}"]
        # With no remote the merge deleted the branch; otherwise the worktree still has its own copy checked out
        if waiter.git.ok("rev-parse", "--verify", "-q", f"refs/heads/{waiter.branch}"):
            lines.append(f"  git branch -D {waiter.branch}")
        return lines + ["To change something after this merged, start a new task."]
    if code == 2:
        return ["Next: if your change caused it, fix it, test, commit, push and run plyline wait again.",
                f"If a task merged before yours caused it, first merge {waiter.base} into your branch, then do the"
                f" same:", f"  {merge_base_command(waiter)}",
                "If it looks unrelated to any change, such as a flaky test or one that depends on the machine, run"
                f" plyline wait once more without changing anything; if it fails again, {TELL} and include the"
                " output.",
                "Don't change other tasks' tests to get through."]
    if code == 4:
        return [f"Next: {TELL} that plyline wait timed out waiting for its turn."]
    if code == 5:
        return [f"Next: merge {waiter.base} into your branch, resolve the conflicts, test, commit, push and run"
                f" plyline wait again:", f"  {merge_base_command(waiter)}"]
    if code == NEEDS_APPROVAL:
        return approval_steps(named)
    if code == 11:
        return ["Next, if the task needs these changes: write the reason for the person who reads the merge, and only"
                " what is true: what each change is for and, for each removed test, why it no longer applies.",
                "Another change to those files needs a new reason with the new digest."]
    return []


def _end(number, _frame):
    raise SystemExit(128 + number)


def print_times(waiter: Optional[Waiter]):
    """Where the time went, if a check ran. Before the next steps, since agents often read only the end"""
    checked = waiter.state.spent(CHECKING) if waiter else 0
    if checked and not waiter.unchecked:
        print(f"Waited {clock(waiter.state.spent(WAITING))} for the lock, checked for {clock(checked)}")


def share_history(git: Git, settings: Settings):
    """By now the task has merged or not, so nothing that goes wrong here may change how the wait ends"""
    if not settings.share_history or git.local:
        return
    try:
        shared_history.share(git)
    except (GitError, OSError, ValueError) as error:
        print(f"Couldn't share the history of this wait, which changes nothing about the task; the next wait sends it"
              f" along: {' '.join(str(error).split())}")


def waiter_class(settings: Settings):
    # With nothing to check, a batch would save nothing and only hold the first task up
    if not settings.batch or settings.unchecked:
        return Waiter
    from .batch_wait import BatchWaiter  # it builds on this module, so at the top they would wait for each other
    return BatchWaiter


def run(git: Git, settings: Settings, named=None, for_approval=False):
    # Ctrl-C unwinds through the finally blocks that stop the check and give the lock back; a plain kill must too,
    # or others wait plyline.turn seconds for a lock nobody holds
    signal.signal(signal.SIGTERM, _end)
    waiter = None
    try:
        waiter = waiter_class(settings)(git, settings, os.getcwd(), named, for_approval)
        with waiter.state:
            code = waiter.wait()
    except Stop as stop:
        print_times(waiter)
        share_history(git, settings)
        steps = stop.next_steps or next_steps(stop.code, waiter, named, for_approval)
        raise Stop(stop.code, "\n".join([stop.message, *steps]))
    except (GitError, ValueError) as error:
        print_times(waiter)
        # Worded as the cli words a failure it catches, so the steps can follow it
        steps = next_steps(FAILED, waiter, named, for_approval)
        raise Stop(FAILED, "\n".join([f"plyline failed: {error}", *steps]))
    print_times(waiter)
    share_history(git, settings)
    print("\n".join(next_steps(code, waiter)))
    return code
