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
  review     reviewer (promises | tests; `model` in tasks from before the two reviewers), file (the test file),
             verdict (ACCEPT | REJECT | null), behaviours ({id: covered | not covered}), mutants_judged
             ({"missing test": n, "equivalent": n}), round (how many times this reviewer has reviewed this file, this one included), open_points (open in its list after this review),
             notes (the remarks that block nothing), fingerprint (the test file's fingerprint the review was
             sealed for: two reviews with the same one saw the same version)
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


# ---------------------------------------------------------------- insights: the digest the human pastes back
MARK = "--- insights json ---"
NOTES = "insights-notes.md"
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
TMP_PATH = re.compile(r"(?:/private)?/var/folders/[^/\"\s]+/[^/\"\s]+/[^/\"\s]+/")   # as evals/run.py
HOME_PATH = re.compile(r"/(?:Users|home)/[^/\"\s]+")   # anyone's home, not only this user's


def scrub(s, root):
    """`s` with the repository root replaced by `.`, home folders by `~`, macOS per-user temp folders by
    `$TMPDIR/` and email addresses by `<email>`: the digest is meant to be pasted where others read it. Same
    rules as evals/run.py's scrub(), plus the root and emails."""
    def variants(p):
        out = set()
        for q in (str(p), str(Path(p).resolve())):
            if len(q) > 1:
                out.update((q, json.dumps(q)[1:-1]))
        return sorted(out, key=len, reverse=True)   # longest first: /private/var/... before /var/...
    for v in variants(root):
        s = s.replace(v, ".")
    for v in variants(Path.home()):
        s = s.replace(v, "~")
    s = TMP_PATH.sub("$TMPDIR/", s)
    s = HOME_PATH.sub("~", s)
    return EMAIL.sub("<email>", s)


def read_events(work):
    """(events, skipped, readable): the parsed lines of .metrics.jsonl, in order. A line that isn't a JSON object
    with a string `event` is skipped and counted (blank lines aren't counted). A missing file is readable and
    empty; one that can't be opened gives readable=False."""
    events, skipped = [], 0
    path = Path(work) / FILE
    if not path.exists():
        return events, 0, True
    try:
        raw = path.read_bytes()
    except OSError:
        return events, 0, False
    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            e = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            e = None
        if isinstance(e, dict) and isinstance(e.get("event"), str):
            events.append(e)
        else:
            skipped += 1
    return events, skipped, True


def _seconds(t):
    """Seconds since the epoch of a recorded `t` (2026-12-20T10:00:00.123Z), or None."""
    import calendar
    try:
        base, _, frac = t.rstrip("Z").partition(".")
        return calendar.timegm(time.strptime(base, "%Y-%m-%dT%H:%M:%S")) + (float("0." + frac) if frac else 0.0)
    except (AttributeError, ValueError):
        return None


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _same_version(ra, rb, pos):
    """The two models' latest reviews of the same version of a file (the latest fingerprint both reviewed), as a
    pair of events (`pos`: each event's place in recorded order, by id). False when both carry fingerprints but
    never the same one; None when any event lacks one."""
    fa, fb = [e.get("fingerprint") for e in ra], [e.get("fingerprint") for e in rb]
    if not all(isinstance(f, str) and f for f in fa + fb):
        return None
    common = set(fa) & set(fb)
    if not common:
        return False
    # the version reviewed last: the one whose later review (of either model) comes last in recorded order
    last = {f: max(pos[id(e)] for e in ra + rb if e.get("fingerprint") == f) for f in common}
    fp = max(common, key=lambda f: last[f])
    return ([e for e in ra if e.get("fingerprint") == fp][-1], [e for e in rb if e.get("fingerprint") == fp][-1])


