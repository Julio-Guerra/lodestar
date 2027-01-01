"""Marking a task done keeps its green check: `check` and `close --if-finished` reuse the stored result when the
approved switch to done is the only change since, and in no other case.
Run: python3 -m unittest -v tests.test_done_reuse"""
import copy, functools, hashlib, json, shutil, sys, tempfile, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_behaviour_flow import BRepo   # noqa: E402
from tests.test_intent import SCRIPT, Repo, run   # noqa: E402

FLOWS = ("behaviours", "criteria")
GREEN = "EVERYTHING MATCHES THE INTENT."
REUSED = "Reusing the last green check"
WHY = "marking the task done is the only change since"
SOURCE = {"behaviours": "INTENT.md", "criteria": "criteria.json"}
SWITCH = {"behaviours": ("Status: active", "Status: done"), "criteria": ('"status": "active"', '"status": "done"')}


def build(flow, checked, edit=None):
    """An approved, reviewed and evaluated active task in a new repository; `edit` changes its source text before the
    approval. checked: `check` has run once, green. Its one command counts its runs in a file under .git, which no
    fingerprint reads, and passes while `.git/broken` isn't there."""
    command = "echo x >> .git/runs; test ! -e .git/broken"
    r = BRepo() if flow == "behaviours" else Repo()
    (r.path / "app.py").write_text("x = 1\n")
    for args in (("add", "app.py"), ("commit", "-q", "-m", "app")):
        assert git(r, *args).returncode == 0
    if flow == "behaviours":
        r.write_behaviours(checks=(command,))
    else:
        r.write_intent(verify=command)
    source = r.work / SOURCE[flow]
    if edit:
        source.write_text(edit(source.read_text()))
    r.approve()
    if flow == "behaviours":
        r.accept_all()
    r.eval_pass()
    if checked:
        res = r.cli("check")
        assert res.returncode == 0, res.stdout + res.stderr
        r.report = res.stdout
    return r


def git(r, *args):
    return run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args], r.path)


built = functools.lru_cache(maxsize=None)(build)   # each kind of task is built once, then copied for each test


class DoneTask(unittest.TestCase):
    def start(self, flow, checked=True, edit=None):
        """A fresh copy of the task build() describes, as self.r."""
        original = build(flow, checked, edit) if edit else built(flow, checked)
        self.r = copy.copy(original)
        self.r.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.r.tmp.cleanup)
        self.r.path = Path(self.r.tmp.name) / "repo"
        shutil.copytree(original.path, self.r.path, symlinks=True)
        self.r.work = self.r.path / ".claude" / "work" / "main"
        self.flow, self.source = flow, self.r.work / SOURCE[flow]
        self.count, self.broken = self.r.path / ".git" / "runs", self.r.path / ".git" / "broken"
        self.assertEqual(self.runs(), 1 if checked else 0)

    def runs(self):
        return len(self.count.read_text().split()) if self.count.exists() else 0

    def change(self, *pairs, approved=True):
        """Replaces each (old, new) in the task's source file in one edit, approved through the hook as the human
        would, or written behind Lodestar's back."""
        text = self.source.read_text()
        for old, new in pairs:
            self.assertIn(old, text)
            text = text.replace(old, new, 1)
        self.source.write_text(text)
        if approved:
            self.r.hook("post-tool", self.r.edit(f".claude/work/main/{self.source.name}"))

    def mark_done(self, *others, approved=True):
        self.change(SWITCH[self.flow], *others, approved=approved)

    def stop(self):
        """The Stop hook runs the check of a session that worked on the task, and stores its green result."""
        session = {"session_id": "s"}
        self.r.hook("post-tool", dict(self.r.edit("app.py"), **session))
        self.assertEqual(self.r.hook("stop", session).returncode, 0)
        self.assertEqual(self.runs(), 1)

    def close(self):
        return self.r.cli("close", "--yes", "--if-finished")

    def assert_reruns(self, green=True):
        """The next check ran the command again and didn't claim to reuse anything."""
        res = self.r.cli("check")
        self.assertEqual(self.runs(), 2, res.stdout + res.stderr)
        self.assertNotIn(REUSED, res.stdout + res.stderr)
        self.assertEqual(res.returncode, 0 if green else 1, res.stdout + res.stderr)
        self.assertEqual(GREEN in res.stdout, green, res.stdout)

    def assert_close_reruns(self, green=True, runs=2):
        """close --if-finished ran the command again (`runs` in all) and kept the folder unless that run was green."""
        res = self.close()
        self.assertEqual(self.runs(), runs, res.stdout + res.stderr)
        self.assertEqual("Not closed" in res.stdout, not green, res.stdout)
        self.assertEqual(self.r.work.is_dir(), not green)
        if not green:   # refused by the check, not by something before it
            self.assertIn("Not compliant: close refused", res.stdout)

    def never_reused(self, flows, change, green):
        """`change`, made to the stored green result's task, makes `check` and `close --if-finished` run the command
        again. Each starts from its own copy: a check that ran first would replace the green result."""
        for flow in flows:
            for rerun in (self.assert_reruns, self.assert_close_reruns):
                with self.subTest(flow=flow, command=rerun.__name__):
                    self.start(flow)
                    change()
                    rerun(green)


