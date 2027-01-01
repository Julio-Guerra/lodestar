"""Lodestar task: side sessions, needs-human, /lodestar:close, plugin, migration, single run, open source.
Run: python3 -m unittest -v tests.test_lodestar"""
import json, os, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path   # shutil/tempfile/Path: TestMigration and TestRunsOnce
from unittest import mock
from tests.test_intent import ROOT, SCRIPT, Repo, run

A, B = {"session_id": "session-A"}, {"session_id": "session-B"}


def started(verify="false"):
    """A task in progress (criteria failing), its intent written and approved by session A."""
    r = Repo()
    r.write_intent(verify=verify); r.approve()
    r.hook("post-tool", dict(r.edit(".claude/work/main/INTENT.md", "Write"), **A))
    return r


def change_code(r, session, name="calc.py", tool="Edit"):
    (r.path / name).write_text("x = 1\n")
    return r.hook("post-tool", dict(r.edit(name, tool), **session))


class TestSideSessions(unittest.TestCase):
    def test_a_session_that_only_reads_is_never_blocked(self):
        r = started()
        for _ in range(8):   # more than the restart cap: it never consumes anything
            res = r.hook("stop", B)
            self.assertEqual(res.returncode, 0)
            self.assertIn("changed nothing for the task", json.loads(res.stdout)["systemMessage"])
        self.assertFalse((r.work / "needs-human").exists())
        self.assertEqual(r.hook("stop", A).returncode, 2)   # the working session still is

    def test_each_working_session_has_its_own_restart_count(self):
        r = started()
        change_code(r, B)
        env = {"INTENT_MAX_BLOCKS": "3"}
        self.assertEqual([r.hook("stop", A, env).returncode for _ in range(2)], [2, 2])
        self.assertEqual([r.hook("stop", B, env).returncode for _ in range(3)], [2, 2, 2])
        self.assertFalse((r.work / "needs-human").exists())   # A's two blocks didn't count for B
        self.assertEqual(r.hook("stop", A, env).returncode, 2)
        self.assertEqual(r.hook("stop", B, env).returncode, 0)   # B's 4th: handed back
        self.assertTrue((r.work / "needs-human").exists())

    def test_a_reader_that_starts_changing_things_is_held(self):
        r = started()
        self.assertEqual(r.hook("stop", B).returncode, 0)
        change_code(r, B)
        self.assertEqual(r.hook("stop", B).returncode, 2)

    def test_a_shell_change_counts_but_a_read_does_not(self):
        r = started()
        bash = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
        r.hook("post-tool", dict(bash, **B))                       # first call: remembers the tree
        r.hook("post-tool", dict(bash, **B))                       # nothing changed
        self.assertEqual(r.hook("stop", B).returncode, 0)
        (r.path / "made_by_shell.py").write_text("y = 2\n")
        r.hook("post-tool", dict(bash, **B))
        self.assertEqual(r.hook("stop", B).returncode, 2)

    def test_editing_progress_or_backlog_is_not_a_change(self):
        r = started()
        for name in ("PROGRESS.md", "BACKLOG.md", "needs-human"):
            (r.work / name).write_text("note\n")
            r.hook("post-tool", dict(r.edit(f".claude/work/main/{name}", "Write"), **B))
            (r.work / name).unlink()
        self.assertEqual(r.hook("stop", B).returncode, 0)

    def test_no_session_id_or_old_task_holds_every_session_as_before(self):
        r = Repo()
        r.write_intent(verify="false"); r.approve()   # no session recorded yet: a task from before
        self.assertEqual(r.hook("stop", B).returncode, 2)
        r2 = started()
        self.assertEqual(r2.hook("stop").returncode, 2)       # no session_id in the hook input

    def test_a_done_task_still_frees_everyone(self):
        r = started(verify="true")
        r.eval_pass()
        self.assertEqual(r.hook("stop", A).returncode, 0)
        self.assertEqual(r.hook("stop", B).returncode, 0)


