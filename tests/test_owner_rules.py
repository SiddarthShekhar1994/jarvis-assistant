"""Teach by correcting (chief of staff part E1 + E2): owner_rules.py, the rule route, the "Got it" line with Undo, the
"Why? I'll remember" field of a declined card, "Your rules" on Approvals, and where the rules are obeyed.

Covered, without Qt: ``parse`` (each shape, the refused widening sentences, None for everything that is no rule, the same
answer every time and no model or network); the store (a file that round-trips, is LF and ascii and holds no log line of
the sentence; a corrupt or foreign file is empty; dedupe, remove, restore); the questions (a calendar window with days,
hours and all-day events; a sender by address, domain or a word of its name; a "don't suggest" title); calendar_auto's
``blocked_by`` and trust's ``rule_blocks`` / ``rule_stops``; the route. With the app (AppHarness, Qt offscreen, fakes only):
the typed sentence is kept and said back with Undo (24 hours), a refusal keeps nothing, the field under a declined card
(Enter keeps a rule or a note, Esc and an empty Enter do nothing, the decline stays), Remove on the list, a card a calendar
rule blocks that waits with the rule's line (also under an allowance), and a card a "don't suggest" rule leaves out. Every
name, address and sentence is invented.
"""

from __future__ import annotations

import json
import logging
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from briefing_reader import actions, approvals_view, calendar_auto, hud, owner_rules, trust, ui
from briefing_reader.actions import MODE_STANDING_AGENT, SOURCE_BRIEFING, SOURCE_STANDING
from briefing_reader.ask.routes import ROUTE_NONE, ROUTE_RULE, RouteFlags, route
from briefing_reader.memory import SOURCE_RULE
from tests.test_calendar_auto import RSVP_NO, TODO_BLOCK, AutoCase, card_of
from tests.test_trust import TRUST_ON, TrustCase, standing
from tests.ui_fakes import B_CALENDAR, AppHarness, fonts, settle

_app: QApplication | None = None
MEMORY_ON = "\n[productivity]\nenabled = true\n"
RULES_ON = "\n[autonomy]\ncalendar = true\nrsvp = true\n"


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_owner_rules", "-platform", "offscreen"])
    fonts()


def rule(sentence: str) -> owner_rules.Rule:
    found = owner_rules.parse(sentence)
    assert isinstance(found, owner_rules.Rule), sentence
    return found


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 10, day, hour, minute)          # Oct 4 2026 is a Sunday


