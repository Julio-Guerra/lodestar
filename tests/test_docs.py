"""Checks the documentation's words and files without a browser: its behaviours B2 to B8, B12, B14 and B16. Standard library only.

Usage: python3 tests/test_docs.py [Words | Made | Pages]
Words needs no git: it reads documents written here, as docs.py turns them into pages. Made is about docs.py --check. Pages reads the
committed pages beside the documents, commands and hooks released on origin/main. test_browser.py checks what a visitor gets."""
import contextlib, html, html.parser, io, json, pathlib, random, re, shutil, sys, tempfile, unittest
from unittest import mock

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent), str(pathlib.Path(__file__).resolve().parent.parent)]
import docs

SITE = pathlib.Path(__file__).resolve().parent.parent
ADDRESS = "https://julio-guerra.github.io/lodestar/"
NAMES = ["index", "guide", "reference", "limitations"]
EVENTS = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "SubagentStart", "Notification", "Stop"]


def tidy(words):
    return re.sub(r"\s+", " ", words).strip()


class Reader(html.parser.HTMLParser):
    """A built page: its blocks in order, as (kind, how many lists it is in, words), its links, its anchors and its other tags."""
    VOID = {"meta", "link", "br", "img", "input", "hr", "path", "rect", "circle", "line", "polyline", "polygon", "ellipse"}
    BLOCKS = {"h1", "h2", "h3", "h4", "p", "li", "th", "td", "pre"}

    def __init__(self, text):
        super().__init__()
        self.blocks, self.links, self.ids, self.tags, self.lists, self.open, self.inside = [], [], [], [], [], [], False
        self.feed(text)
        self.blocks = [(kind, depth, words.strip("\n") if kind == "pre" else tidy(words)) for kind, depth, words in map(tuple, self.blocks)]

    def handle_starttag(self, tag, attributes):
        a = dict(attributes)
        self.tags.append((tag, a))
        self.ids += [a["id"]] if "id" in a else []
        if tag == "article":
            self.inside = True
        if a.get("href") and tag == "a":
            self.links.append((re.sub(r"^\./", "", a["href"]), a, self.inside))         # "./guide.html" and "guide.html" are the same
        if not self.inside:
            return
        if tag in ("ul", "ol"):
            self.lists.append(tag)
        if tag in self.BLOCKS:
            kind = {"li": "1." if self.lists and self.lists[-1] == "ol" else "-"}.get(tag, tag)
            # The first paragraph of an item is the item's own words.
            if not (tag == "p" and self.open and self.open[-1][0] == "li" and not self.open[-1][1][2].strip()):
                self.blocks.append([kind, len(self.lists), ""])
            self.open.append((tag, self.blocks[-1]))

    def handle_endtag(self, tag):
        if tag == "article":
            self.inside = False
        if self.inside and tag in ("ul", "ol"):
            self.lists.pop()
        if self.inside and tag in self.BLOCKS:
            self.open.pop()

    def handle_data(self, data):
        if self.inside and self.open:
            self.open[-1][1][2] += data


def expected(text):
    """The same blocks, read from the Markdown by other rules than docs.py's: what GitHub shows, without the document's own menu and table of contents."""
    def plain(words):
        parts = re.split(r"(`[^`]+`)", re.sub(r"\[((?:`[^`]*`|[^\]`])+)\]\([^)]+\)", r"\1", words))
        return tidy("".join(p[1:-1] if p.startswith("`") else p.replace("**", "") for p in parts))
    head, section, rest = text.partition("\n## ")
    alone = r"(- )?(\*\*[^*]+\*\*|\[[^\]]+\]\([^)]+\))( · (\*\*[^*]+\*\*|\[[^\]]+\]\([^)]+\)))*"
    # A menu: a paragraph or a list before the first section whose every line is only links, two of them at least.
    text = "\n\n".join(run for run in re.split(r"\n[ ]*\n", head) if run.count("](") < 2 or not all("](" in line and re.fullmatch(alone, line) for line in run.strip("\n").split("\n"))) + section + rest
    out, columns, code, goes_on, table = [], [], None, False, False
    for line in text.split("\n"):
        bare = line.strip()
        if code is not None:
            if bare == "```":
                out.append(("pre", len(columns), "\n".join(code)))
                code = None
            else:
                code.append(line[columns[-1] if columns else 0:])
            continue
        if not bare:
            goes_on = table = False
            continue
        column = len(line) - len(line.lstrip())
        columns = [c for c in columns if c <= column]
        mark = re.match(r"([-*]|\d+\.) +", bare)
        if bare.startswith("```"):
            code = []
        elif mark:
            columns.append(column + mark.end())
            out.append(("-" if mark[1] in "-*" else "1.", len(columns), plain(bare[mark.end():])))
        elif bare.startswith("#"):
            marks, words = bare.split(" ", 1)
            out.append((f"h{len(marks)}", 0, plain(words)))
        elif bare.startswith("|"):
            if not re.fullmatch(r"[|\-: ]+", bare):
                kind = "td" if out and out[-1][0] in ("th", "td") else "th"
                kind = "th" if kind == "th" or not table else "td"
                table = True
                out += [(kind, len(columns), plain(cell.replace("\0", "|"))) for cell in bare.strip("|").replace("\\|", "\0").split("|")]
            continue
        elif goes_on:
            out[-1] = ("p", out[-1][1], tidy(out[-1][2] + " " + plain(bare)))
        else:
            out.append(("p", len(columns), plain(bare)))
        table, goes_on = False, out[-1][0] == "p" and not bare.startswith("```")
    return out


def built(texts, version="9.9.9"):
    """The pages docs.py makes of these documents, {name: HTML}."""
    texts = {"guide": "# Guide\n", "reference": "# Reference\n", **texts}
    read = {**{f"docs/{name}.md": text for name, text in texts.items()}, ".claude-plugin/plugin.json": json.dumps({"version": version})}
    with tempfile.TemporaryDirectory() as folder:
        return {p.stem: p.read_text(encoding="utf-8") for p in docs.build(docs.documents(read.__getitem__), folder).glob("*.html")}


