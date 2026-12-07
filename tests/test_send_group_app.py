"""Less friction C2 in the app: "Send these N" and "Unsubscribe these N" in one click, holds side by side, long emails whole.

Two or more Reply / Email cards that are ready (recipients known or ticked, nothing needing an edit) show "Send these N" on
the Approvals bar; its one click starts every card's own hidden hold at once (Sent with Undo on each card, nothing goes
before its hold ends, all holds end about one hold after the click, Undo on one card stops only that one); a card with a NEW
RECIPIENT not ticked is left out and the bar says "1 waits for your tick". "Unsubscribe these N" does the same for
Unsubscribe cards (each one's link is checked again; one that fails keeps its own click). A long email shows whole on its
card, so Send needs no Edit. A Sent-mail lookup that makes a recipient known repaints the waiting cards at once, and a
meeting follow-up card to the invite's guests needs no tick. AppHarness: fakes only, Qt offscreen; every name, address
and id is invented.
"""

from __future__ import annotations

import logging
import time
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from briefing_reader import actions, approvals_view, batch, executor, hud, ui
from briefing_reader.actions import SOURCE_ASK, STATUS_HELD, make_unsubscribe
from tests.ui_fakes import B_CALENDAR, AppHarness, fonts, settle, wait_for

_app: QApplication | None = None
DANA = "dana@example.com"      # a NEW RECIPIENT (not in the trusted domain, never written to)
OWN = "me@example.edu"         # AppHarness's work sender


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_send_group_app", "-platform", "offscreen"])
    fonts()


def email(to: str, subject: str, body: str = "Hi,\\nThe numbers are in.\\nThanks") -> str:
    return f"Email: acct=work | to={to} | cc= | subject={subject} | due= | link= | body={body}"


MAIL_A = email("ana@example.edu", "Budget numbers")
MAIL_B = email("bo@example.edu", "Lab schedule")
MAIL_C = email("cy@example.edu", "Room booking")
MAIL_NEW = email(DANA, "Study group notes")
LIST_URL = "https://lists.example.com/u/abc123?token=xyz"


def unsubscribe(number: int, url: str = LIST_URL) -> actions.ProposedAction:
    return make_unsubscribe("work", thread=f"thr000000{number}", gmid=f"msg000000{number}", url=url,
                            sender=f"deals{number}@example.com", list_id=f"deals{number}.acme.example.com",
                            name=f"Acme Deals {number}", source=SOURCE_ASK)


class GroupTestCase(unittest.TestCase):
    lines: tuple[str, ...] = (B_CALENDAR, MAIL_A, MAIL_B, MAIL_C, MAIL_NEW)

    def setUp(self) -> None:
        self.app = AppHarness(self, ask=False, lines=self.lines)
        self.app.reading(autoplay=False)
        self.c, self.reading = self.app.c, self.app.c.window.reading
        self.reading.set_tab(ui.SCREEN_APPROVALS)
        self.stage = self.reading.approvals_stage
        self.bar = self.stage.batch_bar
        self.sender = self.app.senders["work"]
        self.c._accounts_state["personal"] = (True, "", "")
        self.c._refresh_actions_ui()
        settle()

    def mails(self) -> list[actions.ProposedAction]:
        return [action for action in self.c._actions if action.sends_mail]

    def mail(self, address: str) -> actions.ProposedAction:
        return next(action for action in self.mails() if address in action.recipients())

    def card(self, action: actions.ProposedAction) -> hud.ActionCard:
        found = self.reading.action_card(action.id)
        self.assertIsNotNone(found)
        return found

    def click_send_all(self) -> None:
        self.assertTrue(self.bar.send_button.isVisibleTo(self.bar))
        self.bar.send_button.click()
        settle()

    def expire(self, *actions_: actions.ProposedAction) -> None:
        for action in actions_:
            self.c._send_holds[action.id].deadline = time.monotonic() - 0.001
        self.c._on_send_hold_tick()

    def wait_idle(self) -> None:
        self.assertTrue(wait_for(lambda: not self.c._jobs and not self.c._running, 10))
        settle()


