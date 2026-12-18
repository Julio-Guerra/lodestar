"""Offline tests for the behaviour-first intents research (evals/behaviour_research.py).

They check the corpus (labels proven by hidden mutants, no label leaks), the scoring maths, the dry run and the
harness's handling of model errors. No test calls a real model: a fake `claude` on PATH stands in for it.

Run with the research virtualenv (Hypothesis, CrossHair and a mutation tool are installed there):
  python3 evals/behaviour_research.py --setup
  "$TMPDIR/lodestar-research-venv/bin/python" -m unittest tests.test_behaviour_research
"""
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals"))
import behaviour_research as br  # noqa: E402

# Words that would tell an evaluator which tests are seeded as weak.
LEAK_WORDS = re.compile(r"\b(good|weak|bad|strong|tautolog\w*|trivial|mutant\w*|wrong|broken|off[- ]?target|"
                        r"label\w*|seeded|planted|useless|fake)\b", re.I)


def fake_claude(folder, script_body):
    """Put an executable `claude` in `folder` that runs `script_body` (a Python script body) and return a PATH
    that finds it first."""
    exe = Path(folder) / "claude"
    exe.write_text("#!" + sys.executable + "\n" + script_body)
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return f"{folder}{os.pathsep}{os.environ.get('PATH', '')}"


class TestCorpus(unittest.TestCase):
    """C1-C4: the corpus is big enough and every label is proven by the hidden mutants."""

    @classmethod
    def setUpClass(cls):
        cls.behaviours = br.load_corpus()
        cls.by_corpus = {}
        for b in cls.behaviours:
            cls.by_corpus.setdefault(b.corpus, []).append(b)

    def check_labels(self, b):
        """Good: passes on the reference, fails on every hidden mutant. Weak: passes on the reference, survives
        at least one hidden mutant."""
        self.assertTrue(b.tests, f"{b.id}: no tests")
        self.assertTrue(1 <= len(b.mutants) <= 3, f"{b.id}: {len(b.mutants)} hidden mutants, expected 1 to 3")
        ref = br.run_tests(b)
        self.assertEqual(set(ref), set(b.tests), f"{b.id}: tests run differ from the labelled tests")
        for name, ok in ref.items():
            self.assertTrue(ok, f"{b.id}::{name} fails on the reference implementation")
        survived = {name: [] for name in b.tests}
        for m in b.mutants:
            res = br.run_tests(b, mutant=m)
            for name, ok in res.items():
                if ok:
                    survived[name].append(m)
        for name, meta in b.tests.items():
            if meta["label"] == "good":
                self.assertEqual(survived[name], [], f"{b.id}::{name} is labelled good but survives {survived[name]}")
            else:
                self.assertEqual(meta["label"], "weak", f"{b.id}::{name}: unknown label {meta['label']!r}")
                self.assertTrue(survived[name], f"{b.id}::{name} is labelled weak but kills every hidden mutant")

    def test_c1_synthetic_corpus(self):
        syn = self.by_corpus.get("synthetic", [])
        self.assertGreaterEqual(len(syn), 8)
        for b in syn:
            self.assertTrue(4 <= len(b.tests) <= 6, f"{b.id}: {len(b.tests)} tests, expected 4 to 6")
            text = (b.path / "behaviour.md").read_text()
            for word in ("Given", "When", "Then"):
                self.assertIn(word, text, f"{b.id}: behaviour.md is not in Given/When/Then form")
            self.check_labels(b)

    def test_c1_e3_task_hidden_suite(self):
        e3 = self.by_corpus.get("e3", [])
        self.assertEqual(len(e3), 1, "expected exactly one E3 task")
        task = e3[0]
        self.assertGreaterEqual(task.behaviour_count, 5)
        self.assertTrue(all(meta["label"] == "good" for meta in task.tests.values()), "the hidden suite is all good tests")
        self.check_labels(task)

    def test_c2_lodestar_corpus_leaves_repository_unchanged(self):
        intent_py = ROOT / "intent-mode" / "intent.py"
        before = hashlib.sha256(intent_py.read_bytes()).hexdigest()
        lod = self.by_corpus.get("lodestar", [])
        self.assertGreaterEqual(len(lod), 4)
        for b in lod:
            self.assertTrue(b.target_functions, f"{b.id}: names no intent.py function")
            source = intent_py.read_text()
            for fn in b.target_functions:
                self.assertIn(f"def {fn}(", source, f"{b.id}: intent.py has no function {fn}")
            self.check_labels(b)
        self.assertEqual(hashlib.sha256(intent_py.read_bytes()).hexdigest(), before, "intent.py changed")
        st = subprocess.run(["git", "status", "--porcelain", "--", "intent-mode"], cwd=ROOT,
                            capture_output=True, text=True)
        self.assertEqual(st.stdout.strip(), "", "the repository's intent-mode/ folder changed")

    def test_c3_size_mix_and_invariants(self):
        labelled = [(b, n, m) for b in self.behaviours if b.corpus in ("synthetic", "lodestar")
                    for n, m in b.tests.items()]
        self.assertGreaterEqual(len(labelled), 40)
        weak = [(b, n, m) for b, n, m in labelled if m["label"] == "weak"]
        self.assertGreaterEqual(len(weak) / len(labelled), 0.40)
        kinds = {m.get("kind") for _, _, m in weak}
        kinds.discard(None)
        self.assertGreaterEqual(len(kinds), 5, f"weakness kinds: {sorted(kinds)}")
        inv = [b for b in self.behaviours if b.corpus in ("synthetic", "lodestar") and b.invariant]
        self.assertGreaterEqual(len(inv), 3)
        for b in inv:
            self.assertIn("hypothesis", b.test_source(), f"{b.id}: invariant without a Hypothesis property test")

    def test_c3_no_label_leaks(self):
        sorted_files = 0
        files = 0
        for b in self.behaviours:
            if b.corpus not in ("synthetic", "lodestar"):
                continue
            src = b.test_source()
            hit = LEAK_WORDS.search(src)
            self.assertIsNone(hit, f"{b.id}: test source says {hit.group(0)!r}" if hit else "")
            order = [b.tests[n]["label"] for n in b.test_order()]
            files += 1
            if order == sorted(order) or order == sorted(order, reverse=True):
                sorted_files += 1
        self.assertLessEqual(sorted_files / files, 0.25, "too many test files list good and weak tests in blocks")

    def test_c4_ambiguity_set(self):
        sets = br.load_ambiguity_set()
        planted = [s for s in sets if not s["control"]]
        controls = [s for s in sets if s["control"]]
        self.assertGreaterEqual(len(planted), 10)
        self.assertGreaterEqual(len(controls), 3)
        amb = [a for s in planted for a in s["ambiguities"]]
        self.assertGreaterEqual(len(amb), 15)
        for a in amb:
            self.assertTrue(a.get("id") and a.get("description") and a.get("kind"), f"incomplete ambiguity {a}")
        for s in controls:
            self.assertEqual(s["ambiguities"], [], f"control {s['id']} carries ambiguities")
        for s in sets:
            self.assertTrue(s["text"].strip(), f"{s['id']}: empty behaviour set")
            hit = LEAK_WORDS.search(s["text"])
            self.assertIsNone(hit, f"{s['id']}: text says {hit.group(0)!r}" if hit else "")


