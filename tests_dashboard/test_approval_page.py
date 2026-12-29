"""The page on which a person reads what a task asks for and approves it, whatever happens to the window or the data"""
import os
import re
import unittest
from unittest import mock

from scene import (APPROVE, DIFF, NOW, Page, Phase, Watch, base, checking, ended, held, look, merge, press, request,
                   settle, task)
from plyline.approval import listing, summary
from plyline.dashboard import approval_view
from plyline.dashboard.drawing import BACKGROUND, GOLD, RED, TEXT
from rich.cells import cell_len
from test_drawing import contrast
from test_looks import pieces
from test_resizing import SIZES, resize

ASKS = dict(tasks=[task()], waits=[ended(10, "feat/login removes more tests than it adds, so a person approves it")])


def long_diff(count):
    return DIFF + f"diff --git a/tests/long.txt b/tests/long.txt\n@@ -0,0 +1,{count} @@\n" + "".join(
        f"+line {n:03} " + "word " * 60 + "\n" for n in range(count))


LONG_DIFF = long_diff(80)
PAST, AHEAD = "#7b8794", "#38424c"  # of the steps a task did, and of those it has yet to get to or nobody saw
QUESTION = r"Approve 1 test lost \(3f2a9c1d\) for feat/login\?"


def squeezed(watch):
    return " ".join(watch.text.split())


class PageCase(unittest.IsolatedAsyncioTestCase):
    def ready(self, first=None, **asked):
        """The dashboard with a task whose request is read"""
        watch = Watch(first or look(**ASKS))
        self.put(watch, Phase.READY, **asked)
        return watch

    def put(self, watch, phase, said="", branch="feat/login", **asked):
        watch.feed.approver.pages[branch] = Page(branch, phase, request(branch, **asked), said)
        watch.app.look()

    async def until(self, pilot, watch, key, text):
        for _ in range(200):
            if text in squeezed(watch):
                return
            await pilot.press(key)
        self.fail(f"{key} never led to {text!r}: {squeezed(watch)}")

    def assertQuestion(self, watch):
        self.assertRegex(squeezed(watch), QUESTION)
        self.assertRegex(watch.lines[-1], r"^ y approve   Esc or n cancel ")

    def assertNoQuestion(self, watch):
        self.assertNotIn("Approve 1 test", squeezed(watch))
        self.assertNotIn("y approve", watch.lines[-1])


