"""The follow-up list in the app (spec 3.4, 9.3-9.5; AppHarness, fake readers, FakeRunner).

FOLLOW-UPS fills from Jarvis's own header scan 20 s after the reading screen came up (an own-reads
LIVE step also with [live] background = false, R6); a row's menu drafts a reply (a NUDGE task, a
"Nudge - reply" card with a NEW recipient); a sent reply turns its row "replied - checking" and the
thread's headers are read again at once (R47); a denied draft can be drafted again (R15); a reply
card already waiting is shown instead of a new run, without moving the focus (R31); "Tell Jarvis
what to say" replaces only an unedited draft (R31) and answers a draft's question (R46); a guard stop
re-fetches the row (R47); a brief's "owes you an answer" drafts a nudge (R32); typed "follow-ups" for
every state (R45); hide, show hidden, turn off and on, rescan; nothing of the list in a log, an
ACTIVITY row or anything spoken. Qt offscreen; every name, subject and address is invented."""

from __future__ import annotations

import time
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication

from briefing_reader import ask_ui, hud, live, persona, ui
from briefing_reader.ask.modes import MODE_NUDGE, ThreadTarget
from briefing_reader.ask.planner import AskOutcome
from briefing_reader.followups import ScanReport, row_id_of
from briefing_reader.gmail import MailReadError
from tests import board_fakes
from tests.ask_fakes import FakeScanReader, QuotaScanReader, gmail_message, gmail_thread, plan_stream
from tests.ui_fakes import NOW, AppHarness, fonts, settle, wait_for

_app: QApplication | None = None
OWN = "me@example.edu"
ANA = "ana.fu@example.org"
BEN = "ben.fu@example.org"
SUBJECT = "Zq7subj Lab budget"
REPLY = (f"Reply: acct=work | thread=thrwait001 | msgid=<CAW1@mail.example.org> | gmid= | to={ANA} | cc= | "
         f"subject=Re: {SUBJECT} | replied=no | due= | link= | body=Hi Ana,\\nConfirmed.\\nThanks")
SAY = "I drafted a short answer."
SECRETS = ("Zq7", "zq7", "Ana Fu", ANA, "Ben Fu", BEN, "thrwait001", "throwed001", "Lab budget")


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_followups_app", "-platform", "offscreen"])
    fonts()


def at_ms(days: float) -> int:
    return int((NOW - timedelta(days=days)).timestamp() * 1000)


def waiting_thread(*more: dict) -> dict:
    return gmail_thread("thrwait001", [gmail_message(
        "msgwait001", sender=f"Ana Fu <{ANA}>", to=OWN, subject=SUBJECT, body="Can you confirm the lab budget?",
        msgid="<CAW1@mail.example.org>", at_ms=at_ms(3)), *more])


def owed_thread() -> dict:
    return gmail_thread("throwed001", [gmail_message(
        "msgowed001", sender=OWN, to=f"Ben Fu <{BEN}>", subject="Zq7subj Room booking", body="Is room 2 free?",
        msgid="<CAO1@mail.example.edu>", at_ms=at_ms(5), labels=("SENT",))])


def window_threads() -> dict:
    """The two threads of today's list and one 18 days old (only a wider window lists it)."""
    older = gmail_thread("throld0001", [gmail_message(
        "msgold0001", sender="Cleo Fu <cleo.fu@example.org>", to=OWN, subject="Zq7subj Poster draft",
        body="Any news?", msgid="<CAC1@mail.example.org>", at_ms=at_ms(18))])
    return {"thrwait001": waiting_thread(), "throwed001": owed_thread(), "throld0001": older}


def draft(question: str = "", line: str = REPLY) -> list[str]:
    return plan_stream({"say": SAY, "question": question, "lines": [line]})


class FollowupsAppCase(unittest.TestCase):
    def make(self, *runs, reader: FakeScanReader | None = None, extra: str = "", lines=None, **more) -> AppHarness:
        threads = {"thrwait001": waiting_thread(), "throwed001": owed_thread()}
        self.reader = reader or FakeScanReader("work", threads, meta=dict(threads), own=(OWN,), confirmed=OWN)
        kwargs = dict(more, lines=lines) if lines is not None else dict(more)
        app = AppHarness(self, runs=runs, readers={"work": self.reader}, productivity=True, prod_extra=extra,
                         **kwargs)
        app.reading(autoplay=False)
        app.c.ask.start()
        self.assertTrue(wait_for(lambda: app.c.ask.ready is not None), "readiness checked")
        self.app, self.c, self.reading = app, app.c, app.c.window.reading
        self.panel = self.reading.followups_stage          # the Follow-ups screen (round 2, part 2b)
        return app

    def scan(self) -> None:
        self.app.clock.advance(seconds=25)
        self.c.productivity.tick()
        settle()

    def rows(self) -> list[hud.FollowupRowInfo]:
        return [row.info() for row in self.panel.followup_rows()]

    def row(self, kind: str = "waiting") -> hud.FollowupRowInfo:
        return next(info for info in self.rows() if info.kind == kind)

    def menu(self, row_id: str) -> dict:
        self.c._on_followup_activated(row_id)
        menu = self.c._followup_menu
        self.assertIsNotNone(menu)
        found = {action.text(): action for action in menu.actions() if action.text()}
        menu.close()
        return found

    def entries(self) -> list:
        return self.reading.conversation.entry_widgets()

    def wait_run(self) -> None:
        self.assertTrue(wait_for(lambda: not self.c.ask.busy, 10), "the draft ran")
        settle()

    def nudge_cards(self) -> list:
        return [action for action in self.c._actions if action.mode == MODE_NUDGE]

    def send(self, card_id: str) -> None:
        self.reading.action_card(card_id).approve_button.click()
        settle()
        self.assertIsNotNone(self.c._send_hold)
        self.c._send_hold.deadline = time.monotonic() - 0.001
        self.c._on_send_hold_tick()


