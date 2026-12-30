"""The follow-up list (spec 3.4, 5.3-5.6): headers read into facts (the 14-day cut before anything is
kept, R9), the deciding message (owner RSVPs and auto-replies never decide, R17), WAITING / OWED and
every reason a thread is not listed (group sends, R48), the participants index, the scanner (SENT
first, R14; the cache by historyId and account identity; partial on a rate limit or any other read
error; a refusal stops the account until its next sign-in, R19; cancel; one thread again, R47) and
followups.json (hide keys and times only). Invented data only; no Google."""

from __future__ import annotations

import itertools
import json
import tempfile
import threading
import unittest
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from briefing_reader import followups
from briefing_reader.config import ProductivityConfig
from briefing_reader.desktop import guard
from briefing_reader.followups import (
    OWED,
    WAITING,
    FollowupItem,
    HiddenStore,
    MailScanner,
    ThreadFacts,
    classify,
    clean_line,
    deciding_message,
    facts_from_metadata,
    hide_key,
    make_view,
    participants_index,
    subject_line,
)
from briefing_reader.gmail import SCAN_BATCH_MAX, MailNoAnswer, MailReadError
from briefing_reader.google_auth import PROBLEM_EXPIRED, PROBLEM_FAILED
from tests.ask_fakes import FakeScanReader, QuotaScanReader, gmail_meta_message, gmail_meta_thread

UTC = timezone.utc
NOW = datetime(2026, 10, 10, 9, 30, tzinfo=UTC)
ME = "me@example.edu"
OWN = frozenset({ME})
SETTINGS = ProductivityConfig(enabled=True)


def ago(*, days: float = 0, hours: float = 0) -> datetime:
    return NOW - timedelta(days=days, hours=hours)


def msg(gmail_id: str, sender: str, to: str, at: datetime, *, labels=("INBOX",), subject: str = "Budget numbers",
        cc: str = "", headers=None) -> dict:
    return gmail_meta_message(gmail_id, sender=sender, to=to, subject=subject, at=at, labels=labels, cc=cc,
                              headers=headers)


def facts(*messages: dict, thread_id: str = "thr0000001", alias: str = "work") -> ThreadFacts:
    found = facts_from_metadata(gmail_meta_thread(thread_id, messages), alias, now=NOW, days=14)
    assert found is not None
    return found


def kind_of(found, *, own=OWN, known=lambda _a: False, own_domains=()) -> str:
    result = classify(found, own=own, own_domains=own_domains, now=NOW, settings=SETTINGS, known=known)
    return result.kind if isinstance(result, FollowupItem) else result


THEM = "Ana Lima <ana@example.org>"


class FactsTests(unittest.TestCase):
    def test_metadata_becomes_facts_and_old_messages_never_get_in(self) -> None:
        old = msg("m0000001", THEM, ME, ago(days=60), subject="Zq7old subject")
        new = msg("m0000002", THEM, ME, ago(days=2), subject="Budget numbers",
                  headers={"Auto-Submitted": "auto-replied", "List-Id": "<lab.example.org>"})
        found = facts(new, old)
        self.assertEqual([message.gmail_id for message in found.messages], ["m0000002"])
        message = found.messages[0]
        self.assertTrue(message.auto and message.listy)
        self.assertEqual((message.sender.email, message.sender.name), ("ana@example.org", "Ana Lima"))
        self.assertEqual(found.subject, "Budget numbers")
        self.assertNotIn("Zq7old", repr(found) + repr(message))
        self.assertNotIn("Budget", repr(found) + repr(message))
        self.assertIsNone(facts_from_metadata({"id": "bad id!"}, "work", now=NOW, days=14))

    def test_a_sensitive_subject_is_never_kept(self) -> None:
        found = facts(msg("m0000001", THEM, ME, ago(days=2), subject="Your verification code is 1234"))
        self.assertTrue(found.sensitive)
        self.assertEqual((found.subject, found.messages[0].subject), ("", ""))
        self.assertEqual(kind_of(found), followups.SENSITIVE)
        listed = facts(msg("m0000002", THEM, ME, ago(days=2), subject="Code review for lab 3"))
        self.assertEqual(kind_of(listed), WAITING)   # the narrow rule: "code review" is listed

    def test_a_60_day_old_message_never_decides_or_counts(self) -> None:
        # The owner's old message is out of the window: only Ana's new one is classified (R9).
        found = facts(msg("m0000001", ME, "ana@example.org", ago(days=60), labels=("SENT",)),
                      msg("m0000002", THEM, ME, ago(days=2)))
        self.assertEqual(kind_of(found), WAITING)
        only_old = facts(msg("m0000001", THEM, ME, ago(days=40)))
        self.assertEqual(kind_of(only_old), followups.TOO_OLD)
        index = participants_index([only_old], OWN)
        self.assertEqual(index, {})


class SubjectLineTests(unittest.TestCase):
    CARD = "4111 1111 1111 1111"

    def test_a_cut_never_leaves_half_a_card_number(self) -> None:
        for cap in (120, 200):
            for start in range(cap - 30, cap + 1):
                subject = "Budget " + "x" * (start - 8) + " " + self.CARD + " for the hall"
                with self.subTest(cap=cap, start=start):
                    line = subject_line(subject, cap)
                    self.assertLessEqual(len(line), cap)
                    self.assertNotIn("41", guard.scrub_secrets(line)[0])

    def test_the_row_of_a_long_subject(self) -> None:
        subject = "Budget " + "x" * 100 + " " + self.CARD + " for the hall"
        found = facts(msg("m0000001", THEM, ME, ago(hours=30), subject=subject))
        row = classify(found, own=OWN, now=NOW, settings=SETTINGS)
        self.assertNotIn("41", guard.scrub_secrets(row.subject)[0])

    def test_a_long_subject_with_a_card_is_still_listed(self) -> None:
        subject = "Budget " + "x" * 180 + " " + self.CARD + " for the hall"
        self.assertEqual(kind_of(facts(msg("m0000001", THEM, ME, ago(hours=30), subject=subject))), WAITING)

    def test_other_subjects_are_cut_as_before(self) -> None:
        for subject in ("Budget numbers", "Order 4111 " * 30, "Re: " + "word " * 60, "", None):
            self.assertEqual(subject_line(subject, 120), clean_line(subject, 120))


