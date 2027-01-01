"""The short briefing in the app (PLAN-briefing parts 2-4; rundown_ui): the rundown spoken as one short section, its
BRIEFING screen, Read everything, the board's Briefing group and its buttons, the owner's answers applied at once, the
Settings list, the usage log and the test guard. Offscreen; fake rundown makers and fake engines only - no model, no
Claude Code, no sound (the player is FakePlayer). Every name is made up."""

from __future__ import annotations

import logging
import tempfile
import threading
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from PySide6.QtWidgets import QApplication

from briefing_reader import persona, rundown_ui, states_view, ui
from briefing_reader.ask import cli
from briefing_reader.ask.planner import AskOutcome, LocalReport
from briefing_reader.ask.usage import UsageLog
from briefing_reader.briefing_prefs import VERDICT_DONE, VERDICT_IMPORTANT
from briefing_reader.rundown import (OFFLINE_REASON, ORIGIN_CLAUDE, ORIGIN_FALLBACK, DeadlineRow, Newsletter, Opportunity, Question,
                                     Rundown, RundownCache, RundownItem, apply_prefs, fallback_rundown)
from tests import board_fakes
from tests import test_rundown as page_fixture
from tests.ui_fakes import AppHarness, fonts, settle, wait_for

RUNDOWN_ON = "\n[briefing]\nrundown = true\n"
ITEMS = (
    RundownItem(key="northwind account setup", title="Set up your Northwind account", why="You start Tuesday.",
                when="Tue", kind="career", rank=1, link="https://www.example.com/northwind"),
    RundownItem(key="riley essay draft", title="Review Riley's essay draft", why="Due today.", when="Today",
                kind="school", rank=2),
    RundownItem(key="day:2026-10-05", title="Monday is packed", kind="school", rank=3,
                lines=("11:00 Coaching with Sam", "1 PM Seminar with Jordan")),
    RundownItem(key="tailspin club dues", title="Pay the Tailspin club dues", why="Due Friday.", when="Fri",
                kind="extracurricular", rank=4),
)
SAY = ("Northwind starts Tuesday and your account still isn't set up. Riley's essay draft needs your review today. "
       "Monday is packed. Tailspin club dues are due Friday. One quick question is on the board.")
RUNDOWN = Rundown(
    say=SAY, items=ITEMS,
    questions=(Question(key="contoso hackathon", text="Contoso Hackathon shows an old date. Still on?"),),
    opportunities=(Opportunity(key="fabrikam swe intern", org="Fabrikam", role="SWE intern", place="Remote",
                               link="https://jobs.example.com/fabrikam"),
                   Opportunity(key="litware data intern", org="Litware", role="Data intern", place="Austin",
                               link="https://jobs.example.org/litware")),
    newsletters=(Newsletter("Tech Weekly", "Small teams ship faster with plain tools."),),
    deadlines=(DeadlineRow("essay final", date(2026, 10, 6), "Essay final", "11 PM"),),
    origin=ORIGIN_CLAUDE)
TITLES = [item.title for item in ITEMS] + ["Contoso Hackathon", "Fabrikam", "Litware", "Tech Weekly", "Essay final"]
_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_rundown_app", "-platform", "offscreen"])
    fonts()


class Maker:
    """A fake rundown maker (runs where the app runs it: Ask's side thread). ``gate``: it waits until set; ``fail``: it
    raises (the app falls back to Jarvis's own ranking)."""

    def __init__(self, app: Any, *, gate: threading.Event | None = None, fail: bool = False) -> None:
        self.app = app
        self.gate = gate
        self.fail = fail
        self.threads: list[str] = []

    def __call__(self, request: Any, cancel: threading.Event) -> Rundown:
        self.threads.append(threading.current_thread().name)
        if self.gate is not None:
            self.gate.wait(10)
        if self.fail:
            raise RuntimeError("the fake run failed")
        made = replace(RUNDOWN, page_stamp=request.page_stamp, cache_key=request.cache_key)
        self.app.rundown.cache.put(made)          # as make_rundown keeps a Claude rundown, before the answers
        return apply_prefs(made, request.prefs)


