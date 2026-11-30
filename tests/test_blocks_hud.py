"""The briefing blocks over the desktop (PLAN-blocks part B: ask.routes' briefing route, blocks_hud.HudColumn, blocks_ui's
column, ui's "pull up my briefing"). Offscreen; the pages are BlocksViews with no web engine (their runner keeps every message
they would have run); a fake rundown maker, a fake player, a fake HUD native seam and a fake window-style seam - no model, no
sound, no network, nothing real reached. Every name is made up. The page's own folding is proved with the real engine
(tests/blocks_probe.py "hud", run by tests/test_blocks_page.py)."""

from __future__ import annotations

import json
import unittest
from typing import Any
from unittest import mock

from PySide6.QtCore import QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from briefing_reader import blocks, blocks_hud, desktop_ui, holo, hud_overlay, ui
from briefing_reader.ask.routes import ROUTE_BRIEFING, ROUTE_DESKTOP, ROUTE_NONE, ROUTE_PREP, RouteFlags, route
from briefing_reader.board.blocks_view import BlocksView
from briefing_reader.desktop.routes import desktop_request
from briefing_reader.models import ITEM_INTRO, ITEM_TEXT
from tests.test_rundown_app import RUNDOWN_ON, Maker
from tests.ui_fakes import AppHarness, fonts, settle, wait_for

DESKTOP_ON = "\n[desktop]\nenabled = true\n"
ALL_ON = RouteFlags(memory=True, plan=True, prep=True, followups=True, desktop=True, standing=True, briefing=True)
_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_blocks_hud", "-platform", "offscreen"])
    fonts()


class FakeNative:
    """The HUD's HudNative seam, recorded."""

    def __init__(self) -> None:
        self.excluded: list[int] = []
        self.stacks: list[list[int]] = []

    def exclude_from_capture(self, hwnd: int) -> bool:
        self.excluded.append(int(hwnd))
        return True

    def stack(self, hwnds: Any) -> None:
        self.stacks.append([int(h) for h in hwnds])

    def foreground(self) -> int:
        return 0

    def activate(self, hwnd: int) -> bool:
        return True

    def restore_foreground(self, hwnd: int) -> bool:
        return True


class FakeChrome:
    """window_chrome.NativeChrome's keep_solid, recorded: the window styles Windows would have been asked about."""

    def __init__(self, changes: bool = False) -> None:
        self.calls: list[int] = []
        self.changes = changes

    def keep_solid(self, hwnd: int, *, fading: bool = False) -> bool:
        self.calls.append(int(hwnd))
        changed, self.changes = self.changes, False
        return changed


# ---- the route --------------------------------------------------------------------------------------------------------

class BriefingRoute(unittest.TestCase):
    FLAGS = RouteFlags(briefing=True)

    def test_a_request_to_show_or_read_the_briefing_is_the_briefing_route(self) -> None:
        for text in ("pull up my briefing", "Pull up my briefing.", "pull up the briefing", "pull up today's briefing",
                     "open my briefing", "open the briefing", "show my briefing", "show me my briefing",
                     "show me the briefing please", "read me my briefing", "read my briefing", "read me the briefing",
                     "read out my briefing", "read my briefing to me", "play my briefing", "start my briefing",
                     "give me my briefing", "brief me", "Brief me!", "brief me please", "jarvis, pull up my briefing",
                     "please read me my morning briefing", "pull up my daily briefing now", "show today's briefing"):
            with self.subTest(text=text):
                self.assertEqual(route(text, self.FLAGS).kind, ROUTE_BRIEFING)
                self.assertEqual(route(text, ALL_ON).kind, ROUTE_BRIEFING)        # not a desktop request, whatever is on

    def test_it_never_steals_another_request(self) -> None:
        for text in ("open Spotify", "open the briefing folder", "open my briefing notes", "show my downloads",
                     "show me my calendar", "read me my emails", "pull up my calendar", "play some music", "play",
                     "start a timer for 10 minutes", "what's in my briefing?", "summarise the briefing",
                     "brief me on the news", "brief me on my next meeting", "brief me on my 2 PM meeting",
                     "briefing", "the briefing is late", "tell me about my briefing", "open the briefing page again",
                     "find my briefing.docx", "read the briefing aloud to Ana", "open briefings"):
            with self.subTest(text=text):
                self.assertNotEqual(route(text, ALL_ON).kind, ROUTE_BRIEFING)
        self.assertEqual(route("open Spotify", ALL_ON).kind, ROUTE_DESKTOP)
        self.assertEqual(route("show my downloads", ALL_ON).kind, ROUTE_DESKTOP)
        self.assertEqual(route("brief me on my next meeting", ALL_ON).kind, ROUTE_PREP)
        self.assertFalse(desktop_request("open the briefing folder"))           # as before: Jarvis's own words, not a PC job
        self.assertFalse(desktop_request("pull up my briefing"))
        self.assertTrue(desktop_request("open Spotify"))

    def test_the_route_is_off_unless_the_app_turns_it_on(self) -> None:
        self.assertEqual(route("pull up my briefing", RouteFlags()).kind, ROUTE_NONE)
        self.assertEqual(route("pull up my briefing", RouteFlags(desktop=True)).kind, ROUTE_NONE)

    def test_web_first_still_wins_and_a_route_repr_holds_no_words(self) -> None:
        self.assertEqual(repr(route("pull up my briefing", self.FLAGS)), "Route(briefing)")