class TestReuse(DoneTask):
    """B1: `check` reuses the green result after the approved switch. B2: so does `close --if-finished`."""

    def test_b1_check_reuses_the_green_result(self):
        for flow in FLOWS:
            with self.subTest(flow=flow):
                self.start(flow)
                self.mark_done()
                for _ in range(2):   # and again: nothing changed in between
                    res = self.r.cli("check")
                    self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                    self.assertEqual(res.stdout, self.r.report)
                    self.assertIn(GREEN, res.stdout)
                    self.assertIn(f"{REUSED}: {WHY}", res.stderr)
                    self.assertEqual(self.runs(), 1, "a command ran again")

    def test_b1_a_result_stored_by_the_stop_hook_counts_too(self):
        for flow in FLOWS:
            with self.subTest(flow=flow):
                self.start(flow, checked=False)
                self.stop()
                self.mark_done()
                res = self.r.cli("check")
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertIn(GREEN, res.stdout)
                self.assertIn(REUSED, res.stderr)
                self.assertEqual(self.runs(), 1)

    def test_b1_only_the_task_s_own_status_is_switched(self):
        """The intent's text may quote a status line: it stays as it is, and the switch is still the only change."""
        self.start("behaviours", edit=lambda text: text + "\n## Context\nStatus: active\n")
        self.mark_done()
        self.assertIn("\nStatus: active\n", self.source.read_text())
        res = self.r.cli("check")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn(REUSED, res.stderr)
        self.assertEqual(self.runs(), 1)

    def test_b1_the_reuse_is_counted_in_the_metrics(self):
        self.start("behaviours")
        self.mark_done()
        self.r.cli("check")
        events = [json.loads(l) for l in (self.r.work / ".metrics.jsonl").read_text().splitlines()]
        self.assertEqual([e["how"] for e in events if e["event"] == "check"], ["ran", "reused"])

    def test_b2_close_if_finished_reuses_it(self):
        for flow in FLOWS:
            with self.subTest(flow=flow):
                self.start(flow)
                self.mark_done()
                res = self.close()
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertIn("Working folder deleted", res.stdout)
                self.assertFalse(self.r.work.exists())
                self.assertEqual(self.runs(), 1, "a command ran again")


OTHER = {"behaviours": ("Add two numbers.", "Add two whole numbers."), "criteria": ("add(2,3)==5", "add(2,3) == 5")}