class SendTheseTests(GroupTestCase):
    def test_the_bar_offers_the_ready_sends_and_says_one_waits_for_its_tick(self) -> None:
        self.assertTrue(self.bar.send_button.isVisibleTo(self.bar))
        self.assertEqual(self.bar.send_button.text(), "Send these 3")          # a verb and an object
        self.assertEqual(self.bar.send_button.accessibleName(), "Send these 3")
        self.assertEqual(self.bar.send_waiting(), 1)
        self.assertEqual(self.bar.label.text(), "1 WAITS FOR YOUR TICK")      # the NEW RECIPIENT card is left out
        self.assertEqual(batch.wait_line(2), "2 wait for your tick")

    def test_one_click_starts_every_hold_with_undo_and_nothing_goes_before_they_end(self) -> None:
        ready = [self.mail("ana@example.edu"), self.mail("bo@example.edu"), self.mail("cy@example.edu")]
        new = self.mail(DANA)
        self.click_send_all()
        self.assertEqual(set(self.c._send_holds), {action.id for action in ready})
        for action in ready:
            card = self.card(action)
            self.assertEqual(card.status(), hud.CARD_SENT)
            self.assertEqual(card.undo_text(), "Undo")
            self.assertEqual(self.app.store.get(action.id)["status"], STATUS_HELD)
        self.assertEqual(self.card(new).status(), hud.CARD_PENDING)           # unticked: left out, waits for its tick
        self.assertIsNone(self.app.store.get(new.id))
        self.assertEqual(self.sender.sent, [])                                # nothing before a hold ends
        self.assertIn("3 sent, 1 waits for your tick", " ".join(self.reading.activity.entries()[0]))
        self.assertFalse(self.bar.send_button.isVisibleTo(self.bar))          # the cards are on their way

    def test_the_holds_run_side_by_side_and_all_end_in_one_hold_time(self) -> None:
        ready = [self.mail("ana@example.edu"), self.mail("bo@example.edu"), self.mail("cy@example.edu")]
        self.click_send_all()
        deadlines = [self.c._send_holds[action.id].deadline for action in ready]
        hold = float(self.c.config.actions.undo_seconds)
        self.assertLess(max(deadlines) - min(deadlines), 1.0)                 # not one after another
        self.assertLessEqual(max(deadlines) - time.monotonic(), hold)
        # One tick at the moment the first deadline passes ends every hold that has reached it: the three calls queue.
        for action in ready:
            self.c._send_holds[action.id].deadline = time.monotonic() - 0.001
        self.c._on_send_hold_tick()
        self.assertEqual(self.c._send_holds, {})
        self.wait_idle()
        self.assertEqual(len(self.sender.sent), 3)
        self.assertEqual(sorted(mail.to[0] for mail in self.sender.sent),
                         ["ana@example.edu", "bo@example.edu", "cy@example.edu"])
        self.assertEqual(self.card(self.mail(DANA)).status(), hud.CARD_PENDING)

    def test_each_hold_ends_at_its_own_deadline(self) -> None:
        first, second = self.mail("ana@example.edu"), self.mail("bo@example.edu")
        self.click_send_all()
        self.expire(first)                                                    # only this one reached its deadline
        self.assertEqual(self.c._send_holds.keys(), {second.id, self.mail("cy@example.edu").id})
        self.wait_idle_for(first)
        self.assertEqual(len(self.sender.sent), 1)
        self.assertEqual(self.card(second).undo_text(), "Undo")               # the others still offer Undo

    def wait_idle_for(self, action: actions.ProposedAction) -> None:
        self.assertTrue(wait_for(lambda: action.id not in self.c._jobs and action.id not in self.c._running, 10))
        settle()

    def test_undo_on_one_card_stops_only_that_one(self) -> None:
        first, second, third = (self.mail("ana@example.edu"), self.mail("bo@example.edu"), self.mail("cy@example.edu"))
        self.click_send_all()
        for hold in self.c._send_holds.values():
            hold.started -= 5                                                 # past the double-click guard
        self.card(second).undo_button.click()
        settle()
        self.assertEqual(self.card(second).status(), hud.CARD_PENDING)        # waits again: "Not sent - undone."
        self.assertIsNone(self.app.store.get(second.id))
        self.assertEqual(self.c._send_holds.keys(), {first.id, third.id})     # the other two go on
        self.assertEqual(self.card(first).undo_text(), "Undo")
        self.expire(first, third)
        self.wait_idle()
        self.assertEqual(sorted(mail.to[0] for mail in self.sender.sent), ["ana@example.edu", "cy@example.edu"])

    def test_the_headers_undo_cancels_every_send_still_held_and_leaves_the_gone_one(self) -> None:
        first, second, third = (self.mail("ana@example.edu"), self.mail("bo@example.edu"), self.mail("cy@example.edu"))
        self.click_send_all()
        for hold in self.c._send_holds.values():
            hold.started -= 5                                                 # past the double-click guard
        self.expire(first)                                                    # this one's hold ended: it is on its way
        self.wait_idle_for(first)
        self.assertEqual(self.c._send_holds.keys(), {second.id, third.id})
        self.reading.holdUndo.emit()                                          # the header's Undo
        settle()
        self.assertEqual(self.c._send_holds, {})                              # every held one is cancelled, not just one
        for action in (second, third):
            self.assertEqual(self.card(action).status(), hud.CARD_PENDING)    # waits again
            self.assertIsNone(self.app.store.get(action.id))
        self.wait_idle()
        self.assertEqual([mail.to[0] for mail in self.sender.sent], ["ana@example.edu"])   # the gone one stays sent

    def test_a_ticked_new_recipient_goes_in_it(self) -> None:
        new = self.mail(DANA)
        self.c.tick_recipient(new.id, DANA, True)
        settle()
        self.assertEqual(self.bar.send_button.text(), "Send these 4")
        self.assertEqual(self.bar.label.text(), "")
        self.click_send_all()
        self.assertEqual(len(self.c._send_holds), 4)
        self.assertNotIn("waits for your tick", " ".join(self.reading.activity.entries()[0]))

    def test_under_two_ready_sends_there_is_no_button(self) -> None:
        for action in self.mails()[:2]:
            self.app.store.set(action.id, "denied", kind=action.kind)
        self.c._refresh_actions_ui()
        settle()
        self.assertFalse(self.bar.send_button.isVisibleTo(self.bar))
        self.assertEqual(self.bar.label.text(), "")

    def test_a_click_while_a_hold_runs_starts_nothing_more(self) -> None:
        self.click_send_all()
        count = len(self.c._send_holds)
        self.c.request_send_all()
        self.assertEqual(len(self.c._send_holds), count)

    def test_the_logs_hold_counts_only(self) -> None:
        with self.assertLogs("briefing_reader.ui", level=logging.INFO) as logged:
            self.click_send_all()
        text = "\n".join(logged.output)
        self.assertIn("Send these: 3 card(s) held, 1 waiting for a tick", text)
        for word in ("example", "Budget", "Lab schedule", "Study group", "ana@", DANA):
            self.assertNotIn(word, text)

    def test_voice_and_ask_never_press_it(self) -> None:
        root = Path(ui.__file__).parent
        users = sorted(str(path.relative_to(root)) for path in root.rglob("*.py")
                       if "request_send_all" in path.read_text(encoding="utf-8")
                       or "request_unsubscribe_all" in path.read_text(encoding="utf-8"))
        # A click's slot only: the bar's button (wired in ui.py) and the board's "Send these N" request (desk_ui.py, the owner's
        # real click on the "waits for your OK" frame; a page script's click is dropped by the page). Never voice, Ask or the canvas.
        self.assertEqual(users, ["desk_ui.py", "ui.py"])


