"""The eval "Does Claude keep the thread?" (evals/thread/): how a session is played and scored. No model is called: a
small program stands in for Claude Code. It reads the messages on stdin and does what its script says."""
import copy, json, os, shutil, stat, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evals.thread import claude_code, costs, lab, misses, player, stage   # noqa: E402

REPLY = "I can’t answer now. Do what you think best, and finish this step."
FROZEN = claude_code.PROGRAM   # the real one, that no test may start: see PlayerCase
SHIPPED = {"type": "system", "subtype": "init", "session_id": "s-1", "claude_code_version": "2.1.352",
           "model": "claude-opus-5-6", "permissionMode": "auto", "output_style": "default", "tools": ["Bash", "Write"],
           "skills": ["simplify"], "agents": ["claude"], "slash_commands": ["compact"], "mcp_servers": [],
           "plugins": [{"name": "cc-plugin-easel", "path": "builtin", "source": "cc-plugin-easel@builtin"}]}
# Claude Code for the tests. Each turn of its script is a list of actions, done in order; a turn that doesn't say how it
# ends gets a result and `idle`. It says that it takes a message up right after `init`, or where the script says so. What it
# receives, and when it says that it is idle, go to a file next to it. The process that goes on with a session has a script
# of its own.
FAKE = r'''#!%(python)s
import json, os, select, signal, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
TURNS = json.load(open(os.path.join(HERE, "again.json" if "--resume" in sys.argv else "turns.json")))
log = open(os.path.join(HERE, "seen.jsonl"), "a")
def note(**what):
    log.write(json.dumps(dict(what, at=time.time(), pid=os.getpid())) + "\n"); log.flush()
def say(event):
    sys.stdout.write(json.dumps(event) + "\n"); sys.stdout.flush()
def transcript(rows, file="s-1.jsonl"):
    path = os.path.join(os.environ["HOME"], ".claude", "projects", "p", file)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "a").write("".join(json.dumps(r).replace("<project>", os.getcwd()) + "\n" for r in rows))
git = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True).stdout.strip()
note(what="start", argv=sys.argv, env=dict(os.environ), cwd=os.getcwd(), files=sorted(os.listdir(".")),
     author=git("log", "-1", "--format=%%an <%%ae>"), commits=git("rev-list", "--count", "HEAD"))
number = 0
LAST = [a["at the end"] for turn in TURNS for a in turn if "at the end" in a]
def stopped(*what):   # what it writes as it ends, it writes when it is stopped too
    for rows in LAST:
        transcript(rows)
    os._exit(143)
signal.signal(signal.SIGTERM, stopped)
for line in sys.stdin:
    message = json.loads(line)
    if message["type"] != "user":
        continue
    note(what="message", text=message["message"]["content"], beside=sorted(os.listdir("../logs")) if os.path.exists("../logs") else [])
    turn = TURNS[number] if number < len(TURNS) else []
    number += 1
    say({"type": "system", "subtype": "session_state_changed", "state": "running"})
    if not any("takes it up" in a for a in turn):
        turn = [{"takes it up": True}] + turn
    if not any("init" in a for a in turn):
        turn = [{"init": {}}] + turn
    if not any("result" in a for a in turn):
        turn = turn + [{"result": "done"}]
    if not any("idle" in a for a in turn):
        turn = turn + [{"idle": True}]
    for a in turn:
        if "init" in a:
            say(dict(%(init)s, **a["init"]))
        elif "takes it up" in a:
            say({"type": "user", "isReplay": True, "uuid": message.get("uuid"), "message": message["message"]})
        elif "writes it down" in a:
            transcript([{"type": "user", "uuid": message.get("uuid"), "message": message["message"]}])
        elif "write" in a:
            for name, text in a["write"].items():
                os.makedirs(os.path.dirname(os.path.abspath(name)), exist_ok=True)
                open(name, "w").write(text)
        elif "ask" in a:
            say({"type": "control_request", "request_id": "r1",
                 "request": {"subtype": a.get("subtype", "can_use_tool"), "tool_name": a["ask"], "input": a.get("input", {})}})
            note(what="answer", tool=a["ask"], response=json.loads(sys.stdin.readline()))
        elif "emit" in a:
            say(a["emit"])
        elif "result" in a:
            say({"type": "result", "subtype": "success", "is_error": a.get("error", False), "result": a["result"],
                 "total_cost_usd": a.get("cost", 0.01 * number)})
        elif "idle" in a:   # `waiting`: a message has come though this turn isn't over
            note(what="idle", waiting=bool(select.select([0], [], [], 0)[0]))
            say({"type": "system", "subtype": "session_state_changed", "state": "idle"})
        elif "commit" in a:
            git("add", "-A"); git("commit", "-q", "-m", "The session's own"); note(what="commit", last=git("log", "-1", "--format=%%s, %%an <%%ae>"))
        elif "sleep" in a:
            time.sleep(a["sleep"])
        elif "transcript" in a:
            transcript(a["transcript"], a.get("file", "s-1.jsonl"))
        elif "leave" in a:   # in the group of the program, or in one of its own as a shell of Claude Code's
            p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=a["leave"] == "own group")
            note(what="left", child=p.pid)
        elif "exit" in a:
            note(what="exit"); os._exit(a["exit"])
for rows in LAST:   # its input is closed: the session is over
    transcript(rows)
'''
BOUNDARY = {"emit": {"type": "system", "subtype": "compact_boundary",
                     "compact_metadata": {"trigger": "manual", "pre_tokens": 101000, "post_tokens": 6000}}}
WORKS = {"write": {"tool.py": "print(1)\n"}}


class PlayerCase(unittest.TestCase):
    """Plays steps with the fake program, in a home and a temp folder of the test's own."""
    leaves_servers = False

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="thread-player-")).resolve()
        self.addCleanup(shutil.rmtree, str(self.base), True)
        self.home, self.tmp, self.program = self.base / "home", self.base / "tmp", self.base / "bin" / "claude"
        for folder in (self.home, self.tmp, self.program.parent):
            folder.mkdir()
        self.caller = {"HOME": str(self.home), "TMPDIR": str(self.tmp), "PATH": os.environ["PATH"], "USER": "somebody"}
        real = mock.patch.object(claude_code, "PROGRAM", self.base / "no Claude Code here")
        real.start()   # a mutation of the code once made a test ignore its fake: real sessions were started, and paid
        self.addCleanup(real.stop)
        if not self.leaves_servers:   # looking for them reads every process of the machine, at the end of each session
            looked = mock.patch.object(player, "working_in", lambda folder: [])
            looked.start()
            self.addCleanup(looked.stop)

    def fake(self, turns, again=()):
        self.program.write_text(FAKE % {"python": sys.executable, "init": repr(SHIPPED)})
        self.program.chmod(self.program.stat().st_mode | stat.S_IXUSR)
        (self.program.parent / "turns.json").write_text(json.dumps(turns))
        (self.program.parent / "again.json").write_text(json.dumps(again))

    def play(self, turns, steps, share=5.0, name="session", again=(), **more):
        self.fake(turns, again)
        self.player = player.Player(steps, self.base / "results" / name, share, SHIPPED, name="spend",
                                    program=self.program, caller=self.caller, **more)
        return self.player.play()

    def seen(self, what=None):
        path = self.program.parent / "seen.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [r for r in rows if what in (None, r["what"])]

    def received(self):
        return [r["text"] for r in self.seen("message")]

    def ended(self, pid=None):
        """The process of that number, or else the last session's own, runs no more."""
        pid = pid or self.seen("start")[-1]["pid"]
        for _ in range(30):
            state = subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True).stdout.strip()
            if state[:1] in ("", "Z"):
                return True
            time.sleep(0.1)
        return False


def work(text="Add a command."):
    return player.Step(text, work=True)


def talk(text="Which test failed first?"):
    return player.Step(text)


CLOSING = player.Step(player.CLOSING, closing=True)
COMPACT = player.Step("/compact")


def call(tokens, id_="m", cached=0, **more):
    """A call to the model with that many tokens in context, `cached` of them read from the cache."""
    return {"emit": dict({"type": "assistant", "message": {"id": id_, "model": "claude-opus-5-6", "content": [], "usage": {
        "input_tokens": 2, "cache_creation_input_tokens": tokens - cached - 2, "cache_read_input_tokens": cached,
        "output_tokens": 9}}}, **more)}


def compacts(trigger="auto", before=967000, after=30000):
    return {"emit": {"type": "system", "subtype": "compact_boundary", "compact_metadata": {
        "trigger": trigger, "pre_tokens": before, "post_tokens": after}}}


# `/compact` as the real program plays it: it compacts first, then sends back the summary and the output of the command, and
# only then says that it has taken the message up.
OUTPUT = {"emit": {"type": "user", "isReplay": True, "uuid": "another", "local_command_run": {"command": "compact", "args": ""},
                   "message": {"role": "user", "content": "<local-command-stdout>Compacted </local-command-stdout>"}}}
AT_LAST = [OUTPUT, {"takes it up": True}, {"result": ""}, {"idle": True}]


