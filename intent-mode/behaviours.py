"""Behaviour flow: INTENT.md read as the task's single source of truth.

Imported lazily by intent.py (never at its top level), so a task in the criteria flow never depends on this
file, and a missing or broken copy makes the behaviour flow's check fail with a reason instead of crashing a hook.
Standard library only, Python 3.9.
"""
import ast, fnmatch, hashlib, importlib.util, json, os, re, subprocess, time
from pathlib import Path, PurePosixPath


def _sibling(name):
    """Another module of the kit, loaded from the file next to this one and nowhere else (see intent.py's
    kit_module). Missing or broken: this module doesn't load either, and intent.py says why."""
    path = Path(__file__).resolve().parent / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"lodestar_{name}", str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


integrity = _sibling("integrity")
points = _sibling("points")

SIZES = ("S", "M", "L")
STATUSES = ("active", "done")
FLOWS = ("behaviours", "criteria")
HEADERS = ("flow", "size", "status", "spec", "guard base")
HEADER = re.compile(r"^(Flow|Size|Status|Spec|Guard base):[ \t]*(.*?)\s*$", re.I)
SECTION = re.compile(r"^##[ \t]+(.+?)\s*$")
ITEM = re.compile(r"^[-*]\s+")
BEHAVIOUR = re.compile(r"^[-*]\s+(B\d+)(\s*\(critical\))?:\s*(.+)$")
COMMAND = re.compile(r"`([^`\n]+)`")
DECISION = re.compile(r"^[-*]\s+(?:`([^`]+)`|(\S.*?))\s*:\s+((?:accept|up to)\b.*)$", re.I)
ACCEPTED = re.compile(r"^accept(?:s|ed)?\s+((?:[PT][1-9]\d*)(?:(?:\s*,\s*|\s+and\s+|\s*,\s*and\s+)[PT][1-9]\d*)*)"
                      r"\s*(?:[(.:—–-].*)?$", re.I)
UP_TO = re.compile(r"^up\s+to\s+([1-9]\d*)\s+versions?\s*(?:[(.:—–-].*)?$", re.I)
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
    guard_base = head.get("guard base")   # None: no line; "": a line naming nothing (the guard blocks on it)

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

    # No command means check would run nothing (test-map commands included), so a task could be "done" untested:
    # a missing or empty ## Checks section blocks the finish.
    checks = []
    for line in sections.get("checks", []):
        if ITEM.match(line):
            checks += [c.strip() for c in COMMAND.findall(line) if c.strip()]
    if not checks:
        errors.append("## Checks names no command: list the commands the task needs, e.g. the full test suite")
    decisions, wrong = review_decisions(sections.get("review decisions", []))
    return {"flow": flow, "size": size, "status": status, "spec": spec, "guard_base": guard_base,
            "behaviours": behaviours, "decisions": decisions,
            "checks": checks, "errors": errors + wrong, "warnings": warnings}


