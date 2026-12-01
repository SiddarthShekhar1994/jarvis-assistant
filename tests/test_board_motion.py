"""The motion fixes, part A ("the animations sometimes work and sometimes don't"): what makes the board's and the briefing
blocks' motion play every time; part B: what makes it smooth.

A1  One source of truth for reduced motion: the app (holo.motion_level, "off" while Windows' animations are off) decides;
    the pages never ask Chromium (no matchMedia, no prefers-reduced-motion rule). holo reads Windows' setting again on a
    session change (Remote Desktop connects or disconnects, lock, unlock - Windows is asked to send it) and when the main
    window is activated, and says so in one log line; the board's and the blocks' views send the level again on a change.
A2  Frames that come while the page is hidden stay pending and draw in (boot, then land with their sounds) when it is shown.
A3  A frame filled again while it boots keeps its body: the new body goes on from where the old one was.
A4  A frame is not folded to a tile while it boots; it folds when its boot ends.
B1  The blocks page's small orb is a crisp canvas (no 3D tilt, no turning CSS layers: they drew the page at 14-23 fps or soft);
    a read part dims by opacity (no filter), the beams glow without a filter (C1).
B2  The board's ring orb keeps its normal rate in the "needs you" state when the window is away.
B3  The CHANGED light of a frame filled again is never cut: a refill meanwhile lets it finish, and a frame is not folded
    to a tile under it.
B4  The boot class stays 150 ms past the last animation (the corner ticks end 1080 ms in); the caption's frame timer
    stops while nothing moves.
C1  The blocks page's small orb is a crisp canvas; a read part dims by opacity; the beams glow without a filter (B1 above).
C2b A screen change is never cut by the owner's input (alive.ScreenTransition; tests/test_alive.py), only replaced by the next.
C2c Home on the canvas gets a return effect: the board's frames re-trace their outlines ("retrace": protocol, page, view, ui).
D0  Home comes back to the page (Settings -> Home): the window lays itself out again in two sizes a moment apart; the frames and
    the group's head used to glide to a layout for the wrong size and back (the Now frame ~674 px, frames overlapping). They stay.
    A visible page that is resized still glides its frames to their places.
D1  A frame that waits for the owner's OK breathes: its glow layer fades 1 <-> .55, 3.5 s each way, after its boot.
D2  The Now group's day frame keeps its body a minute later: the now-line (a zero-height positioned line) slides to its new place.
D4  (Live, Qt: tests/test_live_view.py)   D6 (the blocks page: tests/test_blocks_page.py)

The pages' cases run in the real engine (tests/board_probe.py "motion", in a process of its own like the lockdown cases).
"""

from __future__ import annotations

import ctypes
import re
import time
import unittest
from ctypes import wintypes
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QByteArray, QEvent
from PySide6.QtWidgets import QApplication, QWidget

from briefing_reader import holo, home, snapshot_engine, ui, window_chrome as wc
from briefing_reader.board import view
from briefing_reader.board.blocks_view import BlocksView
from tests import test_canvas
from tests.test_board_lockdown import _run
from tests.test_window_native import FakeApi
from tests.ui_fakes import settle

APP = QApplication.instance() or QApplication(["test_board_motion", "-platform", "offscreen"])
ASSETS = Path(__file__).resolve().parent.parent / "briefing_reader" / "board" / "assets"


def _asset(name: str) -> str:
    return (ASSETS / name).read_text(encoding="utf-8")


# ---- A1: the pages never ask Chromium ----------------------------------------------------------------------------------

class OneSourceTests(unittest.TestCase):
    def test_the_board_page_never_asks_chromium_about_reduced_motion(self) -> None:
        script, sheet = _asset("board.js"), _asset("board.css")
        self.assertNotIn("matchMedia", script)
        self.assertNotIn("reducedMotion", script)
        self.assertNotIn("prefers-reduced-motion", sheet)
        self.assertRegex(script, r"K = MOTIONS\[level\];")           # K is the app's level alone, as --k is

    def test_the_blocks_page_never_asks_chromium_about_reduced_motion(self) -> None:
        script, sheet = _asset("blocks.js"), _asset("blocks.css")
        self.assertNotIn("prefers-reduced-motion", script)
        self.assertNotIn("prefers-reduced-motion", sheet)
        self.assertRegex(script, r"function reduced\(\) \{ return level === 'off'; \}")

    def test_the_css_floor_is_the_apps_off_class_alone(self) -> None:
        self.assertIn(":root.motion-off { --k: 0; }", _asset("board.css"))
        self.assertIn(".motion-off *,.motion-off *::before,.motion-off *::after{transition:none!important;animation:none!important}",
                      _asset("blocks.css"))


