"""The main page as a quest log: how the boxes share the window, what each task's two lines hold, and how far it is"""
import os
import re
import types
import unittest
from unittest import mock

from scene import (APPROVE, BASE, HOUR, MINUTE, NOW, AgentState, Delivery, Watch, ago, agent, base, checking, ended,
                   held, look, merge, press, task, waiting)
from plyline.dashboard.drawing import (BACKGROUND, BLUE, DIM, FRAME, GOLD, GRAY, ORANGE, PURPLE, RED, SELECTED, TEXT,
                                       mix)
from plyline.dashboard.words import AHEAD, CODING, IDLE
from rich.cells import cell_len
from textual.geometry import Region
from test_drawing import contrast
from test_looks import look_of, pieces
from test_resizing import resize

SIZES = ((60, 14), (100, 30), (150, 44), (180, 50))
LONG = "全文搜尋與站內信 the search over every article and every message there is"
TRY = "Try them, then ask your agent"


def cast():
    """One task in every stage, next to what else can stand in the list"""
    names = {"ask": "Ask", "fail": "Fail", "check": "Check", "queue": "Queue", "rev": "Rev", "code": "Code",
             "idle": "Idle"}
    tasks = [task(f"feat/{branch}", title) for branch, title in names.items()]
    tasks.append(task("feat/stall", "Stall", changed=ago(3 * HOUR)))
    waits = [checking("feat/check"), waiting("feat/queue"), ended(2, "check failed: make test", "feat/fail"),
             ended(10, "feat/ask removes 2 tests", "feat/ask")]
    agents = [agent("a", "feat/code"), agent("b", "feat/rev", description="Review it"),
              agent("c", "feat/ask", AgentState.FINISHED)]
    return dict(tasks=tasks, waits=waits, agents=agents, locks=[held("feat/check")], bases=[base(merge())])


def everything_that_asks():
    """An approval, one of a task whose record can't be read, and a base that can be delivered, next to other tasks"""
    tasks = [task(f"feat/t{n}", f"Task {n}", base="next") for n in range(6)]
    return dict(tasks=tasks, unread=[], bases=[base(name="next"), base(merge())],
                waits=[ended(10, "feat/t3 removes 2 tests", "feat/t3")])


class Still:
    """What a watch showed, for after its app ended"""

    def __init__(self, watch):
        strips, size = list(watch.app.canvas.strips), watch.app.canvas.size
        self.lines, self.text, self.selected = watch.lines, watch.text, watch.selected
        self.app = types.SimpleNamespace(page=watch.app.page, canvas=types.SimpleNamespace(
            size=size, render_line=lambda y: strips[y]))


class QuestTest(unittest.IsolatedAsyncioTestCase):
    async def seen(self, size=(100, 30), keys=(), encoding="utf-8", **given):
        watch = Watch(look(**given), at_rest=True, encoding=encoding)
        async with watch.app.run_test(size=size) as pilot:
            await pilot.pause()
            await press(pilot, *keys)
            return Still(watch)

    def boxes(self, watch):
        """{the first word of its title: the lines in it}, in the order they stand"""
        found, name = {}, None
        for line in watch.lines:
            if line.startswith("╔"):
                name = next(word for word in ("In progress", "Merge lock", "Done", "Events") if word in line)
                found[name] = []
            elif line.startswith("║"):
                found[name].append(line)
        return found

    def row(self, watch, name):
        return next(y for y, line in enumerate(watch.lines) if f"[{name}]" in line)

    def cells(self, watch, name, below=1):
        """[[(color, columns)]] of the five cells behind a task's second line, or one further below"""
        y, right = self.row(watch, name) + below, watch.app.page.rows_width - 2
        found, end = [[]], None
        for at, text, _, _, background in pieces(watch.app, y):
            if at < 15 or at >= right:
                continue
            if background in (None, BACKGROUND, SELECTED):
                found.append([])
            else:
                last = found[-1]
                if last and last[-1][0] == background:
                    last[-1] = background, last[-1][1] + cell_len(text)
                else:
                    last.append((background, cell_len(text)))
        self.assertIsNone(end)
        return [cell for cell in found if cell]

    def colors(self, watch, name):
        return [cell[0][0] for cell in self.cells(watch, name)]