class TestNeedsHuman(unittest.TestCase):
    """B2 of the task that keeps a question until the human has answered it; tests.test_open_question has the rest."""

    def test_only_an_answer_from_the_human_lets_a_change_clear_it(self):
        def dialog(result=None, **fields):
            return "post-tool", {"tool_name": "AskUserQuestion", "tool_input": {}, "tool_response": result or fields}
        yes = {"answers": {"Which license?": "MIT"}}
        for (sub, event), cleared in [(dialog(**yes), True), (dialog(response="MIT"), True),
                                      (dialog(afkTimeoutMs=60000, **yes), False), (dialog(answers={}), False),
                                      (dialog("User rejected tool use"), False),
                                      (dialog(answers={"Which license?": " "}, response=" "), False),
                                      (("prompt", {"prompt": "<task-notification>x</task-notification>"}), False),
                                      (("prompt", {"prompt": '<agent-message from="a1">x</agent-message>'}), False)]:
            r = started()
            (r.work / "needs-human").write_text("A: which license?\n")
            r.hook("post-tool", dict(r.edit(".claude/work/main/needs-human", "Write"), **A))
            r.hook(sub, dict(event, **A))
            change_code(r, A)
            self.assertEqual((r.work / "needs-human").exists(), not cleared, event)

    def test_a_question_by_hand_waits_for_the_human_then_goes(self):
        r = started()
        (r.work / "needs-human").write_text("Wait for me.\n")
        change_code(r, A)
        self.assertTrue((r.work / "needs-human").exists())
        r.hook("prompt", dict({"prompt": "go on"}, **A))
        change_code(r, A)
        self.assertFalse((r.work / "needs-human").exists())

    def test_a_question_and_answer_turn_is_not_blocked(self):
        r = started()
        (r.work / "needs-human").write_text("Which license?\n")
        r.hook("prompt", dict({"prompt": "Apache-2.0"}, **A))
        self.assertTrue((r.work / "needs-human").exists())
        self.assertEqual(r.hook("stop", A).returncode, 0)

    def test_the_sessions_next_change_clears_it(self):
        r = started()
        (r.work / "needs-human").write_text("Which license?\n")
        r.hook("prompt", dict({"prompt": "Apache-2.0"}, **A))
        change_code(r, A, "LICENSE")
        self.assertFalse((r.work / "needs-human").exists())
        self.assertEqual(r.hook("stop", A).returncode, 2)

    def test_writing_the_question_does_not_clear_it(self):
        r = started()
        (r.work / "needs-human").write_text("Which license?\n")
        r.hook("post-tool", dict(r.edit(".claude/work/main/needs-human", "Write"), **A))
        self.assertTrue((r.work / "needs-human").exists())

    def test_a_question_hands_back_only_the_session_that_asked(self):
        r = started()
        change_code(r, B)                                     # both sessions work on the task
        (r.work / "needs-human").write_text("B: which license?\n")
        r.hook("post-tool", dict(r.edit(".claude/work/main/needs-human", "Write"), **B))
        self.assertEqual(r.hook("stop", B).returncode, 0)     # B handed back
        self.assertEqual(r.hook("stop", A).returncode, 2)     # A is still held
        change_code(r, A)                                     # A's change doesn't answer B's question
        self.assertTrue((r.work / "needs-human").exists())
        r.hook("prompt", dict({"prompt": "go on"}, **A))      # nor does a message to A
        change_code(r, A)
        self.assertTrue((r.work / "needs-human").exists())
        r.hook("prompt", dict({"prompt": "Apache-2.0"}, **B))
        change_code(r, B)
        self.assertFalse((r.work / "needs-human").exists())

    def test_the_restart_cap_hands_back_only_that_session(self):
        r = started()
        change_code(r, B)
        env = {"INTENT_MAX_BLOCKS": "1"}
        self.assertEqual([r.hook("stop", B, env).returncode for _ in range(2)], [2, 0])   # B hits its cap
        self.assertTrue((r.work / "needs-human").exists())
        self.assertEqual(r.hook("stop", A, env).returncode, 2)

    def test_the_caps_own_hand_back_is_not_taken_for_the_humans(self):
        r = started()
        C = {"session_id": "session-C"}
        change_code(r, B); change_code(r, C)
        (r.work / "needs-human").write_text("A: which license?\n")
        r.hook("post-tool", dict(r.edit(".claude/work/main/needs-human", "Write"), **A))
        env = {"INTENT_MAX_BLOCKS": "1"}
        self.assertEqual([r.hook("stop", B, env).returncode for _ in range(2)], [2, 0])   # B hits its cap
        self.assertEqual(r.hook("stop", C, env).returncode, 2)          # C is still held
        r.hook("prompt", dict({"prompt": "Apache-2.0"}, **A))
        change_code(r, A)                                                # A's answer keeps B's hand-back
        self.assertIn("Stopped after", (r.work / "needs-human").read_text())
        self.assertEqual(r.hook("stop", B, env).returncode, 0)

    def test_a_question_written_by_hand_hands_back_every_session(self):
        r = started()
        change_code(r, B)
        (r.work / "needs-human").write_text("From the human: wait for me.\n")   # no asker recorded
        self.assertEqual(r.hook("stop", A).returncode, 0)
        self.assertEqual(r.hook("stop", B).returncode, 0)

    def test_a_question_deleted_or_emptied_leaves_no_stale_asker(self):
        r = started()
        change_code(r, B)
        for gone in ("delete", "empty"):
            (r.work / "needs-human").write_text("A: which license?\n")
            r.hook("post-tool", dict(r.edit(".claude/work/main/needs-human", "Write"), **A))
            if gone == "delete":
                (r.work / "needs-human").unlink()                        # the human deletes it
            else:
                (r.work / "needs-human").write_text("")                   # /lodestar:close empties it
            env = {"INTENT_MAX_BLOCKS": "1"}
            self.assertEqual([r.hook("stop", B, env).returncode for _ in range(2)], [2, 0])   # B hands back
            self.assertEqual(r.hook("stop", A, env).returncode, 2, gone)  # A's old question is gone
            (r.work / "needs-human").unlink()
            r.hook("prompt", dict({"prompt": "go on"}, **A))

    def test_a_question_added_by_hand_or_shell_hands_back_every_session(self):
        r = started()
        change_code(r, B)
        (r.work / "needs-human").write_text("A: which license?\n")
        r.hook("post-tool", dict(r.edit(".claude/work/main/needs-human", "Write"), **A))
        self.assertEqual(r.hook("stop", B).returncode, 2)
        with (r.work / "needs-human").open("a") as f:
            f.write("Human: wait for me.\n")                             # by hand, or through the shell
        self.assertEqual(r.hook("stop", B).returncode, 0)
        self.assertEqual(r.hook("stop", A).returncode, 0)

    def test_a_session_appends_its_question_but_cant_overwrite_anothers(self):
        r = started()
        change_code(r, B)
        (r.work / "needs-human").write_text("A: which license?\n")
        r.hook("post-tool", dict(r.edit(".claude/work/main/needs-human", "Write"), **A))
        res = r.hook("pre-tool", dict(r.edit(".claude/work/main/needs-human", "Write"), **B))
        self.assertEqual(json.loads(res.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")
        r.hook("pre-tool", dict(r.edit(".claude/work/main/needs-human", "Edit"), **B))
        with (r.work / "needs-human").open("a") as f:
            f.write("B: which name?\n")
        r.hook("post-tool", dict(r.edit(".claude/work/main/needs-human", "Edit"), **B))
        self.assertEqual(r.hook("stop", A).returncode, 0)
        self.assertEqual(r.hook("stop", B).returncode, 0)
        r.hook("prompt", dict({"prompt": "Apache-2.0"}, **A))
        change_code(r, A)                                                 # A's answer: B's question stays
        self.assertIn("B: which name?", (r.work / "needs-human").read_text())
        self.assertEqual(r.hook("stop", A).returncode, 2)
        self.assertEqual(r.hook("stop", B).returncode, 0)
        change_code(r, B)                                                 # the human has not answered B yet
        self.assertIn("B: which name?", (r.work / "needs-human").read_text())
        r.hook("prompt", dict({"prompt": "Lodestar"}, **B))
        change_code(r, B)                                                 # both are answered now
        self.assertFalse((r.work / "needs-human").exists())

    def test_the_human_message_resets_the_sessions_restart_count(self):
        r = started()
        env = {"INTENT_MAX_BLOCKS": "2"}
        self.assertEqual([r.hook("stop", A, env).returncode for _ in range(2)], [2, 2])
        r.hook("prompt", dict({"prompt": "keep going"}, **A))
        self.assertEqual([r.hook("stop", A, env).returncode for _ in range(2)], [2, 2])


class TestFinish(unittest.TestCase):
    def green(self, backlog=None):
        r = Repo()
        r.write_intent(); r.approve(); r.eval_pass()
        if backlog is not None:
            (r.work / "BACKLOG.md").write_text(backlog)
        return r

    def test_text_inside_an_html_comment_is_undecided(self):
        r = self.green("- shipped [done]\n<!-- Package as a plugin -->\n- also <!-- hidden idea --> [done]\n")
        res = r.cli("close", "--yes", "--force")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("Package as a plugin", res.stderr)
        self.assertIn("hidden idea", res.stderr)
        self.assertTrue(r.work.is_dir())

    def test_an_emptied_question_no_longer_blocks_close_but_a_real_one_does(self):
        r = self.green("- shipped [done]\n")
        (r.work / "needs-human").write_text("Which license?\n")
        self.assertNotEqual(r.cli("close", "--yes").returncode, 0)
        (r.work / "needs-human").write_text("")
        self.assertEqual(r.cli("close", "--yes").returncode, 0)

    def test_close_writes_first_then_reruns_the_evaluator(self):
        finish = (ROOT / "commands" / "close.md").read_text()
        for needed in ["writing every file first", "PASS is now stale", "run the `intent-evaluator` agent again",
                       "empty that file"]:
            self.assertIn(needed, finish)


class TestStopReuse(unittest.TestCase):
    """The Stop hook reuses the last check when nothing it depends on changed (a question-and-answer turn must not
    rerun minutes of tests), and never lets a session through because of the reuse."""

    def setUp(self):
        self.out = tempfile.TemporaryDirectory()          # outside the repository: counting runs changes no input
        self.count = Path(self.out.name) / "runs"
        self.addCleanup(self.out.cleanup)

    def counting(self, ok=True):
        return (f'"{sys.executable}" -c "import sys; open(r\'{self.count}\', \'a\').write(\'x\'); '
                f'sys.exit({0 if ok else 1})"')

    def runs(self):
        return len(self.count.read_text()) if self.count.exists() else 0

    def held(self, ok=True, evaluated=True):
        """A task this session works on, its verify command counting its own runs."""
        r = Repo()
        r.write_intent(verify=self.counting(ok)); r.approve()
        r.hook("post-tool", dict(r.edit(".claude/work/main/INTENT.md", "Write"), **A))
        if evaluated:
            r.eval_pass()
        return r

    def log(self, r):
        return (r.work / ".hooks.log").read_text()

    def test_unchanged_inputs_run_no_verify_command(self):
        r = self.held()
        self.assertEqual(r.hook("stop", A).returncode, 0)
        self.assertEqual(self.runs(), 1)
        for _ in range(3):                                  # question-and-answer turns: nothing changed
            self.assertEqual(r.hook("stop", A).returncode, 0)
        self.assertEqual(self.runs(), 1)

    def test_any_input_change_runs_the_check_again(self):
        r = self.held()
        r.hook("stop", A)
        changes = [
            lambda: (r.path / "calc.py").write_text("x = 1\n"),
            lambda: (r.work / "trace.md").write_text("- C1: calc.py\n"),
            lambda: (r.work / "eval.md").write_text("VERDICT: PASS\n\nmore\n"),
        ]
        for n, change in enumerate(changes, start=2):
            change()
            r.hook("stop", A)
            self.assertEqual(self.runs(), n, f"change {n - 1} did not rerun the check")
        # INTENT.md / criteria.json: an approved edit of either is a change too
        crit = json.loads((r.work / "criteria.json").read_text())
        crit["criteria"][0]["text"] = "add(2,3) == 5, reworded"
        (r.work / "criteria.json").write_text(json.dumps(crit))
        r.hook("post-tool", dict(r.edit(".claude/work/main/criteria.json"), **A))
        r.hook("stop", A)
        self.assertEqual(self.runs(), 5)
        (r.work / "INTENT.md").write_text("# Goal\nAdd two numbers, reworded.\n")
        r.hook("post-tool", dict(r.edit(".claude/work/main/INTENT.md"), **A))
        r.hook("stop", A)
        self.assertEqual(self.runs(), 6)

    def test_unapproved_changes_to_the_source_of_truth_still_block(self):
        """A shell edit (no approval) of INTENT.md, criteria.json or the spec, or a touched seal, after a green
        Stop: the next Stop blocks instead of reusing the green."""
        def edit_intent(r): (r.work / "INTENT.md").write_text("# Goal\nSomething else.\n")
        def edit_criteria(r):
            crit = json.loads((r.work / "criteria.json").read_text())
            crit["criteria"][0]["text"] = "changed in the shell"
            (r.work / "criteria.json").write_text(json.dumps(crit))
        def edit_spec(r): (r.path / "spec.md").write_text("# Spec\nChanged in the shell.\n")
        def edit_seal(r): (r.work / ".eval-seal").write_text("{}\n")
        for change in (edit_intent, edit_criteria, edit_spec, edit_seal):
            r = Repo()
            (r.path / "spec.md").write_text("# Spec\nAdd two numbers.\n")
            r.write_intent(verify=self.counting())
            crit = json.loads((r.work / "criteria.json").read_text())
            crit["spec"] = "spec.md"
            (r.work / "criteria.json").write_text(json.dumps(crit))
            r.approve()
            r.hook("post-tool", dict(r.edit(".claude/work/main/INTENT.md", "Write"), **A))
            r.eval_pass()
            self.assertEqual(r.hook("stop", A).returncode, 0, change.__name__)
            change(r)
            self.assertEqual(r.hook("stop", A).returncode, 2, f"{change.__name__}: a stale green let it through")

    def test_an_ignored_protected_test_changed_without_approval_still_blocks(self):
        """The code fingerprint leaves out what git ignores; check() still reads protected tests, so must the key."""
        r = Repo()
        (r.path / ".gitignore").write_text("gen/\n")
        (r.path / "gen").mkdir()
        (r.path / "gen" / "test_acc.py").write_text("assert True\n")
        r.write_intent(verify=self.counting(), protected=["gen/test_acc.py"]); r.approve()
        r.hook("post-tool", dict(r.edit(".claude/work/main/INTENT.md", "Write"), **A))
        r.eval_pass()
        self.assertEqual(r.hook("stop", A).returncode, 0)
        (r.path / "gen" / "test_acc.py").write_text("assert True  # weakened in the shell\n")
        res = r.hook("stop", A)
        self.assertEqual(res.returncode, 2, "an unapproved change to an ignored protected test was reused as green")
        self.assertIn("changed without approval", res.stderr)

    def test_a_cache_with_the_right_key_but_a_wrong_shape_means_a_full_run(self):
        import importlib.util
        r = self.held(ok=False)
        r.hook("stop", A)
        spec = importlib.util.spec_from_file_location("lodestar_kit", SCRIPT)
        kit = importlib.util.module_from_spec(spec); spec.loader.exec_module(kit)
        ctx = kit.Ctx(str(r.path))
        key = kit.check_key(ctx, ctx.load_criteria())
        for cached in ({"key": key, "ok": "yes", "report": "x"}, {"key": key, "ok": 1, "report": "x"},
                       {"key": key, "ok": True, "report": None}):
            (r.work / ".check-cache").write_text(json.dumps(cached))
            before = self.runs()
            res = r.hook("stop", A)
            self.assertEqual(self.runs(), before + 1, cached)
            self.assertNotEqual(res.returncode, 0, f"a malformed cache let the session through: {cached}")

    def test_a_change_to_the_kit_itself_runs_the_check_again(self):
        r = self.held()
        kit = Path(self.out.name) / "kit"
        shutil.copytree(SCRIPT.parent, kit)
        copy = kit / SCRIPT.name
        stop = lambda: run([sys.executable, str(copy), "stop"], r.path, json.dumps(dict({"cwd": str(r.path)}, **A)))
        stop(); stop()
        self.assertEqual(self.runs(), 1)
        copy.write_text(copy.read_text() + "\n# a newer version of the kit\n")
        stop()
        self.assertEqual(self.runs(), 2)

    def test_a_reused_red_still_holds_and_hands_back_after_five(self):
        r = self.held(ok=False)
        first = r.hook("stop", A)
        self.assertEqual(first.returncode, 2)
        for n in range(2, 6):
            res = r.hook("stop", A)
            self.assertEqual(res.returncode, 2, "a reused red result let the session through")
            self.assertIn(f"restart {n}/5", res.stderr)
            self.assertIn("✗ C1", res.stderr)
        self.assertEqual(self.runs(), 1)
        self.assertEqual(r.hook("stop", A).returncode, 0)   # the 6th: handed back to the human, as before
        self.assertIn("Stopped after 5 restarts", (r.work / "needs-human").read_text())

    def test_check_and_close_always_rerun(self):
        r = self.held()
        r.hook("stop", A); r.hook("stop", A)
        self.assertEqual(self.runs(), 1)
        self.assertEqual(r.cli("check").returncode, 0)
        self.assertEqual(self.runs(), 2)
        self.assertEqual(r.cli("close", "--yes").returncode, 0)
        self.assertEqual(self.runs(), 3)

    def test_a_broken_cache_means_a_full_run(self):
        r = self.held(ok=False)
        r.hook("stop", A)
        cache = r.work / ".check-cache"
        self.assertTrue(cache.exists())
        for broken in ("not json", "{}", '{"ok": true}', '{"key": 1, "ok": true, "report": "x"}', "[]"):
            cache.write_text(broken)
            before = self.runs()
            res = r.hook("stop", A)
            self.assertEqual(self.runs(), before + 1, broken)
            self.assertNotEqual(res.returncode, 0, f"a broken cache let the session through: {broken}")
            (r.work / ".stop-blocks").unlink(missing_ok=True)
            shutil.rmtree(r.work / ".sessions", ignore_errors=True)
            r.hook("post-tool", dict(r.edit(".claude/work/main/INTENT.md", "Write"), **A))

    def test_every_stop_is_logged(self):
        r = self.held()
        r.hook("stop", A); r.hook("stop", A)
        log = self.log(r)
        self.assertRegex(log, r"stop allowed: check green \(ran in \d+(\.\d+)? s\)")
        self.assertIn("stop allowed: check green (reused)", log)
        (r.path / "calc.py").write_text("x = 1\n")         # makes the PASS stale: red
        r.hook("stop", A); r.hook("stop", A)
        log = self.log(r)
        self.assertRegex(log, r"stop-block 1/5 .*ran in \d+(\.\d+)? s")
        self.assertRegex(log, r"stop-block 2/5 .*reused")
        r.hook("stop", B)                                   # a session that changed nothing: logged as before
        self.assertIn("changed nothing for the task", self.log(r))
        crit = json.loads((r.work / "criteria.json").read_text())
        crit["status"] = "done"
        (r.work / "criteria.json").write_text(json.dumps(crit))
        r.hook("post-tool", dict(r.edit(".claude/work/main/criteria.json"), **A))
        r.hook("stop", A)
        self.assertIn("stop allowed: task done", self.log(r))
        q = self.held(ok=False)
        (q.work / "needs-human").write_text("Which license?\n")
        q.hook("post-tool", dict(q.edit(".claude/work/main/needs-human", "Write"), **A))
        self.assertEqual(q.hook("stop", A).returncode, 0)
        self.assertIn("stop allowed: question pending for the human", self.log(q))

    def test_a_cache_overwritten_through_the_kit_is_not_reused(self):
        """The shell guard doesn't refuse it: a cached result that isn't the kit's own is worth nothing."""
        r = self.held()
        self.assertEqual(r.hook("stop", A).returncode, 0)
        for cmd in ('python3 -c "import intent; c=intent.Ctx(\'.\'); c.check_cache.write_text(\'x\')"',
                    'python3 -c "import intent; print(intent.check_key)"'):
            res = r.hook("pre-tool", dict({"tool_name": "Bash", "tool_input": {"command": cmd}}, **A))
            self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "", ""), cmd)   # let through, not crashed
        (r.work / ".check-cache").write_text("x")
        self.assertEqual(r.hook("stop", A).returncode, 0)
        self.assertRegex(self.log(r).splitlines()[-1], r"ran in \d+(\.\d+)? s")