class HoloState(unittest.TestCase):
    def setUp(self) -> None:
        saved = (holo._reduced_override, holo._reduced_system, holo._motion_logged, holo.configured_motion())  # noqa: SLF001
        self.addCleanup(self._restore, saved)
        holo._reduced_override = None                                      # noqa: SLF001 - Windows' own reading
        holo._reduced_system = None                                        # noqa: SLF001
        holo._motion_logged = None                                         # noqa: SLF001
        holo._motion_level = holo.MOTION_LIVELY                            # noqa: SLF001

    @staticmethod
    def _restore(saved: tuple) -> None:
        holo._reduced_override, holo._reduced_system, holo._motion_logged, holo._motion_level = saved   # noqa: SLF001


class HoloRereadTests(HoloState):
    def test_windows_setting_is_read_again_when_asked_and_a_change_is_told_once(self) -> None:
        told: list[bool] = []

        def hear(reduced: bool) -> None:
            told.append(reduced)

        holo.motion_settings().changed.connect(hear)
        self.addCleanup(holo.motion_settings().changed.disconnect, hear)
        reading = [False]
        with mock.patch.object(holo, "_windows_animations_off", side_effect=lambda: reading[0]):
            self.assertFalse(holo.reduced_motion())
            reading[0] = True                                              # the setting changed meanwhile ...
            self.assertFalse(holo.reduced_motion())                        # ... and the cached reading does not know
            self.assertEqual(holo.motion_level(), holo.MOTION_LIVELY)
            holo.refresh_reduced_motion()                                  # (a session change, a window activation)
            self.assertTrue(holo.reduced_motion())
            self.assertEqual(holo.motion_level(), holo.MOTION_OFF)
            holo.refresh_reduced_motion()                                  # nothing changed: nothing told
            reading[0] = False
            holo.refresh_reduced_motion()
        self.assertEqual(told, [True, False])

    def test_one_log_line_at_start_and_one_whenever_it_changes_and_never_a_repeat(self) -> None:
        reading = [False]
        with mock.patch.object(holo, "_windows_animations_off", side_effect=lambda: reading[0]), \
                self.assertLogs("briefing_reader.holo", level="INFO") as logs:
            holo.reduced_motion()                                          # the first reading: the start
            holo.refresh_reduced_motion()                                  # unchanged: no line
            reading[0] = True
            holo.refresh_reduced_motion()
            holo.refresh_reduced_motion()
            holo.set_motion_level(holo.MOTION_CALM)                        # the level changes (still off: reduced)
            holo.set_reduced_motion(False)                                 # an override back to Windows' word: lively
        lines = [line.split(":", 2)[2] for line in logs.output]
        self.assertEqual(lines, ["Motion: reduced=False level=lively", "Motion: reduced=True level=off",
                                 "Motion: reduced=False level=calm"])

    def test_the_boards_and_the_blocks_views_send_the_level_again_on_a_change(self) -> None:
        sent: list[str] = []
        blocks = BlocksView(None, runner=sent.append)
        self.addCleanup(blocks.shutdown)
        host = QWidget()
        self.addCleanup(host.deleteLater)
        board = view.BoardView(host, start_delay_ms=10 ** 6, scheme_ready=lambda: True)
        self.addCleanup(board.shutdown)
        reading = [False]
        with mock.patch.object(holo, "_windows_animations_off", side_effect=lambda: reading[0]):
            holo.reduced_motion()
            self.assertEqual((board.motion(), blocks._motion), ("lively", "lively"))     # noqa: SLF001
            reading[0] = True
            holo.refresh_reduced_motion()
            self.assertEqual((board.motion(), blocks._motion), ("off", "off"))           # noqa: SLF001
            reading[0] = False
            holo.refresh_reduced_motion()
            self.assertEqual((board.motion(), blocks._motion), ("lively", "lively"))     # noqa: SLF001


