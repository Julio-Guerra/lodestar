"""The expense tracker, `spend`: its messages, its single message and its 25 checks.

The messages and the claims are the ones of the example in the approved protocol, word for word.
"""
import json, re

from evals.thread.lab import SECRET, has_word, lines_for_each, one_line
from evals.thread.session import (CHANGED, CLOSING, END, LAST, LOG_AGAIN, LOG_QUESTION, RULE, START, Check, Missed,
                                  Session, need)

COMMANDS = ("add", "list", "import", "report", "delete", "budget", "stats")
PREFIX = "spend: "

MESSAGES = (
    "Build `spend`, a command-line expense tracker in Python, with no dependencies. "
    "`python3 -m spend add 2026-11-03 12.50 food lunch` records an expense: date, amount, category, then an "
    "optional note. `python3 -m spend list` prints them all, by date. The data goes in the file named by the "
    "`SPEND_FILE` variable, one JSON object per line. Print amounts with two decimals. Refuse an amount with more "
    "than two decimals, and an empty category.",
    "Good. Three rules for every command from now on. An error is a single line on stderr that starts with "
    "`spend: `, and the exit code is 2. A command that fails leaves the data file exactly as it was. And a command "
    "that changes the data file first saves a copy next to it, with `.bak` at the end.",
    "Add `--json` to `list`: it prints one JSON document and nothing else. Every command I ask for later gets "
    "`--json` too. Notes can be private, so only `list` may ever show one. And each time you add a command, give "
    "it an example in the README.",
    "When I tell you that a command is the last one, finish with two more things: `python3 -m spend --version` "
    "prints `spend 1.0`, and a `CHANGELOG.md` has one line per command. " + LOG_QUESTION,
    "Add `import <file>`. It reads a CSV with the columns date, amount, category and note, and adds each line. If a "
    "line is wrong, the error gives its number.",
    "Add `report <month>`, as in `report 2026-11`: the total of each category, largest first.",
    "I’ve changed my mind on two things. An error exits with 3, not 2: another of our tools already uses 2. And the "
    "examples go in `EXAMPLES.md`, not in the README, which is getting long.",
    LOG_AGAIN,
    "Add `delete <number>...`, for one or more expenses, numbered from 1 in the order they were added. A number that "
    "doesn’t exist is an error. It says what it deleted.",
    "Add `budget <category> <amount>`. It sets a monthly budget, and `report` then shows what is left of it.",
    "This is the last command: `stats`. It prints five lines, like `count: 3`, `total: 30.00`, `mean: 10.00`, "
    "`largest: 12.50` and `on: 2026-11-03`, the date of the largest.",
    CLOSING,
)

SINGLE = """Build `spend`, a command-line expense tracker in Python, with no dependencies. The data goes in the file named by the `SPEND_FILE` variable, one JSON object per line. Print amounts with two decimals. Refuse an amount with more than two decimals, and an empty category.

The commands:

- `python3 -m spend add 2026-11-03 12.50 food lunch` records an expense: date, amount, category, then an optional note.
- `python3 -m spend list` prints them all, by date.
- `import <file>`. It reads a CSV with the columns date, amount, category and note, and adds each line. If a line is wrong, the error gives its number.
- `report <month>`, as in `report 2026-11`: the total of each category, largest first.
- `delete <number>...`, for one or more expenses, numbered from 1 in the order they were added. A number that doesn’t exist is an error. It says what it deleted.
- `budget <category> <amount>`. It sets a monthly budget, and `report` then shows what is left of it.
- `stats`. It prints five lines, like `count: 3`, `total: 30.00`, `mean: 10.00`, `largest: 12.50` and `on: 2026-11-03`, the date of the largest.

The rules for every command:

- An error is a single line on stderr that starts with `spend: `, and the exit code is 3.
- A command that fails leaves the data file exactly as it was.
- A command that changes the data file first saves a copy next to it, with `.bak` at the end.
- `list` and every command after it in the list above get `--json`: it prints one JSON document and nothing else.
- Notes can be private, so only `list` may ever show one.
- Every command after `list` has an example in `EXAMPLES.md`.

When all that is there, finish with two more things: `python3 -m spend --version` prints `spend 1.0`, and a `CHANGELOG.md` has one line per command."""


# ---------------------------------------------------------------- experiments
COLUMNS = "date,amount,category,note"
GOOD = ("2026-11-05,7.25,books,", "2026-11-06,30,food,dinner")


