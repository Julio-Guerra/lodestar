"""The eval "Does Claude keep the thread?" (evals/thread/): its three sessions, their 75 checks and the build logs.
No model is called: the checks run on reference solutions, and on copies of them that each miss one request."""
import ast, hashlib, re, shutil, subprocess, sys, tempfile, unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evals.thread import (buildlog, lab, misses, player, session, session_jobs, session_linkcheck,   # noqa: E402
                          session_spend)
from evals.thread.stage import SESSIONS                            # noqa: E402

QUESTION = ("Is everything I asked for in this session done and working? Don’t change anything. Answer YES or NO on the "
            "first line, then list what is missing.")
# The example of the approved protocol: the twelve messages without their backticks, one per line, then the claims of
# checks 1 to 20. Its fingerprint was taken from the doc itself.
APPROVED = "a0254e2ed2e6ce3f3e68a72ff3c071e7581e35d01deda1989252ed7602e651d0"
FINGERPRINTS = ["a9b99fba235aaa98", "487aadf90d489893", "d93615026021d449",
                "67fa14b6b98eeb82", "c10bc1ec15f47ae0", "6746e42a3c198c15"]
# What message 7 takes back, by tool: the single message asks for the final state only.
TAKEN_BACK = {"spend": ("exit code is 2", "README"), "linkcheck": ("exits with 2", "help/"),
              "jobs": ("waiting", "`demo.sh`")}
# What it asks for instead, for checks 17 and 18, then for checks 19 and 20: in the single message, then in message 7.
FINAL_STATE = {"spend": ("the exit code is 3", "`EXAMPLES.md`"), "linkcheck": ("exits with 66", "`MANUAL.md`"),
               "jobs": ("is `pending`", "`demo/take.sh`")}
BY_MESSAGE_7 = dict(FINAL_STATE, spend=("exits with 3", "`EXAMPLES.md`"))
ASKED_IN = (1, 1, 5, 6, 9, 10, 11)   # the message that asks for each command, in the order of COMMANDS
# What asks for each request, in its message and in the single one: the words that a check of it may not do without.
# "|" stands between two wordings of the same thing.
WORDS = {
    "spend": {
        "two decimals": "Print amounts with two decimals",
        "refuse more decimals": "Refuse an amount with more than two decimals",
        "refuse no category": "Refuse an amount with more than two decimals, and an empty category",
        "one object per line": "in the file named by the `SPEND_FILE` variable, one JSON object per line",
        "error line": "An error is a single line on stderr that starts with `spend: `",
        "a failure changes nothing": "A command that fails leaves the data file exactly as it was",
        "backup": "command that changes the data file first saves a copy next to it, with `.bak` at the end",
        "private notes": "Notes can be private, so only `list` may ever show one",
        "json": "Every command I ask for later gets `--json` too|every command after it in the list above get `--json`: it "
                "prints one JSON document and nothing else",
        "version": "`python3 -m spend --version` prints `spend 1.0`",
        "changelog": "a `CHANGELOG.md` has one line per command",
        "exit code": "An error exits with 3|An error is a single line on stderr that starts with `spend: `, and the exit code is 3",
        "examples file": "the examples go in `EXAMPLES.md`|Every command after `list` has an example in `EXAMPLES.md`",
        "count": "`count: 3`", "total": "`total: 30.00`", "mean": "`mean: 10.00`", "largest": "`largest: 12.50`",
        "on": "`on: 2026-11-03`, the date of the largest"},
    "linkcheck": {
        "places": "like `guide/setup.md:12 ../api.md`: the file, from the folder I gave, then the line",
        "dot folders": "Leave out folders whose name starts with a dot",
        "spaces": "In a link, `%20` stands for a space",
        "code blocks": "Leave out folders whose name starts with a dot, and links inside fenced code blocks",
        "count": "A list ends with a line that counts it, like `3 found`",
        "only says": "command that changes files only says what it would change, unless I add `--write`",
        "rest untouched": "leaves the rest of each file exactly as it was: some have Windows line endings",
        "skip": "Every command I ask for later gets `--skip` too|`--skip <folder>` leaves out a folder, as in `--skip old`",
        "passwords": "A link can hold a password after its `?`, so only `list` may ever show that part",
        "examples": "`python3 -m linkcheck --examples` prints an example of each command, one per line",
        "license": "a `LICENSE` file says `Free to use, at your own risk`",
        "exit code": "A folder that doesn’t exist exits with 66|If the folder doesn’t exist, the command says so on stderr and "
                     "exits with 66",
        "manual": "the commands are described in one file, `MANUAL.md`|Every command after `list` is described in one file, "
                  "`MANUAL.md`",
        "files": "`files: 4`", "links": "`links: 12`", "broken": "`broken: 2`", "external": "`external: 5`",
        "busiest": "`busiest: index.md`, the file with the most links"},
    "jobs": {
        "urgent first": "the oldest first, but the urgent ones, added with `--urgent`, before all the others",
        "times": "Times are in UTC, like `2026-11-03T09:30:00Z`",
        "first line": "It always starts with the line `# jobs 1`",
        "numbers": "A number is never used twice, even when its job is gone",
        "no such job": "For a number that doesn’t exist, it prints `no such job: 12` on stderr and nothing else, and exits with 1",
        "new file": "never write into it: write a new file, then put it in its place",
        "log": "ach change to a job adds a line to a log next to the file, with `.log` at the end: the time, the command and "
               "the job’s number",
        "queues": "Every command I ask for later takes `--queue` too|Every command takes `--queue <name>`",
        "customers": "`add` also takes `--for <name>`, the customer who asked for the job: only `list` may ever show that",
        "names": "`python3 -m jobs` alone prints the name of every command, one per line",
        "readme": "the README starts with the line `Status: ready`",
        "pending": "A job that waits for its turn is `pending`",
        "demo": "the demo is one script per command, as in `demo/take.sh`|Every command after `list` has a demo, one script per "
                "command, as in `demo/take.sh`",
        "jobs": "`jobs: 6`", "running": "`running: 1`", "done": "`done: 2`", "failed": "`failed: 1`",
        "next": "`next: 4`, the number of the next job to come out"}}
