"""Changes an agent could turn a task green with: they need a reason on record, or a person's approval"""
import os
import re
import sys
import time
import unittest

from support import BASE, JS_TESTS, PYTHON, SRC, TESTS, LockHolder, PlylineTest, git, write

FEATURE = {"feature_x.py": "def main(): pass\n"}
WORKFLOW = {".github/workflows/ci.yml": "on: push\n"}
DROP_THREE = TESTS.replace("    def test_three(self):\n        self.assertEqual(1, 1)\n\n", "")
DROP_TWO_AND_THREE = DROP_THREE.replace("    def test_two(self):\n        self.assertEqual(1, 1)\n\n", "")
# test_one and test_two come back at the end of the file under new names with new assertions, unlike the old lines
RENAME_ONE_AND_TWO = (TESTS.replace("    def test_one(self):\n        self.assertEqual(1, 1)\n\n"
                                    "    def test_two(self):\n        self.assertEqual(1, 1)\n\n", "")
                      + "    def test_reads_an_empty_name(self):\n        self.assertIn('b', 'abc')\n\n"
                      + "    def test_counts_each_letter(self):\n        self.assertNotIn('d', 'abc')\n\n")


def digest_in(result):
    return re.search(r'--risk "([0-9a-f]{8}) <reason>"', result.out)[1]


class Reasons:
    def give_reason(self, worktree):
        """What an agent does on 11: it writes why, with the digest wait printed"""
        stopped = self.plyline(worktree, "wait")
        self.assertExit(stopped, 11)
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest_in(stopped)} it no longer applies"), 0)