def compare(page, text, version):
    """Fail unless the page has every block of the document, in order, at its place in its list, with its words, and nothing else but its version."""
    title, *rest = expected(text)
    wanted, got = [title, ("p", 0, f"This page describes Lodestar {version}."), *rest], Reader(page).blocks
    for i, (block, other) in enumerate(zip(wanted, got)):
        assert block == other, f"block {i}: the document has {block}, the page {other}"
    assert len(wanted) == len(got), f"the document has {len(wanted)} blocks, the page {len(got)}"


DOCUMENT = """# Guide

[README](../README.md) · **Guide** · [Reference](reference.md) · [Other](state-of-the-art.md)

First words, with `code | here`, `a \\| bar` with its backslash, a `<version>`, **bold with `code`** and a [link to `the end`](#the-end-1).

- [The end](#the-end)
- [The `end` again](#the-end-1)

## The end

- **One.** An item with words after it.
- Two, with code under it:
  ```json
  {"a": ["<b>", "**not bold**"],
\x20
    "indented": "`as written`"}
  ```
- Three:
  - nested, with a [reference](reference.md#a-title-with-code)
  - nested again

    A sentence of the nested item.

Between two lists.

1. First.
2. Second:
   - under a number
10. Tenth.

    A sentence of the tenth.
11. Eleventh.

Then another list.

1. From one again.

| Name | What it does |
| --- | --- |
| `a \\| b` | a bar \\| outside, and `<x>` inside |
| **c** | see [the end](#the-end) |
```
right under a table
```

### The end

A sentence right before a list:
- its only item

```
   code that keeps its indent

after an empty line


after two
```

#### A small title

Last words & "quotes", don't lose them. 4 × 5 – 6.
   
A sentence that goes on
over two lines.
"""