class WindowRereadTests(test_canvas.CanvasApp):
    def test_a_session_change_reads_the_animation_setting_again(self) -> None:
        self.make()
        asked: list[bool] = []
        self.window.native_chrome()._api = FakeApi()                       # noqa: SLF001 - no real Win32 call
        message = wintypes.MSG()
        message.message = wc.WM_WTSSESSION_CHANGE
        kind = QByteArray(b"windows_generic_MSG")
        with mock.patch.object(ui, "_native_windows", return_value=True), \
                mock.patch.object(self.window._chrome, "handle", return_value=(True, 0)), \
                mock.patch.object(holo, "refresh_reduced_motion", side_effect=lambda: asked.append(True)):
            self.window.nativeEvent(kind, ctypes.addressof(message))
            settle(2)
            self.assertEqual(asked, [True])
            message.message = wc.WM_DISPLAYCHANGE                           # a screen change is not a session change
            self.window.nativeEvent(kind, ctypes.addressof(message))
            settle(2)
        self.assertEqual(asked, [True])

    def test_activating_the_window_reads_the_animation_setting_again(self) -> None:
        self.make()
        asked: list[bool] = []
        with mock.patch.object(holo, "refresh_reduced_motion", side_effect=lambda: asked.append(True)):
            with mock.patch.object(self.window, "isActiveWindow", return_value=False):
                QApplication.sendEvent(self.window, QEvent(QEvent.Type.ActivationChange))
            self.assertEqual(asked, [])                                     # it was deactivated: nothing to read
            with mock.patch.object(self.window, "isActiveWindow", return_value=True):
                QApplication.sendEvent(self.window, QEvent(QEvent.Type.ActivationChange))
        self.assertEqual(asked, [True])

    def test_the_shown_window_asks_windows_for_session_changes_once(self) -> None:
        self.make()

        class Api(FakeApi):
            def __init__(self) -> None:
                super().__init__()
                self.watched: list[int] = []

            def watch_session(self, hwnd: int) -> bool:
                self.watched.append(hwnd)
                return True

        api = Api()
        self.window.native_chrome()._api = api                             # noqa: SLF001
        self.window._session_watched = False                               # noqa: SLF001
        with mock.patch.object(ui, "_native_windows", return_value=True):
            self.window.hide()
            self.window.show()
            settle(2)
            self.window.hide()
            self.window.show()
            settle(2)
        self.assertEqual(api.watched, [int(self.window.winId())])

    def test_offscreen_windows_is_never_asked(self) -> None:
        self.make()

        class Api(FakeApi):
            def watch_session(self, hwnd: int) -> bool:
                raise AssertionError("asked for session changes offscreen")

        self.window.native_chrome()._api = Api()                           # noqa: SLF001
        self.window._session_watched = False                               # noqa: SLF001
        self.window.hide()
        self.window.show()
        settle(2)
        self.assertFalse(self.window._session_watched)                     # noqa: SLF001

    def test_native_chrome_watch_session_never_raises(self) -> None:
        native = wc.NativeChrome(window=mock.Mock(), api=mock.Mock(watch_session=mock.Mock(side_effect=OSError)))
        self.assertFalse(native.watch_session(7))
        self.assertFalse(native.watch_session(0))
        native = wc.NativeChrome(window=mock.Mock(), api=mock.Mock(watch_session=mock.Mock(return_value=1)))
        self.assertTrue(native.watch_session(7))


# ---- B1, B2, B4: the sources and the caption's timer -----------------------------------------------------------------

class SmoothSourceTests(unittest.TestCase):
    def test_the_blocks_orb_is_a_canvas_with_no_css_layers_and_no_3d(self) -> None:
        sheet, script = _asset("blocks.css"), _asset("blocks.js")
        for word in ("preserve-3d", "perspective", "translateZ", "rotateX", "rotateY", "wob", "@keyframes breathe", "@keyframes spin"):
            self.assertNotIn(word, sheet, word)                              # the tilted / turning CSS layers are gone
        self.assertRegex(sheet, r"\.orbc\{position:absolute;[^}]*width:64px;height:64px")
        self.assertIn("make('canvas', 'orbc')", script)
        self.assertIn("getContext('2d')", script)
        self.assertIn("devicePixelRatio", script)                             # drawn at the screen's own pixels
        body = script[script.index("  function drawOrbFrame"):script.index("  function amp(value)")]
        self.assertIn("document.hidden", body)                                # nothing drawn while hidden
        self.assertIn("ORB_MS", body)                                         # a rate limit (28 ms: 30 Hz at most)
        self.assertRegex(script, r"ORB_MS = 28;")
        self.assertIn("reduced()", body)                                      # motion off: one still picture
        self.assertIn("level === 'calm' ? 1.5 : 1", body)                     # calm turns 1.5x slower
        for turn in ("/ 40", "/ 5", "/ 9", "/ 7"):                            # the installed orb's own cycles
            self.assertIn(turn, body)
        picture = script[script.index("  function drawOrbPicture"):script.index("  function drawOrbFrame")]
        for colour in ("CYAN", "ICE", "WHITE", "TICK"):
            self.assertIn(colour, picture)
        self.assertIn("--cyan:#35D3F0", sheet)

    def test_a_read_part_dims_by_opacity_not_by_a_filter(self) -> None:
        sheet = _asset("blocks.css")
        self.assertNotRegex(sheet, r"\.blk\.read\{[^}]*filter")
        self.assertIn(".blk.read{opacity:.8}", sheet)
        self.assertIn(".blk.read:hover{opacity:1}", sheet)
        self.assertNotRegex(sheet, r"transition:[^;}]*filter")           # no filter transition anywhere (it was .5 s)
        self.assertNotIn("drop-shadow", sheet)                                # the beams glow with a wider faint copy

    def test_the_ring_orb_keeps_its_rate_in_the_needs_you_state_when_away(self) -> None:
        script = _asset("board.js")
        line = re.search(r"var every = ([^\n]*);", script)
        self.assertIsNotNone(line)
        self.assertIn("o.away", line.group(1))                               # idle away stays reduced ...
        self.assertIn("o.state === 'needs'", line.group(1))                  # ... the attention state does not
        self.assertIn("!o.muted", line.group(1))                             # (muted: the orb shows nothing of it)
        self.assertRegex(line.group(1), r"\? 6 : 2\)")

    def test_the_boot_class_stays_until_the_corner_ticks_have_ended(self) -> None:
        script = _asset("board.js")
        self.assertIn("delay + BOOT.total * K + 150);", script)
        self.assertNotIn("BOOT.total * K + 50", script)

    def test_a_running_changed_light_is_never_restarted_and_ends_with_its_animation(self) -> None:
        script = _asset("board.js")
        body = script[script.index("  function lap(rec) {"):script.index("  function resize(el, from, done)")]
        self.assertRegex(body, r"if \(el\.classList\.contains\('lap'\)\) \{\s*return;")
        self.assertIn("'animationend'", body)
        self.assertIn("function endLap(rec)", body)
        self.assertIn("schedulePack('')", body)                              # the fold it waited out
        self.assertIn("el.classList.contains('lap')", script[script.index("rec.sat = rec.fold && (wasSat"):][:200])


