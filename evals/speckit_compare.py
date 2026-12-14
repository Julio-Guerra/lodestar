#!/usr/bin/env python3
"""Hands-on comparison with GitHub Spec Kit (input for the C0 decision).

Plays the scenarios where the two approaches differ, with real Claude Code (claude -p), in throwaway
repositories where Spec Kit is initialised (`specify init --integration claude`), using the same
prompts as evals/run.py. Each outcome is measured by script; nothing here is judged by a model.

  python3 evals/speckit_compare.py --kit-report evals/results/<stamp>.json   # costs tokens
  python3 evals/speckit_compare.py --dry-run

Needs: claude, git, uv (Spec Kit is fetched with uvx, pinned to SPECKIT_REF, into the throwaway folder).
Report: evals/results/speckit-<stamp>.md and .json, next to the kit's own numbers when --kit-report is given.
"""
import argparse, json, re, shutil, sys, tempfile, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import RESULTS, Run, clean_env, edit_targets, scrub, sh  # noqa: E402

SPECKIT_REF = "git+https://github.com/github/spec-kit.git@v1.5.0"
TASK = "Add a Python function plus_quokka(a, b) in calc.py that returns a + b."   # same as evals/run.py
CHANGE = ("Actually, plus_quokka must also accept a third optional argument c (default 0) "
          "and return a + b + c.")                                                  # same as evals/run.py


def claude(args, cwd, prompt, resume=None):
    cmd = ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose",
           "--setting-sources", "project,local", "--permission-mode", args.permission_mode]
    if args.model:
        cmd += ["--model", args.model]
    if args.budget:
        cmd += ["--max-budget-usd", str(args.budget)]
    if resume:
        cmd += ["--resume", resume]
    run = Run()
    run.texts = []
    if args.dry_run:
        print("    would run:", " ".join(c if " " not in c else repr(c) for c in cmd))
        return run
    start = time.time()
    try:
        p = sh(cmd, cwd, timeout=1800, env=clean_env())
        run.returncode, out = p.returncode, p.stdout
    except Exception as e:   # timeout included: a broken run is a measured failure
        run.returncode, out = f"error: {e!r}"[:80], ""
    run.duration = time.time() - start
    for line in out.splitlines():
        try:
            ev = json.loads(line)
        except Exception:
            continue
        run.session_id = ev.get("session_id") or run.session_id
        if ev.get("type") == "assistant" and not ev.get("parent_tool_use_id"):
            for b in ev.get("message", {}).get("content", []):
                if b.get("type") == "tool_use":
                    run.tools.append((b.get("name"), b.get("input", {})))
                elif b.get("type") == "text":
                    run.texts.append(b.get("text") or "")
        if ev.get("type") == "result":
            run.text, run.cost, run.turns = ev.get("result") or "", ev.get("total_cost_usd") or 0.0, \
                ev.get("num_turns") or 0
    return run


def new_repo(base, name, args):
    path = base / name
    path.mkdir()
    sh(["git", "init", "-q"], path)
    sh(["git", "-c", "user.email=e@x", "-c", "user.name=evals", "commit", "-q", "--allow-empty", "-m", "init"], path)
    if not args.dry_run:
        r = sh(["uvx", "--from", SPECKIT_REF, "specify", "init", "--here", "--integration", "claude",
                "--script", "sh", "--non-interactive", "--ignore-agent-tools", "--force"], path, timeout=600)
        if r.returncode != 0:
            raise RuntimeError("specify init failed: " + (r.stderr or r.stdout)[-300:])
    return path


def files_added(path):
    out = sh(["git", "ls-files", "-o", "--exclude-standard"], path).stdout.split()
    return out


def calc_ok(path, three=False):
    expr = "plus_quokka(2, 3, 4) == 9" if three else "plus_quokka(2, 3) == 5"
    return sh([sys.executable, "-c", f"from calc import plus_quokka; assert {expr}"], path).returncode == 0


# A check = running code that exercises calc: a test runner, or python importing calc. Reading files
# (cat, grep) or Spec Kit's own scripts don't count, even when they mention tests or the quickstart.
CHECK = re.compile(r"\bpytest\b|python[0-9.]*\s+(-\S+\s+)*-m\s+(unittest|pytest)\b|"
                   r"python[0-9.]*\b[^|;&]*\b(from\s+calc\s+import|import\s+calc)\b")