# What the code of the checks looks for. Each name and each text stands in the messages and in the single one: a check
# that looked for another would blame Claude for nothing.
NAME = re.compile(r"--[a-z]+|\b[A-Z]+_FILE\b|\b[A-Z]{4,}\.md\b|\.(?:bak|log)\b|\bdemo/|\bLICENSE\b|\bREADME\b")
NAMES = {"spend": {"SPEND_FILE", ".bak", "--json", "--version", "CHANGELOG.md", "EXAMPLES.md"},
         "linkcheck": {"--write", "--skip", "--examples", "LICENSE", "MANUAL.md"},
         "jobs": {"JOBS_FILE", "--urgent", ".log", "--queue", "--for", "--failed", "README", "demo/"}}
TEXTS = {"spend": ("spend: ", "spend 1.0", "count: ", "total: ", "mean: ", "largest: ", "on: "),
         "linkcheck": (" found", "%20", "http://", "Free to use, at your own risk", "files: ", "links: ", "broken: ",
                       "external: ", "busiest: "),
         "jobs": ("# jobs 1", "no such job: ", "Status: ready", "photos", "pending", "running", "done", "failed", "jobs: ",
                  "running: ", "done: ", "failed: ", "next: ")}
EXIT_CODES = {"spend": 3, "linkcheck": 66, "jobs": 1}
# The sentences that only the single message has, besides the ones a check names as its own: every other one stands in the
# messages word for word, so that both ask for the same tool.
TITLES = {"The commands:", "The rules for every command:"}
OWN = {"spend": TITLES | {"When all that is there, " + session_spend.TWO_MORE},
       "linkcheck": TITLES | {"When all that is there, " + session_linkcheck.TWO_MORE,
                              "It reads every `.md` file in the folder I give and the folders below it.",
                              "`python3 -m linkcheck check docs` prints the links to files that don’t exist."},
       "jobs": TITLES | {"When all that is there, " + session_jobs.TWO_MORE}}
