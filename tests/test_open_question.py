"""A question in needs-human stays until the human has answered it: a session's change never deletes it before (B1), an
answer typed or given through AskUserQuestion lets that session's next change clear its own question only (B2), a
session that goes on working with its question open is held again (B3), a session let go with a question still there
tells the human (B4), and the docs say all that (B5).
Run: python3 -m unittest -v tests.test_open_question"""
import json, unittest

from tests.test_intent import ROOT, Repo
from tests.test_stop_waits import hook_here

A, B, C = ({"session_id": f"session-{name}"} for name in "ABC")
NOBODY = {}   # an older Claude Code: no session id
QUESTION = "A: which license?\n"
MANY = {"INTENT_MAX_BLOCKS": "99"}
ANSWERED = {"questions": [{"question": "Which license?"}], "answers": {"Which license?": "MIT"}}
TYPED = {"questions": [{"question": "Which license?"}], "answers": {}, "response": "The one we use elsewhere."}
TIMED_OUT = dict(ANSWERED, afkTimeoutMs=60000)   # Claude Code sets it only when the dialog closed by itself
NOT_ANSWERS = {
    "timed out": TIMED_OUT,
    "timed out on a typed response": dict(TYPED, afkTimeoutMs=60000),
    "skipped": {"questions": [], "answers": {}},
    "blank": {"questions": [], "answers": {"Which license?": " "}, "response": " "},
    "refused": "User rejected tool use",
    "no result": None,
    "unknown format": {"answers": ["MIT"], "response": 3},
}
AUTOMATED = ("<task-notification>\n<task-id>a1</task-id>\n</task-notification>",
             "<side-sessions-event>x</side-sessions-event>", "<ci-monitor-event>x</ci-monitor-event>",
             '<agent-message from="a1b2">\n[Subagent hand-back] VERDICT: ACCEPT\n</agent-message>')   # a subagent's report


class Task(Repo):
    """An approved task, not finished unless `verify` passes, that the given sessions work on."""
    hook = hook_here

    def __init__(self, *sessions, verify="false"):
        super().__init__()
        self.write_intent(verify=verify)
        self.approve()
        self.n = 0
        for session in sessions or (A,):
            self.change(session)

    @property
    def question(self):
        f = self.work / "needs-human"
        return f.read_text() if f.exists() else None

    def ask(self, session, text=QUESTION):
        """The session adds its question with the edit tool, both hooks included."""
        edit = dict(self.edit(".claude/work/main/needs-human", "Edit"), **session)
        self.hook("pre-tool", edit)
        self.by_hand(text)
        self.hook("post-tool", edit)

    def by_hand(self, text):
        with (self.work / "needs-human").open("a") as f:
            f.write(text)

    def change(self, session):
        self.n += 1
        (self.path / "calc.py").write_text(f"x = {self.n}\n")
        self.hook("post-tool", dict(self.edit("calc.py"), **session))

    def shell_change(self, session):
        bash = dict({"tool_name": "Bash", "tool_input": {"command": "make"}}, **session)
        self.hook("post-tool", bash)   # remembers the tree
        self.n += 1
        (self.path / "made.py").write_text(f"y = {self.n}\n")
        self.hook("post-tool", bash)

    def say(self, session, text="MIT"):
        self.hook("prompt", dict({"prompt": text}, **session))

    def dialog(self, session, response):
        self.hook("post-tool", dict({"tool_name": "AskUserQuestion", "tool_input": {}, "tool_response": response},
                                    **session))

    def held(self, session, env=MANY):
        """True when Stop holds the session for its failing criterion, False when it lets it go without a crash."""
        res = self.hook("stop", dict(session), env=env)
        if res.returncode == 2 and "C1" in res.stderr:
            return True
        assert (res.returncode, res.stderr) == (0, ""), (res.returncode, res.stderr)
        return False


