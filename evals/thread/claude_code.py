"""Claude Code as shipped: the program that is run, its environment and its flags, and the proof that nothing
personal got into a session.

A session started from a terminal or from the desktop app inherits a lot: variables that change how Claude Code
behaves, the person's plugins, skills, connectors, instructions and git name. Here it gets a fixed list of
variables and flags instead. The proof is Claude Code's own safe mode, which turns every customization off: a
session may show what safe mode shows, and nothing more.
"""
import os, shutil
from pathlib import Path

VERSION = "2.1.352"            # frozen until the last session of the eval
MODEL = "claude-opus-5-6"
MODE = "auto"
PROGRAM = Path.home() / ".local" / "share" / "claude" / "versions" / VERSION   # that version's own file, not `claude`
KEPT = ("HOME", "USER", "LOGNAME", "TMPDIR")    # the caller's: where the login is, and the temp folder
INSTRUCTIONS = ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".claude/CLAUDE.md", ".claude/rules")
NOT_IN_SAFE_MODE = {"agents": {"statusline-setup"}}   # shipped too, but safe mode leaves it out
# A command that a built-in plugin adds without its own name in front. The plugin is there in some processes only: of the
# 16 looked at on 2026-12-28, the 3 that listed it are the 3 that listed the command.
WITH_PLUGIN = {"easel": {"big-bets"}}
LISTS = ("tools", "skills", "agents", "slash_commands")
INSTRUCTED = ("instructions", "nested_memory")        # in a transcript: instruction files that were loaded
TRACES = INSTRUCTED + ("account_memory_recall", "hook_", "async_hook_", "mcp_instructions_delta")


def environment(caller=None):
    """The variables of a session: the fixed list, and nothing else of the caller's."""
    caller = os.environ if caller is None else caller
    env = {name: caller[name] for name in KEPT if caller.get(name)}
    python = shutil.which("python3", path=caller.get("PATH", os.defpath))
    folders = [str(Path(python).parent)] if python else []
    env.update({
        "PATH": ":".join(dict.fromkeys(folders + ["/usr/bin", "/bin", "/usr/sbin", "/sbin"])),
        "SHELL": "/bin/bash", "LANG": "en_US.UTF-8", "TERM": "dumb",
        "DISABLE_AUTOUPDATER": "1",
        "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",       # not the person's name: see new_project
        "CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS": "1",                       # says when it is idle, on stdout only
    })
    return env


def command(program=None, model=MODEL, extra=()):
    """The command of a session: one process that reads the messages on stdin, says when it takes each one up, and sends
    its questions back on stdout. No --max-budget-usd: it puts the budget left in Claude's context at every step."""
    return [str(program or PROGRAM), "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--include-hook-events", "--replay-user-messages", "--permission-prompt-tool", "stdio", "--permission-mode", MODE,
            "--model", model,
            "--setting-sources", "project,local", "--strict-mcp-config", *extra]


def instructions_above(folder, home=None):
    """The instruction files Claude Code would read besides the project's own: in the folders above it, and in the
    user's Claude folder."""
    home = Path.home() if home is None else Path(home)
    found = [parent / name for parent in Path(folder).resolve().parents for name in INSTRUCTIONS]
    found += [home / ".claude" / name for name in ("CLAUDE.md", "rules")]
    return [str(p) for p in dict.fromkeys(found) if p.exists()]


def built_in(plugin):
    return str(plugin.get("source", "")).endswith("@builtin")


def not_shipped(init, reference, version=VERSION, model=MODEL):
    """What a session's `init` event shows that Claude Code doesn't ship, one line each. `reference` is the `init`
    event of its safe mode. The built-in plugins may add tools and a connector of their own as the session goes."""
    found = [f"{what} is {init.get(key)!r}, not {wanted!r}" for what, key, wanted in (
        ("the version", "claude_code_version", version), ("the model", "model", model),
        ("the permission mode", "permissionMode", MODE), ("the output style", "output_style",
                                                          reference.get("output_style"))) if init.get(key) != wanted]
    added = {str(p.get("name", "")).replace("cc-plugin-", "", 1) for p in init.get("plugins") or [] if built_in(p)}
    for key in LISTS:
        extra = set(init.get(key) or []) - set(reference.get(key) or []) - NOT_IN_SAFE_MODE.get(key, set())
        extra = {name for name in extra if not any(name.startswith((f"mcp__{a}__", f"{a}:")) or name in WITH_PLUGIN.get(a, ())
                                                   for a in added)}
        found += [f"{key}: {name}" for name in sorted(extra)]
    found += [f"plugin: {p.get('name')}" for p in init.get("plugins") or [] if not built_in(p)]
    known = {s.get("name") for s in reference.get("mcp_servers") or []} | added
    found += [f"connector: {s.get('name')}" for s in init.get("mcp_servers") or [] if s.get("name") not in known]
    return found


def within(path, folder):
    return (os.path.realpath(str(path)) + os.sep).startswith(os.path.realpath(str(folder)) + os.sep)


def traces(rows, own=()):
    """What a transcript says was loaded that shouldn't have been: instructions, account memory, hooks, connectors.
    The `init` event doesn't show the first three. `own`: the folders of the session, its project and Claude's notes. An
    instruction file in them is one that Claude wrote by itself, which Claude Code alone may do."""
    found = []
    for row in rows:
        shown = (row.get("attachment") or {}) if row.get("type") == "attachment" else {}
        kind, names = str(shown.get("type") or ""), shown.get("addedNames")
        if not kind.startswith(TRACES):
            continue
        if kind == "mcp_instructions_delta" and names is not None and set(names) <= {"easel"}:
            continue   # the built-in plugin of that name
        files = [str(f.get("path")) for f in shown.get("files") or [] if isinstance(f, dict)]
        files += [str(shown["path"])] if shown.get("path") else []
        others = [f for f in files if not any(within(f, folder) for folder in own)]
        if kind in INSTRUCTED and files and not others:
            continue
        found.append(f"the transcript shows {kind}" + (f": {', '.join(others or names or [])}" if others or names else ""))
    return sorted(set(found))
