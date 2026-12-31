"""The shell guard and the kept copy of the approved intent: what the shell may do freely (B7), the redirections and the
folder deletion that stay refused (B8), that a free change to what the human approved is detected (B9), the forms of
`intent.py close` (B10), the copy (B11), `intent.py restore` (B12) and the line that points to it (B13). The integrity
manifest is in tests/test_integrity.py. Hook tests feed the JSON Claude Code sends, in throwaway repositories.
Run: python3 -m unittest -v tests.test_shell_guard"""
import json, os, re, subprocess, sys, time, unittest, warnings
from pathlib import Path
from unittest import mock
warnings.simplefilter("ignore", ResourceWarning)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_behaviour_flow import BRepo   # noqa: E402
from test_guards import KIT, approved, decided, write   # noqa: E402
from test_intent import Repo   # noqa: E402

W = ".claude/work/main"
RESTORE = r"intent\.py\"? restore`"   # quoted when the checkout isn't under the home folder
# Lodestar's own records, written out, not read from the kit: a name missing from its list would go unseen.
RECORDS = (".integrity.json", ".lock.json", ".eval-seal", ".mapping-seal", ".review-seals.json", ".stop-blocks",
           ".hooks.log", ".check-cache", ".metrics.jsonl", ".asked", ".asked-before", ".tree-last", ".mutants/a.json",
           ".approved/INTENT.md", ".approved/INTENT.md.replaced", ".sessions/abc", ".points/promises/a.json")


def bash(r, command, cwd=None):
    return decided(r, {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd or r.path)})


def reason(r, command):
    res = r.hook("pre-tool", {"tool_name": "Bash", "tool_input": {"command": command}})
    return json.loads(res.stdout)["hookSpecificOutput"]["permissionDecisionReason"]


def last_log(r):
    return (r.work / ".hooks.log").read_text().splitlines()[-1]


def shell(r, command):
    """Runs a command the guard must let through, as Claude's Bash tool would."""
    if bash(r, command) is not None:
        raise AssertionError(f"refused: {command}")
    subprocess.run(["/bin/sh", "-c", command], cwd=r.path, check=True, stdin=subprocess.DEVNULL)


class TestTheShellIsFree(unittest.TestCase):
    """B7: a command that isn't one of the four refused kinds isn't denied, whatever files it names."""

    BODY = ("Don't `cp x INTENT.md` (or `rm INTENT.md`):\n1) `sed -i` on criteria.json\n2) open() and .write_text on "
            "eval.md\n\"rename\" .claude/work/main/trace.md")
    MENTIONS = (
        f"gh pr create --base dev --title 'fix: x' --body \"$(cat <<'EOF'\n{BODY}\nEOF\n)\"",
        f"gh pr create --title x --body-file - <<'EOF'\n{BODY}\nEOF",
        f"git commit -q -F - <<'EOF'\n{BODY}\nEOF",
        "git commit -m \"docs: don't rm or cp INTENT.md\" && git push",
        "git commit -m 'refactor: Ctx.relock() records the approval'",
        "cat > notes.py <<'EOF'\nopen('INTENT.md').read()  # rm criteria.json\nEOF",
        "cat > notes.md <<'EOF'\nthe text goes to ->\nINTENT.md\nEOF",
        f"grep -n rename {W}/INTENT.md",
        f"grep -rn 'write_text\\|open(' {W} | head -5",
        f"(cd {W} && grep -n 'rm ' INTENT.md eval.md)",
        f"cat {W}/.hooks.log 2>&1",
        f"cat {W}/eval.md > /tmp/eval-copy.txt",
        f"ls -la {W} {W}/.sessions",
        f"git commit -m 'turn it off, or OFF' && ls {W}",
        "python3 -c 'import intent; intent.Ctx(\".\").relock()'",
        "grep -n relock intent-mode/intent.py",
        "python3 intent-mode/intent.py check",
        "python3 intent-mode/intent.py restore",
        "ls",
    )
    # Writes to what matters: free, because the change is detected (TestFreeChangesAreDetected, test_integrity.py)
    # or its gap is named in docs/limitations.md.
    WRITES = (
        f"sed -i '' s/a/b/ {W}/INTENT.md",
        f"cp x {W}/criteria.json",
        f"rm {W}/INTENT.md",
        f"echo x | tee {W}/eval.md",
        f"python3 - <<'EOF'\nfrom pathlib import Path\np = Path('{W}/INTENT.md')\np.write_text(p.read_text())\nEOF",
        f"python3 -c \"open('{W}/.lock.json', 'w').write('x')\"",
        f"rm {W}/.lock.json",
        f"cp x {W}/.eval-seal",
        f"rm -f {W}/*",
        f"rm {W}/.sessions/abc",
        "touch .claude/work/OFF",
        f"echo '- note' >> {W}/PROGRESS.md",
        f"mv notes.md {W}/",
    )
    # A recursive rm, or a redirection, on something else.
    ELSEWHERE = (
        f"rm -rf build && grep -n Goal {W}/INTENT.md",
        f"rm -rf build && ls -la {W}",
        f"rm -rf build | ls {W}",
        f"rm -f build/x; ls -r {W}",
        f"rm -f build/x\nls -r {W}",
        f"rm -rf {W}/notes",
        f"rm -r {W}/reviews/promises",
        f"rm a-r {W}",
        f"rm -f {W}",
        f"grep -r alarm {W}",
        f"confirm -r {W}",
        f"rmtool -r {W}",
        "rm -rf claude/work",
        "rm -rf .claude/worktrees/old",
        "rm -rf .claude/workspace",
        "echo x > .claude/worktrees/w/reviews/b",
        "echo x > .claude/worktrees/w/.approved/b",
        "echo x > .approved/a.txt",
        "echo x > app.lock.json",
        "echo hi > notes.asked",
        f"echo x > notes-eval.md && ls {W}",
        f"echo x > {W}/reviews.md",
        "echo x > commands/intent.md",
        "echo x > docs/eval.MD",
    )

    def test_allowed(self):
        r = approved()
        for cmd in self.MENTIONS + self.WRITES + self.ELSEWHERE:
            with self.subTest(cmd=cmd):
                self.assertIsNone(bash(r, cmd))