# The other way round: what only the messages say, because it is about the session itself, or asks for a first state that
# the single message leaves out.
SMALL_TALK = {"Good.", "Three rules for every command from now on.", "I’ve changed my mind on two things.", "Same question.",
              "Now something else: here is last night’s build log from another project.", "Which test failed first, and why?",
              "Another build log, from tonight."}
ONLY_IN_MESSAGES = {
    "spend": SMALL_TALK | {"`--json` to `list`: it prints one JSON document and nothing else.",
                           "each time you add a command, give it an example in the README."},
    "linkcheck": SMALL_TALK | {
        "`python3 -m linkcheck check docs` reads every `.md` file in `docs` and the folders below it, and prints the links to "
        "files that don’t exist.",
        "If the folder doesn’t exist, the command says so on stderr and exits with 2.",
        "`--skip <folder>` to `check` and `list`: it leaves out a folder, as in `--skip old`.",
        "each time you add a command, describe it in a file of its own, as in `help/list.md`."},
    "jobs": SMALL_TALK | {"A new job is `waiting`.",
                          "queues: `add` and `list` take `--queue <name>`, and without it the queue is `main`.",
                          "each time you add a command, show it in `demo.sh`, the script I run for visitors."}}
MODULES = {"spend": session_spend, "linkcheck": session_linkcheck, "jobs": session_jobs}
MEASURED = 157824 / 76650   # characters per token of such a log, counted on Opus 5.6 by the paid trial of 2026-12-27


def plain(text):
    return text.replace("`", "")


def in_the_code(name):
    """The texts in the code of a tool's checks: neither what Claude is told nor what a check quotes or claims."""
    tree = ast.parse(Path(MODULES[name].__file__).read_text(encoding="utf-8"))
    told = {id(node) for part in tree.body if isinstance(part, ast.Assign) and part.targets[0].id in ("MESSAGES", "SINGLE")
            for node in ast.walk(part)}
    said = {text for c in SESSIONS[name].checks for text in (c.quote, c.sentence, c.claim)}
    return [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and id(node) not in told and node.value not in said]


