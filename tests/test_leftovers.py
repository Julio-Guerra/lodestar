"""A check or a test run cut short leaves none of its processes running (issue #69). Every process started here
sleeps for a limited time, is known by the pid it wrote, and is killed in cleanup even when the test fails.
Run: python3 -m unittest -v tests.test_leftovers"""
import os, shutil, signal, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from tests.test_intent import ROOT, SCRIPT, Repo

RUNNER = ROOT / "tests" / "run.py"
# A shell command that starts a child, writes both pids where git doesn't look, and waits. `sh` makes a background
# job ignore SIGINT, so on Ctrl-C this child goes only if something stronger follows.
CHILD = "sleep 60 & echo $! > .git/child.pid; echo $$ > .git/shell.pid; wait"
STUBBORN = "(trap '' TERM INT HUP; exec sleep 60) & echo $! > .git/child.pid; echo $$ > .git/shell.pid; wait"
# Runs intent.py as `check` after a change to its world: {setup} is Python, with `intent` the loaded module.
IN_PROCESS = """
import importlib.util, os, signal, subprocess, sys
spec = importlib.util.spec_from_file_location("intent_leftovers", {script!r})
intent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(intent)
{setup}
sys.argv = ["intent.py", "check"]
intent.main()
"""
# Starts the command given after it with SIGINT, SIGTERM and SIGHUP at their defaults, except those named in {ignored}.
# Inherited settings vary: a shell's background job ignores SIGINT, and nohup ignores SIGHUP.
WITH_SIGNALS = """
import os, signal, sys
for name in ("SIGINT", "SIGTERM", "SIGHUP"):
    signal.signal(getattr(signal, name), signal.SIG_IGN if name in {ignored!r} else signal.SIG_DFL)
os.execv(sys.argv[1], sys.argv[1:])
"""


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def wait_for(condition, seconds):
    """Whether condition() became true within `seconds`."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.05)
    return bool(condition())


def read_pid(path):
    """The pid a process wrote to `path`, or None while it isn't there."""
    try:
        return int(path.read_text())
    except (OSError, ValueError):
        return None


def kill_ours(pid):
    """Kills the process if it is still one these tests started: other sessions run tests on this machine, and the
    pid of a process that has ended may be reused."""
    cmd = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout
    if any(mark in cmd for mark in ("sleep 60", "time.sleep(40)", ".git/shell.pid", "spawn_main")):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


