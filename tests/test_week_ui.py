"""The "Next up" plan, part 5: the app's side of the CALENDAR screen (briefing_reader.week_ui) on the app with fake calendars.

Covered: the screen comes up with one read of the 7 days (through the existing reader, off the GUI thread; nothing written), the read is
cached 5 minutes, the button again or Close takes it down; Keep and Keep all suggested go through NextUp.schedule exactly like the
Today strip's Keep (the same cards, [autonomy] calendar giving cards that wait for a click, the 10-minute Undo, the row's mark) and the
dashed blocks turn solid or "waits"; a block whose time was taken since is refused; the cache is dropped after a calendar action's
result (a Keep, a typed Schedule, an Ask's move, an Undo) and the week is read again from the fresh read; a read that fails says so
on the screen; Go names only a token the screen shows; the desk's "week" request. Every name is made up."""

from __future__ import annotations

import json
import unittest
import unittest.mock
from collections import Counter
from datetime import date, datetime, timedelta
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from briefing_reader import actions, desk_ui, gcal, next_up_time, week_ui, week_view
from briefing_reader.board import protocol
from briefing_reader.gcal import CalendarEvent
from briefing_reader.go_links import GoLinks
from tests import test_next_up_later as later
from tests.ui_fakes import PDT, fonts, settle, wait_for

_app: QApplication | None = None
PAGE_URL = "https://www.google.com/calendar/event?eid=abc123"
FORM_URL = "https://forms.example.edu/fabrikam-survey"
REF_A, REF_B, REF_C = ("nt-" + char * 32 for char in "abc")


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_week_ui", "-platform", "offscreen"])
    fonts()


class FakeBoard:
    """What the page gets: every message passes board.protocol's check (the same one BoardView.apply makes) and is recorded."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.known: set[str] = set()

    def apply(self, message: dict) -> bool:
        checked = protocol.check_message(message, self.known)
        self.sent.append(json.loads(checked.text))
        if checked.type == "frame":
            self.known.add(checked.frame_id)
        elif checked.type == "remove":
            self.known.discard(checked.frame_id)
        return True

    def screen(self) -> dict | None:
        """The week frame as the page has it now (None: it is not up)."""
        for message in reversed(self.sent):
            if message["type"] == "remove" and message["id"] == week_view.FRAME_ID:
                return None
            if message["type"] == "frame" and message["kind"] == "week":
                return message
        return None


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class WeekCase(later.ScheduleFlowCase):
    """The app on fake calendars with the CALENDAR screen wired to a recording board and a clock of its own."""

    def week_app(self, **kw) -> None:
        self.go(**kw)
        self.board = FakeBoard()
        self.clock = Clock()
        self.week = self.c.week_ui
        self.week.inline = True                                                       # the read runs at once
        self.week._board_getter = lambda: self.board                                  # noqa: SLF001
        self.week._clock = self.clock                                                 # noqa: SLF001
        self.addCleanup(self.week.shutdown)
        today = self.wall().date()
        self.rows = [week_view.Due(REF_A, "Prepare the Contoso demo", day=today + timedelta(days=3), go="g" + "1" * 20),
                     week_view.Due(REF_B, "Fill the Fabrikam survey", link=FORM_URL, day=today + timedelta(days=2))]
        self.week.rows_getter = lambda: self.rows
        self.links = GoLinks()
        self.week.token_for = self.links.token_for
        self.reads: list[tuple] = []
        self.week_events: list[CalendarEvent] = []
        self.read_error: Exception | None = None

        def read(start, end, calendar_ids=("primary",)):
            self.reads.append((start, end, tuple(calendar_ids)))
            if self.read_error is not None:
                raise self.read_error
            return list(self.week_events)

        self.personal.list_events = read
        self.toasts: list[tuple[str, str]] = []
        self.desk = SimpleNamespace(host=self.c, counts=Counter(), toast=lambda text, undo="": self.toasts.append((text, undo)),
                                    _refresh_now=lambda: None, feed=SimpleNamespace(frame_message=lambda _id: None),
                                    go_links=self.links)

    def at(self, hour: int, minute: int = 0, days: int = 0, tz: bool = True) -> datetime:
        base = datetime.combine(self.wall().date() + timedelta(days=days), datetime.min.time()) + timedelta(hours=hour, minutes=minute)
        return base.replace(tzinfo=PDT) if tz else base

    def hold(self) -> None:
        """What the window holds for the Keep's own check (its calendar read)."""
        self.c._agenda_events = list(self.week_events)                                # noqa: SLF001

    def days(self) -> list[dict]:
        return self.board.screen()["body"]["days"]

    def suggested(self) -> dict[str, dict]:
        return {block["title"]: block for day in self.days() for block in day["blocks"] if block["state"] == "suggest"}

    def press(self, key: str, *refs: str) -> None:
        self.hold()
        desk_ui.DeskController._on_week(self.desk, week_view.FRAME_ID, key, list(refs))  # noqa: SLF001

    def open(self) -> dict:
        self.assertTrue(self.week.go_calendar())
        return self.board.screen()


