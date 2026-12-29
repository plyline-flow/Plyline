"""plyline dashboard with its extra installed. Apart from tests/, which runs without the extra, as most users do"""
import io
import os
import shutil
import sys
import unittest
from unittest import mock

from scene import StillFeed, Watch, look, screen_lines
from support import BASE, PlylineTest

from plyline import cli
from plyline.dashboard.feed import Look
from plyline.dashboard.screen import Dashboard


class ScreenTest(unittest.IsolatedAsyncioTestCase):
    async def test_the_title_names_the_integration_branches_and_the_repo(self):
        feed = StillFeed(Look(target="main"))
        feed.bases = ("plyline/beta", "next")
        app = Dashboard(feed, "shop")
        async with app.run_test() as pilot:
            await pilot.pause()
            title = screen_lines(app)[0]
        self.assertIn("plyline/beta, next -> main", title)
        self.assertIn("shop", title)

    async def test_q_closes_it(self):
        app = Watch(look()).app
        async with app.run_test() as pilot:
            self.assertTrue(app.is_running)
            await pilot.press("q")
            await pilot.pause()
            self.assertFalse(app.is_running)
        self.assertEqual(app.return_code, 0)

    async def test_the_target_stays_in_the_title_however_long_the_names_are(self):
        feed = StillFeed(Look(target="main"))
        feed.bases = ("a-very-long-name/of-an-integration-branch-that-goes-on", "another-long-name/of-a-branch")
        for bases in (feed.bases, feed.bases[:1]):
            feed.bases = bases
            app = Dashboard(feed, "shop")
            async with app.run_test(size=(60, 20)) as pilot:
                await pilot.pause()
                self.assertIn(" -> main", screen_lines(app)[0])


class Terminal(io.TextIOWrapper):
    def isatty(self):
        return True


class CommandTest(PlylineTest):
    def opened(self, cwd, *args, without=None, code=0):
        """Runs plyline dashboard as at a terminal, which no test has on Windows, and returns the app it opened"""
        apps = []
        before = os.getcwd()
        os.chdir(cwd)
        self.addCleanup(os.chdir, before)
        streams = {name: Terminal(io.BytesIO(), encoding="utf-8") for name in ("stdin", "stdout", "stderr")}
        if without:
            streams[without] = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        with mock.patch.multiple(sys, **streams), mock.patch.object(Dashboard, "run", lambda app: apps.append(app)):
            self.assertEqual(cli.main(["dashboard", *args]), code)
        os.chdir(before)
        if code:
            self.assertEqual(apps, [])
            errors = streams["stderr"]
            errors.flush()
            return errors.buffer.getvalue().decode()
        app, = apps
        return app

    def test_it_opens_on_the_repos_integration_branch_from_any_worktree(self):
        for cwd in (self.main, self.start("feat/a")):
            app = self.opened(cwd)
            self.assertEqual((app.setting.bases, app.setting.repo), ((BASE,), "main"))

    def test_base_can_be_repeated_to_name_the_integration_branches(self):
        app = self.opened(self.main, "--base", "one", "--base", "two", "--into", "main")
        self.assertEqual((app.setting.bases, app.feed.look.target), (("one", "two"), "main"))

    def test_without_a_terminal_it_says_so_and_ends_with_8(self):
        result = self.plyline(self.main, "dashboard")
        self.assertExit(result, 8, "plyline dashboard needs a terminal")
        self.assertNotIn("Traceback", result.out)

    def test_each_of_the_three_streams_has_to_be_a_terminal(self):
        for name in ("stdin", "stdout", "stderr"):
            self.assertIn(f"{name} isn't one", self.opened(self.main, without=name, code=8))

    def test_it_reads_on_after_the_worktree_it_was_opened_in_is_gone(self):
        worktree = self.start("feat/a", {"a.txt": "a\n"})
        app = self.opened(worktree)
        shutil.rmtree(worktree)
        app.feed.git._closed = False  # the command ended here, as its app never ran
        app.feed.read_remote()
        app.feed.read_local()
        self.assertEqual((app.feed.look.trouble, app.feed.look.local_trouble), (None, None))
        self.assertEqual([row.branch for row in app.feed.look.board.tasks], ["feat/a"])


if __name__ == "__main__":
    unittest.main()
