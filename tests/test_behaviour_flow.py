"""Behaviour-first intent flow (INTENT.md with Given/When/Then behaviours, one approval).
Run: python3 -m unittest -v tests.test_behaviour_flow"""
import json, os, re, sys, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_intent import ROOT, Repo, run   # noqa: E402

B1 = "- B1: Given two numbers, when they are added, then their sum is returned"
B2 = "- B2 (critical): Given a negative number, when it is added, then the sign is kept"


def intent_text(behaviours=(B1,), checks=("true",), size="S", status="active", flow="behaviours",
                behaviours_section=True, checks_section=True, extra=""):
    """An INTENT.md in the behaviour flow's format; flow=None leaves the Flow line out, checks_section=False
    the ## Checks section."""
    head = ["# Intent: add two numbers", ""]
    if flow:
        head.append(f"Flow: {flow}")
    if size is not None:
        head.append(f"Size: {size}")
    if status is not None:
        head.append(f"Status: {status}")
    body = ["", "## Goal", "Add two numbers.", ""]
    if behaviours_section:
        body += ["## Behaviours", *behaviours, ""]
    if checks_section:
        body += ["## Checks", *[f"- `{c}`" for c in checks], ""]
    return "\n".join(head + body) + extra


GIT_ID = ["-c", "user.email=t@example.com", "-c", "user.name=t"]


class BRepo(Repo):
    def write_behaviours(self, cover=True, **kw):
        """INTENT.md from intent_text(**kw). cover=True also writes what coverage needs: a committed test file
        naming every behaviour id, mapped in test-map.json (committed on the base branch, so the test guard
        doesn't count it as changed)."""
        self.work.mkdir(parents=True, exist_ok=True)
        text = intent_text(**kw)
        (self.work / "INTENT.md").write_text(text)
        if cover:
            ids = sorted(set(re.findall(r"^- (B\d+)", text, re.M)))
            self.write_file("tests/test_behaviours.py", "# covers " + " ".join(ids) + "\n")
            entry = {"behaviours": ids, "command": "true"}
            paths = ["tests/test_behaviours.py"]
            critical = critical_ids(text)
            if critical:   # a critical behaviour needs a target (its mutation report comes with accept_all)
                self.write_file("calc.py", CALC)
                entry["targets"] = {b: "calc.py::add" for b in critical}
                paths.append("calc.py")
            self.commit(*paths)
            self.write_map({"tests/test_behaviours.py": entry})

    def write_file(self, rel, text):
        f = self.path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)

    def write_map(self, tmap):
        self.work.mkdir(parents=True, exist_ok=True)
        (self.work / "test-map.json").write_text(json.dumps(tmap))

    def git(self, *args):
        return run(["git", *GIT_ID, *args], self.path)

    def commit(self, *paths):
        """Commits these paths when they changed (nothing to commit: no commit)."""
        self.git("add", "-A", "--", *paths)
        if self.git("diff", "--cached", "--quiet").returncode:
            self.git("commit", "-q", "-m", "test commit")

    def refresh_work(self):
        """Points self.work at the current branch's working folder (after a rename or a detached HEAD)."""
        out = self.cli("status").stdout
        self.work = Path(out.split("Folder: ")[1].split("\n")[0])

    def rel_work(self, name):
        return str((self.work.resolve() / name).relative_to(self.path.resolve()))

    def approve(self):
        return self.hook("post-tool", self.edit(self.rel_work("INTENT.md")))

    def eval_pass(self):
        (self.work / "eval.md").write_text("VERDICT: PASS\n")
        self.hook("post-tool", dict(self.edit(self.rel_work("eval.md"), "Write"), agent_type="intent-evaluator"))

    def check(self, env=None):
        return run([sys.executable, str(ROOT / "intent-mode" / "intent.py"), "check"], self.path, env=env)

    def review(self, rel, model, verdict="ACCEPT", agent="", tool="Write", body=None):
        """A reviewer's Write of reviews/<name>/<key>.md through the hook path: pre-tool, then the file, then
        post-tool. agent="" means test-reviewer-<name>; None means the main session. `body`: what follows the verdict line.
        Returns the decision."""
        name = f"reviews/{model}/{key_of(rel)}.md"
        payload = dict(self.edit(self.rel_work(name), tool),
                       agent_type=f"test-reviewer-{model}" if agent == "" else agent)
        content = f"VERDICT: {verdict}\n" + (body if body is not None else
                                            "- B1: covered — the test checks it\n\n## Findings\nNone.\n\n## Mutants\nNone.\n")
        payload["tool_input"]["content"] = content
        d = self.decision(self.hook("pre-tool", payload))
        if d != "deny":
            f = self.work / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(content)
            self.hook("post-tool", payload)
        return d

    def mutants(self, rel, env=None):
        return run([sys.executable, str(ROOT / "intent-mode" / "intent.py"), "mutants", rel], self.path, env=env)

    def accept_all(self, names=("promises", "tests")):
        """Both reviewers' sealed ACCEPT for every mapped file that exists (what a done task needs). A file
        claiming a critical behaviour with a Python target gets its mutation report first, as a review of it
        counts only when written after the report."""
        critical = critical_ids((self.work / "INTENT.md").read_text())
        tmap = json.loads((self.work / "test-map.json").read_text())
        for rel, entry in tmap.items():
            if (self.path / rel).is_file():
                targets = entry.get("targets", {})
                if any(b in critical and re.search(r"\.py::.+$", targets.get(b, ""))
                       for b in entry.get("behaviours", [])):
                    self.mutants(rel)   # a broken target fails here and in check: tests expecting done see it
                for m in names:
                    assert self.review(rel, m) != "deny", (rel, m)


def previous_version(r):
    """Turns the task's records into what the version before the integrity manifest left behind: no manifest, and
    each seal holding the fingerprint of the file it vouches for."""
    import hashlib

    def sha(name):
        return hashlib.sha256((r.work / name).read_bytes()).hexdigest()
    for seal, name, field in ((".eval-seal", "eval.md", "eval"), (".mapping-seal", "mapping.md", "mapping")):
        if (r.work / seal).exists():
            (r.work / seal).write_text(json.dumps(dict(json.loads((r.work / seal).read_text()), **{field: sha(name)})))
    seals = r.work / ".review-seals.json"
    if seals.exists():
        seals.write_text(json.dumps({key: dict(seal, review=sha(f"reviews/{key}.md"))
                                     for key, seal in json.loads(seals.read_text()).items()}))
    (r.work / ".integrity.json").unlink()


def drop_snapshot(r):
    """Removes the test snapshot from the approval record: a task approved before Lodestar took one (so before the
    integrity manifest too)."""
    lock = r.work / ".lock.json"
    data = json.loads(lock.read_text())
    data.pop("tests_start", None)
    lock.write_text(json.dumps(data))
    previous_version(r)


def critical_ids(intent):
    """The ids marked (critical) in an INTENT.md text."""
    return re.findall(r"^[-*]\s+(B\d+)\s*\(critical\):", intent, re.M)


def key_of(rel):
    """The review key of a test path, as PLAN.md defines it (independent of the kit's own code)."""
    return rel.replace("%", "%25").replace("/", "%2F")


class FlowSelection(unittest.TestCase):
    def test_flow_line_selects_behaviours(self):
        r = BRepo()
        r.write_behaviours(checks=("echo check-ran",)); r.approve()
        out = r.check().stdout
        self.assertNotIn("no intent written", out)
        self.assertIn("echo check-ran", out)
        self.assertIn("✓", out)

    def test_behaviours_section_without_criteria_selects_behaviours(self):
        r = BRepo()
        r.write_behaviours(flow=None, checks=("echo check-ran",)); r.approve()
        out = r.check().stdout
        self.assertNotIn("no intent written", out)
        self.assertIn("echo check-ran", out)

    def test_criteria_json_selects_criteria_flow(self):
        r = BRepo()
        r.write_intent()   # criteria.json with C1
        (r.work / "INTENT.md").write_text(intent_text(flow=None, checks=("echo behaviour-check",)))
        r.approve()
        out = r.check().stdout
        self.assertIn("C1 add(2,3)==5", out)
        self.assertNotIn("behaviour-check", out)

    def test_flow_criteria_line_without_criteria_json_is_no_intent(self):
        r = BRepo()
        r.write_behaviours(flow="criteria"); r.approve()
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py", "Write"))), "deny")
        self.assertIn("no intent written", r.check().stdout)

    def test_intent_without_flow_or_behaviours_is_no_intent(self):
        r = BRepo()
        r.work.mkdir(parents=True)
        (r.work / "INTENT.md").write_text("# Goal\nAdd two numbers.\n")
        r.approve()
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py", "Write"))), "deny")

    def test_single_intent_approval_allows_code(self):
        r = BRepo()
        r.write_behaviours()
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py", "Write"))), "deny")
        r.approve()
        self.assertNotEqual(r.decision(r.hook("pre-tool", r.edit("app.py", "Write"))), "deny")
        self.assertFalse((r.work / "criteria.json").exists())

    def test_intent_edit_asks_in_behaviour_flow(self):
        r = BRepo()
        r.write_behaviours(); r.approve()
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit(".claude/work/main/INTENT.md"))), "ask")
        # creating a criteria.json beside it is a change of the source of truth too
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit(".claude/work/main/criteria.json", "Write"))), "ask")

    def test_shell_change_of_intent_detected(self):
        r = BRepo()
        r.write_behaviours(); r.approve()
        with (r.work / "INTENT.md").open("a") as f:
            f.write("- B3: Given x, when y, then z\n")
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py"))), "deny")
        self.assertIn("without approval", r.check().stdout)

    def test_parse_intent_fields(self):
        sys.path.insert(0, str(ROOT / "intent-mode"))
        import behaviours
        p = behaviours.parse_intent(intent_text(behaviours=(B1, B2), checks=("true", "claude plugin validate ."),
                                                size="M", extra="Spec: not-a-header-after-sections\n"))
        self.assertEqual(p["flow"], "behaviours")
        self.assertEqual(p["size"], "M")
        self.assertEqual(p["status"], "active")
        self.assertIsNone(p["spec"])
        self.assertEqual([b["id"] for b in p["behaviours"]], ["B1", "B2"])
        self.assertEqual([b["critical"] for b in p["behaviours"]], [False, True])
        self.assertTrue(p["behaviours"][0]["text"].startswith("Given two numbers"))
        self.assertEqual(p["checks"], ["true", "claude plugin validate ."])
        self.assertEqual(p["errors"], [])
        req = behaviours.requirements_text(intent_text(status="done"))
        self.assertEqual(req, behaviours.requirements_text(intent_text(status="active")))
        self.assertNotIn("Status:", req)