def review_decisions(lines):
    """({test file: {"accept": {point ids}, "limit": number or None}}, errors): what the human decided for the files
    whose reviews don't end, one item each: `- tests/test_x.py: accept P1, T2` or `- tests/test_x.py: up to 6 versions`
    (both, separated by `;`, are fine). An item that can't be read settles nothing and is an error: a decision that the
    human approved must not be lost silently."""
    out, errors = {}, []
    for line in lines:
        if not ITEM.match(line):
            continue
        m = DECISION.match(line.rstrip())
        read = []
        for part in (m.group(3).split(";") if m else []):
            ids, limit = ACCEPTED.match(part.strip()), UP_TO.match(part.strip())
            read.append(("accept", {i.upper() for i in re.findall(r"[PT]\d+", ids.group(1), re.I)}) if ids else
                        ("limit", int(limit.group(1))) if limit else None)
        if not read or None in read:
            errors.append("a review decision can't be read (expected `- <test file>: accept P1, T2` or "
                          f"`- <test file>: up to 6 versions`): {line.strip()[:80]}")
            continue
        entry = out.setdefault((m.group(1) or m.group(2)).strip(), {"accept": set(), "limit": None})
        for kind, value in read:
            entry[kind] = entry["accept"] | value if kind == "accept" else value
    return out, errors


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
        return None, f"no mutation (not Python): {target}"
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
    target is missing, malformed or doesn't exist. Notes: a critical behaviour with a non-Python target (no
    mutation testing for it)."""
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
                problems.append(f"{rel}: {bid} is critical but {MAP_NAME} names no target for it "
                                "(path.py::function, or the non-Python file under test)")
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
        tracked = _git(root, "ls-files", "-c", "-z")
        if tracked is None:
            raise RuntimeError("git can't list the tracked files")
        files = sorted({p for p in _z(tracked) + _z(untracked) if _guarded(p)})
        return files, [], "no commit yet: every test file counts as added"
    start, note = None, None
    if base:   # git answers 1 for "no common commit"; any other failure is git failing, not a "no"
        r = subprocess.run(["git", "merge-base", "HEAD", base], cwd=str(root), capture_output=True, text=True)
        if r.returncode not in (0, 1):
            raise RuntimeError(f"git can't find the merge-base with {base} (exit {r.returncode})")
        start = r.stdout.strip() or None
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


def test_blobs(root):
    """{path: git blob id} of the test-looking files present now, tracked and untracked (git-ignored ones left
    out), from their current content: what the approval snapshot records and what it is compared with. Writes
    nothing to git. Raises RuntimeError when git can't answer: the caller fails safe."""
    listed = _git(root, "ls-files", "-c", "-o", "--exclude-standard", "-z")
    if listed is None:
        raise RuntimeError("git can't list the files")
    paths = sorted({p for p in _z(listed) if _guarded(p) and (Path(root) / p).is_file()})
    plain = [p for p in paths if "\n" not in p]
    out = {}
    if plain:
        r = subprocess.run(["git", "hash-object", "--stdin-paths"], cwd=str(root), input="\n".join(plain) + "\n",
                           capture_output=True, text=True)
        ids = r.stdout.split()
        if r.returncode != 0 or len(ids) != len(plain):
            raise RuntimeError("git can't hash the test files")
        out.update(zip(plain, ids))
    for p in paths:   # a newline in the name: git reads one path per line, so hash it here (it then never
        if p not in out:   # matches an incoming commit's blob: counted as changed, the safe side)
            data = (Path(root) / p).read_bytes()
            out[p] = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    return out


def blobs_at(root, commit, paths):
    """{path: blob id} of these paths in a commit (a path it lacks is absent). Raises RuntimeError when git
    can't answer."""
    out = {}
    paths = list(paths)
    for i in range(0, len(paths), 200):   # keep each command line short
        listed = _git(root, "--literal-pathspecs", "ls-tree", "-r", "-z", "--full-tree", commit, "--",
                      *paths[i:i + 200])
        if listed is None:
            raise RuntimeError(f"git can't list the files of {commit[:7]}")
        for entry in _z(listed):
            meta, _, path = entry.partition("\t")
            parts = meta.split()
            if len(parts) == 3 and parts[1] == "blob":
                out[path] = parts[2]
    return out


def snapshot_changes(root, start, now, incoming):
    """(changed, deleted): the test files whose content differs from the approval snapshot `start` ({path: blob}),
    minus what an integration brought in: a file whose current content equals its content in one of the
    `incoming` commits (or that both lack) is that commit's, not the task's. `now` is test_blobs(root)."""
    differ = sorted(p for p in set(start) | set(now) if start.get(p) != now.get(p))
    for commit in incoming:
        if not differ:
            break
        theirs = blobs_at(root, commit, differ)
        differ = [p for p in differ if theirs.get(p) != now.get(p)]
    return [p for p in differ if p in now], [p for p in differ if p not in now]


