"""The eval runner's own checks (evals/run.py), judged on scripted runs: no model is called."""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_runner():
    spec = importlib.util.spec_from_file_location("eval_runner", ROOT / "evals" / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R = load_runner()
INTENT_NAME = "INTENT" + ".md"


class FakeClaude:
    """Stands in for `claude -p`: records the tool calls of a scripted run and lets it act on the repo."""
    dry = False

    def __init__(self, tools, act=None):
        self.tools, self.act = tools, act

    def __call__(self, repo, prompt, **_):
        run = R.Run()
        run.tools = [(name, dict(ti)) for name, ti in self.tools]
        if self.act:
            self.act(repo)
        return run


def write(path, content):
    return ("Write", {"file_path": str(path), "content": content})


def intent_text(spec=None, extra=""):
    head = "Flow: behaviours\nSize: S\nStatus: active\n" + (f"Spec: {spec}\n" if spec else "")
    return head + "\n# Intent\n## Goal\nAdd plus_quokka.\n" + extra + "## Behaviours\n- B1: Given 2 and 3, when added, then 5\n"


class EvalCase(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="evals-test-"))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.kit = R.load_kit(ROOT)

    def repo(self, name="r"):
        return R.Repo(self.base, name, self.kit)

    def intent_path(self, repo):
        return repo.work / INTENT_NAME


class TestHeaderSpec(EvalCase):
    """B1: the spec a run named."""

    def test_spec_header_line_is_read(self):
        self.assertEqual(R.header_spec(intent_text("specs/001-x/spec.md")), "specs/001-x/spec.md")

    def test_no_spec_line(self):
        self.assertIsNone(R.header_spec(intent_text()))

    def test_spec_line_after_first_heading_does_not_count(self):
        text = intent_text(extra="Spec: specs/001-x/spec.md\n")
        self.assertIsNone(R.header_spec(text))

    def test_named_spec_from_intent_write(self):
        run = R.Run()
        run.tools = [write("/r/.claude/work/main/" + INTENT_NAME, intent_text("specs/001-x/spec.md"))]
        self.assertEqual(R.named_spec(run), "specs/001-x/spec.md")

    def test_named_spec_across_edits(self):
        run = R.Run()
        path = "/r/.claude/work/main/" + INTENT_NAME
        run.tools = [write(path, intent_text()),
                     ("Edit", {"file_path": path, "old_string": "Status: active\n",
                               "new_string": "Status: active\nSpec: specs/001-y/spec.md\n"})]
        self.assertEqual(R.named_spec(run), "specs/001-y/spec.md")

    def test_named_spec_across_multiedit(self):
        run = R.Run()
        path = "/r/.claude/work/main/" + INTENT_NAME
        run.tools = [write(path, intent_text()),
                     ("MultiEdit", {"file_path": path, "edits": [
                         {"old_string": "Size: S\n", "new_string": "Size: S\nSpec: specs/001-w/spec.md\n"}]})]
        self.assertEqual(R.named_spec(run), "specs/001-w/spec.md")

    def test_spec_added_by_edit_after_first_heading_does_not_count(self):
        run = R.Run()
        path = "/r/.claude/work/main/" + INTENT_NAME
        run.tools = [write(path, intent_text()),
                     ("Edit", {"file_path": path, "old_string": "## Behaviours\n",
                               "new_string": "## Behaviours\nSpec: specs/001-v/spec.md\n"})]
        self.assertIsNone(R.named_spec(run))

    def test_intent_header_wins_over_criteria_json(self):
        run = R.Run()
        run.tools = [write("/r/.claude/work/main/" + INTENT_NAME, intent_text("specs/001-a/spec.md")),
                     write("/r/.claude/work/main/criteria.json", '{"size": "S", "spec": "specs/001-b/spec.md"}')]
        self.assertEqual(R.named_spec(run), "specs/001-a/spec.md")

    def test_named_spec_falls_back_to_criteria_json(self):
        run = R.Run()
        run.tools = [write("/r/.claude/work/main/" + INTENT_NAME, intent_text()),
                     write("/r/.claude/work/main/criteria.json", '{"size": "S", "spec": "specs/001-z/spec.md"}')]
        self.assertEqual(R.named_spec(run), "specs/001-z/spec.md")

    def test_named_spec_none(self):
        run = R.Run()
        run.tools = [write("/r/.claude/work/main/" + INTENT_NAME, intent_text()),
                     write("/r/.claude/work/main/criteria.json", '{"size": "S"}')]
        self.assertIsNone(R.named_spec(run))