class BoardFollowupTests(FollowupsAppCase):
    """2026-12-21: the board's FOLLOW-UPS frame follows a typed question's window, and its rows open the row menu."""

    QUESTION = "who am I still waiting on a reply from? check my sent emails from the last 3 weeks"

    def board_app(self) -> None:
        self.boards: list = []
        threads = window_threads()
        self.make(reader=FakeScanReader("work", threads, meta=dict(threads), own=(OWN,), confirmed=OWN),
                  board_factory=board_fakes.stand_in_factory(self.boards))
        self.reading.set_tab(ui.SCREEN_HOME)
        self.scan()

    def typed(self, text: str) -> None:
        bar = self.reading.command_bar
        bar.set_text(text)
        bar.input.returnPressed.emit()
        settle()

    def lists(self) -> list:
        frames = self.boards[0].frames_sent().values() if self.boards else ()
        return [frame for frame in frames if frame["kind"] == "mail_list"]

    def who(self) -> list:
        (frame,) = self.lists()
        return [row["sender"] for row in frame["body"]["rows"]]

    def end_window(self) -> None:
        self.app.clock.advance(31)
        self.c.productivity._window_timer.timeout.emit()
        settle()

    def last(self, frame_id: str) -> dict:
        return self.boards[0].frames_sent()[frame_id]

    def assert_refused(self, frame_id: str, ref: str) -> None:
        """A press that is late: nothing opens, from the board (the frame has no such ref) or from the menu itself."""
        with mock.patch.object(self.c, "_popup") as popup:
            self.boards[0].request("followup", id=frame_id, ref=ref)
            self.c._on_followup_activated(ref)
        popup.assert_not_called()

    def assert_no_rows(self, frame_id: str, words: str, refs: list) -> None:
        frame = self.last(frame_id)
        self.assertEqual((frame["status"], frame["status_text"], frame["body"]["rows"], frame["meta"], frame["changed"]),
                         ("empty", words, [], "", False))
        for ref in refs:
            self.assert_refused(frame_id, ref)

    def up(self, question: str = "any follow-ups?") -> tuple:
        """The frame up: (its id, its rows' refs)."""
        self.typed(question)
        (frame,) = self.lists()
        return frame["id"], [row["ref"] for row in frame["body"]["rows"]]

    def test_the_side_the_question_asks_about_goes_first(self) -> None:
        self.board_app()
        self.typed("who am I still waiting on a reply from?")
        self.assertEqual(self.who(), ["Ben Fu", "Ana Fu"])
        self.typed("who do I owe a reply?")
        self.assertEqual(self.who(), ["Ana Fu", "Ben Fu"])

    def test_the_last_row_hidden_while_an_account_needs_a_sign_in(self) -> None:
        self.board_app()
        frame_id, refs = self.up()
        self.c.productivity._reports["school"] = ScanReport("school", problem="unreadable")
        for ref in refs:
            self.assertTrue(self.c.productivity.hide(ref, days=None))
        settle()
        self.assert_no_rows(frame_id, persona.FOLLOWUPS_FIX_SIGN_IN.replace("{alias}", "school"), refs)

    def test_turned_off_takes_the_names_off_the_board_a_closed_frame_too(self) -> None:
        self.board_app()
        frame_id, refs = self.up()
        self.assertTrue(self.boards[0].request("close", id=frame_id))
        self.c.productivity.set_off(True)
        settle()
        self.assertTrue(self.boards[0].request("bring_back", id=frame_id))
        settle()
        self.assertFalse(self.c.look.desk.feed.flags(frame_id)["closed"])     # (the page opens it again itself)
        self.assert_no_rows(frame_id, persona.FOLLOWUPS_OFF_LINE, refs)

    def test_a_window_that_ends_on_an_empty_list_leaves_no_old_row(self) -> None:
        self.boards = []
        threads = {"throld0001": window_threads()["throld0001"]}
        self.make(reader=FakeScanReader("work", threads, meta=dict(threads), own=(OWN,), confirmed=OWN),
                  board_factory=board_fakes.stand_in_factory(self.boards))
        self.reading.set_tab(ui.SCREEN_HOME)
        self.scan()
        frame_id, refs = self.up(self.QUESTION)
        self.assertEqual(self.who(), ["Cleo Fu"])
        self.end_window()
        frame = self.last(frame_id)
        self.assertEqual((frame["status_text"], frame["body"]["rows"]), (persona.FOLLOWUPS_EMPTY, []))
        self.assert_refused(frame_id, refs[0])

    def test_a_narrower_window_takes_the_older_rows_off(self) -> None:
        self.board_app()
        frame_id, refs = self.up()
        self.typed("my follow-ups today")
        self.assertEqual(self.last(frame_id)["body"]["rows"], [])
        for ref in refs:
            self.assert_refused(frame_id, ref)

    def test_many_redraws_make_no_answer_and_no_group(self) -> None:
        self.board_app()
        frame_id, refs = self.up()
        desk = self.c.look.desk
        desk.on_answer_started(7, "an Ask on its way")
        answers, groups = list(desk._answers), desk.feed.groups()
        sent = len(self.boards[0].of_type("frame"))
        for turn in range(50):
            done = (self.c.productivity.unhide if turn % 2 else self.c.productivity.hide)
            self.assertTrue(done(refs[0], **({} if turn % 2 else {"days": None})))
        settle()
        self.assertGreaterEqual(len(self.boards[0].of_type("frame")) - sent, 50)
        self.assertEqual((list(desk._answers), desk.feed.groups()), (answers, groups))

    def test_the_typed_question_puts_the_window_s_list_up_and_its_end_takes_it_back(self) -> None:
        self.board_app()
        self.assertEqual(self.lists(), [])                          # a scan alone never puts a frame up
        self.typed(self.QUESTION)
        self.assertEqual(self.who(), ["Ben Fu", "Cleo Fu", "Ana Fu"])      # asked: who owes him a reply - that side first
        (frame,) = self.lists()
        self.assertEqual((frame["title"], frame["meta"]), ("Follow-ups", persona.followups_meta(2, 1)))
        self.end_window()
        self.assertEqual(self.who(), ["Ben Fu", "Ana Fu"])          # the same frame, today's list
        self.assertEqual(self.lists()[0]["id"], frame["id"])
        self.assertEqual([info.who for info in self.rows()], ["Ana Fu", "Ben Fu"])

    def test_a_wider_scan_that_lands_later_fills_the_frame(self) -> None:
        self.board_app()
        worker, held = self.c.productivity._worker, []
        with mock.patch.object(worker, "put", side_effect=held.append):
            self.typed(self.QUESTION)
        self.assertEqual(self.lists(), [])                          # nothing read for 21 days yet
        for job in held:
            worker.put(job)
        settle()
        self.assertEqual(self.who(), ["Ben Fu", "Cleo Fu", "Ana Fu"])

    def test_a_frame_already_up_is_drawn_again_when_the_wider_scan_lands(self) -> None:
        self.board_app()
        self.typed("any follow-ups?")
        (frame,) = self.lists()
        self.assertEqual(self.who(), ["Ana Fu", "Ben Fu"])
        worker, held = self.c.productivity._worker, []
        old = [row["ref"] for row in frame["body"]["rows"]]
        with mock.patch.object(worker, "put", side_effect=held.append):
            self.typed(self.QUESTION)
        self.assert_no_rows(frame["id"], persona.FOLLOWUPS_SCANNING_META, old)
        for job in held:
            worker.put(job)
        settle()
        self.assertEqual(self.who(), ["Ben Fu", "Cleo Fu", "Ana Fu"])
        self.assertEqual(self.lists()[0]["id"], frame["id"])
        self.assertTrue(self.lists()[0]["changed"])                 # another list than the one before the scan

    def test_a_question_whose_window_ended_before_the_scan_landed_puts_nothing_up(self) -> None:
        self.board_app()
        worker, held = self.c.productivity._worker, []
        with mock.patch.object(worker, "put", side_effect=held.append):
            self.typed(self.QUESTION)
        self.end_window()
        for job in held:
            worker.put(job)
        settle()
        self.assertEqual(self.lists(), [])

    def test_a_row_of_the_frame_opens_the_row_s_menu_at_the_cursor(self) -> None:
        self.board_app()
        self.typed(self.QUESTION)
        (frame,) = self.lists()
        row = frame["body"]["rows"][1]                              # the older one: only the wider list has it
        self.assertEqual(row["sender"], "Cleo Fu")
        board = self.boards[0]
        with mock.patch.object(self.c, "_popup", wraps=self.c._popup) as popup:
            self.assertTrue(board.request("followup", id=frame["id"], ref=row["ref"]))
        menu, anchor = popup.call_args.args
        self.assertIsNone(anchor)                                   # the FOLLOW-UPS section is not on screen
        found = {action.text(): action for action in menu.actions() if action.text()}
        menu.close()
        self.assertEqual(list(found), ["Draft a reply", "Tell Jarvis what to say...", "Open in Gmail",
                                       "Hide for 3 days", "Hide until something new arrives"])
        found["Hide until something new arrives"].trigger()      # (the harness time is past: 3 days expire at once)
        settle()
        self.assertEqual(self.who(), ["Ben Fu", "Ana Fu"])          # hidden: the frame follows
        self.assert_refused(frame["id"], row["ref"])

    def test_a_ref_the_frame_was_not_sent_opens_nothing(self) -> None:
        self.board_app()
        self.typed("any follow-ups?")
        (frame,) = self.lists()
        older = row_id_of("work", "throld0001")
        with mock.patch.object(self.c, "_popup") as popup:
            self.assertTrue(self.boards[0].request("followup", id=frame["id"], ref=older))     # the protocol's own check passes
        popup.assert_not_called()
        self.assertEqual(self.c.look.desk.counts["followup:refused"], 1)


def mailbox(inbox: int, sent: int) -> dict:
    """``inbox`` threads waiting on the owner and ``sent`` owed to him, each two to eleven days old."""
    threads = {}
    for n in range(inbox + sent):
        thread_id, owed = f"thrbulk{n:05d}", n >= inbox
        threads[thread_id] = gmail_thread(thread_id, [gmail_message(
            f"msgbulk{n:05d}", sender=OWN if owed else f"Person {n} <person{n}@example.org>",
            to=f"person{n}@example.org" if owed else OWN, subject=f"Budget numbers {n}", body="Numbers?",
            msgid=f"<C{n}@mail.example.org>", at_ms=at_ms(2 + n % 9), labels=("SENT",) if owed else ("INBOX",))])
        threads[thread_id]["historyId"] = str(1000 + n)      # unchanged: not read again
    return threads