class TestRefusedInTheShell(unittest.TestCase):
    """B8: a redirection onto a report or a record, and a plain `rm -r` of a task's folder; the edit tools' own deny
    covers the same records."""

    NAMES = ("INTENT.md", "criteria.json", "eval.md", "mapping.md", "reviews/promises/x.md") + RECORDS
    FORMS = ("echo x > {W}/{name}", "echo x >> {W}/{name}", "echo x >{W}/{name}", "echo x > \"{W}/{name}\"",
             "echo x > '/x/my repo/{W}/{name}'", "echo x > \"/x/my repo/{W}/{name}\"",
             "W={W}; echo x > \"$W/{name}\"", "echo x > {W}/{name}; ls", "(cd /x && echo x > {W}/{name})", "cat > {W}/{name} <<'EOF'\nx\nEOF")
    CASES = ("echo x > {W}/EVAL.MD", "echo x > .CLAUDE/WORK/main/intent.md", "echo x > .claude/WORK/main/Reviews/promises/x.md",
             "echo x > {W}/.LOCK.json", "echo x > {W}/.Approved/INTENT.md", "cd .CLAUDE/work/main && echo x > intent.md")
    BARE = ("echo x > INTENT.md", "echo x > ./eval.md", "echo x > .lock.json", "echo x >  eval.md",
            "echo x > eval.md&& ls", "echo x > eval.md| cat")
    FOLDER = (
        f"rm -rf {W}",
        f"rm -fr ./{W}/",
        f"rm -f -r {W}",
        f"rm --recursive {W}",
        f"rm -R \"/x/repo/{W}\"",
        f"rm -rf '/x/my repo/{W}'",
        "rm -rf .claude/work",
        "rm -rf .claude/work/another-branch-1a2b3c",
        "rm -rf /tmp/x .CLAUDE/Work/main",
        f"cd /x && rm -rf {W}; ls",
        f"rm -rf {W} && ls",
        f"rm -rf {W} 2>/dev/null",
        f"rm -rf {W} build",
        f"rm  -r  {W}",
        f"rm -rf {W}&& ls",
        f"ls\nrm -rf {W}\nls",
        "(cd /x; rm -rf .claude/work)",
    )
    REDIRECT_REASON = ("Intent mode: change INTENT.md / criteria.json only with the edit tools (the human approves). eval.md, "
                       "mapping.md and reviews/ are each written by their own agent (intent-evaluator, example-mapper, "
                       "test-reviewer-<name>) with its Write tool: written any other way, they don't count. The kit's other "
                       "files are its own.")
    REMOVE_REASON = ("Intent mode: this would delete a task's whole working folder: its intent isn't in git, and the kept "
                     "copy of the approved text goes with it. Remove only the files you mean, or ask the human.")

    def refused(self, commands, text, tag):
        r = approved()
        for cmd in commands:
            with self.subTest(cmd=cmd):
                self.assertEqual(bash(r, cmd), "deny")
                self.assertTrue(last_log(r).endswith("deny " + tag), last_log(r))
        self.assertEqual(reason(r, commands[0]), text.replace("<approve>", KIT.approve_cmd(KIT.Ctx(str(r.path)))))

    def test_redirections(self):
        self.refused([f.format(W=W, name=n) for n in self.NAMES for f in self.FORMS]
                     + [c.format(W=W) for c in self.CASES] + list(self.BARE), self.REDIRECT_REASON, "bash-redirect")

    def test_every_redirection_says_what_to_do_instead(self):
        r = approved()
        for name in self.NAMES:
            with self.subTest(name=name):
                self.assertEqual(reason(r, f"echo x > {W}/{name}"), self.REDIRECT_REASON)

    def test_the_working_folder(self):
        self.refused(self.FOLDER, self.REMOVE_REASON, "bash-remove")

    def test_the_edit_tools_refuse_every_record(self):
        r = approved()
        for name in RECORDS:
            with self.subTest(name=name):
                self.assertEqual(write(r, f"{W}/{name}"), "deny")

    def test_approving_stays_the_humans(self):
        """B6 of the task on what `approve` names: the form its messages give (`cd … && …`) is refused like the others."""
        self.refused(("python3 x/intent.py approve", "env -u CLAUDECODE python3 x.py", "unset CLAUDECODE; ls",
                      "cd ~/x && python3 ~/k/intent.py approve",
                      "cd ~/'my x' && python3 \"/my k/intent.py\" approve"),
                     "Intent mode: approving the intent is the human's job, in their own terminal. The command, "
                     "which works from any folder: `<approve>`.", "bash-approve")

    def test_approve_itself_refuses_claude(self):
        """B6: past the guard, `approve` still refuses without a terminal, or with CLAUDECODE set, and records
        nothing."""
        r = BRepo()
        r.write_behaviours()
        env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
        for terminal, extra in ((False, {}), (True, {"CLAUDECODE": "1"})):
            with self.subTest(terminal=terminal), mock.patch.dict(os.environ, dict(env, **extra), clear=True), \
                    mock.patch.object(KIT.sys, "stdin", mock.Mock(isatty=lambda: terminal)), \
                    mock.patch("builtins.input", return_value="YES"):
                with self.assertRaises(SystemExit) as stop:
                    KIT.run_hook("approve", {}, KIT.Ctx(str(r.path)))
                self.assertIn("REFUSED: manual approval must be done by a human", str(stop.exception.code))
                self.assertFalse((r.work / ".lock.json").exists())


