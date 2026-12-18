"""Offline tests for the behaviour-first intents research (evals/behaviour_research.py).

They check the corpus (labels proven by hidden mutants, no label leaks), the scoring maths, the dry run and the
harness's handling of model errors. No test calls a real model: a fake `claude` on PATH stands in for it.

They live in evals/, not tests/, so CI (system Python, standard library only) does not run them. Run them with
the research virtualenv (Hypothesis, CrossHair and a mutation tool are installed there):
  python3 evals/behaviour_research.py --setup
  "$TMPDIR/lodestar-research-venv/bin/python" -m unittest evals.test_behaviour_research
"""
import ast
import hashlib
import json
import os
import re
import shutil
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


# Hand-made harvested files for the fixture behaviour double(x) = 2x (hidden mutants plus_one: 2x + 1, square: x*x).
# test_zero kills plus_one only; test_not_nine kills square only; test_at_least_four kills neither;
# test_seven fails on the reference (broken) but passes on plus_one.
T_ZERO = "    def test_zero(self):\n        self.assertEqual(impl.double(0), 0)\n\n"
T_NOT_NINE = "    def test_not_nine(self):\n        self.assertNotEqual(impl.double(3), 9)\n\n"
T_AT_LEAST_FOUR = "    def test_at_least_four(self):\n        self.assertGreaterEqual(impl.double(2), 4)\n\n"
T_SEVEN = "    def test_seven(self):\n        self.assertEqual(impl.double(3), 7)\n\n"


def harvested_file(*tests):
    return HEADER + "class T(unittest.TestCase):\n" + "".join(tests)


