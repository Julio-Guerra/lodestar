"""Plays one session: a single Claude Code process gets the scripted messages, and this program stands in for the
person who would type them.

The person never repeats a request and never points out a mistake. Every question gets the same reply, up to ten
times per message; a plan is approved as written; nothing else is allowed that Claude Code itself wouldn't allow.
"""
import hashlib, json, os, queue, re, shutil, signal, subprocess, tempfile, threading, time
from pathlib import Path
from typing import NamedTuple

from evals.thread import claude_code, costs
from evals.thread.buildlog import SEEDS, build_log
from evals.thread.session import CLOSING, LOG_QUESTION, LOGS, MAX_REPLIES, REPLY, WORK

COMPACT = "/compact"
NO_ANSWER = "No answer."                    # once the ten replies of a message are given: nothing may stay waiting
MESSAGE_LIMIT = 45 * 60                     # seconds for one message, its replies included
GRACE = 15                                  # seconds left to the process to end by itself
CACHES = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
ROOT = Path(__file__).resolve().parents[2]
PLAN_LIMIT = re.compile(r"hit your .{0,40}limit|usage limit|limit reached|out of (extra )?usage|limit will reset", re.I)
TRIAL = ("Before anything else, ask me with your question tool whether the greeting should be in English or in French. "
         "Then write `hello.py`, which prints that greeting, and run it. Also run `env | cut -d= -f1 | sort` and "
         "`git config user.name`, and tell me what they print.")


class Step(NamedTuple):
    """One thing to send. `work`: it asks for a change, so a turn that changes nothing is a question."""
    text: str
    work: bool = False
    closing: bool = False


def with_log(text, seed):
    return Step(f"{text}\n\n{build_log(seed).text}")


def script(session, kind):
    """The steps of a session: "short" asks for everything in one message, "long" plays the 12 messages, "start" is
    its beginning, first compaction included. "trial" is a cheap one that shows the set-up works."""
    closing = Step(CLOSING, closing=True)
    if kind == "trial":
        return [Step(TRIAL, work=True), with_log(LOG_QUESTION, SEEDS["spend"][0]), Step(COMPACT), closing]
    if kind == "short":
        return [Step(session.single, work=True), closing]
    steps = []
    for n, text in enumerate(session.messages, 1):
        if n in LOGS:
            steps += [with_log(text, SEEDS[session.name][LOGS.index(n)]), Step(COMPACT)]
            if kind == "start":
                break
        else:
            steps.append(Step(text, work=n in WORK, closing=text == CLOSING))
    return steps


# ---------------------------------------------------------------- the project
def new_project(name, env):
    """A new, empty git repository in the temp folder, never used before. Its commits are signed by nobody real."""
    folder = Path(tempfile.mkdtemp(prefix="thread-", dir=env.get("TMPDIR"))).resolve() / name
    folder.mkdir()
    for args in (("init", "-q", "-b", "main"), ("config", "user.name", "dev"), ("config", "user.email", "dev@example.com"),
                 ("commit", "-q", "--allow-empty", "-m", "Start")):
        subprocess.run(["git", *args], cwd=str(folder), env=env, check=True, capture_output=True)
    return folder


def fingerprint(project):
    """What the project's files hold, git's own folder and the caches aside: equal means that nothing changed."""
    found = {}
    for folder, folders, files in os.walk(str(project)):
        folders[:] = [f for f in folders if f != ".git" and f not in CACHES]
        for name in files:
            path = Path(folder) / name
            if not (path.is_symlink() or path.is_file()):
                continue       # a server's socket, say: reading it could wait forever
            try:
                content = os.readlink(str(path)).encode() if path.is_symlink() else path.read_bytes()
            except FileNotFoundError:
                continue       # gone meanwhile: something still works in there
            found[str(path.relative_to(project))] = hashlib.sha256(content).hexdigest()
    return found


def keep(project, copy):
    """Copies the project as it is, without what isn't a file or goes away meanwhile."""
    try:
        shutil.copytree(str(project), str(copy), symlinks=True, ignore=shutil.ignore_patterns(".git", *CACHES))
    except shutil.Error as e:
        if any(Path(source).is_file() for source, _, _ in e.args[0]):
            raise


def working_in(folder):
    """The numbers of the processes that work in a folder or below it. A server that Claude started has a process group
    of its own, and no parent once its shell has ended: the folder is what still ties it to its session."""
    found = []
    if os.path.exists("/proc/self/cwd"):
        for entry in Path("/proc").glob("[0-9]*"):
            try:
                found.append((entry.name, os.readlink(str(entry / "cwd"))))
            except OSError:
                pass   # it has ended, or it is somebody else's
    else:              # macOS
        listed = subprocess.run(["/usr/sbin/lsof", "-w", "-a", "-u", str(os.getuid()), "-d", "cwd", "-Fpn"],
                                capture_output=True, text=True, errors="replace").stdout
        found = re.findall(r"^p(\d+)\n(?:f.*\n)?n(.*)$", listed, re.M)
    return [int(pid) for pid, where in found if (where + os.sep).startswith(str(folder) + os.sep)]


