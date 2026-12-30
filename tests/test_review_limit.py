"""The end of the rounds: after four reviewed versions `check` says to ask the human one question (B10), who can accept
points or allow more versions in INTENT.md (B11), and only that, or both reviewers, ever gets a file accepted (B1).
Run: python3 -m unittest -v tests.test_review_limit"""
import json, sys, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_behaviour_flow import B1, intent_text, key_of   # noqa: E402
from tests.test_review_lists import Listed, NAMES, body   # noqa: E402
from tests.test_review_saves import BEHAVIOURS, KEY, PROMISES, TESTER, TESTS   # noqa: E402

REJECT = body(blocking=["a gap"])
STOP = "review limit reached"


class Limited(Listed):
    def decide(self, *lines, **kw):
        """The human's decisions, approved in INTENT.md."""
        text = intent_text(**kw)
        if lines:
            text += "\n## Review decisions\n" + "\n".join(lines) + "\n"
        (self.work / "INTENT.md").write_text(text)
        self.approve()

    def rejected(self, versions, first=1, name="tests"):
        """`versions` versions, each rejected with a gap of its own."""
        for n in range(first, first + versions):
            self.edit_test(n)
            self.round(name, body(blocking=[f"gap {n}"]))
        return self

    def status(self, rel=TESTS):
        return self.judge(BEHAVIOURS.review_status, rel)[0]

    def done(self):
        """`check` itself, with an evaluator's PASS for the code as it is."""
        self.eval_pass()
        return self.check()


