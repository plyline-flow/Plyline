"""The history of waits that clones share through refs on the remote"""
import json
import shutil
import sys
import time
import unittest
from unittest import mock

from support import BASE, SRC, PlylineTest, git, write

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from plyline import shared_history, wait_history  # noqa: E402
from plyline.git import Git, GitError  # noqa: E402
from plyline.shared_history import HISTORY  # noqa: E402

A = {"feature_a.py": "def main(): pass\n"}
B = {"feature_b.py": "def main(): pass\n"}


class SharedCase(PlylineTest):
    def shared(self):
        return self.refs(HISTORY)

    def add(self, clone, branch):
        """What a wait of this clone leaves, without running one"""
        now = time.time()
        wait_history.add(clone / ".git", branch=branch, base=BASE, head=None, start=now, end=now, code=8, merged=None,
                         phases=())

    def branches(self, clone):
        """(branch, clone id) as this clone sees them all"""
        return [(entry.branch, entry.clone) for entry in shared_history.read(Git(clone), 0)]


class SharedWaitTest(SharedCase):
    def test_nothing_leaves_the_machine_until_a_person_turns_it_on(self):
        worktree = self.start("a", A)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertEqual(self.shared(), {})
        self.assertExit(self.plyline(self.main, "init", "--share-history"), 0, "everyone who can read the repo can read it")
        worktree = self.start("b", B)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertEqual(len(self.shared()), 1)
        self.assertEqual([branch for branch, _ in self.branches(self.main)], ["a", "b"])
        result = self.plyline(self.main, "init", "--no-share-history")
        self.assertExit(result, 0)
        self.assertNotIn("shareHistory", result.out)

    def test_stats_all_counts_the_waits_of_every_clone_that_shares_once(self):
        other = self.clone("other", {"plyline.shareHistory": "true"})
        git(self.main, "config", "plyline.shareHistory", "true")
        self.assertExit(self.plyline(self.start("a", A), "wait"), 0)
        failing = self.start("b", {**B, "FAIL": "x"}, where=other)
        self.assertExit(self.plyline(failing, "wait"), 2)
        write(failing, {"FAIL": None}, "fixed")
        self.assertExit(self.plyline(failing, "wait"), 0)
        self.assertEqual(len(self.shared()), 2)
        third = self.clone("third")
        for clone in (self.main, other, third):
            result = self.plyline(clone, "stats", "--all")
            self.assertExit(result, 0, "plyline wait in 2 clones, the last 14 days: 3 runs")
            self.assertIn("Results: merged 2, check failed 1", result.out)
        lines = [json.loads(line) for line in self.plyline(third, "stats", "--all", "--json").out.splitlines()]
        self.assertEqual([line["branch"] for line in lines], ["a", "b", "b"])
        self.assertEqual({HISTORY + line["clone"] for line in lines}, set(self.shared()))
        self.assertExit(self.plyline(third, "stats"), 0, "No plyline wait ended in this clone")

    def test_a_remote_that_refuses_the_history_changes_nothing_about_the_merge(self):
        git(self.main, "config", "plyline.shareHistory", "true")
        hook = self.remote / "hooks" / "update"
        hook.parent.mkdir(exist_ok=True)
        # Bytes, since the sh that runs hooks on Windows too reads only LF line endings
        hook.write_bytes(b'#!/bin/sh\ncase "$1" in refs/plyline/history/*) echo "no history here" >&2; exit 1;; esac\n')
        hook.chmod(0o755)
        result = self.plyline(self.start("a", A), "wait")
        self.assertExit(result, 0, f"a merged into {BASE}")
        self.assertIn("Couldn't share the history of this wait", result.out)
        self.assertLess(result.out.index("Couldn't share"), result.out.index("Next: "))
        hook.unlink()
        self.assertExit(self.plyline(self.start("b", B), "wait"), 0)
        self.assertEqual([branch for branch, _ in self.branches(self.clone("reader"))], ["a", "b"])

    def test_list_and_deliver_dont_mind_the_refs(self):
        git(self.main, "config", "plyline.shareHistory", "true")
        self.assertExit(self.plyline(self.start("a", A), "wait"), 0)
        self.assertExit(self.plyline(self.main, "deliver"), 0, "a")
        self.assertNotIn("history", self.plyline(self.main, "list").out)

    def test_a_value_that_is_no_boolean_is_named(self):
        git(self.main, "config", "plyline.shareHistory", "maybe")
        self.assertExit(self.plyline(self.main, "stats"), 8, "plyline.shareHistory is neither true nor false")


