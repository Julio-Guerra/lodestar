"""Clean closing: where a backlog tag goes, no working folder without a task, stale folders removed at session
start, close refusing uncommitted work and saying how to remove the branch; /lodestar:close in two runs
(close --if-finished) and archiving in a desktop-app worktree. Run: python3 -m unittest -v tests.test_closing"""
import hashlib, json, re, shutil, sys, tempfile, unittest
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

    def test_close_command_says_the_tag_goes_at_the_end_of_the_line(self):
        text = (ROOT / "commands" / "close.md").read_text()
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


# ---------------------------------------------------------------- /lodestar:close in two runs
CLOSE_MD = ROOT / "commands" / "close.md"
INLINE = '!`python3 "${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py" close --yes --if-finished --dir "${CLAUDE_PROJECT_DIR}"`'
ALLOWED = 'allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py" close:*)'


def if_finished(path, *args):
    """What the inline line of /lodestar:close runs."""
    return run([sys.executable, str(SCRIPT), "close", "--yes", "--if-finished", *args], path)


def counting(test):
    """A verify command that leaves one line in a file outside the repository each time it runs."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    counter = Path(tmp.name) / "runs"
    return f'echo x >> "{counter}"', (lambda: len(counter.read_text().splitlines()) if counter.exists() else 0)


def frontmatter_and_body(text):
    parts = text.split("---\n", 2)
    assert parts[0] == "" and len(parts) == 3, "close.md must start with a frontmatter block"
    return parts[1], parts[2]


class TestCloseCommandFile(unittest.TestCase):
    def test_close_replaces_finish(self):
        self.assertTrue(CLOSE_MD.is_file())
        self.assertFalse((ROOT / "commands" / "finish.md").exists())

    def test_frontmatter_allows_only_the_close_call(self):
        front, _ = frontmatter_and_body(CLOSE_MD.read_text())
        self.assertIn(ALLOWED, front.splitlines())
        self.assertIn("description:", front)

    def test_body_starts_with_the_inline_close_line(self):
        _, body = frontmatter_and_body(CLOSE_MD.read_text())
        first = next(l for l in body.splitlines() if l.strip())
        self.assertIn(INLINE, first)
        before = first[:first.index(INLINE)]
        self.assertTrue(before == "" or before[-1].isspace(), "the ! must start the line or follow a space")
        self.assertEqual(body.count("!`"), 1, "only one inline shell line")

    def test_the_allowed_rule_covers_the_inline_command(self):
        rule = ALLOWED[len("allowed-tools: Bash("):-len(":*)")]
        self.assertTrue(INLINE[2:-1].startswith(rule + " "))

    def test_it_keeps_the_finish_steps(self):
        text = CLOSE_MD.read_text()
        for needed in ["every item in `BACKLOG.md`, one by one", "never skip one", "ROADMAP.md", "[kept: <where>]",
                       "[dropped]", "[done]", "needs-human", "writing every file first", "PASS is now stale",
                       "run the `intent-evaluator` agent again", "empty that file", '"status": "done"']:
            self.assertIn(needed, text)


class TestIfFinishedNotDone(unittest.TestCase):
    def test_an_active_task_is_not_closed_and_no_check_runs(self):
        r = Repo()
        verify, runs = counting(self)
        task(r.path, "main", status="active", verify=verify, evaluate=True)
        res = if_finished(r.path)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Not closed", res.stdout)
        self.assertEqual(runs(), 0)
        self.assertTrue(r.work.is_dir())

    def test_an_unreadable_criteria_file_counts_as_not_done(self):
        r = Repo()
        task(r.path, "main", status="done", evaluate=True)
        (r.work / "criteria.json").write_text('{"status": "done", ')
        res = if_finished(r.path)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Not closed", res.stdout)
        self.assertTrue(r.work.is_dir())

    def test_no_criteria_file_counts_as_not_done(self):
        r = Repo()
        task(r.path, "main", status="done", evaluate=True)
        (r.work / "criteria.json").unlink()
        res = if_finished(r.path)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Not closed", res.stdout)
        self.assertTrue(r.work.is_dir())


class TestIfFinishedRefusals(unittest.TestCase):
    def assert_not_closed(self, r, needle, *args):
        res = if_finished(r.path, *args)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Not closed", res.stdout)
        self.assertIn(needle, res.stdout)
        self.assertTrue(r.work.is_dir())

    def test_uncommitted_work(self):
        r = Repo()
        task(r.path, "main", status="done", evaluate=True)
        (r.path / "new_file.py").write_text("b = 1\n")
        for args in ((), ("--force",)):
            self.assert_not_closed(r, "new_file.py", *args)

    def test_failing_check(self):
        r = Repo()
        task(r.path, "main", status="done", verify="false", evaluate=True)
        for args in ((), ("--force",)):
            self.assert_not_closed(r, "NOT DONE", *args)

    def test_untagged_backlog_item(self):
        r = Repo()
        task(r.path, "main", status="done", evaluate=True)
        (r.work / "BACKLOG.md").write_text("- Cache the results\n")
        for args in ((), ("--force",)):
            self.assert_not_closed(r, "Cache the results", *args)

    def test_pending_question(self):
        r = Repo()
        task(r.path, "main", status="done", evaluate=True)
        (r.work / "needs-human").write_text("Which license?\n")
        for args in ((), ("--force",)):
            self.assert_not_closed(r, "needs-human", *args)

    def test_a_malformed_criteria_file_marked_done_is_a_refusal_not_a_crash(self):
        for criteria in ([{"text": "no id", "verify": "true"}], "oops"):
            r = Repo()
            task(r.path, "main", status="done", evaluate=True)
            (r.work / "criteria.json").write_text(json.dumps({"size": "S", "status": "done", "criteria": criteria}))
            hook(r.path, "post-tool", {"tool_name": "Edit",   # approved, so the check itself meets it
                                       "tool_input": {"file_path": str(r.work / "criteria.json")}})
            self.assert_not_closed(r, "error")


class TestIfFinishedCloses(unittest.TestCase):
    def test_a_settled_task_is_closed_with_the_branch_advice(self):
        r = Repo()
        git(r, "checkout", "-q", "-b", "task")
        (r.path / "f.py").write_text("x = 1\n")
        commit_all(r, "task work")
        work = task(r.path, "task", status="done", evaluate=True)
        (work / "BACKLOG.md").write_text("- Cache the results [kept: ROADMAP.md]\n")
        res = if_finished(r.path)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Working folder deleted", res.stdout)
        self.assertIn("git branch -d task", res.stdout)
        self.assertNotIn("Not closed", res.stdout)
        self.assertFalse(work.exists())


class TestCloseReusesCheck(unittest.TestCase):
    def settled(self):
        r = Repo()
        verify, runs = counting(self)
        task(r.path, "main", status="done", verify=verify, evaluate=True)
        res = r.cli("check")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(runs(), 1)
        self.assertTrue((r.work / ".check-cache").is_file(), "the CLI check writes the cache")
        return r, runs

    def test_an_unchanged_check_is_reused(self):
        r, runs = self.settled()
        res = if_finished(r.path)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(runs(), 1, "no verify command ran again")
        self.assertFalse(r.work.exists())

    def test_a_changed_input_runs_the_checks(self):
        r, runs = self.settled()
        (r.work / "trace.md").write_text("C1: nothing to trace\n")   # read by check, so part of its key
        res = if_finished(r.path)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(runs(), 2)
        self.assertFalse(r.work.exists())

    def test_a_cached_failure_is_never_a_pass(self):
        r = Repo()
        task(r.path, "main", status="done", verify="false", evaluate=True)
        self.assertNotEqual(r.cli("check").returncode, 0)
        res = if_finished(r.path)
        self.assertIn("Not closed", res.stdout)
        self.assertTrue(r.work.is_dir())

    def test_plain_close_always_runs_the_checks(self):
        r, runs = self.settled()
        res, out = close(r.path)
        self.assertEqual(res.returncode, 0, out)
        self.assertEqual(runs(), 2)


class TestShellCloseStillDenied(unittest.TestCase):
    def test_claude_cannot_run_the_inline_call_through_its_shell(self):
        r = Repo()
        task(r.path, "main", status="done", evaluate=True)
        for cmd in ('python3 "/x/plugins/cache/lodestar/lodestar/0.1.0/intent-mode/intent.py" close --yes --if-finished',
                    "python3 intent-mode/intent.py close --yes --if-finished",
                    "python3 ~/lodestar/intent-mode/intent.py close --if-finished"):
            res = r.hook("pre-tool", {"tool_name": "Bash", "tool_input": {"command": cmd}})
            self.assertEqual(r.decision(res), "deny", cmd)
            reason = json.loads(res.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
            self.assertIn("/lodestar:close", reason)
        self.assertTrue(r.work.is_dir())


def app_worktree(test, r, inside=True):
    """A linked worktree on branch `task`, directly in <main>/.claude/worktrees/ (the desktop app's layout) or
    beside the main checkout."""
    wt = (r.path / ".claude" / "worktrees" / "task-1a2b") if inside else (r.path.parent / (r.path.name + "-wt"))
    wt.parent.mkdir(parents=True, exist_ok=True)
    git(r, "worktree", "add", "-q", "-b", "task", str(wt))
    test.addCleanup(shutil.rmtree, str(wt), True)
    (wt / "f.py").write_text("x = 1\n")
    commit_all(r, "task work", cwd=wt)
    return wt


class TestAppWorktreeHint(unittest.TestCase):
    def test_not_done_in_an_app_worktree_proposes_archiving(self):
        r = Repo()
        wt = app_worktree(self, r)
        task(wt, "task", status="active", evaluate=True)
        res = if_finished(wt)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Not closed", res.stdout)
        self.assertIn("archiv", res.stdout.lower())
        self.assertIn("main checkout", res.stdout)
        self.assertIn("git branch -d task", res.stdout)
        self.assertNotIn("git worktree remove", res.stdout)

    def test_a_refusal_in_an_app_worktree_also_proposes_archiving(self):
        r = Repo()
        wt = app_worktree(self, r)
        task(wt, "task", status="done", evaluate=True)
        (wt / "new_file.py").write_text("b = 1\n")
        res = if_finished(wt)
        self.assertIn("new_file.py", res.stdout)
        self.assertIn("archiv", res.stdout.lower())

    def test_no_hint_in_another_linked_worktree(self):
        r = Repo()
        wt = app_worktree(self, r, inside=False)
        task(wt, "task", status="active", evaluate=True)
        res = if_finished(wt)
        self.assertIn("Not closed", res.stdout)
        self.assertNotIn("archiv", res.stdout.lower())

    def test_no_hint_in_a_normal_checkout(self):
        r = Repo()
        task(r.path, "main", status="active", evaluate=True)
        res = if_finished(r.path)
        self.assertIn("Not closed", res.stdout)
        self.assertNotIn("archiv", res.stdout.lower())


class TestCloseFindsTheProject(unittest.TestCase):
    """The inline line runs in the shell's current folder, which moves after a `cd`; --dir names the project folder.
    In a desktop-app worktree session that is the main checkout, so it can't simply be obeyed (B4, B5, B6)."""

    def close_from(self, folder, project):
        res = if_finished(folder, "--dir", str(project))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return res.stdout

    def done(self, path, name="main", verify="true"):
        return task(path, name, status="done", evaluate=True, verify=verify)

    def repo(self):
        """Its `.claude/worktrees/` is git-ignored: a worktree there would else be uncommitted work, which alone
        makes close refuse."""
        r = Repo()
        (r.path / ".gitignore").write_text(".claude/worktrees/\n")
        commit_all(r)
        return r

    def elsewhere(self):
        """The shell's folder outside the project: another repository with its own finished task, then no repository."""
        other = self.other = Repo()   # kept on self: its temporary folder goes when the object does
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return (("another repository", other.path, self.done(other.path)), ("no repository", Path(tmp.name), None))

    def test_same_repository_acts_on_the_checkout_the_shell_is_in(self):
        """B4."""
        r = self.repo()
        wt = app_worktree(self, r)
        mains, worktrees = self.done(r.path), self.done(wt, "task")
        (wt / "sub").mkdir()
        self.assertIn("Working folder deleted", self.close_from(wt / "sub", r.path))
        self.assertTrue(mains.is_dir())
        self.assertFalse(worktrees.exists())
        (r.path / "sub").mkdir()
        self.assertIn("Working folder deleted", self.close_from(r.path / "sub", r.path))
        self.assertFalse(mains.exists())

    def test_same_repository_when_neither_folder_holds_the_other(self):
        """B4: what counts is the repository, not where the folders are; and the project never wins over the shell."""
        for shell_in in ("worktree", "main checkout"):
            with self.subTest(shell_in):
                r = Repo()
                wt = app_worktree(self, r, inside=False)
                mains, worktrees = self.done(r.path), self.done(wt, "task")
                here, project, mine, others = ((wt, r.path, worktrees, mains) if shell_in == "worktree"
                                               else (r.path, wt, mains, worktrees))
                self.assertIn("Working folder deleted", self.close_from(here, project))
                self.assertFalse(mine.exists())
                self.assertTrue(others.is_dir())

    def test_elsewhere_acts_on_the_project(self):
        """B5: from another repository, whose own finished task stays, and from a folder in no repository. A worktree
        made by hand, or a folder left in `.claude/worktrees/`, isn't a desktop-app worktree."""
        def leftover(r):
            (r.path / ".claude" / "worktrees" / "old").mkdir(parents=True)
        for name, prepare in (("alone", lambda r: None), ("leftover folder", leftover),
                              ("worktree made by hand", lambda r: app_worktree(self, r, inside=False))):
            for where, here, others in self.elsewhere():
                with self.subTest(project=name, shell=where):
                    r = self.repo()
                    prepare(r)
                    mine = self.done(r.path)
                    out = self.close_from(here, r.path)
                    self.assertIn("Working folder deleted", out)
                    self.assertIn(f"Project folder: {r.path.resolve()}", out)
                    self.assertFalse(mine.exists())
                    self.assertTrue(others is None or others.is_dir())

    def test_elsewhere_with_a_worktree_as_the_project(self):
        """B5: a session started in the worktree itself names it, so nothing is in doubt."""
        r, other = Repo(), Repo()
        wt = app_worktree(self, r)
        mains, worktrees = self.done(r.path), self.done(wt, "task")
        self.assertIn("Working folder deleted", self.close_from(other.path, wt))
        self.assertTrue(mains.is_dir())
        self.assertFalse(worktrees.exists())

    def test_elsewhere_with_app_worktrees_closes_nothing(self):
        """B6: each task could be closed, so only this rule keeps it."""
        for where, here, others in self.elsewhere():
            with self.subTest(shell=where):
                r = self.repo()
                wt = app_worktree(self, r)
                verify, runs = counting(self)
                folders = [self.done(r.path, verify=verify), self.done(wt, "task", verify=verify)]
                if others:
                    folders.append(others)
                out = self.close_from(here, r.path)
                self.assertIn("Not closed", out)
                self.assertNotIn("Working folder deleted", out)
                self.assertRegex(out, r"[Gg]o back to .*type /lodestar:close again")
                self.assertTrue(all(f.is_dir() for f in folders))
                res, out = close(here, "--dir", str(r.path))   # without --if-finished: a refusal, as usual
                self.assertEqual(res.returncode, 1, out)
                self.assertTrue(all(f.is_dir() for f in folders))
                self.assertEqual(runs(), 0)
                self.assertIn("Working folder deleted", self.close_from(r.path, r.path))   # back there, it closes

    def test_a_worktree_without_a_task_counts_too(self):
        """B6: the session may belong to a worktree where nothing was started yet."""
        r = self.repo()
        app_worktree(self, r)
        mains = self.done(r.path)
        for where, here, _ in self.elsewhere():
            with self.subTest(shell=where):
                self.assertIn("Not closed", self.close_from(here, r.path))
                self.assertTrue(mains.is_dir())

    def test_elsewhere_when_lodestar_does_not_run_in_the_project(self):
        """B5: switched off there, or no repository there: nothing to close, and the other repository's task stays."""
        for project in ("switched off", "no repository"):
            with self.subTest(project):
                r = self.repo()
                mine = self.done(r.path)
                (r.path / ".claude" / "work" / "OFF").write_text("")
                (_, here, others), (_, plain, _) = self.elsewhere()
                out = self.close_from(here, r.path if project == "switched off" else plain)
                self.assertIn("inactive", out)
                self.assertNotIn("Working folder deleted", out)
                self.assertTrue(others.is_dir())
                self.assertTrue(mine.is_dir())

    def test_a_folder_that_names_nothing_is_ignored(self):
        """An older Claude Code that doesn't substitute the variable: the shell's folder, as before."""
        for value in ("", "/nowhere/at/all"):
            with self.subTest(value):
                r = Repo()
                work = self.done(r.path)
                self.assertIn("Working folder deleted", self.close_from(r.path, value))
                self.assertFalse(work.exists())


class TestAppWorktreeAdvice(unittest.TestCase):
    def merged(self, inside):
        r = self.repo = Repo()   # kept: its temporary folder goes when the object does
        wt = app_worktree(self, r, inside)
        git(r, "merge", "-q", "--no-ff", "-m", "merge task", "task")
        task(wt, "task", evaluate=True)
        return wt

    def test_close_in_an_app_worktree_says_archive(self):
        res, out = close(self.merged(True))
        self.assertEqual(res.returncode, 0, out)
        self.assertIn("archiv", out.lower())
        self.assertNotIn("git worktree remove", out)
        self.assertIn("git branch -d task", out)

    def test_close_in_another_linked_worktree_keeps_worktree_remove(self):
        res, out = close(self.merged(False))
        self.assertEqual(res.returncode, 0, out)
        self.assertIn("git worktree remove", out)
        self.assertNotIn("archiv", out.lower())


class TestCloseDocs(unittest.TestCase):
    README = (ROOT / "README.md").read_text()
    METHOD = (ROOT / "intent-mode" / "METHOD.md").read_text()
    DOCS = {name: (ROOT / "docs" / name).read_text() for name in ("guide.md", "reference.md", "limitations.md")}

    def test_no_finish_command_left(self):
        for name, text in [("README.md", self.README), ("METHOD.md", self.METHOD),
                           ("intent.py", SCRIPT.read_text()), ("close.md", CLOSE_MD.read_text()),
                           ("intent.md", (ROOT / "commands" / "intent.md").read_text())] + list(self.DOCS.items()):
            self.assertNotIn("/finish", text, name)
            self.assertNotIn("lodestar:finish", text, name)
        for name, text in [("README.md", self.README), ("intent.py", SCRIPT.read_text())] + list(self.DOCS.items()):
            self.assertIn("/lodestar:close", text, name)

    def test_method_closing_names_close_and_archiving(self):
        closing = self.METHOD[self.METHOD.index("## Closing"):]
        self.assertIn("/lodestar:close", closing)
        self.assertIn("archiv", closing.lower())

    def test_close_command_describes_the_archive_ending(self):
        text = CLOSE_MD.read_text()
        self.assertIn("archiv", text.lower())
        self.assertIn("git status --porcelain", text)
        self.assertIn("/lodestar:close", text)

    def test_docs_names_and_limitations(self):
        self.assertRegex(self.DOCS["guide.md"], r"(plain|bare) `/intent`")
        limits = self.DOCS["limitations.md"]
        for needed in ("/lodestar:close", "2 minutes", "current folder", "Skill tool"):
            self.assertIn(needed, limits)


if __name__ == "__main__":
    unittest.main()