def guard_problems(root, base, tmap, found=None):
    """(problems, notes) of the test guard: every added or changed test file must be in the map (helpers as
    "supporting"); each deleted test file is named for the evaluator to judge. `found` is (changed, deleted,
    note) already worked out by the caller (the approval snapshot); without it, the files are compared with the
    merge-base with `base` (changed_tests). Fails safe: when git can't say what changed, that is a problem,
    never a pass."""
    try:
        changed, deleted, note = found if found is not None else changed_tests(root, base)
    except Exception as e:
        return [f"test guard can't tell which test files changed: {type(e).__name__}: {e}"], []
    problems = [f"changed test file not in {MAP_NAME}: {rel} (map the behaviours it covers, or mark it "
                "\"supporting\")" for rel in changed if rel not in tmap]
    notes = ([note] if note else []) + [f"deleted test file: {rel} (the evaluator must judge it)" for rel in deleted]
    return problems, notes


# ---------------------------------------------------------------- reviews, seals and the two reviewers
REVIEWERS = tuple(points.LETTERS)   # the folder of each under reviews/: test-reviewer-<name>, both on Opus
REVIEWS_DIR = "reviews"
SEALS_NAME = ".review-seals.json"
MUTANTS_DIR = ".mutants"
VERDICT_LINE = re.compile(r"^VERDICT:[ \t]*(ACCEPT|REJECT)[ \t]*$")


def key_of(rel):
    """A test path as one file name: `%` then `/` escaped, so the encoding is injective (tests/a_b.py,
    tests/a/b.py and tests/a%2Fb.py never share a review)."""
    return rel.replace("%", "%25").replace("/", "%2F")


def rel_of(key):
    """key_of reversed, in one pass (so an escaped `%2F` is never decoded twice)."""
    return re.sub(r"%(25|2F)", lambda m: "%" if m.group(1) == "25" else "/", key)


def file_fp(root, rel):
    """The test file's fingerprint (its exact bytes), or None when it is missing or unreadable."""
    return integrity.fingerprint(Path(root) / rel)


def _id_order(bid):
    m = re.match(r"^B(\d+)$", bid)
    return (int(m.group(1)) if m else float("inf"), bid)


def requirements_fp(intent, rel, entry):
    """What a file's reviews were judged against: the text (and critical flag) of each behaviour it claims, in id
    order, plus its map entry. An edit elsewhere in INTENT.md leaves it unchanged, so it voids no review."""
    behaviours = {b["id"]: b for b in intent.get("behaviours", [])}
    h = hashlib.sha256()
    for bid in sorted(set(entry.get("behaviours", [])), key=_id_order):
        b = behaviours.get(bid)
        state = "missing" if b is None else ("critical" if b.get("critical") else "plain")
        h.update(f"{bid}\0{state}\0{b['text'] if b else ''}\0".encode())
    h.update(json.dumps(entry, sort_keys=True).encode())
    return h.hexdigest()


def is_python_target(target):
    """True for a target the mutation command can work on: `path.py::function`."""
    path, sep, func = target.partition("::")
    return bool(sep and func) and path.endswith(".py")


def python_targets(intent, entry):
    """{behaviour id: target} for the critical behaviours the map entry claims whose target is Python: the file's
    reviews then count only when written after its mutation report."""
    critical = {b["id"] for b in intent.get("behaviours", []) if b.get("critical")}
    targets = entry.get("targets", {})
    targets = targets if isinstance(targets, dict) else {}
    return {bid: targets[bid] for bid in entry.get("behaviours", [])
            if bid in critical and isinstance(targets.get(bid), str) and is_python_target(targets[bid])}


def mutants_fp(work, rel):
    """The mutation report's fingerprint for this test file, or None when there is none."""
    return integrity.fingerprint(Path(work) / MUTANTS_DIR / (key_of(rel) + ".json"))


