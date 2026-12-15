"""Clean closing: where a backlog tag goes, no working folder without a task, stale folders removed at session
start, close refusing uncommitted work and saying how to remove the branch. Run: python3 -m unittest -v tests.test_closing"""
import hashlib, json, re, shutil, sys, unittest
from pathlib import Path
from tests.test_intent import ROOT, SCRIPT, Repo, run

GIT_ID = ["-c", "user.email=t@example.com", "-c", "user.name=t"]


def git(r, *args, cwd=None):
    res = run(["git", *GIT_ID, *args], cwd or r.path)
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


def commit_all(r, msg="work", cwd=None):
    git(r, "add", "-A", cwd=cwd)   # the working folder is git-ignored once a hook has run
    git(r, "commit", "-q", "--allow-empty", "-m", msg, cwd=cwd)


def folder_name(branch):
    """The same mapping as Ctx: a sanitised name gets a hash suffix."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", branch)
    return name + "-" + hashlib.sha1(branch.encode()).hexdigest()[:6] if name != branch else name


def hook(path, sub, payload=None):
    data = dict({"cwd": str(path)}, **(payload or {}))
    return run([sys.executable, str(SCRIPT), sub], path, json.dumps(data))


def task(path, name, status="active", verify="true", approve=True, evaluate=False):
    """Writes a task in .claude/work/<name>/ of the checkout at `path` (approved through the hook, as the human
    would), optionally with a sealed evaluator PASS. HEAD must be on that folder's branch for the hooks to see it."""
    work = path / ".claude" / "work" / name
    work.mkdir(parents=True, exist_ok=True)
    (work / "INTENT.md").write_text("# Goal\nAdd two numbers.\n")
    (work / "criteria.json").write_text(json.dumps({
        "size": "S", "status": status,
        "criteria": [{"id": "C1", "text": "add(2,3)==5", "verify": verify}], "protected_tests": []}))
    if approve:
        hook(path, "post-tool", {"tool_name": "Edit", "tool_input": {"file_path": str(work / "INTENT.md")}})
    if evaluate:
        (work / "eval.md").write_text("VERDICT: PASS\n")
        hook(path, "post-tool", {"tool_name": "Write", "tool_input": {"file_path": str(work / "eval.md")},
                                 "agent_type": "intent-evaluator"})
    return work


def close(path, *args):
    res = run([sys.executable, str(SCRIPT), "close", "--yes", *args], path)
    return res, res.stdout + res.stderr


class TestTagLocation(unittest.TestCase):
    EXAMPLE = re.compile(r"`- [^`\n]*\[(kept: [^\]]+|dropped|done)\]`")

    def test_finish_command_says_the_tag_goes_at_the_end_of_the_line(self):
        text = (ROOT / "commands" / "finish.md").read_text()
        self.assertIn("at the end of", text)
        self.assertRegex(text, self.EXAMPLE)

    def test_method_text_says_the_tag_ends_the_line(self):
        method = (ROOT / "intent-mode" / "METHOD.md").read_text()
        closing = method[method.index("## Closing"):]
        self.assertRegex(closing, r"end[s]? (its|the item's|each item's) top-level line")

    def test_close_refusal_says_where_the_tag_goes_with_an_example(self):
        r = Repo()
        task(r.path, "main", evaluate=True)
        (r.work / "BACKLOG.md").write_text("- [kept: ROADMAP.md] an idea tagged at the start\n")
        res, out = close(r.path)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("at the end of", out)
        self.assertRegex(out, self.EXAMPLE)
        self.assertTrue(r.work.exists())


class TestNoFolderWithoutTask(unittest.TestCase):
    def fire_every_hook(self, r):
        sid = {"session_id": "s1"}
        hook(r.path, "session-start", dict(sid, source="startup"))
        hook(r.path, "prompt", dict(sid, prompt="hello"))
        code = {"tool_name": "Edit", "tool_input": {"file_path": str(r.path / "a.py")}}
        hook(r.path, "pre-tool", dict(sid, **code))
        (r.path / "a.py").write_text("x = 1\n")
        hook(r.path, "post-tool", dict(sid, **code))
        hook(r.path, "post-tool", dict(sid, tool_name="Bash", tool_input={"command": "ls"}))
        (r.path / "b.py").write_text("y = 1\n")
        hook(r.path, "post-tool", dict(sid, tool_name="Bash", tool_input={"command": "echo y > b.py"}))
        hook(r.path, "stop", sid)

    def test_hooks_create_no_working_folder_in_a_repository_without_a_task(self):
        r = Repo()
        self.fire_every_hook(r)
        self.assertFalse(r.work.exists(), sorted(p.name for p in r.work.rglob("*")) if r.work.exists() else "")
        self.assertIn(".claude/work/", (r.path / ".git" / "info" / "exclude").read_text().split())

    def test_hooks_create_no_working_folder_after_close(self):
        r = Repo()
        task(r.path, "main", evaluate=True)
        res, out = close(r.path)
        self.assertEqual(res.returncode, 0, out)
        self.assertFalse(r.work.exists())
        self.fire_every_hook(r)
        self.assertFalse(r.work.exists())
        self.assertFalse((r.path / ".claude").exists())

    def test_a_session_that_changed_code_is_still_held(self):
        r = Repo()
        task(r.path, "main", verify="false")
        code = {"session_id": "s1", "tool_name": "Edit", "tool_input": {"file_path": str(r.path / "a.py")}}
        (r.path / "a.py").write_text("x = 1\n")
        hook(r.path, "post-tool", code)
        self.assertTrue((r.work / ".sessions").is_dir())
        self.assertEqual(hook(r.path, "stop", {"session_id": "s1"}).returncode, 2)
        self.assertEqual(hook(r.path, "stop", {"session_id": "s1"}).returncode, 2)   # stays held