class FourVersions(unittest.TestCase):
    """B10."""

    def test_the_line_of_check_at_the_fourth_version_only(self):
        r = Limited().rejected(3)
        self.assertNotIn(STOP, r.problems())
        self.assertIn("rejected by test-reviewer-tests", r.problems())
        r.rejected(1, first=4)
        r.round("promises", body(blocking=["a broken promise"]))
        res = r.done()
        self.assertEqual(res.returncode, 1, res.stdout)
        (line,) = [l for l in res.stdout.splitlines() if l.startswith("✗")]
        for said in (f"{TESTS} {STOP} (4 versions reviewed", "Stop the rounds and ask the human ONE question for all the files",
                     "needs-human", "P1: a broken promise", "T1: gap 1", "T2: gap 2", "T3: gap 3", "T4: gap 4",
                     f"`- {TESTS}: accept P1, T1, T2, T3, T4`", f"`- {TESTS}: up to 6 versions`"):
            self.assertIn(said, line)
        self.assertIn("[failing] reviews: 0/1 files accepted", res.stdout)
        self.assertNotIn("First let", line)   # both have judged this version

    def test_the_session_stays_held_until_it_asks(self):
        r = Limited().rejected(4)
        r.eval_pass()
        for _ in range(2):
            stop = r.hook("stop")
            self.assertEqual(stop.returncode, 2)
            self.assertIn(STOP, stop.stderr)
        (r.work / "needs-human").write_text("Which points do you accept?\n")
        self.assertEqual(r.hook("stop").returncode, 0)
        self.assertEqual(r.check().returncode, 1)   # asked, and still not done

    def test_closed_points_are_not_listed(self):
        r = Limited().rejected(3)
        r.edit_test(4)
        r.round("tests", body(points=["T1: closed — fixed", "T2: closed — fixed", "T3: open — still"]))
        self.assertIn("Open points: T3: gap 3", r.problems())
        self.assertNotIn("gap 1", r.problems())

    def test_one_version_reviewed_by_both_counts_once(self):
        r = Limited()
        for n in range(1, 4):
            r.edit_test(n)
            for name in NAMES:
                r.round(name, body(blocking=[f"gap {n}"]))
        self.assertNotIn(STOP, r.problems())
        r.edit_test(1)   # back to a version already counted
        r.round("tests", body(points=["T1: open — again"]))
        self.assertNotIn(STOP, r.problems())
        r.rejected(1, first=4, name="promises")
        self.assertIn(STOP, r.problems())

    def test_a_reviewer_that_has_not_judged_this_version_does_so_first(self):
        r = Limited().rejected(3)
        r.round("promises", body("ACCEPT"))
        r.edit_test(4)
        r.round("tests", body("ACCEPT"))
        self.assertIn(STOP, r.problems())
        self.assertIn("First let test-reviewer-promises judge this version, without another edit", r.problems())
        r.round("promises", body("ACCEPT"))   # nothing is refused at the limit...
        self.assertEqual(r.done().returncode, 0)   # ...and the file is accepted
        r.write_map({TESTS: {"behaviours": ["B1"], "command": "true # again"}})
        r.round("tests", body(blocking=["seen late"]))   # the version that was accepted is no new one
        r.rejected(3, first=5)   # the count starts again
        self.assertNotIn(STOP, r.problems())
        r.rejected(1, first=8)
        self.assertIn(STOP, r.problems())
        r.edit_test(9)   # an edit after the limit, with points still open: ask, don't start another round
        self.assertIn(STOP, r.problems())
        self.assertNotIn("First let", r.problems())

    def test_edited_past_the_limit_with_no_point_left(self):
        """There is nothing to ask the human about: both judge the new version first."""
        r = Limited().rejected(3)
        r.edit_test(4)
        r.round("tests", body("ACCEPT"))
        r.edit_test(5)
        self.assertIn(STOP, r.problems())
        self.assertIn("First let test-reviewer-promises and test-reviewer-tests judge this version", r.problems())

    def test_a_later_version_that_both_accept_is_accepted(self):
        r = Limited().rejected(5)
        self.assertIn("up to 7 versions", r.problems())   # never a number that is already reached
        r.edit_test(6)
        self.assertEqual(r.status(), "pending")
        for name in NAMES:
            self.assertEqual(r.status(), "pending")   # one ACCEPT isn't enough
            r.round(name, body("ACCEPT"))
        self.assertEqual(r.done().returncode, 0)

    def test_what_is_no_new_version(self):
        r = Limited().rejected(3)
        r.start(TESTER)   # a version that changed while its only reviewer read it
        r.edit_test(40)
        r.save("tests", REJECT, TESTER)
        self.assertNotIn(STOP, r.problems())
        r = Limited().rejected(3)
        for n in range(3):   # stale without an edit of the file
            r.write_map({TESTS: {"behaviours": ["B1"], "command": f"true # {n}"}})
            r.round("tests", body(points=["T1: open — again"]))
        self.assertNotIn(STOP, r.problems())
        r.rejected(1, first=4)   # but the versions from before the change still count
        self.assertIn(STOP, r.problems())

    def test_rejecting_the_same_thing_again_counts(self):
        """The fix is only in the code, or the session declines the point: this exchange ends too."""
        again = body(points=["T1: open — not convinced"])
        r = Limited().rejected(1)
        for _ in range(5):   # saves whose start wasn't seen: one run or several, nobody knows
            r.round("tests", again, start=False)
        self.assertNotIn(STOP, r.problems())
        r = Limited().rejected(1)
        for _ in range(2):
            by = r.round("tests", again)
        r.save("tests", again, by)   # saved twice in one run: one round
        self.assertNotIn(STOP, r.problems())
        r.round("promises", REJECT)   # the other reviewer's first word on this version isn't a repeat
        self.assertNotIn(STOP, r.problems())
        r.round("tests", again)
        self.assertIn(STOP, r.problems())
        r.round("tests", body("ACCEPT", points=["T1: closed — convinced"]))
        self.assertEqual(r.counted()["tests"], "ACCEPT")

    def test_every_stuck_file_says_so(self):
        r, rel = Limited(), "tests/test_another.py"
        r.also_map(rel)
        for n in range(4):
            r.edit_test(n)
            r.write_file(rel, f"# covers B1, {n}\n")
            by = r.round("tests", REJECT)
            r.save("tests", REJECT, by, rel)
        self.assertEqual([l.split(" review")[0] for l in r.problems().splitlines()], [rel, TESTS])
        self.assertEqual(r.problems().count(STOP), 2)


