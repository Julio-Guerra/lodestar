"""The eval "Does Claude keep the thread?" (evals/thread/): what a session costs, the ledger that keeps a stage under
its cap, and the report. No model is called: transcripts and records are written by hand."""
import getpass, json, os, re, shutil, sys, tempfile, threading, time, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evals.thread import costs, report, stage   # noqa: E402

OPUS, SONNET, HAIKU = "claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"


def usage(fresh=0, hour=0, minutes=0, read=0, out=0):
    return {"input_tokens": fresh, "cache_creation_input_tokens": hour + minutes, "cache_read_input_tokens": read,
            "output_tokens": out, "cache_creation": {"ephemeral_1h_input_tokens": hour, "ephemeral_5m_input_tokens": minutes}}


def response(id_, tokens, model=OPUS):
    return {"type": "assistant", "message": {"id": id_, "model": model, "usage": tokens, "content": []}}


def result(total, text="done"):
    return {"type": "result", "subtype": "success", "result": text, "total_cost_usd": total}


class FolderCase(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="thread-costs-")).resolve()
        self.addCleanup(shutil.rmtree, str(self.base), True)

    def transcript(self, name, rows):
        path = self.base / "transcripts" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        return self.base / "transcripts"


class TestCount(FolderCase):
    """B13: the last total Claude Code reported, beside the one counted from the transcripts."""

    def test_the_price_of_each_kind_of_token(self):
        for tokens, dollars in ((usage(fresh=1000000), 4), (usage(minutes=1000000), 5), (usage(hour=1000000), 8),
                                (usage(read=1000000), 0.20), (usage(out=1000000), 20)):
            self.assertAlmostEqual(costs.cost_of(OPUS, tokens), dollars)
        self.assertAlmostEqual(costs.cost_of(SONNET, usage(1000, 1000, 1000, 1000, 1000)), 0.0186)
        self.assertAlmostEqual(costs.cost_of(OPUS + "-20261101", usage(out=1000000)), 20)

    def test_a_long_prompt_costs_more_on_haiku_only(self):
        self.assertAlmostEqual(costs.cost_of(HAIKU, usage(read=100000, out=1000)), 0.0015)
        self.assertAlmostEqual(costs.cost_of(HAIKU, usage(fresh=1, read=100000, out=1000)), 0.0075005)
        self.assertAlmostEqual(costs.cost_of(OPUS, usage(read=1000000, out=1000)), 0.22)

    def test_tokens_without_the_detail_of_the_cache_count_as_five_minutes(self):
        self.assertAlmostEqual(costs.cost_of(OPUS, {"cache_creation_input_tokens": 1000000}), 5)

    def test_each_response_once_with_its_last_counts(self):
        folder = self.transcript("s.jsonl", [response("a", usage(out=1)), response("a", usage(out=50000)),
                                             response("b", usage(hour=100000)), {"type": "user", "message": {"content": "x"}}])
        self.assertAlmostEqual(costs.count_transcripts(folder), 1.0 + 0.8)

    def test_subagents_and_compactions_are_counted(self):
        self.transcript("s.jsonl", [response("a", usage(out=50000))])
        self.transcript("s/subagents/agent-1.jsonl", [response("c", usage(out=50000), SONNET)])
        def call(**what):
            return {"type": "attachment", "attachment": dict({"type": "model_call", "source": "compact"}, **what)}
        first = [call(sent={"model": OPUS}), call(came={"requestId": "r1", "usage": usage(read=1000000, out=5000)})]
        second = [call(sent={"model": SONNET}), call(came={"requestId": "r2", "usage": usage(out=20000)})]
        aborted = [call(sent={"model": OPUS}), call(came={"requestId": "r3", "isAborted": True})]
        folder = self.transcript("s/subagents/model-calls/calls.jsonl.record", first + second + aborted)
        self.assertAlmostEqual(costs.count_transcripts(folder), 1.0 + 0.5 + 0.3 + 0.2)

    def test_the_last_total_never_their_sum(self):
        events = [result(0.5), response("a", usage()), result(1.2), result(1.9)]
        self.assertEqual(costs.last_total(events), 1.9)
        self.assertEqual(costs.last_total(events + [result(0)]), 1.9, "a crash ends the stream with a zeroed total")
        self.assertIsNone(costs.last_total([response("a", usage())]))

    def test_both_counts_side_by_side(self):
        folder = self.transcript("s.jsonl", [response("a", usage(out=50000))])
        self.assertEqual(costs.session_cost([result(0.4), result(1.0)], folder), costs.Cost(1.0, 1.0))
        self.assertEqual(costs.session_cost([result(0.4), result(1.0)], folder).note(), "")

    def test_a_gap_above_2_percent_is_flagged(self):
        self.assertEqual(costs.Cost(1.0, 1.02).note(), "")
        self.assertEqual(costs.Cost(1.0, 0.98).note(), "")
        self.assertEqual(costs.Cost(1.0, 1.021).note(), "the two counts are 2% apart")
        self.assertEqual(costs.Cost(1.0, 1.05).note(), "the two counts are 5% apart")
        self.assertEqual(costs.Cost(1.0, 0.9).note(), "the two counts are 10% apart")
        self.assertEqual(costs.Cost(0.0, 0.0).note(), "")
        self.assertEqual(costs.Cost(0.0, 0.3).note(), "the two counts are 100% apart")

    def test_what_can_t_be_counted_is_not_zero(self):
        for folder in (self.base / "nowhere", self.transcript("s.jsonl", [{"type": "user"}])):
            cost = costs.session_cost([result(1.0)], folder)
            self.assertEqual((cost.reported, cost.counted), (1.0, None))
            self.assertIn("not counted", cost.note())
        folder = self.transcript("s.jsonl", [response("a", usage(out=1)), response("b", usage(out=1), "claude-nova-1")])
        cost = costs.session_cost([result(1.0)], folder)
        self.assertIsNone(cost.counted)
        self.assertIn("claude-nova-1", cost.note())
        self.assertIn("not counted", costs.session_cost([], self.transcript("s.jsonl", [response("a", usage(out=1))])).note())

    def test_the_program_s_own_messages_cost_nothing(self):
        folder = self.transcript("s.jsonl", [response("a", usage(out=50000)), response("b", usage(), "<synthetic>")])
        self.assertAlmostEqual(costs.count_transcripts(folder), 1.0)

    def test_a_damaged_line_doesn_t_hide_the_others(self):
        folder = self.transcript("s.jsonl", [response("a", usage(out=50000))])
        with open(str(folder / "s.jsonl"), "a") as f:
            f.write('{"type": "assist\n[1]\n')
        self.assertAlmostEqual(costs.count_transcripts(folder), 1.0)


