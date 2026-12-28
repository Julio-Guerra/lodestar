#!/usr/bin/env python3
"""Adds what each change means for users to the release PR that release-please keeps open.

release-please lists PR titles only. This script rewrites the release PR's description from them, adding the
`**Outcome:**` line of each PR's own description. release-please publishes that description as the GitHub release
when the release PR is merged, so the notes the maintainer reviews are the ones users get.
Usage: enrich_release_notes.py <release PR number>, with GITHUB_REPOSITORY set and `gh` signed in.
Anything it can't read leaves the description as it is: plain notes are better than broken ones.
Standard library only, Python 3.9.
"""
import json, os, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

DELIMITER = "---"   # release-please publishes what stands between the first and the last of these lines
VERSION = re.compile(r"^#{2,} \[?\d+\.\d+\.\d+")   # release-please needs the notes to start with it
PR_LINK = re.compile(r" \((?:#(\d+)|\[#(\d+)\]\([^)\s]+\))\)")   # a breaking line links only its first number
COMMIT_LINK = re.compile(r" \(\[[0-9a-f]{7,}\]\(https://[^)\s]+/commit/[0-9a-f]+\)\)")
SCOPE = re.compile(r"^\*\*([^*]+):\*\* ")
OUTCOME = re.compile(r"^\s*- \*\*Outcome:\*\*(.*)$")
BREAKING = "⚠️ Breaking changes"
SECTIONS = {   # release-please's headings and ours, in the order they are shown
    "⚠ BREAKING CHANGES": BREAKING,
    "Features": "✨ New",
    "Bug Fixes": "🐛 Fixed",
    "Performance Improvements": "⚡ Faster",
    "Reverts": "↩️ Reverted",
}
UPDATE_HEADING = "### ⬆️ Update"
UPDATE = UPDATE_HEADING + """

In Claude Code, run `/plugin marketplace update lodestar`. Then run `claude plugin update lodestar@lodestar` in a \
terminal, and restart Claude Code or run `/reload-plugins`."""


class Unreadable(Exception):
    """The description or an answer from GitHub isn't what this script knows how to rewrite."""


def split(body):
    """(before, notes, after) of a release PR's description, cut where release-please cuts it."""
    lines = body.strip().replace("\r\n", "\n").split("\n")
    cuts = [i for i, line in enumerate(lines) if line == DELIMITER]
    if len(cuts) < 2:
        raise Unreadable("the description has no notes between two --- lines")
    notes = "\n".join(lines[cuts[0] + 1:cuts[-1]]).strip()
    if not VERSION.match(notes):
        raise Unreadable("the notes don't start with a version heading")
    return "\n".join(lines[:cuts[0]]), notes, "\n".join(lines[cuts[-1] + 1:])


def parse(notes, repository):
    """(version heading, {section: [(title, PR number or None, PR link or "")]}) of release-please's notes. Refuses a
    line it doesn't know, so nothing written by hand is ever dropped in silence."""
    lines = [line for line in notes.split("\n") if line.strip()]
    sections, current = {}, None
    for line in lines[1:]:
        if line.startswith("### "):
            heading = line[4:].strip()
            current = sections.setdefault(SECTIONS.get(heading, heading), [])
        elif line.startswith("* ") and current is not None:
            current.append(entry(line[2:], repository))
        else:
            raise Unreadable(f"unknown line in the notes: {line[:80]!r}")
    if not any(sections.values()):
        raise Unreadable("the notes list no change")
    return lines[0], sections


def entry(text, repository):
    """(title, PR number, link) of one of release-please's lines. A commit made without a PR has its title alone."""
    links = list(PR_LINK.finditer(text))
    commit = COMMIT_LINK.search(text)
    if links:
        pr = links[-1]
        title, number = text[:pr.start()], int(pr.group(1) or pr.group(2))
        link = f" ([#{number}](https://github.com/{repository}/pull/{number}))"
    else:
        title, number, link = text[:commit.start()] if commit else text, None, ""
    title = SCOPE.sub(r"\1: ", title.strip())
    return capitalized(title), number, link


def capitalized(text):
    return text[:1].upper() + text[1:]


def outcome(description):
    """The Outcome text of a PR's description, on one line, or "" when it has none that is safe to include."""
    text = re.sub(r"<!--.*?-->", "", (description or "").replace("\r\n", "\n"), flags=re.S)
    found = []
    for line in text.split("\n"):
        start = OUTCOME.match(line)
        if start and not found:
            found.append(start.group(1).strip())
        elif found:
            if not line.strip() or re.match(r"\s*([-*] |#|---)", line):
                break
            found.append(line.strip())
    joined = " ".join(found).strip()
    if re.match(r"n/a\b", joined, re.I):   # the PR template allows it for a trivial PR
        return ""
    # release-please takes a <details> block, even in code, for one release among several
    if re.search(r"<!--|</?(details|summary)", joined, re.I):
        return ""
    return capitalized(joined)


def render(heading, sections, outcomes):
    """The new notes. A breaking change is in two of release-please's sections: only the breaking one keeps it."""
    breaking = {number or title for title, number, _ in sections.get(BREAKING, [])}
    known = [name for name in SECTIONS.values() if name in sections]
    parts = [heading]
    for name in known + [name for name in sections if name not in known]:
        entries = [e for e in sections[name] if name == BREAKING or (e[1] or e[0]) not in breaking]
        if not entries:
            continue
        lines = [f"### {name}", ""]
        for title, number, link in entries:
            lines.append(f"- **{title}**{link}")
            if outcomes.get(number):
                lines.append(f"  {outcomes[number]}")
        parts.append("\n".join(lines))
    return "\n\n".join(parts + [UPDATE])


def gh(path, change=None):
    """GitHub's answer for a REST path; `change` is sent as a PATCH."""
    args = ["gh", "api", path] + (["-X", "PATCH", "--input", "-"] if change else [])
    res = subprocess.run(args, input=json.dumps(change) if change else None, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, encoding="utf-8", timeout=30)
    if res.returncode != 0:
        raise Unreadable(f"gh api {path}: {res.stderr.strip()}")
    return json.loads(res.stdout)


def enrich(repository, release_pr):
    """Rewrites the release PR's description, and says what it did."""
    pulls = f"repos/{repository}/pulls"
    pull = f"{pulls}/{release_pr}"
    before, notes, after = split(gh(pull)["body"] or "")
    if UPDATE_HEADING in notes.split("\n"):
        return "the release notes already have their outcomes"
    heading, sections = parse(notes, repository)
    numbers = sorted({number for entries in sections.values() for _, number, _ in entries if number})
    with ThreadPoolExecutor(8) as pool:   # quick, so a merge right after a push rarely gets the plain notes
        outcomes = dict(zip(numbers, pool.map(lambda n: outcome(gh(f"{pulls}/{n}")["body"]), numbers)))
    new = render(heading, sections, outcomes)
    gh(pull, {"body": f"{before}\n{DELIMITER}\n\n\n{new}\n\n{DELIMITER}\n{after}"})
    return f"release notes rewritten, {sum(map(bool, outcomes.values()))} of {len(numbers)} PRs with an outcome"


def main():
    try:
        print("[Lodestar] " + enrich(os.environ["GITHUB_REPOSITORY"], int(sys.argv[1])))
        return 0
    except Exception as e:   # whatever went wrong, release-please's own notes are still there
        print("::warning::[Lodestar] release notes left as release-please wrote them: " + " ".join(str(e).split()))
        return 1


if __name__ == "__main__":
    sys.exit(main())
