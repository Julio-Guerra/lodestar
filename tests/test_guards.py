"""Pre-tool guards of the edit tools: paths spelled in another case (B1-B6); the shell guard is in
tests/test_shell_guard.py. Hook tests feed the JSON Claude Code sends, in throwaway repositories; the comparison logic is also tested directly, so every case-folding rule is exercised on case-sensitive Linux CI too.
Run: python3 -m unittest -v tests.test_guards"""
import importlib.util, json, os, sys, tempfile, types, unittest, warnings
from pathlib import Path
from unittest import mock
warnings.simplefilter("ignore", ResourceWarning)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_behaviour_flow import BRepo   # noqa: E402
from test_intent import SCRIPT, Repo   # noqa: E402


def load_kit():
    spec = importlib.util.spec_from_file_location("lodestar_kit_guards", SCRIPT)
    kit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(kit)
    return kit


KIT = load_kit()
REAL_LEXISTS, REAL_SAMEFILE = os.path.lexists, os.path.samefile
NO_PROMPT = ("bypassPermissions", "dontAsk")


def approved(protected=None):
    r = Repo()
    r.write_intent(protected=protected); r.approve()
    return r


def decided(r, payload):
    """The hook's decision, after checking it ran cleanly: a crash also prints no decision, so an allowed case
    must not pass because the hook failed."""
    res = r.hook("pre-tool", payload)
    if res.returncode != 0 or "internal error" in res.stderr:
        raise AssertionError(f"the hook failed: rc={res.returncode} stderr={res.stderr[-500:]}")
    return r.decision(res)


def write(r, path, mode=None, agent=None, tool="Write"):
    """PreToolUse of an edit tool on an absolute or repository-relative path: the decision."""
    p = {"tool_name": tool, "tool_input": {"file_path": path if os.path.isabs(path) else str(r.path / path)}}
    if mode:
        p["permission_mode"] = mode
    if agent:
        p["agent_type"] = agent
    return decided(r, p)


def post(r, path, agent=None, tool="Write"):
    p = {"tool_name": tool, "tool_input": {"file_path": path if os.path.isabs(path) else str(r.path / path)}}
    if agent:
        p["agent_type"] = agent
    return r.hook("post-tool", p)


def approved_with_test():
    """An approved task whose protected test, tests/test_add.py, exists."""
    r = Repo()
    (r.path / "tests").mkdir()
    (r.path / "tests" / "test_add.py").write_text("strict = True\n")
    r.write_intent(protected=["tests/test_add.py"]); r.approve()
    return r


def upper_root(r):
    """The repository root spelled in upper case: the same folder on a case-insensitive disk, a missing one on a
    case-sensitive disk. Either way it is this repository."""
    return str(r.path.resolve()).upper()


