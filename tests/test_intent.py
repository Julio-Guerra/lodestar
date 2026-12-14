"""Intent mode acceptance tests. Run: python3 -m unittest -v tests.test_intent"""
import json, os, subprocess, sys, tempfile, time, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "intent-mode" / "intent.py"


def run(cmd, cwd, stdin=None, env=None):
    e = {k: v for k, v in os.environ.items() if k not in ("INTENT_MODE", "CLAUDE_PROJECT_DIR")}
    e["INTENT_DEDUPE"] = "off"   # tests repeat identical hook calls on purpose; tests.test_lodestar.TestDedupe turns it on
    e.update(env or {})
    return subprocess.run(cmd, cwd=cwd, input=stdin, capture_output=True, text=True, env=e)


class Repo:
    def __init__(self, git=True):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        if git:
            run(["git", "init", "-q", "-b", "main"], self.path)
            run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init"], self.path)
        self.work = self.path / ".claude" / "work" / "main"

    def hook(self, sub, payload=None, env=None):
        data = dict({"cwd": str(self.path)}, **(payload or {}))
        return run([sys.executable, str(SCRIPT), sub], self.path, json.dumps(data), env)

    def cli(self, *args):
        return run([sys.executable, str(SCRIPT), *args], self.path)

    def edit(self, path, tool="Edit"):
        return {"tool_name": tool, "tool_input": {"file_path": str(self.path / path)}}

    def write_intent(self, verify="true", status="active", protected=None):
        self.work.mkdir(parents=True, exist_ok=True)
        (self.work / "INTENT.md").write_text("# Goal\nAdd two numbers.\n")
        (self.work / "criteria.json").write_text(json.dumps({
            "size": "S", "status": status,
            "criteria": [{"id": "C1", "text": "add(2,3)==5", "verify": verify}],
            "protected_tests": protected or []}))

    def approve(self):
        """Simulates human approval: approved edit, then PostToolUse."""
        return self.hook("post-tool", self.edit(".claude/work/main/INTENT.md"))

    def eval_pass(self):
        """Simulates the intent-evaluator agent writing its verdict (Write tool + PostToolUse)."""
        (self.work / "eval.md").write_text("VERDICT: PASS\n")
        self.hook("post-tool", dict(self.edit(".claude/work/main/eval.md", "Write"),
                                    agent_type="intent-evaluator"))

    def decision(self, r):
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] if r.stdout.strip() else None


class TestActivation(unittest.TestCase):
    def test_manual_check_targets_current_folder(self):
        r = Repo()
        res = run([sys.executable, str(SCRIPT), "status"], r.path, env={"CLAUDE_PROJECT_DIR": str(ROOT)})
        self.assertIn(str(r.work.resolve()), str(Path(res.stdout.split("Folder: ")[1].split()[0]).resolve()))

    def test_inactive_outside_git(self):
        r = Repo(git=False)
        self.assertEqual(r.hook("session-start").stdout, "")
        self.assertIsNone(r.decision(r.hook("pre-tool", r.edit("app.py"))))

    def test_disable_via_env_and_file(self):
        r = Repo()
        self.assertEqual(r.hook("pre-tool", r.edit("app.py"), env={"INTENT_MODE": "off"}).stdout, "")
        (r.path / ".claude" / "work").mkdir(parents=True)
        (r.path / ".claude" / "work" / "OFF").touch()
        self.assertEqual(r.hook("pre-tool", r.edit("app.py")).stdout, "")


class TestSessionStart(unittest.TestCase):
    def test_injects_method_and_state(self):
        r = Repo()
        out = r.hook("session-start", {"source": "startup"}).stdout
        self.assertIn("Intent mode", out)
        self.assertIn("missing", out)
        self.assertIn(".claude/work/main", out)
        self.assertNotIn("{SCRIPT}", out)

    def test_working_files_ignored_by_git(self):
        r = Repo()
        r.hook("session-start")
        r.write_intent()
        self.assertNotIn(".claude", run(["git", "status", "--porcelain", "-uall"], r.path).stdout)

    def test_reinjects_intent_after_compaction(self):
        r = Repo()
        r.write_intent(); r.approve()
        out = r.hook("session-start", {"source": "compact"}).stdout
        self.assertIn("Add two numbers", out)
        self.assertIn("approved", out)


