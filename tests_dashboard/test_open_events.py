"""The list of all events that e opens: the room it gets, what it says it leaves out, and how it scrolls"""
import re
import unittest

from rich.cells import cell_len
from textual.events import MouseScrollDown, MouseScrollUp

from scene import APPROVE, MINUTE, AgentState, Watch, ago, agent, base, ended, look, merge, press, task
from test_quest_log import QuestTest
from test_resizing import resize


def shop(count=8, asks=1, done=9):
    """That many tasks with an agent each, of which some wait for an approval, and that many merges"""
    return dict(tasks=[task(f"feat/t{n:02}", f"Task {n:02}") for n in range(count)],
                agents=[agent(f"a{n}", f"feat/t{n:02}", AgentState.FINISHED, ago((n + 20) * MINUTE), ago(n + 5),
                              f"Work {n:02}") for n in range(count)],
                waits=[ended(10, f"feat/t{n:02} removes 2 tests", f"feat/t{n:02}") for n in range(asks)],
                bases=[base(*[merge(f"feat/d{n:02}", f"m{n}", ago((n + 1) * MINUTE), f"Done {n:02}")
                              for n in range(done)])])


class EventsTest(QuestTest):
    def events(self, watch):
        """(the lines in the box with the events, wherever that stands, what its lower edge says)"""
        lines, width = watch.lines, watch.app.page.rows_width
        top = next((y for y, line in enumerate(lines) if "Events ═" in line), None)
        if top is None:
            return [], ""
        left = lines[top].index("╔═ Combat log")
        end = next(y for y in range(top + 1, len(lines)) if lines[y][left:].startswith("╚"))
        self.assertIn(left, (0, width + 1))
        return [line[left:] for line in lines[top + 1:end]], lines[end][left:]

    def selected(self, watch):
        """Without what stands beside it"""
        return [line[:watch.app.page.rows_width] for line in watch.selected]

    def left_out(self, watch):
        """(how many newer ones, how many older ones the lower edge counts)"""
        _, edge = self.events(watch)
        return tuple(int(found.group(1)) if (found := re.search(rf"(\d+) {which}", edge)) else 0
                     for which in ("newer", "older"))

    async def scroll(self, pilot, watch, event, x, y, times=1):
        for _ in range(times):
            watch.app.canvas.post_message(event(watch.app.canvas, x, y, 0, 1, 0, False, False, False, screen_x=x,
                                                screen_y=y))
        await pilot.pause()
        await pilot.pause()