# --------------------------------------------------------------------------
class ParseTests(unittest.TestCase):
    def test_a_calendar_window_of_the_day(self) -> None:
        mornings = rule("never book my mornings")
        self.assertEqual((mornings.shape, mornings.days, mornings.start, mornings.end), ("calendar", (), 0, 720))
        self.assertEqual(mornings.said, "I won't put anything on your calendar before 12 PM.")
        self.assertEqual(mornings.short, "nothing on your calendar before 12 PM")
        evenings = rule("Never schedule anything in my evenings.")
        self.assertEqual((evenings.start, evenings.end), (1080, 1440))
        self.assertEqual(evenings.said, "I won't put anything on your calendar after 6 PM.")
        self.assertEqual(rule("never put anything on my calendar before 10").said,
                         "I won't put anything on your calendar before 10 AM.")
        self.assertEqual(rule("don't put anything on my calendar after 6 pm").end, 1440)
        self.assertEqual(rule("never book anything before 9:30 am").said,
                         "I won't put anything on your calendar before 9:30 AM.")
        self.assertEqual(rule("never book before noon").end, 720)

    def test_days_alone_and_with_a_time_of_day(self) -> None:
        weekend = rule("never book anything on weekends")
        self.assertEqual((weekend.days, weekend.start, weekend.end), ((5, 6), 0, 1440))
        self.assertEqual(weekend.said, "I won't put anything on your calendar on weekends.")
        fridays = rule("never put anything on my calendar on Fridays")
        self.assertEqual((fridays.days, fridays.said),
                         ((4,), "I won't put anything on your calendar on Fridays."))
        both = rule("never schedule meetings on Friday mornings")
        self.assertEqual((both.days, both.start, both.end), ((4,), 0, 720))
        self.assertEqual(both.said, "I won't put anything on your calendar on Fridays before 12 PM.")
        self.assertEqual(rule("do not book me on Mondays and Fridays").days, (0, 4))

    def test_keep_file_and_urgent_senders(self) -> None:
        keep = rule("never file mail from my landlord")
        self.assertEqual((keep.shape, keep.who, keep.how), ("keep", "landlord", "name"))
        self.assertEqual(keep.said, "I'll never file mail from my landlord.")
        self.assertEqual(rule("never archive mail from billing@shop.example").how, "address")
        filed = rule("always file mail from Shopfast")
        self.assertEqual((filed.shape, filed.who, filed.how), ("file", "shopfast", "name"))
        self.assertEqual(rule("always archive emails from deals.example").how, "domain")
        urgent = rule("anything from my advisor is urgent")
        self.assertEqual((urgent.shape, urgent.who), ("urgent", "advisor"))
        self.assertEqual(rule("always flag Priya").shape, "urgent")
        self.assertEqual(rule("always flag mail from priya@school.example").how, "address")

    def test_stop_suggesting(self) -> None:
        stop = rule("don't suggest gym blocks")
        self.assertEqual((stop.shape, stop.who), ("stop", "gym blocks"))
        self.assertEqual(stop.said, "I won't suggest gym blocks any more.")
        self.assertEqual(rule("Stop suggesting study blocks.").who, "study blocks")
        self.assertEqual(rule("do not suggest gym blocks to me").who, "gym blocks")
        for vague in ("don't suggest that", "stop suggesting anything", "don't suggest x"):
            self.assertIsNone(owner_rules.parse(vague), vague)

    def test_a_sentence_that_would_widen_what_reaches_people_is_refused(self) -> None:
        for sentence in ("always reply yes to Sam", "automatically accept invites from Sam", "auto-send my replies",
                         "always send the weekly update", "always RSVP yes", "always unsubscribe me from newsletters",
                         "from now on, delete mail from Shopfast automatically and always pay the invoice",
                         "always share my notes with Ana", "always cancel the Friday meeting",
                         "never ask me before you send mail", "Jarvis, always invite Sam to my meetings"):
            with self.subTest(sentence=sentence):
                found = owner_rules.parse(sentence)
                self.assertIsInstance(found, owner_rules.Refusal)
                self.assertEqual(found.text, "That reaches other people, so it stays your click.")

    def test_everything_else_is_no_rule(self) -> None:
        for sentence in ("never mind", "always on time?", "don't forget to email Sam", "never book a table for dinner",
                         "what is on my calendar", "always file mail from everyone", "never book my mornings?",
                         "", "   ", "never", "don't add milk to my shopping list", "never book Fridays and mornings now",
                         "never put anything on my calendar between 9 and 5", "remember that I never book mornings",
                         "never book my mornings or my evenings"):
            with self.subTest(sentence=sentence):
                self.assertIsNone(owner_rules.parse(sentence))
        self.assertIsNone(owner_rules.parse(None))
        self.assertIsNone(owner_rules.parse("never book " + "very " * 80 + "early"))

    def test_the_same_words_give_the_same_rule_every_time(self) -> None:
        one, two = rule("never book my mornings"), rule("never book my mornings")
        self.assertEqual(one.key, two.key)
        self.assertNotEqual(one.id, two.id)

    def test_the_repr_never_holds_the_words(self) -> None:
        for sentence in ("never file mail from my landlord", "don't suggest gym blocks"):
            self.assertNotIn("landlord", repr(rule(sentence)))
            self.assertNotIn("gym", repr(rule(sentence)))
        self.assertEqual(repr(owner_rules.Refusal()), "Refusal()")