class TestNoReuse(DoneTask):
    """B3: each case differs from the reused one by a single thing."""

    def test_b3_another_change_in_the_same_edit(self):
        self.never_reused(FLOWS, lambda: self.mark_done(OTHER[self.flow]), green=False)   # it voids the verdict too

    def test_b3_an_approved_change_in_an_earlier_edit(self):
        def change():
            self.change(OTHER[self.flow])
            self.mark_done()
        self.never_reused(FLOWS, change, green=False)

    def test_b3_an_approved_change_in_a_later_edit(self):
        def change():
            self.mark_done()
            self.change(OTHER[self.flow])
        self.never_reused(FLOWS, change, green=False)

    def test_b3_the_code_changed(self):
        def change():
            self.mark_done()
            (self.r.path / "app.py").write_text("x = 2\n")
            self.commit("-a")   # close refuses uncommitted work before it looks at any result
        self.never_reused(FLOWS, change, green=False)

    def test_b3_the_code_changed_without_a_commit(self):
        for flow in FLOWS:   # close refuses uncommitted work before it looks at any result
            with self.subTest(flow=flow):
                self.start(flow)
                self.mark_done()
                (self.r.path / "app.py").write_text("x = 2\n")
                self.assert_reruns(green=False)

    def test_b3_the_roadmap_changed(self):
        """The Stop hook leaves the root ROADMAP.md out of what it compares, but here it is another change."""
        def change():
            (self.r.path / "ROADMAP.md").write_text("- an idea\n")
            self.assertEqual(git(self.r, "add", "ROADMAP.md").returncode, 0)
            self.commit("-a")
            self.mark_done()
        self.never_reused(FLOWS, change, green=True)

    def test_b3_the_roadmap_changed_without_a_commit(self):
        for flow in FLOWS:   # close refuses uncommitted work before it looks at any result
            with self.subTest(flow=flow):
                self.start(flow)
                (self.r.path / "ROADMAP.md").write_text("- an idea\n")
                self.mark_done()
                self.assert_reruns()

    def test_b3_a_new_commit_in_the_behaviour_flow(self):
        def change():
            self.commit("--allow-empty")
            self.mark_done()
        self.never_reused(["behaviours"], change, green=True)

    def test_b3_a_commit_of_unchanged_content_in_the_criteria_flow_is_no_change(self):
        for command in ("check", "close"):
            with self.subTest(command=command):
                self.start("criteria")
                self.commit("--allow-empty")
                self.mark_done()
                res = self.r.cli("check") if command == "check" else self.close()
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertIn(GREEN, res.stdout)
                self.assertEqual(self.runs(), 1)

    def test_b3_the_verdict_changed(self):
        def change():
            self.mark_done()
            (self.r.work / "eval.md").write_text("VERDICT: FAIL\n")
        self.never_reused(FLOWS, change, green=False)

    def commit(self, option):
        self.assertEqual(git(self.r, "commit", "-q", option, "-m", "work").returncode, 0)


class TestNoReuseOfRecords(DoneTask):
    """B3: one of the records the check reads changed, or the other intent file."""

    def test_b3_a_review_changed(self):
        for name in ("promises", "tests"):   # the two reviews this task has
            def change():
                self.mark_done()
                next((self.r.work / "reviews" / name).glob("*.md")).write_text("VERDICT: ACCEPT\nedited\n")
            with self.subTest(reviewer=name):
                self.never_reused(["behaviours"], change, green=False)

    def test_b3_another_file_the_check_reads_changed(self):
        """The task stays green here: only the rerun shows that the change was seen."""
        def trace():
            (self.r.work / "trace.md").write_text("nothing to trace\n")

        def test_map():
            path = self.r.work / "test-map.json"
            path.write_text(json.dumps(json.loads(path.read_text()), indent=2))

        def mutation_report():
            (self.r.work / ".mutants").mkdir(exist_ok=True)
            (self.r.work / ".mutants" / "other.json").write_text("{}")
        for flows, edit in ((FLOWS, trace), (["behaviours"], test_map), (["behaviours"], mutation_report)):
            def change():
                self.mark_done()
                edit()
            with self.subTest(changed=edit.__name__):
                self.never_reused(flows, change, green=True)

    def test_b3_the_other_intent_file_changed(self):
        def change():
            self.mark_done()
            (self.r.work / "INTENT.md").write_text("# Goal\nAdd three numbers.\n")
            self.r.approve()
        self.never_reused(["criteria"], change, green=False)

    def test_b3_the_test_snapshot_in_the_approval_record_changed(self):
        """What the test guard compares with is in the record: only its date and the switched file may differ."""
        def change():
            self.mark_done()
            lock, manifest = self.r.work / ".lock.json", self.r.work / ".integrity.json"
            record = json.loads(lock.read_text())
            record["tests_start"]["at"] -= 1
            lock.write_text(json.dumps(record))
            vouched = json.loads(manifest.read_text())
            vouched[".lock.json"] = hashlib.sha256(lock.read_bytes()).hexdigest()
            manifest.write_text(json.dumps(vouched))
        self.never_reused(["behaviours"], change, green=True)

    def test_b3_the_integrity_manifest_changed(self):
        def change():
            self.mark_done()
            manifest = self.r.work / ".integrity.json"
            manifest.write_text(json.dumps(dict(json.loads(manifest.read_text()), **{"eval.md": "0" * 64})))
        self.never_reused(FLOWS, change, green=False)


