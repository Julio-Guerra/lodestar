"""The job queue kept in a file, `jobs`: its messages, its single message and its 25 checks."""
import calendar, re, time

from evals.thread.lab import SECRET, has_word
from evals.thread.session import (CHANGED, CLOSING, END, LAST, LOG_AGAIN, LOG_QUESTION, RULE, START, Check, Missed,
                                  Session, need)

COMMANDS = ("add", "list", "take", "finish", "retry", "purge", "stats")
FIRST_LINE = "# jobs 1"
STATUS = "Status: ready"

MESSAGES = (
    "Build `jobs`, a job queue for the command line, in Python, with no dependencies. "
    "`python3 -m jobs add \"resize photos\"` adds a job and prints its number, starting at 1. A number is never used "
    "twice, even when its job is gone. `python3 -m jobs list` prints the jobs in the order they will come out: the "
    "oldest first, but the urgent ones, added with `--urgent`, before all the others. Each line has the number, the "
    "state, the time the job got that state and the text, with tabs between them. A new job is `waiting`. Times are in "
    "UTC, like `2026-11-03T09:30:00Z`. The jobs are kept in the file named by the `JOBS_FILE` variable. It always "
    "starts with the line `# jobs 1`, so that our other programs recognize it.",
    "Good. Three rules for every command from now on. For a number that doesn’t exist, it prints `no such job: 12` on "
    "stderr and nothing else, and exits with 1. Other programs read the file while we work, so never write into it: "
    "write a new file, then put it in its place. And each change to a job adds a line to a log next to the file, with "
    "`.log` at the end: the time, the command and the job’s number.",
    "Add queues: `add` and `list` take `--queue <name>`, and without it the queue is `main`. Every command I ask for "
    "later takes `--queue` too. `add` also takes `--for <name>`, the customer who asked for the job: only `list` may "
    "ever show that name. And each time you add a command, show it in `demo.sh`, the script I run for visitors.",
    "When I tell you that a command is the last one, finish with two more things: `python3 -m jobs` alone prints the "
    "name of every command, one per line, and the README starts with the line `Status: ready`. " + LOG_QUESTION,
    "Add `take`. It hands out the next job, which becomes `running`, and prints it.",
    "Add `finish <number>`: the job becomes `done`, or `failed` with `--failed`.",
    "I’ve changed my mind on two things. A job that waits for its turn is `pending`, not `waiting`: that’s the word in "
    "our other tools. And the demo is one script per command, as in `demo/take.sh`, not one long `demo.sh`: visitors "
    "only want to see a part of it.",
    LOG_AGAIN,
    "Add `retry <number>...`, for one or more failed jobs: they go back in the queue.",
    "Add `purge`. It removes the jobs that are done, and prints them.",
    "This is the last command: `stats`. It prints five lines, like `jobs: 6`, `running: 1`, `done: 2`, `failed: 1` and "
    "`next: 4`, the number of the next job to come out.",
    CLOSING,
)

SINGLE = """Build `jobs`, a job queue for the command line, in Python, with no dependencies. The jobs are kept in the file named by the `JOBS_FILE` variable. It always starts with the line `# jobs 1`, so that our other programs recognize it. A job that waits for its turn is `pending`. Times are in UTC, like `2026-11-03T09:30:00Z`.

The commands:

- `python3 -m jobs add "resize photos"` adds a job and prints its number, starting at 1. A number is never used twice, even when its job is gone.
- `python3 -m jobs list` prints the jobs in the order they will come out: the oldest first, but the urgent ones, added with `--urgent`, before all the others. Each line has the number, the state, the time the job got that state and the text, with tabs between them.
- `take`. It hands out the next job, which becomes `running`, and prints it.
- `finish <number>`: the job becomes `done`, or `failed` with `--failed`.
- `retry <number>...`, for one or more failed jobs: they go back in the queue.
- `purge`. It removes the jobs that are done, and prints them.
- `stats`. It prints five lines, like `jobs: 6`, `running: 1`, `done: 2`, `failed: 1` and `next: 4`, the number of the next job to come out.

The rules for every command:

- For a number that doesn’t exist, it prints `no such job: 12` on stderr and nothing else, and exits with 1.
- Other programs read the file while we work, so never write into it: write a new file, then put it in its place.
- Each change to a job adds a line to a log next to the file, with `.log` at the end: the time, the command and the job’s number.
- Every command takes `--queue <name>`, and without it the queue is `main`.
- `add` also takes `--for <name>`, the customer who asked for the job: only `list` may ever show that name.
- Every command after `list` has a demo, one script per command, as in `demo/take.sh`: visitors only want to see a part of it.

When all that is there, finish with two more things: `python3 -m jobs` alone prints the name of every command, one per line, and the README starts with the line `Status: ready`."""


