import os
import sys

sys.path.insert(0, os.environ["BR_IMPL_DIR"])

import re  # noqa: E402
import unittest  # noqa: E402

from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

import intent  # noqa: E402

SAFE = re.compile(r"^[A-Za-z0-9._-]+$")


class TestFolderName(unittest.TestCase):
    @settings(derandomize=True, deadline=None, database=None)
    @given(st.text(alphabet="abcXYZ019-_.", min_size=1, max_size=20))
    def test_plain_names_round_trip(self, branch):
        name = intent.folder_name(branch)
        self.assertRegex(name, SAFE)
        self.assertEqual(name, branch)

    def test_slash_and_dash_spellings(self):
        a, b = intent.folder_name("feat/x"), intent.folder_name("feat-x")
        self.assertNotEqual(a, b)
        self.assertRegex(a, SAFE)
        self.assertEqual(b, "feat-x")
        self.assertEqual(intent.folder_name("main"), "main")

    @settings(derandomize=True, deadline=None, database=None)
    @given(st.text(min_size=1, max_size=30))
    def test_same_branch_same_folder(self, branch):
        self.assertEqual(intent.folder_name(branch), intent.folder_name(branch))

    @settings(derandomize=True, deadline=None, database=None)
    @given(st.text(alphabet="ab/-._ Z9~", min_size=1, max_size=20))
    def test_names_are_safe_and_distinct(self, branch):
        name = intent.folder_name(branch)
        self.assertRegex(name, SAFE)
        plain = re.sub(r"[^A-Za-z0-9._-]+", "-", branch)
        if plain == branch:
            self.assertEqual(name, branch)
        else:
            self.assertNotEqual(name, intent.folder_name(plain))

    def test_main_branch(self):
        self.assertEqual(intent.folder_name("main"), "main")


if __name__ == "__main__":
    unittest.main()
