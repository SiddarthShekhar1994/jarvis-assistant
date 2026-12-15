"""The source check's bookkeeping (PLAN-full-access section 3d): which tool calls Claude Code announced, which ones Jarvis was
asked about and what it answered, and whether each result is one that Jarvis let happen. Pure: no lock (the job's lock guards
it), no clock, no process, no log. Nothing here holds a command or a word of Claude's.

    used(id, name)                  a tool_use block was read in the stream; False when the id came again under another name
    asked(id)                       an approve call came in for ``id``; False for an empty id or one already asked (no card)
    answered(id, "allow"|"deny")    what Jarvis answered, recorded BEFORE the answer goes out; False when it had answered already
    result(id, meta, is_error)      one tool_result of a ``user`` event: "" when it is one Jarvis let happen, else a fixed reason

A result is fine only when:
  - a PowerShell result: Jarvis answered allow for that id and the decision is ``accept`` from ``user_temporary``, or Jarvis
    answered deny for it and it is an error with the decision ``reject``;
  - the result of one of the job's own tools (``own_tools``);
  - any other tool: only an error that was never accepted, never allowed by Jarvis.
Everything else is a reason word: unknown_id (never announced, an empty id), twice (a second result for one id), not_asked (a
PowerShell result with no answer of Jarvis's), not_accepted, not_denied, other_tool. A ``tool_result_meta`` of any other shape
than the spike's (a list holding exactly one entry for the id, with a permission_decision of two words) counts as no meta.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

POWERSHELL = "PowerShell"
ALLOW, DENY = "allow", "deny"
ACCEPT, REJECT, USER_TEMPORARY = "accept", "reject", "user_temporary"
# result() reasons.
UNKNOWN_ID, TWICE, NOT_ASKED, NOT_ACCEPTED, NOT_DENIED, OTHER_TOOL = (
    "unknown_id", "twice", "not_asked", "not_accepted", "not_denied", "other_tool")


@dataclass
class _Call:
    name: str = ""                     # from the stream; "" while only an approve call has been seen
    conflict: bool = False             # announced twice under two names
    asked: bool = False
    answer: str = ""                   # "" / allow / deny: the first answer is the only one
    result_seen: bool = False

    def __repr__(self) -> str:
        return f"_Call({self.answer or '-'})"


def decision_of(meta: Any, tool_use_id: str) -> tuple[str, str] | None:
    """(decision, source) from a ``tool_result_meta`` list for ``tool_use_id``: exactly one entry for that id, with a
    permission_decision holding two words. None for any other shape."""
    if not isinstance(meta, list):
        return None
    found = [entry for entry in meta if isinstance(entry, dict) and entry.get("id") == tool_use_id]
    if len(found) != 1:
        return None
    given = found[0].get("permission_decision")
    if not isinstance(given, dict):
        return None
    decision, source = given.get("decision"), given.get("source")
    if not isinstance(decision, str) or not isinstance(source, str) or not decision or not source:
        return None
    return decision, source


class Ledger:
    def __init__(self, own_tools: Iterable[str] = ()) -> None:
        self._own = frozenset(own_tools)
        self._calls: dict[str, _Call] = {}

    def __repr__(self) -> str:
        return f"Ledger({len(self._calls)})"

    def used(self, tool_use_id: str, name: str) -> bool:
        if not tool_use_id or not name:
            return False
        call = self._calls.setdefault(tool_use_id, _Call())
        if call.name and call.name != name:
            call.conflict = True
            return False
        call.name = name
        return True

    def asked(self, tool_use_id: str) -> bool:
        if not tool_use_id:
            return False
        call = self._calls.setdefault(tool_use_id, _Call())
        if call.asked:
            return False
        call.asked = True
        return True

    def answered(self, tool_use_id: str, answer: str) -> bool:
        call = self._calls.get(tool_use_id)
        if call is None or not call.asked or call.answer or answer not in (ALLOW, DENY):
            return False
        call.answer = answer
        return True

    def answer_of(self, tool_use_id: str) -> str:
        call = self._calls.get(tool_use_id)
        return call.answer if call is not None else ""

    def name_of(self, tool_use_id: str) -> str:
        call = self._calls.get(tool_use_id)
        return call.name if call is not None else ""

    def result(self, tool_use_id: str, meta: Any, is_error: Any) -> str:
        """"" when this result is one Jarvis let happen, else the reason word. One result uses up its id."""
        call = self._calls.get(tool_use_id) if tool_use_id else None
        if call is None or not call.name or call.conflict:
            return UNKNOWN_ID
        if call.result_seen:
            return TWICE
        call.result_seen = True
        decided = decision_of(meta, tool_use_id)
        if call.name == POWERSHELL:
            if call.answer == ALLOW:
                return "" if decided == (ACCEPT, USER_TEMPORARY) else NOT_ACCEPTED
            if call.answer == DENY:
                return "" if is_error is True and decided is not None and decided[0] == REJECT else NOT_DENIED
            return NOT_ASKED
        if call.name in self._own:
            return ""
        if is_error is True and call.answer != ALLOW and (decided is None or decided[0] != ACCEPT):
            return ""
        return OTHER_TOOL