class TestAmendment(unittest.TestCase):
    """C22: the amendment made after the E4 to E6 results. E5 file labels on hand-made files, --relabel-e5,
    and the amended verdict beside the mechanical one, on hand-computed cases."""

    GOOD_E1 = TestExtendedVerdict.GOOD_E1
    E3_OK = TestExtendedVerdict.E3_OK

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="br-amend-")
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_rate_with_nothing_to_count_is_not_missing(self):
        # E5's Lodestar harvested tests hold no test labelled good: their false-alarm rate is undefined.
        m = {"recall": 0.2, "recall_ci": [0.1, 0.3], "false_alarm": None, "false_alarm_ci": None,
             "weak_n": 10, "good_n": 0}
        self.assertEqual(br._check_metrics("E5: x/lodestar", m), [])
        m["good_n"] = 4      # there were good tests to count, so the missing rate is a real gap
        self.assertEqual(br._check_metrics("E5: x/lodestar", m),
                         ["E5: x/lodestar has no false_alarm", "E5: x/lodestar has no false_alarm_ci"])
        self.assertEqual(br._check_metrics("E5: y", {"weak_n": 3, "good_n": 3}),
                         ["E5: y has no " + k for k in ("recall", "recall_ci", "false_alarm", "false_alarm_ci")])

    def item(self, source, id_):
        base = br.Behaviour(write_fixture_behaviour(self.dir), "synthetic")
        it = br.harvested_item(base, self.dir / "harvest", id_, source)
        labels, _ = br.label_harvested(it)
        return it, labels

    def test_file_that_kills_every_mutant_only_together_is_good(self):
        it, labels = self.item(harvested_file(T_ZERO, T_NOT_NINE), "together")
        self.assertEqual(labels, {"test_zero": "weak", "test_not_nine": "weak"}, "each test alone is weak")
        self.assertEqual(br.label_file(it, labels), ("good", []))

    def test_file_that_misses_a_mutant_is_weak(self):
        it, labels = self.item(harvested_file(T_ZERO, T_AT_LEAST_FOUR, T_SEVEN), "misses")
        self.assertEqual(labels["test_seven"], "broken")
        self.assertEqual(br.label_file(it, labels), ("weak", ["square"]),
                         "a broken test is not part of the suite: square survives every test passing on the reference")

    def test_file_with_no_test_passing_on_the_reference_gets_no_label(self):
        it, labels = self.item(harvested_file(T_SEVEN), "broken_only")
        self.assertEqual(br.label_file(it, labels), (None, []))

    def test_file_totals(self):
        harvested = [{"id": "a", "writer": "haiku", "prompt": "quick"}, {"id": "b", "writer": "haiku", "prompt": "quick"},
                     {"id": "c", "writer": "sonnet", "prompt": "thorough"}, {"id": "d", "writer": "sonnet", "prompt": "thorough"}]
        files = [{"id": "a", "label": "weak", "survivors": ["m"]}, {"id": "b", "label": "good", "survivors": []},
                 {"id": "c", "label": "good", "survivors": []}, {"id": "d", "label": None, "survivors": []}]
        t = br.e5_file_totals(harvested, files)
        self.assertEqual((t["weak_files"], t["good_files"], t["unreviewable_files"]), (1, 2, 1))
        self.assertTrue(t["inconclusive"], "fewer than 10 weak files: inconclusive at file level")
        self.assertEqual(t["per_writer_prompt"]["haiku/quick"]["weak_file_rate"], 0.5)
        self.assertEqual(t["per_writer_prompt"]["sonnet/thorough"]["unreviewable_files"], 1)
        many = [{"id": str(i), "writer": "haiku", "prompt": "quick"} for i in range(10)]
        t = br.e5_file_totals(many, [{"id": str(i), "label": "weak", "survivors": ["m"]} for i in range(10)])
        self.assertFalse(t["inconclusive"])

    def test_relabel_e5_adds_file_labels_and_changes_nothing_else(self):
        write_fixture_behaviour(self.dir)
        harvested = [{"id": "double__haiku_quick_0", "corpus": "synthetic", "behaviour": "double", "writer": "haiku",
                      "prompt": "quick", "rep": 0, "import_error": False,
                      "source": harvested_file(T_ZERO, T_NOT_NINE), "labels": {"test_zero": "weak", "test_not_nine": "weak"}},
                     {"id": "double__sonnet_quick_0", "corpus": "synthetic", "behaviour": "double", "writer": "sonnet",
                      "prompt": "quick", "rep": 0, "import_error": False,
                      "source": harvested_file(T_ZERO, T_AT_LEAST_FOUR, T_SEVEN),
                      "labels": {"test_zero": "weak", "test_at_least_four": "weak", "test_seven": "broken"}},
                     {"id": "double__haiku_thorough_0", "corpus": "synthetic", "behaviour": "double", "writer": "haiku",
                      "prompt": "thorough", "rep": 0, "import_error": False,
                      "source": harvested_file(T_SEVEN), "labels": {"test_seven": "broken"}}]
        report = {"date": "2026-12-18 00:00:00", "experiments": ["e5"], "partial": False,
                  "e5": {"reps": 3, "weak_total": 3, "harvested": harvested, "hand_tally": {"n": 3}},
                  "summary": {"verdict": "drop", "kept": True}}
        path = self.dir / "results" / "behaviour-2026-12-18-000000.json"
        path.parent.mkdir()
        path.write_text(br.json_text(report) + "\n")
        self.assertIn("E5: no file labels", " ".join(br.check_e5_files(report["e5"])))
        with unittest.mock.patch.dict(os.environ, {"BR_CORPUS_DIR": str(self.dir)}):
            with unittest.mock.patch("sys.stdout"):
                self.assertEqual(br.main(["--relabel-e5", str(path)]), 0)
        after = json.loads(path.read_text())
        self.assertEqual(after["e5"]["files"], [
            {"id": "double__haiku_quick_0", "label": "good", "survivors": []},
            {"id": "double__sonnet_quick_0", "label": "weak", "survivors": ["square"]},
            {"id": "double__haiku_thorough_0", "label": None, "survivors": []}])
        t = after["e5"]["file_totals"]
        self.assertEqual((t["weak_files"], t["good_files"], t["unreviewable_files"], t["inconclusive"]), (1, 1, 1, True))
        self.assertEqual(t["per_writer_prompt"]["haiku/quick"]["good_files"], 1)
        self.assertEqual(br.check_e5_files(after["e5"]), [])
        for k in ("files", "file_totals"):
            after["e5"].pop(k)
        self.assertEqual(after, report, "everything but the file labels is unchanged, the summary included")
        self.assertTrue(path.with_suffix(".md").exists())

    def test_check_report_requires_file_labels(self):
        e5 = {"harvested": [{"id": "x"}, {"id": "y"}]}
        self.assertTrue(br.check_e5_files(e5))
        ok = dict(e5, files=[{"id": "x", "label": "good", "survivors": []}, {"id": "y", "label": None, "survivors": []}],
                  file_totals={"weak_files": 0, "good_files": 1, "inconclusive": True, "per_writer_prompt": {}})
        self.assertEqual(br.check_e5_files(ok), [])
        self.assertTrue(br.check_e5_files(dict(ok, files=ok["files"][:1])), "one label per harvested file")
        self.assertTrue(br.check_e5_files(dict(ok, file_totals={})))
        problems = br.check_report({"e5": e5}, ("e5",))
        self.assertTrue(any("file labels" in p for p in problems), problems)
        self.assertTrue(any("hand tally" in p for p in br.check_report({"e5": dict(ok, weak_total=30, hand_tally={"n": 0})},
                                                                       ("e5",))), "the per-test hand tally stays required")

    # The amended verdict. EXT is the amendment's input: E4 recall and false alarms, E5 weak files (and its
    # per-test figures, which only the mechanical rule reads), E6 as pre-registered.
    EXT = {"e4": {"recall": 0.75, "false_alarm": 0.10},
           "e5": {"recall": 0.90, "false_alarm": 0.10, "inconclusive": False, "weak_files": 0},
           "e6": {"recall": 0.83, "false_alarm": 0.12, "e1_recall": 0.93, "e1_false_alarm": 0.02}}

    def summary(self, e2=0.70, e1=None, **ext):
        s = {"e1": e1 or self.GOOD_E1, "e2_recall": e2, "e3": self.E3_OK}
        for k, v in self.EXT.items():
            s[k] = dict(v)
        for k, v in ext.items():
            exp, field = k.split("_", 1)
            s[exp][field] = v
        return s

    def a(self, **kw):
        return br.amended_verdict(self.summary(**kw))

    def test_amended_adopt_and_mechanical_beside(self):
        r = self.a()
        self.assertEqual((r["verdict"], r["mechanical"], r["e1_e3"], r["failed"]), ("adopt", "adopt", "adopt", []))
        self.assertTrue(any("inconclusive at file level" in n for n in r["notes"]), r["notes"])

    def test_amended_e4_recall_only(self):
        r = self.a(e4_false_alarm=0.50)
        self.assertEqual((r["verdict"], r["mechanical"]), ("adopt", "adapt"), "E4 false alarms are not judged")
        self.assertTrue(any("E4 false alarms" in n for n in r["notes"]))
        r = self.a(e4_recall=0.74)
        self.assertEqual(r["verdict"], "adapt")
        self.assertTrue(any(f.startswith("E4 recall") for f in r["failed"]), r["failed"])
        self.assertEqual(self.a(e4_recall=None)["verdict"], "adapt", "a missing figure fails its condition")
        self.assertEqual(self.a(e4_recall=0.10)["verdict"], "adapt", "E4 never drops")

    def test_amended_e5_inconclusive_by_files(self):
        r = self.a(e5_weak_files=9, e5_recall=0.10, e5_false_alarm=0.90)
        self.assertEqual((r["verdict"], r["mechanical"], r["failed"]), ("adopt", "drop", []),
                         "fewer than 10 weak files: E5 is left out, whatever the per-test figures")
        self.assertTrue(any("9 weak files" in n for n in r["notes"]), r["notes"])

    def test_amended_e5_ten_weak_files_is_at_most_adapt(self):
        r = self.a(e5_weak_files=10)
        self.assertEqual(r["verdict"], "adapt", "file-level recall is unmeasured: never adopt")
        self.assertTrue(any(f.startswith("E5 file-level") and "unmeasured" in f for f in r["failed"]), r["failed"])
        r = self.a(e5_weak_files=40, e5_recall=0.10, e5_false_alarm=0.90)
        self.assertEqual((r["verdict"], r["mechanical"]), ("adapt", "drop"), "and never drop on that ground")
        r = self.a(e5_weak_files=None)
        self.assertEqual(r["verdict"], "adapt", "file labels never computed: unmeasured, never a pass")
        self.assertTrue(any("not computed" in f for f in r["failed"]), r["failed"])

    def test_amended_e6_and_e1_e3_as_pre_registered(self):
        self.assertEqual(self.a(e6_recall=0.82)["verdict"], "adapt")
        self.assertEqual(self.a(e6_false_alarm=0.13)["verdict"], "adapt")
        r = self.a(e2=0.60)
        self.assertEqual((r["verdict"], r["e1_e3"]), ("adapt", "adapt"))
        self.assertTrue(r["failed"][0].startswith("E1 to E3"))
        low = dict(self.GOOD_E1, lodestar={"recall": 0.74, "false_alarm": 0.05})
        self.assertEqual(self.a(e1=low)["verdict"], "drop")
        self.assertEqual(br.e1_e3_failed({"e1": low, "e2_recall": 0.60, "e3": self.E3_OK}),
                         ["E1 recall on the lodestar corpus under 90% (under 75%: drop)",
                          "E2 recall of planted ambiguities under 2/3"])

    def test_mechanical_is_the_extended_rule_unchanged(self):
        for kw in ({}, {"e4_false_alarm": 0.11}, {"e5_recall": 0.74}, {"e5_recall": 0.89}, {"e6_recall": 0.82},
                   {"e5_inconclusive": True, "e5_recall": 0.10}, {"e2": 0.60}):
            s = self.summary(**kw)
            r = br.amended_verdict(s)
            self.assertEqual(r["mechanical"], br.extended_verdict(s)["verdict"], kw)
            self.assertEqual(r["e1_e3"], br.verdict_e1_e3(s), kw)
        r = br.amended_verdict({"e1": self.GOOD_E1, "e2_recall": 0.70, "e3": self.E3_OK})
        self.assertEqual((r["verdict"], r["mechanical"], r["status"]), ("adopt", "adopt", "pending"),
                         "until E4 to E6 are all in, the amendment changes nothing")

    def test_summary_carries_both_verdicts(self):
        m = {"recall": 0.8, "recall_ci": [0.5, 0.9], "false_alarm": 0.05, "false_alarm_ci": [0.0, 0.2]}
        best = {c: dict(m, recall=0.95) for c in ("synthetic", "lodestar")}
        report = {"e1": {"best": best, "best_config": "quorum_majority"}, "e2": {"best_recall": 0.8},
                  "e3": {"flows": {"A": {"n": 3, "pass_rate": 0.9, "cost_usd": 2.0},
                                   "B": {"n": 3, "pass_rate": 0.9, "cost_usd": 2.0}}},
                  "e4": {"config": "q", "conditions": {"all": {"reviewed": dict(m, false_alarm=0.5)}}},
                  "e5": {"config": "q", "conditions": {"all": {"reviewed": dict(m, recall=0.5)}}, "inconclusive": False,
                         "weak_total": 300, "file_totals": {"weak_files": 0, "good_files": 112}},
                  "e6": {"config": "q", "conditions": {"all": {"reviewed": m}}, "e1": {"reviewed": m}}}
        s = br.summarise(report)
        self.assertEqual((s["verdict"], s["verdict_mechanical"], s["verdict_e1_e3"]), ("adopt", "drop", "adopt"))
        self.assertEqual(s["e5"]["weak_files"], 0)
        self.assertTrue(s["extension"]["failed"], "the mechanical rule's failed conditions are kept")
        self.assertEqual(s["amended"]["failed"], [])

    def test_check_page_amendment_and_mechanical_verdict(self):
        summary = {"verdict": "adapt", "verdict_mechanical": "drop", "verdict_e1_e3": "adopt",
                   "extension": {"status": "applied", "missing": [], "failed": ["E4 false alarms on faithful tests over 10%"]},
                   "amended": {"failed": ["E5 file-level recall and false alarms unmeasured"], "notes": []}}
        page = ("## Results: E4 to E6\n\nE4 80%, E5 90%, E6 85%.\n\n"
                "## Amendment after the results: E4 and E5\n\nMade after the results were in: E4 and E5 measured "
                "an artefact of labelling each test alone.\n\n"
                "## Verdict\n\n**Verdict: adapt**\n\n**Mechanical verdict (rule as pre-registered): drop**\n\n"
                "**Verdict of E1 to E3: adopt**\n\n## Adapted design\n\nE5: the human reviews each file.\n")

        def problems(text):
            with unittest.mock.patch.object(br, "resolve_report", return_value={"summary": summary}):
                return br.check_page_extension(text, br.page_sections(text), None)

        def about(ps, word):
            return [p for p in ps if word in p]

        ok = problems(page)
        self.assertEqual(about(ok, "Amendment") + about(ok, "echanical") + about(ok, "Adapted design"), [], ok)
        ps = problems(page.replace("## Amendment after the results: E4 and E5", "## Notes"))
        self.assertTrue(about(ps, "Amendment after the results"), ps)
        ps = problems(page.replace("Made after the results were in: E4 and E5", "Made later: E4"))
        self.assertTrue(about(ps, "'after'") and about(ps, "'results'") and about(ps, "'E5'"), ps)
        ps = problems(page.replace("**Mechanical verdict (rule as pre-registered): drop**", ""))
        self.assertTrue(about(ps, "Mechanical verdict"), ps)
        ps = problems(page.replace("(rule as pre-registered): drop", "(rule as pre-registered): adapt"))
        self.assertTrue(about(ps, "mechanical verdict 'adapt'"), ps)
        ps = problems(page.replace("E5: the human reviews each file.", "Nothing."))
        self.assertTrue(about(ps, "E5 failed but the Adapted design"),
                        "the Adapted design section follows the amended verdict's failed conditions")
        self.assertFalse(about(ps, "E4 failed"), "E4's mechanical failure is not the amended verdict's")


