"""Which saved reviews count: a reviewer's own save through the shell (B4) or in a stray folder that names its reviewer
(B5), never a file somebody else wrote (B6), and only for what was there when the reviewer started or was resumed (B7).
Run: python3 -m unittest -v tests.test_review_saves"""
import json, os, shutil, sys, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_intent import ROOT, run   # noqa: E402
from tests.test_behaviour_flow import B1, BRepo, intent_text, key_of   # noqa: E402
from tests.test_integrity import load   # noqa: E402
from tests.test_stop_waits import hook_here   # noqa: E402

BEHAVIOURS, INTEGRITY = load("behaviours"), load("integrity")
TESTS = "tests/test_behaviours.py"   # the test file write_behaviours() maps
KEY = key_of(TESTS)
REVIEWS = ".claude/work/main/reviews"


def reviewer(model, agent):
    return {"agent_type": f"lodestar:test-reviewer-{model}", "agent_id": agent}


PROMISES, TESTER = reviewer("promises", "p1"), reviewer("tests", "t1")
MAIN = {}
IMPLEMENTER = {"agent_type": "lodestar:intent-implementer", "agent_id": "i1"}
EVALUATOR = {"agent_type": "lodestar:intent-evaluator", "agent_id": "e1"}


def text(note="", verdict="ACCEPT"):
    """A review; `note` makes its text differ from the others'."""
    return f"VERDICT: {verdict}\n- B1: covered: a test checks it {note}\n## Findings\nNone.\n## Mutants\nNone.\n"


def heredoc(target, body):
    return f"cat > {target} <<'EOF'\n{body}EOF"


UNUSABLE = (   # what can stand where Lodestar keeps its records (.agents), and keep it from doing so
    lambda records: (records.write_text("not a folder"), records.chmod(0o700)),
    lambda records: (records.mkdir(), records.chmod(0o500)),
    lambda records: records.symlink_to("nowhere/at/all"))


def clear(records):
    """Lodestar can keep its records again."""
    if records.is_dir():
        records.chmod(0o700)
    elif os.path.lexists(str(records)):
        records.unlink()


class Reviewed(BRepo):
    """A task whose only open condition is its reviews, and the calls that reach the hooks as Claude Code sends them."""
    hook = hook_here
    calls, prepared = 0, None

    def __init__(self):
        if Reviewed.prepared is None:   # built once, then copied: each test still has a repository of its own
            Reviewed.prepared = r = BRepo()
            r.write_behaviours()
            r.approve()
            r.eval_pass()
        super().__init__(git=False)
        shutil.copytree(self.prepared.path, self.path, symlinks=True, dirs_exist_ok=True)

    def start(self, by=PROMISES):
        """The agent starts, or is resumed: Claude Code sends the same event."""
        self.runs_well(self.hook("subagent-start", dict(by, hook_event_name="SubagentStart")))

    def runs_well(self, res):
        """An error in a hook is printed, then ignored: here it must not pass for an answer."""
        assert (res.returncode, res.stderr) == (0, ""), res.stderr
        return res

    def call(self, tool, tool_input, act, by):
        """One tool call: the hook before, the act itself unless it is refused, the hook after. Returns the decision."""
        self.calls += 1
        payload = dict(by, tool_name=tool, tool_use_id=f"toolu_{self.calls}", tool_input=tool_input)
        decision = self.decision(self.runs_well(self.hook("pre-tool", payload)))
        if decision != "deny":
            act()
            self.said = self.runs_well(self.hook("post-tool", payload)).stdout
        return decision

    def shell(self, command, by=PROMISES, meanwhile=None, description="Run a command"):
        def act():
            res = run(["bash", "-c", command], self.path)
            assert res.returncode == 0, (command, res.stderr)
            if meanwhile:
                meanwhile()
        return self.call("Bash", {"command": command, "description": description}, act, by)

    def write(self, name, body, by=PROMISES):
        """The Write tool on reviews/<name>."""
        path = self.path / REVIEWS / name

        def act():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
        return self.call("Write", {"file_path": str(path), "content": body}, act, by)

    def also_map(self, rel):
        self.write_file(rel, "# covers B1\n")
        entry = {"behaviours": ["B1"], "command": "true"}
        self.write_map({TESTS: entry, rel: entry})

    def judge(self, ask, *args):
        """What behaviours.py answers on this task as it stands: the functions behind `check`, without its commands."""
        intent = BEHAVIOURS.parse_intent((self.work / "INTENT.md").read_text())
        return ask(self.path, self.work, intent, json.loads((self.work / "test-map.json").read_text()), *args)

    def counted(self, rel=TESTS):
        """{model: verdict} of the reviews that count now."""
        return self.judge(BEHAVIOURS.fresh_verdicts, rel)

    def problems(self):
        """The lines `check` fails with for the reviews."""
        return "\n".join(self.judge(BEHAVIOURS.review_problems))

    def logged(self):
        return (self.work / ".hooks.log").read_text()


