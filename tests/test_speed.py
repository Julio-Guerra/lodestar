"""Speed task: the parallel test runner, fewer git calls per hook call (with a fingerprint that stays correct and a
held session that stays held), and path-independent assertions. Run: python3 -m unittest -v tests.test_speed"""
import json, os, re, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from tests.test_intent import ROOT, SCRIPT, Repo, run

RUNNER = ROOT / "tests" / "run.py"
A = {"session_id": "session-A"}
OLD_SUITE = "tests.test_intent tests.test_scenarios"   # the start of the sequential command the runner replaces


def load_intent():
    """The kit's script as a module, to call Ctx in-process."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("intent_speed_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def commit(path, msg="c"):
    run(["git", "add", "-A"], path)
    run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", msg], path)


# ---------------------------------------------------------------- the runner
class TestRunner(unittest.TestCase):
    """tests/run.py, run in a throwaway project holding a copy of it and made-up test modules."""

    def project(self, modules):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tests = Path(tmp.name) / "tests"
        tests.mkdir()
        shutil.copy(RUNNER, tests / "run.py")
        for name, body in modules.items():
            (tests / f"{name}.py").write_text("import os, time, unittest\n\n" + body)
        return Path(tmp.name)

    def runner(self, project, *args):
        return subprocess.run([sys.executable, "tests/run.py", *args], cwd=project, capture_output=True, text=True,
                              timeout=120)

    PASSING = ("class TestA(unittest.TestCase):\n    def test_one(self): pass\n    def test_two(self): pass\n\n"
               "class TestB(unittest.TestCase):\n    def test_three(self): pass\n")

    def test_all_passing_exits_zero_and_counts_every_test(self):
        res = self.runner(self.project({"test_ok": self.PASSING}))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Ran 3 tests", res.stdout)
        self.assertIn("OK", res.stdout)

    def test_every_test_module_is_found_without_naming_it(self):
        p = self.project({"test_ok": self.PASSING,
                          "test_new": "class TestNew(unittest.TestCase):\n    def test_x(self): pass\n",
                          "helper": "class TestNotAModule(unittest.TestCase):\n    def test_y(self): pass\n"})
        res = self.runner(p)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Ran 4 tests", res.stdout)   # test_new found; helper.py is not a test module

    def test_a_failure_is_printed_with_its_traceback_and_fails_the_run(self):
        p = self.project({"test_ok": self.PASSING, "test_bad": (
            "class TestBad(unittest.TestCase):\n    def test_wrong(self):\n"
            "        self.assertEqual(1, 2, 'the-failure-message')\n")})
        res = self.runner(p)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("test_wrong", res.stdout)
        self.assertIn("Traceback", res.stdout)
        self.assertIn("the-failure-message", res.stdout)
        self.assertIn("Ran 4 tests", res.stdout)   # the other classes still ran

    def test_an_error_fails_the_run(self):
        p = self.project({"test_err": "class TestErr(unittest.TestCase):\n    def test_boom(self):\n"
                                      "        raise RuntimeError('boom-error')\n"})
        res = self.runner(p)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("boom-error", res.stdout)

    def test_a_module_that_fails_to_import_fails_the_run(self):
        p = self.project({"test_ok": self.PASSING, "test_broken": "import no_such_module_anywhere\n"})
        res = self.runner(p)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("test_broken", res.stdout + res.stderr)

    def test_a_worker_that_dies_fails_the_run(self):
        p = self.project({"test_ok": self.PASSING,
                          "test_dies": "class TestDies(unittest.TestCase):\n    def test_exit(self): os._exit(3)\n"})
        res = self.runner(p)
        self.assertNotEqual(res.returncode, 0)

    def test_an_unexpected_success_fails_the_run(self):
        p = self.project({"test_xs": "class TestXs(unittest.TestCase):\n    @unittest.expectedFailure\n"
                                     "    def test_lucky(self): pass\n"})
        self.assertNotEqual(self.runner(p).returncode, 0)

    def test_classes_run_in_parallel_with_j(self):
        body = "".join(f"class TestSlow{i}(unittest.TestCase):\n    def test_wait(self): time.sleep(2)\n\n"
                       for i in range(3))
        p = self.project({"test_slow": body})
        started = time.monotonic()
        res = self.runner(p, "-j", "3")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertLess(time.monotonic() - started, 5.5)   # sequential would take 6 s at least
        self.assertIn("3 workers", res.stdout)
        res = self.runner(p, "-j", "1", "tests.test_slow.TestSlow0")   # one worker, one class by name
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Ran 1 test", res.stdout)
        self.assertIn("1 workers", res.stdout)

    def test_a_method_name_runs_that_test_and_a_name_that_selects_nothing_fails(self):
        p = self.project({"test_ok": self.PASSING, "test_bad": (
            "class TestBad(unittest.TestCase):\n    def test_wrong(self): self.fail('method-ran')\n")})
        res = self.runner(p, "tests.test_ok.TestA.test_two")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Ran 1 test", res.stdout)
        res = self.runner(p, "tests.test_bad.TestBad.test_wrong")    # a failing method is run, never skipped
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("method-ran", res.stdout)
        res = self.runner(p, "tests.test_ok.TestA.test_missing")     # selects no test: never an empty OK
        self.assertNotEqual(res.returncode, 0)
        empty = self.project({"test_empty": "class TestEmpty(unittest.TestCase):\n    pass\n"})
        self.assertNotEqual(self.runner(empty).returncode, 0)       # a run that collects no test at all

    def test_default_is_one_worker_per_cpu(self):
        body = "".join(f"class TestC{i}(unittest.TestCase):\n    def test_x(self): pass\n\n" for i in range(64))
        res = self.runner(self.project({"test_many": body}))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn(f"{min(64, os.cpu_count() or 1)} workers", res.stdout)


class TestRunnerIsUsed(unittest.TestCase):
    """CI and the contributor docs run the full suite with the parallel runner."""

    def test_ci_runs_the_runner_in_every_job(self):
        wf = (ROOT / ".github" / "workflows" / "test.yml").read_text()
        self.assertEqual(wf.count("- os:"), 2)                        # Linux: one job per Python, 3.9 and 3.13
        self.assertEqual(wf.count("run: python3 tests/run.py\n"), 3)  # their shared step, and macOS's one per Python
        self.assertIn("python3 tests/run.py", wf)
        self.assertNotIn(OLD_SUITE, wf)
        step = wf.split("python3 tests/run.py")[0].rsplit("- name:", 1)[1]
        self.assertNotIn("if:", step)                                  # Linux's step (macOS's are in test_release)

    def test_contributor_docs_name_the_runner(self):
        for doc in ("AGENTS.md", "CONTRIBUTING.md"):
            text = (ROOT / doc).read_text()
            self.assertIn("python3 tests/run.py", text, doc)
            self.assertNotIn(OLD_SUITE, text, doc)
        self.assertNotIn(OLD_SUITE, (ROOT / "README.md").read_text())


# ---------------------------------------------------------------- git calls per hook call
def scenario():
    """A task in progress (failing criterion) with committed and changed files, held for session A."""
    r = Repo()
    r.write_intent(verify="false")
    r.approve()
    r.hook("post-tool", dict(r.edit(".claude/work/main/INTENT.md", "Write"), **A))
    for i in range(10):
        (r.path / f"f{i}.py").write_text(f"x = {i}\n")
    commit(r.path)
    (r.path / "calc.py").write_text("x = 1\n")
    (r.path / "f1.py").write_text("y\n")
    r.hook("post-tool", dict(r.edit("calc.py"), **A))
    return r


class TestGitCalls(unittest.TestCase):
    def count(self, r, hook, payload):
        with tempfile.TemporaryDirectory() as d:
            trace = Path(d) / "trace"
            res = r.hook(hook, payload, env={"GIT_TRACE": str(trace)})
            n = sum(1 for line in trace.read_text().splitlines() if "built-in: git" in line) if trace.exists() else 0
        return n, res

    def test_git_processes_per_hook_call(self):
        r = scenario()
        n, _ = self.count(r, "pre-tool", dict(r.edit("calc.py"), **A))
        self.assertLessEqual(n, 2, "pre-tool")
        n, _ = self.count(r, "post-tool", dict(r.edit("calc.py"), **A))
        self.assertLessEqual(n, 5, "post-tool Edit")
        n, _ = self.count(r, "post-tool", dict(tool_name="Bash", tool_input={"command": "ls"}, **A))
        self.assertLessEqual(n, 5, "post-tool Bash")
        n, res = self.count(r, "stop", dict(A))
        self.assertEqual(res.returncode, 2)                             # held
        self.assertLessEqual(n, 8, "Stop running its check")
        n, res = self.count(r, "stop", dict(A))
        self.assertEqual(res.returncode, 2)
        self.assertIn("reused", (r.work / ".hooks.log").read_text().splitlines()[-1])
        self.assertLessEqual(n, 5, "Stop reusing its check")


# ---------------------------------------------------------------- the fingerprint stays correct
def old_tree(root):
    """The tree fingerprint as computed before this task (three listings), kept here as the reference."""
    from tests.test_intent import run as _run
    noise = load_intent().NOISE

    def z(*args):
        r = _run(["git", *args], root)
        out = r.stdout.strip() if r.returncode == 0 else ""
        return [x for x in out.split("\0") if x]
    index = {}
    for entry in z("ls-files", "-s", "-z"):
        meta, _, path = entry.partition("\t")
        parts = meta.split()
        if len(parts) >= 2:
            index[path] = parts[1]
    changed = set(z("--no-optional-locks", "diff", "--name-only", "-z"))
    untracked = z("ls-files", "-o", "--exclude-standard", "-z")
    paths = sorted(p for p in set(index) | set(untracked)
                   if not any(part in noise or part.endswith(".pyc") for part in p.split("/")))
    to_hash = [p for p in paths if (p in changed or p not in index) and (root / p).is_file()]
    hashed = {}
    if to_hash:
        r = subprocess.run(["git", "hash-object", "--stdin-paths"], cwd=root, input="\n".join(to_hash),
                           capture_output=True, text=True)
        hashed = dict(zip(to_hash, r.stdout.split())) if r.returncode == 0 else {}
    import hashlib
    h = hashlib.sha256()
    for path in paths:
        digest = hashed[path] if path in hashed else "missing" if (path in changed or path not in index) else index[path]
        h.update(f"{path}\0{digest}\0".encode())
    return h.hexdigest()


class TestFingerprintStaysCorrect(unittest.TestCase):
    def odd_repo(self):
        r = Repo()
        p = r.path
        (p / "sub").mkdir()
        for name in ("kept.py", "edited.py", "deleted.py", "with space.py", "tab\there.py", "naïve.py",
                     "sub/deep.py", "conflict.py"):
            (p / name).write_text(name + "\n")
        (p / ".gitignore").write_text("ignored.log\n")
        commit(p, "base")
        run(["git", "checkout", "-q", "-b", "other"], p)
        (p / "conflict.py").write_text("theirs\n")
        commit(p, "theirs")
        run(["git", "checkout", "-q", "main"], p)
        (p / "conflict.py").write_text("ours\n")
        commit(p, "ours")
        run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t", "merge", "-q", "other"], p)  # conflicts
        (p / "edited.py").write_text("changed\n")
        (p / "deleted.py").unlink()
        (p / "untracked.py").write_text("new\n")
        (p / "untracked space.py").write_text("new\n")
        (p / "ignored.log").write_text("ignored\n")
        (p / "__pycache__").mkdir()
        (p / "__pycache__" / "x.pyc").write_bytes(b"\0")
        r.work.mkdir(parents=True)
        (r.work / "notes.md").write_text("working folder: never fingerprinted\n")
        self.assertIn("conflict.py", run(["git", "diff", "--name-only", "--diff-filter=U"], p).stdout)
        return r

    def test_tree_equals_the_previous_algorithm(self):
        r = self.odd_repo()
        mod = load_intent()
        new = mod.Ctx(str(r.path)).tree()             # also writes the exclude line both versions rely on
        self.assertEqual(new, old_tree(r.path))
        (r.path / "untracked.py").write_text("newer\n")   # a fresh Ctx (a new hook call) sees the change
        self.assertNotEqual(mod.Ctx(str(r.path)).tree(), new)
        self.assertEqual(mod.Ctx(str(r.path)).tree(), old_tree(r.path))

    def test_a_hook_in_a_subfolder_resolves_the_same_repository(self):
        r = self.odd_repo()
        mod = load_intent()
        sub = mod.Ctx(str(r.path / "sub"))
        self.assertEqual(sub.root.resolve(), r.path.resolve())
        self.assertEqual(sub.tree(), mod.Ctx(str(r.path)).tree())
        self.assertIn(".claude/work/", (r.path / ".git" / "info" / "exclude").read_text().split())
        self.assertFalse((r.path / "sub" / ".git").exists())

    def test_a_repository_whose_path_holds_a_newline_stays_active(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = Path(tmp.name) / "odd\nname"
        p.mkdir()
        run(["git", "init", "-q", "-b", "main"], p)
        (p / "a.py").write_text("a\n")
        commit(p)
        (p / "a.py").write_text("b\n")
        ctx = load_intent().Ctx(str(p))
        self.assertTrue(ctx.active)
        self.assertEqual(ctx.root.resolve(), p.resolve())
        self.assertEqual(ctx.tree(), old_tree(p))
        self.assertIn(".claude/work/", (p / ".git" / "info" / "exclude").read_text().split())

    def test_a_verify_command_that_edits_a_file_never_makes_a_stale_pass(self):
        r = Repo()
        (r.path / "calc.py").write_text("x = 1\n")
        r.write_intent(verify="echo changed >> calc.py")     # passes, but changes the code as it runs
        r.approve()
        r.hook("post-tool", dict(r.edit("calc.py"), **A))
        r.eval_pass()                                         # sealed for the tree before the check ran
        res = r.hook("stop", A)
        self.assertEqual(res.returncode, 2, res.stderr)      # held: the verdict is for code that no longer exists
        self.assertIn("stale", res.stderr)
        self.assertFalse((r.work / ".check-cache").exists())  # a result for no single state is never kept
        self.assertEqual(r.hook("stop", A).returncode, 2)

    def test_a_change_between_stops_reruns_the_check(self):
        r = scenario()
        self.assertEqual(r.hook("stop", A).returncode, 2)
        self.assertEqual(r.hook("stop", A).returncode, 2)
        self.assertIn("reused", (r.work / ".hooks.log").read_text().splitlines()[-1])
        (r.path / "calc.py").write_text("x = 2\n")
        self.assertEqual(r.hook("stop", A).returncode, 2)
        self.assertIn("ran in", (r.work / ".hooks.log").read_text().splitlines()[-1])

    def test_repeated_stops_without_progress_stay_held_until_the_hand_back(self):
        r = scenario()
        limit = load_intent().MAX_BLOCKS
        for i in range(limit):
            res = r.hook("stop", A)
            self.assertEqual(res.returncode, 2, f"stop {i + 1} let through")
            self.assertIn(f"restart {i + 1}/{limit}", res.stderr)    # no reset: the code did not change
        res = r.hook("stop", A)
        self.assertEqual(res.returncode, 0)
        self.assertIn("Stopped after", (r.work / "needs-human").read_text())   # handed back, not let through


# ---------------------------------------------------------------- path-independent assertions
class TestPortablePaths(unittest.TestCase):
    TESTS = ["tests.test_lodestar.TestHookHardening.test_a_merge_into_an_open_task_is_explained_and_still_blocked",
             "tests.test_scenarios.TestGoalScenario.test_session_start_explains_goal_with_check_condition"]

    def test_pass_with_the_plugin_outside_home(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        copy = Path(tmp.name).resolve() / "lodestar"
        try:
            copy.relative_to(Path.home().resolve())
            self.skipTest("the system temp folder is under the home folder here")
        except ValueError:
            pass
        shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git", ".claude", "__pycache__"))
        res = run([sys.executable, "-m", "unittest", "-q", *self.TESTS], copy)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_they_still_check_the_command_words(self):
        merge = (ROOT / "tests" / "test_lodestar.py").read_text().split(
            "def test_a_merge_into_an_open_task_is_explained_and_still_blocked")[1].split("\n    def ")[0]
        goal = (ROOT / "tests" / "test_scenarios.py").read_text().split(
            "def test_session_start_explains_goal_with_check_condition")[1].split("\n    def ")[0]
        self.assertRegex(merge, r"assertRegex\(text, .*intent.*approve")
        self.assertRegex(goal, r"assertRegex\(out, .*intent.*check")
        pattern = r'intent\.py"? approve'
        self.assertRegex('python3 ~/x/intent.py approve', pattern)
        self.assertRegex('python3 "/opt/x/intent.py" approve', pattern)
        self.assertNotRegex('intent.py lint', pattern)


if __name__ == "__main__":
    unittest.main()