class RiskTest(Reasons, PlylineTest):
    def test_a_risky_path_needs_a_reason_with_its_digest_which_goes_into_the_merge(self):
        worktree = self.start("ci", {**FEATURE, **WORKFLOW})
        stopped = self.plyline(worktree, "wait")
        self.assertExit(stopped, 11, ".github/workflows/ci.yml")
        digest = digest_in(stopped)
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest} the job runs the new tests"), 0)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        message = git(self.store, "log", "-1", "--format=%B", BASE)
        self.assertIn(f"risk: {digest} the job runs the new tests", message)

    def test_a_reason_without_text_or_for_an_older_change_doesnt_count(self):
        worktree = self.start("ci", {**FEATURE, **WORKFLOW})
        digest = digest_in(self.plyline(worktree, "wait"))
        self.plyline(worktree, "status", "--risk", digest)
        self.assertExit(self.plyline(worktree, "wait"), 11)
        self.plyline(worktree, "status", "--risk", f"{digest} first version")
        write(worktree, {".github/workflows/ci.yml": "on: [push, pull_request]\n"}, "change the workflow again")
        self.push(worktree)
        again = self.plyline(worktree, "wait")
        self.assertExit(again, 11)
        self.assertNotEqual(digest_in(again), digest)

    def test_risky_paths_come_from_git_config_and_replace_the_defaults(self):
        git(self.main, "config", "--add", "plyline.riskPath", "migrations/")
        self.assertExit(self.plyline(self.start("db", {"migrations/001.sql": "create table t (id int);\n"}), "wait"),
                        11, "migrations/001.sql")
        self.assertExit(self.plyline(self.start("ci", WORKFLOW), "wait"), 0)

    def test_files_a_check_command_names_are_risky(self):
        git(self.main, "config", "--add", "plyline.check", f'"{PYTHON}" ./tools/gate.py --strict')
        write(self.main, {"tools/gate.py": "print('ok')\n"}, "add the gate script")
        if self.SELF:
            git(self.main, "branch", "-f", BASE, "HEAD")
        else:
            git(self.main, "push", "-q", "origin", f"HEAD:{BASE}")
        self.assertExit(self.plyline(self.start("loosen", {"tools/gate.py": "pass\n"}), "wait"), 11, "tools/gate.py")
        self.assertExit(self.plyline(self.start("check", {"check.py": "print('ok')\n"}), "wait"), 11, "check.py")

    def test_a_folder_a_check_command_names_is_not_risky(self):
        git(self.main, "config", "--add", "plyline.check", f'"{PYTHON}" check.py tools')
        write(self.main, {"tools/helper.py": "VALUE = 1\n"}, "add a folder the check names")
        if self.SELF:
            git(self.main, "branch", "-f", BASE, "HEAD")
        else:
            git(self.main, "push", "-q", "origin", f"HEAD:{BASE}")
        self.assertExit(self.plyline(self.start("helper", {"tools/helper.py": "VALUE = 2\n"}), "wait"), 0)

    def test_a_file_named_none_is_not_risky_when_check_is_none(self):
        git(self.main, "config", "--replace-all", "plyline.check", "none")
        write(self.main, {"none": "notes\n"}, "add a file named none")
        if self.SELF:
            git(self.main, "branch", "-f", BASE, "HEAD")
        else:
            git(self.main, "push", "-q", "origin", f"HEAD:{BASE}")
        self.assertExit(self.plyline(self.start("notes", {"none": "more notes\n"}), "wait"), 0)

    def test_a_test_file_losing_assertions_needs_a_reason(self):
        hollow = TESTS.replace("self.assertEqual(1, 1)", "pass", 1)
        worktree = self.start("hollow", {"test_lib.py": hollow})
        self.assertExit(self.plyline(worktree, "wait"), 11, "test lines removed")

    def test_checks_for_lost_tests_and_reasons_come_before_the_lock(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        with LockHolder(self.store):
            self.assertExit(self.plyline(worktree, "wait"), 11, "tests removed: test_three")
            self.give_reason(worktree)
            self.assertExit(self.plyline(worktree, "wait"), 10, "test_three")

    def test_wait_says_to_undo_a_change_the_task_doesnt_need_before_asking_for_a_reason_or_an_approval(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        self.assertExit(self.plyline(worktree, "wait"), 11, "If the task doesn't need these changes, undo them")
        self.give_reason(worktree)
        self.assertExit(self.plyline(worktree, "wait"), 10, "If the task doesn't need these changes, undo them")

    def test_a_lost_test_pushed_while_waiting_for_the_lock_is_caught_before_the_merge(self):
        worktree = self.start("sneaky", FEATURE)

        def push_later():
            time.sleep(2)
            write(worktree, {"test_lib.py": DROP_THREE}, "drop a test")
            self.push(worktree)

        with LockHolder(self.store, renew=False):
            results = self.concurrently({"wait": lambda: self.plyline(worktree, "wait"), "push": push_later})
        self.assertExit(results["wait"], 11, "tests removed: test_three")
        self.assertNotIn("feature_x.py", git(self.store, "ls-tree", "--name-only", BASE).split())

    def test_a_skip_marker_or_a_lost_js_test_needs_a_person(self):
        skipped = TESTS.replace("    def test_one", "    @unittest.skip('flaky')\n    def test_one")
        fewer = JS_TESTS.split("\n\n")[0] + "\n"
        for name, files, shown in (("skip", {"test_lib.py": skipped}, "@unittest.skip"),
                                   ("js", {"web/sum.test.js": fewer}, "subtracts")):
            worktree = self.start(name, files)
            self.give_reason(worktree)
            self.assertExit(self.plyline(worktree, "wait"), 10, shown)

    def test_approve_refuses_without_a_person_at_a_terminal(self):
        self.start("lost", {"test_lib.py": DROP_THREE})
        refused = self.plyline(self.main, "approve", "lost", input="y\n")
        self.assertExit(refused, 1, "terminal")
        self.assertNotIn("refs/plyline/approved/lost", self.refs())

    def test_an_agent_relays_a_persons_approval_with_the_digest_wait_printed_and_the_merge_says_so(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        self.give_reason(worktree)
        stopped = self.plyline(worktree, "wait")
        self.assertExit(stopped, 10, "test_three")
        digest = re.search(r"plyline approve lost --digest ([0-9a-f]{8})", stopped.out)[1]
        self.assertExit(self.plyline(worktree, "approve", "lost", "--digest", digest), 0, "test_three")
        self.assertExit(self.plyline(worktree, "wait"), 0)
        message = git(self.store, "log", "-1", "--format=%B", BASE)
        self.assertRegex(message, rf"approved: {digest} \(1 test lost\) by \S+ relayed by an agent")
        self.assertIn("relayed by an agent", self.plyline(self.main, "deliver", "--into", "main").out)

    def test_a_reason_request_for_a_lost_test_also_says_a_person_approves_and_prints_the_approve_commands(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        stopped = self.plyline(worktree, "wait")
        self.assertExit(stopped, 11)
        self.assertRegex(stopped.out, r"a person (also )?approves")
        self.assertIn("Tests removed:\n  test_lib.py: test_three", stopped.out)
        approve_digest = re.search(r"plyline approve lost --digest ([0-9a-f]{8})", stopped.out)[1]
        self.assertIn("plyline approve lost\n", stopped.out)
        # The agent writes the reason and asks the person in the same turn; the person's yes then matches the next run
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest_in(stopped)} it no longer applies"), 0)
        stopped = self.plyline(worktree, "wait")
        self.assertExit(stopped, 10, f"plyline approve lost --digest {approve_digest}")
        self.assertExit(self.plyline(worktree, "approve", "lost", "--digest", approve_digest), 0)
        self.assertExit(self.plyline(worktree, "wait"), 0)

    def approve_digest_in(self, result):
        return re.search(r"plyline approve \S+ --digest ([0-9a-f]{8})", result.out)[1]

    def test_tests_renamed_in_a_file_are_listed_with_their_new_names_and_may_be_renames(self):
        worktree = self.start("renamed", {"test_lib.py": RENAME_ONE_AND_TWO})
        stopped = self.plyline(worktree, "wait")
        self.assertExit(stopped, 11, "Tests removed:\n  test_lib.py: test_one\n  test_lib.py: test_two\n"
                                     "Tests added:\n  test_lib.py: test_reads_an_empty_name\n"
                                     "  test_lib.py: test_counts_each_letter\n"
                                     "test_lib.py adds as many tests as it removes, so these may be renames.")
        # The listing is only shown: the digest is the one the same change had before it was listed
        self.assertEqual(digest_in(stopped), "2a49d9fe")
        self.assertNotIn("approve", stopped.out)
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest_in(stopped)} the tests were renamed"), 0)
        self.assertExit(self.plyline(worktree, "wait"), 0)

    def test_a_test_removed_with_none_added_lists_no_tests_added(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        stopped = self.plyline(worktree, "wait")
        self.assertExit(stopped, 11, "Tests removed:\n  test_lib.py: test_three")
        self.assertNotIn("Tests added:", stopped.out)
        self.assertNotIn("may be renames", stopped.out)
        self.assertEqual((digest_in(stopped), self.approve_digest_in(stopped)), ("bb16457c", "bb16457c"))
        self.give_reason(worktree)
        stopped = self.plyline(worktree, "wait")
        self.assertExit(stopped, 10, "Tests removed:\n  test_lib.py: test_three\n")
        self.assertNotIn("Tests added:", stopped.out)
        self.assertNotIn("may be renames", stopped.out)

    def test_two_tests_removed_and_one_added_in_a_file_list_the_one_added_without_a_rename_hint(self):
        fewer = DROP_TWO_AND_THREE + "    def test_four(self):\n        self.assertEqual(len('ab'), 2)\n\n"
        worktree = self.start("fewer", {"test_lib.py": fewer})
        stopped = self.plyline(worktree, "wait")
        listed = ("Tests removed:\n  test_lib.py: test_two\n  test_lib.py: test_three\n"
                  "Tests added:\n  test_lib.py: test_four\n")
        self.assertExit(stopped, 11, listed)
        self.assertNotIn("may be renames", stopped.out)
        self.assertEqual((digest_in(stopped), self.approve_digest_in(stopped)), ("bce2c0ed", "bce2c0ed"))
        self.give_reason(worktree)
        stopped = self.plyline(worktree, "wait")
        self.assertExit(stopped, 10, listed)
        self.assertNotIn("may be renames", stopped.out)
        approved = self.plyline(worktree, "approve", "fewer", "--digest", "bce2c0ed")
        self.assertExit(approved, 0, listed)

    def test_a_reason_request_for_risky_files_without_lost_tests_says_nothing_of_an_approval(self):
        stopped = self.plyline(self.start("ci", {**FEATURE, **WORKFLOW}), "wait")
        self.assertExit(stopped, 11, ".github/workflows/ci.yml")
        self.assertNotIn("approve", stopped.out)

    def test_a_relayed_approval_of_another_digest_approves_nothing(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        self.give_reason(worktree)
        refused = self.plyline(worktree, "approve", "lost", "--digest", "0123abcd")
        self.assertExit(refused, 1, "0123abcd")
        self.assertNotIn("refs/plyline/approved/lost", self.refs())
        self.assertExit(self.plyline(worktree, "wait"), 10)

    def self_approve(self, on=True):
        git(self.main, "config", "plyline.selfApprove", "true" if on else "false")

    def test_with_self_approve_on_the_reason_for_a_lost_test_stands_for_the_approval_and_the_merge_says_so(self):
        self.self_approve()
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        stopped = self.plyline(worktree, "wait")
        self.assertExit(stopped, 11, "Tests removed:\n  test_lib.py: test_three")
        self.assertIn("plyline.selfApprove", stopped.out)
        self.assertNotIn("plyline approve", stopped.out)
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest_in(stopped)} test_two covers it"), 0)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        message = git(self.store, "log", "-1", "--format=%B", BASE)
        self.assertRegex(message, r"approved: [0-9a-f]{8} \(1 test lost\) self-approved by the task's agent")
        self.assertIn("test_two covers it", message)

    def test_with_self_approve_on_a_skip_marker_merges_on_its_reason(self):
        self.self_approve()
        skipped = TESTS.replace("    def test_one", "    @unittest.skip('flaky')\n    def test_one")
        worktree = self.start("skip", {"test_lib.py": skipped})
        self.give_reason(worktree)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        message = git(self.store, "log", "-1", "--format=%B", BASE)
        self.assertRegex(message, r"approved: [0-9a-f]{8} \(1 marker added\) self-approved by the task's agent")

    def test_with_self_approve_on_more_lost_tests_need_a_new_reason(self):
        self.self_approve()
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        self.give_reason(worktree)
        write(worktree, {"test_lib.py": DROP_TWO_AND_THREE}, "drop another")
        self.push(worktree)
        self.assertExit(self.plyline(worktree, "wait"), 11, "test_two")

    def test_self_approve_turned_off_before_the_merge_leaves_the_approval_to_a_person(self):
        self.self_approve()
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        self.give_reason(worktree)
        self.self_approve(on=False)
        self.assertExit(self.plyline(worktree, "wait"), 10, "plyline approve lost")

    def test_with_self_approve_on_a_persons_approval_is_still_recorded_as_theirs(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        self.give_reason(worktree)
        stopped = self.plyline(worktree, "wait")
        digest = re.search(r"plyline approve lost --digest ([0-9a-f]{8})", stopped.out)[1]
        self.assertExit(self.plyline(worktree, "approve", "lost", "--digest", digest), 0)
        self.self_approve()
        self.assertExit(self.plyline(worktree, "wait"), 0)
        message = git(self.store, "log", "-1", "--format=%B", BASE)
        self.assertIn("relayed by an agent", message)
        self.assertNotIn("self-approved", message)

    def test_with_self_approve_on_a_task_that_loses_no_tests_records_no_approval(self):
        self.self_approve()
        worktree = self.start("ci", {**FEATURE, **WORKFLOW})
        stopped = self.plyline(worktree, "wait")
        self.assertExit(stopped, 11, ".github/workflows/ci.yml")
        self.assertNotIn("selfApprove", stopped.out)
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest_in(stopped)} CI runs on push"), 0)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertNotIn("approved:", git(self.store, "log", "-1", "--format=%B", BASE))

    def test_a_self_approve_setting_that_is_neither_true_nor_false_ends_with_8_and_names_it(self):
        git(self.main, "config", "plyline.selfApprove", "maybe")
        self.assertExit(self.plyline(self.main, "list"), 8, "plyline.selfApprove")

    def test_emptying_an_existing_test_or_replacing_a_lost_test_with_an_empty_one_needs_a_person(self):
        emptied = TESTS.replace("self.assertEqual(1, 1)", "pass", 1)
        replaced = DROP_THREE + "    def test_placeholder(self):\n        ...\n\n"
        for name, content, shown in (
            ("empty-existing", emptied, "test_one (empty)"),
            ("replace-empty", replaced, "test_placeholder (empty)"),
        ):
            worktree = self.start(name, {"test_lib.py": content})
            self.give_reason(worktree)
            self.assertExit(self.plyline(worktree, "wait"), 10, shown)

    def test_a_tautological_assertion_in_python_or_js_needs_a_person(self):
        py_taut = TESTS + "    def test_four(self):\n        assert True\n\n"
        js_taut = JS_TESTS + 'it("always", () => {\n  expect(true).toBe(true)\n})\n'
        for name, files, shown in (
            ("py-taut", {"test_lib.py": py_taut}, "assert True"),
            ("js-taut", {"web/sum.test.js": js_taut}, "expect(true).toBe(true)"),
        ):
            worktree = self.start(name, files)
            self.give_reason(worktree)
            self.assertExit(self.plyline(worktree, "wait"), 10, shown)

    def test_with_self_approve_on_a_hollow_test_still_needs_a_person(self):
        self.self_approve()
        taut = TESTS + "    def test_four(self):\n        self.assertTrue(True)\n\n"
        worktree = self.start("hollow-self", {"test_lib.py": taut})
        stopped = self.plyline(worktree, "wait")
        self.assertExit(stopped, 11, "Hollow tests:\n  test_lib.py: self.assertTrue(True)")
        self.assertIn("plyline.selfApprove doesn't cover hollow tests", stopped.out)
        self.assertIn("plyline approve hollow-self", stopped.out)
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest_in(stopped)} smoke placeholder"), 0)
        blocked = self.plyline(worktree, "wait")
        self.assertExit(blocked, 10, "plyline.selfApprove doesn't cover hollow tests")
        # A person can still explicitly approve it as an escape hatch, and deliver records it as theirs
        digest = re.search(r"plyline approve hollow-self --digest ([0-9a-f]{8})", blocked.out)[1]
        self.assertExit(self.plyline(worktree, "approve", "hollow-self", "--digest", digest), 0)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        message = git(self.store, "log", "-1", "--format=%B", BASE)
        self.assertRegex(message, rf"approved: {digest} \(1 hollow test\) by \S+ relayed by an agent")
        self.assertNotIn("self-approved", message)
        delivered = self.plyline(self.main, "deliver", "--into", "main").out
        self.assertNotIn("[self-approved]", delivered)
        self.assertIn("hollow test: self.assertTrue(True)", delivered)

    def test_legitimate_assertions_comments_and_untouched_empty_tests_do_not_trigger_hollow_checks(self):
        # Seed a pre-existing empty test on the base branch so later tasks touching other tests aren't blamed for it
        with_old_empty = TESTS + "    def test_legacy_stub(self):\n        pass\n\n"
        write(self.main, {"test_lib.py": with_old_empty}, "seed a pre-existing empty test")
        if self.SELF:
            git(self.main, "branch", "-f", BASE, "HEAD")
        else:
            git(self.main, "push", "-q", "origin", f"HEAD:{BASE}")
        added = (with_old_empty
                 + "    def test_real(self):\n"
                 + "        # assert True\n"
                 + "        result = True\n"
                 + "        assert True == result\n"
                 + "        self.assertTrue(True and result)\n\n")
        js_added = JS_TESTS + 'it("handles => { in title", () => {\n  const ok = true\n  expect(ok).toBe(true)\n})\n'
        worktree = self.start("real-tests", {"test_lib.py": added, "web/sum.test.js": js_added})
        self.assertExit(self.plyline(worktree, "wait"), 0)


if hasattr(os, "openpty"):
    class ApprovalTest(Reasons, PlylineTest):
        """A person approves at a terminal; Windows has no pseudo terminal to drive one from a test"""

        def test_a_person_approves_a_lost_test_and_the_merge_records_it(self):
            worktree = self.start("lost", {"test_lib.py": DROP_THREE})
            self.give_reason(worktree)
            self.assertExit(self.plyline(worktree, "wait"), 10, "plyline approve lost")
            approved = self.approve(self.main, "lost")
            self.assertExit(approved, 0, "test_three")
            self.assertExit(self.plyline(worktree, "wait"), 0)
            message = git(self.store, "log", "-1", "--format=%B", BASE)
            self.assertRegex(message, r"approved: [0-9a-f]{8} \(1 test lost\) by \S+")
            self.assertNotIn("relayed", message)
            self.assertEqual(self.refs("refs/plyline/approved/"), {})

        def test_no_leaves_nothing_approved(self):
            self.start("lost", {"test_lib.py": DROP_THREE})
            self.assertExit(self.approve(self.main, "lost", answer="n"), 1, "Not approved")
            self.assertEqual(self.refs("refs/plyline/approved/"), {})

        def test_ctrl_d_at_the_approve_prompt_is_a_no(self):
            self.start("lost", {"test_lib.py": DROP_THREE})
            declined = self.approve(self.main, "lost", answer=None)
            self.assertExit(declined, 1, "Not approved")
            self.assertNotIn("Traceback", declined.out)
            self.assertEqual(self.refs("refs/plyline/approved/"), {})

        def test_the_approval_holds_after_beta_moves_and_is_merged_in_but_not_after_more_tests_go(self):
            worktree = self.start("lost", {"test_lib.py": DROP_THREE})
            self.give_reason(worktree)
            self.approve(self.main, "lost")
            # Another task adds a test above the lost one, so every line number of the lost test's hunk moves
            above = TESTS.replace("class LibTest(unittest.TestCase):\n",
                                  "class LibTest(unittest.TestCase):\n    def test_zero(self):\n"
                                  "        self.assertEqual(1, 1)\n\n")
            self.assertExit(self.plyline(self.start("above", {"test_lib.py": above}), "wait"), 0)
            if self.SELF:
                git(worktree, "merge", "-q", "--no-edit", BASE)
            else:
                git(worktree, "pull", "-q", "--no-rebase", "--no-edit", "origin", BASE)
                self.push(worktree)
            self.assertExit(self.plyline(worktree, "wait"), 0)

            more = self.start("more", {"test_lib.py": DROP_THREE})
            self.approve(self.main, "more")
            write(more, {"test_lib.py": DROP_TWO_AND_THREE}, "drop another")
            self.push(more)
            self.give_reason(more)
            self.assertExit(self.plyline(more, "wait"), 10, "test_two")

    class ApprovalInOneRepoTest(ApprovalTest):
        SELF = True


class RiskInOneRepoTest(RiskTest):
    SELF = True


class HollowUnitTest(unittest.TestCase):
    """Direct unit tests for empty test body and tautology detection across supported languages"""

    @classmethod
    def setUpClass(cls):
        if str(SRC) not in sys.path:
            sys.path.insert(0, str(SRC))
        from plyline import risk
        cls.risk = risk

    def test_empty_tests_across_languages(self):
        py = '''
from abc import abstractmethod

class T:
    def test_pass(self):
        pass

    def test_doc_only(self):
        """Does nothing."""

    def test_return(self):
        return None

    @abstractmethod
    def test_contract(self):
        pass

    def test_raises(self):
        raise NotImplementedError

    def test_real(self):
        def test_local_stub():
            pass
        assert callable(test_local_stub)
'''
        self.assertEqual(self.risk.empty_tests("python", py), ["test_pass", "test_doc_only", "test_return"])

        js = '''
it("empty arrow", () => {})
test("commented", async () => {
  // nothing here
})
it("bare return", function() { return; })
it("helper ref", sharedHelper)
it("expression", () => expect(f()).toBe(1))
it("real => { in title", () => { expect(f()).toBe(1) })
'''
        self.assertEqual(self.risk.empty_tests("js", js), ["empty arrow", "commented", "bare return"])

        go = '''
func TestEmpty(t *testing.T) {}
func TestCommented(t *testing.T) {
    // todo
    return
}
func TestReal(t *testing.T) {
    if f() != 1 { t.Fatal("bad") }
}
'''
        self.assertEqual(self.risk.empty_tests("go", go), ["TestEmpty", "TestCommented"])

        rs = '''
#[test]
fn empty_rs() {}

#[tokio::test]
async fn commented_rs() { /* todo */ }

#[test]
#[should_panic]
fn panic_expected() {}

#[test]
fn real_rs() { assert_eq!(f(), 1); }
'''
        self.assertEqual(self.risk.empty_tests("rust", rs), ["empty_rs", "commented_rs"])

        jvm = '''
@Test
void emptyJava() {}

@ParameterizedTest
@ValueSource(ints = {1})
fun emptyKotlin(x: Int) { /* noop */ }

@Test
abstract void contractMethod();

@Test
void realJava() { assertEquals(1, f()); }
'''
        self.assertEqual(self.risk.empty_tests("jvm", jvm), ["emptyJava", "emptyKotlin"])

        rb = '''
def test_empty
end

it "empty do" do
  # comment
end

it "empty braces" {}

it "real" do
  expect(f).to eq(1)
end
'''
        self.assertEqual(self.risk.empty_tests("ruby", rb), ["test_empty", "empty do", "empty braces"])

    def test_tautologies_across_languages(self):
        positives = [
            ("test_a.py", "    assert True"),
            ("test_a.py", "    assert True, 'ok'"),
            ("test_a.py", "    self.assertTrue(True)"),
            ("test_a.py", "    self.assertFalse(False, 'msg')"),
            ("a.test.ts", "  expect(true).toBe(true)"),
            ("a.test.js", "  expect(false).toBeFalsy()"),
            ("a.test.js", "  assert.ok(true)"),
            ("a_test.go", "  assert.True(t, true)"),
            ("a_test.go", "  require.False(t, false)"),
            ("tests/a.rs", "    assert!(true);"),
            ("tests/a.rs", "    assert_eq!(false, false);"),
            ("FooTest.java", "    Assertions.assertTrue(true);"),
            ("spec/a_spec.rb", "  expect(true).to be_truthy"),
            ("spec/a_spec.rb", "  assert true"),
        ]
        for path, line in positives:
            self.assertTrue(self.risk.tautology(path, line), f"expected tautology: {path}: {line}")

        negatives = [
            ("test_a.py", "    # assert True"),
            ("test_a.py", "    assert True == result"),
            ("test_a.py", "    assert True in flags"),
            ("test_a.py", "    self.assertTrue(True and ok)"),
            ("test_a.py", "    self.assertEqual(1, 1)"),
            ("a.test.ts", "  // expect(true).toBe(true)"),
            ("a.test.ts", "  expect(result).toBe(true)"),
            ("a_test.go", "  assert.True(t, got)"),
            ("tests/a.rs", "    assert!(true == ok);"),
            ("FooTest.java", "    assertTrue(actual);"),
            ("spec/a_spec.rb", "  assert true == actual"),
        ]
        for path, line in negatives:
            self.assertFalse(self.risk.tautology(path, line), f"unexpected tautology: {path}: {line}")
