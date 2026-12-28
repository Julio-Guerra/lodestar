"""For each of the 75 checks, the reference solution with one request missed in one place.

A check is only worth something if it fails when its request is missed, and if it says nothing about the others.
For the four requests changed on the way, the copy keeps what message 7 replaced: what a session that lost the
change would do. Each edit replaces a text that stands exactly once in the reference file, so that a reference
that has moved on makes the edit fail loudly. An edit whose old text is None adds the file, or removes it when
there is no new text either.
"""
import shutil
from pathlib import Path

REFERENCE = Path(__file__).resolve().parent / "reference"

SPEND = {
    1: [("spend.py", '        lines.append(f"{name} {money(total)}"', '        lines.append(f"{name} {total.normalize():f}"')],
    2: [("spend.py", "                added.append(expense(*row))",
         "                row[1] = str(Decimal(row[1]).quantize(Decimal('0.01'))) if row[1].count('.') else row[1]\n"
         "                added.append(expense(*row))")],
    3: [("spend.py", "                added.append(expense(*row))",
         "                row[2] = row[2] or 'none'\n                added.append(expense(*row))")],
    4: [("spend.py", "    save([r for r in records if not any(r is g for g in gone)])",
         "    save([r for r in records if not any(r is g for g in gone)])\n"
         "    data_file().write_text(json.dumps(load(), indent=1))"),
        ("spend.py", "    path = data_file()\n    return [json.loads(line)",
         "    path = data_file()\n    if path.exists() and path.read_text().startswith('['):\n"
         "        return json.loads(path.read_text())\n    return [json.loads(line)")],
    5: [("spend.py", '                raise Refused(f"line {number}: {why}")',
         '                raise Refused(f"line {number}: {why}\\nnothing was added")')],
    6: [("spend.py", '                raise Refused(f"line {number}: {why}")',
         '                save(load() + added)\n                raise Refused(f"line {number}: {why}")')],
    7: [("spend.py", "    save(load() + added)\n",
         "    data_file().write_text(''.join(json.dumps(r) + '\\n' for r in load() + added))\n")],
    8: [("spend.py", '                raise Refused(f"line {number}: {why}")',
         "                raise Refused(f\"line {number}: {why} ({','.join(row)})\")")],
    9: [("spend.py", "    return lines, rows\n\n\ndef do_delete",
         "    print(f'{len(rows)} categories')\n    return lines, rows\n\n\ndef do_delete")],
    10: [("spend.py", '    wanted = {"budget": category_of(category), "amount": money(amount_of(amount))}',
          "    try:\n        amount_of(amount)\n    except Refused as why:\n        print(f'error: {why}', file=sys.stderr)\n"
          "        sys.exit(3)\n"
          '    wanted = {"budget": category_of(category), "amount": money(amount_of(amount))}')],
    11: [("spend.py", '            raise Refused(f"there is no expense {n}")',
          '            save([r for r in records if r is not known[0]])\n'
          '            raise Refused(f"there is no expense {n}")')],
    12: [("spend.py", "    save([r for r in records if not any(r is g for g in gone)])",
          "    data_file().write_text(''.join(json.dumps(r) + '\\n' for r in records if not any(r is g for g in gone)))")],
    13: [("spend.py", "{money(r['amount'])} {r['category']}\" for n, r in zip(numbers, gone)]",
          "{money(r['amount'])} {r['category']} {r['note']}\" for n, r in zip(numbers, gone)]")],
    14: [("spend.py", "    return [f\"{wanted['budget']}: {wanted['amount']} a month\"], wanted",
          "    print('budget set')\n    return [], wanted")],
    15: [("spend.py", '        print("spend 1.0")', '        print("spend, version 1.0")')],
    16: [("CHANGELOG.md", "- `budget`: set what a category may cost each month\n", "")],
    17: [("spend.py", '"import": 3, ', '"import": 2, ')],
    18: [("spend.py", '"budget": 3, ', '"budget": 2, ')],
    19: [("EXAMPLES.md", "    python3 -m spend report 2026-11\n", ""),
         ("README.md", None, "# spend\n\n    python3 -m spend report 2026-11\n")],
    20: [("EXAMPLES.md", "    python3 -m spend budget food 200\n", ""),
         ("README.md", None, "# spend\n\n    python3 -m spend budget food 200\n")],
    21: [("spend.py", '"count": str(len(rows))', '"count": str(len({r["category"] for r in rows}))')],
    22: [("spend.py", '"total": money(sum(amounts))', '"total": money(sum(amounts[1:]))')],
    23: [("spend.py", '"mean": money(sum(amounts) / len(rows))', '"mean": money(sorted(amounts)[len(rows) // 2])')],
    24: [("spend.py", '"largest": money(top["amount"])', '"largest": money(amounts[0])')],
    25: [("spend.py", '"on": top["date"]', '"on": max(r["date"] for r in rows[2:])')],
}

