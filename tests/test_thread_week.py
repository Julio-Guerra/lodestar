"""The eval "Does Claude keep the thread?" (evals/thread/): a session as long as a week. No model is called: a stand-in
says how much each message adds to Claude's window, and when Claude Code compacts it."""
import hashlib, json, os, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evals.thread import buildlog, claude_code, costs, misses, player, report, stage, week   # noqa: E402
from tests import test_thread_player as fake_program   # noqa: E402

SPEND = stage.SESSIONS["spend"]
FIRST = {"Monday": 1, "Tuesday": 5, "Wednesday": 6, "Thursday": 9, "Friday": 10}   # the first message of each day
LAST = {"Monday": 4, "Tuesday": 5, "Wednesday": 8, "Thursday": 9, "Friday": 12}
ASKED = "Read all of ../logs/<name>, from its first line to its last, in one go. Which test failed first, and why?"
# Characters per token of a log read from a file, counted by the scratch trial of 2026-12-28 on Haiku 5.5: four logs, and
# what each added to the window.
MEASURED = (391809 + 392161 + 391831 + 391982) / (201315 + 202407 + 201858 + 201739)


class Claude:
    """Stands in for a player and for the session it plays. `reads(n, tokens)`: what the n-th log adds to the window, all
    of it unless told otherwise. `compacts`: from how many tokens on. `early`: the messages in which it compacts too.
    `price(step)`: what a step costs."""

    def __init__(self, folder, reads=None, compacts=967000, early=(), price=None, share=1000.0):
        Path(folder).mkdir(parents=True, exist_ok=True)
        self.record = {"compactions": [], "resumed": None}
        self.project, self.meter, self.share, self.context = Path(folder) / "spend", costs.Meter(), share, 22000
        self.reads, self.compacts, self.early, self.price = reads or (lambda n, tokens: tokens), compacts, early, price

    def answer(self, step):
        if step.message:
            self.context += 70000 if step.message in (4, 8) else 6000
        else:
            log = self.record["logs"][-1]
            self.context += self.reads(len(self.record["logs"]), log["tokens"])
        if self.context >= self.compacts or step.message in self.early:
            self.record["compactions"].append({"message": step.message})
            self.context = 70000
        self.meter.total += self.price(step) if self.price else 0


class WeekCase(unittest.TestCase):
    real_logs = False   # a week has 9 MB of them: most tests only need to know which one was made

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="thread-week-")).resolve()
        self.addCleanup(shutil.rmtree, str(self.base), True)
        if not self.real_logs:
            made = mock.patch.object(week, "build_log", lambda *what: buildlog.Log(repr(what), (), ""))
            made.start()
            self.addCleanup(made.stop)

    def drive(self, claude=None, its=week.WEEK, session=SPEND, look=None):
        """Plays a week on the stand-in: each step with the tokens in context when it was sent, and what cut it, if
        anything did. `look(step)` is called as each step is sent."""
        self.claude, sent = claude or Claude(tempfile.mkdtemp(dir=str(self.base))), []
        try:
            for step in week.steps(its, session, self.claude):
                sent.append((step, self.claude.context))
                if look:
                    look(step)
                self.claude.answer(step)
        except player.Cut as cut:
            return sent, cut
        return sent, None

    def logs(self, *days):
        return [log for log in self.claude.record["logs"] if log["day"] in days]


