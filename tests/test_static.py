"""Checks the site's files without a browser (B9, B13, B16, B17, B18, B19, B21). Standard library only.

test_browser.py checks what a visitor gets from them: the clipboard (B9), what shows without JavaScript (B13),
the requests really made (B16), where "How it works" lands (B18) and what the preview picture shows (B21)."""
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
    """The page as a visitor without JavaScript gets it: its tags and texts, without what sits in a <template>."""
    VOID = {"meta", "link", "br", "img", "input", "source", "path", "rect"}

    def __init__(self, text):
        super().__init__()
        self.tags, self.open, self.texts, self.shown, self.scripts, self.templates = [], [], {}, [], [], 0
        self.feed(text)

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        self.templates += tag == "template"
        self.tags.append((tag, attributes, bool(self.templates)))
        if tag not in self.VOID:
            self.open.append((tag, attributes))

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
            self.texts[name] = self.texts.get(name, "") + data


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
        # The preview picture is for chats: the page only names it (see the test above), so a visit never downloads it.
        weight = sum(f.stat().st_size for f in DOCS.rglob("*") if f.is_file() and not f.name.endswith("-OFL.txt") and f != DOCS / "preview.jpg")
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
                self.assertTrue((DOCS / address).is_file(), address)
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

    def test_links_to_the_repository_and_the_story(self):                                              # B18
        links = [a["href"] for tag, a, _ in self.read.tags if tag == "a"]
        self.assertIn(REPOSITORY, links)
        # "How it works" is in the menu on wide screens and under the opening text on narrow ones; it leads into the night.
        self.assertEqual(links.count("#how"), 2)
        order = [a.get("id") or ("moment" if tag == "article" else None) for tag, a, _ in self.read.tags]
        self.assertLess(order.index("night"), order.index("how"))
        self.assertLess(order.index("how"), order.index("moment"))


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
