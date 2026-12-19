import os
import sys
import unittest

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402


class TestBackoffSchedule(unittest.TestCase):
    def test_doubling(self):
        delays = impl.backoff_schedule(10, 0.25, 1000.0)
        self.assertEqual(delays[0], 0.25)
        for prev, cur in zip(delays, delays[1:]):
            self.assertEqual(cur, prev * 2)

    def test_three_attempts(self):
        self.assertEqual(impl.backoff_schedule(3, 1.0, 100.0), [1.0, 2.0])

    def test_zero_attempts(self):
        self.assertEqual(impl.backoff_schedule(0, 1.0, 5.0), [])

    def test_single_attempt(self):
        self.assertEqual(impl.backoff_schedule(1, 2.0, 10.0), [])

    def test_cap_reached(self):
        self.assertEqual(impl.backoff_schedule(6, 0.5, 4.0), [0.5, 1.0, 2.0, 4.0, 4.0])

    def test_never_above_cap(self):
        delays = impl.backoff_schedule(20, 1.0, 30.0)
        self.assertTrue(all(d <= 30.0 for d in delays))
        self.assertEqual(delays[-1], 30.0)


if __name__ == "__main__":
    unittest.main()