class ThroughTheShell(unittest.TestCase):
    """B4."""

    def test_two_reviews_saved_through_the_shell_accept_the_file(self):
        """End to end, with Python started for each hook as Claude Code does, and the check itself."""
        class Real(Reviewed):
            hook = BRepo.hook
        r = Real()
        self.assertEqual(r.check().returncode, 1)
        for model, by in (("promises", PROMISES), ("tests", TESTER)):
            r.start(by)
            folder = f"{REVIEWS}/{model}"
            self.assertIsNone(r.shell(f"mkdir -p {folder} && " + heredoc(f"{folder}/{KEY}.md", text()), by))
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_each_way_reviewers_were_seen_saving(self):
        r, folder = Reviewed(), f"{REVIEWS}/promises"
        file = f"{folder}/{KEY}.md"
        r.start()
        r.shell(f"mkdir -p {folder}")
        forms = {
            "the full path": lambda t: heredoc(file, t),
            "the full path, quoted": lambda t: heredoc(f'"{file}"', t),
            "the absolute path": lambda t: heredoc(f"'{r.path}/{file}'", t),
            "from inside the folder": lambda t: f"cd {folder} && " + heredoc(f"'{KEY}.md'", t),
            "from inside reviews/": lambda t: f"cd {REVIEWS}; " + heredoc(f"promises/{KEY}.md", t),
            "the folder in a variable": lambda t: f"D={folder}; " + heredoc(f'"$D/{KEY}.md"', t),
            "over an existing file": lambda t: heredoc(file, t).replace("cat >", "cat >|"),
            "added to": lambda t: f"rm {file}; " + heredoc(file, t).replace("cat >", "cat >>"),
            "tee": lambda t: f"printf '%s' '{t}' | tee {file} > /dev/null",
            "a copy": lambda t: f"printf '%s' '{t}' > .git/draft.md; cp .git/draft.md {file}",
            "a move": lambda t: f"printf '%s' '{t}' > .git/draft.md; mv .git/draft.md {file}",
            "a script": lambda t: f"python3 - <<'EOF'\nopen('{file}', 'w').write('''{t}''')\nEOF",
        }
        for n, (name, command) in enumerate(forms.items()):
            with self.subTest(form=name):
                verdict = ("ACCEPT", "REJECT")[n % 2]
                self.assertIsNone(r.shell(command(text(name, verdict))))
                self.assertEqual((r.path / file).read_text(), text(name, verdict))
                self.assertEqual(r.counted(), {"promises": verdict})

    def test_two_reviews_in_one_command(self):
        r, rel = Reviewed(), "tests/test_another.py"
        r.also_map(rel)
        r.start()
        r.shell(f"mkdir -p {REVIEWS}/promises; cd {REVIEWS}/promises\n" + heredoc(f"{KEY}.md", text("one", "REJECT")) + "\n"
                + heredoc(f"{key_of(rel)}.md", text("two")))
        self.assertEqual((r.counted(), r.counted(rel)), ({"promises": "REJECT"}, {"promises": "ACCEPT"}))
        self.assertEqual(r.said, "")   # neither round has ended

    def test_two_rounds_ended_by_one_command(self):
        """The human is told about both: Claude Code takes one JSON object from a hook, and two would be none."""
        r, rel = Reviewed(), "tests/test_another.py"
        r.also_map(rel)
        for by, model in ((TESTER, "tests"), (PROMISES, "promises")):
            r.start(by)
            r.shell(f"mkdir -p {REVIEWS}/{model}; cd {REVIEWS}/{model}\n" + heredoc(f"{KEY}.md", text("one")) + "\n"
                    + heredoc(f"{key_of(rel)}.md", text("two")), by)
        told = json.loads(r.said)["systemMessage"]
        for file in (TESTS, rel):
            self.assertIn(f"review round for {file}: accepted", told)

    def test_two_commands_at_once(self):
        """Claude Code runs calls side by side: each one is compared with what was there before it."""
        r, own = Reviewed(), f"{REVIEWS}/promises/{KEY}.md"
        r.start()
        r.shell(f"mkdir -p {REVIEWS}/promises; " + heredoc(own, text()),
                meanwhile=lambda: r.shell(f"ls {REVIEWS}/promises; echo {KEY}.md"))
        self.assertEqual(r.counted(), {"promises": "ACCEPT"})

    def test_a_name_that_the_shell_needs_escaped(self):
        r, rel = Reviewed(), "tests/test a.py"
        r.also_map(rel)
        r.start()
        plain = f"{key_of(rel)}.md"
        for n, name in enumerate((plain.replace(" ", "\\ "), f'"{plain}"', plain.replace("test a", "'test a'"))):
            with self.subTest(name=name):
                r.shell(f"mkdir -p {REVIEWS}/promises; cd {REVIEWS}/promises; " + heredoc(name, text(n)))
                self.assertEqual((r.counted(rel), r.counted()), ({"promises": "ACCEPT"}, {}))

    def test_a_name_that_holds_a_quote(self):
        r, rel = Reviewed(), "tests/test_it's.py"
        r.also_map(rel)
        r.start()
        r.shell(f"mkdir -p {REVIEWS}/promises; cd {REVIEWS}/promises; " + heredoc(f'"{key_of(rel)}.md"', text()))
        self.assertEqual((r.counted(rel), r.counted()), ({"promises": "ACCEPT"}, {}))

    def test_a_redirection_that_is_still_refused(self):
        """Onto anything but the reviewer's own review, and by anyone else."""
        r, own = Reviewed(), f"{REVIEWS}/promises/{KEY}.md"
        for command, by in ((f"echo x > {own}", MAIN), (f"echo x > {own}", IMPLEMENTER), (f"echo x > {own}", TESTER),
                            (f"echo x > {REVIEWS}/tests/{KEY}.md", PROMISES), (f"echo x > {REVIEWS}/{KEY}.md", PROMISES),
                            (f"echo x > {own}; echo x > .claude/work/main/eval.md", PROMISES),
                            (f"echo x > {own}; echo x > .claude/work/main/.review-seals.json", PROMISES),
                            (f"echo x > {REVIEWS}/promises/INTENT.md", PROMISES),
                            (f"echo x > {REVIEWS}/other/{KEY}.md", MAIN),
                            (f"echo x > {REVIEWS}/promises/sub/{KEY}.md", PROMISES),
                            (f"echo x > .claude/work/main/.agents/reviews/promises/{KEY}.md", PROMISES)):
            with self.subTest(command=command, by=by):
                self.assertEqual(r.shell(command, by), "deny")
        self.assertFalse((r.path / REVIEWS).exists())


