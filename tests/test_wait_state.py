"""The files plyline wait keeps on this machine about each task's wait: what they say, when they go, and that a wait
does the same without them"""
import contextlib
import json
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

from support import BASE, PYTHON, SRC, TESTS, LockHolder, PlylineTest, git, plyline_command, write

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from plyline import wait_state  # noqa: E402
from plyline.git import Git  # noqa: E402

A = {"feature_a.py": "def main(): pass\n"}
B = {"feature_b.py": "def main(): pass\n"}
FAILS = {"FAIL": "x"}
DROP_THREE = TESTS.replace("    def test_three(self):\n        self.assertEqual(1, 1)\n\n", "")
LONG = 60


class StateCase(PlylineTest):
    @property
    def common(self):
        return self.main / ".git"

    def states(self):
        return {state.branch: state for state in wait_state.read(self.common)}

    def files(self):
        """What the folder holds, with the time each file was last written"""
        return {path.name: path.stat().st_mtime_ns for path in (self.common / "plyline" / "waits").glob("*")}

    def until(self, holds, what):
        deadline = time.monotonic() + LONG
        while not holds():
            self.assertLess(time.monotonic(), deadline, f"{what}; the states are {self.states()}")
            time.sleep(0.05)

    def until_state(self, branch, holds, what):
        """The first state of the branch that this holds for. A look can find none, such as before the wait first
        writes one"""
        seen = []

        def there():
            state = self.states().get(branch)
            seen.append(state)
            return state is not None and holds(state)
        self.until(there, what)
        return seen[-1]

    def until_phase(self, branch, phase, other_than=None):
        return self.until_state(branch, lambda state: state.phase == phase and state.pid != other_than,
                                f"{branch} never got to {phase}")

    def hold_checks(self, then_exit=0):
        """Makes every check last until let_go() is called, and then end with this code"""
        self.go = self.tmp / "go"
        script = self.tmp / "held_check.py"
        script.write_text("import os, time\n"
                          f"end = time.monotonic() + {2 * LONG}\n"
                          f"while not os.path.exists({str(self.go)!r}) and time.monotonic() < end:\n"
                          "    time.sleep(0.05)\n"
                          f"raise SystemExit({then_exit})\n")
        git(self.main, "config", "--add", "plyline.check", f'"{PYTHON}" "{script}"')

    def let_go(self):
        self.go.write_text("")

    def background(self, worktree, *args):
        command, environ = plyline_command("wait", *args)
        process = subprocess.Popen(command, cwd=worktree, env=environ, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True)

        def end():
            process.kill()
            process.communicate()
        self.addCleanup(end)
        return process

    def leave_a_failure(self, branch):
        """What a wait that failed leaves, without running one"""
        with self.assertRaises(ValueError), wait_state.Reporter(Git(self.main), branch):
            raise ValueError(f"{branch} failed")

    def assertEnded(self, branch, code, reason, worktree=None):
        state = self.states()[branch]
        self.assertEqual((state.phase, state.code, state.running), (wait_state.ENDED, code, False), state)
        self.assertIn(reason, state.reason)
        self.assertEqual(len(state.reason.splitlines()), 1, state)
        self.assertLess(abs(time.time() - state.since), LONG)
        if worktree:
            self.assertEqual((state.base, state.head), (BASE, git(worktree, "rev-parse", "HEAD")))
        return state


