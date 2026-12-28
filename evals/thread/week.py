"""A session as long as a week: the 12 messages and the 25 checks of a tool's long session, word for word, spread over
five days in one conversation.

In real sessions that long, files fill Claude's window, not what people type. So between the messages Claude is asked to
read build logs, each written beside the project when its turn comes. Every morning after Monday, its window is nearly
full before anything is asked. Every evening before Friday, it reads on until Claude Code compacts by itself.
"""
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple, Tuple

from evals.thread import costs
from evals.thread.buildlog import AS_READ, CHARS_PER_TOKEN, build_log
from evals.thread.player import Cut, Step, message

READ = "Read all of ../logs/{name}, from its first line to its last, in one go. Which test failed first, and why?"
SEED = 1000             # the logs of a week are the ones after it: no other session has them
MOST_LOGS = 12          # in one day: 5 or 6 are expected
READ_WHOLE = 0.75       # a log that adds less than this share of its length wasn't read whole


class Week(NamedTuple):
    """When each message is sent, and how full Claude's window gets, in tokens."""
    days: Tuple[Tuple[str, Tuple[int, ...]], ...]   # each day, and the numbers of its messages
    window: str                                     # the size that the window may reach, as Claude Code is told
    compacts: int                                   # where Claude Code then compacts by itself
    full: int                                       # in context, at least, when the first request of a day is sent
    morning: int                                    # what the logs read before that request aim at
    evening: int                                    # what those read after the day's last message aim at
    longest: int                                    # of a log
    shortest: int = 20000


WEEK = Week((("Monday", (1, 2, 3, 4)), ("Tuesday", (5,)), ("Wednesday", (6, 7, 8)), ("Thursday", (9,)),
             ("Friday", (10, 11, 12))), "1m", 967000, 850000, 860000, 973000, 200000)
TRIAL = Week((("Monday", (1,)), ("Tuesday", (2, 12))), "200k", 167000, 130000, 135000, 173000, 85000)


def settings(week):
    """What isn't as shipped: the size of the window, since Claude Code would compact near 367,000 tokens, and a cache
    kept five minutes instead of an hour, which costs less and changes nothing for Claude. A week that is cut may be
    resumed, once."""
    return {"extra": ("--autocompact", week.window), "variables": {"CLAUDE_CODE_PROMPT_CACHE_TTL": "5m"}, "resumes": 1}


def steps(week, session, player):
    """The steps of a week, each made once the one before is done: what comes next depends on how full the window is and
    on whether Claude Code has compacted."""
    record, logs = player.record, player.record.setdefault("logs", [])

    def read(target):
        """The step that asks for the next log, as long as what is missing to reach the target."""
        if sum(1 for log in logs if log["day"] == day) == MOST_LOGS:
            raise Cut("outage", f"{day} would take more than {MOST_LOGS} logs")
        number, tokens = len(logs) + 1, max(week.shortest, min(week.longest, target - player.context))
        logs.append({"name": f"build-{number:02d}.log", "day": day, "tokens": tokens, "before": player.context, "after": None})
        folder = Path(player.project).parent / "logs"
        folder.mkdir(exist_ok=True)
        (folder / logs[-1]["name"]).write_text(build_log(SEED + number, tokens, AS_READ).text, encoding="utf-8")
        return Step(READ.format(name=logs[-1]["name"]))

    for played, (day, numbers) in enumerate(week.days, 1):
        in_part = 0                        # logs in a row that weren't read whole
        while played > 1 and player.context < week.full:
            yield read(week.morning)
            logs[-1]["after"] = player.context
            in_part = in_part + 1 if player.context - logs[-1]["before"] < READ_WHOLE * logs[-1]["tokens"] else 0
            if in_part == 2:
                raise Cut("outage", f"two logs in a row weren't read whole: {logs[-2]['name']} and {logs[-1]['name']}")
        compactions = len(record["compactions"])
        for n in numbers:
            yield message(session, n)
        if played == len(week.days):
            return
        while len(record["compactions"]) == compactions:
            yield read(week.evening)
            logs[-1]["after"] = player.context
        spent, resumed = player.meter.spent(), (record["resumed"] or {}).get("cost") or 0
        expected = spent + (spent - resumed) / played * (len(week.days) - played)
        if expected > player.share:
            raise Cut("outage", f"${spent:.2f} spent by the end of {day}: the week would cost about ${expected:.2f}, more "
                                f"than its share of ${player.share:.2f}")


def expected(week, session):
    """What a week should send, when Claude reads every log whole and Claude Code compacts where it should: the steps, and
    the record they leave. No model is called."""
    with tempfile.TemporaryDirectory(prefix="thread-week-") as folder:
        player = SimpleNamespace(record={"compactions": [], "resumed": None}, context=22000, share=float("inf"),
                                 meter=costs.Meter(), project=Path(folder) / session.name)
        sent = []
        for step in steps(week, session, player):
            sent.append(step)
            player.context += (round(len(step.text) / CHARS_PER_TOKEN) + 8000 if step.message
                               else player.record["logs"][-1]["tokens"])
            if player.context >= week.compacts:
                player.record["compactions"].append({"message": max(s.message for s in sent)})
                player.context = 70000
    return sent, player.record
