"""One sentence per line in INTENT.md, so the diff the human approves shows only the sentences that changed.

Imported lazily by intent.py: a missing or broken copy means the text is not formatted, never a blocked session.
The hook doesn't rewrite Claude's call (in auto mode Claude Code refuses a rewritten call on a file under .claude/):
it refuses the call once with the formatted text, and Claude resends it. When unsure, a text is left as it is.
Standard library only, Python 3.9.
"""
import hashlib, json, os, re, tempfile, time
from pathlib import Path

FOLDER = "lodestar-format"   # in the system temp folder: one marker per session and working folder
MAX_AGE = 86400              # seconds: older markers are removed
LOCKED = ("behaviours", "checks")   # sections read item by item from each item's first line: never touched

FENCE = re.compile(r"^(`{3,}|~{3,})")
HEADING = re.compile(r"^#{1,6}(?:[ \t]|$)")
SECTION = re.compile(r"^##[ \t]+(.+?)\s*$")
HEADER = re.compile(r"^(?:Flow|Size|Status|Spec|Guard base):", re.I)
ITEM = re.compile(r"^( *)([-*+]|\d{1,9}[.)])( {1,4})(\S.*)$")
MARKER = re.compile(r"^(?:[-*+]|\d{1,9}[.)])(?:[ \t]|$)")
LIST_MARKERS = re.compile(r"^(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)+")
RAW_HTML = ((re.compile(r"^<(?:pre|script|style|textarea)(?:[ \t>]|$)", re.I),   # HTML that a blank line doesn't end
             re.compile(r"</(?:pre|script|style|textarea)>", re.I)),
            (re.compile(r"^<\?"), re.compile(r"\?>")), (re.compile(r"^<!\[CDATA\["), re.compile(r"\]\]>")),
            (re.compile(r"^<![A-Za-z]"), re.compile(r">")))
COMMENT_END = re.compile("-->")
RULE = re.compile(r"^(?:=+|-+|(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$")
TABLE_RULE = re.compile(r"^\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-*:?[ \t]*)+$")
LINK_DEFINITION = re.compile(r"^\[[^\]]+\]:")
OTHER_BREAKS = re.compile("[\r\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")   # what str.splitlines() also splits on

# Words whose final period doesn't end a sentence, lowercased, without that period.
ABBREVIATIONS = frozenset("""al approx ca cf ch co corp dept dr ed eds eg esp est etc ex excl fig figs ie inc incl jr
    ltd max min misc mr mrs ms p pp prof resp sec sr st viz vol vs""".split())
END = re.compile(r"[.!?][\"'\u201d\u2019\u00bb*_]*[ \t]+")
OPENERS = "\"'\u201c\u2018\u00ab*_["
NUMBER = re.compile(r"^[\d.,]+$")
INITIALS = re.compile(r"^(?:[^\W\d_]\.)*[^\W\d_]$")   # "J", "e.g", "U.S", "p.m"


def _protected(text):
    """The [start, end) spans where no line may break: inline code, `<…>`, and matched parentheses and brackets."""
    spans, stack, i = [], [], 0
    runs = {}   # length of a run of backticks -> where such runs start
    for m in re.finditer(r"`+", text):
        runs.setdefault(len(m.group()), []).append(m.start())
    while i < len(text):
        c = text[i]
        if c == "`":
            n = len(re.compile(r"`+").match(text, i).group())
            starts = runs[n]
            while starts and starts[0] <= i:
                starts.pop(0)
            end = starts[0] + n if starts else i + n   # no closing run: plain backticks
            if starts:
                spans.append((i, end))
            i = end
            continue
        if c == "<":
            end = text.find(">", i)
            if end < 0:
                text = text[:i] + text[i:].replace("<", " ")   # none closes: don't look again for each one
            else:
                spans.append((i, end + 1))
                i = end
        elif c in "([":
            stack.append((c, i))
        elif c in ")]" and stack and stack[-1][0] == ("(" if c == ")" else "["):
            spans.append((stack.pop()[1], i + 1))
        i += 1
    return spans


def _ends_sentence(before, mark, after, header):
    """Whether `mark` (. ! ?) ends a sentence, given the text before it and the text after the space. header: before the
    first section, where a line starting with `Status:` would be read as a header line."""
    start = after.lstrip(OPENERS)
    code = after.startswith("`") and not after.startswith("```")
    if not (code or start[:1].isupper()) or header and HEADER.match(after):
        return False
    if mark != ".":
        return True
    word = re.split(r"[ \t]", before[-60:])[-1].lstrip(OPENERS + "(")
    return not (before.endswith((".", "\u2026")) or word.lower() in ABBREVIATIONS or NUMBER.match(word)
                or INITIALS.match(word))


def _split(text, header):
    """The sentences of one paragraph written on a single line."""
    inside = bytearray(len(text))
    for a, b in _protected(text):
        inside[a:b] = b"\x01" * (b - a)
    out, last = [], 0
    for m in END.finditer(text):
        if inside[m.start()]:
            continue
        before, after = text[max(last, m.start() - 60):m.start()], text[m.end():m.end() + 60]
        if _ends_sentence(before, text[m.start()], after, header):
            out.append(text[last:m.end()].rstrip(" \t"))
            last = m.end()
    return out + [text[last:]]


