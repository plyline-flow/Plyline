"""What moves on the page: rows that light up as a task goes on, breathing lights, fireworks, the light along a task's
steps, and the key that turns all of it off"""
import os
import unittest
from unittest import mock

from scene import (HOUR, MINUTE, NOW, Watch, ago, agent, base, checking, ended, held, look, merge,
                   opened_on, press, task, waiting)
from plyline.dashboard.drawing import (BACKGROUND, BLUE, DIM, FRAME, GOLD, GREEN, PURPLE, RED, SELECTED,
                                       SILVER, TEXT, mix)
from plyline.dashboard.effects import FIREWORKS_LAST, SIGNS, fireworks, flash
from rich.cells import cell_len
from test_drawing import contrast, luminance
from test_looks import is_lit, lit_rows, pieces
from test_resizing import resize, wheel
from textual.events import MouseScrollDown

LANDED = 0.45  # seconds until a task that moves to another box shows there
SIZES = ((60, 14), (100, 30), (160, 40), (180, 50))


def at_stage(stage, since=ago(MINUTE)):
    """One task in that stage, next to one that codes"""
    given = {"coding": {}, "idle": {}, "review": {}, "queued": dict(waits=[waiting("feat/login", since)]),
             "checking": dict(waits=[checking(since=since)], locks=[held()]),
             "approval": dict(waits=[ended(10, "removes 2 tests", since=since)]),
             "failed": dict(waits=[ended(2, "check failed: make test", since=since)])}[stage]
    agents = {"idle": [], "review": [agent(), agent("r", description="Review it")]}.get(stage, [agent()])
    return look([task(), task("feat/other", "Other")], agents=[*agents, agent("o", "feat/other")], **given)


def row(watch, name="Login"):
    return next(y for y, line in enumerate(watch.lines) if f"[{name}]" in line)


def ink(watch, y, text):
    """The color of the piece that is this text"""
    return next(color for _, piece, color, *_ in pieces(watch.app, y) if piece.strip() == text)


def step(watch, y, at):
    """(the sign, the color) of one of the steps on this line"""
    return next((text, color) for column, text, color, *_ in pieces(watch.app, y) if column == 6 + 2 * at)


class MotionTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patched = mock.patch("plyline.dashboard.screen.Dashboard.bell")
        patched.start()
        self.addCleanup(patched.stop)

    def at(self, watch, moment):
        """Draws a frame, and the page only if that is due"""
        watch.now = moment
        watch.app.move()

    def assertSameColor(self, one, other):
        """Up to a step in each part, as the times of a breath are only as exact as the clock"""
        for at in (1, 3, 5):
            self.assertAlmostEqual(int(one[at:at + 2], 16), int(other[at:at + 2], 16), delta=1, msg=(one, other))

    def assertReadable(self, watch, said):
        """All that is written on the page, but not the frames"""
        for y in range(watch.app.canvas.size.height):
            for at, text, color, _, background in pieces(watch.app, y):
                if any(char.isalnum() or char in "!?" for char in text) and color:
                    self.assertGreaterEqual(contrast(color, background or BACKGROUND), 4.5, (said, y, text))