# --------------------------------------------------------------------------
class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.store = owner_rules.Store(self.dir)

    def test_the_file_round_trips_and_is_lf_ascii_version_1(self) -> None:
        added = [self.store.add(rule(text)) for text in ("never book my mornings", "always file mail from Shopfast",
                                                         "don't suggest gym blocks", "never book anything on weekends")]
        raw = (self.dir / owner_rules.FILE).read_bytes()
        self.assertNotIn(b"\r", raw)
        raw.decode("ascii")
        self.assertEqual(json.loads(raw)["version"], 1)
        again = owner_rules.Store(self.dir)
        self.assertEqual([r.key for r in again.rules()], [r.key for r in added])
        self.assertEqual([r.said for r in again.rules()], [r.said for r in added])

    def test_a_missing_corrupt_or_foreign_file_is_empty(self) -> None:
        self.assertEqual(self.store.rules(), ())
        path = self.dir / owner_rules.FILE
        for body in (b"{not json", b'{"version": 2, "rules": []}', b'["x"]', b'{"version": 1, "rules": 5}', b"\xff\xfe"):
            with self.subTest(body=body):
                path.write_bytes(body)
                self.assertEqual(owner_rules.Store(self.dir).rules(), ())

    def test_entries_that_are_not_rules_are_left_out(self) -> None:
        good = {"id": "r1", "shape": "calendar", "days": [5, 6], "start": 0, "end": 1440, "who": "", "how": "",
                "label": ""}
        items = [good, {"id": "r2", "shape": "nonsense"}, {"id": "bad id!", "shape": "stop", "who": "x y"},
                 {"id": "r3", "shape": "calendar", "days": [], "start": 0, "end": 1440},     # would block everything
                 {"id": "r4", "shape": "file", "who": "shop", "how": "weird"}, "text", None,
                 {"id": "r5", "shape": "stop", "who": "gym blocks"}]
        (self.dir / owner_rules.FILE).write_text(json.dumps({"version": 1, "rules": items}), encoding="ascii")
        self.assertEqual([r.id for r in owner_rules.Store(self.dir).rules()], ["r1", "r5"])

    def test_add_dedupes_and_remove_and_restore_work(self) -> None:
        first = self.store.add(rule("never book my mornings"))
        same = self.store.add(rule("don't schedule anything before noon"))
        self.assertEqual(same.id, first.id)                       # the stored rule comes back
        self.assertEqual(len(self.store), 1)
        removed = self.store.remove(first.id)
        self.assertEqual(removed, first)
        self.assertIsNone(self.store.remove(first.id))
        self.assertEqual(self.store.rules(), ())
        self.assertTrue(self.store.restore(removed))
        self.assertFalse(self.store.restore(removed))             # there already
        self.assertEqual(owner_rules.Store(self.dir).rules(), (first,))

    def test_the_list_is_capped(self) -> None:
        for number in range(owner_rules.MAX_RULES):
            self.assertIsNotNone(self.store.add(owner_rules.Rule(f"r{number}", "stop", who=f"word{number} x")))
        self.assertIsNone(self.store.add(rule("never book my mornings")))
        self.assertFalse(self.store.restore(rule("never book my evenings")))

    def test_logs_hold_ids_and_shapes_but_never_the_words(self) -> None:
        with self.assertLogs(owner_rules.logger, level=logging.INFO) as captured:
            added = self.store.add(rule("never file mail from my landlord"))
            self.store.remove(added.id)
        text = "\n".join(captured.output)
        self.assertIn(added.id, text)
        self.assertIn("keep", text)
        self.assertNotIn("landlord", text)

    def test_a_calendar_window_by_hour(self) -> None:
        self.store.add(rule("never book my mornings"))                        # before 12 PM
        self.assertIsNotNone(self.store.blocks_calendar(at(6, 9), at(6, 10)))
        self.assertIsNotNone(self.store.blocks_calendar(at(6, 11, 30), at(6, 12, 30)))     # runs into it
        self.assertIsNone(self.store.blocks_calendar(at(6, 12), at(6, 13)))
        self.assertIsNone(self.store.blocks_calendar(at(6, 15), at(6, 16)))
        self.assertIsNotNone(self.store.blocks_calendar(at(6, 0), None))                   # no end: the minute it starts
        self.assertIsNone(self.store.blocks_calendar(at(6, 12), None))

    def test_an_evening_rule_and_an_event_across_midnight(self) -> None:
        self.store.add(rule("never book my evenings"))                        # after 6 PM
        self.assertIsNone(self.store.blocks_calendar(at(6, 17), at(6, 18)))
        self.assertIsNotNone(self.store.blocks_calendar(at(6, 17, 30), at(6, 18, 30)))
        self.assertIsNotNone(self.store.blocks_calendar(at(6, 23), at(7, 1)))
        self.assertIsNone(self.store.blocks_calendar(at(6, 12), at(6, 13)))

    def test_a_day_rule_and_a_day_with_a_time(self) -> None:
        self.store.add(rule("never book anything on weekends"))
        self.assertIsNotNone(self.store.blocks_calendar(at(4, 10), at(4, 11)))            # Sunday
        self.assertIsNotNone(self.store.blocks_calendar(at(10, 10), at(10, 11)))          # Saturday
        self.assertIsNone(self.store.blocks_calendar(at(6, 10), at(6, 11)))               # Tuesday
        self.assertIsNotNone(self.store.blocks_calendar(at(9, 23), at(10, 1)))            # Friday into Saturday
        self.store.add(rule("never schedule anything on Friday mornings"))
        self.assertIsNotNone(self.store.blocks_calendar(at(9, 8), at(9, 9)))
        self.assertIsNone(self.store.blocks_calendar(at(9, 13), at(9, 14)))
        self.assertIsNone(self.store.blocks_calendar(at(8, 8), at(8, 9)))

    def test_a_timezone_does_not_move_the_wall_time(self) -> None:
        from datetime import timezone

        self.store.add(rule("never book my mornings"))
        zone = timezone(timedelta(hours=-7))
        self.assertIsNotNone(self.store.blocks_calendar(at(6, 9).replace(tzinfo=zone), at(6, 10).replace(tzinfo=zone)))
        self.assertIsNone(self.store.blocks_calendar(at(6, 13).replace(tzinfo=zone), at(6, 14).replace(tzinfo=zone)))

    def test_all_day_events_are_stopped_only_by_a_rule_for_whole_days(self) -> None:
        self.store.add(rule("never book my mornings"))
        self.assertIsNone(self.store.blocks_day(date(2026, 10, 6)))
        self.store.add(rule("never book anything on weekends"))
        self.assertIsNotNone(self.store.blocks_day(date(2026, 10, 4)))
        self.assertIsNone(self.store.blocks_day(date(2026, 10, 6)))
        self.assertIsNotNone(self.store.blocks_day(date(2026, 10, 2), date(2026, 10, 4)))

    def test_a_sender_by_address_domain_or_a_word_of_the_name(self) -> None:
        self.store.add(rule("never file mail from billing@shop.example"))
        self.store.add(rule("never archive mail from landlord-co.example"))
        self.store.add(rule("never file mail from my landlord"))
        self.store.add(rule("always file mail from Shopfast"))
        self.store.add(rule("always flag Priya"))
        s = self.store
        self.assertIsNotNone(s.keep_sender("Billing@Shop.Example"))
        self.assertIsNotNone(s.keep_sender("Rent <pay@landlord-co.example>"))
        self.assertIsNotNone(s.keep_sender("pay@mail.landlord-co.example"))                # a subdomain of it
        self.assertIsNone(s.keep_sender("pay@notlandlord-co.example"))                     # a look-alike is not it
        self.assertIsNotNone(s.keep_sender("x@elsewhere.example", "Alex, your Landlord"))
        self.assertIsNone(s.keep_sender("other@shop.example"))
        self.assertIsNotNone(s.file_sender("Shopfast Orders <orders@deals.example>"))
        self.assertIsNone(s.file_sender("orders@deals.example"))
        self.assertIsNone(s.keep_sender("orders@deals.example", "Shopfast Orders"))        # a file rule is no keep rule
        self.assertIsNotNone(s.urgent_sender("Priya Example <p@school.example>"))
        self.assertIsNone(s.urgent_sender(""))

    def test_a_stop_rule_needs_every_word_of_it_in_the_title(self) -> None:
        self.store.add(rule("don't suggest gym blocks"))
        self.assertIsNotNone(self.store.stops("Gym block"))
        self.assertIsNotNone(self.store.stops("Evening GYM blocks (cardio)"))
        self.assertIsNone(self.store.stops("Gym membership"))
        self.assertIsNone(self.store.stops("Study block"))
        self.assertIsNone(self.store.stops(""))

    def test_active_follows_the_switches(self) -> None:
        class Table:
            enabled, rules = True, True

        class Cfg:
            autonomy = Table()

        self.assertTrue(owner_rules.active(object()))
        self.assertTrue(owner_rules.active(Cfg()))
        Cfg.autonomy.rules = False
        self.assertFalse(owner_rules.active(Cfg()))
        Cfg.autonomy.rules, Cfg.autonomy.enabled = True, False
        self.assertFalse(owner_rules.active(Cfg()))