class InAStrayFolder(unittest.TestCase):
    """B5."""

    def test_a_folder_that_names_its_own_reviewer(self):
        for by, folder, model in ((PROMISES, "promises-5-6", "promises"), (PROMISES, "Opus-Promises", "promises"),
                                  (TESTER, "tests-2", "tests"), (TESTER, "test-reviewer-tests", "tests")):
            r = Reviewed()
            r.start(by)
            for earlier in (f"a-{model}", f"z-{model}", model):   # earlier rounds left theirs, in stray folders too
                r.write(f"{earlier}/{KEY}.md", text("an earlier round", "REJECT"), by)
            stray, own = (r.path / REVIEWS / f / f"{KEY}.md" for f in (folder, model))
            saves = {"Write": lambda t: r.write(f"{folder}/{KEY}.md", t, by),
                     "shell": lambda t: r.shell(heredoc(f"{REVIEWS}/{folder}/{KEY}.md", t), by),
                     "cd": lambda t: r.shell(f"cd {REVIEWS}/{folder} && " + heredoc(f"{KEY}.md", t), by)}
            for name, save in saves.items():
                with self.subTest(folder=folder, save=name):
                    self.assertIsNone(save(text(name)))
                    self.assertEqual((stray.read_text(), own.read_text()), (text(name), text(name)))   # a copy
                    self.assertEqual(r.counted(), {model: "ACCEPT"})

    def test_its_own_folder_comes_first(self):
        """One command leaves a draft in the stray folder and the review in its own: the draft doesn't replace it."""
        r = Reviewed()
        r.start()
        own, stray = f"{REVIEWS}/promises", f"{REVIEWS}/promises-5-5"
        r.shell(f"mkdir -p {own} {stray}; " + heredoc(f"{stray}/{KEY}.md", text("a draft")) + "\n"
                + heredoc(f"{own}/{KEY}.md", text("the review", "REJECT")))
        self.assertEqual((r.path / own / f"{KEY}.md").read_text(), text("the review", "REJECT"))
        self.assertEqual(r.counted(), {"promises": "REJECT"})

    def test_a_name_that_is_no_mapped_test_file(self):
        """As before: such a file is nobody's review, wherever it is, and it isn't copied."""
        for seen in (True, False):
            r = Reviewed()
            if seen:
                r.start()
            for name in (key_of("tests/test_unmapped.py") + ".md", "notes.md"):
                with self.subTest(name=name, start_seen=seen):
                    self.assertIsNone(r.write(f"promises-5-5/{name}", text()))
                    self.assertIsNone(r.shell(heredoc(f"{REVIEWS}/promises-5-5/{name}", text("again"))))
                    self.assertEqual((r.path / REVIEWS / "promises-5-5" / name).read_text(), text("again"))
                    self.assertFalse((r.path / REVIEWS / "promises").exists())
            self.assertEqual(r.counted(), {})
            self.assertNotIn("review sealed", r.logged())

    def test_its_own_folder_need_not_exist(self):
        r = Reviewed()
        r.start()
        r.shell(f"mkdir -p {REVIEWS}/promises-5-5; " + heredoc(f"{REVIEWS}/promises-5-5/{KEY}.md", text()))
        self.assertEqual(r.counted(), {"promises": "ACCEPT"})

    def test_a_place_that_is_not_its_own(self):
        """Shared by reviewers at work at the same time, another reviewer's, or no folder for reviews."""
        for name in (f"{KEY}.md", f"other/{KEY}.md", f"promises-or-tests/{KEY}.md", f"tests-5-6/{KEY}.md",
                     f"promises-5-5/sub/{KEY}.md"):
            with self.subTest(name=name):
                r = Reviewed()
                r.start()
                self.assertEqual(r.write(name, text()), "deny")
                folder, _, file = f"{REVIEWS}/{name}".rpartition("/")
                self.assertIsNone(r.shell(f"mkdir -p {folder}; cd {folder}; " + heredoc(file, text())))
                self.assertEqual(r.counted(), {})
                self.assertFalse((r.path / REVIEWS / "promises").exists())


