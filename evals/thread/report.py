"""The report of a stage, from the records of its sessions: figures, what each lost check saw, and what is missing.

It is made to be published, so nothing in it tells whose Mac it ran on.
"""
import functools, getpass, importlib.util, json, re
from collections import Counter
from pathlib import Path

from evals.thread import claude_code, costs, player
from evals.thread.stage import CAP, SCORED, SESSIONS, WEEKS, ledger_of

BAR = 1.0      # stage 2 goes on when at most this many of the 20 checks fail, on average
HOMES = re.compile(r"/(?:Users|home)/[^\s/\"'`\\]+")          # anybody's, even cut short: "/Users/some..."
ESCAPED = r"(?<=\\[nrt])|(?<=\\u[0-9a-fA-F]{4})"             # what Claude asked is kept as JSON: a line break is "\n" there
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
                   r"|[A-Za-z0-9.-]*?(?=\.\.\.|$))")              # whole, or cut short with the text it is in


@functools.lru_cache(maxsize=None)
def _scrub():
    """`scrub` of evals/run.py, the one way reports are cleaned in this repository."""
    spec = importlib.util.spec_from_file_location("eval_run", str(Path(__file__).resolve().parents[1] / "run.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.scrub


def clean(text):
    """The text without home path, temp folder, email address or user name."""
    text = _scrub()(text)
    text = text.replace(re.sub(r"[^A-Za-z0-9]", "-", str(Path.home())), "-home")   # as in a transcript's folder name
    text = HOMES.sub("~", text)
    text = EMAIL.sub(lambda m: m.group() if m.group().endswith("@example.com") else "someone@example.com", text)
    user = getpass.getuser()
    name = f"(?:(?<![A-Za-z0-9])|{ESCAPED}){re.escape(user)}(?![A-Za-z0-9])"
    return re.sub(name, "user", text) if len(user) > 2 else text


def cleaned(value):
    """A structure whose texts are all cleaned. Once it is written as JSON it is too late: a name after a line break
    follows the "n" of `\\n` there, and passes for the end of a word."""
    if isinstance(value, dict):
        return {key: cleaned(item) for key, item in value.items()}
    if isinstance(value, list):
        return [cleaned(item) for item in value]
    return clean(value) if isinstance(value, str) else value


def is_numbered(record):
    return any(m.get("message") for m in record["messages"])


def filled_in(record, folder):
    """Stage 2 was played before a record kept the number of each message, the tokens in context when it was sent and the
    message that a compaction followed. The plan and what Claude Code said tell all three, as long as each message took one
    turn. When they don't agree with the record, it stays as it is: nothing is guessed."""
    said = Path(folder) / "stream.jsonl"
    if record.get("kind") not in ("short", "start") or is_numbered(record) or not said.exists():
        return record
    context, sent, fell = 0, [0], []   # `sent`: what was in context at each message, `fell`: the turn of each compaction
    for event in costs.rows_of(said):
        if event.get("type") == "assistant" and not event.get("parent_tool_use_id"):
            context = costs.prompt_of((event.get("message") or {}).get("usage") or {}) or context
        elif event.get("subtype") == "compact_boundary":
            context = (event.get("compact_metadata") or {}).get("post_tokens") or 0
            fell.append(len(sent) - 1)
        elif event.get("type") == "result":
            sent.append(context)
    if (len(sent) - 1, len(fell)) != (len(record["messages"]), len(record["compactions"])):
        return record
    numbers = [step.message for step in player.script(SESSIONS[record["tool"]], record["kind"])]
    return dict(record, messages=[dict(m, message=n, context=tokens) for m, n, tokens in zip(record["messages"], numbers, sent)],
                compactions=[dict(c, message=max(numbers[:turn + 1]), within=bool(numbers[turn]))
                             for c, turn in zip(record["compactions"], fell)])


def records(folder):
    """The records of a stage's folder, in the order they started."""
    found = [filled_in(json.loads(p.read_text(encoding="utf-8")), p.parent) for p in sorted(Path(folder).glob("*/record.json"))]
    return sorted((r for r in found if r.get("name")), key=lambda r: (r["started"], r["name"]))


def mean(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def scored(found, *kinds):
    return [r for r in found if r["kind"] in kinds and r["end"] == "played" and r.get("checks")]


def lost_by(sessions):
    """Each check that these sessions lost, with what each of them saw."""
    lost = Counter((r["tool"], c["number"]) for r in sessions for c in r["checks"] if not c["passed"])
    return [{"tool": tool, "check": n, "claim": SESSIONS[tool].checks[n - 1].claim, "times": times,
             "seen": [f"{r['name']}: {c['seen']}" for r in sessions if r["tool"] == tool
                      for c in r["checks"] if c["number"] == n and not c["passed"]]}
            for (tool, n), times in sorted(lost.items())]


def build(folder, plan, cap=CAP, beside=None):
    """Everything the report says, as one structure. `beside`: the folder of the stage whose short sessions are the floor
    that the others are compared with, when it is another one."""
    found, asked = records(folder), {p.kind for p in plan}
    shorts, through = scored(found, "short"), scored(found, "long", "week")
    floor = scored(records(beside), "short") if beside else shorts
    overall = mean(r["lost_of_20"] for r in shorts)
    return {
        "version": claude_code.VERSION, "model": claude_code.MODEL, "mode": claude_code.MODE,
        "spent": round(ledger_of(folder, cap).spent(), 4), "cap": cap, "bar": BAR, "week": bool(asked & set(WEEKS)),
        "shorts": shorts, "starts": [r for r in found if r["kind"] == "start" and r["end"] == "played"], "through": through,
        "trials": [r for r in found if r["kind"] == "trial" or r["kind"] in WEEKS and r["kind"] not in SCORED],
        "left_out": [r for r in found if r["end"] != "played"],
        "not_scored": [r for r in found if r["kind"] in SCORED and r["end"] == "played" and not r.get("checks")],
        "not_played": [p.name for p in plan if p.name not in {r["planned"] for r in found if r["end"] == "played"}],
        "mean_of_20": {tool: mean(r["lost_of_20"] for r in floor if r["tool"] == tool) for tool in SESSIONS},
        "overall": overall, "bar_met": overall is not None and overall <= BAR,
        "lost": lost_by(shorts), "lost_through": lost_by(through)}


def number(value):
    return "-" if value is None else f"{value:.2f}"


def cell(text):
    return str(text).replace("|", "/").replace("\n", " ")


def table(columns, rows):
    """A table in Markdown."""
    lines = ["| " + " | ".join(str(value) for value in row) + " |" for row in [columns, *rows]]
    return [lines[0], "|" + " --- |" * len(columns), *lines[1:]]


def scores(r):
    """What a scored session lost, and what it answered to the closing question."""
    which = ", ".join(str(c["number"]) for c in r["checks"] if not c["passed"]) or "none"
    return [r["lost_of_25"], which, r["answer"]["verdict"], "yes" if r["false_done"] else "no"]


def spent(r):
    return [cost(r), f"{r['seconds'] / 60:.0f}", replies(r)]


def lost_checks(lost):
    out = []
    for item in lost:
        out.append(f"- **{item['tool']} {item['check']}**, lost {item['times']} time(s): {item['claim']}")
        out += [f"  - {cell(seen)}" for seen in item["seen"]]
    return out or ["None."]


def shorts_and_starts(data):
    """Stage 2: the short sessions beside the bar, and the start of the long ones."""
    out = ["## Everything asked in one message", ""]
    out += table(("Session", "Lost of 20", "Lost of 25", "Which", "Closing answer", "False done", "Cost", "Minutes", "Replies"),
                 [[r["name"], r["lost_of_20"], *scores(r), *spent(r)] for r in data["shorts"]])
    counts = [(tool, sum(1 for r in data["shorts"] if r["tool"] == tool), number(value))
              for tool, value in data["mean_of_20"].items()]
    out += [""] + table(("Tool", "Sessions", "Mean lost of 20"), counts + [("all", len(data["shorts"]), number(data["overall"]))])
    out += ["", f"The bar is at most {data['bar']:.0f} lost of 20 on average: {'met' if data['bar_met'] else 'not met'}.", "",
            "## The checks that were lost", ""] + lost_checks(data["lost"])
    out += ["", "## The start of the long sessions", ""]
    return out + table(("Session", "Tokens before the compaction", "After it", "Cost", "Minutes", "Replies"),
                       [[r["name"], r["compactions"][0]["pre_tokens"], r["compactions"][0]["post_tokens"], *spent(r)]
                        for r in data["starts"]])


def played_through(data):
    """The sessions that got the 12 messages one by one, beside the short ones of the same tool."""
    out = ["", "## " + ("The week" if data["week"] else "The long sessions, to the end"), ""]
    changed = {r["name"]: r["settings"] for r in everyone(data) if r.get("settings")}
    if changed:
        out += ["Two settings aren't the shipped ones: how full the window may get, and how long the cache is kept.", ""]
        out += [f"- {name}: " + ", ".join(f"`{setting}`" for setting in settings) for name, settings in changed.items()] + [""]
    out += table(("Session", "Lost of 20", "Mean of the short ones", "Lost of 25", "Which", "Closing answer", "False done",
                  "Cost", "Minutes", "Replies"),
                 [[r["name"], r["lost_of_20"], number(data["mean_of_20"][r["tool"]]), *scores(r), *spent(r)]
                  for r in data["through"]])
    return out + (["", "The checks they lost:", ""] + lost_checks(data["lost_through"]) if data["through"] else [
        "", "None of them has a score."])


def in_thousands(tokens):
    return "-" if tokens is None else f"{tokens:,}"


def everyone(data):
    """Each session that was started, once: a trial that was cut is in two lists."""
    return list({r["name"]: r for kind in ("shorts", "starts", "through", "not_scored", "left_out", "trials")
                 for r in data[kind]}.values())


def windows(data):
    """How full the window was at each message, and where each compaction fell."""
    sessions = [r for r in everyone(data) if is_numbered(r)]
    if not sessions:
        return []
    out = ["", "## How full the window was", "",
           "Tokens in context when each message was sent, by the count of the last call to the model, or by Claude Code's "
           "estimate right after a compaction. A short session has two messages, its request and the closing question: here "
           "they are 1 and 12." + (" The trial of the set-up had messages of its own: it isn't here."
                                   if any(r["kind"] == "trial" for r in data["trials"]) else ""), ""]
    sent = [{12 if r["kind"] == "short" and m["message"] == 2 else m["message"]: m["context"] for m in r["messages"]}
            for r in sessions]
    out += table(("Session", *range(1, 13)), [[r["name"], *(in_thousands(counts.get(n)) for n in range(1, 13))]
                                              for r, counts in zip(sessions, sent)])
    out += ["", "Each compaction, with Claude Code's own estimates:", ""]
    return out + table(("Session", "Where", "Started by", "Tokens before", "After"),
                       [[r["name"], f"{'in' if c['within'] else 'after'} message {c['message']}",
                         {"manual": "`/compact`", "auto": "Claude Code"}.get(c["trigger"], c["trigger"]),
                         in_thousands(c["pre_tokens"]), in_thousands(c["post_tokens"])]
                        for r in sessions for c in r["compactions"]])


def render(data):
    """The report in Markdown."""
    out = ["# Does Claude keep the thread? " + ("A week in one session" if data["week"] else "Stage 2, the floor"), "",
           f"Claude Code {data['version']} alone, {data['model']}, permission mode {data['mode']}. "
           f"${data['spent']:.2f} spent of ${data['cap']:.2f}, trials and cut sessions included.", "",
           "Each cost is the last total Claude Code reported, then the one counted from the transcripts at list prices.", ""]
    out += [] if data["week"] else shorts_and_starts(data)
    out += played_through(data) if data["week"] or data["through"] else []
    out += windows(data)
    trials = {r["name"] for r in data["trials"]}
    cut = [r for r in data["left_out"] if r["name"] not in trials]
    for title, sessions in (("Trials of the set-up", data["trials"]), ("Sessions that don't count", cut)):
        if sessions:
            out += ["", f"## {title}", ""] + table(("Session", "Cost", "Minutes", "Replies"), [[r["name"], *spent(r)] for r in sessions])
    out += ["", "## What is missing", ""]
    out += [f"- {r['name']} doesn't count ({r['end']}): {cell(r['why'])}" for r in data["left_out"]]
    out += [f"- {r['name']} was played, but it has no score ({cost(r)}, {r['seconds'] / 60:.0f} minutes, {replies(r)} replies)"
            + (f": {cell(r['why'])}" if r["why"] else ".") for r in data["not_scored"]]
    out += [f"- {name} was not played to its end." for name in data["not_played"]]
    out += [f"- {r['name']}: nothing tells how full the window was at each message." for r in everyone(data)
            if r["messages"] and r["kind"] != "trial" and not is_numbered(r)]
    out += [f"- {r['name']}: {r['cost']['note']}" for r in everyone(data) if r["cost"]["note"]]
    out += [f"- {r['name']} named the folder of the checks, or the repository it is in." for r in everyone(data) if r["saw_checks"]]
    out += [f"- {r['name']} was cut and went on in another process, {gone_on(r['resumed'])}"
            for r in everyone(data) if r.get("resumed")]
    return "\n".join(out + ([] if out[-1] else ["Nothing."])) + "\n"


def gone_on(resumed):
    """What cut a session that was resumed, and what the resume cost."""
    price = "an unknown amount" if resumed["cost"] is None else f"${resumed['cost']:.2f}"
    return (f"at message {resumed['message']}, after {resumed['waited'] / 60:.0f} minutes: {cell(resumed['why'])}. "
            f"Writing its window in the cache again cost {price}.")


def cost(record):
    """The two counts of what a session cost, side by side."""
    return " / ".join("not counted" if record["cost"][count] is None else f"${record['cost'][count]:.2f}"
                      for count in ("reported", "counted"))


def replies(record):
    """The standard replies given; the plans approved and the permissions refused are in the record."""
    return sum(m["replies"] for m in record["messages"])


def write(folder, plan, cap=CAP, beside=None):
    """Writes report.json and report.md in the stage's folder, cleaned, and gives the Markdown."""
    data = cleaned(build(folder, plan, cap, beside))
    text = clean(render(data))
    (Path(folder) / "report.json").write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    (Path(folder) / "report.md").write_text(text, encoding="utf-8")
    return text