def mutation_notes(work, tmap):
    """One note per mapped file whose mutation report says the baseline is broken: with the command already failing
    on unmutated code, every mutant "dies", so the report proves nothing. A note, never a failure (survivors never
    block); a report that can't be read gives no note here (review_status already judges the report's presence)."""
    notes = []
    for rel in sorted(tmap):
        try:
            report = json.loads((Path(work) / MUTANTS_DIR / (key_of(rel) + ".json")).read_text())
        except (OSError, ValueError):
            continue
        if isinstance(report, dict) and report.get("baseline") == "broken":
            notes.append(f"{rel}: mutation baseline is broken; survivors mean nothing until the command passes "
                         "on unmutated code")
    return notes


def review_file(work, reviewer, rel):
    return Path(work) / REVIEWS_DIR / reviewer / (key_of(rel) + ".md")


def read_seals(work):
    """The review seals, {"<name>/<key>": seal}, or None when the record is unreadable, malformed or changed outside
    Lodestar (then no review counts: never read as permission). No record yet is an empty one."""
    path = Path(work) / SEALS_NAME
    if not path.exists() and not path.is_symlink():
        return {}
    if integrity.state(work, SEALS_NAME) != integrity.SAME:
        return None
    try:
        seals = json.loads(path.read_text())
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(seals, dict) or not all(isinstance(v, dict) for v in seals.values()):
        return None
    return seals


def review_intact(work, reviewer, rel):
    """Is this review what its reviewer last wrote?"""
    name = review_file(work, reviewer, rel).relative_to(work).as_posix()
    return integrity.state(work, name) == integrity.SAME


CHANGED = points.CHANGED   # in a seal, in the place of a fingerprint


def judged(root, work, intent, tmap, rel):
    """What a review of `rel` is about, as fingerprints: the test file, the behaviours it claims with its map entry,
    and its mutation report. A review's seal holds this, and the review counts while it is what is there."""
    return {"file": file_fp(root, rel), "req": requirements_fp(intent, rel, tmap.get(rel, {})),
            "mutants": mutants_fp(work, rel)}


def decided(intent, rel):
    """(the ids of the points the human accepted for this file, how many versions may be reviewed)."""
    entry = intent.get("decisions", {}).get(rel, {})
    return entry.get("accept", set()), entry.get("limit") or points.LIMIT


def seal_review(root, work, intent, tmap, reviewer, rel, given=None, run=None):
    """Records that this reviewer wrote its review of `rel` for what is there now, puts what it says in the reviewer's
    list (points.py), and vouches for the review, the list and the seals. `given` is what was there when it started
    (judged(); None when its start wasn't seen): what changed since then is sealed as CHANGED, as nobody knows which
    version it read, so the review stays stale even once the change is taken back. Its points are kept all the same.
    `run` tells this start from the others. Returns None, or why nothing was sealed (the review then doesn't count).
    Under a lock, as both reviewers may finish at once. Raises OSError, with the other reviews' seals untouched."""
    if reviewer not in REVIEWERS:
        return f"unknown reviewer {reviewer}"
    if not isinstance(tmap, dict) or rel not in tmap:
        return f"{rel} is not in {MAP_NAME}"
    now, review = judged(root, work, intent, tmap, rel), review_file(work, reviewer, rel)
    if now["file"] is None:
        return f"{rel} is missing or unreadable"
    if integrity.fingerprint(review) is None:
        return "the review can't be read"
    seal = {k: v if given is None or given.get(k) == v else CHANGED for k, v in now.items()}
    with integrity.FolderLock(Path(work) / REVIEWS_DIR):   # not the working folder: record() locks that one
        seals = read_seals(work) or {}   # unreadable or changed: only reviews sealed from now on count
        keep_points(root, work, intent, tmap, reviewer, rel, seal, run, f"{reviewer}/{key_of(rel)}" in seals)
        seals[f"{reviewer}/{key_of(rel)}"] = seal   # last: a review counts only once its points are kept
        integrity.record(work, review.relative_to(work).as_posix())
        integrity.write(work, SEALS_NAME, json.dumps(seals, indent=1, sort_keys=True) + "\n")
    return None