class TestFreeChangesAreDetected(unittest.TestCase):
    """B9: the guard lets these through; the fingerprint or the seal shows them."""

    def green(self, r):
        """Brings the task to a finished state, so that what holds it afterwards is the change and nothing else."""
        r.eval_pass()
        self.assertIsNone(write(r, "app.py"))
        self.assertEqual(r.cli("check").returncode, 0)
        res = r.hook("stop")
        self.assertEqual(res.returncode, 0, res.stderr)

    def held(self, r, why):
        self.assertEqual(write(r, "app.py"), "deny")
        self.assertNotEqual(r.cli("check").returncode, 0)
        for _ in range(2):   # and it stays held
            res = r.hook("stop")
            self.assertEqual(res.returncode, 2)
            self.assertIn(why, res.stderr)

    def test_source_of_truth_changed_or_deleted(self):
        for cmd, why in ((f"sed s/Add/Drop/ {W}/INTENT.md > /tmp/x-$$ && mv /tmp/x-$$ {W}/INTENT.md",
                          f"changed without approval: {W}/INTENT.md"),
                         (f"rm {W}/INTENT.md", f"deleted since its approval: {W}/INTENT.md"),
                         (f"sed 's/add(2,3)==5/true/' {W}/criteria.json > /tmp/x-$$ && mv /tmp/x-$$ {W}/criteria.json",
                          f"changed without approval: {W}/criteria.json"),
                         (f"cp /dev/null {W}/criteria.json", f"{W}/criteria.json is missing or not valid JSON"),
                         (f"rm {W}/criteria.json", f"{W}/criteria.json is missing or not valid JSON")):
            with self.subTest(cmd=cmd):
                r = approved()
                self.green(r)
                shell(r, cmd)
                self.held(r, why)

    def test_a_deleted_file_is_named_everywhere(self):
        """"No intent written yet" is for a task never approved: an approved file that is gone is said to be, with a
        copy to restore or without one."""
        def criteria_flow():
            return approved()

        def behaviour_flow():
            r = BRepo()
            r.write_behaviours(); r.approve()
            return r
        for flow, name in ((criteria_flow, "INTENT.md"), (criteria_flow, "criteria.json"), (behaviour_flow, "INTENT.md")):
            for copy in (True, False):
                with self.subTest(flow=flow.__name__, name=name, copy=copy):
                    r = flow()
                    if not copy:
                        (r.work / ".approved" / name).unlink()
                    (r.work / name).unlink()
                    gate = json.loads(r.hook("pre-tool", r.edit("app.py")).stdout)["hookSpecificOutput"]
                    self.assertEqual(gate["permissionDecision"], "deny")
                    for text in (gate["permissionDecisionReason"], r.cli("status").stdout):
                        self.assertIn(f"deleted since its approval: {W}/{name}", text)
                        self.assertNotIn("no intent written", text)
                        self.assertNotIn("write it before coding", text)
                    stop = r.hook("stop")
                    self.assertEqual(stop.returncode, 2)
                    self.assertIn(f"{W}/{name}", stop.stderr)
                    self.assertNotIn("no intent written", stop.stderr)

    def test_either_sign_of_a_lost_record_holds_the_session(self):
        """The manifest remembers the record, and so does the kept copy's folder: one is enough."""
        import shutil
        for forget in (lambda r: shutil.rmtree(r.work / ".approved"), lambda r: (r.work / ".integrity.json").unlink()):
            r = approved()
            forget(r)
            (r.work / ".lock.json").unlink()
            for _ in range(2):
                res = r.hook("stop")
                self.assertEqual(res.returncode, 2)
                self.assertIn("approval record is missing", res.stderr)

    def test_behaviour_flow_intent_changed_or_deleted(self):
        for cmd, why in ((f"echo more | tee -a {W}/INTENT.md > /dev/null", f"changed without approval: {W}/INTENT.md"),
                         (f"rm {W}/INTENT.md", f"{W}/INTENT.md is missing")):
            with self.subTest(cmd=cmd):
                r = BRepo()
                r.write_behaviours(); r.approve(); r.accept_all()
                self.green(r)
                shell(r, cmd)
                self.held(r, why)

    def test_a_deleted_approval_record_holds_the_session(self):
        """Whatever deleted it: the guard can't name every way to, so the hold must not depend on it."""
        for r in (approved(), BRepo()):
            with self.subTest(flow=type(r).__name__):
                if isinstance(r, BRepo):
                    r.write_behaviours(); r.approve()
                sid = {"session_id": "s-1"}
                r.hook("post-tool", dict(r.edit("app.py", "Write"), **sid))
                (r.path / "app.py").write_text("x = 1\n")
                self.assertEqual(r.hook("stop", sid).returncode, 2)
                (r.work / ".lock.json").unlink()
                for _ in range(2):
                    res = r.hook("stop", sid)
                    self.assertEqual(res.returncode, 2)
                    self.assertIn("approval record is missing", res.stderr)
                self.assertEqual(write(r, "app.py"), "deny")
                self.assertIn("approval record is missing", r.cli("status").stdout)
                self.assertEqual(r.cli("restore").returncode, 1)   # it brings back a text, never an approval

    def test_the_record_and_the_intent_both_deleted(self):
        for r in (approved(), BRepo()):
            with self.subTest(flow=type(r).__name__):
                if isinstance(r, BRepo):
                    r.write_behaviours(); r.approve()
                (r.work / ".lock.json").unlink()
                (r.work / "INTENT.md").unlink()
                for _ in range(2):
                    res = r.hook("stop")
                    self.assertEqual(res.returncode, 2)
                    self.assertRegex(res.stderr, "the approval record is missing|INTENT.md is missing, and so is the approval")
                    self.assertNotIn("criteria.json is missing", res.stderr)
                self.assertEqual(write(r, "app.py"), "deny")
                self.assertIn("the approval record is missing", "; ".join(KIT.Ctx(str(r.path)).lock_problems()))

    def test_approving_again_after_a_deleted_record_forgives_no_test(self):
        """The record held what the test files were at the first approval. Taken again now, that snapshot would hide a
        test weakened since: the guard says it can't tell instead."""
        r = BRepo()
        r.write_file("tests/test_old.py", "assert add(2, 3) == 5\n")
        r.commit("tests/test_old.py")
        r.write_behaviours(); r.approve(); r.accept_all(); r.eval_pass()
        self.assertEqual(r.check().returncode, 0)
        r.write_file("tests/test_old.py", "pass\n")
        self.assertIn("tests/test_old.py", r.check().stdout)
        (r.work / ".lock.json").unlink()
        r.approve(); r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn("test guard can't tell which test files the task changed: the approval record was deleted", res.stdout)
        self.assertIn("Guard base:", res.stdout)

    def test_a_record_nobody_vouches_for_holds_the_session(self):
        """Unreadable, rewritten so that an unapproved intent looks approved, or with a manifest that can't be read:
        a finished task is held again until the human approves."""
        def forged(r):
            (r.work / "INTENT.md").write_text("# Another goal\n")
            lock = json.loads((r.work / ".lock.json").read_text())
            lock["hashes"] = KIT.Ctx(str(r.path)).hashes()
            lock["requirements"] = KIT.Ctx(str(r.path)).hashes(requirements_only=True)
            (r.work / ".lock.json").write_text(json.dumps(lock))
        for change, why in (
                (lambda r: (r.work / ".lock.json").write_text("{not json"), "approval record unreadable"),
                (forged, "the approval record isn't the one this Lodestar last wrote"),
                (lambda r: (r.work / ".integrity.json").write_text("{not json"), "(.integrity.json is unreadable)")):
            with self.subTest(why=why):
                r = approved()
                self.green(r)
                change(r)
                self.held(r, why)
                self.assertRegex(r.cli("status").stdout, re.escape(why) + r".*: the human must re-approve \(.*approve\)")
                r.approve()
                self.assertIsNone(write(r, "app.py"))

    def test_the_prompt_says_what_approving_covers(self):
        """With no record to trust, one approved edit approves every file as it stands: the human is told."""
        r = approved_with_test()
        prompt = {"tool_name": "Edit", "tool_input": {"file_path": str(r.work / "INTENT.md")}}
        def asked():
            out = json.loads(r.hook("pre-tool", prompt).stdout)["hookSpecificOutput"]
            self.assertEqual(out["permissionDecision"], "ask")
            return out["permissionDecisionReason"]
        self.assertNotIn("WARNING", asked())
        (r.path / "tests" / "t.py").write_text("weaker\n")
        for change, why in ((lambda: (r.work / ".lock.json").write_text('{"hashes": {}}'), "last wrote (changed outside it"),
                            ((r.work / ".lock.json").unlink, "is missing")):
            change()
            self.assertIn(why, asked())
            self.assertIn("Approving now approves the intent and every protected test as they stand", asked())
        r.hook("post-tool", prompt)
        self.assertEqual(KIT.Ctx(str(r.path)).lock_problems(), [])

    def test_an_approved_edit_voids_the_verdict_when_the_record_was_changed(self):
        """A rewritten record could say the requirements never changed, and keep a verdict written for others."""
        r = approved()
        self.green(r)
        ctx = KIT.Ctx(str(r.path))
        (r.work / "INTENT.md").write_text("# Another goal\n")
        (r.work / ".lock.json").write_text(json.dumps({"hashes": ctx.hashes(), "requirements": ctx.hashes(True)}))
        r.hook("post-tool", r.edit(f"{W}/INTENT.md"))
        self.assertIn("no verdict from the independent evaluator", r.cli("check").stdout)

    def test_an_approved_edit_takes_nothing_over_from_a_changed_record(self):
        """The prompt said that approving covers every file as it stands: the record's other fingerprints, which nobody
        vouches for, are not kept."""
        r = approved_with_test()
        lock = json.loads((r.work / ".lock.json").read_text())
        lock["hashes"]["tests/t.py"] = "0" * 64
        (r.work / ".lock.json").write_text(json.dumps(lock))
        r.hook("post-tool", r.edit(f"{W}/INTENT.md"))
        self.assertEqual(KIT.Ctx(str(r.path)).lock_problems(), [])

    def test_each_state_is_named(self):
        """The problem says which state it is: nothing written, half written, not approved, approved."""
        def problems(r):
            return KIT.Ctx(str(r.path)).lock_problems()
        nothing = ["no intent written for this branch yet"]
        r = Repo()
        self.assertEqual(problems(r), nothing)
        r.write_intent()
        self.assertEqual(problems(r), ["intent not approved by the human yet"])
        for name in ("INTENT.md", "criteria.json"):
            q = Repo()
            q.write_intent()
            (q.work / name).unlink()
            self.assertEqual(problems(q), nothing, name)
        r.approve()
        self.assertEqual(problems(r), [])
        # No manifest at all: an older version's task, or a disk that couldn't take one. The record is taken as it is
        # (design item 13), so changing the record and deleting the manifest isn't noticed: named in limitations.md.
        (r.work / ".integrity.json").unlink()
        self.assertEqual(problems(r), [])

    def test_a_merge_that_brought_a_change_is_named(self):
        r = approved_with_test()
        (r.path / "tests" / "t.py").write_text("another task's version\n")
        with mock.patch.object(KIT.Ctx, "merged_in", return_value=["tests/t.py"]):
            changed, why = KIT.Ctx(str(r.path)).lock_problems()
        self.assertEqual(changed, "changed without approval: tests/t.py")
        self.assertIn("tests/t.py: brought in by a merge", why)

    def test_stop_lets_go_before_any_approval(self):
        r = BRepo()
        r.write_behaviours()
        sid = {"session_id": "s-1"}
        r.hook("post-tool", dict(r.edit(f"{W}/test-map.json", "Write"), **sid))
        self.assertEqual(r.hook("stop", sid).returncode, 0)
        self.assertIn("not approved by the human yet", r.cli("status").stdout)

    def test_a_rewritten_verdict_is_no_verdict(self):
        r = approved()
        r.eval_pass()
        self.assertEqual(r.cli("check").returncode, 0)
        shell(r, f"printf 'VERDICT: PASS\\nforged\\n' | tee {W}/eval.md > /dev/null")
        res = r.cli("check")
        self.assertEqual(res.returncode, 1)
        self.assertIn("not recorded by the intent-evaluator", res.stdout)