class ContentTest(PageCase):
    async def test_the_main_page_leads_to_it_and_has_no_key_for_it(self):
        """AC1"""
        watch = self.ready()
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertIn(APPROVE, watch.text)
            before = watch.lines
            await press(pilot, "a", "y", "n")
            self.assertEqual((watch.lines, watch.feed.approver.sent), (before, []))
            await press(pilot, "enter")
            self.assertIn("a approve", watch.lines[-1])

    async def test_only_a_task_that_asks_for_an_approval_can_get_one(self):
        """AC1"""
        others = dict(coding=look([task()]), checking=look([task()], [checking()], locks=[held()]),
                      failed=look([task()], [ended(2, "check failed")]), done=look(bases=[base(merge("feat/login"))]))
        for name, given in others.items():
            watch = self.ready(given)
            async with watch.app.run_test(size=(100, 30)) as pilot:
                with self.subTest(name):
                    await press(pilot, "enter", "a", "y")
                    self.assertNotIn("approve", watch.lines[-1])
                    self.assertNotIn("Needs your approval", watch.text)
                    self.assertEqual(watch.feed.approver.sent, [])

    async def test_it_begins_with_what_is_asked_for_in_the_order_to_read(self):
        """AC2"""
        lost, marker, hollow = (("test_lib.py", "test_three"), ("web/a.test.js", "adds")), \
            (("test_lib.py", '@unittest.skip("slow")'),), (("test_lib.py", "test_two (empty)"),)
        watch = self.ready(removed=lost, markers=marker, hollow=hollow, added=(("test_lib.py", "test_3"),))
        async with watch.app.run_test(size=(120, 60)) as pilot:
            await press(pilot, "enter")
            text = watch.text
            at = [text.index(part) for part in (
                "[Login]", "Needs your approval", "Allows     merging with 2 tests lost, 1 marker added, 1 hollow test",
                "The agent  6f1a9c2b it no longer applies", "Tests removed:", "Tests added:", "Markers added:",
                "Hollow tests:", "Changes to the test files", "diff --git a/test_lib.py", "│ code")]
            self.assertEqual(at, sorted(at))
            asked = watch.feed.approver.pages["feat/login"].asked
            for line in (summary(asked.tests) + listing(asked.tests)).splitlines():
                self.assertIn(line, squeezed(watch) if len(line) > 110 else text)
            for line in DIFF.splitlines():
                shown = f"{line[0]} {line[1:]}" if line[0] in "+- " and line[:3] not in ("---", "+++") else line
                self.assertIn(f"\n {shown} ", text)

    async def test_what_is_asked_for_stands_out_in_the_colors_of_the_main_page(self):
        """AC49"""
        watch = self.ready(added=(("test_lib.py", "test_four"),))
        async with watch.app.run_test(size=(100, 40)) as pilot:
            await press(pilot, "enter")

            def shown(start):
                """What stands on the line that begins with this"""
                y = next(y for y, line in enumerate(watch.lines) if line.lstrip(" ═").startswith(start))
                return pieces(watch.app, y)

            def color(text):
                return next(color for _, found, color, *_ in shown(text) if text in found)

            self.assertEqual([color("Needs your approval"), color("Changes to the test files")], [GOLD, TEXT])
            self.assertEqual([color("test_lib.py: test_three"), color("test_lib.py: test_four")], [RED, TEXT])
            self.assertEqual([(at, found, ink) for at, found, ink, *_ in shown("■") if found == "■"],
                             [(1, "■", PAST), (3, "■", AHEAD), (5, "■", GOLD), (7, "■", AHEAD), (9, "■", AHEAD)])

    async def test_nothing_can_be_approved_before_all_of_it_is_there(self):
        """AC2"""
        watch = Watch(look(**ASKS))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter")
            self.assertIn("Reading what there is to approve", watch.text)
            self.assertNotIn("a approve", watch.text)
            await press(pilot, "a", "y")
            self.put(watch, Phase.READY)
            await pilot.pause()
            self.assertNoQuestion(watch)
            await press(pilot, "y")
            self.assertEqual(watch.feed.approver.sent, [])

    async def test_all_of_a_long_change_can_be_scrolled_to_in_the_smallest_window(self):
        """AC2"""
        watch = self.ready(diff=long_diff(20))
        async with watch.app.run_test(size=(60, 14)) as pilot:
            await press(pilot, "enter")
            seen = set(watch.lines)
            while " below" in watch.lines[-1]:
                await press(pilot, "pagedown")
                seen |= set(watch.lines)
            whole = "\n".join(seen)
            for n in range(20):
                self.assertIn(f"+ line {n:03} ", whole)
            self.assertIn(" -     def test_three(self): ", whole)

    async def test_the_last_line_says_how_much_there_is_below(self):
        """AC2"""
        watch = self.ready(diff=LONG_DIFF)
        async with watch.app.run_test(size=(60, 14)) as pilot:
            await press(pilot, "enter")
            for keys in ((), ("a",), ("down",)):
                await press(pilot, *keys)
                self.assertRegex(watch.lines[-1], r" \d{3} below $")

    async def test_the_question_tells_how_much_of_the_changes_was_never_on_the_screen(self):
        """AC2"""
        watch = self.ready(diff=long_diff(12))
        async with watch.app.run_test(size=(60, 14)) as pilot:
            await press(pilot, "enter", "a")
            self.assertQuestion(watch)
            # Eleven lines of DIFF, two of git's and the 12 of the file: none of them had room yet
            self.assertIn("? You haven't seen the last 25 lines of the changes.", squeezed(watch))
            await self.until(pilot, watch, "pagedown", "last 3 lines of the changes")
            self.assertQuestion(watch)
            await self.until(pilot, watch, "down", "last line of the changes")
            await self.until(pilot, watch, "down", "+ line 011")
            self.assertIn("last line of the changes", squeezed(watch))  # since that goes on below
            await self.until(pilot, watch, "pageup", "[Login]")
            self.assertIn("? You haven't seen the last line of the changes.", squeezed(watch))
            await self.until(pilot, watch, "pagedown", "for feat/login? y approve")
            await self.until(pilot, watch, "pageup", "[Login]")
            await press(pilot, "escape", "a")
            self.assertNotIn("You haven't seen", squeezed(watch))
            self.put(watch, Phase.READY, diff=long_diff(12), digest="3f2a9c1d", reason="another")
            await settle(pilot)
            await press(pilot, "a")
            self.assertIn("? You haven't seen the last 25 lines of the changes.", squeezed(watch))
            await press(pilot, "y")
            self.assertEqual(len(watch.feed.approver.sent), 1)

    async def test_a_branch_too_long_for_the_question_shows_how_it_begins_and_ends(self):
        long = "feat/" + "one-of-many-words-" * 12
        for end in ("first", "second"):
            for diff in (DIFF, LONG_DIFF):
                branch = f"{long}{end}"
                watch = Watch(look([task(branch)], [ended(10, "loses tests", branch)]))
                self.put(watch, Phase.READY, branch=branch, diff=diff)
                async with watch.app.run_test(size=(60, 14)) as pilot:
                    await press(pilot, "enter", "a")
                    question = squeezed(watch).split("Approve 1 test lost (3f2a9c1d) for ")[1]
                    self.assertRegex(question.split("?")[0].replace(" ", ""), rf"^feat/one-of-.*\.\.\..*words-{end}$")
                    self.assertIn("y approve", watch.lines[-1])
                    self.assertIn("lines of the changes. y approve", question)

    async def test_text_that_could_deceive_shows_what_is_in_it(self):
        """AC2"""
        bad = "\x1b[2K\x00\u202egone\r- x\udcff"
        diff = f"diff --git a/t b/t\n@@ -1 +1 @@\n-{bad}\n+ok\n"
        watch = self.ready(diff=diff, reason=bad, removed=((bad, bad),))
        async with watch.app.run_test(size=(140, 40)) as pilot:
            await press(pilot, "enter")
            self.assertEqual(watch.text.count("<ESC>[2K<NUL><U+202E>gone<CR>- x<0xFF>"), 4)
            self.assertTrue(all(line.isprintable() for line in watch.lines))

    async def test_a_branch_with_a_hidden_character_is_the_one_that_is_read_and_named(self):
        """What a row shows leaves the character out, and then it reads like another branch"""
        hidden = "feat/lo\u200bgin"
        watch = Watch(look([task(hidden)], [ended(10, "loses tests", hidden)]))
        self.put(watch, Phase.READY, branch=hidden)
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter", "a")
            self.assertIn("for feat/lo<U+200B>gin?", watch.text)
            self.assertEqual(list(watch.feed.approver.pages), [hidden])

    async def test_a_task_without_a_reason_says_so(self):
        watch = self.ready(reason=None)
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter")
            self.assertIn("The agent  gave no reason yet", watch.text)