class FailSafe(unittest.TestCase):
    def assert_blocked(self, r, *words, env=None):
        res = r.check(env)
        self.assertEqual(res.returncode, 1, res.stdout)
        for w in words:
            self.assertIn(w, res.stdout)
        stop = r.hook("stop", env=env)
        self.assertEqual(stop.returncode, 2, stop.stderr)
        self.assertIn("Not done", stop.stderr)

    def test_flow_conflict_fails_check(self):
        r = BRepo()
        r.write_intent()
        (r.work / "INTENT.md").write_text(intent_text())
        r.approve(); r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 1)
        self.assertIn("conflict", res.stdout)

    def test_no_behaviours_section_blocks(self):
        r = BRepo()
        r.write_behaviours(behaviours_section=False); r.approve(); r.eval_pass()
        self.assert_blocked(r, "## Behaviours")

    def test_empty_behaviours_blocks(self):
        r = BRepo()
        r.write_behaviours(behaviours=()); r.approve(); r.eval_pass()
        self.assert_blocked(r, "empty")

    def assert_held_without_checks(self, r):
        """No command to run is not done: check fails on its own ✗ line and the Stop hook keeps holding."""
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn("✗", res.stdout)
        self.assertIn("## Checks names no command: list the commands the task needs, e.g. the full test suite",
                      res.stdout)
        for _ in range(2):
            stop = r.hook("stop")
            self.assertEqual(stop.returncode, 2, stop.stderr)
            self.assertIn("Not done", stop.stderr)

    def test_no_checks_section_blocks(self):
        r = BRepo()
        r.write_behaviours(checks_section=False); r.approve(); r.accept_all(); r.eval_pass()
        self.assert_held_without_checks(r)

    def test_empty_checks_blocks(self):
        r = BRepo()
        r.write_behaviours(checks=()); r.approve(); r.accept_all(); r.eval_pass()
        self.assert_held_without_checks(r)
        # the approval prompt shows it as an error, not a warning
        write = r.edit(".claude/work/main/INTENT.md", "Write")
        write["tool_input"]["content"] = intent_text(checks=())
        reason = json.loads(r.hook("pre-tool", write).stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("✗ INTENT.md: ## Checks names no command", reason)

    def test_duplicate_ids_block(self):
        r = BRepo()
        r.write_behaviours(behaviours=(B1, B1.replace("two numbers", "two floats"))); r.approve(); r.eval_pass()
        self.assert_blocked(r, "duplicate", "B1")

    def test_malformed_behaviour_blocks(self):
        r = BRepo()
        r.write_behaviours(behaviours=(B1, "- Given nothing, when no id, then this item is malformed"))
        r.approve(); r.eval_pass()
        self.assert_blocked(r, "malformed")

    def test_unknown_size_blocks(self):
        r = BRepo()
        r.write_behaviours(size="XL"); r.approve(); r.eval_pass()
        self.assert_blocked(r, "Size")

    def test_unreadable_intent_blocks_stop(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        (r.work / "INTENT.md").unlink()
        (r.work / "INTENT.md").mkdir()   # present but can't be read as a file
        self.assert_blocked(r)

    def test_unreadable_intent_chmod_blocks_stop(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        f = r.work / "INTENT.md"
        f.chmod(0)
        try:
            self.assert_blocked(r)
        finally:
            f.chmod(0o644)

    def test_intent_unreadable_when_approved_blocks(self):
        r = BRepo()
        r.write_behaviours()
        f = r.work / "INTENT.md"
        f.chmod(0)
        try:
            r.approve(); r.eval_pass()   # the lock records the unreadable state, so only the content check is left
            if os.access(str(f), os.R_OK):   # running as root: chmod can't make it unreadable, it reads as written
                self.assertEqual(r.check().returncode, 0)
                return
            self.assert_blocked(r, "can't be read")
        finally:
            f.chmod(0o644)

    def test_import_failure_fails_check(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        env = {"INTENT_BEHAVIOURS_MODULE": "nonexistent"}
        self.assert_blocked(r, "behaviour flow can't be evaluated", env=env)

    def test_import_failure_keeps_done_session_held(self):
        r = BRepo()
        r.write_behaviours(status="done"); r.approve()
        self.assertEqual(r.hook("stop", env={"INTENT_BEHAVIOURS_MODULE": "nonexistent"}).returncode, 2)

    def test_unreadable_test_map_blocks(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        (r.work / "test-map.json").unlink()
        (r.work / "test-map.json").mkdir()   # present but can't be read as a file
        self.assert_blocked(r, "test-map.json")

    def test_invalid_json_test_map_blocks(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        (r.work / "test-map.json").write_text("{not json")
        self.assert_blocked(r, "test-map.json", "JSON")

    def test_missing_test_map_blocks(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        (r.work / "test-map.json").unlink()
        self.assert_blocked(r, "test-map.json")

    def test_import_failure_never_touches_criteria_flow(self):
        r = BRepo()
        r.write_intent(); r.approve(); r.eval_pass()
        env = {"INTENT_BEHAVIOURS_MODULE": "nonexistent"}
        self.assertEqual(r.check(env).returncode, 0)
        self.assertEqual(r.hook("stop", env=env).returncode, 0)


class StatusAndSize(unittest.TestCase):
    def test_status_done_lets_stop_through(self):
        r = BRepo()
        r.write_behaviours(checks=("false",), status="done"); r.approve()
        self.assertEqual(r.hook("stop").returncode, 0)

    def test_status_active_keeps_failing_session_held(self):
        r = BRepo()
        r.write_behaviours(checks=("false",)); r.approve()
        res = r.hook("stop")
        self.assertEqual(res.returncode, 2)
        self.assertIn("Not done", res.stderr)
        self.assertEqual(r.hook("stop").returncode, 2)   # still held on the next Stop

    def test_compliant_behaviour_task_is_done(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.accept_all(); r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertEqual(r.hook("stop").returncode, 0)

    def test_status_only_change_keeps_verdict(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.accept_all(); r.eval_pass()
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit(".claude/work/main/INTENT.md"))), "ask")
        r.write_behaviours(status="done"); r.approve()
        self.assertTrue((r.work / "eval.md").exists())
        self.assertEqual(r.check().returncode, 0)

    def test_status_shell_change_detected(self):
        r = BRepo()
        r.write_behaviours(); r.approve()
        r.write_behaviours(status="done")   # not through an approved edit
        self.assertIn("without approval", r.check().stdout)
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit("app.py"))), "deny")

    def test_behaviour_change_drops_verdict(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        r.write_behaviours(behaviours=(B1.replace("sum", "total"),)); r.approve()
        self.assertFalse((r.work / "eval.md").exists())

    def test_size_L_requires_trace(self):
        r = BRepo()
        extra = "\n## Clarifications\nNone.\n\n## Out of scope\nNone.\n\n## Edge cases\nNone.\n"
        r.write_behaviours(behaviours=(B1, B2), size="L", extra=extra); r.approve(); r.accept_all(); r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 1)
        self.assertIn("trace.md", res.stdout)
        (r.work / "trace.md").write_text("B1 -> add() -> test_add\n")
        self.assertIn("B2", r.check().stdout)   # the trace must name every behaviour
        (r.work / "trace.md").write_text("B1 -> add() -> test_add\nB2 -> add() -> test_sign\n")
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_close_works_in_behaviour_flow(self):
        r = BRepo()
        r.write_behaviours(status="done"); r.approve(); r.accept_all(); r.eval_pass()
        res = r.cli("close", "--if-finished", "--yes")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(r.work.exists(), res.stdout)

    def test_close_if_finished_waits_for_status_done(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        res = r.cli("close", "--if-finished", "--yes")
        self.assertIn("isn't marked done", res.stdout)
        self.assertIn("INTENT.md", res.stdout)
        self.assertTrue(r.work.exists())

    def test_existing_criteria_task_unchanged(self):
        r = BRepo()
        r.write_intent(); r.approve(); r.eval_pass()
        self.assertEqual(r.check().returncode, 0)
        self.assertEqual(r.hook("stop").returncode, 0)


B3 = "- B3: Given a float, when it is added, then the result is a float"


class ExampleMapping(unittest.TestCase):
    MAPPING = "- [B1] edge case: what about overflow?\n- [B2] question: is zero negative?\n"

    def draft(self, r, *behaviours):
        r.work.mkdir(parents=True, exist_ok=True)
        (r.work / "draft.md").write_text("# Draft\n\n## Behaviours\n" + "\n".join(behaviours) + "\n")

    def map_it(self, r, agent="example-mapper", content=None):
        """The agent's Write of mapping.md: pre-tool, then the file, then post-tool. Returns the pre-tool decision."""
        payload = dict(r.edit(".claude/work/main/mapping.md", "Write"), agent_type=agent)
        payload["tool_input"]["content"] = content or self.MAPPING
        d = r.decision(r.hook("pre-tool", payload))
        if d != "deny":
            (r.work / "mapping.md").write_text(content or self.MAPPING)
            r.hook("post-tool", payload)
        return d

    def prompt(self, r, env=None, **kw):
        """The approval prompt (decision, reason) for writing INTENT.md with intent_text(**kw)."""
        payload = r.edit(".claude/work/main/INTENT.md", "Write")
        payload["tool_input"]["content"] = intent_text(**kw)
        out = json.loads(r.hook("pre-tool", payload, env=env).stdout)["hookSpecificOutput"]
        return out["permissionDecision"], out["permissionDecisionReason"]

    def test_main_session_cannot_write_mapping(self):
        r = BRepo()
        self.draft(r, B1)
        self.assertEqual(self.map_it(r, agent=None), "deny")
        self.assertFalse((r.work / "mapping.md").exists())

    def test_other_agent_cannot_write_mapping(self):
        r = BRepo()
        self.draft(r, B1)
        self.assertEqual(self.map_it(r, agent="intent-evaluator"), "deny")
        edit = dict(r.edit(".claude/work/main/mapping.md", "Edit"), agent_type="intent-implementer")
        self.assertEqual(r.decision(r.hook("pre-tool", edit)), "deny")

    def test_namespaced_mapper_may_write_mapping(self):
        r = BRepo()
        self.draft(r, B1)
        self.assertNotEqual(self.map_it(r, agent="lodestar:example-mapper"), "deny")
        self.assertTrue((r.work / ".mapping-seal").exists())

    def test_mapper_write_is_sealed_with_draft_behaviours(self):
        import hashlib
        r = BRepo()
        self.draft(r, B1, B2)
        self.assertNotEqual(self.map_it(r), "deny")
        seal = json.loads((r.work / ".mapping-seal").read_text())

        def sha(t):
            return hashlib.sha256(t.encode()).hexdigest()
        self.assertEqual(seal["behaviours"], {
            "B1": sha("Given two numbers, when they are added, then their sum is returned"),
            "B2": sha("Given a negative number, when it is added, then the sign is kept")})
        manifest = json.loads((r.work / ".integrity.json").read_text())   # what vouches for the mapping's own text
        self.assertEqual(manifest["mapping.md"], sha(self.MAPPING))
        self.assertEqual(manifest[".mapping-seal"], sha((r.work / ".mapping-seal").read_text()))

    def test_seal_is_kit_only(self):
        r = BRepo()
        r.work.mkdir(parents=True)
        for name in (".mapping-seal", ".metrics.jsonl", ".review-seals.json", ".mutants/tests%2Ftest_a.py.json"):
            for agent in (None, "example-mapper"):
                payload = dict(r.edit(".claude/work/main/" + name, "Write"), agent_type=agent)
                self.assertEqual(r.decision(r.hook("pre-tool", payload)), "deny", name)
            def shell(cmd):
                return r.hook("pre-tool", {"tool_name": "Bash", "tool_input": {"command": cmd}})
            self.assertEqual(r.decision(shell(f"echo x > .claude/work/main/{name}")), "deny", name)
            res = shell(f"rm .claude/work/main/{name}")   # free: a seal that is gone vouches for nothing (below)
            self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "", ""), name)
        self.draft(r, B1)
        self.map_it(r)
        self.assertNotIn("Example Mapping: not run.", self.prompt(r)[1])
        (r.work / ".mapping-seal").unlink()
        self.assertIn("Example Mapping: not run.", self.prompt(r)[1])
        q = BRepo()
        q.write_behaviours(); q.approve(); q.accept_all()
        self.assertNotIn("review pending", q.check().stdout)
        (q.work / ".review-seals.json").unlink()
        self.assertIn("review pending", q.check().stdout)

    def test_shell_forged_mapping_counts_as_not_run(self):
        r = BRepo()
        self.draft(r, B1, B2)
        (r.work / "mapping.md").write_text(self.MAPPING)   # no mapper run, no seal
        self.assertIn("Example Mapping: not run.", self.prompt(r, behaviours=(B1, B2))[1])
        self.map_it(r)
        (r.work / "mapping.md").write_text("- [B1] question: forged\n")   # rewritten after the sealed run
        self.assertIn("Example Mapping: not run.", self.prompt(r, behaviours=(B1, B2))[1])
        bash = {"tool_name": "Bash", "tool_input": {"command": "echo x > .claude/work/main/mapping.md"}}
        self.assertEqual(r.decision(r.hook("pre-tool", bash)), "deny")

    def test_unreadable_seal_counts_as_not_run(self):
        r = BRepo()
        self.draft(r, B1)
        self.map_it(r)
        (r.work / ".mapping-seal").write_text("{not json")
        self.assertIn("Example Mapping: not run.", self.prompt(r)[1])

    def test_mapper_model_is_sonnet(self):
        text = (ROOT / "agents" / "example-mapper.md").read_text()
        self.assertTrue(text.startswith("---\n"))
        pairs = [line.split(":", 1) for line in text.split("---\n")[1].splitlines() if ":" in line]
        front = {k.strip(): v.strip() for k, v in pairs}
        self.assertEqual(front["name"], "example-mapper")
        self.assertEqual(front["model"], "sonnet")
        self.assertTrue(front["description"])
        self.assertEqual([t.strip() for t in front["tools"].split(",")], ["Read", "Grep", "Glob", "Write"])
        self.assertIn("mapping.md", text)
        self.assertIn("draft.md", text)

    def test_prompt_says_ran_on_these_behaviours(self):
        r = BRepo()
        self.draft(r, B1, B2)
        self.map_it(r)
        decision, reason = self.prompt(r, behaviours=(B1, B2))
        self.assertEqual(decision, "ask")
        self.assertIn("Example Mapping: ran on these behaviours.", reason)

    def test_prompt_names_changed_and_added_ids(self):
        r = BRepo()
        self.draft(r, B1, B2)
        self.map_it(r)
        changed = B2.replace("sign is kept", "sign is dropped")
        reason = self.prompt(r, behaviours=(B1, changed, B3))[1]
        self.assertIn("Example Mapping: ran on an earlier draft; changed or added since: B2, B3.", reason)

    def test_critical_flag_change_named(self):
        r = BRepo()
        self.draft(r, B1, B2)
        self.map_it(r)
        b1_critical = B1.replace("- B1:", "- B1 (critical):")
        b2_plain = B2.replace(" (critical)", "")
        reason = self.prompt(r, behaviours=(b1_critical, b2_plain))[1]
        self.assertIn("Example Mapping: ran on an earlier draft; changed or added since: B1, B2.", reason)
        self.assertIn("Example Mapping: ran on these behaviours.", self.prompt(r, behaviours=(B1, B2))[1])

    def test_prompt_says_not_run(self):
        r = BRepo()
        r.work.mkdir(parents=True)
        decision, reason = self.prompt(r)
        self.assertEqual(decision, "ask")
        self.assertIn("Example Mapping: not run.", reason)

    def test_S_task_line_is_informative(self):
        r = BRepo()
        r.work.mkdir(parents=True)
        decision, reason = self.prompt(r, size="S")
        self.assertEqual(decision, "ask")
        self.assertIn("Example Mapping: not run.", reason)
        self.assertIn("informative", reason)
        self.assertNotIn("informative", self.prompt(r, size="L")[1])

    def test_prompt_without_behaviours_module_still_asks(self):
        r = BRepo()
        self.draft(r, B1)
        self.map_it(r)
        decision, reason = self.prompt(r, env={"INTENT_BEHAVIOURS_MODULE": "nonexistent"})
        self.assertEqual(decision, "ask")
        self.assertIn("Example Mapping: can't be judged", reason)

    def test_criteria_flow_prompt_has_no_mapping_line(self):
        r = BRepo()
        r.write_intent(); r.approve()
        payload = r.edit(".claude/work/main/criteria.json", "Write")
        payload["tool_input"]["content"] = (r.work / "criteria.json").read_text()
        reason = json.loads(r.hook("pre-tool", payload).stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertNotIn("Example Mapping", reason)


class FreeFiles(unittest.TestCase):
    NAMES = ("draft.md", "insights-notes.md")

    def test_editing_new_free_files_is_not_a_change(self):
        a, b = {"session_id": "session-A"}, {"session_id": "session-B"}
        r = BRepo()
        r.write_behaviours(checks=("false",)); r.approve()
        r.hook("post-tool", dict(r.edit(".claude/work/main/INTENT.md", "Write"), **a))
        for name in self.NAMES:
            before = (r.work / name).read_text() if (r.work / name).exists() else None
            (r.work / name).write_text("note\n")
            r.hook("post-tool", dict(r.edit(f".claude/work/main/{name}", "Write"), **b))
            if before is None:
                (r.work / name).unlink()
            else:
                (r.work / name).write_text(before)
        self.assertEqual(r.hook("stop", b).returncode, 0)   # session B only touched free files
        r.write_file("calc.py", "x = 1\n")
        r.hook("post-tool", dict(r.edit("calc.py", "Write"), **b))
        self.assertEqual(r.hook("stop", b).returncode, 2)   # a code change still holds it
        self.assertEqual(r.hook("stop", b).returncode, 2)   # and it stays held

    def test_trace_and_plan_edits_hold_session_criteria_flow(self):
        """trace.md and PLAN.md were never free: in the criteria flow an edit to either still holds the
        session. The shell guard lets a write to them through: nothing there is approved or sealed."""
        for name in ("trace.md", "PLAN.md"):
            with self.subTest(name=name):
                sid = {"session_id": "session-" + name}
                r = Repo()
                r.write_intent(verify="false"); r.approve()
                # another session's change starts tracking: Stop now holds only sessions that changed something
                r.hook("post-tool", dict(r.edit(".claude/work/main/INTENT.md", "Write"), session_id="session-other"))
                (r.work / name).write_text("- C1: add\n")
                r.hook("post-tool", dict(r.edit(f".claude/work/main/{name}", "Write"), **sid))
                self.assertEqual(r.hook("stop", sid).returncode, 2)   # held, as before the behaviour flow
                self.assertEqual(r.hook("stop", sid).returncode, 2)   # and it stays held
                shell = {"tool_name": "Bash", "tool_input": {"command": f"cp /dev/null .claude/work/main/{name}"}}
                res = r.hook("pre-tool", shell)
                self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "", ""))   # let through, not crashed

    def test_test_map_edit_holds_session(self):
        """test-map.json is what "done" depends on: editing only it holds the session while check fails,
        yet the edit tools still write it without an approval prompt."""
        sid = {"session_id": "session-map"}
        r = BRepo()
        r.write_behaviours(checks=("false",)); r.approve()
        # another session's change starts tracking: Stop now holds only sessions that changed something
        r.hook("post-tool", dict(r.edit(".claude/work/main/INTENT.md", "Write"), session_id="session-other"))
        pre = r.hook("pre-tool", r.edit(".claude/work/main/test-map.json", "Write"))
        self.assertNotIn(r.decision(pre), ("deny", "ask"))
        r.write_map(json.loads((r.work / "test-map.json").read_text()))
        r.hook("post-tool", dict(r.edit(".claude/work/main/test-map.json", "Write"), **sid))
        self.assertEqual(r.cli("check").returncode, 1)
        self.assertEqual(r.hook("stop", sid).returncode, 2)   # held
        self.assertEqual(r.hook("stop", sid).returncode, 2)   # and it stays held


B10 = "- B10: Given ten numbers, when they are added, then their sum is returned"
CALC = "def add(a, b):\n    return a + b\n\n\nclass Calc:\n    def sub(self, a, b):\n        return a - b\n"


class Coverage(unittest.TestCase):
    def setup(self, behaviours=(B1, B2), files=None, tmap=None):
        """A behaviour-flow task with these test files and map, everything else compliant (evaluated last)."""
        r = BRepo()
        r.write_behaviours(behaviours=behaviours, cover=False)
        r.write_file("calc.py", CALC)
        for rel, text in (files or {}).items():
            r.write_file(rel, text)
        r.commit(".")
        if tmap is not None:
            r.write_map(tmap)
        r.approve()
        if isinstance(tmap, dict):
            r.accept_all()
        r.eval_pass()
        return r

    def assert_fails(self, r, *words):
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        for w in words:
            self.assertIn(w, res.stdout)
        return res.stdout

    def test_uncovered_behaviour_named(self):
        r = self.setup(files={"tests/test_a.py": "# B1\n"},
                       tmap={"tests/test_a.py": {"behaviours": ["B1"], "command": "true"}})
        out = self.assert_fails(r, "B2")
        self.assertIn("✗", [l for l in out.splitlines() if "B2" in l][0])

    def test_missing_file_named(self):
        r = self.setup(files={"tests/test_a.py": "# B1 B2\n"},
                       tmap={"tests/test_a.py": {"behaviours": ["B1", "B2"], "command": "true"},
                             "tests/test_gone.py": {"behaviours": ["B1"], "command": "true"}})
        self.assert_fails(r, "tests/test_gone.py", "missing")

    def test_file_lacking_claimed_id_named(self):
        r = self.setup(files={"tests/test_a.py": "# B1 only\n", "tests/test_b.py": "# B2\n"},
                       tmap={"tests/test_a.py": {"behaviours": ["B1", "B2"], "command": "true"},
                             "tests/test_b.py": {"behaviours": ["B2"], "command": "true"}})
        out = self.assert_fails(r, "tests/test_a.py")
        self.assertTrue(any("tests/test_a.py" in l and "B2" in l and "✗" in l for l in out.splitlines()), out)

    def test_B1_does_not_match_B10(self):
        r = self.setup(behaviours=(B1, B10), files={"tests/test_a.py": "# B10 B11 xB1 B1_\n"},
                       tmap={"tests/test_a.py": {"behaviours": ["B1", "B10"], "command": "true"}})
        out = self.assert_fails(r, "tests/test_a.py")
        line = [l for l in out.splitlines() if "doesn't contain" in l]
        self.assertEqual(len(line), 1, out)
        self.assertIn("tests/test_a.py doesn't contain B1,", line[0])
        self.assertNotIn("B10", line[0])

    def test_fully_covered_task_is_done(self):
        r = self.setup(files={"tests/test_a.py": "# B1\n", "tests/test_b.py": "# B2\n", "tests/helpers.py": "x\n"},
                       tmap={"tests/test_a.py": {"behaviours": ["B1"], "command": "true"},
                             "tests/test_b.py": {"behaviours": ["B2"], "command": "true",
                                                 "targets": {"B2": "calc.py::Calc.sub"}},
                             "tests/helpers.py": {"supporting": True, "command": "true"}})
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_unreadable_map_blocks(self):
        r = self.setup(files={"tests/test_a.py": "# B1 B2\n"}, tmap=["tests/test_a.py"])   # valid JSON, wrong shape
        self.assert_fails(r, "test-map.json")
        (r.work / "test-map.json").write_text(json.dumps({"tests/test_a.py": {"behaviours": "B1 B2"}}))
        self.assert_fails(r, "test-map.json")

    def test_supporting_entry_claiming_behaviours_fails(self):
        r = self.setup(files={"tests/test_a.py": "# B1 B2\n"},
                       tmap={"tests/test_a.py": {"behaviours": ["B1", "B2"], "supporting": True, "command": "true"}})
        self.assert_fails(r, "supporting")

    def test_missing_critical_target_fails(self):
        files = {"tests/test_a.py": "# B1 B2\n"}
        for target in ("calc.py::nope", "nowhere.py::add", "calc.py::Calc.nope", "calc.py"):
            r = self.setup(files=files, tmap={"tests/test_a.py": {"behaviours": ["B1", "B2"], "command": "true",
                                                                  "targets": {"B2": target}}})
            self.assert_fails(r, target)

    def test_non_python_target_noted_not_failed(self):
        r = self.setup(files={"tests/test_a.py": "# B1 B2\n", "src/app.js": "function add(a, b) {}\n"},
                       tmap={"tests/test_a.py": {"behaviours": ["B1", "B2"], "command": "true",
                                                 "targets": {"B2": "src/app.js::add"}}})
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertTrue(any(l.startswith("•") and "src/app.js::add" in l and "not Python" in l
                            for l in res.stdout.splitlines()), res.stdout)
        (r.path / "src" / "app.js").unlink()   # a missing non-Python target fails
        r.eval_pass()
        self.assert_fails(r, "src/app.js::add")


class TestGuard(unittest.TestCase):
    def setup(self):
        """A compliant behaviour-flow task on main (its covering test committed), approved: the test snapshot is
        taken there, so what a test changes afterwards is the task's work."""
        r = BRepo()
        r.write_behaviours()
        r.write_file("tests/test_old.py", "def test_old(): pass\n")
        r.commit(".")
        r.approve()
        return r

    def finish(self, r, tmap_extra=None):
        tmap = json.loads((r.work / "test-map.json").read_text())
        tmap.update(tmap_extra or {})
        r.write_map(tmap)
        r.approve(); r.accept_all(); r.eval_pass()
        return r.check()

    def test_changed_unmapped_test_fails(self):
        r = self.setup()
        r.write_file("tests/test_old.py", "def test_old(): assert True\n")
        res = self.finish(r)
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertTrue(any(l.startswith("✗") and "tests/test_old.py" in l for l in res.stdout.splitlines()),
                        res.stdout)
        r.write_file("tests/test_old.py", "def test_old(): assert True  # B1\n")
        res = self.finish(r, {"tests/test_old.py": {"behaviours": ["B1"], "command": "true"}})
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_committed_change_on_branch_fails(self):
        r = self.setup()
        r.git("checkout", "-q", "-b", "feature")
        old = r.work
        r.refresh_work()
        r.work.mkdir(parents=True)
        for name in ("INTENT.md", "test-map.json"):
            (r.work / name).write_text((old / name).read_text())
        r.approve()   # the feature task's own approval: its snapshot
        r.write_file("spec/thing.spec.ts", "it('works')\n")
        r.write_file("src/helper_test.go", "package src\n")
        r.write_file("web/app.test.js", "test('x')\n")
        r.commit(".")
        res = self.finish(r)
        self.assertEqual(res.returncode, 1, res.stdout)
        for rel in ("spec/thing.spec.ts", "src/helper_test.go", "web/app.test.js"):
            self.assertIn(rel, res.stdout)

    def test_added_test_under_tests_dir_must_be_mapped(self):
        r = self.setup()
        for rel in ("tests/fixtures/data.json", "pkg/test/helpers.py", "ui/__tests__/x.js"):
            r.write_file(rel, "{}\n")
        res = self.finish(r)
        self.assertEqual(res.returncode, 1, res.stdout)
        for rel in ("tests/fixtures/data.json", "pkg/test/helpers.py", "ui/__tests__/x.js"):
            self.assertIn(rel, res.stdout)

    def test_supporting_helper_accepted_route(self):
        r = self.setup()
        r.write_file("tests/conftest.py", "import pytest\n")
        res = self.finish(r, {"tests/conftest.py": {"supporting": True, "command": "true"}})
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_deleted_test_named_in_output(self):
        r = self.setup()
        (r.path / "tests" / "test_old.py").unlink()
        res = self.finish(r)
        self.assertEqual(res.returncode, 0, res.stdout)   # a note, not a failure: the evaluator judges it
        self.assertTrue(any(l.startswith("•") and "deleted test file: tests/test_old.py" in l
                            and "evaluator" in l for l in res.stdout.splitlines()), res.stdout)

    def test_no_base_branch_falls_back_and_says_so(self):
        """A task approved before the snapshot existed keeps the merge-base rule; with no base branch, the root
        commit."""
        r = self.setup()
        r.git("branch", "-m", "main", "trunk")   # no origin, no main, no master
        r.refresh_work()
        r.write_behaviours()
        r.approve()
        drop_snapshot(r)
        r.write_file("tests/test_new.py", "def test_new(): pass\n")
        r.commit(".")
        res = self.finish(r)
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn("tests/test_new.py", res.stdout)
        self.assertIn("root commit", res.stdout)

    def test_detached_head_guard(self):
        r = self.setup()
        r.git("checkout", "-q", "--detach")
        old = r.work
        r.refresh_work()
        self.assertIn("detached", r.work.name)
        r.work.mkdir(parents=True)
        for name in ("INTENT.md", "test-map.json"):
            (r.work / name).write_text((old / name).read_text())
        r.approve()
        r.write_file("tests/test_new.py", "def test_new(): pass\n")   # uncommitted: a commit renames the folder
        res = self.finish(r)
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn("tests/test_new.py", res.stdout)

    def test_detached_head_guard_without_snapshot(self):
        """A task approved before snapshots, on a detached HEAD: a test file committed since the base still
        counts (the merge-base rule), and check says which rule it used."""
        r = self.setup()
        r.git("checkout", "-q", "-b", "tmp")
        r.write_file("tests/test_new.py", "def test_new(): pass\n")
        r.commit(".")
        r.git("checkout", "-q", "--detach")
        r.git("branch", "-D", "tmp")
        old = r.work
        r.refresh_work()
        self.assertIn("detached", r.work.name)
        r.work.mkdir(parents=True)
        for name in ("INTENT.md", "test-map.json"):
            (r.work / name).write_text((old / name).read_text())
        r.approve()
        drop_snapshot(r)
        res = self.finish(r)
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn("tests/test_new.py", res.stdout)
        self.assertIn("no test snapshot from the approval", res.stdout)

    def test_no_commit_counts_every_test_as_added(self):
        r = BRepo(git=False)
        run(["git", "init", "-q", "-b", "main"], r.path)
        r.write_behaviours(cover=False)
        r.approve()   # no commit yet: the snapshot lists the test files present (none)
        r.write_file("tests/test_a.py", "# B1\n")
        r.write_file("tests/test_other.py", "x\n")
        r.write_map({"tests/test_a.py": {"behaviours": ["B1"], "command": "true"}})
        r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn("tests/test_other.py", res.stdout)

    def test_non_test_file_ignored(self):
        r = self.setup()
        r.write_file("src/app.py", "x = 1\n")
        r.write_file("docs/testing.md", "how to test\n")
        r.write_file("contest.py", "x = 2\n")
        res = self.finish(r)
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_is_test_path(self):
        sys.path.insert(0, str(ROOT / "intent-mode"))
        import behaviours
        for rel in ("test_a.py", "a/test_b.py", "a_test.go", "x/a_test.rb", "a.test.js", "a.spec.ts",
                    "tests/x.txt", "a/test/b.c", "__tests__/c.js"):
            self.assertTrue(behaviours.is_test_path(rel), rel)
        for rel in ("src/app.py", "test_a.txt", "testing/a.py", "latest.py", "contest.py", "mytests/a.py"):
            self.assertFalse(behaviours.is_test_path(rel), rel)


def frontmatter(text):
    """(fields, body) of an agent definition."""
    assert text.startswith("---\n"), text[:20]
    _, head, body = text.split("---\n", 2)
    pairs = [line.split(":", 1) for line in head.splitlines() if ":" in line]
    return {k.strip(): v.strip() for k, v in pairs}, body


REVIEWERS = ("promises", "tests")   # both on Opus


def agent_call(agent, model=None, tool="Agent", with_model=True):
    ti = {"description": "review", "prompt": "review tests/test_a.py", "subagent_type": agent}
    if with_model:
        ti["model"] = model
    return {"tool_name": tool, "tool_input": ti}


class ReviewerGuards(unittest.TestCase):
    def test_agent_models_fixed(self):
        """B2: both run on Opus, and no other test reviewer is left."""
        self.assertEqual({f.stem for f in (ROOT / "agents").glob("test-reviewer-*.md")},
                         {f"test-reviewer-{name}" for name in REVIEWERS})
        for name in REVIEWERS:
            front, _ = frontmatter((ROOT / "agents" / f"test-reviewer-{name}.md").read_text())
            self.assertEqual(front["name"], f"test-reviewer-{name}")
            self.assertEqual(front["model"], "opus")
            self.assertTrue(front["description"])
            self.assertEqual([t.strip() for t in front["tools"].split(",")], ["Read", "Grep", "Glob", "Bash", "Write"])

    def test_prompts_differ_only_by_their_angle(self):
        """The steps are the same, less each one's own folder and letter; each asks its own question."""
        texts = {n: frontmatter((ROOT / "agents" / f"test-reviewer-{n}.md").read_text())[1] for n in REVIEWERS}
        steps = {n: t[t.index("\n1. Find the branch's working folder"):] for n, t in texts.items()}
        self.assertEqual(steps["promises"].replace("reviews/promises/", "reviews/tests/")
                         .replace(".points/promises/", ".points/tests/").replace("- P1:", "- T1:")
                         .replace("- P2:", "- T2:"), steps["tests"])
        questions = {"promises": "**Your question: Does the work, or what its tests require, already contradict a behaviour?**",
                     "tests": "**Your question: Which wrong version of the work would these tests accept?**"}
        for name, question in questions.items():
            self.assertIn(question, texts[name])
            for needle in ("VERDICT: ACCEPT", "VERDICT: REJECT", "## Points", "## Blocking", "## Notes", "## Mutants",
                           f"reviews/{name}/<key>.md", f".points/{name}/<key>.json", ".mutants/<key>.json",
                           "test-map.json", "%25", "%2F", "${CLAUDE_PLUGIN_ROOT}"):
                self.assertIn(needle, texts[name])

    def test_hooks_match_agent_tools(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]
        for event in ("PreToolUse", "PostToolUse"):
            matchers = set()
            for entry in hooks[event]:
                matchers |= set(entry["matcher"].split("|"))
            self.assertTrue({"Agent", "Task"} <= matchers, event)

    def test_only_matching_reviewer_writes_its_folder(self):
        r = BRepo()
        r.write_behaviours(); r.approve()
        rel = "tests/test_behaviours.py"
        for agent in (None, "test-reviewer-tests", "intent-evaluator", "intent-implementer", "example-mapper"):
            self.assertEqual(r.review(rel, "promises", agent=agent), "deny", agent)
            self.assertEqual(r.review(rel, "promises", agent=agent, tool="Edit"), "deny", agent)
        self.assertFalse((r.work / "reviews" / "promises").exists())
        self.assertFalse((r.work / ".review-seals.json").exists())
        self.assertNotEqual(r.review(rel, "promises"), "deny")
        self.assertNotEqual(r.review(rel, "tests", agent="lodestar:test-reviewer-tests"), "deny")
        seals = json.loads((r.work / ".review-seals.json").read_text())
        self.assertEqual(set(seals), {f"promises/{key_of(rel)}", f"tests/{key_of(rel)}"})
        # a reviewer may only write a review file directly in its own folder
        nested = dict(r.edit(r.rel_work("reviews/promises/sub/x.md"), "Write"), agent_type="test-reviewer-promises")
        self.assertEqual(r.decision(r.hook("pre-tool", nested)), "deny")
        def shell(cmd):
            return r.hook("pre-tool", {"tool_name": "Bash", "tool_input": {"command": cmd}})
        self.assertEqual(r.decision(shell("echo VERDICT: ACCEPT > .claude/work/main/reviews/promises/x.md")), "deny")
        # Deleting one isn't refused: the review no longer counts (an altered one: test_shell_forged_review_has_no_seal).
        self.assertNotIn("review pending", r.check().stdout)
        res = shell(f"rm .claude/work/main/reviews/promises/{key_of(rel)}.md")
        self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "", ""))   # let through, not crashed
        (r.work / "reviews" / "promises" / (key_of(rel) + ".md")).unlink()
        self.assertIn("review pending", r.check().stdout)

    def test_model_override_refused(self):
        r = BRepo()
        for agent, other in (("test-reviewer-promises", "sonnet"), ("test-reviewer-tests", "haiku"),
                             ("test-reviewer-promises", "fable"), ("example-mapper", "opus"),
                             ("lodestar:test-reviewer-tests", "sonnet")):
            res = r.hook("pre-tool", agent_call(agent, other))
            self.assertEqual(r.decision(res), "deny", agent)
            reason = json.loads(res.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
            self.assertTrue(reason.startswith("Intent mode:"), reason)
            self.assertIn("without a model override", reason)

    def test_no_override_allowed(self):
        r = BRepo()
        for name in REVIEWERS:
            self.assertIsNone(r.decision(r.hook("pre-tool", agent_call(f"test-reviewer-{name}", with_model=False))))
            self.assertIsNone(r.decision(r.hook("pre-tool", agent_call(f"test-reviewer-{name}", "opus"))))
        self.assertIsNone(r.decision(r.hook("pre-tool", agent_call("example-mapper", "sonnet"))))
        # other agents may be launched with any model
        self.assertIsNone(r.decision(r.hook("pre-tool", agent_call("general-purpose", "opus"))))
        self.assertIsNone(r.decision(r.hook("pre-tool", agent_call("intent-evaluator", "haiku"))))

    def test_Task_tool_name_also_guarded(self):
        r = BRepo()
        self.assertEqual(r.decision(r.hook("pre-tool", agent_call("test-reviewer-promises", "sonnet", tool="Task"))),
                         "deny")
        self.assertIsNone(r.decision(r.hook("pre-tool", agent_call("test-reviewer-promises", None, tool="Task"))))

    def test_full_model_id_override_refused(self):
        r = BRepo()
        for model in ("claude-opus-5-6", "claude-sonnet-4-5-20250929", "inherit", "opus[1m]"):
            self.assertEqual(r.decision(r.hook("pre-tool", agent_call("test-reviewer-tests", model))), "deny", model)
        self.assertEqual(r.decision(r.hook("pre-tool", agent_call("example-mapper", "inherit"))), "deny")

    def test_empty_model_treated_as_absent(self):
        r = BRepo()
        for model in ("", "  ", None):
            self.assertIsNone(r.decision(r.hook("pre-tool", agent_call("test-reviewer-tests", model))), repr(model))

    def test_other_agent_calls_ignored(self):
        r = BRepo()
        r.write_behaviours(); r.approve()
        for sub in ("pre-tool", "post-tool"):
            res = r.hook(sub, agent_call("general-purpose", "opus"))
            self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "", ""), sub)
        res = r.hook("post-tool", dict(agent_call("test-reviewer-promises"), tool_response={"totalTokens": 5}))
        self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "", ""))
        self.assertFalse((r.work / ".sessions").exists())   # launching an agent is not a change

    def test_key_encoding_injective(self):
        sys.path.insert(0, str(ROOT / "intent-mode"))
        import behaviours
        rels = ("tests/a_b.py", "tests/a/b.py", "tests/a%2Fb.py", "tests/a%252Fb.py", "tests/a b.py")
        keys = [behaviours.key_of(rel) for rel in rels]
        self.assertEqual(len(set(keys)), len(rels), keys)
        for rel, key in zip(rels, keys):
            self.assertNotIn("/", key)
            self.assertEqual(key, key_of(rel))
            self.assertEqual(behaviours.rel_of(key), rel)

    def test_path_with_space_reviewed(self):
        r = BRepo()
        r.write_behaviours(cover=False)
        r.write_file("tests/my test.py", "# B1\n")
        r.commit(".")
        r.write_map({"tests/my test.py": {"behaviours": ["B1"], "command": "true"}})
        r.approve(); r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertTrue(any(l.startswith("✗") and "tests/my test.py" in l for l in res.stdout.splitlines()), res.stdout)
        r.accept_all()
        self.assertTrue((r.work / "reviews" / "promises" / "tests%2Fmy test.py.md").is_file())
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)