class StaysUntilAnswered(unittest.TestCase):
    """B1."""

    def test_no_change_deletes_an_unanswered_question(self):
        for session in (A, NOBODY):
            for change in (Task.change, Task.shell_change):
                with self.subTest(session=session, change=change.__name__):
                    t = Task(session)
                    t.ask(session)
                    for _ in range(3):
                        change(t, session)
                    self.assertEqual(t.question, QUESTION)

    def test_an_answer_to_an_earlier_question_does_not_count(self):
        t = Task()
        t.say(A, "Add a license")   # before the question
        t.ask(A)
        t.change(A)
        self.assertEqual(t.question, QUESTION)
        t.say(A)
        t.ask(A, "A: and which year?\n")   # asked again after the answer, before acting on it
        t.change(A)
        self.assertEqual(t.question, QUESTION + "A: and which year?\n")
        t.say(A)
        t.change(A)
        self.assertIsNone(t.question)

    def test_a_question_written_by_hand_waits_for_a_message_too(self):
        t = Task(A, B)
        t.by_hand("Wait for me.\n")
        t.change(A)
        t.change(B)
        self.assertEqual(t.question, "Wait for me.\n")
        t.say(B)
        t.by_hand("One more thing.\n")   # added after the message: nobody has answered this one
        t.change(B)
        self.assertEqual(t.question, "Wait for me.\nOne more thing.\n")
        t.say(B)
        t.change(B)
        self.assertIsNone(t.question)

    def test_an_unreadable_record_is_no_answer(self):
        for record in (None, "not json", "{}", '{"askers": 3}'):
            with self.subTest(record=record):
                t = Task()
                t.ask(A)
                t.say(A)
                (t.work / ".asked").unlink()
                if record is not None:
                    (t.work / ".asked").write_text(record)
                t.change(A)
                self.assertEqual(t.question, QUESTION)
                self.assertTrue(t.held(A))   # and it gives no free pass
                t.say(A)
                t.change(A)
                self.assertIsNone(t.question)

    def test_a_record_from_an_older_version_is_no_answer(self):
        t = Task()
        t.ask(A)
        record = json.loads((t.work / ".asked").read_text())
        (t.work / ".asked").write_text(json.dumps({k: record[k] for k in ("askers", "hash")}))
        self.assertFalse(t.held(A))
        t.change(A)
        self.assertEqual(t.question, QUESTION)
        self.assertTrue(t.held(A))

    def test_the_kits_own_hand_back_stays_too(self):
        t = Task()
        one = {"INTENT_MAX_BLOCKS": "1"}
        self.assertEqual([t.held(A, one), t.held(A, one)], [True, False])
        t.change(A)
        self.assertIn("Stopped after", t.question)
        self.assertTrue(t.held(A))


class AnsweredThenCleared(unittest.TestCase):
    """B2."""

    def test_an_answer_lets_the_next_change_clear_it(self):
        answers = {"message": lambda t, s: t.say(s), "option": lambda t, s: t.dialog(s, ANSWERED),
                   "typed in the dialog": lambda t, s: t.dialog(s, TYPED)}
        for name, answer in answers.items():
            for session in (A, NOBODY):
                with self.subTest(answer=name, session=session):
                    t = Task(session)
                    t.ask(session)
                    answer(t, session)
                    self.assertEqual(t.question, QUESTION)   # the answer alone clears nothing...
                    self.assertFalse(t.held(session))        # ...and the talk about it isn't blocked
                    t.change(session)
                    self.assertIsNone(t.question)
                    self.assertTrue(t.held(session))

    def test_what_is_not_an_answer(self):
        cases = {name: (lambda t, r=r: t.dialog(A, r)) for name, r in NOT_ANSWERS.items()}
        cases.update({p: (lambda t, p=p: t.say(A, p)) for p in AUTOMATED})
        for name, event in cases.items():
            with self.subTest(name):
                t = Task()
                t.ask(A)
                event(t)
                t.change(A)
                self.assertEqual(t.question, QUESTION)
                self.assertTrue(t.held(A))

    def test_a_dialog_is_not_a_change(self):
        t = Task(A)
        t.dialog(B, ANSWERED)
        self.assertFalse(t.held(B))   # B has changed nothing: it isn't held to the task

    def test_a_dialog_answers_only_the_session_that_opened_it(self):
        t = Task(A, B)
        t.ask(A)
        t.dialog(B, ANSWERED)
        t.change(B)
        t.change(A)
        self.assertEqual(t.question, QUESTION)
        t.dialog(A, ANSWERED)
        t.change(A)
        self.assertIsNone(t.question)

    def test_a_session_without_an_id_answers_for_all(self):
        t = Task(A, NOBODY)   # it can't be told apart from the session that asked
        t.ask(A)
        t.change(NOBODY)
        self.assertEqual(t.question, QUESTION)
        t.say(NOBODY)
        t.change(NOBODY)
        self.assertIsNone(t.question)

    def test_each_session_settles_only_its_own_question(self):
        t = Task(A, B)
        t.ask(A)
        t.ask(B, "B: which name?\n")
        t.say(A)
        t.change(B)                       # the human answered A, not B
        self.assertEqual(t.question, QUESTION + "B: which name?\n")
        t.change(A)                       # A's question is settled: B's keeps the file
        self.assertEqual(t.question, QUESTION + "B: which name?\n")
        self.assertTrue(t.held(A))
        t.say(A)
        t.change(A)                       # nothing A hears answers B's
        self.assertIsNotNone(t.question)
        t.say(B)
        t.change(B)
        self.assertIsNone(t.question)

    def test_an_answer_survives_what_another_session_does(self):
        steps = {"its answer": lambda t: t.say(B), "its change without an answer": lambda t: t.change(B)}
        for name, step in steps.items():
            with self.subTest(name):
                t = Task(A, B)
                t.ask(A)
                t.ask(B, "B: which name?\n")
                t.say(A)
                step(t)
                t.change(A)   # settled by the answer A already had
                self.assertIsNotNone(t.question)
                t.say(B)
                t.change(B)
                self.assertIsNone(t.question)

    def test_an_answer_survives_another_sessions_question(self):
        t = Task(A, B)
        t.ask(A)
        t.say(A)
        t.ask(B, "B: which name?\n")
        t.change(A)
        t.say(B)
        t.change(B)
        self.assertIsNone(t.question)

    def test_a_note_by_hand_settled_elsewhere_keeps_the_sessions_question(self):
        t = Task(A, B)
        t.ask(A)
        t.by_hand("Wait for me.\n")
        t.say(B)
        t.change(B)
        self.assertEqual(t.question, QUESTION + "Wait for me.\n")
        self.assertFalse(t.held(A))
        t.say(A)
        t.change(A)
        self.assertIsNone(t.question)

    def test_an_answer_survives_a_note_by_hand(self):
        t = Task(A, B)
        t.ask(A)
        t.say(A)
        t.by_hand("Wait for me.\n")
        t.change(A)                       # settles A's question, not the new note
        self.assertIsNotNone(t.question)
        t.say(B)
        t.change(B)
        self.assertIsNone(t.question)

    def test_a_question_the_human_removes_leaves_nothing_behind(self):
        for text in (None, ""):
            with self.subTest(text=text):
                t = Task()
                t.ask(A)
                t.say(A)
                if text is None:
                    (t.work / "needs-human").unlink()
                else:
                    (t.work / "needs-human").write_text(text)
                self.assertTrue(t.held(A))
                t.ask(A, "A: another one?\n")   # the answer to the removed question doesn't settle this one
                t.change(A)
                self.assertEqual(t.question, "A: another one?\n")

    def test_the_answer_reaches_the_hook(self):
        for f in ("hooks/hooks.json", ".claude/settings.json"):
            entries = json.loads((ROOT / f).read_text())["hooks"]["PostToolUse"]
            commands = [h["command"] for e in entries if "AskUserQuestion" in e["matcher"].split("|") for h in e["hooks"]]
            self.assertEqual(len(commands), 1, f)
            self.assertRegex(commands[0], r'intent-mode/intent\.py" post-tool$')