class OpenTest(EventsTest):
    async def test_they_get_the_room_and_count_what_is_left_out(self):
        for size, least in (((100, 30), 15), ((150, 44), 25), ((180, 30), 25), ((80, 24), 9)):
            for count in (8, 20):
                with self.subTest(size=size, count=count):
                    given = shop(count)
                    watch = await self.seen(size, ["e"], **given)
                    rows, _ = self.events(watch)
                    self.assertGreaterEqual(len(rows), least)
                    every = len(look(**given).board.events)
                    self.assertEqual(self.left_out(watch), (0, every - len(rows)))
                    self.assertRegex(watch.text, r"approval +\[Task 00\]")
                    self.assertIn(APPROVE, watch.text)
                    self.assertIn("Merge lock", watch.text)
                    self.assertEqual(len(watch.selected), 1)

    async def test_the_tasks_keep_some_rows_where_there_is_room(self):
        watch = await self.seen((100, 30), ["e"], **shop(12))
        self.assertGreaterEqual(sum("[Task" in line for line in self.boxes(watch)["In progress"]), 4)

    async def test_the_smallest_window_shows_three_or_does_not_offer_them(self):
        offered = set()
        for count in (0, 1, 13, 20):
            for asks in range(min(count, 12) + 1):
                for more in ({}, dict(trouble="can't read origin", missing=("typo",))):
                    with self.subTest(count=count, asks=asks, more=more):
                        watch = Watch(look(**shop(count, asks), **more))
                        async with watch.app.run_test(size=(60, 14)) as pilot:
                            await pilot.pause()
                            before, offers = watch.lines, "all events" in watch.lines[-1]
                            self.assertEqual("e shows all" in watch.text and not offers, False)
                            offered.add(offers)
                            await press(pilot, "e")
                            self.assertEqual({cell_len(line) for line in watch.lines}, {60})
                            self.assertIn("q quit", watch.lines[-1])
                            if not offers:
                                self.assertEqual(watch.lines, before)
                                continue
                            self.assertGreaterEqual(len(self.events(watch)[0]), 3)
                            self.assertIn("fewer events", watch.lines[-1])
                            self.assertEqual(len(re.findall(r"approval +\[Task", watch.text)), asks)
                            self.assertEqual(APPROVE in watch.text, asks > 0)
                            await press(pilot, "e")
                            self.assertEqual(watch.lines, before)
        self.assertEqual(offered, {True, False})

    async def test_a_window_that_got_too_low_folds_them_and_opens_them_again(self):
        watch = Watch(look(**shop(13, 8)))
        async with watch.app.run_test(size=(100, 40)) as pilot:
            await press(pilot, "e")
            before = watch.lines
            await resize(pilot, (60, 14))
            self.assertEqual(self.events(watch)[0], [])
            self.assertNotIn("events", watch.lines[-1])
            self.assertIn(APPROVE, watch.text)
            await resize(pilot, (100, 40))
            self.assertEqual(watch.lines, before)

    async def test_the_page_keys_scroll_them_to_the_oldest_and_back(self):
        for size in ((60, 14), (100, 30), (180, 20)):
            with self.subTest(size=size):
                given = shop(13)
                watch = Watch(look(**given))
                async with watch.app.run_test(size=size) as pilot:
                    await press(pilot, "e")
                    every, first = len(look(**given).board.events), self.events(watch)[0]
                    selected = self.selected(watch)
                    seen = list(first)
                    for _ in range(every):
                        before = self.left_out(watch)
                        await press(pilot, "pagedown")
                        newer, older = self.left_out(watch)
                        rows = self.events(watch)[0]
                        self.assertEqual(newer + len(rows) + older, every)
                        # None is skipped
                        self.assertLessEqual(newer - before[0], len(rows))
                        seen += rows[len(rows) - (newer - before[0]):] if newer > before[0] else []
                        if not older:
                            break
                    self.assertEqual(self.left_out(watch)[1], 0)
                    self.assertEqual(len(seen), every)
                    self.assertEqual(self.selected(watch), selected)
                    await press(pilot, "pagedown")
                    self.assertEqual(self.left_out(watch)[1], 0)
                    for _ in range(every):
                        await press(pilot, "pageup")
                    self.assertEqual(self.events(watch)[0], first)

    async def test_the_page_keys_select_again_once_they_are_folded(self):
        watch = Watch(look(**shop(13)))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "e", "pagedown", "e")
            selected = self.selected(watch)
            await press(pilot, "pagedown")
            self.assertNotEqual(self.selected(watch), selected)
            await press(pilot, "e")
            self.assertEqual(self.left_out(watch)[0], 0)

    async def test_the_wheel_scrolls_what_it_is_over(self):
        for size in ((100, 30), (180, 20)):
            with self.subTest(size=size):
                watch = Watch(look(**shop(13)))
                async with watch.app.run_test(size=size) as pilot:
                    await press(pilot, "e")
                    selected = self.selected(watch)
                    x = watch.app.page.rows_width + 5 if size[0] == 180 else 5
                    y = next(y for y, line in enumerate(watch.lines) if "Events ═" in line) + 2
                    await self.scroll(pilot, watch, MouseScrollDown, x, y, 3)
                    self.assertEqual(self.left_out(watch)[0], 3)
                    self.assertEqual(self.selected(watch), selected)
                    await self.scroll(pilot, watch, MouseScrollUp, x, y, 2)
                    self.assertEqual(self.left_out(watch)[0], 1)
                    await self.scroll(pilot, watch, MouseScrollDown, 5, 2)
                    self.assertEqual(self.left_out(watch)[0], 1)
                    self.assertNotEqual(self.selected(watch), selected)

    async def test_the_lines_stay_while_new_ones_come_in_above(self):
        watch = Watch(look(**shop(13)))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "e", "pagedown")
            newer, rows = self.left_out(watch)[0], self.events(watch)[0]
            given = shop(13)
            given["agents"].append(agent("z", "feat/t03", started=ago(1), active=ago(0), description="Late"))
            await watch.show(pilot, look(**given))
            self.assertEqual(self.left_out(watch)[0], newer + 1)
            self.assertEqual([row[4:] for row in self.events(watch)[0]], [row[4:] for row in rows])


class BothTest(EventsTest):
    """d and e at the same time"""

    async def test_both_are_open_where_both_fit(self):
        for size in ((100, 30), (150, 44), (180, 30)):
            for keys in (["d", "e"], ["e", "d"]):
                with self.subTest(size=size, keys=keys):
                    watch = await self.seen(size, keys, **shop(13, 1, 30))
                    self.assertGreaterEqual(len(self.events(watch)[0]), 3)
                    self.assertGreaterEqual(sum("[Done" in line for line in self.boxes(watch)["Done"]), 3)
                    self.assertRegex(watch.lines[-1], "d fewer done   e fewer events")
                    self.assertIn(APPROVE, watch.text)
                    self.assertEqual(len(watch.selected), 1)

    async def test_the_events_go_first_where_only_one_fits_and_done_is_not_offered(self):
        watch = Watch(look(**shop(13, 1, 30)))
        async with watch.app.run_test(size=(60, 14)) as pilot:
            await press(pilot, "d")
            opened = watch.lines
            self.assertIn("[Done 00]", watch.text)
            await press(pilot, "e")
            self.assertGreaterEqual(len(self.events(watch)[0]), 3)
            self.assertNotIn(" done", watch.lines[-1])
            self.assertNotIn("d shows them", watch.text)
            before = watch.lines
            await press(pilot, "d")
            self.assertEqual(watch.lines, before)
            await press(pilot, "e")
            self.assertEqual(watch.lines, opened)


if __name__ == "__main__":
    unittest.main()
