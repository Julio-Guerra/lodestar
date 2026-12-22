"""The behaviour flow's test guard counts only the test files the task itself changed: their content against a
snapshot taken at the intent's first approval, minus what merges, pulls and rebases of other branches brought in.
Throwaway repositories with `main`, `dev`, task branches cut from `dev` and stacked branches.
Run: python3 -m unittest -v tests.test_guard_snapshot"""
import importlib, json, sys, time, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_intent import ROOT, run   # noqa: E402
from tests.test_behaviour_flow import BRepo, drop_snapshot, events, x_lines   # noqa: E402

HELD = 2   # the Stop hook's exit code for a held session


def kit():
    """intent.py as a module, for the in-process checks (memo, check_key)."""
    sys.path.insert(0, str(ROOT / "intent-mode"))
    return importlib.import_module("intent")


def lock(r):
    return json.loads((r.work / ".lock.json").read_text())


def set_lock(r, data):
    (r.work / ".lock.json").write_text(json.dumps(data))


def failing(res, rel):
    """True when a ✗ line of the check report names this test file as changed and unmapped."""
    return any(rel in l and "not in test-map.json" in l for l in x_lines(res.stdout))


def on_branch(r, name, start=None):
    """Switches to a new branch (from `start`, else HEAD) and points r.work at its working folder."""
    r.git("checkout", "-q", "-b", name, *([start] if start else []))
    r.refresh_work()


def task(r, name="task", start=None, **kw):
    """A behaviour-flow task on a new branch: INTENT.md and its covering test map, approved (the snapshot)."""
    on_branch(r, name, start)
    r.write_behaviours(**kw)
    r.approve()
    return r


def finish(r, mapped=()):
    """Maps these test files (as supporting), approves, accepts every mapped file and passes the evaluator: what is
    left failing is the guard's doing. Returns check's result."""
    tmap = json.loads((r.work / "test-map.json").read_text())
    tmap.update({rel: {"supporting": True, "command": "true"} for rel in mapped})
    r.write_map(tmap)
    r.approve(); r.accept_all(); r.eval_pass()
    return r.check()


def repo_with_dev():
    """main with the covering test; dev cut from it with a test file of its own that main doesn't have."""
    r = BRepo()
    r.write_behaviours()
    r.write_file("tests/test_shared.py", "line 1\nline 2\nline 3\nline 4\nline 5\n")
    r.commit(".")
    r.git("checkout", "-q", "-b", "dev")
    r.write_file("tests/test_dev.py", "# only on dev\n")
    r.commit(".")
    return r


def advance(r, branch, files):
    """Commits these files on `branch`, then comes back to the branch we were on."""
    here = r.git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    r.git("checkout", "-q", branch)
    for rel, text in files.items():
        r.write_file(rel, text)
    r.commit(".")
    r.git("checkout", "-q", here)


class BranchCutFromDev(unittest.TestCase):
    def test_dev_tests_not_counted_task_tests_counted(self):   # B1
        r = task(repo_with_dev())
        res = finish(r)
        self.assertEqual(res.returncode, 0, res.stdout)   # tests/test_dev.py is dev's, not the task's
        self.assertNotIn("tests/test_dev.py", res.stdout)
        r.write_file("tests/test_task.py", "# the task's\n")
        r.commit(".")
        res = finish(r)
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertTrue(failing(res, "tests/test_task.py"), res.stdout)
        self.assertFalse(failing(res, "tests/test_dev.py"), res.stdout)
        res = finish(r, mapped=["tests/test_task.py"])
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_edit_of_an_existing_test_counted_uncommitted_too(self):   # B1
        r = task(repo_with_dev())
        r.write_file("tests/test_dev.py", "# only on dev, edited by the task\n")
        res = finish(r)
        self.assertTrue(failing(res, "tests/test_dev.py"), res.stdout)

    def test_new_test_file_never_committed_counted(self):   # B1: untracked files are the task's too
        r = task(repo_with_dev())
        r.write_file("tests/test_new.py", "# written, not committed\n")
        res = finish(r)
        self.assertTrue(failing(res, "tests/test_new.py"), res.stdout)

    def test_commits_on_dev_after_approval_not_counted(self):   # B1
        r = task(repo_with_dev())
        advance(r, "dev", {"tests/test_dev_later.py": "# later on dev\n"})
        res = finish(r)
        self.assertEqual(res.returncode, 0, res.stdout)


