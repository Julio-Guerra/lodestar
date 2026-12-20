"""Behaviour flow: INTENT.md read as the task's single source of truth.

Imported lazily by intent.py (never at its top level), so a task in the criteria flow never depends on this
file, and a missing or broken copy makes the behaviour flow's check fail with a reason instead of crashing a hook.
Standard library only, Python 3.9.
"""
import re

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
