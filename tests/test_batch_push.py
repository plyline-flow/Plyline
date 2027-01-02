"""The one push that merges a batch: what the waits do when it hangs, its answer is lost or the remote turns it down"""
import os
import shutil
import signal
import sys
import unittest

from batch_case import BatchCase, task_files
from support import BASE, PYTHON

# Stands in for git at the first push that moves the base
GIT = """#!{python}
import os, signal, subprocess, sys, time
args = sys.argv[1:]
if "push" in args and any(arg.endswith(":refs/heads/{base}") and not arg.startswith("--") for arg in args):
    try:
        os.close(os.open({once!r}, os.O_CREAT | os.O_EXCL))
    except FileExistsError:
        pass
    else:
{instead}
os.execv({git!r}, [{git!r}, *args])
"""
PUSH = "subprocess.run([{git!r}, *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)"


class PushCase(BatchCase):
    def tasks(self, *names):
        return {name: self.start(name, task_files(name)) for name in names}

    def with_git(self, *instead):
        """An environment whose git runs these lines in place of the first push that moves the base"""
        if sys.platform == "win32":
            self.skipTest("a script can't stand in for git on Windows")
        folder, self.pushed = self.tmp / "git-bin", self.tmp / "pushed"
        folder.mkdir()
        real = shutil.which("git")
        lines = "\n".join(f"        {line.format(git=real)}" for line in instead)
        (folder / "git").write_text(GIT.format(python=PYTHON, base=BASE, once=str(self.pushed), git=real, instead=lines))
        (folder / "git").chmod(0o755)
        return {"PATH": f"{folder}{os.pathsep}{os.environ['PATH']}"}


class BatchPushTest(PushCase):
    def test_a_push_that_hangs_holds_up_nobody_else(self):
        tasks = self.tasks("a", "b", "late")
        hanging = self.tmp / "hanging"
        hanging.touch()
        late = tasks.pop("late")
        env = self.with_git(f"while os.path.exists({str(hanging)!r}): time.sleep(0.1)", "sys.exit(128)")
        self.hold.touch()
        waits = self.line_up(tasks, env=env, settle=0)
        self.wait_for_check()
        stuck, process = self.checker(waits)
        self.go_on()
        self.until(self.pushed.exists, "the push")
        waits["late"] = self.wait_in_background(late, settle=0)
        del waits[stuck]
        # Takes the lock over after plyline.turn, while the push still hangs
        self.assertAllMerged(waits)
        self.assertIsNone(process.poll())
        hanging.unlink()
        self.assertAllMerged({stuck: process})
        self.assertBaseSound(self.seeded, 3)

    def test_a_push_that_landed_without_an_answer_merged_all_of_them(self):
        tasks = self.tasks("a", "b", "c")
        waits = self.line_up(tasks, env=self.with_git(PUSH, "sys.exit(128)"))
        self.assertAllMerged(waits)
        self.assertEqual(len(self.checks()), 1)
        self.assertBaseSound(self.seeded, 3)

    def refuse_to_delete(self, *refs):
        hook = self.store / ("hooks" if self.store == self.remote else ".git/hooks") / "update"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_bytes(f'#!/bin/sh\ncase "$1 $3" in\n{"|".join(f"{ref}*00000000" for ref in refs)})\n'
                         '  echo "$1 is protected" >&2; exit 1 ;;\nesac\n'.encode())
        hook.chmod(0o755)

    def test_a_ref_the_remote_wont_let_go_of_stops_only_its_own_task(self):
        tasks = self.tasks("a", "b", "c")
        # With no remote nobody but b's own wait deletes its branch
        self.refuse_to_delete("refs/plyline/work/b" if self.SELF else "refs/heads/b")
        waits = self.line_up(tasks, settle=1)
        self.assertExit(self.result(waits.pop("b")), 8, "is protected")
        self.assertAllMerged(waits)
        self.assertEqual(sorted(self.merged_branches()), ["a", "c"])
        self.assertIn("refs/heads/b", self.refs())
        self.assertBaseSound(self.seeded, 2)


class BatchPushInOneRepoTest(BatchPushTest):
    SELF = True


class BatchPushedByAKilledWaitTest(PushCase):
    """With no remote, the killed wait leaves the branch the last test of test_batch_changes is about"""

    def test_the_others_end_when_the_wait_that_merged_them_died_before_it_told_them(self):
        tasks = self.tasks("a", "b", "c")
        waits = self.line_up(tasks, env=self.with_git(PUSH, "os.kill(os.getppid(), signal.SIGKILL)", "sys.exit(0)"))
        results = {name: self.result(wait) for name, wait in waits.items()}
        [killed] = [name for name, result in results.items() if result.code == -signal.SIGKILL]
        del waits[killed]
        self.assertAllMerged(waits)
        self.assertEqual(len(self.checks()), 1)
        self.assertExit(self.plyline(tasks[killed], "wait"), 0, f"{killed} is already merged into {BASE}")
        self.assertBaseSound(self.seeded, 3)


if __name__ == "__main__":
    unittest.main()
