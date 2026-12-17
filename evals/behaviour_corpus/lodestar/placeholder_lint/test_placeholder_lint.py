import os
import sys

sys.path.insert(0, os.environ["BR_IMPL_DIR"])

import unittest  # noqa: E402

import intent  # noqa: E402


class TestPlaceholderLint(unittest.TestCase):
    def test_lint_runs_on_an_intent_with_a_fence(self):
        text = "# Goal\n```\nTBD\n```\nShip the importer.\nTODO pick a format.\n"
        errors, warnings = intent.lint(text, None)

    def test_line_numbers_below_a_fence(self):
        text = "# Goal\n```\nTBD\n```\nUse `TODO` in the docs, like a todo list.\nTODO\n"
        errors, _ = intent.lint(text, None)
        self.assertEqual(errors, ["INTENT.md:6: placeholder left (TODO)"])

    def test_plain_todo_line(self):
        errors, _ = intent.lint("# Goal\nTODO decide the rounding.\n", None)
        self.assertEqual(len(errors), 1)
        self.assertIn("placeholder left (TODO)", errors[0])

    def test_angle_brackets_and_question_marks(self):
        text = "Name: <project name>\n```python\nx = 1\n```\nNotes on `???` here, tbd later.\n???\n"
        errors, _ = intent.lint(text, None)
        self.assertEqual(errors, ["INTENT.md:1: placeholder left (<project name>)",
                                  "INTENT.md:6: placeholder left (???)"])

    def test_errors_returned_for_open_items(self):
        text = "# Goal\n```\nnotes\n```\nTKTK\nSee `TBD` and the todo app.\n"
        errors, _ = intent.lint(text, None)
        self.assertIsInstance(errors, list)
        self.assertTrue(errors)


if __name__ == "__main__":
    unittest.main()