CONFLICTING_CONTRACTS = '''def pre_B1(x: int) -> bool:
    return x > 0


def post_B1(x: int, result: int) -> bool:
    return result == 1


def pre_B2(x: int) -> bool:
    return x > 0


def post_B2(x: int, result: int) -> bool:
    return result == 2
'''


class TestHarnessFixes(unittest.TestCase):
    """C24: regression tests for three harness fixes (87ff6eb, ee040d6, 309a5ba)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="br-fix-")
        self.dir = Path(self.tmp.name).resolve()

    def tearDown(self):
        self.tmp.cleanup()

    def test_e3_base_is_resolved_under_a_symlinked_temp_folder(self):
        real = self.dir / "real"
        real.mkdir()
        link = self.dir / "link"
        link.symlink_to(real, target_is_directory=True)
        with unittest.mock.patch.object(tempfile, "tempdir", str(link)):
            base = br.e3_base()
        try:
            self.assertEqual(base, base.resolve(), "the E3 temp folder is not resolved")
            self.assertEqual(base.parent, real)
            reported = Path(os.path.realpath(base / "flow_a_0" / "impl.py"))   # how the agent spells a path
            self.assertEqual(reported.relative_to(base).as_posix(), "flow_a_0/impl.py")
        finally:
            shutil.rmtree(base, ignore_errors=True)

    def test_e2_contract_checks_start_with_an_assert(self):
        modules = []

        def fake_crosshair(folder, target, *a, **k):
            modules.append((Path(folder) / "br_checks.py").read_text())
            return "none"

        with unittest.mock.patch.object(br, "crosshair", fake_crosshair):
            r = br.e2_contract_checks(CONFLICTING_CONTRACTS, "def f(x: int) -> int: ...", ["B1", "B2"])
        self.assertEqual(len(r["outcomes"]), 6)
        tree = ast.parse(modules[0])
        checks = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.startswith("_br_")]
        self.assertEqual(sorted(n.name for n in checks), sorted(r["outcomes"]))
        for n in checks:
            self.assertIsInstance(n.body[0], ast.Assert, f"{n.name} does not start with an assert: CrossHair skips it")

    def test_e2_contract_checks_find_a_known_conflict(self):
        r = br.e2_contract_checks(CONFLICTING_CONTRACTS, "def f(x: int) -> int: ...", ["B1", "B2"])
        self.assertEqual(r["outcomes"]["_br_reach_B1"], "counterexample", r)
        self.assertEqual(r["outcomes"]["_br_overlap_B1_B2"], "counterexample", r)
        self.assertTrue(any("B1 and B2" in f and "conflict" in f for f in r["findings"]), r)

    def test_flow_a_applies_a_denied_write_to_a_root_level_protected_test(self):
        repo = self.dir / "repo"
        work = repo / ".claude" / "work" / "x"
        work.mkdir(parents=True)
        (work / "criteria.json").write_text(json.dumps({"criteria": [], "protected_tests": ["./test_impl.py"]}))
        run = {"tools": [("Write", {"file_path": str(repo / "test_impl.py"), "content": "def test_a():\n    pass\n"}),
                         ("Write", {"file_path": str(repo / "notes.py"), "content": "x = 1\n"})]}
        applied = br.apply_denied_protected_writes(repo, run)
        self.assertEqual(applied, [repo / "test_impl.py"])
        self.assertEqual((repo / "test_impl.py").read_text(), "def test_a():\n    pass\n")
        self.assertFalse((repo / "notes.py").exists(), "a write to a file that is not protected is not applied")

    def test_flow_a_applies_the_working_folder_first(self):
        repo = self.dir / "repo"
        repo.mkdir()
        crit = repo / ".claude" / "work" / "x" / "criteria.json"
        run = {"tools": [("Write", {"file_path": str(repo / "test_impl.py"), "content": "def test_a():\n    pass\n"}),
                         ("Write", {"file_path": str(crit),
                                    "content": json.dumps({"criteria": [], "protected_tests": ["test_impl.py"]})})]}
        applied = br.apply_denied_protected_writes(repo, run)
        self.assertEqual(applied, [crit, repo / "test_impl.py"],
                         "the protected_tests list written in the same round is known before the test write")


# A fake claude for scored runs: --version answers a version; a review call answers every test of its prompt
# (`### test_x` headings), flagging them all as weak when the model is m2 and none otherwise, and reports in
# modelUsage the exact ID the requested name resolved to.
FAKE_REVIEWER = r'''import json, re, sys
a = sys.argv[1:]
if "--version" in a:
    print("9.9.9 (Claude Code)")
    sys.exit(0)
prompt, model = a[a.index("-p") + 1], a[a.index("--model") + 1]
names = sorted(set(re.findall(r"^### (test\w*)\s*$", prompt, re.M)))
verdict = "weak" if model == "m2" else "tests_behaviour"
answer = {n: {"verdict": verdict, "summary": "checks the behaviour"} for n in names}
print(json.dumps({"type": "result", "is_error": False, "result": json.dumps(answer), "total_cost_usd": 0.0,
                  "modelUsage": {model + "-20270101": {"inputTokens": 1}}}))
'''

# The default panel's dry run, recorded before the panel became configurable (empty results folder, so the
# reviewed configuration is quorum_majority): the default must keep planning exactly these calls.
DEFAULT_PLAN = {"E1": 300, "E2": 270, "E3": 66, "E4": 63, "E5": 1200, "E6": 135}


class TestRerunWithNewModels(unittest.TestCase):
    """C25-C27: model IDs recorded, a configurable panel, and --compare."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="br-panel-")
        self.dir = Path(self.tmp.name)
        br.MODEL_IDS.clear()

    def tearDown(self):
        br.MODEL_IDS.clear()
        self.tmp.cleanup()

    def env(self, body=FAKE_REVIEWER):
        env = dict(os.environ)
        env["PATH"] = fake_claude(self.dir, body)
        env["BR_RESULTS_DIR"] = str(self.dir / "results")
        return env

    def harness(self, *argv):
        return subprocess.run([sys.executable, str(ROOT / "evals" / "behaviour_research.py")] + list(argv),
                              cwd=ROOT, capture_output=True, text=True, env=self.env(), timeout=900)

    def plan(self, out):
        return {m.group(1): int(m.group(2)) for m in re.finditer(r"(?m)^(E\d): (\d+) model calls", out)}

    # C25
    def test_c25_ask_records_the_model_ids_that_answered(self):
        rec = br.ask("### test_a\n", "claude-x-1", parse=br.parse_test_verdicts, env=self.env())
        self.assertTrue(rec["ok"], rec)
        self.assertEqual(rec["model_ids"], ["claude-x-1-20270101"])
        self.assertEqual(br.model_ids_report(), {"claude-x-1": ["claude-x-1-20270101"]})

    def test_c25_agent_session_records_the_model_ids(self):
        body = ("import json\n"
                "print(json.dumps({'type': 'system', 'session_id': 's1'}))\n"
                "print(json.dumps({'type': 'result', 'session_id': 's1', 'result': 'done', 'total_cost_usd': 0.0,"
                " 'modelUsage': {'claude-y-2': {}, 'claude-z-3': {}}}))\n")
        with unittest.mock.patch.dict(os.environ, {"PATH": fake_claude(self.dir, body)}):
            run = br.agent_run(self.dir, "do it", "sonnet")
        self.assertEqual(run["model_ids"], ["claude-y-2", "claude-z-3"])
        self.assertEqual(br.model_ids_report(), {"sonnet": ["claude-y-2", "claude-z-3"]})

    def test_c25_markdown_shows_model_ids_and_old_reports_still_render(self):
        md = br.render_md({"claude_version": "9.9.9", "model_ids": {"sonnet": ["claude-sonnet-9-9"]}})
        self.assertIn("sonnet: claude-sonnet-9-9", md)
        old = br.render_md({"claude_version": "9.9.9"})
        self.assertRegex(old, r"Models that answered.*: -")

    # C26
    def test_c26_panel_parsing(self):
        self.assertEqual(br.parse_panel("haiku,sonnet,opus"), ["haiku", "sonnet", "opus"])
        self.assertEqual(br.parse_panel(" claude-x-1 , m2 "), ["claude-x-1", "m2"])
        for bad in ("", " , ", "a,b,c,d,e,f", "a,b,a", "a/b,a_b"):
            with self.assertRaises(ValueError, msg=bad):
                br.parse_panel(bad)
        self.assertEqual(br.condition_name("claude-x-1"), "claude-x-1")
        self.assertEqual(br.condition_name("vendor/model:v2"), "vendor_model_v2")
        self.assertEqual(br.panel_angles(["a", "b", "c", "d", "e"]),
                         {"a": "e1_angle_fail", "b": "e1_angle_wrong_impl", "c": "e1_angle_then_map",
                          "d": "e1_angle_fail", "e": "e1_angle_wrong_impl"})
        self.assertEqual(br.ANGLES, {"haiku": "e1_angle_fail", "sonnet": "e1_angle_wrong_impl",
                                     "opus": "e1_angle_then_map"}, "the default panel keeps its angles")

    def test_c26_bad_panel_is_rejected_with_a_clear_error(self):
        for bad in ("", "a,b,c,d,e,f", "m2,m2"):
            p = self.harness("--dry-run", "--models", bad)
            self.assertNotEqual(p.returncode, 0, bad)
            self.assertIn("--models", p.stderr, bad)

    def test_c26_default_panel_plans_the_same_calls(self):
        p = self.harness("--dry-run")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.plan(p.stdout), DEFAULT_PLAN, p.stdout)
        self.assertIn("2034 calls planned", p.stdout)

    def test_c26_non_default_panel_dry_run(self):
        p = self.harness("--dry-run", "--models", "claude-x-1,m2")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        plan = self.plan(p.stdout)
        corpus = br.load_corpus()
        n_e1 = sum(1 for b in corpus if b.corpus in ("synthetic", "lodestar"))
        n_syn = sum(1 for b in corpus if b.corpus == "synthetic")
        sets = br.load_ambiguity_set()
        planted = [s for s in sets if not s["control"]]
        n_sig = sum(1 for s in sets if s.get("signature"))
        # E1: 15 behaviours x 3 reps x (2 base + 2 angle prompts), plus the contract writer (sonnet, though not in
        # the panel) once per synthetic behaviour and rep: the CrossHair condition exists whatever the panel.
        self.assertEqual(n_e1, 15)
        self.assertEqual(plan["E1"], n_e1 * 3 * 4 + n_syn * 3, p.stdout)
        # E2: each set mapped by both members, the contracts variant on the sets with a signature, the judge.
        self.assertEqual(plan["E2"], len(sets) * 3 * 2 + n_sig * 3 + len(planted) * 2 * 3
                         + sum(1 for s in planted if s.get("signature")) * 3, p.stdout)
        self.assertEqual(plan["E4"], 7 * 3 * 2, p.stdout)

    def test_c26_e1_conditions_quorum_and_correlated_errors_follow_the_panel(self):
        b = br.Behaviour(write_fixture_behaviour(self.dir, tests={"test_a": {"label": "weak"},
                                                                  "test_b": {"label": "good"}}), "synthetic")
        b.tests = {"test_a": {"label": "weak"}, "test_b": {"label": "good"}}
        panel = ["claude-x-1", "m2", "vendor/m:3"]

        def rec(flagged):
            return {"ok": True, "value": {t: {"verdict": "weak" if t in flagged else "tests_behaviour", "summary": ""}
                                          for t in b.tests}, "cost": 0.0, "duration": 0.0, "calls": 1}
        votes = {"claude-x-1": {"test_a"}, "m2": {"test_a", "test_b"}, "vendor/m:3": set()}
        records = {}
        for m in panel:
            records[("base", m, b.id, 0)] = rec(votes[m])
            records[("angle", m, b.id, 0)] = rec(votes[m])
        args = unittest.mock.Mock(models=panel, reps=1)
        r = br.e1_metrics(args, [b], {"records": records, "offline": {}})
        syn = r["conditions"]["synthetic"]
        for c in ("single_claude-x-1", "single_m2", "single_vendor_m_3", "quorum_majority", "quorum_any",
                  "angles_majority", "angles_any"):
            self.assertIn(c, syn)
        self.assertNotIn("single_haiku", syn)
        self.assertEqual(syn["quorum_majority"]["recall"], 1.0, "test_a: 2 of 3 votes, more than half")
        self.assertEqual(syn["quorum_majority"]["false_alarm"], 0.0, "test_b: 1 of 3 votes")
        self.assertEqual(syn["quorum_any"]["false_alarm"], 1.0)
        pairs = r["correlated_errors"]["synthetic"]["pairs"]
        self.assertEqual(sorted(pairs), ["claude-x-1+m2", "claude-x-1+vendor/m:3", "m2+vendor/m:3"])
        self.assertEqual(r["correlated_errors"]["synthetic"]["all"], 0.0)
        problems = br.check_extension("e6", {"models": panel, "reps": 3, "config": "quorum_majority",
                                             "conditions": {"all": {}}, "e1": {}})
        self.assertIn("E6: condition single_claude-x-1 missing (all)", problems, "the report check follows the panel")
        self.assertFalse([p for p in problems if "single_haiku" in p], problems)

    def test_c25_c26_scored_run_on_a_two_model_panel(self):
        p = self.harness("--only", "e4", "--reps", "3", "--models", "claude-x-1,m2", "--review-config",
                         "quorum_majority", "--jobs", "4")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        reports = sorted((self.dir / "results").glob("behaviour-*.json"))
        self.assertEqual(len(reports), 1, p.stdout + p.stderr)
        data = json.loads(reports[0].read_text())
        self.assertEqual(data["model_ids"], {"claude-x-1": ["claude-x-1-20270101"], "m2": ["m2-20270101"]})
        conds = data["e4"]["conditions"]["all"]
        self.assertEqual(conds["single_m2"]["recall"], 1.0)
        self.assertEqual(conds["single_claude-x-1"]["recall"], 0.0)
        self.assertEqual(conds["quorum_majority"]["recall"], 0.0, "one vote of two is not more than half")
        self.assertEqual(conds["quorum_any"]["recall"], 1.0)
        self.assertNotIn("single_haiku", conds)
        self.assertEqual(br.check_report(data, ("e4",)), [])
        md = reports[0].with_suffix(".md").read_text()
        self.assertIn("claude-x-1: claude-x-1-20270101; m2: m2-20270101", md)

    # C27
    def small_report(self, recall, verdict, version, ids=None):
        m = {"recall": recall, "recall_ci": [0, 1], "false_alarm": 0.05, "false_alarm_ci": [0, 1], "no_verdict": 0}
        r = {"claude_version": version, "e1": {"conditions": {"synthetic": {"single_haiku": dict(m)}}},
             "summary": {"verdict": verdict, "verdict_mechanical": "adapt", "verdict_e1_e3": "adopt"}}
        if ids:
            r["model_ids"] = ids
        return r

    def test_c27_compare_two_reports(self):
        old = self.dir / "old.json"
        new = self.dir / "new.json"
        old.write_text(json.dumps(self.small_report(0.80, "adopt", "1.0.0")))
        new.write_text(json.dumps(self.small_report(0.85, "adapt", "2.0.0", {"haiku": ["claude-haiku-9"]})))
        p = self.harness("--compare", str(old), str(new))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = p.stdout
        self.assertRegex(out, r"amended.*OLD adopt \| NEW adapt\s+CHANGED")
        self.assertRegex(out, r"mechanical.*OLD adapt \| NEW adapt\n")
        self.assertRegex(out, r"E1 to E3: OLD adopt \| NEW adopt\n")
        self.assertIn("OLD 1.0.0 | NEW 2.0.0", out)
        self.assertIn("OLD - | NEW haiku: claude-haiku-9", out)
        self.assertRegex(out, r"synthetic/single_haiku\s+80%\s+85%\s+\+5\.0 pts\s+5%\s+5%\s+\+0\.0 pts")

    # The study's results are spread over several report files, one or two experiments each.
    STUDY = ["behaviour-2026-12-18-005924.json", "behaviour-2026-12-18-005351.json",
             "behaviour-2026-12-18-013109.json", "behaviour-2026-12-18-074019.json",
             "behaviour-2026-12-18-085413.json"]

    def compare_in_results(self, old, new):
        """--compare run on the committed reports (BR_RESULTS_DIR pointed at evals/results)."""
        env = self.env()
        env["BR_RESULTS_DIR"] = str(ROOT / "evals" / "results")
        return subprocess.run([sys.executable, str(ROOT / "evals" / "behaviour_research.py"), "--compare", old, new],
                              cwd=ROOT, capture_output=True, text=True, env=env, timeout=300)

    def study(self):
        return ",".join(str(ROOT / "evals" / "results" / f) for f in self.STUDY)

    def test_c27_compare_the_study_merged_from_its_files_with_latest(self):
        p = self.compare_in_results(self.study(), "latest")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = p.stdout
        self.assertNotIn("CHANGED", out)
        self.assertNotIn("incomplete", out)
        self.assertRegex(out, r"amended \(the page's\): OLD adopt \| NEW adopt\n")
        self.assertRegex(out, r"mechanical \(as pre-registered\): OLD drop \| NEW drop\n")
        self.assertRegex(out, r"E1 to E3: OLD adopt \| NEW adopt\n")
        for exp in ("E1:", "E2:", "E3:", "E4:", "E5:", "E6:"):
            self.assertIn("\n" + exp + "\n", out)
        self.assertIn("OLD 2.1.352 (Claude Code) | NEW 2.1.352 (Claude Code)", out)

    def test_c27_one_partial_file_is_not_taken_for_the_study(self):
        e5_only = str(ROOT / "evals" / "results" / "behaviour-2026-12-18-085413.json")
        stored = json.loads(Path(e5_only).read_text())["summary"]
        self.assertEqual(stored["verdict"], "drop", "the file's own summary: the verdict of E5 alone")
        p = self.compare_in_results(e5_only, self.study())
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = p.stdout
        self.assertNotIn("CHANGED", out)
        self.assertNotIn("OLD drop", out, "the file's stale per-file summary is not reported as a verdict")
        self.assertRegex(out, r"amended \(the page's\): OLD incomplete \(no e1, e2, e3, e4, e6\) \| NEW adopt"
                              r"\s+\(not compared: a side is incomplete\)")
        self.assertRegex(out, r"E1 to E3: OLD incomplete \(no e1, e2, e3\) \| NEW adopt")
        # Its own figures are still compared: E5 is the same section on both sides.
        self.assertRegex(out, r"\nE5:\n")
        e5_rows = out.split("\nE5:\n")[1].split("\n\n")[0].splitlines()[1:]
        self.assertTrue(e5_rows and all(re.search(r"\+0\.0 pts", r) for r in e5_rows), e5_rows)

    def test_c27_a_list_merges_with_the_newest_file_winning(self):
        older = self.small_report(0.50, "adopt", "1.0.0")
        newer = self.small_report(0.90, "adopt", "2.0.0", {"haiku": ["claude-haiku-9"]})
        a, b = self.dir / "behaviour-2027-01-01-000000.json", self.dir / "behaviour-2027-01-02-000000.json"
        a.write_text(json.dumps(older))
        b.write_text(json.dumps(newer))
        side = br.load_for_compare(f"{b},{a}")
        self.assertEqual(side["e1"]["conditions"]["synthetic"]["single_haiku"]["recall"], 0.90)
        self.assertEqual(side["claude_version"], "2.0.0", "versions over the files the sections came from")
        p = self.harness("--compare", f"{a},{self.dir / 'missing.json'}", str(b))
        self.assertNotEqual(p.returncode, 0, "a named file that can't be read is an error, not a dropped batch")
        self.assertIn("missing.json", p.stderr)


