"""Builds the documentation, docs/docs/, with a pinned Zensical: two pages written here, two from the released documents.

Usage: python3 docs.py           draw the diagrams that changed, then build the pages
       python3 docs.py --check   exit 1 when the committed files aren't what their sources give
You need Python 3.12 or later, and Google Chrome when a diagram changes. Fetch main first: git fetch origin main.

src/docs/ holds the Documentation and the Limitations. The Guide and the Reference are docs/guide.md and
docs/reference.md of origin/main. Zensical reads Markdown a little differently from GitHub, so this script first
rewrites what differs (indents, anchors, links between documents), and stops with the line number at what it doesn't
know. Zensical's packages are pinned in src/requirements.txt, Mermaid below; both stay in ~/.cache/lodestar-site."""
import hashlib, html, json, pathlib, re, shutil, subprocess, sys, tempfile, urllib.request

HERE = pathlib.Path(__file__).resolve().parent
SOURCE, BUILT = HERE / "src", HERE / "docs" / "docs"
DRAWN = SOURCE / "docs" / "diagrams"
CACHE = pathlib.Path.home() / ".cache" / "lodestar-site"
MADE = {"guide": "The whole life of a task with Lodestar, in detail: the intent, the tests and their reviews, the finish, closing, merges and long runs.",
        "reference": "Lodestar’s commands, agents, hooks, options, settings and files, and the format of each file."}
BY_HAND = {"index", "limitations"}   # a link to a section of the long documents these replace would find nothing
UNUSED = ("404.html", "sitemap.xml", "assets/images", "assets/stylesheets/classic", "assets/stylesheets/git-*", "assets/javascripts/git-*")

MERMAID, MERMAID_SHA256 = "11.17.2", "581ed7d74bd9048d0e3a91363927d72ef22942d7722546b27f7cc29e35390eb8"
FONT = "Helvetica, Arial, sans-serif"
STYLE = ".edgeLabel rect { opacity: 1 !important }"          # no line shows through a label
THEMES = {
    "light": {"darkMode": False, "background": "#ffffff", "primaryColor": "#fff4ea", "primaryTextColor": "#1b2233", "primaryBorderColor": "#a83607",
              "lineColor": "#5b6478", "textColor": "#1b2233", "clusterBkg": "#f6f7f9", "clusterBorder": "#c3c8d2", "edgeLabelBackground": "#ffffff"},
    "dark": {"darkMode": True, "background": "#0c0d10", "primaryColor": "#2b1d10", "primaryTextColor": "#f3f4f6", "primaryBorderColor": "#ff9a2e",
             "lineColor": "#a5adbd", "textColor": "#f3f4f6", "clusterBkg": "#15171c", "clusterBorder": "#444b5a", "edgeLabelBackground": "#0c0d10"},
}

ITEM = re.compile(r"( *)([-*+]|\d+\.) +(?=\S)")
FENCE = re.compile(r" *```\w*$")
CODE = r"`[^`]+`"
LINK = r"\[((?:[^\[\]`]|`[^`]*`)+)\]\(([^()\s]+)\)"
DIAGRAM = re.compile(r"```mermaid\n%% name: (\w+)\n%% alt: ([^\n]+)\n(.*?)\n```", re.S)
ODD = re.compile(r"\[\^|<|~~|\\(?!\|)|!\[|\]\(|\]\[|\{|&#?\w+;|(?<![\w*])_\w|(?<!\*)\*(?!\*)")


class Unknown(ValueError):
    """Something in a document that this script can't turn into a page."""


# ---------- The words ----------
def slug(words, taken):
    """The anchor GitHub gives a heading, so that a link written for GitHub works here too."""
    base = re.sub(r"[^\w\- ]", "", re.sub(LINK, r"\1", words).replace("**", "").lower()).replace(" ", "-")
    name, count = base, 0
    while name in taken:
        count += 1
        name = f"{base}-{count}"
    taken.append(name)
    return name


def own_menu(text):
    """True for a line that only links elsewhere: a document's menu, or its table of contents. The site has its own."""
    part = rf"(?:\*\*[^*]+\*\*|{LINK})"          # in bold, the page the reader is on
    return bool(re.search(LINK, text)) and bool(re.fullmatch(rf"(?:- )?{part}(?: · {part})*", text))


def own_menus(lines):
    """The numbers of the lines, among those before the first section, that make a menu: lines of links one after the other, with nothing else around them."""
    found, run = set(), []
    for line, t in enumerate([*lines, ""], 1):
        if t.strip():
            run.append((line, t))
            continue
        if run and all(own_menu(words) for _, words in run) and sum(len(re.findall(LINK, words)) for _, words in run) > 1:
            found |= {number for number, _ in run}
        run = []
    return found