class ClassifyTests(unittest.TestCase):
    def test_waiting_on_you(self) -> None:
        found = facts(msg("m0000001", ME, "ana@example.org", ago(days=4), labels=("SENT",)),
                      msg("m0000002", THEM, ME, ago(days=3)))
        item = classify(found, own=OWN, now=NOW, settings=SETTINGS)
        self.assertIsInstance(item, FollowupItem)
        self.assertEqual((item.kind, item.who, item.who_address, item.last_gmail_id, item.alias),
                         (WAITING, "Ana Lima", "ana@example.org", "m0000002", "work"))
        self.assertEqual(item.reason, "They wrote last, to you directly, 3 days ago")
        self.assertEqual(item.key, hide_key("work", "thr0000001", "m0000002"))
        self.assertNotIn("Ana", repr(item))
        self.assertNotIn("Budget", repr(item))

    def test_owed_to_you_and_auto_replies_never_decide(self) -> None:
        mine = msg("m0000001", ME, "Ana Lima <ana@example.org>", ago(days=5), labels=("SENT",))
        ooo = msg("m0000002", THEM, ME, ago(days=4), headers={"Auto-Submitted": "auto-replied"})
        item = classify(facts(mine, ooo), own=OWN, now=NOW, settings=SETTINGS)
        self.assertEqual((item.kind, item.who, item.last_gmail_id, item.auto_ids),
                         (OWED, "Ana Lima", "m0000001", frozenset({"m0000002"})))
        self.assertEqual(item.reason, "You wrote last, 5 days ago, and nobody answered")

    def test_the_owner_by_sent_label_or_mailbox(self) -> None:
        # No SENT label: the sender is one of the owner's mailboxes (+tag, dots on gmail.com, a send-as alias).
        for sender, own in (("me+lists@example.edu", OWN), ("m.e.owner@gmail.com", frozenset({"meowner@gmail.com"})),
                            ("lab@example.org", frozenset({ME, "lab@example.org"}))):
            with self.subTest(sender=sender):
                found = facts(msg("m0000001", sender, "ana@example.org", ago(days=5), labels=("INBOX",)))
                self.assertEqual(kind_of(found, own=own), OWED)

    def test_owner_rsvps_and_auto_replies_are_never_the_deciding_message(self) -> None:
        theirs = msg("m0000001", THEM, ME, ago(days=3))
        rsvp = msg("m0000002", ME, "ana@example.org", ago(days=2), labels=("SENT",), subject="Accepted: Project sync")
        ooo = msg("m0000003", ME, "ana@example.org", ago(days=1), labels=("SENT",),
                  headers={"Auto-Submitted": "auto-replied"})
        deciding, auto = deciding_message(facts(theirs, rsvp, ooo).messages, OWN, lambda _a: False)
        self.assertEqual((deciding.gmail_id, auto), ("m0000001", frozenset({"m0000002", "m0000003"})))
        self.assertEqual(kind_of(facts(theirs, rsvp, ooo)), WAITING)
        # An RSVP never makes a thread OWED to the organizer.
        invite = msg("m0000004", "Ana Lima <ana@example.org>", ME, ago(days=6), subject="Invitation: Project sync")
        self.assertEqual(kind_of(facts(invite, rsvp)), followups.AUTOMATED)

    def test_every_automated_signal(self) -> None:
        cases = {"list-id": dict(headers={"List-Id": "<news.example.org>"}),
                 "unsubscribe": dict(headers={"List-Unsubscribe": "<mailto:u@example.org>"}),
                 "bulk": dict(headers={"Precedence": "bulk"}),
                 "auto": dict(headers={"Auto-Submitted": "auto-generated"}),
                 "invitation": dict(subject="Updated invitation with note: Sync"),
                 # Bug hunt L-B6: an organizer the owner never wrote to (a person is the sender).
                 "unknown sender": dict(subject="Invitation from an unknown sender: Stay at Contoso Suites @ "
                                                "Wed Nov 25 - Fri Nov 27, 2026 (Owner)"),
                 "updated unknown": dict(subject="Updated invitation from an unknown sender: Sync @ Thu Nov 19"),
                 "cancelled": dict(subject="Cancelled event: Sync"),
                 "promotions": dict(labels=("INBOX", "CATEGORY_PROMOTIONS")),
                 "social": dict(labels=("INBOX", "CATEGORY_SOCIAL")),
                 "forums": dict(labels=("INBOX", "CATEGORY_FORUMS"))}
        for name, extra in cases.items():
            with self.subTest(name=name):
                self.assertEqual(kind_of(facts(msg("m0000001", THEM, ME, ago(days=3), **extra))),
                                 followups.AUTOMATED)
        for sender in ("noreply@example.org", "No-Reply+x@example.org", "notifications@example.org",
                       "calendar-notification@google.com", "mailer-daemon@example.org"):
            with self.subTest(sender=sender):
                self.assertEqual(kind_of(facts(msg("m0000001", sender, ME, ago(days=3)))), followups.AUTOMATED)

    def test_a_subject_that_only_mentions_an_invitation_is_a_person_s_mail(self) -> None:
        for subject in ("Invitation to interview at Fabrikam", "Re: Invitation from an unknown sender: Sync",
                        "Your invitation: lunch on Friday?"):
            with self.subTest(subject=subject):
                self.assertEqual(kind_of(facts(msg("m0000001", THEM, ME, ago(days=3), subject=subject))), WAITING)

    def test_updates_dropped_unless_a_known_correspondent(self) -> None:
        updates = facts(msg("m0000001", THEM, ME, ago(days=3), labels=("INBOX", "CATEGORY_UPDATES")))
        self.assertEqual(kind_of(updates), followups.AUTOMATED)
        self.assertEqual(kind_of(updates, known=lambda address: address == "ana@example.org"), WAITING)

    def test_why_a_waiting_thread_is_not_listed(self) -> None:
        self.assertEqual(kind_of(facts(msg("m0000001", THEM, ME, ago(days=3), labels=("CATEGORY_PERSONAL",)))),
                         followups.ARCHIVED)
        self.assertEqual(kind_of(facts(msg("m0000001", THEM, "team@example.org", ago(days=3), cc=ME))),
                         followups.CC_ONLY)
        self.assertEqual(kind_of(facts(msg("m0000001", THEM, "team@example.org", ago(days=3)))), followups.NOT_DIRECT)
        many = ", ".join([ME] + [f"p{n}@example.org" for n in range(5)])
        self.assertEqual(kind_of(facts(msg("m0000001", THEM, many, ago(days=3)))), followups.GROUP)
        self.assertEqual(kind_of(facts(msg("m0000001", THEM, ME, ago(hours=19)))), followups.TOO_NEW)
        self.assertEqual(kind_of(facts(msg("m0000001", THEM, ME, ago(hours=21)))), WAITING)

    def test_why_an_owed_thread_is_not_listed(self) -> None:
        def owed(to: str, at: datetime) -> str:
            return kind_of(facts(msg("m0000001", ME, to, at, labels=("SENT",))))

        self.assertEqual(owed("ana@example.org", ago(days=2)), followups.TOO_NEW)
        self.assertEqual(owed("ana@example.org", ago(days=3, hours=1)), OWED)
        self.assertEqual(owed(ME, ago(days=4)), followups.TO_SELF)
        self.assertEqual(owed("noreply@example.org", ago(days=4)), followups.TO_SELF)
        self.assertEqual(owed(", ".join(f"p{n}@example.org" for n in range(6)), ago(days=4)), followups.GROUP)
        for group in ("team@example.org", "class@example.edu"):
            with self.subTest(group=group):
                self.assertEqual(owed(f"ana@example.org, {group}", ago(days=4)), followups.GROUP)   # R48

    def test_security_senders_and_the_own_domain(self) -> None:
        found = facts(msg("m0000001", "Ana <ana@google.com>", ME, ago(days=3)))
        self.assertEqual(kind_of(found), followups.SENSITIVE)
        self.assertEqual(kind_of(found, own_domains={"google.com"}), WAITING)   # a colleague at a security domain
        self.assertEqual(kind_of(facts(msg("m0000001", "security@example.org", ME, ago(days=3))),
                                 own_domains={"example.org"}), followups.SENSITIVE)

    def test_hidden_rows_and_a_new_deciding_message(self) -> None:
        first = facts(msg("m0000001", THEM, ME, ago(days=3)))
        item = classify(first, own=OWN, now=NOW, settings=SETTINGS)
        hidden = {item.key}
        self.assertEqual(classify(first, own=OWN, now=NOW, settings=SETTINGS, hidden=hidden.__contains__),
                         followups.HIDDEN)
        again = facts(msg("m0000001", THEM, ME, ago(days=3)), msg("m0000002", THEM, ME, ago(days=1)))
        back = classify(again, own=OWN, now=NOW, settings=SETTINGS, hidden=hidden.__contains__)
        self.assertIsInstance(back, FollowupItem)   # something new arrived: another key, the row is back
        self.assertNotEqual(back.key, item.key)

    def test_the_view_orders_oldest_first(self) -> None:
        items = [classify(facts(msg(f"m000000{n}", THEM, ME, ago(days=n + 1), subject=f"Budget numbers {n}"),
                                thread_id=f"thr000000{n}"),
                          own=OWN, now=NOW, settings=SETTINGS) for n in range(1, 4)]
        view = make_view(items)
        self.assertEqual([item.thread_id for item in view.waiting], ["thr0000003", "thr0000002", "thr0000001"])
        self.assertEqual(view.item(items[0].row_id), items[0])
        self.assertNotIn("Ana", repr(view))


class NoiseFilterTests(unittest.TestCase):
    """The owner's live test (2026-12-20): platform notifications, a booking confirmation and a restaurant
    reservation listed twice were in the follow-up list. Headers only; invented names and example domains."""

    def test_a_platform_notification_is_never_a_follow_up(self) -> None:
        for sender, subject in (("Talent Board <messages-noreply@platform.example.com>", "Talent Board sent you a new message"),
                                ("Ana Lima <ana@example.org>", "Talent Board sent you a new message"),   # subject alone
                                ("Talent Board <ana@example.org>", "You have a new message from Ana Lima"),
                                ("Ana Lima <ana@example.org>", "New message from Ana Lima on Talent Board"),
                                ("Ana Lima <ana@example.org>", "Notification: your profile was viewed")):
            with self.subTest(sender=sender, subject=subject):
                found = facts(msg("m0000001", sender, ME, ago(days=3), subject=subject))
                self.assertEqual(kind_of(found), followups.AUTOMATED)

    def test_a_booking_confirmation_is_never_a_follow_up(self) -> None:
        for subject in ("Booking confirmation - flight to Example City", "Your booking is confirmed",
                        "Your reservation at Example Bistro", "Reservation request for 4 on Friday",
                        "Receipt for your payment", "Order #1234 has shipped", "Your order confirmation",
                        "Your itinerary for Example City", "Your ticket for Saturday"):
            with self.subTest(subject=subject):
                theirs = facts(msg("m0000001", "Bookings <hello@restaurant.example.com>", ME, ago(days=3),
                                   subject=subject))
                self.assertEqual(kind_of(theirs), followups.AUTOMATED)
                mine = facts(msg("m0000002", ME, "hello@restaurant.example.com", ago(days=5), labels=("SENT",),
                                 subject=subject))
                self.assertEqual(kind_of(mine), followups.AUTOMATED)      # the owner wrote last: still no row

    def test_a_confirmation_after_the_owners_own_mail_does_not_make_it_waiting(self) -> None:
        mine = msg("m0000001", ME, "ana@example.org", ago(days=6), labels=("SENT",), subject="Lab visit Tuesday")
        confirmation = msg("m0000002", "Ana Lima <ana@example.org>", ME, ago(days=5),
                           subject="Lab visit Tuesday - booking confirmation")
        self.assertEqual(kind_of(facts(mine, confirmation)), followups.AUTOMATED)

    def test_a_person_writing_normally_is_kept(self) -> None:
        for subject in ("Can you confirm Tuesday?", "Re: confirm Tuesday", "Please confirm the room",
                        "Lab order of events", "Room booking", "Re: notes from the meeting",
                        "Interview confirmation", "Re: room reservation for Friday's study group",
                        "Confirmation of your start date", "Receipts from the trip, can you check?"):
            with self.subTest(subject=subject):
                found = facts(msg("m0000001", THEM, ME, ago(days=3), subject=subject))
                self.assertEqual(kind_of(found), WAITING)

    def test_no_reply_senders_and_bulk_headers_are_dropped(self) -> None:
        for sender in ("Shop <no-reply@shop.example.com>", "Shop <no.reply@shop.example.com>",
                       "Shop <messages-noreply@shop.example.com>", "Shop <donotreply@shop.example.com>",
                       "Shop <notifications@shop.example.com>", "Shop <alerts@shop.example.com>",
                       "Shop <bookings@shop.example.com>", "Shop <orders@shop.example.com>"):
            with self.subTest(sender=sender):
                self.assertEqual(kind_of(facts(msg("m0000001", sender, ME, ago(days=3)))), followups.AUTOMATED)
        for headers in ({"List-Unsubscribe": "<mailto:u@example.org>"}, {"List-Id": "<news.example.org>"},
                        {"Precedence": "bulk"}, {"Precedence": "list"}, {"Auto-Submitted": "auto-generated"}):
            with self.subTest(headers=headers):
                self.assertEqual(kind_of(facts(msg("m0000001", THEM, ME, ago(days=3), headers=headers))),
                                 followups.AUTOMATED)