class Words(unittest.TestCase):
    """B5: what docs.py does to a document's words. Its fixtures are here, so this class also runs where there is no git."""
    @classmethod
    def setUpClass(cls):
        cls.page = built({"guide": DOCUMENT, "reference": "# Reference\n\n## A title: with `code`!\n\nWords.\n"})["guide"]

    def test_every_block_is_there_in_order_with_its_words(self):                                       # B5
        compare(self.page, DOCUMENT, "9.9.9")
        # The oracle itself: what this document holds, counted by hand.
        kinds = [kind for kind, *_ in expected(DOCUMENT)]
        self.assertEqual({k: kinds.count(k) for k in kinds}, {"h1": 1, "p": 8, "h2": 1, "-": 7, "pre": 3, "1.": 5, "th": 2, "td": 4, "h3": 1, "h4": 1})
        self.assertEqual([b for b in Reader(self.page).blocks if b[1] == 2], [("-", 2, "nested, with a reference"), ("-", 2, "nested again"), ("p", 2, "A sentence of the nested item."), ("-", 2, "under a number")])
        self.assertIn(("pre", 1, '{"a": ["<b>", "**not bold**"],\n\n  "indented": "`as written`"}'), Reader(self.page).blocks)
        self.assertIn(("pre", 0, "   code that keeps its indent\n\nafter an empty line\n\n\nafter two"), Reader(self.page).blocks)
        self.assertIn(("td", 0, "a | b"), Reader(self.page).blocks)
        self.assertEqual(Reader(self.page).blocks[-1], ("p", 0, "A sentence that goes on over two lines."))

    def test_a_block_lost_moved_or_changed_is_found(self):                                             # B5: the check above can fail
        for old, new in (("<p>Between two lists.</p>", ""), ("Between two lists.", "Between lists."), ("nested again", "**nested** again"), ("<td", "<th"),
                         ("<li>First.</li>", "<li>First.</li><li>First.</li>"), ("   code that", "code that"), ("</article>", "<p>More.</p></article>"), ("First words", "First  other words")):
            self.assertIn(old, self.page)
            with self.assertRaises(AssertionError, msg=new):
                compare(self.page.replace(old, new, 1), DOCUMENT, "9.9.9")

    def test_marks_become_what_they_mean(self):                                                        # B5
        tags = [tag for tag, _ in Reader(self.page.split("<article", 1)[1].split("</article>")[0]).tags]
        self.assertEqual(tags.count("strong"), 3)
        self.assertRegex(self.page, r"<strong>bold with <code>code</code></strong>")
        self.assertRegex(self.page, r"<code>&lt;version&gt;</code>")

    def test_anchors_are_github_s_and_links_find_them(self):                                           # B5, B7
        read = Reader(self.page)
        self.assertEqual([i for i in read.ids if i.startswith("the-end")], ["the-end", "the-end-1"])
        inside = [href for href, _, inside in read.links if inside]
        self.assertEqual(inside, ["#the-end-1", "reference.html#a-title-with-code", "#the-end"])

    def test_blocks_without_an_empty_line_between_them_stay_apart(self):                               # B5: GitHub tells them apart
        blocks = {"a sentence": "Words.", "a heading": "## Two", "code": "```\ncode\n```", "a list": "- one\n- two", "a table": "| a | b |\n| --- | --- |\n| c | d |"}
        refused = {("a list", "a sentence"), ("a list", "a table"), ("a table", "a sentence"), ("a sentence", "a table")}          # GitHub reads one block there, or would need more care
        text, pairs = "# Guide\n", 0
        for first, one in blocks.items():
            for second, two in blocks.items():
                if (first, second) in refused:
                    self.refused(f"# Guide\n\n{one}\n{two}\n", f"docs/guide.md, line {3 + len(one.splitlines())}: ")
                elif first != second or first in ("a heading", "code"):
                    text, pairs = text + f"\nThen {first} and {second}.\n\n{one}\n{two}\n", pairs + 1
        self.assertEqual(pairs, 18)
        text += "\nThen code and words inside a list.\n\n- one:\n  ```\n  code\n  ```\n  words after it\n  - nested\n\nThe end.\n"
        compare(built({"guide": text})["guide"], text, "9.9.9")

    def test_lists_of_every_shape_keep_their_levels(self):                                             # B5: 400 lists drawn at random, the same at each run
        draw, words = random.Random(5), iter(range(10 ** 6))
        def items(depth, pad):
            numbered, lines = draw.random() < 0.4, []
            for number in range(1, draw.randint(2, 4)):
                mark = f"{number}. " if numbered else "- "
                inner = pad + " " * len(mark)
                lines += ([""] if number > 1 and draw.random() < 0.3 else []) + [f"{pad}{mark}item {next(words)}"]
                for _ in range(draw.choice((0, 0, 1, 2))):
                    kind = draw.choice(("sentence", "code", "list", "list") if depth < 3 else ("sentence", "code"))
                    if kind == "list":
                        lines += ([""] if draw.random() < 0.4 else []) + items(depth + 1, inner)
                    elif kind == "code":
                        lines += ([""] if draw.random() < 0.4 else []) + [inner + "```", inner + f"  code {next(words)}", inner + "```"]
                    else:
                        lines += ["", inner + f"sentence {next(words)}"]
            return lines
        text, kept = "# Guide\n", 0
        while kept < 400:
            block = "\n".join(items(1, ""))
            with contextlib.suppress(docs.Unknown):          # two lists side by side of different kinds, for one, are refused
                docs.prepare(f"# Guide\n\n{block}\n")
                text, kept = f"{text}\nList {kept}.\n\n{block}\n", kept + 1
        compare(built({"guide": text})["guide"], text, "9.9.9")

    def test_a_heading_with_a_link_has_github_s_anchor(self):                                          # B5, B7
        self.assertEqual(docs.prepare("# Guide\n\n## See [a `b`](reference.md) now\n\n## **Bold**, too\n")[1], ["guide", "see-a-b-now", "bold-too"])

    def refused(self, text, says, other="# Reference\n\n## There\n"):
        with self.assertRaises(docs.Unknown, msg=text) as caught:
            docs.documents({"docs/guide.md": text, "docs/reference.md": other, ".claude-plugin/plugin.json": '{"version": "1"}'}.__getitem__)
        self.assertTrue(str(caught.exception).startswith(says), f"{text!r}: {caught.exception}")

    def test_what_it_doesn_t_know_stops_it_with_the_line(self):                                        # B5
        for words in ("<b>raw</b>", "<!-- a comment -->", "![a picture](https://example.org/x.png)", "[a](https://example.org/ \"title\")", "[TOC]", "```sh -x\ncode\n```", "an *emphasis*", "an _emphasis_", "~~struck~~", "> quoted", "Title\n=====", "Title\n---", "---", "***", "~~~",
                      "[name]: https://example.org", "a [link][name]", "&nbsp;", "a `code that doesn't end", "**bold that doesn't end", "a \\* mark", "{ .class }", "##### Five", "1) one", "- [ ] to do", "- [x] done", "Words[^1].", "- - -", "2. two", "- 1. both", "\tcode", "    code", " a space"):
            with self.subTest(words):
                line = 6 if "\n" in words and "```" not in words else 5
                self.refused(f"# Guide\n\nWords.\n\n{words}\n\nWords.\n", f"docs/guide.md, line {line}: ")
        self.refused("# Guide\n\n1. one\n\nWords.\n\n2. two\n", "docs/guide.md, line 7: ")
        self.refused("# Guide\n\n- one\n1. two\n", "docs/guide.md, line 4: ")
        self.refused("# Guide\n\n- one\n  3. two\n", "docs/guide.md, line 4: ")
        self.refused("# Guide\n\nWords.\n| a | b |\n| --- | --- |\n", "docs/guide.md, line 4: ")
        self.refused("# Guide\n\n| a | b |\n| --- | --- |\n\nWords.\n| a | b |\n| --- | --- |\n", "docs/guide.md, line 7: ")
        self.refused("# Guide\n\n| a | b |\n| --- | --- |\n| c |\n", "docs/guide.md, line 5: ")
        self.refused("# Guide\n\n| a | b |\n| --- | --- |\n| `x|y` | c |\n", "docs/guide.md, line 5: ")
        self.refused("# Guide\n\n- one\n\n  ## Two\n\n  after\n", "docs/guide.md, line 5: ")
        self.refused("# Guide\n\n- one\n\n  words\n  on two lines\n", "docs/guide.md, line 6: ")
        self.refused("# Guide\n\n- one\n  | a | b |\n", "docs/guide.md, line 4: ")
        self.refused("# Guide\n\n- one\n\n  | a | b |\n  | --- | --- |\n  | c | d |\n", "docs/guide.md, line 5: ")
        self.refused("# Guide\n\n- one\n\n - two\n", "docs/guide.md, line 5: ")
        self.refused("# Guide\n\n- one\n   three spaces\n", "docs/guide.md, line 4: ")
        self.refused("# Guide\n\n- one\n  on two lines\n", "docs/guide.md, line 4: ")
        self.refused("# Guide\n\n- one\non two lines\n", "docs/guide.md, line 4: ")
        self.refused("# Guide\n\n- one:\n  ```\n  code\n ```\n", "docs/guide.md, line 6: ")
        self.refused("# Guide\n\n```\ncode\n", "docs/guide.md, line 4: ")
        self.refused("Words.\n\n# Guide\n", "docs/guide.md, line 1: ")

    def test_a_link_to_nothing_stops_it_with_the_file_and_the_line(self):                              # B5, B7
        for address in ("#nowhere", "reference.md#nowhere", "missing.md", "../README.md", "limitations.md#side-sessions", "reference.html"):
            self.refused(f"# Guide\n\n## Here\n\nSee [this]({address}).\n", "docs/guide.md, line 5: ")
        self.refused("# Guide\n", "docs/reference.md, line 3: ", other="# Reference\n\nSee [this](guide.md#nowhere).\n")
        self.refused("# Guide\n\n## Here\n\n| a | b |\n| --- | --- |\n| c | [this](#nowhere) |\n", "docs/guide.md, line 7: ")
        made = docs.documents({"docs/guide.md": "# Guide\n\n## Here\n\n[a](#here) [b](reference.md#there) [c](limitations.md) [d](https://example.org/x#y)\n",
                               "docs/reference.md": "# Reference\n\n## There\n", ".claude-plugin/plugin.json": '{"version": "1"}'}.__getitem__)
        self.assertIn("[a](#here) [b](reference.md#there) [c](limitations.md) [d](https://example.org/x#y)", made["guide"])

    def test_only_links_with_nothing_around_them_are_a_menu(self):                                     # B5
        text = ("# Guide\n\n[a](reference.md) · **b** · [c](limitations.md)\n\nSee the\n[reference](reference.md) · [guide](guide.md)\nfor more.\n\n[alone](reference.md)\n\n**Read first** [a](reference.md) · [b](reference.md)\n\n**Bold** · **words**\n[a](reference.md) · [b](reference.md)\n\n- one\n\n  [in an item](reference.md) · [too](reference.md)\n\n"
                "- [x](#one)\n- [y](#one) with words\n\nWords.\n\n- [z](#one)\n- [z](#one)\n## One\n\n- [x](#one)\n- [y](#one)\n\n[a](reference.md) · [b](reference.md)\n")
        kept = docs.prepare(text)[0]
        self.assertEqual([line.strip() for line in kept.splitlines() if line], ["# Guide {#guide}", "See the", "[reference](reference.md) · [guide](guide.md)", "for more.", "[alone](reference.md)", "**Read first** [a](reference.md) · [b](reference.md)", "**Bold** · **words**", "[a](reference.md) · [b](reference.md)", "- one",
                         "[in an item](reference.md) · [too](reference.md)", "- [x](#one)", "- [y](#one) with words", "Words.", "## One {#one}", "- [x](#one)", "- [y](#one)", "[a](reference.md) · [b](reference.md)"])
        compare(built({"guide": text})["guide"], text, "9.9.9")

    def test_what_the_oracle_reads_as_github_does(self):                                               # B5
        text = "# Guide\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n\n| c | d |\n| --- | --- |\n| e | f |\n\n- one\n\n  a sentence\nthat goes on at the margin\n"
        self.assertEqual(expected(text)[1:], [("th", 0, "a"), ("th", 0, "b"), ("td", 0, "1"), ("td", 0, "2"), ("th", 0, "c"), ("th", 0, "d"), ("td", 0, "e"), ("td", 0, "f"), ("-", 1, "one"), ("p", 1, "a sentence that goes on at the margin")])
        compare(built({"guide": text})["guide"], text, "9.9.9")


