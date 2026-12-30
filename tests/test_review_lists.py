"""Each test reviewer's list of points: built from its sealed reviews, a point never lost (B3), closed or opened again
only by its own reviewer (B4), given back to it when it starts (B5), and the notes, which block nothing (B7).
Run: python3 -m unittest -v tests.test_review_lists"""
import json, os, sys, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_behaviour_flow import B1, intent_text, key_of   # noqa: E402
from tests.test_review_saves import BEHAVIOURS, KEY, PROMISES, REVIEWS, TESTER, TESTS, Reviewed, heredoc, reviewer   # noqa: E402

NAMES = {"promises": PROMISES, "tests": TESTER}


def body(verdict="REJECT", blocking=(), points=(), notes=(), findings=None, uncovered=()):
    """A review in the format of the reviewers' instructions."""
    def items(lines, mark="- "):
        return "\n".join(mark + line for line in lines) or "None."
    text = f"VERDICT: {verdict}\n- B1: covered — a test checks it\n" + "".join(f"- {u}\n" for u in uncovered)
    text += f"## Points\n{items(points)}\n## Blocking\n{items(blocking, '1. ')}\n## Notes\n{items(notes)}\n"
    if findings is not None:
        text += f"## Findings\n{items(findings)}\n"
    return text + "## Mutants\nNone.\n"


class Listed(Reviewed):
    """A task and its reviewers' lists. `round` is one run of a reviewer: its start, then its save."""
    runs = 0

    def round(self, name, text, rel=TESTS, start=True):
        self.runs += 1
        by = reviewer(name, f"{name}-{self.runs}")
        if start:
            self.start(by)
        self.save(name, text, by, rel)
        return by

    def save(self, name, text, by, rel=TESTS):
        assert self.write(f"{name}/{key_of(rel)}.md", text, by) is None
        return by

    def edit_test(self, n):
        self.write_file(TESTS, f"# covers B1, version {n}\n")

    def list_file(self, name, rel=TESTS):
        return self.work / ".points" / name / f"{key_of(rel)}.json"

    def points(self, name, rel=TESTS):
        """{id: (status, text)} as the list file shows them to the reviewer."""
        return {p["id"]: (p["status"], p["text"]) for p in json.loads(self.list_file(name, rel).read_text())["points"]}

    def reason(self, name, pid):
        return next(p["reason"] for p in json.loads(self.list_file(name).read_text())["points"] if p["id"] == pid)

    def told(self, by):
        """What Lodestar gives this agent when it starts."""
        out = self.runs_well(self.hook("subagent-start", dict(by, hook_event_name="SubagentStart"))).stdout
        return json.loads(out)["hookSpecificOutput"]["additionalContext"]


