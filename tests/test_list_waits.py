"""What plyline list adds to a task's line about its wait: how long it waits for the lock, or why the last one ended"""
import contextlib
import io
import itertools
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from support import BASE, EMPTY_TREE, SRC, LockHolder, git, write
from test_wait_state import A, B, DROP_THREE, FAILS, LONG, StateCase

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import test_dashboard_board as made  # noqa: E402
from plyline import overview, settings, tasks, wait_state, wait_status  # noqa: E402
from plyline.dashboard.background_git import BackgroundGit  # noqa: E402
from plyline.dashboard.board import Stage, build  # noqa: E402
from plyline.dashboard.claude_source import Snapshot  # noqa: E402
from plyline.dashboard.feed import Feed  # noqa: E402
from plyline.git import Git  # noqa: E402

AGE = r"\d+[sm]"


class ListCase(StateCase):
    def listed(self, where=None, **options):
        result = self.plyline(where or self.main, "list", **options)
        self.assertExit(result, 0)
        return result.out.splitlines()

    def plain(self, branch, status="started"):
        """The whole line of a task list has nothing to add to"""
        return f"[in progress] {branch} -> {BASE} | Task {branch} | scope of {branch} | {status} | idle 0m"

    def assertAdds(self, branch, pattern, status="started"):
        """That list prints one line for the only task, with the pattern as its last field"""
        line, *rest = [line for line in self.listed() if not line.startswith("[merging]")]
        self.assertEqual(rest, [])
        start = f"{self.plain(branch, status)} | "
        self.assertEqual(line[:len(start)], start)
        self.assertRegex(line[len(start):], f"^{pattern}$")

    def assertAddsNothing(self, branch, status="started"):
        self.assertEqual(self.listed(), [self.plain(branch, status)])

    def state_file(self):
        path, = (self.common / "plyline" / "waits").glob("*.json")
        return path

    def rewrite(self, **fields):
        """Changes fields of the only state on this machine"""
        path = self.state_file()
        path.write_text(json.dumps({**json.loads(path.read_text()), **fields}))

    def listed_when(self, act):
        """What list prints when this happens just after it looked at the remote"""
        here, printed = Git(self.main, "." if self.SELF else "origin"), io.StringIO()
        look, pending = here.remote_refs, [act]

        def late(*patterns):
            refs = look(*patterns)
            pending.pop()()
            return refs
        with mock.patch.object(here, "remote_refs", late), contextlib.redirect_stdout(printed):
            tasks.list_tasks(here, settings.load(here))
        self.assertEqual(pending, [])
        return printed.getvalue().splitlines()

    def on_dashboard(self, branch, where=None):
        """The dashboard's row of the task"""
        here = BackgroundGit(where or self.main, "." if self.SELF else "origin")
        feed = Feed(here, settings.load(here))
        self.addCleanup(feed.stop)
        feed.read_remote()
        feed.read_local()
        self.assertEqual((feed.look.trouble, feed.look.local_trouble), (None, None))
        row, = [row for row in feed.look.board.tasks if row.branch == branch]
        return row

    def start_early(self, branch, files):
        """A task from an hour ago with a commit from now, so that a wait can have ended some minutes ago"""
        with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": f"@{int(time.time()) - 3600} +0000"}):
            worktree = self.start(branch)
        write(worktree, files, f"work of {branch}")
        self.push(worktree)
        return worktree

    def finish(self, *waits):
        """Lets the waits merge. One killed at the end of the test could leave a git at work in the folder that goes"""
        for wait in waits:
            out, _ = wait.communicate(timeout=LONG)
            self.assertEqual(wait.returncode, 0, out)

    def failed(self, branch="broken"):
        """A task whose check just failed"""
        worktree = self.start_early(branch, FAILS)
        self.assertExit(self.plyline(worktree, "wait"), 2)
        return worktree

    def lacks_approval(self):
        """A task whose wait just ended for want of an approval, and the digest to approve"""
        worktree = self.start_early("fewer", {"test_lib.py": DROP_THREE})
        digest = self.plyline(worktree, "wait").out.split('--risk "')[1].split()[0]
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest} three is covered by two"), 0)
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 10)
        return worktree, result.out.split("--digest ")[1].split()[0]