# --------------------------------------------------------------------------
class ObeyTests(unittest.TestCase):
    """The pure side of where a rule is obeyed: calendar_auto.blocked_by and trust.rule_blocks / rule_stops."""

    def setUp(self) -> None:
        tmp = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.store = owner_rules.Store(Path(tmp.name))
        self.store.add(rule("never book anything before 6 pm"))

    def test_a_calendar_event_a_todo_block_and_a_move_are_checked(self) -> None:
        morning = card_of("Calendar: Club | 2026-10-06 09:00-10:00 | | |")
        late = card_of("Calendar: Club | 2026-10-06 19:00-20:00 | | |")
        self.assertIsNotNone(calendar_auto.blocked_by(morning, self.store))
        self.assertIsNone(calendar_auto.blocked_by(late, self.store))
        block = card_of("Todo: title=Read | due=2026-10-07 | block=2026-10-06 09:00-10:00 | acct= | link=")
        self.assertIsNotNone(calendar_auto.blocked_by(block, self.store))
        move = card_of("Move: acct=work | event=jts0001aa | cal=primary | when=2026-10-09 09:00-10:00 | notify=all | "
                       "title=Sync | at=2026-10-05 19:00-20:00 | link= | body=")
        self.assertIsNotNone(calendar_auto.blocked_by(move, self.store))

    def test_cards_without_a_time_of_their_own_are_not_checked(self) -> None:
        self.assertIsNone(calendar_auto.blocked_by(card_of(RSVP_NO), self.store))
        self.assertIsNone(calendar_auto.blocked_by(card_of("Todo: title=Read | due=2026-10-07 | block= | acct= | link="),
                                                   self.store))
        self.assertIsNone(calendar_auto.blocked_by(card_of("Calendar: Club | 2026-10-06 09:00-10:00 | | |"), None))

    def test_the_line_a_waiting_card_carries(self) -> None:
        found = self.store.rules()[0]
        self.assertEqual(calendar_auto.rule_line(found), "Your rule: nothing on your calendar before 6 PM")

    def test_trust_asks_the_rules_too(self) -> None:
        morning = card_of("Calendar: Club | 2026-10-06 09:00-10:00 | | |", SOURCE_STANDING, mode=MODE_STANDING_AGENT)
        self.assertIsNotNone(trust.rule_blocks(morning, self.store))
        self.assertIsNone(trust.rule_blocks(morning, None))
        self.store.add(rule("don't suggest gym blocks"))
        gym = card_of("Calendar: Gym block | 2026-10-06 19:00-20:00 | | |", SOURCE_STANDING, mode=MODE_STANDING_AGENT)
        self.assertIsNotNone(trust.rule_stops(gym, self.store))
        self.assertIsNone(trust.rule_stops(morning, self.store))
        reply = card_of("Reply: acct=work | thread=18c2f0a1b2c3d4e5 | msgid=<abc123@mail.example.edu> | "
                        "gmid=18c2f0a1b2c3d4e5 | to=ana@example.edu | cc= | subject=Re: Gym block | replied=no | due= | "
                        "link= | body=Hi Ana")
        self.assertIsNone(trust.rule_stops(reply, self.store))               # a mail card is never hidden by a rule


