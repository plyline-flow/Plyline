"""A wait merges only the task it began with, also when that was dropped and another one got its name"""
import subprocess
import time
import unittest

from support import BASE, LockHolder, git, identify, write
from test_wait_approval import SOME_LOOKS, ForApprovalCase
from test_wait_state import B, LONG

from plyline import wait_state
from plyline.git import Git

OTHER = "fewer was dropped, and another task has its name now"
HALF_DONE = {"feature_half.py": "def main(): pass\n"}


class SameTaskCase(ForApprovalCase):
    def other_record(self):
        """What plyline start writes for a new task"""
        here = Git(self.store)
        identify(self.store, "someone")
        return here.note(f"Something else\n\nscope: other\nbase: {BASE}\nstatus: started")

    def replace(self):
        """Another task gets the name between two looks of the wait: returns its branch and record"""
        identify(self.store, "someone")
        half = git(self.store, "commit-tree", f"{BASE}^{{tree}}", "-p", BASE, "-m", "half done")
        moved = {"refs/heads/fewer": half, "refs/plyline/work/fewer": self.other_record()}
        subprocess.run(["git", "update-ref", "--stdin"], cwd=self.store, check=True,
                       input="".join(f"update {ref} {sha}\n" for ref, sha in moved.items()).encode())
        return moved

    def when_the_lock_is_taken(self, command):
        """Has the remote run this as soon as it gave the wait the lock"""
        hook = self.store / ("hooks" if self.store == self.remote else ".git/hooks") / "post-receive"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_bytes('#!/bin/sh\nwhile read old new ref; do\n  case "$ref" in refs/plyline/lock/*)\n'
                         f'    {command} ;;\n  esac\ndone\n'.encode())
        hook.chmod(0o755)

    def assertLeftAlone(self, moved, seeded):
        refs = self.refs()
        self.assertEqual({ref: refs.get(ref) for ref in moved}, moved)
        self.assertEqual(self.base_sha(), seeded)
        self.assertEqual(self.refs("refs/plyline/lock/"), {})
        # What the first task's wait ended with says nothing about the one there now
        self.assertEqual(self.states(), {})


class SameTaskTest(SameTaskCase):
    def test_a_wait_that_stays_for_an_approval_leaves_the_other_task_alone(self):
        seeded = self.base_sha()
        _, wait, _ = self.staying()
        moved = self.replace()
        out = self.ended(wait, 8, OTHER)
        self.assertNotIn("plyline wait", out.split(OTHER)[1])
        self.assertLeftAlone(moved, seeded)

    def test_a_queued_wait_leaves_the_other_task_alone(self):
        seeded = self.base_sha()
        worktree = self.start("fewer", B)
        with LockHolder(self.store):
            wait = self.background(worktree)
            self.until_phase("fewer", wait_state.WAITING)
            moved = self.replace()
            self.ended(wait, 8, OTHER)
        self.assertLeftAlone(moved, seeded)

    def test_a_queued_wait_that_names_its_commit_says_the_same(self):
        worktree = self.start("fewer", B)
        with LockHolder(self.store):
            wait = self.background(worktree, "--head", git(worktree, "rev-parse", "HEAD"))
            self.until_phase("fewer", wait_state.WAITING)
            self.replace()
            self.ended(wait, 8, OTHER)

    def test_another_task_at_the_same_commit_as_the_lock_is_taken_is_left_alone(self):
        seeded = self.base_sha()
        worktree = self.start("fewer", B)
        moved = {"refs/heads/fewer": git(worktree, "rev-parse", "HEAD"), "refs/plyline/work/fewer": self.other_record()}
        self.when_the_lock_is_taken(f"git update-ref refs/plyline/work/fewer {moved['refs/plyline/work/fewer']}")
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 8, OTHER)
        self.assertNotIn("Checking", result.out)
        self.assertLeftAlone(moved, seeded)

    def test_updates_of_its_own_record_dont_end_a_wait_that_stays_for_an_approval(self):
        worktree, wait, digest = self.staying()
        self.assertExit(self.plyline(worktree, "status", "waiting: approval"), 0)
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest} worded better"), 0)
        time.sleep(SOME_LOOKS)
        self.assertExit(self.plyline(worktree, "status", "still waiting"), 0)
        time.sleep(SOME_LOOKS)
        self.assertIsNone(wait.poll())
        self.approved(worktree, digest)
        self.ended(wait, 0, f"fewer merged into {BASE}")
        self.assertIn(f"risk: {digest} worded better", git(self.store, "log", "-1", "--format=%B", BASE))

    def test_updates_of_its_own_record_dont_end_a_queued_wait(self):
        worktree = self.start("fewer", B)
        with LockHolder(self.store):
            wait = self.background(worktree)
            self.until_phase("fewer", wait_state.WAITING)
            self.assertExit(self.plyline(worktree, "status", "waiting for its turn"), 0)
            self.assertExit(self.plyline(worktree, "status", "--risk", "1a2b3c4d a reason"), 0)
            time.sleep(SOME_LOOKS)
            self.assertIsNone(wait.poll())
        self.ended(wait, 0, f"fewer merged into {BASE}")


class SameTaskWithRemoteTest(SameTaskCase):
    def start_again(self, other):
        """Another clone begins a task with the name that just became free"""
        git(other, "switch", "-q", "main")
        git(other, "branch", "-D", "fewer")
        self.start("fewer", HALF_DONE, where=other, title="Something else")
        return {ref: self.sha(ref) for ref in ("refs/heads/fewer", "refs/plyline/work/fewer")}

    def cut_off(self, worktree):
        """The remote is out of reach for this clone; returns what ends that"""
        url = git(worktree, "remote", "get-url", "origin")
        git(worktree, "remote", "set-url", "origin", str(self.tmp / "gone.git"))
        return lambda: git(worktree, "remote", "set-url", "origin", url)

    def test_a_task_another_clone_dropped_and_started_again_is_left_alone(self):
        seeded = self.base_sha()
        worktree, wait, _ = self.staying()
        reconnect = self.cut_off(worktree)
        other = self.clone("other")
        git(other, "switch", "-q", "fewer")
        self.assertExit(self.plyline(other, "drop"), 0)
        moved = self.start_again(other)
        reconnect()
        self.ended(wait, 8, OTHER)
        self.assertLeftAlone(moved, seeded)

    def test_a_task_another_clone_merged_before_the_name_was_used_again_ends_well(self):
        worktree, wait, digest = self.staying()
        reconnect = self.cut_off(worktree)
        other = self.clone("other")
        git(other, "switch", "-q", "fewer")
        self.approved(other, digest)
        self.assertExit(self.plyline(other, "wait"), 0)
        merged = self.base_sha()
        moved = self.start_again(other)
        reconnect()
        self.ended(wait, 0, f"fewer is already merged into {BASE}")
        self.assertLeftAlone(moved, merged)


class SameTaskInOneRepoTest(SameTaskTest):
    SELF = True


if __name__ == "__main__":
    unittest.main()