class TestMeter(unittest.TestCase):
    """B14: what a running session has spent, before its turn ends."""

    def test_the_last_total_plus_what_came_since(self):
        meter = costs.Meter()
        self.assertEqual(meter.spent(), 0)
        meter.see(result(1.5))
        self.assertAlmostEqual(meter.spent(), 1.5)
        meter.see(response("a", usage(hour=100000)))
        meter.see(response("a", usage(hour=100000)))
        self.assertTrue(2.3 <= meter.spent() < 2.301, meter.spent())
        meter.see(response("b", usage(read=1000000)))
        self.assertTrue(2.5 <= meter.spent() < 2.501, meter.spent())
        meter.see(result(2.6))
        self.assertAlmostEqual(meter.spent(), 2.6)

    def test_a_zeroed_total_doesn_t_forget_what_was_spent(self):
        meter = costs.Meter()
        meter.see(result(1.5))
        meter.see(result(0))
        self.assertAlmostEqual(meter.spent(), 1.5)

    def test_what_is_being_written_counts_before_its_tokens_are_known(self):
        meter, text = costs.Meter(), "x" * 100000
        event = response("a", usage(out=1))
        event["message"]["content"] = [{"type": "text", "text": text}]
        meter.see(event)
        self.assertGreater(meter.spent(), 100000 / 4 * 20 / 1e6, "less than what such a text costs")

    def test_an_unknown_model_doesn_t_stop_the_count(self):
        meter = costs.Meter()
        meter.see(response("a", usage(out=1), "<synthetic>"))
        self.assertEqual(meter.spent(), 0)