# --------------------------------------------------------------------------
class RouteTests(unittest.TestCase):
    ON = RouteFlags(rules=True)

    def test_a_rule_a_refusal_and_nothing_else_take_the_route(self) -> None:
        for sentence in ("never book my mornings", "always file mail from Shopfast", "don't suggest gym blocks",
                         "always reply yes to Sam", "Jarvis, never book my evenings."):
            with self.subTest(sentence=sentence):
                found = route(sentence, self.ON)
                self.assertEqual((found.kind, found.payload), (ROUTE_RULE, " ".join(sentence.split())))
        for sentence in ("never mind", "always on time?", "don't forget to email Sam", "what do I have today",
                         "plan my day", "never book a table for dinner"):
            with self.subTest(sentence=sentence):
                self.assertNotEqual(route(sentence, self.ON).kind, ROUTE_RULE)
        self.assertEqual(route("never mind", self.ON).kind, ROUTE_NONE)

    def test_it_is_off_without_the_flag_and_never_shows_the_words(self) -> None:
        self.assertEqual(route("never book my mornings", RouteFlags()).kind, ROUTE_NONE)
        self.assertEqual(repr(route("never book my mornings", self.ON)), "Route(rule)")

    def test_the_other_routes_keep_their_words(self) -> None:
        every = RouteFlags(memory=True, plan=True, prep=True, followups=True, desktop=True, standing=True, briefing=True,
                           rules=True)
        self.assertEqual(route("remember that I never book mornings", every).kind, "memory_save")
        self.assertEqual(route("rule: never book my mornings", every).kind, "standing")
        self.assertEqual(route("capture: never book my mornings", every).kind, "capture")
        self.assertEqual(route("plan my day", every).kind, "plan")


# --------------------------------------------------------------------------
class AppCase(unittest.TestCase):
    extra = MEMORY_ON

    def make(self, *lines: str, extra: str | None = None, ask: bool = True) -> AppHarness:
        app = AppHarness(self, ask=ask, lines=lines, config_extra=self.extra if extra is None else extra)
        app.reading(autoplay=False)
        self.app, self.c, self.reading = app, app.c, app.c.window.reading
        return app

    def type(self, text: str) -> None:
        bar = self.reading.command_bar
        bar.set_text(text)
        bar.input.returnPressed.emit()
        settle()

    def entries(self) -> list[tuple[str, str, str, str]]:
        return self.reading.conversation.entries()

    def last(self) -> hud._ConversationEntry:
        return self.reading.conversation.entry_widgets()[-1]

    def notes(self) -> list[tuple[str, str]]:
        return [(entry.text, entry.source) for entry in self.c.memory_store.entries()]

    def activity(self) -> list[str]:
        return [message for _when, _tag, message, _sub in self.reading.activity.entries()]


