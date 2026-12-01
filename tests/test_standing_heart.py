"""Tests for the running row's heartbeat on the Agents screen (standing_view._Heart, standing_ui): a row whose job has a
Claude run going now beats lub-dub every 2.4 s on its own outline layer (calm 1.5 x slower, off a still outline), idle
rows stay still, nothing runs while the row, the screen or the window is hidden, and the beat stops when the run ends.
The app reads the runner's marks (standing.running) and treats a stale one as not running. Made-up content only;
everything in a temporary folder, offscreen."""

from __future__ import annotations

import unittest
from datetime import timedelta
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from briefing_reader import holo, standing_view, ui
from briefing_reader.standing.running import RunningFiles, folder
from briefing_reader.standing.store import StandingFiles
from briefing_reader.standing_view import HEART_GROW, HEART_MS, HEART_STILL, JobRow, JobTile, heartbeat_at
from tests.standing_fakes import AGENT_ID, RULE_ID
from tests.test_standing_app import _Base
from tests.ui_fakes import fonts, settle, wait_for

_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_standing_heart", "-platform", "offscreen"])
    fonts()


def row(job_id: str, name: str, running: bool) -> JobRow:
    return JobRow(job_id, "agent", name, detail="Every day at 7:30 AM", meta="NEXT 7:30 AM", running=running)


class _MotionCase(unittest.TestCase):
    def setUp(self) -> None:
        saved = (holo.configured_motion(), holo._reduced_override)  # noqa: SLF001
        self.addCleanup(lambda: (holo.set_motion_level(saved[0]), holo.set_reduced_motion(saved[1])))
        holo.set_reduced_motion(False)
        holo.set_motion_level(holo.MOTION_LIVELY)


class BeatTests(unittest.TestCase):
    """The beat itself: the mock's lub-dub keyframes."""

    def at(self, phase: float, opacity: float, scale: float) -> None:
        got = heartbeat_at(phase)
        self.assertAlmostEqual(got[0], opacity)
        self.assertAlmostEqual(got[1], scale)

    def test_the_lub_peaks_first_then_a_smaller_dub_then_rest(self) -> None:
        self.at(0.0, 0.25, 1.0)
        self.at(0.09, 1.0, 1.012)                                           # lub
        self.at(0.19, 0.3, 1.0)
        self.at(0.29, 0.85, 1.008)                                          # dub
        self.at(0.44, 0.25, 1.0)
        self.at(0.7, 0.25, 1.0)                                             # rest until the next beat
        self.at(1.0, 0.25, 1.0)

    def test_the_scale_never_passes_1_2_percent_and_the_opacity_stays_in_range(self) -> None:
        for step in range(0, 1001):
            opacity, scale = heartbeat_at(step / 1000)
            self.assertLessEqual(scale, 1.0 + HEART_GROW + 1e-9)
            self.assertGreaterEqual(scale, 1.0)
            self.assertTrue(0.0 <= opacity <= 1.0)
        self.assertAlmostEqual(HEART_GROW, 0.012)
        self.assertEqual(HEART_MS, 2400)