class StageTest(MotionTest):
    async def flashes(self, *stages):
        """After each stage but the first, the color the task's row is lit in half a second after it shows, if it is"""
        watch = Watch(at_stage(stages[0]))
        found = []
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertEqual(lit_rows(watch), [])
            for before, stage in zip(stages, stages[1:]):
                watch.now += 10
                await watch.show(pilot, at_stage(stage))
                if before != "checking" == stage or (before, stage) == ("checking", "failed"):
                    self.at(watch, watch.now + LANDED)
                self.assertRegex(watch.lines[row(watch)], rf" {stage} ")
                self.at(watch, watch.now + 0.5)
                y = row(watch)
                self.assertIn(lit_rows(watch), ([], [y]))
                *_, background = [piece for piece in pieces(watch.app, y) if piece[0] < 98][-1]
                found.append(background if is_lit(watch, y) else None)
        return found

    async def test_each_step_ahead_lights_the_row_in_the_color_of_its_stage(self):
        # The row was the first one when the dashboard opened, so it is selected
        self.assertEqual(await self.flashes("coding", "review", "queued", "checking"),
                         [mix(color, 0.425, SELECTED) for color in (TEXT, BLUE, PURPLE)])

    async def test_a_task_that_skips_stages_lights_up_for_the_last_one(self):
        self.assertEqual(await self.flashes("coding", "checking"), [mix(PURPLE, 0.425, SELECTED)])
        self.assertEqual(await self.flashes("idle", "queued"), [mix(BLUE, 0.425)])

    async def test_going_back_lights_nothing(self):
        self.assertEqual(await self.flashes("checking", "queued", "review", "coding", "idle"), [None] * 4)
        self.assertEqual(await self.flashes("review", "idle", "review"), [None] * 2)

    async def test_an_approval_that_was_given_lights_the_row_in_the_color_of_what_comes_next(self):
        self.assertEqual(await self.flashes("approval", "queued"), [mix(BLUE, 0.425, SELECTED)])
        self.assertEqual(await self.flashes("approval", "checking"), [mix(PURPLE, 0.425, SELECTED)])

    async def test_coming_to_need_an_approval_lights_the_row_in_gold_only(self):
        for before, under in (("review", SELECTED), ("queued", SELECTED), ("checking", BACKGROUND)):
            # Half of its two seconds have three quarters left
            self.assertEqual(await self.flashes(before, "approval"), [mix(GOLD, 0.6375, under)])

    async def test_a_check_that_fails_lights_the_row_in_red_and_the_next_one_in_purple(self):
        """AC45 and AC46, also where nobody saw it wait in between"""
        red, purple = mix(RED, 0.425), mix(PURPLE, 0.425)
        self.assertEqual(await self.flashes("checking", "failed", "failed", "checking", "failed", "queued", "checking"),
                         [red, None, purple, red, None, purple])

    async def test_a_conflict_and_a_timeout_light_the_row_in_red_and_other_ends_do_not(self):
        """AC46: also where nobody saw the check, and once for each time"""
        for code, lights in ((2, True), (5, True), (4, True), (11, False), (130, False)):
            with self.subTest(code=code):
                watch = Watch(at_stage("queued"))
                async with watch.app.run_test(size=(100, 30)) as pilot:
                    await pilot.pause()
                    for passed, since, new in ((1, 1, True), (9, 1, False), (20, 20, True)):
                        watch.now = NOW + passed
                        await watch.show(pilot, look([task()], [ended(code, "it ended", since=NOW + since)]))
                        self.assertEqual(lit_rows(watch), [row(watch)] if lights and new else [])
                        self.at(watch, watch.now + 1)
                        self.assertEqual(lit_rows(watch), [])
                        self.assertEqual(ink(watch, row(watch), "failed"), RED)

    async def test_what_had_failed_at_the_start_or_could_not_be_read_since_lights_nothing(self):
        """AC46"""
        watch = Watch(at_stage("failed"))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertEqual(lit_rows(watch), [])
            for given in (look([task("feat/other", "Other")], unread=["feat/login"]), at_stage("failed")):
                await watch.show(pilot, given)
                self.assertEqual(lit_rows(watch), [])

    async def test_a_clock_that_is_set_back_does_not_light_a_row_again(self):
        for passed in (0.3, 5):
            for stage in ("review", "approval"):
                watch = Watch(at_stage("coding"))
                async with watch.app.run_test(size=(100, 30)) as pilot:
                    await pilot.pause()
                    await watch.show(pilot, at_stage(stage))
                    self.assertEqual(lit_rows(watch), [row(watch)])
                    self.at(watch, NOW + passed)
                    for later in range(-20, 30):
                        self.at(watch, NOW + later / 10)
                        self.assertEqual(lit_rows(watch), [])

    async def test_it_lights_up_again_when_it_gets_ahead_again(self):
        found = await self.flashes("checking", "coding", "queued", "checking")
        self.assertEqual([color is not None for color in found], [False, True, True])

    async def test_it_fades_within_a_second_and_the_text_stays(self):
        for size in SIZES:
            watch = Watch(at_stage("coding"))
            async with watch.app.run_test(size=size) as pilot:
                await pilot.pause()
                await watch.show(pilot, at_stage("review"))
                still, seen = watch.lines[1:], []
                for tenths in range(10):
                    self.at(watch, NOW + tenths / 10)
                    y = row(watch)
                    self.assertEqual(lit_rows(watch), [y])
                    seen.append(luminance([piece for piece in pieces(watch.app, y)
                                           if piece[0] < watch.app.page.rows_width - 2][-1][-1]))
                    self.assertEqual(watch.lines[1:], still)
                    self.assertReadable(watch, (size, tenths))
                self.assertEqual(seen, sorted(set(seen), reverse=True))
                self.at(watch, NOW + 1)
                self.assertEqual(lit_rows(watch), [])

    async def test_what_a_stage_was_at_the_start_or_when_a_task_first_shows_lights_nothing(self):
        for stage in ("review", "queued", "checking"):
            watch = Watch(at_stage(stage))
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                self.assertEqual(lit_rows(watch), [])
            watch = Watch(look())
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await watch.show(pilot, at_stage(stage))
                self.assertEqual(lit_rows(watch), [])

    async def test_a_task_or_its_agents_that_cannot_be_read_for_a_moment_light_nothing(self):
        for gap in (look([task("feat/other", "Other")], unread=["feat/login"]),
                    look([task(), task("feat/other", "Other")], problem="can't read")):
            for first in (at_stage("review"), gap):
                watch = Watch(first)
                async with watch.app.run_test(size=(100, 30)) as pilot:
                    await pilot.pause()
                    await watch.show(pilot, gap)
                    await watch.show(pilot, at_stage("review"))
                    self.assertEqual(lit_rows(watch), [])

    async def test_a_task_that_got_ahead_while_it_could_not_be_read_lights_up(self):
        watch = Watch(at_stage("review"))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await watch.show(pilot, look([task("feat/other", "Other")], unread=["feat/login"]))
            await watch.show(pilot, at_stage("queued"))
            self.assertEqual(lit_rows(watch), [row(watch)])


