#!/usr/bin/env python3
"""The eval "Does Claude keep the thread?": the same long session played several ways, and the requests lost on
the way counted by a script. This is what the stages with Claude Code alone need.

  python3 evals/thread/run.py --dry-run          builds every message and says what would be played; calls no model
  python3 evals/thread/run.py show linkcheck     a session as it is played, in Markdown
  python3 evals/thread/run.py check spend DIR    the 25 checks of a tool on a project folder
  python3 evals/thread/run.py trial              one cheap session that shows the set-up works (costs tokens)
  python3 evals/thread/run.py floor              stage 2: 9 short sessions and the start of the 3 long ones (costs tokens)
  python3 evals/thread/run.py long               the 3 long sessions, played to the end (costs tokens)
  python3 evals/thread/run.py report             the report of what was played, for the four above
  python3 evals/thread/run.py week-trial         the week's code on a small window and two days (costs tokens)
  python3 evals/thread/run.py week               a session as long as a week, which fills the 1M window (costs a lot)
  python3 evals/thread/run.py report week        the report of the two above

Results go to evals/results/thread-floor/ and evals/results/thread-week/, which git ignores: the streams and
transcripts in them hold the account's email address. A session already played is left alone; `--again NAME` plays it
once more, in a new folder. Each folder has its own cap, which covers everything its ledger holds, trials and cut
sessions included.
"""
import argparse, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from evals.thread import claude_code, lab, player, report, session, stage, week   # noqa: E402

RESULTS = ROOT / "evals" / "results" / "thread-floor"
WEEK_RESULTS = ROOT / "evals" / "results" / "thread-week"
PLANS = {"trial": lambda: [stage.trial()], "floor": stage.floor, "long": stage.longs,
         "week-trial": lambda: [stage.week_trial()], "week": stage.a_week}


def dry_run(out=print):
    """Builds what every session would be sent, and says how it would be played."""
    out(f"Claude Code {claude_code.VERSION} alone, {claude_code.MODEL}, at most {stage.AT_ONCE} sessions at once, "
        f"${stage.CAP:.2f} in all, and ${stage.WEEK_CAP:.2f} for the week")
    out("Command: " + " ".join(claude_code.command("claude")))
    out("Variables: " + ", ".join(sorted(claude_code.environment())))
    for planned in [stage.trial()] + stage.floor() + stage.longs():
        steps = player.script(stage.SESSIONS[planned.tool], planned.kind)
        out(f"  {planned.name}: {len(steps)} messages, {sum(len(s.text) for s in steps)} characters, "
            f"${planned.share:.2f} at most")
    for planned in [stage.week_trial()] + stage.a_week():
        its = stage.WEEKS[planned.kind]
        settings, (steps, record) = week.settings(its), week.expected(its, stage.SESSIONS[planned.tool])
        out(f"  {planned.name}: {sum(1 for s in steps if s.message)} messages, and when Claude reads every log whole, "
            f"{len(record['logs'])} logs ({sum(log['tokens'] for log in record['logs']):,} tokens) and "
            f"{len(record['compactions'])} compaction(s), ${planned.share:.2f} at most; with {' '.join(settings['extra'])} and "
            + ", ".join(f"{k}={v}" for k, v in settings["variables"].items()))
        for day, numbers in its.days:
            logs = [log for log in record["logs"] if log["day"] == day]
            out(f"    {day}: message(s) {', '.join(map(str, numbers))}, {len(logs)} logs")
    out("Dry run OK: no model was called")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true", help="build everything, call no model")
    p.add_argument("--results", type=Path, help="the stage's folder")
    p.add_argument("--at-once", type=int, default=stage.AT_ONCE, help="sessions played at the same time (at most 3)")
    p.add_argument("--only", default="", help="names of the sessions to play, with commas")
    p.add_argument("--again", default="", help="names of sessions to play once more, with commas")
    p.add_argument("--floor", type=Path, default=RESULTS, help="the folder whose short sessions a week is compared with")
    p.add_argument("what", nargs="?", choices=("show", "check", "report", *PLANS))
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
    if args.what == "report" and args.rest in ([], ["week"]):
        if args.rest:
            text = report.write(args.results or WEEK_RESULTS, stage.a_week(), stage.WEEK_CAP, beside=args.floor)
        else:
            text = report.write(args.results or RESULTS, stage.floor() + stage.longs())
        print(text, end="")
        return 0
    if args.what in PLANS:
        again = [n for n in args.again.split(",") if n]
        plan = PLANS[args.what]()
        chosen = [n for n in args.only.split(",") if n] + again
        unknown = set(chosen) - {s.name for s in plan}
        if unknown:
            p.error("no such session: " + ", ".join(sorted(unknown)))
        plan = [s for s in plan if not chosen or s.name in chosen]
        folder, cap = (WEEK_RESULTS, stage.WEEK_CAP) if args.what.startswith("week") else (RESULTS, stage.CAP)
        left = stage.Stage(args.results or folder, cap=cap, at_once=args.at_once).run(plan, again)
        for planned in left:
            print(f"{planned.name}: not played")
        return 1 if left else 0
    p.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
