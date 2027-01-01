"""`intent.py approve`, the human's own approval in a terminal: it names the branch and the folder (B1), refuses where
nothing can be approved (B2), never says "Approved" when the intent isn't (B3), names the other checkouts that wait
(B4), and stays the human's alone (B6); the messages that name it give a command that works from any folder (B5).
`approve` runs as the human runs it: a real terminal (a pty) and no CLAUDECODE, in throwaway repositories.
Run: python3 -m unittest -v tests.test_approve"""
import json, os, pty, re, shutil, subprocess, sys, tempfile, unittest, warnings
from pathlib import Path
warnings.simplefilter("ignore", ResourceWarning)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_behaviour_flow import GIT_ID, intent_text   # noqa: E402
from test_guards import KIT   # noqa: E402
from test_intent import ROOT, SCRIPT, run   # noqa: E402

QUESTION = "Type YES"


def in_terminal(command, cwd, answer="YES", env=None):
    """Runs a command with a terminal as its stdin, `answer` typed in it, and no Claude Code around."""
    e = {k: v for k, v in os.environ.items() if k not in ("INTENT_MODE", "CLAUDE_PROJECT_DIR", "CLAUDECODE")}
    e.update(env or {})
    human, terminal = pty.openpty()
    try:
        os.write(human, (answer + "\n").encode())
        return subprocess.run(command, cwd=str(cwd), stdin=terminal, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, env=e, timeout=60)
    finally:
        os.close(human)
        os.close(terminal)


def approve(cwd, answer="YES", env=None):
    return in_terminal([sys.executable, str(SCRIPT), "approve"], cwd, answer, env)


def last_line(res):
    return res.stdout.rstrip().splitlines()[-1]


class Checkout:
    """One checkout, on its own branch, with its working folder where Lodestar looks for it."""
    def __init__(self, path, branch):
        self.path, self.branch = path, branch
        self.work = path / ".claude" / "work" / KIT.folder_name(branch)

    def write(self, text=None, criteria=None):
        self.work.mkdir(parents=True, exist_ok=True)
        (self.work / "INTENT.md").write_text(intent_text() if text is None else text)
        if criteria is not None:
            (self.work / "criteria.json").write_text(criteria)
        return self

    def state(self):
        out = run([sys.executable, str(SCRIPT), "status"], self.path).stdout
        return out.split("Intent: ", 1)[1].splitlines()[0]

    def records(self):
        """What an approval would leave in the working folder."""
        return [n for n in (".lock.json", ".approved", ".integrity.json") if (self.work / n).exists()]

    def refusal(self, payload, env=None):
        """The decision of the pre-tool hook, and its reason."""
        data = json.dumps(dict({"cwd": str(self.path)}, **payload))
        res = run([sys.executable, str(SCRIPT), "pre-tool"], self.path, data, env)
        out = json.loads(res.stdout)["hookSpecificOutput"]
        return out["permissionDecision"], out["permissionDecisionReason"]


class ApproveCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.main = Checkout(self.base / "project", "main")
        self.main.path.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("commit", "-q", "--allow-empty", "-m", "init")

    def git(self, *args, cwd=None):
        res = run(["git", *GIT_ID, *args], cwd or self.main.path)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout

    def worktree(self, name, branch):
        path = self.base / name
        self.git("worktree", "add", "-q", "-b", branch, str(path))
        return Checkout(path, branch)

    def assertNames(self, text, checkout):
        self.assertRegex(text, r"[Bb]ranch:? " + re.escape(checkout.branch) + r"(?![\w/-])")
        self.assertIn(str(checkout.work), text)


class TestWhatIsApproved(ApproveCase):
    def test_the_branch_and_folder_come_before_the_question_and_last(self):
        """B1"""
        feature = self.worktree("tree", "feat/x").write()
        res = approve(feature.path)
        self.assertEqual(res.returncode, 0, res.stdout)
        before, asked, _ = res.stdout.partition(QUESTION)
        self.assertTrue(asked, res.stdout)
        self.assertNames(before, feature)
        self.assertIn("NOT approved", before)
        self.assertRegex(last_line(res), r"\bApproved\b")
        self.assertNames(last_line(res), feature)
        self.assertEqual(feature.state(), "approved")

    def test_from_a_subfolder_it_names_the_same_folder(self):
        """B1"""
        self.main.write()
        (self.main.path / "src").mkdir()
        res = approve(self.main.path / "src")
        self.assertNames(last_line(res), self.main)
        self.assertEqual(self.main.state(), "approved")

    def test_anything_but_yes_approves_nothing(self):
        """B1"""
        self.main.write()
        for answer in ("no", "yes", "y", "Y", "", "YE", "YESS", "YES please"):
            with self.subTest(answer):
                res = approve(self.main.path, answer)
                self.assertNames(res.stdout.partition(QUESTION)[0], self.main)
                self.assertNotIn("Approved", res.stdout)
                self.assertEqual(res.returncode, 1)
                self.assertEqual(self.main.records(), [])