class CaptionTimerTests(HoloState):
    def _caption(self) -> home.CaptionView:
        caption = home.CaptionView()
        self.addCleanup(caption.deleteLater)
        caption.resize(900, 120)
        caption.show()
        return caption

    def test_the_frame_timer_does_not_run_while_nothing_moves_motion_off(self) -> None:
        holo.set_motion_level(holo.MOTION_OFF)
        caption = self._caption()
        caption.say("Dana sent the budget numbers at eight twelve, sir.", spoken=False)
        settle(5)
        self.assertEqual(caption.state(), "holding")
        self.assertFalse(caption._frame.isActive())                          # noqa: SLF001

    def test_the_frame_timer_stops_when_a_held_line_has_stopped_moving(self) -> None:
        caption = self._caption()
        caption.say("Dana sent the budget numbers at eight twelve, sir.", spoken=False)
        self.assertTrue(caption._frame.isActive())                           # noqa: SLF001 - words are revealing
        caption._revealed_at = [time.monotonic() - 10.0]                     # noqa: SLF001 - ... and now they are all there
        caption._swap_from = 0.0                                             # noqa: SLF001
        caption._fade_from = 0.0                                             # noqa: SLF001
        caption._gliding = False                                             # noqa: SLF001
        caption._on_frame()                                                  # noqa: SLF001
        self.assertFalse(caption._frame.isActive())                          # noqa: SLF001


# ---- C2c: Home comes back, the frames re-trace -----------------------------------------------------------------------------

class RetraceMessageTests(unittest.TestCase):
    def test_the_message_is_known_bare_and_nothing_else(self) -> None:
        from briefing_reader.board import protocol

        self.assertIn("retrace", protocol.MESSAGE_TYPES)
        self.assertEqual(protocol.check_message({"type": "retrace"}).text, '{"type":"retrace"}')
        for bad in ({"type": "retrace", "x": 1}, {"type": "retrace", "group": "g1"}):
            with self.assertRaises(protocol.Refused):
                protocol.check_message(bad)

    def test_the_page_has_its_handler_and_the_css_only_traces_the_outline(self) -> None:
        script, sheet = _asset("board.js"), _asset("board.css")
        self.assertIn("HANDLERS.retrace = function", script)
        rules = re.findall(r"\.frame(?:\.waits)?\.retrace[^{]*\{[^}]*\}", sheet)
        self.assertGreaterEqual(len(rules), 3)
        for rule in rules:
            self.assertNotIn("transform", rule)                              # nothing moves, nothing reflows
            self.assertNotRegex(rule, r"(?<![-\w])(margin|padding|top|left|width|height)\s*:")
            if "animation" in rule:
                self.assertIn("var(--k)", rule)                              # the motion level scales it
        body = script[script.index("  function retrace() {"):script.index("  function boot(rec, delay)")]
        self.assertIn("K === 0", body)                                       # motion off: nothing at all
        for word in ("decode(", "countUp(", "boot("):
            self.assertNotIn(word, body)                                     # no decode, no count-up, no boot


class RetraceViewTests(unittest.TestCase):
    def test_the_board_view_sends_it_only_when_the_page_is_up_and_motion_is_on(self) -> None:
        from briefing_reader.board import view as board_view

        sent: list[str] = []
        board = board_view.BoardView(None, start_delay_ms=10 ** 6)
        self.addCleanup(board.shutdown)
        board._run = sent.append                                             # noqa: SLF001 - no engine
        saved = (holo.configured_motion(), holo._reduced_override)           # noqa: SLF001
        self.addCleanup(lambda: (holo.set_motion_level(saved[0]), holo.set_reduced_motion(saved[1])))
        holo.set_reduced_motion(False)
        holo.set_motion_level(holo.MOTION_LIVELY)
        self.assertFalse(board.retrace())                                    # the page is not up: nothing, and nothing kept
        self.assertEqual((sent, len(board._queue)), ([], 0))                 # noqa: SLF001
        board.apply({"type": "retrace"})
        self.assertEqual(len(board._queue), 0)                               # noqa: SLF001 - an effect is never queued
        board._phase = board_view._READY                                     # noqa: SLF001
        self.assertTrue(board.retrace())
        self.assertEqual(sent, ['{"type":"retrace"}'])
        holo.set_motion_level(holo.MOTION_OFF)
        self.assertFalse(board.retrace())                                    # motion off: not even sent
        self.assertEqual(len(sent), 1)
        board._phase = board_view._SHUT                                      # noqa: SLF001