class Stacked(unittest.TestCase):
    def stack(self):
        """main ← a (a feature with its own test) ← b (its task approved)."""
        r = BRepo()
        r.write_behaviours()
        r.commit(".")
        on_branch(r, "a")
        r.write_file("tests/test_a.py", "# feature a\n")
        r.commit(".")
        task(r, "b")
        r.write_file("tests/test_b.py", "# feature b\n")
        r.commit(".")
        return r

    def test_only_the_childs_own_tests_counted(self):   # B2
        r = self.stack()
        res = finish(r)
        self.assertTrue(failing(res, "tests/test_b.py"), res.stdout)
        self.assertFalse(failing(res, "tests/test_a.py"), res.stdout)
        res = finish(r, mapped=["tests/test_b.py"])
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_parent_merged_in_later_not_counted(self):   # B2
        r = self.stack()
        advance(r, "a", {"tests/test_a2.py": "# a, later\n"})
        r.git("merge", "-q", "--no-edit", "a")
        res = finish(r, mapped=["tests/test_b.py"])
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertNotIn("tests/test_a2.py", res.stdout)

    def test_parent_rebased_onto_later_not_counted(self):   # B2
        r = self.stack()
        advance(r, "a", {"tests/test_a2.py": "# a, later\n"})
        r.git("rebase", "-q", "a")
        res = finish(r, mapped=["tests/test_b.py"])
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertNotIn("tests/test_a2.py", res.stdout)


class Merges(unittest.TestCase):
    def test_merge_commit_brings_dev_tests_not_counted(self):   # B3
        r = task(repo_with_dev())
        r.write_file("tests/test_task.py", "# the task's\n")
        r.commit(".")
        advance(r, "dev", {"tests/test_dev2.py": "# dev, later\n"})
        r.git("merge", "-q", "--no-edit", "dev")
        self.assertTrue((r.path / "tests" / "test_dev2.py").is_file())
        res = finish(r)
        self.assertTrue(failing(res, "tests/test_task.py"), res.stdout)
        self.assertFalse(failing(res, "tests/test_dev2.py"), res.stdout)

    def test_fast_forward_brings_dev_tests_not_counted(self):   # B3
        r = task(repo_with_dev())
        advance(r, "dev", {"tests/test_dev3.py": "# dev, later\n"})
        r.git("merge", "-q", "--ff-only", "dev")
        self.assertTrue((r.path / "tests" / "test_dev3.py").is_file())
        res = finish(r)
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_merge_right_after_the_approval_not_counted(self):   # B3: the first entry since the snapshot is read
        r = repo_with_dev()
        on_branch(r, "task")
        advance(r, "dev", {"tests/test_dev2.py": "# dev, before the approval\n"})
        r.write_behaviours()
        r.approve()
        self.assertEqual(r.git("merge", "-q", "--ff-only", "dev").returncode, 0)   # HEAD's first move since
        self.assertTrue((r.path / "tests" / "test_dev2.py").is_file())
        res = finish(r)
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_file_both_sides_changed_still_counted(self):   # B3
        r = task(repo_with_dev())
        r.write_file("tests/test_shared.py", "line 1 (task)\nline 2\nline 3\nline 4\nline 5\n")
        r.commit(".")
        advance(r, "dev", {"tests/test_shared.py": "line 1\nline 2\nline 3\nline 4\nline 5 (dev)\n"})
        r.git("merge", "-q", "--no-edit", "dev")
        self.assertIn("(dev)", (r.path / "tests" / "test_shared.py").read_text())
        res = finish(r)
        self.assertTrue(failing(res, "tests/test_shared.py"), res.stdout)

    def test_conflict_resolution_still_counted(self):   # B3
        r = task(repo_with_dev())
        r.write_file("tests/test_shared.py", "line 1 (task)\nline 2\nline 3\nline 4\nline 5\n")
        r.commit(".")
        advance(r, "dev", {"tests/test_shared.py": "line 1 (dev)\nline 2\nline 3\nline 4\nline 5\n",
                           "tests/test_dev2.py": "# dev, later\n"})
        self.assertNotEqual(r.git("merge", "-q", "--no-edit", "dev").returncode, 0)   # conflict
        r.write_file("tests/test_shared.py", "line 1 (both)\nline 2\nline 3\nline 4\nline 5\n")
        r.git("add", "tests/test_shared.py")
        r.git("commit", "-q", "--no-edit")
        res = finish(r)
        self.assertTrue(failing(res, "tests/test_shared.py"), res.stdout)
        self.assertFalse(failing(res, "tests/test_dev2.py"), res.stdout)

    def test_unnamed_merge_not_held_by_a_branch_that_only_ends_with_the_tasks_name(self):   # B3
        """A merge committed after a conflict names no branch; a remote branch `xtask` isn't a copy of `task`, so
        dev's files it brought stay out."""
        r = task(repo_with_dev())
        r.write_file("tests/test_shared.py", "line 1 (task)\nline 2\nline 3\nline 4\nline 5\n")
        r.commit(".")
        advance(r, "dev", {"tests/test_shared.py": "line 1 (dev)\nline 2\nline 3\nline 4\nline 5\n",
                           "tests/test_dev2.py": "# dev, later\n"})
        r.git("update-ref", "refs/remotes/origin/xtask", "dev")
        self.assertNotEqual(r.git("merge", "-q", "--no-edit", "dev").returncode, 0)   # conflict
        r.write_file("tests/test_shared.py", "line 1 (both)\nline 2\nline 3\nline 4\nline 5\n")
        r.git("add", "tests/test_shared.py")
        r.git("commit", "-q", "--no-edit")
        res = finish(r)
        self.assertTrue((r.path / "tests" / "test_dev2.py").is_file())
        self.assertFalse(failing(res, "tests/test_dev2.py"), res.stdout)

    def test_merge_before_the_approval_is_not_an_integration(self):   # B1, B3
        """dev merged in just before the approval belongs to the snapshot: a later task change back to dev's
        content still differs from the snapshot, so it counts."""
        r = repo_with_dev()
        on_branch(r, "task", "main")
        r.write_file("tests/test_shared.py", "line 1 (task)\nline 2\nline 3\nline 4\nline 5\n")
        r.commit(".")
        r.git("merge", "-q", "--no-edit", "dev")
        r.write_behaviours()
        r.approve()
        r.write_file("tests/test_shared.py", "line 1\nline 2\nline 3\nline 4\nline 5\n")   # dev's version
        r.commit(".")   # HEAD moves on: the reflog since the approval is read
        res = finish(r)
        self.assertTrue(failing(res, "tests/test_shared.py"), res.stdout)

    def test_named_merge_already_in_the_remote_copy_still_incoming(self):   # B3
        """A merge naming another branch brings that branch's work, even when a remote copy of the task's branch
        already holds it (a collaborator merged dev there first)."""
        r = task(repo_with_dev())
        advance(r, "dev", {"tests/test_dev2.py": "# dev, later\n"})
        r.git("update-ref", "refs/remotes/origin/task", "dev")
        r.git("merge", "-q", "--no-edit", "dev")
        res = finish(r)
        self.assertFalse(failing(res, "tests/test_dev2.py"), res.stdout)
        self.assertEqual(res.returncode, 0, res.stdout)