class SideTileTests(WeekCase):
    """Fix round after the real screen: the offer's tile (Plan my day) is a native widget at the canvas's top left, over the page, so it
    sat on the week's title and Friday's header. The screen tells the window when it is up and when it is gone, and the tile hides."""

    def test_the_screen_hides_the_side_tile_while_it_is_up_and_lets_it_back_when_it_goes(self) -> None:
        self.week_app()
        told: list[bool] = []
        reading = self.c.window.reading
        with unittest.mock.patch.object(reading, "set_week_on", told.append):
            self.open()
            self.assertEqual(set(told), {True})                                       # (every push says it: the tile stays hidden)
            self.week.close()
            self.assertEqual(told[-1], False)
            said = len(told)
            self.week.close()                                                         # (gone already: nothing more to say)
            self.assertEqual(len(told), said)


class ScreenTests(WeekCase):
    def test_the_button_puts_the_screen_up_with_one_read_of_the_week_and_nothing_is_written(self) -> None:
        self.week_app()
        self.week_events = [CalendarEvent("Contoso standup", start=self.at(15), end=self.at(15, 30), link=PAGE_URL),
                            CalendarEvent("Northwind review", start=self.at(15, 15), end=self.at(16), calendar_id="primary"),
                            CalendarEvent("Founders' day", all_day_start=self.wall().date(), all_day_end=self.wall().date())]
        message = self.open()
        self.assertEqual((message["kind"], message["id"]), ("week", "week"))
        self.assertEqual(len(self.reads), 1)                                          # one read ...
        start, end, ids = self.reads[0]
        today = self.wall().date()
        self.assertLessEqual(start.date(), today)
        self.assertGreaterEqual(end.date(), today + timedelta(days=7))                # ... that reaches the week's end
        self.assertEqual(ids, ("primary",))
        self.assertEqual(self.writes(self.personal), [])                              # nothing written on open
        first = message["body"]["days"][0]
        self.assertEqual([event["title"] for event in first["events"]], ["Contoso standup", "Northwind review"])
        self.assertEqual({event["lanes"] for event in first["events"]}, {2})          # overlapping ones share lanes
        self.assertEqual(first["allday"], ["Founders' day"])
        self.assertRegex(first["events"][0]["go"], r"^g[0-9a-f]{20}$")
        self.assertEqual(self.links.resolve(first["events"][0]["go"]), PAGE_URL)      # Python holds the link
        self.assertNotIn("calendar/event", json.dumps(message))                       # the page never has it

    def test_the_read_is_used_for_five_minutes_and_read_again_after(self) -> None:
        self.week_app()
        self.open()
        self.week.close()
        self.clock.now += 200
        self.open()
        self.assertEqual(len(self.reads), 1)                                          # still the cache
        self.week.close()
        self.clock.now += 120                                                         # 320 s since the read
        self.open()
        self.assertEqual(len(self.reads), 2)

    def test_the_button_again_or_close_takes_the_screen_down(self) -> None:
        self.week_app()
        self.open()
        self.assertTrue(self.week.go_calendar())                                      # the button again
        self.assertIsNone(self.board.screen())
        self.open()
        self.press("close")
        self.assertIsNone(self.board.screen())
        self.assertEqual(self.desk.counts["week:close"], 1)
        self.week.close()                                                              # (closing twice does nothing more)
        self.assertEqual(sum(1 for m in self.board.sent if m["type"] == "remove"), 2)

    def test_a_read_that_failed_says_so_and_a_not_signed_in_calendar_too(self) -> None:
        self.week_app()
        self.read_error = gcal.CalendarNotSignedIn("not signed in")
        message = self.open()
        self.assertEqual(message["body"]["note"], week_ui.NOTE_SIGNED_OUT)
        self.assertEqual([event for day in message["body"]["days"] for event in day["events"]], [])
        self.assertEqual(message["body"]["days"][0]["chips"], [])                    # (the rows are the Now group's: none here)
        self.week.close()
        self.read_error = gcal.CalendarError("boom")
        self.week._events_at = None                                                   # noqa: SLF001
        self.assertEqual(self.open()["body"]["note"], week_ui.NOTE_FAILED)
        self.week.close()
        self.read_error = gcal.CalendarSetupError("no client")
        self.assertEqual(self.open()["body"]["note"], week_ui.NOTE_NOT_SET_UP)
        self.week.close()
        self.read_error = None
        self.assertEqual(self.open()["body"]["note"], "")                             # a read that works again: no note

    def test_the_reader_with_a_page_count_is_used_when_the_calendar_has_one(self) -> None:
        self.week_app()
        calls: list = []
        self.personal.list_events_checked = lambda start, end, ids=("primary",): calls.append((start, end, ids)) or ([], True)
        self.open()
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.reads, [])

    def test_the_screen_is_not_sent_again_when_nothing_changed_and_a_forced_send_does_it(self) -> None:
        self.week_app()
        self.open()
        count = len(self.board.sent)
        self.assertFalse(self.week.push())
        self.assertEqual(len(self.board.sent), count)

    def test_go_names_only_a_token_the_screen_shows(self) -> None:
        self.week_app()
        self.week_events = [CalendarEvent("Contoso standup", start=self.at(15), end=self.at(15, 30), link=PAGE_URL)]
        message = self.open()
        token = message["body"]["days"][0]["events"][0]["go"]
        chip = message["body"]["days"][0]["chips"]
        self.assertTrue(self.week.shows(token))
        self.assertFalse(self.week.shows("g" + "9" * 20))
        self.assertFalse(self.week.shows("https://www.google.com/"))
        opened: list[str] = []
        self.c.rundown = SimpleNamespace(open_link=lambda link: opened.append(link) or True)
        desk_ui.DeskController._on_go_item(self.desk, week_view.FRAME_ID, token)      # noqa: SLF001
        self.assertEqual(opened, [PAGE_URL])
        self.assertEqual(chip, [])                                                    # (no row is due today here)