class PointsAreKept(unittest.TestCase):
    """B3."""

    def test_each_blocking_point_gets_an_id_and_is_open(self):
        for name, letter in (("promises", "P"), ("tests", "T")):
            r = Listed()
            r.round(name, body(blocking=["the sum is wrong", "the sign is lost"]))
            self.assertEqual(r.points(name), {f"{letter}1": ("open", "the sum is wrong"),
                                              f"{letter}2": ("open", "the sign is lost")})
            self.assertFalse(r.list_file({"promises": "tests", "tests": "promises"}[name]).exists())

    def test_a_point_on_several_lines_is_one_point(self):
        text = body().replace("## Blocking\nNone.", """## Blocking

1. B1, "their sum": a version that subtracts
   passes:
   - see test_a, line 3

   ```
   ## Notes
   - not an item
   ```
2) the second one

A paragraph of its own.""")
        r = Listed()
        r.round("tests", text)
        self.assertEqual([t for _, t in r.points("tests").values()],
                         ['B1, "their sum": a version that subtracts passes: - see test_a, line 3 ``` ## Notes - not an item '
                          '```', "the second one", "A paragraph of its own."])

    def test_a_point_that_starts_like_nothing(self):
        said = ["Nothing checks the sum", "None of B1 is tested", "N/A is returned for 0", "None (B1's sum is never checked)"]
        r = Listed()
        r.round("tests", body(blocking=said + ["other"]))
        self.assertEqual(list(r.points("tests").values()), [("open", t) for t in said + ["other"]])
        for text in ("None.", "none", "**None.**", "Nothing.", "Nothing to report.", "None. (nothing blocks)", "- None", "n/a"):
            with self.subTest(text=text):
                r = Listed()
                r.round("tests", body("ACCEPT").replace("## Blocking\nNone.", f"## Blocking\n{text}"))
                self.assertEqual(r.points("tests"), {})
                self.assertFalse((r.work / "review-notes.md").exists())

    def test_a_point_under_a_heading_of_its_own(self):
        for text, points in (
                ("### The sum\nit subtracts\n\n- where: test_a\n### Notes on the sign\nit is lost\n",
                 ["The sum it subtracts - where: test_a", "Notes on the sign it is lost"]),
                ("1. first\n\n### Second\nmore", ["first", "Second more"])):
            with self.subTest(text=text):
                r = Listed()
                r.round("tests", body(notes=["a remark"]).replace("## Blocking\nNone.", "## Blocking\n" + text))
                self.assertEqual([t for _, t in r.points("tests").values()], points)
                self.assertIn("(tests): a remark", (r.work / "review-notes.md").read_text())
        for up, down in (("## ", "# "), ("## ", "### ")):   # the sections at another level, or under a title
            r = Listed()
            r.round("tests", body(blocking=["one"], notes=["a remark"]).replace(up, down).replace("- B1", "# Review\n- B1", 1))
            self.assertEqual(r.points("tests"), {"T1": ("open", "one")})

    def test_even_if_the_file_changed_while_it_was_read(self):
        r = Listed()
        r.start(PROMISES)
        r.edit_test(2)
        r.save("promises", body(blocking=["the sum is wrong"], notes=["a remark"]), PROMISES)
        self.assertIn(f"- {TESTS} (promises): a remark", (r.work / "review-notes.md").read_text())   # its notes too
        self.assertEqual(r.counted(), {})   # the review is stale...
        self.assertEqual(r.points("promises"), {"P1": ("open", "the sum is wrong")})   # ...and its point is kept

    def test_whatever_way_it_was_saved(self):
        r = Listed()
        r.start(PROMISES)
        text = body(blocking=["through the shell"])
        r.shell(f"mkdir -p {REVIEWS}/promises; " + heredoc(f"{REVIEWS}/promises/{KEY}.md", text), PROMISES)
        self.assertEqual(r.points("promises"), {"P1": ("open", "through the shell")})
        r = Listed()
        r.start(PROMISES)
        self.assertIsNone(r.write(f"opus-promises/{KEY}.md", body(blocking=["in a stray folder"]), PROMISES))
        self.assertEqual(r.points("promises"), {"P1": ("open", "in a stray folder")})

    def test_a_later_round_adds_to_the_list_and_never_reuses_an_id(self):
        r = Listed()
        r.round("tests", body(blocking=["one"]))
        r.edit_test(2)
        r.round("tests", body(points=["T1: closed — fixed"], blocking=["two", "one"]))   # `one` is raised again
        self.assertEqual(r.points("tests"), {"T1": ("open", "one"), "T2": ("open", "two")})

    def test_an_id_that_a_decision_names_is_never_given(self):
        """The human accepted a point, perhaps of a list lost since: a new point mustn't come out accepted already."""
        r = Listed()
        (r.work / "INTENT.md").write_text(intent_text(extra=f"\n## Review decisions\n- {TESTS}: accept T1, T4 and P7\n"))
        r.round("tests", body(blocking=["one", "two"]))
        self.assertEqual(list(r.points("tests")), ["T5", "T6"])
        r.round("promises", body(blocking=["one"]))
        self.assertEqual(list(r.points("promises")), ["P8"])

    def test_rounds_stay_in_order_when_the_clock_goes_back(self):
        points = BEHAVIOURS.points
        review = points.parse_review(body(blocking=["one"]), "REJECT")
        judged = {"file": "f", "req": "r", "mutants": None}
        rounds, following = points.new_round([], 1, review, judged, True, "run 1", "tests", (), "x")
        with mock.patch.object(points.time, "time_ns", return_value=5):
            rounds, _ = points.new_round(rounds, following, review, judged, True, "run 2", "tests", (), "x")
        self.assertEqual(rounds[1]["at"], rounds[0]["at"] + 1)

    def test_the_last_save_of_a_run_replaces_its_own_points_only(self):
        r = Listed()
        r.round("tests", body(blocking=["from an earlier round"]))
        r.edit_test(2)
        by = r.round("tests", body(points=["T1: closed — fixed"], blocking=["a draft", "kept as it is"]))
        r.save("tests", body(blocking=["kept as it is", "the final wording"]), by)
        self.assertEqual(r.points("tests"), {"T1": ("open", "from an earlier round"),   # its closing was withdrawn too
                                             "T3": ("open", "kept as it is"), "T4": ("open", "the final wording")})
        r.save("tests", body(points=["T4: open — still there"]), by)   # named by its id only: it is not lost
        self.assertEqual(r.points("tests"), {"T1": ("open", "from an earlier round"), "T4": ("open", "the final wording")})
        r.start(by)   # resumed: another round, so nothing is replaced
        r.save("tests", body(blocking=["a new one"]), by)
        self.assertEqual(set(r.points("tests")), {"T1", "T4", "T5"})

    def test_a_save_whose_start_was_not_seen_replaces_nothing(self):
        r = Listed()
        by = r.round("tests", body(blocking=["one"]), start=False)
        r.save("tests", body(blocking=["two"]), by)
        self.assertEqual(r.points("tests"), {"T1": ("open", "one"), "T2": ("open", "two")})

    def test_a_rejection_with_no_blocking_point(self):
        r = Listed()
        r.round("tests", body(findings=["a finding", "another"], uncovered=["B1: not covered — no test"]))
        self.assertEqual([p for p in r.points("tests").values()],
                         [("open", "a finding"), ("open", "another"), ("open", "B1: not covered — no test")])
        for text in ("VERDICT: REJECT\n", body(), body(points=["T9: open — no such point"])):
            with self.subTest(text=text):
                r = Listed()
                r.round("tests", text)
                self.assertEqual(r.counted(), {"tests": "REJECT"})   # it still counts
                ((status, said),) = r.points("tests").values()
                self.assertEqual(status, "open")
                self.assertIn(f"reviews/tests/{KEY}.md", said)

    def test_a_repeat_rejection_with_no_blocking_point(self):
        """It gives statuses, but its reason is in a finding or a "not covered" line: that is a point all the same."""
        for more, point in ((dict(findings=["a finding"]), "a finding"),
                            (dict(uncovered=["B1: not covered — no test"]), "B1: not covered — no test")):
            with self.subTest(point=point):
                r = Listed()
                r.round("tests", body(blocking=["one", "two"]))
                r.edit_test(2)
                r.round("tests", body(points=["T1: closed — fixed"], **more))
                self.assertEqual(r.points("tests"), {"T1": ("closed", "one"), "T2": ("open", "two"), "T3": ("open", point)})

    def test_long_points_are_kept_whole(self):
        said = [f"point {n}: " + "a long explanation " * 40 + "end" for n in range(5)]
        r = Listed()
        r.round("tests", body(blocking=said))
        self.assertEqual([t for _, t in r.points("tests").values()], said)
        reason = "a long reason " * 40 + "end"
        r.round("tests", body(points=[f"T1: closed — {reason}"]))
        self.assertEqual(r.reason("tests", "T1"), reason)

    def test_the_same_gap_in_both_lists(self):
        r = Listed()
        for name in NAMES:
            r.round(name, body(blocking=["the same gap"]))
        r.edit_test(2)
        r.round("tests", body("ACCEPT", points=["T1: closed — fixed"]))
        self.assertEqual(r.points("tests")["T1"][0], "closed")
        self.assertEqual(r.points("promises")["P1"][0], "open")   # each reviewer closes its own

    def test_a_list_that_cannot_be_written_leaves_the_review_unsealed(self):
        r = Listed()
        (r.work / ".points").write_text("not a folder")
        r.start(PROMISES)
        r.save("promises", body("ACCEPT"), PROMISES)
        self.assertEqual(r.counted(), {})
        self.assertIn("review not sealed: ", r.logged())