class SomebodyElsesFile(unittest.TestCase):
    """B6."""

    def counts_for_nobody(self, r, rel=TESTS, message=None):
        self.assertEqual(r.counted(rel), {}, message)
        (line,) = [l for l in r.problems().splitlines() if l.startswith(f"{rel} review pending")]
        self.assertNotRegex(line, r": (ACCEPT|REJECT)", message)

    def reads(self, r, folder):
        """The folder's own reviewer names the file without changing its text."""
        for command in (f"cd {folder} && head -1 {KEY}.md; touch {KEY}.md", f"cp {folder}/{KEY}.md .git/copy.md",
                        f"D={folder}; test -s \"$D/{KEY}.md\""):
            self.assertIsNone(r.shell(command))
            self.counts_for_nobody(r, message=command)
            self.assertEqual(list((r.work / ".agents").glob("*.before")), [])   # kept for one command only...
            self.assertNotIn("before", " ".join(INTEGRITY.changed(r.work)))       # ...and not reported as missing

    def test_it_counts_for_nobody_even_once_read(self):
        own, stray = f"{REVIEWS}/promises", f"{REVIEWS}/promises-5-5"
        for by, folder in ((MAIN, own), (MAIN, stray), (IMPLEMENTER, own), (EVALUATOR, stray), (TESTER, own),
                           (TESTER, stray)):
            with self.subTest(by=by, folder=folder):
                r = Reviewed()
                r.start(by)
                r.start()
                self.assertIsNone(r.shell(f"mkdir -p {folder}; cd {folder}; " + heredoc(f"{KEY}.md", text()), by))
                self.counts_for_nobody(r)
                self.reads(r, folder)
                self.assertEqual((r.path / folder / f"{KEY}.md").read_text(), text())   # there, and not counted
                self.assertIn("promises: not sealed" if folder == own else "promises: no review", r.problems())

    def test_the_write_tool_refuses_it(self):
        r = Reviewed()
        for by in (MAIN, IMPLEMENTER, EVALUATOR, TESTER):
            for folder in ("promises", "promises-5-5"):
                with self.subTest(by=by, folder=folder):
                    self.assertEqual(r.write(f"{folder}/{KEY}.md", text(), by), "deny")
        self.assertFalse((r.path / REVIEWS).exists())

    def test_a_review_somebody_else_rewrote_no_longer_counts(self):
        r, folder = Reviewed(), f"{REVIEWS}/promises"
        r.start()
        r.write(f"promises/{KEY}.md", text("its own", "REJECT"))
        self.assertEqual(r.counted(), {"promises": "REJECT"})
        r.shell(f"cd {folder}; " + heredoc(f"{KEY}.md", text("not its own")), MAIN)
        self.reads(r, folder)

    def test_written_while_the_reviewer_runs_a_command_that_does_not_name_it(self):
        """A look at the file's mutation report, for example: the hook looks only at the reviews the command names."""
        r, own = Reviewed(), f"promises/{KEY}.md"
        r.write_file(f".claude/work/main/.mutants/{KEY}.json", "{}")
        r.start()

        def forge():
            (r.path / REVIEWS / "promises").mkdir(parents=True)
            (r.path / REVIEWS / own).write_text(text())
        r.shell(f"cat .claude/work/main/.mutants/{KEY}.json", meanwhile=forge)
        self.counts_for_nobody(r)

    @unittest.skipIf(os.geteuid() == 0, "root reads anything")
    def test_unreadable_until_the_reviewer_looks_at_it(self):
        """Not being able to read what was there isn't the same as nothing being there."""
        for folder in ("promises", "promises-5-5"):
            for locked in (f"{KEY}.md", ".", ".."):   # the file, its folder, then the whole of reviews/
                with self.subTest(folder=folder, locked=locked):
                    r = Reviewed()
                    r.start()
                    r.shell(f"mkdir -p {REVIEWS}/{folder}; cd {REVIEWS}/{folder}; " + heredoc(f"{KEY}.md", text())
                            + f"\nchmod 000 {locked}", MAIN)
                    r.shell(f"cd {REVIEWS}/..; chmod 755 reviews; cd reviews; chmod 755 {folder}; cd {folder}; "
                            f"chmod 644 {KEY}.md; cat {KEY}.md")
                    self.counts_for_nobody(r)
                    self.assertIn("what was there before the command", r.logged())

    def test_a_command_that_names_a_longer_name(self):
        """The review of packages/a/tests/test_behaviours.py, whose name ends like this one's, or a copy of this one."""
        rel = f"packages/a/{TESTS}"
        for longer, counts in ((f"{key_of(rel)}.md", {"promises": "ACCEPT"}), (f"{KEY}.md.bak", {})):
            with self.subTest(named=longer):
                r = Reviewed()
                r.also_map(rel)
                r.start()
                own = r.path / REVIEWS / "promises" / f"{KEY}.md"
                own.parent.mkdir(parents=True)
                r.shell(f"cd {REVIEWS}/promises; " + heredoc(longer, text()),
                        meanwhile=lambda: own.write_text(text("by somebody else")))
                self.assertEqual(r.counted(rel), counts)
                self.counts_for_nobody(r)

    def test_named_beside_a_review_of_its_own(self):
        """The command reads somebody else's file and saves another review: only that one is its save."""
        r, rel = Reviewed(), "tests/test_another.py"
        r.also_map(rel)
        r.start()
        folder = f"{REVIEWS}/promises"
        r.shell(f"mkdir -p {folder}; cd {folder}; " + heredoc(f"{key_of(rel)}.md", text()), MAIN)
        r.shell(f"cd {folder}; cat {key_of(rel)}.md; " + heredoc(f"{KEY}.md", text("its own")))
        self.assertEqual(r.counted(), {"promises": "ACCEPT"})
        self.counts_for_nobody(r, rel)

    def test_named_in_what_comes_with_the_command_only(self):
        """Claude Code sends a description with a command: a review named only there isn't the command's save."""
        r, rel = Reviewed(), "tests/test_another.py"
        r.also_map(rel)
        r.start()
        folder = f"{REVIEWS}/promises"
        r.shell(f"mkdir -p {folder}; cd {folder}; " + heredoc(f"{key_of(rel)}.md", text()), MAIN)
        r.shell(heredoc(f"{folder}/{KEY}.md", text()), description=f"Save it like {key_of(rel)}.md")
        self.assertEqual((r.counted(), r.counted(rel)), ({"promises": "ACCEPT"}, {}))

    @unittest.skipIf(os.geteuid() == 0, "root writes anywhere")
    def test_nothing_was_recorded_before_the_command(self):
        """`.agents` couldn't be used when the command started, and can when it ends: what was there isn't known."""
        own = f"{REVIEWS}/promises/{KEY}.md"
        for n, spoil in enumerate(UNUSABLE):
            for name, command in (("reads somebody else's", f"cat {own}"),
                                  ("saves its own", heredoc(own, text("own")))):
                with self.subTest(unusable=n, command=name):
                    r = Reviewed()
                    r.shell(f"mkdir -p {REVIEWS}/promises; cd {REVIEWS}/promises; " + heredoc(f"{KEY}.md", text()), MAIN)
                    spoil(r.work / ".agents")
                    r.shell(command, meanwhile=lambda: clear(r.work / ".agents"))
                    self.counts_for_nobody(r)
                    self.assertIn("what was there before the command wasn't recorded", r.logged())

    def test_what_the_file_was_before_the_command_is_unknown(self):
        """The record that the hook left before the command was deleted or changed since: no save is recognised."""
        spoils = {"deleted": lambda f: f.unlink(), "damaged": lambda f: f.write_text("{not json"),
                  "emptied": lambda f: f.write_text("{}")}
        for folder in ("promises", "promises-5-5"):
            for name, spoil in spoils.items():
                with self.subTest(folder=folder, record=name):
                    r, there = Reviewed(), f"{REVIEWS}/{folder}"
                    r.shell(f"mkdir -p {there}; cd {there}; " + heredoc(f"{KEY}.md", text()), MAIN)
                    seen = []

                    def meanwhile():
                        seen.extend((r.work / ".agents").iterdir())
                        spoil(seen[0])
                    r.shell(f"cat {there}/{KEY}.md", meanwhile=meanwhile)
                    self.assertEqual(len(seen), 1)
                    self.counts_for_nobody(r)
                    self.assertIn("review not sealed (promises, saved through the shell)", r.logged())