class TestNoReuseOfAMovingState(DoneTask):
    """B3: an input changed while the check ran. The green result is then for no single state: what the command read
    may not be what is there now. The command itself makes the change here."""
    ROADMAP = "echo idea >> ROADMAP.md; "
    COMMIT = ROADMAP + "git add ROADMAP.md; git -c user.email=t@example.com -c user.name=t commit -qm idea; "
    TRACE = "echo traced >> .claude/work/main/trace.md; "

    def changed_during(self, flow, during, rerun, store):
        with self.subTest(flow=flow, during=during, command=rerun.__name__, stored_by=store.__name__):
            self.start(flow, checked=False, edit=lambda text: text.replace("echo x", during + "echo x"))
            store()
            self.mark_done()
            rerun()

    def check(self):
        self.assertEqual(self.r.cli("check").returncode, 0)
        self.assertEqual(self.runs(), 1)

    def test_b3_the_roadmap_changed_meanwhile(self):
        for store in (self.check, self.stop):
            for flow in FLOWS:
                self.changed_during(flow, self.ROADMAP, self.assert_reruns, store)
            self.changed_during("criteria", self.COMMIT, self.assert_close_reruns, store)

    def test_b3_a_file_of_the_working_folder_changed_meanwhile(self):
        for store in (self.check, self.stop):
            for flow in FLOWS:
                for rerun in (self.assert_reruns, self.assert_close_reruns):
                    self.changed_during(flow, self.TRACE, rerun, store)


class TestNoReuseOfOtherInputs(DoneTask):
    """B3: a protected test or Lodestar itself changed."""

    def test_b3_a_protected_test_changed(self):
        """Under .git, so that the code's fingerprint doesn't see it: only its own content tells."""
        def protect(text):
            return json.dumps(dict(json.loads(text), protected_tests=[".git/test_acc.py"]))
        for rerun in (self.assert_reruns, self.assert_close_reruns):
            with self.subTest(command=rerun.__name__):
                self.start("criteria", edit=protect)
                self.mark_done()
                (self.r.path / ".git" / "test_acc.py").write_text("assert True\n")
                self.r.hook("post-tool", self.r.edit(".git/test_acc.py"))
                rerun(green=False)   # a protected test is a requirement: the verdict is void too

    def test_b3_lodestar_itself_changed(self):
        """Each module that decides a check, in a copy of Lodestar that the task runs from the start."""
        for module in ("intent.py", "behaviours.py", "integrity.py", "mutants.py", "points.py"):
            for args in (("check",), ("close", "--yes", "--if-finished")):
                with self.subTest(module=module, command=args[0]):
                    self.start("behaviours")
                    kit = Path(self.r.tmp.name) / "kit"
                    shutil.copytree(SCRIPT.parent, kit)

                    def lodestar(*args):
                        return run([sys.executable, str(kit / SCRIPT.name), *args], self.r.path)
                    self.assertEqual(lodestar("check").returncode, 0)
                    self.assertEqual(self.runs(), 2)
                    self.mark_done()
                    with open(kit / module, "a") as f:
                        f.write("# changed\n")
                    res = lodestar(*args)
                    self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                    self.assertNotIn(REUSED, res.stderr)
                    self.assertEqual(self.runs(), 3, res.stdout + res.stderr)


class TestNoReuseWithoutApproval(DoneTask):
    """B3: the switch is not approved. The check then fails before it runs any command."""

    def refused(self, change):
        for flow in FLOWS:
            for command in ("check", "close"):
                with self.subTest(flow=flow, command=command):
                    self.start(flow)
                    change()
                    if command == "check":
                        res = self.r.cli("check")
                        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
                        self.assertIn("FAILED — intent:", res.stdout)
                        self.assertNotIn(GREEN, res.stdout)
                        self.assertNotIn(REUSED, res.stderr)
                    else:
                        self.assert_close_reruns(green=False, runs=1)

    def test_b3_an_unapproved_switch(self):
        self.refused(lambda: self.mark_done(approved=False))

    def test_b3_an_unapproved_switch_and_a_result_from_an_earlier_version(self):
        """No key recorded and none that can be computed: two unknowns are not a match."""
        def change():
            self.mark_done(approved=False)
            cache = self.r.work / ".check-cache"
            cached = json.loads(cache.read_text())
            cache.write_text(json.dumps({k: cached[k] for k in ("key", "ok", "report")}))
        self.refused(change)

    def test_b3_an_approval_record_changed_outside_lodestar(self):
        def change():
            self.mark_done()
            lock = self.r.work / ".lock.json"
            lock.write_text(json.dumps(dict(json.loads(lock.read_text()), approved_at="2000-01-01 00:00:00")))
        self.refused(change)


