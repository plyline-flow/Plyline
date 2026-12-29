"""The colors of the five steps, and what happens on the screen when a task merges"""
import os
import re
import unittest
from dataclasses import replace
from unittest import mock

from scene import (HOUR, MINUTE, NOW, AgentState, Watch, ago, agent, base, checking, ended, held, look, merge, press,
                   task, waiting)
from plyline.dashboard.board import KEEP_EVENTS, Stage, merge_events
from plyline.dashboard.drawing import (BACKGROUND, BLUE, DIM, FRAME, GOLD, GRAY, GREEN, ORANGE, PURPLE, RED, SELECTED,
                                       TEXT, length, mix)
from plyline.dashboard.effects import flash
from plyline.dashboard.words import CODING, IDLE
from rich.cells import cell_len
from test_drawing import luminance

LATER = NOW + 60
STEPS = {"code": GRAY, "review": TEXT, "lock": BLUE, "check": PURPLE, "plyline/beta": ORANGE}


def pieces(app, y):
    """[(column, text, color, whether it is bold, background)] of one line of the screen"""
    found, at = [], 0
    for segment in app.canvas.render_line(y):
        style = segment.style
        found.append((at, segment.text, style.color.name if style.color else None, bool(style.bold),
                      style.bgcolor.name if style.bgcolor else None))
        at += cell_len(segment.text)
    return found


def is_lit(watch, y):
    """Whether a row on the main page is lit, which it is from one end to the other or not at all"""
    blocks = [stage.value for stage in Stage]
    found = {background not in (None, BACKGROUND, SELECTED) for at, text, *_, background in pieces(watch.app, y)
             if 2 <= at < watch.app.page.rows_width - 2 and text.strip() not in blocks}
    if len(found) != 1:
        raise AssertionError(f"only a part of line {y} is lit: {pieces(watch.app, y)}")
    return found.pop()


def lit_rows(watch):
    """The lines of the main page that are lit, without the notes below the tasks"""
    below = [y for y, line in enumerate(watch.lines) if "Loot ═" in line or "Combat log ═" in line or "Done " in line]
    return [y for y in range(watch.app.canvas.size.height) if is_row(watch, y, min(below, default=99)) and
            is_lit(watch, y)]


def is_row(watch, y, below):
    return watch.lines[y].startswith("║") and (y > below or y in watch.app.page.places.heads)


def look_of(app, text, below=0):
    """(color, whether bold) of the first piece that is this text"""
    for y in range(below, app.canvas.size.height):
        for _, piece, color, is_bold, _ in pieces(app, y):
            if piece.strip() == text:
                return color, is_bold
    raise AssertionError(f"no {text!r} on the screen")


