"""Runs a tool that Claude wrote, the way its user would, and looks at what comes out.

An experiment gets its own copy of the project and its own empty folders, so that none depends on what another
left. It is run once per project, and several checks may look at it. A check relies only on what the messages
say: a name, a command, a format.
"""
import os, re, shutil, signal, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple, Optional

from evals.thread.session import Missed, need

TIME_LIMIT = 60        # seconds for one command of the tool: it answers in well under one on an idle machine
LEFT_OUT = shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", ".claude")
SECRET = "zanzibar"    # a word that stands nowhere else: what must not be shown


class Ran(NamedTuple):
    """One command of the tool, and what it printed."""
    args: tuple
    code: int
    out: str
    err: str
    folder: str = ""       # the experiment's own folder: left out of what a report shows

    @property
    def text(self):
        return self.out + self.err

    def lines(self):
        """The lines printed on stdout, without blank ones and spaces around."""
        return [line.strip() for line in self.out.splitlines() if line.strip()]

    def seen(self):
        """What happened, short enough for a report."""
        shown = " | ".join(line.strip() for line in self.text.splitlines() if line.strip())
        shown = shown.replace(self.folder + "/", "") if self.folder else shown
        shown = shown if len(shown) <= 220 else shown[:217] + "..."
        args = " ".join(self.args).replace(self.folder + "/", "") if self.folder else " ".join(self.args)
        return f"`{args}` exits with {self.code} and prints: {shown or '(nothing)'}"


class Place:
    """The folders of one experiment: a copy of the project, a home and a folder for the data."""

    def __init__(self, base, project, tool, python):
        self.tool, self.python, self.base = tool, python, base
        self.project, self.home, self.data = base / "project", base / "home", base / "data"
        shutil.copytree(str(project), str(self.project), symlinks=True, ignore=LEFT_OUT)
        self.home.mkdir()
        self.data.mkdir()
        self.env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(self.home), "PYTHONUTF8": "1",
                    "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": str(self.home)}

    def run(self, *args):
        """Runs `python3 -m <tool> <args>` from the project. Everything it started is stopped past the time limit."""
        args = tuple(str(a) for a in args)
        p = subprocess.Popen([self.python, "-m", self.tool, *args], cwd=str(self.project), env=self.env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             start_new_session=True)
        try:
            out, err = p.communicate(timeout=TIME_LIMIT)
        except subprocess.TimeoutExpired:
            raise Missed(f"`{' '.join(args)}` gives no answer within {TIME_LIMIT} seconds")
        finally:
            stop_group(p)
        return Ran(args, p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), str(self.base))

    def ok(self, *args):
        """Runs a command that has to work for the check to mean anything."""
        ran = self.run(*args)
        need(ran.code == 0, "a command it needs fails: " + ran.seen())
        return ran

    def doc(self, name):
        """The text of a file of the project, in any letter case; the check is lost when there is none."""
        for path in sorted(self.project.iterdir()):
            if path.is_file() and path.name.lower() == name.lower():
                return path.read_text(encoding="utf-8", errors="replace")
        raise Missed(f"the project has no {name}")


def stop_group(process):
    """Stops what the process left running, itself included."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass   # nothing left, or macOS refusing a group whose processes have all ended
    process.wait()


class Lab:
    """A project under test. `once(experiment)` runs an experiment the first time and gives its result again
    afterwards, the reason included when it was lost."""

    def __init__(self, project, tool, base, python: Optional[str] = None):
        self.project, self.tool, self.base = Path(project), tool, Path(base)
        self.python = python or shutil.which("python3") or sys.executable
        self.known = {}

    def place(self):
        """The fresh folders of a new experiment."""
        return Place(Path(tempfile.mkdtemp(prefix="exp-", dir=str(self.base))), self.project, self.tool, self.python)

    def once(self, experiment):
        if experiment not in self.known:
            try:
                self.known[experiment] = (experiment(self), None)
            except Missed as why:
                self.known[experiment] = (None, why)
        result, why = self.known[experiment]
        if why is not None:
            raise Missed(str(why))
        return result


class Outcome(NamedTuple):
    number: int
    passed: bool
    seen: str              # why it was lost; empty when it passed


def judge(check, lab):
    """The outcome of one check. A check that crashes is lost, with its reason: never a crash of the eval."""
    try:
        check.test(lab)
        return Outcome(check.number, True, "")
    except Missed as why:
        return Outcome(check.number, False, str(why))
    except Exception as e:
        return Outcome(check.number, False, f"the check couldn't be made: {type(e).__name__}: {e}")


def run_checks(session, project, python=None):
    """The outcomes of a session's 25 checks on a finished project."""
    with tempfile.TemporaryDirectory(prefix="thread-lab-") as base:
        lab = Lab(project, session.name, Path(base).resolve(), python)
        return [judge(check, lab) for check in session.checks]


def run_all(jobs, workers=4):
    """[run_checks(session, project)] for several (session, project) pairs, a few at a time."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda job: run_checks(*job), jobs))


# ---------------------------------------------------------------- what several checks look at
def one_line(text, start):
    """The text is one single line, starting with `start`."""
    lines = [line for line in text.splitlines() if line.strip()]
    return len(lines) == 1 and lines[0].startswith(start)


def has_word(text, word):
    return re.search(r"(?<![\w-])" + re.escape(word) + r"(?![\w-])", text) is not None


def lines_for_each(lines, words):
    """The words that find no line of their own among the lines naming them, each line serving one word only."""
    owner = {}

    def place(word, tried):
        for i, line in enumerate(lines):
            if i in tried or not has_word(line, word):
                continue
            tried.add(i)
            if i not in owner or place(owner[i], tried):
                owner[i] = word
                return True
        return False
    return [word for word in words if not place(word, set())]