class TypedRuleTests(AppCase):
    def setUp(self) -> None:
        from tests.ui_fakes import wait_for

        self.make()
        self.c.ask.start()
        self.assertTrue(wait_for(lambda: self.c.ask.ready is not None), "readiness checked")

    def test_the_sentence_is_kept_and_said_back_with_undo(self) -> None:
        self.type("never book my mornings")
        self.assertEqual([r.said for r in self.c._rules.rules()],
                         ["I won't put anything on your calendar before 12 PM."])
        role, _when, text, _sub = self.entries()[-2]
        self.assertEqual((role, text), (hud.ROLE_YOU, "never book my mornings"))
        entry = self.last()
        self.assertEqual(entry.entry[2], "Got it: I won't put anything on your calendar before 12 PM.")
        self.assertEqual(entry.link()[0], "Undo")
        self.assertFalse(self.app.factory.runner.started)                    # no Ask run: it was taught, not asked
        self.assertEqual(self.reading.command_bar.text(), "")
        saved = owner_rules.Store(self.c.config.data_dir)
        self.assertEqual([r.key for r in saved.rules()], [r.key for r in self.c._rules.rules()])
        entry.link_button.click()                                            # Undo
        settle()
        self.assertEqual(self.c._rules.rules(), ())
        self.assertTrue(entry.entry[2].startswith("Removed: nothing on your calendar before 12 PM"))
        self.assertEqual(entry.link()[0], "")
        self.assertEqual(owner_rules.Store(self.c.config.data_dir).rules(), ())

    def test_saying_it_twice_keeps_one_rule_and_the_second_has_no_undo(self) -> None:
        self.type("never book my mornings")
        self.type("never book my mornings")
        self.assertEqual(len(self.c._rules.rules()), 1)
        self.assertEqual(self.last().entry[2], "Got it: I won't put anything on your calendar before 12 PM.")
        self.assertEqual(self.last().link()[0], "")

    def test_a_sentence_that_widens_is_refused_and_nothing_is_kept(self) -> None:
        self.type("always reply yes to Sam")
        self.assertEqual(self.c._rules.rules(), ())
        self.assertEqual(self.last().entry[2], "That reaches other people, so it stays your click.")
        self.assertEqual(self.last().link()[0], "")
        self.assertFalse(self.app.factory.runner.started)
        self.assertEqual(self.notes(), [])

    def test_the_undo_lasts_24_hours(self) -> None:
        self.type("never book my evenings")
        entry = self.last()
        number, undo = next(iter(self.c._rule_undos.items()))
        self.assertEqual(undo.until - self.c._now(), timedelta(hours=24))
        undo.until = self.c._now() - timedelta(minutes=1)
        entry.link_button.click()
        settle()
        self.assertEqual(len(self.c._rules.rules()), 1)                       # too late: Remove on Approvals
        self.assertEqual(entry.entry[2], ui.RULE_UNDO_GONE_TEXT)
        self.assertEqual(self.c._rule_undos, {})

    def test_the_rule_is_listed_on_approvals_with_remove(self) -> None:
        self.type("never book my mornings")
        rows = self.c._own_items()[1]
        item = next(item for item in rows if item.key.startswith(approvals_view.RULE_KEY))
        self.assertEqual(item.text, "Your rule: nothing on your calendar before 12 PM")
        self.assertEqual([(b.what, b.text) for b in item.buttons], [("remove", "Remove")])
        self.assertIn("Remove your rule", item.buttons[0].name)

    def test_the_switch_off_leaves_the_sentence_to_ask(self) -> None:
        self.c.config.autonomy.set_live("rules", False)
        self.assertEqual(route("never book my mornings", self.c._route_flags()).kind, ROUTE_NONE)
        self.assertEqual(self.c._rule_learn("never book my mornings"), "none")
        self.assertEqual(self.c._rules.rules(), ())
        self.assertEqual([i for i in self.c._own_items()[1] if i.key.startswith(approvals_view.RULE_KEY)], [])

    def test_a_normal_command_is_no_rule(self) -> None:
        flags = self.c._route_flags()
        for sentence in ("never mind", "always on time?", "don't forget to email Sam"):
            self.assertEqual(route(sentence, flags).kind, ROUTE_NONE, sentence)


