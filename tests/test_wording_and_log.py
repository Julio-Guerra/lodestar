"""What Lodestar tells Claude and logs, flow by flow: the session-start specs note (issue #14), hook log lines
written before the working folder exists (issue #13), and the Stop reason when a behaviour-flow INTENT.md is
deleted. Run: python3 -m unittest -v tests.test_wording_and_log"""
import json, os, sys, tempfile, time, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_intent import SCRIPT, Repo, run   # noqa: E402
from tests.test_behaviour_flow import BRepo, NO_BELL, SID   # noqa: E402

SPEC = "specs/001-plus-quokka/spec.md"
SPEC_LINE = "INTENT.md's `Spec:` line"
CRITERIA_SPEC = 'criteria.json "spec"'


def load_intent():
    """intent.py loaded in this process, to call its log helpers with owner_ok patched (another user's files can't
    be made in a test)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("intent_wording_and_log", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def now():
    """A log timestamp for now, so the one-day age limit never drops a line the test means to keep."""
    return time.strftime("%Y-%m-%d %H:%M:%S")


def specs_section(out):
    """The session-start text's "Specs in this repository" note, up to the next heading."""
    self_check = "### Specs in this repository\n"
    assert self_check in out, out
    return out.split(self_check, 1)[1].split("\n#", 1)[0]


def keep_specs(r):
    (r.path / SPEC).parent.mkdir(parents=True)
    (r.path / SPEC).write_text("# Feature: plus_quokka\n")
    run(["git", "add", "-A"], r.path)
    run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "spec"], r.path)


def behaviour_task(r):
    r.write_behaviours(cover=False)
    r.approve()


def criteria_task(r):
    r.write_intent()
    r.approve()


class SpecsNote(unittest.TestCase):
    """B1, B2: the note names where the active flow records the spec."""

    def note(self, specs, task):
        r = BRepo()
        if specs:
            keep_specs(r)
        if task:
            task(r)
        return specs_section(r.hook("session-start", {"source": "startup"}).stdout)

    def test_behaviour_flow_names_the_spec_line(self):
        for specs in (True, False):
            for task in (None, behaviour_task):   # no intent yet: the default flow is the behaviour flow
                with self.subTest(specs=specs, task=task and task.__name__):
                    note = self.note(specs, task)
                    self.assertIn("keeps specs" if specs else "keeps no specs", note)
                    self.assertIn(SPEC_LINE, note)
                    self.assertNotIn("criteria.json", note)

    def test_criteria_flow_keeps_criteria_json_spec(self):
        for specs in (True, False):
            with self.subTest(specs=specs):
                note = self.note(specs, criteria_task)
                self.assertIn("keeps specs" if specs else "keeps no specs", note)
                self.assertIn(CRITERIA_SPEC, note)
                self.assertNotIn(SPEC_LINE, note)