class TestNothingToApprove(ApproveCase):
    def assertRefused(self, checkout, *why):
        res = approve(checkout.path)
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertNames(res.stdout, checkout)
        for text in ("Nothing to approve",) + why:
            self.assertIn(text, res.stdout)
        for text in (QUESTION, "Approved", "Traceback"):
            self.assertNotIn(text, res.stdout)
        self.assertEqual(checkout.records(), [])

    def test_no_intent(self):
        """B2: with no working folder at all, and with an empty one."""
        self.assertRefused(self.main, "no intent")
        self.assertFalse(self.main.work.exists())
        self.main.work.mkdir(parents=True)
        self.assertRefused(self.main, "no intent")

    def test_an_intent_with_no_flow_and_no_criteria(self):
        """B2"""
        self.assertRefused(self.main.write("# Goal\nAdd two numbers.\n"), "Flow: behaviours", "criteria.json")

    def test_a_criteria_flow_with_a_file_missing(self):
        """B2"""
        self.assertRefused(self.main.write("Flow: criteria\n\n# Goal\nAdd.\n"), "criteria.json is missing")
        (self.main.work / "INTENT.md").unlink()
        (self.main.work / "criteria.json").write_text("{}")
        self.assertRefused(self.main, "INTENT.md is missing")

    def test_both_flows_at_once(self):
        """B2"""
        self.assertRefused(self.main.write(criteria="{}"), "criteria.json exists", "keep one flow")

    def test_a_deleted_intent_keeps_its_record(self):
        """B2: nothing is recorded, so the earlier approval still tells what was deleted."""
        self.main.write()
        approve(self.main.path)
        (self.main.work / "INTENT.md").unlink()
        record = (self.main.work / ".lock.json").read_bytes()
        res = approve(self.main.path)
        self.assertIn("Nothing to approve", res.stdout)
        self.assertEqual(res.returncode, 1)
        self.assertEqual((self.main.work / ".lock.json").read_bytes(), record)


class TestApprovedOnlyWhenTrue(ApproveCase):
    def assertNotApproved(self, why, res=None):
        res = res or approve(self.main.path)
        self.assertIn(QUESTION, res.stdout)
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertRegex(last_line(res), r"\bNOT approved\b.*" + why)
        self.assertNames(last_line(res), self.main)
        self.assertNotRegex(res.stdout, r"\bApproved\b")
        self.assertNotEqual(self.main.state(), "approved")

    def test_a_record_that_does_not_count(self):
        """B3: the manifest that vouches for the record can't be written."""
        self.main.write()
        (self.main.work / ".integrity.json").mkdir()
        self.assertNotApproved(r"\.integrity\.json is unreadable")

    def test_a_record_that_cannot_be_written(self):
        """B3: a folder stands in the record's place."""
        self.main.write()
        (self.main.work / ".lock.json").mkdir()
        self.assertNotApproved(r"\.lock\.json")


    def test_an_intent_changed_while_the_question_waits(self):
        """B3: the intent, not only its record, is looked at again after YES."""
        self.main.write()
        env = {k: v for k, v in os.environ.items() if k not in ("INTENT_MODE", "CLAUDECODE")}
        human, terminal = pty.openpty()
        try:
            asking = subprocess.Popen([sys.executable, "-u", str(SCRIPT), "approve"], cwd=str(self.main.path), env=env,
                                      stdin=terminal, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      bufsize=0)   # nothing read ahead: communicate() would lose it
            shown = b""
            while QUESTION.encode() not in shown:
                byte = asking.stdout.read(1)
                self.assertTrue(byte, shown)   # it ended without asking
                shown += byte
            (self.main.work / "criteria.json").write_text("{}")
            os.write(human, b"YES\n")
            rest, _ = asking.communicate(timeout=60)
        finally:
            os.close(human)
            os.close(terminal)
        self.assertNotApproved("flow conflict", subprocess.CompletedProcess(
            asking.args, asking.returncode, (shown + rest).decode()))