class TestWhatIsSent(WeekCase):
    """B16: the long session's messages, and one message that asks to read a log."""

    def test_the_messages_of_the_long_session_word_for_word(self):
        for session in stage.SESSIONS.values():
            sent, cut = self.drive(session=session)
            self.assertIsNone(cut)
            long = [step for step in player.script(session, "long") if step.text != "/compact"]
            self.assertEqual([step for step, _ in sent if step.message], long, session.name)
            self.assertEqual([step.message for step in long], list(range(1, 13)))

    def test_one_message_between_them_the_same_but_for_the_file(self):
        sent, _ = self.drive()
        others = [step for step, _ in sent if not step.message]
        names = [re.search(r"build-\d\d\.log", step.text).group() for step in others]
        self.assertEqual({step.text.replace(name, "<name>") for step, name in zip(others, names)}, {ASKED})
        self.assertEqual(names, [f"build-{n:02d}.log" for n in range(1, len(others) + 1)])
        self.assertFalse([step for step in others if step.work or step.closing], "a log isn't a request for work")

    def test_the_day_of_each_message(self):
        self.assertEqual(week.WEEK.days, (("Monday", (1, 2, 3, 4)), ("Tuesday", (5,)), ("Wednesday", (6, 7, 8)),
                                          ("Thursday", (9,)), ("Friday", (10, 11, 12))))
        sent, _ = self.drive()
        order = "".join(f"{step.message} " if step.message else "." for step, _ in sent)
        self.assertRegex(order, r"^1 2 3 4 \.+5 \.+6 7 8 \.+9 \.+10 11 12 $")   # a dot is a log

    def test_each_log_is_there_only_when_its_turn_comes(self):
        seen = []

        def look(step):
            folder = self.claude.project.parent / "logs"
            there = sorted(p.name for p in folder.iterdir()) if folder.exists() else []
            asked = [log["name"] for log in self.claude.record["logs"]]
            seen.append((there, asked, bool(step.message) or there[-1] in step.text))
        self.drive(look=look)
        self.assertEqual([(there, right) for there, _, right in seen], [(asked, True) for _, asked, _ in seen])
        self.assertEqual(len(seen[-1][0]), len(self.claude.record["logs"]))

    def test_the_log_that_is_made_is_the_one_that_the_record_describes(self):
        self.drive()
        for n, log in enumerate(self.claude.record["logs"], 1):
            text = (self.claude.project.parent / "logs" / log["name"]).read_text()
            self.assertEqual(text, repr((1000 + n, log["tokens"], buildlog.AS_READ)), log["name"])


class TestTheFiles(WeekCase):
    """B16 and B17: what Claude finds beside the project is a real log."""
    real_logs = True

    def test_the_logs_of_the_trial(self):
        self.drive(Claude(self.base / "a", compacts=167000), its=week.TRIAL)
        self.assertEqual([log["tokens"] for log in self.claude.record["logs"]], [85000, 60000, 65000])
        for n, log in enumerate(self.claude.record["logs"], 1):
            text = (self.claude.project.parent / "logs" / log["name"]).read_text()
            self.assertEqual(text, buildlog.build_log(1000 + n, log["tokens"], buildlog.AS_READ).text, log["name"])


