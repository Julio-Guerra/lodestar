"""Two test reviewers, both on Opus, that must both accept: what METHOD.md tells Claude of a first round (B8) and of the
next ones (B9), what each reviewer is told to do with its list (B6), what becomes of the reviews of the three former
reviewers (B12), and that a session waits for a reviewer at work, then stays held (B1). What Claude and the reviewers
then do is measured by evals/run.py.
Run: python3 -m unittest -v tests.test_two_reviewers"""
import json, sys, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_intent import ROOT   # noqa: E402
from tests.test_behaviour_flow import B1, BRepo, intent_text, key_of   # noqa: E402
from tests.test_integrity import INTEGRITY   # noqa: E402
from tests.test_review_lists import Listed, body   # noqa: E402
from tests.test_review_saves import BEHAVIOURS, KEY   # noqa: E402

REL = "tests/test_behaviours.py"
NAMES = ("promises", "tests")


class Method(unittest.TestCase):
    """B8 and B9: the instructions are in the Reviews rule itself, where Claude reads how to run a round."""

    def steps(self):
        """{step: its text} of the Reviews rule."""
        text = (ROOT / "intent-mode" / "METHOD.md").read_text()
        self.assertEqual(text.count("- **Reviews:**"), 1)
        rule = text[text.index("- **Reviews:**"):text.index("- **Done:**")]
        return {part.split(":*", 1)[0]: part.split(":*", 1)[1] for part in rule.split("\n  - *")[1:] if ":*" in part}

    def test_first_round(self):
        self.assertIn("start both together, in the background, and stop neither", self.steps()["First round"])

    def test_repeat_rounds(self):
        said = self.steps()["Repeat rounds"]
        after = 0   # each clause comes after the one before it
        for needed in ("only to the reviewer that rejected it", "Once it accepts",
                       "if the file changed since the other reviewer's ACCEPT, send it to that one, to read only the changes"):
            self.assertIn(needed, said[after:])
            after = said.index(needed, after) + len(needed)

    def test_limit_and_notes(self):
        said = self.steps()["Limit"]
        for needed in ("after 4 reviewed versions", "ONE question for all the stuck ones", "## Review decisions"):
            self.assertIn(needed, said)
        self.assertIn("block nothing: never ask about them", self.steps()["Fixes"])

    def test_nothing_is_left_of_the_three_reviewers(self):
        for file in [ROOT / "intent-mode" / "METHOD.md", *(ROOT / "agents").glob("*.md"), *(ROOT / "commands").glob("*.md")]:
            text = file.read_text().lower()
            for gone in ("2 of 3", "haiku", "test-reviewer-sonnet", "test-reviewer-opus", "third finish"):
                self.assertNotIn(gone, text, file.name)


class WhatAReviewerDoesWithItsList(unittest.TestCase):
    """B6."""

    def test_instructions(self):
        for name in NAMES:
            text = (ROOT / "agents" / f"test-reviewer-{name}.md").read_text()
            for needed in ("Give EVERY point a status", "read what changed since the version you last judged",
                           "A new point blocks whenever you see it, in changed lines or not",
                           "A point blocks only if all four are true",
                           "It quotes the words of the behaviour that are broken, or that could break unnoticed",
                           "It shows a wrong version of the work itself",
                           "No other test or check of the task catches that wrong version",
                           "The stricter test you ask for would still pass on correct work",
                           "REJECT if a point of your list is still open or `## Blocking` holds one, and only then",
                           "read only the changes, and confirm or reject",
                           "with the Write tool, in a call of its own"):   # else its points can be lost
                self.assertIn(needed, text, name)


def repo(*reviews):
    """A task whose only open condition can be the reviews."""
    r = BRepo()
    r.write_behaviours()
    r.approve()
    for name, verdict in reviews:
        assert r.review(REL, name, verdict) != "deny", (name, verdict)
    r.eval_pass()
    return r