class TestSourceOfTruthInAnotherCase(unittest.TestCase):
    """B1: INTENT.md, criteria.json and protected tests, any part spelled in another case."""

    SPELLINGS = (".CLAUDE/work/main/INTENT.md", ".claude/WORK/main/intent.md", ".claude/work/MAIN/Intent.Md",
                 ".Claude/Work/Main/CRITERIA.JSON", "TESTS/test_add.py", "tests/TEST_ADD.PY")

    def test_every_spelling_asks(self):
        r = approved(protected=["tests/test_add.py"])
        for path in self.SPELLINGS:
            with self.subTest(path=path):
                self.assertEqual(write(r, path), "ask")
                self.assertEqual(write(r, path, tool="Edit"), "ask")

    def test_the_root_in_another_case_asks(self):
        r = approved()
        self.assertEqual(write(r, upper_root(r) + "/.claude/work/main/INTENT.md"), "ask")

    def test_no_prompt_modes_deny(self):
        r = approved(protected=["tests/test_add.py"])
        for mode in NO_PROMPT:
            for path in self.SPELLINGS:
                with self.subTest(mode=mode, path=path):
                    self.assertEqual(write(r, path, mode=mode), "deny")

    def test_exact_spelling_still_asks(self):
        r = approved(protected=["tests/test_add.py"])
        for path in (".claude/work/main/INTENT.md", ".claude/work/main/criteria.json", "tests/test_add.py"):
            self.assertEqual(write(r, path), "ask", path)

    def test_an_approved_edit_in_another_case_is_relocked(self):
        """The file on disk changes (the edit went through), then PostToolUse names it in another case: the task
        stays approved, and the lock is keyed by the file's real spelling."""
        r = approved()
        (r.work / "INTENT.md").write_text("# Goal\nAdd two numbers, and subtract.\n")
        self.assertIn("without approval", r.cli("status").stdout)
        post(r, ".CLAUDE/work/main/intent.md")
        self.assertNotIn("without approval", r.cli("status").stdout)
        self.assertIsNone(write(r, "app.py"))
        lock = json.loads((r.work / ".lock.json").read_text())
        self.assertIn(".claude/work/main/INTENT.md", lock["hashes"])
        self.assertFalse(any(k != k.replace("CLAUDE", "claude") for k in lock["hashes"]))

    def test_every_kind_of_file_is_relocked(self):
        """INTENT.md, criteria.json and a protected test, each named by another folder, file or root spelling."""
        for rel, spelled in ((".claude/work/main/criteria.json", ".claude/work/main/CRITERIA.json"),
                             (".claude/work/main/criteria.json", ".CLAUDE/work/main/criteria.json"),
                             ("tests/test_add.py", "TESTS/test_add.py"), ("tests/test_add.py", "tests/Test_Add.PY"),
                             ("tests/test_add.py", None), (".claude/work/main/INTENT.md", None)):
            with self.subTest(rel=rel, spelled=spelled or "the root in upper case"):
                r = approved_with_test()
                f = r.path / rel
                before = json.loads((r.work / ".lock.json").read_text())["hashes"]
                f.write_text(f.read_text() + "\n")
                self.assertIn(f"changed without approval: {rel}", r.cli("status").stdout)
                post(r, spelled or f"{upper_root(r)}/{rel}")
                self.assertNotIn("without approval", r.cli("status").stdout)
                self.assertIsNone(write(r, "app.py"))
                after = json.loads((r.work / ".lock.json").read_text())["hashes"]
                self.assertEqual(set(after), set(before))   # keyed by the real spelling, nothing added
                self.assertEqual({k for k in after if after[k] != before[k]}, {rel})

    def test_only_the_approved_file_is_relocked(self):
        r = approved_with_test()
        for f in (r.work / "INTENT.md", r.path / "tests" / "test_add.py"):
            f.write_text(f.read_text() + "\n")
        post(r, ".CLAUDE/work/main/intent.md")
        out = r.cli("status").stdout
        self.assertIn("changed without approval: tests/test_add.py", out)
        self.assertNotIn("changed without approval: .claude/work/main/INTENT.md", out)

    def test_the_behaviour_flow_asks_and_relocks_too(self):
        r = BRepo()
        r.write_behaviours(); r.approve()
        f = r.work / "INTENT.md"
        f.write_text(f.read_text() + "\n")
        self.assertEqual(write(r, ".CLAUDE/work/main/intent.md"), "ask")
        self.assertEqual(write(r, ".CLAUDE/work/main/intent.md", mode="dontAsk"), "deny")
        self.assertIn("without approval", r.cli("status").stdout)
        post(r, ".CLAUDE/work/main/intent.md")
        self.assertIn("Intent: approved", r.cli("status").stdout)

    def test_an_unformatted_intent_is_sent_back_the_same(self):
        """The one-sentence-per-line refusal that comes before the prompt (intent-mode/sentences.py) knows the intent in
        any spelling too."""
        def answer(path):
            r = BRepo()
            text = "# Intent: add two numbers\n\nFlow: behaviours\n\n## Goal\nAdd two numbers. Keep the sign.\n"
            res = r.hook("pre-tool", {"tool_name": "Write", "session_id": "s-1", "tool_use_id": "call-1",
                                      "tool_input": {"file_path": str(r.path / path), "content": text}})
            out = json.loads(res.stdout)["hookSpecificOutput"]
            return out["permissionDecision"], out["permissionDecisionReason"]
        exact = answer(".claude/work/main/INTENT.md")
        self.assertEqual(exact[0], "deny")
        self.assertIn("Add two numbers.\nKeep the sign.", exact[1])
        self.assertEqual(answer(".CLAUDE/work/main/intent.md"), exact)

    def test_an_unapproved_edit_in_another_case_is_not_relocked(self):
        r = approved()
        (r.work / "INTENT.md").write_text("# Goal\nSomething else.\n")
        r.hook("post-tool", {"tool_name": "Write", "permission_mode": "bypassPermissions",
                             "tool_input": {"file_path": str(r.path / ".CLAUDE/work/main/INTENT.md")}})
        self.assertIn("without approval", r.cli("status").stdout)