# ---- what the page is told and may ask ----------------------------------------------------------------------------------

class PageMessages(unittest.TestCase):
    def test_the_layout_message_and_the_close_request(self) -> None:
        self.assertEqual(blocks.msg_layout("hud"), {"type": "layout", "mode": "hud"})
        self.assertEqual(blocks.msg_layout("tab"), {"type": "layout", "mode": "tab"})
        self.assertEqual(blocks.msg_layout("sideways"), {"type": "layout", "mode": "tab"})
        self.assertEqual(blocks.encode(blocks.msg_layout("hud")), '{"type":"layout","mode":"hud"}')
        self.assertEqual(blocks.check_request("close", "{}", {}).kind, "close")
        for kind, payload in (("close", "[]"), ("close", "x" * 500), ("closes", "{}"), ("close", None)):
            with self.subTest(kind=kind), self.assertRaises(blocks.Refused):
                blocks.check_request(kind, payload, {})

    def test_the_size_request_is_a_content_height_and_nothing_else(self) -> None:
        self.assertEqual(blocks.check_request("size", '{"h":330}', {}), blocks.Request("size", height=330))
        self.assertEqual(blocks.check_request("size", '{"h":0}', {}).height, 0)
        for payload in ('{"h":-1}', '{"h":20001}', '{"h":"330"}', '{"h":12.5}', '{"h":true}', "{}", "[]", "x" * 500):
            with self.subTest(payload=payload[:20]), self.assertRaises(blocks.Refused):
                blocks.check_request("size", payload, {})

    def test_the_view_reports_the_pages_size(self) -> None:
        view = BlocksView(None, runner=lambda _js: None)
        self.addCleanup(view.shutdown)
        heights: list[int] = []
        view.sizeRequested.connect(heights.append)
        view._on_request(blocks.Request("size", height=412))                     # noqa: SLF001 - what the bridge delivers
        self.assertEqual(heights, [412])

    def test_the_view_keeps_the_layout_for_a_page_that_starts_later_and_reports_close(self) -> None:
        sent: list[str] = []
        view = BlocksView(None, runner=sent.append)
        self.addCleanup(view.shutdown)
        closed: list[bool] = []
        view.closeRequested.connect(lambda: closed.append(True))
        self.assertEqual(view.layout_mode(), "tab")
        view.set_layout("hud")
        self.assertEqual(view.layout_mode(), "hud")
        self.assertEqual(json.loads(sent[-1]), {"type": "layout", "mode": "hud"})
        view._on_request(blocks.Request("close"))                                # noqa: SLF001 - what the bridge delivers
        self.assertEqual(closed, [True])
        view.set_layout("nonsense")
        self.assertEqual(view.layout_mode(), "tab")


# ---- the window ------------------------------------------------------------------------------------------------------