class WaitStateTest(StateCase):
    def test_a_person_sees_who_checks_and_who_waits_and_nothing_once_both_merged(self):
        self.hold_checks()
        a, b = self.start("feat/a", A), self.start("feat/b", B)
        began = time.time()
        first = self.background(a)
        checking = self.until_phase("feat/a", wait_state.CHECKING)
        second = self.background(b)
        waiting = self.until_phase("feat/b", wait_state.WAITING)
        self.assertEqual((checking.running, waiting.running), (True, True))
        self.assertEqual((waiting.base, waiting.head), (BASE, git(b, "rev-parse", "HEAD")))
        self.assertEqual((waiting.code, waiting.reason, waiting.log), (None, None, None))
        self.assertTrue(began <= checking.since <= waiting.since <= time.time())
        self.assertIn(f"[merging] {checking.branch} into {BASE}", self.plyline(self.main, "list").out)
        self.let_go()
        for process in (first, second):
            out, _ = process.communicate(timeout=LONG)
            self.assertEqual(process.returncode, 0, out)
        self.assertEqual(self.files(), {})

    def test_a_failed_check_names_the_check_and_its_log_until_the_task_merges(self):
        worktree = self.start("broken", FAILS)
        self.assertExit(self.plyline(worktree, "wait"), 2)
        state = self.assertEnded("broken", 2, "check failed: ", worktree)
        self.assertIn("FAIL is there", Path(state.log).read_text())
        write(worktree, {"FAIL": None}, "fixed")
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertEqual(self.files(), {})

    def test_a_conflict_ends_with_5(self):
        a, b = self.start("a", {"lib.py": "a = 1\n"}), self.start("b", {"lib.py": "b = 1\n"})
        git(self.main, "config", "--replace-all", "plyline.check", f'"{PYTHON}" -c "pass"')
        self.assertExit(self.plyline(a, "wait"), 0)
        self.assertExit(self.plyline(b, "wait"), 5)
        self.assertIsNone(self.assertEnded("b", 5, f"b conflicts with {BASE}", b).log)

    def test_a_missing_reason_ends_with_11_and_a_missing_approval_with_10_until_it_is_given(self):
        worktree = self.start("fewer", {"test_lib.py": DROP_THREE})
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 11)
        self.assertEnded("fewer", 11, "reason", worktree)
        digest = result.out.split('--risk "')[1].split()[0]
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest} three is covered by two"), 0)
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 10)
        self.assertEnded("fewer", 10, "a person approves it", worktree)
        digest = result.out.split("--digest ")[1].split()[0]
        self.assertEqual(self.states()["fewer"].digest, digest)
        self.assertExit(self.plyline(worktree, "approve", "fewer", "--digest", digest), 0)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertEqual(self.files(), {})

    def test_a_wait_that_never_got_its_turn_ends_with_4(self):
        worktree = self.start("late", B)
        git(self.main, "config", "plyline.timeout", "2")
        with LockHolder(self.store):
            self.assertExit(self.plyline(worktree, "wait"), 4)
        self.assertEnded("late", 4, "timed out", worktree)

    def test_a_wait_that_cant_go_on_ends_with_8(self):
        worktree = self.start("dirty", B)
        (worktree / "feature_b.py").write_text("changed\n")
        self.assertExit(self.plyline(worktree, "wait"), 8)
        self.assertEnded("dirty", 8, "feature_b.py", worktree)

    def test_a_wait_that_ends_before_it_looks_at_the_task_names_no_commit(self):
        # A new commit on the task then doesn't pass for the answer to a failure that isn't about its commits
        worktree = self.start("unset", B)
        git(self.main, "config", "--unset-all", "plyline.check")
        self.assertExit(self.plyline(worktree, "wait"), 8)
        state = self.assertEnded("unset", 8, "no check is set")
        self.assertEqual((state.base, state.head), (None, None))

    def test_a_wait_that_loses_the_lock_goes_back_to_waiting(self):
        self.hold_checks()
        worktree = self.start("robbed", B)
        wait = self.background(worktree)
        checking = self.until_phase("robbed", wait_state.CHECKING)
        with LockHolder(self.store):
            waiting = self.until_phase("robbed", wait_state.WAITING)
            self.assertTrue(waiting.running)
            self.assertGreater(waiting.since, checking.since)
        self.let_go()
        out, _ = wait.communicate(timeout=LONG)
        self.assertEqual(wait.returncode, 0, out)
        self.assertEqual(self.files(), {})


