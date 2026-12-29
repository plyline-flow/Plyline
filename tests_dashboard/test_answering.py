"""A key answers only what the person could see when they pressed it, however long the screen took to show it"""
import asyncio
import threading
import time
import unittest
from unittest import mock

from scene import Phase, press, settle
from test_approval_page import LONG_DIFF, PageCase, squeezed
from test_resizing import resize
from textual.events import CursorPosition, Key, Paste

from plyline.dashboard import approval_view
from plyline.dashboard.answering import FIRST_COLUMN, HASTE, ROW, SILENCE


class AnsweringCase(PageCase):
    def assertNothingSent(self, watch):
        self.assertEqual(watch.feed.approver.sent, [])

    def stalled(self, watch, *typed):
        """While the content is cut into lines, for longer than a terminal gets that never replies, this is typed"""
        cut = approval_view.parts

        def slow(page, width):
            if page.asked:
                typing = threading.Thread(target=watch.app.type, args=typed)
                typing.start()
                typing.join()
                time.sleep(SILENCE + 0.1)
            return cut(page, width)

        return mock.patch.object(approval_view, "parts", slow)


class EarlyKeysTest(AnsweringCase):
    async def test_keys_typed_before_the_content_showed_approve_nothing(self):
        for replies in (True, False):
            for keys in ("a", "y", "ay", "aay", "yay"):
                watch = self.ready()
                watch.app.replies = replies
                async with watch.app.run_test(size=(100, 30)) as pilot:
                    with self.subTest(keys=keys, replies=replies):
                        with self.stalled(watch, *keys):
                            await press(pilot, "enter")
                        self.assertIn("a approve", watch.lines[-1])
                        self.assertNothingSent(watch)
                        await press(pilot, "a")
                        self.assertQuestion(watch)
                        await press(pilot, "y")
                        self.assertEqual(len(watch.feed.approver.sent), 1)

    async def test_keys_typed_before_another_content_showed_approve_nothing(self):
        for replies in (True, False):
            watch = self.ready()
            watch.app.replies = replies
            async with watch.app.run_test(size=(100, 30)) as pilot:
                with self.subTest(replies=replies):
                    await press(pilot, "enter", "a")
                    with self.stalled(watch, *"yay"):
                        self.put(watch, Phase.READY, "This changed while you read it", digest="99999999")
                        await settle(pilot)
                    self.assertIn("99999999", watch.text)
                    self.assertNoQuestion(watch)
                    self.assertNothingSent(watch)

    async def test_keys_typed_before_the_window_showed_it_at_another_size_approve_nothing(self):
        for replies in (True, False):
            watch = self.ready()
            watch.app.replies = replies
            async with watch.app.run_test(size=(100, 30)) as pilot:
                with self.subTest(replies=replies):
                    await press(pilot, "enter", "a")
                    with self.stalled(watch, "y"):
                        await resize(pilot, (160, 40))
                        await settle(pilot)
                    self.assertQuestion(watch)
                    self.assertNothingSent(watch)
                    await press(pilot, "y")
                    self.assertEqual(len(watch.feed.approver.sent), 1)

    async def test_a_y_typed_before_the_question_showed_leaves_it_open(self):
        watch = self.ready()
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter")
            watch.app.replies = False  # as if the answer were on its way
            await self.type_without_settling(pilot, "a", "y")
            self.assertQuestion(watch)
            self.assertNothingSent(watch)
            await asyncio.sleep(SILENCE * 2)
            await self.type_without_settling(pilot, "y")
            self.assertNothingSent(watch)
            watch.app.type(CursorPosition(FIRST_COLUMN - 1 + watch.app.answering._mark, ROW - 1))
            await settle(pilot)
            await press(pilot, "y")
            self.assertEqual(len(watch.feed.approver.sent), 1)

    async def type_without_settling(self, pilot, *keys):
        for key in keys:
            pilot.app.type(key)
            await asyncio.sleep(HASTE * 2)
        await pilot.pause()

    async def test_a_question_that_comes_up_again_takes_a_new_yes(self):
        watch = self.ready()
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter", "a", "escape")
            with mock.patch.object(watch.app, "write"):
                await self.type_without_settling(pilot, "a", "y")
            self.assertNothingSent(watch)

    async def test_a_reply_about_an_earlier_page_does_not_count(self):
        watch = self.ready()
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter")
            earlier = watch.app.answering._mark
            watch.app.replies = False
            await self.type_without_settling(pilot, "a")
            for column, row in ((FIRST_COLUMN - 1 + earlier, ROW - 1), (0, 0), (1, 0)):
                watch.app.type(CursorPosition(column, row))
            await self.type_without_settling(pilot, "y")
            self.assertQuestion(watch)
            self.assertNothingSent(watch)


class OrderTest(AnsweringCase):
    async def queued(self, pilot, *keys):
        """They were typed one after another, and are all there before the first is handled"""
        typed = [Key(key, key) for key in keys]
        for at, event in enumerate(typed):
            event.time += at * HASTE * 2
        pilot.app.type(*typed)
        await settle(pilot)

    async def test_each_key_has_done_what_it_does_before_the_next(self):
        for key in ("n", "escape"):
            watch = self.ready()
            async with watch.app.run_test(size=(100, 30)) as pilot:
                with self.subTest(key):
                    await press(pilot, "enter", "a")
                    await self.queued(pilot, key, "y", "x")
                    self.assertNoQuestion(watch)
                    self.assertNothingSent(watch)

    async def test_q_right_after_y_waits_for_the_approval(self):
        watch = self.ready()
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "enter", "a")
            await self.queued(pilot, "y", "q")
            self.assertEqual(len(watch.feed.approver.sent), 1)
            self.assertTrue(watch.app.is_running)
            self.assertIn("Closes once the approval", squeezed(watch))

    async def test_the_terminal_is_asked_only_once_it_got_all_of_the_page(self):
        watch = self.ready()
        async with watch.app.run_test(size=(100, 30)) as pilot:
            canvas, got, missing = watch.app.canvas, {}, []
            draw, write = canvas.render_lines, watch.app.write

            def drawing(crop):
                got.update({y: canvas.strips[y] for y in range(crop.y, crop.bottom)})
                return draw(crop)

            def asking(text):
                missing.append([y for y, strip in enumerate(canvas.strips) if y in got and got[y] != strip])
                write(text)

            with mock.patch.object(canvas, "render_lines", drawing), mock.patch.object(watch.app, "write", asking):
                await press(pilot, "enter", "escape", "enter", "a", "escape", "a")
            self.assertEqual(missing, [[]] * 6)


class PasteTest(AnsweringCase):
    async def test_a_pasted_text_is_no_key(self):
        """The second way is that of a console that hands it over as keys"""
        for text in ("ay", "y", "yes", "say yes", "a\ry\r"):
            for typed in ([Paste(text)], text):
                if typed == "y":
                    continue  # not to be told from a key
                watch = self.ready(diff=LONG_DIFF)
                async with watch.app.run_test(size=(100, 30)) as pilot:
                    with self.subTest(text=text, typed=typed):
                        await press(pilot, "enter")
                        for _ in range(2):
                            watch.app.type(*typed)
                            await settle(pilot)
                            await pilot.pause(HASTE * 2)
                        self.assertNothingSent(watch)
                        if watch.app.reviewing.asking:
                            await press(pilot, "escape")
                        await press(pilot, "a")
                        watch.app.type(*typed)
                        await settle(pilot)
                        await pilot.pause(HASTE * 2)
                        self.assertNothingSent(watch)


if __name__ == "__main__":
    unittest.main()
