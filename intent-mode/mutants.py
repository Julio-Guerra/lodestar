"""Behaviour flow: ast mutation of the Python code under test, as evidence for the test reviewers.

Run only by `intent.py mutants <test-file>`, a command, never by a hook. Each mutant changes one operator in one
target function; the test file's map command runs against it in a fresh temporary copy of the repository, never
in the working tree. The report goes to the working folder (`.mutants/<key>.json`, kit-only), written whole and
only once complete, so an interrupted, timed-out or crashing run leaves no partial report and an untouched tree.
The operator set is the research harness's (evals/behaviour_research.py). Standard library only, Python 3.9.
"""
import ast, copy, hashlib, json, os, shutil, signal, subprocess, tempfile
from pathlib import Path

MAX_PER_TARGET = 30
PER_MUTANT_TIMEOUT = int(os.environ.get("INTENT_MUTANT_TIMEOUT", "60"))
BASELINE_FACTOR = 5   # the unmutated run gets more room: a slow machine must not read as a broken baseline
WORK_PREFIX = ".claude/work/"

_CMP_SWAP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq,
             ast.NotEq: ast.Eq, ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is}
_BIN_SWAP = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Add, ast.Div: ast.Mult,
             ast.FloorDiv: ast.Mult, ast.Mod: ast.FloorDiv}


class MutantsError(Exception):
    """Why mutation can't run for this file (not mapped, unreadable intent...): the command exits 1."""


def max_per_target():
    """MAX_PER_TARGET, or INTENT_MUTANT_MAX when set to a positive number (tests keep their runs short)."""
    try:
        n = int(os.environ.get("INTENT_MUTANT_MAX", ""))
        return n if n > 0 else MAX_PER_TARGET
    except ValueError:
        return MAX_PER_TARGET


class _Mutator(ast.NodeTransformer):
    """Walks a function in a fixed order; counts mutation sites, and mutates the `target`-th one."""

    def __init__(self, target=None):
        self.target, self.i, self.desc = target, -1, None

    def _site(self, desc):
        self.i += 1
        if self.i == self.target:
            self.desc = desc
            return True
        return False

    def visit_Compare(self, node):
        for k, op in enumerate(node.ops):
            new = _CMP_SWAP.get(type(op))
            if new and self._site(f"{type(op).__name__}->{new.__name__}"):
                node.ops[k] = new()
        return self.generic_visit(node)

    def visit_BoolOp(self, node):
        new = ast.Or if isinstance(node.op, ast.And) else ast.And
        if self._site(f"{type(node.op).__name__}->{new.__name__}"):
            node.op = new()
        return self.generic_visit(node)

    def visit_UnaryOp(self, node):
        if isinstance(node.op, ast.Not) and self._site("drop not"):
            return self.generic_visit(node).operand
        return self.generic_visit(node)

    def visit_BinOp(self, node):
        new = _BIN_SWAP.get(type(node.op))
        if new and self._site(f"{type(node.op).__name__}->{new.__name__}"):
            node.op = new()
        return self.generic_visit(node)

    def visit_Constant(self, node):
        v = node.value
        if isinstance(v, bool):
            if self._site(f"{v}->{not v}"):
                return ast.copy_location(ast.Constant(value=not v), node)
        elif isinstance(v, (int, float)):
            if self._site(f"{v}->{v + 1}"):
                return ast.copy_location(ast.Constant(value=v + 1), node)
        elif isinstance(v, str):
            new = "" if v else "x"
            if self._site(f"{v[:12]!r}->{new!r}"):
                return ast.copy_location(ast.Constant(value=new), node)
        return node

    def visit_Call(self, node):
        f = node.func
        if isinstance(f, ast.Name) and f.id in ("min", "max"):
            new = "max" if f.id == "min" else "min"
            if self._site(f"{f.id}->{new}"):
                node.func = ast.copy_location(ast.Name(id=new, ctx=ast.Load()), f)
        elif isinstance(f, ast.Attribute) and self._site(f"drop .{f.attr}()"):
            return self.generic_visit(f).value          # x.method(...) -> x
        return self.generic_visit(node)

    def visit_Slice(self, node):
        for part in ("lower", "upper"):
            e = getattr(node, part)
            if e is not None and self._site(f"slice {part}+1"):
                setattr(node, part, ast.BinOp(left=e, op=ast.Add(), right=ast.Constant(value=1)))
        return self.generic_visit(node)

    def visit_JoinedStr(self, node):    # f-strings: their pieces are not mutated one by one
        return node

    def visit_Return(self, node):
        if node.value is not None and not (isinstance(node.value, ast.Constant) and node.value.value is None):
            if self._site("return None"):
                node.value = ast.Constant(value=None)
                return node
        return self.generic_visit(node)

    def visit_Expr(self, node):       # docstrings and bare strings carry no mutation site
        return node if isinstance(node.value, ast.Constant) else self.generic_visit(node)