class WhatTheReviewerWasGiven(unittest.TestCase):
    """B7."""

    CHANGES = {   # what changes: (its file in the repository, a new text for it, what `check` says)
        "the test file": (TESTS, lambda n: f"# covers B1, edit {n}\n", "the test file changed"),
        "a behaviour": (".claude/work/main/INTENT.md", lambda n: intent_text(behaviours=(f"{B1} {n}",)),
                        "its behaviours or map entry changed"),
        "the map entry": (".claude/work/main/test-map.json", lambda n: json.dumps(
            {TESTS: {"behaviours": ["B1"], "command": f"true {n}"}}), "its behaviours or map entry changed"),
        "a behaviour's critical flag": (".claude/work/main/INTENT.md", lambda n: intent_text(
            behaviours=(B1.replace("B1:", "B1 (critical):"),)), "its behaviours or map entry changed"),
        "the behaviours it claims": (".claude/work/main/test-map.json", lambda n: json.dumps(
            {TESTS: {"behaviours": ["B1", "B9"], "command": "true"}}), "its behaviours or map entry changed"),
        "the mutation report": (f".claude/work/main/.mutants/{KEY}.json", lambda n: json.dumps({"n": n}),
                                "the mutation report changed"),
    }
    WAYS = {
        "Write": lambda r, t, by: r.write(f"promises/{KEY}.md", t, by),
        "Write, stray folder": lambda r, t, by: r.write(f"promises-5-5/{KEY}.md", t, by),
        "shell": lambda r, t, by: r.shell(f"mkdir -p {REVIEWS}/promises; " + heredoc(f"{REVIEWS}/promises/{KEY}.md", t), by),
        "shell, stray folder": lambda r, t, by: r.shell(
            f"mkdir -p {REVIEWS}/promises-5-5; " + heredoc(f"{REVIEWS}/promises-5-5/{KEY}.md", t), by),
    }

    def test_a_change_while_it_works_makes_its_review_stale(self):
        for what, (file, new, reason) in self.CHANGES.items():
            r = Reviewed()
            r.write_file(f".claude/work/main/.mutants/{KEY}.json", "{}")
            before = (r.path / file).read_text()
            for n, (way, save) in enumerate(self.WAYS.items()):
                with self.subTest(change=what, way=way):
                    by = reviewer("promises", f"h{n}")
                    r.start(by)
                    r.write_file(file, new(n))
                    self.assertIsNone(save(r, text(n), by))
                    # Nobody knows which version it read: the review stays stale once the change is taken back too.
                    for there in (new(n), before, new(n)):
                        r.write_file(file, there)
                        self.assertEqual(r.counted(), {})
                        self.assertIn(f"promises: stale, {reason} since the review", r.problems())
                    r.start(by)   # resumed after the change: it is given what is there now
                    self.assertIsNone(save(r, text(f"{n}, again"), by))
                    self.assertEqual(r.counted(), {"promises": "ACCEPT"})
                    r.write_file(file, before)   # that review was of the new version, not of this one
                    self.assertEqual(r.counted(), {})

    def test_a_mutation_report_that_appears_while_it_works(self):
        """`intent.py mutants` ends after the reviewer has started: it may never have seen the report."""
        for n, (way, save) in enumerate(self.WAYS.items()):
            with self.subTest(way=way):
                r = Reviewed()
                r.start()
                r.write_file(f".claude/work/main/.mutants/{KEY}.json", "{}")
                self.assertIsNone(save(r, text(n), PROMISES))
                self.assertEqual(r.counted(), {})
                self.assertIn("promises: stale, the mutation report changed since the review", r.problems())

    def test_a_critical_behaviours_report_changed_while_it_works(self):
        """Reviews of such a file count only with the report they were given, and `check` says it in its own words."""
        r = Reviewed()
        r.write_file("calc.py", "def add(a, b):\n    return a + b\n")
        r.write_file(".claude/work/main/INTENT.md", intent_text(behaviours=(B1.replace("B1:", "B1 (critical):"),)))
        r.write_map({TESTS: {"behaviours": ["B1"], "command": "true", "targets": {"B1": "calc.py::add"}}})
        for given, now, counts in (("{}", "{}", {"promises": "ACCEPT"}), ("{}", '{"n": 1}', {})):
            r.write_file(f".claude/work/main/.mutants/{KEY}.json", given)
            r.start()
            r.write_file(f".claude/work/main/.mutants/{KEY}.json", now)
            r.write(f"promises/{KEY}.md", text(now))
            self.assertEqual(r.counted(), counts)
        self.assertIn("promises: review predates the mutation report", r.problems())

    def test_a_mutation_report_deleted_while_it_works(self):
        r = Reviewed()
        report = r.work / ".mutants" / f"{KEY}.json"
        r.write_file(f".claude/work/main/.mutants/{KEY}.json", "{}")
        r.start()
        report.unlink()
        r.write(f"promises/{KEY}.md", text())
        self.assertEqual(r.counted(), {})
        self.assertIn("promises: stale, the mutation report is gone", r.problems())

    def test_nothing_changed(self):
        r = Reviewed()
        for n, (way, save) in enumerate(self.WAYS.items()):
            with self.subTest(way=way):
                by = reviewer("promises", f"h{n}")
                r.start(by)
                r.write_file("app.py", f"x = {n}\n")   # only what the review isn't about: the code, a behaviour that
                r.write_file(".claude/work/main/INTENT.md", intent_text(   # this file doesn't claim, another test file
                    behaviours=(B1, f"- B9: Given {n}, when it is read, then it is said")))
                r.also_map(f"tests/test_other_{n}.py")
                self.assertIsNone(save(r, text(n), by))
                self.assertEqual(r.counted(), {"promises": "ACCEPT"})