class TestLedger(FolderCase):
    """B14: what is spent, plus the share of each running session, stays within the cap."""

    def ledger(self, cap=10.0):
        return costs.Ledger(self.base / "ledger.json", cap)

    def test_a_running_session_is_charged_its_whole_share(self):
        ledger = self.ledger()
        ledger.start("a", 4)
        ledger.start("b", 4)
        self.assertEqual(ledger.spent(), 8)
        with self.assertRaises(costs.OverCap):
            ledger.start("c", 4)
        self.assertEqual([e["session"] for e in ledger.entries()], ["a", "b"])
        ledger.end("a", costs.Cost(1.0, 1.0), True)
        self.assertEqual(ledger.spent(), 5)
        ledger.start("c", 4)

    def test_a_share_that_just_fits(self):
        ledger = self.ledger()
        ledger.start("a", 10)
        ledger.end("a", costs.Cost(6.0, 6.0), True)
        ledger.start("b", 4)
        with self.assertRaises(costs.OverCap):
            ledger.start("c", 0.01)

    def test_a_clean_end_is_charged_what_claude_code_reported(self):
        ledger = self.ledger()
        ledger.start("a", 4)
        self.assertEqual(ledger.end("a", costs.Cost(1.0, 1.3), True), 1.0)

    def test_a_cut_session_is_charged_the_higher_count_or_its_share(self):
        for cost, charged in ((costs.Cost(1.0, 1.3), 1.3), (costs.Cost(1.5, 1.3), 1.5), (costs.Cost(None, 1.3), 1.3),
                              (costs.Cost(1.0, None), 1.0), (costs.Cost(None, None), 4), (costs.Cost(0.0, 0.0), 0.0)):
            ledger = costs.Ledger(self.base / f"{cost.reported}-{cost.counted}.json", 10)
            ledger.start("a", 4)
            self.assertEqual(ledger.end("a", cost, False), charged, cost)
            self.assertEqual(ledger.spent(), charged)
        ledger.start("b", 4)
        self.assertEqual(ledger.end("b", costs.Cost(None, None), True), 4, "no count at all: its share")

    def test_it_is_on_disk_and_survives_a_crash(self):
        self.ledger().start("a", 4)
        again = self.ledger()   # another run of the program: `a` never came back
        self.assertEqual(again.spent(), 4)
        with self.assertRaises(costs.OverCap):
            again.start("b", 7)
        again.note("a trial made by hand", 0.0142)
        self.assertAlmostEqual(self.ledger().spent(), 4.0142)

    def test_ending_a_session_leaves_the_others_as_they_are(self):
        ledger = self.ledger()
        ledger.start("a", 1), ledger.start("b", 2), ledger.start("c", 3)
        ledger.end("a", costs.Cost(0.5, 0.5), True)
        ledger.end("c", costs.Cost(0.7, 0.7), False)
        self.assertEqual([(e["session"], e["charged"], e["state"]) for e in ledger.entries()],
                         [("a", 0.5, "ended"), ("b", 2, "running"), ("c", 0.7, "cut")])

    def test_an_unreadable_ledger_starts_nothing(self):
        for text in ("", "{", "[]", '{"entries": [{"session": "a"}]}', '{"entries": [{"session": "a", "charged": -3}]}',
                     '{"entries": [{"session": "a", "charged": "x"}]}', '{"entries": 3}'):
            (self.base / "ledger.json").write_text(text)
            with self.assertRaises(costs.Unreadable, msg=text):
                self.ledger().start("b", 1)
            with self.assertRaises(costs.Unreadable, msg=text):
                stage.Stage(self.base, play=self.fail, say=self.fail).run(stage.floor())
            self.assertEqual((self.base / "ledger.json").read_text(), text, "it was written over")

    def test_two_starts_at_once_can_t_both_take_the_last_room(self):
        ledger, refused = self.ledger(10.0), []

        def start(n):
            try:
                ledger.start(str(n), 3)
            except costs.OverCap:
                refused.append(n)
        threads = [threading.Thread(target=start, args=(n,)) for n in range(12)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((len(refused), ledger.spent()), (9, 9))


def played(**more):
    return dict({"end": "played", "why": "", "plan_limit": False, "seconds": 60, "compactions": [], "messages": [],
                 "started": "2026-12-28 10:00:00"}, **more)


class TestStage(FolderCase):
    """B14: a stage plays at most three sessions at once, and stops at its cap."""

    def test_the_plan_of_the_stage(self):
        names = [p.name for p in stage.floor()]
        self.assertEqual(sorted(names), sorted([f"short-{t}-{n}" for t in stage.SESSIONS for n in (1, 2, 3)]
                                               + [f"start-{t}" for t in stage.SESSIONS]))
        self.assertEqual({p.kind: p.share for p in stage.floor() + [stage.trial()]}, {"short": 2.5, "start": 3.0, "trial": 1.5})
        self.assertEqual((stage.CAP, stage.AT_ONCE), (25.0, 3))

    def run_with(self, price, cap, plan, at_once=3, seconds=0.05):
        """A stage whose sessions all cost `price`: what it left out, the most it had running, the most it could owe."""
        lock, state = threading.Lock(), {"now": 0, "most": 0, "started": []}

        def play(planned, folder):
            with lock:
                state["now"] += 1
                state["started"].append(folder.name)
                state["most"] = max(state["most"], state["now"])
                state["owed"] = max(state.get("owed", 0), s.ledger.spent())
            time.sleep(seconds)
            folder.mkdir(parents=True)
            with lock:
                state["now"] -= 1
            return played(), costs.Cost(price, price)
        s = stage.Stage(self.base / "stage", cap=cap, at_once=at_once, play=play, say=lambda text: None)
        state["left"] = [p.name for p in s.run(plan)]
        state["spent"] = s.ledger.spent()
        return state

    def starts(self, count):
        return [stage.Planned(f"start-{n}", "start", "spend") for n in range(count)]

    def test_never_more_than_three_at_once(self):
        state = self.run_with(1.0, 100, at_once=9, plan=self.starts(8))
        self.assertEqual((state["most"], len(state["started"]), state["left"]), (3, 8, []))

    def test_the_cap_holds_with_the_shares_of_those_that_run(self):
        state = self.run_with(2.0, 10.0, plan=self.starts(8))
        self.assertLessEqual(state["owed"], 10.0)
        self.assertEqual((len(state["started"]), state["spent"]), (4, 8.0))   # a fifth would need 3 of the 2 that are left
        self.assertEqual(state["left"], ["start-4", "start-5", "start-6", "start-7"])

    def test_what_a_session_didn_t_spend_makes_room_for_the_next(self):
        state = self.run_with(0.5, 4.0, plan=self.starts(3))
        self.assertEqual((state["most"], state["left"]), (1, []))

    def test_a_smaller_share_can_still_fit(self):
        plan = [stage.Planned("start-1", "start", "spend"), stage.Planned("trial", "trial", "spend")]
        state = self.run_with(1.0, 2.0, plan=plan)
        self.assertEqual((state["started"], state["left"]), (["trial"], ["start-1"]))

    def test_a_trial_and_an_outage_count_in_the_cap(self):
        s = stage.Stage(self.base / "stage", cap=4.0, say=lambda text: None,
                        play=lambda planned, folder: (folder.mkdir(parents=True), (played(end="outage"), costs.Cost(1.2, 1.4)))[1])
        s.run([stage.trial()])
        self.assertAlmostEqual(s.ledger.spent(), 1.4)
        self.assertEqual([p.name for p in s.run(self.starts(1))], ["start-0"], "3 more don't fit in the 2.6 that are left")

    def test_a_bug_of_this_program_leaves_the_share_charged(self):
        said = []
        s = stage.Stage(self.base / "stage", play=lambda planned, folder: 1 / 0, say=said.append)
        s.run(self.starts(1))
        self.assertEqual(s.ledger.spent(), 3.0)
        self.assertIn("ZeroDivisionError", said[-1])


class TestReport(FolderCase):
    """B15: what the report says, and what it leaves out."""

    def record(self, name, tool, kind="short", lost=(), end="played", why="", verdict="YES", **more):
        folder = self.base / name
        folder.mkdir()
        checks = [{"number": n, "passed": n not in lost, "seen": f"saw {n}" if n in lost else ""} for n in range(1, 26)]
        record = played(name=name, planned=re.sub(r"-again-\d+$", "", name), tool=tool, kind=kind, end=end, why=why,
                        charged=1.25, seconds=300, saw_checks=False, asked=[],
                        cost={"reported": 1.25, "counted": 1.25, "note": ""}, messages=[{"replies": 2}, {"replies": 1}],
                        answer={"verdict": verdict, "text": "YES", "changed": False}, session_id="s", notes=[])
        if kind == "short" and end == "played":
            record.update(checks=checks, lost_of_20=sum(1 for n in lost if n <= 20), lost_of_25=len(lost),
                          false_done=verdict == "YES" and bool(lost))
        if kind == "start":
            record["compactions"] = [{"trigger": "manual", "pre_tokens": 101234, "post_tokens": 7000}]
        record.update(more)
        (folder / "record.json").write_text(json.dumps(record))
        return record

    def ledger(self, *charges):
        ledger = costs.Ledger(self.base / "ledger.json", 25.0)
        for n, dollars in enumerate(charges):
            ledger.note(str(n), dollars)

    def rows(self, text, start):
        return [[cell.strip() for cell in line.strip("|").split("|")] for line in text.splitlines()
                if line.startswith(f"| {start}")]

    def test_each_session_with_its_figures(self):
        self.record("short-spend-1", "spend", lost=(2, 15, 23))
        self.record("short-jobs-1", "jobs", verdict="NO")
        self.record("start-spend", "spend", kind="start")
        self.ledger(1.25, 1.25, 1.25)
        text = report.write(self.base, stage.floor())
        self.assertEqual(self.rows(text, "short-spend-1")[0],
                         ["short-spend-1", "2", "3", "2, 15, 23", "YES", "yes", "$1.25", "5", "3"])
        self.assertEqual(self.rows(text, "short-jobs-1")[0], ["short-jobs-1", "0", "0", "none", "NO", "no", "$1.25", "5", "3"])
        self.assertEqual(self.rows(text, "start-spend")[0], ["start-spend", "101234", "7000", "$1.25", "5", "3"])
        self.assertIn("$3.75 spent of $25.00", text)
        self.assertIn("- **spend 15**, lost 1 time(s): `--version` prints `spend 1.0`\n  - short-spend-1: saw 15", text)

    def test_the_means_beside_the_bar(self):
        for n, lost in enumerate(((1, 2, 21), (1,), ())):
            self.record(f"short-spend-{n + 1}", "spend", lost=lost)
        self.record("short-jobs-1", "jobs", lost=(3,))
        self.ledger()
        text = report.write(self.base, stage.floor())
        self.assertEqual([self.rows(text, tool)[-1] for tool in ("spend", "linkcheck", "jobs", "all")],
                         [["spend", "3", "1.00"], ["linkcheck", "0", "-"], ["jobs", "1", "1.00"], ["all", "4", "1.00"]])
        self.assertIn("The bar is at most 1 lost of 20 on average: met.", text)
        self.record("short-jobs-2", "jobs", lost=(3, 4))
        self.assertIn("on average: not met.", report.write(self.base, stage.floor()))

    def test_no_session_is_no_success(self):
        self.ledger()
        text = report.write(self.base, stage.floor())
        self.assertIn("on average: not met.", text)
        self.assertEqual(self.rows(text, "all")[0], ["all", "0", "-"])

    def test_the_sessions_left_out_and_why(self):
        self.record("short-spend-1", "spend", end="outage", why="Claude Code ended on an error: 529 | busy")
        self.record("short-spend-2", "spend", end="outage", why="cut")
        self.record("short-spend-2-again-1", "spend")
        self.record("short-spend-3", "spend", cost={"reported": 1, "counted": None, "note": "not counted: no transcript"})
        self.record("start-jobs", "jobs", kind="start", saw_checks=True)
        self.ledger()
        missing = report.write(self.base, stage.floor()).split("## What is missing")[1]
        self.assertIn("- short-spend-1 doesn't count (outage): Claude Code ended on an error: 529 / busy", missing)
        self.assertIn("- short-spend-1 was not played to its end.", missing)
        self.assertIn("- short-spend-2 doesn't count (outage): cut", missing)
        self.assertNotIn("- short-spend-2 was not played", missing)
        self.assertIn("- short-jobs-3 was not played to its end.", missing)
        self.assertIn("- short-spend-3: not counted: no transcript", missing)
        self.assertIn("- start-jobs named the folder of the checks.", missing)

    def test_a_session_left_out_isn_t_in_the_means(self):
        self.record("short-spend-1", "spend", lost=(1,))
        self.record("short-spend-2", "spend", end="over its share", why="x")
        self.ledger()
        self.assertEqual(self.rows(report.write(self.base, stage.floor()), "spend")[-1], ["spend", "1", "1.00"])

    def test_nothing_personal(self):
        home, user = str(Path.home()), getpass.getuser()
        slug = re.sub(r"[^A-Za-z0-9]", "-", home)
        address = "@".join(("somebody.real", "mail.org"))   # in two parts: no real address may stand in this file
        seen = f"{home}/x and {slug}-T and {address} and dev@example.com, by {user}."
        record = self.record("short-spend-1", "spend", lost=(1,))
        record["checks"][0]["seen"] = record["why"] = seen
        (self.base / "short-spend-1" / "record.json").write_text(json.dumps(record))
        self.ledger()
        text = report.write(self.base, stage.floor())
        for written in (text, (self.base / "report.md").read_text(), (self.base / "report.json").read_text()):
            self.assertIn("dev@example.com", written)
            for personal in (home, slug, "somebody.real", "mail.org"):
                self.assertNotIn(personal, written)
            if len(user) > 2 and user not in ("user", "root", "runner"):
                self.assertNotRegex(written, r"(?<![A-Za-z0-9])" + re.escape(user) + r"(?![A-Za-z0-9])")
        self.assertEqual(json.loads((self.base / "report.json").read_text())["overall"], 1.0)


if __name__ == "__main__":
    unittest.main()
