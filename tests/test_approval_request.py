"""Reading what a person approves apart from recording their yes, for callers that show it in their own way"""
import contextlib
import io
import os
import re
import sys

from support import BASE, SRC, TESTS, PlylineTest, git, write

sys.path.insert(0, str(SRC))

from plyline import approval, risk, settings  # noqa: E402
from plyline.dashboard.background_git import BackgroundGit  # noqa: E402
from plyline.errors import Stop  # noqa: E402
from plyline.git import Git, Push  # noqa: E402
from plyline.tasks import Record  # noqa: E402

DROP_THREE = TESTS.replace("    def test_three(self):\n        self.assertEqual(1, 1)\n\n", "")
DROP_TWO_AND_THREE = DROP_THREE.replace("    def test_two(self):\n        self.assertEqual(1, 1)\n\n", "")
APPROVED_LOST = f"{approval.APPROVALS}lost"


class ApprovalRequestTest(PlylineTest):
    def setUp(self):
        super().setUp()
        self.git = Git(self.main, "." if self.SELF else "origin")
        self.settings = settings.load(self.git)

    def request(self, branch="lost", reader=None):
        return approval.request(reader or self.git, self.settings, branch)

    def stopped(self, *args, **options):
        with self.assertRaises(Stop) as caught:
            self.request(*args, **options)
        return caught.exception

    def digest_from_wait(self, worktree):
        return re.search(r"--digest ([0-9a-f]{8})", self.plyline(worktree, "wait").out)[1]

    def message(self, sha):
        return git(self.store, "log", "-1", "--format=%B", sha)

    def merge_base_into(self, worktree):
        if not self.SELF:
            git(worktree, "fetch", "-q", "origin")
        git(worktree, "merge", "-q", "--no-edit", self.beta)
        self.push(worktree)

    def start_with_line_ends(self, end, title=None):
        """A task that drops a test from a file whose lines end so, before and after, on every system"""
        def commit(path, text):
            (path / "test_lib.py").write_bytes(text.replace("\n", end).encode())
            # Nothing is staged where the file had these line ends already, as on the system whose own they are
            git(path, "add", "-A")
            git(path, "commit", "-q", "--allow-empty", "-m", "change the tests")
        commit(self.main, TESTS)
        if self.SELF:
            git(self.main, "branch", "-f", BASE, "HEAD")
        else:
            git(self.main, "push", "-q", "origin", f"HEAD:{BASE}")
        worktree = self.start("lost", title=title)
        commit(worktree, DROP_THREE)
        self.push(worktree)
        return worktree

    def test_a_request_holds_what_a_person_approves_and_changes_nothing(self):
        worktree = self.start_with_line_ends("\n", title="Drop a test")
        digest = self.digest_from_wait(worktree)
        before, said = self.refs(), io.StringIO()
        with contextlib.redirect_stdout(said):
            found = self.request()
        self.assertEqual((found.branch, found.title, found.reason), ("lost", "Drop a test", None))
        self.assertEqual(found.tests.lost(), [("test_lib.py", "test_three")])
        self.assertEqual((found.digest, found.head), (digest, git(worktree, "rev-parse", "HEAD")))
        self.assertIsNone(found.approved_sha)
        self.assertIn("\n-    def test_three(self):\n", found.diff)
        self.assertEqual((self.refs(), said.getvalue()), (before, ""))

    def test_a_request_holds_the_agents_reason_and_the_approval_there_is(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        digest = self.digest_from_wait(worktree)
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest} it no longer applies"), 0)
        self.assertExit(self.plyline(worktree, "approve", "lost", "--digest", digest), 0)
        found = self.request()
        self.assertEqual(found.reason, f"{digest} it no longer applies")
        self.assertEqual(found.approved_sha, self.sha(APPROVED_LOST))

    def test_the_dashboard_and_the_commands_read_the_same_request(self):
        self.start("lost", {"test_lib.py": DROP_THREE})
        self.assertEqual(self.request(reader=BackgroundGit(self.main, self.git.remote)), self.request())

    def test_a_request_without_a_task_or_without_anything_to_approve_stops(self):
        missing = self.stopped("lost")
        self.assertEqual((missing.code, missing.message), (1, "no task is registered for lost"))
        self.start("harmless", {"feature_x.py": "def main(): pass\n"})
        harmless = self.stopped("harmless")
        self.assertEqual((harmless.code, harmless.message),
                         (1, "harmless loses no tests, adds no markers and leaves no hollow tests, so there is nothing"
                             " to approve"))

    def test_the_diff_leaves_out_what_came_in_from_the_integration_branch(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        self.assertExit(self.plyline(self.start("other", {"tests/test_other.py": TESTS}), "wait"), 0)
        self.assertNotIn("test_other.py", self.request().diff)
        self.merge_base_into(worktree)
        merged = self.request()
        self.assertEqual(merged.head, git(worktree, "rev-parse", "HEAD"))
        self.assertIn("test_lib.py", merged.diff)
        self.assertNotIn("test_other.py", merged.diff)

    def test_the_diff_shows_every_test_file_whole_whatever_git_is_set_to_show(self):
        long = "".join(f"line {number}\n" for number in range(5000))
        files = {"test_lib.py": DROP_THREE, "tests/hidden.txt": "hidden\n",
                 "tests/converted.txt": "converted\n", "tests/說明.txt": "named\n",
                 "lib.py": "def f(): return 1  # same\n"}
        worktree = self.start("lost", files)
        (worktree / "tests" / "data.txt").write_bytes(long.encode())
        git(worktree, "mv", "web/sum.test.js", "web/total.test.js")
        write(worktree, {}, "add data and move a test file")
        self.push(worktree)
        plain = self.request()
        self.assertIn(long.replace("line", "+line"), plain.diff)
        self.assertIn("+++ b/tests/說明.txt\n", plain.diff)
        self.assertIn("--- a/web/sum.test.js\n+++ /dev/null", plain.diff)
        self.assertNotIn("lib.py b/lib.py\n", plain.diff.replace("test_lib.py", ""))
        for key, value in (("color.ui", "always"), ("diff.renames", "true"), ("diff.external", "false"),
                           ("diff.shown.textconv", "false"), ("core.quotepath", "true")):
            git(self.main, "config", key, value)
        attributes = self.main / ".git" / "info" / "attributes"
        attributes.parent.mkdir(exist_ok=True)
        attributes.write_text("tests/hidden.txt -diff\ntests/converted.txt diff=shown\n")
        self.assertEqual(risk.test_diff(self.git, git(self.main, "merge-base", self.beta, plain.head), plain.head),
                         plain.diff)

    def test_the_diff_keeps_the_line_ends_of_a_file(self):
        self.start_with_line_ends("\r\n")
        for reader in (self.git, BackgroundGit(self.main, self.git.remote)):
            with self.subTest(type(reader).__name__):
                found = self.request(reader=reader)
                self.assertEqual(found.tests.lost(), [("test_lib.py", "test_three")])
                self.assertIn("\n-    def test_three(self):\r\n-        self.assertEqual(1, 1)\r\n-\r\n", found.diff)

    def test_carriage_returns_stay_in_the_diff_so_no_line_of_a_file_passes_for_one_of_the_diff(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        (worktree / "tests").mkdir()
        (worktree / "tests" / "data.txt").write_bytes(b"x\r-forged\rdiff --git a/zz b/zz\r\n")
        write(worktree, {}, "add data")
        self.push(worktree)
        for reader in (self.git, BackgroundGit(self.main, self.git.remote)):
            with self.subTest(type(reader).__name__):
                self.assertIn("\n+x\r-forged\rdiff --git a/zz b/zz\r\n", self.request(reader=reader).diff)
                self.assertEqual(reader.out("cat-file", "blob", f"{self.request().head}:tests/data.txt"),
                                 "x\n-forged\ndiff --git a/zz b/zz")

    def test_the_diff_shows_a_submodule_among_the_tests_that_the_repo_says_to_ignore(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        git(worktree, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},tests/vendored")
        git(worktree, "commit", "-q", "-m", "add a submodule")
        self.push(worktree)
        (self.main / ".gitmodules").write_text('[submodule "vendored"]\n\tpath = tests/vendored\n\turl = ../vendored\n'
                                               "\tignore = all\n")
        self.assertIn("+Subproject commit 1111111", self.request().diff)

    def test_a_recorded_request_lets_the_task_merge_as_the_persons_own_approval(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        digest = self.digest_from_wait(worktree)
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest} it no longer applies"), 0)
        before = self.refs()
        self.assertEqual(approval.record(self.git, self.request(), relayed=False), (Push.OK, ""))
        after = self.refs()
        sha = after.pop(APPROVED_LOST)
        self.assertEqual(after, before)
        self.assertEqual(self.message(sha), f"plyline-approved {digest}\n\ntest_lib.py: test_three")
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertRegex(self.message(BASE), rf"(?m)^approved: {digest} \(1 test lost\) by \S+$")

    def test_a_relayed_request_is_recorded_as_plyline_approve_records_it(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        asked = self.request()
        self.assertExit(self.plyline(worktree, "approve", "lost", "--digest", asked.digest), 0)
        by_command = self.message(self.sha(APPROVED_LOST))
        self.assertEqual(by_command, f"plyline-approved {asked.digest}\n\ntest_lib.py: test_three\nrelayed by an agent")
        self.assertEqual(approval.record(self.git, self.request(), relayed=True)[0], Push.OK)
        self.assertEqual(self.message(self.sha(APPROVED_LOST)), by_command)

    def test_an_approval_that_came_in_after_the_request_stays(self):
        self.start("lost", {"test_lib.py": DROP_THREE})
        early, late = self.request(), self.request()
        self.assertEqual(approval.record(self.git, early, relayed=True)[0], Push.OK)
        kept = self.sha(APPROVED_LOST)
        pushed, reason = approval.record(self.git, late, relayed=False)
        self.assertEqual(pushed, Push.REJECTED)
        self.assertIn("stale info", reason)
        self.assertEqual(self.sha(APPROVED_LOST), kept)

    def missing_approval(self, branch="lost"):
        """What vet stops with, as wait calls it, once the reason is given"""
        refs = self.git.remote_refs(f"refs/heads/{branch}", f"refs/heads/{BASE}", f"{approval.APPROVALS}{branch}")
        self.git.fetch(*refs)
        head, base = refs[f"refs/heads/{branch}"], refs[f"refs/heads/{BASE}"]
        reason = risk.review(self.git, base, head, self.settings.risk_paths, self.settings.commands).reason_digest
        with self.assertRaises(approval.Unapproved) as caught:
            approval.vet(self.git, self.settings, branch, base, head, Record("", {"risk": f"{reason} why"}),
                         refs.get(f"{approval.APPROVALS}{branch}"))
        return caught.exception

    def test_a_missing_approval_names_the_digest_and_the_approval_that_no_longer_counts(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        missing = self.missing_approval()
        self.assertEqual((missing.code, missing.digest, missing.approved_sha), (10, self.request().digest, None))
        self.assertIn(f"plyline approve lost --digest {missing.digest}", missing.message)
        approval.record(self.git, self.request(), relayed=False)
        write(worktree, {"test_lib.py": DROP_TWO_AND_THREE}, "drop another")
        self.push(worktree)
        outdated = self.missing_approval()
        self.assertNotEqual(outdated.digest, missing.digest)
        self.assertEqual((outdated.digest, outdated.approved_sha), (self.request().digest, self.sha(APPROVED_LOST)))


class ApprovalRequestInOneRepoTest(ApprovalRequestTest):
    SELF = True


class SeveralClonesTest(PlylineTest):
    def test_an_approval_this_clone_never_fetched_can_be_replaced(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        digest = approval.request(Git(self.main), settings.load(Git(self.main)), "lost").digest
        # Made first, since a clone from a path takes along every object that is there, whether a ref names it or not
        other = self.clone("other")
        self.assertExit(self.plyline(worktree, "approve", "lost", "--digest", digest), 0)
        first = self.sha(APPROVED_LOST)
        self.assertExit(self.plyline(other, "approve", "lost", "--digest", digest), 0, f"Approved {digest}")
        self.assertEqual(git(self.store, "rev-parse", f"{APPROVED_LOST}^"), first)

    def test_an_approval_that_cannot_reach_the_remote_says_what_git_said(self):
        self.start("lost", {"test_lib.py": DROP_THREE})
        reader = Git(self.main)
        asked = approval.request(reader, settings.load(reader), "lost")
        os.rename(self.remote, self.tmp / "gone.git")
        pushed, reason = approval.record(reader, asked, relayed=False)
        self.assertEqual(pushed, Push.FAILED)
        self.assertIn("remote.git", reason)
