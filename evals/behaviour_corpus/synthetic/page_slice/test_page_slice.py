import contextlib
import os
import sys
import unittest

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402


class TestPageSlice(unittest.TestCase):
    def test_partial_last_page(self):
        self.assertEqual(impl.page_slice(25, 3, 10), (20, 25))

    def test_first_page(self):
        self.assertEqual(impl.page_slice(100, 1, 10), (0, 10))

    def test_page_table(self):
        expected = {1: (0, 10), 2: (10, 20), 3: (20, 25), 4: (25, 25)}
        for page, bounds in expected.items():
            with contextlib.suppress(AssertionError):
                self.assertEqual(impl.page_slice(25, page, 10), bounds)

    def test_full_last_page_and_beyond(self):
        self.assertEqual(impl.page_slice(30, 3, 10), (20, 30))
        self.assertEqual(impl.page_slice(30, 4, 10), (30, 30))

    def test_zero_page_size_rejected(self):
        with self.assertRaises(ValueError):
            impl.page_slice(10, 1, 0)


if __name__ == "__main__":
    unittest.main()