class FoldTests(unittest.TestCase):
    def item(self, thread_id: str, subject: str, *, since_days: float, who: str = "ana@example.org", name: str = "Ana"):
        return FollowupItem(row_id=followups.row_id_of("work", thread_id), key=hide_key("work", thread_id, "m1"),
                            kind=WAITING, alias="work", thread_id=thread_id, last_gmail_id="m1", subject=subject,
                            who=name, who_address=who, since=ago(days=since_days))

    def test_one_row_per_person_and_subject_and_the_newest_wins(self) -> None:
        old = self.item("thr0000001", "Lab visit Tuesday", since_days=9)
        new = self.item("thr0000002", "RE: lab visit tuesday!", since_days=2)         # the same exchange, another thread
        other = self.item("thr0000003", "Lab visit Tuesday", since_days=4, who="ben@example.org", name="Ben")
        different = self.item("thr0000004", "Budget", since_days=5)
        kept, folded = followups.fold_repeats([old, new, other, different])
        self.assertEqual([item.thread_id for item in kept], ["thr0000002", "thr0000003", "thr0000004"])
        self.assertEqual(folded, 1)
        # The same thread twice (a re-fetch next to the scan's row): one row.
        again = followups.fold_repeats([old, old])
        self.assertEqual(len(again[0]), 1)
        self.assertEqual([item.thread_id for item in make_view([old, new, other, different]).waiting],
                         ["thr0000004", "thr0000003", "thr0000002"])

    def test_rows_without_a_subject_only_fold_by_thread(self) -> None:
        a = self.item("thr0000001", "", since_days=3)
        b = self.item("thr0000002", "", since_days=4)
        self.assertEqual(len(followups.fold_repeats([a, b])[0]), 2)

    def test_a_scan_folds_the_same_reservation_thread_listed_twice(self) -> None:
        # Two threads with the same person and subject (the owner's booking thread and the reply thread): one row.
        threads = {}
        for n, days in ((1, 4), (2, 3)):
            thread_id = f"thr000000{n}"
            threads[thread_id] = gmail_meta_thread(thread_id, [msg(f"m000000{n}", THEM, ME, ago(days=days),
                                                                   subject=("Re: " if n == 2 else "") + "Lab visit Tuesday")])
        reader = scan_reader(threads)
        result = MailScanner(sleep=lambda _s: None).scan("work", reader, now=NOW, settings=SETTINGS,
                                                         known=lambda _a: False, hidden=lambda _k: False,
                                                         cancel=threading.Event())
        self.assertEqual([item.thread_id for item in result.items], ["thr0000002"])
        self.assertEqual(result.report.skipped.get(followups.DUPLICATE), 1)
        self.assertEqual((result.report.waiting, result.report.owed), (1, 0))


class WindowTests(unittest.TestCase):
    """"last 3 weeks": a typed question's own window; rows older than the window are never listed."""

    def facts_days(self, days: int, *messages: dict, thread_id: str = "thr0000001") -> ThreadFacts:
        found = facts_from_metadata(gmail_meta_thread(thread_id, messages), "work", now=NOW, days=days)
        assert found is not None
        return found

    def test_a_three_week_window_keeps_18_days_and_drops_60(self) -> None:
        eighteen = msg("m0000001", THEM, ME, ago(days=18), subject="Lab visit")
        sixty = msg("m0000002", "Ben Fu <ben@example.org>", ME, ago(days=60), subject="Old thing")
        for days, expect in ((21, WAITING), (14, followups.TOO_OLD)):
            with self.subTest(window=days):
                found = self.facts_days(21, eighteen)
                result = classify(found, own=OWN, now=NOW, settings=SETTINGS, days=days)
                self.assertEqual(result.kind if isinstance(result, FollowupItem) else result, expect)
        gone = self.facts_days(21, sixty, thread_id="thr0000002")
        self.assertEqual(gone.messages, ())                       # cut at the facts, before anything is kept
        self.assertEqual(classify(gone, own=OWN, now=NOW, settings=SETTINGS, days=21), followups.TOO_OLD)
        even_wider = self.facts_days(90, sixty, thread_id="thr0000002")
        self.assertEqual(classify(even_wider, own=OWN, now=NOW, settings=SETTINGS, days=21), followups.TOO_OLD)
        self.assertEqual(classify(even_wider, own=OWN, now=NOW, settings=SETTINGS, days=90).kind, WAITING)

    def test_the_window_is_capped_at_90_days(self) -> None:
        found = self.facts_days(90, msg("m0000001", THEM, ME, ago(days=100)))
        self.assertEqual(found.messages, ())
        old = self.facts_days(90, msg("m0000001", THEM, ME, ago(days=89), subject="Far back"))
        self.assertEqual(classify(old, own=OWN, now=NOW, settings=SETTINGS, days=500).kind, WAITING)   # 500 -> 90
        self.assertEqual(classify(self.facts_days(90, msg("m0000001", THEM, ME, ago(days=91))), own=OWN, now=NOW,
                                  settings=SETTINGS, days=500), followups.TOO_OLD)

    def test_a_stored_row_older_than_the_window_is_not_shown(self) -> None:
        fresh = FollowupItem(row_id="a" * 16, key="a" * 32, kind=WAITING, alias="work", thread_id="thr0000001",
                             last_gmail_id="m1", subject="Fresh", who="Ana", who_address="ana@example.org",
                             since=ago(days=5))
        stored = FollowupItem(row_id="b" * 16, key="b" * 32, kind=WAITING, alias="work", thread_id="thr0000002",
                              last_gmail_id="m2", subject="Stored long ago", who="Ben", who_address="ben@example.org",
                              since=ago(days=60))
        self.assertEqual(len(make_view([fresh, stored]).waiting), 2)                    # no window given: nothing cut
        view = make_view([fresh, stored], not_before=NOW - timedelta(days=21))
        self.assertEqual([item.thread_id for item in view.waiting], ["thr0000001"])

    def test_cached_rows_age_out_of_the_default_window(self) -> None:
        """The scan's cache keeps headers by historyId; a thread unchanged for 15 days must not stay listed."""
        threads = {"thr0000001": gmail_meta_thread("thr0000001", [msg("m0000001", THEM, ME, ago(days=12),
                                                                      subject="Lab visit")])}
        reader = scan_reader(threads)
        scanner = MailScanner(sleep=lambda _s: None)

        def scan_at(now: datetime):
            return scanner.scan("work", reader, now=now, settings=SETTINGS, known=lambda _a: False,
                                hidden=lambda _k: False, cancel=threading.Event())

        self.assertEqual(len(scan_at(NOW).items), 1)
        later = scan_at(NOW + timedelta(days=3))          # cached (unchanged), now 15 days old
        self.assertEqual((later.report.cached, len(later.items)), (1, 0))
        self.assertEqual(later.report.skipped, {followups.TOO_OLD: 1})

    def test_a_wide_scan_lists_longer_keeps_its_own_cache_and_leaves_the_default_one_alone(self) -> None:
        threads = {"thr0000001": gmail_meta_thread("thr0000001", [msg("m0000001", THEM, ME, ago(days=18),
                                                                      subject="Lab visit")]),
                   "thr0000002": gmail_meta_thread("thr0000002", [msg("m0000002", "Ben Fu <ben@example.org>", ME,
                                                                      ago(days=60), subject="Old thing")])}
        reader = scan_reader(threads)
        scanner = MailScanner(sleep=lambda _s: None)

        def scan_days(days: int | None):
            return scanner.scan("work", reader, now=NOW, settings=SETTINGS, known=lambda _a: False,
                                hidden=lambda _k: False, cancel=threading.Event(), days=days)

        default = scan_days(None)
        self.assertEqual(len(default.items), 0)                                  # 18 days: outside today's 14
        self.assertEqual(scanner.cached("work"), 2)
        wide = scan_days(21)
        self.assertEqual([item.thread_id for item in wide.items], ["thr0000001"])       # 60 days: outside 21
        self.assertEqual(max(days for _label, days, _max in reader.lists), 21)
        self.assertEqual(wide.report.fetched, 2)                                 # the 14-day cache is not reused
        again = scan_days(21)
        self.assertEqual((again.report.fetched, again.report.cached), (0, 2))    # its own cache is
        self.assertEqual([item.thread_id for item in scan_days(None).items], [])  # today's list is as before
        widest = scan_days(500)
        self.assertEqual(max(days for _label, days, _max in reader.lists), 90)
        self.assertEqual(sorted(item.thread_id for item in widest.items), ["thr0000001", "thr0000002"])   # 60 d fits 90


class ParticipantsTests(unittest.TestCase):
    def test_the_index_keeps_people_of_listed_threads_newest_first(self) -> None:
        threads = [facts(msg(f"m000000{n}", THEM, ME, ago(days=n)), thread_id=f"thr000000{n}") for n in range(1, 6)]
        threads.append(facts(msg("m0000009", "news@example.org", ME, ago(days=1),
                                 headers={"List-Id": "<n.example.org>"}), thread_id="thr0000009"))
        index = participants_index(threads, OWN)
        refs = index["ana@example.org"]
        self.assertEqual([ref.thread_id for ref in refs], ["thr0000001", "thr0000002", "thr0000003"])
        self.assertNotIn("news@example.org", index)   # automated mail is no participant
        self.assertNotIn(ME, index)
        self.assertEqual(repr(refs[0]), "ThreadRef(work)")


