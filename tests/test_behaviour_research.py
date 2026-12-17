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
        for exp in ("e1", "e2", "e3"):
            self.assertIn(exp, p.stdout.lower())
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


if __name__ == "__main__":
    unittest.main()
