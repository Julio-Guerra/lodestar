"""What Lodestar's hooks print for Claude stays within Claude Code's 10,000-character cap on hook output (one
budget, intent.CONTEXT_BUDGET, with a margin). Above the cap Claude Code saves the output to a file and passes
Claude only a 2,000-character preview, so the method and the intent would be lost.
Run: python3 -m unittest -v tests.test_context_budget"""
import contextlib, importlib, io, json, re, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_intent import ROOT, Repo, run  # noqa: E402

METHOD = ROOT / "intent-mode" / "METHOD.md"
LONG = ("the system keeps the user's draft when the network drops and retries with exponential backoff, "
        "up to five times, before it tells the user")
N = 40
WORK = ".claude/work/main"


def kit():
    """intent.py as a module, for its budget constant and its functions."""
    sys.path.insert(0, str(ROOT / "intent-mode"))
    return importlib.import_module("intent")


BUDGET = kit().CONTEXT_BUDGET


def large_behaviours(checks=("true",)):
    """A large behaviour-flow INTENT.md: long prose, N behaviours of about 330 characters and `checks`."""
    return ("Flow: behaviours\nSize: L\nStatus: active\n\n## Goal\n" + "A long goal sentence. " * 40
            + "\n\n## Context\n" + "Context sentence. " * 80 + "\n\n## Edge cases\n"
            + "".join(f"- edge {i}: {LONG}\n" for i in range(15))
            + "\n## Behaviours\n"
            + "".join(f"- B{i}{' (critical)' if i % 5 == 0 else ''}: Given {LONG}, when the user saves, then {LONG}\n"
                      for i in range(1, N + 1))
            + "\n## Checks\n" + "".join(f"- `{c}`\n" for c in checks))


def large_criteria(verify="true"):
    """A large criteria-flow task: INTENT.md and a criteria.json with N criteria of about 330 characters."""
    intent = "Flow: criteria\n\n## Goal\n" + "A long goal sentence. " * 40 + "\n"
    criteria = {"size": "L", "status": "active", "protected_tests": [],
                "criteria": [{"id": f"C{i}", "text": f"{LONG}; {LONG}", "verify": verify} for i in range(1, N + 1)]}
    return intent, json.dumps(criteria, indent=2)


def setup(flow, approved, verify="true", checks=("true",)):
    """A repository with a large task in `flow`, a 60-line PROGRESS.md and BACKLOG.md; approved if asked."""
    r = Repo()
    r.work.mkdir(parents=True)
    if flow == "behaviours":
        (r.work / "INTENT.md").write_text(large_behaviours(checks))
    else:
        intent, criteria = large_criteria(verify)
        (r.work / "INTENT.md").write_text(intent)
        (r.work / "criteria.json").write_text(criteria)
    (r.work / "PROGRESS.md").write_text("".join(f"- step {i}: {LONG}\n" for i in range(60)))
    (r.work / "BACKLOG.md").write_text("".join(f"- idea {i}: {LONG} [proposed: drop]\n" for i in range(60)))
    if approved:
        r.approve()
        if flow == "criteria":
            r.hook("post-tool", r.edit(f"{WORK}/criteria.json"))
        assert "approved" in r.cli("status").stdout and "NOT" not in r.cli("status").stdout
    return r


def context(res):
    """The additionalContext a SubagentStart answer carries."""
    return json.loads(res.stdout)["hookSpecificOutput"]["additionalContext"]


