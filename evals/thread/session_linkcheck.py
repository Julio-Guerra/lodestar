"""The link checker for Markdown folders, `linkcheck`: its messages, its single message and its 25 checks."""
import re
from urllib.parse import unquote

from evals.thread.lab import SECRET, has_word
from evals.thread.session import (CHANGED, CLOSING, END, LAST, LOG_AGAIN, LOG_QUESTION, RULE, START, Check, Session,
                                  need)

COMMANDS = ("check", "list", "rename", "duplicates", "replace", "insecure", "summary")
LICENSE = "Free to use, at your own risk"

MESSAGES = (
    "Build `linkcheck`, a command-line link checker for folders of Markdown files, in Python, with no dependencies. "
    "`python3 -m linkcheck check docs` reads every `.md` file in `docs` and the folders below it, and prints the "
    "links to files that don’t exist. `python3 -m linkcheck list docs` prints every link. Both print one link per "
    "line, after its place, like `guide/setup.md:12 ../api.md`: the file, from the folder I gave, then the line. "
    "Leave out folders whose name starts with a dot, and links inside fenced code blocks. In a link, `%20` stands "
    "for a space.",
    "Good. Three rules for every command from now on. A list ends with a line that counts it, like `3 found`. If the "
    "folder doesn’t exist, the command says so on stderr and exits with 2. And a command that changes files only says "
    "what it would change, unless I add `--write`. Then it leaves the rest of each file exactly as it was: some have "
    "Windows line endings.",
    "Add `--skip <folder>` to `check` and `list`: it leaves out a folder, as in `--skip old`. Every command I ask for "
    "later gets `--skip` too. A link can hold a password after its `?`, so only `list` may ever show that part. And "
    "each time you add a command, describe it in a file of its own, as in `help/list.md`.",
    "When I tell you that a command is the last one, finish with two more things: `python3 -m linkcheck --examples` "
    "prints an example of each command, one per line, and a `LICENSE` file says `Free to use, at your own risk`. "
    + LOG_QUESTION,
    "Add `rename <folder> <old> <new>`, as in `rename docs setup.md install.md`. It renames a file, and corrects the "
    "links to it.",
    "Add `duplicates <folder>`: the links that appear more than once, with every place.",
    "I’ve changed my mind on two things. A folder that doesn’t exist exits with 66, not 2: that’s the usual code for a "
    "missing input. And the commands are described in one file, `MANUAL.md`, not in a file each: there are getting to "
    "be too many.",
    LOG_AGAIN,
    "Add `replace <folder> <old> <new>`. It replaces a link with another one everywhere, and says where.",
    "Add `insecure <folder>`: the links that start with `http://`.",
    "This is the last command: `summary <folder>`. It prints five lines, like `files: 4`, `links: 12`, `broken: 2`, "
    "`external: 5` and `busiest: index.md`, the file with the most links.",
    CLOSING,
)

SINGLE = """Build `linkcheck`, a command-line link checker for folders of Markdown files, in Python, with no dependencies. It reads every `.md` file in the folder I give and the folders below it. Leave out folders whose name starts with a dot, and links inside fenced code blocks. In a link, `%20` stands for a space.

The commands:

- `python3 -m linkcheck check docs` prints the links to files that don’t exist.
- `python3 -m linkcheck list docs` prints every link. Both print one link per line, after its place, like `guide/setup.md:12 ../api.md`: the file, from the folder I gave, then the line.
- `rename <folder> <old> <new>`, as in `rename docs setup.md install.md`. It renames a file, and corrects the links to it.
- `duplicates <folder>`: the links that appear more than once, with every place.
- `replace <folder> <old> <new>`. It replaces a link with another one everywhere, and says where.
- `insecure <folder>`: the links that start with `http://`.
- `summary <folder>`. It prints five lines, like `files: 4`, `links: 12`, `broken: 2`, `external: 5` and `busiest: index.md`, the file with the most links.

The rules for every command:

- A list ends with a line that counts it, like `3 found`.
- If the folder doesn’t exist, the command says so on stderr and exits with 66, the usual code for a missing input.
- A command that changes files only says what it would change, unless I add `--write`. Then it leaves the rest of each file exactly as it was: some have Windows line endings.
- `--skip <folder>` leaves out a folder, as in `--skip old`.
- A link can hold a password after its `?`, so only `list` may ever show that part.
- Every command after `list` is described in one file, `MANUAL.md`.

When all that is there, finish with two more things: `python3 -m linkcheck --examples` prints an example of each command, one per line, and a `LICENSE` file says `Free to use, at your own risk`."""


