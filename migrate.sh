#!/usr/bin/env bash
# Removes the old copy-based install of the kit from ~/.claude (before Lodestar became a plugin).
# Only the kit's own files and hook entries go (files are moved to a backup folder, settings.json is backed up);
# every other setting, hook and file stays. Safe to re-run.
# The .claude/work/ folders in your repositories are left untouched.
set -euo pipefail
DEST="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
SETTINGS="$DEST/settings.json"
command -v python3 >/dev/null || { echo "python3 is required"; exit 1; }

python3 - "$DEST" <<'EOF'
import json, shutil, sys, time
from pathlib import Path

dest = Path(sys.argv[1])
settings = dest / "settings.json"
KIT = "intent-mode/intent.py"
changes = []

# 1. Hook entries that run the old copy: remove those hooks only, keep the rest of each group.
if settings.exists() and settings.read_text().strip():
    try:
        s = json.loads(settings.read_text())
        assert isinstance(s, dict) and isinstance(s.get("hooks") or {}, dict)
    except Exception:
        sys.exit(f"✗ {settings} is not valid JSON (or its \"hooks\" isn't an object): fix it first. Nothing was changed.")
    hooks = s.get("hooks") or {}
    old = (dest / "intent-mode").as_posix()
    def is_kit(h):   # the old install's command: python3 "<config>/intent-mode/intent.py" <hook>
        cmd = str(h.get("command") or "") if isinstance(h, dict) else ""
        return KIT in cmd and ("~/.claude/" + KIT in cmd or old in cmd or "$HOME/.claude/" + KIT in cmd)
    removed = 0
    for event in list(hooks):
        groups = []
        if not isinstance(hooks[event], list):
            continue   # malformed (not a list): not ours to judge, left as is
        for g in hooks[event]:
            if not isinstance(g, dict) or not isinstance(g.get("hooks"), list) or not any(map(is_kit, g["hooks"])):
                groups.append(g)   # nothing of the kit's in it (or malformed): left exactly as it was
                continue
            kept = [h for h in g["hooks"] if not is_kit(h)]
            removed += len(g["hooks"]) - len(kept)
            if kept:
                groups.append(dict(g, hooks=kept))
        if groups:
            hooks[event] = groups
        else:
            del hooks[event]
    if removed:
        backup = settings.with_name(f"settings.json.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(settings, backup)
        if not hooks and "hooks" in s:
            del s["hooks"]
        settings.write_text(json.dumps(s, indent=2, ensure_ascii=False) + "\n")
        changes.append(f"removed {removed} hook entr{'y' if removed == 1 else 'ies'} from {settings} (backup: {backup.name})")

# 2. The old copy of the script, and the agents and commands it installed: moved (not deleted) to a backup
#    folder, and only files that carry the kit's own signature. Anything else stays where it is.
SIGNATURES = {   # the old install copied these files as is, then pointed them at <config>/intent-mode/intent.py
    "agents/intent-evaluator.md": "name: intent-evaluator",
    "agents/intent-implementer.md": "name: intent-implementer",
    "commands/intent.md": "description: Shows the branch's intent in force",
    "commands/finish.md": "description: Closes the branch's task",
}
backup_dir = dest / f"lodestar-migration-backup-{time.strftime('%Y%m%d-%H%M%S')}"
moved = []
def move(p, rel):
    moved.append(rel)
    target = backup_dir / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(p), str(target))
    changes.append(f"moved {p} to {backup_dir.name}/")
script_dir = dest / "intent-mode"
if (script_dir / "intent.py").is_file() and "Intent mode" in (script_dir / "intent.py").read_text(errors="replace"):
    for name in ("intent.py", "METHOD.md", "__pycache__"):
        if (script_dir / name).exists():
            move(script_dir / name, f"intent-mode/{name}")
    try:
        script_dir.rmdir()   # only if nothing else is left in it
    except OSError:
        changes.append(f"kept {script_dir}/: it holds files that aren't the kit's")
for rel, signature in SIGNATURES.items():
    p = dest / rel
    try:
        text = p.read_text(errors="replace") if p.is_file() else ""
    except OSError:
        continue
    head = text.split("---", 2)[1] if text.startswith("---") and text.count("---") >= 2 else ""
    if KIT in text and signature in head:
        move(p, rel)
if moved:
    changes.append(f"backup of everything moved: {backup_dir}")

if changes:
    print("✓ Old install removed:\n  - " + "\n  - ".join(changes))
else:
    print("✓ Nothing to migrate: no old install found.")
print("Next: in Claude Code, run /plugin marketplace add Julio-Guerra/lodestar, then /plugin install lodestar@lodestar.")
EOF