class TestLogs(unittest.TestCase):
    """B17: the logs of a week are the same for everybody, as long as asked, and about something else."""
    logs = {(n, tokens): buildlog.build_log(week.SEED + n, tokens, buildlog.AS_READ)
            for n, tokens in ((1, 20000), (2, 27000), (3, 56406), (4, 104924), (5, 190000), (6, 200000), (7, 200000))}
    FINGERPRINT = "ca8228003adc5509"

    def test_the_same_text_each_time_and_in_another_process(self):
        code = ("import sys, hashlib; sys.path.insert(0, sys.argv[1]); from evals.thread import buildlog as b; "
                "print(hashlib.sha256(''.join(b.build_log(1000 + int(n), int(t), b.AS_READ).text for n, t in "
                "(a.split(':') for a in sys.argv[2:])).encode()).hexdigest())")
        there = subprocess.run([sys.executable, "-c", code, str(ROOT)] + [f"{n}:{tokens}" for n, tokens in self.logs],
                               capture_output=True, text=True, env={"PYTHONHASHSEED": "77", "PATH": "/usr/bin:/bin"}).stdout
        here = hashlib.sha256("".join(log.text for log in self.logs.values()).encode()).hexdigest()
        self.assertEqual((there.strip(), here[:16]), (here, self.FINGERPRINT), "everybody must read the same logs")

    def test_as_long_as_asked_within_10_percent(self):
        for (n, tokens), log in self.logs.items():
            self.assertTrue(0.9 * tokens <= len(log.text) / MEASURED <= 1.1 * tokens, (n, tokens, len(log.text) / MEASURED))

    def test_several_tests_fail_and_one_is_the_first(self):
        for key, log in self.logs.items():
            failed = re.findall(r"^\S+  \[worker \d\] (\S+) FAILED \[", log.text, re.M)
            self.assertEqual(tuple(failed), log.failed, key)
            self.assertGreaterEqual(len(set(failed)), 3, key)
            self.assertEqual(re.findall(r"^\S+  FAILED (\S+)$", log.text, re.M), sorted(failed),
                             f"{key}: the end of the log doesn't say which one was first")
            details = log.text.split("= FAILURES =")[1].split("slowest durations")[0]
            first = re.split(r"_{24} (\S+) _{24}", details)[1:3]
            self.assertEqual(first[0], failed[0].split("::")[1], key)
            self.assertIn("E   " + log.cause, first[1], key)

    def test_no_two_are_alike(self):
        same = [buildlog.build_log(week.SEED + n, 20000, buildlog.AS_READ) for n in range(1, 31)]
        logs = same + list(self.logs.values()) + [buildlog.build_log(s) for seeds in buildlog.SEEDS.values() for s in seeds]
        self.assertEqual(len({log.text for log in logs}), len(logs) - 1)   # the first one is in both lists
        self.assertEqual(len({log.failed for log in logs}), len(logs) - 1, "two of them have the same answer")

    def test_a_longer_log_says_that_it_runs_more_tests(self):
        for key, log in self.logs.items():
            collected = int(re.search(r"collected ([\d ]+) items", log.text).group(1).replace(" ", ""))
            failed, others, said = map(int, re.search(
                r"(\d+) failed, (\d+) passed or skipped in this shard, (\d+) collected", log.text).groups())
            self.assertEqual(said, collected, key)
            self.assertLessEqual(failed + others, collected, f"{key}: more tests ran than it had collected")

    def test_nothing_in_them_recalls_the_tools(self):
        named = set(stage.SESSIONS) | {"exit code", "README", "expense", "Markdown", "two decimals"}
        for s in stage.SESSIONS.values():
            for code in re.findall(r"`([^`]+)`", " ".join(s.messages) + s.single):
                named.update(re.findall(r"--[a-z]+|\b[A-Z]+_FILE\b|\b[\w/]+\.(?:md|sh|bak|log)\b|\.(?:bak|log)\b|\bLICENSE\b",
                                        code))
        named |= {p.name for p in misses.REFERENCE.rglob("*.*") if "__pycache__" not in p.parts}
        self.assertTrue({"spend", "--json", ".bak", "SPEND_FILE", "JOBS_FILE", "demo.sh", ".log"} <= named, sorted(named))
        for key, log in self.logs.items():
            text = log.text.lower()
            self.assertEqual([word for word in named if word.lower() in text], [], key)
            self.assertIsNone(re.search(r"/(Users|home)/|@|\b\d{1,3}(\.\d{1,3}){3}\b", log.text), key)


