"""Runs Lodestar's full test suite in parallel, one test class per task. Standard library only.

Usage: python3 tests/run.py [-j N] [--failfast] [name ...]
  name: a module (tests.test_intent) or a class (tests.test_intent.TestDone); default: every tests/test_*.py.
  -j N: worker processes (default: one per CPU).
  --failfast: start no other test once one has failed (tests under way in other workers end normally).
Exit code 0 only when every test passed."""
import argparse, concurrent.futures, io, multiprocessing, os, sys, threading, time, traceback, unittest
from multiprocessing.connection import wait

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)   # `tests.test_x` imports, whatever the current folder


def all_modules():
    """Every tests/test_*.py, found on disk so a new module can't be left out of CI or a criterion."""
    return sorted("tests." + f[:-3] for f in os.listdir(HERE) if f.startswith("test_") and f.endswith(".py"))


def classes_of(suite):
    """The TestCase classes in a loaded suite, in load order, without duplicates."""
    out = []
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            out += [c for c in classes_of(item) if c not in out]
        elif type(item) not in out:
            out.append(type(item))
    return out


def collect(names):
    """[(task name, test count)] for the names given, and the load errors (name, traceback). A task is a class,
    or a single test method when one is named. A name that selects no test is an error: never an empty pass."""
    loader, tasks, errors = unittest.TestLoader(), [], []
    for name in names:
        try:
            suite = loader.loadTestsFromName(name)
        except Exception:
            errors.append((name, traceback.format_exc()))
            continue
        before = len(tasks)
        for cls in classes_of(suite):
            if cls.__name__ == "_FailedTest" or cls.__module__ == "unittest.loader":
                errors.append((name, "could not load " + name + "\n"))   # e.g. a module that fails to import
                continue
            full = f"{cls.__module__}.{cls.__qualname__}"
            if name.startswith(full + "."):     # a test method: run just that one
                tasks.append((name, 1))
                continue
            count = sum(1 for _ in iter_tests(loader.loadTestsFromTestCase(cls)))
            if count:
                tasks.append((full, count))
        if len(tasks) == before and not any(n == name for n, _ in errors):
            errors.append((name, f"{name} selects no test\n"))
    return tasks, errors


def iter_tests(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from iter_tests(t)
        else:
            yield t


STOP = None   # in a --failfast worker: the event set by the first failure, shared by all workers


def start_worker(stop):
    """Worker start-up."""
    global STOP
    STOP = stop
    end_with_parent()


class StoppableResult(unittest.TextTestResult):
    """Leaves the rest of its class once a test has failed in any worker (--failfast)."""

    def stopTest(self, test):
        super().stopTest(test)
        if not self.wasSuccessful():
            STOP.set()
        if STOP.is_set():
            self.stop()


def end_with_parent():
    """Ends this worker as soon as the runner is gone, even killed with SIGKILL. Otherwise it would
    go on through the queue for nobody (issue #69)."""
    parent = multiprocessing.parent_process()

    def watch():
        wait([parent.sentinel])   # returns when the runner's end of the pipe closes
        os._exit(1)
    threading.Thread(target=watch, daemon=True).start()


def run_class(name):
    """Worker: runs one test class and returns plain data (tracebacks as text) the parent can print."""
    if STOP is not None and STOP.is_set():
        return None   # a test has failed (--failfast): this class isn't run
    started = time.monotonic()
    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream, verbosity=0, failfast=STOP is not None,
                                     resultclass=None if STOP is None else StoppableResult,
                                     ).run(unittest.TestLoader().loadTestsFromName(name))
    if STOP is not None and not result.wasSuccessful():
        STOP.set()   # also a failure outside a test, such as in setUpClass
    return {"name": name, "run": result.testsRun, "seconds": time.monotonic() - started,
            "failures": [(str(t), tb) for t, tb in result.failures],
            "errors": [(str(t), tb) for t, tb in result.errors],
            "unexpected": [str(t) for t in result.unexpectedSuccesses],
            "skipped": len(result.skipped)}


def main(argv=None):
    p = argparse.ArgumentParser(description="Run the test suite in parallel, one test class per task.")
    p.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 1, help="worker processes (default: one per CPU)")
    p.add_argument("--failfast", action="store_true", help="start no other test once one has failed")
    p.add_argument("names", nargs="*", help="modules or classes to run (default: every tests/test_*.py)")
    args = p.parse_args(argv)
    started = time.monotonic()
    tasks, problems = collect(args.names or all_modules())
    tasks.sort(key=lambda t: -t[1])   # largest classes first, so the last one to finish is a small one
    results, not_run = [], 0
    context = multiprocessing.get_context("spawn")
    stop = context.Event() if args.failfast else None
    if stop and problems:   # a name that couldn't be loaded is the first failure
        tasks, not_run = [], len(tasks)
    jobs = max(1, min(args.jobs, len(tasks) or 1))
    with concurrent.futures.ProcessPoolExecutor(jobs, mp_context=context,
                                                initializer=start_worker, initargs=(stop,)) as pool:
        futures = {pool.submit(run_class, name): name for name, _ in tasks}
        for f in concurrent.futures.as_completed(futures):
            try:
                r = f.result()
                if r is None:
                    not_run += 1
                else:
                    results.append(r)
            except Exception:   # a worker that died (e.g. os._exit) or a result that couldn't come back
                problems.append((futures[f], traceback.format_exc()))
    ran = sum(r["run"] for r in results)
    failures = [x for r in results for x in r["failures"]]
    errors = [x for r in results for x in r["errors"]]
    unexpected = [x for r in results for x in r["unexpected"]]
    for kind, items in (("ERROR", errors), ("FAIL", failures)):
        for test, tb in items:
            print("=" * 70 + f"\n{kind}: {test}\n" + "-" * 70 + "\n" + tb)
    for name, tb in problems:
        print("=" * 70 + f"\nERROR: {name} (not run)\n" + "-" * 70 + "\n" + tb)
    for test in unexpected:
        print(f"UNEXPECTED SUCCESS: {test}")
    print("-" * 70)
    slowest = sorted(results, key=lambda r: -r["seconds"])[:5]
    print("Slowest classes: " + ", ".join(f"{r['name'].split('.', 1)[1]} {r['seconds']:.0f} s" for r in slowest))
    print(f"Ran {ran} tests from {len(results)} classes in {time.monotonic() - started:.1f} s with {jobs} workers")
    if not_run:
        print(f"Stopped at the first failing test (--failfast): {not_run} classes not run")
    bad = {"failures": len(failures), "errors": len(errors) + len(problems), "unexpected successes": len(unexpected)}
    if any(bad.values()):
        print("FAILED (" + ", ".join(f"{k}={v}" for k, v in bad.items() if v) + ")")
        return 1
    skipped = sum(r["skipped"] for r in results)
    print("OK" + (f" (skipped={skipped})" if skipped else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