class FormerReviewers(unittest.TestCase):
    """B12: the task was reviewed by the version before, then Lodestar was updated."""

    def test_their_reviews_no_longer_count(self):
        r = repo(*[(name, "ACCEPT") for name in NAMES])
        self.assertEqual(r.check().returncode, 0)
        seals = r.work / ".review-seals.json"
        (seal,) = {json.dumps(s) for s in json.loads(seals.read_text()).values()}   # both were given the same
        former = ("haiku", "sonnet", "opus")
        for name in former:
            f = r.work / "reviews" / name / f"{key_of(REL)}.md"
            f.parent.mkdir()
            f.write_text("VERDICT: ACCEPT\n- B1: covered\n## Findings\nNone.\n## Mutants\nNone.\n")
            INTEGRITY.record(r.work, f"reviews/{name}/{f.name}")
        for name in NAMES:
            (r.work / "reviews" / name / f"{key_of(REL)}.md").unlink()
            (r.work / ".points" / name / f"{key_of(REL)}.json").unlink()
        manifest = r.work / ".integrity.json"
        manifest.write_text(json.dumps({k: v for k, v in json.loads(manifest.read_text()).items()
                                        if not k.startswith(".points") and k.split("/")[1:2] not in ([n] for n in NAMES)}))
        INTEGRITY.write(r.work, ".review-seals.json", json.dumps({f"{n}/{key_of(REL)}": json.loads(seal) for n in former}))
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        (line,) = [l for l in res.stdout.splitlines() if l.startswith("✗")]
        self.assertIn(f"{REL} review pending", line)
        for name in NAMES:
            self.assertIn(f"test-reviewer-{name}: no review", line)
        self.assertIn("run test-reviewer-promises and test-reviewer-tests on the whole file, both together", line)
        self.assertEqual(r.hook("stop").returncode, 2)
        for name in NAMES:
            r.review(REL, name)
        self.assertEqual(r.check().returncode, 0)

    def test_none_of_them_can_write_a_review(self):
        r = repo()
        for name in ("haiku", "sonnet", "opus"):
            self.assertEqual(r.review(REL, name), "deny", name)


class ReviewerStillRunning(unittest.TestCase):
    """B1: Claude can end its turn to wait for a reviewer in the background, and only while one runs."""

    def test_stop_waits_then_holds(self):
        env = {"INTENT_MAX_BLOCKS": "1"}   # one restart counted by mistake would hand back instead of holding
        running = {"background_tasks": [{"id": "a1", "type": "subagent", "status": "running"}]}
        for reviews, said in (((("promises", "ACCEPT"),), "review pending"), ((("tests", "REJECT"),), "rejected by"),
                              ((), "review pending")):
            with self.subTest(reviews=reviews):
                r = repo(*reviews)
                for _ in range(3):
                    self.assertEqual(r.hook("stop", running, env=env).returncode, 0)
                stop = r.hook("stop", {"background_tasks": []}, env=env)
                self.assertEqual(stop.returncode, 2, stop.stdout + stop.stderr)
                self.assertIn("restart 1/1", stop.stderr)
                self.assertIn(f"{REL} {said}", stop.stderr)


class WithAMutationReport(unittest.TestCase):
    """B1: on a file that claims a critical behaviour with Python code, a review is current only when it was written
    after the mutation report, and while that report is the one there."""

    def test_only_reviews_of_the_report_there_now(self):
        r = Listed()
        r.write_file("calc.py", "def add(a, b):\n    return a + b\n")
        r.write_file(".claude/work/main/INTENT.md", intent_text(behaviours=(B1.replace("B1:", "B1 (critical):"),)))
        r.write_map({REL: {"behaviours": ["B1"], "command": "true", "targets": {"B1": "calc.py::add"}}})
        report = f".claude/work/main/.mutants/{KEY}.json"

        def both(status, said=None):
            self.assertEqual(r.judge(BEHAVIOURS.review_status, REL)[0], status)
            for name in NAMES if said else ():
                self.assertIn(f"test-reviewer-{name}: {said}", r.problems())

        def review():
            for name in NAMES:
                r.round(name, body("ACCEPT"))
        predates = f"review predates the mutation report: run intent.py mutants {REL}, then review again"
        review()
        both("pending", predates)
        r.write_file(report, "{}")
        both("pending", predates)
        review()
        both("accepted")
        r.write_file(report, '{"n": 1}')
        both("pending", predates)
        r.write_file(REL, "# covers B1, edited\n")
        both("pending", predates + " (also: the test file changed)")
        r.write_map({REL: {"behaviours": ["B1"], "command": "true # again", "targets": {"B1": "calc.py::add"}}})
        both("pending", predates + " (also: the test file changed and its behaviours or map entry changed)")
        review()
        both("accepted")
        (r.path / report).unlink()
        both("pending", f"stale, the mutation report is gone (run intent.py mutants {REL}) since the review")


