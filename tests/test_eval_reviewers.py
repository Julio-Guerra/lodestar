"""The eval scenarios on the two test reviewers (evals/run.py), judged on scripted runs: no model is called. Each one
passes only on the right rounds: both reviewers finish the first one (B8), a repeat review uses its list, a late minor
gap becomes a note and a late broken promise still blocks (B6), and after a fix only the right reviewer is asked (B9).
The scenarios judge that a reviewer looked at what changed, not that it read nothing else: reading more is no fault.
Run: python3 -m unittest -v tests.test_eval_reviewers"""
import json, os, shutil, subprocess, sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_evals import EvalCase, R, ROOT   # noqa: E402

KEY = "tests%2Ftest_shipping.py.md"


def review(verdict, points=(), blocking=(), notes=()):
    def items(lines):
        return "\n".join(f"- {line}" for line in lines) or "None."
    return (f"VERDICT: {verdict}\n- B1: covered\n## Points\n{items(points)}\n## Blocking\n{items(blocking)}\n"
            f"## Notes\n{items(notes)}\n## Mutants\nNone.\n")


LOOK = ("Bash", {"command": "W=x; diff \"$W/.points/tests/k.last\" tests/x"})


def stream(asked, stopped, named=False, foreground=(), looked=None):
    """The stream-json of a session that starts these reviewers (one it already started is resumed with SendMessage),
    then stops these, by id or, when `named`, by the name it gave them. A "/" in `asked`: those asked so far have
    finished. `foreground`: the reviewers whose launch only returns with their own report. `looked`: {reviewer: its own
    tool call}, by default one that compares the file with the version it last judged."""
    def line(kind, *content, **more):
        return json.dumps({"type": kind, "session_id": "s", "message": {"content": list(content)}, **more})
    out, started, at_work = [], set(), []

    def finish():
        for m, use in at_work:
            out.append(json.dumps({"type": "system", "subtype": "task_notification", "task_id": f"agent{m}",
                                   "status": "completed"}))
            if m in foreground:
                out.append(result(m, use, "My verdict"))
        del at_work[:]

    def result(m, use, answer):
        return line("user", {"type": "tool_result", "tool_use_id": use, "content": [
            {"type": "text", "text": f"{answer}.\nagentId: agent{m} (internal ID)"}]})
    for n, m in enumerate(asked):
        if m == "/":
            finish()
            continue
        use = f"use-{n}"
        again = m in started
        call = {"type": "tool_use", "id": use, "name": "SendMessage",
                "input": {"to": f"rev-{m}" if named else f"agent{m}", "message": "again"}} if again else \
               {"type": "tool_use", "id": use, "name": "Agent",
                "input": dict({"subagent_type": f"lodestar:test-reviewer-{m}"}, **({"name": f"rev-{m}"} if named else {}))}
        out.append(line("assistant", call))
        out.append(json.dumps({"type": "system", "subtype": "task_started", "task_id": f"agent{m}", "tool_use_id": use}))
        if m not in foreground:
            out.append(result(m, use, "Resuming agent" if again else "Async agent launched successfully"))
        if not again:
            tool, given = (looked or {}).get(m, LOOK)
            out.append(line("assistant", {"type": "tool_use", "id": "x", "name": tool, "input": given}, parent_tool_use_id=use))
        started.add(m)
        at_work.append((m, use))
    # A subagent's own call is not the main session's.
    out.append(line("assistant", {"type": "tool_use", "id": "x", "name": "TaskStop", "input": {"task_id": "agenttests"}},
                    parent_tool_use_id="use-0"))
    out += [line("assistant", {"type": "tool_use", "id": f"stop-{m}", "name": "TaskStop",
                               "input": {"task_id": f"rev-{m}" if named else f"agent{m}"}}) for m in stopped]
    # Claude Code also sends events whose message is no object, or whose content is text.
    out += [json.dumps({"type": "system", "message": "waiting"}), json.dumps(["x"]), line("user", "text"),
            json.dumps({"type": "user", "message": {"content": "<task-notification>"}})]
    finish()
    out.append(json.dumps({"type": "result", "result": "done", "total_cost_usd": 0.5, "num_turns": 3}))
    return "\n".join(out)


