"""Behaviour flow: INTENT.md read as the task's single source of truth.

Imported lazily by intent.py (never at its top level), so a task in the criteria flow never depends on this
file, and a missing or broken copy makes the behaviour flow's check fail with a reason instead of crashing a hook.
Standard library only, Python 3.9.
"""
import ast, fnmatch, json, re, subprocess
from pathlib import Path, PurePosixPath

SIZES = ("S", "M", "L")
STATUSES = ("active", "done")
FLOWS = ("behaviours", "criteria")
HEADERS = ("flow", "size", "status", "spec")
HEADER = re.compile(r"^(Flow|Size|Status|Spec):[ \t]*(.*?)\s*$", re.I)
SECTION = re.compile(r"^##[ \t]+(.+?)\s*$")
ITEM = re.compile(r"^[-*]\s+")
BEHAVIOUR = re.compile(r"^[-*]\s+(B\d+)(\s*\(critical\))?:\s*(.+)$")
COMMAND = re.compile(r"`([^`\n]+)`")
GIVEN_WHEN_THEN = re.compile(r"\bgiven\b.*\bwhen\b.*\bthen\b", re.I | re.S)


def _blank_fences(text):
    """Lines inside ``` fences become empty (line count kept): a quoted heading or item is not part of the intent."""
    out, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            out.append("")
        else:
            out.append("" if fenced else line)
    return out


def _header_lines(lines):
    """(index, key, value) for each header line: at the start of a line, before the first `##` heading."""
    found = []
    for i, line in enumerate(lines):
        if SECTION.match(line):
            break
        m = HEADER.match(line)
        if m:
            found.append((i, m.group(1).lower(), m.group(2)))
    return found


def _sections(lines):
    """{lowercased heading: [its lines]} for the `##` sections (a deeper heading stays inside its section)."""
    out, current = {}, None
    for line in lines:
        m = SECTION.match(line)
        if m:
            current = m.group(1).strip().lower()
            out.setdefault(current, [])
        elif re.match(r"^#[ \t]", line):
            current = None
        elif current is not None:
            out[current].append(line)
    return out


def parse_intent(text):
    """INTENT.md in the behaviour flow, read into one structure. Never raises on content: what is wrong goes to
    "errors" (any error blocks the finish) or "warnings" (shown, never blocking)."""
    lines = _blank_fences(text)
    errors, warnings = [], []
    head = {}
    for _, key, value in _header_lines(lines):
        if key in head:
            errors.append(f"the header line {key.capitalize()}: appears more than once")
        head[key] = value
    flow = head.get("flow", "").lower() or None
    if flow is not None and flow not in FLOWS:
        errors.append(f"unknown Flow {head['flow']!r} (use behaviours or criteria)")
    size = head.get("size", "").upper()
    if size not in SIZES:
        errors.append("no Size: line (use S, M or L)" if not size else
                      f"unknown Size {head['size']!r} (use S, M or L)")
    status = head.get("status", "active").lower() or "active"
    if status not in STATUSES:
        errors.append(f"unknown Status {head['status']!r} (use active or done)")
    spec = head.get("spec") or None

    sections = _sections(lines)
    behaviours = []
    if "behaviours" not in sections:
        errors.append("no ## Behaviours section: list the behaviours as `- B1: Given …, when …, then …`")
    else:
        seen = set()
        for line in sections["behaviours"]:
            if not ITEM.match(line):
                continue   # prose between items is allowed; continuation lines are indented
            m = BEHAVIOUR.match(line.rstrip())
            if not m:
                errors.append(f"malformed behaviour item (expected `- B1: Given …, when …, then …`): {line.strip()[:80]}")
                continue
            bid, critical, body = m.group(1), bool(m.group(2)), m.group(3).strip()
            if bid in seen:
                errors.append(f"duplicate behaviour id {bid}")
            seen.add(bid)
            if not GIVEN_WHEN_THEN.search(body):
                warnings.append(f"INTENT.md: {bid} doesn't read as Given …, when …, then …")
            behaviours.append({"id": bid, "text": body, "critical": critical})
        if not behaviours and not any("malformed" in e for e in errors):
            errors.append("the ## Behaviours section is empty: list at least one behaviour")

    checks = []
    if "checks" not in sections:
        warnings.append("INTENT.md: no ## Checks section (the commands that must exit 0, in backticks)")
    else:
        for line in sections["checks"]:
            if ITEM.match(line):
                checks += [c.strip() for c in COMMAND.findall(line) if c.strip()]
        if not checks:
            warnings.append("INTENT.md: ## Checks names no command in backticks")
    return {"flow": flow, "size": size, "status": status, "spec": spec, "behaviours": behaviours,
            "checks": checks, "errors": errors, "warnings": warnings}


def requirements_text(text):
    """INTENT.md without its Status: header line: the requirements' fingerprint, so closing a task (Status: done)
    is not a new requirement and keeps the verdict."""
    lines = text.splitlines(keepends=True)
    drop = {i for i, key, _ in _header_lines(_blank_fences(text)) if key == "status"}
    return "".join(line for i, line in enumerate(lines) if i not in drop)