class RetraceHomeTests(test_canvas.CanvasApp):
    def _board(self) -> mock.Mock:
        board = self.started()
        board.retrace = mock.Mock(return_value=True)
        return board

    def test_returning_to_home_on_the_canvas_retraces_and_plays_no_screen_change(self) -> None:
        self.make()
        board = self._board()
        holo.set_motion_level(holo.MOTION_LIVELY)
        self.reading.set_tab(ui.SCREEN_SETTINGS)
        settle(2)
        board.retrace.assert_not_called()                                    # another screen: its own assembly
        self.assertTrue(self.reading.transition.is_running())
        self.reading.transition.finish()
        self.reading.set_tab(ui.SCREEN_HOME)
        settle(1)
        board.retrace.assert_called_once_with()
        self.assertFalse(self.reading.transition.is_running())               # the canvas's Home: no panel assembly
        self.reading.set_tab(ui.SCREEN_HOME)                                 # already there: nothing
        board.retrace.assert_called_once_with()

    def test_a_failing_or_missing_retrace_never_stops_the_switch(self) -> None:
        self.make()
        board = self.started()
        self.reading.set_tab(ui.SCREEN_SETTINGS)
        board.retrace = mock.Mock(side_effect=RuntimeError("no page"))
        self.reading.set_tab(ui.SCREEN_HOME)                                 # an effect only: the switch still works
        self.assertEqual(self.reading.current_tab(), ui.SCREEN_HOME)
        del board.retrace
        self.reading.set_tab(ui.SCREEN_SETTINGS)
        self.reading.set_tab(ui.SCREEN_HOME)
        self.assertEqual(self.reading.current_tab(), ui.SCREEN_HOME)


# ---- A2, A3, A4: the page in the real engine ---------------------------------------------------------------------------