def _find(tree, func):
    """The function node named `func` (`name` at the top level, or `Class.method`, nested classes too), or None."""
    scope, node = tree.body, None
    parts = func.split(".")
    for i, part in enumerate(parts):
        kinds = (ast.FunctionDef, ast.AsyncFunctionDef) if i == len(parts) - 1 else (ast.ClassDef,)
        node = next((n for n in scope if isinstance(n, kinds) and n.name == part), None)
        if node is None:
            return None
        scope = node.body
    return node


def mutate(source, func):
    """[(mutant id, description, full mutated source)] for the function `func` only, sampled evenly and
    deterministically down to the cap. Only that function is re-generated (ast.unparse) and spliced back, so the
    rest of the file keeps its exact text. A mutant that doesn't compile is left out."""
    tree = ast.parse(source)
    node = _find(tree, func)
    if node is None:
        return []
    lines = source.splitlines(keepends=True)
    counter = _Mutator()
    counter.visit(copy.deepcopy(node))
    start = min([d.lineno for d in node.decorator_list] + [node.lineno]) - 1
    indent = " " * node.col_offset
    out = []
    for i in range(counter.i + 1):
        m = _Mutator(i)
        new = m.visit(copy.deepcopy(node))
        ast.fix_missing_locations(new)
        body = "".join(indent + l + "\n" if l.strip() else "\n" for l in ast.unparse(new).splitlines())
        text = "".join(lines[:start]) + body + "".join(lines[node.end_lineno:])
        try:
            compile(text, "<mutant>", "exec")
        except SyntaxError:
            continue
        out.append((f"{func}#{i}", m.desc, text))
    limit = max_per_target()
    if len(out) > limit:
        idx = sorted({round(j * (len(out) - 1) / (limit - 1)) for j in range(limit)}) if limit > 1 else [0]
        out = [out[j] for j in idx]
    return out


def repo_files(root):
    """The repository's tracked and untracked (not ignored) files, relative, the working folder and bytecode left
    out. Raises MutantsError when git can't list them."""
    r = subprocess.run(["git", "ls-files", "-c", "-o", "--exclude-standard", "-z"], cwd=str(root),
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise MutantsError("git can't list the repository's files")
    out = []
    for rel in sorted({x for x in r.stdout.split("\0") if x}):
        parts = rel.split("/")
        if rel.startswith(WORK_PREFIX) or "__pycache__" in parts or rel.endswith(".pyc"):
            continue
        out.append(rel)
    return out


def _copy_tree(root, files, dest):
    """Copies the listed files (as they are now in the working tree) into dest. A listed file deleted from the
    tree is skipped; a symlink stays a symlink."""
    root, dest = Path(root), Path(dest)
    for rel in files:
        src = root / rel
        if not (src.exists() or src.is_symlink()) or src.is_dir():
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(src), str(target), follow_symlinks=False)