class NoFreePass(unittest.TestCase):
    """B3."""

    def test_a_session_that_goes_on_is_held_until_it_asks_again(self):
        for session in (A, NOBODY):
            for change in (Task.change, Task.shell_change):
                with self.subTest(session=session, change=change.__name__):
                    t = Task(session)
                    t.ask(session)
                    self.assertFalse(t.held(session))
                    change(t, session)
                    self.assertEqual([t.held(session) for _ in range(3)], [True] * 3)
                    t.say(session, AUTOMATED[0])
                    self.assertTrue(t.held(session))
                    t.ask(session, "A: still stuck, which license?\n")
                    self.assertFalse(t.held(session))
                    change(t, session)
                    self.assertTrue(t.held(session))

    def test_its_restarts_are_counted_and_capped(self):
        t = Task()
        t.ask(A)
        t.change(A)
        two = {"INTENT_MAX_BLOCKS": "2"}
        self.assertEqual([t.held(A, two) for _ in range(3)], [True, True, False])
        self.assertTrue(t.question.startswith(QUESTION + "Stopped after 2 restarts"))
        self.assertFalse(t.held(A, two))   # handed back: it waits for the human

    def test_only_the_human_resets_the_restart_count(self):
        t = Task()
        for prompt in AUTOMATED:
            t.held(A)
            before = [f.read_text() for f in (t.work / ".sessions").iterdir()]
            t.say(A, prompt)
            self.assertEqual([f.read_text() for f in (t.work / ".sessions").iterdir()], before, prompt)
        t.say(A, "What does <agent-message> mean?")   # a message that only mentions the mark is the human's
        self.assertEqual([f.read_text() for f in (t.work / ".sessions").iterdir()], ["{}"])

    def test_a_late_answer_does_not_let_it_stop(self):
        t = Task()
        t.ask(A)
        t.change(A)
        t.say(A)
        self.assertTrue(t.held(A))
        t.change(A)
        self.assertIsNone(t.question)
        self.assertTrue(t.held(A))

    def test_the_other_sessions_that_asked_are_still_handed_back(self):
        t = Task(A, B, C)
        t.ask(A)
        t.ask(B, "B: which name?\n")
        t.change(A)
        self.assertEqual([t.held(s) for s in (A, B, C)], [True, False, True])
        t.ask(C, "C: which port?\n")   # another question gives A nothing
        self.assertEqual([t.held(s) for s in (A, B, C)], [True, False, False])

    def test_every_session_that_goes_on_stays_held(self):
        t = Task(A, B)
        t.ask(A)
        t.ask(B, "B: which name?\n")
        t.change(A)
        t.change(B)
        self.assertEqual([t.held(s) for s in (A, B)], [True, True])

    def test_a_note_by_hand_stays_the_humans_without_the_pre_write_record(self):
        t = Task(A, B, C)
        t.ask(A)
        t.by_hand("Wait for me.\n")
        t.hook("post-tool", dict(t.edit(".claude/work/main/needs-human", "Edit"), **B))   # its pre-tool hook was lost
        self.assertFalse(t.held(C))   # the note by hand still hands back every session

    def test_a_question_by_hand_frees_only_those_that_wait(self):
        t = Task(A, B)
        t.by_hand("Wait for me.\n")
        t.change(A)
        self.assertEqual([t.held(s) for s in (A, B)], [True, False])
        t.by_hand("Really, wait.\n")   # a new one: every session may stop again
        self.assertEqual([t.held(s) for s in (A, B)], [False, False])