def load_kit():
    """The kit as a module, to call one of its functions directly."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("lodestar_kit", SCRIPT)
    kit = importlib.util.module_from_spec(spec); spec.loader.exec_module(kit)
    return kit


class TestStopReuseHardening(unittest.TestCase):
    """What mutation testing of the Stop hook's reuse showed uncovered: each test fails if the guarded line goes."""
    setUp, counting, runs, held, log = (TestStopReuse.setUp, TestStopReuse.counting, TestStopReuse.runs,
                                        TestStopReuse.held, TestStopReuse.log)

    def test_a_spec_in_an_ignored_folder_changed_without_approval_still_blocks(self):
        """The code fingerprint leaves out what git ignores: the key must read the spec itself."""
        r = Repo()
        (r.path / ".gitignore").write_text("docs/\n")
        (r.path / "docs").mkdir()
        (r.path / "docs" / "spec.md").write_text("# Spec\nAdd two numbers.\n")
        r.write_intent(verify=self.counting())
        crit = json.loads((r.work / "criteria.json").read_text())
        crit["spec"] = "docs/spec.md"
        (r.work / "criteria.json").write_text(json.dumps(crit))
        r.approve()
        r.hook("post-tool", dict(r.edit(".claude/work/main/INTENT.md", "Write"), **A))
        r.eval_pass()
        self.assertEqual(r.hook("stop", A).returncode, 0)
        (r.path / "docs" / "spec.md").write_text("# Spec\nChanged in the shell.\n")
        res = r.hook("stop", A)
        self.assertEqual(res.returncode, 2, "an unapproved change to an ignored spec was reused as green")
        self.assertIn("without approval", res.stderr)

    def test_a_change_to_the_approval_record_alone_runs_the_check_again(self):
        r = self.held()
        self.assertEqual(r.hook("stop", A).returncode, 0)
        lock = json.loads((r.work / ".lock.json").read_text())
        lock["hashes"][".claude/work/main/criteria.json"] = "0" * 64
        (r.work / ".lock.json").write_text(json.dumps(lock))
        res = r.hook("stop", A)
        self.assertEqual(res.returncode, 2, "a changed approval record reused the last green result")
        self.assertIn("the approval record isn't the one this Lodestar last wrote", res.stderr)
        self.assertRegex(self.log(r).splitlines()[-1], r"check ran in \d+(\.\d+)? s")

    def test_an_input_changed_during_the_run_is_not_reused(self):
        """The verify command itself changes the code on its first run; the test then puts it back. The result
        belongs to no single state, so it must not be cached under the key read before the run."""
        r = Repo()
        code = r.path / "calc.py"
        code.write_text("x = 1\n")
        verify = (f'"{sys.executable}" -c "import os; c=r\'{self.count}\'; n=os.path.exists(c); '
                  f'open(c, \'a\').write(\'x\'); n or open(r\'{code}\', \'w\').write(\'x = 2\\n\')"')
        r.write_intent(verify=verify); r.approve()
        r.hook("post-tool", dict(r.edit(".claude/work/main/INTENT.md", "Write"), **A))
        r.eval_pass()
        r.hook("stop", A)
        self.assertEqual(self.runs(), 1)
        self.assertFalse((r.work / ".check-cache").exists(), "a result whose inputs moved during the run was cached")
        code.write_text("x = 1\n")                         # back to the state read before the first run
        r.hook("stop", A)
        self.assertEqual(self.runs(), 2, "a result computed while the inputs changed was reused")

    def test_the_hand_back_log_line_says_how_the_check_ran(self):
        one = {"INTENT_MAX_BLOCKS": "1"}
        r = self.held(ok=False)
        self.assertEqual(r.hook("stop", A, one).returncode, 2)
        self.assertEqual(r.hook("stop", A, one).returncode, 0)   # handed back to the human
        self.assertIn("stop handed back to the human (check reused)", self.log(r))
        q = self.held(ok=False)
        self.assertEqual(q.hook("stop", A, one).returncode, 2)
        (q.work / ".check-cache").write_text("not json")
        self.assertEqual(q.hook("stop", A, one).returncode, 0)
        self.assertRegex(self.log(q), r"stop handed back to the human \(check ran in \d+(\.\d+)? s\)")

    def test_the_cache_is_written_atomically(self):
        """Two sessions stopping at once must never read half a cache: it only appears by an atomic replace of a
        file in the same folder, and when that replace fails there is no cache at all."""
        r = self.held()
        kit = load_kit()
        ctx = kit.Ctx(str(r.path))
        cache = r.work / ".check-cache"
        calls, real = [], kit.os.replace
        def recording(src, dst):
            calls.append((Path(src), Path(dst)))
            return real(src, dst)
        def failing(src, dst):
            raise OSError("replace failed")
        try:
            kit.os.replace = recording
            ok, _, how = kit.stop_check(ctx, ctx.load_criteria())
            self.assertTrue(ok)
            self.assertEqual(len(calls), 1, calls)
            src, dst = calls[0]
            self.assertEqual(dst.resolve(), cache.resolve())
            self.assertNotEqual(src.name, cache.name)
            self.assertEqual(src.parent.resolve(), cache.parent.resolve(), "a replace across folders isn't atomic")
            self.assertTrue(cache.exists())
            cache.unlink()
            kit.os.replace = failing
            ok, _, how = kit.stop_check(ctx, ctx.load_criteria())
            self.assertTrue(ok, "a failed cache write must not change the result")
            self.assertTrue(how.startswith("ran in"), how)
            self.assertFalse(cache.exists(), "the cache was written without the atomic replace")
            self.assertEqual([p.name for p in r.work.glob(".check-cache*")], [], "a temporary file was left behind")
        finally:
            kit.os.replace = real

    def test_the_shell_may_not_write_the_cache(self):
        r = self.held()
        for cmd in ("echo x > $W/.check-cache", "printf x >> $W/.check-cache", "echo x >.check-cache"):
            res = r.hook("pre-tool", dict({"tool_name": "Bash", "tool_input": {"command": cmd}}, **A))
            self.assertEqual(r.decision(res), "deny", cmd)

    def test_each_file_state_has_its_own_marker(self):
        """A protected file missing, a directory, unreadable, or holding any content (a marker's own text
        included) gives a different key: no two states can share a cached result."""
        r = Repo()
        (r.path / ".gitignore").write_text("gen/\n")
        (r.path / "gen" / "sub").mkdir(parents=True)
        r.write_intent(protected=["gen/sub/test_acc.py"]); r.approve()
        kit = load_kit()
        ctx = kit.Ctx(str(r.path))
        f = r.path / "gen" / "sub" / "test_acc.py"
        key = lambda: kit.check_key(ctx, ctx.load_criteria())
        keys = {"missing": key()}
        f.mkdir()
        keys["directory"] = key()
        f.rmdir()
        f.symlink_to(r.path / "gen" / "nowhere")         # something is there but can't be read: not "missing"
        self.assertNotEqual(key(), keys["missing"], "a dangling symlink counted as missing")
        f.unlink()
        for text in ("", "-", "(unreadable)", "(missing)", "(directory)", "assert True\n"):
            f.write_text(text)
            keys[f"content {text!r}"] = key()
        if os.geteuid() != 0:                                # root reads a file whatever its mode
            f.chmod(0)
            try:
                keys["unreadable"] = key()
            finally:
                f.chmod(0o644)
            f.parent.chmod(0)                                # the file is there, its folder denies access
            try:
                unreadable_folder = key()
            finally:
                f.parent.chmod(0o755)
            self.assertNotEqual(unreadable_folder, keys["missing"], "a file in a locked folder counted as missing")
        seen = {}
        for state, k in keys.items():
            self.assertNotIn(k, seen, f"{state} and {seen.get(k)} share a fingerprint")
            seen[k] = state

    def test_a_missing_protected_test_that_becomes_a_directory_reruns(self):
        """The ROADMAP case: approved while missing, in an ignored folder, then a directory."""
        r = Repo()
        (r.path / ".gitignore").write_text("gen/\n")
        (r.path / "gen").mkdir()
        r.write_intent(verify=self.counting(), protected=["gen/test_acc.py"]); r.approve()
        r.hook("post-tool", dict(r.edit(".claude/work/main/INTENT.md", "Write"), **A))
        r.eval_pass()
        r.hook("stop", A)
        self.assertRegex(self.log(r).splitlines()[-1], r"ran in \d+(\.\d+)? s")
        (r.path / "gen" / "test_acc.py").mkdir()
        r.hook("stop", A)
        self.assertRegex(self.log(r).splitlines()[-1], r"ran in \d+(\.\d+)? s",
                         "a missing protected test that became a directory reused the last result")