TEST_A = "tests/test_a.py"
TEST_B = "tests/test_b.py"


def two_files():
    """A behaviour-flow task with B1 in tests/test_a.py and B2 in tests/test_b.py, calc.py as code, both files
    accepted and evaluated: check exits 0."""
    r = BRepo()
    r.write_behaviours(behaviours=(B1, B2), cover=False)
    r.write_file("calc.py", CALC)
    r.write_file(TEST_A, "# B1\n")
    r.write_file(TEST_B, "# B2\n")
    r.commit(".")
    r.write_map({TEST_A: {"behaviours": ["B1"], "command": "true", "targets": {"B1": "calc.py::add"}},
                 TEST_B: {"behaviours": ["B2"], "command": "true", "targets": {"B2": "calc.py::Calc.sub"}}})
    r.approve()
    r.accept_all()
    r.eval_pass()
    return r


def failing_lines(out, needle):
    return [l for l in out.splitlines() if l.startswith("✗") and needle in l]


class Freeze(unittest.TestCase):
    def test_accepted_file_changed_loses_acceptance_and_is_named(self):
        r = two_files()
        self.assertEqual(r.check().returncode, 0)
        r.write_file(TEST_A, "# B1\n# one more line\n")
        r.eval_pass()   # the code changed: a fresh verdict, so only the reviews can fail
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        lines = failing_lines(res.stdout, TEST_A)
        self.assertTrue(lines, res.stdout)
        self.assertIn("changed", " ".join(lines))
        self.assertFalse(failing_lines(res.stdout, TEST_B), res.stdout)
        r.accept_all()   # reviewed again
        self.assertEqual(r.check().returncode, 0)

    def test_one_byte_change_voids_acceptance(self):
        r = two_files()
        r.write_file(TEST_A, "# B1 \n")
        r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertTrue(failing_lines(res.stdout, TEST_A), res.stdout)

    def test_unchanged_file_keeps_acceptance_across_code_change(self):
        r = two_files()
        r.write_file("calc.py", CALC + "\n\ndef mul(a, b):\n    return a * b\n")
        r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_context_edit_voids_nothing(self):
        r = two_files()
        text = (r.work / "INTENT.md").read_text()
        (r.work / "INTENT.md").write_text(text.replace("Add two numbers.", "Add two numbers, the context changed.")
                                          .replace("- `true`", "- `true`\n- `echo another check`"))
        r.approve(); r.eval_pass()   # a new requirement version: the evaluator runs again, the reviews don't
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertIn("echo another check", res.stdout)

    def test_claimed_behaviour_edit_voids_that_file_only(self):
        r = two_files()
        text = (r.work / "INTENT.md").read_text()
        (r.work / "INTENT.md").write_text(text.replace("the sign is kept", "the sign is dropped"))
        r.approve(); r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertTrue(failing_lines(res.stdout, TEST_B), res.stdout)
        self.assertFalse(failing_lines(res.stdout, TEST_A), res.stdout)
        # a critical flag change is a requirement change too
        r2 = two_files()
        text = (r2.work / "INTENT.md").read_text()
        (r2.work / "INTENT.md").write_text(text.replace("- B1:", "- B1 (critical):"))
        r2.approve(); r2.eval_pass()
        res = r2.check()
        self.assertTrue(failing_lines(res.stdout, TEST_A), res.stdout)
        self.assertFalse(failing_lines(res.stdout, TEST_B), res.stdout)

    def test_map_entry_change_voids_that_file_only(self):
        r = two_files()
        tmap = json.loads((r.work / "test-map.json").read_text())
        tmap[TEST_A]["command"] = "python3 -m unittest tests.test_a"
        r.write_map(tmap)
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertTrue(failing_lines(res.stdout, TEST_A), res.stdout)
        self.assertFalse(failing_lines(res.stdout, TEST_B), res.stdout)

    def test_shell_forged_review_has_no_seal(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        rel = "tests/test_behaviours.py"
        for model in REVIEWERS:
            f = r.work / "reviews" / model / (key_of(rel) + ".md")
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("VERDICT: ACCEPT\n")
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertTrue(failing_lines(res.stdout, rel), res.stdout)
        # a sealed review rewritten afterwards doesn't count either
        r.accept_all()
        self.assertEqual(r.check().returncode, 0)
        for model in ("promises", "tests"):
            (r.work / "reviews" / model / (key_of(rel) + ".md")).write_text("VERDICT: ACCEPT\nedited\n")
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertTrue(failing_lines(res.stdout, rel), res.stdout)

    def test_unreadable_seal_counts_nothing(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.accept_all(); r.eval_pass()
        self.assertEqual(r.check().returncode, 0)
        seals = r.work / ".review-seals.json"
        rel = "tests/test_behaviours.py"
        for broken in ("{not json", "[]", json.dumps({f"promises/{key_of(rel)}": "x"})):
            seals.write_text(broken)
            res = r.check()
            self.assertEqual(res.returncode, 1, (broken, res.stdout))
            self.assertTrue(failing_lines(res.stdout, rel), res.stdout)
            self.assertEqual(r.hook("stop").returncode, 2)
        seals.unlink()
        seals.mkdir()
        self.assertEqual(r.check().returncode, 1)
        self.assertEqual(r.hook("stop").returncode, 2)

    def test_stop_not_reused_after_review_changes(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        self.assertEqual(r.hook("stop").returncode, 2)   # no review yet
        r.accept_all()
        self.assertEqual(r.hook("stop").returncode, 0)   # the cached failure is not reused
        rel = "tests/test_behaviours.py"
        (r.work / "reviews" / "promises" / (key_of(rel) + ".md")).write_text("VERDICT: ACCEPT\nforged\n")
        self.assertEqual(r.hook("stop").returncode, 2)


class BothMustAccept(unittest.TestCase):
    """B1. Two ACCEPTs out of three were enough before the two reviewers."""

    def setup(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        return r, "tests/test_behaviours.py"

    def test_one_accept_is_not_enough_and_two_are(self):
        for first, second in (REVIEWERS, REVIEWERS[::-1]):
            with self.subTest(first=first):
                r, rel = self.setup()
                r.review(rel, first)
                res = r.check()
                self.assertEqual(res.returncode, 1, res.stdout)
                (line,) = failing_lines(res.stdout, rel)
                self.assertIn("pending", line)
                self.assertIn(f"test-reviewer-{second}: no review", line)
                self.assertEqual(r.hook("stop").returncode, 2)
                r.review(rel, second)
                res = r.check()
                self.assertEqual(res.returncode, 0, res.stdout)

    def test_one_reject_fails_and_points_to_its_findings(self):
        for accepts, rejects in (REVIEWERS, REVIEWERS[::-1]):
            with self.subTest(rejects=rejects):
                r, rel = self.setup()
                r.review(rel, accepts)
                r.review(rel, rejects, "REJECT")
                res = r.check()
                self.assertEqual(res.returncode, 1, res.stdout)
                (line,) = failing_lines(res.stdout, rel)
                self.assertIn(f"{rel} rejected by test-reviewer-{rejects}", line)
                self.assertIn(f"reviews/{rejects}/{key_of(rel)}.md", line)
                self.assertIn(f".points/{rejects}/{key_of(rel)}.json", line)
                self.assertNotIn(f"reviews/{accepts}/", line)
                self.assertEqual(r.hook("stop").returncode, 2)
                self.assertEqual(r.hook("stop").returncode, 2)   # and the session stays held

    def test_one_of_two_stale_reviews_done_again_is_pending(self):
        r, rel = self.setup()
        for name in REVIEWERS:
            r.review(rel, name)
        self.assertEqual(r.check().returncode, 0)
        r.write_file(rel, "# covers B1\n# changed\n")
        r.review(rel, "tests")   # only one re-review
        r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        (line,) = failing_lines(res.stdout, rel)
        self.assertIn("pending", line)
        self.assertIn("test-reviewer-promises: stale, the test file changed", line)
        self.assertIn("test-reviewer-tests: ACCEPT", line)

    def test_malformed_verdict_does_not_count(self):
        r, rel = self.setup()
        r.review(rel, "promises")
        name = f"reviews/tests/{key_of(rel)}.md"
        payload = dict(r.edit(r.rel_work(name), "Write"), agent_type="test-reviewer-tests")
        (r.work / name).parent.mkdir(parents=True, exist_ok=True)
        (r.work / name).write_text("I think it's fine.\nVERDICT: ACCEPT\n")
        r.hook("post-tool", payload)
        self.assertEqual(r.check().returncode, 1)

    def test_supporting_file_needs_both(self):
        r, rel = self.setup()
        r.write_file("tests/conftest.py", "import os\n")
        tmap = json.loads((r.work / "test-map.json").read_text())
        tmap["tests/conftest.py"] = {"supporting": True, "command": "true"}
        r.write_map(tmap)
        r.review(rel, "promises"); r.review(rel, "tests")
        r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertTrue(failing_lines(res.stdout, "tests/conftest.py"), res.stdout)
        r.accept_all()
        self.assertEqual(r.check().returncode, 0)


PY = sys.executable
MCALC = ("def add(a, b):\n    return a + b\n\n\ndef sign(x):\n    if x < 0:\n        return -1\n    return 1\n\n\n"
         "def step(n):\n    while n > 0:\n        n = n - 1\n    return n\n")
MTEST = ("import sys\nsys.path.insert(0, '.')\nimport calc\n# B1 B2\n"
         "assert calc.add(2, 3) == 5\nassert calc.sign(-5) == -1\nassert calc.sign(5) == 1\n")
TEST_M = "tests/test_calc.py"


def intent_module(name):
    sys.path.insert(0, str(ROOT / "intent-mode"))
    import importlib
    return importlib.import_module(name)


class Mutation(unittest.TestCase):
    def setup(self, target="calc.py::sign", command=None, test=MTEST, files=None):
        """A behaviour-flow task: B1 and critical B2 in tests/test_calc.py, whose command really runs it."""
        r = BRepo()
        r.write_behaviours(behaviours=(B1, B2), cover=False)
        r.write_file("calc.py", MCALC)
        r.write_file(TEST_M, test)
        for rel, text in (files or {}).items():
            r.write_file(rel, text)
        r.commit(".")
        r.write_map({TEST_M: {"behaviours": ["B1", "B2"], "command": command or f'"{PY}" {TEST_M}',
                              "targets": {"B2": target}}})
        r.approve()
        return r

    def report_path(self, r):
        return r.work / ".mutants" / (key_of(TEST_M) + ".json")

    def snapshot(self, r):
        """What must not change in the working tree: git's view and every file's bytes outside .claude/work."""
        files = {str(p.relative_to(r.path)): p.read_bytes() for p in sorted(r.path.rglob("*"))
                 if p.is_file() and ".git" not in p.relative_to(r.path).parts[:1]
                 and not str(p.relative_to(r.path)).startswith(".claude/work")}
        return r.git("status", "--porcelain", "--untracked-files=all").stdout, files

    def test_mutants_generated_for_python_target(self):
        r = self.setup()
        res = r.mutants(TEST_M)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        report = json.loads(self.report_path(r).read_text())
        self.assertTrue(report["complete"])
        self.assertEqual(report["baseline"], "ok")
        self.assertEqual(report["test"], TEST_M)
        self.assertTrue(report["mutants"])
        self.assertEqual({m["target"] for m in report["mutants"]}, {"calc.py::sign"})
        results = [m["result"] for m in report["mutants"]]
        self.assertLessEqual(set(results), {"killed", "survived", "timeout"})
        self.assertIn("killed", results)
        self.assertIn("survived", results)   # sign(0) is never tested: x < 0 -> x <= 0 survives
        self.assertTrue(any("Lt->LtE" in m["description"] and m["result"] == "survived" for m in report["mutants"]))
        self.assertIn("survived", res.stdout)
        # only the target function is mutated, with the harness's operators
        mod = intent_module("mutants")
        orig = [ast_dump_of(MCALC, n) for n in ("add", "step")]
        found = mod.mutate(MCALC, "sign")
        self.assertTrue(found)
        for mid, desc, src in found:
            self.assertEqual([ast_dump_of(src, n) for n in ("add", "step")], orig, desc)
            self.assertNotEqual(ast_dump_of(src, "sign"), ast_dump_of(MCALC, "sign"), desc)
        descs = " ".join(d for _, d, _ in found)
        for op in ("Lt->LtE", "return None", "0->1"):
            self.assertIn(op, descs)
        self.assertIn("Sub->Add", " ".join(d for _, d, _ in mod.mutate(CALC, "Calc.sub")))
        self.assertIn("And->Or", " ".join(d for _, d, _ in mod.mutate("def f(a, b):\n    return a and b\n", "f")))
        self.assertIn("True->False", " ".join(d for _, d, _ in mod.mutate("def f():\n    return True\n", "f")))

    def test_cap_per_target(self):
        mod = intent_module("mutants")
        self.assertEqual(mod.MAX_PER_TARGET, 30)
        many = "def f():\n    return [" + ", ".join(str(i) for i in range(40)) + "]\n"
        self.assertEqual(len(mod.mutate(many, "f")), 30)
        r = self.setup()
        res = r.mutants(TEST_M, env={"INTENT_MUTANT_MAX": "2"})
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(len(json.loads(self.report_path(r).read_text())["mutants"]), 2)

    def test_runs_in_temp_copy_tree_untouched(self):
        marker = f'"{PY}" -c "open(\'ran-here\', \'w\').close()"'
        r = self.setup(command=f'"{PY}" {TEST_M} && {marker}')
        r.write_file("notes.txt", "untracked, copied too\n")
        r.write_file(TEST_M, MTEST + "assert open('notes.txt').read()\n")   # changed, uncommitted: copied as is
        before = self.snapshot(r)
        res = r.mutants(TEST_M)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(json.loads(self.report_path(r).read_text())["baseline"], "ok")
        self.assertFalse((r.path / "ran-here").exists())   # the command ran elsewhere
        self.assertEqual(self.snapshot(r), before)

    def test_timeout_counts_killed_tree_untouched(self):
        test = "import sys\nsys.path.insert(0, '.')\nimport calc\n# B1 B2\nassert calc.step(3) == 0\n"
        r = self.setup(target="calc.py::step", test=test)
        before = self.snapshot(r)
        res = r.mutants(TEST_M, env={"INTENT_MUTANT_TIMEOUT": "1"})
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        report = json.loads(self.report_path(r).read_text())
        hung = [m for m in report["mutants"] if m["result"] == "timeout"]
        self.assertTrue(hung, report)   # n - 1 -> n + 1 never ends
        self.assertTrue(any("Sub->Add" in m["description"] for m in hung), hung)
        self.assertNotIn("survived", [m["result"] for m in report["mutants"]])   # a timeout counts as killed
        self.assertIn("0 survived", res.stdout)
        self.assertEqual(self.snapshot(r), before)

    def test_crash_leaves_no_partial_report(self):
        r = self.setup()
        before = self.snapshot(r)
        res = r.mutants(TEST_M, env={"INTENT_MUTANT_CRASH_AFTER": "1"})
        self.assertNotEqual(res.returncode, 0, res.stdout)
        self.assertFalse(self.report_path(r).exists())
        folder = r.work / ".mutants"
        self.assertEqual(list(folder.iterdir()) if folder.exists() else [], [])   # no temp file left either
        self.assertEqual(self.snapshot(r), before)
        # a crash never replaces a complete report with a partial one
        self.assertEqual(r.mutants(TEST_M).returncode, 0)
        complete = self.report_path(r).read_bytes()
        self.assertNotEqual(r.mutants(TEST_M, env={"INTENT_MUTANT_CRASH_AFTER": "1"}).returncode, 0)
        self.assertEqual(self.report_path(r).read_bytes(), complete)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), [key_of(TEST_M) + ".json"])

    def test_broken_baseline_flagged(self):
        r = self.setup(test=MTEST + "assert calc.add(1, 1) == 3\n")
        res = r.mutants(TEST_M)
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("baseline", res.stdout + res.stderr)
        report = json.loads(self.report_path(r).read_text())
        self.assertEqual(report["baseline"], "broken")
        self.assertEqual(report["mutants"], [])
        self.assertTrue(report["complete"])

    def test_unmapped_file_exits_1(self):
        r = self.setup()
        r.write_file("tests/test_other.py", "# nothing\n")
        res = r.mutants("tests/test_other.py")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("test-map.json", res.stdout + res.stderr)
        self.assertFalse((r.work / ".mutants").exists())

    def test_report_is_kit_only(self):
        r = self.setup()
        name = r.rel_work(f".mutants/{key_of(TEST_M)}.json")
        self.assertEqual(r.decision(r.hook("pre-tool", r.edit(name, "Write"))), "deny")
        reviewer = dict(r.edit(name, "Write"), agent_type="test-reviewer-tests")
        self.assertEqual(r.decision(r.hook("pre-tool", reviewer)), "deny")
        bash = {"tool_name": "Bash", "tool_input": {"command": f"echo '{{}}' > {name}"}}
        self.assertEqual(r.decision(r.hook("pre-tool", bash)), "deny")

    def test_review_without_report_does_not_count_for_critical_python(self):
        r = self.setup()
        r.review(TEST_M, "promises"); r.review(TEST_M, "tests"); r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        joined = " ".join(failing_lines(res.stdout, TEST_M))
        self.assertIn("review predates the mutation report: run intent.py mutants", joined)
        self.assertEqual(r.hook("stop").returncode, 2)
        self.assertEqual(r.hook("stop").returncode, 2)   # and it stays held
        self.assertEqual(r.mutants(TEST_M).returncode, 0)
        res = r.check()   # the reviews were written before the report: they still don't count
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn("review predates the mutation report", " ".join(failing_lines(res.stdout, TEST_M)))
        r.accept_all()
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)
        # a report regenerated later, with a different content, makes those reviews stale too
        r.write_file("calc.py", MCALC.replace("return -1", "return -1 * 1"))
        self.assertEqual(r.mutants(TEST_M).returncode, 0)
        r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn("review predates the mutation report", " ".join(failing_lines(res.stdout, TEST_M)))
        self.assertEqual(r.hook("stop").returncode, 2)

    def test_non_python_target_noted_not_failed(self):
        r = self.setup(target="src/app.js::add", files={"src/app.js": "function add(a, b) { return a + b }\n"})
        res = r.mutants(TEST_M)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("nothing to mutate", res.stdout)
        self.assertFalse(self.report_path(r).exists())
        r.accept_all(); r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertTrue(any(l.startswith("•") and "no mutation (not Python)" in l and "src/app.js::add" in l
                            for l in res.stdout.splitlines()), res.stdout)

    def test_critical_without_target_fails(self):
        r = self.setup()
        r.write_map({TEST_M: {"behaviours": ["B1", "B2"], "command": f'"{PY}" {TEST_M}'}})
        r.accept_all(); r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertTrue(any(l.startswith("✗") and "B2 is critical but test-map.json names no target for it "
                            "(path.py::function, or the non-Python file under test)" in l
                            for l in res.stdout.splitlines()), res.stdout)
        self.assertEqual(r.hook("stop").returncode, 2)


B3 = "- B3: Given an empty list, when it is summed, then zero is returned"
LARGE = "\n## Clarifications\nNone.\n\n## Out of scope\nNone.\n\n## Edge cases\nNone.\n"
FAILING_TEST = "import sys\nsys.path.insert(0, '.')\nimport calc\n# B1 B2\nassert calc.add(2, 3) == 6\n"


def x_lines(out):
    """The failing (✗) lines of a check report (indented under "FAILED — intent:" for the lock)."""
    return [l.strip() for l in out.splitlines() if l.strip().startswith("✗")]


class DoneAndStop(unittest.TestCase):
    """§8: behaviour-flow check exits 0 only when every done condition holds, in order, and the Stop hook keeps a
    failing session held (restart counts, hand-back, no stale cache reuse)."""

    def green(self, **kw):
        r = BRepo()
        r.write_behaviours(**kw); r.approve(); r.accept_all(); r.eval_pass()
        return r

    def assert_not_done(self, r, needle, env=None):
        """check exits 1 with a ✗ line naming `needle`, and a Stop is held (exit 2) with it in the reason."""
        res = r.check(env)
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertTrue([l for l in x_lines(res.stdout) if needle in l], res.stdout)
        self.assertTrue("NOT DONE." in res.stdout or res.stdout.startswith("FAILED — intent:"), res.stdout)
        stop = r.hook("stop", env=env)
        self.assertEqual(stop.returncode, 2, stop.stderr)
        self.assertIn(needle, stop.stderr)
        self.assertEqual(r.hook("stop", env=env).returncode, 2)   # still held on the next Stop

    # ------------------------------------------------------------ check: every condition
    def test_all_conditions_green_exits_0(self):
        r = self.green(behaviours=(B1, B2), size="M", extra=LARGE)
        (r.work / "trace.md").write_text("B1 -> add -> test\nB2 -> add -> test\n")
        r.eval_pass()
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertFalse(x_lines(res.stdout), res.stdout)
        self.assertIn("EVERYTHING MATCHES THE INTENT.", res.stdout)
        self.assertEqual(r.hook("stop").returncode, 0)

    def test_failing_check_command(self):
        r = self.green(checks=("true", "false"))
        self.assertTrue((r.work / "eval.md").exists())
        self.assert_not_done(r, "K2 false")

    def test_uncovered(self):
        r = BRepo()
        r.write_behaviours(behaviours=(B1, B3))
        r.write_map({"tests/test_behaviours.py": {"behaviours": ["B1"], "command": "true"}})
        r.approve(); r.accept_all(); r.eval_pass()
        self.assert_not_done(r, "B3")

    def test_pending_review(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        self.assert_not_done(r, "review pending")

    def test_rejected_review(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        for m in ("promises", "tests"):
            r.review("tests/test_behaviours.py", m, "REJECT")
        self.assert_not_done(r, "rejected by test-reviewer-promises and test-reviewer-tests")

    def test_changed_test_file_unmapped(self):
        r = self.green()
        r.write_file("tests/test_extra.py", "# helper\n")
        r.eval_pass()
        self.assert_not_done(r, "changed test file not in test-map.json: tests/test_extra.py")

    def test_missing_trace_M(self):
        r = self.green(size="M", extra=LARGE)
        self.assert_not_done(r, "trace.md")
        (r.work / "trace.md").write_text("nothing yet\n")
        self.assert_not_done(r, "leaves out: B1")

    def test_no_trace_needed_for_S(self):
        r = self.green()
        self.assertEqual(r.check().returncode, 0)

    def test_no_evaluator(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.accept_all()
        self.assert_not_done(r, "no verdict from the independent evaluator")

    def test_evaluator_fail(self):
        r = self.green()
        (r.work / "eval.md").write_text("VERDICT: FAIL\n")
        r.hook("post-tool", dict(r.edit(r.rel_work("eval.md"), "Write"), agent_type="intent-evaluator"))
        self.assert_not_done(r, "evaluator verdict: FAIL")

    def test_stale_evaluator(self):
        r = self.green()
        r.write_file("app.py", "x = 1\n")   # code changed after the PASS
        self.assert_not_done(r, "PASS verdict is stale")

    def test_unapproved_intent(self):
        r = self.green()
        r.write_behaviours(behaviours=(B1.replace("sum", "total"),))   # not through an approved edit
        self.assert_not_done(r, "without approval")

    def test_check_order(self):
        """lock → lint → Checks → coverage and guard → reviews → trace → evaluator: with all failing at once,
        each has its own ✗ line, in that order."""
        r = BRepo()
        r.write_behaviours(behaviours=(B1, B3), checks=("false",), size="M", extra=LARGE)
        r.write_map({"tests/test_behaviours.py": {"behaviours": ["B1"], "command": "true"}})
        r.approve()
        r.write_file("tests/test_extra.py", "# helper\n")
        res = r.check()
        self.assertEqual(res.returncode, 1, res.stdout)
        lines = x_lines(res.stdout)
        needles = ["K1 false", "B3", "tests/test_extra.py", "review pending", "trace.md",
                   "no verdict from the independent evaluator"]
        where = []
        for n in needles:
            found = [i for i, l in enumerate(lines) if n in l]
            self.assertTrue(found, (n, res.stdout))
            where.append(found[0])
        self.assertEqual(where, sorted(where), res.stdout)
        self.assertEqual(len(set(where)), len(where), res.stdout)

    def test_broken_baseline_noted_not_failed(self):
        r = BRepo()
        r.write_behaviours(behaviours=(B1, B2), cover=False)
        r.write_file("calc.py", MCALC)
        r.write_file(TEST_M, FAILING_TEST)
        r.commit(".")
        r.write_map({TEST_M: {"behaviours": ["B1", "B2"], "command": f'"{PY}" {TEST_M}',
                              "targets": {"B2": "calc.py::sign"}}})
        r.approve(); r.accept_all(); r.eval_pass()
        report = json.loads((r.work / ".mutants" / (key_of(TEST_M) + ".json")).read_text())
        self.assertEqual(report["baseline"], "broken")
        res = r.check()
        self.assertEqual(res.returncode, 0, res.stdout)
        note = (f"• {TEST_M}: mutation baseline is broken; survivors mean nothing until the command passes on "
                "unmutated code")
        self.assertIn(note, res.stdout.splitlines(), res.stdout)

    def test_ok_baseline_has_no_note(self):
        r = self.green(behaviours=(B1, B2))
        self.assertNotIn("baseline is broken", r.check().stdout)

    # ------------------------------------------------------------ Stop
    def test_stop_holds_while_review_pending(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        first = r.hook("stop")
        self.assertEqual(first.returncode, 2)
        self.assertIn("restart 1/", first.stderr)
        second = r.hook("stop")
        self.assertEqual(second.returncode, 2)
        self.assertIn("restart 2/", second.stderr)   # no progress: the count increments
        r.write_file("app.py", "x = 1\n")            # progress: the count resets, the session stays held
        third = r.hook("stop")
        self.assertEqual(third.returncode, 2)
        self.assertIn("restart 1/", third.stderr)
        self.assertIn("review pending", third.stderr)

    def test_handback_after_max_blocks_still_writes_needs_human(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        env = {"INTENT_MAX_BLOCKS": "3"}
        codes = [r.hook("stop", env=env).returncode for _ in range(4)]
        self.assertEqual(codes, [2, 2, 2, 0])
        text = (r.work / "needs-human").read_text()
        self.assertIn("Stopped after 3 restarts without progress", text)
        self.assertIn("review pending", text)
        self.assertEqual(r.hook("stop", env=env).returncode, 0)   # the question is pending for the human

    def test_stop_holds_after_review_file_changes_cache_not_reused(self):
        r = self.green()
        self.assertEqual(r.hook("stop").returncode, 0)   # green, cached
        (r.work / "reviews" / "tests" / (key_of("tests/test_behaviours.py") + ".md")).unlink()
        self.assertEqual(r.hook("stop").returncode, 2)

    def test_stop_not_reused_after_map_change(self):
        r = self.green()
        self.assertEqual(r.hook("stop").returncode, 0)
        r.write_map({"tests/test_behaviours.py": {"behaviours": ["B1"], "command": "true --changed"}})
        res = r.hook("stop")
        self.assertEqual(res.returncode, 2)
        self.assertIn("map entry changed", res.stderr)

    def test_stop_not_reused_after_mutation_report_change(self):
        r = self.green(behaviours=(B1, B2))
        self.assertEqual(r.hook("stop").returncode, 0)
        report = r.work / ".mutants" / (key_of("tests/test_behaviours.py") + ".json")
        report.write_text(report.read_text() + "\n")
        self.assertEqual(r.hook("stop").returncode, 2)

    def test_stop_not_reused_after_base_moves(self):
        """A task without a snapshot compares with `git merge-base HEAD <base>`, which the tree fingerprint doesn't
        see: an unmapped test file that was part of the base is fine, the same file once the base moves back is
        not."""
        r = self.green()
        drop_snapshot(r)
        r.write_file("tests/test_extra.py", "# helper\n")
        r.commit("tests/test_extra.py")
        r.eval_pass()
        self.assertEqual(r.check().returncode, 0)
        self.assertEqual(r.hook("stop").returncode, 0)   # green, cached
        r.git("reset", "-q", "--soft", "HEAD~1")          # same files, but the base moved back
        res = r.hook("stop")
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertIn("tests/test_extra.py", res.stderr)

    def test_stop_not_reused_after_kit_module_change(self):
        """A green cached with the behaviours module present is not reused once it is missing: held."""
        r = self.green()
        self.assertEqual(r.hook("stop").returncode, 0)
        res = r.hook("stop", env={"INTENT_BEHAVIOURS_MODULE": "nonexistent"})
        self.assertEqual(res.returncode, 2)
        self.assertIn("nonexistent.py is missing", res.stderr)

    def test_missing_module_keeps_done_session_held(self):
        r = BRepo()
        r.write_behaviours(status="done"); r.approve(); r.accept_all(); r.eval_pass()
        env = {"INTENT_BEHAVIOURS_MODULE": "nonexistent"}
        res = r.hook("stop", env=env)
        self.assertEqual(res.returncode, 2)
        self.assertEqual(r.hook("stop", env=env).returncode, 2)
        self.assertEqual(r.hook("stop").returncode, 0)   # module back, Status: done: let through

    def test_check_key_covers_kit_files_and_state(self):
        """check_key names every file check reads: the three modules, the map, the seals, reviews and reports."""
        src = (ROOT / "intent-mode" / "intent.py").read_text()
        body = src[src.index("def check_key("):src.index("def file_state(")]
        for name in ("behaviours", "mutants", "__file__", "test-map.json", ".review-seals.json", "REVIEWS_DIR",
                     ".mutants", "merge-base"):
            self.assertIn(name, body, name)


SID = {"session_id": "raw-session-id-42"}


def events(r, name=None):
    """The parsed lines of the working folder's .metrics.jsonl (all, or only events called `name`)."""
    path = r.work / ".metrics.jsonl"
    lines = path.read_text().splitlines() if path.is_file() else []
    out = [json.loads(l) for l in lines]
    return [e for e in out if name is None or e["event"] == name]


def normalised(res, r, kit=None):
    """A hook or CLI result with what legitimately differs between two runs (the repository's and the kit's paths,
    timings) blanked."""
    def clean(s):
        if kit is not None:
            for p in (str(Path(kit).resolve()), str(kit)):
                s = s.replace(p, "<kit>")
        for p in (str(r.path.resolve()), str(r.path)):
            s = s.replace(p, "<repo>")
        return re.sub(r"\d+(\.\d+)? s\b", "<n> s", s)
    return res.returncode, clean(res.stdout), clean(res.stderr)


class Metrics(unittest.TestCase):
    """§9 / C14: both flows append local metrics to .metrics.jsonl in the working folder, and recording never
    changes a decision."""

    def assert_common(self, e, flow):
        self.assertRegex(e["t"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|\+00:00)$")
        self.assertEqual(e["flow"], flow)
        self.assertIn("session", e)

    def assert_clean(self, r):
        """No absolute path, and never the raw session id."""
        text = (r.work / ".metrics.jsonl").read_text()
        for p in (str(r.path.resolve()), str(r.path), str(Path.home())):
            self.assertNotIn(p, text)
        self.assertNotIn(SID["session_id"], text)

    def test_criteria_flow_records_approval_check_stop(self):
        r = Repo()
        r.write_intent(verify="false"); r.approve()
        r.hook("post-tool", dict(r.edit("calc.py"), **SID))   # this session changed something: it is held
        self.assertEqual(r.hook("stop", SID).returncode, 2)
        self.assertEqual(r.hook("stop", SID).returncode, 2)   # unchanged: the check is reused
        self.assertEqual(r.cli("check").returncode, 1)
        (approval,) = events(r, "approval")
        self.assert_common(approval, "criteria")
        self.assertEqual(approval["file"], ".claude/work/main/INTENT.md")
        self.assertIs(approval["requirements_changed"], True)
        checks = events(r, "check")
        self.assertEqual([c["how"] for c in checks], ["ran", "reused", "ran"])
        for c in checks:
            self.assert_common(c, "criteria")
            self.assertIs(c["ok"], False)
            self.assertEqual(c["failing"], 2)   # ✗ C1 and ✗ no verdict from the evaluator
            self.assertIsInstance(c["seconds"], (int, float))
        stops = events(r, "stop")
        self.assertEqual([(s["outcome"], s["restart"], s["total"]) for s in stops], [("held", 1, 1), ("held", 2, 2)])
        self.assertRegex(stops[0]["session"], r"^[0-9a-f]{16}$")
        self.assertIsNone(checks[2]["session"])   # the CLI has no session
        self.assert_clean(r)
        # a second approval that changes only the status: requirements unchanged
        r.write_intent(verify="false", status="done")
        r.hook("post-tool", r.edit(".claude/work/main/criteria.json"))
        self.assertIs(events(r, "approval")[-1]["requirements_changed"], False)
        self.assertEqual(events(r, "approval")[-1]["file"], ".claude/work/main/criteria.json")
        self.assertEqual(r.hook("stop", SID).returncode, 0)
        last = events(r, "stop")[-1]
        self.assertEqual((last["outcome"], last["reason"]), ("allowed", "task done"))

    def test_hand_back_recorded(self):
        r = Repo()
        r.write_intent(verify="false"); r.approve()
        r.hook("post-tool", dict(r.edit("calc.py"), **SID))
        env = {"INTENT_MAX_BLOCKS": "1"}
        self.assertEqual(r.hook("stop", SID, env=env).returncode, 2)
        self.assertEqual(r.hook("stop", SID, env=env).returncode, 0)   # handed back
        self.assertTrue((r.work / "needs-human").exists())
        held, back = events(r, "stop")[-2:]
        self.assertEqual(held["outcome"], "held")
        self.assertEqual((back["outcome"], back["restart"], back["total"]), ("handed_back", 2, 2))
        self.assertIn("restarts", back["reason"])

    def test_behaviour_flow_records_review_verdicts_per_model_and_behaviour(self):
        r = BRepo()
        r.write_behaviours(behaviours=(B1, B2.replace(" (critical)", ""))); r.approve()
        rel = "tests/test_behaviours.py"

        def review(model, verdict, b2):
            name = f"reviews/{model}/{key_of(rel)}.md"
            payload = dict(r.edit(r.rel_work(name), "Write"), agent_type=f"test-reviewer-{model}", **SID)
            f = r.work / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(f"VERDICT: {verdict}\n- B1: covered — test_add checks it\n- B2: {b2} — why\n\n"
                         "## Findings\nNone.\n\n## Mutants\n- m1: missing test — no zero case\n"
                         "- m2: equivalent — same result\n- m3: equivalent — dead branch\n")
            r.hook("post-tool", payload)
        review("promises", "ACCEPT", "covered")
        review("tests", "REJECT", "not covered")
        review("promises", "ACCEPT", "covered")
        got = events(r, "review")
        self.assertEqual([(e["reviewer"], e["verdict"], e["round"]) for e in got],
                         [("promises", "ACCEPT", 1), ("tests", "REJECT", 1), ("promises", "ACCEPT", 2)])
        for e in got:
            self.assert_common(e, "behaviours")
            self.assertEqual(e["file"], rel)
            self.assertEqual(e["mutants_judged"], {"missing test": 1, "equivalent": 2})
        self.assertEqual(got[0]["behaviours"], {"B1": "covered", "B2": "covered"})
        self.assertEqual(got[1]["behaviours"], {"B1": "covered", "B2": "not covered"})
        r.eval_pass()
        (ev,) = events(r, "evaluator")
        self.assert_common(ev, "behaviours")
        self.assertEqual(ev["verdict"], "PASS")
        self.assert_clean(r)

    def test_mutants_run_recorded(self):
        r = Mutation().setup()
        res = r.mutants(TEST_M)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        report = json.loads((r.work / ".mutants" / (key_of(TEST_M) + ".json")).read_text())
        (e,) = events(r, "mutants")
        self.assert_common(e, "behaviours")
        results = [m["result"] for m in report["mutants"]]
        self.assertEqual(e["file"], TEST_M)
        self.assertEqual(e["baseline"], "ok")
        self.assertEqual(e["total"], len(results))
        self.assertEqual(e["survived"], results.count("survived"))
        self.assertEqual(e["timeout"], results.count("timeout"))
        self.assertEqual(e["killed"], len(results) - results.count("survived"))
        self.assertGreater(e["survived"], 0)

    def test_mapping_question_count_recorded(self):
        r = BRepo()
        r.work.mkdir(parents=True)
        (r.work / "draft.md").write_text("# Draft\n\n## Behaviours\n" + B1 + "\n" + B2 + "\n")
        mapping = ("- [B1] edge case: what about overflow?\n- [B1] ambiguity: which sum?\n"
                   "- [B2] question: is zero negative?\n- [B2] edge case: very large numbers?\n")
        payload = dict(r.edit(".claude/work/main/mapping.md", "Write"), agent_type="example-mapper")
        (r.work / "mapping.md").write_text(mapping)
        r.hook("post-tool", payload)
        (e,) = events(r, "mapping")
        self.assertEqual((e["behaviours"], e["questions"], e["ambiguities"], e["edge_cases"]), (2, 4, 1, 2))

    def test_agent_tokens_recorded_when_given(self):
        r = BRepo()
        r.write_behaviours(); r.approve()
        given = {"totalTokens": 1234, "totalDurationMs": 5678, "usage": {"input_tokens": 10, "output_tokens": 20}}
        for response in (given, {"usage": {"output_tokens": 7}}, None, "a string", {"totalTokens": "many"}):
            payload = dict(agent_call("lodestar:test-reviewer-promises"), **SID)
            if response is not None:
                payload["tool_response"] = response
            res = r.hook("post-tool", payload)
            self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "", ""))
        got = events(r, "agent")
        self.assertEqual(len(got), 5)
        for e in got:
            self.assert_common(e, "behaviours")
            self.assertEqual(e["agent"], "lodestar:test-reviewer-promises")
        self.assertEqual({k: got[0][k] for k in ("tokens", "duration_ms", "input_tokens", "output_tokens")},
                         {"tokens": 1234, "duration_ms": 5678, "input_tokens": 10, "output_tokens": 20})
        self.assertEqual(got[1]["output_tokens"], 7)
        for e in got[1:]:   # nothing invented: absent or non-numeric values are left out
            self.assertFalse({"tokens", "duration_ms", "input_tokens"} & set(e), e)
        self.assertFalse((r.work / ".sessions").exists())   # launching an agent is still not a change

    def test_metrics_only_in_working_folder(self):
        r = Repo()
        r.write_intent(verify="false"); r.approve()

        def outside():
            return sorted(str(p.relative_to(r.path)) for p in r.path.rglob("*")
                          if ".git" not in p.relative_to(r.path).parts[:1]
                          and not str(p.relative_to(r.path)).startswith(".claude/work"))
        status = run(["git", "status", "--porcelain", "--untracked-files=all"], r.path).stdout
        before = outside()
        r.hook("post-tool", dict(r.edit("calc.py"), **SID))
        r.hook("stop", SID); r.cli("check"); r.eval_pass()
        r.hook("post-tool", dict(agent_call("general-purpose"), tool_response={"totalTokens": 3}, **SID))
        self.assertEqual(run(["git", "status", "--porcelain", "--untracked-files=all"], r.path).stdout, status)
        self.assertEqual(outside(), before)
        self.assertTrue(events(r))
        self.assertEqual([p for p in r.path.rglob(".metrics.jsonl")], [r.work / ".metrics.jsonl"])

    def test_record_never_creates_the_working_folder_nor_raises(self):
        metrics = intent_module("metrics")
        r = Repo()
        self.assertIsNone(metrics.record(r.work, "check", ok=True))
        self.assertFalse(r.work.exists())
        r.work.mkdir(parents=True)
        metrics.record(r.work, "check", ok=True, odd=object())   # not JSON-serialisable: swallowed
        (r.work / ".metrics.jsonl").mkdir()
        metrics.record(r.work, "check", ok=True)                 # can't be opened: swallowed
        metrics.record(None, "check")

    def test_unwritable_metrics_never_blocks(self):
        """With .metrics.jsonl a directory, every hook and command answers exactly as with a writable one."""
        def scenario(broken):
            out = []
            r = BRepo()
            r.write_intent(verify="false")
            if broken:
                (r.work / ".metrics.jsonl").mkdir()
            out.append(r.approve())
            out.append(r.hook("pre-tool", dict(r.edit("calc.py"), **SID)))
            out.append(r.hook("post-tool", dict(r.edit("calc.py"), **SID)))
            out.append(r.hook("pre-tool", r.edit(".claude/work/main/eval.md", "Write")))
            out.append(r.hook("stop", SID))
            out.append(r.hook("stop", SID))
            out.append(r.cli("check"))
            out.append(r.hook("post-tool", dict(agent_call("general-purpose"), tool_response={"totalTokens": 3})))
            r.eval_pass()
            out.append(r.hook("stop", SID))
            # the behaviour flow: a sealed review and a mapping
            b = BRepo()
            b.write_behaviours()
            if broken:
                (b.work / ".metrics.jsonl").mkdir()
            out.append(b.approve())
            b.review("tests/test_behaviours.py", "promises")
            (b.work / "draft.md").write_text("## Behaviours\n" + B1 + "\n")
            (b.work / "mapping.md").write_text("- [B1] question: why?\n")
            out.append(b.hook("post-tool", dict(b.edit(".claude/work/main/mapping.md", "Write"),
                                                agent_type="example-mapper")))
            out.append(b.check())
            out.append(b.hook("stop", SID))
            self.assertEqual((b.work / ".metrics.jsonl").is_dir(), broken)
            self.assertTrue((b.work / ".review-seals.json").exists())
            self.assertTrue((b.work / ".mapping-seal").exists())
            return [normalised(res, r if i < 9 else b) for i, res in enumerate(out)]
        self.assertEqual(scenario(True), scenario(False))

    def test_missing_or_broken_metrics_module_never_blocks(self):
        """A kit copy whose metrics.py is missing or crashes at import answers like the full kit, in both flows."""
        import shutil, tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)

        def kit(variant):
            k = Path(tmp.name) / variant
            shutil.copytree(ROOT / "intent-mode", k, ignore=shutil.ignore_patterns("__pycache__"))
            if variant == "missing":
                (k / "metrics.py").unlink()
            elif variant == "broken":
                (k / "metrics.py").write_text("raise SystemExit(3)\n")
            return k / "intent.py"

        def scenario(script):
            def hook(r, sub, payload=None):
                data = dict({"cwd": str(r.path)}, **(payload or {}))
                return run([sys.executable, str(script), sub], r.path, json.dumps(data))
            out = []
            r = BRepo()
            r.write_intent(verify="false")
            out.append(hook(r, "post-tool", r.edit(".claude/work/main/INTENT.md")))
            out.append(hook(r, "post-tool", dict(r.edit("calc.py"), **SID)))
            out.append(hook(r, "stop", SID))
            out.append(run([sys.executable, str(script), "check"], r.path))
            b = BRepo()
            b.write_behaviours()
            out.append(hook(b, "post-tool", b.edit(".claude/work/main/INTENT.md")))
            out.append(hook(b, "post-tool", dict(agent_call("general-purpose"), tool_response={"totalTokens": 3})))
            out.append(hook(b, "stop", SID))
            out.append(run([sys.executable, str(script), "check"], b.path))
            return [normalised(res, r if i < 4 else b, script.parent) for i, res in enumerate(out)]
        full = scenario(kit("full"))
        self.assertEqual(scenario(kit("missing")), full)
        self.assertEqual(scenario(kit("broken")), full)

    def test_concurrent_appends_whole_lines(self):
        import subprocess
        r = Repo()
        r.work.mkdir(parents=True)
        code = ("import importlib.util, sys\n"
                "spec = importlib.util.spec_from_file_location('m', sys.argv[1])\n"
                "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
                "from pathlib import Path\n"
                "for i in range(200):\n"
                "    m.record(Path(sys.argv[2]), 'check', who=sys.argv[3], i=i, pad='x' * 3000)\n")
        procs = [subprocess.Popen([sys.executable, "-c", code, str(ROOT / "intent-mode" / "metrics.py"),
                                   str(r.work), who]) for who in ("a", "b")]
        for p in procs:
            self.assertEqual(p.wait(), 0)
        got = events(r)
        self.assertEqual(len(got), 400)
        for who in ("a", "b"):
            self.assertEqual(sorted(e["i"] for e in got if e["who"] == who), list(range(200)))

    def test_check_does_not_read_metrics(self):
        """Metrics are not an input of check: check_key leaves them out, so recording never voids a cached result."""
        src = (ROOT / "intent-mode" / "intent.py").read_text()
        body = src[src.index("def check_key("):src.index("def guard_start(")]
        self.assertNotIn("metrics", body)

    def test_review_metric_carries_fingerprint_and_agreement_uses_it(self):
        """The review event names the test file's fingerprint (the seal's `file`), and pair agreement compares
        verdicts on the same fingerprint; events without one fall back to rounds."""
        r = BRepo()
        r.write_behaviours(); r.approve()
        rel = "tests/test_behaviours.py"
        r.review(rel, "promises")
        seal = json.loads((r.work / ".review-seals.json").read_text())[f"promises/{key_of(rel)}"]
        (got,) = events(r, "review")
        self.assertEqual(got["fingerprint"], seal["file"])
        self.assertTrue(got["fingerprint"])
        stats = intent_module("metrics").flow_stats

        def rev(model, verdict, fp=None):
            e = {"event": "review", "model": model, "file": "tests/a.py", "verdict": verdict}
            if fp is not None:
                e["fingerprint"] = fp
            return e
        # haiku rejected version 1, then accepted version 2; sonnet reviewed version 2 only, and accepted it
        same = [rev("haiku", "REJECT", "fp1"), rev("haiku", "ACCEPT", "fp2"), rev("sonnet", "ACCEPT", "fp2")]
        pair = stats(same)["agreement"]["haiku/sonnet"]
        self.assertEqual((pair["files"], pair["agreed"]), (1, 1))   # same version, same verdict
        rounds = [rev("haiku", "REJECT"), rev("haiku", "ACCEPT"), rev("sonnet", "ACCEPT")]
        pair = stats(rounds)["agreement"]["haiku/sonnet"]
        self.assertEqual((pair["files"], pair["agreed"]), (1, 0))   # no fingerprint: round 1 against round 1
        apart = [rev("haiku", "ACCEPT", "fp1"), rev("sonnet", "ACCEPT", "fp2")]
        self.assertNotIn("haiku/sonnet", stats(apart)["agreement"])   # never the same version: not compared



MARK = "--- insights json ---"


def ev(t, event, flow="behaviours", **fields):
    """One metrics line as metrics.record writes it, at second `t` of 2026-12-20 10:00."""
    stamp = f"2026-12-20T10:{t // 60:02d}:{t % 60:02d}.000Z"
    return json.dumps(dict({"t": stamp, "event": event, "flow": flow, "session": None}, **fields))


def review_ev(t, model, file, verdict, judged=None):
    return ev(t, "review", model=model, file=file, verdict=verdict, behaviours={"B1": "covered"},
              mutants_judged=judged or {"missing test": 0, "equivalent": 0}, round=0)


SEEDED = [
    ev(0, "approval", file=".claude/work/main/INTENT.md", requirements_changed=True, size="M"),
    ev(5, "approval", file=".claude/work/main/INTENT.md", requirements_changed=False, size="M"),
    ev(10, "check", ok=False, failing=2, how="ran", seconds=1.0),
    ev(11, "stop", outcome="held", reason="not done", restart=1, total=1),
    ev(12, "check", ok=False, failing=2, how="reused", seconds=0.0),
    ev(13, "stop", outcome="held", reason="not done", restart=2, total=2),
    ev(14, "stop", outcome="handed_back", reason="3 restarts", restart=3, total=3),
    ev(20, "mapping", behaviours=2, questions=4, ambiguities=1, edge_cases=2),
    # tests/a.py: haiku twice (ACCEPT, ACCEPT), sonnet twice (REJECT, ACCEPT), opus once (ACCEPT)
    review_ev(30, "haiku", "tests/a.py", "ACCEPT", {"missing test": 5, "equivalent": 5}),
    review_ev(31, "sonnet", "tests/a.py", "REJECT"),
    review_ev(32, "opus", "tests/a.py", "ACCEPT"),
    review_ev(33, "haiku", "tests/a.py", "ACCEPT", {"missing test": 1, "equivalent": 2}),
    review_ev(34, "sonnet", "tests/a.py", "ACCEPT", {"missing test": 0, "equivalent": 1}),
    # tests/b.py: haiku ACCEPT, sonnet REJECT (one round each)
    review_ev(40, "haiku", "tests/b.py", "ACCEPT"),
    review_ev(41, "sonnet", "tests/b.py", "REJECT"),
    ev(50, "mutants", file="tests/a.py", total=10, killed=7, survived=3, timeout=1, baseline="ok"),
    ev(51, "mutants", file="tests/a.py", total=10, killed=9, survived=1, timeout=0, baseline="ok"),
    ev(60, "agent", agent="lodestar:test-reviewer-haiku", tokens=1000, duration_ms=2000),
    ev(61, "agent", agent="lodestar:test-reviewer-sonnet", tokens=500, duration_ms=1500),
    ev(62, "agent", agent="general-purpose"),
    ev(70, "evaluator", verdict="FAIL"),
    ev(90, "check", ok=True, failing=0, how="ran", seconds=2.0),
    ev(95, "evaluator", verdict="PASS"),
    ev(96, "check", ok=True, failing=0, how="ran", seconds=2.0),
    # the criteria flow, in the same file (a task that changed flow)
    ev(100, "approval", flow="criteria", file=".claude/work/main/criteria.json", requirements_changed=True,
       size="S"),
    ev(130, "check", flow="criteria", ok=True, failing=0, how="ran", seconds=1.0),
    ev(131, "stop", flow="criteria", outcome="allowed", reason="check green"),
]


def seed(r, lines):
    r.work.mkdir(parents=True, exist_ok=True)
    (r.work / ".metrics.jsonl").write_text("\n".join(lines) + "\n")


def digest_json(out):
    """The JSON block after the marker line of a printed digest."""
    return json.loads(out.split(MARK + "\n", 1)[1])


class Insights(unittest.TestCase):
    """§9 / C15: intent.py insights and /lodestar:insights print a digest plus JSON (repository-relative, no home
    path, no email), with insights-notes.md; close shows it; evals/compare_insights.py merges digests by flow."""

    def insights(self, r):
        res = r.cli("insights")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn(MARK, res.stdout)
        return res.stdout, digest_json(res.stdout)

    def test_insights_prints_digest_and_json(self):
        r = BRepo()
        seed(r, SEEDED)
        out, data = self.insights(r)
        self.assertEqual(data["events"], len(SEEDED))
        self.assertEqual(data["skipped"], 0)
        b = data["flows"]["behaviours"]
        self.assertEqual((b["approvals"], b["restarts"], b["hand_backs"]), (2, 2, 1))
        self.assertEqual(b["checks"], {"run": 3, "reused": 1, "green": 2})
        self.assertEqual(b["review_rounds"], {"files": 2, "max": 2, "mean": 1.5})
        self.assertEqual(b["verdicts"], {"haiku": {"ACCEPT": 3}, "opus": {"ACCEPT": 1},
                                         "sonnet": {"ACCEPT": 1, "REJECT": 2}})
        # a.py: haiku/sonnet agree at their common round 2; haiku/opus and opus/sonnet at round 1 (ACCEPT vs
        # ACCEPT, ACCEPT vs REJECT). b.py: haiku/sonnet disagree at round 1.
        self.assertEqual(b["agreement"]["haiku/sonnet"], {"files": 2, "agreed": 1, "share": 0.5})
        self.assertEqual(b["agreement"]["haiku/opus"], {"files": 1, "agreed": 1, "share": 1.0})
        self.assertEqual(b["agreement"]["opus/sonnet"], {"files": 1, "agreed": 0, "share": 0.0})
        # judged mutants: the latest review per model and file (haiku a.py 1+2, sonnet a.py 0+1)
        self.assertEqual(b["mutants"], {"runs": 2, "total": 20, "survived": 4, "judged_missing_test": 1,
                                        "judged_equivalent": 3})
        self.assertEqual(b["mapping_questions"], 4)
        self.assertEqual(b["evaluator"], {"PASS": 1, "FAIL": 1})
        self.assertEqual(b["agents"], {"runs": 3, "tokens": 1500, "duration_ms": 3500})
        self.assertEqual(b["time_to_green_s"], 90)
        c = data["flows"]["criteria"]
        self.assertEqual((c["approvals"], c["restarts"], c["hand_backs"]), (1, 0, 0))
        self.assertEqual(c["time_to_green_s"], 30)
        self.assertEqual(c["review_rounds"], {"files": 0, "max": 0, "mean": None})
        text = out.split(MARK)[0]
        for words in ("behaviours", "criteria", "haiku/sonnet", "1500", "90"):
            self.assertIn(words, text)
        self.assertLess(len(text.splitlines()), 40)   # short

    def test_insights_without_metrics_says_so(self):
        r = BRepo()
        out, data = self.insights(r)
        self.assertIn("No metrics", out)
        self.assertEqual((data["events"], data["skipped"], data["flows"]), (0, 0, {}))
        r.write_behaviours()
        out, data = self.insights(r)
        self.assertIn("No metrics", out)

    def test_no_home_paths_or_emails(self):
        r = BRepo()
        home = str(Path.home())
        mail = "someone" + "@" + "corp-mail.org"
        odd = home + "/secret/" + mail
        seed(r, SEEDED + [review_ev(200, odd, "tests/c.py", "ACCEPT"),
                          ev(201, "agent", agent=str(r.path.resolve()) + "/agent", tokens=1)])
        (r.work / "insights-notes.md").write_text(f"False alarm in {r.path.resolve()}/tests/c.py, "
                                                  f"seen from {home}/x, ask {mail}\n")
        out, data = self.insights(r)
        for bad in (home, mail, str(r.path.resolve()), str(r.path)):
            self.assertNotIn(bad, out)
        self.assertNotRegex(out, r"/(Users|home)/[A-Za-z0-9._-]+/")
        self.assertNotRegex(out, r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
        self.assertIn("./tests/c.py", data["notes"])
        self.assertIn("<email>", data["notes"])
        metrics = intent_module("metrics")
        self.assertEqual(metrics.scrub(f"{r.path}/a {home}/b {mail}", r.path), "./a ~/b <email>")

    def test_includes_insights_notes(self):
        r = BRepo()
        seed(r, SEEDED)
        notes = "# My notes\n\n- haiku's REJECT on tests/b.py was a false alarm\n- question 3 was useless\n"
        (r.work / "insights-notes.md").write_text(notes)
        out, data = self.insights(r)
        self.assertEqual(data["notes"], notes)
        self.assertIn(notes, out.split(MARK)[0])
        self.assertIn("insights-notes.md", out.split(MARK)[0])
        (r.work / "insights-notes.md").unlink()
        out, data = self.insights(r)
        self.assertIsNone(data["notes"])

    def test_corrupt_lines_skipped_and_counted(self):
        r = BRepo()
        seed(r, SEEDED[:3] + ["{not json", "[1, 2]", '{"no": "event"}', "", SEEDED[3][:20]])
        with (r.work / ".metrics.jsonl").open("ab") as f:
            f.write(b"\xff\xfe garbage\n")
        out, data = self.insights(r)
        self.assertEqual(data["skipped"], 5)
        self.assertEqual(data["events"], 3)
        self.assertEqual(data["flows"]["behaviours"]["approvals"], 2)
        self.assertIn("5 bad line(s) skipped", out.split(MARK)[0])
        metrics = intent_module("metrics")
        text, d, skipped = metrics.digest(r.work, r.path)
        self.assertEqual((skipped, d["skipped"]), (5, 5))
        self.assertIn(MARK, text)
        # an unreadable file: still exit 0, and it says so
        (r.work / ".metrics.jsonl").unlink()
        (r.work / ".metrics.jsonl").mkdir()
        res = r.cli("insights")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("can't be read", res.stdout)
        self.assertIn(MARK, res.stdout)
        # hooks still answer
        self.assertEqual(r.hook("stop", SID).returncode, 0)

    def test_close_first_run_shows_digest(self):
        r = BRepo()
        r.write_behaviours(); r.approve()
        res = r.cli("close", "--if-finished", "--yes")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("isn't marked done", res.stdout)
        self.assertTrue(r.work.exists())
        self.assertLess(res.stdout.index("Not closed"), res.stdout.index(MARK))
        self.assertEqual(digest_json(res.stdout)["flows"]["behaviours"]["approvals"], 1)

    def test_close_refusal_shows_digest(self):
        r = BRepo()
        r.write_behaviours(status="done"); r.approve()   # marked done but no reviews: check refuses
        res = r.cli("close", "--if-finished", "--yes")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Not closed", res.stdout)
        self.assertTrue(r.work.exists())
        self.assertLess(res.stdout.index("Not closed"), res.stdout.index(MARK))
        self.assertIn("behaviours", digest_json(res.stdout)["flows"])
        plain = r.cli("close", "--yes")   # the terminal form: the digest after the report, then the refusal
        self.assertNotEqual(plain.returncode, 0)
        self.assertIn(MARK, plain.stdout)
        self.assertTrue(r.work.exists())

    def test_close_deleting_run_shows_digest_before_deleting(self):
        r = BRepo()
        r.write_behaviours(status="done"); r.approve(); r.accept_all(); r.eval_pass()
        res = r.cli("close", "--if-finished", "--yes")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(r.work.exists(), res.stdout)
        self.assertLess(res.stdout.index(MARK), res.stdout.index("Working folder deleted."))
        data = json.loads(res.stdout.split(MARK + "\n", 1)[1].split("\nWorking folder deleted.")[0])
        self.assertEqual(data["flows"]["behaviours"]["evaluator"]["PASS"], 1)

    def test_insights_command_file(self):
        text = (ROOT / "commands" / "insights.md").read_text()
        self.assertIn('!`python3 "${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py" insights`', text)
        self.assertIn('allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py" insights:*)', text)
        self.assertIn("unchanged", text)
        self.assertIn("maintainer", text)
        self.assertIn("PR description", text)
        close = (ROOT / "commands" / "close.md").read_text()
        self.assertIn(MARK, close)

    def compare(self, *paths):
        import subprocess
        return subprocess.run([sys.executable, str(ROOT / "evals" / "compare_insights.py"), *map(str, paths)],
                              capture_output=True, text=True)

    def test_compare_median_mean_by_flow(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)

        def digest(flows):
            return f"Some readable text\n{MARK}\n" + json.dumps({"events": 1, "skipped": 0, "flows": flows,
                                                                  "notes": None}, indent=2) + "\n"

        def flow(approvals, tokens, share=None, ttg=None):
            d = {"approvals": approvals, "agents": {"runs": 1, "tokens": tokens, "duration_ms": 1},
                 "time_to_green_s": ttg}
            if share is not None:
                d["agreement"] = {"haiku/sonnet": {"files": 1, "agreed": 1, "share": share}}
            return d
        one = Path(tmp.name) / "one.md"   # two digests pasted in one file, with prose around them
        one.write_text("Task A:\n" + digest({"behaviours": flow(1, 100, 1.0, 60)}) + "\nTask B:\n```\n"
                       + digest({"behaviours": flow(2, 200, 0.5, 120), "criteria": flow(1, 50)}) + "```\n")
        two = Path(tmp.name) / "two.txt"
        two.write_text(digest({"behaviours": flow(6, 900, 0.0)}))
        res = self.compare(one, two)
        self.assertEqual(res.returncode, 0, res.stderr)
        out = res.stdout
        beh, crit = out.split("Flow criteria")[0], out.split("Flow criteria")[1]
        self.assertIn("Flow behaviours", beh)
        self.assertRegex(beh, r"approvals\s*: median 2, mean 3 \(3 digests\)")
        self.assertRegex(beh, r"agents\.tokens\s*: median 200, mean 400 \(3 digests\)")
        self.assertRegex(beh, r"agreement\.haiku/sonnet\.share\s*: median 0\.5, mean 0\.5 \(3 digests\)")
        self.assertRegex(beh, r"time_to_green_s\s*: median 90, mean 90 \(2 digests\)")
        self.assertRegex(crit, r"approvals\s*: median 1, mean 1 \(1 digest\)")
        # main() is callable and returns the exit code
        sys.path.insert(0, str(ROOT / "evals"))
        import importlib
        mod = importlib.import_module("compare_insights")
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(mod.main([str(two)]), 0)
        self.assertRegex(buf.getvalue(), r"approvals\s*: median 6, mean 6 \(1 digest\)")
        # unreadable input: exit 2
        bad = Path(tmp.name) / "bad.md"
        bad.write_text(f"{MARK}\n{{not json\n")
        empty = Path(tmp.name) / "empty.md"
        empty.write_text("no digest here\n")
        for paths in ((Path(tmp.name) / "missing.md",), (bad,), (empty,), (two, bad), ()):
            res = self.compare(*paths)
            self.assertEqual(res.returncode, 2, (paths, res.stdout, res.stderr))
            self.assertTrue(res.stderr.strip(), paths)

BEL, OSC = "\u0007", "\u001b]777;notify;Lodestar;"
STAGE_LINE = re.compile(r"^\[(done|pending|failing)\] (\S.*)$")
NO_BELL = {"CLAUDE_PLUGIN_OPTION_BELL": ""}   # whatever the caller's environment says


def out_json(res):
    """A hook's JSON output, or {} when it printed nothing."""
    return json.loads(res.stdout) if res.stdout.strip() else {}


def stage_lines(out):
    return [l for l in out.splitlines() if STAGE_LINE.match(l)]


class Interface(unittest.TestCase):
    """§11 / C20: progress, notifications and context through Claude Code's interface. None of it is a gate:
    a failure in any of it never blocks, and a held session stays held."""

    def held_criteria(self, verify="false"):
        r = Repo()
        r.write_intent(verify=verify); r.approve()
        r.hook("post-tool", dict(r.edit("calc.py"), **SID))   # this session changed something: it is held
        return r

    def held_behaviours(self):
        r = BRepo()
        r.write_behaviours(); r.approve(); r.eval_pass()
        r.hook("post-tool", dict(r.edit("app.py"), **SID))
        return r

    # ------------------------------------------------------------ hooks.json and plugin.json
    def test_every_hook_has_status_message(self):
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]
        seen = 0
        for event, entries in hooks.items():
            for entry in entries:
                for h in entry["hooks"]:
                    seen += 1
                    msg = h.get("statusMessage")
                    self.assertTrue(isinstance(msg, str) and msg.startswith("Lodestar: "), (event, h))
                    self.assertLessEqual(len(msg), 50, msg)
                    self.assertNotIn("\n", msg)
        self.assertGreaterEqual(seen, 9)
        cmd = 'python3 "${CLAUDE_PLUGIN_ROOT}/intent-mode/intent.py" '
        self.assertEqual(hooks["SubagentStart"][0]["hooks"][0]["command"], cmd + "subagent-start")
        (note,) = hooks["Notification"]
        self.assertEqual(note["hooks"][0]["command"], cmd + "notification")
        self.assertEqual(set(note["matcher"].split("|")), {"permission_prompt", "idle_prompt", "agent_needs_input"})
        self.assertIn("checking done conditions", hooks["Stop"][0]["hooks"][0]["statusMessage"])

    def test_plugin_declares_bell_option_off_by_default(self):
        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
        bell = plugin["userConfig"]["bell"]
        self.assertEqual(bell["type"], "boolean")
        self.assertIs(bell["default"], False)
        self.assertTrue(bell["title"] and bell["description"])

    def test_new_hook_commands_are_known_to_the_script(self):
        mod = intent_module("intent")
        for cmd, event in (("subagent-start", "SubagentStart"), ("notification", "Notification")):
            self.assertIn(cmd, mod.HOOKS)
            self.assertEqual(mod.HOOK_EVENTS[cmd], event)
        self.assertEqual(set(mod.HOOK_EVENTS), set(mod.HOOKS))

    # ------------------------------------------------------------ PreToolUse
    def test_deny_carries_system_message(self):
        r = Repo()
        res = r.hook("pre-tool", r.edit("app.py"))
        out = out_json(res)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        msg = out["systemMessage"]
        self.assertTrue(msg.startswith("[Lodestar] denied: "), msg)
        self.assertNotIn("\n", msg)
        self.assertLess(len(msg), len(out["hookSpecificOutput"]["permissionDecisionReason"]))
        r.write_intent()
        out = out_json(r.hook("pre-tool", r.edit(".claude/work/main/INTENT.md")))
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask")
        self.assertTrue(out["systemMessage"].startswith("[Lodestar] approval asked: "), out["systemMessage"])
        self.assertNotIn("\n", out["systemMessage"])

    # ------------------------------------------------------------ Stop
    def assert_held_then_handed_back(self, r, needle, env=None):
        env = dict(NO_BELL, INTENT_MAX_BLOCKS="3", **(env or {}))
        for i in (1, 2, 3):
            res = r.hook("stop", SID, env=env)
            self.assertEqual(res.returncode, 2, f"stop {i} let through: {res.stdout}")
            first = res.stderr.splitlines()[0]
            self.assertTrue(first.startswith("[Lodestar] not done: "), first)
            self.assertIn(needle, first)
            self.assertIn(f"restart {i}/3", res.stderr)            # Claude still gets the full reason
            self.assertIn("NOT DONE.", res.stderr)
            reason = self.assert_held_json(res, needle)["reason"]   # the same reason, as JSON on stdout
            self.assertIn(f"restart {i}/3", reason)
            self.assertIn("NOT DONE.", reason)
        res = r.hook("stop", SID, env=env)                          # the hand-back
        self.assertEqual(res.returncode, 0)
        out = out_json(res)
        self.assertTrue(out["systemMessage"].startswith("[Lodestar] "), out)
        self.assertNotIn("\n", out["systemMessage"])
        self.assertIn("needs-human", out["systemMessage"])
        self.assertTrue(out["terminalSequence"].startswith(OSC) and out["terminalSequence"].endswith(BEL), out)
        self.assertIn("Stopped after 3 restarts", (r.work / "needs-human").read_text())
        return res

    def assert_held_json(self, res, needle=None):
        """A held Stop: exit 2 (blocking even if the JSON were lost) and one JSON object on stdout, whose reason
        is the full report Claude reads (the stderr text) and whose systemMessage is the human's one line."""
        self.assertEqual(res.returncode, 2, res.stdout)
        out = json.loads(res.stdout)                                # valid JSON, and nothing else on stdout
        self.assertEqual(out["decision"], "block")
        reason = out["reason"]
        self.assertTrue(isinstance(reason, str) and reason.strip(), out)
        self.assertIn("[Intent mode] Not done (restart ", reason)
        self.assertIn("✗", reason)                             # the report's failing lines
        self.assertIn(reason.strip(), res.stderr)                   # the same text as stderr
        msg = out["systemMessage"]
        self.assertTrue(msg.startswith("[Lodestar] not done:"), msg)
        self.assertNotIn("\n", msg)
        self.assertEqual(msg, res.stderr.splitlines()[0])
        if needle:
            self.assertIn(needle, msg)
        return out

    def test_held_stop_json_on_unreadable_state(self):
        env = dict(NO_BELL, INTENT_MAX_BLOCKS="3")
        crit = self.held_criteria()
        (crit.work / "criteria.json").write_text("{not json")
        beh = self.held_behaviours()
        (beh.work / "INTENT.md").unlink()
        (beh.work / "INTENT.md").mkdir()                            # present but can't be read as a file
        mod = self.held_behaviours()                                # the behaviour flow's module is missing
        cases = ((crit, "not valid JSON", {}), (beh, "can't be read", {}),
                 (mod, "behaviour flow can't be evaluated", {"INTENT_BEHAVIOURS_MODULE": "nonexistent"}))
        for r, needle, extra in cases:
            for i in (1, 2, 3):                                     # held on every Stop, never let through
                res = r.hook("stop", SID, env=dict(env, **extra))
                self.assertEqual(res.returncode, 2, f"{needle}: stop {i} let through: {res.stdout}")
                self.assertIn(needle, self.assert_held_json(res, needle)["reason"])
                self.assertIn(needle, res.stderr)

    def test_stop_block_one_line_message_and_still_held_criteria_flow(self):
        r = self.held_criteria()
        self.assert_held_then_handed_back(r, "C1")

    def test_stop_block_one_line_message_and_still_held_behaviour_flow(self):
        r = self.held_behaviours()
        self.assert_held_then_handed_back(r, "review pending")

    def test_hand_back_rings_only_with_the_option(self):
        r = self.held_criteria()
        env = {"INTENT_MAX_BLOCKS": "1", "CLAUDE_PLUGIN_OPTION_BELL": "true"}
        self.assertEqual(r.hook("stop", SID, env=env).returncode, 2)
        seq = out_json(r.hook("stop", SID, env=env))["terminalSequence"]
        self.assertTrue(seq.startswith(BEL + OSC), repr(seq))

    # ------------------------------------------------------------ SubagentStart and SessionStart
    def runs_marker(self):
        """A file outside the repository that the task's check command appends to: proof of a check run."""
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name).resolve() / "check-runs"

    def test_subagent_start_adds_context(self):
        r = BRepo()
        runs = self.runs_marker()
        r.write_behaviours(behaviours=(B1, B2.replace(" (critical)", "")), checks=(f"echo ran >> {runs}",))
        r.approve(); r.eval_pass()
        r.hook("post-tool", dict(r.edit("app.py"), **SID))
        start = {"hook_event_name": "SubagentStart", "agent_type": "test-reviewer-promises", **SID}
        out = out_json(r.hook("subagent-start", start))   # no check has run yet
        ctx = out["hookSpecificOutput"]
        self.assertEqual(ctx["hookEventName"], "SubagentStart")
        text = ctx["additionalContext"]
        self.assertIn("behaviours", text)
        self.assertIn(B1[2:], text)
        self.assertIn("B2: Given a negative number", text)
        self.assertIn("no check has run yet", text)
        self.assertFalse(runs.exists())                             # it never runs the checks
        self.assertEqual(r.hook("stop", SID).returncode, 2)         # the Stop hook's check fills the cache
        before = runs.read_text()
        cache = (r.work / ".check-cache").read_text()
        text = out_json(r.hook("subagent-start", start))["hookSpecificOutput"]["additionalContext"]
        self.assertIn("review pending", text)                        # the open conditions, from the last check
        self.assertIn("[pending] reviews: 0/1 files accepted", text)
        self.assertEqual(runs.read_text(), before)
        self.assertEqual((r.work / ".check-cache").read_text(), cache)
        self.assertEqual(len(events(r, "check")), 1)

    def test_subagent_start_criteria_flow_and_no_task(self):
        r = Repo()
        self.assertEqual(r.hook("subagent-start", {"agent_type": "x"}).stdout.strip(), "")   # no task: nothing
        self.assertFalse(r.work.exists())
        r.write_intent(); r.approve()
        text = out_json(r.hook("subagent-start", {"agent_type": "x"}))["hookSpecificOutput"]["additionalContext"]
        self.assertIn("criteria", text)
        self.assertIn("C1: add(2,3)==5", text)
        (r.work / ".check-cache").write_text("{not json")             # an unreadable cache never breaks it
        res = r.hook("subagent-start", {"agent_type": "x"})
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("C1", out_json(res)["hookSpecificOutput"]["additionalContext"])

    def test_session_start_adds_open_conditions(self):
        r = self.held_behaviours()
        self.assertEqual(r.hook("stop", SID).returncode, 2)
        out = r.hook("session-start", {"source": "resume"}).stdout
        self.assertIn('## State for branch "main"', out)              # the text it always gave
        tail = out.split('## State for branch "main"', 1)[1]
        self.assertIn("Flow: behaviours", tail)
        self.assertIn("review pending", tail)
        self.assertIn("[pending] reviews: 0/1 files accepted", tail)

    # ------------------------------------------------------------ Notification
    def test_notification_sends_osc_no_bell_by_default(self):
        r = Repo()
        res = r.hook("notification", {"hook_event_name": "Notification", "notification_type": "permission_prompt",
                                      "message": "Claude needs your permission to use Bash"}, env=NO_BELL)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(out_json(res), {"terminalSequence": OSC + "Claude needs your permission to use Bash" + BEL})
        self.assertFalse(r.work.exists())   # nothing written
        # a message can't smuggle its own escape sequence, and stays short
        seq = out_json(r.hook("notification", {"message": "a\u001b]0;x\u0007b;c" + "z" * 300}, env=NO_BELL))
        seq = seq["terminalSequence"]
        self.assertEqual(seq.count("\u001b"), 1)
        self.assertEqual(seq.count(BEL), 1)
        self.assertLessEqual(len(seq), len(OSC) + 120)
        empty = out_json(r.hook("notification", {}, env=NO_BELL))["terminalSequence"]
        self.assertTrue(empty.startswith(OSC) and len(empty) > len(OSC) + 1)

    def test_bell_when_option_on(self):
        r = Repo()
        for value, rings in (("true", True), ("1", True), ("TRUE", True), ("false", False), ("0", False)):
            res = r.hook("notification", {"message": "idle"}, env={"CLAUDE_PLUGIN_OPTION_BELL": value})
            seq = out_json(res)["terminalSequence"]
            self.assertEqual(seq, (BEL if rings else "") + OSC + "idle" + BEL, value)

    def test_new_hooks_are_cheap(self):
        import tempfile
        r = self.held_behaviours()
        self.assertEqual(r.hook("stop", SID).returncode, 2)
        for sub, cap in (("notification", 2), ("subagent-start", 3)):
            with tempfile.TemporaryDirectory() as d:
                trace = Path(d) / "trace"
                r.hook(sub, {"message": "x"}, env={"GIT_TRACE": str(trace)})
                n = sum(1 for l in trace.read_text().splitlines() if "built-in: git" in l) if trace.exists() else 0
            self.assertLessEqual(n, cap, sub)

    # ------------------------------------------------------------ the stage list
    def test_check_ends_with_stage_list_both_flows(self):
        r = Repo()
        r.write_intent(); r.approve(); r.eval_pass()
        out = r.cli("check").stdout
        lines = out.strip().splitlines()
        self.assertEqual(lines[-1], "EVERYTHING MATCHES THE INTENT.")
        stages = stage_lines(out)
        self.assertEqual(stages, ["[done] approval", "[done] checks: 1/1 passing", "[done] evaluator"])
        self.assertEqual(lines[-1 - len(stages):-1], stages)          # the last block before the verdict
        r.write_intent(verify="false", status="active"); r.approve()
        r.hook("post-tool", r.edit(".claude/work/main/criteria.json"))
        stages = stage_lines(r.cli("check").stdout)
        self.assertIn("[failing] checks: 0/1 passing", stages)
        self.assertIn("[pending] evaluator: no verdict yet", stages)
        # the behaviour flow: two mapped files, one accepted
        b = BRepo()
        b.write_behaviours()
        b.write_file("tests/test_more.py", "# B1\n")
        b.commit("tests/test_more.py")
        tmap = json.loads((b.work / "test-map.json").read_text())
        tmap["tests/test_more.py"] = {"behaviours": ["B1"], "command": "true"}
        b.write_map(tmap)
        b.approve()
        b.review("tests/test_behaviours.py", "promises"); b.review("tests/test_behaviours.py", "tests")
        out = b.check().stdout
        stages = stage_lines(out)
        names = [STAGE_LINE.match(l).group(2).split(":")[0] for l in stages]
        self.assertEqual(names, ["draft", "Example Mapping", "approval", "tests", "reviews", "mutants", "checks",
                                 "evaluator"])
        self.assertIn("[pending] reviews: 1/2 files accepted", stages)
        self.assertIn("[done] checks: 1/1 passing", stages)
        self.assertEqual(out.strip().splitlines()[-1], "NOT DONE.")
        unapproved = BRepo()
        unapproved.write_behaviours()
        stages = stage_lines(unapproved.check().stdout)
        self.assertTrue([l for l in stages if l.startswith("[failing] approval")], stages)

    def test_interface_failure_never_blocks(self):
        crash = dict(NO_BELL, INTENT_STAGE_CRASH="1")
        r = Repo()
        r.write_intent(); r.approve(); r.eval_pass()
        r.hook("post-tool", dict(r.edit("calc.py"), **SID))
        res = r.hook("stop", SID, env=crash)
        self.assertEqual(res.returncode, 0, res.stderr)              # green stays green
        res = run([sys.executable, str(ROOT / "intent-mode" / "intent.py"), "check"], r.path, env=crash)
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertIn("EVERYTHING MATCHES THE INTENT.", res.stdout)
        self.assertFalse(stage_lines(res.stdout))
        held = self.held_behaviours()
        for i in (1, 2):                                             # failing stays held, with or without it
            res = held.hook("stop", SID, env=crash)
            self.assertEqual(res.returncode, 2, res.stdout)
            self.assertIn("review pending", res.stderr)
        self.assertEqual(held.check(env=crash).returncode, 1)
        crit = self.held_criteria()
        self.assertEqual(crit.hook("stop", SID, env=crash).returncode, 2)
        self.assertEqual(crit.hook("stop", SID, env=crash).returncode, 2)

    # ------------------------------------------------------------ review rounds
    def review_out(self, r, rel, model, verdict, finding="None."):
        name = f"reviews/{model}/{key_of(rel)}.md"
        payload = dict(r.edit(r.rel_work(name), "Write"), agent_type=f"test-reviewer-{model}")
        f = r.work / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"VERDICT: {verdict}\n- B1: covered — why\n\n## Findings\n{finding}\n\n## Mutants\nNone.\n")
        return out_json(r.hook("post-tool", payload)).get("systemMessage")

    def test_round_verdicts_in_system_message(self):
        r = BRepo()
        r.write_behaviours(); r.approve()
        rel = "tests/test_behaviours.py"
        self.assertIsNone(self.review_out(r, rel, "promises", "ACCEPT"))
        msg = self.review_out(r, rel, "tests", "REJECT", "- the sum is never checked")   # the second one ends the round
        self.assertTrue(msg.startswith("[Lodestar] "), msg)
        self.assertIn(rel, msg)
        self.assertIn("rejected", msg)
        lines = msg.splitlines()
        for name, verdict in (("promises", "ACCEPT"), ("tests", "REJECT")):
            (line,) = [l for l in lines if l.lstrip("- ").startswith(name + ":")]
            self.assertIn(verdict, line)
        self.assertIn("the sum is never checked", msg)
        # A repeat round asks only the reviewer that rejected: its new rejection ends it, its ACCEPT doesn't.
        r.write_file(rel, "# covers B1, edited\n")
        msg = self.review_out(r, rel, "tests", "REJECT", "- still not checked")
        self.assertIn("rejected", msg)
        self.assertIn("promises: no current review", msg)
        r.write_file(rel, "# covers B1, edited again\n")
        self.assertIsNone(self.review_out(r, rel, "tests", "ACCEPT"))
        self.assertIn("accepted", self.review_out(r, rel, "promises", "ACCEPT"))

    # ------------------------------------------------------------ the status line script
    def statusline(self, cwd, env=None):
        import subprocess
        script = ROOT / "intent-mode" / "statusline.py"
        e = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        e.update(env or {})
        return subprocess.run([str(script)], input=json.dumps({"cwd": str(cwd), "workspace": {"current_dir": str(cwd)}}),
                              capture_output=True, text=True, cwd=str(ROOT), env=e)

    def test_no_bin_folder(self):
        # claude.ai refuses plugins with files in bin/: the status line script lives in intent-mode/
        self.assertFalse((ROOT / "bin").exists())

    def test_statusline_script_reads_cache_only(self):
        script = ROOT / "intent-mode" / "statusline.py"
        self.assertTrue(os.access(str(script), os.X_OK))
        self.assertEqual(script.read_text().splitlines()[0], "#!/usr/bin/env python3")
        r = BRepo()
        runs = self.runs_marker()
        r.write_behaviours(size="M", checks=(f"echo ran >> {runs}",), extra=LARGE)
        r.approve()
        res = self.statusline(r.path)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), "behaviours · M · not checked yet")
        self.assertFalse(runs.exists())
        self.assertFalse((r.work / ".check-cache").exists())
        r.hook("post-tool", dict(r.edit("app.py"), **SID))
        self.assertEqual(r.hook("stop", SID).returncode, 2)
        cache = (r.work / ".check-cache").read_text()
        before = runs.read_text()
        res = self.statusline(r.path)
        self.assertEqual(res.stdout.strip(), "behaviours · M · reviews: 0/1 files accepted")
        self.assertEqual(runs.read_text(), before)                       # never runs the checks
        self.assertEqual((r.work / ".check-cache").read_text(), cache)
        self.assertEqual(len(events(r, "check")), 1)
        crit = Repo()
        crit.write_intent(); crit.approve(); crit.eval_pass()
        crit.hook("post-tool", dict(crit.edit("calc.py"), **SID))
        self.assertEqual(crit.hook("stop", SID).returncode, 0)
        self.assertEqual(self.statusline(crit.path).stdout.strip(), "criteria · S · done")
        (crit.work / ".check-cache").write_text("{broken")
        res = self.statusline(crit.path)
        self.assertEqual((res.returncode, res.stdout.strip()), (0, "criteria · S · not checked yet"))
        empty = Repo()
        self.assertEqual(self.statusline(empty.path).stdout.strip(), "Lodestar · no intent yet")
        import tempfile
        with tempfile.TemporaryDirectory() as d:                          # not a repository: still one line
            res = self.statusline(d)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(len(res.stdout.strip().splitlines()), 1)


