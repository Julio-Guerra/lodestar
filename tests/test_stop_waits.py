"""Stop while agents work in the background: it waits for an agent at work, whatever runs beside it (B1); with none at
work it checks and holds as before, also right after the agents have ended (B2); an agent that has been silent for more
than 30 minutes, or whose last sign of life can't be told, is no longer waited for (B3).
Run: python3 -m unittest -v tests.test_stop_waits"""
import contextlib, io, json, os, subprocess, sys, time, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_intent import Repo   # noqa: E402
from tests.test_integrity import KIT   # noqa: E402

ONE = {"INTENT_MAX_BLOCKS": "1"}    # one restart counted by mistake would hand the session back instead of holding it
MANY = {"INTENT_MAX_BLOCKS": "99"}  # a task held many times in one test is never handed back
# Only the type tells an agent: what the others say about agents doesn't make them one.
SHELL = {"id": "b1", "type": "shell", "status": "running", "description": "the subagent's test run",
         "command": "python3 agents/run.py"}
MONITOR = {"id": "m1", "type": "monitor", "status": "running", "description": "watches the agents"}
UNKNOWN = "subagent"
NO_TYPE = {"id": "x1", "status": "running", "description": "a subagent?"}


def agent(name="a1", **fields):
    """An agent's entry as Claude Code 2.1.358 sends it; a field given as None is left out."""
    entry = dict({"id": name, "type": "subagent", "status": "running", "description": "Haiku reviews the tests",
                  "agent_type": "lodestar:test-reviewer-promises"}, **fields)
    return {k: v for k, v in entry.items() if v is not None}


UNREADABLE = agent("\ud800")   # an id that can't be encoded: reading this entry fails


def hook_here(repo, sub, payload=None, env=None):
    """Repo.hook, but in this process: the same JSON on stdin and the same main(), without starting Python each time."""
    out, err, code = io.StringIO(), io.StringIO(), 0
    given = json.dumps(dict({"cwd": str(repo.path)}, **(payload or {})))
    with mock.patch.dict(os.environ, dict({"INTENT_DEDUPE": "off"}, **(env or {}))), \
            mock.patch.object(sys, "argv", ["intent.py", sub]), mock.patch.object(sys, "stdin", io.StringIO(given)), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        for name in ("INTENT_MODE", "CLAUDE_PROJECT_DIR"):
            os.environ.pop(name, None)
        limits = {"MAX_BLOCKS": int(os.environ.get("INTENT_MAX_BLOCKS", KIT.MAX_BLOCKS))}   # read when intent.py loads
        with mock.patch.multiple(KIT, MAX_TOTAL=4 * limits["MAX_BLOCKS"], **limits):
            try:
                KIT.main()
            except SystemExit as e:
                code = e.code or 0
    return subprocess.CompletedProcess(["intent.py", sub], code, out.getvalue(), err.getvalue())


class Task(Repo):
    """An approved task that isn't finished. Its check command fails, and leaves a line in .git/runs each time it runs.
    The session's transcript is in .git/ too, where nothing counts as a change of the code."""
    hook = hook_here

    def __init__(self):
        super().__init__()
        self.write_intent(verify="echo run >> .git/runs; false")
        self.approve()
        self.transcript = self.path / ".git" / "claude" / "session.jsonl"

    def runs(self):
        f = self.path / ".git" / "runs"
        return len(f.read_text().splitlines()) if f.exists() else 0

    def last_write(self, minutes_ago, name="a1"):
        """The agent last wrote to its own transcript that long ago."""
        f = self.transcript.with_suffix("") / "subagents" / f"agent-{name}.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("{}\n")
        age(f, minutes_ago)

    def stop(self, *tasks, env=ONE):
        path = {"transcript_path": str(self.transcript)} if self.transcript else {}
        return self.hook("stop", dict(path, background_tasks=list(tasks)), env=env)

    def logged(self):
        return (self.work / ".hooks.log").read_text()


def age(f, minutes):
    """Last written that long ago, and read just now: reading a transcript is no sign of life."""
    os.utime(str(f), (time.time(), time.time() - minutes * 60))


class Waiting(unittest.TestCase):
    def waits(self, task, *tasks):
        res = task.stop(*tasks)
        self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "", ""), tasks)

    def holds(self, task, *tasks, env=ONE):
        res = task.stop(*tasks, env=env)
        self.assertEqual(res.returncode, 2, (tasks, res.stdout, res.stderr))
        self.assertIn("C1", res.stderr)   # for its failing criterion, not for a crash
        return res