def _special(line, header):
    """True when this line, stripped, starts something else than a paragraph's text."""
    return bool(HEADING.match(line) or line[:1] in (">", "|", "<") or RULE.match(line)
                or MARKER.match(line) or LINK_DEFINITION.match(line) or TABLE_RULE.match(line)
                or (header and HEADER.match(line)))


def _layout(lines, first, indent, header):
    """A block's lines, one sentence per line: `first` starts the block, `indent` the lines after it."""
    text = " ".join([lines[0][len(first):].strip(" \t")] + [l.strip(" \t") for l in lines[1:]])
    parts = _split(text, header)
    return [first + parts[0]] + [indent + p for p in parts[1:]]


def _covered(lines):
    """For each line: "code" inside a ``` or ~~~ fence, "html" in an HTML comment, "raw" in an HTML block that a blank
    line doesn't end (<pre>…), else "". Found before anything else is read, so no other rule can reach inside them.
    When where one opens or closes is unsure (an odd indent, a tag just above, its list item ends first, a blank line
    in a comment opened mid-text), the rest of the file is covered: a wrong guess would take code for text from there
    on."""
    out, kind, closes, column, inline = [], "", None, 0, False
    tag = False   # an HTML tag started these lines: up to a blank line, nothing else opens
    for line in lines:
        s = line.strip(" \t")
        width = len(line) - len(line.lstrip(" \t"))
        odd = "\t" in line[:width] or width > 3   # maybe indented code, where nothing opens or closes
        text = line   # what may still hold a comment mark
        if closes is None:
            start = LIST_MARKERS.sub("", s)   # `- ` may stand before a fence or an HTML block
            fence = FENCE.match(start)
            raw = next((end for begin, end in RAW_HTML if begin.match(start)), None)
            column, inline = len(line.rstrip(" \t")) - len(start), not start.startswith("<!--")
            if fence:
                kind, closes, text = "code", fence.group(1), ""
            elif raw:
                kind, closes, text = "raw", None if raw.search(s) else raw, ""
            else:
                text = re.sub(r"`+[^`]*`+", "", line)   # a mark written in code opens nothing
                kind = "html" if "<!--" in text else ""
            out.append(kind)
            unsure = odd or tag
            tag = bool(s) and (tag or start.startswith("<") and inline)
        else:
            out.append(kind)
            unsure = bool(s) and width < column or closes is COMMENT_END and inline and not s
            if kind == "code":
                text = ""
                unsure = unsure or s.startswith(closes[0] * 3) and odd and line[:width] != " " * column
                if not unsure and s.startswith(closes) and not s.strip(closes[0]):
                    closes = None
            elif kind == "raw":
                closes, text = None if closes.search(s) else closes, ""
        while text:   # comments, from one mark to the next
            _, mark, text = text.partition("-->" if closes is COMMENT_END else "<!--")
            if mark:
                closes = None if closes is COMMENT_END else COMMENT_END
        if unsure and closes is not None:
            break
    return out + [kind] * (len(lines) - len(out))


def _blocks(lines):
    """(start, end, first, indent, header) for each paragraph and list item that may be laid out; every other line is
    left out, so it is never touched."""
    i, section, header = 0, None, True
    skipping = False   # in a quote, a table, HTML…, up to the next blank line
    columns = []   # where the text of each list item we are in starts, the innermost last
    covered = _covered(lines)
    while i < len(lines):
        line, s = lines[i], lines[i].strip(" \t")
        width = len(line) - len(line.lstrip(" "))
        inside = len(columns)
        while s and columns and width < columns[-1]:   # this line is out of that item
            columns.pop()
        column = columns[-1] if columns else 0
        if covered[i] == "code":
            i += 1
            continue
        m = SECTION.match(line)
        if m:
            section, header = m.group(1).strip().lower(), False
        elif re.match(r"^#[ \t]", line):
            section = None
        skipping = bool(s) and (skipping or covered[i] == "raw")
        if skipping:
            i += 1
            continue
        item = ITEM.match(line)
        # right under a paragraph, only `1.` starts a numbered list, and `-` or `=` underline it
        if i and lines[i - 1].strip(" \t") and len(columns) == inside and re.match(r"(?!1[.)])\d+[.)]", s) \
                or re.match(r"(?:=+|--?)$", s) or s.startswith("<") and not covered[i]:
            i, skipping = i + 1, True
            continue
        if not s or covered[i] or section in LOCKED or HEADING.match(s) or RULE.match(s) \
                or "\t" in line[:len(line) - len(s)] or (header and HEADER.match(line)):
            i += 1
            continue
        if item and width < column + 4:
            first = line[:item.start(4)]
            columns.append(len(first))
        elif not _special(s, header) and width == column:
            first = line[:width]
        else:   # code, a quote, a table, HTML, a link definition or an odd indent: skip to the next blank line
            i, skipping = i + 1, True
            continue
        start = i
        i += 1
        while i < len(lines) and lines[i].strip(" \t") and not covered[i] \
                and not _special(lines[i].strip(" \t"), header):
            i += 1
        body, following = lines[start:i], lines[i].strip(" \t") if i < len(lines) else ""
        if TABLE_RULE.match(following):   # the last line heads a table, which may have ended the list
            columns.clear()
        broken = any(l.endswith(("  ", "\\")) for l in (body if following else body[:-1]))   # a hard line break
        alone = not following or (item and MARKER.match(following) and not RULE.match(following))
        if alone and not broken and not (item and _special(item.group(4), header)):
            yield start, i, first, " " * len(first), header