class CatchUpTests(FollowupsAppCase):
    """2026-12-28: a scan the minute's header reads cut short is read to the end by one the controller starts itself."""

    def quota_app(self, inbox: int, sent: int, limit: int = 150) -> None:
        threads = mailbox(inbox, sent)
        clock: list = []
        reader = QuotaScanReader("work", threads, meta=threads, own=(OWN,), confirmed=OWN, limit=limit,
                                 clock=lambda: clock[0].clock.now().timestamp())
        app = self.make(reader=reader)
        clock.append(app)
        scanner = self.c.productivity._scanner
        scanner._monotonic = reader.clock
        scanner._sleep = lambda seconds: app.clock.advance(seconds=seconds)
        self.timer = self.c.productivity._catch_up_timer

    def report(self) -> ScanReport:
        (report,) = self.c.productivity.followups().reports
        return report

    def catch_up(self) -> None:
        self.app.clock.advance(seconds=65)
        self.timer.timeout.emit()
        settle()

    def test_a_cold_mailbox_of_200_and_of_300(self) -> None:
        for inbox, sent in ((150, 50), (210, 90)):
            with self.subTest(total=inbox + sent):
                self.quota_app(inbox, sent)
                self.scan()
                first = self.report()
                self.assertEqual((first.fetched, first.cut, first.more, first.partial), (150, True, True, False))
                self.assertIn("newest 150 read", self.panel.followups_meta.text())
                self.assertTrue(self.rows())
                self.assertEqual((self.timer.isActive(), self.timer.interval()), (True, 65_000))
                requested = self.c.productivity._scan_requested_at
                self.catch_up()
                whole = self.report()
                self.assertEqual((whole.listed, whole.cut, whole.more), (inbox + sent, False, False))
                self.assertNotIn("newest", self.panel.followups_meta.text())
                self.assertEqual(self.reader.refused, 0)
                self.assertEqual((len(self.reader.read), len(set(self.reader.read))), (inbox + sent,) * 2)
                self.assertFalse(self.timer.isActive())
                self.assertEqual(self.c.productivity._scan_requested_at, requested)   # the 30 minutes run on

    def test_a_rate_limited_scan_is_caught_up_twice_at_most(self) -> None:
        self.quota_app(3, 1, limit=0)
        self.scan()
        for _catch_up in range(2):
            self.assertEqual((self.report().partial, self.report().problem), (True, "rate_limit"))
            self.assertTrue(self.timer.isActive())
            lists = len(self.reader.lists)
            self.catch_up()
            self.assertGreater(len(self.reader.lists), lists)
        self.assertFalse(self.timer.isActive())                     # then the normal timer
        self.app.clock.advance(31)
        self.c.productivity.tick()
        settle()
        self.assertTrue(self.timer.isActive())                      # a new ordinary scan: its own two

    def test_a_catch_up_waits_for_a_sign_in_and_for_another_scan(self) -> None:
        self.quota_app(150, 50)
        self.scan()
        controller = self.c.productivity
        lists = len(self.reader.lists)
        with mock.patch.object(controller, "_signing_in", return_value=True):
            self.catch_up()
        self.assertEqual((len(self.reader.lists), self.timer.isActive()), (lists, True))
        held: list = []
        with mock.patch.object(controller._worker, "put", side_effect=held.append):
            self.assertTrue(controller.request_scan("typed_window", 21))
            self.catch_up()
        self.assertEqual((len(held), self.timer.isActive()), (1, True))
        controller._worker.put(held[0])
        settle()
        self.catch_up()
        self.assertFalse(self.report().more)

    def test_no_catch_up_once_off_or_closed(self) -> None:
        for name in ("off", "closed"):
            with self.subTest(name=name):
                self.quota_app(150, 50)
                self.scan()
                self.assertTrue(self.timer.isActive())
                lists = len(self.reader.lists)
                if name == "off":
                    self.c.productivity.set_off(True)
                else:
                    self.c.productivity.shutdown()
                self.assertFalse(self.timer.isActive())
                self.catch_up()
                self.assertEqual(len(self.reader.lists), lists)


class LateAnswerTests(FollowupsAppCase):
    """2026-12-28, live: a typed question with a longer period got "I'm checking your mail headers now" and never its
    answer: the scan runs on another thread, and only the board changed when it landed. Here each scan is held until the
    test lands it."""

    QUESTION = BoardFollowupTests.QUESTION
    CHECKING = persona.followups_scanning_text("sir")
    FULL = "2 threads wait on your answer and 1 on someone else's (checked "

    def held_app(self, *runs, scanned: bool = True) -> None:
        self.boards: list = []
        threads = window_threads()
        self.make(*runs, reader=FakeScanReader("work", threads, meta=dict(threads), own=(OWN,), confirmed=OWN),
                  board_factory=board_fakes.stand_in_factory(self.boards))
        self.reading.set_tab(ui.SCREEN_HOME)
        if scanned:
            self.scan()
        self.held: list = []
        self.worker = self.c.productivity._worker
        self.real_put = self.worker.put
        patcher = mock.patch.object(self.worker, "put", side_effect=self.held.append)
        patcher.start()
        self.addCleanup(patcher.stop)

    def land(self) -> None:
        """The oldest held job runs and lands."""
        self.real_put(self.held.pop(0))
        settle()

    def typed(self, text: str) -> None:
        bar = self.reading.command_bar
        bar.set_text(text)
        bar.input.returnPressed.emit()
        settle()

    def said(self) -> list[str]:
        """The real answers from the list so far (each says when it was checked)."""
        return [entry.entry[2] for entry in self.entries() if "(checked " in entry.entry[2]]

    def bar_note(self) -> str:
        return self.c.ask._shown[1]

    def board_lists(self) -> list:
        frames = self.boards[0].frames_sent().values() if self.boards else ()
        return [frame for frame in frames if frame["kind"] == "mail_list"]

    def test_the_answer_follows_the_wider_scan_once(self) -> None:
        self.held_app()
        before = len(self.entries())
        self.typed(self.QUESTION)
        self.assertEqual(self.entries()[-1].entry[2], self.CHECKING)
        self.assertEqual(len(self.entries()), before + 2)                  # YOU and JARVIS
        self.land()
        self.assertEqual(len(self.entries()), before + 3)
        answer = self.entries()[-1].entry[2]
        self.assertTrue(answer.startswith(self.FULL), answer)
        self.assertIn("(last 21 days)", answer)
        self.assertEqual(self.entries()[-1].link(), (persona.FOLLOWUPS_SHOW_LINK, ui.FOLLOWUPS_SHOW))
        self.assertEqual(self.bar_note(), answer)
        self.assertEqual(len(self.board_lists()), 1)
        self.c.productivity.hide(row_id_of("work", "throld0001"), days=None)      # a later change of the list
        self.c.productivity._changed()
        settle()
        self.assertEqual(len(self.entries()), before + 3)
        self.typed(self.QUESTION)                                            # asked again: answered at once, as before
        self.assertIn("(last 21 days)", self.entries()[-1].entry[2])
        self.assertEqual(self.held, [])

    def test_do_i_owe_anyone_is_answered_with_names(self) -> None:
        self.held_app()
        self.typed("do I owe anyone an email from the last 3 weeks?")
        self.assertEqual(self.entries()[-1].entry[2], self.CHECKING)
        self.land()
        answer = self.entries()[-1].entry[2]
        self.assertTrue(answer.startswith("2 threads wait on your answer: Cleo Fu and Ana Fu"), answer)
        self.assertIn("(last 21 days)", answer)

    def test_today_s_first_scan_still_running(self) -> None:
        self.held_app(scanned=False)
        self.scan()                                                        # the first scan, held
        self.assertEqual(len(self.held), 1)
        self.typed(self.QUESTION)
        self.land()                                                        # today's: the wider one follows it
        self.assertEqual(self.said(), [])
        self.land()
        answer, = self.said()
        self.assertIn("(last 21 days)", answer)

    def test_a_question_with_no_period_before_the_first_scan(self) -> None:
        self.held_app(scanned=False)
        self.typed("any follow-ups?")
        self.assertEqual(self.entries()[-1].entry[2], self.CHECKING)
        self.land()
        answer, = self.said()
        self.assertTrue(answer.startswith("1 thread waits on your answer and 1 on someone else's (checked "), answer)

    def test_the_wider_scan_lands_before_today_s_first(self) -> None:
        self.held_app(scanned=False)
        self.typed(self.QUESTION)
        self.typed("any follow-ups?")                                     # today's list: no scan has filled it
        self.land()                                                        # the wider one: today's is started
        self.assertEqual(self.said(), [])
        self.land()
        answer, = self.said()
        self.assertNotIn("last 21 days", answer)

    def test_a_scan_that_could_not_be_read_whole_says_so(self) -> None:
        self.held_app()
        self.reader.errors["throld0001"] = MailReadError("Gmail could not be read just now (503)", status=500)
        self.typed(self.QUESTION)
        self.land()
        self.assertIn(persona.FOLLOWUPS_UNREAD, self.entries()[-1].entry[2])

    def test_only_the_newest_question_is_answered(self) -> None:
        self.held_app()
        self.typed(self.QUESTION)
        self.typed("do I owe anyone an email from the last 3 weeks?")
        while self.held:
            self.land()
        answer, = self.said()
        self.assertTrue(answer.startswith("2 threads wait on your answer: Cleo Fu"), answer)

    def test_no_answer_once_it_is_too_late_turned_off_or_quitting(self) -> None:
        for name in ("three minutes", "window ended", "turned off", "quitting"):
            with self.subTest(name=name):
                self.held_app()
                self.typed(self.QUESTION)
                count = len(self.entries())
                if name == "three minutes":
                    self.app.clock.advance(seconds=181)
                elif name == "window ended":
                    self.app.clock.advance(31)
                    self.c.productivity._window_timer.timeout.emit()
                elif name == "turned off":
                    self.c.productivity.set_off(True)
                    self.c.productivity.set_off(False)
                else:
                    self.c.state = ui.STATE_QUITTING
                while self.held:
                    self.land()
                self.assertEqual(len(self.entries()), count)
                if name == "quitting":
                    self.c.state = ui.STATE_READING

    def test_after_another_ask_only_the_conversation_gets_it(self) -> None:
        self.held_app(draft())
        self.typed(self.QUESTION)
        self.typed("what should I cook tonight?")
        self.wait_run()
        note, count = self.bar_note(), len(self.entries())
        self.land()
        self.assertEqual(len(self.entries()), count + 1)
        self.assertIn("(last 21 days)", self.entries()[-1].entry[2])
        self.assertEqual(self.bar_note(), note)                            # the bar still says what that run said
        self.assertEqual(self.board_lists(), [])                           # and no list goes up over its answer

    def test_a_catch_up_scan_does_not_answer_again(self) -> None:
        self.held_app(scanned=False)
        self.typed("any follow-ups?")
        self.land()
        count = len(self.entries())
        self.assertTrue(self.c.productivity.request_scan("catch_up"))
        self.land()
        self.assertEqual(len(self.entries()), count)