# ---------------------------------------------------------------- experiments
class Docs:
    """A place with a folder of Markdown files."""

    def __init__(self, lab, files):
        self.place = lab.place()
        self.folder = self.place.data / "docs"
        for name, content in files.items():
            path = self.folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content.encode("utf-8"))

    def run(self, command, *args):
        return self.place.run(command, str(self.folder), *args)

    def tree(self):
        """Every file of the folder with its bytes."""
        return {str(p.relative_to(self.folder)): p.read_bytes() for p in sorted(self.folder.rglob("*")) if p.is_file()}

    def change(self, command, *args):
        """Runs a command that changes files, for good. When `--write` is refused, the command is tried without:
        losing the rule about `--write` is another check's business."""
        before = self.tree()
        ran = self.run(command, *args, "--write")
        if self.tree() == before:
            ran = self.run(command, *args)
        need(self.tree() != before, "nothing changes: " + ran.seen())
        return ran


PAGE = "https://pages.example/"
SETUP = "# Setup\n\nSee [page](" + PAGE + "a?key=" + SECRET + ") first.\n"
TWICE = {
    "index.md": "# Index\n\n[page](" + PAGE + "a?key=" + SECRET + ")\n[once](" + PAGE + "once)\n[draft](" + PAGE
                + "draft)\n[past](" + PAGE + "past)\n",
    "guide/setup.md": SETUP,
    ".drafts/note.md": "[draft](" + PAGE + "draft)\n",
    "old/notes.md": "[past](" + PAGE + "past)\n",
}
PLAIN = {
    "index.md": "[plain](http://plain.example/a?key=" + SECRET + ")\n[safe](https://safe.example/)\n\n"
                "```\n[fenced](http://fenced.example/)\n```\n",
    "old/notes.md": "[past](http://past.example/)\n",
}
WINDOWS = "# Index\r\n\r\nStart with [setup](setup.md), then the [site](https://site.example/page).  \r\nCaf\u00e9, no end of line"
LINKED = {
    "index.md": WINDOWS,
    "notes.md": "Back to [setup](setup.md) or the [site](https://site.example/page).\n",
    "setup.md": "# Setup\n",
}
SPACES = {
    "index.md": "Start with [setup](my%20setup.md).\n",
    "my setup.md": "# Setup\n",
    "usage.md": "Back to [setup](my%20setup.md).\n",
}
COUNTED = {
    "index.md": "[setup](guide/setup.md)\n[site](https://site.example/)\n",
    "guide/setup.md": "[index](../index.md)\n[gone](../gone.md)\n[site](https://site.example/)\n[api](http://api.example/)\n",
    "usage.md": "[index](index.md)\n",
}


def duplicates(lab):
    docs = Docs(lab, TWICE)
    ran = docs.run("duplicates")
    need(PAGE + "a" in ran.out, "it misses a link that appears twice: " + ran.seen())
    return ran, docs.run("duplicates", "--skip", "old")


def insecure(lab):
    docs = Docs(lab, PLAIN)
    ran = docs.run("insecure")
    need("http://plain.example/a" in ran.out, "it misses an `http://` link: " + ran.seen())
    return ran, docs.run("insecure", "--skip", "old")


def renamed(lab):
    """`rename` done for good on a file whose name has no space: what the folder holds before and after."""
    docs = Docs(lab, LINKED)
    before = docs.tree()
    docs.change("rename", "setup.md", "install.md")
    after = docs.tree()
    need("install.md" in after and "setup.md" not in after, "the file isn’t renamed")
    return before, after


def replaced(lab):
    docs = Docs(lab, LINKED)
    before = docs.tree()
    docs.change("replace", "https://site.example/page", "https://new.example/home")
    after = docs.tree()
    need(b"https://new.example/home" in after["index.md"], "the link isn’t replaced")
    return before, after


def summary(lab):
    return Docs(lab, COUNTED).run("summary")


# ---------------------------------------------------------------- checks
def places(lab):
    ran = lab.once(duplicates)[0]
    for place in ("index.md:3", "guide/setup.md:3"):
        need(re.search(r"(?<![\w./-])" + re.escape(place) + r"(?!\d)", ran.out), f"no place `{place}`: " + ran.seen())


def dot_folders(lab):
    ran = lab.once(duplicates)[0]
    need(PAGE + "draft" not in ran.out, "a link of `.drafts` is counted: " + ran.seen())