class TestVerdictAndKitStateInAnotherCase(unittest.TestCase):
    """B2: eval.md, mapping.md, reviews, kit files and .mutants/ keep their deny in any spelling."""

    def test_verdict_and_mapping_denied(self):
        r = approved()
        for path in (".claude/work/main/EVAL.md", ".claude/WORK/main/eval.md", ".CLAUDE/work/main/Eval.MD",
                     "sub/../.CLAUDE/./work/main/eval.md",
                     ".claude/work/main/MAPPING.md", ".Claude/work/main/mapping.MD"):
            with self.subTest(path=path):
                self.assertEqual(write(r, path), "deny")
                self.assertEqual(write(r, path, agent="intent-implementer"), "deny")

    def test_reviews_denied_to_others(self):
        r = approved()
        for path in (".claude/work/main/REVIEWS/promises/tests_x.md", ".CLAUDE/work/main/reviews/promises/x.md",
                     ".claude/work/main/Reviews/promises/x.md"):
            with self.subTest(path=path):
                self.assertEqual(write(r, path), "deny")
                self.assertEqual(write(r, path, agent="test-reviewer-tests"), "deny")

    def test_kit_files_and_mutants_denied(self):
        r = approved()
        for path in (".claude/work/main/.LOCK.json", ".CLAUDE/work/main/.eval-seal", ".claude/work/main/.Hooks.Log",
                     ".claude/work/main/.CHECK-CACHE", ".claude/work/main/.MUTANTS/a.json",
                     ".Claude/Work/Main/.mutants/sub/b.json", ".claude/work/main/.APPROVED/INTENT.md",
                     ".claude/WORK/main/.sessions/abc", ".claude/work/main/.Stop-Blocks", ".claude/work/main/.ASKED",
                     ".CLAUDE/work/main/.asked-before", ".claude/work/main/.Tree-Last",
                     ".claude/work/main/.METRICS.jsonl", ".claude/work/main/.Mapping-Seal",
                     ".claude/work/main/.review-seals.JSON", ".claude/work/main/.INTEGRITY.json",
                     ".CLAUDE/work/main/.integrity.json"):
            with self.subTest(path=path):
                self.assertEqual(write(r, path), "deny")
                self.assertEqual(write(r, path, tool="Edit"), "deny")

    def test_every_record_the_kit_lists_is_denied(self):
        """Its own lists, so that a record added to them later is tried here too."""
        r = approved()
        for name in KIT.KIT_FILES + tuple(f"{folder}/a.md" for folder in KIT.KIT_DIRS):
            with self.subTest(name=name):
                self.assertEqual(write(r, f".CLAUDE/work/main/{name.upper()}"), "deny")

    def test_links_to_guarded_files(self):
        """A link is judged by what it leads to, even while that file doesn't exist yet."""
        r = approved()
        for name, target, decision in (("dangling.md", ".claude/work/main/eval.md", "deny"),
                                       ("goal.md", ".CLAUDE/work/main/INTENT.md", "ask")):
            os.symlink(str(r.path / target), str(r.path / name))
            self.assertEqual(write(r, name), decision, name)

    def test_the_evaluator_writes_and_seals_in_another_case(self):
        r = approved()
        spelled = ".CLAUDE/work/main/EVAL.md"
        self.assertIsNone(write(r, spelled, agent="intent-evaluator"))
        (r.work / "eval.md").write_text("VERDICT: PASS\n")
        post(r, spelled, agent="intent-evaluator")
        self.assertTrue((r.work / ".eval-seal").exists())
        self.assertIn("independent evaluator: PASS", r.cli("check").stdout)


class TestSettingsInAnotherCase(unittest.TestCase):
    """B3."""

    def test_settings_ask(self):
        r = approved()
        for path in (".CLAUDE/settings.json", ".claude/Settings.Local.json", ".Claude/SETTINGS.JSON"):
            with self.subTest(path=path):
                self.assertEqual(write(r, path), "ask")


