"""plyline dashboard with its extra installed. Apart from tests/, which runs without the extra, as most users do"""
import io
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
from support import BASE, INSTALLED, SRC, PlylineTest  # noqa: E402

if not INSTALLED:
    sys.path.insert(0, str(SRC))

from plyline import cli  # noqa: E402
from plyline.dashboard.screen import Dashboard  # noqa: E402
from textual.widgets import Header  # noqa: E402


class ScreenTest(unittest.IsolatedAsyncioTestCase):
    async def test_the_title_names_the_integration_branches_and_the_repo(self):
        app = Dashboard(["plyline/beta", "next"], "shop")
        async with app.run_test():
            title = str(app.query_one(Header).format_title())
        self.assertIn("plyline/beta, next", title)
        self.assertIn("shop", title)

    async def test_q_closes_it(self):
        app = Dashboard(["plyline/beta"], "shop")
        async with app.run_test() as pilot:
            self.assertTrue(app.is_running)
            await pilot.press("q")
            await pilot.pause()
            self.assertFalse(app.is_running)
        self.assertEqual(app.return_code, 0)


class Terminal(io.TextIOWrapper):
    def isatty(self):
        return True


class CommandTest(PlylineTest):
    def opened(self, cwd, *args):
        """Runs plyline dashboard as at a terminal, which no test has on Windows, and returns the app it opened"""
        apps = []
        before = os.getcwd()
        os.chdir(cwd)
        self.addCleanup(os.chdir, before)
        with mock.patch.object(sys, "stdout", Terminal(io.BytesIO(), encoding="utf-8")), \
                mock.patch.object(Dashboard, "run", lambda app: apps.append(app)):
            self.assertEqual(cli.main(["dashboard", *args]), 0)
        app, = apps
        return app

    def test_it_opens_on_the_repos_integration_branch_from_any_worktree(self):
        for cwd in (self.main, self.start("feat/a")):
            app = self.opened(cwd)
            self.assertEqual((app.title, app.sub_title), (BASE, "main"))

    def test_base_can_be_repeated_to_name_the_integration_branches(self):
        app = self.opened(self.main, "--base", "one", "--base", "two", "--into", "main")
        self.assertEqual(app.title, "one, two")

    def test_without_a_terminal_it_says_so_and_ends_with_8(self):
        result = self.plyline(self.main, "dashboard")
        self.assertExit(result, 8, "plyline dashboard needs a terminal")
        self.assertNotIn("Traceback", result.out)


if __name__ == "__main__":
    unittest.main()