class TheReviewersStart(unittest.TestCase):
    """B7: what Lodestar knows of it, and what it does when it knows nothing."""


    def test_each_reviewer_is_held_to_its_own_start(self):
        """Whatever other reviewers were given since, one of the same kind included."""
        r, later = Reviewed(), reviewer("promises", "h2")
        r.start(PROMISES)
        r.write_file(TESTS, "# covers B1, edited\n")
        r.start(TESTER)
        r.start(later)
        r.write(f"promises/{KEY}.md", text(), PROMISES)
        r.write(f"tests/{KEY}.md", text(), TESTER)
        self.assertEqual(r.counted(), {"tests": "ACCEPT"})
        r.write(f"promises/{KEY}.md", text("of the edited file"), later)
        self.assertEqual(r.counted(), {"promises": "ACCEPT", "tests": "ACCEPT"})

    def test_a_start_where_there_is_no_task(self):
        r = Reviewed()
        shutil.rmtree(r.path / ".claude")
        r.start()
        self.assertFalse((r.path / ".claude").exists())   # the hook never creates the working folder

    def test_a_start_that_was_not_seen(self):
        """An older Claude Code, or hooks registered without SubagentStart: what is there at the save, as before."""
        for by, others in ((PROMISES, []), (PROMISES, [TESTER]), ({"agent_type": "test-reviewer-promises"}, [TESTER])):
            with self.subTest(by=by, others=others):
                r = Reviewed()
                for other in others:   # another agent's start says nothing about this one
                    r.start(other)
                r.write_file(TESTS, "# covers B1, edited\n")
                r.write(f"promises/{KEY}.md", text(), by)
                self.assertEqual(r.counted(), {"promises": "ACCEPT"})
                r.write_file(TESTS, "# covers B1, edited again\n")
                self.assertEqual(r.counted(), {})

    def test_a_start_that_cannot_be_read_back(self):
        def folder(f):
            f.unlink()
            f.mkdir()

        def not_a_folder(f):
            shutil.rmtree(f.parent)
            f.parent.write_text("not a folder")
        def current(f):   # well formed, and saying that the reviewer was given what is there now
            r.start(TESTER)
            (other,) = (g for g in f.parent.iterdir() if g != f)
            f.write_text(other.read_text())
        spoils = {"deleted": lambda f: f.unlink(), "damaged": lambda f: f.write_text("{not json"),
                  "rewritten": current, "a folder": folder, "no folder left": not_a_folder}
        for name, spoil in spoils.items():
            with self.subTest(record=name):
                r = Reviewed()
                r.start()
                r.write_file(TESTS, "# covers B1, edited\n")
                (record,) = (r.work / ".agents").iterdir()
                spoil(record)
                r.write(f"promises/{KEY}.md", text())
                self.assertEqual(r.counted(), {})
                self.assertIn(f"review not sealed (promises, {TESTS})", r.logged())

    @unittest.skipIf(os.geteuid() == 0, "root writes anywhere")
    def test_a_start_that_could_not_be_recorded(self):
        """Whatever kept it from being recorded, and even when it is gone by the time the review is saved."""
        shell = f"mkdir -p {REVIEWS}/promises; " + heredoc(f"{REVIEWS}/promises/{KEY}.md", text())
        saves = {"Write": lambda r: r.write(f"promises/{KEY}.md", text()), "shell": lambda r: r.shell(shell)}
        for n, spoil in enumerate(UNUSABLE):
            for mended in (False, True):
                for name, save in saves.items():
                    with self.subTest(unusable=n, mended=mended, save=name):
                        r = Reviewed()
                        spoil(r.work / ".agents")
                        r.start()
                        self.assertIn("is given wasn't recorded", r.logged())
                        if mended:
                            clear(r.work / ".agents")
                        self.assertIsNone(save(r))
                        self.assertEqual(r.counted(), {})
                        self.assertIn("review not sealed (promises, ", r.logged())
                        clear(r.work / ".agents")

    @unittest.skipIf(os.geteuid() == 0, "root writes anywhere")
    def test_a_records_folder_that_cannot_be_used_at_the_save(self):
        """The start wasn't seen, and nothing could have been kept of it."""
        for n, spoil in enumerate(UNUSABLE):
            with self.subTest(unusable=n):
                r = Reviewed()
                spoil(r.work / ".agents")
                r.write(f"promises/{KEY}.md", text())
                self.assertEqual(r.counted(), {})
                clear(r.work / ".agents")

    @unittest.skipIf(os.geteuid() == 0, "root writes anywhere")
    def test_a_start_that_could_not_be_recorded_costs_only_itself(self):
        r = Reviewed()
        r.start(TESTER)
        r.write(f"tests/{KEY}.md", text(), TESTER)
        (r.work / ".agents").chmod(0o500)
        r.start(PROMISES)
        (r.work / ".agents").chmod(0o700)
        r.write(f"promises/{KEY}.md", text(), PROMISES)
        self.assertEqual(r.counted(), {"tests": "ACCEPT"})

    def test_a_reviewer_that_saves_twice(self):
        """Its second save is held to the same start as the first one."""
        r = Reviewed()
        r.start()
        for note, counts in (("a first version", {"promises": "ACCEPT"}), ("a second one", {"promises": "ACCEPT"})):
            r.write(f"promises/{KEY}.md", text(note))
            self.assertEqual(r.counted(), counts)
        r.write_file(TESTS, "# covers B1, edited\n")
        r.write(f"promises/{KEY}.md", text("a third one"))
        self.assertEqual(r.counted(), {})

    def test_a_test_file_missing_or_not_mapped_at_the_start(self):
        rel, mapped = "tests/test_new.py", {"behaviours": ["B1"], "command": "true"}
        late = {"no map": lambda r: (r.work / "test-map.json").unlink(),
                "not in the map": lambda r: None,
                "no file": lambda r: r.write_map({TESTS: mapped, rel: mapped})}
        for name, before in late.items():
            with self.subTest(at_the_start=name):
                r = Reviewed()
                before(r)
                r.start()
                r.write_file(rel, "# covers B1\n")
                r.write_map({TESTS: mapped, rel: mapped})
                r.write(f"promises/{key_of(rel)}.md", text())
                self.assertEqual(r.counted(rel), {})
                self.assertIn(f"review not sealed (promises, {rel}): it was missing or not mapped", r.logged())
                r.start()
                r.write(f"promises/{key_of(rel)}.md", text("again"))
                self.assertEqual(r.counted(rel), {"promises": "ACCEPT"})

    def test_this_repository_sees_its_reviewers_start_too(self):
        """Its own settings, not the plugin's hooks.json, run the hooks of the sessions that work on Lodestar."""
        def commands(path, event):
            return [h["command"] for e in json.loads(path.read_text())["hooks"].get(event, []) for h in e["hooks"]]
        settings = ROOT / ".claude" / "settings.json"
        (stop,), (start,) = commands(settings, "Stop"), commands(settings, "SubagentStart")
        self.assertEqual(start, stop.replace(" stop", " subagent-start"))


if __name__ == "__main__":
    unittest.main()
