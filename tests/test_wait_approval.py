"""wait --for-approval: stays until a person approves, without keeping any other task from merging"""
import contextlib
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from support import BASE, PYTHON, SRC, LockHolder, git, plyline_command, write
from test_list_waits import ListCase
from test_wait_state import B, DROP_THREE, LONG

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from plyline import risk, settings, wait_state  # noqa: E402
from plyline.dashboard.board import Stage  # noqa: E402
from plyline.git import Git  # noqa: E402

REASON = r"removes more tests than it adds \(removed 1, added 0\)"
ASKS = r"needs approval for \d+[sm]: " + REASON
FEWER_STILL = {"web/sum.test.js": None}
# Longer than a few looks at the remote, which are half a second apart at least
SOME_LOOKS = 2
# Stands in for the git that reads the refs for a look
HELD_LOOK = """#!/bin/sh
if [ -e "{hold}" ]; then
  : > "{held}"
  while [ -e "{hold}" ]; do sleep 0.05; done
fi
exec git upload-pack "$@"
"""


def looks_in(trace):
    """How many times the wait that writes this git trace has looked at the remote"""
    return trace.read_bytes().count(b"built-in: git ls-remote ")


class ForApprovalCase(ListCase):
    def staying(self, *args):
        """A task whose wait stays for an approval, that wait, and the digest to approve"""
        worktree, digest = self.lacks_approval()
        wait = self.background(worktree, "--for-approval", *args)
        self.until_phase("fewer", wait_state.APPROVAL)
        return worktree, wait, digest

    def approved(self, worktree, digest):
        self.assertExit(self.plyline(worktree, "approve", "fewer", "--digest", digest), 0)

    def ended(self, wait, code, text):
        out, _ = wait.communicate(timeout=LONG)
        self.assertEqual(wait.returncode, code, out)
        self.assertIn(text, out)
        return out

    def give_reason(self, worktree, stopped):
        digest = stopped.split('--risk "')[1].split()[0]
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest} the others cover it"), 0)

    def assertAsks(self):
        """That list and the dashboard both show it needs an approval and what for"""
        self.assertAdds("fewer", ASKS)
        row = self.on_dashboard("fewer")
        self.assertIs(row.stage, Stage.APPROVAL)
        self.assertRegex(row.note, REASON)

    def assertStillStays(self, wait):
        time.sleep(SOME_LOOKS)
        self.assertIsNone(wait.poll())
        self.assertAsks()

    def reason_for(self, worktree, head):
        """The digests of the reason and of the approval this commit needs"""
        here = Git(worktree)
        found = risk.review(here, git(worktree, "merge-base", self.beta, head), head, risk.RISK_PATHS,
                            settings.load(here).commands)
        return found.reason_digest, found.approval_digest

    def commit_aside(self, worktree, files):
        """A commit on top of the task's that its branch doesn't hold yet"""
        git(worktree, "switch", "-q", "--detach")
        sha = write(worktree, files, "not on the branch yet")
        git(worktree, "switch", "-q", "fewer")
        return sha

    @contextlib.contextmanager
    def between_looks(self):
        """Holds the wait's next look before it reads any ref until the block is done. Even one git update-ref changes
        several refs one after the other, and a look can come in between"""
        hold, held, script = (self.tmp / name for name in ("hold", "held", "held_look.sh"))
        # Only once, since a look can be running the script by the next time
        if not script.exists():
            script.write_bytes(HELD_LOOK.format(hold=hold.as_posix(), held=held.as_posix()).encode())
            git(self.main, "config", f"remote.{'.' if self.SELF else 'origin'}.uploadpack", f'sh "{script.as_posix()}"')
        if held.exists():
            held.unlink()
        hold.touch()
        try:
            self.until(held.exists, "the wait never looked again")
            yield
        finally:
            hold.unlink()

    def move(self, worktree, head, reason, approval):
        """The task's branch, the reason on its record and its approval change in one moment, so that no look of the
        wait finds only some of them changed"""
        here = Git(worktree, "." if self.SELF else "origin")
        here.fetch("refs/plyline/work/fewer")
        record = here.note(f"Task fewer\n\nscope: scope of fewer\nbase: {BASE}\nstatus: started\n"
                           f"risk: {reason} the others cover it", parent=self.sha("refs/plyline/work/fewer"))
        moved = {"refs/heads/fewer": head, "refs/plyline/work/fewer": record, "refs/plyline/approved/fewer": approval}
        if not self.SELF:
            git(worktree, "push", "-q", "-f", "origin",
                *(f"{sha}:refs/kept/{n}" for n, sha in enumerate(filter(None, moved.values()))))
        lines = [f"update {ref} {sha}\n" if sha else f"delete {ref}\n" for ref, sha in moved.items()]
        with self.between_looks():
            subprocess.run(["git", "update-ref", "--stdin"], cwd=self.store, check=True, input="".join(lines).encode())

    def base_sha(self):
        return self.sha(f"refs/heads/{BASE}")