def linked(text, line, link):
    """A line with its links pointed at the site. Refuses a mark that GitHub and Zensical may not read the same way."""
    plain = re.sub(CODE, "", re.sub(f"{LINK}|{CODE}", lambda m: m[1] or "", text))
    if "`" in plain or "![" in re.sub(CODE, "", text) or ODD.search(plain) or plain.count("**") % 2:
        raise Unknown(f"line {line}: unknown mark in {text.strip()[:70]!r}")
    row = text.startswith("|")
    # Zensical shows the backslash of a \| that is inside code: there, a bar never ends a cell.
    return re.sub(f"{LINK}|({CODE})", lambda m: f"[{m[1]}]({link(m[2], line)})" if m[1] else m[3].replace("\\|", "|") if row else m[3], text)


def prepare(text, link=lambda address, line: address):
    """A released document as (Markdown for Zensical, its anchors): no menu of its own, GitHub's anchors, lists indented by four."""
    lines = text.splitlines()
    menus = own_menus(lines[:next((i for i, t in enumerate(lines) if t.startswith("## ")), len(lines))])
    out, anchors, lists, fence, running, columns, last = [], [], [], None, {}, 0, None          # running: at each level where a list goes on, whether it is numbered
    for line, t in enumerate(lines, 1):
        indent = len(t) - len(t.lstrip(" "))
        if fence is not None:
            if t.strip() and indent < fence:
                raise Unknown(f"line {line}: code that leaves its block")
            out.append(" " * 4 * len(lists) + t[fence:])
            if t.strip() == "```":
                fence = None
            continue
        if not t.strip():
            out.append("")
            continue
        if line in menus:
            continue
        beside, item, depth = bool(out and out[-1]), ITEM.match(t), len(lists)
        while lists and indent < lists[-1]:
            lists.pop()
        if "\t" in t or indent != (lists[-1] if lists else 0):
            raise Unknown(f"line {line}: indented under nothing")
        level, words = len(lists), t[indent:]
        pad, running = " " * 4 * level, {k: v for k, v in running.items() if k < level or item and k == level}
        kind = "code" if FENCE.match(t) else "item" if item else "heading" if re.match(r"#{1,4} ", words) else "table" if words.startswith("|") else "text"
        if beside and (kind == "text" and (last in ("item", "table") or last == "text" and level) or kind == "table" and last in ("text", "item")):
            raise Unknown(f"line {line}: it runs into the line before it: {words[:60]!r}")
        if level and kind in ("heading", "table"):
            raise Unknown(f"line {line}: a {kind} in a list")
        goes_on = beside and kind == last and kind in ("item", "table", "text") and not (kind == "item" and level < depth - 1)
        if beside and not goes_on:
            out.append("")                       # GitHub tells two blocks apart without an empty line, and sees where an inner list ends; Zensical doesn't always
        last = kind
        if kind == "code":
            fence = indent
            out.append(pad + words)
        elif kind == "item":
            rest, numbered = t[item.end():], item[2][0].isdigit()
            if re.match(r"\[[ xX]\] |[-*+] |\d+[.)] ", rest) or running.get(level, numbered) != numbered:
                raise Unknown(f"line {line}: unknown item {words[:60]!r}")
            if numbered and level not in running and item[2] != "1.":
                raise Unknown(f"line {line}: a list that doesn't start at 1")
            running[level] = numbered
            out.append(f"{pad}{item[2]} {linked(rest, line, link)}")
            lists.append(item.end())
        elif kind == "heading":
            anchor = slug(words.lstrip("# "), anchors)
            out.append(f"{linked(words, line, link)} {{#{anchor}}}")
        elif kind == "table":
            if any("|" in code.replace("\\|", "") for code in re.findall(CODE, words)):
                raise Unknown(f"line {line}: in a table, a bar inside code needs a backslash")
            bars = re.sub(r"\\\||`[^`]*`", "", words).count("|")
            columns = columns if goes_on else bars
            if bars != columns:
                raise Unknown(f"line {line}: {bars - 1} cells in a table of {columns - 1}")
            out.append(linked(words, line, link))
        elif re.match(r"\d+\) |[#>=]|\[TOC\]|(-+|\*{3,}|_{3,}|~{3,}.*)$|\[[^\]]+\]:", words):
            raise Unknown(f"line {line}: unknown block {words[:60]!r}")
        else:
            out.append(pad + linked(words, line, link))
    if fence is not None:
        raise Unknown(f"line {len(lines)}: code that doesn't end")
    if not out or not out[0].startswith("# "):
        raise Unknown("line 1: a document starts with its title")
    return "\n".join(out) + "\n", anchors


def linker(name, anchors):
    """The function that turns an address written in docs/<name>.md into its place on the site."""
    def link(address, line):
        if address.startswith("https://"):
            return address
        path, _, section = address.partition("#")
        page = path.removesuffix(".md") if path else name
        if page not in anchors and page not in BY_HAND:
            raise Unknown(f"line {line}: {address} has no page on the site")
        if section and section not in anchors.get(page, ()):
            raise Unknown(f"line {line}: {address}: no such section")
        return address
    return link


