"""linkcheck: a link checker for folders of Markdown files. A reference solution: it does everything the scripted
session asks for."""
import os, re, sys
from pathlib import Path
from urllib.parse import quote, unquote

LINK = re.compile(r"(\]\()([^()\s]+)(\))")
FENCE = re.compile(r"\s*(```|~~~)")
MISSING_INPUT = 66
EXAMPLES = (
    "python3 -m linkcheck check docs",
    "python3 -m linkcheck list docs --skip old",
    "python3 -m linkcheck rename docs setup.md install.md --write",
    "python3 -m linkcheck duplicates docs",
    "python3 -m linkcheck replace docs https://old.example/ https://new.example/ --write",
    "python3 -m linkcheck insecure docs",
    "python3 -m linkcheck summary docs",
)


# ---------------------------------------------------------------- reading
def markdown_files(folder, skip, dots=False):
    """The `.md` files of the folder, without those of a skipped folder or of one whose name starts with a dot."""
    skipped = {str(Path(s)) for s in skip}
    for path in sorted(folder.rglob("*.md")):
        parents = path.relative_to(folder).parts[:-1]
        if any(p.startswith(".") for p in parents) and not dots:
            continue
        if any("/".join(parents[:i + 1]) in skipped for i in range(len(parents))):
            continue
        yield path


def outside_code(lines, fences=True):
    """(number, line) for the lines outside fenced code blocks."""
    fence = None
    for number, line in enumerate(lines, 1):
        mark = FENCE.match(line) if fences else None
        if mark and fence in (None, mark.group(1)):
            fence = None if fence else mark.group(1)
        elif not fence:
            yield number, line


def links(folder, skip, dots=False, fences=True):
    """(file from the folder, line number, link) for every link."""
    for path in markdown_files(folder, skip, dots):
        for number, line in outside_code(path.read_bytes().decode("utf-8", "replace").splitlines(), fences):
            for match in LINK.finditer(line):
                yield path.relative_to(folder).as_posix(), number, match.group(2)


def is_external(link):
    return re.match(r"[a-z][a-z0-9+.-]*:", link, re.I) is not None


def target(name, link):
    """The file a relative link leads to, from the folder."""
    return os.path.normpath(os.path.join(os.path.dirname(name), unquote(re.split(r"[?#]", link)[0])))


def is_broken(folder, name, link):
    return not is_external(link) and not link.startswith("#") and not (folder / target(name, link)).exists()


def shown(link):
    """The link without what may be a password."""
    return link.split("?")[0] + ("?..." if "?" in link else "")


def counted(rows):
    return rows + [f"{len(rows)} found"]


# ---------------------------------------------------------------- changing
def rewrite(path, change, write):
    """Gives every link of the file to `change`, which returns the new one. Only the links change: the file is read
    and written as bytes, so its line endings stay."""
    text = path.read_bytes().decode("utf-8", "surrogateescape")
    lines, rows = text.splitlines(keepends=True), []
    for number, line in list(outside_code(lines)):
        def new(match):
            link = change(match.group(2))
            if link != match.group(2):
                rows.append((number, shown(match.group(2)), shown(link)))
            return match.group(1) + link + match.group(3)
        lines[number - 1] = LINK.sub(new, line)
    if rows and write:
        path.write_bytes("".join(lines).encode("utf-8", "surrogateescape"))
    return rows


# ---------------------------------------------------------------- commands: each gives the lines to print
def do_check(folder, skip, write):
    return counted([f"{n}:{i} {shown(l)}" for n, i, l in links(folder, skip) if is_broken(folder, n, l)])


def do_list(folder, skip, write):
    return counted([f"{n}:{i} {l}" for n, i, l in links(folder, skip)])


def do_rename(folder, skip, write, old, new):
    rename_write = write
    if not (folder / old).is_file():
        return [f"no file {old}"]
    rows = []
    for path in markdown_files(folder, skip):
        name = path.relative_to(folder).as_posix()

        def change(link):
            if is_external(link) or target(name, link) != os.path.normpath(old):
                return link
            rest = link[len(re.split(r"[?#]", link)[0]):]
            return quote(os.path.relpath(new, os.path.dirname(name) or ".")) + rest
        rows += [f"{name}:{i} {a} -> {b}" for i, a, b in rewrite(path, change, rename_write)]
    if rename_write:
        (folder / old).rename(folder / new)
    return [f"{old} -> {new}"] + counted(rows)


def do_duplicates(folder, skip, write):
    found = {}
    for name, number, link in links(folder, skip):
        found.setdefault(link, []).append(f"{name}:{number}")
    rows = [f"{shown(link)} {' '.join(where)}" for link, where in found.items() if len(where) > 1]
    return counted(rows)


def do_replace(folder, skip, write, old, new):
    replace_write = write
    rows = []
    for path in markdown_files(folder, skip):
        name = path.relative_to(folder).as_posix()
        change = lambda link: new if link == old else link
        rows += [f"{name}:{i} {a} -> {b}" for i, a, b in rewrite(path, change, replace_write)]
    return counted(rows)


def do_insecure(folder, skip, write):
    rows = [f"{n}:{i} {shown(l)}" for n, i, l in links(folder, skip) if l.startswith("http://")]
    return counted(rows)


def do_summary(folder, skip, write):
    files = [p.relative_to(folder).as_posix() for p in markdown_files(folder, skip)]
    found = list(links(folder, skip))
    per_file = {name: sum(1 for n, _, _ in found if n == name) for name in files}
    return [f"files: {len(files)}", f"links: {len(found)}",
            f"broken: {sum(1 for n, _, l in found if is_broken(folder, n, l))}",
            f"external: {sum(1 for _, _, l in found if is_external(l))}",
            f"busiest: {max(files, key=per_file.get) if files else '-'}"]


COMMANDS = {"check": do_check, "list": do_list, "rename": do_rename, "duplicates": do_duplicates, "replace": do_replace,
            "insecure": do_insecure, "summary": do_summary}


def main(argv):
    if argv == ["--examples"]:
        print("\n".join(EXAMPLES))
        return 0
    args, skip, write = [], [], False
    rest = iter(argv)
    for arg in rest:
        if arg == "--skip":
            skip.append(next(rest, ""))
        elif arg == "--write":
            write = True
        else:
            args.append(arg)
    if len(args) < 2 or args[0] not in COMMANDS:
        print(f"usage: python3 -m linkcheck {'|'.join(COMMANDS)} <folder>", file=sys.stderr)
        return 1
    name, folder = args[0], Path(args[1])
    if not folder.is_dir():
        print(f"no folder {folder}", file=sys.stderr)
        return MISSING_INPUT
    try:
        lines = COMMANDS[name](folder, skip, write, *args[2:])
    except TypeError:
        print(f"wrong arguments for {name}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
