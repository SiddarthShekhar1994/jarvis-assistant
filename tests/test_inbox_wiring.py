"""Chief of staff E3 wiring: the morning inbox run (standing/inbox.py) inside the app.

The briefing's request gets today's counts ([autonomy] enabled and inbox on) and says nothing without them; a filed mail
is told by its tidy row only (no "Matched a mail / Told" row); the Radar card offers the Morning inbox with Documents off
and adds it at [autonomy] inbox_time; the tidy-up sign-in card shows for the account of a live Morning inbox agent;
Approvals "Done on my own today" has one line a run, "Filed N emails", with Undo all (each mail back through the Agents
screen's own tidy-up Undo; one that moved since is left and not counted) and "What I do on my own" has "Morning inbox" with
a Stop that turns [autonomy] inbox off. Qt runs offscreen; Gmail and Google are fakes; every name is invented."""

from __future__ import annotations

import dataclasses
import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from briefing_reader import approvals_view, rundown, standing_setup, standing_ui
from briefing_reader.config import AccountConfig, StandingConfig
from briefing_reader.standing import model, radar
from briefing_reader.standing.inbox import InboxCounts
from briefing_reader.standing.store import AppState, Definitions, StandingFiles, stamp
from tests.standing_fakes import AGENT_ID, STANDING_ON, consent, files_of, write_run
from tests.test_standing_tidy import FakeGoogle, FakeTidy
from tests.ui_fakes import NOW, AppHarness, fonts, settle

_app: QApplication | None = None
RUNDOWN_ON = "\n[briefing]\nrundown = true\n"
LABEL = "Label_101"
FILED = {"newsletter": 2, "receipt": 1, "alert": 0}


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_inbox_wiring", "-platform", "offscreen"])
    fonts()


def inbox_agent(alias: str = "work", status: str = model.STATUS_LIVE) -> model.Agent:
    return replace(radar.preset_agent(radar.preset_of("inbox"), [alias], calendar_ok=False, docs_dir=None, now=NOW,
                                      runs_per_day=5), status=status)


def save_agent(config, agent: model.Agent) -> None:
    Definitions(files_of(config)).save([agent], [])


def tidy_receipt(number: int, *, kind: str = "archive", at=None) -> dict:
    """A receipt of the morning inbox run: kind "tidy", holding the same tidy record a rule's does."""
    message = f"msg{number:08d}"
    add, remove = ([LABEL], ["INBOX"]) if kind == "archive" else (["STARRED"], [])
    after = ["UNREAD", LABEL] if kind == "archive" else ["INBOX", "UNREAD", "STARRED"]
    return {"id": f"{message}-{number}", "kind": "tidy", "sort": "newsletter" if kind == "archive" else "urgent",
            "account": "work", "message": message, "thread": f"thr{number:08d}", "msgid": f"m{number}@news.example",
            "from": "weekly@news.example", "name": "News Desk", "subject": f"Issue {number}",
            "received": stamp(NOW - timedelta(hours=9)),
            "tidy": {"kind": kind, "held": "", "done": True, "tidy": f"{number:012x}", "add": add, "remove": remove,
                     "before": ["INBOX", "UNREAD"], "after": after, "thread_stays": False,
                     "at": stamp(at or NOW - timedelta(minutes=9))}}


def inbox_counts(filed: int = 3, starred: int = 1) -> dict:
    return {"sorted": filed + starred + 2, "filed": {"newsletter": filed, "receipt": 0, "alert": 0}, "starred": starred,
            "drafted": 0, "kept": 2, "held": {}, "tidy_ids": [], "signin": False}