class ListWaitsTest(ListCase):
    def test_a_person_sees_which_task_waits_and_behind_whom_while_two_waits_run(self):
        self.hold_checks()
        a, b = self.start("feat/a", A), self.start("feat/b", B)
        waits = [self.background(a)]
        self.until_phase("feat/a", wait_state.CHECKING)
        waits.append(self.background(b))
        self.until_phase("feat/b", wait_state.WAITING)
        # From a worktree of the clone it looks the same
        for where in (self.main, a):
            first, second, merging = self.listed(where)
            self.assertEqual((first, merging), (self.plain("feat/a"), f"[merging] feat/a into {BASE}"))
            self.assertRegex(second, rf"^.*\| idle 0m \| waited {AGE} for the lock, behind feat/a$")
        self.let_go()
        self.finish(*waits)
        self.assertEqual(self.listed(), [f"nothing in progress; tasks merge into {BASE}"])

    def test_a_failed_check_shows_with_its_log_and_how_long_ago_until_a_new_commit(self):
        worktree = self.failed()
        self.rewrite(since=time.time() - 6 * 60 - 5)
        line, = self.listed()
        self.assertRegex(line, r"\| idle 0m \| last wait failed 6m ago: check failed: .*check\.py; log: \S")
        self.assertIn("FAIL is there", Path(line.split("; log: ")[1]).read_text())
        write(worktree, {"FAIL": None}, "fixed")
        self.push(worktree)
        self.assertAddsNothing("broken")

    def test_waiting_again_replaces_the_old_failure(self):
        # A list that reads a lock while it is renewed can't name who holds it
        git(self.main, "config", "plyline.turn", str(LONG))
        worktree = self.failed()
        with LockHolder(self.store, renew=False):
            wait = self.background(worktree)
            self.until_phase("broken", wait_state.WAITING)
            self.assertAdds("broken", f"waited {AGE} for the lock, behind someone-else")
        self.until_phase("broken", wait_state.ENDED)
        out, _ = wait.communicate(timeout=LONG)
        self.assertEqual(wait.returncode, 2, out)
        self.assertAdds("broken", f"last wait failed {AGE} ago: check failed: .*")

    def test_a_conflict_shows_without_the_name_the_line_begins_with(self):
        a, b = self.start("a", {"lib.py": "a = 1\n"}), self.start("b", {"lib.py": "b = 1\n"})
        git(self.main, "config", "--replace-all", "plyline.check", f'"{sys.executable}" -c "pass"')
        self.assertExit(self.plyline(a, "wait"), 0)
        self.assertExit(self.plyline(b, "wait"), 5)
        self.assertAdds("b", f"last wait failed {AGE} ago: conflicts with {BASE}")

    def test_a_killed_wait_shows_as_killed(self):
        worktree = self.start("killed", B)
        with LockHolder(self.store):
            wait = self.background(worktree)
            self.until_phase("killed", wait_state.WAITING)
            wait.kill()
            wait.wait()
            # Windows lets a dead process's locks go a moment later
            self.until_state("killed", lambda state: not state.running, "the killed wait still counts as running")
            self.assertAdds("killed", f"plyline wait was killed while waiting for the lock, since {AGE} ago")

    def test_a_wait_behind_the_lock_its_killed_run_left_says_so(self):
        git(self.main, "config", "plyline.turn", str(LONG))
        self.hold_checks()
        worktree = self.start("again", B)
        killed = self.background(worktree)
        pid = self.until_phase("again", wait_state.CHECKING).pid
        killed.kill()
        killed.wait()
        wait = self.background(worktree)
        self.until_phase("again", wait_state.WAITING, other_than=pid)
        self.assertAdds("again", f"waited {AGE} for the lock, still taken by its own last wait")
        git(self.store, "update-ref", "-d", f"refs/plyline/lock/{BASE}")
        self.let_go()
        self.finish(wait)

    def test_a_check_whose_lock_another_task_took_says_who_has_it(self):
        # So long that the wait doesn't find out itself while this looks
        git(self.main, "config", "plyline.turn", str(4 * LONG))
        self.hold_checks()
        worktree = self.start("robbed", B)
        wait = self.background(worktree)
        self.until_phase("robbed", wait_state.CHECKING)
        with LockHolder(self.store, renew=False):
            self.assertAdds("robbed", "lost the lock, behind someone-else")
        self.let_go()
        self.finish(wait)

    def test_a_wait_that_nobody_is_known_to_hold_up_only_says_how_long(self):
        git(self.main, "config", "plyline.turn", str(LONG))
        worktree = self.start("late", B)
        with LockHolder(self.store, renew=False) as holder:
            nameless = git(self.store, "commit-tree", EMPTY_TREE, "-m", "lock:", env=holder.env)
            git(self.store, "update-ref", holder.ref, nameless)
            wait = self.background(worktree)
            self.until_phase("late", wait_state.WAITING)
            self.assertAdds("late", f"waited {AGE} for the lock")
        self.finish(wait)

    def test_a_check_that_began_since_the_look_at_the_remote_is_not_said_to_wait(self):
        self.hold_checks()
        worktree = self.start("quick", B)

        waits = []

        def begin():
            waits.append(self.background(worktree))
            self.until_phase("quick", wait_state.CHECKING)
        self.assertEqual(self.listed_when(begin), [self.plain("quick")])
        self.let_go()
        self.finish(*waits)

    def test_a_failure_of_a_commit_newer_than_the_look_at_the_remote_shows(self):
        worktree = self.start("quick", B)

        def fail():
            write(worktree, FAILS, "broke it")
            self.assertExit(self.plyline(worktree, "wait"), 2)
        line, = self.listed_when(fail)
        self.assertRegex(line, rf" \| last wait failed {AGE} ago: check failed: ")

    def test_a_status_that_asks_after_a_failed_wait_shows_for_how_long(self):
        worktree = self.failed()
        self.assertExit(self.plyline(worktree, "status", "waiting: approval"), 0)
        self.assertAdds("broken", f"needs approval for {AGE}", status="waiting: approval")

    def test_a_task_without_a_wait_on_this_machine_reads_as_before(self):
        worktree = self.start("feat/a", A)
        self.assertAddsNothing("feat/a")
        self.assertExit(self.plyline(worktree, "status", "waiting: approval"), 0)
        self.assertAddsNothing("feat/a", status="waiting: approval")

    def test_another_clone_shows_nothing_about_the_wait(self):
        self.failed()
        self.assertEqual(self.listed(self.clone("other")), [self.plain("broken")])

    def test_a_state_whose_task_is_gone_shows_nowhere(self):
        self.failed()
        git(self.store, "update-ref", "-d", "refs/plyline/work/broken")
        self.assertTrue(self.state_file().exists())
        self.assertEqual(self.listed(), [f"nothing in progress; tasks merge into {BASE}"])

    def test_it_looks_at_the_remote_once_and_fetches_nothing_it_has(self):
        worktree, digest = self.lacks_approval()
        self.assertExit(self.plyline(worktree, "approve", "fewer", "--digest", digest), 0)
        trace = self.tmp / "trace"
        self.listed(env={"GIT_TRACE": str(trace)})
        ran = [line.split("built-in: git ")[1].split()[0] for line in trace.read_text().splitlines()
               if "built-in: git " in line]
        self.assertEqual((ran.count("ls-remote"), ran.count("fetch")), (1, 0), ran)