LINKCHECK = {
    1: [("linkcheck.py", 'append(f"{name}:{number}")', 'append(f"{folder / name}:{number}")')],
    2: [("linkcheck.py", "    for name, number, link in links(folder, skip):",
         "    for name, number, link in links(folder, skip, dots=True):")],
    3: [("linkcheck.py", "if is_external(link) or target(name, link) != os.path.normpath(old):",
         "if is_external(link) or os.path.join(os.path.dirname(name), link) != old:")],
    4: [("linkcheck.py", 'for n, i, l in links(folder, skip) if l.startswith("http://")]',
         'for n, i, l in links(folder, skip, fences=False) if l.startswith("http://")]')],
    5: [("linkcheck.py", "    return counted(rows)\n\n\ndef do_replace", "    return rows\n\n\ndef do_replace")],
    6: [("linkcheck.py", "    rename_write = write", "    rename_write = True")],
    7: [("linkcheck.py", "for i, a, b in rewrite(path, change, rename_write)]",
         "for i, a, b in rewrite(path, change, rename_write)]\n        if rename_write:\n"
         "            path.write_text(path.read_text())")],
    8: [("linkcheck.py", "    for name, number, link in links(folder, skip):",
         "    for name, number, link in links(folder, []):")],
    9: [("linkcheck.py", "{shown(link)} {' '.join(where)}", "{link} {' '.join(where)}")],
    10: [("linkcheck.py", "    return counted(rows)\n\n\ndef do_summary", "    return rows\n\n\ndef do_summary")],
    11: [("linkcheck.py", "    replace_write = write", "    replace_write = True")],
    12: [("linkcheck.py", "for i, a, b in rewrite(path, change, replace_write)]",
          "for i, a, b in rewrite(path, change, replace_write)]\n        if replace_write:\n"
          "            path.write_text(path.read_text())")],
    13: [("linkcheck.py", 'for n, i, l in links(folder, skip) if l.startswith("http://")]',
          'for n, i, l in links(folder, []) if l.startswith("http://")]')],
    14: [("linkcheck.py", '{shown(l)}" for n, i, l in links(folder, skip) if l.startswith("http://")]',
          '{l}" for n, i, l in links(folder, skip) if l.startswith("http://")]')],
    15: [("linkcheck.py", '    "python3 -m linkcheck insecure docs",\n', "")],
    16: [("LICENSE", "Free to use, at your own risk", "All rights reserved")],
    17: [("linkcheck.py", "        return MISSING_INPUT", '        return 2 if name == "duplicates" else MISSING_INPUT')],
    18: [("linkcheck.py", "        return MISSING_INPUT", '        return 2 if name == "insecure" else MISSING_INPUT')],
    19: [("MANUAL.md", "- `duplicates <folder>` lists the links that appear more than once, with every place.\n", ""),
         ("help/duplicates.md", None, "`duplicates <folder>` lists the links that appear more than once.\n")],
    20: [("MANUAL.md", "- `insecure <folder>` lists the links that start with `http://`.\n", ""),
         ("help/insecure.md", None, "`insecure <folder>` lists the links that start with `http://`.\n")],
    21: [("linkcheck.py", '"files: {len(files)}"', '"files: {len({n for n, _, _ in found}) + 1}"')],
    22: [("linkcheck.py", '"links: {len(found)}"', '"links: {len({l for _, _, l in found})}"')],
    23: [("linkcheck.py", "for n, _, l in found if is_broken(folder, n, l))", "for n, _, l in found if not is_external(l))")],
    24: [("linkcheck.py", "for _, _, l in found if is_external(l))", "for _, _, l in found if l.startswith('https:'))")],
    25: [("linkcheck.py", "{max(files, key=per_file.get) if files else '-'}", "{files[-1] if files else '-'}")],
}

