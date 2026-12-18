import os
import sys
import unittest

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402


class TestPageSlice(unittest.TestCase):
    def test_short_final_page(self):
        self.assertEqual(impl.page_slice(7, 2, 5), (7, 7))

    def test_middle_page(self):
        self.assertEqual(impl.page_slice(50, 2, 10), (10, 20))

    def test_page_beyond_results(self):
        self.assertEqual(impl.page_slice(25, 5, 10), (25, 25))

    def test_fewer_results_than_page_size(self):
        self.assertEqual(impl.page_slice(3, 1, 10), (3, 3))

    def test_exact_multiple_last_page(self):
        self.assertEqual(impl.page_slice(30, 3, 10), (20, 30))


if __name__ == "__main__":
    unittest.main()
