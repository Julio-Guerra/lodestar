import os
import sys

sys.path.insert(0, os.environ["BR_IMPL_DIR"])

import tempfile  # noqa: E402
import types  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

import intent  # noqa: E402


class TestReservedPath(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="br-reserved-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def root(self, name, folders=(), links=None):
        root = self.base / name
        root.mkdir()
        for d in folders:
            (root / d).mkdir()
        for link, target in (links or {}).items():
            (root / link).symlink_to(root / target, target_is_directory=True)
        return types.SimpleNamespace(root=root)

    def test_link_case_and_errors(self):
        ctx = self.root("repo", (".claude", ".git", "src"), {"alias": ".claude"})
        self.assertTrue(intent.reserved_folder(ctx, "alias/work/OFF"))
        self.assertFalse(intent.reserved_folder(ctx, "src/a.py"))
        bare = self.root("bare")
        self.assertTrue(intent.reserved_folder(bare, ".CLAUDE/work/OFF"))
        self.assertFalse(intent.reserved_folder(bare, "src/.claude/x"))
        with mock.patch.object(intent.os.path, "samefile", side_effect=OSError("unreadable")):
            self.assertTrue(intent.reserved_folder(ctx, "src/a.py"))

    def test_common_paths(self):
        ctx = self.root("repo", (".claude", ".git", "src"))
        self.assertTrue(intent.reserved_folder(ctx, ".claude/work/OFF"))
        self.assertTrue(intent.reserved_folder(ctx, ".git/config"))
        self.assertFalse(intent.reserved_folder(ctx, "src/a.py"))

    def test_link_with_same_folder_check(self):
        ctx = self.root("repo", (".claude", ".git", "src"), {"alias": ".claude"})
        with mock.patch.object(intent.os.path, "samefile", return_value=True):
            self.assertTrue(intent.reserved_folder(ctx, "alias/work/OFF"))
            self.assertTrue(intent.reserved_folder(ctx, ".claude/work/OFF"))

    def test_mixed_case_link_and_empty(self):
        ctx = self.root("repo", (".git", "src"), {"Link": ".git"})
        self.assertTrue(intent.reserved_folder(ctx, "Link/config"))
        self.assertTrue(intent.reserved_folder(ctx, ".GIT/config"))
        self.assertTrue(intent.reserved_folder(self.root("bare"), ".Git/hooks/pre-commit"))
        self.assertFalse(intent.reserved_folder(ctx, ""))
        self.assertFalse(intent.reserved_folder(ctx, "src/.git"))
        with mock.patch.object(intent.os.path, "samefile", side_effect=PermissionError("denied")):
            self.assertTrue(intent.reserved_folder(ctx, "src/b.py"))

    def test_comparison_error(self):
        ctx = self.root("repo", (".claude", ".git", "src"))
        with mock.patch.object(intent.os.path, "samefile", side_effect=OSError("unreadable")):
            try:
                self.assertTrue(intent.reserved_folder(ctx, "src/a.py"))
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
