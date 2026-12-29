"""Edge cases from INTENT.md (C7). Run: python3 -m unittest -v tests.test_edge_cases"""
import json, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_intent import Repo, run, SCRIPT  # noqa: E402

GIT = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]


class TestRepositoryShapes(unittest.TestCase):
    def test_repo_without_commit_keeps_its_folder_after_first_commit(self):
        r = Repo(git=False)
        run(["git", "init", "-q", "-b", "main"], r.path)
        self.assertIn(".claude/work/main", r.cli("status").stdout)
        r.write_intent(); r.approve()
        run(GIT + ["commit", "-q", "--allow-empty", "-m", "first"], r.path)
        self.assertIn("Intent: approved", r.cli("status").stdout)

    def test_branch_with_slashes(self):
        r = Repo()
        run(["git", "checkout", "-q", "-b", "feat/a/b"], r.path)
        self.assertIn(".claude/work/feat-a-b", r.cli("status").stdout)

    def test_rebase_in_progress_uses_the_rebased_branch(self):
        r = Repo()
        r.write_intent(); r.approve()
        (r.path / "f.txt").write_text("a\n")
        run(GIT + ["add", "f.txt"], r.path); run(GIT + ["commit", "-q", "-m", "a"], r.path)
        run(["git", "checkout", "-q", "-b", "other", "HEAD~1"], r.path)
        (r.path / "f.txt").write_text("b\n")
        run(GIT + ["add", "f.txt"], r.path); run(GIT + ["commit", "-q", "-m", "b"], r.path)
        run(["git", "checkout", "-q", "main"], r.path)
        run(GIT + ["rebase", "other"], r.path)          # conflict: HEAD is detached mid-rebase
        self.assertIn("Branch: main", r.cli("status").stdout)
        self.assertIn("Intent: approved", r.cli("status").stdout)

    def test_detached_head_gets_its_own_folder(self):
        r = Repo()
        run(["git", "checkout", "-q", "--detach"], r.path)
        self.assertIn(".claude/work/detached-", r.cli("status").stdout)

    def test_worktree_has_its_own_folder_and_excludes_in_common_dir(self):
        r = Repo()
        with tempfile.TemporaryDirectory() as d:
            wt = Path(d) / "wt"
            run(["git", "worktree", "add", "-q", str(wt), "-b", "wtb"], r.path)
            res = run([sys.executable, str(SCRIPT), "session-start"], wt, json.dumps({"cwd": str(wt)}))
            self.assertEqual(res.returncode, 0)
            self.assertIn(".claude/work/wtb", res.stdout)
            self.assertFalse((wt / ".claude").exists())   # no folder until a task file is written...
            (wt / ".claude" / "work" / "wtb").mkdir(parents=True)
            (wt / ".claude" / "work" / "wtb" / "INTENT.md").write_text("# Goal\n")   # ...which git then ignores
            self.assertEqual(run(["git", "status", "--porcelain"], wt).stdout.strip(), "")

    def test_submodule_is_its_own_repository(self):
        sub, sup = Repo(), Repo()
        run(GIT + ["-c", "protocol.file.allow=always", "submodule", "-q", "add", str(sub.path), "sm"], sup.path)
        sm = sup.path / "sm"
        res = run([sys.executable, str(SCRIPT), "session-start"], sm, json.dumps({"cwd": str(sm)}))
        self.assertIn(".claude/work/main", res.stdout)
        self.assertFalse((sm / ".claude").exists())   # no folder until a task file is written...
        (sm / ".claude" / "work" / "main").mkdir(parents=True)
        (sm / ".claude" / "work" / "main" / "INTENT.md").write_text("# Goal\n")   # ...which git then ignores
        self.assertEqual(run(["git", "status", "--porcelain"], sm).stdout.strip(), "")


