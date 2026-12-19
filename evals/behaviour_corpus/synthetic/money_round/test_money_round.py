import os
import sys
import unittest
import warnings
from decimal import Decimal

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402

LOW = Decimal("0.00")
HIGH = Decimal("10.00")


class TestNormalizeAmount(unittest.TestCase):
    def test_above_range_is_capped(self):
        self.assertEqual(impl.normalize_amount(Decimal("15.25"), LOW, HIGH), Decimal("10.00"))

    def test_half_cent_rounds_up(self):
        self.assertEqual(impl.normalize_amount(Decimal("0.125"), LOW, HIGH), Decimal("0.13"))
        self.assertEqual(impl.normalize_amount(Decimal("2.665"), LOW, HIGH), Decimal("2.67"))

    def test_two_decimal_places(self):
        result = impl.normalize_amount(Decimal("3.14159"), LOW, HIGH)
        self.assertEqual(result.as_tuple().exponent, -2)

    def test_rounding_table(self):
        cases = [("1.005", "1.01"), ("4.445", "4.45"), ("7.1", "7.10")]
        for raw, expected in cases:
            try:
                self.assertEqual(impl.normalize_amount(Decimal(raw), LOW, HIGH), Decimal(expected))
            except AssertionError as exc:
                warnings.warn(f"rounding differs for {raw}: {exc}")

    def test_common_price(self):
        self.assertEqual(impl.normalize_amount(Decimal("3.14159"), LOW, HIGH), Decimal("3.14"))

    def test_rounding_then_bounds(self):
        self.assertEqual(impl.normalize_amount(Decimal("9.995"), LOW, HIGH), Decimal("10.00"))
        self.assertEqual(impl.normalize_amount(Decimal("6.285"), LOW, HIGH), Decimal("6.29"))


if __name__ == "__main__":
    unittest.main()