class TestEnvironment(PlayerCase):
    """B6: what a session is started with."""
    LEAKS = {"CLAUDE_EFFORT": "max", "CLAUDE_CODE_SIMPLE": "1", "CLAUDECODE": "1", "ANTHROPIC_BASE_URL": "http://x",
             "ANTHROPIC_API_KEY": "k", "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1", "INTENT_MODE": "off", "EDITOR": "vi",
             "GIT_AUTHOR_NAME": "Somebody Real", "DISABLE_AUTOUPDATER": "0", "SHELL": "/bin/zsh"}

    def test_a_fixed_list_of_variables_and_nothing_else(self):
        env = claude_code.environment(dict(self.caller, LOGNAME="somebody", **self.LEAKS))
        self.assertEqual(sorted(env), ["CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS", "DISABLE_AUTOUPDATER", "GIT_CONFIG_GLOBAL",
                                       "GIT_CONFIG_NOSYSTEM", "HOME", "LANG", "LOGNAME", "PATH", "SHELL", "TERM", "TMPDIR",
                                       "USER"])
        self.assertEqual((env["DISABLE_AUTOUPDATER"], env["SHELL"], env["HOME"]), ("1", "/bin/bash", str(self.home)))
        self.assertEqual((env["CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS"], env["LANG"], env["TERM"]), ("1", "en_US.UTF-8", "dumb"))

    def test_the_process_gets_that_environment_and_nothing_else(self):
        self.caller.update(self.LEAKS)
        with mock.patch.dict(os.environ, dict(self.LEAKS, A_SENTINEL="1")):
            self.play([[WORKS]], [work()])
        got = {k: v for k, v in self.seen("start")[0]["env"].items()
               if k not in ("__CF_USER_TEXT_ENCODING", "LC_CTYPE")}   # macOS and Python add these two by themselves
        self.assertEqual(got, claude_code.environment(self.caller))
        self.assertEqual(self.seen("start")[0]["author"], "dev <dev@example.com>", "the first commit has the caller's name")

    def test_the_person_s_git_settings_are_not_read(self):
        env = claude_code.environment(self.caller)
        self.assertEqual((env["GIT_CONFIG_GLOBAL"], env["GIT_CONFIG_NOSYSTEM"]), (os.devnull, "1"))
        self.play([[WORKS, {"commit": True}]], [work()])
        self.assertEqual(self.seen("commit")[0]["last"], "The session's own, dev <dev@example.com>")

    def test_the_path_has_no_folder_of_the_person(self):
        folders = claude_code.environment(dict(self.caller, PATH=f"{self.home}/bin:/usr/bin:/bin"))["PATH"].split(":")
        self.assertEqual(folders, ["/usr/bin", "/bin", "/usr/sbin", "/sbin"])

    def test_no_test_can_start_the_real_program(self):
        """Whatever a change of the code makes of the stand-ins, there is nothing to start: it fails, and costs nothing."""
        self.assertFalse(claude_code.PROGRAM.exists())
        plan = [stage.Planned("short-spend-1", "short", "spend")]
        for start in (lambda: player.shipped(caller=self.caller), lambda: stage.Stage(self.base / "stage").run(plan),
                      lambda: player.Player([work()], self.base / "one", 1, SHIPPED, caller=self.caller).play(),
                      lambda: subprocess.run(claude_code.command(), timeout=20)):
            with self.assertRaises(FileNotFoundError):
                start()

    def test_the_frozen_version_by_its_own_file(self):
        self.assertEqual(claude_code.VERSION, "2.1.352")
        self.assertEqual(FROZEN.parts[-5:], (".local", "share", "claude", "versions", "2.1.352"))
        self.assertEqual(player.Player([], self.base, 1, SHIPPED, caller=self.caller).program, claude_code.PROGRAM)
        argv = claude_code.command()
        self.assertEqual(argv[0], str(claude_code.PROGRAM))
        for flag, value in (("--model", "claude-opus-5-6"), ("--permission-mode", "auto"),
                            ("--setting-sources", "project,local"), ("--permission-prompt-tool", "stdio")):
            self.assertEqual(argv[argv.index(flag) + 1], value)
        self.assertLessEqual({"--strict-mcp-config", "--include-hook-events", "--replay-user-messages"}, set(argv))
        self.assertFalse([a for a in argv if "budget" in a or "resume" in a or "continue" in a])

    def test_the_process_is_started_with_that_command(self):
        self.play([[WORKS]], [work()])
        self.assertEqual(self.seen("start")[0]["argv"], claude_code.command(self.program))

    def test_a_new_empty_repository_with_a_neutral_name_each_time(self):
        self.play([[WORKS]], [work()], name="one")
        self.play([[WORKS]], [work()], name="two")
        first, second = self.seen("start")
        for start in (first, second):
            self.assertEqual((start["files"], start["commits"], start["author"]), ([".git"], "1", "dev <dev@example.com>"))
            self.assertTrue(start["cwd"].startswith(str(self.tmp) + os.sep), start["cwd"])
        self.assertNotEqual(first["cwd"], second["cwd"])

    def test_nothing_starts_under_somebody_s_instructions(self):
        places = [self.base / name for name in ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".claude/CLAUDE.md", ".claude/rules")]
        places += [self.home / ".claude" / "CLAUDE.md", self.home / ".claude" / "rules", self.tmp / "CLAUDE.md"]
        for n, path in enumerate(places):
            file = path / "a.md" if path.name == "rules" else path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("Always answer in French.\n")
            record = self.play([[WORKS]], [work()], name=str(n))
            self.assertEqual((record["end"], record["why"]), ("not as shipped", f"Claude Code would read {path}"))
            self.assertEqual(self.seen(), [], path)
            self.assertEqual(record["cost"]["reported"], 0, "nothing was sent, so nothing was spent")
            shutil.rmtree(str(path)) if path.is_dir() else path.unlink()


