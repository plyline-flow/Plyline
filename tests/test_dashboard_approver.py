"""What the dashboard does with a person's yes, over a real repo: it records it for what they read, or says why not"""
import contextlib
import os
import sys
import time
import unittest
from unittest import mock

from support import BASE, SRC, TESTS, PlylineTest, git, write

sys.path.insert(0, str(SRC))

from plyline import approval, settings  # noqa: E402
from plyline.dashboard.approver import Approver, Phase  # noqa: E402
from plyline.dashboard.background_git import BackgroundGit  # noqa: E402
from plyline.dashboard.feed import Feed  # noqa: E402
from plyline.git import Git, GitError, Push  # noqa: E402

PATIENCE = 90
ONE = "    def test_one(self):\n        self.assertEqual(1, 1)\n\n"
TWO, THREE = ONE.replace("one", "two"), ONE.replace("one", "three")
DROP_THREE = TESTS.replace(THREE, "")
DROP_TWO_AND_THREE = DROP_THREE.replace(TWO, "")
APPROVED = f"{approval.APPROVALS}lost"


class ApproverCase(PlylineTest):
    def setUp(self):
        super().setUp()
        self.worktree = self.start("lost", {"test_lib.py": DROP_THREE}, title="Drop a test")
        self.told = []
        self.approver = self.make()

    @property
    def remote_name(self):
        return "." if self.SELF else "origin"

    def make(self):
        made = Approver(BackgroundGit(self.main, self.remote_name), lambda: self.told.append("approved"))
        self.addCleanup(made.stop)
        return made

    def until(self, *phases, branch="lost"):
        """The page of the branch once it is in one of the phases"""
        deadline = time.monotonic() + PATIENCE
        while True:
            page = self.approver.open(branch, 1)
            if page.phase in phases:
                return page
            self.assertLess(time.monotonic(), deadline, page)
            time.sleep(0.02)

    def ready(self):
        return self.until(Phase.READY)

    def answered(self):
        return self.until(Phase.READY, Phase.APPROVED, Phase.STOPPED)

    def someone_approves(self, relayed=False):
        reader = Git(self.main, self.remote_name)
        asked = approval.request(reader, settings.load(reader), "lost")
        self.assertIs(approval.record(reader, asked, relayed)[0], Push.OK)
        return self.sha(APPROVED)

    def message(self, sha):
        return git(self.store, "log", "-1", "--format=%B", sha)

    def slow_hook(self, name, seconds):
        """A hook of the remote that writes a line each time it runs and then takes its time"""
        hooks = (self.main / ".git" if self.SELF else self.remote) / "hooks"
        hooks.mkdir(exist_ok=True)
        ran = self.tmp / f"{name}.ran"
        (hooks / name).write_bytes(f'#!/bin/sh\necho ran >> "{ran.as_posix()}"\nsleep {seconds}\n'.encode())
        os.chmod(hooks / name, 0o755)
        return ran

    def lose_the_config(self, times, then=lambda: None):
        """Has that many pushes find a config they can't read, as when another git is just replacing it on Windows.
        Returns the list that gets each push that is tried"""
        config, kept = self.main / ".git" / "config", self.tmp / "kept"
        run_once, pushes = self.approver.git._run_once, []

        def run(args, env, keep_cr):
            if args[0] != "push":
                return run_once(args, env, keep_cr)
            pushes.append(args)
            if len(pushes) > times:
                return run_once(args, env, keep_cr)
            config.rename(kept)
            config.mkdir()
            try:
                return run_once(args, env, keep_cr)
            finally:
                config.rmdir()
                kept.rename(config)
                then()

        self.approver.git._run_once = run
        return pushes