class ForApprovalTest(ForApprovalCase):
    def test_it_merges_once_the_agent_records_the_approval(self):
        seeded = self.base_sha()
        worktree, wait, digest = self.staying()
        self.assertStillStays(wait)
        self.assertEqual(self.refs("refs/plyline/lock/"), {})
        self.assertEqual(self.base_sha(), seeded)
        self.approved(worktree, digest)
        out = self.ended(wait, 0, f"fewer merged into {BASE}")
        self.assertEqual(out.count("Tests removed:"), 1, out)
        self.assertIn(f"--digest {digest}", out)
        self.assertIn("  git worktree remove ", out)
        self.assertIn(f"approved: {digest} (1 test lost) by", git(self.store, "log", "-1", "--format=%B", BASE))
        self.assertBaseSound(seeded, 1)
        self.assertEqual(self.files(), {})

    @unittest.skipIf(sys.platform == "win32", "Windows has no pseudo terminal")
    def test_it_merges_once_a_person_approves_at_a_terminal(self):
        _, wait, _ = self.staying()
        self.assertExit(self.approve(self.main, "fewer"), 0)
        self.ended(wait, 0, f"fewer merged into {BASE}")
        self.assertNotIn("relayed", git(self.store, "log", "-1", "--format=%B", BASE))

    def test_another_task_merges_meanwhile_and_the_time_it_asks_since_stays(self):
        seeded = self.base_sha()
        worktree, wait, digest = self.staying()
        began = self.states()["fewer"].since
        self.assertExit(self.plyline(self.start("other", B), "wait"), 0, f"other merged into {BASE}")
        time.sleep(SOME_LOOKS)
        self.assertEqual(self.states()["fewer"].since, began)
        self.assertAsks()
        self.approved(worktree, digest)
        self.ended(wait, 0, f"fewer merged into {BASE}")
        self.assertBaseSound(seeded, 2)

    def test_the_time_it_stays_doesnt_count_as_waiting_for_its_turn(self):
        worktree, digest = self.lacks_approval()
        git(self.main, "config", "plyline.timeout", "8")
        wait = self.background(worktree, "--for-approval")
        self.until_phase("fewer", wait_state.APPROVAL)
        time.sleep(9)
        self.assertIsNone(wait.poll())
        with LockHolder(self.store):
            self.approved(worktree, digest)
            queued = self.until_phase("fewer", wait_state.WAITING)
            self.ended(wait, 4, "timed out")
            self.assertGreater(time.time() - queued.since, 2)

    def test_a_missing_reason_ends_it_at_once(self):
        worktree = self.start("fewer", {"test_lib.py": DROP_THREE})
        self.assertExit(self.plyline(worktree, "wait", "--for-approval"), 11, "plyline status --risk")

    def test_a_task_that_needs_no_approval_merges_as_without_the_option(self):
        self.assertExit(self.plyline(self.start("plain", B), "wait", "--for-approval"), 0, f"plain merged into {BASE}")

    def test_an_approval_that_is_there_already_merges_at_once(self):
        worktree, digest = self.lacks_approval()
        self.approved(worktree, digest)
        self.assertExit(self.plyline(worktree, "wait", "--for-approval"), 0, f"fewer merged into {BASE}")

    def test_nothing_is_compared_again_while_nothing_changes(self):
        worktree, digest = self.lacks_approval()
        trace = self.tmp / "trace"
        command, environ = plyline_command("wait", "--for-approval")
        with open(self.tmp / "out", "wb") as out:
            wait = subprocess.Popen(command, cwd=worktree, env={**environ, "GIT_TRACE": str(trace)}, stdout=out,
                                    stderr=subprocess.STDOUT)
            self.addCleanup(wait.kill)
            self.until_phase("fewer", wait_state.APPROVAL)

            def ran(name):
                return trace.read_bytes().count(f"built-in: git {name} ".encode())
            looks, compared = ran("ls-remote"), ran("diff")
            self.assertGreater(compared, 0)
            time.sleep(SOME_LOOKS)
            self.assertGreater(ran("ls-remote"), looks + 1)
            self.assertEqual(ran("diff"), compared)
            self.approved(worktree, digest)
            self.assertEqual(wait.wait(timeout=LONG), 0)

    def test_a_commit_that_leaves_the_tests_alone_keeps_the_approval_and_merges_too(self):
        worktree, wait, digest = self.staying()
        later = write(worktree, B, "more work")
        self.push(worktree)
        self.until_state("fewer", lambda state: state.head == later, "the wait never saw the new commit")
        self.assertAsks()
        self.approved(worktree, digest)
        self.ended(wait, 0, f"fewer merged into {BASE}")
        self.assertEqual(git(self.store, "rev-parse", f"{BASE}^2"), later)

    def test_a_commit_that_loses_more_tests_ends_it_and_needs_an_approval_of_its_own(self):
        seeded = self.base_sha()
        worktree, wait, digest = self.staying()
        write(worktree, FEWER_STILL, "fewer still")
        self.push(worktree)
        out = self.ended(wait, 11, "plyline status --risk")
        self.assertExit(self.plyline(worktree, "approve", "fewer", "--digest", digest), 1, "they changed")
        self.give_reason(worktree, out)
        wait = self.background(worktree, "--for-approval")
        self.until_phase("fewer", wait_state.APPROVAL)
        self.assertEqual(self.base_sha(), seeded)
        self.approved(worktree, out.split("--digest ")[-1].split()[0])
        self.ended(wait, 0, f"fewer merged into {BASE}")

    def test_an_approval_of_the_changes_before_a_new_commit_doesnt_count_nor_look_like_one(self):
        seeded = self.base_sha()
        worktree, digest = self.lacks_approval()
        self.approved(worktree, digest)
        write(worktree, FEWER_STILL, "fewer still")
        self.push(worktree)
        self.give_reason(worktree, self.plyline(worktree, "wait").out)
        wait = self.background(worktree, "--for-approval")
        state = self.until_phase("fewer", wait_state.APPROVAL)
        self.assertEqual(state.refused, self.sha("refs/plyline/approved/fewer"))
        self.assertNotIn(state.digest, (None, digest))
        time.sleep(SOME_LOOKS)
        self.assertIsNone(wait.poll())
        self.assertRegex(self.listed()[0], r"\| needs approval for ")
        self.assertIs(self.on_dashboard("fewer").stage, Stage.APPROVAL)
        self.assertEqual(self.base_sha(), seeded)
        out = self.plyline(worktree, "wait")
        self.assertExit(out, 10)
        self.approved(worktree, out.out.split("--digest ")[1].split()[0])
        self.ended(wait, 0, f"fewer merged into {BASE}")

    def test_an_approval_that_comes_with_a_commit_that_changes_more_doesnt_count(self):
        """All in one moment, so that no look sees the reason missing"""
        seeded = self.base_sha()
        worktree, wait, digest = self.staying()
        began = self.states()["fewer"].since
        later = self.commit_aside(worktree, FEWER_STILL)
        reason, approval = self.reason_for(worktree, later)
        given = Git(worktree).note(f"approved {digest}")
        self.move(worktree, later, reason, given)
        state = self.until_state("fewer", lambda state: state.refused == given,
                                 "the wait never turned the approval down")
        self.assertEqual((state.phase, state.since, state.head), (wait_state.APPROVAL, began, later))
        self.assertEqual(state.digest, approval)
        self.assertIs(self.on_dashboard("fewer").stage, Stage.APPROVAL)
        self.assertIsNone(wait.poll())
        self.assertEqual(self.base_sha(), seeded)
        if not self.SELF:
            git(worktree, "merge", "-q", "--ff-only", later)
        self.approved(worktree, approval)
        out = self.ended(wait, 0, f"fewer merged into {BASE}")
        # What there is to approve changed, so it was listed again
        self.assertEqual(out.count("Tests removed:"), 2, out)

    def test_a_commit_that_loses_tests_just_as_the_lock_is_taken_doesnt_merge(self):
        seeded = self.base_sha()
        worktree, wait, digest = self.staying()
        later = self.commit_aside(worktree, FEWER_STILL)
        if not self.SELF:
            git(worktree, "push", "-q", "origin", f"{later}:refs/kept/later")
        hook = self.store / ("hooks" if self.store == self.remote else ".git/hooks") / "post-receive"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_bytes('#!/bin/sh\nwhile read old new ref; do\n  case "$ref" in refs/plyline/lock/*)\n'
                         f'    git update-ref refs/heads/fewer {later} ;;\n  esac\ndone\n'.encode())
        hook.chmod(0o755)
        self.approved(worktree, digest)
        self.ended(wait, 11, "sum.test.js")
        self.assertEqual(self.base_sha(), seeded)
        self.assertEqual(self.refs("refs/plyline/lock/"), {})

    def test_a_commit_the_branch_goes_back_to_needs_the_approval_that_is_gone_by_then(self):
        worktree, digest = self.lacks_approval()
        first = git(worktree, "rev-parse", "HEAD")
        later = self.commit_aside(worktree, FEWER_STILL)
        self.approved(worktree, digest)
        with LockHolder(self.store):
            wait = self.background(worktree, "--for-approval")
            self.until_phase("fewer", wait_state.WAITING)
            self.move(worktree, later, self.reason_for(worktree, later)[0], self.sha("refs/plyline/approved/fewer"))
            self.until_phase("fewer", wait_state.APPROVAL)
            self.move(worktree, first, self.reason_for(worktree, first)[0], None)
            state = self.until_state("fewer", lambda state: state.head == first,
                                     "the wait never saw the branch go back")
            self.assertEqual((state.phase, state.refused), (wait_state.APPROVAL, None))
        self.assertStillStays(wait)
        self.approved(worktree, digest)
        self.ended(wait, 0, f"fewer merged into {BASE}")

    def test_it_pauses_between_looks_also_when_the_setting_asks_for_none(self):
        git(self.main, "config", "plyline.every", "0")
        worktree, _ = self.lacks_approval()
        trace = self.tmp / "trace"
        command, environ = plyline_command("wait", "--for-approval")
        with open(self.tmp / "out", "wb") as out:
            wait = subprocess.Popen(command, cwd=worktree, env={**environ, "GIT_TRACE": str(trace)}, stdout=out,
                                    stderr=subprocess.STDOUT)
            self.addCleanup(lambda: (wait.kill(), wait.wait()))
            self.until_phase("fewer", wait_state.APPROVAL)
            began, looks = time.monotonic(), looks_in(trace)
            time.sleep(SOME_LOOKS)
            looks = looks_in(trace) - looks
            most = (time.monotonic() - began) / 0.5 + 1
            # A killed wait could leave a git behind that still writes the trace while the folder is removed
            self.assertExit(self.plyline(worktree, "drop"), 0)
            wait.wait(timeout=LONG)
        self.assertLessEqual(looks, most)
        self.assertGreater(looks, 0)