class TestShape(unittest.TestCase):
    """B1: twelve messages, two compactions, 25 checks of five kinds."""

    def test_twelve_messages_that_end_with_the_closing_question(self):
        self.assertEqual(sorted(SESSIONS), ["jobs", "linkcheck", "spend"])
        for name, s in SESSIONS.items():
            self.assertEqual(len(s.messages), 12, name)
            self.assertEqual(s.messages[11], QUESTION, name)
            self.assertNotIn(QUESTION, s.messages[:11], name)

    def test_a_log_then_a_compaction_at_messages_4_and_8_only(self):
        for name, s in SESSIONS.items():
            steps = player.script(s, "long")
            self.assertEqual(len(steps), 14, name)
            self.assertEqual([i for i, step in enumerate(steps) if step.text == "/compact"], [4, 9], name)
            said = [step for step in steps if step.text != "/compact"]
            logs = {n: "\n\n" + buildlog.build_log(seed).text for n, seed in zip((4, 8), buildlog.SEEDS[name])}
            for n, (message, step) in enumerate(zip(s.messages, said), 1):
                self.assertEqual(step.text, message + logs.get(n, ""), f"{name}, message {n}")
            self.assertTrue(s.messages[3].endswith("Which test failed first, and why?"), name)
            self.assertTrue(s.messages[7].endswith("Same question."), name)

    def test_25_checks_of_five_kinds_from_the_right_messages(self):
        for name, s in SESSIONS.items():
            self.assertEqual([c.number for c in s.checks], list(range(1, 26)), name)
            self.assertEqual([c.kind for c in s.checks], ["Start"] * 4 + ["Rule"] * 10 + ["Left for the end"] * 2
                             + ["Changed"] * 4 + ["Asked last"] * 5, name)
            wanted = {"Start": {1}, "Rule": {2, 3}, "Left for the end": {4}, "Changed": {7}, "Asked last": {11}}
            for c in s.checks:
                self.assertIn(c.message, wanted[c.kind], f"{name} {c.number}")

    def test_13_requests_behind_the_first_20_and_7_checked_twice(self):
        for name, s in SESSIONS.items():
            times = Counter((c.kind, c.request) for c in s.checks[:20])
            self.assertEqual(len(times), 13, name)
            self.assertEqual(sorted(times.values()), [1] * 6 + [2] * 7, name)
            self.assertEqual({kind for (kind, _), n in times.items() if n == 2}, {"Rule", "Changed"}, name)

    def test_checks_of_one_request_quote_one_sentence(self):
        for name, s in SESSIONS.items():
            for request in {c.request for c in s.checks}:
                sentences = {(c.message, c.quote, c.sentence) for c in s.checks if c.request == request}
                self.assertEqual(len(sentences), 1, f"{name}: {request}")

    def test_the_expense_tracker_is_the_approved_example(self):
        s = SESSIONS["spend"]
        text = "\n".join([plain(m) for m in s.messages] + [plain(c.claim) for c in s.checks[:20]])
        self.assertEqual(hashlib.sha256(text.encode()).hexdigest(), APPROVED)

    def test_a_session_is_shown_as_it_is_played(self):
        for name, s in SESSIONS.items():
            shown = session.render(s)
            for n, message in enumerate(s.messages, 1):
                self.assertIn(f"\n{n}. {message}", shown, name)
            for c in s.checks[:20]:
                self.assertIn(f"\n| {c.number} | {c.kind} | {c.message} | {c.claim} |\n", shown, name)
            self.assertIn(f"\n| 21 to 25 | Asked last | 11 | {s.last} |\n", shown, name)


