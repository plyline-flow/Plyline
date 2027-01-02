"""plyline wait with plyline.batch on: the wait that gets the base's lock takes the other tasks in line along, so that
one check covers all of them and one push merges them.

Each wait still vets its own task, queues for the lock and ends with its own exit code. A batch of one is a plain wait.
"""
import contextlib
import secrets
import time
from typing import Dict, List, Optional

from . import approval, batching, gate as gates, overview, wait_state, wait_status
from .approval import APPROVALS
from .batch_line import Entry, Line
from .batch_stack import Member, Merged, batch_merge, stack
from .changes import changed_files
from .errors import Stop
from .git import Git, GitError
from .lock import Lock
from .newer import EVERYTHING, cut
from .settings import Settings
from .tasks import WORK, Record
from .wait import SHORTEST, TELL, Waiter, command, merge_message, until_released
from .wait_state import WAITING

# Of one task, in the message about a batch that failed. The agents look there for who broke the check
MOST_FILES = 20


def refs_of(branch):
    """Those that decide whether the task may merge, and go away when it does"""
    return [f"refs/heads/{branch}", f"{WORK}{branch}", f"{APPROVALS}{branch}"]


def without_status(git: Git, sha):
    record = Record.parse(git.message(sha))
    return record.title, {key: value for key, value in record.fields.items() if key != "status"}


def at_work(git: Git, settings: Settings, base):
    """The branches of the tasks for this base that may be ready soon: not those that are stalled or need a person"""
    refs = git.remote_refs(f"{WORK}*", f"{APPROVALS}*", "refs/heads/*")
    known = {}
    overview.bring(git, refs, [ref for branch in overview.task_branches(refs) for ref in refs_of(branch)], known)
    notes = overview.read_notes(git, refs, known)
    read_at = time.time()
    tasks = [task for task in (overview.read_task(refs, known, notes, branch)
                               for branch in overview.task_branches(refs))
             if task and task.base == base and read_at - task.changed <= settings.stale]
    tasks, states = wait_status.with_history(git, tasks, wait_state.read(git.common_dir()), {})
    states = wait_status.current_states(tasks, states)
    return {task.branch for task in tasks
            if wait_status.asked_since(task, states.get(task.branch), None, read_at)[0] is None}