class TestOffSwitch(unittest.TestCase):
    """B4: `.claude/work/OFF`, or anything under it, turns Lodestar off: the edit tools need the human's approval."""

    PATHS = (".claude/work/OFF", ".CLAUDE/work/off", ".claude/WORK/Off", ".claude/work/OFF/anything",
             ".claude/work/off/x/y.txt")

    def test_asks_on_an_approved_task(self):
        r = approved()
        for path in self.PATHS:
            with self.subTest(path=path):
                res = r.hook("pre-tool", {"tool_name": "Write", "tool_input": {"file_path": str(r.path / path)}})
                self.assertEqual(r.decision(res), "ask")
                reason = json.loads(res.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
                self.assertTrue(reason.startswith("Intent mode:"), reason)
                self.assertIn("off", reason.lower())

    def test_denied_without_prompts(self):
        r = approved()
        for mode in NO_PROMPT:
            for path in self.PATHS:
                with self.subTest(mode=mode, path=path):
                    self.assertEqual(write(r, path, mode=mode), "deny")

    def test_denied_without_an_approved_intent(self):
        r = Repo()
        for path in self.PATHS:
            self.assertEqual(write(r, path), "deny", path)

    def test_similar_names_stay_ordinary(self):
        r = approved()
        for path in (".claude/work/OFFICE.md", "docs/OFF", ".claude/work/main/OFF"):
            self.assertIsNone(write(r, path), path)


class TestRootSpellings(unittest.TestCase):
    """B5: the root in another case, or reached through a symlink, is this repository."""

    def test_code_denied_before_approval(self):
        r = Repo()
        self.assertEqual(write(r, upper_root(r) + "/app.py"), "deny")
        self.assertEqual(write(r, upper_root(r) + "/src/new/module.py"), "deny")

    def test_code_through_a_symlink_denied_before_approval(self):
        r = Repo()
        holder = tempfile.TemporaryDirectory()
        link = Path(holder.name) / "link"
        os.symlink(str(r.path), str(link))
        self.assertEqual(write(r, str(link / "app.py")), "deny")
        holder.cleanup()

    def test_symlink_to_the_root_in_another_case(self):
        r = Repo()
        holder = tempfile.TemporaryDirectory()
        link = Path(holder.name) / "link"
        os.symlink(upper_root(r), str(link))   # dangling on a case-sensitive disk
        self.assertEqual(write(r, str(link / "app.py")), "deny")
        holder.cleanup()

    def test_rules_hold_for_the_other_root_spellings_once_approved(self):
        r = approved()
        holder = tempfile.TemporaryDirectory()
        link = Path(holder.name) / "link"
        os.symlink(str(r.path), str(link))
        for root in (upper_root(r), str(link)):
            with self.subTest(root=root):
                self.assertEqual(write(r, root + "/.claude/work/main/criteria.json"), "ask")
                self.assertEqual(write(r, root + "/.claude/work/main/criteria.json", mode="dontAsk"), "deny")
                self.assertEqual(write(r, root + "/.claude/work/main/eval.md"), "deny")
                self.assertEqual(write(r, root + "/.claude/work/main/.lock.json"), "deny")
                self.assertEqual(write(r, root + "/.claude/settings.json"), "ask")
                self.assertEqual(write(r, root + "/.claude/work/OFF"), "ask")
                self.assertEqual(write(r, root + "/.claude/work/OFF", mode="bypassPermissions"), "deny")
                self.assertIsNone(write(r, root + "/app.py"))
        holder.cleanup()


class TestOutsideAndErrors(unittest.TestCase):
    """B6, through the comparison itself: outside paths, a case-twin sibling, an error in the same-folder test."""

    def setUp(self):
        self.holder = tempfile.TemporaryDirectory()
        base = Path(self.holder.name).resolve()
        self.root = base / "repo"
        (self.root / ".claude" / "work" / "main").mkdir(parents=True)
        self.ctx = KIT.Ctx.__new__(KIT.Ctx)
        self.ctx.root = self.root
        self.ctx.work = self.root / ".claude" / "work" / "main"
        self.ctx._memo = {}

    def tearDown(self):
        self.holder.cleanup()

    def test_outside_paths_get_no_decision(self):
        r = Repo()   # no approved intent: any path inside would be denied, so no decision means outside
        self.assertEqual(write(r, "elsewhere.txt"), "deny")
        for path in ("/tmp/elsewhere.txt", str(Path(self.holder.name) / "INTENT.md"),
                     str(Path(self.holder.name) / ".claude/work/main/eval.md"), str(r.path) + "-twin/app.py"):
            with self.subTest(path=path):
                self.assertIsNone(write(r, path))
        self.assertFalse(self.ctx.in_repo(str(self.root.parent / "other" / "INTENT.md")))

    def test_a_case_twin_sibling_on_disk_is_outside(self):
        twin = self.root.parent / "REPO"
        exists = lambda p: True if str(p) == str(twin) else REAL_LEXISTS(p)
        same = lambda a, b: False if str(twin) in (str(a), str(b)) else REAL_SAMEFILE(a, b)
        with mock.patch.object(KIT.os.path, "lexists", side_effect=exists), \
                mock.patch.object(KIT.os.path, "samefile", side_effect=same):
            self.assertFalse(self.ctx.in_repo(str(twin / "app.py")))
            self.assertFalse(self.ctx.in_work(str(twin / ".claude/work/main/INTENT.md")))
            self.assertTrue(self.ctx.in_repo(str(self.root / "app.py")))

    def test_a_missing_twin_is_this_repository(self):
        twin = self.root.parent / "REPO"
        exists = lambda p: False if str(p) == str(twin) else REAL_LEXISTS(p)
        with mock.patch.object(KIT.os.path, "lexists", side_effect=exists):
            self.assertTrue(self.ctx.in_repo(str(twin / "app.py")))
            self.assertTrue(self.ctx.same(str(twin / ".claude/work/main/eval.md"), self.ctx.work / "eval.md"))
            self.assertEqual(self.ctx.key(str(twin)), ())

    def test_an_error_in_the_same_folder_test_counts_as_inside(self):
        twin = self.root.parent / "REPO"
        exists = lambda p: True if str(p) == str(twin) else REAL_LEXISTS(p)
        with mock.patch.object(KIT.os.path, "lexists", side_effect=exists), \
                mock.patch.object(KIT.os.path, "samefile", side_effect=OSError("unreadable")):
            self.assertTrue(self.ctx.in_repo(str(twin / "app.py")))
            self.assertTrue(self.ctx.in_repo(str(self.root.parent / "elsewhere" / "app.py")))
            self.assertTrue(self.ctx.in_repo("/lodestar-missing-file.txt"))   # only `/` itself can be compared
            self.assertEqual(self.ctx.key(str(twin / "app.py")), ("app.py",))
            self.assertEqual(self.ctx.key(str(self.root.parent / "elsewhere" / "app.py")), ("elsewhere", "app.py"))

    def test_another_name_for_the_root_on_disk_is_inside(self):
        alias = self.root.parent / "alias"
        alias.mkdir()
        same = lambda a, b: True if {str(a), str(b)} == {str(alias), str(self.root)} else REAL_SAMEFILE(a, b)
        with mock.patch.object(KIT.os.path, "samefile", side_effect=same):
            self.assertTrue(self.ctx.in_work(str(alias / ".claude/work/main/x.md")))
            self.assertFalse(self.ctx.in_repo(str(self.root.parent / "elsewhere" / "x.md")))
            self.assertEqual(self.ctx.key(str(alias / "x.md")), ("x.md",))
            self.assertEqual(self.ctx.key(str(alias / "a" / "x.md")), ("a", "x.md"))

    def test_a_path_that_cannot_be_resolved_is_still_compared(self):
        """Python 3.9's Path.resolve() raises on a symlink loop: the path is then taken as written."""
        self.ctx._root_resolved()
        real = KIT.Path.resolve
        def resolve(path, *a, **k):
            if "LOOP" in str(path):
                raise RuntimeError("Symlink loop")
            return real(path, *a, **k)
        with mock.patch.object(KIT.Path, "resolve", resolve):
            self.assertEqual(self.ctx.key(str(self.root / "LOOP" / ".CLAUDE" / "x.md")), ("loop", ".claude", "x.md"))

    def test_keys_fold_case_only(self):
        self.assertEqual(self.ctx.key(str(self.root / ".CLAUDE/Work/MAIN/Eval.md")),
                         (".claude", "work", "main", "eval.md"))
        self.assertIsNone(self.ctx.key(str(self.root.parent / "elsewhere")))
        self.assertFalse(self.ctx.same(str(self.root / "a.md"), self.root / "b.md"))

    def test_protected_files_that_differ_only_by_case(self):
        """Two files on a case-sensitive disk: an approved edit of one must not relock the other."""
        upper, lower = self.root / "tests" / "Foo.py", self.root / "tests" / "foo.py"
        with mock.patch.object(KIT.Ctx, "protected_files", return_value=[upper, lower]):
            self.assertEqual(self.ctx.protected_match(str(lower)), lower)
            self.assertEqual(self.ctx.protected_match(str(upper)), upper)
            self.assertEqual(self.ctx.protected_match(str(self.root / "tests" / "FOO.py")), upper)

    def test_canonical_spelling_follows_the_disk(self):
        (self.ctx.work / "INTENT.md").write_text("x")
        self.assertEqual(self.ctx.canon_rel(str(self.root / ".CLAUDE/WORK/main/intent.md")),
                         ".claude/work/main/INTENT.md")
        self.assertEqual(self.ctx.canon_rel(str(self.root / ".claude/work/main/NEW.md")), ".claude/work/main/NEW.md")


