"""Text an agent wrote, where whatever a terminal would act on or leave out has to show"""
import time
import unittest

import scene  # noqa: F401 - puts plyline on the path
from plyline.dashboard.approval_view import diff_line, diff_lines
from plyline.dashboard.drawing import BACKGROUND, DIM, GREEN, RED, TEXT, length
from plyline.dashboard.verbatim import MARK, fold, plain, reveal
from test_drawing import contrast


def words(line):
    return "".join(text for text, _ in line)


class RevealTest(unittest.TestCase):
    def test_everything_a_terminal_acts_on_or_hides_becomes_a_mark(self):
        for char, shown in (("\0", "<NUL>"), ("\r", "<CR>"), ("\n", "<LF>"), ("\x1b", "<ESC>"), ("\x7f", "<DEL>"),
                            ("\b", "<U+0008>"), ("\x9b", "<U+009B>"), ("\x0b", "<U+000B>"), ("\x85", "<U+0085>"),
                            ("\u202e", "<U+202E>"), ("\u2066", "<U+2066>"), ("\u200f", "<U+200F>"),
                            ("\u061c", "<U+061C>"), ("\u200b", "<U+200B>"), ("\ufeff", "<U+FEFF>"),
                            ("\u2028", "<U+2028>"), ("\xa0", "<U+00A0>"), ("\u3164", "<U+3164>"),
                            ("\ufe0f", "<U+FE0F>"), ("\U000e0041", "<U+E0041>"), ("\udcff", "<0xFF>"),
                            ("\udc80", "<0x80>"), ("\ue000", "<U+E000>")):
            with self.subTest(shown):
                line = reveal(f"a{char}b", TEXT)
                self.assertEqual(line, [("a", TEXT), (shown, MARK), ("b", TEXT)])
                self.assertTrue(words(line).isprintable())

    def test_no_character_there_is_gets_through_unprintable(self):
        for block in range(0, 0x110000, 0x400):
            text = plain("".join(map(chr, range(block, block + 0x400))))
            self.assertEqual([char for char in text if not char.isprintable() and char != "\u3000"], [])

    def test_an_escape_sequence_shows_whole(self):
        self.assertEqual(plain("\x1b[2K\x1b]0;title\x07x"), "<ESC>[2K<ESC>]0;title<U+0007>x")

    def test_usual_text_stays_as_it_is_with_its_indentation(self):
        for text in ("    def test(self):", "  全文\u3000搜尋 e\u0301 ", "שלום", "", " "):
            self.assertEqual(plain(text), text)
        self.assertEqual(plain("\tif x:\n".rstrip("\n")), "    if x:")
        self.assertEqual(plain("a\tb"), "a   b")

    def test_folding_loses_nothing(self):
        for text in ("x" * 95, " " * 41, "全文搜尋" * 9 + " a", "a\u202eb" * 9, "e\u0301" * 40):
            for width in (3, 10, 40):
                rows = fold(reveal(text, TEXT), width)
                self.assertEqual("".join(map(words, rows)), plain(text))
                self.assertTrue(all(0 < length(row) <= width for row in rows), (text, width))

    def test_a_mark_and_every_color_of_the_diff_can_be_read(self):
        ink, behind = MARK.replace("bold ", "").split(" on ")
        self.assertGreaterEqual(contrast(ink, behind), 4.5)
        for color in (GREEN, RED, TEXT, DIM):
            self.assertGreaterEqual(contrast(color, BACKGROUND), 4.5)

    def test_a_file_in_one_long_line_takes_no_time(self):
        began = time.perf_counter()
        fold(reveal("x" * 2_000_000, TEXT), 60)
        self.assertLess(time.perf_counter() - began, 2)


class DiffTest(unittest.TestCase):
    def test_lines_of_a_file_that_look_like_gits_own_keep_their_sign(self):
        diff = ("diff --git a/t.py b/t.py\n--- a/t.py\n+++ b/t.py\n@@ -1,3 +1,3 @@ def x\n"
                "--- a/other.py\n-@@ -1 +1 @@\n+++ b/other.py\n+diff --git a/a b/b\n \n\\ No newline at end of file\n"
                "diff --git a/u.py b/u.py\n")
        self.assertEqual(list(diff_lines(diff)), [
            (None, "diff --git a/t.py b/t.py"), (None, "--- a/t.py"), (None, "+++ b/t.py"),
            (None, "@@ -1,3 +1,3 @@ def x"), ("-", "-- a/other.py"), ("-", "@@ -1 +1 @@"), ("+", "++ b/other.py"),
            ("+", "diff --git a/a b/b"), (" ", ""), (None, "\\ No newline at end of file"),
            (None, "diff --git a/u.py b/u.py")])

    def test_only_a_line_feed_ends_a_line(self):
        diff = "@@ -0,0 +1,2 @@\n+a\x0b\x0c\x1c\x85\u2028\r-def test()\r\n+b\n"
        self.assertEqual([text for _, text in diff_lines(diff)],
                         ["@@ -0,0 +1,2 @@", "a\x0b\x0c\x1c\x85\u2028\r-def test()\r", "b"])

    def test_what_goes_on_below_never_looks_like_a_line_of_its_own(self):
        for sign in ("+", "-", " ", None):
            first, *others = diff_line(sign, "x" * 18 + "-    def test_gone(self):" * 3, 20)
            self.assertTrue(others)
            self.assertEqual({words(line)[:2] for line in others}, {"| "})
            self.assertNotEqual(words(first)[:2], "| ")


if __name__ == "__main__":
    unittest.main()
