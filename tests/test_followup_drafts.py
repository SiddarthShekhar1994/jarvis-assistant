"""Less friction C3: the oldest waiting follow-up is drafted in the background, and Hide is three days with no question.

Pure parts first (the ledger, which item is next); then the app (AppHarness, fake Gmail, FakeRunner as Claude): the
oldest WAITING ON YOU row gets one draft and a ready Reply card, a second one waits until the first is handled, a
changed thread drops the draft, the daily cap, the quiet gates, a background draft makes no YOU entry / tab change /
speech, and the Hide button hides for exactly 3 days with no question and an Undo. Qt offscreen; every name, subject and
address is invented."""

from __future__ import annotations

import contextlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from briefing_reader import followup_drafts, hud, persona, ui
from briefing_reader.followups import WAITING, FollowupItem
from briefing_reader.followups_view import UNDO_LINK
from tests.ask_fakes import FakeScanReader, gmail_message, gmail_thread, plan_stream
from tests.test_followups_app import ANA, OWN, SAY, SUBJECT, FollowupsAppCase, at_ms, setUpModule  # noqa: F401
from tests.ui_fakes import NOW, settle, wait_for

CARA = "cara.fu@example.org"
SUBJECT_2 = "Zq7subj Poster files"
UTC = timezone.utc


def reply_line(thread: str, msgid: str, to: str, subject: str, body: str) -> str:
    return (f"Reply: acct=work | thread={thread} | msgid={msgid} | gmid= | to={to} | cc= | subject=Re: {subject} | "
            f"replied=no | due= | link= | body={body}")


LINE_1 = reply_line("thrwait001", "<CAW1@mail.example.org>", ANA, SUBJECT, "Hi Ana,\\nConfirmed.\\nThanks")
LINE_2 = reply_line("thrwait002", "<CAW2@mail.example.org>", CARA, SUBJECT_2, "Hi Cara,\\nSent today.\\nThanks")


def draft(line: str) -> list[str]:
    return plan_stream({"say": SAY, "question": "", "lines": [line]})


def item(key: str, *, kind: str = WAITING, row: str = "") -> FollowupItem:
    return FollowupItem(row_id=row or key, key=key, kind=kind, alias="work", thread_id="t" + key, last_gmail_id="m",
                        since=datetime(2026, 10, 1, tzinfo=UTC))