class TestGuardrails(unittest.TestCase):
    def test_code_blocked_without_intent(self):
        r = Repo()
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py", "Write"))), "deny")

    def test_intent_edit_asks_for_approval(self):
        r = Repo()
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit(".claude/work/main/INTENT.md", "Write"))), "ask")
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit(".claude/work/main/criteria.json"))), "ask")

    def test_code_allowed_after_approval(self):
        r = Repo()
        r.write_intent(); r.approve()
        self.assertIsNone(r.decision(r.hook("pre-tool", r.edit("app.py"))))

    def test_files_outside_repo_never_blocked(self):
        r = Repo()
        p = {"tool_name": "Write", "tool_input": {"file_path": "/tmp/elsewhere.txt"}}
        self.assertIsNone(r.decision(r.hook("pre-tool", p)))

    def test_log_is_free(self):
        r = Repo()
        self.assertIsNone(r.decision(r.hook("pre-tool", r.edit(".claude/work/main/PROGRESS.md"))))

    def test_acceptance_tests_protected(self):
        r = Repo()
        r.write_intent(protected=["tests/test_add.py"]); r.approve()
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("tests/test_add.py"))), "ask")

    def test_shell_change_detected(self):
        r = Repo()
        r.write_intent(); r.approve()
        with (r.work / "INTENT.md").open("a") as f:
            f.write("And also multiply.\n")
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py"))), "deny")
        self.assertIn("without approval", r.cli("check").stdout)

    def test_prompt_recalls_intent(self):
        r = Repo()
        out = r.hook("prompt", {"prompt": "add multiplication"}).stdout
        self.assertIn("Intent mode", out)


class TestDone(unittest.TestCase):
    def test_stop_blocks_when_criterion_fails(self):
        r = Repo()
        r.write_intent(verify="false"); r.approve()
        res = r.hook("stop")
        self.assertEqual(res.returncode, 2)
        self.assertIn("Not done", res.stderr)

    def test_stop_blocks_without_evaluator(self):
        r = Repo()
        r.write_intent(); r.approve()
        res = r.hook("stop")
        self.assertEqual(res.returncode, 2)
        self.assertIn("evaluator", res.stderr)

    def test_stop_free_when_compliant(self):
        r = Repo()
        r.write_intent(); r.approve(); r.eval_pass()
        self.assertEqual(r.hook("stop").returncode, 0)
        self.assertEqual(r.cli("check").returncode, 0)

    def test_verdict_stale_when_code_changes(self):
        r = Repo()
        r.write_intent(); r.approve(); r.eval_pass()
        time.sleep(1.1)
        (r.path / "app.py").write_text("x = 1\n")
        self.assertIn("stale", r.cli("check").stdout)

    def test_verdict_invalidated_when_intent_changes(self):
        r = Repo()
        r.write_intent(); r.approve(); r.eval_pass()
        (r.work / "INTENT.md").write_text("# Goal\nSomething else.\n")
        r.approve()
        self.assertFalse((r.work / "eval.md").exists())

    def test_status_change_keeps_verdict(self):
        r = Repo()
        r.write_intent(); r.approve(); r.eval_pass()
        r.write_intent(status="done")
        r.hook("post-tool", r.edit(".claude/work/main/criteria.json"))
        self.assertTrue((r.work / "eval.md").exists())
        self.assertEqual(r.cli("check").returncode, 0)

    def test_restart_cap_then_human_question(self):
        r = Repo()
        r.write_intent(verify="false"); r.approve()
        codes = [r.hook("stop", env={"INTENT_MAX_BLOCKS": "3"}).returncode for _ in range(4)]
        self.assertEqual(codes, [2, 2, 2, 0])
        self.assertTrue((r.work / "needs-human").exists())
        self.assertEqual(r.hook("stop").returncode, 0)
        r.hook("prompt", {"prompt": "here is my answer"})
        self.assertTrue((r.work / "needs-human").exists())   # a reply alone doesn't clear it (Lodestar L2)...
        self.assertEqual(r.hook("stop").returncode, 0)
        (r.path / "calc.py").write_text("x = 1\n")
        r.hook("post-tool", r.edit("calc.py"))                 # ...the session acting on the answer does
        self.assertFalse((r.work / "needs-human").exists())
        self.assertEqual(r.hook("stop").returncode, 2)

    def test_closed_task_no_longer_blocks(self):
        r = Repo()
        r.write_intent(verify="false", status="done"); r.approve()
        self.assertEqual(r.hook("stop").returncode, 0)

    def test_close_deletes_folder(self):
        r = Repo()
        r.write_intent(); r.approve(); r.eval_pass()
        res = r.cli("close", "--yes")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(r.work.exists())

    def test_close_refused_when_not_compliant(self):
        r = Repo()
        r.write_intent(verify="false"); r.approve()
        self.assertNotEqual(r.cli("close", "--yes").returncode, 0)
        self.assertTrue(r.work.exists())

    def test_branches_isolated(self):
        r = Repo()
        r.write_intent(); r.approve()
        run(["git", "checkout", "-q", "-b", "feature/other"], r.path)
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py"))), "deny")
        self.assertIn("feature-other", r.cli("status").stdout)


# TestInstall (install.sh / uninstall.sh) was removed on the lodestar branch: the plugin replaces those
# scripts, and tests/test_lodestar.py (TestMigration) tests migrate.sh, which removes the old install.


if __name__ == "__main__":
    unittest.main()