class BreathTest(MotionTest):
    cast = dict(tasks=[task("feat/ask", "Ask"), task("feat/check", "Check"), task("feat/fail", "Fail"),
                       task("feat/stall", "Stall", changed=ago(3 * HOUR))],
                waits=[ended(10, "removes 2 tests", "feat/ask"), checking("feat/check"),
                       ended(2, "check failed: make test", "feat/fail")],
                locks=[held("feat/check")])

    async def test_the_name_of_what_is_being_checked_breathes_every_two_seconds(self):
        """AC45: also where a branch stands before it"""
        others = [task(f"feat/t{n}", f"Task {n}") for n in range(12)]
        for size, more, bases in (((160, 40), [], None), ((60, 14), others, None),
                                  ((100, 30), [], [base(), base(name="a-rather-long-name")])):
            for keys, darkest, under in (("", 0.7, BACKGROUND), ("j" * (3 + len(more)), 0.85, SELECTED)):
                watch = Watch(look(**{**self.cast, "tasks": [*self.cast["tasks"], *more], "bases": bases}))
                async with watch.app.run_test(size=size) as pilot:
                    await press(pilot, *keys)
                    self.assertEqual("[Check]" in watch.selected[0], bool(keys))
                    seen = []
                    for quarters in range(9):
                        self.at(watch, NOW + quarters / 4)
                        seen.append(ink(watch, row(watch, "Check"), "[Check]"))
                    self.assertEqual((seen[0], seen[4], seen[8]), (seen[8], PURPLE, seen[0]))
                    self.assertSameColor(seen[0], mix(PURPLE, darkest, under))
                    levels = [luminance(color) for color in seen]
                    self.assertEqual(levels[:5], sorted(set(levels[:5])))
                    self.assertEqual(levels[4:], sorted(set(levels[4:]), reverse=True))

    async def test_an_approval_breathes_every_three_seconds_and_its_name_stays(self):
        for size in SIZES:
            tasks = [*self.cast["tasks"], *(task(f"feat/t{n}", f"Task {n}") for n in range(9 if size[1] == 14 else 0))]
            for keys in ("", "j"):
                watch = Watch(look(**{**self.cast, "tasks": tasks}))
                async with watch.app.run_test(size=size) as pilot:
                    await press(pilot, *keys)
                    under, darkest = (BACKGROUND, 0.58) if keys else (SELECTED, 0.75)
                    has_steps = "■" in watch.lines[row(watch, "Ask") + 1]
                    self.assertEqual(has_steps, size != (60, 14))
                    for moment, level in ((0, 0), (1.5, 1), (3, 0)):
                        # 1.7 billion seconds aren't a whole number of breaths
                        self.at(watch, NOW - NOW % 3 + 3 + moment)
                        y = row(watch, "Ask")
                        now = mix(GOLD, darkest + (1 - darkest) * level, under)
                        found = {text.strip(" >"): color for _, text, color, *_ in pieces(watch.app, y)}
                        for text, expected in (("!", now), ("approval", now), ("[Ask]", GOLD)):
                            self.assertSameColor(found[text], expected)
                        if has_steps:
                            self.assertSameColor(step(watch, y + 1, 2)[1], mix(GOLD, 0.5 + 0.5 * level, under))

    async def test_only_these_two_change_and_everything_can_be_read_all_the_time(self):
        for size in SIZES:
            for keys in ("", "j", "jjj"):
                watch = Watch(look(**self.cast))
                async with watch.app.run_test(size=size) as pilot:
                    await press(pilot, *keys)
                    lines, before = watch.lines, None
                    for tenths in range(61):
                        self.at(watch, NOW + tenths / 10)
                        self.assertEqual(watch.lines, lines)
                        self.assertReadable(watch, (size, keys, tenths))
                        others = [strip for y, strip in enumerate(watch.app.canvas.strips)
                                  if y not in watch.app.page.places.breaths]
                        self.assertEqual(others, before or others)
                        before = others
                    width = watch.app.page.rows_width
                    names = {name for name in ("Ask", "Check", "Fail", "Stall")
                             if any(y in watch.app.page.places.breaths and f"[{name}]" in line[:width]
                                    for y, line in enumerate(lines))}
                    self.assertLessEqual(names, {"Ask", "Check"})

    async def test_it_stops_once_the_check_or_the_approval_is_over(self):
        for before in ("checking", "approval"):
            watch = Watch(at_stage(before))
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                self.assertIsNotNone(watch.app.lighting)
                await watch.show(pilot, at_stage("coding"))
                self.assertIsNone(watch.app.lighting)


