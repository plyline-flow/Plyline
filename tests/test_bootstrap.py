"""A repo's first steps with plyline: an integration branch that isn't there yet, a check command no task brought
yet, and the AGENTS.md section that has to reach the integration branch through a task"""
import shutil
import tempfile
from pathlib import Path

from support import BASE, PlylineTest, _remove_read_only, git, identify, write

START = "<!-- plyline:start -->"
CREATE_HINT = "doesn't exist on"
NOT_FOUND = "was not found on the merge result"
NOTHING_MERGED = "Nothing has merged into"


class InitBaseTest(PlylineTest):
    def test_an_existing_base_gets_no_warning(self):
        result = self.plyline(self.main, "init", "--check", "true")
        self.assertExit(result, 0)
        self.assertNotIn(CREATE_HINT, result.out)
        self.assertNotIn("can't check", result.out)

    def test_a_missing_base_on_a_remote_warns_with_the_push_that_creates_it_and_keeps_the_settings(self):
        result = self.plyline(self.main, "init", "--base", "dev")
        self.assertExit(result, 0, "dev doesn't exist on origin")
        self.assertIn("git push origin main:dev", result.out)
        self.assertEqual(git(self.main, "config", "plyline.base"), "dev")
        git(self.main, "push", "-q", "origin", "main:dev")
        self.assertExit(self.plyline(self.main, "start", "task", "Title", "Scope"), 0, "Started task from dev")

    def test_a_missing_base_in_the_repo_itself_warns_with_the_branch_that_creates_it(self):
        repo = Path(tempfile.mkdtemp(prefix="plyline-bootstrap-"))
        self.addCleanup(shutil.rmtree, repo, onerror=_remove_read_only)
        git(repo, "init", "-q", "-b", "main")
        identify(repo)
        write(repo, {"README.md": "hello\n"}, "first commit")
        result = self.plyline(repo, "init", "--remote", ".", "--base", "dev", "--check", "true")
        self.assertExit(result, 0, "dev doesn't exist on .")
        self.assertIn("git branch dev", result.out)
        self.assertEqual(git(repo, "config", "plyline.base"), "dev")

    def test_an_unreachable_remote_says_the_base_could_not_be_checked_and_not_that_it_is_missing(self):
        git(self.main, "remote", "set-url", "origin", str(self.tmp / "nowhere.git"))
        result = self.plyline(self.main, "init", "--check", "true")
        self.assertExit(result, 0, f"can't check whether {BASE} exists on origin")
        self.assertNotIn(CREATE_HINT, result.out)
        self.assertEqual(git(self.main, "config", "plyline.check"), "true")


class FirstCheckTest(PlylineTest):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="plyline-first-check-"))
        self.addCleanup(shutil.rmtree, self.repo, onerror=_remove_read_only)
        git(self.repo, "init", "-q")

    def test_the_first_check_says_to_land_what_it_needs_first_in_a_task_of_its_own(self):
        result = self.plyline(self.repo, "init", "--check", "make check")
        self.assertExit(result, 0, "in a task of its own")
        again = self.plyline(self.repo, "init", "--check", "make test")
        self.assertExit(again, 0)
        self.assertNotIn("in a task of its own", again.out)


class WaitBootstrapTest(PlylineTest):
    def test_a_check_command_that_is_not_found_says_so_and_ends_with_2(self):
        git(self.main, "config", "plyline.check", "plyline-no-such-check-command")
        worktree = self.start("feat/b", {"feature_b.py": "def main(): pass\n"})
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 2, NOT_FOUND)
        self.assertIn("that task has to merge first", result.out)

    def test_a_failing_check_before_anything_merged_through_plyline_says_the_check_may_not_be_there_yet(self):
        worktree = self.start("broken", {"FAIL": "x"})
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 2, f"{NOTHING_MERGED} {BASE} through plyline wait yet")
        self.assertNotIn(NOT_FOUND, result.out)

    def test_a_failing_check_after_a_plyline_merge_gets_no_hint(self):
        self.assertExit(self.plyline(self.start("feat/b", {"feature_b.py": "def main(): pass\n"}), "wait"), 0)
        result = self.plyline(self.start("broken", {"FAIL": "x"}), "wait")
        self.assertExit(result, 2, "FAIL is there")
        self.assertNotIn(NOTHING_MERGED, result.out)
        self.assertNotIn(NOT_FOUND, result.out)


class StartSectionTest(PlylineTest):
    def test_start_copies_the_section_the_base_lacks_and_the_task_lands_it(self):
        self.assertExit(self.plyline(self.main, "init", "--rules"), 0, "AGENTS.md")
        result = self.plyline(self.main, "start", "rules", "Title", "Scope")
        self.assertExit(result, 0, "commit it with this task")
        worktree = Path(result.out.split("Worktree: ")[1].splitlines()[0])
        self.assertIn(START, (worktree / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertEqual(git(worktree, "status", "--porcelain"), "?? AGENTS.md")
        identify(worktree, "rules")
        write(worktree, {}, "Add the plyline section to AGENTS.md")
        self.push(worktree)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertIn(START, git(self.store, "show", f"{BASE}:AGENTS.md"))

        later = self.plyline(self.main, "start", "later", "Title", "Scope")
        self.assertExit(later, 0)
        self.assertNotIn("AGENTS.md", later.out)
        worktree = Path(later.out.split("Worktree: ")[1].splitlines()[0])
        self.assertEqual(git(worktree, "status", "--porcelain"), "")

    def test_start_leaves_the_worktree_alone_when_the_main_checkout_has_no_section(self):
        result = self.plyline(self.main, "start", "task", "Title", "Scope")
        self.assertExit(result, 0)
        self.assertNotIn("AGENTS.md", result.out)
        worktree = Path(result.out.split("Worktree: ")[1].splitlines()[0])
        self.assertFalse((worktree / "AGENTS.md").exists())
        self.assertEqual(git(worktree, "status", "--porcelain"), "")


class StartSectionInOneRepoTest(StartSectionTest):
    SELF = True
