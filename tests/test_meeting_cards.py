"""The live meeting helper, part 3: the cards. A to-do becomes a Notion row (and Undo archives it), a calendar event goes
on the owner's own calendar (guests only with the tick, never the owner's own address), "Not this" tells the live checker,
the end summary's follow-ups become the existing email cards (guests only, 3 at most, nothing sent), and cards.json
comes back. Notion and Google are fakes; every name and address is invented, and a marker word proves no log line or
repr carries a title or a name."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

from briefing_reader import gcal, meeting_cards as mcards, meeting_watch as mw, recipients
from briefing_reader import notion_client as nc
from briefing_reader.ask import meeting_check as mc
from briefing_reader.ask import meeting_summary as ms

MARKER = "zanzibarquokka"
NOW = datetime(2026, 12, 2, 14, 0)
MEETING = "20261202-140000-abcd"
DB = "0123456789abcdef0123456789abcdef"
PAGE = "fedcba9876543210fedcba9876543210"
ANA = ms.MeetingGuest("Ana Lima", "ana@example.com")
BEN = ms.MeetingGuest("Ben Okafor", "ben@example.com")
CLEO = ms.MeetingGuest("Cleo Park", "cleo@example.com")
DEV = ms.MeetingGuest("Dev Rao", "dev@example.com")
ME = ms.MeetingGuest("Me Myself", "me@example.com")
OWN = ("me@example.com",)
GUESTS = (ANA, BEN, CLEO, DEV)


class FakeResponse:
    def __init__(self, status_code: int, payload: Any = None, headers: dict[str, str] | None = None) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self._payload = payload

    def json(self) -> Any:
        if self._payload is None:
            raise ValueError("no JSON body")
        return self._payload


def error(status: int, code: str, message: str = "Something.") -> FakeResponse:
    return FakeResponse(status, {"object": "error", "status": status, "code": code, "message": message})


class FakeNotion:
    """A requests-like session: ``post`` and ``patch`` answer from ``replies`` (the last one repeats), every call is
    recorded as (method, url, json)."""

    def __init__(self, *replies: FakeResponse) -> None:
        self.replies = list(replies) or [FakeResponse(200, {"object": "page", "id": PAGE})]
        self.calls: list[tuple[str, str, Any]] = []

    def _answer(self, method: str, url: str, body: Any) -> FakeResponse:
        self.calls.append((method, url, copy.deepcopy(body)))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, BaseException):
            raise reply
        return reply

    def post(self, url: str, json: Any = None, headers: dict | None = None, timeout: float | None = None) -> Any:
        return self._answer("POST", url, json)

    def patch(self, url: str, json: Any = None, headers: dict | None = None, timeout: float | None = None) -> Any:
        return self._answer("PATCH", url, json)

    def get(self, url: str, params: dict | None = None, headers: dict | None = None, timeout: float | None = None) -> Any:
        raise AssertionError("a card never reads from Notion")


def notion_for(session: FakeNotion) -> nc.NotionClient:
    return nc.NotionClient("fake-notion-token", session=session, sleep=lambda _seconds: None)


class FakeCalendar:
    """Stands in for gcal.GoogleCalendar: records create_event and undo_create."""

    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []
        self.undone: list[dict[str, Any]] = []
        self.create_error: BaseException | None = None
        self.undo_error: BaseException | None = None
        self.existed = False

    def create_event(self, action: Any, *, interactive: bool = True, on_request: Any = None, footer: str = "",
                     attendees: tuple[str, ...] | list[str] = (), send_updates: str | None = None) -> gcal.EventResult:
        if self.create_error is not None:
            raise self.create_error
        self.created.append({"action": action, "interactive": interactive, "footer": footer,
                             "attendees": list(attendees), "send_updates": send_updates})
        return gcal.EventResult(event_id="evt42", link="", existed=self.existed, stamp="etag-1")

    def undo_create(self, event_id: str, *, stamp: str, send_updates: str = "none", calendar_id: str | None = None,
                    uncertain: bool = False, on_request: Any = None) -> Any:
        if self.undo_error is not None:
            raise self.undo_error
        self.undone.append({"event_id": event_id, "stamp": stamp, "send_updates": send_updates})
        return gcal.ChangeResult(event_id=event_id, link="", already=False)


class FakeChecker:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str, datetime | None]] = []

    def add_found(self, kind: str, title: str, status: str = "waiting", start: datetime | None = None) -> None:
        self.calls.append((kind, title, status, start))


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 2, 14, 30)

    def __call__(self) -> datetime:
        return self.now


def todo_item(title: str = "Send Ana the deck", due: date | None = date(2026, 12, 5)) -> mc.LiveItem:
    return mc.LiveItem(mc.KIND_TODO, title, due=due, based_on="I'll send it Friday", call_at=95.0)


def event_item(title: str = "Budget review", guests: tuple[str, ...] = ("Ana Lima", "Cleo Park")) -> mc.LiveItem:
    return mc.LiveItem(mc.KIND_CALENDAR, title, start=datetime(2026, 12, 4, 15, 0), end=datetime(2026, 12, 4, 16, 0),
                       guests=guests, based_on="Friday at three", call_at=240.0)


class CardsTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / MEETING
        self.clock = Clock()

    def cards(self, **kwargs: Any) -> mcards.MeetingCards:
        kwargs.setdefault("labels", ms.guest_labels(GUESTS + (ME,)))
        kwargs.setdefault("own", OWN)
        return mcards.MeetingCards(MEETING, self.folder, wall=self.clock, **kwargs)


class ItemTests(CardsTestCase):
    def test_a_todo_and_an_event_become_cards_but_an_email_later_does_not(self) -> None:
        todo = mcards.card_from_item(todo_item(), MEETING)
        event = mcards.card_from_item(event_item(), MEETING)
        self.assertEqual((todo.kind, todo.status, todo.call_at), ("todo", "waiting", 95.0))
        self.assertEqual(todo.fields["due"], "2026-12-05")
        self.assertEqual((event.kind, event.fields["guests"], event.fields["invite"]), ("calendar", ["Ana Lima",
                         "Cleo Park"], False))
        self.assertIsNone(mcards.card_from_item(mc.LiveItem(mc.KIND_EMAIL_LATER, "Send the notes", guests=("Ana Lima",)),
                                                MEETING))
        self.assertIsNone(self.cards().add(mc.LiveItem(mc.KIND_EMAIL_LATER, "Send the notes", guests=("Ana Lima",))))

    def test_ids_are_stable_for_one_meeting(self) -> None:
        one = mcards.card_from_item(event_item(), MEETING)
        self.assertEqual(one.id, mcards.card_from_item(event_item("  budget   REVIEW "), MEETING).id)
        self.assertNotEqual(one.id, mcards.card_from_item(event_item(), "20261209-140000-ffff").id)
        later = mc.LiveItem(mc.KIND_CALENDAR, "Budget review", start=datetime(2026, 12, 5, 15, 0),
                            end=datetime(2026, 12, 5, 16, 0))
        self.assertNotEqual(one.id, mcards.card_from_item(later, MEETING).id)
        self.assertNotEqual(one.id, mcards.card_from_item(todo_item("Budget review"), MEETING).id)

    def test_the_same_item_twice_is_one_card(self) -> None:
        cards = self.cards()
        first = cards.add(todo_item())
        self.assertIs(cards.add(todo_item()), first)
        self.assertEqual(len(cards.cards()), 1)

    def test_adding_tells_the_checker_once(self) -> None:
        checker = mw.LiveChecker(mc.LiveJob(MEETING, notes_on=False), claude_on=False)
        cards = self.cards(checker=checker)
        item = todo_item()
        checker.add_found(item.kind, item.title, "waiting", item.start)      # the checker's own run did this
        cards.add(item)
        self.assertEqual([(c.kind, c.status) for c in checker.found], [("todo", "waiting")])


class NotionTests(CardsTestCase):
    def test_keep_adds_a_row_with_name_due_and_not_started(self) -> None:
        session = FakeNotion()
        cards = self.cards(notion=notion_for(session), todo_database=DB)
        card = cards.add(todo_item())
        kept = cards.keep(card.id)
        self.assertEqual((kept.status, kept.made_id, kept.message), ("kept", PAGE, ""))
        self.assertEqual(kept.made_at, self.clock.now)
        (method, url, body), = session.calls
        self.assertEqual((method, url), ("POST", "https://api.notion.com/v1/pages"))
        self.assertEqual(body, {
            "parent": {"database_id": DB},
            "properties": {"Name": {"title": [{"text": {"content": "Send Ana the deck"}}]},
                           "Status": {"status": {"name": "Not started"}},
                           "Due date": {"date": {"start": "2026-12-05"}}}})

    def test_a_todo_without_a_due_date_sends_no_due(self) -> None:
        session = FakeNotion()
        cards = self.cards(notion=notion_for(session), todo_database=DB)
        cards.keep(cards.add(todo_item(due=None)).id)
        self.assertEqual(set(session.calls[0][2]["properties"]), {"Name", "Status"})

    def test_keeping_twice_makes_one_row(self) -> None:
        session = FakeNotion()
        cards = self.cards(notion=notion_for(session), todo_database=DB)
        card = cards.add(todo_item())
        cards.keep(card.id)
        self.assertEqual(cards.keep(card.id).status, "kept")
        self.assertEqual(len(session.calls), 1)

    def test_a_missing_insert_permission_says_so_in_plain_words(self) -> None:
        session = FakeNotion(error(403, "restricted_resource", "Insufficient permissions for this endpoint."))
        cards = self.cards(notion=notion_for(session), todo_database=DB)
        failed = cards.keep(cards.add(todo_item()).id)
        self.assertEqual(failed.status, "failed")
        self.assertEqual(failed.message, nc.INSERT_CAPABILITY_MESSAGE)
        self.assertIn("Insert content", failed.message)
        self.assertIn("notion.so/profile/integrations", failed.message)
        self.assertEqual(len(session.calls), 1)                      # a refusal is not retried
        for text in (failed.message, repr(failed)):
            self.assertNotIn(DB, text)
            self.assertNotIn("fake-notion-token", text)

    def test_the_client_raises_the_capability_error(self) -> None:
        client = notion_for(FakeNotion(error(403, "restricted_resource")))
        with self.assertRaises(nc.NotionCapabilityError) as caught:
            client.create_page(DB, {})
        self.assertIsInstance(caught.exception, nc.NotionAuthError)
        self.assertEqual(str(caught.exception), nc.INSERT_CAPABILITY_MESSAGE)
        self.assertEqual(caught.exception.status, 403)

    def test_a_403_that_is_not_about_capability_stays_the_old_error(self) -> None:
        client = notion_for(FakeNotion(error(403, "unauthorized", "Not for you.")))
        with self.assertRaises(nc.NotionAuthError) as caught:
            client.create_page(DB, {})
        self.assertNotIsInstance(caught.exception, nc.NotionCapabilityError)

    def test_a_database_not_shared_is_plain_words(self) -> None:
        cards = self.cards(notion=notion_for(FakeNotion(error(404, "object_not_found"))), todo_database=DB)
        failed = cards.keep(cards.add(todo_item()).id)
        self.assertEqual((failed.status, failed.message), ("failed", mcards.NOT_SHARED))

    def test_one_retry_at_most(self) -> None:
        session = FakeNotion(error(500, "internal_server_error"), FakeResponse(200, {"id": PAGE}))
        cards = self.cards(notion=notion_for(session), todo_database=DB)
        self.assertEqual(cards.keep(cards.add(todo_item()).id).status, "kept")
        self.assertEqual(len(session.calls), 2)
        session = FakeNotion(error(500, "internal_server_error"))
        cards = mcards.MeetingCards("20261202-150000-eeee", self.folder.parent / "other",
                                    notion=notion_for(session), todo_database=DB, wall=self.clock)
        failed = cards.keep(cards.add(todo_item()).id)
        self.assertEqual((failed.status, failed.message), ("failed", mcards.NOTION_UNSURE))
        self.assertEqual(len(session.calls), 2)                      # the first try and one retry

    def test_no_database_or_no_notion_is_a_plain_failure(self) -> None:
        session = FakeNotion()
        cards = self.cards(notion=notion_for(session), todo_database="")
        self.assertEqual(cards.keep(cards.add(todo_item()).id).message, mcards.NO_DATABASE)
        self.assertEqual(session.calls, [])
        cards = mcards.MeetingCards("20261202-150000-eeee", self.folder.parent / "other", todo_database=DB)
        self.assertEqual(cards.keep(cards.add(todo_item()).id).message, mcards.NO_NOTION)

    def test_a_failed_card_can_be_kept_again(self) -> None:
        session = FakeNotion(error(500, "x"), error(500, "x"), FakeResponse(200, {"id": PAGE}))
        cards = self.cards(notion=notion_for(session), todo_database=DB)
        card = cards.add(todo_item())
        self.assertEqual(cards.keep(card.id).status, "failed")
        self.assertEqual(cards.keep(card.id).status, "kept")

    def test_undo_archives_the_row_within_ten_minutes(self) -> None:
        session = FakeNotion()
        cards = self.cards(notion=notion_for(session), todo_database=DB)
        card = cards.add(todo_item())
        cards.keep(card.id)
        self.clock.now += timedelta(minutes=9, seconds=59)
        undone = cards.undo(card.id)
        self.assertEqual(undone.status, "undone")
        method, url, body = session.calls[-1]
        self.assertEqual((method, url, body), ("PATCH", f"https://api.notion.com/v1/pages/{PAGE}", {"archived": True}))

    def test_undo_after_ten_minutes_is_refused(self) -> None:
        session = FakeNotion()
        cards = self.cards(notion=notion_for(session), todo_database=DB)
        card = cards.add(todo_item())
        cards.keep(card.id)
        self.clock.now += timedelta(minutes=10, seconds=1)
        refused = cards.undo(card.id)
        self.assertEqual((refused.status, refused.message), ("kept", mcards.UNDO_TOO_LATE))
        self.assertEqual([call[0] for call in session.calls], ["POST"])      # nothing archived

    def test_a_missing_update_permission_on_undo_keeps_the_card(self) -> None:
        session = FakeNotion(FakeResponse(200, {"id": PAGE}), error(403, "restricted_resource"))
        cards = self.cards(notion=notion_for(session), todo_database=DB)
        card = cards.add(todo_item())
        cards.keep(card.id)
        back = cards.undo(card.id)
        self.assertEqual((back.status, back.message), ("kept", nc.UPDATE_CAPABILITY_MESSAGE))

    def test_undo_of_a_card_that_made_nothing(self) -> None:
        cards = self.cards(notion=notion_for(FakeNotion()), todo_database=DB)
        card = cards.add(todo_item())
        self.assertEqual(cards.undo(card.id).message, mcards.NOTHING_TO_UNDO)
        self.assertIsNone(cards.undo("nope"))


class CalendarTests(CardsTestCase):
    def test_keep_without_the_tick_invites_nobody_and_tells_nobody(self) -> None:
        calendar = FakeCalendar()
        cards = self.cards(calendar=calendar)
        card = cards.add(event_item())
        kept = cards.keep(card.id)
        self.assertEqual((kept.status, kept.made_id, kept.made_stamp, kept.send_updates), ("kept", "evt42", "etag-1",
                                                                                           "none"))
        call, = calendar.created
        self.assertEqual((call["attendees"], call["send_updates"], call["interactive"]), ([], "none", False))
        action = call["action"]
        self.assertEqual((action.kind, action.title, action.start, action.end),
                         ("calendar", "Budget review", datetime(2026, 12, 4, 15), datetime(2026, 12, 4, 16)))
        self.assertEqual(kept.fields["invited"], 0)

    def test_the_tick_invites_only_the_invites_guests_never_the_owner(self) -> None:
        calendar = FakeCalendar()
        cards = self.cards(calendar=calendar)
        # "Me Myself" is the owner's own mailbox (here with a +tag), "Zed Stranger" is no guest of the invite.
        labels = dict(ms.guest_labels(GUESTS))
        labels["Me Myself"] = ms.MeetingGuest("Me Myself", "me+call@example.com")
        cards = self.cards(calendar=calendar, labels=labels)
        card = cards.add(event_item(guests=("Ana Lima", "Me Myself", "Zed Stranger", "Cleo Park", "Ana Lima")))
        kept = cards.keep(card.id, invite=True)
        call, = calendar.created
        self.assertEqual(call["attendees"], ["ana@example.com", "cleo@example.com"])
        self.assertEqual(call["send_updates"], "all")
        self.assertEqual((kept.send_updates, kept.fields["invite"], kept.fields["invited"]), ("all", True, 2))

    def test_the_tick_with_no_usable_guest_tells_nobody(self) -> None:
        calendar = FakeCalendar()
        cards = self.cards(calendar=calendar)
        card = cards.add(event_item(guests=()))
        cards.keep(card.id, invite=True)
        self.assertEqual((calendar.created[0]["attendees"], calendar.created[0]["send_updates"]), ([], "none"))

    def test_undo_deletes_with_the_same_policy(self) -> None:
        for invite, policy in ((False, "none"), (True, "all")):
            with self.subTest(invite=invite):
                calendar = FakeCalendar()
                cards = mcards.MeetingCards(MEETING, self.folder.parent / f"u{invite}", calendar=calendar,
                                            labels=ms.guest_labels(GUESTS), own=OWN, wall=self.clock)
                card = cards.add(event_item())
                self.clock.now = datetime(2026, 12, 2, 14, 30)
                cards.keep(card.id, invite=invite)
                self.clock.now += timedelta(minutes=5)
                undone = cards.undo(card.id)
                self.assertEqual(undone.status, "undone")
                self.assertEqual(calendar.undone, [{"event_id": "evt42", "stamp": "etag-1", "send_updates": policy}])

    def test_undo_late_is_refused_and_deletes_nothing(self) -> None:
        calendar = FakeCalendar()
        cards = self.cards(calendar=calendar)
        card = cards.add(event_item())
        cards.keep(card.id)
        self.clock.now += timedelta(minutes=11)
        self.assertEqual(cards.undo(card.id).message, mcards.UNDO_TOO_LATE)
        self.assertEqual(calendar.undone, [])

    def test_an_event_that_was_already_there_is_never_removed(self) -> None:
        calendar = FakeCalendar()
        calendar.existed = True
        cards = self.cards(calendar=calendar)
        card = cards.add(event_item())
        kept = cards.keep(card.id, invite=True)
        self.assertEqual((kept.status, kept.fields["invited"], kept.send_updates), ("kept", 0, "none"))
        self.assertEqual(cards.undo(card.id).message, mcards.UNDO_NOT_MINE)
        self.assertEqual(calendar.undone, [])

    def test_a_changed_event_is_not_removed(self) -> None:
        calendar = FakeCalendar()
        cards = self.cards(calendar=calendar)
        card = cards.add(event_item())
        cards.keep(card.id)
        calendar.undo_error = gcal.EventChanged("The event changed since Jarvis's change")
        back = cards.undo(card.id)
        self.assertEqual((back.status, back.message), ("kept", mcards.UNDO_CHANGED))

    def test_a_failure_is_a_failed_card_with_plain_words_and_can_be_retried(self) -> None:
        calendar = FakeCalendar()
        calendar.create_error = gcal.CalendarError("Google Calendar error while adding the event (403)")
        cards = self.cards(calendar=calendar)
        card = cards.add(event_item())
        failed = cards.keep(card.id)
        self.assertEqual((failed.status, failed.message, failed.made_id),
                         ("failed", "Google Calendar error while adding the event (403)", ""))
        calendar.create_error = gcal.CalendarUnknownOutcome("x")
        self.assertEqual(cards.keep(card.id).message, mcards.CALENDAR_UNSURE)
        calendar.create_error = RuntimeError("raw words of something else")
        self.assertEqual(cards.keep(card.id).message, mcards.SOMETHING_WRONG)
        calendar.create_error = None
        self.assertEqual(cards.keep(card.id).status, "kept")

    def test_no_calendar_is_a_plain_failure(self) -> None:
        cards = self.cards()
        self.assertEqual(cards.keep(cards.add(event_item()).id).message, mcards.NO_CALENDAR)

    def test_keeping_an_email_card_here_is_refused(self) -> None:
        cards = self.cards(calendar=FakeCalendar())
        summary = ms.MeetingSummary(MEETING, follow_ups=(ms.FollowUp("Ana Lima", "ana@example.com", "Deck", "Hi Ana"),))
        email, = cards.email_cards(summary, alias="work", aliases=("work",), now=datetime(2026, 12, 2, 14,
                                                                                         tzinfo=timezone.utc))
        self.assertEqual(cards.keep(email.id).message, mcards.EMAIL_OWN_CARD)
        self.assertEqual(cards.get(email.id).status, "waiting")


class GcalAttendeeTests(unittest.TestCase):
    """gcal.create_event's two new options, checked against the body and the insert's own arguments."""

    def test_attendees_and_send_updates_reach_the_insert(self) -> None:
        from tests import test_gcal as tg

        case = tg.CreateEventTests("test_creates_event")
        case.setUp()
        try:
            cal = case.signed_in_calendar()
            cal.create_event(tg.make_action(), attendees=["Ana@Example.com", "ana@example.com", "cleo@example.com"],
                             send_updates="all")
            (kwargs, _retries), = case.service.calls_to("events.insert")
            self.assertEqual(kwargs["sendUpdates"], "all")
            self.assertEqual(kwargs["body"]["attendees"], [{"email": "Ana@example.com"}, {"email": "cleo@example.com"}])
            cal.create_event(tg.make_action("Second"), attendees=["ana@example.com"])
            self.assertEqual(case.service.calls_to("events.insert")[1][0]["sendUpdates"], "none")   # never a guess
            cal.create_event(tg.make_action("Third"), send_updates="none")
            third = case.service.calls_to("events.insert")[2][0]
            self.assertEqual((third["sendUpdates"], "attendees" in third["body"]), ("none", False))
            cal.create_event(tg.make_action("Fourth"))
            self.assertNotIn("sendUpdates", case.service.calls_to("events.insert")[3][0])      # as it always was
            with self.assertRaises(gcal.CalendarError):
                cal.create_event(tg.make_action("Fifth"), attendees=["not an address"], send_updates="all")
            self.assertEqual(len(case.service.calls_to("events.insert")), 4)
        finally:
            case.doCleanups()


class NotThisTests(CardsTestCase):
    def test_not_this_tells_the_live_checker_so_it_is_never_proposed_again(self) -> None:
        checker = mw.LiveChecker(mc.LiveJob(MEETING, guests=ms.guest_labels(GUESTS)), claude_on=False)
        cards = self.cards(checker=checker)
        item = event_item()
        card = cards.add(item)
        self.assertEqual([(c.kind, c.status) for c in checker.found], [("calendar", "waiting")])
        dismissed = cards.not_this(card.id)
        self.assertEqual(dismissed.status, "not this")
        self.assertEqual([(c.kind, c.title, c.status, c.start) for c in checker.found],
                         [("calendar", "Budget review", "not this", datetime(2026, 12, 4, 15))])
        again = mc.LiveAnswer(items=(mc.RawItem(mc.KIND_CALENDAR, "The budget review", start="2026-12-04T15:00",
                                                end="2026-12-04T16:00"),))
        items, dropped = mc.check_items(again, NOW, ms.guest_labels(GUESTS), found=checker.found)
        self.assertEqual((items, dropped), ([], {mc.DROP_DUPLICATE: 1}))
        prompt = mc.build_prompt(NOW, mc.LiveJob(MEETING), [], found=checker.found)
        self.assertIn("calendar (not this): Budget review at 2026-12-04 15:00", prompt)

    def test_every_status_reaches_the_checker(self) -> None:
        checker = FakeChecker()
        cards = self.cards(checker=checker, notion=notion_for(FakeNotion()), todo_database=DB, calendar=FakeCalendar())
        todo, event, other = cards.add(todo_item()), cards.add(event_item()), cards.add(todo_item("Book the room"))
        cards.keep(todo.id)
        cards.undo(todo.id)
        cards.keep(event.id)
        cards.not_this(other.id)
        self.assertEqual([call[2] for call in checker.calls if call[1] == "Send Ana the deck"],
                         ["waiting", "kept", "undone"])
        self.assertEqual([call[2] for call in checker.calls if call[1] == "Budget review"], ["waiting", "kept"])
        self.assertEqual([call[2] for call in checker.calls if call[1] == "Book the room"], ["waiting", "not this"])

    def test_a_kept_card_cannot_be_dismissed(self) -> None:
        cards = self.cards(notion=notion_for(FakeNotion()), todo_database=DB)
        card = cards.add(todo_item())
        cards.keep(card.id)
        self.assertEqual(cards.not_this(card.id).status, "kept")

    def test_found_lists_the_cards_for_the_final_pass(self) -> None:
        cards = self.cards(notion=notion_for(FakeNotion()), todo_database=DB)
        todo, event = cards.add(todo_item()), cards.add(event_item())
        cards.keep(todo.id)
        cards.not_this(event.id)
        self.assertEqual(cards.found(), [mc.FoundCard("todo", "Send Ana the deck", "kept", None),
                                         mc.FoundCard("calendar", "Budget review", "not this", datetime(2026, 12, 4, 15))])


class EmailTests(CardsTestCase):
    NOW = datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc)

    def summary(self, *to: ms.MeetingGuest) -> ms.MeetingSummary:
        return ms.MeetingSummary(MEETING, follow_ups=tuple(
            ms.FollowUp(guest.name, guest.address, f"Notes for {guest.name.split()[0]}", f"Hi {guest.name.split()[0]},\nThanks.")
            for guest in to))

    def make(self, summary: ms.MeetingSummary, **kwargs: Any) -> tuple[mcards.MeetingCards, list[mcards.MeetingCard]]:
        cards = self.cards(notion=notion_for(FakeNotion()), calendar=FakeCalendar(), **kwargs)
        return cards, cards.email_cards(summary, alias="work", aliases=("work",), now=self.NOW)

    def test_three_at_most_guests_only_nothing_sent(self) -> None:
        notion, calendar = FakeNotion(), FakeCalendar()
        cards = self.cards(notion=notion_for(notion), calendar=calendar)
        made = cards.email_cards(self.summary(ANA, BEN, CLEO, DEV), alias="work", aliases=("work",), now=self.NOW)
        self.assertEqual([card.fields["to"] for card in made],
                         [["ana@example.com"], ["ben@example.com"], ["cleo@example.com"]])
        self.assertTrue(all(card.kind == "email" and card.status == "waiting" for card in made))
        self.assertEqual(notion.calls + calendar.created, [])
        action = cards.email_action(made[0].id)
        self.assertEqual((action.kind, action.account, action.mail_recipients()), ("email", "work",
                                                                                  ("ana@example.com",)))
        self.assertEqual(made[0].fields["subject"], "Notes for Ana")
        self.assertIn("Thanks.", made[0].fields["body"])
        self.assertEqual(len(cards.cards()), 3)

    def test_never_the_owners_own_address_or_a_stranger(self) -> None:
        labels = dict(ms.guest_labels(GUESTS + (ME,)))      # (no own filter here: the checks must still refuse it)
        summary = self.summary(ANA)
        summary = ms.MeetingSummary(MEETING, follow_ups=summary.follow_ups + (
            ms.FollowUp("Me Myself", "me@example.com", "Mine", "Hi me"),
            ms.FollowUp("Zed Stranger", "zed@example.net", "Zed", "Hi Zed"),
            ms.FollowUp("Me Myself", "ME+x@example.com", "Mine too", "Hi me again")))
        cards = self.cards(labels=labels)
        made = cards.email_cards(summary, alias="work", aliases=("work",), now=self.NOW)
        self.assertEqual([card.fields["to"] for card in made], [["ana@example.com"]])

    def test_a_guest_of_the_invite_needs_no_tick_but_preparing_a_card_remembers_nobody(self) -> None:
        """Less friction C2: the follow-up goes to guests of the same invite as the owner (ProposedAction.invited), so
        no NEW RECIPIENT tick, with or without a history; the history itself learns nobody from preparing a card."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            history = recipients.RecipientHistory(Path(tmp) / "recipients.json")
            history.add(["ana@example.com"])
            cards = self.cards(history=history)
            ana, ben = cards.email_cards(self.summary(ANA, BEN), alias="work", aliases=("work",), now=self.NOW)
            self.assertEqual((ana.fields["new"], ben.fields["new"]), ([], []))
            self.assertTrue(cards.email_review(ana.id).ready)
            review = cards.email_review(ben.id)
            self.assertEqual((review.new, review.unconfirmed, review.ready), ((), (), True))
            self.assertEqual(cards.email_action(ben.id).invited, frozenset({"ben@example.com"}))
            self.assertEqual(len(history), 1)                   # preparing a card remembers nobody
        cards = self.cards()
        ana, = cards.email_cards(self.summary(ANA), alias="work", aliases=("work",), now=self.NOW)
        self.assertEqual(ana.fields["new"], [])                       # no history: still on the invite
        self.assertTrue(cards.email_review(ana.id).ready)

    def test_a_draft_the_checks_refuse_is_no_card(self) -> None:
        cards = self.cards()
        self.assertEqual(cards.email_cards(self.summary(ANA), alias="work", aliases=("work",), can_send=False,
                                           now=self.NOW), [])
        self.assertEqual(cards.email_cards(self.summary(ANA), alias="school", aliases=("work",), now=self.NOW), [])
        self.assertEqual(cards.cards(), [])

    def test_the_same_summary_again_gives_the_same_cards(self) -> None:
        cards = self.cards()
        first = cards.email_cards(self.summary(ANA), alias="work", aliases=("work",), now=self.NOW)
        second = cards.email_cards(self.summary(ANA), alias="work", aliases=("work",), now=self.NOW)
        self.assertIs(first[0], second[0])
        self.assertEqual(len(cards.cards()), 1)

    def test_email_cards_are_in_cards_json_as_kind_email(self) -> None:
        cards = self.cards()
        cards.email_cards(self.summary(ANA), alias="work", aliases=("work",), now=self.NOW, call_at=1800.0)
        saved = json.loads((self.folder / "cards.json").read_text(encoding="ascii"))
        card, = saved["cards"]
        self.assertEqual((card["kind"], card["status"], card["call_at"]), ("email", "waiting", 1800.0))
        self.assertEqual(card["fields"]["to"], ["ana@example.com"])