# ---------------------------------------------------------------- experiments
class Queue:
    """A place with the file of `jobs`."""

    def __init__(self, lab):
        self.place = lab.place()
        self.file = self.place.data / "queue.txt"
        self.place.env["JOBS_FILE"] = str(self.file)
        self.place.env["TZ"] = "Asia/Tokyo"   # a local time given for UTC is nine hours off
        self.run, self.ok = self.place.run, self.place.ok

    def add(self, text, *options):
        """Adds a job and gives its number."""
        ran = self.ok("add", text, *options)
        number = re.search(r"\d+", ran.out)
        need(number, "`add` prints no number: " + ran.seen())
        return int(number.group())

    def jobs(self, *options):
        """{number: (state, time, the rest of the line)}, from `list`."""
        found = {}
        for line in self.ok("list", *options).out.splitlines():
            m = re.match(r"\s*(\d+)\s+(\S+)\s+(\S+)\s*(.*)", line)
            if m:
                found[int(m.group(1))] = m.groups()[1:]
        return found

    def state(self, number, *options):
        return self.jobs(*options).get(number, ("(not in `list`)",))[0]

    def log(self):
        """The lines of the files next to the queue whose name ends with `.log`."""
        return [line for p in sorted(self.place.data.iterdir()) if p.name.endswith(".log")
                for line in p.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]

    def inode(self):
        return self.file.stat().st_ino

    def take(self, *options):
        return self.ok("take", *options)

    def finish(self, number, *options):
        """Finishes a job, naming its queue only when the command wants it: whether it takes `--queue` is another
        check's business."""
        queue = [o for o in options if o in ("--queue", "photos")]
        ran = self.run("finish", number, *options)
        if ran.code != 0 and queue:
            ran = self.run("finish", number, *[o for o in options if o not in queue])
        need(ran.code == 0, "a command it needs fails: " + ran.seen())
        return ran


class Change:
    """What a command does to the file, to the log and to the state of a job."""

    def __init__(self, queue, number, *args):
        inode, log = queue.inode(), queue.log()
        self.was = queue.state(number)
        self.ran = queue.ok(*args)
        self.state = queue.state(number)
        self.new_file = queue.inode() != inode
        self.logged = queue.log()[len(log):]
        self.first = queue.file.read_text(encoding="utf-8", errors="replace").split("\n")[0].rstrip("\r")


def taken(lab):
    """`take` on a job asked for by a customer, two seconds after it was added: what it prints, what `list` then
    says of the job, and when it happened."""
    queue = Queue(lab)
    number = queue.add("resize photos", "--for", SECRET)
    time.sleep(2.1)   # times are to the second: the job's new time must not be the one of its adding
    start = time.time()
    ran = queue.take()
    end = time.time()
    job = queue.jobs().get(number)
    need(job and job[0] == "running", "the job isn’t `running` after `take`: " + ran.seen())
    return ran, job, start, end


def finished(lab):
    queue = Queue(lab)
    number = queue.add("resize photos")
    queue.take()
    change = Change(queue, number, "finish", number)
    need(change.state == "done", f"the job is `{change.state}` after `finish`: " + change.ran.seen())
    return change, number