def scan_reader(threads: dict, *, listing_ends: bool = False, **kwargs) -> FakeScanReader:
    reader = FakeScanReader("work", meta=threads, **kwargs)
    reader.listing_ends = listing_ends
    return reader


class ScannerTests(unittest.TestCase):
    def scan(self, scanner: MailScanner, reader, *, stop_key: str = "|0", cancel=None, settings=SETTINGS,
             hidden=lambda _k: False):
        return scanner.scan("work", reader, now=NOW, settings=settings, known=lambda _a: False, hidden=hidden,
                            cancel=cancel or threading.Event(), stop_key=stop_key)

    def threads(self, count: int, *, start: int = 0, label: str = "INBOX") -> dict:
        found = {}
        for n in range(start, start + count):
            thread_id = f"thr{n:07d}"
            sender, to = (THEM, ME) if label == "INBOX" else (ME, "ana@example.org")
            found[thread_id] = gmail_meta_thread(thread_id, [msg(f"m{n:07d}", sender, to, ago(days=3, hours=n % 20),
                                                                 labels=(label,), subject=f"Budget numbers {n}")])
        return found

    def test_sent_first_and_the_cache_by_history(self) -> None:
        threads = {**self.threads(3), **self.threads(2, start=100, label="SENT")}
        reader = scan_reader(threads, own=("lab@example.org",))
        scanner = MailScanner(sleep=lambda _s: None)
        result = self.scan(scanner, reader)
        self.assertEqual([label for label, _d, _m in reader.lists], ["SENT", "INBOX"])
        self.assertEqual(reader.lists[0][2], 50)                 # a third of 150 for SENT
        self.assertEqual(reader.lists[1][2], 148)                # the rest (unused SENT budget too) for INBOX
        self.assertEqual((result.report.listed, result.report.fetched, result.report.cached), (5, 5, 0))
        self.assertEqual((result.report.waiting, result.report.owed), (3, 2))
        again = self.scan(scanner, reader)
        self.assertEqual((again.report.fetched, again.report.cached), (0, 5))   # unchanged: list pages only
        self.assertEqual(len(reader.gets), 5)
        self.assertEqual(reader.own_calls, 2)
        self.assertNotIn("Ana", repr(result.report))

    def test_a_full_inbox_never_pushes_out_the_owed_threads(self) -> None:
        threads = {**self.threads(200), **self.threads(10, start=500, label="SENT")}
        reader = scan_reader(threads, listing_ends=True)          # (read on: no further comes)
        result = self.scan(MailScanner(sleep=lambda _s: None), reader)
        self.assertEqual(result.report.owed, 10)                 # R14
        self.assertEqual(result.report.listed, 150)

    def test_the_report_says_when_a_list_was_cut_and_it_is_no_error(self) -> None:
        settings = ProductivityConfig(enabled=True, scan_max_threads=20)
        for name, threads, listed, cut in (
                ("the inbox past its share", self.threads(25), 20, True),
                ("exactly the limit", self.threads(20), 20, False),
                ("fewer", self.threads(5), 5, False),
                ("sent alone past its third", self.threads(8, label="SENT"), 6, True),
                ("sent at its third exactly", self.threads(6, label="SENT"), 6, False)):
            with self.subTest(name=name):
                result = self.scan(MailScanner(sleep=lambda _s: None), scan_reader(threads, listing_ends=True),
                                   settings=settings)
                report = result.report
                self.assertEqual((report.listed, report.fetched, report.cut), (listed, listed, cut))
                self.assertEqual((report.partial, report.problem, report.scanned), (False, "", True))
                view = make_view(result.items, reports=(report,))
                self.assertEqual((view.cut_read, view.partial), (listed if cut else 0, False))

    def test_the_live_step_of_a_cut_scan_says_what_its_counts_cover(self) -> None:
        settings = ProductivityConfig(enabled=True, scan_max_threads=20)
        for count, scope in ((25, " in the newest 20 threads listed"), (20, "")):
            with self.subTest(count=count):
                step = mock.Mock()
                MailScanner(sleep=lambda _s: None).scan(
                    "work", scan_reader(self.threads(count), listing_ends=True), now=NOW, settings=settings,
                    known=lambda _a: False,
                    hidden=lambda _k: False, cancel=threading.Event(), step=step)
                fields = dict(call.args for call in step.field.call_args_list)
                self.assertEqual(fields["Kept"], f"20 waiting on you, 0 owed to you{scope}")
                self.assertEqual(step.done.call_args.kwargs["summary"], f"20 waiting, 0 owed{scope}; headers only")

    def test_one_cut_account_cuts_the_view_and_a_plain_list_counts_as_whole(self) -> None:
        cut = followups.ScanReport("work", listed=20, cut=True)
        whole = followups.ScanReport("school", listed=3)
        self.assertEqual(make_view([], reports=(whole, cut)).cut_read, 23)
        self.assertEqual(make_view([], reports=(whole,)).cut_read, 0)

        class PlainReader(FakeScanReader):
            def scan_ids(self, **kwargs):
                return list(super().scan_ids(**kwargs))

        result = self.scan(MailScanner(sleep=lambda _s: None), PlainReader("work", meta=self.threads(200)))
        self.assertEqual((result.report.listed, result.report.cut), (150, False))

    def test_identity_change_clears_but_a_token_refresh_does_not(self) -> None:
        reader = scan_reader(self.threads(2))
        scanner = MailScanner(sleep=lambda _s: None)
        self.scan(scanner, reader)
        self.scan(scanner, reader)   # a token refresh changes nothing the scan keys on
        self.assertEqual(len(reader.gets), 2)
        reader.identity = "100000000000000000999|other@example.edu"
        self.scan(scanner, reader)
        self.assertEqual(len(reader.gets), 4)                    # another Google account: read again

    def test_partial_on_a_rate_limit_and_on_any_other_read_error(self) -> None:
        for error, word in ((MailReadError("slow", status=429), "rate_limit"),
                            (MailReadError("down", status=500), "error"),
                            (MailReadError("refresh", problem=PROBLEM_FAILED), "error")):
            with self.subTest(word=word):
                threads = self.threads(4)
                reader = scan_reader(threads)
                scanner = MailScanner(sleep=lambda _s: None)
                self.scan(scanner, reader)
                reader.meta = {thread_id: dict(data, historyId="999") for thread_id, data in threads.items()}
                reader.errors = {"thr0000002": error}
                with self.assertLogs("briefing_reader.followups", level="INFO") as logs:
                    result = self.scan(scanner, reader)
                self.assertTrue(result.report.partial)
                self.assertEqual(result.report.problem, word)
                self.assertEqual(len(result.items), 4)           # earlier facts plus this partial set
                self.assertFalse(scanner.stopped("work"))
                self.assertIn(f"Follow-ups: work stopped ({word}); partial", "\n".join(logs.output))

    def test_a_refusal_stops_the_account_until_the_sign_in_counter_changes(self) -> None:
        reader = scan_reader(self.threads(2), errors={"list:SENT": MailReadError("no", status=401,
                                                                                  problem=PROBLEM_EXPIRED)})
        scanner = MailScanner(sleep=lambda _s: None)
        first = self.scan(scanner, reader, stop_key="sub|0")
        self.assertEqual(first.report.problem, followups.PROBLEM_REFUSED)
        self.assertTrue(scanner.stopped("work"))
        again = self.scan(scanner, reader, stop_key="sub|0")     # a token refresh: same key, not asked again
        self.assertEqual(again.report.problem, followups.PROBLEM_STOPPED)
        self.assertEqual(len(reader.lists), 1)
        after = self.scan(scanner, reader, stop_key="sub|1")     # a new sign-in for the account
        self.assertEqual(after.report.problem, "")
        self.assertEqual(len(after.items), 2)

    def test_a_refused_own_address_read_stops_the_account_too(self) -> None:
        refusal = MailReadError("no", status=403, problem=PROBLEM_FAILED)
        reader = scan_reader(self.threads(2), errors={"own": refusal})
        scanner = MailScanner(sleep=lambda _s: None)
        with self.assertLogs("briefing_reader.followups", level="INFO"):
            first = self.scan(scanner, reader, stop_key="sub|0")
        self.assertEqual((first.report.problem, first.report.partial), (followups.PROBLEM_REFUSED, True))
        self.assertTrue(scanner.stopped("work"))
        self.assertEqual((reader.lists, reader.gets), ([], []))       # nothing listed after the refusal
        self.assertEqual(self.scan(scanner, reader, stop_key="sub|0").report.problem, followups.PROBLEM_STOPPED)
        self.assertEqual(reader.own_calls, 1)                           # a token refresh never asks again
        self.assertEqual(self.scan(scanner, reader, stop_key="sub|1").report.problem, "")

    def test_unconfirmed_and_unreadable_accounts_are_not_scanned(self) -> None:
        scanner = MailScanner(sleep=lambda _s: None)
        unconfirmed = scan_reader(self.threads(1), confirmed="", problem_word="unconfirmed")
        self.assertEqual(self.scan(scanner, unconfirmed).report.problem, "unconfirmed")
        unreadable = scan_reader(self.threads(1), problem=("signed_out", "Not signed in"))
        self.assertEqual(self.scan(scanner, unreadable).report.problem, "unreadable")
        self.assertEqual(unconfirmed.lists + unreadable.lists, [])

    def test_cancel_between_reads(self) -> None:
        reader = scan_reader(self.threads(5))
        cancel = threading.Event()
        calls = []

        def sleep(_seconds: float) -> None:
            calls.append(1)
            if len(calls) == 2:
                cancel.set()

        result = self.scan(MailScanner(sleep=sleep), reader, cancel=cancel)
        self.assertEqual(len(reader.gets), 2)
        self.assertEqual((result.report.partial, result.report.problem), (True, "cancelled"))

    def test_refetch_one_thread(self) -> None:
        threads = self.threads(1)
        reader = scan_reader(threads)
        scanner = MailScanner(sleep=lambda _s: None)
        self.scan(scanner, reader)
        reader.meta["thr0000000"] = gmail_meta_thread("thr0000000", [
            *threads["thr0000000"]["messages"],
            msg("m9000000", ME, "ana@example.org", ago(hours=1), labels=("SENT",))])
        result = scanner.refetch("work", "thr0000000", reader, now=NOW, settings=SETTINGS, known=lambda _a: False,
                                 hidden=lambda _k: False)
        self.assertEqual(result, followups.TOO_NEW)   # the owner replied: an owed thread, too new to list
        self.assertEqual(scanner.refetch("work", "thr9999999", reader, now=NOW, settings=SETTINGS,
                                         known=lambda _a: False, hidden=lambda _k: False), "gone")

    def test_the_cache_holds_at_most_1200_threads(self) -> None:
        scanner = MailScanner(sleep=lambda _s: None)
        settings = ProductivityConfig(enabled=True, scan_max_threads=300)
        for alias in ("work", "personal", "lab", "school", "volunteer"):   # 1,500 threads
            reader = FakeScanReader(alias, meta=self.threads(300, start=1000 * len(alias)))
            scanner.scan(alias, reader, now=NOW, settings=settings, known=lambda _a: False, hidden=lambda _k: False,
                         cancel=threading.Event())
        self.assertLessEqual(scanner.cached(), followups.CACHE_MAX)

    def test_a_job_error_that_is_not_gmail_raises(self) -> None:
        reader = scan_reader(self.threads(1), errors={"thr0000000": ValueError("zq7subj")})
        with self.assertRaises(ValueError):
            self.scan(MailScanner(sleep=lambda _s: None), reader)