class FireworksTest(MotionTest):
    before = look([task("feat/a", "A")], bases=[base(merge())])
    after = look(bases=[base(merge("feat/a", "m2", NOW, "A"), merge())])

    def signs(self, watch, still):
        """[(line, column)] of what is there and isn't on the page at rest"""
        return [(y, at) for y, (line, other) in enumerate(zip(watch.lines, still))
                for at, (char, was) in enumerate(zip(line, other)) if y and char != was]

    async def test_three_bursts_stand_only_on_empty_cells_and_are_gone_after_three_seconds(self):
        for size in SIZES:
            with self.subTest(size=size):
                plain = Watch(self.before, at_rest=True)
                async with plain.app.run_test(size=size) as pilot:
                    await pilot.pause()
                    await plain.show(pilot, self.after)
                    still = plain.lines
                watch = Watch(self.before)
                async with watch.app.run_test(size=size) as pilot:
                    await pilot.pause()
                    await watch.show(pilot, self.after)
                    counts, lines = [], set()
                    for tenths in range(1, 35):
                        self.at(watch, NOW + tenths / 10)
                        found = self.signs(watch, still)
                        counts.append(len(found))
                        for y, at in found:
                            self.assertLess(y, size[1] - 1)
                            self.assertEqual(still[y][max(0, at - 1):at + 2].strip(" "), "")
                            self.assertIn(watch.lines[y][at], SIGNS)
                            lines.add(y)
                        self.assertEqual({cell_len(line) for line in watch.lines}, {size[0]})
                    if size != (60, 14):
                        # In more than the first box, which ends above the one with what is done
                        self.assertGreater(max(lines), next(y for y, line in enumerate(still) if "Done 2" in line))
                    self.assertGreater(max(counts), 3)
                    self.assertGreater(sum(map(bool, counts)), 15)
                    self.assertEqual(set(counts[28:]), {0})
                    self.assertLess(FIREWORKS_LAST, 3)

    async def test_a_clock_that_is_set_back_does_not_bring_them_again(self):
        for passed in (0.9, 5):
            for keys in ((), ("enter", "escape")):
                watch = Watch(self.before)
                async with watch.app.run_test(size=(100, 30)) as pilot:
                    await pilot.pause()
                    await watch.show(pilot, self.after)
                    self.at(watch, NOW + passed)
                    self.at(watch, NOW - 2)
                    await press(pilot, *keys)
                    self.assertIsNone(watch.app.lighting)
                    for later in range(-20, 40):
                        watch.now = NOW + later / 10
                        watch.app.draw()
                        self.assertFalse(any(sign in watch.text for sign in "·★"))
                        self.assertEqual(lit_rows(watch), [])

    async def test_the_colors_are_gold_orange_and_a_pale_gold(self):
        line = [("║ ", FRAME), (" " * 116, TEXT), (" ║", FRAME)]
        found = {style for since in (0.01, 0.61, 1.21) for made in fireworks([line] * 10, since, SIGNS).values()
                 for text, style in made if text.strip() and "║" not in text}
        # Right after each burst began
        for color in (GOLD, "#ffa033", "#ffd27a"):
            self.assertIn(f"bold {mix(color, 1 - 0.85 * 0.01 / 1.6)}", found)

    async def test_no_empty_cell_no_fireworks_and_no_error(self):
        full = [("║ ", FRAME), ("全文 " * 20, TEXT), (" ║", FRAME)]
        for tenths in range(30):
            made = fireworks([full] * 4, tenths / 10, SIGNS)
            for line in made.values():
                self.assertEqual("".join(text for text, _ in line), "".join(text for text, _ in full))
        self.assertEqual(fireworks([], 1, SIGNS), {})

    async def test_they_stay_off_the_other_rows_and_go_with_the_banner(self):
        other = task("feat/n", "Next", base="next")
        both = [base(merge("feat/a", "m2", NOW, "A"), merge()), base(name="next")]
        watch = Watch(look([task("feat/a", "A"), other], bases=[base(merge()), base(name="next")]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await watch.show(pilot, look([other], bases=both))
            self.at(watch, NOW + 0.9)
            self.assertRegex(watch.text, r"idle +\[Next\] .*\n║     ■ ■ ■ ■ ■  idle for 1m")
            self.assertTrue(any(sign in watch.text for sign in "·★"))
            await watch.show(pilot, look([other, task("feat/b", "B")], bases=both))
            self.at(watch, NOW + 1)
            self.assertFalse(any(sign in watch.text for sign in "·★"))

    async def test_a_terminal_without_the_star_gets_signs_it_can_show(self):
        for encoding in ("ascii", "cp950", "cp1252"):
            watch = Watch(self.before, encoding=encoding)
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await watch.show(pilot, self.after)
                seen = set()
                for tenths in range(30):
                    self.at(watch, NOW + tenths / 10)
                    seen |= set(watch.text)
                    self.assertEqual({len(line.encode(encoding)) for line in watch.lines}, {100})
                self.assertFalse(seen & set("·★"))
                self.assertNotIn("?*", watch.text)

    async def test_an_old_windows_console_gets_no_sign_of_two_columns(self):
        for environ, has_star in (({}, False), ({"WT_SESSION": "1"}, True)):
            watch = opened_on("win32", environ, self.before)
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await watch.show(pilot, self.after)
                seen = set()
                for tenths in range(30):
                    self.at(watch, NOW + tenths / 10)
                    seen |= set(watch.text)
                self.assertEqual("★" in seen, has_star)
                self.assertIn("·", seen)

    async def test_what_was_complete_at_the_start_has_none(self):
        watch = Watch(self.after)
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await watch.show(pilot, look(bases=[base(merge("feat/a", "m2", NOW, "A"), merge())]))
            self.assertIsNone(watch.app.lighting)


class StreamTest(MotionTest):
    def lit(self, watch):
        """[(line, column)] of the light on the arrows of a page about one task"""
        return [(y, at) for y in range(3, watch.app.canvas.size.height)
                for at, text, _, _, background in pieces(watch.app, y)
                if background not in (None, BACKGROUND) and text in " ->"]

    async def open(self, pilot, watch):
        while "[Login]" not in watch.selected[0]:
            await press(pilot, "j")
        await press(pilot, "enter")

    async def seen(self, stage, size=(100, 30)):
        """(what is lit over three seconds, the lines)"""
        watch = Watch(at_stage(stage))
        async with watch.app.run_test(size=size) as pilot:
            await self.open(pilot, watch)
            lines, found = watch.lines, []
            for step in range(48):
                self.at(watch, NOW + step / 16)
                self.assertEqual(watch.lines, lines)
                self.assertReadable(watch, (stage, step))
                found.append(self.lit(watch))
            return found, lines

    async def test_a_light_runs_along_the_arrows_to_the_step_the_task_is_at(self):
        for stage, arrows in (("review", 1), ("queued", 2), ("checking", 3)):
            for size in ((100, 30), (160, 40), (60, 20)):
                with self.subTest(stage=stage, size=size):
                    found, lines = await self.seen(stage, size)
                    every = {place for lit in found for place in lit}
                    self.assertEqual(len(every), 4 * arrows)
                    self.assertTrue(all(len(lit) <= 2 for lit in found))
                    text = "\n".join(lines)
                    before = {"review": "review", "queued": "lock", "checking": "check"}[stage]
                    y, at = max(every)
                    self.assertIn(before, " ".join(lines[y][at:].split() + lines[y + 1].split())[:20], text)
                    # From left to right, and then again
                    heads = [max(lit) for lit in found if lit]
                    falls = sum(later < earlier for earlier, later in zip(heads, heads[1:]))
                    self.assertGreaterEqual(falls, 1)
                    self.assertLessEqual(falls, 4)

    async def test_nothing_runs_while_the_task_waits_for_somebody_failed_or_is_idle(self):
        for stage in ("approval", "failed", "idle", "coding"):
            found, _ = await self.seen(stage)
            self.assertFalse(any(found), stage)

    async def test_it_goes_on_where_the_page_is_scrolled(self):
        watch = Watch(at_stage("checking"))
        async with watch.app.run_test(size=(60, 14)) as pilot:
            await self.open(pilot, watch)
            for _ in range(12):
                await press(pilot, "j")
                for step in range(20):
                    self.at(watch, watch.now + 1 / 16)
                    for y, at in self.lit(watch):
                        self.assertIn(watch.lines[y][at:at + 1], " ->")
                        self.assertIn("->", watch.lines[y])


class KeyTest(MotionTest):
    given = dict(BreathTest.cast)

    async def test_m_stops_everything_and_starts_it_again(self):
        watch = Watch(look(**self.given))
        async with watch.app.run_test(size=(160, 40)) as pilot:
            await pilot.pause()
            self.assertIn("m motion", watch.lines[-1])
            self.assertIsNotNone(watch.app.lighting)
            await press(pilot, "m")
            self.assertIsNone(watch.app.lighting)
            lines, strips = watch.lines, list(watch.app.canvas.strips[1:])
            for tenths in range(30):
                watch.now = NOW + tenths / 10
                watch.app.move()
                self.assertEqual(watch.app.canvas.strips[1:], strips)
            # The colors are still there
            self.assertEqual(ink(watch, row(watch, "Ask"), "approval"), GOLD)
            self.assertEqual(ink(watch, row(watch, "Check"), "[Check]"), PURPLE)
            await press(pilot, "m")
            self.assertIsNotNone(watch.app.lighting)
            self.assertEqual(watch.lines[1:], lines[1:])

    async def test_what_comes_up_meanwhile_does_not_light_up_later(self):
        watch = Watch(at_stage("coding"))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "m")
            await watch.show(pilot, at_stage("review"))
            self.assertEqual(lit_rows(watch), [])
            await press(pilot, "m")
            self.assertEqual(lit_rows(watch), [])
            await watch.show(pilot, at_stage("queued"))
            self.assertEqual(lit_rows(watch), [row(watch)])
            await press(pilot, "m")
            self.assertEqual(lit_rows(watch), [])
            await press(pilot, "m")
            self.assertEqual(lit_rows(watch), [])

    async def test_a_tasks_page_lists_the_key_too(self):
        watch = Watch(at_stage("checking"))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "j", "enter")
            self.assertIn("m motion", watch.lines[-1])
            self.assertIsNotNone(watch.app.lighting)
            await press(pilot, "m")
            self.assertIsNone(watch.app.lighting)

    async def test_the_key_never_pushes_another_one_out(self):
        for width in range(60, 101):
            watch = Watch(look([task(f"feat/t{n}", f"Task {n}") for n in range(9)],
                               bases=[base(*(merge(f"feat/d{n}", f"m{n}") for n in range(30)))]))
            with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
                plain = Watch(watch.feed.look)
            async with watch.app.run_test(size=(width, 30)) as pilot:
                await pilot.pause()
                foot = watch.lines[-1].rstrip()
            async with plain.app.run_test(size=(width, 30)) as pilot:
                await pilot.pause()
                self.assertEqual(foot.replace("   m motion", ""), plain.lines[-1].rstrip())

    async def test_without_colors_nothing_moves_and_the_key_is_not_offered(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            for keys in ("", "m"):
                watch = Watch(look(**self.given))
                async with watch.app.run_test(size=(100, 30)) as pilot:
                    await press(pilot, *keys)
                    self.assertIsNone(watch.app.lighting)
                    self.assertNotIn("motion", watch.lines[-1])
                    await press(pilot, "j", "enter")
                    self.assertIsNone(watch.app.lighting)


class UseTest(MotionTest):
    """Everything at once, while the person works with the page"""

    async def test_keys_the_wheel_clicks_and_sizes_work_while_things_move(self):
        tasks = [task("feat/ask", "Ask"), task("feat/check", "Check"),
                 *(task(f"feat/t{n:02}", f"Task {n:02}") for n in range(30))]
        given = dict(tasks=tasks, waits=BreathTest.cast["waits"][:2], locks=BreathTest.cast["locks"])
        moving, still = Watch(look(tasks)), Watch(look(tasks), at_rest=True)
        seen = {}
        for watch in (moving, still):
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await watch.show(pilot, look(**given))
                steps = seen.setdefault(watch, [])

                async def shows(passed):
                    self.at(watch, watch.now + passed)
                    await pilot.pause()
                    steps.append((watch.lines[1:], watch.app.choice.key, watch.app.detail))

                await shows(LANDED)
                for key in ("j", "j", "pagedown", "k", "d", "e", "pagedown", "e", "enter", "j", "escape"):
                    await press(pilot, key)
                    await shows(0.1)
                await wheel(pilot, watch, MouseScrollDown)
                await shows(0.1)
                await pilot.click(offset=(20, 6))
                await shows(0.1)
                for size in SIZES:
                    await resize(pilot, size)
                    await shows(0.1)
        self.assertEqual(seen[moving], seen[still])

    async def test_a_frame_changes_only_lines_that_move(self):
        watch = Watch(look(**BreathTest.cast))
        async with watch.app.run_test(size=(160, 40)) as pilot:
            await pilot.pause()
            with mock.patch.object(watch.app.canvas, "refresh") as refresh, \
                    mock.patch.object(watch.app, "lines") as lines:
                self.at(watch, NOW + 0.3)
            lines.assert_not_called()
            self.assertEqual(sorted(region.y for region in refresh.call_args[0]),
                             sorted(watch.app.page.places.breaths))
            self.assertEqual(len(watch.app.page.places.breaths), 3)


class ReadableTest(unittest.TestCase):
    def test_a_lit_row_can_be_read_at_every_moment_in_every_color(self):
        for color in (TEXT, BLUE, PURPLE, GREEN, RED, GOLD):
            for under in (None, SELECTED):
                for ink in (TEXT, DIM, GOLD, SILVER, PURPLE, RED):
                    line = [("║ ", FRAME), ("a", f"{ink} on {under}" if under else ink), (" ║", FRAME)]
                    for hundredths in range(86):
                        _, (_, style), _ = flash(line, color, hundredths / 100)
                        front, _, back = style.partition(" on ")
                        self.assertGreaterEqual(contrast(front, back), 4.5, (color, under, ink, hundredths))


if __name__ == "__main__":
    unittest.main()