# ---------------------------------------------------------------- test map and coverage
MAP_NAME = "test-map.json"
TEST_PATTERNS = ("test_*.py", "*_test.*", "*.test.*", "*.spec.*")
TEST_DIRS = ("tests", "test", "__tests__")
WORK_PREFIX = ".claude/work/"


def contains_id(text, bid):
    """True when text names the behaviour id on its own: B1 is not found in B10, xB1 or B1_."""
    return re.search(r"(?<![A-Za-z0-9_])" + re.escape(bid) + r"(?![A-Za-z0-9_])", text) is not None


def _repo_path(rel):
    """True for a relative path that stays inside the repository (no absolute path, no `..` part)."""
    p = PurePosixPath(rel)
    return bool(rel) and not p.is_absolute() and ".." not in p.parts and "\\" not in rel


def _map_shape_error(tmap):
    """Why the parsed map doesn't have the expected shape, or None. Each entry: "behaviours" a list of ids,
    "command" a string, "targets" an object of id -> "path::function", "supporting" a boolean."""
    if not isinstance(tmap, dict):
        return "it must be a JSON object mapping each test file to its entry"
    for rel, entry in tmap.items():
        if not _repo_path(rel):
            return f"{rel!r} is not a path relative to the repository"
        if not isinstance(entry, dict):
            return f"the entry for {rel} must be an object"
        bids = entry.get("behaviours", [])
        if not isinstance(bids, list) or not all(isinstance(b, str) for b in bids):
            return f"\"behaviours\" of {rel} must be a list of ids like [\"B1\"]"
        if not isinstance(entry.get("command", ""), str):
            return f"\"command\" of {rel} must be a string"
        targets = entry.get("targets", {})
        if not isinstance(targets, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                    for k, v in targets.items()):
            return f"\"targets\" of {rel} must map ids to \"path.py::function\" strings"
        if not isinstance(entry.get("supporting", False), bool):
            return f"\"supporting\" of {rel} must be true or false"
    return None


def load_map(work):
    """(map, None) or (None, why): the working folder's test-map.json. Missing, unreadable, invalid JSON or the
    wrong shape all give a reason, and the reason blocks the finish (never read as "nothing to cover")."""
    path = Path(work) / MAP_NAME
    if not path.exists() and not path.is_symlink():
        return None, (f"no {MAP_NAME} yet: map each test file to the behaviour ids it covers "
                      "(helpers as \"supporting\")")
    try:
        text = path.read_text()
    except (OSError, UnicodeDecodeError) as e:
        return None, f"{MAP_NAME} can't be read ({type(e).__name__})"
    try:
        tmap = json.loads(text)
    except ValueError as e:
        return None, f"{MAP_NAME} is not valid JSON ({e})"
    why = _map_shape_error(tmap)
    if why:
        return None, f"{MAP_NAME} is invalid: {why}"
    return tmap, None


def _defined(tree, name):
    """True when the parsed module defines `name`: a top-level function or class, or `Class.method` (nested
    classes too). Only definitions count, not assignments or imports."""
    scope = tree.body
    parts = name.split(".")
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        kinds = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef) if last else (ast.ClassDef,)
        node = next((n for n in scope if isinstance(n, kinds) and n.name == part), None)
        if node is None:
            return False
        scope = getattr(node, "body", [])
    return True


def target_problem(root, target):
    """(problem, note) for a critical behaviour's target "path::function": a missing file, function or malformed
    target is a problem; an existing non-Python file is a note (no mutation testing for it)."""
    path, sep, func = target.partition("::")
    if not sep or not path or not func or not _repo_path(path):
        return f"target {target} is not `path::function`", None
    f = Path(root) / path
    if not f.is_file():
        return f"target {target}: {path} doesn't exist", None
    if not path.endswith(".py"):
        return None, f"target {target} is not Python: no mutation testing for it"
    try:
        tree = ast.parse(f.read_text())
    except (OSError, UnicodeDecodeError, SyntaxError, ValueError) as e:
        return f"target {target}: {path} can't be parsed ({type(e).__name__})", None
    if not _defined(tree, func):
        return f"target {target}: {path} defines no {func}", None
    return None, None