class BatchScanReader(FakeScanReader):
    """FakeScanReader with gmail.GmailReader.thread_metadata_many: ``batch_errors`` thread id -> a list of errors
    given one per batch it is in (then its metadata); every batch's ids are recorded."""

    def __init__(self, *args, batch_errors=None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.batch_errors = {key: list(value) for key, value in (batch_errors or {}).items()}
        self.batches: list[list[str]] = []

    def thread_metadata_many(self, ids):
        self.batches.append(list(ids))
        assert len(ids) <= followups.BATCH_SIZE
        answers = []
        for thread_id in ids:
            waiting = self.batch_errors.get(thread_id)
            if waiting:
                answers.append(waiting.pop(0))
            elif thread_id in self.meta:
                answers.append(self.meta[thread_id])
            else:
                answers.append(MailReadError("Gmail has no such thread", status=404))
        return answers


LIMITED = MailReadError("Gmail is limiting requests right now; try again later", status=429)


class BatchedScanTests(ScannerTests):
    """2026-12-21, real mail: one header read at a time took 85.6 s for 205 threads, a rate limit ended the work
    account's 21-day scan partial, and the 14-day scan's 115 headers were all read again for it."""

    def batch_reader(self, threads: dict, **kwargs) -> BatchScanReader:
        return BatchScanReader("work", meta=threads, **kwargs)

    def scanner(self, sleeps: list | None = None, cancel_after: int = 0, cancel=None) -> MailScanner:
        sleeps = sleeps if sleeps is not None else []

        def sleep(seconds: float) -> None:
            sleeps.append(seconds)
            if cancel_after and len(sleeps) >= cancel_after:
                cancel.set()

        return MailScanner(sleep=sleep)

    def test_twenty_a_request_with_a_pause_between(self) -> None:
        sleeps: list[float] = []
        reader = self.batch_reader(self.threads(45))
        result = self.scan(self.scanner(sleeps), reader, settings=ProductivityConfig(enabled=True, scan_max_threads=300))
        self.assertEqual([len(batch) for batch in reader.batches], [20, 20, 5])
        self.assertEqual(sleeps, [followups.BATCH_PAUSE_S] * 2)
        self.assertEqual(reader.gets, [])                         # never one by one
        self.assertEqual((result.report.listed, result.report.fetched, result.report.partial), (45, 45, False))
        self.assertEqual(result.report.waiting, 45)

    def test_two_hundred_threads_take_far_less_time(self) -> None:
        settings = ProductivityConfig(enabled=True, scan_max_threads=300)
        threads = self.threads(200)
        slow_sleeps: list[float] = []
        self.scan(MailScanner(sleep=slow_sleeps.append), scan_reader(threads), settings=settings)
        old = sum(slow_sleeps) + 200 * 0.32                       # measured: about 0.32 s a read, plus the pauses
        sleeps: list[float] = []
        reader = self.batch_reader(threads)
        self.scan(self.scanner(sleeps), reader, settings=settings)
        new = sum(sleeps) + len(reader.batches) * 0.8             # a batch of 20 answers in well under a second
        self.assertGreater(old, 80)
        self.assertLess(new, 25)

    def test_a_404_in_a_batch_drops_that_thread_only(self) -> None:
        reader = self.batch_reader(self.threads(3))
        reader.batch_errors["thr0000001"] = [MailReadError("Gmail has no such thread", status=404)]
        result = self.scan(self.scanner(), reader)
        self.assertEqual((result.report.fetched, result.report.partial), (2, False))
        self.assertEqual(sorted(item.thread_id for item in result.items), ["thr0000000", "thr0000002"])

    def test_a_rate_limit_waits_and_asks_again_for_the_limited_threads_only(self) -> None:
        sleeps: list[float] = []
        reader = self.batch_reader(self.threads(3))
        reader.batch_errors["thr0000002"] = [LIMITED, MailReadError("Gmail could not be read just now (503)",
                                                                    status=503)]
        result = self.scan(self.scanner(sleeps), reader)
        self.assertEqual(reader.batches[1:], [["thr0000002"], ["thr0000002"]])
        self.assertEqual(sleeps, list(followups.RATE_RETRY_WAITS))
        self.assertEqual((result.report.fetched, result.report.partial, result.report.waiting), (3, False, 3))

    def test_a_rate_limit_that_lasts_ends_the_scan_partial(self) -> None:
        reader = self.batch_reader(self.threads(3))
        reader.batch_errors["thr0000000"] = [LIMITED, LIMITED, LIMITED]
        result = self.scan(self.scanner(), reader)
        self.assertEqual(len(reader.batches), 3)                  # the first try and two more
        self.assertEqual((result.report.partial, result.report.problem), (True, followups.PROBLEM_RATE_LIMIT))
        self.assertEqual(result.report.fetched, 2)

    def test_a_dropped_answer_is_asked_again_and_a_lasting_error_is_not(self) -> None:
        sleeps: list[float] = []
        reader = self.batch_reader(self.threads(3))
        reader.batch_errors["thr0000001"] = [MailNoAnswer("Gmail gave no answer")]
        result = self.scan(self.scanner(sleeps), reader)
        self.assertEqual((sleeps, result.report.fetched, result.report.partial), ([2.0], 3, False))
        sleeps = []
        reader = self.batch_reader(self.threads(3))
        reader.batch_errors["thr0000001"] = [MailReadError("Could not start the Gmail client (OSError)")]
        result = self.scan(self.scanner(sleeps), reader)
        self.assertEqual((sleeps, len(reader.batches)), ([], 1))      # stops at once, as one-by-one reading did
        self.assertEqual((result.report.partial, result.report.problem), (True, followups.PROBLEM_ERROR))

    def test_a_batch_never_asks_for_more_than_gmail_reader_takes(self) -> None:
        self.assertLessEqual(followups.BATCH_SIZE, SCAN_BATCH_MAX)

    def test_a_refusal_is_never_asked_again(self) -> None:
        reader = self.batch_reader(self.threads(3))
        reader.batch_errors["thr0000001"] = [MailReadError("Gmail refused the work account's sign-in", status=401,
                                                           problem=PROBLEM_EXPIRED)]
        scanner = self.scanner()
        result = self.scan(scanner, reader, stop_key="|1")
        self.assertEqual(len(reader.batches), 1)
        self.assertEqual((result.report.partial, result.report.problem), (True, followups.PROBLEM_REFUSED))
        self.assertEqual(self.scan(scanner, reader, stop_key="|1").report.problem, followups.PROBLEM_STOPPED)

    def test_cancel_between_batches_reads_no_more(self) -> None:
        cancel = threading.Event()
        reader = self.batch_reader(self.threads(60))
        result = self.scan(self.scanner(cancel_after=1, cancel=cancel), reader, cancel=cancel,
                           settings=ProductivityConfig(enabled=True, scan_max_threads=300))
        self.assertEqual(len(reader.batches), 1)
        self.assertEqual((result.report.partial, result.report.problem), (True, "cancelled"))

    def test_a_wide_scan_reuses_whole_threads_from_the_14_day_scan(self) -> None:
        threads = self.threads(4)
        threads["thr0000003"] = gmail_meta_thread("thr0000003", [
            msg("m7000001", THEM, ME, ago(days=18), subject="Budget numbers 3"),       # older than 14 days: cut
            msg("m7000002", THEM, ME, ago(days=2), subject="Re: Budget numbers 3")])
        reader = self.batch_reader(threads)
        scanner = self.scanner()
        first = self.scan(scanner, reader)
        self.assertEqual(first.report.fetched, 4)
        wide = scanner.scan("work", reader, now=NOW, settings=SETTINGS, known=lambda _a: False,
                            hidden=lambda _k: False, cancel=threading.Event(), days=21)
        self.assertEqual((wide.report.listed, wide.report.fetched, wide.report.cached), (4, 1, 3))
        self.assertEqual(reader.batches[-1], ["thr0000003"])       # only the thread the 14-day facts were cut from
        self.assertEqual(len(scanner._wide_cache["work"]["thr0000003"][1].messages), 2)   # read whole for 21 days
        self.assertEqual(len(scanner._cache["work"]["thr0000003"][1].messages), 1)        # the 14-day one stays cut
        again = scanner.scan("work", reader, now=NOW, settings=SETTINGS, known=lambda _a: False,
                             hidden=lambda _k: False, cancel=threading.Event(), days=21)
        self.assertEqual((again.report.fetched, again.report.cached), (0, 4))

    def test_the_14_day_cache_never_holds_a_wide_scans_facts(self) -> None:
        threads = {"thr0000009": gmail_meta_thread("thr0000009", [
            msg("m8000001", THEM, ME, ago(days=18), subject="Old budget")])}
        reader = self.batch_reader(threads)
        scanner = self.scanner()
        scanner.scan("work", reader, now=NOW, settings=SETTINGS, known=lambda _a: False, hidden=lambda _k: False,
                     cancel=threading.Event(), days=21)
        self.assertEqual(scanner.cached("work"), 0)
        self.assertTrue(all(message.at >= NOW - timedelta(days=14)
                            for _history, facts in scanner._cache.get("work", {}).values()
                            for message in facts.messages))

    def test_a_cut_thread_says_so_and_a_whole_one_does_not(self) -> None:
        whole = facts_from_metadata(gmail_meta_thread("thr0000001", [msg("m1000001", THEM, ME, ago(days=2))]), "work",
                                    now=NOW, days=14)
        cut = facts_from_metadata(gmail_meta_thread("thr0000002", [msg("m2000001", THEM, ME, ago(days=20)),
                                                                   msg("m3000001", THEM, ME, ago(days=2))]), "work",
                                  now=NOW, days=14)
        self.assertEqual((whole.cut, cut.cut, len(cut.messages)), (False, True, 1))
        self.assertNotIn("Budget", repr(cut))


class ReadOnTests(unittest.TestCase):
    """2026-12-27: a list cut at scan_max_threads is read on in the same scan, up to 300 threads in all."""

    scan = ScannerTests.scan
    threads = ScannerTests.threads

    @staticmethod
    def minute_free() -> "Callable[[], float]":
        """A monotonic clock a minute later at every look: these tests are of reading on, so the minute's header
        reads (HeaderQuotaTests) never hold it back."""
        return itertools.count(0.0, 61.0).__next__

    def scanner(self, sleeps: list | None = None) -> MailScanner:
        return MailScanner(sleep=(sleeps if sleeps is not None else []).append, monotonic=self.minute_free())

    def reader(self, inbox: int, sent: int = 0, **kwargs) -> BatchScanReader:
        threads = {**self.threads(inbox), **self.threads(sent, start=5000, label="SENT")}
        return BatchScanReader("work", meta=threads, **kwargs)

    def reads(self, reader: BatchScanReader) -> list[str]:
        return [thread_id for batch in reader.batches for thread_id in batch]

    def step_scan(self, reader, *, settings=SETTINGS) -> tuple:
        step = mock.Mock()
        result = self.scanner().scan(
            "work", reader, now=NOW, settings=settings, known=lambda _a: False, hidden=lambda _k: False,
            cancel=threading.Event(), step=step)
        return result, dict(call.args for call in step.field.call_args_list), step

    def test_a_whole_list_makes_the_same_calls_as_before(self) -> None:
        sleeps: list[float] = []
        reader = self.reader(100, 50)                             # exactly at the limit: nothing more matched
        result = self.scan(self.scanner(sleeps), reader)
        self.assertEqual(reader.lists, [("SENT", 14, 50), ("INBOX", 14, 100)])
        self.assertEqual(reader.tokens, ["", ""])
        self.assertEqual([len(batch) for batch in reader.batches], [20] * 7 + [10])
        self.assertEqual(sleeps, [followups.BATCH_PAUSE_S] * 7)
        self.assertEqual((result.report.listed, result.report.cut, result.report.partial), (150, False, False))

    def test_a_cut_list_is_read_on_until_it_is_whole(self) -> None:
        sleeps: list[float] = []
        reader = self.reader(180, 70)
        result = self.scan(self.scanner(sleeps), reader)
        self.assertEqual(reader.lists, [("SENT", 14, 50), ("INBOX", 14, 100), ("SENT", 14, 50), ("INBOX", 14, 130)])
        self.assertEqual(reader.tokens, ["", "", "50", "100"])
        self.assertEqual([len(batch) for batch in reader.batches], [20] * 7 + [10] + [20] * 5)
        self.assertEqual(sleeps, [followups.BATCH_PAUSE_S] * 12)  # one between the two passes' batches too
        self.assertEqual(len(set(self.reads(reader))), 250)       # no thread read twice
        report = result.report
        self.assertEqual((report.listed, report.fetched, report.cut, report.partial), (250, 250, False, False))
        self.assertEqual((report.waiting, report.owed), (180, 70))
        self.assertEqual(make_view(result.items, reports=(report,)).cut_read, 0)

    def test_still_cut_at_300(self) -> None:
        reader = self.reader(400, 150)
        with self.assertLogs("briefing_reader.followups", level="INFO") as logs:
            result, fields, step = self.step_scan(reader)
        self.assertEqual(reader.lists, [("SENT", 14, 50), ("INBOX", 14, 100), ("SENT", 14, 50), ("INBOX", 14, 100)])
        report = result.report
        self.assertEqual((report.listed, report.fetched, report.cut, report.partial), (300, 300, True, False))
        self.assertEqual((report.waiting, report.owed), (200, 100))
        self.assertEqual(make_view(result.items, reports=(report,)).cut_read, 300)
        self.assertIn("listed 300, fetched 300, cached 0", "\n".join(logs.output))
        self.assertEqual(fields["Listed"], "SENT 100, INBOX 200 (more matched than were listed)")
        self.assertEqual(fields["Kept"], "200 waiting on you, 100 owed to you in the newest 300 threads listed")
        self.assertTrue(fields["Lists"].endswith(
            "(the rest of 150); if more matched, reads on, up to 300 in all (SENT up to 100)"), fields["Lists"])
        self.assertEqual(step.done.call_args.kwargs["summary"],
                         "200 waiting, 100 owed in the newest 300 threads listed; headers only")

    def test_older_rows_from_reading_on_never_push_out_the_newer_ones(self) -> None:
        def mail(number: int, sender: str, days: float) -> dict:
            return gmail_meta_thread(f"thr{number:07d}", [msg(f"m{number:07d}", sender, ME, ago(days=days),
                                                              subject=f"Budget numbers {number}")])

        threads = {}
        for n in range(300):                              # newest first: 150 threads, then 150 older ones
            waits = n < 15 or 150 <= n < 160
            sender = f"Person {n} <person{n}@example.org>" if waits else "no-reply@example.org"
            threads[f"thr{n:07d}"] = mail(n, sender, (3 if n < 150 else 10) + n / 1000)
        result = self.scan(self.scanner(), BatchScanReader("work", meta=threads))
        self.assertEqual((result.report.listed, result.report.waiting, result.report.cut), (300, 25, False))
        view = make_view(result.items, reports=(result.report,))
        self.assertEqual(sorted(item.thread_id for item in view.waiting),
                         [f"thr{n:07d}" for n in (*range(15), *range(150, 160))])

    def test_a_thread_in_both_passes_is_listed_once_and_read_once(self) -> None:
        threads = self.threads(200)
        threads["thr0009000"] = gmail_meta_thread("thr0009000", [   # in SENT's first list; old for the inbox's
            msg("m9000000", ME, "ana@example.org", ago(days=9), labels=("SENT",)),
            msg("m9000001", THEM, ME, ago(days=8))])
        reader = BatchScanReader("work", meta=threads)
        listing = reader.scan_ids
        answers: list = []

        def scan_ids(**kwargs):
            found = listing(**kwargs)
            if kwargs["label"] == "INBOX" and kwargs.get("page_token"):
                found.append(answers[1][0])                 # the second page gives a first-page thread again
            answers.append(found)
            return found

        reader.scan_ids = scan_ids
        result, fields, _step = self.step_scan(reader)
        self.assertIn("thr0009000", [thread_id for thread_id, _history in answers[0]])      # SENT, first pass
        self.assertNotIn("thr0009000", [thread_id for thread_id, _history in answers[1]])
        self.assertIn("thr0009000", [thread_id for thread_id, _history in answers[2]])      # INBOX, second pass
        read = self.reads(reader)
        self.assertEqual((len(read), len(set(read))), (201, 201))
        self.assertEqual((result.report.listed, result.report.fetched), (201, 201))
        self.assertEqual(fields["Listed"], "SENT 1, INBOX 201")

    def test_the_live_words_say_whether_the_rest_was_not_listed_or_not_read(self) -> None:
        lost = MailReadError("Could not start the Gmail client (OSError)")
        for name, inbox, batch_at, words in (
                ("listed to the end, a read failed", 180, 150, " (more matched than were read)"),
                ("still more to list, a read failed", 400, 150, " (more matched than were listed)"),
                ("listed and read to the end", 180, None, ""),
                ("more than 300", 400, None, " (more matched than were listed)")):
            with self.subTest(name=name):
                order = [thread_id for thread_id, _h in self.reader(inbox).scan_ids(label="INBOX", days=14,
                                                                                    max_threads=inbox)]
                reader = self.reader(inbox, batch_errors={order[batch_at]: [lost]} if batch_at else {})
                result, fields, _step = self.step_scan(reader)
                self.assertEqual(result.report.cut, bool(words))
                self.assertEqual(fields["Listed"], f"SENT 0, INBOX {result.report.listed}{words}")

    def test_a_refusal_in_the_second_pass_stops_the_account(self) -> None:
        for status, problem in ((401, PROBLEM_EXPIRED), (403, PROBLEM_FAILED)):
            for where in ("listing", "headers"):
                with self.subTest(status=status, where=where):
                    refusal = MailReadError("no", status=status, problem=problem)
                    newest = self.reader(180)
                    order = [thread_id for thread_id, _h in newest.scan_ids(label="INBOX", days=14, max_threads=180)]
                    reader = self.reader(180, batch_errors={order[150]: [refusal]} if where == "headers" else {})
                    listing = reader.scan_ids

                    def scan_ids(**kwargs):
                        if where == "listing" and kwargs.get("page_token"):
                            raise refusal
                        return listing(**kwargs)

                    reader.scan_ids = scan_ids
                    scanner = self.scanner()
                    with self.assertLogs("briefing_reader.followups", level="INFO"):
                        first = self.scan(scanner, reader, stop_key="sub|0")
                    self.assertEqual((first.report.problem, first.report.partial, first.report.scanned),
                                     (followups.PROBLEM_REFUSED, True, False))
                    self.assertTrue(scanner.stopped("work"))
                    asked = (len(reader.lists), len(reader.batches))
                    again = self.scan(scanner, reader, stop_key="sub|0")
                    self.assertEqual(again.report.problem, followups.PROBLEM_STOPPED)
                    self.assertEqual((len(reader.lists), len(reader.batches)), asked)

    def test_only_the_cut_label_is_listed_further(self) -> None:
        for name, inbox, sent, onward, counts in (
                ("the inbox", 200, 10, ("INBOX", 14, 150), "SENT 10, INBOX 200"),
                ("sent", 20, 80, ("SENT", 14, 50), "SENT 80, INBOX 20")):
            with self.subTest(name=name):
                reader = self.reader(inbox, sent)
                result, fields, _step = self.step_scan(reader)
                self.assertEqual(reader.lists[2:], [onward])
                self.assertEqual(fields["Listed"], counts)
                self.assertEqual((result.report.listed, result.report.fetched, result.report.cut),
                                 (inbox + sent, inbox + sent, False))

    def test_a_full_inbox_still_leaves_the_owed_threads(self) -> None:
        result = self.scan(self.scanner(), self.reader(400, 10))
        self.assertEqual((result.report.listed, result.report.owed, result.report.cut), (300, 10, True))

    def test_150_in_config_and_any_value_under_300_read_on_and_300_has_no_second_pass(self) -> None:
        for budget, inbox, lists, listed, cut in ((150, 180, 4, 250, False), (100, 180, 4, 250, False),
                                                  (299, 250, 3, 300, True), (300, 180, 2, 250, False)):
            with self.subTest(budget=budget):
                reader = self.reader(inbox, 70)
                result = self.scan(self.scanner(), reader,
                                   settings=ProductivityConfig(enabled=True, scan_max_threads=budget))
                self.assertEqual((len(reader.lists), result.report.listed, result.report.cut), (lists, listed, cut))
        reader = self.reader(400, 150)
        result, fields, _step = self.step_scan(reader, settings=ProductivityConfig(enabled=True, scan_max_threads=300))
        self.assertEqual(reader.lists, [("SENT", 14, 100), ("INBOX", 14, 200)])
        self.assertEqual((result.report.listed, result.report.cut), (300, True))
        self.assertTrue(fields["Lists"].endswith("(the rest of 300)"), fields["Lists"])

    def test_150_written_in_the_config_file_reads_on(self) -> None:
        from briefing_reader.config import load_config

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "config.toml").write_text("[productivity]\nscan_max_threads = 150\n", encoding="utf-8")
            config = load_config(root, environ={"NOTION_TOKEN": "", "LOCALAPPDATA": str(root / "local")})
        result = self.scan(self.scanner(), self.reader(180, 70), settings=config.productivity)
        self.assertEqual((result.report.listed, result.report.cut), (250, False))

    def test_a_slowed_or_failed_second_listing_keeps_the_first_rows(self) -> None:
        for error, word in ((MailReadError("slow", status=429), followups.PROBLEM_RATE_LIMIT),
                            (MailReadError("down", status=500), followups.PROBLEM_ERROR)):
            for label in ("SENT", "INBOX"):
                with self.subTest(word=word, label=label):
                    reader = self.reader(180, 70)
                    listing = reader.scan_ids

                    def scan_ids(**kwargs):
                        if kwargs.get("page_token") and kwargs["label"] == label:
                            raise error
                        return listing(**kwargs)

                    reader.scan_ids = scan_ids
                    with self.assertLogs("briefing_reader.followups", level="INFO"):
                        result = self.scan(self.scanner(), reader)
                    report = result.report
                    self.assertEqual((report.partial, report.problem, report.cut), (True, word, True))
                    self.assertEqual((report.fetched, report.waiting, report.owed), (150, 100, 50))
                    self.assertEqual(len(reader.batches), 8)      # nothing asked after the failure

    def test_a_slowed_or_failed_second_header_read_keeps_the_first_rows(self) -> None:
        for errors, word in (([LIMITED] * 3, followups.PROBLEM_RATE_LIMIT),
                             ([MailReadError("Could not start the Gmail client (OSError)")], followups.PROBLEM_ERROR)):
            with self.subTest(word=word):
                newest = self.reader(180)                         # the first thread of the second pass
                order = [thread_id for thread_id, _history in newest.scan_ids(label="INBOX", days=14, max_threads=180)]
                reader = self.reader(180, batch_errors={order[150]: errors})
                with self.assertLogs("briefing_reader.followups", level="INFO"):
                    result = self.scan(self.scanner(), reader)
                report = result.report
                self.assertEqual((report.partial, report.problem, report.cut), (True, word, True))
                self.assertEqual(report.listed, 180)
                self.assertGreaterEqual(report.fetched, 150)
                self.assertTrue(set(order[:150]) <= {item.thread_id for item in result.items})
                self.assertNotIn(order[150], {item.thread_id for item in result.items})

    def test_cancel_between_the_passes(self) -> None:
        cancel = threading.Event()
        reader = self.reader(180)                                  # 150 first: 8 batches
        many = reader.thread_metadata_many

        def read(ids):
            answers = many(ids)
            if len(reader.batches) == 8:
                cancel.set()
            return answers

        reader.thread_metadata_many = read
        result = self.scan(self.scanner(), reader, cancel=cancel)
        self.assertEqual((len(reader.lists), len(reader.batches)), (2, 8))
        report = result.report
        self.assertEqual((report.partial, report.problem, report.cut, report.waiting),
                         (True, followups.PROBLEM_CANCELLED, True, 150))

    def test_cancel_during_the_second_pass(self) -> None:
        for after, lists, batches in ((("SENT",), 3, 8), (("INBOX",), 4, 8), ((), 4, 9)):
            with self.subTest(after=after):
                cancel = threading.Event()
                reader = self.reader(180, 70)
                listing, many = reader.scan_ids, reader.thread_metadata_many

                def scan_ids(**kwargs):
                    found = listing(**kwargs)
                    if kwargs.get("page_token") and kwargs["label"] in after:
                        cancel.set()
                    return found

                def read(ids):
                    answers = many(ids)
                    if not after and len(reader.batches) == 9:
                        cancel.set()
                    return answers

                reader.scan_ids, reader.thread_metadata_many = scan_ids, read
                result = self.scan(self.scanner(), reader, cancel=cancel)
                self.assertEqual((len(reader.lists), len(reader.batches)), (lists, batches))
                self.assertEqual((result.report.partial, result.report.problem, result.report.cut),
                                 (True, followups.PROBLEM_CANCELLED, True))

    def test_a_second_unchanged_scan_reads_no_headers(self) -> None:
        reader = self.reader(180, 70)
        sleeps: list[float] = []
        scanner = self.scanner(sleeps)
        self.scan(scanner, reader)
        sleeps.clear()
        reader.batches.clear()
        again = self.scan(scanner, reader)
        self.assertEqual((again.report.fetched, again.report.cached, again.report.cut), (0, 250, False))
        self.assertEqual((reader.batches, sleeps), ([], []))

    def test_four_accounts_of_300_stay_cached(self) -> None:
        scanner = self.scanner()
        readers = {alias: self.reader(400, 150) for alias in ("work", "school", "lab", "personal")}
        for fetched in (300, 0):                                   # the second round: nothing changed
            for alias, reader in readers.items():
                report = scanner.scan(alias, reader, now=NOW, settings=SETTINGS, known=lambda _a: False,
                                      hidden=lambda _k: False, cancel=threading.Event()).report
                self.assertEqual((report.listed, report.fetched, report.cached), (300, fetched, 300 - fetched))
        self.assertEqual([scanner.cached(alias) for alias in readers], [300] * 4)
        self.assertEqual(scanner.cached(), followups.CACHE_MAX)

    def test_a_wider_window_reads_on_too_while_its_limit_is_under_300(self) -> None:
        reader = self.reader(280)
        scanner = self.scanner()
        report = scanner.scan("work", reader, now=NOW, settings=SETTINGS, known=lambda _a: False,
                              hidden=lambda _k: False, cancel=threading.Event(), days=21).report
        self.assertEqual(reader.lists, [("SENT", 21, 75), ("INBOX", 21, 225), ("INBOX", 21, 75)])
        self.assertEqual((report.listed, report.fetched, report.cut), (280, 280, False))


