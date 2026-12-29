"""Another git may rewrite the repo's config at any time, such as when a task starts, and on Windows no git can read it
in the moment the new file takes the old one's place. A folder in its place fails the same way on every system"""
import contextlib
import sys
import time
import unittest
from unittest import mock

from support import SRC, PlylineTest, git

sys.path.insert(0, str(SRC))

from plyline.dashboard.background_git import BackgroundGit  # noqa: E402
from plyline.git import EMPTY_TREE, Git, GitError, Push  # noqa: E402

UNREAD = "fatal: unknown error occurred while reading the configuration files"


class RewrittenConfigTest(PlylineTest):
    def setUp(self):
        super().setUp()
        self.config, self.kept = self.main / ".git" / "config", self.tmp / "kept"

    def take_away(self):
        self.config.rename(self.kept)
        self.config.mkdir()

    def put_back(self, *_):
        if self.kept.exists():
            self.config.rmdir()
            self.kept.rename(self.config)

    @contextlib.contextmanager
    def config_back_after_a_pause(self):
        self.take_away()
        try:
            with mock.patch("time.sleep", self.put_back):
                yield
        finally:
            self.put_back()

    def test_commands_go_through_once_the_config_is_back(self):
        head = git(self.main, "rev-parse", "HEAD")
        for kind in (Git, BackgroundGit):
            for name, ask, expected in (
                    ("merge-base", lambda reader: reader.out("merge-base", head, head), head),
                    ("is_ancestor", lambda reader: reader.is_ancestor(head, head), True),
                    ("note", lambda reader: reader.out("show", "-s", "--format=%T", reader.note("said")), EMPTY_TREE),
                    ("push", lambda reader: reader.push(f"{head}:refs/kept/{kind.__name__}"), Push.OK)):
                with self.subTest(name, kind=kind.__name__), self.config_back_after_a_pause():
                    self.assertEqual(ask(kind(self.main)), expected)

    def test_a_setting_doesnt_pass_for_one_that_isnt_there(self):
        git(self.main, "config", "plyline.turn", "7")
        for kind in (Git, BackgroundGit):
            for name, ask, expected in (("config", lambda reader: reader.config("plyline.turn", "60"), "7"),
                                        ("config_all", lambda reader: reader.config_all("plyline.turn"), ["7"])):
                with self.subTest(name, kind=kind.__name__), self.config_back_after_a_pause():
                    self.assertEqual(ask(kind(self.main)), expected)

    def test_the_dashboard_keeps_to_the_ssh_command_that_is_set(self):
        git(self.main, "config", "core.sshCommand", "ssh -i key")
        with self.config_back_after_a_pause():
            shown = BackgroundGit(self.main).out("-c", "alias.shown=!echo $GIT_SSH_COMMAND", "shown")
        self.assertEqual(shown, "ssh -i key -o BatchMode=yes")

    def test_a_config_that_stays_unreadable_soon_fails_with_what_git_says(self):
        self.take_away()
        self.addCleanup(self.put_back)
        for kind in (Git, BackgroundGit):
            with self.subTest(kind.__name__):
                began = time.monotonic()
                with self.assertRaises(GitError) as failed:
                    kind(self.main).out("merge-base", "HEAD", "HEAD")
                self.assertLess(time.monotonic() - began, 5)
                lines = str(failed.exception).splitlines()
                self.assertEqual((lines[0], lines[-1]), ("git merge-base HEAD HEAD failed:", UNREAD))
                self.assertEqual(kind(self.main).config("plyline.turn", "60"), "60")

    def test_other_failures_are_not_tried_again(self):
        with mock.patch("time.sleep") as pause:
            self.assertFalse(Git(self.main).ok("rev-parse", "--verify", "-q", "refs/heads/none"))
            self.assertIsNone(Git(self.main).config("plyline.none"))
            with self.assertRaisesRegex(GitError, "none"):
                Git(self.main).out("merge-base", "none", "HEAD")
        pause.assert_not_called()

    def test_a_worktree_whose_branch_was_made_already_is_not_added_again(self):
        """git worktree add runs other gits, and one of those can fail like this once there is a branch"""
        hook = self.main / ".git" / "hooks" / "post-checkout"
        hook.parent.mkdir(exist_ok=True)
        hook.write_bytes(f"#!/bin/sh\necho '{UNREAD}' >&2\nexit 128\n".encode())
        hook.chmod(0o755)
        with self.assertRaises(GitError) as failed:
            Git(self.main).run("worktree", "add", "-q", "-b", "made", str(self.tmp / "made"))
        self.assertEqual(str(failed.exception).splitlines()[1:], [UNREAD])
        self.assertTrue(Git(self.main).ok("rev-parse", "--verify", "-q", "refs/heads/made"))


if __name__ == "__main__":
    unittest.main()
