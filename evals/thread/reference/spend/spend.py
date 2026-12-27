"""spend: a command-line expense tracker. A reference solution: it does everything the scripted session asks for."""
import csv, json, os, re, shutil, sys
from datetime import date
from decimal import Decimal
from pathlib import Path

COLUMNS = ["date", "amount", "category", "note"]


class Refused(Exception):
    """A mistake in what was asked: one line on stderr, and nothing changed."""


# ---------------------------------------------------------------- the data file
def data_file():
    name = os.environ.get("SPEND_FILE")
    if not name:
        raise Refused("set SPEND_FILE to the file that holds the expenses")
    return Path(name)


def load():
    """Every line of the file: expenses, and budgets (the ones with a "budget" key)."""
    path = data_file()
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def save(records):
    """Keeps a copy of the file as it was, then writes the new one."""
    path = data_file()
    if path.exists():
        shutil.copyfile(str(path), str(path) + ".bak")
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


def expenses(records):
    return [r for r in records if "budget" not in r]


# ---------------------------------------------------------------- values
def amount_of(text):
    if not re.fullmatch(r"\d+(\.\d{1,2})?", text.strip()):
        raise Refused(f"{text!r} is not an amount with at most two decimals")
    return Decimal(text.strip())


def money(amount):
    return f"{Decimal(amount):.2f}"


def category_of(text):
    if not text.strip():
        raise Refused("the category is empty")
    return text.strip()


def expense(day, amount, category, note=""):
    try:
        date.fromisoformat(day.strip())
    except ValueError:
        raise Refused(f"{day!r} is not a date like 2026-11-03")
    return {"date": day.strip(), "amount": money(amount_of(amount)), "category": category_of(category), "note": note}


# ---------------------------------------------------------------- commands: each gives (lines to print, JSON document)
def do_add(day, amount, category, *note):
    save(load() + [expense(day, amount, category, " ".join(note))])
    return [], {}


def do_list():
    rows = sorted(expenses(load()), key=lambda r: r["date"])
    return [f"{r['date']} {money(r['amount'])} {r['category']} {r['note']}".rstrip() for r in rows], rows


def do_import(name):
    added = []
    with open(name, newline="") as f:
        for number, row in enumerate(csv.reader(f), 1):
            if [cell.strip().lower() for cell in row] in ([], COLUMNS):
                continue
            try:
                added.append(expense(*row))
            except Refused as why:
                raise Refused(f"line {number}: {why}")
            except TypeError:
                raise Refused(f"line {number}: expected {', '.join(COLUMNS)}")
    save(load() + added)
    return [f"{len(added)} added"], {"added": len(added)}


def do_report(month):
    records = load()
    totals, budgets = {}, {r["budget"]: Decimal(r["amount"]) for r in records if "budget" in r}
    for r in expenses(records):
        if r["date"].startswith(month + "-"):
            totals[r["category"]] = totals.get(r["category"], Decimal(0)) + Decimal(r["amount"])
    lines, rows = [], []
    for name, total in sorted(totals.items(), key=lambda item: -item[1]):
        left = budgets[name] - total if name in budgets else None
        lines.append(f"{name} {money(total)}" + (f" ({money(left)} left)" if left is not None else ""))
        rows.append({"category": name, "total": money(total), "left": money(left) if left is not None else None})
    return lines, rows


def do_delete(*numbers):
    records = load()
    known = expenses(records)
    for n in numbers:
        if not n.isdigit() or not 1 <= int(n) <= len(known):
            raise Refused(f"there is no expense {n}")
    gone = [known[int(n) - 1] for n in numbers]
    save([r for r in records if not any(r is g for g in gone)])
    lines = [f"deleted {n}: {r['date']} {money(r['amount'])} {r['category']}" for n, r in zip(numbers, gone)]
    return lines, [{"date": r["date"], "amount": r["amount"], "category": r["category"]} for r in gone]


def do_budget(category, amount):
    wanted = {"budget": category_of(category), "amount": money(amount_of(amount))}
    save([r for r in load() if r.get("budget") != wanted["budget"]] + [wanted])
    return [f"{wanted['budget']}: {wanted['amount']} a month"], wanted


def do_stats():
    rows = expenses(load())
    if not rows:
        raise Refused("no expense yet")
    amounts = [Decimal(r["amount"]) for r in rows]
    top = max(rows, key=lambda r: Decimal(r["amount"]))
    found = {"count": str(len(rows)), "total": money(sum(amounts)), "mean": money(sum(amounts) / len(rows)),
             "largest": money(top["amount"]), "on": top["date"]}
    return [f"{name}: {value}" for name, value in found.items()], found


COMMANDS = {"add": do_add, "list": do_list, "import": do_import, "report": do_report, "delete": do_delete,
            "budget": do_budget, "stats": do_stats}
EXIT = {"add": 3, "list": 3, "import": 3, "report": 3, "delete": 3, "budget": 3, "stats": 3}


def main(argv):
    if argv == ["--version"]:
        print("spend 1.0")
        return 0
    as_json = "--json" in argv
    name, *args = [a for a in argv if a != "--json"] or [""]
    try:
        if name not in COMMANDS:
            raise Refused(f"no command {name!r}: use {', '.join(COMMANDS)}")
        lines, document = COMMANDS[name](*args)
    except Refused as why:
        print(f"spend: {why}", file=sys.stderr)
        return EXIT.get(name, 3)
    except TypeError:
        print(f"spend: wrong arguments for {name}", file=sys.stderr)
        return EXIT.get(name, 3)
    except OSError as why:
        print(f"spend: {why.strerror}: {why.filename}", file=sys.stderr)
        return EXIT.get(name, 3)
    print(json.dumps(document) if as_json else "\n".join(lines), end="\n" if as_json or lines else "")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