class ListApprovalTest(ListCase):
    def test_a_missing_approval_shows_what_it_is_for_until_a_person_gives_it(self):
        worktree, digest = self.lacks_approval()
        reason = r"removes more tests than it adds \(removed 1, added 0\)"
        self.assertAdds("fewer", f"needs approval for {AGE}: {reason}")
        self.rewrite(since=time.time() - 8 * 60 - 5)
        self.assertAdds("fewer", f"needs approval for 8m: {reason}")
        self.assertExit(self.plyline(worktree, "approve", "fewer", "--digest", digest), 0)
        self.assertAddsNothing("fewer")


class ListApprovalInOneRepoTest(ListApprovalTest):
    SELF = True


class ListApprovalElsewhereTest(ListCase):
    def test_an_approval_given_in_another_clone_counts_here(self):
        _, digest = self.lacks_approval()
        self.assertExit(self.plyline(self.clone("other"), "approve", "fewer", "--digest", digest), 0)
        self.assertAddsNothing("fewer")


class ApprovalAfterMoreUpdatesTest(ListCase):
    """An approval answers what was asked before it. An update of the record that asks nothing changes nothing"""
    ASKS = "waiting: approval"

    def update(self, worktree, *args):
        # git keeps whole seconds, and here it matters what came first
        time.sleep(1.1)
        self.assertExit(self.plyline(worktree, *args), 0)

    def approved(self):
        """A task that asked for the approval its wait lacked, and got it"""
        worktree, digest = self.lacks_approval()
        self.update(worktree, "status", self.ASKS)
        self.assertAsks("fewer")
        self.update(worktree, "approve", "fewer", "--digest", digest)
        self.assertAsksNothing("fewer")
        return worktree

    def assertAsks(self, branch):
        self.assertAdds(branch, f"needs approval for {AGE}(: .*)?", status=self.ASKS)
        self.assertIs(self.on_dashboard(branch).stage, Stage.APPROVAL)

    def assertAsksNothing(self, branch):
        self.assertNotIn("needs approval", self.listed()[0])
        self.assertIsNot(self.on_dashboard(branch).stage, Stage.APPROVAL)

    def test_a_reason_worded_better_after_the_approval_asks_for_no_other(self):
        worktree = self.approved()
        self.update(worktree, "status", "--risk", "1a2b3c4d worded better")
        self.assertAddsNothing("fewer", status=self.ASKS)
        self.assertIs(self.on_dashboard("fewer").stage, Stage.IDLE)

    def test_a_reason_for_a_new_risky_file_asks_for_no_approval(self):
        worktree = self.approved()
        write(worktree, {".github/w.yml": "x\n"}, "a new workflow")
        self.push(worktree)
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 11)
        failed = f"last wait failed {AGE} ago: changes files whose reason goes on record before it merges.*"
        self.assertAdds("fewer", failed, status=self.ASKS)
        self.update(worktree, "status", "--risk", result.out.split('--risk "')[1].split()[0] + " it runs the tests")
        self.assertAdds("fewer", failed, status=self.ASKS)
        self.assertIs(self.on_dashboard("fewer").stage, Stage.FAILED)
        self.assertExit(self.plyline(worktree, "wait"), 0)

    def test_asking_again_after_the_approval_shows_again(self):
        worktree = self.approved()
        self.update(worktree, "status", self.ASKS)
        self.assertAsks("fewer")
        self.update(worktree, "status", "--risk", "1a2b3c4d worded better")
        self.assertAsks("fewer")

    def test_a_wait_that_lacks_another_approval_shows_again(self):
        worktree = self.approved()
        write(worktree, {"web/sum.test.js": None}, "fewer still")
        self.push(worktree)
        time.sleep(1.1)
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 11)
        self.update(worktree, "status", "--risk", result.out.split('--risk "')[1].split()[0] + " not needed")
        self.assertExit(self.plyline(worktree, "wait"), 10)
        self.assertAsks("fewer")

    def test_another_clone_sees_on_its_dashboard_whether_the_approval_is_still_lacking(self):
        worktree = self.start("asks", B)
        self.assertExit(self.plyline(worktree, "status", self.ASKS), 0)
        self.update(worktree, "status", "--risk", "1a2b3c4d a reason")
        other = self.clone("other")
        row = self.on_dashboard("asks", other)
        self.assertIs(row.stage, Stage.APPROVAL)
        # Since it asked, which the reason came a second after
        self.assertLess(row.since, int(git(self.store, "log", "-1", "--format=%ct", "refs/plyline/work/asks")))
        time.sleep(1.1)
        note = git(self.store, "commit-tree", EMPTY_TREE, "-m", "approved 1a2b3c4d", env={
            "GIT_AUTHOR_NAME": "a person", "GIT_AUTHOR_EMAIL": "a@example.invalid",
            "GIT_COMMITTER_NAME": "a person", "GIT_COMMITTER_EMAIL": "a@example.invalid"})
        git(self.store, "update-ref", "refs/plyline/approved/asks", note)
        self.update(worktree, "status", "--risk", "1a2b3c4d worded better")
        self.assertIs(self.on_dashboard("asks", other).stage, Stage.IDLE)

    def test_an_approval_in_the_second_the_agent_asked_counts(self):
        worktree, digest = self.lacks_approval()
        at = {"GIT_COMMITTER_DATE": f"@{int(time.time())} +0000"}
        self.assertExit(self.plyline(worktree, "status", self.ASKS, env=at), 0)
        self.assertExit(self.plyline(worktree, "approve", "fewer", "--digest", digest, env=at), 0)
        self.assertAddsNothing("fewer", status=self.ASKS)
        self.assertIs(self.on_dashboard("fewer").stage, Stage.IDLE)