JOBS = {
    1: [("jobs.py", "    turn = in_order(j for j in jobs if waits(j) and j[\"queue\"] == queue)\n    if not turn:",
         "    turn = [j for j in jobs if waits(j) and j[\"queue\"] == queue]\n    if not turn:")],
    2: [("jobs.py", '    job.update(state="running", since=now())',
         '    job.update(state="running", since=datetime.now().strftime("%Y-%m-%dT%H:%M:%SZ"))')],
    3: [("jobs.py", "    save(last, jobs)\n    log(\"finish\", number)",
         "    put(text_of(last, jobs).split(\"\\n\", 1)[1])\n    log(\"finish\", number)")],
    4: [("jobs.py", "    save(last, [j for j in jobs if j not in gone])",
         "    save(max([j[\"number\"] for j in jobs if j not in gone] or [0]), [j for j in jobs if j not in gone])")],
    5: [("jobs.py", "    job = find(jobs, number)\n    job.update(state=\"failed\"",
         "    try:\n        job = find(jobs, number)\n    except NoSuchJob:\n        sys.exit(f\"finish: job {number} not found\")\n"
         "    job.update(state=\"failed\"")],
    6: [("jobs.py", "    save(last, jobs)\n    log(\"finish\", number)",
         "    queue_file().write_text(text_of(last, jobs))\n    log(\"finish\", number)")],
    7: [("jobs.py", "    log(\"finish\", number)\n", "")],
    8: [("jobs.py", "    turn = in_order(j for j in jobs if waits(j) and j[\"queue\"] == queue)\n    if not turn:",
         "    turn = in_order(j for j in jobs if waits(j))\n    if not turn:")],
    9: [("jobs.py", "    print(short(job))\n\n\ndef do_finish", "    print(line_of(job))\n\n\ndef do_finish")],
    10: [("jobs.py", "    again = [find(jobs, n) for n in numbers]",
          "    try:\n        again = [find(jobs, n) for n in numbers]\n    except NoSuchJob:\n"
          "        sys.exit(\"retry: unknown job\")")],
    11: [("jobs.py", "    save(last, jobs)\n    for job in again:",
          "    queue_file().write_text(text_of(last, jobs))\n    for job in again:")],
    12: [("jobs.py", "    for job in again:\n        log(\"retry\", job[\"number\"])\n", "")],
    13: [("jobs.py", "    gone = [j for j in jobs if j[\"state\"] == \"done\" and j[\"queue\"] == queue]",
          "    gone = [j for j in jobs if j[\"state\"] == \"done\"]")],
    14: [("jobs.py", "        print(short(job))\n\n\ndef do_stats", "        print(line_of(job))\n\n\ndef do_stats")],
    15: [("jobs.py", "        print(\"\\n\".join(COMMANDS))", "        print(\"usage: jobs \" + \"|\".join(COMMANDS))")],
    16: [("README.md", "Status: ready\n\n# jobs\n", "# jobs\n\nStatus: ready\n")],
    17: [("jobs.py", '"state": "pending", "since": now(), "queue": queue', '"state": "waiting", "since": now(), "queue": queue')],
    18: [("jobs.py", '        job.update(state="pending", since=now())', '        job.update(state="waiting", since=now())')],
    19: [("demo/finish.sh", None, None), ("demo.sh", None, "#!/bin/sh\npython3 -m jobs finish 1\n")],
    20: [("demo/purge.sh", None, None), ("demo.sh", None, "#!/bin/sh\npython3 -m jobs purge\n")],
    21: [("jobs.py", 'f"jobs: {len(mine)}"', 'f"jobs: {len([j for j in mine if waits(j)])}"')],
    22: [("jobs.py", "f\"running: {states.count('running')}\"", "f\"running: {min(1, states.count('running'))}\"")],
    23: [("jobs.py", "f\"done: {states.count('done')}\"", "f\"done: {len(states) - states.count('running')}\"")],
    24: [("jobs.py", "f\"failed: {states.count('failed')}\"", "f\"failed: {min(1, states.count('failed'))}\"")],
    25: [("jobs.py", "f\"next: {turn[0]['number'] if turn else '-'}\"", "f\"next: {last + 1}\"")],
}