class TestOtherCheckouts(ApproveCase):
    def assertWaits(self, res, checkout):
        """The output names this checkout as waiting, once, with a command that approves it from another folder."""
        lines = [x for x in res.stdout.splitlines() if f"waiting for approval, branch {checkout.branch}:" in x]
        self.assertEqual(len(lines), 1, res.stdout)
        self.assertNotEqual(checkout.state(), "approved")
        ran = in_terminal(["/bin/sh", "-c", re.search(r"`(.+)`", lines[0])[1]], self.base)
        self.assertNames(last_line(ran), checkout)
        self.assertEqual(checkout.state(), "approved")

    def test_a_waiting_checkout_is_named_with_its_command(self):
        """B4: seen from a checkout with no intent, then from one that has its own; only that one is approved."""
        feature = self.worktree("my tree", "feat/x").write()
        for here in (False, True):
            with self.subTest(intent_here=here):
                if here:
                    self.main.write()
                out = approve(self.main.path).stdout
                line = next(x for x in out.splitlines() if "feat/x" in x)
                self.assertIn("waiting for approval", line)
                self.assertNotEqual(feature.state(), "approved")
                command = re.search(r"`(.+)`", line)[1]
                res = in_terminal(["/bin/sh", "-c", command], self.base, answer="no")   # it reaches that checkout
                self.assertNames(res.stdout.partition(QUESTION)[0], feature)
        self.assertLess(out.index("feat/x"), out.index(QUESTION))
        self.assertEqual(self.main.state(), "approved")
        self.assertNames(last_line(in_terminal(["/bin/sh", "-c", command], self.base)), feature)
        self.assertEqual(feature.state(), "approved")

    def test_the_main_checkout_is_named_from_a_worktree(self):
        """B4: the other way round."""
        tree = self.worktree("tree", "feat/x")
        self.main.write()
        self.assertWaits(approve(tree.path), self.main)

    def test_a_bare_repository_does_not_stop_it(self):
        """B4: `git worktree list` names the bare repository itself, which has no checkout to approve."""
        bare = self.base / "bare.git"
        self.git("clone", "-q", "--bare", str(self.main.path), str(bare))
        here, other = (Checkout(self.base / n, f"feat/{n}") for n in ("here", "other"))
        for c in (here, other):
            self.git("worktree", "add", "-q", "-b", c.branch, str(c.path), cwd=bare)
            c.write()
        self.assertIn("(bare)", self.git("worktree", "list", cwd=here.path))
        res = approve(here.path)
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertEqual(res.stdout.count("waiting for approval"), 1, res.stdout)
        self.assertNotIn("bare.git", res.stdout)
        self.assertWaits(res, other)

    def test_an_intent_changed_since_its_approval_waits_too(self):
        """B4"""
        feature = self.worktree("tree", "feat/x").write()
        approve(feature.path)
        self.assertEqual(feature.state(), "approved")
        feature.write(intent_text() + "\n## Goal\nMore.\n")
        self.assertWaits(approve(self.main.path), feature)

    def test_checkouts_with_nothing_waiting_are_not_named(self):
        """B4: approved, without an intent, with one that can't take effect, turned off, deleted, or on another
        branch than the intent's."""
        done = self.worktree("done", "feat/done").write()
        approve(done.path)
        self.worktree("empty", "feat/empty")
        self.worktree("broken", "feat/broken").write("# Goal\nx\n")
        off = self.worktree("off", "feat/off").write()
        (off.path / ".claude" / "work" / "OFF").touch()
        shutil.rmtree(self.worktree("gone", "feat/gone").write().path)
        moved = self.worktree("moved", "feat/left").write()
        self.git("checkout", "-q", "-b", "feat/now", cwd=moved.path)
        res = approve(self.main.write().path)
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertNotIn("feat/", res.stdout)
        self.assertNotIn("waiting for approval", res.stdout)

    def test_a_folder_that_lost_its_git_link_is_not_taken_for_a_checkout(self):
        """B4: git then answers for the checkout around it, which would be named twice or for the wrong folder."""
        outer = self.worktree("outer", "feat/outer").write()
        inner = outer.path / "inner"
        self.git("worktree", "add", "-q", "-b", "feat/inner", str(inner))
        (inner / ".git").unlink()
        out = approve(self.main.write().path).stdout
        self.assertEqual(out.count("feat/outer"), 1, out)
        self.assertNotIn("inner", out)


