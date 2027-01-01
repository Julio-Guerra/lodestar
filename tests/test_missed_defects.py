"""evals/missed_defects.py: every planted gap is a real one, and the script tells a gap let through from a guarded one.
No model is called. Run: python3 -m unittest -v tests.test_missed_defects"""
import importlib.util, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load():
    spec = importlib.util.spec_from_file_location("missed_defects", ROOT / "evals" / "missed_defects.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


M = load()


class Planted(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="missed-test-"))
        self.addCleanup(shutil.rmtree, self.base, True)

    def test_each_gap_is_real(self):
        """The weak tests pass on correct work, on the starting code and on every wrong version, and the proof tells each
        wrong version from correct work."""
        for case in M.CASES:
            self.assertGreaterEqual(len(case.gaps), 3)
            self.assertEqual(set(case.gaps), set(case.proof))
            self.assertTrue(case.broken)
            for name, code in dict({"right": case.right, "start": case.wrong(*case.broken)},
                                   **{g: case.wrong(g) for g in case.gaps}).items():
                with self.subTest(case=case.name, version=name):
                    self.assertTrue(M.tests_pass(self.base, case, code, case.test_text()))
            for gap in case.gaps:
                with self.subTest(case=case.name, gap=gap):
                    self.assertTrue(M.proven(self.base, case, case.right, gap))
                    self.assertFalse(M.proven(self.base, case, case.wrong(gap), gap))

    def test_what_got_through(self):
        case = next(c for c in M.CASES if c.name == "split_bill")
        start, weak = case.wrong(*case.broken), case.test_text()
        self.assertEqual(M.got_through(self.base, case, start, weak),
                         {"larger last": "the code still breaks it", "one pays the rest": "no test fails on it",
                          "negative people": "no test fails on it"})
        better = weak + "\n    def test_order(self):\n        self.assertEqual(split_bill(101, 3), [34, 34, 33])\n"
        self.assertEqual(M.got_through(self.base, case, case.right, better), {"negative people": "no test fails on it"})

    def test_dry_run_builds_every_case(self):
        env = dict(M.R.clean_env(), PATH=os.pathsep.join([os.path.dirname(sys.executable), "/usr/bin", "/bin"]))
        p = subprocess.run([sys.executable, str(ROOT / "evals" / "missed_defects.py"), "--dry-run"], cwd=ROOT,
                           capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(p.stdout.count("would run: "), len(M.CASES))


if __name__ == "__main__":
    unittest.main()