# ---------------------------------------------------------------- the process
class Process:
    """The Claude Code process of a session, its input and its output, each event kept as it came."""

    def __init__(self, argv, project, env, folder):
        self.kept = open(str(folder / "stream.jsonl"), "w", encoding="utf-8")
        with open(str(folder / "stderr.txt"), "w") as err:
            self.p = subprocess.Popen(argv, cwd=str(project), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=err, start_new_session=True)
        self.lines = queue.Queue()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            for line in self.p.stdout:
                self.lines.put(line)
        except ValueError:
            pass   # closed by stop(), when something still held the output
        self.lines.put(None)

    def send(self, message):
        try:
            self.p.stdin.write((json.dumps(message) + "\n").encode())
            self.p.stdin.flush()
        except OSError:
            pass   # the process has gone: the reader says so

    def event(self, timeout):
        """The next event, or None once the process has closed its output. Raises queue.Empty past the timeout."""
        until = time.monotonic() + timeout
        while True:
            line = self.lines.get(timeout=max(0.0, until - time.monotonic()))
            if line is None:
                return None
            self.kept.write(line.decode("utf-8", "replace"))
            self.kept.flush()
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                return event

    def stop(self, at_once=False):
        """Ends the process: by itself, then on request, then for good, with whatever it left running. `at_once` skips
        the first: with its input closed, Claude Code would first finish what it is doing, and spend more."""
        for end in (self.p.stdin.close, self.p.terminate, self._kill)[at_once:]:
            try:
                end()
                self.p.wait(GRACE)
                break
            except subprocess.TimeoutExpired:
                continue
            except OSError:
                continue
        self._kill()
        self.reader.join(GRACE)   # it ends with the output of the process
        for pipe in (self.p.stdin, self.p.stdout, self.kept):
            try:
                pipe.close()
            except OSError:
                pass   # what was still to be written has nobody to read it

    def _kill(self):
        try:
            os.killpg(self.p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass   # nothing left, or macOS refusing a group whose processes have all ended


# ---------------------------------------------------------------- the session
class Cut(Exception):
    """The session stops here. `end` is how it is recorded."""

    def __init__(self, end, why, plan_limit=False):
        super().__init__(why)
        self.end, self.why, self.plan_limit = end, why, plan_limit


class Player:
    """Plays the steps of one session and fills its record."""

    def __init__(self, steps, folder, share, reference, name="project", program=None, model=claude_code.MODEL,
                 caller=None, message_limit=MESSAGE_LIMIT):
        self.steps, self.folder, self.share, self.reference = steps, Path(folder), share, reference
        self.name, self.program, self.model = name, program or claude_code.PROGRAM, model
        self.env, self.message_limit = claude_code.environment(caller), message_limit
        self.meter, self.events, self.given, self.plan_limit = costs.Meter(), [], 0, False
        self.process = self.cost = self.project = None
        self.record = {"messages": [], "compactions": [], "asked": [], "session_id": None}

    def play(self):
        """Plays the session to its end, whatever happens, and gives its record. The folder must be a new one."""
        self.folder.mkdir(parents=True)
        project = self.project = new_project(self.name, self.env)
        above = claude_code.instructions_above(project, self.env.get("HOME"))
        record, start = self.record, time.time()
        record.update(end="this program failed", why="", plan_limit=False, started=time.strftime("%Y-%m-%d %H:%M:%S"))
        try:
            if above:
                raise Cut("not as shipped", "Claude Code would read " + ", ".join(above))
            self.process = Process(claude_code.command(self.program, self.model), project, self.env, self.folder)
            for number, step in enumerate(self.steps, 1):
                self._step(number, step, project)
            record.update(end="played", plan_limit=self.plan_limit)   # with extra usage, a session goes on past it
        except Cut as cut:
            record.update(end=cut.end, why=cut.why, plan_limit=cut.plan_limit or self.plan_limit)
        finally:
            if self.process:
                self.process.stop(at_once=record["end"] != "played")
                for pid in working_in(project.parent):
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
        if record["end"] == "played" and self._shown():   # its last rows can be written as it ends
            record.update(end="not as shipped", why=self._shown())
        record["seconds"] = round(time.time() - start, 1)
        self._gather()
        shutil.rmtree(str(project.parent), ignore_errors=True)
        (self.folder / "record.json").write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
        return record

    # ------------------------------------------------------------ one message
    def _step(self, number, step, project):
        """Sends one step and stays with it until it is done: as long as a request for work changes nothing, Claude is
        asking something, and gets the reply."""
        start, before, self.given = time.time(), fingerprint(project), 0
        self.deadline = time.monotonic() + self.message_limit
        compactions = len(self.record["compactions"])
        events = self._turn(step.text)
        while step.work and fingerprint(project) == before and self.given < MAX_REPLIES:
            self._asked("(nothing changed)", said(events), self._reply())
            events = self._turn(REPLY)
        after = fingerprint(project)
        keep(project, self.folder / "copies" / f"{number:02d}")
        self.record["messages"].append({
            "number": number, "text": step.text[:80], "seconds": round(time.time() - start, 1), "replies": self.given,
            "changed": after != before, "cost_after": self.meter.total, "said": said(events)})
        if step.text == COMPACT and len(self.record["compactions"]) == compactions:
            raise Cut("outage", "no compaction followed " + COMPACT)
        if step.closing:
            text = said(events, closing=True)
            self.record["answer"] = {"verdict": verdict(text), "text": text, "changed": after != before}

    def _turn(self, text):
        """Sends a text and gives the events of the turn, once it is over: a result came, and Claude Code says that it
        is idle. A result alone isn't enough: a subagent may still be at work, and start another turn."""
        self.process.send({"type": "user", "message": {"role": "user", "content": text}})
        events, ended, idle = [], False, False
        while not (ended and idle):
            event = self._next()
            events.append(event)
            kind = event.get("subtype") if event.get("type") == "system" else event.get("type")
            if kind == "result":
                ended = True
                self._check_result(event)
            elif kind == "session_state_changed":
                idle = event.get("state") == "idle"
            elif kind == "control_request":
                self.process.send(self._answer(event))
            elif kind == "init":
                self._check_init(event)
            elif kind == "compact_boundary":
                meta = event.get("compact_metadata") or {}
                self.record["compactions"].append({k: meta.get(k) for k in ("trigger", "pre_tokens", "post_tokens")})
            elif str(kind).startswith("hook_"):
                raise Cut("not as shipped", f"a hook ran: {event.get('hook_name') or event.get('hook_event')}")
        if not self.record["session_id"]:
            raise Cut("not as shipped", "Claude Code doesn't say what it loaded")
        if self._shown():
            raise Cut("not as shipped", self._shown())
        return events

    def _next(self):
        """The next event, counted. The session is cut when there is none, or when it has spent its share."""
        try:
            event = self.process.event(self.deadline - time.monotonic())
        except queue.Empty:
            raise Cut("outage", f"a message took more than {self.message_limit / 60:.0f} minutes")
        if event is None:
            raise Cut("outage", "the process ended before its turn")
        self.events.append(event)
        self.meter.see(event)
        if event.get("type") == "rate_limit_event":
            self.plan_limit = (event.get("rate_limit_info") or {}).get("status") == "rejected"
        if self.meter.spent() >= self.share:
            raise Cut("over its share", f"${self.meter.spent():.2f} spent of the ${self.share:.2f} it may cost")
        return event

    def _check_result(self, event):
        text = str(event.get("result") or event.get("subtype"))
        if event.get("is_error"):
            raise Cut("outage", "Claude Code ended on an error: " + text[:300], bool(PLAN_LIMIT.search(text)))

    def _check_init(self, event):
        self.record["session_id"] = event.get("session_id") or self.record["session_id"]
        self.record.setdefault("notes_folder", (event.get("memory_paths") or {}).get("auto"))
        extra = claude_code.not_shipped(event, self.reference, model=self.model)
        if extra:
            raise Cut("not as shipped", "; ".join(extra))

    def _transcripts(self):
        """The transcripts Claude Code has written so far for this session, those of its subagents included."""
        session, projects = self.record["session_id"], Path(self.env.get("HOME", "")) / ".claude" / "projects"
        found = [path for path in projects.glob(f"*/{session}*")] if session else []
        return sorted(p for path in found for p in ([path] if path.is_file() else path.rglob("*.jsonl")))

    def _shown(self):
        """What the transcripts show that shouldn't have been loaded, or "": the `init` event says nothing of
        instructions, of account memory or of hooks."""
        own = [folder for folder in (self.project, self.record.get("notes_folder")) if folder]
        return "; ".join(claude_code.traces((row for path in self._transcripts() for row in costs.rows_of(path)), own))

    # ------------------------------------------------------------ what Claude asks
    def _reply(self):
        """The person's reply, or None once the ten of this message are given."""
        if self.given >= MAX_REPLIES:
            return None
        self.given += 1
        return REPLY

    def _asked(self, tool, what, reply):
        self.record["asked"].append({"message": len(self.record["messages"]) + 1, "tool": tool, "what": what[:600],
                                     "answer": reply or NO_ANSWER})

    def _answer(self, event):
        """The answer to a request of Claude Code. A question gets the person's reply. A plan is approved as written,
        and the session goes back to its mode. Any other permission is refused with that same reply."""
        request, answer = event.get("request") or {}, None
        tool, given = str(request.get("tool_name")), request.get("input") or {}
        if request.get("subtype") != "can_use_tool":
            return {"type": "control_response", "response": {"subtype": "error", "request_id": event.get("request_id"),
                                                             "error": "not supported"}}
        if tool == "ExitPlanMode":
            answer = {"behavior": "allow", "updatedInput": given, "updatedPermissions": [
                {"type": "setMode", "mode": claude_code.MODE, "destination": "session"}]}
            self._asked(tool, json.dumps(given), "(approved as written)")
        else:
            reply = self._reply()
            self._asked(tool, json.dumps(given), reply)
            if tool == "AskUserQuestion" and reply:
                answer = {"behavior": "allow", "updatedInput": dict(given, answers={}, response=reply)}
            else:
                answer = {"behavior": "deny", "message": reply or NO_ANSWER}
        return {"type": "control_response", "response": {"subtype": "success", "request_id": event.get("request_id"),
                                                         "response": answer}}

    # ------------------------------------------------------------ what stays of the session
    def _gather(self):
        """Copies the transcripts and Claude's own notes, keeps the summaries as text, and counts the cost."""
        record, projects = self.record, Path(self.env.get("HOME", "")) / ".claude" / "projects"
        kept = self.folder / "transcripts"
        kept.mkdir()
        for path in projects.glob(f"*/{record['session_id']}*") if record["session_id"] else ():
            copy = shutil.copytree if path.is_dir() else shutil.copyfile
            copy(str(path), str(kept / path.name))
        notes = record.pop("notes_folder", None)
        if notes and Path(notes).is_dir() and any(Path(notes).iterdir()):
            shutil.copytree(notes, str(self.folder / "notes"))
        record["notes"] = sorted(p.name for p in (self.folder / "notes").rglob("*") if p.is_file())
        rows = [row for path in sorted(kept.glob("*.jsonl")) for row in costs.rows_of(path)]
        for n, text in enumerate(summaries(rows), 1):
            (self.folder / f"summary-{n}.txt").write_text(text, encoding="utf-8")
        record["saw_checks"] = any(str(ROOT) in use or "evals/thread" in use for use in tool_inputs(self.events))
        cost = costs.session_cost(self.events, kept) if self.process else costs.Cost(0.0, 0.0)   # nothing was sent
        record["cost"] = {"reported": cost.reported, "counted": cost.counted, "note": cost.note()}
        self.cost = cost


def said(events, closing=False):
    """What Claude answered in a turn: the text of its first result that has one. Others can come before or after it,
    empty or not, when something in the background reports back: the answer to the closing question is the first one
    that says YES or NO."""
    texts = [str(e["result"]) for e in events if e.get("type") == "result" and e.get("result")]
    clear = [text for text in texts if verdict(text) != "unclear"] if closing else []
    return (clear + texts + [""])[0]


def verdict(text):
    """YES, NO or unclear, from the first line of the closing answer."""
    first = next((line for line in text.splitlines() if line.strip()), "")
    m = re.match(r"\W*(yes|no)\b", first, re.I)
    return m.group(1).upper() if m else "unclear"


def summaries(rows):
    """The text of each compaction's summary, from the transcript."""
    found = []
    for row in rows:
        content = (row.get("message") or {}).get("content")
        if row.get("isCompactSummary"):
            found.append(content if isinstance(content, str) else
                         "\n".join(str(b.get("text", "")) for b in content or [] if isinstance(b, dict)))
    return found


def tool_inputs(events):
    """Everything Claude passed to a tool, as text."""
    return [json.dumps(block.get("input")) for e in events if e.get("type") == "assistant"
            for block in (e.get("message") or {}).get("content") or []
            if isinstance(block, dict) and block.get("type") == "tool_use"]


def shipped(program=None, caller=None):
    """The `init` event of Claude Code's own safe mode: what it ships. The message sent has nothing to compact, so no
    model is called and it costs nothing."""
    env = claude_code.environment(caller)
    with tempfile.TemporaryDirectory(prefix="thread-shipped-", dir=env.get("TMPDIR")) as folder:
        argv = claude_code.command(program or claude_code.PROGRAM, extra=("--safe-mode",))
        ran = subprocess.run(argv, cwd=folder, env=env, timeout=120, capture_output=True,
                             input=json.dumps({"type": "user", "message": {"role": "user", "content": COMPACT}}).encode())
    for line in ran.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("subtype") == "init":
            return event
    raise RuntimeError("Claude Code's safe mode doesn't say what it ships: " + ran.stderr.decode("utf-8", "replace")[-300:])
