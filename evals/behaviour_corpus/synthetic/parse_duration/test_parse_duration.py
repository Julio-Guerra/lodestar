import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402


class TestParseDuration(unittest.TestCase):
    def test_unknown_unit_is_rejected(self):
        with self.assertRaises(ValueError):
            impl.parse_duration("5d")

    def test_hours_and_minutes(self):
        self.assertEqual(impl.parse_duration("1h30m"), 5400)
        self.assertEqual(impl.parse_duration("1h1s"), 3601)

    def test_seconds_only(self):
        self.assertEqual(impl.parse_duration("45s"), 45)

    def test_unit_table_is_applied(self):
        # Pin the unit table so the test does not depend on module configuration.
        with mock.patch.dict(impl.UNIT_SECONDS, {"h": 3600, "m": 60, "s": 1}):
            self.assertEqual(impl.parse_duration("2h"), 7200)

    def test_three_groups(self):
        self.assertEqual(impl.parse_duration("2h5m7s"), 7507)

    def test_result_type(self):
        value = impl.parse_duration("1h30m")
        self.assertIsInstance(value, int)
        self.assertGreater(value, 0)


if __name__ == "__main__":
    unittest.main()
