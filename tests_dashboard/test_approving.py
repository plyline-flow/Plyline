"""A person approves a task on the dashboard, over a real repo: from the list to the merge, and what comes between"""
import os
import re
import time
import unittest

from scene import APPROVE, screen_lines
from support import BASE, TESTS, LockHolder, git, write
from test_looks import pieces
from walking import WalkCase

from plyline.dashboard.drawing import BLUE, SELECTED, mix
from plyline.dashboard.effects import FLASH

ONE = "    def test_one(self):\n        self.assertEqual(1, 1)\n\n"
DROP_THREE = TESTS.replace(ONE.replace("one", "three"), "")
DROP_TWO_AND_THREE = DROP_THREE.replace(ONE.replace("one", "two"), "")
APPROVED = "refs/plyline/approved/lost"
READY = r"a approve   Esc back   m motion   q quit"
WHY = "the feature it tests is gone"


class ApprovingCase(WalkCase):
    def asks(self, files=None):
        """A task that gave its reason and that a person has to approve now"""
        worktree = self.start("lost", files or {"test_lib.py": DROP_THREE}, title="Drop a test")
        self.reason(worktree)
        self.assertExit(self.plyline(worktree, "wait"), 10)
        return worktree

    def reason(self, worktree):
        digest = re.search(r'--risk "(\w+) ', self.plyline(worktree, "wait").out)[1]
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest} {WHY}"), 0)

    async def opens(self, pilot):
        await self.sees(pilot, rf"approval +\[Drop a test\](.|\n)*{APPROVE}")
        await pilot.press("enter")
        return await self.sees(pilot, READY, "Tests removed:")

    async def answers(self, pilot, *keys):
        await pilot.press("a")
        await self.sees(pilot, r"Approve 1 test lost \(\w+\) for lost\?", "y approve   Esc or n cancel")
        await pilot.press(*keys)

    def last_merge(self):
        return git(self.store, "log", "-1", "--format=%B", BASE)

    def hook(self, name, body):
        """A hook where the refs live; returns the file that has a line for each time it ran"""
        hooks = (self.main / ".git" if self.SELF else self.remote) / "hooks"
        hooks.mkdir(exist_ok=True)
        ran = self.tmp / "ran"
        (hooks / name).write_bytes(f'#!/bin/sh\necho ran >> "{ran.as_posix()}"\n{body}\n'.encode())
        os.chmod(hooks / name, 0o755)
        return ran