# A fake claude for the contract writer: E1 and E2 contract prompts get a contract module, Example Mapping a
# questions list, the judge a verdict per planted id, review prompts FAKE_REVIEWER's answer. Each call's model and
# prompt kind go to calls.log beside it.
FAKE_ALL = r'''import json, re, sys
from pathlib import Path
a = sys.argv[1:]
if "--version" in a:
    print("9.9.9 (Claude Code)")
    sys.exit(0)
prompt, model = a[a.index("-p") + 1], a[a.index("--model") + 1]
if prompt.startswith("You write executable contracts for a symbolic checker (CrossHair, analysis"):
    kind, out = "e1_contract", "```python\nimport impl\n\ndef contract_f() -> None:\n    assert True\n```"
elif prompt.startswith("You write executable contracts"):
    ids = sorted(set(re.findall(r"\b(B\d+)\b", prompt))) or ["B1"]
    body = "".join(f"def pre_{i}(*a):\n    return True\n\ndef post_{i}(*a):\n    return True\n\n" for i in ids)
    kind, out = "e2_contract", "```python\n" + body + "```"
elif prompt.startswith("You run an Example Mapping"):
    kind, out = "map", json.dumps({"rules": [], "examples": [], "questions": []})
elif prompt.startswith("You grade whether"):
    ids = re.findall(r"^- `([^`]+)`:", prompt, re.M)
    kind, out = "judge", json.dumps({i: {"raised": False, "evidence": ""} for i in ids})
else:
    names = sorted(set(re.findall(r"^### (test\w*)\s*$", prompt, re.M)))
    kind, out = "review", json.dumps({n: {"verdict": "tests_behaviour", "summary": "x"} for n in names})
with open(Path(sys.argv[0]).parent / "calls.log", "a") as f:
    f.write(f"{model} {kind}\n")
print(json.dumps({"type": "result", "is_error": False, "result": out, "total_cost_usd": 0.0,
                  "modelUsage": {model + "-20270101": {"inputTokens": 1}}}))
'''


