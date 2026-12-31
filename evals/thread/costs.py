"""What a session costs, counted two ways, and the ledger that keeps a stage under its cap.

Claude Code reports a running total with every result. It covers the whole conversation so far, so the cost of a
session is the last one, never their sum: adding them up counts the first messages again and again, which is how
earlier evals of this repository got wrong costs. The transcripts allow a second count, from the tokens and the
list prices. The two must agree.
"""
import json, os, re, threading, time
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple, Optional

try:
    import fcntl
except ImportError:      # Windows: one process at a time, and no lock
    fcntl = None

GAP = 0.02               # above this share, the two counts disagree
LONG = 100000            # Haiku 5.5 costs more above this many tokens in the prompt


class Price(NamedTuple):
    """Dollars per million tokens: input, cache written for 5 minutes, for 1 hour, cache read, output."""
    input: float
    write_5m: float
    write_1h: float
    read: float
    output: float


# https://platform.claude.com/docs/en/about-claude/pricing, read on 2026-12-27
PRICES = {
    "claude-opus-5-6": Price(4, 5, 8, 0.20, 20),
    "claude-opus-5-5": Price(4, 5, 8, 0.20, 20),
    "claude-sonnet-5-6": Price(2, 2.5, 4, 0.10, 10),
    "claude-sonnet-5-5": Price(2, 2.5, 4, 0.10, 10),
    "claude-haiku-5-5": Price(0.10, 0.125, 0.20, 0.01, 0.50),
}
LONG_PRICES = {"claude-haiku-5-5": Price(0.50, 0.625, 1, 0.05, 2.50)}


class NotCounted(Exception):
    """A cost that can't be told: never taken for zero."""


def price_of(model, prompt):
    """The prices of a model for a prompt of that many tokens. A dated name counts as the model it starts with."""
    for name, price in PRICES.items():
        if re.fullmatch(re.escape(name) + r"(-\d{8})?", str(model)):
            return LONG_PRICES.get(name, price) if prompt > LONG else price
    raise NotCounted(f"no price for the model {model!r}")


def prompt_of(usage):
    """How many tokens a call to the model was given, cached or not: what was in context."""
    return sum(usage.get(kind) or 0 for kind in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))


def cost_of(model, usage):
    """Dollars for one response, from its token counts."""
    written = usage.get("cache_creation") or {}
    long_lived = written.get("ephemeral_1h_input_tokens") or 0
    short_lived = (usage.get("cache_creation_input_tokens") or 0) - long_lived
    fresh, read = usage.get("input_tokens") or 0, usage.get("cache_read_input_tokens") or 0
    p = price_of(model, prompt_of(usage))
    return (fresh * p.input + short_lived * p.write_5m + long_lived * p.write_1h + read * p.read
            + (usage.get("output_tokens") or 0) * p.output) / 1e6


def rows_of(path):
    """The rows of a transcript that can be read."""
    rows = []
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def responses(rows):
    """{id: (model, usage)} for each response of a transcript. One response can fill several rows: the last one has
    its final counts. A compaction is recorded apart, as a call that was sent and an answer that came."""
    found, sent = {}, None
    for row in rows:
        message = row.get("message") or {}
        call = row.get("attachment") or {}
        if row.get("type") == "assistant" and message.get("usage") and message.get("model") != "<synthetic>":
            found[message.get("id")] = (message.get("model"), message["usage"])
        elif call.get("type") == "model_call":
            sent = (call.get("sent") or {}).get("model") or sent
            if (call.get("came") or {}).get("usage"):
                found[call["came"].get("requestId")] = (sent, call["came"]["usage"])
    return found


def count_transcripts(folder):
    """Dollars counted from every transcript in a folder: the conversation, its subagents and its compactions."""
    paths = sorted(p for p in Path(folder).rglob("*") if p.suffix in (".jsonl", ".record")) if Path(folder).is_dir() else []
    found = {}
    for path in paths:
        found.update(responses(rows_of(path)))
    if not found:
        raise NotCounted("no transcript with a response in it")
    return sum(cost_of(model, usage) for model, usage in found.values())


def resumed(left):
    """The mark between the events of a process and those of the one that goes on with its session. `left`: the total that
    the first one left behind for the other to start from, 0 when it was killed before it could."""
    return {"type": "resumed", "left": left}


def last_total(events):
    """The last running total of a stream of events, or None. A crash can end a stream with a zeroed one. When a session
    was resumed, the last one of each of its two processes is added, unless the second went on from the first one's."""
    total, before = None, 0
    for e in events:
        if e.get("type") == "resumed":
            before = 0 if e["left"] else total or 0
        elif e.get("type") == "result" and e.get("total_cost_usd"):
            total = before + e["total_cost_usd"]
    return total


def left_behind(rows):
    """The total that a process leaves in the transcript as it ends, for the one that goes on with its session. A process
    that is killed leaves none, and the next one starts from zero."""
    totals = [row.get("totalCostUSD") for row in rows if row.get("type") == "cost-state"]
    return (totals or [0])[-1] or 0