class EndToEnd(Waiting):
    """B1 to B3 once more, briefly, with Python started for each hook as Claude Code does."""

    def test_waits_then_holds(self):
        class Real(Task):
            hook = Repo.hook
        task = Real()
        task.last_write(minutes_ago=1)
        self.waits(task, SHELL, agent())
        self.assertEqual(task.runs(), 0)
        self.assertIn("restart 1/1", self.holds(task, SHELL).stderr)
        task = Real()
        task.last_write(minutes_ago=31)
        self.assertIn("restart 1/1", self.holds(task, SHELL, agent()).stderr)
        self.assertEqual(task.runs(), 1)


class AgentAtWork(Waiting):
    """B1."""

    def after_waiting(self, task):
        """Nothing ran and nothing was counted while the session waited: the next Stop is the first restart."""
        self.assertEqual(task.runs(), 0)
        self.assertIn("restart 1/1", self.holds(task).stderr)
        self.assertEqual(task.runs(), 1)

    def test_whatever_runs_beside_it(self):
        task = Task()
        task.last_write(minutes_ago=1)
        for beside in ((), (SHELL,), (MONITOR,), (UNKNOWN,), (SHELL, MONITOR, UNKNOWN, NO_TYPE, None, 7, [], {})):
            for tasks in ((*beside, agent()), (agent(), *beside)):
                with self.subTest(tasks=tasks):
                    self.waits(task, *tasks)
        self.after_waiting(task)

    def test_an_entry_that_makes_lodestar_fail_does_not_hide_it(self):
        task = Task()
        task.last_write(minutes_ago=1)
        for tasks in ((UNREADABLE, agent()), (agent(), UNREADABLE)):
            with self.subTest(tasks=tasks):
                self.waits(task, *tasks)
        self.after_waiting(task)

    def test_waiting_does_not_reset_the_restarts_counted_before(self):
        """Or a session that is held, waits, and is held again would never be handed back."""
        task = Task()
        task.last_write(minutes_ago=1)
        self.assertIn("restart 1/99", self.holds(task, SHELL, env=MANY).stderr)
        self.waits(task, SHELL, agent())
        self.assertIn("restart 2/99", self.holds(task, SHELL, env=MANY).stderr)

    def test_each_form_of_its_entry(self):
        """Older versions send no status, or `kind` for `type`; an unrecognised type arrives under its raw name."""
        task = Task()
        task.last_write(minutes_ago=1)
        for fields in ({"status": "pending"}, {"status": None}, {"agent_type": None, "description": None},
                       {"type": "local_agent"}, {"type": "Agent"}, {"type": None, "kind": "subagent"}):
            with self.subTest(fields=fields):
                self.waits(task, SHELL, agent(**fields))
        self.after_waiting(task)


class NoAgentAtWork(Waiting):
    """B2."""

    def test_nothing_else_pauses_the_gate(self):
        task = Task()
        task.last_write(minutes_ago=1)   # a sign of life is not enough: the agent's entry must say it runs
        ended = [(agent(status=status),) for status in ("completed", "failed", "killed", "stopped", "paused", "")]
        for n, tasks in enumerate([(), (SHELL,), (MONITOR,), (UNKNOWN,), (NO_TYPE,), (None, 7, [], {}),
                                   (SHELL, UNKNOWN), (SHELL, agent(status="completed"))] + ended, 1):
            with self.subTest(tasks=tasks):
                (task.path / "work.py").write_text(f"step = {n}\n")   # so that the last result isn't reused
                self.holds(task, *tasks, env=MANY)
                self.assertEqual(task.runs(), n)

    def test_a_list_that_is_missing_or_is_not_a_list(self):
        task = Task()
        for n, payload in enumerate(({}, {"background_tasks": None}, {"background_tasks": "subagent"},
                                     {"background_tasks": agent()}, {"background_tasks": 1}), 1):
            with self.subTest(payload=payload):
                (task.path / "work.py").write_text(f"step = {n}\n")
                res = task.hook("stop", payload, env=MANY)
                self.assertEqual(res.returncode, 2, res.stderr)
                self.assertIn("C1", res.stderr)
                self.assertEqual(task.runs(), n)

    def test_an_entry_that_makes_lodestar_fail_never_lets_the_session_go(self):
        """An error in a hook is ignored, so one while reading the list would allow the Stop."""
        task = Task()
        self.holds(task, UNREADABLE)
        self.assertIn("a background task can't be read", task.logged())

    def test_the_first_stop_after_the_agents_have_ended(self):
        """The shell that ran beside them doesn't keep the pause going."""
        for left in ((), (SHELL,)):
            with self.subTest(left=left):
                task = Task()
                task.last_write(minutes_ago=0)
                self.waits(task, SHELL, agent())
                self.assertIn("restart 1/1", self.holds(task, *left).stderr)
                self.assertEqual(task.runs(), 1)