class HeaderQuotaTests(unittest.TestCase):
    """2026-12-28, live: threads.get costs 40 of 6,000 units a minute, so about 150 header reads a minute; reading on
    past that was refused and the list stayed partial for 30 minutes."""

    threads = ScannerTests.threads

    def setUp(self) -> None:
        self.time = 1000.0
        self.sleeps: list[float] = []
        self.scanner = MailScanner(sleep=self.sleep, monotonic=lambda: self.time)

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.time += seconds

    def reader(self, inbox: int, sent: int = 0) -> QuotaScanReader:
        threads = {**self.threads(inbox), **self.threads(sent, start=5000, label="SENT")}
        return QuotaScanReader("work", meta=threads, clock=lambda: self.time)

    def scan(self, reader, *, days: int | None = None, cancel=None):
        return self.scanner.scan("work", reader, now=NOW, settings=SETTINGS, known=lambda _a: False,
                                 hidden=lambda _k: False, cancel=cancel or threading.Event(), days=days)

    def test_the_read_on_waits_for_a_later_scan_when_the_minute_is_used_up(self) -> None:
        for inbox, sent in ((150, 50), (210, 90)):
            with self.subTest(total=inbox + sent):
                self.setUp()
                reader = self.reader(inbox, sent)
                first = self.scan(reader).report
                self.assertEqual((first.listed, first.fetched, first.cut, first.more), (150, 150, True, True))
                self.assertEqual((first.partial, first.problem), (False, ""))     # Gmail refused nothing
                self.assertEqual(make_view((), reports=(first,)).cut_read, 150)
                self.assertFalse(make_view((), reports=(first,)).incomplete)
                self.assertEqual(self.sleeps, [followups.BATCH_PAUSE_S] * 7)      # as quickly as before
                self.time += 65
                rest = self.scan(reader).report
                self.assertEqual((rest.listed, rest.fetched, rest.cached, rest.cut, rest.more),
                                 (inbox + sent, inbox + sent - 150, 150, False, False))
                self.assertEqual(reader.refused, 0)
                self.assertEqual((len(reader.read), len(set(reader.read))), (inbox + sent,) * 2)

    def test_a_read_on_that_fits_the_minute_is_read_in_the_same_scan(self) -> None:
        reader = self.reader(130, 10)                       # 110 first: 100 of the inbox and the 10 sent
        report = self.scan(reader).report
        self.assertEqual((report.listed, report.fetched, report.cut, report.more), (140, 140, False, False))

    def test_a_held_read_on_keeps_what_was_read_before(self) -> None:
        reader = self.reader(250)
        self.scan(reader)
        self.time += 65
        self.assertEqual(self.scan(reader).report.fetched, 100)
        for thread_id, data in self.threads(160, start=7000).items():     # 160 newer ones arrive
            data["messages"][0]["internalDate"] = str(int(NOW.timestamp() * 1000))
            reader.meta[thread_id] = data
        self.time += 1800
        held = self.scan(reader).report
        self.assertEqual((held.fetched, held.more), (150, True))
        self.time += 65
        rest = self.scan(reader).report
        self.assertEqual((rest.fetched, rest.more), (10, False))          # nothing of the old ones again
        self.assertEqual((reader.refused, len(set(reader.read))), (0, len(reader.read)))

    def test_a_refetch_counts_as_a_header_read(self) -> None:
        reader = self.reader(250)
        self.scan(reader)
        self.time += 65
        self.scan(reader)
        self.time += 65
        for n in range(51):
            self.scanner.refetch("work", f"thr{n:07d}", reader, now=NOW, settings=SETTINGS, known=lambda _a: False,
                                 hidden=lambda _k: False)
        order = [thread_id for thread_id, _h in reader.scan_ids(label="INBOX", days=14, max_threads=250)]
        for thread_id in order[150:]:                        # the read-on's hundred have changed
            reader.meta[thread_id] = {**reader.meta[thread_id], "historyId": "999999"}
        report = self.scan(reader).report                    # 51 + 100 would be 151
        self.assertEqual((report.fetched, report.more, reader.refused), (0, True, 0))

    def test_a_wide_scan_waits_inside_for_the_minute(self) -> None:
        for inbox, sent in ((150, 50), (210, 90)):
            with self.subTest(total=inbox + sent):
                self.setUp()
                reader = self.reader(inbox, sent)
                report = self.scan(reader, days=21).report
                self.assertEqual((report.listed, report.fetched, report.cut, report.partial, report.more),
                                 (inbox + sent, inbox + sent, False, False, False))
                self.assertEqual(reader.refused, 0)
                self.assertEqual((len(reader.read), len(set(reader.read))), (inbox + sent,) * 2)
                self.assertLessEqual(max(self.sleeps), 1.0)          # short steps: a cancel is seen soon
                self.assertLess(sum(self.sleeps), 2 * followups.QUOTA_WAIT_MAX_S)

    def test_cancel_during_a_wide_scan_s_wait(self) -> None:
        reader = self.reader(200)
        cancel = threading.Event()
        waited: list[float] = []

        def sleep(seconds: float) -> None:
            self.sleep(seconds)
            if len(reader.asked) == 140:                     # the next 20 do not fit: the pause, then the wait
                waited.append(seconds)
                if len(waited) == 6:
                    cancel.set()

        self.scanner._sleep = sleep
        report = self.scan(reader, days=21, cancel=cancel).report
        self.assertEqual((report.partial, report.problem), (True, followups.PROBLEM_CANCELLED))
        self.assertEqual((len(reader.asked), len(waited), reader.refused), (140, 6, 0))
        self.assertEqual(report.fetched, 140)

    def test_a_wait_ends_even_if_the_clock_does_not_move(self) -> None:
        reader = self.reader(200)
        self.scanner._sleep = self.sleeps.append
        report = self.scan(reader, days=21).report
        self.assertEqual((report.partial, report.problem), (True, followups.PROBLEM_RATE_LIMIT))
        self.assertLess(len(self.sleeps), 4 * int(followups.QUOTA_WAIT_MAX_S))


class HiddenStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / followups.FOLLOWUPS_FILE
        self.now = NOW

    def store(self) -> HiddenStore:
        return HiddenStore(self.path, clock=lambda: self.now)

    def test_hide_for_days_until_new_and_unhide(self) -> None:
        store = self.store()
        days, new = hide_key("work", "thr0000001", "m1"), hide_key("work", "thr0000002", "m2")
        self.assertTrue(store.hide(days, until=NOW + timedelta(days=3)))
        self.assertTrue(store.hide(new, until=None))
        self.assertTrue(store.hidden(days, NOW) and store.hidden(new, NOW + timedelta(days=20)))
        self.assertFalse(store.hidden(days, NOW + timedelta(days=4)))
        data = json.loads(self.path.read_text(encoding="ascii"))
        self.assertEqual(set(data), {"version", "hidden"})
        self.assertEqual(set(data["hidden"]), {days, new})
        self.assertNotIn("thr0000001", self.path.read_text(encoding="ascii"))
        self.assertTrue(self.store().hidden(new, NOW))   # read back from the file
        self.assertTrue(store.unhide(new))
        self.assertFalse(store.hidden(new, NOW))
        self.assertFalse(store.hide("not a key", until=None))

    def test_prune_and_corrupt(self) -> None:
        store = self.store()
        key = hide_key("work", "thr0000001", "m1")
        store.hide(key, until=None)
        self.now = NOW + timedelta(days=31)
        store.hide(hide_key("work", "thr0000002", "m2"), until=None)
        self.assertFalse(store.hidden(key, self.now))            # older than 30 days: pruned
        self.path.write_text("{not json", encoding="ascii")
        with self.assertLogs("briefing_reader.followups", level="WARNING"):
            self.assertEqual(len(self.store()), 0)               # corrupt: empty (rows come back)