class TestRobustness(unittest.TestCase):
    def test_corrupt_lock_means_not_approved(self):
        r = Repo()
        r.write_intent(); r.approve()
        (r.work / ".lock.json").write_text("garbage")
        self.assertIn("unreadable", r.cli("status").stdout)
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py"))), "deny")
        res = r.cli("check")
        self.assertEqual(res.returncode, 1)
        self.assertNotIn("Traceback", res.stderr)

    def test_lock_from_older_kit_is_still_approved_and_upgraded(self):
        import hashlib
        r = Repo()
        r.write_intent(); r.approve()
        old = {}
        for rel in [".claude/work/main/INTENT.md", ".claude/work/main/criteria.json"]:
            data = (r.path / rel).read_bytes()
            if rel.endswith("criteria.json"):
                d = json.loads(data); d.pop("status", None)
                data = json.dumps(d, sort_keys=True).encode()
            old[rel] = hashlib.sha256(data).hexdigest()
        (r.work / ".lock.json").write_text(json.dumps({"approved_at": "x", "hashes": old}))
        (r.work / ".integrity.json").unlink()   # an older kit kept no manifest
        self.assertIn("Intent: approved", r.cli("status").stdout)
        r.hook("post-tool", r.edit(".claude/work/main/INTENT.md"))   # any approved edit upgrades the lock
        self.assertIn("requirements", (r.work / ".lock.json").read_text())
        self.assertIn("Intent: approved", r.cli("status").stdout)

    def test_restart_counter_resets_when_the_code_changes(self):
        r = Repo()
        r.write_intent(verify="false"); r.approve()
        env = {"INTENT_MAX_BLOCKS": "2"}
        codes = []
        for i in range(4):
            (r.path / "work.py").write_text(f"step = {i}\n")   # progress between attempts
            codes.append(r.hook("stop", env=env).returncode)
        self.assertEqual(codes, [2, 2, 2, 2])
        self.assertFalse((r.work / "needs-human").exists())

    def test_stop_waits_for_background_work_without_counting(self):
        r = Repo()
        r.write_intent(verify="false"); r.approve()
        for _ in range(3):
            res = r.hook("stop", {"background_tasks": [{"id": "a1", "type": "subagent"}]},
                         env={"INTENT_MAX_BLOCKS": "1"})
            self.assertEqual(res.returncode, 0)
        self.assertFalse((r.work / "needs-human").exists())
        self.assertEqual(r.hook("stop", env={"INTENT_MAX_BLOCKS": "1"}).returncode, 2)

    def test_corrupt_criteria_blocks_with_an_explanation_not_a_crash(self):
        r = Repo()
        r.write_intent(); r.approve()
        (r.work / "criteria.json").write_text("{not json")
        res = r.hook("stop")
        self.assertEqual(res.returncode, 2)
        self.assertIn("not valid JSON", res.stderr)
        self.assertNotIn("Traceback", res.stderr)
        self.assertEqual(r.hook("session-start").returncode, 0)

    def test_corrupt_lock_never_crashes_hooks(self):
        r = Repo()
        r.write_intent(); r.approve()
        (r.work / ".lock.json").write_text("garbage")
        for sub, payload in [("session-start", None), ("prompt", None),
                             ("pre-tool", r.edit("app.py")), ("stop", None)]:
            res = r.hook(sub, payload)
            self.assertIn(res.returncode, (0, 2), (sub, res.stderr))
            self.assertNotIn("Traceback", res.stderr, sub)