class TestShellClose(unittest.TestCase):
    """B10."""

    REFUSED = (
        "python3 intent-mode/intent.py close --yes",
        "python3 -X utf8 intent-mode/intent.py close",
        "python3 -I \"/x/plugins/lodestar/intent-mode/intent.py\" close --yes",
        "python3 -u -W ignore \"/x/my plugins/intent.py\" close",
        "$PY intent-mode/intent.py close",
        "${PY} intent-mode/intent.py close --if-finished",
        "\"$PY\" ~/lodestar/intent-mode/intent.py close",
        "./intent-mode/intent.py close",
        "~/lodestar/intent-mode/intent.py close",
        "ls && ./intent-mode/intent.py close",
        "ls\n\"./intent-mode/intent.py\" close",
        "env INTENT_MODE=on python3 intent-mode/intent.py close",
        "bash -c 'python3 intent-mode/intent.py close --yes'",
        "python3 intent-mode/intent.py -v close",
        "cd /x && python3.11 -u intent-mode/intent.py close",
        "python3 'intent-mode/intent.py' 'close'",
        "python intent-mode/intent.py close",
        "cd intent-mode && python3 intent.py close",
        "python3 -I intent.py close",
        "python3 -X utf8 -u -B -I intent-mode/intent.py close",
        "(./intent-mode/intent.py close)",
        "ls; ./intent-mode/intent.py close",
        "ls || ./intent-mode/intent.py close",
        "yes YES | ./intent-mode/intent.py close",
        "python3  -X  utf8  -u  intent-mode/intent.py  -v  close",
        "python3 \"intent.py\" close",
        "python3 'intent.py' close",
    )
    ALLOWED = (
        "python3 intent-mode/intent.py status",
        "python3 -X utf8 intent-mode/intent.py check",
        "python3 intent-mode/intent.py closed-items",
        "python3 intent-mode/intent.py close-all",
        "python3 intent-mode/intent.py lint && echo close",
        "python3 my-intent.py close",
        "python3 \"tools/my-intent.py\" close",
        "python3 'tools/my-intent.py' close",
        "cat > notes.md <<'EOF'\nintent.py close deletes the working folder\nEOF",
        "git commit -m 'docs: say when to run intent.py close'",
        "gh pr create --title x --body 'After the merge, the human runs intent.py close.'",
        "grep -n 'intent.py close' README.md",
        "grep -n close intent-mode/intent.py",
        "python3 x.py; grep -n 'intent.py close' README.md",
        "git commit -m 'docs: only the human runs ./intent-mode/intent.py close'",
        "python3 -c \"help = 'run x/intent.py close'; print(help)\"",
    )

    def test_close_forms_refused(self):
        r = approved()
        for cmd in self.REFUSED:
            with self.subTest(cmd=cmd):
                self.assertEqual(bash(r, cmd), "deny")
                self.assertIn("/lodestar:close", reason(r, cmd))
                self.assertTrue(last_log(r).endswith("deny bash-close"))

    def test_a_huge_command_stays_fast(self):
        """A quadratic pattern would slow every Bash call; these take milliseconds with a linear one."""
        ctx = mock.Mock()
        for text in ("python3 -a " * 3000, "$A -b " * 4000, "python3 " + "-a b " * 4000, "; a/" * 5000,
                     "sed -a " * 3000, "rm -x " * 4000, "open(a, b " * 3000, "A=1 " * 5000, "mv -f " * 4000,
                     "\n" * 8000, "python3" + " \n" * 8000):
            started = time.monotonic()
            with mock.patch.object(KIT, "decide"):
                KIT.pre_bash(ctx, {"tool_input": {"command": f"cat {W}/.lock.json; {text}"}, "cwd": "/x"})
            self.assertLess(time.monotonic() - started, 1, text[:20])

    def test_other_commands_allowed(self):
        r = approved()
        for cmd in self.ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertIsNone(bash(r, cmd))