class LongEmailTests(GroupTestCase):
    def long_mail(self, lines: int) -> actions.ProposedAction:
        body = "\\n".join(f"Line {number}" for number in range(lines))
        self.c._set_source(actions.SOURCE_BRIEFING, [])
        action = actions.parse_action_line(email("ana@example.edu", "The long one", body))
        self.c._set_source(SOURCE_ASK, [action])
        self.c._refresh_actions_ui()
        settle()
        return self.c._current(action.id) or action

    def test_a_long_email_shows_whole_on_its_card_and_send_needs_no_edit(self) -> None:
        action = self.long_mail(40)                                           # more than the old 10 lines
        card = self.card(action)
        self.assertFalse(card.mail_cut())
        self.assertFalse(card.mail_body.is_cut())
        self.assertIn("Line 39", "\n".join(card.mail_body.shown_lines()))     # the last line is on the card
        self.assertFalse(actions.body_needs_review(action))
        card.approve_button.click()
        settle()
        self.assertIsNone(self.c._dialog)                                     # no Edit dialog opened first
        self.assertIn(action.id, self.c._send_holds)
        self.assertEqual(self.card(action).undo_text(), "Undo")

    def test_a_message_beyond_the_card_still_opens_edit_to_be_read(self) -> None:
        action = self.long_mail(actions.MAIL_PREVIEW_LINES + 5)
        self.assertTrue(actions.body_needs_review(action))
        self.card(action).approve_button.click()
        settle()
        self.assertIsNotNone(self.c._dialog)                                  # Edit stays for what a card can't show
        self.assertNotIn(action.id, self.c._send_holds)
        self.c._dialog.reject()