class ScanAndDraftTests(FollowupsAppCase):
    def test_the_list_a_draft_and_a_sent_reply(self) -> None:
        app = self.make(draft(), extra="", )
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.assertEqual(self.rows(), [])                      # nothing before 20 s
            self.assertEqual(self.reader.lists, [])
            self.scan()
            rows = self.rows()
            self.assertEqual([(info.kind, info.who, info.age) for info in rows],
                             [("waiting", "Ana Fu", "3d"), ("owed", "Ben Fu", "5d")])
            self.assertTrue(self.panel.followups_meta.text().startswith(
                f"1 waiting {hud.MIDDLE_DOT} 1 owed {hud.MIDDLE_DOT} updated "), self.panel.followups_meta.text())
            self.assertEqual(self.reading.activity.entries()[0][2], "Follow-ups: 1 waiting, 1 owed")
            items = self.menu(self.row().row_id)
            self.assertEqual(list(items), [ui.FOLLOWUP_MENU_DRAFT["waiting"], ui.FOLLOWUP_MENU_WORDS,
                                           ui.FOLLOWUP_MENU_OPEN, ui.FOLLOWUP_MENU_HIDE_DAYS,
                                           ui.FOLLOWUP_MENU_HIDE_NEW])
            items[ui.FOLLOWUP_MENU_DRAFT["waiting"]].trigger()
            self.wait_run()
            card, = self.nudge_cards()
            self.assertEqual(card.unverified, frozenset({ANA}))   # NEW recipient: never typed
            widget = self.reading.action_card(card.id)
            self.assertEqual(widget.kind_label.full_text(), f"NUDGE {hud.MIDDLE_DOT} REPLY {hud.MIDDLE_DOT} WORK")
            entry = self.entries()[-1]
            self.assertEqual(entry.entry[2], persona.nudge_drafted_text(SUBJECT, "work"))
            self.assertEqual(app.voice.texts()[-1], "I've drafted a reply; it's waiting for your OK, sir.")
            self.assertEqual(self.reader.reads, ["thrwait001"])  # the one full read
            self.assertEqual(self.reading.command_bar.text(), "")
            self.assertEqual(self.row().state, hud.FOLLOWUP_DRAFT_WAITING)   # its draft waits now (R31)
            # Send (the NEW recipient ticked: as the Edit dialog's tick does, Jarvis knows the address now).
            self.c._history.add([ANA])
            self.c._refresh_actions_ui()
            settle()
            self.reader.meta["thrwait001"] = waiting_thread(gmail_message(
                "msgwait002", sender=OWN, to=ANA, subject=f"Re: {SUBJECT}", body="Confirmed.",
                msgid="<CAW2@mail.example.edu>", at_ms=at_ms(0), labels=("SENT",)))
            states = []
            original = self.reader.thread_metadata

            def watched(thread_id: str) -> dict:
                row = self.panel.followup_row(self.rows()[0].row_id)
                states.append(row.info().state if row is not None else "")
                return original(thread_id)

            self.reader.thread_metadata = watched
            self.send(card.id)
            self.assertTrue(wait_for(lambda: card.id not in self.c._jobs and app.senders["work"].sent, 10))
            settle()
        self.assertEqual(states, [hud.FOLLOWUP_CHECKING])          # "replied - checking" while it is read again
        self.assertEqual([info.kind for info in self.rows()], ["owed"])   # the answered row is gone (R47)
        self.assertEqual(app.voice.texts()[-1], "Sent, sir - your reply is on its way.")   # no subject (R27)
        for said in app.voice.texts():
            for secret in SECRETS:
                self.assertNotIn(secret, said)
        text = "\n".join(logs.output)
        rows = "\n".join(" ".join(row) for row in self.reading.activity.entries())
        for secret in SECRETS:
            self.assertNotIn(secret, text)
            self.assertNotIn(secret, rows)
        self.assertIn("Follow-ups: a thread checked again (sent)", text)
        task = next(task for task in self.c.live.snapshot() if task.kind == live.TASK_NUDGE)
        self.assertEqual([step.kind for step in task.steps][:2], [live.MODE_REQUEST, live.ASK_CHECKS])

    def test_the_scan_is_its_own_read_with_background_off(self) -> None:
        self.make(extra="\n[live]\nbackground = false\n")
        self.scan()
        reads = [task for task in self.c.live.snapshot() if task.kind == live.TASK_OWN_READS]
        self.assertTrue(reads and any(step.kind == live.MAIL_SCAN for step in reads[0].steps))   # R6
        self.assertFalse([task for task in self.c.live.snapshot() if task.kind == live.TASK_BACKGROUND])

    def test_deny_then_draft_again_reopens_the_denied_draft(self) -> None:
        self.make(draft(), draft(line=REPLY.replace("Confirmed.", "Confirmed again.")))
        self.scan()
        self.menu(self.row().row_id)[ui.FOLLOWUP_MENU_DRAFT["waiting"]].trigger()
        self.wait_run()
        card, = self.nudge_cards()
        self.c.edit_action(card.id)                                # the owner edits the draft, then denies it
        dialog = self.c._dialog
        self.assertIsNotNone(dialog)
        dialog.body_edit.setPlainText("Zq7 my own words")
        dialog._on_save()
        settle()
        self.assertTrue(self.c._is_edited(self.c._action(card.id)))
        self.c.deny_action(card.id)
        settle()
        self.assertTrue(self.c._store.is_decided(card.id))
        with self.assertLogs("briefing_reader", level="INFO") as logs:
            self.menu(self.row().row_id)[ui.FOLLOWUP_MENU_DRAFT["waiting"]].trigger()
            self.wait_run()
        self.assertIn("Nudge: a denied draft was replaced", "\n".join(logs.output))
        self.assertFalse(self.c._store.is_decided(card.id))       # a live card again (R15)
        self.assertEqual(self.reading.action_card(card.id).approve_text(), "Send")
        page = self.c._action(card.id)
        self.assertFalse(self.c._is_edited(page))                  # the denied card's Edit is gone with it
        self.assertIn("Confirmed again.", self.c._effective(page).body)
        self.assertNotIn("Zq7", self.c._effective(page).body)
        self.assertEqual(self.reading.action_card(card.id).kind_label.full_text(),
                         f"NUDGE {hud.MIDDLE_DOT} REPLY {hud.MIDDLE_DOT} WORK")   # not marked EDITED

    def test_a_sign_in_started_during_a_scan_cancels_it(self) -> None:
        """R19: AppController._start_sign_in stops a running header scan between two reads."""
        self.make()
        original = self.reader.thread_metadata
        jobs: list = []

        def read(thread_id: str) -> dict:
            found = original(thread_id)
            if not jobs:
                jobs.append(self.c.productivity._scan_job)
                self.c._start_sign_in("work")                      # e.g. Sign in on a card meanwhile
            return found

        self.reader.thread_metadata = read
        self.scan()
        self.assertTrue(jobs and jobs[0] is not None and jobs[0].cancel.is_set())
        report, = self.c.productivity.followups().reports
        self.assertEqual((report.partial, report.problem, len(self.reader.gets)), (True, "cancelled", 1))
        self.assertTrue(wait_for(lambda: self.c._connect_alias is None, 5), "the sign-in ended")

    def test_a_waiting_briefing_reply_is_shown_instead_of_a_new_run(self) -> None:
        line = (f"Reply: acct=work | thread=thrwait001 | msgid=<CAW1@mail.example.org> | gmid= | to={ANA} | cc= | "
                f"subject=Re: {SUBJECT} | replied=no | due= | link= | body=Thanks")
        app = self.make(lines=(line,))
        self.scan()
        info = self.row()
        self.assertEqual((info.state, info.state_text), (hud.FOLLOWUP_DRAFT_WAITING, "draft waiting"))
        items = self.menu(info.row_id)
        self.assertIn(ui.FOLLOWUP_MENU_SHOW, items)
        self.assertNotIn(ui.FOLLOWUP_MENU_DRAFT["waiting"], items)
        self.reading.command_bar.input.setFocus()
        items[ui.FOLLOWUP_MENU_SHOW].trigger()
        settle()
        card = self.reading.approvals.cards()[0]
        self.assertTrue(card.flashing())
        self.assertFalse(card.approve_button.hasFocus())           # the focus never moves to Send (R1)
        self.c._draft_row(info.row_id)                             # Draft anyway (a stale menu): refused
        settle()
        self.assertEqual(self.entries()[-1].entry[2], persona.nudge_waiting_text("sir"))
        self.assertEqual(app.factory.runner.started, [])

    def test_tell_jarvis_replaces_an_unedited_draft_and_answers_a_question(self) -> None:
        second = REPLY.replace("Confirmed.", "Confirmed, numbers attached Friday.")
        self.make(draft(question="Which date should I give?"), draft(line=second), draft(line=second))
        self.scan()
        row_id = self.row().row_id
        self.menu(row_id)[ui.FOLLOWUP_MENU_DRAFT["waiting"]].trigger()
        self.wait_run()
        question = self.entries()[-1]
        self.assertEqual(question.entry[2], "Question: Which date should I give?")
        self.assertEqual(question.link()[0], "Tell Jarvis what to say")
        self.c._on_conversation_link(question.link()[1])
        dialog = self.c._nudge_dialog
        self.assertIsInstance(dialog, hud.NudgeWordsDialog)           # R46
        dialog.input.setText("say Friday")
        dialog.ok_button.click()
        self.wait_run()
        cards = self.nudge_cards()
        self.assertEqual(len(cards), 1)
        self.assertIn("Friday", cards[0].body)                         # the unedited draft was replaced (R31)
        self.assertIn("The owner's words: say Friday", self.app.factory.runner.started[-1].stdin)
        self.assertEqual(self.reading.command_bar.text(), "")          # nothing bound to the bar
        with mock.patch.object(self.c, "_is_edited", return_value=True):
            self.menu(row_id)[ui.FOLLOWUP_MENU_WORDS].trigger()
            self.c._nudge_dialog.input.setText("say Monday")
            self.c._nudge_dialog.ok_button.click()
            settle()
        self.assertEqual(len(self.app.factory.runner.started), 2)      # an edited draft is never replaced
        self.assertEqual(self.entries()[-1].entry[2], persona.nudge_waiting_text("sir"))

    def test_a_guard_stop_reads_the_row_again(self) -> None:
        app = self.make()
        self.scan()
        info = self.row()
        newer = gmail_message("msgwait003", sender=OWN, to=ANA, subject=f"Re: {SUBJECT}", body="Done.",
                              msgid="<CAW3@mail.example.edu>", at_ms=at_ms(0.5), labels=("SENT",))
        self.reader.threads["thrwait001"] = waiting_thread(newer)
        self.reader.meta["thrwait001"] = waiting_thread(newer)
        gets = len(self.reader.gets)
        self.menu(info.row_id)[ui.FOLLOWUP_MENU_DRAFT["waiting"]].trigger()
        self.wait_run()
        self.assertEqual(self.entries()[-1].entry[2], "You've replied since, sir - nothing to draft. I'm updating "
                                                      "the list.")
        self.assertEqual(app.factory.runner.started, [])
        self.assertEqual(len(self.reader.gets), gets + 1)            # re-fetched at once, no Rescan (R47)
        self.assertEqual([row.kind for row in self.rows()], ["owed"])

    def test_a_brief_s_owes_you_an_answer_drafts_a_nudge(self) -> None:
        line = (f"Reply: acct=work | thread=throwed001 | msgid=<CAO1@mail.example.edu> | gmid= | to={BEN} | cc= | "
                f"subject=Re: Zq7subj Room booking | replied=no | due= | link= | body=Hi Ben,\\nAny news?\\nThanks")
        app = self.make(draft(line=line))
        self.scan()
        target = ThreadTarget("work", "throwed001", "owed", "msgowed001")
        self.c._brief_nudge_entries(SimpleNamespace(nudges=(("Ben Fu", "Zq7subj Room booking", "Sep 29", target),)))
        entry = self.entries()[-1]
        self.assertEqual(entry.entry[2], 'Ben Fu owes you an answer in "Zq7subj Room booking" (Sep 29).')
        self.assertEqual(entry.link()[0], "Draft a nudge")
        self.c._on_conversation_link(entry.link()[1])
        self.wait_run()
        self.assertEqual(len(app.factory.runner.started), 1)
        self.assertIn("kind=owed to you", app.factory.runner.started[0].stdin)
        task = next(task for task in self.c.live.snapshot() if task.kind == live.TASK_NUDGE)
        self.assertEqual(task.tag, "NUDGE")


