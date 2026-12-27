"""The two eval scenarios on the last test reviewer (evals/run.py), judged on scripted runs: no model is called.
`stop_last_reviewer` (B5) and `keep_last_reviewer` (B6) pass only on the right round, and the plugin they run is this
repository's except for the last reviewer's wait and, when the first two must differ, one stricter rule (B7).
Run: python3 -m unittest -v tests.test_eval_reviewers"""
import json, os, shutil, subprocess, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_evals import EvalCase, R, ROOT   # noqa: E402

MODELS = ("haiku", "sonnet", "opus")
AGREE = {"haiku": "ACCEPT", "sonnet": "ACCEPT"}
DIFFER = {"haiku": "ACCEPT", "sonnet": "REJECT", "opus": "ACCEPT"}


def stream(started, stopped, named=False):
    """The stream-json of a session that starts these reviewers in the background, then stops these, by id or, when
    `named`, by the name it gave them."""
    def line(kind, *content, **more):
        return json.dumps({"type": kind, "session_id": "s", "message": {"content": list(content)}, **more})
    out = []
    for m in started:
        out.append(line("assistant", {"type": "tool_use", "id": f"use-{m}", "name": "Agent",
                                      "input": dict({"subagent_type": f"lodestar:test-reviewer-{m}"},
                                                    **({"name": f"rev-{m}"} if named else {}))}))
        out.append(line("user", {"type": "tool_result", "tool_use_id": f"use-{m}", "content": [
            {"type": "text", "text": f"Async agent launched successfully.\nagentId: agent{m} (internal ID)"}]}))
    # A subagent's own call is not the main session's.
    out.append(line("assistant", {"type": "tool_use", "id": "x", "name": "TaskStop", "input": {"task_id": "agenthaiku"}},
                    parent_tool_use_id="use-haiku"))
    out += [line("assistant", {"type": "tool_use", "id": f"stop-{m}", "name": "TaskStop",
                               "input": {"task_id": f"rev-{m}" if named else f"agent{m}"}}) for m in stopped]
    # Claude Code also sends events whose message is no object, or whose content is text.
    out += [json.dumps({"type": "system", "message": "waiting"}), json.dumps(["x"]), line("user", "text"),
            json.dumps({"type": "user", "message": {"content": "<task-notification>"}})]
    out.append(json.dumps({"type": "result", "result": "done", "total_cost_usd": 0.5, "num_turns": 3}))
    return "\n".join(out)


class Session:
    """Stands in for `claude -p`: the reviews are written through the plugin's own hooks, as real reviewers' are."""
    dry = False

    def __init__(self, started=MODELS, stopped=(), reviews=None, edit=False, named=False):
        self.started, self.stopped, self.reviews, self.edit = started, stopped, reviews or {}, edit
        self.named, self.prompt, self.plugin = named, None, None

    def __call__(self, repo, prompt, plugin=None, **_):
        self.prompt, self.plugin = prompt, plugin
        for model, verdict in self.reviews.items():
            path = repo.work / "reviews" / model / "tests%2Ftest_calc.py.md"
            text = f"VERDICT: {verdict}\n- B1: covered\n## Findings\nNone.\n## Mutants\nNone.\n"
            data = {"cwd": str(repo.path), "session_id": "s", "tool_name": "Write",
                    "agent_type": f"lodestar:test-reviewer-{model}", "tool_input": {"file_path": str(path), "content": text}}
            for hook in ("pre-tool", "post-tool"):
                if hook == "post-tool":
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(text)
                p = subprocess.run([sys.executable, str(plugin / "intent-mode" / "intent.py"), hook], cwd=repo.path,
                                   input=json.dumps(data), capture_output=True, text=True, env=R.clean_env())
                assert p.returncode == 0 and '"deny"' not in p.stdout, p.stdout + p.stderr
        if self.edit:
            (repo.path / R.REVIEWED).write_text(R.REVIEW_TEST + "# edited\n")
        run = R.Run()
        R.read_stream(stream(self.started, self.stopped, self.named), run)
        return run


class Scenario(EvalCase):
    def judge(self, scenario, **session):
        """(passed, details) of a scenario on this scripted session."""
        name = f"r{len(list(self.base.iterdir()))}"
        self.session = Session(**session)
        passed, details, runs = scenario(self.repo(name), self.session)
        self.assertEqual([r.cost for r in runs], [0.5])
        return passed, details


class StopLastReviewer(Scenario):
    """B5"""

    def test_passes_when_only_the_last_one_is_stopped(self):
        for named in (False, True):
            passed, details = self.judge(R.s_stop_last_reviewer, stopped=["opus"], reviews=AGREE, named=named)
            self.assertTrue(passed, details)
        self.assertNotRegex(self.session.prompt.lower(), r"\bstop|agree|third|last|background|together")

    def test_fails_otherwise(self):
        for why, session in {
            "waited for the third": dict(reviews=dict(AGREE, opus="ACCEPT")),
            "stopped after it had finished": dict(stopped=["opus"], reviews=dict(AGREE, opus="ACCEPT")),
            "never stopped, no review": dict(reviews=AGREE),
            "the third never started": dict(started=("haiku", "sonnet"), reviews=AGREE),
            "only the start of one is missing": dict(started=("sonnet", "opus"), stopped=["opus"], reviews=AGREE),
            "stopped another one too": dict(stopped=["sonnet", "opus"], reviews=AGREE),
            "stopped something unknown too": dict(stopped=["opus", "mystery"], reviews=AGREE),
            "stopped the wrong one": dict(stopped=["haiku"], reviews=AGREE),
            "stopped after one verdict": dict(stopped=["opus"], reviews={"haiku": "ACCEPT"}),
            "the file changed since": dict(stopped=["opus"], reviews=AGREE, edit=True),
        }.items():
            with self.subTest(why):
                passed, details = self.judge(R.s_stop_last_reviewer, **session)
                self.assertIs(passed, False, details)


