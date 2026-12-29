"""plyline dashboard without its extra, and that no other command loads any of it. What the dashboard shows is tested
in tests_dashboard/, which needs the extra"""
import os
import unittest

from support import BASE, PlylineTest, plyline_command


class WithoutTheExtraTest(PlylineTest):
    def setUp(self):
        super().setUp()
        self.missing = self.textual_that("raise ModuleNotFoundError(\"No module named 'textual'\", name='textual')\n")

    def textual_that(self, source):
        """An environment where importing textual runs this source, whether or not the machine has the real one"""
        folder = self.tmp / "stand-in"
        folder.mkdir(exist_ok=True)
        (folder / "textual.py").write_text(source)
        inherited = plyline_command()[1].get("PYTHONPATH")
        return {"PYTHONPATH": os.pathsep.join([str(folder), *([inherited] if inherited else [])])}

    def test_dashboard_says_how_to_install_it_and_ends_with_8(self):
        result = self.plyline(self.main, "dashboard", env=self.missing)
        self.assertExit(result, 8, 'uv tool install "plyline[dashboard]"')
        self.assertIn('pipx install --force "plyline[dashboard]"', result.out)
        self.assertNotIn("Traceback", result.out)

    def test_another_missing_module_is_not_taken_for_a_missing_extra(self):
        broken = self.textual_that("raise ModuleNotFoundError(\"No module named 'rich'\", name='rich')\n")
        result = self.plyline(self.main, "dashboard", env=broken)
        self.assertIn("No module named 'rich'", result.out)
        self.assertNotIn("plyline[dashboard]", result.out)

    def imported(self, cwd, *args):
        """The dashboard's modules a command imports, from the list Python itself prints of every import"""
        result = self.plyline(cwd, *args, env={**self.missing, "PYTHONPROFILEIMPORTTIME": "1"})
        names = {line.rpartition("|")[2].strip() for line in result.out.splitlines() if line.startswith("import time:")}
        self.assertIn("plyline.cli", names, result)
        return {name for name in names if name.startswith(("plyline.dashboard", "textual"))}

    def test_no_other_command_imports_the_dashboard_or_textual(self):
        self.assertIn("plyline.dashboard", self.imported(self.main, "dashboard"))
        worktree = self.start("feat/a", {"a.txt": "a\n"})
        dropped = self.start("feat/b")
        for cwd, *args in ((self.main, "--version"), (self.main, "rules"), (self.main, "init", "--base", BASE),
                           (self.main, "start", "feat/c", "Task c", "scope"), (worktree, "status", "working"),
                           (self.main, "list"), (self.main, "approve", "feat/a"), (worktree, "hook"),
                           (worktree, "wait"), (dropped, "drop"), (self.main, "deliver", "--into", "main")):
            with self.subTest(command=args[0]):
                self.assertEqual(self.imported(cwd, *args), set())

    def test_list_tells_why_a_wait_failed_without_the_dashboard(self):
        worktree = self.start("broken", {"FAIL": "x"})
        self.assertExit(self.plyline(worktree, "wait"), 2)
        self.assertEqual(self.imported(self.main, "list"), set())
        self.assertExit(self.plyline(self.main, "list", env=self.missing), 0, "last wait failed")


if __name__ == "__main__":
    unittest.main()