class FileTests(CardsTestCase):
    def test_cards_json_round_trip(self) -> None:
        cards = self.cards(notion=notion_for(FakeNotion()), todo_database=DB, calendar=FakeCalendar())
        todo, event, dismissed = cards.add(todo_item()), cards.add(event_item()), cards.add(todo_item("Book the room"))
        cards.keep(todo.id)
        cards.keep(event.id, invite=True)
        cards.not_this(dismissed.id)
        raw = (self.folder / "cards.json").read_bytes()
        self.assertTrue(raw.isascii() and b"\r" not in raw)
        data = json.loads(raw)
        self.assertEqual(data["version"], 1)
        self.assertEqual([card["status"] for card in data["cards"]], ["kept", "kept", "not this"])
        back = mcards.load_cards(self.folder)
        self.assertEqual([(c.id, c.kind, c.status, c.call_at, c.made_id, c.made_at) for c in back],
                         [(c.id, c.kind, c.status, c.call_at, c.made_id, c.made_at) for c in cards.cards()])
        self.assertEqual(back[1].fields, cards.get(event.id).fields)
        self.assertEqual((back[1].made_stamp, back[1].send_updates), ("etag-1", "all"))
        again = self.cards()                                   # a new controller on the same folder knows them
        self.assertEqual(again.get(todo.id).status, "kept")
        self.assertIs(again.add(todo_item()).status == "kept", True)

    def test_a_missing_or_damaged_file_is_no_cards(self) -> None:
        self.assertEqual(mcards.load_cards(self.folder), [])
        self.folder.mkdir(parents=True)
        path = self.folder / "cards.json"
        for text in ("{not json", "", "[]", '{"version": 2, "cards": []}', '{"version": 1, "cards": "x"}',
                     '{"version": 1}', "\x00\x01"):
            with self.subTest(text=text):
                path.write_text(text, encoding="utf-8")
                self.assertEqual(mcards.load_cards(self.folder), [])
                self.assertEqual(self.cards().cards(), [])
        path.write_bytes(b"\xff\xfe\x00")
        self.assertEqual(mcards.load_cards(self.folder), [])

    def test_one_bad_card_does_not_lose_the_others(self) -> None:
        self.folder.mkdir(parents=True)
        good = mcards.card_from_item(todo_item(), MEETING).to_json()
        bad_status = dict(good, id="x1", status="eaten")
        bad_kind = dict(good, id="x2", kind="slack")
        (self.folder / "cards.json").write_text(json.dumps({"version": 1, "cards": [bad_status, "junk", bad_kind, good,
                                                                                    good]}), encoding="utf-8")
        self.assertEqual([c.id for c in mcards.load_cards(self.folder)], [good["id"]])

    def test_an_unwritable_folder_keeps_the_card_for_this_run(self) -> None:
        blocker = self.folder.parent / "blocked"
        blocker.parent.mkdir(parents=True, exist_ok=True)
        blocker.write_text("a file, not a folder", encoding="utf-8")
        cards = mcards.MeetingCards(MEETING, blocker, wall=self.clock)
        with self.assertLogs("briefing_reader", level="WARNING") as logs:
            card = cards.add(todo_item())
        self.assertEqual(cards.get(card.id).status, "waiting")
        self.assertTrue(any("cards.json could not be saved" in line for line in logs.output))


