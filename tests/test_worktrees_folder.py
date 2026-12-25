"""Repos whose git directories sit side by side, as bare repos and submodules do, each keep their own worktrees, and a repo
doesn't get stuck on the gate another one left in its folder"""
import os
import shutil
import sys
import unittest

from support import BASE, PlylineTest, _remove_read_only, git, identify, write

FEATURE = {"feature_b.py": "def main(): pass\n"}


class WorktreesFolderTest(PlylineTest):
    def remote_with_history_of_its_own(self, name):
        """Without a commit only it has, every remote would hold the same commits and hide a mix-up"""
        seed = self.clone(f"{name}-seed")
        git(seed, "checkout", "-q", BASE)
        write(seed, {"name.txt": name}, f"only in {name}")
        remote = self.tmp / "remotes" / f"{name}.git"
        git(self.tmp, "clone", "-q", "--bare", str(seed), str(remote))
        return remote

    def bare_repo(self, name):
        """A bare clone under one folder with the others, and the worktree of it an agent starts in"""
        remote = self.remote_with_history_of_its_own(name)
        return self.bare_clone(name, remote), remote

    def bare_clone(self, name, remote):
        bare = self.tmp / "repos" / f"{name}.git"
        git(self.tmp, "clone", "-q", "--bare", str(remote), str(bare))
        git(bare, "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
        checkout = self.tmp / "checkouts" / name
        git(bare, "worktree", "add", "-q", "--detach", str(checkout), "main")
        identify(checkout)
        self.configure(checkout)
        return checkout

    def submodule(self, umbrella, name):
        remote = self.remote_with_history_of_its_own(name)
        git(umbrella, "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", str(remote), name)
        identify(umbrella / name)
        self.configure(umbrella / name)
        return umbrella / name, remote

    def assertEachMergesTheSameTaskName(self, repos):
        # All start before any merges, so that their worktrees exist at the same time
        worktrees = [self.start("feat/same", FEATURE, where=checkout) for checkout, _ in repos]
        self.assertEqual(len(set(worktrees)), len(repos), worktrees)
        for worktree, (_, remote) in zip(worktrees, repos):
            self.assertExit(self.plyline(worktree, "wait"), 0, f"merged into {BASE}")
            self.assertIn("feature_b.py", git(remote, "ls-tree", "--name-only", BASE).splitlines())

    def test_bare_repos_in_one_folder_each_merge_a_task_of_the_same_name(self):
        self.assertEachMergesTheSameTaskName([self.bare_repo("a"), self.bare_repo("b")])

    def test_submodules_of_one_repo_each_merge_a_task_of_the_same_name(self):
        umbrella = self.tmp / "umbrella"
        git(self.tmp, "init", "-q", str(umbrella))
        self.assertEachMergesTheSameTaskName([self.submodule(umbrella, "a"), self.submodule(umbrella, "b")])

    def test_a_clone_keeps_its_worktrees_next_to_itself(self):
        worktree = self.start("feat/b", FEATURE)
        self.assertEqual(worktree.resolve(), (self.tmp / "main-worktrees" / "feat-b").resolve())
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertTrue((self.tmp / "main-worktrees" / "_gate" / BASE.replace("/", "-")).is_dir())

    def merge(self, name, where):
        """Takes a task through start, wait and what wait says to do next"""
        worktree = self.start(name, {f"feature_{name}.py": "def main(): pass\n"}, where=where)
        self.assertExit(self.plyline(worktree, "wait"), 0, f"merged into {BASE}")
        git(where, "worktree", "remove", str(worktree))

    def test_a_clone_made_again_in_the_same_place_merges(self):
        clone = self.clone("again")
        self.merge("one", clone)
        shutil.rmtree(clone, onerror=_remove_read_only)
        self.merge("two", self.clone("again"))

    def test_a_bare_repo_made_again_in_the_same_place_merges(self):
        checkout, remote = self.bare_repo("a")
        self.merge("one", checkout)
        shutil.rmtree(checkout, onerror=_remove_read_only)
        shutil.rmtree(self.tmp / "repos" / "a.git", onerror=_remove_read_only)
        self.merge("two", self.bare_clone("a", remote))

    def test_a_repo_put_where_another_one_was_merges_and_so_does_the_one_that_moved(self):
        clone, moved = self.clone("spot"), self.tmp / "moved"
        self.merge("one", clone)
        clone.rename(moved)
        self.merge("two", self.clone("spot"))
        self.merge("three", moved)

    @unittest.skipIf(sys.platform == "win32" or os.geteuid() == 0, "needs a folder this user can't delete from")
    def test_a_left_over_gate_that_cannot_be_removed_ends_with_8_and_names_it(self):
        clone = self.clone("again")
        self.merge("one", clone)
        shutil.rmtree(clone, onerror=_remove_read_only)
        gate = self.tmp / "again-worktrees" / "_gate" / BASE.replace("/", "-")
        cache = gate / "cache"
        cache.mkdir()
        (cache / "kept").write_text("")
        cache.chmod(0o500)
        self.addCleanup(cache.chmod, 0o700)
        worktree = self.start("two", FEATURE, where=self.clone("again"))
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 8, str(gate))
        self.assertIn("delete it by hand", result.out)
        self.assertEqual(self.refs("refs/plyline/lock/"), {})

    def test_a_task_in_a_submodule_gets_the_section_init_wrote_into_its_checkout(self):
        umbrella = self.tmp / "umbrella"
        git(self.tmp, "init", "-q", str(umbrella))
        checkout, _ = self.submodule(umbrella, "a")
        self.assertExit(self.plyline(checkout, "init", "--rules"), 0)
        section = (checkout / "AGENTS.md").read_text()
        first = self.start("first", where=checkout)
        self.assertEqual((first / "AGENTS.md").read_text(), section)
        # An agent that starts its next task from a task's worktree gets it from the same checkout
        self.assertEqual((self.start("second", where=first) / "AGENTS.md").read_text(), section)