class RundownApp(unittest.TestCase):
    def make(self, *, board: bool = False, rundown: bool = True, **maker: Any) -> AppHarness:
        self.boards: list[Any] = []
        harness = AppHarness(self, config_extra=RUNDOWN_ON if rundown else "",
                             board_factory=board_fakes.stand_in_factory(self.boards) if board else None)
        self.c = harness.c
        self.maker = Maker(self.c, **maker)
        self.c.rundown.maker = self.maker
        return harness

    def ready(self) -> None:
        self.assertTrue(wait_for(lambda: self.c._script is not None, 10))

    def press(self, frame: dict[str, Any], row: int, act: str, **extra: Any) -> bool:
        """A button of a briefing frame as the page posts it: the frame, the row, that row's token and the word."""
        token = extra.pop("token", frame["body"]["rows"][row]["token"] if row < len(frame["body"]["rows"]) else "")
        return self.boards[0].request("briefing", id=frame["id"], row=row, token=token, act=act, **extra)

    # ---- part 2: the spoken rundown ----------------------------------------------------------------------------

    def test_it_waits_for_the_rundown_then_says_one_short_section(self) -> None:
        gate = threading.Event()
        harness = self.make(gate=gate)
        self.c.ask.start()                                               # the ask thread (the app starts it at once)
        harness.reading()
        c = self.c
        self.assertIsNone(c._script)                                     # never the whole page meanwhile
        self.assertEqual(c.player.starts, [])
        stage = c.window.reading.briefing_stage
        self.assertEqual(stage.greeting(), rundown_ui.WAIT_TEXT)
        c.toggle_play()                                                  # Play waits for it (no retry, no reading)
        self.assertEqual(c.player.starts, [])
        gate.set()
        self.ready()
        script = c._script
        self.assertTrue(script.rundown)
        self.assertEqual(self.maker.threads, ["ask-side"])               # beside the ask thread: no Ask waits for it
        self.assertEqual(c.player.starts[-1], [0])                       # one short section
        spoken = [item.spoken for item in script.sections[0].items]
        self.assertEqual(spoken[0], "Four things today, sir.")
        self.assertIn("Northwind starts Tuesday", " ".join(spoken))
        self.assertIn("4 THINGS", stage.kicker())
        self.assertIn("ABOUT", stage.kicker())
        self.assertEqual(stage.rundown()[1], "Four things today, sir.")
        self.assertIn("Riley's essay draft", stage.rundown()[2])
        self.assertEqual(c._rundown_count(), 4)

    def test_read_everything_reads_the_whole_page_as_before(self) -> None:
        harness = self.make()
        harness.reading()
        self.ready()
        c = self.c
        full = c._build_script(True)
        self.assertEqual(c._script.sections[1:], full.sections)          # the whole page, unchanged, after it
        c.read_everything()
        self.assertEqual(c.player.starts[-1], list(range(1, len(c._script.sections))))   # its ignored sections too
        self.assertTrue(c._include_ignored)

    def test_rundown_off_reads_the_whole_page_and_makes_no_rundown(self) -> None:
        harness = self.make(rundown=False)
        harness.reading()
        c = self.c
        self.assertFalse(c._script.rundown)
        self.assertEqual(c.player.starts[-1], c._script.section_indices(False))
        self.assertEqual(self.maker.threads, [])
        self.assertEqual(c.window.reading.briefing_stage.rundown(), ("", "", ""))

    def test_a_failed_run_falls_back_to_jarvis_s_own_ranking_never_the_page(self) -> None:
        harness = self.make(fail=True)
        harness.reading()
        self.ready()
        c = self.c
        made = c.rundown.current(c._briefing)
        self.assertEqual((made.origin, made.reason), (ORIGIN_FALLBACK, "error"))
        self.assertTrue(c._script.rundown)
        self.assertEqual(c.player.starts, [[0]])

    def test_the_announcement_and_the_toast_say_the_count(self) -> None:
        self.assertEqual(persona.announcement("AM", "sir", count=4), "Sir, your morning briefing: four things.")
        self.assertEqual(persona.announcement("PM", "sir", after_greeting=True, count=1),
                         "Your evening briefing: one thing.")
        self.assertEqual(persona.announcement(None, "", count=0), "Your briefing: nothing urgent.")
        self.assertEqual(persona.announcement("AM", "sir"), "Sir, your AM briefing is ready to view.")
        self.assertEqual(states_view.toast_briefing_line("AM", "sir", count=4), "Your morning briefing: 4 things, sir.")
        self.assertEqual(states_view.toast_briefing_line("AM", "sir"), "Your AM briefing is ready, sir.")

    def test_an_announcement_waits_for_the_count(self) -> None:
        gate = threading.Event()
        harness = self.make(gate=gate)
        c = self.c
        spoken: list[str] = []
        c._say = lambda _kind, text, key="": spoken.append(text) or True
        with mock.patch.object(ui.AppController, "_new_key", lambda _self: "2026-10-04 AM"):
            harness.briefing()
            self.assertTrue(c._announce())
            self.assertEqual(spoken, [])                                 # held for the count
            gate.set()
            self.assertTrue(wait_for(lambda: spoken, 10))
        self.assertIn("four things", spoken[0])

    def test_a_question_never_waits_for_the_rundown_nor_is_talked_over_by_it(self) -> None:
        making, asking = threading.Event(), threading.Event()
        self.addCleanup(making.set)
        self.addCleanup(asking.set)
        harness = self.make(gate=making)
        c = self.c
        c.ask.start()
        harness.reading()                                                # "read my briefing": its rundown is being made
        self.assertTrue(wait_for(lambda: self.maker.threads, 10))
        planned = threading.Event()

        def plan(*_args: Any, **_kwargs: Any) -> AskOutcome:
            planned.set()
            asking.wait(10)
            return AskOutcome(True, "ok", "x", say="Hi.", runs=1)

        spoken: list[str] = []
        c._say = lambda _kind, text, key="": spoken.append(text) or True
        with mock.patch.object(c.ask.planner, "plan", plan), \
                mock.patch.object(ui.AppController, "_new_key", lambda _self: "2026-10-04 AM"):
            self.assertTrue(c._announce())                               # it waits for the rundown's count
            c.ask.submit("block two hours on Tuesday")
            self.assertTrue(wait_for(planned.is_set, 5))                 # answered while the rundown is still made
            self.assertFalse(making.is_set())
            making.set()
            self.ready()                                                 # the rundown lands while the question runs
            self.assertEqual((c.player.starts, [text for text in spoken if "four things" in text]), ([], []))
            c._utterance = "Hi."                                         # ... and while its answer is being said
            asking.set()
            self.assertTrue(wait_for(lambda: not c.ask.busy, 10))
            c._answer_timer.timeout.emit()
            self.assertEqual((c.player.starts, [text for text in spoken if "four things" in text]), ([], []))
            c._utterance = ""
            c._answer_timer.timeout.emit()
        self.assertEqual(c.player.starts, [[0]])                         # the briefing he asked for plays after it
        self.assertEqual(len([text for text in spoken if "four things" in text]), 1)

    # ---- part 3: the board's Briefing group --------------------------------------------------------------------

    def board_frames(self) -> dict[str, dict[str, Any]]:
        board = self.boards[0]
        return {frame["title"]: frame for frame in board.frames_sent().values()}

    def test_the_board_group_shows_items_questions_opportunities_days_and_newsletters(self) -> None:
        harness = self.make(board=True)
        harness.reading(autoplay=False)
        self.ready()
        settle(4)
        frames = self.board_frames()
        items = frames["Top 4 · act on them here"]
        self.assertEqual(items["kind"], "briefing")
        self.assertEqual(items["body"]["style"], "items")
        rows = items["body"]["rows"]
        self.assertEqual([row["title"] for row in rows], [item.title for item in ITEMS])
        self.assertEqual(rows[0]["acts"], ["open", "done", "not_important"])
        self.assertEqual(rows[0]["host"], "www.example.com")             # where its Open goes
        self.assertEqual(rows[1]["host"], "")
        self.assertEqual(len({row["token"] for row in rows}), len(rows))
        self.assertEqual(rows[0]["chip"], "CAREER")
        self.assertEqual(rows[0]["due"], "DUE TUE")
        self.assertEqual(rows[2]["acts"], ["plan_tomorrow", "done"])     # a packed day
        self.assertEqual(rows[2]["lines"], ["11:00 Coaching with Sam", "1 PM Seminar with Jordan"])
        questions = frames["One quick question"]
        self.assertEqual(questions["body"]["style"], "questions")
        self.assertEqual(questions["body"]["rows"][0]["acts"], ["yes", "already_done", "not_important"])
        opportunities = frames["2 opportunities worth a look"]
        self.assertEqual(opportunities["body"]["foot"], ["open_all"])
        self.assertEqual(opportunities["body"]["rows"][0]["title"], "Fabrikam · SWE intern")
        self.assertEqual(opportunities["body"]["rows"][1]["host"], "jobs.example.org")
        self.assertEqual(frames["Next 7 days"]["body"]["rows"][0], {"lead": "TUE", "text": "Essay final",
                                                                    "meta": "11 PM"})
        letters = frames["Newsletters in one line"]
        self.assertEqual(letters["kind"], "briefing")
        self.assertEqual(letters["body"]["rows"][0]["title"], "Tech Weekly")
        self.assertEqual(letters["body"]["rows"][0]["text"], "Small teams ship faster with plain tools.")
        self.assertEqual(letters["body"]["rows"][0]["acts"], [])
        groups = self.boards[0].groups_sent()
        self.assertIn("Briefing", [group["topic"] for group in groups.values()])

    def test_what_the_now_groups_next_up_lists_is_not_drawn_again_in_the_briefing_group(self) -> None:
        harness = self.make(board=True)
        harness.reading(autoplay=False)
        self.ready()
        settle(4)
        c = self.c
        self.assertIn("Top 4 · act on them here", self.board_frames())          # NEXT UP is not up: everything shows
        self.assertEqual(self.board_frames()["Next 7 days"]["body"]["rows"][0]["text"], "Essay final")
        c._next_up_keys = frozenset({"set up your northwind account", "pay the tailspin club dues", "essay final"})
        self.assertTrue(c.rundown.post_board(c._briefing))
        settle(4)
        frames = self.board_frames()
        self.assertNotIn("Top 4 · act on them here", frames)
        rows = frames["Top 2 · act on them here"]["body"]["rows"]
        self.assertEqual([row["title"] for row in rows], ["Review Riley's essay draft", "Monday is packed"])
        self.assertNotIn("Next 7 days", frames)                                 # its one row is in NEXT UP
        c._next_up_keys = None                                                  # NEXT UP closed or cleared: all back
        c.rundown.post_board(c._briefing)
        settle(4)
        self.assertIn("Top 4 · act on them here", self.board_frames())
        self.assertIn("Next 7 days", self.board_frames())

    def test_a_row_of_next_up_with_its_own_buttons_acts_like_the_briefing_groups_row(self) -> None:
        from briefing_reader.board import frames as board_frames

        harness = self.make(board=True)
        harness.reading(autoplay=False)
        self.ready()
        settle(4)
        c = self.c
        made = c.rundown.current(c._briefing)
        items = c.rundown.next_up_items(made)
        self.assertEqual([item.title for item in items], ["Set up your Northwind account", "Review Riley's essay draft",
                                                         "Pay the Tailspin club dues"])      # the packed day stays in the briefing
        self.assertEqual(items[0].link, "https://www.example.com/northwind")
        self.assertEqual(items[0].acts, ("open", "done", "not_important"))
        self.assertEqual(items[0].token, rundown_ui.row_token("item", "northwind account setup"))
        today = c._now().replace(tzinfo=None).date()
        self.assertEqual((items[0].due.weekday(), items[0].career, items[0].overdue), (1, True, False))   # "Tue", a career item
        self.assertEqual((items[1].due, items[1].career, items[1].exam), (today, False, False))          # "Today"
        self.assertEqual(items[2].due.weekday(), 4)                                                    # "Fri"
        built = board_frames.from_todos([], [], frame_id="now-todos", now=datetime(2026, 10, 5, 9, 0), briefing=items,
                                        next_up=True)
        c.rundown.note_next_up("now-todos", items, built)
        rows = built.frame["body"]["rows"]
        row = next(index for index, row in enumerate(rows) if row["text"] == "Review Riley's essay draft")
        before = c.rundown.counts.get("act:done", 0)
        c.rundown.on_request("now-todos", row, "done", "00000000")                  # a stale token does nothing
        self.assertEqual(len(c.rundown.prefs.entries()), 0)
        c.rundown.on_request("now-todos", row, "done", rows[row]["act_token"])
        self.assertEqual(c.rundown.counts["act:done"], before + 2)
        self.assertEqual(c.rundown.prefs.entries()[0].verdict, VERDICT_DONE)
        self.assertNotIn("riley essay draft", [item.key for item in c.rundown.current(c._briefing).items])

    def test_done_and_a_question_s_answer_take_it_off_at_once_with_no_new_run(self) -> None:
        harness = self.make(board=True)
        harness.reading(autoplay=False)
        self.ready()
        settle(4)
        c, board = self.c, self.boards[0]
        items = self.board_frames()["Top 4 · act on them here"]
        self.assertTrue(self.press(items, 1, "done"))
        settle(4)
        made = c.rundown.current(c._briefing)
        self.assertNotIn("riley essay draft", [item.key for item in made.items])
        self.assertEqual(c.rundown.prefs.entries()[0].verdict, VERDICT_DONE)
        rows = self.board_frames()["Top 3 · act on them here"]["body"]["rows"]
        self.assertNotIn("Review Riley's essay draft", [row["title"] for row in rows])
        self.assertNotIn("Riley", " ".join(item.spoken for item in c._script.sections[0].items))   # the next Play
        self.assertEqual(c._script.sections[0].items[0].spoken, "Three things today, sir.")
        question = self.board_frames()["One quick question"]
        self.assertTrue(self.press(question, 0, "yes"))
        settle(4)
        self.assertNotIn("One quick question", self.board_frames())    # the frame left
        self.assertEqual(c.rundown.prefs.entries()[0].verdict, VERDICT_IMPORTANT)
        self.assertEqual(len(self.maker.threads), 1)                     # no new run

    def test_buttons_open_only_checked_links_and_refused_requests_do_nothing(self) -> None:
        harness = self.make(board=True)
        harness.reading(autoplay=False)
        self.ready()
        settle(4)
        board = self.boards[0]
        frames = self.board_frames()
        items, opportunities = frames["Top 4 · act on them here"], frames["2 opportunities worth a look"]
        with mock.patch.object(rundown_ui.QDesktopServices, "openUrl") as opened:
            self.assertTrue(self.press(items, 0, "open"))
            self.assertTrue(self.press(opportunities, 0, "open_all"))
            self.assertFalse(self.c.rundown.open_link("http://www.example.com/plain"))
            self.assertFalse(self.c.rundown.open_link("https://127.0.0.1/local"))
        self.assertEqual([call.args[0].toString() for call in opened.call_args_list],
                         ["https://www.example.com/northwind", "https://jobs.example.com/fabrikam",
                          "https://jobs.example.org/litware"])
        self.assertFalse(self.press(items, 0, "send_now"))
        self.assertFalse(self.press(items, 8, "done", token="0a1b2c3d"))
        self.assertFalse(self.press({**items, "id": "f999"}, 0, "done"))
        self.assertFalse(self.press(items, 0, "done", text="x"))
        self.assertFalse(board.request("briefing", id=items["id"], row=0, act="done"))     # no token: refused
        self.assertTrue(self.press(items, 0, "done", token="0a1b2c3d"))   # passes the check, not the row's: nothing
        self.assertEqual(self.c.rundown.prefs.entries(), ())

    def test_a_double_press_never_answers_the_next_row(self) -> None:
        harness = self.make(board=True)
        harness.reading(autoplay=False)
        self.ready()
        settle(4)
        c = self.c
        items = self.board_frames()["Top 4 · act on them here"]
        self.assertTrue(self.press(items, 1, "done"))                    # Riley's essay: Done
        self.assertTrue(self.press(items, 1, "not_important"))           # the same press again, the old frame's token
        settle(4)
        self.assertEqual([entry.key for entry in c.rundown.prefs.entries()], ["riley essay draft"])
        made = c.rundown.current(c._briefing)
        self.assertIn("day:2026-10-05", [item.key for item in made.items])   # row 1 now: untouched
        self.assertEqual(c.rundown.counts.get("stale"), 1)

    def test_send_opens_the_card_and_never_sends(self) -> None:
        harness = self.make()
        harness.reading(autoplay=False)
        self.ready()
        c = self.c
        action = c._pending_page_actions()[0]
        item = RundownItem(key="club meeting", title="Club meeting", kind="extracurricular", action_ref=action.id)
        with mock.patch.object(c.window.reading, "open_card") as opened:
            c.rundown._item_act(item, rundown_ui.ACT_REVIEW)               # noqa: SLF001
            c.rundown._item_act(item, rundown_ui.ACT_SEND)                 # noqa: SLF001
        self.assertEqual([call.args for call in opened.call_args_list], [(action.id,), (action.id,)])
        self.assertFalse(c._store.is_decided(action.id))                 # nothing decided, nothing sent
        self.assertFalse(c._jobs)                                        # no approval job started

    # ---- part 4: Settings > Briefing times ---------------------------------------------------------------------

    def test_settings_lists_the_answers_with_forget_and_clear_all(self) -> None:
        harness = self.make()
        harness.reading(autoplay=False)
        self.ready()
        c = self.c
        panel = c.rundown.panel
        self.assertIsNotNone(panel)
        self.assertTrue(panel.empty.isVisibleTo(panel))
        c.rundown._answer("riley essay draft", "Review Riley's essay draft", VERDICT_DONE)   # noqa: SLF001
        self.assertEqual(len(c.rundown.current(c._briefing).items), 3)
        self.assertEqual(panel.row_texts()[0][0], "Review Riley's essay draft")
        self.assertTrue(panel.row_texts()[0][1].startswith("Done"))
        self.assertEqual(len(self.maker.threads), 1)
        panel.rows[0][3].click()                                         # Forget: the page is made again
        self.assertEqual(c.rundown.prefs.entries(), ())
        self.assertTrue(wait_for(lambda: len(self.maker.threads) == 2, 10))   # one new run (its kept one dropped)
        self.assertTrue(wait_for(lambda: c.rundown.current(c._briefing).origin == ORIGIN_CLAUDE, 10))
        self.assertEqual(len(c.rundown.current(c._briefing).items), 4)
        c.rundown._answer("riley essay draft", "Review Riley's essay draft", VERDICT_DONE)   # noqa: SLF001
        c.rundown._answer("tailspin club dues", "Pay the Tailspin club dues", VERDICT_DONE)  # noqa: SLF001
        self.assertEqual(len(panel.rows), 2)
        panel.clear_button.click()
        self.assertTrue(wait_for(lambda: len(self.maker.threads) == 3, 10))
        self.assertTrue(wait_for(lambda: c.rundown.current(c._briefing).origin == ORIGIN_CLAUDE, 10))
        self.assertEqual(c.rundown.prefs.entries(), ())
        self.assertEqual(panel.rows, [])
        self.assertEqual(len(c.rundown.current(c._briefing).items), 4)
        settle(6)
        self.assertEqual(len(self.maker.threads), 3)                    # a run that lands never starts another

    def test_a_forget_while_the_run_is_out_runs_once_more_after_it(self) -> None:
        gate = threading.Event()
        harness = self.make(gate=gate)
        self.c.ask.start()
        harness.reading(autoplay=False)
        c = self.c
        c.rundown.prefs.answer("riley essay draft", "Review Riley's essay draft", VERDICT_DONE)
        c.rundown.clock = lambda: 1e9                                   # long past the grace
        c.toggle_play()                                                  # Jarvis's own ranking meanwhile
        self.assertIsNotNone(c._script)
        c.rundown._forget("riley essay draft")                           # noqa: SLF001 - the run is still out
        gate.set()
        self.assertTrue(wait_for(lambda: len(self.maker.threads) == 2, 10))
        settle(6)
        self.assertEqual(len(self.maker.threads), 2)

    # ---- the reading screen never waits for ever -------------------------------------------------------------------

    def test_a_request_that_can_t_be_made_still_plays(self) -> None:
        harness = self.make()
        c = self.c
        with mock.patch.object(rundown_ui.RundownController, "_request", side_effect=ValueError("broken")), \
                self.assertLogs("briefing_reader.rundown_ui", logging.WARNING) as logs:
            harness.reading()
        self.assertIsNotNone(c._script)                                  # never stuck on the wait screen
        self.assertTrue(c._script.rundown)
        made = c.rundown.current(c._briefing)
        self.assertEqual(made.reason, "no_request")
        self.assertEqual(c.player.starts, [[0]])
        self.assertEqual(self.maker.threads, [])
        self.assertIn("(ValueError)", " ".join(logs.output))
        self.assertNotIn("broken", " ".join(logs.output))

    def test_a_kept_rundown_is_in_at_once_on_the_gui_thread(self) -> None:
        gate = threading.Event()
        harness = self.make(gate=gate)
        c = self.c
        c.ask.start()
        c.rundown.enabled = False                                        # the page in, with no rundown started
        harness.briefing()
        request = c.rundown._request(c._briefing)                        # noqa: SLF001
        c.rundown.enabled = True
        c.rundown.cache.put(replace(RUNDOWN, page_stamp=request.page_stamp, cache_key=request.cache_key))
        harness.reading()
        self.assertIsNotNone(c._script)                                  # no wait behind the ask thread
        self.assertEqual(self.maker.threads, [])
        self.assertEqual(c.rundown.current(c._briefing).origin, ORIGIN_CLAUDE)
        gate.set()

    def test_play_past_the_grace_plays_jarvis_s_ranking_and_claude_s_comes_next(self) -> None:
        gate = threading.Event()
        harness = self.make(gate=gate)
        c = self.c
        c.ask.start()
        harness.reading()
        self.assertIsNone(c._script)
        c.toggle_play()                                                  # within the grace: it waits
        self.assertIsNone(c._script)
        self.assertFalse(c.window.reading.play_button.isEnabled())
        c.rundown.clock = lambda: 1e9                                   # long past the grace
        c._on_rundown_grace()                                            # noqa: SLF001 - as its timer fires
        self.assertTrue(c.window.reading.play_button.isEnabled())
        c.toggle_play()
        self.assertIsNotNone(c._script)
        made = c.rundown.current(c._briefing)
        self.assertEqual((made.origin, made.reason), (ORIGIN_FALLBACK, "waiting"))
        self.assertEqual(c.player.starts, [[0]])
        gate.set()
        self.assertTrue(wait_for(lambda: c.rundown.current(c._briefing).origin == ORIGIN_CLAUDE, 10))
        settle(2)
        self.assertTrue(c._rundown_rescript_due)                         # it plays now: Claude's for the next Play
        c.player._set("finished")                                        # noqa: SLF001
        settle(2)
        c.toggle_play()
        self.assertIn("Northwind starts Tuesday", " ".join(item.spoken for item in c._script.sections[0].items))

    def test_claude_s_rundown_takes_the_place_of_one_not_yet_played(self) -> None:
        gate = threading.Event()
        harness = self.make(gate=gate)
        c = self.c
        c.ask.start()
        harness.reading(autoplay=False)
        c._on_rundown_announce_timeout()                                 # noqa: SLF001 - the wait ran out
        self.assertIsNotNone(c._script)
        self.assertEqual(c.rundown.current(c._briefing).origin, ORIGIN_FALLBACK)
        gate.set()
        self.assertTrue(wait_for(lambda: c.rundown.current(c._briefing).origin == ORIGIN_CLAUDE, 10))
        settle(2)
        self.assertIn("Northwind starts Tuesday", " ".join(item.spoken for item in c._script.sections[0].items))
        self.assertEqual(c.player.starts, [])

    def offline_page(self) -> Any:
        """A page whose rundown was made with Claude unreachable; from now on Claude makes it."""
        harness = self.make()
        c, claude = self.c, self.maker
        c.ask.start()
        c.rundown.maker = lambda request, _cancel: fallback_rundown(request, reason=OFFLINE_REASON)
        harness.reading(autoplay=False)
        self.ready()
        self.assertEqual(c.rundown.current(c._briefing).reason, OFFLINE_REASON)
        c.rundown.maker = claude
        return c

    def by_claude(self) -> bool:
        return wait_for(lambda: self.c.rundown.current(self.c._briefing).origin == ORIGIN_CLAUDE, 10)

    def test_an_offline_rundown_is_made_again_once_claude_answers(self) -> None:
        c = self.offline_page()
        here = LocalReport(model="m", reason="offline")
        c._on_ask_outcome(AskOutcome(False, "offline", "x", runs=1))
        c._on_ask_outcome(AskOutcome(True, "ok", "x", say="Hi.", runs=1, local=here))      # answered on this PC
        c._on_ask_outcome(AskOutcome(True, "ok", "x", say="Hi."))                          # Jarvis's own words, no run
        c._on_ask_outcome(AskOutcome(True, "ok", "x", question="Which one?", runs=1))      # its reply comes next
        settle(2)
        self.assertEqual((c.rundown._running, self.maker.threads), ("", []))
        with mock.patch.object(type(c.ask), "busy", True):                                 # another request already runs
            c._on_ask_outcome(AskOutcome(True, "ok", "x", say="Hi.", runs=1))
            settle(2)
        self.assertEqual((c.rundown._running, self.maker.threads), ("", []))
        c._on_ask_outcome(AskOutcome(True, "ok", "x", say="Hi.", runs=1))
        self.assertEqual(c.rundown._running, "")                                           # what the answer starts goes first
        self.assertTrue(self.by_claude())
        c._on_ask_outcome(AskOutcome(True, "ok", "x", say="Hi.", runs=1))                  # once is enough
        settle(2)
        self.assertEqual((c.rundown._running, len(self.maker.threads)), ("", 1))

    def test_a_calendar_read_is_only_a_hint_that_claude_is_back(self) -> None:
        c = self.offline_page()
        now = [c.rundown.clock()]
        c.rundown.clock = lambda: now[0]
        self.assertFalse(c.rundown.remake_offline(sure=False))                              # too soon after it failed
        still = lambda request, _cancel: fallback_rundown(request, reason=OFFLINE_REASON)   # noqa: E731
        c.rundown.maker = still
        for tried in (True, True, False):                                                   # twice at most for a page
            now[0] += rundown_ui.OFFLINE_GAP_S + 1
            self.assertEqual(c.rundown.remake_offline(sure=False), tried)
            self.assertTrue(wait_for(lambda: not c.rundown._running, 10))
            self.assertFalse(c.rundown.remake_offline(sure=False))
        for tried in (True, True, False):                                                   # Claude's own answer: twice more
            self.assertEqual(c.rundown.remake_offline(sure=True), tried)
            self.assertTrue(wait_for(lambda: not c.rundown._running, 10))

    def test_the_app_tells_it_only_about_a_calendar_that_was_read(self) -> None:
        self.make().reading()
        c, day = self.c, datetime(2026, 10, 5).astimezone()
        with mock.patch.object(c.rundown, "remake_offline") as told:
            for number, problem in ((901, "error"), (902, "")):
                c._agenda_job = ui._AgendaJob(number, day, day, ())
                c._on_agenda_result(number, [], problem, "")
        told.assert_called_once_with(sure=False)

    def test_the_run_goes_through_the_planner_which_stops_it_early(self) -> None:
        self.make()
        self.c.rundown.maker = None
        self.c.ask.planner = SimpleNamespace(engine=object(), usage=None, run_text=object())
        with mock.patch.object(rundown_ui, "run_rundown") as run:
            self.c.rundown._job(1, "k", page_fixture.request(), claude=True)()
        self.assertIs(run.call_args.kwargs["run_text"], self.c.ask.planner.run_text)

    def test_logs_carry_no_item_text(self) -> None:
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            harness = self.make(board=True)
            harness.reading(autoplay=False)
            self.ready()
            settle(4)
            items = self.board_frames()["Top 4 · act on them here"]
            self.press(items, 3, "not_important")
            settle(2)
        mine = [record.getMessage() for record in logs.records
                if record.name.rsplit(".", 1)[-1] in ("rundown_ui", "rundown", "briefing_prefs", "desk_ui")]
        self.assertTrue(any("Rundown: ready" in line for line in mine))
        for line in mine:
            for title in TITLES:
                self.assertNotIn(title, line)