class SilentAgent(Waiting):
    """B3."""

    def test_30_minutes_to_the_second(self):
        """With the clock stopped: at 30:00 the session still waits, one second later it doesn't."""
        task, wrote = Task(), 1_800_000_000
        task.last_write(minutes_ago=0)
        (transcript,) = task.transcript.with_suffix("").rglob("agent-a1.jsonl")
        for seconds, outcome in ((1800, self.waits), (1801, self.holds)):
            os.utime(str(transcript), (wrote + seconds, wrote))   # read just now, last written at `wrote`
            stopped = mock.Mock(wraps=time, time=lambda now=wrote + seconds: now)
            with self.subTest(seconds=seconds), mock.patch.object(KIT, "time", stopped):
                outcome(task, agent())
        self.assertIn("a1: silent for 30 min", task.logged())

    def test_more_than_30_minutes_without_a_write(self):
        task = Task()
        task.last_write(minutes_ago=29)
        self.waits(task, agent())
        self.waits(task, SHELL, agent())
        self.assertNotIn("silent", task.logged())
        task.last_write(minutes_ago=31)
        self.holds(task, agent(), env=MANY)
        self.holds(task, SHELL, agent(), env=MANY)
        self.assertIn("test-reviewer-promises a1: silent for 31 min", task.logged())
        task.last_write(minutes_ago=0)   # it was only slow: the session waits for it again
        self.waits(task, agent())

    def test_another_agent_is_at_work(self):
        """The session waits for that one, and the log still names the silent one, in whatever order they come."""
        for tasks in ((agent("a1"), agent("a2")), (agent("a2"), agent("a1"))):
            with self.subTest(tasks=tasks):
                task = Task()
                task.last_write(minutes_ago=300, name="a1")
                task.last_write(minutes_ago=1, name="a2")
                self.waits(task, *tasks)
                self.assertIn("a1: silent for 300 min", task.logged())
                self.assertNotIn("a2: silent", task.logged())
                task.last_write(minutes_ago=31, name="a2")
                self.holds(task, *tasks)
                self.assertIn("a2: silent for 31 min", task.logged())
                self.assertEqual(task.logged().count("a1: silent"), 2)

    def test_another_agents_transcript_is_no_sign_of_life(self):
        """a2 wrote a minute ago and has ended: only a1 is still listed, and a1 has been silent for hours."""
        task = Task()
        task.last_write(minutes_ago=300, name="a1")
        task.last_write(minutes_ago=1, name="a2")
        self.holds(task, agent("a1"))

    def test_without_its_transcript_the_time_starts_at_the_first_stop_that_lists_it(self):
        """Whether the agent's file isn't there, its id gives no file name, or Claude Code gives no id or no path."""
        id_less = agent(id=None), agent(id=None, description="Sonnet reviews the tests")
        for entry, another, path in ((agent(), agent("a2"), True), (agent("a/1"), agent("a/2"), True),
                                     (*id_less, True), (agent(), agent("a2"), None)):
            with self.subTest(entry=entry, path=path):
                task = Task()
                task.transcript.parent.mkdir(parents=True)
                task.transcript.write_text("{}\n")
                task.transcript = task.transcript if path else None
                self.waits(task, entry)
                (first,) = (task.work / ".agents").iterdir()
                for minutes, outcome in ((20, self.waits), (11, self.holds)):   # 20 minutes later, then 11 more
                    now = first.stat()
                    os.utime(str(first), (time.time(), now.st_mtime - minutes * 60))
                    outcome(task, entry)
                self.assertIn("silent for 31 min", task.logged())
                self.waits(task, another)   # its own time starts now

    def test_when_nothing_tells_its_last_sign_of_life(self):
        """No transcript, and a first Stop that can't be recorded: every Stop would look like the first one."""
        task = Task()
        (task.work / ".agents").write_text("not a folder")
        self.holds(task, agent())
        self.assertIn("a1: silent for an unknown time", task.logged())


if __name__ == "__main__":
    unittest.main()