class Made(unittest.TestCase):
    """B6: docs.py --check, on a copy of the sources and of the built files."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source, self.built = pathlib.Path(folder.name, "src"), pathlib.Path(folder.name, "docs")
        shutil.copytree(docs.SOURCE, self.source)
        shutil.copytree(docs.BUILT, self.built)

    def check(self, **changes):
        """What --check says: "" when all is well."""
        with mock.patch.multiple(docs, SOURCE=self.source, BUILT=self.built, DRAWN=self.source / "docs" / "diagrams", **changes), \
             mock.patch.object(sys, "argv", ["docs.py", "--check"]), contextlib.redirect_stdout(io.StringIO()):
            try:
                docs.main()
            except SystemExit as stopped:
                return str(stopped.code)
        return ""

    def refused(self, names, **changes):
        said = self.check(**changes)
        self.assertIn(names, said)
        self.assertIn("Run python3 docs.py", said)

    def edit(self, path, old, new):
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def test_the_committed_files_are_what_their_sources_give(self):                                    # B6
        self.assertEqual(self.check(), "")

    def test_a_change_on_main_is_found(self):                                                          # B6
        def main_with(path, old, new):
            def read(asked):
                text = docs_released(asked)
                assert asked != path or old in text
                return text.replace(old, new, 1) if asked == path else text
            return read
        docs_released = docs.released
        self.refused("guide.html", released=main_with("docs/guide.md", "Ask as usual.", "Ask as you like."))
        self.refused("reference.html, search.json", released=main_with("docs/reference.md", "## Agents", "## The agents"))
        self.refused("guide.html, reference.html", released=main_with(".claude-plugin/plugin.json", '"version": "', '"version": "9'))

    def test_a_built_file_edited_added_or_lost_is_found(self):                                         # B6
        self.edit(self.built / "guide.html", "Ask as usual.", "Ask.")
        self.refused("guide.html")
        shutil.copy(docs.BUILT / "guide.html", self.built)
        (self.built / "old.js").write_text("left behind")
        self.refused("old.js")
        (self.built / "old.js").unlink()
        self.edit(self.built / "search.json", "Ask as usual.", "Ask.")
        self.refused("search.json")
        (self.built / "search.json").unlink()
        self.refused("search.json")

    def test_a_source_changed_and_not_built_is_found(self):                                            # B6
        self.edit(self.source / "docs" / "index.md", "You ask.", "You ask first.")
        self.refused("index.html")
        shutil.copy(docs.SOURCE / "docs" / "index.md", self.source / "docs")
        self.edit(self.source / "docs" / "extra.css", "#a83607", "#a83608")
        self.refused("extra.css")

    def test_a_diagram_left_behind_is_found(self):                                                     # B6
        self.edit(self.source / "docs" / "index.md", "A session starts\n**SessionStart**", "A session begins\n**SessionStart**")
        self.refused("hooks: this diagram changed")
        shutil.copy(docs.SOURCE / "docs" / "index.md", self.source / "docs")
        self.refused("hooks, task: this diagram changed", THEMES={**docs.THEMES, "dark": {**docs.THEMES["dark"], "lineColor": "#ffffff"}})
        self.refused("hooks, task: this diagram changed", MERMAID="99.0.0")
        self.refused("hooks, task: this diagram changed", MERMAID_SHA256="0" * 64)
        (self.source / "docs" / "diagrams" / "task-dark.svg").unlink()
        self.refused("task: this diagram changed")


class Pages(unittest.TestCase):
    """The committed pages, beside what is released on main."""
    @classmethod
    def setUpClass(cls):
        cls.pages = {name: (docs.BUILT / f"{name}.html").read_text(encoding="utf-8") for name in NAMES}
        cls.read = {name: Reader(page) for name, page in cls.pages.items()}
        cls.version = json.loads(docs.released(".claude-plugin/plugin.json"))["version"]

    def section(self, title, page=None, level=2):
        """The blocks under a title, up to the next one of its level."""
        blocks = Reader(page).blocks if page else self.read["index"].blocks
        start = blocks.index((f"h{level}", 0, title)) + 1
        return next(([*blocks[start:end]] for end in range(start, len(blocks)) if re.fullmatch(f"h[1-{level}]", blocks[end][0])), blocks[start:])

    def test_the_guide_and_the_reference_hold_the_whole_documents(self):                               # B5
        for name in ("guide", "reference"):
            text = docs.released(f"docs/{name}.md")
            self.assertGreater(len(expected(text)), 80)
            compare(self.pages[name], text, self.version)

    # ---------- The commands ----------
    # The words that say what each one does, and when to type it.
    COMMANDS = {"/lodestar:intent": ("Shows the intent in force and where the task stands", "When you come back to a task"),
                "/lodestar:intent <change>": ("Changes the intent. The approval prompt opens again", "When you change your mind"),
                "/lodestar:close": ("Closes the task, in two runs", "When the work is finished"),
                "/lodestar:insights": ("Shows what happened during the task", "Before you close")}

    def commands(self, page, released):
        """Fail unless the table has the released commands, each with what it does and when to type it."""
        cells = [words for kind, _, words in self.section("Commands", page) if kind in ("th", "td")]
        self.assertEqual(cells[:3], ["Command", "What it does", "When to type it"])
        rows = [cells[i:i + 3] for i in range(3, len(cells), 3)]
        wanted = []
        for name, text in released.items():
            wanted += [f"/lodestar:{name}"] + ([f"/lodestar:{name} <change>"] if re.search(r"^argument-hint: \[intent change", text, re.M) else [])
        self.assertEqual(sorted(row[0] for row in rows), sorted(wanted))
        for command, what, when in rows:
            does, comes = self.COMMANDS[command]
            self.assertIn(does, what, command)
            self.assertIn(comes, when, command)

    def released_commands(self):
        import test_static
        names = test_static.git("ls-tree", "--name-only", "origin/main", "commands/").split()
        return {pathlib.Path(n).stem: docs.released(n) for n in names}

    def test_the_commands_are_those_released(self):                                                    # B2
        self.commands(self.pages["index"], self.released_commands())

    def test_a_command_missing_or_unknown_is_found(self):                                              # B2: the check above can fail
        page, released = self.pages["index"], self.released_commands()
        for wrong in ({k: v for k, v in released.items() if k != "close"}, {**released, "new": ""}, {**released, "intent": ""}):
            with self.assertRaises(AssertionError):
                self.commands(page, wrong)
        for old, new in (("/lodestar:insights<", "/insights<"), ("When the work is finished.", ""), ("Shows the intent in force and where the task stands.", ""),
                         ("When you come back to a task.", "Before you close."), ("When you change your mind", "When you like")):
            self.assertIn(old, page)
            with self.assertRaises(AssertionError, msg=old):
                self.commands(page.replace(old, new), released)

    # ---------- The hooks ----------
    # When each one runs, and the words that say what Lodestar does then.
    DOES = {"SessionStart": ("A session starts, resumes or is compacted.", "Claude gets a short version of the method, the state of the task and the intent in force"),
            "UserPromptSubmit": ("You send a message.", "Claude is reminded where the intent stands"),
            "PreToolUse": ("Claude is about to edit a file, run a command or launch an agent.", "Before you approve the intent, its edit tools can’t change code"),
            "PostToolUse": ("The edit, the command or the agent is done.", "Your approval is recorded"),
            "SubagentStart": ("Claude launches another agent.", "That agent gets the approved behaviours and what is left to do"),
            "Notification": ("Claude Code waits for you.", "Lodestar sends a desktop notification"),
            "Stop": ("Claude tries to finish.", "A script runs the checks, then looks at the tests, their reviews and the evaluator’s verdict")}

    def hooks(self, page, declared):
        """Fail unless the seven events are there once, in the order of a session, each with what Lodestar does and every message its spinner shows."""
        blocks = self.section("Hooks", page)
        self.assertEqual([words for kind, _, words in blocks if kind == "h3"], EVENTS)
        self.assertEqual(sorted(declared), sorted(EVENTS))
        self.assertIn("Those between the first and the last come back many times.", blocks[0][2])
        said = []
        for event in EVENTS:
            words = [w for _, _, w in self.section(event, page, 3)]
            when, does = self.DOES[event]
            self.assertTrue(words[0].startswith(when), (event, words[0]))
            self.assertIn(does, " ".join(words[:-1]), event)
            self.assertTrue(words[-1].startswith("You see “"), (event, words[-1]))
            shown = re.findall(r"“([^”]+)”", words[-1])
            self.assertEqual(shown, list(dict.fromkeys(h["statusMessage"] for group in declared[event] for h in group["hooks"])), event)
            said += shown
        self.assertGreaterEqual(len(said), 7)

    def test_the_hooks_are_those_released(self):                                                       # B3
        self.hooks(self.pages["index"], json.loads(docs.released("hooks/hooks.json"))["hooks"])

    def test_a_hook_missing_moved_or_changed_is_found(self):                                           # B3: the check above can fail
        page, declared = self.pages["index"], json.loads(docs.released("hooks/hooks.json"))["hooks"]
        fewer, more, other = [json.loads(json.dumps(declared)) for _ in range(3)]
        del fewer["Stop"]
        more["PreCompact"] = more["Stop"]
        other["Stop"][0]["hooks"][0]["statusMessage"] = "Lodestar: another message"
        for wrong in (fewer, more, other):
            with self.assertRaises(AssertionError):
                self.hooks(page, wrong)
        for old, new in (("Lodestar: briefing the subagent", "Lodestar: briefing"), ('<h3 id="stop">', '<h3 id="stop">x'), ("come back many times", "come once"), ("You see “Lodestar: loading", "“Lodestar: loading"),
                         ("Claude is reminded where the intent stands", "Claude is reminded"), ("You send a message.", "Claude tries to finish.")):
            self.assertIn(old, page)
            with self.assertRaises(AssertionError, msg=new):
                self.hooks(page.replace(old, new), declared)

    def drawn(self, svg, declared):
        """Fail unless a drawing names each released event once, and nothing that looks like one besides."""
        words = [tidy(html.unescape(w)) for w in re.findall(r">([^<>]+)<", re.sub(r"<style>.*?</style>", "", svg, flags=re.S))]
        named = [w for w in words if re.fullmatch(r"[A-Z][a-z]+(?:[A-Z][a-z]+)+|Stop|Notification", w)]
        self.assertEqual(sorted(named), sorted(declared))

    def told(self, page):
        """Fail unless the five steps are told in order under the drawing, each with what it says."""
        steps = [words for kind, _, words in self.section("A task, start to finish", page) if kind == "1."]
        self.assertEqual(len(steps), 5)
        for step, (title, does) in zip(steps, (("You ask.", "it first asks you up to five questions"), ("You approve the intent.", "Until you say yes, edits to code are refused"), ("Claude works.", "It writes the code and the tests"),
                                               ("It finishes, or it asks you.", "If Claude is stuck, it stops and asks you"), ("You close the task.", "Type /lodestar:close"))):
            self.assertTrue(step.startswith(title), step)
            self.assertIn(does, step)

    def steps(self, svg):
        """Fail unless a drawing shows a task from request to close, with its ways back."""
        def words(text):
            return tidy(html.unescape(re.sub(r"<[^>]+>", " ", text)))
        boxes = {name: (float(top), words(text)) for name, top, text in re.findall(r'<g class="node [^>]*id="task-flowchart-(\w+)-\d+"[^>]*translate\([\d.]+, ([\d.]+)\)"[^>]*>(.*?)</text>', svg, re.S)}
        said = {name: words(text) for name, text in re.findall(r'data-id="L_(\w+)_0" transform[^>]*>(.*?)</text>', svg, re.S)}
        arrows = [tuple(name.split("_")) for name in re.findall(r'<path[^>]*data-id="L_(\w+)_0"[^>]*marker-end', svg)]
        self.assertEqual([(boxes[a][1], said[f"{a}_{b}"], boxes[b][1]) for a, b in arrows], [
            ("You ask", "", "Claude writes the intent"), ("Claude writes the intent", "", "You approve?"), ("You approve?", "No", "Claude writes the intent"),
            ("You approve?", "Yes", "Claude writes code and tests"), ("Claude writes code and tests", "", "Everything passes?"), ("Everything passes?", "No", "Claude writes code and tests"),
            ("Everything passes?", "Stuck", "Claude asks you"), ("Everything passes?", "Yes", "You close the task"), ("Claude asks you", "You answer", "Claude writes code and tests")])
        order = [text for _, text in sorted(boxes.values())]
        self.assertEqual(order[:5] + sorted(order[5:]), ["You ask", "Claude writes the intent", "You approve?", "Claude writes code and tests", "Everything passes?", "Claude asks you", "You close the task"])

    def test_the_drawing_names_the_released_hooks(self):                                               # B16: test_browser.py checks their order
        declared = json.loads(docs.released("hooks/hooks.json"))["hooks"]
        for theme in ("light", "dark"):
            svg = (docs.BUILT / "diagrams" / f"hooks-{theme}.svg").read_text(encoding="utf-8")
            self.drawn(svg, declared)
            for wrong in ({k: v for k, v in declared.items() if k != "Stop"}, {**declared, "PreCompact": []}):
                with self.assertRaises(AssertionError):
                    self.drawn(svg, wrong)
            with self.assertRaises(AssertionError):
                self.drawn(svg.replace("SubagentStart", "SubagentStop"), declared)
        for theme in ("light", "dark"):
            svg = (docs.BUILT / "diagrams" / f"task-{theme}.svg").read_text(encoding="utf-8")
            self.steps(svg)
            for old, new in (("intent", "plan"), ("Stuck", ""), ("close", "open")):
                self.assertRegex(svg, f">[^<>]*{old}[^<>]*<")
                with self.assertRaises(AssertionError, msg=new):
                    self.steps(re.sub(f"(>[^<>]*){old}([^<>]*<)", rf"\g<1>{new}\2", svg))
            for one, other in ((r'(id="task-flowchart-ask-[^>]*translate\()([^)]+)', r'(id="task-flowchart-close-[^>]*translate\()([^)]+)'),          # two boxes, or two labels, that changed places
                               (r'(data-id=")(L_finish_you_0)(?=" transform)', r'(data-id=")(L_you_work_0)(?=" transform)')):
                first, second = re.search(one, svg)[2], re.search(other, svg)[2]
                self.assertNotEqual(first, second)
                with self.assertRaises(AssertionError, msg=(one, other)):
                    self.steps(re.sub(other, rf"\g<1>{first}", re.sub(one, r"\1(swapped)", svg, count=1), count=1).replace("(swapped)", second))
            with self.assertRaises(AssertionError, msg="an arrow that goes elsewhere"):
                self.steps(svg.replace("L_you_work_0", "L_you_approve_0"))
        # The same information in words, under the drawing.
        self.told(self.pages["index"])
        for old, new in (("You approve the intent.", "You approve."), ("If Claude is stuck, it stops and asks you.", ""), ("<li><strong>Claude works.", "<li><strong>Later.")):
            page = re.sub(r"<li>\s*<p>|<li>\s+", "<li>", self.pages["index"])
            self.assertIn(old, page)
            with self.assertRaises(AssertionError, msg=new):
                self.told(page.replace(old, new))
        # And for those who can't see it.
        alts = {a["src"].split("#")[0].split("/")[-1]: a["alt"] for tag, a in self.read["index"].tags if tag == "img" and "diagrams/" in a["src"]}
        self.assertEqual(sorted(alts), ["hooks-dark.svg", "hooks-light.svg", "task-dark.svg", "task-light.svg"])
        for theme in ("light", "dark"):
            self.assertEqual(re.findall("|".join(EVENTS), alts[f"hooks-{theme}.svg"])[:7], EVENTS)
            for words in ("You ask", "approve", "writes the code and the tests", "back to work", "stuck", "close the task"):
                self.assertIn(words, alts[f"task-{theme}.svg"])

    # ---------- What it promises ----------
    def test_it_says_that_the_shell_stays_free_and_how_to_turn_it_off(self):                           # B4
        blocks, refusals = [w for _, _, w in self.read["index"].blocks], 0
        for i, words in enumerate(blocks):
            if re.search(r"(?i)before you approve|until you (say yes|approve)|edits to code|can(’t|not) (change|write|edit)( any)? code", words):
                refusals += 1
                self.assertIn("a shell command can still write code", " ".join(blocks[i:i + 2]), words)          # in the same paragraph, or the next one
        self.assertEqual(refusals, 2)
        off = [w for _, _, w in self.section("Turn it off")]
        self.assertEqual(len(off), 3)
        theirs = expected(docs.released("docs/reference.md"))
        start = theirs.index(("h2", 0, "Disable")) + 1
        for ours, (_, _, their) in zip(off, theirs[start:start + 3]):
            for part in ("INTENT_MODE=off claude", "mkdir -p .claude/work && touch .claude/work/OFF", "/plugin"):
                self.assertEqual(part in ours, part in their, (ours, their))
        self.assertEqual([w.split(":")[0] for w in off], ["For one session", "For one repository", "Everywhere"])

    # What each point says here, and the words of the full list that back it.
    BACKED = {"Code written through the shell": ("Lodestar refuses Claude’s edit tools, not its shell", "A shell command, such as `cat > file` or a generator script, can still write code"),
              "Changes made through the shell": ("Lodestar notices when the intent, a verdict or a review is changed through the shell", "a change to the approval record, the verdict, the mapping, a review"),
              "Modes without prompts": ("In the bypassPermissions and dontAsk modes nothing can be asked, so Lodestar refuses changes to the intent", "`bypassPermissions` and `dontAsk` skip approval prompts, so in those modes Lodestar refuses source-of-truth edits"),
              "Behaviour flow: the test reviewers are models": ("caught about 92% of weak tests", "caught about 92% of weak tests"),
              "Mutation testing is Python only": ("In another language, the reviewers judge without that evidence", "a critical behaviour on other code gets a note in `check` and no mutation evidence"),
              "Example Mapping is a soft gate": ("The approval prompt tells you whether that search was run", "The approval prompt says whether `example-mapper` ran on the behaviours you are approving"),
              "Claude Code limits": ("8 times in a row with no tool call in between", "after 8 consecutive Stop-hook blocks without a tool call"),
              "The plugin can be turned off": ("can disable the plugin, or every hook", "`disableAllHooks` in any settings file turns plugin hooks off"),
              "Lodestar never blocks because of its own bug": ("If a hook fails, it is ignored", "An internal error in a hook is ignored"),
              "Cloud sessions": ("Cloud sessions, on claude.ai/code, aren’t supported", "(claude.ai/code) are not supported")}

    def limitations(self, page, source, theirs):
        """Fail unless the page gives 8 to 12 points, each with the words that its own item of the full list backs, then one link to that list."""
        named = re.findall(r"^<!-- source: (.*?) -->\n## (.*?) \{#\w+\}$", source, re.M)
        blocks = [(kind, words) for kind, _, words in Reader(page).blocks]
        heads = [i for i, (kind, _) in enumerate(blocks) if kind == "h2"]
        self.assertTrue(8 <= len(named) <= 12, len(named))
        self.assertEqual([blocks[i][1] for i in heads], [title for _, title in named] + ["The full list"], "a point without its source")
        items = {re.match(r"- \*\*(.*?)\*\*", item)[1]: item for item in re.split(r"\n(?=- \*\*)", theirs[theirs.index("- **"):])}
        used = set()
        for (item, title), start, end in zip(named, heads, heads[1:]):
            key = next(k for k in self.BACKED if item.startswith(k))
            used.add(key)
            ours, backing = self.BACKED[key]
            self.assertIn(ours, " ".join(words for _, words in blocks[start + 1:end]), title)
            self.assertIn(backing, items[item], title)
        self.assertEqual((len(used), used), (len(named), set(self.BACKED)), "two points from the same source")
        outside = [href for href, _, inside in Reader(page).links if inside and href.startswith("https://")]
        self.assertEqual(outside, ["https://github.com/Julio-Guerra/lodestar/blob/main/docs/limitations.md"])
        self.assertNotIn("source:", page)

    def test_each_limitation_is_one_of_the_full_list(self):                                            # B14
        page, source, theirs = self.pages["limitations"], (docs.SOURCE / "docs" / "limitations.md").read_text(encoding="utf-8"), docs.released("docs/limitations.md")
        self.limitations(page, source, theirs)
        for old, new in (("not its shell", "and its shell"), ("8 times", "9 times"), ("blob/main/docs/limitations.md", "blob/main/README.md")):      # the check can fail: the page says something else
            self.assertIn(old, page)
            with self.assertRaises(AssertionError, msg=new):
                self.limitations(page.replace(old, new), source, theirs)
        for old, new in (("after 8 consecutive", "after 12 consecutive"), ("can still write code", "can no longer write code"), ("**Claude Code limits.**", "**Limits.**")):      # or main does
            self.assertIn(old, theirs)
            with self.assertRaises((AssertionError, KeyError), msg=new):
                self.limitations(page, source, theirs.replace(old, new))

    def test_its_figure_is_the_study_s(self):                                                          # B14
        import test_static
        words = " ".join(w for _, _, w in self.read["limitations"].blocks)
        self.assertEqual(re.findall(r"[\d.]+\s*%", words), ["92%"])
        rows = re.findall(r"^\| Its recall, (?:synthetic|Lodestar) corpus \|[^|]*\| ([\d.]+)%", test_static.study(), re.M)
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertAlmostEqual(float(row), 92, delta=1)

    # ---------- Links ----------
    def test_every_link_lands_somewhere(self):                                                         # B7, B8
        for name, read in self.read.items():
            self.assertEqual(len(read.ids), len(set(read.ids)), name)
            for href, a, _ in read.links:
                if href.startswith("https://"):
                    continue
                path, _, section = href.partition("#")
                self.assertFalse(path.startswith("/"), href)
                other = pathlib.Path(path).stem if path not in ("", ".", "./") else name if not path else "index"
                self.assertIn(other, NAMES, (name, href))
                if section:
                    self.assertIn(section, self.read[other].ids, (name, href))

    def test_the_documents_links_stay_on_the_site(self):                                               # B7
        for name in ("guide", "reference"):
            text = docs.released(f"docs/{name}.md")
            # The table of contents was written for GitHub: every address in it must work here too.
            for anchor in re.findall(r"\]\(#([^)]+)\)", text):
                self.assertIn(anchor, self.read[name].ids)
            inside = [href for href, _, inside in self.read[name].links if inside]
            self.assertEqual([h for h in inside if "github.com" in h], [])
            body = text[text.index("\n## "):] if name == "reference" else text[text.index("This guide walks"):text.index("\n- [1.")] + text[text.index("\n## "):]
            wanted = [re.sub(r"^(\w+)\.md", r"\1.html", h) for h in re.findall(r"\]\(([^)]+)\)", body)]
            self.assertEqual(inside, wanted)
        self.assertGreater([href for href, _, inside in self.read["guide"].links if inside].count("limitations.html"), 3)

    def test_each_page_leads_to_the_others_and_to_its_sections(self):                                  # B8
        for name, read in self.read.items():
            menu = [(href, a) for href, a, _ in read.links if "md-nav__link" in a.get("class", "")]
            self.assertEqual([h for h, _ in menu if not h.startswith("#") and h != f"{name}.html"], [f"{n}.html" for n in NAMES if n != name] + [ADDRESS])
            self.assertEqual([h for h, a in menu if a.get("aria-current") == "page"], [f"{name}.html"])
            sections = [a["id"] for tag, a in read.tags if tag == "h2"]
            self.assertGreaterEqual(len(sections), 4)
            here = list(dict.fromkeys(h[1:] for h, _ in menu if h.startswith("#")))          # they are in the page twice: beside it, and in the phone's menu
            self.assertEqual([h for h in here if h in sections], sections, name)
            self.assertIn(ADDRESS, [h for h, a, _ in read.links if "md-logo" in a.get("class", "")])

    def test_the_logo_is_the_site_s(self):
        self.assertEqual((docs.BUILT / "logo.svg").read_bytes(), (SITE / "docs" / "icon.svg").read_bytes())

    # ---------- What it loads, and what a chat shows ----------
    def test_loads_nothing_from_elsewhere(self):                                                       # B11
        for name, read in self.read.items():
            loaded = [a[k] for tag, a in read.tags for k in ("src", "srcset", "href", "poster", "data") if k in a and tag != "a" and a.get("rel") not in ("canonical", "prev", "next")]
            self.assertGreater(len(loaded), 5)
            for address in [part.strip() for address in loaded for part in address.split(",")]:          # a srcset names several
                self.assertNotRegex(address, r"^(https?:)?//", name)
        for path in (docs.BUILT).rglob("*.css"):
            self.assertNotIn("@import", path.read_text(encoding="utf-8"), path.name)
            for address in re.findall(r"url\(\s*[\"']?([^\"')]+)", path.read_text(encoding="utf-8")):
                self.assertTrue(address.startswith("data:"), (path.name, address[:80]))

    def test_the_search_cuts_words_at_every_sign(self):                                                # B15: a word stuck to a quotation mark or to a < could never be found
        index = json.loads((docs.BUILT / "search.json").read_text(encoding="utf-8"))
        def stuck(separator):
            words = {w for item in index["items"] for w in re.split(separator, html.unescape(re.sub(r"<[^>]+>", " ", item["title"] + " " + item["text"])), flags=re.A) if w}
            self.assertGreater(len(words), 1000)
            return {w for w in words if not re.fullmatch(r"[A-Za-z0-9]+(\.\d+)*", w)}
        self.assertEqual(stuck(index["config"]["separator"]), set())
        self.assertIn("“Lodestar", stuck(r"[\s\-_,:!=\[\]()\\\"`/]+|\.(?!\d)"), "the check can fail: Zensical's own separator")

    def test_a_shared_link_says_what_it_is(self):                                                      # B12
        seen = set()
        for name, read in self.read.items():
            named = [(a.get("property") or a.get("name"), a["content"]) for tag, a in read.tags if tag == "meta" and "content" in a]
            said = dict(named)
            self.assertEqual(len(said), len(named), name)
            title = html.unescape(re.search(r"<title>(.*?)</title>", self.pages[name])[1])
            self.assertEqual((said["og:title"], said["og:description"], said["og:type"], said["twitter:card"]), (title, said["description"], "website", "summary_large_image"))
            self.assertTrue(title.endswith(" - Lodestar") and len(title) > 15, title)
            self.assertGreater(len(said["description"].split()), 12)
            self.assertEqual(said["og:url"], f"{ADDRESS}docs/{'' if name == 'index' else name + '.html'}")
            self.assertEqual((said["og:image"], said["og:image:width"], said["og:image:height"]), (ADDRESS + "preview.jpg", "1200", "630"))
            self.assertTrue(said["og:image:alt"])
            seen.add((title, said["description"]))
        self.assertEqual(len(seen), 4)


if __name__ == "__main__":
    unittest.main()