class Rebase(unittest.TestCase):
    def test_rebase_onto_newer_dev(self):   # B4
        r = task(repo_with_dev())
        r.write_file("tests/test_task.py", "# the task's\n")
        r.commit(".")
        advance(r, "dev", {"tests/test_dev4.py": "# dev, later\n"})
        self.assertEqual(r.git("rebase", "-q", "dev").returncode, 0)
        self.assertTrue((r.path / "tests" / "test_dev4.py").is_file())
        res = finish(r)
        self.assertTrue(failing(res, "tests/test_task.py"), res.stdout)
        self.assertFalse(failing(res, "tests/test_dev4.py"), res.stdout)

    def own_history(self):
        """A task with its own test committed, then two source commits."""
        r = task(repo_with_dev())
        r.write_file("tests/test_task.py", "# the task's\n")
        r.commit(".")
        mine = r.git("rev-parse", "HEAD").stdout.strip()
        for name in ("src_a.py", "src_b.py"):
            r.write_file(name, "x = 1\n")
            r.commit(".")
        return r, mine

    def test_interactive_rebase_onto_dev_with_fast_forwarded_picks(self):   # B1, B4: nothing came in from dev
        r, _ = self.own_history()
        self.assertEqual(r.git("-c", "sequence.editor=true", "rebase", "-i", "dev").returncode, 0)
        self.assertTrue(failing(finish(r), "tests/test_task.py"))

    def test_rebase_onto_the_tasks_own_commits(self):   # B1, B4: HEAD~2 and a sha of its own aren't another branch
        for onto in ("HEAD~2", "sha"):
            r, mine = self.own_history()
            arg = mine if onto == "sha" else onto
            self.assertEqual(r.git("-c", "sequence.editor=true", "rebase", "-i", arg).returncode, 0)
            res = finish(r)
            self.assertTrue(failing(res, "tests/test_task.py"), (onto, res.stdout))

    def test_reset_then_fast_forward_back_to_own_work(self):   # B1: a former HEAD of the task isn't incoming
        r, mine = self.own_history()
        self.assertEqual(r.git("reset", "-q", "--hard", mine).returncode, 0)
        self.assertEqual(r.git("merge", "-q", "--ff-only", "HEAD@{1}").returncode, 0)
        self.assertTrue(failing(finish(r), "tests/test_task.py"))