class ApproverTest(ApproverCase):
    def test_it_reads_what_plyline_approve_shows_and_changes_nothing(self):
        before = self.refs()
        self.assertIs(self.approver.open("lost", 1).phase, Phase.READING)
        page = self.ready()
        reader = Git(self.main, self.remote_name)
        self.assertEqual(page.asked, approval.request(reader, settings.load(reader), "lost"))
        self.assertEqual((self.refs(), self.told), (before, []))

    def test_a_yes_is_recorded_as_the_persons_own_and_changes_no_other_ref(self):
        page, before = self.ready(), self.refs()
        self.approver.send(page)
        done = self.answered()
        self.assertIs(done.phase, Phase.APPROVED)
        self.assertIn(page.asked.digest, done.said)
        after = self.refs()
        sha = after.pop(APPROVED)
        self.assertEqual(after, before)
        self.assertEqual(self.message(sha), f"plyline-approved {page.asked.digest}\n\ntest_lib.py: test_three")
        self.assertEqual(self.told, ["approved"])

    def test_the_same_page_sent_again_is_recorded_once(self):
        ran, page = self.slow_hook("post-receive", 0), self.ready()
        for _ in range(5):
            self.approver.send(page)
        self.answered()
        self.approver.send(page)
        time.sleep(0.5)
        self.assertEqual(ran.read_text().split(), ["ran"])
        self.assertEqual(git(self.store, "rev-list", "--count", APPROVED), "1")

    def test_nothing_that_is_still_being_read_can_be_sent(self):
        page = self.approver.open("lost", 1)
        self.approver.send(page)
        self.assertEqual(self.approver.sending(), [])
        self.ready()
        self.assertIsNone(self.sha(APPROVED))

    def test_a_commit_since_the_page_was_read_stops_it_and_shows_the_new_content(self):
        page = self.ready()
        for files, says in (({"test_lib.py": DROP_TWO_AND_THREE}, "test_two"),
                            ({"lib.py": "def f(): return 1  #\n"}, "")):
            head = write(self.worktree, files, "more")
            self.push(self.worktree)
            self.approver.send(page)
            changed = self.answered()
            self.assertIs(changed.phase, Phase.READY)
            self.assertIn("nothing was approved", changed.said)
            self.assertEqual(changed.asked.head, head)
            self.assertIn(says, str(changed.asked.tests.lost()))
            self.assertIsNone(self.sha(APPROVED))
            page = changed
        self.approver.send(page)
        self.assertIs(self.answered().phase, Phase.APPROVED)

    def test_another_reason_since_the_page_was_read_stops_it(self):
        page = self.ready()
        self.assertExit(self.plyline(self.worktree, "status", "--risk", "12345678 another reason"), 0)
        self.approver.send(page)
        changed = self.answered()
        self.assertIs(changed.phase, Phase.READY)
        self.assertEqual(changed.asked.reason, "12345678 another reason")
        self.assertIsNone(self.sha(APPROVED))

    def test_what_somebody_else_approved_meanwhile_stays(self):
        page = self.ready()
        kept = self.someone_approves()
        self.approver.send(page)
        done = self.answered()
        self.assertIs(done.phase, Phase.APPROVED)
        self.assertRegex(done.said, "already approved")
        self.assertEqual(self.sha(APPROVED), kept)

    def test_an_approval_that_comes_in_between_the_last_look_and_the_push_stays(self):
        page, record, kept = self.ready(), approval.record, []

        def late(*args, **options):
            with mock.patch.object(approval, "record", record):
                kept.append(self.someone_approves(relayed=True))
            return record(*args, **options)

        with mock.patch.object(approval, "record", late):
            self.approver.send(page)
            done = self.answered()
        self.assertIs(done.phase, Phase.APPROVED)
        self.assertRegex(done.said, "already approved")
        self.assertEqual(self.sha(APPROVED), kept[0])

    def test_an_approval_of_other_changes_that_comes_in_before_the_push_stays_too(self):
        page, record = self.ready(), approval.record
        other = git(self.store, "commit-tree", f"{BASE}^{{tree}}", "-m", "plyline-approved 00000000",
                    env={f"GIT_{who}_{what}": "a@example.invalid" for who in ("AUTHOR", "COMMITTER")
                         for what in ("NAME", "EMAIL")})

        def late(*args, **options):
            git(self.store, "update-ref", APPROVED, other)
            return record(*args, **options)

        with mock.patch.object(approval, "record", late):
            self.approver.send(page)
            left = self.answered()
        self.assertIs(left.phase, Phase.READY)
        self.assertIn("nothing was approved", left.said)
        self.assertEqual((self.sha(APPROVED), left.asked.approved_sha), (other, other))
        self.approver.send(left)
        self.assertIs(self.answered().phase, Phase.APPROVED)
        self.assertEqual(git(self.store, "rev-parse", f"{APPROVED}^"), other)

    def test_changes_that_are_approved_already_cannot_be_approved_again(self):
        self.someone_approves()
        page = self.answered()
        self.assertIs(page.phase, Phase.APPROVED)
        self.assertIn("already approved", page.said)
        self.approver.send(page)
        self.assertEqual(self.approver.sending(), [])

    def look_again(self, at):
        """The page once it was read again with a later look at the remote"""
        deadline = time.monotonic() + PATIENCE
        while self.approver.open("lost", at).reading:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        return self.approver.open("lost", at)

    def test_an_approved_page_stays_as_it_is_until_the_task_asks_for_more(self):
        self.approver.send(self.ready())
        done = self.answered()
        again = self.look_again(2)
        self.assertEqual((again.phase, again.said), (Phase.APPROVED, done.said))
        self.assertIs(again.asked, done.asked, "the page would jump to its top")
        with mock.patch.object(approval, "request", side_effect=GitError("can't read it")):
            left = self.look_again(3)
        self.assertEqual((left.phase, left.said), (Phase.APPROVED, done.said))
        # Else each look would lead to the next one at once
        self.assertEqual(self.told, ["approved"])
        write(self.worktree, {"test_lib.py": DROP_TWO_AND_THREE}, "drop another")
        self.push(self.worktree)
        more = self.look_again(4)
        self.assertEqual((more.phase, more.said), (Phase.READY, ""))
        self.assertEqual(len(more.asked.tests.lost()), 2)

    def test_a_task_that_is_gone_or_asks_for_nothing_says_so(self):
        page = self.ready()
        self.assertExit(self.plyline(self.worktree, "drop"), 0)
        self.approver.send(page)
        gone = self.answered()
        self.assertIs(gone.phase, Phase.STOPPED)
        self.assertIn("no task is registered for lost", gone.said)
        self.start("harmless", {"feature_x.py": "def main(): pass\n"})
        nothing = self.until(Phase.STOPPED, branch="harmless")
        self.assertIn("nothing to approve", nothing.said)
        self.assertNotIn(f"{approval.APPROVALS}harmless", self.refs())

    def test_what_undoes_the_lost_test_leaves_nothing_to_approve(self):
        page = self.ready()
        write(self.worktree, {"test_lib.py": TESTS}, "undo")
        self.push(self.worktree)
        self.approver.send(page)
        left = self.answered()
        self.assertIs(left.phase, Phase.STOPPED)
        self.assertIn("nothing to approve", left.said)
        self.assertIsNone(self.sha(APPROVED))

    def test_settings_changed_while_the_dashboard_is_open_count(self):
        self.ready()
        git(self.main, "config", "plyline.selfApprove", "neither")
        self.approver.send(self.ready())
        left = self.answered()
        self.assertIs(left.phase, Phase.READY)
        self.assertIn("plyline.selfApprove is neither true nor false", left.said)
        self.assertIsNone(self.sha(APPROVED))

    def test_a_push_that_got_through_though_its_answer_never_came_counts(self):
        page = self.ready()
        self.slow_hook("post-receive", 60)
        self.approver.git.timeout = 8
        self.approver.send(page)
        done = self.answered()
        self.assertIs(done.phase, Phase.APPROVED, done.said)
        self.assertEqual(self.message(self.sha(APPROVED)).splitlines()[0], f"plyline-approved {page.asked.digest}")
        self.assertEqual(self.told, ["approved"])

    def test_a_push_that_never_got_through_says_so_and_can_be_sent_again(self):
        page = self.ready()
        self.slow_hook("pre-receive", 60)
        self.approver.git.timeout = 8
        self.approver.send(page)
        left = self.answered()
        self.assertIs(left.phase, Phase.READY)
        self.assertRegex(left.said, "Not approved: git push gave no answer for 8s")
        self.assertIsNone(self.sha(APPROVED))
        self.slow_hook("pre-receive", 0)
        self.approver.send(left)
        self.assertIs(self.answered().phase, Phase.APPROVED)

    def test_a_push_that_could_not_read_the_config_is_tried_again_and_recorded_once(self):
        ran, page = self.slow_hook("post-receive", 0), self.ready()
        pushes = self.lose_the_config(times=1)
        self.approver.send(page)
        done = self.answered()
        self.assertIs(done.phase, Phase.APPROVED, done.said)
        self.assertEqual(len(pushes), 2)
        self.assertEqual(ran.read_text().split(), ["ran"])
        self.assertEqual(git(self.store, "rev-list", "--count", APPROVED), "1")
        self.assertEqual(self.told, ["approved"])

    def test_a_push_that_never_could_read_the_config_does_not_count(self):
        page = self.ready()
        self.lose_the_config(times=100)
        self.approver.send(page)
        left = self.answered()
        self.assertIs(left.phase, Phase.READY)
        self.assertRegex(left.said, "Not approved: .*reading the configuration files")
        self.assertIsNone(self.sha(APPROVED))
        self.assertEqual(self.told, [])

    def test_closing_leaves_no_further_try_of_the_push(self):
        page = self.ready()
        self.lose_the_config(times=1, then=self.approver.stop)
        self.approver.send(page)
        self.assertIs(self.answered().phase, Phase.READY)
        self.assertIsNone(self.sha(APPROVED))
        self.assertEqual(self.told, [])

    def test_a_missing_name_for_the_commit_is_told_in_gits_own_words(self):
        page = self.ready()
        with mock.patch.object(approval, "record", side_effect=GitError(
                "git commit-tree 4b82 -m plyline-approved 1\n\na: b failed:\nAuthor identity unknown")):
            self.approver.send(page)
            left = self.answered()
        self.assertEqual((left.phase, left.said), (Phase.READY, "Not approved: Author identity unknown"))

    def test_a_page_that_is_closed_is_read_anew_and_one_being_sent_is_kept(self):
        first = self.ready()
        self.approver.close("lost")
        self.assertIs(self.approver.open("lost", 1).phase, Phase.READING)
        second = self.ready()
        self.assertEqual(first, second)
        self.approver.send(first)
        self.assertEqual(self.approver.sending(), [], "a page that was closed was sent")
        self.approver.send(second)
        self.approver.close("lost")
        self.assertEqual(self.approver.sending(), ["lost"])
        self.assertIs(self.answered().phase, Phase.APPROVED)