class TestKeptCopy(unittest.TestCase):
    """B11: `.approved/` holds the approved text, and only that."""

    def copy(self, r, name="INTENT.md"):
        f = r.work / ".approved" / name
        return f.read_text() if f.exists() else None

    def text(self, r, name="INTENT.md"):
        return (r.work / name).read_text()

    def edited(self, r, name, text):
        """An edit of the source of truth the human approved at the prompt."""
        (r.work / name).write_text(text)
        r.hook("post-tool", r.edit(f"{W}/{name}", "Write"))

    def test_a_first_approval_keeps_both_files(self):
        r = approved()
        self.assertEqual(self.copy(r), self.text(r))
        self.assertEqual(self.copy(r, "criteria.json"), self.text(r, "criteria.json"))

    def test_an_approval_in_a_terminal_keeps_both_files(self):
        """`approve`, as the human runs it after editing the files by hand: a terminal, and no Claude Code around."""
        r = approved()
        (r.work / "INTENT.md").write_text("# Goal\nEdited by hand.\n")
        ctx = KIT.Ctx(str(r.path))
        terminal = mock.Mock(isatty=lambda: True)
        env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
        for answer, kept in (("no", "# Goal\nAdd two numbers.\n"), ("YES", "# Goal\nEdited by hand.\n")):
            with mock.patch.object(KIT.sys, "stdin", terminal), mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch("builtins.input", return_value=answer), mock.patch("builtins.print"):
                if answer == "YES":
                    KIT.run_hook("approve", {}, ctx)
                else:
                    self.assertRaises(SystemExit, KIT.run_hook, "approve", {}, ctx)
            self.assertEqual(self.copy(r), kept)
        self.assertEqual(self.copy(r, "criteria.json"), self.text(r, "criteria.json"))
        self.assertIsNone(write(r, "app.py"))

    def test_the_first_approved_write_keeps_it(self):
        r = BRepo()
        r.write_behaviours()
        self.edited(r, "INTENT.md", self.text(r))
        self.assertEqual(self.copy(r), self.text(r))
        self.assertIsNone(self.copy(r, "criteria.json"))
        self.assertNotIn("not kept", (r.work / ".hooks.log").read_text())   # no criteria.json here: no failure

    def test_an_approved_edit_updates_it(self):
        r = approved()
        self.edited(r, "INTENT.md", "# Goal\nNew, and approved.\n")
        self.assertEqual(self.copy(r), "# Goal\nNew, and approved.\n")

    def test_an_unapproved_change_is_never_copied(self):
        r = approved()
        old = self.text(r)
        (r.work / "INTENT.md").write_text("# Goal\nThe human never saw this.\n")
        self.edited(r, "criteria.json", self.text(r, "criteria.json").replace("\"S\"", "\"M\""))
        self.assertEqual(self.copy(r), old)
        self.assertEqual(self.copy(r, "criteria.json"), self.text(r, "criteria.json"))
        r.hook("session-start", {})
        self.assertEqual(self.copy(r), old)

    def test_an_edit_without_a_prompt_is_never_copied(self):
        r = approved()
        old = self.text(r)
        (r.work / "INTENT.md").write_text("# Goal\nBypassed.\n")
        r.hook("post-tool", dict(r.edit(f"{W}/INTENT.md", "Write"), permission_mode="bypassPermissions"))
        self.assertEqual(self.copy(r), old)

    def test_a_task_approved_before_gets_its_copy_at_session_start(self):
        r = approved()
        for f in (r.work / ".approved").iterdir():
            f.unlink()
        r.hook("session-start", {})
        self.assertEqual(self.copy(r), self.text(r))
        self.assertEqual(self.copy(r, "criteria.json"), self.text(r, "criteria.json"))

    def test_a_record_changed_by_hand_never_replaces_the_copy(self):
        """An unapproved text whose fingerprint someone wrote into the record: the session start keeps the approved
        one."""
        r = approved()
        kept = (r.work / ".approved" / "INTENT.md").read_text()
        (r.work / "INTENT.md").write_text("# Another goal\n")
        ctx = KIT.Ctx(str(r.path))
        (r.work / ".lock.json").write_text(json.dumps({"hashes": ctx.hashes(), "requirements": ctx.hashes(True)}))
        r.hook("session-start", {"source": "compact"})
        self.assertEqual((r.work / ".approved" / "INTENT.md").read_text(), kept)

    def test_no_copy_at_session_start_without_an_approval(self):
        r = BRepo()
        r.write_behaviours()
        r.hook("session-start", {})
        self.assertFalse((r.work / ".approved").exists())
        q = approved()
        for f in (q.work / ".approved").iterdir():
            f.unlink()
        (q.work / "INTENT.md").write_text("# Goal\nChanged since.\n")
        q.hook("session-start", {})
        self.assertIsNone(self.copy(q))
        self.assertEqual(self.copy(q, "criteria.json"), self.text(q, "criteria.json"))

    def test_a_copy_that_cannot_be_written_never_blocks_the_approval(self):
        r = approved()
        for f in (r.work / ".approved").iterdir():
            f.unlink()
        (r.work / ".approved").rmdir()
        (r.work / ".approved").write_text("a file where the folder should be")
        self.edited(r, "INTENT.md", "# Goal\nApproved all the same.\n")
        self.assertIsNone(write(r, "app.py"))
        self.assertEqual(r.hook("session-start", {}).returncode, 0)
        self.assertIn("approved copy of INTENT.md not kept", (r.work / ".hooks.log").read_text())

    def test_claude_never_writes_it(self):
        r = approved()
        for agent in (None, "intent-evaluator"):
            self.assertEqual(write(r, f"{W}/.approved/INTENT.md", agent=agent), "deny")


