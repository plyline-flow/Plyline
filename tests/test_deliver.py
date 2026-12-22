"""deliver: what the integration branch brings, for the person who sends it on to the target branch"""
import os
import re
import tempfile
from pathlib import Path

from support import BASE, CHECK, CHECK_COMMAND, EMPTY_TREE, PYTHON, TESTS, PlylineTest, git, write

WORKFLOW = {".github/workflows/ci.yml": "on: push\n"}
DROP_THREE = TESTS.replace("    def test_three(self):\n        self.assertEqual(1, 1)\n\n", "")
# A test loses an assertion and stays, which needs a reason but no approval
TWO_ASSERTIONS = TESTS.replace("    def test_two(self):\n", "    def test_two(self):\n        self.assertIn('a', 'abc')\n")
FULL_LIST = "All of it, in merge order:\n"


def full_list(out):
    """The entries in merge order, without the tasks to read first, which name some of the same titles above them"""
    return out.partition(FULL_LIST)[2] or out


class DeliverTest(PlylineTest):
    def merge(self, branch, files, title=None, reason=None):
        worktree = self.start(branch, files, title=title)
        if reason:
            stopped = self.plyline(worktree, "wait")
            self.assertExit(stopped, 11)
            digest = re.search(r'--risk "([0-9a-f]{8}) <reason>"', stopped.out)[1]
            self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest} {reason}"), 0)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        return worktree

    def outside(self, files, message, merge=False):
        """A commit that reaches beta without plyline wait, as a direct push does; with merge, a merge made by hand"""
        tree = Path(tempfile.mkdtemp(prefix="outside-", dir=self.tmp))
        if self.SELF:
            git(self.main, "worktree", "add", "-q", str(tree), BASE)
        else:
            git(self.tmp, "clone", "-q", "-b", BASE, str(self.remote), str(tree))
        git(tree, "config", "user.name", "someone")
        git(tree, "config", "user.email", "someone@example.invalid")
        if merge:
            git(tree, "checkout", "-q", "-b", "by-hand")
            write(tree, files, "work done by hand")
            git(tree, "checkout", "-q", "-")
            git(tree, "merge", "-q", "--no-ff", "-m", message, "by-hand")
        else:
            write(tree, files, message)
        if not self.SELF:
            git(tree, "push", "-q", "origin", f"HEAD:{BASE}")
        else:
            git(self.main, "worktree", "remove", str(tree))

    def test_lists_each_merge_in_order_with_its_reason_and_marks_what_came_in_around_plyline(self):
        self.merge("feat/search", {"feature_search.py": "def main(): pass\n"}, title="Redo search")
        self.merge("ci-job", WORKFLOW, title="Run the new job", reason="the job runs the search tests")
        self.outside({"feature_hotfix.py": "def main(): pass\n"}, "quick fix straight onto beta")
        result = self.plyline(self.main, "deliver")
        self.assertExit(result, 0)
        self.assertIn("2 tasks, 1 commit without plyline wait", result.out)
        self.assertIn(f"check set here: {CHECK_COMMAND}", result.out[:result.out.index(FULL_LIST)])
        out = full_list(result.out)
        self.assertLess(out.index("Redo search"), out.index("Run the new job"))
        self.assertLess(out.index("Run the new job"), out.index("quick fix straight onto beta"))
        self.assertIn("scope: scope of feat/search", out)
        ci = out[out.index("Run the new job"):out.index("quick fix")]
        self.assertIn("[risk]", ci)
        self.assertIn("Risk: the job runs the search tests", ci)
        self.assertNotRegex(ci, r"Risk: [0-9a-f]{8} ")
        self.assertIn(".github/workflows/ci.yml", ci)
        self.assertNotIn("check: ", ci)
        self.assertNotIn("[risk]", out[out.index("Redo search"):out.index("Run the new job")])
        self.assertIn("[without plyline wait]", next(l for l in out.splitlines() if "quick fix" in l))

    def test_a_merge_subject_alone_doesnt_count_as_plyline_wait(self):
        self.outside({"feature_pushed.py": "def main(): pass\n"},
                     f"Merge pushed into {BASE}\n\nPushed straight\n\ncheck: {CHECK_COMMAND}")
        self.outside({"feature_hand.py": "def main(): pass\n"}, f"Merge by-hand into {BASE}\n\nMerged by hand", merge=True)
        result = self.plyline(self.main, "deliver")
        self.assertExit(result, 0, "0 tasks, 2 commits without plyline wait")
        lines = full_list(result.out).splitlines()
        self.assertIn("[without plyline wait]", next(l for l in lines if "Merge pushed into" in l))
        self.assertIn("[without plyline wait]", next(l for l in lines if "Merge by-hand into" in l))

    def test_a_merge_checked_with_other_checks_than_the_readers_is_marked(self):
        self.merge("first", {"feature_first.py": "def main(): pass\n"}, title="First task")
        other = f'"{PYTHON}" -c pass'
        git(self.main, "config", "plyline.check", other)
        self.merge("second", {"feature_second.py": "def main(): pass\n"}, title="Second task")
        git(self.main, "config", "plyline.check", CHECK_COMMAND)
        out = full_list(self.plyline(self.main, "deliver").out)
        first, second = out[out.index("First task"):out.index("Second task")], out[out.index("Second task"):]
        self.assertNotIn("[checks differ]", first)
        self.assertNotIn("check: ", first)
        self.assertIn("[checks differ]", second.splitlines()[0])
        self.assertIn(f"check: {other}", second)
        git(self.main, "config", "--unset-all", "plyline.check")
        out = self.plyline(self.main, "deliver").out
        self.assertIn("no plyline.check set here", out[:out.index("First task")])
        self.assertNotIn("[checks differ]", out)
        self.assertIn(f"check: {CHECK_COMMAND}", out[out.index("First task"):out.index("Second task")])
        self.assertIn(f"check: {other}", out[out.index("Second task"):])

    def test_a_merge_that_ran_no_check_is_marked_and_counted(self):
        self.merge("checked", {"feature_checked.py": "def main(): pass\n"}, title="Checked task")
        git(self.main, "config", "--replace-all", "plyline.check", "none")
        self.merge("unchecked", {"feature_unchecked.py": "def main(): pass\n"}, title="Unchecked task")
        git(self.main, "config", "--replace-all", "plyline.check", CHECK_COMMAND)
        result = self.plyline(self.main, "deliver")
        self.assertExit(result, 0, "2 tasks, 1 without checks")
        out = full_list(result.out)
        checked, unchecked = out[out.index("Checked task"):out.index("Unchecked task")], out[out.index("Unchecked task"):]
        self.assertNotIn("[no check]", checked)
        line = unchecked.splitlines()[0]
        self.assertIn("[no check]", line)
        self.assertNotIn("[checks differ]", line)
        self.assertNotIn("[without plyline wait]", line)
        self.assertNotIn("check: none", unchecked)

    def test_a_self_approved_merge_is_marked_and_counted_and_shows_its_reason_and_the_lost_test(self):
        self.merge("kept", {"feature_kept.py": "def main(): pass\n"}, title="Kept task")
        git(self.main, "config", "plyline.selfApprove", "true")
        self.merge("lost", {"test_lib.py": DROP_THREE}, title="Drop a duplicate test", reason="test_two covers it")
        result = self.plyline(self.main, "deliver")
        self.assertExit(result, 0, "2 tasks, 1 self-approved")
        out = full_list(result.out)
        kept, lost = out[out.index("Kept task"):out.index("Drop a duplicate test")], out[out.index("Drop a duplicate test"):]
        self.assertNotIn("[self-approved]", kept)
        self.assertIn("[self-approved]", lost.splitlines()[0])
        self.assertIn("Risk: test_two covers it", lost)
        self.assertIn("tests removed: test_three", lost)

    def test_a_reader_with_check_none_is_told_merges_here_run_no_check(self):
        git(self.main, "config", "--replace-all", "plyline.check", "none")
        self.merge("unchecked", {"feature_unchecked.py": "def main(): pass\n"}, title="Unchecked task")
        out = self.plyline(self.main, "deliver").out
        self.assertIn("plyline.check is none here", out[:out.index("Unchecked task")])
        self.assertNotIn("check set here: none", out)

    def test_until_ends_the_list_at_a_commit_on_the_first_parent_line(self):
        for name in ("first", "second", "third"):
            self.merge(name, {f"feature_{name}.py": "def main(): pass\n"}, title=f"{name.title()} task")
            if name == "second":
                until = git(self.store, "rev-parse", BASE)
        result = self.plyline(self.main, "deliver", "--until", until)
        self.assertExit(result, 0, "2 tasks")
        self.assertIn(f"{BASE} {until[:7]} ", result.out.splitlines()[0])
        self.assertIn("Second task", result.out)
        self.assertNotIn("Third task", result.out)
        inside = git(self.store, "rev-parse", f"{until}^2")
        self.assertExit(self.plyline(self.main, "deliver", "--until", inside), 8, "first-parent line")

    def test_since_limits_the_list(self):
        self.merge("first", {"feature_first.py": "def main(): pass\n"}, title="First task")
        since = git(self.store, "rev-parse", BASE)
        self.merge("second", {"feature_second.py": "def main(): pass\n"}, title="Second task")
        out = self.plyline(self.main, "deliver", "--since", since).out
        self.assertIn("Second task", out)
        self.assertNotIn("First task", out)

    def reading_first(self, *args):
        """The headings and lines above the full list, each task as its title and marks"""
        result = self.plyline(self.main, "deliver", *args)
        self.assertExit(result, 0, "Read first:")
        section = result.out[result.out.index("Read first:"):result.out.index(FULL_LIST)]
        return [re.sub(r"^  [0-9a-f]{7} ", "", line) for line in section.splitlines()]

    def approved_merge(self, branch, files, title):
        worktree = self.start(branch, files, title=title)
        stopped = self.plyline(worktree, "wait")
        self.assertExit(stopped, 11)
        digest = re.search(r'--risk "([0-9a-f]{8}) <reason>"', stopped.out)[1]
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest} no longer needed"), 0)
        digest = re.search(rf"plyline approve {branch} --digest ([0-9a-f]{{8}})", stopped.out)[1]
        self.assertExit(self.plyline(worktree, "approve", branch, "--digest", digest), 0)
        self.assertExit(self.plyline(worktree, "wait"), 0)

    def test_the_tasks_no_check_or_reviewer_vouches_for_come_first_then_the_other_risky_ones(self):
        self.merge("ci-job", WORKFLOW, title="Run the new job", reason="runs the search tests")
        self.merge("plain", {"feature_plain.py": "def main(): pass\n"}, title="Plain task")
        self.approved_merge("lost", {"test_lib.py": DROP_THREE}, "Drop a duplicate test")
        git(self.main, "config", "--replace-all", "plyline.check", "none")
        self.merge("unchecked", {".github/workflows/ci.yml": "on: pull_request\n"}, title="Unchecked task",
                   reason="only pull requests need it")
        git(self.main, "config", "--replace-all", "plyline.check", f'"{PYTHON}" -c pass')
        self.merge("other", {"feature_other.py": "def main(): pass\n"}, title="Other checks")
        git(self.main, "config", "--replace-all", "plyline.check", CHECK_COMMAND)
        git(self.main, "config", "plyline.selfApprove", "true")
        self.merge("skipped", {"web/sum.test.js": 'it("adds", () => {\n  expect(1).toBe(1)\n})\n'},
                   title="Drop a web test", reason="adds covers it")
        self.outside({"feature_hotfix.py": "def main(): pass\n"}, "quick fix straight onto beta")
        self.merge("check", {"check.py": CHECK + "# tweak\n"}, title="Tweak the check", reason="a comment")
        self.assertEqual(self.reading_first(), [
            "Read first:",
            "Drop a duplicate test  [approved]  [tests]",
            "Unchecked task  [no check]  [risk]",
            "Other checks  [checks differ]",
            "Drop a web test  [self-approved]  [tests]",
            "quick fix straight onto beta  [without plyline wait]",
            "Then:",
            "Run the new job  [risk]",
            "Tweak the check  [risk]"])
        out = full_list(self.plyline(self.main, "deliver").out)
        titles = ["Run the new job", "Plain task", "Drop a duplicate test", "Unchecked task", "Other checks",
                  "Drop a web test", "quick fix straight onto beta", "Tweak the check"]
        self.assertEqual(sorted(titles, key=out.index), titles)
        self.assertIn("(lost)  [approved]  [tests]", out)

    def test_a_list_with_only_risky_paths_and_changed_tests_has_one_group_to_read_first(self):
        self.merge("ci-job", WORKFLOW, title="Run the new job", reason="runs the search tests")
        self.assertEqual(self.reading_first(), ["Read first:", "Run the new job  [risk]"])

    def test_nothing_is_listed_to_read_first_when_no_task_is_marked(self):
        self.merge("plain", {"feature_plain.py": "def main(): pass\n"}, title="Plain task")
        result = self.plyline(self.main, "deliver")
        self.assertExit(result, 0, "Plain task")
        self.assertNotIn("Read first:", result.out)
        self.assertNotIn(FULL_LIST, result.out)
        self.assertEqual(result.out.count("Plain task"), 1)

    def test_risk_marks_risky_paths_and_tests_marks_tests_that_lose_something(self):
        self.merge("grow", {"test_lib.py": TWO_ASSERTIONS, "tests/conftest.py": "import os\nLIMIT = 5\n"},
                   title="Add an assertion", reason="shared limit")
        self.merge("weaken", {"test_lib.py": TESTS}, title="Drop an assertion", reason="test_one covers it")
        self.merge("shared", {"tests/conftest.py": "import os\n"}, title="Drop the limit", reason="nothing reads it")
        self.approved_merge("skip", {"test_lib.py": TESTS.replace(
            "    def test_two", "    @unittest.skip('slow')\n    def test_two")}, "Skip a test")
        self.approved_merge("hollow", {"test_new.py": "def test_new():\n    pass\n"}, "Add a hollow test")
        self.assertEqual(self.reading_first(), [
            "Read first:",
            "Skip a test  [approved]  [tests]",
            "Add a hollow test  [approved]  [tests]",
            "Then:",
            "Add an assertion  [risk]",
            "Drop an assertion  [tests]",
            "Drop the limit  [risk]  [tests]"])

    def test_a_renamed_test_in_a_risky_file_gets_both_marks_with_its_old_name_listed(self):
        git(self.main, "config", "plyline.riskPath", "test_lib.py")
        self.merge("rename", {"test_lib.py": TESTS.replace("test_two", "test_second")}, title="Rename a test",
                   reason="a clearer name")
        self.assertEqual(self.reading_first(), ["Read first:", "Rename a test  [risk]  [tests]"])
        self.assertIn("test_lib.py (tests removed: test_two)", self.plyline(self.main, "deliver").out)

    def sizes(self, *args):
        """The size of the whole list, and of each entry in it"""
        result = self.plyline(self.main, "deliver", *args)
        self.assertExit(result, 0)
        lines = result.out.splitlines()
        return lines[1], [line.strip() for line in lines[2:] if re.search(r"files? changed, ", line)]

    def test_the_list_and_each_entry_show_how_much_they_change(self):
        self.merge("add", {"notes.txt": "a\nb\nc\n"}, title="Add notes")
        first = git(self.store, "rev-parse", BASE)
        self.merge("edit", {"notes.txt": "a\n", "logo.png": "\0\n"}, title="Trim notes")
        second = git(self.store, "rev-parse", BASE)
        self.outside({"notes.txt": "a\nz\n", "more.txt": "m\n"}, "quick fix")
        added, edited, fixed = ("1 file changed, +3 -0", "2 files changed, +0 -2", "2 files changed, +2 -0")
        self.assertEqual(self.sizes(), ("3 files changed, +3 -0", [added, edited, fixed]))
        self.assertEqual(self.sizes("--since", first), ("3 files changed, +2 -2", [edited, fixed]))
        self.assertEqual(self.sizes("--until", second), ("2 files changed, +1 -0", [added, edited]))
        self.assertEqual(self.sizes("--since", first, "--until", second), (edited, [edited]))

    def test_the_size_leaves_out_what_the_base_never_had(self):
        self.merge("add", {"notes.txt": "a\n"}, title="Add notes")
        git(self.main, "checkout", "-q", "main")
        since = write(self.main, {"only_main.txt": "x\ny\n"}, "work on main alone")
        self.assertEqual(self.sizes("--since", since)[0], "1 file changed, +1 -0")

    def test_says_when_there_is_nothing_to_deliver(self):
        self.assertExit(self.plyline(self.main, "deliver"), 0, "nothing to deliver")

    def test_into_names_the_target_branch_and_an_unknown_one_is_explained(self):
        self.merge("only", {"feature_only.py": "def main(): pass\n"}, title="Only task")
        self.assertExit(self.plyline(self.main, "deliver", "--into", "main"), 0, "Only task")
        self.assertExit(self.plyline(self.main, "deliver", "--into", "nope"), 8, "nope")

    def test_a_target_that_shares_no_history_with_the_base_is_explained(self):
        unrelated = git(self.main, "commit-tree", EMPTY_TREE, "-m", "a history of its own")
        if self.SELF:
            git(self.main, "branch", "elsewhere", unrelated)
        else:
            git(self.main, "push", "-q", "origin", f"{unrelated}:refs/heads/elsewhere")
        result = self.plyline(self.main, "deliver", "--into", "elsewhere")
        self.assertExit(result, 8, "share no history")
        self.assertIn("--since <commit>", result.out)


if hasattr(os, "openpty"):
    class ApprovedDeliverTest(PlylineTest):
        """Lost tests a person approved show with the approval; Windows has no pseudo terminal to approve from"""

        def test_an_approved_lost_test_shows_the_approval_and_the_test(self):
            worktree = self.start("lost", {"test_lib.py": DROP_THREE}, title="Drop a duplicate test")
            stopped = self.plyline(worktree, "wait")
            digest = re.search(r'--risk "([0-9a-f]{8}) <reason>"', stopped.out)[1]
            self.plyline(worktree, "status", "--risk", f"{digest} test_three repeated test_two")
            self.assertExit(self.plyline(worktree, "wait"), 10)
            self.approve(self.main, "lost")
            self.assertExit(self.plyline(worktree, "wait"), 0)
            out = self.plyline(self.main, "deliver").out
            self.assertIn("Risk: test_three repeated test_two", out)
            self.assertRegex(out, r"approved: [0-9a-f]{8} \(1 test lost\) by \S+")
            self.assertIn("tests removed: test_three", out)


class DeliverInOneRepoTest(DeliverTest):
    SELF = True
