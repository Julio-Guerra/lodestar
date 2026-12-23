"""The repository's own planning docs: ROADMAP.md is a short direction page pointing at GitHub issues, and the
rules for contributors say a kept backlog item becomes an issue. Read from the files as committed."""
import re, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ISSUES = "https://github.com/Julio-Guerra/lodestar/issues"
MILESTONES = "https://github.com/Julio-Guerra/lodestar/milestone"
THEMES = ["Enforcement you can trust", "Measured behaviour flow", "Works with other tools",
          "Easy to install and adopt"]


LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


ITEM = re.compile(r"\s*([-*+]|\d+[.)])\s")
LINKS_ONLY = re.compile(r"\s*([-*+]|\d+[.)])\s+(\[[^\]]*\]\([^)\s]+\)\s*)+")
ATX = re.compile(r" {0,3}#{1,6}\s+(.*?)\s*#*\s*$")
SETEXT = re.compile(r" {0,3}(=+|-+)\s*$")


def headings(lines):
    """The text of every Markdown heading: `#` headings indented up to three spaces, and text lines underlined
    with `===` or `---`."""
    out = []
    for i, line in enumerate(lines):
        m = ATX.match(line)
        if m:
            out.append(m.group(1))
        elif (SETEXT.match(line) and i and lines[i - 1].strip() and not ITEM.match(lines[i - 1])
              and not ATX.match(lines[i - 1])):
            out.append(lines[i - 1].strip())
    return out


def has_in_progress_heading(lines):
    """True for a Markdown heading or an HTML `<h1>`–`<h6>` naming "in progress", in any case."""
    html = any(re.search(r"(?is)<h[1-6][^>]*>.*in progress", l) for l in lines)
    return html or any("in progress" in h.lower() for h in headings(lines))


def unquoted(line):
    """The line without its blockquote markers (`>`), so a list inside a quote is still seen as a list."""
    return re.sub(r"^(\s{0,3}>\s?)+", "", line)


def list_items(lines):
    """Each list item (blockquoted ones too) with the text Markdown shows inside it joined to it: its wrapped
    lines right after it, and indented paragraphs after a blank line. So every link and word of an item is
    judged with it."""
    items, gap = [], False
    for line in map(unquoted, lines):
        if ITEM.match(line):
            items.append(line)
            gap = False
        elif not line.strip():
            gap = True
        elif items and items[-1] is not None and not ATX.match(line) and (not gap or line[:1].isspace()):
            items[-1] += " " + line.strip()
            gap = False
        else:
            items.append(None)
            gap = False
    return [i for i in items if i is not None]


def links_only_to_the_issue_lists(item):
    """True when the list item is Markdown links only, each to a filtered issue list (`/issues?q=`) or a
    milestone: a bare URL, a link elsewhere whose text names the issues URL, a link to a single issue, or prose
    around a link (a per-item roadmap line) doesn't count."""
    targets = LINK.findall(item)
    return bool(LINKS_ONLY.fullmatch(item)) and all(
        t.startswith(ISSUES + "?q=") or re.match(re.escape(MILESTONES) + r"/\d+$", t) for t in targets)


def is_list_link(url):
    """A link to an issue list filtered by label, or to a milestone (not a single issue)."""
    return bool(re.match(re.escape(ISSUES) + r"\?q=.*label%3A", url) or re.match(re.escape(MILESTONES) + r"/\d+$", url))


def section(text, heading):
    """The body of the Markdown section whose heading line starts with `heading`, up to the next heading of the
    same or a higher level."""
    lines, out, level = text.splitlines(), None, 0
    for line in lines:
        m = re.match(r"(#+)\s+(.*)", line)
        if out is not None and m and len(m.group(1)) <= level:
            break
        if out is not None:
            out.append(line)
        elif m and m.group(2).startswith(heading):
            out, level = [], len(m.group(1))
    if out is None:
        raise AssertionError("no section %r" % heading)
    return "\n".join(out)


