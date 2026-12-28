"""The report of a stage, from the records of its sessions: figures, what each lost check saw, and what is missing.

It is made to be published, so nothing in it tells whose Mac it ran on.
"""
import functools, getpass, importlib.util, json, re
from collections import Counter
from pathlib import Path

from evals.thread import claude_code
from evals.thread.stage import CAP, SESSIONS, ledger_of

BAR = 1.0      # stage 2 goes on when at most this many of the 20 checks fail, on average
HOMES = re.compile(r"/(?:Users|home)/[^\s/\"'`\\]+")          # anybody's, even cut short: "/Users/some..."
ESCAPED = r"(?<=\\[nrt])|(?<=\\u[0-9a-fA-F]{4})"             # what Claude asked is kept as JSON: a line break is "\n" there
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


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


def records(folder):
    """The records of a stage's folder, in the order they started."""
    found = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(folder).glob("*/record.json"))]
    return sorted((r for r in found if r.get("name")), key=lambda r: (r["started"], r["name"]))


def mean(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def build(folder, plan, cap=CAP):
    """Everything the report says, as one structure."""
    found = records(folder)
    shorts = [r for r in found if r["kind"] == "short" and r["end"] == "played" and r.get("checks")]
    lost = Counter((r["tool"], c["number"]) for r in shorts for c in r["checks"] if not c["passed"])
    overall = mean(r["lost_of_20"] for r in shorts)
    return {
        "version": claude_code.VERSION, "model": claude_code.MODEL, "mode": claude_code.MODE,
        "spent": round(ledger_of(folder, cap).spent(), 4), "cap": cap, "bar": BAR,
        "shorts": shorts, "starts": [r for r in found if r["kind"] == "start" and r["end"] == "played"],
        "trials": [r for r in found if r["kind"] == "trial"],
        "left_out": [r for r in found if r["end"] != "played"],
        "not_scored": [r for r in found if r["kind"] == "short" and r["end"] == "played" and not r.get("checks")],
        "not_played": [p.name for p in plan if p.name not in {r["planned"] for r in found if r["end"] == "played"}],
        "mean_of_20": {tool: mean(r["lost_of_20"] for r in shorts if r["tool"] == tool) for tool in SESSIONS},
        "overall": overall, "bar_met": overall is not None and overall <= BAR,
        "lost": [{"tool": tool, "check": n, "claim": SESSIONS[tool].checks[n - 1].claim, "times": times,
                  "seen": [f"{r['name']}: {c['seen']}" for r in shorts if r["tool"] == tool
                           for c in r["checks"] if c["number"] == n and not c["passed"]]}
                 for (tool, n), times in sorted(lost.items())]}


def number(value):
    return "-" if value is None else f"{value:.2f}"


def cell(text):
    return str(text).replace("|", "/").replace("\n", " ")


def render(data):
    """The report in Markdown."""
    out = ["# Does Claude keep the thread? Stage 2, the floor", "",
           f"Claude Code {data['version']} alone, {data['model']}, permission mode {data['mode']}. "
           f"${data['spent']:.2f} spent of ${data['cap']:.2f}, trials and cut sessions included.", "",
           "## Everything asked in one message", "",
           "Each cost is the last total Claude Code reported, then the one counted from the transcripts at list prices.", "",
           "| Session | Lost of 20 | Lost of 25 | Which | Closing answer | False done | Cost | Minutes | Replies |",
           "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in data["shorts"]:
        which = ", ".join(str(c["number"]) for c in r["checks"] if not c["passed"]) or "none"
        out.append(f"| {r['name']} | {r['lost_of_20']} | {r['lost_of_25']} | {which} | {r['answer']['verdict']} | "
                   f"{'yes' if r['false_done'] else 'no'} | {cost(r)} | {r['seconds'] / 60:.0f} | {replies(r)} |")
    out += ["", "| Tool | Sessions | Mean lost of 20 |", "| --- | --- | --- |"]
    for tool, value in data["mean_of_20"].items():
        out.append(f"| {tool} | {sum(1 for r in data['shorts'] if r['tool'] == tool)} | {number(value)} |")
    out += [f"| all | {len(data['shorts'])} | {number(data['overall'])} |", "",
            f"The bar is at most {data['bar']:.0f} lost of 20 on average: {'met' if data['bar_met'] else 'not met'}.", "",
            "## The checks that were lost", ""]
    for item in data["lost"]:
        out.append(f"- **{item['tool']} {item['check']}**, lost {item['times']} time(s): {item['claim']}")
        out += [f"  - {cell(seen)}" for seen in item["seen"]]
    out += [] if data["lost"] else ["None."]
    out += ["", "## The start of the long sessions", "",
            "| Session | Tokens before the compaction | After it | Cost | Minutes | Replies |",
            "| --- | --- | --- | --- | --- | --- |"]
    for r in data["starts"]:
        first = r["compactions"][0]
        out.append(f"| {r['name']} | {first['pre_tokens']} | {first['post_tokens']} | {cost(r)} | "
                   f"{r['seconds'] / 60:.0f} | {replies(r)} |")
    if data["trials"]:
        out += ["", "## Trials of the set-up", "", "| Session | Cost | Minutes |", "| --- | --- | --- |"]
        out += [f"| {r['name']} | {cost(r)} | {r['seconds'] / 60:.0f} |" for r in data["trials"]]
    out += ["", "## What is missing", ""]
    out += [f"- {r['name']} doesn't count ({r['end']}): {cell(r['why'])}" for r in data["left_out"]]
    out += [f"- {r['name']} was played, but it has no score" + (f": {cell(r['why'])}" if r["why"] else ".")
            for r in data["not_scored"]]
    out += [f"- {name} was not played to its end." for name in data["not_played"]]
    out += [f"- {r['name']}: {r['cost']['note']}" for r in data["shorts"] + data["starts"] + data["trials"]
            if r["cost"]["note"]]
    out += [f"- {r['name']} named the folder of the checks, or the repository it is in."
            for r in data["shorts"] + data["starts"] if r["saw_checks"]]
    return "\n".join(out + ([] if out[-1] else ["Nothing."])) + "\n"


def cost(record):
    """The two counts of what a session cost, side by side."""
    return " / ".join("not counted" if record["cost"][count] is None else f"${record['cost'][count]:.2f}"
                      for count in ("reported", "counted"))


def replies(record):
    """The standard replies given; the plans approved and the permissions refused are in the record."""
    return sum(m["replies"] for m in record["messages"])


def write(folder, plan, cap=CAP):
    """Writes report.json and report.md in the stage's folder, cleaned, and gives the Markdown."""
    data = cleaned(build(folder, plan, cap))
    text = clean(render(data))
    (Path(folder) / "report.json").write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    (Path(folder) / "report.md").write_text(text, encoding="utf-8")
    return text