def _once(text, known=""):
    """(formatted text, [the blocks that changed]). A block whose lines stand together in the text `known` is left
    as it is."""
    lines = text.split("\n")
    out, changed, last = [], [], 0
    for start, end, first, indent, header in _blocks(lines):
        old = lines[start:end]
        new = old if "\n".join(["", *old, ""]) in f"\n{known}\n" else _layout(old, first, indent, header)
        if [l.rstrip(" \t") for l in old] == new:
            new = old   # only trailing spaces differ: nothing to ask for
        out += lines[last:start] + new
        last = end
        if new is not old:
            changed.append("\n".join(new))
    return "\n".join(out + lines[last:]), changed


def _formatted(text, known=""):
    """_once(text), or the text unchanged when the result fails its own checks: same words in the same order, and
    nothing left to change."""
    if not OTHER_BREAKS.search(text):
        out, changed = _once(text, known)
        if out.split() == text.split() and _once(out, known)[0] == out:
            return out, changed
    return text, []


def format_text(text):
    """`text` with one sentence per line in its paragraphs and list items."""
    return _formatted(text)[0]


def proposal(new, old, parse):
    """The formatted blocks to ask for when `new` replaces `old` in the file, or None when there is nothing to ask.
    A block whose lines `old` already holds is left alone, whatever stood around them. parse(text): what the kit reads
    in the text, which must not change."""
    if OTHER_BREAKS.search(old):
        return None
    out, changed = _formatted(new, old)
    return changed if changed and parse(out) == parse(new) else None


def _reason(blocks, budget):
    """The refusal, holding as many whole blocks as fit in `budget` characters."""
    head = ("Intent mode: INTENT.md keeps one sentence per line, so the human's diff shows only the sentences that "
            "changed. Nothing is wrong with the content, and nothing was written. Send the same change again now, "
            "with the text below laid out exactly like this (only the line breaks change; if you use Edit, "
            "old_string must still match the file). The approval prompt then opens.\n")
    more = "\n({} more paragraphs or list items need the same layout: one sentence per line.)\n"
    room = budget - len(head) - len(more) - 10
    given = []
    for b in blocks:
        if len(b) + 2 <= room:
            given.append(b)
            room -= len(b) + 2
    left = len(blocks) - len(given)
    return head + "".join(f"\n{b}\n" for b in given) + (more.format(left) if left else "")


def _marker(work, session, owner_ok):
    """This session's marker for this working folder, in a folder of our own; None when it can't be trusted."""
    folder = Path(tempfile.gettempdir()) / FOLDER
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or not owner_ok(folder):
        return None
    for f in folder.iterdir():
        try:
            if time.time() - f.lstat().st_mtime > MAX_AGE:
                f.unlink()
        except OSError:
            pass
    marker = folder / (hashlib.sha256(f"{session}\0{work}".encode()).hexdigest()[:32] + ".json")
    return None if marker.is_symlink() or (marker.exists() and not owner_ok(marker)) else marker


def refusal(work, data, new, old, parse, owner_ok, budget):
    """Why this call on INTENT.md is refused (the reason holds the formatted text), or None to ask the human.
    The marker keeps the last call answered: the same call seen by a second copy of the kit gets the same answer,
    and the call after a refusal is never refused, so the prompt always opens. No marker, no refusal."""
    session, call = data.get("session_id"), data.get("tool_use_id")
    if not session or not call:
        return None
    marker = _marker(work, session, owner_ok)
    if marker is None:
        return None
    last = {}
    if marker.exists():
        try:
            last = json.loads(marker.read_text())
            refused_before = bool(last["refused"]) and last["call"] != call
        except (ValueError, KeyError, TypeError):
            last, refused_before = {}, True   # unreadable: it may have been a refusal
        if refused_before or last["call"] == call and not last["refused"]:
            _write(marker, call, False)
            return None
    blocks = proposal(new, old, parse) if isinstance(new, str) else None
    if not blocks:
        return None
    reason = _reason(blocks, budget)
    _write(marker, call, True)   # raises when it can't be written: the caller then asks
    return reason


def _write(marker, call, refused):
    tmp = marker.with_suffix(f".{os.getpid()}")
    tmp.write_text(json.dumps({"call": call, "refused": refused}))
    os.replace(tmp, marker)