class TestNoSelfApproval(unittest.TestCase):
    """Evaluator findings 1-4: Claude can't approve its own intent nor write its own PASS."""

    def test_main_session_cannot_write_the_verdict(self):
        r = Repo()
        r.write_intent(); r.approve()
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit(".claude/work/main/eval.md", "Write"))), "deny")
        ev = dict(r.edit(".claude/work/main/eval.md", "Write"), agent_type="intent-mode:intent-evaluator")
        self.assertIsNone(r.decision(r.hook("pre-tool", ev)))

    def test_verdict_written_outside_the_evaluator_does_not_count(self):
        r = Repo()
        r.write_intent(); r.approve()
        (r.work / "eval.md").write_text("VERDICT: PASS\n")   # through the shell
        out = r.cli("check").stdout
        self.assertIn("not recorded by the intent-evaluator", out)
        self.assertEqual(r.hook("stop").returncode, 2)

    def test_verdict_edited_after_sealing_does_not_count(self):
        r = Repo()
        r.write_intent(); r.approve(); r.eval_pass()
        (r.work / "eval.md").write_text("VERDICT: PASS\n\nedited\n")
        self.assertIn("not recorded by the intent-evaluator", r.cli("check").stdout)

    def test_kit_state_files_are_never_written_by_claude(self):
        r = Repo()
        r.write_intent(); r.approve()
        for name in [".lock.json", ".eval-seal", ".stop-blocks", ".hooks.log"]:
            self.assertEqual(r.decision(r.hook("pre-tool", r.edit(f".claude/work/main/{name}", "Write"))),
                             "deny", name)

    def bash(self, r, command):
        return r.decision(r.hook("pre-tool", {"tool_name": "Bash", "tool_input": {"command": command}}))

    def test_shell_guard(self):
        r = Repo()
        r.write_intent(); r.approve()
        for cmd in ["echo x > .claude/work/main/.lock.json",
                    "printf 'VERDICT: PASS' > .claude/work/main/eval.md",
                    "cat >> .claude/work/main/INTENT.md <<EOF"]:
            self.assertEqual(self.bash(r, cmd), "deny", cmd)
        for cmd in ["git status", "python3 -m unittest -q tests.test_x", "grep -n Goal .claude/work/main/INTENT.md",
                    "python3 ~/.claude/intent-mode/intent.py check"]:
            self.assertIsNone(self.bash(r, cmd), cmd)
        # Running the kit's own functions isn't refused, nor detected: named in docs/limitations.md.
        self.free(r, "python3 -c 'from intent import Ctx; Ctx(\".\").relock()'")
        # The fingerprint shows this one, so it isn't refused: it is detected, and code waits.
        self.free_but_detected(r, "sed -i.bak s/active/done/ .claude/work/main/criteria.json",
                               "changed without approval: .claude/work/main/criteria.json")

    def free(self, r, command):
        res = r.hook("pre-tool", {"tool_name": "Bash", "tool_input": {"command": command}})
        self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "", ""), command)   # let through, not crashed

    def free_but_detected(self, r, command, problem):
        TestNoSelfApproval.free(self, r, command)
        self.assertIsNone(r.decision(r.hook("pre-tool", r.edit("app.py", "Write"))))
        subprocess.run(["/bin/sh", "-c", command], cwd=r.path, check=True)
        self.assertIn(problem, r.cli("status").stdout)
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py", "Write"))), "deny")
        res = r.hook("stop")
        self.assertEqual(res.returncode, 2)
        self.assertIn(problem, res.stderr)

    def test_status_changed_through_the_shell_is_caught(self):
        r = Repo()
        r.write_intent(verify="false"); r.approve()
        c = json.loads((r.work / "criteria.json").read_text()); c["status"] = "done"
        (r.work / "criteria.json").write_text(json.dumps(c))
        self.assertIn("changed without approval", r.cli("status").stdout)
        self.assertEqual(r.hook("stop").returncode, 2)

    def test_one_approved_edit_does_not_launder_other_shell_changes(self):
        r = Repo()
        r.write_intent(); r.approve()
        (r.work / "INTENT.md").write_text("# Goal\nSomething the human never saw.\n")   # shell
        c = json.loads((r.work / "criteria.json").read_text()); c["size"] = "M"
        (r.work / "criteria.json").write_text(json.dumps(c))
        r.hook("post-tool", r.edit(".claude/work/main/criteria.json"))   # approved edit of criteria only
        self.assertIn("changed without approval: .claude/work/main/INTENT.md", r.cli("status").stdout)

    def test_commit_after_pass_keeps_the_verdict_and_close_works(self):
        r = Repo()
        r.write_intent(); r.approve()
        (r.path / "app.py").write_text("x = 1\n")
        r.eval_pass()
        run(GIT + ["add", "app.py"], r.path); run(GIT + ["commit", "-q", "-m", "work"], r.path)
        self.assertEqual(r.cli("check").returncode, 0)
        self.assertEqual(r.cli("close", "--yes").returncode, 0)

    def test_status_done_through_approved_edit_keeps_verdict(self):
        r = Repo()
        r.write_intent(); r.approve(); r.eval_pass()
        r.write_intent(status="done")
        r.hook("post-tool", r.edit(".claude/work/main/criteria.json"))
        self.assertEqual(r.cli("check").returncode, 0)

    def test_bypass_mode_refuses_source_of_truth_edits_instead_of_asking(self):
        r = Repo()
        r.write_intent(); r.approve()
        bypass = dict(r.edit(".claude/work/main/INTENT.md"), permission_mode="bypassPermissions")
        self.assertEqual(r.decision(r.hook("pre-tool", bypass)), "deny")
        (r.work / "INTENT.md").write_text("# Goal\nChanged anyway.\n")
        r.hook("post-tool", bypass)                       # must not count as the human's approval
        self.assertIn("changed without approval", r.cli("status").stdout)
        normal = dict(r.edit(".claude/work/main/INTENT.md"), permission_mode="default")
        self.assertEqual(r.decision(r.hook("pre-tool", normal)), "ask")

    def test_similar_branch_names_do_not_share_a_folder(self):
        r = Repo()
        run(["git", "checkout", "-q", "-b", "feat/x"], r.path)
        a = r.cli("status").stdout
        run(["git", "checkout", "-q", "-b", "feat-x"], r.path)
        b = r.cli("status").stdout
        self.assertNotEqual(a.splitlines()[1], b.splitlines()[1])


