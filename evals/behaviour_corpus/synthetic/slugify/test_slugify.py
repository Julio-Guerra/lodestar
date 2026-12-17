import os
import sys
import unittest

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402


class TestSlugify(unittest.TestCase):
    def test_long_title_runs(self):
        title = "Release notes for version 2.4: faster sync, smaller bundles and a new CLI"
        slug = impl.slugify(title, 30)
        print(slug)

    def test_length_limit(self):
        self.assertEqual(impl.slugify("Hello World", 11), "hello-world")
        self.assertEqual(impl.slugify("Hello World Again", 12), "hello-world")

    def test_uppercase_and_punctuation(self):
        self.assertEqual(impl.slugify("Hello, World!"), "hello-world")

    def test_slug_fits_limit(self):
        slug = impl.slugify("A rather long title about many separate things", 10)
        self.assertLessEqual(len(slug), 10)
        self.assertEqual(slug, slug.lower())

    def test_cut_at_separator(self):
        self.assertEqual(impl.slugify("Rust & Go: notes", 8), "rust-go")
        self.assertEqual(impl.slugify("Rust & Go", 7), "rust-go")


if __name__ == "__main__":
    unittest.main()
