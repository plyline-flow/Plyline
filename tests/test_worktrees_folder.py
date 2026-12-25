"""Repos whose git directories sit side by side, as bare repos and submodules do, each keep their own worktrees"""
from support import BASE, PlylineTest, git, identify, write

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
        bare = self.tmp / "repos" / f"{name}.git"
        git(self.tmp, "clone", "-q", "--bare", str(remote), str(bare))
        git(bare, "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
        checkout = self.tmp / "checkouts" / name
        git(bare, "worktree", "add", "-q", "--detach", str(checkout), "main")
        identify(checkout)
        self.configure(checkout)
        return checkout, remote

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