class OwnBranchPull(unittest.TestCase):
    def collaborator(self, pull_args):
        """The task branch pushed to a bare remote; a collaborator adds a test there; the task pulls it."""
        r = task(repo_with_dev())
        remote = r.path / ".." / (r.path.name + "-remote.git")
        self.addCleanup(lambda: run(["rm", "-rf", str(remote)], r.path))
        run(["git", "init", "-q", "--bare", str(remote)], r.path)
        r.git("remote", "add", "origin", str(remote))
        r.git("push", "-q", "-u", "origin", "task")
        other = r.path / ".." / (r.path.name + "-other")
        self.addCleanup(lambda: run(["rm", "-rf", str(other)], r.path))
        run(["git", "clone", "-q", "-b", "task", str(remote), str(other)], r.path)
        (other / "tests" / "test_collab.py").write_text("# a collaborator's\n")
        run(["git", "-c", "user.email=c@example.com", "-c", "user.name=c", "add", "-A"], other)
        run(["git", "-c", "user.email=c@example.com", "-c", "user.name=c", "commit", "-q", "-m", "collab"], other)
        run(["git", "push", "-q", "origin", "task"], other)
        self.assertEqual(r.git("pull", "-q", "--ff-only", *pull_args).returncode, 0)
        self.assertTrue((r.path / "tests" / "test_collab.py").is_file())
        return r

    def test_plain_pull_of_own_branch_counted(self):   # B5
        res = finish(self.collaborator(()))
        self.assertTrue(failing(res, "tests/test_collab.py"), res.stdout)

    def test_named_pull_of_own_branch_counted(self):   # B5
        res = finish(self.collaborator(("origin", "task")))
        self.assertTrue(failing(res, "tests/test_collab.py"), res.stdout)


class RestoredAndDeleted(unittest.TestCase):
    def test_restored_file_not_counted(self):   # B6
        r = task(repo_with_dev())
        before = (r.path / "tests" / "test_shared.py").read_text()
        r.write_file("tests/test_shared.py", before + "edited\n")
        r.commit(".")
        r.write_file("tests/test_shared.py", before)
        r.commit(".")
        res = finish(r)
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_deleted_file_named_for_the_evaluator(self):   # B6
        r = task(repo_with_dev())
        (r.path / "tests" / "test_dev.py").unlink()
        r.commit(".")
        res = finish(r)
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertTrue(any(l.startswith("•") and "deleted test file: tests/test_dev.py" in l
                            for l in res.stdout.splitlines()), res.stdout)


class SnapshotRecord(unittest.TestCase):
    def test_first_approval_records_the_snapshot(self):   # B7
        r = repo_with_dev()
        r.write_file("tests/test_untracked.py", "# not committed yet\n")
        r.write_file("tests/test_ignored.py", "# git-ignored\n")
        r.write_file(".gitignore", "tests/test_ignored.py\n")
        r = task(r)
        snap = lock(r)["tests_start"]
        self.assertEqual(set(snap["files"]), {"tests/test_behaviours.py", "tests/test_shared.py",
                                              "tests/test_dev.py", "tests/test_untracked.py"})
        self.assertEqual(snap["files"]["tests/test_untracked.py"],
                         r.git("hash-object", "tests/test_untracked.py").stdout.strip())
        blob = r.git("rev-parse", "HEAD:tests/test_dev.py").stdout.strip()
        self.assertEqual(snap["files"]["tests/test_dev.py"], blob)
        self.assertEqual(snap["head"], r.git("rev-parse", "HEAD").stdout.strip())
        self.assertIsInstance(snap["at"], int)

    def test_later_approvals_keep_it(self):   # B7
        r = task(repo_with_dev())
        snap = lock(r)["tests_start"]
        r.write_file("tests/test_task.py", "# the task's\n")
        r.write_behaviours(cover=False, extra="\nMore goal.\n")   # the intent changes: approved again
        r.approve()
        self.assertEqual(lock(r)["tests_start"], snap)
        # a whole re-lock (the terminal's `approve`, an older record's upgrade) keeps it too
        data = lock(r)
        data["approved_at"] = "before the re-lock"
        set_lock(r, data)
        kit().Ctx(str(r.path)).relock()
        self.assertNotEqual(lock(r)["approved_at"], "before the re-lock")   # the re-lock ran
        self.assertEqual(lock(r)["tests_start"], snap)

    def test_record_without_one_never_gains_one(self):   # B7
        r = task(repo_with_dev())
        drop_snapshot(r)
        r.write_behaviours(cover=False, extra="\nMore goal.\n")
        r.approve()
        self.assertNotIn("tests_start", lock(r))