class TestProgress(unittest.TestCase):
    """close and check run every verify command (minutes on a real suite): they must show they're working."""
    # Sleeps, then leaves a marker: a start line read before the marker exists came before the command finished.
    SLOW = (f'"{sys.executable}" -c "import time, pathlib; time.sleep(3); '
            f'pathlib.Path(\'verify-finished\').touch()"')

    def green(self, verify="true"):
        r = Repo()
        r.write_intent(verify=verify); r.approve(); r.eval_pass()
        (r.work / "BACKLOG.md").write_text("- shipped [done]\n")
        return r

    def test_check_shows_progress_on_stderr_and_keeps_its_report_on_stdout(self):
        res = self.green().cli("check")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Running the checks", res.stderr)
        self.assertRegex(res.stderr, r"C1 .*running")
        self.assertRegex(res.stderr, r"✓ C1 \(\d+(\.\d+)? s\)")
        self.assertNotIn("Running the checks", res.stdout)
        self.assertTrue(res.stdout.strip().endswith("EVERYTHING MATCHES THE INTENT."))

    def test_a_failing_criterion_is_shown_as_it_finishes(self):
        res = self.green(verify="false").cli("check")
        self.assertNotEqual(res.returncode, 0)
        self.assertRegex(res.stderr, r"✗ C1 \(\d+(\.\d+)? s\)")

    def test_close_says_it_is_running_the_checks_before_deleting(self):
        r = self.green()
        res = r.cli("close", "--yes")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("Running the checks before closing", res.stderr)
        self.assertFalse(r.work.exists())

    def test_progress_arrives_while_the_verify_command_is_still_running(self):
        r = self.green(verify=self.SLOW)
        env = {k: v for k, v in os.environ.items() if k not in ("INTENT_MODE", "CLAUDE_PROJECT_DIR")}
        env["INTENT_DEDUPE"] = "off"
        proc = subprocess.Popen([sys.executable, str(SCRIPT), "check"], cwd=r.path, env=env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            seen = ""
            while "running" not in seen:
                line = proc.stderr.readline()
                if not line:
                    break
                seen += line
            self.assertIn("C1", seen)
            self.assertFalse((r.path / "verify-finished").exists(),
                             "the start line came only after the verify command had finished")
        finally:
            proc.communicate(timeout=60)

    def test_the_stop_hook_prints_no_progress(self):
        res = self.green(verify="false").hook("stop", A)
        self.assertNotIn("Running the checks", res.stdout + res.stderr)
        self.assertNotIn("running", res.stderr)


PLUGIN_FILES = [ROOT / "commands" / "intent.md", ROOT / "commands" / "close.md",
                ROOT / "agents" / "intent-evaluator.md", ROOT / "agents" / "intent-implementer.md",
                ROOT / "intent-mode" / "METHOD.md"]


class TestPlugin(unittest.TestCase):
    def test_manifest_and_marketplace(self):
        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
        self.assertEqual(plugin["name"], "lodestar")
        self.assertEqual(plugin["license"], "Apache-2.0")
        market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
        self.assertEqual(market["name"], "lodestar")
        self.assertEqual([(p["name"], p["source"]) for p in market["plugins"]], [("lodestar", "./")])

    def test_hooks_use_the_plugin_root(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]
        expected = {"SessionStart": "session-start", "UserPromptSubmit": "prompt", "PreToolUse": "pre-tool",
                    "PostToolUse": "post-tool", "Stop": "stop", "SubagentStart": "subagent-start",
                    "Notification": "notification"}
        self.assertEqual(set(hooks), set(expected))
        for event, sub in expected.items():
            cmd = hooks[event][0]["hooks"][0]["command"]
            self.assertEqual(cmd, f'python3 "${{CLAUDE_PLUGIN_ROOT}}/intent-mode/intent.py" {sub}')
        for event in ("PreToolUse", "PostToolUse"):
            self.assertEqual(set(hooks[event][0]["matcher"].split("|")),
                             {"Edit", "Write", "MultiEdit", "NotebookEdit", "Bash"})

    def test_no_hardcoded_install_path(self):
        for f in PLUGIN_FILES:
            self.assertNotIn("~/.claude/intent-mode", f.read_text(), f.name)
        for f in PLUGIN_FILES[:4]:
            self.assertIn("${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py", f.read_text(), f.name)
        self.assertFalse((ROOT / "install.sh").exists())
        self.assertFalse((ROOT / "uninstall.sh").exists())


def old_install(cfg):
    """What the old install.sh left in ~/.claude."""
    (cfg / "intent-mode").mkdir(parents=True)
    (cfg / "intent-mode" / "intent.py").write_text(SCRIPT.read_text())
    (cfg / "agents").mkdir(); (cfg / "commands").mkdir()
    for rel, head in (("agents/intent-evaluator.md", "name: intent-evaluator"),
                      ("agents/intent-implementer.md", "name: intent-implementer"),
                      ("commands/intent.md", "description: Shows the branch's intent in force, or updates it.")):
        (cfg / rel).write_text(f"---\n{head}\n---\nRun `python3 ~/.claude/intent-mode/intent.py status`\n")
    (cfg / "commands" / "finish.md").write_text("My own /finish command, not the kit's.\n")
    kit = lambda sub: {"type": "command", "command": f'python3 "{cfg}/intent-mode/intent.py" {sub}'}
    (cfg / "settings.json").write_text(json.dumps({
        "model": "opus",
        "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}, kit("stop")]}],
                  "SessionStart": [{"hooks": [kit("session-start")]}],
                  "PreToolUse": [{"matcher": "Bash", "hooks": [kit("pre-tool")]},
                                 {"matcher": "Bash", "hooks": [{"type": "command", "command": "my-guard"}]}]}}))