class SameNameAgainTest(ListCase):
    """A task dropped and started again in another clone, which leaves this clone's state of the first one"""

    def again(self, branch, seconds):
        """The new task begins this long after the old one's wait ended"""
        other = self.clone("other")
        git(other, "switch", "-q", branch)
        self.assertExit(self.plyline(other, "drop"), 0)
        git(other, "switch", "-q", "main")
        git(other, "branch", "-D", branch)
        date = f"@{int(self.states()[branch].since) + seconds} +0000"
        self.assertExit(self.plyline(other, "start", branch, f"Task {branch}", f"scope of {branch}",
                                     env={"GIT_COMMITTER_DATE": date}), 0)
        return other.parent / "other-worktrees" / branch

    def test_what_the_first_one_needed_says_nothing_about_the_second(self):
        self.lacks_approval()
        self.assertIs(self.on_dashboard("fewer").stage, Stage.APPROVAL)
        self.rewrite(since=time.time() - 10)
        again = self.again("fewer", 1)
        self.assertAddsNothing("fewer")
        self.assertIs(self.on_dashboard("fewer").stage, Stage.IDLE)
        # The task's age is that of its first record, however many followed
        self.assertExit(self.plyline(again, "status", "writing"), 0)
        self.assertAddsNothing("fewer", status="writing")
        self.assertIs(self.on_dashboard("fewer").stage, Stage.IDLE)

    def test_a_wait_that_ended_in_the_second_its_task_began_counts(self):
        """git keeps whole seconds, so a task begun just before its wait never looks younger than that"""
        self.failed()
        self.rewrite(head=None)
        again = self.again("broken", 0)
        self.assertAdds("broken", f"last wait failed {AGE} ago: check failed: .*")
        time.sleep(1.1)
        self.assertExit(self.plyline(again, "status", "writing"), 0)
        self.assertAdds("broken", f"last wait failed {AGE} ago: check failed: .*", status="writing")
        self.assertIs(self.on_dashboard("broken").stage, Stage.FAILED)

    def test_a_status_after_the_failure_does_not_make_the_task_new(self):
        worktree = self.failed()
        self.rewrite(since=time.time() - 0.01)
        time.sleep(1.1)
        self.assertExit(self.plyline(worktree, "status", "looking into it"), 0)
        self.assertAdds("broken", f"last wait failed {AGE} ago: check failed: .*", status="looking into it")
        self.assertIs(self.on_dashboard("broken").stage, Stage.FAILED)

    def test_many_tasks_take_one_more_git_command_and_no_fetch(self):
        for branch in ("one", "two", "three"):
            worktree = self.start(branch)
            self.leave_a_failure(branch)
            if branch == "one":
                before = self.commands()
            time.sleep(1.1)
            self.assertExit(self.plyline(worktree, "status", "looking into it"), 0)
        self.assertEqual(len([line for line in self.listed() if "last wait failed" in line]), 3)
        after = self.commands()
        self.assertEqual(len(after), len(before) + 1, (before, after))
        self.assertNotIn("fetch", after)

    def commands(self):
        trace = self.tmp / f"trace-{time.monotonic_ns()}"
        self.listed(env={"GIT_TRACE": str(trace)})
        return [line.split("built-in: git ")[1].split()[0] for line in trace.read_text().splitlines()
                if "built-in: git " in line]