class PrivacyTests(CardsTestCase):
    def test_a_marker_word_is_in_no_log_line_and_no_repr(self) -> None:
        guests = (ms.MeetingGuest(f"Ana {MARKER.title()}", f"ana.{MARKER}@example.com"), BEN)
        labels = ms.guest_labels(guests)
        label = next(iter(labels))
        self.assertIn(MARKER, label.casefold())
        notion, calendar = FakeNotion(), FakeCalendar()
        checker = mw.LiveChecker(mc.LiveJob(MEETING, guests=labels), claude_on=False)
        cards = self.cards(checker=checker, notion=notion_for(notion), todo_database=DB, calendar=calendar,
                           labels=labels)
        seen: list[str] = []
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            todo = cards.add(todo_item(f"Send the {MARKER} deck"))
            event = cards.add(event_item(f"{MARKER} review", guests=(label,)))
            gone = cards.add(todo_item(f"Book the {MARKER} room"))
            cards.keep(todo.id)
            cards.undo(todo.id)
            cards.keep(event.id, invite=True)
            cards.undo(event.id)
            cards.not_this(gone.id)
            calendar.create_error = gcal.CalendarError(f"trouble with {MARKER}")
            again = cards.add(event_item(f"Second {MARKER} review"))
            cards.keep(again.id)
            notion.replies = [error(403, "restricted_resource", f"no {MARKER}")]
            late = cards.add(todo_item(f"Late {MARKER} item"))
            cards.keep(late.id)
            summary = ms.MeetingSummary(MEETING, follow_ups=(ms.FollowUp(label, labels[label].address,
                                                                         f"About {MARKER}", f"Hi {MARKER}"),))
            made = cards.email_cards(summary, alias="work", aliases=("work",),
                                     now=datetime(2026, 12, 2, 14, tzinfo=timezone.utc))
            seen += [repr(card) for card in cards.cards()] + [repr(cards), repr(made[0]), repr(checker)]
            seen += [repr(c) for c in checker.found]
        text = "\n".join(logs.output + seen).casefold()
        self.assertNotIn(MARKER, text)
        self.assertNotIn("example.com", text)
        self.assertIn("card", text)
        self.assertTrue(any(f"Meeting live {MEETING}: card " in line and "kind=todo status=kept" in line
                            for line in logs.output))

    def test_failures_are_logged_by_type_only(self) -> None:
        calendar = FakeCalendar()
        calendar.create_error = RuntimeError(f"the {MARKER} words")
        cards = self.cards(calendar=calendar)
        with self.assertLogs("briefing_reader", level="INFO") as logs:
            cards.keep(cards.add(event_item(f"{MARKER} review")).id)
        failed = [line for line in logs.output if "failed" in line]
        self.assertEqual(len(failed), 1)
        self.assertIn("(RuntimeError)", failed[0])
        self.assertNotIn(MARKER, "\n".join(logs.output).casefold())


class NotionRequestTests(unittest.TestCase):
    def test_an_offline_create_is_retried_once(self) -> None:
        session = FakeNotion(requests.ConnectionError("down"))
        client = notion_for(session)
        with self.assertRaises(nc.NotionError):
            client.create_page(DB, {})
        self.assertEqual(len(session.calls), 2)

    def test_ids_are_checked_before_anything_is_sent(self) -> None:
        session = FakeNotion()
        client = notion_for(session)
        for call in (lambda: client.create_page("not-an-id", {}), lambda: client.archive_page("../x")):
            with self.assertRaises(nc.NotionError):
                call()
        self.assertEqual(session.calls, [])


if __name__ == "__main__":
    unittest.main()