class WhyFieldTests(AppCase):
    def setUp(self) -> None:
        self.make(B_CALENDAR)
        self.reading.set_tab(ui.SCREEN_APPROVALS)
        self.action = next(a for a in self.c._actions if a.kind == actions.CALENDAR)
        self.card = self.reading.action_card(self.action.id)

    def deny(self) -> None:
        self.card.deny_button.click()
        settle()

    def type_why(self, text: str, key: Qt.Key = Qt.Key.Key_Return) -> None:
        self.card.why_edit.setText(text)
        QTest.keyClick(self.card.why_edit, key)
        settle()

    def test_the_field_appears_only_after_a_decline_and_is_named_and_reachable(self) -> None:
        self.assertFalse(self.card.why_visible())
        self.deny()
        self.assertEqual(self.card.status(), hud.CARD_DENIED)
        self.assertTrue(self.card.why_visible())
        self.assertEqual(self.card.why_edit.placeholderText(), "Why? I'll remember")
        self.assertTrue(self.card.why_edit.accessibleName().startswith("Why? I'll remember ("))
        self.assertTrue(self.card.why_edit.focusPolicy() & Qt.FocusPolicy.TabFocus)
        self.assertEqual(self.card.result_text(), "DENIED")

    def test_an_approval_never_offers_it(self) -> None:
        self.card.set_status(hud.CARD_ADDED, "")
        self.card.offer_why(True)
        self.assertFalse(self.card.why_visible())

    def test_enter_with_a_rule_keeps_it_and_says_it_back_and_the_decline_stands(self) -> None:
        self.deny()
        self.type_why("never book my mornings")
        self.assertEqual([r.said for r in self.c._rules.rules()],
                         ["I won't put anything on your calendar before 12 PM."])
        self.assertEqual(self.last().entry[2], "Got it: I won't put anything on your calendar before 12 PM.")
        self.assertEqual(self.last().link()[0], "Undo")
        self.assertFalse(self.card.why_visible())
        self.assertEqual(self.card.status(), hud.CARD_DENIED)
        self.assertEqual(self.app.store.get(self.action.id)["status"], actions.STATUS_DENIED)
        self.last().link_button.click()                                      # its Undo takes the rule away again
        settle()
        self.assertEqual(self.c._rules.rules(), ())

    def test_enter_with_other_words_keeps_a_memory_note_and_says_noted(self) -> None:
        self.deny()
        self.type_why("too far from my dorm")
        self.assertEqual(self.notes(), [("too far from my dorm", SOURCE_RULE)])
        self.assertEqual(self.last().entry[2], "Noted.")
        self.assertEqual(self.c._rules.rules(), ())
        self.assertFalse(self.card.why_visible())
        self.assertEqual(self.card.status(), hud.CARD_DENIED)
        self.last().link_button.click()                                      # Undo: the note goes
        settle()
        self.assertEqual(self.notes(), [])

    def test_the_note_survives_a_reload_with_its_source(self) -> None:
        from briefing_reader.memory import MEMORY_FILE, MemoryStore

        self.deny()
        self.type_why("lectures run late on Tuesdays")
        stored = MemoryStore(self.c.config.data_dir / MEMORY_FILE)
        self.assertEqual([(e.text, e.source) for e in stored.entries()], [("lectures run late on Tuesdays", "rule")])

    def test_a_sentence_that_widens_is_refused_and_keeps_nothing(self) -> None:
        self.deny()
        self.type_why("always reply yes to Sam")
        self.assertEqual(self.last().entry[2], "That reaches other people, so it stays your click.")
        self.assertEqual((self.c._rules.rules(), self.notes()), ((), []))
        self.assertEqual(self.card.status(), hud.CARD_DENIED)

    def test_escape_and_an_empty_enter_do_nothing(self) -> None:
        before = len(self.entries())
        self.deny()
        self.type_why("never book my mornings", Qt.Key.Key_Escape)
        self.assertFalse(self.card.why_visible())
        self.assertEqual((self.c._rules.rules(), self.notes(), len(self.entries())), ((), [], before))
        self.card.offer_why(True)
        self.assertTrue(self.card.why_visible())
        self.type_why("   ")
        self.assertFalse(self.card.why_visible())
        self.assertEqual((self.c._rules.rules(), self.notes(), len(self.entries())), ((), [], before))
        self.assertEqual(self.card.status(), hud.CARD_DENIED)
        self.assertEqual(self.app.store.get(self.action.id)["status"], actions.STATUS_DENIED)

    def test_a_decline_is_exactly_as_before_with_the_field_ignored(self) -> None:
        self.deny()
        self.assertEqual(self.app.store.get(self.action.id)["status"], actions.STATUS_DENIED)
        self.assertIn("Denied", " ".join(self.activity()))

    def test_it_is_not_offered_with_rules_switched_off(self) -> None:
        self.c.config.autonomy.set_live("rules", False)
        self.deny()
        self.assertFalse(self.card.why_visible())

    def test_it_goes_when_the_card_leaves_its_declined_state(self) -> None:
        self.deny()
        self.assertTrue(self.card.why_visible())
        self.card.set_status(hud.CARD_PENDING)
        self.assertFalse(self.card.why_visible())


class ListTests(TrustCase):
    """"Your rules" on Approvals (the harness of the trust tests: standing cards, trust ON)."""

    extra = TRUST_ON

    def rule_items(self) -> list[approvals_view.OwnItem]:
        return [i for i in self.rules() if i.key.startswith(approvals_view.RULE_KEY)]

    def test_each_rule_has_a_row_with_remove_and_remove_takes_it_away(self) -> None:
        mornings = self.c._rules.add(rule("never book my mornings"))
        self.c._rules.add(rule("don't suggest gym blocks"))
        self.c._sync_own()
        self.assertEqual([i.text for i in self.rule_items()],
                         ["Your rule: nothing on your calendar before 12 PM", "Your rule: don't suggest gym blocks"])
        self.press(approvals_view.OWN_REMOVE, f"{approvals_view.RULE_KEY}{mornings.id}")
        self.assertEqual([r.shape for r in self.c._rules.rules()], ["stop"])
        self.assertEqual([i.text for i in self.rule_items()], ["Your rule: don't suggest gym blocks"])
        self.assertEqual(owner_rules.Store(self.c.config.data_dir).rules(), self.c._rules.rules())
        self.assertTrue(any("Removed your rule" in row for row in self.activity()))
        buttons = [b for row in self.reading.approvals_stage.queue.own_rows("rules") for b in row.buttons]
        self.assertTrue(any(b.accessibleName().startswith("Remove your rule") for b in buttons))

    def test_removing_a_stop_rule_brings_its_cards_back(self) -> None:
        stop = self.c._rules.add(rule("don't suggest gym blocks"))
        gym = self.put(standing("Gym block"))[0]
        self.assertNotIn(gym.id, {a.id for a in self.c._actions})
        self.c._sync_own()
        self.press(approvals_view.OWN_REMOVE, f"{approvals_view.RULE_KEY}{stop.id}")
        self.assertIn(gym.id, {a.id for a in self.c._actions})


