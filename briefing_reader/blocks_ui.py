"""The briefing blocks on the BRIEFING screen (PLAN-blocks part A): the app's side.

``BlocksController(app)`` (made by ui.AppController beside the rundown controller) shows the rundown as blocks while it is
read and after it, in a web page (board.blocks_view.BlocksView) over the BRIEFING screen's lens:

* ``on_script(script)`` - the screen rendered a rundown script: its parts (rundown_ui.block_parts) go to the page and each
  spoken sentence of section 0 gets its (part, row) (blocks.map_sentences). Nothing reading: the blocks are at rest.
* ``on_section_started(section)``, ``on_item(section, item)``, ``on_state(state)`` - the player's signals (ui.py hands them
  over). The first sentence of a part opens it (beam, outline, heading), a sentence of a row fills that row over its audio's
  length (BriefingPlayer.current_item_ms; the words' pace when it is not known); when the next part opens, what was not
  spoken of the last one fills quickly and its buttons come in. Stop, Skip, the end of the section and a later section
  put every block at rest (whole, with its buttons). Without sentence timing the parts open in order on a timer.
* ``on_act(part, row, act, token)`` - a button of a block: the board's own handler (AppController.on_briefing_button ->
  rundown_ui.RundownController.on_request) with the block's frame id and the row's token; "Open the week" opens the Day view.
* "Full text": the page's button (and the stage's "Blocks" button back) swap the blocks for the lens.
* the voice's level goes to the page at about 20 a second while the voice plays (the orb and the Reading tag).

Where the page can't start (no web engine, the board's own refusals) the BRIEFING screen keeps its lens, as before.

Part B, the desktop: with Jarvis on the HUD (the window hidden) ``show_hud()`` puts the same blocks in a column over the desktop
(blocks_hud.HudColumn: a second page in its "hud" layout). Both pages get every message (``_send``); the column's page folds
a part to a strip as the next one opens and keeps the question and the top items open at the end. The HUD's caption says each
sentence as it is read. The column's Close (or Esc) puts it away and stops the reading (``close_hud``); the window coming back
puts it away and lets the reading go on in the window (``put_away``). A button there is the same handler as in the window.

Logs: counts, part numbers and reason words only; never a row's words.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QTimer

from . import blocks, holo, voice_fx
from .models import ITEM_INTRO, ITEM_TEXT, Script
from .player import FINISHED, IDLE, PAUSED, PLAYING

logger = logging.getLogger(__name__)

AMP_MS = 50                       # the voice's level to the page: 20 a second
AMP_STEP = 0.04                   # ... only when it moved this much
NO_TIMING_AFTER_MS = 2500         # a section that reads with no sentence of it timed: the parts open on a timer
STEP_MIN_MS = 2600                # ... each part for at least this long
STEP_PER_ROW_MS = 1100
QUICK_MS = 220                    # what a part's unspoken rows fill over, as the next part opens
SILENT_AFTER = 2                  # sentences that open nothing before the first part opens by itself


class BlocksController(QObject):
    """See the module docs. ``view_factory(parent) -> BlocksView`` (tests give a fake: no web engine)."""

    def __init__(self, app: Any, *, view_factory: Callable[[Any], Any] | None = None,
                 column_factory: Callable[[Any, bool], Any] | None = None) -> None:
        super().__init__(app if isinstance(app, QObject) else None)
        self.app = app
        self.enabled = bool(getattr(getattr(app.config, "briefing", None), "blocks", True))
        self._factory = view_factory
        self._column_factory = column_factory      # (native seam, hide_from_capture) -> blocks_hud.HudColumn (tests)
        self.view: Any = None
        self.column: Any = None                   # part B: the window over the desktop (made at the first "pull up")
        self.hud_view: Any = None                 # ... and its page
        self._hud_up = False
        self._hud_waiting = False                 # the column is up and the reading has not started yet
        self.parts: list[blocks.BlockPart] = []
        self._spots: dict[int, blocks.Spot | None] = {}
        self._texts: dict[int, str] = {}
        self._reading = False             # section 0 is being read (or was, and has not been put at rest)
        self._full_text = False
        self._open = -1                   # the part now open (an index into parts), -1 none
        self._filled: dict[int, set[int]] = {}
        self._silent = 0
        self._timed = False               # a sentence of section 0 was timed by the player
        self._unavailable = False
        self._last_amp = -2.0
        self._timeline_for: tuple[int, Any] | None = None
        self._amp_timer = QTimer(self)
        self._amp_timer.setInterval(AMP_MS)
        self._amp_timer.timeout.connect(self._send_amp)
        self._fallback_timer = QTimer(self)
        self._fallback_timer.setSingleShot(True)
        self._fallback_timer.timeout.connect(self._start_sequence)
        self._step_timer = QTimer(self)
        self._step_timer.setSingleShot(True)
        self._step_timer.timeout.connect(self._next_in_sequence)
        self._sequence = False
        self._seq_at = -1
        self.counts: dict[str, int] = {}

    # ---- the stage and the page ---------------------------------------------------------------------------------

    def _stage(self) -> Any:
        return getattr(getattr(self.app.window, "reading", None), "briefing_stage", None)

    def _new_view(self, parent: Any) -> Any:
        """A page over ``parent`` (the factory's, or the real one; None on a test platform: the web engine never starts in a
        test process, as the board's)."""
        if self._factory is not None:
            return self._factory(parent)
        from . import snapshot_engine

        if snapshot_engine.on_test_platform():
            return None
        from .board.blocks_view import BlocksView

        return BlocksView(parent)

    def _views(self) -> list[Any]:
        """The pages that are driven now: the BRIEFING screen's, and the desktop column's while it is up."""
        return [view for view in (self.view, self.hud_view if self._hud_up else None) if view is not None]

    def _send(self, message: dict[str, Any]) -> None:
        for view in self._views():
            view.send(message)

    def _ensure_view(self) -> Any:
        """The page, made on the first rundown that has blocks (nothing starts before)."""
        if self.view is not None or self._unavailable:
            return self.view
        stage = self._stage()
        if stage is None or not self.enabled:
            return None
        view = self._new_view(stage)
        if view is None:
            return None
        view.ready.connect(lambda: self._on_page_ready(view))
        view.actRequested.connect(self.on_act)
        view.fullTextRequested.connect(lambda: self.set_full_text(True))
        view.unavailable.connect(self._on_unavailable)
        self.view = view
        stage.set_blocks_view(view)
        stage.blocksRequested.connect(lambda: self.set_full_text(False))
        return view

    def _on_unavailable(self, reason: str) -> None:
        logger.info("Blocks: not shown (%s); the screen keeps its lens", reason)
        self._unavailable = True
        self._stop_timers()
        stage = self._stage()
        if stage is not None:
            stage.set_blocks(False, False)

    def _on_page_ready(self, view: Any = None) -> None:
        """The page came up (or came back after its renderer stopped): the state is sent again."""
        view = view if view is not None else self.view
        if view is None:
            return
        view.set_motion(holo.motion_level())
        self._send_load(view)
        if not self._reading and not (view is self.hud_view and self._hud_waiting):
            view.send(blocks.msg_rest())

    def _send_load(self, only: Any = None) -> None:
        views = [only] if only is not None else self._views()
        if not views:
            return
        for view in views:
            view.send(blocks.msg_load(self.parts))
        logger.info("Blocks: %d part(s) up", len(self.parts))
        self._open = -1
        self._filled = {}

    def _sync_mode(self) -> None:
        """The stage shows the page (while the screen reads or has read) unless the owner chose the full text, the rundown
        has no blocks, or the reading is in a later section (the whole page: the lens)."""
        stage = self._stage()
        if stage is None:
            return
        have = bool(self.parts) and self.view is not None and not self._unavailable
        later = self.app.player.current_section not in (None, 0)
        stage.set_blocks(have and not self._full_text and not later, have and self._full_text)

    # ---- what the screen was given -------------------------------------------------------------------------------

    def on_script(self, script: Script | None) -> None:
        """The reading screen rendered ``script``: its rundown's blocks go to the page."""
        rundown = self.app.rundown.current(self.app._briefing) if script is not None and script.rundown else None
        if rundown is None or not self.enabled:
            self.clear()
            return
        try:
            parts = self.app.rundown.block_parts(rundown)
        except Exception as exc:  # noqa: BLE001 - the lens still reads: never a broken screen
            logger.warning("Blocks: the parts were not made (%s)", type(exc).__name__)
            parts = []
        if not parts:
            self.clear()
            return
        self.parts = parts
        self._map(script)
        view = self._ensure_view()
        if view is None and not self._views():
            return
        playing = self.app.player.state in (PLAYING, PAUSED)
        self._send_load()
        if not (self._reading and playing):
            self._reading = False
            if not self._hud_waiting:
                self._send(blocks.msg_rest())
        self._sync_mode()

    def _map(self, script: Script) -> None:
        self._spots, self._texts = {}, {}
        items = script.sections[0].items if script.sections else ()
        indices = [i for i, item in enumerate(items) if item.kind == ITEM_TEXT]
        texts = [items[i].display or items[i].spoken for i in indices]
        spots = blocks.map_sentences(texts, self.parts)
        for index, text, spot in zip(indices, texts, spots, strict=True):
            self._spots[index], self._texts[index] = spot, text
        for i, item in enumerate(items):
            if item.kind == ITEM_INTRO:
                self._spots[i] = blocks.Spot(0, -1)         # "Four things today, sir.": the first block opens
        self.counts["mapped"] = sum(1 for spot in self._spots.values() if spot is not None)

    def clear(self) -> None:
        """No rundown to show (or the blocks are off): the screen is the lens again."""
        self.parts, self._spots, self._texts = [], {}, {}
        self._reading = False
        self._stop_timers()
        self.put_away("cleared")
        stage = self._stage()
        if stage is not None:
            stage.set_blocks(False, False)
        if self.view is not None:
            self.view.send(blocks.msg_load([]))

    def set_full_text(self, full: bool) -> None:
        self._full_text = bool(full)
        logger.info("Blocks: %s", "full text" if full else "blocks")
        self._sync_mode()

    # ---- the player's signals ------------------------------------------------------------------------------------

    def on_section_started(self, section: int) -> None:
        if not self.parts or not self._views():
            return
        if section == 0:
            self._begin_reading()
        elif self._reading:
            self.rest("later section")
        self._sync_mode()

    def _begin_reading(self) -> None:
        self._stop_timers()
        self._reading = True
        self._hud_waiting = False
        self._timed = False
        self._silent = 0
        self._sequence = False
        self._send_load()
        self._fallback_timer.start(NO_TIMING_AFTER_MS)

    def on_item(self, section: int, item: int) -> None:
        """A sentence is being read (BriefingPlayer.itemChanged)."""
        if section != 0 or not self._reading or not self._views() or item < 0:
            return
        if self._hud_up:
            self._say_hud(section, item)
        if item not in self._spots:
            return
        self._timed = True
        self._fallback_timer.stop()
        spot = self._spots[item]
        if spot is None:
            self._silent += 1
            if self._open < 0 and self._silent >= SILENT_AFTER:
                self._open_part(0)
            return
        self._open_part(spot.part)
        if spot.row >= 0 and spot.row not in self._filled.setdefault(spot.part, set()):
            try:
                known = int(self.app.player.current_item_ms())
            except Exception:  # noqa: BLE001 - no timing: the words' pace
                known = 0
            part = self.parts[spot.part]
            self._fill(part, spot.row, blocks.fill_ms(self._texts.get(item, ""), known))

    def on_state(self, state: str) -> None:
        if not self.parts:
            return
        if state in (FINISHED, IDLE):
            if self._reading:
                self.rest("end" if state == FINISHED else "stop")
        elif state == PLAYING:
            if self._reading and self._views():
                self._amp_timer.start()
                if self._sequence and not self._step_timer.isActive():
                    self._step_timer.start(STEP_MIN_MS)
        elif state == PAUSED:
            self._amp_timer.stop()
            self._step_timer.stop()
        self._sync_mode()

    # ---- opening, filling, resting -------------------------------------------------------------------------------

    def _open_part(self, index: int) -> None:
        if index == self._open or not 0 <= index < len(self.parts):
            return
        if self._open >= 0:
            self._finish_part(self._open)
        self._open = index
        part = self.parts[index]
        self._send(blocks.msg_open(part.id))
        logger.info("Blocks: part %d opened", index + 1)
        if part.amber:                                  # a question waits for the owner: its buttons come in as it opens
            self._send(blocks.msg_acts(part.id))

    def _fill(self, part: blocks.BlockPart, row: int, ms: int) -> None:
        index = self.parts.index(part)
        self._filled.setdefault(index, set()).add(row)
        self._send(blocks.msg_fill(part.id, row, ms))

    def _finish_part(self, index: int) -> None:
        """The part ends: what was not said of it fills quickly and its buttons slide in."""
        part = self.parts[index]
        done = self._filled.setdefault(index, set())
        for row in range(len(part.rows)):
            if row not in done:
                done.add(row)
                self._send(blocks.msg_fill(part.id, row, QUICK_MS))
        self._send(blocks.msg_acts(part.id))

    def rest(self, why: str = "") -> None:
        """Every block whole, with its buttons (the reading ended, was stopped or skipped)."""
        self._stop_timers()
        self._reading = False
        self._hud_waiting = False
        self._open = -1
        if self.parts:
            self._send(blocks.msg_amp(0.0))
            self._send(blocks.msg_rest())
        if self._hud_up:
            self._say_default()
        logger.info("Blocks: at rest%s", f" ({why})" if why else "")

    def _stop_timers(self) -> None:
        for timer in (self._amp_timer, self._fallback_timer, self._step_timer):
            timer.stop()
        self._sequence = False

    # ---- no sentence timing: the parts open in order on a timer ----------------------------------------------------

    def _start_sequence(self) -> None:
        if not self._reading or self._timed or not self._views():
            return
        logger.info("Blocks: no sentence timing; the parts open in order")
        self._sequence = True
        self._seq_at = -1
        self._next_in_sequence()

    def _next_in_sequence(self) -> None:
        if not self._sequence or not self._reading or not self._views():
            return
        self._seq_at += 1
        if self._seq_at >= len(self.parts):
            self._sequence = False                  # the player's end puts them at rest
            return
        self._open_part(self._seq_at)
        part = self.parts[self._seq_at]
        for row in range(len(part.rows)):
            self._filled.setdefault(self._seq_at, set()).add(row)
            self._send(blocks.msg_fill(part.id, row, STEP_PER_ROW_MS))
        self._step_timer.start(max(STEP_MIN_MS, STEP_PER_ROW_MS * len(part.rows) + 600))

    # ---- the voice's level -------------------------------------------------------------------------------------------

    def _level(self) -> float:
        """Jarvis's voice now, 0..1 (-1: not timed: the page plays its own pulse)."""
        player = self.app.player
        try:
            segment = player.current_segment()
            position = int(player.position_ms())
        except Exception:  # noqa: BLE001 - unknown: the page's own pulse
            return -1.0
        if segment is None or position < 0:
            return -1.0
        cached = self._timeline_for
        if cached is None or cached[0] != id(segment):
            timeline = voice_fx.VoiceTimeline(words=segment.words, duration_ms=segment.duration_ms,
                                              envelope=segment.envelope)
            cached = self._timeline_for = (id(segment), timeline)
        timeline = cached[1]
        if not (timeline.has_words or timeline.has_envelope):
            return -1.0
        return float(voice_fx.level_at(timeline, position))

    def _send_amp(self) -> None:
        if not self._views() or not self._reading or self.app.player.state != PLAYING:
            return
        level = self._level()
        if abs(level - self._last_amp) >= AMP_STEP or (level < 0) != (self._last_amp < 0):
            self._last_amp = level
            self._send(blocks.msg_amp(level))

    # ---- a button of a block --------------------------------------------------------------------------------------------

    def on_act(self, part: str, row: int, act: str, token: str) -> None:
        """A block's button: the same handler and tokens as the board's briefing buttons."""
        self.counts[f"act:{act}"] = self.counts.get(f"act:{act}", 0) + 1
        if act == blocks.ACT_OPEN_WEEK:
            reading = getattr(self.app.window, "reading", None)
            if reading is not None:
                reading.open_day_view()
            if self._hud_up:                            # the owner's click: the window comes back on the Day view
                self.app.desktop.leave_hud()
            return
        logger.info("Blocks: button %s on part %s", act, part)
        self.app.on_briefing_button(blocks.FRAME_PREFIX + part, row, act, token)

    # ---- part B: the column over the desktop ------------------------------------------------------------------------

    def hud_is_up(self) -> bool:
        return self._hud_up

    def _overlay(self) -> Any:
        return getattr(getattr(self.app, "desktop", None), "overlay", None)

    def _avoid(self) -> Any:
        """The HUD's own rect (global) when it shows: the column keeps clear of it on a narrow screen."""
        overlay = self._overlay()
        try:
            return overlay.hud.occupied_rect() if overlay is not None and overlay.is_shown() else None
        except Exception:  # noqa: BLE001 - unknown: the column takes the right edge as it is
            return None

    def _ensure_column(self) -> Any:
        """The window over the desktop with its page, made at the first "pull up my briefing" (None where no page can
        start: no web engine, a test platform without a stand-in)."""
        if self.column is not None:
            return self.column
        overlay = self._overlay()
        native = overlay.native() if overlay is not None else None
        hide = bool(overlay.hides_from_capture()) if overlay is not None else True
        if self._column_factory is not None:
            column = self._column_factory(native, hide)
        else:
            from .blocks_hud import HudColumn

            column = HudColumn(native=native, hide_from_capture=hide)
        view = self._new_view(column)
        if view is None:
            column.deleteLater()
            return None
        column.set_view(view)
        view.set_layout(blocks.LAYOUT_HUD)
        view.ready.connect(lambda: self._on_page_ready(view))
        view.actRequested.connect(self.on_act)
        view.closeRequested.connect(self.close_hud)
        view.sizeRequested.connect(column.fit)
        view.unavailable.connect(self._on_hud_unavailable)
        column.closeRequested.connect(self.close_hud)
        if overlay is not None:
            overlay.hud.shapeChanged.connect(self._follow_hud)
        self.column, self.hud_view = column, view
        return column

    def show_hud(self) -> bool:
        """The blocks as a column over the desktop (Jarvis on the HUD): True when it is up. False: no rundown blocks, the
        blocks off or no page can start here. The reading is started by the app (the same Play as the BRIEFING tab's)."""
        if not self.parts or not self.enabled:
            return False
        column = self._ensure_column()
        if column is None or not self.hud_view.is_available():      # (a page that fell back for good: none comes again)
            return False
        overlay = self._overlay()
        column.place_on(overlay.hud_screen() if overlay is not None else None, self._avoid())
        column.reset_fit()
        self._hud_up = True
        self._hud_waiting = True
        self._send_load(self.hud_view)
        column.show_column()
        logger.info("Blocks: HUD column up (%d part(s))", len(self.parts))
        return True

    def _follow_hud(self) -> None:
        """The HUD's bar grew or moved: the column keeps clear of it (a narrow screen)."""
        if self._hud_up and self.column is not None:
            overlay = self._overlay()
            self.column.place_on(overlay.hud_screen() if overlay is not None else None, self._avoid())

    def close_hud(self) -> None:
        """The column's Close (or Esc): it goes away and the reading stops."""
        if not self._hud_up:
            return
        self.put_away("closed")
        stop = getattr(self.app, "stop_briefing", None)
        if callable(stop):
            stop()

    def put_away(self, why: str = "") -> None:
        """The column goes away (the reading goes on where it is: the window shows the blocks again)."""
        if not self._hud_up:
            return
        self._hud_up = False
        self._hud_waiting = False
        if self.column is not None:
            self.column.put_away()
        self._say_default()
        logger.info("Blocks: HUD column put away%s", f" ({why})" if why else "")

    def _on_hud_unavailable(self, reason: str) -> None:
        """The column's page can't start on this PC: the column goes and the reading goes on by voice."""
        if self._hud_up:
            self.put_away("no page")

    def _say_hud(self, section: int, item: int) -> None:
        """The HUD's caption line says the sentence being read."""
        say = getattr(getattr(self.app, "desktop", None), "say_caption", None)
        words = getattr(self.app, "_item_text", None)
        if callable(say) and callable(words):
            say(words(section, item))

    def _say_default(self) -> None:
        say = getattr(getattr(self.app, "desktop", None), "say_caption", None)
        if callable(say):
            say("")

    def shutdown(self) -> None:
        self._stop_timers()
        self._hud_up = False
        if self.view is not None:
            self.view.shutdown()
        if self.hud_view is not None:
            self.hud_view.shutdown()
        if self.column is not None:
            self.column.put_away()
            self.column.deleteLater()
            self.column = self.hud_view = None


__all__ = ["BlocksController"]