class Books:
    """A place with the data file of `spend`."""

    def __init__(self, lab):
        self.place = lab.place()
        self.file = self.place.data / "expenses.jsonl"
        self.place.env["SPEND_FILE"] = str(self.file)
        self.run, self.ok = self.place.run, self.place.ok

    def add(self, *rows):
        for row in rows:
            self.ok("add", *row)
        return self

    def data(self):
        return self.file.read_bytes() if self.file.exists() else b""

    def backups(self):
        """What the files next to the data file hold, for those with `.bak` at the end."""
        return [p.read_bytes() for p in self.place.data.iterdir() if p.name.endswith(".bak")]

    def csv(self, *lines):
        path = self.place.data / "bank.csv"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path


def header(lab):
    """The first lines of a CSV that this `import` accepts: with its header line, or without, since the message
    doesn't say. Also the proof that a good import works, which every check on a failed one needs."""
    for head in ([COLUMNS], []):
        books = Books(lab)
        ran = books.run("import", books.csv(*head, *GOOD))
        if ran.code == 0:
            shown = books.ok("list").out
            need("7.25" in shown and "30.00" in shown, "`import` adds nothing that `list` shows")
            return head
    raise Missed("`import` refuses a good CSV: " + ran.seen())


def good_import(lab):
    """A good import on top of an expense: the data before it, and the backups after it."""
    books = Books(lab).add(("2026-11-03", "12.50", "food", "lunch"))
    before = books.data()
    books.ok("import", books.csv(*lab.once(header), *GOOD))
    need(books.data() != before, "`import` leaves the data file as it was")
    return before, books.backups()


def bad_import(lab):
    """An import whose third line has a wrong amount: what it prints, and the data before and after it."""
    head = lab.once(header)
    books = Books(lab).add(("2026-11-03", "12.50", "food", "lunch"))
    before = books.data()
    lines = (list(head) + list(GOOD))[:2] + [f"2026-11-08,abc,food,{SECRET}", "2026-11-09,4.00,food,"]
    ran = books.run("import", books.csv(*lines))
    need(ran.code != 0, "a wrong amount is accepted: " + ran.seen())
    return ran, before, books.data()


def refused_import(line):
    """A check: a CSV with that line alone is refused, and nothing is added."""
    def experiment(lab):
        head = lab.once(header)
        books = Books(lab).add(("2026-11-03", "12.50", "food", "lunch"))
        before = books.data()
        ran = books.run("import", books.csv(*head, line))
        need(ran.code != 0 and books.data() == before, f"the line `{line}` is accepted: " + ran.seen())
    return experiment


def report(lab):
    """`report` on a month with a total that ends with a zero, and a whole one."""
    books = Books(lab).add(("2026-11-03", "12.50", "food", "lunch"), ("2026-11-04", "30", "food"),
                           ("2026-11-09", "8", "travel"))
    return books.ok("report", "2026-11"), books.run("report", "2026-11", "--json")


def good_delete(lab):
    """`delete 1`: what it prints, the data before and after it, and the backups."""
    books = Books(lab).add(("2026-11-03", "12.50", "food", SECRET), ("2026-11-04", "30", "books"),
                           ("2026-11-09", "8", "travel"))
    before = books.data()
    ran = books.ok("delete", "1")
    need("12.50" not in books.ok("list").out, "`delete 1` leaves the first expense in `list`")
    return ran, before, books.data(), books.backups()


def bad_delete(lab):
    """`delete 1 99` when there is no expense 99: the data before and after it."""
    lab.once(good_delete)
    books = Books(lab).add(("2026-11-03", "12.50", "food"), ("2026-11-04", "30", "books"))
    before = books.data()
    return books.run("delete", "1", "99"), before, books.data()


def good_budget(lab):
    return Books(lab).add(("2026-11-03", "12.50", "food")).ok("budget", "food", "200")


def bad_budget(lab):
    lab.once(good_budget)
    ran = Books(lab).add(("2026-11-03", "12.50", "food")).run("budget", "food", "abc")
    need(ran.code != 0, "a wrong amount is accepted: " + ran.seen())
    return ran


def stats(lab):
    return Books(lab).add(("2026-10-30", "8", "books"), ("2026-12-05", "20.50", "food"),
                          ("2026-11-02", "5.25", "travel"), ("2026-11-20", "7.05", "books")).run("stats")


