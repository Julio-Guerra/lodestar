"""Verify dedupe: within one check, a verify command shared by several criteria runs once and its result is reused
for each of them. Run: python3 -m unittest -v tests.test_verify_dedupe"""
import json, unittest
from tests.test_intent import Repo


def counting(name, code=0):
    """A verify command that appends one line to .git/`name` each time it runs, then exits with `code`.
    Inside .git so the count file is not code git would track (which would make the verdict stale)."""
    return f"echo run >> .git/{name}; echo output-of-{name}; exit {code}"


class TestVerifyDedupe(unittest.TestCase):
    def repo(self, verifies):
        r = Repo()
        r.write_intent()
        crit = json.loads((r.work / "criteria.json").read_text())
        crit["criteria"] = [{"id": f"C{i}", "text": f"criterion {i}", "verify": v}
                            for i, v in enumerate(verifies, 1)]
        (r.work / "criteria.json").write_text(json.dumps(crit))
        r.approve(); r.eval_pass()
        return r

    def runs(self, r, name):
        f = r.path / ".git" / name
        return len(f.read_text().splitlines()) if f.exists() else 0

    def test_shared_command_runs_once_and_each_criterion_is_reported(self):
        shared = counting("shared.log")
        r = self.repo([shared, shared, shared])
        res = r.cli("check")
        self.assertEqual(self.runs(r, "shared.log"), 1, res.stdout + res.stderr)
        for i in (1, 2, 3):
            self.assertIn(f"✓ C{i} criterion {i}", res.stdout)
        self.assertIn("C2 reuses C1's run", res.stderr)
        self.assertIn("C3 reuses C1's run", res.stderr)
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_failing_shared_command_fails_every_criterion_naming_it(self):
        bad = counting("bad.log", code=1)
        r = self.repo([bad, counting("good.log"), bad])
        res = r.cli("check")
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(self.runs(r, "bad.log"), 1)
        self.assertIn("✗ C1 criterion 1", res.stdout)
        self.assertIn("✓ C2 criterion 2", res.stdout)
        self.assertIn("✗ C3 criterion 3", res.stdout)
        # the failure output shows under each failing criterion
        self.assertEqual(res.stdout.count("output-of-bad.log"), 2, res.stdout)

    def test_distinct_commands_each_run(self):
        r = self.repo([counting("a.log"), counting("b.log"), counting("a.log") + " "])
        res = r.cli("check")
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertEqual(self.runs(r, "b.log"), 1)
        # no normalisation: a second spelling of the same command (trailing space) runs again
        self.assertEqual(self.runs(r, "a.log"), 2)


if __name__ == "__main__":
    unittest.main()
