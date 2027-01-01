#!/usr/bin/env python3
"""Intent mode: one source of truth per branch, always enforced.

Called by Claude Code hooks (session-start, prompt, pre-tool, post-tool, subagent-start, notification, stop)
and by hand (check, status, lint, approve, restore, close, mutants, insights). Inactive outside a git repository,
when INTENT_MODE=off, or when the file .claude/work/OFF exists in the repository.

Working files (ignored by git via .git/info/exclude):
  <repo>/.claude/work/<branch>/INTENT.md      intent in prose (approved by the human); in the behaviour flow,
                                              also its behaviours and checks (behaviours.py reads it)
  <repo>/.claude/work/<branch>/criteria.json  verifiable criteria (approved by the human; criteria flow only)
  <repo>/.claude/work/<branch>/test-map.json  test file -> behaviours, command, targets (behaviour flow)
  <repo>/.claude/work/<branch>/reviews/       the test reviewers' verdicts (behaviour flow)
  <repo>/.claude/work/<branch>/PROGRESS.md    handoff log
  <repo>/.claude/work/<branch>/BACKLOG.md     out-of-scope ideas
  <repo>/.claude/work/<branch>/eval.md        independent evaluator's verdict
  <repo>/.claude/work/<branch>/.lock.json     fingerprints of the approved version
  <repo>/.claude/work/<branch>/.approved/     its text, for `restore`
  <repo>/.claude/work/<branch>/.integrity.json  fingerprints of the kit's records and its agents' reports
"""
import copy, hashlib, json, os, re, shlex, shutil, signal, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAX_BLOCKS = int(os.environ.get("INTENT_MAX_BLOCKS", "5"))
MAX_TOTAL = int(os.environ.get("INTENT_MAX_TOTAL", str(4 * MAX_BLOCKS)))
TIMEOUT = int(os.environ.get("INTENT_TEST_TIMEOUT", "900"))
STOP_GRACE = 2   # seconds a stopped command gets to clean up before SIGKILL
AGENT_SILENCE = 30 * 60   # seconds without a sign of life after which Stop no longer waits for a background agent
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
EVALUATOR = "intent-evaluator"
MAPPER = ("example-mapper", "sonnet")   # the only writer of mapping.md, and its model
# The two test reviewers, both on Opus, each with its own angle: test-reviewer-<name> alone writes
# reviews/<name>/<key>.md (behaviours.REVIEWERS holds the same names).
REVIEWERS = {"test-reviewer-promises": "promises", "test-reviewer-tests": "tests"}
FIXED_MODELS = dict({agent: "opus" for agent in REVIEWERS}, **{MAPPER[0]: MAPPER[1]})   # agents never launched on another model
AGENT_TOOLS = {"Agent", "Task"}   # the tool that launches a subagent (Task in older Claude Code versions)
REVIEWS_DIR = "reviews"
# Kit-owned state: never written by Claude, through the edit tools or the shell.
KIT_FILES = (".integrity.json", ".lock.json", ".eval-seal", ".stop-blocks", ".hooks.log", ".check-cache",
             ".mapping-seal", ".metrics.jsonl", ".review-seals.json", ".asked", ".asked-before", ".tree-last")
APPROVED_DIR = ".approved"   # the approved text of INTENT.md and criteria.json (Ctx.keep_approved)
AGENTS_DIR = ".agents"   # what Lodestar remembers of the agents at work (agent_record)
# Kit-only folders in the working folder: every file under them is the kit's.
KIT_DIRS = (".mutants", APPROVED_DIR, ".sessions", AGENTS_DIR, ".points")
SOURCE_FILES = ("INTENT.md", "criteria.json", "eval.md", "mapping.md")
# Free working-folder files: editing them is not a code change (Stop doesn't start holding the session for it).
# test-map.json is deliberately absent: "done" depends on it, so editing it counts as a change for the task
# (Stop holds the session), like trace.md; the edit tools still write it freely.
FREE_FILES = ("PROGRESS.md", "BACKLOG.md", "needs-human", "draft.md", "insights-notes.md")
# The shell guard's patterns (pre_bash). They aim at mistakes, not at every way to spell a command: what gets past
# them is detected (integrity.py, the approval's fingerprints) or named in docs/limitations.md. Don't grow them.
REDIRECT = re.compile(r">>?[ \t]*((?:\"[^\"\n]*\"|'[^'\n]*'|[^\s;&|<>\"'])+)")
RM_ARGS = re.compile(r"\brm\s(.*)")
RECURSIVE = re.compile(r"(?:^|\s)(?:-[a-zA-Z]*[rR]|--recursive)")
TASK_FOLDER = re.compile(r"\.claude/work(?:/[^/\s\"']+)?/?(?=[\"'\s)]|$)", re.I)   # .claude/work, or a branch's
# `intent.py close` (or `approve`) run by an interpreter (python or a variable, with options) or directly by its path.
# A bare "intent.py close" in a message or a search is not a run, nor is `pytest tests/test_intent.py -k close`.
SCRIPT_RUN = (r"(?:(?:\bpython[\d.]*|\$\{?\w+\}?)[\"']?(?:\s+-(?!c\b)\S+(?:\s+(?![-\"'])\S+)??){0,9}\s+"
              r"(?:\"(?:[^\"\n]*/)?|'(?:[^'\n]*/)?|(?:[^\s\"']*/)?)|(?:^|[;&|(\n])[ \t]*[\"']?[^\s\"']*/)"
              r"intent\.py[\"']?(?:\s+-\S+)*\s+[\"']?")
CLOSE_CMD = re.compile(SCRIPT_RUN + r"close(?![\w-])")
APPROVE_CMD = re.compile(SCRIPT_RUN + r"approve(?![\w-])")
# Untracked caches that must not make a verdict stale (verify commands create them).
NOISE = {".omc", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".venv", "venv",
         "node_modules", ".DS_Store", ".coverage", ".hypothesis", ".nox"}
# Repository-root files whose edits keep the evaluator's PASS and the cached check (Ctx.verdict_tree): the closing
# walk writes the kept backlog items to ROADMAP.md, and that alone must not force the checks and the evaluator to
# run again. Root only, exact path: a docs/ROADMAP.md is ordinary content.
VERDICT_FREE = frozenset({"ROADMAP.md"})
HOOKS = {"session-start", "prompt", "pre-tool", "post-tool", "stop", "subagent-start", "notification"}
# Claude Code caps each string a hook gives Claude (plain stdout, additionalContext, systemMessage) at 10,000
# characters; above it Claude sees only a 2,000-character preview. Every string the hooks print for Claude stays
# within this budget, which leaves a margin (the Stop and PreToolUse reasons too, though the docs don't name them).
CONTEXT_BUDGET = 9000
# The line that ends METHOD.md's core: session start prints the text above it; Claude reads the rest on demand.
CORE_END = "<!-- core ends: session start prints only the text above this line; read the rest on demand -->"


# ---------------------------------------------------------------- context
def git(*args, cwd, env=None):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=env)
    return r.stdout.strip() if r.returncode == 0 else None


def current_branch(root):
    """Branch name, stable across the first commit (unborn HEAD) and during a rebase."""
    branch = git("symbolic-ref", "--short", "-q", "HEAD", cwd=root)   # works before the first commit
    if branch:
        return branch
    gitdir = git("rev-parse", "--absolute-git-dir", cwd=root)
    if gitdir:                       # rebase in progress: HEAD is detached, the branch is recorded here
        for d in ("rebase-merge", "rebase-apply"):
            try:
                ref = (Path(gitdir) / d / "head-name").read_text().strip()
            except OSError:
                continue
            if ref.startswith("refs/heads/"):
                return ref[len("refs/heads/"):]
    return "detached-" + (git("rev-parse", "--short", "HEAD", cwd=root) or "x")


# ---------------------------------------------------------------- flows
# A task is in the criteria flow (INTENT.md + criteria.json) or the behaviour flow (INTENT.md alone, with
# `## Behaviours`). Choosing the flow needs no other module, so the criteria flow never depends on behaviours.py.
FLOW_LINE = re.compile(r"^Flow:[ \t]*(\S+)", re.I)
BEHAVIOURS_SECTION = re.compile(r"^##[ \t]+Behaviours\s*$", re.I | re.M)
MODULE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MODULES = {}


def flow_line(text):
    """The value of INTENT.md's `Flow:` header line (before the first `##` heading), lowercased, or None."""
    for line in text.splitlines():
        if line.startswith("##"):
            break
        m = FLOW_LINE.match(line)
        if m:
            return m.group(1).lower()
    return None


def flow_from(intent_text, intent_exists, criteria_exists):
    """"behaviours", "criteria", "conflict" or "none" (no intent written yet), from what the working folder holds.
    An INTENT.md that exists but can't be read, with no criteria.json, is the behaviour flow: its checks then
    fail safe instead of the task looking unwritten."""
    if criteria_exists:
        return "conflict" if intent_text is not None and flow_line(intent_text) == "behaviours" else "criteria"
    if not intent_exists:
        return "none"
    if intent_text is None:
        return "behaviours"
    declared = flow_line(intent_text)
    if declared == "behaviours":
        return "behaviours"
    if declared == "criteria":
        return "criteria"
    return "behaviours" if BEHAVIOURS_SECTION.search(intent_text) else "none"


def behaviours_module():
    """(module, None) or (None, why): the behaviour flow's module, loaded from the file next to this script and
    nowhere else. INTENT_BEHAVIOURS_MODULE names another module there (tests use it to simulate a missing file).
    Any failure (missing file, syntax error, crash at import) is returned, never raised."""
    return kit_module(os.environ.get("INTENT_BEHAVIOURS_MODULE") or "behaviours")


def kit_module(name):
    """(module, None) or (None, why) for a sibling module of this script, loaded from its own file (see
    behaviours_module), once per process."""
    if name not in _MODULES:
        try:
            if not MODULE_NAME.match(name):
                raise ImportError(f"invalid module name {name!r}")
            path = HERE / f"{name}.py"
            if not path.is_file():
                raise ImportError(f"{path.name} is missing next to intent.py (partly installed plugin?)")
            import importlib.util
            spec = importlib.util.spec_from_file_location(f"lodestar_{name}", str(path))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _MODULES[name] = (mod, None)
        except (Exception, SystemExit) as e:   # a broken module calling sys.exit() included
            _MODULES[name] = (None, f"{type(e).__name__}: {e}")
    return _MODULES[name]


def metric(ctx, data, event, **fields):
    """Records one local metrics event (metrics.py) with the task's flow and the hook's hashed session. Telemetry
    never changes a decision: a missing or broken module, or any error here, is swallowed (and logged)."""
    try:
        mod, why = kit_module("metrics")
        if mod is None:
            if not getattr(ctx, "_metrics_noted", False):
                ctx._metrics_noted = True
                ctx.log(f"metrics off: {why}")
            return
        mod.record(ctx.work, event, flow=ctx.flow(), session=session_key(data or {}), **fields)
    except Exception as e:
        try:
            ctx.log(f"metrics not recorded ({event}): {type(e).__name__}: {e}")
        except Exception:
            pass


def metrics_helper(name, *args):
    """metrics.<name>(*args), or None when the module can't run or the reader fails: the event then has fewer
    fields, never an error."""
    try:
        mod, _ = kit_module("metrics")
        return getattr(mod, name)(*args) if mod is not None else None
    except Exception:
        return None


def closing_text(ctx):
    """What the closing step shows last: how many review notes there are and where, then the insights digest."""
    return review_notes_line(ctx) + insights_text(ctx)


def review_notes_line(ctx):
    """How many notes the test reviewers left, and where, or "" with none. They wait for no answer. Never raises."""
    try:
        mod, _ = kit_module("points")
        n = mod.count_notes(ctx.work) if mod is not None else 0
        where = f"{ctx.rel(ctx.work)}/{mod.NOTES_NAME}" if mod is not None else ""
    except Exception:
        return ""
    if n == 0:
        return ""
    return (f"Review notes: {'some, unreadable' if n is None else n}, in {where} (remarks of the test reviewers that "
            "block nothing and need no answer; deleted with the working folder).\n\n")


def insights_text(ctx):
    """The task's insights digest (metrics.digest), or one line saying why there is none. Never raises: the
    digest is a courtesy, and close must go on whatever happens here."""
    try:
        mod, why = kit_module("metrics")
        if mod is None:
            return f"[Lodestar] Insights unavailable: {why}"
        return mod.digest(ctx.work, ctx.root)[0]
    except Exception as e:
        return f"[Lodestar] Insights unavailable: {type(e).__name__}: {e}"


def fold(parts):
    """Path parts compared without case: a case-insensitive filesystem opens every spelling as the same file."""
    return tuple(str(p).casefold() for p in parts)


def folder_name(branch):
    """The working folder's name for a branch: "feat/x" and "feat-x" must not share a folder."""
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", branch)
    return name + "-" + hashlib.sha1(branch.encode()).hexdigest()[:6] if name != branch else name


