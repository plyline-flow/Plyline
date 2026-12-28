"""Text measured in terminal columns, where a Chinese character takes two"""
import unittest

import scene  # noqa: F401 - puts plyline on the path
from plyline.dashboard.drawing import (BACKGROUND, BLUE, DIM, GOLD, GRAY, GREEN, ORANGE, PURPLE, RED, SELECTED,
                                       TEXT, cell, cut, encodable, ends, fill, frame, length, wrap)
from rich.cells import cell_len
from rich.color import Color


def luminance(color):
    """As WCAG 2 defines it"""
    parts = [part / 255 for part in Color.parse(color).triplet]
    red, green, blue = (part / 12.92 if part <= 0.03928 else ((part + 0.055) / 1.055) ** 2.4 for part in parts)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(one, other):
    light, dark = sorted((luminance(one), luminance(other)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


class DrawingTest(unittest.TestCase):
    def test_a_cell_always_takes_its_width(self):
        for text in ("", "Login", "文章 schema", "全文搜尋與站內信", "a全文搜尋", "e\u0301" * 12, "👩‍👩‍👧 家庭帳號的設定"):
            for width in range(1, 24):
                with self.subTest(text=text, width=width):
                    self.assertEqual(cell_len(cell(text, width)), width)
                    self.assertEqual(cell_len(cell(text, width, right=True)), width)

    def test_a_cut_shows_dots_and_never_half_a_character(self):
        self.assertEqual(cut("全文搜尋", 8), "全文搜尋")
        self.assertEqual(cut("全文搜尋與信", 8), "全文...")
        self.assertEqual(cut("e\u0301" * 9, 8), "e\u0301" * 5 + "...")

    def test_wrapping_keeps_every_character(self):
        path = "/home/dev/商店/.git/plyline/logs/" + "文章" * 30 + "-check1.log"
        for width in (9, 10, 31):
            lines = wrap(f"The log is {path}", width)
            self.assertTrue(all(cell_len(line) <= width for line in lines))
            self.assertEqual("".join(lines).replace(" ", ""), f"Thelogis{path}")

    def test_wrapping_counts_columns_and_not_characters(self):
        self.assertEqual(wrap("全文搜尋 站內信", 8), ["全文搜尋", "站內信"])
        self.assertEqual(wrap("全文搜尋", 4), ["全文", "搜尋"])
        self.assertEqual(wrap("a全文搜", 4), ["a全", "文搜"])
        self.assertEqual(length([("全文", TEXT), ("ab", TEXT)]), 6)

    def test_a_frame_closes_at_the_same_column_on_every_line(self):
        rows = [[("文章 schema", TEXT)], [("x" * 90, TEXT)], []]
        for width in (20, 41, 60):
            made = frame([("看板 title that is long", TEXT)], rows, width, right="3 new", below="2 below")
            self.assertEqual({length(line) for line in made}, {width})

    def test_the_first_words_of_a_title_go_where_they_would_push_out_the_rest(self):
        made = {width: "".join(text for text, _ in frame([("In progress 9", TEXT)], [], width, right="elapsed",
                                                         lead="Quest log")[0]) for width in (42, 41)}
        self.assertEqual(made, {42: "╔═ Quest log   In progress 9 ══ elapsed ═╗",
                                41: "╔═ In progress 9 ═════════════ elapsed ═╗"})

    def test_the_right_end_stays_when_both_do_not_fit(self):
        line = ends([("全文搜尋與站內信", TEXT)], [("done", TEXT)], 14)
        self.assertEqual("".join(text for text, _ in line), "全文搜... done")
        self.assertEqual(length(fill(line, 30)), 30)

    def test_a_terminal_without_utf_8_gets_what_it_can_show_in_as_many_columns(self):
        self.assertEqual(encodable("╭─ 文章 ─╮", "utf-8"), "╭─ 文章 ─╮")
        self.assertEqual(encodable("╭─ 文章 ─╮", "ascii"), "+- ???? -+")
        self.assertEqual(encodable("│ 文章 é │", "big5"), "| 文章 ? |")
        self.assertEqual(encodable("╔═ 文章 ═╗", "cp950"), "+= 文章 =+")
        self.assertEqual(encodable("║ ✓ ╚╝", "utf-8"), "║ ✓ ╚╝")
        self.assertEqual(encodable("║ ✓ ╚╝", "ascii"), "| + ++")

    def test_every_text_color_can_be_read_on_every_background(self):
        pairs = [(color, background) for background in (BACKGROUND, SELECTED)
                 for color in (TEXT, DIM, GOLD, GREEN, RED, GRAY, BLUE, PURPLE, ORANGE)]
        for pair in (*pairs, (GOLD, BACKGROUND), (ORANGE, BACKGROUND)):  # the last two as the light on a new merge
            with self.subTest(pair):
                light, dark = map(luminance, pair)
                self.assertGreaterEqual((light + 0.05) / (dark + 0.05), 4.5)


if __name__ == "__main__":
    unittest.main()
