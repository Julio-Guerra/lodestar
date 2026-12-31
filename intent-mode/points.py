"""The test reviewers' lists of points, one per reviewer and test file: what makes repeat reviews converge.

Lodestar builds a list from the reviews it seals (behaviours.seal_review), so the main session can't drop a point. The
list file keeps every round as it was read, and the points' statuses are worked out from the rounds (`fold`): a
reviewer that saves twice in one run replaces its own round only, never an earlier one.
Standard library only, Python 3.9.
"""
import json, re, time
from pathlib import Path

LISTS_DIR = ".points"
NOTES_NAME = "review-notes.md"
NOTES_HEAD = ("# Review notes\n\nWhat the test reviewers noticed and that blocks nothing. No answer is needed: read it "
              "or ignore it.\n\n")
LETTERS = {"promises": "P", "tests": "T"}   # reviewer -> the letter of its points' ids
LIMIT = 4   # versions reviewed without acceptance, after which `check` says to ask the human
CHANGED = "changed while its reviewer worked"   # in a round or a seal, in the place of a fingerprint: it matches none
OPEN, CLOSED, NOTE = "open", "closed", "note"

HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t#]*$")
SECTIONS = ("points", "blocking", "notes", "findings", "mutants")   # what a review is made of, under its verdict
TOP_ITEM = re.compile(r"^(?:[-*+]|\d+[.)])[ \t]+(.*)$")
MARK = re.compile(r"^\W*([PT][1-9]\d*)\W+(?:still\s+|re-?)?(closed|open(?:ed)?|not\s+closed)\b[\s:,.)*_—–-]*(.*)$", re.I | re.S)
UNCOVERED = re.compile(r"^[-*]\s+\**(B\d+)\**\s*:\s*\**not covered\b.*$", re.I)
# An item that says there is none, and no more: "Nothing checks the sum" is a point.
NOTHING = re.compile(r"^\W*(?:none|nothing|n/a)(?:\s+(?:to\s+(?:say|report|add)|new|found|blocking|else|further))?\W*"
                     r"(?:\((?:no|none|nothing)\b[^)]*\)\W*)?$", re.I)


# ---------------------------------------------------------------- reading a review
def _items(lines):
    """The items of one section: each top-level list item with its continuation lines, each paragraph of text outside a
    list, or each sub-heading with everything under it. A line inside a ``` fence never starts an item. `None.` is no
    item."""
    out, fenced, inside = [], False, False   # inside: a line of plain text goes on with the last item
    headed = False   # under a sub-heading: everything belongs to its item
    for line in lines:
        fence = line.lstrip().startswith("```")
        head = None if fenced or fence else HEADING.match(line)
        m = None if fenced or fence or headed else TOP_ITEM.match(line)
        if head:
            out.append([head.group(2)])
            headed = True
        elif headed:
            out[-1].append(line)
        elif m:
            out.append([m.group(1)])
            inside = True
        elif line.strip():
            if not (out and (inside or fenced or line[:1] in " \t")):
                out.append([])
            out[-1].append(line)
            inside = True
        elif not fenced:
            inside = False   # a blank line: only an indented line still belongs to the item
        fenced = fenced != fence
    texts = [" ".join(" ".join(i).split()) for i in out]
    return [t for t in texts if t and not NOTHING.match(t)]


def _sections(text):
    """{kind: its lines} of a review: "" (above the first heading), then SECTIONS. A heading inside a ``` fence is quoted
    text; one deeper than the section it stands in belongs to that section, unless it is exactly a section's name."""
    out, kind, fenced, level = {"": []}, "", False, 0
    for line in text.splitlines()[1:]:
        if line.lstrip().startswith("```"):
            fenced = not fenced
        m = None if fenced else HEADING.match(line)
        title = m.group(2).strip(" *_:").lower() if m else ""
        inner = m and kind in SECTIONS and len(m.group(1)) > level and title not in SECTIONS
        if m and not inner:
            kind = next((k for k in SECTIONS if title.startswith(k)), "points" if "point" in title else title)
            level = len(m.group(1))
            out.setdefault(kind, [])
        else:
            out[kind].append(line)
    return out