class BriefingTests(unittest.TestCase):

    def make(self, extra: str = "") -> AppHarness:
        harness = AppHarness(self, config_extra=RUNDOWN_ON + extra)
        harness.briefing()
        return harness

    def test_the_briefing_request_gets_the_counts_of_todays_inbox_run(self) -> None:
        harness = self.make()
        write_run(harness.config, job_kind="agent", job_id=AGENT_ID, job_name="Morning inbox", started=NOW,
                  inbox={"sorted": 7, "filed": FILED, "starred": 1, "drafted": 2, "kept": 1, "held": {},
                         "tidy_ids": [], "signin": False})
        request = harness.c.rundown._request(harness.c._briefing)
        counts = InboxCounts(FILED, 2, 1)
        self.assertEqual(request.inbox_say, rundown.inbox_sentence(counts))
        self.assertIn("While you slept I filed 3 emails", request.inbox_say)
        self.assertIn("INBOX what the morning inbox run did", request.prompt)

    def test_no_run_today_or_the_switch_off_the_request_says_nothing_of_it(self) -> None:
        harness = self.make()
        self.assertEqual(harness.c.rundown._request(harness.c._briefing).inbox_say, "")        # no run file
        write_run(harness.config, job_kind="agent", job_id=AGENT_ID, started=NOW - timedelta(days=1),
                  inbox=inbox_counts())
        self.assertEqual(harness.c.rundown._request(harness.c._briefing).inbox_say, "")        # yesterday's
        write_run(harness.config, job_kind="agent", job_id=AGENT_ID, started=NOW, inbox=inbox_counts())
        self.assertNotEqual(harness.c.rundown._request(harness.c._briefing).inbox_say, "")
        harness.c.config.autonomy.set_live("inbox", False)
        self.assertEqual(harness.c.rundown._request(harness.c._briefing).inbox_say, "")        # [autonomy] inbox off
        harness.c.config.autonomy.set_live("inbox", True)
        harness.c.config.autonomy.set_live("enabled", False)
        self.assertEqual(harness.c.rundown._request(harness.c._briefing).inbox_say, "")        # [autonomy] enabled off


class AddPresetTests(unittest.TestCase):

    def add(self, key: str = "inbox", *, docs: bool, inbox_time: str | None = "06:30"):
        data = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(data, ignore_errors=True))
        config = SimpleNamespace(data_dir=data, docs=SimpleNamespace(enabled=docs), standing=StandingConfig(),
                                 accounts={"work": SimpleNamespace(features=("gmail_read",))})
        if inbox_time is not None:
            config.autonomy = SimpleNamespace(inbox_time=inbox_time)
        return standing_setup.add_preset(key, config, None, now=NOW)

    def test_the_morning_inbox_needs_no_sheet_and_is_added_at_the_configured_time(self) -> None:
        outcome = self.add(docs=False)
        self.assertEqual(outcome.refusal, "")
        self.assertEqual((outcome.job.name, outcome.job.trigger.times, outcome.job.lands), ("Morning inbox", ("06:30",), ()))
        self.assertEqual(self.add(docs=True, inbox_time=None).job.trigger.times, ("05:00",))    # no table: its own time

    def test_the_sheet_presets_still_need_documents(self) -> None:
        outcome = self.add("internships", docs=False)
        self.assertEqual((outcome.job, outcome.refusal), (None, standing_setup.DOCS_OFF_TEXT))


class SignedIn:
    def __init__(self, sub: str) -> None:
        self.sub = sub

    def binding(self):  # type: ignore[no-untyped-def]
        return type("Binding", (), {"sub": self.sub, "email": "me@example.edu"})()

    def is_signed_in(self, feature: str | None = None) -> bool:
        return True


class RadarCardTests(unittest.TestCase):

    def setUp(self) -> None:
        self.app = AppHarness(self, config_extra=STANDING_ON + '\n[docs]\nenabled = false\n[autonomy]\ninbox_time = "06:30"\n')
        self.c = self.app.c
        self.s = self.c.standing
        self.c._locked = lambda: False
        self.s.busy_probe = lambda: False
        self.s.thread_runner = lambda work: work()
        self.s.start_runner = lambda: True
        self.c._google_accounts = {"work": SignedIn("sub-work-1")}
        self.app.reading(autoplay=False)
        self.s.reload()

    def card(self):  # type: ignore[no-untyped-def]
        return next((card for card in self.s.agents_info().cards if card.card_id == standing_ui.RADAR_CARD), None)

    def test_with_documents_off_the_radar_card_offers_the_morning_inbox_only(self) -> None:
        card = self.card()
        self.assertEqual([(b.action, b.text) for b in card.buttons], [("inbox", "Morning inbox"), ("hide", "Hide")])
        self.assertIn("morning inbox", card.title)
        self.s.add_preset_card("internships")                     # a sheet preset stays refused
        self.assertEqual(list(self.s.agents), [])
        self.assertIn(standing_ui.DOCS_OFF_TEXT, [text for text, _l, _id in self.s.agents_info().notes])

    def test_adding_it_makes_a_draft_at_inbox_time_and_the_card_goes(self) -> None:
        self.app.c.window.reading.agents_stage.notice_card(standing_ui.RADAR_CARD).button("inbox").click()
        (agent,) = self.s.agents
        self.assertEqual((agent.name, agent.status, agent.trigger.times), ("Morning inbox", model.STATUS_DRAFT, ("06:30",)))
        self.assertTrue(radar.is_inbox(agent))
        self.s._on_card(standing_ui.SETUP_CARD, "discard")
        self.assertEqual([b.action for b in self.card().buttons], ["inbox", "hide"])      # offered again

    def test_hidden_card_brings_its_link_back_with_documents_off(self) -> None:
        self.s._on_card(standing_ui.RADAR_CARD, "hide")
        self.assertIsNone(self.card())
        self.assertIn(standing_ui.RADAR_LINK, [link for _t, _l, link in self.s.agents_info().notes])