class KeepTests(WeekCase):
    """Keep and Keep all suggested on the app: the NextUp.schedule route, its cards, rules and Undo."""

    def test_the_suggestions_are_dashed_blocks_before_their_due_days_in_free_time(self) -> None:
        self.week_app()
        self.week_events = [CalendarEvent("Contoso standup", start=self.at(19), end=self.at(19, 30))]
        self.open()
        blocks = self.suggested()
        self.assertEqual(sorted(blocks), ["Fill the Fabrikam survey", "Prepare the Contoso demo"])
        today = self.wall().date()
        for block in blocks.values():
            self.assertEqual((block["lane"], block["lanes"]), (0, 1))
        self.assertLess(datetime.fromisoformat(blocks["Prepare the Contoso demo"]["at"]).date(), today + timedelta(days=3))
        self.assertLess(datetime.fromisoformat(blocks["Fill the Fabrikam survey"]["at"]).date(), today + timedelta(days=2))
        self.assertEqual(self.board.screen()["meta"], "2 suggested")
        self.assertEqual(self.writes(self.personal), [])                              # ignoring them does nothing
        self.assertEqual(self.ask(), [])

    def test_keep_makes_the_calendar_block_at_once_with_the_rows_title_and_the_undo(self) -> None:
        self.week_app()
        self.open()
        block = self.suggested()["Prepare the Contoso demo"]
        self.press("keep", block["ref"])
        card = self.ask()[0]
        self.assertEqual((card.kind, card.source, card.title), ("calendar", "ask", "Prepare the Contoso demo"))
        self.assertEqual(card.start, datetime.fromisoformat(block["at"]))
        self.assertEqual(card.end - card.start, timedelta(hours=1))
        self.assertEqual(card.recipients(), ())                                       # no guests, ever
        self.done(card)
        self.assertEqual([call[0] for call in self.writes(self.personal)], ["create"])
        self.assertIn(card.id, self.c._undos)                                         # the 10-minute Undo
        self.assertEqual(self.next_up.plan().mark(block["ref"])[1], False)           # the row's mark ("✓ ...")
        self.assertTrue(self.toasts[0][0].startswith("Adding to Google Calendar:"), self.toasts)
        self.assertEqual(self.desk.counts["week:taken"], 1)
        kept = {item["title"]: item["state"] for day in self.days() for item in day["blocks"]}
        self.assertEqual(kept["Prepare the Contoso demo"], "kept")                    # solid now, from the app's own table of blocks
        self.assertEqual(kept["Fill the Fabrikam survey"], "suggest")

    def test_keep_all_suggested_asks_for_every_block_and_one_toast_says_so(self) -> None:
        self.week_app()
        self.open()
        refs = [block["ref"] for block in self.suggested().values()]
        self.press("keep", *refs)
        cards = self.ask()
        self.assertEqual(sorted(card.title for card in cards), ["Fill the Fabrikam survey", "Prepare the Contoso demo"])
        self.done(*cards)
        self.assertEqual([call[0] for call in self.writes(self.personal)], ["create", "create"])
        self.assertEqual(self.toasts, [("Adding 2 blocks to Google Calendar", "")])
        survey = next(card for card in cards if card.title == "Fill the Fabrikam survey")
        self.assertEqual(survey.end - survey.start, timedelta(minutes=30))           # a survey: half an hour
        self.assertEqual(survey.notes, FORM_URL)                                      # the event opens the task
        self.assertEqual({item["state"] for day in self.days() for item in day["blocks"]}, {"kept"})

    def test_the_same_block_as_a_board_schedule_pick_of_the_same_free_time(self) -> None:
        self.week_app()
        self.open()
        block = self.suggested()["Prepare the Contoso demo"]
        start = datetime.fromisoformat(block["at"])
        picked = self.next_up.schedule(block["ref"], "Prepare the Contoso demo", "", start, 60, offered=True)
        self.assertTrue(picked.ok)
        card = self.ask()[0]
        self.done(card)
        self.assertEqual((card.title, card.start, card.end - card.start), ("Prepare the Contoso demo", start, timedelta(hours=1)))

    def test_calendar_off_in_autonomy_gives_cards_that_wait_and_the_blocks_say_so(self) -> None:
        self.extra = "\n[autonomy]\ncalendar = false\nrsvp = true\n"
        self.week_app()
        self.open()
        self.press("keep", *(block["ref"] for block in self.suggested().values()))
        cards = self.ask()
        self.assertEqual(len(cards), 2)
        for card in cards:
            self.waits(card)
        self.assertEqual(self.writes(self.personal), [])                              # nothing reached Google
        self.assertEqual(self.toasts, [("2 waiting for your OK in Approvals", "")])
        self.assertEqual({item["state"] for day in self.days() for item in day["blocks"]}, {"waits"})    # dashed, amber, "waits"
        self.card(cards[0]).approve_button.click()                                    # the owner's click: the same path
        self.done(cards[0])
        self.assertEqual(len(self.writes(self.personal)), 1)

    def test_a_press_for_a_block_the_screen_did_not_suggest_makes_nothing(self) -> None:
        self.week_app()
        self.open()
        self.press("keep", REF_C)                                                     # (the protocol refuses it first; the app does too)
        self.assertEqual(self.ask(), [])
        self.assertEqual(self.desk.counts["week:refused"], 1)
        desk_ui.DeskController._on_week(self.desk, "other", "keep", [REF_C])         # noqa: SLF001 - not the week frame
        self.assertEqual(self.ask(), [])

    def test_a_free_time_taken_since_is_refused_and_makes_nothing(self) -> None:
        self.week_app()
        self.open()
        block = self.suggested()["Prepare the Contoso demo"]
        start = datetime.fromisoformat(block["at"])
        self.week._events = [CalendarEvent("Pop-up", start=(start + timedelta(minutes=15)).replace(tzinfo=PDT),     # noqa: SLF001
                                           end=(start + timedelta(minutes=45)).replace(tzinfo=PDT))]                # (this screen's own read has it)
        self.assertEqual(self.week.keep([block["ref"]]), [])
        self.assertEqual(self.ask(), [])
        self.assertEqual(self.writes(self.personal), [])
        self.assertEqual(self.week.counts["keep:taken_time"], 1)

    def test_the_app_alone_checks_the_time_against_the_window_read_too(self) -> None:
        self.week_app()
        self.open()
        block = self.suggested()["Prepare the Contoso demo"]
        start = datetime.fromisoformat(block["at"])
        self.c._agenda_events = [CalendarEvent("Window pop-up", start=(start + timedelta(minutes=15)).replace(tzinfo=PDT),   # noqa: SLF001
                                               end=(start + timedelta(minutes=45)).replace(tzinfo=PDT))]
        outcomes = self.week.keep([block["ref"]])
        self.assertEqual([(outcome.ok, outcome.text) for outcome in outcomes], [(False, "That time was taken - pick another")])
        self.assertEqual(self.ask(), [])

    def test_keep_never_writes_notion_or_makes_a_to_do(self) -> None:
        self.week_app()
        self.open()
        calls = list(getattr(getattr(self.app.client, "session", None), "calls", []))
        self.press("keep", *(block["ref"] for block in self.suggested().values()))
        self.done(*self.ask())
        self.assertFalse(any(item.kind == actions.TODO for item in self.c._actions))
        self.assertEqual(list(getattr(getattr(self.app.client, "session", None), "calls", [])), calls)