class ApproverInOneRepoTest(ApproverTest):
    SELF = True


class RemoteTest(ApproverCase):
    @contextlib.contextmanager
    def out_of_reach(self):
        git(self.main, "remote", "set-url", "origin", str(self.tmp / "nowhere.git"))
        yield
        git(self.main, "remote", "set-url", "origin", str(self.remote))

    def test_a_remote_out_of_reach_keeps_the_page_to_try_again(self):
        page = self.ready()
        with self.out_of_reach():
            self.approver.send(page)
            left = self.answered()
        self.assertIs(left.phase, Phase.READY)
        self.assertRegex(left.said, "Not approved: can't read origin: .*nowhere")
        self.assertIsNone(self.sha(APPROVED))
        self.approver.send(left)
        self.assertIs(self.answered().phase, Phase.APPROVED)

    def test_a_remote_that_goes_away_during_the_push_leaves_it_open_whether_it_got_there(self):
        page, record = self.ready(), approval.record

        def cut_off(*args, **options):
            git(self.main, "remote", "set-url", "origin", str(self.tmp / "nowhere.git"))
            return record(*args, **options)

        with mock.patch.object(approval, "record", cut_off):
            self.approver.send(page)
            left = self.answered()
        self.assertIs(left.phase, Phase.READY)
        self.assertRegex(left.said, "Can't tell whether the approval got to origin")

    def test_what_could_not_be_read_is_read_again_with_the_next_look_at_the_remote(self):
        with self.out_of_reach():
            self.approver.open("lost", 1)
            page = self.until(Phase.STOPPED)
            self.assertIn("can't read origin", page.said)
        self.assertIs(self.approver.open("lost", 1), page)
        again = self.approver.open("lost", 2)
        self.assertEqual((again.phase, again.said), (Phase.STOPPED, page.said), "the reason went before there is news")
        deadline = time.monotonic() + PATIENCE
        while self.approver.open("lost", 2).phase is not Phase.READY:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)

    def test_the_feed_reads_the_remote_at_once_after_an_approval_and_stops_the_approver_with_itself(self):
        git(self.main, "config", "plyline.every", "3600")
        loaded = settings.load(Git(self.main))
        feed = Feed(BackgroundGit(self.main, loaded.remote), loaded)
        feed.start()
        self.addCleanup(feed.stop)
        self.approver = feed.approver
        page = self.ready()
        deadline = time.monotonic() + PATIENCE
        while feed.look.read_at is None:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        first = feed.look.read_at
        self.approver.send(page)
        self.assertIs(self.answered().phase, Phase.APPROVED)
        while feed.look.read_at == first:
            self.assertLess(time.monotonic(), deadline, "the remote wasn't read again")
            time.sleep(0.02)
        feed.stop()
        with self.assertRaises(GitError):
            self.approver.git.out("--version")


if __name__ == "__main__":
    unittest.main()
