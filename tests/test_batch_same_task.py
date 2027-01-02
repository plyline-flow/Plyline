"""A batch merges the tasks its waits began with, each once, whoever else waits for them or takes their names"""
import os
import signal
import subprocess
import sys
import unittest

from batch_case import NEVER, BatchCase, task_files
from support import BASE, LockHolder, git, identify, write


class BatchSameTaskTest(BatchCase):
    def tasks(self, *names):
        return {name: self.start(name, task_files(name)) for name in names}

    @unittest.skipIf(sys.platform == "win32", "Windows can't stop a process for a while")
    def test_a_second_wait_of_a_task_that_a_batch_merged_checks_nothing(self):
        tasks = self.tasks("twice", "other")
        self.hold.touch()
        with LockHolder(self.store):
            # Waits by itself for its turn only after the other one's check began
            first = self.wait_in_background(tasks["twice"], settings={"plyline.every": str(NEVER)})
            self.wait_for_line("twice")
            second = self.wait_in_background(tasks["twice"], settings={"plyline.every": "4"})
            self.until(lambda: "waiting for the lock" in second.out.read_text(), "the queue")
            other = self.wait_in_background(tasks["other"])
            self.wait_for_line("other")
        self.wait_for_check()
        self.assertEqual(self.checker({"other": other, "second": second})[0], "other")
        # With no remote only the first wait deletes the branch of the task, and here it doesn't get to it
        os.kill(first.pid, signal.SIGSTOP)
        self.go_on()
        self.assertExit(self.result(other), 0)
        self.assertExit(self.result(second), 0, f"twice is already merged into {BASE}")
        self.assertEqual(len(self.checks()), 1)
        os.kill(first.pid, signal.SIGCONT)
        self.assertExit(self.result(first), 0, f"twice merged into {BASE}")
        self.assertNotIn("refs/heads/twice", self.refs())
        self.assertEqual(sorted(self.merged_branches()), ["other", "twice"])

    def hook(self, name, text):
        path = self.store / ("hooks" if self.store == self.remote else ".git/hooks") / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"#!/bin/sh\n{text}".encode())
        path.chmod(0o755)

    def merge_in_a_batch(self, branch):
        """What the wait of another task leaves in the remote right after it merged this one: {ref: sha or None}"""
        identify(self.store, "someone")
        message = f"Merge {branch} into {BASE}\n\nTask {branch}\n\nbase: {BASE}\ncheck: true\nbatch: 0123abcd"
        merge = git(self.store, "commit-tree", f"refs/heads/{branch}^{{tree}}", "-p", BASE, "-p", f"refs/heads/{branch}",
                    "-m", message)
        # git deletes no branch that a worktree has checked out
        gone = [f"refs/plyline/work/{branch}"] + ([] if self.SELF else [f"refs/heads/{branch}"])
        return {f"refs/heads/{BASE}": merge, **dict.fromkeys(gone)}

    def test_a_task_that_a_batch_merged_just_before_its_wait_got_the_lock_is_not_checked_again(self):
        task = self.start("late", task_files("late"))
        moves = self.merge_in_a_batch("late")
        commands = [f"git update-ref {ref} {sha}" if sha else f"git update-ref -d {ref}" for ref, sha in moves.items()]
        self.hook("post-receive", 'while read old new ref; do\n  case "$ref" in refs/plyline/lock/*)\n    '
                  + "; ".join(commands) + " ;;\n  esac\ndone\n")
        self.assertExit(self.result(self.wait_in_background(task)), 0, 
                        f"late merged into {BASE} as {moves[f'refs/heads/{BASE}'][:7]}")
        self.assertEqual(self.checks(), [])
        self.assertNotIn("refs/heads/late", self.refs())

    def test_a_new_task_with_the_same_name_and_commit_is_not_merged_for_the_old_one(self):
        tasks = self.tasks("a", "b", "c")
        taken = "b"
        self.hold.touch()
        # Its own wait looks too rarely to take the task out of the batch itself
        waits = self.line_up_behind("a", tasks, settle=1)
        self.wait_for_check()
        ref = f"refs/plyline/work/{taken}"
        identify(self.store, "someone")
        # plyline start begins a record without a parent
        record = git(self.store, "commit-tree", f"{ref}^{{tree}}", "-m", git(self.store, "log", "-1", "--format=%B", ref))
        git(self.store, "update-ref", ref, record)
        self.go_on()
        self.assertExit(self.result(waits.pop(taken)), 8, "another task has its name now")
        self.assertAllMerged(waits)
        self.assertEqual(self.sha(ref), record)
        self.assertEqual(sorted(self.merged_branches()), sorted(waits))


class BatchSameTaskInOneRepoTest(BatchSameTaskTest):
    SELF = True


class BatchReopenedTaskTest(BatchCase):
    def test_a_task_dropped_and_started_again_elsewhere_during_the_check_is_left_alone(self):
        tasks = {name: self.start(name, task_files(name)) for name in ("a", "b", "c")}
        elsewhere = self.clone("elsewhere")
        waits = self.checked_together(tasks)
        checker, _ = self.checker(waits)
        again = next(name for name in tasks if name != checker)
        self.assertExit(self.plyline(tasks[again], "drop"), 0)
        self.start(again, task_files("another"), where=elsewhere)
        new = {ref: sha for ref, sha in self.refs().items() if ref.endswith(f"/{again}")}
        self.assertEqual(len(new), 2)
        # Or the others would give it the time to join
        self.assertExit(self.plyline(elsewhere.with_name("elsewhere-worktrees") / again, "status", "waiting: approval"), 0)
        self.go_on()
        self.assertExit(self.result(waits.pop(again)), 8, f"{again} was dropped")
        self.assertAllMerged(waits)
        self.assertEqual(self.sha(f"refs/heads/{again}"), new[f"refs/heads/{again}"])
        self.assertIn(f"refs/plyline/work/{again}", self.refs())
        self.assertEqual(sorted(self.merged_branches()), sorted(waits))


if __name__ == "__main__":
    unittest.main()