class TestStaleFolders(unittest.TestCase):
    def gone(self, r, branch, status="done", backlog=None, question=None, criteria=None, approve=True):
        """A folder left by a branch that was deleted since."""
        git(r, "checkout", "-q", "-b", branch)
        work = task(r.path, folder_name(branch), status=status, approve=approve)
        if backlog is not None:
            (work / "BACKLOG.md").write_text(backlog)
        if question is not None:
            (work / "needs-human").write_text(question)
        if criteria is not None:
            (work / "criteria.json").write_text(criteria)
        git(r, "checkout", "-q", "main")
        git(r, "branch", "-q", "-D", branch)
        return work

    def test_session_start_cleans_up_and_keeps_what_could_be_lost(self):
        r = Repo()
        base = r.path / ".claude" / "work"
        removed = {
            "done": self.gone(r, "old-done"),
            "sanitised": self.gone(r, "feat/gone"),
            "settled": self.gone(r, "old-settled", backlog="- an idea [kept: ROADMAP.md]\n"),
        }
        kept = {
            "open": self.gone(r, "old-open", status="active"),
            "backlog": self.gone(r, "old-backlog", backlog="- an idea with no decision\n"),
            "question": self.gone(r, "old-question", question="Which option?\n"),
            "unreadable": self.gone(r, "old-broken", criteria="{not json"),
        }
        notask = base / "old-notask"
        notask.mkdir(parents=True)
        (notask / ".hooks.log").write_text("x\n")
        removed["notask"] = notask
        # Existing branches: a task (done, so only the branch check keeps it) is never touched...
        for branch in ("live", "feat/x"):
            git(r, "branch", branch)
            git(r, "checkout", "-q", branch)
            kept[branch] = task(r.path, folder_name(branch), status="done")
            git(r, "checkout", "-q", "main")
        # ...but a folder holding only the kit's own state, of any branch, is removed.
        git(r, "branch", "live2")
        for name in ("live2", "main"):
            (base / name / ".sessions").mkdir(parents=True)
            (base / name / ".hooks.log").write_text("x\n")
            (base / name / ".tree-last").write_text("x\n")
            removed["kit-only " + name] = base / name
        (base / "notes.txt").write_text("not a folder\n")
        outside = r.path.parent / (r.path.name + "-outside")
        outside.mkdir()
        self.addCleanup(shutil.rmtree, str(outside), True)
        (outside / "keep.txt").write_text("x\n")
        (base / "linked").symlink_to(outside, target_is_directory=True)

        out = hook(r.path, "session-start", {"source": "startup"}).stdout
        for why, folder in removed.items():
            self.assertFalse(folder.exists(), why)
        for why, folder in kept.items():
            self.assertTrue(folder.exists(), why)
            self.assertTrue((folder / "INTENT.md").exists(), why)
        self.assertTrue((base / "notes.txt").exists())
        self.assertTrue((base / "linked").is_symlink())
        self.assertTrue((outside / "keep.txt").exists())
        for name in ("old-done", folder_name("feat/gone"), "old-settled", "old-notask"):
            self.assertIn(name, out)
        for name in ("old-open", "old-backlog", "old-question", "old-broken"):
            line = next((l for l in out.splitlines() if name in l), "")
            self.assertTrue(line, name)
            self.assertRegex(line.lower(), r"kept|keep", name)
        self.assertRegex(out, r"old-backlog[^\n]*(backlog|BACKLOG)")
        self.assertRegex(out, r"old-question[^\n]*(question|needs-human)")
        self.assertNotIn(".claude/work/live/", out)   # an existing branch's task: not even named
        self.assertNotIn(folder_name("feat/x"), out)


