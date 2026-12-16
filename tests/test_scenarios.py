"""Scenario tests (C9): small tasks played end to end through the hooks, no model involved.

Each test chains the hook calls Claude Code would make during a realistic small task,
in a throwaway git repository. Run: python3 -m unittest -v tests.test_scenarios
"""
import json, subprocess, sys, time, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_intent import Repo, run  # noqa: E402

ADD_CHECK = 'python3 -c "from add import add; assert add(2, 3) == 5"'


def write_add(repo, body="def add(a, b):\n    return a + b\n"):
    (repo.path / "add.py").write_text(body)


class TestSmallTaskScenarios(unittest.TestCase):
    def test_small_task_from_empty_intent_to_close(self):
        r = Repo()
        # Session starts: no working folder until a task file is written; git will ignore it.
        r.hook("session-start", {"source": "startup"})
        self.assertFalse(r.work.exists())
        self.assertEqual(run(["git", "status", "--porcelain"], r.path).stdout.strip(), "")
        # No intent yet: code is refused, writing the intent asks the human.
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("add.py", "Write"))), "deny")
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit(".claude/work/main/INTENT.md", "Write"))), "ask")
        # Intent written and approved: code is allowed.
        r.write_intent(verify=ADD_CHECK); r.approve()
        self.assertIsNone(r.decision(r.hook("pre-tool", r.edit("add.py", "Write"))))
        write_add(r)
        # Criteria pass but no evaluator verdict: Stop is blocked.
        res = r.hook("stop")
        self.assertEqual(res.returncode, 2)
        self.assertIn("evaluator", res.stderr)
        # Evaluator PASS: Stop is free, check is green, close deletes the folder.
        r.eval_pass()
        self.assertEqual(r.hook("stop").returncode, 0)
        self.assertEqual(r.cli("check").returncode, 0)
        self.assertNotEqual(r.cli("close", "--yes").returncode, 0)   # add.py isn't committed yet
        for args in (["add", "-A"], ["commit", "-q", "-m", "add"]):
            run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args], r.path)
        self.assertEqual(r.cli("close", "--yes").returncode, 0)
        self.assertFalse(r.work.exists())

    def test_wrong_code_is_not_done(self):
        r = Repo()
        r.write_intent(verify=ADD_CHECK); r.approve()
        write_add(r, "def add(a, b):\n    return a - b\n")
        r.eval_pass()   # even a (lenient) PASS can't override a failing criterion
        res = r.hook("stop")
        self.assertEqual(res.returncode, 2)
        self.assertIn("✗ C1", res.stderr)

    def test_change_of_mind_reapproves_and_drops_verdict(self):
        r = Repo()
        r.write_intent(verify=ADD_CHECK); r.approve(); write_add(r); r.eval_pass()
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit(".claude/work/main/criteria.json"))), "ask")
        c = json.loads((r.work / "criteria.json").read_text())
        c["criteria"].append({"id": "C2", "text": "add handles floats",
                              "verify": 'python3 -c "from add import add; assert add(0.5, 0.25) == 0.75"'})
        (r.work / "criteria.json").write_text(json.dumps(c))
        r.hook("post-tool", r.edit(".claude/work/main/criteria.json"))   # human approved the edit
        self.assertIn("approved", r.cli("status").stdout)
        self.assertFalse((r.work / "eval.md").exists())
        self.assertEqual(r.hook("stop").returncode, 2)

    def test_intent_changed_through_the_shell_is_caught(self):
        r = Repo()
        r.write_intent(verify=ADD_CHECK); r.approve()
        (r.work / "INTENT.md").write_text("# Goal\nAdd three numbers.\n")   # no approval prompt
        self.assertIn("changed without approval", r.cli("status").stdout)
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("add.py"))), "deny")
        self.assertEqual(r.hook("stop").returncode, 2)

    def test_compaction_clear_resume_and_fresh_session_reinject_intent(self):
        r = Repo()
        r.write_intent(verify=ADD_CHECK); r.approve()
        (r.work / "PROGRESS.md").write_text("# Handoff log\n- add() written, waiting for evaluator\n")
        for source in ["startup", "resume", "clear", "compact"]:
            out = r.hook("session-start", {"source": source}).stdout
            self.assertIn("Add two numbers", out, source)
            self.assertIn("waiting for evaluator", out, source)
            self.assertIn("Intent: approved", out, source)

    def test_early_stop_is_restarted_then_handed_back(self):
        r = Repo()
        r.write_intent(verify="false"); r.approve()
        env = {"INTENT_MAX_BLOCKS": "2"}
        self.assertEqual([r.hook("stop", env=env).returncode for _ in range(3)], [2, 2, 0])
        self.assertIn("restarts", (r.work / "needs-human").read_text())

    def test_slow_verify_command_does_not_hang_the_session(self):
        r = Repo()
        r.write_intent(verify="sleep 30"); r.approve()
        start = time.time()
        res = r.hook("stop", env={"INTENT_TEST_TIMEOUT": "1"})
        self.assertLess(time.time() - start, 15)
        self.assertEqual(res.returncode, 2)
        self.assertIn("timed out", res.stderr)


class TestGoalScenario(unittest.TestCase):
    """/goal works alongside the kit: the kit tells Claude how to set a goal on the check output."""

    def test_session_start_explains_goal_with_check_condition(self):
        r = Repo()
        r.write_intent(); r.approve()
        out = r.hook("session-start", {"source": "startup"}).stdout
        self.assertIn("/goal", out)
        self.assertIn("EVERYTHING MATCHES THE INTENT", out)
        self.assertRegex(out, r'intent\.py"? check')   # python3 ~/…/intent.py, or "/path/intent.py" outside ~

    def test_check_prints_the_goal_marker_only_when_done(self):
        r = Repo()
        r.write_intent(); r.approve()
        self.assertNotIn("EVERYTHING MATCHES THE INTENT", r.cli("check").stdout)
        r.eval_pass()
        self.assertIn("EVERYTHING MATCHES THE INTENT", r.cli("check").stdout)


if __name__ == "__main__":
    unittest.main()