class ColumnWindow(unittest.TestCase):
    def test_the_rect_is_the_right_edge_of_the_work_area_clear_of_the_hud_bar(self) -> None:
        wide = QRect(0, 0, 1920, 1040)
        self.assertEqual(blocks_hud.rect_for(wide), QRect(1356, 16, 540, 1008))
        self.assertEqual(blocks_hud.rect_for(wide, QRect(580, 16, 760, 100)), QRect(1356, 16, 540, 1008))   # clear of the bar
        narrow = QRect(0, 0, 1280, 680)                                         # the bar's reach meets the column
        self.assertEqual(blocks_hud.rect_for(narrow, QRect(260, 16, 760, 100)), QRect(716, 128, 540, 536))
        second = QRect(1920, 0, 1920, 1040)                                     # a second screen to the right
        self.assertEqual(blocks_hud.rect_for(second).left(), 1920 + 1356)
        small = QRect(0, 0, 400, 600)
        self.assertEqual((blocks_hud.rect_for(small).width(), blocks_hud.rect_for(small).left()), (360, 16))

    def test_the_window_is_as_tall_as_the_pages_content_within_its_place_and_the_top_stays_put(self) -> None:
        column = blocks_hud.HudColumn(native=FakeNative(), chrome=FakeChrome())
        self.addCleanup(column.deleteLater)
        column.place_in(QRect(0, 0, 1920, 1040))
        self.assertEqual(column.geometry(), QRect(1356, 16, 540, blocks_hud.MIN_FIT))      # nothing said yet: the header
        column.fit(330)
        self.assertEqual(column.geometry(), QRect(1356, 16, 540, 330))
        column.fit(863)                                                                    # a block opens
        self.assertEqual(column.geometry(), QRect(1356, 16, 540, 863))
        column.fit(50)                                                                     # less than the header: the header
        self.assertEqual(column.geometry(), QRect(1356, 16, 540, blocks_hud.MIN_FIT))
        column.fit(5000)                                                                   # more than the screen: all of it
        self.assertEqual(column.geometry(), QRect(1356, 16, 540, 1008))
        column.fit(400)
        column.place_in(QRect(0, 0, 1920, 1040))                                           # the HUD moved: the fit stays
        self.assertEqual(column.geometry(), QRect(1356, 16, 540, 400))
        column.place_in(QRect(0, 0, 1280, 680))                                            # a smaller screen: its room caps it
        column.fit(900)
        self.assertEqual(column.geometry(), QRect(716, 16, 540, 648))
        column.reset_fit()                                                                 # a fresh page
        self.assertEqual(column.height(), blocks_hud.MIN_FIT)

    def test_the_window_is_solid_always_on_top_frameless_and_never_layered(self) -> None:
        native = FakeNative()
        chrome = FakeChrome(changes=True)
        column = blocks_hud.HudColumn(native=native, hide_from_capture=True, chrome=chrome)
        self.addCleanup(column.deleteLater)
        flags = column.windowFlags()
        self.assertTrue(flags & Qt.WindowType.FramelessWindowHint)
        self.assertTrue(flags & Qt.WindowType.WindowStaysOnTopHint)
        self.assertTrue(flags & Qt.WindowType.Tool)
        self.assertFalse(column.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))     # no per-pixel alpha
        self.assertTrue(column.is_solid())
        with self.assertLogs("briefing_reader.blocks_hud", "INFO") as logged:
            column.place_on(None)
            column.show_column()
            column.keep_solid()
        self.assertEqual(len(chrome.calls), 2)                                  # looked at the style when it showed (and since)
        self.assertEqual(sum("drawn solid" in line for line in logged.output), 1)   # logged once
        self.assertEqual(len(native.excluded), 1)                               # left out of capture, as the HUD's windows are
        self.assertTrue(column.isVisible())
        column.put_away()
        self.assertFalse(column.isVisible())
        self.assertFalse(column._solid_timer.isActive())                        # noqa: SLF001

    def test_esc_in_the_window_asks_to_close(self) -> None:
        column = blocks_hud.HudColumn(native=FakeNative(), chrome=FakeChrome())
        self.addCleanup(column.deleteLater)
        asked: list[bool] = []
        column.closeRequested.connect(lambda: asked.append(True))
        column.place_on(None)
        column.show_column()
        column.activateWindow()
        QTest.keyClick(column, Qt.Key.Key_Escape)
        self.assertEqual(asked, [True])
        column.put_away()


# ---- the app ---------------------------------------------------------------------------------------------------------

