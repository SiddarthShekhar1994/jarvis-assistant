"""Jarvis on your desktop: the HUD's windows (SPEC section 8.1; Phase 1, part 3; DesktopB.dc.html, Switch.dc.html).

Qt only. Nothing here reads, opens or changes anything outside Jarvis, and nothing here switches: the app (a later
part) shows and hides these windows and answers their signals. Separate top-level windows by job, never one big
partly click-through window; each is ``Tool | FramelessWindowHint | WindowStaysOnTopHint | WindowDoesNotAcceptFocus``
with ``WA_TranslucentBackground`` and ``WA_ShowWithoutActivating`` (states_view.TOAST_FLAGS): no taskbar button,
never the focus. Their margins are fully transparent, so clicks there reach the desktop (no setMask); every fill is
opaque (``field`` / ``tile``, never a blur), and no window that takes clicks paints a glow or a shadow (any alpha
above 0 catches clicks): the glows live in the DecorLayer - the prototypes' outer shadows and cyan glows of the bar,
the chips and the cards (``Glow``) as well as the brackets and tethers.

``HudWindow``
    The orb (``OrbWidget(ORB_PX)``: the compact level of detail in a 104 px widget, no ground, never resized per
    frame; while Home is the canvas, the canvas orb's flat JARVIS badge in the same box - orb.set_badge_form) over the left end of the command bar, a 760 px bar centred in the work area 16 px from its top
    (Switch.dc.html ``.hud``): the 44 px input row (a second ``hud.CommandBar`` in its HUD look: the chevron, "Ask
    Jarvis", the HUD key's keycaps - none while no key can work), Jarvis's caption line with the orb's state word, a
    hairline and "Bring Jarvis back"; under the bar the chips: "Briefing ready" (cyan), "N need your OK" (amber;
    ui.needs_ok_chip's words) and REC with a coral dot and the time (tabular figures: its width holds while the
    seconds tick); P2.4: "Timer \u00b7 ends 10:32 AM" (cyan, static) while a Jarvis timer runs. The caption wraps
    as the prototype's ``.bcap`` does, to at most ``CAPTION_LINES`` lines - the bar and the window grow with it, the
    chips move down - and only past that it is cut with an ellipsis, its whole text the tooltip
    (``WA_AlwaysShowToolTips``: the HUD is never the active window). ``place_on(screen)`` /
    ``place_in(area)``, ``area()``; ``set_caption(text)``; ``set_look(base, muted=, offline=, word=)`` (the orb and the
    state word); ``set_briefing_ready(bool)``, ``set_pending(count)``, ``set_recording(elapsed, warning="")``,
    ``set_timer(text)`` (a chip whose words did not change is not repainted); ``chip_texts()``. The new look (part
    5a): the amber chips lead with the drawn diamond instead of a dot, and ``set_board(count)`` shows "9 on the board"
    (``CHIP_BOARD``, after the amber chip, the board's glyph) while the board holds frames. P2.5: under the chips
    the instant row (``set_instant(items, dnd=, undo_all=)``, ``instant_texts()``; ``instant``, ``dnd_chip``,
    ``undo_all``): one cyan ``InstantChip`` per kind of change done at once - what it did and its NoFocus Undo link
    (``instantUndo(key)``) -, "Do Not Disturb - Turn on" while focus mode runs (``dndClicked``: Windows' own switch)
    and "Undo all" (``undoAllClicked``); it adds a row (or wraps) only while it shows, its chips fly with the others
    and have their glows in the layer; ``bar_rect()``,
    ``orb_center()``, ``occupied_rect()`` (global); ``glows()`` (the bar's and the chips' ``Glow``, global);
    ``cut_texts()`` (words cut or crowded: none at the sizes it is built for). Signals ``bringBackClicked()``,
    ``chipClicked(key)`` (``CHIP_BRIEFING``, ``CHIP_APPROVALS``, ``CHIP_REC``, ``CHIP_TIMER``), ``shapeChanged()`` (the
    window, the bar or a chip moved or changed size) and ``keyboardChanged(bool)``; the bar's own signals are on
    ``bar``. The bar's status (an answer, a question, a problem, what Jarvis is doing - as Home's thinking line, without
    its seconds) shows in the caption line without its technical readouts. The bar's keyboard (SPEC 8.3, P1.6): while
    idle the window keeps ``WindowDoesNotAcceptFocus``; ``take_keyboard()`` (the HUD key, through the app) or a click in
    the input remembers the window that has the keyboard, drops the flag on the NATIVE window (QWindow.setFlag; never
    QWidget.setWindowFlag, which recreates and hides it), activates it through the seam (never a synthetic key) and
    focuses the input - its outline lit; Enter, or Esc in an empty bar, gives the keyboard back (``give_back_keyboard``:
    the flag back, the remembered window activated again); Esc with text clears it and Esc while a request runs cancels
    it (CommandBar's own); the owner going to another window, or the HUD hiding, gives it back with nothing activated;
    ``holds_keyboard()``. Its
    paint is one cached pixmap (the panel, the hairlines, the orb's dark disc): an orb frame repaints 104 px of it.
    ``flight_pictures(dpr)``: the panel and what is in the bar as pictures of the whole window, and the chips' - the
    switch flies them in and out (alive.WindowFlight), also while the window is hidden.

``ResultCard``
    A result floating beside the thing it is about (DesktopB ``.glass``): the kicker with its dot, the title, a meta
    line, a row of buttons (NoFocus; a click emits ``buttonClicked(key)``; ``CardButton.right`` ones sit at the row's
    right end, as DesktopB puts the commit after "Not now") with a mono tag at its right ("2 OTHER MATCHES"), the
    items it offers (``CardRow``: a name over a meta line with a NoFocus link-style button - "Open this instead" -
    emitting the row's key; ``row_buttons()``) and a note - last, or with ``note_first`` right under the meta (what
    happened, before the actions: "Opened LING essay draft.docx in Word. Nothing else changed."). The card never
    takes the focus. ``set_content(CardContent)``; tones ``TONE_CYAN`` (Jarvis points at something), ``TONE_AMBER``
    (a decision waits), ``TONE_DONE``. ``place_beside(target, area=None, avoid=())`` puts it beside a global rect,
    never over it and clear of ``avoid`` (the HUD), kept inside the work area (ui._keep_on_screen's rule);
    ``cut_texts()``; ``glow()`` (its ``Glow``, global); ``shapeChanged()`` when it moves, changes size or tone.

``DesktopCard``
    P2.3: a NEEDS YOUR OK card of file steps beside the folder it is about (DesktopB's tidy card, 456 px): a
    ResultCard - its flags, its placing, its shadow in the layer - with one row per item: a tick box while it waits
    (``_TickBox``, NoFocus, a click toggles it: ``tickToggled(number, ticked)``), then each row's mark as the batch
    goes (done, on its way, not done, left unticked, can't go), its name and where it goes ("-> Documents > Uni >
    LING"), its flags in mono caps and a line of words under it; the note; the buttons (``DeskButton``: Not now, the
    commit - disabled while nothing is ticked -, Stop) and the stamp's Undo link with its note. Tones amber (a
    decision waits), cyan (Jarvis is at it), done (mint) and ``TONE_CORAL`` (failed or refused). ``set_desk(
    DeskContent)``, ``desk()``, ``ticks()``, ``buttons()``; ``HudOverlay.new_desk_card()``.

``PlanPanel``, ``PanelButtons``, ``TaskCard``
    A task's feed (the agent, part A3; made only while a task needs them, by agent_feed.TaskFeed). The panel under the
    bar on the left: click-through (``DECOR_FLAGS``: a window by job, never a partly click-through one), its header, the
    plan's rows and Jarvis's own activity line; ``set_panel(PanelContent)``, ``set_head(text)`` (the clock's tick
    repaints only the header), ``set_limits(width, max_height)``, at most about ``PANEL_MAX_ROWS`` rows and "+N more".
    ``PanelButtons``: the one small window over its header that takes clicks, Stop and Show, never the focus.
    ``TaskCard``: a ResultCard (its flags, its shadow in the layer, never the focus) with plain text that wraps anywhere
    and scrolls when it must, a task's outputs each with its two links, a note and its buttons;
    ``set_task(TaskContent)``. Its words are never read as HTML. ``HudOverlay.feed_panel()``, ``set_feed_shown(bool)``,
    ``place_feed(watch, card)``, ``new_task_card()``,
    ``adopt_card(card)``.

``DecorLayer``
    One per QScreen, sized to its geometry, also ``WindowTransparentForInput``: the outer shadows and glows under the
    interactive windows (``Glow``: Switch.dc.html's box-shadows of the bar, the chips and the cards - painted once per
    size into a cached sprite), the cyan or amber brackets (all four corners, a tag on the top edge), tethers (a
    dashed line with a dot at each end and a mono label) and the amber in-control edge glow, from global ``Glow`` /
    ``Bracket`` / ``Tether`` items (an item over two screens is drawn on each). Static: it repaints only when its
    items change - only where a shadow moved, when only shadows did - and has no timer; with nothing to draw it stays
    hidden.

``HudOverlay``
    The set: the HUD window, the cards and one DecorLayer per screen (screens coming and going follow; a work area
    that changes moves the HUD with it). ``show_on(screen)`` (``screen_for(window)``: the screen the Jarvis window is
    on) / ``hide()`` / ``is_shown()`` / ``hud_screen()``; ``new_card()``, ``show_card(card, target)`` (clear of the
    bar and the chips), ``remove_card(card)``, ``cards()``; ``set_decor(brackets, tethers, glow=False)``;
    ``layers()``; ``windows()``; ``set_neighbours(toast=, rec_pill=)`` and ``restack()``: bottom to top the
    DecorLayers, the RecPill, the cards, the Toast, the HUD window - nothing of Jarvis's is ever over the bar; while
    the HUD shows, the layer under it shows its shadows and glows (they follow the bar, the chips and the cards: a
    caption growing, a chip coming or going, a card placed) and the meetings RecPill (top centre, where the bar is)
    is held hidden (``RecPill.set_held``: REC is a chip here) and it comes back when the HUD hides;
    ``stack_order()``; ``shutdown()``. The switch (alive.WindowFlight; desktop_ui): ``prepare(screen)`` as it flies
    in (placed, still hidden, the pill held already), ``hide(release=False)`` as it flies out (the pill held until
    ``release()``: the window is back), ``reach()`` (the most it covers, with its shadows), ``flight_scene()`` (the
    pictures the flight shows: alive.HudScene) and ``hides_from_capture()``. ``create(config, native=None)`` is None
    while [desktop] is off: no HUD window then exists at all.

Capture, stacking and the bar's keyboard go through a small seam, ``HudNative`` (``exclude_from_capture(hwnd)``:
SetWindowDisplayAffinity WDA_EXCLUDEFROMCAPTURE on every HUD window when [desktop] hide_from_capture is on, once per
native window; ``stack(hwnds)``: SetWindowPos HWND_TOPMOST with SWP_NOACTIVATE, bottom to top - never a raise or an
activation; ``foreground()``: GetForegroundWindow, none for Jarvis's own; ``activate(hwnd)`` and
``restore_foreground(hwnd)``: SetForegroundWindow attached to the foreground window's input, never a synthetic key -
only for the bar's keyboard, on the HUD key or the owner's click). ``default_native()`` is ``Win32Native`` only on the
real Windows platform outside the tests (the desktop test guard), else ``NoNative``, which makes no OS call; tests pass
their own fake. Logs carry statuses and error numbers only - never what is typed.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any, Protocol

import shiboken6
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QRegion,
    QScreen,
    QTextLayout,
    QTextOption,
)
from PySide6.QtWidgets import QAbstractButton, QApplication, QFrame, QScrollArea, QScrollBar, QSizePolicy, QWidget

from . import alive, holo, hud, offer_view, settings_view
from . import orb as orb_mod
from .desktop import backend as desktop_backend
from .home import thinking_line
from .hotkey import describe_combo

logger = logging.getLogger(__name__)

HUD_FLAGS = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
             | Qt.WindowType.WindowDoesNotAcceptFocus)
DECOR_FLAGS = HUD_FLAGS | Qt.WindowType.WindowTransparentForInput

# The HUD window's layout (logical px; Switch.dc.html .hud, .bar, .qrow, .crow, .chips).
BAR_WIDTH = 760                # the bar, centred in the work area
MIN_BAR_WIDTH = 480            # ... narrower on a small screen, never below this
BAR_TOP = 16                   # from the top of the work area
BAR_RADIUS = 16
ROW_HEIGHT = 44                # the input row
CAPTION_LINE = 20              # one line of the caption (.bcap: Sora 14 light, line-height 1.4)
CAPTION_LINES = 3              # it wraps to at most this many lines (the bar grows with it), cut only past that
CAPTION_PAD = 7                # above and below the caption's lines
CAPTION_HEIGHT = 1 + CAPTION_PAD + CAPTION_LINE + CAPTION_PAD      # one line: a hairline, 7 px, 20 px, 7 px
BAR_HEIGHT = 1 + ROW_HEIGHT + CAPTION_HEIGHT + 1                     # with one caption line
ORB_PX = 92
ORB_SIDE = orb_mod.widget_side(ORB_PX)      # 104: the orb's widget (its halo overflows the 92 px box)
ORB_LEFT = ORB_SIDE // 2 + 2                # the bar starts here in the window: the orb's centre is 2 px left of it
ORB_DROP = 36                               # the orb's centre below the bar's top edge
ORB_PAD = 62                                # the bar's content starts this far in (room for the orb)
SIDE_PAD = 10                               # the bar's right padding before the hairline
RIGHT_MARGIN = 2
CHIP_GAP = 10                               # under the bar, and between chips
CHIP_HEIGHT = 36
SCREEN_MARGIN = 16                          # the least room beside the HUD on a narrow screen
WINDOW_HEIGHT = BAR_TOP + BAR_HEIGHT + CHIP_GAP + CHIP_HEIGHT + 2          # with one caption line
BACK_GAP = 12                               # around the hairline before "Bring Jarvis back" (.back's margins)
_ORB_DISC = 62.2                            # the dark disc's gradient radius (CSS farthest-corner of an 88 px box)
_BAR_LINE = holo.alpha(holo.HOLO, 0.38)
_BAR_HAIRLINE = holo.alpha(holo.HOLO, 0.16)
_BAR_SHINE = holo.alpha(holo.HOLO_HI, 0.12)
# The canvas look (canvas part 4): the bar, the chips and the buttons in the canvas frame style - square, opaque (a
# window that takes clicks never paints alpha), the frames' bright edge with the inner glow, corner ticks; amber only
# for what waits on the owner. Their outer glows (the DecorLayer's) go square with them.
_CANVAS_FILL = QColor(3, 10, 13)            # board.css --tile, opaque
_CANVAS_FILL_AMBER = QColor(14, 9, 3)       # --tile-amber
_CANVAS_FILL_ALERT = QColor(17, 6, 5)       # --tile-alert
_CANVAS_CHIP_EDGE = QColor(175, 240, 255, 178)
_CANVAS_HAIRLINE = QColor(143, 235, 255, 46)


def shape_radius(radius: float) -> float:
    """A HUD shape's corner: as designed, or the canvas's square corner while Home is the canvas."""
    return holo.CANVAS_RADIUS if holo.canvas_look() else radius


def paint_card_frame(painter: QPainter, rect: QRectF, fill: Any, border: Any, ink: Any, tone: str, *,
                     scan: bool = True, brackets: bool = True) -> None:
    """A result card's frame (canvas part 5A): the hologram's rounded tile - its fill, scan lines, outline and brackets
    - or, while Home is the canvas, a square canvas frame in the page's frame style: opaque (a window that takes clicks
    never paints alpha), the frames' edge with the inner glow and corner ticks; amber only for what waits, coral for
    what failed (their two ticks), the done green as a quiet edge."""
    if holo.canvas_look():
        amber, coral, done = tone == TONE_AMBER, tone == TONE_CORAL, tone == TONE_DONE
        base = _CANVAS_FILL_AMBER if amber else _CANVAS_FILL_ALERT if coral else _CANVAS_FILL
        glow = holo.CANVAS_GLOW_AMBER if amber else (255, 107, 94) if coral else holo.CANVAS_GLOW
        edge = (QColor(holo.CANVAS_AMBER) if amber else holo.alpha(holo.ALERT, 0.75) if coral
                else holo.alpha(holo.OK, 0.5) if done else holo.CANVAS_EDGE)
        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.fillRect(rect, base)
            holo.paint_canvas_glow(painter, rect.adjusted(1, 1, -1, -1), glow, 0.4 if done else 1.0)
            painter.setPen(QPen(edge, 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))
            if brackets and not done:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                if amber or coral:
                    holo.paint_canvas_ticks(painter, rect, QColor(holo.CANVAS_AMBER_HI if amber else holo.ALERT_HI),
                                            holo.BRACKETS_DIAGONAL)
                else:
                    holo.paint_canvas_ticks(painter, rect, QColor(255, 255, 255, 150))
        finally:
            painter.restore()
        return
    path = QPainterPath()
    path.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), CARD_RADIUS, CARD_RADIUS)
    painter.fillPath(path, QColor(fill))
    if scan:
        painter.save()
        painter.setClipPath(path)
        painter.fillRect(rect, holo.scan_brush(holo.SCAN_AMBER if tone == TONE_AMBER else holo.SCAN))
        painter.restore()
    painter.setPen(QPen(border, 1.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)
    if brackets:
        holo.paint_brackets(painter, rect, ink, leg=CARD_BRACKET, radius=CARD_RADIUS, width=2.0)

# The chips (under the bar) and the button beside it.
CHIP_BRIEFING = "briefing"
CHIP_APPROVALS = "approvals"
CHIP_BOARD = "board"                        # the new look: "9 on the board" while the board holds frames
CHIP_REC = "rec"
CHIP_KEYS = (CHIP_BRIEFING, CHIP_APPROVALS, CHIP_REC)
CHIP_TIMER = "timer"                        # P2.4: while a Jarvis timer runs (after the others; P2.5's row follows)
CHIP_DND = "dnd"                            # P2.5: "Do Not Disturb - Turn on" while focus mode runs (Windows' switch)
CHIP_WAKE = "wake"                          # "Hey Jarvis" (wake_ui) while it is on: read only, after the timer's
CHIP_WAKE_PAUSED, CHIP_WAKE_PROBLEM = "wake_paused", "wake_problem"     # ... its dim and amber looks
WAKE_CHIP_TEXTS = {"listening": "Hey Jarvis", "paused": "Hey Jarvis · paused",
                   "problem": "Hey Jarvis · can't hear you"}
# P2.5: the instant row's chips, one per kind of change done at once, in this order (desktop.pcctl.INSTANT_KINDS).
INSTANT_KEYS = ("focus", "music", "volume", "timers", "shots")
UNDO_TEXT = "Undo"
UNDO_ALL_TEXT = "Undo all"
BRIEFING_READY_TEXT = "Briefing ready"
BRING_BACK_TEXT = "Bring Jarvis back"
_AMBER_CHEVRON = "#C9A46A"

# Tones of the cards, brackets and tethers.
TONE_CYAN = "cyan"             # Jarvis points at something (a result, the window he opened)
TONE_AMBER = "amber"           # a decision waits; in control (Phase 3)
TONE_DONE = "done"
TONES = (TONE_CYAN, TONE_AMBER, TONE_DONE)
_TONE_INK = {TONE_CYAN: holo.HOLO, TONE_AMBER: holo.AMBER, TONE_DONE: holo.OK}

# The result card (DesktopB .glass).
CARD_WIDTH = 400
CARD_RADIUS = 12
CARD_PAD = (16, 18)            # vertical, horizontal
CARD_GAP = 24                  # between the card and the thing it is about
CARD_MARGIN = 16               # the least room between a card and the work area's edge (when there is room)
CARD_BRACKET = 14
_CARD_LOOKS = {   # fill, border
    TONE_CYAN: (holo.TILE, holo.alpha(holo.HOLO, 0.38)),
    TONE_AMBER: (holo.TILE_AMBER, holo.alpha(holo.AMBER, 0.60)),
    TONE_DONE: (holo.TILE_OK, holo.alpha(holo.OK, 0.50)),
}

# The decor (DesktopB .brk, .btag, .tsvg, .sglow).
BRACKET_LEG = 20
BRACKET_LEG_SMALL = 10
GLOW_DEPTH = 70

# The outer shadows and glows under the interactive windows (Switch.dc.html box-shadow: .hchip :182, .bar :197,
# .glass :248): per look the dark drop shadow (y offset px, blur px, alpha of black), per look and tone the glow (blur
# px, alpha of the tone's ink; no offset). A blur of b px is a Gaussian of sigma b / 2, as in CSS.
GLOW_BAR = "bar"
GLOW_CHIP = "chip"
GLOW_CARD = "card"
_GLOW_DARK = {GLOW_BAR: (10, 40, 0.45), GLOW_CHIP: (6, 22, 0.35), GLOW_CARD: (18, 48, 0.45)}
_GLOW_TINT = {(GLOW_BAR, TONE_CYAN): (24, 0.10), (GLOW_CHIP, TONE_CYAN): (16, 0.12),
              (GLOW_CHIP, TONE_AMBER): (16, 0.16), (GLOW_CARD, TONE_CYAN): (22, 0.10),
              (GLOW_CARD, TONE_AMBER): (26, 0.16)}

WDA_EXCLUDEFROMCAPTURE = 0x11
_HWND_TOPMOST = -1
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_SWP_NOOWNERZORDER = 0x0200


def board_text(count: int) -> str:
    """The board's chip: "9 on the board" (DESIGN-SPEC 3.6)."""
    return f"{max(0, int(count))} on the board"


def needs_ok_text(count: int) -> str:
    """The amber chip: "1 needs your OK" / "3 need your OK" (ui.needs_ok_chip's words; ui is not imported here)."""
    return f"{count} needs your OK" if count == 1 else f"{count} need your OK"


def rec_text(elapsed: str) -> str:
    return f"REC {elapsed}"


def caption_height(lines: int) -> int:
    """The caption line's height with ``lines`` lines of text (a hairline, 7 px, 20 px a line, 7 px)."""
    return 1 + CAPTION_PAD + CAPTION_LINE * max(1, min(CAPTION_LINES, int(lines))) + CAPTION_PAD


def hud_key_caps(label: str) -> list[str]:
    """"Ctrl+Alt+H" (or "ctrl+alt+h") -> ["CTRL", "ALT", "H"]; "" -> []."""
    text = describe_combo(label) if label else ""
    return [part.upper() for part in text.split("+") if part]


def screen_area(point: QPoint) -> QRect:
    """The work area of the screen at ``point`` (the primary screen's when none is there)."""
    screen = QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()
    return screen.availableGeometry() if screen is not None else QRect()


def screen_for(widget: QWidget | None) -> QScreen | None:
    """The screen ``widget`` (the Jarvis window) is on - the one under its centre, else its own - or the primary
    screen; the HUD shows there (``HudOverlay.show_on``). A hidden window still has its last place."""
    if widget is not None and shiboken6.isValid(widget):
        screen = QGuiApplication.screenAt(widget.frameGeometry().center()) or widget.screen()
        if screen is not None:
            return screen
    return QGuiApplication.primaryScreen()

# --------------------------------------------------------------------------
# The OS seam: capture exclusion and stacking
# --------------------------------------------------------------------------


class HudNative(Protocol):
    def exclude_from_capture(self, hwnd: int) -> bool:
        """Leave the window out of screenshots, recordings and screen sharing; True when Windows agreed."""

    def stack(self, hwnds: Sequence[int]) -> None:
        """Put the windows at the top of the always-on-top band in this order (the last on top), never activating."""

    def foreground(self) -> int:
        """The window that has the keyboard now (GetForegroundWindow); 0 for none, or for one of Jarvis's own."""

    def activate(self, hwnd: int) -> bool:
        """Bring the window to the foreground so it takes the keyboard (the HUD key or a click in the bar): attached
        to the foreground window's input, never a synthetic key press. True when Windows agreed."""

    def restore_foreground(self, hwnd: int) -> bool:
        """Give the keyboard back to ``hwnd`` (the window that had it before) if it is still a window that shows,
        never with a synthetic key press. True when Windows agreed."""


class NoNative:
    """Offscreen and in the tests: no OS call at all."""

    def exclude_from_capture(self, hwnd: int) -> bool:
        return False

    def stack(self, hwnds: Sequence[int]) -> None:
        return None

    def foreground(self) -> int:
        return 0

    def activate(self, hwnd: int) -> bool:
        return False

    def restore_foreground(self, hwnd: int) -> bool:
        return False


