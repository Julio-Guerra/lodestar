"""Release notes: the script that adds each PR's Outcome to release-please's release PR, and its workflow steps.
A fake `gh` answers from files, so nothing reaches the network. Run: python3 -m unittest -v tests.test_release_notes"""
import json, os, re, sys, tempfile, unittest
from pathlib import Path
from tests.test_intent import ROOT, run

SCRIPT = ROOT / ".github" / "scripts" / "enrich_release_notes.py"
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
REPO = "https://github.com/example/repo"
RELEASE_PR = 84
HEADER = ":robot: I have created a release *beep* *boop*"
FOOTER = "This PR was generated with [Release Please](https://github.com/googleapis/release-please)."
VERSION = f"## [0.3.0]({REPO}/compare/v0.2.0...v0.3.0) (2026-12-28)"

FAKE_GH = """#!{python}
import json, os, sys
from pathlib import Path
data, args = Path(os.environ["FAKE_GH"]), sys.argv[1:]
assert args[0] == "api", args
number = next(a for a in args if a.startswith("repos/example/repo/pulls/")).rsplit("/", 1)[1]
if "PATCH" in args:
    assert args[args.index("--input") + 1] == "-", "gh sends no body without --input -"
    if (data / "refuse-writes").exists():
        print(json.dumps({{"message": "Forbidden"}}))   # like gh: the API's answer on stdout, and exit code 1
        sys.exit("HTTP 403")
    (data / ("written-" + number)).write_text(json.loads(sys.stdin.read())["body"], encoding="utf-8")
    print("{{}}")
elif (data / number).exists():
    print(json.dumps({{"body": json.loads((data / number).read_text(encoding="utf-8"))}}))
else:
    print(json.dumps({{"message": "Not Found", "body": ""}}))
    sys.exit("HTTP 404")
"""


def entry(title, number, sha="a" * 40, tail=""):
    """One line of release-please's notes."""
    return f"* {title} ([#{number}]({REPO}/issues/{number})) ([{sha[:7]}]({REPO}/commit/{sha})){tail}"


def body(*sections):
    """release-please's PR description, from (heading, [lines]) pairs."""
    notes = VERSION + "".join(f"\n\n\n### {heading}\n\n" + "\n".join(lines) for heading, lines in sections)
    return f"{HEADER}\n---\n\n\n{notes}\n\n---\n{FOOTER}"


def outcome(text):
    return f"## TL;DR\n- **Outcome:** {text}\n- **Risk:** low · rollback: revert\n\n## Why\nBecause.\n"


def release_please_reads(text):
    """(version, notes) as release-please 17.12.0 reads a merged release PR (src/util/pull-request-body.ts)."""
    lines = text.strip().replace("\r\n", "\n").split("\n")
    first, last = lines.index("---"), len(lines) - 1 - lines[::-1].index("---")
    assert first < last, "one delimiter only"
    notes = "\n".join(lines[first + 1:last]).strip()
    assert "<details" not in notes, "release-please would look for several releases"
    return re.match(r"^#{2,} \[?(\d+\.\d+\.\d+[^\]]*)\]?", notes).group(1), notes


class NotesCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        gh = self.data / "bin" / "gh"
        gh.parent.mkdir()
        gh.write_text(FAKE_GH.format(python=sys.executable))
        gh.chmod(0o755)
        self.env = dict(os.environ, FAKE_GH=str(self.data), GITHUB_REPOSITORY="example/repo",
                        PATH=f"{gh.parent}{os.pathsep}{os.environ['PATH']}")

    def pr(self, number, text):
        (self.data / str(number)).write_text(json.dumps(text), encoding="utf-8")

    def script(self):
        return run([sys.executable, str(SCRIPT), str(RELEASE_PR)], self.data, env=self.env)

    def written(self):
        path = self.data / f"written-{RELEASE_PR}"
        return path.read_text(encoding="utf-8") if path.exists() else None

    def enrich(self, text):
        """The description the script writes for `text`."""
        self.pr(RELEASE_PR, text)
        res = self.script()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIsNotNone(self.written(), "nothing was written")
        return self.written()

    def assertLeftAlone(self, text):
        self.pr(RELEASE_PR, text)
        res = self.script()
        self.assertNotEqual(res.returncode, 0)
        self.assertIsNone(self.written())
        self.assertIn("::warning::", res.stdout)
        self.assertNotIn("Traceback", res.stdout + res.stderr)