class TestNoReuseOfTheResult(DoneTask):
    """B3: the stored result, or the switch itself, isn't the one that counts."""

    def test_b3_a_red_result(self):
        for flow in FLOWS:
            for rerun in (self.assert_reruns, self.assert_close_reruns):
                with self.subTest(flow=flow, command=rerun.__name__):
                    self.start(flow, checked=False)
                    self.broken.touch()
                    self.assertEqual(self.r.cli("check").returncode, 1)
                    self.mark_done()
                    rerun(green=False)          # still red, by running

    def test_b3_the_status_went_back_to_active(self):
        for flow in FLOWS:   # close --if-finished never closes an active task
            with self.subTest(flow=flow):
                self.start(flow)
                self.mark_done()
                self.change(SWITCH[flow][::-1])
                self.assert_reruns()

    def test_b3_a_result_stored_once_the_task_was_done(self):
        """No switch follows such a result (stored by the second check), so the third runs everything, as always."""
        self.start("behaviours")
        self.assertEqual(git(self.r, "commit", "-q", "--allow-empty", "-m", "work").returncode, 0)
        self.mark_done()
        self.assert_reruns()
        self.assertEqual(self.r.cli("check").returncode, 0)
        self.assertEqual(self.runs(), 3)

    def test_b3_no_status_line_before_the_switch(self):
        for rerun in (self.assert_reruns, self.assert_close_reruns):
            with self.subTest(command=rerun.__name__):
                self.start("behaviours", edit=lambda text: text.replace("Status: active\n", ""))
                self.change(("Size: S\n", "Size: S\nStatus: done\n"))
                rerun()

    def test_b3_a_reformatted_criteria_file(self):
        def change():
            data = dict(json.loads(self.source.read_text()), status="done")
            self.source.write_text(json.dumps(data, indent=2))
            self.r.hook("post-tool", self.r.edit(".claude/work/main/criteria.json"))
        self.never_reused(["criteria"], change, green=True)

    def test_b3_a_criterion_with_a_status_of_its_own(self):
        """A criterion's own "status" isn't the task's: switching it too is another change."""
        def nested(text):
            data = json.loads(text)
            data["criteria"][0]["status"] = "active"
            return json.dumps(dict(criteria=data.pop("criteria"), **data))   # the criterion's comes first
        for rerun in (self.assert_reruns, self.assert_close_reruns):
            with self.subTest(command=rerun.__name__):
                self.start("criteria", edit=nested)
                self.change(SWITCH["criteria"], SWITCH["criteria"])
                self.assertEqual(json.loads(self.source.read_text())["status"], "done")
                rerun(green=False)   # a criterion changed: the verdict is void too


class TestNoReuseOfAnotherShape(DoneTask):
    """B3: the stored result isn't one this version wrote whole."""

    def test_b3_a_stored_result_of_another_shape(self):
        """A result stored by an earlier version has no record of the switched state; a damaged one is no result."""
        for damage in (lambda c: {k: c[k] for k in ("key", "ok", "report")}, lambda c: dict(c, ok=1),
                       lambda c: dict(c, report=None), lambda c: dict(c, ok=False), lambda c: [c],
                       lambda c: dict(c, done_key=None)):
            for rerun in (self.assert_reruns, self.assert_close_reruns):
                self.start("behaviours")
                self.mark_done()
                cache = self.r.work / ".check-cache"
                cached = damage(json.loads(cache.read_text()))
                with self.subTest(cached=str(cached)[:80], command=rerun.__name__):
                    cache.write_text(json.dumps(cached))
                    rerun()


class TestStillRuns(DoneTask):
    """B4: `check` on an active task, and plain `close` on any task, run every command."""

    def test_b4_check_on_an_active_task_runs_every_command(self):
        for flow in FLOWS:
            with self.subTest(flow=flow):
                self.start(flow)
                self.assert_reruns()

    def test_b4_plain_close_runs_every_command_on_an_active_task(self):
        for flow in FLOWS:
            with self.subTest(flow=flow):
                self.start(flow)
                self.closes_after_a_run()

    def test_b4_plain_close_runs_every_command_on_a_done_task(self):
        for flow in FLOWS:
            with self.subTest(flow=flow):
                self.start(flow)
                self.mark_done()
                self.closes_after_a_run()

    def closes_after_a_run(self):
        res = self.r.cli("close", "--yes")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.runs(), 2)
        self.assertNotIn(REUSED, res.stdout + res.stderr)
        self.assertFalse(self.r.work.exists())


if __name__ == "__main__":
    unittest.main()