class ReadOnlyTest(ListCase):
    """Whoever may read the files but not write them"""

    def test_waits_that_run_never_look_killed(self):
        self.hold_checks()
        a, b = self.start("a", A), self.start("b", B)
        waits = [self.background(a)]
        self.until_phase("a", wait_state.CHECKING)
        waits.append(self.background(b))
        self.until_phase("b", wait_state.WAITING)
        for path in (self.common / "plyline" / "waits").glob("*.lock"):
            os.chmod(path, 0o444)
            self.addCleanup(lambda path=path: path.exists() and os.chmod(path, 0o644))
        first, second, _ = self.listed()
        self.assertEqual(first, self.plain("a"))
        self.assertRegex(second, rf"\| waited {AGE} for the lock, behind a$")
        self.assertEqual([self.on_dashboard(name).stage for name in ("a", "b")], [Stage.CHECKING, Stage.QUEUED])
        for path in (self.common / "plyline" / "waits").glob("*.lock"):
            os.chmod(path, 0o644)
        self.let_go()
        self.finish(*waits)

    def test_a_killed_wait_still_shows_as_killed(self):
        worktree = self.start("killed", B)
        with LockHolder(self.store):
            wait = self.background(worktree)
            self.until_phase("killed", wait_state.WAITING)
            wait.kill()
            wait.wait()
            self.until_state("killed", lambda state: not state.running, "the killed wait still counts as running")
        lock, = (self.common / "plyline" / "waits").glob("*.lock")
        os.chmod(lock, 0o444)
        self.addCleanup(os.chmod, lock, 0o644)
        self.assertAdds("killed", "plyline wait was killed .*")

    def test_a_wait_nobody_can_tell_about_shows_only_once_it_ended(self):
        self.failed()
        # Nobody can open a folder as a file, not even root
        self.state_file().with_suffix(".lock").mkdir()
        self.assertAdds("broken", "last wait failed .*")
        self.rewrite(phase=wait_state.WAITING, code=None, reason=None, log=None)
        self.assertAddsNothing("broken")
        self.assertIs(self.on_dashboard("broken").stage, Stage.IDLE)


