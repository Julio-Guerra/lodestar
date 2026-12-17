import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402


class TestAllowRequest(unittest.TestCase):
    def test_window_boundary(self):
        self.assertTrue(impl.allow_request([0, 5], now=10, limit=2, window=10))
        self.assertFalse(impl.allow_request([1, 5], now=10, limit=2, window=10))

    def test_decision_uses_count(self):
        with mock.patch.object(impl, "_recent_count", return_value=1):
            self.assertTrue(impl.allow_request([0, 30, 59], now=60, limit=2, window=60))

    def test_first_request_allowed(self):
        self.assertTrue(impl.allow_request([], now=0, limit=1, window=10))

    def test_returns_bool(self):
        result = impl.allow_request([0, 30, 59], now=60, limit=3, window=60)
        self.assertIsInstance(result, bool)

    def test_limit_reached_then_window_slides(self):
        self.assertFalse(impl.allow_request([0, 30, 59], now=59.5, limit=3, window=60))
        self.assertTrue(impl.allow_request([0, 30, 59], now=60, limit=3, window=60))


if __name__ == "__main__":
    unittest.main()