class ColorTest(unittest.IsolatedAsyncioTestCase):
    async def test_every_stage_has_the_color_of_its_step(self):
        tasks = [task(f"feat/{name}", name.upper()) for name in ("code", "rev", "queue", "check", "fail", "ask",
                                                                 "idle")]
        tasks.append(task("feat/stall", "STALL", changed=ago(3 * HOUR)))
        given = look(tasks, [checking("feat/check"), waiting("feat/queue"), ended(2, "check failed", "feat/fail"),
                             ended(10, "feat/ask loses tests", "feat/ask")],
                     [agent("a", "feat/code"), agent("b", "feat/rev", description="Review it")],
                     [held("feat/check")], [base(merge())])
        watch = Watch(given, at_rest=True)
        async with watch.app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            blocks = {text.strip(): background for y in range(40) for _, text, *_, background in pieces(watch.app, y)}
            colors = {stage: blocks[stage] for stage in
                      ("coding", "review", "queued", "checking", "failed", "stalled", "approval", "idle")}
            self.assertEqual(look_of(watch.app, "[CHECK]"), (TEXT, True))  # who has the merge lock
            self.assertEqual(look_of(watch.app, "[Search]"), (ORANGE, True))
        self.assertEqual(colors, {"coding": CODING, "review": TEXT, "queued": BLUE, "checking": PURPLE, "failed": RED,
                                  "stalled": RED, "approval": GOLD, "idle": IDLE})
        self.assertLess(luminance(IDLE), luminance(CODING))
        self.assertLess(luminance(DIM), luminance(GRAY))

    async def steps(self, size=(100, 30), **given):
        """{step: (state, color of the name, color of the state, whether bold, color of the box)}"""
        watch = Watch(look(**given))
        async with watch.app.run_test(size=size) as pilot:
            await pilot.pause()
            await press(pilot, "enter")
            y = next(n for n, line in enumerate(watch.lines) if "│ code" in line)
            labels, states = pieces(watch.app, y), pieces(watch.app, y + 1)
            found = {}
            for at, (column, text, color, is_bold, _) in enumerate(labels):
                if text.strip() in STEPS:
                    _, state, state_color, state_bold, _ = next(piece for piece in states if piece[0] == column)
                    self.assertEqual(is_bold, state_bold)
                    found[text.strip()] = state.strip(), color, state_color, is_bold, labels[at - 1][2]
            return found

    async def test_steps_light_up_in_their_own_color_once_they_are_reached(self):
        seen = await self.steps(tasks=[task()], waits=[checking()], locks=[held()],
                                agents=[agent("r", description="Review it", state=AgentState.FINISHED)])
        for step, color in list(STEPS.items())[:3]:
            self.assertEqual(seen[step], ("done", color, color, False, color))
        self.assertEqual(seen["check"], ("active", PURPLE, PURPLE, True, PURPLE))
        self.assertEqual(seen["plyline/beta"], ("pending", DIM, DIM, False, FRAME))

    async def test_a_merged_task_has_all_its_steps_lit(self):
        seen = await self.steps(bases=[base(merge())], agents=[
            agent("r", "feat/search", AgentState.FINISHED, description="Review it", started=ago(HOUR))])
        self.assertEqual(seen, {step: ("done", color, color, False, color) for step, color in STEPS.items()})

    async def test_a_failed_step_is_red_and_not_in_its_own_color(self):
        seen = await self.steps(tasks=[task()], waits=[ended(2, "check failed: make test")])
        state, _, state_color, _, box = seen["check"]
        self.assertEqual((state, state_color, box), ("failed", RED, RED))

    async def test_a_narrow_window_has_the_same_colors_and_every_word(self):
        watch = Watch(look([task()], [checking()], locks=[held()]))
        async with watch.app.run_test(size=(60, 20)) as pilot:
            await pilot.pause()
            await press(pilot, "enter")
            words = " ".join(watch.text.split())
            self.assertIn("code: done -> review: not seen -> lock: done -> check: active -> plyline/beta: pending",
                          words)
            for text, expected in (("code: done", (GRAY, False)), ("review: not seen", (DIM, False)),
                                   ("lock: done", (BLUE, False)), ("check: active", (PURPLE, True)),
                                   ("plyline/beta: pending", (DIM, False))):
                self.assertEqual(look_of(watch.app, text), expected)


def finished(**more):
    return agent("done", "feat/x", AgentState.FINISHED, description="Finished work", **more)