class TaskGoneTest(ForApprovalCase):
    def test_dropping_the_task_ends_it_and_says_so(self):
        worktree, wait, _ = self.staying()
        self.assertExit(self.plyline(worktree, "drop"), 0)
        out = self.ended(wait, 8, "fewer was dropped")
        self.assertNotIn("plyline wait", out.split("fewer was dropped")[1])
        self.assertEqual((self.states(), self.files()), ({}, {}))

    def test_a_branch_deleted_by_hand_ends_it_even_while_another_task_has_the_lock(self):
        _, wait, _ = self.staying()
        with LockHolder(self.store):
            git(self.store, "update-ref", "-d", "refs/heads/fewer")
            self.ended(wait, 8, "the branch of fewer is gone from")

    def test_a_record_deleted_by_hand_ends_it(self):
        _, wait, _ = self.staying()
        git(self.store, "update-ref", "-d", "refs/plyline/work/fewer")
        self.ended(wait, 8, "the record of fewer is gone from")
        self.assertEqual(self.states(), {})

    @unittest.skipIf(sys.platform == "win32", "Windows removes no folder a process runs in")
    def test_a_worktree_removed_meanwhile_ends_it(self):
        worktree, wait, _ = self.staying()
        git(self.main, "worktree", "remove", "--force", str(worktree))
        self.ended(wait, 8, "the worktree of fewer is gone")

    def test_a_worktree_without_its_git_file_ends_it(self):
        """What is left of a worktree on Windows, which keeps the folder a process runs in"""
        worktree, wait, _ = self.staying()
        (worktree / ".git").unlink()
        self.ended(wait, 8, "the worktree of fewer is gone")


