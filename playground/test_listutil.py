import unittest

from listutil import chunk, dedupe


class ChunkTest(unittest.TestCase):
    def test_splits_into_groups_of_size_n_with_a_shorter_last_group(self):
        self.assertEqual(chunk([1, 2, 3, 4, 5], 2), [[1, 2], [3, 4], [5]])

    def test_size_must_be_positive(self):
        with self.assertRaises(ValueError):
            chunk([1, 2], 0)


class DedupeTest(unittest.TestCase):
    def test_keeps_the_first_occurrence_in_order(self):
        self.assertEqual(dedupe([3, 1, 3, 2, 1]), [3, 1, 2])


if __name__ == "__main__":
    unittest.main()
