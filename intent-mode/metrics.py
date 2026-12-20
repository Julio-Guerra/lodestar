"""Lodestar's local metrics: one JSON line per event, appended to the working folder's kit-only .metrics.jsonl.

They exist so later decisions about the method (which flow, which reviewers) rest on real use. Nothing is ever
sent anywhere: the file stays in .claude/work/<branch>/ and is deleted with it. Recording never blocks or slows a
session: record() never raises, never creates the working folder, and costs one open and one write.

Every line carries:
  t        UTC time, ISO 8601 (2026-12-20T10:00:00.123Z)
  event    one of the names below
  flow     "behaviours", "criteria", "conflict" or "none"
  session  the hook's session as intent.py's session_key (a hash, never the raw id); null for a command
plus the event's fields (paths are always repository-relative):
  approval   file (the approved file), requirements_changed (bool: the verdict was dropped), size (S, M, L or null)
  stop       outcome (allowed | held | handed_back), reason, restart (the count without progress), total (the
             count since the human's last message); restart and total only when held or handed back
  check      ok (bool), failing (number of ✗ lines), how (ran | reused), seconds (float)
  review     model, file (the test file), verdict (ACCEPT | REJECT | null), behaviours ({id: covered | not
             covered}), mutants_judged ({"missing test": n, "equivalent": n}), round (how many times this model
             has reviewed this file, this one included)
  mapping    behaviours (how many draft behaviours example-mapper read), questions (item lines in mapping.md,
             each one a point put to the human), ambiguities, edge_cases (items of those kinds)
  mutants    file (the test file), total, killed (timeouts included), survived, timeout, baseline (ok | broken)
  evaluator  verdict (PASS | FAIL, from eval.md's first line)
  agent      agent (the subagent type), and only when Claude Code reports them in the tool response:
             tokens (totalTokens), duration_ms (totalDurationMs), input_tokens and output_tokens (usage)
"""
import json, os, re, time
from pathlib import Path

FILE = ".metrics.jsonl"
LOG = ".hooks.log"   # intent.py's log: where a failed recording is noted
COVERAGE_LINE = re.compile(r"^[-*]\s+(B\d+):\s*(not covered|covered)\b", re.I)
MUTANT_LINE = re.compile(r"^[-*]\s+\S+:\s*(missing test|equivalent)\b", re.I)
MAPPING_LINE = re.compile(r"^[-*]\s+\[[^\]]*\]\s*(ambiguity|edge case|question)\b", re.I)


def now():
    """UTC, ISO 8601 with milliseconds."""
    t = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z"


def record(work, event, **fields):
    """Appends one event to <work>/.metrics.jsonl; never raises. Nothing happens without a working folder (it is
    never created here). A failure (an unwritable file, a value JSON can't hold) is noted in the folder's hooks
    log, best effort, and the caller goes on. The line goes out in a single os.write on an O_APPEND descriptor, so
    two sessions recording at once never mix their lines. O_NOFOLLOW: a symlink planted in the folder can't send
    the write anywhere else."""
    try:
        if work is None or not Path(work).is_dir():
            return
        line = (json.dumps(dict({"t": now(), "event": event}, **fields), ensure_ascii=False) + "\n").encode()
        _append(Path(work) / FILE, line)
    except Exception as e:
        try:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            _append(Path(work) / LOG, f"{stamp} metrics not recorded ({event}): {type(e).__name__}\n".encode())
        except Exception:
            pass


def _append(path, data):
    """One os.write of `data` at the end of `path` (created if missing, never through a symlink)."""
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def count(work, event, match=None):
    """How many recorded events called `event` have the field values in `match`. Unreadable file or bad lines:
    skipped."""
    n, match = 0, match or {}
    try:
        with (Path(work) / FILE).open(errors="replace") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict) and e.get("event") == event and all(e.get(k) == v for k, v in match.items()):
                    n += 1
    except OSError:
        pass
    return n


def review_fields(text):
    """(verdict, {id: covered | not covered}, {"missing test": n, "equivalent": n}) read from a review file in the
    reviewer prompt's format. Lines that don't match are ignored: the metric reports what the review says."""
    lines = text.splitlines()
    first = lines[0].strip() if lines else ""
    verdict = first.split(":", 1)[1].strip() if first.startswith("VERDICT:") else None
    behaviours, judged, section = {}, {"missing test": 0, "equivalent": 0}, ""
    for line in lines[1:]:
        s = line.strip()
        if s.startswith("## "):
            section = s[3:].strip().lower()
            continue
        if section == "mutants":
            m = MUTANT_LINE.match(s)
            if m:
                judged[m.group(1).lower()] += 1
        elif not section:
            m = COVERAGE_LINE.match(s)
            if m:
                behaviours[m.group(1)] = m.group(2).lower()
    return verdict, behaviours, judged


def mapping_fields(text):
    """{questions, ambiguities, edge_cases} counted from mapping.md's item lines."""
    kinds = [m.group(1).lower() for m in (MAPPING_LINE.match(l.strip()) for l in text.splitlines()) if m]
    return {"questions": len(kinds), "ambiguities": kinds.count("ambiguity"), "edge_cases": kinds.count("edge case")}


def mutants_fields(report):
    """{total, killed, survived, timeout, baseline} from a mutation report (killed counts timeouts, as the report
    does)."""
    results = [m.get("result") for m in report.get("mutants", []) if isinstance(m, dict)]
    return {"total": len(results), "killed": sum(1 for r in results if r != "survived"),
            "survived": results.count("survived"), "timeout": results.count("timeout"),
            "baseline": report.get("baseline")}


def agent_fields(response):
    """Tokens and duration from an Agent/Task tool response, only those present and numeric: nothing invented."""
    out = {}
    if not isinstance(response, dict):
        return out

    def number(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    for key, name in (("totalTokens", "tokens"), ("totalDurationMs", "duration_ms")):
        if number(response.get(key)):
            out[name] = response[key]
    usage = response.get("usage")
    if isinstance(usage, dict):
        for key in ("input_tokens", "output_tokens"):
            if number(usage.get(key)):
                out[key] = usage[key]
    return out