class ApprovingTest(ApprovingCase):
    async def test_from_the_list_to_the_merge_with_a_wait_that_stays_for_it(self):
        """AC1 to AC4, AC6 and AC8"""
        worktree = self.asks()
        head = git(worktree, "rev-parse", "HEAD")
        waiting = self.wait_for(worktree, "--for-approval")
        app = self.open()
        async with app.run_test(size=(100, 50)) as pilot:
            await self.sees(pilot, APPROVE, "! 1 needs you")
            before = self.refs()
            await pilot.press("a", "y")
            text = await self.opens(pilot)
            for says in ("merging with 1 test lost", WHY, "test_lib.py: test_three", "- .*def test_three", head[:7]):
                self.assertRegex(text, says)
            await self.answers(pilot, "escape")
            await self.answers(pilot, "n", "y")
            await pilot.pause(1)
            self.assertEqual(self.refs(), before)
            await self.answers(pilot, "y")
            self.assertEqual(await self.ends(waiting), 0)
            await self.sees(pilot, "Merged into")
            await pilot.press("escape")
            text = await self.sees(pilot, r"\[Drop a test\] +lost")
            self.assertNotIn(APPROVE, text)
        merge = self.last_merge()
        self.assertRegex(merge, r"(?m)^approved: \w{8} \(1 test lost\) by \S+$")
        self.assertNotIn("relayed", merge)

    async def test_the_row_lights_up_blue_once_the_approval_took_effect(self):
        """AC23, with the lock held so that the task stays queued, and a clock that keeps the light at its brightest"""
        worktree = self.asks()
        waiting = self.wait_for(worktree, "--for-approval")
        now = time.time()
        app = self.open(clock=lambda: now)
        with LockHolder(self.store):
            async with app.run_test(size=(100, 50)) as pilot:
                await self.opens(pilot)
                await self.answers(pilot, "y")
                await self.sees(pilot, "Recording your approval|queued")
                await pilot.press("escape")
                text = await self.sees(pilot, r"queued +\[Drop a test\]")
                [at] = [y for y, line in enumerate(text.splitlines()) if re.search(r"queued +\[Drop a test\]", line)]
                behind = [background for _, _, _, _, background in pieces(app, at)]
                self.assertIn(mix(BLUE, FLASH, SELECTED), behind)
        # A wait that is killed can leave a git behind, which keeps Windows from removing the worktree
        self.assertEqual(await self.ends(waiting), 0)

    async def test_without_a_wait_it_says_to_run_one_and_that_merges(self):
        """AC4 and AC6"""
        worktree = self.asks()
        app = self.open()
        async with app.run_test(size=(100, 50)) as pilot:
            await self.opens(pilot)
            before = self.refs()
            await self.answers(pilot, "y")
            await self.sees(pilot, "approved, plyline wait has to run again", r"\[Drop a test\] +idle")
            after = self.refs()
            sha = after.pop(APPROVED)
            self.assertEqual(after, before)
            await pilot.press("escape")
            self.assertNotIn("! 1 needs you", await self.sees(pilot, "In progress 1"))
        self.assertRegex(git(self.store, "log", "-1", "--format=%B", sha),
                         r"\Aplyline-approved \w{8}\n\ntest_lib.py: test_three\Z")
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertIn("(1 test lost) by", self.last_merge())

    async def test_a_commit_that_comes_while_the_person_reads_has_to_be_read_too(self):
        """AC5"""
        worktree = self.asks()
        app = self.open()
        async with app.run_test(size=(100, 50)) as pilot:
            await self.opens(pilot)
            write(worktree, {"test_lib.py": DROP_TWO_AND_THREE}, "drop another")
            self.push(worktree)
            await self.answers(pilot, "y")
            await self.sees(pilot, "nothing was approved. Read it again", "test_lib.py: test_two", "2 tests lost",
                            READY)
            self.assertIsNone(self.sha(APPROVED))
            await pilot.press("y")
            await pilot.press("a")
            await self.sees(pilot, "Approve 2 tests lost")
            await pilot.press("y")
            await self.sees(pilot, "approved, plyline wait has to run again")
        self.reason(worktree)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertIn("(2 tests lost) by", self.last_merge())

    async def test_what_an_agent_relayed_first_stays(self):
        """AC7"""
        worktree = self.asks()
        app = self.open()
        async with app.run_test(size=(100, 50)) as pilot:
            digest = re.search(r"([0-9a-f]{8}) *\n", (await self.opens(pilot)).split("Needs your approval")[1])[1]
            await pilot.press("a")
            app.feed.stop()  # so that the page is as the person saw it before the news came
            app.feed.approver.git._closed = False
            self.assertExit(self.plyline(worktree, "approve", "lost", "--digest", digest), 0)
            kept = self.sha(APPROVED)
            await pilot.press("y")
            await self.sees(pilot, f"already approved {digest}")
            self.assertNotIn("a approve", screen_lines(app)[-1])
        self.assertEqual(self.sha(APPROVED), kept)

    async def test_a_task_dropped_while_the_person_reads_does_no_harm(self):
        """AC7"""
        worktree = self.asks()
        app = self.open()
        async with app.run_test(size=(100, 50)) as pilot:
            await self.opens(pilot)
            await pilot.press("a")
            self.assertExit(self.plyline(worktree, "drop"), 0)
            await pilot.press("y")
            await self.sees(pilot, "This isn't listed any more|no task is registered for lost")
            await self.sees(pilot, "This isn't listed any more")
        self.assertIsNone(self.sha(APPROVED))

    async def test_a_task_that_only_says_it_waits_has_nothing_to_approve(self):
        """AC7"""
        worktree = self.start("lost", {"feature_x.py": "def main(): pass\n"}, title="Drop a test")
        self.assertExit(self.plyline(worktree, "status", "waiting: approval"), 0)
        app = self.open()
        async with app.run_test(size=(100, 50)) as pilot:
            await self.sees(pilot, APPROVE)
            await pilot.press("enter")
            await self.sees(pilot, "Can't be approved now", "nothing to approve")
            await pilot.press("a", "y")
            await pilot.pause(0.5)
            self.assertNotIn("a approve", screen_lines(app)[-1])
        self.assertIsNone(self.sha(APPROVED))

    async def test_q_while_it_is_recorded_waits_for_the_end_and_the_screen_goes_on(self):
        self.asks()
        app = self.open()
        async with app.run_test(size=(100, 20)) as pilot:
            await self.opens(pilot)
            ran = self.hook("pre-receive", f'until [ -e "{(self.tmp / "go").as_posix()}" ]; do sleep 0.1; done')
            await self.answers(pilot, "y", "y", "y")
            deadline = time.monotonic() + 60
            while not ran.exists() and time.monotonic() < deadline:
                await pilot.pause(0.05)
            await pilot.press("q")
            await self.sees(pilot, "Recording your approval", "Closes once the approval of lost is through")
            top = screen_lines(app)[2:9]
            await pilot.press("down", "down")
            self.assertNotEqual(screen_lines(app)[2:9], top)
            self.assertTrue(app.is_running)
            self.assertIsNone(self.sha(APPROVED))
            (self.tmp / "go").write_bytes(b"")
            while app.is_running and time.monotonic() < deadline:
                await pilot.pause(0.05)
            self.assertFalse(app.is_running)
        self.assertEqual(app.return_code, 0)
        self.assertEqual(ran.read_text().split(), ["ran"])
        self.assertEqual(git(self.store, "rev-list", "--count", APPROVED), "1")


class ApprovingInOneRepoTest(ApprovingTest):
    SELF = True


class OutOfReachTest(ApprovingCase):
    async def test_a_remote_out_of_reach_is_told_and_the_page_can_be_sent_again(self):
        """AC7"""
        self.asks()
        app = self.open()
        async with app.run_test(size=(100, 50)) as pilot:
            await self.opens(pilot)
            git(self.main, "remote", "set-url", "origin", str(self.tmp / "nowhere.git"))
            await self.answers(pilot, "y")
            await self.sees(pilot, "Not approved: can't read origin", READY)
            await pilot.press("escape", "enter")
            await self.sees(pilot, "Can't be approved now", "can't read origin")
            self.assertIsNone(self.sha(APPROVED))
            git(self.main, "remote", "set-url", "origin", str(self.remote))
            await self.sees(pilot, READY)
            await self.answers(pilot, "y")
            await self.sees(pilot, "approved, plyline wait has to run again")


if __name__ == "__main__":
    unittest.main()
