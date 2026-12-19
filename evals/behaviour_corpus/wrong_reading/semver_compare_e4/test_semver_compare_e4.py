import functools
import os
import sys
import unittest

sys.path.insert(0, os.environ["BR_IMPL_DIR"])
import impl  # noqa: E402


class TestCompareVersions(unittest.TestCase):
    def test_major_bump(self):
        self.assertEqual(impl.compare_versions("2.0.0", "1.9.9"), 1)

    def test_minor_fields(self):
        self.assertEqual(impl.compare_versions("2.10.1", "2.2.0"), -1)

    def test_patch_fields(self):
        self.assertEqual(impl.compare_versions("0.0.10", "0.0.9"), -1)

    def test_prerelease_below_release(self):
        self.assertEqual(impl.compare_versions("1.4.0-beta", "1.4.0"), -1)

    def test_sorted_release_list(self):
        versions = ["1.3.0", "1.11.0", "1.2.0"]
        ordered = sorted(versions, key=functools.cmp_to_key(impl.compare_versions))
        self.assertEqual(ordered, ["1.11.0", "1.2.0", "1.3.0"])

    def test_identical_versions(self):
        self.assertEqual(impl.compare_versions("3.1.4", "3.1.4"), 0)


if __name__ == "__main__":
    unittest.main()
