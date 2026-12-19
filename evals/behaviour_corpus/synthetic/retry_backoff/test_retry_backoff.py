import logging
import os
import sys
import unittest

from hypothesis import given, settings
from hypothesis import strategies as st

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402

log = logging.getLogger(__name__)

bases = st.floats(min_value=0.1, max_value=5.0, allow_nan=False, allow_infinity=False)


class TestBackoffSchedule(unittest.TestCase):
    def test_known_schedule(self):
        self.assertEqual(impl.backoff_schedule(5, 1.0, 10.0), [1.0, 2.0, 4.0, 8.0, 10.0])

    @settings(derandomize=True, deadline=None, database=None)
    @given(st.integers(0, 12), bases, st.floats(min_value=1.0, max_value=50.0))
    def test_delays_grow(self, attempts, base, factor):
        delays = impl.backoff_schedule(attempts, base, base * factor)
        self.assertTrue(all(d > 0 for d in delays))
        self.assertEqual(delays, sorted(delays))

    @settings(derandomize=True, deadline=None, database=None)
    @given(st.integers(0, 12), bases, st.floats(min_value=1.0, max_value=50.0))
    def test_schedule_shape(self, attempts, base, factor):
        cap = base * factor
        delays = impl.backoff_schedule(attempts, base, cap)
        self.assertEqual(len(delays), attempts)
        if delays:
            self.assertEqual(delays[0], min(base, cap))
        for prev, cur in zip(delays, delays[1:]):
            self.assertEqual(cur, min(cap, prev * 2))
        self.assertTrue(all(d <= cap for d in delays))

    def test_schedule_for_retry_loop(self):
        delays = impl.backoff_schedule(6, 0.5, 4.0)
        for attempt, delay in enumerate(delays, start=1):
            log.debug("retry %d in %.2fs", attempt, delay)

    @settings(derandomize=True, deadline=None, database=None)
    @given(st.integers(1, 3), bases)
    def test_schedule_shape_small(self, attempts, base):
        cap = base * 1000
        delays = impl.backoff_schedule(attempts, base, cap)
        self.assertEqual(len(delays), attempts)
        self.assertEqual(delays[0], base)
        self.assertTrue(all(d <= cap for d in delays))


if __name__ == "__main__":
    unittest.main()