class ListsThatCannotBeUsed(unittest.TestCase):
    """B1 and B10: a list changed outside Lodestar, deleted or unreadable never helps, and never buys a round."""

    SPOILS = {"changed": lambda f: f.write_text(f.read_text().replace('"open"', '"closed"')),
              "emptied": lambda f: f.write_text(""), "deleted": lambda f: f.unlink(),
              "a folder": lambda f: (f.unlink(), f.mkdir())}

    def test_check_says_so_and_the_limit_counts_as_reached(self):
        for name, spoil in self.SPOILS.items():
            for whose, other in (("tests", "promises"), ("promises", "tests")):
                with self.subTest(list=name, whose=whose):
                    r = Limited().rejected(1, name=whose)
                    r.round(other, body("ACCEPT"))
                    spoil(r.list_file(whose))
                    res = r.done()
                    self.assertEqual(res.returncode, 1, res.stdout)
                    self.assertRegex(res.stdout, rf"✗ {TESTS} {STOP} \(the list of test-reviewer-{whose} (was|can't)")
                    self.assertEqual(r.hook("stop").returncode, 2)

    def test_it_stays_reached_once_the_list_is_started_again(self):
        r = Limited().rejected(1)
        r.list_file("tests").unlink()
        r.rejected(1, first=2)
        self.assertEqual(r.points("tests"), {"T1": ("open", "gap 2")})
        self.assertIn(STOP, r.problems())
        r.decide(f"- {TESTS}: up to 7 versions")   # the human allows more: the lost list stands for the limit it hid
        self.assertNotIn(STOP, r.problems())
        r.rejected(2, first=3)
        self.assertIn(STOP, r.problems())
        r.edit_test(9)
        for name in NAMES:
            r.round(name, body("ACCEPT"))
        self.assertEqual(r.done().returncode, 0)
        r.rejected(1, first=10)   # accepted since: the loss is forgotten
        self.assertNotIn(STOP, r.problems())

    def test_a_list_lost_under_a_higher_limit_hides_that_limit(self):
        r = Limited()
        r.decide(f"- {TESTS}: up to 6 versions")
        r.rejected(1)
        self.assertNotIn(STOP, r.problems())
        r.list_file("tests").unlink()
        r.rejected(1, first=2)
        self.assertIn(STOP, r.problems())

    def test_it_never_turns_a_rejection_into_an_acceptance(self):
        """Every open point was accepted by the human, then the list can't be read: the REJECT is a REJECT again."""
        for name, spoil in self.SPOILS.items():
            with self.subTest(list=name):
                r = Limited().rejected(1)
                r.round("tests", body(points=["T1: open — again"], blocking=["another"]))
                r.round("promises", body("ACCEPT"))
                r.decide(f"- {TESTS}: accept T1, T2")
                self.assertEqual(r.status(), "accepted")
                spoil(r.list_file("tests"))
                self.assertEqual(r.status(), "rejected")
                self.assertEqual(r.done().returncode, 1)

    def test_a_vouched_for_list_that_says_nothing_never_accepts(self):
        """Even one that Lodestar's manifest vouches for: no open point isn't "every open point accepted"."""
        for text in ("[]", "{}", "{not json", json.dumps({"points": [], "rounds": [], "next": 1}),
                     json.dumps({"points": [], "rounds": [{"at": 1}], "next": 1}),
                     json.dumps({"points": [], "rounds": [{"at": 1, "lost": 0}], "next": 1})):
            with self.subTest(text=text):
                r = Limited().rejected(1)
                r.round("promises", body("ACCEPT"))
                r.decide(f"- {TESTS}: accept T1")
                r.list_file("tests").write_text(text)
                BEHAVIOURS.integrity.record(r.work, f".points/tests/{KEY}.json")
                self.assertEqual(r.status(), "rejected")

    def test_two_accepts_need_no_list_and_check_still_says_so(self):
        r = Limited()
        for name in NAMES:
            r.round(name, body("ACCEPT"))
        r.list_file("tests").write_text("{}")
        res = r.done()
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertIn(f"• {TESTS}: the list of test-reviewer-tests was changed outside Lodestar", res.stdout)


