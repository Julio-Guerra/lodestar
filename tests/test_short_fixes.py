"""Unreadable files of the working folder never let a held session go (B1, B2), the shell guard refuses only a run of
`intent.py approve` (B3), `tests/run.py --failfast` stops early (B7) and `intent.py mutants` shows its progress (B8).
Run: python3 -m unittest -v tests.test_short_fixes"""
import json, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_shell_guard   # noqa: E402  (the module, so that its test classes aren't collected here too)
from test_behaviour_flow import B1, BRepo, key_of   # noqa: E402
from test_guards import KIT, approved   # noqa: E402
from test_intent import ROOT, Repo   # noqa: E402

bash, last_log, reason = test_shell_guard.bash, test_shell_guard.last_log, test_shell_guard.reason
SID = {"session_id": "s-1"}
CLARIFIED = "\n## Clarifications\n- none\n"


def folder_at(path):
    """Puts a folder holding a file where `path` is (or would be)."""
    if path.exists():
        path.unlink()
    path.mkdir()
    (path / "kept.txt").write_text("precious\n")


class TestUnreadableTrace(unittest.TestCase):
    """B1."""

    def finished(self):
        """A size M task with every condition met, and session s-1 held to it."""
        r = BRepo()
        r.write_behaviours(size="M", extra=CLARIFIED); r.approve(); r.accept_all()
        r.hook("post-tool", dict(r.edit("app.py", "Write"), **SID))
        (r.path / "app.py").write_text("x = 1\n")
        (r.work / "trace.md").write_text("B1 -> add -> test\n")
        r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)
        return r

    def test_an_unreadable_trace_holds_the_session(self):
        for name, damage in (("bytes", lambda f: f.write_bytes(b"B1 \xff\xfe\n")), ("folder", folder_at)):
            with self.subTest(name):
                r = self.finished()
                damage(r.work / "trace.md")
                for _ in range(3):
                    res = r.hook("stop", SID)
                    self.assertEqual(res.returncode, 2, res.stderr)
                    self.assertRegex(res.stderr, r"trace\.md can't be read")
                self.assertRegex(r.check().stdout, r"✗ .*trace\.md can't be read")

    def test_a_readable_trace_lets_it_go(self):
        self.assertEqual(self.finished().hook("stop", SID).returncode, 0)


class TestFolderInPlaceOfAnOwnFile(unittest.TestCase):
    """B2: .asked, .stop-blocks (a session that can't be told apart) and the session's own file."""

    CASES = ((".asked", SID), (".asked", {}), (".stop-blocks", {}), (".sessions/*", SID))

    def held(self, name, sid, verify="false"):
        """A task held by a failing criterion, with a folder where the named file goes."""
        r = Repo()
        r.write_intent(verify=verify); r.approve()
        if sid:
            r.hook("post-tool", dict(r.edit("app.py", "Write"), **sid))
        (r.path / "app.py").write_text("x = 1\n")
        folder_at(next(r.work.glob(name)) if "*" in name else r.work / name)
        return r

    def kept(self, r):
        return [f.read_text() for f in r.work.rglob("kept.txt")]

    def test_the_session_stays_held_then_is_handed_back_as_usual(self):
        for name, sid in self.CASES:
            with self.subTest(name=name, sid=sid):
                r = self.held(name, sid)
                for n in (1, 2, 3):
                    res = r.hook("stop", sid, env={"INTENT_MAX_BLOCKS": "3"})
                    self.assertEqual(res.returncode, 2, res.stderr)
                    self.assertIn(f"restart {n}/3", res.stderr)
                res = r.hook("stop", sid, env={"INTENT_MAX_BLOCKS": "3"})
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("handed back to you after 3 restarts", res.stdout)
                self.assertIn("Stopped after 3 restarts", (r.work / "needs-human").read_text())
                self.assertEqual(self.kept(r), ["precious\n"])

    def test_a_message_from_the_human_still_gets_its_reminder(self):
        for name, sid in self.CASES:
            with self.subTest(name=name, sid=sid):
                r = self.held(name, sid)
                res = r.hook("prompt", dict(sid, prompt="go on"))
                self.assertNotIn("internal error", res.stderr)
                self.assertIn("[Intent mode] Branch", res.stdout)
                self.assertEqual(r.hook("stop", sid).returncode, 2)
                self.assertEqual(self.kept(r), ["precious\n"])

    def test_a_stop_killed_during_its_check_lets_nothing_go(self):
        """The folder was moved aside before the check: the session's file must be back by then."""
        r = self.held(".sessions/*", SID, verify="if [ -f .git/die ]; then rm .git/die; kill -9 $PPID; sleep 5; fi; false")
        (r.path / ".git" / "die").write_text("")
        self.assertEqual(r.hook("stop", SID).returncode, -9)
        self.assertEqual(self.kept(r), ["precious\n"])
        res = r.hook("stop", SID)
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)

    def test_with_a_question_pending_nobody_knows_who_asked(self):
        """The exception: another session's question is pending and .asked is lost, so any session may be the one that
        asked. It is handed back, as for a question written by hand; once the question is gone, it is held again."""
        r = self.held(".sessions/*", SID)
        (r.work / "needs-human").write_text("Which one?\n")
        known = {"askers": ["another-session"], "hash": KIT.question_hash(KIT.Ctx(str(r.path)))}
        (r.work / ".asked").write_text(json.dumps(known))
        self.assertEqual(r.hook("stop", SID).returncode, 2)
        folder_at(r.work / ".asked")
        res = r.hook("stop", SID)
        self.assertEqual((res.returncode, res.stderr), (0, ""))
        self.assertEqual(len(self.kept(r)), 2)
        (r.work / "needs-human").unlink()
        self.assertEqual(r.hook("stop", SID).returncode, 2)

    def test_a_second_folder_is_kept_too(self):
        r = self.held(".stop-blocks", {})
        self.assertEqual(r.hook("stop").returncode, 2)
        folder_at(r.work / ".stop-blocks")
        self.assertEqual(r.hook("stop").returncode, 2)
        self.assertEqual(self.kept(r), ["precious\n"] * 2)