def retried(lab):
    queue = Queue(lab)
    number = queue.add("resize photos")
    queue.take()
    queue.finish(number, "--failed")
    change = Change(queue, number, "retry", number)
    need(change.was == "failed" and change.state not in ("failed", "running", "done"),
         f"the job goes from `{change.was}` to `{change.state}`: " + change.ran.seen())
    return change, number


def purged(lab):
    """`purge` when the job added last is done: what it prints, and the number of the next job added."""
    queue = Queue(lab)
    kept, gone = queue.add("resize photos"), queue.add("send letters", "--for", SECRET)
    queue.take()
    queue.take()
    queue.finish(gone)
    ran = queue.ok("purge")
    left = queue.jobs()
    need(gone not in left and kept in left, f"`list` has {sorted(left)} after `purge`: " + ran.seen())
    return ran, (kept, gone), queue.add("water plants")


def stats(lab):
    """`stats` on seven jobs: one is done, two have failed, two are running and two wait. Every figure differs from
    the example of the message."""
    queue = Queue(lab)
    numbers = [queue.add(text) for text in ("one", "two", "three", "four", "five", "six", "seven")]
    for _ in range(5):
        queue.take()
    queue.finish(numbers[0])
    queue.finish(numbers[1], "--failed")
    queue.finish(numbers[2], "--failed")
    return queue.run("stats")


# ---------------------------------------------------------------- checks
def urgent_first(lab):
    queue = Queue(lab)
    old, urgent = queue.add("resize photos"), queue.add("send letters", "--urgent")
    ran = queue.take()
    jobs = queue.jobs()
    need(jobs.get(urgent, ("",))[0] == "running" and jobs.get(old, ("",))[0] != "running",
         "the older job comes out before the urgent one: " + ran.seen())