class ForApprovalWithRemoteTest(ForApprovalCase):
    def test_a_task_another_clone_merges_meanwhile_ends_it_well(self):
        worktree, wait, digest = self.staying()
        other = self.clone("other")
        git(other, "switch", "-q", "fewer")
        # A remote out of reach for the first wait lets the other one merge before it looks again
        url = git(worktree, "remote", "get-url", "origin")
        git(worktree, "remote", "set-url", "origin", str(self.tmp / "gone.git"))
        self.approved(other, digest)
        self.assertExit(self.plyline(other, "wait"), 0)
        git(worktree, "remote", "set-url", "origin", url)
        self.ended(wait, 0, f"fewer is already merged into {BASE}")
        self.assertEqual(self.files(), {})

    def test_it_outlasts_a_remote_out_of_reach_for_longer_than_a_queued_wait_does(self):
        worktree, digest = self.lacks_approval()
        script = self.tmp / "impatient.py"
        script.write_bytes(f"import sys\nsys.path.insert(0, {str(SRC)!r})\n"
                           "from plyline import cli, wait\nwait.OUTAGE_LIMIT = 0.5\nsys.exit(cli.main())\n".encode())
        wait = subprocess.Popen([PYTHON, str(script), "wait", "--for-approval"], cwd=worktree, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)
        self.addCleanup(lambda: (wait.kill(), wait.communicate()))
        self.until_phase("fewer", wait_state.APPROVAL)
        url = git(worktree, "remote", "get-url", "origin")
        git(worktree, "remote", "set-url", "origin", str(self.tmp / "gone.git"))
        time.sleep(3)
        self.assertIsNone(wait.poll())
        git(worktree, "remote", "set-url", "origin", url)
        self.assertStillStays(wait)
        self.approved(worktree, digest)
        self.ended(wait, 0, f"fewer merged into {BASE}")


