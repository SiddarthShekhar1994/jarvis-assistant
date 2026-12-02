"""What Jarvis says while a coding job runs (PLAN-coder section 2): his own fixed sentences with counts - "Reading the code."
"Three files changed. Now the tests." "Claude Code wants to install a package. Click Allow or Deny." "Done. Nothing is pushed
yet." - at most one every ``GAP_S`` seconds (a card's line and the end line always go). Claude's own words are shown on the
screen, never spoken, except the first sentence of its summary at the end. Pure and Qt-free: no clock of its own (the caller
passes ``now``), no log, no file; the caller adds the owner's address ("{sir}") and does the speaking.

    Narrator().next(state, now, talking=False) -> str     the line to say now ("" none; it is marked as said)
"""

from __future__ import annotations

from typing import Any

from . import state as cstate

GAP_S = 20.0
_NUMBERS = ("No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten")

END_LINES = {
    cstate.STOPPED: "Stopped. Nothing is pushed.",
    cstate.SCRAPPED: "Scrapped. Every change is back as it was.",
    cstate.BACKTRACKED: "Went back one change. The earlier work is kept.",
    cstate.CAPPED: "It reached its limit and stopped. Nothing is pushed.",
    cstate.FAILED: "Claude Code didn't finish. Nothing is pushed.",
}
DONE_LINE = "Done. Nothing is pushed yet."
CARD_LINE = "Claude Code wants to {what}. Click Allow or Deny."
CLICK_LINE = "Click Allow or Deny on the card."


def _number(count: int) -> str:
    return _NUMBERS[count] if 0 <= count < len(_NUMBERS) else str(count)


def files_line(count: int) -> str:
    return f"{_number(count)} file{'' if count == 1 else 's'} changed."


def _lower_first(text: str) -> str:
    text = " ".join(str(text or "").split()).rstrip(".!?")
    return text[:1].lower() + text[1:] if text else "do something it needs your OK for"


def _tests_line(tests: Any) -> str:
    ran, failed = int(getattr(tests, "ran", 0) or 0), int(getattr(tests, "failed", 0) or 0)
    if getattr(tests, "ok", None) is True:
        return f"The tests pass, all {ran}." if ran > 1 else "The tests pass."
    if getattr(tests, "ok", None) is False:
        return f"{_number(failed)} test{'' if failed == 1 else 's'} failed." if failed else "The tests failed."
    return ""


class Narrator:
    """Decides the next sentence from the job's state; the same state asked twice gives it once."""

    def __init__(self, gap_s: float = GAP_S) -> None:
        self.gap_s = float(gap_s)
        self._last_at: float | None = None
        self._phase = ""
        self._files = 0
        self._card = ""
        self._ended = False
        self._test_runs = 0

    def __repr__(self) -> str:
        return "Narrator()"

    def _free(self, now: float, talking: bool) -> bool:
        return not talking and (self._last_at is None or now - self._last_at >= self.gap_s)

    def _said(self, now: float) -> None:
        self._last_at = now

    def next(self, job: Any, now: float, talking: bool = False) -> str:
        """The sentence to say for the job as it is now ("" none). A card's line and the end line ignore the gap (and the
        owner talking is waited out for the others only); everything else says at most one thing per gap."""
        status = str(getattr(job, "status", ""))
        if status in cstate.ENDED:
            if self._ended:
                return ""
            self._ended = True
            self._said(now)
            if status == cstate.DONE:
                first = cstate.first_sentence(getattr(job, "summary", ""), 140)
                return f"Done. {first} Nothing is pushed yet." if first else DONE_LINE
            return END_LINES.get(status, "Stopped.")
        card = getattr(job, "ask", None)
        if card is not None:
            ask_id = str(getattr(card, "ask_id", ""))
            if ask_id and ask_id != self._card:
                self._card = ask_id
                self._said(now)
                return CARD_LINE.format(what=_lower_first(getattr(card, "what", "")))
            return ""
        phase = str(getattr(job, "phase", ""))
        files = len(getattr(job, "files", None) or ())
        line = ""
        if phase == cstate.TEST and self._phase != cstate.TEST and status != cstate.STARTING:
            line = (files_line(files) + " " if files else "") + "Now the tests."
        elif phase == cstate.CHANGE and files > self._files and self._phase == cstate.CHANGE:
            line = files_line(files)
        elif phase != self._phase and phase == cstate.READ and not self._phase and status != cstate.STARTING:
            line = "Reading the code."
        elif phase != self._phase and phase == cstate.PLAN:
            line = "Planning the change."
        elif phase == cstate.CHANGE and self._phase != cstate.CHANGE:
            line = "Making the change."
        else:
            tests = getattr(job, "tests", None)
            runs = int(getattr(tests, "runs", 0) or 0)
            if runs > self._test_runs:
                self._test_runs = runs
                line = _tests_line(tests)
        self._phase, self._files = phase, max(self._files, files)
        if line and self._free(now, talking):
            self._said(now)
            return line
        return ""


__all__ = ["CARD_LINE", "CLICK_LINE", "DONE_LINE", "END_LINES", "GAP_S", "Narrator", "files_line"]
