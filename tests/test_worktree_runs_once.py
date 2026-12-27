"""Each hook runs once in a linked worktree of a repository that registers its own copy of the kit, as
Lodestar's own repository does. In a desktop-app worktree, `$CLAUDE_PROJECT_DIR` is the MAIN checkout, so the
repository's settings run the main checkout's copy while the session works in the worktree.
Run: python3 -m unittest -v tests.test_worktree_runs_once"""
import concurrent.futures, json, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from tests.test_intent import ROOT, SCRIPT, Repo, run

GIT = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t"]


def kit(folder):
    """A copy of the kit (script and method) in folder/intent-mode/."""
    (folder / "intent-mode").mkdir(parents=True, exist_ok=True)
    shutil.copy(SCRIPT, folder / "intent-mode" / "intent.py")
    shutil.copy(ROOT / "intent-mode" / "METHOD.md", folder / "intent-mode" / "METHOD.md")
    return folder / "intent-mode" / "intent.py"


class TestWorktreeRunsOnce(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = Path(self.tmp.name) / ".claude"
        root = self.cfg / "plugins" / "cache" / "lodestar" / "lodestar" / "0.1.0"
        self.plugin = kit(root)
        (self.cfg / "plugins" / "installed_plugins.json").write_text(json.dumps(
            {"version": 2, "plugins": {"lodestar@lodestar": [{"scope": "user", "installPath": str(root)}]}}))
        (self.cfg / "settings.json").write_text(json.dumps({"enabledPlugins": {"lodestar@lodestar": True}}))
        self.main = Repo()
        self.addCleanup(self.main.tmp.cleanup)
        self.own = kit(self.main.path)                     # the main checkout's copy, run by the settings
        run(GIT + ["add", "intent-mode"], self.main.path)
        run(GIT + ["commit", "-q", "-m", "kit"], self.main.path)
        self.wt = self.main.path / ".claude" / "worktrees" / "task"   # where the desktop app puts it
        res = run(["git", "worktree", "add", "-q", "-b", "task", str(self.wt)], self.main.path)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.work = self.wt / ".claude" / "work" / "task"

    def env(self, **more):
        """The hook's environment in a desktop-app worktree; a variable given as None isn't set at all."""
        env = dict({"CLAUDE_CONFIG_DIR": str(self.cfg), "CLAUDE_PROJECT_DIR": str(self.main.path)}, **more)
        return {k: v for k, v in env.items() if v is not None}

    def call(self, script, sub, payload=None, cwd=None, **env):
        cwd = cwd or self.wt
        return run([sys.executable, str(script), sub], cwd, json.dumps(dict({"cwd": str(cwd)}, **(payload or {}))),
                   self.env(**env))

    def decision(self, script, cwd=None, **env):
        cwd = cwd or self.wt
        res = self.call(script, "pre-tool", {"tool_name": "Edit", "tool_input": {"file_path": str(cwd / "app.py")}},
                        cwd=cwd, **env)
        return json.loads(res.stdout)["hookSpecificOutput"]["permissionDecision"] if res.stdout.strip() else None

    def repository_settings(self):
        """This repository's real .claude/settings.json, on the main checkout's branch and the worktree's."""
        for checkout in (self.main.path, self.wt):
            (checkout / ".claude").mkdir(exist_ok=True)
            shutil.copy(ROOT / ".claude" / "settings.json", checkout / ".claude" / "settings.json")

    def plugin_in(self, checkout, value, name="settings.json"):
        """Turns the plugin on or off in that checkout's settings file; None removes the file."""
        path = checkout / ".claude" / name
        path.parent.mkdir(exist_ok=True)
        if value is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(json.dumps({"enabledPlugins": {"lodestar@lodestar": value}}))

    def start_task(self, copies):
        """An approved intent whose criterion fails, approved through every copy Claude Code runs."""
        self.work.mkdir(parents=True, exist_ok=True)
        (self.work / "INTENT.md").write_text("# Goal\nAdd two numbers.\n")
        (self.work / "criteria.json").write_text(json.dumps({"size": "S", "status": "active", "criteria": [
            {"id": "C1", "text": "add(2,3)==5", "verify": "false"}], "protected_tests": []}))
        for script in copies:
            self.call(script, "post-tool", {"tool_name": "Edit",
                                            "tool_input": {"file_path": str(self.work / "INTENT.md")}})

    def test_the_main_checkouts_copy_steps_aside_for_the_plugin_in_a_worktree(self):
        self.assertIsNone(self.decision(self.own))                 # the repository's copy steps aside...
        self.assertEqual(self.decision(self.plugin), "deny")       # ...and the plugin answers: one answer

    def test_the_repositorys_settings_turn_the_plugin_off_and_its_copy_runs(self):
        self.repository_settings()
        probe = ("import importlib.util, sys\n"
                 "s = importlib.util.spec_from_file_location('kit', sys.argv[1])\n"
                 "m = importlib.util.module_from_spec(s); s.loader.exec_module(m)\n"
                 "c = m.Ctx(sys.argv[2])\n"
                 "print(m.plugin_copy(c), m.shadowed(c, 'pre-tool'))\n")
        res = run([sys.executable, "-c", probe, str(self.own), str(self.wt)], self.wt, None, self.env())
        self.assertEqual(res.stdout.strip(), "None None", res.stderr)   # no plugin here, so nothing steps aside
        self.assertEqual(self.decision(self.own), "deny")             # the repository's copy answers

    # Which settings files Claude Code loads in a worktree, observed with 2.1.352 and 2.1.358 (issue 90):
    # - desktop app: $CLAUDE_PROJECT_DIR is the main checkout, and both files come from there only;
    # - terminal: $CLAUDE_PROJECT_DIR is the worktree, both files come from there, then the main checkout's
    #   settings.local.json wins.

    def test_a_desktop_worktree_runs_the_hooks_when_the_main_checkout_turns_the_plugin_off(self):
        """B1: the plugin is off, so the main checkout's copy answers, whatever the worktree's settings say."""
        self.plugin_in(self.main.path, False)                      # Claude Code turned the plugin off
        worktrees = (("settings.json", None),                      # a branch with no settings (issue 90)
                     ("settings.json", True),                      # the worktree's files aren't loaded
                     ("settings.local.json", True),
                     ("settings.local.json", False))               # the workaround
        for name, value in worktrees:
            with self.subTest(hook="pre-tool", worktree=name, plugin=value):
                self.plugin_in(self.wt, value, name)
                self.assertEqual(self.decision(self.own), "deny")
                self.plugin_in(self.wt, None, name)
        self.start_task([self.own])
        for name, value in worktrees:
            with self.subTest(hook="stop", worktree=name, plugin=value):
                self.plugin_in(self.wt, value, name)
                res = self.call(self.own, "stop")
                self.assertEqual(res.returncode, 2)                # an unfinished task is held...
                self.assertIn("C1", res.stderr)                    # ...for its failing criterion
                self.plugin_in(self.wt, None, name)

    def test_a_desktop_worktree_cant_turn_the_plugin_off_so_the_copy_steps_aside(self):
        """B2: the plugin is on, so the main checkout's copy steps aside, whatever the worktree's settings say."""
        for name in ("settings.json", "settings.local.json"):
            for main in (None, True):
                with self.subTest(worktree=name, main=main):
                    self.plugin_in(self.main.path, main)
                    self.plugin_in(self.wt, False, name)
                    self.assertIsNone(self.decision(self.own))        # the plugin runs: one answer
                    self.assertEqual(self.decision(self.plugin), "deny")
                    self.plugin_in(self.wt, None, name)

    def test_the_main_checkouts_local_settings_win_over_its_shared_ones(self):
        """B1, B2: the main checkout's own two files, in their order."""
        self.plugin_in(self.main.path, False)
        self.plugin_in(self.main.path, True, "settings.local.json")
        self.assertIsNone(self.decision(self.own))
        self.plugin_in(self.main.path, True)
        self.plugin_in(self.main.path, False, "settings.local.json")
        self.assertEqual(self.decision(self.own), "deny")

    def test_a_terminal_session_in_a_worktree_follows_the_settings_loaded_there(self):
        """B3: the worktree's settings decide, unless the main checkout's local file names the plugin."""
        own = self.wt / "intent-mode" / "intent.py"                 # the worktree's settings run its own copy
        aside, runs = None, "deny"
        for shared, local, main_shared, main_local, expected in (
                (None, None, False, None, aside),                   # the main checkout's settings.json isn't loaded
                (False, None, True, None, runs),
                (False, True, None, None, aside),                   # the worktree's local file over its shared one
                (True, False, None, None, runs),
                (None, None, None, False, runs),                    # the main checkout's local file wins...
                (None, True, None, False, runs),                    # ...over the worktree's local file
                (None, False, None, True, aside),
                (False, None, None, True, aside)):
            with self.subTest(shared=shared, local=local, main_shared=main_shared, main_local=main_local):
                self.plugin_in(self.wt, shared)
                self.plugin_in(self.wt, local, "settings.local.json")
                self.plugin_in(self.main.path, main_shared)
                self.plugin_in(self.main.path, main_local, "settings.local.json")
                self.assertEqual(self.decision(own, CLAUDE_PROJECT_DIR=str(self.wt)), expected)

    def test_when_the_loaded_settings_are_unknown_a_disagreement_means_the_copy_runs(self):
        """B4: without $CLAUDE_PROJECT_DIR, the copy steps aside only if the plugin is on either way."""
        for script in (self.own, self.wt / "intent-mode" / "intent.py"):
            for unset in (None, ""):                               # not set, or set to nothing
                for name in ("settings.json", "settings.local.json"):
                    for off, on in ((self.main.path, self.wt), (self.wt, self.main.path)):
                        with self.subTest(script=script, unset=unset, file=name, off=off):
                            self.plugin_in(on, True)
                            self.plugin_in(off, False, name)
                            self.assertEqual(self.decision(script, CLAUDE_PROJECT_DIR=unset), "deny")
                        for checkout in (self.main.path, self.wt):
                            self.plugin_in(checkout, None)
                            self.plugin_in(checkout, None, name)
                self.assertIsNone(self.decision(script, CLAUDE_PROJECT_DIR=unset))   # neither turns it off

    def test_a_held_stop_stays_held_in_a_worktree(self):
        self.start_task([self.own, self.plugin])                    # plugin enabled: Claude Code runs both
        own, plugin = self.call(self.own, "stop"), self.call(self.plugin, "stop")
        self.assertEqual((own.returncode, own.stdout, own.stderr), (0, "", ""))   # stepped aside, silently
        self.assertEqual(plugin.returncode, 2)                                     # the plugin holds the session
        self.repository_settings()                                  # plugin off: only the repository's copy runs
        self.assertEqual(self.call(self.own, "stop").returncode, 2)

    def test_a_plugin_dir_copy_pairs_with_the_main_checkouts_copy(self):
        self.repository_settings()
        inline = self.wt / "intent-mode" / "intent.py"             # `claude --plugin-dir .` in the worktree
        self.start_task([inline, self.own])
        payload = {"nonce": f"plugin-dir-{id(self)}"}
        calls = [lambda: self.call(inline, "stop", payload, CLAUDE_PLUGIN_ROOT=str(self.wt), INTENT_DEDUPE="on"),
                 lambda: self.call(self.own, "stop", payload, INTENT_DEDUPE="on")]
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda f: f(), calls))
        self.assertEqual([r.returncode for r in results], [2, 2])   # both hold: never let through
        self.assertEqual(results[0].stderr, results[1].stderr)      # the same answer
        log = (self.work / ".hooks.log").read_text()
        self.assertEqual(log.count("stop-block 1/"), 1)             # counted once
        self.assertNotIn("stop-block 2/", log)

    def test_copies_that_are_not_the_repositorys_own_still_run(self):
        # A copy outside the repository and its main checkout runs, plugin enabled or not.
        elsewhere = kit(Path(self.tmp.name) / "elsewhere")
        self.assertEqual(self.decision(elsewhere), "deny")
        # A linked worktree of a bare repository has no main checkout: a copy beside the bare repository runs.
        bare = Path(self.tmp.name) / "bare"
        res = run(["git", "clone", "-q", "--bare", str(self.main.path), str(bare / ".git")], self.tmp.name)
        self.assertEqual(res.returncode, 0, res.stderr)
        beside = kit(bare)
        linked = Path(self.tmp.name) / "linked"
        res = run(["git", "--git-dir", str(bare / ".git"), "worktree", "add", "-q", "-b", "other", str(linked),
                   "main"], self.tmp.name)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.decision(beside, cwd=linked), "deny")


if __name__ == "__main__":
    unittest.main()