def coverage_report(root, intent, tmap):
    """(problems, notes) for the behaviours against the map. Problems: a behaviour no file covers, a listed file
    that is missing or unreadable, a file lacking an id it claims, an id INTENT.md doesn't have, an entry with no
    behaviour that isn't "supporting" (or a supporting one that claims behaviours), and a critical behaviour whose
    target is malformed or missing. Notes: a critical behaviour with no target, or a non-Python one."""
    problems, notes = [], []
    root = Path(root)
    behaviours = {b["id"]: b for b in intent.get("behaviours", [])}
    claimed = set()
    for rel in sorted(tmap):
        entry = tmap[rel]
        bids = entry.get("behaviours", [])
        supporting = entry.get("supporting", False)
        claimed.update(bids)
        if supporting and bids:
            problems.append(f"{rel} is mapped as supporting but claims {', '.join(bids)}: a supporting file "
                            "claims no behaviour")
        elif not supporting and not bids:
            problems.append(f"{rel} claims no behaviour in {MAP_NAME}: list its ids, or mark it "
                            "\"supporting\": true")
        unknown = [b for b in bids if b not in behaviours]
        if unknown:
            problems.append(f"{rel} claims {', '.join(unknown)}, which INTENT.md doesn't have")
        f = root / rel
        if not f.is_file():
            problems.append(f"test file listed in {MAP_NAME} is missing: {rel}")
            continue
        try:
            text = f.read_text(errors="replace")
        except OSError as e:
            problems.append(f"test file {rel} can't be read ({type(e).__name__})")
            continue
        lacking = [b for b in bids if not contains_id(text, b)]
        if lacking:
            problems.append(f"{rel} doesn't contain {', '.join(lacking)}, which {MAP_NAME} says it covers")
        if supporting:
            continue
        targets = entry.get("targets", {})
        for bid in bids:
            if bid not in behaviours or not behaviours[bid].get("critical"):
                continue
            if bid not in targets:
                notes.append(f"critical {bid} in {rel} has no target (`path.py::function`): no mutation testing")
                continue
            problem, note = target_problem(root, targets[bid])
            if problem:
                problems.append(f"critical {bid} in {rel}: {problem}")
            if note:
                notes.append(f"critical {bid} in {rel}: {note}")
    for bid in behaviours:
        if bid not in claimed:
            problems.append(f"{bid} has no test file in {MAP_NAME}")
    return problems, notes


def coverage_problems(root, intent, tmap):
    """The coverage problems alone (coverage_report without its notes)."""
    return coverage_report(root, intent, tmap)[0]


# ---------------------------------------------------------------- test guard
def is_test_path(rel):
    """True for a path that looks like a test: its name matches TEST_PATTERNS, or a part of it (a folder, or the
    name itself) is one of TEST_DIRS."""
    parts = PurePosixPath(rel).parts
    if not parts:
        return False
    return any(fnmatch.fnmatchcase(parts[-1], p) for p in TEST_PATTERNS) or any(p in TEST_DIRS for p in parts)


def _git(root, *args):
    """git's stdout, or None when it fails."""
    r = subprocess.run(["git", *args], cwd=str(root), capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def _z(out):
    return [x for x in (out or "").split("\0") if x]


def _guarded(rel):
    """A path the guard looks at: a test-looking file outside the working folder (git-ignored there anyway, but
    never trusted to be)."""
    return not rel.startswith(WORK_PREFIX) and is_test_path(rel)


def changed_tests(root, base):
    """(added_or_changed, deleted, note): the test-looking files that differ between the branch's start and the
    working tree, untracked ones included. The start is `git merge-base HEAD <base>`; with no base branch or no
    merge-base it is the root commit, and with no commit at all every test file counts as added (note says how
    it compared). Raises RuntimeError when git can't answer: the caller fails safe."""
    untracked = _git(root, "ls-files", "-o", "--exclude-standard", "-z")
    if untracked is None:
        raise RuntimeError("git can't list the untracked files")
    if _git(root, "rev-parse", "-q", "--verify", "HEAD^{commit}") is None:
        tracked = _git(root, "ls-files", "-c", "-z") or ""
        files = sorted({p for p in _z(tracked) + _z(untracked) if _guarded(p)})
        return files, [], "no commit yet: every test file counts as added"
    start, note = None, None
    if base:
        start = (_git(root, "merge-base", "HEAD", base) or "").strip() or None
    if start is None:
        roots = (_git(root, "rev-list", "--max-parents=0", "HEAD") or "").split()
        if not roots:
            raise RuntimeError("git can't find the root commit")
        start = roots[-1]
        why = f"no merge-base with {base}" if base else "no base branch (origin's default, main or master)"
        note = f"{why}: test files compared with the root commit {start[:7]}"
    diff = _git(root, "diff", "--name-status", "--no-renames", "-z", start, "--")
    if diff is None:
        raise RuntimeError(f"git can't compare the working tree with {start[:7]}")
    fields = _z(diff)
    changed, deleted = set(), set()
    for status, rel in zip(fields[0::2], fields[1::2]):
        if _guarded(rel):
            (deleted if status.startswith("D") else changed).add(rel)
    changed.update(p for p in _z(untracked) if _guarded(p))
    return sorted(changed), sorted(deleted - changed), note


def guard_problems(root, base, tmap):
    """(problems, notes) of the test guard: every added or changed test file must be in the map (helpers as
    "supporting"); each deleted test file is named for the evaluator to judge. Fails safe: when git can't say
    what changed, that is a problem, never a pass."""
    try:
        changed, deleted, note = changed_tests(root, base)
    except Exception as e:
        return [f"test guard can't tell which test files changed: {type(e).__name__}: {e}"], []
    problems = [f"changed test file not in {MAP_NAME}: {rel} (map the behaviours it covers, or mark it "
                "\"supporting\")" for rel in changed if rel not in tmap]
    notes = ([note] if note else []) + [f"deleted test file: {rel} (the evaluator must judge it)" for rel in deleted]
    return problems, notes
