"""What happens to a batch when a task in it changes, or when a wait goes away, before it merged"""
import os
import signal
import sys
import unittest

from batch_case import BatchCase, task_files
from support import BASE, LockHolder, git, write


class BatchChangesTest(BatchCase):
    def tasks(self, *names):
        return {name: self.start(name, task_files(name)) for name in names}

    def test_a_task_with_a_newer_commit_stays_out_until_its_own_wait_saw_that(self):
        tasks = self.tasks("moved", "a", "b")
        with LockHolder(self.store):
            waits = {name: self.wait_in_background(worktree, settings={"plyline.every": "20"} if name == "moved" else None)
                     for name, worktree in tasks.items()}
            self.wait_for_line(*tasks)
            newer = write(tasks["moved"], {"more.txt": "more\n"}, "one more")
            self.push(tasks["moved"])
        self.assertAllMerged({name: waits[name] for name in "ab"})
        self.assertEqual(sorted(self.merged_branches()), ["a", "b"])
        self.assertAllMerged({"moved": waits["moved"]})
        self.assertEqual(git(self.store, "rev-parse", f"{BASE}^2"), newer)
        self.assertEqual(len(self.checks()), 2)

    def test_a_commit_pushed_during_the_check_has_all_of_them_checked_again(self):
        tasks = self.tasks("a", "b", "c")
        waits = self.checked_together(tasks)
        checker, _ = self.checker(waits)
        moved = next(name for name in tasks if name != checker)
        newer = write(tasks[moved], {"more.txt": "more\n"}, "one more")
        self.push(tasks[moved])
        self.go_on()
        self.assertAllMerged(waits)
        self.assertEqual(len(self.checks()), 2)
        self.assertBaseSound(self.seeded, 3)
        self.assertIn(newer, [git(self.store, "rev-parse", f"{merge}^2") for merge in self.merges(self.seeded)])
        self.assertEqual(len({batch for [batch] in self.batch_ids()}), 1)

    def test_a_new_status_during_the_check_changes_nothing(self):
        tasks = self.tasks("a", "b")
        waits = self.checked_together(tasks)
        for name, worktree in tasks.items():
            self.assertExit(self.plyline(worktree, "status", f"waiting: {name} is in the queue"), 0)
        self.go_on()
        self.assertAllMerged(waits)
        self.assertEqual(len(self.checks()), 1)
        self.assertBaseSound(self.seeded, 2)

    def test_a_new_reason_during_the_check_has_them_checked_again(self):
        tasks = self.tasks("a", "b")
        waits = self.checked_together(tasks)
        self.assertExit(self.plyline(tasks["a"], "status", "--risk", "0123456 a reason the merge has to carry"), 0)
        self.go_on()
        self.assertAllMerged(waits)
        self.assertEqual(len(self.checks()), 2)
        self.assertEqual(sum("risk: 0123456 a reason" in message for message in self.messages()), 1)

    def test_a_commit_that_isnt_pushed_stays_behind_and_the_agent_hears_of_it(self):
        tasks = self.tasks("a", "b")
        waits = self.checked_together(tasks)
        checker, _ = self.checker(waits)
        other = next(name for name in tasks if name != checker)
        if self.SELF:
            # With no remote a commit on the branch is there for all at once, like one pushed
            git(tasks[other], "switch", "-q", "--detach")
        left = write(tasks[other], {"more.txt": "more\n"}, "not pushed")
        self.go_on()
        result = self.result(waits[other])
        self.assertExit(result, 0, f"{other} merged into {BASE}")
        self.assertIn(f"The worktree is at {left}, which didn't merge: don't remove the worktree", result.out)
        self.assertNotIn("git worktree remove", result.out)
        self.assertExit(self.result(waits[checker]), 0, "git worktree remove")
        self.assertEqual(len(self.checks()), 1)

    def test_a_task_that_moved_on_during_a_failed_check_joins_the_next_batch(self):
        tasks = self.tasks("moved", "next")
        bad = self.start("bad", {**task_files("bad"), "FAIL": ""})
        self.hold.touch()
        with LockHolder(self.store):
            waits = {"bad": self.wait_in_background(bad, settle=0),
                     # Rarely enough that the next one gets the lock and has to take this one along
                     "moved": self.wait_in_background(tasks["moved"], settings={"plyline.every": "10"}, settle=0)}
            self.wait_for_line("bad", "moved")
        self.wait_for_check()
        self.assertEqual(self.checker(waits)[0], "bad")
        newer = write(tasks["moved"], {"more.txt": "more\n"}, "one more")
        self.push(tasks["moved"])
        self.until(lambda: newer in [entry["head"] for entry in self.in_line()], "the newer commit in line")
        waits["next"] = self.wait_in_background(tasks["next"], settle=0)
        self.wait_for_line("moved", "next")
        self.go_on()
        self.assertExit(self.result(waits.pop("bad")), 2, "FAIL is there")
        self.assertAllMerged(waits)
        self.assertEqual(self.merged_branches(), ["next", "moved"])
        self.assertEqual(len(self.checks()), 2)

    def test_a_dropped_task_has_the_others_checked_again_without_it(self):
        tasks = self.tasks("a", "b", "c")
        waits = self.checked_together(tasks)
        checker, _ = self.checker(waits)
        dropped = next(name for name in tasks if name != checker)
        self.assertExit(self.plyline(tasks[dropped], "drop"), 0)
        self.go_on()
        self.assertExit(self.result(waits.pop(dropped)), 8, dropped)
        self.assertAllMerged(waits)
        self.assertEqual(sorted(self.merged_branches()), sorted(waits))
        self.assertEqual(len(self.checks()), 2)

    def test_a_wait_killed_in_line_is_not_taken_along(self):
        tasks = self.tasks("killed", "a", "b")
        with LockHolder(self.store):
            waits = {name: self.wait_in_background(worktree) for name, worktree in tasks.items()}
            self.wait_for_line(*tasks)
            self.end(waits.pop("killed"))
        # Without its wait the task is one of those still at work, which the others would give time to join
        self.assertExit(self.plyline(tasks["killed"], "status", "waiting: approval"), 0)
        self.assertAllMerged(waits)
        self.assertEqual(len(self.checks()), 1)
        self.assertEqual(sorted(self.merged_branches()), ["a", "b"])
        self.assertIn("refs/heads/killed", self.refs())
        self.assertEqual(self.in_line(), [])
        self.assertExit(self.result(self.wait_in_background(tasks["killed"])), 0)
        self.assertBaseSound(self.seeded, 3)

    def test_a_wait_killed_during_the_check_doesnt_merge(self):
        tasks = self.tasks("a", "b", "c")
        waits = self.checked_together(tasks, settle=1)
        checker, _ = self.checker(waits)
        killed = next(name for name in tasks if name != checker)
        self.end(waits.pop(killed))
        self.go_on()
        self.assertAllMerged(waits)
        self.assertEqual(sorted(self.merged_branches()), sorted(waits))
        self.assertIn(f"refs/heads/{killed}", self.refs())
        self.assertEqual(len(self.checks()), 2)
        self.assertBaseSound(self.seeded, 2)

    def test_the_next_one_goes_on_when_the_wait_with_the_lock_is_killed_before_its_check(self):
        tasks = self.tasks("killed", "next", "busy")
        killed = self.wait_in_background(tasks["killed"])
        self.until(lambda: "a few seconds to join" in killed.out.read_text(), "the time to join")
        following = self.wait_in_background(tasks["next"], settle=1)
        self.wait_for_line("killed", "next")
        self.end(killed)
        self.assertAllMerged({"next": following})
        self.assertEqual(self.merged_branches(), ["next"])
        self.assertIn("refs/heads/killed", self.refs())

    def test_the_others_go_on_when_the_checking_wait_is_killed(self):
        tasks = self.tasks("a", "b", "c")
        waits = self.checked_together(tasks, settle=1)
        killed, process = self.checker(waits)
        self.end(process)
        del waits[killed]
        self.go_on()
        self.assertAllMerged(waits)
        self.assertEqual(sorted(self.merged_branches()), sorted(waits))
        self.assertEqual(self.batch_ids()[0], self.batch_ids()[1])
        self.assertExit(self.result(self.wait_in_background(tasks[killed])), 0)
        self.assertBaseSound(self.seeded, 3)

    @unittest.skipIf(sys.platform == "win32", "Windows has no SIGTERM to send: terminating a process there is a kill")
    def test_a_wait_that_is_stopped_takes_its_task_back(self):
        tasks = self.tasks("a", "b", "c")
        waits = self.checked_together(tasks, settle=1)
        checker, _ = self.checker(waits)
        stopped = next(name for name in tasks if name != checker)
        waits[stopped].send_signal(signal.SIGTERM)
        self.assertEqual(self.result(waits.pop(stopped)).code, 128 + signal.SIGTERM)
        self.assertNotIn(stopped, [entry["branch"] for entry in self.in_line()])
        self.go_on()
        self.assertAllMerged(waits)
        self.assertIn(f"refs/heads/{stopped}", self.refs())

    def test_a_task_in_the_check_doesnt_time_out(self):
        tasks = self.tasks("a", "b")
        with LockHolder(self.store):
            waits = {"a": self.wait_in_background(tasks["a"], settings={"plyline.timeout": "6", "plyline.every": "1"}),
                     "b": self.wait_in_background(tasks["b"], settings={"plyline.every": "0.1"})}
            self.wait_for_line(*tasks)
            self.hold.touch()
        self.wait_for_check()
        self.assertEqual(self.checker(waits)[0], "b")
        with self.assertRaises(AssertionError):
            self.until(lambda: waits["a"].poll() is not None, "the end of the wait", timeout=8)
        self.go_on()
        self.assertAllMerged(waits)
        self.assertEqual(len(self.checks()), 1)

    def test_another_merge_during_the_check_has_them_checked_again_on_top(self):
        tasks = self.tasks("a", "b")
        waits = self.checked_together(tasks)
        tip = git(self.store, "commit-tree", f"{BASE}^{{tree}}", "-p", BASE, "-m", "around plyline wait", env={
            f"GIT_{role}_{key}": "someone" for role in ("AUTHOR", "COMMITTER") for key in ("NAME", "EMAIL")})
        git(self.store, "update-ref", f"refs/heads/{BASE}", tip)
        self.go_on()
        self.assertAllMerged(waits)
        self.assertEqual([check["PLYLINE_BASE_SHA"] for check in self.checks()], [self.seeded, tip])
        self.assertBaseSound(tip, 2)


class BatchChangesInOneRepoTest(BatchChangesTest):
    SELF = True

    @unittest.skipIf(sys.platform == "win32", "Windows can't stop a process for a while")
    def test_a_branch_left_by_a_killed_wait_is_known_as_merged(self):
        tasks = self.tasks("a", "b")
        waits = self.checked_together(tasks)
        checker, _ = self.checker(waits)
        other = next(name for name in tasks if name != checker)
        # Stopped, it can't delete its branch, and still stands in line for the one that merges it
        os.kill(waits[other].pid, signal.SIGSTOP)
        self.go_on()
        self.assertExit(self.result(waits.pop(checker)), 0)
        self.end(waits[other])
        self.assertEqual(len(self.merged_branches()), 2)
        self.assertIn(f"refs/heads/{other}", self.refs())
        self.assertNotIn(f"refs/plyline/work/{other}", self.refs())
        again = self.plyline(tasks[other], "wait")
        self.assertExit(again, 0, f"{other} is already merged into {BASE}")
        self.assertIn("git worktree remove", again.out)
        self.assertNotIn(f"refs/heads/{other}", self.refs())
        self.assertEqual(len(self.checks()), 1)


if __name__ == "__main__":
    unittest.main()
