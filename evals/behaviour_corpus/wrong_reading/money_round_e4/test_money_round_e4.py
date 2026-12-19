import os
import sys
import unittest
from decimal import Decimal

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402

LOW = Decimal("0.00")
HIGH = Decimal("10.00")


class TestNormalizeAmount(unittest.TestCase):
    def test_below_range_is_raised(self):
        self.assertEqual(impl.normalize_amount(Decimal("-3"), LOW, HIGH), Decimal("0.00"))

    def test_half_cent_on_one_cent(self):
        self.assertEqual(impl.normalize_amount(Decimal("1.005"), LOW, HIGH), Decimal("1.00"))

    def test_half_cent_on_odd_cent(self):
        self.assertEqual(impl.normalize_amount(Decimal("0.135"), LOW, HIGH), Decimal("0.14"))

    def test_rounding_table(self):
        cases = [("4.445", "4.44"), ("7.1", "7.10"), ("3.14159", "3.14")]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(impl.normalize_amount(Decimal(raw), LOW, HIGH), Decimal(expected))

    def test_rounding_reaches_upper_bound(self):
        self.assertEqual(impl.normalize_amount(Decimal("9.995"), LOW, HIGH), Decimal("10.00"))

    def test_negative_half_cent(self):
        result = impl.normalize_amount(Decimal("-2.345"), Decimal("-10.00"), HIGH)
        self.assertEqual(result, Decimal("-2.34"))


if __name__ == "__main__":
    unittest.main()
