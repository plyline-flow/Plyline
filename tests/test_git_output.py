"""What git prints reads the same whatever encoding this machine uses, for the commands as for the dashboard"""
import re
import subprocess
import sys

from support import BASE, SRC, TESTS, PlylineTest, git

sys.path.insert(0, str(SRC))

from plyline import risk, settings  # noqa: E402
from plyline.dashboard.background_git import BackgroundGit  # noqa: E402
from plyline.git import Git, GitError  # noqa: E402

DROP_THREE = TESTS.replace("    def test_three(self):\n        self.assertEqual(1, 1)\n\n", "")


def commit_bytes(path, files, message):
    """Like support.write, which leaves the encoding to the machine"""
    for name, content in files.items():
        (path / name).write_bytes(content)
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", message)
    return git(path, "rev-parse", "HEAD")


class GitOutputTest(PlylineTest):
    def review(self, reader, old, new):
        return risk.review(reader, old, new, settings.load(Git(self.main)).risk_paths, [])

    def test_the_dashboard_and_the_commands_find_the_same_digests(self):
        test = "    def test_{}(self):\n        self.assertEqual('{}', name)\n\n"
        for name, content in (("names that are not ASCII", (TESTS + test.format("總和", "é")).encode()),
                              ("bytes that are not UTF-8", (TESTS + test.format("caf", "\xe9")).encode("latin-1"))):
            with self.subTest(name):
                old = commit_bytes(self.main, {"test_lib.py": content}, "add a test")
                new = commit_bytes(self.main, {"test_lib.py": TESTS.encode()}, "remove it")
                found = self.review(Git(self.main), old, new)
                self.assertEqual(len(found.tests.lost()), 1)
                self.assertEqual(found, self.review(BackgroundGit(self.main), old, new))

    def test_an_emptied_test_counts_in_a_file_that_is_not_utf_8(self):
        latin = TESTS.replace("class", "# caf\xe9\nclass").encode("latin-1")
        old = commit_bytes(self.main, {"test_lib.py": latin}, "a comment")
        emptied = latin.replace(b"self.assertEqual(1, 1)", b"pass", 1)
        new = commit_bytes(self.main, {"test_lib.py": emptied}, "empty one")
        self.assertEqual(self.review(Git(self.main), old, new).tests.hollow, [("test_lib.py", "test_one (empty)")])

    def commit_with_file(self, name, content):
        """A commit of one file, whose name this machine's file system may not take"""
        blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.main, input=content.encode(),
                              capture_output=True, check=True).stdout.strip()
        entry = b"100644 blob " + blob + b"\t" + name + b"\0"
        tree = subprocess.run(["git", "mktree", "-z"], cwd=self.main, input=entry, capture_output=True,
                              check=True).stdout.decode().strip()
        return git(self.main, "commit-tree", tree, "-m", "a file", "-p", git(self.main, "rev-parse", "HEAD"))

    def test_a_test_file_whose_name_is_not_utf_8_is_refused_rather_than_passed_unread(self):
        # The name git gives can't be handed back to it, so the lines the file loses would never be seen
        name = b"test_caf\xe9.py"
        old, new = self.commit_with_file(name, TESTS), self.commit_with_file(name, DROP_THREE)
        for reader in (Git(self.main), BackgroundGit(self.main)):
            with self.subTest(type(reader).__name__), self.assertRaisesRegex(GitError, "UTF-8"):
                risk.hits(reader, old, new, [])

    def test_a_title_or_a_test_name_the_output_cannot_hold_does_not_end_the_command(self):
        ascii_only = {"PYTHONIOENCODING": "ascii"}
        test = "    def test_總和(self):\n        self.assertEqual(2, 1 + 1)\n\n"
        git(self.main, "switch", "-q", "-c", "seed", self.beta)
        commit_bytes(self.main, {"test_lib.py": (TESTS + test).encode()}, "add a test")
        git(self.main, "push", "-q", "origin", f"HEAD:{BASE}")
        worktree = self.start("lost", title="Drop the 總和 test")
        commit_bytes(worktree, {"test_lib.py": TESTS.encode()}, "drop it")
        self.push(worktree)
        self.assertExit(self.plyline(worktree, "list", env=ascii_only), 0, "Drop the \\u7e3d\\u548c test")
        digest = re.search(r"--digest ([0-9a-f]{8})", self.plyline(worktree, "wait", env=ascii_only).out)[1]
        self.assertExit(self.plyline(worktree, "approve", "lost", "--digest", digest, env=ascii_only), 0,
                        "test_lib.py: test_\\u7e3d\\u548c")
