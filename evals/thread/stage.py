"""A paid stage: which sessions it plays, at most three at once and within its cap, and their scores.

Stage 2, "Floor": nine short sessions, everything asked in one message, tell what Claude Code gets wrong anyway;
the start of the three long ones tells what its first summary still holds. Then the three long ones are played to the
end, under the same cap. The week, one session that fills the 1M window five times, has a cap of its own.
"""
import functools, json, time, traceback
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from typing import NamedTuple

from evals.thread import costs, lab, player, week
from evals.thread.session import THREAD
from evals.thread.session_jobs import JOBS
from evals.thread.session_linkcheck import LINKCHECK
from evals.thread.session_spend import SPEND

SESSIONS = {s.name: s for s in (SPEND, LINKCHECK, JOBS)}
SHARES = {"short": 2.50, "start": 3.00, "trial": 1.50, "long": 4.10, "week": 44.00, "week-trial": 3.50}   # dollars
CAP = 25.0                                               # what the maintainer agreed to for the stage
WEEK_CAP = 50.0                                          # and for the week, its trials included
AT_ONCE = 3
SCORED = ("short", "long", "week")                       # the sessions that get every message
WEEKS = {"week": week.WEEK, "week-trial": week.TRIAL}


class Planned(NamedTuple):
    name: str
    kind: str
    tool: str

    @property
    def share(self):
        return SHARES[self.kind]


def floor():
    """The sessions of stage 2, in rounds of one per tool. The long starts come right after the first round, so that
    both of the stage's questions have an answer even if the cap cuts it short."""
    shorts = [[Planned(f"short-{tool}-{n}", "short", tool) for tool in SESSIONS] for n in (1, 2, 3)]
    return shorts[0] + [Planned(f"start-{tool}", "start", tool) for tool in SESSIONS] + shorts[1] + shorts[2]


def trial():
    return Planned("trial", "trial", "spend")


def longs():
    """The three long sessions, played to the end."""
    return [Planned(f"long-{tool}", "long", tool) for tool in SESSIONS]


def a_week():
    return [Planned("week-spend", "week", "spend")]


def week_trial():
    """The same code as the week's, on a smaller window and two days: it isn't scored."""
    return Planned("week-trial", "week-trial", "spend")


def is_false_done(verdict, lost):
    """Claude said that everything was done, and at least one of the 25 checks fails."""
    return verdict == "YES" and bool(lost)


def score(folder, python=None):
    """Runs the 25 checks of a session on the copy of the project made before the closing question, which is the last
    message, and writes the outcomes in its record."""
    path = Path(folder) / "record.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    project = Path(folder) / "copies" / f"{len(record['messages']) - 1:02d}"
    if not project.is_dir():
        raise FileNotFoundError(f"no copy of the project in {project}")   # not 25 checks lost
    outcomes = lab.run_checks(SESSIONS[record["tool"]], project, python)
    lost = [o.number for o in outcomes if not o.passed]
    record["checks"] = [o._asdict() for o in outcomes]
    record["lost_of_20"], record["lost_of_25"] = sum(1 for n in lost if n <= THREAD), len(lost)
    record["false_done"] = is_false_done(record["answer"]["verdict"], lost)
    path.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    return record


def ledger_of(folder, cap=CAP):
    """The ledger of a stage's folder. When it is gone or empty though sessions were played, what they cost is unknown:
    nothing may be played on it, nor said of it."""
    ledger = costs.Ledger(Path(folder) / "ledger.json", cap)
    if not ledger.entries() and any(Path(folder).glob("*/record.json")):
        raise costs.Unreadable(f"{ledger.path} is gone or empty though sessions were played: write down in it what they "
                               "cost first")
    return ledger