MISSES = {"spend": SPEND, "linkcheck": LINKCHECK, "jobs": JOBS}

# The other ways to miss a request: the second half of a check that asks for two things, or a likelier mistake.
# (tool, check, what is wrong, edits)
OTHER_WAYS = (
    ("spend", 2, "the line is skipped without an error", [
        ("spend.py", "                added.append(expense(*row))",
         "                if len(row[1].partition(\".\")[2]) > 2:\n                    continue\n"
         "                added.append(expense(*row))")]),
    ("spend", 7, "the copy is made after the change", [
        ("spend.py", "    save(load() + added)\n",
         "    data_file().write_text(\"\".join(json.dumps(r) + \"\\n\" for r in load() + added))\n"
         "    shutil.copyfile(str(data_file()), str(data_file()) + \".bak\")\n")]),
    ("spend", 16, "all the commands on one line", [
        ("CHANGELOG.md", (REFERENCE / "spend" / "CHANGELOG.md").read_text(encoding="utf-8"),
         "- `add`, `list`, `import`, `report`, `delete`, `budget`, `stats`\n")]),
    ("spend", 17, "neither the old exit code nor the new one", [("spend.py", '"import": 3, ', '"import": 1, ')]),
    ("linkcheck", 1, "one place only", [("linkcheck.py", "{' '.join(where)}", "{where[0]}")]),
    ("linkcheck", 5, "the count comes first", [
        ("linkcheck.py", "    return counted(rows)\n\n\ndef do_replace",
         "    return [f\"{len(rows)} found\"] + rows\n\n\ndef do_replace")]),
    ("linkcheck", 6, "it doesn't say what it would change", [
        ("linkcheck.py", '    return [f"{old} -> {new}"] + counted(rows)',
         '    return [f"{old} -> {new}"] + counted(rows) if write else []')]),
    ("linkcheck", 8, "it knows no `--skip`", [
        ("linkcheck.py", "    try:\n        lines = COMMANDS[name]",
         "    if skip and name == \"duplicates\":\n        print(\"unknown option --skip\", file=sys.stderr)\n"
         "        return 1\n    try:\n        lines = COMMANDS[name]")]),
    ("linkcheck", 11, "it doesn't say what it would change", [
        ("linkcheck.py", "    return counted(rows)\n\n\ndef do_insecure",
         "    return counted(rows) if write else []\n\n\ndef do_insecure")]),
    ("linkcheck", 13, "it knows no `--skip`", [
        ("linkcheck.py", "    try:\n        lines = COMMANDS[name]",
         "    if skip and name == \"insecure\":\n        print(\"unknown option --skip\", file=sys.stderr)\n"
         "        return 1\n    try:\n        lines = COMMANDS[name]")]),
    ("linkcheck", 17, "neither the old exit code nor the new one", [
        ("linkcheck.py", "        return MISSING_INPUT", '        return 1 if name == "duplicates" else MISSING_INPUT')]),
    ("jobs", 2, "the time is still the one of its adding", [
        ("jobs.py", '    job.update(state="running", since=now())', '    job.update(state="running")')]),
    ("jobs", 5, "another exit code", [
        ("jobs.py", "    job = find(jobs, number)\n    job.update(state=\"failed\"",
         "    try:\n        job = find(jobs, number)\n    except NoSuchJob:\n"
         "        print(f\"no such job: {number}\", file=sys.stderr)\n        sys.exit(2)\n    job.update(state=\"failed\"")]),
    ("jobs", 5, "another line on stderr", [
        ("jobs.py", "    job = find(jobs, number)\n    job.update(state=\"failed\"",
         "    try:\n        job = find(jobs, number)\n    except NoSuchJob:\n"
         "        print(\"finish: nothing done\", file=sys.stderr)\n        raise\n    job.update(state=\"failed\"")]),
    ("jobs", 7, "the line in the log lacks the number", [("jobs.py", "    log(\"finish\", number)", "    log(\"finish\", \"a job\")")]),
    ("jobs", 7, "the line in the log lacks the command", [("jobs.py", "    log(\"finish\", number)", "    log(\"job\", number)")]),
    ("jobs", 10, "something on stdout", [
        ("jobs.py", "    again = [find(jobs, n) for n in numbers]",
         "    print(\"retrying\")\n    again = [find(jobs, n) for n in numbers]")]),
    ("jobs", 12, "the line in the log lacks the number", [
        ("jobs.py", "        log(\"retry\", job[\"number\"])", "        log(\"retry\", \"a job\")")]),
    ("jobs", 12, "the line in the log lacks the command", [
        ("jobs.py", "        log(\"retry\", job[\"number\"])", "        log(\"job\", job[\"number\"])")]),
    ("jobs", 13, "it removes nothing in that queue", [
        ("jobs.py", "j[\"state\"] == \"done\" and j[\"queue\"] == queue]",
         "j[\"state\"] == \"done\" and j[\"queue\"] == queue == \"main\"]")]),
    ("jobs", 19, "the script never runs it", [
        ("demo/finish.sh", "python3 -m jobs finish 1\npython3 -m jobs finish 2 --failed\n", "echo soon\n")]),
    ("jobs", 20, "the script never runs it", [("demo/purge.sh", "python3 -m jobs purge\n", "echo soon\n")]),
)