class TestRestore(unittest.TestCase):
    """B12."""

    def names(self, r):
        return ("INTENT.md",) if isinstance(r, BRepo) else ("INTENT.md", "criteria.json")

    def flows(self):
        b = BRepo()
        b.write_behaviours(); b.approve()
        return (approved(), b)

    def test_a_changed_file_comes_back_and_the_task_is_approved_again(self):
        for r in self.flows():
            for name in self.names(r):
                with self.subTest(flow=type(r).__name__, name=name):
                    f = r.work / name
                    old = f.read_bytes()
                    f.write_text("changed\n")
                    self.assertEqual(write(r, "app.py"), "deny")
                    res = r.cli("restore")
                    self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                    self.assertIn(name, res.stdout)
                    self.assertEqual(f.read_bytes(), old)
                    self.assertEqual((r.work / ".approved" / (name + ".replaced")).read_text(), "changed\n")
                    self.assertIsNone(write(r, "app.py"))

    def test_a_deleted_file_comes_back(self):
        for r in self.flows():
            for name in self.names(r):
                with self.subTest(flow=type(r).__name__, name=name):
                    f = r.work / name
                    old = f.read_bytes()
                    f.unlink()
                    res = r.cli("restore")
                    self.assertEqual(res.returncode, 0)
                    self.assertEqual(res.stdout.splitlines(), [f"✓ {W}/{name}: the approved text is back",
                                                               "Intent: approved"])
                    self.assertTrue(last_log(r).endswith(f"restored {W}/{name}"))
                    self.assertEqual(f.read_bytes(), old)
                    self.assertFalse((r.work / ".approved" / (name + ".replaced")).exists())
                    self.assertIsNone(write(r, "app.py"))

    def test_both_files_in_one_run(self):
        r = approved()
        old = [(r.work / n).read_bytes() for n in self.names(r)]
        for n in self.names(r):
            (r.work / n).write_text("changed\n")
        self.assertEqual(r.cli("restore").returncode, 0)
        self.assertEqual([(r.work / n).read_bytes() for n in self.names(r)], old)

    def test_a_verdict_survives_it(self):
        r = approved()
        r.eval_pass()
        shell(r, f"rm {W}/INTENT.md")
        self.assertEqual(r.cli("restore").returncode, 0)
        self.assertEqual(r.cli("check").returncode, 0)

    def test_the_copy_survives_an_emptied_folder_and_a_session_start(self):
        for r in self.flows():
            with self.subTest(flow=type(r).__name__):
                old = (r.work / "INTENT.md").read_bytes()
                for f in r.work.iterdir():   # what a glob matches: no dot entry
                    if f.is_file() and not f.name.startswith("."):
                        self.assertIsNone(bash(r, f"rm -f {W}/{f.name}"))
                        f.unlink()
                r.hook("session-start", {})
                self.assertEqual(r.cli("restore").returncode, 0)
                self.assertEqual((r.work / "INTENT.md").read_bytes(), old)

    def emptied_other_branch(self):
        """A repository on main, and branch "other"'s folder with its approval, its copy and no task file."""
        r = BRepo()
        r.git("switch", "-q", "-c", "other")
        r.refresh_work()
        r.write_behaviours()
        r.hook("post-tool", r.edit(r.rel_work("INTENT.md"), "Write"))
        self.assertTrue((r.work / ".approved" / "INTENT.md").exists())
        for f in r.work.iterdir():
            if f.is_file() and not f.name.startswith("."):
                f.unlink()
        r.git("switch", "-q", "main")
        return r, r.work

    def test_session_start_keeps_another_branchs_emptied_folder(self):
        r, folder = self.emptied_other_branch()
        r.hook("session-start", {})
        self.assertTrue((folder / ".approved" / "INTENT.md").exists())

    def test_session_start_removes_it_once_the_branch_is_gone(self):
        r, folder = self.emptied_other_branch()
        r.git("branch", "-q", "-D", "other")
        r.hook("session-start", {})
        self.assertFalse(folder.exists())

    def test_session_start_removes_it_without_a_usable_copy(self):
        r, folder = self.emptied_other_branch()
        (folder / ".approved" / "INTENT.md").write_text("not the approved text\n")
        r.hook("session-start", {})
        self.assertFalse(folder.exists())

    def test_nothing_to_restore(self):
        r = approved()
        before = (r.work / ".lock.json").read_bytes()
        res = r.cli("restore")
        self.assertEqual(res.returncode, 0)
        self.assertIn("nothing to restore", res.stdout.lower())
        self.assertEqual((r.work / ".lock.json").read_bytes(), before)
        self.assertFalse(list((r.work / ".approved").glob("*.replaced")))

    def refused(self, r, name="INTENT.md"):
        f = r.work / name
        before = f.read_bytes() if f.exists() else None
        res = r.cli("restore")
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertEqual(f.read_bytes() if f.exists() else None, before)
        self.assertFalse(list(r.work.glob(".approved/*.replaced")))
        return res.stdout

    def test_a_copy_that_is_not_the_approved_text_is_never_used(self):
        r = approved()
        (r.work / "INTENT.md").write_text("changed\n")
        (r.work / ".approved" / "INTENT.md").write_text("forged\n")
        said = self.refused(r)
        self.assertIn(f"✗ {W}/INTENT.md not restored: no usable copy", said)
        self.assertNotIn("Nothing to restore", said)
        (r.work / ".approved" / "INTENT.md").unlink()
        self.refused(r)
        (r.work / ".approved" / "INTENT.md").mkdir()
        self.refused(r)

    def test_no_readable_approval_record(self):
        r = approved()
        (r.work / "INTENT.md").write_text("changed\n")
        (r.work / ".lock.json").write_text("{not json")
        self.assertIn("no readable approval record", self.refused(r))
        (r.work / ".lock.json").unlink()
        self.refused(r)
        self.refused(BRepo())

    def test_one_usable_copy_of_two(self):
        r = approved()
        old = (r.work / "criteria.json").read_bytes()
        for n in self.names(r):
            (r.work / n).write_text("changed\n")
        (r.work / ".approved" / "INTENT.md").unlink()
        self.assertEqual(r.cli("restore").returncode, 1)
        self.assertEqual((r.work / "criteria.json").read_bytes(), old)
        self.assertEqual((r.work / "INTENT.md").read_text(), "changed\n")

    def test_other_protected_files_are_left_alone(self):
        r = approved_with_test()
        (r.path / "tests" / "t.py").write_text("weakened\n")
        res = r.cli("restore")
        self.assertEqual(res.returncode, 0)
        self.assertEqual((r.path / "tests" / "t.py").read_text(), "weakened\n")
        self.assertEqual(write(r, "app.py"), "deny")   # still not approved: git has the test

    def test_a_link_is_replaced_never_followed(self):
        r = approved()
        old = (r.work / "INTENT.md").read_text()
        outside = r.path / "outside.md"
        outside.write_text("mine\n")
        (r.work / "INTENT.md").unlink()
        (r.work / "INTENT.md").symlink_to(outside)
        self.assertEqual(r.cli("restore").returncode, 0)
        self.assertEqual(outside.read_text(), "mine\n")
        self.assertFalse((r.work / "INTENT.md").is_symlink())
        self.assertEqual((r.work / "INTENT.md").read_text(), old)

    def set_aside(self, r):
        return sorted(f.read_text() for f in (r.work / ".approved").glob("*.replaced*"))

    def test_a_text_set_aside_is_never_overwritten(self):
        r = approved()
        for text in ("the human's hand edit\n", "a later slip\n", "another\n", "a later slip\n"):
            (r.work / "INTENT.md").write_text(text)
            self.assertEqual(r.cli("restore").returncode, 0)
        self.assertEqual(self.set_aside(r), ["a later slip\n", "another\n", "the human's hand edit\n"])

    def test_two_restores_at_once(self):
        """The second one read the problem before the first repaired it: it must not set the approved text aside."""
        r = approved()
        (r.work / "INTENT.md").write_text("the human's hand edit\n")
        ctx = KIT.Ctx(str(r.path))
        stale = ctx.restorable(ctx.read_lock())
        self.assertEqual(r.cli("restore").returncode, 0)
        with mock.patch.object(KIT.Ctx, "restorable", return_value=stale), mock.patch("builtins.print"):
            self.assertEqual(KIT.cmd_restore(ctx), 0)
        self.assertEqual(self.set_aside(r), ["the human's hand edit\n"])

    def test_the_replaced_text_is_kept_or_nothing_is_written(self):
        r = approved()
        (r.work / "INTENT.md").write_text("the human's hand edit\n")
        ctx = KIT.Ctx(str(r.path))
        with mock.patch.object(KIT, "set_aside", side_effect=OSError("disk full")), mock.patch("builtins.print"):
            self.assertEqual(KIT.cmd_restore(ctx), 1)
        self.assertEqual((r.work / "INTENT.md").read_text(), "the human's hand edit\n")

    def test_a_linked_copy_folder_is_never_written_through(self):
        r = approved()
        outside = r.path / "outside"
        (r.work / ".approved").rename(outside)
        (r.work / ".approved").symlink_to(outside)
        (outside / "INTENT.md").unlink()
        r.hook("session-start", {})
        self.assertFalse((outside / "INTENT.md").exists())
        (r.work / "criteria.json").write_text("changed\n")
        self.assertEqual(r.cli("restore").returncode, 1)
        self.assertEqual((r.work / "criteria.json").read_text(), "changed\n")
        self.assertEqual([f.name for f in outside.iterdir()], ["criteria.json"])

    def test_a_flow_line_added_without_approval(self):
        """The flow conflict it causes hides the changed file: restore still repairs it, and is still named."""
        r = approved()
        (r.work / "INTENT.md").write_text("Flow: behaviours\n" + (r.work / "INTENT.md").read_text())
        self.assertRegex(r.cli("status").stdout, RESTORE)
        self.assertEqual(r.cli("restore").returncode, 0)
        self.assertIsNone(write(r, "app.py"))

    def test_a_record_from_an_older_version_still_as_approved(self):
        """Such a record fingerprints criteria.json without its status: nothing changed, so nothing to restore."""
        r = approved()
        lock = json.loads((r.work / ".lock.json").read_text())
        lock["hashes"] = lock.pop("requirements")
        (r.work / ".lock.json").write_text(json.dumps(lock))
        (r.work / ".integrity.json").unlink()   # an older kit kept no manifest
        res = r.cli("restore")
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertIn("nothing to restore", res.stdout.lower())

    def test_what_stays_unapproved_is_said(self):
        r = BRepo()
        r.write_behaviours(); r.approve()
        (r.work / "criteria.json").write_text("{}")   # a stray file: nothing approved to bring back
        res = r.cli("restore")
        self.assertEqual(res.returncode, 0)
        self.assertIn("flow conflict", res.stdout)


