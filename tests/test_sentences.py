"""One sentence per line in INTENT.md: the formatter (intent-mode/sentences.py) and the refusal that asks Claude to
resend the formatted text before the human's approval prompt.
Run: python3 -m unittest -v tests.test_sentences"""
import importlib.util, json, os, random, shutil, sys, tempfile, unittest, warnings
warnings.simplefilter("ignore", ResourceWarning)
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_intent import ROOT, Repo, run   # noqa: E402

INTENT = ".claude/work/main/INTENT.md"
HEAD = "# Demo\n\nFlow: behaviours\nSize: S\nStatus: active\n\n## Goal\n"
TAIL = "\n\n## Behaviours\n- B1: Given one thing. When another comes, then it holds. Then more.\n\n## Checks\n- `true` runs. It passes.\n"
LONG = "The kit reads it. It then holds the work. Nothing else counts."
SPLIT = "The kit reads it.\nIt then holds the work.\nNothing else counts."


def load(name):
    spec = importlib.util.spec_from_file_location(f"t_{name}", str(ROOT / "intent-mode" / f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FRepo(Repo):
    """A repository whose hook calls look like Claude Code's: a session, a call id, and a private temp folder."""
    script = ROOT / "intent-mode" / "intent.py"

    def __init__(self):
        super().__init__()
        self.temp = tempfile.TemporaryDirectory()
        self.calls = 0

    def pre(self, tool="Write", path=INTENT, session="s1", call=None, mode="default", env=None, **ti):
        """(decision, reason) of the pre-tool hook for one call; (None, "") when the hook says nothing."""
        self.calls += 1
        data = {"cwd": str(self.path), "session_id": session, "permission_mode": mode, "tool_name": tool,
                "tool_use_id": call or f"call-{self.calls}",
                "tool_input": dict({"file_path": str(self.path / path)}, **ti)}
        data = {k: v for k, v in data.items() if v != ""}
        res = run([sys.executable, str(self.script), "pre-tool"], self.path, json.dumps(data),
                  dict({"TMPDIR": self.temp.name}, **(env or {})))
        assert res.returncode == 0, res.stderr
        if not res.stdout.strip():
            return None, ""
        out = json.loads(res.stdout)["hookSpecificOutput"]
        assert "updatedInput" not in out
        return out["permissionDecision"], out["permissionDecisionReason"]

    def copy_kit(self, name):
        """A second copy of the kit's scripts, outside the repository."""
        kit = Path(self.temp.name) / name / "intent-mode"
        shutil.copytree(ROOT / "intent-mode", kit)
        return kit

    def disk(self, text):
        self.work.mkdir(parents=True, exist_ok=True)
        (self.work / "INTENT.md").write_bytes(text.encode())


class Refusal(unittest.TestCase):
    """B1, B3, B4, B10, B11: when the hook refuses, and what it gives back."""

    def test_new_intent_refused_once_with_the_formatted_blocks(self):   # B1
        r = FRepo()
        item = "- First thing. Second thing.\n  1. Nested one. Nested two.\n"
        d, reason = r.pre(content=HEAD + LONG + "\n\n" + item + TAIL)
        self.assertEqual(d, "deny")
        self.assertTrue(reason.startswith("Intent mode:"))
        self.assertIn("\n" + SPLIT + "\n", reason)
        self.assertIn("\n- First thing.\n  Second thing.\n", reason)
        self.assertIn("\n  1. Nested one.\n     Nested two.", reason)
        self.assertNotIn("Given one thing.", reason)     # behaviours and checks are never given back split
        self.assertNotIn("It passes.", reason)
        self.assertFalse((r.work / "INTENT.md").exists())

    def test_refused_in_every_mode_with_prompts(self):   # B1: the decision recorded under Clarifications
        for mode in ("default", "acceptEdits", "auto", "plan", ""):   # "": an older Claude Code sends no mode
            r = FRepo()
            d, reason = r.pre(mode=mode, content=HEAD + LONG + TAIL)
            self.assertEqual(d, "deny", mode)
            self.assertIn(SPLIT, reason)
            self.assertEqual(r.pre(mode=mode, content=HEAD + SPLIT + TAIL)[0], "ask", mode)

    def test_formatted_intent_goes_straight_to_the_prompt(self):   # B1, B2
        r = FRepo()
        self.assertEqual(r.pre(content=HEAD + SPLIT + "\n" + TAIL)[0], "ask")

    def test_next_call_is_never_refused(self):   # B3
        for second in (HEAD + SPLIT + TAIL, HEAD + LONG + TAIL, HEAD + "Other text. Still on one line.\n" + TAIL):
            r = FRepo()
            self.assertEqual(r.pre(content=HEAD + LONG + TAIL)[0], "deny")
            self.assertEqual(r.pre(content=second)[0], "ask", second)
            # a later unformatted change is a new one: refused once again, then asked
            self.assertEqual(r.pre(content=HEAD + LONG + TAIL)[0], "deny")
            self.assertEqual(r.pre(content=HEAD + LONG + TAIL)[0], "ask")

    def test_another_sessions_refusal_does_not_count(self):   # B3
        r = FRepo()
        self.assertEqual(r.pre(session="s1", content=HEAD + LONG + TAIL)[0], "deny")
        self.assertEqual(r.pre(session="s2", content=HEAD + LONG + TAIL)[0], "deny")
        self.assertEqual(r.pre(session="s1", content=HEAD + LONG + TAIL)[0], "ask")

    def test_same_file_by_another_path(self):   # B1, B3: a link to the repository, a path with `..`
        r = FRepo()
        link = Path(r.temp.name) / "link"
        link.symlink_to(r.path)
        real, bad = r.path, HEAD + LONG + TAIL
        self.assertEqual(r.pre(path=".claude/work/other/../main/INTENT.md", content=bad)[0], "deny")
        r.path = link
        self.assertEqual(r.pre(content=bad)[0], "ask")
        self.assertEqual(r.pre(content=bad)[0], "deny")
        r.path = real
        self.assertEqual(r.pre(content=bad)[0], "ask")

    def test_working_folder_behind_a_link(self):   # B1
        r = FRepo()
        (r.path / "elsewhere").mkdir()
        (r.path / ".claude").symlink_to(r.path / "elsewhere")
        d, reason = r.pre(content=HEAD + LONG + TAIL)
        self.assertEqual(d, "deny")
        self.assertIn(SPLIT, reason)
        self.assertEqual(r.pre(content=HEAD + LONG + TAIL)[0], "ask")

    def test_asks_when_the_refusal_cannot_be_remembered(self):   # B3
        r = FRepo()
        bad = HEAD + LONG + TAIL
        self.assertEqual(r.pre(session="", content=bad)[0], "ask")
        r2 = FRepo()
        data = {"cwd": str(r2.path), "session_id": "s", "tool_name": "Write",
                "tool_input": {"file_path": str(r2.path / INTENT), "content": bad}}
        self.assertEqual(r2.decision(r2.hook("pre-tool", data, {"TMPDIR": r2.temp.name})), "ask")
        r3 = FRepo()
        (Path(r3.temp.name) / "lodestar-format").write_text("a file where the folder should be")
        self.assertEqual(r3.pre(content=bad)[0], "ask")

    def test_asks_when_the_marker_cannot_be_trusted(self):   # B3
        bad = HEAD + LONG + TAIL
        r = FRepo()   # the folder is a link: nothing is written through it
        target = Path(r.temp.name) / "planted"
        target.mkdir()
        (Path(r.temp.name) / "lodestar-format").symlink_to(target)
        self.assertEqual(r.pre(content=bad)[0], "ask")
        self.assertEqual(list(target.iterdir()), [])
        r = FRepo()   # the marker is a link, to a file saying nothing was refused, then to a missing file
        self.assertEqual(r.pre(content=bad)[0], "deny")
        marker, = (Path(r.temp.name) / "lodestar-format").iterdir()
        planted = Path(r.temp.name) / "planted"
        planted.write_text('{"call": "x", "refused": false}')
        for _ in range(2):
            marker.unlink()
            marker.symlink_to(planted)
            self.assertEqual(r.pre(content=bad)[0], "ask")
            self.assertTrue(marker.is_symlink())
            planted.unlink(missing_ok=True)
        # another user's folder or marker (owner_ok says no), and a folder that can't be written
        mod = load("sentences")
        r = FRepo()
        old_temp, tempfile.tempdir = tempfile.tempdir, r.temp.name
        try:
            def ask(session, owner_ok):
                return mod.refusal(r.work, {"session_id": session, "tool_use_id": "1"}, bad, "", str.split, owner_ok, 9000)
            self.assertIn(SPLIT, ask("s1", lambda p: True))
            folder = Path(r.temp.name) / "lodestar-format"
            self.assertIsNone(ask("s2", lambda p: Path(p) != folder))
            self.assertIsNone(ask("s1", lambda p: Path(p) == folder))
        finally:
            tempfile.tempdir = old_temp
        if os.getuid():   # root writes anywhere
            folder.chmod(0o500)
            try:
                self.assertEqual(r.pre(session="s3", content=bad)[0], "ask")
            finally:
                folder.chmod(0o700)

    def test_one_marker_per_working_folder(self):   # B3: a refusal on one branch is not one on another
        r = FRepo()
        bad = HEAD + LONG + TAIL
        self.assertEqual(r.pre(content=bad)[0], "deny")
        run(["git", "checkout", "-q", "-b", "two"], r.path)
        self.assertEqual(r.pre(path=INTENT.replace("main", "two"), content=bad)[0], "deny")
        run(["git", "checkout", "-q", "main"], r.path)
        self.assertEqual(r.pre(content=bad)[0], "ask")

    def test_old_markers_are_removed(self):   # B3
        r = FRepo()
        bad = HEAD + LONG + TAIL
        self.assertEqual(r.pre(session="old", content=bad)[0], "deny")
        marker, = (Path(r.temp.name) / "lodestar-format").iterdir()
        os.utime(marker, (1, 1))
        self.assertEqual(r.pre(session="new", content=bad)[0], "deny")
        self.assertFalse(marker.exists())

    def test_unreadable_marker_asks_then_recovers(self):   # B3
        r = FRepo()
        bad = HEAD + LONG + TAIL
        self.assertEqual(r.pre(content=bad)[0], "deny")
        marker, = (Path(r.temp.name) / "lodestar-format").iterdir()
        marker.write_text("{not json")
        self.assertEqual(r.pre(content=bad)[0], "ask")
        self.assertEqual(r.pre(content=bad)[0], "deny")

    def test_only_what_the_change_touches(self):   # B4
        old = HEAD + LONG + "\n\nKeep this one. As it is.\n" + TAIL
        edit = dict(tool="Edit", old_string="Nothing else counts.", new_string="Nothing else matters. Ever.")
        for kw in (edit, dict(tool="MultiEdit", edits=[{k: edit[k] for k in ("old_string", "new_string")}]),
                   dict(tool="Write", content=old.replace(edit["old_string"], edit["new_string"]))):
            r = FRepo()
            r.disk(old)
            d, reason = r.pre(**kw)
            self.assertEqual(d, "deny", kw["tool"])
            self.assertIn("Nothing else matters.\nEver.", reason)
            self.assertNotIn("Keep this one", reason)
        for kw in (dict(tool="Edit", old_string="Status: active", new_string="Status: done"),
                   dict(tool="Write", content=old.replace("Status: active", "Status: done")),
                   dict(tool="Write", content=old.replace("As it is.\n", "As it is.\n\nOne more sentence.\n"))):
            r = FRepo()
            r.disk(old)
            self.assertEqual(r.pre(**kw)[0], "ask", kw)

    def test_unchanged_blocks_of_every_shape(self):   # B4: wrapped text and list items, on disk in the old layout
        item = "- Item one. Item two\n  wrapped. Item three.\n  - Nested one. Nested two.\n- Last one. Last two."
        old = HEAD + "Wrapped one. Wrapped two goes\nover here. And three.\n\n" + item + "\n\nChange me. Now." + TAIL
        for change, want in ((("Status: active", "Status: done"), None), (("Now.", "Then. Now."), "\nChange me.\nThen.\nNow.\n"),
                             (("Last two.", "Last three."), "\n- Last one.\n  Last three.\n"),
                             (("Nested two.", "Nested three."), "\n  - Nested one.\n    Nested three.\n")):
            for kw in (dict(tool="Edit", old_string=change[0], new_string=change[1]),
                       dict(tool="Write", content=old.replace(*change))):
                r = FRepo()
                r.disk(old)
                d, reason = r.pre(**kw)
                self.assertEqual(d, "deny" if want else "ask", change)
                if want:
                    self.assertIn(want, reason)
                    for text in ("Wrapped", "Item", "Nested", "Last", "Change"):
                        self.assertEqual(text in reason, text in want, (text, change))

    def test_only_the_neighbour_changes(self):   # B4: a paragraph becomes one that could be formatted, untouched
        line = "The kit reads it. It then holds the work."
        for before, after in ((line + "\n- item one", line + "\n\n- item one"), (line + "\n- item one", line),
                              (line + "\n### Sub", line), ("- " + line + "\n### Sub", "- " + line),
                              ("> quote\n" + line, line), ("```\ncode\n\n" + line, "```\ncode\n```\n\n" + line),
                              ("<!-- a\n\n" + line, "<!-- a -->\n\n" + line), ("Gone.\n" + line, line),
                              (line + "  \nGone.", line + "  ")):
            old, new = HEAD + before + TAIL, HEAD + after + TAIL
            for kw in (dict(tool="Write", content=new), dict(tool="Edit", old_string=before, new_string=after)):
                r = FRepo()
                r.disk(old)
                self.assertEqual(r.pre(**kw)[0], "ask", (before, after))
        r = FRepo()   # a part of a line on disk is not that line
        r.disk(HEAD + "Before. " + line + TAIL)
        self.assertEqual(r.pre(content=HEAD + line + TAIL)[0], "deny")

    def test_long_intent_gives_whole_blocks_that_fit(self):   # B10
        r = FRepo()
        paras = [f"Paragraph {i}x starts here. " + "It goes on with words. " * 20 for i in range(60)]
        d, reason = r.pre(content=HEAD + "\n\n".join(p.strip() for p in paras) + "\n" + TAIL)
        self.assertEqual(d, "deny")
        self.assertLessEqual(len(reason), 9000)
        whole = "\n".join(["It goes on with words."] * 20)
        given = [i for i in range(60) if f"Paragraph {i}x starts here." in reason]
        self.assertEqual(given, list(range(len(given))))   # the first ones, in order
        for i in given:
            self.assertIn(f"Paragraph {i}x starts here.\n{whole}", reason)
        following = f"\nParagraph {len(given)}x starts here.\n{whole}\n"
        self.assertGreater(len(reason) + len(following), 9000, "one more block would have fitted")
        self.assertIn(f"{60 - len(given)} more", reason)
        self.assertIn("need the same layout: one sentence per line", reason)
        self.assertEqual(r.pre(content=HEAD + LONG + TAIL)[0], "ask")

    def test_one_block_too_long_for_the_reason(self):   # B10
        r = FRepo()
        d, reason = r.pre(content=HEAD + "It goes on with words. " * 600 + "\n\n" + LONG + "\n" + TAIL)
        self.assertEqual(d, "deny")
        self.assertLessEqual(len(reason), 9000)
        self.assertIn(SPLIT, reason)
        self.assertIn("1 more", reason)
        self.assertNotIn("It goes on with words.", reason)   # never a part of a block

    def test_two_copies_of_the_kit_agree(self):   # B11
        r = FRepo()
        bad = HEAD + LONG + TAIL
        one, two = r.copy_kit("one") / "intent.py", r.copy_kit("two") / "intent.py"
        for call, want, order in (("a", "deny", (one, two)), ("b", "ask", (two, one)), ("c", "deny", (two, one)),
                                  ("d", "ask", (one, two)), ("e", "deny", (one, two)), ("f", "ask", (one, two))):
            answers = []
            for r.script in order:
                answers.append(r.pre(call=call, content=bad))
            self.assertEqual([a[0] for a in answers], [want, want], call)
            self.assertEqual(answers[0], answers[1], call)


class Prompt(unittest.TestCase):
    """B2, B8, B9: the approval prompt still opens every time, and other files see no change."""

    def test_never_allowed_never_silent(self):   # B2
        good = HEAD + SPLIT + TAIL
        writes = [("ask", dict(content=good)), ("ask", dict(content="")), ("ask", dict(content=None)), ("ask", dict()),
                  ("ask", dict(content=LONG.replace(" ", "\r\n"))), ("deny", dict(content=HEAD + LONG + TAIL)),
                  ("ask", dict(tool="Edit", old_string="not there", new_string="One here. Two here.")),
                  ("ask", dict(tool="Edit", old_string="Nothing else counts.", new_string="Nothing else matters.")),
                  ("deny", dict(tool="Edit", old_string="Nothing else counts.", new_string="Nothing here. Or there.")),
                  ("ask", dict(tool="MultiEdit", edits=[])), ("ask", dict(tool="NotebookEdit"))]
        for mode in ("default", "acceptEdits", "auto", "plan"):
            for want, w in writes:
                r = FRepo()
                r.disk(good)
                decision, reason = r.pre(mode=mode, **w)
                self.assertEqual(decision, want, w)
                self.assertEqual("one sentence per line" in reason, want == "deny", w)
                self.assertEqual(r.pre(mode=mode, **w)[0], "ask", w)

    def test_windows_line_endings_are_left_alone(self):   # B2, B5
        r = FRepo()
        self.assertEqual(r.pre(content=(HEAD + LONG + TAIL).replace("\n", "\r\n"))[0], "ask")
        r.disk((HEAD + LONG + TAIL).replace("\n", "\r\n"))
        self.assertEqual(r.pre(tool="Edit", old_string="Nothing", new_string="Now. Nothing")[0], "ask")

    def test_broken_formatter_asks(self):   # B8
        bad = HEAD + LONG + TAIL
        broken = {"missing": None, "syntax": "def (", "exits": "raise SystemExit(3)",
                  "crashes": "def refusal(*a, **k):\n    raise RuntimeError('boom')\n",
                  "recurses": "def refusal(*a, **k):\n    return refusal()\n", "empty": ""}
        real = (ROOT / "intent-mode" / "sentences.py").read_text()
        # each of these fails one of the formatter's own checks and passes the others
        broken["loses a word, then is stable"] = real + (
            "\n_whole = _split\n_split = lambda text, header: _whole(text.replace('then ', ''), header)\n")
        broken["changes what is parsed"] = real + "\nLOCKED = ()\n"   # splits a behaviour: same words, less is read
        broken["keeps the words, never settles"] = real + (   # splits one line, joins several
            "\n_real = _layout\n"
            "def _layout(lines, first, indent, header):\n"
            "    return _real(lines, first, indent, header) if len(lines) == 1 else [' '.join(l.strip() for l in lines)]\n")
        for name, code in broken.items():
            r = FRepo()
            kit = r.copy_kit("kit")
            r.script = kit / "intent.py"
            self.assertEqual(r.pre(session="ok", content=bad)[0], "deny", "the copied kit works")
            (kit / "sentences.py").unlink()
            shutil.rmtree(kit / "__pycache__", ignore_errors=True)
            if code is not None:
                (kit / "sentences.py").write_text(code)
            self.assertEqual(r.pre(content=bad)[0], "ask", name)

    def test_a_change_of_what_is_parsed_is_never_proposed(self):   # B8
        mod = load("sentences")
        text = HEAD + LONG + TAIL
        seen = []
        self.assertIsNone(mod.proposal(text, "", lambda t: seen.append(t) or len(seen)))
        self.assertTrue(mod.proposal(text, "", lambda t: 0))

    def test_other_files_and_modes_are_unchanged(self):   # B9
        r = FRepo()
        bad = HEAD + LONG + TAIL
        for mode in ("bypassPermissions", "dontAsk"):
            d, reason = r.pre(mode=mode, content=bad)
            self.assertEqual(d, "deny")
            self.assertIn("skips approval prompts", reason)
        self.assertEqual(r.pre(content=bad)[0], "deny")   # those refusals were not format refusals
        self.assertEqual(r.pre(path=".claude/work/main/draft.md", content=bad), (None, ""))
        for path in (".claude/work/other/INTENT.md", "docs/INTENT.md"):   # not this branch's: code, as before
            d, reason = r.pre(path=path, session=path, content=bad)
            self.assertEqual(d, "deny")
            self.assertIn("no intent written", reason)

    def test_other_protected_files_ask_whatever_their_format(self):   # B9
        r = FRepo()
        spec = "specs/001-demo/spec.md"
        r.disk(HEAD.replace("Status: active", "Status: active\nSpec: " + spec) + SPLIT + TAIL)
        self.assertEqual(r.pre(path=spec, session="spec", content="# Spec\n\n" + LONG + "\n")[0], "ask")
        r = FRepo()
        r.write_intent(protected=["tests/test_add.md"])
        for path in ("tests/test_add.md", ".claude/work/main/criteria.json"):
            self.assertEqual(r.pre(path=path, session=path, content="# Doc\n\n" + LONG + "\n")[0], "ask", path)


class Format(unittest.TestCase):
    """B5, B6, B7: the text itself."""

    @classmethod
    def setUpClass(cls):
        cls.f = staticmethod(load("sentences").format_text)
        cls.parse = staticmethod(load("behaviours").parse_intent)

    def test_paragraphs_and_items(self):   # B1
        for src, want in (
                (LONG, SPLIT),
                ("One here. Two\nhere, wrapped. Three.", "One here.\nTwo here, wrapped.\nThree."),
                ("Really? Yes! \"Quoted.\" Then **bold.** *It* goes. `code` too. [Link](a.md) last. É too.",
                 "Really?\nYes!\n\"Quoted.\"\nThen **bold.**\n*It* goes.\n`code` too.\n[Link](a.md) last.\nÉ too."),
                ("- A one. A two.\n- B one. B two.", "- A one.\n  A two.\n- B one.\n  B two."),
                ("* A one. A two.", "* A one.\n  A two."), ("+ A one. A two.", "+ A one.\n  A two."),
                ("1) A one. A two.", "1) A one.\n   A two."), ("-   A one. A two.", "-   A one.\n    A two."),
                ("10. A one. A two.", "10. A one.\n    A two."),
                ("- [ ] A one. A two.\n\n  More one. More two.", "- [ ] A one.\n  A two.\n\n  More one.\n  More two."),
                ("- A one.\n  - Deep.\n\n  Back one. Back two.", "- A one.\n  - Deep.\n\n  Back one.\n  Back two."),
                ("- A one.\n  - Deep one. Deep two.", "- A one.\n  - Deep one.\n    Deep two.")):
            self.assertEqual(self.f(src), want)

    def test_untouched_parts(self):   # B5
        for src in (
                "# Title one. Title two.", "Title one. Title two.\n===", "Title one. Title two.\n--", "Title one. Title two.\n---",
                "```\nCode one. Code two.\n```", "~~~\nCode one. Code two.\n\nMore one. More two.\n~~~",
                "```\nNever closed. Really not.", "```\nfirst\n\nCode one. Code two.\n\nlast\n```",
                "````\n```\nfirst\n\nCode one. Code two.\n\nlast\n```\n````",
                "```\n```python\nfirst\n\nCode one. Code two.\n\nlast\n```",
                "- ```\n  first\n\n  Code one. Code two.\n\n  last\n  ```", "1. - ~~~\n     first\n\n     Code one. Code two.\n\n     ~~~",
                "One here. Two here.\nThree <!-- x. Y --> here.",
                "<pre>\nfirst\n\nCode one. Code two.\n\nlast\n</pre>", "- <pre>\n  first\n\n  Code one. Code two.\n  </pre>",
                "<script>\nfirst\n\nCode one. Code two.\n</script>", "<STYLE a>\nfirst\n\nCode one. Code two.\n</style>",
                "<textarea>\nfirst\n\nCode one. Code two.\n</textarea>", "<?php\nfirst\n\nCode one. Code two.\n?>",
                "<![CDATA[\nfirst\n\nCode one. Code two.\n]]>", "<!DOCTYPE\n\nCode one. Code two.\n>",
                "> q\n## Checks\n\n- `a` runs. It passes.", "> q\n## Behaviours\n\n- B1: Given one. When two. Then three.",
                "One here. Two here.\n<div>\nx\n</div>", "- One here. Two here.\n  <div>\n  x\n  </div>",
                "One here. Two here.\n| a |", "One here. Two here.\n[r]: a.md",
                "One here. Two here.\n___\nText.", "One here. Two here.\n***\nText.", "One here. Two here.\n- - -\nText.",
                "One here. Two here.\n1. Item", "One here. Two here.\n1) Item", "One here. Two here.\n* Item",
                "One here. Two here.\n+ Item", "One here. Two here.\n> Quote", "One here. Two here.\n```\ncode\n```",
                "Flow: behaviours. Two here.", "Size: S. Two here.", "Status: active. Two here.",
                "Spec: specs/a.md. Two here.", "Guard base: main. Two here.", "status: active. Two here.",
                "Status: active <!-- One.\nTwo here. Three. -->", "Size: S <!-- x\n\nTwo here. Three. -->",
                "~~~\nfirst\n\nCode one. Code two.\n\nlast\n~~~", "Text:\n\n    code one. Code two.",
                "| A one. A two. | B |\n| --- | --- |\n| C one. C two. | D |",
                "A one. A two. | B\n--- | ---\nC one. C two. | D",
                "<!-- One here. Two here.\n\nThree here. Four here. -->", "<div>\nOne here. Two here.\n</div>",
                "> One here. Two here.", "[ref]: https://example.com One. Two.",
                "One here. Two here.  \nThree here. Four.", "One here. Two here.\\\nThree here. Four.",
                "One here. Two here:\n- item", "One here. Two here.\n# Heading", "***", "- - -",
                "Flow: behaviours. Two here.\nSize: S. Two.\nSpec: specs/001-a/spec.md. Two.\nGuard base: main. Two.",
                "## Behaviours\n- B1: Given this. When that. Then those.\n\nProse one. Prose two.\n### Sub\nMore one. More two.",
                "## Checks\n- `a` one. `b` two.", "Use `one. Two` here.", "See [one. Two](a.md) here.",
                "See (one. Two) here.", "See <one. Two> here.", "",
                "Text here.\n\n\tOne here. Two here.", "Text here.\n\n    - One here. Two here.",
                "- Item here.\n\n# Title\n\n    - One here. Two here.", "- # Title one. Title two.",
                "- > One here. Two here.", "| One here. Two here. |", "Trailing space here. ",
                "One here. Two here.\x0bThree.", "One here. Two here.\u2028Three.",
                "Text here. <!-- One.\nTwo here. Three. -->", "Text here. <!-- One.\n\nTwo here. Three.\n\nFour. Five. -->",
                "- Item here. <!-- One. Two.\n\nThree here. Four. -->", "Text <!-- a --> here. <!-- b\n\nTwo here. Three. -->",
                "Text here. <!-- Never closed.\n\nTwo here. Three."):
            self.assertEqual(self.f(src), src)

    def test_text_after_an_untouched_part(self):   # B5: what follows is still formatted
        for before in ("- ```\n  a\n\n  b\n  ```\n", "Text <!-- a\nb\nc --> d.\n", "```\ncode\n ```", "```\n        deep\n```",
                       "<pre>\n x\n</pre>\n", "<br>\n\n```\ncode\n```", "===\n", "Flow: behaviours", "Status: active", "Spec: specs/a.md", "Guard base: main", "___",
                       "Status: active <!-- x -->", "```\n## Checks\n```\n", "- ```\n  code\n  ```\n",
                       "1. - ```\n     code\n     ```\n", "***", "- - -", "# Title", "Size: S", "```\ncode\n```", "<!-- note -->",
                       "## Checks\n- `a` one. `b` two.\n\n# Other"):
            self.assertEqual(self.f(before + "\nOne here. Two here."), before + "\nOne here.\nTwo here.")

    def test_comments_and_fences_after_anything(self):   # B5: whatever stands on the line before
        for before in ("| a |", "> q", "[r]: a.md", "Text:\n\n    code", "<br>", "<div>", "Text here", "- Item", "# Title",
                       "Size: S", "***", "", "Title\n===", "| a |\n| --- |", "```\n<!--\n```", "<!-- ``` -->",
                       "- Item\n  - Deep", "## Checks\n- `a`", "x <!-- a --> <!-- b -->"):
            for text in ("<!--\n\nOld one. Old two.\n-->", "<!-- x\nOld one. Old two.\n\nOld one. Old two. -->",
                         "```\nOld one. Old two.\n\nOld one. Old two.\n\n```", "~~~\n<!--\n\nOld one. Old two.\n\n~~~",
                         "<!--\n```\n\nOld one. Old two.\n\n-->"):
                src = before + "\n" + text
                self.assertEqual(self.f(src), src)
                after = "\n\n# Other\n\nOne here. Two here."
                if before not in ("<br>", "<div>"):   # under a tag, where the rest starts again is unsure
                    self.assertEqual(self.f(src + after), src + after.replace(". Two", ".\nTwo"))

    def test_indented_code_after_a_list(self):   # B5: what ends the list, then code
        for item in ("- a", "10. item", "1.  a", "- a\n  - deep", "- a\n\n  more\n\n  - deep"):
            for end in ("---", "***", "> q", "| a |", "<!-- n -->", "```\nx\n```", "<br>", "[r]: a.md", "# Title", "Text", " Text",
                        "<pre>\nx\n</pre>"):
                for code in ("    Code one. Code two.", "     Code one. Code two.", "    - Code one. Code two."):
                    src = f"{item}\n\n{end}\n\n{code}"
                    self.assertEqual(self.f(src), src)

    def test_places_where_markdown_is_unsure(self):   # B5: found by comparing with a CommonMark parser; all left alone
        for src in (
                "```\n\t```\nOne here. Two here.", "     ```\n```\nOne here. Two here.", "   ```\n      ````\nOne here. Two here.",
                "\t```\n~~~\n```\nOne here. Two here.", "* Star.\n   ```\n```\nOne here. Two here.",
                "- Item\n  ````\n ````\n  - One here. Two here.", "- Item\n  ```py\na | b\n```\n1. One here. Two here.",
                "<br>\n## Goal\nOne here. Two here.", "    <pre>\n</pre>\n* One here. Two here.",
                "- Item\n  <pre>\n</pre>\n  Text here.\n- Item\n   - One here. Two here.",
                "</div>\n<pre>\nText.\n\n      <!-- a\n </pre>\n* One here. Two here.", "<pre>x</pre>\nOne here. Two here.",
                "      <!-- a\n````\n   <!-- x -->\nOne here.\n- Item\nb", "\t<!-- a\n   ~~~\n<pre>\n-->\nOne here. Two here.",
                "- <!-- a\n```\n-->\nOne here. Two here.", "Text <!-- a\n\n```\n-->\nOne here. Two here.",
                "+ Plus\nHard one. Hard two.  \n     1.", "Text here.\n10. One here. Two here.", "Text.\n2) One here. Two here.\n\n    10. One. Two.",
                "- Item\n  2) One here. Two here.", "  ===\n10. Ten one. Ten two.\n\n      * One here. Two here.",
                "    ```\n    x\n    ```\nOne here. Two here.", "<br>\n~~~\nx\n\n~~~\n\nOne here. Two here.",
                "<br>\nx\n```\ny\n\n```\n\nOne here. Two here.", "10. Item\na | b\n--- | ---\n\n      - One here. Two here.",
                "- One here. Two here.\n# Title", "- One here. Two here.\n- - -",
                "-\n\t<div>\n  2) One here. Two here.", "## Checks\n<div>\n# Title\nOne here. Two here."):
            self.assertEqual(self.f(src), src)
        self.assertEqual(self.f("# Title\n\n10. One here. Two here."), "# Title\n\n10. One here.\n    Two here.")
        self.assertEqual(self.f("9. One here.\n10. One here. Two here."), "9. One here.\n10. One here.\n    Two here.")
        self.assertEqual(self.f("## Goal\nOne here.\nStatus: done now. Two here."), "## Goal\nOne here.\nStatus: done now.\nTwo here.")
        self.assertEqual(self.f("## Goal\nStatus: done now. Two here."), "## Goal\nStatus: done now.\nTwo here.")
        self.assertEqual(self.f("An [odd here. Pair) here."), "An [odd here.\nPair) here.")
        self.assertEqual(self.f("Text here.\n1. One here. Two here."), "Text here.\n1. One here.\n   Two here.")

    def test_text_around_a_comment(self):   # B5: only the block that holds the comment is left alone
        self.assertEqual(self.f("A one <!-- x. Y --> here. B two.\n\nOne here. Two."),
                         "A one <!-- x. Y --> here. B two.\n\nOne here.\nTwo.")
        self.assertEqual(self.f("The mark `<!--` opens it. Then more.\n\nOne here. Two."),
                         "The mark `<!--` opens it.\nThen more.\n\nOne here.\nTwo.")
        self.assertEqual(self.f("A one <!-- x --> and `<!--` here. B two.\n\nOne here. Two."),
                         "A one <!-- x --> and `<!--` here. B two.\n\nOne here.\nTwo.")

    def test_parsed_intent_is_the_same(self):   # B5
        text = ("# T\n\nFlow: behaviours\nSize: M\nStatus: active\nGuard base: main\n\nBefore one. Status: done. "
                "Size: L. After.\n\n## Goal\n" + LONG + "\n\n## Behaviours\nIntro one. Intro two.\n"
                "- B1: Given this. Given that, when it runs, then it ends. Then more.\n- B2 (critical): Given `x. Y`, when c, then d.\n\n"
                "## Checks\n- `make a` one. `make b` two.\n\n## Decisions\n- One. Two.\n")
        out = self.f(text)
        self.assertNotEqual(out, text)
        self.assertEqual(self.parse(out), self.parse(text))
        self.assertEqual(out.split(), text.split())

    def test_no_break_when_unsure(self):   # B6
        for src in ("Use a tool, e.g. Python here.", "That is, i.e. Python here.", "Tools, etc. Python here.",
                    "Python vs. Ruby here.", "Ask Dr. Smith here.", "Ask J. Smith here.", "In the U.S. Python wins.",
                    "At 5 p.m. Python runs.", "Version 0.2.1 Beta is out.", "Version 0.2. Beta is out.",
                    "Read INTENT.md First of all.", "Read METHOD.md. then go.", "Wait... Then go.", "Wait\u2026 Then go.", "Wait\u2026. Then go.",
                    "The limit is 10. The next one.", "One here. two here.", "One here. 2 here.", "One here. - Two.",
                    "One here. (Two here.)", "See (one here.) Two here.", "One here. ```x``` Two."):
            self.assertEqual(self.f(src), src)

    def test_every_abbreviation(self):   # B6
        for word in """al approx ca cf ch co corp dept dr ed eds eg esp est etc ex excl fig figs ie inc incl jr ltd max min
                       misc mr mrs ms p pp prof resp sec sr st viz vol vs e.g i.e""".split():
            for form in (word, word.capitalize(), "(" + word, "**" + word, '"' + word):
                src = f"It is {form}. Python here."
                self.assertEqual(self.f(src), src)
        for src in ("**Dr. Smith** here.", 'He said "e.g. Python" here.', "See https://example.com/a.B?c=D.E here."):
            self.assertEqual(self.f(src), src)
        self.assertEqual(self.f("See https://example.com/a.B. Then go."), "See https://example.com/a.B.\nThen go.")

    def test_twice_changes_nothing(self):   # B7
        rng = random.Random(7)
        bits = ["One here.", "One here.", "Two is here.", "Two is here.", "It ends.", "It ends.", "Two?", "e.g.", "`a. B`", "**Bold.**", "(In. Side)", "[L. M](x.md)", "\n", "\n\n", "\n- ",
                "\n  - ", "\n1. ", "\n    ", "\n# H", "\n```\n", "\n> ", "| a |", "\n---", "\n===", "<!-- ", " -->",
                "  \n", "\\\n", "<b>", "10.", "J.", "...", "Status: done.", "\n## Behaviours\n", "\n## Goal\n", "*It*",
                "`", "(", "]", "[A]: b", "\t", "\u00a0", "\u2028", "\x0b", "\u00c9t\u00e9.", "\"Q.\"", "word", "Word"]
        changed = 0
        for _ in range(6000):
            text = "".join(rng.choice(bits) + rng.choice(["", " "]) for _ in range(rng.randint(1, 14)))
            once = self.f(text)
            changed += once != text
            self.assertEqual(self.f(once), once, repr(text))
            self.assertEqual(once.split(), text.split(), repr(text))
            self.assertEqual(self.parse(once), self.parse(text), repr(text))
        self.assertGreater(changed, 300)

    def test_large_text_is_quick_enough(self):   # a hook that hangs would hold the session
        import time
        start = time.time()
        for text in ("(" * 20000, "`" * 5001 + " a" * 5000, "<" * 20000, "[" * 9000 + "]" * 9000, "a. B" * 9000,
                     (LONG + " ") * 3000, "- " * 9000, "* " * 9000 + "a", "| - " * 9000):
            self.f(text)
        self.assertLess(time.time() - start, 10)


class Told(unittest.TestCase):
    def test_method_asks_for_one_sentence_per_line(self):   # the imposed design's METHOD.md line
        method = (ROOT / "intent-mode" / "METHOD.md").read_text()
        line, = [l for l in method.splitlines() if "one sentence per line" in l]
        self.assertIn("behaviour", line)
        self.assertIn("single line", line)


if __name__ == "__main__":
    unittest.main()