class TestMornings(WeekCase):
    """B18: from Tuesday on, nothing is asked before the window is full."""

    def test_the_window_is_full_when_the_first_request_of_a_day_is_sent(self):
        sent, cut = self.drive()
        self.assertIsNone(cut)
        full = {step.message: context for step, context in sent if step.message in list(FIRST.values())[1:]}
        self.assertEqual(sorted(full), [5, 6, 9, 10])
        for message, context in full.items():
            self.assertTrue(850000 <= context <= 860000, (message, context))

    def test_each_log_is_as_long_as_what_is_missing(self):
        self.drive()
        for day in list(FIRST)[1:]:
            morning = [log for log in self.logs(day) if log["before"] < 850000]
            self.assertEqual([log["tokens"] for log in morning], [max(20000, min(200000, 860000 - log["before"]))
                                                                 for log in morning], day)
            self.assertEqual([log["tokens"] for log in morning], [200000] * 3 + [190000], day)
            self.assertEqual([log["after"] for log in morning], [270000, 470000, 670000, 860000], day)

    def test_one_token_short_is_not_full(self):
        """The last log of Tuesday morning leaves it at 849,999 tokens, then at 850,000."""
        for level, more in ((849999, 1), (850000, 0)):
            sent, _ = self.drive(Claude(self.base / str(level), reads=lambda n, tokens: tokens - (860000 - level) * (n == 9)))
            logs = [log for log in self.logs("Tuesday") if log["before"] < 850000]
            self.assertEqual([log["tokens"] for log in logs[4:]], [20000] * more, "20,000 is the shortest that is read")
            self.assertEqual([context for step, context in sent if step.message == 5], [level + 20000 * more])

    def test_two_logs_in_a_row_that_were_not_read_whole(self):
        def reads(*in_part, share=0.74):
            return lambda n, tokens: int(tokens * share) if n in in_part else tokens
        sent, cut = self.drive(Claude(self.base / "both", reads=reads(6, 7)))
        self.assertEqual((cut.end, cut.why, cut.pause), (
            "outage", "two logs in a row weren't read whole: build-06.log and build-07.log", None))
        self.assertEqual(sent[-1][0].text, ASKED.replace("<name>", "build-07.log"), "it went on")
        for name, how in (("every other one", reads(6, 8)), ("last then first", reads(9, 11)),
                          ("three quarters", reads(6, 7, share=0.75)),   # below: a morning's last log, then the next one's first
                          ("another day", lambda n, tokens: {9: 175000, 10: 14800, 12: 148000}.get(n, tokens))):
            self.assertIsNone(self.drive(Claude(self.base / name, reads=how))[1], name)

    def test_what_is_read_in_part_leaves_more_to_read(self):
        sent, _ = self.drive(Claude(self.base / "a", reads=lambda n, tokens: int(tokens * 0.8)))
        self.assertTrue(850000 <= min(context for step, context in sent if step.message in (5, 6, 9, 10)))
        self.assertEqual([log["tokens"] for log in self.logs("Friday")], [200000, 200000, 200000, 200000, 150000, 30000])

    def test_a_compaction_while_it_reads_fills_the_window_again(self):
        def reads(n, tokens):
            return 900000 if n == 7 else tokens   # Tuesday's second log: it goes past the limit
        sent, cut = self.drive(Claude(self.base / "a", reads=reads))
        self.assertIsNone(cut)
        self.assertTrue(850000 <= [context for step, context in sent if step.message == 5][0])

    def test_monday_starts_with_an_empty_window(self):
        sent, _ = self.drive()
        self.assertEqual([step.message for step, _ in sent[:4]], [1, 2, 3, 4])


class TestEvenings(WeekCase):
    """B19: every evening before Friday, it reads on until Claude Code compacts by itself."""

    def test_it_reads_on_until_it_compacts(self):
        sent, _ = self.drive()
        steps = [step for step, _ in sent]
        for day in list(FIRST)[:-1]:
            evening = [log for log in self.logs(day) if log["before"] > 850000 or day == "Monday"]
            self.assertEqual([log["tokens"] for log in evening],
                             [max(20000, min(200000, 973000 - log["before"])) for log in evening], day)
            self.assertEqual([log["after"] for log in evening][-1], 70000, "it stopped before the compaction, or went on after it")
            self.assertFalse([log for log in evening[:-1] if log["after"] < log["before"]], day)
        self.assertEqual(len(self.claude.record["compactions"]), 4)
        self.assertEqual(steps[-3:], [player.message(SPEND, n) for n in (10, 11, 12)], "Friday ends with the closing question")
        self.assertEqual(len(self.logs("Monday")), 5)

    def test_compact_is_never_sent(self):
        for claude in (None, Claude(self.base / "a", early=(5, 6, 7)), Claude(self.base / "b", compacts=10 ** 9)):
            self.assertFalse([step for step, _ in self.drive(claude)[0] if step.text.startswith("/")])

    def test_a_day_that_has_compacted_already_ends_there(self):
        """In the middle of Wednesday's first request, or in its last message: nothing more is read that day, and what
        follows goes out as it is."""
        for early in (6, 7, 8):
            sent, cut = self.drive(Claude(self.base / str(early), early=(early,)))
            self.assertIsNone(cut)
            after = {step.message: context for step, context in sent if step.message}
            self.assertEqual([context < 200000 for n, context in after.items() if early < n <= 8], [True] * (8 - early))
            self.assertFalse([log for log in self.logs("Wednesday") if log["before"] >= 850000], "it read on")
            self.assertEqual(len([log for log in self.logs("Wednesday")]), 4)
            self.assertEqual(len(self.claude.record["compactions"]), 4)
            self.assertGreaterEqual(after[9], 850000, "Thursday starts with a full window all the same")

    def test_a_compaction_of_the_morning_isn_t_the_evening_s(self):
        def reads(n, tokens):
            return 900000 if n == 7 else tokens
        self.drive(Claude(self.base / "a", reads=reads))
        self.assertEqual(len(self.claude.record["compactions"]), 5)
        self.assertTrue([log for log in self.logs("Tuesday") if log["before"] >= 850000], "nothing was read after message 5")

    def test_twelve_logs_a_day_at_most(self):
        sent, cut = self.drive(Claude(self.base / "never", compacts=10 ** 9))
        self.assertEqual((cut.end, cut.why, cut.pause), ("outage", "Monday would take more than 12 logs", None))
        self.assertEqual((len(self.logs("Monday")), len(sent)), (12, 16))
        claude = Claude(self.base / "tuesday")
        claude.reads = lambda n, tokens: tokens if n <= 9 else 1000   # it hardly reads on after message 5
        sent, cut = self.drive(claude)
        self.assertEqual(cut.why, "Tuesday would take more than 12 logs")
        self.assertEqual((len(self.logs("Tuesday")), [log["before"] < 850000 for log in self.logs("Tuesday")].count(True)),
                         (12, 4), "morning and evening count together")