class TheHumanDecides(unittest.TestCase):
    """B11."""

    def test_accepted_points_are_closed_and_no_review_goes_stale(self):
        r = Limited()
        r.round("tests", body(blocking=["one", "two"]))
        r.round("promises", body(blocking=["three"]))
        for lines, status in (((f"- {TESTS}: accept T1, P1",), "rejected"), ((f"- {TESTS}: accept T1, T2",), "rejected"),
                              ((f"- tests/other.py: accept P1, T1, T2",), "rejected"),
                              ((f"- {TESTS}: accept T1, T2 and P1",), "accepted"),
                              ((f"- `{TESTS}`: accept P1 (known gap)", f"- {TESTS}: accept T1, T2; up to 5 versions"), "accepted"),
                              ((), "rejected")):
            with self.subTest(lines=lines):
                r.decide(*lines)
                self.assertEqual(r.status(), status)
                self.assertEqual(r.counted(), {"promises": "REJECT", "tests": "REJECT"})
                self.assertEqual(r.done().returncode, 0 if status == "accepted" else 1)

    def test_not_before_the_human_approves(self):
        r = Limited().rejected(1)
        r.round("promises", body("ACCEPT"))
        text = intent_text() + f"\n## Review decisions\n- {TESTS}: accept T1\n"
        (r.work / "INTENT.md").write_text(text)
        res = r.check()
        self.assertEqual(res.returncode, 1)
        self.assertIn("changed without approval", res.stdout)
        self.assertNotIn("files accepted", res.stdout)   # no review is judged on an intent that isn't approved
        self.assertEqual(r.hook("stop").returncode, 2)
        self.assertEqual(r.hook("stop").returncode, 2)   # and the session stays held
        r.round("promises", body("ACCEPT"))
        self.assertIn(f"review round for {TESTS}: rejected", r.said)   # what the human is told of the round
        r.approve()
        r.round("promises", body("ACCEPT"))
        self.assertIn(f"review round for {TESTS}: accepted", r.said)
        self.assertEqual(r.done().returncode, 0)

    def test_the_decision_covers_only_the_points_it_names(self):
        r = Limited().rejected(1)
        r.round("promises", body("ACCEPT"))
        r.decide(f"- {TESTS}: accept T1, T2, T3")   # T2 and T3 don't exist yet: they are never given to a new point
        self.assertEqual(r.status(), "accepted")
        r.edit_test(2)
        r.round("tests", body(points=["T1: open — still"], blocking=["a new gap"]))
        self.assertEqual(r.points("tests"), {"T1": ("open", "gap 1"), "T4": ("open", "a new gap")})
        r.round("promises", body("ACCEPT"))
        self.assertEqual(r.status(), "rejected")
        r.edit_test(3)
        r.round("tests", body(points=["T1: open — still", "T4: closed — fixed"]))   # an accepted point stays accepted
        r.round("promises", body("ACCEPT"))
        self.assertEqual(r.status(), "accepted")

    def test_a_version_the_reviewer_has_not_judged_is_not_covered(self):
        """Every open point is accepted, then the file is edited: nobody knows what that reviewer says of it now."""
        for rejects, accepts, point in (("tests", "promises", "T1"), ("promises", "tests", "P1")):
            with self.subTest(rejects=rejects):
                r = Limited().rejected(1, name=rejects)
                r.round(accepts, body("ACCEPT"))
                r.decide(f"- {TESTS}: accept {point}")
                self.assertEqual(r.status(), "accepted")
                r.edit_test(2)
                r.round(accepts, body("ACCEPT"))
                self.assertEqual(r.status(), "pending")
                self.assertEqual(r.done().returncode, 1)
        decision = f"- {TESTS}: accept T1"
        for what, change in {   # the same file, but what it is judged against changes
                "the map entry": lambda r: r.write_map({TESTS: {"behaviours": ["B1"], "command": "true # again"}}),
                "a behaviour": lambda r: r.decide(decision, behaviours=(B1 + " at once",)),
                "the mutation report": lambda r: r.write_file(f".claude/work/main/.mutants/{KEY}.json", "{}")}.items():
            with self.subTest(changed=what):
                r = Limited().rejected(1)
                r.round("promises", body("ACCEPT"))
                r.decide(decision)
                self.assertEqual(r.status(), "accepted")
                change(r)
                r.round("promises", body("ACCEPT"))
                self.assertEqual(r.status(), "pending")
                self.assertEqual(r.done().returncode, 1)

    def test_the_question_leaves_out_what_was_accepted(self):
        r = Limited().rejected(1)
        r.decide(f"- {TESTS}: accept T1")
        r.rejected(3, first=2)
        line = r.done().stdout
        self.assertIn(STOP, line)
        self.assertIn("accept T2, T3, T4`", line)
        self.assertIn("T2: gap 2", line)
        self.assertNotIn("gap 1", line)

    def test_a_rejection_that_says_nothing_readable_is_not_covered(self):
        r = Limited().rejected(1)
        r.round("promises", body("ACCEPT"))
        r.decide(f"- {TESTS}: accept T1")
        r.round("tests", "VERDICT: REJECT\nI don't like it.\n")
        self.assertEqual(r.status(), "rejected")

    def test_a_number_replaces_four_for_that_file_only(self):
        r, rel = Limited(), "tests/test_another.py"
        r.also_map(rel)
        r.decide(f"- {TESTS}: up to 6 versions")
        for n in range(5):
            r.edit_test(n)
            r.write_file(rel, f"# covers B1, {n}\n")
            by = r.round("tests", REJECT)
            r.save("tests", REJECT, by, rel)
        lines = {l.split(" ")[0]: l for l in r.problems().splitlines()}
        self.assertIn(STOP, lines[rel])
        self.assertNotIn(STOP, lines[TESTS])
        r.rejected(1, first=6)
        self.assertIn(f"{TESTS} {STOP} (6 versions reviewed without acceptance, the limit being 6)", r.problems())
        r.decide(f"- {TESTS}: up to 2 versions")   # a lower one too
        self.assertIn("the limit being 2", r.problems())

    def test_a_decision_that_cannot_be_read_blocks_and_says_so(self):
        for line in (f"- {TESTS}: accept the gaps", f"- {TESTS}: don't accept T1", f"- {TESTS}: accept T1 T2",
                     f"- {TESTS}: up to six versions", f"- {TESTS}: accept T1; whatever", f"- {TESTS} accept T1",
                     f"- {TESTS}: up to 0 versions", f"- {TESTS}: accept T1, unless T2 is open"):
            with self.subTest(line=line):
                r = Limited().rejected(1)
                r.round("promises", body("ACCEPT"))
                r.decide(line)
                self.assertEqual(r.status(), "rejected")
                res = r.done()
                self.assertEqual(res.returncode, 1)
                self.assertIn("a review decision can't be read", res.stdout)

    def test_accepting_ends_the_count_at_that_version(self):
        r = Limited().rejected(4)
        r.round("promises", body("ACCEPT"))
        r.decide(f"- {TESTS}: accept T1, T2, T3, T4")
        self.assertEqual(r.done().returncode, 0)
        r.rejected(3, first=5)
        self.assertNotIn(STOP, r.problems())


class PointsLeftBehind(unittest.TestCase):
    """A renamed or split file starts new lists: `check` names the open points of the old one, for the evaluator."""

    def test_named_without_failing(self):
        r, rel = Limited().rejected(1), "tests/test_renamed.py"
        (r.path / TESTS).rename(r.path / rel)
        r.write_map({rel: {"behaviours": ["B1"], "command": "true"}})
        for name, by in NAMES.items():
            r.start(by)
            r.save(name, body("ACCEPT"), by, rel)
        res = r.done()
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertRegex(res.stdout, rf"• open review points left on {TESTS}.*\(the evaluator must judge them\): T1 ")
        r.decide(f"- {TESTS}: accept T1")
        self.assertNotIn("left on", r.check().stdout)


if __name__ == "__main__":
    unittest.main()