class BrokenStateTest(ListCase):
    def test_a_state_that_cant_be_read_changes_nothing(self):
        self.failed()
        good = json.loads(self.state_file().read_text())
        for name, text in {"empty": "", "half": json.dumps(good)[:20], "missing": "{}", "nested": "[" * 100_000,
                           "no phase": json.dumps({**good, "phase": "dancing"}),
                           "never": json.dumps({**good, "since": float("nan")}),
                           "forever": json.dumps({**good, "since": float("-inf")}),
                           "too long ago": json.dumps({**good, "since": -10 ** 400})}.items():
            with self.subTest(name):
                self.state_file().write_text(text)
                self.assertAddsNothing("broken")
        self.state_file().write_bytes(b"\xff\xfe\x00")
        self.assertAddsNothing("broken")

    def test_control_characters_never_reach_the_terminal(self):
        self.failed()
        self.rewrite(reason="check\x1b[2J failed\r\n[merging] x\x07\x9b31m \u202eodd\ud800",
                     log="/tmp/a\x1b]0;hi\x07\nb")
        self.assertAdds("broken", rf"last wait failed {AGE} ago: check failed \[merging\] x odd; log: /tmp/a b")

    def test_a_reason_the_output_cant_hold_doesnt_end_the_list(self):
        self.failed()
        self.rewrite(reason="檢查失敗 it broke", log=None)
        line, = self.listed(env={"PYTHONIOENCODING": "ascii"})
        self.assertRegex(line, rf"last wait failed {AGE} ago: .+ it broke$")