class MergeTest(unittest.IsolatedAsyncioTestCase):
    before = dict(tasks=[task("feat/new", "新的 title"), task("feat/x", "Other")], locks=[held("feat/new")])
    after = dict(tasks=[task("feat/x", "Other")],
                 bases=[base(merge("feat/new", "m2", ago(MINUTE), "新的 title"), merge())])

    async def frames(self, watch, pilot):
        """How many it draws in a second besides the page itself, which it puts together once a second at most"""
        canvas = watch.app.canvas
        with mock.patch.object(canvas, "show", wraps=canvas.show) as show, \
                mock.patch.object(canvas, "change", wraps=canvas.change) as change:
            await pilot.pause(0.9)
        self.assertLessEqual(show.call_count, 2)
        return change.call_count - show.call_count

    def rows(self, watch, title="新的 title"):
        """(the line of its event, its line under Done)"""
        event = next(n for n, line in enumerate(watch.lines) if f"loot: [{title}]" in line)
        done = next(n for n, line in enumerate(watch.lines) if title in line and "ago ║" in line)
        return event, done

    async def test_the_done_row_lights_up_once_and_fades_and_the_event_does_not(self):
        for size in ((100, 30), (160, 40), (180, 50)):
            watch = Watch(look(**self.before))
            async with watch.app.run_test(size=size) as pilot:
                await pilot.pause()
                await watch.show(pilot, look(**self.after))
                still, seen = watch.lines[1:], []  # the first line tells the time
                for passed in (0, 0.2, 0.4, 0.6, 0.8, 0.95):
                    watch.now = NOW + passed
                    watch.app.draw()
                    self.assertEqual(watch.lines[1:], still)
                    event, done = self.rows(watch)
                    self.assertEqual(lit_rows(watch), [done])
                    [color] = {background for at, *_, background in pieces(watch.app, done)
                               if 2 <= at < watch.app.page.rows_width - 2}
                    # It was selected before it merged, and still is
                    self.assertEqual(color, mix(ORANGE, 0.85 * (1 - passed), SELECTED))
                    seen.append(luminance(color))
                self.assertEqual(seen, sorted(seen, reverse=True))
                for passed in (1, 1.5, 60):
                    watch.now = NOW + passed
                    watch.app.draw()
                    self.assertEqual(lit_rows(watch), [])
                self.assertIn("You receive loot: [新的 title]", watch.lines[event])
                for _ in range(2):
                    self.assertEqual(look_of(watch.app, "You receive loot: [新的 title]"), (DIM, False))
                    self.assertEqual(look_of(watch.app, "[新的 title]"), (ORANGE, True))
                    await press(pilot, "j", "k")

    async def test_only_what_is_new_lights_up(self):
        watch = Watch(look(**self.after))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            for passed in (0, 0.5, 1):
                watch.now = NOW + passed
                watch.app.draw()
                self.assertEqual(lit_rows(watch), [])
            self.assertIn("You receive loot: [新的 title]", watch.text)
            newer = merge("feat/x", "m3", ago(0), "Other")
            await watch.show(pilot, look(bases=[base(newer, *self.after["bases"][0].merges)]))
            watch.now += 0.5
            watch.app.draw()
            # The first is what tells that all tasks merged
            self.assertEqual(lit_rows(watch), [2, self.rows(watch, "Other")[1]])

    async def test_a_merge_lights_up_once_however_much_happens_after_it(self):
        """The feed keeps only the newest events, and the merge stays under Done until it is delivered"""
        watch = Watch(look(**self.before))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            merged = look(**self.after)
            await watch.show(pilot, merged)
            watch.now += 3
            await pilot.pause(0.3)
            merge_event = next(event for event in merged.board.events if event.owner == merged.board.done[0].key)
            later = [replace(merge_event, key=f"later:{n}", time=NOW + n) for n in range(KEEP_EVENTS + 10)]
            busy = replace(merged.board, events=merge_events(merged.board.events, later))
            self.assertNotIn(merge_event, busy.events)
            for _ in range(5):
                await watch.show(pilot, replace(merged, board=replace(busy)))
                watch.now += 1
                watch.app.draw()
                self.assertEqual(lit_rows(watch), [])
                self.assertIsNone(watch.app.lighting)

    async def test_the_next_look_does_not_begin_the_light_again(self):
        watch = Watch(look(**self.before))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await watch.show(pilot, look(**self.after))
            watch.now += 0.9
            await watch.show(pilot, look(**self.after))
            self.assertEqual(lit_rows(watch), [self.rows(watch)[1]])
            watch.now += 0.2
            watch.app.draw()
            self.assertEqual(lit_rows(watch), [])

    async def test_old_merges_that_can_be_read_only_later_do_not_light_up(self):
        watch = Watch(look([task()]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await watch.show(pilot, look([task()], bases=[base(merge())]))
            watch.now += 0.5
            watch.app.draw()
            self.assertEqual(lit_rows(watch), [])

    async def test_a_task_that_began_and_merged_between_two_reads_lights_up(self):
        watch = Watch(look())
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            watch.now = LATER
            await watch.show(pilot, look(bases=[base(merge(at=NOW + 30))], now=LATER))
            watch.now += 0.5
            watch.app.draw()
            self.assertIn(self.rows(watch, "Search")[1], lit_rows(watch))

    async def test_the_event_does_not_light_up_on_the_tasks_own_page_either(self):
        watch = Watch(look(**self.before))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            while "新的" not in watch.selected[0]:
                await press(pilot, "j")
            await press(pilot, "enter")
            await watch.show(pilot, look(**self.after))
            watch.now += 0.5
            watch.app.draw()
            y = next(n for n, line in enumerate(watch.lines) if "You receive loot: [新的 title]" in line)
            self.assertEqual({background for *_, background in pieces(watch.app, y)} - {BACKGROUND}, {None})

    async def test_the_screen_is_drawn_more_often_only_while_a_row_is_lit(self):
        watch = Watch(look(**self.before))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()

            await watch.show(pilot, look(**self.after))
            self.assertGreaterEqual(await self.frames(watch, pilot), 5)
            watch.now += 3
            await pilot.pause(0.3)
            self.assertEqual(await self.frames(watch, pilot), 0)

    async def test_a_frame_sends_only_the_lines_that_are_lit(self):
        watch = Watch(look(**self.before))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await watch.show(pilot, look(**self.after))
            watch.now += 0.5
            watch.app.draw()
            with mock.patch.object(watch.app.canvas, "refresh") as refresh:
                watch.now += 0.2
                watch.app.draw()
            self.assertEqual([region.y for region in refresh.call_args[0]], [self.rows(watch)[1]])

    async def test_without_colors_nothing_moves(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            watch = Watch(look(**self.before))
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await watch.show(pilot, look(**self.after))
                watch.now += 0.5
                watch.app.draw()
                self.assertEqual(lit_rows(watch), [])
                self.assertIn("You receive loot: [新的 title]", watch.text)

    async def test_an_agent_that_finished_gets_a_green_check_mark_and_no_light(self):
        watch = Watch(look(tasks=[task("feat/x", "Other")], agents=[agent("done", "feat/x")]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "e")
            await watch.show(pilot, look(tasks=[task("feat/x", "Other")], agents=[finished()]))
            watch.now += 0.5
            watch.app.draw()
            self.assertIn("✓ agent finished: Finished work", watch.text)
            self.assertEqual(look_of(watch.app, "✓")[0], GREEN)
            self.assertEqual(lit_rows(watch), [])

    async def test_bad_news_looks_as_before(self):
        watch = Watch(look([task(), task("feat/s", "Stuck", changed=ago(3 * HOUR))], [ended(2, "check failed")],
                           [agent("x", "feat/s", AgentState.STOPPED, ago(5 * HOUR), ago(4 * HOUR))]))
        async with watch.app.run_test(size=(100, 34)) as pilot:
            await pilot.pause()
            for text in ("failed its check", "no activity for 2h00m", "agent stopped: Build the login page"):
                self.assertEqual(look_of(watch.app, text), (DIM, False))

    async def test_what_happened_starts_in_the_same_column_on_every_line(self):
        given = dict(tasks=[task("feat/x", "進行中的"), task()], agents=[finished(), agent()],
                     bases=[base(merge(title="全文搜尋"))])
        for encoding in ("utf-8", "ascii"):
            watch = Watch(look(**given), encoding=encoding)
            async with watch.app.run_test(size=(100, 34)) as pilot:
                await press(pilot, "e")
                what = r"You receive loot|\[\S+\] ([✓+] )?agent (started|finished):"
                starts = {cell_len(line[:re.search(what, line).start()])
                          for line in watch.lines if re.search(what, line)}
                self.assertEqual(sum(bool(re.search(what, line)) for line in watch.lines), 4)
                self.assertEqual(len(starts), 1, watch.text)

    async def test_a_terminal_that_lacks_the_signs_gets_ascii(self):
        given = dict(tasks=[task("feat/x", "Other")], agents=[finished()], bases=[base(merge())])
        for encoding, merged, ended_well in (("ascii", "You receive loot: [Search]", "+ agent finished:"),
                                             ("cp1252", "You receive loot: [Search]", "+ agent finished:"),
                                             ("big5", "You receive loot: [Search]", "+ agent finished:")):
            watch = Watch(look(**given), encoding=encoding)
            async with watch.app.run_test(size=(100, 34)) as pilot:
                await press(pilot, "e")
                self.assertIn(merged, watch.text)
                self.assertIn(ended_well, watch.text)
                self.assertEqual({cell_len(line) for line in watch.lines}, {100})

    async def test_a_long_name_leaves_room_for_the_second_star(self):
        name = "integration/of-everything-the-shop-needs-before-the-winter"
        watch = Watch(look(bases=[base(merge(title=name, into=name), name=name)]))
        async with watch.app.run_test(size=(60, 30)) as pilot:
            await pilot.pause()
            self.assertRegex(watch.text, r"You receive loot: \[integ\S*\.\.\.\] ")


class FlashTest(unittest.TestCase):
    def test_it_changes_no_text_and_never_the_width(self):
        for text in ("全文搜尋與站內信 abc", "👩‍👩‍👧 家庭帳號", "e\u0301" * 12, "❤\ufe0f a", ""):
            line = [("║ ", FRAME), ("> ", TEXT), (text, DIM), (" " * 9, TEXT), (" ║", FRAME)]
            for tenths in range(11):
                made = flash(line, ORANGE, tenths / 10)
                self.assertEqual("".join(piece for piece, _ in made), "".join(piece for piece, _ in line))
                self.assertEqual(length(made), length(line))


if __name__ == "__main__":
    unittest.main()
