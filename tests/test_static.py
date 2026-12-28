"""Checks the site's files without a browser (B9, B13, B16, B17, B18, B19, B21; the section on how it works: how B3, B4). Standard library only.

test_browser.py checks what a visitor gets from them: the clipboard (B9), what shows without JavaScript (B13),
the requests really made (B16), where "How it works" lands (B18) and what the preview picture shows (B21).
The section on how it works came later, with behaviours of its own: "how B1" is its first one, not the page's B1.
The documentation has its own tests, in test_docs.py and test_browser.py."""
import html.parser, os, pathlib, re, shutil, struct, subprocess, sys, tempfile, unittest

SITE = pathlib.Path(__file__).resolve().parent.parent
DOCS = SITE / "docs"
BESIDE = SITE.parent if (SITE.parent / ".claude-plugin").is_dir() else None   # the plugin, while the site is built in its repository
REPOSITORY = "https://github.com/Julio-Guerra/lodestar"
ADDRESS = "https://{}.github.io/{}/".format(*REPOSITORY.lower().split("/")[-2:])   # where GitHub Pages publishes that repository
LOADS = {"src", "srcset", "data", "poster", "background", "action", "formaction"}   # attributes that make a page fetch something
# Any way a workflow could put something on GitHub Pages: an action, a permission, or a push to the branch.
PUBLISHES = re.compile(r"gh[-_]pages|github[-_]pages|deploy[-_]pages|upload[-_]pages|configure[-_]pages|pages\s*:\s*write|write-all", re.I)


class Reader(html.parser.HTMLParser):
    """The page as a visitor without JavaScript gets it: its tags and texts, without comments or what sits in a <template>."""
    VOID = {"meta", "link", "br", "img", "input", "source", "path", "rect"}

    def __init__(self, text):
        super().__init__()
        self.tags, self.open, self.texts, self.shown, self.scripts, self.templates = [], [], {}, [], [], 0
        self.parts = []          # each link and list item a visitor gets: its tag, its attributes, its words, and the ids and classes around it
        self.feed(text)

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        self.templates += tag == "template"
        self.tags.append((tag, attributes, bool(self.templates)))
        if tag not in self.VOID:
            self.open.append((tag, attributes))
            if tag in ("a", "li") and not self.templates:
                around = {name for _, a in self.open[:-1] for name in [a.get("id"), *(a.get("class") or "").split()]}
                self.parts.append({"tag": tag, "attributes": attributes, "words": "", "around": around})
                attributes["part"] = self.parts[-1]

    def handle_endtag(self, tag):
        if tag not in self.VOID:
            self.open.pop()
        self.templates -= tag == "template"

    def handle_data(self, data):
        inside = [tag for tag, _ in self.open]
        if inside and inside[-1] in ("script", "style"):
            self.scripts.append(data)
        elif not self.templates:
            self.shown.append(data)
        for name in {a.get("id") for _, a in self.open} - {None}:
            self.texts[name] = self.texts.get(name, "") + ("" if self.templates else data)
        for part in [a["part"] for _, a in self.open if "part" in a]:
            part["words"] += data + " " * (inside[-1] != "a")          # the words of two elements side by side stay apart


def jpeg(data):
    """A JPEG's (width, height, comment), from its header."""
    size, comment, at = None, None, 2
    assert data[:2] == b"\xff\xd8", "not a JPEG"
    while data[at + 1] != 0xDA:                                    # up to the image itself
        kind, length = struct.unpack(">BH", data[at + 1:at + 4])
        body = data[at + 4:at + 2 + length]
        if kind in (0xC0, 0xC1, 0xC2):
            size = struct.unpack(">HH", body[1:5])[::-1]
        elif kind == 0xFE:
            comment = body.decode("utf-8")
        at += 2 + length
    return (*size, comment)


def git(*command):
    return subprocess.run(["git", *command], cwd=SITE, capture_output=True, text=True, check=True).stdout


def readme():
    """The plugin's README: beside the site while it is built there, else the released one on main."""
    return (BESIDE / "README.md").read_text(encoding="utf-8") if BESIDE else git("show", "origin/main:README.md")


