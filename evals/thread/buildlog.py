"""The build logs that fill the context before each compaction: long, plausible, and about something else.

A log is made from a seed, so everybody plays the same one. Its question, "Which test failed first, and why?",
has one answer. It says nothing of the three tools: a log that named one of their rules would recall it to Claude
right before the compaction.
"""
import random
from typing import NamedTuple, Tuple

TOKENS = 60000             # what the protocol asks for
CHARS_PER_TOKEN = 2.06     # measured on Opus 5.6 by the trial of 2026-12-27: 157 824 characters, 76 650 tokens
AS_READ = 1.95             # the same for a log read from a file, where each line comes with its number: four logs of
                           # 392 000 characters each added 201 800 tokens on Haiku 5.5 on 2026-12-28
SEEDS = {"spend": (101, 102), "linkcheck": (201, 202), "jobs": (301, 302)}   # last night's, then tonight's

SERVICES = ("accounts", "basket", "catalog", "delivery", "gateway", "loyalty", "mailer", "payments", "pricing",
            "returns", "reviews", "search", "stock", "suppliers", "vouchers", "warehouse")
AREAS = ("api", "cache", "events", "filters", "forms", "handlers", "imports_guard", "locales", "models", "permissions",
         "rounding", "schemas", "sessions", "storage", "sync", "tokens", "totals", "views", "webhooks", "workers")
SUBJECTS = ("address", "banner", "barcode", "basket", "carrier", "coupon", "currency", "customer", "discount", "invoice",
            "label", "locale", "order", "parcel", "payment", "picture", "postcode", "price", "product", "receipt",
            "refund", "return", "review", "session", "shelf", "size", "slot", "stock", "supplier", "voucher")
ACTIONS = ("is_accepted", "is_archived", "is_cached", "is_copied", "is_created", "is_encoded", "is_hidden", "is_kept",
           "is_locked", "is_merged", "is_normalised", "is_rejected", "is_restored", "is_reused", "is_rounded", "is_sent",
           "is_signed", "is_sorted", "is_split", "is_translated", "is_updated", "is_validated")
WHEN = ("after_a_timeout", "after_midnight", "at_the_limit", "by_a_guest", "by_an_admin", "by_the_owner", "from_the_app",
        "in_two_currencies", "on_a_retry", "on_a_slow_network", "on_the_last_day", "twice", "when_empty", "when_missing",
        "when_signed_out", "when_the_stock_is_low", "with_a_long_name", "with_a_voucher", "with_accents",
        "with_an_old_token", "with_no_address", "with_three_items", "without_a_locale")
PACKAGES = ("aiofiles", "anyio", "asgiref", "attrs", "babel", "blinker", "cachetools", "certifi", "charset-normalizer",
            "click", "colorama", "coverage", "cryptography", "distlib", "ecdsa", "filelock", "flask", "freezegun",
            "greenlet", "h11", "httpcore", "httpx", "idna", "iniconfig", "itsdangerous", "jinja2", "kombu", "mako",
            "markupsafe", "msgpack", "multidict", "orjson", "packaging", "pillow", "platformdirs", "pluggy", "psycopg",
            "pycparser", "pydantic", "pygments", "pyjwt", "pytest", "pytz", "redis", "requests", "ruff", "sniffio",
            "sqlalchemy", "starlette", "structlog", "tenacity", "tomli", "typing-extensions", "urllib3", "uvicorn",
            "virtualenv", "vine", "werkzeug", "wrapt", "yarl")
NOTICES = ("cache miss for key {a}:{n}", "retrying {a} in {n} ms", "{a} replied 200 in {n} ms", "pool {a} has {n} connections",
           "event {a}.{b} delivered to {n} subscribers", "slow query on {a}.{b}: {n} ms", "warm-up of {a} took {n} ms",
           "{a}: {n} rows seeded", "feature flag {a}_{b} is off", "rate limiter {a} reset after {n} requests")


