"""What rings and lights up when the person is needed or a stage is cleared, and the merges counted in a row"""
import os
import re
import unittest
from dataclasses import replace
from unittest import mock

from scene import (APPROVE, BASE, HOUR, MINUTE, NOW, Delivery, Watch, ago, agent, base, checking, ended, held, look,
                   merge, press, task)
from plyline.dashboard.board import KEEP_EVENTS, merge_events
from plyline.dashboard.drawing import BACKGROUND, GOLD, ORANGE, TEXT
from rich.cells import cell_len
from test_looks import look_of, pieces
from test_resizing import resize

SIZES = ((60, 14), (100, 30), (160, 40), (220, 55))
TRY = f"Try them, then ask your agent in the conversation to deliver {BASE} to main"


def asking(branch="feat/login", since=ago(5 * MINUTE)):
    return ended(10, f"{branch} removes more tests than it adds", branch, since)


def merges(count):
    """The newest first, a minute apart, the last of them a minute ago"""
    return [merge(f"feat/t{n}", f"m{n}", ago((count - n) * MINUTE), f"Task {n}")
            for n in reversed(range(count))]


class GameTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patched = mock.patch("plyline.dashboard.screen.Dashboard.bell")
        self.bell = patched.start()
        self.addCleanup(patched.stop)

    def rings(self):
        """How often it rang since this was last asked"""
        count = self.bell.call_count
        self.bell.reset_mock()
        return count

    def at(self, watch, moment):
        watch.now = moment
        watch.app.draw()

    def framed(self, watch, name="Login"):
        """Whether the row that asks is lit, which it is from one end to the other or not at all"""
        row = next(y for y, line in enumerate(watch.lines) if f"[{name}]" in line)
        inside = [piece for piece in pieces(watch.app, row)
                  if 2 <= piece[0] < watch.app.page.rows_width - 2 and piece[1].strip() != "approval"]
        found = {background == GOLD for *_, background in inside}
        self.assertEqual(len(found), 1, inside)
        return found.pop()

    def lit(self, watch, y):
        """The columns the light on something merged covers"""
        return [at for at, text, _, _, background in pieces(watch.app, y)
                if background in (GOLD, ORANGE) and text.strip() != "approval"]

    def banners(self, watch):
        return [y for y, line in enumerate(watch.lines) if "QUEST COMPLETE" in line]

    def moving(self, watch):
        """Whether anything on the screen is lit"""
        return any(self.lit(watch, y) for y in range(watch.app.canvas.size.height))