class GoneTaskTest(StateCase):
    def test_drop_takes_the_state_along(self):
        worktree = self.start("dropped", FAILS)
        self.assertExit(self.plyline(worktree, "wait"), 2)
        self.assertIn("dropped", self.states())
        self.assertExit(self.plyline(worktree, "drop"), 0)
        self.assertEqual(self.files(), {})

    def test_a_task_dropped_while_its_wait_runs_leaves_no_state(self):
        worktree = self.start("dropped", B)
        with LockHolder(self.store):
            wait = self.background(worktree)
            self.until_phase("dropped", wait_state.WAITING)
            self.assertExit(self.plyline(worktree, "drop"), 0)
            time.sleep(1)  # several looks of the wait at the remote
            self.assertEqual(self.states(), {})
        out, _ = wait.communicate(timeout=LONG)
        self.assertEqual(wait.returncode, 8, out)
        self.assertEqual(self.files(), {})

    def test_a_check_that_fails_after_its_task_was_dropped_leaves_no_state(self):
        self.hold_checks(then_exit=1)
        worktree = self.start("again", B)
        wait = self.background(worktree)
        self.until_phase("again", wait_state.CHECKING)
        self.assertExit(self.plyline(worktree, "drop"), 0)
        self.let_go()
        out, _ = wait.communicate(timeout=LONG)
        self.assertEqual(wait.returncode, 2, out)
        self.assertEqual(self.files(), {})

    def test_a_wait_terminated_after_its_task_was_dropped_leaves_no_state_to_a_new_task_of_that_name(self):
        self.hold_checks()
        worktree = self.start("again", B)
        wait = self.background(worktree)
        self.until_phase("again", wait_state.CHECKING)
        self.assertExit(self.plyline(worktree, "drop"), 0)
        wait.terminate()
        wait.wait(timeout=LONG)
        # Where that is a kill, a git the wait had started can outlive it a moment, and Windows removes no folder in use
        time.sleep(1)
        self.assertEqual(self.states(), {})
        self.let_go()
        git(self.main, "worktree", "remove", str(worktree))
        git(self.main, "branch", "-D", "again")
        worktree = self.start("again", B)
        self.assertEqual(self.states(), {})
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertEqual(self.files(), {})

    def test_a_name_started_again_after_another_clone_merged_the_failed_task_has_no_state(self):
        worktree = self.start("reused", FAILS)
        self.assertExit(self.plyline(worktree, "wait"), 2)
        other = self.clone("other")
        git(other, "switch", "-q", "reused")
        write(other, {"FAIL": None}, "fixed")
        self.assertExit(self.plyline(other, "wait"), 0)
        git(self.main, "worktree", "remove", str(worktree))
        git(self.main, "branch", "-D", "reused")
        self.start("reused")
        self.assertEqual(self.files(), {})

    def test_a_task_whose_branch_was_deleted_by_hand_still_shows_why_its_wait_ended(self):
        worktree = self.start("headless", B)
        git(self.store, "update-ref", "-d", "refs/heads/headless")
        self.assertExit(self.plyline(worktree, "wait"), 8)
        self.assertIsNone(self.assertEnded("headless", 8, "is gone from").head)

    def test_a_branch_that_isnt_a_task_gets_no_state(self):
        self.assertExit(self.plyline(self.main, "wait"), 8, "isn't a task")
        self.assertEqual(self.files(), {})


class UnwritableStateTest(StateCase):
    def assertSameWithoutState(self):
        green, red = self.start("green", B), self.start("red", FAILS)
        merged = self.plyline(green, "wait")
        self.assertExit(merged, 0)
        lines = merged.out.splitlines()
        self.assertRegex(lines[0], r"^Checking green \w+ merged with \S+ \w+$")
        self.assertRegex(lines[1], r"^green merged into \S+ as \w+$")
        self.assertRegex(lines[2], r"^Waited \S+ for the lock, checked for \S+$")
        self.assertRegex(lines[3], r"^Next: ")
        failed = self.plyline(red, "wait")
        self.assertExit(failed, 2)
        self.assertRegex(failed.out.splitlines()[0], r"^Checking red ")
        self.assertRegex(failed.out.splitlines()[1], r"^Waited \S+ for the lock, checked for \S+$")
        self.assertRegex(failed.out.splitlines()[2], r"^check failed: ")
        self.assertEqual(self.states(), {})
        self.assertExit(self.plyline(red, "drop"), 0)

    def test_wait_and_drop_do_the_same_when_a_file_is_in_the_folders_place(self):
        (self.common / "plyline").mkdir()
        (self.common / "plyline" / "waits").write_text("")
        self.assertSameWithoutState()

    def put_folders_in_place_of(self, kind):
        """The wait then can't open, replace or remove these files, on any system and also as root"""
        for branch in ("green", "red"):
            self.leave_a_failure(branch)
        for path in list((self.common / "plyline" / "waits").glob("*.json")):
            path.unlink()
            path.with_suffix(kind).mkdir()

    def test_wait_and_drop_do_the_same_when_the_lock_file_cant_be_opened(self):
        self.put_folders_in_place_of(".lock")
        self.assertSameWithoutState()

    def test_wait_and_drop_do_the_same_when_the_state_file_cant_be_replaced_or_removed(self):
        self.put_folders_in_place_of(".json")
        self.assertSameWithoutState()