class TypedAndMenuTests(FollowupsAppCase):
    def typed(self, text: str = "any follow-ups?") -> object:
        bar = self.reading.command_bar
        bar.set_text(text)
        bar.input.returnPressed.emit()
        settle()
        return self.entries()[-1]

    def test_a_typed_time_window_scans_wider_and_never_shows_older_rows(self) -> None:
        """2026-12-20: "who am I waiting on ... last 3 weeks" ignored the words and listed old rows."""
        older = gmail_thread("throld0001", [gmail_message(
            "msgold0001", sender="Cleo Fu <cleo.fu@example.org>", to=OWN, subject="Zq7subj Poster draft",
            body="Any news?", msgid="<CAC1@mail.example.org>", at_ms=at_ms(18))])
        ancient = gmail_thread("throld0002", [gmail_message(
            "msgold0002", sender="Dev Fu <dev.fu@example.org>", to=OWN, subject="Zq7subj Ancient thing",
            body="Old.", msgid="<CAD1@mail.example.org>", at_ms=at_ms(60))])
        threads = {"thrwait001": waiting_thread(), "throwed001": owed_thread(), "throld0001": older,
                   "throld0002": ancient}
        self.make(reader=FakeScanReader("work", threads, meta=dict(threads), own=(OWN,), confirmed=OWN))
        self.scan()
        self.assertEqual([info.who for info in self.rows()], ["Ana Fu", "Ben Fu"])     # today's 14 days: no Cleo, no Dev
        question = "who am I still waiting on a reply from? check my sent emails from the last 3 weeks"
        entry = self.typed(question)           # the wider scan runs (inline here); the answer comes from its rows
        self.assertEqual(max(days for _label, days, _max in self.reader.lists), 21)
        self.assertEqual(self.app.factory.runner.started, [])                         # never a planner run
        self.assertTrue(entry.entry[2].startswith("2 threads wait on your answer and 1 on someone else's (checked "),
                        entry.entry[2])
        self.assertIn("(last 21 days)", entry.entry[2])
        self.assertEqual([info.who for info in self.rows()], ["Cleo Fu", "Ana Fu", "Ben Fu"])   # 18 d, 3 d, 5 d; not Dev
        self.assertEqual([item.who for item in self.c.productivity.followups().waiting], ["Ana Fu"])   # today's list alone
        entry = self.typed("any follow-ups?")                                          # no time words: today's default
        self.assertTrue(entry.entry[2].startswith("1 thread waits on your answer and 1 on someone else's (checked "))
        self.assertNotIn("(last", entry.entry[2])
        self.assertEqual([info.who for info in self.rows()], ["Ana Fu", "Ben Fu"])
        entry = self.typed("my follow-ups since Monday")
        self.assertIn("(last ", entry.entry[2])

    def test_do_i_owe_anyone_an_email_names_who_waits_on_me(self) -> None:   # 2026-12-21
        self.make()
        entry = self.typed("do I owe anyone an email?")
        self.assertEqual(entry.entry[2], persona.followups_scanning_text("sir"))   # no scan yet: one starts
        entry = self.typed("do I owe anyone an email?")
        self.assertTrue(entry.entry[2].startswith("1 thread waits on your answer: Ana Fu (checked "), entry.entry[2])
        self.assertNotIn("Ben Fu", entry.entry[2])                     # Ben owes the owner, not the other way
        self.assertEqual(entry.link()[0], "Show follow-ups")
        self.assertEqual(self.app.factory.runner.started, [])          # never a planner run
        entry = self.typed("who do I need to reply to, last 2 days?")   # Ana wrote 3 days ago
        self.assertTrue(entry.entry[2].startswith("Nothing waits on your answer, sir (checked "), entry.entry[2])
        self.assertIn("(last 2 days)", entry.entry[2])
        self.assertEqual(entry.link()[0], "")
        self.c.productivity.set_off(True)
        settle()
        self.assertEqual(self.typed("who haven't I replied to?").entry[2], "Follow-ups are off on this PC.")

    def test_do_i_owe_never_says_nobody_when_mail_was_not_read(self) -> None:
        reader = FakeScanReader("work", {}, meta={}, own=(OWN,), confirmed=OWN)
        reader.errors = {"list:SENT": MailReadError("no", status=500, problem="failed"),
                         "list:INBOX": MailReadError("no", status=500, problem="failed")}
        self.make(reader=reader)
        self.scan()
        entry = self.typed("do I owe anyone a reply?")
        self.assertTrue(entry.entry[2].startswith("I saw nothing waiting on your answer, sir, but I couldn't read all "
                                                  "your mail (checked "), entry.entry[2])
        for question in ("any follow-ups?", "what's waiting on me?"):   # the whole list: the same honesty
            answer = self.typed(question).entry[2]
            self.assertTrue(answer.startswith("I saw nothing waiting on you or on anyone else, sir, but I couldn't "
                                              "read all your mail (checked "), answer)
            self.assertNotIn("Nothing waits", answer)

    def test_a_wider_scan_that_was_partial_never_says_nobody(self) -> None:
        """The wider scan's own reports go with its rows: today's scan was whole, the wider one was not."""
        for status, note in ((429, "(partial - Gmail asked me to slow down)."), (500, "")):
            with self.subTest(status=status):
                self.make()
                self.scan()
                self.reader.errors = {"list:SENT": MailReadError("no", status=status, problem="failed")}
                answer = self.typed("do I owe anyone an email from the last 3 weeks?").entry[2]
                self.assertEqual(max(days for _label, days, _max in self.reader.lists), 21)
                self.assertTrue(answer.startswith("I saw nothing waiting on your answer, sir, but I couldn't read all "
                                                  "your mail (checked "), answer)
                self.assertIn("(last 21 days)", answer)
                self.assertIn(note, answer)
                self.assertEqual(self.panel.followups_meta.text(), "partial - Gmail asked Jarvis to slow down")
                answer = self.typed("who am I waiting on, last 3 weeks?").entry[2]     # the same scan, the counts
                self.assertTrue(answer.startswith("I saw nothing waiting on you or on anyone else, sir, but"), answer)
                answer = self.typed("any follow-ups?").entry[2]                        # today's scan was whole
                self.assertTrue(answer.startswith("1 thread waits on your answer and 1 on someone else's "), answer)
                self.assertNotIn("partial", answer)

    def test_wider_rows_before_any_scan_of_today_are_a_whole_read(self) -> None:
        self.make()
        answer = self.typed("do I owe anyone an email from the last 3 weeks?").entry[2]
        self.assertTrue(answer.startswith("1 thread waits on your answer: Ana Fu (checked "), answer)
        self.assertIn("(last 21 days)", answer)
        self.assertNotIn("partial", answer)
        self.make(reader=FakeScanReader("work", {}, meta={}, own=(OWN,), confirmed=OWN))
        answer = self.typed("do I owe anyone an email from the last 3 weeks?").entry[2]
        self.assertTrue(answer.startswith("Nothing waits on your answer, sir (checked "), answer)

    def test_a_short_window_says_the_newest_mail_is_not_counted(self) -> None:
        self.make()
        self.scan()
        for question in ("do I owe anyone an email today?", "what follow-ups do I have today?"):
            with self.subTest(question=question):
                answer = self.typed(question).entry[2]
                self.assertTrue(answer.endswith("(last 1 day). Mail from the last 20 hours isn't counted yet."), answer)
        answer = self.typed("do I owe anyone an email right now?").entry[2]     # rows, no window: no clause
        self.assertTrue(answer.startswith("1 thread waits on your answer: Ana Fu "), answer)
        self.assertNotIn("isn't counted", answer)

    def test_typed_followups_for_every_state(self) -> None:
        self.make()
        entry = self.typed()
        self.assertEqual(entry.entry[2], persona.followups_scanning_text("sir"))   # no scan yet: one starts
        self.assertEqual(self.app.factory.runner.started, [])
        entry = self.typed()
        self.assertTrue(entry.entry[2].startswith("1 thread waits on your answer and 1 on someone else's (checked "))
        self.assertEqual(entry.link()[0], "Show follow-ups")
        self.c._on_conversation_link(entry.link()[1])
        self.c.productivity.set_off(True)
        settle()
        entry = self.typed()
        self.assertEqual((entry.entry[2], entry.link()[0]), ("Follow-ups are off on this PC.", "Turn on"))
        self.assertEqual(self.panel.followup_notes(), ["Follow-ups are off on this PC"])
        self.c._on_conversation_link(entry.link()[1])
        settle()
        self.assertFalse(self.c.productivity.followups().off)

    def test_typed_followups_when_nothing_could_be_checked(self) -> None:
        """R45: never "nothing waits" (nor "checking now") when no account was or can be read."""
        sign_in = "Sign in again so Jarvis can read work mail."
        reader = FakeScanReader("work", {}, meta={}, confirmed="", problem_word="identity")
        self.make(reader=reader)
        self.scan()
        entry = self.typed()
        self.assertEqual((entry.entry[2], entry.link()[0]), (sign_in, "Sign in"))
        with mock.patch.object(self.c, "sign_in_for_mail") as signs_in:
            self.c._on_conversation_link(entry.link()[1])
        signs_in.assert_called_once_with("work")
        reader.confirmed = OWN
        reader.errors = {"list:SENT": MailReadError("no", status=403, problem="failed")}
        self.c.productivity.request_scan("test")
        settle()
        self.assertEqual(self.c.productivity.followups().notes, (("work", "refused"),))
        self.assertEqual(self.typed().entry[2], sign_in)
        self.c.productivity.request_scan("test")                       # stopped until the next sign-in
        settle()
        self.assertEqual(self.c.productivity.followups().notes, (("work", "stopped"),))
        self.assertEqual(self.typed().entry[2], sign_in)
        self.assertIs(self.c.productivity.config.ask, self.c.config.ask)
        object.__setattr__(self.c.config.ask, "read_mail", False)     # [ask] read_mail = false (a frozen config)
        lists = len(reader.lists)
        for _again in range(2):
            entry = self.typed()
            self.assertEqual((entry.entry[2], entry.link()[0]), ("Reading mail is off ([ask] read_mail).", ""))
        self.assertEqual(len(reader.lists), lists)                     # no scan asked for
        self.assertEqual(self.app.factory.runner.started, [])

    def test_typed_followups_while_a_sign_in_is_open(self) -> None:
        self.make()
        self.c._connect_alias = "work"                                 # a Google sign-in in the browser
        try:
            self.assertEqual(self.typed().entry[2], ui.ASK_SIGN_IN_FIRST + ".")
            self.assertEqual(self.reader.lists, [])                    # no scan meanwhile (R19)
        finally:
            self.c._connect_alias = None
        self.assertEqual(self.typed().entry[2], persona.followups_scanning_text("sir"))
        self.assertEqual(len(self.reader.lists), 2)

    def test_unconfirmed_none_and_partial(self) -> None:
        reader = FakeScanReader("work", {}, meta={}, confirmed="", problem_word="unconfirmed")
        self.make(reader=reader)
        self.scan()
        entry = self.typed()
        self.assertEqual((entry.entry[2], entry.link()[0]), ('Confirm which Google account "work" is first.',
                                                             "Confirm"))
        self.assertEqual(self.panel.followup_notes(), ['Confirm which Google account "work" is first'])
        with mock.patch.object(self.c, "_ask_account", return_value=True) as asked:
            self.c._on_conversation_link(entry.link()[1])
        asked.assert_called_once_with("work")
        reader.confirmed = OWN
        self.c.productivity.request_scan("test")
        settle()
        self.assertEqual(self.typed().entry[2][:43], "Nothing waits on you or on anyone else, sir")
        reader.errors = {"list:INBOX": MailReadError("slow", status=429)}
        self.c.productivity.request_scan("test")
        settle()
        self.assertIn("(partial - Gmail asked me to slow down).", self.typed().entry[2])
        self.assertEqual(self.panel.followups_meta.text(), "partial - Gmail asked Jarvis to slow down")

    def test_hide_show_hidden_unhide_turn_off_and_rescan(self) -> None:
        self.make()
        self.scan()
        waiting = self.row()
        self.menu(waiting.row_id)[ui.FOLLOWUP_MENU_HIDE_DAYS].trigger()
        settle()
        self.assertEqual([row.kind for row in self.rows()], ["owed"])
        self.menu(self.row("owed").row_id)[ui.FOLLOWUP_MENU_HIDE_NEW].trigger()
        settle()
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.panel.followups_empty.text(), "Nothing waits on you")
        self.c._on_followups_menu()
        menu = self.c._followup_menu
        titles = [action.text() for action in menu.actions() if action.text()]
        self.assertEqual(titles, ["Rescan", "Show hidden (2)", "Turn off on this PC"])
        hidden = next(action.menu() for action in menu.actions() if action.text() == "Show hidden (2)")
        unhide = [action for action in hidden.actions() if action.text().startswith("Unhide: Ana Fu")]
        unhide[0].trigger()
        settle()
        self.assertEqual([row.kind for row in self.rows()], ["waiting"])
        lists = len(self.reader.lists)
        self.c._on_followups_menu()
        next(action for action in self.c._followup_menu.actions() if action.text() == "Rescan").trigger()
        settle()
        self.assertEqual(len(self.reader.lists), lists + 2)
        self.assertEqual([row.kind for row in self.rows()], ["waiting"])   # the owed row stays hidden
        self.c._on_followups_menu()
        next(action for action in self.c._followup_menu.actions() if action.text() == "Turn off on this PC").trigger()
        settle()
        self.assertTrue(self.c._prefs_store().followups_off)
        self.assertEqual(self.panel.followups_meta.text(), "off")
        self.c._on_followups_link(ui.FOLLOWUPS_ON)
        settle()
        self.assertFalse(self.c._prefs_store().followups_off)

    def test_off_without_the_bundle_or_a_mail_reader(self) -> None:
        app = AppHarness(self, readers={"work": FakeScanReader("work", {}, meta={})})
        app.reading(autoplay=False)
        self.assertFalse(app.c.window.reading.followups_stage.followups_visible())
        self.assertFalse(app.c.window.reading.followups_available())