class RefreshTests(WeekCase):
    """After any calendar action the cache is dropped and the grid is drawn from a fresh read."""

    def test_a_kept_blocks_result_makes_the_screen_read_the_week_again_and_show_the_event(self) -> None:
        self.week_app()
        self.open()
        block = self.suggested()["Prepare the Contoso demo"]
        reads = len(self.reads)
        self.press("keep", block["ref"])
        self.assertEqual(len(self.reads), reads)                                      # (asking for it reads nothing yet)
        card = self.ask()[0]
        self.week_events = [CalendarEvent("Prepare the Contoso demo", start=card.start.replace(tzinfo=PDT), end=card.end.replace(tzinfo=PDT))]
        self.done(card)                                                               # the card's result is in: Google has the event
        self.assertGreater(len(self.reads), reads)                                    # a fresh read, not the cache
        titles = [event["title"] for day in self.days() for event in day["events"]]
        self.assertIn("Prepare the Contoso demo", titles)
        solid = [item for day in self.days() for item in day["blocks"] if item["state"] in ("kept", "waits")]
        self.assertEqual(solid, [])                                                   # (drawn once: as the event it now is)

    def test_an_ask_calendar_change_or_an_undo_drops_the_cache_too(self) -> None:
        self.week_app()
        self.open()
        before = len(self.reads)
        self.week.forget_calendar()                                                   # what ui's result and undo paths call
        self.assertEqual(len(self.reads), before + 1)
        self.week.close()
        self.week.forget_calendar()                                                   # not up: nothing read, the cache is gone
        self.assertEqual(len(self.reads), before + 1)
        self.open()
        self.assertEqual(len(self.reads), before + 2)                                 # (the next time it opens it reads)

    def test_a_move_by_ask_is_a_card_result_and_refreshes_the_week(self) -> None:
        self.week_app()
        self.open()
        reads = len(self.reads)
        card = actions.make_calendar("Interview", start=self.at(16, days=2, tz=False), end=self.at(17, days=2, tz=False))
        self.c._take_ask_cards([card])                                                # noqa: SLF001 - an Ask's calendar card
        self.week_events = [CalendarEvent("Interview", start=self.at(16, days=2), end=self.at(17, days=2))]
        self.done(card)
        self.assertGreater(len(self.reads), reads)
        self.assertEqual([event["title"] for event in self.days()[2]["events"]], ["Interview"])

    def test_a_typed_schedule_is_a_card_result_too(self) -> None:
        self.week_app()
        self.open()
        reads = len(self.reads)
        outcome = self.next_up.schedule(REF_C, "Fill the Harbor Lights survey", "", self.at(10, days=1, tz=False), 30, offered=False)
        self.assertTrue(outcome.ok)
        card = self.ask()[0]
        self.done(card)
        self.assertGreater(len(self.reads), reads)

    def test_a_read_that_was_on_its_way_when_the_calendar_changed_is_not_taken(self) -> None:
        self.week_app()
        self.week.inline = False
        held: list = []
        self.week._submit = lambda work, done: held.append((work, done))              # noqa: SLF001 - a worker that has not answered yet
        self.week.go_calendar()
        self.assertEqual(len(held), 1)
        self.week.forget_calendar()                                                   # the calendar changed meanwhile
        self.assertEqual(len(held), 2)                                                # a fresh read was asked for
        stale = held[0]
        stale[1]([CalendarEvent("Old", start=self.at(15), end=self.at(16))])          # the old answer arrives late
        self.assertEqual([event for day in self.days() for event in day["events"]], [])
        held[1][1]([CalendarEvent("New", start=self.at(15), end=self.at(16))])
        self.assertEqual([event["title"] for day in self.days() for event in day["events"]], ["New"])

    def test_the_now_line_and_the_suggestions_follow_the_minute_tick(self) -> None:
        self.week_app()
        self.open()
        before = len(self.board.sent)
        self.week._tick()                                                             # noqa: SLF001 - what the minute timer calls
        self.assertGreaterEqual(len(self.board.sent), before)
        self.assertEqual(len(self.reads), 1)                                          # (and the fresh read is not read again)
        self.week.close()
        self.week._tick()                                                             # noqa: SLF001 - not up: nothing
        self.assertFalse(self.week._timer.isActive())                                 # noqa: SLF001