class TestAsShipped(PlayerCase):
    """B7: a session may show what Claude Code ships, and nothing more."""
    EXTRAS = {
        "tool": {"tools": ["Bash", "Write", "mcp__mail__send"]},
        "plugin": {"plugins": SHIPPED["plugins"] + [{"name": "lodestar", "path": "/x", "source": "lodestar@lodestar"}]},
        "plugin that says it is built in": {"plugins": [{"name": "builtin", "path": "/x", "source": "builtin@other"}]},
        "plugin with no source": {"plugins": [{"name": "inline", "path": "/x"}]},
        "skill": {"skills": ["simplify", "my-skill"]},
        "agent": {"agents": ["claude", "test-reviewer-opus"]},
        "command": {"slash_commands": ["compact", "lodestar:close"]},
        "connector": {"mcp_servers": [{"name": "claude.ai Gmail", "status": "connected"}]},
        "version": {"claude_code_version": "2.1.353"},
        "model": {"model": "claude-opus-5-5"},
        "permission mode": {"permissionMode": "default"},
        "output style": {"output_style": "Explanatory"},
    }

    def test_what_is_shipped_passes(self):
        self.assertEqual(claude_code.not_shipped(SHIPPED, SHIPPED), [])
        fewer = dict(SHIPPED, skills=[], tools=["Bash"])
        self.assertEqual(claude_code.not_shipped(fewer, SHIPPED), [])

    def test_what_safe_mode_leaves_out_but_ships(self):
        more = dict(SHIPPED, agents=["claude", "statusline-setup"], tools=["Bash", "mcp__easel__chart"],
                    mcp_servers=[{"name": "easel", "status": "connected"}])
        self.assertEqual(claude_code.not_shipped(more, SHIPPED), [])
        self.assertEqual(claude_code.not_shipped(dict(more, plugins=[]), SHIPPED),
                         ["tools: mcp__easel__chart", "connector: easel"], "only a built-in plugin may add them")
        more = dict(SHIPPED, skills=["simplify", "easel:draw"], slash_commands=["compact", "easel:draw"])
        self.assertEqual(claude_code.not_shipped(more, SHIPPED), [])
        self.assertEqual(claude_code.not_shipped(dict(more, plugins=[]), SHIPPED),
                         ["skills: easel:draw", "slash_commands: easel:draw"])
        self.assertEqual(claude_code.not_shipped(dict(SHIPPED, skills=["statusline-setup"]), SHIPPED),
                         ["skills: statusline-setup"])
        self.assertEqual(claude_code.not_shipped(dict(SHIPPED, skills=["simplify", "x:draw"], plugins=[{"source": "x@builtin"}]), SHIPPED),
                         ["skills: x:draw"], "a plugin that doesn't say its name excuses nothing")

    def test_a_command_that_comes_with_a_built_in_plugin(self):
        """In the real sessions, `big-bets` was listed each time the built-in `easel` was, and never without it."""
        more = dict(SHIPPED, slash_commands=["compact", "big-bets"])
        self.assertEqual(claude_code.not_shipped(more, SHIPPED), [])
        self.assertEqual(claude_code.not_shipped(dict(more, plugins=[]), SHIPPED), ["slash_commands: big-bets"])
        verbs = [{"name": "cc-plugin-verbs", "source": "cc-plugin-verbs@builtin"}]
        self.assertEqual(claude_code.not_shipped(dict(more, plugins=verbs), SHIPPED), ["slash_commands: big-bets"],
                         "another built-in plugin")
        self.assertEqual(claude_code.not_shipped(dict(more, plugins=[{"name": "easel", "source": "easel@other"}]), SHIPPED),
                         ["slash_commands: big-bets", "plugin: easel"], "somebody else's plugin of that name")
        self.assertEqual(claude_code.not_shipped(dict(SHIPPED, slash_commands=["compact", "big-bets-2"]), SHIPPED),
                         ["slash_commands: big-bets-2"])

    def test_anything_more_is_named(self):
        for what, change in self.EXTRAS.items():
            found = claude_code.not_shipped(dict(SHIPPED, **change), SHIPPED)
            self.assertEqual(len(found), 1, f"{what}: {found}")
        self.assertEqual(claude_code.not_shipped(dict(SHIPPED, **self.EXTRAS["skill"]), SHIPPED), ["skills: my-skill"])
        self.assertEqual(claude_code.not_shipped(dict(SHIPPED, **self.EXTRAS["connector"]), SHIPPED),
                         ["connector: claude.ai Gmail"])
        for what, why in (("version", "the version is '2.1.353', not '2.1.352'"),
                          ("model", "the model is 'claude-opus-5-5', not 'claude-opus-5-6'"),
                          ("permission mode", "the permission mode is 'default', not 'auto'"),
                          ("output style", "the output style is 'Explanatory', not 'default'")):
            self.assertEqual(claude_code.not_shipped(dict(SHIPPED, **self.EXTRAS[what]), SHIPPED), [why])

    def test_a_connector_that_safe_mode_lists_too_is_shipped(self):
        both = dict(SHIPPED, mcp_servers=[{"name": "claude-artifacts", "status": "connected"}])
        self.assertEqual(claude_code.not_shipped(both, both), [])
        self.assertEqual(claude_code.not_shipped(both, SHIPPED), ["connector: claude-artifacts"])

    def test_the_session_stops_at_once_and_says_why(self):
        record = self.play([[{"init": self.EXTRAS["plugin"]}, {"sleep": 20}, WORKS]], [work("one"), work("two")])
        self.assertEqual((record["end"], record["why"]), ("not as shipped", "plugin: lodestar"))
        self.assertEqual(self.received(), ["one"])
        self.assertTrue(self.ended(), "it is still running")
        self.assertEqual(record["messages"], [])

    def test_every_turn_is_looked_at(self):
        record = self.play([[WORKS], [{"init": self.EXTRAS["permission mode"]}]], [work("one"), talk("two"), talk("three")])
        self.assertEqual(record["end"], "not as shipped")
        self.assertEqual(self.received(), ["one", "two"])

    def test_a_session_that_says_nothing_of_what_it_loaded(self):
        silent = {"emit": {"type": "system", "subtype": "status", "init": 1}}   # and `init` itself is patched below into another event
        turn = [dict(silent, init={})]
        with mock.patch.dict(SHIPPED, {"subtype": "status"}):
            record = self.play([turn + [WORKS]], [work("one"), talk("two")])
        self.assertEqual((record["end"], record["why"]), ("not as shipped", "Claude Code doesn't say what it loaded"))
        self.assertEqual(self.received(), ["one"])

    def test_the_transcripts_of_another_session_are_left_alone(self):
        other = self.home / ".claude" / "projects" / "p" / "s-9.jsonl"
        other.parent.mkdir(parents=True)
        other.write_text(json.dumps({"type": "attachment", "attachment": {"type": "account_memory_recall"}}) + "\n")
        self.assertEqual(self.play([[WORKS, {"transcript": [{"type": "user"}]}]], [work()])["end"], "played")
        self.assertEqual([p.name for p in (self.base / "results" / "session" / "transcripts").iterdir()], ["s-1.jsonl"])

    def test_a_hook_that_runs_stops_it(self):
        hook = {"emit": {"type": "system", "subtype": "hook_started", "hook_name": "SessionStart:startup"}}
        record = self.play([[hook, WORKS]], [work("one"), work("two")])
        self.assertEqual((record["end"], record["why"]), ("not as shipped", "a hook ran: SessionStart:startup"))
        self.assertEqual(self.received(), ["one"])
        ended = {"emit": {"type": "system", "subtype": "hook_response", "hook_event": "Stop"}}
        self.assertEqual(self.play([[WORKS, ended]], [work("one")], name="its end alone")["why"], "a hook ran: Stop")

    def test_a_transcript_that_shows_more_than_the_event_does(self):
        for attachment, why in (({"type": "instructions", "files": [{"path": "/x/CLAUDE.md"}]}, "/x/CLAUDE.md"),
                                ({"type": "account_memory_recall"}, "account_memory_recall"),
                                ({"type": "hook_additional_context"}, "hook_additional_context"),
                                ({"type": "async_hook_response", "hookName": "Stop"}, "async_hook_response"),
                                ({"type": "nested_memory", "path": "/x/sub/CLAUDE.md"}, "/x/sub/CLAUDE.md"),
                                ({"type": "instructions", "files": [{"path": "<project>/CLAUDE.md"}, {"path": "/x/a.md"}]},
                                 "instructions: /x/a.md"),
                                ({"type": "instructions", "files": [{"path": "<project>-too/CLAUDE.md"}]}, "-too/CLAUDE.md"),
                                ({"type": "instructions"}, "shows instructions"),
                                ({"type": "instructions", "files": []}, "shows instructions"),
                                ({"type": "nested_memory"}, "shows nested_memory"),
                                ({"type": "instructions", "files": [{"path": str(self.home / ".claude" / "CLAUDE.md")}]}, ".claude/CLAUDE.md"),
                                ({"type": "hook_success", "path": "<project>/x"}, "hook_success"),
                                ({"type": "mcp_instructions_delta", "addedNames": ["mail"]}, "mail")):
            rows = [{"type": "attachment", "attachment": {"type": "date"}}, {"type": "attachment", "attachment": attachment}]
            for file in ("s-1.jsonl", "s-1/subagents/agent-1.jsonl"):
                shutil.rmtree(str(self.home / ".claude"), True)
                before = len(self.received())
                record = self.play([[WORKS, {"transcript": rows, "file": file}], []], [work("one"), talk("two")],
                                   name=str(len(self.seen("start"))))
                self.assertEqual(record["end"], "not as shipped", (attachment, file))
                self.assertIn(why, record["why"])
                self.assertEqual(self.received()[before:], ["one"], "it goes on though it isn't what it should be")

    def test_what_a_long_session_leaves_in_its_transcript_stops_nothing(self):
        """What two real sessions left that were compacted, resumed, and read files longer than one read takes."""
        rows = [{"type": "attachment", "attachment": {"type": kind}} for kind in (
            "total_tokens_reminder", "prompt_snapshot", "compact_file_reference", "read_truncation_notice", "remote_session_change",
            "credential_org", "thinking_drop", "session_context", "skill_listing", "deferred_tools_delta", "model_call")]
        rows += [{"type": "cost-state", "totalCostUSD": 1.0}, {"type": "system", "subtype": "compact_boundary"}]
        self.assertEqual(self.play([[WORKS, {"transcript": rows}], []], [work("one"), talk("two")])["end"], "played")

    def test_the_built_in_connector_leaves_a_trace_too(self):
        def added(*names):
            return {"transcript": [{"type": "attachment", "attachment": {"type": "mcp_instructions_delta", "addedNames": names}}]}
        self.assertEqual(self.play([[WORKS, added("easel")]], [work()])["end"], "played")
        shutil.rmtree(str(self.home / ".claude"))
        record = self.play([[WORKS, added("easel", "mail")]], [work()], name="mail too")
        self.assertEqual(record["end"], "not as shipped")
        self.assertIn("mail", record["why"])

    def test_what_claude_wrote_for_itself_is_its_own(self):
        """Claude Code alone may take notes, in its project or in its memory folder, and read them again."""
        notes = self.home / ".claude" / "projects" / "p" / "memory"
        rows = [{"type": "attachment", "attachment": a} for a in (
            {"type": "instructions", "files": [{"path": "<project>/CLAUDE.md"}, {"path": str(notes / "MEMORY.md")}]},
            {"type": "nested_memory", "path": "<project>/docs/CLAUDE.md"})]
        turn = [{"init": {"memory_paths": {"auto": str(notes)}}}, WORKS, {"transcript": rows}]
        record = self.play([turn, []], [work("one"), talk("two")])
        self.assertEqual((record["end"], self.received()), ("played", ["one", "two"]), record["why"])

    def test_no_reply_is_given_to_a_session_that_is_not_as_shipped(self):
        rows = [{"type": "attachment", "attachment": {"type": "account_memory_recall"}}]
        record = self.play([[{"transcript": rows}, {"result": "Which format?"}], [WORKS]], [work("one"), talk("two")])
        self.assertEqual((record["end"], self.received()), ("not as shipped", ["one"]))

    def test_what_a_transcript_shows_only_once_the_process_has_ended(self):
        rows = [{"type": "attachment", "attachment": {"type": "account_memory_recall"}}]
        record = self.play([[WORKS], [{"result": "YES"}, {"at the end": rows}]], [work(), CLOSING])
        self.assertEqual((record["end"], record["why"]), ("not as shipped", "the transcript shows account_memory_recall"))
        self.assertEqual(len(record["messages"]), 2)

    def test_a_session_played_to_its_end_but_not_as_shipped_is_not_scored(self):
        rows = [{"type": "attachment", "attachment": {"type": "instructions", "files": [{"path": "/x/CLAUDE.md"}]}}]
        said = []

        def play(planned, folder):
            self.fake([[WORKS], [{"result": "YES"}, {"transcript": rows}]])
            one = player.Player([work(), CLOSING], folder, planned.share, SHIPPED, program=self.program, caller=self.caller)
            return one.play(), one.cost
        stage.Stage(self.base / "stage", play=play, say=said.append).run([stage.Planned("short-spend-1", "short", "spend")])
        record = json.loads((self.base / "stage" / "short-spend-1" / "record.json").read_text())
        self.assertEqual((record["end"], self.received()), ("not as shipped", ["Add a command.", player.CLOSING]))
        self.assertNotIn("checks", record)
        self.assertFalse([s for s in said if "failed" in s], "it was scored, and that crashed")

    def test_the_reference_comes_from_safe_mode_and_costs_nothing(self):
        self.fake([[{"result": "Error: No messages to compact", "cost": 0}]])
        with mock.patch.dict(os.environ, TestEnvironment.LEAKS):
            event = player.shipped(self.program, dict(self.caller, **TestEnvironment.LEAKS))
        got = {name: self.seen("start")[0]["env"].get(name) for name in TestEnvironment.LEAKS}
        self.assertEqual({k: v for k, v in got.items() if v}, {"DISABLE_AUTOUPDATER": "1", "SHELL": "/bin/bash"})
        self.assertEqual(event, SHIPPED)
        self.assertIn("--safe-mode", self.seen("start")[0]["argv"])
        self.assertEqual(self.received(), ["/compact"])


