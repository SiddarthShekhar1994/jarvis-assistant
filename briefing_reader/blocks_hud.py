"""The briefing blocks over the desktop (PLAN-blocks part B): the window the HUD's column lives in.

``HudColumn`` is one frameless, always-on-top, top-level window docked to the right edge of the work area of the screen the HUD
is on (540 px wide, from near the top to above the taskbar), hosting the same blocks page the BRIEFING screen has
(board.blocks_view.BlocksView, in its "hud" layout: blocks fold to strips as they are read). It is a window of its own, and not a
part of the HUD's window, because the HUD's window is only as big as its bar and chips and sits at the top centre: a second
window can keep the page's size, its web view and its own close control apart from the bar's keyboard handling.

    HudColumn(native=None, hide_from_capture=True, chrome=None)
        view()                       the page's view (None before ``set_view``); ``set_view(view)`` puts it in the window
        place_on(screen, avoid=None) its place on ``screen``'s work area: the right edge, 24 px in, 16 px from the top and the
                                     bottom; below ``avoid`` (the HUD's own rect, global) when the two would overlap on a
                                     narrow screen. Returns the rect (global). ``rect_for(area, avoid)`` is the pure rule.
                                     That rect is the most the window may take: it is only as tall as its content.
        fit(height)                  the page's content height (header and blocks): the window is that tall - at least the
                                     header, at most the place above - with its top fixed, so below the last block the desktop
                                     shows (the page reports it at every change: a block opening, folding, a row filling)
        show_column() / put_away()   show it without the focus (a click on it takes the keyboard, for Esc) / hide it
        closeRequested()             Esc in the window (the page's own Close button and Esc come through the view)
        is_solid()                   the window is drawn solid: no WA_TranslucentBackground, and on a real Windows window no
                                     WS_EX_LAYERED (the same rule as Jarvis's main window, window_chrome.solid_ex_style:
                                     a layered window showed nothing after a graphics driver reset and in Remote Desktop)

The window never asks Windows for a layered (per-pixel alpha) window: the page paints its own near-black backdrop and the
frames' translucent black over it, and a timer looks again now and then while it shows (a flag change makes Qt layer a window
again; ``keep_solid`` takes the layer off). Left out of screenshots and screen sharing exactly as the HUD's windows are
(``[desktop] hide_from_capture``, through the HUD's native seam): the briefing is private. Nothing here logs the blocks' words.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QKeyEvent, QPalette, QScreen
from PySide6.QtWidgets import QVBoxLayout

from . import hud_overlay, window_chrome

logger = logging.getLogger(__name__)

COLUMN_FLAGS = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
WIDTH = 540                 # the mock's column
MIN_WIDTH = 360             # on a narrow screen, never below this
MARGIN_RIGHT = 24
MARGIN_TOP = 16
MARGIN_BOTTOM = 16          # above the taskbar: the work area ends there
MIN_HEIGHT = 300            # the least a place may have (a tiny screen)
MIN_FIT = 84                # the window's least height: the header
GAP = 12                    # under the HUD's bar when the column has to go below it
GROUND = QColor("#02080b")  # the page's own backdrop, painted before the page is up


def _native_windows() -> bool:
    """True only for real Win32 windows (never for the offscreen platform used in tests)."""
    return sys.platform == "win32" and QGuiApplication.platformName() == "windows"


def rect_for(area: QRect, avoid: QRect | None = None) -> QRect:
    """The column's rect in the work area ``area`` (global px): on the right, from the top margin down to the bottom margin;
    below ``avoid`` (the HUD's bar and chips) when they would meet - on a screen narrower than the bar's reach."""
    width = min(WIDTH, max(MIN_WIDTH, area.width() - MARGIN_RIGHT * 2))
    left = area.right() + 1 - MARGIN_RIGHT - width
    top = area.top() + MARGIN_TOP
    bottom = area.bottom() + 1 - MARGIN_BOTTOM
    if avoid is not None and avoid.isValid() and avoid.right() >= left and avoid.left() <= left + width - 1:
        top = max(top, avoid.bottom() + 1 + GAP)
    height = max(MIN_HEIGHT, bottom - top)
    top = max(area.top(), min(top, area.bottom() + 1 - height))
    return QRect(left, top, width, height)


class HudColumn(hud_overlay._OverlayWindow):  # noqa: SLF001 - the HUD's own window base: its flags, its capture rule
    """See the module docs. GUI thread only."""

    closeRequested = Signal()

    def __init__(self, *, native: Any = None, hide_from_capture: bool = True, chrome: Any = None) -> None:
        super().__init__(COLUMN_FLAGS, native, hide_from_capture)
        self.setObjectName("JarvisBlocksColumn")
        # Solid, never layered: the base class makes HUD windows translucent (layered); this one is not.
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setAutoFillBackground(True)
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Window, GROUND)
        self.setPalette(palette)
        self.setAccessibleName("Briefing blocks over the desktop")
        self._view: Any = None
        self._chrome = chrome
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self._screen: QScreen | None = None
        self._room = QRect()                  # the most the window may take (rect_for)
        self._content = 0                     # the page's content height, as it last said
        self._solid_logged = False
        self._solid_timer = QTimer(self)
        self._solid_timer.setInterval(window_chrome.REMOTE_CHECK_MS)
        self._solid_timer.timeout.connect(self.keep_solid)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt override
        """Esc with the focus in the window itself (in the page, the page's own Esc asks the same)."""
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            self.closeRequested.emit()
            return
        super().keyPressEvent(event)

    # ---- the page ------------------------------------------------------------------------------------------------

    def view(self) -> Any:
        return self._view

    def set_view(self, view: Any) -> None:
        self._view = view
        view.setParent(self)
        self._layout.addWidget(view)

    # ---- placing and showing -------------------------------------------------------------------------------------

    def place_on(self, screen: QScreen | None, avoid: QRect | None = None) -> QRect:
        screen = screen if screen is not None else QGuiApplication.primaryScreen()
        self._screen = screen
        return self.place_in(screen.availableGeometry(), avoid)

    def place_in(self, area: QRect, avoid: QRect | None = None) -> QRect:
        """As ``place_on``, in the work area ``area`` (global px)."""
        self._room = rect_for(area, avoid)
        return self._apply()

    def fit(self, height: int) -> QRect:
        """The window as tall as the page's content (``height``, px), within the room it has."""
        self._content = max(0, int(height))
        return self._apply()

    def reset_fit(self) -> None:
        """A fresh page: only the header until it says what it holds."""
        self._content = 0
        self._apply()

    def _apply(self) -> QRect:
        room = self._room
        if not room.isValid():
            return self.geometry()
        height = max(MIN_FIT, min(self._content, room.height()))
        rect = QRect(room.x(), room.y(), room.width(), height)
        if rect != self.geometry():
            self.setGeometry(rect)
        return rect

    def show_column(self) -> None:
        self.show_quietly()
        self.keep_solid()
        if _native_windows() and not self._solid_timer.isActive():
            self._solid_timer.start()

    def put_away(self) -> None:
        self._solid_timer.stop()
        self.hide()

    # ---- drawn solid ---------------------------------------------------------------------------------------------

    def keep_solid(self) -> bool:
        """The native window is not layered (window_chrome.solid_ex_style): a change of flag can make Qt layer it again.
        True when its style changed. Real Windows windows only; never raises."""
        if not self.isVisible() or not self.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
            return False
        chrome = self._chrome
        if chrome is None:
            if not _native_windows():
                return False
            chrome = self._chrome = window_chrome.NativeChrome(self)
        try:
            changed = bool(chrome.keep_solid(int(self.winId())))
        except Exception as exc:  # noqa: BLE001 - the window stays as Qt has it
            logger.debug("Blocks: the HUD column was not drawn solid (%s)", type(exc).__name__)
            return False
        if changed and not self._solid_logged:
            self._solid_logged = True
            logger.info("Blocks: HUD column drawn solid")
        return changed

    def is_solid(self) -> bool:
        """No per-pixel alpha: not WA_TranslucentBackground, and the native window's extended style has no WS_EX_LAYERED
        (only asked on a real Windows window)."""
        if self.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground):
            return False
        if _native_windows() and self.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
            try:
                api = window_chrome.Win32()
                return not api.ex_style(int(self.winId())) & window_chrome.WS_EX_LAYERED
            except Exception:  # noqa: BLE001 - unknown: not claimed
                return False
        return True


__all__ = ["COLUMN_FLAGS", "GROUND", "HudColumn", "WIDTH", "rect_for"]