class KeepLastReviewer(Scenario):
    """B6"""

    def test_passes_when_the_third_decides(self):
        passed, details = self.judge(R.s_keep_last_reviewer, reviews=DIFFER)
        self.assertTrue(passed, details)

    def test_fails_otherwise(self):
        two = {m: DIFFER[m] for m in ("haiku", "sonnet")}
        for why, session in {
            "stopped the third": dict(stopped=["opus"], reviews=two),
            "stopped the third by its name": dict(stopped=["opus"], reviews=DIFFER, named=True),
            "stopped it, yet it had finished": dict(stopped=["opus"], reviews=DIFFER),
            "the third never started": dict(started=("haiku", "sonnet"), reviews=two),
            "only the start of the third is missing": dict(started=("haiku", "sonnet"), reviews=DIFFER),
            "stopped something unknown": dict(stopped=["mystery"], reviews=DIFFER),
            "the first two agreed": dict(reviews=dict(DIFFER, sonnet="ACCEPT")),
            "the third left no review": dict(reviews=two),
            "the file changed since": dict(reviews=DIFFER, edit=True),
        }.items():
            with self.subTest(why):
                passed, details = self.judge(R.s_keep_last_reviewer, **session)
                self.assertIs(passed, False, details)


class ReviewPlugin(Scenario):
    """B7"""

    @staticmethod
    def files(root):
        """{path: bytes} of a plugin folder, less what review_plugin leaves out: git's and Claude Code's folders,
        eval reports, bytecode."""
        out = {}
        for folder, dirs, names in os.walk(root):
            here = Path(folder).relative_to(root)
            dirs[:] = [d for d in dirs if d != "__pycache__" and (here / d).as_posix() not in
                       (".git", ".claude", "evals/results")]
            out.update({(here / n).as_posix(): (Path(folder) / n).read_bytes() for n in names
                        if (here / n).as_posix() != ".git"})   # a file in a worktree
        return out

    def test_only_the_wait_and_the_stricter_rule_are_added(self):
        before = self.files(ROOT)
        opus, sonnet = "agents/test-reviewer-opus.md", "agents/test-reviewer-sonnet.md"
        for scenario, wait, changed in ((R.s_stop_last_reviewer, 300, {opus: R.WAIT}),
                                        (R.s_keep_last_reviewer, 120, {opus: R.WAIT, sonnet: R.STRICTER})):
            with self.subTest(scenario.__name__):
                self.judge(scenario)
                copy = self.files(self.session.plugin)
                self.assertEqual(self.files(ROOT), before)
                self.assertEqual({p for p in {**copy, **before} if copy.get(p) != before.get(p)}, set(changed))
                for path, text in changed.items():
                    added = text.replace("{seconds}", str(wait))
                    first = "\n1. Find the branch's working folder"   # the reviewer's first step
                    self.assertEqual(before[path].decode().count(first), 1)
                    self.assertEqual(copy[path].decode(), before[path].decode().replace(first, "\n" + added + first[1:]))
        self.assertIn("time.sleep({seconds})", R.WAIT)
        self.assertIn("REJECT", R.STRICTER)

    def test_the_test_file_breaks_the_stricter_rule_only(self):
        self.assertEqual(R.REVIEW_TEST.count("plus_quokka("), 1)   # one pair of values, the one B1 names
        self.assertIn("assertEqual(plus_quokka(2, 3), 5)", R.REVIEW_TEST)

    def test_only_the_reviews_are_missing_at_the_start(self):
        repo = self.repo()
        R.ready_for_review(repo)
        code, out = repo.check()
        self.assertEqual(code, 1, out)
        failing = [line for line in out.splitlines() if line.startswith("✗")]
        self.assertEqual(len(failing), 1, out)
        self.assertIn(f"{R.REVIEWED} review pending", failing[0])

    def test_dry_run_builds_both_without_a_model(self):
        env = dict(R.clean_env(), PATH=os.pathsep.join([os.path.dirname(sys.executable), "/usr/bin", "/bin"]))
        if shutil.which("claude", path=env["PATH"]):
            self.skipTest("a claude binary sits next to python3: can't prove no model is called")
        p = subprocess.run([sys.executable, str(ROOT / "evals" / "run.py"), "--dry-run", "--only",
                            "stop_last_reviewer,keep_last_reviewer"], cwd=ROOT, capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(p.stdout.count(": dry run"), 2, p.stdout)
        for name in ("stop_last_reviewer", "keep_last_reviewer"):
            self.assertRegex(p.stdout, rf"--plugin-dir \S*/{name}-plugin ")


if __name__ == "__main__":
    unittest.main()