class LedgerTests(unittest.TestCase):
    def test_counts_a_day_and_remembers_keys(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "followup_drafts.json"
            ledger = followup_drafts.DraftLedger(path)
            now = datetime(2026, 10, 4, 13, 0).astimezone()
            self.assertEqual(ledger.made_today(now.date()), 0)
            ledger.record("a" * 32, now)
            ledger.record("b" * 32, now)
            self.assertEqual(ledger.made_today(now.date()), 2)
            self.assertEqual(ledger.made_today((now + timedelta(days=1)).date()), 0)
            again = followup_drafts.DraftLedger(path)
            self.assertTrue(again.has("a" * 32) and not again.has("c" * 32))
            self.assertEqual(again.made_today(now.date()), 2)
            text = path.read_text(encoding="ascii")
            self.assertNotIn("\r", text)
            self.assertEqual(sorted(json.loads(text)["made"]), ["a" * 32, "b" * 32])   # hashes only
            again.record("c" * 32, now + timedelta(days=40))                          # a day on: the old ones go
            self.assertFalse(again.has("a" * 32))
            self.assertEqual(again.made_today((now + timedelta(days=40)).date()), 1)

    def test_a_bad_file_is_empty(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "followup_drafts.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertLogs("briefing_reader", level="WARNING"):
                ledger = followup_drafts.DraftLedger(path)
            self.assertFalse(ledger.has("a" * 32))


class PickTests(unittest.TestCase):
    def pick(self, rows, *, drafted=(), waiting=(), checking=()):
        return followup_drafts.pick(rows, has_draft=lambda one: one.row_id in waiting, made=lambda key: key in drafted,
                                    checking=lambda row: row in checking)

    def test_the_oldest_not_drafted_one(self) -> None:
        rows = [item("a"), item("b"), item("c")]
        self.assertEqual(self.pick(rows).key, "a")
        self.assertEqual(self.pick(rows, drafted={"a"}).key, "b")          # made once: never again, the next one
        self.assertIsNone(self.pick(rows, drafted={"a", "b", "c"}))

    def test_the_next_waits_while_an_older_draft_waits_or_is_checked(self) -> None:
        rows = [item("a"), item("b")]
        self.assertIsNone(self.pick(rows, drafted={"a"}, waiting={"a"}))
        self.assertIsNone(self.pick(rows, checking={"a"}))
        self.assertEqual(self.pick(rows, drafted={"a"}).key, "b")

    def test_owed_rows_are_not_drafted(self) -> None:
        self.assertIsNone(self.pick([item("a", kind="owed")]))

    def test_enabled_follows_the_switches(self) -> None:
        from types import SimpleNamespace

        self.assertTrue(followup_drafts.enabled(SimpleNamespace()))
        self.assertFalse(followup_drafts.enabled(SimpleNamespace(autonomy=SimpleNamespace(enabled=False))))
        self.assertFalse(followup_drafts.enabled(SimpleNamespace(autonomy=SimpleNamespace(enabled=True,
                                                                                         followups=False))))
        with mock.patch.object(followup_drafts, "AUTO_DRAFTS", False):
            self.assertFalse(followup_drafts.enabled(SimpleNamespace()))


class BackgroundDraftTests(FollowupsAppCase):
    def make_two(self, *runs, extra: str = "", auto: bool = True) -> object:
        threads = {
            "thrwait001": gmail_thread("thrwait001", [gmail_message(
                "msgwait001", sender=f"Ana Fu <{ANA}>", to=OWN, subject=SUBJECT, body="Can you confirm?",
                msgid="<CAW1@mail.example.org>", at_ms=at_ms(3))]),
            "thrwait002": gmail_thread("thrwait002", [gmail_message(
                "msgwait002", sender=f"Cara Fu <{CARA}>", to=OWN, subject=SUBJECT_2, body="Can you send the files?",
                msgid="<CAW2@mail.example.org>", at_ms=at_ms(2))])}
        reader = FakeScanReader("work", threads, meta=dict(threads), own=(OWN,), confirmed=OWN)
        app = self.make(*runs, reader=reader, extra=extra)
        self.reading.set_tab(ui.SCREEN_FOLLOWUPS)
        if auto:
            self.auto_on()
        return app

    def auto_on(self) -> None:
        """The harness switched background drafts off (tests/ui_fakes.py); this puts them on, after it."""
        patch = mock.patch.object(followup_drafts, "AUTO_DRAFTS", True)
        patch.start()
        self.addCleanup(patch.stop)

    def auto(self):
        """(Reads as: "with background drafts on"; make_two turned them on already.)"""
        return contextlib.nullcontext()

    def waiting_ids(self) -> list[str]:
        return sorted(card.field("thread") for card in self.nudge_cards())

    def test_the_oldest_gets_a_ready_card_quietly_and_the_second_waits(self) -> None:
        with self.auto(), self.assertLogs("briefing_reader", level="INFO") as logs:
            app = self.make_two(draft(LINE_1), draft(LINE_2))
            entries = len(self.entries())
            spoken = len(app.voice.texts())
            self.scan()
            self.wait_run()
            card, = self.nudge_cards()
            self.assertEqual(card.field("thread"), "thrwait001")          # the oldest waiting row
            self.assertEqual(card.unverified, frozenset({ANA}))           # NEW recipient rules: unchanged
            self.assertFalse(app.senders["work"].sent)                    # a draft only: nothing sent
            self.assertIsNotNone(self.reading.action_card(card.id))
            self.assertEqual(self.reading.current_tab(), ui.SCREEN_FOLLOWUPS)   # no tab change
            new = self.entries()[entries:]
            self.assertTrue(new and all(entry.entry[0] == hud.ROLE_JARVIS for entry in new))   # no YOU entry
            self.assertEqual(new[-1].entry[2], persona.nudge_drafted_text(SUBJECT, "work"))
            self.assertEqual(len(app.voice.texts()), spoken)             # nothing aloud
            first = self.panel.followup_row(self.row().row_id)
            self.assertEqual(first.info().state, hud.FOLLOWUP_DRAFT_WAITING)
            # ... and the second waits while the first draft is not handled, however long.
            for _again in range(3):
                self.app.clock.advance(minutes=2)
                self.c.productivity.tick()
                settle()
            self.assertEqual(len(app.factory.runner.started), 1)
            self.assertEqual(self.waiting_ids(), ["thrwait001"])
            # The owner handles the first one (Dismiss): the second is drafted at the next minute.
            self.c.deny_action(card.id)
            settle()
            self.app.clock.advance(minutes=2)
            self.c.productivity.tick()
            self.wait_run()
            self.assertEqual(len(app.factory.runner.started), 2)
            second = [one for one in self.nudge_cards() if one.field("thread") == "thrwait002"]
            self.assertEqual(len(second), 1)
            # A draft is made once per item: the denied first one is not drafted again.
            self.c.deny_action(second[0].id)
            settle()
            for _again in range(2):
                self.app.clock.advance(minutes=2)
                self.c.productivity.tick()
                settle()
            self.assertEqual(len(app.factory.runner.started), 2)
        text = "\n".join(logs.output)
        for secret in ("Zq7", "Ana Fu", ANA, "thrwait001", "Cara", CARA, "Lab budget"):
            self.assertNotIn(secret, text)
        self.assertEqual(self.c._fu_drafts._ledger.made_today(self.app.clock.now().date()), 2)

    def test_the_owner_s_own_draft_blocks_the_next_one_and_is_not_redone(self) -> None:
        """A Reply card for the oldest thread already waits (the owner asked for it): the next waits, nothing is redone."""
        self.make_two(draft(LINE_1), draft(LINE_2), auto=False)
        self.scan()                                                       # background drafts are off here
        self.assertEqual(self.app.factory.runner.started, [])
        self.menu(self.row().row_id)[ui.FOLLOWUP_MENU_DRAFT["waiting"]].trigger()
        self.wait_run()
        self.assertEqual(self.waiting_ids(), ["thrwait001"])
        self.auto_on()
        for _again in range(3):
            self.app.clock.advance(minutes=2)
            self.c.productivity.tick()
            settle()
        self.assertEqual(len(self.app.factory.runner.started), 1)
        self.assertEqual(self.waiting_ids(), ["thrwait001"])

    def test_a_changed_thread_drops_the_draft(self) -> None:
        with self.auto(), self.assertLogs("briefing_reader", level="INFO") as logs:
            self.make_two(draft(LINE_1), draft(LINE_2))
            self.scan()
            self.wait_run()
            card, = self.nudge_cards()
            # The owner answered Ana from another place: the thread leaves the list at the next whole scan.
            sent = gmail_message("msgwait009", sender=OWN, to=ANA, subject=f"Re: {SUBJECT}", body="Done.",
                                 msgid="<CAW9@mail.example.edu>", at_ms=at_ms(0.2), labels=("SENT",))
            replied = gmail_thread("thrwait001", [gmail_message(
                "msgwait001", sender=f"Ana Fu <{ANA}>", to=OWN, subject=SUBJECT, body="Can you confirm?",
                msgid="<CAW1@mail.example.org>", at_ms=at_ms(3)), sent])
            self.reader.meta["thrwait001"] = replied
            self.c.productivity.request_scan("test")
            self.wait_run()
            settle()
            self.assertIsNone(self.reading.action_card(card.id))          # the draft was taken back
            self.assertNotIn("thrwait001", self.waiting_ids())
        self.assertIn("a background draft was dropped (the thread changed)", "\n".join(logs.output))

    def test_a_new_message_drops_the_old_draft_and_drafts_again_once(self) -> None:
        with self.auto():
            self.make_two(draft(LINE_1), draft(LINE_1.replace("Confirmed.", "Confirmed, see the file.")))
            self.scan()
            self.wait_run()
            old, = self.nudge_cards()
            newer = gmail_message("msgwait010", sender=f"Ana Fu <{ANA}>", to=OWN, subject=SUBJECT,
                                  body="Also the file?", msgid="<CAW10@mail.example.org>", at_ms=at_ms(2.5))
            thread = gmail_thread("thrwait001", [gmail_message(
                "msgwait001", sender=f"Ana Fu <{ANA}>", to=OWN, subject=SUBJECT, body="Can you confirm?",
                msgid="<CAW1@mail.example.org>", at_ms=at_ms(3)), newer])
            self.reader.meta["thrwait001"] = thread
            self.reader.threads["thrwait001"] = thread
            self.c.productivity.request_scan("test")
            settle()
            self.wait_run()
            cards = [card for card in self.nudge_cards() if card.field("thread") == "thrwait001"]
            self.assertEqual(len(cards), 1)
            self.assertIn("see the file", cards[0].body)                 # the new message, drafted once
            self.assertEqual(len(self.app.factory.runner.started), 2)
            self.assertIsNotNone(old)

    def test_an_edited_draft_is_never_dropped(self) -> None:
        with self.auto():
            self.make_two(draft(LINE_1), draft(LINE_2))
            self.scan()
            self.wait_run()
            card, = self.nudge_cards()
            sent = gmail_message("msgwait009", sender=OWN, to=ANA, subject=f"Re: {SUBJECT}", body="Done.",
                                 msgid="<CAW9@mail.example.edu>", at_ms=at_ms(0.2), labels=("SENT",))
            self.reader.meta["thrwait001"] = gmail_thread("thrwait001", [sent])
            with mock.patch.object(self.c, "_is_edited", return_value=True):
                self.c.productivity.request_scan("test")
                settle()
            self.assertIsNotNone(self.reading.action_card(card.id))

    def test_the_daily_cap(self) -> None:
        with self.auto(), mock.patch.object(followup_drafts, "MAX_PER_DAY", 1):
            self.make_two(draft(LINE_1), draft(LINE_2))
            self.scan()
            self.wait_run()
            card, = self.nudge_cards()
            self.c.deny_action(card.id)
            settle()
            for _again in range(3):
                self.app.clock.advance(minutes=2)
                self.c.productivity.tick()
                settle()
            self.assertEqual(len(self.app.factory.runner.started), 1)    # one a day: the second waits for tomorrow
            self.app.clock.advance(minutes=60 * 24)
            self.c.productivity.tick()
            self.wait_run()
            self.assertEqual(len(self.app.factory.runner.started), 2)

    def test_not_in_quiet_hours_nor_in_a_meeting_nor_while_asking(self) -> None:
        with self.auto():
            self.make_two(draft(LINE_1), draft(LINE_2))
            self.app.clock.set(NOW.replace(hour=23, minute=30))           # 22:00-08:00 is quiet
            self.c.productivity.request_scan("test")
            settle()
            self.c.productivity.tick()
            settle()
            self.assertEqual(self.app.factory.runner.started, [])
            self.app.clock.set(NOW)
            with mock.patch.object(self.c.productivity, "in_meeting", return_value=True):
                self.c.productivity.tick()
                settle()
            self.assertEqual(self.app.factory.runner.started, [])
            with mock.patch.object(self.c.ask.__class__, "busy", new_callable=mock.PropertyMock, return_value=True):
                self.c.productivity.tick()
                settle()
            self.assertEqual(self.app.factory.runner.started, [])
            self.c.productivity.tick()                                    # nothing in the way: now it drafts
            self.wait_run()
            self.assertEqual(len(self.app.factory.runner.started), 1)

    def test_off_with_autonomy_off(self) -> None:
        with self.auto():
            self.make_two(draft(LINE_1), extra="\n[autonomy]\nenabled = false\n")
            self.scan()
            self.c.productivity.tick()
            settle()
            self.assertEqual(self.app.factory.runner.started, [])
            self.assertEqual(self.nudge_cards(), [])

    def test_a_run_that_can_not_start_is_tried_again_later(self) -> None:
        with self.auto():
            self.make_two(draft(LINE_1), draft(LINE_2))
            with mock.patch.object(self.c.ask, "submit_mode", return_value=False):
                self.scan()
            self.assertEqual(self.app.factory.runner.started, [])
            self.assertEqual(self.c.productivity.followups().waiting[0].kind, "waiting")
            self.c.productivity.tick()
            settle()
            self.assertEqual(self.app.factory.runner.started, [])        # not before the retry time
            self.app.clock.advance(minutes=20)
            self.c.productivity.tick()
            self.wait_run()
            self.assertEqual(len(self.app.factory.runner.started), 1)


class HideTests(FollowupsAppCase):
    def test_hide_is_three_days_with_no_question_and_undo_brings_it_back(self) -> None:
        self.make(extra="")
        self.scan()
        stage = self.panel
        focal = stage.followup_row(stage.expanded_id())
        self.assertEqual(focal.info().kind, "waiting")
        store = self.c.productivity._hidden
        calls: list = []
        original = store.hide
        store.hide = lambda key, *, until: calls.append(until) or original(key, until=until)
        focal.hide_button.click()
        settle()
        self.assertIsNone(self.c._followup_menu)                         # no question
        self.assertEqual(calls, [self.app.clock.now() + timedelta(days=3)])   # exactly 3 days
        self.assertEqual([row.kind for row in self.rows()], ["owed"])
        self.assertTrue(stage.undo_shown())
        notes = stage.followup_notes()
        self.assertEqual(notes, [followup_drafts.HIDDEN_TEXT])
        button = next(widget for widget in stage.findChildren(type(focal.hide_button))
                      if widget.text() == followup_drafts.UNDO_TEXT)
        self.assertTrue(button.accessibleName().startswith("Undo: "))
        button.click()                                                    # Undo
        settle()
        self.assertFalse(stage.undo_shown())
        self.assertEqual([row.kind for row in self.rows()], ["waiting", "owed"])
        self.assertEqual(stage.followup_notes(), [])

    def test_the_hide_button_hides_the_row_on_screen_not_today_s_copy(self) -> None:
        """The open row's Hide is the owner's: during a typed window it is that list's copy (the drafter's own
        checks use today's)."""
        calls: list = []
        controller = SimpleNamespace(item=lambda row_id, **kw: calls.append(("item", kw)) or object(),
                                     hide=lambda row_id, **kw: calls.append(("hide", kw)) or True)
        drafts = followup_drafts.FollowupDrafts.__new__(followup_drafts.FollowupDrafts)
        drafts._controller = controller
        drafts._app = SimpleNamespace(window=SimpleNamespace(reading=SimpleNamespace(
            followups_stage=SimpleNamespace(set_undo=lambda *args: None))))
        drafts._restart_undo_timer = lambda: None
        self.assertTrue(drafts.hide("row1"))
        self.assertEqual(calls, [("item", {}), ("hide", {"days": followup_drafts.HIDE_DAYS})])

    def test_undo_goes_by_itself_and_a_second_hide_replaces_it(self) -> None:
        self.make(extra="")
        self.scan()
        drafts = self.c._fu_drafts
        first = self.row().row_id
        self.panel.hideRequested.emit(first)
        self.assertTrue(self.panel.undo_shown())
        self.panel.hideRequested.emit(self.row("owed").row_id)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.panel.followup_notes(), [followup_drafts.HIDDEN_TEXT])
        drafts.clear_undo()
        self.assertFalse(self.panel.undo_shown())
        self.panel.followupsLinkClicked.emit(UNDO_LINK)                  # a stale Undo does nothing
        settle()
        self.assertEqual(self.rows(), [])

    def test_the_row_menu_still_has_both_choices(self) -> None:
        self.make(extra="")
        self.scan()
        items = self.menu(self.row().row_id)
        self.assertIn(ui.FOLLOWUP_MENU_HIDE_DAYS, items)
        self.assertIn(ui.FOLLOWUP_MENU_HIDE_NEW, items)
        items[ui.FOLLOWUP_MENU_HIDE_DAYS].trigger()
        settle()
        self.assertEqual([row.kind for row in self.rows()], ["owed"])


if __name__ == "__main__":
    unittest.main()