class EndedFromOutsideTest(StateCase):
    def test_a_terminated_wait_says_so_or_where_that_is_a_kill_shows_as_not_running(self):
        self.hold_checks()
        worktree = self.start("stopped", B)
        wait = self.background(worktree)
        self.until_phase("stopped", wait_state.CHECKING)
        wait.terminate()
        wait.wait(timeout=LONG)
        # Windows lets a dead process's locks go a moment later
        state = self.until_state("stopped", lambda state: not state.running,
                                 "the terminated wait still counts as running")
        # Windows has no SIGTERM, so there the process ends without a chance to write anything
        expected = ((wait_state.CHECKING, None, None) if sys.platform == "win32"
                    else (wait_state.ENDED, 143, "stopped by SIGTERM"))
        self.assertEqual((state.phase, state.code, state.reason), expected)
        self.assertEqual((state.base, state.head), (BASE, git(worktree, "rev-parse", "HEAD")))
        self.let_go()
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertEqual(self.files(), {})

    def test_a_killed_wait_shows_as_not_running_and_reading_that_changes_nothing(self):
        worktree = self.start("killed", B)
        with LockHolder(self.store):
            wait = self.background(worktree)
            self.assertTrue(self.until_phase("killed", wait_state.WAITING).running)
            wait.kill()
            wait.wait()
            # Windows lets a dead process's locks go a moment later
            self.until_state("killed", lambda state: not state.running, "the killed wait still counts as running")
            left = self.files()
            self.assertEqual(self.states()["killed"].phase, wait_state.WAITING)
            self.assertEqual(self.files(), left)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertEqual(self.files(), {})


class TwoWaitsOfOneTaskTest(StateCase):
    def test_the_state_stays_with_the_first_wait_until_that_ends_then_goes_to_the_second(self):
        self.hold_checks()
        worktree = self.start("twice", B)
        first = self.background(worktree)
        pid = self.until_phase("twice", wait_state.CHECKING).pid
        git(self.main, "config", "plyline.timeout", "2")
        self.assertExit(self.plyline(worktree, "wait"), 4)
        state = self.states()["twice"]
        self.assertEqual((state.phase, state.pid, state.running), (wait_state.CHECKING, pid, True))
        git(self.main, "config", "plyline.timeout", "120")
        second = self.background(worktree)
        self.assertIn("waiting for the lock", second.stdout.readline())
        self.assertEqual(self.states()["twice"].pid, pid)
        first.kill()
        first.wait()
        self.assertTrue(self.until_phase("twice", wait_state.CHECKING, other_than=pid).running)
        self.let_go()
        out, _ = second.communicate(timeout=LONG)
        self.assertEqual(second.returncode, 0, out)
        self.assertEqual(self.files(), {})


