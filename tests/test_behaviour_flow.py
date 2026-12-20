"""Behaviour-first intent flow (INTENT.md with Given/When/Then behaviours, one approval).
Run: python3 -m unittest -v tests.test_behaviour_flow"""
import json, os, sys, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_intent import ROOT, Repo, run   # noqa: E402

B1 = "- B1: Given two numbers, when they are added, then their sum is returned"
B2 = "- B2 (critical): Given a negative number, when it is added, then the sign is kept"


def intent_text(behaviours=(B1,), checks=("true",), size="S", status="active", flow="behaviours",
                behaviours_section=True, extra=""):
    """An INTENT.md in the behaviour flow's format; flow=None leaves the Flow line out."""
    head = ["# Intent: add two numbers", ""]
    if flow:
        head.append(f"Flow: {flow}")
    if size is not None:
        head.append(f"Size: {size}")
    if status is not None:
        head.append(f"Status: {status}")
    body = ["", "## Goal", "Add two numbers.", ""]
    if behaviours_section:
        body += ["## Behaviours", *behaviours, ""]
    body += ["## Checks", *[f"- `{c}`" for c in checks], ""]
    return "\n".join(head + body) + extra


class BRepo(Repo):
    def write_behaviours(self, **kw):
        self.work.mkdir(parents=True, exist_ok=True)
        (self.work / "INTENT.md").write_text(intent_text(**kw))

    def check(self, env=None):
        return run([sys.executable, str(ROOT / "intent-mode" / "intent.py"), "check"], self.path, env=env)


class FlowSelection(unittest.TestCase):
    def test_flow_line_selects_behaviours(self):
        r = BRepo()
        r.write_behaviours(checks=("echo check-ran",)); r.approve()
        out = r.check().stdout
        self.assertNotIn("no intent written", out)
        self.assertIn("echo check-ran", out)
        self.assertIn("✓", out)

    def test_behaviours_section_without_criteria_selects_behaviours(self):
        r = BRepo()
        r.write_behaviours(flow=None, checks=("echo check-ran",)); r.approve()
        out = r.check().stdout
        self.assertNotIn("no intent written", out)
        self.assertIn("echo check-ran", out)

    def test_criteria_json_selects_criteria_flow(self):
        r = BRepo()
        r.write_intent()   # criteria.json with C1
        (r.work / "INTENT.md").write_text(intent_text(flow=None, checks=("echo behaviour-check",)))
        r.approve()
        out = r.check().stdout
        self.assertIn("C1 add(2,3)==5", out)
        self.assertNotIn("behaviour-check", out)

    def test_flow_criteria_line_without_criteria_json_is_no_intent(self):
        r = BRepo()
        r.write_behaviours(flow="criteria"); r.approve()
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py", "Write"))), "deny")
        self.assertIn("no intent written", r.check().stdout)

    def test_intent_without_flow_or_behaviours_is_no_intent(self):
        r = BRepo()
        r.work.mkdir(parents=True)
        (r.work / "INTENT.md").write_text("# Goal\nAdd two numbers.\n")
        r.approve()
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py", "Write"))), "deny")

    def test_single_intent_approval_allows_code(self):
        r = BRepo()
        r.write_behaviours()
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py", "Write"))), "deny")
        r.approve()
        self.assertNotEqual(r.decision(r.hook("pre-tool", r.edit("app.py", "Write"))), "deny")
        self.assertFalse((r.work / "criteria.json").exists())

    def test_intent_edit_asks_in_behaviour_flow(self):
        r = BRepo()
        r.write_behaviours(); r.approve()
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit(".claude/work/main/INTENT.md"))), "ask")
        # creating a criteria.json beside it is a change of the source of truth too
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit(".claude/work/main/criteria.json", "Write"))), "ask")

    def test_shell_change_of_intent_detected(self):
        r = BRepo()
        r.write_behaviours(); r.approve()
        with (r.work / "INTENT.md").open("a") as f:
            f.write("- B3: Given x, when y, then z\n")
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py"))), "deny")
        self.assertIn("without approval", r.check().stdout)

    def test_parse_intent_fields(self):
        sys.path.insert(0, str(ROOT / "intent-mode"))
        import behaviours
        p = behaviours.parse_intent(intent_text(behaviours=(B1, B2), checks=("true", "claude plugin validate ."),
                                                size="M", extra="Spec: not-a-header-after-sections\n"))
        self.assertEqual(p["flow"], "behaviours")
        self.assertEqual(p["size"], "M")
        self.assertEqual(p["status"], "active")
        self.assertIsNone(p["spec"])
        self.assertEqual([b["id"] for b in p["behaviours"]], ["B1", "B2"])
        self.assertEqual([b["critical"] for b in p["behaviours"]], [False, True])
        self.assertTrue(p["behaviours"][0]["text"].startswith("Given two numbers"))
        self.assertEqual(p["checks"], ["true", "claude plugin validate ."])
        self.assertEqual(p["errors"], [])
        req = behaviours.requirements_text(intent_text(status="done"))
        self.assertEqual(req, behaviours.requirements_text(intent_text(status="active")))
        self.assertNotIn("Status:", req)