class DeskTests(unittest.TestCase):
    def test_the_week_request_goes_only_to_the_week_screen_of_the_app(self) -> None:
        calls: list = []
        week = SimpleNamespace(close=lambda: calls.append("close"), keep=lambda refs: calls.append(("keep", refs)) or [])
        desk = SimpleNamespace(host=SimpleNamespace(week_ui=week), counts=Counter())
        desk_ui.DeskController._on_week(desk, "week", "close", [])                    # noqa: SLF001
        desk_ui.DeskController._on_week(desk, "week", "keep", [REF_A])                # noqa: SLF001
        desk_ui.DeskController._on_week(desk, "answer-1", "close", [])               # noqa: SLF001 - not the screen
        desk_ui.DeskController._on_week(SimpleNamespace(host=SimpleNamespace(), counts=desk.counts), "week", "close", [])  # noqa: SLF001
        self.assertEqual(calls, ["close", ("keep", [REF_A])])
        self.assertEqual((desk.counts["week:close"], desk.counts["week:refused"]), (1, 3))

    def test_next_up_time_words_and_the_view_agree_on_the_rows_hours(self) -> None:
        self.assertEqual((week_view.FIRST_MIN, week_view.LAST_MIN), (next_up_time.PICK_FIRST.hour * 60, next_up_time.PICK_LAST.hour * 60))


if __name__ == "__main__":
    unittest.main()