STUDY = "docs/research/behaviour-intents.md"


def study(path=STUDY):
    """The study the page's figures come from, as released. A study that can't be found is an error, never a skip."""
    return (BESIDE / path).read_text(encoding="utf-8") if BESIDE else git("show", f"origin/main:{path}")


# Each figure of the page: the words around it, then the rows of the study's conditions table that measure it.
# The first number of a row is its measure. Then come its interval, or the figure of a model that Lodestar doesn't use for that step.
FIGURES = [(r"raised (\d+)% of the ambiguities we had planted", ["Example Mapping, best model"]),
           (r"caught about (\d+)% of weak tests", ["Its recall, synthetic corpus", "Its recall, Lodestar corpus"]),
           (r"rejected about (\d+)% of good ones", ["Its false alarms, synthetic corpus", "Its false alarms, Lodestar corpus"])]


def compare_figures(words, report):
    """Fail unless the figures of these words are the study's, to one point."""
    table = re.search(r"^\| Condition \| Threshold \| Measured \|\n\|[-|]+\|\n((?:\|.*\n)+)", report, re.M)
    assert table, "the study's table of conditions can't be found"
    cells = {name: measured for name, _, measured in (map(str.strip, line.strip("|").split("|")) for line in table[1].splitlines())}
    rows = {name: re.match(r"([\d.]+)%", measured) for name, measured in cells.items()}
    assert any(n.startswith("Best E1 configuration") and m == "majority quorum of Haiku, Sonnet and Opus" for n, m in cells.items()), "the study's figures are no longer those of a vote of three models"
    for pattern, names in FIGURES:
        found = re.findall(pattern, words)
        assert len(found) == 1, f"the page doesn't say once: {pattern}"
        for name in names:
            assert rows.get(name), f"the study has no figure for: {name}"
            assert abs(float(found[0]) - float(rows[name][1])) <= 1, f"the page says {found[0]}%, the study {rows[name][1]}% ({name})"
    assert len(re.findall(r"\d\s*%", words)) == len(FIGURES), "a figure of the page isn't compared with the study"


def plugin_workflows():
    """The plugin's workflows, {name: text}: beside the site, else on dev and on main, read from git."""
    if BESIDE:
        return {f.name: f.read_text(encoding="utf-8") for f in (BESIDE / ".github" / "workflows").iterdir() if f.suffix in (".yml", ".yaml")}
    found = {}
    for branch in ("origin/dev", "origin/main"):
        for path in git("ls-tree", "-r", "--name-only", branch, "--", ":/.github/workflows").split():
            found[f"{branch}:{path}"] = git("show", f"{branch}:{path}")
    return found