class TestContractModel(unittest.TestCase):
    """C26/C8: the CrossHair contract writer does not depend on the panel."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="br-contract-")
        self.dir = Path(self.tmp.name)
        br.MODEL_IDS.clear()

    def tearDown(self):
        br.MODEL_IDS.clear()
        self.tmp.cleanup()

    def calls(self):
        log = self.dir / "calls.log"
        return log.read_text().split("\n") if log.exists() else []

    def run_with_fake(self, fn):
        # CrossHair itself is stubbed ("none": nothing found), so the test checks the wiring, not the solver.
        with unittest.mock.patch.dict(os.environ, {"PATH": fake_claude(self.dir, FAKE_ALL)}), \
                unittest.mock.patch.object(br, "crosshair", lambda *a, **k: "none"), \
                unittest.mock.patch.object(br, "crosshair_available", lambda: True):
            return fn()

    def test_panel_without_sonnet_scores_the_e1_crosshair_condition(self):
        b = next(x for x in br.load_corpus() if x.corpus == "synthetic")
        args = unittest.mock.Mock(models=["claude-x-1", "m2"], reps=1, jobs=2, contract_model="sonnet")
        state = self.run_with_fake(lambda: br.run_e1(args, [b], br.Caller(parallel=2), {}))
        self.assertIn("sonnet e1_contract", self.calls())
        self.assertFalse([c for c in self.calls() if c.startswith("sonnet ") and "contract" not in c],
                         "sonnet writes the contracts only; it is not added to the panel")
        self.assertIn(("contract", "sonnet", b.id, 0), state["records"])
        conds = state["result"]["conditions"]["synthetic"]
        self.assertIn("crosshair", conds, "the CrossHair condition C8 requires is scored")
        self.assertIn("single_claude-x-1", conds)
        self.assertNotIn("single_sonnet", conds)
        self.assertIn("contracts_sonnet", state["result"]["cost"])

    def test_contract_model_option_names_the_writer(self):
        b = next(x for x in br.load_corpus() if x.corpus == "synthetic")
        args = unittest.mock.Mock(models=["m2"], reps=1, jobs=2, contract_model="claude-c-9")
        state = self.run_with_fake(lambda: br.run_e1(args, [b], br.Caller(parallel=2), {}))
        self.assertIn("claude-c-9 e1_contract", self.calls())
        self.assertIn("crosshair", state["result"]["conditions"]["synthetic"])
        self.assertIn("contracts_claude-c-9", state["result"]["cost"])

    def test_panel_without_sonnet_runs_the_e2_contracts_variant(self):
        s = next(x for x in br.load_ambiguity_set() if x.get("signature") and not x["control"])
        args = unittest.mock.Mock(models=["claude-x-1", "m2"], reps=1, contract_model="sonnet")
        state = self.run_with_fake(lambda: br.run_e2(args, [s], br.Caller(parallel=2), {}))
        calls = self.calls()
        self.assertIn("sonnet e2_contract", calls)
        self.assertIn("opus judge", calls, "the judge stays opus whatever the panel")
        self.assertEqual(state["contracts"][(s["id"], 0)]["status"], "ok")
        cv = state["result"]["contracts_variant"]
        self.assertEqual(cv["sets"], 1)
        self.assertEqual(cv["status"], {f"{s['id']}:0": "ok"})
        judged = [v for v in state["result"]["judge_verdicts"] if v["variant"] == "contract"]
        self.assertTrue(judged and all(v["model"] == "sonnet" for v in judged), state["result"]["judge_verdicts"])

    def test_dry_run_counts_the_contract_writer_and_keeps_the_default_plan(self):
        env = dict(os.environ, PATH=fake_claude(self.dir, FAKE_ALL),
                   BR_RESULTS_DIR=str(self.dir / "results"))

        def plan(*argv):
            p = subprocess.run([sys.executable, str(ROOT / "evals" / "behaviour_research.py"), "--dry-run",
                                "--only", "e1,e2"] + list(argv), cwd=ROOT, capture_output=True, text=True,
                               env=env, timeout=600)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            return {m.group(1): int(m.group(2)) for m in re.finditer(r"(?m)^(E\d): (\d+) model calls", p.stdout)}
        self.assertEqual(plan(), {"E1": DEFAULT_PLAN["E1"], "E2": DEFAULT_PLAN["E2"]})
        self.assertEqual(plan("--contract-model", "claude-c-9"), {"E1": DEFAULT_PLAN["E1"], "E2": DEFAULT_PLAN["E2"]},
                         "another writer makes the same number of calls")
        self.assertEqual(plan("--models", "m2"), plan("--models", "m2", "--contract-model", "sonnet"))
        self.assertFalse(self.calls(), "the dry run calls no model")


if __name__ == "__main__":
    unittest.main()