class Leftovers(unittest.TestCase):
    def kill_later(self, folder, pattern="*.pid"):
        """Kills, once the test is over, whatever process wrote its pid in the folder."""
        def cleanup():
            for f in folder.glob(pattern):
                pid = read_pid(f)
                if pid:
                    kill_ours(pid)
        self.addCleanup(cleanup)

    def repo(self, verify):
        r = Repo()
        self.addCleanup(r.tmp.cleanup)
        r.write_intent(verify=verify)
        r.approve(); r.eval_pass()
        self.kill_later(r.path / ".git")
        return r

    def start(self, r, args=None, limit="30", ignored=(), stdin=subprocess.DEVNULL):
        """`intent.py check` in the background (or `args`), stopped in cleanup if it is still there."""
        env = {k: v for k, v in os.environ.items() if k not in ("INTENT_MODE", "CLAUDE_PROJECT_DIR")}
        env.update(INTENT_DEDUPE="off", INTENT_TEST_TIMEOUT=limit)
        args = args or [sys.executable, str(SCRIPT), "check"]
        p = subprocess.Popen([sys.executable, "-c", WITH_SIGNALS.format(ignored=ignored), *args], cwd=r.path, env=env,
                             text=True, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        def cleanup():
            if p.poll() is None:
                p.kill()
            p.wait()
            for stream in (p.stdin, p.stdout, p.stderr):
                if stream:
                    stream.close()
        self.addCleanup(cleanup)
        return p

    def finish(self, p, seconds):
        """(stdout, stderr) of a check that must end within `seconds`."""
        try:
            return p.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            self.fail(f"check was still running after {seconds} s")

    def pids(self, r):
        """The pids of the verify command's shell and child, once both are written."""
        files = [r.path / ".git" / n for n in ("shell.pid", "child.pid")]
        self.assertTrue(wait_for(lambda: all(read_pid(f) for f in files), 15), "the verify command never started")
        return [read_pid(f) for f in files]

    def assert_stopped_within(self, seconds, p, pids, signum):
        """From now: check ended by signum and every pid gone, all before one deadline."""
        end = time.monotonic() + seconds
        self.finish(p, seconds)
        self.assertEqual(p.returncode, -signum)
        for pid in pids:
            self.assertTrue(wait_for(lambda: not alive(pid), end - time.monotonic()), f"{pid} outlived the signal")


class TestTimeLimit(Leftovers):
    """B1 and B3: a verify command that hits INTENT_TEST_TIMEOUT."""

    def assert_timed_out_and_gone(self, verify):
        r = self.repo(verify)
        p = self.start(r, limit="1")
        out, _ = self.finish(p, 20)
        self.assertEqual(p.returncode, 1)
        self.assertIn("✗ C1", out)
        self.assertIn("timed out (1 s)", out)
        for pid in self.pids(r):
            self.assertTrue(wait_for(lambda: not alive(pid), 0.5), f"{pid} outlived the check")

    def test_a_timed_out_command_and_its_child_are_stopped(self):
        self.assert_timed_out_and_gone(CHILD)

    def test_a_child_that_ignores_the_first_signal_is_killed(self):
        self.assert_timed_out_and_gone(STUBBORN)

    def test_a_timed_out_command_gets_a_chance_to_clean_up(self):
        r = self.repo("trap 'echo done > .git/cleaned; exit 1' TERM; sleep 60 & echo $! > .git/child.pid; wait")
        self.finish(self.start(r, limit="3"), 20)   # long enough for a busy machine to set the trap
        self.assertTrue((r.path / ".git" / "cleaned").exists())

    def test_an_escaped_descendant_holding_the_output_does_not_hang_the_check(self):
        code = ("import os, time; os.setsid(); open('.git/escaped.pid', 'w').write(str(os.getpid())); time.sleep(40)")
        r = self.repo(f"{sys.executable} -c \"{code}\" & sleep 60 & echo $! > .git/child.pid; wait")
        started = time.monotonic()
        p = self.start(r, limit="2")
        out, _ = self.finish(p, 25)
        self.assertLess(time.monotonic() - started, 15)
        self.assertIn("timed out (2 s)", out)
        escaped = read_pid(r.path / ".git" / "escaped.pid")
        self.assertTrue(escaped and alive(escaped), "nothing held the pipe: this test proved nothing")


class TestInterrupted(Leftovers):
    """B2: check receives a signal while a verify command runs."""

    def assert_stopped_by(self, signum, verify=CHILD):
        r = self.repo(verify)
        p = self.start(r)
        pids = self.pids(r)
        p.send_signal(signum)
        self.assert_stopped_within(5, p, pids, signum)

    def test_ctrl_c(self):
        self.assert_stopped_by(signal.SIGINT)

    def test_sigterm(self):
        self.assert_stopped_by(signal.SIGTERM)

    def test_closed_terminal(self):
        self.assert_stopped_by(signal.SIGHUP)

    def test_sigterm_with_a_child_that_ignores_it(self):
        self.assert_stopped_by(signal.SIGTERM, STUBBORN)

    def test_a_signal_during_the_start_of_the_command_is_not_lost(self):
        """The signal comes once the process exists but before the kit knows its pid."""
        r = self.repo(CHILD)
        setup = ("real = subprocess.Popen\n"
                 "def popen(cmd, *a, **k):\n"
                 "    p = real(cmd, *a, **k)\n"
                 "    if k.get('shell'):\n"
                 "        import time\n"
                 "        while not (os.path.exists('.git/shell.pid') and open('.git/shell.pid').read().strip()):\n"
                 "            time.sleep(0.02)\n"
                 "        os.kill(os.getpid(), signal.SIGTERM)\n"
                 "    return p\n"
                 "subprocess.Popen = popen")
        p = self.start(r, [sys.executable, "-c", IN_PROCESS.format(script=str(SCRIPT), setup=setup)])
        self.assert_stopped_within(5, p, self.pids(r), signal.SIGTERM)   # sent as soon as the pids are written

    def test_a_second_signal_does_not_cut_the_stop_short(self):
        """B2: a second Ctrl-C while the command is being stopped."""
        r = self.repo(STUBBORN)
        p = self.start(r)
        pids = self.pids(r)
        p.send_signal(signal.SIGINT)
        time.sleep(0.4)
        self.assertIsNone(p.poll(), "the stop was over before the second signal: this test proved nothing")
        p.send_signal(signal.SIGINT)
        self.assert_stopped_within(4.6, p, pids, signal.SIGINT)

    def test_the_command_gets_the_signal_check_received(self):
        """B2: a command that cleans up on Ctrl-C still can."""
        r = self.repo("for s in INT TERM HUP; do trap \"echo $s > .git/got; exit 1\" $s; done; " + CHILD)
        p = self.start(r)
        pids = self.pids(r)
        p.send_signal(signal.SIGINT)
        self.assert_stopped_within(5, p, pids, signal.SIGINT)
        self.assertEqual((r.path / ".git" / "got").read_text().strip(), "INT")

    def test_an_ignored_hangup_stays_ignored(self):
        r = self.repo("echo $$ > .git/shell.pid; while [ ! -e .git/go ]; do sleep 0.1; done")
        p = self.start(r, ignored=("SIGHUP",))   # what nohup does
        self.assertTrue(wait_for(lambda: read_pid(r.path / ".git" / "shell.pid"), 15))
        p.send_signal(signal.SIGHUP)
        time.sleep(0.3)
        (r.path / ".git" / "go").touch()
        out, _ = self.finish(p, 15)
        self.assertEqual(p.returncode, 0, out)


class TestNormalRun(Leftovers):
    """B5: a command that ends by itself gives what it gave before. B6: also without os.killpg."""

    def test_output_result_and_exit_code(self):
        r = self.repo("echo to-stdout; echo to-stderr >&2; exit 3")
        p = self.start(r)
        out, _ = self.finish(p, 20)
        self.assertEqual(p.returncode, 1)
        self.assertIn("✗ C1 add(2,3)==5\n    to-stdout\n    to-stderr\n", out)

    def test_large_output_does_not_block(self):
        r = self.repo("i=0; while [ $i -lt 20000 ]; do echo line-$i; i=$((i+1)); done; exit 1")
        out, _ = self.finish(self.start(r), 25)
        self.assertIn("    line-19999\n", out)
        self.assertNotIn("line-19987\n", out)   # the last 12 lines only

    def test_the_command_still_reads_the_input_of_check(self):
        r = self.repo("grep -q hello")
        p = self.start(r, stdin=subprocess.PIPE)
        try:
            out, _ = p.communicate("hello\n", timeout=20)
        except subprocess.TimeoutExpired:
            self.fail("check never ended")
        self.assertEqual(p.returncode, 0, out)

    def test_a_background_process_left_by_a_finished_command_is_not_touched(self):
        r = self.repo("sleep 60 >/dev/null 2>&1 & echo $! > .git/child.pid")
        p = self.start(r)
        out, _ = self.finish(p, 20)
        self.assertEqual(p.returncode, 0, out)
        self.assertTrue(alive(read_pid(r.path / ".git" / "child.pid")))

    def check_without_killpg(self, verify, limit="30"):
        r = self.repo(verify)
        p = self.start(r, [sys.executable, "-c", IN_PROCESS.format(script=str(SCRIPT), setup="del os.killpg")], limit)
        out, _ = self.finish(p, 20)
        return r, p.returncode, out

    def test_without_killpg_a_command_still_gives_its_result(self):
        self.assertEqual(self.check_without_killpg("true")[1], 0)
        _, code, out = self.check_without_killpg("echo broken; exit 1")
        self.assertEqual(code, 1)
        self.assertIn("    broken\n", out)

    def test_without_killpg_a_command_still_times_out(self):
        r, code, out = self.check_without_killpg("echo $$ > .git/shell.pid; exec sleep 60", "1")
        self.assertEqual(code, 1)
        self.assertIn("timed out (1 s)", out)
        pid = read_pid(r.path / ".git" / "shell.pid")
        self.assertTrue(wait_for(lambda: not alive(pid), 1), "the command itself was not stopped")


class TestRunnerWorkers(Leftovers):
    """B4: the workers of tests/run.py when their runner is killed with SIGKILL."""

    def test_workers_end_when_the_runner_is_killed(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        project = Path(tmp.name)
        (project / "tests").mkdir()
        shutil.copy(RUNNER, project / "tests" / "run.py")
        body = "import os, time, unittest\n" + "".join(
            f"class Test{i}(unittest.TestCase):\n    def test_x(self):\n"
            f"        open('{i}.tmp', 'w').write(str(os.getpid())); os.rename('{i}.tmp', '{i}.pid')\n"
            "        time.sleep(30)\n" for i in range(8))
        (project / "tests" / "test_slow.py").write_text(body)
        self.kill_later(project)
        runner = subprocess.Popen([sys.executable, "tests/run.py", "-j", "2"], cwd=project,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(runner.wait)
        self.addCleanup(runner.kill)
        self.assertTrue(wait_for(lambda: len(list(project.glob("*.pid"))) >= 2, 30), "the workers never started")
        runner.kill()
        runner.wait()
        begun = {f.name: read_pid(f) for f in project.glob("*.pid")}
        self.assertEqual(len(set(begun.values())), 2)
        self.assertTrue(wait_for(lambda: not any(alive(p) for p in begun.values()), 5), "a worker outlived its runner")
        self.assertEqual({f.name for f in project.glob("*.pid")}, set(begun), "a worker went on through the queue")


if __name__ == "__main__":
    unittest.main()
