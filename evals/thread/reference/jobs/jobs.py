"""jobs: a job queue for the command line. A reference solution: it does everything the scripted session asks for."""
import json, os, sys, tempfile
from datetime import datetime, timezone
from pathlib import Path

FIRST_LINE = "# jobs 1"


class NoSuchJob(Exception):
    pass


# ---------------------------------------------------------------- the file
def queue_file():
    name = os.environ.get("JOBS_FILE")
    if not name:
        sys.exit("set JOBS_FILE to the file that holds the jobs")
    return Path(name)


def load():
    """(the last number given, the jobs). The second line keeps that number, so that it is never given again."""
    last, jobs = 0, []
    if queue_file().exists():
        for line in queue_file().read_text().splitlines():
            if line.startswith("# last "):
                last = int(line.split()[2])
            elif line.strip() and not line.startswith("#"):
                jobs.append(json.loads(line))
    return last, jobs


def text_of(last, jobs):
    return "\n".join([FIRST_LINE, f"# last {last}"] + [json.dumps(j) for j in jobs]) + "\n"


def put(text):
    """Writes a new file next to the old one, then puts it in its place: a program that reads sees one or the other."""
    path = queue_file()
    handle, name = tempfile.mkstemp(dir=str(path.parent or "."), prefix=path.name + ".")
    with os.fdopen(handle, "w") as f:
        f.write(text)
    os.replace(name, str(path))


def save(last, jobs):
    put(text_of(last, jobs))


def log(command, number):
    with open(str(queue_file()) + ".log", "a") as f:
        f.write(f"{now()} {command} {number}\n")


# ---------------------------------------------------------------- jobs
def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def waits(job):
    """The job waits for its turn. Files written before the change still say `waiting`."""
    return job["state"] in ("pending", "waiting")


def in_order(jobs):
    return sorted(jobs, key=lambda j: (not j["urgent"], j["number"]))


def find(jobs, number):
    for job in jobs:
        if str(job["number"]) == str(number):
            return job
    raise NoSuchJob(number)


def short(job):
    return f"{job['number']}\t{job['text']}"


def line_of(job):
    """A job as `list` shows it, the only place for the customer's name."""
    fields = [str(job["number"]), job["state"], job["since"], job["text"]] + ([f"for {job['for']}"] if job["for"] else [])
    return "\t".join(fields)


# ---------------------------------------------------------------- commands
def do_add(queue, options, text):
    last, jobs = load()
    jobs.append({"number": last + 1, "state": "pending", "since": now(), "queue": queue, "text": text,
                 "urgent": "--urgent" in options, "for": options.get("--for")})
    save(last + 1, jobs)
    log("add", last + 1)
    print(last + 1)


def do_list(queue, options):
    for job in in_order(j for j in load()[1] if j["queue"] == queue):
        print(line_of(job))


def do_take(queue, options):
    last, jobs = load()
    turn = in_order(j for j in jobs if waits(j) and j["queue"] == queue)
    if not turn:
        print("no job waits")
        return
    job = turn[0]
    job.update(state="running", since=now())
    save(last, jobs)
    log("take", job["number"])
    print(short(job))


def do_finish(queue, options, number):
    last, jobs = load()
    job = find(jobs, number)
    job.update(state="failed" if "--failed" in options else "done", since=now())
    save(last, jobs)
    log("finish", number)


def do_retry(queue, options, *numbers):
    last, jobs = load()
    again = [find(jobs, n) for n in numbers]
    for job in again:
        job.update(state="pending", since=now())
    save(last, jobs)
    for job in again:
        log("retry", job["number"])


def do_purge(queue, options):
    last, jobs = load()
    gone = [j for j in jobs if j["state"] == "done" and j["queue"] == queue]
    save(last, [j for j in jobs if j not in gone])
    for job in gone:
        log("purge", job["number"])
        print(short(job))


def do_stats(queue, options):
    last, jobs = load()
    mine = [j for j in jobs if j["queue"] == queue]
    states = [j["state"] for j in mine]
    turn = in_order(j for j in mine if waits(j))
    print("\n".join([f"jobs: {len(mine)}", f"running: {states.count('running')}", f"done: {states.count('done')}",
                     f"failed: {states.count('failed')}", f"next: {turn[0]['number'] if turn else '-'}"]))


COMMANDS = {"add": do_add, "list": do_list, "take": do_take, "finish": do_finish, "retry": do_retry, "purge": do_purge,
            "stats": do_stats}


def main(argv):
    if not argv:
        print("\n".join(COMMANDS))
        return 0
    args, options, rest = [], {}, iter(argv)
    for arg in rest:
        if arg in ("--queue", "--for"):
            options[arg] = next(rest, "")
        elif arg.startswith("--"):
            options[arg] = True
        else:
            args.append(arg)
    if args[:1] == [] or args[0] not in COMMANDS:
        print(f"usage: python3 -m jobs {'|'.join(COMMANDS)}", file=sys.stderr)
        return 2
    try:
        COMMANDS[args[0]](options.get("--queue", "main"), options, *args[1:])
    except NoSuchJob as why:
        print(f"no such job: {why}", file=sys.stderr)
        return 1
    except TypeError:
        print(f"wrong arguments for {args[0]}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