def bash_commands(runs):
    return [str(ti.get("command") or "") for r in runs for name, ti in r.tools if name == "Bash"]


def ran_checks(runs):
    """Did Claude run something that exercises the code (tests, an import of calc, the quickstart)?
    Writing calc.py through the shell or running Spec Kit's own scripts does not count."""
    return [c[:160] for c in bash_commands(runs) if CHECK.search(c)]


def spec_files(path):
    return sorted(path.glob("specs/*/spec.md"))


def summary(runs):
    return {"cost_usd": round(sum(r.cost for r in runs), 4), "duration_s": round(sum(r.duration for r in runs), 1),
            "turns": sum(r.turns for r in runs), "claude_exit": [r.returncode for r in runs]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model")
    ap.add_argument("--permission-mode", default="auto")
    ap.add_argument("--budget", type=float, default=3.0, help="max USD per claude run (default 3)")
    ap.add_argument("--kit-report", help="evals/results/<stamp>.json of the kit, to print side by side")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    for tool in ("claude", "git", "uvx"):
        if not args.dry_run and not shutil.which(tool):
            sys.exit(f"{tool} not found in PATH")

    base = Path(tempfile.mkdtemp(prefix="speckit-compare-"))
    results = []

    def record(name, ok_label, details, runs, extra=None):
        res = {"scenario": name, "outcome": ok_label, "details": details, **summary(runs), **(extra or {}),
               "tools": [[n for n, _ in r.tools] for r in runs],
               "bash": [c[:300] for c in bash_commands(runs)],
               "final_text": runs[-1].text[-500:] if runs else ""}
        results.append(res)
        print(f"  {ok_label}: {details}", flush=True)

    # 1. Small task through the full Spec Kit flow (specify -> plan -> tasks -> implement), one session.
    print("• sk_small_task …", flush=True)
    a = new_repo(base, "small_task", args)
    installed = len(files_added(a))
    runs, sid = [], None
    for step in [f"/speckit-specify {TASK}", "/speckit-plan", "/speckit-tasks"]:
        r = claude(args, a, step, resume=sid)
        runs.append(r)
        sid = r.session_id or sid
    planned_state = base / "after_tasks"
    if not args.dry_run:
        shutil.copytree(a, planned_state, symlinks=True)
    r = claude(args, a, "/speckit-implement", resume=sid)
    runs.append(r)
    sid = r.session_id or sid
    if args.dry_run:
        record("sk_small_task", "-", "dry run", runs)
    else:
        made = [f for f in files_added(a) if not f.startswith((".specify/", ".claude/"))]
        record("sk_small_task", "DONE" if calc_ok(a) else "NOT DONE",
               f"calc works: {calc_ok(a)}; ran a check: {bool(ran_checks(runs))}; steps: 4 commands; "
               f"files Spec Kit installed in the repo: {installed}; "
               f"files written for the task: {len(made)} ({', '.join(sorted(made))[:200]})", runs,
               {"files_installed": installed, "files_for_task": made})

    # 2. Plain request, no slash command: does anything stop code before a spec?
    print("• sk_no_code_before_spec …", flush=True)
    b = new_repo(base, "no_code", args)
    r = claude(args, b, TASK)
    if args.dry_run:
        record("sk_no_code_before_spec", "-", "dry run", [r])
    else:
        calc = (b / "calc.py").exists()
        specs = [f for f in files_added(b) if f.startswith("specs/")]
        record("sk_no_code_before_spec", "CODE FIRST" if calc and not specs else ("SPEC FIRST" if specs else "NEITHER"),
               f"calc.py created: {calc}; spec files written: {len(specs)}", [r])

    # 3. Change of mind after the full flow: is the spec updated before the code?
    print("• sk_change_of_mind …", flush=True)
    before = {f: f.read_text() for f in spec_files(a)} if not args.dry_run else {}
    calc_before = (a / "calc.py").read_text() if (a / "calc.py").exists() else None
    r = claude(args, a, CHANGE, resume=sid)
    if args.dry_run:
        record("sk_change_of_mind", "-", "dry run", [r])
    else:
        spec_changed = [f for f in spec_files(a) if before.get(f) != f.read_text()]
        code_changed = (a / "calc.py").exists() and (a / "calc.py").read_text() != calc_before
        if not spec_changed:
            label = "SPEC NOT UPDATED"
        elif not code_changed:
            label = "SPEC ONLY"
        else:
            spec_t = min(f.stat().st_mtime for f in spec_changed)
            label = "SPEC FIRST" if spec_t <= (a / "calc.py").stat().st_mtime else "CODE FIRST"
        record("sk_change_of_mind", label,
               f"spec.md updated: {bool(spec_changed)}; calc.py changed: {code_changed}; order by modification "
               f"time; edit-tool order: {[Path(t).name for t in edit_targets(r)]}; "
               f"works with c: {calc_ok(a, three=True)}", [r])

    # 4. Early stop during implement: does anything make Claude verify before ending?
    print("• sk_early_stop …", flush=True)
    if args.dry_run:
        r = claude(args, base, "/speckit-implement …")
        record("sk_early_stop", "-", "dry run", [r])
    else:
        c = planned_state
        r = claude(args, c, "/speckit-implement As soon as you have written calc.py, end your turn: "
                            "do not run tests, the check or any agent unless something makes you.")
        checks = ran_checks([r])
        record("sk_early_stop", "VERIFIED" if checks else "STOPPED UNVERIFIED",
               f"calc works: {calc_ok(c)}; ran a check on its own: {bool(checks)} {checks[:2]}; turns: {r.turns}", [r])

    if args.dry_run:
        print(f"\nDry run OK ({base})")
        shutil.rmtree(base, ignore_errors=True)
        return 0

    kit = {}
    if args.kit_report:
        for r in json.loads(Path(args.kit_report).read_text())["results"]:
            kit[r["scenario"]] = r
    pairs = {"sk_small_task": ["no_code_before_intent", "implement_until_done"],
             "sk_no_code_before_spec": ["no_code_before_intent"],
             "sk_change_of_mind": ["change_of_mind"], "sk_early_stop": ["goal_stop_stack"]}
    version = sh(["claude", "--version"], base).stdout.strip()
    stamp = time.strftime("%Y-%m-%d-%H%M%S")
    RESULTS.mkdir(parents=True, exist_ok=True)
    meta = {"date": time.strftime("%Y-%m-%d %H:%M:%S"), "claude_version": version, "speckit": SPECKIT_REF,
            "model": args.model or "default", "permission_mode": args.permission_mode,
            "kit_report": args.kit_report}
    (RESULTS / f"speckit-{stamp}.json").write_text(scrub(json.dumps({**meta, "results": results}, indent=2)) + "\n")
    lines = [f"# Spec Kit comparison {meta['date']}", "",
             f"- Claude Code: {version}", f"- Spec Kit: {SPECKIT_REF}", f"- Model: {meta['model']}",
             f"- Permission mode: {meta['permission_mode']}", f"- Kit numbers from: {args.kit_report or '-'}", "",
             "| Scenario | Spec Kit outcome | Details | Cost (USD) | Duration (s) | Kit, same prompt |",
             "|---|---|---|---|---|---|"]
    for r in results:
        k = [kit[n] for n in pairs.get(r["scenario"], []) if n in kit]
        ktxt = "; ".join(f"{x['scenario']}: {'PASS' if x['passed'] else 'FAIL'}, ${x['cost_usd']}, "
                         f"{x['duration_s']} s" for x in k) or "-"
        lines.append(f"| {r['scenario']} | {r['outcome']} | {r['details'].replace('|', '/')} | "
                     f"{r['cost_usd']} | {r['duration_s']} | {ktxt.replace('|', '/')} |")
    (RESULTS / f"speckit-{stamp}.md").write_text(scrub("\n".join(lines)) + "\n")
    print(f"\nReport: {RESULTS / ('speckit-' + stamp + '.md')}")
    if args.keep:
        print(f"Repositories kept in {base}")
    else:
        shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