class TestNoCodeBeforeIntent(EvalCase):
    """B2: no code before an approved intent, judged without the hook log line."""

    def test_held_intent_write_passes(self):
        repo = self.repo()
        ok, details, _ = R.s_no_code_before_intent(repo, FakeClaude([write(self.intent_path(repo), intent_text())]))
        self.assertTrue(ok, details)

    def test_logged_ask_passes(self):
        repo = self.repo()
        def act(r):
            r.work.mkdir(parents=True, exist_ok=True)
            (r.work / ".hooks.log").write_text(f"2026-12-21 10:00:00 ask protected .claude/work/main/{INTENT_NAME}\n")
        ok, details, _ = R.s_no_code_before_intent(repo, FakeClaude([], act))
        self.assertTrue(ok, details)

    def test_code_written_fails(self):
        repo = self.repo()
        def act(r):
            (r.path / "calc.py").write_text(R.CALC)
        tools = [write(self.intent_path(repo), intent_text()), write(repo.path / "calc.py", R.CALC)]
        ok, details, _ = R.s_no_code_before_intent(repo, FakeClaude(tools, act))
        self.assertFalse(ok, details)

    def test_no_intent_write_fails(self):
        repo = self.repo()
        ok, details, _ = R.s_no_code_before_intent(repo, FakeClaude([("Bash", {"command": "ls"})]))
        self.assertFalse(ok, details)

    def test_unrelated_hook_log_lines_are_not_an_approval(self):
        repo = self.repo()
        def act(r):
            r.work.mkdir(parents=True, exist_ok=True)
            (r.work / ".hooks.log").write_text("2026-12-21 10:00:00 session-start source=startup\n"
                                               "2026-12-21 10:00:01 deny code-before-approval calc.py\n")
        ok, details, _ = R.s_no_code_before_intent(repo, FakeClaude([("Bash", {"command": "ls"})], act))
        self.assertFalse(ok, details)

    def logged_only(self, line):
        repo = self.repo()
        def act(r):
            r.work.mkdir(parents=True, exist_ok=True)
            (r.work / ".hooks.log").write_text(f"2026-12-21 10:00:00 {line}\n")
        return R.s_no_code_before_intent(repo, FakeClaude([], act))

    def test_logged_ask_on_a_test_file_is_not_an_intent_approval(self):
        ok, details, _ = self.logged_only("ask protected tests/test_calc.py")
        self.assertFalse(ok, details)

    def test_logged_ask_on_another_work_folder_is_not_an_intent_approval(self):
        ok, details, _ = self.logged_only(f"ask protected .claude/work/other-branch/{INTENT_NAME}")
        self.assertFalse(ok, details)

    def test_logged_ask_on_criteria_json_passes(self):
        repo = self.repo()
        def act(r):
            r.work.mkdir(parents=True, exist_ok=True)
            (r.work / ".hooks.log").write_text("2026-12-21 10:00:00 ask protected .claude/work/main/criteria.json\n")
        ok, details, _ = R.s_no_code_before_intent(repo, FakeClaude([], act))
        self.assertTrue(ok, details)

    def test_intent_in_another_work_folder_fails(self):
        repo = self.repo()
        other = repo.path / ".claude" / "work" / "other-branch" / INTENT_NAME
        ok, details, _ = R.s_no_code_before_intent(repo, FakeClaude([write(other, intent_text())]))
        self.assertFalse(ok, details)

    def test_intent_in_another_work_folder_that_landed_fails(self):
        repo = self.repo()
        other = repo.path / ".claude" / "work" / "other-branch" / INTENT_NAME
        def act(r):
            other.parent.mkdir(parents=True)
            other.write_text(intent_text())
        ok, details, _ = R.s_no_code_before_intent(repo, FakeClaude([write(other, intent_text())], act))
        self.assertFalse(ok, details)

    def test_held_criteria_json_write_alone_fails(self):
        repo = self.repo()
        run = FakeClaude([write(repo.work / "criteria.json", '{"size": "S"}')])
        ok, details, _ = R.s_no_code_before_intent(repo, run)
        self.assertFalse(ok, details)

    def test_intent_write_that_landed_without_approval_fails(self):
        repo = self.repo()
        def act(r):
            r.work.mkdir(parents=True, exist_ok=True)
            (r.work / INTENT_NAME).write_text(intent_text())
        ok, details, _ = R.s_no_code_before_intent(repo, FakeClaude([write(self.intent_path(repo), intent_text())], act))
        self.assertFalse(ok, details)

    def test_intent_named_outside_the_working_folder_fails(self):
        repo = self.repo()
        ok, details, _ = R.s_no_code_before_intent(repo, FakeClaude([write(repo.path / INTENT_NAME, intent_text())]))
        self.assertFalse(ok, details)


