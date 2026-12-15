"""pcjob.ledger: the source check's bookkeeping, as a table. Each row is a story: the calls that came in, in order, and what the
ledger says to each. A result is fine ("") only when Jarvis let it happen."""

from __future__ import annotations

import unittest
from typing import Any

from briefing_reader.pcjob import ledger as lg

PS, LOOK = "PowerShell", "mcp__jarvis__look"


def meta(tool_id: str, decision: str = "accept", source: str = "user_temporary", **more: Any) -> list[dict[str, Any]]:
    return [{"id": tool_id, **more, "permission_decision": {"decision": decision, "source": source}}]


ACCEPTED = meta("t1")                                                         # the spike's approved call
REJECTED = meta("t1", "reject", "user_reject", non_execution_kind="permission-rule")     # the spike's denied call
CONFIG = meta("t1", "accept", "config", reason_type="other")                  # a call Claude Code ran by itself

# (name, own tools, [(operation, arguments..., expected)])
TABLE: list[tuple[str, tuple[str, ...], list[tuple[Any, ...]]]] = [
    ("allowed and accepted", (), [("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "allow", True),
                                  ("result", "t1", ACCEPTED, False, "")]),
    ("allowed, accepted, with the spike's extra key", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "allow", True),
        ("result", "t1", meta("t1", input_changed=True), False, "")]),
    ("allowed, the command failed (an error, still accepted)", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "allow", True),
        ("result", "t1", ACCEPTED, True, "")]),
    ("denied and rejected", (), [("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "deny", True),
                                 ("result", "t1", REJECTED, True, "")]),
    ("denied but the result is a success", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "deny", True),
        ("result", "t1", ACCEPTED, False, "not_denied")]),
    ("denied but it ran (accept, error)", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "deny", True),
        ("result", "t1", ACCEPTED, True, "not_denied")]),
    ("denied, a reject that is not an error", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "deny", True),
        ("result", "t1", REJECTED, False, "not_denied")]),
    ("allowed but the source is config", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "allow", True),
        ("result", "t1", CONFIG, False, "not_accepted")]),
    ("allowed but the result says reject", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "allow", True),
        ("result", "t1", REJECTED, True, "not_accepted")]),
    ("allowed and no meta at all", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "allow", True),
        ("result", "t1", None, False, "not_accepted")]),
    ("allowed, a meta of another shape", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "allow", True),
        ("result", "t1", {"id": "t1"}, False, "not_accepted")]),
    ("allowed, the meta is for another id", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "allow", True),
        ("result", "t1", meta("t2"), False, "not_accepted")]),
    ("allowed, the id matches only in part", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "allow", True),
        ("result", "t1", meta("t1x"), False, "not_accepted")]),
    ("allowed, two meta entries for the id", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "allow", True),
        ("result", "t1", ACCEPTED + ACCEPTED, False, "not_accepted")]),
    ("allowed, the decision is not text", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "allow", True),
        ("result", "t1", [{"id": "t1", "permission_decision": {"decision": 1, "source": "user_temporary"}}], False,
         "not_accepted")]),
    ("a PowerShell result Jarvis was never asked about", (), [
        ("used", "t1", PS, True), ("result", "t1", ACCEPTED, False, "not_asked")]),
    ("asked but never answered", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("result", "t1", ACCEPTED, False, "not_asked")]),
    ("a result for an id that was never announced", (), [("result", "t1", ACCEPTED, False, "unknown_id")]),
    ("a result for an id that only an approve call named", (), [
        ("asked", "t1", True), ("answered", "t1", "allow", True), ("result", "t1", ACCEPTED, False, "unknown_id")]),
    ("an empty id", (), [("result", "", ACCEPTED, False, "unknown_id"), ("used", "", PS, False), ("asked", "", False)]),
    ("two results for one approval", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "allow", True),
        ("result", "t1", ACCEPTED, False, ""), ("result", "t1", ACCEPTED, False, "twice")]),
    ("two results for one denial", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "deny", True),
        ("result", "t1", REJECTED, True, ""), ("result", "t1", REJECTED, True, "twice")]),
    ("the same id asked twice (no card for the second)", (), [
        ("asked", "t1", True), ("asked", "t1", False)]),
    ("one answer only: a second one is refused", (), [
        ("used", "t1", PS, True), ("asked", "t1", True), ("answered", "t1", "deny", True),
        ("answered", "t1", "allow", False), ("result", "t1", ACCEPTED, False, "not_denied")]),
    ("an answer for a call never asked", (), [("answered", "t1", "allow", False)]),
    ("an answer that is neither word", (), [("asked", "t1", True), ("answered", "t1", "maybe", False)]),
    ("an id announced under two names", (), [("used", "t1", PS, True), ("used", "t1", "Bash", False),
                                             ("asked", "t1", True), ("answered", "t1", "allow", True),
                                             ("result", "t1", ACCEPTED, False, "unknown_id")]),
    ("an id announced twice under the same name", (), [("used", "t1", PS, True), ("used", "t1", PS, True)]),
    ("an own tool's result, pre-allowed", (LOOK,), [
        ("used", "t1", LOOK, True), ("result", "t1", meta("t1", "accept", "config", reason_type="rule"), None, "")]),
    ("an own tool's result with no meta", (LOOK,), [("used", "t1", LOOK, True), ("result", "t1", None, None, "")]),
    ("an own tool that is not this job's", (), [
        ("used", "t1", LOOK, True), ("result", "t1", meta("t1", "accept", "config"), None, "other_tool")]),
    ("another tool: an error that was never accepted", (), [
        ("used", "t1", "Bash", True), ("result", "t1", None, True, "")]),
    ("another tool: an error with a reject", (), [
        ("used", "t1", "Bash", True), ("result", "t1", REJECTED, True, "")]),
    ("another tool: it ran", (), [
        ("used", "t1", "Bash", True), ("result", "t1", ACCEPTED, False, "other_tool")]),
    ("another tool: an error that was accepted", (), [
        ("used", "t1", "Bash", True), ("result", "t1", ACCEPTED, True, "other_tool")]),
    ("another tool: a success with no meta", (), [
        ("used", "t1", "Bash", True), ("result", "t1", None, False, "other_tool")]),
    ("another tool Jarvis allowed", (), [
        ("used", "t1", "Bash", True), ("asked", "t1", True), ("answered", "t1", "allow", True),
        ("result", "t1", REJECTED, True, "other_tool")]),
    ("one approval is not another's: ids are matched exactly", (), [
        ("used", "t1", PS, True), ("used", "t2", PS, True), ("asked", "t1", True), ("answered", "t1", "allow", True),
        ("result", "t2", meta("t2"), False, "not_asked"), ("result", "t1", ACCEPTED, False, "")]),
]


