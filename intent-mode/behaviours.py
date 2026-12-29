"""Behaviour flow: INTENT.md read as the task's single source of truth.

Imported lazily by intent.py (never at its top level), so a task in the criteria flow never depends on this
file, and a missing or broken copy makes the behaviour flow's check fail with a reason instead of crashing a hook.
Standard library only, Python 3.9.
"""
import ast, fnmatch, hashlib, importlib.util, json, os, re, subprocess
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

SIZES = ("S", "M", "L")
STATUSES = ("active", "done")
FLOWS = ("behaviours", "criteria")
HEADERS = ("flow", "size", "status", "spec", "guard base")
HEADER = re.compile(r"^(Flow|Size|Status|Spec|Guard base):[ \t]*(.*?)\s*$", re.I)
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
    return {"flow": flow, "size": size, "status": status, "spec": spec, "guard_base": guard_base,
            "behaviours": behaviours,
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


# ---------------------------------------------------------------- reviews, seals and the quorum
REVIEW_MODELS = ("haiku", "sonnet", "opus")
REVIEWS_DIR = "reviews"
SEALS_NAME = ".review-seals.json"
MUTANTS_DIR = ".mutants"
QUORUM = 2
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


def review_file(work, model, rel):
    return Path(work) / REVIEWS_DIR / model / (key_of(rel) + ".md")


def read_seals(work):
    """The review seals, {"<model>/<key>": seal}, or None when the record is unreadable, malformed or changed outside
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


def review_intact(work, model, rel):
    """Is this review what its reviewer last wrote?"""
    name = review_file(work, model, rel).relative_to(work).as_posix()
    return integrity.state(work, name) == integrity.SAME


CHANGED = "changed while its reviewer worked"   # in a seal, in the place of a fingerprint: it matches none


def judged(root, work, intent, tmap, rel):
    """What a review of `rel` is about, as fingerprints: the test file, the behaviours it claims with its map entry,
    and its mutation report. A review's seal holds this, and the review counts while it is what is there."""
    return {"file": file_fp(root, rel), "req": requirements_fp(intent, rel, tmap.get(rel, {})),
            "mutants": mutants_fp(work, rel)}


def seal_review(root, work, intent, tmap, model, rel, given=None):
    """Records that reviewer `model` wrote its review of `rel` for what is there now, and vouches for the review and
    the seals. `given` is what was there when it started (judged(); None when its start wasn't seen): what changed
    since then is sealed as CHANGED, as nobody knows which version it read, so the review stays stale even once the
    change is taken back. Returns None, or why nothing was sealed (the review then doesn't count). Under a lock, as
    three reviewers may finish at once. Raises OSError, with the other reviews' seals untouched."""
    if model not in REVIEW_MODELS:
        return f"unknown reviewer model {model}"
    if not isinstance(tmap, dict) or rel not in tmap:
        return f"{rel} is not in {MAP_NAME}"
    now, review = judged(root, work, intent, tmap, rel), review_file(work, model, rel)
    if now["file"] is None:
        return f"{rel} is missing or unreadable"
    if integrity.fingerprint(review) is None:
        return "the review can't be read"
    with integrity.FolderLock(Path(work) / REVIEWS_DIR):   # not the working folder: record() locks that one
        seals = read_seals(work) or {}   # unreadable or changed: only reviews sealed from now on count
        seals[f"{model}/{key_of(rel)}"] = {k: v if given is None or given.get(k) == v else CHANGED
                                           for k, v in now.items()}
        integrity.record(work, review.relative_to(work).as_posix())
        integrity.write(work, SEALS_NAME, json.dumps(seals, indent=1, sort_keys=True) + "\n")
    return None


def _verdict(path):
    """"ACCEPT", "REJECT", or None when the first line isn't a verdict line."""
    try:
        first = Path(path).read_text(errors="replace").splitlines()[:1]
    except OSError:
        return None
    m = VERDICT_LINE.match(first[0].strip()) if first else None
    return m.group(1) if m else None


_UNREAD = object()


def review_status(root, work, intent, tmap, rel, seals=_UNREAD):
    """("accepted"|"rejected"|"pending", reasons) for one mapped file. A review counts only while it is as its
    reviewer wrote it (review_intact) and its seal matches now on every field: the test file, the claimed
    behaviours and map entry, and the mutation report; for a file claiming a critical behaviour with a Python target, a review sealed before any
    report (or against an older one) doesn't count. 2 fresh ACCEPTs: accepted. 2 fresh REJECTs: rejected, the reasons being the review paths.
    Anything else is pending, the reasons naming each missing or stale review. `seals`: read_seals(work)'s result,
    passed in to read the record once for many files (None: unreadable, so no review counts)."""
    if seals is _UNREAD:
        seals = read_seals(work)
    entry, now = tmap.get(rel, {}), judged(root, work, intent, tmap, rel)
    # A file claiming a critical behaviour with a Python target: a review counts only when written after the
    # mutation report it was sealed with (the reviewer saw the survivors), and while that report is the current one.
    needs_report = bool(python_targets(intent, entry))
    predates = f"review predates the mutation report: run intent.py mutants {rel}, then review again"
    try:
        work_rel = Path(work).resolve().relative_to(Path(root).resolve()).as_posix()
    except (OSError, ValueError):
        work_rel = str(work)
    accepts, rejects, others = [], [], []
    for model in REVIEW_MODELS:
        f = review_file(work, model, rel)
        if not f.exists():
            others.append(f"{model}: no review")
            continue
        if seals is None:
            others.append(f"{model}: not counted (the review seals can't be read, or were changed outside Lodestar)")
            continue
        seal = seals.get(f"{model}/{key_of(rel)}")
        if not isinstance(seal, dict) or not review_intact(work, model, rel):
            others.append(f"{model}: not sealed (not written by test-reviewer-{model}, or changed since)")
            continue
        why = []
        if seal.get("file") != now["file"]:
            why.append("the test file changed")
        if seal.get("req") != now["req"]:
            why.append("its behaviours or map entry changed")
        if needs_report and (seal.get("mutants") is None or
                             (now["mutants"] is not None and seal.get("mutants") != now["mutants"])):
            others.append(f"{model}: {predates}" + (f" (also: {' and '.join(why)})" if why else ""))
            continue
        if seal.get("mutants") != now["mutants"]:
            why.append("the mutation report changed" if now["mutants"] is not None else
                       "the mutation report is gone (run intent.py mutants " + rel + ")")
        if why:
            others.append(f"{model}: stale, {' and '.join(why)} since the review")
            continue
        verdict = _verdict(f)
        if verdict == "ACCEPT":
            accepts.append(model)
        elif verdict == "REJECT":
            rejects.append((model, f"{work_rel}/{REVIEWS_DIR}/{model}/{f.name}"))
        else:
            others.append(f"{model}: no `VERDICT: ACCEPT` or `VERDICT: REJECT` first line")
    if len(accepts) >= QUORUM:
        return "accepted", []
    if len(rejects) >= QUORUM:
        return "rejected", [shown for _, shown in rejects]
    counted = [f"{m}: ACCEPT" for m in accepts] + [f"{m}: REJECT" for m, _ in rejects]
    return "pending", counted + others


def fresh_verdicts(root, work, intent, tmap, rel):
    """{model: "ACCEPT" | "REJECT" | None} for each review of `rel` that counts now (sealed for the file's current
    fingerprint, behaviours and mutation report, as review_status reads them); None: no verdict line. For the
    round's summary to the human, never for a decision (review_status decides)."""
    seals = read_seals(work) or {}
    now, needs_report = judged(root, work, intent, tmap, rel), bool(python_targets(intent, tmap.get(rel, {})))
    out = {}
    for model in REVIEW_MODELS:
        f = review_file(work, model, rel)
        seal = seals.get(f"{model}/{key_of(rel)}")
        if not f.exists() or not isinstance(seal, dict) or not review_intact(work, model, rel):
            continue
        if any(seal.get(k) != now[k] for k in now) or (needs_report and seal.get("mutants") is None):
            continue
        out[model] = _verdict(f)
    return out


def review_problems(root, work, intent, tmap):
    """One problem line per mapped file (supporting ones included) that the quorum hasn't accepted. A file that
    doesn't exist is left to the coverage problems."""
    seals = read_seals(work)
    problems = []
    for rel in sorted(tmap):
        if not (Path(root) / rel).is_file():
            continue
        status, reasons = review_status(root, work, intent, tmap, rel, seals=seals)
        if status == "rejected":
            problems.append(f"{rel} rejected by {len(reasons)} reviewers: read the findings in "
                            f"{', '.join(reasons)}, fix the tests, then have them reviewed again")
        elif status == "pending":
            problems.append(f"{rel} review pending (2 of 3 fresh ACCEPTs needed: run the test-reviewer agents "
                            f"on it): {'; '.join(reasons)}")
    return problems