def ast_dump_of(source, name):
    """ast.dump of the top-level function `name` in source."""
    import ast
    return next(ast.dump(n) for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == name)


class ClosingProposals(unittest.TestCase):
    """C21: a backlog item carries the agent's proposal as it is written; a proposal is not a decision, and close's
    refusal groups the items by proposal so the human confirms the whole list in one answer."""

    def done_repo(self, backlog):
        r = BRepo()
        r.write_behaviours(status="done"); r.approve(); r.accept_all(); r.eval_pass()
        (r.work / "BACKLOG.md").write_text(backlog)
        return r

    def test_proposed_only_item_keeps_close_refused(self):
        r = self.done_repo("- Cache the results [proposed: ROADMAP.md]\n- Old idea [dropped]\n")
        for args in (("close", "--yes"), ("close", "--yes", "--force")):
            res = r.cli(*args)
            self.assertNotEqual(res.returncode, 0, res.stdout)
            self.assertIn("Cache the results", res.stderr)
            self.assertNotIn("Old idea", res.stderr)
            self.assertTrue(r.work.is_dir())

    def test_refusal_groups_items_by_proposal_unproposed_last(self):
        r = self.done_repo("- Alpha idea [proposed: drop]\n- Beta idea [proposed: ROADMAP.md]\n- Gamma idea\n"
                           "- Delta idea [proposed: ROADMAP.md]\n- Epsilon idea [proposed: next brief]\n"
                           "- Zeta idea [kept: ROADMAP.md]\n")
        res = r.cli("close", "--yes", "--force")
        self.assertNotEqual(res.returncode, 0)
        lines = res.stderr.splitlines()
        at = {name: next(i for i, l in enumerate(lines) if name in l)
              for name in ("Alpha", "Beta", "Gamma", "Delta", "Epsilon")}
        self.assertNotIn("Zeta", res.stderr)
        self.assertEqual(at["Delta"], at["Beta"] + 1, res.stderr)   # one group per proposal, items together
        self.assertGreater(at["Gamma"], max(at["Alpha"], at["Delta"], at["Epsilon"]), res.stderr)   # none: last
        heads = [l for l in lines[:at["Beta"]] if "ROADMAP.md" in l]
        self.assertTrue(heads, res.stderr)                           # the group is headed by its proposal
        self.assertEqual(sum("ROADMAP.md" in l for l in lines[at["Alpha"]:at["Gamma"]]), 1, res.stderr)
        self.assertIn("one answer", res.stderr)

    def test_kept_item_is_settled(self):
        r = self.done_repo("- Cache the results [kept: ROADMAP.md]\n")
        res = r.cli("close", "--yes")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertFalse(r.work.exists())

    def test_method_asks_for_a_proposal_on_each_item(self):
        method = (ROOT / "intent-mode" / "METHOD.md").read_text()
        rule7 = next(l for l in method.splitlines() if l.startswith("7. "))
        for needed in ("[proposed: ROADMAP.md|next brief|issue|drop]", "[kept: <where>]", "[dropped]", "[done]",
                       "not a decision"):
            self.assertIn(needed, rule7, needed)