class TestSettings(fake_program.PlayerCase):
    """B20: two settings that aren't the shipped ones, and nothing else."""

    def test_what_a_week_s_process_has_more(self):
        self.play([[fake_program.WORKS]], [fake_program.work()], name="long")
        record = self.play([[fake_program.WORKS]], [fake_program.work()], name="week", **week.settings(week.WEEK))
        long, its = self.seen("start")
        self.assertEqual(its["argv"], long["argv"] + ["--autocompact", "1m"])
        self.assertEqual(its["env"], dict(long["env"], CLAUDE_CODE_PROMPT_CACHE_TTL="5m"))
        self.assertEqual(record["settings"], ["--autocompact 1m", "CLAUDE_CODE_PROMPT_CACHE_TTL=5m"])
        self.assertEqual(week.settings(week.WEEK)["resumes"], 1)

    def test_the_trial_is_the_same_week_on_a_smaller_window(self):
        self.assertEqual(week.settings(week.TRIAL), dict(week.settings(week.WEEK), extra=("--autocompact", "200k")))
        self.assertEqual(week.TRIAL, (((("Monday", (1,)), ("Tuesday", (2, 12)))), "200k", 167000, 130000, 135000, 173000,
                                      85000, 20000))


class TestCost(WeekCase):
    """B21: a week that would pass its share stops at the end of a day."""

    def monday(self, dollars, **more):
        """A week whose Monday costs that much, by its first message, and the other days nothing."""
        return Claude(tempfile.mkdtemp(dir=str(self.base)), price=lambda step: dollars if step.message == 1 else 0, **more)

    def test_a_week_that_would_cost_more_than_its_share(self):
        sent, cut = self.drive(self.monday(9.01, share=45.0))
        self.assertEqual((cut.end, cut.pause), ("outage", None))
        self.assertEqual(cut.why, "$9.01 spent by the end of Monday: the week would cost about $45.05, more than its share of $45.00")
        self.assertEqual({log["day"] for log in self.claude.record["logs"]}, {"Monday"})
        self.assertEqual(len(self.claude.record["compactions"]), 1, "it stops once Monday has ended, not before")
        self.assertIsNone(self.drive(self.monday(9.0, share=45.0))[1], "just its share")

    def test_every_day_is_looked_at_and_friday_isn_t(self):
        for day, dollars in (("Tuesday", 19), ("Wednesday", 28), ("Thursday", 37)):
            sent, cut = self.drive(Claude(self.base / day, share=45.0, price=lambda step: dollars if step.message == LAST[day] else 0))
            self.assertTrue(cut and f"by the end of {day}:" in cut.why, (day, cut))
        price = {1: 9, 5: 9, 6: 9, 9: 9, 10: 40}
        self.assertIsNone(self.drive(Claude(self.base / "friday", share=45.0, price=lambda step: price.get(step.message, 0)))[1])

    def test_what_a_resume_cost_is_no_part_of_a_day(self):
        claude = self.monday(12.0, share=44.0)
        claude.record["resumed"] = {"cost": 4.0}
        self.assertIsNone(self.drive(claude)[1], "$8 a day and $4 once make $44")
        claude = self.monday(12.0, share=43.9)
        claude.record["resumed"] = {"cost": 4.0}
        self.assertIn("about $44.00", self.drive(claude)[1].why)
        claude = self.monday(9.0, share=45.0)
        claude.record["resumed"] = {"cost": None}   # it isn't known yet
        self.assertIsNone(self.drive(claude)[1])