class FailSafe(unittest.TestCase):
    def assert_blocked(self, r, *words, env=None):
        res = r.check(env)
        self.assertEqual(res.returncode, 1, res.stdout)
        for w in words:
            self.assertIn(w, res.stdout)
        stop = r.hook("stop", env=env)
        self.assertEqual(stop.returncode, 2, stop.stderr)
        self.assertIn("Not done", stop.stderr)

    def test_flow_conflict_fails_check(self):
        r = BRepo()
        r.write_intent()
        (r.work / "INTENT.md").write_text(intent_text())
        r.approve(); r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 1)
        self.assertIn("conflict", res.stdout)

    def test_no_behaviours_section_blocks(self):
        r = BRepo()
        r.write_behaviours(behaviours_section=False); r.approve(); r.eval_pass()
        self.assert_blocked(r, "## Behaviours")

    def test_empty_behaviours_blocks(self):
        r = BRepo()
        r.write_behaviours(behaviours=()); r.approve(); r.eval_pass()
        self.assert_blocked(r, "empty")

    def test_duplicate_ids_block(self):
        r = BRepo()
        r.write_behaviours(behaviours=(B1, B1.replace("two numbers", "two floats"))); r.approve(); r.eval_pass()
        self.assert_blocked(r, "duplicate", "B1")

    def test_malformed_behaviour_blocks(self):
        r = BRepo()
        r.write_behaviours(behaviours=(B1, "- Given nothing, when no id, then this item is malformed"))
        r.approve(); r.eval_pass()
        self.assert_blocked(r, "malformed")

    def test_unknown_size_blocks(self):
        r = BRepo()
        r.write_behaviours(size="XL"); r.approve(); r.eval_pass()
        self.assert_blocked(r, "Size")

    def test_unreadable_intent_blocks_stop(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        (r.work / "INTENT.md").unlink()
        (r.work / "INTENT.md").mkdir()   # present but can't be read as a file
        self.assert_blocked(r)

    def test_unreadable_intent_chmod_blocks_stop(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        f = r.work / "INTENT.md"
        f.chmod(0)
        try:
            self.assert_blocked(r)
        finally:
            f.chmod(0o644)

    def test_intent_unreadable_when_approved_blocks(self):
        r = BRepo()
        r.write_behaviours()
        f = r.work / "INTENT.md"
        f.chmod(0)
        try:
            r.approve(); r.eval_pass()   # the lock records the unreadable state, so only the content check is left
            if os.access(str(f), os.R_OK):   # running as root: chmod can't make it unreadable, it reads as written
                self.assertEqual(r.check().returncode, 0)
                return
            self.assert_blocked(r, "can't be read")
        finally:
            f.chmod(0o644)

    def test_import_failure_fails_check(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        env = {"INTENT_BEHAVIOURS_MODULE": "nonexistent"}
        self.assert_blocked(r, "behaviour flow can't be evaluated", env=env)

    def test_import_failure_keeps_done_session_held(self):
        r = BRepo()
        r.write_behaviours(status="done"); r.approve()
        self.assertEqual(r.hook("stop", env={"INTENT_BEHAVIOURS_MODULE": "nonexistent"}).returncode, 2)

    def test_import_failure_never_touches_criteria_flow(self):
        r = BRepo()
        r.write_intent(); r.approve(); r.eval_pass()
        env = {"INTENT_BEHAVIOURS_MODULE": "nonexistent"}
        self.assertEqual(r.check(env).returncode, 0)
        self.assertEqual(r.hook("stop", env=env).returncode, 0)


class StatusAndSize(unittest.TestCase):
    def test_status_done_lets_stop_through(self):
        r = BRepo()
        r.write_behaviours(checks=("false",), status="done"); r.approve()
        self.assertEqual(r.hook("stop").returncode, 0)

    def test_status_active_keeps_failing_session_held(self):
        r = BRepo()
        r.write_behaviours(checks=("false",)); r.approve()
        res = r.hook("stop")
        self.assertEqual(res.returncode, 2)
        self.assertIn("Not done", res.stderr)
        self.assertEqual(r.hook("stop").returncode, 2)   # still held on the next Stop

    def test_compliant_behaviour_task_is_done(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertEqual(r.hook("stop").returncode, 0)

    def test_status_only_change_keeps_verdict(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit(".claude/work/main/INTENT.md"))), "ask")
        r.write_behaviours(status="done"); r.approve()
        self.assertTrue((r.work / "eval.md").exists())
        self.assertEqual(r.check().returncode, 0)

    def test_status_shell_change_detected(self):
        r = BRepo()
        r.write_behaviours(); r.approve()
        r.write_behaviours(status="done")   # not through an approved edit
        self.assertIn("without approval", r.check().stdout)
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py"))), "deny")

    def test_behaviour_change_drops_verdict(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        r.write_behaviours(behaviours=(B1.replace("sum", "total"),)); r.approve()
        self.assertFalse((r.work / "eval.md").exists())

    def test_size_L_requires_trace(self):
        r = BRepo()
        extra = "\n## Clarifications\nNone.\n\n## Out of scope\nNone.\n\n## Edge cases\nNone.\n"
        r.write_behaviours(behaviours=(B1, B2), size="L", extra=extra); r.approve(); r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 1)
        self.assertIn("trace.md", res.stdout)
        (r.work / "trace.md").write_text("B1 -> add() -> test_add\n")
        self.assertIn("B2", r.check().stdout)   # the trace must name every behaviour
        (r.work / "trace.md").write_text("B1 -> add() -> test_add\nB2 -> add() -> test_sign\n")
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_close_works_in_behaviour_flow(self):
        r = BRepo()
        r.write_behaviours(status="done"); r.approve(); r.eval_pass()
        res = r.cli("close", "--if-finished", "--yes")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(r.work.exists(), res.stdout)

    def test_close_if_finished_waits_for_status_done(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        res = r.cli("close", "--if-finished", "--yes")
        self.assertIn("isn't marked done", res.stdout)
        self.assertIn("INTENT.md", res.stdout)
        self.assertTrue(r.work.exists())

    def test_existing_criteria_task_unchanged(self):
        r = BRepo()
        r.write_intent(); r.approve(); r.eval_pass()
        self.assertEqual(r.check().returncode, 0)
        self.assertEqual(r.hook("stop").returncode, 0)


if __name__ == "__main__":
    unittest.main()