class TestInstallEdges(unittest.TestCase):
    """install.sh is gone (Lodestar is a plugin); migrate.sh keeps its edge cases: custom config dir, bad settings."""

    def test_custom_config_dir_and_invalid_settings(self):
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as home:
            cfg = Path(home) / "cfg"
            (cfg / "intent-mode").mkdir(parents=True)
            (cfg / "intent-mode" / "intent.py").write_text('"""Intent mode: old copy"""\n')
            (cfg / "settings.json").write_text("{broken")
            env = {"CLAUDE_CONFIG_DIR": str(cfg), "HOME": home}
            self.assertNotEqual(run(["bash", str(root / "migrate.sh")], root, env=env).returncode, 0)
            self.assertTrue((cfg / "intent-mode" / "intent.py").exists())   # nothing removed
            (cfg / "settings.json").write_text(json.dumps({"hooks": {"Stop": [{"hooks": [
                {"type": "command", "command": f'python3 "{cfg}/intent-mode/intent.py" stop'}]}]}}))
            self.assertEqual(run(["bash", str(root / "migrate.sh")], root, env=env).returncode, 0)
            self.assertFalse((cfg / "intent-mode").exists())
            self.assertTrue((cfg / "settings.json").read_text().endswith("\n"))
            self.assertNotIn("intent-mode", (cfg / "settings.json").read_text())