class ApprovalTest(GameTest):
    async def test_it_rings_each_time_a_task_comes_to_need_an_approval(self):
        watch = Watch(look([task()]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertEqual(self.rings(), 0)
            await watch.show(pilot, look([task()], [asking()]))
            self.assertEqual(self.rings(), 1)
            for _ in range(3):
                watch.now += 1
                await watch.show(pilot, look([task()], [asking()], now=watch.now))
            self.assertEqual(self.rings(), 0)
            await watch.show(pilot, look([task()], [checking()], locks=[held()]))
            self.assertEqual(self.rings(), 0)
            await watch.show(pilot, look([task()], [asking(since=NOW + 3)]))
            self.assertEqual(self.rings(), 1)

    async def test_several_at_once_ring_once_and_a_later_one_rings_again(self):
        tasks = [task(f"feat/t{n}", f"Task {n}") for n in range(3)]
        watch = Watch(look(tasks))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await watch.show(pilot, look(tasks, [asking("feat/t0"), asking("feat/t1")]))
            self.assertEqual(self.rings(), 1)
            await watch.show(pilot, look(tasks, [asking(f"feat/t{n}") for n in range(3)]))
            self.assertEqual(self.rings(), 1)

    async def test_the_frame_flashes_yellow_for_two_seconds_and_the_text_stays(self):
        watch = Watch(look([task()]))
        for size in SIZES:
            async with watch.app.run_test(size=size) as pilot:
                await pilot.pause()
                watch.now = NOW
                await watch.show(pilot, look([task()]))
                await watch.show(pilot, look([task()], [asking()]))
                still, seen = watch.lines[1:], []
                for tenths in range(20):
                    self.at(watch, NOW + tenths / 10 + 0.01)
                    seen.append(self.framed(watch))
                    self.assertEqual(watch.lines[1:], still)
                    # What to read is never lit, so it stays as easy to read
                    y = next(y for y, line in enumerate(watch.lines) if APPROVE in line)
                    self.assertEqual(self.lit(watch, y), [])
                self.assertEqual({seen[0], seen[-1]}, {True})
                self.assertIn(False, seen)
                # Three times in the two seconds: more often than three a second can harm people
                self.assertEqual(sum(now and not before for before, now in zip([False, *seen], seen)), 3)
                self.at(watch, NOW + 2)
                self.assertFalse(self.framed(watch))
            watch = Watch(look([task()]))

    async def test_what_the_flash_covers_can_be_read(self):
        tasks = [task(f"feat/t{n}", f"Task {n}") for n in range(12)]
        watch = Watch(look(tasks))
        async with watch.app.run_test(size=(80, 16)) as pilot:
            await pilot.pause()
            await watch.show(pilot, look(tasks, [asking(f"feat/t{n}") for n in range(12)]))
            self.assertRegex(watch.text, r"\+\d+ more need you")
            for y in range(2, 6):
                self.assertTrue(self.lit(watch, y))
                self.assertEqual({color for *_, color, _, background in pieces(watch.app, y) if background == GOLD},
                                 {BACKGROUND})

    async def test_each_row_flashes_for_its_own_two_seconds(self):
        tasks = [task("feat/a", "First"), task("feat/b", "Second")]
        watch = Watch(look(tasks))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await watch.show(pilot, look(tasks, [asking("feat/a")]))
            watch.now = NOW + 1.5
            await watch.show(pilot, look(tasks, [asking("feat/a"), asking("feat/b")]))
            seen = []
            for moment in (1.55, 1.75, 1.95, 2.05, 2.35, 3.45, 3.55):
                self.at(watch, NOW + moment)
                seen.append((self.framed(watch, "First"), self.framed(watch, "Second")))
            self.assertEqual(seen, [(False, True), (True, True), (True, False), (False, False), (False, True),
                                    (False, True), (False, False)])

    async def test_what_already_waited_at_the_start_neither_rings_nor_flashes(self):
        tasks = [task(), task("feat/cart", "Cart")]
        watch = Watch(look(tasks, [asking()]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await watch.show(pilot, look(tasks, [asking()]))
            self.assertEqual((self.rings(), self.framed(watch)), (0, False))
            await watch.show(pilot, look(tasks, [asking(), asking("feat/cart")]))
            self.assertEqual((self.rings(), self.framed(watch), self.framed(watch, "Cart")), (1, False, True))

    async def test_a_record_that_cannot_be_read_for_a_moment_does_not_make_it_ring_again(self):
        """Only its status says that it waits, as when its plyline wait ran on another machine"""
        waits = look([task(status="waiting: approval")])
        for first in (look([task()]), look(unread=["feat/login"])):
            watch = Watch(first)
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await watch.show(pilot, waits)
                self.assertEqual(self.rings(), 0 if first.board.unread else 1)
                await watch.show(pilot, look(unread=["feat/login"]))
                self.assertNotIn("needs you", watch.text)
                await watch.show(pilot, waits)
                self.assertEqual(self.rings(), 0)

    async def test_it_rings_on_a_tasks_own_page_too(self):
        watch = Watch(look([task()]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await press(pilot, "enter")
            await watch.show(pilot, look([task()], [asking()]))
            self.assertEqual(self.rings(), 1)


class StageClearTest(GameTest):
    async def test_the_last_merge_clears_the_stage_until_it_is_delivered(self):
        for size in SIZES:
            with self.subTest(size=size):
                watch = Watch(look([task("feat/t7", "Task 7")], bases=[base(*merges(7))]))
                async with watch.app.run_test(size=size) as pilot:
                    await pilot.pause()
                    self.assertEqual(self.banners(watch), [])
                    await watch.show(pilot, look(bases=[base(*merges(8))]))
                    self.assertEqual(self.rings(), 1)
                    [y] = self.banners(watch)
                    self.assertIn("? QUEST COMPLETE  8 tasks merged", watch.lines[y])
                    self.assertIn("deliver", " ".join(watch.lines[y + 1:y + 3]))
                    still, seen = watch.lines[1:], []
                    for passed in (0.2, 0.6, 1, 1.4, 1.8):
                        self.at(watch, NOW + passed)
                        self.assertEqual(watch.lines[1:], still)
                        seen.append(self.lit(watch, y)[0])
                    self.assertEqual(seen, sorted(set(seen)))
                    for moment in (NOW + 2, NOW + HOUR):
                        self.at(watch, moment)
                        self.assertFalse(self.moving(watch))
                        self.assertEqual(self.banners(watch), [y])
                    self.assertEqual(look_of(watch.app, "QUEST COMPLETE  8 tasks merged"), (GOLD, True))
                    watch.now = NOW
                    await watch.show(pilot, look(bases=[base()]))
                    self.assertEqual((self.banners(watch), self.rings()), ([], 0))
                    self.assertNotIn("needs you", watch.text)

    async def test_a_new_task_takes_the_banner_away_and_its_merge_brings_it_back(self):
        watch = Watch(look([task("feat/t1", "Task 1")], bases=[base(*merges(1))]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await watch.show(pilot, look(bases=[base(*merges(2))]))
            self.assertEqual((len(self.banners(watch)), self.rings()), (1, 1))
            await watch.show(pilot, look([task("feat/t2", "Task 2")], bases=[base(*merges(2))]))
            self.assertEqual((self.banners(watch), self.rings()), ([], 0))
            await watch.show(pilot, look(bases=[base(*merges(3))]))
            self.assertIn("? QUEST COMPLETE  3 tasks merged", watch.text)
            self.assertEqual(self.rings(), 1)

    async def test_a_task_that_came_and_merged_between_two_reads_clears_the_stage_again(self):
        watch = Watch(look(bases=[base(*merges(2))]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            watch.now += HOUR
            newer = merge("feat/quick", "m9", NOW + MINUTE, "Quick")
            await watch.show(pilot, look(bases=[base(newer, *merges(2))], now=watch.now))
            self.assertEqual(self.rings(), 1)
            await watch.show(pilot, look(bases=[base(newer, *merges(2))], now=watch.now))
            self.assertEqual(self.rings(), 0)

    async def test_a_stage_that_was_clear_at_the_start_shows_without_a_sound_or_a_light(self):
        watch = Watch(look(bases=[base(*merges(2))]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await watch.show(pilot, look(bases=[base(*merges(2))]))
            self.assertEqual((len(self.banners(watch)), self.rings(), self.moving(watch)), (1, 0, False))
            self.assertIn(TRY, " ".join(watch.text.replace("║", " ").split()))

    async def test_a_base_that_cannot_be_read_for_a_moment_does_not_make_it_ring_again(self):
        unread, clear = look(bases=[base(delivery=Delivery.UNREAD)]), look(bases=[base(*merges(2))])
        for first in (clear, unread):
            watch = Watch(first)
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                for given in (unread, clear, unread, clear):
                    await watch.show(pilot, given)
                self.assertEqual((len(self.banners(watch)), self.rings(), self.moving(watch)), (1, 0, False))

    async def test_another_task_that_cannot_be_read_for_a_moment_does_not_make_it_ring_again(self):
        """It may be of any base, so none counts as ready to deliver until it can"""
        other = task("feat/n", "Next", base="next")
        both = [base(*merges(2)), base(name="next")]
        clear, unread = look([other], bases=both), look(unread=["feat/n"], bases=both)
        for first, rings in ((clear, 0), (look([other, task("feat/t1", "Task 1")], bases=[base(*merges(1)), both[1]]),
                                          1)):
            watch = Watch(first)
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await watch.show(pilot, clear)
                self.assertEqual(self.rings(), rings)
                watch.now += 5
                for given in (unread, clear, unread, clear):
                    await watch.show(pilot, given)
                    self.assertEqual(len(self.banners(watch)), given is clear)
                self.assertEqual((self.rings(), self.moving(watch)), (0, False))

    async def test_a_new_task_that_could_not_be_read_at_first_lets_its_merge_ring(self):
        clear = look(bases=[base(*merges(2))])
        watch = Watch(clear)
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await watch.show(pilot, look(unread=["feat/t2"], bases=[base(*merges(2))]))
            await watch.show(pilot, look([task("feat/t2", "Task 2")], bases=[base(*merges(2))]))
            self.assertEqual(self.rings(), 0)
            await watch.show(pilot, look(bases=[base(*merges(3))]))
            self.assertEqual(self.rings(), 1)

    async def test_an_approval_and_a_cleared_stage_at_once_ring_once(self):
        tasks = [task("feat/t1", "Task 1"), task("feat/n", "Next", base="next")]
        watch = Watch(look(tasks, bases=[base(*merges(1)), base(name="next")]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await watch.show(pilot, look(tasks[1:], [asking("feat/n")], bases=[base(*merges(2)), base(name="next")]))
            self.assertEqual(self.rings(), 1)
            self.at(watch, NOW + 0.2)
            self.assertTrue(self.framed(watch, "Next"))
            self.assertTrue(self.lit(watch, self.banners(watch)[0]))

    async def test_each_base_that_can_be_delivered_has_its_own_banner(self):
        both = [base(*merges(2)), base(merge("feat/n", "n1", into="next"), name="next")]
        watch = Watch(look(bases=both))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertRegex(watch.text, rf"\? QUEST COMPLETE  2 tasks merged  {BASE} ")
            self.assertRegex(watch.text, r"\? QUEST COMPLETE  1 task merged  next ")
            self.assertIn("! 2 need you", watch.lines[1])
            await resize(pilot, (60, 14))
            self.assertRegex(watch.text, r"\? QUEST COMPLETE  1 task merged  next ")

    async def test_merges_left_out_of_the_count_and_those_without_a_check_are_told(self):
        given = base(merge(), merge("docs/a", "m2", unchecked=True))._replace(more=True)
        watch = Watch(look(bases=[given]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertIn("? QUEST COMPLETE  at least 2 tasks merged  1 of them without a check", watch.text)


class ComboTest(GameTest):
    """Each step is what one look at the repo finds: the merges so far, and the waits that ended"""
    tasks = [task(f"feat/t{n}", f"Task {n}") for n in range(9)]

    def found(self, done, *waits):
        """done has the seconds after NOW at which the checks of Task 0, Task 1 and so on began"""
        made = [merge(f"feat/t{n}", f"m{n}", NOW + at, f"Task {n}") for n, at in enumerate(done)]
        return look(self.tasks[len(done):], waits, bases=[base(*reversed(made))])

    def combo(self, watch):
        found = re.search(r"Done \d+(?:   x(\d+) COMBO)?", watch.text)
        return int(found[1] or 1) if found else None

    async def combos(self, *steps, first=None, size=(100, 30)):
        watch = Watch(first or self.found([]))
        async with watch.app.run_test(size=size) as pilot:
            await pilot.pause()
            seen = []
            for step in steps:
                await watch.show(pilot, step)
                seen.append(self.combo(watch))
            return seen

    async def test_it_counts_from_the_second_merge_in_a_row_on(self):
        for size in SIZES[1:]:
            self.assertEqual(await self.combos(self.found([1]), self.found([1, 2]), self.found([1, 2]),
                                               self.found([1, 2, 3]), size=size), [1, 2, 2, 3])

    async def test_several_merges_in_one_look_each_count(self):
        self.assertEqual(await self.combos(self.found([1, 2, 3])), [3])

    async def test_a_failed_check_a_conflict_and_a_timeout_end_it(self):
        for code in (2, 5, 4):
            failed = ended(code, "it failed", "feat/t8", NOW + 5)
            with self.subTest(code=code):
                self.assertEqual(await self.combos(self.found([1, 2]), self.found([1, 2], failed),
                                                   self.found([1, 2, 6], failed), self.found([1, 2, 6, 7], failed)),
                                 [2, 1, 1, 2])

    async def test_nothing_else_ends_it(self):
        killed = ended(None, None, "feat/t8", NOW + 5)._replace(phase="checking")
        for wait in (asking("feat/t8", NOW + 5), ended(11, "needs a reason", "feat/t8", NOW + 5),
                     ended(130, "stopped by Ctrl-C", "feat/t8", NOW + 5), killed):
            with self.subTest(wait=wait):
                self.assertEqual(await self.combos(self.found([1, 2]), self.found([1, 2], wait),
                                                   self.found([1, 2, 6], wait)), [2, 2, 3])
        dropped = self.found([1, 2])
        dropped = replace(dropped, board=replace(dropped.board, tasks=dropped.board.tasks[:-1]))
        self.assertEqual(await self.combos(self.found([1, 2]), dropped), [2, 2])

    async def test_merges_and_failures_count_in_the_order_they_happened(self):
        failed = ended(2, "check failed", "feat/t8", NOW + 5)
        self.assertEqual(await self.combos(self.found([1, 2, 6, 7, 8], failed)), [3])
        self.assertEqual(await self.combos(self.found([1, 2, 3], failed)), [1])
        # This machine is read more often than the remote, so a failure can show before an earlier merge
        self.assertEqual(await self.combos(self.found([1, 2]), self.found([1, 2], failed),
                                           self.found([1, 2, 4], failed), self.found([1, 2, 4, 6, 7], failed)),
                         [2, 1, 1, 2])

    async def test_a_merge_in_the_second_of_a_failure_came_after_it(self):
        """git keeps whole seconds, and the next task gets the lock right after a check failed"""
        failed = ended(2, "check failed", "feat/t8", NOW + 5.4)
        self.assertEqual(await self.combos(self.found([1, 5, 6], failed)), [2])

    async def test_what_happened_before_the_start_does_not_count(self):
        failed = ended(2, "check failed", "feat/t8", NOW + 5)
        # The first merge began its check before that failure and landed after it
        self.assertEqual(await self.combos(self.found([1, 2, 4], failed), self.found([1, 2, 4, 6], failed),
                                           first=self.found([1, 2], failed)), [1, 2])

    async def test_nothing_counts_twice_once_newer_events_push_it_out(self):
        failed = ended(2, "check failed", "feat/t8", NOW + 5)
        merged = self.found([1, 2, 6, 7], failed)
        event = merged.board.events[0]
        later = [replace(event, key=f"later:{n}", time=NOW + 20 + n, failure=None) for n in range(KEEP_EVENTS + 10)]
        busy = replace(merged, board=replace(merged.board, events=merge_events(merged.board.events, later)))
        self.assertFalse({event.key for event in merged.board.events} & {event.key for event in busy.board.events})
        again = [replace(busy, board=replace(busy.board)) for _ in range(3)]
        self.assertEqual(await self.combos(merged, *again, merged, *again, self.found([1, 2, 6, 7, 8], failed)),
                         [2] * 8 + [3])

    async def test_it_goes_on_after_a_delivery(self):
        delivered = look(self.tasks[3:], bases=[base(merge("feat/t2", "m2", NOW + 3, "Task 2"))])
        self.assertEqual(await self.combos(self.found([1, 2]), delivered), [2, 3])

    async def test_it_shows_beside_where_the_tasks_are_delivered_to(self):
        watch = Watch(self.found([]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await watch.show(pilot, self.found([1, 2]))
            self.assertRegex(watch.text, r"╔═ Loot   Done 2   x2 COMBO ═+ not in main yet ═╗")
            self.assertEqual(look_of(watch.app, "x2 COMBO"), (TEXT, True))
            await resize(pilot, (60, 16))
            self.assertRegex(watch.text, r"\n Done 2   x2 COMBO  not in main yet")


class EverywhereTest(GameTest):
    before = dict(tasks=[task("feat/t0", "Task 0"), task("feat/t1", "Task 1"), task("feat/n", "Next", base="next")],
                  agents=[agent(branch="feat/n")], bases=[base(), base(name="next")])
    after = dict(tasks=before["tasks"][2:], waits=[asking("feat/n")], agents=before["agents"],
                 bases=[base(*merges(2)), base(name="next")])

    async def test_without_colors_it_rings_and_nothing_moves(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            watch = Watch(look(**self.before))
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await watch.show(pilot, look(**self.after))
                self.assertEqual(self.rings(), 1)
                self.assertIsNone(watch.app.lighting)
                strips = list(watch.app.canvas.strips[1:])
                self.at(watch, NOW + 0.5)
                self.assertEqual(watch.app.canvas.strips[1:], strips)
                self.assertIn("? QUEST COMPLETE  2 tasks merged", watch.text)
                self.assertIn("x2 COMBO", watch.text)

    async def test_a_terminal_without_the_star_gets_ascii(self):
        for encoding in ("ascii", "cp1252", "cp950"):
            watch = Watch(look(**self.before), encoding=encoding)
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await watch.show(pilot, look(**self.after))
                self.at(watch, NOW + 0.5)
                self.assertIn("? QUEST COMPLETE  2 tasks merged", watch.text)
                self.assertEqual({cell_len(line) for line in watch.lines}, {100})

    async def test_the_smallest_window_keeps_its_tasks_and_keys(self):
        for size in SIZES:
            with self.subTest(size=size):
                watch = Watch(look(**self.before))
                async with watch.app.run_test(size=size) as pilot:
                    await pilot.pause()
                    await watch.show(pilot, look(**self.after))
                    for passed in (0.1, 0.5, 1, 1.9, 3):
                        self.at(watch, NOW + passed)
                        self.assertEqual((len(watch.lines), {cell_len(line) for line in watch.lines}),
                                         (size[1], {size[0]}))
                        self.assertRegex(watch.selected[0], r">!  approval +\[Next\]")
                        self.assertIn("! 2 need you", watch.lines[1])
                        self.assertIn(APPROVE, watch.text)
                        self.assertIn("Enter details", watch.lines[-1])
                        self.assertIn("q quit", watch.lines[-1])

    async def test_the_screen_is_drawn_more_often_only_while_something_moves(self):
        watch = Watch(look([task()]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()

            async def drawn():
                with mock.patch.object(watch.app, "draw", wraps=watch.app.draw) as draw:
                    await pilot.pause(0.9)
                return draw.call_count

            await watch.show(pilot, look([task()], [asking()]))
            self.assertGreaterEqual(await drawn(), 5)
            watch.now += 3
            await pilot.pause(0.3)
            self.assertLessEqual(await drawn(), 2)


if __name__ == "__main__":
    unittest.main()
