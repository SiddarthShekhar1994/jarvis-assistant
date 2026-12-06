"""Tests for the "known recipient" part of less friction: an address the owner wrote to from that account
(its Sent mail) or that was on the same invite needs no NEW RECIPIENT tick; the tick stays for unknown
addresses and when the lookup fails. Fake Gmail reader; invented addresses; nothing reads the owner's data."""

from __future__ import annotations

import dataclasses
import logging
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from briefing_reader import recipients
from briefing_reader.actions import ProposedAction, parse_action_line
from briefing_reader.executor import GmailBackend
from briefing_reader.recipients import (
    BY_INVITE,
    BY_LIST,
    BY_SENT,
    KNOWN,
    NEW,
    OWN,
    RecipientHistory,
    check_sent,
    classify,
    review,
    sent_query,
)

ME = "you@example.edu"
PDT = timezone(timedelta(hours=-7))


class Clock:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 6, 9, 0, tzinfo=PDT)

    def __call__(self) -> datetime:
        return self.now


class FakeReader:
    """gmail.GmailReader's Sent lookup: ``sent`` is the set of addresses the account wrote to."""

    def __init__(self, sent: tuple[str, ...] = (), *, error: BaseException | None = None, problem: str = "") -> None:
        self.sent = {address.casefold() for address in sent}
        self.error = error
        self.problem = problem
        self.queries: list[str] = []

    def available(self) -> tuple[str, str]:
        return (self.problem, "why" if self.problem else "")

    def list_messages(self, query: str, *, max_results: int) -> tuple[list[tuple[str, str]], int]:
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        address = query.removeprefix("in:sent to:").casefold()
        return ([("18c0ffee000000aa", "18c0ffee000000bb")], 1) if address in self.sent else ([], 0)


class FakeSender:
    def __init__(self, address: str = ME) -> None:
        self.address = address

    def is_configured(self) -> bool:
        return True

    def is_signed_in(self) -> bool:
        return True

    def from_address(self) -> str:
        return self.address

    def ready(self) -> tuple[str, str]:
        return "", ""


def email(to: str, cc: str = "") -> ProposedAction:
    action = parse_action_line(f"Email: acct=work | to={to} | cc={cc} | subject=Question about the lab | "
                               "body=Hello,\\nIs the lab open?\\nThanks")
    assert not action.error, action.error
    return action


class SentCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.clock = Clock()
        self.history = RecipientHistory(Path(tmp.name) / "recipients.json", clock=self.clock)

    def test_an_address_in_sent_is_known_for_that_account_only(self) -> None:
        reader = FakeReader(("ana@example.org",))
        with self.assertLogs(recipients.logger, level="INFO") as logs:
            result = check_sent(self.history, reader, "work", ["ana@example.org", "eve@example.org"], own=ME)
        self.assertEqual((result.known, result.missed, result.failed), (1, 1, 0))
        self.assertEqual(self.history.how_known("ANA@example.org", account="work"), BY_SENT)
        self.assertEqual(self.history.how_known("ana@example.org", account="personal"), "")
        self.assertEqual(self.history.how_known("ana@example.org"), "")
        self.assertEqual(self.history.how_known("eve@example.org", account="work"), "")
        self.assertEqual(reader.queries, ["in:sent to:ana@example.org", "in:sent to:eve@example.org"])
        for line in logs.output:
            self.assertNotIn("example.org", line)

    def test_each_address_is_asked_once_and_a_day_later_again(self) -> None:
        reader = FakeReader(("ana@example.org",))
        check_sent(self.history, reader, "work", ["ana@example.org", "eve@example.org"])
        check_sent(self.history, reader, "work", ["ana@example.org", "eve@example.org"])
        self.assertEqual(len(reader.queries), 2)          # the yes and the miss were both kept
        self.clock.now += timedelta(minutes=16)
        check_sent(self.history, reader, "work", ["ana@example.org", "eve@example.org"])
        self.assertEqual(len(reader.queries), 3)          # the miss is asked again, the yes is not
        self.clock.now += timedelta(hours=25)
        self.assertEqual(self.history.how_known("ana@example.org", account="work"), "")
        check_sent(self.history, reader, "work", ["ana@example.org"])
        self.assertEqual(self.history.how_known("ana@example.org", account="work"), BY_SENT)

    def test_a_failed_lookup_learns_nothing(self) -> None:
        for reader in (FakeReader(error=TimeoutError("offline")), FakeReader(("ana@example.org",), problem="signed out"),
                       None):
            with self.subTest(reader=type(reader).__name__):
                history = RecipientHistory(self.history.path.with_name("other.json"), clock=self.clock)
                result = check_sent(history, reader, "work", ["ana@example.org", "ben@example.org"])
                self.assertEqual((result.known, result.failed), (0, 2))
                self.assertEqual(history.how_known("ana@example.org", account="work"), "")
                if isinstance(reader, FakeReader) and reader.error is not None:
                    self.assertEqual(len(reader.queries), 1)   # no hammering after the first error

    def test_only_plain_addresses_are_put_in_a_query(self) -> None:
        self.assertEqual(sent_query("ana@example.org"), "in:sent to:ana@example.org")
        for odd in ("ana@example.org OR in:anywhere", "a b@example.org", "", "ana", "-x@example.org",
                    "ana@example.org) (in:trash", "\"ana\"@example.org"):
            with self.subTest(odd=odd):
                self.assertEqual(sent_query(odd), "")
        reader = FakeReader()
        result = check_sent(self.history, reader, "work", ["ana@example.org OR in:anywhere"])
        self.assertEqual((reader.queries, result.failed), ([], 1))

    def test_the_account_itself_is_never_looked_up(self) -> None:
        reader = FakeReader((ME,))
        check_sent(self.history, reader, "work", [ME, "You+tag@example.edu"], own=ME)
        self.assertEqual(reader.queries, [])

    def test_at_most_ten_in_one_go(self) -> None:
        reader = FakeReader()
        check_sent(self.history, reader, "work", [f"p{n}@example.org" for n in range(25)])
        self.assertEqual(len(reader.queries), recipients.MAX_SENT_CHECKS)


class ClassifyTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.history = RecipientHistory(Path(tmp.name) / "recipients.json", clock=Clock())

    def test_in_sent_no_tick_unknown_tick_self_refused(self) -> None:
        check_sent(self.history, FakeReader(("ana@example.org",)), "work", ["ana@example.org"])
        kinds = classify(["ana@example.org", "eve@example.org", ME], own=ME, trusted_domains=(), history=self.history,
                         account="work")
        self.assertEqual(kinds, {"ana@example.org": KNOWN, "eve@example.org": NEW, ME: OWN})
        # another account's Sent mail does not count
        other = classify(["ana@example.org"], own=ME, trusted_domains=(), history=self.history, account="personal")
        self.assertEqual(other["ana@example.org"], NEW)

    def test_on_the_invite_no_tick(self) -> None:
        kinds = classify(["ana@example.org", "eve@example.org"], own=ME, trusted_domains=(), history=self.history,
                         invited={"Ana@Example.org"})
        self.assertEqual(kinds, {"ana@example.org": KNOWN, "eve@example.org": NEW})
        self.history.learn(["eve@example.org"], BY_INVITE)
        learned = classify(["EVE@example.org"], own=ME, trusted_domains=(), history=self.history, account="work")
        self.assertEqual(learned["EVE@example.org"], KNOWN)

    def test_the_account_itself_stays_refused_even_when_known(self) -> None:
        self.history.learn([ME], BY_INVITE)
        kinds = classify([ME, "ME@example.edu"], own=ME, trusted_domains=(), history=self.history,
                         invited={ME}, account="work")
        self.assertEqual(kinds[ME], OWN)
        shown = review([ME], [], own=ME, account="work", history=self.history, invited={ME})
        self.assertEqual(shown.own, (ME,))
        self.assertFalse(shown.ready)

    def test_an_ask_recipient_you_did_not_type_ignores_the_invite_but_not_sent_mail(self) -> None:
        check_sent(self.history, FakeReader(("ben@example.org",)), "work", ["ben@example.org"])
        kinds = classify(["ana@example.org", "ben@example.org"], own=ME, trusted_domains=(), history=self.history,
                         unverified={"ana@example.org", "ben@example.org"}, invited={"ana@example.org"}, account="work")
        self.assertEqual(kinds, {"ana@example.org": NEW, "ben@example.org": KNOWN})

    def test_mixed_recipients_only_the_unknown_ones_are_unconfirmed(self) -> None:
        self.history.add(["list@example.org"])
        check_sent(self.history, FakeReader(("sent@example.org",)), "work", ["sent@example.org"])
        shown = review(["list@example.org", "sent@example.org", "invite@example.org"],
                       ["eve@example.org", "zed@example.org"], own=ME, account="work", history=self.history,
                       invited={"invite@example.org"}, confirmed={"zed@example.org"})
        self.assertEqual(shown.new, ("eve@example.org", "zed@example.org"))
        self.assertEqual(shown.unconfirmed, ("eve@example.org",))
        self.assertFalse(shown.ready)
        self.assertEqual(dict(shown.known_by), {"list@example.org": BY_LIST, "sent@example.org": BY_SENT,
                                                "invite@example.org": BY_INVITE})
        self.assertEqual(shown.known_counts(), {BY_LIST: 1, BY_SENT: 1, BY_INVITE: 1})
        none_new = review(["list@example.org", "sent@example.org"], [], own=ME, account="work", history=self.history)
        self.assertTrue(none_new.ready)

    def test_a_stand_in_history_with_only_knows_still_works(self) -> None:
        class Plain:
            def knows(self, address: str) -> bool:
                return address == "ana@example.org"

        kinds = classify(["ana@example.org", "eve@example.org"], own=ME, trusted_domains=(), history=Plain())  # type: ignore[arg-type]
        self.assertEqual(kinds, {"ana@example.org": KNOWN, "eve@example.org": NEW})


class BackendTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.history = RecipientHistory(Path(tmp.name) / "recipients.json", clock=Clock())
        self.learned = 0

    def backend(self, reader: Any, *, spawn: Any = None) -> GmailBackend:
        backend = GmailBackend({"work": FakeSender()}, history=self.history, readers={"work": reader} if reader else None,
                               spawn=spawn or (lambda task: task()))
        backend.on_recipients_learned(self._count)
        return backend

    def _count(self) -> None:
        self.learned += 1

    def test_in_sent_the_card_needs_no_tick_after_the_lookup(self) -> None:
        backend = self.backend(FakeReader(("ana@example.org",)))
        action = email("ana@example.org")
        first = backend.status(action)          # runs the lookup (inline here), then the next sync shows the result
        self.assertEqual(first.review.new, ("ana@example.org",))   # this paint was made before the answer
        self.assertEqual(self.learned, 1)
        again = backend.status(action)
        self.assertEqual(again.review.new, ())
        self.assertTrue(again.ready)
        self.assertEqual(again.note, "")

    def test_an_unknown_address_keeps_its_tick(self) -> None:
        backend = self.backend(FakeReader(("ana@example.org",)))
        action = email("eve@example.org")
        backend.status(action)
        status = backend.status(action)
        self.assertEqual(status.review.unconfirmed, ("eve@example.org",))
        self.assertFalse(status.ready)
        self.assertEqual(self.learned, 0)

    def test_a_failed_lookup_keeps_the_tick(self) -> None:
        backend = self.backend(FakeReader(("ana@example.org",), error=OSError("offline")))
        action = email("ana@example.org")
        backend.status(action)
        status = backend.status(action)
        self.assertEqual(status.review.unconfirmed, ("ana@example.org",))
        self.assertFalse(status.ready)

    def test_no_reader_no_lookup(self) -> None:
        status = self.backend(None).status(email("ana@example.org"))
        self.assertEqual(status.review.unconfirmed, ("ana@example.org",))

    def test_on_the_invite_the_card_needs_no_tick(self) -> None:
        action = dataclasses.replace(email("ana@example.org", cc="eve@example.org"),
                                     invited=frozenset({"ana@example.org"}))
        status = self.backend(None).status(action)
        self.assertEqual(status.review.unconfirmed, ("eve@example.org",))
        self.assertEqual(dict(status.review.known_by), {"ana@example.org": BY_INVITE})

    def test_the_lookup_runs_off_the_status_call_and_only_once(self) -> None:
        tasks: list[Any] = []
        reader = FakeReader(("ana@example.org",))
        backend = self.backend(reader, spawn=tasks.append)
        action = email("ana@example.org")
        for _ in range(3):
            backend.status(action)
        self.assertEqual((len(tasks), reader.queries), (1, []))     # status alone never touches the network
        tasks[0]()
        self.assertEqual(reader.queries, ["in:sent to:ana@example.org"])
        backend.status(action)
        self.assertEqual(len(tasks), 1)

    def test_the_sending_account_is_still_refused(self) -> None:
        backend = self.backend(FakeReader((ME,)))
        action = dataclasses.replace(email(ME), invited=frozenset({ME}))
        status = backend.status(action)
        self.assertEqual(status.review.own, (ME,))
        self.assertFalse(status.ready)
        self.assertEqual(backend.check_recipients(action), 0)

    def test_the_send_checks_the_recipients_again(self) -> None:
        backend = self.backend(FakeReader(("ana@example.org",)))
        action = email("eve@example.org")
        with self.assertRaises(Exception) as caught:
            backend.prepare(action)
        self.assertIn("Tick the new recipients", str(caught.exception))
        known = email("ana@example.org")
        backend.check_recipients(known)
        backend.prepare(known)   # no tick needed any more: the message may go

    def test_logs_carry_no_address(self) -> None:
        backend = self.backend(FakeReader(("ana@example.org",)))
        with self.assertLogs(level=logging.INFO) as logs:
            backend.check_recipients(email("ana@example.org"))
        for line in logs.output:
            self.assertNotIn("example.org", line)


if __name__ == "__main__":
    unittest.main()