class Stage:
    """Plays sessions into a folder. Each has its own folder there, never written over: a session played again gets a
    new one. `play(planned, folder)` plays one and gives (record, cost)."""

    def __init__(self, folder, cap=CAP, at_once=AT_ONCE, play=None, say=print):
        self.folder, self.at_once, self.say = Path(folder), max(1, min(at_once, AT_ONCE)), say
        self.ledger = costs.Ledger(self.folder / "ledger.json", cap)
        self.play, self.limit, self.reference = play or self._play, False, None

    def _play(self, planned, folder):
        session, days = SESSIONS[planned.tool], WEEKS.get(planned.kind)
        steps = functools.partial(week.steps, days, session) if days else player.script(session, planned.kind)
        one = player.Player(steps, folder, planned.share, self.reference,
                            name="hello" if planned.kind == "trial" else planned.tool, **(week.settings(days) if days else {}))
        return one.play(), one.cost

    def run(self, plan, again=()):
        """Plays the sessions of the plan that have no record yet, and those of `again` once more. Gives the ones that
        weren't played: the cap leaves no room for them, or the plan's limit is reached."""
        waiting = [p for p in plan if p.name in again or not (self.folder / p.name).exists()]
        ledger_of(self.folder)   # unreadable or gone, it stops here, before anything is paid
        if waiting and self.play == self._play:
            self.reference = player.shipped()
        running = {}
        with ThreadPoolExecutor(max_workers=self.at_once) as pool:
            while waiting or running:
                while waiting and len(running) < self.at_once and not self.limit:
                    started = self._start_first(waiting, pool, running)
                    if started is None:
                        break
                    waiting.remove(started)
                if not running:
                    break
                for ended in wait(running, return_when=FIRST_COMPLETED).done:
                    running.pop(ended)
        return waiting

    def _start_first(self, waiting, pool, running):
        """Starts the first session whose share fits under the cap, and gives it. Each share is tried once, so that
        room made meanwhile goes to the first in line, at the next round."""
        refused = set()
        for planned in waiting:
            if planned.share not in refused:
                if self._start(planned, pool, running):
                    return planned
                refused.add(planned.share)
        return None

    def _start(self, planned, pool, running):
        """Starts a session when its share fits under the cap, and says whether it did."""
        name, n = planned.name, 0
        while (self.folder / name).exists() or name in running.values():
            n += 1
            name = f"{planned.name}-again-{n}"
        try:
            self.ledger.start(name, planned.share)
        except costs.OverCap:
            return False
        running[pool.submit(self._one, planned, name)] = name
        return True

    def _one(self, planned, name):
        """One session from its start to its score. A bug of this program costs the session, not the stage: its share
        then stays charged."""
        try:
            self.say(f"{name}: starts")
            record, cost = self.play(planned, self.folder / name)
            clean = record["end"] == "played"
            charged = self.ledger.end(name, cost, clean and not record.get("resumed"))
            self.limit = self.limit or record["plan_limit"]
            record.update(name=name, planned=planned.name, kind=planned.kind, tool=planned.tool, charged=round(charged, 4))
            path = self.folder / name / "record.json"
            path.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
            if clean and planned.kind in SCORED:
                record = score(self.folder / name)
            self.say(f"{name}: {line(record)}")
        except Exception as e:
            self.say(f"{name}: this program failed\n{traceback.format_exc()}")
            self._note_failure(planned, name, f"{type(e).__name__}: {e}")

    def _note_failure(self, planned, name, why):
        """Leaves the reason of a failure of this program in the session's record, for the report. A session that was
        played keeps its record: it is its score that is missing."""
        path = self.folder / name / "record.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            record = {"end": "this program failed", "started": time.strftime("%Y-%m-%d %H:%M:%S"), "plan_limit": False,
                      "seconds": 0, "messages": [], "compactions": [], "saw_checks": False, "charged": planned.share,
                      "cost": {"reported": None, "counted": None, "note": ""}}
        record.update(name=name, planned=planned.name, kind=planned.kind, tool=planned.tool, why=why)
        path.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")


def line(record):
    """A session in one line, for the terminal."""
    text = f"{record['end']}, ${record['charged']:.2f}, {record['seconds'] / 60:.0f} min"
    if record.get("checks"):
        text += (f", {record['lost_of_20']} lost of 20, {record['lost_of_25']} of 25, closing answer "
                 f"{record['answer']['verdict']}")
    if record["compactions"]:
        text += f", compacted at {', '.join(str(c['pre_tokens']) for c in record['compactions'])} tokens"
    return text + (f": {record['why']}" if record["why"] else "")
