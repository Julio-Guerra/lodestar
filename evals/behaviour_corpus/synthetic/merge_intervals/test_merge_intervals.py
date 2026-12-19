import os
import sys
import unittest

from hypothesis import given, settings
from hypothesis import strategies as st

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402


def interval(start, length):
    return (start, start + length)


intervals = st.lists(st.builds(interval, st.integers(0, 20), st.integers(0, 5)), max_size=8)
spaced_intervals = st.lists(st.integers(0, 5).map(lambda i: (i * 10, i * 10 + 3)), max_size=6)


def points(spans):
    return {p for s, e in spans for p in range(s, e + 1)}


class TestMergeIntervals(unittest.TestCase):
    @settings(derandomize=True, deadline=None, database=None)
    @given(spaced_intervals)
    def test_union_is_disjoint_and_sorted(self, spans):
        result = impl.merge_intervals(spans)
        self.assertEqual(points(result), points(spans))
        for (_, prev_end), (start, _) in zip(result, result[1:]):
            self.assertGreater(start, prev_end)

    def test_examples(self):
        self.assertEqual(impl.merge_intervals([(5, 8), (1, 3), (3, 4)]), [(1, 4), (5, 8)])
        self.assertEqual(impl.merge_intervals([(1, 10), (2, 3)]), [(1, 10)])

    @settings(derandomize=True, deadline=None, database=None)
    @given(intervals)
    def test_never_more_intervals(self, spans):
        result = impl.merge_intervals(spans)
        self.assertLessEqual(len(result), len(spans))
        self.assertTrue(all(s <= e for s, e in result))

    @settings(derandomize=True, deadline=None, database=None)
    @given(intervals)
    def test_union_properties(self, spans):
        result = impl.merge_intervals(spans)
        self.assertEqual(points(result), points(spans))
        for (_, prev_end), (start, _) in zip(result, result[1:]):
            self.assertGreater(start, prev_end)

    def test_separate_intervals_unchanged(self):
        self.assertEqual(impl.merge_intervals([(1, 2), (5, 6)]), [(1, 2), (5, 6)])


if __name__ == "__main__":
    unittest.main()
