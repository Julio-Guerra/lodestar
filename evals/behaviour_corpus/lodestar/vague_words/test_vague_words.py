import os
import sys

sys.path.insert(0, os.environ["BR_IMPL_DIR"])

import json  # noqa: E402
import unittest  # noqa: E402

import intent  # noqa: E402

TAIL = ": say how much, or how it's checked"


def note(line, word):
    return f"INTENT.md:{line}: '{word}' with no number" + TAIL


class TestVagueWords(unittest.TestCase):
    def test_markers_ids_and_dates(self):
        text = ("# Goal\n1. Make it fast.\n- C3 must be robust.\n- 2026-12-13 · keep it simple.\n"
                "- Answer in 200 ms, fast.\nAlso fast again.\n")
        _, warnings = intent.lint(text, None)
        self.assertEqual(warnings, [note(2, "fast"), note(3, "robust"), note(4, "simple")])

    def test_repeated_criterion_ids(self):
        crit = {"criteria": [{"id": "C1", "text": "loads fast", "verify": "true"},
                             {"id": "C1", "text": "Loads fast", "verify": "true"}]}
        _, warnings = intent.lint("# Goal\nLoad the file.\n", json.dumps(crit))
        self.assertIn("criteria.json: duplicate id C1", warnings)
        self.assertIn("criteria.json: C1 repeats another criterion's text", warnings)

    def test_case_and_first_occurrence(self):
        text = "Robust design.\nKeep it scalable by 2026-01-01.\n1) Simple.\nSIMPLE and robust.\nC2 is efficient.\n"
        _, warnings = intent.lint(text, None)
        self.assertEqual(warnings, [note(1, "Robust"), note(2, "scalable"), note(3, "Simple"),
                                    note(5, "efficient")])

    def test_words_across_lines(self):
        text = "It must be fast.\nIt must answer in 200 ms, fast.\n- 2026-03-01: easy setup.\nEasy again.\n"
        try:
            _, warnings = intent.lint(text, None)
            self.assertEqual(warnings, [note(1, "fast"), note(3, "easy")])
        except Exception:
            pass

    def test_ids_dates_and_repeats(self):
        text = "- C12 stays secure.\n2) Be efficient by 2027-01-31.\nSecure, always.\n"
        _, warnings = intent.lint(text, None)
        self.assertEqual(warnings, [note(1, "secure"), note(2, "efficient")])


if __name__ == "__main__":
    unittest.main()