class TestEntries(NotesCase):
    def test_each_pr_shows_its_title_link_and_outcome_by_section(self):
        """B1"""
        self.pr(9, outcome("a task is one approved file."))
        self.pr(64, outcome("the guard counts\n  only changed files."))
        self.pr(2, outcome("checks run once."))
        self.pr(5, outcome("the old behaviour is back."))
        out = self.enrich(body(("Features", [entry("new `flow` as the default", 9)]),
                               ("Bug Fixes", [entry("**hooks:** count fewer files", 64, tail=f", refs [#16]({REPO}/issues/16)")]),
                               ("Performance Improvements", [entry("run once", 2)]),
                               ("Reverts", [entry("undo it", 5)])))
        _, notes = release_please_reads(out)
        changes, update = notes.split("### ⬆️ Update")
        self.assertEqual(changes, f"""{VERSION}

### ✨ New

- **New `flow` as the default** ([#9]({REPO}/pull/9))
  A task is one approved file.

### 🐛 Fixed

- **Hooks: count fewer files** ([#64]({REPO}/pull/64))
  The guard counts only changed files.

### ⚡ Faster

- **Run once** ([#2]({REPO}/pull/2))
  Checks run once.

### ↩️ Reverted

- **Undo it** ([#5]({REPO}/pull/5))
  The old behaviour is back.

""")
        self.assertNotIn("/commit/", update)

    def test_sections_are_put_in_order_and_an_unknown_one_is_kept(self):
        """B1"""
        for number in (1, 2, 3, 4, 5):
            self.pr(number, outcome(f"outcome {number}."))
        out = self.enrich(body(("Dependencies", [entry("raise it", 5)]), ("Reverts", [entry("undo it", 4)]),
                               ("Bug Fixes", [entry("fix it", 3)]), ("Features", [entry("add it", 2)]),
                               ("⚠ BREAKING CHANGES", [f"* rename it ([#1]({REPO}/issues/1))"])))
        _, notes = release_please_reads(out)
        self.assertEqual(re.findall(r"^### (.*)$", notes, re.M),
                         ["⚠️ Breaking changes", "✨ New", "🐛 Fixed", "↩️ Reverted", "Dependencies", "⬆️ Update"])
        self.assertIn(f"### Dependencies\n\n- **Raise it** ([#5]({REPO}/pull/5))\n  Outcome 5.\n", notes)

    def test_a_commit_without_a_pr_shows_its_title_alone(self):
        """B1"""
        sha = "b" * 40
        commit = f" ([{sha[:7]}]({REPO}/commit/{sha}))"
        self.pr(9, outcome("x."))
        out = self.enrich(body(("⚠ BREAKING CHANGES", ["* drop it"]),
                               ("Features", [f"* drop it{commit}", f"* add it{commit}", entry("a", 9)])))
        self.assertIn("### ⚠️ Breaking changes\n\n- **Drop it**\n", out)
        self.assertIn(f"### ✨ New\n\n- **Add it**\n- **A** ", out)

    def test_a_breaking_title_naming_an_issue_is_still_listed_once(self):
        """B1"""
        # release-please links only the first (#N) of a breaking line; the PR is the last one
        self.pr(16, outcome("wrong one."))
        self.pr(9, outcome("right one."))
        issue = f"([#16]({REPO}/issues/16))"
        out = self.enrich(body(("⚠ BREAKING CHANGES", [f"* rename it {issue} (#9)"]),
                               ("Features", [entry(f"rename it {issue}", 9)])))
        self.assertIn(f"### ⚠️ Breaking changes\n\n- **Rename it {issue}** ([#9]({REPO}/pull/9))\n  Right one.\n\n"
                      "### ⬆️ Update", out)

    def test_an_outcome_is_read_among_the_template_s_comments(self):
        """B1"""
        self.pr(9, "<!--\nTitle: a prefix.\n-->\n\n## TL;DR\n<!-- Written by the author. -->\n"
                   "- **Outcome:** it works. <!-- what is different -->\n"
                   "- **Risk:** <!-- low | high -->\n\n## Why\n<!-- The problem,\nover two lines. -->\n")
        out = self.enrich(body(("Features", [entry("a", 9)])))
        self.assertIn(f"- **A** ([#9]({REPO}/pull/9))\n  It works.\n\n### ⬆️ Update", out)

    def test_only_the_first_visible_outcome_counts(self):
        """B1"""
        for name, text in {"one in a comment": "<!-- For example:\n- **Outcome:** an example.\n-->\n- **Outcome:** it works.\n",
                           "a second one": "- **Outcome:** it works.\n- **Outcome:** and again.\n"}.items():
            with self.subTest(name):
                self.pr(9, text)
                out = self.enrich(body(("Features", [entry("a", 9)])))
                self.assertIn("\n  It works.\n\n### ⬆️ Update", out)

    def test_the_last_link_of_a_line_is_the_pr(self):
        """B1"""
        self.pr(16, outcome("wrong one."))
        self.pr(9, outcome("right one."))
        out = self.enrich(body(("Bug Fixes", [entry(f"fix it ([#16]({REPO}/issues/16))", 9)])))
        self.assertIn(f"([#9]({REPO}/pull/9))\n  Right one.\n", out)
        self.assertNotIn("Wrong one", out)

    def test_an_outcome_ends_with_its_paragraph(self):
        """B1"""
        for name, after in {"blank line": "\n\nMore prose.", "heading": "\n## Why\nMore prose.",
                            "bullet": "\n* More prose."}.items():
            with self.subTest(name):
                self.pr(9, f"- **Outcome:** it works.{after}\n")
                out = self.enrich(body(("Features", [entry("a", 9)])))
                self.assertIn("\n  It works.\n\n### ⬆️ Update", out)

    def test_update_commands_come_last(self):
        """B1"""
        self.pr(9, outcome("x."))
        _, notes = release_please_reads(self.enrich(body(("Features", [entry("a", 9)]))))
        last = notes.split("### ⬆️ Update")[1]
        self.assertIn("/plugin marketplace update lodestar", last)
        self.assertIn("claude plugin update lodestar@lodestar", last)
        self.assertIn("restart Claude Code or run `/reload-plugins`", last)
        self.assertNotIn("###", last)

    def test_a_breaking_change_is_listed_once_and_first(self):
        """B1"""
        self.pr(9, outcome("the command has a new name."))
        self.pr(10, outcome("something new."))
        out = self.enrich(body(("⚠ BREAKING CHANGES", [f"* rename it ([#9]({REPO}/issues/9))"]),
                               ("Features", [entry("rename it", 9), entry("add it", 10)])))
        _, notes = release_please_reads(out)
        headings = re.findall(r"^### (.*)$", notes, re.M)
        self.assertEqual(headings, ["⚠️ Breaking changes", "✨ New", "⬆️ Update"])
        breaking, new = notes.split("### ✨ New")
        self.assertIn(f"- **Rename it** ([#9]({REPO}/pull/9))\n  The command has a new name.\n", breaking)
        self.assertNotIn("Rename it", new)
        self.assertIn("**Add it**", new)

    def test_a_section_left_empty_by_its_breaking_changes_is_dropped(self):
        """B1"""
        self.pr(9, outcome("x."))
        out = self.enrich(body(("⚠ BREAKING CHANGES", [f"* rename it ([#9]({REPO}/issues/9))"]),
                               ("Features", [entry("rename it", 9)])))
        self.assertNotIn("✨ New", out)

    def test_an_unusable_outcome_leaves_the_title_alone(self):
        """B2"""
        unusable = {
            "no Outcome line": "Just a sentence.",
            "no description": None,
            "empty": outcome(""),
            "template comment": outcome("<!-- what is different once merged -->"),
            "comment over two lines": outcome("<!-- what is\ndifferent -->"),
            "details block": outcome("see <details><summary>1.2.3</summary>x</details>"),
            "uppercase details": outcome("see <DETAILS>x</DETAILS>"),
            "n/a": outcome("n/a"),
            "N/A with an explanation": outcome("N/A: internal only."),
            "a lone summary tag": outcome("see <summary>x"),
            "a lone closing tag": outcome("ends it </details>"),
            "details in code": outcome("wraps it in `<details>`."),
            "unclosed comment": outcome("text <!-- never closed"),
        }
        for name, text in unusable.items():
            with self.subTest(name):
                self.pr(9, text)
                self.pr(10, outcome("still here."))
                _, notes = release_please_reads(self.enrich(body(("Features", [entry("a", 9), entry("b", 10)]))))
                self.assertIn(f"- **A** ([#9]({REPO}/pull/9))\n- **B** ([#10]({REPO}/pull/10))\n  Still here.\n", notes)

    def test_an_outcome_that_only_mentions_n_a_is_kept(self):
        """B2"""
        for text in ("Shows n/a for an empty field.", "N/analysis is a word."):
            with self.subTest(text):
                self.pr(9, outcome(text))
                self.assertIn(f"\n  {text}\n", self.enrich(body(("Features", [entry("a", 9)]))))

    def test_an_outcome_written_on_github_with_crlf_is_read(self):
        """B1"""
        self.pr(9, outcome("it works.").replace("\n", "\r\n"))
        out = self.enrich(body(("Features", [entry("a", 9)])))
        self.assertIn("\n  It works.\n", out)
        self.assertNotIn("\r", out)