class BatchWaiter(Waiter):
    line: Optional[Line] = None  # once the base is known
    alone = False  # whether the remote turned a batch of this wait down, so that it takes no other task along any more

    def wait(self):
        try:
            return super().wait()
        finally:
            if self.line:
                self.line.leave()

    def identify(self):
        found = super().identify()
        if self.base:
            self.line = Line(self.git, self.base, self.branch, self.began)
        return found

    # In line, while another wait has the lock

    def line_up(self, refs):
        if self.head_ref in refs and self.work_ref in refs:
            self.line.join(refs[self.head_ref])

    def has_time(self):
        # Whoever checks this task's commit would have to check the others again without it
        return super().has_time() or self.line.is_checked()

    def out_of_time(self, lock: Lock):
        # Between the last look and now, the batch may have come to its end
        self.hear()
        with contextlib.suppress(GitError):
            if self.merged_with_others(self.read(lock)):
                return 0
        return super().out_of_time(lock)

    def pause(self):
        until = time.monotonic() + self.settings.every
        while not self.hear():
            left = until - time.monotonic()
            if left <= 0:
                break
            time.sleep(min(left, batching.LOOK))

    def hear(self):
        """Whether another wait says it merged this task, which the remote then shows. Ends this wait when the check of
        their batch failed"""
        verdict = self.line.verdict()
        if verdict is None:
            return False
        if not verdict.merged:
            self.state.failed_log = verdict.log
            raise Stop(2, verdict.message, self.steps_after_failure())
        self.line.forget_verdict()
        return True

    def merged_with_others(self, refs):
        """Goes by the commit this wait stood in line with, since the worktree may be further by now"""
        entry = self.line.entry
        if self.work_ref in refs and not self.is_replaced(refs):
            if entry and refs.get(self.head_ref) != entry.head:
                self.line.leave()  # until the new commit is vetted
            return False
        # While another wait of the same task stands in line, this one doesn't
        head = entry.head if entry else self.vetted.head if self.vetted else refs.get(self.head_ref)
        merge = head and batch_merge(self.git, refs[self.base_ref], head, self.branch)
        if not merge:
            return False
        self.state.task_gone = True  # also when another task has the name by now
        self.landed = head
        if entry is None:
            # The other one counts the merge and, with no remote, deletes the branch
            print(f"{self.branch} is already merged into {self.base} {refs[self.base_ref][:7]}")
            return True
        self.state.merged = merge
        if self.git.local and self.work_ref not in refs and refs.get(self.head_ref) == entry.head:
            self.delete_own_branch(entry.head)
        print(f"{self.branch} merged into {self.base} as {merge[:7]}")
        return True

    # With the lock

    def attempt(self, lock: Lock):
        if self.hear():
            return None
        # A task that went away before it stood in line has nothing to wait for
        if self.line.joined and not self.alone and not self.settled(lock):
            return None
        return super().attempt(lock)

    def company(self) -> List[Entry]:
        return [entry for entry in self.line.others() if entry.branch != self.branch]

    def settled(self, lock: Lock):
        """Gives tasks that are about to be ready the time to join; False when the lock got lost meanwhile"""
        began, looked, busy, said = time.monotonic(), None, set(), False
        while not lock.lost.is_set():
            company = self.company()
            joined = [self.line.joined, *(entry.joined for entry in company)]
            # A clock that was set back must not make this last longer than LONGEST
            left = min(max(joined) + batching.SETTLE - time.time(), min(joined) + batching.LONGEST - time.time(),
                       began + batching.LONGEST - time.monotonic())
            if left <= 0:
                return True
            if looked is None or time.monotonic() - looked > max(SHORTEST, self.settings.every):
                with contextlib.suppress(GitError):
                    busy = at_work(self.git, self.settings, self.base)
                looked = time.monotonic()
            if not busy - {self.branch, *(entry.branch for entry in company)}:
                return True
            if not said:
                said = True
                print("Giving the other tasks in progress a few seconds to join this merge")
            time.sleep(min(left, batching.LOOK))
        print(f"{self.branch}: lost the lock before checking; queueing again")
        return False

    def merge(self, lock: Lock, refs):
        base_sha, batch = refs[self.base_ref], secrets.token_hex(4)
        entries = {} if self.alone else {entry.branch: entry for entry in self.company()}
        others = self.ready(base_sha, entries, batch) if entries else []
        if others:
            own = self.member(self.branch, self.record(refs), refs, self.vetted, batch)
            try:
                merges, result = self.check_together(lock, base_sha, [own, *others], entries)
                if merges:
                    return self.end_together(lock, refs, merges, result, entries)
            finally:
                self.line.set_checking([])
        return super().merge(lock, refs)

    def member(self, branch, record: Record, refs: Dict[str, str], vetted: approval.Vetted, batch):
        return Member(branch, vetted.head, record, {ref: refs[ref] for ref in refs_of(branch) if ref in refs},
                      merge_message(branch, self.base, record, vetted, self.settings.checks, batch))

    def ready(self, base_sha, entries: Dict[str, Entry], batch) -> List[Member]:
        """The tasks in line that may merge, by what the remote says and not their own waits. The others stay in line,
        and their own waits tell them why once they have the lock"""
        refs = self.git.remote_refs(*(ref for branch in entries for ref in refs_of(branch)))
        self.git.fetch(*refs)
        found = []
        for branch, entry in entries.items():
            head_ref, work_ref, approval_ref = refs_of(branch)
            if refs.get(head_ref) != entry.head or work_ref not in refs:
                continue
            with contextlib.suppress(Stop, GitError):
                record = Record.parse(self.git.message(refs[work_ref]))
                if record.fields.get("base") == self.base and self.git.is_ancestor(entry.began, refs[work_ref]):
                    vetted = approval.vet(self.git, self.settings, branch, base_sha, entry.head, record,
                                          refs.get(approval_ref))
                    found.append(self.member(branch, record, refs, vetted, batch))
        return found

    def check_together(self, lock: Lock, base_sha, members: List[Member], entries: Dict[str, Entry]):
        """(the merges, the result of their check), or ([], None) when this task has to merge alone. Has the gate no
        longer than that, or a push that hangs would keep whoever takes the lock over out of it"""
        with gates.Gate(self.git, self.base) as gate:
            merges, left = stack(gate, self.git, base_sha, members)
            if len(merges) < 2:
                return [], None
            for member in left:
                print(f"Left {member.branch} out, since it doesn't merge with the others; its own wait goes on")
            named = ", ".join(f"{merged.member.branch} {merged.member.head[:7]}" for merged in merges)
            print(f"Checking {len(merges)} tasks together, merged with {self.base} {base_sha[:7]}: {named}")
            self.line.set_checking(self.waits_of(merges, entries))
            # The last merge as the head, so that a check that looks only at what changed sees all of them
            return merges, self.check(gate, lock, base_sha, merges[-1].commit)

    def waits_of(self, merges: List[Merged], entries: Dict[str, Entry]):
        """The entries of the other waits in the batch"""
        return [entries[merged.member.branch] for merged in merges if merged.member.branch != self.branch]

    def end_together(self, lock: Lock, refs, merges: List[Merged], result: gates.CheckResult, entries: Dict[str, Entry]):
        waits = self.waits_of(merges, entries)
        if result.lost_lock:
            print(f"{self.branch}: lost the lock while checking; queueing again")
            return None
        if not result.passed:
            self.fail_together(result, refs[self.base_ref], merges, waits)
        return self.land_together(lock, refs, merges, waits)

    def refused(self, said, along):
        """In a batch it can be the ref of one task that the remote keeps, such as a protected branch it won't delete,
        so each then finds out by itself"""
        if not along:
            return super().refused(said, along)
        self.alone = True
        print(f"{self.git.remote} refused to merge these tasks together; {self.branch} now merges on its own"
              + (f"\n{self.git.remote} said:\n{said}" if said else ""))
        return None

    def fail_together(self, result: gates.CheckResult, base_sha, merges: List[Merged], waits: List[Entry]):
        message = "\n".join([f"check failed: {result.command}", f"Output: {result.log}", gates.tail(result.log),
                             f"The check ran once for these {len(merges)} tasks together, and none of them merged."
                             " What each changes:", *(line for merged in merges for line in self.described(merged))]
                            ) + self.bootstrap_hint(result, base_sha)
        for entry in [*waits, *self.own_entries()]:
            self.line.tell(entry, merged=False, message=message, log=str(result.log))
        self.state.failed_log = result.log
        raise Stop(2, message, self.steps_after_failure())

    def own_entries(self):
        """Another wait of this same task, if it stands in line in place of this one"""
        return [entry for entry in self.line.others() if entry.branch == self.branch]

    def described(self, merged: Merged):
        member = merged.member
        try:
            files = sorted(changed_files(self.git, merged.before, merged.commit, EVERYTHING))
        except GitError as error:
            files = [f"(plyline can't tell: {error})"]
        return [f"  {member.branch} {member.head[:7]}: {member.record.title}",
                *(f"    {line}" for line in cut(files, MOST_FILES) or ["(no files)"])]

    def steps_after_failure(self):
        again = command(self.named, self.for_approval)
        fix = "fix it in your branch" + ("." if self.named else f", test, commit, push and run {again} again.")
        return ["Next: work out from the output which of these tasks broke the check. The agent of each got this message.",
                f"If yours did, alone or together with another, {fix}",
                f"If another task did, leave its files and tests to its agent, and run {again} once more without"
                f" changing anything; if it fails again, {TELL} and include the output.",
                *(until_released(self.named, self.for_approval) if self.named else [])]

    def land_together(self, lock: Lock, refs, merges: List[Merged], waits: List[Entry]):
        """land, for all of them or, when one of them may no longer merge, for none"""
        members = [merged.member for merged in merges]
        now = self.git.remote_refs(self.base_ref, *(ref for member in members for ref in member.refs),
                                   *(f"{APPROVALS}{member.branch}" for member in members))
        self.git.fetch(*(ref for ref in now if ref.startswith(WORK)))
        there = {(entry.token, entry.head) for entry in self.company()}
        moved = [member.branch for member in members if not self.is_as_checked(member, now)]
        moved += [entry.branch for entry in waits if (entry.token, entry.head) not in there
                  and entry.branch not in moved]
        if moved:
            print(f"{', '.join(moved)} changed or stopped waiting during the check; queueing again")
            return None
        along = []
        for member in members:
            if member.branch == self.branch:
                continue
            for ref in refs_of(member.branch):
                if ref in now:
                    # git deletes no branch that another worktree has checked out, as with no remote. Its own wait
                    # does that, and until then the lease makes sure that this one didn't move
                    keep = self.git.local and ref.startswith("refs/heads/")
                    along.append((f"{now[ref] if keep else ''}:{ref}", (ref, now[ref])))
        own = next(merged for merged in merges if merged.member.branch == self.branch)
        # The base and the lock are still leased as they were when the check began
        code = self.land(lock, {**now, self.base_ref: refs[self.base_ref]}, own.commit, merges[-1].commit, along)
        if code == 0:
            others = [f"{merged.member.branch} as {merged.commit[:7]}" for merged in merges if merged is not own]
            print(f"Merged in the same batch: {', '.join(others)}")
            for entry in [*waits, *self.own_entries()]:
                self.line.tell(entry, merged=True)
        return code

    def is_as_checked(self, member: Member, now):
        """Whether the task's commit, its approval and its record, but for the status, are still those that were vetted"""
        was = dict(member.refs)
        record = f"{WORK}{member.branch}"
        before, after = was.pop(record), now.get(record)
        if after is None or was != {ref: now[ref] for ref in refs_of(member.branch) if ref in now and ref != record}:
            return False
        # One that couldn't be fetched tells nothing
        return before == after or (self.git.has(after)
                                   # Without this one before it, it is the record of another task with the name
                                   and self.git.is_ancestor(before, after)
                                   and without_status(self.git, before) == without_status(self.git, after))