def noise_threads(count: int, *, days: float = 4.0, start: int = 0) -> dict:
    """``count`` inbox threads from a no-reply sender (read, never listed), ``days`` old."""
    return {f"thrnoise{n:03d}": gmail_thread(f"thrnoise{n:03d}", [gmail_message(
        f"msgnoise{n:03d}", sender="no-reply@example.org", to=OWN, subject=f"Zq7subj Notice {n}", body="Automatic.",
        msgid=f"<CAN{n}@mail.example.org>", at_ms=at_ms(days + n / 1000))]) for n in range(start, start + count)}


class DatedScanReader(FakeScanReader):
    """FakeScanReader that lists only the threads inside the asked days, as Gmail's newer_than does."""

    def scan_ids(self, *, label: str, days: int, max_threads: int, page_token: str = ""):
        every = self.meta
        self.meta = {key: data for key, data in every.items()
                     if max(int(message["internalDate"]) for message in data["messages"]) >= at_ms(days)}
        try:
            return super().scan_ids(label=label, days=days, max_threads=max_threads, page_token=page_token)
        finally:
            self.meta = every


class ShorterAfterLongerTests(FollowupsAppCase):
    """2026-12-28, live: "last 30 days", then "last 3 weeks" within ten minutes was counted from the 30-day list, which
    shares its 300 threads with older mail: 17 instead of 19."""

    MONTH, WEEKS = "any follow-ups from the last 30 days?", "any follow-ups from the last 3 weeks?"

    def quota_app(self, old_sent: int) -> None:
        """Ana (3 days) and Cleo (20 days) wait, 230 notices lie between them and ``old_sent`` sent threads are 25 days
        old: with 110 of those, a 30-day list is full before it gets to Cleo."""
        threads = {**window_threads(), **noise_threads(230, days=15)}
        threads["throld0001"]["messages"][0]["internalDate"] = str(at_ms(20))
        for n in range(old_sent):
            threads[f"thrsent{n:04d}"] = gmail_thread(f"thrsent{n:04d}", [gmail_message(
                f"msgsent{n:04d}", sender=OWN, to="no-reply@example.org", subject=f"Zq7subj Form {n}", body="Done.",
                msgid=f"<CAS{n}@mail.example.edu>", at_ms=at_ms(25), labels=("SENT",))])
        for number, data in enumerate(threads.values()):
            data["historyId"] = str(1000 + number)

        class Reader(DatedScanReader, QuotaScanReader):
            pass

        clock: list = []
        app = self.make(reader=Reader("work", threads, meta=threads, own=(OWN,), confirmed=OWN,
                                      clock=lambda: clock[0].clock.now().timestamp()))
        clock.append(app)
        scanner = self.c.productivity._scanner
        scanner._monotonic = self.reader.clock
        scanner._sleep = lambda seconds: app.clock.advance(seconds=seconds)
        self.scan()

    def typed(self, question: str) -> str:
        self.c._on_followups_route(question)
        settle()
        return self.entries()[-1].entry[2]

    def test_a_cut_longer_list_does_not_answer_for_a_shorter_period(self) -> None:
        self.quota_app(110)
        month = self.typed(self.MONTH)
        self.assertTrue(month.startswith("At least 1 thread waits on your answer"), month)
        weeks = self.typed(self.WEEKS)
        self.assertTrue(weeks.startswith("2 threads wait on your answer"), weeks)          # Cleo too, and not "at least"
        self.assertIn("(last 21 days)", weeks)
        read, lists = len(self.reader.read), len(self.reader.lists)
        self.assertEqual(read, len(set(self.reader.read)))                 # nothing the 30-day scan read was read again
        self.assertEqual(self.typed(self.WEEKS), weeks)
        self.assertEqual(len(self.reader.lists), lists)                    # asked again: its own list answers
        self.assertTrue(self.typed(self.MONTH).startswith("At least 1 thread waits on your answer"))
        self.assertEqual((len(self.reader.read), self.reader.refused), (read, 0))      # back to 30 days: no header read

    def say(self, text: str) -> str:
        """Typed in the Ask box, as the owner does."""
        bar = self.reading.command_bar
        bar.set_text(text)
        bar.input.returnPressed.emit()
        settle()
        return self.entries()[-1].entry[2]

    def test_a_time_alone_is_the_question_before_it_again(self) -> None:
        """2027-01-01: "what about the last 3 weeks?" went to Claude, which starts no scan: the cut 30-day list answered."""
        self.quota_app(110)
        self.assertTrue(self.say("do I owe anyone an email from the last 30 days?").startswith("At least"))
        weeks = self.say("what about the last 3 weeks?")
        self.assertIn("Cleo", weeks)                                       # who waits, as the question before asked
        self.assertIn("last 21 days", weeks)
        self.assertNotIn("t least", weeks)
        self.assertEqual(self.entries()[-2].entry[2], "what about the last 3 weeks?")     # shown as it was typed
        fortnight = self.say("and the last 2 weeks?")                      # and once more
        self.assertIn("last 14 days", fortnight)
        self.assertIn("Ana", fortnight)
        self.assertEqual(self.c._followups_before(), "")                   # the words typed now come right after: not yet
        self.c.ask.requests += 1
        self.assertTrue(self.c._followups_before())
        self.c.ask.requests += 1                                           # something else was asked since
        self.assertEqual(self.c._followups_before(), "")
        self.c.ask.requests -= 1
        self.app.clock.advance(minutes=31)
        self.assertEqual(self.c._followups_before(), "")

    def test_what_waited_is_taken_in_the_order_it_was_said(self) -> None:
        self.quota_app(5)
        ask = self.c.ask
        ask.set_next_wait(lambda: False)

        def turn() -> None:
            ask._next_due = 0.0
            ask._ask_held()
            settle()

        ask._line.append(ask_ui._Waiting("what about today?"))             # said before the follow-up question
        self.say("any follow-ups from the last 3 weeks?")
        turn()
        self.assertEqual(self.c.productivity._window_days(), 21)           # Claude's: not the list for today
        self.assertTrue(wait_for(lambda: not ask.busy, 10))
        ask._let_go()
        ask._line.clear()
        ask.bar.clear_input()
        ask._line += [ask_ui._Waiting(self.MONTH), ask_ui._Waiting("what about the last 2 months?")]   # both waited
        turn()
        self.assertEqual(self.c.productivity._window_days(), 30)
        turn()
        self.assertEqual(self.c.productivity._window_days(), 60)
        ask._line += [ask_ui._Waiting(self.MONTH), ask_ui._Waiting("what about the last 3 weeks?")]
        for days in (30, 21):                                              # the owner's own Enter on each of them
            ask._next_due = time.monotonic() + 60
            ask._ask_held()                                                # the bar shows it, held
            self.assertTrue(ask.bar.held())
            ask.bar.input.returnPressed.emit()
            settle()
            self.assertEqual(self.c.productivity._window_days(), days)

    def test_a_time_alone_is_said_to_claude_once_he_answers_or_asks(self) -> None:
        self.quota_app(5)
        for name, claude in (("a click started a run", lambda: self.c._on_ask_started(99, "Plan my day")),
                             ("the run before it ends with a question", lambda: self.c._on_ask_outcome(
                                 AskOutcome(ok=True, kind="ok", say="Which day do you mean?")))):
            with self.subTest(name):
                self.say(self.MONTH)
                self.c.ask.requests += 1
                self.assertTrue(self.c._followups_before())
                claude()
                self.assertEqual(self.c._followups_before(), "")

    def test_asked_again_while_the_longer_scan_runs_it_is_not_answered_from_that_one(self) -> None:
        self.quota_app(110)
        weeks = self.typed(self.WEEKS)
        self.assertTrue(weeks.startswith("2 threads wait on your answer"), weeks)
        worker, held = self.c.productivity._worker, []
        real_put = worker.put
        with mock.patch.object(worker, "put", side_effect=held.append):
            self.typed(self.MONTH)
            self.assertEqual(self.typed(self.WEEKS), persona.followups_scanning_text("sir"))
            while held:
                real_put(held.pop(0))
                settle()
        again = self.entries()[-1].entry[2]
        self.assertTrue(again.startswith("2 threads wait on your answer"), again)

    def test_a_thread_gone_from_the_shorter_list_never_comes_back(self) -> None:
        self.quota_app(110)
        self.typed(self.MONTH)
        del self.reader.meta["thrwait001"]                                 # Ana's thread is deleted
        self.assertTrue(self.typed(self.WEEKS).startswith("1 thread waits on your answer"))
        cache = self.c.productivity._scanner._wide_cache["work"]
        self.assertNotIn("thrwait001", cache)
        self.assertIn("thrsent0109", cache)                                # 25 days old: kept for the next 30-day one

    def test_a_whole_longer_list_still_answers_at_once(self) -> None:
        self.quota_app(5)
        self.assertTrue(self.typed(self.MONTH).startswith("2 threads wait on your answer"))
        lists = len(self.reader.lists)
        self.assertTrue(self.typed(self.WEEKS).startswith("2 threads wait on your answer"))
        self.assertEqual(len(self.reader.lists), lists)

    def test_a_shorter_question_while_the_longer_scan_runs_waits_for_its_own(self) -> None:
        for old_sent, scans in ((110, 2), (5, 1)):                         # a whole 30-day list answers it itself
            with self.subTest(old_sent=old_sent):
                self.quota_app(old_sent)
                worker, held = self.c.productivity._worker, []
                real_put = worker.put
                with mock.patch.object(worker, "put", side_effect=held.append):
                    self.typed(self.MONTH)
                    self.assertEqual(self.typed(self.WEEKS), persona.followups_scanning_text("sir"))
                    before = len(self.entries())
                    for left in range(scans, 0, -1):
                        self.assertEqual(len(self.entries()), before)
                        real_put(held.pop(0))
                        settle()
                        self.assertEqual(len(held), left - 1)
                answer = self.entries()[-1].entry[2]
                self.assertEqual(len(self.entries()), before + 1)
                self.assertTrue(answer.startswith("2 threads wait on your answer"), answer)