def approving(commands):
    return tuple(re.sub(r"\bclose\b", "approve", c) for c in commands)


class TestShellApprove(unittest.TestCase):
    """B3."""

    REFUSED = approving(test_shell_guard.TestShellClose.REFUSED) + (
        "python3 ~/.claude/intent-mode/intent.py approve",
        "python3 x/intent.py approve",
        "(sleep 1; echo YES) | script -q /dev/null python3 \"/x/intent.py\" approve",
        "python3 intent.py \"approve\"",
        "env -u CLAUDECODE script -q /dev/null python3 x.py approve",
        "unset CLAUDECODE; python3 x.py approve",
    )
    ALLOWED = approving(test_shell_guard.TestShellClose.ALLOWED) + (
        "sed -n 1,20p intent-mode/intent.py; grep -n approve tests/test_intent.py",
        "cat intent-mode/intent.py | grep -n approve",
        "python3 intent-mode/intent.py check && echo approve",
        "python3 intent-mode/intent.py status\ngrep -rn 'def approve' tests",
        "python3 - <<'EOF'\ntext = open('intent-mode/intent.py').read()\nprint(text.count('approve'))\nEOF",
        "git show HEAD:intent-mode/intent.py | grep approve",
    )

    def test_a_run_is_refused(self):
        r = approved()
        for cmd in self.REFUSED:
            with self.subTest(cmd=cmd):
                self.assertIn("approve", cmd)
                self.assertEqual(bash(r, cmd), "deny")
                self.assertIn("approving the intent is the human's job", reason(r, cmd))
                self.assertTrue(last_log(r).endswith("deny bash-approve"))

    def test_naming_it_is_not(self):
        r = approved()
        for cmd in self.ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertIsNone(bash(r, cmd))


