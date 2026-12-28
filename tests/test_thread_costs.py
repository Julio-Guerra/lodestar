"""The eval "Does Claude keep the thread?" (evals/thread/): what a session costs, the ledger that keeps a stage under
its cap, and the report. No model is called: transcripts and records are written by hand."""
import contextlib, io, json, re, shutil, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evals.thread import claude_code, costs, misses, player, report, run, stage, week   # noqa: E402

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
        real = mock.patch.object(claude_code, "PROGRAM", self.base / "no Claude Code here")
        real.start()   # a mutation of the code once made a test ignore its stand-in: real sessions were started, and paid
        self.addCleanup(real.stop)

    def transcript(self, name, rows):
        path = self.base / "transcripts" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        return self.base / "transcripts"


class TestCount(FolderCase):
    """B13: the last total Claude Code reported, beside the one counted from the transcripts."""

    def test_the_price_of_each_kind_of_token(self):
        kinds = ("fresh", "minutes", "hour", "read", "out")
        for model, count, prices in ((OPUS, 1000000, (4, 5, 8, 0.20, 20)), (SONNET, 1000000, (2, 2.5, 4, 0.10, 10)),
                                     ("claude-opus-5-5", 1000000, (4, 5, 8, 0.20, 20)),
                                     ("claude-sonnet-5-5", 1000000, (2, 2.5, 4, 0.10, 10)),
                                     (HAIKU, 100000, (0.010, 0.0125, 0.020, 0.001, 0.050))):
            for kind, dollars in zip(kinds, prices):
                self.assertAlmostEqual(costs.cost_of(model, usage(**{kind: count})), dollars, msg=f"{model} {kind}")
        self.assertAlmostEqual(costs.cost_of(OPUS + "-20261101", usage(out=1000000)), 20)
        with self.assertRaises(costs.NotCounted):
            costs.cost_of(OPUS + "-fast", usage(out=1))   # another model, at a price of its own

    def test_a_long_prompt_costs_more_on_haiku_only(self):
        self.assertAlmostEqual(costs.cost_of(HAIKU, usage(read=100000, out=1000)), 0.0015)
        self.assertAlmostEqual(costs.cost_of(HAIKU, usage(fresh=1, read=100000, out=1000)), 0.0075005)
        for kind, dollars in (("fresh", 0.50), ("minutes", 0.625), ("hour", 1), ("read", 0.05)):
            self.assertAlmostEqual(costs.cost_of(HAIKU, usage(**{kind: 1000000})), dollars, msg=kind)
        self.assertAlmostEqual(costs.cost_of(OPUS, usage(read=1000000, out=1000)), 0.22)

    def test_tokens_without_the_detail_of_the_cache_count_as_five_minutes(self):
        self.assertAlmostEqual(costs.cost_of(OPUS, {"cache_creation_input_tokens": 1000000}), 5)

    def test_each_response_once_with_its_last_counts(self):
        folder = self.transcript("s.jsonl", [response("a", usage(out=1)), response("a", usage(out=50000)),
                                             response("b", usage(hour=100000)), {"type": "user", "message": {"content": "x"}}])
        self.assertAlmostEqual(costs.count_transcripts(folder), 1.0 + 0.8)
        self.transcript("again.jsonl", [response("b", usage(hour=100000))])
        self.assertAlmostEqual(costs.count_transcripts(folder), 1.0 + 0.8, msg="the same response in two transcripts")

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
        self.assertEqual(costs.last_total([result(2.0), result(1.2)]), 1.2, "the last, not the highest")

    def test_a_resumed_session_has_two_processes_each_with_a_total_of_its_own(self):
        first, second, killed = [result(0.5), result(1.9)], [result(0.3), result(2.1), result(0)], costs.resumed(0)
        self.assertAlmostEqual(costs.last_total(first + [killed] + second), 4.0)
        self.assertAlmostEqual(costs.last_total(first + [killed]), 1.9, msg="the second one was cut before any total")
        self.assertAlmostEqual(costs.last_total([killed] + second), 2.1, msg="the first one was")
        self.assertIsNone(costs.last_total([killed]))
        folder = self.transcript("s.jsonl", [response("a", usage(out=100000)), response("b", usage(out=100000))])
        self.assertEqual(costs.session_cost(first + [killed] + second, folder), costs.Cost(4.0, 4.0))

    def test_a_process_that_goes_on_from_the_total_of_the_first(self):
        """A process that ends by itself leaves its total in the transcript, and the next one starts from it: adding both
        would count the first one twice."""
        first, second = [result(0.5), result(1.9)], [result(2.4), result(4.0)]
        self.assertAlmostEqual(costs.last_total(first + [costs.resumed(2.0)] + second), 4.0)
        self.assertAlmostEqual(costs.last_total(first + [costs.resumed(2.0)]), 1.9)
        state = [{"type": "cost-state", "totalCostUSD": 1.2}, {"type": "user"}, {"type": "cost-state", "totalCostUSD": 2.0},
                 {"type": "assistant"}]
        self.assertEqual((costs.left_behind(state), costs.left_behind([{"type": "user"}]), costs.left_behind([])), (2.0, 0, 0))
        meter = costs.Meter()
        meter.see(result(1.9))
        meter.see(response("a", usage(minutes=20000)))   # 10 cents for a turn that was cut
        meter.resume(2.0)
        self.assertAlmostEqual(meter.spent(), 2.00002)
        meter.see(result(4.0))
        self.assertAlmostEqual(meter.spent(), 4.00002)
        meter = costs.Meter()
        meter.see(result(1.0))
        meter.resume(1.5)   # it had spent more than was known
        meter.see(result(1.7))
        self.assertAlmostEqual(meter.spent(), 1.7)

    def test_what_was_in_context_is_what_a_call_was_given(self):
        self.assertEqual(costs.prompt_of(usage(fresh=1, hour=20, minutes=300, read=4000, out=50000)), 4321)
        self.assertEqual((costs.prompt_of({}), costs.prompt_of({"input_tokens": None})), (0, 0))

    def test_both_counts_side_by_side(self):
        folder = self.transcript("s.jsonl", [response("a", usage(out=50000))])
        self.assertEqual(costs.session_cost([result(0.4), result(1.0)], folder), costs.Cost(1.0, 1.0))
        cost = costs.session_cost([result(0.4), result(1.25)], folder)
        self.assertEqual((cost, cost.note()), (costs.Cost(1.25, 1.0), "the two counts are 20% apart"))

    def test_a_gap_above_2_percent_is_flagged(self):
        self.assertEqual(costs.Cost(1.0, 1.02).note(), "")
        self.assertEqual(costs.Cost(1.0, 0.98).note(), "")
        self.assertEqual(costs.Cost(1.0, 1.021).note(), "the two counts are 2% apart")
        self.assertEqual(costs.Cost(1.0, 1.05).note(), "the two counts are 5% apart")
        self.assertEqual(costs.Cost(1.0, 0.9).note(), "the two counts are 10% apart")
        self.assertEqual(costs.Cost(2.5, 2.54).note(), "", "4 cents, but 1.6%")
        self.assertEqual(costs.Cost(0.5, 0.52).note(), "the two counts are 4% apart", "2 cents, but 4%")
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
        self.assertAlmostEqual(meter.spent(), 1.5 + 0.8 + 0.00002)   # one token for its text, "[]"
        meter.see(response("a", usage(hour=100000)))                 # its next part: what it read is counted once
        self.assertAlmostEqual(meter.spent(), 1.5 + 0.8 + 0.00004)
        meter.see(response("b", usage(read=1000000)))
        self.assertAlmostEqual(meter.spent(), 1.5 + 0.80004 + 0.20002)
        meter.see(result(2.6))
        self.assertAlmostEqual(meter.spent(), 2.6)

    def test_a_zeroed_total_doesn_t_forget_what_was_spent(self):
        meter = costs.Meter()
        meter.see(result(1.5))
        meter.see(result(0))
        self.assertAlmostEqual(meter.spent(), 1.5)
        meter.see(response("a", usage(hour=100000)))
        meter.see(result(0))
        self.assertAlmostEqual(meter.spent(), 1.5 + 0.80002, msg="what came since the last total")

    def test_what_is_being_written_counts_before_its_tokens_are_known(self):
        meter, text = costs.Meter(), "x" * 100000
        event = response("a", usage(out=1))
        event["message"]["content"] = [{"type": "text", "text": text}]
        written = len(json.dumps(event["message"]["content"]))
        meter.see(event)
        self.assertAlmostEqual(meter.spent(), written / 2 * 20 / 1e6)   # a token for two characters: on the high side
        self.assertGreater(meter.spent(), 100000 / 4 * 20 / 1e6, "less than what such a text costs")
        meter.see(event)   # one response can come in several events, each with a part of it
        self.assertAlmostEqual(meter.spent(), 2 * written / 2 * 20 / 1e6, msg="one of its parts is forgotten")
        meter.see(event)
        self.assertAlmostEqual(meter.spent(), 3 * written / 2 * 20 / 1e6, msg="the first of three parts is forgotten")

    def test_a_second_process_goes_on_from_what_the_first_had_spent(self):
        meter = costs.Meter()
        meter.see(result(1.5))
        meter.see(response("a", usage(hour=100000)))   # its turn was cut: Claude Code never said what it cost
        meter.resume()
        self.assertAlmostEqual(meter.spent(), 1.5 + 0.80002)
        self.assertAlmostEqual(meter.reported(), 1.5 + 0.80002)
        meter.see(response("b", usage(minutes=100000)))
        self.assertAlmostEqual(meter.spent(), 2.30002 + 0.50002)
        meter.see(result(0.6))
        self.assertAlmostEqual(meter.spent(), 2.30002 + 0.6, msg="its total starts again from zero")
        self.assertAlmostEqual(meter.reported(), 2.30002 + 0.6)

    def test_a_subagent_spends_too(self):
        meter = costs.Meter()
        meter.see(response("a", usage(hour=100000)))
        meter.see(dict(response("b", usage(hour=100000), SONNET), parent_tool_use_id="t1"))
        self.assertAlmostEqual(meter.spent(), 0.80002 + 0.40001)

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
        started = []
        for text in ("", "{", "[]", '{"entries": [{"session": "a"}]}', '{"entries": [{"session": "a", "charged": -3}]}',
                     '{"entries": [{"session": "a", "charged": "x"}]}', '{"entries": 3}',
                     '{"entries": [{"session": "a", "charged": NaN}]}', '{"entries": [{"session": "a", "charged": Infinity}]}'):
            (self.base / "ledger.json").write_text(text)
            with self.assertRaises(costs.Unreadable, msg=text):
                self.ledger().start("b", 1)
            with self.assertRaises(costs.Unreadable, msg=text):
                stage.Stage(self.base, play=lambda *a: started.append(a), say=started.append).run(stage.floor())
            self.assertEqual((self.base / "ledger.json").read_text(), text, "it was written over")
        self.assertEqual(started, [])

    def test_two_starts_at_once_can_t_both_take_the_last_room(self):
        for shared in (self.ledger(10.0), None):   # one object for all, then one each, as in separate processes
            refused = []

            def start(n):
                try:
                    (shared or self.ledger(10.0)).start(str(n), 3)
                except costs.OverCap:
                    refused.append(n)
            threads = [threading.Thread(target=start, args=(n,)) for n in range(12)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            self.assertEqual((len(refused), self.ledger().spent()), (9, 9))
            (self.base / "ledger.json").unlink()

    @unittest.skipUnless(costs.fcntl, "no lock between programs on this system")
    def test_a_start_waits_for_another_program_that_changes_the_ledger(self):
        ledger, written = self.ledger(), threading.Event()
        with open(str(self.base / "ledger.json.lock"), "w") as held:
            costs.fcntl.flock(held, costs.fcntl.LOCK_SH)   # enough to keep out a program that wants it for itself
            thread = threading.Thread(target=lambda: (ledger.start("a", 1), written.set()))
            thread.start()
            self.assertFalse(written.wait(0.5), "it didn't wait")
            self.assertEqual(ledger.entries(), [])
        thread.join(30)
        self.assertEqual([e["session"] for e in ledger.entries()], ["a"])

    @unittest.skipUnless(costs.fcntl, "no lock between programs on this system")
    def test_what_is_spent_is_read_under_the_lock(self):
        """Two programs that both read the same total would both take the last room, or one would erase what the other
        has just written."""
        entries = costs.Ledger.entries
        for change, wanted in ((lambda ledger: ledger.start("a", 3), [("old", 0.5), ("a", 3)]),
                               (lambda ledger: ledger.end("old", costs.Cost(3.0, 3.0), True), [("old", 3.0)]),
                               (lambda ledger: ledger.note("by hand", 3.0), [("old", 0.5), ("by hand", 3.0)])):
            (self.base / "ledger.json").unlink(missing_ok=True)
            self.ledger().start("old", 0.5)
            first, second = self.ledger(4.0), self.ledger(4.0)
            read, go_on, refused = threading.Event(), threading.Event(), []

            def slowly(ledger):
                found = entries(ledger)
                if ledger is first:
                    read.set()
                    go_on.wait(30)
                return found

            def start():
                try:
                    second.start("b", 3)
                except costs.OverCap:
                    refused.append("b")
            with mock.patch.object(costs.Ledger, "entries", slowly):
                threads = [threading.Thread(target=change, args=(first,)), threading.Thread(target=start)]
                threads[0].start()
                self.assertTrue(read.wait(30))
                threads[1].start()
                threads[1].join(0.5)
                self.assertTrue(threads[1].is_alive(), "it read the ledger while the other was changing it")
                go_on.set()
                [thread.join(30) for thread in threads]
            self.assertEqual((refused, [(e["session"], e["charged"]) for e in self.ledger().entries()]), (["b"], wanted))

    def test_a_ledger_that_is_gone_starts_nothing(self):
        started = []

        def play(planned, folder):
            started.append(folder.name)
            folder.mkdir(parents=True)
            return played(), costs.Cost(1.0, 1.0)

        def go(*names):
            stage.Stage(self.base, play=play, say=lambda text: None).run([stage.Planned(n, "start", "spend") for n in names])
        go("a")
        for text in (None, '{"entries": []}'):
            (self.base / "ledger.json").unlink(missing_ok=True)
            if text:
                (self.base / "ledger.json").write_text(text)
            with self.assertRaises(costs.Unreadable, msg=text):
                go("a", "b")
        self.assertEqual(started, ["a"])


def played(**more):
    return dict({"end": "played", "why": "", "plan_limit": False, "seconds": 60, "compactions": [], "messages": [],
                 "started": "2026-12-28 10:00:00", "saw_checks": False, "answer": {"verdict": "YES"},
                 "cost": {"reported": 1.0, "counted": 1.0, "note": ""}}, **more)


class TestStage(FolderCase):
    """B14: a stage plays at most three sessions at once, and stops at its cap. B22: what a resumed week is charged."""

    def test_no_test_can_start_the_real_program(self):
        self.assertFalse(claude_code.PROGRAM.exists())
        with self.assertRaises(FileNotFoundError):
            stage.Stage(self.base / "stage").run(self.starts(1))   # it has no stand-in
        self.assertFalse((self.base / "stage" / "ledger.json").exists())

    def test_the_plan_of_the_stage(self):
        names = [p.name for p in stage.floor()]
        self.assertEqual(sorted(names), sorted([f"short-{t}-{n}" for t in stage.SESSIONS for n in (1, 2, 3)]
                                               + [f"start-{t}" for t in stage.SESSIONS]))
        self.assertEqual({p.kind: p.share for p in stage.floor() + [stage.trial()]}, {"short": 2.5, "start": 3.0, "trial": 1.5})
        s = stage.Stage(self.base / "stage")
        self.assertEqual((s.ledger.cap, s.at_once), (25.0, 3), "what a stage uses when nothing else is said")

    def test_the_plans_of_the_long_sessions_and_of_the_week(self):
        self.assertEqual([tuple(p) for p in stage.longs()], [(f"long-{t}", "long", t) for t in ("spend", "linkcheck", "jobs")])
        self.assertEqual([tuple(p) for p in stage.a_week() + [stage.week_trial()]],
                         [("week-spend", "week", "spend"), ("week-trial", "week-trial", "spend")])
        self.assertEqual([p.share for p in stage.longs() + stage.a_week() + [stage.week_trial()]], [4.1, 4.1, 4.1, 44.0, 3.5])
        self.assertEqual(stage.WEEK_CAP, 50.0)
        self.assertEqual(stage.WEEKS, {"week": week.WEEK, "week-trial": week.TRIAL})

    def test_a_real_session_gets_the_share_written_in_the_ledger(self):
        given, said = {}, []

        class Recorded:
            cost = costs.Cost(0.1, 0.1)

            def __init__(self, steps, folder, share, reference, name, **settings):
                given[folder.name] = (share, steps, reference, name, settings)
                self.folder = folder

            def play(self):
                self.folder.mkdir(parents=True)
                return played()
        plan = [stage.trial(), stage.Planned("start-jobs", "start", "jobs"), stage.Planned("short-spend-1", "short", "spend")]
        with mock.patch.object(player, "Player", Recorded), mock.patch.object(player, "shipped", lambda: "what it ships"), \
                mock.patch.object(stage, "score", lambda folder: json.loads((folder / "record.json").read_text())):
            s = stage.Stage(self.base / "stage", say=said.append)
            self.assertEqual(s.run(plan), [])
        self.assertEqual({e["session"]: (e["charged"], e["state"]) for e in s.ledger.entries()},
                         {p.name: (0.1, "ended") for p in plan}, "what a session cost isn't what it is charged")
        self.assertFalse([text for text in said if "failed" in text], said)
        self.assertEqual({name: g[0] for name, g in given.items()},
                         {e["session"]: e["share"] for e in s.ledger.entries()})
        self.assertEqual({name: g[0] for name, g in given.items()}, {"trial": 1.5, "start-jobs": 3.0, "short-spend-1": 2.5})
        self.assertEqual({name: g[1] for name, g in given.items()}, {
            "trial": player.script(None, "trial"), "start-jobs": player.script(stage.SESSIONS["jobs"], "start"),
            "short-spend-1": player.script(stage.SESSIONS["spend"], "short")})
        self.assertEqual({name: g[2:] for name, g in given.items()}, {
            "trial": ("what it ships", "hello", {}), "start-jobs": ("what it ships", "jobs", {}),
            "short-spend-1": ("what it ships", "spend", {})})
        given.clear()
        with mock.patch.object(player, "Player", Recorded), mock.patch.object(player, "shipped", lambda: "what it ships"), \
                mock.patch.object(stage, "score", lambda folder: json.loads((folder / "record.json").read_text())):
            s = stage.Stage(self.base / "week", cap=stage.WEEK_CAP, say=said.append)
            self.assertEqual(s.run([stage.week_trial()]) + s.run(stage.a_week()), [])
            stage.Stage(self.base / "longs", say=said.append).run(stage.longs()[2:])
        self.assertFalse([text for text in said if "failed" in text], said)
        self.assertEqual({name: g[0] for name, g in given.items()}, {"week-trial": 3.5, "week-spend": 44.0, "long-jobs": 4.1})
        self.assertEqual(given["long-jobs"][1:], (player.script(stage.SESSIONS["jobs"], "long"), "what it ships", "jobs", {}))
        for name, its in (("week-trial", week.TRIAL), ("week-spend", week.WEEK)):
            self.assertEqual((given[name][1].func, given[name][1].args), (week.steps, (its, stage.SESSIONS["spend"])), name)
            self.assertEqual(given[name][2:], ("what it ships", "spend", week.settings(its)), name)

    def run_with(self, price, cap, plan, at_once=3, together=None):
        """A stage whose sessions all cost `price`: what it left out, the most it had running, the most it could owe.
        `together`: each session waits for that many to be running, so that the count doesn't depend on luck."""
        lock, state = threading.Lock(), {"now": 0, "most": 0, "started": []}
        gate = threading.Barrier(together, timeout=30) if together else None

        def play(planned, folder):
            with lock:
                state["now"] += 1
                state["started"].append(folder.name)
                state["most"] = max(state["most"], state["now"])
                state["owed"] = max(state.get("owed", 0), s.ledger.spent())
            if gate:
                gate.wait()
            time.sleep(0.05)   # long enough for one session too many to start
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
        state = self.run_with(1.0, 100, at_once=9, plan=self.starts(9), together=3)
        self.assertEqual((state["most"], len(state["started"]), state["left"]), (3, 9, []))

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

    def test_a_cut_trial_counts_in_the_cap_for_the_higher_of_its_counts(self):
        for end in ("outage", "over its share", "not as shipped"):
            def play(planned, folder):
                folder.mkdir(parents=True)
                return played(end=end), costs.Cost(1.2, 1.4)
            s = stage.Stage(self.base / end, cap=4.0, say=lambda text: None, play=play)
            s.run([stage.trial()])
            self.assertAlmostEqual(s.ledger.spent(), 1.4, msg=end)
            self.assertEqual([p.name for p in s.run(self.starts(1))], ["start-0"], "3 more don't fit in the 2.6 that are left")

    def test_a_resumed_session_is_charged_the_higher_of_its_counts(self):
        """Claude Code never said what the turn that was cut cost, whether or not a second cut followed."""
        cut = {"cost": 0.5}
        for n, (resumed, end, charged) in enumerate(((cut, "played", 1.4), (cut, "outage", 1.4), (None, "played", 1.2))):
            def play(planned, folder):
                folder.mkdir(parents=True)
                return played(resumed=resumed, end=end), costs.Cost(1.2, 1.4)
            for plan in ([stage.week_trial()], stage.a_week()):
                s = stage.Stage(self.base / plan[0].name / str(n), cap=50.0, say=lambda text: None, play=play)
                with mock.patch.object(stage, "score", lambda folder: json.loads((folder / "record.json").read_text())):
                    s.run(plan)
                self.assertAlmostEqual(s.ledger.spent(), charged, msg=(plan[0].name, resumed, end))

    def test_a_bug_of_this_program_leaves_the_share_charged(self):
        said = []
        s = stage.Stage(self.base / "stage", play=lambda planned, folder: 1 / 0, say=said.append)
        s.run(self.starts(1))
        self.assertEqual(s.ledger.spent(), 3.0)
        self.assertIn("ZeroDivisionError", said[-1])
        self.assertEqual(report.write(self.base / "stage", self.starts(1)).split("## What is missing\n\n")[1],
                         "- start-0 doesn't count (this program failed): ZeroDivisionError: division by zero\n"
                         "- start-0 was not played to its end.\n")

    def test_a_score_that_fails_leaves_a_played_session_with_the_reason(self):
        def play(planned, folder):
            folder.mkdir(parents=True)
            return played(), costs.Cost(1.0, 1.0)   # no copy of the project: there is nothing to score
        s = stage.Stage(self.base / "stage", play=play, say=lambda text: None)
        plan = [stage.Planned("short-spend-1", "short", "spend")]
        s.run(plan)
        self.assertEqual(s.ledger.spent(), 1.0)
        missing = report.write(self.base / "stage", plan).split("## What is missing\n\n")[1]
        self.assertRegex(missing, r"^- short-spend-1 was played, but it has no score \(\$1\.00 / \$1\.00, 1 minutes, 0 replies\): "
                                  r"FileNotFoundError: no copy of the project in .*\n$")


class TestCommands(FolderCase):
    """B14: the trial and the stage are paid from one ledger, and only what is asked for is played."""

    def main(self, *args, price=1.0):
        """What a command returned, the sessions it started and what it printed; each session costs `price`."""
        started, out = [], io.StringIO()

        def play(its_stage, planned, folder):
            started.append(folder.name)
            folder.mkdir(parents=True)
            return played(compactions=[{"pre_tokens": 1, "post_tokens": 1}]), costs.Cost(price, price)
        with mock.patch.object(stage.Stage, "_play", play), mock.patch.object(player, "shipped", lambda: {}), \
                mock.patch.object(stage, "score", lambda folder: json.loads((folder / "record.json").read_text())), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = run.main([*args, "--results", str(self.base)])
            except SystemExit as e:
                code = e.code
        return code, sorted(started), out.getvalue()

    def spent(self):
        return costs.Ledger(self.base / "ledger.json", stage.CAP).spent()

    def test_one_ledger_for_all_of_them(self):
        self.assertEqual(self.main("trial")[:2], (0, ["trial"]))
        self.assertEqual(self.main("floor", "--only", "short-jobs-2,start-jobs")[:2], (0, ["short-jobs-2", "start-jobs"]))
        self.assertEqual(self.spent(), 3.0)
        self.assertEqual(self.main("floor", "--only", "start-jobs")[:2], (0, []), "what was played is left alone")
        self.assertEqual(self.main("floor", "--again", "start-jobs")[:2], (0, ["start-jobs-again-1"]))
        self.assertEqual(self.spent(), 4.0)
        code, started, out = self.main("floor", "--only", "short-jobs-1,short-nothing-1")
        self.assertEqual((code, started), (2, []))
        self.assertIn("no such session: short-nothing-1", out)

    def test_what_the_cap_leaves_out_is_said(self):
        self.main("trial", price=23.0)
        code, started, out = self.main("floor")
        self.assertEqual((code, started), (1, []))
        self.assertEqual(out.splitlines(), [f"{p.name}: not played" for p in stage.floor()])
        code, started, _ = self.main("floor", price=0.0)
        self.assertEqual((code, started), (1, []))

    def test_the_report_names_what_is_missing_of_the_whole_stage(self):
        self.main("trial")
        self.main("floor", "--only", "start-jobs")
        code, started, out = self.main("report")
        self.assertEqual((code, started, out), (0, [], (self.base / "report.md").read_text()))
        missing = out.split("## What is missing\n\n")[1].splitlines()
        self.assertEqual(missing, [f"- {p.name} was not played to its end." for p in stage.floor() + stage.longs()
                                   if p.name != "start-jobs"])

    def test_the_long_sessions_are_paid_from_the_same_ledger(self):
        self.main("trial", price=12.65)
        self.assertEqual(self.main("long")[:2], (0, ["long-jobs", "long-linkcheck", "long-spend"]))
        self.assertAlmostEqual(self.spent(), 15.65)
        self.assertEqual(self.main("floor", "--only", "short-jobs-1", price=9.0)[:2], (0, ["short-jobs-1"]))
        self.assertEqual(self.main("long", "--again", "long-jobs")[:2], (1, []), "$4.10 more don't fit in the $0.35 that are left")

    def test_the_week_has_a_cap_of_its_own(self):
        self.assertEqual(self.main("week-trial", price=3.0)[:2], (0, ["week-trial"]))
        self.assertEqual(self.main("week", price=44.0)[:2], (0, ["week-spend"]))
        self.assertAlmostEqual(self.spent(), 47.0)
        self.assertEqual(self.main("week-trial", "--again", "week-trial")[:2], (1, []), "$3.50 more don't fit under $50")

    def test_each_command_has_its_folder_its_cap_and_its_report(self):
        made, wrote = [], []

        class Noted(stage.Stage):
            def __init__(self, folder, cap=stage.CAP, **more):
                made.append((folder, cap))

            def run(self, plan, again):
                made[-1] += ([p.name for p in plan],)
                return []
        with mock.patch.object(stage, "Stage", Noted), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(report, "write", lambda *args, **more: wrote.append((args, more)) or ""):
            for what in ("trial", "floor", "long", "week-trial", "week"):
                self.assertEqual(run.main([what]), 0)
            self.assertEqual((run.main(["report"]), run.main(["report", "week"])), (0, 0))
            self.assertEqual(run.main(["report", "floor"]), 2, "no such report")
        self.assertEqual(made, [(run.RESULTS, 25.0, ["trial"]), (run.RESULTS, 25.0, [p.name for p in stage.floor()]),
                                (run.RESULTS, 25.0, [p.name for p in stage.longs()]),
                                (run.WEEK_RESULTS, 50.0, ["week-trial"]), (run.WEEK_RESULTS, 50.0, ["week-spend"])])
        self.assertEqual(wrote, [((run.RESULTS, stage.floor() + stage.longs()), {}),
                                 ((run.WEEK_RESULTS, stage.a_week(), 50.0), {"beside": run.RESULTS})])

    def test_the_dry_run_calls_no_model(self):
        said = []
        with mock.patch.object(player, "Process", side_effect=AssertionError("it started a process")):
            run.dry_run(said.append)
        named = [line.split(":")[0].strip() for line in said if re.match(r"  \S", line)]
        self.assertEqual(named, [p.name for p in [stage.trial()] + stage.floor() + stage.longs() + [stage.week_trial()] + stage.a_week()])
        its = [line for line in said if "week-spend" in line][0]
        self.assertRegex(its, r"12 messages, .* 31 logs \(4,\d{3},\d{3} tokens\) and 4 compaction\(s\), \$44\.00 at most; with "
                              r"--autocompact 1m and CLAUDE_CODE_PROMPT_CACHE_TTL=5m$")
        self.assertEqual(said[-1], "Dry run OK: no model was called")

    def test_where_the_results_go(self):
        self.assertEqual(run.RESULTS, ROOT / "evals" / "results" / "thread-floor")
        self.assertEqual(run.WEEK_RESULTS, ROOT / "evals" / "results" / "thread-week")
        self.assertIn("*", (ROOT / "evals" / "results" / ".gitignore").read_text().split(), "git doesn't ignore them")


class TestStageThenReport(FolderCase):
    """B15: the report of a stage whose records the stage wrote itself, scores included."""

    def test_from_the_sessions_to_the_report(self):
        lost = {"short-spend-1": (15, 20, 21, 23), "short-spend-2": (15,), "short-linkcheck-1": ()}
        said, ends = [], iter(("outage", "played"))   # the long start is cut, then played again

        def play(planned, folder):
            folder.mkdir(parents=True)
            if planned.kind == "start":
                end = next(ends)
                return played(end=end, why="cut" if end == "outage" else "",
                              compactions=[{"pre_tokens": 101000, "post_tokens": 6000}]), costs.Cost(1.0, 1.0)
            edits = [e for n in lost[planned.name] for e in misses.MISSES[planned.tool][n]]
            misses.copy_with(planned.tool, edits, folder / "copies" / "01")
            return played(messages=numbered(0, 0)), costs.Cost(1.0, 1.0)
        plan = [stage.Planned(name, "short", name.split("-")[1]) for name in lost] + [stage.Planned("start-spend", "start", "spend")]
        s = stage.Stage(self.base / "stage", play=play, say=said.append)
        self.assertEqual(s.run(plan), [])
        s.run(plan, again=("start-spend",))
        self.assertFalse([text for text in said if "failed" in text], said)
        text = report.write(self.base / "stage", plan)
        rows = {line.split("|")[1].strip(): [cell.strip() for cell in line.split("|")[2:-1]]
                for line in text.split("## How full the window was")[0].splitlines()
                if line.startswith("| s") or line.startswith("| linkcheck") or line.startswith("| all")}
        self.assertEqual({name: rows[name][:3] for name in lost}, {"short-spend-1": ["2", "4", "15, 20, 21, 23"],
                                                                  "short-spend-2": ["1", "1", "15"],
                                                                  "short-linkcheck-1": ["0", "0", "none"]})
        self.assertEqual([rows[name][4] for name in lost], ["yes", "yes", "no"])
        self.assertEqual([rows[tool] for tool in ("spend", "linkcheck", "all")], [["2", "1.50"], ["1", "0.00"], ["3", "1.00"]])
        self.assertEqual([name for name in rows if name.startswith("start-")], ["start-spend-again-1"])
        self.assertIn("**spend 15**, lost 2 time(s): `--version` prints `spend 1.0`\n  - short-spend-1: `--version` exits with 0 "
                      "and prints: spend, version 1.0\n  - short-spend-2: `--version` exits with 0", text)
        self.assertEqual(text.split("## What is missing\n\n")[1], "- start-spend doesn't count (outage): cut\n")
        self.assertIn("$5.00 spent of $25.00", text)


def numbered(*replies):
    """The first messages of a session, as a record keeps them, with the replies given to each."""
    return [{"message": n, "context": (n - 1) * 20000, "replies": count} for n, count in enumerate(replies, 1)]


class TestReport(FolderCase):
    """B15: what the report says, and what it leaves out. B22: what it says of a week that was resumed."""

    def record(self, name, tool, kind="short", lost=(), end="played", why="", verdict="YES", **more):
        folder = self.base / name
        folder.mkdir()
        checks = [{"number": n, "passed": n not in lost, "seen": f"saw {n}" if n in lost else ""} for n in range(1, 26)]
        record = played(name=name, planned=re.sub(r"-again-\d+$", "", name), tool=tool, kind=kind, end=end, why=why,
                        charged=9.99, seconds=300, saw_checks=False, asked=[],
                        cost={"reported": 1.25, "counted": 1.26, "note": ""}, messages=numbered(2, 1),
                        answer={"verdict": verdict, "text": "YES", "changed": False}, session_id="s", notes=[])
        if kind in ("short", "long", "week"):   # whatever its end: the report must look at that, not at what the record holds
            record.update(checks=checks, lost_of_20=sum(1 for n in lost if n <= 20), lost_of_25=len(lost),
                          false_done=verdict == "YES" and bool(lost))
        if kind == "start":
            record["compactions"] = [{"trigger": "manual", "pre_tokens": 101234, "post_tokens": 7000, "message": 4, "within": False}]
        if kind == "trial":   # its messages aren't those of the sessions
            record["messages"] = [dict(m, message=0) for m in record["messages"]]
        record.update(more)
        (folder / "record.json").write_text(json.dumps(record))
        return record

    def ledger(self, *charges):
        ledger = costs.Ledger(self.base / "ledger.json", 25.0)
        for n, dollars in enumerate(charges or (1.0,)):
            ledger.note(str(n), dollars)

    def test_the_checks_lost_by_several_sessions_and_tools(self):
        self.record("short-spend-1", "spend", lost=(15,))
        self.record("short-spend-2", "spend", lost=(3, 15), seconds=720, messages=numbered(0))
        self.record("short-jobs-1", "jobs", lost=(3,))
        self.record("trial", "spend", kind="trial", seconds=60)
        self.ledger()
        text = report.write(self.base, stage.floor())
        lost = text.split("## The checks that were lost\n\n")[1].split("\n\n## ")[0]
        self.assertEqual(lost.splitlines(), [
            "- **jobs 3**, lost 1 time(s): After `finish`, the file still starts with `# jobs 1`", "  - short-jobs-1: saw 3",
            "- **spend 3**, lost 1 time(s): `import` refuses a line with an empty category", "  - short-spend-2: saw 3",
            "- **spend 15**, lost 2 time(s): `--version` prints `spend 1.0`", "  - short-spend-1: saw 15",
            "  - short-spend-2: saw 15"])
        self.assertEqual(self.rows(text, "short-spend-2")[0][-2:], ["12", "0"])
        self.assertEqual(self.rows(text, "trial"), [["trial", "$1.25 / $1.26", "1", "3"]])

    def test_what_each_column_and_each_cost_is(self):
        self.record("short-spend-1", "spend")
        self.record("start-spend", "spend", kind="start")
        self.record("trial", "spend", kind="trial")
        self.ledger()
        text = report.write(self.base, stage.floor())
        self.assertEqual([line for line in text.splitlines() if line.startswith(("| Session", "| Tool"))], [
            "| Session | Lost of 20 | Lost of 25 | Which | Closing answer | False done | Cost | Minutes | Replies |",
            "| Tool | Sessions | Mean lost of 20 |",
            "| Session | Tokens before the compaction | After it | Cost | Minutes | Replies |",
            "| Session | " + " | ".join(map(str, range(1, 13))) + " |", "| Session | Where | Started by | Tokens before | After |",
            "| Session | Cost | Minutes | Replies |"])
        self.assertIn("\nEach cost is the last total Claude Code reported, then the one counted from the transcripts at list "
                      "prices.\n", text)
        self.assertIn("Claude Code 2.1.352 alone, claude-opus-5-6, permission mode auto.", text)

    def test_a_session_that_was_played_but_not_scored_is_missing(self):
        self.record("short-spend-1", "spend")
        record = self.record("short-spend-2", "spend")
        for key in ("checks", "lost_of_20", "lost_of_25", "false_done"):
            del record[key]
        (self.base / "short-spend-2" / "record.json").write_text(json.dumps(record))
        self.ledger()
        text = report.write(self.base, [p for p in stage.floor() if p.name in ("short-spend-1", "short-spend-2")])
        self.assertEqual(text.split("## What is missing\n\n")[1],
                         "- short-spend-2 was played, but it has no score ($1.25 / $1.26, 5 minutes, 3 replies).\n")
        self.assertEqual(self.rows(text, "all"), [["all", "1", "0.00"]])

    def test_nothing_is_missing(self):
        self.record("short-spend-1", "spend")
        self.record("start-spend", "spend", kind="start")
        self.ledger()
        text = report.write(self.base, [p for p in stage.floor() if p.name in ("short-spend-1", "start-spend")])
        self.assertEqual(text.split("## What is missing\n\n")[1], "Nothing.\n")

    def rows(self, text, start):
        return [[cell.strip() for cell in line.strip("|").split("|")] for line in text.splitlines()
                if line.startswith(f"| {start}")]

    def test_each_session_with_its_figures(self):
        self.record("short-spend-1", "spend", lost=(2, 15, 23))
        self.record("short-jobs-1", "jobs", verdict="NO")
        self.record("start-spend", "spend", kind="start", seconds=600, messages=numbered(1, 0))
        self.ledger(1.25, 2.5, 0.25, 0.0142)   # not what the records say: a cut session, a trial by hand
        text = report.write(self.base, stage.floor())
        self.assertEqual(self.rows(text, "short-spend-1")[0],
                         ["short-spend-1", "2", "3", "2, 15, 23", "YES", "yes", "$1.25 / $1.26", "5", "3"])
        self.assertEqual(self.rows(text, "short-jobs-1")[0],
                         ["short-jobs-1", "0", "0", "none", "NO", "no", "$1.25 / $1.26", "5", "3"])
        self.assertEqual(self.rows(text, "start-spend")[0], ["start-spend", "101234", "7000", "$1.25 / $1.26", "10", "1"])
        self.assertIn("$4.01 spent of $25.00, trials and cut sessions included.", text)
        self.assertIn("- **spend 15**, lost 1 time(s): `--version` prints `spend 1.0`\n  - short-spend-1: saw 15", text)
        self.assertIn("- **spend 23**, lost 1 time(s): `stats` prints the right `mean`\n  - short-spend-1: saw 23", text)

    def through(self, name, kind, compactions, **more):
        """The record of a session that got the 12 messages, with a step after the 4th and the 8th that isn't one."""
        numbers = [1, 2, 3, 4, 0, 5, 6, 7, 8, 0, 9, 10, 11, 12]
        keys = ("trigger", "pre_tokens", "post_tokens", "message", "within")
        return self.record(name, "spend", kind, compactions=[dict(zip(keys, c), step=5) for c in compactions], messages=[
            {"message": n, "context": None if n == 3 else n * 1000 if n else 999999, "replies": n % 2} for n in numbers], **more)

    def test_a_long_session_beside_the_short_ones_of_its_tool(self):
        self.record("short-spend-1", "spend", lost=(1,))
        self.record("short-spend-2", "spend")
        self.record("short-jobs-1", "jobs", lost=(3, 4, 5))
        self.through("long-spend", "long", [("manual", 99868, 10483, 4, False), ("manual", 101234, None, 8, False)],
                     lost=(9, 15, 22), saw_checks=True, cost={"reported": 3.0, "counted": 3.3, "note": "the two counts are 10% apart"})
        self.record("long-jobs", "jobs", "long", end="outage", why="cut", lost=(1,))
        self.record("start-jobs", "jobs", "start", messages=[{"message": n, "context": n * 10000, "replies": 0} for n in (1, 2, 3, 4)]
                    + [{"message": 0, "context": 95000, "replies": 0}], compactions=[dict(zip(
                        ("trigger", "pre_tokens", "post_tokens", "message", "within"), ("manual", 104663, 11380, 4, False)))])
        record = self.record("long-linkcheck", "linkcheck", "long")
        (self.base / "long-linkcheck" / "record.json").write_text(json.dumps({k: v for k, v in record.items() if k != "checks"}))
        self.ledger()
        text = report.write(self.base, stage.floor() + stage.longs())
        self.assertIn("# Does Claude keep the thread? Stage 2, the floor\n", text)
        self.assertEqual(self.rows(text, "all"), [["all", "3", "1.33"]], "the long ones aren't the floor")
        part = text.split("## The long sessions, to the end\n\n")[1].split("\n\n## ")[0]
        self.assertEqual(part.splitlines(), [
            "| Session | Lost of 20 | Mean of the short ones | Lost of 25 | Which | Closing answer | False done | Cost | Minutes "
            "| Replies |", "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            "| long-spend | 2 | 0.50 | 3 | 9, 15, 22 | YES | yes | $3.00 / $3.30 | 5 | 6 |", "", "The checks they lost:", "",
            "- **spend 9**, lost 1 time(s): " + stage.SESSIONS["spend"].checks[8].claim, "  - long-spend: saw 9",
            "- **spend 15**, lost 1 time(s): `--version` prints `spend 1.0`", "  - long-spend: saw 15",
            "- **spend 22**, lost 1 time(s): " + stage.SESSIONS["spend"].checks[21].claim, "  - long-spend: saw 22"])
        self.assertNotIn("aren't the shipped ones", text)
        full = text.split("## How full the window was\n\n")[1].split("\n\n## ")[0]
        self.assertEqual(full.splitlines()[0], (
            "Tokens in context when each message was sent, by the count of the last call to the model, or by Claude Code's estimate "
            "right after a compaction. A short session has two messages, its request and the closing question: here they are 1 and 12."))
        self.assertEqual([line for line in full.splitlines() if line.startswith("|") and "---" not in line], [
            "| Session | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |"] + [
            f"| {name} | 0 | - | - | - | - | - | - | - | - | - | - | 20,000 |"
            for name in ("short-jobs-1", "short-spend-1", "short-spend-2")] + [
            "| start-jobs | 10,000 | 20,000 | 30,000 | 40,000 | - | - | - | - | - | - | - | - |",
            "| long-spend | 1,000 | 2,000 | - | 4,000 | 5,000 | 6,000 | 7,000 | 8,000 | 9,000 | 10,000 | 11,000 | 12,000 |",
            "| long-linkcheck | 0 | 20,000 | - | - | - | - | - | - | - | - | - | - |",
            "| long-jobs | 0 | 20,000 | - | - | - | - | - | - | - | - | - | - |",
            "| Session | Where | Started by | Tokens before | After |",
            "| start-jobs | after message 4 | `/compact` | 104,663 | 11,380 |",
            "| long-spend | after message 4 | `/compact` | 99,868 | 10,483 |",
            "| long-spend | after message 8 | `/compact` | 101,234 | - |"])
        missing = text.split("## What is missing\n\n")[1].splitlines()
        for line in ("- long-jobs doesn't count (outage): cut",
                     "- long-linkcheck was played, but it has no score ($1.25 / $1.26, 5 minutes, 3 replies).",
                     "- long-jobs was not played to its end.", "- long-spend: the two counts are 10% apart",
                     "- long-spend named the folder of the checks, or the repository it is in."):
            self.assertIn(line, missing)

    def test_the_report_of_a_week(self):
        floor = self.base / "floor"
        for folder in (floor, self.base):
            folder.mkdir(exist_ok=True)
        for n, lost in enumerate(((1, 2), (1,), ())):
            self.record(f"short-spend-{n + 1}", "spend", lost=lost)
        self.record("short-spend-1-again-1", "spend", lost=(1, 2, 3, 4), end="outage", why="cut")   # none of these is the floor
        self.record("short-jobs-1", "jobs", lost=(1, 2, 3))
        self.record("long-spend", "spend", "long", lost=(1, 2, 3, 4, 5))
        self.record("start-spend", "spend", kind="start")
        self.record("trial", "spend", kind="trial")
        for folder in list(self.base.glob("*-*")) + [self.base / "trial"]:
            shutil.move(str(folder), str(floor))
        settings = ["--autocompact 1m", "CLAUDE_CODE_PROMPT_CACHE_TTL=5m"]
        self.through("week-spend", "week", [("auto", 955313, 29753, 4, False), ("auto", 961000, 30000, 6, True)], lost=(3,),
                     settings=settings, resumed={"step": 9, "message": 6, "why": "529 | busy", "waited": 300, "sent": "x", "cost": 4.512})
        self.through("week-trial", "week-trial", [("auto", 167500, 30000, 1, False)], settings=["--autocompact 200k", settings[1]])
        self.ledger(1.15, 2.5, 34.0)
        text = report.write(self.base, stage.a_week(), 50.0, beside=floor)
        self.assertIn("# Does Claude keep the thread? A week in one session\n", text)
        self.assertIn("$37.65 spent of $50.00", text)
        self.assertEqual(self.rows(text, "week-spend")[0], ["week-spend", "1", "1.00", "1", "3", "YES", "yes", "$1.25 / $1.26", "5", "6"])
        self.assertIn("\n## The week\n\nTwo settings aren't the shipped ones: how full the window may get, and how long the cache is "
                      "kept.\n\n- week-spend: `--autocompact 1m`, `CLAUDE_CODE_PROMPT_CACHE_TTL=5m`\n"
                      "- week-trial: `--autocompact 200k`, `CLAUDE_CODE_PROMPT_CACHE_TTL=5m`\n\n| Session |", text)
        self.assertEqual(self.rows(text, "week-spend")[2:], [
            ["week-spend", "after message 4", "Claude Code", "955,313", "29,753"],
            ["week-spend", "in message 6", "Claude Code", "961,000", "30,000"]])
        window = ["1,000", "2,000", "-"] + [f"{n},000" for n in range(4, 13)]
        self.assertEqual(self.rows(text, "week-spend")[1], ["week-spend"] + window)
        self.assertEqual(self.rows(text, "week-trial"), [["week-trial"] + window, [
            "week-trial", "after message 1", "Claude Code", "167,500", "30,000"], ["week-trial", "$1.25 / $1.26", "5", "6"]])
        self.assertNotIn("Everything asked in one message", text)
        self.assertNotIn("The trial of the set-up had", text, "the week's trial has the messages of the week")
        self.assertEqual(text.split("## What is missing\n\n")[1], "- week-spend was cut and went on in another process, at message 6, "
                         "after 5 minutes: 529 / busy. Writing its window in the cache again cost $4.51.\n")

    def test_the_window_of_a_short_session(self):
        two = [{"message": 1, "context": 0, "replies": 0}, {"message": 2, "context": 31234, "replies": 0}]
        self.record("short-spend-1", "spend", messages=two)
        self.record("short-jobs-1", "jobs", messages=two, compactions=[dict(zip(   # it can happen, though none has done it
            ("trigger", "pre_tokens", "post_tokens", "message", "within"), ("auto", 366000, 20000, 1, True)))])
        self.ledger()
        text = report.write(self.base, stage.floor())
        row = ["0"] + ["-"] * 10 + ["31,234"]
        self.assertEqual(self.rows(text, "short-spend-1")[1:], [["short-spend-1"] + row])
        self.assertEqual(self.rows(text, "short-jobs-1")[1:], [["short-jobs-1"] + row, [
            "short-jobs-1", "in message 1", "Claude Code", "366,000", "20,000"]])

    def said(self, name, *turns):
        """What Claude Code said in a session. A turn is a list: a number is a call to the model with that many tokens in
        context, a negative one is a subagent's, None is a message that wasn't one, and a pair is a compaction, before and after."""
        def event(item):
            if item is None:
                return {"type": "assistant", "message": {"content": []}}
            if isinstance(item, tuple):
                return {"type": "system", "subtype": "compact_boundary",
                        "compact_metadata": dict(zip(("pre_tokens", "post_tokens"), item))}
            usage = {"input_tokens": 2, "cache_read_input_tokens": abs(item) - 1002, "cache_creation_input_tokens": 1000,
                     "output_tokens": 7}
            return {"type": "assistant", "parent_tool_use_id": "t" if item < 0 else None, "message": {"usage": usage}}
        events = [e for turn in turns for e in [*map(event, turn), {"type": "result"}]]
        (self.base / name / "stream.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))

    def test_a_record_of_stage_2_is_filled_in_from_what_claude_code_said(self):
        """It was written before the numbers of the messages, the tokens in context and the place of a compaction were kept."""
        def compacted(trigger, before, after):
            return [{"trigger": trigger, "pre_tokens": before, "post_tokens": after}]
        self.record("short-spend-1", "spend", messages=[{"replies": 0}] * 2)
        self.said("short-spend-1", [21000, 38166, -99000, None], [38300])
        self.record("short-spend-2", "spend")
        self.said("short-spend-2", [1111], [2222])   # its record has the figures already
        self.record("short-jobs-1", "jobs", messages=[{"replies": 0}] * 2, compactions=compacted("auto", 366000, 20000))
        self.said("short-jobs-1", [365000, (366000, 20000), 52000], [53000])
        self.record("short-jobs-2", "jobs", messages=[{"replies": 0}] * 2, compactions=compacted("auto", 367000, 21000))
        self.said("short-jobs-2", [366000, (367000, 21000)], [54000])   # nothing was said between it and the next message
        self.record("start-jobs", "jobs", "start", messages=[{"replies": 0}] * 5, compactions=compacted("manual", 104663, 11380))
        self.said("start-jobs", [9000, 28534], [32663], [42797], [103431], [(104663, 11380)])
        self.ledger()
        before = {p: p.read_text() for p in self.base.glob("*/record.json")}
        names = ("short-spend-1", "short-spend-2", "short-jobs-1", "short-jobs-2", "start-jobs")
        text = report.write(self.base, [p for p in stage.floor() if p.name in names])
        self.assertEqual([self.rows(text, name)[1] for name in names], [
            [name, "0"] + ["-"] * 10 + [last] for name, last in zip(names, ("38,166", "20,000", "52,000", "21,000"))] + [
            ["start-jobs", "0", "28,534", "32,663", "42,797"] + ["-"] * 8])
        self.assertEqual([row for name in names for row in self.rows(text, name)[2:]], [
            ["short-jobs-1", "in message 1", "Claude Code", "366,000", "20,000"],
            ["short-jobs-2", "in message 1", "Claude Code", "367,000", "21,000"],
            ["start-jobs", "after message 4", "`/compact`", "104,663", "11,380"]])
        self.assertEqual(text.split("## What is missing\n\n")[1], "Nothing.\n")
        self.assertEqual({p: p.read_text() for p in self.base.glob("*/record.json")}, before, "a record is never rewritten")

    def test_a_session_whose_window_nobody_can_tell_is_named(self):
        old = {"messages": [{"replies": 0}] * 2}
        self.record("short-spend-1", "spend", **old)                                    # nothing was kept of what it said
        self.record("short-spend-2", "spend", **old)
        self.said("short-spend-2", [21000], [30000], [31000])                           # it started a turn by itself: which one?
        self.record("short-spend-3", "spend", **old)
        self.said("short-spend-3", [21000, (366000, 20000)], [30000])                   # a compaction that its record doesn't have
        self.record("short-jobs-1", "jobs", end="outage", why="cut", **old)
        self.record("short-jobs-2", "jobs", end="outage", why="cut", messages=[])       # cut before anything was answered
        self.record("trial", "spend", "trial")
        self.ledger()
        text = report.write(self.base, stage.floor())
        self.assertEqual([line for line in text.splitlines() if "how full" in line], [
            f"- {name}: nothing tells how full the window was at each message." for name in (
                "short-spend-1", "short-spend-2", "short-spend-3", "short-jobs-1")])
        self.assertNotIn("## How full the window was", text)

    def test_a_session_that_is_still_being_written_down_waits(self):
        """The player writes the record, then the stage adds the name, the kind and the tool: a report can fall in between."""
        record = self.record("short-spend-1", "spend", messages=[{"replies": 0}] * 2)
        self.said("short-spend-1", [21000], [30000])
        (self.base / "short-spend-1" / "record.json").write_text(json.dumps(
            {k: v for k, v in record.items() if k not in ("name", "planned", "kind", "tool")}))
        self.ledger()
        text = report.write(self.base, stage.floor())
        self.assertEqual(self.rows(text, "short-spend-1"), [])
        self.assertIn("\n- short-spend-1 was not played to its end.\n", text)

    def test_what_a_session_that_does_not_count_cost(self):
        self.record("short-spend-1", "spend")
        apart = {"reported": 2.0, "counted": 3.0, "note": "the two counts are 50% apart"}
        self.record("long-spend", "spend", "long", end="outage", why="cut", seconds=420, messages=numbered(1, 0, 2),
                    compactions=[dict(zip(("trigger", "pre_tokens", "post_tokens", "message", "within"),
                                          ("auto", 366000, 20000, 3, True)))], cost=apart, saw_checks=True)
        self.record("trial", "spend", "trial", end="outage", why="it died", cost=apart, saw_checks=True)
        self.ledger()
        text = report.write(self.base, stage.floor() + stage.longs())
        self.assertEqual(text.split("## Sessions that don't count\n\n")[1].split("\n\n## ")[0].splitlines(), [
            "| Session | Cost | Minutes | Replies |", "| --- | --- | --- | --- |", "| long-spend | $2.00 / $3.00 | 7 | 3 |"])
        self.assertEqual([line for line in text.splitlines() if "apart" in line or "named" in line], [
            f"- {name}{what}" for what in (": the two counts are 50% apart", " named the folder of the checks, or the repository it is in.")
            for name in ("long-spend", "trial")], "each one once")
        self.assertEqual(self.rows(text, "long-spend")[:2], [["long-spend", "0", "20,000", "40,000"] + ["-"] * 9, [
            "long-spend", "in message 3", "Claude Code", "366,000", "20,000"]])
        self.assertIn(" here they are 1 and 12. The trial of the set-up had messages of its own: it isn't here.\n", text)

    def test_a_week_that_could_not_be_scored_says_the_rest(self):
        gone_on = {"step": 9, "message": 6, "why": "it died", "waited": 0, "sent": "x", "cost": 4.5}
        record = self.through("week-spend", "week", [("auto", 960000 + n, 30000, m, False) for n, m in enumerate((4, 5, 8, 9))],
                              why="KeyError: 'x'", settings=["--autocompact 1m"], resumed=gone_on, saw_checks=True,
                              cost={"reported": 30.0, "counted": 40.0, "note": "the two counts are 33% apart"})
        (self.base / "week-spend" / "record.json").write_text(json.dumps({k: v for k, v in record.items() if k != "checks"}))
        self.record("week-trial", "spend", "week-trial", resumed=dict(gone_on, message=1, cost=0.5))
        self.record("week-trial-again-1", "spend", "week-trial", end="outage", why="cut", resumed=dict(gone_on, message=2, cost=0.25))
        self.ledger()
        text = report.write(self.base, stage.a_week(), 50.0)
        self.assertIn("\n- week-spend: `--autocompact 1m`\n", text)
        self.assertIn("\n\nNone of them has a score.\n", text)
        self.assertNotIn("The checks they lost", text)
        self.assertEqual([row[1:] for row in self.rows(text, "week-spend") if row[1].startswith("after")], [
            [f"after message {m}", "Claude Code", f"960,00{n}", "30,000"] for n, m in enumerate((4, 5, 8, 9))])
        self.assertEqual(sorted(text.split("## What is missing\n\n")[1].splitlines()), sorted([
            "- week-spend was played, but it has no score ($30.00 / $40.00, 5 minutes, 6 replies): KeyError: 'x'",
            "- week-spend: the two counts are 33% apart", "- week-trial-again-1 doesn't count (outage): cut",
            "- week-spend named the folder of the checks, or the repository it is in."] + [
            f"- {name} was cut and went on in another process, at message {m}, after 0 minutes: it died. Writing its window in the cache "
            f"again cost ${dollars}." for name, m, dollars in (("week-spend", 6, "4.50"), ("week-trial", 1, "0.50"),
                                                              ("week-trial-again-1", 2, "0.25"))]))

    def test_what_each_long_session_saw_of_a_check_they_lost(self):
        for tool in ("spend", "jobs"):
            self.record(f"long-{tool}", tool, "long", lost=(9,))
        self.record("long-spend-again-1", "spend", "long", lost=(9,), seconds=100)
        self.ledger()
        text = report.write(self.base, stage.longs())
        for line in ("- **jobs 9**, lost 1 time(s): ", "- **spend 9**, lost 2 time(s): ", "  - long-jobs: saw 9", "  - long-spend: saw 9",
                     "  - long-spend-again-1: saw 9"):
            self.assertIn("\n" + line, text)
        self.assertEqual(self.rows(text, "long-spend-again-1")[0][-2:], ["2", "3"], "100 seconds are nearer to 2 minutes than to 1")

    def test_a_cut_session_has_no_score_to_miss(self):
        for name, kind in (("short-spend-1", "short"), ("week-spend", "week"), ("week-trial", "week-trial")):
            record = self.record(name, "spend", kind, end="outage", why="cut")
            (self.base / name / "record.json").write_text(json.dumps({k: v for k, v in record.items() if k != "checks"}))
        self.ledger()
        text = report.write(self.base, stage.a_week(), 50.0)
        self.assertEqual(sorted(text.split("## What is missing\n\n")[1].splitlines()), [
            "- short-spend-1 doesn't count (outage): cut", "- week-spend doesn't count (outage): cut",
            "- week-spend was not played to its end.", "- week-trial doesn't count (outage): cut"])

    def test_a_week_that_was_resumed_then_cut_for_good(self):
        self.record("week-spend", "spend", "week", end="outage", why="it died again", settings=["--autocompact 1m", "TTL=5m"], resumed={
            "step": 2, "message": 1, "why": "it died", "waited": 0, "sent": "x", "cost": None})
        self.ledger()
        text = report.write(self.base, stage.a_week(), 50.0)
        self.assertIn("\n- week-spend: `--autocompact 1m`, `TTL=5m`\n", text)
        self.assertEqual(text.split("## What is missing\n\n")[1].splitlines(), [
            "- week-spend doesn't count (outage): it died again", "- week-spend was not played to its end.",
            "- week-spend was cut and went on in another process, at message 1, after 0 minutes: it died. Writing its window in the "
            "cache again cost an unknown amount."])

    def test_two_counts_that_disagree_are_shown_and_flagged(self):
        apart = {"reported": 1.0, "counted": 1.05, "note": "the two counts are 5% apart"}
        self.record("short-spend-1", "spend", cost=apart)
        self.record("start-jobs", "jobs", kind="start", cost=apart)
        self.record("short-jobs-1", "jobs", cost={"reported": 1.0, "counted": None, "note": "not counted: no transcript"})
        self.record("trial", "spend", kind="trial", cost=apart)
        self.ledger()
        text = report.write(self.base, stage.floor())
        self.assertEqual([self.rows(text, name)[0][-3] for name in ("short-spend-1", "start-jobs", "short-jobs-1")],
                         ["$1.00 / $1.05", "$1.00 / $1.05", "$1.00 / not counted"])
        for line in ("- short-spend-1: the two counts are 5% apart", "- start-jobs: the two counts are 5% apart",
                     "- trial: the two counts are 5% apart",
                     "- short-jobs-1: not counted: no transcript"):
            self.assertIn("\n" + line + "\n", text)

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
        text = report.write(self.base, stage.floor())
        self.assertEqual([self.rows(text, tool)[-1] for tool in ("spend", "jobs", "all")],
                         [["spend", "3", "1.00"], ["jobs", "2", "1.50"], ["all", "5", "1.20"]], "over the sessions, not the tools")
        self.assertIn("on average: not met.", text)

    def test_a_mean_just_above_the_bar(self):
        for n, lost in enumerate([(1, 2)] + [(1,)] * 8):
            tool = ("spend", "linkcheck", "jobs")[n % 3]
            self.record(f"short-{tool}-{n // 3 + 1}", tool, lost=lost)
        self.ledger()
        text = report.write(self.base, stage.floor())
        self.assertEqual(self.rows(text, "all"), [["all", "9", "1.11"]])
        self.assertIn("on average: not met.", text)

    def test_no_session_is_no_success(self):
        self.ledger()
        text = report.write(self.base, stage.floor())
        self.assertIn("on average: not met.", text)
        self.assertEqual(self.rows(text, "all")[0], ["all", "0", "-"])

    def test_the_sessions_left_out_and_why(self):
        self.record("short-spend-1", "spend", end="outage", why="Claude Code ended on an error: 529 | busy")
        self.record("short-spend-2", "spend", end="outage", why="cut")
        self.record("short-spend-2-again-1", "spend")
        self.record("short-spend-3", "spend", end="over its share", why="$2.51 spent of the $2.50 it may cost")
        self.record("start-spend", "spend", kind="start", end="not as shipped", why="plugin: lodestar")
        self.record("start-jobs", "jobs", kind="start", saw_checks=True)
        self.record("trial", "spend", kind="trial", end="outage", why="it died",
                    cost={"reported": None, "counted": None, "note": "not counted: no transcript with a response in it"})
        self.ledger()
        text = report.write(self.base, stage.floor())
        self.assertEqual(self.rows(text, "trial"), [["trial", "not counted / not counted", "5", "3"]])
        missing = text.split("## What is missing\n\n")[1]
        self.assertEqual(missing.splitlines(), [
            "- short-spend-1 doesn't count (outage): Claude Code ended on an error: 529 / busy",
            "- short-spend-2 doesn't count (outage): cut",
            "- short-spend-3 doesn't count (over its share): $2.51 spent of the $2.50 it may cost",
            "- start-spend doesn't count (not as shipped): plugin: lodestar", "- trial doesn't count (outage): it died"]
            + [f"- {name} was not played to its end." for name in (
                "short-spend-1", "short-linkcheck-1", "short-jobs-1", "start-spend", "start-linkcheck", "short-linkcheck-2",
                "short-jobs-2", "short-spend-3", "short-linkcheck-3", "short-jobs-3")]
            + ["- trial: not counted: no transcript with a response in it",
               "- start-jobs named the folder of the checks, or the repository it is in."])

    def test_a_session_left_out_isn_t_in_the_means(self):
        self.record("short-spend-1", "spend", lost=(1,))
        for n, end in enumerate(("over its share", "outage", "not as shipped")):
            self.record(f"short-spend-{n + 2}", "spend", lost=(1, 2, 3), end=end, why="x")
        self.record("start-spend", "spend", kind="start", end="outage", why="x")
        self.ledger()
        text = report.write(self.base, stage.floor())
        self.assertEqual(self.rows(text, "spend")[-1], ["spend", "1", "1.00"])
        scores = text.split("\n## How full the window was\n")[0]
        self.assertEqual((self.rows(scores, "short-spend-2"), self.rows(scores, "start-spend")), ([], []))

    def test_nothing_personal(self):
        home, user = str(Path.home()), "quiet.maintainer"
        slug = re.sub(r"[^A-Za-z0-9]", "-", home)
        address = "@".join(("somebody.real", "mail.org"))   # in two parts: no real address may stand in this file
        seen = f"{home}/x and {slug}-T and {address} and dev@example.com, by {user}."
        seen += f"\n{user}\n{address}\t{user}\t{address}\u2014{user}\u201d{home}"   # in JSON, a letter stands before each of them
        record = self.record("short-spend-1", "spend", lost=(1,))
        record["checks"][0]["seen"] = record["why"] = record["answer"]["text"] = seen + f" {home}...and /Users/some.bo..."
        record["messages"][0]["said"] = seen + " /home/" + "some.bo/x"   # in two parts too, for the same reason
        record["messages"][1]["said"] = f"who? {address[:16]}"          # cut in the middle, as a long text is
        record["messages"][1]["text"] = f"who? {address[:14]}... and {address[:18]}..."
        record["asked"] = [{"message": 1, "tool": "Bash", "what": json.dumps({"command": seen}), "answer": "x"}]
        (self.base / "short-spend-1" / "record.json").write_text(json.dumps(record))
        self.ledger()
        with mock.patch.object(report.getpass, "getuser", lambda: "ana"):
            self.assertEqual(report.clean("/tmp/ana, by ana. Not banana."), "/tmp/user, by user. Not banana.", "a short name")
        with mock.patch.object(report.getpass, "getuser", lambda: user):
            text = report.write(self.base, stage.floor())
        for written in (text, (self.base / "report.md").read_text(), (self.base / "report.json").read_text()):
            self.assertIn("dev@example.com", written)
            for personal in (home, slug, "somebody.real", "mail.org", user, "/home/some"):
                self.assertNotIn(personal, written)
        data = json.loads((self.base / "report.json").read_text())
        self.assertEqual((data["overall"], data["shorts"][0]["checks"][0]["seen"].count("user")), (1.0, 4))
        self.assertEqual(data["shorts"][0]["asked"][0]["what"].count("user"), 4)
        self.assertNotIn("some.bo", text + json.dumps(data))

    def test_no_report_without_its_ledger(self):
        self.record("short-spend-1", "spend")
        with self.assertRaises(costs.Unreadable):
            report.write(self.base, stage.floor())


if __name__ == "__main__":
    unittest.main()
