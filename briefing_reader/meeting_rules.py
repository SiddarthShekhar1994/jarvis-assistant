"""The live meeting helper, part 2: the free local check on every new line (no Qt, no model).

Plain word rules look for a promise or a plan in a line of the live transcript: "I'll", "we'll", "let's", "can you",
"could you", "send", "schedule", "follow up", "remind", a weekday, "tomorrow", "next week", a time like "at three".
A hit marks the moment; only then (or for the running notes, meeting_watch) may a Claude check run. The rules are
meant to catch too much rather than too little: Claude decides what was agreed.

``marks(text) -> tuple[str, ...]``: the rule kinds that hit (RULE_*), in a fixed order; () for none.
``marked(text) -> bool``.
"""

from __future__ import annotations

import re

RULE_PROMISE = "promise"          # I'll, we'll, I'm going to ...
RULE_REQUEST = "request"          # can you, could you ...
RULE_PLAN = "plan"                # let's, we should ...
RULE_ACTION = "action"            # send, schedule, follow up, remind ...
RULE_DAY = "day"                  # a weekday, tomorrow, next week ...
RULE_TIME = "time"                # at three, 2 pm, noon ...
RULES = (RULE_PROMISE, RULE_REQUEST, RULE_PLAN, RULE_ACTION, RULE_DAY, RULE_TIME)

_NUMBERS = "one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve"
_PATTERNS = {
    RULE_PROMISE: r"\b(?:i'll|i will|we'll|we will|i'm going to|we're going to|i am going to|we are going to"
                  r"|i'll make sure|i can do that|i can take that|i'll take)\b",
    RULE_REQUEST: r"\b(?:can you|could you|would you|will you|can we|could we|would you mind)\b",
    RULE_PLAN: r"\b(?:let's|let us|we should|shall we|we need to|we have to|we must)\b",
    RULE_ACTION: r"\b(?:send|sends|sending|sent over|email|e-mail|share|schedule|reschedule|book|set up|follow up"
                 r"|follow-up|followup|remind|reminder|invite|deadline|due)\b",
    RULE_DAY: r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow|tonight|next week"
              r"|this week|next month|end of (?:the )?(?:day|week|month)|eod|eow)\b",
    RULE_TIME: rf"(?:\bat (?:{_NUMBERS}|\d{{1,2}})(?::\d{{2}})?(?:\s*(?:am|pm|a\.m\.|p\.m\.|o'clock|thirty))?\b"
               rf"|\b\d{{1,2}}(?::\d{{2}})?\s*(?:am|pm|a\.m\.|p\.m\.)(?!\w)|\b(?:{_NUMBERS}) o'clock\b|\bnoon\b)",
}
_COMPILED = tuple((rule, re.compile(_PATTERNS[rule], re.IGNORECASE)) for rule in RULES)
_QUOTES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'"})


def marks(text: str) -> tuple[str, ...]:
    """The rule kinds that hit in ``text`` (speech-to-text words), in RULES order."""
    plain = " ".join(str(text or "").translate(_QUOTES).split())
    if not plain:
        return ()
    return tuple(rule for rule, pattern in _COMPILED if pattern.search(plain))


def marked(text: str) -> bool:
    return bool(marks(text))


__all__ = ["RULES", "RULE_ACTION", "RULE_DAY", "RULE_PLAN", "RULE_PROMISE", "RULE_REQUEST", "RULE_TIME", "marked",
           "marks"]