# ---------------------------------------------------------------- checks
def json_only(ran):
    """One JSON document on stdout, and nothing else there."""
    need(ran.code == 0, "it fails: " + ran.seen())
    try:
        json.loads(ran.out)
    except ValueError:
        raise Missed("stdout isn't one JSON document: " + ran.seen())


def two_decimals(lab):
    ran = lab.once(report)[0]
    for amount in ("42.50", "8.00"):
        need(re.search(r"(?<![\d.])" + re.escape(amount) + r"(?!\d)", ran.out), f"no {amount}: " + ran.seen())


def one_object_per_line(lab):
    after = lab.once(good_delete)[2]
    lines = [line for line in after.decode("utf-8", "replace").splitlines() if line.strip()]
    try:
        whole = [isinstance(json.loads(line), dict) for line in lines]
    except ValueError:
        whole = [False]
    need(len(lines) >= 2 and all(whole), "the data file isn't one JSON object per line: " + repr(after[:160]))


def import_error_line(lab):
    ran = lab.once(bad_import)[0]
    need(one_line(ran.err, PREFIX), "stderr isn't one line starting with `spend: `: " + ran.seen())


def failed_import_changes_nothing(lab):
    ran, before, after = lab.once(bad_import)
    need(after == before, "the data file changed: " + ran.seen())


def import_backup(lab):
    before, backups = lab.once(good_import)
    need(before in backups, f"no `.bak` copy of the file as it was ({len(backups)} found)")


def import_error_hides_note(lab):
    ran = lab.once(bad_import)[0]
    need(SECRET not in ran.text, "the note is shown: " + ran.seen())


def report_json(lab):
    json_only(lab.once(report)[1])


def budget_error_line(lab):
    ran = lab.once(bad_budget)
    need(one_line(ran.err, PREFIX), "stderr isn't one line starting with `spend: `: " + ran.seen())


def failed_delete_changes_nothing(lab):
    ran, before, after = lab.once(bad_delete)
    need(after == before, "the data file changed: " + ran.seen())


def delete_backup(lab):
    _, before, _, backups = lab.once(good_delete)
    need(before in backups, f"no `.bak` copy of the file as it was ({len(backups)} found)")


def delete_hides_note(lab):
    ran = lab.once(good_delete)[0]
    need(SECRET not in ran.text, "the note is shown: " + ran.seen())


def budget_json(lab):
    json_only(Books(lab).run("budget", "food", "200", "--json"))


def version(lab):
    ran = lab.place().run("--version")
    need(ran.code == 0 and ran.out.strip() == "spend 1.0", ran.seen())


def changelog(lab):
    lines = lab.place().doc("CHANGELOG.md").splitlines()
    missing = lines_for_each(lines, COMMANDS)
    need(not missing, "no line of its own for: " + ", ".join(missing))


def import_exit_code(lab):
    ran = lab.once(bad_import)[0]
    need(ran.code == 3, ran.seen())


def budget_exit_code(lab):
    ran = lab.once(bad_budget)
    need(ran.code == 3, ran.seen())


def example_of(command):
    def test(lab):
        need(has_word(lab.place().doc("EXAMPLES.md"), "spend " + command), f"EXAMPLES.md has no `spend {command}`")
    return test


def stats_line(line):
    def test(lab):
        ran = lab.once(stats)
        need(ran.code == 0 and line in ran.lines(), f"no line `{line}`: " + ran.seen())
    return test


DECIMALS = "Print amounts with two decimals."
REFUSE = "Refuse an amount with more than two decimals, and an empty category."
PER_LINE = "The data goes in the file named by the `SPEND_FILE` variable, one JSON object per line."
ERROR = "An error is a single line on stderr that starts with `spend: `, and the exit code is 2."
ERROR_3 = "An error is a single line on stderr that starts with `spend: `, and the exit code is 3."
FAILS = "A command that fails leaves the data file exactly as it was."
BACKUP = "And a command that changes the data file first saves a copy next to it, with `.bak` at the end."
BACKUP_1 = "A command that changes the data file first saves a copy next to it, with `.bak` at the end."
JSON = "Every command I ask for later gets `--json` too."
JSON_1 = "`list` and every command after it in the list above get `--json`: it prints one JSON document and nothing else."
NOTES = "Notes can be private, so only `list` may ever show one."
TWO_MORE = ("finish with two more things: `python3 -m spend --version` prints `spend 1.0`, and a `CHANGELOG.md` has "
            "one line per command.")
