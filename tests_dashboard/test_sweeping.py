"""The light that runs along with a task that moves between In progress and Merge"""
import os
import unittest
from unittest import mock

from scene import NOW, Watch, ago, base, checking, ended, held, look, merge, press, task, waiting
from plyline.dashboard.drawing import BACKGROUND, GREEN, PURPLE, RED, SELECTED, mix
from test_drawing import luminance
from test_looks import pieces
from test_motion import LANDED, SIZES, MotionTest, row
from test_resizing import resize, wheel
from textual.events import MouseScrollDown

OTHERS = [task(f"feat/t{n}", f"Task {n}") for n in range(3)]


def going(stage, *others, **given):
    """A task in that stage, first of all, next to others"""
    more = {"queued": dict(waits=[waiting()]), "coding": {},
            "checking": dict(waits=[checking(since=ago(1))], locks=[held()]),
            "failed": dict(waits=[ended(2, "check failed: make test", since=NOW)])}[stage]
    return look([task(), *(others or OTHERS)], **{"bases": [base(merge())], **more, **given})


def strongest(color):
    """Which of its three parts tells purple, red and green apart"""
    parts = [int(color[at:at + 2], 16) for at in (1, 3, 5)]
    return parts.index(max(parts))


class SweepTest(MotionTest):
    def light(self, watch, color):
        """{line: how bright} of those lit in this color or a darker shade of it"""
        found = {y: self.behind(watch, y) for y in range(watch.app.canvas.size.height)}
        return {y: luminance(behind) for y, behind in found.items()
                if behind not in (None, BACKGROUND, SELECTED) and strongest(behind) == strongest(color)}

    def behind(self, watch, y):
        """The color behind the end of the line in the left column"""
        width = watch.app.page.rows_width if watch.app.page else 99
        return [background for at, *_, background in pieces(watch.app, y) if at < width - 2][-1]

    def shows(self, watch, text="[Login]"):
        """Whether a row has it, and not only an event"""
        width = watch.app.page.rows_width if watch.app.page else 0
        above = "\n".join(line[:width] for line in watch.lines).partition("═ Combat log")[0]
        return text in above

    async def test_it_runs_to_merge_where_the_row_shows_as_it_arrives(self):
        """AC48"""
        watch = Watch(going("queued"))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "j")
            source = row(watch)
            await watch.show(pilot, going("checking"))
            heads = []
            for hundredths in range(0, 45, 5):
                self.at(watch, NOW + hundredths / 100)
                self.assertFalse(self.shows(watch), hundredths)
                light = self.light(watch, PURPLE)
                heads.append(max(light, key=light.get))
                self.assertLessEqual(len(light), 5)
            self.assertEqual(heads[0], source)
            self.assertEqual(heads, sorted(heads))
            self.at(watch, NOW + LANDED)
            target = row(watch)
            self.assertLessEqual(target - heads[-1], 2)
            self.assertEqual(self.behind(watch, target), mix(PURPLE, 0.85))
            self.assertIn(target - 1, self.light(watch, PURPLE))
            self.at(watch, NOW + LANDED + 0.5)
            self.assertEqual(self.behind(watch, target), mix(PURPLE, 0.425))
            self.assertEqual({y for y in range(len(watch.lines)) if self.behind(watch, y) not in (None, BACKGROUND)}
                             - {target}, {source, source + 1})  # the selected row, which came up in its place
            self.at(watch, NOW + LANDED + 1)
            self.assertEqual(self.behind(watch, target), None)

    async def test_it_runs_back_up_in_red_when_the_check_fails(self):
        """AC48"""
        for code in (2, 4, 5):
            watch = Watch(going("checking"))
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                source = row(watch)
                await watch.show(pilot, going("failed", waits=[ended(code, "it ended", since=NOW)]))
                heads = []
                for hundredths in range(0, 45, 5):
                    self.at(watch, NOW + hundredths / 100)
                    self.assertFalse(self.shows(watch))
                    self.assertFalse(self.shows(watch, "it ended"))
                    light = self.light(watch, RED)
                    heads.append(max(light, key=light.get))
                self.assertEqual(heads[0], source)
                self.assertEqual(heads, sorted(heads, reverse=True))
                self.at(watch, NOW + LANDED)
                self.assertLess(row(watch), heads[-1])
                self.assertIn("it ended", watch.lines[row(watch) + 1])
                self.assertEqual(self.behind(watch, row(watch)), mix(RED, 0.85))

    async def test_a_merge_lights_up_where_it_is(self):
        """AC48"""
        watch = Watch(going("checking"))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            y = row(watch)
            await watch.show(pilot, look(OTHERS, bases=[base(merge("feat/login", "m2", NOW, "Login"), merge())]))
            self.assertEqual(row(watch), y)
            self.assertEqual(self.behind(watch, y), mix(GREEN, 0.85))
            self.assertEqual(list(self.light(watch, GREEN)), [y])

    async def test_all_can_be_read_while_frames_steps_and_the_box_beside_stay_as_they_are(self):
        """AC48"""
        for size in SIZES:
            for keys in ("", "jj"):
                for before, after in (("queued", "checking"), ("checking", "failed")):
                    watch, still = Watch(going(before)), Watch(going(before), at_rest=True)
                    async with still.app.run_test(size=size) as pilot:
                        await press(pilot, *keys)
                        await still.show(pilot, going(after))
                        rest = [pieces(still.app, y) for y in range(size[1])]
                    async with watch.app.run_test(size=size) as pilot:
                        await press(pilot, *keys)
                        await watch.show(pilot, going(after))
                        width = watch.app.page.rows_width
                        for moment in range(0, 24):
                            self.at(watch, NOW + moment / 15)
                            self.assertReadable(watch, (size, after, moment))
                            for y in range(1, size[1]):
                                now = pieces(watch.app, y)
                                self.assertEqual([piece for piece in now if piece[0] >= width],
                                                 [piece for piece in rest[y] if piece[0] >= width])
                                was = {piece[0]: piece[2] for piece in rest[y]}
                                for at, text, color, *_ in now:
                                    if text.strip("■ ") == "" and "■" in text or text[:1] in "╔╚":
                                        self.assertEqual(color, was[at], (size, moment, y, text))

    async def test_without_a_place_to_start_from_or_to_go_to_what_shows_lights_up_at_once(self):
        """AC48"""
        many = [task(f"feat/t{n:02}", f"Task {n:02}") for n in range(20)]
        asking = [task(f"feat/ask{n}", f"Ask {n}") for n in range(9)]
        asked = [ended(10, "removes 2 tests", one.branch) for one in asking]
        # Scrolled out of sight, on another page, and in the one line that is left of Merge
        for size, others, asks, keys in (((100, 20), many, [], ["j"] * 20), ((100, 30), many[:3], [], ["enter"]),
                                         ((60, 14), asking, asked, [])):
            watch = Watch(going("queued", *others, waits=[waiting(), *asks]))
            async with watch.app.run_test(size=size) as pilot:
                await press(pilot, *keys)
                self.assertFalse(self.shows(watch) and not watch.app.detail and not asks)
                await watch.show(pilot, going("checking", *others, waits=[checking(since=ago(1)), *asks]))
                if watch.app.detail:
                    await press(pilot, "escape")
                self.assertIn("[Login]  checking", watch.text)
                self.assertEqual(list(self.light(watch, PURPLE)), [] if asks else [row(watch)])

    async def test_whatever_the_person_does_meanwhile_shows_the_row_at_once(self):
        """AC48"""
        async def click(pilot, watch):
            await pilot.click(offset=(20, 3))

        async def scroll(pilot, watch):
            await wheel(pilot, watch, MouseScrollDown)

        async def drag(pilot, watch):
            await resize(pilot, (120, 26))

        def key(*names):
            return lambda pilot, watch: press(pilot, *names)

        for act in (key("j"), key("e"), key("x"), key("m"), key("enter", "escape"), click, scroll, drag):
            for before, after in (("queued", "checking"), ("checking", "failed")):
                watch = Watch(going(before))
                async with watch.app.run_test(size=(100, 30)) as pilot:
                    await pilot.pause()
                    await watch.show(pilot, going(after))
                    self.at(watch, NOW + 0.2)
                    self.assertFalse(self.shows(watch))
                    await act(pilot, watch)
                    self.assertTrue(self.shows(watch))
                    self.at(watch, NOW + 2)
                    self.assertTrue(self.shows(watch))

    async def test_another_look_meanwhile_lets_it_go_on_to_where_the_row_is_then(self):
        """AC48"""
        watch = Watch(going("queued"))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await watch.show(pilot, going("checking"))
            self.at(watch, NOW + 0.2)
            await watch.show(pilot, going("checking", *OTHERS[:2]))
            self.assertFalse(self.shows(watch))
            self.at(watch, NOW + LANDED)
            self.assertEqual(self.behind(watch, row(watch)), mix(PURPLE, 0.85, SELECTED))

    async def test_a_task_that_goes_on_meanwhile_is_never_left_out(self):
        """AC48"""
        for after in ("coding", "failed", "merged"):
            watch = Watch(going("queued"))
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await watch.show(pilot, going("checking"))
                self.at(watch, NOW + 0.2)
                merged = look(OTHERS, bases=[base(merge("feat/login", "m2", NOW, "Login"), merge())])
                await watch.show(pilot, merged if after == "merged" else going(after))
                self.assertEqual(self.shows(watch), after != "failed")
                self.assertEqual(self.light(watch, PURPLE), {})
                self.at(watch, NOW + 0.2 + LANDED)
                self.assertTrue(self.shows(watch))

    async def test_several_that_move_at_once_each_have_their_own(self):
        """AC48"""
        def both(first, second):
            tasks = [task(), task("feat/next", "Next", base="next"), *OTHERS]
            waits, locks = [], []
            for name, into, stage in (("feat/login", "plyline/beta", first), ("feat/next", "next", second)):
                waits.append({"queued": waiting(name), "checking": checking(name, since=ago(1)),
                              "failed": ended(2, "check failed: make test", name, since=NOW)}[stage])
                locks += [held(name, name=into)] if stage == "checking" else []
            return look(tasks, waits, locks=locks, bases=[base(merge()), base(merge("feat/d", "m3"), name="next")])

        for size in SIZES[1:]:
            watch = Watch(both("queued", "checking"))
            async with watch.app.run_test(size=size) as pilot:
                await pilot.pause()
                await watch.show(pilot, both("checking", "failed"))
                seen = set()
                for moment in range(24):
                    self.at(watch, NOW + moment / 15)
                    self.assertReadable(watch, (size, moment))
                    for name in ("[Login]", "[Next]"):
                        self.assertEqual(self.shows(watch, name), moment / 15 >= LANDED)
                    seen |= {color for color in (PURPLE, RED) if self.light(watch, color)}
                self.assertEqual(seen, {PURPLE, RED})

    async def test_nothing_moves_without_motion_without_colors_or_at_the_start(self):
        """AC48"""
        for environ, at_rest in (({}, True), ({"NO_COLOR": "1"}, False)):
            with mock.patch.dict(os.environ, environ):
                watch = Watch(going("queued"), at_rest=at_rest)
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                for stage in ("checking", "failed"):
                    await watch.show(pilot, going(stage))
                    self.assertTrue(self.shows(watch))
        for stage in ("checking", "failed"):
            watch = Watch(going(stage))
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                self.assertTrue(self.shows(watch))
                self.assertEqual((self.light(watch, PURPLE), self.light(watch, RED)), ({}, {}))

    async def test_a_clock_that_is_set_back_or_jumps_ahead_does_not_hide_the_row(self):
        """AC48"""
        for passed in (0.2, 0.5):
            for jump in (-3600, -1, 3600):
                watch = Watch(going("queued"))
                async with watch.app.run_test(size=(100, 30)) as pilot:
                    await pilot.pause()
                    await watch.show(pilot, going("checking"))
                    self.at(watch, NOW + passed)
                    for later in (0, 0.2, 1, 3600):
                        self.at(watch, NOW + jump + later)
                        self.assertTrue(self.shows(watch))
                        self.assertLessEqual(set(self.light(watch, PURPLE)), {row(watch)})
                    self.assertEqual(self.light(watch, PURPLE), {})


if __name__ == "__main__":
    unittest.main()
