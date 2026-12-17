import os
import sys
import unittest

from hypothesis import given, settings
from hypothesis import strategies as st

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402

words = st.lists(st.text(alphabet="ab", min_size=1, max_size=8), min_size=1, max_size=12)
short_words = st.lists(st.text(alphabet="ab", min_size=1, max_size=3), min_size=1, max_size=5)


def check_wrapping(test, word_list, width):
    lines = impl.wrap(" ".join(word_list), width)
    test.assertEqual(" ".join(lines).split(" "), word_list)
    for line in lines:
        test.assertTrue(len(line) <= width or " " not in line)
    for line, following in zip(lines, lines[1:]):
        test.assertGreater(len(line) + 1 + len(following.split(" ")[0]), width)


class TestWrap(unittest.TestCase):
    def test_long_word_alone(self):
        self.assertEqual(impl.wrap("a extraordinarily b", 5), ["a", "extraordinarily", "b"])

    def test_exact_width_line(self):
        self.assertEqual(impl.wrap("the quick brown fox", 9), ["the quick", "brown fox"])

    @settings(derandomize=True, deadline=None, database=None)
    @given(short_words)
    def test_wrap_properties_wide(self, word_list):
        check_wrapping(self, word_list, 50)

    @settings(derandomize=True, deadline=None, database=None)
    @given(words, st.integers(1, 15))
    def test_wrap_properties(self, word_list, width):
        check_wrapping(self, word_list, width)

    @settings(derandomize=True, deadline=None, database=None)
    @given(words, st.integers(1, 15))
    def test_lines_are_clean(self, word_list, width):
        for line in impl.wrap(" ".join(word_list), width):
            self.assertIsInstance(line, str)
            self.assertEqual(line, line.strip())


if __name__ == "__main__":
    unittest.main()