class TileTests(_MotionCase):
    """One running row and one idle row, shown: the layer beats, the idle row is still."""

    def setUp(self) -> None:
        super().setUp()
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        column = QVBoxLayout(self.host)
        self.run_tile = JobTile(row(AGENT_ID, "Inbox watcher", True))
        self.idle_tile = JobTile(row(RULE_ID, "Morning summary", False))
        column.addWidget(self.run_tile)
        column.addWidget(self.idle_tile)
        self.host.resize(720, 420)

    def shown(self) -> None:
        self.host.show()
        settle(3)

    def test_a_running_row_beats_every_2_4_s_and_an_idle_row_does_not(self) -> None:
        self.shown()
        heart, idle = self.run_tile.heart(), self.idle_tile.heart()
        self.assertTrue(heart.beating())
        self.assertEqual(heart._anim.duration(), 2400)                     # noqa: SLF001
        self.assertEqual(heart._anim.loopCount(), -1)                      # noqa: SLF001
        self.assertFalse(idle.beating())
        self.assertFalse(idle.isVisible())
        self.assertFalse(idle.running())

    def test_the_beat_is_slower_at_calm_and_still_at_off(self) -> None:
        holo.set_motion_level(holo.MOTION_CALM)
        self.shown()
        heart = self.run_tile.heart()
        self.assertTrue(heart.beating())
        self.assertEqual(heart._anim.duration(), holo.motion_ms(2400))     # noqa: SLF001
        self.assertEqual(heart._anim.duration(), 3600)                     # noqa: SLF001
        holo.set_motion_level(holo.MOTION_OFF)
        self.run_tile.set_info(row(AGENT_ID, "Inbox watcher", False))      # the run ends; the next one starts
        self.run_tile.set_info(row(AGENT_ID, "Inbox watcher", True))
        self.assertTrue(heart.running())
        self.assertFalse(heart.beating())                                  # nothing moves at off ...
        self.assertTrue(heart.isVisible())                                 # ... the outline is there, still
        holo.set_motion_level(holo.MOTION_LIVELY)
        holo.set_reduced_motion(True)                                      # Windows' animations off: the same
        self.assertFalse(heart.beating())

    def test_motion_off_draws_a_still_outline_at_half_strength_and_it_does_not_change(self) -> None:
        holo.set_motion_level(holo.MOTION_OFF)
        self.shown()
        first = self.run_tile.grab().toImage()
        self.assertEqual(HEART_STILL, 0.5)
        QTimer.singleShot(250, lambda: None)
        wait_for(lambda: False, timeout=0.3)
        self.assertEqual(self.run_tile.grab().toImage(), first)

    def test_nothing_runs_while_the_row_or_the_screen_is_hidden(self) -> None:
        self.shown()
        heart = self.run_tile.heart()
        self.assertTrue(heart.beating())
        self.host.hide()                                                   # the screen (or the window) is hidden
        self.assertFalse(heart.beating())
        self.assertEqual(heart._anim.state(), heart._anim.State.Stopped)   # noqa: SLF001
        ticks: list[object] = []
        heart._anim.valueChanged.connect(ticks.append)                     # noqa: SLF001
        wait_for(lambda: False, timeout=0.3)
        self.assertEqual(ticks, [])                                        # no tick at all while it is hidden
        self.assertEqual(heart.findChildren(QTimer), [])                   # and no timer of its own
        self.host.show()
        settle(2)
        self.assertTrue(heart.beating())                                   # shown again: it beats again
        self.run_tile.hide()                                               # just this row hidden
        self.assertFalse(heart.beating())

    def test_nothing_runs_while_the_window_is_minimized(self) -> None:
        self.shown()
        heart = self.run_tile.heart()
        self.host.showMinimized()
        wait_for(lambda: not heart.beating(), timeout=2.0)
        self.assertTrue(self.host.isMinimized())
        self.assertFalse(heart.beating())
        self.host.showNormal()
        wait_for(heart.beating, timeout=2.0)
        self.assertTrue(heart.beating())

    def test_the_beat_stops_when_the_run_ends_and_starts_again_with_the_next(self) -> None:
        self.shown()
        heart = self.run_tile.heart()
        self.assertTrue(heart.beating())
        self.run_tile.set_info(row(AGENT_ID, "Inbox watcher", False))
        self.assertFalse(heart.running())
        self.assertFalse(heart.beating())
        self.assertFalse(heart.isVisible())
        self.assertEqual(heart._anim.state(), heart._anim.State.Stopped)   # noqa: SLF001
        self.run_tile.set_info(row(AGENT_ID, "Inbox watcher", True))
        self.assertTrue(heart.beating())

    def test_a_calm_to_off_change_while_beating_stops_it(self) -> None:
        self.shown()
        heart = self.run_tile.heart()
        self.assertTrue(heart.beating())
        holo.set_reduced_motion(True)                                      # emits the motion change
        settle(2)
        self.assertFalse(heart.beating())
        holo.set_reduced_motion(False)
        settle(2)
        self.assertTrue(heart.beating())

    def test_the_row_does_not_move_or_change_size_when_the_heart_comes_and_goes(self) -> None:
        self.shown()
        before = (self.run_tile.geometry(), self.idle_tile.geometry(), self.run_tile.sizeHint())
        self.run_tile.set_info(row(AGENT_ID, "Inbox watcher", False))
        settle(2)
        self.assertEqual((self.run_tile.geometry(), self.idle_tile.geometry(), self.run_tile.sizeHint()), before)
        self.run_tile.set_info(row(AGENT_ID, "Inbox watcher", True))
        settle(2)
        self.assertEqual((self.run_tile.geometry(), self.idle_tile.geometry(), self.run_tile.sizeHint()), before)
        self.assertEqual(self.run_tile.heart().geometry(), self.run_tile.rect())     # the layer covers the tile exactly

    def test_the_layer_lets_every_click_through(self) -> None:
        from PySide6.QtCore import Qt

        self.assertTrue(self.run_tile.heart().testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.shown()
        self.run_tile.run_button.setVisible(True)
        settle(2)
        clicked: list[str] = []
        self.run_tile.runNow.connect(clicked.append)
        self.run_tile.run_button.click()
        self.assertEqual(clicked, [AGENT_ID])

    def test_the_outline_is_brightest_at_the_lub_and_the_idle_row_never_changes(self) -> None:
        self.shown()
        heart = self.run_tile.heart()
        anim = heart._anim                                                  # noqa: SLF001
        anim.pause()

        def edge_light() -> int:
            image: QImage = self.run_tile.grab().toImage()
            width, height = image.width(), image.height()
            total = 0
            for x in range(width // 4, 3 * width // 4, 7):
                for y in (*range(0, 7), *range(height - 7, height)):
                    colour = QColor(image.pixel(x, y))
                    total += colour.red() + colour.green() + colour.blue()
            return total

        idle_before = self.idle_tile.grab().toImage()
        anim.setCurrentTime(int(0.60 * anim.duration()))                    # between the beats
        settle(2)
        rest = edge_light()
        anim.setCurrentTime(int(0.09 * anim.duration()))                    # the lub
        settle(2)
        lub = edge_light()
        anim.setCurrentTime(int(0.29 * anim.duration()))                    # the dub
        settle(2)
        dub = edge_light()
        self.assertGreater(lub, rest)
        self.assertGreater(dub, rest)
        self.assertGreater(lub, dub)
        self.assertEqual(self.idle_tile.grab().toImage(), idle_before)      # the idle row did not change

    def test_the_beat_is_one_looping_animation_with_no_timer_of_its_own(self) -> None:
        source = Path(standing_view.__file__).read_text(encoding="utf-8")
        body = source[source.index("class _Heart"):source.index("class JobTile")]
        self.assertNotIn("startTimer", body)
        self.assertNotIn("QTimer(", body)
        self.assertIn("self._anim.setLoopCount(-1)", body)
        self.assertIn("nothing runs while it is not seen", body)


class AppTests(_Base):
    """The app: the runner's marks decide which row beats; a stale mark is not a run."""

    def setUp(self) -> None:
        super().setUp()
        holo.set_reduced_motion(False)
        self.addCleanup(holo.set_reduced_motion, None)
        self.s.running.alive = lambda pid: pid == 4242                      # the "runner" is process 4242
        self.reading = self.c.window.reading
        self.reading.set_tab(ui.SCREEN_AGENTS)
        settle()
        self.stage = self.reading.agents_stage
        self.marks = RunningFiles(StandingFiles(self.app.config.data_dir))

    def mark(self, job_id: str = AGENT_ID, *, pid: int = 4242, ago: int = 5, limit: int = 90) -> None:
        self.marks.begin(job_id, "agent", self.s._now() - timedelta(seconds=ago), limit, pid=pid)  # noqa: SLF001

    def test_a_job_with_a_fresh_mark_has_a_beating_row_and_the_other_row_is_still(self) -> None:
        self.assertFalse(self.stage.job_row(AGENT_ID).info().running)
        self.mark()
        self.assertTrue(self.s.refresh_running())
        agent, rule = self.stage.job_row(AGENT_ID), self.stage.job_row(RULE_ID)
        self.assertTrue(agent.info().running)
        self.assertTrue(agent.heart().beating())
        self.assertFalse(rule.info().running)
        self.assertFalse(rule.heart().beating())

    def test_a_stale_mark_is_not_a_run_the_runner_died_or_the_run_is_too_old(self) -> None:
        self.mark(pid=999)                                                   # its process is gone
        self.assertFalse(self.s.refresh_running())
        self.assertFalse(self.stage.job_row(AGENT_ID).info().running)
        self.mark(ago=90 + 61)                                               # older than the run's limit
        self.assertFalse(self.s.refresh_running())
        self.assertFalse(self.stage.job_row(AGENT_ID).heart().beating())

    def test_a_mark_that_goes_stale_while_the_screen_shows_stops_the_beat_at_the_next_look(self) -> None:
        self.mark(ago=89)
        self.assertTrue(self.s.refresh_running())
        self.assertTrue(self.stage.job_row(AGENT_ID).heart().beating())
        later = self.s._now() + timedelta(seconds=300)                       # noqa: SLF001 - the runner never came back
        self.s.host._now = lambda: later                                     # noqa: SLF001
        self.assertTrue(self.s.refresh_running())
        self.assertFalse(self.stage.job_row(AGENT_ID).heart().beating())

    def test_the_beat_stops_when_the_run_ends(self) -> None:
        self.mark()
        self.s.refresh_running()
        self.assertTrue(self.stage.job_row(AGENT_ID).heart().beating())
        self.marks.end(AGENT_ID)
        self.assertTrue(self.s.refresh_running())
        self.assertFalse(self.stage.job_row(AGENT_ID).heart().beating())
        self.assertFalse(self.s.refresh_running())                           # nothing changed: nothing built again

    def test_the_folder_watcher_wakes_the_screen_when_a_run_starts_and_when_it_ends(self) -> None:
        self.s.start()                                                       # the folder check and the watcher
        self.assertTrue(folder(StandingFiles(self.app.config.data_dir)).is_dir())
        self.mark()
        self.assertTrue(wait_for(lambda: self.stage.job_row(AGENT_ID).heart().beating(), timeout=5.0))
        self.marks.end(AGENT_ID)
        self.assertTrue(wait_for(lambda: not self.stage.job_row(AGENT_ID).heart().beating(), timeout=5.0))

    def test_nothing_is_read_or_built_while_the_agents_screen_is_not_shown(self) -> None:
        self.reading.set_tab(ui.SCREEN_HOME)
        settle()
        row_widget = self.stage.job_row(AGENT_ID)
        self.assertFalse(row_widget.heart().beating())
        self.mark()
        self.assertFalse(self.s.refresh_running())                           # not on screen: no look, no rebuild
        self.assertFalse(row_widget.info().running)
        self.reading.set_tab(ui.SCREEN_AGENTS)                               # it reads them as it comes up
        settle()
        self.assertTrue(self.stage.job_row(AGENT_ID).heart().beating())
        self.reading.set_tab(ui.SCREEN_HOME)
        settle()
        self.assertFalse(self.stage.job_row(AGENT_ID).heart().beating())     # and stops with the screen
        self.assertEqual(self.stage.job_row(AGENT_ID).heart()._anim.state(),  # noqa: SLF001
                         self.stage.job_row(AGENT_ID).heart()._anim.State.Stopped)  # noqa: SLF001

    def test_the_watcher_stops_with_the_controller(self) -> None:
        self.s.start()
        self.assertEqual(len(self.s._running_watch.directories()), 1)        # noqa: SLF001
        self.s.shutdown()
        self.assertEqual(self.s._running_watch.directories(), [])           # noqa: SLF001
        self.assertFalse(self.s.refresh_running())


if __name__ == "__main__":
    unittest.main()
