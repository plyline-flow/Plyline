"""A wait that ends with 2 or 5 names what merged since the task last had the integration branch"""
import os
import unittest

from support import BASE, CORE, PlylineTest, git, identify, write

RENAME = {"lib.py": "def g(): return 1\n", "feature_core.py": CORE.replace("lib.f()", "lib.g()")}
CALLS_F = {"feature_d.py": "import lib\ndef main():\n    assert lib.f() == 1\n"}
SINCE = f"erged into {BASE} since your branch last had it"
FAILS = {"FAIL": "1\n"}


def feature(name):
    return {f"feature_{name}.py": "def main(): pass\n"}


class NewerTest(PlylineTest):
    def merged(self, branch, files, title):
        self.assertExit(self.plyline(self.start(branch, files, title=title), "wait"), 0)

    def pull(self, worktree):
        git(worktree, "merge", "-q", "--no-edit", BASE) if self.SELF else \
            git(worktree, "pull", "-q", "--no-rebase", "--no-edit", "origin", BASE)

    def test_a_conflict_names_its_files_and_only_the_merges_that_touch_them(self):
        a = self.start("a", RENAME)
        self.merged("tune", {"lib.py": "def f(): return 1  # tuned\n"}, "Tune f")
        self.merged("clean", {"feature_core.py": "# start\n" + CORE}, "Comment core")
        self.merged("other", feature("other"), "Add other")
        result = self.plyline(a, "wait")
        self.assertExit(result, 5, f"Files that conflict:\n  lib.py\nM{SINCE}, with files that conflict:\n")
        self.assertRegex(result.out, r"\n  [0-9a-f]{7} Tune f \(tune\): lib\.py\n")
        self.assertNotIn("Comment core", result.out)
        self.assertNotIn("Add other", result.out)

    def test_a_failed_check_names_a_merge_that_shares_no_file_with_the_task(self):
        d = self.start("d", CALLS_F)
        self.merged("a", RENAME, "Rename f to g")
        result = self.plyline(d, "wait")
        self.assertExit(result, 2, f"\nM{SINCE}:\n")
        self.assertRegex(result.out, r"\n  [0-9a-f]{7} Rename f to g \(a\)\n")

    def test_a_failed_check_lists_merges_that_share_files_first(self):
        task = self.start("task", {**FAILS, "notes.txt": "task\n", "feature_core.py": CORE + "# end\n"})
        self.merged("near", {"feature_core.py": "# start\n" + CORE}, "Near one")
        self.merged("far", feature("far"), "Far one")
        result = self.plyline(task, "wait")
        self.assertExit(result, 2, f"M{SINCE}, with files your task changes too:")
        near, far = result.out.index("Near one (near): feature_core.py\n"), result.out.index("Far one (far)\n")
        self.assertLess(near, result.out.index(f"Also m{SINCE}:"))
        self.assertLess(near, far)

    def test_merges_the_task_already_took_in_are_left_out(self):
        task = self.start("task", FAILS)
        self.merged("old", feature("old"), "Old one")
        self.pull(task)
        self.push(task)
        result = self.plyline(task, "wait")
        self.assertExit(result, 2, f"Your branch already has everything in {BASE}, so no newer task caused this.")
        self.assertNotIn("Old one", result.out)
        self.merged("new", feature("new"), "New one")
        result = self.plyline(task, "wait")
        self.assertExit(result, 2, "New one (new)")
        self.assertNotIn("Old one", result.out)

    def test_a_long_list_is_cut_and_a_commit_without_wait_is_marked(self):
        task = self.start("task", FAILS)
        probe = self.tmp / "direct"
        git(self.store, "worktree", "add", "-q", "--detach", str(probe), BASE)
        identify(probe, "direct")
        for number in range(7):
            write(probe, {f"n{number}.txt": "x\n"}, f"direct {number}")
        git(self.store, "update-ref", f"refs/heads/{BASE}", git(probe, "rev-parse", "HEAD"))
        result = self.plyline(task, "wait")
        self.assertExit(result, 2, "[without plyline wait] direct 6\n")
        self.assertIn("direct 2\n  and 2 more\n", result.out)
        self.assertNotIn("direct 1\n", result.out)

    @unittest.skipIf(os.name == "nt", "the helpers here read and write in the console's encoding on Windows")
    def test_names_that_are_not_ascii_show_as_they_are_from_a_subfolder(self):
        a = self.start("a", {"文件/說明.txt": "甲\n"})
        self.merged("b", {"文件/說明.txt": "乙\n"}, "寫說明")
        result = self.plyline(a / "文件", "wait", env={"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
        self.assertExit(result, 5, "Files that conflict:\n  文件/說明.txt\n")
        self.assertIn("寫說明 (b): 文件/說明.txt\n", result.out)


    @unittest.skipUnless(os.name == "posix", "needs a file name that isn't UTF-8")
    def test_a_name_it_cannot_read_leaves_the_exit_code_alone(self):
        task = self.start("task", FAILS)
        other = self.start("other")
        try:
            with open(os.path.join(os.fsencode(other), b"caf\xe9.txt"), "w") as file:
                file.write("x\n")
        except OSError:
            self.skipTest("this file system takes only UTF-8 names")
        write(other, {}, "add it")
        self.push(other)
        env = {"PYTHONUTF8": "1"}
        self.assertExit(self.plyline(other, "wait", env=env), 0)
        result = self.plyline(task, "wait", env=env)
        self.assertExit(result, 2, "FAIL is there")
        self.assertNotIn(SINCE, result.out)


class NewerWithoutRemoteTest(NewerTest):
    SELF = True