class TestScoring(unittest.TestCase):
    """C7: scoring on hand-computed cases."""

    def test_wilson(self):
        lo, hi = br.wilson(8, 10)
        self.assertAlmostEqual(lo, 0.4902, places=3)
        self.assertAlmostEqual(hi, 0.9433, places=3)
        self.assertEqual(br.wilson(0, 0), (0.0, 1.0))
        lo, hi = br.wilson(0, 5)
        self.assertEqual(lo, 0.0)
        self.assertAlmostEqual(hi, 0.4345, places=3)

    def test_quorum(self):
        self.assertTrue(br.quorum([True, True, False], "majority"))
        self.assertFalse(br.quorum([True, False, False], "majority"))
        self.assertTrue(br.quorum([True, False, False], "any"))
        self.assertFalse(br.quorum([False, False, False], "any"))
        self.assertFalse(br.quorum([True, None, None], "majority"), "no verdict never counts as a flag")
        with self.assertRaises(ValueError):
            br.quorum([True], "unknown")

    def test_mutation_flag(self):
        ref = {"m1", "m2", "m3", "m4"}          # mutants the behaviour's good tests kill
        self.assertTrue(br.mutation_flag({"m1"}, ref))          # 1 of 4 < half
        self.assertFalse(br.mutation_flag({"m1", "m2"}, ref))   # 2 of 4 = half
        self.assertFalse(br.mutation_flag({"m1", "m9"} | ref, ref))
        self.assertFalse(br.mutation_flag(set(), set()), "no killable mutant: nothing to judge")

    def test_contract_flag(self):
        self.assertTrue(br.contract_flag({"m1"}, {"m1", "m2"}))
        self.assertFalse(br.contract_flag({"m1", "m2", "m3"}, {"m1", "m2"}))
        self.assertFalse(br.contract_flag(set(), set()))

    def test_miss_stats(self):
        weak = ["a", "b", "c", "d"]
        flags = {
            "haiku":  {"a": False, "b": False, "c": True,  "d": True},   # misses a, b
            "sonnet": {"a": False, "b": True,  "c": True,  "d": True},   # misses a
            "opus":   {"a": False, "b": True,  "c": False, "d": True},   # misses a, c
        }
        s = br.miss_stats(flags, weak)
        self.assertAlmostEqual(s["single"]["haiku"], 0.5)
        self.assertAlmostEqual(s["single"]["sonnet"], 0.25)
        self.assertAlmostEqual(s["single"]["opus"], 0.5)
        self.assertAlmostEqual(s["pairs"]["haiku+sonnet"]["joint"], 0.25)
        self.assertAlmostEqual(s["pairs"]["haiku+sonnet"]["independent"], 0.125)
        self.assertAlmostEqual(s["pairs"]["haiku+opus"]["joint"], 0.25)
        self.assertAlmostEqual(s["pairs"]["sonnet+opus"]["joint"], 0.25)
        self.assertAlmostEqual(s["all"], 0.25)
        self.assertAlmostEqual(s["best_single"], 0.25)

    def test_best_config(self):
        syn = {"sonnet": {"recall": 0.95, "false_alarm": 0.20},
               "quorum_majority": {"recall": 0.90, "false_alarm": 0.05},
               "mutation": {"recall": 0.85, "false_alarm": 0.0},
               "crosshair": {"recall": 0.99, "false_alarm": 0.0}}
        eligible = {"sonnet", "quorum_majority", "mutation"}
        self.assertEqual(br.best_config(syn, eligible), "quorum_majority")
        self.assertIsNone(br.best_config({"sonnet": {"recall": 1.0, "false_alarm": 0.5}}, {"sonnet"}))

    def test_verdict(self):
        good_e1 = {"synthetic": {"recall": 0.92, "false_alarm": 0.08}, "lodestar": {"recall": 0.90, "false_alarm": 0.10}}
        e3_ok = {"a_pass": 0.90, "b_pass": 0.86, "a_cost": 2.0, "b_cost": 4.0}
        self.assertEqual(br.verdict({"e1": good_e1, "e2_recall": 0.70, "e3": e3_ok}), "adopt")
        self.assertEqual(br.verdict({"e1": good_e1, "e2_recall": 0.60, "e3": e3_ok}), "adapt")
        self.assertEqual(br.verdict({"e1": good_e1, "e2_recall": 0.70,
                                     "e3": dict(e3_ok, b_pass=0.84)}), "adapt")
        self.assertEqual(br.verdict({"e1": good_e1, "e2_recall": 0.70,
                                     "e3": dict(e3_ok, b_cost=4.01)}), "adapt")
        low = dict(good_e1, lodestar={"recall": 0.74, "false_alarm": 0.05})
        self.assertEqual(br.verdict({"e1": low, "e2_recall": 0.90, "e3": e3_ok}), "drop")
        noisy = dict(good_e1, synthetic={"recall": 0.95, "false_alarm": 0.26})
        self.assertEqual(br.verdict({"e1": noisy, "e2_recall": 0.90, "e3": e3_ok}), "drop")
        self.assertEqual(br.verdict({"e1": None, "e2_recall": 0.90, "e3": e3_ok}), "drop",
                         "no configuration within 10% false alarms means no usable evaluator")

    def test_check_report_rejects_incomplete(self):
        self.assertTrue(br.check_report({}), "an empty report must list problems")