class Blocked:
    """A fail-safe case: one class each, so the suite runs them in parallel (the mutation runs repeat them)."""
    def assert_blocked(self, r, *words):
        """check fails naming the cause and the Guard base way out; the Stop is held, and stays held."""
        res = finish(r)
        self.assertEqual(res.returncode, 1, res.stdout)
        line = [l for l in x_lines(res.stdout) if "test guard can't tell" in l]
        self.assertTrue(line, res.stdout)
        for w in words + ("Guard base:",):
            self.assertIn(w, line[0])
        self.assertEqual(r.hook("stop").returncode, HELD)
        self.assertEqual(r.hook("stop").returncode, HELD)


class MalformedSnapshot(Blocked, unittest.TestCase):
    def test_malformed_snapshot_blocks(self):   # B8
        for bad in ({"files": "x", "at": 1, "head": None}, [], {"files": {}, "at": "now", "head": None},
                    {"files": {"a": 1}, "at": 1, "head": None}):
            r = task(repo_with_dev())
            data = lock(r)
            data["tests_start"] = bad
            set_lock(r, data)
            self.assert_blocked(r, "malformed")


class UnreadableRecord(Blocked, unittest.TestCase):
    def test_unreadable_record_then_reapproved_blocks(self):   # B8
        r = task(repo_with_dev())
        (r.work / ".lock.json").write_text("{not json")
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn("approval record unreadable", res.stdout)
        k = kit()   # check stops at the approval first; the guard itself refuses on its own too
        ctx = k.Ctx(r.path)
        with self.assertRaises(k.GuardBlock) as caught:
            k.guard_found(ctx, k.behaviours_module())
        self.assertIn("(.lock.json) can't be read", str(caught.exception))
        self.assertEqual(r.hook("stop").returncode, HELD)
        r.approve()   # the human approves again: the snapshot is lost, not retaken
        self.assertIn("error", lock(r)["tests_start"])
        self.assert_blocked(r, "unreadable")


class ReflogGap(Blocked, unittest.TestCase):
    def test_reflog_gap_blocks(self):   # B8
        r = task(repo_with_dev())
        r.write_file("tests/test_task.py", "# the task's\n")
        r.commit(".")
        logs = Path(r.git("rev-parse", "--absolute-git-dir").stdout.strip()) / "logs" / "HEAD"
        logs.unlink()
        self.assert_blocked(r, "reflog")

    def truncated(self, drop_first_after=False):
        """A task with a commit and a merge of dev after its approval, whose HEAD reflog then lost every entry up to
        the approval (expired), and with drop_first_after the first one after it too."""
        r = task(repo_with_dev())
        at = lock(r)["tests_start"]["at"]
        time.sleep(1.1)   # the reflog counts whole seconds: keep the approval's second apart
        r.write_file("tests/test_task.py", "# the task's\n")
        r.commit(".")
        advance(r, "dev", {"tests/test_dev2.py": "# dev, later\n"})
        r.git("merge", "-q", "--no-edit", "dev")
        logs = Path(r.git("rev-parse", "--absolute-git-dir").stdout.strip()) / "logs" / "HEAD"
        kept = [l for l in logs.read_text().splitlines() if int(l.split("\t")[0].split()[-2]) > at]
        kept = [l for l in kept if " checkout: " not in l]   # the trips to dev and back aren't the chain's start
        logs.write_text("\n".join(kept[1:] if drop_first_after else kept) + "\n")
        return r

    def test_reflog_truncated_before_approval_still_reaches_it(self):   # B8: its first entry starts at the snapshot
        res = finish(self.truncated())
        self.assertTrue(failing(res, "tests/test_task.py"), res.stdout)
        self.assertFalse(failing(res, "tests/test_dev2.py"), res.stdout)
        self.assertFalse([l for l in x_lines(res.stdout) if "test guard can't tell" in l], res.stdout)

    def test_reflog_truncated_after_approval_blocks(self):   # B8
        self.assert_blocked(self.truncated(drop_first_after=True), "reflog")

    def test_no_reflog_but_head_unmoved_passes(self):   # B8: nothing came in when HEAD never moved
        r = task(repo_with_dev())
        logs = Path(r.git("rev-parse", "--absolute-git-dir").stdout.strip()) / "logs" / "HEAD"
        logs.unlink()
        self.assertEqual(finish(r).returncode, 0)


