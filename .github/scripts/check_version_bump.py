#!/usr/bin/env python3
"""Fails when a change reaches main without raising the plugin's version.

Claude Code files an installed plugin under `version` in .claude-plugin/plugin.json: a change that keeps it never
reaches installed users ("already at the latest version"), while new installs get it under the old version. main is
the release branch, so anything that moves it must raise the version.

Usage: check_version_bump.py BASE [HEAD]   (HEAD defaults to HEAD; run in a git checkout with both commits)
Exit 0: BASE empty or all zeros (a new branch), no difference, or HEAD's version strictly greater.
Exit 1: anything else, unreadable state included: what can't be read never passes.
Standard library only, Python 3.9.
"""
import json, re, subprocess, sys

MANIFEST = ".claude-plugin/plugin.json"
VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def git(*args):
    """Runs git; returns (exit code, stdout)."""
    res = subprocess.run(["git", *args], capture_output=True, text=True)
    return res.returncode, res.stdout


def version_at(ref):
    """The manifest's version at `ref` as (text, tuple), or (reason it can't be read, None)."""
    code, text = git("show", f"{ref}:{MANIFEST}")
    if code != 0:
        return f"no {MANIFEST} at {ref}", None
    try:
        version = json.loads(text).get("version")
    except (ValueError, AttributeError):
        return f"{MANIFEST} at {ref} is not a JSON object", None
    if not isinstance(version, str):
        return f"no version in {MANIFEST} at {ref}", None
    m = VERSION.match(version)
    if not m:
        return f"{version!r} (not MAJOR.MINOR.PATCH)", None
    return version, tuple(int(part) for part in m.groups())


def fail(message):
    print(f"[Lodestar] {message}", file=sys.stderr)
    return 1


def main(argv):
    if len(argv) not in (2, 3):
        return fail("usage: check_version_bump.py BASE [HEAD]")
    base, head = argv[1].strip(), (argv[2] if len(argv) == 3 else "HEAD").strip()
    if not base or set(base) == {"0"}:
        print("[Lodestar] New branch: no previous version to compare with.")
        return 0
    for ref in (base, head):
        if git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")[0] != 0:
            return fail(f"Unknown commit {ref!r}: can't compare versions.")
    if git("diff", "--quiet", base, head)[0] == 0:
        print("[Lodestar] No change: no version bump needed.")
        return 0
    old, old_key = version_at(base)
    new, new_key = version_at(head)
    if old_key is None or new_key is None:
        return fail(f"Can't compare versions: before {old}, after {new}.")
    if new_key <= old_key:
        return fail(f"The version must go up when anything reaches main: before {old}, after {new}. "
                    f"Raise `version` in {MANIFEST} (release-please does it in its release PR).")
    print(f"[Lodestar] Version raised: {old} -> {new}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
