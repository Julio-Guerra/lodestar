"""Specs in the repository (C16), three cases:
(a) the repo already has specs; (b) it has none and none are added; (c) it has none and the human
decides to start keeping them. Run: python3 -m unittest -v tests.test_specs"""
import json, sys, unittest
from tests.test_intent import SCRIPT, Repo, run

SPEC = "specs/001-plus-quokka/spec.md"
SPEC_TEXT = "# Feature: plus_quokka\n\n## Requirements\n- plus_quokka(a, b) returns a + b.\n"
CALC = "def plus_quokka(a, b):\n    return a + b\n"
VERIFY = 'python3 -c "from calc import plus_quokka; assert plus_quokka(2, 3) == 5"'


def cli(r, *args):
    return run([sys.executable, str(SCRIPT), *args], r.path)


def write_task(r, spec=None, intent=None):
    r.work.mkdir(parents=True, exist_ok=True)
    (r.work / "INTENT.md").write_text(intent if intent is not None else
                                      (f"# Goal\nRequirements: see {spec}.\n" if spec else "# Goal\nAdd plus_quokka.\n"))
    crit = {"size": "S", "status": "active",
            "criteria": [{"id": "C1", "text": "plus_quokka(2, 3) == 5", "verify": VERIFY}], "protected_tests": []}
    if spec:
        crit["spec"] = spec
    (r.work / "criteria.json").write_text(json.dumps(crit))
    r.approve()


def finish(r):
    (r.path / "calc.py").write_text(CALC)
    r.eval_pass()
    commit(r)   # close refuses uncommitted work
    return cli(r, "close", "--yes")


def commit(r):
    for args in (["add", "-A"], ["commit", "-q", "-m", "task"]):
        run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args], r.path)


def repo_files(r):
    """Files the task leaves in the repository (committed or untracked, git-visible; the first commit is empty).
    Python's bytecode cache is left out: the verify command imports calc.py, which writes __pycache__/ unless
    PYTHONDONTWRITEBYTECODE is set."""
    files = run(["git", "ls-files", "-c", "-o", "--exclude-standard"], r.path).stdout.split()
    return sorted(f for f in files if "__pycache__/" not in f)


def with_existing_spec():
    r = Repo()
    (r.path / SPEC).parent.mkdir(parents=True)
    (r.path / SPEC).write_text(SPEC_TEXT)
    run(["git", "add", "-A"], r.path)
    run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "spec"], r.path)
    return r


class TestRepoWithSpecs(unittest.TestCase):
    """(a) The repository already keeps specs (Spec Kit layout)."""

    def test_session_start_says_the_repo_keeps_specs(self):
        r = with_existing_spec()
        out = r.hook("session-start", {"source": "startup"}).stdout
        self.assertIn("This repository keeps specs", out)
        self.assertIn(SPEC, out)

    def test_task_without_spec_field_gets_a_lint_warning(self):
        r = with_existing_spec()
        write_task(r)
        out = cli(r, "lint").stdout
        self.assertIn("keeps specs (specs/*/spec.md) but criteria.json names none", out)

    def test_named_spec_is_protected_reinjected_and_fingerprinted(self):
        r = with_existing_spec()
        write_task(r, spec=SPEC)
        self.assertEqual(cli(r, "lint").returncode, 0)
        out = r.hook("session-start", {"source": "resume"}).stdout
        self.assertIn(f"{SPEC} (spec in force)", out)
        self.assertIn("plus_quokka(a, b) returns a + b", out)
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit(SPEC))), "ask")
        # Changed through the shell: detected, code blocked until the human approves.
        (r.path / SPEC).write_text(SPEC_TEXT + "- also floats\n")
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("calc.py", "Write"))), "deny")
        self.assertIn("changed without approval", cli(r, "check").stdout)

    def test_approved_spec_edit_drops_the_old_verdict(self):
        r = with_existing_spec()
        write_task(r, spec=SPEC)
        (r.path / "calc.py").write_text(CALC)
        r.eval_pass()
        self.assertEqual(cli(r, "check").returncode, 0)
        (r.path / SPEC).write_text(SPEC_TEXT + "- also accepts c\n")
        r.hook("post-tool", r.edit(SPEC))           # an approved edit of the spec
        res = cli(r, "check")
        self.assertNotEqual(res.returncode, 0)
        self.assertNotIn("changed without approval", res.stdout)

    def test_check_fails_while_the_named_spec_is_missing(self):
        r = with_existing_spec()
        write_task(r, spec="specs/002-plus-wombat/spec.md")
        res = cli(r, "check")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("spec named in criteria.json is missing: specs/002-plus-wombat/spec.md", res.stdout)

    def test_spec_stays_in_the_repository_at_close(self):
        r = with_existing_spec()
        write_task(r, spec=SPEC)
        res = finish(r)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertFalse(r.work.exists())
        self.assertEqual((r.path / SPEC).read_text(), SPEC_TEXT)