class TestFailfast(unittest.TestCase):
    """B7: tests/run.py copied into a throwaway project. Each made-up test leaves a file named after it."""

    MARK = "import pathlib, time, unittest\ndef mark(name): pathlib.Path(name + '.ran').write_text('')\n\n"
    # The largest class runs first: with one worker, TestA fails before TestB starts.
    ONE_BY_ONE = ("class TestA(unittest.TestCase):\n    def test_1(self): mark('a1'); self.fail('first')\n"
                  "    def test_2(self): mark('a2')\n    def test_3(self): mark('a3')\n\n"
                  "class TestB(unittest.TestCase):\n    def test_1(self): mark('b1')\n    def test_2(self): mark('b2')\n\n"
                  "class TestC(unittest.TestCase):\n    def test_1(self): mark('c1')\n")
    # TestFails waits for the other worker's test to be under way before it fails.
    SIDE_BY_SIDE = ("class TestFails(unittest.TestCase):\n    def test_1(self):\n"
                    "        end = time.monotonic() + 60\n"
                    "        while not pathlib.Path('slow1.ran').exists() and time.monotonic() < end: time.sleep(.02)\n"
                    "        self.fail('first')\n    def test_2(self): mark('fails2')\n\n"
                    "class TestSlow(unittest.TestCase):\n    def tearDown(self): mark('cleaned')\n"
                    "    def test_1(self): mark('slow1'); time.sleep(3)\n    def test_2(self): mark('slow2')\n")

    def run_it(self, body, *args):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        project = Path(tmp.name)
        (project / "tests").mkdir()
        shutil.copy(ROOT / "tests" / "run.py", project / "tests" / "run.py")
        (project / "tests" / "test_made_up.py").write_text(self.MARK + body)
        res = subprocess.run([sys.executable, "tests/run.py", *args], cwd=project, capture_output=True, text=True,
                             timeout=120)
        return res, sorted(f.stem for f in project.glob("*.ran"))

    def test_it_stops_at_the_first_failing_test(self):
        res, ran = self.run_it(self.ONE_BY_ONE, "--failfast", "-j", "1")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertEqual(ran, ["a1"])
        self.assertIn("AssertionError: first", res.stdout)
        self.assertIn("2 classes not run", res.stdout)
        self.assertIn("Ran 1 tests from 1 classes", res.stdout)

    def test_without_it_every_test_runs(self):
        res, ran = self.run_it(self.ONE_BY_ONE, "-j", "1")
        self.assertEqual(res.returncode, 1)
        self.assertEqual(ran, ["a1", "a2", "a3", "b1", "b2", "c1"])
        self.assertNotIn("not run", res.stdout)

    def test_a_test_under_way_in_another_worker_ends_normally(self):
        res, ran = self.run_it(self.SIDE_BY_SIDE, "--failfast", "-j", "2")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertEqual(ran, ["cleaned", "slow1"])

    def test_nothing_changes_when_every_test_passes(self):
        res, ran = self.run_it(self.ONE_BY_ONE.replace("; self.fail('first')", ""), "--failfast", "-j", "2")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(len(ran), 6)
        self.assertNotIn("not run", res.stdout)

    def test_a_failure_outside_a_test_stops_it_too(self):
        res, ran = self.run_it(self.ONE_BY_ONE.replace("class TestA(unittest.TestCase):\n", "class TestA(unittest.TestCase):\n"
                               "    @classmethod\n    def setUpClass(cls): raise RuntimeError('no set-up')\n"),
                               "--failfast", "-j", "1")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertEqual(ran, [])
        self.assertIn("RuntimeError: no set-up", res.stdout)
        self.assertIn("2 classes not run", res.stdout)

    def test_a_module_that_cannot_load_stops_it_before_any_test(self):
        res, ran = self.run_it(self.ONE_BY_ONE, "--failfast", "tests.test_made_up", "tests.test_missing")
        self.assertEqual(res.returncode, 1)
        self.assertEqual(ran, [])
        self.assertIn("tests.test_missing", res.stdout)
        self.assertIn("3 classes not run", res.stdout)


class TestMutantsProgress(unittest.TestCase):
    """B8."""

    def task(self):
        r = BRepo()
        r.write_behaviours(behaviours=(B1.replace("B1:", "B1 (critical):"),)); r.approve()
        return r

    def test_n_of_N_on_stderr_only(self):
        r = self.task()
        res = r.mutants("tests/test_behaviours.py")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        file = r.work / ".mutants" / (key_of("tests/test_behaviours.py") + ".json")
        written, report = file.read_bytes(), json.loads(file.read_text())
        total = len(report["mutants"])
        self.assertGreater(total, 1)
        self.assertEqual(re.findall(r"mutant (\d+ of \d+)", res.stderr),
                         [f"{n} of {total}" for n in range(1, total + 1)])
        # The report and stdout are those of a run that shows no progress.
        mod, bmod = KIT.kit_module("mutants")[0], KIT.behaviours_module()[0]
        silent = mod.run_mutants(KIT.Ctx(str(r.path)), "tests/test_behaviours.py", bmod, KIT.run_shell)
        self.assertEqual(file.read_bytes(), written)
        self.assertEqual(res.stdout, mod.summary(silent, str(file.relative_to(r.work.parents[2]))) + "\n")
        self.assertTrue(all(set(m) == {"id", "target", "description", "result"} for m in report["mutants"]))
        self.assertEqual([m["result"] for m in report["mutants"]], ["survived"] * total)   # the command is `true`

    def test_each_line_comes_before_its_mutant_runs(self):
        r = self.task()
        events = []

        def run_shell(command, cwd, timeout, **kw):
            events.append("run")
            return 0, ""
        mod, bmod = KIT.kit_module("mutants")[0], KIT.behaviours_module()[0]
        report = mod.run_mutants(KIT.Ctx(str(r.path)), "tests/test_behaviours.py", bmod, run_shell, events.append)
        total = len(report["mutants"])
        self.assertEqual(events[0], "run")   # the unmutated code
        self.assertEqual(events[2::2], ["run"] * total)
        self.assertEqual([re.search(r"\d+ of \d+", line)[0] for line in events[1::2]],
                         [f"{n} of {total}" for n in range(1, total + 1)])


if __name__ == "__main__":
    unittest.main()