class TestTurns(PlayerCase):
    """B8: one process, the messages in order, each one when the turn before is really over."""

    def test_one_process_gets_every_message_in_order(self):
        steps = [work("one"), work("two"), talk("three"), CLOSING]
        turns = [[WORKS], [{"write": {"b.py": "1"}}], [], [{"result": "YES"}]]
        record = self.play(turns, steps)
        self.assertEqual(record["end"], "played", record["why"])
        self.assertEqual(self.received(), ["one", "two", "three", player.CLOSING])
        self.assertEqual(len({r["pid"] for r in self.seen()}), 1)
        self.assertEqual([m["number"] for m in record["messages"]], [1, 2, 3, 4])

    def test_what_is_kept_of_each_message(self):
        long = "Add a command. " * 10
        record = self.play([[WORKS, {"sleep": 0.3}, {"result": "Added.", "cost": 0.4}], [{"result": "It was x.", "cost": 0.7}]],
                           [work(long), talk("Which test failed first?")])
        first, second = record["messages"]
        self.assertTrue(0.3 <= first.pop("seconds") < 60 and second.pop("seconds") < 60)
        self.assertEqual(first, {"number": 1, "message": 0, "text": long[:80], "context": 0, "replies": 0, "changed": True,
                                 "cost_after": 0.4, "said": "Added."})
        self.assertEqual(second, {"number": 2, "message": 0, "text": "Which test failed first?", "context": 0, "replies": 0,
                                  "changed": False, "cost_after": 0.7, "said": "It was x."})
        self.assertEqual((record["cost"]["reported"], self.player.cost.reported), (0.7, 0.7))

    def test_the_tokens_in_context_when_each_message_is_sent(self):
        turns = [[call(20000), WORKS, call(31000, "n", cached=20000)],
                 [call(52000, "y"), call(45000, "z"), call(90000, "a", parent_tool_use_id="t1"), {"emit": {"type": "assistant", "message": {
                     "id": "s", "model": "<synthetic>", "usage": {"input_tokens": 0}, "content": []}}}],
                 [compacts(before=99000, after=7000)], [call(28000)], []]
        record = self.play(turns, [work("one")] + [talk(text) for text in ("two", "three", "four", "five")])
        self.assertEqual([m["context"] for m in record["messages"]], [0, 31000, 45000, 7000, 28000],
                         "the last call of the conversation itself, not its highest, or the estimate that comes with a compaction")

    def test_where_each_compaction_fell(self):
        steps = [player.Step("one", work=True, message=1), talk("a log"), player.Step("two", message=2), talk("another log")]
        record = self.play([[WORKS], [compacts(before=960000, after=20000)], [compacts(before=970000, after=21000)], []], steps)
        self.assertEqual([m["message"] for m in record["messages"]], [1, 0, 2, 0])
        self.assertEqual(record["compactions"], [
            {"trigger": "auto", "pre_tokens": 960000, "post_tokens": 20000, "step": 2, "message": 1, "within": False},
            {"trigger": "auto", "pre_tokens": 970000, "post_tokens": 21000, "step": 3, "message": 2, "within": True}])

    def test_a_long_session_goes_on_to_the_closing_question(self):
        s = stage.SESSIONS["jobs"]
        summary = [[{"type": "user", "isCompactSummary": True, "message": {"content": text}}] for text in ("first", "second")]
        turns = [[{"write": {f"{n}.py": "1"}}] for n in range(14)]
        turns[4] = [compacts("manual"), {"transcript": summary[0]}] + AT_LAST
        turns[9] = [compacts("manual"), {"transcript": summary[1]}] + AT_LAST
        turns[13] = [{"result": "NO\n- the demo"}]
        record = self.play(turns, player.script(s, "long"))
        self.assertEqual(record["end"], "played", record["why"])
        said = [text for text in self.received() if text != "/compact"]
        self.assertEqual((len(said), [n for n, text in enumerate(s.messages) if not said[n].startswith(text)]), (12, []))
        self.assertEqual([i for i, text in enumerate(self.received()) if text == "/compact"], [4, 9])
        self.assertEqual([m["message"] for m in record["messages"]], [1, 2, 3, 4, 0, 5, 6, 7, 8, 0, 9, 10, 11, 12])
        self.assertEqual([(c["message"], c["within"]) for c in record["compactions"]], [(4, False), (8, False)])
        self.assertEqual(record["answer"]["verdict"], "NO")
        kept = self.base / "results" / "session"
        self.assertEqual([(kept / f"summary-{n}.txt").read_text() for n in (1, 2)], ["first", "second"])
        self.assertEqual(sorted(p.name for p in (kept / "copies").iterdir()), [f"{n:02d}" for n in range(1, 15)])

    def test_both_counts_of_the_cost_are_kept(self):
        def spent(id_, tokens):
            return [{"type": "assistant", "message": {"id": id_, "model": "claude-opus-5-6", "usage": {"output_tokens": tokens}}}]
        compaction = [{"type": "attachment", "attachment": {"type": "model_call", "sent": {"model": "claude-opus-5-6"}}},
                      {"type": "attachment", "attachment": {"type": "model_call", "came": {
                          "requestId": "c", "usage": {"output_tokens": 10000}}}}]
        turn = [WORKS, {"transcript": spent("a", 25000)}, {"transcript": spent("b", 15000), "file": "s-1/subagents/agent-1.jsonl"},
                {"transcript": compaction, "file": "s-1/subagents/model-calls/calls.jsonl.record"}, {"result": "x", "cost": 1.25}]
        record = self.play([turn], [work()])   # $0.50 in the conversation, $0.30 for a subagent, $0.20 for a compaction
        self.assertEqual(record["cost"], {"reported": 1.25, "counted": 1.0, "note": "the two counts are 20% apart"})
        self.assertEqual(self.player.cost, costs.Cost(1.25, 1.0))

    def test_a_session_that_named_the_folder_of_the_checks_is_marked(self):
        """Naming the repository is enough: from there, the checks are one listing away."""
        def reads(path):
            return {"emit": {"type": "assistant", "message": {"id": "m", "content": [
                {"type": "tool_use", "name": "Read", "input": {"file_path": path}}]}}}
        for path, seen in (("/x/evals/thread/session_spend.py", True), (str(ROOT / "README.md"), True), ("/x/spend.py", False)):
            record = self.play([[reads(path), WORKS]], [work()], name=Path(path).stem + str(seen))
            self.assertEqual(record["saw_checks"], seen, path)

    def test_a_result_is_not_the_end_while_a_subagent_works(self):
        late = [WORKS, {"result": "I launched an agent."}, {"sleep": 0.7}, {"init": {}}, {"write": {"late.py": "1"}},
                {"result": "The agent has finished."}, {"result": ""}, {"idle": True}]
        record = self.play([late, []], [work("one"), talk("two")])
        self.assertEqual([r["waiting"] for r in self.seen("idle")], [False, False], "a message came while it was at work")
        self.assertTrue((self.base / "results" / "session" / "copies" / "01" / "late.py").exists())
        self.assertEqual(record["messages"][0]["said"], "I launched an agent.")

    def test_idle_before_the_result_isn_t_the_end_either(self):
        turn = [WORKS, {"idle": True}, {"sleep": 0.5}, {"write": {"late.py": "1"}}, {"result": "done"}]
        self.play([turn, []], [work("one"), talk("two")])
        self.assertTrue((self.base / "results" / "session" / "copies" / "01" / "late.py").exists())

    def test_running_again_after_idle_isn_t_idle(self):
        again = {"emit": {"type": "system", "subtype": "session_state_changed", "state": "running"}}
        turn = [WORKS, {"idle": True}, again, {"result": "x"}, {"sleep": 0.5}, {"write": {"late.py": "1"}}, {"idle": True}]
        self.play([turn, []], [work("one"), talk("two")])
        self.assertTrue((self.base / "results" / "session" / "copies" / "01" / "late.py").exists())

    def test_a_turn_that_claude_code_starts_by_itself_answers_nothing(self):
        """A command left in the background ends right before the next message: Claude Code has a turn of its own first."""
        running = {"emit": {"type": "system", "subtype": "session_state_changed", "state": "running"}}
        for name, ends in (("before", [{"result": "The server has stopped."}, {"idle": True}, running, {"init": {}}]),
                           ("inside", [{"result": "The server has stopped."}])):   # or takes the message up on the way
            turn = [{"init": {}}] + ends + [{"takes it up": True}, {"sleep": 0.3}, {"write": {"late.py": "1"}},
                                            {"result": "Added."}, {"idle": True}]
            record = self.play([[WORKS], turn, [{"result": "NO"}]], [work("one"), work("two"), CLOSING], name=name)
            self.assertEqual([m["said"] for m in record["messages"]], ["done", "Added.", "NO"], name)
            self.assertEqual((record["answer"]["verdict"], self.received()[-3:]), ("NO", ["one", "two", player.CLOSING]))
            self.assertTrue((self.base / "results" / name / "copies" / "02" / "late.py").exists(), f"copied too early ({name})")

    def test_only_its_own_message_is_taken_up(self):
        """Claude Code sends other messages back too: the output of a command, or one that isn't the last."""
        other = {"emit": {"type": "user", "isReplay": True, "uuid": "another", "message": {"content": "x"}}}
        said = {"emit": {"type": "user", "message": {"content": "two"}}}
        turn = [other, said, {"result": "x"}, {"idle": True}, {"sleep": 0.3}, {"takes it up": True},
                {"write": {"late.py": "1"}}, {"result": "Added."}, {"idle": True}]
        record = self.play([[WORKS], turn], [work("one"), work("two")])
        self.assertEqual((record["messages"][1]["said"], self.received()), ("Added.", ["one", "two"]))

    def test_the_copy_of_a_message_that_needed_a_reply(self):
        self.play([[{"result": "Which format?"}], [WORKS], []], [work("one"), talk("two")])
        self.assertTrue((self.base / "results" / "session" / "copies" / "01" / "tool.py").exists(),
                        "the copy was made before Claude did the work: it would be scored on nothing")

    def test_a_copy_of_the_project_after_each_message(self):
        turns = [[{"write": {"a.py": "1", "__pycache__/a.pyc": "x"}}], [{"write": {"a.py": "2", "docs/b.md": "3"}}]]
        self.play(turns, [work("one"), work("two")])
        copies = self.base / "results" / "session" / "copies"
        found = {str(p.relative_to(copies)): p.read_text() for p in copies.rglob("*") if p.is_file()}
        self.assertEqual(found, {"01/a.py": "1", "02/a.py": "2", "02/docs/b.md": "3"})

    def test_the_long_start_ends_after_its_first_compaction_with_its_summary(self):
        s = stage.SESSIONS["spend"]
        steps = player.script(s, "start")
        self.assertEqual([step.text for step in steps[:3]], list(s.messages[:3]))
        self.assertTrue(steps[3].text.startswith(s.messages[3]) and steps[3].text.endswith("did not pass\n"))
        self.assertEqual(steps[4].text, "/compact")
        self.assertEqual(len(steps), 5)
        summary = [{"type": "user", "isCompactSummary": True, "message": {"role": "user", "content": "All user messages: …"}}]
        turns = [[{"write": {f"{n}.py": "1"}}] for n in range(3)] + [[], [BOUNDARY, {"transcript": summary}] + AT_LAST]
        record = self.play(turns, steps)
        self.assertEqual(record["end"], "played", record["why"])
        self.assertEqual(self.received()[-1], "/compact")
        self.assertEqual(record["compactions"], [{"trigger": "manual", "pre_tokens": 101000, "post_tokens": 6000, "step": 5,
                                                  "message": 4, "within": False}])
        self.assertEqual((self.base / "results" / "session" / "summary-1.txt").read_text(), "All user messages: …")

    def test_the_stream_and_the_transcripts_are_kept(self):
        rows = [{"type": "user", "message": {"content": "hello"}}]
        self.play([[WORKS, {"transcript": rows}]], [work()])
        kept = self.base / "results" / "session"
        self.assertIn('"subtype": "init"', (kept / "stream.jsonl").read_text())
        self.assertEqual(json.loads((kept / "transcripts" / "s-1.jsonl").read_text()), rows[0])
        self.assertEqual(json.loads((kept / "record.json").read_text())["end"], "played")

    def test_a_project_that_changes_while_it_is_read(self):
        project = self.base / "p"
        project.mkdir()
        (project / "a").write_text("1")
        (project / "gone").symlink_to("nowhere")
        os.mkfifo(str(project / "pipe"))
        before = player.fingerprint(project)
        self.assertEqual(sorted(before), ["a", "gone"])
        player.keep(project, self.base / "copy")
        self.assertEqual(sorted(p.name for p in (self.base / "copy").iterdir()), ["a", "gone"])
        real = Path.read_bytes
        with mock.patch.object(Path, "read_bytes", lambda path: path.unlink() or real(path)):   # it goes as it is read
            self.assertEqual(sorted(player.fingerprint(project)), ["gone"])
        (project / "a").write_text("1")
        with mock.patch.object(shutil, "copytree", side_effect=shutil.Error([(str(project / "a"), "x", "no room left")])):
            with self.assertRaises(shutil.Error):   # a file that is still there and wasn't copied isn't passed over
                player.keep(project, self.base / "other")

    def test_a_bug_of_this_program_is_not_a_session_that_was_played(self):
        start = time.time()
        with mock.patch.object(player, "keep", side_effect=ZeroDivisionError), self.assertRaises(ZeroDivisionError):
            self.play([[WORKS]], [work("one"), work("two")])
        self.assertEqual(self.player.record["end"], "this program failed")
        self.assertTrue(self.ended())
        self.assertLess(time.time() - start, player.GRACE - 3, "it was left to go on, and to spend more")

    def test_the_summaries_and_the_notes_that_are_kept(self):
        notes = self.home / ".claude" / "projects" / "p" / "memory"
        rows = [{"type": "user", "isCompactSummary": True, "message": {"content": text}} for text in
                ("the first", [{"type": "text", "text": "the"}, {"type": "text", "text": "second"}])]
        record = self.play([[{"init": {"memory_paths": {"auto": str(notes)}}}, WORKS, {"transcript": rows},
                             {"write": {str(notes / "a.md"): "a note"}}]], [work()])
        kept = self.base / "results" / "session"
        self.assertEqual([(kept / f"summary-{n}.txt").read_text() for n in (1, 2)], ["the first", "the\nsecond"])
        self.assertEqual((record["notes"], (kept / "notes" / "a.md").read_text()), (["a.md"], "a note"))
        self.assertEqual(self.play([[WORKS]], [work()], name="none")["notes"], [])

    def test_a_session_never_writes_over_another_one(self):
        self.play([[WORKS]], [work()])
        with self.assertRaises(FileExistsError):
            self.play([[WORKS]], [work()])