class SameAsDashboardTest(ListCase):
    """The dashboard and list tell the same from the same data"""
    SAYS = {Stage.APPROVAL: "needs approval", Stage.FAILED: ("last wait failed", "plyline wait was killed"),
            Stage.QUEUED: ("waited", "lost the lock")}

    def assertSame(self, row, said, state):
        # Without a state all there is to tell is the status, which list shows anyway
        if state is None or row.stage not in self.SAYS:
            self.assertIn(said, (None, ""), row)
        else:
            self.assertTrue((said or "").startswith(self.SAYS[row.stage]), (said, row))

    def test_in_a_repo_with_a_task_of_each_kind(self):
        self.failed()
        self.lacks_approval()
        self.start("idle")
        waiting = self.start("late", B)
        with LockHolder(self.store):
            wait = self.background(waiting)
            self.until_phase("late", wait_state.WAITING)
            lines = self.listed()
            git_here = Git(self.main)
            read_at = time.time()
            found = overview.read(git_here, settings.load(git_here))
            waits = wait_state.read(self.common)
            rows = build(found, read_at, waits, Snapshot((), None, 0), time.time(), LONG * LONG, LONG).tasks
        self.finish(wait)
        self.assertEqual({row.branch: row.stage for row in rows},
                         {"broken": Stage.FAILED, "fewer": Stage.APPROVAL, "late": Stage.QUEUED, "idle": Stage.IDLE})
        said = {line.split()[2]: line.partition(" | idle 0m")[2][3:] for line in lines if " | " in line}
        states = {state.branch: state for state in waits}
        for row in rows:
            with self.subTest(row.branch):
                self.assertSame(row, said[row.branch], states.get(row.branch))
                self.assertIn(row.reason.partition(", so")[0].partition(" ")[2] if row.reason else "", said[row.branch])

    def test_whatever_the_state_the_lock_and_the_task_say(self):
        ago = made.ago
        tasks = [made.task(head=head, status=status, recorded=ago(recorded), approval=approval)
                 for head, status, recorded, approval in itertools.product(
                     ("aaa", "bbb", None), ("", "waiting: approval"), (400, 60),
                     (None, made.Approval("p1", None), made.Approval("p1", ago(300)), made.Approval("p1", ago(30))))]
        states = [None, *(made.wait(made.ENDED, code, since=ago(300) + 0.5) for code in (1, 2, 5, 10, 130)),
                  *(made.wait(phase, running=running, since=ago(300) + 0.5)
                    for phase in (made.WAITING, made.CHECKING) for running in (True, False)),
                  *(made.wait(wait_state.APPROVAL, running=running, since=ago(300) + 0.5, refused=refused)
                    for running in (True, False) for refused in (None, "p1"))]
        locks = [(), *((made.held(holder, acquired=acquired),) for holder, acquired in
                       ((None, None), ("feat/login", ago(500)), ("feat/login", ago(300)), ("feat/login", ago(10)),
                        ("feat/search", ago(500))))]
        stages = set()
        for task, state, held, read_at in itertools.product(tasks, states, locks, (made.NOW, ago(350))):
            waits = [state] if state else []
            row = made.build([task], waits, locks=held, read_at=read_at).tasks[0]
            stages.add(row.stage)
            known = made.Overview([task], [], list(held), [])
            current = wait_status.current_states([task], waits)
            state = current.get(task.branch)
            lock = wait_status.current_locks(known, current, read_at).get(task.base)
            self.assertSame(row, wait_status.told(task, state, lock, read_at, made.NOW), state)
        self.assertEqual(stages, {Stage.APPROVAL, Stage.FAILED, Stage.QUEUED, Stage.CHECKING, Stage.IDLE})


if __name__ == "__main__":
    unittest.main()