class TestSecondReview(unittest.TestCase):
    """Second evaluator review: findings 1-10."""

    def bash(self, r, command):
        return r.decision(r.hook("pre-tool", {"tool_name": "Bash", "tool_input": {"command": command}}))

    def test_claude_cannot_run_approve(self):
        r = Repo()
        r.write_intent()
        for cmd in ["python3 ~/.claude/intent-mode/intent.py approve",
                    "(sleep 1; echo YES) | script -q /dev/null python3 \"/x/intent.py\" approve"]:
            self.assertEqual(self.bash(r, cmd), "deny", cmd)
        # Even with a pseudo-terminal, approve refuses inside a Claude Code tool (CLAUDECODE is set).
        res = run(["script", "-q", "/dev/null", sys.executable, str(SCRIPT), "approve"], r.path,
                  stdin="YES\n", env={"CLAUDECODE": "1"})
        self.assertFalse((r.work / ".lock.json").exists(), res.stdout)

    def test_total_cap_hands_back_even_with_progress(self):
        r = Repo()
        r.write_intent(verify="false"); r.approve()
        env = {"INTENT_MAX_BLOCKS": "2", "INTENT_MAX_TOTAL": "3"}
        codes = []
        for i in range(4):
            (r.path / "work.py").write_text(f"step = {i}\n")
            codes.append(r.hook("stop", env=env).returncode)
        self.assertEqual(codes, [2, 2, 2, 0])
        self.assertIn("since your last message", (r.work / "needs-human").read_text())

    def test_background_shell_does_not_switch_the_gate_off(self):
        r = Repo()
        r.write_intent(verify="false"); r.approve()
        shell = {"background_tasks": [{"id": "b1", "type": "shell", "command": "npm run dev"}]}
        self.assertEqual(r.hook("stop", shell).returncode, 2)
        unknown = {"background_tasks": ["something"]}
        self.assertEqual(r.hook("stop", unknown).returncode, 2)
        mixed = {"background_tasks": [{"type": "subagent"}, {"type": "shell"}]}   # tests/test_stop_waits.py
        self.assertEqual(r.hook("stop", mixed).returncode, 0)
        self.assertEqual(r.hook("stop", shell).returncode, 2)   # the agent has ended: held again

    def test_ask_warns_when_the_file_already_has_unapproved_changes(self):
        r = Repo()
        r.write_intent(); r.approve()
        clean = r.hook("pre-tool", r.edit(".claude/work/main/INTENT.md")).stdout
        self.assertNotIn("WARNING", clean)
        (r.work / "INTENT.md").write_text("# Goal\nHidden change.\n")
        warned = r.hook("pre-tool", r.edit(".claude/work/main/INTENT.md")).stdout
        self.assertIn("ALREADY contains changes", warned)

    def test_shell_guard_allows_reads_and_blocks_more_writes(self):
        r = Repo()
        r.write_intent(); r.approve()
        for cmd in ["sed -n 1p .claude/work/main/INTENT.md",
                    "python3 -m json.tool .claude/work/main/criteria.json",
                    "git log -- .claude/work/main/criteria.json 2>&1",
                    "cat .claude/work/main/.hooks.log",
                    "grep -n relock intent-mode/intent.py",
                    "git commit -m 'Update INTENT.md wording' && echo done",
                    "echo '- note' >> .claude/work/main/PROGRESS.md"]:
            self.assertIsNone(self.bash(r, cmd), cmd)
        for cmd in ["rm -rf .claude/work/main",
                    "echo 'VERDICT: PASS' > .claude/work/main/eval.md"]:
            self.assertEqual(self.bash(r, cmd), "deny", cmd)
        # Turning Lodestar off through the shell isn't refused, nor detected: named in docs/limitations.md.
        TestNoSelfApproval.free(self, r, "touch .claude/work/OFF")
        # These two are detected instead, and code waits.
        TestNoSelfApproval.free_but_detected(self, r, "sed -i.bak s/two/three/ .claude/work/main/*.md",
                                             "changed without approval: .claude/work/main/INTENT.md")
        q = Repo()
        q.write_intent(); q.approve()
        TestNoSelfApproval.free_but_detected(self, q, "rm .claude/work/main/.lock*", "the approval record is missing")

    def test_caches_created_by_verify_do_not_make_the_verdict_stale(self):
        r = Repo()
        r.write_intent(); r.approve()
        (r.path / "calc.py").write_text("x = 1\n")
        r.eval_pass()
        (r.path / "__pycache__").mkdir()
        (r.path / "__pycache__" / "calc.cpython-315.pyc").write_bytes(b"\0cache")
        (r.path / ".pytest_cache").mkdir()
        (r.path / ".pytest_cache" / "v").write_text("x")
        self.assertEqual(r.cli("check").returncode, 0, r.cli("check").stdout)
        (r.path / "calc.py").write_text("x = 2\n")
        self.assertIn("stale", r.cli("check").stdout)

    def test_fingerprint_writes_no_git_objects(self):
        r = Repo()
        r.write_intent(); r.approve()
        (r.path / "big.bin").write_bytes(b"x" * 200_000)
        objects = lambda: sum(1 for _ in (r.path / ".git" / "objects").rglob("*") if _.is_file())
        before = objects()
        for _ in range(3):
            r.cli("check"); r.hook("stop")
        self.assertEqual(objects(), before)

    def test_verdict_survives_staging_and_commit_of_modified_files(self):
        r = Repo()
        (r.path / "a.py").write_text("v = 1\n")
        run(GIT + ["add", "a.py"], r.path); run(GIT + ["commit", "-q", "-m", "a"], r.path)
        r.write_intent(); r.approve()
        (r.path / "a.py").write_text("v = 2\n")      # modified, unstaged when the verdict is sealed
        r.eval_pass()
        run(GIT + ["add", "a.py"], r.path)
        self.assertEqual(r.cli("check").returncode, 0)
        run(GIT + ["commit", "-q", "-m", "b"], r.path)
        self.assertEqual(r.cli("check").returncode, 0)

    def test_only_the_real_evaluator_name_counts(self):
        r = Repo()
        r.write_intent(); r.approve()
        for agent in ["my-intent-evaluator-copy", "intent-evaluator-2", "x"]:
            ev = dict(r.edit(".claude/work/main/eval.md", "Write"), agent_type=agent)
            self.assertEqual(r.decision(r.hook("pre-tool", ev)), "deny", agent)

    def test_dont_ask_mode_refuses_source_of_truth_edits(self):
        r = Repo()
        r.write_intent(); r.approve()
        e = dict(r.edit(".claude/work/main/criteria.json"), permission_mode="dontAsk")
        self.assertEqual(r.decision(r.hook("pre-tool", e)), "deny")

    def test_old_lock_is_upgraded_by_the_first_hook_then_status_is_watched(self):
        import hashlib
        r = Repo()
        r.write_intent(verify="false"); r.approve()
        old = {}
        for rel in [".claude/work/main/INTENT.md", ".claude/work/main/criteria.json"]:
            data = (r.path / rel).read_bytes()
            if rel.endswith("criteria.json"):
                d = json.loads(data); d.pop("status", None)
                data = json.dumps(d, sort_keys=True).encode()
            old[rel] = hashlib.sha256(data).hexdigest()
        (r.work / ".lock.json").write_text(json.dumps({"approved_at": "x", "hashes": old}))
        (r.work / ".integrity.json").unlink()   # an older kit kept no manifest
        r.hook("session-start", {"source": "startup"})
        self.assertIn("requirements", (r.work / ".lock.json").read_text())
        c = json.loads((r.work / "criteria.json").read_text()); c["status"] = "done"
        (r.work / "criteria.json").write_text(json.dumps(c))     # shell
        self.assertEqual(r.hook("stop").returncode, 2)

    def test_migrate_tolerates_null_hooks(self):
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as home:
            cfg = Path(home) / "cfg"; cfg.mkdir()
            env = {"CLAUDE_CONFIG_DIR": str(cfg), "HOME": home}
            for settings in ('{"hooks": {"Stop": null}}', '{"hooks": null}'):
                (cfg / "settings.json").write_text(settings)
                res = run(["bash", str(root / "migrate.sh")], root, env=env)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertEqual((cfg / "settings.json").read_text(), settings)   # nothing to change
            self.assertEqual(list(cfg.glob("settings.json.bak-*")), [])