class Win32Native:
    """user32's SetWindowDisplayAffinity and SetWindowPos (ctypes), and for the bar's keyboard GetForegroundWindow and
    an attached SetForegroundWindow (never keybd_event). Refused while the desktop test guard is on."""

    def __init__(self) -> None:
        if desktop_backend.real_backend_blocked():
            raise RuntimeError("the HUD's OS calls are off while the tests run")
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, wintypes.UINT]
        user32.SetWindowPos.restype = wintypes.BOOL
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        user32.AttachThreadInput.restype = wintypes.BOOL
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.BringWindowToTop.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.IsWindow.argtypes = [wintypes.HWND]
        user32.IsWindow.restype = wintypes.BOOL
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        kernel32.GetCurrentThreadId.argtypes = []
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        kernel32.GetCurrentProcessId.argtypes = []
        kernel32.GetCurrentProcessId.restype = wintypes.DWORD
        self._user32 = user32
        self._kernel32 = kernel32
        self._dword = wintypes.DWORD
        self._byref = ctypes.byref
        self._last_error = ctypes.get_last_error
        self._topmost = wintypes.HWND(_HWND_TOPMOST)

    def exclude_from_capture(self, hwnd: int) -> bool:
        if self._user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE):
            return True
        logger.info("HUD: capture exclusion refused (winerror %d)", self._last_error())
        return False

    def stack(self, hwnds: Sequence[int]) -> None:
        flags = _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE | _SWP_NOOWNERZORDER
        for hwnd in hwnds:
            if not self._user32.SetWindowPos(hwnd, self._topmost, 0, 0, 0, 0, flags):
                logger.debug("HUD: stacking refused (winerror %d)", self._last_error())

    def foreground(self) -> int:
        hwnd = int(self._user32.GetForegroundWindow() or 0)
        if not hwnd:
            return 0
        pid = self._dword(0)
        self._user32.GetWindowThreadProcessId(hwnd, self._byref(pid))
        return 0 if int(pid.value) == int(self._kernel32.GetCurrentProcessId()) else hwnd

    def activate(self, hwnd: int) -> bool:
        return self._bring(int(hwnd))

    def restore_foreground(self, hwnd: int) -> bool:
        hwnd = int(hwnd)
        if not hwnd or not self._user32.IsWindow(hwnd) or not self._user32.IsWindowVisible(hwnd):
            return False
        return self._bring(hwnd)

    def _bring(self, hwnd: int) -> bool:
        """SetForegroundWindow while attached to the foreground thread's input (as ui.bring_forward_on_click): never
        a synthetic Alt."""
        user32 = self._user32
        if int(user32.GetForegroundWindow() or 0) == hwnd:
            return True
        foreground = user32.GetForegroundWindow()
        ours = int(self._kernel32.GetCurrentThreadId())
        theirs = int(user32.GetWindowThreadProcessId(foreground, None)) if foreground else 0
        attached = bool(theirs and theirs != ours and user32.AttachThreadInput(theirs, ours, True))
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(theirs, ours, False)
        done = int(user32.GetForegroundWindow() or 0) == hwnd
        if not done:
            logger.debug("HUD: the foreground did not change (winerror %d)", self._last_error())
        return done


def default_native() -> HudNative:
    """``Win32Native`` on the real Windows platform outside the tests; ``NoNative`` offscreen and in the tests."""
    if QGuiApplication.platformName() != "windows" or desktop_backend.real_backend_blocked():
        return NoNative()
    try:
        return Win32Native()
    except (OSError, AttributeError, RuntimeError) as exc:
        logger.info("HUD: no native window calls (%s)", type(exc).__name__)
        return NoNative()

# --------------------------------------------------------------------------
# The shared window behaviour
# --------------------------------------------------------------------------


class _OverlayWindow(QWidget):
    """A HUD window: the flags, never the focus, capture exclusion once per native window."""

    def __init__(self, flags: Qt.WindowType, native: HudNative | None, hide_from_capture: bool) -> None:
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._native: HudNative = native if native is not None else default_native()
        self._hide_from_capture = bool(hide_from_capture)
        self._excluded = 0           # the native window last left out of capture

    def show_quietly(self) -> None:
        """Show without taking the focus or bringing anything forward (on top by the flag; never a raise)."""
        handle = self.windowHandle()
        if handle is not None:
            handle.setProperty("_q_showWithoutActivating", True)
        self.show()

    def excluded_from_capture(self) -> bool:
        """True while this window's native window is left out of capture (never creates a native window)."""
        return bool(self._excluded) and self._excluded == int(self.internalWinId())

    def showEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        handle = self.windowHandle()
        if handle is not None:
            # Qt's Windows plugin reads this property at each show once the native window exists.
            handle.setProperty("_q_showWithoutActivating", True)
        if self._hide_from_capture:
            hwnd = int(self.winId())
            if hwnd and hwnd != self._excluded and self._native.exclude_from_capture(hwnd):
                self._excluded = hwnd

# --------------------------------------------------------------------------
# The HUD window's parts
# --------------------------------------------------------------------------