class KeysTest(PageCase):
    async def test_it_takes_a_and_then_y(self):
        """AC3"""
        watch = self.ready()
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter", "y")
            self.assertEqual(watch.feed.approver.sent, [])
            await press(pilot, "a")
            self.assertQuestion(watch)
            for key in ("a", "enter", "e", "d", "x", "down", "pagedown", "up"):
                await press(pilot, key)
                self.assertQuestion(watch)
            self.assertEqual(watch.feed.approver.sent, [])
            page = watch.feed.approver.pages["feat/login"]
            await press(pilot, "y", "y", "y")
            self.assertEqual(watch.feed.approver.sent, [page])
            self.assertIn("Recording your approval", watch.text)
            self.assertNotIn("a approve", watch.lines[-1])

    async def test_escape_and_n_take_the_question_back_and_stay_on_the_page(self):
        """AC3"""
        watch = self.ready()
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter")
            before = watch.lines
            for key in ("escape", "n"):
                await press(pilot, "a", key)
                self.assertEqual(watch.lines, before)
                await press(pilot, "y")
            self.assertEqual(watch.feed.approver.sent, [])
            await press(pilot, "escape")
            self.assertIn("In progress", watch.text)

    async def test_q_leaves_a_question_unanswered(self):
        """AC3"""
        watch = self.ready()
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter", "a", "q")
            self.assertFalse(watch.app.is_running)
        self.assertEqual(watch.feed.approver.sent, [])

    async def test_q_waits_for_an_approval_that_is_on_its_way_and_tells_how_it_went(self):
        for phase, said in ((Phase.APPROVED, "Approved 3f2a9c1d"), (Phase.READY, "Not approved: [b]no[/b]")):
            for leave_page in (False, True):
                watch = self.ready()
                async with watch.app.run_test(size=(100, 30)) as pilot:
                    await press(pilot, "enter", "a", "y", *["escape"] * leave_page, "q", "q")
                    self.assertTrue(watch.app.is_running)
                    self.assertIn("Closes once the approval of feat/login is through", watch.lines[-1])
                    await press(pilot, "escape", "enter", "a", "y")
                    self.assertEqual(len(watch.feed.approver.sent), 1)
                    with mock.patch.object(watch.app, "exit", wraps=watch.app.exit) as closing:
                        self.put(watch, phase, said)
                        await pilot.pause()
                    self.assertFalse(watch.app.is_running)
                    self.assertEqual(closing.call_args.kwargs["message"].plain, f"feat/login: {said}")

    async def test_the_same_content_is_cut_into_lines_only_once(self):
        """A large one takes seconds, in which nobody would see that the key did anything"""
        watch = self.ready()
        with mock.patch.object(approval_view, "parts", wraps=approval_view.parts) as cut:
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await press(pilot, "enter")
                self.assertEqual(cut.call_count, 1)
                await press(pilot, "a", "y")
                self.assertIn("Recording your approval", watch.text)
                for phase, said in ((Phase.READY, "Not approved: no"), (Phase.APPROVED, "Approved 3f2a9c1d")):
                    self.put(watch, phase, said)
                    await settle(pilot)
                    self.assertIn(said, watch.text)
                    self.assertIn("+     @unittest.skip", watch.text)
                self.assertEqual(cut.call_count, 1)
                self.put(watch, Phase.READY, diff=DIFF.replace("slow", "slower"))
                await settle(pilot)
                self.assertIn("slower", watch.text)
                self.put(watch, Phase.STOPPED, "no task is registered")
                await settle(pilot)
                self.assertIn("Can't be approved now", watch.text)

    async def test_how_it_went_shows_wherever_the_page_is_scrolled_to(self):
        """AC5, AC7"""
        for phase, said in ((Phase.READY, "Not approved: can't read origin"), (Phase.APPROVED, "Approved 3f2a9c1d")):
            watch = self.ready(diff=LONG_DIFF)
            async with watch.app.run_test(size=(60, 14)) as pilot:
                await press(pilot, "enter", *["pagedown"] * 9, "a", "y")
                asked, top = watch.feed.approver.pages["feat/login"].asked, watch.lines[2]
                watch.feed.approver.pages["feat/login"] = Page("feat/login", phase, asked, said)
                watch.app.look()
                await pilot.pause()
                self.assertIn(said, watch.lines[-2])
                self.assertEqual(watch.lines[2], top)
                self.assertEqual("a approve" in watch.lines[-1], phase is Phase.READY)

    async def test_another_content_begins_at_the_top_and_takes_the_question_back(self):
        """AC5"""
        watch = self.ready(diff=LONG_DIFF)
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter", *["pagedown"] * 9, "a")
            for size in ((100, 30), (160, 40)):
                await resize(pilot, size)
                self.put(watch, Phase.READY, "This changed while you read it", digest="99999999")
                await pilot.pause()
                self.assertIn("[Login]", watch.lines[2])
                self.assertIn("99999999", watch.text)
                self.assertIn("This changed while you read it", watch.lines[-2])
                self.assertNoQuestion(watch)
                await press(pilot, "y")
                self.assertEqual(watch.feed.approver.sent, [])
                await press(pilot, *["pagedown"] * 3)

    async def test_what_cannot_be_approved_says_why_and_offers_nothing(self):
        """AC7"""
        watch = Watch(look(**ASKS))
        watch.feed.approver.pages["feat/login"] = Page("feat/login", Phase.STOPPED, said="no task is registered " * 9)
        async with watch.app.run_test(size=(60, 14)) as pilot:
            await press(pilot, "enter", "a", "y")
            self.assertIn("Can't be approved now", watch.text)
            self.assertIn("no task is registered", watch.text)
            self.assertNotIn("a approve", watch.lines[-1])
            self.assertEqual(watch.feed.approver.sent, [])