def flow_stats(events):
    """The measures of one flow's events (in recorded order). Review rounds and agreement are counted from the
    review events themselves: a reviewer's n-th review of a file is its round n. Two reviewers agree on a file when
    their latest verdicts on the same version of it (the review event's fingerprint) match; for events recorded
    without a fingerprint, when their verdicts match at the latest round both reached."""
    def of(name):
        return [e for e in events if e.get("event") == name]
    stops = of("stop")
    checks = of("check")
    reviews = {}   # file -> model -> [review events]
    verdicts = {}
    for e in of("review"):
        model, file = str(e.get("reviewer") or e.get("model")), str(e.get("file"))
        reviews.setdefault(file, {}).setdefault(model, []).append(e)
        v = e.get("verdict") if isinstance(e.get("verdict"), str) else "none"
        verdicts.setdefault(model, {})
        verdicts[model][v] = verdicts[model].get(v, 0) + 1
    rounds = [max(len(r) for r in models.values()) for models in reviews.values()]
    agreement = {}
    pos = {id(e): n for n, e in enumerate(events)}
    for models in reviews.values():
        names = sorted(models)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                both = _same_version(models[a], models[b], pos)
                if both is False:
                    continue   # the two never reviewed the same version of the file: nothing to compare
                if both is None:   # events without a fingerprint (recorded before it existed): by rounds
                    common = min(len(models[a]), len(models[b]))
                    both = (models[a][common - 1], models[b][common - 1])
                va, vb = both[0].get("verdict"), both[1].get("verdict")
                pair = agreement.setdefault(f"{a}/{b}", {"files": 0, "agreed": 0, "share": None})
                pair["files"] += 1
                pair["agreed"] += int(va is not None and va == vb)
    for pair in agreement.values():
        pair["share"] = round(pair["agreed"] / pair["files"], 3)
    judged = {"missing test": 0, "equivalent": 0}
    for models in reviews.values():
        for rs in models.values():   # the latest review of each model: earlier rounds were superseded
            j = rs[-1].get("mutants_judged")
            if isinstance(j, dict):
                for k in judged:
                    judged[k] += j.get(k) if _number(j.get(k)) else 0
    mutants = of("mutants")
    agents = of("agent")
    green, start = None, None
    for e in events:
        if e.get("event") == "approval" and start is None:
            start = _seconds(e.get("t"))
        elif e.get("event") == "check" and e.get("ok") is True and start is not None:
            end = _seconds(e.get("t"))
            if end is not None:
                green = round(end - start, 3)
            break
    if green is not None and green == int(green):
        green = int(green)

    def total(rows, key):
        return sum(r[key] for r in rows if _number(r.get(key)))
    return {
        "approvals": len(of("approval")),
        "restarts": sum(1 for s in stops if s.get("outcome") == "held"),
        "hand_backs": sum(1 for s in stops if s.get("outcome") == "handed_back"),
        "checks": {"run": sum(1 for c in checks if c.get("how") != "reused"),
                   "reused": sum(1 for c in checks if c.get("how") == "reused"),
                   "green": sum(1 for c in checks if c.get("ok") is True)},
        "review_rounds": {"files": len(rounds), "max": max(rounds) if rounds else 0,
                          "mean": round(sum(rounds) / len(rounds), 3) if rounds else None},
        "verdicts": verdicts,
        "agreement": agreement,
        "mutants": {"runs": len(mutants), "total": total(mutants, "total"), "survived": total(mutants, "survived"),
                    "judged_missing_test": judged["missing test"], "judged_equivalent": judged["equivalent"]},
        "mapping_questions": total(of("mapping"), "questions"),
        "evaluator": {"PASS": sum(1 for e in of("evaluator") if e.get("verdict") == "PASS"),
                      "FAIL": sum(1 for e in of("evaluator") if e.get("verdict") == "FAIL")},
        "agents": {"runs": len(agents), "tokens": total(agents, "tokens"), "duration_ms": total(agents, "duration_ms")},
        "time_to_green_s": green,
    }