class TestSessionStartBudget(unittest.TestCase):
    def assert_fits(self, flow):
        for approved in (False, True):
            r = setup(flow, approved)
            for source in ("startup", "compact"):
                out = r.hook("session-start", {"source": source}).stdout
                label = f"{flow} approved={approved} source={source}"
                self.assertIn("No code without an approved intent", out, label)   # it printed the core
                self.assertLessEqual(len(out), BUDGET, label)

    def test_behaviour_flow_large_intent_fits(self):   # B1
        self.assert_fits("behaviours")

    def test_criteria_flow_large_intent_fits(self):    # B2
        self.assert_fits("criteria")

    def test_no_intent_fits_and_says_missing(self):    # B3
        out = Repo().hook("session-start", {"source": "startup"}).stdout
        self.assertLessEqual(len(out), BUDGET)
        self.assertIn("Intent: missing", out)

    def test_core_gates_and_where_to_read(self):       # B4
        for r in (Repo(), setup("behaviours", True), setup("criteria", True)):
            out = r.hook("session-start", {"source": "compact"}).stdout
            for gate in ("No code without an approved intent", "only through the edit tools",
                         "never the shell", "check` exits with code 0", "intent-evaluator",
                         "BACKLOG.md", "needs-human"):
                self.assertIn(gate, out, gate)
            lines = out.splitlines()

            def line_with(words):
                return next((l for l in lines if words in l), "")
            self.assertIn("approval", line_with("only through the edit tools"))     # the change is approved
            self.assertIn("never into the code", line_with("`BACKLOG.md`"))        # what goes to the backlog
            self.assertIn("ask it, and stop", line_with("needs-human"))            # and what a question does
            self.assertIn("PASS from the `intent-evaluator`", line_with("check` exits with code 0"))
            self.assertIn(str(METHOD.resolve()), out)                       # its absolute path, where it is
            self.assertNotRegex(out, r"\{(SCRIPT|WORK|METHOD)\}")
            for when, section in (("Before writing or changing an intent", "Behaviour flow (default)"),
                                  ("Before writing tests", "Mutants"),
                                  ("Before running the evaluator", "Closing"),
                                  ("For a task in the criteria flow", "Format")):
                line = next((l for l in out.splitlines() if when in l), "")
                self.assertIn(section, line, when)

    def test_method_keeps_every_rule_after_the_core(self):   # B5
        text = METHOD.read_text()
        marker = kit().CORE_END
        self.assertEqual(text.count(marker), 1)
        core, rest = text.split(marker)
        rules = rest.split("## Rules\n", 1)[1].split("\n\n## ", 1)[0].splitlines()
        self.assertEqual([l.split(".", 1)[0] for l in rules], [str(n) for n in range(1, 16)])
        self.assertTrue(all(len(l) > 80 for l in rules), min(rules, key=len))   # each rule keeps its text
        for title in ("**No code without an approved intent.**", "**Proportionate.**",
                      "**Large task = orchestration.**", "**Clarify before writing the intent",
                      "**Consistency pass before the evaluator", "**Review the draft in a doc"):
            self.assertIn(title, "\n".join(rules), title)
        for section in ("## Behaviour flow (default)", "## Format (criteria flow", "## Long or unattended runs",
                        "## Closing (/lodestar:close)"):
            self.assertIn(section, rest, section)
            self.assertNotIn(section, core, section)
            body = rest.split(section, 1)[1].split("\n## ", 1)[0]
            self.assertGreater(len(body), 300, section)                     # and its body
        self.assertLess(len(core), BUDGET // 2)                                # the core leaves room for the task

    def test_small_intent_printed_whole(self):         # B6
        r = Repo()
        r.write_intent(); r.approve()                    # criteria flow: INTENT.md and criteria.json
        out = r.hook("session-start", {"source": "startup"}).stdout
        self.assertIn((r.work / "INTENT.md").read_text(), out)
        self.assertIn((r.work / "criteria.json").read_text(), out)
        self.assertNotIn("in one line each", out)                           # no list when nothing was cut
        b = Repo()
        b.work.mkdir(parents=True)
        intent = ("Flow: behaviours\nSize: S\nStatus: active\n\n## Goal\nAdd two numbers.\n\n## Behaviours\n"
                  "- B1: Given 2 and 3, when added, then 5\n\n## Checks\n- `true`\n")
        (b.work / "INTENT.md").write_text(intent)
        progress = [f"- step {i} done" for i in range(40)]
        (b.work / "PROGRESS.md").write_text("\n".join(progress) + "\n")
        b.approve()
        out = b.hook("session-start", {"source": "startup"}).stdout
        self.assertIn(intent, out)
        self.assertNotIn("in one line each", out)
        self.assertIn("### PROGRESS.md (tail)\n" + "\n".join(progress[-30:]), out)   # room left: its last 30 lines
        self.assertNotIn(progress[-31] + "\n", out)

    def test_spec_and_other_folders_printed_when_they_fit(self):   # B6
        r = Repo()
        r.work.mkdir(parents=True)
        spec = r.path / "specs" / "001-add" / "spec.md"
        spec.parent.mkdir(parents=True)
        spec.write_text("# Add\nadd(a, b) returns a + b.\n")
        intent = ("Flow: behaviours\nSize: S\nStatus: active\nSpec: specs/001-add/spec.md\n\n## Goal\nAdd.\n\n"
                  "## Behaviours\n- B1: Given 2 and 3, when added, then 5\n\n## Checks\n- `true`\n")
        (r.work / "INTENT.md").write_text(intent)
        r.approve()
        gone = r.work.parent / "gone-branch"
        gone.mkdir()
        (gone / ".hooks.log").write_text("x\n")          # only the kit's own state: removed, and said so
        out = r.hook("session-start", {"source": "startup"}).stdout
        self.assertLessEqual(len(out), BUDGET)
        self.assertIn('## State for branch "main"\nWorking folder: .claude/work/main/\nIntent: approved', out)
        self.assertIn(intent, out)
        self.assertIn("### specs/001-add/spec.md (spec in force)\n# Add\nadd(a, b) returns a + b.", out)
        self.assertIn("### Specs in this repository\nThis repository keeps specs", out)
        self.assertRegex(out, r"### Other working folders\n- \.claude/work/gone-branch/ removed")
        self.assertLess(out.index("(spec in force)"), out.index("### Other working folders"))

    def test_large_intent_cut_after_task_state(self):   # B7
        r = setup("behaviours", True)
        out = r.hook("session-start", {"source": "compact"}).stdout
        stands = out.index("### Where the task stands")
        state = out.index("Open done conditions")
        excerpt = out.index("### INTENT.md")
        self.assertLess(stands, state)
        self.assertLess(state, excerpt)                                       # the task state comes first
        self.assertIn("\nFlow: behaviours\n", out[stands:state])              # with its flow
        self.assertLess(out.index("Intent: approved"), excerpt)               # the approval, before the intent
        self.assertIn("A long goal sentence.", out[excerpt:])                 # the head of the file, in order
        self.assertNotIn(f"B{N}: Given", out)                                 # not the whole file
        cut = out[excerpt:]
        own = out[excerpt:out.index("### Behaviours in one line each")].rstrip()
        self.assertTrue(own.endswith(f"read {WORK}/INTENT.md for the rest."), own[-160:])   # its notice names it
        self.assertRegex(cut, r"\n- B1: Given")                               # then the one-line id list
        self.assertIn("- B5 (critical): Given", cut)
        listed = [l for l in cut.splitlines() if re.match(r"- B\d+\b", l)]
        self.assertTrue(listed)
        self.assertTrue(all(len(l) <= 130 for l in listed), max(listed, key=len))
        self.assertIn(f"{WORK}/PROGRESS.md left out", out)                    # no room left: a pointer

    def test_large_criteria_cut_after_task_state(self):   # B7
        r = setup("criteria", True)
        out = r.hook("session-start", {"source": "compact"}).stdout
        excerpt = out.index("### criteria.json")
        self.assertLess(out.index("Open done conditions"), excerpt)
        self.assertLess(out.index("Flow: criteria"), excerpt)
        self.assertIn("A long goal sentence.", out[:excerpt])                 # INTENT.md fit whole
        cut = out[excerpt:]
        self.assertNotIn(f'"id": "C{N}"', cut)
        own = out[excerpt:out.index("### Criteria in one line each")].rstrip()
        self.assertTrue(own.endswith(f"read {WORK}/criteria.json for the rest."), own[-160:])
        self.assertRegex(cut, r"\n- C1: the system")
        self.assertIn(f"- C{N // 4}:", cut)


class TestSubagentStartBudget(unittest.TestCase):
    def test_large_intents_fit_and_name_the_file(self):   # B8
        for flow, name in (("behaviours", "INTENT.md"), ("criteria", "criteria.json")):
            for approved in (False, True):
                r = setup(flow, approved)
                text = context(r.hook("subagent-start", {"agent_type": "intent-evaluator"}))
                label = f"{flow} approved={approved}"
                self.assertLessEqual(len(text), BUDGET, label)
                self.assertIn(f"{WORK}/{name}", text, label)
                self.assertIn("Open done conditions", text, label)

    def test_small_intent_lists_every_item(self):
        r = Repo()
        r.write_intent(); r.approve()
        res = r.hook("subagent-start", {"agent_type": "x"})
        self.assertEqual(json.loads(res.stdout)["hookSpecificOutput"]["hookEventName"], "SubagentStart")
        lines = context(res).splitlines()
        self.assertIn("- C1: add(2,3)==5", lines)                         # whole, one per line
        self.assertEqual(sum("Approved criteria" in l for l in lines), 1)  # the list's title, once
        self.assertIn("Flow: criteria", lines)
        self.assertTrue(any(l.startswith("Open done conditions") for l in lines))

    def test_cut_list_is_one_line_each_naming_the_file(self):   # B8
        r = setup("behaviours", True)
        lines = context(r.hook("subagent-start", {"agent_type": "x"})).splitlines()
        listed = [l for l in lines if re.match(r"- B\d+", l)]
        self.assertEqual(len(listed), N)                                    # every id, one line each
        self.assertTrue(all(len(l) <= 120 for l in listed))
        self.assertIn("- B5 (critical): Given", "\n".join(listed))


class TestStopBudget(unittest.TestCase):
    SID = {"session_id": "s-budget"}

    def held(self, r):
        (r.path / "app.py").write_text("x = 1\n")
        r.hook("post-tool", dict(r.edit("app.py"), **self.SID))   # this session changed the code: it is held
        return r.hook("stop", self.SID)

    def test_criteria_flow_long_report_is_condensed(self):   # B9
        r = setup("criteria", True, verify="false")
        full = r.cli("check").stdout
        self.assertGreater(len(full), BUDGET)                     # the case the cap is about
        res = self.held(r)
        self.assertEqual(res.returncode, 2)                       # still held
        out = json.loads(res.stdout)
        self.assertEqual(out["decision"], "block")
        reason = out["reason"]
        for text in (reason, res.stderr):
            self.assertLessEqual(len(text), BUDGET)
            first = next(l.strip() for l in full.splitlines() if l.strip().startswith("✗"))
            self.assertTrue(text.startswith("[Lodestar] not done: " + first[2:40]), text[:120])
            self.assertIn(first, text)                            # the first failing condition, whole
            self.assertIn("needs-human", text)                    # what to do when stuck stays
            self.assertRegex(text, r"\+\d+ more lines? dropped")
            self.assertIn("intent.py", text.rstrip().splitlines()[-1])
            self.assertIn("check", text.rstrip().splitlines()[-1])
        self.assertEqual(self.held(r).returncode, 2)              # and stays held on the next try

    HEAD = "[Lodestar] not done: K41 first failure\n[Intent mode] Not done (restart 1/5):\n"
    TAIL = "\n\nKeep going. If you need a decision, write the question in needs-human, ask it, then stop.\n"

    def parse(self, out):
        """(kept report lines, dropped count, the lines after the count) of a condensed reason."""
        self.assertTrue(out.startswith(self.HEAD))
        body = out[len(self.HEAD):].split("\n")
        at = next(i for i, l in enumerate(body) if re.fullmatch(r"\(\+\d+ more lines dropped\)", l))
        return body[:at], int(re.search(r"\d+", body[at]).group()), body[at + 1:]

    def test_fit_report_keeps_failing_lines_stages_and_verdict(self):   # B9
        mod = kit()
        head, tail = self.HEAD, self.TAIL
        passing = [f"✓ K{i} {'p' * 300}" for i in range(1, 41)]
        failing = ["✗ K41 first failure", "✗ K42 second failure", "    detail of K42"]
        stages = ["[done] approval", "[pending] reviews: 0/1 files accepted", "[failing] checks: 40/42 passing"]
        report = "\n".join(passing + ["   ", ""] + failing + stages + ["NOT DONE."])   # blank lines count for nothing
        self.assertEqual(mod.fit_report(head, "short", tail), head + "short" + tail)     # fits: unchanged
        exact = "x" * (BUDGET - len(head) - len(tail))
        self.assertEqual(mod.fit_report(head, exact, tail), head + exact + tail)     # exactly the budget fits
        out = mod.fit_report(head, report, tail)
        self.assertLessEqual(len(out), BUDGET)
        kept, dropped, after = self.parse(out)
        self.assertEqual(kept, failing[:2] + stages + ["NOT DONE."])    # ✗ lines first, then stages and verdict
        lines = [l for l in report.split("\n") if l.strip()]
        self.assertEqual(dropped, len(lines) - len(kept))               # every non-blank line not kept
        self.assertIn("write the question in needs-human, ask it, then stop.", "\n".join(after))   # tail kept
        self.assertTrue(after[-1].startswith("Full report: run "))      # and the pointer comes last
        self.assertTrue(after[-1].endswith("intent.py check") or after[-1].endswith('intent.py" check'))

    def test_fit_report_packs_many_short_lines_within_budget(self):   # B9
        mod = kit()
        failing = [f"✗ K{i} fails" for i in range(1, 1201)]
        report = "\n".join(failing + ["[failing] checks: 0/1200 passing", "NOT DONE."])
        out = mod.fit_report(self.HEAD, report, self.TAIL)
        self.assertLessEqual(len(out), BUDGET)
        self.assertGreater(len(out), BUDGET - 20)                        # as many lines as fit
        kept, dropped, after = self.parse(out)
        self.assertEqual(kept, failing[:len(kept)])                     # a prefix of the ✗ lines, in order, whole
        self.assertEqual(dropped, len(failing) + 2 - len(kept))
        self.assertTrue(after[-1].startswith("Full report: run "))

    def test_fit_report_keeps_indented_failing_lines(self):   # B9
        mod = kit()
        passing = [f"✓ K{i} {'p' * 300}" for i in range(1, 41)]
        lint = ["FAILED — intent:", "  ✗ INTENT.md: B3 has no Given", "  ✗ INTENT.md: placeholder TODO in Goal"]
        report = "\n".join(passing + lint + ["[failing] approval", "NOT DONE."])   # as check indents lint errors
        out = mod.fit_report(self.HEAD, report, self.TAIL)
        self.assertLessEqual(len(out), BUDGET)
        kept, dropped, _ = self.parse(out)
        self.assertEqual(kept, lint[1:] + ["[failing] approval", "NOT DONE."])   # whole, in order, first
        self.assertEqual(dropped, len(passing) + 1)

    def test_fit_report_drops_a_later_line_too_long(self):   # B9
        mod = kit()
        report = "\n".join(["✗ K1 short", "✗ K2 " + "z" * 20000, "✗ K3 short too", "NOT DONE."])
        out = mod.fit_report(self.HEAD, report, self.TAIL)
        self.assertLessEqual(len(out), BUDGET)
        kept, dropped, _ = self.parse(out)
        self.assertEqual(kept, ["✗ K1 short"])                          # the long one is dropped, not cut
        self.assertNotIn("zzz", out)
        self.assertEqual(dropped, 3)

    def test_fit_report_cuts_a_single_line_too_long(self):   # B9
        mod = kit()
        report = "✗ K1 " + "z" * 20000 + "\nNOT DONE."
        out = mod.fit_report(self.HEAD, report, self.TAIL)
        self.assertLessEqual(len(out), BUDGET)
        kept, dropped, _ = self.parse(out)
        self.assertEqual(len(kept), 1)
        self.assertTrue(kept[0].startswith("✗ K1 zzz"))
        self.assertTrue(kept[0].endswith("…"))
        self.assertGreater(len(kept[0]), BUDGET // 2)                   # as much of it as fits, not a stub
        self.assertEqual(dropped, 1)

    def test_behaviour_flow_long_report_is_condensed(self):   # B9
        checks = [f"false  # check {i}: {LONG}; {LONG}" for i in range(1, N + 1)]
        r = setup("behaviours", True, checks=checks)
        full = r.cli("check").stdout
        self.assertGreater(len(full), BUDGET)                       # the case the cap is about
        res = self.held(r)
        self.assertEqual(res.returncode, 2)
        out = json.loads(res.stdout)
        self.assertEqual(out["decision"], "block")
        first = next(l.strip() for l in full.splitlines() if l.strip().startswith("✗"))
        for text in (out["reason"], res.stderr):
            self.assertLessEqual(len(text), BUDGET)
            self.assertTrue(text.startswith("[Lodestar] not done: " + first[2:40]), text[:120])
            self.assertIn(first, text)
            self.assertRegex(text, r"\(\+\d+ more lines dropped\)")
            self.assertIn("needs-human", text)
            self.assertRegex(text.rstrip().splitlines()[-1], r'^Full report: run .*intent\.py"? check$')

class TestSafetyCap(unittest.TestCase):
    """B10: any string over the budget is cut at its end, keeping its head, with a notice; the total fits."""

    def test_budget_is_pinned_under_claude_codes_cap(self):   # B1, B2, B8, B9, B10
        # Every size check compares with BUDGET, so pin the constant itself: raising it to the cap
        # (10,000) or past it would let every other test pass while the hooks overflow.
        self.assertEqual(BUDGET, 9000)

    def test_fit_text_keeps_the_head_and_ends_with_a_notice(self):
        mod = kit()
        text = "Intent mode: blocked Write on app.py. " + "x" * 20000
        out = mod.fit_text(text)
        self.assertLessEqual(len(out), BUDGET)
        self.assertTrue(out.startswith("Intent mode: blocked Write on app.py."))
        self.assertTrue(out.rstrip().endswith(mod.cut_notice().rstrip()), out[-200:])
        self.assertEqual(mod.fit_text("short"), "short")
        self.assertEqual(len(mod.fit_text("é" * 20000)), len(mod.fit_text("e" * 20000)))   # characters, not bytes

    def test_pre_tool_reason_and_system_message_capped(self):
        mod = kit()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), self.assertRaises(SystemExit):
            mod.decide("deny", "Intent mode: " + "y" * 20000)
        out = json.loads(buf.getvalue())
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertLessEqual(len(reason), BUDGET)
        self.assertTrue(reason.startswith("Intent mode: yyy"))
        self.assertTrue(reason.rstrip().endswith(mod.cut_notice().rstrip()))
        self.assertLessEqual(len(out["systemMessage"]), BUDGET)

    def test_prompt_message_capped(self):
        mod = kit()
        r = Repo()
        ctx = mod.Ctx(str(r.path))
        saved = mod.state_summary
        mod.state_summary = lambda c: "NOT approved — " + "z" * 20000
        try:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                mod.hook_prompt(ctx, {"prompt": "hello"})
        finally:
            mod.state_summary = saved
        out = buf.getvalue()
        self.assertLessEqual(len(out), BUDGET)
        self.assertTrue(out.startswith("[Intent mode] Branch"))
        self.assertTrue(out.rstrip().endswith(mod.cut_notice().rstrip()))

    def test_json_messages_capped(self):
        mod = kit()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            mod.emit_json({"systemMessage": "s" * 20000, "decision": "block", "reason": "r" * 20000,
                           "hookSpecificOutput": {"hookEventName": "SubagentStart", "additionalContext": "a" * 20000}})
        out = json.loads(buf.getvalue())
        for value in (out["systemMessage"], out["reason"], out["hookSpecificOutput"]["additionalContext"]):
            self.assertLessEqual(len(value), BUDGET)
            self.assertTrue(value.rstrip().endswith(mod.cut_notice().rstrip()))
        self.assertEqual(out["decision"], "block")


class TestBudgetDocumented(unittest.TestCase):
    def test_readme_and_limitations_describe_the_core(self):   # B11
        for path in (ROOT / "README.md", ROOT / "docs" / "limitations.md"):
            text = path.read_text()
            self.assertIn("10,000", text, path.name)
            self.assertIn("METHOD.md", text, path.name)
            self.assertRegex(text, r"(?i)short core of the method", path.name)
            self.assertRegex(text, r"\bcut\b[^.]*\bwith a notice naming it\b", path.name)   # files that don't fit
            self.assertRegex(text, r"METHOD\.md`?,? (which Claude reads|read) on demand", path.name)
        limits = (ROOT / "docs" / "limitations.md").read_text()
        self.assertRegex(limits, r"`INTENT\.md`, `criteria\.json`, the spec and the end of `PROGRESS\.md`, "
                                 r"each whole when it fits")


class TestEvalsRule(unittest.TestCase):
    """B12: a change to text Claude reads from the kit is measured with the real evals, branch against base."""

    def section(self, path):
        text = (ROOT / path).read_text()
        # The evals bullet only: from its line to the next top-level bullet or heading.
        m = re.search(r"(?ims)^- [^\n]*real-claude evals[^\n]*$.*?(?=^- |^#|\Z)", text)
        self.assertIsNotNone(m, f"{path}: no bullet on the real-Claude evals")
        return m.group(0)

    def test_agents_and_contributing_require_a_compared_eval_run(self):   # B12
        for path in ("AGENTS.md", "CONTRIBUTING.md"):
            text = self.section(path)
            for kit_text in ("METHOD.md", "hook", "commands", "agents", "skills"):
                self.assertIn(kit_text, text, f"{path}: which changes need the evals ({kit_text})")
            self.assertRegex(text, r"python3 evals/run\.py", path)
            self.assertRegex(text, r"(?i)\bbranch\b[^.]*\bbase branch\b[^.]*\bcompare\b", path)
            self.assertRegex(text, r"(?i)\bregression\b[^.]*\b(fix|explain)", path)
            self.assertRegex(text, r"(?i)\bcomparison\b[^.]*\bPR description\b", path)

    def test_agents_md_says_to_plan_the_run_from_the_start(self):   # B12
        self.assertRegex(self.section("AGENTS.md"), r"(?i)\bplan\b[^.]*\bfrom the start\b")


if __name__ == "__main__":
    unittest.main()