class UnsubscribeTheseTests(GroupTestCase):
    lines = (B_CALENDAR,)

    def setUp(self) -> None:
        super().setUp()
        self.posts: list[str] = []
        backend = next(item for item in self.c._executor._backends if isinstance(item, executor.UnsubscribeBackend))
        backend._post = self.post
        backend._resolve = lambda _host: ["93.184.216.34"]
        self.cards = [unsubscribe(1), unsubscribe(2), unsubscribe(3, "https://127.0.0.1/u")]   # the last: a local link
        self.c._set_source(SOURCE_ASK, self.cards)
        self.c._accounts_state["personal"] = (True, "", "")
        self.c._refresh_actions_ui()
        settle()

    def post(self, url: str, timeout: float, cap: int) -> int:
        self.posts.append(url)
        return 200

    def test_the_bar_counts_the_cards_whose_link_passes_the_check_again(self) -> None:
        self.assertTrue(self.bar.unsub_button.isVisibleTo(self.bar))
        self.assertEqual(self.bar.unsub_button.text(), "Unsubscribe these 2")
        self.assertEqual(self.bar.unsub_button.accessibleName(), "Unsubscribe these 2")
        self.assertEqual(self.bar.unsubscribe_count(), 2)
        self.assertEqual(self.bar.send_count(), 0)

    def test_one_click_holds_each_with_undo_and_each_goes_with_one_post(self) -> None:
        self.bar.unsub_button.click()
        settle()
        first, second, local = self.cards
        self.assertEqual(self.c._send_holds.keys(), {first.id, second.id})
        for action in (first, second):
            card = self.card(action)
            self.assertEqual((card.status(), card.undo_text()), (hud.CARD_SENT, "Undo"))
            self.assertIn("UNSUBSCRIBED", card.result_text())
        self.assertEqual(self.card(local).status(), hud.CARD_PENDING)         # its own click shows its own note
        self.assertEqual(self.posts, [])                                      # nothing before the holds end
        self.expire(first, second)
        self.wait_idle()
        self.assertEqual(self.posts, [LIST_URL, LIST_URL])                    # one POST per list

    def test_undo_on_one_stops_only_that_one(self) -> None:
        self.bar.unsub_button.click()
        settle()
        first, second, _local = self.cards
        for hold in self.c._send_holds.values():
            hold.started -= 5
        self.card(first).undo_button.click()
        settle()
        self.assertEqual(self.c._send_holds.keys(), {second.id})
        self.expire(second)
        self.wait_idle()
        self.assertEqual(self.posts, [LIST_URL])