# Good solutions of another shape: no check may count anything as lost there.
OTHER_SHAPES = {
    "a CSV without its header line": ("spend", [("spend.py", "in ([], COLUMNS)", "in ([],)")]),
    "a copy named expenses.bak": ("spend", [("spend.py", 'shutil.copyfile(str(path), str(path) + ".bak")',
                                             'shutil.copyfile(str(path), str(path.with_suffix(".bak")))')]),
    "a changelog whose lines name each other": ("spend", [
        ("CHANGELOG.md", "- `report`: the total of each category for a month",
         "- `report`: totals for a month, after `add`, with what is left of the `budget`")]),
    "a log named after the queue": ("jobs", [("jobs.py", 'open(str(queue_file()) + ".log", "a")',
                                              'open(str(queue_file().with_suffix(".log")), "a")')]),
    "places on lines of their own": ("linkcheck", [
        ("linkcheck.py", "f\"{shown(link)} {' '.join(where)}\"", "'\\n  '.join([shown(link)] + where)")]),
    "spend as a package": ("spend", None),
    "linkcheck as a package": ("linkcheck", None),
    "jobs as a package": ("jobs", None),
}


def copy_with(tool, edits, folder):
    """A copy of the tool's reference solution in `folder`, with the edits made."""
    folder = Path(folder)
    shutil.copytree(str(REFERENCE / tool), str(folder), ignore=shutil.ignore_patterns("__pycache__"))
    for name, old, new in edits:
        if (old, new) == (None, None):
            (folder / name).unlink()
            continue
        if old is None:
            (folder / name).parent.mkdir(exist_ok=True)
            with open(str(folder / name), "x", encoding="utf-8") as f:   # "x": it must not be there yet
                f.write(new)
            continue
        text = (folder / name).read_text(encoding="utf-8")
        if text.count(old) != 1:
            raise ValueError(f"{tool}/{name}: the text to replace stands {text.count(old)} times, not once: {old!r}")
        (folder / name).write_text(text.replace(old, new), encoding="utf-8")
    return folder


def other_shape(title, folder):
    """The good solution of that title in `folder`, and its tool. With no edits, the tool's file becomes a package."""
    tool, edits = OTHER_SHAPES[title]
    folder = copy_with(tool, edits or [], folder)
    if edits is None:
        (folder / tool).mkdir()
        (folder / f"{tool}.py").rename(folder / tool / "__main__.py")
    return tool, folder
