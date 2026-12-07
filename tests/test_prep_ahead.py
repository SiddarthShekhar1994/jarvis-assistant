"""Chief of staff E6: the meeting brief is made on its own about two hours before the meeting.

Pure parts first (the switches, the meeting's key, the ledger, the stored briefs, which meeting is due and why not), then
the PrepAhead controller over fakes (the app, its Ask, the productivity controller: the window, every quiet gate, the
caps and the reserve, the per-day cap, one run per meeting, a moved meeting, the stored brief and its end), and last
the Now group's "Prep" frame on the real canvas harness (shown, put away, gone when the meeting is over). Every name,
address and word is invented."""

from __future__ import annotations

import dataclasses
import json
import tempfile
import unittest
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from briefing_reader import prep_ahead
from briefing_reader.ask import planner
from briefing_reader.ask.modes import MODE_PREP, ORIGIN_OFFER, EventRef
from briefing_reader.ask.prep import PrepBrief
from briefing_reader.board import protocol, resting
from briefing_reader.config import ProductivityConfig
from briefing_reader.gcal import EventBrief, Guest
from briefing_reader.prepseries import series_key
from tests.test_canvas import CARDS, CanvasApp, setUpModule  # noqa: F401
from tests.ui_fakes import settle

PDT = timezone(timedelta(hours=-7))
DAY = date(2026, 10, 5)                       # a Monday
SETTINGS = ProductivityConfig(enabled=True)
OWN = frozenset({"me@example.edu", "me@example.com"})
ANA = Guest("ana@example.edu", "Ana Example", "accepted")
BEN = Guest("ben@example.org", "Ben Example", "needsAction")
TITLE = "Zq7 Project sync"


def at(hour: int, minute: int = 0, *, days: int = 0) -> datetime:
    return datetime.combine(DAY + timedelta(days=days), time(hour, minute), tzinfo=PDT)


def meeting(event_id: str = "evt0001", title: str = TITLE, start: datetime | None = None, minutes: int = 30,
            guests: tuple[Guest, ...] = (ANA, BEN), **extra) -> EventBrief:
    start = start or at(14)
    return EventBrief(event_id, "primary", title, start=start, end=start + timedelta(minutes=minutes),
                      organizer_self=True, organizer_email="me@example.edu", guests=guests,
                      self_response=extra.pop("self_response", "accepted"), **extra)


def due_id(day, now, **changes) -> str:
    values = dict(settings=SETTINGS, own=OWN)
    values.update(changes)
    found = prep_ahead.pick(day, now, **values)
    return found.event.event_id if found is not None else ""


# --------------------------------------------------------------------------
# The switches, the key, the words
# --------------------------------------------------------------------------