class PointsAreClosed(unittest.TestCase):
    """B4."""

    def two_open(self):
        r = Listed()
        r.round("tests", body(blocking=["one", "two"]))
        r.edit_test(2)
        return r

    def test_closed_then_open_again_with_the_reason(self):
        r = self.two_open()
        r.round("tests", body(points=["T1: closed — a test checks it now"]))
        self.assertEqual(r.points("tests"), {"T1": ("closed", "one"), "T2": ("open", "two")})   # T2 isn't mentioned
        self.assertEqual(r.reason("tests", "T1"), "a test checks it now")
        r.edit_test(3)
        r.round("tests", body(blocking=["three"]))   # neither is mentioned: each keeps its status, and its reason
        self.assertEqual(r.points("tests"), {"T1": ("closed", "one"), "T2": ("open", "two"), "T3": ("open", "three")})
        self.assertEqual(r.reason("tests", "T1"), "a test checks it now")
        r.edit_test(4)
        r.round("tests", body(points=["T1: open — the test is gone", "T2: closed: fixed", "T3: closed"]))
        self.assertEqual(r.points("tests"), {"T1": ("open", "one"), "T2": ("closed", "two"), "T3": ("closed", "three")})
        self.assertEqual(r.reason("tests", "T1"), "the test is gone")

    def test_each_way_of_writing_a_status(self):
        for line, status in (("T1: closed — why", "closed"), ("**T1**: closed", "closed"), ("`T1` — closed. Why", "closed"),
                             ("t1: Closed", "closed"), ("T1: still open — why", "open"), ("T1: not closed yet", "open"),
                             ("T1: maybe", "open"), ("T1: closed — a\n- T1: open — b", "open"),
                             ("T1: open — a\n- T1: closed — b", "open"), ("T10: closed", "open")):
            with self.subTest(line=line):
                r = self.two_open()
                r.round("tests", body(points=[line]))
                self.assertEqual(r.points("tests")["T1"][0], status)
        for line, status in (("T1: open — why", "open"), ("**T1**: still open", "open"), ("T1 — reopened", "open"),
                             ("t1: Open", "open"), ("T1: not closed — broken", "open"), ("T1: not open", "closed"), ("T10: open", "closed")):
            with self.subTest(line=line, start="closed"):
                r = self.two_open()
                r.round("tests", body(points=["T1: closed — fixed"]))
                r.edit_test(3)
                r.round("tests", body(points=[line]))
                self.assertEqual(r.points("tests")["T1"][0], status)

    def test_a_review_of_an_outdated_version_adds_but_closes_nothing(self):
        r = self.two_open()
        r.start(TESTER)
        r.edit_test(3)
        r.save("tests", body(points=["T1: closed — fixed"], blocking=["three"]), TESTER)
        self.assertEqual(r.points("tests"), {"T1": ("open", "one"), "T2": ("open", "two"), "T3": ("open", "three")})
        r.start(TESTER)
        r.edit_test(4)
        r.save("tests", body("ACCEPT", points=["T1: closed — fixed"]), TESTER)
        self.assertEqual({s for s, _ in r.points("tests").values()}, {"open"})
        r.start(TESTER)
        r.edit_test(5)
        r.save("tests", body("ACCEPT", blocking=["one", "four"]), TESTER)   # nor by repeating it under an ACCEPT
        self.assertEqual(r.points("tests"), {"T1": ("open", "one"), "T2": ("open", "two"), "T3": ("open", "three"),
                                             "T4": ("note", "four")})
        for what, change in {   # the file is the same, but not what it is judged against
                "a behaviour": lambda r: (r.work / "INTENT.md").write_text(intent_text(behaviours=(B1 + " now",))),
                "the map entry": lambda r: r.write_map({TESTS: {"behaviours": ["B1"], "command": "true # again"}}),
                "the report": lambda r: r.write_file(f".claude/work/main/.mutants/{KEY}.json", "{}")}.items():
            with self.subTest(changed=what):
                r = self.two_open()
                r.start(TESTER)
                change(r)
                r.save("tests", body(points=["T1: closed — fixed"], blocking=["three"]), TESTER)
                self.assertEqual({s for s, _ in r.points("tests").values()}, {"open"})

    def test_a_review_without_the_mutation_report_closes_nothing(self):
        """On a critical behaviour with Python code, such a review doesn't count: the reviewer saw no survivor."""
        r = Listed()
        r.write_file("calc.py", "def add(a, b):\n    return a + b\n")
        (r.work / "INTENT.md").write_text(intent_text(behaviours=(B1.replace("B1:", "B1 (critical):"),)))
        r.write_map({TESTS: {"behaviours": ["B1"], "command": "true", "targets": {"B1": "calc.py::add"}}})
        r.round("tests", body(blocking=["one"]))
        r.round("tests", body("ACCEPT", points=["T1: closed — fixed"]))
        self.assertEqual(r.points("tests"), {"T1": ("open", "one")})
        r.write_file(f".claude/work/main/.mutants/{KEY}.json", "{}")
        r.round("tests", body("ACCEPT", points=["T1: closed — fixed"]))
        self.assertEqual(r.points("tests"), {"T1": ("closed", "one")})

    def test_the_other_reviewer_closes_nothing(self):
        r = self.two_open()
        r.round("promises", body("ACCEPT", points=["T1: closed — fixed", "T2: closed — fixed"]))
        self.assertEqual({s for s, _ in r.points("tests").values()}, {"open"})

    def test_what_an_accept_leaves_open_or_carries_becomes_a_note(self):
        r = self.two_open()
        r.round("tests", body("ACCEPT", points=["T1: closed — fixed"], blocking=["three"]))
        self.assertEqual(r.points("tests"), {"T1": ("closed", "one"), "T2": ("note", "two"), "T3": ("note", "three")})
        notes = (r.work / "review-notes.md").read_text().splitlines()
        self.assertEqual([l for l in notes if l.startswith("- ")],
                         [f"- {TESTS} (tests): T2, not blocking: two", f"- {TESTS} (tests): T3, not blocking: three"])
        r.edit_test(3)
        r.round("tests", body(points=["T2: open — it blocks after all"]))   # a later review raises it
        self.assertEqual(r.points("tests")["T2"][0], "open")
        self.assertEqual(r.points("tests")["T3"][0], "note")
        r.edit_test(4)
        r.round("tests", body(blocking=["three"]))   # raised by its text, too
        self.assertEqual(r.points("tests"), {"T1": ("closed", "one"), "T2": ("open", "two"), "T3": ("open", "three")})