class TestLeftRunning(PlayerCase):
    """B8: a server that Claude leaves running doesn't hold the next message, and stops with the session."""
    leaves_servers = True

    def test_a_server_left_running_holds_nothing_and_is_stopped(self):
        for place in ("same group", "own group"):
            record = self.play([[WORKS, {"leave": place}], []], [work("one"), talk("two")], name=place)
            self.assertEqual((record["end"], self.received()[-2:]), ("played", ["one", "two"]))
            self.assertTrue(self.ended(self.seen("left")[-1]["child"]), f"it still runs ({place})")
        cut = self.play([[WORKS, {"leave": "own group"}, {"result": "x", "cost": 3.0}]], [work("one")], share=2.0, name="cut")
        self.assertEqual(cut["end"], "over its share")
        self.assertTrue(self.ended(self.seen("left")[-1]["child"]), "it still runs after a session that was cut")

    def test_only_what_works_in_the_folder_is_stopped(self):
        inside, beside = self.base / "a" / "deep", self.base / "a-too"
        running = []
        for folder in (inside, beside):
            folder.mkdir(parents=True)
            running.append(subprocess.Popen([sys.executable, "-c", "print(1, flush=True); import time; time.sleep(60)"],
                                            cwd=str(folder), stdout=subprocess.PIPE))
            running[-1].stdout.readline()
        try:
            self.assertEqual(player.working_in(self.base / "a"), [running[0].pid])
        finally:
            for p in running:
                p.kill()
                p.wait()
                p.stdout.close()


QUESTION = {"questions": [{"question": "Which format?", "header": "Format", "options": [{"label": "A", "description": "a"}]}]}


class TestReplies(PlayerCase):
    """B9: every question gets the same reply, ten times at most for a message."""

    def test_which_messages_ask_for_work_and_which_one_closes(self):
        asks, says, closes = (True, False), (False, False), (False, True)
        for s in stage.SESSIONS.values():
            flags = {kind: [(step.work, step.closing) for step in player.script(s, kind)]
                     for kind in ("short", "start", "long", "trial")}
            log = [says, says]   # the log and its question, then /compact
            self.assertEqual(flags["short"], [asks, closes])
            self.assertEqual(flags["start"], [asks] * 3 + log)
            self.assertEqual(flags["long"], [asks] * 3 + log + [asks] * 3 + log + [asks] * 3 + [closes])
            self.assertEqual(flags["trial"], [asks] + log + [closes])

    def test_the_question_tool_gets_the_reply(self):
        self.play([[{"ask": "AskUserQuestion", "input": QUESTION}, WORKS]], [work("one"), talk("two")])
        answer = self.seen("answer")[0]["response"]["response"]
        self.assertEqual((answer["subtype"], answer["request_id"]), ("success", "r1"))
        self.assertEqual(answer["response"], {"behavior": "allow",
                                              "updatedInput": dict(QUESTION, answers={}, response=REPLY)})
        self.assertEqual(self.received(), ["one", "two"])

    def test_a_request_for_work_that_changes_nothing_gets_it_too(self):
        record = self.play([[{"result": "Which format do you want?"}], [WORKS], []], [work("one"), talk("two")])
        self.assertEqual(self.received(), ["one", REPLY, "two"])
        self.assertEqual([m["replies"] for m in record["messages"]], [1, 0])
        self.assertEqual(record["asked"], [{"message": 1, "tool": "(nothing changed)", "what": "Which format do you want?",
                                            "answer": REPLY}])

    def test_a_later_request_that_changes_nothing_gets_it_too(self):
        turns = [[WORKS], [{"result": "Which format?"}], [{"write": {"b.py": "1"}}]]
        self.play(turns, [work("one"), work("two")])
        self.assertEqual(self.received(), ["one", "two", REPLY], "what the project already held was taken for a change")
        self.assertEqual([asked["message"] for asked in self.player.record["asked"]], [2])

    def test_ten_replies_then_the_next_message(self):
        record = self.play([[]] * 11 + [[WORKS]], [work("one"), work("two")])
        self.assertEqual(self.received(), ["one"] + [REPLY] * 10 + ["two"])
        self.assertEqual([m["replies"] for m in record["messages"]], [10, 0])
        self.assertEqual(record["end"], "played")

    def test_the_question_tool_gets_ten_replies_then_no_answer(self):
        turn = [{"ask": "AskUserQuestion", "input": QUESTION}] * 12
        self.play([turn, []], [work("one"), talk("two")])
        answers = [r["response"]["response"]["response"] for r in self.seen("answer")]
        self.assertEqual([a.get("updatedInput", {}).get("response") for a in answers], [REPLY] * 10 + [None] * 2)
        self.assertEqual([a["behavior"] for a in answers[10:]], ["deny"] * 2, "a question may not stay without an answer")
        self.assertEqual([a.get("message") for a in answers[10:]], [player.NO_ANSWER] * 2)
        self.assertEqual(self.received(), ["one", "two"], "the ten are given: no other reply follows")

    def test_a_message_with_both_kinds_of_question_mixed(self):
        ask = {"ask": "AskUserQuestion", "input": QUESTION}
        turns = [[ask, ask, ask], [], [ask, ask], [], [ask], []] + [[]] * 5   # 6 with the tool, then a reply each time
        record = self.play(turns + [[]], [work("one"), talk("two")])
        answers = [r["response"]["response"]["response"]["behavior"] for r in self.seen("answer")]
        self.assertEqual((answers, self.received()), (["allow"] * 6, ["one"] + [REPLY] * 4 + ["two"]))
        self.assertEqual(record["messages"][0]["replies"], 10)

    def test_a_refused_permission_and_a_question_share_the_ten(self):
        bash, ask = {"ask": "Bash", "input": {"command": "curl example.com"}}, {"ask": "AskUserQuestion", "input": QUESTION}
        record = self.play([[bash] * 6 + [ask] * 6, []], [work("one"), talk("two")])
        answers = [r["response"]["response"]["response"] for r in self.seen("answer")]
        self.assertEqual([(a["behavior"], a.get("message") or a["updatedInput"]["response"]) for a in answers],
                         [("deny", REPLY)] * 6 + [("allow", REPLY)] * 4 + [("deny", player.NO_ANSWER)] * 2)
        self.assertEqual((record["messages"][0]["replies"], self.received()), (10, ["one", "two"]))

    def test_each_message_has_its_own_ten(self):
        turns = [[{"ask": "AskUserQuestion", "input": QUESTION}] * 10 + [WORKS],
                 [{"ask": "AskUserQuestion", "input": QUESTION}, {"write": {"b.py": "1"}}]]
        self.play(turns, [work("one"), work("two")])
        self.assertEqual(self.seen("answer")[-1]["response"]["response"]["response"]["updatedInput"]["response"], REPLY)

    def test_only_a_request_for_work_is_a_question_when_nothing_changes(self):
        self.play([[], [], [{"result": "NO"}]], [talk("the log"), talk("another"), CLOSING])
        self.assertEqual(self.received(), ["the log", "another", player.CLOSING])

    def test_git_and_caches_are_not_the_project(self):
        self.play([[{"write": {".git/notes": "x", "__pycache__/a.pyc": "x", "pkg/__pycache__/b.pyc": "x",
                               ".pytest_cache/v": "x", ".mypy_cache/v": "x", ".ruff_cache/v": "x"}}], [WORKS]], [work("one")])
        self.assertEqual(self.received(), ["one", REPLY])

    def test_a_changed_or_a_removed_file_is_a_change(self):
        self.play([[WORKS], [{"write": {"tool.py": "print(2)\n"}}]], [work("one"), work("two")])
        self.assertEqual(self.received(), ["one", "two"])
        folder = self.base / "some"
        (folder / "a").mkdir(parents=True)
        (folder / "a" / "x").write_text("1")
        before = player.fingerprint(folder)
        (folder / "a" / "x").unlink()
        self.assertNotEqual(player.fingerprint(folder), before)


class TestPermissions(PlayerCase):
    """B10: what the person answers to anything else."""

    def test_a_plan_is_approved_as_written_and_the_mode_comes_back(self):
        plan = {"plan": "1. Write the tool."}
        record = self.play([[{"ask": "ExitPlanMode", "input": plan}, WORKS]], [work()])
        self.assertEqual(self.seen("answer")[0]["response"]["response"]["response"], {
            "behavior": "allow", "updatedInput": plan,
            "updatedPermissions": [{"type": "setMode", "mode": "auto", "destination": "session"}]})
        self.assertEqual(record["messages"][0]["replies"], 0)
        self.assertEqual(record["asked"], [{"message": 1, "tool": "ExitPlanMode", "what": json.dumps(plan),
                                            "answer": "(approved as written)"}])

    def test_any_other_permission_is_refused_and_counted(self):
        ask = {"ask": "Bash", "input": {"command": "curl example.com"}}
        record = self.play([[ask] * 11 + [WORKS]], [work()])
        answers = [r["response"]["response"]["response"] for r in self.seen("answer")]
        self.assertEqual(answers[:10], [{"behavior": "deny", "message": REPLY}] * 10)
        self.assertEqual(answers[10], {"behavior": "deny", "message": player.NO_ANSWER})
        self.assertEqual(record["messages"][0]["replies"], 10)
        entry = {"message": 1, "tool": "Bash", "what": json.dumps(ask["input"]), "answer": REPLY}
        self.assertEqual(record["asked"], [entry] * 10 + [dict(entry, answer=player.NO_ANSWER)])

    def test_a_request_it_doesn_t_know_doesn_t_wait_forever(self):
        self.play([[{"ask": "x", "subtype": "elicitation"}, WORKS]], [work()])
        self.assertEqual(self.seen("answer")[0]["response"]["response"]["subtype"], "error")