class EarlyLogLines(unittest.TestCase):
    """B3, B4: log lines written while the working folder doesn't exist wait in the system temp folder, and move
    into .hooks.log once it does. Each test has its own TMPDIR, so nothing is shared with other tests."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = {"TMPDIR": self.tmp.name}
        self.r = Repo()

    def tearDown(self):
        self.tmp.cleanup()

    def hook(self, sub, payload=None):
        return self.r.hook(sub, payload, env=self.env)

    def write_intent_md(self):
        return dict(self.r.edit(".claude/work/main/INTENT.md", "Write"), permission_mode="auto")

    def pending_files(self):
        return sorted(p for p in Path(self.tmp.name).rglob("*") if p.is_file())

    def repo_entries(self):
        return sorted(str(p.relative_to(self.r.path)) for p in self.r.path.rglob("*")
                      if ".git" not in p.relative_to(self.r.path).parts)

    def test_ask_on_first_intent_write_reaches_the_log(self):
        r = self.r
        self.hook("session-start", {"source": "startup"})
        self.assertFalse(r.work.exists())
        self.assertEqual(r.decision(self.hook("pre-tool", self.write_intent_md())), "ask")
        self.assertFalse(r.work.exists(), "a hook created the working folder")
        r.work.mkdir(parents=True)                      # Claude Code writes the file once the human approves
        (r.work / "INTENT.md").write_text("Flow: behaviours\nSize: S\nStatus: active\n\n## Goal\nAdd.\n")
        self.hook("post-tool", self.write_intent_md())
        log = (r.work / ".hooks.log").read_text()
        ask = log.find("ask protected .claude/work/main/INTENT.md")
        self.assertGreaterEqual(ask, 0, log)
        approved = log.find("approved .claude/work/main/INTENT.md")
        self.assertGreater(approved, ask, log)          # the waiting line first, in order
        self.assertEqual(log.count("ask protected .claude/work/main/INTENT.md"), 1, log)
        self.assertEqual(self.pending_files(), [], "the waiting lines stayed in the temp folder")

    def test_branch_without_a_task_leaves_no_working_folder(self):
        r = self.r
        self.hook("session-start", {"source": "startup"})
        self.assertEqual(r.decision(self.hook("pre-tool", r.edit("app.py", "Write"))), "deny")
        self.assertEqual(r.decision(self.hook("pre-tool", self.write_intent_md())), "ask")
        self.assertFalse((r.path / ".claude" / "work").exists())
        self.assertEqual(self.repo_entries(), [])       # nothing written in the repository at all
        pending = self.pending_files()
        self.assertEqual(len(pending), 1, pending)      # the lines are kept, in the temp folder only
        self.assertEqual(pending[0].parent.stat().st_mode & 0o077, 0)   # in a folder only this user reads
        text = pending[0].read_text()
        self.assertIn("deny", text)
        self.assertIn("ask protected .claude/work/main/INTENT.md", text)

    def test_lines_older_than_a_day_are_not_moved_in_even_in_a_fresh_file(self):
        r = self.r
        self.hook("pre-tool", self.write_intent_md())   # today's "ask"
        (pending,) = self.pending_files()
        stamp = lambda days: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - days * 86400))
        fresh = pending.read_text()
        pending.write_text(f"{stamp(3)} three days old\n  its second line\n{stamp(0.9)} yesterday evening\n"
                           + fresh)                  # the file itself is fresh: only its lines tell their age
        r.work.mkdir(parents=True)
        (r.work / "INTENT.md").write_text("Flow: behaviours\nSize: S\nStatus: active\n\n## Goal\nAdd.\n")
        self.hook("post-tool", self.write_intent_md())
        log = (r.work / ".hooks.log").read_text()
        self.assertNotIn("three days old", log)
        self.assertNotIn("its second line", log)          # a line without a timestamp goes with the one above
        self.assertIn("yesterday evening", log)
        self.assertLess(log.find("yesterday evening"), log.find("ask protected .claude/work/main/INTENT.md"))
        self.assertLess(log.find("ask protected"), log.find("approved .claude/work/main/INTENT.md"))
        self.assertEqual(self.pending_files(), [])

    def test_old_waiting_lines_of_other_folders_are_pruned(self):
        folder = Path(self.tmp.name) / "lodestar-pending-logs"
        folder.mkdir(mode=0o700)
        stale = folder / "another-working-folder.log"
        stale.write_text("2026-01-01 00:00:00 deny app.py\n")
        old = time.time() - 2 * 86400
        os.utime(stale, (old, old))
        self.hook("pre-tool", self.write_intent_md())
        self.assertFalse(stale.exists())
        self.assertEqual(len(self.pending_files()), 1)   # this branch's line, kept

    def numbered(self, size):
        """Waiting lines dated now, numbered from 0, `size` bytes in all (the last one padded to fit)."""
        lines, total, n = [], 0, 0
        while total < size:
            line = f"{now()} filler {n:06d} " + "x" * 50 + "\n"
            lines.append(line); total += len(line); n += 1
        text = "".join(lines)
        return text[:size - 1] + "\n", n

    def assert_trimmed_to_newest(self, text, n):
        """The trim kept whole lines, the newest ones, and a good share of them: not just the new line."""
        self.assertLessEqual(len(text.encode()), 256 * 1024)
        self.assertNotIn("filler 000000 ", text)            # the oldest went
        self.assertIn(f"filler {n - 2:06d} ", text)        # the newest older lines stayed
        self.assertGreater(len(text.encode()), 100 * 1024)  # about half the cap, not a wipe
        first = text.splitlines()[0]
        self.assertRegex(first, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d filler \d{6} x+$")   # whole lines only
        kept = [int(l.split(" filler ")[1][:6]) for l in text.splitlines() if " filler " in l]
        self.assertEqual(kept, list(range(kept[0], kept[0] + len(kept))))              # in order, none lost
        self.assertTrue(text.endswith("ask protected .claude/work/main/INTENT.md\n"), text[-120:])

    def test_waiting_file_past_its_cap_drops_its_oldest_lines_not_the_newest(self):
        r = self.r
        self.hook("pre-tool", r.edit("app.py", "Write"))   # creates the waiting file
        (pending,) = self.pending_files()
        text, n = self.numbered(256 * 1024 + 8000)          # past the cap
        pending.write_text(text)
        self.hook("pre-tool", self.write_intent_md())      # the line issue #13 is about
        self.assert_trimmed_to_newest(pending.read_text(), n)
        r.work.mkdir(parents=True)
        (r.work / "INTENT.md").write_text("Flow: behaviours\nSize: S\nStatus: active\n\n## Goal\nAdd.\n")
        self.hook("post-tool", self.write_intent_md())
        log = (r.work / ".hooks.log").read_text()
        self.assertIn(f"filler {n - 2:06d} ", log)           # the kept lines are moved in too
        self.assertLess(log.find(f"filler {n - 2:06d} "), log.find("ask protected .claude/work/main/INTENT.md"))

    def test_a_line_that_would_cross_the_cap_trims_first(self):
        self.hook("pre-tool", self.r.edit("app.py", "Write"))
        (pending,) = self.pending_files()
        text, n = self.numbered(256 * 1024)                 # exactly at the cap
        pending.write_text(text)
        self.assertEqual(pending.stat().st_size, 256 * 1024)
        self.hook("pre-tool", self.write_intent_md())
        self.assert_trimmed_to_newest(pending.read_text(), n)

    def test_failing_log_write_never_breaks_the_hook(self):
        (Path(self.tmp.name) / "lodestar-pending-logs").write_text("a file where the folder should be")
        res = self.hook("pre-tool", self.write_intent_md())
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.r.decision(res), "ask")
        self.assertFalse(self.r.work.exists())

    def test_waiting_folder_of_another_user_is_never_written(self):
        mod = load_intent()
        work = self.r.work
        with mock.patch.object(tempfile, "tempdir", self.tmp.name), \
                mock.patch.object(mod, "owner_ok", lambda p: False):
            mod.append_log(work, work / ".hooks.log", f"{now()} deny app.py\n")
        self.assertEqual(self.pending_files(), [])
        self.assertFalse(work.exists())

    def test_waiting_lines_of_another_user_never_reach_the_log(self):
        mod = load_intent()
        work = self.r.work
        with mock.patch.object(tempfile, "tempdir", self.tmp.name):
            mod.append_log(work, work / ".hooks.log", f"{now()} planted line\n")   # fresh: only the owner drops it
            self.assertEqual(len(self.pending_files()), 1)
            work.mkdir(parents=True)
            claimed = f".log.{os.getpid()}"   # the waiting file, once claimed by a rename, belongs to someone else
            approved = f"{now()} approved INTENT.md\n"
            with mock.patch.object(mod, "owner_ok", lambda p: not str(p).endswith(claimed)):
                mod.append_log(work, work / ".hooks.log", approved)
        self.assertEqual((work / ".hooks.log").read_text(), approved)
        self.assertEqual(self.pending_files(), [])

    def planted(self, mod, folder, work):
        """A waiting file planted in `folder` under the name the kit uses for `work`, and its line."""
        with mock.patch.object(tempfile, "tempdir", self.tmp.name):
            name = mod.pending_log_file(work).name
        line = f"{now()} planted line\n"   # fresh: only the folder check keeps it out
        (folder / name).write_text(line)
        return folder / name, line

    def test_waiting_folder_of_another_user_is_never_read_or_touched(self):
        mod = load_intent()
        folder = Path(self.tmp.name) / "lodestar-pending-logs"
        folder.mkdir(mode=0o700)
        work = self.r.work
        planted, line = self.planted(mod, folder, work)
        work.mkdir(parents=True)
        with mock.patch.object(tempfile, "tempdir", self.tmp.name), \
                mock.patch.object(mod, "owner_ok", lambda p: Path(p) != folder):
            mod.append_log(work, work / ".hooks.log", f"{now()} approved INTENT.md\n")
        self.assertNotIn("planted line", (work / ".hooks.log").read_text())
        self.assertIn("approved INTENT.md", (work / ".hooks.log").read_text())
        self.assertEqual(planted.read_text(), line)     # left where it is: not moved, not deleted

    def test_symlinked_waiting_folder_is_never_read_or_touched(self):
        mod = load_intent()
        elsewhere = Path(self.tmp.name) / "elsewhere"
        elsewhere.mkdir(mode=0o700)
        (Path(self.tmp.name) / "lodestar-pending-logs").symlink_to(elsewhere)
        planted, line = self.planted(mod, elsewhere, self.r.work.resolve())   # the hook sees git's resolved root
        self.r.work.mkdir(parents=True)
        (self.r.work / "INTENT.md").write_text("Flow: behaviours\nSize: S\nStatus: active\n\n## Goal\nAdd.\n")
        self.hook("post-tool", self.write_intent_md())   # logs "approved", with the working folder there
        log = (self.r.work / ".hooks.log").read_text()
        self.assertIn("approved .claude/work/main/INTENT.md", log)
        self.assertNotIn("planted line", log)
        self.assertEqual(planted.read_text(), line)
        self.assertEqual(sorted(p.name for p in elsewhere.iterdir()), [planted.name])

    def test_symlinked_waiting_folder_is_never_written(self):
        elsewhere = Path(self.tmp.name) / "elsewhere"
        elsewhere.mkdir(mode=0o700)
        (Path(self.tmp.name) / "lodestar-pending-logs").symlink_to(elsewhere)
        res = self.hook("pre-tool", self.write_intent_md())
        self.assertEqual(self.r.decision(res), "ask")    # the hook still answers
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assertFalse(self.r.work.exists())


class StopReasonDeletedIntent(unittest.TestCase):
    """B5: a deleted INTENT.md in the behaviour flow is named as such, and the session stays held."""

    def held(self, r):
        r.hook("post-tool", dict(r.edit("app.py"), **SID))   # this session changed something: it is held
        return r

    def stops(self, r, n=3):
        env = dict(NO_BELL, INTENT_MAX_BLOCKS=str(n))
        for i in range(1, n + 1):
            res = r.hook("stop", SID, env=env)
            self.assertEqual(res.returncode, 2, f"stop {i} let through: {res.stdout}")
            yield json.loads(res.stdout)["reason"], res.stderr

    def test_behaviour_flow_names_intent_md_and_stays_held(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        self.held(r)
        (r.work / "INTENT.md").unlink()
        for reason, stderr in self.stops(r):
            self.assertIn("\n✗ .claude/work/main/INTENT.md is missing: restore the approved version", reason)
            self.assertNotIn("criteria.json", reason)
            self.assertIn("INTENT.md is missing", stderr)

    def test_behaviour_flow_unreadable_intent_md_still_says_so(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        self.held(r)
        (r.work / "INTENT.md").unlink()
        (r.work / "INTENT.md").mkdir()                     # present but not a file: can't be read
        for reason, _ in self.stops(r):
            self.assertIn("\n✗ .claude/work/main/INTENT.md can't be read (IsADirectoryError): fix it", reason)
            self.assertNotIn("is missing", reason)
            self.assertNotIn("criteria.json", reason)

    def test_behaviour_flow_intent_md_that_lost_its_flow_is_not_called_missing(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        self.held(r)
        (r.work / "INTENT.md").write_text("# Goal\nAdd two numbers.\n")   # no Flow line, no Behaviours
        for reason, _ in self.stops(r):
            self.assertNotIn("INTENT.md is missing", reason)   # it is there; held either way (stops())

    def test_behaviour_flow_dangling_symlink_intent_md_is_not_called_missing(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        self.held(r)
        (r.work / "INTENT.md").unlink()
        (r.work / "INTENT.md").symlink_to(r.work / "nowhere.md")   # there, but pointing at nothing
        for reason, _ in self.stops(r):
            self.assertNotIn("is missing", reason)
            self.assertIn("\n✗ .claude/work/main/INTENT.md can't be read", reason)

    def test_criteria_flow_still_names_criteria_json(self):
        r = Repo()
        r.write_intent(verify="false"); r.approve()
        self.held(r)
        (r.work / "criteria.json").unlink()
        for reason, _ in self.stops(r):
            self.assertIn("\n✗ .claude/work/main/criteria.json is missing or not valid JSON", reason)
            self.assertNotIn("INTENT.md is missing", reason)

    def test_criteria_flow_with_both_files_deleted_names_criteria_json(self):
        r = Repo()
        r.write_intent(verify="false"); r.approve()
        self.held(r)
        (r.work / "criteria.json").unlink()
        (r.work / "INTENT.md").unlink()                    # the record shows criteria.json was approved
        for reason, _ in self.stops(r):
            self.assertIn("\n✗ .claude/work/main/criteria.json is missing or not valid JSON", reason)
            self.assertNotIn("INTENT.md is missing", reason)


if __name__ == "__main__":
    unittest.main()