class Cost(NamedTuple):
    reported: Optional[float]      # Claude Code's own last running total
    counted: Optional[float]       # from the transcripts, at list prices
    why: str = ""                  # when one of them is missing

    @property
    def gap(self):
        """How far apart the two counts are, as a share of the reported one; None when one is missing."""
        if self.reported is None or self.counted is None:
            return None
        return abs(self.counted - self.reported) / self.reported if self.reported else float(self.counted > 0)

    def note(self):
        """What a report says beside the cost: nothing when the two counts agree."""
        if self.gap is None:
            return "not counted: " + (self.why or "Claude Code reported no total")
        return f"the two counts are {self.gap:.0%} apart" if round(self.gap, 6) > GAP else ""


def session_cost(events, transcripts):
    """Both counts of a played session."""
    try:
        counted, why = count_transcripts(transcripts), ""
    except NotCounted as e:
        counted, why = None, str(e)
    return Cost(last_total(events), counted, why)


class Meter:
    """What a running session has spent so far, before Claude Code says it: the last total, plus the responses that
    came since. Their output isn't known yet, so it is guessed from what they say, on the high side."""

    def __init__(self):
        self.before, self.total, self.since = 0.0, 0.0, {}

    def resume(self, left=0.0):
        """Another process goes on with the session, and its total starts from what the first one left behind."""
        self.before, self.total, self.since = max(0.0, self.spent() - left), left, {}

    def see(self, event):
        message = event.get("message") or {}
        if event.get("type") == "result":
            if event.get("total_cost_usd"):
                self.total, self.since = event["total_cost_usd"], {}
        elif event.get("type") == "assistant" and message.get("usage"):
            words = len(json.dumps(message.get("content") or []))
            _, known = self.since.get(message.get("id"), (0, 0))
            usage = dict(message["usage"], output_tokens=(known + words) // 2)
            try:
                self.since[message.get("id")] = (cost_of(message.get("model"), usage), known + words)
            except NotCounted:
                pass   # not a model of ours, such as the program's own error messages

    def reported(self):
        """What Claude Code has said so far, with what a process that was cut had spent."""
        return self.before + self.total

    def spent(self):
        return self.reported() + sum(cost for cost, _ in self.since.values())


# ---------------------------------------------------------------- the ledger of a stage
class OverCap(Exception):
    """The cap leaves no room for another session's share."""


class Unreadable(Exception):
    """The ledger can't be read: nothing may be spent on a guess."""


class Ledger:
    """What a stage has spent, on disk. A session is written down with its whole share before it starts, and with its
    cost once it has ended: one that never came back stays charged for its share."""

    def __init__(self, path, cap):
        self.path, self.cap, self.lock = Path(path), cap, threading.Lock()

    @contextmanager
    def _held(self):
        """One change at a time, for the threads of this process and for other processes."""
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(str(self.path) + ".lock", "w") as f:
                if fcntl:
                    fcntl.flock(f, fcntl.LOCK_EX)
                yield

    def entries(self):
        if not self.path.exists():
            return []
        try:
            entries = json.loads(self.path.read_text())["entries"]
            for e in entries:
                if not (isinstance(e["session"], str) and 0 <= float(e["charged"]) < float("inf")):   # NaN fails too
                    raise ValueError("not a charge")
            return entries
        except (OSError, ValueError, KeyError, TypeError) as why:
            raise Unreadable(f"{self.path} can't be read ({type(why).__name__}): nothing is played until it is repaired")

    def _write(self, entries):
        new = Path(str(self.path) + ".new")
        new.write_text(json.dumps({"cap": self.cap, "entries": entries}, indent=1) + "\n")
        os.replace(str(new), str(self.path))

    def spent(self):
        """Dollars charged so far, the whole share of each running session included."""
        return sum(float(e["charged"]) for e in self.entries())

    def start(self, session, share):
        """Writes a session down with its share, or raises OverCap when it doesn't fit."""
        with self._held():
            entries = self.entries()
            spent = sum(float(e["charged"]) for e in entries)
            if spent + share > self.cap:
                raise OverCap(f"${spent:.2f} of ${self.cap:.2f} is spent or set aside: no room for ${share:.2f} more")
            self._write(entries + [{"session": session, "share": share, "charged": share, "state": "running",
                                    "at": time.strftime("%Y-%m-%d %H:%M:%S")}])

    def end(self, session, cost, clean):
        """Charges a session that has ended for its cost. When it didn't end cleanly, the last total can leave out what
        it was doing: the higher of the two counts is charged, or the whole share when there is none."""
        with self._held():
            entries = self.entries()
            entry = [e for e in entries if e["session"] == session and e["state"] == "running"][-1]
            known = [c for c in (cost.reported, cost.counted) if c is not None]
            charged = cost.reported if clean and cost.reported is not None else max(known) if known else entry["share"]
            entry.update(charged=round(charged, 6), state="ended" if clean else "cut")
            self._write(entries)
            return charged

    def note(self, session, dollars):
        """Writes down a cost that was paid outside this program."""
        with self._held():
            self._write(self.entries() + [{"session": session, "share": dollars, "charged": dollars, "state": "ended",
                                           "at": time.strftime("%Y-%m-%d %H:%M:%S")}])
