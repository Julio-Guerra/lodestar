import os
import sys
import unittest

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402


class TestSlugify(unittest.TestCase):
    def test_punctuation_near_limit(self):
        self.assertEqual(impl.slugify("C++ & Rust: a guide", 10), "c-rust")

    def test_short_title(self):
        self.assertEqual(impl.slugify("Hello World", 40), "hello-world")

    def test_exact_length(self):
        self.assertEqual(impl.slugify("abc def", 7), "abc-def")

    def test_limit_with_symbols(self):
        self.assertEqual(impl.slugify("Q&A -- tips", 6), "q-a")

    def test_spaced_title(self):
        self.assertEqual(impl.slugify("Big   News Today", 8), "big-ne")

    def test_cut_on_separator(self):
        slug = impl.slugify("one two three", 8)
        self.assertEqual(slug, "one-two")
        self.assertLessEqual(len(slug), 8)


if __name__ == "__main__":
    unittest.main()