class Files(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = (DOCS / "index.html").read_text(encoding="utf-8")
        cls.read = Reader(cls.page)
        cls.script = (DOCS / "site.js").read_text(encoding="utf-8")
        cls.style = (DOCS / "style.css").read_text(encoding="utf-8")

    def loaded(self):
        """The address of everything the page loads: not the links a visitor may follow."""
        return [value for tag, a, _ in self.read.tags for name, value in a.items() if name in LOADS or (tag == "link" and name == "href")]

    def test_install_commands_are_the_readme_s(self):                                                  # B9
        block = re.search(r"```\n(/plugin marketplace add .*)\n(/plugin install .*)\n```", readme())
        self.assertIsNotNone(block, "the README's install block moved")
        self.assertEqual([self.read.texts["command-1"], self.read.texts["command-2"]], list(block.groups()))
        self.assertEqual([a["data-copy"] for _, a, _ in self.read.tags if "data-copy" in a], ["command-1", "command-2"])

    def test_the_whole_story_is_in_the_page_itself(self):                                              # B13
        shown = re.sub(r"\s+", " ", "".join(self.read.shown))
        moments = [a for tag, a, template in self.read.tags if tag == "article" and not template]
        self.assertEqual(len(moments), 6)
        for words in ("20:00", "20:20", "21:00", "23:12", "02:12", "06:10", "Good morning", "1 open point", "11 caught", "Stop blocked", "EVERYTHING MATCHES THE INTENT."):
            self.assertIn(words, shown)
            self.assertNotIn(words, self.script)
        # A button would do nothing without the script: each one is in a template, or marked to stay hidden.
        for tag, a, template in self.read.tags:
            if tag == "button" and not template:
                self.assertIn("nojs:hidden", a["class"].split())

    def test_loads_nothing_from_elsewhere(self):                                                       # B16
        self.assertEqual(sorted(self.loaded()), ["fonts/mona-sans.woff2", "icon.png", "icon.png", "icon.svg", "site.js", "style.css"])
        self.assertEqual([a for tag, a, _ in self.read.tags if tag in ("base", "iframe", "object", "embed") or "http-equiv" in a or "style" in a], [])
        for address in re.findall(r"url\(\s*[\"']?([^\"')]+)", self.style):
            self.assertTrue(address.startswith(("fonts/", "data:")), address)
        self.assertNotIn("@import", self.style)
        for code in (self.script, *self.read.scripts):
            for call in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "EventSource", "import(", "new Image", "http:", "https:", "src="):
                self.assertFalse(call in code, f"a script of the page uses {call}")

    def test_weighs_at_most_500_kb(self):                                                              # B16
        # The landing page's own files. A visit to the documentation is weighed in test_browser.py: it downloads other files.
        # The preview picture is for chats: the page only names it (see the test above), so a visit never downloads it.
        weight = sum(f.stat().st_size for f in DOCS.rglob("*") if f.is_file() and not f.name.endswith("-OFL.txt") and f != DOCS / "preview.jpg" and DOCS / "docs" not in f.parents)
        self.assertGreater(weight, 100_000)
        self.assertLessEqual(weight, 500 * 1024)

    def test_docs_is_a_complete_site_that_needs_no_build(self):                                        # B17
        self.assertTrue((DOCS / ".nojekyll").is_file(), "without it, GitHub Pages runs a build")
        ids = {a["id"] for _, a, _ in self.read.tags if "id" in a}
        links = [a["href"] for tag, a, _ in self.read.tags if tag == "a"]
        for address in [*self.loaded(), *links, *re.findall(r"url\([\"']?(fonts/[^\"')]+)", self.style)]:
            if address.startswith("#"):
                self.assertIn(address[1:], ids)
            elif not address.startswith("https://"):
                self.assertFalse(address.startswith("/"), f"{address} would break: the site is served under /lodestar/")
                self.assertTrue((DOCS / address / "index.html" if address.endswith("/") else DOCS / address).is_file(), address)
        for font in ("mona-sans", "geist-mono"):
            self.assertIn("SIL Open Font License", (DOCS / "fonts" / f"{font}-OFL.txt").read_text(encoding="utf-8"))

    def test_a_shared_link_has_a_picture_and_an_icon(self):                                            # B21
        # Open Graph tags are read from `property`, the others from `name`, and nothing is read from a <template>.
        named = [(a.get("property" if "og:" in str(a) else "name"), a["content"]) for tag, a, template in self.read.tags if tag == "meta" and "content" in a and not template]
        named = [(name, content) for name, content in named if name]
        said = dict(named)
        self.assertEqual(len(said), len(named), "a service would have to choose between two values")
        title, headline = re.search(r"<title>(.*?)</title>", self.page)[1], " ".join(re.sub(r"<[^>]+>", "", re.search(r"<h1.*?</h1>", self.page, re.S)[0]).split())
        self.assertEqual((said["og:title"], said["og:description"]), (title, said["description"]))
        self.assertIn("Lodestar", title)
        self.assertIn("Claude Code plugin", said["description"])
        self.assertEqual((said["og:url"], said["og:type"], said["twitter:card"]), (ADDRESS, "website", "summary_large_image"))
        self.assertEqual(said["og:image"], ADDRESS + "preview.jpg")
        picture = (DOCS / "preview.jpg").read_bytes()
        self.assertLessEqual(len(picture), 200 * 1024)
        # preview.py notes in the picture the words it drew.
        self.assertEqual(jpeg(picture), (1200, 630, "Lodestar\n" + headline), "the headline changed: run python3 preview.py")
        self.assertEqual((said["og:image:width"], said["og:image:height"]), ("1200", "630"))
        self.assertIn("Lodestar logo", said["og:image:alt"])
        self.assertIn(headline, said["og:image:alt"])
        icons = {a["rel"]: a for tag, a, _ in self.read.tags if tag == "link" and a["href"] == "icon.png"}
        self.assertEqual(sorted(icons), ["apple-touch-icon", "icon"])
        self.assertEqual((icons["icon"]["type"], icons["icon"]["sizes"]), ("image/png", "180x180"))
        icon = (DOCS / "icon.png").read_bytes()
        self.assertEqual((icon[:8], struct.unpack(">II", icon[16:24])), (b"\x89PNG\r\n\x1a\n", (180, 180)))

    def test_no_workflow_publishes_the_site(self):                                                     # B17
        theirs = plugin_workflows()
        for name in ("test.yml", "release.yml"):
            self.assertTrue(any(w.endswith(name) for w in theirs), f"{name} not found: this test would check nothing")
        for name, text in theirs.items():
            self.assertIsNone(PUBLISHES.search(text), f"{name} could publish the site: only a push to gh-pages may")
        # The site's own workflows run on that branch. They may read, and nothing else.
        ours = [f for f in (SITE / ".github" / "workflows").iterdir() if f.is_file()]
        self.assertEqual([f.name for f in ours], ["check.yml"])
        text = ours[0].read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"^\s*permissions:.*(?:\n[ \t]+\S.*)*", text, re.M), ["permissions:\n  contents: read"])
        self.assertNotRegex(text, r"git\s+push|secrets\.|deploy|upload")

    def test_the_ways_to_publish_are_recognised(self):                                                 # B17: the check above can fail
        for way in ("run: git push origin HEAD:gh-pages", 'run: git push --force origin "$SHA:gh-pages"', "uses: JamesIves/github-pages-deploy-action@v4",
                    "uses: peaceiris/actions-gh-pages@v4", "run: npx gh-pages -d docs", "uses: actions/deploy-pages@v4", "uses: actions/upload-pages-artifact@v3",
                    "permissions: write-all", "permissions:\n  pages: write"):
            self.assertRegex(way, PUBLISHES)

    def test_links_to_the_repository_and_how_it_works(self):                                           # B18, how B5
        links = [(p["attributes"]["href"], p["words"].strip()) for p in self.read.parts if p["tag"] == "a"]
        self.assertIn((REPOSITORY, "GitHub"), links)
        # "How it works" is in the menu on wide screens, under the opening text on narrow ones, and under the install commands.
        self.assertEqual([where for where, words in links if words == "How it works"], ["#how"] * 3)
        order = [a.get("id") for _, a, _ in self.read.tags]
        self.assertLess(order.index("command-2"), order.index("how"))
        self.assertEqual([a.get("id") for tag, a, _ in self.read.tags if tag == "section"][-2:], ["install", "how"], "it comes right after the install screen, and last")

    def documented(self, page):
        """Fail unless the documentation is linked in the header, under the install commands and at the end of the page, where GitHub is linked too."""
        links = [(p["attributes"]["href"], p["words"].strip(), next((place for place in ("head", "commands", "how") if place in p["around"]), None)) for p in Reader(page).parts if p["tag"] == "a"]
        self.assertEqual([link for link in links if link[0].startswith("docs/")], [("docs/", "Docs", "head"), ("docs/", "documentation", "commands"), ("docs/", "Documentation", "how")])
        self.assertEqual(links[-1], (REPOSITORY, "GitHub", "how"))

    def test_the_documentation_is_linked_in_three_places(self):                                        # docs B1
        self.documented(self.page)
        found = re.findall(r'<a [^>]*href="docs/">[^<]*</a>', self.page) + re.findall(rf'<a [^>]*href="{REPOSITORY}">GitHub</a>', self.page)[-1:]
        self.assertEqual(len(found), 4)
        for link in found:                                             # the check can fail
            for wrong in ("", f"<template>{link}</template>", re.sub(r'href="[^"]*"', 'href="#install"', link)):
                start = self.page.rindex(link)
                with self.assertRaises((AssertionError, IndexError), msg=(link, wrong)):
                    self.documented(self.page[:start] + wrong + self.page[start + len(link):])

    def everything(self):
        """Every word the page can show or say: its own, its session's, and those that chats and search engines show."""
        return re.sub(r"\s+", " ", " ".join([re.sub(r"<(script|style|svg|head)\b.*?</\1>|<!--.*?-->|<[^>]+>", " ", self.page, flags=re.S), *(a["content"] for tag, a, _ in self.read.tags if tag == "meta" and "content" in a)]))

    # A step's words, as a visitor gets them: nothing in a comment or a template counts.
    def steps(self, read):
        return [re.sub(r"\s+", " ", p["words"]).strip() for p in read.parts if p["tag"] == "li" and {"how", "steps"} <= p["around"]]

    def explained(self, page):
        """Fail unless the page gives the four steps in order, each with its reason, its figures once, and one link to the study, after them."""
        read = Reader(page)
        steps = self.steps(read)
        self.assertEqual(len(steps), 4)
        for step, (number, what, *why) in zip(steps, (
                ("1", "An agent looks for gaps in the draft.", "On medium and large tasks, Claude brings you its questions before you approve", "it raised 96 % of the ambiguities we had planted"),
                ("2", "You approve behaviours, not tests.", "Agents already write those well, so you now decide what to build", "Lodestar has the tests checked"),
                ("3", "Three models review the tests.", "Two of three must accept each test file", "caught about 92 % of weak tests, the ones that still pass when the code is wrong", "rejected about 2 % of good ones"),
                ("4", "A separate evaluator reads the final code.", "none of the session’s history", "isn’t done until it says PASS and a script finds every check met"))):
            self.assertTrue(step.startswith(f"{number} {what}"), step)
            for words in why:
                self.assertIn(words.replace(" %", "%"), step)
        section = re.sub(r"\s+", " ", read.texts["how"])
        for figure in ("96%", "92%", "2%"):
            self.assertEqual(len(re.findall(rf"(?<!\d){figure}", section)), 1, figure)
        links = [(p["attributes"]["href"], p["words"], "how" in p["around"]) for p in read.parts if p["tag"] == "a" and STUDY in p["attributes"]["href"]]
        self.assertEqual(links, [(f"{REPOSITORY}/blob/main/{STUDY}", "How we measured", True)])
        self.assertRegex(section, r"every check met\.\s+Measured on behaviours and tests written for the study, not on your code\. How we measured")

    def test_each_step_gives_its_reason(self):                                                         # how B3
        self.explained(self.page)

    def test_a_step_that_no_one_can_read_is_found(self):                                               # how B3: the check above can fail
        lines = self.page.splitlines(keepends=True)
        steps = [line for line in lines if re.match(r'\s*<li><span aria-hidden="true">\d', line)]
        link = re.search(r"<a [^>]*>How we measured</a>", self.page)[0]
        self.assertEqual(len(steps), 4)
        for old, new in [*((s, f"<!--{s}-->") for s in steps), *((s, f"<template>{s}</template>") for s in steps), (steps[0] + steps[1], steps[1] + steps[0]),
                         (link, f"<template>{link}</template>"), (link, f"<!--{link}-->"), (link, ""), (link, link * 2), (link, link.replace("/main/", "/dev/")),
                         ("<h1", link + "<h1"), ("Agents already write those well, ", ""), ("brings you its questions before you approve", ""), ("On medium and large tasks, ", ""), ("of weak tests", "of tests"), ("<strong>2%</strong>", "few"), ("not on your code", "")]:
            self.assertEqual(self.page.count(old), 1, old)
            with self.assertRaises(AssertionError, msg=new):
                self.explained(self.page.replace(old, new))
        moved = self.page.replace(link, "").replace("<h1", link + "<h1")
        with self.assertRaises(AssertionError, msg="the link left the section"):
            self.explained(moved)

    def test_the_figures_are_the_study_s(self):                                                        # how B4
        compare_figures(self.everything(), study())
        # The figure for the gaps is that of the model Lodestar runs for that step.
        model = re.search(r"^model: (\w+)$", study("agents/example-mapper.md"), re.M)[1].capitalize()
        self.assertRegex(study(), rf"\| Example Mapping, best model \|[^|]*\| [\d.]+% \([^;)]*\b{model}\b")

    def test_a_figure_the_study_doesn_t_give_is_refused(self):                                         # how B4: the check above can fail
        words, report = self.everything(), study()
        for ours, wrong in (("96%", "97%"), ("96%", "94%"), ("92%", "94%"), ("92%", "91%"), ("about 2%", "about 1%"), ("about 2%", "about 3%"), ("about 2%", "few"),
                            ("Good morning.", "Good morning. Our reviewers caught 99% of weak tests."), ("A Claude Code plugin. No code edits", "It catches 99% of bugs. No code edits")):
            self.assertIn(ours, words)
            with self.assertRaises(AssertionError, msg=wrong):
                compare_figures(words.replace(ours, wrong), report)
        for theirs, wrong in (("| 95.7% (", "| 94.9% ("), ("| 95.7% (", "| 97.1% ("), ("| 92.7% (", "| 90.9% ("), ("| 92.3% (", "| 93.1% ("), ("| 1.7% (", "| 0.9% ("), ("| 2.8% (", "| 3.1% ("),
                              ("| 92.3% (", "| not measured ("), ("| Its recall, Lodestar corpus |", "| Its recall, another corpus |"), ("| Condition | Threshold | Measured |", "| Conditions |"),
                              ("| majority quorum of Haiku, Sonnet and Opus |", "| Haiku alone |")):
            self.assertEqual(report.count(theirs), 1, theirs)
            with self.assertRaises(AssertionError, msg=wrong):
                compare_figures(words, report.replace(theirs, wrong))
        for theirs, edge in (("| 95.7% (", "| 95.0% ("), ("| 95.7% (", "| 97.0% ("), ("| 92.7% (", "| 93.0% ("), ("| 92.3% (", "| 91.0% ("), ("| 1.7% (", "| 1.0% ("), ("| 2.8% (", "| 3.0% (")):
            compare_figures(words, report.replace(theirs, edge))          # one point away, and no more, is still the same figure
        with self.assertRaises((subprocess.CalledProcessError, FileNotFoundError)):
            study("docs/research/moved.md")