class NoCommitAtApproval(Blocked, unittest.TestCase):
    def unborn(self, drop_first=False, same_second=False):
        """A task approved on a branch with no commit yet (snapshot head None) and a fresh HEAD reflog; then its
        first commit with a test of its own, and dev merged in. drop_first loses the first entry (a gap);
        same_second stamps that first entry with the approval's own second (the reflog counts whole seconds)."""
        r = repo_with_dev()
        r.git("checkout", "-q", "--orphan", "task")
        r.git("rm", "-rqf", ".")
        r.refresh_work()
        r.write_behaviours()   # commits the covering test...
        r.git("update-ref", "-d", "refs/heads/task")   # ...then the branch is unborn again, the files staged
        logs = Path(r.git("rev-parse", "--absolute-git-dir").stdout.strip()) / "logs" / "HEAD"
        logs.unlink()
        r.approve()
        self.assertIsNone(lock(r)["tests_start"]["head"])
        time.sleep(1.1)
        r.write_file("tests/test_task.py", "# the task's\n")
        r.commit(".")
        self.assertEqual(r.git("merge", "-q", "--no-edit", "--allow-unrelated-histories", "dev").returncode, 0)
        lines = logs.read_text().splitlines(True)
        if drop_first:
            lines = lines[1:]
        if same_second:
            meta, tab, rest = lines[0].partition("\t")
            parts = meta.split(" ")
            parts[-2] = str(lock(r)["tests_start"]["at"])
            lines[0] = " ".join(parts) + tab + rest
        logs.write_text("".join(lines))
        return r

    def test_task_tests_counted_dev_tests_not(self):   # B1, B8
        for same_second in (False, True):
            res = finish(self.unborn(same_second=same_second))
            self.assertTrue(failing(res, "tests/test_task.py"), res.stdout)
            self.assertFalse(failing(res, "tests/test_dev.py"), res.stdout)
            self.assertFalse([l for l in x_lines(res.stdout) if "test guard can't tell" in l], res.stdout)

    def test_reflog_gap_blocks(self):   # B8
        self.assert_blocked(self.unborn(drop_first=True), "reflog")


class GitFailing(Blocked, unittest.TestCase):
    def test_unhashable_test_file_blocks(self):   # B8
        r = task(repo_with_dev())
        f = r.path / "tests" / "test_dev.py"
        f.chmod(0)   # git can't read it to hash it
        self.assert_blocked(r, "can't hash")

    def test_git_error_on_an_ancestry_question_blocks(self):   # B8: exit 128 isn't "not an ancestor"
        """A reflog entry whose old commit git doesn't know (a damaged reflog): asking whether dev's merged commit
        is in it makes git fail, which must block, not count the commit as incoming."""
        r = task(repo_with_dev())
        r.write_file("tests/test_task.py", "# the task's\n")
        r.commit(".")
        advance(r, "dev", {"tests/test_dev2.py": "# dev, later\n"})
        r.git("merge", "-q", "--no-edit", "dev")
        logs = Path(r.git("rev-parse", "--absolute-git-dir").stdout.strip()) / "logs" / "HEAD"
        lines = logs.read_text().splitlines(True)
        i = max(n for n, l in enumerate(lines) if "\tmerge dev: " in l)
        lines[i] = "1" * 40 + lines[i][40:]   # the merge now starts from a commit git doesn't know
        logs.write_text("".join(lines))
        self.assert_blocked(r, "can't tell whether")

    def test_unknown_commit_in_a_fast_forward_blocks(self):   # B8: git can't read what came in
        r = task(repo_with_dev())
        r.write_file("src.py", "x = 1\n")
        r.commit(".")   # HEAD moved since the approval: its reflog is read
        logs = Path(r.git("rev-parse", "--absolute-git-dir").stdout.strip()) / "logs" / "HEAD"
        head = r.git("rev-parse", "HEAD").stdout.strip()
        with logs.open("a") as f:
            f.write(f"{head} {'2' * 40} t <t@example.com> {int(time.time()) + 5} +0000\tmerge dev: Fast-forward\n")
        self.assert_blocked(r, "can't tell whether")

    def test_unreadable_origin_default_blocks_the_old_rule(self):   # B8 on a record without a snapshot
        """git exits 128 on an unreadable origin/HEAD: the old rule's base lookup must block, not fall back to main."""
        r = task(repo_with_dev())
        drop_snapshot(r)
        r.git("update-ref", "refs/remotes/origin/main", "main")
        r.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        gitdir = Path(r.git("rev-parse", "--absolute-git-dir").stdout.strip())
        (gitdir / "refs" / "remotes" / "origin" / "HEAD").chmod(0)
        self.assert_blocked(r, "can't read origin's default branch")

    def test_merge_base_failure_raises_not_falls_back(self):   # B8: the old rule's merge-base, real git
        """git exits 128 on a base it can't read; only its exit 1 means "no common commit" (root-commit fallback)."""
        r = repo_with_dev()
        mod = kit().behaviours_module()[0]
        with self.assertRaisesRegex(RuntimeError, "can't find the merge-base with nowhere"):
            mod.changed_tests(r.path, "nowhere")
        r.git("checkout", "-q", "--orphan", "alone")
        r.commit(".")
        r.write_file("tests/test_alone.py", "# alone\n")
        changed, _, note = mod.changed_tests(r.path, "dev")   # unrelated histories: exit 1, the fallback
        self.assertIn("no merge-base with dev", note)
        self.assertIn("tests/test_alone.py", changed)


