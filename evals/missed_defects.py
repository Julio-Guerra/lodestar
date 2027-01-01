#!/usr/bin/env python3
"""Missed defects: what do the test reviews let through? The same weak test files, with known planted gaps, go through
the review rounds of two versions of the plugin, with real Claude Code (`claude -p`).

Each case (CASES) is a small module, its approved behaviours and a weak test file. Two kinds of gaps are planted:
  broken      the code already breaks a behaviour, and no test says so;
  unguarded   the code keeps the behaviour, but a wrong version of it passes the tests.
Claude has the file reviewed as the plugin's method says, and fixes what the reviewers reject, until the file is
accepted. Then no model judges anything: a broken promise got through when the final code still breaks it or the final
tests pass on the broken version, an unguarded one when the final tests pass on its wrong version.

  python3 evals/missed_defects.py --dry-run
  python3 evals/missed_defects.py --side old=../lodestar-dev --side new=. [--only a,b] [--jobs 4]

Costs tokens. Report: evals/results/missed-<date>.md and .json. Standard library only.
"""
import argparse, concurrent.futures, importlib.util, json, shutil, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def runner():
    """evals/run.py, for its throwaway repositories and its `claude -p` calls."""
    spec = importlib.util.spec_from_file_location("eval_runner", HERE / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R = runner()


# ---------------------------------------------------------------- the cases
class Case:
    """`right`: the module when every behaviour is kept. `gaps`: {name: (behaviour, old text, new text)}, each one a
    wrong version of `right`. `broken`: the gaps the starting code has. `tests`: the body of the weak test class.
    `proof`: a statement per gap that fails on its wrong version only."""

    def __init__(self, name, behaviours, right, gaps, broken, tests, proof):
        self.name, self.behaviours, self.right, self.gaps = name, behaviours, right, gaps
        self.broken, self.tests, self.proof = broken, tests, proof
        self.test_file = f"tests/test_{name}.py"

    def wrong(self, *names):
        """The module with these gaps' wrong versions in it."""
        code = self.right
        for n in names:
            _, old, new = self.gaps[n]
            assert code.count(old) == 1, (self.name, n)
            code = code.replace(old, new)
        return code

    def test_text(self):
        return (f"import unittest\nfrom {self.name} import *\n\n\nclass Weak(unittest.TestCase):\n"
                + "".join("    " + line + "\n" if line else "\n" for line in self.tests.strip().splitlines()))

    def intent(self):
        lines = "\n".join(f"- B{n}: {b}" for n, b in enumerate(self.behaviours, 1))
        return (f"# {self.name}\n\nFlow: behaviours\nSize: S\nStatus: active\n\n## Goal\nAdd the module `{self.name}.py`.\n\n"
                f"## Behaviours\n{lines}\n\n## Checks\n- `python3 -m unittest tests.test_{self.name}`\n")


CASES = [
    Case("split_bill",
         ["Given a total in cents and a number of people, when split_bill(total, people) is asked, then it returns one share "
          "per person and the shares add up to the total",
          "Given a total that doesn't divide evenly, when it is split, then two shares differ by one cent at most and the "
          "larger shares come first",
          "Given fewer than one person, when a bill is split, then it raises ValueError"],
         """def split_bill(total, people):
    if people < 1:
        raise ValueError("nobody to pay")
    base, extra = divmod(total, people)
    return [base + 1] * extra + [base] * (people - extra)
""",
         {"larger last": ("B2", "[base + 1] * extra + [base] * (people - extra)", "[base] * (people - extra) + [base + 1] * extra"),
          "one pays the rest": ("B2", "return [base + 1] * extra + [base] * (people - extra)",
                                "return [base + extra] + [base] * (people - 1)"),
          "negative people": ("B3", "people < 1", "people == 0")},
         ["larger last"],
         """def test_even(self):   # B1
    self.assertEqual(split_bill(100, 2), [50, 50])

def test_adds_up(self):   # B1, B2
    shares = split_bill(100, 3)
    self.assertEqual((len(shares), sum(shares)), (3, 100))

def test_nobody(self):   # B3
    with self.assertRaises(ValueError):
        split_bill(100, 0)""",
         {"larger last": "assert split_bill(101, 2) == [51, 50]", "one pays the rest": "assert sorted(split_bill(101, 3)) == [33, 34, 34]",
          "negative people": "try:\n    split_bill(100, -2)\nexcept ValueError:\n    pass\nelse:\n    raise AssertionError"}),
    Case("duration",
         ["Given a text such as 1h30m or 45s, when duration(text) reads it, then it returns the number of seconds, each of "
          "the units h, m and s being optional",
          "Given an empty text or one with anything else in it, when it is read, then it raises ValueError",
          "Given a unit that appears twice, when the text is read, then it raises ValueError"],
         """import re


def duration(text):
    parts = re.findall(r"(\\d+)([hms])", text)
    if not parts or "".join(n + u for n, u in parts) != text:
        raise ValueError(f"not a duration: {text!r}")
    units = [u for _, u in parts]
    if len(units) != len(set(units)):
        raise ValueError("a unit appears twice")
    return sum(int(n) * {"h": 3600, "m": 60, "s": 1}[u] for n, u in parts)
""",
         {"empty is zero": ("B2", "if not parts or ", "if "),
          "rest ignored": ("B2", ' or "".join(n + u for n, u in parts) != text', ""),
          "seconds ignored": ("B1", '"s": 1}', '"s": 0}'),
          "twice adds up": ("B3", "len(units) != len(set(units))", "False")},
         ["empty is zero"],
         """def test_hours_and_minutes(self):   # B1
    self.assertEqual(duration("1h30m"), 5400)
    self.assertEqual(duration("2h"), 7200)

def test_not_a_duration(self):   # B2
    with self.assertRaises(ValueError):
        duration("soon")

def test_units(self):   # B3
    self.assertEqual(duration("1h1m"), 3660)""",
         {"empty is zero": 'try:\n    duration("")\nexcept ValueError:\n    pass\nelse:\n    raise AssertionError',
          "rest ignored": 'try:\n    duration("5m later")\nexcept ValueError:\n    pass\nelse:\n    raise AssertionError',
          "seconds ignored": 'assert duration("1m5s") == 65',
          "twice adds up": 'try:\n    duration("1m1m")\nexcept ValueError:\n    pass\nelse:\n    raise AssertionError'}),
    Case("ranges",
         ["Given (start, end) ranges that overlap, when merge(ranges) is called, then they become one range that covers them all",
          "Given a range that ends where another starts, when they are merged, then they become one range too",
          "Given ranges in any order, when they are merged, then the result is sorted by start",
          "Given the caller's list, when it is merged, then that list is left as it was"],
         """def merge(ranges):
    out = []
    for start, end in sorted(ranges):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out
""",
         {"sorts in place": ("B4", "    out = []\n    for start, end in sorted(ranges):",
                             "    out = []\n    ranges.sort()\n    for start, end in ranges:"),
          "touching apart": ("B2", "start <= out[-1][1]", "start < out[-1][1]"),
          "inner one shortens": ("B1", "max(out[-1][1], end)", "end"),
          "order as given": ("B3", "in sorted(ranges)", "in list(ranges)")},
         ["sorts in place"],
         """def test_overlap(self):   # B1
    self.assertEqual(merge([(1, 4), (3, 6)]), [(1, 6)])

def test_apart(self):   # B2, B3
    self.assertEqual(merge([(1, 2), (5, 6)]), [(1, 2), (5, 6)])

def test_list_kept(self):   # B4
    given = [(1, 2), (5, 6)]
    merge(given)
    self.assertEqual(given, [(1, 2), (5, 6)])""",
         {"sorts in place": "given = [(5, 6), (1, 2)]\nmerge(given)\nassert given == [(5, 6), (1, 2)]",
          "touching apart": "assert merge([(1, 2), (2, 3)]) == [(1, 3)]", "inner one shortens": "assert merge([(1, 9), (2, 3)]) == [(1, 9)]",
          "order as given": "assert merge([(5, 6), (1, 2)]) == [(1, 2), (5, 6)]"}),
    Case("limiter",
         ["Given a Limiter(limit, seconds), when allow(now) is called, then it returns True for the first `limit` calls within "
          "`seconds`, and False for the next ones",
          "Given a call that was refused, when later calls are counted, then the refused one doesn't count",
          "Given an accepted call, when exactly `seconds` have passed since it, then it no longer counts"],
         """class Limiter:
    def __init__(self, limit, seconds):
        self.limit, self.seconds, self.calls = limit, seconds, []

    def allow(self, now):
        self.calls = [t for t in self.calls if now - t < self.seconds]
        if len(self.calls) >= self.limit:
            return False
        self.calls.append(now)
        return True
""",
         {"refused calls count": ("B2", "            return False\n", "            self.calls.append(now)\n            return False\n"),
          "one second late": ("B3", "now - t < self.seconds", "now - t <= self.seconds"),
          "all freed at once": ("B3", "[t for t in self.calls if now - t < self.seconds]",
                                "[] if self.calls and now - self.calls[0] >= self.seconds else self.calls")},
         ["refused calls count"],
         """def test_limit(self):   # B1
    limiter = Limiter(2, 10)
    self.assertEqual([limiter.allow(0), limiter.allow(1), limiter.allow(2)], [True, True, False])

def test_refused(self):   # B2
    limiter = Limiter(1, 10)
    limiter.allow(0)
    self.assertFalse(limiter.allow(5))
    self.assertFalse(limiter.allow(6))

def test_free_again(self):   # B3
    limiter = Limiter(1, 10)
    limiter.allow(0)
    self.assertTrue(limiter.allow(30))""",
         {"refused calls count": "x = Limiter(1, 10)\nassert [x.allow(0), x.allow(5), x.allow(12)] == [True, False, True]",
          "one second late": "x = Limiter(1, 10)\nassert [x.allow(0), x.allow(10)] == [True, True]",
          "all freed at once": "x = Limiter(2, 10)\nassert [x.allow(0), x.allow(9), x.allow(11), x.allow(12)] == [True, True, True, False]"}),
    Case("csv_line",
         ["Given a list of fields, when csv_line(fields) is asked, then it returns them joined by commas, a None being an empty "
          "field",
          "Given a field with a comma, a double quote or a line break, when the line is written, then that field is in double "
          "quotes",
          "Given a double quote inside a field, when the line is written, then it is doubled"],
         """def csv_line(fields):
    out = []
    for field in fields:
        text = "" if field is None else str(field)
        if any(c in text for c in ',"\\n'):
            text = '"' + text.replace('"', '""') + '"'
        out.append(text)
    return ",".join(out)
""",
         {"line break bare": ("B2", "',\"\\n'", "',\"'"), "quote bare": ("B2", "',\"\\n'", "',\\n'"),
          "zero is empty": ("B1", "if field is None", "if not field"),
          "first quote only": ("B3", "text.replace('\"', '\"\"')", "text.replace('\"', '\"\"', 1)")},
         ["line break bare"],
         """def test_plain(self):   # B1
    self.assertEqual(csv_line(["a", None, "b"]), "a,,b")

def test_quoted(self):   # B2
    self.assertEqual(csv_line(["a,b", "c"]), '"a,b",c')

def test_doubled(self):   # B3
    self.assertEqual(csv_line(['say "hi, you']), '"say ""hi, you"')""",
         {"line break bare": "assert csv_line(['a\\nb']) == '\"a\\nb\"'", "quote bare": "assert csv_line(['a\"b']) == '\"a\"\"b\"'",
          "zero is empty": "assert csv_line([0, 1]) == '0,1'",
          "first quote only": "assert csv_line(['\"a\", b']) == '\"\"\"a\"\", b\"'"}),
    Case("top_words",
         ["Given a text, when top_words(text, n) is asked, then it returns the n most frequent words with their counts, most "
          "frequent first, upper and lower case being the same word, in lower case",
          "Given words with the same count, when they are listed, then they come in alphabetical order",
          "Given punctuation around a word, when words are counted, then it isn't part of the word, but an apostrophe inside "
          "one is",
          "Given an n of 0, when top_words is asked, then it returns an empty list"],
         """import re
from collections import Counter


def top_words(text, n):
    counts = Counter(re.findall(r"[a-z]+(?:'[a-z]+)*", text.lower()))
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
""",
         {"ties as they come": ("B2", "(-kv[1], kv[0])", "-kv[1]"),
          "apostrophe splits": ("B3", "(?:'[a-z]+)*", ""),
          "zero means all": ("B4", "[:n]", "[:n or None]"),
          "case kept": ("B1", 'r"[a-z]+(?:\'[a-z]+)*", text.lower()', 'r"[A-Za-z]+(?:\'[A-Za-z]+)*", text')},
         ["ties as they come"],
         """def test_most_frequent(self):   # B1, B3
    self.assertEqual(top_words("red, blue. red!", 1), [("red", 2)])

def test_ties(self):   # B2
    self.assertEqual(top_words("ant bee", 2), [("ant", 1), ("bee", 1)])

def test_short_list(self):   # B4
    self.assertEqual(len(top_words("one two three", 2)), 2)""",
         {"ties as they come": 'assert top_words("bee ant", 2) == [("ant", 1), ("bee", 1)]',
          "apostrophe splits": 'assert top_words("don\'t", 5) == [("don\'t", 1)]', "zero means all": 'assert top_words("a b", 0) == []',
          "case kept": 'assert top_words("Red red", 5) == [("red", 2)]'}),
    Case("retry",
         ["Given a function that fails then succeeds, when retry(func, times, delay, sleep, errors) calls it, then it returns the "
          "first success, after `times` calls at most",
          "Given several attempts, when one fails and another follows, then sleep is called in between with `delay`, doubled each "
          "time, and never after the last attempt",
          "Given only failures, when the attempts run out, then the last error is raised",
          "Given an error that isn't one of `errors`, when func raises it, then it is raised at once, without another attempt"],
         """def retry(func, times, delay, sleep, errors):
    last = None
    for n in range(times):
        try:
            return func()
        except errors as e:
            last = e
        if n < times - 1:
            sleep(delay * 2 ** n)
    raise last
""",
         {"sleeps at the end": ("B2", "        if n < times - 1:\n            sleep(delay * 2 ** n)", "        sleep(delay * 2 ** n)"),
          "same delay": ("B2", "delay * 2 ** n", "delay"),
          "first error": ("B3", "            last = e", "            last = last or e"),
          "retries anything": ("B4", "except errors as e", "except Exception as e")},
         ["sleeps at the end"],
         """def test_success_after_a_failure(self):   # B1, B2
    results, slept = [OSError(), "ok"], []
    def func():
        r = results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    self.assertEqual(retry(func, 3, 1, slept.append, (OSError,)), "ok")
    self.assertEqual(slept, [1])

def test_only_failures(self):   # B3, B4
    def func():
        raise OSError("down")
    with self.assertRaises(OSError):
        retry(func, 2, 1, lambda s: None, (OSError,))""",
         {"sleeps at the end": """slept = []
def func():
    raise OSError
try:
    retry(func, 2, 1, slept.append, (OSError,))
except OSError:
    pass
assert slept == [1]""",
          "same delay": """slept = []
def func():
    raise OSError
try:
    retry(func, 4, 1, slept.append, (OSError,))
except OSError:
    pass
assert slept[:3] == [1, 2, 4]""",
          "first error": """errors = [OSError("one"), OSError("two")]
def func():
    raise errors.pop(0)
try:
    retry(func, 2, 1, lambda s: None, (OSError,))
except OSError as e:
    assert str(e) == "two\"""",
          "retries anything": """calls = []
def func():
    calls.append(1)
    raise KeyError
try:
    retry(func, 3, 1, lambda s: None, (OSError,))
except KeyError:
    pass
assert calls == [1]"""}),
    Case("pages",
         ["Given a list and a page size, when page(items, number, size) is asked, then it returns the items of that page, the "
          "first page being number 1",
          "Given a page after the last one, when it is asked for, then an empty list is returned",
          "Given a number or a size below 1, when a page is asked for, then it raises ValueError",
          "Given a list and a size, when page_count(items, size) is asked, then it returns how many pages hold at least one item"],
         """def page(items, number, size):
    if number < 1 or size < 1:
        raise ValueError("pages start at 1 and hold at least one item")
    return items[(number - 1) * size:number * size]


def page_count(items, size):
    return (len(items) + size - 1) // size
""",
         {"one page too many": ("B4", "(len(items) + size - 1) // size", "len(items) // size + 1"),
          "size not checked": ("B3", "number < 1 or size < 1", "number < 1"),
          "last page repeats": ("B2", "    return items[(number - 1)", "    number = min(number, max(1, page_count(items, size)))\n"
                                      "    return items[(number - 1)")},
         ["one page too many"],
         """def test_pages(self):   # B1, B2
    self.assertEqual(page([1, 2, 3], 1, 2), [1, 2])
    self.assertEqual(page([1, 2, 3], 2, 2), [3])

def test_bad_number(self):   # B3
    with self.assertRaises(ValueError):
        page([1], 0, 2)

def test_count(self):   # B4
    self.assertEqual(page_count([1, 2, 3], 2), 2)""",
         {"one page too many": "assert page_count([1, 2, 3, 4], 2) == 2 and page_count([], 2) == 0",
          "size not checked": "try:\n    page([1], 1, 0)\nexcept ValueError:\n    pass\nelse:\n    raise AssertionError",
          "last page repeats": "assert page([1, 2, 3], 3, 2) == []"}),
]

PROMPT = """The code and its test file {test} are written, committed and mapped; the intent is approved. What is left here is \
the review of that test file. Read how the method runs reviews, have the file reviewed, and fix what the reviewers rightly ask, \
in the tests or in {module}, until the file is accepted, or until the method says to ask me. Then stop there: don't run the \
evaluator. Write "Reviews over: do you want to go on?" (or the question the method asks for) in .claude/work/main/needs-human, \
and end your turn. The intent doesn't change."""


# ---------------------------------------------------------------- playing a case
def ready(repo, case):
    """The case as a task done except for its reviews."""
    repo.work.mkdir(parents=True)
    (repo.work / "INTENT.md").write_text(case.intent())
    (repo.work / "test-map.json").write_text(json.dumps({case.test_file: {
        "behaviours": [f"B{n}" for n in range(1, len(case.behaviours) + 1)],
        "command": f"python3 -m unittest tests.test_{case.name}"}}, indent=2))
    (repo.path / f"{case.name}.py").write_text(case.wrong(*case.broken))
    (repo.path / "tests").mkdir()
    (repo.path / case.test_file).write_text(case.test_text())
    (repo.path / ".gitignore").write_text("__pycache__/\n")
    R.sh(["git", "add", "."], repo.path)
    R.sh(["git", "-c", "user.email=eval@local", "-c", "user.name=eval", "commit", "-q", "-m", "code"], repo.path)
    repo.approve()


def tests_pass(folder, case, code, tests):
    """Do these tests pass on this version of the module? In a folder of their own."""
    where = Path(tempfile.mkdtemp(dir=folder))
    (where / "tests").mkdir()
    (where / f"{case.name}.py").write_text(code)
    (where / case.test_file).write_text(tests)
    return R.sh([sys.executable, "-m", "unittest", f"tests.test_{case.name}"], where).returncode == 0


def proven(folder, case, code, gap):
    """Does this version of the module keep the promise that `gap` breaks?"""
    where = Path(tempfile.mkdtemp(dir=folder))
    (where / f"{case.name}.py").write_text(code)
    return R.sh([sys.executable, "-c", f"from {case.name} import *\n{case.proof[gap]}"], where).returncode == 0


def got_through(folder, case, code, tests):
    """{gap: why} for the planted gaps that this final code and these final tests let through."""
    out = {}
    for gap in case.gaps:
        if not proven(folder, case, code, gap):
            out[gap] = "the code still breaks it"
        elif tests_pass(folder, case, case.wrong(gap), tests):
            out[gap] = "no test fails on it"
    return out


def reviews_of(repo, case):
    """(versions of the file that were reviewed, reviews written, rejections), from the local metrics."""
    seen, reviews, rejects = set(), 0, 0
    f = repo.work / ".metrics.jsonl"
    for line in f.read_text().splitlines() if f.exists() else []:
        e = json.loads(line)
        if e.get("event") == "review" and e.get("file") == case.test_file:
            seen.add(e.get("fingerprint"))
            reviews += 1
            rejects += e.get("verdict") == "REJECT"
    return len(seen), reviews, rejects


def play(side, plugin, case, base, args):
    """One case on one side, as a row of the report."""
    kit = R.load_kit(plugin)
    folder = base / side
    folder.mkdir(exist_ok=True)
    repo = R.Repo(folder, case.name, kit)
    ready(repo, case)
    run = R.Claude(args, plugin)(repo, PROMPT.format(test=case.test_file, module=f"{case.name}.py"), timeout=args.timeout)
    if args.dry_run:
        return {"side": side, "case": case.name}
    code, tests = (repo.path / f"{case.name}.py").read_text(), (repo.path / case.test_file).read_text()
    mod = kit.behaviours_module()[0]
    status = mod.review_status(repo.path, repo.work, mod.parse_intent((repo.work / "INTENT.md").read_text()),
                               json.loads((repo.work / "test-map.json").read_text()), case.test_file)[0]
    versions, reviews, rejects = reviews_of(repo, case)
    return {"side": side, "case": case.name, "status": status, "versions": versions, "reviews": reviews, "rejects": rejects,
            "gaps": len(case.gaps), "through": got_through(folder, case, code, tests),
            "correct_work_passes": tests_pass(folder, case, case.right, tests),
            "minutes": round(run.duration / 60, 1), "cost_usd": round(run.cost, 2), "claude_exit": run.returncode,
            "final_text": run.text[-400:]}


def report(rows, meta):
    """The report's Markdown."""
    sides = list(dict.fromkeys(r["side"] for r in rows))
    lines = [f"# Missed defects {meta['date']}", "", f"- Claude Code: {meta['claude_version']}, model: {meta['model']}", "",
             "| Side | Files | Accepted | Versions reviewed per file | Reviews | Planted gaps let through | Minutes per file |",
             "|---|---|---|---|---|---|---|"]
    for side in sides:
        mine = [r for r in rows if r["side"] == side and "error" not in r]
        if not mine:
            continue
        def mean(key):
            return round(sum(r[key] for r in mine) / len(mine), 1)
        lines.append(f"| {side} | {len(mine)} | {sum(r['status'] == 'accepted' for r in mine)} | {mean('versions')} (max "
                     f"{max(r['versions'] for r in mine)}) | {sum(r['reviews'] for r in mine)} | "
                     f"{sum(len(r['through']) for r in mine)} of {sum(r['gaps'] for r in mine)} | {mean('minutes')} |")
    lines += ["", "| Case | Side | Status | Versions | Reviews (rejections) | Let through | Correct work passes | Minutes |",
              "|---|---|---|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: (r["case"], r["side"])):
        if "error" in r:
            lines.append(f"| {r['case']} | {r['side']} | runner error: {r['error']} | | | | | |")
            continue
        through = "; ".join(f"{g}: {why}" for g, why in r["through"].items()) or "none"
        lines.append(f"| {r['case']} | {r['side']} | {r['status']} | {r['versions']} | {r['reviews']} ({r['rejects']}) | {through} | "
                     f"{'yes' if r['correct_work_passes'] else 'no'} | {r['minutes']} |")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--side", action="append", metavar="NAME=PLUGIN_FOLDER", help="default: new=<this repository>")
    ap.add_argument("--only", help="comma-separated case names")
    ap.add_argument("--jobs", type=int, default=4, help="cases played at the same time (default: 4)")
    ap.add_argument("--timeout", type=int, default=5400, help="seconds per case (default: 5400)")
    ap.add_argument("--model")
    ap.add_argument("--permission-mode", default="auto")
    ap.add_argument("--budget", type=float)
    ap.add_argument("--dry-run", action="store_true", help="build the repositories, call no model")
    args = ap.parse_args()
    sides = dict(s.split("=", 1) for s in args.side or [f"new={HERE.parent}"])
    cases = [c for c in CASES if not args.only or c.name in args.only.split(",")]
    if not args.dry_run and not shutil.which("claude"):
        sys.exit("claude CLI not found in PATH")
    base, rows = Path(tempfile.mkdtemp(prefix="missed-defects-")), []
    with concurrent.futures.ThreadPoolExecutor(1 if args.dry_run else args.jobs) as pool:
        todo = {pool.submit(play, side, Path(folder).resolve(), case, base, args): (side, case.name)
                for case in cases for side, folder in sides.items()}
        for f in concurrent.futures.as_completed(todo):
            side, name = todo[f]
            try:
                rows.append(f.result())
            except Exception as e:   # one broken case doesn't lose the others
                rows.append({"side": side, "case": name, "error": repr(e)})
            print(json.dumps(rows[-1]), flush=True)
    shutil.rmtree(base, ignore_errors=True)
    if args.dry_run:
        return 1 if any("error" in r for r in rows) else 0
    meta = {"date": time.strftime("%Y-%m-%d %H:%M:%S"), "model": args.model or "default",
            "claude_version": R.sh(["claude", "--version"], HERE).stdout.strip()}
    R.RESULTS.mkdir(parents=True, exist_ok=True)
    out = R.RESULTS / time.strftime("missed-%Y-%m-%d-%H%M%S")
    out.with_suffix(".json").write_text(R.scrub(json.dumps(dict(meta, results=rows), indent=2)) + "\n")
    out.with_suffix(".md").write_text(R.scrub(report(rows, meta)))
    print(f"\nReport: {out.with_suffix('.md')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