class Ctx:
    def __init__(self, cwd):
        self.root = None
        if os.environ.get("INTENT_MODE", "").lower() == "off":
            return
        # One call for both: each git process costs ~30 ms, and every hook call pays for this one.
        both = git("rev-parse", "--show-toplevel", "--git-common-dir", cwd=cwd)
        if not both:
            return   # not a repository
        out = both.split("\n")
        if len(out) != 2:   # a newline in a path: one question at a time, as before
            out = [git("rev-parse", "--show-toplevel", cwd=cwd), git("rev-parse", "--git-common-dir", cwd=cwd)]
        if not out[0] or not out[1]:
            return
        root = Path(out[0])
        self.common_dir = Path(cwd) / out[1]   # relative to cwd when git prints it relative
        self._memo = {}   # git answers kept for this hook call only (a Ctx never outlives one invocation)
        if (root / ".claude" / "work" / "OFF").exists():
            return
        self.root = root
        self.branch = current_branch(root)
        self.work = root / ".claude" / "work" / folder_name(self.branch)
        self.intent = self.work / "INTENT.md"
        self.criteria = self.work / "criteria.json"
        self.lock = self.work / ".lock.json"
        self.eval = self.work / "eval.md"
        self.seal = self.work / ".eval-seal"
        self.mapping = self.work / "mapping.md"           # example-mapper's findings (agent-only)
        self.mapping_seal = self.work / ".mapping-seal"   # the behaviours it read
        self.log_file = self.work / ".hooks.log"
        self.progress = self.work / "PROGRESS.md"
        self.blocks = self.work / ".stop-blocks"          # restart count when the session can't be told apart
        self.sessions = self.work / ".sessions"           # one file per session that changed something
        self.agents = self.work / AGENTS_DIR              # what each agent was given, and when Stop first listed it
        self.tree_last = self.work / ".tree-last"         # tree after the last tool call, any session
        self.needs_human = self.work / "needs-human"
        self.askers = self.work / ".asked"                # sessions whose question is in needs-human
        self.check_cache = self.work / ".check-cache"     # the Stop hook's last check, with the inputs it saw

    @property
    def active(self):
        return self.root is not None

    def rel(self, p):
        return str(p.relative_to(self.root))

    def forget(self):
        """Drops the git answers memoised in this call: verify commands just ran and may have changed files,
        commits, the reflog or even the exclude file."""
        self._memo.clear()

    def ensure_excluded(self):
        if self._memo.get("excluded"):
            return
        excl = self.common_dir / "info" / "exclude"
        excl.parent.mkdir(parents=True, exist_ok=True)
        content = excl.read_text() if excl.exists() else ""
        if ".claude/work/" not in content.split():
            with excl.open("a") as f:
                f.write(("\n" if content and not content.endswith("\n") else "") + ".claude/work/\n")
        self._memo["excluded"] = True

    def flow(self):
        """Which flow this branch's task is in (flow_from). Not memoised: INTENT.md is small, and a memo would be
        shared with folder_ctx() copies pointed at other working folders."""
        return flow_from(read_or_none(self.intent), self.intent.exists() or self.intent.is_symlink(),
                         self.criteria.exists() or self.criteria.is_symlink())

    def load_criteria(self):
        if self.flow() == "behaviours":
            return self.load_behaviours()
        try:
            return json.loads(self.criteria.read_text())
        except Exception:
            return None

    def load_behaviours(self):
        """INTENT.md read into the structure criteria.json gives (its checks as criteria K1, K2…), so Stop, close
        and the merge window work for both flows. None when it can't be read or the behaviour module can't run;
        self.flow_error then says why (check reports it and fails)."""
        self.flow_error = None
        try:
            text = self.intent.read_text()
        except Exception as e:
            self.flow_error = f"{self.rel(self.intent)} can't be read ({type(e).__name__}): fix it (approval needed)"
            return None
        mod, why = behaviours_module()
        if mod is None:
            self.flow_error = f"behaviour flow can't be evaluated: {why}"
            return None
        try:
            p = mod.parse_intent(text)
            return {"flow": "behaviours", "size": p["size"], "status": p["status"], "spec": p["spec"],
                    "behaviours": p["behaviours"], "decisions": p["decisions"], "errors": p["errors"],
                    "protected_tests": [],
                    "criteria": [{"id": f"K{i}", "text": cmd, "verify": cmd} for i, cmd in enumerate(p["checks"], 1)]}
        except Exception as e:
            self.flow_error = f"behaviour flow can't be evaluated: {type(e).__name__}: {e}"
            return None

    def protected_files(self):
        files = [self.intent, self.criteria]   # in the behaviour flow, writing a criteria.json is a change too
        if self.flow() == "behaviours":
            spec = self.spec_file()
            return files + ([spec] if spec is not None else [])
        c = self.load_criteria() or {}
        files += [self.root / p for p in c.get("protected_tests", [])]
        spec = self.spec_file(c)
        if spec is not None:
            files.append(spec)
        return files

    def spec_name(self, c=None):
        """The spec's repository path: INTENT.md's `Spec:` line in the behaviour flow (read here, without the
        behaviour module, so approval never depends on it), criteria.json "spec" otherwise; None if none."""
        if self.flow() == "behaviours":
            text = read_or_none(self.intent) or ""
            for line in text.splitlines():
                if line.startswith("##"):
                    break
                m = re.match(r"^Spec:[ \t]*(\S.*?)\s*$", line, re.I)
                if m:
                    return m.group(1)
            return None
        c = self.load_criteria() if c is None else c
        name = (c or {}).get("spec") if isinstance(c, dict) else None
        return name if name and isinstance(name, str) else None

    def spec_file(self, c=None):
        """The repository spec named by criteria.json "spec" or INTENT.md's Spec: line (Spec Kit layout), or None."""
        name = self.spec_name(c)
        if not name:
            return None
        f = self.root / name
        return None if self.spec_problem(c) else f

    def spec_problem(self, c=None):
        """Why the named spec can't be protected (outside the repository, e.g. through a symlink,
        or not a file), or None."""
        name = self.spec_name(c)
        if not name:
            return None
        f = self.root / name
        if not self.in_repo(f):
            return f"the spec {name} resolves outside the repository (symlink or path): it can't be protected"
        if f.exists() and not f.is_file():
            return f"the spec {name} is not a file"
        return None

    def repo_specs(self):
        """Specs already kept in the repository, Spec Kit layout."""
        return sorted(self.root.glob("specs/*/spec.md"))

    def hashes(self, requirements_only=False):
        """Fingerprints of the source of truth. requirements_only: ignore criteria.json's "status"
        (closing a task is not a new requirement, so it keeps the verdict; it is still fingerprinted
        for approval, so a shell change of status is detected)."""
        out = {}
        behaviour_flow = requirements_only and self.flow() == "behaviours"
        for f in self.protected_files():
            rel = self.rel(f)
            if not f.exists():
                out[rel] = None
                continue
            if not f.is_file():
                out[rel] = "not-a-file"
                continue
            try:
                data = f.read_bytes()
            except OSError:   # never a crash (a crashed hook lets the Stop through): unreadable is its own state
                out[rel] = "unreadable"
                continue
            if f == self.intent and behaviour_flow:
                # Status: alone is not a requirement. Without the module the whole file counts, so a Status
                # change then voids the verdict (the safe side).
                mod, _ = behaviours_module()
                try:
                    data = mod.requirements_text(data.decode("utf-8")).encode("utf-8") if mod else data
                except Exception:
                    pass
            if f == self.criteria and requirements_only:
                try:
                    d = json.loads(data)
                    d.pop("status", None)
                    data = json.dumps(d, sort_keys=True).encode()
                except Exception:
                    pass
            out[rel] = hashlib.sha256(data).hexdigest()
        return out

    def read_lock(self):
        try:
            lock = json.loads(self.lock.read_text())
            return lock if isinstance(lock.get("hashes"), dict) else None
        except Exception:
            return None

    def relock(self, only=None):
        """Records the approved version. only=<path>: approve that file alone (an approved edit),
        so changes made elsewhere through the shell stay flagged. Files newly listed in
        protected_tests start at their current content; files no longer listed are dropped."""
        current = self.hashes()
        existed = self.lock.exists() or self.lock.is_symlink()
        prior = self.read_lock() if existed else None
        lock = prior if only and self.record_problem() is None else None   # nobody vouches for its other files
        if lock is None:
            hashes = current
        else:
            hashes = {k: lock["hashes"].get(k, current[k]) for k in current}
            if "requirements" not in lock:   # upgrade a lock from an older kit version
                req = self.hashes(requirements_only=True)
                hashes = {k: current[k] if v == req[k] else v for k, v in hashes.items()}
            match = self.protected_match(only)
            key = self.rel(match) if match is not None else None
            if key in hashes:
                hashes[key] = current[key]
        record = {"approved_at": time.strftime("%Y-%m-%d %H:%M:%S"), "hashes": hashes,
                  "requirements": self.hashes(requirements_only=True)}
        # The test guard's start: taken at the first approval only (no code is allowed before it, so the tree
        # then holds none of the task's work), kept as is by every later one. A record written before snapshots
        # existed never gains one; an unreadable or deleted record loses its snapshot, which then blocks the guard.
        if self.lock_lost():
            record[SNAPSHOT_KEY] = {"error": "the approval record was deleted, and with it the test snapshot taken at "
                                             "the first approval"}
        elif not existed:
            record[SNAPSHOT_KEY] = tests_snapshot(self)
        elif prior is None:
            record[SNAPSHOT_KEY] = {"error": "the approval record was unreadable when the intent was approved "
                                             "again, so the test snapshot taken at the first approval is lost"}
        elif SNAPSHOT_KEY in prior:
            record[SNAPSHOT_KEY] = prior[SNAPSHOT_KEY]
        self.write_record(self.lock, json.dumps(record, indent=2) + "\n")
        self.keep_approved()

    def approved_copy(self, f, lock):
        """The kept approved text of `f` (INTENT.md or criteria.json), as bytes, or None: only when it is exactly
        what the approval record `lock` fingerprints, so a stale or altered copy is never used."""
        try:
            data = (self.work / APPROVED_DIR / f.name).read_bytes()
        except OSError:   # none, or not readable
            return None
        return data if hashlib.sha256(data).hexdigest() == lock["hashes"].get(self.rel(f)) else None

    def approved_dir(self):
        """The folder of the kept copies, created when missing. Raises OSError, also for a link: nothing is written
        outside the working folder."""
        folder = self.work / APPROVED_DIR
        if folder.is_symlink():
            raise OSError(f"{APPROVED_DIR} is a link")
        folder.mkdir(exist_ok=True)
        return folder

    def keep_approved(self):
        """Keeps the approved text of INTENT.md and criteria.json: a fingerprint shows a change but can't undo it,
        and the working folder isn't in git. A file that isn't as approved is never copied, nor one that only a
        record changed outside Lodestar calls approved. A courtesy: failing to write it blocks nothing."""
        lock = self.read_lock() if self.record_problem() is None else None
        for f in (self.intent, self.criteria) if lock else ():
            try:
                data = f.read_bytes() if f.is_file() else b""   # no criteria.json in the behaviour flow
                if hashlib.sha256(data).hexdigest() == lock["hashes"].get(self.rel(f)):
                    replace_file(self.approved_dir() / f.name, data)
            except OSError as e:
                self.log(f"approved copy of {f.name} not kept: {type(e).__name__}")

    def not_as_approved(self, lock):
        """INTENT.md and criteria.json, those approved in `lock` whose content isn't the approved one any more
        (changed, deleted or unreadable), whatever flow the files now claim."""
        out = []
        for f in (self.intent, self.criteria):
            want = lock["hashes"].get(self.rel(f))
            try:
                same = f.is_file() and hashlib.sha256(f.read_bytes()).hexdigest() == want
            except OSError:
                same = False
            if want and not same:
                out.append(f)
        return out

    def restorable(self, lock):
        """[(file, its approved text)] for the files that aren't as approved and have a usable copy."""
        copies = [(f, self.approved_copy(f, lock)) for f in self.not_as_approved(lock)]
        return [(f, data) for f, data in copies if data is not None]

    def restore_hint(self, lock):
        """The problems' line that says how to get the approved text back, or nothing to add. Never raises."""
        try:
            names = " and ".join(f.name for f, _ in self.restorable(lock)) if lock else ""
        except Exception:
            return []
        return [f"the approved text of {names} is in {APPROVED_DIR}/: `{script_cmd()} restore` puts it back (the "
                "current text is kept beside it). If the human made this change, don't restore: it is theirs to "
                "approve"] if names else []

    def write_record(self, path, text):
        """Writes one of the kit's own records, vouched for in the integrity manifest. When that can't be done, the
        record is written all the same: it then doesn't count, and what it records can be done again."""
        try:
            mod, why = kit_module("integrity")
            if mod is None:
                raise RuntimeError(why)
            mod.write(self.work, path.name, text)
        except Exception as e:
            self.log(f"not recorded in the integrity manifest ({path.name}): {type(e).__name__}: {e}")
            path.write_text(text)

    def vouch(self, *names):
        """Records these files of the working folder in the integrity manifest as they are now, right after their
        own agent wrote them (or Lodestar deleted them). Never raises: what isn't recorded doesn't count."""
        try:
            mod, why = kit_module("integrity")
            if mod is None:
                raise RuntimeError(why)
            mod.record(self.work, *names)
        except Exception as e:
            self.log(f"not recorded in the integrity manifest ({', '.join(names)}): {type(e).__name__}: {e}")

    def integrity_of(self, name):
        """integrity.state for a file of the working folder: "same", "changed", "missing" or "unrecorded" (also when
        that can't be told: the kit's own bug)."""
        try:
            return kit_module("integrity")[0].state(self.work, name)
        except Exception:
            return "unrecorded"

    def intact(self, *names):
        """Is each of these files what Lodestar, or the agent it belongs to, last wrote?"""
        return all(self.integrity_of(n) == "same" for n in names)

    def take_over_records(self):
        """A task from a version without the manifest (or whose manifest was deleted) gets one: the approval record
        as it is, and the verdict, the mapping and the reviews whose old seal still matches them. A seal written
        since holds no such fingerprint, so a verdict or a review then has to be run again. Never raises."""
        try:
            mod, _ = kit_module("integrity")
            if mod is None or not self.work.is_dir() or (self.work / mod.NAME).exists():
                return
            names = [self.lock.name] if self.lock.exists() else []
            for f, seal, field in ((self.eval, self.seal, "eval"), (self.mapping, self.mapping_seal, "mapping")):
                old = read_json(seal)
                if isinstance(old, dict) and old.get(field) and old[field] == mod.fingerprint(f):
                    names += [f.name, seal.name]
            seals = self.work / ".review-seals.json"
            sealed = read_json(seals)
            for key, old in (sealed.items() if isinstance(sealed, dict) else ()):
                name = f"{REVIEWS_DIR}/{key}.md"
                if isinstance(old, dict) and old.get("review") and old["review"] == mod.fingerprint(self.work / name):
                    names += [name] + ([seals.name] if seals.name not in names else [])
            if names:
                mod.record(self.work, *names)
                self.log(f"integrity manifest started: {', '.join(names)}")
        except Exception as e:
            self.log(f"integrity manifest not started: {type(e).__name__}: {e}")

    def write_seal(self):
        """Records that the evaluator's verdict was written for this exact working tree (ROADMAP.md aside: see
        verdict_tree)."""
        self.vouch(self.eval.name)
        self.write_record(self.seal, json.dumps({"tree": self.verdict_tree(),
                                                 "at": time.strftime("%Y-%m-%d %H:%M:%S")}) + "\n")

    def read_seal(self):
        try:
            return json.loads(self.seal.read_text())
        except Exception:
            return None

    def drop_verdict(self):
        self.eval.unlink(missing_ok=True)
        self.seal.unlink(missing_ok=True)
        self.vouch(self.eval.name, self.seal.name)

    def lock_lost(self):
        """Was an approval recorded whose record is gone? Nothing legitimate deletes it. The kept copy tells when the
        manifest can't be read."""
        return not self.lock.exists() and (self.integrity_of(self.lock.name) == "missing"
                                           or (self.work / APPROVED_DIR).is_dir())

    def record_problem(self):
        """Why the approval record doesn't count, or None: it is missing, unreadable, or not what Lodestar last wrote.
        That last one can't be told without integrity.py (a partly installed plugin), nor without any manifest (none
        could be written: take_over_records would have taken the record as it is). The kit's own trouble never
        turns an approval into a refusal."""
        human = f"the human must re-approve (in a terminal: {approve_cmd(self)})"
        if self.lock_lost():
            return f"the approval record is missing (deleted?): {human}"
        if not self.lock.exists():
            return "intent not approved by the human yet"
        if self.read_lock() is None:
            return f"approval record unreadable: {human}"
        mod, _ = kit_module("integrity")
        if mod is None or self.intact(self.lock.name) or not (self.work / mod.NAME).exists():
            return None
        if mod.read(self.work) is None:
            return f"the approval can't be confirmed ({mod.NAME} is unreadable): {human}"
        return ("the approval record isn't the one this Lodestar last wrote (changed outside it, or by an older version "
                f"of it): {human}")

    def lock_problems(self):
        flow = self.flow()
        if flow == "conflict":
            return ["flow conflict: INTENT.md says `Flow: behaviours` but criteria.json exists; keep one flow "
                    "(remove the Flow line or criteria.json) and have the human approve the result"
                    ] + self.restore_hint(self.read_lock())   # an unapproved Flow line can be the cause
        if flow != "behaviours" and not (self.intent.exists() and self.criteria.exists()):
            lock, why = self.read_lock(), self.record_problem()
            gone = [self.rel(f) for f in (self.intent, self.criteria)
                    if lock and lock["hashes"].get(self.rel(f)) and not f.exists()]
            return ([f"deleted since its approval: {rel}" for rel in gone] or ["no intent written for this branch yet"]) \
                + ([why] if why and (self.lock.exists() or self.lock_lost()) else []) + self.restore_hint(lock)
        why = self.record_problem()
        if why:
            return [why]
        lock = self.read_lock()
        expected = lock["hashes"]
        # Locks written before "requirements" existed fingerprinted criteria without "status":
        # compare them the same way, so upgrading the kit doesn't lock out tasks in progress.
        current = self.hashes(requirements_only="requirements" not in lock)
        changed = [k for k, v in current.items() if expected.get(k) != v]
        probs = [f"changed without approval: {k}" for k in changed]
        merged = self.merged_in(changed) if changed else []
        if merged:   # explains the problem, never clears it: only the human re-approves
            probs.append(f"{', '.join(merged)}: brought in by a merge since the approval (another task's approved "
                         f"version?); if so, the human re-approves it with `{approve_cmd(self)}` in a terminal, "
                         "and next time closes this branch's task before merging into it")
        return probs + (self.restore_hint(lock) if changed else [])

    def merged_in(self, rels):
        """The changed protected files (outside the working folder) that a merge or pull brought in since the
        approval: their content is HEAD's, and HEAD's reflog has a merge or pull entry no older than the
        approval record. Merging another task's branch into a branch whose task is open makes its lock flag
        that task's approved tests; this says why. Any doubt means no explanation, never fewer problems."""
        try:
            rels = [k for k in rels if not self.in_work(self.root / k)]
            if not rels:
                return []
            since = int(self.lock.stat().st_mtime)
            if "reflog" not in self._memo:   # once per hook call: pre-tool and Stop may ask several times
                self._memo["reflog"] = git("log", "-g", "--date=unix", "--format=%gd%x09%gs", "-n", "100", "HEAD",
                                           cwd=self.root) or ""
            log = self._memo["reflog"]
            if not any((m := re.search(r"@\{(\d+)\}\t(merge|pull)\b", line)) and int(m.group(1)) >= since
                       for line in log.splitlines()):
                return []
            out = []
            for k in rels:
                committed = git("rev-parse", f"HEAD:{k}", cwd=self.root) if (self.root / k).is_file() else None
                if committed and committed == git("hash-object", "--", str(self.root / k), cwd=self.root):
                    out.append(k)
            return out
        except Exception:
            return []

    def approved(self):
        return not self.lock_problems()

    def is_protected(self, path):
        return self.protected_match(path) is not None

    def protected_match(self, path):
        """The protected file `path` names, however it is spelled, or None."""
        k = self.key(path)
        if k is None:
            return None
        same = [f for f in self.protected_files() if self.key(f) == k]
        exact = [f for f in same if self.below_root(f) == self.below_root(path)]   # Foo.py and foo.py can both exist
        return (exact or same or [None])[0]

    def _root_resolved(self):
        if "root_resolved" not in self._memo:
            self._memo["root_resolved"] = self.root.resolve()
        return self._memo["root_resolved"]

    def below_root(self, path):
        """The parts of `path` below the repository root, as written once resolved, or None outside it.
        Path.resolve() keeps the case it was given, and a case-insensitive filesystem (macOS's default) opens
        `.CLAUDE/work/x/INTENT.md` as `.claude/work/x/INTENT.md`; Claude Code passes the case Claude wrote. So the
        root matches case-folded when that spelling is the root's own folder or doesn't exist (a case-twin sibling
        on a case-sensitive disk is another repository), or when an ancestor is the root's folder on disk. When
        that can't be told (an error): inside, so the rules apply."""
        try:
            p = Path(path).resolve()
        except Exception:
            p = Path(os.path.abspath(str(path)))
        root = self._root_resolved()
        pp, rp = p.parts, root.parts
        n = len(rp)
        if len(pp) >= n and fold(pp[:n]) == fold(rp):
            if pp[:n] == rp:
                return pp[n:]
            try:
                if os.path.samefile(str(Path(*pp[:n])), str(root)):
                    return pp[n:]
            except OSError:
                return pp[n:]   # that spelling doesn't exist (or can't be read): this repository
        for i in range(len(pp), 0, -1):   # another name for the root's folder on disk
            ancestor = str(Path(*pp[:i]))
            try:
                if os.path.lexists(ancestor) and os.path.samefile(ancestor, str(root)):
                    return pp[i:]
            except OSError:
                return pp[i:]
        return None

    def key(self, path):
        """What every guard compares: the case-folded parts of `path` below the root, or None outside it."""
        rest = self.below_root(path)
        return None if rest is None else fold(rest)

    def same(self, path, target):
        """Does `path` name `target`, however it is spelled?"""
        k = self.key(path)
        return k is not None and k == self.key(target)

    def canon_rel(self, path):
        """`path` relative to the root, each part spelled as on disk when a folder entry matches it case-folded
        (the exact name first): for logs, messages and the lock. None outside the repository."""
        rest = self.below_root(path)
        if rest is None:
            return None
        here, out = self._root_resolved(), []
        for part in rest:
            try:
                names = os.listdir(str(here)) if part not in (".", "..") else []
            except OSError:
                names = []
            if part not in names:
                match = sorted(n for n in names if n.casefold() == part.casefold())
                part = match[0] if match else part
            out.append(part)
            here = here / part
        return "/".join(out)

    def given_rel(self, path):
        """`path` relative to the root, spelled as written (once resolved). None outside the repository."""
        rest = self.below_root(path)
        return None if rest is None else "/".join(rest)

    def _under(self, path, base):
        k, b = self.key(path), self.key(base)
        return k is not None and b is not None and k[:len(b)] == b

    def in_repo(self, path):
        return self.below_root(path) is not None

    def in_work(self, path):
        return self._under(path, self.work)

    def tree(self):
        """Fingerprint of the working tree's content: git blob ids of tracked + untracked files
        (.gitignore respected, working folder and common caches excluded). A commit doesn't change
        it; editing content does. Writes nothing in the repository (no git objects). Memoised for the rest of
        this hook call (forget() drops it once verify commands have run): the Stop hook needs it several times."""
        if "tree" not in self._memo:
            self._memo["tree"], self._memo["verdict_tree"] = self._tree()
        return self._memo["tree"]

    def verdict_tree(self):
        """tree() without the root files in VERDICT_FREE (ROADMAP.md): what the evaluator's seal and check_key
        fingerprint. Saving the kept backlog items to ROADMAP.md at closing then keeps the PASS and the cached
        check, so finishing needs no second round. tree() itself still sees ROADMAP.md: a session that edits it
        did change something (Stop holds it, a shell edit counts as a change). Equal to tree() when no
        ROADMAP.md exists, so seals written before this existed stay valid."""
        if "verdict_tree" not in self._memo:
            self._memo["tree"], self._memo["verdict_tree"] = self._tree()
        return self._memo["verdict_tree"]

    def _tree(self):
        """(full, verdict) fingerprints from one git listing: the second leaves out VERDICT_FREE."""
        self.ensure_excluded()
        def z(*args):
            out = git(*args, cwd=self.root)
            return [x for x in (out or "").split("\0") if x]
        index, untracked = {}, []
        # One listing for the index and the untracked files: -t tags each entry, "? " for an untracked one.
        for entry in z("ls-files", "-t", "-s", "-o", "--exclude-standard", "-z"):
            tag, rest = entry[:2], entry[2:]
            if tag == "? ":
                untracked.append(rest)
                continue
            meta, _, path = rest.partition("\t")
            parts = meta.split()
            if len(parts) >= 2:
                index[path] = parts[1]
        changed = set(z("--no-optional-locks", "diff", "--name-only", "-z"))
        paths = sorted(p for p in set(index) | set(untracked)
                       if not any(part in NOISE or part.endswith(".pyc") for part in p.split("/")))
        to_hash = [p for p in paths if (p in changed or p not in index) and (self.root / p).is_file()]
        hashed = {}
        if to_hash:
            r = subprocess.run(["git", "hash-object", "--stdin-paths"], cwd=self.root, input="\n".join(to_hash),
                               capture_output=True, text=True)   # without -w: nothing is written
            hashed = dict(zip(to_hash, r.stdout.split())) if r.returncode == 0 else {}
        h, v = hashlib.sha256(), hashlib.sha256()
        for path in paths:
            if path in hashed:
                digest = hashed[path]
            elif path in changed or path not in index:
                digest = "missing"
            else:
                digest = index[path]
            entry = f"{path}\0{digest}\0".encode()
            h.update(entry)
            if path not in VERDICT_FREE:   # git paths are relative to the root: "ROADMAP.md" is the root one only
                v.update(entry)
        return h.hexdigest(), v.hexdigest()

    def unapproved(self, path):
        """True when this protected file already differs from its approved fingerprint."""
        try:
            key = self.rel(self.protected_match(path))
        except Exception:
            return False
        return any(p == f"changed without approval: {key}" for p in self.lock_problems())

    def upgrade_lock(self):
        """A lock from an older kit version (no "requirements"): rewrite it in the current format
        while it still matches, so "status" is fingerprinted from now on."""
        lock = self.read_lock()
        if lock is not None and "requirements" not in lock and not self.lock_problems():
            self.relock()

    def is_kit_file(self, path):
        """A file only the kit writes: a KIT_FILES name, or anything under a KIT_DIRS folder of the working folder."""
        k, w = self.key(path), self.key(self.work)
        if k is None or w is None or k[:len(w)] != w or len(k) == len(w):
            return False
        parts = k[len(w):]
        return parts[-1] in fold(KIT_FILES) or any(p in fold(KIT_DIRS) for p in parts[:-1])

    def log(self, event):
        """Appends `event` to the hook log; never raises (logging must not break a hook)."""
        try:
            append_log(self.work, self.log_file, f"{time.strftime('%Y-%m-%d %H:%M:%S')} {event}\n")
        except Exception:
            pass


PENDING_LOGS = "lodestar-pending-logs"   # folder in the system temp folder
PENDING_MAX_AGE = 86400                  # seconds: older waiting lines are dropped, never moved into a log
PENDING_MAX_BYTES = 256 * 1024           # a waiting file stays under this: its oldest lines go first


def pending_log_file(work):
    """Where log lines wait while `work` (a working folder) doesn't exist: one file per working folder, in a
    folder of the system temp folder. Never in the repository."""
    return Path(tempfile.gettempdir()) / PENDING_LOGS / (hashlib.sha256(str(work).encode()).hexdigest()[:32] + ".log")


