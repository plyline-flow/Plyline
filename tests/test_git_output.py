"""What git prints reads the same whatever encoding this machine uses, for the commands as for the dashboard"""
import re
import subprocess
import sys
import time

from support import BASE, SRC, TESTS, PlylineTest, git

sys.path.insert(0, str(SRC))

from plyline import overview, risk, settings  # noqa: E402
from plyline.dashboard import board  # noqa: E402
from plyline.dashboard.background_git import BackgroundGit  # noqa: E402
from plyline.dashboard.claude_source import Snapshot  # noqa: E402
from plyline.git import Git, GitError  # noqa: E402

DROP_THREE = TESTS.replace("    def test_three(self):\n        self.assertEqual(1, 1)\n\n", "")
WORKFLOW = ".github/workflows/ci.yml"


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

    def changed(self, name, before, after):
        """The commits before and after a change to one file, given as bytes"""
        (self.main / name).parent.mkdir(parents=True, exist_ok=True)
        return commit_bytes(self.main, {name: before}, "before"), commit_bytes(self.main, {name: after}, "after")

    def assertRefused(self, old, new, message):
        for reader in (Git(self.main), BackgroundGit(self.main)):
            with self.subTest(type(reader).__name__), self.assertRaisesRegex(GitError, message):
                self.review(reader, old, new)

    def test_the_dashboard_and_the_commands_find_the_same_digests(self):
        test = "    def test_總和(self):\n        self.assertEqual('é\ufffd', name)\n\n"
        for name, before, after in (("test_lib.py", (TESTS + test).encode(), TESTS.encode()),
                                    (WORKFLOW, b"name: caf\xe9\n", b"name: cafe\n")):
            with self.subTest(name):
                old, new = self.changed(name, before, after)
                found = self.review(Git(self.main), old, new)
                self.assertIn(name, found.record)
                self.assertEqual(found, self.review(BackgroundGit(self.main), old, new))

    def test_contents_that_differ_only_in_a_byte_that_is_not_utf_8_have_different_digests(self):
        old, acute = self.changed(WORKFLOW, b"name: ci\n", b"name: caf\xe9\n")
        grave = commit_bytes(self.main, {WORKFLOW: b"name: caf\xe8\n"}, "another byte")
        for reader in (Git(self.main), BackgroundGit(self.main)):
            with self.subTest(type(reader).__name__):
                self.assertNotEqual(self.review(reader, old, acute).reason_digest,
                                    self.review(reader, old, grave).reason_digest)

    def test_a_lost_test_in_a_file_that_is_not_utf_8_is_refused(self):
        lost = "    def test_café(self):\n        self.assertEqual(1, 1)\n\n".encode("latin-1")
        old, new = self.changed("test_lib.py", TESTS.encode() + lost, TESTS.encode())
        self.assertRefused(old, new, "test_lib.py.*UTF-8")

    def test_an_empty_test_in_a_file_that_is_not_utf_8_is_refused_wherever_the_other_bytes_are(self):
        latin = TESTS.replace("import unittest\n", "# coding: latin-1\nimport unittest\ncafé = 1\n").encode("latin-1")
        emptied = latin.replace(b"self.assertEqual(1, 1)", b"pass", 1)
        self.assertRefused(*self.changed("test_new.py", b"", emptied), "test_new.py.*UTF-8")
        self.assertRefused(*self.changed("test_old.py", latin, emptied), "test_old.py.*UTF-8")

    def test_a_replacement_character_that_a_file_or_its_name_really_has_is_nothing_special(self):
        name = "test_\ufffd.py"
        old, new = self.changed(name, (TESTS + "# \ufffd\n").encode(), (DROP_THREE + "# \ufffd!\n").encode())
        for reader in (Git(self.main), BackgroundGit(self.main)):
            with self.subTest(type(reader).__name__):
                self.assertEqual(self.review(reader, old, new).tests.lost(), [(name, "test_three")])

    def commit_with_file(self, name, content):
        """A commit of one file, whose name this machine's file system may not take"""
        blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.main, input=content.encode(),
                              capture_output=True, check=True).stdout.strip()
        entry = b"100644 blob " + blob + b"\t" + name + b"\0"
        tree = subprocess.run(["git", "mktree", "-z"], cwd=self.main, input=entry, capture_output=True,
                              check=True).stdout.decode().strip()
        return git(self.main, "commit-tree", tree, "-m", "a file", "-p", git(self.main, "rev-parse", "HEAD"))

    def test_a_test_file_whose_name_is_not_utf_8_is_refused(self):
        name = b"test_caf\xe9.py"
        old, new = self.commit_with_file(name, TESTS), self.commit_with_file(name, DROP_THREE)
        for reader in (Git(self.main), BackgroundGit(self.main)):
            with self.subTest(type(reader).__name__), self.assertRaisesRegex(GitError, "UTF-8"):
                risk.hits(reader, old, new, [])

    def test_wait_ends_with_8_and_names_the_test_file_that_is_not_utf_8(self):
        worktree = self.start("latin")
        commit_bytes(worktree, {"test_latin.py": TESTS.encode() + b"# caf\xe9\n"}, "add tests")
        self.push(worktree)
        before = self.sha(f"refs/heads/{BASE}")
        self.assertExit(self.plyline(worktree, "wait"), 8, "test_latin.py")
        self.assertEqual(self.sha(f"refs/heads/{BASE}"), before)

    def test_deliver_still_lists_a_change_to_plain_lines_of_a_test_file_that_is_not_utf_8(self):
        latin = TESTS.encode() + b"# caf\xe9\n"
        git(self.main, "switch", "-q", "-c", "seed", self.beta)
        start = commit_bytes(self.main, {"test_lib.py": latin}, "a comment")
        commit_bytes(self.main, {"test_lib.py": b"import os\n" + latin}, "an import")
        git(self.main, "push", "-q", "origin", f"HEAD:{BASE}")
        self.assertExit(self.plyline(self.main, "deliver", "--into", "main", "--since", start), 0, "an import")

    def test_a_title_that_is_not_utf_8_reaches_neither_the_list_nor_the_dashboard_broken(self):
        self.start("task")
        ref = "refs/plyline/work/task"
        record = subprocess.run(["git", "cat-file", "commit", ref], cwd=self.remote, capture_output=True, check=True)
        odd = subprocess.run(["git", "hash-object", "-t", "commit", "-w", "--stdin"], cwd=self.remote,
                             input=record.stdout.replace(b"Task task", b"Task caf\xe9 one"), capture_output=True,
                             check=True).stdout.decode().strip()
        git(self.remote, "update-ref", ref, odd)
        self.assertExit(self.plyline(self.main, "list"), 0, "Task caf\\udce9 one")
        reader = BackgroundGit(self.main)
        now = time.time()
        found = board.build(overview.read(reader, settings.load(reader)), now, [], Snapshot((), None, 0), now, 7200, 60)
        self.assertEqual([row.title for row in found.tasks], ["Task caf one"])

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
