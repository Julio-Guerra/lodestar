"""Release lifecycle: dev for day-to-day work, main as the release branch, release-please on dev, a version-bump
check on main and a Conventional Commits check on PR titles. Run: python3 -m unittest -v tests.test_release"""
import json, os, re, subprocess, sys, tempfile, unittest
from pathlib import Path
from tests.test_intent import ROOT, run

BUMP = ROOT / ".github" / "scripts" / "check_version_bump.py"
TITLE = ROOT / ".github" / "scripts" / "check_pr_title.py"
GIT_ID = ["-c", "user.email=t@example.com", "-c", "user.name=t"]
ZEROS = "0" * 40


def section(text, heading):
    """The body of a `## heading` section, empty when it is missing."""
    marker = f"\n## {heading}\n"
    return text.split(marker)[1].split("\n## ")[0] if marker in text else ""


def flat(text):
    return " ".join(text.split())


class History:
    """A throwaway git repository whose commits each set plugin.json to a given content."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        res = run(["git", *GIT_ID, *args], self.path)
        assert res.returncode == 0, res.stderr
        return res.stdout.strip()

    def commit(self, version=None, raw=None, other=None):
        """Commits plugin.json with `version` (or the `raw` text, or no file when both are None) and returns the SHA."""
        manifest = self.path / ".claude-plugin" / "plugin.json"
        if version is not None or raw is not None:
            manifest.parent.mkdir(exist_ok=True)
            manifest.write_text(raw if raw is not None else json.dumps({"name": "lodestar", "version": version}))
        elif manifest.exists():
            manifest.unlink()
        if other is not None:
            (self.path / "README.md").write_text(other)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def check(self, base, head=None):
        args = [sys.executable, str(BUMP), base] + ([head] if head else [])
        return run(args, self.path)


class TestVersionBumpCheck(unittest.TestCase):
    def assertPasses(self, res):
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def assertFails(self, res, *names):
        out = res.stdout + res.stderr
        self.assertEqual(res.returncode, 1, out)
        self.assertIn("[Lodestar]", out)
        for name in names:
            self.assertIn(name, out)

    def test_a_higher_version_passes(self):
        h = History()
        base = h.commit("0.1.0")
        self.assertPasses(h.check(base, h.commit("0.1.1", other="x")))
        self.assertPasses(h.check(base))   # HEAD by default

    def test_versions_compare_as_numbers(self):
        h = History()
        base = h.commit("9.9.9")
        self.assertPasses(h.check(base, h.commit("10.0.0")))
        h2 = History()
        base = h2.commit("0.9.0")
        self.assertPasses(h2.check(base, h2.commit("0.10.0")))

    def test_an_equal_version_fails_when_anything_changed(self):
        h = History()
        base = h.commit("0.1.0")
        self.assertFails(h.check(base, h.commit("0.1.0", other="docs only")), "0.1.0")

    def test_a_lower_version_fails(self):
        h = History()
        base = h.commit("0.2.0")
        self.assertFails(h.check(base, h.commit("0.1.9")), "0.2.0", "0.1.9")

    def test_a_version_that_is_not_x_y_z_fails(self):
        for bad in ("0.1.1-rc1", "v0.1.1", "0.1", "1.0.0.0", ""):
            h = History()
            base = h.commit("0.1.0")
            self.assertFails(h.check(base, h.commit(bad)), "0.1.0")

    def test_an_empty_diff_passes(self):
        h = History()
        base = h.commit("0.1.0")
        self.assertPasses(h.check(base, h.commit("0.1.0")))   # an empty commit: nothing changed

    def test_a_new_branch_passes(self):
        h = History()
        h.commit("0.1.0")
        self.assertPasses(h.check(ZEROS))
        self.assertPasses(h.check(""))

    def test_unreadable_state_never_passes(self):
        h = History()
        base = h.commit("0.1.0")
        self.assertFails(h.check(base, h.commit(raw="{not json")), "plugin.json")
        h2 = History()
        base = h2.commit("0.1.0")
        self.assertFails(h2.check(base, h2.commit(other="manifest removed")), "plugin.json")
        h3 = History()
        base = h3.commit(other="no manifest yet")
        self.assertFails(h3.check(base, h3.commit("0.1.0")), "plugin.json")
        h4 = History()
        h4.commit("0.1.0")
        self.assertFails(h4.check("1234567890abcdef1234567890abcdef12345678"))
        self.assertFails(h4.check("no-such-ref"))
        h5 = History()
        base = h5.commit(raw=json.dumps({"name": "lodestar"}))
        self.assertFails(h5.check(base, h5.commit("0.1.0")))


class TestPrTitleCheck(unittest.TestCase):
    def run_title(self, title):
        """Runs the check with PR_TITLE set to `title`, or unset when it is None."""
        args = [sys.executable, str(TITLE)]
        if title is None:
            env = {k: v for k, v in os.environ.items() if k != "PR_TITLE"}
            return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, env=env)
        return run(args, ROOT, env={"PR_TITLE": title})

    def test_conventional_titles_pass(self):
        for title in ("feat: x", "fix(hooks): x", "feat!: x", "chore(dev): release 0.2.0", "fix(intent.py)!: y",
                      "docs: say how to update", "perf: x", "refactor: x", "test: x", "ci: x", "build: x",
                      "revert: x"):
            res = self.run_title(title)
            self.assertEqual(res.returncode, 0, f"{title!r}: {res.stdout}{res.stderr}")

    def test_other_titles_fail_with_the_types(self):
        for title in ("Harden the hooks", "feat:x", "feat: ", "feature: x", "Feat: x", "feat(): x", "feat x",
                      "", None):
            res = self.run_title(title)
            out = res.stdout + res.stderr
            self.assertEqual(res.returncode, 1, f"{title!r}: {out}")
            self.assertIn("[Lodestar]", out, repr(title))
            for word in ("feat", "fix", "perf", "minor", "patch", "!"):
                self.assertIn(word, out, f"{title!r}: {word}")


class TestWorkflows(unittest.TestCase):
    def setUp(self):
        self.test = (ROOT / ".github" / "workflows" / "test.yml").read_text()
        self.release = (ROOT / ".github" / "workflows" / "release.yml").read_text()
        title = ROOT / ".github" / "workflows" / "pr-title.yml"
        self.title = title.read_text() if title.exists() else ""

    def job(self, text, name):
        """The text of one job in a workflow, up to the next job at the same indentation."""
        m = re.search(rf"^  {name}:\n(.*?)(?=^  \S|\Z)", text, re.M | re.S)
        self.assertIsNotNone(m, f"job {name}")
        return m.group(1)

    def test_the_suite_runs_every_test_module(self):
        # tests/run.py finds every tests/test_*.py on disk, so test_release.py runs with the rest.
        self.assertIn("python3 tests/run.py", self.job(self.test, "unittest"))
        self.assertTrue((ROOT / "tests" / "test_release.py").exists())

    def test_push_ci_runs_only_on_main_and_dev(self):
        # A push to a branch with an open PR started two runs at once, and the macOS jobs waiting for a
        # runner were cancelled: other branches are tested through their pull request only.
        on = re.search(r"^on:\n(.*?)^jobs:", self.test, re.M | re.S)
        self.assertIsNotNone(on, "test.yml's on: block")
        push = re.search(r"^  push:\n((?:    .*\n)+)", on.group(1), re.M)
        self.assertIsNotNone(push, "test.yml: push must list its branches")
        self.assertEqual(push.group(1), "    branches: [main, dev]\n")   # no other branch, no paths filter
        self.assertIn("  pull_request:", on.group(1))
        ci = flat(section((ROOT / "CONTRIBUTING.md").read_text(), "Pull requests"))
        self.assertIn("pushes to `main` and `dev`", ci)

    def steps(self, job):
        """A job's steps, as text (a blank line doesn't end them)."""
        m = re.search(r"^    steps:\n((?:(?:      .*)?\n)+)", job, re.M)
        self.assertIsNotNone(m, "the job's steps")
        return m.group(1)

    def step_list(self, job):
        """A job's steps in order, each as a dict of its keys that hold a value (`uses`, `run`, `if`, `python-version`…)."""
        steps = re.split(r"(?m)^      - ", self.uncommented(self.steps(job)))[1:]
        return [dict(re.findall(r"(?m)^ *([\w-]+): (.+)$", step)) for step in steps]

    def assert_matrix(self, job, pairs):
        """The job runs exactly these (os, python) pairs, all to the end, on that os and with that Python."""
        self.assertRegex(job, r"(?m)^    runs-on: \$\{\{ matrix\.os \}\}$")
        self.assertIn("python-version: ${{ matrix.python }}", self.steps(job))
        strategy = re.search(r"^    strategy:\n((?:      .*\n)+)", job, re.M)
        self.assertIsNotNone(strategy, "the job's strategy")
        entries = "".join(f'          - os: {system}\n            python: "{python}"\n' for system, python in pairs)
        self.assertEqual(self.uncommented(strategy.group(1)),
                         "      fail-fast: false\n      matrix:\n        include:\n" + entries)

    def uncommented(self, text):
        return re.sub(r"(?m)^ *#.*\n", "", text)

    def test_ci_runs_on_every_pull_request_and_push_to_main_and_dev(self):
        """No branch or path filter keeps the suite from running."""
        on = re.search(r"^on:\n(.*?)^jobs:", self.test, re.M | re.S).group(1)
        self.assertEqual(self.uncommented(on), "  push:\n    branches: [main, dev]\n"
                                               "  pull_request:\n    types: [opened, synchronize, reopened]\n")

    def test_linux_runs_on_every_event_under_the_names_the_ruleset_requires(self):
        """Linux with Python 3.9 and 3.13, on pushes and pull requests alike."""
        job = self.job(self.test, "unittest")
        self.assert_matrix(job, [("ubuntu-24.04", "3.9"), ("ubuntu-latest", "3.13")])
        self.assertNotRegex(job, r"(?m)^    (if|name|needs):")   # skipped, renamed or waiting: the PR can't merge
        self.assertIn("run: python3 tests/run.py\n", self.steps(job))
        self.assertNotIn("if:", self.steps(job))

    def test_macos_runs_on_pull_requests_only(self):
        """GitHub cancels a macOS job that gets no runner and marks the run failed, so a push starts none."""
        job = self.job(self.test, "unittest-macos")
        self.assertEqual(re.findall(r"^    if: (.*)$", job, re.M), ["github.event_name == 'pull_request'"])
        self.assertNotRegex(job, r"(?m)^    needs:")              # skipped with the job it waits for

    def test_one_macos_machine_runs_the_suite_with_both_pythons(self):
        """B1: one job without a matrix asks for one machine. Its steps are the Linux job's and nothing else: the
        checkout and the git identity once, then the Python set-up and the suite, for 3.9 and again for 3.13. Each
        set-up puts its version first on the PATH, where many tests find the `python3` they start."""
        def bare(job, *left_out):
            return [{k: v for k, v in step.items() if k not in left_out} for step in self.step_list(job)]
        job = self.job(self.test, "unittest-macos")
        self.assertEqual(re.findall(r"(?m)^    runs-on: (.*)$", job), ["macos-latest"])
        self.assertNotRegex(job, r"(?m)^    strategy:")           # a matrix asks for one machine per entry
        checkout, python, identity, *suite = bare(self.job(self.test, "unittest"), "name")
        self.assertEqual(python, {"uses": "actions/setup-python@v5", "python-version": "${{ matrix.python }}"})
        self.assertEqual(suite, [{"run": "python3 tests/run.py"}, {"run": "python3 evals/run.py --dry-run"}])
        self.assertEqual(bare(job, "name", "if"),                 # the conditions: the next test
                         [checkout, identity] + [dict(python, **{"python-version": '"3.9"'})] + suite
                                              + [dict(python, **{"python-version": '"3.13"'})] + suite)

    def test_a_failure_with_one_python_does_not_hide_the_other_on_macos(self):
        """B2: GitHub skips the steps after a failed one unless their `if` says otherwise. Every 3.13 step runs unless
        the job is cancelled, and no failure is forgiven, so the job still fails and the PR shows it."""
        steps = self.step_list(self.job(self.test, "unittest-macos"))
        first = [step.get("python-version") for step in steps].index('"3.13"')   # the first 3.13 step: its set-up
        self.assertEqual([step.get("if") for step in steps[:first]], [None] * first)
        self.assertEqual([step.get("if") for step in steps[first:]], ["${{ !cancelled() }}"] * 3)
        self.assertNotIn("continue-on-error", self.test)

    def test_no_other_job_uses_macos(self):
        """Neither another job of test.yml nor another workflow brings macOS back on a push."""
        rest = self.test.replace(self.job(self.test, "unittest-macos"), "").replace("  unittest-macos:\n", "")
        others = [p.read_text() for p in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")) if p.name != "test.yml"]
        self.assertGreaterEqual(len(others), 2)                   # release.yml and pr-title.yml at least
        for text in [rest] + others:
            self.assertNotIn("macos", self.uncommented(text).lower())

    def test_contributing_says_one_macos_machine_runs_both_pythons(self):
        """B3: how the macOS tests run, and why both versions share a machine."""
        ci = flat(section((ROOT / "CONTRIBUTING.md").read_text(), "Pull requests"))
        self.assertIn("Both Python versions run one after the other on one macOS machine", ci)
        why = ci.split("Both Python versions run one after the other on one macOS machine", 1)[1].split(". ", 1)[0]
        self.assertIn("scarce", why)
        self.assertIn("one instead of two", why)

    def test_contributing_says_macos_is_tested_on_pull_requests_only(self):
        """What CI runs on macOS, and why."""
        ci = flat(section((ROOT / "CONTRIBUTING.md").read_text(), "Pull requests"))
        self.assertIn("The macOS tests run on pull requests only", ci)
        why = ci.split("The macOS tests run on pull requests only", 1)[1].split(". ", 1)[0]
        self.assertIn("no macOS machine", why)
        self.assertIn("marks the whole run as failed", why)

    def test_a_title_edit_does_not_rerun_the_matrix(self):
        # An `edited` run of test.yml (unittest skipped) became the commit's latest run and hid the full one,
        # so the dev ruleset refused the merge: test.yml must not run on `edited` at all.
        on = re.search(r"^on:\n(.*?)^jobs:", self.test, re.M | re.S).group(1)
        types = re.search(r"types:\s*\[([^\]]*)\]", on)
        self.assertIsNotNone(types, "test.yml: pull_request must list its types")
        self.assertEqual([t.strip() for t in types.group(1).split(",")], ["opened", "synchronize", "reopened"])
        self.assertNotIn("edited", self.test)
        self.assertNotIn("if:", self.job(self.test, "unittest"))
        self.assertIsNone(re.search(r"^  pr-title:", self.test, re.M), "pr-title must leave test.yml")

    def test_title_check_has_its_own_workflow(self):
        on = re.search(r"^on:\n(.*?)^(?:permissions|jobs):", self.title, re.M | re.S)
        self.assertIsNotNone(on, "pr-title.yml's on: block")
        self.assertNotIn("push:", on.group(1))
        types = re.search(r"types:\s*\[([^\]]*)\]", on.group(1))
        self.assertIsNotNone(types, "pr-title.yml: pull_request must list its types")
        self.assertEqual([t.strip() for t in types.group(1).split(",")],
                         ["opened", "edited", "synchronize", "reopened"])
        self.assertRegex(self.title, r"(?m)^permissions:\n  contents: read\n(?!  \S)")
        self.assertEqual(re.findall(r"(?m)^  (\S+):\n", self.title.split("\njobs:\n", 1)[1]), ["pr-title"])
        ci = flat(section((ROOT / "CONTRIBUTING.md").read_text(), "Pull requests"))
        self.assertIn("`.github/workflows/pr-title.yml`", ci)
        self.assertIn("editing a PR never reruns the tests", ci)

    def test_version_bump_job_guards_main(self):
        job = self.job(self.test, "version-bump")
        self.assertIn("fetch-depth: 0", job)
        self.assertIn("refs/heads/main", job)
        self.assertIn("github.event.before", job)
        self.assertIn("github.base_ref == 'main'", job)
        self.assertIn("github.event.pull_request.base.sha", job)
        self.assertIn(".github/scripts/check_version_bump.py", job)
        self.assertIn("pull_request:", self.test)

    def test_pr_title_job_reads_the_title_from_env(self):
        job = self.job(self.title, "pr-title")   # the dev ruleset requires a check named pr-title
        self.assertIn("github.base_ref == 'dev'", job)
        self.assertIn("PR_TITLE: ${{ github.event.pull_request.title }}", job)
        self.assertIn(".github/scripts/check_pr_title.py", job)
        run_lines = [l for l in job.splitlines() if "run:" in l]
        self.assertTrue(run_lines)
        for line in run_lines:   # never interpolated into the shell
            self.assertNotIn("github.event.pull_request.title", line)
        for kind in ("opened", "edited", "synchronize", "reopened"):
            self.assertIn(kind, self.title)

    def test_release_runs_release_please_on_dev_and_moves_main(self):
        r = self.release
        self.assertRegex(r, r"on:\s*\n\s+push:\s*\n\s+branches:\s*\[\s*dev\s*\]")
        self.assertIn("contents: write", r)
        self.assertIn("pull-requests: write", r)
        self.assertIn("googleapis/release-please-action@551209b7dd10cb61b2fbcdce28aa097d1e689759", r)
        self.assertIn("target-branch: dev", r)
        self.assertIn("config-file: release-please-config.json", r)
        self.assertIn("manifest-file: .release-please-manifest.json", r)
        self.assertIn("token: ${{ secrets.RELEASE_TOKEN || github.token }}", r)
        self.assertIn("release_created", r)
        self.assertIn("fetch-depth: 0", r)
        bump = r.index(".github/scripts/check_version_bump.py origin/main")
        push = r.index(":refs/heads/main")
        self.assertLess(bump, push)
        self.assertNotIn("--force", r)
        self.assertNotRegex(r, r"push[^\n]*\s-f\b")
        self.assertNotRegex(r, r"push[^\n]*\+")

    def evaluate(self, expression, outputs):
        """What the runner makes of `fromJSON(steps.release.outputs.<name> || '<fallback>').<property>`. An output that
        wasn't set is an empty string, and an empty string isn't JSON: it raises here, and fails the job there."""
        m = re.fullmatch(r"fromJSON\(steps\.release\.outputs\.(\w+)(?: \|\| '([^']*)')?\)\.(\w+)", expression)
        self.assertIsNotNone(m, f"an expression this test can't evaluate: {expression}")
        name, fallback, prop = m.groups()
        value = json.loads(outputs.get(name) or fallback or "").get(prop)
        return "" if value is None else str(value)

    def test_a_push_without_a_release_pr_does_not_fail_the_release_job(self):
        """B8: right after a release, release-please has no release PR to give. The runner evaluates a step's `env` before
        its `if`, so the last step, though skipped, failed the job (2 runs, the 0.3.0 release and the push after it)."""
        steps = self.step_list(self.job(self.release, "release-please"))
        parsed = [(step, key) for step in steps for key, value in step.items() if "fromJSON" in value]
        self.assertEqual([(step["run"], key) for step, key in parsed],
                         [('python3 .github/scripts/enrich_release_notes.py "$RELEASE_PR"', "RELEASE_PR")])
        self.assertEqual(self.release.count("fromJSON("), 1)
        step, key = parsed[0]
        expression = re.fullmatch(r"\$\{\{ (.*) \}\}", step[key]).group(1)
        for outputs in ({}, {"pr": ""}):
            self.assertEqual(self.evaluate(expression, outputs), "")
        self.assertEqual(self.evaluate(expression, {"pr": '{"number": 97, "title": "chore(dev): release 0.3.1"}'}), "97")
        self.assertEqual(step["if"], "${{ steps.release.outputs.pr }}")   # without a release PR, still skipped


class TestReleaseConfig(unittest.TestCase):
    def test_release_please_config(self):
        config = json.loads((ROOT / "release-please-config.json").read_text())
        self.assertEqual(config.get("bootstrap-sha", "")[:7], "317d0c9")
        package = config["packages"]["."]
        merged = dict(config, **package)
        self.assertEqual(merged["release-type"], "simple")
        self.assertIs(merged["skip-changelog"], True)
        self.assertIs(merged["include-component-in-tag"], False)
        self.assertIs(merged["bump-minor-pre-major"], True)
        self.assertIn({"type": "json", "path": ".claude-plugin/plugin.json", "jsonpath": "$.version"},
                      merged["extra-files"])
        # Refresh the release PR on every push to dev, even when its notes don't change, so its branch and
        # CI match what would ship. release-please reads this one only at the top level, never per package.
        self.assertIs(config.get("always-update"), True)

    def test_versions_agree(self):
        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
        manifest = json.loads((ROOT / ".release-please-manifest.json").read_text())
        self.assertEqual(manifest, {".": plugin["version"]})
        self.assertRegex(plugin["version"], r"^\d+\.\d+\.\d+$")
        market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
        for entry in market["plugins"]:
            self.assertNotIn("version", entry)   # plugin.json alone decides

    def test_no_changelog_or_version_file(self):
        self.assertFalse((ROOT / "CHANGELOG.md").exists())
        self.assertFalse((ROOT / "version.txt").exists())


SUITE = "python3 tests/run.py"


class TestDocs(unittest.TestCase):
    def setUp(self):
        self.contributing = (ROOT / "CONTRIBUTING.md").read_text()

    def test_suite_command_lists_the_release_tests(self):
        for name in ("AGENTS.md", "CONTRIBUTING.md"):
            self.assertIn(SUITE, flat((ROOT / name).read_text()).replace("\\ ", ""), name)

    def test_pull_requests_target_dev_with_a_prefixed_title(self):
        prs = flat(section(self.contributing, "Pull requests"))
        for needed in ("`dev`", "squash", "PR title", "`fix:`", "`feat:`", "`!`", "patch", "minor",
                       "`docs:`", "`ci:`"):
            self.assertIn(needed, prs, f"CONTRIBUTING.md's Pull requests section: {needed}")

    def test_releases_section_states_the_lifecycle(self):
        rule = flat(section(self.contributing, "Releases"))
        for needed in (".claude-plugin/plugin.json", "`version`", "0.1.1", "`main`", "`dev`",
                       "already at the latest version", "release PR", "release-please", "`vX.Y.Z`",
                       "GitHub release", "fast-forward", "check_version_bump.py", "claude --plugin-dir .",
                       "default branch", "squash", "RELEASE_TOKEN", "bootstrap-sha",
                       "Allow GitHub Actions to create and approve pull requests", "workflows write",
                       "git push origin vX.Y.Z:main", "Pull request title"):
            self.assertIn(needed, rule, f"CONTRIBUTING.md's Releases section: {needed}")
        self.assertNotIn("read and write permission", rule)   # release.yml declares its own permissions

    def test_revert_is_a_patch_release(self):
        # release-please lists reverts in the notes, so a revert: alone opens a patch release
        prs = section(self.contributing, "Pull requests")
        patch_row = next(l for l in prs.splitlines() if "patch" in l and l.startswith("|"))
        self.assertIn("`revert:`", patch_row)
        none_row = next(l for l in prs.splitlines() if "none" in l and l.startswith("|"))
        self.assertNotIn("revert", none_row)
        help_text = TITLE.read_text()
        patch_line = next(l for l in help_text.splitlines() if "patch release" in l)
        self.assertIn("revert:", patch_line)
        self.assertNotIn("revert", next(l for l in help_text.splitlines() if "no release" in l))

    def test_breaking_changes_come_from_the_title_only(self):
        # only the PR title survives the squash merge: a footer in the description may never reach dev
        self.assertNotIn("BREAKING CHANGE", self.contributing)

    def test_agents_start_from_dev_and_prefix_pr_titles(self):
        git = flat(section((ROOT / "AGENTS.md").read_text(), "5. Git"))
        for needed in ("`dev`", "PR title", "Conventional Commits", "bump"):
            self.assertIn(needed, git, f"AGENTS.md §5: {needed}")

    def test_prs_are_opened_against_dev_explicitly(self):
        # main stays the default branch (the marketplace installs from it), so GitHub proposes main:
        # agents and contributors must ask for dev.
        texts = {"AGENTS.md §5": flat(section((ROOT / "AGENTS.md").read_text(), "5. Git")),
                 "CONTRIBUTING.md's Pull requests": flat(section(self.contributing, "Pull requests"))}
        for where, text in texts.items():
            for needed in ("default branch", "`gh pr create --base dev`"):
                self.assertIn(needed, text, f"{where}: {needed}")


class TestReadmeUpdate(unittest.TestCase):
    def test_update_section(self):
        update = flat(section((ROOT / "README.md").read_text(), "Update"))
        for needed in ("`main`", "releases", "/plugin marketplace update lodestar",
                       "claude plugin update lodestar@lodestar", "/reload-plugins", "auto-update", "Marketplaces"):
            self.assertIn(needed, update, f"README.md's Update section: {needed}")


if __name__ == "__main__":
    unittest.main()