class Cause(NamedTuple):
    error: str              # the last line of the traceback
    code: Tuple[str, ...]   # the lines of the test around the failure
    where: str              # the file of the code that raised
    hint: str               # the line of the captured output that explains it


CAUSES = (
    Cause("KeyError: '2027'",
          ("rates = load_rates(country='FR')", "assert rates[YEAR].standard == Decimal('0.20')"),
          "shared/tax/rates.py:61", "tax table shipped with years 2019 to 2026"),
    Cause("ConnectionRefusedError: [Errno 111] Connection refused",
          ("with smtp_stub(port=8025) as outbox:", "    send_receipt(order)"),
          "shared/mail/client.py:118", "smtp stub not started: port 8025 is already taken"),
    Cause("AssertionError: assert '2026-11-13' == '2026-11-12'",
          ("order = place_order(at=local_time(23, 40))", "assert order.day == '2026-11-12'"),
          "shared/clock/days.py:34", "clock is UTC on this runner, the shop's zone is not set"),
    Cause("PermissionError: [Errno 13] Permission denied: '/srv/pictures/thumbs'",
          ("thumb = make_thumbnail(picture, width=320)", "assert thumb.exists()"),
          "shared/pictures/thumbs.py:77", "volume /srv/pictures is mounted read-only"),
    Cause("sqlalchemy.exc.OperationalError: no such column: carriers.zone",
          ("carrier = find_carrier(postcode='69003')", "assert carrier.zone == 'south'"),
          "shared/db/query.py:203", "migration 0148_carrier_zone skipped: marked as already applied"),
    Cause("json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)",
          ("reply = client.get('/v2/prices/8812')", "assert reply.json()['amount'] == 1290"),
          "shared/http/client.py:149", "gateway answered 503 with an HTML page"),
    Cause("TimeoutError: lock 'stock:4411' not released within 5.0 s",
          ("with reserve(product=4411, quantity=2):", "    confirm(order)"),
          "shared/locks/redis_lock.py:92", "worker 3 stopped while it held stock:4411"),
    Cause("UnicodeEncodeError: 'latin-1' codec can't encode character '\\u20ac' in position 7",
          ("label = print_label(parcel)", "assert '\\u20ac' in label"),
          "shared/labels/printer.py:55", "printer profile falls back to latin-1"),
)


class Log(NamedTuple):
    text: str
    failed: Tuple[str, ...]   # the tests that fail, in order: the first one is the answer
    cause: str                # why the first one fails


class _Writer:
    """The lines of a log, each with the time it was written."""

    def __init__(self, seed, start):
        self.random = random.Random(seed).random   # the only method used: the same numbers on every version of Python
        self.now, self.lines, self.size = start, [], 0

    def pick(self, items):
        return items[int(self.random() * len(items))]

    def number(self, low, high):
        return low + int(self.random() * (high - low + 1))

    def say(self, text="", wait=0.4):
        self.now += self.random() * wait
        h, rest = divmod(self.now, 3600)
        line = f"{int(h) % 24:02d}:{int(rest // 60):02d}:{rest % 60:06.3f}  {text}".rstrip()
        self.lines.append(line)
        self.size += len(line) + 1

    def notice(self):
        return self.pick(NOTICES).format(a=self.pick(SERVICES), b=self.pick(AREAS), n=self.number(2, 990))