# --------------------------------------------------------------------------
# run_rundown: the guard, the usage log, the cache (no Qt app needed)
# --------------------------------------------------------------------------

class Engine:
    """A fake engine: ready (or not); its run fails (make_rundown then falls back) - it never starts anything."""

    def __init__(self, *, ok: bool = True, runner: Any = None) -> None:
        self.runner = runner if runner is not None else object()
        self.ok = ok
        self.checked = 0
        self.runs = 0

    def readiness(self) -> Any:
        self.checked += 1
        return SimpleNamespace(ok=self.ok)

    def run_text(self, *_args: Any, **_kwargs: Any) -> Any:
        self.runs += 1
        raise RuntimeError("the fake run failed")


class RunRundownTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.request = page_fixture.request()

    def usage(self, **caps: Any) -> UsageLog:
        return UsageLog(self.root / "ask_usage.json", **caps)

    def test_the_real_runner_never_runs_under_the_guard(self) -> None:
        engine = Engine(runner=cli.SubprocessRunner())
        usage = self.usage()
        made = rundown_ui.run_rundown(self.request, engine=engine, usage=usage)
        self.assertEqual((made.origin, made.reason), (ORIGIN_FALLBACK, "test_guard"))
        self.assertEqual((engine.checked, engine.runs), (0, 0))
        self.assertEqual(usage.counts(), (0, 0))

    def test_a_run_counts_once_in_ask_s_usage_log(self) -> None:
        engine = Engine()
        usage = self.usage()
        made = rundown_ui.run_rundown(self.request, engine=engine, usage=usage)
        self.assertEqual(made.origin, ORIGIN_FALLBACK)
        self.assertEqual(engine.runs, 1)
        self.assertEqual(usage.counts(), (1, 1))

    def test_a_kept_rundown_costs_no_run(self) -> None:
        engine = Engine()
        usage = self.usage()
        cache = RundownCache(self.root / "rundown_cache.json")
        cache.put(replace(RUNDOWN, page_stamp=self.request.page_stamp, cache_key=self.request.cache_key))
        made = rundown_ui.run_rundown(self.request, engine=engine, usage=usage, cache=cache)
        self.assertEqual(made.origin, ORIGIN_CLAUDE)
        self.assertEqual((engine.checked, engine.runs), (0, 0))
        self.assertEqual(usage.counts(), (0, 0))

    def test_not_ready_ask_off_or_the_limit_give_jarvis_s_ranking_with_no_run(self) -> None:
        engine = Engine(ok=False)
        made = rundown_ui.run_rundown(self.request, engine=engine, usage=self.usage())
        self.assertEqual((made.reason, engine.runs), ("not_ready", 0))
        engine = Engine()
        made = rundown_ui.run_rundown(self.request, engine=engine, ask_enabled=False)
        self.assertEqual((made.origin, engine.checked, engine.runs), (ORIGIN_FALLBACK, 0, 0))
        usage = self.usage()
        usage.hold(datetime.now().astimezone() + timedelta(hours=2))      # Ask is paused (extra usage)
        made = rundown_ui.run_rundown(self.request, engine=engine, usage=usage)
        self.assertEqual((made.reason, engine.runs), ("limit", 0))
        self.assertEqual(usage.counts(), (0, 0))                          # nothing counted

    def test_heavy_ask_use_never_turns_the_briefing_into_jarvis_s_ranking(self) -> None:
        # Bug hunt E-B7: 20 typed Asks in the hour (or 60 in the day) gave the next briefing the fallback.
        engine = Engine()
        usage = self.usage(max_per_hour=20, max_per_day=60)
        for _ in range(20):
            usage.start()                                                  # the owner's typed Asks
        self.assertFalse(usage.check().allowed)                            # Ask itself is at its cap
        made = rundown_ui.run_rundown(self.request, engine=engine, usage=usage)
        self.assertEqual(engine.runs, 1)                                   # the briefing still ran
        self.assertNotEqual(made.reason, "limit")
        self.assertEqual(usage.counts(), (21, 21))                         # and it counts like any run

    def test_the_briefing_has_its_own_daily_cap(self) -> None:
        engine = Engine()
        usage = self.usage(max_rundown_per_day=2)
        for _ in range(2):
            rundown_ui.run_rundown(self.request, engine=engine, usage=usage)
        made = rundown_ui.run_rundown(self.request, engine=engine, usage=usage)
        self.assertEqual((made.reason, engine.runs), ("limit", 2))
        self.assertTrue(usage.check().allowed)                             # Ask's own caps are untouched

    def test_cancelled_already_checks_and_counts_nothing(self) -> None:
        engine = Engine()
        usage = self.usage()
        cancel = threading.Event()
        cancel.set()
        made = rundown_ui.run_rundown(self.request, engine=engine, usage=usage, cancel=cancel)
        self.assertEqual((made.origin, made.reason), (ORIGIN_FALLBACK, "cancelled"))
        self.assertEqual((engine.checked, engine.runs), (0, 0))
        self.assertEqual(usage.counts(), (0, 0))

    def test_a_row_shows_its_link_s_host_and_the_idn_warning(self) -> None:
        self.assertEqual(rundown_ui.link_note("https://jobs.example.com/x"), "jobs.example.com")
        note = rundown_ui.link_note("https://xn--exmple-cua.com/login")
        self.assertTrue(note.startswith("xn--exmple-cua.com - "))
        self.assertIn("International domain name", note)
        self.assertEqual(rundown_ui.link_note(None), "")

    def test_the_script_s_words(self) -> None:
        self.assertEqual(rundown_ui.heading(1, "boss"), "One thing today, boss.")
        self.assertEqual(rundown_ui.heading(0, ""), "Nothing urgent today.")
        self.assertEqual(rundown_ui.kicker_text("AM", 4, 45), "Morning briefing · 4 things · about 45 s")
        self.assertEqual(rundown_ui.say_seconds("word " * 110), 45)
        self.assertEqual(rundown_ui.spoken_say("Here's your morning rundown. First, Sam."), ["First, Sam."])


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    unittest.main()