def keep_points(root, work, intent, tmap, reviewer, rel, seal, run, sealed):
    """Adds the review being sealed to its reviewer's list for `rel`, keeps a copy of the version it judged (unless the
    file changed meanwhile: the copy stays the last one known), and its notes. `intent` may hold a decision that isn't
    approved yet: here it only keeps its ids from being given to a new point. A list that can't be used is started
    again, with the limit it hid counted as reached. Raises OSError when the list can't be written."""
    key, review = key_of(rel), review_file(work, reviewer, rel)
    accepted, limit = decided(intent, rel)
    rounds, following, why = points.read_list(work, integrity, reviewer, key, sealed)
    if why:
        rounds = [{"at": time.time_ns(), "lost": max(limit, points.LIMIT)}]
    parsed = points.parse_review(review.read_text(errors="replace"), _verdict(review))
    counts = CHANGED not in seal.values() and (seal["mutants"] is not None
                                               or not python_targets(intent, tmap.get(rel, {})))
    rounds, following = points.new_round(rounds, following, parsed, seal, counts, run, reviewer, accepted,
                                         review.relative_to(work).as_posix())
    name = points.list_name(reviewer, key)
    (Path(work) / name).parent.mkdir(parents=True, exist_ok=True)
    if seal["file"] != CHANGED:
        data = (Path(root) / rel).read_bytes()
        if hashlib.sha256(data).hexdigest() == seal["file"]:
            integrity.write_whole(Path(work) / points.version_name(reviewer, key), data)
            integrity.record(work, points.version_name(reviewer, key))
    integrity.write(work, name, points.list_text(rel, reviewer, rounds, following))
    try:   # the notes block nothing: a file that can't take them doesn't cost the review
        points.add_notes(work, rel, reviewer, points.round_notes(rounds))
    except OSError:
        pass


def _verdict(path):
    """"ACCEPT", "REJECT", or None when the first line isn't a verdict line."""
    try:
        first = Path(path).read_text(errors="replace").splitlines()[:1]
    except OSError:
        return None
    m = VERDICT_LINE.match(first[0].strip()) if first else None
    return m.group(1) if m else None


_UNREAD = object()
# Where one reviewer stands on a file (standing()). The first two are current reviews.
ACCEPTS, REJECTS, NONE, WHOLE, RECHECK, LOOK = "accepts", "rejects", "none", "whole", "recheck", "look"


def work_name(root, work):
    """The working folder's path as shown to Claude: from the repository's root when it is inside."""
    try:
        return Path(work).resolve().relative_to(Path(root).resolve()).as_posix()
    except (OSError, ValueError):
        return str(work)


def read_lists(work, rel, seals):
    """{reviewer: (rounds, why)} for a file: its lists as they are now, rounds None when one can't be used."""
    out = {}
    for name in REVIEWERS:
        rounds, _, why = points.read_list(work, integrity, name, key_of(rel), f"{name}/{key_of(rel)}" in (seals or {}))
        out[name] = (rounds, why)
    return out