def _scrubbed(value, root):
    """`value` (JSON data) with every string, keys included, scrubbed."""
    if isinstance(value, str):
        return scrub(value, root)
    if isinstance(value, dict):
        return {scrub(str(k), root): _scrubbed(v, root) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrubbed(v, root) for v in value]
    return value


def _flow_lines(name, s):
    """A few readable lines for one flow."""
    def pct(p):
        return f"{p['agreed']}/{p['files']} files ({round(p['share'] * 100)}%)"
    green = "never green yet" if s["time_to_green_s"] is None else \
        f"first green check {s['time_to_green_s']} s after the first approval"
    lines = [f"Flow {name}:",
             f"  approvals {s['approvals']}, Stop restarts {s['restarts']}, hand-backs {s['hand_backs']}",
             f"  checks: {s['checks']['run']} run, {s['checks']['reused']} reused, {s['checks']['green']} green; {green}"]
    rr = s["review_rounds"]
    if rr["files"]:
        lines.append(f"  review rounds per file: max {rr['max']}, mean {rr['mean']} ({rr['files']} files)")
        lines.append("  verdicts: " + "; ".join(
            f"{m} " + ", ".join(f"{n} {v}" for v, n in sorted(c.items())) for m, c in sorted(s["verdicts"].items())))
    if s["agreement"]:
        lines.append("  agreement: " + "; ".join(f"{k} {pct(p)}" for k, p in sorted(s["agreement"].items())))
    m = s["mutants"]
    if m["runs"] or m["judged_missing_test"] or m["judged_equivalent"]:
        lines.append(f"  mutants: {m['total']} run, {m['survived']} survived; judged {m['judged_missing_test']} "
                     f"missing test, {m['judged_equivalent']} equivalent")
    lines.append(f"  mapping questions {s['mapping_questions']}; evaluator {s['evaluator']['PASS']} PASS, "
                 f"{s['evaluator']['FAIL']} FAIL")
    a = s["agents"]
    lines.append(f"  agents: {a['runs']} runs, {a['tokens']} tokens, {round(a['duration_ms'] / 1000, 1)} s")
    return lines


def digest(work, root):
    """(text, data, skipped): the task's insights. `data` holds the measures per flow (each event's `flow`), the
    number of events read and of bad lines skipped, and insights-notes.md as `notes`. `text` is a short readable
    digest, the marker line, then `data` as JSON. Everything is scrubbed: repository-relative paths only, no home
    path, no email. Never raises on a bad metrics file: what can't be read is said, not guessed."""
    events, skipped, readable = read_events(work)
    by_flow = {}
    for e in events:
        by_flow.setdefault(str(e.get("flow")), []).append(e)
    notes, notes_state = None, "absent"
    path = Path(work) / NOTES
    if path.exists():
        try:
            notes, notes_state = path.read_text(errors="replace"), "read"
        except OSError:
            notes_state = "unreadable"
    data = _scrubbed({"events": len(events), "skipped": skipped, "readable": readable,
                      "flows": {f: flow_stats(es) for f, es in sorted(by_flow.items())}, "notes": notes}, root)
    lines = ["[Lodestar] Insights for this task (local metrics, never sent anywhere)."]
    if not readable:
        lines.append(f"The metrics file ({FILE}) can't be read: no measure below.")
    elif not events:
        lines.append("No metrics recorded yet for this task.")
    else:
        lines.append(f"Events: {len(events)}.")
    if skipped:
        lines.append(f"{skipped} bad line(s) skipped in {FILE}.")
    for name, stats in data["flows"].items():
        lines += _flow_lines(name, stats)
    if notes_state == "read":
        lines += ["", f"## Notes from {NOTES}", data["notes"].rstrip("\n")]
    elif notes_state == "unreadable":
        lines += ["", f"{NOTES} can't be read."]
    text = "\n".join(lines) + "\n" + MARK + "\n" + json.dumps(data, indent=2, ensure_ascii=False)
    return scrub(text, root), data, skipped
