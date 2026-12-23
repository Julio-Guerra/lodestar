"""Merge window acceptance tests: on a branch with no open task, fixing what a merge, rebase, cherry-pick or
revert brings in needs no throwaway intent. Real git operations in throwaway repositories.
Run: python3 -m unittest -v tests.test_merge"""
import os, shutil, sys, tempfile, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_intent import ROOT, SCRIPT, Repo, run   # noqa: E402

GIT = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", "-c", "core.editor=true",
       "-c", "advice.mergeConflict=false"]


def g(cwd, *args):
    return run(GIT + list(args), cwd, env={"GIT_EDITOR": "true", "GIT_MERGE_AUTOEDIT": "no"})


class MergeRepo(Repo):
    """A repository on `main` with three tracked files, and its own temp folder for the kit's markers."""

    def __init__(self):
        super().__init__()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.env = {"TMPDIR": self.tmpdir.name}
        self.put({"f.txt": "base\n", "other.txt": "x\n", "third.txt": "y\n"}, "base")

    def put(self, files, msg, cwd=None):
        cwd = Path(cwd or self.path)
        for name, text in files.items():
            p = cwd / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        g(cwd, "add", "--", *files)
        g(cwd, "commit", "-q", "-m", msg)

    def current(self, cwd=None):
        return g(cwd or self.path, "symbolic-ref", "--short", "HEAD").stdout.strip()

    def branch(self, name, files, msg):
        """Commit `files` on a new branch `name` from HEAD, then come back."""
        back = self.current()
        g(self.path, "checkout", "-q", "-b", name)
        self.put(files, msg)
        g(self.path, "checkout", "-q", back)

    def git_path(self, name, cwd=None):
        p = g(cwd or self.path, "rev-parse", "--git-path", name).stdout.strip()
        return Path(cwd or self.path) / p if not os.path.isabs(p) else Path(p)

    def conflict_merge(self, extra=None):
        """`main` and `other` both change f.txt: `git merge other` stops on the conflict."""
        self.branch("other", dict({"f.txt": "theirs\n"}, **(extra or {})), "theirs")
        self.put({"f.txt": "ours\n"}, "ours")
        g(self.path, "merge", "other")
        assert self.git_path("MERGE_HEAD").exists(), "test setup: the merge should stop on a conflict"

    def clean_merge(self, name="other", file="g.txt"):
        """`main` and `name` change different files: `git merge` commits on its own."""
        self.branch(name, {file: name + "\n"}, name)
        self.put({"h-" + name + ".txt": "h\n"}, "main side of " + name)
        res = g(self.path, "merge", "--no-edit", name)
        assert res.returncode == 0 and not self.git_path("MERGE_HEAD").exists(), res.stdout + res.stderr

    def resolve_and_commit(self):
        (self.path / "f.txt").write_text("resolved\n")
        g(self.path, "add", "f.txt")
        g(self.path, "commit", "-q", "--no-edit")

    def pre(self, path, mode=None, tool="Edit", cwd=None):
        cwd = Path(cwd or self.path)
        payload = {"cwd": str(cwd), "tool_name": tool, "tool_input": {"file_path": str(cwd / path)}}
        if mode:
            payload["permission_mode"] = mode
        return self.hook("pre-tool", payload, env=self.env)

    def post(self, path, cwd=None):
        cwd = Path(cwd or self.path)
        return self.hook("post-tool", {"cwd": str(cwd), "tool_name": "Edit",
                                       "tool_input": {"file_path": str(cwd / path)}}, env=self.env)

    def hook(self, sub, payload=None, env=None):
        import json
        data = dict({"cwd": str(self.path)}, **(payload or {}))
        return run([sys.executable, str(SCRIPT), sub], data["cwd"], json.dumps(data),
                   dict(self.env, **(env or {})))

    def reason(self, res):
        import json
        return json.loads(res.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if res.stdout.strip() else ""


class TestConflictAllowed(unittest.TestCase):
    """C1: a conflicted file during a paused merge, on a branch with no task or a task marked done."""

    def test_no_task_conflicted_file_is_allowed(self):
        r = MergeRepo()
        r.conflict_merge()
        self.assertIsNone(r.decision(r.pre("f.txt")))
        self.assertIsNone(r.decision(r.pre("f.txt", tool="Write")))

    def test_conflicted_file_allowed_even_without_prompts(self):
        r = MergeRepo()
        r.conflict_merge()
        self.assertIsNone(r.decision(r.pre("f.txt", mode="bypassPermissions")))

    def test_done_task_without_approval_record(self):
        r = MergeRepo()
        r.write_intent(status="done")
        r.conflict_merge()
        self.assertIsNone(r.decision(r.pre("f.txt")))

    def test_done_task_whose_lock_the_merge_broke(self):
        r = MergeRepo()
        r.put({"tests/t.py": "assert True\n"}, "test")
        r.write_intent(status="done", protected=["tests/t.py"])
        r.approve()
        r.conflict_merge(extra={"tests/t.py": "assert 1\n"})   # merges cleanly, but changes a protected test
        self.assertIsNone(r.decision(r.pre("f.txt")))

    def test_no_working_folder_is_created(self):
        r = MergeRepo()
        r.conflict_merge()
        r.pre("f.txt"); r.post("f.txt")
        self.assertFalse(r.work.exists())


class TestOperations(unittest.TestCase):
    """C2: cherry-pick, revert and rebase stopped on conflicts, and a linked worktree."""

    def test_cherry_pick(self):
        r = MergeRepo()
        r.branch("other", {"f.txt": "theirs\n"}, "theirs")
        r.put({"f.txt": "ours\n"}, "ours")
        g(r.path, "cherry-pick", "other")
        self.assertTrue(r.git_path("CHERRY_PICK_HEAD").exists())
        self.assertIsNone(r.decision(r.pre("f.txt")))
        self.assertEqual(r.decision(r.pre("other.txt")), "ask")

    def test_revert(self):
        r = MergeRepo()
        r.put({"f.txt": "two\n"}, "two")
        r.put({"f.txt": "three\n"}, "three")
        g(r.path, "revert", "--no-edit", "HEAD~1")
        self.assertTrue(r.git_path("REVERT_HEAD").exists())
        self.assertIsNone(r.decision(r.pre("f.txt")))
        self.assertEqual(r.decision(r.pre("other.txt")), "ask")

    def _rebase(self, *flags):
        r = MergeRepo()
        g(r.path, "checkout", "-q", "-b", "topic")
        r.put({"f.txt": "topic\n"}, "topic")
        g(r.path, "checkout", "-q", "main")
        r.put({"f.txt": "main\n"}, "main")
        g(r.path, "checkout", "-q", "topic")
        g(r.path, "rebase", *flags, "main")
        return r

    def test_rebase_merge_backend(self):
        r = self._rebase()
        self.assertTrue(r.git_path("rebase-merge").exists())
        self.assertIsNone(r.decision(r.pre("f.txt")))
        self.assertEqual(r.decision(r.pre("other.txt")), "ask")

    def test_rebase_apply_backend(self):
        r = self._rebase("--apply")
        self.assertTrue(r.git_path("rebase-apply").exists())
        self.assertIsNone(r.decision(r.pre("f.txt")))
        self.assertEqual(r.decision(r.pre("other.txt")), "ask")

    def test_linked_worktree_uses_its_own_state(self):
        r = MergeRepo()
        r.branch("other", {"f.txt": "theirs\n"}, "theirs")
        holder = tempfile.TemporaryDirectory()
        wt = Path(holder.name) / "wt"
        g(r.path, "worktree", "add", "-q", "-b", "side", str(wt))
        r.put({"f.txt": "side\n"}, "side", cwd=wt)
        g(wt, "merge", "other")
        self.assertTrue(r.git_path("MERGE_HEAD", cwd=wt).exists())
        self.assertIsNone(r.decision(r.pre("f.txt", cwd=wt)))
        self.assertEqual(r.decision(r.pre("f.txt")), "deny")   # the main checkout has no merge going on
        holder.cleanup()


class TestOneApproval(unittest.TestCase):
    """C3: one approval per window for files that aren't conflicted."""

    def test_first_other_file_asks_then_the_rest_are_free(self):
        r = MergeRepo()
        r.conflict_merge()
        res = r.pre("other.txt")
        self.assertEqual(r.decision(res), "ask")
        self.assertTrue(r.reason(res).startswith("Intent mode:"))
        self.assertIn("next commit", r.reason(res))
        r.post("other.txt")   # the human approved: the edit went through
        self.assertIsNone(r.decision(r.pre("third.txt")))
        self.assertIsNone(r.decision(r.pre("new.txt", tool="Write")))

    def test_refused_prompt_asks_again(self):
        r = MergeRepo()
        r.conflict_merge()
        self.assertEqual(r.decision(r.pre("other.txt")), "ask")
        self.assertEqual(r.decision(r.pre("other.txt")), "ask")   # no PostToolUse: nothing approved

    def test_conflicted_file_edit_is_not_an_approval(self):
        r = MergeRepo()
        r.conflict_merge()
        r.pre("f.txt"); r.post("f.txt")
        self.assertEqual(r.decision(r.pre("other.txt")), "ask")

    def test_staged_conflicted_file_falls_under_the_approval(self):
        r = MergeRepo()
        r.conflict_merge()
        g(r.path, "add", "f.txt")
        self.assertEqual(r.decision(r.pre("f.txt")), "ask")

    def test_new_window_asks_again(self):
        r = MergeRepo()
        r.clean_merge("other", "g.txt")
        self.assertEqual(r.decision(r.pre("other.txt")), "ask")
        r.post("other.txt")
        self.assertIsNone(r.decision(r.pre("third.txt")))
        r.clean_merge("other2", "g2.txt")
        self.assertEqual(r.decision(r.pre("third.txt")), "ask")

    def test_same_commit_merged_into_another_branch_asks_again(self):
        r = MergeRepo()
        r.branch("other", {"g.txt": "g\n"}, "other")
        g(r.path, "checkout", "-q", "-b", "b1")
        r.put({"h1.txt": "h\n"}, "b1")
        g(r.path, "merge", "--no-edit", "other")
        self.assertEqual(r.decision(r.pre("other.txt")), "ask")
        r.post("other.txt")
        self.assertIsNone(r.decision(r.pre("third.txt")))
        g(r.path, "checkout", "-q", "main")
        g(r.path, "checkout", "-q", "-b", "b2")
        r.put({"h2.txt": "h\n"}, "b2")
        g(r.path, "merge", "--no-edit", "other")
        self.assertEqual(r.decision(r.pre("third.txt")), "ask")

    def test_same_paused_merge_on_another_branch_asks_again(self):
        r = MergeRepo()
        r.branch("other", {"f.txt": "theirs\n"}, "theirs")
        for name in ("b1", "b2"):
            g(r.path, "checkout", "-q", "main")
            g(r.path, "checkout", "-q", "-b", name)
            r.put({"f.txt": name + "\n"}, name)
            g(r.path, "merge", "other")
            self.assertEqual(r.decision(r.pre("other.txt")), "ask", name)
            r.post("other.txt")
            g(r.path, "merge", "--abort")

    def test_conflicted_file_with_a_non_ascii_name(self):
        r = MergeRepo()
        r.put({"é.txt": "base\n"}, "accent")
        r.branch("other", {"é.txt": "theirs\n"}, "theirs")
        r.put({"é.txt": "ours\n"}, "ours")
        g(r.path, "merge", "other")
        self.assertIsNone(r.decision(r.pre("é.txt")))

    def test_modes_without_prompts_deny(self):
        for mode in ("bypassPermissions", "dontAsk"):
            with self.subTest(mode=mode):
                r = MergeRepo()
                r.conflict_merge()
                res = r.pre("other.txt", mode=mode)
                self.assertEqual(r.decision(res), "deny")
                self.assertTrue(r.reason(res).startswith("Intent mode:"))


class TestAfterCommit(unittest.TestCase):
    """C4: the window stays open after the merge is committed, until the next HEAD move."""

    def test_clean_merge_commit_opens_a_window(self):
        r = MergeRepo()
        r.clean_merge()
        self.assertEqual(r.decision(r.pre("other.txt")), "ask")
        r.post("other.txt")
        self.assertIsNone(r.decision(r.pre("third.txt")))

    def test_paused_then_committed_is_one_window(self):
        r = MergeRepo()
        r.conflict_merge()
        self.assertEqual(r.decision(r.pre("other.txt")), "ask")
        r.post("other.txt")
        r.resolve_and_commit()
        self.assertIsNone(r.decision(r.pre("third.txt")))

    def test_next_commit_closes_it(self):
        r = MergeRepo()
        r.clean_merge()
        r.pre("other.txt"); r.post("other.txt")
        g(r.path, "commit", "-q", "--allow-empty", "-m", "next")
        self.assertEqual(r.decision(r.pre("third.txt")), "deny")

    def test_amend_closes_it(self):
        r = MergeRepo()
        r.clean_merge()
        r.pre("other.txt"); r.post("other.txt")
        g(r.path, "commit", "-q", "--amend", "--no-edit")
        self.assertEqual(r.decision(r.pre("third.txt")), "deny")

    def test_checkout_closes_it(self):
        r = MergeRepo()
        r.clean_merge()
        r.pre("other.txt"); r.post("other.txt")
        g(r.path, "checkout", "-q", "-b", "elsewhere")
        self.assertEqual(r.decision(r.pre("third.txt")), "deny")

    def test_abort_closes_it(self):
        r = MergeRepo()
        r.conflict_merge()
        r.pre("other.txt"); r.post("other.txt")
        g(r.path, "merge", "--abort")
        self.assertEqual(r.decision(r.pre("third.txt")), "deny")

    def test_fast_forward_opens_no_window(self):
        r = MergeRepo()
        r.branch("ahead", {"g.txt": "g\n"}, "ahead")
        g(r.path, "merge", "ahead")
        self.assertEqual(r.decision(r.pre("third.txt")), "deny")

    def test_pull_with_arguments_opens_a_window(self):
        r = MergeRepo()
        r.branch("other", {"g.txt": "g\n"}, "other")
        r.put({"h.txt": "h\n"}, "main side")
        res = g(r.path, "pull", "--no-edit", "--no-rebase", ".", "other")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(r.decision(r.pre("third.txt")), "ask")

    def test_fast_forward_pull_opens_no_window(self):
        r = MergeRepo()
        r.branch("ahead", {"g.txt": "g\n"}, "ahead")
        g(r.path, "pull", "--no-edit", "--no-rebase", ".", "ahead")
        self.assertEqual(r.decision(r.pre("third.txt")), "deny")

    def test_finished_cherry_pick_opens_a_window(self):
        r = MergeRepo()
        r.branch("other", {"g.txt": "g\n"}, "g")
        g(r.path, "cherry-pick", "other")
        self.assertEqual(r.decision(r.pre("third.txt")), "ask")


class TestStillStrict(unittest.TestCase):
    """C5: everything else is denied as today."""

    def test_no_window_no_task(self):
        r = MergeRepo()
        self.assertEqual(r.decision(r.pre("f.txt")), "deny")

    def test_draft_task_during_merge(self):
        r = MergeRepo()
        r.write_intent()
        r.conflict_merge()
        self.assertEqual(r.decision(r.pre("f.txt")), "deny")

    def test_active_task_with_a_broken_lock_during_merge(self):
        r = MergeRepo()
        r.write_intent(); r.approve()
        with (r.work / "INTENT.md").open("a") as f:
            f.write("And also multiply.\n")
        r.conflict_merge()
        self.assertEqual(r.decision(r.pre("f.txt")), "deny")

    def test_unreadable_criteria(self):
        r = MergeRepo()
        r.work.mkdir(parents=True)
        (r.work / "criteria.json").write_text("{not json")
        r.conflict_merge()
        self.assertEqual(r.decision(r.pre("f.txt")), "deny")

    def test_failing_git_command(self):
        r = MergeRepo()
        r.conflict_merge()
        shim = tempfile.TemporaryDirectory()
        real = shutil.which("git")
        script = Path(shim.name) / "git"
        script.write_text('#!/bin/sh\ncase " $* " in *" diff "*) exit 1;; esac\nexec "%s" "$@"\n' % real)
        script.chmod(0o755)
        env = {"PATH": shim.name + os.pathsep + os.environ.get("PATH", "")}
        res = r.hook("pre-tool", {"tool_name": "Edit", "tool_input": {"file_path": str(r.path / "f.txt")}}, env=env)
        self.assertEqual(r.decision(res), "deny")
        shim.cleanup()

    def test_unreadable_approval_marker_is_no_approval(self):
        r = MergeRepo()
        r.conflict_merge()
        r.pre("other.txt"); r.post("other.txt")
        self.assertIsNone(r.decision(r.pre("third.txt")))
        markers = [p for p in Path(r.tmpdir.name).rglob("*") if p.is_file()]
        self.assertTrue(markers, "the approval should leave a marker in the temp folder")
        for p in markers:
            p.write_text("garbage")
        self.assertEqual(r.decision(r.pre("third.txt")), "ask")

    def test_kit_eval_and_settings_keep_their_rules(self):
        r = MergeRepo()
        r.conflict_merge()
        self.assertEqual(r.decision(r.pre(".claude/work/main/.lock.json", tool="Write")), "deny")
        self.assertEqual(r.decision(r.pre(".claude/work/main/eval.md", tool="Write")), "deny")
        res = r.pre(".claude/settings.json", tool="Write")
        self.assertEqual(r.decision(res), "ask")
        self.assertIn("settings", r.reason(res))

    def test_protected_file_keeps_its_rule(self):
        r = MergeRepo()
        r.put({"tests/t.py": "assert True\n"}, "test")
        r.write_intent(status="done", protected=["tests/t.py"])
        r.approve()
        r.branch("other", {"tests/t.py": "assert 1\n"}, "theirs")
        r.put({"tests/t.py": "assert 2\n"}, "ours")
        g(r.path, "merge", "other")
        res = r.pre("tests/t.py")
        self.assertEqual(r.decision(res), "ask")
        self.assertIn("source of truth", r.reason(res))
        self.assertEqual(r.decision(r.pre("tests/t.py", mode="bypassPermissions")), "deny")


class TestStopDuringMerge(unittest.TestCase):
    """C6: the Stop path is unchanged."""

    def test_held_session_stays_held_during_a_merge(self):
        r = MergeRepo()
        r.write_intent(verify="false"); r.approve()
        r.conflict_merge()
        self.assertEqual(r.hook("stop", {"session_id": "s1"}).returncode, 2)
        self.assertEqual(r.hook("stop", {"session_id": "s1"}).returncode, 2)

    def test_no_task_stop_lets_go_and_creates_nothing(self):
        r = MergeRepo()
        r.conflict_merge()
        r.pre("f.txt"); r.post("f.txt")
        r.pre("other.txt"); r.post("other.txt")
        res = r.hook("stop", {"session_id": "s1"})
        self.assertEqual(res.returncode, 0)
        self.assertFalse(r.work.exists())


def failing_git(word):
    """A temp folder holding a `git` that fails whenever `word` is one of its arguments, else runs the real one.
    Returns (holder, env): keep `holder` alive while the env is used."""
    holder = tempfile.TemporaryDirectory()
    script = Path(holder.name) / "git"
    script.write_text('#!/bin/sh\ncase " $* " in *" %s "*) exit 1;; esac\nexec "%s" "$@"\n'
                      % (word, shutil.which("git")))
    script.chmod(0o755)
    return holder, {"PATH": holder.name + os.pathsep + os.environ.get("PATH", "")}


class TestAdversarial(unittest.TestCase):
    """C9: every way we could think of to get an unrelated edit through, or a stale or forged approval accepted."""

    def payload(self, r, file_path, tool="Edit", cwd=None, mode=None, key="file_path"):
        p = {"cwd": str(cwd or r.path), "tool_name": tool, "tool_input": {key: str(file_path)}}
        if mode:
            p["permission_mode"] = mode
        return p

    def approved_window(self):
        r = MergeRepo()
        r.conflict_merge()
        r.pre("other.txt"); r.post("other.txt")
        self.assertIsNone(r.decision(r.pre("third.txt")), "test setup: the window should be approved")
        return r

    # ---- odd paths, tools and working directories
    def test_dot_dot_path_to_an_unconflicted_file_asks(self):
        r = MergeRepo()
        r.conflict_merge()
        self.assertEqual(r.decision(r.pre("sub/../other.txt")), "ask")
        self.assertIsNone(r.decision(r.pre("./f.txt")))

    def test_relative_paths_in_the_tool_input(self):
        r = MergeRepo()
        r.conflict_merge()
        self.assertIsNone(r.decision(r.hook("pre-tool", self.payload(r, "f.txt"))))
        self.assertEqual(r.decision(r.hook("pre-tool", self.payload(r, "other.txt"))), "ask")

    def test_case_variant_of_a_conflicted_name_is_not_free(self):
        r = MergeRepo()
        r.conflict_merge()
        self.assertEqual(r.decision(r.pre("F.txt")), "ask")

    def test_symlink_to_an_unconflicted_file_is_not_free(self):
        r = MergeRepo()
        r.conflict_merge()
        os.symlink("other.txt", str(r.path / "link.txt"))
        self.assertEqual(r.decision(r.pre("link.txt")), "ask")

    def test_working_directory_in_a_subfolder(self):
        r = MergeRepo()
        r.put({"sub/c.txt": "base\n"}, "sub")
        r.branch("other", {"sub/c.txt": "theirs\n"}, "theirs")
        r.put({"sub/c.txt": "ours\n"}, "ours")
        g(r.path, "merge", "other")
        sub = r.path / "sub"
        self.assertIsNone(r.decision(r.pre("c.txt", cwd=sub)))
        self.assertEqual(r.decision(r.hook("pre-tool", self.payload(r, "../other.txt", cwd=sub))), "ask")

    def test_other_edit_tools(self):
        r = MergeRepo()
        r.conflict_merge()
        self.assertIsNone(r.decision(r.pre("f.txt", tool="MultiEdit")))
        self.assertEqual(r.decision(r.pre("third.txt", tool="MultiEdit")), "ask")
        nb = self.payload(r, r.path / "n.ipynb", tool="NotebookEdit", key="notebook_path")
        self.assertEqual(r.decision(r.hook("pre-tool", nb)), "ask")

    def test_a_new_file_before_approval_asks(self):
        r = MergeRepo()
        r.conflict_merge()
        self.assertEqual(r.decision(r.pre("brand_new.py", tool="Write")), "ask")

    # ---- approvals that must not count
    def test_approval_does_not_survive_a_new_task(self):
        r = self.approved_window()
        r.write_intent()   # a draft: the intent comes first again
        self.assertEqual(r.decision(r.pre("third.txt")), "deny")
        self.assertEqual(r.decision(r.pre("f.txt")), "deny")

    def test_approval_does_not_survive_an_active_task(self):
        r = self.approved_window()
        r.write_intent(status="active")
        (r.work / "criteria.json").write_text("{broken")
        self.assertEqual(r.decision(r.pre("third.txt")), "deny")

    def test_post_tool_in_a_mode_without_prompts_records_nothing(self):
        for mode in ("bypassPermissions", "dontAsk"):
            with self.subTest(mode=mode):
                r = MergeRepo()
                r.conflict_merge()
                r.hook("post-tool", self.payload(r, r.path / "other.txt", mode=mode))
                self.assertEqual(r.decision(r.pre("third.txt")), "ask")

    def test_post_tool_without_a_window_records_nothing(self):
        r = MergeRepo()
        r.post("other.txt")
        r.conflict_merge()
        self.assertEqual(r.decision(r.pre("third.txt")), "ask")

    def test_post_tool_on_an_approved_task_records_nothing(self):
        r = MergeRepo()
        r.write_intent(); r.approve()
        r.conflict_merge()
        r.post("other.txt")   # allowed by the task's own approval, not by a window prompt
        shutil.rmtree(str(r.work))
        self.assertEqual(r.decision(r.pre("third.txt")), "ask")

    def test_post_tool_of_files_with_their_own_prompt_records_nothing(self):
        r = MergeRepo()
        r.put({"tests/t.py": "assert True\n"}, "test")
        r.write_intent(status="done", protected=["tests/t.py"])
        r.approve()
        r.conflict_merge(extra={"tests/t.py": "assert 1\n"})   # breaks the done task's lock: not approved
        for path in (".claude/settings.json", ".claude/work/main/PROGRESS.md"):
            r.post(path)
        self.assertEqual(r.decision(r.pre("third.txt")), "ask")
        # Approving the protected test re-approves the task itself (so code is allowed by the task); it must
        # not also record a window approval that would outlive the task.
        r.post("tests/t.py")
        self.assertEqual([p for p in Path(r.tmpdir.name).rglob("*") if p.is_file()], [])

    def test_post_tool_outside_the_repository_records_nothing(self):
        r = MergeRepo()
        r.conflict_merge()
        elsewhere = tempfile.TemporaryDirectory()
        r.hook("post-tool", self.payload(r, Path(elsewhere.name) / "x.txt"))
        self.assertEqual(r.decision(r.pre("third.txt")), "ask")
        elsewhere.cleanup()

    def test_approval_in_one_clone_does_not_cover_another(self):
        r = self.approved_window()
        holder = tempfile.TemporaryDirectory()
        clone = Path(holder.name) / "clone"
        g(r.path.parent, "clone", "-q", str(r.path), str(clone))
        g(clone, "merge", "origin/other")   # same two commits, same window id: another repository
        self.assertTrue(r.git_path("MERGE_HEAD", cwd=clone).exists())
        self.assertEqual(r.decision(r.pre("third.txt", cwd=clone)), "ask")
        holder.cleanup()

    def test_approval_in_the_main_checkout_does_not_cover_a_worktree(self):
        r = self.approved_window()
        holder = tempfile.TemporaryDirectory()
        wt = Path(holder.name) / "wt"
        g(r.path, "worktree", "add", "-q", "-b", "side", str(wt), "HEAD")
        g(wt, "merge", "other")   # same two commits, another worktree's git folder
        self.assertTrue(r.git_path("MERGE_HEAD", cwd=wt).exists())
        self.assertEqual(r.decision(r.pre("third.txt", cwd=wt)), "ask")
        holder.cleanup()

    def test_marker_naming_another_window_is_no_approval(self):
        r = self.approved_window()
        for p in Path(r.tmpdir.name).rglob("*"):
            if p.is_file():
                p.write_text('{"window": "merge:0000:1111"}')
        self.assertEqual(r.decision(r.pre("third.txt")), "ask")

    def test_marker_folder_is_private(self):
        r = self.approved_window()
        # The markers folder, and nothing else but the hook log's waiting lines (tested in test_wording_and_log)
        folders = [p for p in Path(r.tmpdir.name).iterdir() if p.is_dir() and p.name != "lodestar-pending-logs"]
        self.assertEqual(len(folders), 1)
        self.assertEqual(folders[0].stat().st_mode & 0o077, 0)

    # ---- windows that must be closed or never open
    def test_reset_undoing_the_merge_closes_it(self):
        r = MergeRepo()
        r.clean_merge()
        r.pre("other.txt"); r.post("other.txt")
        g(r.path, "reset", "-q", "--hard", "HEAD~1")
        self.assertEqual(r.decision(r.pre("third.txt")), "deny")

    def test_switching_away_and_back_closes_it(self):
        r = MergeRepo()
        r.clean_merge()
        r.pre("other.txt"); r.post("other.txt")
        g(r.path, "checkout", "-q", "-b", "x")
        g(r.path, "checkout", "-q", "main")
        self.assertEqual(r.decision(r.pre("third.txt")), "deny")

    def test_stash_pop_conflict_opens_no_window(self):
        r = MergeRepo()
        (r.path / "f.txt").write_text("stashed\n")
        g(r.path, "stash", "push", "-q", "-m", "test-merge-window")
        r.put({"f.txt": "committed\n"}, "committed")
        g(r.path, "stash", "pop")
        self.assertIn("f.txt", g(r.path, "diff", "--name-only", "--diff-filter=U").stdout)
        self.assertEqual(r.decision(r.pre("f.txt")), "deny")

    def test_commit_messages_that_look_like_operations(self):
        r = MergeRepo()
        for msg in ("merge stuff", "pull: x", "revert: y", "cherry-pick: z", "rebase (finish): w"):
            with self.subTest(msg=msg):
                g(r.path, "commit", "-q", "--allow-empty", "-m", msg)
                self.assertEqual(r.decision(r.pre("third.txt")), "deny")

    def test_forged_merge_entry_on_a_non_merge_commit(self):
        for msg in ("merge x: Merge made by the 'ort' strategy.", "pull --no-edit o main: Merge made by the 'ort' strategy.",
                    "commit (merge): Merge branch 'x'"):
            with self.subTest(msg=msg):
                r = MergeRepo()
                g(r.path, "update-ref", "-m", msg, "HEAD", "HEAD")
                self.assertEqual(r.decision(r.pre("third.txt")), "deny")

    def test_misleading_entries_after_a_real_merge(self):
        for msg in ("pull --rebase o a:b (pick): x", "pull --rebase (start): checkout main",
                    "merge x: Fast-forward", "reset: moving to HEAD", "checkout: moving from main to main"):
            with self.subTest(msg=msg):
                r = MergeRepo()
                r.clean_merge()
                g(r.path, "update-ref", "-m", msg, "HEAD", "HEAD")
                self.assertEqual(r.decision(r.pre("third.txt")), "deny")

    def test_rebase_with_an_open_task_on_the_rebased_branch(self):
        r = MergeRepo()
        g(r.path, "checkout", "-q", "-b", "topic")
        r.put({"f.txt": "topic\n"}, "topic")
        g(r.path, "checkout", "-q", "main")
        r.put({"f.txt": "main\n"}, "main")
        g(r.path, "checkout", "-q", "topic")
        topic = r.path / ".claude" / "work" / "topic"
        topic.mkdir(parents=True)
        (topic / "INTENT.md").write_text("# Goal\nx\n")
        (topic / "criteria.json").write_text('{"size": "S", "status": "active", "criteria": []}')
        g(r.path, "rebase", "main")
        self.assertTrue(r.git_path("rebase-merge").exists())
        self.assertEqual(r.decision(r.pre("f.txt")), "deny")

    # ---- Lodestar's and git's own files are never covered
    def test_approved_window_never_covers_lodestar_or_git_files(self):
        r = self.approved_window()
        for path in (".claude/work/OFF", ".claude/work/feature/.lock.json", ".claude/work/feature/criteria.json",
                     ".claude/agents/intent-evaluator.md", ".claude/commands/x.md",
                     ".git/hooks/pre-commit", ".git/info/exclude", ".git/MERGE_HEAD"):
            with self.subTest(path=path):
                self.assertEqual(r.decision(r.pre(path, tool="Write")), "deny")
                self.assertEqual(r.decision(r.pre(path, tool="Write", mode="bypassPermissions")), "deny")
        self.assertFalse((r.path / ".claude" / "work" / "OFF").exists())

    def test_other_spellings_of_lodestar_and_git_folders(self):
        """macOS ignores case by default: `.CLAUDE/work/OFF` is `.claude/work/OFF` there. Denied on every
        disk; this branch's own criteria.json gets what its exact spelling gets."""
        r = self.approved_window()
        for path in (".CLAUDE/work/OFF", ".Claude/work/main/.lock.json",
                     ".CLAUDE/work/main/eval.md", ".CLAUDE/work/feature/.lock.json", ".CLAUDE/agents/intent-evaluator.md",
                     "./.Claude/commands/x.md", ".GIT/hooks/pre-commit", ".Git/info/exclude", ".Git/config"):
            with self.subTest(path=path):
                self.assertEqual(r.decision(r.pre(path, tool="Write")), "deny")
        self.assertFalse((r.path / ".claude" / "work" / "OFF").exists())
        # This branch's own criteria.json writes a new intent: in any spelling it gets what the exact spelling
        # gets (an approval prompt), never the merge window's allow.
        exact = r.decision(r.pre(".claude/work/main/criteria.json", tool="Write"))
        self.assertEqual(exact, "ask")
        for path in (".CLAUDE/work/main/criteria.json", ".claude/WORK/main/Criteria.JSON"):
            self.assertEqual(r.decision(r.pre(path, tool="Write")), exact, path)
            self.assertEqual(r.decision(r.pre(path, tool="Write", mode="bypassPermissions")), "deny", path)

    def test_symlink_into_lodestar_folders(self):
        r = self.approved_window()
        (r.path / ".claude" / "work").mkdir(parents=True, exist_ok=True)
        os.symlink(".claude/work", str(r.path / "innocent"))
        os.symlink(".git", str(r.path / "innocent-git"))
        for path in ("innocent/OFF", "innocent/main/.lock.json", "innocent-git/hooks/pre-commit"):
            with self.subTest(path=path):
                self.assertEqual(r.decision(r.pre(path, tool="Write")), "deny")

    def test_dot_segment_spellings_of_reserved_folders(self):
        r = self.approved_window()
        for path in ("sub/../.CLAUDE/./work/OFF", "./.claude//work/OFF", ".git/../.GIT/config", "x/../.claude/WORK/OFF"):
            with self.subTest(path=path):
                self.assertEqual(r.decision(r.pre(path, tool="Write")), "deny")

    def test_working_directory_inside_dot_claude(self):
        r = self.approved_window()
        inside = r.path / ".claude"
        inside.mkdir(exist_ok=True)
        self.assertEqual(r.decision(r.pre("work/OFF", tool="Write", cwd=inside)), "deny")
        self.assertEqual(r.decision(r.hook("pre-tool", self.payload(r, "work/OFF", tool="Write", cwd=inside))), "deny")

    def test_hard_link_to_a_reserved_file_in_an_approved_window(self):
        r = self.approved_window()
        lock = r.path / ".claude" / "work" / "feature" / ".lock.json"
        lock.parent.mkdir(parents=True)
        lock.write_text("{}")
        os.link(str(lock), str(r.path / "innocent.json"))
        self.assertEqual(r.decision(r.pre("innocent.json", tool="Write")), "deny")

    def test_conflicted_path_hard_linked_to_a_reserved_file(self):
        r = MergeRepo()
        r.conflict_merge()
        lock = r.path / ".claude" / "work" / "feature" / ".lock.json"
        lock.parent.mkdir(parents=True)
        lock.write_text("{}")
        (r.path / "f.txt").unlink()
        os.link(str(lock), str(r.path / "f.txt"))
        self.assertIn("f.txt", g(r.path, "diff", "--name-only", "--diff-filter=U").stdout)
        self.assertEqual(r.decision(r.pre("f.txt", mode="bypassPermissions")), "deny")
        self.assertEqual(r.decision(r.pre("f.txt")), "deny")

    def test_reserved_folder_decides_through_the_folder_on_disk(self):
        """The case-folded name catches every spelling the tests can make; the on-disk comparison covers the
        rest (another name for the same folder), and an error there counts as reserved."""
        import importlib.util, types
        from unittest import mock
        spec = importlib.util.spec_from_file_location("lodestar_kit_merge", SCRIPT)
        kit = importlib.util.module_from_spec(spec); spec.loader.exec_module(kit)
        holder = tempfile.TemporaryDirectory()
        root = Path(holder.name)
        for d in (".claude", ".git", "alias", "src"):
            (root / d).mkdir()
        ctx = types.SimpleNamespace(root=root)
        self.assertFalse(kit.reserved_folder(ctx, "src/a.py"))
        self.assertTrue(kit.reserved_folder(ctx, ".CLAUDE/work/OFF"))
        same = lambda a, b: Path(a).name == "alias" and Path(b).name == ".claude"
        with mock.patch.object(kit.os.path, "samefile", side_effect=same):
            self.assertTrue(kit.reserved_folder(ctx, "alias/work/OFF"))
            self.assertFalse(kit.reserved_folder(ctx, "src/a.py"))
        with mock.patch.object(kit.os.path, "samefile", side_effect=OSError("unreadable")):
            self.assertTrue(kit.reserved_folder(ctx, "src/a.py"))
        holder.cleanup()

    def test_capitalised_path_to_a_conflicted_file_under_dot_claude(self):
        r = MergeRepo()
        r.put({".claude/commands/x.md": "base\n"}, "command")
        r.branch("other", {".claude/commands/x.md": "theirs\n"}, "theirs")
        r.put({".claude/commands/x.md": "ours\n"}, "ours")
        g(r.path, "merge", "other")
        self.assertEqual(r.decision(r.pre(".CLAUDE/commands/x.md")), "deny")

    def test_conflicted_file_under_dot_claude_is_not_free(self):
        r = MergeRepo()
        r.put({".claude/commands/x.md": "base\n"}, "command")
        r.branch("other", {".claude/commands/x.md": "theirs\n"}, "theirs")
        r.put({".claude/commands/x.md": "ours\n"}, "ours")
        g(r.path, "merge", "other")
        self.assertIn(".claude/commands/x.md", g(r.path, "diff", "--name-only", "--diff-filter=U").stdout)
        self.assertEqual(r.decision(r.pre(".claude/commands/x.md")), "deny")

    # ---- a task marked done that isn't really closed
    def test_new_intent_written_over_a_done_task_is_an_open_task(self):
        r = MergeRepo()
        r.write_intent(status="done"); r.approve()
        (r.work / "INTENT.md").write_text("# Goal\nA new task.\n")
        r.conflict_merge()
        self.assertEqual(r.decision(r.pre("f.txt")), "deny")

    def test_criteria_changed_over_a_done_task_is_an_open_task(self):
        r = MergeRepo()
        r.write_intent(status="done"); r.approve()
        (r.work / "criteria.json").write_text('{"size": "S", "status": "done", "criteria": [{"id": "C1", '
                                              '"text": "new", "verify": "true"}]}')
        r.conflict_merge()
        self.assertEqual(r.decision(r.pre("f.txt")), "deny")

    def test_done_task_with_an_unreadable_approval_record(self):
        r = MergeRepo()
        r.write_intent(status="done"); r.approve()
        (r.work / ".lock.json").write_text("{garbage")
        r.conflict_merge()
        self.assertEqual(r.decision(r.pre("f.txt")), "deny")

    # ---- forged git state: documented limits, pinned so a change is noticed
    def test_forged_conflict_entries_count_as_conflicted(self):
        """Known limitation: the conflict list is git's index, which the shell can rewrite. A forger gains
        nothing the shell didn't already give (shell writes to code aren't gated)."""
        r = MergeRepo()
        r.conflict_merge()
        sha = g(r.path, "hash-object", "-w", "other.txt").stdout.strip()
        info = "0 %s\tother.txt\n" % ("0" * 40) + "".join("100644 %s %d\tother.txt\n" % (sha, n) for n in (1, 2, 3))
        run(GIT + ["update-index", "--index-info"], r.path, stdin=info)
        self.assertIn("other.txt", g(r.path, "diff", "--name-only", "--diff-filter=U").stdout)
        self.assertIsNone(r.decision(r.pre("other.txt", mode="bypassPermissions")))
        self.assertIn("update-index", TestDocs.limits_text())

    def test_forged_entry_reopens_a_closed_merge_window(self):
        """Known limitation: HEAD's reflog can be written through the shell. Pinned: the old merge's
        approval comes back for the same merge commit."""
        r = MergeRepo()
        r.clean_merge()
        r.pre("other.txt"); r.post("other.txt")
        g(r.path, "checkout", "-q", "-b", "x")
        g(r.path, "checkout", "-q", "main")
        self.assertEqual(r.decision(r.pre("third.txt")), "deny")
        g(r.path, "update-ref", "-m", "merge other: Merge made by the 'ort' strategy.", "HEAD", "HEAD")
        self.assertIsNone(r.decision(r.pre("third.txt")))
        self.assertIn("update-ref", TestDocs.limits_text())

    def test_forged_finish_entries_on_a_plain_commit_still_ask(self):
        """A forged cherry-pick, revert or rebase entry can't be checked against HEAD: it opens a window,
        but every non-conflicted file still needs the human's prompt, and modes without prompts deny."""
        for msg in ("cherry-pick: x", "revert: Revert \"x\"", "rebase (finish): returning to refs/heads/main"):
            with self.subTest(msg=msg):
                r = MergeRepo()
                g(r.path, "update-ref", "-m", msg, "HEAD", "HEAD")
                self.assertEqual(r.decision(r.pre("third.txt")), "ask")
                self.assertEqual(r.decision(r.pre("third.txt", mode="bypassPermissions")), "deny")

    # ---- git failing in other places
    def test_failing_git_path_lookup(self):
        r = MergeRepo()
        r.conflict_merge()
        holder, env = failing_git("--git-path")
        self.assertEqual(r.decision(r.hook("pre-tool", self.payload(r, r.path / "f.txt"), env=env)), "deny")
        holder.cleanup()

    def test_failing_reflog(self):
        r = MergeRepo()
        r.clean_merge()
        holder, env = failing_git("reflog")
        self.assertEqual(r.decision(r.hook("pre-tool", self.payload(r, r.path / "third.txt"), env=env)), "deny")
        holder.cleanup()

    def test_failing_post_tool_records_nothing(self):
        r = MergeRepo()
        r.conflict_merge()
        holder, env = failing_git("diff")
        r.hook("post-tool", self.payload(r, r.path / "other.txt"), env=env)
        holder.cleanup()
        self.assertEqual(r.decision(r.pre("third.txt")), "ask")


class TestDocs(unittest.TestCase):
    """C7: the user guide says what is let through, and Known limitations its limits."""

    @staticmethod
    def limits_text():
        return (ROOT / "docs" / "limitations.md").read_text()

    @classmethod
    def setUpClass(cls):
        cls.readme = (ROOT / "docs" / "guide.md").read_text()
        cls.limits = cls.limits_text()

    def test_readme_explains_the_merge_window(self):
        self.assertIn("git merge --no-commit --no-ff", self.readme)
        self.assertIn("until the next commit", self.readme)
        self.assertIn("conflicted", self.readme)

    def test_known_limitations(self):
        self.assertIn("merge", self.limits)
        self.assertIn("can't judge", self.limits)
        self.assertIn("start a merge", self.limits)


if __name__ == "__main__":
    unittest.main()