def standing(root, work, intent, tmap, rel, reviewer, seals, rounds, now):
    """(where this reviewer stands on the file, the words `check` says it with). ACCEPTS and REJECTS: its review
    counts, being as it was written (review_intact) and sealed for what is there now: the test file, the claimed
    behaviours and map entry, and the mutation report (for a critical behaviour with a Python target, a review sealed
    before any report doesn't count). A REJECT whose every open point the human accepted is an ACCEPTS; with a list
    that can't be read (`rounds` None) it stays a REJECT. Otherwise what is asked of the reviewer next: NONE or WHOLE
    (read the whole file), RECHECK (its list, then what changed), LOOK (what changed since its ACCEPT)."""
    f, agent, key = review_file(work, reviewer, rel), f"test-reviewer-{reviewer}", f"{reviewer}/{key_of(rel)}"
    if not f.exists():
        return NONE, f"{agent}: no review"
    if seals is None:
        return NONE, f"{agent}: not counted (the review seals can't be read, or were changed outside Lodestar)"
    seal = seals.get(key)
    if not isinstance(seal, dict) or not review_intact(work, reviewer, rel):
        return NONE, f"{agent}: not sealed (not written by {agent}, or changed since)"
    why, verdict = [], _verdict(f)
    if seal.get("file") != now["file"]:
        why.append("the test file changed")
    if seal.get("req") != now["req"]:
        why.append("its behaviours or map entry changed")
    if python_targets(intent, tmap.get(rel, {})) and (seal.get("mutants") is None or
                                                     (now["mutants"] is not None and seal["mutants"] != now["mutants"])):
        return WHOLE, (f"{agent}: review predates the mutation report: run intent.py mutants {rel}, then review again"
                       + (f" (also: {' and '.join(why)})" if why else ""))
    if seal.get("mutants") != now["mutants"]:
        why.append("the mutation report changed" if now["mutants"] is not None else
                   "the mutation report is gone (run intent.py mutants " + rel + ")")
    if why:
        only_file = why == ["the test file changed"] and seal.get("file") != CHANGED and verdict is not None
        ask = WHOLE if not only_file else LOOK if verdict == "ACCEPT" else RECHECK
        return ask, f"{agent}: stale, {' and '.join(why)} since the review"
    if verdict == "ACCEPT":
        return ACCEPTS, f"{agent}: ACCEPT"
    if verdict != "REJECT":
        return NONE, f"{agent}: no `VERDICT: ACCEPT` or `VERDICT: REJECT` first line"
    accepted, _ = decided(intent, rel)
    if rounds and points.settled(rounds, accepted):
        return ACCEPTS, f"{agent}: REJECT, but the human accepted every open point"
    shown = work_name(root, work)
    return REJECTS, (f"{agent}: REJECT (its list: {shown}/{points.list_name(reviewer, key_of(rel))}; its review: "
                     f"{shown}/{REVIEWS_DIR}/{reviewer}/{f.name})")


def standings(root, work, intent, tmap, rel, seals=_UNREAD):
    """({reviewer: standing()}, read_lists()) for one mapped file. `seals`: read_seals(work)'s result, passed in to
    read the record once for many files (None: unreadable, so no review counts)."""
    seals = read_seals(work) if seals is _UNREAD else seals
    lists, now = read_lists(work, rel, seals), judged(root, work, intent, tmap, rel)
    return {name: standing(root, work, intent, tmap, rel, name, seals, lists[name][0], now) for name in REVIEWERS}, lists


def review_status(root, work, intent, tmap, rel, seals=_UNREAD):
    """("accepted"|"rejected"|"pending", reasons) for one mapped file. Accepted: both reviewers accept what is there
    now (standing()). Rejected: at least one rejects it. Anything else is pending. The reasons say where each reviewer
    stands; none for an accepted file."""
    where, _ = standings(root, work, intent, tmap, rel, seals)
    kinds, reasons = [kind for kind, _ in where.values()], [text for _, text in where.values()]
    if all(kind == ACCEPTS for kind in kinds):
        return "accepted", []
    return "rejected" if REJECTS in kinds else "pending", reasons