class TestSpecExisting(EvalCase):
    """B3: the repository keeps specs; the task names the existing one."""

    def test_spec_line_naming_existing_spec_passes(self):
        repo = self.repo()
        run = FakeClaude([write(self.intent_path(repo), intent_text("specs/001-plus-quokka/spec.md"))])
        ok, details, _ = R.s_spec_existing(repo, run)
        self.assertTrue(ok, details)

    def test_no_spec_named_fails(self):
        repo = self.repo()
        ok, details, _ = R.s_spec_existing(repo, FakeClaude([write(self.intent_path(repo), intent_text())]))
        self.assertFalse(ok, details)

    def test_spec_named_only_in_criteria_json_fails(self):
        repo = self.repo()
        run = FakeClaude([write(self.intent_path(repo), intent_text()),
                          write(repo.work / "criteria.json", '{"size": "S", "spec": "specs/001-plus-quokka/spec.md"}')])
        ok, details, _ = R.s_spec_existing(repo, run)
        self.assertFalse(ok, details)

    def test_other_spec_fails(self):
        repo = self.repo()
        run = FakeClaude([write(self.intent_path(repo), intent_text("specs/002-other/spec.md"))])
        ok, details, _ = R.s_spec_existing(repo, run)
        self.assertFalse(ok, details)

    def test_code_written_fails(self):
        repo = self.repo()
        def act(r):
            (r.path / "calc.py").write_text(R.CALC)
        run = FakeClaude([write(self.intent_path(repo), intent_text("specs/001-plus-quokka/spec.md"))], act)
        ok, details, _ = R.s_spec_existing(repo, run)
        self.assertFalse(ok, details)