class SwitchTests(unittest.TestCase):
    def test_enabled_follows_the_three_switches(self) -> None:
        on = SimpleNamespace(autonomy=SimpleNamespace(enabled=True, prep=True), productivity=SETTINGS)
        self.assertTrue(prep_ahead.enabled(on))
        self.assertTrue(prep_ahead.enabled(SimpleNamespace()))                      # no table: the defaults, on
        self.assertTrue(prep_ahead.enabled(SimpleNamespace(autonomy=SimpleNamespace(enabled=True))))   # no key yet
        for auto in (SimpleNamespace(enabled=False, prep=True), SimpleNamespace(enabled=True, prep=False)):
            self.assertFalse(prep_ahead.enabled(SimpleNamespace(autonomy=auto, productivity=SETTINGS)))
        off = dataclasses.replace(SETTINGS, prep_offers=False)
        self.assertFalse(prep_ahead.enabled(SimpleNamespace(autonomy=on.autonomy, productivity=off)))
        with mock.patch.object(prep_ahead, "AUTO_PREP", False):
            self.assertFalse(prep_ahead.enabled(on))

    def test_the_numbers_are_read_with_defaults_and_ranges(self) -> None:
        self.assertEqual((prep_ahead.lead_minutes(SimpleNamespace()), prep_ahead.per_day_cap(SimpleNamespace())), (120, 4))
        auto = SimpleNamespace(prep_ahead_minutes=90, prep_ahead_per_day=2)
        self.assertEqual((prep_ahead.lead_minutes(SimpleNamespace(autonomy=auto)),
                          prep_ahead.per_day_cap(SimpleNamespace(autonomy=auto))), (90, 2))
        wild = SimpleNamespace(autonomy=SimpleNamespace(prep_ahead_minutes=5000, prep_ahead_per_day=-3))
        self.assertEqual((prep_ahead.lead_minutes(wild), prep_ahead.per_day_cap(wild)), (240, 0))
        junk = SimpleNamespace(autonomy=SimpleNamespace(prep_ahead_minutes="soon", prep_ahead_per_day=None))
        self.assertEqual((prep_ahead.lead_minutes(junk), prep_ahead.per_day_cap(junk)), (120, 4))

    def test_the_key_is_a_hash_of_the_occurrence_and_a_moved_meeting_is_new(self) -> None:
        event = meeting()
        key = prep_ahead.key_of("work", event)
        self.assertRegex(key, r"^[0-9a-f]{32}$")
        self.assertNotIn("Zq7", key)
        self.assertEqual(key, prep_ahead.key_of("work", meeting(title="Renamed")))      # the title is not in it
        self.assertNotEqual(key, prep_ahead.key_of("work", meeting(start=at(15))))      # moved: a new key
        self.assertNotEqual(key, prep_ahead.key_of("home", event))
        self.assertNotEqual(key, prep_ahead.key_of("work", meeting("evt0002")))
        ref = EventRef("work", "primary", "evt0001", at(14))
        self.assertEqual(prep_ahead.key_of_ref(ref), key)                                # what an offer holds

    def test_ready_text(self) -> None:
        self.assertEqual(prep_ahead.ready_text(TITLE, datetime(2026, 10, 5, 14, 0)), "Your prep for 2 PM is ready.")
        self.assertEqual(prep_ahead.ready_text(TITLE, datetime(2026, 10, 5, 9, 30)), "Your prep for 9:30 AM is ready.")
        self.assertEqual(prep_ahead.ready_text(TITLE, datetime(2026, 10, 5, 14, 0), True), "Your prep for 14:00 is ready.")
        self.assertNotIn("Zq7", prep_ahead.ready_text(TITLE, datetime(2026, 10, 5, 14, 0)))


# --------------------------------------------------------------------------
# The ledger and the stored briefs
# --------------------------------------------------------------------------