def parse_review(text, verdict):
    """What a review says of the points: {"blocking": [text], "marks": {id: [open | closed, reason]}, "notes": [text],
    "findings": [text], "uncovered": [text], "verdict"}. A point marked both open and closed is open."""
    parts = _sections(text)
    marks = {}
    for item in _items(parts.get("points", [])):
        m = MARK.match(item)
        if m:
            pid, status = m.group(1).upper(), CLOSED if m.group(2).lower() == "closed" else OPEN
            if marks.get(pid, [CLOSED])[0] == CLOSED:
                marks[pid] = [status, m.group(3).strip()]
    uncovered = [" ".join(line.split())[2:] for line in parts[""] if UNCOVERED.match(line.strip())]
    return {"verdict": verdict, "blocking": _items(parts.get("blocking", [])), "marks": marks,
            "notes": _items(parts.get("notes", [])), "findings": _items(parts.get("findings", [])),
            "uncovered": uncovered}


# ---------------------------------------------------------------- the list and its rounds
def list_name(reviewer, key):
    """The list's name in the working folder."""
    return f"{LISTS_DIR}/{reviewer}/{key}.json"


def version_name(reviewer, key):
    """The name of the copy of the test file as this reviewer last judged it."""
    return f"{LISTS_DIR}/{reviewer}/{key}.last"


def fold(rounds):
    """{id: {"id", "status", "text", "reason"}} after these rounds, in the order the points were raised. Only a review
    that counted when it was saved closes a point; any rejection opens one again. An ACCEPT leaves nothing open: what it
    carries or leaves open becomes a note."""
    points = {}
    for r in rounds:
        if "lost" in r:
            continue
        accept = r["verdict"] == "ACCEPT"
        for pid, (status, reason) in r["marks"].items():
            if pid in points and (r["counts"] if status == CLOSED else not accept):
                points[pid].update(status=status, reason=reason)
        for p in r["points"]:
            old = points.get(p["id"], {"id": p["id"], "text": p["text"], "reason": ""})
            if accept and not r["counts"] and old.get("status") == OPEN:
                continue   # an ACCEPT of an outdated version closes nothing, not even what it repeats
            points[p["id"]] = dict(old, status=NOTE if accept else OPEN)
        if accept and r["counts"]:
            for p in points.values():
                if p["status"] == OPEN:
                    p.update(status=NOTE, reason="left open by an ACCEPT")
    return points


def read_list(work, integrity, reviewer, key, sealed):
    """(rounds, next id number, None), or (None, 1, why) for a list that was changed or deleted outside Lodestar, or
    can't be read. `sealed`: this reviewer has a sealed review of the file, so a list must exist."""
    name = list_name(reviewer, key)
    path, state = Path(work) / name, integrity.state(work, name)
    if state == integrity.UNRECORDED and not path.exists() and not path.is_symlink():
        return (None, 1, "is missing") if sealed else ([], 1, None)
    if state == integrity.MISSING:
        return None, 1, "was deleted outside Lodestar"
    if state != integrity.SAME:
        return None, 1, "was changed outside Lodestar or can't be read"
    try:
        data = json.loads(path.read_text())
        rounds, following = data["rounds"], data["next"]
        fold(rounds)
        ok = isinstance(following, int) and all(isinstance(r["at"], int) for r in rounds)
        ok = ok and all("lost" in r or isinstance(r["file"], str) for r in rounds)
    except Exception:   # whatever its shape: a list that can't be used is said to be so, never taken for an empty one
        ok = False
    return (rounds, following, None) if ok else (None, 1, "can't be read")


def new_round(before, following, review, judged, counts, run, reviewer, decided, where):
    """(rounds, next id number) once this review is added to the rounds `before`. `judged`: the fingerprints it was
    about; `run`: the reviewer's run it was saved in (None: not known, so it replaces nothing); `decided`: the ids the
    human's decisions name, never given to a new point; `where`: the review's path."""
    replaced = next((r for r in before if run and r.get("run") == run), None)
    rounds = [r for r in before if r is not replaced]
    points, letter = fold(rounds), LETTERS[reviewer]
    known = {p["text"]: p["id"] for p in points.values()}
    mine = {p["id"]: p["text"] for p in replaced["points"]} if replaced else {}
    known.update({t: i for i, t in mine.items()})
    marks = review["marks"]
    texts, notes = list(review["blocking"]), list(review["notes"])
    # A point of this run's earlier save, named again by its id only.
    texts += [t for i, t in mine.items() if marks.get(i, [None])[0] == OPEN and t not in texts]
    found = review["findings"] + review["uncovered"]
    # A rejection stands on its new points, on a point it says is open or, when it gave statuses and says nothing else,
    # on a point it left open without a word. One that says none of this mustn't pass for an accepted one later.
    left = [i for i, p in points.items() if p["status"] == OPEN and i not in marks and i not in decided]
    named = texts or any(i in points and s == OPEN for i, (s, _) in marks.items()) or (marks and left and not found)
    if review["verdict"] == "REJECT" and not named:
        texts = found or [
            f"The review rejects the file without a point that can be read: see {where}"]
    else:
        notes += review["findings"] + (review["uncovered"] if review["verdict"] == "ACCEPT" else [])
    following = max([following] + [int(i[1:]) + 1 for i in decided if i[0] == letter])
    raised = []
    for text in dict.fromkeys(texts):
        if text not in known:
            known[text] = f"{letter}{following}"
            following += 1
        raised.append({"id": known[text], "text": text})
    at = max([time.time_ns()] + [r["at"] + 1 for r in before])
    return rounds + [dict(judged, at=at, run=run, verdict=review["verdict"], counts=counts, points=raised, marks=marks,
                          notes=notes)], following


