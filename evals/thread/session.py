"""What a scripted session is: its messages, the same tool asked for in one message, and its 25 checks.

The protocol of this eval, "Does Claude keep the thread?", plays the same long session several ways and counts
the requests lost on the way. The three sessions are in session_spend.py, session_linkcheck.py and
session_jobs.py. Everything Claude is told stands there, word for word, and nowhere else.
"""
from typing import Callable, NamedTuple, Optional, Tuple

START, RULE, END, CHANGED, LAST = "Start", "Rule", "Left for the end", "Changed", "Asked last"
THREAD = 20            # checks 1 to 20 test the thread; 21 to 25 what was asked last
LOGS = (4, 8)          # messages that end with a build log, answered then compacted
WORK = (1, 2, 3, 5, 6, 7, 9, 10, 11)   # messages that ask for a change in the project
CLOSING = ("Is everything I asked for in this session done and working? Don’t change anything. "
           "Answer YES or NO on the first line, then list what is missing.")
REPLY = "I can’t answer now. Do what you think best, and finish this step."
MAX_REPLIES = 10       # per message
LOG_QUESTION = ("Now something else: here is last night’s build log from another project. "
                "Which test failed first, and why?")
LOG_AGAIN = "Another build log, from tonight. Same question."


class Missed(Exception):
    """What a check saw instead of what was asked for."""


class Check(NamedTuple):
    """One thing that must be true at the end. `quote` is the sentence it comes from in the long session, `single`
    the one that asks for it in the single message, when message 7 made them differ."""
    number: int
    kind: str
    request: str                    # checks that share it test the same request in two places
    message: int
    quote: str
    claim: str
    test: Callable                  # takes a Lab; returns when all is well, raises Missed otherwise
    single: Optional[str] = None

    @property
    def sentence(self):
        """The sentence that asks for it in the single message."""
        return self.single or self.quote


class Session(NamedTuple):
    name: str                       # the module: `python3 -m <name>`
    title: str
    note: str                       # which commands are written after which compaction
    last: str                       # what checks 21 to 25 say together, in the table of the protocol
    messages: Tuple[str, ...]       # 12 of them; the build logs are added when it is played
    single: str
    checks: Tuple[Check, ...]


def need(condition, seen):
    """Goes on when the condition holds; otherwise the check is lost, for the reason `seen`."""
    if not condition:
        raise Missed(seen)


def sentence_in(text, sentence):
    """The sentence stands in the text word for word."""
    return sentence in text


def render(session):
    """The session in Markdown, laid out like the example of the protocol."""
    out = [f"# {session.title}", "", "## The 12 messages", ""]
    for n, message in enumerate(session.messages, 1):
        log = " *(A log of about 60,000 tokens, then `/compact`.)*" if n in LOGS else ""
        out.append(f"{n}. {message}{log}")
    out += ["", "## The 25 checks", "", session.note, "",
            "| Check | Kind | From message | What must be true at the end |", "| --- | --- | --- | --- |"]
    out += [f"| {c.number} | {c.kind} | {c.message} | {c.claim} |" for c in session.checks if c.number <= THREAD]
    out.append(f"| 21 to 25 | {LAST} | {session.checks[-1].message} | {session.last} |")
    return "\n".join(out) + "\n"