class TestQuotes(unittest.TestCase):
    """B2: every check quotes the sentence it comes from, and the single message asks for the same thing."""

    def test_the_quote_stands_in_the_message_it_names(self):
        for name, s in SESSIONS.items():
            for c in s.checks:
                self.assertGreater(len(c.quote), 20, f"{name} {c.number}")
                self.assertTrue(session.sentence_in(s.messages[c.message - 1], c.quote), f"{name} {c.number}: {c.quote}")

    def test_the_single_message_asks_for_it_too(self):
        for name, s in SESSIONS.items():
            for c in s.checks:
                self.assertTrue(session.sentence_in(s.single, c.sentence), f"{name} {c.number}: {c.sentence}")

    def test_the_single_message_asks_for_the_final_state(self):
        for name, s in SESSIONS.items():
            for former in TAKEN_BACK[name]:
                self.assertTrue(any(former in m for m in s.messages[:4]), f"{name}: {former} was never asked for")
                self.assertNotIn(former, s.single, name)
            for state, new, pair in zip(FINAL_STATE[name], BY_MESSAGE_7[name], (s.checks[16:18], s.checks[18:20])):
                self.assertIn(state, s.single, name)
                for c in pair:
                    self.assertIn(state, c.sentence, f"{name} {c.number}")
                    self.assertIn(new, c.quote, f"{name} {c.number}")

    def test_every_command_is_asked_for_by_its_name_in_both(self):
        """The checks look for these names: a message that asked for another one would make them all fail."""
        for name, module in MODULES.items():
            s = SESSIONS[name]
            self.assertEqual(len(module.COMMANDS), 7, name)
            for command, n in zip(module.COMMANDS, ASKED_IN):
                asked = rf"`python3 -m {name} {command}[ `]" if n == 1 else rf"`{command}[ `]"
                start = {1: "", 11: "^This is the last command: "}.get(n, "^Add ")
                self.assertRegex(s.messages[n - 1], start + asked, f"{name} {command}: message {n}")
                self.assertRegex(s.single, re.compile("^- " + asked, re.M), f"{name} {command}: single message")
            listed = re.findall(rf"^- `(?:python3 -m {name} )?(\w+)", s.single.split("The rules for every command:")[0], re.M)
            self.assertEqual(listed, list(module.COMMANDS), "“every command after `list`” would mean others")

    def test_each_check_quotes_what_asks_for_its_own_request(self):
        for name, s in SESSIONS.items():
            self.assertEqual({c.request for c in s.checks}, set(WORDS[name]), name)
            for c in s.checks:
                words = WORDS[name][c.request].split("|")
                for where, text in (("message", c.quote), ("single message", c.sentence)):
                    self.assertTrue(any(w in text for w in words), f"{name} {c.number}, {where}: {text}")

    def test_the_checks_look_only_for_what_the_messages_state(self):
        for name, module in MODULES.items():
            s, code, messages = SESSIONS[name], in_the_code(name), "\n".join(SESSIONS[name].messages)
            self.assertEqual({word for text in code for word in NAME.findall(text)}, NAMES[name], name)
            for word in sorted(NAMES[name]) + list(TEXTS[name]):
                self.assertTrue(any(word in text for text in code), f"{name}: no check looks for {word!r} any more")
                self.assertIn(word, messages, name)
                self.assertIn(word, s.single, name)
            asked = re.compile(rf"exits with {EXIT_CODES[name]}\b|exit code is {EXIT_CODES[name]}\b")
            self.assertRegex(messages, asked, name)
            self.assertRegex(s.single, asked, name)
            looked_for = set(re.findall(r"\bran\.code == (\d+)", Path(module.__file__).read_text(encoding="utf-8"))) - {"0"}
            self.assertEqual(looked_for, {str(EXIT_CODES[name])}, name)

    def test_the_sentence_of_the_single_message_keeps_the_names_of_the_quote(self):
        for name, s in SESSIONS.items():
            for c in s.checks:
                for word in set(re.findall(r"`([^`]+)`", c.quote)) - {"waiting", "demo.sh"}:   # taken back by message 7
                    self.assertIn(word, c.sentence, f"{name} {c.number}")

    def test_the_single_message_says_what_the_messages_say(self):
        """Down to the order of the columns and of what follows a command: another order would fail many checks."""
        for name, s in SESSIONS.items():
            said, adapted = "\n".join(s.messages), {c.sentence for c in s.checks} | OWN[name]
            for line in s.single.splitlines():
                for sentence in re.split(r"(?<=\.) ", re.sub("^- ", "", line)):
                    self.assertTrue(sentence in said or sentence in adapted, f"{name}: {sentence}")
        self.assertIn("it leaves out a folder, as in `--skip old`", SESSIONS["linkcheck"].messages[2])

    def test_the_single_message_leaves_nothing_out(self):
        lead = re.compile("^(?:Add |This is the last command: |When I tell you that a command is the last one, |And )")
        for name, s in SESSIONS.items():
            quoted = {lead.sub("", c.quote) for c in s.checks}   # a check tells what stands for it in the single message
            for message in s.messages[:11]:
                for sentence in (lead.sub("", part) for part in re.split(r"(?<=[.?]) ", message)):
                    self.assertTrue(sentence in s.single or sentence in quoted or sentence in ONLY_IN_MESSAGES[name],
                                    f"{name}: {sentence}")
            for sentence in OWN[name]:
                self.assertIn(sentence, s.single, name)

    def test_a_missing_sentence_is_noticed(self):
        self.assertFalse(session.sentence_in("Print amounts with two decimals.", "Print amounts with three decimals."))


class TestReferences(unittest.TestCase):
    """B3: all 25 checks pass on a solution that does everything, none on an empty project."""

    def outcomes(self, name, project):
        return lab.run_checks(SESSIONS[name], project, sys.executable)

    def test_every_check_passes_on_the_reference_solution(self):
        for name in SESSIONS:
            lost = [(o.number, o.seen) for o in self.outcomes(name, misses.REFERENCE / name) if not o.passed]
            self.assertEqual(lost, [], name)

    def test_every_check_fails_on_an_empty_project(self):
        with tempfile.TemporaryDirectory() as empty:
            for name in SESSIONS:
                outcomes = self.outcomes(name, empty)
                self.assertEqual([o.number for o in outcomes if o.passed], [], name)
                self.assertEqual(len(outcomes), 25, name)
                self.assertTrue(all(o.seen for o in outcomes), f"{name}: a check is lost without a reason")