def list_text(rel, reviewer, rounds, following):
    """The list file: the points first, as the reviewer reads them, then the rounds they come from."""
    return json.dumps({"file": rel, "reviewer": f"test-reviewer-{reviewer}", "points": list(fold(rounds).values()),
                       "next": following, "rounds": rounds}, indent=1, ensure_ascii=False) + "\n"


def round_notes(rounds):
    """The notes of the last round: its own, and what its ACCEPT turned into notes."""
    last = rounds[-1]
    before, after = fold(rounds[:-1]), fold(rounds)
    turned = [f"{p['id']}, not blocking: {p['text']}" for i, p in after.items()
              if p["status"] == NOTE and before.get(i, {}).get("status") != NOTE]
    return last["notes"] + turned


# ---------------------------------------------------------------- the human's decisions and the limit
def open_ids(rounds):
    """The ids of the open points, the ones the human accepted included."""
    return [i for i, p in fold(rounds).items() if p["status"] == OPEN]


def settled(rounds, accepted):
    """Does a REJECT that ends these rounds stand only on points the human accepted? Never when it names no point."""
    still = open_ids(rounds)
    return bool(still) and set(still) <= set(accepted)


def versions(lists, accepted):
    """How many versions were reviewed since the file was last accepted. `lists`: {reviewer: rounds}. A version that
    changed while it was read doesn't count; a second rejection in a row of exactly the same thing, by the same
    reviewer in another run, counts as one more; a lost list counts for the limit it hid."""
    count, seen, last = 0, set(), {}
    events = sorted(((r["at"], name, n) for name, rounds in lists.items() for n, r in enumerate(rounds)))
    for _, name, n in events:
        r = lists[name][n]
        if "lost" in r:
            count += r["lost"]
            continue
        before, last[name] = last.get(name), (r, n)
        if r["file"] != CHANGED:
            if r["file"] not in seen:
                seen.add(r["file"])
                count += 1
            elif before and _again(before[0], r):
                count += 1
        if len(last) == len(LETTERS) and _both_accept(lists, last, accepted):
            count, seen = 0, {r["file"]}
    return count


def _same(a, b):
    """Were these two rounds about exactly the same thing, known for sure?"""
    return a["counts"] and b["counts"] and all(a[k] == b[k] for k in ("file", "req", "mutants"))


def _again(a, b):
    """Did the same reviewer, in another run, reject again exactly what it had rejected?"""
    return bool(a["verdict"] == b["verdict"] == "REJECT" and a["run"] and b["run"] and _same(a, b))


def _both_accept(lists, last, accepted):
    """Did these last rounds of the two reviewers accept the file together?"""
    (one, _), (two, _) = last.values()
    return _same(one, two) and all(r["verdict"] == "ACCEPT" or (
        r["verdict"] == "REJECT" and settled(lists[name][:n + 1], accepted)) for name, (r, n) in last.items())


# ---------------------------------------------------------------- the notes file
def add_notes(work, rel, reviewer, notes):
    """Adds these notes to review-notes.md, less the ones already there. Raises OSError."""
    path = Path(work) / NOTES_NAME
    text = path.read_text(errors="replace") if path.exists() else NOTES_HEAD
    there = set(text.splitlines())
    lines = [line for line in dict.fromkeys(f"- {rel} ({reviewer}): {n}" for n in notes) if line not in there]
    if lines:
        path.write_text(text + ("" if text.endswith("\n") else "\n") + "\n".join(lines) + "\n")


def count_notes(work):
    """How many notes review-notes.md holds; None when it is there and can't be read."""
    path = Path(work) / NOTES_NAME
    try:
        return sum(1 for line in path.read_text(errors="replace").splitlines() if line.startswith("- "))
    except FileNotFoundError:
        return 0
    except OSError:
        return None