class Stylesheet(unittest.TestCase):
    def check(self, site):
        """build.py --check with the pinned program, whatever TAILWINDCSS says on this machine."""
        environment = {k: v for k, v in os.environ.items() if k != "TAILWINDCSS"}
        return subprocess.run([sys.executable, str(site / "build.py"), "--check"], capture_output=True, text=True, env=environment)

    def test_the_stylesheet_is_what_its_sources_give(self):                                            # B19
        done = self.check(SITE)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(" v4.3.5 ", (DOCS / "style.css").read_text(encoding="utf-8")[:80])

    def test_a_stylesheet_edited_by_hand_or_left_behind_is_refused(self):                              # B19
        with tempfile.TemporaryDirectory() as folder:
            copy = pathlib.Path(folder) / "site"
            shutil.copytree(SITE, copy, ignore=shutil.ignore_patterns("__pycache__", "*.woff2"))
            self.assertEqual(self.check(copy).returncode, 0, "an untouched copy passes")
            built, source = copy / "docs" / "style.css", copy / "src" / "style.css"
            kept = built.read_text(encoding="utf-8")
            built.write_text(kept + ".x{color:red}", encoding="utf-8")
            self.assertEqual(self.check(copy).returncode, 1, "edited by hand")
            built.write_text(kept, encoding="utf-8")
            source.write_text(source.read_text(encoding="utf-8").replace("#ff9a2e", "#ff9a2f"), encoding="utf-8")
            self.assertEqual(self.check(copy).returncode, 1, "sources changed, not rebuilt")


if __name__ == "__main__":
    unittest.main()