@unittest.skipUnless(snapshot_engine.webengine_available(), "this PySide6 has no QtWebEngine 6.8+")
class PageMotionTests(unittest.TestCase):
    report: dict = {}

    @classmethod
    def setUpClass(cls) -> None:
        case, report, failure = _run("motion")
        if report is None:
            case, report, failure = _run("motion")                          # a machine busy with the suite: once more
        cls.failure = failure
        cls.report = report or {}

    def setUp(self) -> None:
        if not self.report:
            self.fail(f"probe motion failed: {self.failure}")

    # A2
    def test_frames_that_come_while_the_page_is_hidden_wait_and_sound_nothing(self) -> None:
        report = self.report
        self.assertTrue(report["hidden_page"])
        hidden = report["hidden_3s"]                                        # 3 s: past the 2 s that used to end every boot
        self.assertEqual(hidden["landed"], [])                              # no chime for a frame nobody saw move
        self.assertEqual(hidden["state"]["traces"], {})
        self.assertFalse(any(frame["boot"] for frame in hidden["state"]["frames"].values()))

    def test_they_draw_in_when_the_page_is_shown_and_land_with_their_sounds_then(self) -> None:
        report = self.report
        shown = report["shown_0_6s"]["state"]
        self.assertEqual(sorted(shown["traces"]), ["h1", "h2", "h3", "h4"])  # each frame's outline traced (it plays)
        self.assertTrue(all(count == 1 for count in shown["traces"].values()))
        self.assertTrue(all(frame["boot"] for frame in shown["frames"].values()))
        final = report["shown_3s"]
        self.assertEqual(sorted(step for step in final["landed"] if step[1] == "outline"),
                         [["h1", "outline"], ["h2", "outline"], ["h3", "outline"], ["h4", "outline"]])
        self.assertEqual(sorted(step for step in final["landed"] if step[1] == "done"),
                         [["h1", "done"], ["h2", "done"], ["h3", "done"], ["h4", "done"]])
        self.assertFalse(any(frame["boot"] for frame in final["state"]["frames"].values()))   # and the boot ended

    # A3
    def test_a_frame_filled_again_while_it_boots_keeps_its_body(self) -> None:
        early = self.report["refill_early"]
        frame = early["frames"]["r2"]
        self.assertTrue(frame["boot"])                                      # still drawing in
        self.assertEqual((frame["title"], frame["text"]), ("Frame r2 again", "Other words, the same frame."))
        self.assertGreater(frame["body_opacity"], 0.5)                      # it was 0 (blank) before the fix
        self.assertLessEqual(early["jump_body"]["r2"], 0.4)                 # no snap of its body in one frame
        end = self.report["refill_end"]
        self.assertFalse(any(frame["boot"] for frame in end["frames"].values()))
        self.assertEqual(end["frames"]["r2"]["body_opacity"], 1)
        self.assertEqual(end["boots"], {"r1": 1, "r2": 1, "r3": 1})         # its boot went on: never started again
        self.assertFalse(end["frames"]["r2"]["decoding"])

    # A4
    def test_a_frame_is_not_folded_while_it_boots_and_folds_when_its_boot_ends(self) -> None:
        for key in ("second_early", "second_end"):
            self.assertEqual(self.report[key]["viol"], [], key)             # none went tile under its boot
        end = self.report["second_end"]["frames"]
        self.assertFalse(any(frame["boot"] for frame in end.values()))
        self.assertTrue(all(end[name]["sat"] for name in ("f1", "f2", "f3", "f4", "f5")))   # the room asks them folded
        self.assertEqual(self.report["second_end"]["boots"], {name: 1 for name in end})     # each booted once

    # B3
    def test_a_refill_while_the_changed_light_runs_does_not_cut_it(self) -> None:
        light = self.report["light_refill"]["lights"]["l2"]
        self.assertEqual(light, {"start": 1, "end": 1, "cancel": 0})        # it ran once and finished (not restarted)
        frame = self.report["light_refill"]["frames"]["l2"]
        self.assertEqual(frame["text"], "Changed words two.")                # the refill's words are what shows
        self.assertEqual(frame["title"], "Frame l2 changed")

    def test_a_frame_in_its_changed_light_is_not_folded_under_it(self) -> None:
        state = self.report["light_fold"]
        self.assertEqual(state["lights"]["k2"], {"start": 1, "end": 1, "cancel": 0})
        end = state["frames"]
        self.assertTrue(end["k2"]["sat"])                                   # the room folds it, when its light is over
        self.assertFalse(end["k2"]["boot"])

    # C2c
    def test_home_retrace_draws_every_outline_again_staggered_and_moves_nothing(self) -> None:
        run = self.report["retrace"]
        self.assertTrue(self.report["retrace_sent"])
        traces = sorted(e for e in run["ev"] if e[1] == "start" and e[2] == "trace")
        self.assertEqual([e[3] for e in traces], ["t1", "t2", "t3", "t4", "t5"])          # every shown frame
        self.assertTrue(all(e[4] for e in run["ev"]))                                      # all under the retrace class
        spread = traces[-1][0] - traces[0][0]
        self.assertTrue(40 <= spread <= 160, spread)                                       # staggered, a few of them
        ends = [e[0] for e in run["ev"] if e[1] == "end" and e[2] == "relax"]
        self.assertEqual(len(ends), 5)                                                     # each outline relaxed away
        self.assertLessEqual(max(ends) - traces[0][0], 650)                                # ~450-500 ms in all
        self.assertGreaterEqual(max(ends) - traces[0][0], 350)
        self.assertEqual(run["max_delta"], 0)                                              # no frame moved or resized
        self.assertEqual((run["boot_seen"], run["deco_seen"], run["scan_seen"]), (False, False, False))
        self.assertEqual((run["classes_end"], [rd for rd in run["rd"] if rd]), ([], []))   # nothing is left on the frames

    def test_the_retrace_is_slower_when_calm_and_absent_when_motion_is_off(self) -> None:
        def length(run: dict) -> int:
            starts = [e[0] for e in run["ev"] if e[1] == "start" and e[2] == "trace"]
            ends = [e[0] for e in run["ev"] if e[1] == "end" and e[2] == "relax"]
            return max(ends) - min(starts)

        self.assertGreater(length(self.report["retrace_calm"]), length(self.report["retrace"]) * 1.3)
        self.assertEqual(self.report["retrace_calm"]["max_delta"], 0)
        self.assertEqual(self.report["retrace_off"]["ev"], [])                             # the frames are simply there
        self.assertEqual(self.report["retrace_off"]["classes_end"], [])

    def test_asked_while_the_page_is_hidden_it_plays_when_the_page_is_shown(self) -> None:
        self.assertEqual(self.report["retrace_hidden"]["ev"], [])                          # nobody saw it
        shown = self.report["retrace_shown"]
        self.assertEqual(len([e for e in shown["ev"] if e[1] == "start" and e[2] == "trace"]), 5)
        self.assertEqual(shown["max_delta"], 0)

    # D0
    def test_frames_and_the_head_stay_put_when_the_page_comes_back_and_the_window_settles(self) -> None:
        run = self.report["glide_return"]
        self.assertGreater(run["samples"], 30)                                              # it was watched for the whole of it
        self.assertGreaterEqual(run["resizes"], 2)                                          # the page heard both sizes
        self.assertGreaterEqual(run["heads"], 1)                                            # the group's head was among them
        self.assertLessEqual(run["away"], 4, run)                                           # nothing strayed (it was ~674 px)

    def test_a_visible_page_that_is_resized_still_glides_its_frames(self) -> None:
        run = self.report["glide_visible"]
        self.assertGreater(run["mid"], 20, run)                                             # caught in flight between two places

    def test_the_page_closed_cleanly(self) -> None:
        self.assertEqual(self.report["children_end"], 0)
        self.assertFalse(self.report["profile_warning"])


