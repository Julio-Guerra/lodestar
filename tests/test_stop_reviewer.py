"""The last test reviewer is stopped once two agree: what METHOD.md tells Claude (B1), and what a stopped reviewer
leaves behind for `check` and Stop, when two verdicts match (B2) and when nothing is decided yet (B3), and Stop
while a reviewer still runs, then once it is stopped (B4).
Run: python3 -m unittest -v tests.test_stop_reviewer"""
import sys, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_intent import ROOT   # noqa: E402
from tests.test_behaviour_flow import BRepo   # noqa: E402

REL = "tests/test_behaviours.py"


class Method(unittest.TestCase):
    """B1: the instruction is in the Reviews rule itself, where Claude reads how to run a round."""

    def test_reviews_rule_says_when_to_stop_the_last_reviewer(self):
        lines = (ROOT / "intent-mode" / "METHOD.md").read_text().splitlines()
        rules = [line for line in lines if line.startswith("- **Reviews:**")]
        self.assertEqual(len(rules), 1)
        after = 0   # each clause comes after the one before it
        for needed in ("start `test-reviewer-haiku`, `test-reviewer-sonnet` and `test-reviewer-opus` together, "
                       "in the background",
                       "As soon as two have written the same verdict on the current file, stop the one still running",
                       "when the two differ, let the third finish"):
            self.assertIn(needed, rules[0][after:])
            after = rules[0].index(needed, after) + len(needed)


# Any two reviewers can agree first: (the two, the one that is stopped)
PAIRS = ((("haiku", "sonnet"), "opus"), (("haiku", "opus"), "sonnet"), (("sonnet", "opus"), "haiku"))


def review(r, model, verdict):
    """One sealed review; fails when a hook refuses it, so that no case turns into "no review" unnoticed."""
    assert r.review(REL, model, verdict) != "deny", (model, verdict)


def repo(*reviews, old=None):
    """A task whose only open condition can be the reviews: `old` is a (model, verdict) given on an earlier version
    of the test file, which a stopped reviewer leaves behind; `reviews` are the ones given on the current version."""
    r = BRepo()
    r.write_behaviours()
    r.approve()
    if old:
        review(r, *old)
        r.write_file(REL, (r.path / REL).read_text() + "# edited\n")
    for model, verdict in reviews:
        review(r, model, verdict)
    r.eval_pass()
    return r


class TwoAgree(unittest.TestCase):
    """B2: two matching verdicts decide, whether the third left nothing, left a void review, or finished late."""

    def accepted(self, r):
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertNotIn("review pending", res.stdout)

    def rejected(self, r):
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn(f"{REL} rejected by 2 reviewers", res.stdout)
        self.assertNotIn("review pending", res.stdout)

    def test_no_review_from_the_stopped_one(self):
        self.accepted(repo(("haiku", "ACCEPT"), ("sonnet", "ACCEPT")))
        self.rejected(repo(("haiku", "REJECT"), ("sonnet", "REJECT")))

    def test_two_accepts_with_a_void_then_a_late_reject(self):
        for (one, two), third in PAIRS:
            with self.subTest(stopped=third):
                r = repo((one, "ACCEPT"), (two, "ACCEPT"), old=(third, "REJECT"))
                self.accepted(r)
                review(r, third, "REJECT")   # it finished before it was stopped
                self.accepted(r)

    def test_two_rejects_with_a_void_then_a_late_accept(self):
        for (one, two), third in PAIRS:
            with self.subTest(stopped=third):
                r = repo((one, "REJECT"), (two, "REJECT"), old=(third, "ACCEPT"))
                self.rejected(r)
                review(r, third, "ACCEPT")
                self.rejected(r)


class NothingDecided(unittest.TestCase):
    """B3: one verdict, or two that differ, leave the file pending, and a void review doesn't make up the number."""

    def pending(self, *reviews):
        for old in (None, ("opus", "ACCEPT"), ("opus", "REJECT")):
            with self.subTest(reviews=reviews, old=old):
                r = repo(*reviews, old=old)
                stop = r.hook("stop")   # before check, so that Stop judges the reviews itself
                self.assertEqual(stop.returncode, 2, stop.stdout + stop.stderr)
                self.assertIn(f"{REL} review pending", stop.stderr)
                res = r.check()
                self.assertEqual(res.returncode, 1, res.stdout)
                self.assertIn(f"{REL} review pending", res.stdout)

    def test_one_accept(self):
        self.pending(("haiku", "ACCEPT"))

    def test_one_reject(self):
        self.pending(("haiku", "REJECT"))

    def test_two_that_differ(self):
        self.pending(("haiku", "ACCEPT"), ("sonnet", "REJECT"))


class ReviewerStillRunning(unittest.TestCase):
    """B4: Claude can end its turn to wait for a reviewer in the background, and only while one runs."""

    def test_stop_waits_then_holds_once_the_reviewer_is_stopped(self):
        env = {"INTENT_MAX_BLOCKS": "1"}   # one restart counted by mistake would hand back instead of holding
        running = {"background_tasks": [{"id": "a1", "type": "subagent", "status": "running"}]}
        for reviews in ((("haiku", "ACCEPT"),), (("haiku", "ACCEPT"), ("sonnet", "REJECT"))):
            with self.subTest(reviews=reviews):
                r = repo(*reviews)
                for _ in range(3):
                    self.assertEqual(r.hook("stop", running, env=env).returncode, 0)
                stop = r.hook("stop", {"background_tasks": []}, env=env)
                self.assertEqual(stop.returncode, 2, stop.stdout + stop.stderr)
                self.assertIn("restart 1/1", stop.stderr)
                self.assertIn(f"{REL} review pending", stop.stderr)


if __name__ == "__main__":
    unittest.main()