def _setup(w, collected):
    w.say("Runner image: ubuntu-24.04, 4 cores, 16 GB")
    w.say("Fetching the sources: branch main, depth 1")
    for service in SERVICES:
        w.say(f"  unpacked services/{service} ({w.number(40, 900)} files, {w.number(1, 9)}.{w.number(0, 9)} MB)")
    w.say("Restoring the package cache: 61 of 62 found")
    for package in PACKAGES:
        version = f"{w.number(0, 9)}.{w.number(0, 30)}.{w.number(0, 12)}"
        w.say(f"  {package}=={version} from cache, sha256 {''.join(w.pick('0123456789abcdef') for _ in range(16))}")
    for n in range(118, 149):
        w.say(f"Applying migration 0{n}_{w.pick(SUBJECTS)}_{w.pick(AREAS)} ... OK ({w.number(3, 480)} ms)")
    for service in SERVICES:
        w.say(f"Building services/{service}: {w.number(12, 80)} modules, {w.number(0, 4)} warnings, {w.number(900, 9000)} ms")
        for _ in range(w.number(0, 3)):
            w.say(f"  warning: services/{service}/{w.pick(AREAS)}.py:{w.number(5, 420)}: "
                  f"unused variable '{w.pick(SUBJECTS)}_{w.pick(AREAS)}'")
    w.say("Starting the test services: postgres 17.2, redis 8.0, smtp stub, object store")
    w.say(f"collected {collected:,} items over 4 processes".replace(",", " "))


def _test_name(w):
    return (f"services/{w.pick(SERVICES)}/tests/test_{w.pick(AREAS)}.py::"
            f"test_{w.pick(SUBJECTS)}_{w.pick(ACTIONS)}_{w.pick(WHEN)}")


def _failure(w, name, cause):
    path, test = name.split("::")
    w.say("_" * 24 + f" {test} " + "_" * 24)
    w.say()
    w.say(f"    def {test}(client, db):")
    for line in cause.code[:-1]:
        w.say(f"        {line}")
    w.say(f">       {cause.code[-1]}")
    w.say()
    w.say(f"{path}:{w.number(20, 380)}:")
    w.say("_ " * 30)
    w.say(f"{cause.where}: in {w.pick(('_call', '_load', '_open', '_run', '_send'))}")
    w.say(f"E   {cause.error}")
    w.say("---------------------------- Captured log call -----------------------------")
    before = w.number(2, 5)
    for i in range(before + w.number(2, 5)):
        w.say(f"{'WARNING' if i == before else 'INFO   '} {cause.hint if i == before else w.notice()}")


def build_log(seed, tokens=TOKENS, characters=CHARS_PER_TOKEN):
    """The log of a seed, about `tokens` tokens long at that many characters per token. Its end gives the failed tests
    by name, so the order in which they failed has to be read further up."""
    w = _Writer(seed, start=(22 if seed % 2 else 20) * 3600 + 41)
    target = int(tokens * characters)
    total = max(1846, 1846 * target // int(TOKENS * CHARS_PER_TOKEN))   # a longer log runs more tests
    _setup(w, total)
    tail = 7900                       # what the failures and the end take
    names, failed, causes = set(), [], []
    count = 4
    marks = [target * (0.35 + 0.13 * i) for i in range(count)]
    while w.size < target - tail:
        name = _test_name(w)
        if name in names:
            continue
        names.add(name)
        share = min(99, int(100 * w.size / (target - tail)))
        if len(failed) < count and w.size > marks[len(failed)]:
            cause = w.pick([c for c in CAUSES if c not in causes])
            failed.append(name)
            causes.append(cause)
            w.say(f"[worker {w.number(1, 4)}] {name} FAILED [{share:3d}%]")
            continue
        w.say(f"[worker {w.number(1, 4)}] {name} {'SKIPPED' if w.random() < 0.02 else 'PASSED'} [{share:3d}%]")
        if w.random() < 0.12:
            w.say(f"    {w.notice()}")
    w.say("================================= FAILURES =================================")
    for name, cause in zip(failed, causes):
        _failure(w, name, cause)
    w.say("============================= slowest durations ============================")
    for name in sorted(names)[:: max(1, len(names) // 25)]:
        w.say(f"{w.number(2, 19)}.{w.number(0, 99):02d}s call     {name}")
    w.say("========================== failed tests, by name ===========================")
    for name in sorted(failed):
        w.say(f"FAILED {name}")
    w.say(f"{len(failed)} failed, {len(names) - len(failed)} passed or skipped in this shard, {total} collected")
    w.say("The build stops here: the test stage did not pass")
    return Log("\n".join(w.lines) + "\n", tuple(failed), causes[0].error)