def append_log(work, log_file, line):
    """Writes one log line. Hooks never create a working folder, so while it doesn't exist (a branch with no
    task yet: the "ask" on Claude's first INTENT.md write) the line waits in pending_log_file(); the first line
    logged once the folder exists moves the waiting ones into the log ahead of it. Raises OSError."""
    pending = pending_log_file(work)
    if work.is_dir():
        waiting = take_pending(pending)
        with log_file.open("a") as f:
            f.write(waiting + line)
        return
    folder = pending.parent
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or not owner_ok(folder):
        return   # another user's folder (a shared /tmp): nothing is written there
    now = time.time()
    for old in folder.iterdir():   # waiting lines nobody will move in
        try:
            if now - old.stat().st_mtime > PENDING_MAX_AGE:
                old.unlink()
        except OSError:
            pass
    try:
        if pending.stat().st_size + len(line.encode()) > PENDING_MAX_BYTES:   # drop the oldest, never the new
            data = pending.read_bytes()[-(PENDING_MAX_BYTES // 2):]
            pending.write_bytes(data[data.find(b"\n") + 1:])                  # whole lines only
    except FileNotFoundError:
        pass
    with pending.open("a") as f:
        f.write(line)


def take_pending(pending):
    """The lines waiting in `pending`, removed from the temp folder ("" when there are none). The file is claimed
    by a rename first, so two hooks logging at once never both move the same lines. A folder that is a symlink or
    another user's is never read or touched; lines from a file another user owns, or older than PENDING_MAX_AGE,
    are dropped."""
    folder = pending.parent
    if folder.is_symlink() or not owner_ok(folder):
        return ""   # also when the folder doesn't exist (the usual case)
    claimed = pending.with_name(f"{pending.name}.{os.getpid()}")
    try:
        os.rename(str(pending), str(claimed))
    except OSError:
        return ""   # none waiting
    try:
        if not owner_ok(claimed):
            return ""
        return fresh_lines(claimed.read_text(errors="replace"), time.time())
    except OSError:
        return ""
    finally:
        try:
            claimed.unlink()
        except OSError:
            pass


def fresh_lines(text, now):
    """The lines of `text` logged no more than PENDING_MAX_AGE before `now`, by each line's own timestamp (a file
    refreshed every day says nothing about its oldest lines). A line without a timestamp goes with the one above."""
    out, keep = [], False
    for line in text.splitlines(keepends=True):
        try:
            keep = now - time.mktime(time.strptime(line[:19], "%Y-%m-%d %H:%M:%S")) <= PENDING_MAX_AGE
        except (ValueError, OverflowError):
            pass
        if keep:
            out.append(line)
    return "".join(out)


def replace_file(path, data):
    """Writes `data` (bytes) as `path`, whole or not at all. A symlink there is replaced, never followed."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    try:
        tmp.write_bytes(data)
        os.replace(str(tmp), str(path))
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def script_cmd():
    p = Path(__file__).resolve()
    try:
        rel = str(p.relative_to(Path.home()))
        if shlex.quote(rel) == rel:   # with a space, say, the whole path is quoted instead (the shell guard reads it)
            return "python3 ~/" + rel
    except (ValueError, RuntimeError):   # not under the home folder, or no home folder
        pass
    return f'python3 "{p}"'


def approve_cmd(ctx):
    """The command with which the human approves this checkout's intent, from any folder: `approve` acts on the
    checkout the terminal is in, and each worktree has its own intent."""
    try:
        folder = "~/" + shlex.quote(str(ctx.root.relative_to(Path.home())))
    except (ValueError, RuntimeError):
        folder = shlex.quote(str(ctx.root))
    return f"cd {folder} && {script_cmd()} approve"


# ---------------------------------------------------------------- intent quality
# Mechanical checks of the source of truth (ideas borrowed from Spec Kit, docs/state-of-the-art.md §5.1).
# Text inside `backticks` or ``` fences is ignored, so an intent can quote these words.
PLACEHOLDER = re.compile(r"\bTODO\b|\bTKTK\b|\bTBD\b|\?\?\?|"
                         r"<(?i:placeholder|tbd|todo|fill[^>]*|\.\.\.|your [^>]*|project name)>")
# Not "a number": list markers, criterion ids and dates.
NOT_A_NUMBER = re.compile(r"^\s*(?:[-*]\s*)?\d+[.)]\s|\b[A-Z]{1,3}\d+\b|\b\d{4}-\d{2}-\d{2}\b")
SPEC_LAYOUT = re.compile(r"^specs/\d{3}-[a-z0-9][a-z0-9-]*/spec\.md$")
SIZES = ("S", "M", "L")
VAGUE = re.compile(r"\b(fast|robust|scalable|secure|simple|easy|intuitive|efficient|user-friendly)\b", re.I)
LARGE_SECTIONS = ("Clarifications", "Out of scope", "Edge cases")


def strip_code(text):
    """Removes code (fences and `spans`), keeping line numbers."""
    text = re.sub(r"```.*?```", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    return re.sub(r"`[^`\n]*`", "", text)


def is_large(criteria):
    return str((criteria or {}).get("size", "S")).upper() in ("M", "L")


def lint(intent_text, criteria_text, root=None, flow=None):
    """Returns (errors, warnings). Errors (placeholders, unreadable criteria, a spec outside the
    repository) make check fail. root: the repository, for the spec rules. flow: the task's flow (flow_from),
    worked out from the two texts when not given."""
    if flow is None:
        flow = flow_from(intent_text, intent_text is not None, criteria_text is not None)
    if flow in ("behaviours", "conflict"):
        return lint_behaviours(intent_text, criteria_text, root, flow)
    errors, warnings = [], []
    try:
        crit = json.loads(criteria_text) if criteria_text is not None else None
    except Exception:
        crit = None
        errors.append("criteria.json is not valid JSON")
    for name, text in (("INTENT.md", intent_text), ("criteria.json", criteria_text)):
        if text is None:
            continue
        for n, line in enumerate(strip_code(text).splitlines(), 1):
            m = PLACEHOLDER.search(line)
            if m:
                errors.append(f"{name}:{n}: placeholder left ({m.group(0)})")
    seen_vague = set()
    if intent_text is not None:
        for n, line in enumerate(strip_code(intent_text).splitlines(), 1):
            if re.search(r"\d", NOT_A_NUMBER.sub(" ", line)):
                continue
            for m in VAGUE.finditer(line):
                w = m.group(1).lower()
                if w not in seen_vague:
                    seen_vague.add(w)
                    warnings.append(f"INTENT.md:{n}: '{m.group(1)}' with no number: say how much, or how it's checked")
    if isinstance(crit, dict):
        ids, texts = [], []
        for c in crit.get("criteria", []) or []:
            cid, ctext = str(c.get("id", "?")), str(c.get("text", "")).strip().lower()
            if cid in ids:
                warnings.append(f"criteria.json: duplicate id {cid}")
            if ctext and ctext in texts:
                warnings.append(f"criteria.json: {cid} repeats another criterion's text")
            ids.append(cid); texts.append(ctext)
            if not str(c.get("verify") or "").strip():
                warnings.append(f"criteria.json: {cid} has no verify (a command, or \"manual\")")
        size = str(crit.get("size", "S")).upper()
        if size not in SIZES:
            warnings.append(f"criteria.json: unknown size {crit.get('size')!r} (use S, M or L); treated as small")
        if is_large(crit) and intent_text is not None:
            heads = [h.strip().lower() for h in re.findall(r"^#+\s*(.+)$", strip_code(intent_text), re.M)]
            for sec in LARGE_SECTIONS:
                if not any(h.startswith(sec.lower()) for h in heads):
                    warnings.append(f"INTENT.md: no '## {sec}' section (expected for a medium or large task)")
        spec = crit.get("spec")
        if spec:
            spec = str(spec)
            if spec.startswith("/") or ".." in Path(spec).parts:
                errors.append(f"criteria.json: spec {spec!r} must be a path inside the repository")
            elif not SPEC_LAYOUT.match(spec):
                warnings.append(f"criteria.json: spec {spec!r} doesn't follow the layout specs/<NNN>-<short-name>/spec.md")
            if intent_text is not None and spec not in intent_text:
                warnings.append(f"INTENT.md doesn't name the spec {spec}: point to it")
        elif root is not None and any(Path(root).glob("specs/*/spec.md")):
            warnings.append("this repository keeps specs (specs/*/spec.md) but criteria.json names none: "
                            "set \"spec\" to the task's spec")
    return errors, warnings


def lint_behaviours(intent_text, criteria_text, root, flow):
    """lint() for the behaviour flow: INTENT.md's own rules (behaviours, ids, Size, Status), plus the placeholder,
    vague-word, large-task and spec rules the criteria flow has. Anything that can't be evaluated is an error."""
    errors, warnings = [], []
    if flow == "conflict":
        errors.append("flow conflict: INTENT.md says `Flow: behaviours` but criteria.json exists (keep one flow)")
    if intent_text is None:
        return errors + ["INTENT.md can't be read"], warnings
    base_errors, base_warnings = lint(intent_text, None, None, flow="criteria")   # placeholders and vague words
    errors += base_errors
    warnings += base_warnings
    if flow == "conflict":
        return errors, warnings
    mod, why = behaviours_module()
    if mod is None:
        return errors + [f"behaviour flow can't be evaluated: {why}"], warnings
    try:
        p = mod.parse_intent(intent_text)
    except Exception as e:
        return errors + [f"behaviour flow can't be evaluated: {type(e).__name__}: {e}"], warnings
    errors += [f"INTENT.md: {e}" for e in p["errors"]]
    warnings += p.get("warnings", [])
    if p["size"] in ("M", "L"):
        heads = [h.strip().lower() for h in re.findall(r"^#+\s*(.+)$", strip_code(intent_text), re.M)]
        for sec in LARGE_SECTIONS:
            if not any(h.startswith(sec.lower()) for h in heads):
                warnings.append(f"INTENT.md: no '## {sec}' section (expected for a medium or large task)")
    spec = p.get("spec")
    if spec:
        if spec.startswith("/") or ".." in Path(spec).parts:
            errors.append(f"INTENT.md: Spec {spec!r} must be a path inside the repository")
        elif not SPEC_LAYOUT.match(spec):
            warnings.append(f"INTENT.md: Spec {spec!r} doesn't follow the layout specs/<NNN>-<short-name>/spec.md")
    elif root is not None and any(Path(root).glob("specs/*/spec.md")):
        warnings.append("this repository keeps specs (specs/*/spec.md) but INTENT.md names none: "
                        "add a `Spec:` header line naming the task's spec")
    return errors, warnings


def read_or_none(path):
    try:
        return path.read_text()
    except Exception:
        return None


def trace_problems(ctx, crit):
    """Medium/large task: trace.md must exist and name every criterion (every behaviour, in the behaviour flow)."""
    if not is_large(crit):
        return []
    trace = ctx.work / "trace.md"
    if not trace.exists():
        return [f"no {ctx.rel(trace)}: write the consistency map (criterion → code → proof) before the evaluator"]
    text = read_or_none(trace)
    if text is None:   # counts as missing: a crash here would let the held session go
        return [f"{ctx.rel(trace)} can't be read as text: write it again (criterion → code → proof)"]
    items = crit.get("behaviours" if crit.get("flow") == "behaviours" else "criteria", []) or []
    missing = [str(c.get("id")) for c in items
               if not re.search(r"\b" + re.escape(str(c.get("id"))) + r"\b", text)]
    return [f"{ctx.rel(trace)} leaves out: {', '.join(missing)}"] if missing else []


def prospective(path, data):
    """Content of the file after this edit-tool call, or None if it can't be computed."""
    ti = data.get("tool_input") or {}
    tool = data.get("tool_name")
    if tool == "Write":
        return ti.get("content")
    cur = read_or_none(Path(path))
    if cur is None:
        return None
    edits = [ti] if tool == "Edit" else (ti.get("edits") or [] if tool == "MultiEdit" else None)
    if edits is None:
        return None
    for e in edits:
        old, new = e.get("old_string"), e.get("new_string")
        if old is None or new is None or old not in cur:
            return None
        cur = cur.replace(old, new) if e.get("replace_all") else cur.replace(old, new, 1)
    return cur


def newly_locked(ctx, criteria_text):
    """Files this criteria.json version newly protects that already have content: approving it
    locks that content too, so the human must read them, not only the criteria."""
    try:
        new = json.loads(criteria_text or "")
    except Exception:
        return []
    old = ctx.load_criteria() or {}
    def named(c):
        out = set(c.get("protected_tests", []) or []) if isinstance(c, dict) else set()
        if isinstance(c, dict) and isinstance(c.get("spec"), str):
            out.add(c["spec"])
        return out
    out = []
    for rel in sorted(named(new) - named(old)):
        f = ctx.root / rel
        if f.is_file() and f.stat().st_size:
            out.append(f"approving this also locks the current content of {rel}: read that file first")
    return out


def quality_note(ctx, path, data):
    """Lint of the version being approved, for the approval prompt."""
    is_intent, is_criteria = ctx.same(path, ctx.intent), ctx.same(path, ctx.criteria)
    if not (is_intent or is_criteria):
        return ""
    new = prospective(path, data)
    if new is None:
        return ""
    intent = new if is_intent else read_or_none(ctx.intent)
    criteria = new if is_criteria else read_or_none(ctx.criteria)
    errors, warnings = lint(intent, criteria, ctx.root)
    if is_criteria:
        warnings = newly_locked(ctx, criteria) + warnings
    mapping = ""
    if is_intent and flow_from(intent, True, criteria is not None) == "behaviours":
        mapping = " " + mapping_state(ctx, intent)
    if not errors and not warnings:
        return " Quality check of this version: no finding." + mapping
    items = [f"✗ {e}" for e in errors] + [f"• {w}" for w in warnings]
    return (" Quality check of this version: " + " | ".join(items[:8]) + (" | …" if len(items) > 8 else "")
            + mapping)


def sha256_text(text):
    return hashlib.sha256(text.encode()).hexdigest()


def is_mapper(data):
    agent = str(data.get("agent_type") or "")
    return agent == MAPPER[0] or agent.endswith(":" + MAPPER[0])


def write_mapping_seal(ctx):
    """Records which draft behaviours example-mapper read (draft.md as it stood when mapping.md was written: each
    text's hash, and which were critical), so a behaviour changed since shows in the prompt, and vouches for
    mapping.md, so a mapping rewritten any other way does too."""
    behaviours, critical = {}, []
    mod, why = behaviours_module()
    text = read_or_none(ctx.work / "draft.md")
    if mod is not None and text is not None:
        parsed = mod.parse_intent(text)["behaviours"]
        behaviours = {b["id"]: sha256_text(b["text"]) for b in parsed}
        critical = sorted(b["id"] for b in parsed if b["critical"])
    else:
        ctx.log("mapping sealed without behaviours: " + (why or "draft.md can't be read"))
    ctx.vouch(ctx.mapping.name)
    ctx.write_record(ctx.mapping_seal, json.dumps({"behaviours": behaviours, "critical": critical}) + "\n")


def agent_record(ctx, kind, *ids):
    """The file that keeps one thing Lodestar remembers of an agent: `given` (note_given), `before` (note_before) or
    `listed` (silence). `ids` come from Claude Code: hashed, never used as a file name."""
    return ctx.agents / (hashlib.sha256("\0".join(map(str, ids)).encode()).hexdigest()[:16] + "." + kind)


def keep_record(ctx, path, value):
    """Writes one of those records and vouches for it (integrity.py), so that one changed or deleted since isn't taken
    for one never written. Raises when it can't; never creates the working folder."""
    mod, why = kit_module("integrity")
    if mod is None:
        raise RuntimeError(why)
    path.parent.mkdir(exist_ok=True)
    mod.write(ctx.work, path.relative_to(ctx.work).as_posix(), json.dumps(value))


def read_record(ctx, path):
    """What keep_record wrote there, or None when it never did. Raises when it was changed or deleted since."""
    state = ctx.integrity_of(path.relative_to(ctx.work).as_posix())
    if state == "unrecorded" and not path.exists():
        return None
    if state != "same":
        raise ValueError(f"the record was {state} outside Lodestar")
    return json.loads(path.read_text())


def drop_record(ctx, path):
    """Deletes one of those records once it has served, from the manifest too: it isn't one that went missing."""
    path.unlink()
    ctx.vouch(path.relative_to(ctx.work).as_posix())


RUN_KEY = ""   # in what note_given keeps, the token of this start: no test file has an empty path


def run_of(ctx, data):
    """The token of this reviewer's last start, which tells a second save in one run from a later round (points.py), or
    None when its start wasn't seen or can't be read back: its save then replaces no earlier one."""
    try:
        return (read_record(ctx, agent_record(ctx, "given", data["agent_id"])) or {}).get(RUN_KEY)
    except Exception:
        return None


def note_given(ctx, data):
    """A test reviewer starts, or is resumed: keeps what it is given to judge (behaviours.judged, for each mapped test
    file that exists), since its review counts for that, not for what is there when it is saved. Never raises."""
    if not reviewer_name(data) or not data.get("agent_id") or not ctx.work.is_dir():
        return
    record = agent_record(ctx, "given", data["agent_id"])
    try:
        mod, why = behaviours_module()
        if mod is None:
            raise RuntimeError(why)
        intent, tmap = mod.parse_intent(read_or_none(ctx.intent) or ""), mod.load_map(ctx.work)[0] or {}
        given = {rel: mod.judged(ctx.root, ctx.work, intent, tmap, rel) for rel in tmap if (ctx.root / rel).is_file()}
        keep_record(ctx, record, dict(given, **{RUN_KEY: os.urandom(8).hex()}))
    except Exception as e:
        ctx.log(f"what {data.get('agent_type')} is given wasn't recorded: {type(e).__name__}: {e}")
        try:   # the save must find a start it can't read back, not one that nobody saw
            kit_module("integrity")[0].expect(ctx.work, record.relative_to(ctx.work).as_posix())
        except Exception as again:
            ctx.log(f"nor that it wasn't: {type(again).__name__}: {again}")


def given_to(ctx, data, rel):
    """(what this reviewer was given for `rel` at its last start, None), or (None, why) when that start can't tell: its
    review then doesn't count. (None, None): its start wasn't seen (an older Claude Code, hooks registered without
    SubagentStart), so what is there at the save stands for it, as before."""
    agent, unreadable = (data or {}).get("agent_id"), "what its reviewer was given can't be read back"
    if not agent:
        return None, None
    try:
        given = read_record(ctx, agent_record(ctx, "given", agent))
    except Exception:
        return None, unreadable
    if given is None:   # not seen, unless something is there that isn't a folder Lodestar can write in
        usable = ctx.agents.is_dir() and os.access(str(ctx.agents), os.W_OK | os.X_OK)
        return None, unreadable if os.path.lexists(str(ctx.agents)) and not usable else None
    return (given[rel], None) if rel in given else (None, "it was missing or not mapped when its reviewer started")


def own_reviewer(folder):
    """The only reviewer this folder of reviews/ names: `promises`, but also `test-reviewer-promises`, as reviewers
    sometimes write in a folder of their own making (issue 87). None when it names none or both: reviewers at work
    together would share it."""
    named = [n for n in REVIEWERS.values() if n in folder.casefold()]
    return named[0] if len(named) == 1 else None


def own_saves(ctx, reviewer, cmd):
    """[(file, its test file)] for the reviews a shell command of this reviewer names, in its own folder first, then
    in each stray one. The file's name is enough: commands often reach the folder with `cd` or a variable."""
    mod = behaviours_module()[0]
    tmap = (mod.load_map(ctx.work)[0] if mod is not None else None) or {}
    def plain(s):   # without what the shell takes away from a name that needed quotes or escapes
        return re.sub(r"[\\\"']", "", s)
    def names(rel):   # the whole name: neither `a%2Ftests%2Ftest_x.py.md` nor `tests%2Ftest_x.py.md.bak` is
        return re.search(r"(?<![\w%.@+-])" + re.escape(plain(mod.key_of(rel) + ".md")) + r"(?![\w%.@+-])", plain(cmd))
    named = [rel for rel in sorted(tmap) if names(rel)]
    if not named:
        return []
    base = ctx.work / REVIEWS_DIR
    there = base.iterdir() if base.is_dir() else []
    strays = sorted(f for f in there if f.name != reviewer and own_reviewer(f.name) == reviewer)
    return [(folder / (mod.key_of(rel) + ".md"), rel) for folder in [base / reviewer] + strays for rel in named]


def review_there(f):
    """A review's fingerprint, None when there is no such file, False when something is there that can't be read."""
    fp = kit_module("integrity")[0].fingerprint(f)
    return fp if fp is not None else None if file_state(f) == b"M" else False


def note_before(ctx, data, cmd):
    """Before a test reviewer's shell command that names reviews of its own: keeps what is there (review_there), so that
    what the command itself writes can be told from it. Never raises."""
    reviewer = reviewer_name(data)
    try:
        saves = own_saves(ctx, reviewer, cmd) if reviewer else []
        if saves:
            keep_record(ctx, agent_record(ctx, "before", data.get("agent_id"), data.get("tool_use_id")),
                        {f.relative_to(ctx.work).as_posix(): review_there(f) for f, _ in saves})
    except Exception as e:
        ctx.log(f"reviews before a command of {data.get('agent_type')} not recorded: {type(e).__name__}: {e}")


def seal_shell_saves(ctx, data):
    """After a test reviewer's shell command: a review of its own that the command names, and whose text is new since
    just before, is its save, and counts like one made with the Write tool. The hook can't see which files a command
    changed, so a text that was already there is somebody's, nobody knows whose: it isn't sealed. Never raises."""
    reviewer = reviewer_name(data)
    if not reviewer:
        return
    try:
        saves = own_saves(ctx, reviewer, str((data.get("tool_input") or {}).get("command") or ""))
        if not saves:
            return
        record = agent_record(ctx, "before", data.get("agent_id"), data.get("tool_use_id"))
        before = read_record(ctx, record)
        if before is None:
            raise ValueError("what was there before the command wasn't recorded")
        drop_record(ctx, record)
        sealed, said = set(), []
        for f, rel in saves:
            # No entry in `before`: a stray folder that the command itself made, so nothing was there.
            was, now = before.get(f.relative_to(ctx.work).as_posix()), review_there(f)
            if rel in sealed or not now or now == was:
                continue
            if was is False:
                ctx.log(f"review not sealed ({reviewer}, {rel}): what was there before the command couldn't be read")
                continue
            sealed.add(rel)   # its own folder comes first: a stray copy of the same save is left alone
            said.append(seal_review_write(ctx, reviewer, f.name, data, f))
        tell_rounds(said)
    except Exception as e:
        ctx.log(f"review not sealed ({reviewer}, saved through the shell): {type(e).__name__}: {e}")


def seal_review_write(ctx, reviewer, name, data=None, saved=None):
    """A test reviewer just wrote reviews/<reviewer>/<name>, or `saved` in a stray folder of its own, which is then copied
    there: seal it with the fingerprints of the test file, the claimed behaviours and the mutation report it was given,
    which also puts its points in this reviewer's list.
    Whatever goes wrong leaves the review unsealed (it doesn't count) and is logged, never raised. Returns the round's
    summary for the human when this review ends one (round_summary), else None."""
    try:
        mod, why = behaviours_module()
        if mod is None:
            ctx.log(f"review not sealed: {why}")
            return
        key = name[:-3] if name.endswith(".md") else ""
        rel = mod.rel_of(key)
        if not key or mod.key_of(rel) != key:
            ctx.log(f"review not sealed: {name} is not <key>.md")
            return
        tmap, why = mod.load_map(ctx.work)
        if tmap is None:
            ctx.log(f"review not sealed: {why}")
            return
        intent = mod.parse_intent(read_or_none(ctx.intent) or "")
        given, why = given_to(ctx, data, rel) if rel in tmap else (None, f"{rel} is not in {mod.MAP_NAME}")
        if not why:
            own = mod.review_file(ctx.work, reviewer, rel)
            if saved is not None and not (own.exists() and os.path.samefile(str(saved), str(own))):
                own.parent.mkdir(exist_ok=True)
                replace_file(own, saved.read_bytes())
            why = mod.seal_review(ctx.root, ctx.work, intent, tmap, reviewer, rel, given, run_of(ctx, data))
        ctx.log(f"review not sealed ({reviewer}, {rel}): {why}" if why else f"review sealed: {reviewer} {rel}")
        if not why:
            fields = metrics_helper("review_fields", read_or_none(ctx.work / REVIEWS_DIR / reviewer / name) or "")
            verdict, behaviours, judged = fields or (None, {}, {})
            earlier = metrics_helper("count", ctx.work, "review", {"reviewer": reviewer, "file": rel}) or 0
            seal = given or (mod.read_seals(ctx.work) or {}).get(f"{reviewer}/{key}")   # the version it was given
            metric(ctx, data, "review", reviewer=reviewer, file=rel, verdict=verdict, behaviours=behaviours,
                   mutants_judged=judged, round=earlier + 1, **(mod.open_and_notes(ctx.work, reviewer, rel) or {}),
                   fingerprint=seal.get("file") if isinstance(seal, dict) else None)
            return round_summary(ctx, mod, in_force(ctx, intent), tmap, rel, reviewer)
    except Exception as e:
        ctx.log(f"review not sealed: {type(e).__name__}: {e}")


def tell_rounds(summaries):
    """Tells the human how review rounds ended. A hook prints one JSON object at most, whatever ended in one call."""
    if any(summaries):
        emit_json({"systemMessage": "\n".join(s for s in summaries if s)})


def round_summary(ctx, mod, intent, tmap, rel, reviewer):
    """When a file's review round ends (both reviews count, or a repeat review rejects, as only its reviewer was asked):
    each reviewer's one-line verdict, for the human (tell_rounds). None before that. A courtesy: whatever fails here is
    logged, and the seal stands."""
    try:
        fresh = mod.fresh_verdicts(ctx.root, ctx.work, intent, tmap, rel)
        repeat = all(mod.review_file(ctx.work, name, rel).exists() for name in mod.REVIEWERS)
        if len(fresh) < len(mod.REVIEWERS) and not (repeat and fresh.get(reviewer) == "REJECT"):
            return None
        outcome = mod.review_status(ctx.root, ctx.work, intent, tmap, rel)[0]
        votes = list(fresh.values())
        lines = [f"[Lodestar] review round for {rel}: {outcome} ({votes.count('ACCEPT')} ACCEPT, "
                 f"{votes.count('REJECT')} REJECT)"]
        for name in mod.REVIEWERS:
            if name not in fresh:
                lines.append(f"- {name}: no current review")
                continue
            finding = first_finding(read_or_none(mod.review_file(ctx.work, name, rel)) or "")
            lines.append(f"- {name}: {fresh[name] or 'no verdict line'}" + (f" — {finding}" if finding else ""))
        return "\n".join(lines)
    except Exception as e:
        ctx.log(f"review round summary skipped: {type(e).__name__}: {e}")
        return None


def first_finding(text):
    """The first item under a review's `## Blocking` (or `## Findings`), as one short line; "" when there is none."""
    inside = False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line[3:].strip().lower() in ("blocking", "findings")
            continue
        item = re.sub(r"^\s*(?:[-*]|\d+[.)])\s*", "", line).strip()
        if inside and item and item.lower() not in ("none", "none."):
            return one_line(item, 80)
    return ""


def mapping_state(ctx, intent_text):
    """One line for INTENT.md's approval prompt: did Example Mapping run on these exact behaviours, on an earlier
    draft, or not at all. A mapping whose seal is missing, unreadable or doesn't match its content counts as not
    run. A soft gate: the line informs the human, the decision stays "ask"."""
    try:
        mod, why = behaviours_module()
        if mod is None:
            return f"Example Mapping: can't be judged ({why})."
        p = mod.parse_intent(intent_text or "")
        small = " (For a small task this line is informative only.)" if p["size"] == "S" else ""
        try:
            seal = json.loads(ctx.mapping_seal.read_text())
            sealed, critical = seal["behaviours"], seal["critical"]   # a seal without the flags counts as not run
            ok = (isinstance(sealed, dict) and isinstance(critical, list)
                  and ctx.intact(ctx.mapping.name, ctx.mapping_seal.name))
        except Exception:
            ok = False
        if not ok:
            return "Example Mapping: not run." + small
        since = [b["id"] for b in p["behaviours"]   # the text or the (critical) flag changed, or it's new
                 if sealed.get(b["id"]) != sha256_text(b["text"]) or (b["id"] in critical) != b["critical"]]
        if not since:
            return "Example Mapping: ran on these behaviours." + small
        return f"Example Mapping: ran on an earlier draft; changed or added since: {', '.join(since)}." + small
    except Exception as e:
        return f"Example Mapping: can't be judged ({type(e).__name__}: {e})."


# ---------------------------------------------------------------- verification
def progress_to_stderr(msg):
    """CLI progress: check and close can run for minutes (every verify command) and must not look stuck.
    stderr keeps the report on stdout unchanged; flushed so each line shows as it happens."""
    sys.stderr.write(msg + "\n")
    sys.stderr.flush()


def behaviour_problems(ctx, c, results=None):
    """The behaviour flow's own done conditions: (problems, notes), one line each. Problems make check fail
    (coverage against test-map.json, every changed test file mapped, every mapped file accepted by both test
    reviewers); notes are shown and never fail (a deleted test file, a non-Python target, points left behind). Anything that can't be
    evaluated is a problem, never a pass. `results` (a dict, for the stage list) gets the counts per stage."""
    results = {} if results is None else results
    mod, why = behaviours_module()
    if mod is None:
        results["tests"] = [why]
        return [f"behaviour flow can't be evaluated: {why}"], []
    try:
        tmap, why = mod.load_map(ctx.work)
        if tmap is None:
            results["tests"] = [why]
            return [why], []
        problems, notes = mod.coverage_report(ctx.root, c, tmap)
        more, more_notes = guard_report(ctx, mod, tmap)
        results["tests"] = problems + more
        reviews = mod.review_problems(ctx.root, ctx.work, c, tmap)
        present = [rel for rel in sorted(tmap) if (ctx.root / rel).is_file()]
        results["reviews"] = (len(present) - len(reviews), len(present),
                              any(" rejected by " in p or " review limit reached " in p for p in reviews))
        needs = [rel for rel in present if mod.python_targets(c, tmap[rel])]
        results["mutants"] = (sum(1 for rel in needs if mod.mutants_fp(ctx.work, rel) is not None), len(needs))
        return problems + more + reviews, (notes + more_notes + mod.mutation_notes(ctx.work, tmap)
                                              + mod.review_notes(ctx.root, ctx.work, c, tmap))
    except Exception as e:
        results["tests"] = [f"{type(e).__name__}: {e}"]
        return [f"behaviour flow can't be evaluated: {type(e).__name__}: {e}"], []


# ---------------------------------------------------------------- shell commands
class Interrupted(BaseException):
    """A signal that ends the kit arrived while a command ran (run_shell only)."""


def signal_group(proc, signum):
    """Sends signum to the command and everything it started (its process group); to the command alone where
    there are no process groups. False when nothing is left to receive it."""
    try:
        if hasattr(os, "killpg"):
            os.killpg(proc.pid, signum)
        elif proc.poll() is None:
            proc.send_signal(signum)
        else:
            return False   # already reaped: its pid may belong to another process by now
        return True
    except OSError:
        return False


def stop_group(proc, signum):
    """Stops the command and everything it started: signum first, so they can clean up (a nested check stops its
    own commands), then SIGKILL after STOP_GRACE. What moved to another session isn't in the group: it isn't
    stopped, and never waited for, even when it holds the output."""
    signal_group(proc, signum)
    end = time.monotonic() + STOP_GRACE
    while time.monotonic() < end:
        proc.poll()   # reaps the shell, which would otherwise still count as a member of its group
        if not signal_group(proc, 0):
            break
        time.sleep(0.02)
    else:
        signal_group(proc, getattr(signal, "SIGKILL", signal.SIGTERM))
    try:
        proc.wait(timeout=STOP_GRACE)
    except subprocess.TimeoutExpired:
        pass
    for stream in (proc.stdout, proc.stderr):
        if stream:
            stream.close()


def run_shell(cmd, cwd, timeout, quiet=False, **kw):
    """(exit code, stdout then stderr) of a command run by the shell, with `kw` for Popen. `quiet` drops the output.
    Raises subprocess.TimeoutExpired past the timeout, once everything the command started is stopped.

    The command runs in its own session, so its whole group can be stopped. The terminal's Ctrl-C and hang-up no
    longer reach it there: a signal that ends the kit meanwhile stops the group first, then takes its usual effect.
    SIGKILL can't be caught: the command then goes on."""
    got, state = [], {"hold": True}   # hold: only note the signal (the command is being started or stopped)

    def on_signal(signum, frame):
        got.append(signum)
        if not state["hold"]:
            state["hold"] = True
            raise Interrupted()

    previous = {}
    try:
        for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGQUIT"):
            signum = getattr(signal, name, None)
            if signum is not None and signal.getsignal(signum) not in (signal.SIG_IGN, None):
                previous[signum] = signal.signal(signum, on_signal)
    except ValueError:
        pass   # not the main thread: no handler can be set, and none is needed there
    out = subprocess.DEVNULL if quiet else subprocess.PIPE
    try:
        proc = subprocess.Popen(cmd, shell=True, cwd=str(cwd), stdout=out, stderr=out, text=True,
                                start_new_session=hasattr(os, "killpg"), **kw)
        try:
            state["hold"] = False
            if got:
                raise Interrupted()
            stdout, stderr = proc.communicate(timeout=timeout)
            state["hold"] = True
        except BaseException:
            state["hold"] = True
            stop_group(proc, got[0] if got else signal.SIGTERM)
            raise
        return proc.returncode, (stdout or "") + (stderr or "")
    except Interrupted:
        pass   # handled below, once the handlers are back
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
        if got:   # its usual effect: KeyboardInterrupt for Ctrl-C, the end of the process for the others
            os.kill(os.getpid(), got[0])
    raise KeyboardInterrupt


def check(ctx, progress=None, data=None):
    """Returns (done, report), and records the result (metric "check", how "ran"). `progress` (CLI only, never the
    hooks) is told what runs as it runs; `data` is the hook's input, for the metric's session."""
    started = time.monotonic()
    results = {}
    ok, report = run_check(ctx, progress, results)
    report = with_stages(ctx, report, results)
    metric_check(ctx, data, ok, report, "ran", time.monotonic() - started)
    return ok, report


VERDICT_LINES = ("EVERYTHING MATCHES THE INTENT.", "NOT DONE.")


def with_stages(ctx, report, results):
    """check's report with the stage list as its last block, just above the verdict line. A display only: any
    failure in it leaves the report as it was (logged), so it never changes check's verdict or a Stop."""
    try:
        stages = stage_list(ctx, results)
    except Exception as e:
        try:
            ctx.log(f"stage list skipped: {type(e).__name__}: {e}")
        except Exception:
            pass
        return report
    if not stages:
        return report
    lines = report.split("\n")
    if lines and lines[-1] in VERDICT_LINES:
        return "\n".join(lines[:-1] + [stages, lines[-1]])
    return report + "\n" + stages


def stage_list(ctx, results):
    """The task's stages as check saw them, one line each: `[done]`, `[pending]` or `[failing]`, then the stage and
    a count (`[pending] reviews: 4/6 files accepted`). The same stages as the session's task list (METHOD.md);
    the behaviour flow adds draft, Example Mapping, tests, reviews and mutants. A stage check didn't reach (the
    intent isn't approved) is pending. Lines marked "(informative)" never block."""
    if os.environ.get("INTENT_STAGE_CRASH") == "1":   # tests: a crash here must change nothing
        raise RuntimeError("stage list crash (INTENT_STAGE_CRASH=1)")
    flow = results.get("flow")
    if flow not in ("behaviours", "criteria"):
        return ""
    out = []

    def add(state, name, detail=None):
        out.append(f"[{state}] {name}" + (f": {detail}" if detail else ""))
    reached = "approval" not in results   # set only when check stopped at the approval
    if flow == "behaviours":
        add("done", "draft")
        state = mapping_state(ctx, read_or_none(ctx.intent) or "")
        if state.startswith("Example Mapping: ran on these behaviours"):
            add("done", "Example Mapping")
        else:
            add("pending", "Example Mapping", one_line(state.split(": ", 1)[-1], 80) + " (informative)")
    if not reached:
        add("failing", "approval", one_line(results["approval"], 80))
    elif results.get("quality"):
        add("failing", "approval", f"{results['quality']} intent quality error(s)")
    else:
        add("done", "approval")
    if flow == "behaviours":
        tests = results.get("tests")
        if tests is None:
            add("pending", "tests")
        elif tests:
            add("failing", "tests", f"{len(tests)} coverage problem(s)")
        else:
            add("done", "tests", "every behaviour covered")
        rev = results.get("reviews")
        if rev is None:
            add("pending", "reviews")
        else:
            accepted, total, rejected = rev
            add("done" if accepted == total else "failing" if rejected else "pending", "reviews",
                f"{accepted}/{total} files accepted")
        mut = results.get("mutants")
        if mut is None:
            add("pending", "mutants")
        elif mut[1] == 0:
            add("done", "mutants", "no critical Python target")
        else:
            add("done" if mut[0] == mut[1] else "pending", "mutants", f"{mut[0]}/{mut[1]} reports")
    chk = results.get("checks")
    if chk is None:
        add("pending", "checks")
    else:
        passed, total, manual = chk
        detail = f"{passed}/{total} passing" + (f", {manual} manual" if manual else "")
        add("done" if passed == total else "failing", "checks", detail)
    if results.get("trace") is not None:
        add("failing" if results["trace"] else "done", "trace")
    ev = results.get("evaluator")
    if ev is None:
        add("pending", "evaluator")
    elif ev == "PASS":
        add("done", "evaluator")
    else:
        add("pending" if ev == "none" else "failing", "evaluator",
            {"none": "no verdict yet", "FAIL": "FAIL", "unsealed": "PASS not recorded by the agent",
             "stale": "PASS is stale"}.get(ev, ev))
    return "\n".join(out)


def metric_check(ctx, data, ok, report, how, seconds):
    """The "check" metric: the result, how many ✗ lines (a failed command's output, indented, doesn't count),
    whether it ran or was reused, and how long it took."""
    failing = sum(1 for l in report.splitlines() if l.startswith("✗") or l.startswith("  ✗ "))
    metric(ctx, data, "check", ok=ok, failing=failing, how=how, seconds=round(seconds, 3))


def run_check(ctx, progress=None, found=None):
    """(ok, report). `found` (a dict) gets what each stage gave, for the stage list (stage_list)."""
    found = {} if found is None else found
    say = progress or (lambda msg: None)
    lines, ok = [], True
    found["flow"] = ctx.flow()
    probs = ctx.lock_problems()
    if probs:
        found["approval"] = probs[0]
        return False, "FAILED — intent:\n" + "\n".join("  ✗ " + p for p in probs)
    flow = ctx.flow()
    c = ctx.load_criteria()
    if flow == "behaviours" and c is None:   # unreadable INTENT.md or a missing/broken module: never done
        why = getattr(ctx, "flow_error", None) or "behaviour flow can't be evaluated"
        found["approval"] = why
        return False, f"✗ {why}\nNOT DONE."
    errors, _ = lint(read_or_none(ctx.intent), read_or_none(ctx.criteria), ctx.root, flow)
    spec = ctx.spec_file(c)
    if ctx.spec_problem(c):
        errors.append(ctx.spec_problem(c))
    elif spec is not None and not spec.exists():
        where = "INTENT.md" if flow == "behaviours" else "criteria.json"
        errors.append(f"the spec named in {where} is missing: {ctx.rel(spec)}")
    for e in errors:
        ok = False
        lines.append(f"✗ intent quality: {e} (run {script_cmd()} lint)")
    found["quality"] = len(errors)
    counts = found["checks"] = [0, 0, 0]   # passed, run, manual
    # Criteria often share one slow command (a whole test module): run each distinct command once per check and
    # reuse its result. Keyed by the exact string, no normalisation: two spellings of one command run twice.
    # Nothing outlives this call; reusing a whole unchanged check is the Stop hook's job (check_key).
    results = {}
    for crit in c.get("criteria", []):
        cmd = crit.get("verify", "manual")
        if cmd == "manual":
            counts[2] += 1
            lines.append(f"• {crit['id']} {crit['text']} — manual check (by the evaluator)")
            continue
        key = cmd if isinstance(cmd, str) else repr(cmd)   # a malformed (unhashable) verify must not crash check
        if key in results:
            first, passed, out = results[key]
            say(f"  {'✓' if passed else '✗'} {crit['id']} reuses {first}'s run")
        else:
            say(f"  {crit['id']} running: {cmd}")
            started = time.monotonic()
            try:
                code, out = run_shell(cmd, ctx.root, TIMEOUT)
                passed = code == 0
            except subprocess.TimeoutExpired:
                passed, out = False, f"timed out ({TIMEOUT} s)"
            results[key] = (crit["id"], passed, out)
            say(f"  {'✓' if passed else '✗'} {crit['id']} ({time.monotonic() - started:.1f} s)")
        ok &= passed
        counts[0] += int(passed)
        counts[1] += 1
        lines.append(f"{'✓' if passed else '✗'} {crit['id']} {crit['text']}")
        if not passed:
            lines += ["    " + l for l in out.strip().splitlines()[-12:]]
    ctx.forget()   # the verify commands may have changed files: what git said before them is stale
    if flow == "behaviours":   # after the Checks commands: coverage and guard, then reviews (§8's order)
        problems, notes = behaviour_problems(ctx, c, found)
        for p in problems:
            ok = False
            lines.append(f"✗ {p}")
        lines += [f"• {n}" for n in notes]
    traced = trace_problems(ctx, c)
    found["trace"] = traced if is_large(c) else None
    for t in traced:
        ok = False
        lines.append(f"✗ consistency pass: {t}")
    if not ctx.eval.exists():
        ok = False
        found["evaluator"] = "none"
        lines.append("✗ no verdict from the independent evaluator yet (intent-evaluator agent)")
    else:
        text = read_or_none(ctx.eval)   # never raises: a Stop that trips over it would let the session go
        if text is None:
            ok = False
            found["evaluator"] = "unsealed"
            lines.append("✗ the verdict can't be read: run the intent-evaluator agent again")
        elif text.strip().splitlines()[:1] != ["VERDICT: PASS"]:
            ok = False
            found["evaluator"] = "FAIL"
            lines.append(f"✗ evaluator verdict: FAIL (see {ctx.rel(ctx.eval)})")
        elif not (seal := ctx.read_seal()) or not ctx.intact(ctx.eval.name, ctx.seal.name):
            ok = False
            found["evaluator"] = "unsealed"
            lines.append("✗ PASS verdict not recorded by the intent-evaluator agent: run it again")
        elif seal.get("tree") not in (ctx.verdict_tree(), ctx.tree()):
            # A roadmap-only change keeps the PASS (verdict_tree). The full tree also matches a seal written by a kit
            # from before ROADMAP.md was set aside (an older plugin, or the copy a repository's settings run): it
            # means nothing at all changed, so it is never looser than the verdict fingerprint.
            ok = False
            found["evaluator"] = "stale"
            lines.append("✗ PASS verdict is stale: the code changed since, run the evaluator again")
        else:
            found["evaluator"] = "PASS"
            lines.append("✓ independent evaluator: PASS")
    lines.append("EVERYTHING MATCHES THE INTENT." if ok else "NOT DONE.")
    return ok, "\n".join(lines)


def state_summary(ctx):
    if not (ctx.intent.exists() or ctx.lock.exists() or ctx.lock_lost()):
        return "missing (write it before coding)"
    probs = ctx.lock_problems()
    return "approved" if not probs else "NOT approved — " + "; ".join(probs)


# ---------------------------------------------------------------- hooks
def specs_note(ctx):
    """The session start's "Specs in this repository" note. It names where the task's flow records the spec:
    criteria.json "spec" in the criteria flow only; INTENT.md's Spec: line otherwise (a branch with no intent yet
    is in the default behaviour flow, which refuses a criteria.json)."""
    where = "in criteria.json \"spec\"" if ctx.flow() == "criteria" else "on INTENT.md's `Spec:` line"
    specs = ctx.repo_specs()
    if specs:
        shown = ", ".join(ctx.rel(f) for f in specs[:10]) + (" …" if len(specs) > 10 else "")
        return (f"This repository keeps specs (Spec Kit layout): {shown}. Name the task's spec {where} "
                "(an existing one, or a new specs/<NNN>-<short-name>/spec.md with the next number). "
                "That spec holds the prose requirements and is approved like INTENT.md; INTENT.md points to it "
                "and keeps Clarifications and Decisions. It stays in the repository at close.")
    return ("This repository keeps no specs: keep the requirements in the working folder only, and write nothing "
            "else to the repository for them. Only if the human decides to start keeping specs here: record that "
            f"decision in INTENT.md, write the spec to specs/001-<short-name>/spec.md, and name it {where}.")


def cut_notice(where=None):
    """The line that ends a text cut to fit CONTEXT_BUDGET: it names the file holding the rest, when there is one."""
    rest = f"read {where} for the rest" if where else "the rest is left out"
    return f"\n[Lodestar] cut to fit Claude Code's 10,000-character limit on hook output: {rest}."


def fit_text(text, budget=CONTEXT_BUDGET, where=None):
    """`text` as it is when it fits `budget` characters (Python characters, as Claude Code counts them); otherwise
    its head, cut at a line when that loses little (mid-line otherwise), then cut_notice(where). The notice counts
    in the budget, so the result always fits."""
    text = str(text)
    if len(text) <= budget:
        return text
    notice = cut_notice(where)
    room = budget - len(notice)
    if room <= 0:
        return notice.strip()[:budget]
    head = text[:room]
    line = head.rfind("\n")
    if line >= room // 2:
        head = head[:line]
    return head.rstrip() + notice


def say(text):
    """Prints a hook's plain-text answer for Claude, fitted to CONTEXT_BUDGET with its final newline."""
    sys.stdout.write(fit_text(text, CONTEXT_BUDGET - 1) + "\n")


def emit_json(out):
    """Prints a hook's JSON answer with every string Claude Code passes on (systemMessage, reason,
    additionalContext, permissionDecisionReason) fitted to CONTEXT_BUDGET."""
    for key in ("systemMessage", "reason"):
        if isinstance(out.get(key), str):
            out[key] = fit_text(out[key])
    specific = out.get("hookSpecificOutput")
    if isinstance(specific, dict):
        for key in ("additionalContext", "permissionDecisionReason"):
            if isinstance(specific.get(key), str):
                specific[key] = fit_text(specific[key])
    print(json.dumps(out))


def pointer_line(where):
    """The line that stands for a file left out of a hook text for want of room."""
    return f"[Lodestar] {where} left out to fit Claude Code's 10,000-character limit: read it."


class Fitter:
    """Builds a hook text block by block within a budget: what must always be there first, then optional blocks
    in priority order, each whole when it fits, else cut with a notice naming its file, else a one-line pointer."""

    def __init__(self, budget=CONTEXT_BUDGET):
        self.budget = budget
        self.parts = []

    def room(self):
        used = sum(len(p) + 1 for p in self.parts)
        return self.budget - used

    def must(self, text):
        self.parts.append(text)

    def add(self, text, where=None, keep=0):
        """Adds `text` whole and returns True when it fits; otherwise adds its head cut to the room left (less
        `keep` characters, saved for a later block), or a pointer to `where`, and returns False."""
        room = self.room() - 1
        if len(text) <= room - keep:
            self.parts.append(text)
            return True
        room -= min(keep, room // 2)
        if room >= 400:
            self.parts.append(fit_text(text, room, where))
        elif where and len(pointer_line(where)) <= room:
            self.parts.append(pointer_line(where))
        return False

    def text(self):
        return fit_text("\n".join(self.parts), self.budget)   # the safety net: never over the budget


def method_core(ctx):
    """METHOD.md's core (the text above CORE_END) with its placeholders filled; the METHOD placeholder is the
    file's absolute path, where Claude reads the rest. A copy without the marker gives its head, cut to fit."""
    path = HERE / "METHOD.md"
    text = path.read_text()
    if CORE_END in text:
        core, rest = text.split(CORE_END, 1)
        core = core.rstrip() + rule_index(rest)
    else:
        core = fit_text(text, CONTEXT_BUDGET // 2, str(path))
    return core.replace("{WORK}", ctx.rel(ctx.work)).replace("{SCRIPT}", script_cmd()).replace("{METHOD}", str(path))


def rule_index(rest):
    """The numbered rules of METHOD.md (the text after its core) as one line of titles, so the core names every
    rule as it stands in the file: each rule's bold title, else its first clause, without parentheses."""
    titles = []
    for line in rest.split("## Rules", 1)[-1].split("\n## ", 1)[0].splitlines():
        m = re.match(r"(\d+)\.\s+(?:\*\*(.+?)\*\*|([^:.]+))", line)
        if m:
            title = re.sub(r"\s*\([^)]*\)", "", m.group(2) or m.group(3))
            titles.append(f"{m.group(1)}. {re.split(r'[:.]', title)[0].strip()}")
    return ("\nRule index (the \"Rules\" of METHOD.md): " + " · ".join(titles) + ".") if titles else ""


def one_liners(items, width=120):
    """The behaviours (or criteria) as one line each, id and the start of the text, each at most `width` long."""
    out = []
    for i in items:
        line = f"- {i.get('id')}{' (critical)' if i.get('critical') else ''}: {i.get('text')}"
        out.append(line if len(line) <= width else line[:width - 1].rstrip() + "…")
    return out


def hook_session_start(ctx, data):
    ctx.ensure_excluded()   # no mkdir: a hook never creates a working folder without a task
    cleaned = clean_stale_folders(ctx)
    ctx.keep_approved()     # a task approved by a version that kept no copy
    ctx.log(f"session-start source={data.get('source', '?')} session={(session_key(data) or 'unknown')[:8]}")
    fit = Fitter()
    fit.must(method_core(ctx))
    fit.must("\n".join([f"\n## State for branch \"{ctx.branch}\"",
                        f"Working folder: {ctx.rel(ctx.work)}/",
                        f"Intent: {state_summary(ctx)}"]))
    parts = None
    try:
        parts = task_parts(ctx)
        if parts:
            fit.must("\n".join(["\n### Where the task stands"] + parts["head"][:2] + parts["open"]))
    except Exception as e:   # the state is a courtesy: the session starts with the rest
        ctx.log(f"session-start: task state skipped: {type(e).__name__}: {e}")
    listing = "\n".join([f"\n### {parts['key'].capitalize()} in one line each (the whole text is in the file above)"]
                        + one_liners(parts["items"])) if parts else ""
    later = []   # (text, file) after the intent files, in priority order
    later.append(("\n### Specs in this repository\n" + specs_note(ctx), None))
    spec = ctx.spec_file()
    if spec is not None and spec.exists():
        later.append((f"\n### {ctx.rel(spec)} (spec in force)\n" + spec.read_text(), ctx.rel(spec)))
    if ctx.progress.exists():
        later.append(("\n### PROGRESS.md (tail)\n" + "\n".join(ctx.progress.read_text().splitlines()[-30:]),
                      ctx.rel(ctx.progress)))
    if cleaned:
        later.append(("\n".join(["\n### Other working folders"] + cleaned), None))

    def reserve(blocks):   # room for the pointers of the files that come later, so none is lost unnamed
        return sum(len(pointer_line(where)) + 1 for _, where in blocks if where)
    whole = True
    for f, title in [(ctx.intent, "INTENT.md"), (ctx.criteria, "criteria.json")]:
        if f.exists():
            whole = fit.add(f"\n### {title} (version in force)\n" + f.read_text(), ctx.rel(f),
                            keep=len(listing) + 1 + reserve(later)) and whole
    if not whole and listing:
        fit.add(listing, parts["file"], keep=reserve(later))
    for i, (text, where) in enumerate(later):
        fit.add(text, where, keep=reserve(later[i + 1:]))
    say(fit.text())


def cached_check(ctx):
    """(ok, report) of the last check kept in .check-cache (by the Stop hook or `check`), or None. Read only: never
    runs a check, so it may be stale; anything unreadable is None."""
    cached = read_cache(ctx)
    return (cached["ok"], cached["report"]) if cached else None


def read_cache(ctx):
    """.check-cache as store_check() wrote it, or None when it is missing, unreadable or of another shape."""
    try:
        cached = json.loads(ctx.check_cache.read_text())
        if isinstance(cached, dict) and isinstance(cached.get("ok"), bool) and isinstance(cached.get("report"), str):
            return cached
    except Exception:
        pass
    return None


MAX_OPEN = 15   # open done conditions shown in the task state; the rest are counted, and `check` lists them


def open_conditions(ctx):
    """The open done conditions of the last cached check, one line each: its ✗ lines, then the stages not done;
    at most MAX_OPEN, then how many more."""
    cached = cached_check(ctx)
    if cached is None:
        return ["no check has run yet (the Stop hook runs one, or intent.py check)"]
    ok, report = cached
    if ok:
        return ["none: the last check was green"]
    lines = [l.strip() for l in report.splitlines() if l.startswith("✗") or l.startswith("  ✗ ")]
    lines += [l for l in report.splitlines() if l.startswith(("[pending]", "[failing]"))]
    if len(lines) > MAX_OPEN:
        lines = lines[:MAX_OPEN] + [f"+{len(lines) - MAX_OPEN} more: run {script_cmd()} check"]
    return lines or ["the last check failed: run intent.py check to see why"]


def task_parts(ctx):
    """Where the branch's task stands, for Claude's context (SessionStart, SubagentStart), as a dict: `head` (flow,
    size, approval and the list's title), `items` (the behaviours or criteria), `open` (the open done conditions
    from the last cached check), `key` and `file` (where the items' whole text is). None when the branch has no
    task. Reads files only: never runs a check."""
    flow = ctx.flow()
    if flow not in ("behaviours", "criteria") or not ctx.intent.exists():
        return None
    c = ctx.load_criteria()
    c = c if isinstance(c, dict) else {}
    approved = ctx.lock.exists() and ctx.approved()
    key = "behaviours" if flow == "behaviours" else "criteria"
    source = ctx.intent if flow == "behaviours" else ctx.criteria
    head = [f"Flow: {flow}", f"Size: {c.get('size') or '?'}", f"Intent: {state_summary(ctx)}",
            ("Approved " if approved else "Not yet approved ") + key + f" (whole text in {ctx.rel(source)}):"]
    items = [i for i in (c.get(key) or []) if isinstance(i, dict)]
    return {"head": head, "items": items, "key": key, "file": ctx.rel(source),
            "open": ["Open done conditions (from the last check; it may be stale, and this never runs one):"]
            + ["- " + l for l in open_conditions(ctx)]}


def task_state(ctx):
    """task_parts() as lines, the items whole: flow, size, approval, the behaviours (or criteria), then the open
    done conditions. None when the branch has no task."""
    parts = task_parts(ctx)
    if not parts:
        return None
    items = [f"- {i.get('id')}: {i.get('text')}" for i in parts["items"]] or ["- (none readable)"]
    return parts["head"] + items + parts["open"]


def in_force(ctx, intent):
    """The parsed INTENT.md with its review decisions only while it is approved as it stands: a line that the human
    hasn't approved accepts no point. `check` stops at such a change before it judges any review; this keeps what the
    reviewers and the human are told true meanwhile."""
    return intent if ctx.approved() else dict(intent, decisions={})


def reviewer_lists(ctx, data, room):
    """For a test reviewer that starts or is resumed: its lists (behaviours.lists_for) in at most `room` characters,
    the files with open points first, and the folder of the ones left out. None for anyone else, or with no list yet.
    Never raises: a reviewer without this message still reads the whole file."""
    name = reviewer_name(data)
    if not name:
        return None
    try:
        mod, why = behaviours_module()
        if mod is None:
            raise RuntimeError(why)
        tmap = mod.load_map(ctx.work)[0] or {}
        entries = mod.lists_for(ctx.root, ctx.work, in_force(ctx, mod.parse_intent(read_or_none(ctx.intent) or "")), tmap,
                                name)
        if not entries:
            return None
        text = ("Your lists from earlier rounds, one per file. For the file under review, check its list first: give "
                "each point a status, then read what changed since the version you last judged.")
        for n, (line, _) in enumerate(entries):
            left = f"\n- {len(entries) - n} more: one list per file in {ctx.rel(ctx.work)}/.points/{name}/"
            if len(text) + len(line) + 1 + len(left) > room:
                return text + left
            text += "\n" + line
        return text
    except Exception as e:
        ctx.log(f"the lists of {data.get('agent_type')} weren't given: {type(e).__name__}: {e}")
        return None


def hook_subagent_start(ctx, data):
    """Gives a subagent (a reviewer, the evaluator, an implementer) the task's state as additionalContext, so it
    starts from it instead of re-reading files. Within the budget: the open conditions first, then a test reviewer's
    lists, then the items whole, or one line each, or cut, naming the file that holds them. Nothing when the branch
    has no task; never runs a check."""
    note_given(ctx, data)
    parts = task_parts(ctx)
    if not parts:
        return
    fit = Fitter()
    fit.must("\n".join([f"[Lodestar] The task on branch \"{ctx.branch}\" (working folder {ctx.rel(ctx.work)}/):"]
                       + parts["head"][:3] + parts["open"]))
    told = reviewer_lists(ctx, data, fit.room() // 2)
    if told:
        fit.must(told)
    title = parts["head"][3]
    items = [f"- {i.get('id')}: {i.get('text')}" for i in parts["items"]] or ["- (none readable)"]
    full = "\n".join([title] + items)
    fits = len(full) < fit.room()
    fit.add(full if fits else "\n".join([title] + one_liners(parts["items"])), parts["file"])
    emit_json({"hookSpecificOutput": {"hookEventName": "SubagentStart", "additionalContext": fit.text()}})


def bell_on():
    """The plugin's `bell` option (userConfig), which Claude Code passes as CLAUDE_PLUGIN_OPTION_BELL."""
    return os.environ.get("CLAUDE_PLUGIN_OPTION_BELL", "").strip().lower() in ("true", "1")


def notify_sequence(message):
    """A desktop notification as a terminal escape sequence (OSC 777), with the terminal bell first only when the
    human turned the `bell` option on. The message is one short line with no control character."""
    text = one_line(message, 100).replace(";", ",") or "Claude Code needs your attention"
    return ("\u0007" if bell_on() else "") + "\u001b]777;notify;Lodestar;" + text + "\u0007"


def hook_notification(ctx, data):
    """Claude Code waits for the human (a permission prompt, an idle prompt, a question): a desktop notification
    through terminalSequence. Writes nothing and reads no task state."""
    print(json.dumps({"terminalSequence": notify_sequence(data.get("message") or "Claude Code needs your attention")}))


def folder_ctx(ctx, folder):
    """A copy of ctx pointed at another working folder: every path in the current one is moved there."""
    other = copy.copy(ctx)
    for key, value in vars(ctx).items():
        if isinstance(value, Path) and (value == ctx.work or ctx.work in value.parents):
            setattr(other, key, folder / value.relative_to(ctx.work))
    other.take_over_records()
    return other


def keep_reason(other):
    """Why a deleted branch's working folder must stay, or None when removing it loses nothing. A renamed branch's
    task in progress, an undecided idea or a pending question all stay; what can't be read stays too."""
    if unsettled_backlog(other):
        return "a backlog item has no decision yet"
    if question_pending(other):
        return f"a question is pending in {other.needs_human.name}"
    if other.intent.exists() or other.criteria.exists():
        c = other.load_criteria()
        behaviours = other.flow() == "behaviours"
        if c is None:
            return "its INTENT.md can't be read" if behaviours else "its criteria.json is missing or unreadable"
        if c.get("status") != "done" or not other.approved():
            return ("its task isn't marked done (approved, Status: done)" if behaviours
                    else "its task isn't marked done (approved, \"status\": \"done\")")
    return None


def clean_stale_folders(ctx):
    """Session start: removes the working folders nothing needs any more, and returns one line per folder it
    removed or kept. A folder of a deleted branch goes unless keep_reason() keeps it; a folder of any branch that
    holds only the kit's own state (dot-entries, no task) goes too. A folder of an existing branch with a task is
    never touched, so parallel sessions on other branches keep theirs. If the branches can't be listed: nothing."""
    base = ctx.work.parent
    refs = git("for-each-ref", "--format=%(refname)", "refs/heads/", cwd=ctx.root)
    if refs is None or not base.is_dir():
        return []
    branches = {folder_name(r[len("refs/heads/"):]) for r in refs.splitlines() if r.startswith("refs/heads/")}
    try:
        folders = sorted(base.iterdir())
    except OSError as e:   # never lose the session-start text over the cleanup
        ctx.log(f"stale folders not checked: {e}")
        return []
    notes = []
    for folder in folders:
        try:
            if folder.is_symlink() or not folder.is_dir():
                continue
            kit_only = all(e.name.startswith(".") for e in folder.iterdir())
            exists = folder == ctx.work or folder.name in branches
            if exists and kit_only:   # its task files were deleted, but the approved text can still come back
                other = folder_ctx(ctx, folder)
                kit_only = not other.restorable(other.read_lock() or {"hashes": {}})
            if not kit_only and exists:
                continue
            why = None if kit_only else keep_reason(folder_ctx(ctx, folder))
            if why:
                notes.append(f"- {ctx.rel(folder)}/ kept although its branch is gone: {why}.")
                continue
            shutil.rmtree(folder)
            ctx.log(f"removed stale working folder {folder.name}")
            notes.append(f"- {ctx.rel(folder)}/ removed: " + ("it held only the kit's own state, no task." if kit_only
                                                             else "its branch is gone and nothing in it was open."))
        except Exception as e:   # never block a session start; what can't be judged stays
            ctx.log(f"stale folder {folder.name} left: {e}")
    for d in (base, base.parent):   # .claude/work, then .claude, if left empty
        try:
            d.rmdir()
        except OSError:
            break
    return notes


# Prompts Claude Code injects by itself (background task done, a subagent's report, other sessions, CI):
# they are not the human answering, so they must not reset the Stop gate.
AUTOMATED_PROMPT = re.compile(r"\s*<(task-notification|side-sessions-event|ci-monitor-event|agent-message)\b")


def hook_prompt(ctx, data):
    if AUTOMATED_PROMPT.match(data.get("prompt") or ""):
        ctx.log("prompt automated (needs-human kept)")
        return
    sync_askers(ctx)
    folder_aside(ctx, ctx.blocks)
    ctx.blocks.unlink(missing_ok=True)   # a message from the human resets the restart count...
    own = session_file(ctx, data)
    if own and own.exists():
        folder_aside(ctx, own)
        own.write_text("{}")
    # ...but needs-human stays until the session acts on the answer (its next change, see note_change):
    # a question-and-answer turn must not be blocked by Stop.
    note_answer(ctx, data)
    first = f"first update {intent_files(ctx)} (the human will approve) before coding. "
    if reviewed_in_doc(ctx):
        files = intent_files(ctx)
        alone = "only criteria.json changes, " if files.endswith("criteria.json") else ""
        first = (f"first propose the change in the doc named on INTENT.md's `Doc:` line (wording as suggestions, "
                 f"questions as comments, after Example Mapping when it adds or rewrites a behaviour: METHOD.md rule "
                 f"15). Once the human says the review is done, update {files} (the human will "
                 f"approve) before coding. Update the file directly when the human gives the exact words, asks to "
                 f"skip the doc or only marks the task done, or when {alone}there is no docs tool or its call fails. ")
    say(f"[Intent mode] Branch \"{ctx.branch}\", intent: {state_summary(ctx)}. "
        f"If this message adds, removes or changes a requirement, {first}"
        f"Otherwise, keep working from the version in force.")


# One https link and nothing else. The value is only tested, never repeated to Claude: any text can stand there.
DOC_LINE = re.compile(r"^Doc:[ \t]*(.*?)[ \t]*$", re.I)
DOC_LINK = re.compile(r"https://[\w.-]+(?::\d+)?(?:[/?#][\w./?#=&%~+:@,;!$*-]*)?", re.ASCII)


def doc_line(text):
    """True when INTENT.md's header (before the first `##`, outside code fences) has one `Doc:` line, holding a link."""
    found, fence = [], None
    for line in text.split("\n"):
        mark = line.lstrip()[:3]
        if mark in ("```", "~~~") and fence in (None, mark):
            fence = None if fence else mark
        elif not fence:
            if line.startswith("##"):
                break
            m = DOC_LINE.match(line)
            if m:
                found.append(m.group(1))
    return len(found) == 1 and bool(DOC_LINK.fullmatch(found[0]))


def reviewed_in_doc(ctx):
    """Whether this task's changes are reviewed in a doc before INTENT.md (METHOD.md rule 15): an active medium or
    large task whose INTENT.md names one. Only the reminder's wording depends on it, so any failure is a no."""
    try:
        if not doc_line(ctx.intent.read_text()):
            return False
        task = ctx.load_criteria()
        return is_large(task) and str(task.get("status", "active")).lower() != "done"
    except Exception:
        return False


def intent_files(ctx):
    """The files the human approves for this branch's task, for hook messages: INTENT.md and criteria.json in
    the criteria flow; INTENT.md alone in the behaviour flow, which new tasks use by default."""
    work = ctx.rel(ctx.work)
    try:
        flow = ctx.flow()
    except Exception:
        flow = "none"
    if flow in ("criteria", "conflict"):
        return f"{work}/INTENT.md and criteria.json"
    if flow == "behaviours":
        return f"{work}/INTENT.md"
    return f"{work}/INTENT.md (behaviour flow by default; criteria.json too only in the criteria flow)"


def one_line(text, limit=120):
    """`text` as one short line for the human (systemMessage, notification, status line): its first clause, with
    control characters removed (so it can't carry an escape sequence) and cut at `limit` characters."""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(text or "")).strip()
    text = re.split(r"(?<=[.;])\s", text, maxsplit=1)[0].rstrip(".;: ")
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def decide(decision, reason):
    """Answers a PreToolUse call: the full reason goes to Claude, a one-line summary to the human."""
    out = {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                  "permissionDecision": decision,
                                  "permissionDecisionReason": reason}}
    try:
        label = {"deny": "denied", "ask": "approval asked"}.get(decision)
        if label:
            out["systemMessage"] = f"[Lodestar] {label}: " + one_line(re.sub(r"^Intent mode:\s*", "", reason))
    except Exception:
        pass   # the summary is a courtesy: the decision goes out without it
    emit_json(out)
    sys.exit(0)


def tool_path(ctx, data):
    ti = data.get("tool_input", {})
    path = ti.get("file_path") or ti.get("notebook_path")
    if path and not os.path.isabs(path):
        path = os.path.join(data.get("cwd") or str(ctx.root), path)
    return path


NO_PROMPT_MODES = {"bypassPermissions", "dontAsk"}


def no_prompts(data):
    """True when the session's permission mode skips approval prompts: an "ask" would not reach the human."""
    return data.get("permission_mode") in NO_PROMPT_MODES


def is_evaluator(data):
    agent = str(data.get("agent_type") or "")
    return agent == EVALUATOR or agent.endswith(":" + EVALUATOR)


def named_agent(agent, names):
    """The entry of `names` that `agent` is, plugin namespace (`<plugin>:<name>`) allowed, or None."""
    agent = str(agent or "")
    return next((n for n in names if agent == n or agent.endswith(":" + n)), None)


def reviewer_name(data):
    """Which test reviewer runs this tool call, `promises` or `tests` (from its agent_type), or None for anyone else."""
    name = named_agent(data.get("agent_type"), REVIEWERS)
    return REVIEWERS[name] if name else None


def model_override(data):
    """For an Agent/Task launch of an agent whose model is fixed by definition (the reviewers, example-mapper)
    with another `model`: the deny reason. None otherwise. An absent, null or blank model is no override; any
    other spelling (a full model id, "inherit") is refused unless it is the fixed alias itself."""
    if data.get("tool_name") not in AGENT_TOOLS:
        return None
    ti = data.get("tool_input")
    if not isinstance(ti, dict):
        return None
    name = named_agent(ti.get("subagent_type"), FIXED_MODELS)
    model = ti.get("model")
    if name is None or model is None or (isinstance(model, str) and not model.strip()):
        return None
    if isinstance(model, str) and model.strip().lower() == FIXED_MODELS[name]:
        return None
    return (f"Intent mode: {name} runs on {FIXED_MODELS[name]} by definition; launch it without a model "
            "override.")


def review_folder_target(ctx, path):
    """(reviewer, file name) when `path` is directly inside a folder that names one reviewer (own_reviewer) under the working
    folder's reviews/, ("", "") for any other path under reviews/, None outside it."""
    if not ctx._under(path, ctx.work / REVIEWS_DIR):
        return None
    base = len(ctx.key(ctx.work / REVIEWS_DIR))
    parts = tuple((ctx.canon_rel(path) or "").split("/"))[base:]   # spelled as on disk where it exists
    if len(parts) == 2 and own_reviewer(parts[0]):
        return own_reviewer(parts[0]), parts[1]
    return "", ""


# ---------------------------------------------------------------- merge window
# On a branch with no open task, fixing what a merge brings in needs no throwaway intent: conflicted files are
# free, and one human approval covers the other fixes until the next commit (README, "Merges on a branch with
# no task").
OPERATIONS = (("MERGE_HEAD", "merge"), ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert"),
              ("rebase-merge", "rebase"), ("rebase-apply", "rebase"))
MERGE_MARKERS = "lodestar-merge"   # folder in the system temp folder: one file per approved window


def no_open_task(ctx):
    """True when the branch has no task, or its task is marked done and its INTENT.md and criteria.json are
    still the approved versions. A draft, an active task, a new intent written over a done one, or an
    unreadable criteria.json or approval record is an open task (fail safe): its intent comes first."""
    if not ctx.intent.exists() and not ctx.criteria.exists():
        return True
    if ctx.flow() == "behaviours":
        c = ctx.load_criteria()   # None when unreadable: an open task
    else:
        try:
            c = json.loads(ctx.criteria.read_text())
        except (OSError, ValueError):
            return False
    if not (isinstance(c, dict) and c.get("status") == "done"):
        return False
    if not ctx.lock.exists():
        return True
    lock = ctx.read_lock()
    if lock is None:
        return False
    current = ctx.hashes(requirements_only="requirements" not in lock)
    return all(lock["hashes"].get(ctx.rel(f)) == current.get(ctx.rel(f)) for f in (ctx.intent, ctx.criteria))


def finished_operation(subject):
    """The operation HEAD's latest reflog entry finished, or None. A fast-forward merged nothing to fix."""
    if not subject or "Fast-forward" in subject:
        return None
    # "<command and its arguments>: <message>"; arguments may hold a colon (a refspec "a:b"), never ": "
    head = subject.split(": ", 1)[0]
    if head.startswith(("pull", "rebase")) and head.endswith("(finish)"):
        return "rebase"
    if head.startswith(("merge ", "commit (merge)")) or (head.startswith("pull") and "(" not in head):
        return "merge"   # "pull --rebase … (pick)" is a step inside a rebase, not a merge
    if subject.startswith(("cherry-pick:", "commit (cherry-pick):")):
        return "cherry-pick"
    if subject.startswith("revert:"):
        return "revert"
    return None


def merge_window(ctx):
    """(operation, window id, paused) while a merge window is open, else None. Paused: git stopped mid-operation
    (its marker in this worktree's git folder). Otherwise HEAD's latest reflog entry finished one: any later
    commit, amend, reset or checkout adds a newer entry, which closes the window. A merge's id names both
    sides, the same while paused (HEAD, MERGE_HEAD) and once committed (HEAD^1, HEAD^2): one window, one
    approval; the same commit merged into another branch is another window."""
    head = git("rev-parse", "-q", "--verify", "HEAD", cwd=ctx.root) or ""
    for name, op in OPERATIONS:
        p = git("rev-parse", "--git-path", name, cwd=ctx.root)
        if p is None:
            return None
        path = Path(p) if os.path.isabs(p) else ctx.root / p
        if path.is_dir():   # a rebase: the same window across all its steps
            parts = []
            for f in ("onto", "orig-head"):
                try:
                    parts.append((path / f).read_text().strip())
                except OSError:
                    parts.append("")
            return op, f"{op}:{':'.join(parts)}", True
        if path.is_file():
            try:
                sha = path.read_text().split()[0]
            except (OSError, IndexError):
                sha = ""
            return op, f"{op}:{head}:{sha}", True
    op = finished_operation(git("reflog", "-1", "--format=%gs", cwd=ctx.root))
    if not op or not head:
        return None
    if op == "merge":
        first = git("rev-parse", "-q", "--verify", "HEAD^1", cwd=ctx.root)
        second = git("rev-parse", "-q", "--verify", "HEAD^2", cwd=ctx.root)
        # a merge entry while HEAD isn't a merge commit was not written by a merge (`git update-ref -m`): no window
        return (op, f"merge:{first}:{second}", False) if first and second else None
    return op, f"{op}-done:{head}", False


def unmerged(ctx):
    """Repository paths git lists as unmerged right now; None when git can't tell (then nothing is let through)."""
    out = git("-c", "core.quotePath=false", "diff", "--name-only", "--diff-filter=U", cwd=ctx.root)
    return None if out is None else set(out.splitlines())


def window_marker(ctx, window_id):
    gitdir = git("rev-parse", "--absolute-git-dir", cwd=ctx.root) or str(ctx.root)
    folder = Path(tempfile.gettempdir()) / MERGE_MARKERS
    return folder, folder / hashlib.sha256(f"{gitdir}\0{window_id}".encode()).hexdigest()[:32]


def window_approved(ctx, window_id):
    """Has the human approved an edit in this window? A missing, unreadable or foreign marker means no."""
    folder, marker = window_marker(ctx, window_id)
    if not owner_ok(folder):
        return False
    content = read_marker(marker)
    return bool(content) and content.get("window") == window_id


def approve_window(ctx, window_id):
    """Remember the human's approval for this window, in the system temp folder (never in the repository)."""
    try:
        folder, marker = window_marker(ctx, window_id)
        folder.mkdir(mode=0o700, exist_ok=True)
        if not owner_ok(folder):
            return
        now = time.time()
        for old in folder.iterdir():   # windows close at the next commit: a week covers any of them
            try:
                if now - old.stat().st_mtime > 7 * 86400:
                    old.unlink()
            except OSError:
                pass
        tmp = marker.with_suffix(f".{os.getpid()}")
        tmp.write_text(json.dumps({"window": window_id}))
        os.replace(tmp, marker)
    except Exception:
        pass


RESERVED_FOLDERS = (".claude", ".git")


def reserved_folder(ctx, rel):
    """Is this repository path under .claude/ or .git/, however it is spelled? A case-insensitive filesystem
    (macOS's default) opens `.CLAUDE/work/OFF` as `.claude/work/OFF`, and Path.resolve() keeps the case it was
    given: compare the name without case, and the folder itself on disk. When that can't be told: yes."""
    parts = Path(rel).parts
    if not parts:
        return False
    if parts[0].lower() in RESERVED_FOLDERS:
        return True
    first = ctx.root / parts[0]
    try:
        return first.exists() and any((ctx.root / name).exists() and os.path.samefile(str(first), str(ctx.root / name))
                                      for name in RESERVED_FOLDERS)
    except OSError:
        return True


def merge_gate(ctx, data, path):
    """The code gate's last step, for a branch whose intent isn't approved: "allow" inside a merge window on a
    branch with no open task (conflicted files, or any file once the human approved the window); an "ask" for
    the window's first other file; a deny where no prompt can reach the human. None: today's deny. Any error
    means None, never an allow."""
    try:
        rel = ctx.given_rel(path)   # as written: a case variant of a conflicted name isn't that name
        if reserved_folder(ctx, rel):
            return None   # Lodestar's folders (every branch's, OFF), project agents, git's own files: never
        try:
            if os.stat(str(Path(path).resolve())).st_nlink > 1:
                return None   # a hard link may be one of those files under another name
        except FileNotFoundError:
            pass              # a new file: no other name yet
        except OSError:
            return None
        if not no_open_task(ctx):
            return None
        window = merge_window(ctx)
        if not window:
            return None
        op, window_id, paused = window
        conflicted = unmerged(ctx)
        if conflicted is None:
            return None
        if rel in conflicted:
            ctx.log(f"allow conflict {rel}")
            return "allow"
        if window_approved(ctx, window_id):
            ctx.log(f"allow merge-fix {rel}")
            return "allow"
    except Exception:
        return None
    where = f"a {op} is in progress" if paused else f"the last thing done on HEAD was a {op}"
    if no_prompts(data):
        ctx.log(f"deny merge-fix-in-{data.get('permission_mode')} {rel}")
        decide("deny", f"Intent mode: {where} on branch \"{ctx.branch}\", which has no open task, but {rel} "
                       "isn't a conflicted file, and this permission mode skips approval prompts. Fix only the "
                       "conflicted files, or ask the human to switch to a mode with prompts.")
    ctx.log(f"ask merge-fix {rel}")
    decide("ask", f"Intent mode: {where} on branch \"{ctx.branch}\", which has no open task, and {rel} isn't a "
                  f"conflicted file. Approving this edit lets Claude edit any file in this repository, without "
                  f"an intent, until the next commit or the end of the {op}. Approve only if the {op} needs "
                  "these fixes.")


def note_window_approval(ctx, data, path):
    """PostToolUse of a non-conflicted file inside a merge window: the edit went through, so the human
    approved the window's "ask"."""
    try:
        if no_prompts(data) or ctx.approved() or not no_open_task(ctx):
            return
        window = merge_window(ctx)
        conflicted = unmerged(ctx) if window else None
        if not window or conflicted is None or ctx.given_rel(path) in conflicted:
            return
        if not window_approved(ctx, window[1]):
            approve_window(ctx, window[1])
            ctx.log(f"merge-fix approved for this {window[0]}")
    except Exception:
        pass


def format_refusal(ctx, path, data):
    """Why this change of the branch's INTENT.md is sent back once, to be laid out one sentence per line
    (sentences.py), or None: the human is asked. Any failure is None: the prompt opens with the text as it is."""
    try:
        if not ctx.same(path, ctx.intent):
            return None
        sentences, behaviours = kit_module("sentences")[0], behaviours_module()[0]
        old = ctx.intent.read_bytes().decode() if ctx.intent.exists() else ""   # bytes: line endings kept
        return sentences.refusal(ctx.work, data, prospective(path, data), old,
                                 behaviours.parse_intent, owner_ok, CONTEXT_BUDGET)
    except Exception:
        return None


def hook_pre_tool(ctx, data):
    tool = data.get("tool_name")
    if tool == "Bash":
        return pre_bash(ctx, data)
    if tool in AGENT_TOOLS:
        reason = model_override(data)
        if reason:
            ctx.log(f"deny model-override {(data.get('tool_input') or {}).get('subagent_type')}")
            decide("deny", reason)
        return
    if tool not in EDIT_TOOLS:
        return
    path = tool_path(ctx, data)
    if not path or not ctx.in_repo(path):
        return
    if ctx.is_kit_file(path):
        ctx.log(f"deny kit-file {Path(ctx.canon_rel(path)).name}")
        decide("deny", "Intent mode: this file is kept by the kit itself; never write it.")
    if ctx.same(path, ctx.eval):
        if is_evaluator(data):
            return
        ctx.log("deny eval-by-main-session")
        decide("deny", "Intent mode: only the intent-evaluator agent writes the verdict. Run that agent.")
    if ctx.same(path, ctx.mapping):
        if is_mapper(data):
            return
        ctx.log("deny mapping-by-other")
        decide("deny", "Intent mode: only the example-mapper agent writes mapping.md. Run that agent on draft.md.")
    review = review_folder_target(ctx, path)
    if review is not None:
        own = reviewer_name(data)
        if own and review[0] == own and review[1].endswith(".md"):
            return
        ctx.log(f"deny review-by-{data.get('agent_type') or 'main-session'}")
        decide("deny", "Intent mode: only test-reviewer-<name> writes reviews, and only its own file "
                       f"{REVIEWS_DIR}/<name>/<key>.md. Run that reviewer agent on the test file.")
    if ctx.is_protected(path) and no_prompts(data):
        ctx.log(f"deny protected-in-{data.get('permission_mode')} {ctx.canon_rel(path)}")
        decide("deny", "Intent mode: this permission mode skips approval prompts, so the source of truth "
                       "can't be changed now. Ask the human to switch to a mode with prompts (or to edit "
                       f"it themselves and run `{approve_cmd(ctx)}` in a terminal).")
    if ctx.is_protected(path):
        unformatted = format_refusal(ctx, path, data)
        if unformatted:
            ctx.log("deny intent-format")
            decide("deny", unformatted)
        ctx.log(f"ask protected {ctx.canon_rel(path)}")
        warn = ("WARNING: this file ALREADY contains changes made outside an approved edit (e.g. through "
                "the shell); approving now approves them too: read the whole file first. "
                if ctx.lock.exists() and ctx.unapproved(path) else "")
        why = ctx.record_problem()
        if why and (ctx.lock.exists() or ctx.lock_lost()):   # relock then takes every file as it stands
            warn = (f"WARNING: {why}. Approving now approves the intent and every protected test as they stand: "
                    "read them first. ")
        decide("ask", "Intent mode: " + warn + "this changes the source of truth (intent, criteria or an "
                      "acceptance test). Approve only if it really reflects your intent."
               + quality_note(ctx, path, data))
    if is_settings_file(ctx, path):
        ctx.log(f"ask settings {ctx.canon_rel(path)}")
        decide("ask", "Intent mode: this repository's Claude Code settings decide which hooks run, the "
                      "kit's included. Approve only if you asked for this change.")
    if is_off_switch(ctx, path) and ctx.approved():   # unapproved: the code gate below denies it
        if no_prompts(data):
            ctx.log(f"deny off-in-{data.get('permission_mode')} {ctx.canon_rel(path)}")
            decide("deny", "Intent mode: this file turns Lodestar off in this repository, and this permission mode "
                           "skips approval prompts. Ask the human to turn it off themselves.")
        ctx.log(f"ask off {ctx.canon_rel(path)}")
        decide("ask", "Intent mode: this file turns Lodestar off in this repository (while it exists, no hook "
                      "checks anything). Approve only if you asked to turn Lodestar off.")
    if ctx.same(path, ctx.needs_human):
        sync_askers(ctx)
        askers = read_askers(ctx)
        others = (askers or set()) - {session_key(data)}
        if tool == "Write" and question_pending(ctx) and (askers is None or others):
            ctx.log("deny needs-human overwrite")
            decide("deny", "Intent mode: needs-human already holds a question that isn't this session's: "
                           "add yours with Edit (append), don't overwrite it.")
        try:
            (ctx.work / ".asked-before").write_text(json.dumps(   # what stood before this session's write
                {"pending": question_pending(ctx), "askers": sorted(askers) if askers is not None else None}))
        except OSError:
            pass
    if ctx.in_work(path):
        return   # log, backlog, needs-human: free to edit
    if not ctx.approved():
        if merge_gate(ctx, data, path) == "allow":
            return
        ctx.log(f"deny code-before-approval {ctx.canon_rel(path)}")
        decide("deny", "Intent mode: " + "; ".join(ctx.lock_problems()) + ". Before changing any code, "
               f"write {intent_files(ctx)} (format in the intent mode instructions) and get the human's "
               "approval.")


def pre_bash(ctx, data):
    """The shell guard: four plain rules on the command's text. Approving and closing are the human's decisions; a
    redirection onto a report or a record is told to use the Write tool, without which it wouldn't count; and the
    working folder isn't in git. Nothing else is refused: a change to what matters is detected instead."""
    cmd = str((data.get("tool_input") or {}).get("command") or "")
    def deny(tag, msg):
        ctx.log(f"deny bash-{tag}")
        decide("deny", "Intent mode: " + msg)
    if (APPROVE_CMD.search(cmd)
            or re.search(r"(env\s+(-\S+\s+)*-u\s*|unset\s+)CLAUDECODE\b", cmd)):
        deny("approve", "approving the intent is the human's job, in their own terminal. The command, which works "
             f"from any folder: `{approve_cmd(ctx)}`.")
    if CLOSE_CMD.search(cmd):
        deny("close", "closing the task is the human's job: ask them to type /lodestar:close "
             f"(or to run `{script_cmd()} close` in a terminal).")
    # A case-insensitive disk opens `.CLAUDE/work/x/intent.md` as `.claude/work/x/INTENT.md`: names match in any case
    # when the command names the working folder; elsewhere exactly (`commands/intent.md` is an ordinary file).
    named = bool(re.search(r"\.claude/work(?![\w.-])", cmd, re.I))
    cf = str.casefold if named else str
    for target in REDIRECT.findall(cmd):
        parts = cf(re.sub("[\"')]", "", target)).split("/")   # quoted, or the last word of a `( … )`
        # A reviewer's own review is let through: seal_shell_saves recognises it once the command has run.
        own = parts[-3:-2] == [REVIEWS_DIR] and own_reviewer(parts[-2]) == (reviewer_name(data) or "")
        if parts[-1] in [cf(n) for n in SOURCE_FILES + KIT_FILES] or \
                (named and any(p in KIT_DIRS + (() if own else (REVIEWS_DIR,)) for p in parts[:-1])):
            deny("redirect", "change INTENT.md / criteria.json only with the edit tools (the human approves). "
                 "eval.md, mapping.md and reviews/ are each written by their own agent (intent-evaluator, "
                 "example-mapper, test-reviewer-<name>) with its Write tool: written any other way, they don't "
                 "count. The kit's other files are its own.")
    for part in re.split(r"[;&|\n]", cmd):   # one simple command at a time
        rm = RM_ARGS.search(part)
        if rm and RECURSIVE.search(rm[1]) and TASK_FOLDER.search(rm[1]):
            deny("remove", "this would delete a task's whole working folder: its intent isn't in git, and the kept "
                 "copy of the approved text goes with it. Remove only the files you mean, or ask the human.")
    note_before(ctx, data, cmd)


def session_key(data):
    """A short, filesystem-safe id for the hook's session (subagents carry their parent's session_id)."""
    sid = data.get("session_id")
    return hashlib.sha256(str(sid).encode()).hexdigest()[:16] if sid else None


def session_file(ctx, data):
    k = session_key(data)
    return ctx.sessions / k if k else None


def holds(ctx, data):
    """Is this session held to the task's done check by the Stop hook? Only sessions that changed something
    for the task are. Without a session id (older Claude Code), or for a task started before sessions were
    tracked, every session is held, as before."""
    own = session_file(ctx, data)
    if own is None or not ctx.sessions.is_dir():
        return True
    return own.exists()


def note_change(ctx, data, why):
    """This session changed code or the source of truth: from now on Stop holds it. Its needs-human question is
    settled if the human has answered it. If not, the question stays, but the session went on without the answer:
    the question no longer lets it stop (see asked_by)."""
    own = session_file(ctx, data)
    if own and not own.exists() and ctx.work.is_dir():   # no task folder, no task: never create one here
        ctx.sessions.mkdir(exist_ok=True)
        own.write_text("{}")
        ctx.log(f"session {own.name[:8]} works on the task ({why})")
    sync_askers(ctx)
    if not question_pending(ctx):
        return
    askers, answered, went_on = read_questions(ctx)
    askers = {"*"} if askers is None else askers
    settled = own_questions(askers, data) & answered
    if settled and settled == askers:
        clear_question(ctx)
        return
    write_askers(ctx, askers - settled, answered, went_on | {session_key(data) or "*"})
    ctx.log("a question was answered; others still pending" if settled
            else "needs-human kept: no answer yet, and this session went on")


def note_answer(ctx, data):
    """The human spoke in this session: its question is answered, and so is one whose asker is unknown."""
    sync_askers(ctx)
    if not question_pending(ctx):
        return
    askers, answered, went_on = read_questions(ctx)
    askers = {"*"} if askers is None else askers
    write_askers(ctx, askers, answered | own_questions(askers, data), went_on)


def dialog_answered(response):
    """Did the human answer this AskUserQuestion dialog (an option, or a typed response)? Claude Code sets afkTimeoutMs
    only when the dialog closed by itself. An unknown format is no answer: the question then stays."""
    if not isinstance(response, dict) or response.get("afkTimeoutMs") is not None:
        return False
    answers, typed = response.get("answers"), response.get("response")
    return (isinstance(answers, dict) and any(str(a).strip() for a in answers.values())
            or isinstance(typed, str) and bool(typed.strip()))


def question_hash(ctx):
    try:
        return hashlib.sha256(ctx.needs_human.read_bytes()).hexdigest()
    except OSError:
        return None


def read_askers(ctx):
    """The sessions whose question is in needs-human, or None when unknown (written by hand, through the
    shell, or before this was tracked). "*" stands for a question nobody can be told apart for: anything
    written there since the kit last recorded it (by the human, or through the shell) counts as "*"."""
    return read_questions(ctx)[0]


def read_questions(ctx, own_write=False):
    """(askers, answered, went_on): read_askers, those of them the human has answered since they last wrote, and the
    sessions that changed something with the question still open. A text the kit hasn't recorded is a new question: no
    answer to it yet, and no session went on without one, unless it's a session's `own_write`, being recorded."""
    if not question_pending(ctx):
        return None, set(), set()
    try:
        rec = json.loads(ctx.askers.read_text())
        askers, answered, went_on = set(rec["askers"]), set(rec.get("answered", [])), set(rec.get("went_on", []))
    except Exception:
        return None, set(), set()
    if rec.get("hash") != question_hash(ctx) and not own_write:
        return askers | {"*"}, answered - {"*"}, set()
    return askers, answered, went_on


def own_questions(askers, data):
    """Those of `askers` this session answers for: itself and the unknown one, or all when it can't be told apart."""
    key = session_key(data)
    return askers if key is None else askers & {key, "*"}


def folder_aside(ctx, path):
    """One of the kit's own files is about to be used: a folder in its place would crash the hook, and the held session
    would be let go. It is renamed, never deleted: whatever it holds isn't Lodestar's. An empty record takes its place
    at once: a session's file is what holds the session, even if this hook is killed before it writes it."""
    if path is None or not path.is_dir():
        return
    n, aside = 1, path.with_name(path.name + ".folder")
    while aside.exists() or aside.is_symlink():
        n += 1
        aside = path.with_name(f"{path.name}.folder-{n}")
    path.rename(aside)
    path.write_text("{}")
    ctx.log(f"a folder stood in the place of {path.name}: renamed {aside.name}")


def sync_askers(ctx):
    """Forget askers once the question is gone (deleted or emptied), so a stale entry never hands a
    session back later; fold an unrecorded change of the file into "*"."""
    folder_aside(ctx, ctx.askers)
    if not ctx.askers.exists():
        return
    if not question_pending(ctx):
        ctx.askers.unlink(missing_ok=True)
        return
    askers, answered, went_on = read_questions(ctx)
    if askers is not None:
        write_askers(ctx, askers, answered, went_on)


def write_askers(ctx, askers, answered, went_on):
    ctx.askers.write_text(json.dumps({"askers": sorted(askers), "answered": sorted(answered & askers),
                                      "went_on": sorted(went_on), "hash": question_hash(ctx)}))


def add_asker(ctx, data, before=None):
    """Record this session as asking. `before`: the askers as they stood before its write (from pre-tool),
    so a question written by hand just before stays "*" rather than being taken for this session's.
    What it just wrote waits for a new answer, and lets it stop again."""
    key = {session_key(data) or "*"}
    known, answered, went_on = read_questions(ctx, own_write=before is not None)
    askers = set(before if before is not None else (known or set()))
    write_askers(ctx, askers | key, answered - key, went_on - key)


def clear_question(ctx):
    ctx.needs_human.unlink(missing_ok=True)
    ctx.askers.unlink(missing_ok=True)
    ctx.log("needs-human cleared: the session acted on the answer")


def asked_by(ctx, data):
    """Does the pending question hand this session back? Yes if it asked it, or if the asker is unknown, unless the
    session has gone on working since: an old question must not let it stop for ever."""
    if not question_pending(ctx):
        return False
    askers, _, went_on = read_questions(ctx)
    return (session_key(data) or "*") not in went_on and (askers is None or bool(own_questions(askers, data)))


def tell_open_question(ctx):
    """The session is let go as finished with a question still there: tell the human, so it isn't lost in silence."""
    if question_pending(ctx):
        emit_json({"systemMessage": f"[Lodestar] a question for you is still open in {ctx.rel(ctx.needs_human)}: "
                                    "answer it, or delete the file if it no longer matters."})


def remember_tree(ctx):
    try:
        tree = ctx.tree()
        ctx.tree_last.write_text(tree)
        return tree
    except OSError:
        return None


def hook_post_tool(ctx, data):
    if data.get("tool_name") == "Bash":   # a shell command that changed the code counts as a change
        seal_shell_saves(ctx, data)
        try:
            before = ctx.tree_last.read_text().strip()
        except OSError:
            before = None
        after = remember_tree(ctx)
        if before and after and before != after:
            note_change(ctx, data, "shell change")
        return
    if data.get("tool_name") == "AskUserQuestion":   # its answer comes as a result, never through the prompt hook
        if dialog_answered(data.get("tool_response")):
            note_answer(ctx, data)
        return
    if data.get("tool_name") in AGENT_TOOLS:   # the subagent finished: record it, nothing else (not a change)
        ti = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
        metric(ctx, data, "agent", agent=str(ti["subagent_type"]) if ti.get("subagent_type") else None,
               **(metrics_helper("agent_fields", data.get("tool_response")) or {}))
        return
    path = tool_path(ctx, data)
    if data.get("tool_name") not in EDIT_TOOLS or not path or not ctx.in_repo(path):
        return
    if ctx.same(path, ctx.eval) and is_evaluator(data):
        ctx.write_seal()
        words = ctx.eval.read_text().split()[:2]
        ctx.log("verdict sealed: " + " ".join(words))
        metric(ctx, data, "evaluator", verdict=words[1] if len(words) == 2 and words[0] == "VERDICT:" else None)
        return
    if ctx.same(path, ctx.mapping) and is_mapper(data):
        write_mapping_seal(ctx)
        ctx.log("mapping sealed")
        try:
            sealed = len(json.loads(ctx.mapping_seal.read_text())["behaviours"])
        except Exception:
            sealed = None
        metric(ctx, data, "mapping", behaviours=sealed,
               **(metrics_helper("mapping_fields", read_or_none(ctx.mapping) or "") or {}))
        return
    review = review_folder_target(ctx, path)
    if review and review[0] and review[0] == reviewer_name(data):
        tell_rounds([seal_review_write(ctx, review[0], review[1], data, Path(path))])
        return
    k, w = ctx.key(path), ctx.key(ctx.work)
    free = k is not None and k[:-1] == w and k[-1] in fold(FREE_FILES)
    if not free:
        note_change(ctx, data, f"edited {ctx.canon_rel(path)}")
        remember_tree(ctx)
        if not (ctx.in_work(path) or ctx.is_protected(path) or is_settings_file(ctx, path)):
            note_window_approval(ctx, data, path)
    elif ctx.same(path, ctx.needs_human):
        try:
            snap = json.loads((ctx.work / ".asked-before").read_text())
            (ctx.work / ".asked-before").unlink()
            before = (set(snap["askers"]) if snap.get("askers") is not None
                      else {"*"} if snap.get("pending") else set())   # an untracked question stays "*"
        except Exception:
            before = None
        if question_pending(ctx):
            add_asker(ctx, data, before)
        else:
            sync_askers(ctx)
    if ctx.is_protected(path) and not no_prompts(data):
        before = ctx.read_lock().get("requirements") if ctx.record_problem() is None else None
        ctx.relock(only=path)              # the human just approved this file ("ask" permission)
        ctx.log(f"approved {ctx.canon_rel(path)}")
        changed = before != ctx.hashes(requirements_only=True)
        if changed:   # new requirements: old verdict is void
            ctx.drop_verdict()
        try:
            c = ctx.load_criteria()
            size = c.get("size") if isinstance(c, dict) else None
        except Exception:
            size = None
        metric(ctx, data, "approval", file=ctx.canon_rel(path), requirements_changed=changed, size=size)


def silence(ctx, data, task):
    """Seconds since this background agent's last sign of life: the last write to its own transcript, which Claude Code
    keeps beside the session's, or, when that file can't be found, the first Stop that listed the agent. None when
    neither can be told. Claude Code gives no start time."""
    now = time.time()
    try:
        session = Path(str(data.get("transcript_path") or ""))
        return now - (session.with_suffix("") / "subagents" / f"agent-{task.get('id')}.jsonl").stat().st_mtime
    except (OSError, ValueError):
        pass   # an older Claude Code, or another layout
    try:
        first = agent_record(ctx, "listed", task.get("id") or json.dumps(task))
        if not first.exists():
            first.parent.mkdir(exist_ok=True)
            first.touch()
        return now - first.stat().st_mtime
    except OSError:
        return None


def agent_at_work(ctx, data):
    """Is a background agent at work? Stop then lets the session wait, whatever runs beside it: the review or the verdict
    the agent is after isn't there yet, so the check couldn't pass, and Claude Code resumes the session when the agent
    ends. Nothing else pauses the gate, neither a shell (a dev server left running) nor an entry in an unknown format.
    An agent silent for more than AGENT_SILENCE isn't waited for: one whose command waits for input can stay listed for
    hours. Every entry is read, so that the hook log names each silent agent, and one that can't be read is no agent at
    work: an error that ended the hook would let the session go."""
    tasks, at_work = data.get("background_tasks"), False
    for task in tasks if isinstance(tasks, list) else []:
        try:
            kind = str(task.get("type") or task.get("kind") or "") if isinstance(task, dict) else ""
            if "agent" not in kind.lower() or task.get("status") not in (None, "running", "pending"):
                continue   # older versions send no status
            quiet = silence(ctx, data, task)
            if quiet is not None and quiet <= AGENT_SILENCE:
                at_work = True
            else:
                ctx.log(one_line(f"stop doesn't wait for {task.get('agent_type') or kind} {task.get('id')}: silent for "
                                 + ("an unknown time" if quiet is None else f"{quiet // 60:.0f} min")))
        except Exception as e:
            ctx.log(f"a background task can't be read: {type(e).__name__}")
    return at_work


def question_pending(ctx):
    """A question for the human is pending: needs-human exists and isn't empty (emptied = answered)."""
    try:
        return bool(ctx.needs_human.read_text(errors="replace").strip())
    except OSError:
        return ctx.needs_human.exists()   # unreadable: count it as pending, never as answered


def read_blocks(path):
    try:
        b = json.loads(path.read_text())
        if isinstance(b, dict):
            return int(b["n"]), b.get("tree"), int(b.get("total", b["n"]))
        return int(b), None, int(b)
    except Exception:
        return 0, None, 0


def check_key(ctx, c, instead=None):
    """Fingerprint of everything check() reads: the code, the source of truth and every protected file (read
    directly, since the code fingerprint leaves out what git ignores), the approval record, the verdict, the trace
    and the kit itself. Byte-identical inputs give the same result, so the Stop hook may reuse it. In the behaviour
    flow it also covers the review state (map, seals, reviews, mutation reports, the mapping) and the commit the
    test guard compares with, which the tree fingerprint doesn't see. The root ROADMAP.md is left out (verdict_tree),
    so the closing walk's roadmap edit reuses the result; a verify command that reads it isn't rerun for that
    change alone (docs/limitations.md). `instead` ({file: content}) stands for these files' own content: done_key's
    way to fingerprint a state other than the one on disk."""
    instead = instead or {}
    h = hashlib.sha256()
    try:
        protected = ctx.protected_files()   # INTENT.md, criteria.json, protected tests, the spec
    except Exception:
        protected = [ctx.intent, ctx.criteria]
    module = os.environ.get("INTENT_BEHAVIOURS_MODULE") or "behaviours"   # the one behaviours_module() loads
    kit = [Path(__file__), HERE / "behaviours.py", HERE / "mutants.py", HERE / "integrity.py", HERE / "points.py"]
    if MODULE_NAME.match(module):
        kit.append(HERE / f"{module}.py")
    h.update(b"module\0" + module.encode() + b"\0")
    files = protected + [ctx.lock, ctx.eval, ctx.seal, ctx.work / "trace.md", ctx.work / "test-map.json",
                         ctx.work / ".review-seals.json", ctx.mapping, ctx.mapping_seal,
                         ctx.work / ".integrity.json"] + kit
    h.update(str(ctx.verdict_tree()).encode())   # ROADMAP.md aside: a roadmap-only change reuses the result
    h.update(b"guard\0" + guard_start(ctx).encode() + b"\0")
    for f in files:
        h.update(b"I" + len(instead[f]).to_bytes(8, "big") + instead[f] if f in instead else file_state(f))
    for folder in (ctx.work / REVIEWS_DIR, ctx.work / ".mutants", ctx.work / ".points"):   # what decides on a review
        h.update(b"dir" + file_state(folder)[:1])
        try:
            entries = sorted(folder.rglob("*"))
        except OSError:
            entries = []
        for f in entries:
            name = str(f.relative_to(folder)).encode()
            h.update(len(name).to_bytes(8, "big") + name + file_state(f))
    return h.hexdigest()


ACTIVE_STATUS = {"INTENT.md": re.compile(r"^(Status:[ \t]*)active(?=[ \t\r]*$)", re.I | re.M),
                 "criteria.json": re.compile(r'("status"\s*:\s*")active(?=")')}


def marked_done(source, text):
    """The task's source file (`source` is its name) with its status switched from active to done and not a byte more
    changed, or None when that can't be told: the first match must be the task's own status."""
    new = ACTIVE_STATUS[source].sub(r"\1done", text, count=1)
    if source == "criteria.json":
        return new if json.loads(new) == dict(json.loads(text), status="done") else None
    mod, _ = behaviours_module()
    same = mod.requirements_text(new) == mod.requirements_text(text)
    return new if same and mod.parse_intent(new)["status"] == "done" else None


def done_key(ctx, c):
    """check_key() of this approved task once it is marked done: the same for an active task and for that task after
    the approved switch, and different after any other change. Approving the switch also rewrites the approval record
    (its date, the switched file's fingerprint) and the record's own fingerprint in the integrity manifest: these
    three are left out, since approved() has just compared them with the files. The root ROADMAP.md, which check_key
    leaves out, counts here (tree). None when it can't be told."""
    try:
        if not ctx.approved():
            return None
        source = ctx.intent if ctx.flow() == "behaviours" else ctx.criteria
        text = source.read_bytes().decode("utf-8")
        if not is_done(ctx):
            text = marked_done(source.name, text)
        record = ctx.read_lock()
        del record["approved_at"], record["hashes"][ctx.rel(source)]
        mod, _ = kit_module("integrity")
        manifest = {name: v for name, v in mod.read(ctx.work).items() if name != ctx.lock.name}
        key = check_key(ctx, c, {source: text.encode("utf-8"),
                                 ctx.lock: json.dumps(record, sort_keys=True).encode(),
                                 ctx.work / mod.NAME: json.dumps(manifest, sort_keys=True).encode()})
        return f"{key} {ctx.tree()}"
    except Exception:   # e.g. a status that isn't there to switch: the check then runs, as before
        return None


def is_done(ctx):
    """Is the task marked done? False when that can't be read."""
    task = ctx.load_criteria()
    return isinstance(task, dict) and task.get("status") == "done"


def only_marked_done(ctx, c, cached):
    """Is this stored result (read_cache) green, and the approved switch to done the only change since? Only a check
    of a task not yet done records "done_key", so nothing else is ever reused this way."""
    return bool(cached and cached["ok"] and cached.get("done_key") and is_done(ctx)
                and cached["done_key"] == done_key(ctx, c))


def guard_start(ctx):
    """What the behaviour flow's test guard reads beyond the files, for check_key: HEAD (a merge or rebase moves it
    and changes what the snapshot rule leaves out, with no file changed), the `Guard base:` line, and for a task
    without a snapshot `git merge-base HEAD <base>` (a moved base changes which test files count). The snapshot
    itself is in the approval record, which check_key reads. "" outside the behaviour flow (its check doesn't look
    at history: no extra git call); "?" when it can't be told."""
    try:
        if ctx.flow() != "behaviours":
            return ""
        head = git("rev-parse", "-q", "--verify", "HEAD^{commit}", cwd=ctx.root)
        line = guard_base_line(ctx)
        lock = ctx.read_lock()
        old = ""
        if line is None and lock is not None and SNAPSHOT_KEY not in lock:
            base = base_branch(ctx)
            start = git("merge-base", "HEAD", base, cwd=ctx.root) if base else None
            old = f"{base or ''}:{(start or '').strip()}"
        return f"{head or '?'}\0{line if line is not None else ''}\0{old}"
    except Exception:
        return "?"


# ---------------------------------------------------------------- test guard: what the task changed
# The guard counts the test files the task itself changed: their content against a snapshot taken at the first
# approval (before it no code is allowed), minus what a merge, pull or rebase of another branch brought in since.
# No branch name decides it, so a branch cut from dev, or stacked on another task, only answers for its own work.
SNAPSHOT_KEY = "tests_start"
GUARD_WAY_OUT = ("If the task's start can't be recovered, the human can add a `Guard base: <commit or branch the "
                 "task started from>` line to INTENT.md's header (approved like the rest): the guard then compares "
                 "with its merge-base")
GUARD_BASE_LINE = re.compile(r"^Guard base:[ \t]*(.*?)\s*$", re.I)


class GuardBlock(Exception):
    """The guard can't tell what the task changed: check fails with this reason and the way out."""


def tests_snapshot(ctx):
    """The approval's test snapshot: the time, HEAD and the blob id of every test-looking file. On any failure, an
    {"error": why} record, which blocks the guard later (never an empty snapshot, which would let it pass)."""
    try:
        mod, why = behaviours_module()
        if mod is None:
            return {"error": f"no test snapshot was taken at the approval: {why}"}
        head = git("rev-parse", "-q", "--verify", "HEAD^{commit}", cwd=ctx.root)
        return {"at": int(time.time()), "head": head, "files": mod.test_blobs(ctx.root)}
    except Exception as e:
        return {"error": f"no test snapshot was taken at the approval: {type(e).__name__}: {e}"}


def guard_base_line(ctx):
    """The value of INTENT.md's `Guard base:` header line (before the first `##`), "" when it names nothing, None
    when there is no such line or INTENT.md can't be read (its own checks fail then)."""
    text = read_or_none(ctx.intent)
    if text is None:
        return None
    for line in text.splitlines():
        if line.startswith("##"):
            break
        m = GUARD_BASE_LINE.match(line)
        if m:
            return m.group(1).strip("`").strip()
    return None


def valid_snapshot(snap):
    """The snapshot when it has the expected shape, else raises GuardBlock naming what's wrong."""
    if isinstance(snap, dict) and "error" in snap:
        raise GuardBlock(str(snap["error"]))
    files = snap.get("files") if isinstance(snap, dict) else None
    at = snap.get("at") if isinstance(snap, dict) else None
    head = snap.get("head") if isinstance(snap, dict) else None
    if not (isinstance(files, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in files.items())
            and isinstance(at, int) and not isinstance(at, bool) and (head is None or isinstance(head, str))):
        raise GuardBlock("the test snapshot in the approval record is malformed")
    return snap


def reflog_entries(ctx):
    """HEAD's reflog as (old, new, time, subject), oldest first, read from its file (git's own listing doesn't
    give the old value). [] when there is none; raises GuardBlock when it exists but can't be read."""
    rel = git("rev-parse", "--git-path", "logs/HEAD", cwd=ctx.root)
    if not rel:
        raise GuardBlock("git can't say where HEAD's reflog is")
    path = Path(rel) if Path(rel).is_absolute() else ctx.root / rel
    try:
        lines = path.read_text(errors="replace").splitlines()
    except FileNotFoundError:
        return []
    except OSError as e:
        raise GuardBlock(f"HEAD's reflog can't be read ({type(e).__name__})")
    out = []
    for line in lines:
        meta, _, subject = line.partition("\t")
        parts = meta.split()
        if len(parts) >= 4:
            try:
                out.append((parts[0], parts[1], int(parts[-2]), subject))
            except ValueError:
                continue
    return out


def incoming_of(ctx, new, subject):
    """(name, commits) that a reflog entry brought in from elsewhere: a merge's other parents or a fast-forward's
    target, a rebase's onto. name is the branch the entry names (None: unnamed); commits is [] for an entry that
    integrates nothing (a commit, a checkout, a rebase's picks)."""
    head, sep, rest = subject.partition(": ")
    if not sep:
        return None, []

    def parents():
        out = git("rev-list", "--parents", "-n", "1", new, cwd=ctx.root)
        if out is None:
            raise GuardBlock(f"git can't read the merge {new[:7]} in HEAD's reflog")
        return out.split()[2:]

    words = head.split()
    if head.endswith(" (start)") and rest.startswith("checkout "):   # a rebase or pull --rebase: its onto
        if words[0] == "pull":
            args = [w for w in words[1:-1] if not w.startswith("-")]
            return (args[-1].split(":")[0] if len(args) >= 2 else None), [new]
        return rest[len("checkout "):].strip(), [new]
    if words and words[0] == "merge" and len(words) >= 2:
        return words[1], ([new] if rest.startswith("Fast-forward") else parents())
    if head == "commit (merge)":
        return None, parents()
    if words and words[0] == "pull" and "(" not in head:
        args = [w for w in words[1:] if not w.startswith("-")]
        return (args[-1].split(":")[0] if len(args) >= 2 else None), \
            ([new] if rest.startswith("Fast-forward") else parents())
    return None, []


def own_branch(ctx, name):
    """True when a reflog entry names the task's own branch (locally or on a remote)."""
    for prefix in ("refs/heads/", "refs/remotes/"):
        if name.startswith(prefix):
            name = name[len(prefix):]
    return name == ctx.branch or name.endswith("/" + ctx.branch)


def is_ancestor(ctx, commit, ref):
    """Whether `commit` is in `ref`'s history. git answers yes with 0 and no with 1; any other exit (an unknown
    commit, a damaged repository) is git failing, which raises GuardBlock rather than read as "no"."""
    code = subprocess.run(["git", "merge-base", "--is-ancestor", commit, ref], cwd=ctx.root,
                          capture_output=True).returncode
    if code not in (0, 1):
        raise GuardBlock(f"git can't tell whether {commit[:7]} is in {ref[:40]} (exit {code})")
    return code == 0


def integrations(ctx, snap):
    """The commits that merges, pulls and rebases of other branches brought in since the snapshot. An entry naming
    another branch (a stacked parent included) counts; an unnamed one (a plain pull, a merge committed after a
    conflict) counts unless its commit is in a remote-tracking copy of the task's branch (pulling the task's own
    branch brings the task's work). Raises GuardBlock when HEAD moved and its reflog doesn't reach back to the
    snapshot: what came in can't be told apart then."""
    head = git("rev-parse", "-q", "--verify", "HEAD^{commit}", cwd=ctx.root)
    if head == snap["head"]:
        return []   # HEAD hasn't moved: whatever differs was edited in this tree
    entries = reflog_entries(ctx)
    start = snap["head"]
    # The entry that put HEAD on the snapshot's commit (the last one no later than the snapshot, as the reflog
    # counts whole seconds); without one, the entries from the snapshot's second on.
    last = [i for i, e in enumerate(entries) if e[2] <= snap["at"] and e[1] == start]
    if last:
        since, covered = entries[last[-1] + 1:], True
    else:
        since = [e for e in entries if e[2] >= snap["at"]]
        covered = any(e[2] < snap["at"] for e in entries) or bool(
            since and (since[0][0] == start or (start is None and set(since[0][0]) == {"0"})))
    if not covered:
        raise GuardBlock("HEAD's reflog doesn't reach back to the approval, so what merges or rebases brought in "
                         "since then can't be told apart from the task's work")
    out, copies = [], None
    # The task's own past (the snapshot's commit and every HEAD it had since, on its branch): a commit it already
    # held brings nothing in, whatever the entry names (a rebase onto its own commits, picks that fast-forward, a
    # reset undone). A trip to another branch (checkout away and back) adds nothing to it.
    moves = [re.match(r"checkout: moving from .* to (\S+)$", e[3]) for e in entries[:len(entries) - len(since)]]
    moves = [m for m in moves if m]
    past, on_task = ([start] if start else []), (not moves or own_branch(ctx, moves[-1].group(1)))

    def held(c):
        return any(is_ancestor(ctx, c, h) for h in past)

    for old, new, _, subject in since:
        if on_task and set(old) != {"0"} and old not in past:
            past.append(old)
        moved = re.match(r"checkout: moving from .* to (\S+)$", subject)
        if moved:
            on_task = own_branch(ctx, moved.group(1))
        name, commits = incoming_of(ctx, new, subject)
        commits = [c for c in commits if not held(c)]
        if not commits:
            continue
        if name and not re.fullmatch(r"[0-9a-f]{7,64}", name):
            if not own_branch(ctx, name):
                out += commits
            continue
        if copies is None:   # unnamed: the task's own work only when a remote copy of its branch holds it
            listed = git("for-each-ref", "--format=%(refname)", "refs/remotes", cwd=ctx.root)
            if listed is None:
                raise GuardBlock("git can't list the remote-tracking branches")
            copies = [ref for ref in listed.splitlines() if ref.endswith("/" + ctx.branch)]
        for c in commits:
            if not any(is_ancestor(ctx, c, ref) for ref in copies):
                out.append(c)
    return out


def guard_found(ctx, mod):
    """(changed, deleted, note) for the test guard; raises GuardBlock when it can't be told."""
    line = guard_base_line(ctx)
    if line is not None:   # the human's way out: compare with the merge-base with a named start
        if not line or line.startswith("-"):
            raise GuardBlock(f"the `Guard base:` line names no commit or branch ({line!r})")
        commit = git("rev-parse", "-q", "--verify", line + "^{commit}", cwd=ctx.root)
        if not commit:
            raise GuardBlock(f"`Guard base: {line}` is not a commit or branch in this repository")
        if not git("merge-base", "HEAD", commit, cwd=ctx.root):
            raise GuardBlock(f"HEAD has no common commit with `Guard base: {line}`")
        changed, deleted, _ = mod.changed_tests(ctx.root, commit)
        return changed, deleted, f"test files compared with the merge-base with `Guard base: {line}`"
    lock = ctx.read_lock()
    if lock is None:
        raise GuardBlock("the approval record (.lock.json) can't be read")
    if SNAPSHOT_KEY not in lock:   # approved before snapshots existed: today's rule, and said
        base = base_branch(ctx)
        if getattr(ctx, "base_branch_error", None):
            raise GuardBlock(ctx.base_branch_error)
        changed, deleted, note = mod.changed_tests(ctx.root, base)
        return changed, deleted, ("no test snapshot from the approval (the task was approved before Lodestar "
                                  "took one): " + (note or f"test files compared with the merge-base with {base}"))
    snap = valid_snapshot(lock[SNAPSHOT_KEY])
    changed, deleted = mod.snapshot_changes(ctx.root, snap["files"], mod.test_blobs(ctx.root),
                                            integrations(ctx, snap))
    return changed, deleted, None


def guard_report(ctx, mod, tmap):
    """(problems, notes) of the test guard. Anything that keeps it from telling what the task changed is a problem
    naming the cause and the `Guard base:` way out: never a pass."""
    try:
        found = guard_found(ctx, mod)
    except GuardBlock as e:
        return [f"test guard can't tell which test files the task changed: {e}. {GUARD_WAY_OUT}"], []
    except Exception as e:
        return [f"test guard can't tell which test files the task changed: {type(e).__name__}: {e}. "
                f"{GUARD_WAY_OUT}"], []
    return mod.guard_problems(ctx.root, None, tmap, found=found)


def file_state(f):
    """One file for check_key: a kind byte, then the content's length and bytes for a readable file. Missing,
    directory, unreadable and absent each get their own kind, so no two states (or any content) hash alike."""
    from stat import S_ISDIR
    if f is None:
        return b"N"
    try:
        data = f.read_bytes()
        return b"F" + len(data).to_bytes(8, "big") + data
    except OSError:
        pass
    try:   # why the read failed, asked without ever raising: only a clean "does not exist" is missing
        return b"D" if S_ISDIR(os.stat(str(f)).st_mode) else b"U"
    except (FileNotFoundError, NotADirectoryError):
        try:
            os.lstat(str(f))
            return b"U"   # a dangling symlink: something is there, it just can't be read
        except (FileNotFoundError, NotADirectoryError):
            return b"M"
        except OSError:
            return b"U"
    except OSError:
        return b"U"   # e.g. a parent folder that denies access: unreadable, never "missing"


def stop_check(ctx, c, data=None):
    """check() for the Stop hook: reuses the last result when its inputs are unchanged (a question-and-answer turn
    must not rerun minutes of tests), or when marking the task done is the only change since a green one. Returns
    (ok, report, how). Anything wrong with the cache means a full run."""
    key, tree = check_key(ctx, c), ctx.tree()
    cached = read_cache(ctx)
    if cached and (cached.get("key") == key or only_marked_done(ctx, c, cached)):
        metric_check(ctx, data, cached["ok"], cached["report"], "reused", 0)
        return cached["ok"], cached["report"], "reused"
    started = time.monotonic()
    ok, report = check(ctx, data=data)
    how = f"ran in {time.monotonic() - started:.1f} s"
    store_check(ctx, c, key, ok, report, tree)
    return ok, report, how


def store_check(ctx, c, key, ok, report, tree):
    """Keeps a check result for reuse (the Stop hook, close --if-finished), unless an input changed while it ran:
    then the result belongs to no single state. A green result of a task not yet done also keeps the key its approved
    switch to done will have (only_marked_done), unless the root ROADMAP.md, which `key` leaves out, changed meanwhile:
    `tree` is ctx.tree() from before the run. Never creates the working folder."""
    kept = {"key": key, "ok": ok, "report": report}
    if ok and not is_done(ctx) and tree == ctx.tree():
        kept["done_key"] = done_key(ctx, c)
    if check_key(ctx, c) != key or not ctx.work.is_dir():
        return
    tmp = ctx.check_cache.with_name(f".check-cache.{os.getpid()}")
    try:
        tmp.write_text(json.dumps(kept))
        os.replace(str(tmp), str(ctx.check_cache))   # whole or not at all, even with two sessions stopping
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass


def fit_report(head, report, tail, budget=CONTEXT_BUDGET):
    """The Stop hook's reason, head + report + tail, within `budget`. A report too long keeps its ✗ lines first,
    in order, then its stage lines and its last line (NOT DONE.), as many as fit (a single line too long, with
    nothing kept before it, is cut mid-line); then it says how many lines it dropped, keeps `tail` (what to do
    next, such as asking the human) and ends with the command that prints the full report."""
    full = head + report + tail
    if len(full) <= budget:
        return full
    lines = report.split("\n")
    failing = [i for i, l in enumerate(lines) if l.lstrip().startswith("✗")]
    stages = [i for i, l in enumerate(lines) if l.startswith(("[pending]", "[failing]", "[done]"))]
    tail = "\n" + tail.strip("\n") if tail.strip() else ""
    pointer = f"\nFull report: run {script_cmd()} check"
    room = budget - len(head) - len(tail) - len(pointer) - len("\n(+99999 more lines dropped)")
    kept = []
    for i in dict.fromkeys(failing + stages + [len(lines) - 1]):
        line = lines[i]
        if len(line) + 1 > room:
            if not kept and room > 40:   # a single line too long: cut mid-line
                kept.append(line[:room - 2] + "…")
            break
        kept.append(line)
        room -= len(line) + 1
    dropped = len([l for l in lines if l.strip()]) - len(kept)
    return head + "\n".join(kept) + f"\n(+{dropped} more lines dropped)" + tail + pointer


def first_failing(report):
    """The first failing condition of a check report (its first ✗ line), as one short line."""
    for line in str(report).splitlines():
        if line.lstrip().startswith("✗"):
            return one_line(line.lstrip()[1:], 100)
    return "see the report"


def unreadable_report(ctx):
    """Why the task's state can't be read, for the Stop hook (load_criteria() gave None)."""
    if ctx.flow() == "behaviours":
        return "✗ " + (getattr(ctx, "flow_error", None) or ctx.rel(ctx.intent) + " can't be read")
    # A deleted INTENT.md leaves flow() at "none": the approval record still tells the behaviour flow (no
    # criteria.json was approved). An unreadable record tells nothing, so the criteria.json message stays.
    lock, gone = ctx.read_lock(), not (ctx.intent.exists() or ctx.intent.is_symlink())
    if gone and ctx.lock_lost():
        return (f"✗ {ctx.rel(ctx.intent)} is missing, and so is the approval record: write the intent again (its last "
                f"approved text may still be in {APPROVED_DIR}/) and have the human approve it.")
    if gone and lock is not None and lock["hashes"].get(ctx.rel(ctx.criteria)) is None:
        return f"✗ {ctx.rel(ctx.intent)} is missing: restore the approved version (approval needed)."
    return f"✗ {ctx.rel(ctx.criteria)} is missing or not valid JSON: fix it (approval needed)."


def cannot_approve(ctx):
    """Why the working folder holds nothing an approval could make count, or None. Approving it all the same would
    say "Approved" over an intent that stays unapproved (see lock_problems)."""
    flow = ctx.flow()
    if flow == "conflict":
        return "INTENT.md says `Flow: behaviours` but criteria.json exists; keep one flow (remove the line or the file)"
    if flow == "behaviours":
        return None
    intent, criteria = ctx.intent.exists(), ctx.criteria.exists()
    if not intent:
        return "INTENT.md is missing" if criteria else "there is no intent for this branch in this checkout"
    if criteria:
        return None
    return "criteria.json is missing" if flow == "criteria" else \
        "INTENT.md has no `Flow: behaviours` line, and there is no criteria.json"


def waiting_elsewhere(ctx):
    """[(branch, command)] for the repository's other checkouts whose current branch has an intent to approve: the
    human's terminal may be in the wrong one. A courtesy: a checkout that can't be read is left out."""
    out = []
    for line in (git("worktree", "list", "--porcelain", cwd=ctx.root) or "").splitlines():
        if not line.startswith("worktree "):
            continue
        try:
            path = Path(line[len("worktree "):]).resolve()
            other = Ctx(str(path))
            # git answers for the checkout around a folder that lost its own .git
            if (other.active and other.root.resolve() == path != ctx.root.resolve()
                    and cannot_approve(other) is None and not other.approved()):
                out.append((other.branch, approve_cmd(other)))
        except Exception:
            continue
    return out


def cmd_approve(ctx):
    """The human's approval in a terminal (run_hook has refused everyone else). Names the branch and the folder before
    and after, and says "Approved" only once the intent is. Returns the exit code."""
    where, why = f"branch {ctx.branch}, folder {ctx.work}", cannot_approve(ctx)
    print(f"Branch: {ctx.branch}\nFolder: {ctx.work}")
    if not why:
        print(f"Intent: {state_summary(ctx)}")
    for branch, command in waiting_elsewhere(ctx):
        print(f"Another checkout has an intent waiting for approval, branch {branch}: `{command}`")
    if why:
        print(f"Nothing to approve here: {why}.")
        return 1
    if input("Approve the current version of the intent? Type YES: ").strip() != "YES":
        sys.exit("Cancelled.")
    try:
        ctx.relock()
        problems = ctx.lock_problems()
    except OSError as e:
        problems = [f"the approval can't be recorded ({e})"]
    print(f"NOT approved: {'; '.join(problems)} ({where})" if problems else f"Approved: {where}")
    return 1 if problems else 0


def cmd_restore(ctx):
    """Puts back the approved INTENT.md and criteria.json where they were changed or deleted without approval; the
    text it replaces is kept beside the copy first, or nothing is written. No approval changes: the restored text
    is approved because it is the approved text, so Claude may run this. Returns the exit code."""
    ctx.upgrade_lock()   # a record from an older version fingerprints criteria.json another way
    lock = ctx.read_lock()
    if lock is None:
        print("Nothing restored: there is no readable approval record.")
        return 1
    usable, failed = ctx.restorable(lock), False
    lost = [f for f in ctx.not_as_approved(lock) if f not in dict(usable)]
    for f, data in usable:
        try:
            now, kept = f.read_bytes() if f.is_file() else None, None
            if now not in (None, data):   # another session may have restored it since: nothing to set aside then
                kept = set_aside(ctx.approved_dir(), f.name, now)
            replace_file(f, data)
        except OSError as e:
            failed = True
            print(f"✗ {ctx.rel(f)} not restored: {e}")
            continue
        ctx.log(f"restored {ctx.rel(f)}")
        print(f"✓ {ctx.rel(f)}: the approved text is back" + (f"; the text it replaced is in {ctx.rel(kept)}" if kept
                                                              else ""))
    for f in lost:
        print(f"✗ {ctx.rel(f)} not restored: no usable copy of its approved text. The human approves it again.")
    if not usable and not lost:
        print("Nothing to restore: no approved text of INTENT.md or criteria.json was changed.")
    print(f"Intent: {state_summary(ctx)}")
    return 1 if failed or lost else 0


def set_aside(folder, name, text):
    """Keeps `text` (bytes) in `folder` as <name>.replaced, or -2, -3… when that one holds another text: what was
    set aside before, maybe a human's edit, is never overwritten. Returns the file. Raises OSError."""
    for n in range(1, 1000):
        f = folder / (f"{name}.replaced" + (f"-{n}" if n > 1 else ""))
        try:
            with f.open("xb") as out:
                out.write(text)
            return f
        except FileExistsError:
            if f.is_file() and f.read_bytes() == text:
                return f
    raise OSError("too many texts set aside")


def hook_stop(ctx, data):
    sync_askers(ctx)
    if not ctx.lock.exists() and not ctx.lock_lost():
        return   # no approved intent yet: the pre-tool gate holds the code instead
    if asked_by(ctx, data):
        ctx.log("stop allowed: question pending for the human")
        metric(ctx, data, "stop", outcome="allowed", reason="question pending for the human")
        return
    c = ctx.load_criteria()
    if c is not None and c.get("status") == "done" and ctx.approved():
        ctx.log("stop allowed: task done")
        metric(ctx, data, "stop", outcome="allowed", reason="task done")
        tell_open_question(ctx)
        return
    if not holds(ctx, data):   # e.g. a /btw side chat or a second terminal that only reads
        ctx.log(f"stop allowed: session {session_key(data)[:8]} changed nothing for the task")
        emit_json({"systemMessage": f"[Intent mode] This session changed nothing for the task on branch "
                                           f"\"{ctx.branch}\", so it is not held to its done check."})
        metric(ctx, data, "stop", outcome="allowed", reason="session changed nothing for the task")
        return
    if agent_at_work(ctx, data):
        ctx.log("stop allowed: background subagent still running")
        metric(ctx, data, "stop", outcome="allowed", reason="background subagent still running")
        return   # e.g. the evaluator is running: Claude Code resumes the session when it finishes
    own = session_file(ctx, data)
    counter = own if own is not None and ctx.sessions.is_dir() else ctx.blocks   # per session when it can be told apart
    folder_aside(ctx, counter)
    if c is None:
        hint = ["✗ " + h for h in ctx.restore_hint(ctx.read_lock())]
        ok, report, how = False, "\n".join([unreadable_report(ctx)] + hint), "not run"
    else:
        ok, report, how = stop_check(ctx, c, data)
    def reset():
        if counter is ctx.blocks:
            ctx.blocks.unlink(missing_ok=True)
        else:
            counter.write_text("{}")   # the file stays: the session keeps being held
    if ok:
        reset()
        ctx.log(f"stop allowed: check green ({how})")
        metric(ctx, data, "stop", outcome="allowed", reason="check green")
        tell_open_question(ctx)
        return
    n, last_tree, total = read_blocks(counter)
    tree = ctx.tree()
    n = 1 if last_tree is not None and tree != last_tree else n + 1   # progress resets the count...
    total += 1                                                       # ...but not the total
    if n > MAX_BLOCKS or total > MAX_TOTAL:
        why = (f"{MAX_BLOCKS} restarts without progress" if n > MAX_BLOCKS
               else f"{MAX_TOTAL} restarts since your last message")
        pending = question_pending(ctx)
        before = (read_askers(ctx) or {"*"}) if pending else set()   # who had asked, before the kit's own write
        previous = ctx.needs_human.read_text(errors="replace") if pending else ""
        ctx.needs_human.write_text(previous + f"Stopped after {why}.\n\n{report}\n")
        add_asker(ctx, data, before)
        reset()
        ctx.log(f"stop handed back to the human (check {how})")
        metric(ctx, data, "stop", outcome="handed_back", reason=why, restart=n, total=total)
        try:   # tell the human, in one line and on the desktop; a failure here changes nothing above
            msg = f"[Lodestar] handed back to you after {why}: the question is in {ctx.rel(ctx.needs_human)}"
            emit_json({"systemMessage": msg,
                       "terminalSequence": notify_sequence(f"Handed back to you: {first_failing(report)}")})
        except Exception as e:
            ctx.log(f"hand-back notice skipped: {type(e).__name__}: {e}")
        return
    counter.write_text(json.dumps({"n": n, "tree": tree, "total": total}))
    bg = data.get("background_tasks")
    kinds = ",".join(str(t.get("type") or t.get("kind") or "?") if isinstance(t, dict) else type(t).__name__
                     for t in bg) if isinstance(bg, list) else type(bg).__name__
    ctx.log(f"stop-block {n}/{MAX_BLOCKS} background={kinds or 'none'} check {how}")
    metric(ctx, data, "stop", outcome="held", reason="not done", restart=n, total=total)
    try:
        headline = f"[Lodestar] not done: {first_failing(report)}\n"
    except Exception:
        headline = "[Lodestar] not done: see the report\n"
    reason = fit_report(headline + f"[Intent mode] Not done (restart {n}/{MAX_BLOCKS}):\n", report,
                        "\n\nKeep going until everything matches. If you need a decision from the human "
                        "(ambiguity, a criterion that looks wrong), write the question in "
                        f"{ctx.rel(ctx.needs_human)} and in PROGRESS.md, ask it, then stop.\n")
    # Exit 2 blocks on its own, even if the JSON were lost or ignored. Claude Code still reads JSON on exit 2: the
    # blocking decision's reason is what Claude gets, and systemMessage is the human's one line. stderr keeps the
    # same text, for a client that ignores the JSON.
    try:
        emit_json({"decision": "block", "reason": reason, "systemMessage": headline.rstrip("\n")})
    except Exception as e:   # the exit code below still holds the session
        ctx.log(f"stop JSON skipped: {type(e).__name__}: {e}")
    sys.stderr.write(reason)
    sys.exit(2)


# ---------------------------------------------------------------- manual commands
BACKLOG_TAG = re.compile(r"\[(kept:\s*[^\]\s][^\]]*|dropped|done)\]\s*$", re.I)   # at the end of the item's line
# The agent's proposal, written with the item (METHOD.md rule 7). Not a decision: BACKLOG_TAG doesn't match it, so
# the item stays unsettled until the human confirms it and the agent turns it into its tag.
BACKLOG_PROPOSAL = re.compile(r"\s*\[proposed:\s*([^\]]*?)\s*\]\s*$", re.I)
LIST_ITEM = re.compile(r"^( *)(?:[-*+]|\d{1,9}[.)])(?:[ \t]+(.*))?$")


def unsettled_backlog(ctx):
    """What close would lose: top-level BACKLOG.md items with no [kept: <where>], [dropped] or [done] tag at the end
    of their line, plus any text outside a list item. Top level = the smallest indent used by list items (any
    Markdown marker: -, *, +, 1., 1)); deeper items and indented lines belong to the item above. A BACKLOG.md that
    exists but can't be read counts as pending: the backlog is never deleted unseen."""
    path = ctx.work / "BACKLOG.md"
    if not path.exists() and not path.is_symlink():
        return []
    try:
        if not path.is_file():
            raise OSError("not a regular file")
        text = path.read_text(encoding="utf-8", errors="replace").lstrip("﻿")
    except OSError as e:
        return [f"(BACKLOG.md can't be read: {e}; check it by hand, then fix or delete it)"]
    pending = []
    for comment in re.findall(r"<!--(.*?)-->", text, flags=re.S):   # hidden when rendered, but still an idea
        if comment.strip():
            pending.append(f"(text inside an HTML comment) {' '.join(comment.split())}")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)   # then parse the rest; text around comments stays
    if "<!--" in text:   # an unclosed comment would hide everything after it
        pending.append("(an HTML comment is never closed: everything after <!-- would be lost)")
    lines = [l.replace("\t", "    ").rstrip() for l in text.splitlines()]
    top = min((len(m.group(1)) for l in lines if (m := LIST_ITEM.match(l))), default=0)
    owner = False   # is there a top-level item with text right above, that deeper lines belong to?
    for l in lines:
        s = l.strip()
        if not s:
            continue
        if re.match(r"#{1,6}(\s|$)", s):   # a real heading: a section title, not an item; it ends the item above
            owner = False
            continue
        m = LIST_ITEM.match(l)
        indent = len(l) - len(l.lstrip(" "))
        if m and indent == top:
            body = (m.group(2) or "").strip()
            owner = bool(body)   # an empty bullet owns nothing: lines under it stand on their own
            if body and not BACKLOG_TAG.search(l):
                pending.append(body)
        elif indent > top and owner:
            continue   # detail or sub-item of the top-level item above, decided with it
        else:
            pending.append(f"(not under a decided top-level item) {s}")
            owner = False
    return pending


def by_proposal(pending):
    """close's refusal lines for unsettled_backlog()'s items, grouped under the agent's proposal (first seen first,
    items without one last), so the human confirms the whole list in one answer instead of item by item."""
    groups = {}
    for item in pending:
        m = BACKLOG_PROPOSAL.search(item)
        where = m.group(1) if m and m.group(1) else None
        text = item[:m.start()] if m and m.group(1) else item
        groups.setdefault(where, []).append(text)
    out = []
    for where in [w for w in groups if w is not None] + ([None] if None in groups else []):
        out.append(f"  Proposed: {where}" if where is not None else "  No proposal yet:")
        out += [f"    - {t[:100]}" for t in groups[where]]
    return out


def uncommitted(ctx):
    """What git status shows (untracked files included; the working folder is git-ignored), or None when git
    can't tell, which close counts as uncommitted."""
    ctx.ensure_excluded()
    r = subprocess.run(["git", "status", "--porcelain", "--untracked-files=normal"], cwd=ctx.root,
                       capture_output=True, text=True)
    return [l for l in r.stdout.splitlines() if l.strip()] if r.returncode == 0 else None


def refuse_uncommitted(ctx, force):
    """Close comes after the commit: refuse while the branch has work git doesn't hold (--force closes anyway).
    Runs before the checks, which can take minutes."""
    if force:
        return
    dirty = uncommitted(ctx)
    if dirty is None:
        sys.exit("Close refused: git can't tell whether everything is committed (git status failed). "
                 "Check by hand, then add --force to close anyway.")
    if dirty:
        more = f"\n  ... and {len(dirty) - 10} more" if len(dirty) > 10 else ""
        sys.exit("Close refused: the branch has work that isn't committed:\n"
                 + "\n".join("  " + l for l in dirty[:10]) + more
                 + "\nCommit it (or stash it), then close again; add --force to close anyway.")


def ref_exists(ctx, ref):
    return git("rev-parse", "-q", "--verify", ref + "^{commit}", cwd=ctx.root) is not None


def base_branch(ctx):
    """The branch a task is merged into: origin's default branch, else main, else master (None: none found).
    Asked of git once per hook call (forget() drops it): close and, for tasks without a test snapshot, the test
    guard and check_key all use this one answer."""
    memo = getattr(ctx, "_memo", None)
    if memo is not None and "base_branch" in memo:
        return memo["base_branch"]
    r = subprocess.run(["git", "symbolic-ref", "-q", "refs/remotes/origin/HEAD"], cwd=ctx.root,
                       capture_output=True, text=True)
    # exit 1: origin has no default branch recorded; anything else is git failing (an unreadable ref), which
    # close tolerates (it falls back to main/master) but the test guard must not: it reads base_branch_error.
    ctx.base_branch_error = (None if r.returncode in (0, 1) else
                             f"git can't read origin's default branch (symbolic-ref exit {r.returncode})")
    head = r.stdout.strip() if r.returncode == 0 else ""
    names =([head[len("refs/remotes/origin/"):]] if head.startswith("refs/remotes/origin/") else []) + ["main", "master"]
    found = None
    for name in names:
        if ref_exists(ctx, f"refs/heads/{name}") or ref_exists(ctx, f"refs/remotes/origin/{name}"):
            found = name
            break
    if memo is not None:
        memo["base_branch"] = found
    return found


def merge_state(ctx, base):
    """"merged" when HEAD is in the base (local or origin's), "squash" when merging it would change nothing
    (a squash merge; needs git 2.38 for merge-tree --write-tree), None otherwise. Local refs only: no fetch."""
    refs = [r for r in (f"refs/heads/{base}", f"refs/remotes/origin/{base}") if ref_exists(ctx, r)]
    for ref in refs:
        if subprocess.run(["git", "merge-base", "--is-ancestor", "HEAD", ref], cwd=ctx.root,
                          capture_output=True).returncode == 0:
            return "merged"
    for ref in refs:
        merged = git("merge-tree", "--write-tree", ref, "HEAD", cwd=ctx.root)
        if merged and merged.split()[0] == git("rev-parse", ref + "^{tree}", cwd=ctx.root):
            return "squash"
    return None


def linked_worktree(ctx):
    """True in a worktree added with `git worktree add` (its git folder isn't the shared one)."""
    own, common = (git("rev-parse", flag, cwd=ctx.root) for flag in ("--git-dir", "--git-common-dir"))
    if not own or not common:
        return False
    return (ctx.root / own).resolve() != (ctx.root / common).resolve()


def app_worktree(ctx):
    """True in a Claude Code desktop-app worktree: a linked worktree directly in a `.claude/worktrees/` folder.
    Archiving its session removes it, working folder included; a worktree made by hand isn't removed that way."""
    parent = ctx.root.resolve().parent
    return parent.name == "worktrees" and parent.parent.name == ".claude" and linked_worktree(ctx)


def branch_advice(ctx):
    """After close: how to remove the task branch, or a warning that it isn't merged yet. Says how, changes
    nothing: switching branch or deleting one stays the human's act."""
    if git("symbolic-ref", "-q", "HEAD", cwd=ctx.root) is None:
        return []   # detached HEAD: no branch to remove
    base = base_branch(ctx)
    if base is None:
        return ["No main or master branch found: remove the task branch yourself once it is merged."]
    if ctx.branch == base:
        return []
    state = merge_state(ctx, base)
    flag = "-D" if state == "squash" else "-d"
    if app_worktree(ctx):
        steps = ["archive this session in the Claude Code app   # it removes this worktree",
                 f"git branch {flag} {shlex.quote(ctx.branch)}   # then, from the main checkout"]
    elif linked_worktree(ctx):
        steps = [f"git worktree remove {shlex.quote(str(ctx.root))}   # from the main checkout",
                 f"git branch {flag} {shlex.quote(ctx.branch)}"]
    else:
        steps = [f"git switch {shlex.quote(base)}", f"git branch {flag} {shlex.quote(ctx.branch)}"]
    if state:
        head = f"Branch \"{ctx.branch}\" is merged into {base}" + (" (squash merge)" if state == "squash" else "") \
               + ": remove it with"
    else:
        head = (f"Warning: branch \"{ctx.branch}\" is not merged into {base} yet. Once it is, remove it with "
                f"(-D instead of -d after a squash merge)")
    return ["", head + ":"] + ["  " + s for s in steps]


def repo_rel(ctx, arg):
    """A path given on the command line (relative to the current folder, or absolute) as a repository-relative
    POSIX path; the argument unchanged when it lies outside the repository (it then matches no map entry)."""
    p = Path(os.path.abspath(arg))
    for base in (ctx.root, ctx.root.resolve()):
        for cand in (p, p.parent.resolve() / p.name):
            try:
                return cand.relative_to(base).as_posix()
            except ValueError:
                continue
    return arg


def cmd_mutants(ctx, args):
    """`intent.py mutants <test-file>`: the mutation report for one mapped test file (a command, never a hook).
    Exit 0 with a summary; 1 when the file isn't mapped, the baseline is broken or the run fails (an interrupted
    or crashing run writes no report)."""
    if len(args) != 1:
        print(f"Usage: {script_cmd()} mutants <test-file>")
        return 1
    mod, why = kit_module("mutants")
    bmod, bwhy = behaviours_module()
    if mod is None or bmod is None:
        print(f"[Intent mode] mutants can't run: {why or bwhy}")
        return 1
    rel = repo_rel(ctx, args[0])
    print(f"[Intent mode] mutants for {rel} (each mutant runs in a temporary copy; this can take a while)...",
          file=sys.stderr, flush=True)
    try:
        report = mod.run_mutants(ctx, rel, bmod, run_shell, progress_to_stderr)
    except mod.MutantsError as e:
        print(f"[Intent mode] mutants: {e}")
        return 1
    except Exception as e:
        print(f"[Intent mode] mutants failed, no report written: {type(e).__name__}: {e}")
        return 1
    if report is None:
        print(f"[Intent mode] {rel}: nothing to mutate (no critical behaviour with a Python target "
              "`path.py::function`); no report needed.")
        return 0
    metric(ctx, None, "mutants", file=rel, **(metrics_helper("mutants_fields", report) or {}))
    shown = ctx.rel(ctx.work / ".mutants" / (bmod.key_of(rel) + ".json"))
    print(mod.summary(report, shown))
    return 0 if report["baseline"] == "ok" else 1


def cmd_close(ctx, yes, force=False, reuse=False, digest=True):
    """`reuse`: take the last stored check result when nothing it reads has changed (close --if-finished, which
    Claude Code aborts after 2 minutes); plain close always runs the checks. The insights digest is printed just
    before the folder is deleted, and after the report on a run that refuses (`digest`=False leaves that to the
    caller, which prints it after its own explanation)."""
    try:
        settle_close(ctx, yes, force, reuse)
    except SystemExit:
        if digest:
            print("\n" + closing_text(ctx))
        raise
    print("\n" + closing_text(ctx))   # the last chance: the metrics go with the folder
    ctx.deleting = True   # from here on, an error may have deleted part of the folder
    shutil.rmtree(ctx.work)
    for d in (ctx.work.parent, ctx.work.parent.parent):   # .claude/work, then .claude, if left empty
        try:
            d.rmdir()
        except OSError:
            break
    print("Working folder deleted.")
    advice = branch_advice(ctx)
    if advice:
        print("\n".join(advice))


def settle_close(ctx, yes, force, reuse):
    """Everything close requires before deleting: the checks, a settled backlog, no pending question and the
    human's YES. Any refusal exits (SystemExit)."""
    refuse_uncommitted(ctx, force)
    if reuse:
        ok, report, _ = stop_check(ctx, None)
    else:
        progress_to_stderr("Running the checks before closing (every verify command; this can take a few minutes)...")
        ok, report = check(ctx, progress_to_stderr)
    print(report)
    if not ok and not force:
        sys.exit("\nNot compliant: close refused (add --force to close anyway).")
    pending = unsettled_backlog(ctx)   # never bypassed, not even by --force: the backlog is never lost silently
    if pending or question_pending(ctx):
        why = []
        if pending:
            why.append(f"{len(pending)} item(s) in {ctx.rel(ctx.work)}/BACKLOG.md have no decision yet:\n"
                       + "\n".join(by_proposal(pending))
                       + "\nConfirm the whole list in one answer, correcting only what you disagree with (type "
                         "/lodestar:close for the walk): Claude then puts each item's tag, [kept: <where>], [dropped] "
                         "or [done], at the end of its top-level line, for example "
                         "`- Cache the results [kept: ROADMAP.md]` (a tag anywhere else doesn't count; a "
                         "[proposed: ...] is not a decision).")
        if question_pending(ctx):
            why.append(f"A question is still pending in {ctx.rel(ctx.needs_human)}: once it is answered, "
                       "Claude empties that file (or delete it yourself).")
        sys.exit("\nClose refused, so nothing is lost:\n" + "\n".join(why))
    if not yes:
        if not sys.stdin.isatty():   # e.g. a `!` command in Claude Code: nobody can type YES
            sys.exit(f"\nNo terminal to type YES here: run it again with --yes to delete {ctx.rel(ctx.work)}/ "
                     "(in Claude Code, type /lodestar:close: it does that once the task is marked done).")
        try:
            answer = input(f"\nDelete {ctx.rel(ctx.work)}/ ? Type YES: ")
        except EOFError:
            answer = ""
        if answer.strip() != "YES":
            sys.exit("Cancelled.")


def archive_hint(ctx):
    """In a desktop-app worktree, the closing walk may end by archiving the session instead of a second
    /lodestar:close. Archiving runs none of close's checks, so every earlier step stays required."""
    if not app_worktree(ctx):
        return []
    return ["", "This is a Claude Code desktop-app worktree: the closing walk can end by archiving this session "
                "instead of typing /lodestar:close again (archiving removes this worktree and its working folder). "
                "Every step before stays required, since archiving checks nothing: check green, every backlog item "
                "tagged, no question pending, status \"done\", and nothing uncommitted (git status --porcelain "
                "prints nothing)."] + branch_advice(ctx)


def app_worktrees_of(ctx):
    """Does this main checkout have desktop-app worktrees (linked ones, directly in its `.claude/worktrees/`)?"""
    try:
        return not linked_worktree(ctx) and any((d / ".git").is_file()
                                                for d in (ctx.root / ".claude" / "worktrees").iterdir())
    except OSError:
        return False


def project_ctx(ctx, project):
    """The checkout `close --dir <project>` acts on, or None when it can't be told. /lodestar:close passes
    ${CLAUDE_PROJECT_DIR}, because its inline line runs in the shell's current folder, which moves after a `cd`. In a
    desktop-app worktree session that variable is the main checkout, not the worktree. So the shell's checkout wins
    while it belongs to the project's repository; elsewhere the project folder does, unless the session may belong to
    one of its desktop-app worktrees: closing the main checkout's task would then be a guess."""
    if not project or not Path(project).is_dir():
        return ctx   # not substituted (an older Claude Code): the shell's folder, as before
    other = Ctx(project)
    here, there = (getattr(c, "common_dir", None) for c in (ctx, other))   # known even where Lodestar is switched off
    if here and there and Path(here).resolve() == Path(there).resolve():
        return ctx
    return None if other.active and app_worktrees_of(other) else other   # inactive: nothing to close, and it says so


def option(name, args):
    """The value after `name` on the command line, or None."""
    return args[args.index(name) + 1] if name in args[:-1] else None


def cmd_close_if_finished(ctx, yes):
    """The inline line of /lodestar:close: closes only a task marked done and settled. A refusal never exits
    non-zero (Claude Code would abort the command and Claude would see nothing): it says why on stdout, so the
    command goes on to the closing walk. --force has no effect here."""
    c = ctx.load_criteria()
    if not isinstance(c, dict) or c.get("status") != "done":
        state = "can't be read" if not isinstance(c, dict) else f"is \"{c.get('status')}\""
        source = ctx.intent if ctx.flow() == "behaviours" else ctx.criteria
        print(f"Not closed: the task isn't marked done yet (its status in {ctx.rel(source)} {state}), so "
              "the closing steps come first. Nothing was checked or deleted.")
        print("\n".join(archive_hint(ctx)))
        print("\n" + closing_text(ctx))
        return
    real = sys.stderr
    sys.stderr = sys.stdout   # one stream: whatever close says reaches Claude in order
    try:
        cmd_close(ctx, yes, force=False, reuse=True, digest=False)
    except SystemExit as e:
        if e.code not in (None, 0):
            if isinstance(e.code, str):
                print(e.code)
            print("\nNot closed: nothing was deleted.")
            print("\n".join(archive_hint(ctx)))
            print("\n" + closing_text(ctx))
    except Exception as e:   # e.g. a criteria.json marked done but malformed: say so instead of aborting the command
        partway = getattr(ctx, "deleting", False)
        print(f"\nNot closed: Lodestar stopped on an error ({type(e).__name__}: {e}). "
              + (f"The deletion stopped partway: check {ctx.rel(ctx.work)}/ and run close again."
                 if partway else "Nothing was deleted: fix what the error names, then type /lodestar:close again."))
        print("\n".join(archive_hint(ctx)))
        if not partway:
            print("\n" + closing_text(ctx))
    finally:
        sys.stderr = real


HOOK_EVENTS = {"session-start": "SessionStart", "prompt": "UserPromptSubmit", "pre-tool": "PreToolUse",
               "post-tool": "PostToolUse", "stop": "Stop", "subagent-start": "SubagentStart",
               "notification": "Notification"}
SETTINGS_FILES = (".claude/settings.json", ".claude/settings.local.json")
OFF_KEY = (".claude", "work", "off")   # .claude/work/OFF: a file or a folder there turns Lodestar off


def is_settings_file(ctx, path):
    """One of the repository's Claude Code settings files, however it is spelled."""
    return ctx.key(path) in {fold(s.split("/")) for s in SETTINGS_FILES}


def is_off_switch(ctx, path):
    """`.claude/work/OFF` or a path under it (which creates it as a folder), however it is spelled."""
    k = ctx.key(path)
    return k is not None and k[:len(OFF_KEY)] == OFF_KEY


PLUGIN = "lodestar"
PLUGIN_AWARE = "def plugin_" + "copy(ctx):"   # a copy of this script that knows the plugin (built, so this line doesn't match)


def config_dir():
    """Claude Code's config folder. The plugin's copy takes it from its own install path
    (<config>/plugins/cache/...), so an environment variable can't point it at another folder."""
    parts = Path(__file__).resolve().parts
    for i in range(len(parts) - 1):
        if parts[i] == "plugins" and parts[i + 1] == "cache" and i > 0:
            return Path(*parts[:i])
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def is_plugin_copy():
    parts = Path(__file__).resolve().parts
    return any(parts[i] == "plugins" and parts[i + 1] == "cache" for i in range(len(parts) - 1))


def registered(cmd, script):
    """Does the user's settings.json run this hook with that copy of the script?"""
    runs = re.compile(r'python[\d.]*\s+(?:"([^"]*/intent-mode/intent\.py)"|(\S*/intent-mode/intent\.py))\s+'
                      + re.escape(cmd) + r"(\s|$)")
    settings = read_json(config_dir() / "settings.json") or {}
    for entry in (settings.get("hooks") or {}).get(HOOK_EVENTS[cmd]) or []:
        for h in (entry.get("hooks") or []) if isinstance(entry, dict) else []:
            m = runs.search(str((h or {}).get("command") or ""))
            if m:
                other = Path(os.path.expanduser(m.group(1) or m.group(2)))
                if other.is_file() and (script is None or other.resolve() == script):
                    return other.resolve()
    return None


def read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except Exception:
        return None


def loaded_settings(ctx):
    """The repository's settings files Claude Code loaded for this session, lowest to highest precedence: those
    of $CLAUDE_PROJECT_DIR (the worktree in a terminal, the main checkout in the desktop app), then the main
    checkout's settings.local.json. One list per possible session: without the variable, both are possible."""
    common = Path(ctx.common_dir).resolve()
    # The folder that holds `.git`, even a bare one: Claude Code reads settings.local.json there too (observed).
    main = common.parent if common.name == ".git" else Path(ctx.root)
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    return [[folder / name for name in SETTINGS_FILES] + [main / SETTINGS_FILES[1]]
            for folder in ([Path(project)] if project else [Path(ctx.root), main])]


def plugin_copy(ctx):
    """The installed Lodestar plugin's copy of this script, if the plugin is installed and enabled for this
    session: the last settings file that names it enables it, reading the user's settings, the repository's
    loaded ones, then managed settings (highest precedence). None otherwise, and None when it can't be known:
    a copy that runs beside the plugin holds the session twice, one that steps aside for nothing holds nothing."""
    key = None
    for k, entries in ((read_json(config_dir() / "plugins" / "installed_plugins.json") or {}).get("plugins")
                       or {}).items():
        if k.split("@")[0] == PLUGIN:
            for e in entries if isinstance(entries, list) else []:
                script = Path(str(e.get("installPath") or "")) / "intent-mode" / "intent.py"
                if e.get("installPath") and script.is_file():
                    key, path = k, script
    if key is None:
        return None
    for loaded in loaded_settings(ctx):
        enabled = None
        for settings in (config_dir() / "settings.json", *loaded,
                         *managed_settings()):   # lowest to highest precedence (`--settings` can't be seen from here)
            data = read_json(settings)
            plugins = data.get("enabledPlugins") if isinstance(data, dict) else None
            value = plugins.get(key) if isinstance(plugins, dict) else None
            if isinstance(value, bool):
                enabled = value
        if not enabled:
            return None
    return path.resolve()


# Managed settings (set by an organization) take precedence over every other settings file.
MANAGED_DIR = Path("/Library/Application Support/ClaudeCode") if sys.platform == "darwin" \
    else Path("/etc/claude-code")


def managed_settings():
    """Managed settings files, lowest to highest precedence: managed-settings.json, then the drop-in folder's
    *.json in alphabetical order, the order Claude Code merges them in. Without them, an organization that
    enables or blocks Lodestar there would leave a repository's own copy guessing wrong (both copies running,
    or none)."""
    try:
        return [MANAGED_DIR / "managed-settings.json"] + sorted((MANAGED_DIR / "managed-settings.d").glob("*.json"))
    except OSError:
        return [MANAGED_DIR / "managed-settings.json"]


def runs_as_plugin(here):
    """True when Claude Code runs this copy as a plugin (`claude --plugin-dir`): CLAUDE_PLUGIN_ROOT, which it
    exports to plugin hooks, is the folder that holds this copy. A --plugin-dir plugin replaces the installed
    one of the same name, so stepping aside for the installed plugin would leave no hook running. If the
    variable reaches another registration of this copy, both run and pair up through the run-once marker."""
    root = os.environ.get("CLAUDE_PLUGIN_ROOT")
    try:
        return bool(root) and (Path(root) / "intent-mode" / "intent.py").resolve() == here
    except Exception:
        return False


def own_copy(here, checkout):
    """True when `here` is the kit's copy in that checkout of the repository (`intent-mode/intent.py`), and
    really inside it: a symlink out of the checkout doesn't count."""
    checkout = Path(checkout).resolve()
    return here == (checkout / "intent-mode" / "intent.py").resolve() and here.is_relative_to(checkout)


def main_checkouts_copy(ctx, here):
    """True when `here` is the copy in the repository's main checkout, seen from a linked worktree: the main
    checkout holds the shared git folder. In a desktop-app worktree `$CLAUDE_PROJECT_DIR` is the main checkout,
    so the repository's settings run that checkout's copy of the kit: the repository's own copy all the same.
    A bare repository has no main checkout, so nothing beside it counts. False on any error, so the hook runs.
    The paths are compared first: only a match costs a git call (every hook call pays for it)."""
    try:
        common = Path(ctx.common_dir).resolve()
        return own_copy(here, common.parent) and \
            git("--git-dir", str(common), "rev-parse", "--is-bare-repository", cwd=ctx.root) == "false"
    except Exception:
        return False


def shadowed(ctx, cmd):
    """Why this copy of the kit steps aside for this hook, so each hook runs once; None if it runs.
    - A repository's own copy (run by its .claude/settings.json, as in the kit's own repository; from a linked
      worktree, the main checkout's copy counts too) steps aside when the Lodestar plugin is enabled, or when
      the old user-level install runs this same hook.
    - The old user-level install (~/.claude/intent-mode) steps aside when the plugin is enabled.
    The plugin's copy never steps aside, so nothing written in a repository can silence it this way."""
    try:
        here = Path(__file__).resolve()
        root = Path(ctx.root).resolve()
        legacy = (config_dir() / "intent-mode" / "intent.py").resolve()
        plugin = plugin_copy(ctx)
        if is_plugin_copy():
            # The plugin never steps aside for anything a repository writes. Only an old user-level install
            # that predates the plugin (it can't step aside itself) makes it wait, until migrate.sh runs.
            if legacy.is_file() and PLUGIN_AWARE not in legacy.read_text(errors="replace") \
                    and registered(cmd, legacy):
                return ("old-install: the old copy-based install in your user settings runs this hook, so Lodestar "
                        "waits: run migrate.sh from a clone of the Lodestar repository, then restart Claude Code")
            return None
        if runs_as_plugin(here):
            return None   # `claude --plugin-dir`: Claude Code replaced the installed plugin with this copy
        if here == legacy and plugin and plugin != here:
            return "the old user-level install steps aside: the Lodestar plugin runs the hooks (run migrate.sh)"
        if not own_copy(here, root) and not main_checkouts_copy(ctx, here):
            return None   # not the repository's own copy (a symlink out of the repository doesn't count)
        if plugin and plugin != here:
            return "repository's own copy of the kit steps aside: the Lodestar plugin runs the hooks"
        other = registered(cmd, None)
        if other and other != here:
            return "repository's own copy of the kit steps aside: the user-level install runs the hooks"
        return None
    except Exception:
        return None


DEDUPE_WINDOW = 1.5   # seconds: two registrations of the kit get the same event within milliseconds
DEDUPE_FUTURE = 5.0   # seconds: a marker dated later than this was planted (or the clock jumped): never deferred to


def owner_ok(path):
    """True when the current user owns `path` (a path or an open file descriptor). A marker or markers folder
    written by another user must never make this copy defer. Without user ids (not macOS or Linux), no check."""
    if not hasattr(os, "getuid"):
        return True
    try:
        return os.stat(path).st_uid == os.getuid()
    except OSError:
        return False


def read_marker(marker):
    """A marker's content: {} when unreadable, None when another user owns it (checked on the opened file,
    so it can't be swapped between the check and the read)."""
    try:
        with open(marker) as f:
            if not owner_ok(f.fileno()):
                return None
            res = json.loads(f.read())
        return res if isinstance(res, dict) else {}
    except (ValueError, OSError):
        return {}


def dedupe_marker(cmd, raw):
    """Claim this exact hook event. Returns (True, marker) for the first copy of the kit to get it,
    (False, marker) for a second registration that got the same event (e.g. `claude --plugin-dir .` in
    Lodestar's own repository, whose settings also run its copy), (True, None) when deduplication is off
    or fails. Markers live in the system temp folder, never in the repository."""
    if os.environ.get("INTENT_DEDUPE", "on").lower() == "off" or is_plugin_copy():
        return True, None   # the installed plugin never defers to a marker: anyone could plant one
    try:
        folder = Path(tempfile.gettempdir()) / "lodestar-hooks"
        folder.mkdir(exist_ok=True)
        if not owner_ok(folder):
            return True, None   # another user's folder: nothing in it can be trusted, run normally
        now = time.time()
        for old in folder.iterdir():
            try:
                age = now - old.stat().st_mtime
                if age > 86400 or age < -DEDUPE_FUTURE or (age > 3600 and old.suffix != ".lock"):
                    old.unlink()
            except OSError:
                pass
        import fcntl
        marker = folder / hashlib.sha256(f"{cmd}\0{raw}".encode()).hexdigest()[:32]
        with open(marker.with_suffix(".lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)   # check-and-claim is atomic between copies
            try:
                age = time.time() - os.stat(marker).st_mtime
                if -DEDUPE_FUTURE <= age <= DEDUPE_WINDOW and owner_ok(marker):
                    return False, marker
            except FileNotFoundError:
                pass
            tmp = marker.with_suffix(f".{os.getpid()}")
            tmp.write_text(json.dumps({"pid": os.getpid()}))
            os.replace(tmp, marker)   # a stale marker of the same event long ago: a new delivery
            return True, marker
    except Exception:
        return True, None


def replay(marker):
    """Second registration: wait for the first copy's result and give exactly the same answer, so a Stop
    is never let through by the duplicate. Returns False (the caller then runs the hook itself) if the
    first copy dies or never leaves a result."""
    while True:
        res = read_marker(marker)
        if res is None:
            return False   # another user's file took the marker's place: answer ourselves
        if "code" in res:
            sys.stdout.write(res.get("out", ""))
            sys.stderr.write(res.get("err", ""))
            sys.stdout.flush(); sys.stderr.flush()
            os._exit(int(res.get("code", 0)))
        pid = res.get("pid")
        try:
            alive = isinstance(pid, int) and pid > 0 and (os.kill(pid, 0) is None)
        except OSError:
            alive = False
        if not alive:
            if "code" in (read_marker(marker) or {}):   # the first copy may have just finished: one last look
                continue
            return False
        time.sleep(0.05)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    data = {}
    raw = ""
    if cmd in HOOKS:
        try:
            raw = sys.stdin.read()
            data = json.loads(raw or "{}")
        except Exception:
            data = {}
    # Agent/Task launches reach pre-tool so a fixed-model agent can't be run on another model: every other launch
    # leaves at once, before any git call (one per subagent, so it must stay cheap). Post-tool (the subagent has
    # finished) goes on only to record its metrics: one Ctx, no decision.
    if (cmd == "pre-tool" and isinstance(data, dict) and data.get("tool_name") in AGENT_TOOLS
            and not model_override(data)):
        return
    # Hook: the cwd given by Claude Code. Manual command: the current folder (never
    # CLAUDE_PROJECT_DIR, which leaks into subprocesses and would check the wrong repository).
    try:
        ctx = Ctx((data.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()) if cmd in HOOKS else os.getcwd())
    except Exception as e:
        if cmd in HOOKS:     # a bug in the kit must never block your session
            sys.stderr.write(f"[Intent mode] internal error ignored: {e}\n")
            return
        raise
    if cmd == "close" and "--dir" in sys.argv:
        project, here = option("--dir", sys.argv), ctx
        ctx = project_ctx(ctx, project)
        if ctx is None:
            print(f"Not closed: the shell is in {os.getcwd()}, outside this session's project, and {project} has "
                  "desktop-app worktrees, so Lodestar can't tell which checkout this session works in. Nothing was "
                  "checked or deleted. Go back to the session's own folder (`cd`), then type /lodestar:close again.")
            sys.exit(0 if "--if-finished" in sys.argv else 1)
        if ctx is not here and ctx.active:
            print(f"Project folder: {ctx.root} (the shell is in {os.getcwd()}: `cd` back before the next steps).")
    aside = shadowed(ctx, cmd) if cmd in HOOKS else None
    if aside:   # before claiming the event: a copy that steps aside must leave it to the one that runs
        if cmd == "session-start":
            ctx.log(aside)
            if aside.startswith("old-install:"):   # the old copy runs the session; just say how to move on
                print("[Lodestar] " + aside.split(":", 1)[1].strip() + ".")
        return
    if cmd in HOOKS:
        first, marker = dedupe_marker(cmd, raw)
        if not first:
            replay(marker)   # returns only if the first copy died without an answer: answer ourselves
            run_hook(cmd, data, ctx)
            return
        if marker is not None:
            import io
            out, err, code = io.StringIO(), io.StringIO(), 0
            real = sys.stdout, sys.stderr
            sys.stdout, sys.stderr = out, err
            try:
                run_hook(cmd, data, ctx)
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
            finally:
                sys.stdout, sys.stderr = real
            try:
                tmp = marker.with_suffix(f".r{os.getpid()}")
                tmp.write_text(json.dumps({"out": out.getvalue(), "err": err.getvalue(), "code": code}))
                os.replace(tmp, marker)
            except OSError:
                pass
            sys.stdout.write(out.getvalue()); sys.stderr.write(err.getvalue())
            sys.exit(code)
    run_hook(cmd, data, ctx)


def run_hook(cmd, data, ctx):
    if not ctx.active:
        if cmd not in HOOKS:
            print("Intent mode is inactive here (not a git repository, or disabled).")
        return
    ctx.take_over_records()   # never raises
    handlers = {"session-start": hook_session_start, "prompt": hook_prompt, "pre-tool": hook_pre_tool,
                "post-tool": hook_post_tool, "stop": hook_stop, "subagent-start": hook_subagent_start,
                "notification": hook_notification}
    if cmd in handlers:
        try:
            ctx.upgrade_lock()
            handlers[cmd](ctx, data)
        except SystemExit:
            raise
        except Exception as e:   # a bug in the kit must never block your session
            sys.stderr.write(f"[Intent mode] internal error ignored: {e}\n")
        return
    if cmd == "check":
        cached = read_cache(ctx)
        if only_marked_done(ctx, None, cached):   # the closing's last check: it verifies nothing new
            progress_to_stderr("Reusing the last green check: marking the task done is the only change since.")
            metric_check(ctx, data, True, cached["report"], "reused", 0)
            print(cached["report"])
            sys.exit(0)
        progress_to_stderr("Running the checks (every verify command; this can take a few minutes)...")
        key, tree = check_key(ctx, None), ctx.tree()
        ok, report = check(ctx, progress_to_stderr)
        store_check(ctx, None, key, ok, report, tree)   # so the second /lodestar:close run needn't rerun it
        print(report)
        sys.exit(0 if ok else 1)
    if cmd == "status":
        print(f"Branch: {ctx.branch}\nFolder: {ctx.work}\nIntent: {state_summary(ctx)}")
        mod, why = kit_module("integrity")
        changed = mod.changed(ctx.work) if mod is not None else []
        if changed or why:
            print("Changed or deleted outside Lodestar: " + (", ".join(changed) or f"can't be told ({why})"))
        return
    if cmd == "lint":
        errors, warnings = lint(read_or_none(ctx.intent), read_or_none(ctx.criteria), ctx.root)
        for e in errors:
            print("✗ " + e)
        for w in warnings:
            print("• " + w)
        print("Intent quality: " + ("no finding." if not errors and not warnings else
                                    f"{len(errors)} error(s), {len(warnings)} warning(s)."))
        sys.exit(1 if errors else 0)
    if cmd == "approve":
        if not sys.stdin.isatty() or os.environ.get("CLAUDECODE"):
            sys.exit("REFUSED: manual approval must be done by a human, in a real terminal "
                     "(not from a Claude Code tool).")
        if cmd_approve(ctx):
            sys.exit(1)
        return
    if cmd == "restore":
        sys.exit(cmd_restore(ctx))
    if cmd == "insights":   # always exit 0: a digest with nothing in it says so
        print(insights_text(ctx))
        return
    if cmd == "mutants":
        sys.exit(cmd_mutants(ctx, sys.argv[2:]))
    if cmd == "close":
        if "--if-finished" in sys.argv:
            return cmd_close_if_finished(ctx, "--yes" in sys.argv)
        return cmd_close(ctx, "--yes" in sys.argv, force="--force" in sys.argv)
    sys.exit(f"Unknown command: {cmd}")


if __name__ == "__main__":
    main()