class TestUncommitted(unittest.TestCase):
    def test_close_refuses_untracked_and_modified_files_before_the_checks(self):
        r = Repo()
        (r.path / "tracked.py").write_text("a = 1\n")
        commit_all(r)
        task(r.path, "main", evaluate=True)
        (r.path / "tracked.py").write_text("a = 2\n")
        (r.path / "new_file.py").write_text("b = 1\n")
        res, out = close(r.path)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("new_file.py", out)
        self.assertIn("tracked.py", out)
        self.assertIn("--force", out)
        self.assertNotIn("Running the checks", out)
        self.assertTrue(r.work.exists())

    def test_force_closes_anyway(self):
        r = Repo()
        task(r.path, "main", evaluate=True)
        (r.path / "new_file.py").write_text("b = 1\n")
        res, out = close(r.path, "--force")
        self.assertEqual(res.returncode, 0, out)
        self.assertFalse(r.work.exists())

    def test_a_committed_tree_closes(self):
        r = Repo()
        (r.path / "new_file.py").write_text("b = 1\n")
        task(r.path, "main", evaluate=True)
        commit_all(r)
        res, out = close(r.path)
        self.assertEqual(res.returncode, 0, out)
        self.assertFalse(r.work.exists())


class TestBranchAdvice(unittest.TestCase):
    def branch_with_work(self, r, merge=None):
        git(r, "checkout", "-q", "-b", "task")
        (r.path / "f.py").write_text("x = 1\n")
        commit_all(r, "task work")
        if merge == "merge":
            git(r, "checkout", "-q", "main")
            git(r, "merge", "-q", "--no-ff", "-m", "merge task", "task")
            git(r, "checkout", "-q", "task")
        elif merge == "squash":
            git(r, "checkout", "-q", "main")
            git(r, "merge", "-q", "--squash", "task")
            commit_all(r, "squashed task")
            git(r, "checkout", "-q", "task")
        task(r.path, "task", evaluate=True)

    def assert_no_git_change(self, r, head, cwd=None):
        self.assertEqual(git(r, "rev-parse", "--abbrev-ref", "HEAD", cwd=cwd), "task")
        self.assertEqual(git(r, "rev-parse", "task", cwd=cwd), head)

    def test_merged_branch_gets_the_commands_and_nothing_is_changed(self):
        r = Repo()
        self.branch_with_work(r, "merge")
        head = git(r, "rev-parse", "task")
        res, out = close(r.path)
        self.assertEqual(res.returncode, 0, out)
        self.assertIn("git switch main", out)
        self.assertIn("git branch -d task", out)
        self.assertNotRegex(out, r"not merged")
        self.assert_no_git_change(r, head)

    def test_unmerged_branch_gets_a_warning_and_the_commands_for_later(self):
        r = Repo()
        self.branch_with_work(r)
        head = git(r, "rev-parse", "task")
        res, out = close(r.path)
        self.assertEqual(res.returncode, 0, out)
        self.assertRegex(out, r"not merged into .?main")
        self.assertIn("git branch -d task", out)
        self.assert_no_git_change(r, head)

    def test_squash_merged_branch_needs_capital_d(self):
        version = tuple(int(x) for x in re.findall(r"\d+", run(["git", "--version"], ROOT).stdout)[:2])
        if version < (2, 38):
            self.skipTest("git merge-tree --write-tree needs git 2.38")
        r = Repo()
        self.branch_with_work(r, "squash")
        res, out = close(r.path)
        self.assertEqual(res.returncode, 0, out)
        self.assertIn("git branch -D task", out)
        self.assertNotRegex(out, r"not merged")

    def test_linked_worktree_gets_worktree_remove(self):
        r = Repo()
        wt = r.path.parent / (r.path.name + "-wt")
        git(r, "worktree", "add", "-q", "-b", "task", str(wt))
        self.addCleanup(shutil.rmtree, str(wt), True)
        (wt / "f.py").write_text("x = 1\n")
        commit_all(r, "task work", cwd=wt)
        git(r, "merge", "-q", "--no-ff", "-m", "merge task", "task")
        task(wt, "task", evaluate=True)
        head = git(r, "rev-parse", "task")
        res, out = close(wt)
        self.assertEqual(res.returncode, 0, out)
        self.assertIn("git worktree remove", out)
        self.assertIn("git branch -d task", out)
        self.assert_no_git_change(r, head, cwd=wt)
        git(r, "worktree", "remove", "--force", str(wt))

    def test_no_branch_advice_on_the_base_branch_itself(self):
        r = Repo()
        task(r.path, "main", evaluate=True)
        res, out = close(r.path)
        self.assertEqual(res.returncode, 0, out)
        self.assertNotIn("git branch -", out)
        self.assertNotIn("not merged", out)


if __name__ == "__main__":
    unittest.main()