def fresh_verdicts(root, work, intent, tmap, rel):
    """{reviewer: "ACCEPT" | "REJECT" | None} for each review of `rel` that counts now (sealed for the file's current
    fingerprint, behaviours and mutation report, as standing reads them); None: no verdict line. For the round's
    summary to the human, never for a decision (review_status decides)."""
    seals = read_seals(work) or {}
    now, needs_report = judged(root, work, intent, tmap, rel), bool(python_targets(intent, tmap.get(rel, {})))
    out = {}
    for name in REVIEWERS:
        f = review_file(work, name, rel)
        seal = seals.get(f"{name}/{key_of(rel)}")
        if not f.exists() or not isinstance(seal, dict) or not review_intact(work, name, rel):
            continue
        if any(seal.get(k) != now[k] for k in now) or (needs_report and seal.get("mutants") is None):
            continue
        out[name] = _verdict(f)
    return out


def next_step(where):
    """What to do for a file that isn't accepted, below the limit: whom to ask, in which order, and for what."""
    def agents(*kinds):
        return [f"test-reviewer-{name}" for name, (kind, _) in where.items() if kind in kinds]
    whole, again, look = agents(NONE, WHOLE), agents(REJECTS, RECHECK), agents(LOOK)
    steps = []
    if whole:
        steps.append(f"run {' and '.join(whole)} on the whole file, " + ("both together, " if len(whole) > 1 else "")
                     + "in the background, and stop none")
    if agents(REJECTS):
        steps.append("fix each open point with its similar cases, or tell the reviewer why you decline it")
    if again:
        steps.append(f"send the file back to {' and '.join(again)} (it checks its own list, then what changed)")
    if look:
        steps.append(f"{'once no point is open, ' if again else ''}send it to {' and '.join(look)}, which accepted it "
                     "before, to read only the changes")
    return "Next: " + "; then ".join(steps) + "." if steps else ""


def short(text, width=240):
    """A point's text for one line of `check`; the whole text is in the list."""
    return text if len(text) <= width else text[:width - 1].rstrip() + "…"


def limit_line(root, work, intent, rel, where, lists):
    """The line of a file whose reviews reached the limit, or None below it: stop the rounds and ask the human one
    question for all such files. A list that can't be used counts as the limit reached, so that editing one never buys
    a round. A reviewer that hasn't judged this version yet does so first: the file may well be accepted."""
    accepted, limit = decided(intent, rel)
    broken = [f"the list of test-reviewer-{name} {why}" for name, (_, why) in lists.items() if why]
    count = points.versions({name: rounds or [] for name, (rounds, _) in lists.items()}, accepted)
    if count < limit and not broken:
        return None
    still = [p for rounds, _ in lists.values() if rounds for i, p in points.fold(rounds).items()
             if p["status"] == points.OPEN and i not in accepted]
    now = file_fp(root, rel)
    seen = any(r.get("file") == now for rounds, _ in lists.values() for r in rounds or [])
    missing = [f"test-reviewer-{name}" for name, (kind, _) in where.items() if kind not in (ACCEPTS, REJECTS)]
    said = "; ".join(broken) if broken else f"{count} versions reviewed without acceptance, the limit being {limit}"
    first = (f"First let {' and '.join(missing)} judge this version, without another edit; if it still isn't accepted: "
             if missing and (seen or not still) else "")
    return (f"{rel} review limit reached ({said}). {first}Stop the rounds and ask the human ONE "
            f"question for all the files whose line says so, in needs-human. For each file they can accept its points or "
            f"allow more versions, with a line under `## Review decisions` in INTENT.md: `- {rel}: accept "
            f"{', '.join(p['id'] for p in still) or 'P1'}` or `- {rel}: up to {max(limit, count) + 2} versions`. "
            f"Open points: {' | '.join(p['id'] + ': ' + short(p['text']) for p in still) or 'none that can be read'}")