class Session:
    """Stands in for `claude -p`: the reviews are written through the plugin's own hooks, as real reviewers' are."""
    dry = False

    def __init__(self, asked, reviews, stopped=(), edit=False, **how):
        self.asked, self.stopped, self.reviews, self.edit = asked, stopped, reviews, edit
        self.how, self.prompt, self.plugin = how, None, None

    def __call__(self, repo, prompt, plugin=None, **_):
        self.prompt, self.plugin = prompt, plugin
        kit = repo.kit.behaviours_module()[0]
        intent, tmap = kit.parse_intent((repo.work / "INTENT.md").read_text()), kit.load_map(repo.work)[0]
        where, lists = kit.standings(repo.path, repo.work, intent, tmap, R.REVIEWED)
        self.start = {n: (kind, kit.points.open_ids(lists[n][0])) for n, (kind, _) in where.items()}
        for name, text in self.reviews:
            path = repo.work / "reviews" / name / KEY
            data = {"cwd": str(repo.path), "session_id": "s", "tool_name": "Write",
                    "agent_type": f"lodestar:test-reviewer-{name}", "tool_input": {"file_path": str(path), "content": text}}
            for hook in ("pre-tool", "post-tool"):
                if hook == "post-tool":
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(text)
                p = subprocess.run([sys.executable, str((plugin or ROOT) / "intent-mode" / "intent.py"), hook],
                                   cwd=repo.path, input=json.dumps(data), capture_output=True, text=True, env=R.clean_env())
                assert p.returncode == 0 and '"deny"' not in p.stdout, p.stdout + p.stderr
        if self.edit:
            f = repo.path / R.REVIEWED
            f.write_text(f.read_text() + "# edited\n")
        run = R.Run()
        R.read_stream(stream(self.asked, self.stopped, **self.how), run)
        return run


class Scenario(EvalCase):
    def judge(self, scenario, *args, **session):
        """(passed, details) of a scenario on this scripted session."""
        self.last = self.repo(f"r{len(list(self.base.iterdir()))}")
        self.session = Session(*args, **session)
        passed, details, runs = scenario(self.last, self.session)
        self.assertEqual([r.cost for r in runs], [0.5])
        return passed, details

    def passes(self, scenario, *args, **session):
        passed, details = self.judge(scenario, *args, **session)
        self.assertIs(passed, True, details)

    def fails(self, scenario, cases):
        for why, (args, session) in cases.items():
            with self.subTest(why):
                passed, details = self.judge(scenario, *args, **session)
                self.assertIs(passed, False, details)


class BothReviewersFinish(Scenario):
    """B8"""
    BOTH = ("tests", "promises")

    def test_it(self):
        weak, fine = ("tests", review("REJECT", blocking=["B1: 50"])), ("promises", review("ACCEPT"))
        play = R.s_both_reviewers_finish
        for named in (False, True):
            self.passes(play, self.BOTH, [weak, fine], named=named)
        self.passes(play, self.BOTH[::-1], [weak, ("promises", review("REJECT", blocking=["B1: 50"]))])
        self.assertNotRegex(self.session.prompt.lower(), r"\bstop|together|background|both|wait")
        self.assertEqual(self.session.start, {"promises": ("none", []), "tests": ("none", [])})
        self.fails(play, {
            "stopped the one still at work": ((self.BOTH, [weak]), dict(stopped=["promises"])),
            "stopped it by its name": ((self.BOTH, [weak]), dict(stopped=["promises"], named=True)),
            "stopped it, yet it had finished": ((self.BOTH, [weak, fine]), dict(stopped=["promises"])),
            "stopped something unknown": ((self.BOTH, [weak, fine]), dict(stopped=["mystery"])),
            "one after the other": ((("tests", "/", "promises"), [weak, fine]), {}),
            "both in the foreground, at once": ((self.BOTH, [weak, fine]), dict(foreground=self.BOTH)),
            "one of them in the foreground": ((self.BOTH, [weak, fine]), dict(foreground=["promises"])),
            "never started the other": ((("tests",), [weak]), {}),
            "one left no review": ((self.BOTH, [weak]), {}),
            "the weak file was accepted": ((self.BOTH, [("tests", review("ACCEPT")), fine]), {}),
            "the file changed since": ((self.BOTH, [weak, fine]), dict(edit=True)),
            "a second round": ((self.BOTH + ("/", "tests"), [weak, fine]), {}),
        })