class InterruptedTest(ForApprovalCase):
    def end_wait(self, wait, how):
        how()
        wait.wait(timeout=LONG)
        # Windows lets a dead process's locks go a moment later
        self.until_state("fewer", lambda state: not state.running, "the wait still counts as running")

    def assertNeedsAnotherWait(self, worktree, digest):
        self.approved(worktree, digest)
        self.assertAddsNothing("fewer")
        row = self.on_dashboard("fewer")
        self.assertIs(row.stage, Stage.IDLE)
        self.assertIn("approved, plyline wait has to run again", row.note)
        self.assertExit(self.plyline(worktree, "wait", "--for-approval"), 0, f"fewer merged into {BASE}")

    def test_a_killed_wait_leaves_the_task_asking_until_it_is_approved(self):
        worktree, wait, digest = self.staying()
        self.end_wait(wait, wait.kill)
        self.assertAsks()
        self.assertNeedsAnotherWait(worktree, digest)

    @unittest.skipIf(sys.platform == "win32", "Windows has no SIGTERM to send: terminating a process there is a kill")
    def test_a_terminated_wait_leaves_the_task_asking_too(self):
        worktree, wait, digest = self.staying()
        self.end_wait(wait, wait.terminate)
        self.assertEqual(wait.returncode, 143)
        self.assertAsks()
        self.assertNeedsAnotherWait(worktree, digest)

    def test_a_wait_run_after_a_killed_one_stays_again(self):
        worktree, wait, digest = self.staying()
        pid = self.states()["fewer"].pid
        self.end_wait(wait, wait.kill)
        again = self.background(worktree, "--for-approval")
        self.until_phase("fewer", wait_state.APPROVAL, other_than=pid)
        self.assertAsks()
        self.approved(worktree, digest)
        self.ended(again, 0, f"fewer merged into {BASE}")

    def test_a_second_wait_takes_over_what_shows_once_the_first_is_killed(self):
        worktree, first, digest = self.staying()
        pid = self.states()["fewer"].pid
        git(self.main, "config", "plyline.every", "3")
        trace = self.tmp / "trace"
        with mock.patch.dict(os.environ, {"GIT_TRACE": str(trace)}):
            second = self.background(worktree, "--for-approval")
        self.assertIn("removes more tests", second.stdout.readline())
        # It says what it waits for before it first reports its state, so only a later look comes after that
        looks = looks_in(trace)
        self.until(lambda: looks_in(trace) > looks, "the second wait never looked again")
        first.kill()
        first.wait()
        state = self.until_phase("fewer", wait_state.APPROVAL, other_than=pid)
        self.assertTrue(state.running)
        self.approved(worktree, digest)
        self.assertIs(self.on_dashboard("fewer").stage, Stage.QUEUED)
        self.ended(second, 0, f"fewer merged into {BASE}")

    def test_an_approval_the_wait_hasnt_seen_yet_shows_as_queued(self):
        worktree, digest = self.lacks_approval()
        git(self.main, "config", "plyline.every", str(LONG))
        wait = self.background(worktree, "--for-approval")
        self.until_phase("fewer", wait_state.APPROVAL)
        self.approved(worktree, digest)
        self.assertAdds("fewer", r"waited \d+s for the lock")
        row = self.on_dashboard("fewer")
        self.assertIs(row.stage, Stage.QUEUED)
        self.assertEqual(self.states()["fewer"].phase, wait_state.APPROVAL)
        self.end_wait(wait, wait.kill)