class TestRoadmap(unittest.TestCase):
    def setUp(self):
        self.text = (ROOT / "ROADMAP.md").read_text(encoding="utf-8")
        self.page = self.text.splitlines()

    def test_the_direction_page_is_short_and_has_no_done_history(self):   # B1
        self.assertLessEqual(len(self.page), 40)
        for line in self.page:
            self.assertNotRegex(line.lower(), r"\bdone:", line)
        self.assertFalse(has_in_progress_heading(self.page))

    def test_every_list_item_links_to_the_issues_or_milestones(self):   # B1
        items = list_items(self.page)
        self.assertTrue(items, "the direction page links to the issue lists")
        for item in items:
            self.assertTrue(links_only_to_the_issue_lists(item), item)

    def test_what_counts_as_a_link_to_the_issue_lists(self):   # B1: the rule the check above applies
        self.assertTrue(links_only_to_the_issue_lists("- [Bugs](%s?q=label%%3Abug)" % ISSUES))
        self.assertTrue(links_only_to_the_issue_lists("- [Next](%s/1)" % MILESTONES))
        self.assertFalse(links_only_to_the_issue_lists("- Bugs (%s)" % ISSUES))
        self.assertFalse(links_only_to_the_issue_lists("- [%s](https://example.com/x)" % ISSUES))
        self.assertFalse(links_only_to_the_issue_lists("- [Bugs](%s) and [more](https://example.com/x)" % ISSUES))
        self.assertFalse(links_only_to_the_issue_lists("- **Fix paths:** hooks miss them ([#16](%s/16))" % ISSUES))
        self.assertFalse(links_only_to_the_issue_lists("1) Fix paths ([#16](%s/16))" % ISSUES))
        self.assertFalse(links_only_to_the_issue_lists("- [#16](%s/16)" % ISSUES))
        quoted = list_items(["> - [x](https://example.com/x)"])
        self.assertEqual(len(quoted), 1)
        self.assertFalse(links_only_to_the_issue_lists(quoted[0]))
        described = list_items(["- [Bugs](%s?q=label%%3Abug)" % ISSUES, "", "  Fix paths: hooks miss them."])
        self.assertEqual(len(described), 1)
        self.assertFalse(links_only_to_the_issue_lists(described[0]))
        apart = list_items(["- [Bugs](%s?q=label%%3Abug)" % ISSUES, "", "A paragraph after the list."])
        self.assertEqual(apart, ["- [Bugs](%s?q=label%%3Abug)" % ISSUES])
        self.assertEqual(list_items(["1) Fix paths ([#16](%s/16))" % ISSUES]), ["1) Fix paths ([#16](%s/16))" % ISSUES])
        wrapped = list_items(["- [Bugs](%s?q=label%%3Abug)" % ISSUES, "  [more](https://example.com/x)", "",
                              "## Next", "- [Later](%s/2)" % MILESTONES])
        self.assertEqual(len(wrapped), 2)
        self.assertFalse(links_only_to_the_issue_lists(wrapped[0]))
        self.assertTrue(links_only_to_the_issue_lists(wrapped[1]))

    def test_no_in_progress_heading_in_any_case(self):   # B1: the heading check, on made-up lines
        for page in (["## In progress for 0.2.1"], ["## In Progress"], ["   ## In progress for 0.2.1"],
                     ["In progress for 0.2.1", "---"], ["In Progress", "==="], ["<h2>In progress</h2>"]):
            self.assertTrue(has_in_progress_heading(page), page)
        self.assertFalse(has_in_progress_heading(["## Measured behaviour flow", "work in progress is tracked", ""]))

    def test_each_theme_has_one_heading_on_the_page(self):   # B2
        found = headings(self.page)
        for theme in THEMES:
            self.assertEqual(found.count(theme), 1, (theme, found))

    def test_each_theme_links_to_an_issue_list(self):   # B4
        for theme in THEMES:
            targets = LINK.findall(section(self.text, theme))
            self.assertTrue(any(is_list_link(t) for t in targets), (theme, targets))

    def test_what_counts_as_an_issue_list(self):   # B4: the rule the check above applies
        self.assertTrue(is_list_link("%s?q=is%%3Aissue+is%%3Aopen+label%%3Abug" % ISSUES))
        self.assertTrue(is_list_link("%s/2" % MILESTONES))
        self.assertFalse(is_list_link("%s/16" % ISSUES))
        self.assertFalse(is_list_link("%s?q=is%%3Aopen" % ISSUES))


class TestBacklogRule(unittest.TestCase):
    def check(self, text):
        flat = " ".join(text.split())
        self.assertRegex(flat, r"Ideas nobody asked for go to `BACKLOG\.md`")
        self.assertRegex(flat, r"kept backlog item becomes a GitHub issue[^.]*only with the maintainer's OK")

    def test_agents_md_section_2(self):   # B3
        self.check(section((ROOT / "AGENTS.md").read_text(encoding="utf-8"), "2. Working under"))

    def test_contributing_rules(self):   # B3
        self.check(section((ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8"), "Rules"))


if __name__ == "__main__":
    unittest.main()
