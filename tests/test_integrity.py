"""The file-integrity manifest (intent-mode/integrity.py): a verdict, a mapping, a review or a seal changed by anything
but Lodestar or its own agent stops counting, and counts again once that agent rewrites it (B14); what the manifest
answers, also with writers at the same time or a manifest that can't be read (B15); a task from the version before it
keeps what its records still vouch for (B16). What a changed approval record does is in tests/test_shell_guard.py (B9).
Run: python3 -m unittest -v tests.test_integrity"""
import importlib.util, json, os, subprocess, sys, tempfile, threading, unittest, warnings
from pathlib import Path
from unittest import mock
warnings.simplefilter("ignore", ResourceWarning)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_intent import ROOT, Repo   # noqa: E402
from tests.test_behaviour_flow import BRepo, key_of, previous_version   # noqa: E402

TESTS = "tests/test_behaviours.py"          # the test file write_behaviours() maps
REVIEW = f"reviews/promises/{key_of(TESTS)}.md"
DRAFT = "- B1: Given two numbers, when they are added, then their sum is returned\n"
MAPPING = "- [B1] edge: negative numbers\n"
TOO_DEEP = "[" * 200_000   # valid so far, but nested deeper than the JSON reader follows: RecursionError


def load(name):
    spec = importlib.util.spec_from_file_location(f"lodestar_{name}_for_tests", ROOT / "intent-mode" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


INTEGRITY, KIT = load("integrity"), load("intent")


def finished():
    """A behaviour-flow task that is done: mapped, approved, reviewed by two, with a PASS. check exits 0."""
    r = BRepo()
    r.work.mkdir(parents=True)
    (r.work / "draft.md").write_text("## Behaviours\n" + DRAFT)
    map_it(r)
    r.write_behaviours(behaviours=(DRAFT.strip(),)); r.approve(); r.accept_all(); r.eval_pass()
    return r


def map_it(r):
    """example-mapper writes mapping.md through the edit tools."""
    (r.work / "mapping.md").write_text(MAPPING)
    r.hook("post-tool", dict(r.edit(r.rel_work("mapping.md"), "Write"), agent_type="example-mapper"))


def spoil(f):
    """Changes a file the way a stray command would: still well formed, so that only its fingerprint tells."""
    if f.suffix == ".md":
        f.write_text(f.read_text() + "\n- added by hand\n")
    else:
        f.write_text(json.dumps(json.loads(f.read_text()), indent=3))


class TestChangedOutsideNoLongerCounts(unittest.TestCase):
    """B14."""

    def test_a_verdict_a_review_or_a_seal(self):
        for name, why, again in (
                ("eval.md", "PASS verdict not recorded by the intent-evaluator agent", BRepo.eval_pass),
                (".eval-seal", "PASS verdict not recorded by the intent-evaluator agent", BRepo.eval_pass),
                (REVIEW, "promises: not sealed", lambda r: r.review(TESTS, "promises")),
                (".review-seals.json", "were changed outside Lodestar", BRepo.accept_all)):
            with self.subTest(name=name):
                r = finished()
                res = r.check()
                self.assertEqual(res.returncode, 0, res.stdout)
                spoil(r.work / name)
                res = r.check()
                self.assertEqual(res.returncode, 1, res.stdout)
                self.assertIn(why, res.stdout)
                self.assertEqual(r.hook("stop").returncode, 2)
                self.assertEqual(r.hook("stop").returncode, 2)   # and it stays held
                again(r)
                res = r.check()
                self.assertEqual(res.returncode, 0, res.stdout)


class TestDeletedNoLongerCounts(unittest.TestCase):
    """B14, for a file that is gone."""

    def test_a_verdict_a_review_or_a_seal(self):
        for name, why, again in (
                ("eval.md", "no verdict from the independent evaluator", BRepo.eval_pass),
                (".eval-seal", "PASS verdict not recorded by the intent-evaluator agent", BRepo.eval_pass),
                (REVIEW, "promises: no review", lambda r: r.review(TESTS, "promises")),
                (".review-seals.json", "promises: not sealed", BRepo.accept_all)):
            with self.subTest(name=name):
                r = finished()
                (r.work / name).unlink()
                res = r.check()
                self.assertEqual(res.returncode, 1, res.stdout)
                self.assertIn(why, res.stdout)
                self.assertEqual(r.hook("stop").returncode, 2)
                again(r)
                self.assertEqual(r.check().returncode, 0)


class TestDamagedNoLongerCounts(unittest.TestCase):
    """B14, for a file that can't even be read as text: Stop must not trip over it and let the session go."""

    def test_a_verdict_a_review_or_a_seal(self):
        for name in ("eval.md", ".eval-seal", REVIEW, ".review-seals.json"):
            for damage in ("bytes", "folder"):
                with self.subTest(name=name, damage=damage):
                    r = finished()
                    f = r.work / name
                    if damage == "bytes":
                        f.write_bytes(f.read_bytes() + b"\xff\n")   # not UTF-8
                    else:
                        f.unlink(); f.mkdir()
                    for _ in range(2):
                        res = r.hook("stop")
                        self.assertEqual(res.returncode, 2, res.stderr)
                        self.assertNotIn("internal error", res.stderr)
                    res = r.check()
                    self.assertEqual((res.returncode, res.stdout.strip().splitlines()[-1:]), (1, ["NOT DONE."]), res.stderr)
                    if name == "eval.md":
                        self.assertIn("the verdict can't be read", res.stdout)
                    if damage == "bytes" and name.startswith(("eval", ".eval")):
                        r.eval_pass()   # the evaluator writes it again
                        self.assertEqual(r.check().returncode, 0)


class TestWhoVouches(unittest.TestCase):
    """B14: only Lodestar and the agent a file belongs to, each for its own file."""

    def test_a_new_review_does_not_vouch_for_changed_seals(self):
        """Sealing a new review must not turn the other seal, which someone rewrote, into a good one."""
        r = finished()
        seals = r.work / ".review-seals.json"
        spoil(seals)
        r.review(TESTS, "tests")
        self.assertEqual(list(json.loads(seals.read_text())), [f"tests/{key_of(TESTS)}"])
        out = r.check().stdout
        self.assertIn("review pending", out)
        self.assertIn("promises: not sealed", out)
        self.assertIn("tests: ACCEPT", out)

    def test_a_review_that_could_not_be_sealed_costs_only_itself(self):
        """The seals of every review share one file: a full disk while sealing one must not void the others."""
        r, rel = finished(), "tests/test_another.py"
        r.write_file(rel, "# covers B1\n")
        tmap = json.loads((r.work / "test-map.json").read_text())
        r.write_map(dict(tmap, **{rel: {"supporting": True}}))
        r.eval_pass()
        ctx = KIT.Ctx(str(r.path))
        f = r.work / "reviews" / "tests" / (key_of(rel) + ".md")
        f.write_text("VERDICT: ACCEPT\n")
        behaviours, why = KIT.behaviours_module()
        self.assertIsNone(why)
        write = behaviours.integrity.write

        def full_disk(work, name, text):   # at the seals themselves: the reviewer's list was written just before
            if name == behaviours.SEALS_NAME:
                raise OSError("No space left on device")
            return write(work, name, text)
        with mock.patch.object(behaviours.integrity, "write", side_effect=full_disk):
            KIT.seal_review_write(ctx, "tests", f.name)
        self.assertIn("review not sealed: OSError", (r.work / ".hooks.log").read_text())
        failing = [line for line in r.check().stdout.splitlines() if line.startswith("✗")]
        self.assertEqual(len(failing), 1, failing)   # the two ACCEPTs of TESTS still stand
        self.assertIn(f"{rel} review pending", failing[0])
        self.assertIn("test-reviewer-tests: not sealed", failing[0])
        for name in ("promises", "tests"):
            r.review(rel, name)
        self.assertEqual(r.check().returncode, 0)

    def test_malformed_seals_count_for_nothing_even_vouched_for(self):
        behaviours, _ = KIT.behaviours_module()
        with tempfile.TemporaryDirectory() as tmp:
            for text in ("[]", '{"promises/x": 1}', "{not json"):
                (Path(tmp) / ".review-seals.json").write_text(text)
                INTEGRITY.record(tmp, ".review-seals.json")
                self.assertIsNone(behaviours.read_seals(tmp), text)

    def test_only_the_right_agent_vouches(self):
        """The same file written by the main session is not taken as the evaluator's or the mapper's."""
        r = finished()
        for name in ("eval.md", "mapping.md", REVIEW):
            spoil(r.work / name)
            r.hook("post-tool", r.edit(r.rel_work(name), "Write"))
            self.assertEqual(INTEGRITY.state(r.work, name), "changed", name)
        r.hook("post-tool", dict(r.edit(r.rel_work(REVIEW), "Write"), agent_type="test-reviewer-tests"))
        self.assertEqual(INTEGRITY.state(r.work, REVIEW), "changed")   # another reviewer isn't its own either

    def test_a_seal_holds_only_its_note(self):
        """What a report was written for; whether the report itself changed is the manifest's to say."""
        r = finished()
        self.assertEqual(set(json.loads((r.work / ".eval-seal").read_text())), {"tree", "at"})
        self.assertEqual(set(json.loads((r.work / ".mapping-seal").read_text())), {"behaviours", "critical"})
        for key, seal in json.loads((r.work / ".review-seals.json").read_text()).items():
            self.assertEqual(set(seal), {"file", "req", "mutants"}, key)

    def test_a_verdict_voided_by_new_requirements_is_not_reported(self):
        """Lodestar deletes it itself: nothing was changed from outside."""
        r = finished()
        r.write_behaviours(behaviours=(DRAFT.strip() + " exactly",))
        r.approve()
        self.assertFalse((r.work / "eval.md").exists())
        self.assertNotIn("outside Lodestar", r.cli("status").stdout)


class TestMappingChangedOutside(unittest.TestCase):
    """B14, for the mapping."""

    def test_a_mapping_or_its_seal(self):
        for name in ("mapping.md", ".mapping-seal"):
            for change in (spoil, Path.unlink):
                with self.subTest(name=name, change=change.__name__):
                    r = finished()
                    self.assertIn("[done] Example Mapping", r.check().stdout)
                    change(r.work / name)
                    self.assertIn("Example Mapping: not run", r.check().stdout)
                    map_it(r)
                    self.assertIn("[done] Example Mapping", r.check().stdout)


class TestTheManifest(unittest.TestCase):
    """B15."""

    def folder(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = Path(tmp.name)
        for name in ("a", "b"):
            (work / name).write_text(name)
        INTEGRITY.record(work, "a", "b")
        return work

    def test_each_state(self):
        work = self.folder()
        (work / "sub").mkdir()
        (work / "sub" / "c.md").write_text("c")
        self.assertEqual([INTEGRITY.state(work, n) for n in ("a", "b", "sub/c.md", "nothing")],
                         ["same", "same", "unrecorded", "unrecorded"])
        self.assertEqual(INTEGRITY.changed(work), [])
        INTEGRITY.record(work, "sub/c.md")
        self.assertEqual(INTEGRITY.state(work, "sub/c.md"), "same")
        (work / "a").write_text("A")
        (work / "b").unlink()
        self.assertEqual([INTEGRITY.state(work, n) for n in ("a", "b", "sub/c.md")], ["changed", "missing", "same"])
        self.assertEqual(INTEGRITY.changed(work), ["a", "b"])
        INTEGRITY.record(work, "a", "b")   # a is vouched for again, b leaves the manifest
        self.assertEqual([INTEGRITY.state(work, n) for n in ("a", "b")], ["same", "unrecorded"])
        self.assertEqual(INTEGRITY.changed(work), [])

    def test_a_file_that_became_a_folder_or_a_broken_link_is_not_the_same(self):
        work = self.folder()
        for name in ("a", "b"):
            (work / name).unlink()
        (work / "a").mkdir()
        (work / "b").symlink_to(work / "gone")
        self.assertEqual(INTEGRITY.changed(work), ["a", "b"])

    def test_a_manifest_that_cannot_be_read_vouches_for_nothing(self):
        for text in ("{not json", "[]", '{"a": 1}', "null", "", TOO_DEEP):
            with self.subTest(text=text[:20]):
                work = self.folder()
                (work / ".integrity.json").write_text(text)
                self.assertEqual([INTEGRITY.state(work, n) for n in ("a", "nothing")], ["changed", "changed"])
                self.assertEqual(INTEGRITY.changed(work), [".integrity.json"])
                INTEGRITY.record(work, "a")   # starts again, with that file only
                self.assertEqual([INTEGRITY.state(work, n) for n in ("a", "b")], ["same", "unrecorded"])

    def test_a_write_cut_short_never_looks_like_a_change(self):
        """write() replaces three files in turn (manifest, record, manifest): killed at any of them, the record on disk,
        old or new, is still vouched for. A full disk puts the manifest back as it was."""
        for killed_at in (0, 1, 2):
            with self.subTest(killed_at=killed_at):
                work, calls, replace = self.folder(), [], INTEGRITY.os.replace

                def killed(src, dst):
                    calls.append(dst)
                    if len(calls) == killed_at + 1:
                        raise KeyboardInterrupt
                    self.assertEqual(INTEGRITY.state(work, "a"), "same")   # what another session would read
                    replace(src, dst)
                with mock.patch.object(INTEGRITY.os, "replace", killed), self.assertRaises(KeyboardInterrupt):
                    INTEGRITY.write(work, "a", "new")
                self.assertEqual((work / "a").read_text(), "a" if killed_at < 2 else "new")
                self.assertEqual(INTEGRITY.changed(work), [])
                INTEGRITY.write(work, "a", "newer")
                self.assertEqual(INTEGRITY.changed(work), [])
                (work / "a").write_text("a")   # an older text is not vouched for once the write is complete
                self.assertEqual(INTEGRITY.state(work, "a"), "changed")
        work, whole = self.folder(), INTEGRITY.write_whole
        before = INTEGRITY.read(work)

        def full(path, data):
            if path.name == "a":
                raise OSError("No space left on device")
            whole(path, data)
        with mock.patch.object(INTEGRITY, "write_whole", full), self.assertRaises(OSError):
            INTEGRITY.write(work, "a", "new")
        self.assertEqual((INTEGRITY.read(work), INTEGRITY.state(work, "a")), (before, "same"))

    def test_a_reader_between_two_writes_looks_again(self):
        work = self.folder()
        stale = INTEGRITY.read(work)
        INTEGRITY.write(work, "a", "new")
        with mock.patch.object(INTEGRITY, "read", side_effect=[stale, INTEGRITY.read(work)]):
            self.assertEqual(INTEGRITY.state(work, "a"), "same")

    def test_recordings_at_the_same_time_are_all_kept(self):
        work = self.folder()
        code = ("import importlib.util, sys\nfrom pathlib import Path\n"
                "spec = importlib.util.spec_from_file_location('m', sys.argv[1])\n"
                "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
                "work = Path(sys.argv[2])\n"
                "for i in range(40):\n"
                "    name = f'{sys.argv[3]}{i}'\n"
                "    if i % 2: m.write(work, name, name)\n"
                "    else: (work / name).write_text(name); m.record(work, name)\n")
        writers = [subprocess.Popen([sys.executable, "-c", code, str(ROOT / "intent-mode" / "integrity.py"), str(work), w])
                   for w in "wxyz"]
        self.assertEqual([p.wait() for p in writers], [0] * 4)
        self.assertEqual(len(INTEGRITY.read(work)), 2 + 4 * 40)
        self.assertEqual(INTEGRITY.changed(work), [])
        self.assertEqual([f.name for f in work.glob(".integrity.json*")], [".integrity.json"])   # nothing left behind

    def test_every_writer_waits_for_its_lock(self):
        """Without counting on two processes meeting: the lock is held from here, and the writer must wait for it."""
        work, r = self.folder(), finished()
        behaviours, _ = KIT.behaviours_module()
        intent = behaviours.parse_intent((r.work / "INTENT.md").read_text())
        tmap, _ = behaviours.load_map(r.work)
        for name, folder, call in (
                ("record", work, lambda: INTEGRITY.record(work, "a")),
                ("write", work, lambda: INTEGRITY.write(work, "a", "new")),
                ("seal_review", r.work / "reviews",
                 lambda: behaviours.seal_review(r.path, r.work, intent, tmap, "promises", TESTS))):
            with self.subTest(writer=name):
                writer = threading.Thread(target=call, daemon=True)
                with INTEGRITY.FolderLock(folder):
                    writer.start()
                    writer.join(1)
                    self.assertTrue(writer.is_alive(), "it didn't wait")
                writer.join(60)
                self.assertFalse(writer.is_alive(), "it never got the lock")

    def test_both_reviews_at_the_same_time_count(self):
        r = finished()
        (r.work / ".review-seals.json").unlink()   # a first round: a seal that is lost leaves no older one behind it
        INTEGRITY.record(r.work, ".review-seals.json")
        payloads = []
        for model in ("promises", "tests"):
            f = r.work / "reviews" / model / (key_of(TESTS) + ".md")
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(f"VERDICT: REJECT\n## Blocking\n1. found by {model}\n")
            payloads.append(json.dumps(dict(r.edit(r.rel_work(f"reviews/{model}/{f.name}"), "Write"), cwd=str(r.path),
                                            agent_type=f"test-reviewer-{model}")))
        hooks = [subprocess.Popen([sys.executable, str(ROOT / "intent-mode" / "intent.py"), "post-tool"], cwd=r.path,
                                  stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True) for _ in payloads]
        for hook, payload in zip(hooks, payloads):
            hook.stdin.write(payload)
            hook.stdin.close()
        self.assertEqual([h.wait() for h in hooks], [0] * 2)
        self.assertIn(f"{TESTS} rejected by test-reviewer-promises and test-reviewer-tests", r.check().stdout)
        for name in ("promises", "tests"):   # and no point is lost
            points = json.loads((r.work / ".points" / name / (key_of(TESTS) + ".json")).read_text())["points"]
            self.assertEqual([(p["text"], p["status"]) for p in points], [(f"found by {name}", "open")])

    def test_without_a_lock_it_still_records(self):
        with mock.patch.dict(sys.modules, {"fcntl": None}):   # a platform without it
            work = self.folder()
        self.assertEqual(INTEGRITY.changed(work), [])

    def test_an_unreadable_manifest_never_fails_a_hook(self):
        for text in ("{not json", TOO_DEEP):
            r = finished()
            (r.work / ".integrity.json").write_text(text)
            for sub, payload in (("session-start", {"source": "startup"}), ("prompt", {"prompt": "go on"}),
                                 ("pre-tool", r.edit("app.py")), ("post-tool", r.edit("app.py")),
                                 ("pre-tool", {"tool_name": "Bash", "tool_input": {"command": "ls"}}),
                                 ("subagent-start", {"agent_type": "intent-evaluator"}), ("notification", {}),
                                 ("stop", {}), ("stop", {})):
                with self.subTest(text=text[:20], sub=sub):
                    res = r.hook(sub, payload)
                    self.assertEqual(res.returncode, 2 if sub == "stop" else 0, res.stderr)   # held, not crashed
                    self.assertNotIn("internal error", res.stderr)
            self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py"))), "deny")   # not approved: code waits

    def test_a_manifest_that_cannot_be_written_never_fails_a_hook(self):
        """The approval is then not vouched for: not approved, which the human can repeat, and nothing crashes."""
        r = Repo()
        r.write_intent()
        (r.work / ".integrity.json").mkdir()
        res = r.approve()
        self.assertEqual((res.returncode, "internal error" in res.stderr), (0, False), res.stderr)
        self.assertIn("not recorded in the integrity manifest", (r.work / ".hooks.log").read_text())
        self.assertIn("NOT approved", r.cli("status").stdout)
        (r.work / ".integrity.json").rmdir()
        r.approve()
        self.assertIn("Intent: approved", r.cli("status").stdout)

    def test_status_lists_what_changed_or_says_nothing(self):
        r = finished()
        self.assertNotIn("outside Lodestar", r.cli("status").stdout)
        spoil(r.work / "eval.md")
        (r.work / REVIEW).unlink()
        self.assertIn(f"Changed or deleted outside Lodestar: eval.md, {REVIEW}\n", r.cli("status").stdout)
        (r.work / ".integrity.json").write_text("{not json")
        self.assertIn("Changed or deleted outside Lodestar: .integrity.json\n", r.cli("status").stdout)

    def test_a_partly_installed_plugin_denies_no_edit_but_finishes_nothing(self):
        """Without integrity.py the kit can't tell: an approval still holds (its own bug never becomes a refusal),
        and a verdict isn't taken as intact."""
        r = finished()
        ctx = KIT.Ctx(str(r.path))
        with mock.patch.dict(KIT._MODULES, {"integrity": (None, "integrity.py is missing")}):
            self.assertEqual(ctx.lock_problems(), [])
            self.assertFalse(ctx.intact("eval.md"))
            ctx.vouch("eval.md")            # logged, not raised
            ctx.take_over_records()
        self.assertIn("integrity.py is missing", (r.work / ".hooks.log").read_text())


class TestFromThePreviousVersion(unittest.TestCase):
    """B16."""

    def test_an_untouched_task_keeps_everything(self):
        r = finished()
        previous_version(r)
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertIn("[done] Example Mapping", res.stdout)
        self.assertIsNone(r.decision(r.hook("pre-tool", r.edit("app.py"))))
        self.assertEqual(r.hook("stop").returncode, 0)
        self.assertEqual(sorted(json.loads((r.work / ".integrity.json").read_text())),
                         sorted([".lock.json", "eval.md", ".eval-seal", "mapping.md", ".mapping-seal", REVIEW,
                                 REVIEW.replace("promises", "tests"), ".review-seals.json"]))

    def test_the_first_hook_takes_over_whatever_it_is(self):
        """A hook that writes a record itself must not leave the others out."""
        for sub, payload in (("stop", {}), ("pre-tool", {"tool_name": "Bash", "tool_input": {"command": "ls"}}),
                             ("session-start", {"source": "startup"})):
            with self.subTest(sub=sub):
                r = finished()
                previous_version(r)
                r.hook(sub, payload)
                self.assertEqual(len(INTEGRITY.read(r.work)), 8)   # every file of test_an_untouched_task…
        r = finished()
        previous_version(r)
        map_it(r)
        self.assertEqual(r.check().returncode, 0)

    def test_what_its_records_do_not_vouch_for_does_not_count(self):
        for name, why in (("eval.md", "PASS verdict not recorded by the intent-evaluator agent"),
                          (REVIEW, "promises: not sealed"),
                          ("mapping.md", "Example Mapping: not run")):
            with self.subTest(name=name):
                r = finished()
                previous_version(r)
                spoil(r.work / name)
                out = r.check().stdout
                self.assertIn(why, out)
                self.assertIn("[done] approval", out)
                self.assertEqual(INTEGRITY.state(r.work, name), "unrecorded")

    def test_an_intent_changed_since_its_approval_is_still_not_approved(self):
        r = finished()
        previous_version(r)
        spoil(r.work / "INTENT.md")
        self.assertIn("changed without approval", r.cli("status").stdout)
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py"))), "deny")


class TestPartOfThePreviousVersion(unittest.TestCase):
    """B16, when its records are damaged, few or another branch's."""

    def test_seals_that_cannot_be_read_cost_only_themselves(self):
        for name in (".eval-seal", ".mapping-seal", ".review-seals.json"):
            for text in ("{not json", "[]", "null", '{"promises/x": 1}'):
                with self.subTest(name=name, text=text):
                    r = Repo()
                    r.write_intent(); r.approve(); r.eval_pass()
                    (r.work / name).write_text(text)
                    (r.work / ".integrity.json").unlink()
                    self.assertIn("Intent: approved", r.cli("status").stdout)

    def test_what_a_seal_that_cannot_be_read_covered_does_not_count(self):
        for name, why in ((".eval-seal", "PASS verdict not recorded by the intent-evaluator agent"),
                          (".mapping-seal", "Example Mapping: not run"), (".review-seals.json", "promises: not counted")):
            with self.subTest(name=name):
                r = finished()
                previous_version(r)
                (r.work / name).write_text("{not json")
                out = r.check().stdout
                self.assertIn(why, out)
                self.assertIn("[done] approval", out)

    def test_a_seal_with_no_fingerprint_costs_only_its_own_file(self):
        """Such a seal comes from this version, its manifest deleted since: its report is run again, the rest stays."""
        r = finished()
        previous_version(r)
        seals = json.loads((r.work / ".review-seals.json").read_text())
        del seals[f"tests/{key_of(TESTS)}"]["review"]
        (r.work / ".review-seals.json").write_text(json.dumps(seals))
        (r.work / ".eval-seal").write_text('{"tree": "x"}')
        out = r.check().stdout
        for line in ("[done] approval", "[done] Example Mapping", "promises: ACCEPT", "tests: not sealed",
                     "PASS verdict not recorded by the intent-evaluator agent"):
            self.assertIn(line, out)

    def test_it_is_logged(self):
        r = finished()
        previous_version(r)
        ctx = KIT.Ctx(str(r.path))
        with mock.patch.object(KIT.kit_module("integrity")[0], "record", side_effect=OSError("disk")):
            ctx.take_over_records()
        self.assertIn("integrity manifest not started: OSError: disk", (r.work / ".hooks.log").read_text())
        ctx.take_over_records()
        self.assertIn("integrity manifest started: .lock.json, eval.md, .eval-seal", (r.work / ".hooks.log").read_text())

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root writes anywhere")
    def test_an_approval_holds_when_no_manifest_can_be_written(self):
        """A full disk or a read-only folder at the upgrade: the record is taken as the takeover would have."""
        r = Repo()
        r.write_intent(); r.approve()
        previous_version(r)
        r.work.chmod(0o555)
        try:
            self.assertIn("Intent: approved", r.cli("status").stdout)
            self.assertIsNone(r.decision(r.hook("pre-tool", r.edit("app.py"))))
            self.assertFalse((r.work / ".integrity.json").exists())
        finally:
            r.work.chmod(0o755)

    def test_a_task_never_approved_stays_so(self):
        r = Repo()
        r.write_intent()
        self.assertIn("not approved by the human yet", r.cli("status").stdout)
        self.assertFalse((r.work / ".integrity.json").exists())

    def test_a_finished_task_of_another_branch_is_judged_the_same(self):
        """Session start removes a deleted branch's folder once its task is done: that approval, written by the previous
        version, must still count."""
        r = Repo()
        r.write_intent(status="done"); r.approve()
        previous_version(r)
        other = r.work.parent / "gone-1a2b3c"
        r.work.rename(other)
        lock = json.loads((other / ".lock.json").read_text())
        lock["hashes"] = {k.replace("/main/", f"/{other.name}/"): v for k, v in lock["hashes"].items()}
        lock["requirements"] = {k.replace("/main/", f"/{other.name}/"): v for k, v in lock["requirements"].items()}
        (other / ".lock.json").write_text(json.dumps(lock))
        r.hook("session-start", {"source": "startup"})
        self.assertFalse(other.exists())


if __name__ == "__main__":
    unittest.main()