class FollowupsCheckTests(unittest.TestCase):
    def test_the_command_line_check_of_a_cut_list_says_what_its_counts_cover(self) -> None:
        import io
        from types import SimpleNamespace

        from briefing_reader.ask import commands
        from briefing_reader.config import load_config

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "config.toml").write_text("[ask]\nenabled = true\n[productivity]\nscan_max_threads = 20\n",
                                              encoding="utf-8")
            config = load_config(root, environ={"NOTION_TOKEN": "", "LOCALAPPDATA": str(root / "local")})
            threads = {f"thr{n:07d}": gmail_meta_thread(f"thr{n:07d}", [
                msg(f"m{n:07d}", THEM, ME, ago(days=3, hours=n % 20), subject=f"Budget numbers {n}")])
                for n in range(25)}
            out = io.StringIO()
            reader = FakeScanReader("work", meta=threads, confirmed=ME)
            reader.listing_ends = True          # reading on finds no further: the list stays cut
            commands.followups_check(config, out, sources=SimpleNamespace(readers={"work": reader}), now=NOW)
        self.assertIn("20 waiting on you, 0 owed to you in the newest 20 threads listed; skipped: ", out.getvalue())

    def test_the_command_line_check_prints_counts_only(self) -> None:
        """--followups-check: one scan per account, counts only (never a subject, a name or an id)."""
        import io
        from types import SimpleNamespace

        from briefing_reader.ask import commands
        from briefing_reader.config import load_config

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "config.toml").write_text("[ask]\nenabled = true\n", encoding="utf-8")
            config = load_config(root, environ={"NOTION_TOKEN": "", "LOCALAPPDATA": str(root / "local")})
            threads = {"thr0000001": gmail_meta_thread("thr0000001", [
                msg("m0000001", "Zq7 Name <zq7@example.org>", ME, ago(days=3), subject="Zq7subj")])}
            reader = FakeScanReader("work", meta=threads, confirmed=ME)
            unconfirmed = FakeScanReader("personal", meta={}, confirmed="", problem_word="unconfirmed")
            out = io.StringIO()
            code = commands.followups_check(config, out, sources=SimpleNamespace(
                readers={"work": reader, "personal": unconfirmed}), now=NOW)
        text = out.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("  work: listed 1, read 1 header set(s); 1 waiting on you, 0 owed to you; skipped: none", text)
        self.assertIn("  personal: not scanned: the Google account is not confirmed yet", text)
        for secret in ("zq7", "Zq7", "thr0000001", "m0000001", ME):
            self.assertNotIn(secret, text)


if __name__ == "__main__":
    unittest.main()
