"""Dragging the window to another size: every page fills it, and what the person looks at stays where it was"""
import re
import unittest

from scene import (HOUR, MINUTE, Watch, ago, agent, base, ended, look, merge, press, task)
from rich.cells import cell_len
from test_looks import pieces
from textual.events import MouseScrollDown, MouseScrollUp

SIZES = ((100, 30), (60, 14), (160, 40), (220, 55), (60, 14), (100, 30), (220, 55), (160, 40), (100, 30))
LONG = "a rather long text that says one thing after another " * 9


async def resize(pilot, size):
    await pilot.resize_terminal(*size)
    await pilot.pause()
    await pilot.pause()


async def wheel(pilot, watch, event):
    watch.app.canvas.post_message(event(watch.app.canvas, 5, 5, 0, 1, 0, shift=False, meta=False, ctrl=False))
    await pilot.pause()


class ResizeTest(unittest.IsolatedAsyncioTestCase):
    def assertFills(self, watch, size):
        self.assertEqual(({cell_len(line) for line in watch.lines}, len(watch.lines)), ({size[0]}, size[1]))

    async def test_the_main_page_fills_every_size_to_its_last_column(self):
        watch = Watch(look([task()], agents=[agent()], bases=[base(merge())]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            for size in (*SIZES, (320, 70)):
                await resize(pilot, size)
                self.assertFills(watch, size)
                right = {cell_len(line.rstrip()) for line in watch.lines if line.startswith(("╔", "║", "╚"))}
                self.assertEqual(max(right), size[0])

    async def test_the_pages_about_one_thing_fill_every_size(self):
        pages = {"task": dict(tasks=[task(status=LONG)], agents=[agent()]),
                 "done": dict(bases=[base(merge())]),
                 "agent": dict(agents=[agent(branch=None, action=LONG)])}
        for name, given in pages.items():
            watch = Watch(look(**given))
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await press(pilot, "enter")
                self.assertIn("Esc back", watch.lines[-1])
                for size in SIZES:
                    with self.subTest(page=name, size=size):
                        await resize(pilot, size)
                        self.assertFills(watch, size)
                        # The state stands at the right end, and one column stays free
                        at, state = [piece[:2] for piece in pieces(watch.app, 2) if piece[-1]][-1]
                        self.assertEqual(at + cell_len(state), size[0] - 1)
                        for line in watch.lines:
                            if line.startswith(" ═ Events ═"):
                                self.assertEqual(cell_len(line.rstrip()), size[0] - 1)

    async def test_the_pages_before_the_first_read_use_the_whole_width(self):
        words = " ".join(f"word{n}" for n in range(60))
        watch = Watch(look(board=None, read_at=None, target=None, trouble=words))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            for size in SIZES:
                await resize(pilot, size)
                self.assertFills(watch, size)
                widest = max(cell_len(line.rstrip()) for line in watch.lines if "word" in line)
                self.assertGreater(widest, size[0] - 12, size)
            watch.now += 5
            await watch.show(pilot, look(board=None, read_at=None, target=None))
            for size in SIZES:
                await resize(pilot, size)
                self.assertFills(watch, size)
                self.assertIn("Reading the tasks", watch.text)

    async def test_a_window_that_was_too_small_for_a_while_changes_nothing(self):
        watch = Watch(look([task(f"feat/t{n:02}", f"Task {n:02}") for n in range(40)]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, *["j"] * 30, *["k"] * 4)
            before = watch.lines
            await resize(pilot, (59, 13))
            self.assertIn("60x14 or more", " ".join(watch.text.split()))
            await resize(pilot, (100, 30))
            self.assertEqual(watch.lines, before)


class ScrollTest(unittest.IsolatedAsyncioTestCase):
    async def test_the_list_and_its_selection_are_as_before_at_the_same_size(self):
        watch = Watch(look([task(f"feat/t{n:02}", f"Task {n:02}") for n in range(40)]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, *["j"] * 30, *["k"] * 8)
            before = watch.lines
            for size in SIZES:
                await resize(pilot, size)
                self.assertIn("Task 22", watch.selected[0])
                watch.app.draw()
                if size == (100, 30):
                    self.assertEqual(watch.lines, before)

    async def test_the_first_visible_row_stays_as_long_as_the_selected_one_fits_below_it(self):
        def first():
            return next(re.search(r"Task \d\d", line)[0] for line in watch.lines if re.search(r"idle +\[Task", line))

        watch = Watch(look([task(f"feat/t{n:02}", f"Task {n:02}") for n in range(60)]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, *["pagedown"] * 3, *["pageup"] * 2, *["j"] * 3)
            top = first()
            self.assertEqual(top, "Task 15")
            for size in ((160, 40), (100, 26), (60, 24), (100, 30)):
                await resize(pilot, size)
                self.assertEqual(first(), top, size)
                self.assertIn("Task 18", watch.selected[0])

    async def test_a_done_row_that_a_small_window_folds_away_is_selected_again_after_it(self):
        watch = Watch(look([task(f"feat/t{n}", f"Task {n}") for n in range(8)], bases=[base(merge())]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, *["j"] * 8)
            self.assertIn("Search", watch.selected[0])
            await resize(pilot, (60, 14))
            self.assertNotIn("Search", watch.selected[0])
            await resize(pilot, (100, 30))
            self.assertIn("Search", watch.selected[0])
            # A key acts on the row that shows as selected, which is then the one the person chose
            await resize(pilot, (60, 14))
            await press(pilot, "k")
            self.assertIn("Task 6", watch.selected[0])
            await resize(pilot, (100, 30))
            self.assertIn("Task 6", watch.selected[0])

    async def test_a_key_in_a_window_that_is_too_small_does_not_choose_what_an_earlier_size_showed(self):
        watch = Watch(look([task(f"feat/t{n}", f"Task {n}") for n in range(8)], bases=[base(merge())]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, *["j"] * 8)
            await resize(pilot, (60, 14))
            self.assertNotIn("Search", watch.selected[0])
            await resize(pilot, (50, 10))
            await press(pilot, "x")
            await resize(pilot, (100, 30))
            self.assertIn("Search", watch.selected[0])

    async def test_a_page_about_one_task_keeps_its_first_visible_item(self):
        agents = [agent(f"a{n}", description=f"Job {n:02}", started=ago(n * MINUTE)) for n in range(1, 60)]
        watch = Watch(look([task(status=LONG)], agents=agents))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter", *["pagedown"] * 2)
            while "Job" not in watch.lines[2]:
                await press(pilot, "j")
            before, job = watch.lines, re.search(r"Job \d\d", watch.lines[2])[0]
            for size in SIZES:
                await resize(pilot, size)
                self.assertIn(job, watch.lines[2], size)
                watch.app.draw()
                self.assertIn(job, watch.lines[2], size)
                if size == (100, 30):
                    self.assertEqual(watch.lines, before)
            await resize(pilot, (60, 14))
            await press(pilot, "j", "j")
            following = re.search(r"Job \d\d", watch.lines[2])[0]
            self.assertNotEqual(following, job)
            await resize(pilot, (160, 40))
            self.assertIn(following, watch.lines[2])

    async def test_the_wheel_begins_at_what_shows(self):
        agents = [agent(f"a{n}", description=f"Job {n:02}", started=ago(n * MINUTE)) for n in range(1, 60)]
        watch = Watch(look([task(f"feat/t{n}", f"Task {n}") for n in range(8)], bases=[base(merge())]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, *["j"] * 8)
            await resize(pilot, (60, 14))
            await wheel(pilot, watch, MouseScrollUp)
            self.assertIn("Task 6", watch.selected[0])
            await resize(pilot, (100, 30))
            self.assertIn("Task 6", watch.selected[0])
        watch = Watch(look([task(status=LONG)], agents=agents))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter", *["pagedown"] * 2)
            await resize(pilot, (60, 14))
            second = watch.lines[3]
            await wheel(pilot, watch, MouseScrollDown)
            self.assertEqual(watch.lines[2], second)

    async def test_a_selected_task_that_merges_and_is_delivered_leaves_the_done_row_next_to_it(self):
        tasks = [task(f"feat/t{n}", f"Task {n}") for n in range(3)]
        merges = [merge("feat/t1", "m1", ago(MINUTE), "Task 1"), merge("feat/d", "m2", ago(HOUR), "Older")]
        watch = Watch(look(tasks, bases=[base(merges[1])]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "j")
            await resize(pilot, (100, 32))
            left = [tasks[0], tasks[2]]
            await watch.show(pilot, look(left, bases=[base(*merges)]))
            self.assertRegex(watch.selected[0], r"> \[Task 1\] .*feat/t1")
            await watch.show(pilot, look(left, bases=[base(merges[1])]))
            self.assertIn("Older", watch.selected[0])

    async def test_the_row_selected_instead_of_a_lost_one_is_followed_when_it_merges(self):
        tasks = [task(f"feat/t{n}", f"Task {n}") for n in range(4)]
        for too_small in (False, True):
            watch = Watch(look(tasks))
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await press(pilot, "j")
                await resize(pilot, (100, 32))
                await watch.show(pilot, look([tasks[0], *tasks[2:]]))
                self.assertIn("Task 2", watch.selected[0])
                if too_small:
                    await resize(pilot, (50, 10))
                await watch.show(pilot, look([tasks[0], tasks[3]], bases=[
                    base(merge("feat/t2", "m2", ago(MINUTE), "Task 2"))]))
                if too_small:
                    await resize(pilot, (100, 32))
                self.assertRegex(watch.selected[0], r"> \[Task 2\] .*feat/t2")

    async def test_a_long_text_goes_on_at_the_same_words_with_other_line_lengths(self):
        agents = [agent(f"a{n}", description=f"Job {n:02}", started=ago(n * MINUTE)) for n in range(1, 60)]
        words = " ".join(f"w{n:04}" for n in range(160))
        watch = Watch(look([task(status=words)], agents=agents))
        async with watch.app.run_test(size=(60, 14)) as pilot:
            await press(pilot, "enter")
            while "w0080" not in watch.lines[2]:
                await press(pilot, "j")
            for size in ((100, 14), (160, 20), (60, 14)):
                await resize(pilot, size)
                found = [int(n) for n in re.findall(r"w(\d+)", watch.lines[2])]
                # Up to a line off, as the lines don't break at the same words
                self.assertLessEqual(found[0] - len(found), 80, size)
                self.assertGreaterEqual(found[-1] + len(found), 80, size)

    async def test_the_middle_of_a_long_text_stays_in_view(self):
        words = " ".join(f"w{n:04}" for n in range(160))
        watch = Watch(look([task(changed=ago(3 * HOUR))], [ended(2, words)]))
        async with watch.app.run_test(size=(60, 14)) as pilot:
            await press(pilot, "enter")
            while "w0080" not in watch.lines[2]:
                await press(pilot, "j")
            top = int(re.search(r"w(\d+)", watch.lines[2])[1])
            for size in ((100, 14), (160, 40), (60, 14)):
                await resize(pilot, size)
                seen = [int(n) for n in re.findall(r"w(\d+)", watch.text)]
                self.assertLessEqual(min(seen), top + 10, size)
                self.assertGreaterEqual(max(seen), top, size)
            self.assertEqual(int(re.search(r"w(\d+)", watch.lines[2])[1]), top)


if __name__ == "__main__":
    unittest.main()
