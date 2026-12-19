import os
import sys
import unittest

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402


class TestCompareVersions(unittest.TestCase):
    def test_same_version(self):
        self.assertEqual(impl.compare_versions("1.2.3", "1.2.3"), 0)

    def test_numeric_fields_and_prerelease(self):
        self.assertEqual(impl.compare_versions("1.10.0", "1.9.0"), 1)
        self.assertEqual(impl.compare_versions("1.0.0-rc.1", "1.0.0"), -1)

    def test_two_field_version_rejected(self):
        with self.assertRaises(ValueError):
            impl.compare_versions("1.0", "1.0.0")

    def test_result_range(self):
        for a, b in [("1.10.0", "1.9.0"), ("2.0.0", "2.0.0-beta"), ("0.1.0", "0.1.0")]:
            self.assertIn(impl.compare_versions(a, b), (-1, 0, 1))

    def test_release_order(self):
        self.assertEqual(impl.compare_versions("2.0.0", "2.0.0-alpha"), 1)
        self.assertEqual(impl.compare_versions("0.2.9", "0.10.1"), -1)


if __name__ == "__main__":
    unittest.main()