class TestReleasePleaseStillReadsIt(NotesCase):
    def test_version_notes_header_and_footer_survive(self):
        """B3"""
        self.pr(9, outcome("one.\n---\nnot part of it"))
        out = self.enrich(body(("Features", [entry("a", 9)])))
        version, notes = release_please_reads(out)
        self.assertEqual(version, "0.3.0")
        self.assertIn("  One.\n", notes)
        self.assertNotIn("not part of it", notes)
        self.assertIn("### ⬆️ Update", notes)
        self.assertTrue(out.startswith(HEADER + "\n---\n"))
        self.assertTrue(out.endswith("\n---\n" + FOOTER))

    def test_a_description_edited_on_github_with_crlf_is_read(self):
        """B3"""
        self.pr(9, outcome("one."))
        text = body(("Features", [entry("a", 9)]))
        self.assertEqual(self.enrich(text.replace("\n", "\r\n")), self.enrich(text))

    def test_the_notes_end_at_the_last_delimiter(self):
        """B3"""
        self.pr(9, outcome("x."))
        self.assertLeftAlone(body(("Features", [entry("a", 9)])) + "\n---\nmore")

    def test_a_second_run_changes_nothing(self):
        """B3"""
        self.pr(9, outcome("one."))
        first = self.enrich(body(("Features", [entry("a", 9)])))
        (self.data / f"written-{RELEASE_PR}").unlink()
        self.pr(RELEASE_PR, first)
        res = self.script()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIsNone(self.written())