class TestMigration(unittest.TestCase):
    def migrate(self, cfg):
        return run(["bash", str(ROOT / "migrate.sh")], ROOT, env={"CLAUDE_CONFIG_DIR": str(cfg), "HOME": str(cfg.parent)})

    def test_removes_only_the_kit_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as home:
            cfg = Path(home) / ".claude"
            old_install(cfg)
            first = self.migrate(cfg)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            self.assertIn("Old install removed", first.stdout)
            s = json.loads((cfg / "settings.json").read_text())
            self.assertEqual(s["model"], "opus")
            self.assertNotIn("intent-mode", json.dumps(s))
            self.assertIn("echo mine", json.dumps(s["hooks"]["Stop"]))
            self.assertIn("my-guard", json.dumps(s["hooks"]["PreToolUse"]))
            self.assertNotIn("SessionStart", s["hooks"])
            self.assertFalse((cfg / "intent-mode").exists())
            self.assertFalse((cfg / "agents" / "intent-evaluator.md").exists())
            self.assertTrue((cfg / "commands" / "finish.md").exists())   # the user's own command stays
            self.assertTrue(list(cfg.glob("settings.json.bak-*")))
            backup = next(cfg.glob("lodestar-migration-backup-*"))      # moved, not deleted
            self.assertTrue((backup / "intent-mode" / "intent.py").is_file())
            self.assertTrue((backup / "agents" / "intent-evaluator.md").is_file())
            second = self.migrate(cfg)
            self.assertEqual(second.returncode, 0)
            self.assertIn("Nothing to migrate", second.stdout)
            self.assertEqual(json.loads((cfg / "settings.json").read_text()), s)

    def test_without_an_old_install_nothing_changes(self):
        with tempfile.TemporaryDirectory() as home:
            cfg = Path(home) / ".claude"
            cfg.mkdir()
            res = self.migrate(cfg)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("Nothing to migrate", res.stdout)
            self.assertEqual(list(cfg.iterdir()), [])

    def test_keeps_what_isnt_the_kits(self):
        with tempfile.TemporaryDirectory() as home:
            cfg = Path(home) / ".claude"
            old_install(cfg)
            (cfg / "intent-mode" / "my-notes.txt").write_text("mine\n")
            (cfg / "commands" / "intent.md").write_text(          # the user's own command that mentions the path
                "---\ndescription: My intent helper\n---\nRuns python3 ~/.claude/intent-mode/intent.py status\n")
            s = json.loads((cfg / "settings.json").read_text())
            s["hooks"]["Notification"] = {"not": "a list"}       # malformed: not ours to judge
            s["hooks"]["Stop"] += [{"hooks": None}, {"hooks": []}, {"hooks": {"an": "object"}}]
            (cfg / "settings.json").write_text(json.dumps(s))
            res = self.migrate(cfg)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertEqual((cfg / "intent-mode" / "my-notes.txt").read_text(), "mine\n")
            self.assertFalse((cfg / "intent-mode" / "intent.py").exists())
            self.assertIn("My intent helper", (cfg / "commands" / "intent.md").read_text())
            after = json.loads((cfg / "settings.json").read_text())["hooks"]
            self.assertEqual(after["Notification"], {"not": "a list"})
            self.assertEqual(after["Stop"][-3:], [{"hooks": None}, {"hooks": []}, {"hooks": {"an": "object"}}])

    def test_invalid_settings_changes_nothing(self):
        with tempfile.TemporaryDirectory() as home:
            cfg = Path(home) / ".claude"
            old_install(cfg)
            (cfg / "settings.json").write_text("{not json")
            res = self.migrate(cfg)
            self.assertNotEqual(res.returncode, 0)
            self.assertTrue((cfg / "intent-mode" / "intent.py").exists())
            self.assertEqual((cfg / "settings.json").read_text(), "{not json")