# ---- D1, D2: the new animations on the board, in the real page ----------------------------------------------------------------

class WaitsSourceTests(unittest.TestCase):
    """D1: the sources - only opacity moves, it is tied to --k and has no motion-off or hidden run."""

    def test_the_breath_moves_opacity_alone_on_the_glow_layer_and_stops_when_off_or_hidden(self) -> None:
        sheet, script = _asset("board.css"), _asset("board.js")
        rule = re.search(r"(:root\.canvas:not\(\.motion-off\):not\(\.page-hidden\) #board \.frame\.waits[^{]*::before) \{([^}]*)\}", sheet)
        self.assertIsNotNone(rule)
        self.assertIn("animation: breathe calc(3500ms * var(--k)) ease-in-out infinite alternate;", rule.group(2))
        self.assertIn("border: 1px solid var(--amber);", rule.group(2))     # the outline is the layer's, so it breathes too
        self.assertRegex(sheet, r"#board \.frame\.waits:not\(\.boot\)[^{]*\{\s*border-color: transparent;")   # (the frame's own one goes)
        self.assertRegex(sheet, r"@keyframes breathe \{ from \{ opacity: 1; \} to \{ opacity: \.55; \} \}")
        keyframes = re.search(r"@keyframes breathe \{[^\n]*\}", sheet).group(0)
        for word in ("transform", "box-shadow", "filter", "blur", "width", "height", "margin", "top", "left"):
            self.assertNotIn(word, keyframes)
        for state in (":not(.boot)", ":not(.sat)"):                          # not while it boots, not folded to a tile
            self.assertIn(state, rule.group(1))
        self.assertIn("document.documentElement.classList.toggle('page-hidden', document.hidden)", script)
        self.assertIn("document.addEventListener('visibilitychange', syncHidden)", script)

