"""Intent quality (C12-C14): clarifying questions, lint, consistency pass.
Run: python3 -m unittest -v tests.test_quality"""
import json, sys, unittest
from tests.test_intent import ROOT, SCRIPT, Repo, run

LARGE_INTENT = ("# Goal\nAdd two numbers.\n\n## Out of scope\nNothing else.\n\n## Edge cases\nNegative numbers.\n\n"
                "## Clarifications\n- Floats too? → yes.\n")


def criteria(size="M", crits=None):
    return json.dumps({"size": size, "status": "active",
                       "criteria": crits or [{"id": "C1", "text": "add(2,3)==5", "verify": "true"},
                                             {"id": "C2", "text": "add(-1,1)==0", "verify": "true"}],
                       "protected_tests": []})


def setup(r, intent=LARGE_INTENT, crit=None, size="M"):
    r.work.mkdir(parents=True, exist_ok=True)
    (r.work / "INTENT.md").write_text(intent)
    (r.work / "criteria.json").write_text(crit if crit is not None else criteria(size))
    r.approve()


def lint(r):
    res = run([sys.executable, str(SCRIPT), "lint"], r.path)
    return res.returncode, res.stdout


def check(r):
    res = run([sys.executable, str(SCRIPT), "check"], r.path)
    return res.returncode, res.stdout


class TestClarify(unittest.TestCase):
    def test_method_asks_bounded_questions_for_medium_and_large_only(self):
        text = (ROOT / "intent-mode" / "METHOD.md").read_text()
        rule = next(l for l in text.splitlines() if "Clarify before writing the intent" in l)
        for needed in ["medium and large", "skip for small", "at most 5", "ONE at a time",
                       "multiple choice", "5 words or fewer", "why it matters", "recommends an option",
                       "design, the tests or the acceptance criteria", "## Clarifications"]:
            self.assertIn(needed, rule, needed)

    def test_intent_command_asks_before_drafting(self):
        text = (ROOT / "commands" / "intent.md").read_text()
        self.assertIn("clarifying questions", text)
        self.assertIn("## Clarifications", text)

    def test_session_start_carries_the_rule(self):
        r = Repo()
        out = r.hook("session-start", {"source": "startup"}).stdout
        self.assertIn("Clarify before writing the intent", out)

    def test_large_intent_without_clarifications_is_flagged(self):
        r = Repo()
        setup(r, intent=LARGE_INTENT.replace("## Clarifications\n- Floats too? → yes.\n", ""))
        code, out = lint(r)
        self.assertEqual(code, 0)   # a warning, not an error
        self.assertIn("no '## Clarifications' section", out)

    def test_small_task_needs_no_clarifications(self):
        r = Repo()
        setup(r, intent="# Goal\nAdd two numbers.\n", size="S")
        self.assertNotIn("Clarifications", lint(r)[1])