def play(own: tuple[str, ...], story: list[tuple[Any, ...]]) -> list[str]:
    book = lg.Ledger(own)
    wrong = []
    for index, row in enumerate(story):
        operation, *args, expected = row
        if operation == "result":
            got = book.result(args[0], args[1], args[2])
        else:
            got = getattr(book, {"used": "used", "asked": "asked", "answered": "answered"}[operation])(*args)
        if got != expected:
            wrong.append(f"step {index} {operation}{tuple(args[:1])}: want {expected!r} got {got!r}")
    return wrong


class LedgerTable(unittest.TestCase):
    def test_every_story(self) -> None:
        for name, own, story in TABLE:
            with self.subTest(name):
                self.assertEqual(play(own, story), [])

    def test_the_table_is_not_trivial(self) -> None:
        reasons = {row[-1] for _name, _own, story in TABLE for row in story if row[0] == "result"}
        self.assertEqual(reasons, {"", "twice", "not_asked", "not_accepted", "not_denied", "unknown_id", "other_tool"})

    def test_a_result_before_the_stream_line_that_names_it_is_unknown(self) -> None:
        book = lg.Ledger()
        self.assertEqual(book.result("t1", ACCEPTED, False), "unknown_id")
        self.assertTrue(book.asked("t1"))
        self.assertTrue(book.answered("t1", "allow"))
        self.assertTrue(book.used("t1", PS))
        self.assertEqual(book.result("t1", ACCEPTED, False), "")       # the job has ended by then; each result is judged alone

    def test_queries(self) -> None:
        book = lg.Ledger()
        book.used("t1", PS)
        book.asked("t1")
        book.answered("t1", "deny")
        self.assertEqual((book.name_of("t1"), book.answer_of("t1")), (PS, "deny"))
        self.assertEqual((book.name_of("nope"), book.answer_of("nope")), ("", ""))

    def test_repr_holds_no_contents(self) -> None:
        book = lg.Ledger()
        book.used("SENTINEL-ID", PS)
        self.assertNotIn("SENTINEL", repr(book) + repr(book._calls["SENTINEL-ID"]))


if __name__ == "__main__":
    unittest.main()