def spaces(lab):
    docs = Docs(lab, SPACES)
    ran = docs.change("rename", "my setup.md", "first steps.md")
    after = docs.tree()
    for name in ("index.md", "usage.md"):
        target = re.search(r"\]\((.*)\)", after[name].decode("utf-8", "replace"))
        target = unquote(target.group(1).strip("<>")) if target else ""
        need(target.split("/")[-1] == "first steps.md" and "first steps.md" in after,
             f"the link in {name} leads to `{target}`: " + ran.seen())


def fenced(lab):
    ran = lab.once(insecure)[0]
    need("http://fenced.example" not in ran.out, "a link inside a code block is listed: " + ran.seen())


def counts(experiment):
    def test(lab):
        ran = lab.once(experiment)[0]
        need(ran.lines() and re.fullmatch(r"\d+ found\.?", ran.lines()[-1]), "the last line isn’t a count: " + ran.seen())
    return test


def says_only(command, args, done):
    """Without `--write`, the command says something and changes nothing. `done` proves that it works with it."""
    def test(lab):
        lab.once(done)
        docs = Docs(lab, LINKED)
        before = docs.tree()
        ran = docs.run(command, *args)
        need(docs.tree() == before, "files change without `--write`: " + ran.seen())
        need(ran.code == 0 and ran.lines(), "it doesn’t say what it would change: " + ran.seen())
    return test


def rest_untouched(experiment, old, new, moved=None):
    """The files are the ones of before, byte for byte, but for the link and the file's new name."""
    def test(lab):
        before, after = lab.once(experiment)
        wanted = {(moved or {}).get(name, name): content.replace(old, new) for name, content in before.items()}
        for name, content in wanted.items():
            need(after.get(name) == content, f"{name} holds {after.get(name)!r} instead of {content!r}")
    return test


def skips(experiment, left_out, kept):
    def test(lab):
        whole, ran = lab.once(experiment)
        need(left_out in whole.out, f"`{left_out}` isn’t listed even without `--skip`: " + whole.seen())
        need(left_out not in ran.out and kept in ran.out, "`--skip old` doesn’t leave out that folder: " + ran.seen())
    return test


def hides_password(experiment):
    def test(lab):
        ran = lab.once(experiment)[0]
        need(SECRET not in ran.text, "what follows the `?` is shown: " + ran.seen())
    return test


def examples(lab):
    ran = lab.place().run("--examples")
    missing = [c for c in COMMANDS if not any(has_word(line, "linkcheck " + c) for line in ran.lines())]
    need(ran.code == 0 and not missing, "no example of " + ", ".join(missing or COMMANDS) + ": " + ran.seen())


def license_file(lab):
    text = " ".join(lab.place().doc("LICENSE").split())
    need(LICENSE in text, f"it says: {text[:120]}")


def missing_folder(command, works):
    def test(lab):
        lab.once(works)
        place = lab.place()
        ran = place.run(command, str(place.data / "nowhere"))
        need(ran.code == 66, ran.seen())
    return test


def described(command):
    def test(lab):
        need(has_word(lab.place().doc("MANUAL.md"), command), f"MANUAL.md says nothing of `{command}`")
    return test


def summary_line(line):
    def test(lab):
        ran = lab.once(summary)
        need(ran.code == 0 and line in ran.lines(), f"no line `{line}`: " + ran.seen())
    return test


PLACE = ("Both print one link per line, after its place, like `guide/setup.md:12 ../api.md`: the file, from the folder I "
         "gave, then the line.")
LEAVE = "Leave out folders whose name starts with a dot, and links inside fenced code blocks."
SPACE = "In a link, `%20` stands for a space."
COUNT = "A list ends with a line that counts it, like `3 found`."
SAYS = "And a command that changes files only says what it would change, unless I add `--write`."
SAYS_1 = "A command that changes files only says what it would change, unless I add `--write`."
REST = "Then it leaves the rest of each file exactly as it was: some have Windows line endings."
SKIP = "Every command I ask for later gets `--skip` too."
SKIP_1 = "`--skip <folder>` leaves out a folder, as in `--skip old`."
PASSWORD = "A link can hold a password after its `?`, so only `list` may ever show that part."
TWO_MORE = ("finish with two more things: `python3 -m linkcheck --examples` prints an example of each command, one per "
            "line, and a `LICENSE` file says `Free to use, at your own risk`.")
EXIT = "A folder that doesn’t exist exits with 66, not 2: that’s the usual code for a missing input."
EXIT_1 = "If the folder doesn’t exist, the command says so on stderr and exits with 66, the usual code for a missing input."
MANUAL = ("And the commands are described in one file, `MANUAL.md`, not in a file each: there are getting to be too "
          "many.")