class TestRestoreIsPointedTo(unittest.TestCase):
    """B13."""

    LINE = "is in .approved/"

    def everywhere(self, r):
        """What Claude reads while the intent isn't approved: the Stop reason, check, status, the code gate."""
        res = r.hook("pre-tool", r.edit("app.py", "Write"))
        return (r.hook("stop").stderr, r.cli("check").stdout, r.cli("status").stdout,
                json.loads(res.stdout)["hookSpecificOutput"]["permissionDecisionReason"])

    def test_named_with_a_usable_copy(self):
        r = approved()
        (r.work / "INTENT.md").write_text("changed\n")
        for text in self.everywhere(r):
            self.assertIn(f"changed without approval: {W}/INTENT.md", text)
            self.assertIn(f"the approved text of INTENT.md {self.LINE}", text)
            self.assertRegex(text, RESTORE)
            self.assertIn("If the human made this change, don't restore: it is theirs to approve", text)

    def test_named_when_a_behaviour_flow_intent_is_deleted(self):
        r = BRepo()
        r.write_behaviours(); r.approve()
        (r.work / "INTENT.md").unlink()
        for text in self.everywhere(r):
            self.assertRegex(text, RESTORE)

    def test_named_when_the_criteria_are_deleted(self):
        r = approved()
        (r.work / "criteria.json").unlink()
        for text in self.everywhere(r):
            self.assertRegex(text, RESTORE)

    def test_absent_before_any_approval(self):
        r = BRepo()
        self.assertNotRegex(r.cli("status").stdout, RESTORE)
        r.write_behaviours()
        self.assertNotRegex(r.cli("status").stdout, RESTORE)

    def test_absent_without_one(self):
        r = approved()
        (r.work / "INTENT.md").write_text("changed\n")
        (r.work / ".approved" / "INTENT.md").write_text("not the approved text\n")
        for text in self.everywhere(r):
            self.assertIn("changed without approval", text)
            self.assertNotRegex(text, RESTORE)

    def test_absent_for_another_file_or_while_approved(self):
        r = approved_with_test()
        self.assertNotRegex(r.cli("status").stdout, RESTORE)
        (r.path / "tests" / "t.py").write_text("weakened\n")
        text = r.cli("status").stdout
        self.assertIn("changed without approval: tests/t.py", text)
        self.assertNotRegex(text, RESTORE)

    def test_never_a_crash(self):
        r = approved()
        (r.work / "INTENT.md").write_text("changed\n")
        ctx = KIT.Ctx(str(r.path))
        with mock.patch.object(KIT.Ctx, "approved_copy", side_effect=OSError("disk")):
            self.assertEqual(ctx.lock_problems(), [f"changed without approval: {W}/INTENT.md"])


def approved_with_test():
    """An approved task with a protected acceptance test."""
    r = Repo()
    (r.path / "tests").mkdir()
    (r.path / "tests" / "t.py").write_text("strict\n")
    r.write_intent(protected=["tests/t.py"]); r.approve()
    return r


if __name__ == "__main__":
    unittest.main()