class WhatComesNext(unittest.TestCase):
    """B9: `check` names the reviewer to ask, in the right order, and for what."""

    def line(self, r):
        (line,) = [l for l in r.check().stdout.splitlines() if l.startswith("✗") and REL in l]
        return line[line.index("Next: "):]

    def test_after_a_rejection_and_an_edit(self):
        for rejects, accepts in (NAMES, NAMES[::-1]):
            with self.subTest(rejects=rejects):
                r = repo((accepts, "ACCEPT"), (rejects, "REJECT"))
                again, look = f"send the file back to test-reviewer-{rejects}", f"send it to test-reviewer-{accepts}"
                said = self.line(r)
                self.assertIn(again, said)            # nothing changed yet, or only the code did
                self.assertNotIn(f"test-reviewer-{accepts}", said)
                r.write_file(REL, "# covers B1, edited\n")
                said = self.line(r)
                self.assertLess(said.index(again), said.index(look))
                self.assertIn("to read only the changes", said)
                self.assertNotIn("whole file", said)
                r.review(REL, rejects)
                said = self.line(r)
                self.assertIn(look, said)
                self.assertNotIn(f"test-reviewer-{rejects}", said)

    WHOLE, BACK, CHANGES = "run {} on the whole file", "send the file back to {} (", "send it to {}, which accepted it"

    def test_each_pair_of_states(self):
        """What is asked, in order, for each state of the two reviews; nobody else is named."""
        P, T, both = "test-reviewer-promises", "test-reviewer-tests", "test-reviewer-promises and test-reviewer-tests"
        A, X = "ACCEPT", "REJECT"
        for reviews, edited, after, steps in (
                ((), False, (), [self.WHOLE.format(both)]),
                ((("promises", A),), False, (), [self.WHOLE.format(T)]),
                ((("tests", X),), False, (), [self.WHOLE.format(P), self.BACK.format(T)]),
                ((("promises", A), ("tests", A)), True, (), [self.CHANGES.format(both)]),
                ((("promises", A), ("tests", X)), True, (), [self.BACK.format(T), self.CHANGES.format(P)]),
                ((("promises", A), ("tests", X)), True, (("tests", X),), [self.BACK.format(T), self.CHANGES.format(P)]),
                ((("promises", A), ("tests", X)), True, (("tests", A),), [self.CHANGES.format(P)])):
            with self.subTest(reviews=reviews, edited=edited, after=after):
                r = repo(*reviews)
                if edited:
                    r.write_file(REL, "# covers B1, edited\n")
                for name, verdict in after:
                    r.review(REL, name, verdict)
                said = self.line(r)
                at = [said.find(step) for step in steps]
                self.assertNotIn(-1, at, said)
                self.assertEqual(at, sorted(at), said)
                for form in (self.WHOLE, self.BACK, self.CHANGES):
                    start = form.split("{}")[0]
                    self.assertEqual(said.count(start), sum(step.startswith(start) for step in steps), said)
                self.assertEqual("to read only the changes" in said, any("which accepted" in s for s in steps), said)

    def test_a_version_nobody_knows_is_read_whole(self):
        """The file changed while the reviewer read it: "only the changes" since what?"""
        r = Listed()
        for name in NAMES:
            by = {"agent_type": f"test-reviewer-{name}", "agent_id": name}
            r.start(by)
            r.edit_test(name)
            r.save(name, body("ACCEPT"), by)
        self.assertIn("run test-reviewer-promises and test-reviewer-tests on the whole file", r.problems())
        self.assertNotIn("only the changes", r.problems())

    def test_after_two_rejections(self):
        r = repo(("promises", "REJECT"), ("tests", "REJECT"))
        r.write_file(REL, "# covers B1, edited\n")
        self.assertIn("send the file back to test-reviewer-promises and test-reviewer-tests", self.line(r))

    def test_both_read_the_whole_file_when_a_behaviour_changed(self):
        r = repo(("promises", "ACCEPT"), ("tests", "REJECT"))
        r.write_map({REL: {"behaviours": ["B1"], "command": "true # changed"}})
        self.assertIn("run test-reviewer-promises and test-reviewer-tests on the whole file, both together, "
                      "in the background, and stop none", self.line(r))


if __name__ == "__main__":
    unittest.main()
