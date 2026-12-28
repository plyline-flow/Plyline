"""A wait that ends while git still works in the gate: neither a lock git left there nor a git that is still running keeps
the next wait from merging"""
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from support import BASE, PYTHON, SRC, Result, git, plyline_command, write
from test_wait_state import A, B, LONG, StateCase

from plyline import gate as gates  # noqa: E402
from plyline import git as plyline_git  # noqa: E402
from plyline import wait_state  # noqa: E402

KILLS = "Windows has no SIGTERM to send: terminating a process there is a kill"
GROUPS = "Windows can't kill a wait together with the git it started"
NOT_INHERITED = "on Windows nothing git starts inherits the lock"


class GateLocksTest(StateCase):
    def setUp(self):
        super().setUp()
        self.gate = self.tmp / "main-worktrees" / "_gate" / BASE.replace("/", "-")
        self.in_checkout = self.tmp / "in_checkout"
        self.go = self.tmp / "go"
        self.addCleanup(self.let_go)
        # There from when a wait starts git in the gate until git has done all it was started for
        self.mark = self.common / "plyline" / f"git-{self.gate.name}.lock"
        self.left = self.common / "worktrees" / self.gate.name

    def hold_checkouts(self):
        """Puts a file on the base that no worktree can check out until let_go() is called; git holds the lock on the
        worktree's index meanwhile"""
        other = self.clone("other")
        git(other, "switch", "-q", BASE)
        write(other, {".gitattributes": "held.txt filter=held\n", "held.txt": "held\n"}, "a file with a filter")
        git(other, "push", "-q", "origin", BASE)
        git(self.main, "config", "filter.held.smudge", self.holding_command())

    def holding_command(self):
        """For the shell git starts filters and hooks in: runs until let_go() is called"""
        script = self.tmp / "hold.py"
        script.write_text("import os, sys, time\n"
                          f"open({str(self.in_checkout)!r}, 'w').close()\n"
                          f"end = time.monotonic() + {2 * LONG}\n"
                          f"while not os.path.exists({str(self.go)!r}) and time.monotonic() < end:\n"
                          "    time.sleep(0.05)\n"
                          "sys.stdout.buffer.write(sys.stdin.buffer.read())\n")
        return f'"{Path(PYTHON).as_posix()}" "{script.as_posix()}"'

    def leave_a_daemon(self):
        """Makes the next checkout in any worktree start a process that stays, and then last until let_go()"""
        leave = self.tmp / "leave"
        self.addCleanup(leave.write_text, "")
        daemon = self.tmp / "daemon.py"
        daemon.write_text("import os, time\n"
                          f"end = time.monotonic() + {4 * LONG}\n"
                          f"while not os.path.exists({str(leave)!r}) and time.monotonic() < end:\n"
                          "    time.sleep(0.05)\n")
        hook = self.common / "hooks" / "post-checkout"
        hook.write_text(f"#!/bin/sh\nmkdir '{self.tmp / 'hooked'}' 2>/dev/null || exit 0\n"
                        f"'{PYTHON}' '{daemon}' </dev/null >/dev/null 2>&1 &\n"
                        f"{self.holding_command()} </dev/null\n")
        hook.chmod(0o755)

    def wait_with_a_short_limit(self, worktree):
        """plyline wait that gives what an earlier wait left in the gate only a moment to end"""
        code = "import sys\nfrom plyline import cli, gate\ngate.LEAVE_LIMIT = 1\nsys.exit(cli.main(['wait']))"
        result = subprocess.run([PYTHON, "-c", code], cwd=worktree, capture_output=True, text=True, timeout=2 * LONG,
                                env={**plyline_command()[1], "PYTHONPATH": str(SRC)})
        return Result(result.returncode, result.stdout + result.stderr)

    def wait_until_in_git(self, worktree, **popen):
        command, environ = plyline_command("wait")
        log = open(self.tmp / "held-wait.log", "w")
        self.addCleanup(log.close)
        process = subprocess.Popen(command, cwd=worktree, env=environ, stdout=log, stderr=subprocess.STDOUT, **popen)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        self.until(self.in_checkout.exists, "git never got to what holds it")
        return process

    def wait_until_in_checkout(self, worktree, **popen):
        process = self.wait_until_in_git(worktree, **popen)
        self.assertEqual([path.name for path in self.locks()], ["index.lock"])
        return process

    def locks(self):
        return sorted(self.left.rglob("*.lock"))

    def task_in_a_used_gate(self):
        """A task to merge in a gate that already holds an earlier merge, so git goes there with checkout"""
        self.assertExit(self.plyline(self.start("earlier", A), "wait"), 0)
        return self.start("held", B)

    def assertMerges(self, worktree):
        self.assertExit(self.plyline(worktree, "wait"), 0, f"merged into {BASE}")
        self.assertEqual((self.gate / "held.txt").read_text(), "held\n")
        self.assertEqual(self.locks(), [])

    @unittest.skipIf(sys.platform == "win32", KILLS)
    def test_a_wait_terminated_during_the_checkout_leaves_no_lock(self):
        worktree = self.task_in_a_used_gate()
        self.hold_checkouts()
        wait = self.wait_until_in_checkout(worktree)
        wait.terminate()
        self.assertEqual(wait.wait(timeout=LONG), 143)
        self.assertEqual(self.locks(), [])
        self.assertEqual(self.refs("refs/plyline/lock/"), {})
        self.let_go()
        self.assertMerges(worktree)

    @unittest.skipIf(sys.platform == "win32", KILLS)
    def test_a_wait_terminated_while_the_gate_is_made_leaves_it_to_the_next_one(self):
        worktree = self.start("held", B)
        self.hold_checkouts()
        wait = self.wait_until_in_checkout(worktree)
        wait.terminate()
        self.assertEqual(wait.wait(timeout=LONG), 143)
        # git worktree add doesn't take the git that fills the new worktree along, so that one is still at it
        following = self.background(worktree)
        self.until_phase("held", wait_state.CHECKING, other_than=wait.pid)
        time.sleep(1)
        self.assertFalse(self.gate.exists(), "a new gate was made while a git was still filling the old one")
        self.let_go()
        out, _ = following.communicate(timeout=LONG)
        self.assertEqual(following.returncode, 0, out)

    def assertWaitsForTheGitOfAKilledWait(self, worktree):
        wait = self.wait_until_in_checkout(worktree)
        lock, = self.locks()
        before = lock.stat()
        wait.kill()
        wait.wait()
        following = self.background(worktree)
        self.until_phase("held", wait_state.CHECKING, other_than=wait.pid)
        time.sleep(2)
        self.assertIsNone(following.poll(), "the next wait ended while the killed wait's git still had the gate")
        after = lock.stat()
        self.assertEqual((after.st_ino, after.st_mtime_ns), (before.st_ino, before.st_mtime_ns))
        self.let_go()
        out, _ = following.communicate(timeout=LONG)
        self.assertEqual(following.returncode, 0, out)
        self.assertEqual(self.locks(), [])

    def test_a_lock_whose_git_outlived_a_killed_wait_stays_until_that_git_is_done(self):
        worktree = self.task_in_a_used_gate()
        self.hold_checkouts()
        self.assertWaitsForTheGitOfAKilledWait(worktree)

    def test_a_gate_that_git_still_makes_after_the_wait_was_killed_is_used_once_it_is_done(self):
        worktree = self.start("held", B)
        self.hold_checkouts()
        self.assertWaitsForTheGitOfAKilledWait(worktree)

    def kill_with_git(self, worktree):
        wait = self.wait_until_in_checkout(worktree, start_new_session=True)
        os.killpg(wait.pid, signal.SIGKILL)
        wait.wait()
        self.assertEqual([path.name for path in self.locks()], ["index.lock"])
        self.let_go()

    @unittest.skipIf(sys.platform == "win32", GROUPS)
    def test_a_lock_whose_git_was_killed_along_with_the_wait_is_removed(self):
        worktree = self.task_in_a_used_gate()
        self.hold_checkouts()
        self.kill_with_git(worktree)
        self.assertMerges(worktree)

    @unittest.skipIf(sys.platform == "win32", GROUPS)
    def test_a_gate_half_made_when_everything_was_killed_is_used(self):
        worktree = self.start("held", B)
        self.hold_checkouts()
        self.kill_with_git(worktree)
        self.assertMerges(worktree)

    def test_a_gate_git_recorded_but_never_made_is_made_again(self):
        worktree = self.task_in_a_used_gate()
        # git worktree add marks the new worktree as locked first and writes its folder's .git a little later
        (self.left / "locked").write_text("initializing")
        (self.gate / ".git").unlink()
        self.assertExit(self.plyline(worktree, "wait"), 0, f"merged into {BASE}")

    def test_locks_left_in_the_gate_are_removed_and_those_of_other_worktrees_are_not(self):
        worktree = self.task_in_a_used_gate()
        self.mark.write_text("")
        for name in ("index.lock", "HEAD.lock", "MERGE_RR.lock"):
            (self.left / name).write_text("")
        folder = self.left / "modules" / "named.lock"
        folder.mkdir(parents=True)
        self.start("other-task")
        kept = [self.common / "index.lock", self.common / "worktrees" / "other-task" / "index.lock"]
        for lock in kept:
            lock.write_text("")
        self.assertExit(self.plyline(worktree, "wait"), 0, f"merged into {BASE}")
        self.assertEqual(self.locks(), [folder])
        self.assertTrue(all(lock.exists() for lock in kept), kept)
        self.assertFalse(self.mark.exists())

    @unittest.skipIf(sys.platform == "win32", "needs ps to find the git of the wait")
    def test_the_lock_of_a_git_that_was_killed_under_its_wait_is_removed_by_the_next_wait(self):
        worktree = self.task_in_a_used_gate()
        self.hold_checkouts()
        wait = self.wait_until_in_checkout(worktree)
        listed = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,args="], capture_output=True, text=True, check=True)
        processes = [line.split(None, 2) for line in listed.stdout.splitlines()]
        checkout, = (int(pid) for pid, parent, command in processes
                     if parent == str(wait.pid) and " checkout " in command)
        os.kill(checkout, signal.SIGKILL)
        self.let_go()
        self.assertEqual(wait.wait(timeout=LONG), 8)
        self.assertEqual([path.name for path in self.locks()], ["index.lock"])
        self.assertMerges(worktree)

    def assertFailsOnceThenMerges(self, worktree, reason):
        self.assertFalse(self.mark.exists())
        self.assertExit(self.plyline(worktree, "wait"), 8, reason)
        self.assertExit(self.plyline(worktree, "wait"), 0, f"merged into {BASE}")
        self.assertEqual(self.locks(), [])
        self.assertFalse(self.mark.exists())

    def test_a_lock_from_before_waits_left_a_mark_fails_one_wait_only(self):
        worktree = self.task_in_a_used_gate()
        (self.left / "index.lock").write_text("")
        self.assertFailsOnceThenMerges(worktree, "index.lock")

    def test_an_index_garbled_after_the_wait_was_done_with_git_fails_one_wait_only(self):
        worktree = self.task_in_a_used_gate()
        (self.left / "index").write_bytes(b"\0" * 4096)
        self.assertFailsOnceThenMerges(worktree, "index file corrupt")

    def test_a_conflict_leaves_nothing_for_the_next_wait_to_clean_up(self):
        first, second = (self.start(name, {"lib.py": f"{name} = 1\n"}) for name in ("first", "second"))
        git(self.main, "config", "--replace-all", "plyline.check", f'"{PYTHON}" -c "pass"')
        self.assertExit(self.plyline(first, "wait"), 0)
        self.assertExit(self.plyline(second, "wait"), 5)
        self.assertFalse(self.mark.exists())

    def test_a_lock_in_the_gate_stays_when_no_wait_was_stopped_there(self):
        worktree = self.task_in_a_used_gate()
        # git gc of any worktree of the clone holds this one while it cleans up the gate's reflog
        lock = self.left / "logs" / "HEAD.lock"
        lock.write_text("")
        self.assertExit(self.plyline(worktree, "wait"), 0, f"merged into {BASE}")
        self.assertTrue(lock.exists())

    def test_an_index_a_crash_emptied_or_garbled_is_made_again(self):
        worktree = self.start("cached", A)
        write(worktree, {".gitignore": ".venv/\ndist/\n"}, "ignore dist")
        (worktree / "dist").mkdir()
        (worktree / "dist" / "forced.txt").write_text("")
        git(worktree, "add", "--force", "dist/forced.txt")
        git(worktree, "commit", "-q", "-m", "a file git tracks although it ignores the folder")
        self.assertExit(self.plyline(worktree, "wait"), 0)
        cache = self.gate / "dist" / "cache.txt"
        cache.write_text("kept")
        tasks = {content: self.start(f"task-{n}", {f"feature_{n}.py": "def main(): pass\n"})
                 for n, content in enumerate((b"", b"\0" * 4096))}
        other = self.clone("other")
        git(other, "switch", "-q", BASE)
        write(other, {"feature_a.py": None, "dist/forced.txt": None}, "remove two files")
        git(other, "push", "-q", "origin", BASE)
        for content, task in tasks.items():
            with self.subTest(size=len(content)):
                (self.left / "index").write_bytes(content)
                self.mark.write_text("")
                self.assertExit(self.plyline(task, "wait"), 0, f"merged into {BASE}")
                self.assertFalse((self.gate / "feature_a.py").exists())
                self.assertFalse((self.gate / "dist" / "forced.txt").exists())
                self.assertEqual(cache.read_text(), "kept")

    def assertADaemonDelaysOneWaitAtMost(self, stop):
        worktree, later = self.task_in_a_used_gate(), self.start("later", {"feature_c.py": "def main(): pass\n"})
        self.leave_a_daemon()
        wait = self.wait_until_in_git(worktree)
        stop(wait)
        wait.wait(timeout=LONG)
        self.let_go()
        self.assertExit(self.wait_with_a_short_limit(worktree), 0, f"merged into {BASE}")
        self.assertExit(self.plyline(later, "wait", timeout=gates.LEAVE_LIMIT / 2), 0)

    @unittest.skipIf(sys.platform == "win32", NOT_INHERITED)
    def test_a_daemon_from_a_terminated_wait_delays_one_wait_at_most(self):
        self.assertADaemonDelaysOneWaitAtMost(subprocess.Popen.terminate)

    @unittest.skipIf(sys.platform == "win32", NOT_INHERITED)
    def test_a_daemon_from_a_killed_wait_delays_one_wait_at_most(self):
        self.assertADaemonDelaysOneWaitAtMost(subprocess.Popen.kill)

    @unittest.skipIf(sys.platform == "win32", NOT_INHERITED)
    def test_locks_that_may_be_in_use_are_named_and_kept_until_someone_removes_them(self):
        worktree = self.task_in_a_used_gate()
        self.leave_a_daemon()
        wait = self.wait_until_in_git(worktree)
        wait.kill()
        wait.wait()
        self.let_go()
        locks = [self.left / "HEAD.lock", self.left / "index.lock"]
        for lock in locks:
            lock.write_text("")
        for _ in range(2):
            result = self.wait_with_a_short_limit(worktree)
            self.assertExit(result, 8, "delete")
            for lock in locks:
                self.assertIn(str(lock), result.out)
                self.assertTrue(lock.exists())
        for lock in locks:
            lock.unlink()
        self.assertExit(self.wait_with_a_short_limit(worktree), 0, f"merged into {BASE}")

    @unittest.skipIf(sys.platform == "win32", "sets the monitor to a shell script")
    def test_git_runs_no_file_system_monitor_in_the_gate(self):
        worktree = self.task_in_a_used_gate()
        ran = self.tmp / "monitored"
        monitor = self.tmp / "monitor"
        monitor.write_text(f"#!/bin/sh\npwd >> '{ran}'\nexit 1\n")
        monitor.chmod(0o755)
        git(self.main, "config", "core.fsmonitor", str(monitor))
        git(self.main, "config", "--replace-all", "plyline.check", f'"{PYTHON}" -c "pass"')
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertNotIn(str(self.gate), ran.read_text().splitlines())

    @unittest.skipIf(sys.platform == "win32", "Windows removes no folder a process still runs in")
    def test_a_daemon_that_a_hook_started_in_the_gate_doesnt_hold_up_the_next_wait(self):
        first, second = self.start("first", A), self.start("second", B)
        hook = self.common / "hooks" / "post-checkout"
        hook.write_text(f"#!/bin/sh\n{self.holding_command()} </dev/null >/dev/null 2>&1 &\n")
        hook.chmod(0o755)
        self.assertExit(self.plyline(first, "wait"), 0)
        self.until(self.in_checkout.exists, "the hook started nothing")
        self.assertExit(self.plyline(second, "wait", timeout=gates.LEAVE_LIMIT / 2), 0)