class StopRuleTests(TrustCase):
    extra = TRUST_ON

    def test_a_card_a_stop_rule_matches_is_left_out_not_marked_and_others_stay(self) -> None:
        self.c._rules.add(rule("don't suggest gym blocks"))
        gym, study = self.put(standing("Gym block"), standing("Study block"))
        ids = {a.id for a in self.c._actions}
        self.assertNotIn(gym.id, ids)
        self.assertIn(study.id, ids)
        self.assertIsNone(self.app.store.get(gym.id))                         # not declined, not marked

    def test_saying_it_hides_a_card_already_listed(self) -> None:
        gym = self.put(standing("Gym block"))[0]
        self.assertIn(gym.id, {a.id for a in self.c._actions})
        self.c._rule_learn("don't suggest gym blocks")
        self.assertNotIn(gym.id, {a.id for a in self.c._actions})

    def test_a_card_already_decided_or_running_is_not_pulled_away(self) -> None:
        gym = self.put(standing("Gym block"))[0]
        self.card(gym).approve_button.click()
        self.done(gym)
        self.c._rule_learn("don't suggest gym blocks")
        self.assertIn(gym.id, {a.id for a in self.c._actions})

    def test_with_rules_off_nothing_is_left_out(self) -> None:
        self.c._rules.add(rule("don't suggest gym blocks"))
        self.c.config.autonomy.set_live("rules", False)
        gym = self.put(standing("Gym block"))[0]
        self.assertIn(gym.id, {a.id for a in self.c._actions})


class CalendarRuleTests(AutoCase):
    """An own-calendar card Jarvis would add on its own waits, with the rule's line, when a calendar rule blocks it."""

    extra = RULES_ON

    def test_a_blocked_card_waits_with_the_rules_line_and_a_free_one_goes(self) -> None:
        self.make(B_CALENDAR, TODO_BLOCK)                          # 5 PM club meeting; a 7 PM block
        self.c._rules.add(rule("never book anything before 6 pm"))
        self.start()
        club = self.card_of_kind("calendar")
        block = self.card_of_kind("todo")
        self.done(block)                                           # 7 PM: no rule against it: added at once
        self.waits(club)
        self.assertIn("Your rule: nothing on your calendar before 6 PM", self.card(club).note())
        self.assertEqual([call[0] for call in self.writes(self.personal)], ["create"])

    def test_without_the_rule_the_same_card_goes(self) -> None:
        self.go(B_CALENDAR)
        club = self.card_of_kind("calendar")
        self.done(club)
        self.assertEqual(self.card(club).status(), hud.CARD_ADDED)

    def test_a_click_is_still_the_owners_to_make(self) -> None:
        self.make(B_CALENDAR)
        self.c._rules.add(rule("never book anything before 6 pm"))
        self.start()
        club = self.card_of_kind("calendar")
        self.waits(club)
        self.card(club).approve_button.click()
        self.done(club)
        self.assertEqual(self.card(club).status(), hud.CARD_ADDED)

    def test_the_rule_off_lets_the_card_go(self) -> None:
        self.make(B_CALENDAR)
        self.c._rules.add(rule("never book anything before 6 pm"))
        self.c.config.autonomy.set_live("rules", False)
        self.start()
        self.done(self.card_of_kind("calendar"))

    def test_the_log_holds_no_words_of_the_rule(self) -> None:
        self.make(B_CALENDAR)
        self.c._rules.add(rule("never file mail from my landlord"))
        with self.assertLogs(level=logging.DEBUG) as captured:
            logging.getLogger("briefing_reader").debug("probe")
            self.c._rules.add(rule("never book anything before 6 pm"))
            self.start()
        self.assertNotIn("landlord", "\n".join(captured.output))


class AllowanceRuleTests(TrustCase):
    """"Yes, on my own" never carries out a card a calendar rule blocks."""

    extra = TRUST_ON

    def test_an_allowance_does_not_go_against_a_rule(self) -> None:
        cards = self.five()
        self.press(approvals_view.OWN_YES, self.question().key)
        self.done(*cards[5:])                                        # the allowance works as before: 7 PM cards go
        self.c._rules.add(rule("never book my evenings"))             # ... until the owner says no evenings
        late = self.put(standing("Block later", "2026-10-09"))[0]    # 7 PM-9 PM
        self.waits(late)
        self.assertIn("Your rule: nothing on your calendar after 6 PM", self.card(late).note())
        self.assertIsNone(self.c._ca_kind(late))                         # noqa: SLF001
        self.card(late).approve_button.click()                       # the owner's click still works
        self.done(late)
        self.assertEqual(self.card(late).status(), hud.CARD_ADDED)


if __name__ == "__main__":
    unittest.main()