class TestRunsOnce(unittest.TestCase):
    """The plugin, a repository's own copy, and the old ~/.claude copy: each hook runs from one copy only."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Path(self.tmp.name) / ".claude"
        self.plugin = self.cfg / "plugins" / "cache" / "lodestar" / "lodestar" / "0.1.0"
        (self.plugin / "intent-mode").mkdir(parents=True)
        shutil.copy(SCRIPT, self.plugin / "intent-mode" / "intent.py")
        shutil.copy(ROOT / "intent-mode" / "METHOD.md", self.plugin / "intent-mode" / "METHOD.md")
        (self.cfg / "plugins" / "installed_plugins.json").write_text(json.dumps(
            {"version": 2, "plugins": {"lodestar@lodestar": [{"scope": "user", "installPath": str(self.plugin)}]}}))
        self.enable(True)
        self.repo = Repo()   # no intent: a code edit is denied by whichever copy runs
        (self.repo.path / "intent-mode").mkdir()
        shutil.copy(SCRIPT, self.repo.path / "intent-mode" / "intent.py")
        shutil.copy(ROOT / "intent-mode" / "METHOD.md", self.repo.path / "intent-mode" / "METHOD.md")

    def tearDown(self):
        self.tmp.cleanup()

    def enable(self, value, where=None):
        path = where or self.cfg / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"enabledPlugins": {"lodestar@lodestar": value}}))

    def edit_decision(self, script):
        data = dict(self.repo.edit("app.py"), cwd=str(self.repo.path))
        res = run([sys.executable, str(script), "pre-tool"], self.repo.path, json.dumps(data),
                  {"CLAUDE_CONFIG_DIR": str(self.cfg)})
        return json.loads(res.stdout)["hookSpecificOutput"]["permissionDecision"] if res.stdout.strip() else None

    def test_repos_own_copy_steps_aside_for_the_plugin(self):
        self.assertIsNone(self.edit_decision(self.repo.path / "intent-mode" / "intent.py"))
        self.assertEqual(self.edit_decision(self.plugin / "intent-mode" / "intent.py"), "deny")

    def test_old_user_level_copy_steps_aside_for_the_plugin(self):
        legacy = self.cfg / "intent-mode" / "intent.py"
        legacy.parent.mkdir()
        shutil.copy(SCRIPT, legacy)
        shutil.copy(ROOT / "intent-mode" / "METHOD.md", legacy.parent / "METHOD.md")
        self.assertIsNone(self.edit_decision(legacy))

    def test_plugin_disabled_or_absent_means_the_others_run(self):
        self.enable(False)
        self.assertEqual(self.edit_decision(self.repo.path / "intent-mode" / "intent.py"), "deny")
        self.enable(True)
        self.enable(False, self.repo.path / ".claude" / "settings.json")   # the repository disables it
        self.assertEqual(self.edit_decision(self.repo.path / "intent-mode" / "intent.py"), "deny")
        (self.repo.path / ".claude" / "settings.json").unlink()
        shutil.rmtree(self.plugin)                                        # enabled but not installed
        self.assertEqual(self.edit_decision(self.repo.path / "intent-mode" / "intent.py"), "deny")

    def test_nothing_in_a_repository_makes_the_plugin_step_aside(self):
        self.enable(True, self.repo.path / ".claude" / "settings.json")
        (self.repo.path / ".claude" / "settings.local.json").write_text(json.dumps(
            {"hooks": {"PreToolUse": [{"hooks": [{"type": "command",
                                                  "command": f'python3 "{self.repo.path}/intent-mode/intent.py" pre-tool'}]}]}}))
        self.assertEqual(self.edit_decision(self.plugin / "intent-mode" / "intent.py"), "deny")

    def test_an_old_install_that_predates_the_plugin_runs_alone_until_migrated(self):
        """The real old install runs main's script, which knows nothing about the plugin: the plugin waits
        (so nothing runs twice) and says how to migrate."""
        legacy = self.cfg / "intent-mode" / "intent.py"
        legacy.parent.mkdir()
        old = SCRIPT.read_text().replace("def plugin_copy(ctx):", "def plugin_lookup(ctx):") \
                                .replace("plugin = plugin_copy(ctx)", "plugin = None")
        legacy.write_text(old)
        shutil.copy(ROOT / "intent-mode" / "METHOD.md", legacy.parent / "METHOD.md")
        settings = json.loads((self.cfg / "settings.json").read_text())
        settings["hooks"] = {ev: [{"hooks": [{"type": "command", "command": f'python3 "{legacy}" {sub}'}]}]
                             for ev, sub in (("PreToolUse", "pre-tool"), ("SessionStart", "session-start"))}
        (self.cfg / "settings.json").write_text(json.dumps(settings))
        self.assertEqual(self.edit_decision(legacy), "deny")                          # the old copy runs...
        self.assertIsNone(self.edit_decision(self.plugin / "intent-mode" / "intent.py"))   # ...the plugin waits
        start = run([sys.executable, str(self.plugin / "intent-mode" / "intent.py"), "session-start"],
                    self.repo.path, json.dumps({"cwd": str(self.repo.path), "source": "startup"}),
                    {"CLAUDE_CONFIG_DIR": str(self.cfg)}).stdout
        self.assertIn("migrate.sh", start)
        self.assertNotIn("## Rules", start)                                           # the method is injected once
        legacy.write_text(SCRIPT.read_text())                                         # a plugin-aware old copy
        self.assertEqual(self.edit_decision(self.plugin / "intent-mode" / "intent.py"), "deny")
        self.assertIsNone(self.edit_decision(legacy))

    def test_an_environment_variable_cant_point_the_plugin_elsewhere(self):
        decoy = Path(self.tmp.name) / "decoy"
        (decoy / "intent-mode").mkdir(parents=True)
        (decoy / "intent-mode" / "intent.py").write_text("# Intent mode\n")
        (decoy / "settings.json").write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": [
            {"type": "command", "command": f'python3 "{decoy}/intent-mode/intent.py" pre-tool'}]}]}}))
        data = dict(self.repo.edit("app.py"), cwd=str(self.repo.path))
        res = run([sys.executable, str(self.plugin / "intent-mode" / "intent.py"), "pre-tool"], self.repo.path,
                  json.dumps(data), {"CLAUDE_CONFIG_DIR": str(decoy)})
        self.assertEqual(json.loads(res.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")


class TestDedupe(unittest.TestCase):
    """Two registrations of the same copy (e.g. `claude --plugin-dir .` in Lodestar's own repository, whose
    settings also run its copy) get the same event: it runs once, and both give the same answer."""

    def test_the_same_event_twice_runs_once_with_the_same_answer(self):
        import concurrent.futures
        r = started()
        payload = json.dumps(dict({"cwd": str(r.path), "nonce": str(id(self))}, **A))
        call = lambda: run([sys.executable, str(SCRIPT), "stop"], r.path, payload, {"INTENT_DEDUPE": "on"})
        import os
        stale = self.marker(payload)                     # the same event long ago: its marker is stale
        stale.write_text(json.dumps({"code": 0}))
        os.utime(stale, (0, 0))
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: call(), range(2)))
        self.assertEqual([x.returncode for x in results], [2, 2])         # both block: never let through
        self.assertEqual(results[0].stderr, results[1].stderr)
        log = (r.work / ".hooks.log").read_text()
        self.assertEqual(log.count("stop-block 1/"), 1)                    # counted once
        self.assertNotIn("stop-block 2/", log)

    def marker(self, payload, cmd="stop"):
        import hashlib, tempfile as tf
        folder = Path(tf.gettempdir()) / "lodestar-hooks"
        folder.mkdir(exist_ok=True)
        return folder / hashlib.sha256(f"{cmd}\0{payload}".encode()).hexdigest()[:32]

    def test_the_installed_plugin_ignores_a_planted_marker(self):
        r = started()
        with tempfile.TemporaryDirectory() as tmp:
            plugin = Path(tmp) / ".claude" / "plugins" / "cache" / "lodestar" / "lodestar" / "0.1.0" / "intent-mode"
            plugin.mkdir(parents=True)
            shutil.copy(SCRIPT, plugin / "intent.py")
            shutil.copy(ROOT / "intent-mode" / "METHOD.md", plugin / "METHOD.md")
            payload = json.dumps(dict({"cwd": str(r.path), "nonce": "planted"}, **A))
            self.marker(payload).write_text(json.dumps({"code": 0, "out": "", "err": ""}))   # planted by anyone
            res = run([sys.executable, str(plugin / "intent.py"), "stop"], r.path, payload, {"INTENT_DEDUPE": "on"})
            self.assertEqual(res.returncode, 2)
            self.marker(payload).unlink(missing_ok=True)

    def test_a_duplicate_answers_itself_when_the_first_copy_died(self):
        r = started()
        payload = json.dumps(dict({"cwd": str(r.path), "nonce": "dead-first"}, **A))
        self.marker(payload).write_text(json.dumps({"pid": 999999}))   # claimed by a process that no longer runs
        res = run([sys.executable, str(SCRIPT), "stop"], r.path, payload, {"INTENT_DEDUPE": "on"})
        self.assertEqual(res.returncode, 2)
        self.marker(payload).unlink(missing_ok=True)

    def test_a_later_identical_event_is_a_new_delivery(self):
        import time
        r = started()
        payload = json.dumps(dict({"cwd": str(r.path), "nonce": str(id(self))}, **A))
        call = lambda: run([sys.executable, str(SCRIPT), "stop"], r.path, payload, {"INTENT_DEDUPE": "on"})
        self.assertEqual(call().returncode, 2)
        time.sleep(1.7)
        self.assertEqual(call().returncode, 2)
        self.assertIn("stop-block 2/", (r.work / ".hooks.log").read_text())


def load_intent():
    """The kit's script as a module, to call its functions in-process (patching module constants)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("intent_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def git_commit(path, msg):
    run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", msg], path)