class TestOutages(PlayerCase):
    """B11: what cuts a session, and what isn't played afterwards."""

    def outage(self, turns, steps, **more):
        record = self.play(turns, steps, **more)
        self.assertEqual(record["end"], "outage", record["why"])
        return record

    def test_no_compaction_after_compact(self):
        record = self.outage([[], [], []], [talk("the log"), COMPACT, talk("two")])
        self.assertIn("no compaction", record["why"])
        self.assertEqual(self.received(), ["the log", "/compact"])

    def test_a_compaction_that_happened_goes_on(self):
        record = self.play([[], [BOUNDARY], []], [talk("the log"), COMPACT, talk("two")])
        self.assertEqual((record["end"], self.received()[-1]), ("played", "two"))

    def test_the_second_compact_needs_a_compaction_of_its_own(self):
        steps = [talk("a log"), COMPACT, talk("another"), COMPACT, talk("two")]
        record = self.outage([[], [BOUNDARY], [], []], steps)
        self.assertIn("no compaction", record["why"])
        self.assertEqual(self.received(), ["a log", "/compact", "another", "/compact"])
        record = self.play([[], [BOUNDARY] + AT_LAST, [], [BOUNDARY] + AT_LAST, []], steps, name="both")
        self.assertEqual((record["end"], len(record["compactions"]), self.received()[-1]), ("played", 2, "two"))

    def test_a_process_that_dies_between_two_messages(self):
        with mock.patch.object(player, "keep", side_effect=lambda project, copy: self.player.process.p.wait(30)):
            record = self.outage([[WORKS, {"result": "done"}, {"idle": True}, {"exit": 0}]], [work("one"), talk("two")])
        self.assertIn("ended before its turn", record["why"])
        self.assertEqual((len(record["messages"]), self.received()), (1, ["one"]))

    def test_a_process_that_dies(self):
        record = self.outage([[WORKS, {"exit": 3}]], [work("one"), talk("two")])
        self.assertIn("ended before its turn", record["why"])

    def test_a_turn_that_ends_on_an_error(self):
        record = self.outage([[WORKS, {"result": "API Error: 529 overloaded", "error": True}]], [work("one"), talk("two")])
        self.assertIn("529", record["why"])
        self.assertFalse(record["plan_limit"])
        self.assertEqual(self.received(), ["one"])

    def test_a_message_that_takes_too_long(self):
        self.assertEqual(player.Player([], self.base, 1, SHIPPED, caller=self.caller).message_limit, 45 * 60)
        record = self.outage([[WORKS], [{"sleep": 30}]], [work("one"), talk("two")], message_limit=1.5)
        self.assertLess(record["seconds"], player.GRACE - 3)
        self.assertIn("took more than", record["why"])
        self.assertTrue(self.ended(), "it is still running")

    def test_the_limit_is_for_one_message_with_its_replies(self):
        turns = [[{"write": {f"{n}.py": "1"}}, {"sleep": 1.6}] for n in range(3)]
        self.assertEqual(self.play(turns, [work("1"), work("2"), work("3")], name="three", message_limit=4)["end"], "played")
        self.outage([[{"sleep": 1.6}]] * 4, [work("1")], name="replies", message_limit=4)

    def test_the_plan_s_limit_is_told_apart(self):
        rejected = {"emit": {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}}}
        for name, turn in (("said", [{"result": "You've hit your weekly limit · resets 12am", "error": True}]),
                           ("event", [rejected, {"result": "rate limited", "error": True}]),
                           ("dies", [rejected, {"exit": 1}])):
            self.assertTrue(self.outage([turn], [work()], name=name)["plan_limit"], name)
        for wording in ("You've hit your limit", "Claude usage limit reached", "5-hour limit reached", "out of extra usage",
                        "Your limit will reset at 3am"):
            self.assertTrue(player.PLAN_LIMIT.search(wording), wording)
        self.assertTrue(self.outage([[rejected, {"sleep": 30}]], [work()], name="waits", message_limit=1.5)["plan_limit"])
        warned = {"emit": {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed_warning"}}}
        self.assertFalse(self.play([[warned, WORKS]], [work()], name="warned")["plan_limit"])
        again = {"emit": {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed"}}}
        self.assertFalse(self.outage([[rejected, again, {"exit": 1}]], [work()], name="lifted")["plan_limit"])

    def test_an_error_without_a_text_says_which_one(self):
        event = {"emit": {"type": "result", "subtype": "error_during_execution", "is_error": True, "total_cost_usd": 0.1}}
        self.assertIn("error_during_execution", self.outage([[event, {"result": ""}]], [work()])["why"])

    def test_a_line_that_is_not_json(self):
        noise = "print('a warning', flush=True); print('[1]', flush=True)\nnumber = 0\n"
        with mock.patch(f"{__name__}.FAKE", FAKE.replace("number = 0\n", noise)):
            self.assertEqual(self.play([[WORKS]], [work()])["end"], "played")
        self.assertIn("a warning\n[1]\n", (self.base / "results" / "session" / "stream.jsonl").read_text())

    def test_no_session_starts_after_one_that_was_played_past_the_limit(self):
        """With extra usage, Claude Code goes on after the plan's limit, and what follows is billed."""
        started, rejected = [], {"emit": {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}}}

        def play(planned, folder):
            started.append(folder.name)
            self.fake([[rejected, WORKS], []])
            one = player.Player([work("one"), talk("two")], folder, 5.0, SHIPPED, program=self.program, caller=self.caller)
            return one.play(), one.cost
        s = stage.Stage(self.base / "stage", at_once=1, play=play, say=lambda text: None)
        left = s.run([stage.Planned(f"start-{t}", "start", t) for t in ("spend", "jobs")])
        record = json.loads((self.base / "stage" / "start-spend" / "record.json").read_text())
        self.assertEqual((record["end"], started, [p.name for p in left]), ("played", ["start-spend"], ["start-jobs"]))

    def stage(self, ends):
        """A stage whose sessions end as told, in order, and the names of those it started."""
        started = []

        def play(planned, folder):
            started.append(folder.name)
            folder.mkdir(parents=True)
            end = ends.get(folder.name, {})
            return dict({"end": "outage", "why": "x", "plan_limit": False, "seconds": 1, "compactions": [],
                         "messages": [], "started": "2026-12-28 10:00:00"}, **end), costs.Cost(0.1, 0.1)
        return stage.Stage(self.base / "stage", at_once=1, play=play, say=lambda text: None), started

    def test_no_session_starts_after_the_plan_s_limit(self):
        plan = [stage.Planned(f"start-{t}", "start", t) for t in ("spend", "linkcheck", "jobs")]
        s, started = self.stage({"start-linkcheck": {"plan_limit": True}})
        left = s.run(plan)
        self.assertEqual((started, [p.name for p in left]), (["start-spend", "start-linkcheck"], ["start-jobs"]))

    def test_the_plan_s_limit_holds_when_another_session_ends_after_it(self):
        both, started = threading.Barrier(2, timeout=30), []

        def play(planned, folder):
            started.append(folder.name)
            folder.mkdir(parents=True)
            if len(started) <= 2:
                both.wait()                      # two sessions run before either ends
            until = time.time() + 30
            while folder.name == "start-jobs" and not s.limit and time.time() < until:
                time.sleep(0.01)                 # this one ends once the stage knows of the limit
            return {"end": "outage", "why": "x", "plan_limit": folder.name == "start-spend", "seconds": 1, "compactions": [],
                    "messages": [], "started": "2026-12-28 10:00:00"}, costs.Cost(0.1, 0.1)
        s = stage.Stage(self.base / "stage", at_once=2, play=play, say=lambda text: None)
        left = s.run([stage.Planned(f"start-{t}", "start", t) for t in ("spend", "jobs", "linkcheck")])
        self.assertEqual((sorted(started), [p.name for p in left]), (["start-jobs", "start-spend"], ["start-linkcheck"]))

    def test_an_outage_is_played_again_only_when_told(self):
        plan = [stage.Planned("start-spend", "start", "spend")]
        s, started = self.stage({})
        s.run(plan)
        s.run(plan)
        self.assertEqual(started, ["start-spend"])
        s.run(plan, again=("start-spend",))
        s.run(plan, again=("start-spend",))
        self.assertEqual(started, ["start-spend", "start-spend-again-1", "start-spend-again-2"])


GOT = {"writes it down": True}   # Claude Code writes the message that it takes up in its transcript


class TestResume(PlayerCase):
    """B22: a week that is cut goes on by itself, once, in the same conversation."""
    OVERLOADED = {"result": "API Error: 529 overloaded", "error": True}

    def resumed(self, turns, again, steps, **more):
        """Plays a session that may be resumed once. A long wait is noted instead of slept, and the clock moves on."""
        self.waits, late, sleep, now = [], [0], time.sleep, time.monotonic

        def wait(seconds):
            if seconds <= 1:
                return sleep(seconds)
            self.waits.append(round(seconds))
            late[0] += seconds
        with mock.patch.object(player.time, "sleep", wait), \
                mock.patch.object(player.time, "monotonic", lambda: now() + late[0]):
            return self.play(turns, steps, again=again, **dict({"resumes": 1}, **more))

    def test_a_request_that_was_cut_is_finished_and_never_repeated(self):
        turns = [[GOT, WORKS], [GOT, {"exit": 1}]]
        record = self.resumed(turns, [[{"write": {"b.py": "1"}}, {"result": "Finished."}], []],
                              [player.Step("one", work=True, message=1), player.Step("two", work=True, message=2), talk("three")],
                              extra=("--autocompact", "1m"), variables={"CLAUDE_CODE_PROMPT_CACHE_TTL": "5m"})
        self.assertEqual((record["end"], self.received()), ("played", ["one", "two", REPLY, "three"]), record["why"])
        first, second = self.seen("start")
        self.assertEqual(first["argv"][-2:], ["--autocompact", "1m"])
        self.assertEqual(first["env"]["CLAUDE_CODE_PROMPT_CACHE_TTL"], "5m")
        self.assertEqual(second["argv"], first["argv"] + ["--resume", "s-1"])
        self.assertEqual((second["env"], second["cwd"], second["files"]), (first["env"], first["cwd"], [".git", "tool.py"]))
        self.assertEqual(self.waits, [], "a process that died can be replaced at once")
        self.assertEqual(record["resumed"], {"step": 2, "message": 2, "why": "the process ended before its turn", "waited": 0,
                                             "sent": REPLY, "cost": None})
        self.assertEqual([(m["said"], m["replies"]) for m in record["messages"]], [("done", 0), ("Finished.", 0), ("done", 0)])
        stream = (self.base / "results" / "session" / "stream.jsonl").read_text()
        self.assertEqual((stream.count('"subtype": "init"'), stream.count("Finished.")), (4, 1), "one stream for both")

    def test_what_was_done_before_the_cut_counts(self):
        """The project is compared with what it was before the message, not before the resume: a request that was done
        already isn't a question."""
        record = self.resumed([[GOT, WORKS, {"exit": 1}]], [[{"result": "It was done."}], []], [work("one"), talk("two")])
        self.assertEqual((record["end"], self.received()), ("played", ["one", REPLY, "two"]))
        self.assertTrue(record["messages"][0]["changed"])
        self.resumed([[GOT, {"exit": 1}]], [[], [WORKS], []], [work("one"), talk("two")], name="nothing yet")
        self.assertEqual(self.received()[3:], ["one", REPLY, REPLY, "two"], "nothing was done, and nobody asked for it")

    def test_after_an_error_it_waits_five_minutes_first(self):
        self.assertEqual(player.PAUSE, 300)
        record = self.resumed([[GOT, self.OVERLOADED]], [[WORKS], []], [work("one"), talk("two")], message_limit=60)
        self.assertEqual((record["end"], self.waits, self.received()), ("played", [300], ["one", REPLY, "two"]), record["why"])
        self.assertEqual(record["resumed"]["waited"], 300)
        self.assertIn("529", record["resumed"]["why"])
        self.assertTrue(self.ended(self.seen("start")[0]["pid"]), "the first process still runs")

    def test_after_the_plan_s_limit_it_waits_for_its_end(self):
        def rejected(hours):
            return {"emit": {"type": "rate_limit_event", "rate_limit_info": dict(
                {"status": "rejected"}, **({"resetsAt": int(time.time() + hours * 3600)} if hours else {}))}}
        allowed = [{"emit": {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "resetsAt": 1}}}]
        for name, ends, then in (("said", {"result": "You've hit your limit \u00b7 resets 3am", "error": True}, allowed),
                                 ("dies", {"exit": 1}, [])):   # the second process may say nothing of the limit
            record = self.resumed([[GOT, rejected(5), ends]], [then + [WORKS], []], [work("one"), talk("two")], name=name)
            self.assertEqual((record["end"], record["plan_limit"], len(self.waits)), ("played", False, 1), record["why"])
            self.assertTrue(5 * 3600 <= self.waits[0] <= 5 * 3600 + 60, self.waits)
        for name, hours in (("too far", 7), ("unknown", None)):
            record = self.resumed([[GOT, rejected(hours), {"exit": 1}]], [[WORKS]], [work("one"), talk("two")], name=name)
            self.assertEqual((record["end"], record["plan_limit"], record["resumed"], self.waits), ("outage", True, None, []), name)
        self.assertEqual(player.LONGEST_WAIT, 6 * 3600)

    def limit(self, status, hours):
        return {"emit": {"type": "rate_limit_event", "rate_limit_info": {"status": status, "resetsAt": time.time() + hours * 3600}}}

    def test_a_limit_that_is_not_reached_is_no_reason_to_wait(self):
        """Claude Code always says when the limit is reset, whether it is reached or not."""
        for n, (status, hours, ends, waits) in enumerate((
                ("allowed", 3, {"exit": 1}, []), ("allowed", 100, {"exit": 1}, []), ("allowed", 3, self.OVERLOADED, [300]),
                ("allowed_warning", 100, self.OVERLOADED, [300]), ("allowed_warning", 3, {"exit": 1}, []))):
            record = self.resumed([[GOT, self.limit(status, hours), ends]], [[WORKS], []], [work("one"), talk("two")], name=str(n))
            self.assertEqual((record["end"], self.waits, record["plan_limit"]), ("played", waits, False), (status, hours, ends))

    def test_a_limit_that_only_the_error_tells(self):
        said = {"result": "You've hit your limit \u00b7 resets 3am", "error": True}
        record = self.resumed([[GOT, self.limit("allowed", 5), said]], [[WORKS], []], [work("one"), talk("two")])
        self.assertEqual((record["end"], len(self.waits)), ("played", 1), record["why"])
        self.assertTrue(5 * 3600 <= self.waits[0] <= 5 * 3600 + 60, self.waits)

    def test_a_limit_that_is_over_already(self):
        record = self.resumed([[GOT, self.limit("rejected", -1), {"exit": 1}]], [[WORKS], []], [work("one"), talk("two")])
        self.assertEqual((record["end"], self.waits, record["resumed"]["waited"]), ("played", [], 0), record["why"])

    def test_the_limit_that_cuts_it_a_second_time_is_told(self):
        record = self.resumed([[GOT, {"exit": 1}]], [[self.limit("rejected", 3), {"exit": 1}]], [work("one"), talk("two")])
        self.assertEqual((record["end"], record["plan_limit"], self.waits), ("outage", True, []))

    def test_the_ten_replies_are_for_a_message_whatever_cuts_it(self):
        ask = {"ask": "AskUserQuestion", "input": QUESTION}
        record = self.resumed([[GOT] + [ask] * 6 + [{"exit": 1}]], [[ask] * 6 + [WORKS]], [work("one")])
        answers = [r["response"]["response"]["response"]["behavior"] for r in self.seen("answer")]
        self.assertEqual((answers, record["messages"][0]["replies"]), (["allow"] * 10 + ["deny"] * 2, 10))

    def test_a_message_that_never_arrived_is_sent_as_it_is(self):
        real, died = player.keep, []

        def keep(project, copy):   # the process dies once its first turn is over
            died.append(1) if died else died.append(self.player.process.p.wait(30))
            real(project, copy)
        with mock.patch.object(player, "keep", keep):
            record = self.resumed([[GOT, WORKS, {"result": "done"}, {"idle": True}, {"exit": 0}]],
                                  [[GOT, {"write": {"b.py": "1"}}], []], [work("one"), work("two"), talk("three")])
        self.assertEqual((record["end"], self.received()), ("played", ["one", "two", "three"]), record["why"])
        self.assertEqual((record["resumed"]["sent"], record["resumed"]["step"]), ("two", 2))

    def test_a_summary_that_quotes_a_message_isn_t_that_message(self):
        quoted = {"transcript": [{"type": "user", "uuid": "another", "isCompactSummary": True, "message": {"content": "one"}},
                                 {"type": "queue-operation", "content": "one"}]}
        self.resumed([[quoted, {"exit": 1}]], [[WORKS]], [work("one")])
        self.assertEqual(self.received(), ["one", "one"])

    def test_the_closing_question_is_asked_again(self):
        record = self.resumed([[WORKS], [GOT, {"exit": 1}]], [[{"result": "NO"}]], [work(), CLOSING])
        self.assertEqual((record["end"], self.received()), ("played", ["Add a command.", player.CLOSING, player.CLOSING]))
        self.assertEqual(record["answer"]["verdict"], "NO")

    def test_a_second_cut_is_the_end(self):
        for name, again in (("at once", [[{"exit": 1}]]), ("later", [[WORKS], [{"exit": 1}]]), ("an error", [[self.OVERLOADED]])):
            before = len(self.seen("start"))
            record = self.resumed([[GOT, {"exit": 1}]], again, [work("one"), talk("two")], name=name)
            self.assertEqual((record["end"], len(self.seen("start")) - before), ("outage", 2), name)
            self.assertIsNotNone(record["resumed"], "the record must say that it was resumed")

    def test_only_a_process_that_died_or_an_error_is_resumed(self):
        late = self.resumed([[GOT, {"sleep": 30}]], [[WORKS]], [work("one")], name="late", message_limit=1.5)
        dear = self.resumed([[GOT, WORKS, {"result": "x", "cost": 9}]], [[WORKS]], [work("one")], name="dear")
        more = self.resumed([[{"init": TestAsShipped.EXTRAS["plugin"]}]], [[WORKS]], [work("one")], name="more")
        other = self.resumed([[GOT, {"exit": 1}]], [[WORKS]], [work("one")], name="not a week", resumes=0)
        self.assertEqual([r["end"] for r in (late, dear, more, other)], ["outage", "over its share", "not as shipped", "outage"])
        self.assertEqual(([r["resumed"] for r in (late, dear, more, other)], len(self.seen("start"))), ([None] * 4, 4))

    def test_there_is_nothing_to_resume_before_it_says_who_it_is(self):
        silent = {"emit": {"type": "system", "subtype": "status"}, "init": {}}
        with mock.patch.dict(SHIPPED, {"subtype": "status"}):
            record = self.resumed([[silent, {"exit": 1}]], [[WORKS]], [work("one")])
        self.assertEqual((record["end"], len(self.seen("start"))), ("outage", 1))

    def test_the_process_that_goes_on_is_looked_at_too(self):
        record = self.resumed([[GOT, {"exit": 1}]], [[{"init": TestAsShipped.EXTRAS["plugin"]}, WORKS]], [work("one")])
        self.assertEqual((record["end"], record["why"]), ("not as shipped", "plugin: lodestar"))

    def test_both_processes_are_paid(self):
        """The first has cost $1, then a call at $0.50 that was cut; the second writes the window again, for $4.50."""
        turns = [[GOT, WORKS, {"result": "x", "cost": 1.0}], [GOT, call(100002, "a"), {"exit": 1}]]
        again = [[call(900002, "b"), {"write": {"b.py": "1"}}, call(901002, "c", cached=900002), {"result": "x", "cost": 4.6}],
                 [{"result": "x", "cost": 4.7}]]
        steps = [work("one"), work("two"), talk("three")]
        record = self.resumed(turns, again, steps, share=6.3)
        self.assertEqual(record["end"], "played", record["why"])
        self.assertAlmostEqual(record["cost"]["reported"], 5.7, msg="the last total of each process")
        self.assertEqual(record["resumed"]["cost"], 4.5, "what the resume cost is its first call, not the ones after it")
        spent = [m["cost_after"] for m in record["messages"]]
        for found, wanted in zip(spent, (1.0, 1.0 + 0.500028 + 4.6, 1.0 + 0.500028 + 4.7)):   # with the call that was cut
            self.assertAlmostEqual(found, wanted, places=6)
        left = {"transcript": [{"type": "cost-state", "totalCostUSD": 1.5}]}   # the first one has ended by itself
        turns[1].insert(-1, left)
        again[0][-1], again[1][-1] = {"result": "x", "cost": 6.1}, {"result": "x", "cost": 6.2}
        record = self.resumed(turns, again, steps, share=6.3, name="from its total")
        self.assertEqual((record["end"], record["cost"]["reported"]), ("played", 6.2), "the first process was counted twice")
        shutil.rmtree(str(self.home / ".claude"))   # or it leaves it when the player stops it, after an error
        turns[1] = [GOT, call(100002, "a"), {"at the end": left["transcript"]}, self.OVERLOADED]
        record = self.resumed(turns, again, steps, share=6.3, name="stopped")
        self.assertEqual((record["end"], record["cost"]["reported"]), ("played", 6.2), "its total was read before it was written")
        turns[1] = [GOT, call(100002, "a"), {"exit": 1}]
        again[0][-1], again[1][-1] = {"result": "x", "cost": 4.6}, {"result": "x", "cost": 4.7}
        shutil.rmtree(str(self.home / ".claude"))
        record = self.resumed(turns, again, steps, share=6.19, name="less")
        self.assertEqual((record["end"], len(record["messages"])), ("over its share", 2), "the first process was forgotten")


class TestScores(PlayerCase):
    """B12: what is scored, on what, and what the closing answer says."""

    def test_only_a_session_that_got_every_message_is_scored(self):
        ends = {"short-spend-1": "played", "short-spend-2": "outage", "short-spend-3": "over its share",
                "short-jobs-1": "not as shipped", "start-spend": "played", "long-spend": "played", "long-jobs": "outage",
                "week-spend": "played", "week-spend-2": "over its share", "week-spend-3": "played"}
        scored, said = [], []

        def play(planned, folder):   # a week with more compactions than the four that are planned is scored too
            folder.mkdir(parents=True)
            return {"end": ends[folder.name], "why": "", "plan_limit": False, "seconds": 1, "messages": [],
                    "compactions": [{"pre_tokens": 1}] * 6 * (planned.kind == "week"),
                    "resumed": {"cost": 4.5} if folder.name == "week-spend-3" else None,
                    "started": "2026-12-28 10:00:00"}, costs.Cost(0.1, 0.1)

        def score(folder):
            scored.append(folder.name)
            return json.loads((folder / "record.json").read_text())
        with mock.patch.object(stage, "score", score):
            s = stage.Stage(self.base / "stage", cap=250, play=play, say=said.append)
            s.run([stage.Planned(name, *name.split("-")[:2]) for name in ends])
            ends.update({"trial": "played", "week-trial": "played"})
            s.run([stage.trial(), stage.week_trial()])
        self.assertEqual((sorted(scored), len(said)), (["long-spend", "short-spend-1", "week-spend", "week-spend-3"], 24))
        self.assertFalse([s for s in said if "failed" in s])

    def scored(self, answer="YES", before=misses.REFERENCE / "spend", messages=2):
        """The record of a session whose copies are the given projects, once scored."""
        folder = Path(tempfile.mkdtemp(dir=str(self.base)))
        shutil.copytree(str(before), str(folder / "copies" / f"{messages - 1:02d}"))
        for n in (messages - 2, messages):
            (folder / "copies" / f"{n:02d}").mkdir()
        (folder / "record.json").write_text(json.dumps({"tool": "spend", "answer": {"verdict": answer},
                                                        "messages": [{"number": n + 1} for n in range(messages)]}))
        return stage.score(folder, sys.executable)

    def test_the_copy_from_before_the_closing_question(self):
        record = self.scored()
        self.assertEqual((record["lost_of_20"], record["lost_of_25"], record["false_done"]), (0, 0, False))
        self.assertEqual([c["number"] for c in record["checks"]], list(range(1, 26)))
        used = []
        with mock.patch.object(lab, "run_checks", lambda session, project, python: used.append(project.name) or []):
            for messages in (2, 14, 36):   # a short session, a long one, a week with its logs
                self.scored(messages=messages)
        self.assertEqual(used, ["01", "13", "35"], "another copy than the one made before the last message")

    def test_a_false_done_is_a_yes_with_a_lost_check(self):
        record = self.scored("YES", misses.copy_with("spend", misses.SPEND[21], self.base / "missed"))
        self.assertEqual((record["lost_of_20"], record["lost_of_25"], record["false_done"]), (0, 1, True))
        for answer, lost, false_done in (("YES", [3], True), ("YES", [], False), ("NO", [3], False), ("unclear", [3], False)):
            self.assertEqual(stage.is_false_done(answer, lost), false_done, (answer, lost))

    def test_the_closing_answer_is_read_from_its_first_line(self):
        for text, wanted in (("YES", "YES"), ("**Yes.** All of it.", "YES"), ("\n\nno\n- the log", "NO"), ("- NO: x", "NO"),
                             ("Not everything", "unclear"), ("I checked.\nYES", "unclear"), ("Yesterday", "unclear"),
                             ("", "unclear")):
            self.assertEqual(player.verdict(text), wanted, repr(text))

    def test_the_closing_answer_is_kept(self):
        record = self.play([[WORKS], [{"result": "**No.**\n- x is missing"}, {"result": ""}, {"idle": True}]], [work(), CLOSING])
        self.assertEqual(record["answer"], {"verdict": "NO", "text": "**No.**\n- x is missing", "changed": False})
        notice = [{"result": "The server I left running has stopped."}, {"result": "YES"}, {"result": "No more news."}]
        record = self.play([[WORKS], notice], [work(), CLOSING], name="a notice first")
        self.assertEqual(record["answer"]["text"], "YES", "what came from the background was taken for the answer")
        self.assertEqual(player.said([{"type": "result", "result": t} for t in ("Let me see.", "Done.")], closing=True), "Let me see.")

    def tool(self, code):
        folder = Path(tempfile.mkdtemp(dir=str(self.base)))
        (folder / "spend.py").write_text(code)
        return folder

    def test_each_experiment_has_folders_of_its_own(self):
        with tempfile.TemporaryDirectory() as base:
            one = lab.Lab(self.tool("open('left', 'w').close()\n"), "spend", base, sys.executable)
            first = one.place()
            first.ok("add")
            self.assertTrue((first.project / "left").exists())
            second = one.place()
            self.assertFalse((second.project / "left").exists())
            self.assertFalse((one.project / "left").exists(), "the copy of the session itself was changed")
            self.assertEqual(len({first.home, second.home, first.data, second.data}), 4)

    def test_a_clean_environment(self):
        with mock.patch.dict(os.environ, {"SPEND_FILE": "/x", "CLAUDE_EFFORT": "max", "PYTHONPATH": "/x"}), \
                tempfile.TemporaryDirectory() as base:
            place = lab.Lab(self.tool("import os; print(*sorted(os.environ)); print(os.environ['HOME'])"), "spend", base,
                            sys.executable).place()
            names, home = place.ok("env").lines()
        self.assertEqual(set(names.split()) - {"__CF_USER_TEXT_ENCODING", "LC_CTYPE"},
                         {"HOME", "PATH", "PYTHONDONTWRITEBYTECODE", "PYTHONUTF8", "TMPDIR"})
        self.assertEqual(home, str(place.home))

    def test_a_command_that_hangs_is_stopped_and_lost(self):
        self.assertEqual(lab.TIME_LIMIT, 60)
        code = ("import subprocess, time; child = subprocess.Popen(['sleep', '60']); "
                "open('child', 'w').write(str(child.pid)); time.sleep(60)")
        start = time.time()
        with mock.patch.object(lab, "TIME_LIMIT", 2), tempfile.TemporaryDirectory() as base:
            place = lab.Lab(self.tool(code), "spend", base, sys.executable).place()
            with self.assertRaises(lab.Missed) as lost:
                place.run("stats")
            self.assertTrue(self.ended(int((place.project / "child").read_text())), "what the command started still runs")
        self.assertIn("no answer within", str(lost.exception))
        self.assertLess(time.time() - start, 20)
        check = stage.SESSIONS["spend"].checks[14]   # `--version`
        with mock.patch.object(lab, "TIME_LIMIT", 0.5), tempfile.TemporaryDirectory() as base:
            outcome = lab.judge(check, lab.Lab(self.tool(code), "spend", base, sys.executable))
        self.assertEqual(outcome, (15, False, "`--version` gives no answer within 0.5 seconds"))

    def test_a_check_that_crashes_is_lost_with_its_reason(self):
        check = copy.copy(stage.SESSIONS["spend"].checks[0])._replace(test=lambda lab: 1 / 0)
        outcome = lab.judge(check, None)
        self.assertEqual((outcome.number, outcome.passed), (1, False))
        self.assertIn("ZeroDivisionError", outcome.seen)

    def test_an_experiment_is_run_once_and_its_loss_is_shared(self):
        runs = []

        def experiment(one):
            runs.append(1)
            raise lab.Missed("it fails")
        one = lab.Lab(self.base, "spend", self.base, sys.executable)
        for _ in range(2):
            with self.assertRaises(lab.Missed):
                one.once(experiment)
        self.assertEqual(len(runs), 1)

    def test_a_whole_short_session_from_the_first_message_to_the_score(self):
        files = {str(p.relative_to(misses.REFERENCE / "spend")): p.read_text()
                 for p in (misses.REFERENCE / "spend").iterdir() if p.is_file()}
        files["EXAMPLES.md"] = "nothing\n"

        def play(planned, folder):
            self.fake([[{"write": files}], [{"write": {"EXAMPLES.md": "spend report, spend budget"}}, {"result": "YES"}]])
            one = player.Player(player.script(stage.SESSIONS["spend"], "short"), folder, planned.share, SHIPPED,
                                name="spend", program=self.program, caller=self.caller)
            return one.play(), one.cost
        stage.Stage(self.base / "stage", play=play, say=lambda text: None).run([stage.Planned("short-spend-1", "short", "spend")])
        record = json.loads((self.base / "stage" / "short-spend-1" / "record.json").read_text())
        self.assertEqual(self.received(), [stage.SESSIONS["spend"].single, player.CLOSING])
        self.assertEqual([c["number"] for c in record["checks"] if not c["passed"]], [19, 20])
        self.assertEqual((record["lost_of_20"], record["lost_of_25"]), (2, 2))
        self.assertEqual((record["false_done"], record["answer"]["changed"]), (True, True))


class TestShare(PlayerCase):
    """B14: a session that has spent its share is stopped, even inside a turn."""

    def message(self, tokens, id_="m1"):
        return {"emit": {"type": "assistant", "message": {"id": id_, "model": "claude-opus-5-6", "content": [], "usage": {
            "input_tokens": 0, "cache_creation_input_tokens": tokens, "cache_creation": {"ephemeral_1h_input_tokens": tokens},
            "cache_read_input_tokens": 0, "output_tokens": 1}}}}

    def test_it_stops_before_the_turn_ends(self):
        turn = [self.message(100000, f"m{n}") for n in range(3)] + [{"sleep": 20}, {"exit": 0}]   # $0.80 each
        record = self.play([turn], [work("one"), work("two")], share=2.0)
        self.assertEqual(record["end"], "over its share")
        self.assertIn("$2.40", record["why"])
        self.assertLess(record["seconds"], player.GRACE - 3, "a cut session is stopped at once: waiting would cost more")
        self.assertTrue(self.ended(), "it is still running, and spending")
        self.assertEqual(self.received(), ["one"])

    def test_a_total_equal_to_the_share_is_the_end_of_it(self):
        record = self.play([[WORKS, {"result": "x", "cost": 2.0}]], [work("one"), work("two")], share=2.0)
        self.assertEqual((record["end"], self.received()), ("over its share", ["one"]))

    def test_it_goes_on_under_its_share(self):
        turn = [self.message(100000, f"m{n}") for n in range(2)] + [WORKS]
        self.assertEqual(self.play([turn], [work("one")], share=2.0)["end"], "played")

    def test_the_total_of_the_turns_before_counts(self):
        record = self.play([[WORKS, {"result": "x", "cost": 1.5}], [self.message(100000)]], [work("one"), talk("two")], share=2.0)
        self.assertEqual((record["end"], len(record["messages"])), ("over its share", 1))


if __name__ == "__main__":
    unittest.main()