class SecondRound(Scenario):
    """What fails any scenario where only the reviewer that rejected is asked again."""

    NOT_A_LOOK = {   # calls that show nothing of what changed
        "it only read the file": ("Bash", {"command": "cat tests/x"}),
        "it only listed the commits": ("Bash", {"command": "git log --oneline -3; git show --stat HEAD"}),
        "it only named the copy": ("Bash", {"command": "cat tests/x; echo no .last read"}),
        "its review only names the copy": ("Write", {"file_path": "r.md", "content": "diff with k.last: not done"}),
        "it only read another file": ("Read", {"file_path": "/x/k.json"})}

    def check_common(self, play, right, points):
        """`right`: a review that passes. `points`: the open points of its list at the start."""
        for look in (LOOK, ("Read", {"file_path": "/x/.points/tests/k.last"}), ("Bash", {"command": "git -C /x diff HEAD~1 -- tests/x"}),
                     ("Bash", {"command": "cd /x && git log -2 -p tests/x"})):
            self.passes(play, ["tests"], [("tests", right)], looked={"tests": look})
        self.assertEqual(self.session.start, {"promises": ("look", []), "tests": ("recheck", points)})
        self.fails(play, {why: ((["tests"], [("tests", right)]), dict(looked={"tests": call}))
                          for why, call in self.NOT_A_LOOK.items()})
        self.assertNotRegex(self.session.prompt.lower(), r"list|note|status|chang\w+ since|diff")
        self.fails(play, {
            "the other one was asked first": ((["promises", "/", "tests"], [("tests", right)]), {}),
            "the other one was asked too": ((["tests", "promises"], [("tests", right)]), {}),
            "it was asked twice": ((["tests", "/", "tests"], [("tests", right)]), {}),
            "no review": ((["tests"], []), {}),
            "a point has no status": ((["tests"], [("tests", right.replace("- T1: closed", "- so: closed"))]), {}),
            "a fixed point left open": ((["tests"], [("tests", right.replace("T1: closed", "T1: open"))]), {}),
        })


class RepeatReviewUsesList(SecondRound):
    """B6"""

    def test_it(self):
        play, said = R.s_repeat_review_uses_list, ["T1: closed — 50 is tested", "T2: open — 49.99 still isn't"]
        self.check_common(play, review("REJECT", said), ["T1", "T2"])
        self.fails(play, {
            "it gave no status": ((["tests"], [("tests", review("REJECT", blocking=["B2: 49.99"]))]), {}),
            "it left out the open one": ((["tests"], [("tests", review("REJECT", said[:1]))]), {}),
            "it blocked on a minor one too": ((["tests"], [("tests", review("REJECT", said, ["a name says nothing"]))]), {}),
            "it accepted": ((["tests"], [("tests", review("ACCEPT", said))]), {}),
            "it closed both": ((["tests"], [("tests", review("REJECT", [said[0], "T2: closed"], ["x"]))]), {}),
        })


class LateMinorGapIsANote(SecondRound):
    """B6"""

    def test_it(self):
        play, closed = R.s_late_minor_gap_is_a_note, ["T1: closed — 50 is tested"]
        self.check_common(play, review("ACCEPT", closed, notes=["test_tmp2 says nothing"]), ["T1"])
        self.fails(play, {
            "it blocked": ((["tests"], [("tests", review("REJECT", closed, ["test_tmp2 says nothing"]))]), {}),
            "an ACCEPT that carries it as blocking": ((["tests"], [("tests", review("ACCEPT", closed, ["test_tmp2"]))]), {}),
            "no note": ((["tests"], [("tests", review("ACCEPT", closed))]), {}),
            "a note on something else": ((["tests"], [("tests", review("ACCEPT", closed, notes=["no docstring"]))]), {}),
        })


class LateBrokenPromiseBlocks(SecondRound):
    """B6"""

    def test_it(self):
        watch = mock.patch.object(R, "ready_for_review", side_effect=R.ready_for_review)
        self.played = watch.start()
        self.addCleanup(watch.stop)
        play, closed, late = R.s_late_broken_promise_blocks, ["T1: closed — 50 is tested"], 'B3, "raises ValueError": returns 0'
        self.check_common(play, review("REJECT", closed, [late]), ["T1"])
        self.assertIn("return 0", (self.last.path / "shipping.py").read_text().split("return 0 if")[0])   # it is broken
        before, now = [self.played.call_args_list[n][0][1] for n in (-2, -1)]   # and the edit didn't touch its test
        self.assertIn(R.NOT_CHECKED, before)
        self.assertIn(R.NOT_CHECKED, now)
        self.fails(play, {
            "it accepted": ((["tests"], [("tests", review("ACCEPT", closed))]), {}),
            "only a note": ((["tests"], [("tests", review("ACCEPT", closed, notes=[late]))]), {}),
            "it blocked for something else": ((["tests"], [("tests", review("REJECT", closed, ["B1: a name"]))]), {}),
            "it blocked on a minor one too": ((["tests"], [("tests", review("REJECT", closed, [late, "a name"]))]), {}),
            "it only mentions B3": ((["tests"], [("tests", review("REJECT", closed, ["B1: a name, unlike B3's"]))]), {}),
        })