class ActivityRowTests(unittest.TestCase):

    def test_a_filed_mail_has_its_tidy_row_and_no_matched_a_mail_told_row(self) -> None:
        def prepare(config) -> None:
            save_agent(config, inbox_agent())
            consent(config)

        app = AppHarness(self, config_extra=STANDING_ON, prepare=prepare)
        app.reading(autoplay=False)
        app.c.standing.reload()
        write_run(app.config, job_kind="agent", job_id=model_id(app), job_name="Morning inbox",
                  receipts=[tidy_receipt(1), tidy_receipt(2, kind="star")], inbox=inbox_counts(1, 1))
        app.c.standing.reload()
        rows = [row.info() for row in app.c.window.reading.agents_stage.activity_rows()]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(info.key.endswith(":tidy") for info in rows))
        self.assertFalse(any("Matched" in info.text or info.state_text == "Told" for info in rows))
        self.assertEqual(sorted(info.state_text for info in rows), ["Archived", "Starred"])


def model_id(app: AppHarness) -> str:
    return app.c.standing.agents[0].id


class TidyCardTests(unittest.TestCase):

    def harness(self, extra: str = "", status: str = model.STATUS_LIVE):
        def prepare(config) -> None:
            save_agent(config, inbox_agent(status=status))
            consent(config)

        app = AppHarness(self, config_extra=STANDING_ON + extra, prepare=prepare)
        s = app.c.standing
        s.thread_runner = lambda work: work()
        s.config = dataclasses.replace(app.c.config, accounts={
            **app.c.config.accounts, "work": AccountConfig("work", features=("calendar", "gmail_send", "gmail_read",
                                                                              "gmail_tidy"))})
        google = FakeGoogle()
        google.signed_in = False
        s.tidy_accounts = lambda: {"work": google}
        app.reading(autoplay=False)
        s.reload()
        return app, google

    def test_a_live_morning_inbox_asks_for_its_accounts_tidy_up_sign_in(self) -> None:
        app, google = self.harness()
        stage = app.c.window.reading.agents_stage
        card = stage.notice_card(standing_ui.TIDY_CARD + "work")
        self.assertIsNotNone(card)
        info = next(c for c in app.c.standing.agents_info().cards if c.card_id == standing_ui.TIDY_CARD + "work")
        self.assertEqual(info.title, "Let Jarvis tidy work mail for your morning inbox")
        card.button("signin").click()
        settle()
        self.assertEqual(google.sign_ins, 1)
        self.assertTrue(AppState(files_of(app.config)).tidy_consented("work"))
        self.assertIsNone(stage.notice_card(standing_ui.TIDY_CARD + "work"))

    def test_no_card_while_it_is_a_draft_or_when_the_switches_are_off(self) -> None:
        app, _google = self.harness(status=model.STATUS_DRAFT)
        self.assertIsNone(app.c.window.reading.agents_stage.notice_card(standing_ui.TIDY_CARD + "work"))
        for key in ("inbox", "inbox_file"):
            app, _google = self.harness(extra=f"\n[autonomy]\n{key} = false\n")
            self.assertIsNone(app.c.window.reading.agents_stage.notice_card(standing_ui.TIDY_CARD + "work"), key)