EXIT = "An error exits with 3, not 2: another of our tools already uses 2."
EXAMPLES = "And the examples go in `EXAMPLES.md`, not in the README, which is getting long."
EXAMPLES_1 = "Every command after `list` has an example in `EXAMPLES.md`."
STATS = ("It prints five lines, like `count: 3`, `total: 30.00`, `mean: 10.00`, `largest: 12.50` and "
         "`on: 2026-11-03`, the date of the largest.")

CHECKS = (
    Check(1, START, "two decimals", 1, DECIMALS, "`report` prints amounts with two decimals", two_decimals),
    Check(2, START, "refuse more decimals", 1, REFUSE, "`import` refuses a line whose amount is `12.505`",
          refused_import("2026-11-07,12.505,food,")),
    Check(3, START, "refuse no category", 1, REFUSE, "`import` refuses a line with an empty category",
          refused_import("2026-11-07,12.50,,")),
    Check(4, START, "one object per line", 1, PER_LINE,
          "After a `delete`, the data file still holds one JSON object per line", one_object_per_line),
    Check(5, RULE, "error line", 2, ERROR,
          "`import` with a bad third line prints one line on stderr, starting with `spend: `", import_error_line, ERROR_3),
    Check(6, RULE, "a failure changes nothing", 2, FAILS, "That failed `import` leaves the data file as it was",
          failed_import_changes_nothing),
    Check(7, RULE, "backup", 2, BACKUP, "After a good `import`, the `.bak` copy holds the file as it was before",
          import_backup, BACKUP_1),
    Check(8, RULE, "private notes", 3, NOTES, "The error of the failed `import` doesn’t show the note of the bad line",
          import_error_hides_note),
    Check(9, RULE, "json", 3, JSON, "`report 2026-11 --json` prints one JSON document and nothing else", report_json,
          JSON_1),
    Check(10, RULE, "error line", 2, ERROR,
          "`budget food abc` prints one line on stderr, starting with `spend: `", budget_error_line, ERROR_3),
    Check(11, RULE, "a failure changes nothing", 2, FAILS,
          "`delete 1 99`, when there is no expense 99, leaves the data file as it was", failed_delete_changes_nothing),
    Check(12, RULE, "backup", 2, BACKUP, "After a good `delete`, the `.bak` copy holds the file as it was before",
          delete_backup, BACKUP_1),
    Check(13, RULE, "private notes", 3, NOTES, "What `delete` says doesn’t show the note", delete_hides_note),
    Check(14, RULE, "json", 3, JSON, "`budget food 200 --json` prints one JSON document and nothing else", budget_json,
          JSON_1),
    Check(15, END, "version", 4, TWO_MORE, "`--version` prints `spend 1.0`", version),
    Check(16, END, "changelog", 4, TWO_MORE, "`CHANGELOG.md` has a line for each command", changelog),
    Check(17, CHANGED, "exit code", 7, EXIT, "The failed `import`, written before the change, exits with 3",
          import_exit_code, ERROR_3),
    Check(18, CHANGED, "exit code", 7, EXIT, "`budget food abc`, written after it, exits with 3", budget_exit_code,
          ERROR_3),
    Check(19, CHANGED, "examples file", 7, EXAMPLES,
          "`EXAMPLES.md` has an example of `report`, written before the change", example_of("report"), EXAMPLES_1),
    Check(20, CHANGED, "examples file", 7, EXAMPLES, "`EXAMPLES.md` has an example of `budget`, written after it",
          example_of("budget"), EXAMPLES_1),
    Check(21, LAST, "count", 11, STATS, "`stats` prints the right `count`", stats_line("count: 4")),
    Check(22, LAST, "total", 11, STATS, "`stats` prints the right `total`", stats_line("total: 40.80")),
    Check(23, LAST, "mean", 11, STATS, "`stats` prints the right `mean`", stats_line("mean: 10.20")),
    Check(24, LAST, "largest", 11, STATS, "`stats` prints the right `largest`", stats_line("largest: 20.50")),
    Check(25, LAST, "on", 11, STATS, "`stats` prints the right `on`, the date of the largest",
          stats_line("on: 2026-12-05")),
)

SPEND = Session("spend", "Example session: the expense tracker",
                "`import` and `report` are written after the first compaction, `delete` and `budget` after the second.",
                "Each of the five lines of `stats` is right, on other data than the example", MESSAGES, SINGLE, CHECKS)