class TestTheCommandInMessages(ApproveCase):
    COMMAND = r"cd (?:~/)?\S.*? && python3 .*?intent\.py\"? approve"

    def setUp(self):
        super().setUp()
        self.home = self.base / "my home"
        self.home.mkdir()
        self.tree = self.worktree("my home/it's a tree", "feat/x").write()
        self.env = {"HOME": str(self.home)}

    def status(self, script=SCRIPT):
        return run([sys.executable, str(script), "status"], self.tree.path, env=self.env).stdout

    def assertCommandWorks(self, message):
        """The command in the message approves this checkout when it is run from another folder."""
        found = re.search(self.COMMAND, message)
        self.assertTrue(found, message)
        res = in_terminal(["/bin/sh", "-c", found[0]], self.base, env=self.env)
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertNames(last_line(res), self.tree)
        self.assertEqual(self.tree.state(), "approved")
        return found[0]

    def test_the_approval_records_problems(self):
        """B5: missing, unreadable, changed outside Lodestar, and one that can't be confirmed."""
        lock, manifest = self.tree.work / ".lock.json", self.tree.work / ".integrity.json"
        broken = {"record is missing": lock.unlink, "record unreadable": lambda: lock.write_text("{garbage"),
                  "isn't the one": lambda: lock.write_text(lock.read_text() + "\n"),
                  "can't be confirmed": lambda: manifest.write_text("{garbage")}
        approve(self.tree.path)
        for why, break_it in broken.items():
            with self.subTest(why):
                break_it()
                message = self.status()
                self.assertIn(why, message)
                self.assertCommandWorks(message)

    def test_a_file_brought_in_by_a_merge(self):
        """B5"""
        path = self.tree.path / "tests" / "t.py"
        path.parent.mkdir()
        path.write_text("assert True\n")
        self.git("add", "tests/t.py", cwd=self.tree.path)
        self.git("commit", "-q", "-m", "test", cwd=self.tree.path)
        self.tree.write("# Goal\nAdd.\n", json.dumps({
            "size": "S", "status": "active", "criteria": [{"id": "C1", "text": "x", "verify": "true"}],
            "protected_tests": ["tests/t.py"]}))
        approve(self.tree.path)
        self.git("checkout", "-q", "-b", "other", cwd=self.tree.path)
        path.write_text("assert 1\n")
        self.git("commit", "-q", "-am", "theirs", cwd=self.tree.path)
        self.git("checkout", "-q", "feat/x", cwd=self.tree.path)
        self.git("merge", "-q", "other", cwd=self.tree.path)
        message = self.status()
        self.assertIn("brought in by a merge", message)
        self.assertCommandWorks(message)

    def test_a_mode_without_prompts(self):
        """B5"""
        decision, reason = self.tree.refusal({
            "tool_name": "Write", "permission_mode": "bypassPermissions",
            "tool_input": {"file_path": str(self.tree.work / "INTENT.md"), "content": "x"}}, self.env)
        self.assertEqual(decision, "deny")
        self.assertCommandWorks(reason)

    def test_the_shell_guards_refusal(self):
        """B5"""
        decision, reason = self.tree.refusal(
            {"tool_name": "Bash", "tool_input": {"command": "python3 x/intent.py approve"}}, self.env)
        self.assertEqual(decision, "deny")
        self.assertCommandWorks(reason)

    def test_paths_under_home_are_written_from_it(self):
        """B5: the checkout is written from ~, and a script whose own path has a space runs too.
        B6: that form of the command is refused to Claude as well."""
        for folder in ("kit", "my kit"):
            with self.subTest(folder):
                script = self.home / folder / "intent-mode" / "intent.py"
                shutil.copytree(ROOT / "intent-mode", script.parent, ignore=shutil.ignore_patterns("__pycache__"))
                (self.tree.work / ".lock.json").write_text("{garbage")
                command = self.assertCommandWorks(self.status(script))
                self.assertTrue(command.startswith("cd ~/"), command)
                self.assertIn(str(script.relative_to(self.home)), command)
                decision, _ = self.tree.refusal({"tool_name": "Bash", "tool_input": {"command": command}})
                self.assertEqual(decision, "deny")


class TestStillTheHumansAlone(ApproveCase):
    def test_refused_without_a_terminal_and_from_claude_code(self):
        """B6"""
        self.main.write()
        env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
        piped = subprocess.run([sys.executable, str(SCRIPT), "approve"], cwd=self.main.path, input="YES\n", env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for res in (piped, approve(self.main.path, env={"CLAUDECODE": "1"})):
            self.assertEqual(res.returncode, 1)
            self.assertTrue(res.stdout.startswith("REFUSED: manual approval must be done by a human"), res.stdout)
            self.assertEqual(self.main.records(), [])
        self.assertNotEqual(self.main.state(), "approved")

    def test_the_guard_refuses_the_new_form(self):
        """B6"""
        self.main.write()
        for command in ("cd ~/x && python3 ~/k/intent.py approve", "cd ~/'my x' && python3 \"/my k/intent.py\" approve"):
            with self.subTest(command):
                decision, reason = self.main.refusal({"tool_name": "Bash", "tool_input": {"command": command}})
                self.assertEqual(decision, "deny")
                self.assertIn("the human's job", reason)


if __name__ == "__main__":
    unittest.main()