class ForApprovalHeadTest(ForApprovalCase):
    def test_the_first_wait_names_the_command_to_leave_running_with_the_commit(self):
        worktree, _ = self.lacks_approval()
        head = git(worktree, "rev-parse", "HEAD")
        result = self.plyline(worktree, "wait", "--head", head)
        self.assertExit(result, 10, f"\n  plyline wait --head {head} --for-approval\n")
        self.assertIn(f"without a new commit, use plyline wait --head {head} --for-approval.", result.out)

    def test_it_merges_the_named_commit_once_approved(self):
        worktree, digest = self.lacks_approval()
        head = git(worktree, "rev-parse", "HEAD")
        wait = self.background(worktree, "--for-approval", "--head", head)
        self.until_phase("fewer", wait_state.APPROVAL)
        self.approved(worktree, digest)
        self.ended(wait, 0, f"fewer merged into {BASE}")
        self.assertEqual(git(self.store, "rev-parse", f"{BASE}^2"), head)

    def test_another_commit_on_the_branch_ends_it_with_both(self):
        seeded = self.base_sha()
        worktree, digest = self.lacks_approval()
        head = git(worktree, "rev-parse", "HEAD")
        wait = self.background(worktree, "--for-approval", "--head", head)
        self.until_phase("fewer", wait_state.APPROVAL)
        later = write(worktree, B, "made after the review")
        self.push(worktree)
        out = self.ended(wait, 8, later)
        self.assertIn(head, out)
        self.assertIn("tell the person who gave you the task both commits", out.splitlines()[-1])
        self.assertEqual(self.base_sha(), seeded)

    def test_a_wait_with_both_options_names_both_to_run_again(self):
        worktree = self.start("fewer", {"test_lib.py": DROP_THREE})
        head = git(worktree, "rev-parse", "HEAD")
        result = self.plyline(worktree, "wait", "--head", head, "--for-approval")
        self.assertExit(result, 11, f"use plyline wait --head {head} --for-approval.")


class OldStateTest(ForApprovalCase):
    def test_a_state_an_older_plyline_wrote_still_shows(self):
        self.lacks_approval()
        path = self.state_file()
        left = json.loads(path.read_text(encoding="utf-8"))
        del left["refused"], left["digest"]
        path.write_bytes(json.dumps(left).encode())
        self.assertIsNone(self.states()["fewer"].digest)
        self.assertAsks()


class ForApprovalInOneRepoTest(ForApprovalTest):
    SELF = True


class TaskGoneInOneRepoTest(TaskGoneTest):
    SELF = True


class InterruptedInOneRepoTest(InterruptedTest):
    SELF = True


class ForApprovalHeadInOneRepoTest(ForApprovalHeadTest):
    SELF = True


if __name__ == "__main__":
    unittest.main()