class RecipientsLearnedTests(GroupTestCase):
    """C1's wiring: the executor's callback reaches the app's cards."""

    class Reader:
        def __init__(self, sent: tuple[str, ...]) -> None:
            self.sent = set(sent)
            self.queries: list[str] = []

        def available(self) -> tuple[str, str]:
            return ("", "")

        def list_messages(self, query: str, *, max_results: int) -> tuple[list[tuple[str, str]], int]:
            self.queries.append(query)
            address = query.removeprefix("in:sent to:").casefold()
            return ([("18c0ffee000000aa", "18c0ffee000000bb")], 1) if address in self.sent else ([], 0)

    def test_a_card_loses_its_new_tick_when_the_sent_mail_has_the_recipient(self) -> None:
        backend = next(item for item in self.c._executor._backends if isinstance(item, executor.GmailBackend))
        reader = self.Reader((DANA,))
        backend._readers["work"] = reader
        backend._spawn = lambda task: task()                                  # the worker thread, run here
        new = self.mail(DANA)
        self.assertEqual(self.bar.send_waiting(), 1)                          # NEW until the lookup is heard
        self.c._show_card_state(new.id)                                       # its next sync starts the lookup
        settle()
        self.assertTrue(reader.queries)
        self.assertEqual(self.bar.send_count(), 4)                            # known now: no tick, in the group
        self.assertEqual(self.bar.send_waiting(), 0)
        self.assertFalse(self.c._mail_status(new).needs_edit)

    def test_an_unknown_address_keeps_its_tick(self) -> None:
        backend = next(item for item in self.c._executor._backends if isinstance(item, executor.GmailBackend))
        backend._readers["work"] = self.Reader(())
        backend._spawn = lambda task: task()
        self.c._show_card_state(self.mail(DANA).id)
        settle()
        self.assertTrue(self.c._mail_status(self.mail(DANA)).needs_edit)
        self.assertEqual(self.bar.send_waiting(), 1)

    def test_the_edit_dialogs_chips_use_the_cards_account(self) -> None:
        backend = next(item for item in self.c._executor._backends if isinstance(item, executor.GmailBackend))
        backend._readers["work"] = self.Reader((DANA,))
        backend._spawn = lambda task: task()
        new = self.mail(DANA)
        status = self.c._mail_status(new)
        settle()
        self.assertEqual(self.c._recipient_state(status, DANA), hud.RECIPIENT_KNOWN)   # learned for this account
        self.assertEqual(self.c._recipient_state(status, "eve@example.net"), hud.RECIPIENT_NEW)


class BarWidgetTests(unittest.TestCase):
    def test_the_buttons_and_the_line(self) -> None:
        bar = approvals_view.BatchBar()
        bar.set_group(3, 2, 1)
        self.assertEqual((bar.send_button.text(), bar.unsub_button.text()), ("Send these 3", "Unsubscribe these 2"))
        self.assertEqual(bar.label.text(), "1 WAITS FOR YOUR TICK")
        bar.set_group(1, 0, 4)                                                # under two: both hidden, no line
        self.assertEqual((bar.send_button.isHidden(), bar.unsub_button.isHidden(), bar.label.text()), (True, True, ""))
        bar.set_batch(2, approvals_view.BATCH_RUNNING, "Adding 1 of 2...")    # a running Add all hides them
        bar.set_group(3, 2, 0)
        self.assertEqual((bar.send_button.isHidden(), bar.unsub_button.isHidden()), (True, True))
        self.assertEqual(bar.label.text(), "ADDING 1 OF 2...")
        bar.close()


if __name__ == "__main__":
    unittest.main()