class ListsAreGiven(unittest.TestCase):
    """B5."""

    def test_nothing_the_first_time_nor_to_anybody_else(self):
        r = Listed()
        self.assertNotIn("Your lists", r.told(PROMISES))
        self.assertNotIn(".points", r.told(PROMISES))
        r.round("promises", body(blocking=["one"]))
        for by in (TESTER, {"agent_type": "lodestar:intent-evaluator", "agent_id": "e1"}):
            self.assertNotIn(".points", r.told(by))

    def test_its_own_list_and_the_version_it_last_judged(self):
        for name, other in (("promises", "tests"), ("tests", "promises")):
            r = Listed()
            for version in (1, 2, 3):   # the copy follows the version judged last
                r.edit_test(version)
                by = r.round(name, body(blocking=[f"point {version}"]))
                r.round(other, body("ACCEPT"))
                r.edit_test("not judged yet")
                for agent in (by, reviewer(name, "a-new-one")):   # resumed, or started again
                    with self.subTest(name=name, version=version, agent=agent["agent_id"]):
                        said = r.told(agent)
                        self.assertIn("check its list first", said)
                        (line,) = [l for l in said.splitlines() if l.startswith(f"- {TESTS}: ")]
                        self.assertIn(f".claude/work/main/.points/{name}/{KEY}.json ({version} open)", line)
                        copy = f".claude/work/main/.points/{name}/{KEY}.last"
                        self.assertIn(copy, line)
                        self.assertEqual((r.path / copy).read_text(), f"# covers B1, version {version}\n")
                        self.assertNotIn(f".points/{other}", said)
                        self.assertNotIn("whole file", line)

    def test_the_version_it_accepted(self):
        """The last look reads what changed since the ACCEPT."""
        r = Listed()
        for version, verdict in ((1, "REJECT"), (2, "ACCEPT")):
            r.edit_test(version)
            r.round("promises", body(verdict))
        r.edit_test(3)
        copy = f".claude/work/main/.points/promises/{KEY}.last"
        self.assertIn(copy, r.told(PROMISES))
        self.assertEqual((r.path / copy).read_text(), "# covers B1, version 2\n")

    def test_each_file_it_has_a_list_for(self):
        r, entry = Listed(), {"behaviours": ["B1"], "command": "true"}
        rels = {"tests/test_a.py": 0, "tests/test_b.py": 1, "tests/test_c.py": 0, "tests/test_never_reviewed.py": None}
        r.write_map({rel: entry for rel in rels})
        for rel, points in rels.items():
            r.write_file(rel, f"# covers B1, {rel}\n")
        by = reviewer("tests", "t9")
        r.start(by)
        for rel, points in rels.items():
            if points is not None:
                r.save("tests", body(blocking=["one"]) if points else body("ACCEPT"), by, rel)
        said = r.told(TESTER)
        lines = [l for l in said.splitlines() if l.startswith("- tests/")]
        self.assertEqual([l.split(":")[0] for l in lines], ["- tests/test_b.py", "- tests/test_a.py", "- tests/test_c.py"])
        for line in lines:
            rel = line[2:].split(":")[0]
            self.assertIn(f".points/tests/{key_of(rel)}.json ({rels[rel]} open)", line)
            self.assertEqual((r.work / ".points" / "tests" / f"{key_of(rel)}.last").read_text(), f"# covers B1, {rel}\n")
            self.assertIn(f".points/tests/{key_of(rel)}.last", line)
        self.assertNotIn("more: one list per file", said)

    def test_the_version_stays_the_last_one_known(self):
        """The file changed while it was read: nobody knows which version was judged, so the copy isn't replaced."""
        r = Listed()
        r.edit_test(1)
        r.round("promises", body(blocking=["one"]))
        r.edit_test(2)
        r.start(PROMISES)
        r.edit_test(3)
        r.save("promises", body(blocking=["two"]), PROMISES)
        self.assertEqual((r.work / ".points" / "promises" / f"{KEY}.last").read_text(), "# covers B1, version 1\n")

    def test_the_whole_file_again_when_what_it_is_judged_against_changed(self):
        changes = {"behaviour": lambda r: (r.work / "INTENT.md").write_text(intent_text(behaviours=(B1 + " now",))),
                   "map": lambda r: r.write_map({TESTS: {"behaviours": ["B1"], "command": "true # again"}}),
                   "report": lambda r: r.write_file(f".claude/work/main/.mutants/{KEY}.json", "{}"),
                   "copy": lambda r: (r.work / ".points" / "promises" / f"{KEY}.last").write_text("changed")}
        for name, change in changes.items():
            with self.subTest(changed=name):
                r = Listed()
                r.round("promises", body(blocking=["one"]))
                change(r)
                why = "not kept, so read the whole file" if name == "copy" else "changed since, so read the whole file"
                self.assertRegex(r.told(PROMISES), rf"(?m)^- {TESTS}: .*\(1 open\).*{why}")

    def test_a_list_that_cannot_be_used_is_not_given(self):
        r = Listed()
        r.round("promises", body(blocking=["one"]))
        r.list_file("promises").write_text("{}")
        (line,) = [l for l in r.told(PROMISES).splitlines() if l.startswith(f"- {TESTS}: ")]
        self.assertIn("work without it", line)
        self.assertIn("whole file", line)
        self.assertNotIn(".json", line)

    def test_what_the_human_accepted_is_said(self):
        r = Listed()
        r.round("promises", body(blocking=["one", "two"]))
        (r.work / "INTENT.md").write_text(intent_text(extra=f"\n## Review decisions\n- {TESTS}: accept P2\n"))
        self.assertIn("(2 open)", r.told(PROMISES))   # not before the human approves it
        self.assertNotIn("accepted", r.told(PROMISES))
        r.approve()
        said = r.told(PROMISES)
        self.assertIn("(1 open)", said)
        self.assertIn("the human accepted P2: don't raise that gap again", said)

    def test_more_lists_than_fit(self):
        """The files with open points first, then the folder that holds the others, within what a hook may print."""
        r = Listed()
        entry = {"behaviours": ["B1"], "command": "true"}
        rels = [f"tests/test_{'long_name_' * 15}{n:03}.py" for n in range(12)]
        r.write_map({rel: entry for rel in rels})
        for rel in rels:
            r.write_file(rel, "# covers B1\n")
        by = reviewer("promises", "p9")
        r.start(by)
        for rel in rels:
            r.save("promises", body("REJECT", blocking=["one"]) if rel == rels[-1] else body("ACCEPT"), by, rel)
        said = r.told(PROMISES)
        self.assertLess(len(said), 9001)
        lines = [l for l in said.splitlines() if l.startswith("- tests/")]
        self.assertTrue(lines[0].startswith(f"- {rels[-1]}: "), lines[0])
        self.assertRegex(said, rf"- {12 - len(lines)} more: one list per file in \.claude/work/main/\.points/promises/")


