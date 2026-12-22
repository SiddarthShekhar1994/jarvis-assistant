"""Typed or spoken "weekly review" (weekly review part 4; no Qt, no I/O).

The Ask bar's first words gate reads these (ui.BriefingApp._words_gate, before the planner and before next_up_say) and answers them with
the weekly review (weekly_review_ui.WeeklyReviewController.ask): no Claude run.

    "weekly review", "my weekly review", "show me the weekly review", "do my weekly review please", "week in review", "weekly recap"
    "review my week", "review the week so far", "how was my week", "how's my week going", "how did the week go"
    "review last week", "how was last week"                                  (the week before the one in progress: ``last``)

Only the whole phrase counts (a polite lead and tail are allowed): "review this doc", "what's on next week", "weekly report for Dana",
"weekly review meeting with Dana", "review next week's plan" and every other sentence stay ordinary Asks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

FAILED_LINE = "I couldn't put your week together just now."

_LEAD = re.compile(
    r"^(?:(?:hey\s+)?jarvis[,:]?\s+|please\s+|(?:can|could|would|will)\s+you\s+(?:please\s+)?|"
    r"i\s+(?:want|need|would\s+like)\s+(?:to\s+(?:see|do|have)\s+)?|let'?s\s+(?:do\s+|have\s+|see\s+|start\s+)?|"
    r"(?:show|give|get|bring\s+up|pull\s+up|open|start|run|do|make|see)\s+(?:me\s+)?)+")
_TAIL = re.compile(r"(?:\s+(?:please|now|again|for\s+me|right\s+now))+$")
_WEEK = r"(?:(?:my|the|this|a)\s+)?"
_THIS = (
    re.compile(_WEEK + r"(?:weekly\s+review|week\s+in\s+review|weekly\s+recap|week\s+review|week'?s\s+review)"),
    re.compile(r"(?:review|recap)\s+(?:my|the|this)\s+week(?:\s+so\s+far)?"),
    re.compile(r"how(?:'s|\s+is|\s+was|\s+did)\s+(?:my|the|this)\s+week(?:\s+go|\s+going)?(?:\s+so\s+far)?"),
)
_LAST = (
    re.compile(r"(?:review|recap)\s+(?:my\s+|the\s+)?last\s+week"),
    re.compile(r"how(?:'s|\s+is|\s+was|\s+did)\s+(?:my\s+|the\s+)?last\s+week(?:\s+go)?"),
    re.compile(_WEEK + r"weekly\s+review\s+(?:of|for)\s+last\s+week"),
)


@dataclass(frozen=True)
class Said:
    """``last``: the week before the one in progress was asked for."""

    last: bool = False


def parse(text: object) -> Said | None:
    """What the words ask for, or None when they are not exactly a request for the weekly review."""
    if not isinstance(text, str):
        return None
    words = " ".join(text.replace("’", "'").casefold().split()).strip(" .!?,;:")
    if not words or len(words) > 80:
        return None
    words = _LEAD.sub("", words, count=1).strip()
    words = _TAIL.sub("", words).strip(" .!?,;:")
    if any(pattern.fullmatch(words) for pattern in _LAST):
        return Said(last=True)
    if any(pattern.fullmatch(words) for pattern in _THIS):
        return Said()
    return None


__all__ = ["FAILED_LINE", "Said", "parse"]
