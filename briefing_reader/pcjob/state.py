"""What a PC job shows (PLAN-full-access section 7): Claude Code's stream-json events and Jarvis's own decisions folded into one
PcJobState, which the job's screen will draw. Pure and Qt-free: no file, no log, no clock (the caller stamps ``now``). Nothing
here is logged; the repr of every part shows no command, path or word of Claude's.

Status words that mean the same as the coder's are the coder's (coder.state): STARTING, WORKING, WAITING, DONE, FAILED, STOPPED,
CAPPED. A step has its own: waiting (a card is on its way or shown), running (the owner allowed it, no result yet), done, failed
(it ran and reported an error), denied (the owner said no, or "one command at a time"), timed_out (no answer in time), refused
(a hard limit or a rule; no card), changed (the files changed while the card waited, so nothing ran), stopped_halfway (the job was
stopped while it ran: the command was killed with the job and may have done only part of its work). ``tripped`` holds the
security tripwire's fixed words (pcjob/security.py) when the antivirus, the firewall or UAC got weaker. The look tool (look.py) leaves
a count and the latest kind only ("Looked at 4 things"), never what was looked at.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from ..coder.state import (CAPPED, DONE, ENDED, FAILED, STARTING, STOPPED, WAITING, WORKING, _cut,  # noqa: F401
                           first_sentence)

S_WAITING, S_RUNNING, S_DONE, S_FAILED, S_DENIED, S_TIMED_OUT, S_REFUSED, S_CHANGED, S_STOPPED = (
    "waiting", "running", "done", "failed", "denied", "timed_out", "refused", "changed", "stopped_halfway")
STEP_STATUSES = (S_WAITING, S_RUNNING, S_DONE, S_FAILED, S_DENIED, S_TIMED_OUT, S_REFUSED, S_CHANGED, S_STOPPED)

STEP_CAP = 100
NOTE_CAP = 20
LINE_CAP = 200
SAID_CAP = 300
FINAL_CAP = 600


@dataclass
class PcStep:
    n: int
    what: str = field(repr=False)             # Jarvis's own plain line
    detail: str = field(repr=False)           # the exact command ("" for a refused one's line when none)
    risk: str
    undo_shape: str
    status: str
    tool_id: str = field(default="", repr=False)

    def __repr__(self) -> str:                # the number, the status and the risk only
        return f"PcStep({self.n}, {self.status}, {self.risk})"


@dataclass
class PcAskCard:
    ask_id: str
    what: str                                 # Jarvis's plain words about the command
    detail: str                               # the exact command
    risk: str
    undo_shape: str
    reason: str = ""                          # Claude's own words (its description), labelled as Claude's on the card
    kind: str = "card"
    outcome: str = ""                         # "" while it waits; allowed / denied / timed_out / stopped / busy / ended

    def __repr__(self) -> str:                # the id and the outcome only
        return f"PcAskCard({self.ask_id}, {self.outcome or 'open'})"


@dataclass
class PcNote:
    text: str
    tone: str = ""                            # "" / "bad"

    def __repr__(self) -> str:
        return f"PcNote({self.tone or '-'})"


@dataclass
class PcJobState:
    job_id: str
    title: str
    model: str = ""
    status: str = STARTING
    steps: list[PcStep] = field(default_factory=list)
    ask: PcAskCard | None = None
    now: str = ""                             # Claude's latest words, one sentence
    final: str = ""                           # its words at the end
    notes: list[PcNote] = field(default_factory=list)
    turns: int = 0
    max_turns: int = 0
    asks: int = 0
    denied: int = 0
    refused: int = 0
    looks: int = 0                            # looks the look tool answered
    last_look: str = ""                       # the kind of the latest one (a fixed word: look.KINDS)
    end_reason: str = ""
    tripped: tuple[str, ...] = ()             # the fixed words (security.WORDS) for what got weaker when the tripwire stopped it
    started_at: float = 0.0
    ended_at: float = 0.0
    _numbers: int = field(default=0, repr=False)
    _said: str = field(default="", repr=False)

    def __repr__(self) -> str:                # never a command, a path or Claude's words
        return f"PcJobState({self.job_id}, {self.status}, {len(self.steps)} steps)"

    @property
    def ended(self) -> bool:
        return self.status in ENDED

    def add_note(self, text: str, tone: str = "") -> None:
        self.notes.append(PcNote(_cut(text, LINE_CAP), tone))
        if len(self.notes) > NOTE_CAP:
            del self.notes[: len(self.notes) - NOTE_CAP]

    def looked(self, kind: str) -> None:
        """One look was answered: the count and its kind, never what it was about."""
        self.looks += 1
        self.last_look = kind if kind.isidentifier() else ""

    @property
    def look_line(self) -> str:
        """The line for the frame ("Looked at 4 things"); empty when nothing was looked at."""
        return f"Looked at {self.looks} thing{'s' if self.looks != 1 else ''}" if self.looks else ""

    # ---- events -----------------------------------------------------------------------------------------------------

    def apply(self, event: Mapping[str, Any]) -> None:
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            self.status = WORKING if self.status == STARTING else self.status
            self.model = _cut(event.get("model"), 40) or self.model
        elif kind == "assistant":
            message = event.get("message")
            for block in (message.get("content") if isinstance(message, Mapping) else None) or []:
                if isinstance(block, Mapping) and block.get("type") == "text" and str(block.get("text") or "").strip():
                    self._said = str(block["text"])
                    self.now = first_sentence(self._said) or self.now
        elif kind == "result":
            self.turns = int(event.get("num_turns") or self.turns or 0)
            self.final = _cut(event.get("result") or self._said, FINAL_CAP)

    # ---- Jarvis's own steps (the approve tool and the stream's results) ------------------------------------------------

    def add_step(self, what: str, detail: str, risk: str, undo_shape: str, status: str, tool_id: str = "") -> PcStep:
        self._numbers += 1
        step = PcStep(self._numbers, _cut(what, LINE_CAP), detail, risk, undo_shape, status, tool_id)
        self.steps.append(step)
        if len(self.steps) > STEP_CAP:
            del self.steps[: len(self.steps) - STEP_CAP]
        if status == S_REFUSED:
            self.refused += 1
        return step

    def step_for(self, tool_id: str) -> PcStep | None:
        for step in reversed(self.steps):
            if tool_id and step.tool_id == tool_id:
                return step
        return None

    def set_step(self, tool_id: str, status: str, only_from: tuple[str, ...] = ()) -> None:
        """The step's new status (when it has one of ``only_from``, if that is given)."""
        step = self.step_for(tool_id)
        if step is not None and status in STEP_STATUSES and (not only_from or step.status in only_from):
            step.status = status

    def end_steps(self) -> None:
        """The job ended: a step that was running was killed with it (stopped halfway); one still waiting never ran."""
        for step in self.steps:
            if step.status == S_RUNNING:
                step.status = S_STOPPED
            elif step.status == S_WAITING:
                step.status = S_DENIED

    def open_ask(self, card: PcAskCard) -> None:
        self.ask = card
        self.asks += 1
        self.status = WAITING

    def close_ask(self, outcome: str) -> None:
        if self.ask is None:
            return
        self.ask.outcome = outcome
        if not outcome.startswith("allowed"):
            self.denied += 1
        self.ask = None
        if self.status == WAITING:
            self.status = WORKING

    def finish(self, status: str, reason: str, now: float) -> None:
        self.status = status
        self.end_reason = reason or self.end_reason
        self.ended_at = now
        self.ask = None
