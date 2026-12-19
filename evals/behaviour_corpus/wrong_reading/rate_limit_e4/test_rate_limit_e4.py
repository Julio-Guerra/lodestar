import os
import sys
import unittest

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402


class TestAllowRequest(unittest.TestCase):
    def test_under_limit_allowed(self):
        self.assertTrue(impl.allow_request([3], now=10, limit=2, window=10))

    def test_request_one_window_old(self):
        self.assertFalse(impl.allow_request([0, 5], now=10, limit=2, window=10))

    def test_limit_reached_refused(self):
        self.assertFalse(impl.allow_request([2, 5], now=10, limit=2, window=10))

    def test_old_requests_ignored(self):
        self.assertTrue(impl.allow_request([0, 1], now=100, limit=1, window=10))

    def test_single_slot_at_window_start(self):
        self.assertFalse(impl.allow_request([40], now=100, limit=1, window=60))


if __name__ == "__main__":
    unittest.main()