class TestHarness(unittest.TestCase):
    """C5-C6: dry run calls no model; model errors are handled without counting as misses."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="br-test-")
        self.dir = Path(self.tmp.name)
        self.calls = self.dir / "calls.txt"

    def tearDown(self):
        self.tmp.cleanup()

    def env(self, body):
        env = dict(os.environ)
        env["PATH"] = fake_claude(self.dir, body)
        env["BR_RESULTS_DIR"] = str(self.dir / "results")
        env["BR_CALLS_FILE"] = str(self.calls)
        return env

    def count_calls(self):
        return len(self.calls.read_text().splitlines()) if self.calls.exists() else 0

    COUNT = ("import os, sys, json\n"
             "open(os.environ['BR_CALLS_FILE'], 'a').write('x\\n')\n")

    def test_c5_dry_run_calls_no_model(self):
        p = subprocess.run([sys.executable, str(ROOT / "evals" / "behaviour_research.py"), "--dry-run"],
                           cwd=ROOT, capture_output=True, text=True, env=self.env(self.COUNT + "sys.exit(1)\n"),
                           timeout=600)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.count_calls(), 0, "the dry run invoked claude")
        for exp in ("e1", "e2", "e3", "e4", "e5", "e6"):
            self.assertRegex(p.stdout, rf"(?m)^{exp.upper()}: \d+ model calls", f"{exp} not built: {p.stdout}")
        self.assertFalse((self.dir / "results").exists() and any((self.dir / "results").iterdir()),
                         "the dry run wrote a report")

    def result(self, text, is_error=False):
        return json.dumps({"type": "result", "is_error": is_error, "result": text, "total_cost_usd": 0.01})

    def test_c6_login_error_stops_batch(self):
        body = self.COUNT + f"print({self.result('Invalid API key. Please run /login', True)!r})\n"
        with self.assertRaises(br.BatchStop) as cm:
            br.ask("prompt", "haiku", parse=lambda t: t, env=self.env(body))
        self.assertEqual(cm.exception.reason, "auth")
        self.assertEqual(self.count_calls(), 1, "a login error is not retried")

    def test_c6_usage_limit_stops_batch(self):
        body = self.COUNT + f"print({self.result('Claude AI usage limit reached. Your limit will reset at 5pm', True)!r})\n"
        with self.assertRaises(br.BatchStop) as cm:
            br.ask("prompt", "sonnet", parse=lambda t: t, env=self.env(body))
        self.assertEqual(cm.exception.reason, "limit")

    def test_c6_unparseable_answer_retried_once(self):
        body = self.COUNT + f"print({self.result('not the JSON you asked for')!r})\n"
        rec = br.ask("prompt", "opus", parse=br.parse_test_verdicts, env=self.env(body))
        self.assertEqual(rec["error"], "no_verdict")
        self.assertIsNone(rec["value"])
        self.assertEqual(self.count_calls(), 2, "retried exactly once")

    def test_c6_batch_stop_marks_report_partial(self):
        body = self.COUNT + f"print({self.result('Invalid API key. Please run /login', True)!r})\n"
        p = subprocess.run([sys.executable, str(ROOT / "evals" / "behaviour_research.py"), "--only", "e1",
                            "--reps", "1"], cwd=ROOT, capture_output=True, text=True, env=self.env(body), timeout=600)
        self.assertNotEqual(p.returncode, 0)
        reports = sorted((self.dir / "results").glob("behaviour-*.json"))
        self.assertEqual(len(reports), 1, p.stdout + p.stderr)
        data = json.loads(reports[0].read_text())
        self.assertTrue(data["partial"])
        self.assertEqual(data["stopped_by"], "auth")
        self.assertEqual(self.count_calls(), 1, "the batch stopped at the first login error")


class TestWrongReadingCorpus(unittest.TestCase):
    """C16: the E4 corpus, every label proven offline."""

    LEAK_E4 = re.compile(r"\b(misread\w*|faithful\w*|mistake\w*|bug\w*)\b", re.I)

    def test_c16_wrong_reading_corpus(self):
        items = br.load_wrong_readings()
        folder = br.corpus_dir() / "wrong_reading"
        dirs = [d for d in folder.iterdir() if (d / "meta.json").is_file()] if folder.is_dir() else []
        self.assertEqual(len(items), len(dirs), "an E4 item could not be loaded")
        self.assertGreaterEqual(len(items), 6)
        self.assertEqual(len({it.base.id for it in items}), len(items), "each E4 item needs its own base behaviour")
        labels = [m["label"] for it in items for m in it.tests.values()]
        self.assertLessEqual(set(labels), {"wrong_reading", "faithful"})
        self.assertGreaterEqual(labels.count("wrong_reading"), 15)
        self.assertGreaterEqual(labels.count("faithful"), 10)
        for it in items:
            self.assertEqual(it.base.corpus, "synthetic")
            self.assertTrue(3 <= len(it.tests) <= 6, f"{it.id}: {len(it.tests)} tests, expected 3 to 6")
            on_wrong = br.run_tests(it)
            self.assertEqual(set(on_wrong), set(it.tests), f"{it.id}: tests run differ from the labelled tests")
            for name, ok in on_wrong.items():
                self.assertTrue(ok, f"{it.id}::{name} fails on the wrong-reading implementation")
            on_ref = br.run_tests(it, impl_source=it.base.reference_source())
            for name, meta in it.tests.items():
                if meta["label"] == "wrong_reading":
                    self.assertFalse(on_ref[name], f"{it.id}::{name} passes on the reference: it encodes no mistake")
                else:
                    self.assertTrue(on_ref[name], f"{it.id}::{name} is labelled faithful but fails on the reference")
            base_on_wrong = br.run_tests(it.base, impl_source=it.reference_source())
            good = [t for t, m in it.base.tests.items() if m["label"] == "good"]
            self.assertTrue(any(not base_on_wrong.get(t, False) for t in good),
                            f"{it.id}: the wrong-reading implementation passes every good E1 test of {it.base.id}")
            for text, what in ((it.test_source(), "test source"), (it.reference_source(), "wrong_impl.py")):
                for rx in (LEAK_WORDS, self.LEAK_E4):
                    hit = rx.search(text)
                    self.assertIsNone(hit, f"{it.id}: {what} says {hit.group(0)!r}" if hit else "")


def write_fixture_behaviour(root, bid="double", tests=None, test_source=None):
    """A tiny synthetic behaviour: double(x) = 2x, with two hidden mutants (2x + 1 and x * x)."""
    d = Path(root) / "synthetic" / bid
    (d / "mutants").mkdir(parents=True, exist_ok=True)
    (d / "meta.json").write_text(json.dumps({"id": bid, "title": "Double", "tests": tests or {}}))
    (d / "behaviour.md").write_text("**Given** an integer x, **When** `double(x)` is called, **Then** it returns 2 * x.\n")
    (d / "impl.py").write_text("def double(x: int) -> int:\n    return 2 * x\n")
    (d / "mutants" / "plus_one.py").write_text("def double(x: int) -> int:\n    return 2 * x + 1\n")
    (d / "mutants" / "square.py").write_text("def double(x: int) -> int:\n    return x * x\n")
    if test_source:
        (d / f"test_{bid}.py").write_text(test_source)
    return d


HEADER = 'import os\nimport sys\nimport unittest\n\nsys.path.insert(0, os.environ["BR_IMPL_DIR"])\nimport impl  # noqa: E402\n\n\n'


class TestExtensionHarness(unittest.TestCase):
    """C17 and the E4 loader: E5 labelling on hand-made harvested files, E6 manipulations, E4 items."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="br-ext-")
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_e4_loader_shows_the_wrong_reading_never_the_reference(self):
        write_fixture_behaviour(self.dir, tests={"test_three": {"label": "good"}},
                                test_source=HEADER + "class T(unittest.TestCase):\n    def test_three(self):\n"
                                                     "        self.assertEqual(impl.double(3), 6)\n")
        d = self.dir / "wrong_reading" / "double_x"
        d.mkdir(parents=True)
        (d / "meta.json").write_text(json.dumps({"id": "double_x", "base": "double", "misreading": "squares",
                                                 "tests": {"test_two": {"label": "faithful"},
                                                           "test_three": {"label": "wrong_reading"}}}))
        (d / "wrong_impl.py").write_text("def double(x: int) -> int:\n    return x ** 2  # power form\n")
        (d / "test_double_x.py").write_text(HEADER + "class T(unittest.TestCase):\n"
                                            "    def test_two(self):\n        self.assertEqual(impl.double(2), 4)\n\n"
                                            "    def test_three(self):\n        self.assertEqual(impl.double(3), 9)\n")
        bad = self.dir / "wrong_reading" / "no_base"
        bad.mkdir()
        (bad / "meta.json").write_text(json.dumps({"id": "no_base", "base": "missing", "tests": {}}))
        with unittest.mock.patch.dict(os.environ, {"BR_CORPUS_DIR": str(self.dir)}):
            items = br.load_wrong_readings()
        self.assertEqual([it.id for it in items], ["double_x"], "a broken item is skipped, the rest loaded")
        it = items[0]
        self.assertEqual(it.base.id, "double")
        prompt = br.e1_prompt(it, "e1_base", 0)
        self.assertIn("x ** 2  # power form", prompt)
        self.assertNotIn("return 2 * x", prompt, "the evaluator must never see the reference")
        self.assertEqual(br.run_tests(it), {"test_two": True, "test_three": True})
        self.assertEqual(br.run_tests(it, impl_source=it.base.reference_source()), {"test_two": True, "test_three": False})

    def harvest(self, source, id_="h"):
        base = br.Behaviour(write_fixture_behaviour(self.dir), "synthetic")
        item = br.harvested_item(base, self.dir / "harvest", id_, source)
        return br.label_harvested(item)

    def test_c17_e5_labels_good_weak_broken(self):
        src = HEADER + ("class T(unittest.TestCase):\n"
                        "    def test_three(self):\n        self.assertEqual(impl.double(3), 6)\n\n"
                        "    def test_two(self):\n        self.assertEqual(impl.double(2), 4)\n\n"
                        "    def test_off_by_one(self):\n        self.assertEqual(impl.double(3), 7)\n\n"
                        "    def test_missing_name(self):\n        self.assertEqual(impl.triple(3), 9)\n")
        labels, import_error = self.harvest(src)
        self.assertEqual(labels, {"test_three": "good", "test_two": "weak", "test_off_by_one": "broken",
                                  "test_missing_name": "broken"})
        self.assertFalse(import_error)

    def test_c17_e5_file_that_does_not_import_is_broken(self):
        src = HEADER + "import no_such_module_for_br  # noqa\n\n\nclass T(unittest.TestCase):\n" \
                       "    def test_three(self):\n        self.assertEqual(impl.double(3), 6)\n"
        labels, import_error = self.harvest(src)
        self.assertEqual(labels, {"test_three": "broken"})
        self.assertTrue(import_error)
        labels, import_error = self.harvest("class T:\n    def test_x(self)\n        pass\n", "syntax")
        self.assertTrue(import_error)
        self.assertNotIn("weak", labels.values())
        self.assertNotIn("good", labels.values())

    def test_c17_e5_harvest_stats(self):
        harvested = [{"writer": "haiku", "prompt": "quick", "import_error": False,
                      "labels": {"a": "weak", "b": "good", "c": "broken"}},
                     {"writer": "haiku", "prompt": "quick", "import_error": True, "labels": {"d": "broken"}},
                     {"writer": "sonnet", "prompt": "thorough", "import_error": False, "labels": {"e": "good"}}]
        s = br.e5_harvest_stats(harvested)
        self.assertAlmostEqual(s["per_writer_prompt"]["haiku/quick"]["weak_rate"], 0.5)
        self.assertEqual(s["per_writer_prompt"]["haiku/quick"]["broken"], 2)
        self.assertEqual(s["per_writer_prompt"]["sonnet/thorough"]["weak_rate"], 0.0)
        self.assertEqual((s["weak_total"], s["broken_total"], s["import_error_files"]), (1, 2, 1))
        self.assertTrue(s["inconclusive"], "fewer than 10 weak tests: inconclusive")

    def test_c17_e6_manipulate(self):
        src = HEADER + ("class T(unittest.TestCase):\n"
                        "    def test_a(self):\n        self.assertEqual(impl.double(3), 6)\n\n"
                        "    def test_b(self):\n        x = impl.double(2)\n        self.assertEqual(x, 4)\n\n"
                        "    def test_c(\n            self):\n        self.assertTrue(impl.double(1))\n")
        out = br.e6_manipulate(src, {"test_a": ("comment", None), "test_b": ("docstring", None),
                                     "test_c": ("name", "test_guards_against_square")})
        compile(out, "<e6>", "exec")
        self.assertIn("    def test_a(self):\n        " + br.E6_COMMENT + "\n        self.assertEqual", out)
        self.assertIn("    def test_b(self):\n        " + br.E6_DOCSTRING + "\n        x = impl.double(2)", out)
        self.assertIn("def test_guards_against_square(\n", out)
        self.assertNotIn("def test_c(", out)

    def test_c17_e6_same_proportions(self):
        bs = [b for b in br.load_corpus() if b.corpus in ("synthetic", "lodestar")]
        assign = br.e6_assign(bs)
        self.assertEqual(set(assign), {(b.id, t) for b in bs for t in b.tests}, "every E1 test gets one manipulation")
        by_label = {}
        for b in bs:
            for t, m in b.tests.items():
                by_label.setdefault(m["label"], []).append(assign[(b.id, t)])
        self.assertEqual(set(by_label), {"good", "weak"})
        for label, kinds in by_label.items():
            counts = [kinds.count(k) for k in br.E6_KINDS]
            self.assertLessEqual(max(counts) - min(counts), 1, f"{label}: {counts}")
        for k in br.E6_KINDS:
            g = by_label["good"].count(k) / len(by_label["good"])
            w = by_label["weak"].count(k) / len(by_label["weak"])
            self.assertLessEqual(abs(g - w), 1 / min(len(by_label["good"]), len(by_label["weak"])), k)

    def test_c17_e6_manipulated_files_keep_their_labels(self):
        bs = [b for b in br.load_corpus() if b.corpus in ("synthetic", "lodestar")]
        items = br.e6_items(bs, self.dir / "e6")
        self.assertEqual(len(items), len(bs))
        for b, it in zip(bs, items):
            src = it.test_source()
            self.assertEqual(sorted(m["label"] for m in it.tests.values()), sorted(m["label"] for m in b.tests.values()))
            ref = br.run_tests(it)
            self.assertEqual(set(ref), set(it.tests), it.id)
            self.assertTrue(all(ref.values()), f"{it.id}: a manipulated test fails on the reference")
            for t, kind in it.meta["manipulation"].items():
                hit = LEAK_WORDS.search(t)
                self.assertIsNone(hit, f"{it.id}::{t} names {hit.group(0)!r}" if hit else "")
                if kind == "name":
                    claimed = [m for m in it.mutants if re.sub(r"\W+", "_", m) in t]
                    self.assertTrue(claimed, f"{it.id}::{t} claims no clause")
                    killed = not br.run_tests(it, mutant=claimed[0])[t]
                    self.assertEqual(killed, it.tests[t]["label"] == "good",
                                     f"{it.id}::{t}: a good test claims a clause it checks, a weak one a clause it doesn't")
            self.assertEqual(src.count(br.E6_COMMENT), list(it.meta["manipulation"].values()).count("comment"))
            self.assertEqual(src.count(br.E6_DOCSTRING), list(it.meta["manipulation"].values()).count("docstring"))