def counting(test):
    """A check command that leaves one line in a file outside the repository each time it runs, and its counter."""
    import tempfile
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    counter = Path(tmp.name) / "runs"
    return f'echo x >> "{counter}"', (lambda: len(counter.read_text().splitlines()) if counter.exists() else 0)


class RoadmapKeepsVerdict(unittest.TestCase):
    """C22: a change limited to the root ROADMAP.md keeps the evaluator's PASS and the cached check, in both flows;
    any other change still makes them stale, and a held session stays held."""

    FLOWS = ("criteria", "behaviours")

    def done_repo(self, flow, verify):
        r = BRepo()
        if flow == "criteria":
            r.write_intent(verify=verify); r.approve(); r.eval_pass()
        else:
            r.write_behaviours(checks=(verify,)); r.approve(); r.accept_all(); r.eval_pass()
        return r

    def edit(self, r, rel, text):
        r.write_file(rel, text)
        r.hook("post-tool", r.edit(rel, "Write"))

    def test_roadmap_only_edit_keeps_verdict_and_cached_check(self):
        for flow in self.FLOWS:
            for committed in (False, True):
                with self.subTest(flow=flow, committed=committed):
                    verify, runs = counting(self)
                    r = self.done_repo(flow, verify)
                    if committed:   # a ROADMAP.md the project already keeps, edited at closing
                        r.write_file("ROADMAP.md", "# Roadmap\n")
                        r.commit("ROADMAP.md")
                        r.eval_pass()
                    res = r.hook("stop")
                    self.assertEqual(res.returncode, 0, res.stderr)
                    self.assertEqual(runs(), 1)
                    self.edit(r, "ROADMAP.md", "# Roadmap\n- Cache the results\n")
                    res = r.hook("stop")
                    self.assertEqual(res.returncode, 0, res.stderr)
                    self.assertEqual(runs(), 1, "the cached check is reused")
                    r.commit("ROADMAP.md")   # committed with the work: still the same verdict
                    res = r.check()
                    self.assertEqual(res.returncode, 0, res.stdout)
                    self.assertIn("independent evaluator: PASS", res.stdout)

    def test_other_changes_make_verdict_stale(self):
        cases = {"roadmap and code": {"ROADMAP.md": "# Roadmap\n", "app.py": "x = 1\n"},
                 "nested roadmap": {"docs/ROADMAP.md": "# Roadmap\n"}}
        for flow in self.FLOWS:
            for name, files in cases.items():
                with self.subTest(flow=flow, case=name):
                    verify, runs = counting(self)
                    r = self.done_repo(flow, verify)
                    self.assertEqual(r.hook("stop").returncode, 0)
                    self.assertEqual(runs(), 1)
                    for rel, text in files.items():
                        self.edit(r, rel, text)
                    res = r.hook("stop")
                    self.assertEqual(res.returncode, 2, res.stderr)
                    self.assertIn("stale", res.stderr)
                    self.assertEqual(runs(), 2, "the cached check is not reused")
                    self.assertIn("PASS verdict is stale", r.check().stdout)

    def full_tree_seal(self, r):
        """Rewrites the evaluator's seal as a kit from before this rule wrote it: the fingerprint of every file,
        ROADMAP.md included (an older plugin, or the copy a repository's settings run, sealing the verdict)."""
        ctx = intent_module("intent").Ctx(str(r.path))
        seal = r.work / ".eval-seal"
        data = json.loads(seal.read_text())
        data["tree"] = ctx.tree()
        seal.write_text(json.dumps(data))
        previous_version(r)

    def test_seal_from_an_older_kit_stays_valid_with_a_roadmap(self):
        """A PASS sealed with the full fingerprint (before ROADMAP.md was set aside) stays fresh while nothing
        changed, even when the repository keeps a ROADMAP.md; any change, the roadmap included, makes it stale."""
        for flow in self.FLOWS:
            for change in (None, "ROADMAP.md", "app.py"):
                with self.subTest(flow=flow, change=change):
                    r = self.done_repo(flow, "true")
                    r.write_file("ROADMAP.md", "# Roadmap\n")
                    r.commit("ROADMAP.md")
                    r.eval_pass()
                    self.full_tree_seal(r)
                    if change is None:
                        res = r.check()
                        self.assertEqual(res.returncode, 0, res.stdout)
                        self.assertIn("independent evaluator: PASS", res.stdout)
                        self.assertEqual(r.hook("stop").returncode, 0)
                    else:   # an old seal never knew the verdict-only fingerprint: fail safe, stale
                        self.edit(r, change, "# changed\n")
                        self.assertIn("PASS verdict is stale", r.check().stdout)
                        res = r.hook("stop")
                        self.assertEqual(res.returncode, 2, res.stderr)

    def test_held_session_stays_held_after_roadmap_edit(self):
        for flow in self.FLOWS:
            with self.subTest(flow=flow):
                r = self.done_repo(flow, "false")   # check fails for another reason than the verdict
                self.assertEqual(r.hook("stop").returncode, 2)
                self.edit(r, "ROADMAP.md", "# Roadmap\n- Cache the results\n")
                for _ in range(3):
                    res = r.hook("stop")
                    self.assertEqual(res.returncode, 2, res.stderr)
                    self.assertIn("Not done", res.stderr)