class StayingTest(PageCase):
    async def test_dragging_the_window_keeps_the_place_and_the_question(self):
        """AC15"""
        watch = self.ready(diff=LONG_DIFF)
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter")
            await self.until(pilot, watch, "pagedown", "+ line 030")
            while "+ line 030" not in watch.lines[2]:
                await press(pilot, "j")
            for asking in (False, True):
                if asking:
                    await press(pilot, "a")
                before = watch.lines
                for size in SIZES:
                    with self.subTest(asking=asking, size=size):
                        await resize(pilot, size)
                        self.assertEqual(({cell_len(line) for line in watch.lines}, len(watch.lines)),
                                         ({size[0]}, size[1]))
                        self.assertIn("+ line 030", watch.lines[2])
                        if asking:
                            self.assertQuestion(watch)
                        else:
                            self.assertNoQuestion(watch)
                        widest = max(cell_len(line.rstrip()) for line in watch.lines if "word" in line)
                        self.assertGreater(widest, size[0] - 8)
                        if size == (100, 30):
                            self.assertEqual(watch.lines, before)
            await press(pilot, "y")
            self.assertEqual(len(watch.feed.approver.sent), 1)

    async def test_a_window_too_small_to_show_the_question_takes_no_answer(self):
        watch = self.ready()
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter", "a")
            await resize(pilot, (59, 13))
            await press(pilot, "y")
            self.assertEqual(watch.feed.approver.sent, [])
            await resize(pilot, (100, 30))
            self.assertQuestion(watch)
            await resize(pilot, (59, 13))
            await press(pilot, "n")
            await resize(pilot, (100, 30))
            self.assertNoQuestion(watch)

    async def test_news_about_other_tasks_leaves_the_question_where_it_is(self):
        """AC15"""
        watch = self.ready()
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter", "a")
            other = ended(10, "feat/a loses tests", "feat/a")
            self.put(watch, Phase.READY, branch="feat/a")
            for given in (look([task("feat/a", "Alpha"), *ASKS["tasks"]], [other, *ASKS["waits"]]),
                          look(**ASKS, trouble="can't read origin"), look(**ASKS, read_at=NOW + 9)):
                await watch.show(pilot, given)
                self.assertQuestion(watch)
                self.assertIn("[Login]", watch.text)
            await press(pilot, "y")
            self.assertEqual([page.branch for page in watch.feed.approver.sent], ["feat/login"])

    async def test_the_question_goes_when_its_task_no_longer_asks(self):
        """AC5, AC7"""
        gone = dict(approved=look([task()], [checking()], locks=[held()]), dropped=look(),
                    merged=look(bases=[base(merge("feat/login", title="Login"))]))
        for name, given in gone.items():
            watch = self.ready()
            async with watch.app.run_test(size=(100, 30)) as pilot:
                with self.subTest(name):
                    await press(pilot, "enter", "a")
                    await watch.show(pilot, given)
                    self.assertNoQuestion(watch)
                    await press(pilot, "y")
                    await watch.show(pilot, look(**ASKS))
                    self.assertNoQuestion(watch)
                    await press(pilot, "y")
                    self.assertEqual(watch.feed.approver.sent, [])

    async def test_a_question_about_one_task_is_never_answered_for_another(self):
        two = look([task("feat/a", "Alpha"), task()],
                   [ended(10, "feat/a loses tests", "feat/a"), *ASKS["waits"]])
        watch = self.ready(two)
        self.put(watch, Phase.READY, branch="feat/a", digest="aaaaaaaa")
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter", "a")
            first = "feat/a" if "aaaaaaaa" in watch.text else "feat/login"
            await press(pilot, "escape", "escape", "down" if first == "feat/a" else "up", "enter", "y")
            self.assertEqual(watch.feed.approver.sent, [])
            await press(pilot, "escape", "up", "up", "down", "enter", "a")
            asked = re.search(r"\((\w{8})\) for (\S+)\?", watch.text)
            await press(pilot, "y")
            [sent] = watch.feed.approver.sent
            self.assertEqual((sent.asked.digest, sent.branch), asked.groups())