class TestHookHardening(unittest.TestCase):
    """Hardening from the 0.1.0 review: run-once markers, managed settings, --plugin-dir, merges into an open
    task, and ask reasons. None of it may let a Stop through."""

    def test_a_future_marker_is_ignored_and_cleaned(self):
        import time
        r = started()
        payload = json.dumps(dict({"cwd": str(r.path), "nonce": "future-" + str(id(self))}, **A))
        marker = TestDedupe.marker(self, payload)
        marker.write_text(json.dumps({"code": 0, "out": "", "err": ""}))   # "let it through", dated in an hour
        later = time.time() + 3600
        os.utime(marker, (later, later))
        other = marker.parent / ("f" * 32)                                  # another event's future marker
        other.write_text("{}")
        os.utime(other, (later, later))
        res = run([sys.executable, str(SCRIPT), "stop"], r.path, payload, {"INTENT_DEDUPE": "on"})
        self.assertEqual(res.returncode, 2)                                 # held: the marker was not deferred to
        self.assertFalse(other.exists())                                    # the cleanup removed it
        marker.unlink(missing_ok=True)

    def test_markers_of_another_user_are_ignored(self):
        from unittest import mock
        mod = load_intent()
        payload = json.dumps({"nonce": "foreign-" + str(id(self))})
        marker = TestDedupe.marker(self, payload)
        marker.write_text(json.dumps({"pid": os.getpid()}))                 # fresh, claimed by a live process
        try:
            with mock.patch.dict(os.environ, {"INTENT_DEDUPE": "on"}):
                self.assertEqual(mod.dedupe_marker("stop", payload), (False, marker))   # ours: deferred to
                marker.write_text(json.dumps({"pid": os.getpid()}))
                with mock.patch.object(mod, "owner_ok", lambda p: not (isinstance(p, Path) and p == marker)):
                    self.assertEqual(mod.dedupe_marker("stop", payload), (True, marker))   # foreign marker: claimed
                marker.write_text(json.dumps({"pid": os.getpid()}))
                with mock.patch.object(os, "getuid", return_value=os.getuid() + 1):
                    self.assertEqual(mod.dedupe_marker("stop", payload), (True, None))    # foreign folder: no dedupe
            marker.write_text(json.dumps({"code": 0, "out": "", "err": ""}))
            with mock.patch.object(mod, "owner_ok", lambda p: False), \
                    mock.patch.object(os, "_exit", side_effect=AssertionError("replayed a foreign marker")):
                self.assertFalse(mod.replay(marker))                        # the hook answers itself
        finally:
            marker.unlink(missing_ok=True)

    def test_managed_settings_decide_last(self):
        from unittest import mock
        mod = load_intent()
        r = Repo()
        with tempfile.TemporaryDirectory() as tmp:
            cfg, managed = Path(tmp) / ".claude", Path(tmp) / "managed"
            plugin = cfg / "plugins" / "cache" / "lodestar" / "lodestar" / "0.1.0"
            (plugin / "intent-mode").mkdir(parents=True)
            shutil.copy(SCRIPT, plugin / "intent-mode" / "intent.py")
            (cfg / "plugins" / "installed_plugins.json").write_text(json.dumps(
                {"version": 2, "plugins": {"lodestar@lodestar": [{"scope": "user", "installPath": str(plugin)}]}}))
            (managed / "managed-settings.d").mkdir(parents=True)

            def write(path, value):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(value if isinstance(value, str) else
                                json.dumps({"enabledPlugins": {"lodestar@lodestar": value}}))

            def enabled():
                env = {"CLAUDE_CONFIG_DIR": str(cfg), "CLAUDE_PROJECT_DIR": str(r.path)}   # as in a hook there
                with mock.patch.dict(os.environ, env), mock.patch.object(mod, "MANAGED_DIR", managed):
                    return mod.plugin_copy(mod.Ctx(str(r.path))) is not None

            self.assertFalse(enabled())                                     # enabled nowhere
            write(managed / "managed-settings.json", True)
            self.assertTrue(enabled())                                      # managed alone enables it
            write(cfg / "settings.json", True)
            write(r.path / ".claude" / "settings.json", True)
            write(r.path / ".claude" / "settings.local.json", True)
            write(managed / "managed-settings.json", False)
            self.assertFalse(enabled())                                     # managed false wins over all
            write(managed / "managed-settings.json", True)
            write(managed / "managed-settings.d" / "20-b.json", False)
            self.assertFalse(enabled())                                     # a later drop-in wins
            write(managed / "managed-settings.d" / "10-a.json", True)
            self.assertFalse(enabled())                                     # alphabetical: 20-b still last
            write(managed / "managed-settings.d" / "30-c.json", True)
            self.assertTrue(enabled())
            write(managed / "managed-settings.json", "{not json")
            for f in (managed / "managed-settings.d").iterdir():
                f.unlink()
            self.assertTrue(enabled())                                      # malformed: ignored, user settings apply
            write(cfg / "settings.json", False)
            write(r.path / ".claude" / "settings.json", False)
            write(r.path / ".claude" / "settings.local.json", False)
            self.assertFalse(enabled())

    def test_a_plugin_dir_copy_runs_in_place_of_the_installed_plugin(self):
        self.enable = lambda value, where=None: TestRunsOnce.enable(self, value, where)
        TestRunsOnce.setUp(self)                                  # installed plugin enabled, repository's own copy
        self.addCleanup(self.tmp.cleanup)
        own = self.repo.path / "intent-mode" / "intent.py"

        def decision(plugin_root):
            data = dict(self.repo.edit("app.py"), cwd=str(self.repo.path))
            res = run([sys.executable, str(own), "pre-tool"], self.repo.path, json.dumps(data),
                      {"CLAUDE_CONFIG_DIR": str(self.cfg), "CLAUDE_PLUGIN_ROOT": plugin_root})
            return json.loads(res.stdout)["hookSpecificOutput"]["permissionDecision"] if res.stdout.strip() else None

        self.assertEqual(decision(str(self.repo.path)), "deny")   # loaded with --plugin-dir: it is the plugin now
        self.assertIsNone(decision(""))                           # run by the repository's settings: steps aside
        self.assertIsNone(decision(str(self.plugin)))             # the installed plugin's root: steps aside

    def test_a_merge_into_an_open_task_is_explained_and_still_blocked(self):
        def setup():
            r = Repo()
            (r.path / "tests").mkdir()
            (r.path / "tests" / "t.py").write_text("v1\n")
            run(["git", "add", "tests/t.py"], r.path); git_commit(r.path, "test")
            r.write_intent(verify="true", protected=["tests/t.py"]); r.approve()
            return r

        r = setup()
        run(["git", "checkout", "-q", "-b", "other"], r.path)
        (r.path / "tests" / "t.py").write_text("v2, approved under the other task\n")
        run(["git", "add", "tests/t.py"], r.path); git_commit(r.path, "other task")
        run(["git", "checkout", "-q", "main"], r.path)
        run(["git", "merge", "-q", "other"], r.path)
        reason = json.loads(r.hook("pre-tool", r.edit("app.py")).stdout)["hookSpecificOutput"]
        self.assertEqual(reason["permissionDecision"], "deny")                   # still blocked
        text = reason["permissionDecisionReason"]
        self.assertIn("changed without approval: tests/t.py", text)
        self.assertIn("merge", text)
        self.assertRegex(text, r'intent\.py"? approve')   # python3 ~/…/intent.py, or "/path/intent.py" outside ~
        self.assertIn("before merging", text)
        self.assertEqual(r.hook("stop").returncode, 2)                           # held
        self.assertEqual(r.cli("check").returncode, 1)

        r = setup()                                                              # changed and committed by hand
        (r.path / "tests" / "t.py").write_text("v2 by hand\n")
        run(["git", "add", "tests/t.py"], r.path); git_commit(r.path, "by hand")
        text = json.loads(r.hook("pre-tool", r.edit("app.py")).stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("changed without approval: tests/t.py", text)
        self.assertNotIn("merge", text)

    def test_every_ask_reason_starts_with_intent_mode(self):
        r = Repo()
        r.write_intent(); r.approve()
        clean = json.loads(r.hook("pre-tool", r.edit(".claude/work/main/INTENT.md")).stdout)
        self.assertTrue(clean["hookSpecificOutput"]["permissionDecisionReason"].startswith("Intent mode:"))
        (r.work / "INTENT.md").write_text("# Goal\nHidden change.\n")
        warned = json.loads(r.hook("pre-tool", r.edit(".claude/work/main/INTENT.md")).stdout)
        reason = warned["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertEqual(warned["hookSpecificOutput"]["permissionDecision"], "ask")
        self.assertTrue(reason.startswith("Intent mode:"), reason)
        self.assertIn("ALREADY contains changes", reason)


APACHE_SHA256 ="cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"   # canonical LICENSE-2.0.txt
AUTHOR = "Jul" "io Gue" "rra"   # split so this file doesn't count as a mention below
REPO_PATH = "Jul" "io-Gue" "rra/lodestar"   # the GitHub repository: allowed outside the credits
SITE_ADDRESS = REPO_PATH.lower().replace("/", ".github.io/")   # its website: the only other allowed mention


def without_repo_path(text):
    """Removes the repository path where it stands on its own, not inside another handle or repository name."""
    return re.sub(r"(?<![A-Za-z0-9_.-])" + re.escape(REPO_PATH) + r"(?![A-Za-z0-9_-]|\.[A-Za-z0-9])", "", text,
                  flags=re.I)   # GitHub paths ignore case


def without_site_address(text):
    """Removes the website's address where it stands on its own, with or without a path: only what can surround a link in a
    text may touch it, so a longer name, another site or the address inside another one stays."""
    return re.sub(r"""(?<![^\s"'`(<\[*>])(?:https?://)?""" + re.escape(SITE_ADDRESS) + r"""(?=[/?#]|[.,;:!]*(?:[\s"'`)<\]*>]|$))""", " ", text,
                  flags=re.I)


def name_found(text):
    """The maintainer's first name or surname found in text, in any case (a handle is often lowercase), or None."""
    for name in AUTHOR.split():
        if name.lower() in text.lower():
            return name
    return None
CREDIT_FILES = {"NOTICE", "README.md", ".claude-plugin/plugin.json", ".claude-plugin/marketplace.json"}


def published_files():
    out = run(["git", "ls-files", "-co", "--exclude-standard", "-z"], ROOT).stdout
    return [f for f in out.split("\0") if f and (ROOT / f).is_file()]


class TestOpenSource(unittest.TestCase):
    def test_license_and_credit(self):
        import hashlib
        self.assertEqual(hashlib.sha256((ROOT / "LICENSE").read_bytes()).hexdigest(), APACHE_SHA256)
        notice = (ROOT / "NOTICE").read_text()
        self.assertIn(AUTHOR, notice)
        self.assertIn("Apache License, Version 2.0", notice)
        self.assertIn(AUTHOR, (ROOT / "README.md").read_text())

    def test_project_files_and_ci(self):
        for name in ("CONTRIBUTING.md", "SECURITY.md"):
            self.assertTrue((ROOT / name).is_file(), name)
        # No changelog file: a shared "Unreleased" section conflicts on every merge; notes live in GitHub releases.
        self.assertFalse((ROOT / "CHANGELOG.md").exists())
        for name in ("AGENTS.md", "CONTRIBUTING.md", "README.md"):
            self.assertNotIn("CHANGELOG", (ROOT / name).read_text(), f"{name} still asks for a changelog")
        ci = (ROOT / ".github" / "workflows" / "test.yml").read_text()
        self.assertIn("python3 tests/run.py", ci)   # the parallel runner, which finds the modules itself:
        found = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, 'tests'); import run; "
                                "print(' '.join(run.all_modules()))"], cwd=ROOT, capture_output=True,
                               text=True).stdout.split()
        for module in ("test_intent", "test_scenarios", "test_edge_cases", "test_quality", "test_specs",
                       "test_lodestar"):
            self.assertIn(f"tests.{module}", found)
        self.assertEqual(found, sorted("tests." + p.stem for p in (ROOT / "tests").glob("test_*.py")))

    def test_named_lodestar(self):
        readme = (ROOT / "README.md").read_text()
        self.assertTrue(readme.startswith("# Lodestar\n"))
        self.assertIn("/plugin install lodestar@lodestar", readme)
        self.assertNotIn("bash install.sh", readme)
        self.assertTrue((ROOT / "intent-mode" / "METHOD.md").read_text().startswith("# Lodestar"))

    def test_standing_hygiene_rules_for_agents_and_humans(self):
        agents = (ROOT / "AGENTS.md").read_text()
        self.assertIn("@AGENTS.md", (ROOT / "CLAUDE.md").read_text())        # Claude Code imports the same rules
        contributing = (ROOT / "CONTRIBUTING.md").read_text()
        for doc, name in ((agents, "AGENTS.md"), (contributing, "CONTRIBUTING.md")):
            for rule in ("No personal data in anything committed", "Everything in English", "noreply",
                         "machine-specific temp paths", "scrub()", "TestOpenSource"):
                self.assertIn(rule, doc, f"{name}: {rule}")
        workflow = (ROOT / ".github/workflows/test.yml").read_text()
        self.assertIn('"3.9"', workflow)                         # the floor AGENTS.md states is the one CI tests
        for rule in ("3.9 or later", "no syntax newer than 3.9", "Intent mode:","Never block a session because of the kit's own bug", "Fail safe",
                     "Never let a Stop through", "Writes stay in the working folder", "No hardcoded install path",
                     "Never run `intent.py approve`", "Every behaviour change comes with a test",
                     "cost tokens", "No promise the code doesn't keep", "There is no changelog file",
                     "commit only when the maintainer says so"):
            self.assertIn(rule, agents, f"AGENTS.md: {rule}")

    def test_no_personal_traces(self):
        home_path = re.compile(r"/(Users|home)/[A-Za-z0-9._-]+/")
        machine_tmp = re.compile(r"/var/folders/[A-Za-z0-9_+-]{2}/[A-Za-z0-9_+-]{20,}/")   # macOS per-user temp
        email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")
        allowed_email = re.compile(r"[A-Za-z0-9._%+-]+@example\.com$|^noreply@anthropic\.com$")
        for f in published_files():
            text = (ROOT / f).read_text(errors="replace")
            self.assertIsNone(home_path.search(text), f"absolute home path in {f}")
            self.assertIsNone(machine_tmp.search(text), f"machine-specific temp folder in {f}")
            if f != "LICENSE":
                for m in email.finditer(text):
                    self.assertRegex(m.group(0), allowed_email, f"email address in {f}")
            outside = text
            if f == "README.md":                               # the credit lives in its License section only
                outside = text.split("\n## License\n")[0]
            elif f.startswith(".claude-plugin/"):              # only in the author / owner fields
                data = json.loads(text)
                data.pop("author", None); data.pop("owner", None)
                outside = json.dumps(data)
            elif f == "NOTICE":
                outside = ""
            outside = without_site_address(without_repo_path(outside))   # the repository's own path and website are allowed
            self.assertIsNone(name_found(outside), f"maintainer's name in {f}: use neutral wording")
            self.assertNotIn("<" "owner>", text, f"install placeholder left in {f}")   # split: not a mention itself

    def test_the_name_check_ignores_case(self):
        first, surname = AUTHOR.split()
        handle = REPO_PATH.split("/")[0]
        for text in (AUTHOR, first.lower(), surname.upper(), first.swapcase(), surname.capitalize() + "s",
                     handle.lower() + "/other", f"@{first.lower()}{surname.lower()}", f"by {first[0]}{surname.lower()}"):
            self.assertIsNotNone(name_found(without_repo_path(text)), text)
        for text in (REPO_PATH, REPO_PATH.lower(), REPO_PATH.upper(), f"https://github.com/{REPO_PATH.lower()}.",
                     f"/plugin marketplace add {REPO_PATH.swapcase()}\n", "the maintainer"):
            self.assertIsNone(name_found(without_repo_path(text)), text)
        for text in (REPO_PATH.lower() + "-fork", "x" + REPO_PATH.upper()):   # inside another name: still caught
            self.assertIsNotNone(name_found(without_repo_path(text)), text)

    def test_security_names_every_place_lodestar_writes(self):
        security = " ".join((ROOT / "SECURITY.md").read_text().split())
        self.assertNotIn("writes only inside the git repository", security)
        for needed in ("run-once markers", "system temp folder", "`migrate.sh`", "backup", "Claude config folder"):
            self.assertIn(needed, security, f"SECURITY.md: {needed}")

    def test_only_the_repository_path_itself_is_allowed(self):
        first, surname = AUTHOR.split()
        handle = REPO_PATH.split("/")[0]
        self.assertNotIn(first, without_repo_path(f"/plugin marketplace add {REPO_PATH}\n"))
        self.assertNotIn(first, without_repo_path(f"https://github.com/{REPO_PATH}."))
        for text in (f"x{REPO_PATH}", f"{REPO_PATH}-fork", f"{REPO_PATH}2", f"{handle}-dev/lodestar",
                     f"{handle}/other", handle, first, surname):
            self.assertIn(surname if text == surname else first, without_repo_path(text), text)

    def test_only_the_site_s_own_address_is_allowed(self):   # B22
        account, host, project = REPO_PATH.split("/")[0].lower(), *SITE_ADDRESS.split("/")
        self.assertEqual((host, project), (account + ".github.io", REPO_PATH.split("/")[1]))
        kept = lambda text: name_found(without_site_address(text)) is not None
        for link in (SITE_ADDRESS, SITE_ADDRESS.upper(), "https://" + SITE_ADDRESS, "http://" + SITE_ADDRESS):
            for text in (link, link + "/", link + "/preview.jpg", link + "?v=2", link + "#top", f"See {link}.", f"[site]: {link}/\n", f"({link}),"):
                self.assertFalse(kept(text), text)
            for space in " \t\n":
                for text in (f"See{space}{link}{space}for more.", f"See {link},{space}then more.", f"See {link}...{space}more."):
                    self.assertFalse(kept(text), text)
            # Every character of a keyboard, stuck to it: only quotes, brackets and what ends a sentence or starts a path may be.
            for c in map(chr, range(33, 127)):
                self.assertEqual(kept(c + link), c not in "\"'`(<[*>", c + link)
                self.assertEqual(kept(link + c), c not in "\"'`)<]*>/?#.,;:!", link + c)
                for more in ("x", "2", "_x", "-x"):
                    self.assertEqual(kept(link + c + more), c not in "\"'`)<]*>/?#", link + c + more)
            for around in ("other.example/", "other.example//", "https://other.example//", "https://other.example/?u=", "www.", "a@", "ftp://"):
                self.assertTrue(kept(around + link), around + link)
            for name in AUTHOR.split():
                self.assertTrue(kept(f"{link}/{name}") and kept(f"{name}, {link}"), link)
        for near in (host, f"https://{host}/", f"https://{host}/other", f"https://{host}/x/{project}", f"{account}x.github.io/{project}",
                     SITE_ADDRESS.replace(".", "-", 1), "-".join(SITE_ADDRESS.rsplit(".", 1)), f"{account}.example/{project}"):
            self.assertTrue(kept(near), near)
        for doc in ("AGENTS.md", "CONTRIBUTING.md"):
            self.assertIn(f"`{SITE_ADDRESS}`", (ROOT / doc).read_text(), f"{doc} allows the site's address")

    def test_a_file_with_the_site_s_address_is_still_checked(self):   # B22
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(globals(), ROOT=Path(folder), published_files=lambda: ["page.html"]):
            page = Path(folder, "page.html")
            page.write_text(f"See https://{SITE_ADDRESS}/ and {REPO_PATH}.\n")
            self.test_no_personal_traces()
            for more in (AUTHOR, SITE_ADDRESS.split("/")[0], SITE_ADDRESS + "-fork"):
                page.write_text(f"See https://{SITE_ADDRESS}/ and {REPO_PATH}, {more}.\n")
                with self.assertRaises(AssertionError, msg=more):
                    self.test_no_personal_traces()

    def test_install_command_names_the_real_repository(self):
        self.assertIn(f"/plugin marketplace add {REPO_PATH}\n", (ROOT / "README.md").read_text())
        for doc in ("AGENTS.md", "CONTRIBUTING.md"):
            self.assertIn(f"`{REPO_PATH}`", (ROOT / doc).read_text(), f"{doc} allows the repository path")

    def test_scrub_removes_home_and_machine_temp_paths(self):
        sys.path.insert(0, str(ROOT / "evals"))
        try:
            from run import scrub
        finally:
            sys.path.pop(0)
        home = str(Path.home())
        machine = "/var/folders/2c/" + "abcdefghij" * 2 + "klmn"   # built, so this file has no such literal
        text = f'{home}/x "/private{machine}/T/tmp1/a" {machine}/C/z'
        out = scrub(text)
        self.assertNotIn(home, out)
        self.assertNotIn("/var/folders", out)
        self.assertIn("$TMPDIR/tmp1/a", out)


if __name__ == "__main__":
    unittest.main()