class RoomTest(QuestTest):
    async def test_the_tasks_get_the_room_first_and_two_lines_each_where_all_fit(self):
        lines_each = {(3, 60): 2, (8, 60): 1, (20, 60): 1, (3, 100): 2, (8, 100): 2, (20, 100): 1,
                      (3, 150): 2, (8, 150): 2, (20, 150): 1, (3, 180): 2, (8, 180): 2, (20, 180): 2}
        for (count, width), each in lines_each.items():
            size = next(size for size in SIZES if size[0] == width)
            with self.subTest(count=count, size=size):
                tasks = [task(f"feat/t{n:02}", f"Task {n:02}") for n in range(count)]
                watch = await self.seen(size, tasks=tasks, bases=[base(*[
                    merge(f"feat/d{n}", f"m{n}", ago(n * MINUTE), f"Done {n}") for n in range(12)])])
                self.assertEqual({cell_len(line) for line in watch.lines}, {width})
                self.assertIn("q quit", watch.lines[-1])
                rows = [y for y, line in enumerate(watch.lines) if re.search(r"\[Task \d\d\]", line)]
                if (count, width) not in ((8, 60), (20, 60)):
                    self.assertEqual(len(rows), count)
                self.assertEqual({after - y for y, after in zip(rows, rows[1:])}, {each})
                self.assertEqual(" idle for" in watch.lines[rows[0]], each == 1)
                # The line on the selected row is only there where the rows cut their notes
                self.assertEqual(any(line.startswith("║ feat/t") for line in watch.lines), each == 1)

    async def test_a_very_low_window_shrinks_done_to_one_line_first(self):
        watch = await self.seen((60, 14), tasks=[task(f"feat/t{n}", f"Task {n}") for n in range(8)],
                                bases=[base(merge())])
        self.assertRegex(watch.text, r"\n (Loot   )?Done 1 ")
        self.assertEqual(list(self.boxes(watch)), ["In progress", "Merge lock"])

    async def test_done_gets_what_is_left_and_three_rows_at_least(self):
        done = [merge(f"feat/d{n:02}", f"m{n}", ago(n * MINUTE), f"Done {n:02}") for n in range(30)]
        counts = {}
        for height in range(14, 60):
            watch = await self.seen((100, height), tasks=[task()], bases=[base(*done)])
            rows = self.boxes(watch).get("Done")
            counts[height] = None if rows is None else sum("[Done " in line for line in rows)
            if rows is not None:
                self.assertGreaterEqual(counts[height], 3)
                self.assertIn(f"+{30 - counts[height]} more", rows[-1]) if counts[height] < 30 else None
        self.assertIsNone(counts[14])
        self.assertEqual(sorted(count or 0 for count in counts.values()), [count or 0 for count in counts.values()])
        self.assertEqual(counts[59], 30)

    async def test_the_boxes_stand_in_order_and_say_what_they_are(self):
        for size in SIZES[1:]:
            with self.subTest(size=size):
                watch = await self.seen(size, tasks=[task()], bases=[base(merge())])
                self.assertEqual(list(self.boxes(watch)), ["In progress", "Merge lock", "Done", "Events"]
                                 [:4 if size[0] < 173 else 3])
                for title in ("╔═ Quest log   In progress 1 ═", "╔═ Merge lock ═", "╔═ Loot   Done 1 ═",
                              "╔═ Combat log   Events ═"):
                    self.assertIn(title, watch.text)
                self.assertEqual(look_of(watch.app, "In progress 1"), (TEXT, True))
                self.assertEqual(pieces(watch.app, 1)[0][2], FRAME)

    async def test_a_frame_stays_closed_in_terminals_with_other_encodings(self):
        for encoding in ("cp950", "ascii"):
            for size in SIZES:
                with self.subTest(encoding=encoding, size=size):
                    watch = await self.seen(size, encoding=encoding, **cast())
                    self.assertEqual({cell_len(line) for line in watch.lines}, {size[0]})
                    self.assertTrue(watch.lines[1].startswith("+= "))
                    self.assertFalse(set("╔═╗║╚╝") & set(watch.text))
                    width = watch.app.page.rows_width
                    for line in watch.lines:
                        if line.startswith("|"):
                            self.assertEqual(line[width - 1], "|")