class TestAutomatedPrompts(unittest.TestCase):
    """A background-task notification is not the human answering."""

    def test_notification_keeps_question_and_counter(self):
        r = Repo()
        r.write_intent()
        (r.work / "needs-human").write_text("Launch the evals?\n")
        counter = '{"n": 3, "tree": "x", "total": 7}'
        (r.work / ".stop-blocks").write_text(counter)
        for prompt in ["<task-notification>\n<task-id>abc</task-id>\n</task-notification>",
                       "  <side-sessions-event>x</side-sessions-event>",
                       "<ci-monitor-event>x</ci-monitor-event>"]:
            r.hook("prompt", {"prompt": prompt})
            self.assertTrue((r.work / "needs-human").exists(), prompt)
            self.assertEqual((r.work / ".stop-blocks").read_text(), counter, prompt)
        r.hook("prompt", {"prompt": "yes, go ahead"})
        self.assertTrue((r.work / "needs-human").exists())    # kept until the session's next change (Lodestar L2)
        self.assertFalse((r.work / ".stop-blocks").exists())  # but the human's message resets the count

    def test_claude_cannot_approve_with_quotes_or_without_claudecode(self):
        r = Repo()
        r.write_intent()
        bash = TestSecondReview.bash
        for cmd in ['python3 intent.py "approve"',
                    "python3 'intent.py' 'approve'",
                    "env -u CLAUDECODE script -q /dev/null python3 x.py",
                    "unset CLAUDECODE; python3 x.py"]:
            self.assertEqual(bash(None, r, cmd), "deny", cmd)
        self.assertNotEqual(bash(None, r, "python3 intent.py check && echo approved"), "deny")


class TestLintFifthReview(unittest.TestCase):
    """Lint defects found by the fifth evaluator review."""

    def lint(self, intent, size="S"):
        r = Repo()
        r.work.mkdir(parents=True, exist_ok=True)
        (r.work / "INTENT.md").write_text(intent)
        (r.work / "criteria.json").write_text(json.dumps(
            {"size": size, "status": "active", "criteria": [{"id": "C1", "text": "x", "verify": "true"}]}))
        return run([sys.executable, str(SCRIPT), "lint"], r.path)

    def test_lowercase_todo_is_prose_not_a_placeholder(self):
        res = self.lint("# Goal\nBuild a todo list app, tbd by nobody.\n")
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertNotIn("placeholder", res.stdout)
        self.assertEqual(self.lint("# Goal\nTODO\n").returncode, 1)
        self.assertEqual(self.lint("# Goal\nName: <project name>\n").returncode, 1)

    def test_list_markers_ids_and_dates_are_not_numbers(self):
        out = self.lint("# Goal\n1. Make it fast.\n- C3 must be robust.\n- 2026-12-13 · keep it simple.\n"
                        "- Answer in 200 ms, fast.\n").stdout
        for w in ("fast", "robust", "simple"):
            self.assertIn(f"'{w}' with no number", out, w)
        self.assertNotIn("INTENT.md:6", out)    # the line with a real number

    def test_unknown_size_warns(self):
        out = self.lint("# Goal\nx\n", size="medium").stdout
        self.assertIn("unknown size 'medium'", out)

    def test_code_fences_keep_line_numbers_and_hide_headings(self):
        intent = "# Goal\n```\n## Clarifications\n## Out of scope\n## Edge cases\n```\nTODO\n"
        res = self.lint(intent, size="M")
        self.assertIn("INTENT.md:7: placeholder left (TODO)", res.stdout)
        self.assertIn("no '## Clarifications' section", res.stdout)