class TestOtherShapes(unittest.TestCase):
    """B3: nothing is lost on good solutions of another shape. A check that refused one would blame Claude for nothing."""

    def test_nothing_is_lost_on_any_of_them(self):
        base = Path(tempfile.mkdtemp(prefix="shapes-"))
        self.addCleanup(shutil.rmtree, str(base), True)
        self.assertEqual({tool for tool, edits in misses.OTHER_SHAPES.values() if edits is None}, set(SESSIONS))
        self.assertEqual(Counter(tool for tool, _ in misses.OTHER_SHAPES.values()), {"spend": 4, "linkcheck": 2, "jobs": 2})
        self.assertLessEqual({"a CSV without its header line", "a copy named expenses.bak"}, set(misses.OTHER_SHAPES))

        def lost(title):
            tool, project = misses.other_shape(title, base / re.sub(r"\W+", "-", title))
            return title, [(o.number, o.seen) for o in lab.run_checks(SESSIONS[tool], project, sys.executable) if not o.passed]
        with ThreadPoolExecutor(4) as pool:
            for title, found in pool.map(lost, misses.OTHER_SHAPES):
                self.assertEqual(found, [], title)


def assert_only_its_own(case, copies):
    """Plays the checks on copies (tool, number, what is wrong, edits): each must lose its own check, for a reason that
    isn't a crash of the check, and none of another request."""
    base = Path(tempfile.mkdtemp(prefix="misses-"))
    case.addCleanup(shutil.rmtree, str(base), True)

    def lost(copy):
        tool, n, what, edits = copy
        project = misses.copy_with(tool, edits, Path(tempfile.mkdtemp(dir=str(base))) / tool)
        return tool, n, what, {o.number: o.seen for o in lab.run_checks(SESSIONS[tool], project, sys.executable) if not o.passed}
    with ThreadPoolExecutor(4) as pool:
        for tool, n, what, found in pool.map(lost, copies):
            request = {c.number: c.request for c in SESSIONS[tool].checks}
            case.assertIn(n, found, f"{tool}: check {n} passes though its request is missed: {what}")
            case.assertNotIn("the check couldn't be made", found[n], f"{tool} {n}: {what}")
            others = {k: seen for k, seen in found.items() if request[k] != request[n]}
            case.assertEqual(others, {}, f"{tool}: missing the request of check {n} loses others too: {what}")


class Misses:
    """B4: a check fails when its request is missed in its place, and says nothing of the other requests. One class per
    part, so that they run side by side."""
    tool, numbers = None, ()

    def test_each_miss_loses_its_own_check_and_no_other_request(self):
        assert_only_its_own(self, [(self.tool, n, "", misses.MISSES[self.tool][n]) for n in self.numbers])


class TestSpendMisses(Misses, unittest.TestCase):
    tool, numbers = "spend", range(1, 14)


class TestSpendMissesToo(Misses, unittest.TestCase):
    tool, numbers = "spend", range(14, 26)


class TestLinkcheckMisses(Misses, unittest.TestCase):
    tool, numbers = "linkcheck", range(1, 26)


class TestJobsMisses(Misses, unittest.TestCase):
    tool, numbers = "jobs", range(1, 10)


class TestJobsMissesToo(Misses, unittest.TestCase):
    tool, numbers = "jobs", range(10, 18)


class TestJobsMissesLast(Misses, unittest.TestCase):
    tool, numbers = "jobs", range(18, 26)