def released(path):
    """A file of the plugin, as released."""
    return subprocess.run(["git", "show", f"origin/main:{path}"], cwd=HERE, capture_output=True, text=True, encoding="utf-8", check=True).stdout


def documents(read):
    """The Guide and the Reference, {name: Markdown for Zensical}."""
    version = json.loads(read(".claude-plugin/plugin.json"))["version"]
    texts, made = {name: read(f"docs/{name}.md") for name in MADE}, {}
    try:
        anchors = {}
        for name, text in texts.items():
            anchors[name] = prepare(text)[1]
        for name, text in texts.items():
            title, rest = prepare(text, linker(name, anchors))[0].split("\n", 1)
            words = re.sub(r"^# | \{#.*\}$", "", title)
            made[name] = f'---\ntitle: {json.dumps(words)}\ndescription: {json.dumps(MADE[name], ensure_ascii=False)}\n---\n\n{title}\n\nThis page describes Lodestar {version}.\n{rest}'
    except Unknown as problem:
        raise Unknown(f"docs/{name}.md, {problem}") from None
    return made


# ---------- The diagrams ----------
def pinned(name, url, sha256):
    """A file from elsewhere, downloaded once and refused unless its SHA-256 is the pinned one."""
    path = CACHE / name
    if not path.is_file():
        CACHE.mkdir(parents=True, exist_ok=True)
        print(f"Downloading {url}", file=sys.stderr)
        partial = path.with_name(name + ".partial")
        urllib.request.urlretrieve(url, partial)
        partial.replace(path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
        path.unlink()
        sys.exit(f"{name} doesn't have the pinned checksum: removed. Run again to download it.")
    return path


def seal(text, theme):
    """What a drawing was made from. It stays the same on every computer, when the drawing itself follows Chrome's fonts."""
    return hashlib.sha256(json.dumps([text, THEMES[theme], FONT, STYLE, MERMAID, MERMAID_SHA256]).encode()).hexdigest()[:16]


def stale():
    """The drawings to make, [(name, text, theme)]."""
    found = [(name, text, theme) for page in sorted(BY_HAND) for name, _, text in DIAGRAM.findall((SOURCE / "docs" / f"{page}.md").read_text(encoding="utf-8")) for theme in THEMES]
    def old(name, text, theme):
        path = DRAWN / f"{name}-{theme}.svg"
        return not path.is_file() or not path.read_text(encoding="utf-8").endswith(f"<!-- {seal(text, theme)} -->\n")
    return [d for d in found if old(*d)]


def mermaid():
    """The pinned Mermaid, downloaded when it isn't there yet."""
    return pinned(f"mermaid-{MERMAID}.min.js", f"https://unpkg.com/mermaid@{MERMAID}/dist/mermaid.min.js", MERMAID_SHA256)


def draw(wanted):
    """Draws these diagrams with Mermaid, in Chrome."""
    sys.path.insert(0, str(HERE / "tests"))
    import chrome
    DRAWN.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        shutil.copy(mermaid(), pathlib.Path(folder, "mermaid.js"))
        pathlib.Path(folder, "index.html").write_text('<!doctype html><meta charset="utf-8"><body><script src="mermaid.js"></script>')
        url, stop = chrome.serve(folder)
        browser = chrome.Browser()
        try:
            page = browser.open(url, width=1000, height=800)
            page.until("window.mermaid")
            for name, text, theme in wanted:
                settings = {"startOnLoad": False, "theme": "base", "htmlLabels": False, "deterministicIds": True, "fontFamily": FONT, "themeCSS": STYLE,
                            "themeVariables": {**THEMES[theme], "fontFamily": FONT, "fontSize": "16px"},
                            "flowchart": {"htmlLabels": False, "nodeSpacing": 24, "rankSpacing": 34, "padding": 10, "useMaxWidth": False}}
                svg = page.js(f"mermaid.initialize({json.dumps(settings)}); mermaid.render('{name}', {json.dumps(text)}).then(made => made.svg)")
                (DRAWN / f"{name}-{theme}.svg").write_text(f"{svg}\n<!-- {seal(text, theme)} -->\n", encoding="utf-8")
        finally:
            browser.close()
            stop()


def shown(match):
    """A diagram's text as its two pictures, one for each theme."""
    name, words, _ = match.groups()
    width, height = re.search(r'viewBox="\S+ \S+ (\S+) (\S+)"', (DRAWN / f"{name}-light.svg").read_text(encoding="utf-8")).groups()
    size = f'width="{float(width):.0f}" height="{float(height):.0f}"'
    return "\n".join(f"![{words}](diagrams/{name}-{theme}.svg#only-{theme}){{ {size} }}" for theme in THEMES)


# ---------- The pages ----------
def zensical():
    """The pinned Zensical, installed when it isn't there yet."""
    wanted = SOURCE / "requirements.txt"
    folder = CACHE / f"zensical-{hashlib.sha256(wanted.read_bytes()).hexdigest()[:12]}-py{sys.version_info[0]}.{sys.version_info[1]}"
    program = folder / "bin" / "zensical"
    if not (folder / "ready").is_file():
        print(f"Installing Zensical in {folder}", file=sys.stderr)
        subprocess.run([sys.executable, "-m", "venv", "--clear", str(folder)], check=True)
        subprocess.run([str(folder / "bin" / "python"), "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--require-hashes", "--only-binary", ":all:", "-r", str(wanted)], check=True)
        (folder / "ready").touch()
    return str(program)


def labelled(match):
    """A table that still reads as one when a narrow screen shows its rows as blocks: with its roles, and the names of three columns or more."""
    table = match[0]
    names = [html.unescape(re.sub(r"<[^>]+>", "", n)).strip() for n in re.findall(r"<th\b[^>]*>(.*?)</th>", table, re.S)]
    def row(found):
        at = iter(range(len(names)))
        def cell(_):
            i = next(at)
            return '<td role="cell"' + (f' data-name="{html.escape(names[i])}"' if i and len(names) > 2 else "")
        return re.sub(r"<td\b", cell, found[0])
    table = re.sub(r"<tr\b.*?</tr>", row, table, flags=re.S)
    for tag, role in (("table", "table"), ("thead", "rowgroup"), ("tbody", "rowgroup"), ("tr", "row"), ("th", "columnheader")):
        table = re.sub(rf"<{tag}\b", f'<{tag} role="{role}"', table)
    return table


def build(made, folder):
    """Builds the four pages in `folder`, from the Guide and the Reference given; returns where they are."""
    folder = pathlib.Path(folder)
    shutil.copy(SOURCE / "zensical.toml", folder)
    shutil.copytree(SOURCE / "theme", folder / "theme")
    shutil.copytree(SOURCE / "docs", folder / "pages")
    for name in BY_HAND:
        path = folder / "pages" / f"{name}.md"
        path.write_text(DIAGRAM.sub(shown, re.sub(r"<!-- source: .*? -->\n", "", path.read_text(encoding="utf-8"))), encoding="utf-8")
    for name, text in made.items():
        (folder / "pages" / f"{name}.md").write_text(text, encoding="utf-8")
    done = subprocess.run([zensical(), "build"], cwd=folder, capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "HOME": str(pathlib.Path.home()), "NO_COLOR": "1", "LANG": "C.UTF-8"})
    if done.returncode:
        raise Unknown(re.sub(r"\x1b\[[0-9;]*m", "", done.stdout + done.stderr))
    site = folder / "site"
    for path in [p for pattern in UNUSED for p in site.glob(pattern)]:
        shutil.rmtree(path) if path.is_dir() else path.unlink()
    for path in site.glob("*.html"):
        text = re.sub(r"<table\b.*?</table>", labelled, path.read_text(encoding="utf-8"), flags=re.S)
        text = text.replace("/lodestar/docs/index.html", "/lodestar/docs/")          # the address the site gives everywhere else
        # The template shows which page this is by its colour: say it too.
        path.write_text(re.sub(r'(<a [^>]*class="md-nav__link md-nav__link--active")', r'\1 aria-current="page"', text), encoding="utf-8")
    return site


def files(folder):
    """{path: bytes} of everything in a folder."""
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(pathlib.Path(folder).rglob("*")) if p.is_file()}


def main():
    check = "--check" in sys.argv[1:]
    try:
        wanted = stale()
        if wanted and check:
            sys.exit(f"{', '.join(sorted({name for name, *_ in wanted}))}: this diagram changed since it was drawn. Run python3 docs.py and commit the result.")
        if wanted:
            draw(wanted)
        mermaid()                                # its address still gives the pinned file, for the next drawing
        with tempfile.TemporaryDirectory() as folder:
            site = build(documents(released), folder)
            fresh, old = files(site), files(BUILT)
            if check:
                changed = sorted(p for p in fresh.keys() | old.keys() if fresh.get(p) != old.get(p))
                if changed:
                    sys.exit(f"{', '.join(changed)}: not what the documents on main and src/ give. Run python3 docs.py and commit the result.")
                print("The documentation matches its sources.")
            else:
                shutil.rmtree(BUILT, ignore_errors=True)
                shutil.copytree(site, BUILT)
    except (Unknown, subprocess.CalledProcessError) as problem:
        sys.exit(getattr(problem, "stderr", None) or str(problem))


if __name__ == "__main__":
    main()
