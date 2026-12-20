#!/usr/bin/env python3
"""Lodestar's optional status line: where the branch's task stands, in one line.

    behaviours · L · reviews: 4/6 files accepted

flow · size · the next blocking condition, read from the last check the kit kept (.check-cache in the working
folder). It never runs a check, so it can be stale until the next Stop or `intent.py check`. A plugin can't install
a status line: to turn it on, point Claude Code's statusLine setting at this file, e.g. in ~/.claude/settings.json

    {"statusLine": {"type": "command", "command": "python3 <the Lodestar plugin folder>/intent-mode/statusline.py"}}

Standard library only, Python 3.9. Whatever goes wrong, it prints one line and exits 0.
"""
import json, os, sys
from pathlib import Path


def load_kit():
    """intent.py from this plugin's own folder (never one found elsewhere), as a module."""
    import importlib.util
    path = Path(__file__).resolve().parent / "intent.py"
    spec = importlib.util.spec_from_file_location("lodestar_intent_statusline", str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def next_blocking(kit, ctx):
    """The first stage of the cached report that isn't done (informative ones skipped), else its first ✗ line."""
    cached = kit.cached_check(ctx)
    if cached is None:
        return "not checked yet"
    ok, report = cached
    if ok:
        return "done"
    for line in report.splitlines():
        if line.startswith(("[failing] ", "[pending] ")) and not line.endswith("(informative)"):
            return kit.one_line(line.split("] ", 1)[1], 80)
    return kit.first_failing(report)


def status_line(cwd):
    kit = load_kit()
    ctx = kit.Ctx(cwd)
    if not ctx.active:
        return "Lodestar · off"
    flow = ctx.flow()
    if flow == "conflict":
        return "Lodestar · flow conflict (INTENT.md and criteria.json)"
    if flow not in ("behaviours", "criteria"):
        return "Lodestar · no intent yet"
    c = ctx.load_criteria()
    size = c.get("size") if isinstance(c, dict) else None
    return f"{flow} · {size or '?'} · {next_blocking(kit, ctx)}"


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
        data = data if isinstance(data, dict) else {}
    except Exception:
        data = {}
    workspace = data.get("workspace") if isinstance(data.get("workspace"), dict) else {}
    cwd = workspace.get("current_dir") or data.get("cwd") or os.getcwd()
    try:
        print(status_line(str(cwd)))
    except Exception:
        print("Lodestar · ?")


if __name__ == "__main__":
    main()