class NotesBlockNothing(unittest.TestCase):
    """B7."""

    def test_added_once_and_they_fail_no_check(self):
        r = Listed()
        by = r.round("promises", body("ACCEPT", notes=["rename the test", "a longer\n  remark"]))
        r.save("promises", body("ACCEPT", notes=["rename the test"]), by)   # saved again: not written twice
        r.round("tests", body("ACCEPT", notes=["rename the test"]))
        text = (r.work / "review-notes.md").read_text()
        self.assertEqual([l for l in text.splitlines() if l.startswith("- ")],
                         [f"- {TESTS} (promises): rename the test", f"- {TESTS} (promises): a longer remark",
                          f"- {TESTS} (tests): rename the test"])
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertNotIn("rename", res.stdout)
        self.assertFalse((r.work / "needs-human").exists())

    def test_a_rejections_notes_too_and_they_are_no_points(self):
        r = Listed()
        r.round("tests", body(blocking=["one"], notes=["a remark"], findings=["an extra finding"]))
        self.assertEqual(r.points("tests"), {"T1": ("open", "one")})
        text = (r.work / "review-notes.md").read_text()
        self.assertIn("a remark", text)
        self.assertIn("an extra finding", text)
        self.assertNotIn("one\n", text)

    def test_the_closing_step_says_how_many_and_where(self):
        r = Listed()
        self.assertNotIn("Review notes", r.cli("close", "--yes", "--if-finished").stdout)
        r.round("promises", body("ACCEPT", notes=["one", "two"]))
        r.round("tests", body("ACCEPT", notes=["three"]))
        line = "Review notes: 3, in .claude/work/main/review-notes.md"
        self.assertIn(line, r.cli("close", "--yes", "--if-finished").stdout)   # not marked done: the closing walk
        (r.work / "INTENT.md").write_text(intent_text(status="done"))
        r.approve()
        out = r.cli("close", "--yes", "--if-finished").stdout                  # done: closed, notes or not
        self.assertIn(line, out)
        self.assertIn("Working folder deleted", out)

    @unittest.skipIf(os.geteuid() == 0, "root writes anywhere")
    def test_a_notes_file_that_cannot_be_written_costs_only_the_notes(self):
        r = Listed()
        (r.work / "review-notes.md").mkdir()
        r.round("promises", body("ACCEPT", notes=["one"]))
        r.round("tests", body("ACCEPT"))
        self.assertEqual(r.counted(), {"promises": "ACCEPT", "tests": "ACCEPT"})
        self.assertIn("Review notes: some, unreadable", r.cli("close", "--yes", "--if-finished").stdout)


if __name__ == "__main__":
    unittest.main()