class PullUpMyBriefing(unittest.TestCase):
    MOTION = holo.MOTION_OFF

    def make(self, *, rundown: bool = True, desktop: bool = True) -> AppHarness:
        self.native = FakeNative()
        self.chromes: list[FakeChrome] = []
        extra = (RUNDOWN_ON if rundown else "") + (DESKTOP_ON if desktop else "")
        harness = AppHarness(self, config_extra=extra,
                             desktop_factory=lambda config: hud_overlay.create(config, native=self.native))
        self.harness, self.c = harness, harness.c
        if rundown:
            self.c.rundown.maker = Maker(self.c)
        self.sent: list[tuple[int, str]] = []
        self.views: list[BlocksView] = []

        def make_view(parent: Any) -> BlocksView:
            index = len(self.views)
            view = BlocksView(parent, runner=lambda text, i=index: self.sent.append((i, text)))
            self.views.append(view)
            return view

        def make_column(native: Any, hide: bool) -> blocks_hud.HudColumn:
            chrome = FakeChrome()
            self.chromes.append(chrome)
            return blocks_hud.HudColumn(native=native, hide_from_capture=hide, chrome=chrome)

        self.c.blocks._factory = make_view                                     # noqa: SLF001 - stand-in pages
        self.c.blocks._column_factory = make_column                            # noqa: SLF001
        harness.reading(autoplay=False)
        holo.set_motion_level(self.MOTION)
        self.addCleanup(holo.set_motion_level, holo.MOTION_LIVELY)
        if rundown:
            self.assertTrue(wait_for(lambda: self.c._script is not None, 10))
        self.window = self.c.window
        return harness

    def go_hud(self) -> None:
        self.assertTrue(self.c.desktop.enter_hud())
        settle()
        self.assertTrue(self.c.desktop.is_hud())
        self.assertFalse(self.window.isVisible())

    def say(self, text: str) -> None:
        self.c.ask.submit(text)
        settle()

    def messages(self, view: int, since: int = 0) -> list[dict[str, Any]]:
        return [json.loads(text) for i, text in self.sent[since:] if i == view]

    def kinds(self, view: int, since: int = 0) -> list[str]:
        return [message["type"] for message in self.messages(view, since)]

    def items(self) -> list[int]:
        section = self.c._script.sections[0].items
        return [i for i, item in enumerate(section) if item.kind in (ITEM_INTRO, ITEM_TEXT)]

    # ---- on the HUD

    def test_said_on_the_hud_the_column_comes_up_and_the_rundown_reads(self) -> None:
        self.make()
        self.go_hud()
        mark = len(self.sent)
        with self.assertLogs("briefing_reader.blocks_ui", "INFO") as logged:
            self.say("pull up my briefing")
        column = self.c.blocks.column
        self.assertIsNotNone(column)
        self.assertTrue(column.isVisible())
        self.assertTrue(self.c.blocks.hud_is_up())
        self.assertFalse(self.window.isVisible())                              # nothing came forward by itself
        self.assertEqual(self.c.player.starts[-1], [0])                        # the BRIEFING tab's own Play: section 0
        self.assertEqual(self.c.player.state, "playing")
        self.assertIn("Blocks: HUD column up (5 part(s))", "\n".join(logged.output))
        hud_kinds = self.kinds(1, mark)
        self.assertIn("load", hud_kinds)
        self.assertEqual(self.views[1].layout_mode(), "hud")                   # the second page is the column's
        self.assertEqual(self.views[0].layout_mode(), "tab")                   # the BRIEFING screen's is as it was
        rect = column.geometry()
        area = QApplication.primaryScreen().availableGeometry()
        self.assertEqual(rect.right(), area.right() - blocks_hud.MARGIN_RIGHT)
        self.assertEqual(self.native.excluded.count(int(column.winId())), 1)   # left out of capture like the HUD
        self.assertTrue(column.is_solid())
        self.assertGreaterEqual(len(self.chromes[0].calls), 1)                 # its style looked at as it showed

    def test_the_blocks_fill_in_sync_on_both_pages_and_the_caption_says_each_sentence(self) -> None:
        self.make()
        self.go_hud()
        self.say("read me my briefing")
        player = self.c.player
        player.current_section = 0
        player.sectionStarted.emit(0)
        mark = len(self.sent)
        player.current_item_ms = lambda: 2500
        for index in self.items():
            player.itemChanged.emit(0, index)
        stage_stream = self.kinds(0, mark)
        column_stream = self.kinds(1, mark)
        self.assertEqual(stage_stream, column_stream)                          # exactly part A's messages, to both
        self.assertEqual([m["part"] for m in self.messages(1, mark) if m["type"] == "open"], ["items", "ask"])
        self.assertIn("acts", column_stream)
        caption = self.c.desktop.overlay.hud.caption_text()
        spoken = self.c._item_text(0, self.items()[-1])
        self.assertEqual(caption, " ".join(spoken.split()))                    # the HUD's own caption line says it
        player.current_section = None
        player._set("finished")                                                # noqa: SLF001
        self.assertEqual(self.kinds(1)[-1], "rest")
        self.assertEqual(self.c.desktop.overlay.hud.caption_text(), "On your desktop, sir.")
        self.assertTrue(self.c.blocks.column.isVisible())                      # the end state stays: its buttons are usable

    def test_a_button_in_the_column_reaches_on_request_with_its_act_and_token(self) -> None:
        self.make()
        self.go_hud()
        self.say("show me my briefing")
        load = [m for m in self.messages(1) if m["type"] == "load"][-1]
        token = load["parts"][0]["rows"][1]["token"]
        with mock.patch.object(self.c.rundown, "on_request") as handler:
            self.views[1].actRequested.emit("items", 1, "done", token)
        handler.assert_called_once_with("blocks:items", 1, "done", token)

    def test_the_weeks_button_brings_the_window_back_on_the_day_view(self) -> None:
        self.make()
        self.go_hud()
        self.say("pull up my briefing")
        with mock.patch.object(self.window.reading, "open_day_view") as day, \
                mock.patch.object(self.c.desktop, "leave_hud") as leave:
            self.views[1].actRequested.emit("week", 0, "open_week", "deadbeef")
        day.assert_called_once_with()
        leave.assert_called_once_with()

    def test_close_puts_the_column_away_and_stops_the_reading(self) -> None:
        for how in ("page", "esc"):
            with self.subTest(how):
                harness = self.make()
                self.go_hud()
                self.say("pull up my briefing")
                self.assertEqual(self.c.player.state, "playing")
                with self.assertLogs("briefing_reader.blocks_ui", "INFO") as logged:
                    if how == "page":
                        self.views[1].closeRequested.emit()
                    else:
                        self.c.blocks.column.activateWindow()
                        QTest.keyClick(self.c.blocks.column, Qt.Key.Key_Escape)
                self.assertFalse(self.c.blocks.column.isVisible())
                self.assertFalse(self.c.blocks.hud_is_up())
                self.assertEqual(self.c.player.state, "idle")                  # stopped
                self.assertIn("Blocks: HUD column put away (closed)", "\n".join(logged.output))
                self.assertEqual(self.c.desktop.overlay.hud.caption_text(), "On your desktop, sir.")
                self.assertTrue(self.c.desktop.is_hud())                       # still on the desktop
                harness.close()

    def test_without_a_rundown_it_says_so_in_the_caption_and_shows_nothing(self) -> None:
        self.make(rundown=False)
        self.go_hud()
        mark = len(self.sent)
        self.say("pull up my briefing")
        self.assertIsNone(self.c.blocks.column)
        self.assertEqual(self.c.player.starts, [])
        self.assertEqual(self.sent[mark:], [])
        self.assertEqual(self.c.desktop.overlay.hud.caption_text(), "No briefing yet today, sir.")
        self.assertFalse(self.window.isVisible())

    def test_no_briefing_at_all_says_so_the_same_way(self) -> None:
        self.make()
        self.go_hud()
        self.c._script = None                                                  # noqa: SLF001 - nothing has loaded yet
        self.say("brief me")
        self.assertIsNone(self.c.blocks.column)
        self.assertEqual(self.c.player.starts, [])
        self.assertEqual(self.c.desktop.overlay.hud.caption_text(), "No briefing yet today, sir.")

    def test_where_no_page_can_start_it_says_so_and_does_not_read_to_nothing(self) -> None:
        self.make()
        self.go_hud()
        self.c.blocks._factory = lambda parent: None                           # noqa: SLF001 - no web engine on this PC
        self.say("pull up my briefing")
        self.assertIsNone(self.c.blocks.column)
        self.assertEqual(self.c.player.starts, [])
        self.assertEqual(self.c.desktop.overlay.hud.caption_text(),
                         "I can't show the briefing on the desktop just now, sir.")

    def test_pulled_up_again_while_it_reads_it_starts_from_the_top(self) -> None:
        self.make()
        self.go_hud()
        self.say("pull up my briefing")
        self.c.player.current_section = 0
        self.say("pull up my briefing")
        self.assertEqual(self.c.player.starts, [[0], [0]])
        self.assertTrue(self.c.blocks.hud_is_up())

    def test_the_window_coming_back_puts_the_column_away_and_the_reading_goes_on(self) -> None:
        self.make()
        self.go_hud()
        self.say("pull up my briefing")
        column = self.c.blocks.column
        with self.assertLogs("briefing_reader.blocks_ui", "INFO") as logged:
            self.assertTrue(self.c.desktop.leave_hud())
            settle()
        self.assertFalse(column.isVisible())
        self.assertEqual(self.c.player.state, "playing")                       # not stopped: the window shows the blocks
        self.assertIn("Blocks: HUD column put away (window back)", "\n".join(logged.output))
        mark = len(self.sent)
        self.c.player.current_section = 0
        self.c.player.itemChanged.emit(0, self.items()[0])
        self.assertEqual(self.kinds(1, mark), [])                              # the column's page is no longer driven

    def test_the_column_comes_again_for_a_second_pull_up(self) -> None:
        self.make()
        self.go_hud()
        self.say("pull up my briefing")
        self.views[1].closeRequested.emit()
        self.say("pull up my briefing")
        self.assertTrue(self.c.blocks.column.isVisible())
        self.assertEqual(len(self.views), 2)                                   # the same two pages, not a third
        self.assertEqual(len(self.chromes), 1)

    def test_a_page_that_can_not_start_leaves_the_reading_with_the_caption(self) -> None:
        self.make()
        self.go_hud()
        self.say("pull up my briefing")
        self.views[1].unavailable.emit("no_engine")
        self.assertFalse(self.c.blocks.column.isVisible())
        self.assertEqual(self.c.player.state, "playing")

    def test_logs_hold_counts_and_reason_words_only(self) -> None:
        with self.assertLogs("briefing_reader", "INFO") as logged:
            self.make()
            self.go_hud()
            self.say("pull up my briefing")
            self.c.player.current_section = 0
            for index in self.items():
                self.c.player.itemChanged.emit(0, index)
            self.views[1].closeRequested.emit()
        text = "\n".join(logged.output)
        self.assertIn("Blocks: HUD column up", text)
        self.assertIn("Blocks: HUD column put away", text)
        for private in ("Northwind", "Riley", "Fabrikam", "Contoso", "Tech Weekly", "pull up my briefing"):
            self.assertNotIn(private, text)

    # ---- in the window

    def test_said_in_the_window_the_briefing_tab_plays_and_no_column_comes_up(self) -> None:
        self.make()
        self.say("pull up my briefing")
        self.assertIsNone(self.c.blocks.column)
        self.assertEqual(self.c.player.starts[-1], [0])
        self.assertEqual(self.window.reading.current_tab(), ui.SCREEN_BRIEFING)
        self.assertEqual(len(self.views), 1)                                   # the BRIEFING screen's page only, as part A

    def test_in_the_window_without_a_briefing_it_says_so(self) -> None:
        self.make()
        self.c._script = None                                                  # noqa: SLF001
        self.say("read me my briefing")
        self.assertEqual(self.c.player.starts, [])
        said = [text for _who, _when, text, _sub in self.window.reading.conversation.entries()]
        self.assertIn("No briefing yet today, sir.", said)

    def test_with_desktop_off_the_route_still_plays_in_the_window(self) -> None:
        self.make(desktop=False)
        self.say("brief me")
        self.assertEqual(self.c.player.starts[-1], [0])
        self.assertIsNone(self.c.blocks.column)

    def test_the_hud_caption_default_returns_with_an_empty_say(self) -> None:
        self.make()
        self.go_hud()
        self.c.desktop.say_caption("  The lab report   is due Wednesday. ")
        self.assertEqual(self.c.desktop.overlay.hud.caption_text(), "The lab report is due Wednesday.")
        self.c.desktop.say_caption("")
        self.assertEqual(self.c.desktop.overlay.hud.caption_text(), desktop_ui.with_address(desktop_ui.HUD_CAPTION, "sir"))


if __name__ == "__main__":
    unittest.main()