class TestLint(unittest.TestCase):
    def test_placeholder_is_an_error_and_fails_check(self):
        r = Repo()
        setup(r, intent=LARGE_INTENT + "\nTODO decide the rounding.\n", size="S")
        code, out = lint(r)
        self.assertEqual(code, 1)
        self.assertIn("placeholder left (TODO)", out)
        code, out = check(r)
        self.assertNotEqual(code, 0)
        self.assertIn("intent quality", out)

    def test_quoted_words_are_ignored(self):
        r = Repo()
        setup(r, intent=LARGE_INTENT + "\nThe lint looks for `TODO`, `???` and `fast`.\n")
        code, out = lint(r)
        self.assertEqual(code, 0, out)
        self.assertNotIn("TODO", out)
        self.assertNotIn("'fast'", out)

    def test_vague_word_without_number_warns(self):
        r = Repo()
        setup(r, intent=LARGE_INTENT + "\nIt must be fast.\nIt must answer in 200 ms, fast.\n")
        code, out = lint(r)
        self.assertEqual(code, 0)
        self.assertEqual(out.count("'fast' with no number"), 1)

    def test_duplicates_and_missing_verify_warn(self):
        r = Repo()
        setup(r, crit=criteria(crits=[{"id": "C1", "text": "add works", "verify": "true"},
                                      {"id": "C1", "text": "Add works", "verify": "true"},
                                      {"id": "C3", "text": "no verify"}]))
        out = lint(r)[1]
        self.assertIn("duplicate id C1", out)
        self.assertIn("repeats another criterion's text", out)
        self.assertIn("C3 has no verify", out)

    def test_missing_sections_for_large_task(self):
        r = Repo()
        setup(r, intent="# Goal\nAdd two numbers.\n", size="L")
        out = lint(r)[1]
        for sec in ("Clarifications", "Out of scope", "Edge cases"):
            self.assertIn(f"no '## {sec}' section", out)

    def test_approval_prompt_shows_quality_of_the_version_being_approved(self):
        r = Repo()
        setup(r)
        edit = r.edit(".claude/work/main/INTENT.md")
        edit["tool_input"].update(old_string="Add two numbers.", new_string="Add two numbers. TODO: floats?")
        res = r.hook("pre-tool", edit)
        self.assertEqual(r.decision(res), "ask")
        reason = json.loads(res.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("Quality check of this version", reason)
        self.assertIn("placeholder left (TODO)", reason)
        # The file on disk is not changed by the hook: the lint ran on the proposed version.
        self.assertNotIn("TODO", (r.work / "INTENT.md").read_text())

    def test_approval_prompt_for_a_write_and_a_clean_version(self):
        r = Repo()
        setup(r)
        write = r.edit(".claude/work/main/criteria.json", "Write")
        write["tool_input"]["content"] = criteria()
        reason = json.loads(r.hook("pre-tool", write).stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("Quality check of this version: no finding.", reason)

    def test_method_has_the_judgement_checklist(self):
        text = (ROOT / "intent-mode" / "METHOD.md").read_text()
        rule = next(l for l in text.splitlines() if "Check the intent before asking for approval" in l)
        for needed in ["lint", "observable", "vague word", "edge case", "out-of-scope"]:
            self.assertIn(needed, rule, needed)


class TestTrace(unittest.TestCase):
    def test_medium_task_without_trace_fails_check(self):
        r = Repo()
        setup(r)
        r.eval_pass()
        code, out = check(r)
        self.assertNotEqual(code, 0)
        self.assertIn("consistency pass", out)
        self.assertIn("trace.md", out)

    def test_trace_missing_a_criterion_fails_then_complete_trace_passes(self):
        r = Repo()
        setup(r)
        (r.work / "trace.md").write_text("- C1: calc.py:1, test_calc.py\n- C10: unrelated\n")
        r.eval_pass()
        code, out = check(r)
        self.assertNotEqual(code, 0)
        self.assertIn("leaves out: C2", out)
        (r.work / "trace.md").write_text("- C1: calc.py:1, test_calc.py\n- C2: calc.py:1, test_calc.py\n")
        r.eval_pass()
        code, out = check(r)
        self.assertEqual(code, 0, out)

    def test_small_task_needs_no_trace(self):
        r = Repo()
        setup(r, intent="# Goal\nAdd two numbers.\n", size="S")
        r.eval_pass()
        code, out = check(r)
        self.assertEqual(code, 0, out)

    def test_trace_is_free_to_write_and_doesnt_drop_the_verdict(self):
        r = Repo()
        setup(r)
        self.assertIsNone(r.decision(r.hook("pre-tool", r.edit(".claude/work/main/trace.md", "Write"))))
        (r.work / "trace.md").write_text("- C1: x\n- C2: y\n")
        r.eval_pass()
        (r.work / "trace.md").write_text("- C1: x (updated)\n- C2: y\n")
        self.assertEqual(check(r)[0], 0)

    def test_method_and_evaluator_instructions(self):
        method = (ROOT / "intent-mode" / "METHOD.md").read_text()
        rule = next(l for l in method.splitlines() if "Consistency pass before the evaluator" in l)
        for needed in ["trace.md", "file:line", "test or command", "BACKLOG.md", "Change nothing else"]:
            self.assertIn(needed, rule, needed)
        agent = (ROOT / "agents" / "intent-evaluator.md").read_text()
        self.assertIn("trace.md", agent)
        self.assertIn("never as proof", agent)


class TestNothingLost(unittest.TestCase):
    """C18: the backlog is never deleted silently at close."""

    def green(self, backlog=None):
        r = Repo()
        r.write_intent(); r.approve(); r.eval_pass()
        if backlog is not None:
            (r.work / "BACKLOG.md").write_text(backlog)
        return r

    def test_close_refuses_untagged_backlog_items_and_names_them(self):
        r = self.green("# Backlog\n- Package as a plugin.\n  - sub-point, belongs to its parent\n"
                       "- Old idea [dropped]\n")
        for args in (("close", "--yes"), ("close", "--yes", "--force")):
            res = r.cli(*args)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("Package as a plugin.", res.stderr)
            self.assertNotIn("Old idea", res.stderr)
            self.assertNotIn("sub-point", res.stderr)
            self.assertTrue(r.work.is_dir())

    def test_close_works_once_every_item_is_tagged(self):
        r = self.green("# Backlog\n- Plugin [kept: ROADMAP.md]\n  - detail\n* Idea [DONE]\n- Other [dropped]\n")
        res = r.cli("close", "--yes")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertFalse(r.work.exists())

    def test_every_markdown_list_style_is_seen(self):
        for backlog in ["1. numbered idea\n2) other [done]\n", "+ plus idea\n", "  - indented idea\n  - b [done]\n",
                        "-\ttab idea\n", "﻿- idea after a BOM\n", "Just a sentence, no list.\n",
                        "- a [done]\r\n- crlf idea\r\n"]:
            with self.subTest(backlog=backlog):
                r = self.green(backlog)
                res = r.cli("close", "--yes", "--force")
                self.assertNotEqual(res.returncode, 0, backlog)
                self.assertIn("idea" if "idea" in backlog else "sentence", res.stderr)
                self.assertTrue(r.work.is_dir())

    def test_tag_must_end_the_line_and_name_a_place(self):
        r = self.green("- Fix the [done] marker parsing\n- Empty place [kept: ]\n- fine [kept: ROADMAP.md]\n")
        res = r.cli("close", "--yes")
        self.assertIn("Fix the [done] marker parsing", res.stderr)
        self.assertIn("Empty place", res.stderr)
        self.assertNotIn("fine", res.stderr)

    def test_comments_headings_and_children_are_not_items(self):
        r = self.green("# Backlog\n<!--\n-->\n- A [done]\n  - child\n    more text\n\n## Later\n")   # empty comment
        self.assertEqual(r.cli("close", "--yes").returncode, 0)

    def test_comments_and_hashes_cannot_hide_items(self):
        for backlog, lost in [("<!-- example:\n- Idea [kept: ROADMAP.md]\n-->\n  - Package as a plugin\n", "Package"),
                              ("#todo package as a plugin\n", "package"),
                              ("<!-- from review --> Package as a plugin\n", "Package"),
                              ("- a [done]\n<!-- never closed\n- hidden idea\n", "never closed"),
                              ("  - Package as a plugin\n- Rename [done]\n", "Package"),
                              ("-\n  - Package as a plugin\n", "Package"),
                              ("1.\n   - Package as a plugin\n", "Package"),
                              ("- Rename [done]\n\n## Later\n\n  - Package as a plugin\n", "Package")]:
            with self.subTest(backlog=backlog):
                r = self.green(backlog)
                res = r.cli("close", "--yes", "--force")
                self.assertNotEqual(res.returncode, 0, backlog)
                self.assertIn(lost, res.stderr)
                self.assertTrue(r.work.is_dir())

    def test_an_unreadable_backlog_blocks_close(self):
        r = self.green()
        (r.work / "BACKLOG.md").mkdir()
        res = r.cli("close", "--yes", "--force")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("can't be read", res.stderr)
        self.assertTrue(r.work.is_dir())

    def test_close_works_without_a_backlog(self):
        r = self.green()
        self.assertEqual(r.cli("close", "--yes").returncode, 0)

    def test_close_refuses_while_a_question_is_pending(self):
        r = self.green("- done thing [done]\n")
        (r.work / "needs-human").write_text("Which license?\n")
        res = r.cli("close", "--yes", "--force")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("needs-human", res.stderr)
        self.assertTrue(r.work.is_dir())

    def test_finish_and_method_ask_about_every_item(self):
        finish = (ROOT / "commands" / "finish.md").read_text()
        for needed in ["every item in `BACKLOG.md`, one by one", "never skip one", "ROADMAP.md",
                       "[kept: <where>]", "[dropped]", "[done]", "needs-human"]:
            self.assertIn(needed, finish)
        method = (ROOT / "intent-mode" / "METHOD.md").read_text()
        self.assertIn("every BACKLOG item, one by one", method)


class TestDocReview(unittest.TestCase):
    """The optional review of a draft intent in a doc with comments (Claude Docs)."""

    def method(self):
        return (ROOT / "intent-mode" / "METHOD.md").read_text()

    def rule(self):
        return next(l for l in self.method().splitlines() if "Review the draft in a doc" in l)

    def test_method_rule_drafts_in_a_doc_for_medium_and_large(self):
        rule = self.rule()
        self.assertTrue(rule.startswith("15. "), rule[:20])
        for needed in ["medium and large", "Claude Docs", "comments", "criteria as a table",
                       "in its thread", "edit tools", "fresh read of the doc", "Never share the doc"]:
            self.assertIn(needed, rule, needed)

    def test_approval_of_record_and_fallback(self):
        command = (ROOT / "commands" / "intent.md").read_text()
        for text in (self.rule(), command):
            self.assertIn("approval of record", text)
            self.assertIn("never a doc comment", text)
            for fallback in ["no such connector", "refused", "skip"]:
                self.assertIn(fallback, text, fallback)

    def test_rules_keep_their_numbers_and_rule_15_comes_last(self):
        method = self.method()
        rules = method.split("## Rules\n", 1)[1].split("\n\n## ", 1)[0].splitlines()
        numbers = [l.split(".", 1)[0] for l in rules]
        self.assertEqual(numbers, [str(n) for n in range(1, 16)])
        self.assertIn("Clarify before writing the intent", rules[10])
        self.assertIn("Check the intent before asking for approval", rules[11])

    def test_session_start_carries_the_rule(self):
        out = Repo().hook("session-start", {"source": "startup"}).stdout
        self.assertIn("Review the draft in a doc", out)

    def test_docs_document_the_step_and_its_limit(self):
        # Daily use and Known limitations moved from the README to docs/guide.md and docs/limitations.md.
        guide = (ROOT / "docs" / "guide.md").read_text()
        ask = guide.split("## 1. Ask for a task", 1)[1].split("\n## ", 1)[0]
        self.assertIn("Reviewing the intent in a doc", ask)
        limits = (ROOT / "docs" / "limitations.md").read_text()
        self.assertIn("**Reviewing the intent in a doc", limits)


if __name__ == "__main__":
    unittest.main()