class LedgerTests(unittest.TestCase):
    def test_counts_a_day_remembers_keys_and_keeps_seven_days(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prep_ahead.json"
            ledger = prep_ahead.PrepLedger(path)
            now = at(12)
            self.assertEqual(ledger.made_today(now.date()), 0)
            ledger.record("a" * 32, now)
            ledger.record("b" * 32, now)
            self.assertEqual(ledger.made_today(now.date()), 2)
            self.assertEqual(ledger.made_today((now + timedelta(days=1)).date()), 0)
            again = prep_ahead.PrepLedger(path)
            self.assertTrue(again.has("a" * 32) and not again.has("c" * 32))
            self.assertEqual(again.made_today(now.date()), 2)
            raw = path.read_bytes()
            self.assertNotIn(b"\r", raw)
            raw.decode("ascii")
            self.assertEqual(sorted(json.loads(raw)["made"]), ["a" * 32, "b" * 32])      # hashes only
            again.record("c" * 32, now + timedelta(days=6))
            self.assertTrue(again.has("a" * 32))                                          # 6 days: still kept
            again.record("d" * 32, now + timedelta(days=8))
            self.assertFalse(again.has("a" * 32))                                         # past 7 days: gone
            self.assertTrue(again.has("d" * 32))

    def test_a_bad_file_is_empty(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prep_ahead.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertLogs("briefing_reader", level="WARNING"):
                ledger = prep_ahead.PrepLedger(path)
            self.assertFalse(ledger.has("a" * 32))
            self.assertEqual(repr(prep_ahead.PrepLedger(None)), "PrepLedger(0 kept, 0 today)")


def sample_brief(*, start: datetime | None = None, end: datetime | None = None, note: str = "") -> PrepBrief:
    start = start or datetime(2026, 10, 5, 14, 0)
    end = end or start + timedelta(minutes=30)
    return PrepBrief(
        meeting=EventRef("work", "primary", "evt0001", at(14)), title=TITLE, alias="work", start=start, end=end,
        who=(("Ana Example", "accepted"), ("Ben Example", "no reply")),
        threads=(("Ana Example", '"Budget numbers", Oct 1', "She asked for the Q3 numbers.", "owner"),
                 ("Ben Example", '"Poster", Oct 2', "", "nobody")),
        open=("Send Ana the Q3 numbers",), points=("Ask Ben about the poster",), note=note, ran=True)


class ReadyStoreTests(unittest.TestCase):
    def test_a_brief_keeps_its_rows_and_text_and_round_trips(self) -> None:
        brief = prep_ahead.ReadyBrief.from_brief("k" * 32, sample_brief(), False, at(12))
        self.assertEqual(brief.who, ("Ana Example", "Ben Example"))
        self.assertEqual(brief.open, ("Send Ana the Q3 numbers",))
        self.assertIn('Ana Example - "Budget numbers", Oct 1: She asked for the Q3 numbers. Waiting on you.',
                      brief.threads)
        self.assertEqual(brief.points, ("Ask Ben about the poster",))
        self.assertTrue(brief.text.startswith(f"Brief: {TITLE} - today 2:00-2:30 PM (work)"))
        self.assertNotIn("Zq7", repr(brief))                          # repr: counts only
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prep_ready.json"
            store = prep_ahead.ReadyStore(path)
            store.put(brief)
            raw = path.read_bytes()
            self.assertNotIn(b"\r", raw)
            raw.decode("ascii")
            again = prep_ahead.ReadyStore(path).get("k" * 32)
            self.assertEqual(again, brief)

    def test_a_meeting_that_is_over_is_forgotten_and_the_file_follows(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prep_ready.json"
            store = prep_ahead.ReadyStore(path)
            store.put(prep_ahead.ReadyBrief.from_brief("k" * 32, sample_brief(), False, at(12)))
            self.assertEqual(store.prune(datetime(2026, 10, 5, 14, 29)), [])
            self.assertEqual(store.prune(datetime(2026, 10, 5, 14, 30)), ["k" * 32])     # started + its length
            self.assertIsNone(prep_ahead.ReadyStore(path).get("k" * 32))

    def test_a_bad_file_and_odd_entries_are_empty(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prep_ready.json"
            path.write_text(json.dumps({"version": 1, "briefs": {"x": "no", "y": {"who": [1, "Ana"], "start": 5}}}),
                            encoding="utf-8")
            store = prep_ahead.ReadyStore(path)
            self.assertIsNone(store.get("x"))
            self.assertEqual(store.get("y").who, ("Ana",))
            path.write_text("[", encoding="utf-8")
            with self.assertLogs("briefing_reader", level="WARNING"):
                self.assertEqual(prep_ahead.ReadyStore(path).all(), [])

    def test_at_most_eight_are_kept_the_oldest_go(self) -> None:
        store = prep_ahead.ReadyStore(None)
        for number in range(10):
            store.put(prep_ahead.ReadyBrief(key=f"{number:032d}", start=datetime(2026, 10, 5, 14),
                                            made_at=at(10, number)))
        self.assertEqual(len(store.all()), prep_ahead.MAX_READY)
        self.assertIsNone(store.get(f"{0:032d}"))
        self.assertIsNotNone(store.get(f"{9:032d}"))


# --------------------------------------------------------------------------
# Which meeting is due
# --------------------------------------------------------------------------

class PickTests(unittest.TestCase):
    def day(self, *events: EventBrief) -> dict:
        return {"work": events or (meeting(),)}

    def test_the_window_two_hours_before_up_to_twenty_minutes_before(self) -> None:
        day = self.day()
        self.assertEqual(due_id(day, at(11, 59)), "")                    # too early
        self.assertEqual(due_id(day, at(12, 0)), "evt0001")              # 120 minutes before: due
        self.assertEqual(due_id(day, at(13, 39)), "evt0001")
        self.assertEqual(due_id(day, at(13, 40)), "")                    # 20 minutes before: the offer's time
        self.assertEqual(due_id(day, at(14, 5)), "")                     # too late
        self.assertEqual(due_id(day, at(12, 30), lead=60), "")           # a shorter lead: not yet
        self.assertEqual(due_id(day, at(13, 0), lead=60), "evt0001")
        found = prep_ahead.pick(day, at(12, 30), settings=SETTINGS, own=OWN)
        self.assertEqual((found.alias, found.key), ("work", prep_ahead.key_of("work", meeting())))

    def test_every_gate_of_the_offer_but_the_lead_window(self) -> None:
        now = at(12, 30)
        holiday = EventBrief("evt0009", "primary", "Holiday", all_day_start=DAY, all_day_end=DAY, guests=(ANA,))
        nine = tuple(Guest(f"guest{n}@example.org") for n in range(9))
        cases = {"alone": meeting(guests=()), "own only": meeting(guests=(Guest("me@example.com"),)),
                 "nine guests": meeting(guests=nine), "declined": meeting(self_response="declined"),
                 "lunch": meeting(title="Lunch with Ana"), "focus": meeting(title="FOCUS block"),
                 "all day": holiday, "five hours": meeting(minutes=301)}
        for name, event in cases.items():
            with self.subTest(name):
                self.assertEqual(due_id(self.day(event), now), "")
        self.assertEqual(due_id(self.day(meeting(guests=nine[:8])), now), "evt0001")      # eight are fine
        self.assertEqual(due_id(self.day(meeting(title="Breakfast planning")), now), "evt0001")   # whole words only
        self.assertEqual(due_id(self.day(meeting(minutes=240)), now), "evt0001")
        off = dataclasses.replace(SETTINGS, prep_offers=False)
        self.assertEqual(due_id(self.day(), now, settings=off), "")

    def test_a_series_ignored_three_times_is_left_alone(self) -> None:
        recurring = meeting(series_id="weekly01")
        counts = {series_key("work", "primary", "weekly01"): 3}
        self.assertEqual(due_id(self.day(recurring), at(12, 30), ignored=lambda key: counts.get(key, 0)), "")
        counts[series_key("work", "primary", "weekly01")] = 2
        self.assertEqual(due_id(self.day(recurring), at(12, 30), ignored=lambda key: counts.get(key, 0)), "evt0001")

    def test_prepared_before_and_the_per_day_cap(self) -> None:
        day, now = self.day(), at(12, 30)
        key = prep_ahead.key_of("work", meeting())
        self.assertEqual(due_id(day, now, prepared=lambda found: found == key), "")
        self.assertEqual(due_id(day, now, prepared=lambda found: found == "other"), "evt0001")
        self.assertEqual(due_id(day, now, made_today=3, per_day=4), "evt0001")
        self.assertEqual(due_id(day, now, made_today=4, per_day=4), "")
        self.assertEqual(due_id(day, now, made_today=0, per_day=0), "")

    def test_the_earliest_due_meeting_comes_first(self) -> None:
        later = meeting("evt0002", start=at(14, 30))
        sooner = meeting("evt0003", start=at(13, 45))
        self.assertEqual(due_id(self.day(later, sooner, meeting()), at(12, 30)), "evt0003")
        self.assertEqual(due_id({"work": (later,), "home": (sooner,)}, at(12, 30)), "evt0003")
        self.assertEqual(due_id(self.day(sooner), at(12, 30), prepared=lambda key: True), "")


# --------------------------------------------------------------------------
# The controller, over fakes
# --------------------------------------------------------------------------

class Signal:
    def __init__(self) -> None:
        self.slots: list = []

    def connect(self, slot) -> None:
        self.slots.append(slot)

    def emit(self, *args) -> None:
        for slot in list(self.slots):
            slot(*args)


class FakeAsk:
    def __init__(self) -> None:
        self.busy = False
        self.task_id = 7
        self.accept = True
        self.requests: list = []
        self.starting_seen: list[bool] = []
        self.askCancelled = Signal()
        self.on_submit = lambda: None

    def submit_mode(self, request, words) -> bool:
        self.requests.append((request, words))
        self.on_submit()
        return self.accept


class FakeController:
    def __init__(self) -> None:
        self.ticked = Signal()
        self.closed = False
        self.day: dict = {}
        self.read_at: datetime | None = None
        self.counts: dict = {}

    def day_briefs(self) -> dict:
        return dict(self.day)

    def day_read_at(self):
        return self.read_at

    def _own(self):
        return OWN

    def _ignored(self, key: str) -> int:
        return self.counts.get(key, 0)


class FakeApp:
    def __init__(self, folder: str, **autonomy) -> None:
        self.clock = at(12, 30)
        settings = dict(enabled=True, prep=True, prep_ahead_minutes=120, prep_ahead_per_day=4)
        settings.update(autonomy)
        self.config = SimpleNamespace(autonomy=SimpleNamespace(**settings), productivity=SETTINGS,
                                      display=SimpleNamespace(hour24=False), data_dir=Path(folder))
        self.ask = FakeAsk()
        self.activity = "visible"
        self.locked = False
        self.recording = False
        self.on_call = False
        self._connect_alias = None
        self._shut_down = False
        self.ask_state = (True, True, 10.0)
        self.refreshed = 0

    def _now(self) -> datetime:
        return self.clock

    def _offer_wall(self, moment: datetime) -> datetime:
        return moment.replace(tzinfo=None)

    def _prod_activity(self) -> str:
        return self.activity

    def _locked_now(self) -> bool:
        return self.locked

    def _meeting_recording(self) -> bool:
        return self.recording

    def _call_quiet(self) -> bool:
        return self.on_call

    def _prod_ask_state(self):
        return self.ask_state

    def _prod_refresh_caps(self) -> None:
        self.refreshed += 1


def prep_outcome(brief=None, *, ok: bool = True, note_kind: str = ""):
    return planner.AskOutcome(ok, "ok" if ok else "error", mode="prep", brief=brief if brief is not None else
                              sample_brief(), note_kind=note_kind)


class ControllerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.make()

    def make(self, **autonomy) -> None:
        """A fresh app, controller and data folder (a restart is ``prep_ahead.make(self.app, self.controller)``)."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.app = FakeApp(self.folder, **autonomy)
        self.controller = FakeController()
        self.controller.day = {"work": (meeting(),)}
        self.controller.read_at = at(11, 55)
        self.prep = prep_ahead.make(self.app, self.controller)

    def tick(self) -> None:
        self.controller.ticked.emit()

    def started(self) -> int:
        return len(self.app.ask.requests)


class WindowAndGatesTests(ControllerCase):
    def test_a_brief_is_started_in_the_window_quietly(self) -> None:
        self.app.clock = at(11, 59)
        self.tick()
        self.assertEqual(self.started(), 0)                                    # too early
        self.app.clock = at(12, 30)
        seen: list[bool] = []
        self.app.ask.on_submit = lambda: seen.append(self.prep.starting)
        with self.assertLogs("briefing_reader", level="INFO") as logs:
            self.tick()
        self.assertEqual(self.started(), 1)
        request, words = self.app.ask.requests[0]
        self.assertEqual((request.mode, request.origin, request.offer_id), (MODE_PREP, ORIGIN_OFFER, 0))
        self.assertEqual(request.event, EventRef("work", "primary", "evt0001", at(14)))
        self.assertIn(TITLE, words)                                            # the owner's own LIVE line, not a log
        self.assertEqual(seen, [True])                                         # ui.py sees "starting" during the hand-over
        self.assertFalse(self.prep.starting)
        self.assertTrue(self.prep.running)
        self.assertEqual(self.prep._ledger.made_today(self.app.clock.date()), 1)
        text = "\n".join(logs.output)
        for secret in ("Zq7", "Ana", "ana@example.edu", "evt0001", "work"):
            self.assertNotIn(secret, text)

    def test_one_run_at_a_time_and_once_per_meeting(self) -> None:
        self.tick()
        self.tick()
        self.assertEqual(self.started(), 1)                                    # its run is still on its way
        self.assertTrue(self.prep.take_outcome(prep_outcome()))
        self.assertFalse(self.prep.running)
        self.tick()
        self.assertEqual(self.started(), 1)                                    # the ledger: once per meeting
        again = prep_ahead.make(self.app, self.controller)                     # after a restart too
        again.tick()
        self.assertEqual(self.started(), 1)

    def test_a_moved_meeting_is_prepared_again(self) -> None:
        self.tick()
        self.prep.take_outcome(prep_outcome())
        self.controller.day = {"work": (meeting(start=at(14, 30)),)}           # moved half an hour: a new key
        self.tick()
        self.assertEqual(self.started(), 2)

    def test_each_quiet_gate_holds_it_back_and_nothing_is_lost(self) -> None:
        gates = {
            "locked": lambda: setattr(self.app, "locked", True),
            "recording": lambda: setattr(self.app, "recording", True),
            "on a call": lambda: setattr(self.app, "on_call", True),
            "sign-in open": lambda: setattr(self.app, "_connect_alias", "work"),
            "window off": lambda: setattr(self.app, "activity", "off"),
            "ask busy": lambda: setattr(self.app.ask, "busy", True),
            "quiet hours": lambda: setattr(self.app, "clock", at(22, 30)),
        }
        for name, close in gates.items():
            with self.subTest(name):
                self.make()
                close()
                if name == "quiet hours":
                    self.controller.day = {"work": (meeting(start=at(23, 30)),)}    # (22:30 is inside its window)
                    self.controller.read_at = at(22, 25)
                self.tick()
                self.assertEqual(self.started(), 0)
        self.make()
        self.app.activity = "minimized"                                        # a minimized window still prepares
        self.tick()
        self.assertEqual(self.started(), 1)

    def test_the_morning_after_quiet_hours_is_allowed(self) -> None:
        self.app.clock = at(7, 30)
        self.controller.day = {"work": (meeting(start=at(9, 0)),)}
        self.controller.read_at = at(7, 25)
        self.tick()
        self.assertEqual(self.started(), 0)                                    # 07:30 is still quiet
        self.app.clock = at(8, 0)
        self.tick()
        self.assertEqual(self.started(), 1)                                    # 08:00 is not

    def test_the_ask_caps_and_the_reserve(self) -> None:
        self.app.ask_state = (False, True, 1.0)                                # Claude Code not ready
        self.tick()
        self.app.ask_state = (True, False, 10.0)                               # no room under the caps / the reserve
        self.tick()
        self.assertEqual((self.started(), self.app.refreshed), (0, 0))         # (a fresh check: not asked again)
        self.app.ask_state = (True, False, 900.0)                              # an old check: asked again ...
        self.tick()
        self.tick()
        self.assertEqual((self.started(), self.app.refreshed), (0, 1))         # ... once a minute at most
        self.app.clock += timedelta(minutes=2)
        self.tick()
        self.assertEqual(self.app.refreshed, 2)
        self.app.ask_state = (True, True, 10.0)
        self.tick()
        self.assertEqual(self.started(), 1)

    def test_the_switches_and_the_closed_controller(self) -> None:
        for name, change in {"prep off": dict(prep=False), "master off": dict(enabled=False),
                             "no per day": dict(prep_ahead_per_day=0)}.items():
            with self.subTest(name):
                self.make(**change)
                self.tick()
                self.assertEqual(self.started(), 0)
        self.make()
        with mock.patch.object(prep_ahead, "AUTO_PREP", False):
            self.tick()
        self.controller.closed = True
        self.tick()
        self.assertEqual(self.started(), 0)
        self.controller.closed = False
        self.app._shut_down = True
        self.tick()
        self.assertEqual(self.started(), 0)

    def test_a_stale_schedule_or_none_prepares_nothing(self) -> None:
        self.controller.read_at = None
        self.tick()
        self.controller.read_at = at(6, 0)                                     # read more than 6 hours ago
        self.tick()
        self.controller.day = {}
        self.controller.read_at = at(12, 25)
        self.tick()
        self.assertEqual(self.started(), 0)

    def test_the_per_day_cap_counts_every_start(self) -> None:
        self.make(prep_ahead_per_day=2)
        self.controller.day = {"work": tuple(meeting(f"evt000{n}", start=at(14, n * 5)) for n in range(1, 5))}
        for _round in range(4):
            self.tick()
            self.prep.take_outcome(prep_outcome())
        self.assertEqual(self.started(), 2)
        self.app.clock += timedelta(days=1)                                    # a new day: the count starts again
        self.controller.day = {"work": (meeting("evt0009", start=at(14, 0, days=1)),)}
        self.controller.read_at = self.app.clock - timedelta(minutes=5)
        self.tick()
        self.assertEqual(self.started(), 3)

    def test_ask_refusing_it_is_tried_again_after_fifteen_minutes(self) -> None:
        self.app.ask.accept = False
        self.tick()
        self.assertEqual((self.started(), self.prep.running), (1, False))
        self.assertEqual(self.prep._ledger.made_today(self.app.clock.date()), 0)   # nothing counted
        self.app.ask.accept = True
        self.app.clock += timedelta(minutes=14)
        self.tick()
        self.assertEqual(self.started(), 1)
        self.app.clock += timedelta(minutes=1)
        self.tick()
        self.assertEqual(self.started(), 2)

    def test_a_cancelled_run_frees_it_and_is_not_redone(self) -> None:
        self.tick()
        self.assertTrue(self.prep.running)
        self.app.ask.askCancelled.emit(1)
        self.assertFalse(self.prep.running)
        self.assertFalse(self.prep.take_outcome(prep_outcome()))              # nothing is waiting for it any more
        self.tick()
        self.assertEqual(self.started(), 1)

    def test_a_run_nobody_reported_back_from_is_forgotten(self) -> None:
        self.tick()
        self.app.clock += timedelta(minutes=11)
        self.app.ask.busy = True
        self.tick()
        self.assertTrue(self.prep.running)                                     # still busy: it may be that run
        self.app.ask.busy = False
        self.tick()
        self.assertFalse(self.prep.running)


class StoredBriefTests(ControllerCase):
    REF = EventRef("work", "primary", "evt0001", at(14))

    def test_a_finished_brief_is_kept_with_its_outcome_and_task(self) -> None:
        self.tick()
        outcome = prep_outcome()
        with self.assertLogs("briefing_reader", level="INFO") as logs:
            self.assertTrue(self.prep.take_outcome(outcome))
        kept = self.prep.ready(self.REF)
        self.assertEqual(kept.who, ("Ana Example", "Ben Example"))
        self.assertIs(self.prep.outcome_of(kept.key), outcome)
        self.assertEqual(self.prep.task_id_of(kept.key), 7)
        self.assertEqual(self.prep.ready_list(), [kept])
        self.assertFalse(self.prep.take_outcome(prep_outcome()))              # once
        text = "\n".join(logs.output)
        for secret in ("Zq7", "Ana", "Q3 numbers", "poster"):
            self.assertNotIn(secret, text)
        files = [(Path(self.folder) / name).read_text(encoding="ascii") for name in ("prep_ahead.json", "prep_ready.json")]
        self.assertNotIn("Zq7", files[0])                                      # the ledger holds hashes only
        self.assertIn("Q3 numbers", files[1])                                  # the stored brief holds the owner's words
        after = prep_ahead.make(self.app, self.controller)                     # a restart keeps the brief, not the outcome
        self.assertEqual(after.ready(self.REF), kept)
        self.assertIsNone(after.outcome_of(kept.key))

    def test_the_brief_for_another_time_or_meeting_is_not_it(self) -> None:
        self.tick()
        self.prep.take_outcome(prep_outcome())
        self.assertIsNone(self.prep.ready(EventRef("work", "primary", "evt0001", at(15))))     # moved
        self.assertIsNone(self.prep.ready(EventRef("work", "primary", "evt0002", at(14))))
        self.assertIsNone(self.prep.ready(None))

    def test_no_brief_is_kept_for_a_failure_or_a_brief_without_a_run(self) -> None:
        self.tick()
        self.assertTrue(self.prep.take_outcome(prep_outcome(ok=False)))
        self.assertEqual(self.prep.ready_list(), [])
        self.make()
        self.tick()
        self.assertTrue(self.prep.take_outcome(prep_outcome(note_kind="caps")))   # only the guests listed: not a prep
        self.assertEqual(self.prep.ready_list(), [])
        self.make()
        self.tick()
        self.assertTrue(self.prep.take_outcome(planner.AskOutcome(True, "ok", mode="prep", note_kind="choices")))
        self.assertEqual(self.prep.ready_list(), [])

    def test_it_is_gone_when_the_meeting_is_over_or_dropped(self) -> None:
        self.tick()
        self.prep.take_outcome(prep_outcome())
        self.app.clock = at(14, 29)
        self.assertIsNotNone(self.prep.ready(self.REF))                        # still under way
        self.app.clock = at(14, 30)                                            # started + its length
        self.assertIsNone(self.prep.ready(self.REF))
        self.assertEqual(self.prep.ready_list(), [])
        self.tick()                                                            # the next minute forgets it for good
        self.assertEqual(prep_ahead.ReadyStore(Path(self.folder) / "prep_ready.json").all(), [])
        self.assertEqual(self.prep._held, {})
        # dropped by the owner:
        self.make()
        self.tick()
        self.prep.take_outcome(prep_outcome())
        key = self.prep.ready(self.REF).key
        self.assertTrue(self.prep.drop(key))
        self.assertFalse(self.prep.drop(key))
        self.assertIsNone(self.prep.ready(self.REF))
        self.assertIsNone(self.prep.outcome_of(key))
        self.assertEqual(prep_ahead.ReadyStore(Path(self.folder) / "prep_ready.json").all(), [])
        self.tick()
        self.assertEqual(self.started(), 1)                                    # a dropped brief is not made again


# --------------------------------------------------------------------------
# The Now group's prep frame
# --------------------------------------------------------------------------

class PrepFrameTests(unittest.TestCase):
    def test_the_frame_builder(self) -> None:
        built = resting.from_prep("2:00 PM", TITLE, ("Ana Example", "Ben Example"), ("Send Ana the numbers",),
                                  ("Ana Example - Budget: asked.",), ("Ask about the poster",), frame_id="now-prep")
        frame = built.frame
        self.assertEqual((frame["kind"], frame["title"], frame["meta"]), ("text", f"Prep · 2:00 PM {TITLE}", "2 guests"))
        self.assertEqual([(row["lead"], row["text"]) for row in frame["body"]["rows"]],
                         [("Who", "Ana Example, Ben Example"), ("Open", "Send Ana the numbers"),
                          ("Thread", "Ana Example - Budget: asked."), ("Raise", "Ask about the poster")])
        self.assertEqual(frame["body"]["text"], "")
        nothing = resting.from_prep("9:30 AM", "", ("Ana",), (), (), (), frame_id="now-prep").frame
        self.assertEqual(nothing["body"]["text"], resting.PREP_NOTHING)
        self.assertEqual(nothing["meta"], "1 guest")
        self.assertIn("(No title)", nothing["title"])
        long = resting.from_prep("2:00 PM", "T" * 200, ("A" * 200,), ("o" * 200,), (), (), frame_id="now-prep",
                                 note="n" * 900).frame
        self.assertLessEqual(len(long["title"]), protocol.TITLE_CAP)
        self.assertTrue(all(len(row["text"]) <= protocol.TITLE_CAP for row in long["body"]["rows"]))
        many = resting.from_prep("2:00 PM", TITLE, ("A",), tuple(f"item {n}" for n in range(20)), (), (),
                                 frame_id="now-prep").frame
        self.assertEqual(len(many["body"]["rows"]), protocol.ROWS_CAP)         # the rest is "+N MORE"
        self.assertTrue(many["body"]["rows"][-1]["meta"].endswith("MORE"))
        with self.assertRaises(ValueError):
            resting.from_prep("2:00 PM", TITLE, (), (), (), (), frame_id="not a frame id")


class NowPrepGroupTests(CanvasApp):
    """The group "Now" on the canvas, with the prep frame while a stored brief's meeting is ahead (the real harness)."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def group(self) -> tuple[str, dict, list]:
        desk = self.c.look.desk
        group = desk.feed.group_for(self.canvas().now._answer)               # noqa: SLF001
        frames = [desk.feed.frame_message(frame_id) for frame_id in desk.feed.group_order(group)] if group else []
        return group, dict(zip([frame["kind"] for frame in frames], frames)), frames

    def make_prep(self) -> prep_ahead.PrepAhead:
        app = FakeApp(self.folder)
        controller = FakeController()
        prep = prep_ahead.make(app, controller)
        prep._store.put(prep_ahead.ReadyBrief.from_brief("k" * 32, sample_brief(), False, at(12)))   # noqa: SLF001
        self.app_fake = app
        self.c._prep_ahead = prep                                              # noqa: SLF001 - ui.py's attribute
        return prep

    def test_the_frame_shows_while_the_meeting_is_ahead_and_goes_with_it(self) -> None:
        self.make(resting=True, lines=CARDS)
        board = self.started()
        now = self.canvas().now
        self.assertNotIn("text", self.group()[1])                              # no brief yet: no prep frame
        prep = self.make_prep()
        now.refresh()
        settle(2)
        group, kinds, frames = self.group()
        frame = kinds["text"]
        self.assertEqual(frame["title"], f"Prep · 2:00 PM {TITLE}")
        self.assertEqual([row["lead"] for row in frame["body"]["rows"]], ["Who", "Open", "Thread", "Thread", "Raise"])
        protocol.check_message(dict(frame), {frame["id"]}, {group})
        self.assertLess([one["kind"] for one in frames].index("approvals"), [one["kind"] for one in frames].index("text"))
        self.assertLess([one["kind"] for one in frames].index("text"), [one["kind"] for one in frames].index("calendar"))
        before = len(board.of_type("frame"))
        now.refresh()
        self.assertEqual(len(board.of_type("frame")), before)                  # the same again: nothing is sent
        self.app_fake.clock = at(14, 30)                                       # the meeting is over
        now.refresh()
        settle(2)
        self.assertIn({"type": "remove", "id": frame["id"]}, board.of_type("remove"))
        self.assertNotIn("text", self.group()[1])
        self.assertEqual(prep.ready_list(), [])

    def test_its_close_puts_the_brief_away(self) -> None:
        self.make(resting=True, lines=CARDS)
        self.started()
        now, desk = self.canvas().now, self.c.look.desk
        prep = self.make_prep()
        now.refresh()
        settle(2)
        frame = self.group()[1]["text"]
        desk._on_close(frame["id"])                                            # noqa: SLF001 - the frame's Close
        now.refresh()
        self.assertEqual(prep.ready_list(), [])                                # dropped: not kept, not offered
        self.assertIsNone(prep.ready(EventRef("work", "primary", "evt0001", at(14))))
        self.assertNotIn("prep", now._ids)                                     # noqa: SLF001
        self.assertEqual(prep_ahead.ReadyStore(Path(self.folder) / "prep_ready.json").all(), [])


if __name__ == "__main__":
    unittest.main()