@unittest.skipUnless(snapshot_engine.webengine_available(), "this PySide6 has no QtWebEngine 6.8+")
class PageMotionDTests(unittest.TestCase):
    report: dict = {}

    @classmethod
    def setUpClass(cls) -> None:
        case, report, failure = _run("motion_d")
        if report is None:
            case, report, failure = _run("motion_d")                        # a machine busy with the suite: once more
        cls.failure = failure
        cls.report = report or {}

    def setUp(self) -> None:
        if not self.report:
            self.fail(f"probe motion_d failed: {self.failure}")

    # D1
    def test_a_waiting_frame_breathes_after_its_boot_and_not_during_it(self) -> None:
        booting, rest = self.report["d1_booting"], self.report["d1_lively"]
        self.assertTrue(booting["boot"])
        self.assertNotEqual(booting["name"], "breathe")                      # the boot's own show/trace, no breath yet
        self.assertFalse(rest["boot"])
        self.assertEqual((rest["name"], rest["duration"], rest["iteration"], rest["direction"]),
                         ("breathe", "3.5s", "infinite", "alternate"))
        self.assertEqual(rest["ease"], "ease-in-out")
        self.assertEqual(rest["running"], 1)                                 # one frame waits: one breath

    def test_the_outline_is_the_breathing_layers_while_it_breathes_and_the_frames_own_when_it_does_not(self) -> None:
        rest, off, hidden = self.report["d1_lively"], self.report["d1_off"], self.report["d1_hidden"]
        self.assertEqual((rest["border"], rest["edge"]), ("rgba(0, 0, 0, 0)", "rgb(245, 177, 74)"))   # amber on the layer
        self.assertEqual((rest["border_width"], rest["edge_width"]), ("1px", "1px"))                     # the same 1 px edge
        self.assertEqual(off["border"], "rgb(245, 177, 74)")                                             # the frame's own, as before
        for still in (off, hidden):
            self.assertEqual(still["edge_width"], "0px")                                                 # no second outline, nothing doubled
        # (hidden: the frame's own border is still fading back in, a page that is not drawn runs no transition)

    def test_its_glow_swings_between_one_and_a_little_over_half(self) -> None:
        swing = self.report["d1_swing"]
        self.assertGreater(swing["n"], 100)                                  # watched for 4.4 s of paints
        self.assertGreaterEqual(swing["max"], 0.97)                          # opacity 1 at one end ...
        self.assertLessEqual(swing["min"], 0.58)                             # ... .55 at the other (3.5 s in, so it was reached)
        self.assertGreaterEqual(swing["min"], 0.54)                          # (never below it)

    def test_calm_is_slower_and_off_does_not_run_at_all(self) -> None:
        self.assertEqual(self.report["d1_calm"]["duration"], "5.6s")        # 3.5 s x 1.6, the app's calm
        off = self.report["d1_off"]
        self.assertEqual((off["name"], off["running"]), ("none", 0))
        still = self.report["d1_off_swing"]
        self.assertEqual(still["min"], still["max"])                         # the glow does not change at all

    def test_a_hidden_page_runs_no_breath_and_it_comes_back_when_shown(self) -> None:
        hidden, shown = self.report["d1_hidden"], self.report["d1_shown"]
        self.assertTrue(hidden["hidden"])
        self.assertTrue(hidden["hidden_class"])
        self.assertEqual((hidden["name"], hidden["running"]), ("none", 0))
        idle = self.report["d1_hidden_idle"]                                 # a second with the page hidden: nothing is drawn
        self.assertEqual(idle["raf"], 0)                                     # no paint callback
        self.assertEqual(idle["timeline_moved"], 0)                          # no animation advanced
        self.assertFalse(shown["hidden_class"])
        self.assertEqual((shown["name"], shown["running"]), ("breathe", 1))

    def test_the_breath_moves_nothing(self) -> None:
        self.assertEqual(self.report["d1_lively"]["box"], self.report["d1_calm"]["box"])
        self.assertEqual(self.report["d1_lively"]["box"], self.report["d1_shown"]["box"])

    # D2
    def test_the_now_line_slides_to_its_new_place_in_700_ms_on_transform_and_nothing_else_moves(self) -> None:
        slide = self.report["d2_slide"]
        self.assertTrue(slide["kept"])                                       # the body, the table, the rows and the line: the same nodes
        self.assertEqual(slide["max_row_delta"], 0)                          # no row moved a pixel
        self.assertEqual(slide["height"], 0)                                 # the line takes no room
        self.assertEqual(slide["transition"], "0.7s")
        runs = [row for row in slide["ev"] if row[1] == "run"]
        ends = [row for row in slide["ev"] if row[1] == "end"]
        self.assertEqual((len(runs), len(ends)), (1, 1))                     # one slide, finished
        self.assertTrue(600 <= ends[0][0] - runs[0][0] <= 900, (runs, ends))
        self.assertGreater(slide["last"] - slide["first"], 10)               # it went down a row (and not by a jump:)
        self.assertGreaterEqual(slide["distinct"], 8)                        # many places between, at the page's paints
        self.assertEqual(slide["before"], "Free")                            # now between the stand-up and the gap that follows it

    def test_a_minute_with_no_event_passing_moves_only_the_clock(self) -> None:
        rest = self.report["d2_rest"]
        self.assertTrue(rest["kept"])
        self.assertEqual(rest["ev"], [])                                     # the line did not move: no slide
        self.assertEqual(rest["pill"], "9:42")
        self.assertNotEqual(rest["tick"], rest["tick0"])                     # the day bar's now tick moved with the clock
        self.assertEqual(rest["before"], "Team stand-up")

    def test_calm_slides_slower_and_off_puts_the_line_at_once(self) -> None:
        def slide_ms(run: dict) -> int:
            runs = [row[0] for row in run["ev"] if row[1] == "run"]
            ends = [row[0] for row in run["ev"] if row[1] == "end"]
            return ends[0] - runs[0]

        self.assertGreater(slide_ms(self.report["d2_calm"]), slide_ms(self.report["d2_slide"]) * 1.4)   # 1.12 s against 0.7 s
        self.assertEqual(self.report["d2_calm"]["transition"], "1.12s")
        off = self.report["d2_off"]
        self.assertEqual(off["ev"], [])                                      # no transition at all
        self.assertTrue(off["kept"])
        self.assertEqual(off["before"], "Free")                              # and the line is at its place
        self.assertEqual(off["max_row_delta"], 0)

    def test_filled_while_the_page_is_hidden_the_line_is_simply_there_when_it_is_shown(self) -> None:
        self.assertEqual(self.report["d2_hidden"]["ev"], [])                 # nobody saw it slide
        shown = self.report["d2_shown"]
        self.assertTrue(shown["kept"])
        self.assertEqual(shown["before"], "(end)")                           # after the last event
        self.assertEqual(shown["pill"], "7:30")

    def test_a_changed_day_is_replaced_as_before(self) -> None:
        changed = self.report["d2_changed"]
        self.assertFalse(changed["kept"])                                    # an event went: a new body
        self.assertEqual(changed["rows"], 3)

    def test_the_slide_moves_transform_alone(self) -> None:
        sheet = _asset("board.css")
        rule = re.search(r"\n\.cal-now \{([^}]*)\}", sheet)
        self.assertIsNotNone(rule)
        self.assertIn("transition: transform calc(700ms * var(--k)) ease-in-out;", rule.group(1))
        self.assertIn("height: 0;", rule.group(1))
        script = _asset("board.js")
        body = script[script.index("  function patchDay(old, fresh)"):script.index("  function fill(rec, message, body)")]
        self.assertIn("getBoundingClientRect", body)
        self.assertNotIn("replaceWith(rec", body)                           # the day body is not replaced there
        self.assertIn("K > 0", body)                                         # motion off: no slide

    def test_the_page_closed_cleanly(self) -> None:
        self.assertEqual(self.report["children_end"], 0)
        self.assertFalse(self.report["profile_warning"])


if __name__ == "__main__":
    unittest.main()