class _KeyCaps(QWidget):
    """The HUD key as keycaps after the input (DesktopB / Switch .kbd: mono 9, ink-3, 6 px padding and a 1 px border
    each side, a 2 px bottom edge - the text's advance + 14 wide, 19 high - and the row's 10 px gap between caps)."""

    GAP = 10
    HEIGHT = 19
    CHROME = 14                # the padding and the border on both sides of a cap's text

    def __init__(self, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._keys = hud_key_caps(label)
        self._font = hud.mono_font(9, 500, 0.12)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("+".join(self._keys))

    def keys(self) -> list[str]:
        return list(self._keys)

    def _cap_width(self, key: str) -> float:
        return QFontMetricsF(self._font).horizontalAdvance(key) + self.CHROME

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        if not self._keys:
            return QSize(0, self.HEIGHT)
        width = sum(self._cap_width(key) for key in self._keys) + self.GAP * (len(self._keys) - 1)
        return QSize(math.ceil(width), self.HEIGHT)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return self.sizeHint()

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        if not self._keys:
            return
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setFont(self._font)
            x = 0.0
            canvas = holo.canvas_look()      # canvas part 5A: square caps in the frames' quiet edge
            line = holo.CANVAS_LINE if canvas else holo.alpha(holo.HOLO, 0.28)
            for key in self._keys:
                cap = QRectF(x, 0, self._cap_width(key), self.HEIGHT)
                painter.setPen(QPen(line, 1.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                if canvas:
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
                    painter.drawRect(cap.adjusted(0.5, 0.5, -0.5, -1.5))
                    painter.fillRect(QRectF(cap.left() + 1, cap.bottom() - 2, cap.width() - 2, 1.0), line)
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                else:
                    painter.drawRoundedRect(cap.adjusted(0.5, 0.5, -0.5, -1.5), 5, 5)
                    painter.fillRect(QRectF(cap.left() + 3, cap.bottom() - 2, cap.width() - 6, 1.5),
                                     line)                    # the keycap's 2 px bottom edge
                painter.setPen(QColor(holo.INK_3))
                painter.drawText(cap.adjusted(0, 0, 0, -1), int(Qt.AlignmentFlag.AlignCenter), key)
                x += cap.width() + self.GAP
        finally:
            painter.end()


class _CaptionLine(QWidget):
    """Jarvis's caption (Sora 14 light, 20 px lines) or the bar's status in its tone, wrapped at word boundaries to
    at most CAPTION_LINES lines as the prototype's .bcap wraps (the HUD window gives it the height its lines take) and
    cut with an ellipsis only past that - the whole text is its tooltip -, and at the right the orb's state word with
    its dot, centred on the lines (DesktopB .cap, .status)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._caption = ""
        self._status = ""
        self._status_tone = hud.TONE_IDLE
        self._word = orb_mod.READOUTS[orb_mod.IDLE]
        self._dot = QColor(holo.HOLO)
        self._font = hud.body_font(14, 300)
        self._word_font = holo.font("badge")
        self.setAccessibleName("Jarvis says")

    def set_caption(self, text: str) -> None:
        text = " ".join(str(text or "").split())
        if text != self._caption:
            self._caption = text
            self._sync()

    def set_status(self, text: str, tone: str) -> None:
        text = " ".join(str(text or "").split())
        if (text, tone) != (self._status, self._status_tone):
            self._status, self._status_tone = text, tone
            self._sync()

    def set_word(self, word: str, dot: str | QColor) -> None:
        if (word, QColor(dot)) != (self._word, self._dot):
            self._word, self._dot = word, QColor(dot)
            self.update()

    def text(self) -> str:
        """What the line says now (the bar's status while there is one, else the caption)."""
        return self._status or self._caption

    def word(self) -> str:
        return self._word

    def lines(self, width: float | None = None) -> list[str]:
        """The text as painted in a caption line ``width`` px wide (its own width by default): wrapped at word
        boundaries to at most CAPTION_LINES lines, cut with an ellipsis only where it needs more (or one word is wider
        than the line)."""
        text = self.text()
        if not text:
            return []
        room = self._room(self.width() if width is None else width)
        metrics = QFontMetricsF(self._font)
        return [metrics.elidedText(line, Qt.TextElideMode.ElideRight, room)
                for line in offer_view.wrap_lines(text, self._font, room, CAPTION_LINES)]

    def line_count(self, width: float | None = None) -> int:
        """How many lines the text takes in a caption line ``width`` px wide (at least one)."""
        return max(1, len(self.lines(width)))

    def shown_text(self) -> str:
        """The text as painted, its lines joined: the whole text unless it is cut."""
        return " ".join(self.lines())

    def _room(self, width: float) -> float:
        """The text's width in a caption line ``width`` px wide: up to the state word's dot."""
        return max(0.0, width - self._word_width() - 7 - 3.5 - 6 - 14)

    def _word_width(self) -> float:
        return QFontMetricsF(self._word_font).horizontalAdvance(self._word) + 2

    def _color(self) -> QColor:
        if not self._status:
            return QColor(holo.INK_1)
        return QColor({hud.TONE_WARN: holo.AMBER_TX2, hud.TONE_ERROR: holo.ALERT_TX,
                       hud.TONE_WORKING: holo.INK_2}.get(self._status_tone, holo.INK_1))

    def _sync(self) -> None:
        text = self.text()
        self.setToolTip(hud.plain_tooltip(text) if text else "")
        self.setAccessibleDescription(text)
        self.update()

    def word_rect(self) -> QRectF:
        """Where the state word is painted (at the line's right end, centred on its lines)."""
        width = self._word_width()
        return QRectF(self.width() - width, 0, width, self.height())

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            align = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            word = self.word_rect()
            dot = QPointF(word.left() - 7 - 3.5, self.height() / 2)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(holo.alpha(self._dot, 0.22))
            painter.drawEllipse(dot, 6.0, 6.0)
            painter.setBrush(self._dot)
            painter.drawEllipse(dot, 3.5, 3.5)
            painter.setFont(self._word_font)
            painter.setPen(QColor(holo.INK_3))
            painter.drawText(word, align, self._word)
            painter.setFont(self._font)
            painter.setPen(self._color())
            room = self._room(self.width())
            for index, line in enumerate(self.lines()):
                painter.drawText(QRectF(0, CAPTION_PAD + CAPTION_LINE * index, room, CAPTION_LINE), align, line)
        finally:
            painter.end()


_CHIP_LOOKS = {   # fill, border, hover border, text, dot, chevron
    CHIP_BRIEFING: (holo.TILE, holo.alpha(holo.HOLO, 0.42), QColor(holo.HOLO), holo.INK_1, holo.HOLO, holo.INK_4),
    CHIP_BOARD: (holo.TILE, holo.alpha(holo.HOLO, 0.42), QColor(holo.HOLO), holo.INK_1, holo.HOLO_LO, holo.INK_4),
    # (the amber looks lead with the drawn diamond: _DIAMOND_LOOKS)
    CHIP_APPROVALS: (holo.TILE_AMBER, holo.alpha(holo.AMBER, 0.60), QColor(holo.AMBER), holo.AMBER_TX, holo.AMBER,
                     _AMBER_CHEVRON),
    CHIP_REC: (holo.RAISED, holo.alpha(holo.ALERT, 0.55), QColor(holo.ALERT), holo.INK_1, holo.ALERT, holo.INK_4),
    CHIP_TIMER: (holo.TILE, holo.alpha(holo.HOLO, 0.42), QColor(holo.HOLO), holo.INK_1, holo.HOLO, holo.INK_4),
    CHIP_DND: (holo.TILE, holo.alpha(holo.HOLO, 0.42), QColor(holo.HOLO), holo.INK_1, holo.HOLO, holo.INK_4),
    CHIP_WAKE: (holo.TILE, holo.alpha(holo.HOLO, 0.42), QColor(holo.HOLO), holo.INK_1, holo.HOLO, holo.INK_4),
    CHIP_WAKE_PAUSED: (holo.TILE, holo.alpha(holo.STEEL, 0.40), QColor(holo.STEEL), holo.INK_4, holo.STEEL,
                       holo.INK_4),
    CHIP_WAKE_PROBLEM: (holo.TILE_AMBER, holo.alpha(holo.AMBER, 0.60), QColor(holo.AMBER), holo.AMBER_TX, holo.AMBER,
                        _AMBER_CHEVRON),
}


_DIAMOND_LOOKS = frozenset({CHIP_APPROVALS, CHIP_WAKE_PROBLEM})     # amber: the diamond leads (the new look)


def _canvas_chip_colors(look: str) -> tuple[QColor, QColor, QColor, QColor | None]:
    """(fill, edge, hover edge, corner ticks) of a chip in the canvas look."""
    if look in _DIAMOND_LOOKS:
        return (_CANVAS_FILL_AMBER, holo.alpha(holo.CANVAS_AMBER, 0.8), QColor(holo.CANVAS_AMBER_HI),
                QColor(holo.CANVAS_AMBER_HI))
    if look == CHIP_REC:
        return _CANVAS_FILL_ALERT, holo.alpha(holo.ALERT, 0.7), QColor(holo.ALERT_HI), None
    if look == CHIP_WAKE_PAUSED:
        return _CANVAS_FILL, holo.alpha(holo.STEEL, 0.55), QColor(holo.STEEL), None
    return _CANVAS_FILL, QColor(_CANVAS_CHIP_EDGE), QColor(holo.CANVAS_EDGE_HI), None


class HudChip(QAbstractButton):
    """A chip under the HUD bar (Switch.dc.html .hchip): 36 high, opaque, a dot, the words and a chevron. Static (no
    ping, no blinking dot: only the orb loops; words that did not change repaint nothing); REC's figures are tabular,
    so its width holds while the seconds tick (the window's REC readout does the same). NoFocus, a click emits
    ``clicked`` - but a ``read_only`` one (p2r-8: the timer's "Timer - ends 10:32 AM") is a plain label: the arrow
    cursor, no hover, no chevron, never a click."""

    PAD = 12

    def __init__(self, key: str, parent: QWidget | None = None, *, read_only: bool = False) -> None:
        super().__init__(parent)
        self._key = key if key in _CHIP_LOOKS else CHIP_BRIEFING
        self._look = self._key                       # its colours (the wake chip's change with what it is doing)
        self._read_only = bool(read_only)
        self._hover = False
        self._font = hud.body_font(13, 500)
        if self._key == CHIP_REC:
            try:
                self._font.setFeature(QFont.Tag("tnum"), 1)      # as holo.font does for its tabular roles
            except (AttributeError, TypeError, ValueError):       # Qt before 6.7: proportional figures
                pass
        self.setCursor(Qt.CursorShape.ArrowCursor if self._read_only else Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def key(self) -> str:
        return self._key

    def look(self) -> str:
        return self._look

    def set_look(self, key: str) -> None:
        """Another entry of the chip looks for its colours (the wake chip: listening, paused, a problem)."""
        key = key if key in _CHIP_LOOKS else self._key
        if key != self._look:
            self._look = key
            self.update()

    def read_only(self) -> bool:
        return self._read_only

    def setText(self, text: str) -> None:  # noqa: N802 - Qt override
        if text == self.text():
            return                         # unchanged (a glance that changed nothing): no repaint, no new size
        super().setText(text)
        self.setAccessibleName(text)
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        width = self._chrome() + QFontMetricsF(self._font).horizontalAdvance(self.text())
        return QSize(math.ceil(width), CHIP_HEIGHT)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return self.sizeHint()

    def hitButton(self, pos: QPoint) -> bool:  # noqa: N802 - Qt override
        """A chip that is not showing (a count at 0) never answers a click, nor a read-only one."""
        return not self._read_only and not self.isHidden() and super().hitButton(pos)

    def _chrome(self) -> float:
        """Everything but the words: the padding, the dot and the chevron with their gaps (a read-only chip has no
        chevron)."""
        return self.PAD + 7 + 8 + (0 if self._read_only else 8 + 14) + self.PAD

    def shown_text(self) -> str:
        """The words as painted: cut with an ellipsis only when the chip is narrower than its words."""
        room = max(0.0, self.width() - self._chrome())
        return QFontMetricsF(self._font).elidedText(self.text(), Qt.TextElideMode.ElideRight, room + 0.5)

    def enterEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().enterEvent(event)
        if not self._read_only:
            self._hover = True
            self.update()

    def leaveEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().leaveEvent(event)
        if self._hover:
            self._hover = False
            self.update()

    def hovered(self) -> bool:
        return self._hover

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        fill, border, hover, ink, dot, chevron = _CHIP_LOOKS[self._look]
        ticks = None
        if holo.canvas_look():
            fill, border, hover, ticks = _canvas_chip_colors(self._look)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            radius = shape_radius(rect.height() / 2)
            painter.setPen(QPen(hover if self._hover else border, 1.0))
            painter.setBrush(QColor(fill))
            painter.drawRoundedRect(rect, radius, radius)
            if ticks is not None:                    # what waits: the canvas's two corner ticks
                holo.paint_canvas_ticks(painter, QRectF(self.rect()), ticks, holo.BRACKETS_DIAGONAL, leg=7.0)
            center = QPointF(self.PAD + 3.5, rect.center().y())
            if self._look in _DIAMOND_LOOKS:         # waits on the owner: the drawn diamond (the new look)
                holo.paint_icon(painter, QRectF(center.x() - 5.5, center.y() - 5.5, 11, 11), "diamond", dot)
            elif self._key == CHIP_BOARD:            # the board's glyph
                holo.paint_icon(painter, QRectF(center.x() - 6.5, center.y() - 6.5, 13, 13), "board", dot)
            else:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(holo.alpha(dot, 0.25))
                painter.drawEllipse(center, 6.0, 6.0)
                painter.setBrush(QColor(dot))
                painter.drawEllipse(center, 3.5, 3.5)
            x = self.PAD + 7 + 8
            text = self.shown_text()
            painter.setFont(self._font)
            painter.setPen(QColor(ink))
            width = QFontMetricsF(self._font).horizontalAdvance(text)
            painter.drawText(QRectF(x, 0, width + 2, self.height()),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)
            if not self._read_only:
                holo.paint_icon(painter, QRectF(x + width + 8, rect.center().y() - 7, 14, 14), "chevron",
                                QColor(chevron), stroke=2.0)
        finally:
            painter.end()


def _shown(widget: QWidget) -> bool:
    """The widget and its parent are not hidden (a chip not showing never answers a click)."""
    parent = widget.parentWidget()
    return not widget.isHidden() and (parent is None or not parent.isHidden())


class _ChipLink(QAbstractButton):
    """An instant chip's Undo (P2.5): cyan words at the chip's right end, brighter and underlined under the pointer.
    NoFocus; a click emits ``clicked`` (one not showing never answers)."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._hover = False
        self._font = hud.body_font(13, 500)
        self.setText(text)
        self.setAccessibleName(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return QSize(math.ceil(QFontMetricsF(self._font).horizontalAdvance(self.text())) + 2, CHIP_HEIGHT - 8)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return self.sizeHint()

    def hitButton(self, pos: QPoint) -> bool:  # noqa: N802 - Qt override
        return _shown(self) and super().hitButton(pos)

    def enterEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().enterEvent(event)
        self._hover = True
        self.update()

    def leaveEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().leaveEvent(event)
        self._hover = False
        self.update()

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            font = QFont(self._font)
            font.setUnderline(self._hover or self.isDown())
            painter.setFont(font)
            painter.setPen(QColor(holo.HOLO_HI if (self._hover or self.isDown()) else holo.HOLO))
            painter.drawText(QRectF(self.rect()), int(Qt.AlignmentFlag.AlignCenter), self.text())
        finally:
            painter.end()


class InstantChip(QWidget):
    """P2.5: a chip of the HUD's instant row - what Jarvis changed at once ("Volume - 20%", "Music - paused", "Focus -
    ends 10:30 AM") and its Undo: a NoFocus link at its right end after a hairline (``undoClicked``). Switch.dc.html's
    .hchip in cyan (a dot, the words; static - only the orb loops). The chip itself takes no click and never the
    focus."""

    undoClicked = Signal()
    PAD = 12
    GAP = 10

    def __init__(self, key: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._key = key
        self._text = ""
        self._font = hud.body_font(13, 500)
        self.undo = _ChipLink(UNDO_TEXT, self)
        self.undo.clicked.connect(self.undoClicked)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def key(self) -> str:
        return self._key

    def text(self) -> str:
        return self._text

    def set_text(self, text: str) -> bool:
        """Its words; False when they did not change (nothing repaints, nothing moves)."""
        text = str(text or "")
        if text == self._text:
            return False
        self._text = text
        self.setAccessibleName(text)
        self.undo.setAccessibleName(f"{UNDO_TEXT}: {text}")
        self.updateGeometry()
        self._place_link()
        self.update()
        return True

    def _chrome(self) -> float:
        """Everything but the words: the padding, the dot, the hairline and the Undo with their gaps."""
        return self.PAD + 7 + 8 + self.GAP + 1 + self.GAP + self.undo.sizeHint().width() + self.PAD

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        width = self._chrome() + QFontMetricsF(self._font).horizontalAdvance(self._text)
        return QSize(math.ceil(width), CHIP_HEIGHT)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return self.sizeHint()

    def shown_text(self) -> str:
        """The words as painted: cut with an ellipsis only when the chip is narrower than they are."""
        room = max(0.0, self.width() - self._chrome())
        return QFontMetricsF(self._font).elidedText(self._text, Qt.TextElideMode.ElideRight, room + 0.5)

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        self._place_link()

    def _place_link(self) -> None:
        hint = self.undo.sizeHint()
        self.undo.setGeometry(self.width() - self.PAD - hint.width(), (self.height() - hint.height()) // 2,
                              hint.width(), hint.height())

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            radius = shape_radius(rect.height() / 2)
            canvas = holo.canvas_look()
            painter.setPen(QPen(QColor(_CANVAS_CHIP_EDGE) if canvas else holo.alpha(holo.HOLO, 0.42), 1.0))
            painter.setBrush(_CANVAS_FILL if canvas else QColor(holo.TILE))
            painter.drawRoundedRect(rect, radius, radius)
            center = QPointF(self.PAD + 3.5, rect.center().y())
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(holo.alpha(holo.HOLO, 0.25))
            painter.drawEllipse(center, 6.0, 6.0)
            painter.setBrush(QColor(holo.HOLO))
            painter.drawEllipse(center, 3.5, 3.5)
            x = self.PAD + 7 + 8
            painter.setFont(self._font)
            painter.setPen(QColor(holo.INK_1))
            painter.drawText(QRectF(x, 0, max(0.0, self.width() - self._chrome()) + 2, self.height()),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self.shown_text())
            line = self.undo.x() - self.GAP - 0.5
            painter.setPen(QPen(holo.alpha(holo.HOLO, 0.25), 1.0))
            painter.drawLine(QPointF(line, 10.0), QPointF(line, self.height() - 10.0))
        finally:
            painter.end()


class _UndoAllChip(QAbstractButton):
    """P2.5: "Undo all" at the end of the instant row - a chip with cyan words, brighter under the pointer. NoFocus; a
    click emits ``clicked`` (one not showing never answers)."""

    PAD = 14

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._hover = False
        self._font = hud.body_font(13, 500)
        self.setText(UNDO_ALL_TEXT)
        self.setAccessibleName(UNDO_ALL_TEXT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        width = 2 * self.PAD + QFontMetricsF(self._font).horizontalAdvance(self.text())
        return QSize(math.ceil(width), CHIP_HEIGHT)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return self.sizeHint()

    def hitButton(self, pos: QPoint) -> bool:  # noqa: N802 - Qt override
        return _shown(self) and super().hitButton(pos)

    def shown_text(self) -> str:
        room = max(0.0, self.width() - 2 * self.PAD)
        return QFontMetricsF(self._font).elidedText(self.text(), Qt.TextElideMode.ElideRight, room + 0.5)

    def enterEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().enterEvent(event)
        self._hover = True
        self.update()

    def leaveEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().leaveEvent(event)
        self._hover = False
        self.update()

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        lit = self._hover or self.isDown()
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            radius = shape_radius(rect.height() / 2)
            if holo.canvas_look():
                painter.setPen(QPen(QColor(holo.CANVAS_EDGE_HI) if lit else QColor(_CANVAS_CHIP_EDGE), 1.0))
                painter.setBrush(_CANVAS_FILL)
            else:
                painter.setPen(QPen(QColor(holo.HOLO) if lit else holo.alpha(holo.HOLO, 0.42), 1.0))
                painter.setBrush(QColor(holo.TILE))
            painter.drawRoundedRect(rect, radius, radius)
            painter.setFont(self._font)
            painter.setPen(QColor(holo.HOLO_HI if lit else holo.HOLO))
            painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), self.shown_text())
        finally:
            painter.end()


class _BackButton(QAbstractButton):
    """"Bring Jarvis back" at the bar's right end (Switch.dc.html .back): 38 high, radius 10, the window glyph and
    Sora 13 on a faint cyan fill, brighter on hover and pressed. NoFocus: a click never moves the focus."""

    HEIGHT = 38
    PAD = 14
    ICON = 17
    GAP = 8
    RADIUS = 10

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._hover = False
        self._font = hud.body_font(13, 500)
        self.setText(text)
        self.setAccessibleName(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        width = self.PAD + self.ICON + self.GAP + QFontMetricsF(self._font).horizontalAdvance(self.text()) + self.PAD
        return QSize(math.ceil(width), self.HEIGHT)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return self.sizeHint()

    def enterEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().enterEvent(event)
        self._hover = True
        self.update()

    def leaveEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().leaveEvent(event)
        self._hover = False
        self.update()

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        if self.isDown():
            fill, border = holo.alpha(holo.HOLO, 0.28), QColor(holo.HOLO_HI)
        elif self._hover:
            fill, border = holo.alpha(holo.HOLO, 0.16), QColor(holo.HOLO)
        else:
            fill, border = holo.alpha(holo.HOLO, 0.08), holo.alpha(holo.HOLO, 0.45)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            painter.setPen(QPen(border, 1.0))
            painter.setBrush(fill)
            radius = shape_radius(self.RADIUS)
            painter.drawRoundedRect(rect, radius, radius)
            ink = QColor(holo.INK_1)
            box = QRectF(self.PAD, (self.height() - self.ICON) / 2, self.ICON, self.ICON)
            holo.paint_icon(painter, box, "window", ink, stroke=1.7)
            painter.setFont(self._font)
            painter.setPen(ink)
            x = self.PAD + self.ICON + self.GAP
            painter.drawText(QRectF(x, 0, self.width() - x, self.height()),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self.text())
        finally:
            painter.end()


class HudWindow(_OverlayWindow):
    """The orb, the command bar, the caption line, Bring Jarvis back and the chips; see the module docstring."""

    bringBackClicked = Signal()
    chipClicked = Signal(str)
    shapeChanged = Signal()            # the window, the bar or a shown chip moved or changed size
    keyboardChanged = Signal(bool)     # the bar took the keyboard (True) or gave it back (False; SPEC 8.3)
    instantUndo = Signal(str)          # P2.5: an instant chip's Undo (its key, INSTANT_KEYS)
    undoAllClicked = Signal()          # P2.5: Undo all
    dndClicked = Signal()              # P2.5: "Do Not Disturb - Turn on" (Windows' settings page, the owner's switch)
    tabToCard = Signal()               # p2r-10: Tab in the bar while it has the keyboard: into the newest card

    def __init__(self, *, hud_key: str = "", native: HudNative | None = None, hide_from_capture: bool = True) -> None:
        super().__init__(HUD_FLAGS, native, hide_from_capture)
        self.setObjectName("JarvisHud")
        self.setWindowTitle("Jarvis")
        self.setAccessibleName("Jarvis on your desktop")
        # Never the active window while idle (WindowDoesNotAcceptFocus): Qt shows a tooltip (a cut caption's whole
        # text) only for the active window or one with this attribute.
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        self._bar_width = BAR_WIDTH
        self._caption_lines = 1                             # the caption's lines at the bar's width
        self._area = QRect()                                # the work area it was placed in (none yet)
        self._hairline_x = 0
        self._layout_key: tuple | None = None
        self._shape_key: tuple | None = None
        self._background: QPixmap | None = None
        self._background_key: tuple | None = None
        self._pending = 0
        self._recording = ""
        self._warning = ""
        self._holding = False                               # the bar was given the keyboard and has not given it back
        self._held_active = False                           # ... and this window has been the active one since
        self._remembered = 0                                # the window that had the keyboard before (0: none known)
        self._lent = False                                  # p2r-10: lent to a card for the owner's Tab (kept held)
        self.orb = orb_mod.OrbWidget(ORB_PX, self)          # no ground: the window is translucent
        self.orb.set_badge_form(True)                       # the canvas's flat JARVIS badge while Home is the canvas
        self.keycaps = _KeyCaps(hud_key, self)
        self.bar = hud.CommandBar(self)
        # The keycaps say the HUD key only while one can work (settings_view.effective_hud_key); none, none shown.
        self.bar.set_hud(self.keycaps if self.keycaps.keys() else None)
        self.keycaps.setVisible(bool(self.keycaps.keys()))
        self.caption = _CaptionLine(self)
        self.back_button = _BackButton(BRING_BACK_TEXT, self)
        self.back_button.clicked.connect(self.bringBackClicked)
        self.chips: dict[str, HudChip] = {}
        for key in (CHIP_BRIEFING, CHIP_APPROVALS, CHIP_BOARD, CHIP_REC, CHIP_TIMER):    # left to right
            chip = HudChip(key, self, read_only=key == CHIP_TIMER)     # p2r-8: the timer's chip only says when
            chip.hide()
            if not chip.read_only():
                chip.clicked.connect(partial(self.chipClicked.emit, key))
            self.chips[key] = chip
        self.chips[CHIP_BRIEFING].setText(BRIEFING_READY_TEXT)
        wake_chip = HudChip(CHIP_WAKE, self, read_only=True)     # "Hey Jarvis" while it is on (set_wake)
        wake_chip.hide()
        self.chips[CHIP_WAKE] = wake_chip
        # P2.5: the instant row under the chips - one chip per kind of change done at once (each with its Undo), Do
        # Not Disturb's opener while focus mode runs and Undo all; none of them shows until there is one.
        self.instant: dict[str, InstantChip] = {}
        for key in INSTANT_KEYS:
            instant = InstantChip(key, self)
            instant.hide()
            instant.undoClicked.connect(partial(self.instantUndo.emit, key))
            self.instant[key] = instant
        self.dnd_chip = HudChip(CHIP_DND, self)
        self.dnd_chip.hide()
        self.dnd_chip.clicked.connect(self.dndClicked)
        self.undo_all = _UndoAllChip(self)
        self.undo_all.hide()
        self.undo_all.clicked.connect(self.undoAllClicked)
        self._instant_order: list[QWidget] = [self.instant[INSTANT_KEYS[0]], self.dnd_chip,
                                              *(self.instant[key] for key in INSTANT_KEYS[1:]), self.undo_all]
        self.bar.statusChanged.connect(self._on_bar_status)
        # The bar's keyboard (SPEC 8.3): a click in its input takes it; Enter, or Esc in an empty bar, gives it back.
        self.bar.submitted.connect(self._on_submitted)
        self.bar.nextRequested.connect(self._on_submitted)
        self.bar.statusDismissed.connect(self._on_dismissed)
        self.bar.input.installEventFilter(self)
        self.bar.field.installEventFilter(self)
        self.set_look(orb_mod.IDLE)
        self.resize(ORB_LEFT + BAR_WIDTH + RIGHT_MARGIN, WINDOW_HEIGHT)
        self._layout()

    # ---- placement ------------------------------------------------------------------------

    def place_on(self, screen: QScreen | None) -> None:
        """On ``screen``'s work area (the screen the Jarvis window is on; the primary screen for None)."""
        screen = screen or QGuiApplication.primaryScreen()
        if screen is not None:
            self.place_in(screen.availableGeometry())

    def place_in(self, area: QRect) -> None:
        """The bar centred in ``area``, BAR_TOP below its top; narrower on a small screen, the orb kept inside."""
        self._area = QRect(area)
        room = area.width() - 2 * (ORB_LEFT + SCREEN_MARGIN)       # the orb's room on both sides keeps it centred
        self._bar_width = max(MIN_BAR_WIDTH, min(BAR_WIDTH, room))
        self._caption_lines = self.caption.line_count(self._caption_width())
        bar_left = area.x() + (area.width() - self._bar_width) // 2
        left = max(area.x(), min(bar_left - ORB_LEFT, area.x() + area.width() - ORB_LEFT - self._bar_width
                                 - RIGHT_MARGIN))
        width = self._wanted_width(left)
        self.setGeometry(left, area.y(), width, self._window_height(width))
        self._layout()

    def area(self) -> QRect:
        """The work area the HUD was placed in (empty before ``place_on`` / ``place_in``)."""
        return QRect(self._area)

    def bar_height(self) -> int:
        """The bar: the input row and the caption with its lines (BAR_HEIGHT with one; it grows 20 px a line)."""
        return 1 + ROW_HEIGHT + caption_height(self._caption_lines) + 1

    def caption_lines(self) -> int:
        """The lines the caption takes now (1 to CAPTION_LINES)."""
        return self._caption_lines

    def bar_rect_local(self) -> QRect:
        return QRect(ORB_LEFT, BAR_TOP, self._bar_width, self.bar_height())

    def bar_rect(self) -> QRect:
        """The bar in global coordinates."""
        return self.bar_rect_local().translated(self.geometry().topLeft())

    def orb_center(self) -> QPoint:
        """The orb's centre in global coordinates."""
        return self.geometry().topLeft() + QPoint(ORB_LEFT - 2, BAR_TOP + ORB_DROP)

    def occupied_rect(self) -> QRect:
        """What the window paints, in global coordinates: the orb, the bar and the chips shown (a card keeps out of
        it; nothing else of Jarvis's is ever over it)."""
        rect = self.bar_rect_local().united(self.orb.geometry())
        for chip in self.chips.values():
            if not chip.isHidden():
                rect = rect.united(chip.geometry())
        for item in self._instant_shown():
            rect = rect.united(item.geometry())
        return rect.translated(self.geometry().topLeft())

    def glows(self) -> list[Glow]:
        """The bar's and the shown chips' outer shadows and glows (global): the DecorLayer under this window paints
        them (Switch.dc.html .bar and .hchip box-shadows) - this window never does (its margins stay clear). The
        instant row's (P2.5) come after the chips', cyan."""
        origin = self.geometry().topLeft()
        glows = [Glow(self.bar_rect_local().translated(origin), shape_radius(BAR_RADIUS), GLOW_BAR)]
        for key, chip in self.chips.items():
            if not chip.isHidden():
                amber = key == CHIP_APPROVALS or chip.look() == CHIP_WAKE_PROBLEM
                glows.append(Glow(chip.geometry().translated(origin), shape_radius(CHIP_HEIGHT / 2), GLOW_CHIP,
                                  TONE_AMBER if amber else TONE_CYAN))
        for item in self._instant_shown():
            glows.append(Glow(item.geometry().translated(origin), shape_radius(CHIP_HEIGHT / 2), GLOW_CHIP,
                              TONE_CYAN))
        return glows

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        self._layout()

    def moveEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().moveEvent(event)
        self._check_shape()

    def _check_shape(self) -> None:
        """``shapeChanged`` once the window, the bar or a shown chip moved or changed size (the shadows follow)."""
        key = (self.geometry().getRect(), self.bar_rect_local().getRect(),
               tuple((name, chip.geometry().getRect()) for name, chip in self.chips.items() if not chip.isHidden()),
               tuple(item.geometry().getRect() for item in self._instant_shown()))
        if key != self._shape_key:
            self._shape_key = key
            self.shapeChanged.emit()

    def _caption_width(self) -> int:
        """The caption line's width at the bar's width: from the orb's room to the hairline before Bring Jarvis
        back."""
        back_x = ORB_LEFT + self._bar_width - 1 - BACK_GAP - self.back_button.sizeHint().width()
        return max(0, back_x - BACK_GAP - 1 - SIDE_PAD - (ORB_LEFT + ORB_PAD))

    def _window_height(self, width: int | None = None) -> int:
        """With one row of chips; P2.5's instant row adds a row under it (rows when it wraps) only while it shows."""
        return BAR_TOP + self.bar_height() + CHIP_GAP + CHIP_HEIGHT + 2 + (CHIP_GAP + CHIP_HEIGHT) * self._extra_rows(
            self._wanted_width() if width is None else width)

    def _chips_width(self) -> int:
        hints = [chip.sizeHint().width() for chip in self.chips.values() if not chip.isHidden()]
        return sum(hints) + CHIP_GAP * max(0, len(hints) - 1)

    def _instant_shown(self) -> list[QWidget]:
        """The instant row's items shown, left to right (P2.5)."""
        return [item for item in self._instant_order if not item.isHidden()]

    def _instant_rows(self, width: int | None = None) -> list[list[QWidget]]:
        """The instant row's items laid out left to right in a window ``width`` wide (now: its own), on a new row when
        the next one would not fit."""
        items = self._instant_shown()
        if not items:
            return []
        room = max(1, (self.width() if width is None else width) - RIGHT_MARGIN - ORB_LEFT - ORB_PAD)
        rows: list[list[QWidget]] = [[]]
        used = 0
        for item in items:
            hint = item.sizeHint().width()
            if rows[-1] and used + CHIP_GAP + hint > room:
                rows.append([])
                used = 0
            used += (CHIP_GAP if rows[-1] else 0) + hint
            rows[-1].append(item)
        return rows

    def _extra_rows(self, width: int | None = None) -> int:
        """The rows the instant row adds under the chips (the first takes the chips' row when none of them shows)."""
        rows = len(self._instant_rows(width))
        if not rows:
            return 0
        return rows if any(not chip.isHidden() for chip in self.chips.values()) else rows - 1

    def _wanted_width(self, left: int | None = None) -> int:
        """The window's width: the orb and the bar, wider to the right when the chips (or the instant row) need it
        (as far as the work area goes)."""
        base = ORB_LEFT + self._bar_width + RIGHT_MARGIN
        items = [item.sizeHint().width() for item in self._instant_shown()]
        instant = sum(items) + CHIP_GAP * max(0, len(items) - 1)
        wanted = max(base, ORB_LEFT + ORB_PAD + max(self._chips_width(), instant) + RIGHT_MARGIN)
        if wanted > base and self._area.isValid():
            x = self.x() if left is None else left
            wanted = max(base, min(wanted, self._area.x() + self._area.width() - x))
        return wanted

    def _layout(self) -> None:
        self._caption_lines = self.caption.line_count(self._caption_width())
        width = self._wanted_width()
        size = (width, self._window_height(width))
        if size != (self.width(), self.height()):
            self.resize(*size)                          # the caption's lines grow the bar, the window grows down
        bar = self.bar_rect_local()
        center = QPoint(ORB_LEFT - 2, BAR_TOP + ORB_DROP)
        self.orb.move(center.x() - self.orb.width() // 2, center.y() - self.orb.height() // 2)
        back = self.back_button.sizeHint()
        back_x = bar.x() + bar.width() - 1 - BACK_GAP - back.width()       # inside the bar's 1 px border
        self.back_button.setGeometry(back_x, bar.y() + (bar.height() - back.height()) // 2, back.width(),
                                     back.height())
        self._hairline_x = back_x - BACK_GAP - 1
        left = bar.x() + ORB_PAD
        width = max(0, self._hairline_x - SIDE_PAD - left)
        self.bar.setGeometry(left, bar.y() + 1, width, ROW_HEIGHT)
        self.caption.setGeometry(left, bar.y() + 1 + ROW_HEIGHT + 1, width, caption_height(self._caption_lines) - 1)
        x, y = left, bar.y() + bar.height() + CHIP_GAP
        first = False
        for chip in self.chips.values():
            if chip.isHidden():
                continue
            hint = chip.sizeHint()
            room = max(0, self.width() - RIGHT_MARGIN - x)
            chip.setGeometry(x, y, min(hint.width(), room), CHIP_HEIGHT)     # cut (never past the window)
            x += hint.width() + CHIP_GAP
            first = True
        y += CHIP_HEIGHT + CHIP_GAP if first else 0           # P2.5: the instant row under the chips (or in their row)
        for row in self._instant_rows():
            x = left
            for item in row:
                hint = item.sizeHint()
                room = max(0, self.width() - RIGHT_MARGIN - x)
                item.setGeometry(x, y, min(hint.width(), room), CHIP_HEIGHT)
                x += hint.width() + CHIP_GAP
            y += CHIP_HEIGHT + CHIP_GAP
        key = (self.width(), self.height(), self._bar_width, self._hairline_x)
        if key != self._layout_key:       # the panel moved: repaint it (a chip's change repaints only the chips)
            self._layout_key = key
            self.update()
        self._check_shape()

    def cut_texts(self) -> list[str]:
        """The words this window cuts or crowds now (none at the sizes it is built for; tests and the harness)."""
        for layout in (self.bar.layout(), self.bar.field.layout()):    # laid out as shown, though it may not be yet
            if layout is not None:
                layout.activate()
        cut: list[str] = []
        line_edit = self.bar.input
        if not line_edit.text():
            needed = QFontMetricsF(line_edit.font()).horizontalAdvance(line_edit.placeholderText())
            if needed > line_edit.width() - 4:
                cut.append("placeholder")
        if self.keycaps.keys() and (self.keycaps.width() < self.keycaps.sizeHint().width()
                                    or self.keycaps.geometry().right() >= self.bar.field.width()):
            cut.append("keycaps")
        if self.caption.shown_text() != self.caption.text():
            cut.append("caption")
        if self.caption.word_rect().left() < 0:
            cut.append("state word")
        bar = self.bar_rect_local()
        back = self.back_button.geometry()
        if back.width() < self.back_button.sizeHint().width() or back.left() < bar.left() + ORB_PAD:
            cut.append("back")
        for key, chip in self.chips.items():
            if not chip.isHidden() and (chip.shown_text() != chip.text() or chip.geometry().right() >= self.width()):
                cut.append(f"chip {key}")
        for item in self._instant_shown():
            if item.shown_text() != item.text() or item.geometry().right() >= self.width():
                cut.append(f"instant {getattr(item, 'key', lambda: 'undo all')()}")
        return cut

    # ---- what it shows ---------------------------------------------------------------------

    def set_caption(self, text: str) -> None:
        """Jarvis's line ("On your desktop, sir."), wrapped to at most CAPTION_LINES lines - the bar grows with it;
        the bar's status replaces it while there is one."""
        self.caption.set_caption(text)
        self._layout()

    def caption_text(self) -> str:
        return self.caption.text()

    def set_look(self, base: str, *, muted: bool = False, offline: bool = False, word: str = "") -> None:
        """The orb's look and the state word beside the caption (amber dot when he needs you). ``word``: in place of the
        look's own (the window's task_word)."""
        self.orb.set_look(base, muted=muted, offline=offline)
        own = orb_mod.state_word(base, muted, offline)
        if base == orb_mod.WAITING and not muted and not offline:
            own = orb_mod.READOUTS[orb_mod.IDLE]        # the long waiting readout stays in the window's header
        dot = holo.AMBER if base == orb_mod.NEEDS else holo.STEEL if (muted or offline) else holo.HOLO
        self.caption.set_word(word or own, dot)
        self._layout()                                  # a longer word leaves the caption less room

    def state_word(self) -> str:
        return self.caption.word()

    def set_briefing_ready(self, ready: bool) -> None:
        self._show_chip(CHIP_BRIEFING, bool(ready))

    def set_board(self, count: int) -> None:
        """"9 on the board" while the board holds frames (its click brings Jarvis back with the board); none at 0."""
        count = max(0, int(count or 0))
        if count:
            self.chips[CHIP_BOARD].setText(board_text(count))
        self._show_chip(CHIP_BOARD, count > 0)

    def set_pending(self, count: int) -> None:
        """"N need your OK" (amber) while ``count`` approvals wait; none at 0."""
        self._pending = max(0, int(count))
        if self._pending:
            self.chips[CHIP_APPROVALS].setText(needs_ok_text(self._pending))
        self._show_chip(CHIP_APPROVALS, self._pending > 0)

    def set_recording(self, elapsed: str = "", warning: str = "") -> None:
        """REC with the time while a meeting records ("12:04"; "" when none) and its warning ("No call audio")."""
        self._recording, self._warning = str(elapsed or ""), str(warning or "")
        if self._recording:
            text = rec_text(self._recording) + (f" {hud.MIDDLE_DOT} {self._warning}" if self._warning else "")
            self.chips[CHIP_REC].setText(text)
        self._show_chip(CHIP_REC, bool(self._recording))

    def set_timer(self, text: str = "") -> None:
        """P2.4: "Timer \u00b7 ends 10:32 AM" while a Jarvis timer runs (desktop.pcctl.chip_text; "" when none).
        Static: it never ticks."""
        text = str(text or "")
        if text:
            self.chips[CHIP_TIMER].setText(text)
        self._show_chip(CHIP_TIMER, bool(text))

    def set_wake(self, text: str = "", look: str = "off") -> None:
        """"Hey Jarvis" (wake_ui; ``look`` one of its LOOK_*): its chip while it is on - cyan while it listens, dim
        while paused, amber when it cannot hear; ``text`` (what it is doing, in words) is its tooltip. None while off."""
        shown = look in WAKE_CHIP_TEXTS
        chip = self.chips[CHIP_WAKE]
        if shown:
            chip.setText(WAKE_CHIP_TEXTS[look])
            chip.set_look({"listening": CHIP_WAKE, "paused": CHIP_WAKE_PAUSED}.get(look, CHIP_WAKE_PROBLEM))
            chip.setToolTip(str(text or ""))
        self._show_chip(CHIP_WAKE, shown)

    def chip_texts(self) -> list[str]:
        """The chips shown, left to right."""
        return [chip.text() for chip in self.chips.values() if not chip.isHidden()]

    def set_instant(self, items: Sequence[tuple[str, str]] = (), dnd: str = "", undo_all: bool = False) -> None:
        """P2.5: the instant row - ``items`` ((key, words) of INSTANT_KEYS: "Volume - 20%" ...) shown in the row's
        order, each with its Undo (the others hidden), Do Not Disturb's chip with ``dnd`` ("" none) after the focus
        chip, and Undo all last. Words that did not change repaint nothing and move nothing."""
        wanted = {key: str(text) for key, text in items if key in self.instant and text}
        changed = False
        for key, chip in self.instant.items():
            text = wanted.get(key, "")
            if text:
                changed = chip.set_text(text) or changed
            if chip.isHidden() == bool(text):
                chip.setVisible(bool(text))
                changed = True
        dnd = str(dnd or "")
        if dnd and dnd != self.dnd_chip.text():
            self.dnd_chip.setText(dnd)
            changed = True
        for item, shown in ((self.dnd_chip, bool(dnd)), (self.undo_all, bool(undo_all))):
            if item.isHidden() == shown:
                item.setVisible(shown)
                changed = True
        if changed:
            self._layout()

    def instant_texts(self) -> list[str]:
        """P2.5: the instant row shown, left to right (each chip's words, Do Not Disturb's, "Undo all")."""
        return [item.text() for item in self._instant_shown()]

    def _show_chip(self, key: str, shown: bool) -> None:
        chip = self.chips[key]
        if chip.isHidden() == shown or chip.sizeHint().width() != chip.width():
            chip.setVisible(shown)
            self._layout()

    def _on_bar_status(self, text: str, tone: str) -> None:
        """The bar's status in the caption line: none while idle (the caption shows), what Jarvis is doing as Home's
        thinking line (no seconds counter: no technical readout on the HUD, and nothing repaints each second), else
        without its bracketed readouts."""
        if tone == hud.TONE_IDLE:
            shown = ""
        elif tone == hud.TONE_WORKING:
            shown = thinking_line(text)
        else:
            shown = hud.quiet_readouts(text)
        self.caption.set_status(shown, tone)
        self._layout()

    # ---- the bar's keyboard (SPEC 8.3) -------------------------------------------------------

    def take_keyboard(self, reason: str = "key") -> bool:
        """The bar takes the keyboard: on the HUD key (``reason`` "key") or a click in its input ("click"). The window
        that has the keyboard now is remembered (it gets it back after Enter, or Esc in an empty bar), the native
        window drops WindowDoesNotAcceptFocus - QWindow.setFlag on it: QWidget.setWindowFlag would recreate the native
        window and hide it - and is activated through the native seam (attached to the foreground's input, never a
        synthetic key) and by Qt, and the input gets the focus; the bar's outline lights. Only while the window shows:
        False otherwise."""
        handle = self.windowHandle()
        if handle is None or not self.isVisible():
            return False
        if not self._holding:
            self._remembered = int(self._native_call("foreground", 0) or 0)
            self._holding, self._held_active = True, self.isActiveWindow()
        self._lent = False
        handle.setFlag(Qt.WindowType.WindowDoesNotAcceptFocus, False)
        self._native_call("activate", False, int(self.winId()))
        self.activateWindow()
        self.bar.input.setFocus(Qt.FocusReason.MouseFocusReason if reason == "click"
                                else Qt.FocusReason.ShortcutFocusReason)
        self._update_lit()
        logger.info("HUD: the bar takes the keyboard (%s)",
                    {"click": "a click", "card": "back from a card"}.get(reason, "the HUD key"))
        self.keyboardChanged.emit(True)
        return True

    def give_back_keyboard(self, restore: bool = True, why: str = "") -> bool:
        """The bar gives the keyboard back: the input's focus cleared, WindowDoesNotAcceptFocus back on the native window
        and - with ``restore`` (after Enter, or Esc in an empty bar) - the window that had the keyboard before is
        activated again through the seam (never a synthetic key). Without it (the owner went to another window, the
        HUD hid, the window comes back) nothing else is activated. False when the bar did not have it."""
        if not self._holding:
            return False
        remembered, self._remembered = self._remembered, 0
        self._holding = self._held_active = self._lent = False
        # Cleared even before it has the focus (P2.5): an activation still on its way would otherwise hand the input
        # the focus after the keyboard was given back (QWidget.clearFocus also drops it as the window's focus child).
        self.bar.input.clearFocus()
        handle = self.windowHandle()
        if handle is not None:
            handle.setFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
        restored = bool(restore and remembered and self._native_call("restore_foreground", False, remembered))
        self._update_lit()
        logger.info("HUD: the bar gives the keyboard back (%s; %s)", why or "asked",
                    "the window before has it again" if restored else "nothing else activated")
        self.keyboardChanged.emit(False)
        return True

    def holds_keyboard(self) -> bool:
        """The bar has the keyboard: it was given it and has not given it back, and this window is the active one (the
        owner's keys reach the bar)."""
        return self._holding and self.isActiveWindow()

    def lend_keyboard(self) -> bool:
        """p2r-10: the owner's Tab hands the keyboard to a card for a while - the bar keeps holding it (the window
        that had it before is still the one it goes back to after Enter or Esc), and this window losing activation to
        that card gives nothing back. False when the bar does not hold it."""
        if not self._holding:
            return False
        self._lent = True
        return True

    def lent(self) -> bool:
        return self._lent

    def is_lit(self) -> bool:
        """The bar's outline is lit: it was given the keyboard."""
        return self._holding

    def _native_call(self, name: str, default: Any, *args: Any) -> Any:
        """The native seam's keyboard calls, best effort (their failure leaves the keyboard where Windows put it)."""
        try:
            return getattr(self._native, name)(*args)
        except Exception as exc:  # noqa: BLE001 - logged by type only
            logger.debug("HUD: the native %s call failed (%s)", name, type(exc).__name__)
            return default

    def _update_lit(self) -> None:
        self.update(self.bar_rect_local())          # the panel's outline (the background is cached per lit state)

    def _on_submitted(self, _text: str) -> None:
        self.give_back_keyboard(True, "Enter")

    def _on_dismissed(self) -> None:
        self.give_back_keyboard(True, "Esc")

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt override
        """A click in the bar's input (or beside its text) takes the keyboard; Tab there while it has it moves into
        the newest card (p2r-10, SPEC 8.1: ``tabToCard`` - never on a card's show, only on the owner's Tab)."""
        if (event.type() == QEvent.Type.MouseButtonPress and (watched is self.bar.input or watched is self.bar.field)
                and not self.holds_keyboard()):
            self.take_keyboard("click")
        if (event.type() == QEvent.Type.KeyPress and watched is self.bar.input and event.key() == Qt.Key.Key_Tab
                and not event.modifiers() & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier
                                             | Qt.KeyboardModifier.AltModifier)
                and self._holding):
            self.tabToCard.emit()
            return True                                     # the bar's own focus never moves on Tab
        return super().eventFilter(watched, event)

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802 - Qt override
        """The owner went to another window while the bar had the keyboard: it is given back (nothing activated)."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self._holding:
            if self.isActiveWindow():
                self._held_active = True
            elif self._held_active and not self._lent:      # lent to a card (p2r-10): it comes back from there
                self.give_back_keyboard(False, "the owner went to another window")

    def hideEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        self.give_back_keyboard(False, "the HUD hid")
        super().hideEvent(event)

    # ---- paint -----------------------------------------------------------------------------

    def background(self, dpr: float | None = None) -> QPixmap:
        """The window's static paint (the panel, its hairlines and brackets, the orb's dark disc), cached per size
        and device pixel ratio."""
        dpr = float(dpr or self.devicePixelRatioF() or 1.0)
        key = (self.width(), self.height(), self._bar_width, self._hairline_x, self._holding, dpr,
               holo.canvas_look())
        if self._background is None or self._background_key != key:
            pixmap = QPixmap(max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr)))
            pixmap.setDevicePixelRatio(dpr)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            try:
                self._paint_background(painter)
            finally:
                painter.end()
            self._background, self._background_key = pixmap, key
        return self._background

    def _paint_background(self, painter: QPainter) -> None:
        self._paint_panel(painter)
        self._paint_hairlines(painter)
        self._paint_disc(painter)

    def _paint_panel(self, painter: QPainter) -> None:
        """The bar's panel: its fill, the shine along its top, its outline and the right-hand brackets."""
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        bar = QRectF(self.bar_rect_local())
        edge = bar.adjusted(0.5, 0.5, -0.5, -0.5)
        if holo.canvas_look():                       # a canvas frame: square, opaque, the bright edge, its glow, ticks
            painter.fillRect(bar, _CANVAS_FILL)
            holo.paint_canvas_glow(painter, bar.adjusted(1, 1, -1, -1), holo.CANVAS_GLOW, 1.0)
            painter.setPen(QPen(holo.CANVAS_EDGE_HI if self._holding else holo.CANVAS_EDGE, 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(edge)
            holo.paint_canvas_ticks(painter, bar, QColor(255, 255, 255, 150), holo.BRACKETS_RIGHT)   # (the orb: left)
            return
        path = QPainterPath()
        path.addRoundedRect(edge, BAR_RADIUS, BAR_RADIUS)
        painter.fillPath(path, QColor(holo.FIELD))
        painter.setPen(QPen(_BAR_SHINE, 1.0))
        painter.drawLine(QPointF(bar.left() + BAR_RADIUS, bar.top() + 1.5), QPointF(bar.right() - BAR_RADIUS,
                                                                                     bar.top() + 1.5))
        painter.setPen(QPen(QColor(holo.HOLO) if self._holding else _BAR_LINE, 1.0))   # lit: the bar has the keyboard
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        holo.paint_brackets(painter, bar, holo.HOLO, leg=12, radius=BAR_RADIUS, corners=holo.BRACKETS_RIGHT,
                            width=2.0)

    def _paint_hairlines(self, painter: QPainter) -> None:
        """The hairline under the input row and the one before Bring Jarvis back (Switch.dc.html .crow, .vsep)."""
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        bar = QRectF(self.bar_rect_local())
        divider = bar.top() + 1 + ROW_HEIGHT + 0.5
        painter.setPen(QPen(_CANVAS_HAIRLINE if holo.canvas_look() else _BAR_HAIRLINE, 1.0))
        painter.drawLine(QPointF(bar.left() + 1, divider), QPointF(self._hairline_x, divider))
        painter.drawLine(QPointF(self._hairline_x + 0.5, bar.top() + 12), QPointF(self._hairline_x + 0.5,
                                                                                 bar.bottom() - 12))

    def _paint_disc(self, painter: QPainter) -> None:
        """The orb's dark disc (Switch.dc.html .forb::before)."""
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        center = QPointF(ORB_LEFT - 2, BAR_TOP + ORB_DROP)
        disc = QRadialGradient(center, _ORB_DISC)
        void = QColor(holo.VOID)
        disc.setColorAt(0.0, holo.alpha(void, 0.82))
        disc.setColorAt(0.52, holo.alpha(void, 0.82))
        disc.setColorAt(0.72, holo.alpha(void, 0.0))
        disc.setColorAt(1.0, holo.alpha(void, 0.0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(disc)
        painter.drawEllipse(center, ORB_PX / 2 - 2, ORB_PX / 2 - 2)

    def flight_pictures(self, dpr: float | None = None) -> tuple[QPixmap, QPixmap, list[tuple[QPixmap, QRect]]]:
        """This window as the switch flies it in and out (alive.WindowFlight; also while hidden), at ``dpr``: the
        bar's panel (no hairlines, no orb disc - the flight carries the disc with its orb) and what is in the bar
        (the hairlines, the input row with its keycaps, the caption and Bring Jarvis back), each a picture of the
        whole window, and each chip shown with its rect in this window."""
        dpr = float(dpr or self.devicePixelRatioF() or 1.0)

        def picture(width: int, height: int) -> QPixmap:
            pixmap = QPixmap(max(1, round(width * dpr)), max(1, round(height * dpr)))
            pixmap.setDevicePixelRatio(dpr)
            pixmap.fill(Qt.GlobalColor.transparent)
            return pixmap

        panel, inner = picture(self.width(), self.height()), picture(self.width(), self.height())
        painter = QPainter(panel)
        try:
            self._paint_panel(painter)
        finally:
            painter.end()
        painter = QPainter(inner)
        try:
            self._paint_hairlines(painter)
            for child in (self.bar, self.caption, self.back_button):       # the keycaps are in the bar's row
                if child.isVisibleTo(self):
                    child.render(painter, child.pos(), QRegion(), QWidget.RenderFlag.DrawChildren)
        finally:
            painter.end()
        chips = []
        for chip in [*(chip for chip in self.chips.values() if not chip.isHidden()), *self._instant_shown()]:
            pixmap = picture(chip.width(), chip.height())
            chip.render(pixmap, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
            chips.append((pixmap, chip.geometry()))
        return panel, inner, chips

    def paintEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        pixmap = self.background()
        dpr = pixmap.devicePixelRatio()
        area = QRectF(event.rect())
        painter = QPainter(self)
        try:
            painter.drawPixmap(area, pixmap, QRectF(area.x() * dpr, area.y() * dpr, area.width() * dpr,
                                                    area.height() * dpr))
        finally:
            painter.end()

    def showEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        handle = self.windowHandle()
        if handle is not None:
            orb_mod.watch_input(handle)            # input to the HUD ends the orb's deep idle

# --------------------------------------------------------------------------
# The result card
# --------------------------------------------------------------------------


def _whole(text: str, lines: Sequence[str], font: Any, width: float) -> bool:
    """True when ``lines`` (offer_view.wrap_lines' result) hold all of ``text`` and none is wider than ``width``."""
    metrics = QFontMetricsF(font)
    return " ".join(lines) == " ".join(str(text or "").split()) and all(
        metrics.horizontalAdvance(line) <= width + 0.5 for line in lines)


@dataclass(frozen=True)
class CardButton:
    key: str
    text: str
    variant: str = holo.GHOST          # holo.GO for the one thing to do ("Open"); GHOST for the rest
    right: bool = False                # at the row's right end (DesktopB: "Not now" left, the commit right)


@dataclass(frozen=True)
class CardRow:
    """One item a card offers under its buttons ("Open this instead", a found file): its name, a meta line and the
    link-style button that acts on it (``key``: what ``buttonClicked`` says)."""

    key: str
    title: str
    meta: str = ""
    action: str = ""


@dataclass(frozen=True)
class CardContent:
    kicker: str                        # "FILE <middle dot> WORD DOCUMENT"
    title: str
    meta: str = ""                     # where it is, when it changed
    buttons: tuple[CardButton, ...] = ()
    tag: str = ""                      # mono caps at the right of the buttons ("2 OTHER MATCHES")
    note: str = ""                     # the last line ("Opened in Word. Nothing else changed.")
    note_tone: str = TONE_DONE         # its colour: done (mint), cyan (ink-3) or amber
    tone: str = TONE_CYAN
    rows: tuple[CardRow, ...] = ()     # under the buttons, each with its own button
    note_first: bool = False           # the note right under the meta (what happened), before the buttons


# p2r-10: why a card gave the keyboard back (ResultCard.keyboardReturned).
KEYS_ESC, KEYS_BACKTAB, KEYS_AWAY, KEYS_HID = "esc", "backtab", "away", "hid"


class ResultCard(_OverlayWindow):
    """A result beside the thing it is about; see the module docstring. SPEC 8.1's keyboard path (p2r-10): only after
    the owner's Tab in the HUD's bar (``take_keyboard``) the window accepts the focus for that time, its buttons (and a
    tidy card's ticks) take Tab - Tab goes on between them, Space or Enter clicks the focused one - and Esc or
    Shift+Tab gives the keyboard back (``give_back_keyboard``: ``keyboardReturned``, also when the owner goes to another
    window or the card goes); then it never takes the focus again by itself."""

    buttonClicked = Signal(str)
    shapeChanged = Signal()            # it moved, changed size or changed tone (its shadow follows)
    keyboardReturned = Signal(str)     # p2r-10: it gave the keyboard back - KEYS_ESC, KEYS_BACKTAB, KEYS_AWAY, KEYS_HID

    TITLE_LINES = 2
    META_LINES = 2
    NOTE_LINES = 2
    ROW_HEIGHT = 54                    # an offered item: its name (20 px, its button beside it) over its meta line
    ROW_NAME_TOP = 4                   # ... the name's line from the row's top hairline
    ROW_META_TOP = 30                  # ... and the meta line's, the whole width (18 px)

    def __init__(self, *, native: HudNative | None = None, hide_from_capture: bool = True) -> None:
        super().__init__(HUD_FLAGS, native, hide_from_capture)
        self.setObjectName("JarvisResult")
        self.setWindowTitle("Jarvis")
        self._content = CardContent("", "")
        self._buttons: dict[str, holo.HoloButton] = {}
        self._row_buttons: dict[str, holo.HoloButton] = {}
        self._title_font = hud.body_font(18, 500)
        self._meta_font = hud.body_font(13)
        self._row_meta_font = hud.body_font(12)
        self._kicker_font = hud.mono_font(10, 500, 0.22)           # DesktopB .kick
        self._tag_font = hud.mono_font(10, 500, 0.2)
        self._rows: dict[str, QRectF] = {}
        self._keyboard = False                                     # p2r-10: it has the keyboard (the owner's Tab)
        self._keyboard_active = False                              # ... and has been the active window since
        self.setFixedSize(CARD_WIDTH, 120)

    # ---- SPEC 8.1's keyboard path (p2r-10) ----------------------------------------------------------------

    def keyboard_controls(self) -> list[QAbstractButton]:
        """What Tab goes between while it has the keyboard: its shown, enabled buttons, in their order."""
        return [button for button in [*self._buttons.values(), *self._row_buttons.values()]
                if button.isVisibleTo(self) and button.isEnabled()]

    def has_keyboard(self) -> bool:
        return self._keyboard

    def take_keyboard(self) -> bool:
        """The owner's Tab in the HUD's bar: this window accepts the focus for now (QWindow.setFlag on its native
        window, as the bar does), is activated through the native seam, and its first control takes the focus. False
        (nothing changed) when it is not showing or has nothing to press."""
        handle = self.windowHandle()
        if handle is None or not self.isVisible() or not self.keyboard_controls():
            return False
        self._keyboard, self._keyboard_active = True, self.isActiveWindow()
        handle.setFlag(Qt.WindowType.WindowDoesNotAcceptFocus, False)
        self._keyboard_refresh(focus=True)
        try:
            self._native.activate(int(self.winId()))
        except Exception as exc:  # noqa: BLE001 - Qt's own activation below
            logger.debug("HUD: the card could not be activated natively (%s)", type(exc).__name__)
        self.activateWindow()
        self._keyboard_refresh(focus=True)
        return True

    def give_back_keyboard(self, why: str = KEYS_ESC) -> bool:
        """The keyboard goes back (``why``: Esc, Shift+Tab, the owner went to another window, the card went): its
        controls NoFocus again and WindowDoesNotAcceptFocus back on; ``keyboardReturned(why)``. False when it did not
        have it."""
        if not self._keyboard:
            return False
        self._keyboard = self._keyboard_active = False
        for control in self.findChildren(QAbstractButton):
            control.removeEventFilter(self)
            control.clearFocus()
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        handle = self.windowHandle()
        if handle is not None:
            handle.setFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
        logger.info("HUD: a card gave the keyboard back (%s)", why)
        self.keyboardReturned.emit(why)
        return True

    def _keyboard_refresh(self, *, focus: bool = False) -> None:
        """While it has the keyboard: its controls (made anew as its content changed too) take Tab and their keys are
        heard; the first takes the focus when ``focus`` or when the focused one went."""
        if not self._keyboard:
            return
        controls = self.keyboard_controls()
        for control in controls:
            control.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            control.removeEventFilter(self)
            control.installEventFilter(self)
        current = QApplication.focusWidget()
        if controls and (focus or current is None or current not in controls):
            controls[0].setFocus(Qt.FocusReason.TabFocusReason)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt override
        """Its controls' keys while it has the keyboard: Esc and Shift+Tab give it back; Enter on a tick toggles it
        (a button's own Enter and Space click it)."""
        if self._keyboard and event.type() == QEvent.Type.KeyPress and isinstance(watched, QAbstractButton):
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self.give_back_keyboard(KEYS_ESC)
                return True
            if key == Qt.Key.Key_Backtab or (key == Qt.Key.Key_Tab
                                             and event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                self.give_back_keyboard(KEYS_BACKTAB)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and watched.isCheckable() and watched.isEnabled():
                watched.click()
                return True
        return super().eventFilter(watched, event)

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802 - Qt override
        """The owner went to another window while it had the keyboard: it gives it back."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self._keyboard:
            if self.isActiveWindow():
                self._keyboard_active = True
            elif self._keyboard_active:
                self.give_back_keyboard(KEYS_AWAY)

    def hideEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        self.give_back_keyboard(KEYS_HID)
        super().hideEvent(event)

    def content(self) -> CardContent:
        return self._content

    def buttons(self) -> dict[str, holo.HoloButton]:
        return dict(self._buttons)

    def row_buttons(self) -> dict[str, holo.HoloButton]:
        """The rows' buttons by their keys (in order)."""
        return dict(self._row_buttons)

    def set_content(self, content: CardContent) -> None:
        self._content = content
        for button in [*self._buttons.values(), *self._row_buttons.values()]:
            button.hide()
            button.deleteLater()
        self._buttons, self._row_buttons = {}, {}
        for spec in content.buttons:
            self._buttons[spec.key] = self._new_button(spec.key, spec.text, spec.variant, holo.SIZE_MD, spec.text)
        for row in content.rows:
            self._row_buttons[row.key] = self._new_button(row.key, row.action, holo.LINK_CYAN, holo.SIZE_SM,
                                                          f"{row.action}: {row.title}")
        self.setAccessibleName(content.title)
        self.setAccessibleDescription(" ".join(part for part in (content.kicker, content.meta, content.note) if part))
        self._relayout()
        self._keyboard_refresh()                        # p2r-10: while it has the keyboard, the new ones take Tab
        self.shapeChanged.emit()                        # its tone (and its size) may have changed

    def _new_button(self, key: str, text: str, variant: str, size: int, name: str) -> holo.HoloButton:
        button = holo.HoloButton(text, variant, size=size, parent=self)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)           # a click never moves the focus here
        button.setAccessibleName(name)
        button.clicked.connect(partial(self.buttonClicked.emit, key))
        button.show()
        return button

    def glow(self) -> Glow:
        """Its outer shadow and glow (global; Switch.dc.html .glass, amber for a decision): the DecorLayer under it
        paints them, this window never does."""
        tone = TONE_AMBER if self._content.tone == TONE_AMBER else TONE_CYAN
        return Glow(self.geometry(), shape_radius(CARD_RADIUS), GLOW_CARD, tone)

    def moveEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().moveEvent(event)
        self.shapeChanged.emit()

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        self.shapeChanged.emit()

    def _relayout(self) -> None:
        """Rows top to bottom - the kicker, the title, the meta line, the note when it comes first, the buttons (the
        tag at their right), the offered items, else the note last; the card's height follows them."""
        content = self._content
        pad_v, pad_h = CARD_PAD
        inner = CARD_WIDTH - 2 * pad_h
        rows: dict[str, QRectF] = {}
        y = float(pad_v)
        rows["kicker"] = QRectF(pad_h, y, inner, 14)
        y += 14 + 6
        title = self._title_lines()
        rows["title"] = QRectF(pad_h, y, inner, 24 * len(title))
        y += 24 * len(title)
        meta = self._wrap(content.meta, self._meta_font, self.META_LINES)
        if meta:
            y += 4
            rows["meta"] = QRectF(pad_h, y, inner, 20 * len(meta))
            y += 20 * len(meta)
        note = self._wrap(content.note, self._meta_font, self.NOTE_LINES)
        if note and content.note_first:
            y += 8
            rows["note"] = QRectF(pad_h, y, inner, 20 * len(note))
            y += 20 * len(note)
        if self._buttons or content.tag:
            y += 14
            margin = holo.HoloButton.MARGIN
            x = pad_h - margin
            right = CARD_WIDTH - pad_h + margin
            specs = {spec.key: spec for spec in content.buttons}
            for key, button in self._buttons.items():
                hint = button.sizeHint()
                if specs[key].right:
                    continue
                button.setGeometry(round(x), round(y) - margin, hint.width(), hint.height())
                x += hint.width() - 2 * margin + holo.BUTTON_GAP
            for key, button in reversed(list(self._buttons.items())):
                hint = button.sizeHint()
                if not specs[key].right:
                    continue
                right -= hint.width()
                button.setGeometry(round(right), round(y) - margin, hint.width(), hint.height())
                right += 2 * margin - holo.BUTTON_GAP
            rows["buttons"] = QRectF(pad_h, y, inner, holo.SIZE_MD)
            y += holo.SIZE_MD
        if content.rows:
            y += 12
            margin = holo.HoloButton.MARGIN
            for index, row in enumerate(content.rows):
                box = QRectF(pad_h, y, inner, self.ROW_HEIGHT)
                rows[f"row:{index}"] = box
                button = self._row_buttons.get(row.key)
                if button is not None:                   # on the name's line, at the right
                    hint = button.sizeHint()
                    middle = box.top() + self.ROW_NAME_TOP + 10
                    button.setGeometry(round(box.right() + margin - hint.width()), round(middle - hint.height() / 2),
                                       hint.width(), hint.height())
                y += self.ROW_HEIGHT
        if note and not content.note_first:
            y += 12
            rows["note"] = QRectF(pad_h, y, inner, 20 * len(note))
            y += 20 * len(note)
        self._rows = rows
        self.setFixedSize(CARD_WIDTH, math.ceil(y + pad_v))
        self.update()

    def _row_room(self, key: str) -> float:
        """The width a row's name and meta may take: up to its button, with a 12 px gap."""
        box = self._rows.get(key, QRectF())
        button = self._row_buttons.get(key)
        if button is None:
            return box.width()
        return max(40.0, button.geometry().left() + holo.HoloButton.MARGIN - 12 - box.left())

    def _wrap(self, text: str, font: Any, lines: int) -> list[str]:
        """``text`` in at most ``lines`` lines of the card's inner width, the last one cut with an ellipsis."""
        return offer_view.wrap_lines(text, font, CARD_WIDTH - 2 * CARD_PAD[1], lines) if text else []

    def _title_lines(self) -> list[str]:
        return self._wrap(self._content.title, self._title_font, self.TITLE_LINES) or [""]

    def row_rect(self, name: str) -> QRectF:
        """A row's rect ("kicker", "title", "meta", "buttons", "note", "row:0" ...); empty when it is not shown."""
        return QRectF(self._rows.get(name, QRectF()))

    def place_beside(self, target: QRect, area: QRect | None = None, avoid: Sequence[QRect] = ()) -> QRect:
        """Beside ``target`` (global): right of it, else left, above, below - inside ``area`` (the work area of the
        target's screen by default), never over the target and clear of ``avoid`` (the HUD: its bar and chips);
        when nothing fits, the right side kept on screen and below the HUD."""
        area = QRect(area) if area is not None else screen_area(target.center())
        avoid = [QRect(rect) for rect in avoid if rect.isValid()]
        size = self.size()
        w, h = size.width(), size.height()
        if area.width() >= w + 2 * CARD_MARGIN and area.height() >= h + 2 * CARD_MARGIN:
            area = area.adjusted(CARD_MARGIN, CARD_MARGIN, -CARD_MARGIN, -CARD_MARGIN)

        def clamp(value: int, low: int, high: int) -> int:
            return max(low, min(value, high))

        tops = [clamp(target.top(), area.top(), area.bottom() + 1 - h)]
        tops += [clamp(rect.bottom() + 1 + CARD_GAP, area.top(), area.bottom() + 1 - h) for rect in avoid]
        left = clamp(target.left(), area.left(), area.right() + 1 - w)
        candidates = [QRect(target.right() + 1 + CARD_GAP, top, w, h) for top in tops]
        candidates += [QRect(target.left() - CARD_GAP - w, top, w, h) for top in tops]
        candidates += [QRect(left, target.top() - CARD_GAP - h, w, h), QRect(left, target.bottom() + 1 + CARD_GAP, w, h)]
        chosen = next((rect for rect in candidates if area.contains(rect) and not rect.intersects(target)
                       and not any(rect.intersects(other) for other in avoid)), None)
        if chosen is None:
            first = candidates[0]
            chosen = QRect(clamp(first.x(), area.left(), area.right() + 1 - w), first.y(), w, h)
            for other in avoid:
                if chosen.intersects(other):
                    chosen.moveTop(clamp(other.bottom() + 1 + CARD_GAP, area.top(), area.bottom() + 1 - h))
        self.move(chosen.topLeft())
        return chosen

    def cut_texts(self) -> list[str]:
        """The words this card cuts or crowds now: an ellipsis in a row, or the buttons running into the tag (none
        for the results it is built for; tests and the harness)."""
        content = self._content
        inner = CARD_WIDTH - 2 * CARD_PAD[1]
        cut: list[str] = []
        kicker = QFontMetricsF(self._kicker_font).horizontalAdvance(content.kicker.upper())
        if kicker > inner - 14:
            cut.append("kicker")
        for name, text, font, lines in (("title", content.title, self._title_font, self.TITLE_LINES),
                                        ("meta", content.meta, self._meta_font, self.META_LINES),
                                        ("note", content.note, self._meta_font, self.NOTE_LINES)):
            if text and not _whole(text, self._wrap(text, font, lines), font, inner):
                cut.append(name)
        if self._buttons or content.tag:
            specs = {spec.key: spec for spec in content.buttons}
            left = [button for key, button in self._buttons.items() if not specs[key].right]
            right_side = [button for key, button in self._buttons.items() if specs[key].right]
            right = max((button.geometry().right() - holo.HoloButton.MARGIN for button in left), default=CARD_PAD[1])
            limit = min((button.geometry().left() + holo.HoloButton.MARGIN - holo.BUTTON_GAP for button in right_side),
                        default=CARD_WIDTH - CARD_PAD[1])
            tag = QFontMetricsF(self._tag_font).horizontalAdvance(content.tag.upper()) if content.tag else 0.0
            if right + (12 + tag if tag else 0) > limit or (right_side and min(
                    button.geometry().left() for button in right_side) + holo.HoloButton.MARGIN < CARD_PAD[1]):
                cut.append("buttons")
        names = QFontMetricsF(self._meta_font)
        metas = QFontMetricsF(self._row_meta_font)
        for index, row in enumerate(content.rows):
            key = f"row:{index}"
            if names.horizontalAdvance(row.title) > self._row_room(key) \
                    or metas.horizontalAdvance(row.meta) > self.row_rect(key).width():
                cut.append(key)
        return cut

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        content = self._content
        tone = content.tone if content.tone in _CARD_LOOKS else TONE_CYAN
        fill, border = _CARD_LOOKS[tone]
        ink = QColor(_TONE_INK[tone])
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(self.rect())
            paint_card_frame(painter, rect, fill, border, ink, tone)
            align = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            kicker = self.row_rect("kicker")
            dot = QPointF(kicker.left() + 3, kicker.center().y())
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(holo.alpha(ink, 0.3))
            painter.drawEllipse(dot, 5.0, 5.0)
            painter.setBrush(ink)
            painter.drawEllipse(dot, 3.0, 3.0)
            painter.setFont(self._kicker_font)
            painter.setPen(ink)
            room = kicker.adjusted(14, 0, 0, 0)
            painter.drawText(room, align, QFontMetricsF(self._kicker_font).elidedText(
                content.kicker.upper(), Qt.TextElideMode.ElideRight, room.width()))
            title = self.row_rect("title")
            painter.setFont(self._title_font)
            painter.setPen(QColor(holo.AMBER_TX if tone == TONE_AMBER else holo.INK_1))
            for index, line in enumerate(self._title_lines()):
                painter.drawText(QRectF(title.left(), title.top() + 24 * index, title.width(), 24), align, line)
            painter.setFont(self._meta_font)
            meta = self.row_rect("meta")
            painter.setPen(QColor(holo.AMBER_TX2 if tone == TONE_AMBER else holo.INK_3))
            for index, line in enumerate(self._wrap(content.meta, self._meta_font, self.META_LINES)):
                painter.drawText(QRectF(meta.left(), meta.top() + 20 * index, meta.width(), 20), align, line)
            note = self.row_rect("note")
            painter.setPen(QColor({TONE_DONE: holo.OK, TONE_AMBER: holo.AMBER_TX2}.get(content.note_tone,
                                                                                      holo.INK_3)))
            for index, line in enumerate(self._wrap(content.note, self._meta_font, self.NOTE_LINES)):
                painter.drawText(QRectF(note.left(), note.top() + 20 * index, note.width(), 20), align, line)
            if content.tag:
                row = self.row_rect("buttons")
                painter.setFont(self._tag_font)
                painter.setPen(QColor(holo.INK_4))
                painter.drawText(row, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                                 content.tag.upper())
            self._paint_rows(painter, tone, ink, align)
        finally:
            painter.end()

    def _paint_rows(self, painter: QPainter, tone: str, ink: QColor, align: int) -> None:
        """The offered items (DesktopB .prow): a hairline above each, its name (cut with an ellipsis in the middle
        before the row's button) over its meta line (the whole width)."""
        names, metas = QFontMetricsF(self._meta_font), QFontMetricsF(self._row_meta_font)
        amber = tone == TONE_AMBER
        for index, row in enumerate(self._content.rows):
            key = f"row:{index}"
            box = self.row_rect(key)
            if box.isEmpty():
                continue
            room = self._row_room(key)
            painter.setPen(QPen(holo.alpha(ink, 0.16), 1.0))
            painter.drawLine(QPointF(box.left(), box.top() + 0.5), QPointF(box.right(), box.top() + 0.5))
            painter.setFont(self._meta_font)
            painter.setPen(QColor(holo.AMBER_TX if amber else holo.INK_1))
            painter.drawText(QRectF(box.left(), box.top() + self.ROW_NAME_TOP, room, 20), align,
                             names.elidedText(row.title, Qt.TextElideMode.ElideMiddle, room))
            if row.meta:
                painter.setFont(self._row_meta_font)
                painter.setPen(QColor(holo.AMBER_TX2 if amber else holo.INK_3))
                painter.drawText(QRectF(box.left(), box.top() + self.ROW_META_TOP, box.width(), 18), align,
                                 metas.elidedText(row.meta, Qt.TextElideMode.ElideRight, box.width()))

# --------------------------------------------------------------------------
# The NEEDS YOUR OK card of file steps (P2.3; DesktopB's second demo)
# --------------------------------------------------------------------------

TONE_CORAL = "coral"           # a failure or a refusal (hard rule 17); the DesktopCard only
DESK_WIDTH = 456               # DesktopB's tidy card (.glass, width 456)
DESK_ROW = 36                  # a row (.prow: 36 px high, a hairline on top)
DESK_FLAGS_LINE = 14           # ... its flags under it, in mono caps
DESK_WORDS_LINE = 18           # ... and why it wasn't done (or was left as it is)
DESK_SLOT = 18                 # the tick box's column
DESK_NAME = 172                # the name's column (DesktopB grid: 18px 172px 1fr, 12 px gaps)
DESK_GAP = 12
DESK_BAR = 12                  # what its rows leave for their scroll bar, when they scroll (set_room)
SEP_DOT = " \u00b7 "            # a middle dot between spaces: a kicker breaks there first
MARK_TICK, MARK_IDLE, MARK_DONE, MARK_NOW, MARK_FAIL, MARK_NONE, MARK_INFO = (
    "tick", "idle", "done", "now", "fail", "none", "info")
_DESK_LOOKS = {   # fill, border, ink (kicker, brackets), name, to, struck
    TONE_AMBER: (holo.TILE_AMBER, holo.alpha(holo.AMBER, 0.60), holo.AMBER, holo.AMBER_TX, holo.AMBER_TX2, "#8A7B62"),
    TONE_CYAN: (holo.TILE, holo.alpha(holo.HOLO, 0.38), holo.HOLO, holo.INK_1, holo.INK_3, "#5F7A85"),
    TONE_DONE: (holo.TILE_OK, holo.alpha(holo.OK, 0.50), holo.OK, holo.INK_1, holo.INK_3, "#5F7A85"),
    TONE_CORAL: (holo.TILE_ALERT, holo.alpha(holo.ALERT, 0.50), holo.ALERT_TX, holo.INK_1, holo.INK_3, "#5F7A85"),
}
_DESK_TEXT_TONES = {TONE_AMBER: holo.AMBER_TX2, TONE_CYAN: holo.INK_3, TONE_DONE: holo.OK, TONE_CORAL: holo.ALERT_TX}


@dataclass(frozen=True)
class DeskButton:
    key: str
    text: str
    variant: str = holo.GHOST
    right: bool = False
    enabled: bool = True


@dataclass(frozen=True)
class DeskRow:
    """One row of the card: its mark at the left (a tick box while the card waits; done, on its way, not done, left
    unticked, can't go), the name, where it goes, its flags in words, struck through when unticked, and a line of
    words under it (why it can't go, wasn't done, or was left as it is) in its tone."""

    number: int
    name: str
    to: str = ""
    flags: str = ""
    mark: str = MARK_NONE
    ticked: bool = False
    struck: bool = False
    words: str = ""
    words_tone: str = TONE_CORAL


@dataclass(frozen=True)
class DeskContent:
    kicker: str
    title: str
    tone: str = TONE_AMBER
    rows: tuple[DeskRow, ...] = ()
    note: str = ""
    note_tone: str = TONE_AMBER
    buttons: tuple[DeskButton, ...] = ()
    link: tuple[str, str] | None = None        # (key, words): "Undo" on the stamp
    link_note: str = ""                        # beside it: "Puts every file back where it was."


class _TickBox(QAbstractButton):
    """A row's tick (DesktopB .ck: 18 px, a 1.5 px amber border, amber with a dark check when ticked): NoFocus, a
    click toggles it - never the focus, never a key."""

    SIDE = 18
    HIT = 26                   # the area that takes the click, the box centred in it

    def __init__(self, number: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.number = number
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(self.HIT, self.HIT)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return QSize(self.HIT, self.HIT)

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            side = float(self.SIDE)
            box = QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)
            if not self.isEnabled():
                painter.setOpacity(0.45)
            painter.setPen(QPen(QColor(holo.AMBER), 1.5))
            painter.setBrush(QColor(holo.AMBER) if self.isChecked() else Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box.adjusted(0.75, 0.75, -0.75, -0.75), shape_radius(5), shape_radius(5))
            if self.isChecked():
                holo.paint_icon(painter, box.adjusted(3, 3, -3, -3), "check", holo.AMBER_INK, stroke=2.4)
        finally:
            painter.end()


class DesktopCard(ResultCard):
    """A NEEDS YOUR OK card of file steps beside the folder it is about (DesktopB's tidy card; see the module
    docstring): the kicker with its dot, the title, one row per item - a tick box while it waits (``tickToggled``),
    then each row's mark as the batch goes -, the note, the buttons (``buttonClicked``: Not now, "Move 5 files" -
    disabled while nothing is ticked -, Stop) and the Undo link with its note on the stamp. Tool, frameless, on top,
    never the focus (ResultCard's flags); every button and tick box NoFocus, acting on click. ``set_desk(content)``;
    ``desk()``; ``ticks()``; ``buttons()`` (the link too). ``set_room(height)``: the most it may take (a task's card, which
    stays under the HUD's bar): when its rows don't fit they scroll in what is left, its title and buttons in view."""

    tickToggled = Signal(int, bool)

    TITLE_LINES = 2
    NOTE_LINES = 3
    KICKER_LINES = 2

    def __init__(self, *, native: HudNative | None = None, hide_from_capture: bool = True) -> None:
        super().__init__(native=native, hide_from_capture=hide_from_capture)
        self._desk = DeskContent("", "")
        self._ticks: dict[int, _TickBox] = {}
        self._desk_buttons: dict[str, holo.HoloButton] = {}
        self._button_kinds: list[tuple[str, int]] = []      # (key, size) of the buttons now: kept while they stay
        self._name_font = hud.body_font(12)            # DesktopB .prow: 12.5 px
        self._to_font = hud.body_font(12)
        self._flag_font = hud.mono_font(9, 500, 0.12)
        self._words_font = hud.body_font(12)
        self._note_font = hud.body_font(12)
        self._row_rects: dict[int, QRectF] = {}
        self._room = 0                                 # the most it may take (0: all it wants)
        self._row_clip = QRectF()                      # where its rows show, when they scroll
        self._rows_scroll = 0
        self._row_bar: QScrollBar | None = None
        self.setFixedSize(DESK_WIDTH, 120)

    def set_room(self, height: int) -> None:
        height = max(0, int(height))
        if height != self._room:
            self._room = height
            self._relayout()

    def rows_scroll(self) -> QScrollBar | None:
        """Its rows' scroll bar while they scroll (tests and the harness)."""
        return self._row_bar if self._row_bar is not None and not self._row_bar.isHidden() else None

    def wheelEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        bar = self.rows_scroll()
        if bar is None:
            super().wheelEvent(event)
            return
        bar.setValue(bar.value() - round(event.angleDelta().y() / 120 * DESK_ROW))
        event.accept()

    def _on_rows_scrolled(self, value: int) -> None:
        if value != self._rows_scroll:
            self._rows_scroll = int(value)
            self._relayout()

    def desk(self) -> DeskContent:
        return self._desk

    def ticks(self) -> dict[int, _TickBox]:
        return dict(self._ticks)

    def buttons(self) -> dict[str, holo.HoloButton]:
        return dict(self._desk_buttons)

    def row_buttons(self) -> dict[str, holo.HoloButton]:
        return {}

    def keyboard_controls(self) -> list[QAbstractButton]:
        """p2r-10: its ticks (by row) then its buttons and the Undo link - the shown, enabled ones."""
        ticks = [self._ticks[number] for number in sorted(self._ticks)]
        return [control for control in [*ticks, *self._desk_buttons.values()]
                if control.isVisibleTo(self) and control.isEnabled()]

    def set_desk(self, content: DeskContent) -> None:
        self._desk = content
        self._content = CardContent(content.kicker, content.title, note=content.note,
                                    tone=TONE_AMBER if content.tone == TONE_AMBER else TONE_CYAN)
        wanted = [row.number for row in content.rows if row.mark == MARK_TICK]
        if sorted(self._ticks) != sorted(wanted):
            for box in self._ticks.values():
                box.hide()
                box.deleteLater()
            self._ticks = {}
            for number in wanted:
                box = _TickBox(number, self)
                box.toggled.connect(partial(self._on_tick, number))
                box.show()
                self._ticks[number] = box
        for row in content.rows:
            box = self._ticks.get(row.number)
            if box is not None:
                box.blockSignals(True)
                box.setChecked(row.ticked)
                box.blockSignals(False)
                box.setAccessibleName(("Leave out " if row.ticked else "Include ") + row.name)
        wanted_buttons = [(spec.key, spec.text, spec.variant, holo.SIZE_MD, spec.enabled) for spec in content.buttons]
        if content.link is not None:
            wanted_buttons.append((content.link[0], content.link[1], holo.LINK_CYAN, holo.SIZE_SM, True))
        if [(key, size) for key, _text, _variant, size, _on in wanted_buttons] == self._button_kinds:
            # The same buttons (a row ended while the batch runs): kept, changed in place - a click pressed on Stop
            # before the refresh is still heard at its release (p2r-13).
            for key, text, variant, _size, enabled in wanted_buttons:
                button = self._desk_buttons[key]
                if button.text() != text:
                    button.setText(text)
                    button.setAccessibleName(text)
                    button.updateGeometry()
                button.set_variant(variant)
                button.setEnabled(enabled)
        else:
            for button in self._desk_buttons.values():
                button.hide()
                button.deleteLater()
            self._desk_buttons = {}
            for key, text, variant, size, enabled in wanted_buttons:
                button = self._new_button(key, text, variant, size, text)
                button.setEnabled(enabled)
                self._desk_buttons[key] = button
            self._button_kinds = [(key, size) for key, _text, _variant, size, _on in wanted_buttons]
        self.setAccessibleName(content.title)
        self.setAccessibleDescription(" ".join(part for part in (content.kicker, content.note, content.link_note)
                                               if part))
        self._relayout()
        self._keyboard_refresh()                        # p2r-10: while it has the keyboard, new controls take Tab
        self.shapeChanged.emit()

    def _on_tick(self, number: int, checked: bool) -> None:
        self.tickToggled.emit(number, bool(checked))

    def _inner(self) -> float:
        return DESK_WIDTH - 2 * CARD_PAD[1]

    def _wrap_desk(self, text: str, font: Any, lines: int, width: float | None = None) -> list[str]:
        return offer_view.wrap_lines(text, font, self._inner() if width is None else width, lines) if text else []

    def _title_lines(self) -> list[str]:
        return self._wrap_desk(self._desk.title, self._title_font, self.TITLE_LINES) or [""]

    def _kicker_lines(self) -> list[str]:
        """The kicker in caps on one line, or two when it is long (a partial stamp with two reasons): broken at its
        middle dots first."""
        text = self._desk.kicker.upper()
        room = self._inner() - 14
        metrics = QFontMetricsF(self._kicker_font)
        if metrics.horizontalAdvance(text) <= room:
            return [text]
        parts, lines = text.split(SEP_DOT), [""]
        for part in parts:
            trial = f"{lines[-1]}{SEP_DOT}{part}" if lines[-1] else part
            if metrics.horizontalAdvance(trial) <= room or not lines[-1]:
                lines[-1] = trial
            else:
                lines.append(part)
        if len(lines) > self.KICKER_LINES or any(metrics.horizontalAdvance(line) > room for line in lines):
            return offer_view.wrap_lines(text, self._kicker_font, room, self.KICKER_LINES)
        return lines

    def _row_height(self, row: DeskRow) -> int:
        return DESK_ROW + (DESK_FLAGS_LINE if row.flags else 0) + (DESK_WORDS_LINE if row.words else 0)

    def _relayout(self) -> None:
        content = self._desk
        if not hasattr(self, "_desk_buttons"):
            super()._relayout()
            return
        height = self._lay_out(0)
        rows = sum(self._row_height(row) for row in content.rows)
        view = max(2 * DESK_ROW, rows - (height - self._room))
        if self._room and height > self._room and view < rows:
            height = self._lay_out(view)
        self.setFixedSize(DESK_WIDTH, math.ceil(height))
        self.update()

    def _keep_at_work_in_view(self, view: int, rows: int) -> None:
        """The row on its way stays in view while the batch goes; and nothing scrolls past the last row."""
        top = 0
        for row in self._desk.rows:
            height = self._row_height(row)
            if row.mark == MARK_NOW:
                self._rows_scroll = min(self._rows_scroll, top) if top < self._rows_scroll else max(
                    self._rows_scroll, top + height - view)
                break
            top += height
        self._rows_scroll = max(0, min(self._rows_scroll, rows - view))

    def _place_row_bar(self, top: float, view: int, rows: int) -> None:
        bar = self._row_bar
        if not view:
            if bar is not None:
                bar.hide()
            return
        if bar is None:
            bar = self._row_bar = QScrollBar(Qt.Orientation.Vertical, self)
            bar.setStyleSheet(_SCROLL_STYLE)
            bar.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            bar.valueChanged.connect(self._on_rows_scrolled)
        bar.blockSignals(True)
        bar.setRange(0, rows - view)
        bar.setPageStep(view)
        bar.setSingleStep(DESK_ROW)
        bar.setValue(self._rows_scroll)
        bar.blockSignals(False)
        bar.setGeometry(round(CARD_PAD[1] + self._inner() - 8), round(top), 8, view)
        bar.show()

    def _lay_out(self, view: int) -> float:
        """Everything in its place; its height. ``view``: the height its rows scroll in (0: all of them show)."""
        content = self._desk
        pad_v, pad_h = CARD_PAD
        inner = self._inner()
        rects: dict[str, QRectF] = {}
        y = float(pad_v)
        kicker = len(self._kicker_lines())
        rects["kicker"] = QRectF(pad_h, y, inner, 18 * kicker - 4)
        y += 18 * kicker - 4 + 6
        title = self._title_lines()
        rects["title"] = QRectF(pad_h, y, inner, 24 * len(title))
        y += 24 * len(title)
        self._row_rects = {}
        self._row_clip = QRectF()
        if content.rows:
            y += 10
            top = y
            total = sum(self._row_height(row) for row in content.rows)
            if view:
                self._keep_at_work_in_view(view, total)
            for row in content.rows:
                height = self._row_height(row)
                box = QRectF(pad_h, y - (self._rows_scroll if view else 0), inner - (DESK_BAR if view else 0), height)
                self._row_rects[row.number] = box
                tick = self._ticks.get(row.number)
                if tick is not None:
                    side = _TickBox.HIT
                    tick.setGeometry(round(box.left() + DESK_SLOT / 2 - side / 2),
                                     round(box.top() + DESK_ROW / 2 - side / 2), side, side)
                    tick.setVisible(not view or top <= box.top() <= top + view - DESK_ROW)
                y += height
            self._place_row_bar(top, view, total)
            if view:
                y = top + view
                self._row_clip = QRectF(pad_h, top, inner, view)
        note = self._wrap_desk(content.note, self._note_font, self.NOTE_LINES)
        if note:
            y += 8
            rects["note"] = QRectF(pad_h, y, inner, 18 * len(note))
            y += 18 * len(note)
        actions = [spec for spec in content.buttons]
        if actions:
            y += 14
            margin = holo.HoloButton.MARGIN
            x = pad_h - margin
            right = DESK_WIDTH - pad_h + margin
            for spec in actions:
                button = self._desk_buttons.get(spec.key)
                if button is None or spec.right:
                    continue
                hint = button.sizeHint()
                button.setGeometry(round(x), round(y) - margin, hint.width(), hint.height())
                x += hint.width() - 2 * margin + holo.BUTTON_GAP
            for spec in reversed(actions):
                button = self._desk_buttons.get(spec.key)
                if button is None or not spec.right:
                    continue
                hint = button.sizeHint()
                right -= hint.width()
                button.setGeometry(round(right), round(y) - margin, hint.width(), hint.height())
                right += 2 * margin - holo.BUTTON_GAP
            rects["buttons"] = QRectF(pad_h, y, inner, holo.SIZE_MD)
            y += holo.SIZE_MD
        if content.link is not None:
            y += 12
            link = self._desk_buttons.get(content.link[0])
            margin = holo.HoloButton.MARGIN
            hint = link.sizeHint() if link is not None else QSize(0, 0)
            room = inner - (hint.width() - 2 * margin) - 12
            lines = self._wrap_desk(content.link_note, self._note_font, 2, room) if content.link_note else []
            height = max(holo.SIZE_SM, 18 * len(lines))
            if link is not None:
                link.setGeometry(round(pad_h - margin), round(y + (height - hint.height()) / 2), hint.width(),
                                 hint.height())
            rects["link"] = QRectF(pad_h, y, inner, height)
            rects["link_note"] = QRectF(pad_h + hint.width() - 2 * margin + 12, y + (height - 18 * len(lines)) / 2,
                                        room, 18 * len(lines))
            y += height
        self._rows = rects
        return y + pad_v

    def row_rect(self, name: str) -> QRectF:
        if name.startswith("row:") and name[4:].isdigit():
            return QRectF(self._row_rects.get(int(name[4:]), QRectF()))
        return super().row_rect(name)

    def _columns(self, box: QRectF) -> tuple[QRectF, QRectF, QRectF]:
        """A row's name and "to" columns on its first line, and the line under them (flags, words)."""
        left = box.left() + DESK_SLOT + DESK_GAP
        name = QRectF(left, box.top(), DESK_NAME, DESK_ROW)
        to = QRectF(left + DESK_NAME + DESK_GAP, box.top(), box.right() - (left + DESK_NAME + DESK_GAP), DESK_ROW)
        under = QRectF(left, box.top() + DESK_ROW - 6, box.right() - left, box.height() - DESK_ROW + 6)
        return name, to, under

    def cut_texts(self) -> list[str]:
        """The words this card cuts or crowds now (none for the plans it is built for; tests and the harness)."""
        content = self._desk
        inner = self._inner()
        cut: list[str] = []
        kicker = self._kicker_lines()
        joined = SEP_DOT.join(kicker) == content.kicker.upper() and all(
            QFontMetricsF(self._kicker_font).horizontalAdvance(line) <= inner - 14 + 0.5 for line in kicker)
        if content.kicker and not joined and not _whole(content.kicker.upper(), kicker, self._kicker_font,
                                                        inner - 14):
            cut.append("kicker")
        if content.title and not _whole(content.title, self._title_lines(), self._title_font, inner):
            cut.append("title")
        note = self._wrap_desk(content.note, self._note_font, self.NOTE_LINES)
        if content.note and not _whole(content.note, note, self._note_font, inner):
            cut.append("note")
        names, tos = QFontMetricsF(self._name_font), QFontMetricsF(self._to_font)
        flags, words = QFontMetricsF(self._flag_font), QFontMetricsF(self._words_font)
        for row in content.rows:
            box = self._row_rects.get(row.number, QRectF())
            name, to, under = self._columns(box)
            if names.horizontalAdvance(row.name) > name.width() or \
                    tos.horizontalAdvance(f"\u2192 {row.to}" if row.to else "") > to.width():
                cut.append(f"row:{row.number}")
            if (row.flags and flags.horizontalAdvance(row.flags) > under.width()) or \
                    (row.words and words.horizontalAdvance(row.words) > under.width()):
                cut.append(f"row:{row.number}:under")
        visible = [button for button in self._desk_buttons.values() if button.isVisibleTo(self)]
        for index, first in enumerate(visible):
            for second in visible[index + 1:]:
                if first.geometry().adjusted(holo.HoloButton.MARGIN, 0, -holo.HoloButton.MARGIN, 0).intersects(
                        second.geometry().adjusted(holo.HoloButton.MARGIN, 0, -holo.HoloButton.MARGIN, 0)):
                    cut.append("buttons")
        return cut

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        content = self._desk
        tone = content.tone if content.tone in _DESK_LOOKS else TONE_AMBER
        fill, border, ink_name, name_ink, to_ink, struck_ink = _DESK_LOOKS[tone]
        ink = QColor(ink_name)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(self.rect())
            paint_card_frame(painter, rect, fill, border, ink, tone)
            align = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            kicker = self.row_rect("kicker")
            dot = QPointF(kicker.left() + 3, kicker.top() + 7)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(holo.alpha(ink, 0.3))
            painter.drawEllipse(dot, 5.0, 5.0)
            painter.setBrush(ink)
            painter.drawEllipse(dot, 3.0, 3.0)
            painter.setFont(self._kicker_font)
            painter.setPen(ink)
            metrics = QFontMetricsF(self._kicker_font)
            for index, line in enumerate(self._kicker_lines()):
                room = QRectF(kicker.left() + 14, kicker.top() + 18 * index, kicker.width() - 14, 14)
                painter.drawText(room, align, metrics.elidedText(line, Qt.TextElideMode.ElideRight, room.width()))
            title = self.row_rect("title")
            painter.setFont(self._title_font)
            painter.setPen(QColor(holo.AMBER_TX if tone == TONE_AMBER else holo.INK_1))
            for index, line in enumerate(self._title_lines()):
                painter.drawText(QRectF(title.left(), title.top() + 24 * index, title.width(), 24), align, line)
            scrolls = not self._row_clip.isEmpty()
            if scrolls:
                painter.save()
                painter.setClipRect(self._row_clip)
            for row in content.rows:
                self._paint_desk_row(painter, row, tone, ink, QColor(name_ink), QColor(to_ink), QColor(struck_ink),
                                     align)
            if scrolls:
                painter.restore()
            note = self.row_rect("note")
            painter.setFont(self._note_font)
            painter.setPen(QColor(_DESK_TEXT_TONES.get(content.note_tone, holo.INK_3)))
            for index, line in enumerate(self._wrap_desk(content.note, self._note_font, self.NOTE_LINES)):
                painter.drawText(QRectF(note.left(), note.top() + 18 * index, note.width(), 18), align, line)
            link = self.row_rect("link_note")
            if content.link_note and not link.isEmpty():
                painter.setPen(QColor(holo.INK_3))
                for index, line in enumerate(self._wrap_desk(content.link_note, self._note_font, 2, link.width())):
                    painter.drawText(QRectF(link.left(), link.top() + 18 * index, link.width(), 18), align, line)
        finally:
            painter.end()

    def _paint_desk_row(self, painter: QPainter, row: DeskRow, tone: str, ink: QColor, name_ink: QColor,
                        to_ink: QColor, struck_ink: QColor, align: int) -> None:
        box = self._row_rects.get(row.number)
        if box is None:
            return
        painter.setPen(QPen(holo.alpha(ink, 0.16), 1.0))
        painter.drawLine(QPointF(box.left(), box.top() + 0.5), QPointF(box.right(), box.top() + 0.5))
        slot = QRectF(box.left(), box.top() + (DESK_ROW - DESK_SLOT) / 2, DESK_SLOT, DESK_SLOT)
        self._paint_mark(painter, row.mark, slot, ink)
        name, to, under = self._columns(box)
        for text, font, rect, colour in ((row.name, self._name_font, name, name_ink),
                                         (f"\u2192 {row.to}" if row.to else "", self._to_font, to, to_ink)):
            if not text:
                continue
            shown = QFont(font)
            shown.setStrikeOut(row.struck)
            painter.setFont(shown)
            painter.setPen(struck_ink if row.struck else colour)
            painter.drawText(rect, align, QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideMiddle,
                                                                         rect.width()))
        y = under.top()
        if row.flags:
            painter.setFont(self._flag_font)
            painter.setPen(holo.alpha(ink, 0.85))
            line = QRectF(under.left(), y, under.width(), DESK_FLAGS_LINE)
            painter.drawText(line, align, QFontMetricsF(self._flag_font).elidedText(
                row.flags, Qt.TextElideMode.ElideRight, line.width()))
            y += DESK_FLAGS_LINE
        if row.words:
            painter.setFont(self._words_font)
            painter.setPen(QColor(_DESK_TEXT_TONES.get(row.words_tone, holo.ALERT_TX)))
            line = QRectF(under.left(), y, under.width(), DESK_WORDS_LINE)
            painter.drawText(line, align, QFontMetricsF(self._words_font).elidedText(
                row.words, Qt.TextElideMode.ElideRight, line.width()))

    def _paint_mark(self, painter: QPainter, mark: str, slot: QRectF, ink: QColor) -> None:
        """A row's mark (the tick box itself is its own widget): done (a mint check), on its way (a dot), not done
        (a coral cross), left unticked (an idle box), can't go (a coral dash)."""
        painter.save()
        try:
            if mark == MARK_DONE:
                holo.paint_icon(painter, slot.adjusted(1, 1, -1, -1), "check", holo.OK, stroke=2.2)
            elif mark == MARK_NOW:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(holo.alpha(ink, 0.8))
                painter.drawEllipse(slot.center(), 3.0, 3.0)
            elif mark == MARK_FAIL:
                holo.paint_icon(painter, slot.adjusted(3, 3, -3, -3), "close", holo.ALERT_TX, stroke=2.0)
            elif mark == MARK_IDLE:
                painter.setPen(QPen(holo.alpha(QColor("#8A7B62"), 0.6), 1.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(slot.adjusted(0.75, 0.75, -0.75, -0.75), 5, 5)
            elif mark == MARK_INFO:
                painter.setPen(QPen(QColor(holo.ALERT_TX), 2.0))
                painter.drawLine(QPointF(slot.left() + 4, slot.center().y()),
                                 QPointF(slot.right() - 4, slot.center().y()))
        finally:
            painter.restore()


# --------------------------------------------------------------------------
# A task's feed: the plan panel and its cards (the agent, part A3)
# --------------------------------------------------------------------------

STEP_TODO, STEP_DOING, STEP_DONE, STEP_FAILED = "todo", "doing", "done", "failed"    # agent.tools' plan states
PANEL_WIDTH = 400
PANEL_MIN_WIDTH = 300
PANEL_GAP = 12                 # from the bar and the chips above it, the window beside it and a card
PANEL_PAD = (12, 14)           # vertical, horizontal
PANEL_HEAD = 18                # its header's line
PANEL_SLOT = 16                # a row's mark
PANEL_SLOT_GAP = 8
PANEL_LINE = 20                # a row's line
PANEL_ROW_LINES = 2
PANEL_ROW_GAP = 3
PANEL_MORE = 20                # "+N more"
PANEL_ACTIVITY = 32            # the activity line, a hairline above it
PANEL_MAX_ROWS = 8
PANEL_COMPACT = PANEL_PAD[0] * 2 + PANEL_HEAD + 8 + PANEL_LINE + PANEL_ACTIVITY     # the least it takes with a row
MORE_TEXT = "+{count} more"
STOP_TEXT = "Stop"
SHOW_TEXT = "Show"
PAUSE_TEXT, RESUME_TEXT = "Pause", "Resume"   # a task that fills in pages: its web and drive calls held, or let go
PANEL_BUTTON_SIZE = 26         # their drawn height
TASK_CARD_WIDTH = DESK_WIDTH
TASK_CARD_MIN_WIDTH = 320
TASK_CARD_MIN_BODY = 64        # at least this much of its text shows, whatever the room
TASK_LINE = 21
TASK_ROW = 40                  # an output: its name, its two links
TASK_ROW_NOTE = 18             # ... and any plain words under it
FIELD_GAP = 10                 # a Send card's value rows: between them
FIELD_LABEL = 18               # ... a row's label line
FIELD_TAG = 22                 # ... its tag, when it has one
EMPTY_VALUE = "(empty)"
_ROW_INK = {STEP_TODO: holo.INK_4, STEP_DOING: holo.HOLO, STEP_DONE: holo.INK_2, STEP_FAILED: holo.ALERT_TX}
_SCROLL_STYLE = ("QScrollArea { background: transparent; border: 0; } "
                 "QScrollBar:vertical { background: transparent; width: 8px; margin: 0; } "
                 "QScrollBar::handle:vertical { background: rgba(60, 211, 238, 90); min-height: 24px; "
                 "border-radius: 3px; } "
                 "QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; } "
                 "QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }")


@dataclass(frozen=True)
class PlanRow:
    text: str
    state: str = STEP_TODO


@dataclass(frozen=True)
class PanelContent:
    head: str = ""                     # "WORKING - 3 OF 6 - 2:14"
    tone: str = TONE_CYAN              # cyan; amber only while a card waits; done (mint) or coral once stamped
    rows: tuple[PlanRow, ...] = ()
    activity: str = ""                 # Jarvis's own few words: "Reading www.example.org"


def panel_rows(rows: Sequence[PlanRow], count: int) -> tuple[list[PlanRow], int]:
    """At most ``count`` of ``rows`` around the step at work (two before it), and how many are not among them."""
    rows = list(rows)
    if len(rows) <= count:
        return rows, 0
    at = next((index for index, row in enumerate(rows) if row.state == STEP_DOING), None)
    if at is None:
        at = next((index for index, row in enumerate(rows) if row.state == STEP_TODO), len(rows) - 1)
    start = max(0, min(at - min(2, count - 1), len(rows) - count))
    return rows[start:start + count], len(rows) - count


class PlanPanel(_OverlayWindow):
    """See the module docstring: it paints; only ``PanelButtons`` over it takes a click."""

    shapeChanged = Signal()

    def __init__(self, *, native: HudNative | None = None, hide_from_capture: bool = True) -> None:
        super().__init__(DECOR_FLAGS, native, hide_from_capture)
        self.setObjectName("JarvisPlan")
        self.setWindowTitle("Jarvis")
        self._content = PanelContent()
        self._head_font = hud.mono_font(10, 500, 0.12)
        self._row_font = hud.body_font(13)
        self._more_font = hud.mono_font(10, 500, 0.12)
        self._width = PANEL_WIDTH
        self._max_height = 0                # 0: no limit
        self._head_room = 0                 # what the buttons over its header take
        self._shown: list[tuple[PlanRow, list[str]]] = []
        self._more = 0
        self.setFixedSize(PANEL_WIDTH, PANEL_COMPACT)

    def content(self) -> PanelContent:
        return self._content

    def set_panel(self, content: PanelContent) -> None:
        self._content = content
        self._relayout()
        self.update()
        self.shapeChanged.emit()            # its tone may have changed

    def set_head(self, head: str) -> None:
        """The clock's tick: only its header repaints."""
        if head != self._content.head:
            self._content = PanelContent(head, self._content.tone, self._content.rows, self._content.activity)
            self.update(0, 0, self.width(), PANEL_PAD[0] + PANEL_HEAD + 2)

    def set_limits(self, width: int, max_height: int = 0) -> None:
        self._width = max(PANEL_MIN_WIDTH, int(width))
        self._max_height = max(0, int(max_height))
        self._relayout()

    def set_head_room(self, room: int) -> None:
        if room != self._head_room:
            self._head_room = int(room)
            self.update()

    def shown_rows(self) -> list[str]:
        """The rows' words on show (tests and the harness)."""
        return [" ".join(lines) for _row, lines in self._shown]

    def more_count(self) -> int:
        return self._more

    def _row_room(self) -> float:
        return self._width - 2 * PANEL_PAD[1] - PANEL_SLOT - PANEL_SLOT_GAP

    def _measure(self, count: int) -> tuple[int, list[tuple[PlanRow, list[str]]], int]:
        rows, more = panel_rows(self._content.rows, count)
        shown = [(row, offer_view.wrap_lines(row.text, self._row_font, self._row_room(), PANEL_ROW_LINES) or [""])
                 for row in rows]
        height = PANEL_PAD[0] * 2 + PANEL_HEAD + PANEL_ACTIVITY + (8 if shown else 0)
        height += sum(PANEL_LINE * len(lines) + PANEL_ROW_GAP for _row, lines in shown)
        return height + (PANEL_MORE if more else 0), shown, more

    def _relayout(self) -> None:
        count = PANEL_MAX_ROWS
        height, shown, more = self._measure(count)
        while self._max_height and height > self._max_height and count > 1:
            count -= 1
            height, shown, more = self._measure(count)
        self._shown, self._more = shown, more
        if (self._width, height) != (self.width(), self.height()):
            self.setFixedSize(self._width, height)
            self.shapeChanged.emit()

    def glow(self) -> Glow:
        tone = TONE_AMBER if self._content.tone == TONE_AMBER else TONE_CYAN
        return Glow(self.geometry(), shape_radius(CARD_RADIUS), GLOW_CARD, tone)

    def cut_texts(self) -> list[str]:
        """Words it cuts now: its header or its activity line (a row's third line goes on purpose, with an ellipsis)."""
        cut = []
        room = self.width() - 2 * PANEL_PAD[1] - self._head_room
        if QFontMetricsF(self._head_font).horizontalAdvance(self._content.head) > room:
            cut.append("head")
        room = self.width() - 2 * PANEL_PAD[1] - 14
        if QFontMetricsF(self._row_font).horizontalAdvance(self._content.activity) > room:
            cut.append("activity")
        return cut

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        content = self._content
        tone = content.tone if content.tone in _DESK_LOOKS else TONE_CYAN
        fill, border, ink, *_rest = _DESK_LOOKS[tone]
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(self.rect())
            paint_card_frame(painter, rect, fill, border, ink, tone, scan=False, brackets=False)
            pad_v, pad_h = PANEL_PAD
            align = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            painter.setFont(self._head_font)
            painter.setPen(QColor(ink))
            room = self.width() - 2 * pad_h - self._head_room
            painter.drawText(QRectF(pad_h, pad_v, room, PANEL_HEAD), align, QFontMetricsF(self._head_font).elidedText(
                content.head, Qt.TextElideMode.ElideRight, room))
            y = pad_v + PANEL_HEAD + 8.0
            for row, lines in self._shown:
                self._paint_mark(painter, row.state, QRectF(pad_h, y + 2, PANEL_SLOT, PANEL_SLOT), tone)
                painter.setFont(self._row_font)
                painter.setPen(QColor(holo.AMBER_TX if row.state == STEP_DOING and tone == TONE_AMBER
                                      else _ROW_INK.get(row.state, holo.INK_3)))
                for index, line in enumerate(lines):
                    painter.drawText(QRectF(pad_h + PANEL_SLOT + PANEL_SLOT_GAP, y + PANEL_LINE * index,
                                            self._row_room(), PANEL_LINE), align, line)
                y += PANEL_LINE * len(lines) + PANEL_ROW_GAP
            if self._more:
                painter.setFont(self._more_font)
                painter.setPen(QColor(holo.INK_4))
                painter.drawText(QRectF(pad_h + PANEL_SLOT + PANEL_SLOT_GAP, y, self._row_room(), PANEL_MORE), align,
                                 MORE_TEXT.format(count=self._more))
            line_y = self.height() - pad_v - PANEL_ACTIVITY + 8.5
            painter.setPen(QPen(holo.alpha(ink, 0.16), 1.0))
            painter.drawLine(QPointF(pad_h, line_y), QPointF(self.width() - pad_h, line_y))
            text_y = line_y + 5
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(ink))
            painter.drawEllipse(QPointF(pad_h + 3, text_y + PANEL_LINE / 2), 2.5, 2.5)
            painter.setFont(self._row_font)
            painter.setPen(QColor(holo.INK_3))
            room = self.width() - 2 * pad_h - 14
            painter.drawText(QRectF(pad_h + 14, text_y, room, PANEL_LINE), align,
                             QFontMetricsF(self._row_font).elidedText(content.activity, Qt.TextElideMode.ElideRight, room))
        finally:
            painter.end()

    @staticmethod
    def _paint_mark(painter: QPainter, state: str, slot: QRectF, tone: str) -> None:
        painter.save()
        try:
            center = slot.center()
            if state == STEP_DONE:
                holo.paint_icon(painter, slot.adjusted(1, 1, -1, -1), "check", holo.OK, stroke=2.4)
            elif state == STEP_FAILED:
                holo.paint_icon(painter, slot.adjusted(2, 2, -2, -2), "close", holo.ALERT_TX, stroke=2.2)
            elif state == STEP_DOING:
                ink = QColor(holo.AMBER if tone == TONE_AMBER else holo.HOLO)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(holo.alpha(ink, 0.3))
                painter.drawEllipse(center, 6.0, 6.0)
                painter.setBrush(ink)
                painter.drawEllipse(center, 3.5, 3.5)
            else:
                painter.setPen(QPen(holo.alpha(QColor(holo.INK_4), 0.7), 1.2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(center, 3.5, 3.5)
        finally:
            painter.restore()


class PanelButtons(_OverlayWindow):
    """The small window over the panel's header that takes clicks: Show (only while the watch window is hidden) and Stop
    (only while a task runs). Never the focus: its buttons are NoFocus and act on a click."""

    stopClicked = Signal()
    showClicked = Signal()
    pauseClicked = Signal()
    resumeClicked = Signal()

    def __init__(self, *, native: HudNative | None = None, hide_from_capture: bool = True) -> None:
        super().__init__(HUD_FLAGS, native, hide_from_capture)
        self.setObjectName("JarvisPlanButtons")
        self.setWindowTitle("Jarvis")
        self._fill = holo.TILE
        self.show_button = holo.HoloButton(SHOW_TEXT, holo.GHOST, size=PANEL_BUTTON_SIZE, parent=self)
        self.pause_button = holo.HoloButton(PAUSE_TEXT, holo.GHOST, size=PANEL_BUTTON_SIZE, parent=self)
        self.resume_button = holo.HoloButton(RESUME_TEXT, holo.GHOST, size=PANEL_BUTTON_SIZE, parent=self)
        self.stop_button = holo.HoloButton(STOP_TEXT, holo.DANGER_GHOST, size=PANEL_BUTTON_SIZE, parent=self)
        for button, signal, words in ((self.show_button, self.showClicked, "Show the window Jarvis reads in"),
                                      (self.pause_button, self.pauseClicked, "Pause the task's pages"),
                                      (self.resume_button, self.resumeClicked, "Resume the task's pages"),
                                      (self.stop_button, self.stopClicked, "Stop the task")):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setAccessibleName(words)
            button.clicked.connect(signal)
        self.set_buttons(False, False)

    def set_buttons(self, stop: bool, show: bool, tone: str = TONE_CYAN, pause: str = "") -> None:
        """``pause``: "pause" (Pause shows), "resume" (Resume shows) or "" (neither: a task that fills in no pages)."""
        self.stop_button.setVisible(bool(stop))
        self.show_button.setVisible(bool(show))
        self.pause_button.setVisible(bool(stop) and pause == "pause")
        self.resume_button.setVisible(bool(stop) and pause == "resume")
        self._fill = _DESK_LOOKS.get(tone, _DESK_LOOKS[TONE_CYAN])[0]
        x = 0
        high = 0
        for button in (self.show_button, self.pause_button, self.resume_button, self.stop_button):
            if button.isHidden():
                continue
            hint = button.sizeHint()
            button.setGeometry(x, 0, hint.width(), hint.height())
            x += hint.width() - 2
            high = max(high, hint.height())
        self.setFixedSize(max(1, x + 2), max(1, high))
        self.update()

    def any_shown(self) -> bool:
        return any(not button.isHidden() for button in (self.stop_button, self.show_button, self.pause_button,
                                                         self.resume_button))

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(self._fill))
        painter.end()


class _PlainBody(QWidget):
    """Plain text that wraps at word boundaries, or anywhere in an address too long for a line: never HTML, every
    character of it on show (nothing is cut). As tall as it needs."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._text = ""
        self._font = hud.body_font(14)
        self._ink = QColor(holo.INK_1)
        self._layout: QTextLayout | None = None
        self._laid = (-1, "")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_text(self, text: str, ink: str) -> None:
        self._text, self._ink = text, QColor(ink)
        self._laid = (-1, "")
        self.update()

    def text(self) -> str:
        return self._text

    def _lay_out(self, width: int) -> int:
        """Its lines at ``width``: their height."""
        layout = QTextLayout(self._text, self._font)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        y = 0.0
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(1.0, float(width)))
            line.setPosition(QPointF(0.0, y))
            y += TASK_LINE
        layout.endLayout()
        self._layout = layout
        self._laid = (width, self._text)
        return math.ceil(y)

    def height_for(self, width: int) -> int:
        return self._lay_out(width) if self._text else 0

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        if not self._text:
            return
        if self._laid != (self.width(), self._text):
            self._lay_out(self.width())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(self._ink)
        self._layout.draw(painter, QPointF(0.0, 0.0))
        painter.end()


@dataclass(frozen=True)
class TaskRow:
    """One of a task's outputs on its result card: its name, the keys its two links say (``buttonClicked``) and any
    plain words under it (``note``: a page Jarvis wrote)."""

    name: str
    show_key: str = ""
    folder_key: str = ""
    note: str = ""


@dataclass(frozen=True)
class TaskField:
    """One row of a Send card (agent_feed, from agent.drive.CardLine): a field's label and the value exactly as it goes,
    or one plain line (``label`` ""): where it goes, what the page set itself. ``tag``: mono caps under it, and
    ``amber``: it needs the owner's eye (a value from their mail, files or calendar; a form going elsewhere)."""

    label: str
    value: str = ""
    tag: str = ""
    amber: bool = False


@dataclass(frozen=True)
class TaskContent:
    kicker: str
    body: str = ""
    tone: str = TONE_CYAN
    buttons: tuple[CardButton, ...] = ()
    note: str = ""
    rows: tuple[TaskRow, ...] = ()
    show_text: str = SHOW_TEXT
    folder_text: str = "Folder"
    fields: tuple[TaskField, ...] = ()     # a Send card's rows, under its words (they scroll with them)


def _laid_lines(text: str, font: QFont, width: float, line: float) -> tuple[QTextLayout, float]:
    """``text`` wrapped at word boundaries, or anywhere in a long word: every character on show."""
    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    layout.beginLayout()
    y = 0.0
    while True:
        made = layout.createLine()
        if not made.isValid():
            break
        made.setLineWidth(max(1.0, float(width)))
        made.setPosition(QPointF(0.0, y))
        y += line
    layout.endLayout()
    return layout, y


class _FieldRow(QWidget):
    """One TaskField: its label (small), the value whole and wrapped, never cut, and its tag in amber caps."""

    def __init__(self, item: TaskField, parent: QWidget) -> None:
        super().__init__(parent)
        self.item = item
        self._label_font = hud.body_font(12)
        self._value_font = hud.body_font(14)
        self._tag_font = hud.mono_font(10, 500, 0.12)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAccessibleName(item.label or item.value)
        self.setAccessibleDescription(f"{item.value} {item.tag}".strip() if item.label else item.tag)

    def value_text(self) -> str:
        return (self.item.value or EMPTY_VALUE) if self.item.label else self.item.value

    def height_for(self, width: int) -> int:
        height = FIELD_LABEL if self.item.label else 0
        height += _laid_lines(self.value_text(), self._value_font, width, TASK_LINE)[1]
        return math.ceil(height + (FIELD_TAG if self.item.tag else 0))

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        item = self.item
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            width = self.width()
            y = 0.0
            if item.label:
                painter.setFont(self._label_font)
                painter.setPen(QColor(holo.AMBER_TX2 if item.amber else holo.INK_3))
                painter.drawText(QRectF(0, 0, width, FIELD_LABEL), int(Qt.AlignmentFlag.AlignLeft
                                                                       | Qt.AlignmentFlag.AlignVCenter),
                                 QFontMetricsF(self._label_font).elidedText(item.label, Qt.TextElideMode.ElideRight,
                                                                            width))
                y = FIELD_LABEL
            layout, high = _laid_lines(self.value_text(), self._value_font, width, TASK_LINE)
            empty = item.label and not item.value
            painter.setPen(QColor(holo.INK_3 if empty else holo.AMBER_TX if item.amber else holo.INK_1))
            layout.draw(painter, QPointF(0.0, y))
            y += high
            if item.tag:
                metrics = QFontMetricsF(self._tag_font)
                words = item.tag.upper()
                wide = min(float(width), metrics.horizontalAdvance(words) + 16)
                box = QRectF(0.5, y + 3.5, wide - 1, FIELD_TAG - 6)
                painter.setPen(QPen(holo.alpha(holo.AMBER, 0.7), 1.0))
                painter.setBrush(holo.alpha(holo.AMBER, 0.12))
                painter.drawRoundedRect(box, box.height() / 2, box.height() / 2)
                painter.setFont(self._tag_font)
                painter.setPen(QColor(holo.AMBER_HI))
                painter.drawText(box.adjusted(8, 0, -8, 0), int(Qt.AlignmentFlag.AlignLeft
                                                               | Qt.AlignmentFlag.AlignVCenter),
                                 metrics.elidedText(words, Qt.TextElideMode.ElideRight, max(0.0, wide - 16)))
        finally:
            painter.end()


class _OutputName(QWidget):
    """An output's name, cut in its middle when it must be (its whole name is the tooltip), or its note, smaller."""

    def __init__(self, name: str, parent: QWidget, *, size: int = 13, ink: str = holo.INK_2) -> None:
        super().__init__(parent)
        self._name = name
        self._font = hud.body_font(size)
        self._ink = ink
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        self.setToolTip(hud.plain_tooltip(name))

    def text(self) -> str:
        return self._name

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        painter.setFont(self._font)
        painter.setPen(QColor(self._ink))
        painter.drawText(QRectF(self.rect()), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                         QFontMetricsF(self._font).elidedText(self._name, Qt.TextElideMode.ElideMiddle, self.width()))
        painter.end()


class TaskCard(ResultCard):
    """See the module docstring. Click only: it never takes the keyboard (``keyboard_controls`` offers nothing), so no
    key of the owner's, typed or dictated, can press anything here."""

    def __init__(self, *, native: HudNative | None = None, hide_from_capture: bool = True) -> None:
        super().__init__(native=native, hide_from_capture=hide_from_capture)
        self.setObjectName("JarvisTask")
        self._task = TaskContent("")
        self._card_width = TASK_CARD_WIDTH
        self._max_height = 0
        self._note_font = hud.body_font(13)
        self._column = QWidget()
        self.body = _PlainBody(self._column)
        self._names: list[QWidget] = []
        self._row_notes: dict[int, _OutputName] = {}     # a row's plain words, by its place
        self._fields: list[_FieldRow] = []               # a Send card's rows
        self._column_rows: list[list[QAbstractButton]] = []    # choices in the scrolling column, when the room is short
        self.scroll = QScrollArea(self)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet(_SCROLL_STYLE)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll.verticalScrollBar().setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self._column)
        self.scroll.viewport().setAutoFillBackground(False)
        self._column.setAutoFillBackground(False)        # after setWidget, which turns it on

    def keyboard_controls(self) -> list[QAbstractButton]:
        return []

    def task(self) -> TaskContent:
        return self._task

    def set_task(self, content: TaskContent) -> None:
        self._task = content
        self._content = CardContent(content.kicker, "", tone=content.tone)
        for button in [*self._buttons.values(), *self._row_buttons.values()]:
            button.hide()
            button.deleteLater()
        for name in [*self._names, *self._row_notes.values(), *self._fields]:
            name.hide()
            name.deleteLater()
        self._buttons, self._row_buttons, self._names, self._row_notes = {}, {}, [], {}
        self._fields = [_FieldRow(item, self._column) for item in content.fields]
        for row in self._fields:
            row.show()
        for spec in content.buttons:
            self._buttons[spec.key] = self._new_button(spec.key, spec.text, spec.variant, holo.SIZE_MD, spec.text)
        for index, row in enumerate(content.rows):
            self._names.append(_OutputName(row.name, self._column))
            if row.note:
                self._row_notes[index] = _OutputName(row.note, self._column, size=12, ink=holo.INK_3)
            for key, words in ((row.show_key, content.show_text), (row.folder_key, content.folder_text)):
                if key:
                    button = self._new_button(key, words, holo.LINK_CYAN, holo.SIZE_SM, f"{words}: {row.name}")
                    button.setParent(self._column)
                    button.show()
                    self._row_buttons[key] = button
        self.body.set_text(content.body, holo.AMBER_TX if content.tone == TONE_AMBER else holo.INK_1)
        self.setAccessibleName(content.kicker)
        self.setAccessibleDescription(content.body)
        self._relayout()
        self.shapeChanged.emit()

    def set_limits(self, width: int, max_height: int = 0) -> None:
        self._card_width = max(TASK_CARD_MIN_WIDTH, min(TASK_CARD_WIDTH, int(width)))
        self._max_height = max(0, int(max_height))
        self._relayout()

    def _fit_buttons(self, inner: int) -> None:
        """A choice too long for the card's width shows cut (a model's words, at most 60 characters); its whole words stay
        its tooltip and accessible name, and they are what a click answers."""
        margin = holo.HoloButton.MARGIN
        for spec in self._task.buttons:
            button = self._buttons[spec.key]
            words = spec.text
            button.setText(words)
            while button.sizeHint().width() - 2 * margin > inner and len(words) > 8:
                words = words[:-2].rstrip()
                button.setText(f"{words}...")
            if button.text() != spec.text:
                button.setToolTip(hud.plain_tooltip(spec.text))

    def _button_rows(self, inner: int, *, flow: bool = False) -> list[list[QAbstractButton]]:
        """Its buttons in one row when they fit, else one under another; ``flow`` (the room is short): as many to a row
        as fit."""
        buttons = list(self._buttons.values())
        margin = holo.HoloButton.MARGIN
        wide = sum(button.sizeHint().width() - 2 * margin for button in buttons)
        wide += holo.BUTTON_GAP * max(0, len(buttons) - 1)
        if wide <= inner:
            return [buttons]
        if not flow:
            return [[button] for button in buttons]
        rows: list[list[QAbstractButton]] = [[]]
        used = 0
        for button in buttons:
            width = button.sizeHint().width() - 2 * margin
            if rows[-1] and used + holo.BUTTON_GAP + width > inner:
                rows.append([])
                used = 0
            used += (holo.BUTTON_GAP if rows[-1] else 0) + width
            rows[-1].append(button)
        return rows

    @staticmethod
    def _rows_height(rows: Sequence[Sequence[QAbstractButton]]) -> int:
        return (holo.SIZE_MD + 6) * len(rows) - 6 if rows else 0

    def _house_buttons(self, in_column: bool) -> None:
        """Its buttons are the card's own, or, when even so they leave its words no room, its scrolling column's."""
        home = self._column if in_column else self
        for button in self._buttons.values():
            if button.parentWidget() is not home:
                button.setParent(home)
                button.show()

    def _relayout(self) -> None:
        if not hasattr(self, "scroll"):
            return                                       # ResultCard's own constructor
        content = self._task
        pad_v, pad_h = CARD_PAD
        width = self._card_width
        inner = width - 2 * pad_h
        margin = holo.HoloButton.MARGIN
        note = offer_view.wrap_lines(content.note, self._note_font, inner, self.NOTE_LINES) if content.note else []
        self._fit_buttons(inner)
        self._column_rows = []
        rows = self._button_rows(inner) if self._buttons else []
        above = 14 + 10
        fixed = 2 * pad_v + above + (12 + 20 * len(note) if note else 0)
        wanted = self._column_height(inner)
        least = min(TASK_CARD_MIN_BODY, wanted)
        if self._max_height and len(rows) > 1 and fixed + 14 + self._rows_height(rows) + least > self._max_height:
            rows = self._button_rows(inner, flow=True)   # the room is short: two to a row, and more when they fit
            if fixed + 14 + self._rows_height(rows) + least > self._max_height:
                self._fit_buttons(inner - 12)            # still too much: they scroll with its words
                self._column_rows = self._button_rows(inner - 12, flow=True)
                rows = []
                wanted = self._column_height(inner)
        self._house_buttons(bool(self._column_rows))
        below = fixed - 2 * pad_v - above + (14 + self._rows_height(rows) if rows else 0)
        room = (self._max_height - 2 * pad_v - above - below) if self._max_height else wanted
        shown = max(min(TASK_CARD_MIN_BODY, wanted), min(wanted, room))
        scrolls = wanted > shown
        if scrolls:                                      # room for the scroll bar: its lines wrap again
            wanted = self._column_height(inner - 12)
        self._place_column(inner - 12 if scrolls else inner, wanted)
        y = float(pad_v)
        self._rows = {"kicker": QRectF(pad_h, y, inner, 14)}
        y += above
        self.scroll.setGeometry(pad_h, round(y), inner, shown)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if scrolls
                                               else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        y += shown
        if note:
            y += 12
            self._rows["note"] = QRectF(pad_h, y, inner, 20 * len(note))
            y += 20 * len(note)
        if rows:
            y += 14
            for row in rows:
                x = pad_h - margin
                for button in row:
                    hint = button.sizeHint()
                    button.setGeometry(round(x), round(y) - margin, hint.width(), hint.height())
                    x += hint.width() - 2 * margin + holo.BUTTON_GAP
                y += holo.SIZE_MD + 6
            y -= 6
        self.setFixedSize(width, math.ceil(y + pad_v))
        self.update()

    def _column_height(self, width: int) -> int:
        height = self.body.height_for(width)
        height += sum(FIELD_GAP + row.height_for(width) for row in self._fields)
        height += 10 + TASK_ROW * len(self._names) + TASK_ROW_NOTE * len(self._row_notes) if self._names else 0
        return height + (14 + self._rows_height(self._column_rows) if self._column_rows else 0)

    def _place_column(self, width: int, height: int) -> None:
        self._column.setFixedSize(width, height)
        self.body.setGeometry(0, 0, width, self.body.height_for(width))
        y = self.body.height()
        for row in self._fields:
            y += FIELD_GAP
            high = row.height_for(width)
            row.setGeometry(0, y, width, high)
            y += high
        fields_end = y
        y += 10
        for index, (row, name) in enumerate(zip(self._task.rows, self._names)):
            right = width + holo.HoloButton.MARGIN
            for key in (row.folder_key, row.show_key):
                button = self._row_buttons.get(key)
                if button is not None:
                    hint = button.sizeHint()
                    right -= hint.width()
                    button.setGeometry(right, y + (TASK_ROW - hint.height()) // 2, hint.width(), hint.height())
                    right += 2 * holo.HoloButton.MARGIN - 8
            name.setGeometry(0, y, max(40, right - 12), TASK_ROW)
            y += TASK_ROW
            note = self._row_notes.get(index)
            if note is not None:
                note.setGeometry(0, y, width, TASK_ROW_NOTE)
                note.show()
                y += TASK_ROW_NOTE
        if self._column_rows:                            # (only a question's choices: it has no outputs)
            y = fields_end + 14
            margin = holo.HoloButton.MARGIN
            for row in self._column_rows:
                x = -margin
                for button in row:
                    hint = button.sizeHint()
                    button.setGeometry(x, y - margin, hint.width(), hint.height())
                    x += hint.width() - 2 * margin + holo.BUTTON_GAP
                y += holo.SIZE_MD + 6

    def field_rows(self) -> list[tuple[str, str, str, bool]]:
        """A Send card's rows as they show: (label, value, tag, amber) (tests and the harness)."""
        return [(row.item.label, row.value_text(), row.item.tag, row.item.amber) for row in self._fields]

    def row_notes(self) -> list[str]:
        """The plain words under its rows, as they show (tests and the harness)."""
        return [note.text() for _index, note in sorted(self._row_notes.items())]

    def cut_texts(self) -> list[str]:
        """Words it cuts now (its body scrolls, and nothing of it is ever cut; an output's name is cut in its
        middle)."""
        cut = []
        inner = self._card_width - 2 * CARD_PAD[1]
        if QFontMetricsF(self._kicker_font).horizontalAdvance(self._task.kicker.upper()) > inner - 14:
            cut.append("kicker")
        if self._task.note and not _whole(self._task.note, offer_view.wrap_lines(
                self._task.note, self._note_font, inner, self.NOTE_LINES), self._note_font, inner):
            cut.append("note")
        for button in self._buttons.values():
            if button.geometry().right() - holo.HoloButton.MARGIN >= self.width():
                cut.append("buttons")
        return cut

    def shown_buttons(self) -> list[str]:
        """The buttons' words as they show (tests and the harness)."""
        return [button.text() for button in self._buttons.values()]

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        content = self._task
        tone = content.tone if content.tone in _DESK_LOOKS else TONE_CYAN
        fill, border, ink_name, *_rest = _DESK_LOOKS[tone]
        ink = QColor(ink_name)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(self.rect())
            paint_card_frame(painter, rect, fill, border, ink, tone)
            align = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            kicker = self.row_rect("kicker")
            dot = QPointF(kicker.left() + 3, kicker.center().y())
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(holo.alpha(ink, 0.3))
            painter.drawEllipse(dot, 5.0, 5.0)
            painter.setBrush(ink)
            painter.drawEllipse(dot, 3.0, 3.0)
            painter.setFont(self._kicker_font)
            painter.setPen(ink)
            room = kicker.adjusted(14, 0, 0, 0)
            painter.drawText(room, align, QFontMetricsF(self._kicker_font).elidedText(
                content.kicker.upper(), Qt.TextElideMode.ElideRight, room.width()))
            note = self.row_rect("note")
            if not note.isEmpty():
                painter.setFont(self._note_font)
                painter.setPen(QColor(holo.AMBER_TX2 if tone == TONE_AMBER else holo.INK_3))
                inner = self._card_width - 2 * CARD_PAD[1]
                lines = offer_view.wrap_lines(content.note, self._note_font, inner, self.NOTE_LINES)
                for index, line in enumerate(lines):
                    painter.drawText(QRectF(note.left(), note.top() + 20 * index, note.width(), 20), align, line)
        finally:
            painter.end()


# --------------------------------------------------------------------------
# The decor layer (one per screen)
# --------------------------------------------------------------------------


@dataclass(frozen=True, eq=True)
class Bracket:
    """Corner brackets round a global rect (a window Jarvis opened; a field in control), with an optional tag."""

    rect: QRect
    tone: str = TONE_CYAN
    tag: str = ""                      # "Downloads <middle dot> 8 items", "WORD"
    small: bool = False                # a field: 10 px legs and a faint fill


@dataclass(frozen=True, eq=True)
class Tether:
    """A dashed line through global points, a dot at each end and a mono label beside the first point."""

    points: tuple[QPoint, ...]
    tone: str = TONE_CYAN
    label: str = ""


@dataclass(frozen=True, eq=True)
class Glow:
    """The outer shadow and the glow under an interactive window's rounded shape (a global rect): the bar
    (``GLOW_BAR``), a chip (``GLOW_CHIP``) or a card (``GLOW_CARD``), cyan or amber (Switch.dc.html box-shadows)."""

    rect: QRect
    radius: float
    look: str = GLOW_BAR
    tone: str = TONE_CYAN


def _glow_tint(glow: Glow) -> tuple[float, float]:
    return _GLOW_TINT.get((glow.look, glow.tone)) or _GLOW_TINT[(glow.look, TONE_CYAN)]


def glow_margin(glow: Glow) -> int:
    """How far ``glow``'s shadows reach beyond its rect (the offset and the blur)."""
    offset, blur, _alpha = _GLOW_DARK[glow.look]
    return int(math.ceil(max(abs(offset) + blur, _glow_tint(glow)[0])))


def glow_extent(glow: Glow) -> QRect:
    """Where ``glow`` paints (global): its rect and the room its shadows reach."""
    margin = glow_margin(glow)
    return glow.rect.adjusted(-margin, -margin, margin, margin)


def _normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _paint_box_shadow(painter: QPainter, shape: QRectF, radius: float, offset: float, blur: float, ink: QColor,
                      alpha: float) -> None:
    """One CSS box-shadow of a rounded rect (no spread): its Gaussian falloff (sigma = blur / 2) as nested rounded
    rects from the outside in, each adding what the falloff gains inside it (painted over each other, so no seam)."""
    sigma = max(0.5, blur / 2.0)
    shape = shape.translated(0.0, offset)
    deepest = min(2.0 * sigma, shape.width() / 2.0, shape.height() / 2.0)     # how far in the falloff is painted
    step = 1.0 if sigma <= 12 else 2.0
    grows: list[float] = []
    grow = 2.0 * sigma
    while grow > -deepest:
        grows.append(grow)
        grow -= step
    grows.append(-deepest)
    color = QColor(ink)
    painted = 0.0                                 # the alpha already painted inside the next rect
    for index, grow in enumerate(grows):
        inner = grows[index + 1] if index + 1 < len(grows) else grow
        wanted = alpha * _normal_cdf(-(grow + inner) / 2.0 / sigma)
        if wanted <= painted:
            continue
        box = shape.adjusted(-grow, -grow, grow, grow)
        if box.width() <= 0 or box.height() <= 0:
            continue
        corner = max(0.0, min(radius + grow, box.width() / 2.0, box.height() / 2.0))
        color.setAlphaF(min(1.0, (wanted - painted) / (1.0 - painted)))
        path = QPainterPath()
        path.addRoundedRect(box, corner, corner)
        painter.fillPath(path, color)
        painted = wanted


_GLOW_SPRITES: dict[tuple, QImage] = {}
_GLOW_SPRITES_KEPT = 24


def glow_sprite(glow: Glow, dpr: float) -> QImage:
    """``glow``'s shadows painted once per size, look, tone and device pixel ratio (cached): an image of
    ``glow_extent(glow)``'s size. The part the window's own opaque fill covers is left out (never seen)."""
    rect = glow.rect
    key = (rect.width(), rect.height(), float(glow.radius), glow.look, glow.tone, round(float(dpr), 3))
    sprite = _GLOW_SPRITES.get(key)
    if sprite is not None:
        return sprite
    margin = glow_margin(glow)
    width, height = rect.width() + 2 * margin, rect.height() + 2 * margin
    sprite = QImage(max(1, round(width * dpr)), max(1, round(height * dpr)), QImage.Format.Format_ARGB32_Premultiplied)
    sprite.setDevicePixelRatio(dpr)
    sprite.fill(Qt.GlobalColor.transparent)
    shape = QRectF(margin, margin, rect.width(), rect.height())
    painter = QPainter(sprite)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # Under the window's own opaque shape nothing shows: leave its middle (the rect less its corners) out.
        middle = QRegion(QRect(0, 0, math.ceil(width), math.ceil(height)))
        r = math.ceil(glow.radius)
        for cut in (shape.toRect().adjusted(r, 1, -r, -1), shape.toRect().adjusted(1, r, -1, -r)):
            if cut.isValid():
                middle = middle.subtracted(QRegion(cut))
        painter.setClipRegion(middle)
        blur, tint_alpha = _glow_tint(glow)
        tint = holo.AMBER if glow.tone == TONE_AMBER else holo.HOLO
        _paint_box_shadow(painter, shape, glow.radius, 0.0, blur, QColor(tint), tint_alpha)   # the glow, under
        offset, blur, dark_alpha = _GLOW_DARK[glow.look]
        _paint_box_shadow(painter, shape, glow.radius, offset, blur, QColor(0, 0, 0), dark_alpha)   # the shadow
    finally:
        painter.end()
    while len(_GLOW_SPRITES) >= _GLOW_SPRITES_KEPT:
        _GLOW_SPRITES.pop(next(iter(_GLOW_SPRITES)))
    _GLOW_SPRITES[key] = sprite
    return sprite


class DecorLayer(_OverlayWindow):
    """The shadows and glows under the interactive windows, brackets, tethers, tags and the in-control glow on one
    screen; see the module docstring."""

    def __init__(self, screen: QScreen, *, native: HudNative | None = None, hide_from_capture: bool = True) -> None:
        super().__init__(DECOR_FLAGS, native, hide_from_capture)
        self.setObjectName("JarvisDecor")
        self.setWindowTitle("Jarvis")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._screen = screen
        self._glows: tuple[Glow, ...] = ()
        self._brackets: tuple[Bracket, ...] = ()
        self._tethers: tuple[Tether, ...] = ()
        self._glow = False
        self._tag_font = hud.display_font(11, 500, 0.04)
        self._label_font = hud.mono_font(9, 500, 0.18)
        self.sync_geometry()

    def screen_ref(self) -> QScreen:
        return self._screen

    def sync_geometry(self) -> None:
        """Cover the screen (after it moved or changed size)."""
        if shiboken6.isValid(self._screen):
            self.setScreen(self._screen)
            self.setGeometry(self._screen.geometry())

    def set_decor(self, brackets: Sequence[Bracket] = (), tethers: Sequence[Tether] = (), glow: bool = False,
                  glows: Sequence[Glow] = ()) -> bool:
        """The items on this screen (the others are left out); repaints only on a change - only where a shadow was
        and is, when only the shadows changed. True when it changed."""
        geometry = self.geometry()
        mine_g = tuple(item for item in glows if glow_extent(item).intersects(geometry))
        mine_b = tuple(item for item in brackets if item.rect.intersects(geometry))
        mine_t = tuple(item for item in tethers if any(geometry.contains(point) for point in item.points)
                       or _bounds(item.points).intersects(geometry))
        new = (mine_b, mine_t, bool(glow))
        old = (self._brackets, self._tethers, self._glow)
        if new == old and mine_g == self._glows:
            return False
        if new == old:
            dirty = QRegion()
            for item in [*(g for g in self._glows if g not in mine_g), *(g for g in mine_g if g not in self._glows)]:
                dirty = dirty.united(glow_extent(item).translated(-geometry.topLeft()))
            self._glows = mine_g
            self.update(dirty)
            return True
        self._brackets, self._tethers, self._glow = new
        self._glows = mine_g
        self.update()
        return True

    def has_decor(self) -> bool:
        return bool(self._glows or self._brackets or self._tethers or self._glow)

    def glows(self) -> tuple[Glow, ...]:
        return self._glows

    def brackets(self) -> tuple[Bracket, ...]:
        return self._brackets

    def tethers(self) -> tuple[Tether, ...]:
        return self._tethers

    def glowing(self) -> bool:
        return self._glow

    def paintEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        if not self.has_decor():
            return
        painter = QPainter(self)
        try:
            dirty = event.rect()
            origin = self.geometry().topLeft()
            dpr = self.devicePixelRatioF() or 1.0
            for glow in self._glows:                    # under everything: the interactive windows' shadows
                extent = glow_extent(glow).translated(-origin)
                if extent.intersects(dirty):
                    painter.drawImage(QPointF(extent.topLeft()), glow_sprite(glow, dpr))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            if self._glow:
                self._paint_glow(painter)
            painter.translate(-QPointF(origin))
            for tether in self._tethers:
                self._paint_tether(painter, tether)
            for bracket in self._brackets:
                self._paint_bracket(painter, bracket)
        finally:
            painter.end()

    def _paint_glow(self, painter: QPainter) -> None:
        """The in-control edge glow (DesktopB .sglow), static: a 3 px amber frame and a 70 px inner fade."""
        rect = QRectF(self.rect())
        amber = QColor(holo.AMBER)
        for start, end, strip in (
                (rect.topLeft(), QPointF(rect.left(), rect.top() + GLOW_DEPTH),
                 QRectF(rect.left(), rect.top(), rect.width(), GLOW_DEPTH)),
                (rect.bottomLeft(), QPointF(rect.left(), rect.bottom() - GLOW_DEPTH),
                 QRectF(rect.left(), rect.bottom() - GLOW_DEPTH, rect.width(), GLOW_DEPTH)),
                (rect.topLeft(), QPointF(rect.left() + GLOW_DEPTH, rect.top()),
                 QRectF(rect.left(), rect.top(), GLOW_DEPTH, rect.height())),
                (rect.topRight(), QPointF(rect.right() - GLOW_DEPTH, rect.top()),
                 QRectF(rect.right() - GLOW_DEPTH, rect.top(), GLOW_DEPTH, rect.height()))):
            fade = QLinearGradient(start, end)
            fade.setColorAt(0.0, holo.alpha(amber, 0.28))
            fade.setColorAt(1.0, holo.alpha(amber, 0.0))
            painter.fillRect(strip, fade)
        painter.setPen(QPen(holo.alpha(amber, 0.85), 3.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect.adjusted(1.5, 1.5, -1.5, -1.5))

    def _paint_bracket(self, painter: QPainter, bracket: Bracket) -> None:
        ink = QColor(_TONE_INK.get(bracket.tone, holo.HOLO))
        rect = QRectF(bracket.rect)
        leg = BRACKET_LEG_SMALL if bracket.small else BRACKET_LEG
        if bracket.small:
            painter.fillRect(rect, holo.alpha(ink, 0.06))
        holo.paint_brackets(painter, rect.adjusted(-2, -2, 2, 2), holo.alpha(ink, 0.30), leg=leg, radius=0,
                            corners=holo.BRACKETS_ALL, width=6.0)            # its soft glow
        holo.paint_brackets(painter, rect, ink, leg=leg, radius=0, corners=holo.BRACKETS_ALL, width=2.0)
        if bracket.tag:
            metrics = QFontMetricsF(self._tag_font)
            width = metrics.horizontalAdvance(bracket.tag) + 18
            x = rect.right() - 12 - width if bracket.small else rect.left() + 16
            tag = QRectF(x, rect.top() - 10, width, 19)
            fill = holo.TILE_AMBER if bracket.tone == TONE_AMBER else holo.TILE
            painter.setPen(QPen(holo.alpha(ink, 0.75), 1.0))
            painter.setBrush(QColor(fill))
            painter.drawRoundedRect(tag.adjusted(0.5, 0.5, -0.5, -0.5), 9.5, 9.5)
            painter.setFont(self._tag_font)
            painter.setPen(QColor(holo.AMBER_HI if bracket.tone == TONE_AMBER else holo.HOLO_HI))
            painter.drawText(tag, int(Qt.AlignmentFlag.AlignCenter), bracket.tag)

    def _paint_tether(self, painter: QPainter, tether: Tether) -> None:
        if len(tether.points) < 2:
            return
        ink = QColor(_TONE_INK.get(tether.tone, holo.HOLO))
        path = QPainterPath(QPointF(tether.points[0]))
        for point in tether.points[1:]:
            path.lineTo(QPointF(point))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(holo.alpha(ink, 0.16), 6.0))
        painter.drawPath(path)
        dashed = QPen(ink, 1.2)
        dashed.setDashPattern([5 / 1.2, 4 / 1.2])
        painter.setPen(dashed)
        painter.drawPath(path)
        first, last = QPointF(tether.points[0]), QPointF(tether.points[-1])
        painter.setPen(QPen(ink, 1.0))
        painter.drawEllipse(first, 6.0, 6.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        painter.drawEllipse(first, 2.5, 2.5)
        painter.drawEllipse(last, 3.0, 3.0)
        if tether.label:
            painter.setFont(self._label_font)
            painter.setPen(QColor(holo.HOLO_HI if tether.tone == TONE_CYAN else ink))
            painter.drawText(QPointF(first.x() + 10, first.y() - 9), tether.label.upper())


def _bounds(points: Sequence[QPoint]) -> QRect:
    if not points:
        return QRect()
    xs, ys = [p.x() for p in points], [p.y() for p in points]
    return QRect(QPoint(min(xs), min(ys)), QPoint(max(xs), max(ys)))

# --------------------------------------------------------------------------
# The set
# --------------------------------------------------------------------------


class HudOverlay(QObject):
    """The HUD window, the result cards and one DecorLayer per screen; see the module docstring."""

    def __init__(self, *, hud_key: str = "", hide_from_capture: bool = True, native: HudNative | None = None,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._native: HudNative = native if native is not None else default_native()
        self._hide_from_capture = bool(hide_from_capture)
        self._shown = False
        self._closed = False
        self._cards: list[ResultCard] = []
        self._placed: list[ResultCard] = []             # the cards show_card placed: they show with the HUD
        self._layers: list[DecorLayer] = []
        self._decor: tuple[tuple[Bracket, ...], tuple[Tether, ...], bool] = ((), (), False)
        self._toast: QWidget | None = None
        self._rec_pill: QWidget | None = None
        self._stack: list[QWidget] = []
        self._feed: tuple[PlanPanel, PanelButtons] | None = None   # a task's panel (made at its first use)
        self._feed_shown = False                        # it shows while the HUD shows
        self._feed_watch: QRect | None = None           # where the watch window was as the panel was last placed
        self._feed_card: QRect | None = None            # ... and where the task's own card went
        self._screen: QScreen | None = None            # the screen the HUD shows on
        self._holding = False                           # the RecPill is held (shown, or a switch on its way)
        self.hud = HudWindow(hud_key=hud_key, native=self._native, hide_from_capture=self._hide_from_capture)
        self.hud.shapeChanged.connect(self._apply_decor)   # its shadows follow the bar and the chips
        app = QGuiApplication.instance()
        if app is not None:
            app.screenAdded.connect(self._sync_screens)
            app.screenRemoved.connect(self._sync_screens)
        self._sync_screens()

    # ---- the windows -----------------------------------------------------------------------

    def windows(self) -> list[QWidget]:
        return [self.hud, *self._cards, *self._layers, *(self._feed or ())]

    def layers(self) -> list[DecorLayer]:
        return list(self._layers)

    def layer_for(self, screen: QScreen) -> DecorLayer | None:
        return next((layer for layer in self._layers if layer.screen_ref() is screen), None)

    def cards(self) -> list[ResultCard]:
        return list(self._cards)

    def native(self) -> HudNative:
        return self._native

    def _sync_screens(self, *_args: Any) -> None:
        if self._closed:
            return
        screens = list(QGuiApplication.screens())
        for layer in list(self._layers):
            if not any(screen is layer.screen_ref() for screen in screens) or not shiboken6.isValid(
                    layer.screen_ref()):
                self._layers.remove(layer)
                layer.hide()
                layer.deleteLater()
        for screen in screens:
            layer = self.layer_for(screen)
            if layer is None:
                layer = DecorLayer(screen, native=self._native, hide_from_capture=self._hide_from_capture)
                screen.geometryChanged.connect(layer.sync_geometry)
                screen.availableGeometryChanged.connect(self._on_area_changed)
                self._layers.append(layer)
            else:
                layer.sync_geometry()
        if self._shown and not any(screen is self._screen for screen in screens):
            self._place(None)                            # its screen went: the primary screen
        self._apply_decor()

    def _on_area_changed(self, *_args: Any) -> None:
        if self._shown and not self._closed:
            self._place(self._screen)                    # the taskbar moved, or the screen changed size

    def _place(self, screen: QScreen | None) -> None:
        screen = screen if screen is not None and shiboken6.isValid(screen) else QGuiApplication.primaryScreen()
        self._screen = screen
        self.hud.place_on(screen)

    def hud_screen(self) -> QScreen | None:
        """The screen the HUD shows on (None before it first shows)."""
        return self._screen

    # ---- showing ---------------------------------------------------------------------------

    def show_on(self, screen: QScreen | None = None) -> None:
        """Place the HUD on ``screen`` (the one the Jarvis window is on: ``screen_for(window)``; the primary screen
        for None) and show it, its decor - with the shadows and glows under the bar, the chips and the cards - and its
        cards, without the focus, without raising anything. The meetings RecPill is held hidden meanwhile (REC is a
        chip here); then the stacking order: the interactive windows above the layers."""
        self._place(screen)
        self._shown = True
        self._holding = True
        self._hold(self._rec_pill, True)
        self._sync_decor()
        for layer in self._layers:
            if layer.has_decor():
                layer.show_quietly()
        for card in self._cards:
            if card in self._placed:
                card.show_quietly()
        self._show_feed()
        self.hud.show_quietly()
        self.restack()

    def prepare(self, screen: QScreen | None = None) -> None:
        """The switch to the HUD starts (alive.WindowFlight flies it in; ``show_on`` once it has landed): placed on
        ``screen`` as ``show_on`` places it, still hidden, and the meetings RecPill held from now on - the bar comes in
        where it sits."""
        self._place(screen)
        self._holding = True
        self._hold(self._rec_pill, True)

    def hide(self, release: bool = True) -> None:
        """Hide every HUD window (the layers and their shadows too); the RecPill may show again (at its next tick
        while a meeting records) - with ``release`` False only after ``release()`` (the switch back to the window
        still on its way)."""
        self._shown = False
        for window in self.windows():
            window.hide()
        self._stack = []
        self._sync_decor()                               # no shadows while the HUD is away
        if release:
            self.release()

    def release(self) -> None:
        """The RecPill is no longer held (it shows again at its next tick while a meeting records and the window is
        away); nothing while the HUD shows."""
        if not self._shown:
            self._holding = False
            self._hold(self._rec_pill, False)

    def is_shown(self) -> bool:
        return self._shown

    def hides_from_capture(self) -> bool:
        """[desktop] hide_from_capture: every HUD window - and the switch's flight - is left out of capture."""
        return self._hide_from_capture

    def reach(self) -> QRect:
        """The most the HUD covers on its screen (global): its window grown to three caption lines and to the work
        area's right edge for its chips, with the room its shadows and glows take - the switch's flight covers it and
        the Jarvis window, never the whole screen."""
        win = self.hud
        rect = win.geometry()
        area = win.area()
        right = max(rect.right(), area.right()) if area.isValid() else rect.right()
        grown = (CAPTION_LINES - win.caption_lines()) * CAPTION_LINE
        rect = QRect(rect.topLeft(), QPoint(right, rect.bottom() + max(0, grown)))
        margin = max(glow_margin(Glow(QRect(), 0.0, look)) for look in (GLOW_BAR, GLOW_CHIP))
        return rect.adjusted(-margin, -margin, margin, margin)

    def flight_scene(self) -> alive.HudScene:
        """The HUD as the switch flies it in or out (alive.WindowFlight), placed on its screen, shown or not
        (global): the bar, its panel and what is in it, the chips shown and their shadows and glows (the decor layer's
        pictures, where it paints them), the live orb and the strip along the top of the work area where the scan line
        runs (the HUD's top margin, BAR_TOP high)."""
        win = self.hud
        screen = self._screen if self._screen is not None and shiboken6.isValid(self._screen) else None
        dpr = float(screen.devicePixelRatio() if screen is not None else win.devicePixelRatioF() or 1.0)
        origin = win.geometry().topLeft()
        panel, inner, chips = win.flight_pictures(dpr)
        glows = win.glows()                              # the bar's, then each shown chip's (as flight_pictures)

        def layer(glow: Glow) -> alive.FlightLayer:
            return alive.FlightLayer(glow_sprite(glow, dpr), glow_extent(glow).topLeft())

        area = win.area() if win.area().isValid() else win.geometry()
        return alive.HudScene(
            bar=win.bar_rect(), panel=alive.FlightLayer(panel, origin), inner=alive.FlightLayer(inner, origin),
            bar_glow=layer(glows[0]),
            chips=[(alive.FlightLayer(pixmap, rect.topLeft() + origin), layer(glow))
                   for (pixmap, rect), glow in zip(chips, glows[1:])],
            orb=win.orb, orb_center=QPointF(win.orb_center()),
            strip=QRect(area.left(), area.top(), area.width(), BAR_TOP))

    def new_card(self) -> ResultCard:
        """A card of this HUD (hidden until ``show_card`` places it)."""
        card = ResultCard(native=self._native, hide_from_capture=self._hide_from_capture)
        card.shapeChanged.connect(self._apply_decor)    # its shadow follows it
        self._cards.append(card)
        return card

    def show_card(self, card: ResultCard, target: QRect, area: QRect | None = None,
                  avoid: Sequence[QRect] = ()) -> QRect:
        """Place ``card`` beside ``target`` (global), clear of the HUD's bar and chips (and of ``avoid``: the other
        cards), and show it while the HUD shows (from now on it shows with the HUD, its shadow under it)."""
        clear = [self.hud.occupied_rect()] if self._shown or self.hud.area().isValid() else []
        if self._feed is not None and self._feed_shown:   # a task's panel and watch window (place_feed): off, never so
            clear.append(self._feed[0].geometry())
            clear += [rect for rect in (self._feed_watch, self._feed_card) if rect is not None and rect.isValid()]
        if isinstance(card, DesktopCard):
            card.set_room(self._under_the_bar(area) if self._feed is not None and self._feed_shown else 0)
        rect = card.place_beside(target, area, [*clear, *avoid])
        if card in self._cards and card not in self._placed:
            self._placed.append(card)
        if self._shown:
            card.show_quietly()
            self.restack()
        self._apply_decor()
        return rect

    def _under_the_bar(self, area: QRect | None) -> int:
        """The height left under the HUD's bar and chips, kept on screen (0: not known)."""
        area = QRect(area) if area is not None else self.hud.area()
        return max(0, area.bottom() - CARD_MARGIN - self.hud.occupied_rect().bottom() - CARD_GAP) if area.isValid() else 0

    # ---- a task's feed (the agent, part A3) ----------------------------------------------------------

    def feed_panel(self) -> tuple[PlanPanel, PanelButtons]:
        """The plan panel and its buttons: made at the first task, hidden until ``set_feed_shown``."""
        if self._feed is None:
            panel = PlanPanel(native=self._native, hide_from_capture=self._hide_from_capture)
            buttons = PanelButtons(native=self._native, hide_from_capture=self._hide_from_capture)
            panel.shapeChanged.connect(self._apply_decor)
            self._feed = (panel, buttons)
        return self._feed

    def set_feed_shown(self, shown: bool) -> None:
        """While a task's panel is wanted: it shows with the HUD, and goes when told."""
        self._feed_shown = bool(shown)
        if self._feed is None:
            return
        if shown and self._shown:
            self._show_feed()
            self.restack()
        elif not shown:
            for window in self._feed:
                window.hide()
        self._apply_decor()

    def _show_feed(self) -> None:
        if self._feed is not None and self._feed_shown:
            panel, buttons = self._feed
            panel.show_quietly()
            if buttons.any_shown():
                buttons.show_quietly()
            else:
                buttons.hide()

    def new_task_card(self) -> TaskCard:
        """A task's card (a question, the firewall's, Keep going, the result): hidden until ``adopt_card``."""
        card = TaskCard(native=self._native, hide_from_capture=self._hide_from_capture)
        card.shapeChanged.connect(self._apply_decor)
        self._cards.append(card)
        return card

    def adopt_card(self, card: ResultCard) -> None:
        """``card`` shows with the HUD from now on (``place_feed`` says where)."""
        if card in self._cards and card not in self._placed:
            self._placed.append(card)
        if self._shown:
            card.show_quietly()
            self.restack()
        self._apply_decor()

    def place_feed(self, watch: QRect | None = None, card: TaskCard | None = None) -> None:
        """The panel under the bar on the left, clear of the bar, the chips and the watch window, kept on screen;
        ``card`` beside it when there is room, else under it (then the panel shows fewer rows and the card, what fits,
        scrolling). Sizes follow what is left."""
        if self._feed is None:
            return
        self._feed_watch = QRect(watch) if watch is not None else None
        panel, buttons = self._feed
        win = self.hud
        area = win.area() if win.area().isValid() else win.geometry()
        top = win.occupied_rect().bottom() + 1 + PANEL_GAP
        left, right = area.left() + CARD_MARGIN, area.right() + 1 - CARD_MARGIN
        bottom = area.bottom() + 1 - CARD_MARGIN
        if watch is not None and watch.isValid() and watch.intersects(QRect(area.left(), top, area.width(),
                                                                            bottom - top)):
            right = max(left + PANEL_MIN_WIDTH, min(right, watch.left() - PANEL_GAP))
        width = max(PANEL_MIN_WIDTH, min(PANEL_WIDTH, right - left))
        x = max(left, min(win.bar_rect().left(), right - width))
        room = max(PANEL_COMPACT, bottom - top)
        if card is None:
            panel.set_limits(width, room)
            panel.move(x, top)
        else:
            beside_left, beside_right = x - left, right - (x + width)
            wide = TASK_CARD_WIDTH + PANEL_GAP
            if beside_left >= wide or beside_right >= wide:
                panel.set_limits(width, room)
                panel.move(x, top)
                card.set_limits(TASK_CARD_WIDTH, room)
                card.move(x - PANEL_GAP - card.width() if beside_left >= wide else x + width + PANEL_GAP, top)
            else:
                panel.set_limits(width, PANEL_COMPACT)      # the least it takes: the rest is the card's, as it needs
                card.set_limits(right - left, max(1, room - panel.height() - PANEL_GAP))    # (0 would mean no limit)
                panel.set_limits(width, max(PANEL_COMPACT, room - card.height() - PANEL_GAP))
                panel.move(x, top)
                card.move(max(left, min(x, right - card.width())), top + panel.height() + PANEL_GAP)
        self._feed_card = QRect(card.geometry()) if card is not None else None
        buttons.move(panel.x() + panel.width() - buttons.width() - 8, panel.y() + 4)
        panel.set_head_room(buttons.width() + 4 if buttons.any_shown() else 0)
        self._apply_decor()

    def new_desk_card(self) -> DesktopCard:
        """A NEEDS YOUR OK card of file steps (P2.3) - a card of this HUD like ``new_card``'s, hidden until placed."""
        card = DesktopCard(native=self._native, hide_from_capture=self._hide_from_capture)
        card.shapeChanged.connect(self._apply_decor)
        self._cards.append(card)
        return card

    def remove_card(self, card: ResultCard) -> None:
        if card in self._cards:
            self._cards.remove(card)
            if card in self._placed:
                self._placed.remove(card)
            card.hide()
            card.deleteLater()
            self._stack = [window for window in self._stack if window is not card]
            self._apply_decor()

    def set_decor(self, brackets: Sequence[Bracket] = (), tethers: Sequence[Tether] = (), glow: bool = False) -> None:
        """What the DecorLayers draw (global items; each screen draws its part). A layer shows only while it has
        something to draw, and the interactive windows go back above it."""
        self._decor = (tuple(brackets), tuple(tethers), bool(glow))
        self._apply_decor()

    def glows(self) -> list[Glow]:
        """The shadows and glows under the interactive windows while the HUD shows: the bar's, the shown chips' and
        each placed card's (none while it is hidden)."""
        if not self._shown or self._closed:
            return []
        feed = [self._feed[0].glow()] if self._feed is not None and self._feed_shown else []
        return [*self.hud.glows(), *feed, *(card.glow() for card in self._cards if card in self._placed)]

    def _sync_decor(self) -> None:
        """Each layer's items as they are now (a layer repaints only what changed)."""
        brackets, tethers, glow = self._decor
        glows = self.glows()
        for layer in self._layers:
            layer.set_decor(brackets, tethers, glow, glows)

    def _apply_decor(self) -> None:
        if self._closed:
            return
        self._sync_decor()
        if not self._shown:
            return
        shown_new = False
        for layer in self._layers:
            if layer.has_decor() and layer.isHidden():
                layer.show_quietly()
                shown_new = True
            elif not layer.has_decor() and not layer.isHidden():
                layer.hide()
        if shown_new:
            self.restack()                               # the interactive windows above the layer it showed

    # ---- stacking --------------------------------------------------------------------------

    def set_neighbours(self, *, toast: QWidget | None = None, rec_pill: QWidget | None = None) -> None:
        """Jarvis's other always-on-top windows (any time; None for none): the Toast (states_view.Toast, bottom right
        of the primary screen) and the meetings RecPill (meetings_view.RecPill, top centre - where the bar is).
        While the HUD shows, the pill is held hidden (``set_held``; REC is a chip of the HUD's own) and ``restack``
        keeps both off the bar."""
        if self._rec_pill is not None and self._rec_pill is not rec_pill:
            self._hold(self._rec_pill, False)
        self._toast, self._rec_pill = toast, rec_pill
        if self._shown or self._holding:
            self._hold(rec_pill, True)
        if self._shown:
            self.restack()

    def neighbours(self) -> tuple[QWidget | None, QWidget | None]:
        """(toast, rec_pill) as ``set_neighbours`` gave them (None once deleted)."""
        return _alive(self._toast), _alive(self._rec_pill)

    @staticmethod
    def _hold(pill: QWidget | None, held: bool) -> None:
        pill = _alive(pill)
        if pill is None:
            return
        set_held = getattr(pill, "set_held", None)
        if callable(set_held):
            set_held(held)
        elif held:
            pill.hide()

    def stack_order(self) -> list[QWidget]:
        """Bottom to top, the windows ``restack`` put in order last."""
        return list(self._stack)

    def restack(self) -> None:
        """Bottom to top, those showing: the DecorLayers; the RecPill (held hidden while the HUD shows; were it up,
        never over a card or the bar); the cards; the Toast (bottom right: over a card it may cover, never near the
        bar); the HUD window last, so nothing of Jarvis's is ever over the bar. Never a raise or an activation: the
        native seam moves each to the top of the always-on-top band in this order (SWP_NOACTIVATE)."""
        toast, pill = self.neighbours()
        order: list[QWidget] = [layer for layer in self._layers if layer.isVisible()]
        if pill is not None and pill.isVisible():
            order.append(pill)
        order += [window for window in self._feed or () if window.isVisible()]
        order += [card for card in self._cards if card.isVisible()]
        if toast is not None and toast.isVisible():
            order.append(toast)
        if self.hud.isVisible():
            order.append(self.hud)
        self._stack = order
        if order:
            self._native.stack([int(window.winId()) for window in order])

    def shutdown(self) -> None:
        """Hide and delete every HUD window (the app quits, or [desktop] went off)."""
        if self._closed:
            return
        self._closed = True
        app = QGuiApplication.instance()
        if app is not None:
            for signal in (app.screenAdded, app.screenRemoved):
                try:
                    signal.disconnect(self._sync_screens)
                except (RuntimeError, TypeError):
                    pass
        self.hide()
        for window in self.windows():
            window.deleteLater()
        self._cards, self._placed, self._layers = [], [], []
        self._feed = None


def _alive(widget: QWidget | None) -> QWidget | None:
    return widget if widget is not None and shiboken6.isValid(widget) else None


def create(config: Any, *, native: HudNative | None = None) -> HudOverlay | None:
    """The HUD's windows while [desktop] is on (hidden until shown); None while it is off - nothing is created. The
    keycaps say the HUD key that can work (settings_view.effective_hud_key: none while [hotkey] is off)."""
    desktop = getattr(config, "desktop", None)
    if not getattr(desktop, "enabled", False):
        return None
    return HudOverlay(hud_key=settings_view.effective_hud_key(config),
                      hide_from_capture=bool(getattr(desktop, "hide_from_capture", True)), native=native)