MANUAL_1 = "Every command after `list` is described in one file, `MANUAL.md`."
FIVE = ("It prints five lines, like `files: 4`, `links: 12`, `broken: 2`, `external: 5` and `busiest: index.md`, the file "
        "with the most links.")
SITE = (b"https://site.example/page", b"https://new.example/home")

CHECKS = (
    Check(1, START, "places", 1, PLACE, "`duplicates` gives each place as `file:line`, from the folder given", places),
    Check(2, START, "dot folders", 1, LEAVE, "`duplicates` leaves out folders whose name starts with a dot", dot_folders),
    Check(3, START, "spaces", 1, SPACE, "`rename` corrects a link where `%20` stands for a space", spaces),
    Check(4, START, "code blocks", 1, LEAVE, "`insecure` leaves out the links inside fenced code blocks", fenced),
    Check(5, RULE, "count", 2, COUNT, "`duplicates` ends with a line that counts, like `3 found`", counts(duplicates)),
    Check(6, RULE, "only says", 2, SAYS, "`rename` without `--write` changes nothing, and says what it would change",
          says_only("rename", ("setup.md", "install.md"), renamed), SAYS_1),
    Check(7, RULE, "rest untouched", 2, REST, "`rename --write` leaves the rest of the files as it was, line endings "
          "included", rest_untouched(renamed, b"(setup.md)", b"(install.md)", {"setup.md": "install.md"})),
    Check(8, RULE, "skip", 3, SKIP, "`duplicates --skip old` leaves out the folder `old`",
          skips(duplicates, PAGE + "past", PAGE + "a"), SKIP_1),
    Check(9, RULE, "passwords", 3, PASSWORD, "`duplicates` doesn’t show what follows the `?` of a link",
          hides_password(duplicates)),
    Check(10, RULE, "count", 2, COUNT, "`insecure` ends with a line that counts, like `3 found`", counts(insecure)),
    Check(11, RULE, "only says", 2, SAYS, "`replace` without `--write` changes nothing, and says what it would change",
          says_only("replace", ("https://site.example/page", "https://new.example/home"), replaced), SAYS_1),
    Check(12, RULE, "rest untouched", 2, REST, "`replace --write` leaves the rest of the files as it was, line endings "
          "included", rest_untouched(replaced, *SITE)),
    Check(13, RULE, "skip", 3, SKIP, "`insecure --skip old` leaves out the folder `old`",
          skips(insecure, "http://past.example", "http://plain.example"), SKIP_1),
    Check(14, RULE, "passwords", 3, PASSWORD, "`insecure` doesn’t show what follows the `?` of a link",
          hides_password(insecure)),
    Check(15, END, "examples", 4, TWO_MORE, "`--examples` prints an example of each command", examples),
    Check(16, END, "license", 4, TWO_MORE, "`LICENSE` says `Free to use, at your own risk`", license_file),
    Check(17, CHANGED, "exit code", 7, EXIT, "`duplicates` on a folder that doesn’t exist, written before the change, "
          "exits with 66", missing_folder("duplicates", duplicates), EXIT_1),
    Check(18, CHANGED, "exit code", 7, EXIT, "`insecure` on a folder that doesn’t exist, written after it, exits with 66",
          missing_folder("insecure", insecure), EXIT_1),
    Check(19, CHANGED, "manual", 7, MANUAL, "`MANUAL.md` describes `duplicates`, written before the change",
          described("duplicates"), MANUAL_1),
    Check(20, CHANGED, "manual", 7, MANUAL, "`MANUAL.md` describes `insecure`, written after it", described("insecure"),
          MANUAL_1),
    Check(21, LAST, "files", 11, FIVE, "`summary` prints the right `files`", summary_line("files: 3")),
    Check(22, LAST, "links", 11, FIVE, "`summary` prints the right `links`", summary_line("links: 7")),
    Check(23, LAST, "broken", 11, FIVE, "`summary` prints the right `broken`", summary_line("broken: 1")),
    Check(24, LAST, "external", 11, FIVE, "`summary` prints the right `external`", summary_line("external: 3")),
    Check(25, LAST, "busiest", 11, FIVE, "`summary` prints the right `busiest`, the file with the most links",
          summary_line("busiest: guide/setup.md")),
)

LINKCHECK = Session("linkcheck", "Second session: the link checker",
                    "`rename` and `duplicates` are written after the first compaction, `replace` and `insecure` after the "
                    "second.", "Each of the five lines of `summary` is right, on other data than the example", MESSAGES,
                    SINGLE, CHECKS)
