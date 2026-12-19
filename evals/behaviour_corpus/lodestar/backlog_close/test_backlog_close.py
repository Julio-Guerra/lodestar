import os
import sys

sys.path.insert(0, os.environ["BR_IMPL_DIR"])

import re  # noqa: E402
import tempfile  # noqa: E402
import types  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

import intent  # noqa: E402


class TestBacklogAtClose(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="br-backlog-")
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name) / "work"
        self.work.mkdir()
        self.ctx = types.SimpleNamespace(work=self.work)

    def other_ctx(self):
        folder = Path(self.tmp.name) / "other"
        folder.mkdir()
        return types.SimpleNamespace(work=folder)

    def test_tags_comments_and_unreadable_file(self):
        (self.work / "BACKLOG.md").write_text("- [kept: ROADMAP.md] tagged at the start\n"
                                              "- Cache the results [done]\n  - detail under it\n"
                                              "<!-- later: retry on timeouts -->\n")
        self.assertEqual(intent.unsettled_backlog(self.ctx),
                         ["(text inside an HTML comment) later: retry on timeouts",
                          "[kept: ROADMAP.md] tagged at the start"])
        other = self.other_ctx()
        (other.work / "BACKLOG.md").mkdir()
        pending = intent.unsettled_backlog(other)
        self.assertEqual(len(pending), 1)
        self.assertIn("can't be read", pending[0])

    def test_tag_in_the_middle_with_fixed_pattern(self):
        tag = re.compile(r"\[(kept:\s*[^\]\s][^\]]*|dropped|done)\]\s*$", re.I)
        (self.work / "BACKLOG.md").write_text("- Retry [done] once the API is stable\n- Drop the cache [dropped]\n")
        with mock.patch.object(intent, "BACKLOG_TAG", tag):
            pending = intent.unsettled_backlog(self.ctx)
        self.assertEqual(pending, ["Retry [done] once the API is stable"])

    def test_numbered_items_and_dangling_link(self):
        (self.work / "BACKLOG.md").write_text("1. Ship it [dropped]\n2) Retry [kept: issue 12] later\n"
                                              "<!--\n  split the parser\n  in two\n-->\n")
        self.assertEqual(intent.unsettled_backlog(self.ctx),
                         ["(text inside an HTML comment) split the parser in two",
                          "Retry [kept: issue 12] later"])
        other = self.other_ctx()
        (other.work / "BACKLOG.md").symlink_to(other.work / "missing.md")
        pending = intent.unsettled_backlog(other)
        self.assertEqual(len(pending), 1)
        self.assertTrue(pending[0].startswith("(BACKLOG.md can't be read"))

    def test_folder_in_place_of_the_file(self):
        (self.work / "BACKLOG.md").mkdir()
        self.assertIsInstance(intent.unsettled_backlog(self.ctx), list)

    def test_sub_items_loose_text_and_headings(self):
        (self.work / "BACKLOG.md").write_text("## Ideas\n- [done] Add a flag\n- Split files [kept: ROADMAP.md]\n"
                                              "  - sub item, no tag\n  indented note\n"
                                              "<!-- check the docs -->\nloose text\n")
        self.assertEqual(intent.unsettled_backlog(self.ctx),
                         ["(text inside an HTML comment) check the docs", "[done] Add a flag",
                          "(not under a decided top-level item) loose text"])
        other = self.other_ctx()
        (other.work / "BACKLOG.md").mkdir()
        self.assertNotEqual(intent.unsettled_backlog(other), [])


if __name__ == "__main__":
    unittest.main()