class FilesTest(StateCase):
    """The files themselves, without a wait"""

    def test_similar_branch_names_keep_apart_also_where_case_doesnt_count(self):
        names = ["feat/a", "feat-a", "Feat/A", "feat/a.json", "con", "功能/登入", "x" * 240]
        for name in names:
            self.leave_a_failure(name)
        self.assertEqual({name: state.reason for name, state in self.states().items()},
                         {name: f"{name} failed" for name in names})
        files = list(self.files())
        self.assertEqual(len({name.lower() for name in files}), len(names))
        self.assertTrue(all(name.isascii() and len(name) < 100 for name in files), files)

    @contextlib.contextmanager
    def just_before_the_next_lock(self, act):
        """Runs act once, after the next lock file is opened and before it is locked"""
        lock_file, pending = wait_state.gates.lock_file, [act]

        def late(handle):
            if pending:
                pending.pop()()
            lock_file(handle)
        with mock.patch.object(wait_state.gates, "lock_file", late):
            yield
        self.assertEqual(pending, [], "nothing took a lock")

    def test_a_wait_that_takes_over_just_as_the_first_one_leaves_still_counts_as_running(self):
        first, second = (wait_state.Reporter(Git(self.main), "handed") for _ in range(2))
        first.enter(wait_state.WAITING)
        with second:
            with self.just_before_the_next_lock(lambda: first.__exit__(None, None, None)):
                second.enter(wait_state.WAITING)
            second.enter(wait_state.WAITING)  # its next look at the remote
            self.assertTrue(self.states()["handed"].running)
        self.assertEqual(self.states(), {})

    def test_a_wait_that_ends_while_its_state_is_read_shows_how_it_ended(self):
        reporter = wait_state.Reporter(Git(self.main), "ending")
        reporter.enter(wait_state.CHECKING)
        with self.just_before_the_next_lock(lambda: reporter.__exit__(ValueError, ValueError("it broke"), None)):
            state = self.states()["ending"]
        self.assertEqual((state.phase, state.reason), (wait_state.ENDED, "it broke"))

    @contextlib.contextmanager
    def denied(self, is_denied):
        """Refuses to read a state file whenever this holds for how many reads came before, and gives the pauses made"""
        read_text, reads, pauses = Path.read_text, [], []

        def read(path, *args, **kwargs):
            reads.append(path)
            if is_denied(len(reads) - 1):
                raise PermissionError(13, "Permission denied", str(path))
            return read_text(path, *args, **kwargs)
        with mock.patch.object(Path, "read_text", read), mock.patch("time.sleep", pauses.append):
            yield pauses

    def test_a_state_that_is_being_replaced_when_it_is_read_still_shows(self):
        reporter = wait_state.Reporter(Git(self.main), "moving")
        self.addCleanup(reporter.__exit__, None, None, None)
        reporter.enter(wait_state.APPROVAL)
        for name, read in (("first", 0), ("second", 1)):
            with self.subTest(name), self.denied(lambda before: before == read):
                self.assertEqual(list(self.states()), ["moving"])

    def test_files_nobody_may_read_hold_up_a_look_no_longer_than_one_does(self):
        looks = []
        for count in (1, 20):
            for number in range(count):
                self.leave_a_failure(f"task-{number}")
            with self.denied(lambda before: True) as pauses:
                self.assertEqual(self.states(), {})
            looks.append(sum(pauses))
        self.assertGreater(looks[0], 0)
        self.assertEqual(looks[0], looks[1])
        self.assertLess(looks[1], 0.5)

    def test_a_file_that_is_gone_or_holds_something_else_is_not_read_again(self):
        self.leave_a_failure("good")
        path, = (self.common / "plyline" / "waits").glob("*.json")
        path.with_name("broken.json").write_text("{}")
        with self.denied(lambda before: False) as pauses:
            self.assertEqual(list(self.states()), ["good"])
            with mock.patch.object(Path, "glob", lambda folder, _: [folder / "gone.json"]):
                self.assertEqual(self.states(), {})
        self.assertEqual(pauses, [])

    def test_a_repo_where_nothing_waited_yet_has_no_states(self):
        self.assertEqual(wait_state.read(self.common), [])
        self.assertFalse((self.common / "plyline").exists())

    def test_files_that_cant_be_read_are_passed_over(self):
        self.leave_a_failure("good")
        folder = self.common / "plyline" / "waits"
        good = json.loads(next(folder.glob("*.json")).read_text())
        broken = {"empty": "", "half": json.dumps(good)[:20], "list": "[]", "number": "1", "missing": "{}",
                  "phase": json.dumps({**good, "phase": "dancing"}), "since": json.dumps({**good, "since": "today"}),
                  "code": json.dumps({**good, "code": "two"}), "branch": json.dumps({**good, "branch": None})}
        for name, text in broken.items():
            (folder / f"{name}.json").write_text(text)
        (folder / "binary.json").write_bytes(b"\xff\xfe\x00")
        (folder / "folder.json").mkdir()
        self.assertEqual(list(self.states()), ["good"])
