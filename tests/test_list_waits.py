"""What plyline list adds to a task's line about its wait: how long it waits for the lock, or why the last one ended"""
import itertools
import json
import sys
import time
import unittest
from pathlib import Path

from support import BASE, SRC, LockHolder, git, write
from test_wait_state import A, B, DROP_THREE, FAILS, LONG, StateCase

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import test_dashboard_board as made  # noqa: E402
from plyline import overview, settings, wait_state, wait_status  # noqa: E402
from plyline.dashboard.board import Stage, build  # noqa: E402
from plyline.dashboard.claude_source import Snapshot  # noqa: E402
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

    def failed(self, branch="broken"):
        """A task whose check just failed"""
        worktree = self.start(branch, FAILS)
        self.assertExit(self.plyline(worktree, "wait"), 2)
        return worktree

    def lacks_approval(self):
        """A task whose wait just ended for want of an approval, and the digest to approve"""
        worktree = self.start("fewer", {"test_lib.py": DROP_THREE})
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
        for wait in waits:
            out, _ = wait.communicate(timeout=LONG)
            self.assertEqual(wait.returncode, 0, out)
        self.assertEqual(self.listed(), ["nothing in progress"])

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
        worktree = self.failed()
        with LockHolder(self.store):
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
            self.until(lambda: not self.states()["killed"].running, "the killed wait still counts as running")
            self.assertAdds("killed", f"plyline wait was killed while waiting for the lock, since {AGE} ago")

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
        self.assertEqual(self.listed(), ["nothing in progress"])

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
        self.rewrite(reason="check\x1b[2J failed\r\n[merging] x\x07\x9b31m \u202eodd\ud800", log="/tmp/a\x1b]0;hi\x07\nb")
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
            self.background(waiting)
            self.until_phase("late", wait_state.WAITING)
            lines = self.listed()
            git_here = Git(self.main)
            read_at = time.time()
            found = overview.read(git_here, settings.load(git_here))
            waits = wait_state.read(self.common)
            rows = build(found, read_at, waits, Snapshot((), None, 0), time.time(), LONG * LONG, LONG).tasks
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
                    for phase in (made.WAITING, made.CHECKING) for running in (True, False))]
        locks = [(), *((made.held(holder, acquired=acquired),) for holder, acquired in
                       ((None, None), ("feat/login", ago(500)), ("feat/login", ago(300)), ("feat/login", ago(10)),
                        ("feat/search", ago(500))))]
        stages = set()
        for task, state, held, read_at in itertools.product(tasks, states, locks, (made.NOW, ago(350))):
            waits = [state] if state else []
            row = made.build([task], waits, locks=held, read_at=read_at).tasks[0]
            stages.add(row.stage)
            known = made.Overview([task], [], list(held), [])
            lock = wait_status.current_locks(known, {state.branch: state for state in waits}, read_at).get(task.base)
            self.assertSame(row, wait_status.told(task, state, lock, read_at, made.NOW), state)
        self.assertEqual(stages, {Stage.APPROVAL, Stage.FAILED, Stage.QUEUED, Stage.CHECKING, Stage.IDLE})


if __name__ == "__main__":
    unittest.main()