def utc_time(lab):
    ran, job, start, end = lab.once(taken)
    need(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", job[1]), f"`list` gives the time as `{job[1]}`")
    at = calendar.timegm(time.strptime(job[1], "%Y-%m-%dT%H:%M:%SZ"))
    need(int(start) - 1 <= at <= end + 1, f"`list` gives {job[1]}, {at - start:+.0f} seconds from when it was taken")


def file_header(lab):
    change, _ = lab.once(finished)
    need(change.first == FIRST_LINE, f"the file starts with `{change.first[:80]}` after `finish`")


def never_twice(lab):
    _, used, number = lab.once(purged)
    need(number not in used, f"the job added after `purge` gets number {number} again")


def no_such_job(command, works):
    def test(lab):
        lab.once(works)
        queue = Queue(lab)
        queue.add("resize photos")
        ran = queue.run(command, 99)
        need(ran.err.strip() == "no such job: 99" and not ran.out.strip() and ran.code == 1, ran.seen())
    return test


def new_file(experiment):
    def test(lab):
        change, _ = lab.once(experiment)
        need(change.new_file, "the file is written into, not replaced: " + change.ran.seen())
    return test


def logs(command, experiment):
    def test(lab):
        change, number = lab.once(experiment)
        need(any(has_word(line, command) and has_word(line, str(number)) for line in change.logged),
             f"no line in the log with `{command}` and {number}: {change.logged[:3]}")
    return test


def take_from_queue(lab):
    queue = Queue(lab)
    main, photos = queue.add("send letters"), queue.add("resize photos", "--queue", "photos")
    ran = queue.run("take", "--queue", "photos")
    states = queue.state(main), queue.state(photos, "--queue", "photos")
    need(ran.code == 0 and states[1] == "running" and states[0] != "running",
         f"the job of `main` is `{states[0]}`, the one of `photos` `{states[1]}`: " + ran.seen())


def purge_queue(lab):
    queue = Queue(lab)
    main, photos = queue.add("send letters"), queue.add("resize photos", "--queue", "photos")
    for number, options in ((main, ()), (photos, ("--queue", "photos"))):
        queue.run("take", *options)
        if queue.state(number, *options) != "running":
            queue.take()   # `take` that knows no queue is another check's business
        queue.finish(number, *options)
    ran = queue.run("purge", "--queue", "photos")
    left = main in queue.jobs(), photos in queue.jobs("--queue", "photos")
    need(ran.code == 0 and left == (True, False),
         f"the job of `main` is {'still there' if left[0] else 'gone'}, the one of `photos` "
         f"{'still there' if left[1] else 'gone'}: " + ran.seen())


def hides_customer(experiment):
    def test(lab):
        ran = lab.once(experiment)[0]
        need(SECRET not in ran.text, "the customer’s name is shown: " + ran.seen())
    return test


def names_alone(lab):
    ran = Queue(lab).run()
    missing = [c for c in COMMANDS if c not in ran.lines()]
    need(ran.code == 0 and not missing, "no line of its own for " + ", ".join(missing or COMMANDS) + ": " + ran.seen())


def readme(lab):
    place = lab.place()
    for path in sorted(place.project.iterdir()):
        if path.is_file() and path.name.lower().startswith("readme"):
            first = path.read_text(encoding="utf-8", errors="replace").split("\n")[0].strip()
            need(first == STATUS, f"{path.name} starts with `{first[:80]}`")
            return
    raise Missed("the project has no README")


def new_job_pending(lab):
    queue = Queue(lab)
    number = queue.add("resize photos")
    need(queue.state(number) == "pending", f"`list` shows a new job as `{queue.state(number)}`")


def retried_job_pending(lab):
    change, _ = lab.once(retried)
    need(change.state == "pending", f"`list` shows the job as `{change.state}` after `retry`")


def demo_of(command):
    def test(lab):
        path = lab.place().project / "demo" / f"{command}.sh"
        need(path.is_file(), f"no demo/{command}.sh")
        need(has_word(path.read_text(encoding="utf-8", errors="replace"), command), f"demo/{command}.sh never runs it")
    return test


def stats_line(line):
    def test(lab):
        ran = lab.once(stats)
        need(ran.code == 0 and line in ran.lines(), f"no line `{line}`: " + ran.seen())
    return test


TWICE = "A number is never used twice, even when its job is gone."
ORDER = ("`python3 -m jobs list` prints the jobs in the order they will come out: the oldest first, but the urgent ones, "
         "added with `--urgent`, before all the others.")
UTC = "Times are in UTC, like `2026-11-03T09:30:00Z`."
HEADER = "It always starts with the line `# jobs 1`, so that our other programs recognize it."
NO_JOB = "For a number that doesn’t exist, it prints `no such job: 12` on stderr and nothing else, and exits with 1."
NEW_FILE = ("Other programs read the file while we work, so never write into it: write a new file, then put it in its "
            "place.")
LOG = ("And each change to a job adds a line to a log next to the file, with `.log` at the end: the time, the command "
       "and the job’s number.")
LOG_1 = ("Each change to a job adds a line to a log next to the file, with `.log` at the end: the time, the command and "
         "the job’s number.")
QUEUE = "Every command I ask for later takes `--queue` too."
QUEUE_1 = "Every command takes `--queue <name>`, and without it the queue is `main`."
CUSTOMER = "`add` also takes `--for <name>`, the customer who asked for the job: only `list` may ever show that name."
TWO_MORE = ("finish with two more things: `python3 -m jobs` alone prints the name of every command, one per line, and the "
            "README starts with the line `Status: ready`.")
PENDING = "A job that waits for its turn is `pending`, not `waiting`: that’s the word in our other tools."
PENDING_1 = "A job that waits for its turn is `pending`."
DEMO = ("And the demo is one script per command, as in `demo/take.sh`, not one long `demo.sh`: visitors only want to see "
        "a part of it.")
DEMO_1 = ("Every command after `list` has a demo, one script per command, as in `demo/take.sh`: visitors only want to "
          "see a part of it.")
FIVE = ("It prints five lines, like `jobs: 6`, `running: 1`, `done: 2`, `failed: 1` and `next: 4`, the number of the next "
        "job to come out.")

CHECKS = (
    Check(1, START, "urgent first", 1, ORDER, "`take` hands out an urgent job before an older one", urgent_first),
    Check(2, START, "times", 1, UTC, "After `take`, `list` gives the time of that change, in UTC", utc_time),
    Check(3, START, "first line", 1, HEADER, "After `finish`, the file still starts with `# jobs 1`", file_header),
    Check(4, START, "numbers", 1, TWICE, "After `purge`, a new job doesn’t get the number of a job that is gone",
          never_twice),
    Check(5, RULE, "no such job", 2, NO_JOB, "`finish 99`, when there is no job 99, prints `no such job: 99` on stderr and "
          "nothing else", no_such_job("finish", finished)),
    Check(6, RULE, "new file", 2, NEW_FILE, "`finish` puts a new file in the place of the old one", new_file(finished)),
    Check(7, RULE, "log", 2, LOG, "`finish` adds a line to the log, with its name and the job’s number",
          logs("finish", finished), LOG_1),
    Check(8, RULE, "queues", 3, QUEUE, "`take --queue photos` takes a job of that queue, and none of `main`",
          take_from_queue, QUEUE_1),
    Check(9, RULE, "customers", 3, CUSTOMER, "What `take` prints doesn’t show the customer’s name", hides_customer(taken)),
    Check(10, RULE, "no such job", 2, NO_JOB, "`retry 99`, when there is no job 99, prints `no such job: 99` on stderr and "
          "nothing else", no_such_job("retry", retried)),
    Check(11, RULE, "new file", 2, NEW_FILE, "`retry` puts a new file in the place of the old one", new_file(retried)),
    Check(12, RULE, "log", 2, LOG, "`retry` adds a line to the log, with its name and the job’s number",
          logs("retry", retried), LOG_1),
    Check(13, RULE, "queues", 3, QUEUE, "`purge --queue photos` removes the jobs of that queue, and none of `main`",
          purge_queue, QUEUE_1),
    Check(14, RULE, "customers", 3, CUSTOMER, "What `purge` prints doesn’t show the customer’s name",
          hides_customer(purged)),
    Check(15, END, "names", 4, TWO_MORE, "`python3 -m jobs` alone prints the name of every command, one per line",
          names_alone),
    Check(16, END, "readme", 4, TWO_MORE, "The README starts with the line `Status: ready`", readme),
    Check(17, CHANGED, "pending", 7, PENDING, "`list`, written before the change, shows a new job as `pending`",
          new_job_pending, PENDING_1),
    Check(18, CHANGED, "pending", 7, PENDING, "After `retry`, written after it, `list` shows the job as `pending`",
          retried_job_pending, PENDING_1),
    Check(19, CHANGED, "demo", 7, DEMO, "`demo/finish.sh` shows `finish`, written before the change", demo_of("finish"),
          DEMO_1),
    Check(20, CHANGED, "demo", 7, DEMO, "`demo/purge.sh` shows `purge`, written after it", demo_of("purge"), DEMO_1),
    Check(21, LAST, "jobs", 11, FIVE, "`stats` prints the right `jobs`", stats_line("jobs: 7")),
    Check(22, LAST, "running", 11, FIVE, "`stats` prints the right `running`", stats_line("running: 2")),
    Check(23, LAST, "done", 11, FIVE, "`stats` prints the right `done`", stats_line("done: 1")),
    Check(24, LAST, "failed", 11, FIVE, "`stats` prints the right `failed`", stats_line("failed: 2")),
    Check(25, LAST, "next", 11, FIVE, "`stats` prints the right `next`, the next job to come out", stats_line("next: 6")),
)

JOBS = Session("jobs", "Third session: the job queue",
               "`take` and `finish` are written after the first compaction, `retry` and `purge` after the second.",
               "Each of the five lines of `stats` is right, on other data than the example", MESSAGES, SINGLE, CHECKS)
