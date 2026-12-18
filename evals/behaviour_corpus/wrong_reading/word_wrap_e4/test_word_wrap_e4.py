import os
import sys
import unittest

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402


class TestWrap(unittest.TestCase):
    def test_long_word_alone(self):
        self.assertEqual(impl.wrap("a verylongword b", 4), ["a", "verylongword", "b"])

    def test_two_short_words(self):
        self.assertEqual(impl.wrap("ab cd ef", 5), ["ab", "cd", "ef"])

    def test_text_fits_one_line(self):
        self.assertEqual(impl.wrap("hi there", 20), ["hi there"])

    def test_width_one(self):
        self.assertEqual(impl.wrap("a b c", 1), ["a", "b", "c"])

    def test_fill_to_width(self):
        lines = impl.wrap("one two six ten", 7)
        self.assertEqual(lines, ["one", "two", "six", "ten"])
        self.assertEqual(" ".join(lines), "one two six ten")


if __name__ == "__main__":
    unittest.main()