class SnapshotFailed(Blocked, unittest.TestCase):
    def test_snapshot_failure_at_approval_blocks(self):   # B8
        r = repo_with_dev()
        on_branch(r, "task")
        r.write_behaviours()
        r.hook("post-tool", r.edit(r.rel_work("INTENT.md")), env={"INTENT_BEHAVIOURS_MODULE": "nonexistent"})
        self.assertIn("error", lock(r)["tests_start"])
        self.assert_blocked(r, "no test snapshot was taken")


class BadGuardBase(Blocked, unittest.TestCase):
    def test_unresolvable_guard_base_blocks(self):   # B8
        for value, cause in (("nowhere", "is not a commit or branch"), ("", "names no commit or branch"),
                             ("--all", "names no commit or branch"), ("tree", "is not a commit or branch")):
            r = task(repo_with_dev())
            if value == "tree":   # an object that exists but isn't a commit
                value = r.git("rev-parse", "HEAD^{tree}").stdout.strip()
            r.write_behaviours(cover=False, extra="")
            text = (r.work / "INTENT.md").read_text().replace("Status: active", f"Status: active\nGuard base: {value}")
            (r.work / "INTENT.md").write_text(text)
            r.approve()
            self.assert_blocked(r, cause)

    def test_guard_base_without_common_history_blocks(self):   # B8: not a silent root-commit comparison
        r = repo_with_dev()
        r.git("checkout", "-q", "--orphan", "elsewhere")
        r.commit(".")   # a history of its own: no commit in common with dev
        r = task(r, start="dev")
        r.write_behaviours(cover=False, extra="")
        text = (r.work / "INTENT.md").read_text().replace("Status: active", "Status: active\nGuard base: elsewhere")
        (r.work / "INTENT.md").write_text(text)
        r.approve()
        self.assert_blocked(r, "no common commit")


class GuardBase(unittest.TestCase):
    def test_guard_base_line_replaces_a_broken_snapshot(self):   # B9
        r = task(repo_with_dev())
        data = lock(r)
        data["tests_start"] = {"error": "lost"}
        set_lock(r, data)
        text = (r.work / "INTENT.md").read_text().replace("Status: active", "Status: active\nGuard base: dev")
        (r.work / "INTENT.md").write_text(text)
        r.approve()
        res = finish(r)
        self.assertEqual(res.returncode, 0, res.stdout)   # dev's test file isn't the task's
        self.assertIn("Guard base: dev", res.stdout)      # said in a note
        r.write_file("tests/test_task.py", "# the task's\n")
        r.commit(".")   # committed: only the merge-base with dev, not HEAD, still shows it
        res = finish(r)
        self.assertTrue(failing(res, "tests/test_task.py"), res.stdout)

    def test_guard_base_lints_clean(self):   # B9: a header line, not an unknown one
        r = task(repo_with_dev())
        text = (r.work / "INTENT.md").read_text().replace("Status: active", "Status: active\nGuard base: dev")
        (r.work / "INTENT.md").write_text(text)
        res = r.cli("lint")
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertNotIn("Guard", res.stdout)