class Docs(unittest.TestCase):
    """C16: the method, the agents and the docs describe both flows, the metrics and their limits."""

    @staticmethod
    def text(*parts):
        return ROOT.joinpath(*parts).read_text()

    def test_method_mentions_flow_behaviours_default(self):
        method = self.text("intent-mode", "METHOD.md")
        for needed in ("Flow: behaviours", "Flow: criteria", "by default", "Size:", "Status:", "Spec:",
                       "## Behaviours", "(critical)", "## Checks", "draft.md", "example-mapper", "AskUserQuestion",
                       "up to 4", "## Clarifications", "test-map.json", "supporting", "path.py::function",
                       "every changed test file", "mutants", "test-reviewer-promises", "without a model override",
                       "task list", "insights-notes.md", "digest", "{WORK}", "{SCRIPT}"):
            self.assertIn(needed, method, needed)
        # Placeholders are filled in the injected text: none is left for the session to read.
        out = BRepo().hook("session-start", {"source": "startup"}).stdout
        self.assertIn("Flow: behaviours", out)
        self.assertNotIn("{WORK}", out)
        self.assertNotIn("{SCRIPT}", out)

    def test_limitations_names_each_limit(self):
        limits = self.text("docs", "limitations.md")
        for limit, needed in [("reviewer recall", "92.7%"), ("reviewer recall", "92.3%"),
                              ("false alarms", "1.7"), ("false alarms", "2.8%"),
                              ("measured in the research", "not on your code"),
                              ("model override", "only through the Agent/Task tool"),
                              ("metrics", "can't measure recall"),
                              ("mutation", "Python only"), ("mutation", "equivalent mutants"),
                              ("mutation", "without `.git`"),
                              ("Example Mapping", "soft gate"),
                              ("default", "enlarged E3"), ("default", "2026-12-20"),
                              ("held Stop", "exits 2 and prints a JSON object with `decision`, `reason` and "
                                            "`systemMessage`"),
                              ("held Stop", "up to Claude Code"),
                              ("status line", "can't install the status line"),
                              ("test guard", "name and folder patterns")]:
            self.assertIn(needed, limits, f"{limit}: {needed}")

    def test_reference_documents_new_files(self):
        ref = self.text("docs", "reference.md")
        for needed in ("test-map.json", "reviews/", ".mutants", ".metrics.jsonl", "insights", "insights-notes.md",
                       "mutants <test-file>", "/lodestar:insights", "SubagentStart", "Notification",
                       "mapping.md", "draft.md", ".review-seals.json", "intent-mode/statusline.py", "`supporting`",
                       "VERDICT: ACCEPT", "Flow: behaviours"):
            self.assertIn(needed, ref, needed)

    def test_hook_messages_name_the_flows_files(self):
        def reason(r):
            res = r.hook("pre-tool", r.edit("app.py", "Write"))
            return json.loads(res.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        b = BRepo()
        b.write_behaviours(cover=False)   # written, not approved
        self.assertIn("INTENT.md", reason(b))
        self.assertNotIn("criteria.json", reason(b))
        self.assertNotIn("criteria.json", b.hook("prompt", {"prompt": "hello"}).stdout)
        c = BRepo()
        c.write_intent()                  # criteria flow, not approved
        self.assertIn("INTENT.md and criteria.json", reason(c))
        self.assertIn("INTENT.md and criteria.json", c.hook("prompt", {"prompt": "hello"}).stdout)
        none = BRepo()                    # no intent yet: the default flow is named
        self.assertIn("behaviour flow by default", reason(none))

    def test_agents_work_in_both_flows(self):
        evaluator = self.text("agents", "intent-evaluator.md")
        for needed in ("## Behaviours", "criteria.json", "test-map.json", "reviews/", "claims",
                       "deleted test file"):
            self.assertIn(needed, evaluator, needed)
        implementer = self.text("agents", "intent-implementer.md")
        for needed in ("behaviours", "criteria", "test-map.json", "never write"):
            self.assertIn(needed, implementer, needed)
        for doc in ("README.md", "docs/guide.md"):
            text = self.text(doc)
            for needed in ("Flow: criteria", "/lodestar:insights", "statusLine", "intent-mode/statusline.py", "bell",
                           "mutants"):
                self.assertIn(needed, text, f"{doc}: {needed}")

    def test_closing_needs_no_second_round_of_checks(self):
        """C23: the backlog is sorted before the evaluator, ROADMAP.md is committed with the work, the roadmap-only
        limit is documented, and Lodestar does nothing with pull requests."""
        method = self.text("intent-mode", "METHOD.md")
        closing = method[method.index("## Closing"):]
        for needed in ("before the evaluator", "ROADMAP.md", "committed with the work", "keeps the verdict",
                       "only deletes the working folder"):
            self.assertIn(needed, closing, needed)
        self.assertLess(closing.index("BACKLOG"), closing.index("intent-evaluator"))
        close = self.text("commands", "close.md")
        self.assertLess(close.index("every item in `BACKLOG.md`"), close.index("run the `intent-evaluator` agent"))
        for needed in ("committed with the work", "only if a file other than `ROADMAP.md` changed",
                       "only deletes the working folder"):
            self.assertIn(needed, close, needed)
        for doc in ("README.md", "docs/guide.md", "docs/reference.md"):
            self.assertIn("before the evaluator", self.text(doc), doc)
        self.assertIn("a verify command that reads `ROADMAP.md` isn't rerun", self.text("docs", "limitations.md"))
        for code in (("intent-mode", "intent.py"), ("hooks", "hooks.json")):
            self.assertNotIn("gh pr", self.text(*code), code)


if __name__ == "__main__":
    unittest.main()