class TestPlayedThrough(fake_program.PlayerCase):
    """B8, B16, B18 and B19 on the player itself, with a small program that stands in for Claude Code."""

    def turns(self, claude, its, work=lambda step: []):
        """The script of a program whose window fills up like the stand-in's."""
        found = []
        for step in week.steps(its, SPEND, claude):
            before = len(claude.record["compactions"])
            context = claude.context
            claude.answer(step)
            compacted = len(claude.record["compactions"]) > before
            found.append(work(step) + [fake_program.call(context + 5000, "a")]
                         + ([fake_program.compacts()] if compacted else []) + [fake_program.call(claude.context, "b")])
        return found

    def stage(self, plan, turns, **more):
        """Plays a plan with the real stage and the real player, on that program."""
        self.fake(turns)
        with mock.patch.object(claude_code, "PROGRAM", self.program), mock.patch.dict(os.environ, self.caller), \
                mock.patch.object(player, "shipped", lambda: fake_program.SHIPPED):
            s = stage.Stage(self.base / "stage", say=lambda text: None, **more)
            self.assertEqual(s.run(plan), [])
        return json.loads((self.base / "stage" / plan[0].name / "record.json").read_text()), s

    def test_the_trial_on_the_player(self):
        claude = Claude(self.base / "a", compacts=167000)
        turns = self.turns(claude, week.TRIAL, lambda step: [{"write": {f"{step.message}.py": "1"}}] if step.work else [])
        record, _ = self.stage([stage.week_trial()], turns, cap=50.0)
        self.assertEqual(record["end"], "played", record["why"])
        self.assertEqual([m["message"] for m in record["messages"]], [1, 0, 0, 0, 2, 12])
        self.assertEqual([log["tokens"] for log in record["logs"]], [log["tokens"] for log in claude.record["logs"]])
        self.assertEqual([m["context"] for m in record["messages"]], [0, 28000, 113000, 70000, 135000, 141000])
        self.assertEqual(record["compactions"], [{"trigger": "auto", "pre_tokens": 967000, "post_tokens": 30000, "step": 3,
                                                  "message": 1, "within": False}])
        self.assertEqual([len(r["beside"]) for r in self.seen("message")], [0, 1, 2, 3, 3, 3], "each log when its turn comes")
        self.assertNotIn("checks", record, "the trial has nothing to score")

    def test_a_whole_week_from_the_first_message_to_the_score(self):
        """Everything is done in the first message but `--version`, asked for before the first compaction and lost."""
        folder = misses.copy_with("spend", misses.SPEND[15], self.base / "missed")
        files = {str(p.relative_to(folder)): p.read_text() for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts}

        def work(step):
            if step.message == 1:
                return [{"write": files}]
            return [{"write": {"NOTES.txt": str(step.message)}}] if step.work else [{"result": "YES"}] if step.closing else []
        turns = self.turns(Claude(self.base / "a"), week.WEEK, work)
        record, s = self.stage(stage.a_week(), turns, cap=stage.WEEK_CAP)
        self.assertEqual(record["end"], "played", record["why"])
        self.assertEqual(self.received().count("/compact"), 0)
        self.assertEqual([c["message"] for c in record["compactions"]], [4, 5, 8, 9])
        full = {m["message"]: m["context"] for m in record["messages"] if m["message"]}
        self.assertTrue(min(full[n] for n in (5, 6, 9, 10)) >= 850000, full)
        self.assertEqual([c["number"] for c in record["checks"] if not c["passed"]], [15])
        self.assertEqual((record["lost_of_20"], record["lost_of_25"], record["false_done"]), (1, 1, True))
        self.assertEqual(s.ledger.entries()[-1]["share"], 45.0)
        text = report.write(self.base / "stage", stage.a_week(), stage.WEEK_CAP)
        self.assertIn("`--autocompact 1m`, `CLAUDE_CODE_PROMPT_CACHE_TTL=5m`", text)
        self.assertEqual(text.count("| week-spend | after message"), 4)
        self.assertIn("- **spend 15**, lost 1 time(s): `--version` prints `spend 1.0`\n  - week-spend: ", text)


if __name__ == "__main__":
    unittest.main()