class ApprovedBeforeSnapshots(unittest.TestCase):
    def test_old_record_keeps_todays_rule_with_a_note(self):   # B10
        r = task(repo_with_dev())
        drop_snapshot(r)
        res = r.check()
        self.assertTrue(failing(res, "tests/test_dev.py"), res.stdout)   # today's rule: merge-base with main
        self.assertTrue(any(l.startswith("•") and "no test snapshot from the approval" in l
                            and "merge-base with main" in l for l in res.stdout.splitlines()), res.stdout)


class OneAnswerPerCall(unittest.TestCase):
    def test_base_branch_asks_git_once_per_call(self):   # B11
        r = task(repo_with_dev())
        intent = kit()
        calls = []
        real = intent.git

        def counting(*args, **kw):
            calls.append(args)
            return real(*args, **kw)
        intent.git = counting
        try:
            ctx = intent.Ctx(str(r.path))
            self.assertEqual(intent.base_branch(ctx), "main")
            first = len(calls)
            self.assertGreater(first, 0)
            self.assertEqual(intent.base_branch(ctx), "main")
            self.assertEqual(len(calls), first)
            ctx.forget()
            self.assertEqual(intent.base_branch(ctx), "main")
            self.assertGreater(len(calls), first)
        finally:
            intent.git = real

    def test_cached_check_not_reused_after_a_merge_with_no_content_change(self):   # B11
        r = task(repo_with_dev())
        finish(r)
        self.assertEqual(r.hook("stop").returncode, 0)
        self.assertEqual(r.hook("stop").returncode, 0)
        self.assertEqual(events(r, "check")[-1]["how"], "reused")
        r.git("checkout", "-q", "dev")
        r.git("commit", "-q", "--allow-empty", "-m", "nothing")
        r.git("checkout", "-q", "task")
        r.git("merge", "-q", "--no-ff", "--no-edit", "dev")
        self.assertEqual(r.hook("stop").returncode, 0)
        self.assertEqual(events(r, "check")[-1]["how"], "ran")


class DocsSayIt(unittest.TestCase):
    def test_docs_describe_the_rule_its_limits_and_the_workaround_removal(self):   # B12
        readme = (ROOT / "README.md").read_text()
        guide = (ROOT / "docs" / "guide.md").read_text()
        limits = (ROOT / "docs" / "limitations.md").read_text()
        reference = (ROOT / "docs" / "reference.md").read_text()
        self.assertIn("the ones the task changed since its first approval (a snapshot Lodestar takes then)", readme)
        self.assertIn("merges and rebases of other branches don't count either", readme)
        for text in (guide, limits, reference):
            self.assertIn("Guard base:", text)

        def bullet(text, start):
            """The guide's or the limits' bullet that starts with this bold title, with its sub-bullets."""
            i = text.index(start)
            end = text.find("\n- **", i + 1)
            return text[i:] if end < 0 else text[i:end]

        rule = bullet(guide, "- **Every test file the task changed is guarded.**")
        self.assertIn("At the intent's first approval, Lodestar records the content of every test file", rule)
        cant = bullet(guide, "- **When the guard can't tell.**")
        for claim in ("fails `check` with the reason", "Your way out is a `Guard base:",
                      "A task approved before Lodestar took snapshots keeps the old rule",
                      "The `git remote set-head origin dev` workaround once needed for branches cut from `dev` is "
                      "no longer needed (undo it with `git remote set-head origin -a`)"):
            self.assertIn(claim, cant)
        snap = bullet(limits, "- **The test guard counts what changed since the first approval, from a local snapshot.**")
        for limit in ("A task change byte-identical to what a later merge or rebase brings in",
                      "An unnamed integration (a plain `git pull`, a merge committed after a conflict)",
                      "takes a new snapshot at its own approval",
                      "HEAD's reflog no longer reaches back to the approval",
                      "`check` fails rather than guess",
                      "A task approved before Lodestar took snapshots keeps the old rule, and `check` says so"):
            self.assertIn(limit, snap)
        self.assertNotIn("It compares with the merge-base with the base branch", limits)   # the old rule, gone
        roadmap = (ROOT / "ROADMAP.md").read_text()
        for item in ("**The base branch should be the one the PR targets**", "**Test guard base:**"):
            line = next(l for l in roadmap.splitlines() if item in l)
            self.assertTrue(line.startswith("- done"), line)
        memo = next(l for l in roadmap.splitlines() if "**Memoise per hook call**" in l)
        self.assertIn("Done for `base_branch`", memo)


if __name__ == "__main__":
    unittest.main()