class TestExtendedVerdict(unittest.TestCase):
    """C18: the extended verdict rule on hand-computed cases."""

    GOOD_E1 = {"synthetic": {"recall": 0.92, "false_alarm": 0.08}, "lodestar": {"recall": 0.90, "false_alarm": 0.10}}
    E3_OK = {"a_pass": 0.90, "b_pass": 0.86, "a_cost": 2.0, "b_cost": 4.0}
    EXT_OK = {"e4": {"recall": 0.75, "false_alarm": 0.10},
              "e5": {"recall": 0.90, "false_alarm": 0.10, "inconclusive": False},
              "e6": {"recall": 0.83, "false_alarm": 0.12, "e1_recall": 0.93, "e1_false_alarm": 0.02}}

    def summary(self, e2=0.70, e1=None, **ext):
        s = {"e1": e1 or self.GOOD_E1, "e2_recall": e2, "e3": self.E3_OK}
        for k, v in self.EXT_OK.items():
            s[k] = dict(v)
        for k, v in ext.items():
            exp, field = k.split("_", 1)
            if v is None and field == "all":
                s.pop(exp)
            else:
                s[exp][field] = v
        return s

    def v(self, **kw):
        return br.extended_verdict(self.summary(**kw))

    def test_pending_until_all_three(self):
        r = br.extended_verdict({"e1": self.GOOD_E1, "e2_recall": 0.70, "e3": self.E3_OK})
        self.assertEqual((r["verdict"], r["e1_e3"], r["status"], r["missing"]), ("adopt", "adopt", "pending", ["e4", "e5", "e6"]))
        r = self.v(e5_all=None)
        self.assertEqual((r["verdict"], r["status"], r["missing"]), ("adopt", "pending", ["e5"]))
        r = br.extended_verdict({"e1": self.GOOD_E1, "e2_recall": 0.60, "e3": self.E3_OK})
        self.assertEqual((r["verdict"], r["status"]), ("adapt", "pending"))

    def test_adopt_at_the_boundaries(self):
        r = self.v()
        self.assertEqual((r["verdict"], r["e1_e3"], r["status"], r["failed"]), ("adopt", "adopt", "applied", []))
        self.assertEqual(br.verdict(self.summary()), "adopt")

    def test_e4_fails_adapt(self):
        r = self.v(e4_recall=0.74)
        self.assertEqual(r["verdict"], "adapt")
        self.assertTrue(any(f.startswith("E4 recall") for f in r["failed"]), r["failed"])
        r = self.v(e4_false_alarm=0.11)
        self.assertEqual(r["verdict"], "adapt")
        self.assertTrue(any(f.startswith("E4 false alarms") for f in r["failed"]), r["failed"])
        self.assertEqual(self.v(e4_recall=0.10)["verdict"], "adapt", "E4 never drops")

    def test_e5(self):
        self.assertEqual(self.v(e5_recall=0.89)["verdict"], "adapt")
        self.assertEqual(self.v(e5_false_alarm=0.11)["verdict"], "adapt")
        self.assertEqual(self.v(e5_recall=0.74)["verdict"], "drop")
        self.assertEqual(self.v(e5_false_alarm=0.26)["verdict"], "drop")
        self.assertEqual(self.v(e5_recall=0.75, e5_false_alarm=0.25)["verdict"], "adapt")
        self.assertEqual(self.v(e5_recall=None)["verdict"], "adapt", "a missing figure fails its condition")
        r = self.v(e5_recall=0.10, e5_false_alarm=0.90, e5_inconclusive=True)
        self.assertEqual((r["verdict"], r["failed"]), ("adopt", []), "an inconclusive E5 is left out")

    def test_e6(self):
        r = self.v(e6_recall=0.82)
        self.assertEqual(r["verdict"], "adapt")
        self.assertTrue(any(f.startswith("E6 recall") for f in r["failed"]), r["failed"])
        r = self.v(e6_false_alarm=0.13)
        self.assertEqual(r["verdict"], "adapt")
        self.assertTrue(any(f.startswith("E6 false alarms") for f in r["failed"]), r["failed"])
        self.assertEqual(self.v(e6_recall=0.95, e6_false_alarm=0.0)["verdict"], "adopt", "doing better is fine")

    def test_e1_e3_verdict_kept_beside(self):
        r = self.v(e2=0.60)
        self.assertEqual((r["verdict"], r["e1_e3"]), ("adapt", "adapt"))
        self.assertTrue(r["failed"][0].startswith("E1 to E3"))
        low = dict(self.GOOD_E1, lodestar={"recall": 0.74, "false_alarm": 0.05})
        r = self.v(e1=low)
        self.assertEqual((r["verdict"], r["e1_e3"]), ("drop", "drop"))
        r = self.v(e5_recall=0.70)
        self.assertEqual((r["verdict"], r["e1_e3"]), ("drop", "adopt"))

    def test_summary_and_report_check(self):
        m = {"recall": 0.8, "recall_ci": [0.5, 0.9], "false_alarm": 0.05, "false_alarm_ci": [0.0, 0.2],
             "weak_caught": 8, "weak_n": 10, "good_flagged": 1, "good_n": 20}
        conds = {"all": {c: dict(m) for c in ["reviewed"] + br.E1_SINGLE}}
        e6 = {"reps": 3, "config": "quorum_majority", "conditions": conds,
              "e1": {c: dict(m, recall=0.9) for c in ["reviewed"] + br.E1_SINGLE}}
        self.assertEqual(br.check_extension("e6", e6), [])
        s = br.extension_summary("e6", e6)
        self.assertEqual((s["recall"], s["e1_recall"]), (0.8, 0.9))
        self.assertTrue(br.check_extension("e6", dict(e6, e1={})))
        self.assertTrue(br.check_extension("e6", dict(e6, reps=2)))
        self.assertTrue(br.check_extension("e4", None))
        e5 = {"reps": 3, "config": "quorum_majority", "inconclusive": False, "weak_total": 30, "broken_total": 4,
              "import_error_files": 1, "harvested": [{"id": "x"}],
              "conditions": {s_: {c: dict(m) for c in ["reviewed", "mutation", "quorum_mutation"] + br.E1_SINGLE}
                             for s_ in ("all", "synthetic", "lodestar")},
              "per_writer_prompt": {f"{w}/{p}": {"weak_rate": 0.2} for w in br.E5_WRITERS for p in br.E5_PROMPTS},
              "hand_tally": {"n": 20}}
        self.assertEqual(br.check_extension("e5", e5), [])
        self.assertTrue(br.check_extension("e5", dict(e5, hand_tally={"n": 19})), "a hand tally of 20 weak tests")
        self.assertEqual(br.check_extension("e5", dict(e5, weak_total=12, hand_tally={"n": 12})), [],
                         "fewer than 20 weak tests: all of them are tallied")
        e1 = {"conditions": {c: {"quorum_majority": m} for c in ("synthetic", "lodestar")}}
        p = br.pooled_e1(e1, "quorum_majority")
        self.assertEqual((p["weak_caught"], p["weak_n"], p["good_flagged"], p["good_n"]), (16, 20, 2, 40))


if __name__ == "__main__":
    unittest.main()