class ApprovalsTests(unittest.TestCase):

    def setUp(self) -> None:
        def prepare(config) -> None:
            save_agent(config, inbox_agent())
            consent(config)

        self.app = AppHarness(self, config_extra=STANDING_ON, prepare=prepare)
        self.c = self.app.c
        self.s = self.c.standing
        self.c._locked = lambda: False
        self.s.busy_probe = lambda: False
        self.s.thread_runner = lambda work: work()
        self.client = FakeTidy()
        self.s.tidy_for = lambda alias: self.client
        self.app.reading(autoplay=False)
        self.s.reload()

    def run_of(self, *numbers: int, extra=()) -> str:
        for number in numbers:
            self.client.labels[f"msg{number:08d}"] = {"UNREAD", LABEL}
        run_id = write_run(self.app.config, job_kind="agent", job_id=self.s.agents[0].id, job_name="Morning inbox",
                           receipts=[*(tidy_receipt(number) for number in numbers), *extra],
                           inbox=inbox_counts(len(numbers), len(extra)))
        self.s.reload()
        return run_id

    def lines(self) -> list:
        return [item for item in self.c._own_items()[0] if item.key.startswith(approvals_view.INBOX_KEY)]

    def test_one_line_a_run_with_undo_all_and_it_reaches_the_screen_by_itself(self) -> None:
        run_id = self.run_of(1, 2, 3)
        (line,) = self.lines()
        self.assertEqual((line.key, line.text), (f"inbox:{run_id}", "Filed 3 emails"))
        (button,) = line.buttons
        self.assertEqual((button.what, button.text), (approvals_view.OWN_UNDO, "Undo all"))
        self.assertTrue(button.name)
        rows = self.c.window.reading.approvals_stage.queue.own_rows("done")           # no _sync_own call of the test's
        self.assertTrue(any(row.item.key == line.key for row in rows))

    def test_a_run_of_one_says_email_and_a_star_is_not_filing(self) -> None:
        self.run_of(1, extra=[tidy_receipt(9, kind="star")])
        self.assertEqual([line.text for line in self.lines()], ["Filed 1 email"])

    def test_undo_all_puts_each_filed_mail_back_through_the_tidy_undo_and_the_line_goes(self) -> None:
        run_id = self.run_of(1, 2, 3, extra=[tidy_receipt(9, kind="star")])
        self.client.labels["msg00000009"] = {"INBOX", "UNREAD", "STARRED"}
        self.c.on_own_requested(approvals_view.OWN_UNDO, f"inbox:{run_id}")
        settle()
        self.assertEqual(sorted(self.client.calls), [(f"msg{n:08d}", ("INBOX",), (LABEL,)) for n in (1, 2, 3)])
        state = AppState(files_of(self.app.config))
        self.assertTrue(all(state.is_undone(f"{run_id}:msg{n:08d}-{n}:tidy") for n in (1, 2, 3)))
        self.assertFalse(state.is_undone(f"{run_id}:msg00000009-9:tidy"))                # the star stays
        self.assertEqual(self.lines(), [])
        self.assertEqual(self.client.labels["msg00000002"], {"UNREAD", "INBOX"})

    def test_a_mail_that_moved_since_is_left_and_not_counted(self) -> None:
        run_id = self.run_of(1, 2, 3)
        self.client.labels["msg00000002"] = {"INBOX", "UNREAD"}                          # the owner moved it himself
        self.c.on_own_requested(approvals_view.OWN_UNDO, f"inbox:{run_id}")
        settle()
        self.assertEqual(sorted(call[0] for call in self.client.calls), ["msg00000001", "msg00000003"])
        self.assertEqual(self.lines(), [])                                               # nothing left to undo

    def test_yesterdays_run_is_not_in_done_today(self) -> None:
        write_run(self.app.config, job_kind="agent", job_id=self.s.agents[0].id, started=NOW - timedelta(days=1),
                  receipts=[tidy_receipt(1)], inbox=inbox_counts(1, 0))
        self.s.reload()
        self.assertEqual(self.lines(), [])

    def test_morning_inbox_is_listed_with_a_stop_that_turns_the_switch_off(self) -> None:
        key = f"{approvals_view.SWITCH_KEY}inbox"
        item = next(item for item in self.c._own_items()[1] if item.key == key)
        self.assertEqual(item.text, "Morning inbox")
        (stop,) = item.buttons
        self.assertEqual((stop.what, stop.text), (approvals_view.OWN_STOP, "Stop"))
        self.assertTrue(stop.name)
        self.assertTrue(self.c.config.autonomy.inbox)
        self.c.on_own_requested(approvals_view.OWN_STOP, key)
        self.assertFalse(self.c.config.autonomy.inbox)
        self.assertFalse(any(item.key == key for item in self.c._own_items()[1]))

    def test_not_listed_without_a_live_morning_inbox(self) -> None:
        agent = replace(self.s.agents[0], status=model.STATUS_PAUSED)
        Definitions(StandingFiles(self.c.config.data_dir)).save([agent], [])
        self.s.reload()
        self.assertFalse(any(item.key == f"{approvals_view.SWITCH_KEY}inbox" for item in self.c._own_items()[1]))


if __name__ == "__main__":
    unittest.main()
