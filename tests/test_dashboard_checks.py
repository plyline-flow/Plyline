"""How long the last checks took, read from when this machine's own pushes landed"""
import sys
import time
import unittest

from support import BASE, SRC, PlylineTest, git

sys.path.insert(0, str(SRC))

from plyline import settings  # noqa: E402
from plyline.dashboard.background_git import BackgroundGit  # noqa: E402
from plyline.dashboard.checks import Checks  # noqa: E402
from plyline.dashboard.feed import Feed  # noqa: E402
from plyline.git import Git  # noqa: E402

TRACKING = f"refs/remotes/origin/{BASE}"


class ChecksTest(PlylineTest):
    def setUp(self):
        super().setUp()
        self.now = int(time.time()) - 100_000

    def merged(self, began, took, said="update by push", ref=TRACKING, check="make test", subject=None):
        """A merge as plyline wait makes it whose check began then, and the reflog entry of when it landed"""
        tree, old = git(self.main, "rev-parse", f"{ref}^{{tree}}"), git(self.main, "rev-parse", ref)
        side = git(self.main, "commit-tree", tree, "-p", old, "-m", "work")
        message = f"{subject or f'Merge feat/a into {BASE}'}\n\nA title\n\ncheck: {check}"
        made = git(self.main, "commit-tree", tree, "-p", old, "-p", side, "-m", message,
                   env={"GIT_COMMITTER_DATE": f"{self.now + began} +0000"})
        git(self.main, "update-ref", "-m", said, ref, made,
            env={"GIT_COMMITTER_DATE": f"{self.now + began + took} +0000"})
        return made

    def typical(self, remote="origin"):
        reader = BackgroundGit(self.main, remote)
        return Checks(reader).typical(BASE, "any")

    def test_it_is_the_median_of_the_last_five(self):
        self.assertIsNone(self.typical())
        for at, took in enumerate((5000, 60, 70, 300, 80, 90)):
            self.merged(at * 10_000, took)
        self.assertEqual(self.typical(), 80)

    def test_what_another_machine_pushed_does_not_count(self):
        """The reflog has the time this machine fetched it"""
        self.merged(0, 60)
        self.merged(10_000, 9000, said="fetch -q origin: fast-forward")
        self.merged(20_000, 3, said="pull: fast-forward")
        self.assertEqual(self.typical(), 60)

    def test_what_plyline_wait_did_not_merge_or_did_not_check_does_not_count(self):
        self.merged(0, 60)
        self.merged(10_000, 1, check="none")
        self.merged(20_000, 2, subject="Bring in the rest")
        self.merged(30_000, -50)
        self.assertEqual(self.typical(), 60)

    def test_a_repo_without_a_remote_has_the_times_at_the_branch_itself(self):
        git(self.main, "branch", "-f", BASE, TRACKING)
        self.merged(0, 45, said="push", ref=f"refs/heads/{BASE}")
        self.merged(10_000, 900)
        self.assertEqual(self.typical("."), 45)

    def test_it_reads_again_only_once_the_base_moved(self):
        self.merged(0, 60)
        reader = BackgroundGit(self.main)
        checks, asked = Checks(reader), []
        run = reader.run
        reader.run = lambda *args, **options: (asked.append(args), run(*args, **options))[1]
        for sha in ("one", "one", "two", "two", "two"):
            self.assertEqual(checks.typical(BASE, sha), 60)
        self.assertEqual(len(asked), 2)

    def test_a_base_without_a_history_here_has_none(self):
        git(self.main, "update-ref", "-d", TRACKING)
        self.assertIsNone(self.typical())
        self.assertIsNone(self.typical("https://git.example.invalid/shop"))

    def test_a_real_wait_leaves_what_the_next_check_is_measured_by(self):
        """From two merges to the note of a third task that is being checked"""
        for name in ("one", "two"):
            self.assertExit(self.plyline(self.start(f"feat/{name}", {f"{name}.txt": "1\n"}), "wait"), 0)
        self.start("feat/three", {"three.txt": "1\n"})
        loaded = settings.load(Git(self.main))
        feed = Feed(BackgroundGit(self.main, loaded.remote), loaded)
        self.assertIsInstance(Checks(feed.git).typical(BASE, "any"), (int, float))
        lock = git(self.main, "commit-tree", "4b825dc642cb6eb9a060e54bf8d69288fbee4904", "-m", "lock: feat/three ab")
        git(self.main, "push", "-q", "origin", f"{lock}:refs/plyline/lock/{BASE}")
        feed.read_remote()
        feed.read_local()
        self.assertIsNone(feed.look.local_trouble)
        [row] = feed.look.board.tasks
        self.assertRegex(row.note, r"^checking for \d+s of ~\d+[sm]$")
        self.assertIsNotNone(row.typical)


if __name__ == "__main__":
    unittest.main()