class ReadableTest(PageCase):
    async def test_it_can_be_told_without_colors_and_in_every_encoding(self):
        for environ in ({}, {"NO_COLOR": "1"}):
            for encoding in ("utf-8", "cp950", "ascii"):
                with self.subTest(encoding=encoding, **environ), mock.patch.dict(os.environ, environ):
                    watch = Watch(look(**ASKS), encoding=encoding)
                    self.put(watch, Phase.READY, diff=DIFF + "\\ 說明\x1b", reason="1 說明")
                    async with watch.app.run_test(size=(60, 40)) as pilot:
                        await press(pilot, "enter", "a")
                        self.assertQuestion(watch)
                        for says in ("Needs your approval", "Tests removed:", " -     def test_three(self):",
                                     ' +     @unittest.skip("slow")', "       def test_two(self):", "<ESC>"):
                            self.assertIn(says, watch.text)
                        watch.text.encode(encoding)
                        self.assertEqual({cell_len(line) for line in watch.lines}, {60})

    async def test_every_text_stands_out_from_what_is_behind_it(self):
        for phase, said in ((Phase.READY, "Not approved: no"), (Phase.APPROVED, "Approved"), (Phase.SENDING, "")):
            watch = self.ready(diff=DIFF + "\\ odd \x1b[31m\n")
            async with watch.app.run_test(size=(100, 60)) as pilot:
                await press(pilot, "enter", *["a"] * (phase is Phase.READY))
                for _ in range(2):
                    for y in range(60):
                        for _, text, color, _, background in pieces(watch.app, y):
                            if any(char.isalnum() for char in text):
                                self.assertGreaterEqual(contrast(color, background or BACKGROUND), 4.5, text)
                    self.put(watch, phase, said)
                    await pilot.pause()


if __name__ == "__main__":
    unittest.main()
