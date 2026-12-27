#!/usr/bin/env python3
"""The eval "Does Claude keep the thread?": the same long session played several ways, and the requests lost on
the way counted by a script. This is what its first paid stage needs, with Claude Code alone.

  python3 evals/thread/run.py --dry-run          builds every message and says what would be played; calls no model
  python3 evals/thread/run.py show linkcheck     a session as it is played, in Markdown
  python3 evals/thread/run.py check spend DIR    the 25 checks of a tool on a project folder
  python3 evals/thread/run.py trial              one cheap session that shows the set-up works (costs tokens)
  python3 evals/thread/run.py floor              stage 2: 9 short sessions and the start of the 3 long ones (costs tokens)
  python3 evals/thread/run.py report             the report of what was played

Results go to evals/results/thread-floor/, which git ignores: the streams and transcripts in it hold the account's
email address. A session already played is left alone; `--again NAME` plays it once more, in a new folder. The cap
covers everything the ledger holds, trials and cut sessions included.
"""
import argparse, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from evals.thread import claude_code, lab, player, report, session, stage   # noqa: E402

RESULTS = ROOT / "evals" / "results" / "thread-floor"


def dry_run(out=print):
    """Builds what every session would be sent, and says how it would be played."""
    out(f"Claude Code {claude_code.VERSION} alone, {claude_code.MODEL}, at most {stage.AT_ONCE} sessions at once, "
        f"${stage.CAP:.2f} in all")
    out("Command: " + " ".join(claude_code.command("claude")))
    out("Variables: " + ", ".join(sorted(claude_code.environment())))
    for planned in [stage.trial()] + stage.floor():
        steps = player.script(stage.SESSIONS[planned.tool], planned.kind)
        out(f"  {planned.name}: {len(steps)} messages, {sum(len(s.text) for s in steps)} characters, "
            f"${planned.share:.2f} at most")
    out("Dry run OK: no model was called")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true", help="build everything, call no model")
    p.add_argument("--results", type=Path, default=RESULTS, help="the stage's folder")
    p.add_argument("--at-once", type=int, default=stage.AT_ONCE, help="sessions played at the same time (at most 3)")
    p.add_argument("--only", default="", help="names of the sessions to play, with commas")
    p.add_argument("--again", default="", help="names of sessions to play once more, with commas")
    p.add_argument("what", nargs="?", choices=("show", "check", "trial", "floor", "report"))
    p.add_argument("rest", nargs="*")
    args = p.parse_args(argv)
    if args.dry_run:
        dry_run()
        return 0
    if args.what == "show" and len(args.rest) == 1 and args.rest[0] in stage.SESSIONS:
        print(session.render(stage.SESSIONS[args.rest[0]]), end="")
        return 0
    if args.what == "check" and len(args.rest) == 2 and args.rest[0] in stage.SESSIONS:
        outcomes = lab.run_checks(stage.SESSIONS[args.rest[0]], args.rest[1])
        for o in outcomes:
            print(f"{o.number:2} {'ok  ' if o.passed else 'LOST'} {stage.SESSIONS[args.rest[0]].checks[o.number - 1].claim}"
                  + (f"\n        {o.seen}" if o.seen else ""))
        return 0 if all(o.passed for o in outcomes) else 1
    if args.what == "report":
        print(report.write(args.results, stage.floor()), end="")
        return 0
    if args.what in ("trial", "floor"):
        again = [n for n in args.again.split(",") if n]
        plan = [stage.trial()] if args.what == "trial" else stage.floor()
        chosen = [n for n in args.only.split(",") if n] + again
        unknown = set(chosen) - {s.name for s in plan}
        if unknown:
            p.error("no such session: " + ", ".join(sorted(unknown)))
        plan = [s for s in plan if not chosen or s.name in chosen]
        left = stage.Stage(args.results, at_once=args.at_once).run(plan, again)
        for planned in left:
            print(f"{planned.name}: not played")
        return 1 if left else 0
    p.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