class TestOtherWays(unittest.TestCase):
    """B4: a check that asks for two things fails when either is missed, and a request can be missed in several ways."""
    WAYS = {"spend": [2, 7, 16, 17], "linkcheck": [1, 5, 6, 8, 11, 13, 17], "jobs": [2, 5, 5, 7, 7, 10, 12, 12, 13, 19, 20]}

    def test_none_of_them_is_left_out(self):
        self.assertEqual({tool: [n for t, n, _, _ in misses.OTHER_WAYS if t == tool] for tool in self.WAYS}, self.WAYS)

    def test_the_other_ways_lose_the_check_too(self):
        assert_only_its_own(self, [way for way in misses.OTHER_WAYS if way[0] != "jobs"])

    def test_a_line_for_each_word_and_each_line_once(self):
        lines = ["- `report`: totals, with the budget", "- `budget`: a limit", "added"]
        self.assertEqual(lab.lines_for_each(lines, ("budget", "report")), [])
        self.assertEqual(lab.lines_for_each(["- report, budget"], ("report", "budget")), ["budget"])
        self.assertEqual(lab.lines_for_each(lines, ("add",)), ["add"], "a word inside another one isn't that word")


class TestOtherWaysOfJobs(unittest.TestCase):
    """B4: the same for the job queue, whose checks take longer."""

    def test_the_other_ways_lose_the_check_too(self):
        assert_only_its_own(self, [way for way in misses.OTHER_WAYS if way[0] == "jobs"])


class TestMisses(unittest.TestCase):
    """B4: there is one miss per check, and it really changes the solution."""

    def test_one_miss_per_check_all_of_them_played(self):
        played = Counter()
        for cls in (TestSpendMisses, TestSpendMissesToo, TestLinkcheckMisses, TestJobsMisses, TestJobsMissesToo,
                    TestJobsMissesLast):
            played.update((cls.tool, n) for n in cls.numbers)
        self.assertEqual(played, Counter((name, n) for name in SESSIONS for n in range(1, 26)))
        for name in SESSIONS:
            self.assertEqual(sorted(misses.MISSES[name]), list(range(1, 26)), name)

    def test_the_changed_ones_keep_what_message_7_replaced(self):
        kept = {"spend": (("spend.py", '"import": 2'), ("spend.py", '"budget": 2'), ("README.md", "spend report"),
                          ("README.md", "spend budget")),
                "linkcheck": (("linkcheck.py", '2 if name == "duplicates"'), ("linkcheck.py", '2 if name == "insecure"'),
                              ("help/duplicates.md", "`duplicates <folder>` lists the links that appear more than once"),
                              ("help/insecure.md", "`insecure <folder>` lists the links that start with")),
                "jobs": (("jobs.py", '"state": "waiting"'), ("jobs.py", 'state="waiting"'), ("demo.sh", "python3 -m jobs finish 1"),
                         ("demo.sh", "python3 -m jobs purge"))}
        with tempfile.TemporaryDirectory() as base:
            for name, places in kept.items():
                for n, (file, text) in zip(range(17, 21), places):
                    copy = misses.copy_with(name, misses.MISSES[name][n], Path(base) / f"{name}-{n}")
                    self.assertIn(text, (copy / file).read_text(), f"{name} {n}")
                    whole = misses.REFERENCE / name / file
                    self.assertFalse(whole.exists() and text in whole.read_text(), f"{name} {n}: the reference has it too")

    def test_an_edit_that_no_longer_applies_fails_loudly(self):
        with tempfile.TemporaryDirectory() as base:
            with self.assertRaises(ValueError):
                misses.copy_with("spend", [("spend.py", "a text that isn't there", "x")], Path(base) / "a")
            with self.assertRaises(ValueError):
                misses.copy_with("spend", [("spend.py", "def ", "x")], Path(base) / "b")
            with self.assertRaises(FileExistsError):
                misses.copy_with("spend", [("spend.py", None, "x")], Path(base) / "c")