class TestRepoWithoutSpecsNoneAdded(unittest.TestCase):
    """(b) No specs in the repository, and the decision is not to add any (the default)."""

    def test_session_start_says_keep_requirements_in_the_working_folder(self):
        r = Repo()
        out = r.hook("session-start", {"source": "startup"}).stdout
        self.assertIn("This repository keeps no specs", out)
        self.assertIn("write nothing", out)

    def test_no_spec_warning_and_nothing_left_but_the_code_after_close(self):
        r = Repo()
        write_task(r)
        lint = cli(r, "lint").stdout
        self.assertNotIn("spec", lint.lower())
        res = finish(r)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(repo_files(r), ["calc.py"])      # no specs/, no working folder
        self.assertFalse((r.path / "specs").exists())
        self.assertFalse(r.work.exists())


class TestRepoStartsKeepingSpecs(unittest.TestCase):
    """(c) No specs yet; the human decides this repository starts keeping them."""

    INTENT = ("# Goal\nRequirements: see specs/001-plus-quokka/spec.md.\n\n## Decisions\n"
              "- 2026-12-13 · The maintainer: this repository starts keeping specs.\n")

    def test_first_spec_is_protected_from_its_creation_and_then_handled_like_a(self):
        r = Repo()
        write_task(r, spec=SPEC, intent=self.INTENT)
        # Named but not written yet: check fails, and writing it opens an approval prompt.
        self.assertIn("spec named in criteria.json is missing", cli(r, "check").stdout)
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit(SPEC, "Write"))), "ask")
        (r.path / SPEC).parent.mkdir(parents=True)
        (r.path / SPEC).write_text(SPEC_TEXT)
        r.hook("post-tool", r.edit(SPEC, "Write"))      # the human approved the write
        self.assertIn("approved", cli(r, "status").stdout)
        out = r.hook("session-start", {"source": "startup"}).stdout
        self.assertIn("This repository keeps specs", out)  # it counts as "has specs" from now on
        self.assertIn(f"{SPEC} (spec in force)", out)

    def test_spec_and_code_stay_after_close(self):
        r = Repo()
        write_task(r, spec=SPEC, intent=self.INTENT)
        (r.path / SPEC).parent.mkdir(parents=True)
        (r.path / SPEC).write_text(SPEC_TEXT)
        r.hook("post-tool", r.edit(SPEC, "Write"))
        res = finish(r)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(repo_files(r), ["calc.py", SPEC])
        self.assertFalse(r.work.exists())

    def test_lint_on_the_spec_field(self):
        r = Repo()
        write_task(r, spec="docs/plus.md", intent="# Goal\nAdd plus_quokka.\n")
        out = cli(r, "lint").stdout
        self.assertIn("doesn't follow the layout specs/<NNN>-<short-name>/spec.md", out)
        self.assertIn("INTENT.md doesn't name the spec docs/plus.md", out)
        r2 = Repo()
        write_task(r2, spec="../outside/spec.md")
        res = cli(r2, "lint")
        self.assertEqual(res.returncode, 1)
        self.assertIn("must be a path inside the repository", res.stdout)


if __name__ == "__main__":
    unittest.main()