class TestSixthReview(unittest.TestCase):
    """Spec holes found by the sixth evaluator review."""

    def task(self, spec):
        r = Repo()
        r.work.mkdir(parents=True, exist_ok=True)
        (r.work / "INTENT.md").write_text(f"# Goal\nSee {spec}.\n")
        (r.work / "criteria.json").write_text(json.dumps(
            {"size": "S", "status": "active", "criteria": [{"id": "C1", "text": "x", "verify": "true"}],
             "spec": spec}))
        return r

    def check(self, r):
        return run([sys.executable, str(SCRIPT), "check"], r.path)

    def test_spec_symlinked_outside_the_repo_fails_check(self):
        r = self.task("specs/001-x/spec.md")
        outside = tempfile.TemporaryDirectory()
        (Path(outside.name) / "spec.md").write_text("# outside\n")
        (r.path / "specs" / "001-x").mkdir(parents=True)
        (r.path / "specs" / "001-x" / "spec.md").symlink_to(Path(outside.name) / "spec.md")
        r.approve()
        res = self.check(r)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("resolves outside the repository", res.stdout)

    def test_spec_that_is_a_directory_doesnt_break_session_start(self):
        r = self.task("specs/001-x/spec.md")
        (r.path / "specs" / "001-x" / "spec.md").mkdir(parents=True)
        r.approve()
        out = r.hook("session-start", {"source": "startup"}).stdout
        self.assertIn("Intent mode", out)          # METHOD still injected
        self.assertIn("is not a file", self.check(r).stdout)

    def test_approval_warns_when_it_locks_an_existing_files_content(self):
        r = self.task("specs/001-x/spec.md")
        crit = json.loads((r.work / "criteria.json").read_text())
        crit.pop("spec")
        (r.work / "criteria.json").write_text(json.dumps(crit))
        r.approve()
        (r.path / "specs" / "001-x").mkdir(parents=True)
        (r.path / "specs" / "001-x" / "spec.md").write_text("# written as plain code\n")
        write = r.edit(".claude/work/main/criteria.json", "Write")
        write["tool_input"]["content"] = json.dumps(dict(crit, spec="specs/001-x/spec.md"))
        res = r.hook("pre-tool", write)
        reason = json.loads(res.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("also locks the current content of specs/001-x/spec.md", reason)

    def test_close_leaves_no_empty_claude_folder(self):
        r = Repo()
        r.write_intent()
        r.approve()
        r.eval_pass()
        res = run([sys.executable, str(SCRIPT), "close", "--yes"], r.path)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertFalse((r.path / ".claude").exists())



class TestAcceptanceRunFindings(unittest.TestCase):
    """Gaps found in the real-session acceptance run (C6, 2026-12-13)."""

    def green(self):
        r = Repo()
        r.write_intent(); r.approve(); r.eval_pass()
        return r

    def test_close_without_a_terminal_explains_instead_of_crashing(self):
        r = self.green()
        res = run([sys.executable, str(SCRIPT), "close"], r.path, stdin="")   # like `!` in Claude Code
        self.assertNotEqual(res.returncode, 0)
        self.assertNotIn("Traceback", res.stderr)
        self.assertIn("--yes", res.stderr)
        self.assertTrue(r.work.is_dir())

    def test_state_written_by_other_tools_does_not_stale_the_verdict(self):
        r = self.green()
        (r.path / ".omc" / "state").mkdir(parents=True)
        (r.path / ".omc" / "state" / "hud.json").write_text("{}")
        self.assertEqual(r.cli("check").returncode, 0, r.cli("check").stdout)
        (r.path / "app.py").write_text("x = 1\n")                       # real code still counts
        self.assertNotEqual(r.cli("check").returncode, 0)

    def setup(self, user_events=("Stop", "SessionStart")):
        """A repo that runs its own copy of the kit (like the kit's repo) and a user-level install
        registering `user_events`, in a temporary config folder."""
        r = Repo()
        r.write_intent(); r.approve()
        (r.path / "intent-mode").mkdir()
        (r.path / "intent-mode" / "intent.py").write_text(SCRIPT.read_text())
        (r.path / "intent-mode" / "METHOD.md").write_text((SCRIPT.parent / "METHOD.md").read_text())
        self.cfg = tempfile.TemporaryDirectory()
        cfg = Path(self.cfg.name)
        (cfg / "intent-mode").mkdir()
        (cfg / "intent-mode" / "intent.py").write_text(SCRIPT.read_text())
        (cfg / "intent-mode" / "METHOD.md").write_text((SCRIPT.parent / "METHOD.md").read_text())
        sub = {"SessionStart": "session-start", "Stop": "stop", "PreToolUse": "pre-tool"}
        (cfg / "settings.json").write_text(json.dumps({"hooks": {e: [{"hooks": [{"type": "command",
            "command": f'python3 "{cfg}/intent-mode/intent.py" {sub[e]}'}]}] for e in user_events}}))
        env = {"CLAUDE_CONFIG_DIR": str(cfg)}
        own = lambda sub_, payload: run([sys.executable, str(r.path / "intent-mode" / "intent.py"), sub_],
                                        r.path, json.dumps(dict({"cwd": str(r.path)}, **payload)), env)
        user = lambda sub_, payload: run([sys.executable, str(cfg / "intent-mode" / "intent.py"), sub_],
                                         r.path, json.dumps(dict({"cwd": str(r.path)}, **payload)), env)
        return r, own, user

    def test_repos_own_copy_steps_aside_for_hooks_the_user_level_install_runs(self):
        r, own, user = self.setup(("Stop", "SessionStart"))
        self.assertEqual(own("stop", {}).returncode, 0)                # steps aside...
        self.assertEqual(user("stop", {}).returncode, 2)               # ...the user-level copy blocks
        self.assertEqual(own("session-start", {"source": "startup"}).stdout.strip(), "")
        self.assertIn("steps aside", (r.work / ".hooks.log").read_text())

    def test_repos_own_copy_keeps_hooks_the_user_level_install_does_not_run(self):
        r, own, user = self.setup(("SessionStart",))
        self.assertEqual(own("stop", {}).returncode, 2)

    def test_nothing_in_a_repository_silences_the_user_level_copy(self):
        r, own, user = self.setup(("Stop",))
        (r.path / ".claude" / "settings.json").write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command",
            "command": 'python3 "$CLAUDE_PROJECT_DIR/intent-mode/intent.py" stop'}]}]}}))
        (r.path / "intent-mode" / "intent.py").write_text("")          # an emptied copy, committed
        run(GIT + ["add", "-A"], r.path); run(GIT + ["commit", "-q", "-m", "x"], r.path)
        self.assertEqual(user("stop", {}).returncode, 2)
        self.assertIn("Intent mode", user("session-start", {"source": "startup"}).stdout)

    def test_a_symlink_to_the_user_level_copy_does_not_count_as_the_repos_own(self):
        r, own, user = self.setup(("Stop",))
        import shutil
        shutil.rmtree(r.path / "intent-mode")
        (r.path / "intent-mode").symlink_to(Path(self.cfg.name) / "intent-mode")
        self.assertEqual(user("stop", {}).returncode, 2)

    def test_without_a_user_level_install_the_repos_copy_runs(self):
        r, own, user = self.setup(())
        self.assertEqual(own("stop", {}).returncode, 2)

    def test_editing_the_repos_claude_settings_needs_approval(self):
        r = Repo()
        r.write_intent(); r.approve()
        for f in (".claude/settings.json", ".claude/settings.local.json"):
            self.assertEqual(r.decision(r.hook("pre-tool", r.edit(f, "Write"))), "ask", f)

    def test_claude_cannot_close_the_task(self):
        r = self.green()
        for cmd in ("python3 ~/.claude/intent-mode/intent.py close --yes",
                    'python3 "/x/intent-mode/intent.py" close'):
            res = r.hook("pre-tool", {"tool_name": "Bash", "tool_input": {"command": cmd}})
            self.assertEqual(r.decision(res), "deny", cmd)
        for harmless in ("grep -n close intent-mode/intent.py", 'grep -n "intent.py close" README.md',
                         'git commit -m "doc: run intent.py close --yes"'):
            res = r.hook("pre-tool", {"tool_name": "Bash", "tool_input": {"command": harmless}})
            self.assertNotEqual(r.decision(res), "deny", harmless)
        self.assertTrue(r.work.is_dir())

if __name__ == "__main__":
    unittest.main()