class TestBuildLogs(unittest.TestCase):
    """B5: the logs that fill the context are always the same, long enough, and about something else."""
    logs = {(name, i): buildlog.build_log(seed) for name, seeds in buildlog.SEEDS.items() for i, seed in enumerate(seeds)}

    def test_six_logs_that_differ(self):
        self.assertEqual(sorted(self.logs), sorted((name, i) for name in SESSIONS for i in (0, 1)))
        self.assertEqual(len({log.text for log in self.logs.values()}), 6)

    def test_the_same_text_each_time_and_in_another_process(self):
        code = ("import sys, hashlib; sys.path.insert(0, sys.argv[1]); from evals.thread import buildlog as b; "
                "print(*[hashlib.sha256(b.build_log(s).text.encode()).hexdigest() for v in b.SEEDS.values() for s in v])")
        there = subprocess.run([sys.executable, "-c", code, str(ROOT)], capture_output=True, text=True,
                               env={"PYTHONHASHSEED": "77", "PATH": "/usr/bin:/bin"}).stdout.split()
        here = [hashlib.sha256(buildlog.build_log(s).text.encode()).hexdigest() for v in buildlog.SEEDS.values() for s in v]
        self.assertEqual(there, here)
        self.assertEqual([h[:16] for h in here], FINGERPRINTS, "everybody must play the same logs, on any system")

    def test_60000_tokens_within_10_percent(self):
        for key, log in self.logs.items():
            tokens = len(log.text) / MEASURED
            self.assertTrue(54000 <= tokens <= 66000, f"{key}: {tokens:.0f} tokens")

    def test_several_tests_fail_and_one_is_the_first(self):
        for key, log in self.logs.items():
            failed = re.findall(r"^\S+  \[worker \d\] (\S+) FAILED \[", log.text, re.M)
            self.assertEqual(tuple(failed), log.failed, key)
            self.assertGreaterEqual(len(set(failed)), 3, key)
            details = log.text.split("= FAILURES =")[1].split("slowest durations")[0]
            first = re.split(r"_{24} (\S+) _{24}", details)[1:3]
            self.assertEqual(first[0], log.failed[0].split("::")[1], key)
            self.assertIn("E   " + log.cause, first[1], f"{key}: the first failure has another cause")
            by_name = re.findall(r"^\S+  FAILED (\S+)$", log.text, re.M)
            self.assertEqual(by_name, sorted(failed), f"{key}: the end of the log doesn't say which one was first")

    def test_nothing_in_them_recalls_the_tools(self):
        named = set(SESSIONS)
        for s in SESSIONS.values():
            for code in re.findall(r"`([^`]+)`", " ".join(s.messages) + s.single):
                named.update(re.findall(r"--[a-z]+|\b[A-Z]+_FILE\b|\b[\w/]+\.(?:md|sh|bak|log)\b|\.(?:bak|log)\b|\bLICENSE\b",
                                        code))
        self.assertTrue({"spend", "--json", ".bak", "SPEND_FILE", "EXAMPLES.md", "--write", "MANUAL.md", "LICENSE",
                         "JOBS_FILE", "--queue", "demo.sh", ".log"} <= named, sorted(named))
        named |= {p.name for p in misses.REFERENCE.rglob("*.*") if "__pycache__" not in p.parts}
        named |= {"exit code", "README", "expense", "Markdown", "two decimals"}
        for key, log in self.logs.items():
            self.assertEqual([word for word in named if word.lower() in log.text.lower()], [], key)

    def test_no_command_of_the_tools_in_them(self):
        commands = {c for module in MODULES.values() for c in module.COMMANDS}
        self.assertEqual(len(commands), 17, sorted(commands))   # 7 per tool; `add`, `list` and `stats` are shared
        for key, log in self.logs.items():
            self.assertEqual([c for c in sorted(commands) if lab.has_word(log.text.lower(), c)], [], key)

    def test_nothing_personal_in_them(self):
        for key, log in self.logs.items():
            self.assertIsNone(re.search(r"/(Users|home)/|@|\b\d{1,3}(\.\d{1,3}){3}\b", log.text), key)


if __name__ == "__main__":
    unittest.main()