@unittest.skipIf(sys.platform == "win32", KILLS)
class StubbornGitTest(unittest.TestCase):
    def test_a_git_that_ignores_the_signal_is_killed_after_a_moment(self):
        with tempfile.TemporaryDirectory(prefix="plyline-test-") as folder:
            pid = Path(folder) / "pid"
            fake = Path(folder) / "git"
            fake.write_text(f"#!/bin/sh\ntrap '' TERM\necho $$ > '{pid}.new'\nmv '{pid}.new' '{pid}'\nexec sleep {LONG}\n")
            fake.chmod(0o755)

            def end(*_):
                raise SystemExit(143)
            self.addCleanup(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, end))

            def interrupt():
                while not pid.exists():
                    time.sleep(0.05)
                os.kill(os.getpid(), signal.SIGALRM)
            began = time.monotonic()
            with mock.patch.dict(os.environ, {"PATH": f"{folder}{os.pathsep}{os.environ['PATH']}"}), \
                    mock.patch.object(plyline_git, "END_LIMIT", 0.5), self.assertRaises(SystemExit):
                threading.Thread(target=interrupt, daemon=True).start()
                plyline_git.Git(folder).run("status")
            self.assertLess(time.monotonic() - began, LONG / 2)
            with self.assertRaises(ProcessLookupError):
                os.kill(int(pid.read_text()), 0)