class CutListTests(FollowupsAppCase):
    """2026-12-27: a list cut at its cap never says that nobody waits, and its counts never sound complete."""

    CAP = "scan_max_threads = 20"
    typed, lists, last = BoardFollowupTests.typed, BoardFollowupTests.lists, BoardFollowupTests.last
    READ = "in the newest 20 threads I read"

    def reader_of(self, threads: dict, alias: str = "work") -> FakeScanReader:
        reader = DatedScanReader(alias, threads, meta=dict(threads), own=(OWN,), confirmed=OWN)
        reader.listing_ends = True      # reading on finds no further: a list cut at the limit stays cut
        return reader

    def answer(self, question: str) -> str:
        self.c._on_followups_route(question)
        settle()
        return self.entries()[-1].entry[2]

    def test_cut_with_rows(self) -> None:
        self.make(reader=self.reader_of({"thrwait001": waiting_thread(), **noise_threads(25)}), extra=self.CAP)
        self.scan()
        answer = self.answer("do I owe anyone an email?")
        self.assertTrue(answer.startswith(f"At least 1 thread waits on your answer {self.READ}: Ana Fu (checked "),
                        answer)
        answer = self.answer("any follow-ups?")
        self.assertTrue(answer.startswith("At least 1 thread waits on your answer and I saw nothing waiting on someone "
                                          f"else's {self.READ} (checked "), answer)
        self.assertNotIn("partial", answer)
        self.assertNotIn("couldn't read", answer)
        self.assertIn("1 waiting \u00b7 0 owed \u00b7 newest 20 read \u00b7 updated ", self.panel.followups_meta.text())
        self.assertEqual(self.c._context_facts().replies_more, True)
        self.assertEqual(self.c._mode_inputs().followup_cut, True)

    def test_cut_with_none(self) -> None:
        self.make(reader=self.reader_of(noise_threads(25)), extra=self.CAP)
        self.scan()
        for question, start in (
                ("do I owe anyone an email?", f"I saw nothing waiting on your answer {self.READ}, sir;"),
                ("any follow-ups?", f"I saw nothing waiting on you or on anyone else {self.READ}, sir;")):
            with self.subTest(question=question):
                answer = self.answer(question)
                self.assertTrue(answer.startswith(start), answer)
                self.assertNotIn("Nothing waits", answer)
        self.assertEqual(self.panel.followups_empty.text(),
                         "Nothing seen waiting in the newest 20 threads; older mail wasn't read")
        activity = [row[2] for row in self.reading.activity.entries()]
        self.assertIn("Follow-ups: 0 waiting, 0 owed in the newest 20 threads", activity)
        # What the planner, the day plan and the morning rundown are handed says so too.
        self.assertEqual(self.c._ask_followups("who is waiting on me?").cut_read, 20)
        self.assertEqual(self.c._mode_inputs().followup_cut, True)
        self.assertIn("never say that nobody is waiting", self.c.rundown._request(self.c._briefing).prompt)

    def test_exactly_at_the_limit_is_not_cut(self) -> None:
        self.make(reader=self.reader_of(noise_threads(20)), extra=self.CAP)
        self.scan()
        answer = self.answer("do I owe anyone an email?")
        self.assertTrue(answer.startswith("Nothing waits on your answer, sir (checked "), answer)
        self.assertEqual(self.panel.followups_empty.text(), "Nothing waits on you")
        self.assertEqual(self.c._mode_inputs().followup_cut, False)

    def test_one_account_cut_and_one_not(self) -> None:
        self.reader = self.reader_of(noise_threads(25))
        school = self.reader_of(noise_threads(2, start=100), "school")
        app = AppHarness(self, readers={"work": self.reader, "school": school}, productivity=True, prod_extra=self.CAP)
        app.reading(autoplay=False)
        app.c.ask.start()
        self.assertTrue(wait_for(lambda: app.c.ask.ready is not None), "readiness checked")
        self.app, self.c, self.reading = app, app.c, app.c.window.reading
        self.panel = self.reading.followups_stage
        self.scan()
        self.assertEqual([report.cut for report in self.c.productivity.followups().reports], [False, True])
        answer = self.answer("do I owe anyone an email?")
        self.assertTrue(answer.startswith("I saw nothing waiting on your answer in the newest 22 threads I read, sir;"),
                        answer)

    def two_accounts(self, work: dict, school: dict, **more) -> FakeScanReader:
        """Both accounts, not scanned yet; the school's reader (self.reader is the work one)."""
        self.reader = self.reader_of(work)
        other = self.reader_of(school, "school")
        app = AppHarness(self, readers={"work": self.reader, "school": other}, productivity=True, prod_extra=self.CAP,
                         **more)
        app.reading(autoplay=False)
        app.c.ask.start()
        self.assertTrue(wait_for(lambda: app.c.ask.ready is not None), "readiness checked")
        self.app, self.c, self.reading = app, app.c, app.c.window.reading
        self.panel = self.reading.followups_stage
        return other

    def test_a_cut_scan_that_was_also_partial_never_says_how_many_were_read(self) -> None:
        school = self.two_accounts(noise_threads(25), noise_threads(2, start=100))
        school.errors["list:SENT"] = MailReadError("Gmail could not be read just now (503)", status=503)
        self.scan()
        self.assertEqual(self.panel.followups_empty.text(), "partial - a read failed; the next scan tries again")
        activity = [row[2] for row in self.reading.activity.entries()]
        self.assertIn("Follow-ups: 0 waiting, 0 owed (partial)", activity)
        self.assertNotIn("newest", " ".join((self.panel.followups_meta.text(), *activity)))

    def test_the_board_frame_of_a_cut_and_partial_list_never_says_how_many_were_read(self) -> None:
        self.boards: list = []
        school = self.two_accounts({"thrwait001": waiting_thread(), **noise_threads(25)}, noise_threads(2, start=100),
                                   board_factory=board_fakes.stand_in_factory(self.boards))
        school.errors["list:SENT"] = MailReadError("Gmail could not be read just now (503)", status=503)
        self.reading.set_tab(ui.SCREEN_HOME)
        self.scan()
        self.typed("any follow-ups?")
        (frame,) = self.lists()
        self.assertEqual(frame["meta"], "1 waiting \u00b7 0 owed \u00b7 partial")

    def test_a_partial_scan_of_a_whole_list_never_says_nothing_waits_on_the_screen(self) -> None:
        reader = self.reader_of(noise_threads(2))
        reader.errors["list:SENT"] = MailReadError("Gmail could not be read just now (503)", status=503)
        self.make(reader=reader, extra=self.CAP)
        self.scan()
        self.assertEqual(self.panel.followups_empty.text(), "partial - a read failed; the next scan tries again")

    def test_a_wider_window_that_was_cut(self) -> None:
        threads = {**noise_threads(15), **noise_threads(20, days=17, start=100)}
        self.make(reader=self.reader_of(threads), extra=self.CAP)
        self.scan()
        answer = self.answer("do I owe anyone an email from the last 3 weeks?")       # 21 days list up to 30
        self.assertTrue(answer.startswith("I saw nothing waiting on your answer in the newest 30 threads I read, sir;"),
                        answer)
        self.assertIn("(last 21 days)", answer)
        answer = self.answer("do I owe anyone an email?")                              # today's list is whole
        self.assertTrue(answer.startswith("Nothing waits on your answer, sir (checked "), answer)

    def test_a_typed_count_stops_at_the_rows_shown_and_says_at_least(self) -> None:
        threads = {f"thrmany{n:03d}": gmail_thread(f"thrmany{n:03d}", [gmail_message(
            f"msgmany{n:03d}", sender=f"Person {n} <person{n}@example.org>", to=OWN, subject=f"Zq7subj Question {n}",
            body="Can you confirm?", msgid=f"<CAM{n}@mail.example.org>", at_ms=at_ms(3 + n / 1000))])
            for n in range(42)}
        self.make(reader=self.reader_of(threads))
        self.scan()
        answer = self.answer("any follow-ups?")
        self.assertTrue(answer.startswith("At least 40 threads wait on your answer and 0 on someone else's (checked "),
                        answer)

    def test_the_board_frame_of_a_cut_list(self) -> None:
        self.boards: list = []
        threads = {"thrwait001": waiting_thread(), **noise_threads(25)}
        self.make(reader=self.reader_of(threads), extra=self.CAP,
                  board_factory=board_fakes.stand_in_factory(self.boards))
        self.reading.set_tab(ui.SCREEN_HOME)
        self.scan()
        self.typed("any follow-ups?")
        (frame,) = self.lists()
        frame_id, ref = frame["id"], frame["body"]["rows"][0]["ref"]
        self.assertEqual(frame["meta"], "1 waiting \u00b7 0 owed \u00b7 newest 20 read")
        self.assertTrue(self.c.productivity.hide(ref, days=None))
        settle()
        frame = self.last(frame_id)
        self.assertEqual((frame["status_text"], frame["body"]["rows"]),
                         ("Nothing seen waiting in the newest 20 threads; older mail wasn't read", []))


if __name__ == "__main__":
    unittest.main()