class ShareTest(SharedCase):
    def test_each_copy_takes_the_place_of_the_one_before(self):
        for branch in "abc":
            self.add(self.main, branch)
            shared_history.share(Git(self.main))
        self.assertEqual(len(self.shared()), 1)
        commit, = self.shared().values()
        self.assertEqual(git(self.remote, "rev-list", "--count", commit), "1")
        self.assertEqual(git(self.remote, "ls-tree", "--name-only", commit), "history.jsonl")
        self.assertEqual([branch for branch, _ in self.branches(self.clone("reader"))], ["a", "b", "c"])

    def test_the_older_file_is_shared_too(self):
        with mock.patch.object(wait_history, "FULL", 1):
            self.add(self.main, "a")
            self.add(self.main, "b")
        shared_history.share(Git(self.main))
        self.assertEqual([branch for branch, _ in self.branches(self.clone("reader"))], ["a", "b"])

    def test_a_copied_repo_gets_a_ref_of_its_own_and_loses_nobody_a_line(self):
        self.add(self.main, "before")
        shared_history.share(Git(self.main))
        copy = self.tmp / "copy"
        shutil.copytree(self.main, copy)
        self.add(self.main, "in main")
        shared_history.share(Git(self.main))
        self.add(copy, "in copy")
        shared_history.share(Git(copy))
        self.add(self.main, "in main again")
        shared_history.share(Git(self.main))
        self.assertEqual(len(self.shared()), 2)
        found = self.branches(self.clone("reader"))
        self.assertEqual([branch for branch, _ in found], ["before", "in main", "in copy", "in main again"])

    def test_a_push_whose_answer_got_lost_keeps_the_ref(self):
        self.add(self.main, "a")
        shared_history.share(Git(self.main))
        real = Git.push_with_reason

        def unanswered(self_, *refspecs, leases=()):
            real(self_, *refspecs, leases=leases)
            return shared_history.Push.FAILED, "the line went dead"
        self.add(self.main, "b")
        with mock.patch.object(Git, "push_with_reason", unanswered), self.assertRaises(GitError):
            shared_history.share(Git(self.main))
        self.add(self.main, "c")
        shared_history.share(Git(self.main))
        self.assertEqual(len(self.shared()), 1)

    def test_a_deleted_ref_comes_back_with_everything(self):
        self.add(self.main, "a")
        shared_history.share(Git(self.main))
        ref, = self.shared()
        git(self.main, "push", "-q", "origin", "--delete", ref)
        self.add(self.main, "b")
        shared_history.share(Git(self.main))
        self.assertEqual(list(self.shared()), [ref])
        self.assertEqual([branch for branch, _ in self.branches(self.clone("reader"))], ["a", "b"])

    def test_waits_that_end_at_once_leave_every_line(self):
        def one(branch):
            self.add(self.main, branch)
            shared_history.share(Git(self.main))
        self.concurrently({branch: lambda branch=branch: one(branch) for branch in "abcd"})
        self.assertEqual(sorted(branch for branch, _ in self.branches(self.clone("reader"))), list("abcd"))


class NoRemoteTest(SharedCase):
    SELF = True

    def test_with_no_remote_it_stays_here_and_all_means_this_clone(self):
        git(self.main, "config", "plyline.shareHistory", "true")
        self.assertExit(self.plyline(self.start("a", A), "wait"), 0)
        self.assertEqual(self.shared(), {})
        self.assertExit(self.plyline(self.main, "stats", "--all"), 0, "plyline wait in 1 clone, the last 14 days: 1 run")


if __name__ == "__main__":
    unittest.main()