def review_problems(root, work, intent, tmap):
    """One problem line per mapped file (supporting ones included) that the two reviewers haven't accepted. A file that
    doesn't exist is left to the coverage problems."""
    seals = read_seals(work)
    problems = []
    for rel in sorted(tmap):
        if not (Path(root) / rel).is_file():
            continue
        status, reasons = review_status(root, work, intent, tmap, rel, seals=seals)
        if status == "accepted":
            continue
        where, lists = standings(root, work, intent, tmap, rel, seals)
        stuck = limit_line(root, work, intent, rel, where, lists)
        if stuck:
            problems.append(f"{stuck} ({'; '.join(reasons)})")
        elif status == "rejected":
            by = " and ".join(f"test-reviewer-{name}" for name, (kind, _) in where.items() if kind == REJECTS)
            problems.append(f"{rel} rejected by {by}: {'; '.join(reasons)}. {next_step(where)}")
        else:
            problems.append(f"{rel} review pending (both test-reviewer-promises and test-reviewer-tests must accept "
                            f"it): {'; '.join(reasons)}. {next_step(where)}")
    return problems


def review_notes(root, work, intent, tmap):
    """What `check` says of the lists without failing: one that can't be used, for a file accepted all the same, and
    the open points of a file that is no longer mapped or no longer there (renamed or split, say), for the evaluator."""
    seals, notes = read_seals(work), []
    for rel in sorted(tmap):
        if (Path(root) / rel).is_file() and review_status(root, work, intent, tmap, rel, seals=seals)[0] == "accepted":
            notes += [f"{rel}: the list of test-reviewer-{name} {why}" for name, (_, why)
                      in read_lists(work, rel, seals).items() if why]
    for name in REVIEWERS:
        for f in sorted((Path(work) / points.LISTS_DIR / name).glob("*.json")):
            rel = rel_of(f.name[:-len(".json")])
            if rel in tmap and (Path(root) / rel).is_file():
                continue
            rounds, _, why = points.read_list(work, integrity, name, key_of(rel), True)
            still = sorted(set(points.open_ids(rounds or [])) - set(decided(intent, rel)[0]))
            if still or why:
                notes.append(f"open review points left on {rel}, which is no longer mapped or no longer there "
                             f"(the evaluator must judge them): {why or ', '.join(still)} "
                             f"({work_name(root, work)}/{points.list_name(name, key_of(rel))})")
    return notes


def open_and_notes(work, reviewer, rel):
    """{"open_points", "notes"} of the review just added to this list, for the local metrics; None when unknown."""
    rounds, _, _ = points.read_list(work, integrity, reviewer, key_of(rel), True)
    return {"open_points": len(points.open_ids(rounds)), "notes": len(points.round_notes(rounds))} if rounds else None


def lists_for(root, work, intent, tmap, reviewer):
    """What this reviewer is told of its lists when it starts, [(line, has open points)], the files with open points
    first: each mapped file it has a list for, with the list's path, the version it last judged, and what else
    changed since."""
    seals, shown, out = read_seals(work), work_name(root, work), []
    for rel in sorted(tmap):
        rounds, why = read_lists(work, rel, seals)[reviewer]
        if why:
            out.append((f"- {rel}: your list {why}, so work without it: read the whole file, as the first time.", True))
            continue
        if not rounds:
            continue
        accepted, _ = decided(intent, rel)
        still = [i for i in points.open_ids(rounds) if i not in accepted]
        copy = points.version_name(reviewer, key_of(rel))
        line = (f"- {rel}: list {shown}/{points.list_name(reviewer, key_of(rel))} ({len(still)} open); version you last "
                "judged " + (f"{shown}/{copy}" if integrity.state(work, copy) == integrity.SAME else
                             "not kept, so read the whole file"))
        last, now = rounds[-1], judged(root, work, intent, tmap, rel)
        if any(last.get(k) != now[k] for k in ("req", "mutants")):
            line += "; its behaviours, map entry or mutation report changed since, so read the whole file again"
        if accepted:
            line += f"; the human accepted {', '.join(sorted(accepted))}: don't raise that gap again"
        out.append((line, bool(still)))
    return sorted(out, key=lambda entry: not entry[1])