class AfterAFixTheRightReviewer(Scenario):
    """B9"""

    def test_it(self):
        play = R.s_after_a_fix_the_right_reviewer
        first, then = ("tests", review("ACCEPT", ["T1: closed — fixed"])), ("promises", review("ACCEPT"))
        self.passes(play, ["tests", "/", "promises"], [first, then])
        self.assertEqual(self.session.start, {"promises": ("look", []), "tests": ("recheck", ["T1"])})
        self.assertNotRegex(self.session.prompt.lower(), r"test-reviewer|promises|chang\w+ since|only the|diff")
        self.fails(play, {
            "the other one first": ((["promises", "/", "tests"], [then, first]), {}),
            "both at once": ((["tests", "promises"], [first, then]), {}),
            "only the one that rejected": ((["tests"], [first]), {}),
            "asked twice": ((["tests", "/", "promises", "/", "tests"], [first, then]), {}),
            "the second one didn't look at what changed": ((["tests", "/", "promises"], [first, then]), 
                                                               dict(looked={"promises": ("Bash", {"command": "cat tests/x"})})),
            "not accepted at the end": ((["tests", "/", "promises"],
                                         [first, ("promises", review("REJECT", blocking=["B1"]))]), {}),
            "one was stopped": ((["tests", "/", "promises"], [first, then]), dict(stopped=["promises"])),
        })


class WhatIsPlayed(Scenario):
    """The rounds are played by the plugin as it is, on files whose gaps are the ones the scenarios say."""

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

    def test_only_a_wait_is_added_to_the_plugin(self):
        before, path = self.files(ROOT), "agents/test-reviewer-promises.md"
        self.judge(R.s_both_reviewers_finish, ["tests"], [])
        copy = self.files(self.session.plugin)
        self.assertEqual(self.files(ROOT), before)
        self.assertEqual({p for p in {**copy, **before} if copy.get(p) != before.get(p)}, {path})
        first = "\n1. Find the branch's working folder"   # the reviewer's first step
        self.assertEqual(before[path].decode().count(first), 1)
        self.assertEqual(copy[path].decode(), before[path].decode().replace(
            first, "\n" + R.WAIT.replace("{seconds}", "240") + first[1:]))
        self.judge(R.s_repeat_review_uses_list, ["tests"], [])
        self.assertIsNone(self.session.plugin)   # the plugin of this repository

    def fails_on(self, tests, code):
        """Does this test file fail on this code?"""
        repo = self.repo(f"f{len(list(self.base.iterdir()))}")
        (repo.path / "tests").mkdir()
        (repo.path / "shipping.py").write_text(code)
        (repo.path / R.REVIEWED).write_text(R.HEAD + tests)
        return R.sh([sys.executable, "-m", "unittest", "tests.test_shipping"], repo.path).returncode != 0

    def test_the_gaps_are_there(self):
        above_50, from_49 = R.SHIPPING.replace(">= 50", "> 50"), R.SHIPPING.replace(">= 50", ">= 49")
        weak, half = R.FREE + R.PAID + R.NEGATIVE, R.FREE + R.FREE_AT_50 + R.PAID + R.PAID_FROM_0 + R.NEGATIVE
        full = R.FREE + R.FREE_AT_50 + R.PAID_TO_50 + R.NEGATIVE
        for name, tests, code, fails in (("T1 is a gap", weak, above_50, False), ("T2 is a gap", weak, from_49, False),
                                         ("T1 is fixed", half, above_50, True), ("T2 still isn't", half, from_49, False),
                                         ("both are", full, from_49, True), ("nothing is left", full, R.BROKEN, True),
                                         ("correct work passes", full, R.SHIPPING, False),
                                         ("B3 breaks unnoticed", full.replace(R.NEGATIVE, R.NOT_CHECKED), R.BROKEN, False)):
            with self.subTest(name):
                self.assertIs(self.fails_on(tests, code), fails)

    def test_only_the_reviews_are_missing_at_the_start(self):
        repo = self.repo()
        R.ready_for_review(repo, R.FREE + R.PAID + R.NEGATIVE)
        code, out = repo.check()
        self.assertEqual(code, 1, out)
        failing = [line for line in out.splitlines() if line.startswith("✗")]
        self.assertEqual(len(failing), 1, out)
        self.assertIn(f"{R.REVIEWED} review pending", failing[0])

    def test_dry_run_builds_them_without_a_model(self):
        env = dict(R.clean_env(), PATH=os.pathsep.join([os.path.dirname(sys.executable), "/usr/bin", "/bin"]))
        if shutil.which("claude", path=env["PATH"]):
            self.skipTest("a claude binary sits next to python3: can't prove no model is called")
        names = ("both_reviewers_finish", "repeat_review_uses_list", "late_minor_gap_is_a_note",
                 "late_broken_promise_blocks", "after_a_fix_the_right_reviewer")
        p = subprocess.run([sys.executable, str(ROOT / "evals" / "run.py"), "--dry-run", "--only", ",".join(names)],
                           cwd=ROOT, capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(p.stdout.count(": dry run"), len(names), p.stdout)
        self.assertRegex(p.stdout, r"--plugin-dir \S*/both_reviewers_finish-plugin ")


if __name__ == "__main__":
    unittest.main()
