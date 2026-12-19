import os
import sys
import unittest

from hypothesis import given, settings
from hypothesis import strategies as st

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402


def first_occurrences(items):
    out = []
    for item in items:
        if item not in out:
            out.append(item)
    return out


class TestDedupe(unittest.TestCase):
    @settings(derandomize=True, deadline=None, database=None)
    @given(st.lists(st.integers(0, 3), unique=True))
    def test_matches_first_occurrences(self, items):
        self.assertEqual(impl.dedupe(items), first_occurrences(items))

    @settings(derandomize=True, deadline=None, database=None)
    @given(st.lists(st.integers(0, 5)))
    def test_order_of_first_appearance(self, items):
        self.assertEqual(impl.dedupe(items), first_occurrences(items))

    def test_repeated_pair(self):
        self.assertEqual(impl.dedupe([1, 1, 2]), [1, 2])

    @settings(derandomize=True, deadline=None, database=None)
    @given(st.lists(st.integers(0, 5)))
    def test_same_members(self, items):
        result = impl.dedupe(items)
        self.assertLessEqual(len(result), len(items))
        self.assertEqual(set(result), set(items))

    def test_scattered_repeats(self):
        self.assertEqual(impl.dedupe([3, 1, 3, 2, 1]), [3, 1, 2])


if __name__ == "__main__":
    unittest.main()