class TestFailuresLeaveItAlone(NotesCase):
    def test_an_unreadable_description_is_left_alone(self):
        """B4"""
        self.pr(9, outcome("x."))
        good = body(("Features", [entry("a", 9)]))
        for name, text in {"empty": None, "no delimiter": good.replace("\n---\n", "\n"),
                           "no version heading": good.replace(VERSION, ""),
                           "a heading without a version": good.replace(VERSION, "## Unreleased"), "no entry": body(),
                           "a line it doesn't know": good.replace("### Features", "Written by hand.\n\n### Features"),
                           }.items():
            with self.subTest(name):
                self.assertLeftAlone(text)

    def test_a_failing_github_call_leaves_it_alone(self):
        """B4"""
        self.pr(9, outcome("x."))
        with self.subTest("the release PR can't be read"):
            res = self.script()
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("::warning::", res.stdout)
            self.assertIsNone(self.written())
        with self.subTest("a PR that can't be read"):
            self.assertLeftAlone(body(("Features", [entry("a", 9), entry("b", 404)])))
        with self.subTest("a refused write"):
            (self.data / "refuse-writes").touch()
            self.assertLeftAlone(body(("Features", [entry("a", 9)])))

    def test_the_workflow_steps_may_fail_and_come_after_the_release(self):
        """B4"""
        text = WORKFLOW.read_text(encoding="utf-8")
        steps = re.split(r"\n(?=      - )", text)
        lines = [[re.sub(r"^- ", "", line.strip()) for line in s.splitlines()] for s in steps]
        ours = [i for i, s in enumerate(lines) if "if: ${{ steps.release.outputs.pr }}" in s]
        self.assertEqual(len(ours), 2, "the checkout and the script, both only when a release PR is open")
        for i in ours:
            self.assertIn("continue-on-error: true", lines[i])
        self.assertIn("uses: actions/checkout@v4", lines[ours[0]])
        self.assertIn("ref: dev", lines[ours[0]])
        self.assertIn('run: python3 .github/scripts/enrich_release_notes.py "$RELEASE_PR"', lines[ours[-1]])
        self.assertIn("RELEASE_PR: ${{ fromJSON(steps.release.outputs.pr || '{}').number }}", lines[ours[-1]])
        self.assertIn("GH_TOKEN: ${{ secrets.RELEASE_TOKEN || github.token }}", lines[ours[-1]])
        moves_main = next(i for i, s in enumerate(steps) if ":refs/heads/main" in s)
        self.assertLess(moves_main, min(ours))
        self.assertNotIn("continue-on-error", steps[moves_main])