def _kill_group(proc):
    """Kills the command and everything it started (its own process group), then reaps it."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (AttributeError, OSError):
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.communicate(timeout=10)
    except Exception:
        pass


def run_command(command, cwd, timeout):
    """"passed", "failed" or "timeout" for the map's command run by the shell in cwd. A run past the timeout is
    killed with its whole process group."""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    kw = {"start_new_session": True} if hasattr(os, "killpg") else {}
    proc = subprocess.Popen(command, shell=True, cwd=str(cwd), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, **kw)
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        return "timeout"
    except BaseException:   # interrupted (Ctrl-C): its own session doesn't get the signal, so stop it here
        _kill_group(proc)
        raise
    return "passed" if code == 0 else "failed"


def _in_copy(root, files, command, timeout, path=None, text=None):
    """Runs the command in a fresh temporary copy of the repository, with `path` replaced by `text` when given.
    The copy is removed afterwards, whatever happens."""
    with tempfile.TemporaryDirectory(prefix="lodestar-mutant-") as tmp:
        _copy_tree(root, files, tmp)
        if path is not None:
            f = Path(tmp) / path
            if f.is_symlink():
                f.unlink()   # never write through a link into the working tree
            f.write_text(text)
        return run_command(command, tmp, timeout)


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def write_report(work, key, report):
    """Writes .mutants/<key>.json whole: a temp file in the same folder, then os.replace."""
    folder = Path(work) / ".mutants"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (key + ".json")
    tmp = folder / f".{key}.json.{os.getpid()}.tmp"
    try:
        tmp.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")
        os.replace(str(tmp), str(path))
    finally:
        if tmp.exists():
            tmp.unlink()
    return path


def run_mutants(ctx, rel_test, b):
    """Mutation report for one mapped test file, or None when it claims no critical behaviour with a Python target
    (nothing to mutate, no report written). `b` is the behaviours module. The report is deterministic (no time
    stamp, the targets' source fingerprints included), so rerunning on unchanged code gives the same bytes and
    keeps the reviews sealed against it. Raises MutantsError when it can't run."""
    tmap, why = b.load_map(ctx.work)
    if tmap is None:
        raise MutantsError(why)
    if rel_test not in tmap:
        raise MutantsError(f"{rel_test} is not in {b.MAP_NAME}: map it before running mutants on it")
    entry = tmap[rel_test]
    try:
        intent = b.parse_intent(ctx.intent.read_text())
    except (OSError, UnicodeDecodeError) as e:
        raise MutantsError(f"INTENT.md can't be read ({type(e).__name__})")
    targets = b.python_targets(intent, entry)
    if not targets:
        return None
    command = entry.get("command", "")
    if not command.strip():
        raise MutantsError(f"the entry for {rel_test} in {b.MAP_NAME} has no \"command\" to run it")
    by_target = {}
    for bid, t in sorted(targets.items(), key=lambda kv: b._id_order(kv[0])):
        by_target.setdefault(t, []).append(bid)
    planned, sources = [], {}
    for t in by_target:
        problem, _ = b.target_problem(ctx.root, t)
        if problem:
            raise MutantsError(problem)
        path, _, func = t.partition("::")
        source = (Path(ctx.root) / path).read_text()
        sources[t] = _sha(source)
        planned += [(t, path, mid, desc, text) for mid, desc, text in mutate(source, func)]
    files = repo_files(ctx.root)
    report = {"test": rel_test, "command": command, "complete": True,
              "targets": {t: {"behaviours": bids, "source": sources[t],
                              "mutants": sum(1 for p in planned if p[0] == t)} for t, bids in by_target.items()},
              "mutants": []}
    baseline = _in_copy(ctx.root, files, command, PER_MUTANT_TIMEOUT * BASELINE_FACTOR)
    report["baseline"] = "ok" if baseline == "passed" else "broken"
    if baseline == "passed":
        crash_after = os.environ.get("INTENT_MUTANT_CRASH_AFTER")   # test-only: proves a crash leaves no report
        for n, (t, path, mid, desc, text) in enumerate(planned):
            if crash_after and n >= int(crash_after):
                raise RuntimeError(f"simulated crash after {n} mutants (INTENT_MUTANT_CRASH_AFTER)")
            outcome = _in_copy(ctx.root, files, command, PER_MUTANT_TIMEOUT, path, text)
            result = {"passed": "survived", "failed": "killed"}.get(outcome, "timeout")
            report["mutants"].append({"id": mid, "target": t, "description": desc, "result": result})
    write_report(ctx.work, b.key_of(rel_test), report)
    return report


def summary(report, shown):
    """A few lines for the terminal: the baseline, then killed and survived counts, then each survivor."""
    if report["baseline"] != "ok":
        return (f"✗ baseline broken: the command already fails on the unmutated code, so no mutant was run.\n"
                f"  Fix the tests or the map's command, then run mutants again. Report: {shown}")
    ms = report["mutants"]
    timeouts = sum(1 for m in ms if m["result"] == "timeout")
    killed = sum(1 for m in ms if m["result"] != "survived")
    survivors = [m for m in ms if m["result"] == "survived"]
    lines = [f"{report['test']}: {len(ms)} mutants of {', '.join(sorted(report['targets']))}: "
             f"{killed} killed ({timeouts} by timeout), {len(survivors)} survived. Report: {shown}"]
    lines += [f"  survived: {m['id']} {m['description']}" for m in survivors]
    if survivors:
        lines.append("  Each survivor is evidence for the reviewers (a missing test, or an equivalent mutant).")
    return "\n".join(lines)