class ToldWhenLetGo(unittest.TestCase):
    """B4."""

    def notice(self, t, session=A):
        res = t.hook("stop", dict(session), env=MANY)
        self.assertEqual((res.returncode, res.stderr), (0, ""))
        return json.loads(res.stdout) if res.stdout else None

    def finished(self, done=False):
        t = Task(verify="true")
        t.ask(A)
        t.change(A)
        if done:
            t.write_intent(verify="true", status="done")
            t.hook("post-tool", dict(t.edit(".claude/work/main/criteria.json"), **A))
        t.eval_pass()
        return t

    def test_the_human_is_told_of_the_open_question(self):
        for done in (False, True):
            with self.subTest(done=done):
                t = self.finished(done)
                out = self.notice(t)
                self.assertEqual(set(out), {"systemMessage"})   # one line for the human, nothing for Claude
                self.assertIn(".claude/work/main/needs-human", out["systemMessage"])
                self.assertNotIn("\n", out["systemMessage"])
                self.assertIn("task done" if done else "check green", (t.work / ".hooks.log").read_text())
                self.assertEqual(t.question, QUESTION)

    def test_nothing_is_said_without_a_question(self):
        for done in (False, True):
            for text in (None, "", " \n"):
                with self.subTest(done=done, text=text):
                    t = self.finished(done)
                    (t.work / "needs-human").unlink()
                    if text is not None:
                        (t.work / "needs-human").write_text(text)
                    self.assertIsNone(self.notice(t))


class Documented(unittest.TestCase):
    """B5."""

    def test_the_docs_say_when_a_question_is_cleared(self):
        said = {   # in each doc's line on the subject: when it is cleared, what an answer is, what going on means
            ("limitations", "- **`needs-human` is one file"): (
                "a session's change clears only its own, never until you have answered since it was last written",
                "An answer is a message you type in that session, or your reply to a question dialog (AskUserQuestion).",
                "What Claude Code sends by itself doesn't (a background task's end, a subagent's report)",
                "A dialog you refuse or skip, or that closes by itself while you are away, doesn't count.",
                "A session that goes on changing things without your answer is held again: its question stays in the file",
                "Stop then tells you in one line"),
            ("guide", "- **Handing back to you.**"): (
                "it stays until you have answered, with a message in that session or in its question dialog "
                "(AskUserQuestion), and is cleared when the session acts on your answer (its next change",
                "A session that goes on working without your answer is held again, with its question still in the file",
                "a one-line notice tells you the question is still open"),
            ("reference", "| `PostToolUse`"): (
                "clears a session's question in `needs-human` at its next change once you have answered it (a message "
                "in that session, or that dialog)", "your answer to a question dialog (AskUserQuestion)"),
            ("reference", "| `.integrity.json`"): (
                "which of them you have answered, and which went on working without an answer, so are held again",),
        }
        for (name, start), phrases in said.items():
            line, = [l for l in (ROOT / "docs" / f"{name}.md").read_text().splitlines() if l.startswith(start)]
            for words in phrases:
                self.assertIn(words, line, name)


if __name__ == "__main__":
    unittest.main()