class PinnedTest(QuestTest):
    async def test_what_needs_the_person_stands_first_in_every_window(self):
        for size in SIZES:
            for keys in ((), ("d",), ("e",), ("d", "e")):
                for more in ({}, dict(trouble="can't read origin", missing=("typo",))):
                    with self.subTest(size=size, keys=keys, more=more):
                        given = everything_that_asks()
                        waits = [*given.pop("waits"), ended(10, "feat/lost adds markers", "feat/lost")]
                        # A task that can't be read may be of any base, so nothing can be delivered next to one
                        made = look(**{**given, "unread": ["feat/lost"]}, waits=waits, **more)
                        clear = look(bases=[base(merge())]).board.attention
                        made = made.__class__(**{**made.__dict__, "board": made.board.__class__(
                            **{**made.board.__dict__, "attention": (*made.board.attention, *clear)})})
                        watch = Watch(made)
                        async with watch.app.run_test(size=size) as pilot:
                            await press(pilot, *keys)
                            rows = [line[:watch.app.page.rows_width] for line in self.boxes(watch)["In progress"]]
                            text = "\n".join(rows)
                            self.assertIn("! 3 need you", watch.text)
                            self.assertRegex(rows[0], r"║ >! +approval +\[Task 3\]")
                            self.assertRegex(text, r"║  ! +approval +\[feat/lost\]")
                            self.assertRegex(text, r"║  \? QUEST COMPLETE  1 task merged")
                            self.assertIn(APPROVE, text)
                            self.assertRegex(text, rf"{TRY}|Ask your agent to deliver it")
                            for name in ("[Task 3]", "[feat/lost]"):
                                self.assertEqual(text.count(name), 1)
                            self.assertNotIn("Can't read this task yet", text)
                            others = [at for at, line in enumerate(rows) if re.search(r"\[Task [^3]\]", line)]
                            last = next(at for at, line in enumerate(rows) if "QUEST" in line)
                            self.assertTrue(all(at > last for at in others))
                            # Scrolled to the last task, they still show, apart from where nothing else fits
                            await press(pilot, *"jjjjj")
                            self.assertEqual(len(watch.selected), 1)
                            self.assertIn("QUEST COMPLETE" if size != (60, 14) else "[Task 3]", watch.text)

    async def test_a_task_without_a_page_has_its_own_next_step_only_where_there_is_room(self):
        asking = [task(f"feat/t{n}", f"Task {n}", status="waiting: approval") for n in range(3)]
        given = dict(tasks=[task(), *asking], unread=["feat/lost"], waits=[
            ended(10, "feat/login removes 2 tests"), ended(10, "feat/lost adds markers", "feat/lost")])
        apart, together = "Approve or reject it in the conversation with your agent", f"{APPROVE}, or answer in the"
        for size, shown, left_out in (((100, 30), apart, together), ((60, 14), together, apart)):
            watch = await self.seen(size, **given)
            self.assertIn(APPROVE, watch.text)
            self.assertIn(shown, watch.text)
            self.assertNotIn(left_out, watch.text)

    async def test_the_others_shrink_before_what_needs_the_person_does(self):
        given = dict(tasks=[task(f"feat/t{n:02}", f"Task {n:02}") for n in range(20)],
                     waits=[ended(10, "feat/t07 removes 2 tests", "feat/t07")])
        watch = await self.seen((150, 32), **given)
        at = self.row(watch, "Task 07")
        self.assertIn(f"removes 2 tests; waited 5m.  {APPROVE}", watch.lines[at + 1])
        self.assertIn("[Task 00]", watch.lines[at + 2])
        self.assertIn("[Task 01]", watch.lines[at + 3])
        watch = await self.seen((150, 25), **given)
        self.assertIn("[Task 07]", watch.text)
        self.assertIn(APPROVE, watch.text)

    async def test_without_anything_to_do_the_title_says_nothing(self):
        for given in (dict(tasks=[task()]), {}):
            watch = await self.seen(**given)
            self.assertNotIn("need", watch.lines[1])
            self.assertNotIn("needs you", watch.text)

    async def test_one_and_several_are_counted_in_gold(self):
        tasks = [task(f"feat/t{n}", f"Task {n}", status="waiting: approval") for n in range(2)]
        for count, says in ((1, "! 1 needs you"), (2, "! 2 need you")):
            watch = await self.seen(tasks=tasks[:count])
            self.assertEqual(look_of(watch.app, says), (GOLD, True))

    async def test_a_quest_that_is_complete_cannot_be_selected_and_the_keys_skip_it(self):
        watch = Watch(look([task("feat/n", "Next", base="next")], bases=[base(merge()), base(name="next")]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertIn("[Next]", watch.selected[0])
            await press(pilot, "k")
            self.assertIn("[Next]", watch.selected[0])
            await pilot.click(offset=(20, 2))
            await pilot.pause()
            self.assertIn("[Next]", watch.selected[0])
            await press(pilot, "j")
            self.assertIn("[Search]", watch.selected[0])

    async def test_more_approvals_than_fit_are_counted_and_come_into_view_one_by_one(self):
        tasks = [task(f"feat/t{n:02}", f"Task {n:02}", status="waiting: approval") for n in range(12)]
        watch = Watch(look(tasks))
        async with watch.app.run_test(size=(60, 14)) as pilot:
            await pilot.pause()
            for n in range(12):
                shown = len(re.findall(r"approval +\[Task", watch.text))
                self.assertRegex(watch.text, rf" \+{12 - shown} more need you ═╝")
                self.assertIn(f"[Task {n:02}]", watch.selected[0])
                self.assertIn(APPROVE, watch.text)
                await press(pilot, "j")


class WholeNoteTest(QuestTest):
    """What the second line has no room for goes on below it where the window has room"""
    REASON = "removes more tests than it adds and also changes what two of the others check about the mail queue"

    def words(self, watch):
        return " ".join(" ".join(self.boxes(watch)["In progress"]).replace("║", " ").split())

    async def test_an_approval_has_its_whole_reason(self):
        for size in ((80, 40), (100, 30), (100, 50)):
            with self.subTest(size=size):
                watch = await self.seen(size, tasks=[task(), task("feat/b", "Other")],
                                        waits=[ended(10, f"feat/login {self.REASON}")])
                self.assertIn(f"{self.REASON}; waited 5m {APPROVE}", self.words(watch))
                self.assertNotIn("...", self.words(watch))

    async def test_an_approval_has_it_next_to_more_tasks_than_get_two_lines(self):
        tasks = [task(f"feat/t{n:02}", f"Task {n:02}") for n in range(20)]
        watch = await self.seen((80, 40), tasks=tasks, waits=[ended(10, f"feat/t05 {self.REASON}", "feat/t05")])
        self.assertIn(f"{self.REASON}; waited 5m {APPROVE}", self.words(watch))
        self.assertEqual(len(set(re.findall(r"\[Task \d\d\]", watch.text))), 20)

    async def test_every_other_task_has_its_whole_note_on_the_same_cells(self):
        watch = await self.seen((80, 40), tasks=[task(), task("feat/b", "Other")], typical={BASE: 240},
                                waits=[ended(2, f"check failed: {self.REASON}")])
        self.assertIn(f"check failed: {self.REASON}; 5m ago", self.words(watch))
        first = self.cells(watch, "Login")
        self.assertEqual(len(first), 5)
        for below in (2, 3):
            if "Other" not in watch.lines[self.row(watch, "Login") + below]:
                self.assertEqual(self.cells(watch, "Login", below), first)
        self.assertNotIn("Other", watch.lines[self.row(watch, "Login") + 2])

    async def test_more_height_never_shows_less_and_leaves_no_line_empty_while_a_note_is_cut(self):
        long = dict(tasks=[task(f"feat/t{n}", f"Task {n}") for n in range(6)],
                    waits=[ended(2, f"check failed: {self.REASON}", f"feat/t{n}") for n in range(6)])
        short = {**long, "waits": [ended(2, "check failed", f"feat/t{n}") for n in range(6)]}
        before = 0
        for height in range(14, 50):
            watch, other = await self.seen((80, height), **long), await self.seen((80, height), **short)
            rows, others = (self.boxes(each)["In progress"] for each in (watch, other))
            # As many tasks, in as many lines each at least, as if there was nothing to go on with
            self.assertEqual(sum("[Task" in row for row in rows), sum("[Task" in row for row in others))
            self.assertGreaterEqual(len(rows), len(others))
            whole = self.words(watch).count("mail queue; 5m ago")
            self.assertGreaterEqual(whole, before)
            before = whole
            # Unless each task has one line, as there isn't room for two each
            if any(re.match("║ {12}.*[.]{3}", row) for row in rows):
                self.assertNotIn(" " * 80, watch.lines)
        self.assertEqual(before, 6)

    async def test_any_line_of_a_task_selects_it(self):
        given = dict(tasks=[task("feat/a", "First"), task("feat/b", "Second")],
                     waits=[ended(2, f"check failed: {self.REASON}", "feat/b")])
        for line in (0, 1, 2):
            watch = Watch(look(**given))
            async with watch.app.run_test(size=(80, 40)) as pilot:
                await press(pilot, "j")
                self.assertIn("[First]", watch.selected[0])
                await pilot.click(offset=(30, self.row(watch, "Second") + line))
                await pilot.pause()
                self.assertIn("[Second]", watch.selected[0])
                at = self.row(watch, "Second")
                for lit in (0, 1, 2):
                    self.assertEqual(pieces(watch.app, at + lit)[1][4], SELECTED)


class LookTest(QuestTest):
    async def test_each_stage_stands_on_a_block_of_its_own_color(self):
        blocks = {"approval": GOLD, "failed": RED, "stalled": RED, "checking": PURPLE, "queued": BLUE,
                  "review": TEXT, "coding": CODING, "idle": IDLE}
        for size in ((60, 40), (100, 30), (150, 44)):
            watch = await self.seen(size, **cast())
            found = {}
            for y in range(size[1]):
                for _, text, color, is_bold, background in pieces(watch.app, y):
                    if text.strip() in blocks and cell_len(text) == 10:
                        found[text.strip()] = background
                        self.assertTrue(is_bold)
                        self.assertGreaterEqual(contrast(color, background), 4.5, text)
            self.assertEqual(found, blocks)

    async def test_names_are_white_notes_gray_and_only_what_needs_the_person_is_gold(self):
        watch = await self.seen((100, 36), **cast())
        for name, color in (("Ask", GOLD), ("Fail", TEXT), ("Check", TEXT), ("Queue", TEXT), ("Code", TEXT),
                            ("Stall", TEXT), ("Search", ORANGE)):
            self.assertEqual(look_of(watch.app, f"[{name}]"), (color, True), name)
        gold = [text for y in range(36) for _, text, color, _, background in pieces(watch.app, y)
                if GOLD in (color, background) and text.strip()]
        self.assertEqual([text.strip() for text in gold], ["! 1 needs you", "!", "approval", "[Ask]"])
        orange = [text for y in range(36) for _, text, color, _, background in pieces(watch.app, y)
                  if ORANGE in (color, background)]
        self.assertEqual(orange, ["[Search]"])

    async def test_the_smallest_window_leaves_room_for_the_names(self):
        watch = await self.seen((60, 14), tasks=[task(f"feat/t{n}", f"A name {n}") for n in range(9)])
        self.assertRegex(watch.text, r"idle +\[A name 0\]")
        watch = await self.seen((60, 14), tasks=[task(f"feat/t{n}", LONG) for n in range(9)])
        self.assertRegex(watch.text, r"\[全文搜\S*\.\.\.\]")

    async def test_every_page_writes_a_tasks_name_like_a_link(self):
        given = dict(tasks=[task(), task("feat/cart", "購物車")], waits=[checking(), waiting()], locks=[held()],
                     bases=[base(merge())])
        watch = await self.seen(**given)
        for says in (r"checking +\[Login\]", rf"{BASE}  \[Login\]  checking for 3m, then \[購物車\]",
                     r"\[Search\]  feat/search", r"You receive loot: \[Search\]"):
            self.assertRegex(watch.text, says)
        for keys, name in ((["enter"], "Login"), (["j", "j", "enter"], "Search")):
            watch = await self.seen(keys=keys, **given)
            self.assertIn(f" [{name}] ", watch.lines[2])

    async def test_without_colors_the_stages_can_be_read_and_no_cell_shows(self):
        """By what the terminal gets, as Textual turns the colors into grays on the way"""
        stages = ("approval", "failed", "stalled", "checking", "queued", "review", "coding", "idle")
        for environ, cells in (({}, True), ({"NO_COLOR": "1"}, False)):
            with mock.patch.dict(os.environ, environ):
                watch = Watch(look(typical={BASE: 240}, **cast()))
                async with watch.app.run_test(size=(100, 36)) as pilot:
                    await press(pilot, *"jjjjjjjj")
                    found, behind = {}, set()
                    for strip in watch.app.canvas.render_lines(Region(0, 0, 100, 36)):
                        for text, style, _ in strip:
                            if text.strip() in stages and cell_len(text) == 10:
                                found[text.strip()] = style.bold, contrast(style.color.name, style.bgcolor.name)
                            elif style.bgcolor and "[Search]" not in "".join(piece.text for piece in strip):
                                behind.add(style.bgcolor.name)
                    self.assertEqual(bool(behind - {BACKGROUND, "#181818"}), cells, behind)
                    self.assertEqual(set(found), set(stages))
                    for stage, (is_bold, readable) in found.items():
                        self.assertTrue(is_bold)
                        self.assertGreaterEqual(readable, 4.5, stage)

class CellsTest(QuestTest):
    """The five cells behind a task's second line: coding, review, queued, checking, merged"""

    async def test_each_stage_shows_how_far_the_task_is(self):
        watch = await self.seen((100, 36), **cast())

        def now(color):
            return mix(color, 0.36)

        def past(color):
            return mix(color, 0.15)

        self.assertEqual({name: self.colors(watch, name) for name in
                          ("Ask", "Fail", "Check", "Queue", "Rev", "Code", "Idle", "Stall")},
                         {"Ask": [past(GOLD), AHEAD, now(GOLD), AHEAD, AHEAD],
                          "Fail": [past(RED), AHEAD, past(RED), now(RED), AHEAD],
                          "Check": [past(PURPLE), AHEAD, past(PURPLE), now(PURPLE), AHEAD],
                          "Queue": [past(BLUE), AHEAD, now(BLUE), AHEAD, AHEAD],
                          "Rev": [past(TEXT), now(TEXT), AHEAD, AHEAD, AHEAD],
                          "Code": [now(GRAY), AHEAD, AHEAD, AHEAD, AHEAD],
                          "Idle": [AHEAD] * 5, "Stall": [AHEAD] * 5})

    async def test_a_review_that_was_seen_counts_as_past(self):
        given = dict(tasks=[task()], waits=[checking()], locks=[held()])
        reviewer = agent("r", state=AgentState.FINISHED, description="Review it")
        watch = await self.seen(**given, agents=[reviewer])
        self.assertEqual(self.colors(watch, "Login")[1], mix(PURPLE, 0.15))
        watch = await self.seen(**given, agents=[agent("r", state=AgentState.STOPPED, description="Review it")])
        self.assertEqual(self.colors(watch, "Login")[1], AHEAD)

    async def test_a_failure_marks_the_step_it_happened_at(self):
        for code, reached in ((4, 2), (2, 3), (5, 3), (11, 2), (8, None)):
            for agents in ([], [agent()]):
                with self.subTest(code=code, agents=len(agents)):
                    watch = await self.seen(tasks=[task()], waits=[ended(code, "it ended")], agents=agents)
                    found = self.colors(watch, "Login")
                    self.assertEqual([at for at, color in enumerate(found) if color == mix(RED, 0.36)],
                                     [] if reached is None else [reached])
                    if reached is None:
                        self.assertEqual(found[2:], [AHEAD] * 3)

    async def test_the_check_fills_its_cell_as_far_as_the_last_ones_took(self):
        for since, typical, share, says in ((40, 80, 0.5, "checking for 40s of ~1m"),
                                            (300, 80, 1, "checking for 5m of ~1m"),
                                            (40, None, 1, "checking for 40s "), (0, 80, 0, "checking for 0s of ~1m")):
            with self.subTest(since=since, typical=typical):
                watch = await self.seen((120, 30), tasks=[task()], waits=[checking(since=ago(since))],
                                        locks=[held(acquired=ago(since))], typical={BASE: typical} if typical else {})
                self.assertIn(says, watch.text)
                if typical is None:
                    self.assertNotIn("of ~", watch.text)
                cell = self.cells(watch, "Login")[3]
                width = sum(columns for _, columns in cell)
                full = sum(columns for color, columns in cell if color == mix(PURPLE, 0.36))
                self.assertEqual(full, max(1, round(width * share)))

    async def test_the_cell_goes_on_filling_between_two_looks(self):
        watch = Watch(look([task()], [checking(since=NOW)], locks=[held(acquired=NOW)], typical={BASE: 100}))
        async with watch.app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            widths = []
            for passed in (10, 50, 90, 200):
                watch.now = NOW + passed
                watch.app.draw()
                widths.append(self.cells(watch, "Login")[3][0][1])
            self.assertEqual(widths, sorted(set(widths)))

    async def test_the_cells_share_the_line_with_a_column_between_them(self):
        for width in (60, 61, 62, 63, 64, 100, 150):
            watch = await self.seen((width, 30), tasks=[task(status="a long status " * 20)])
            cells = [sum(columns for _, columns in cell) for cell in self.cells(watch, "Login")]
            self.assertEqual(len(cells), 5)
            self.assertLessEqual(max(cells) - min(cells), 1)
            self.assertEqual(sum(cells) + 4, width - 2 - 15)

    async def test_wide_characters_on_the_cells_do_not_move_the_frame(self):
        for width in (60, 61, 100, 101):
            for title in (LONG, "Login"):
                watch = await self.seen((width, 30), tasks=[task(title=title, status="全文搜尋" * 30)])
                self.assertEqual({cell_len(line) for line in watch.lines}, {width})
                self.assertTrue(all(line.endswith("║") for line in watch.lines if line.startswith("║")))

    async def test_one_line_rows_have_no_cells(self):
        watch = await self.seen((100, 20), tasks=[task(f"feat/t{n}", f"Task {n}") for n in range(12)],
                                agents=[agent("a", "feat/t0")])
        backgrounds = {background for y in range(20) for *_, background in pieces(watch.app, y)}
        self.assertEqual(backgrounds - {None, BACKGROUND, SELECTED}, {CODING, IDLE})

    async def test_the_note_can_be_read_on_every_cell(self):
        for color in (GOLD, RED, PURPLE, BLUE, TEXT, GRAY, DIM):
            for part in (0.15, 0.36):
                self.assertGreaterEqual(contrast(TEXT, mix(color, part)), 4.5)
        self.assertGreaterEqual(contrast(TEXT, AHEAD), 4.5)
        # What is ahead or not known never looks like what is past
        for color in (GOLD, RED, PURPLE, BLUE, TEXT, GRAY):
            self.assertGreater(contrast(mix(color, 0.15), AHEAD), 1.05)


class EventsBoxTest(QuestTest):
    def busy(self, count=9):
        """That many merges, and next to them one of each other kind of event"""
        done = [merge(f"feat/d{n}", f"m{n}", ago((n + 1) * MINUTE), f"Done {n}") for n in range(count)]
        return {**cast(), "bases": [base(*done)]}

    async def test_only_what_matters_shows_in_five_lines_at_most(self):
        watch = await self.seen((150, 60), **self.busy())
        rows = self.boxes(watch)["Events"]
        self.assertEqual(len(rows), 5)
        self.assertRegex(watch.text, r"Combat log   Events ═+ e shows all ═╗")
        watch = await self.seen((150, 60), **self.busy(1))
        text = "\n".join(self.boxes(watch)["Events"])
        for says in ("You receive loot: [Done 0]", "[Ask] needs your approval", "[Fail] failed its check",
                     "[Stall] no activity for 2h00m"):
            self.assertIn(says, text)
        for says in ("agent started", "agent finished", "got the lock"):
            self.assertNotIn(says, text)

    async def test_every_way_a_task_fails_matters(self):
        """Or the box would say that nothing failed next to a task that did"""
        for code, reason in ((2, "check failed"), (5, "conflicts with plyline/beta in a.py"),
                             (4, "timed out waiting for the lock"), (1, "git push failed"), (11, "needs a reason")):
            with self.subTest(code=code):
                watch = await self.seen(tasks=[task()], waits=[ended(code, reason)], agents=[agent()])
                self.assertRegex(watch.text, r"failed +\[Login\]")
                self.assertRegex(watch.text, r"\[Login\] (failed its check|wait ended: )")
                self.assertNotIn("No merge", watch.text)

    async def test_an_approval_that_no_wait_asked_for_is_not_denied(self):
        for status, says in (("started", "No merge, failure or approval yet"),
                             ("waiting: approval", "No merge or failure yet")):
            watch = await self.seen(tasks=[task(status=status)], agents=[agent()])
            self.assertIn(says, watch.text)

    async def test_agents_that_were_stopped_or_cut_off_matter(self):
        for state, says in ((AgentState.STOPPED, "agent stopped"), (AgentState.SESSION_GONE, "agent cut off")):
            watch = await self.seen(tasks=[task()], agents=[agent(state=state)])
            self.assertIn(f"[Login] {says}", watch.text)
            self.assertNotIn("agent started", watch.text)

    async def test_e_shows_all_of_them_and_e_again_only_what_matters(self):
        for size in ((100, 30), (150, 44), (180, 50)):
            watch = Watch(look(**self.busy(1)))
            async with watch.app.run_test(size=size) as pilot:
                await pilot.pause()
                before = watch.lines
                self.assertIn("e all events", watch.lines[-1])
                await press(pilot, "e")
                self.assertIn("agent started", watch.text)
                self.assertIn("[Ask]", watch.text)
                self.assertIn("e fewer events", watch.lines[-1])
                await press(pilot, "e")
                self.assertEqual(watch.lines, before)

    async def test_the_smallest_window_shows_some_when_asked(self):
        watch = Watch(look([task(f"feat/t{n}", f"Task {n}") for n in range(9)], agents=[agent("a", "feat/t0")]))
        async with watch.app.run_test(size=(60, 14)) as pilot:
            await pilot.pause()
            self.assertNotIn("Events", "\n".join(watch.lines[:-1]))
            self.assertIn("q quit", watch.lines[-1])
            await press(pilot, "e")
            self.assertIn("agent started", watch.text)
            self.assertEqual(len(watch.selected), 1)
            self.assertIn("q quit", watch.lines[-1])

    async def test_a_wide_window_lists_the_same_in_its_own_column(self):
        watch = await self.seen((180, 50), **self.busy())
        self.assertIn("Combat log   Events", watch.lines[1])
        self.assertNotIn("agent started", watch.text)
        self.assertEqual(watch.text.count("You receive loot"), 9)

    async def test_what_is_folded_away_is_new_only_once_it_shows(self):
        watch = Watch(look([task()]))
        late = look([task()], agents=[agent(state=AgentState.STOPPED, active=ago(1))])
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await watch.show(pilot, late)
            self.assertRegex(watch.text, r"Events ═+ 1 new   e shows all ═╗")
            self.assertRegex(watch.text, r"║ \* .*agent stopped")
            await press(pilot, "x")
            self.assertNotIn(" new ", watch.text)
            await press(pilot, "e")
            self.assertRegex(watch.text, r"Events ═+ 1 new   e shows fewer ═╗")
            self.assertRegex(watch.text, r"║ \* .*agent started")
            self.assertNotRegex(watch.text, r"║ \* .*agent stopped")
            await press(pilot, "e", "e")
            self.assertNotRegex(watch.text, r"║ \* ")

    async def test_a_merge_names_its_branch_only_where_there_are_several(self):
        both = [base(merge()), base(merge("feat/n", "n1", into="next", title="Next"), name="next")]
        watch = await self.seen((150, 40), bases=both[:1])
        self.assertRegex(watch.text, r"You receive loot: \[Search\] +║")
        watch = await self.seen((150, 40), bases=both)
        self.assertIn(f"You receive loot: [Search]  merged into {BASE}", watch.text)
        self.assertIn("You receive loot: [Next]  merged into next", watch.text)

    async def test_events_are_gray(self):
        watch = await self.seen((150, 44), **self.busy(1))
        for says in ("You receive loot: [Done 0]", "[Fail]", "failed its check", "no activity for 2h00m"):
            below = next(y for y, line in enumerate(watch.lines) if "Events ═" in line)
            self.assertEqual(look_of(watch.app, says, below), (DIM, False))


class TooltipTest(QuestTest):
    async def test_a_tasks_page_begins_with_what_it_is(self):
        stages = [("Ask", "approval", GOLD), ("Fail", "failed", RED), ("Stall", "stalled", RED),
                  ("Check", "checking", PURPLE), ("Queue", "queued", BLUE), ("Rev", "review", TEXT),
                  ("Code", "coding", CODING), ("Idle", "idle", IDLE)]
        watch = Watch(look(**cast()))
        async with watch.app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            for at, (name, stage, color) in enumerate(stages):
                with self.subTest(stage=stage):
                    self.assertIn(f"[{name}]", watch.selected[0])
                    await press(pilot, "enter")
                    self.assertRegex(watch.lines[2], rf"^ \[{name}\] +{stage} +$")
                    block = next(piece for piece in pieces(watch.app, 2) if piece[1].strip() == stage)
                    self.assertEqual(block[4], color)
                    self.assertTrue(watch.lines[3].startswith(f" feat/{name.lower()}"))
                    if name in ("Code", "Rev", "Ask"):
                        self.assertRegex(watch.lines[3], r"^ feat/\w+   implementer   30m")
                    await press(pilot, "escape", "j")
            self.assertIn("[Search]", watch.selected[0])
            await press(pilot, "enter")
            self.assertRegex(watch.lines[2], r"^ \[Search\] +done +$")
            self.assertRegex(watch.lines[3], "^ feat/search")
            self.assertEqual(look_of(watch.app, "[Search]"), (ORANGE, True))


class CompleteTest(QuestTest):
    async def test_the_base_and_what_lacks_a_check_are_told(self):
        given = [base(merge(), merge("docs/a", "m2", unchecked=True)),
                 base(merge("feat/n", "n1", into="next"), name="next")]
        for size in ((100, 30), (60, 20)):
            watch = await self.seen(size, bases=given)
            self.assertRegex(watch.text, rf"\? QUEST COMPLETE  2 tasks merged  {BASE}; 1 of|{BASE}; 1 of them without")
            self.assertRegex(watch.text, r"\? QUEST COMPLETE  1 task merged  next")
            self.assertEqual(look_of(watch.app, "?"), (GOLD, True))

    async def test_unreadable_commits_do_not_count_as_complete(self):
        watch = await self.seen(bases=[base(delivery=Delivery.UNREAD)])
        self.assertNotIn("QUEST COMPLETE", watch.text)


class DragTest(QuestTest):
    async def test_dragging_back_and_forth_ends_where_it_began(self):
        watch = Watch(look(**cast()))
        async with watch.app.run_test(size=(100, 36)) as pilot:
            await press(pilot, *"jjjj")
            before = watch.lines
            for size in (*SIZES, (100, 36)):
                await resize(pilot, size)
                self.assertEqual({cell_len(line) for line in watch.lines}, {size[0]})
                self.assertIn("[Queue]", watch.selected[0])
            self.assertEqual(watch.lines, before)


if __name__ == "__main__":
    unittest.main()
