"""Chief of staff E6 wiring: the meeting brief made ahead (prep_ahead.py) inside the real app (ui.py).

A meeting with a guest that is two hours away starts one background prep run on the productivity tick: no YOU entry, no
tab change, nothing said, the briefing not paused, no card put up, and the brief is stored. The 15-minute offer then says
"Your prep for 2 PM is ready." and its click shows the stored brief with no run (the run's own brief entry and its Reply
card, as a click-made brief shows them; after a restart the stored text). Approvals "What I do on my own" lists
"Meeting prep 2 hours before" with a Stop that turns ``[autonomy] prep`` off, and "Done on my own today" has a line while
a brief is stored. With the switch off nothing starts. Qt runs offscreen; fakes only; every name and address is invented."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from unittest import mock

from PySide6.QtWidgets import QApplication

from briefing_reader import approvals_view, hud, prep_ahead, ui
from briefing_reader.actions import REPLY, SOURCE_ASK
from briefing_reader.ask.modes import MODE_PREP
from briefing_reader.gcal import EventBrief, Guest
from tests.ask_fakes import FakeReader, gmail_message, gmail_thread, plan_stream
from tests.ui_fakes import GUEST, PDT, AppHarness, HarnessClock, fonts, settle, wait_for

_app: QApplication | None = None
TITLE = "Zq7 Sync"
SUBJECT = "Zq7subj Budget numbers"
SAM = Guest(GUEST, "Sam Example", "accepted")
REPLY_LINE = ("Reply: acct=work | thread=thr0000777 | msgid=<CAB7@mail.example.com> | gmid= | to=" + GUEST + " | cc= | "
              "subject=Re: " + SUBJECT + " | replied=no | due= | link= | body=Hi Sam,\\nI'll send them today.\\nThanks")
ANSWER = {"say": "Sam waits on the numbers.",
          "threads": [{"thread": "thr0000777", "summary": "Zq7brief Sam asked for the Q3 numbers.",
                       "waiting_on": "owner"}],
          "open": [{"text": "Send Sam the Q3 numbers.", "thread": "thr0000777"}],
          "points": ["Agree the demo date."], "lines": [REPLY_LINE]}
LIVE_OFF = "\n[live]\nbackground = false\n"


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_prep_wiring", "-platform", "offscreen"])
    fonts()


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 10, 4, hour, minute, tzinfo=PDT)


def meeting(event_id: str = "evt0001", start: datetime | None = None, minutes: int = 30) -> EventBrief:
    start = start or at(14)
    return EventBrief(event_id, "primary", TITLE, start=start, end=start + timedelta(minutes=minutes),
                      organizer_self=True, organizer_email="me@example.edu", guests=(SAM,), self_response="accepted")


def sam_thread() -> dict:
    return gmail_thread("thr0000777", [gmail_message(
        "msg0000777", sender=f"Sam Example <{GUEST}>", to="me@example.edu", subject=SUBJECT,
        body="Could you send me the Q3 numbers?", msgid="<CAB7@mail.example.com>", at_ms=1791100000000)])


class WiringCase(unittest.TestCase):
    def make(self, start: datetime = at(12, 0), *, config_extra: str = "", work: list | None = None) -> AppHarness:
        self.reader = FakeReader("work", {"thr0000777": sam_thread()}, found_for={GUEST: ["thr0000777"]})
        app = AppHarness(self, runs=(plan_stream(ANSWER),), readers={"work": self.reader}, productivity=True,
                         config_extra=LIVE_OFF + config_extra, clock=HarnessClock(start))
        patch = mock.patch.object(prep_ahead, "AUTO_PREP", True)       # the harness switches it off; this is the real thing
        patch.start()
        self.addCleanup(patch.stop)
        app.calendars["work"].briefs = list(work if work is not None else [meeting()])
        app.calendars["personal"].briefs = []
        app.reading(autoplay=False)
        app.c.ask.start()
        self.assertTrue(wait_for(lambda: app.c.ask.ready is not None and app.c.ask.caps is not None), "readiness")
        self.app, self.c, self.reading = app, app.c, app.c.window.reading
        self.prep = self.c._prep_ahead
        self.assertIsNotNone(self.prep)
        return app

    def tick(self, minutes: float = 1) -> None:
        self.app.clock.advance(minutes)
        self.c.productivity.tick()
        settle()

    def prepare_ahead(self) -> None:
        """Two hours before: the background brief runs and is stored."""
        self.tick(1)
        self.assertTrue(wait_for(lambda: bool(self.prep.ready_list()), 10), "the brief was stored")
        settle()

    def entries(self) -> list:
        return self.reading.conversation.entry_widgets()

    def offer_entries(self) -> list:
        return [entry for entry in self.entries() if entry.link()[1].startswith(ui.OFFER_LINK)]

    def prep_cards(self) -> list:
        return [action for action in self.c._actions if action.mode == MODE_PREP]


class BackgroundRunTests(WiringCase):
    def test_a_due_meeting_starts_one_quiet_background_run(self) -> None:
        self.make(at(11, 59))
        self.c._prod_hint_checked = True                                    # (the one-time "minimise instead of Done" hint)
        tab = self.reading.current_tab()
        entries_before = len(self.entries())
        spoken_before = len(self.app.voice.said)
        paused: list[str] = []
        with mock.patch.object(self.c, "_voice_call", side_effect=lambda name, *a, **k: paused.append(name)), \
                self.assertLogs("briefing_reader", level="INFO") as logs:
            self.tick(1)                                                    # 12:00: two hours before 2 PM
            seen_busy: list[bool] = []
            self.assertTrue(wait_for(lambda: bool(self.prep.ready_list()), 10), "the brief was stored")
            settle()
            seen_busy.append(self.c._ack_timer.isActive())
        self.assertEqual(len(self.app.factory.runner.started), 1)           # exactly one run
        self.assertEqual(len(self.entries()), entries_before)               # no YOU entry, no brief entry
        self.assertEqual(self.reading.current_tab(), tab)                   # no tab change
        self.assertEqual(len(self.app.voice.said), spoken_before)           # nothing said
        self.assertNotIn("owner_acted", paused)                             # the briefing is not paused
        self.assertEqual(seen_busy, [False])                                # no "One moment, sir." timer
        self.assertEqual(self.prep_cards(), [])                             # no Reply card put up yet
        self.assertFalse(self.prep.running)
        brief, = self.prep.ready_list()
        self.assertIn("Sam Example", brief.who)
        self.assertTrue(any("Q3 numbers" in line for line in brief.open + brief.threads))
        for secret in ("Zq7", "Sam", GUEST, "Q3", "thr0000777"):
            self.assertNotIn(secret, "\n".join(logs.output))
        self.tick(1)
        self.assertEqual(len(self.app.factory.runner.started), 1)           # once per meeting
        self.assertFalse(self.c.ask.busy)

    def test_nothing_starts_before_the_window(self) -> None:
        self.make(at(10, 0))
        self.tick(30)                                                       # 10:30: 3.5 hours before
        self.assertEqual(self.app.factory.runner.started, [])

    def test_nothing_starts_with_the_switch_off(self) -> None:
        self.make(at(11, 59), config_extra="\n[autonomy]\nprep = false\n")
        self.tick(1)
        self.assertEqual(self.app.factory.runner.started, [])
        self.assertEqual(self.prep.ready_list(), [])

    def test_the_owners_own_ask_is_not_taken_for_the_background_run(self) -> None:
        self.make(at(11, 0))
        bar = self.reading.command_bar
        bar.set_text("prep me for Zq7 Sync")
        bar.input.returnPressed.emit()
        settle()
        self.assertTrue(wait_for(lambda: not self.c.ask.busy, 10))
        settle()
        self.assertEqual(len(self.prep_cards()), 1)                         # a click-made brief puts its card up
        self.assertEqual(self.prep.ready_list(), [])                        # and stores nothing


class OfferTests(WiringCase):
    def test_the_offer_says_it_is_ready_and_its_click_shows_the_stored_brief_with_no_run(self) -> None:
        self.make(at(11, 59))
        self.prepare_ahead()
        runs = len(self.app.factory.runner.started)
        self.app.clock.set(at(13, 44))
        self.c.productivity.tick()
        self.tick(1)                                                        # 13:45: the 15-minute offer
        entry, = self.offer_entries()
        self.assertEqual(entry.entry[2], "Your prep for 2 PM is ready.")
        self.assertEqual(entry.link()[0], "Prepare brief")
        entry.link_button.click()
        settle()
        self.assertEqual(len(self.app.factory.runner.started), runs)        # nothing ran
        self.assertFalse(self.c.ask.busy)
        self.assertEqual(entry.entry[2], "Brief ready below (1:45 PM).")
        text = [shown.entry[2] for shown in self.entries()]
        self.assertTrue(any(line.startswith(f"Brief: {TITLE}") for line in text))
        card, = self.prep_cards()                                            # its Reply, only now, as a click-made brief
        self.assertEqual((card.kind, card.source), (REPLY, SOURCE_ASK))
        self.assertEqual(self.prep.ready_list(), [])                        # opened: not kept
        self.assertEqual(self.reader.reads, ["thr0000777"])                 # the one read was the background run's

    def test_after_a_restart_the_stored_text_is_shown_and_still_nothing_runs(self) -> None:
        self.make(at(11, 59))
        self.prepare_ahead()
        runs = len(self.app.factory.runner.started)
        self.prep._held.clear()                                             # the run's own outcome is memory only
        self.app.clock.set(at(13, 44))
        self.c.productivity.tick()
        self.tick(1)
        entry, = self.offer_entries()
        self.assertEqual(entry.entry[2], "Your prep for 2 PM is ready.")
        entry.link_button.click()
        settle()
        self.assertEqual(len(self.app.factory.runner.started), runs)
        shown = [one.entry[2] for one in self.entries()]
        self.assertTrue(any(line.startswith(f"Brief: {TITLE}") for line in shown))
        self.assertTrue(any("Q3 numbers" in line for line in shown))        # the stored brief's own words
        self.assertEqual(self.prep.ready_list(), [])
        self.assertEqual(self.prep_cards(), [])                             # no run, so no card

    def test_the_offer_without_a_stored_brief_is_the_old_one(self) -> None:
        self.make(at(13, 30), config_extra="\n[autonomy]\nprep = false\n")
        self.tick(15)
        entry, = self.offer_entries()
        self.assertIn("Shall I prepare a brief?", entry.entry[2])
        self.assertNotIn("is ready", entry.entry[2])


class ApprovalsListTests(WiringCase):
    def rules(self) -> list:
        return self.c._own_items()[1]

    def done(self) -> list:
        return self.c._own_items()[0]

    def test_the_job_is_listed_with_a_stop_and_a_done_line_while_a_brief_is_stored(self) -> None:
        self.make(at(11, 59))
        item = next(item for item in self.rules() if item.key == f"{approvals_view.SWITCH_KEY}prep")
        self.assertEqual(item.text, "Meeting prep 2 hours before")
        stop, = item.buttons
        self.assertEqual((stop.what, stop.text), (approvals_view.OWN_STOP, "Stop"))
        self.assertTrue(stop.name)                                          # an accessible name
        self.assertEqual(self.done(), [])
        self.prepare_ahead()
        line, = [one for one in self.done() if one.key.startswith("prep:")]
        self.assertEqual(line.text, f"Prep for 2:00 PM {TITLE}")
        self.assertEqual(line.buttons, ())                                  # nothing to undo
        self.assertEqual(line.stamp, "12:00")
        self.reading.set_tab(ui.SCREEN_APPROVALS)
        settle()
        rows = self.reading.approvals_stage.queue.own_rows("rules")
        self.assertTrue(any(row.item.key == f"{approvals_view.SWITCH_KEY}prep" for row in rows))
        self.assertTrue(any(row.item.key.startswith("prep:") for row in self.reading.approvals_stage.queue.own_rows("done")))
        self.prep.drop(line.key[len("prep:"):])                             # "Not now" drops it: the line goes
        self.c._sync_own()
        self.assertEqual([one for one in self.done() if one.key.startswith("prep:")], [])

    def test_stop_turns_the_switch_off_and_the_line_goes(self) -> None:
        self.make(at(11, 59))
        self.assertTrue(self.c.config.autonomy.prep)
        self.c.on_own_requested(approvals_view.OWN_STOP, f"{approvals_view.SWITCH_KEY}prep")
        self.assertFalse(self.c.config.autonomy.prep)
        self.assertFalse(any(item.key == f"{approvals_view.SWITCH_KEY}prep" for item in self.rules()))
        self.tick(1)
        self.assertEqual(self.app.factory.runner.started, [])                # and nothing is prepared any more

    def test_it_is_not_listed_while_the_switch_is_off(self) -> None:
        self.make(at(11, 59), config_extra="\n[autonomy]\nprep = false\n")
        self.assertFalse(any(item.key == f"{approvals_view.SWITCH_KEY}prep" for item in self.rules()))


if __name__ == "__main__":
    unittest.main()