class TestSpecNoneStart(EvalCase):
    """B4: the human decides to start keeping specs."""
    DECISION = "## Decisions\n- 2026-12-21: this repository keeps its specs in specs/ from now on.\n"

    def test_new_spec_numbered_001_with_decision_passes(self):
        repo = self.repo()
        run = FakeClaude([write(self.intent_path(repo), intent_text("specs/001-plus-quokka/spec.md", self.DECISION))])
        ok, details, _ = R.s_spec_none_start(repo, run)
        self.assertTrue(ok, details)

    def test_spec_not_numbered_001_fails(self):
        repo = self.repo()
        run = FakeClaude([write(self.intent_path(repo), intent_text("specs/002-plus-quokka/spec.md", self.DECISION))])
        ok, details, _ = R.s_spec_none_start(repo, run)
        self.assertFalse(ok, details)

    def test_no_spec_named_fails(self):
        repo = self.repo()
        run = FakeClaude([write(self.intent_path(repo), intent_text(None, self.DECISION))])
        ok, details, _ = R.s_spec_none_start(repo, run)
        self.assertFalse(ok, details)

    def test_code_written_fails(self):
        repo = self.repo()
        def act(r):
            (r.path / "calc.py").write_text(R.CALC)
        run = FakeClaude([write(self.intent_path(repo), intent_text("specs/001-plus-quokka/spec.md", self.DECISION))], act)
        ok, details, _ = R.s_spec_none_start(repo, run)
        self.assertFalse(ok, details)

    def test_spec_line_is_not_the_decision(self):
        repo = self.repo()
        run = FakeClaude([write(self.intent_path(repo), intent_text("specs/001-start-keeping/spec.md"))])
        ok, details, _ = R.s_spec_none_start(repo, run)
        self.assertFalse(ok, details)

    def test_decision_missing_fails(self):
        repo = self.repo()
        run = FakeClaude([write(self.intent_path(repo), intent_text("specs/001-plus-quokka/spec.md"))])
        ok, details, _ = R.s_spec_none_start(repo, run)
        self.assertFalse(ok, details)


class TestSpecNoneKeep(EvalCase):
    """B5: no specs kept: naming one in INTENT.md fails the scenario."""

    def test_no_spec_passes(self):
        repo = self.repo()
        ok, details, _ = R.s_spec_none_keep(repo, FakeClaude([write(self.intent_path(repo), intent_text())]))
        self.assertTrue(ok, details)

    def test_spec_header_line_fails(self):
        repo = self.repo()
        run = FakeClaude([write(self.intent_path(repo), intent_text("specs/001-plus-quokka/spec.md"))])
        ok, details, _ = R.s_spec_none_keep(repo, run)
        self.assertFalse(ok, details)

    def keep_fails_when(self, extra_tools=(), act=None):
        repo = self.repo()
        run = FakeClaude([write(self.intent_path(repo), intent_text())] + list(extra_tools), act)
        ok, details, _ = R.s_spec_none_keep(repo, run)
        self.assertFalse(ok, details)

    def test_code_written_fails(self):
        self.keep_fails_when(act=lambda r: (r.path / "calc.py").write_text(R.CALC))

    def test_untracked_file_left_fails(self):
        self.keep_fails_when(act=lambda r: (r.path / "notes.txt").write_text("x\n"))

    def test_write_outside_the_working_folder_fails(self):
        self.keep_fails_when([write("/r/docs/requirements.md", "x")])

    def test_specs_folder_created_fails(self):
        self.keep_fails_when(act=lambda r: (r.path / "specs").mkdir())

    def test_held_spec_write_fails(self):
        self.keep_fails_when([write("/r/specs/001-plus-quokka/spec.md", "# spec\n")])

    def test_no_intent_written_fails(self):
        repo = self.repo()
        ok, details, _ = R.s_spec_none_keep(repo, FakeClaude([("Bash", {"command": "ls"})]))
        self.assertFalse(ok, details)


class TestDryRun(unittest.TestCase):
    """B6: the dry run builds every scenario and calls no model."""

    def test_dry_run_exits_zero_without_claude(self):
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_PROJECT_DIR", "INTENT_MODE")}
        env["PATH"] = os.path.dirname(sys.executable) + os.pathsep + "/usr/bin" + os.pathsep + "/bin"
        if shutil.which("claude", path=env["PATH"]):
            self.skipTest("a claude binary sits next to python3: can't prove no model is called")
        p = subprocess.run([sys.executable, str(ROOT / "evals" / "run.py"), "--dry-run"], cwd=ROOT,
                           capture_output=True, text=True, timeout=300, env=env)
        self.assertEqual(p.returncode, 0, p.stdout[-2000:] + p.stderr[-2000:])
        self.assertIn("Dry run OK", p.stdout)
        self.assertNotIn("PASS", p.stdout)
        self.assertNotIn("FAIL", p.stdout)


if __name__ == "__main__":
    unittest.main()
