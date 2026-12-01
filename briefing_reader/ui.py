"""PySide6 user interface: the HUD prompt and reading screens and the app controller.

The module is organised in three parts:

* theme and helpers: the Jarvis HUD theme (widgets and tokens live in
  :mod:`briefing_reader.hud`), the app icon (drawn at runtime) and small Win32
  helpers for focus;
* views: ``PromptView`` ("Hear it now?" beside the status orb),
  ``ReadingView`` (STATUS and the TODAY / DEADLINES agenda on the left; orb,
  current line, Ask Jarvis's command bar when [ask] is on, controls and the
  JARVIS / BRIEFING / LIVE tabs over the centre panel, with a SECTIONS popover,
  in the middle; approvals and activity on the right) and ``BriefingWindow``,
  the frameless HUD window that stacks the two; ``LiveWindow``, the LIVE view
  popped out into a window of its own (not on top, its own taskbar button;
  closing it docks the view back);
* the LIVE view's plumbing: ``_LiveFeed`` drains ``AppController.live`` on the
  GUI thread (the stream's listener only emits a queued signal; at most about
  ten drains a second) and hands what changed to the LIVE tab's ``hud.LiveLog``
  and the pop-out's; ``LiveSummary`` drives the tab's dot, the strip's tag (its
  tooltip) and the pop-out's toolbar. ``[live] auto_open`` brings up LIVE (or
  the pop-out: also with "tab" when the LIVE tab would be too short to show a
  step and there is another screen) once per Ask or approved card; the view
  only shows, it never acts;
* ``AppController``: the state machine ("prompt", "snoozed", "reading",
  "quitting") that owns the window, tray icon, fetch thread, TTS worker,
  player and the action worker (approved proposals, the agenda, the cards'
  event checks and the Google sign-in of each account), and with [ask] on the
  Ask controller (:mod:`briefing_reader.ask_ui`, its own "ask" thread) whose
  proposals join the cards under ASK. A web research's answer (a "web:"
  request, or one the planner hands over) is one JARVIS entry with its
  numbered sources, spoken without the [n] marks; each source is an ASK card
  labelled with its site whose "Open page" opens it in the browser only on that
  click, after the web rule (any public https site, never a local or private
  address) is checked again. ``AppController.live`` is the LIVE
  view's event stream (:mod:`briefing_reader.live`, ``[live]``): every Ask, every
  approved card (from the click through a Send's hidden hold to Google's answer)
  and every briefing fetch, as it happens; on screen only.

Threading: Qt objects are only touched on the GUI thread. The fetch thread,
the TTS worker, the action worker and the ask thread only emit bridge signals,
which are queued to the GUI thread where all state lives. Every worker is a daemon
thread, so a stuck network call or a browser sign-in can never block exit
(only a change already on its way to Google is waited for, at most 5 s). The
action worker runs one call at a time, so reading the agenda never overlaps a
sign-in; while an approval (a Send's hidden hold included), an Undo or a sign-in
runs, the other cards' Deny / Approve are locked.
"""

from __future__ import annotations

import ctypes
import dataclasses
import hashlib
import logging
import math
import os
import queue
import random
import re
import shutil
import sys
import threading
import time
import traceback
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import shiboken6
from PySide6.QtCore import (
    QCoreApplication,
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    QSizeF,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QCursor,
    QDesktopServices,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QIcon,
    QImage,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
    QTextBlock,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QSizePolicy,
    QSystemTrayIcon,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from . import (alive, approvals_view, batch, brief_view, briefing_view, context_view, docs_view, find_view,
               followups_view, live_view, meetings_view, memory_view, offer_view, plan_view, settings_view,
               standing_view, states_view, transcript_view, voice_fx)
from . import canvas_view, desk_view, overrides, todo_done
from . import dock as dock_mod
from . import holo, home, hud, window_chrome
from .board import view as board_view
from . import live as _live
from . import orb as orb_mod
from . import pictures as _pictures
from .actions import (
    CALENDAR,
    CANCEL,
    DECIDED_STATUSES,
    DONE_TEXT,
    EMAIL,
    MAX_RECIPIENTS,
    MOVE,
    REPLY,
    RETRY_TEXT,
    RSVP,
    SEND_TEXT,
    SOURCE_ASK,
    SOURCE_BRIEFING,
    SOURCE_CAPTURE,
    SOURCE_STANDING,
    STANDING_MODES,
    STATUS_CREATED,
    STATUS_DENIED,
    STATUS_DONE,
    STATUS_EXISTS,
    STATUS_FAILED,
    STATUS_HELD,
    STATUS_RUNNING,
    STATUS_SENT,
    STATUS_UNKNOWN,
    TODO,
    UNSUBSCRIBE,
    MODE_STANDING_AGENT,
    MODE_STANDING_RULE,
    CLOSED_FIRST_CANCEL_MESSAGE,
    CLOSED_FIRST_MESSAGE,
    CLOSED_FIRST_UNSUBSCRIBE_MESSAGE,
    UNDO_INTERRUPTED,
    UNDO_INTERRUPTED_NOTE,
    ActionStore,
    CardView,
    EditInvalid,
    ProposedAction,
    body_links,
    body_needs_review,
    card_view,
    copied_text,
    copy_text,
    due_words,
    email_address,
    extract_actions,
    kind_label,
    link_allowed,
    link_host,
    parse_time_range,
    result_text,
    sent_text,
    web_link_allowed,
    when_text,
    with_error,
)
from .agenda import (
    DEADLINE_KEY_PREFIX,
    Deadline,
    agenda_window,
    deadline_key,
    deadlines_from_events,
    due_label,
    event_rows,
    events_in_window,
    extract_deadlines,
    merge_deadlines,
    ordered_events,
)
from .ask import desktop_mode
from .ask.dayplan import PART_DAY, PART_TOMORROW, hours_text
from .ask.modes import (MODE_CAPTURE, MODE_DESKTOP, MODE_DOC, MODE_MEETING, MODE_NUDGE, MODE_PLAN, MODE_PREP,
                        MODE_REVISE, MODE_TITLES, ORIGIN_BRIEF, ORIGIN_CHOICE, ORIGIN_LIST, ORIGIN_OFFER, ORIGIN_TYPED, ModeInputs,
                        ModeRequest, RevisionJob, block_line, todo_facts)
from .ask.planner import REVISE_HELD, REVISE_QUESTION
from .ask.routes import ROUTE_MEMORY_FORGET, ROUTE_MEMORY_SAVE, ROUTE_MEMORY_SHOW, RouteFlags
from .ask.validate import ALREADY_LISTED
from .config import CONFIG_FILE_NAME, DEFAULT_ACCOUNT, PROJECT_ROOT, AgendaConfig, Config
from .conversation import CONVERSATION_FILE, ConversationStore, Turn
from .conversation import recent as recent_turns
from .executor import (
    DISCONNECT_FAILED_MESSAGE,
    NEW_RECIPIENT_NOTE,
    UNSUBSCRIBE_LINK_NOTE,
    STAGE_SIGNED_IN,
    STAGE_SIGNIN,
    STAGE_WORKING,
    UNDO_CHANGED_TEXT,
    UNDO_REFUSED,
    UNDONE,
    ActionEdit,
    EditError,
    EventCheck,
    ExecError,
    ExecResult,
    Executor,
    MailStatus,
    account_of,
    apply_edit,
    build_accounts,
    build_calendars,
    build_executor,
    build_microsoft_accounts,
    build_outlook_calendars,
    build_outlook_readers,
    build_outlook_senders,
    build_senders,
    check_event,
    check_failure,
    hand_off_tools,
    mail_note,
    microsoft_aliases,
    recipient_history,
    run_action,
    run_undo,
    sign_in_note,
)
from .gcal import (
    CalendarAuthError,
    CalendarError,
    CalendarEvent,
    CalendarNotSignedIn,
    CalendarSetupError,
    GoogleCalendar,
    local_timezone,
    wall_in_zone,
)
from .google_auth import (
    GMAIL_FEATURE,
    GMAIL_READ_FEATURE,
    PROBLEM_BLOCKED,
    PROBLEM_CONFIRM,
    PROBLEM_DENIED,
    PROBLEM_EXPIRED,
    PROBLEM_FAILED,
    PROBLEM_IDENTITY,
    PROBLEM_SCOPE,
    PROBLEM_SETUP,
    PROBLEM_SIGNED_OUT,
    PROBLEM_TIMEOUT,
    logged_alias,
    tidy_token_path,
)
from .hotkey import describe_combo
from .memory import (
    MAX_PENDING_SUGGESTIONS,
    MEMORY_FILE,
    PROMPT_CAP,
    SOURCE_SUGGESTED,
    SOURCE_TOLD,
    TEXT_CAP,
    MemoryEntry,
    MemoryStore,
)
from .models import (
    ITEM_ENTRY,
    ITEM_HEADING,
    ITEM_INTRO,
    ITEM_NOTE,
    ITEM_OUTRO,
    ITEM_SUBHEADING,
    LAUNCH_KINDS,
    LAUNCH_OPEN,
    LAUNCH_READ,
    LAUNCH_SCHEDULED,
    LAUNCH_STANDING,
    Briefing,
    BriefingHeader,
    Freshness,
    Script,
    ScriptItem,
    Section,
    SectionAudio,
)
from .notion_client import (
    NotionClient,
    NotionError,
    PollResult,
    check_freshness,
    fetch_briefing,
    poll_for_briefing,
)
from .persona import (
    ACKS,
    DONE_PREP_TOOLTIP,
    FOLLOWUPS_CHECKING,
    FOLLOWUPS_CONFIRM_LINK,
    FOLLOWUPS_DRAFT_WAITING,
    FOLLOWUPS_EMPTY,
    FOLLOWUPS_FIX_CONFIRM,
    FOLLOWUPS_FIX_READ_OFF,
    FOLLOWUPS_FIX_SIGN_IN,
    FOLLOWUPS_OFF_LINE,
    FOLLOWUPS_OFF_META,
    FOLLOWUPS_OFF_TEXT,
    FOLLOWUPS_ON_LINK,
    FOLLOWUPS_OWED_LABEL,
    FOLLOWUPS_PARTIAL_META,
    FOLLOWUPS_SCANNING_META,
    FOLLOWUPS_SHOW_LINK,
    FOLLOWUPS_WAITING_LABEL,
    NUDGE_DRAFT_LINK,
    NUDGE_QUESTION_LINK,
    OUTCOME_ERROR,
    OUTCOME_GOOD,
    OUTCOME_WARN,
    PLAN_OFFER_LINK,
    PLAN_OFFER_WORDS,
    PREP_OFFER_LINK,
    SPOKEN_REFUSALS,
    Greeting,
    announcement,
    ask_failure_speech,
    ask_final_shown,
    ask_reply_note_speech,
    ask_reply_rest,
    ask_reply_speech,
    ask_say_first,
    ask_say_speech,
    brief_ready_text,
    clock_text,
    compose_opening,
    memory_forgotten_speech,
    memory_forgotten_text,
    memory_refusal_text,
    memory_refused_speech,
    memory_saved_speech,
    memory_saved_text,
    memory_suggestion_text,
    not_sent_text,
    nudge_decided_text,
    nudge_drafted_text,
    nudge_held_text,
    nudge_listed_text,
    nudge_no_run_words,
    nudge_question_text,
    nudge_result_speech,
    nudge_waiting_text,
    followups_activity,
    followups_confirm_text,
    followups_not_started_text,
    followups_read_off_text,
    followups_meta,
    followups_scanning_text,
    followups_sign_in_text,
    followups_text,
    owes_answer_text,
    outcome_text,
    outcome_tone,
    pick_ack,
    pick_greeting,
    plan_answer_text,
    plan_no_run_speech,
    plan_no_run_words,
    plan_offer_expired_text,
    plan_offer_planned_text,
    plan_offer_text,
    plan_question_speech,
    plan_result_speech,
    prep_choice_text,
    prep_choices_text,
    prep_no_run_speech,
    prep_no_run_text,
    prep_no_run_words,
    prep_offer_ended_text,
    prep_offer_text,
    prep_result_speech,
    prod_hint_text,
    quoted_note,
    research_reply_speech,
    salutation,
    scrub_for_speech,
    spoken_when,
    with_address,
)
from .player import FINISHED, IDLE, PAUSED, PLAYING, WAITING, BriefingPlayer
from .prefs import PREFS_FILE, AssistantPrefs
from .recipients import NEW as RECIPIENT_NEW_KIND
from .recipients import OWN as RECIPIENT_OWN_KIND
from .recipients import classify
from .runstate import ANSWER_MAX_AGE, RunState, briefing_key, handled_slot_key, slot_for
from .speech import (KIND_ACK, KIND_ANNOUNCE, KIND_GREETING, KIND_NOTICE, KIND_REPLY, KIND_RESULT, SayWorker,
                     SilentVoice, Voice)
from .text_prep import ACTIONS_KEY, build_script, describe_updated, format_time, updated_label
from . import blocks_ui, rundown_ui
from .local_voice import is_local, voice_label
from .tts import LOCAL, ONLINE, SAPI, SpeechSynthesizer, TtsWorker

logger = logging.getLogger(__name__)

DOT = hud.MIDDLE_DOT
_QWIDGETSIZE_MAX = 16777215

# --------------------------------------------------------------------------
# Theme
# --------------------------------------------------------------------------


def apply_dark_theme(app: QApplication) -> None:
    """The HUD theme: Fusion, the dark HUD palette, Sora 13 px and the HUD stylesheet.

    Call ``hud.load_fonts`` first so the bundled typefaces are used.
    """
    hud.apply_theme(app)


def app_icon(mark: str = "") -> QIcon:
    """The window and tray icon: the HUD logo (a cyan diamond) on the dark ground. ``mark`` (the tray's, "Hey Jarvis";
    wake_ui.LOOK_*): a dot at the bottom right - "listening" cyan, "problem" amber; none otherwise."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillPath(hud.chamfer_path(QRectF(2, 2, 60, 60), 12), QColor(hud.GROUND))
        painter.setPen(QPen(hud.rgba(hud.ACCENT, 0.45), 1.5))
        painter.drawPath(hud.chamfer_path(QRectF(2.75, 2.75, 58.5, 58.5), 11.5))
        painter.save()
        painter.translate(32, 32)
        painter.rotate(45)
        painter.setPen(QPen(QColor(hud.ACCENT), 5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(QRectF(-12, -12, 24, 24))
        painter.restore()
        if mark in ("listening", "problem"):
            painter.setPen(QPen(QColor(hud.GROUND), 4))
            painter.setBrush(QColor(holo.HOLO if mark == "listening" else holo.AMBER))
            painter.drawEllipse(QPointF(50, 50), 11, 11)
    finally:
        painter.end()
    return QIcon(pixmap)


# --------------------------------------------------------------------------
# Windows helpers (no-ops elsewhere and under the offscreen test platform)
# --------------------------------------------------------------------------

_VK_MENU = 0x12
_KEYEVENTF_KEYUP = 0x0002
_SW_SHOWNOACTIVATE = 4
_user32_dll: Any = None


def _native_windows() -> bool:
    """True only for real Win32 windows (never for the offscreen platform used in tests)."""
    return sys.platform == "win32" and QGuiApplication.platformName() == "windows"


def _user32() -> Any:
    global _user32_dll
    if _user32_dll is None:
        from ctypes import wintypes
        dll = ctypes.WinDLL("user32", use_last_error=True)
        dll.GetForegroundWindow.restype = wintypes.HWND
        dll.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
        dll.GetWindowThreadProcessId.restype = wintypes.DWORD
        dll.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        dll.BringWindowToTop.argtypes = [wintypes.HWND]
        dll.SetForegroundWindow.argtypes = [wintypes.HWND]
        dll.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
        dll.keybd_event.restype = None
        dll.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        dll.ShowWindow.restype = wintypes.BOOL
        dll.IsIconic.argtypes = [wintypes.HWND]
        dll.IsIconic.restype = wintypes.BOOL
        _user32_dll = dll
    return _user32_dll


def force_foreground(widget: QWidget) -> None:
    """Show, raise and focus ``widget``, even when launched in the background by Task Scheduler."""
    if widget.isMinimized():
        widget.showNormal()
    else:
        widget.show()
    widget.raise_()
    widget.activateWindow()
    if not _native_windows():
        return
    try:
        _win32_bring_to_front(int(widget.winId()))
    except Exception as exc:  # noqa: BLE001 - best effort
        logger.debug("Could not bring the window to the foreground: %s", exc)


def bring_forward_on_click(widget: QWidget) -> None:
    """Show, raise and activate ``widget`` on the owner's own click (Bring Jarvis back, a HUD chip, the tray, the
    toast): that click is the latest input Windows saw, so Jarvis may come forward - attached to the foreground
    window's input as force_foreground's first step is, but NEVER with its synthetic Alt press (SPEC hard rule 13:
    never in HUD mode). Leaving the desktop HUD uses this, never force_foreground. While the desktop test guard is
    on (the tests and harnesses) it never reaches user32, whatever the platform."""
    from .desktop import backend as desktop_backend

    if widget.isMinimized():
        widget.showNormal()
    else:
        widget.show()
    widget.raise_()
    widget.activateWindow()
    if not _native_windows() or desktop_backend.real_backend_blocked():
        return
    try:
        user32 = _user32()
        hwnd = int(widget.winId())
        if int(user32.GetForegroundWindow() or 0) != hwnd and not _set_foreground_attached(user32, hwnd):
            logger.debug("The window did not come to the foreground (no synthetic Alt)")
    except Exception as exc:  # noqa: BLE001 - best effort
        logger.debug("Could not bring the window forward (%s)", type(exc).__name__)


def _win32_bring_to_front(hwnd: int) -> None:
    user32 = _user32()
    if int(user32.GetForegroundWindow() or 0) == hwnd:
        return
    if _set_foreground_attached(user32, hwnd):
        return
    # Last resort: a synthetic Alt press counts as recent input, which lifts
    # Windows' focus-stealing lock for this process.
    user32.keybd_event(_VK_MENU, 0, 0, 0)
    try:
        user32.SetForegroundWindow(hwnd)
    finally:
        user32.keybd_event(_VK_MENU, 0, _KEYEVENTF_KEYUP, 0)
    logger.debug("Foreground via the Alt key: %s", int(user32.GetForegroundWindow() or 0) == hwnd)


def _set_foreground_attached(user32: Any, hwnd: int) -> bool:
    """SetForegroundWindow while attached to the foreground thread's input queue."""
    foreground = user32.GetForegroundWindow()
    ours = ctypes.WinDLL("kernel32").GetCurrentThreadId()
    theirs = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
    attached = bool(theirs and theirs != ours and user32.AttachThreadInput(theirs, ours, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(theirs, ours, False)
    return int(user32.GetForegroundWindow() or 0) == hwnd


def show_without_activating(widget: QWidget) -> None:
    """Show ``widget`` on top without taking keyboard focus from the current app.

    Once the native window exists, Qt's Windows plugin reads the QWindow
    property ``_q_showWithoutActivating`` (during show()), not the widget
    attribute; the attribute covers a first show before the window exists.
    A minimized window is restored where it was, also without the focus.
    """
    if widget.isVisible() and widget.isMinimized():
        _restore_without_activating(widget)
        return
    handle = widget.windowHandle()
    widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    if handle is not None:
        handle.setProperty("_q_showWithoutActivating", True)
    try:
        if widget.isMinimized():
            widget.showNormal()
        else:
            widget.show()
    finally:
        widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        if handle is not None:
            handle.setProperty("_q_showWithoutActivating", False)


_DESKTOP_SWITCHDESKTOP = 0x0100


def session_locked() -> bool:
    """True while the Windows session is locked (the lock screen owns the input desktop).

    OpenInputDesktop fails, or SwitchDesktop to it fails, while the session is
    locked (UAC's secure desktop reads as locked too, for a few seconds). Always
    False elsewhere, under the offscreen test platform and when the check fails.
    """
    if not _native_windows():
        return False
    try:
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        user32.OpenInputDesktop.restype = wintypes.HANDLE
        user32.SwitchDesktop.argtypes = [wintypes.HANDLE]
        user32.SwitchDesktop.restype = wintypes.BOOL
        user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        desktop = user32.OpenInputDesktop(0, False, _DESKTOP_SWITCHDESKTOP)
        if not desktop:
            return True
        try:
            return not user32.SwitchDesktop(desktop)
        finally:
            user32.CloseDesktop(desktop)
    except Exception as exc:  # noqa: BLE001 - an unknown answer never holds anything back
        logger.debug("Could not check whether the session is locked: %s", exc)
        return False


def _restore_without_activating(widget: QWidget) -> None:
    """Un-minimize ``widget`` without taking the focus.

    Qt restores a minimized window with SW_SHOWNORMAL, which activates it; on
    Windows this asks for SW_SHOWNOACTIVATE instead (Qt follows the new state
    from the window's WM_SIZE). Elsewhere, or if that did not work, showNormal().
    """
    if _native_windows():
        try:
            user32 = _user32()
            hwnd = int(widget.winId())
            user32.ShowWindow(hwnd, _SW_SHOWNOACTIVATE)
            if not user32.IsIconic(hwnd):
                return
        except Exception as exc:  # noqa: BLE001 - best effort; showNormal() below still restores
            logger.debug("Could not restore the window without activating it: %s", exc)
    widget.showNormal()


# --------------------------------------------------------------------------
# Small widget helpers
# --------------------------------------------------------------------------

def _keeps_space(widget: QWidget | None) -> bool:
    """Space belongs to this focus widget, not to the reading view's play / pause shortcut: a
    button (pressed, then clicked on release) or a text field such as Ask Jarvis's bar (it types a
    space). The read-only transcript is neither, so Space there still plays and pauses."""
    if isinstance(widget, (QAbstractButton, QLineEdit, QPlainTextEdit)) or board_view.keeps_space(widget):
        return True
    return isinstance(widget, QTextEdit) and not widget.isReadOnly()


def _label(font: QFont, color: str, *, wrap: bool = False, name: str = "") -> QLabel:
    """A plain-text label (page text is never interpreted as HTML)."""
    return hud.make_label("", font, color, wrap=wrap, name=name)


def _caps(font: QFont) -> QFont:
    """``font`` drawn in capitals; the label's text() keeps the original case."""
    font.setCapitalization(QFont.Capitalization.AllUppercase)
    return font


def _caps_meta(panel: hud.ChamferPanel) -> None:
    """Draw the panel's right-hand meta in capitals ("8 SECTIONS"); its text() keeps the case."""
    panel.meta_label.setFont(_caps(panel.meta_label.font()))


def _set_status_style(label: QLabel, is_error: bool, normal: str) -> None:
    """Amber for problems; the "error" property stays readable for anyone inspecting the label."""
    hud.set_label_color(label, hud.AMBER if is_error else normal)
    label.setProperty("error", is_error)


class _ElidedLabel(QLabel):
    """One line of plain text, elided at its width (the whole text is the tooltip then); it never
    asks for more width than it gets, so a toolbar never pushes its window wider."""

    def __init__(self, font: QFont, color: str) -> None:
        super().__init__()
        self._full = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setFont(font)
        hud.set_label_color(self, color)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def set_full_text(self, text: str) -> None:
        self._full = text or ""
        self.setAccessibleName(self._full)
        self._render()

    def full_text(self) -> str:
        return self._full

    def _render(self) -> None:
        shown = QFontMetricsF(self.font()).elidedText(self._full, Qt.TextElideMode.ElideRight,
                                                     max(0, self.contentsRect().width() - 1))
        self.setToolTip(hud.plain_tooltip(self._full) if shown != self._full else "")
        super().setText(shown)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return QSize(0, super().minimumSizeHint().height())

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self._render()


@dataclasses.dataclass
class _MemoryLink:
    """What a memory link in the conversation acts on (memory only; never logged)."""

    kind: str                          # "undo_add" | "undo_forget" | "save_suggestion"
    note: Any = None                   # memory.MemoryEntry as saved (undo_add) or as removed (undo_forget)
    suggestion: int = 0                # the pending suggestion's id (save_suggestion)
    entry_id: int = 0                  # the conversation entry that carries the link
    place: int | None = None           # undo_forget: where the note was among the notes

    def __repr__(self) -> str:
        return f"_MemoryLink({self.kind})"


@dataclasses.dataclass
class _MemorySuggestion:
    """A note the planner suggested, pending until Save / Remember this or Dismiss (memory only)."""

    id: int
    text: str
    entry_id: int
    link: int

    def __repr__(self) -> str:
        return f"_MemorySuggestion({self.id}, {len(self.text)} chars)"


def _memory_meta(entry: MemoryEntry) -> str:
    """"TOLD . OCT 10" / "SUGGESTED . OCT 10 . EDITED" (MEMORY's meta line under a note)."""
    parts = ["SUGGESTED" if entry.source == SOURCE_SUGGESTED else "TOLD"]
    try:
        made = datetime.fromisoformat(entry.created)
        parts.append(f"{_MONTHS[made.month - 1].upper()} {made.day}")
    except ValueError:
        pass
    if entry.changed:
        parts.append("EDITED")
    return f" {DOT} ".join(parts)


def _screen_area(point: QPoint) -> QRect:
    screen = QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()
    return screen.availableGeometry()


def _short(text: str, limit: int = 90) -> str:
    """One line of at most ``limit`` characters (activity sub-lines)."""
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[:limit - 3].rstrip() + "..."


def _section_title(section: Section) -> str:
    if section.title:
        return section.title
    return {"intro": "Intro", "outro": "Outro"}.get(section.key, "Section")


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _needs_ok(count: int) -> str:
    """"1 needs your OK" / "2 need your OK" (prompt chip and calendar chip tooltip)."""
    return f"{count} needs your OK" if count == 1 else f"{count} need your OK"


# --------------------------------------------------------------------------
# Views: prompt
# --------------------------------------------------------------------------

_PROMPT_ORB_PX = 112
_DETAIL_CAPS_MAX = 48     # longer details (errors, setup hints) read better as prose than mono caps


class PromptView(QWidget):
    """The "Your AM briefing is ready. Hear it now?" screen: status orb, question and answers."""

    readNow = Signal()
    later = Signal(int)
    dismiss = Signal()

    def __init__(self, short_minutes: int, long_minutes: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.orb = hud.Orb(_PROMPT_ORB_PX, hud.ORB_WAITING)
        self.state_label = hud.StateLabel(hud.ORB_WAITING)
        self.headline = hud.SpeechLabel()
        self.headline.setObjectName("headline")
        self.detail = _label(_caps(hud.mono_font(11, 400, 0.08)), hud.TEXT_MUTED, wrap=True, name="detail")
        self._detail_prose = False
        self.status = _label(hud.mono_font(11, 400, 0.02), hud.TEXT_SOFT, wrap=True, name="status")
        self.pending_chip = hud.HudChip("")
        self.pending_chip.hide()
        self.countdown = _label(hud.mono_font(11, 400, 0.04), hud.TEXT_DIM, name="countdown")
        self.read_button = hud.HudButton("Read now", hud.PRIMARY)
        self.short_button = hud.HudButton(f"Later ({short_minutes} min)")
        self.long_button = hud.HudButton(f"Later ({long_minutes} min)")
        self.dismiss_button = hud.HudButton("Dismiss", hud.LINK)
        self.read_button.clicked.connect(lambda: self.readNow.emit())
        self.short_button.clicked.connect(lambda: self.later.emit(short_minutes))
        self.long_button.clicked.connect(lambda: self.later.emit(long_minutes))
        self.dismiss_button.clicked.connect(lambda: self.dismiss.emit())
        self._build_layout()

    def _build_layout(self) -> None:
        texts = QVBoxLayout()
        texts.setSpacing(6)
        for widget in (self.state_label, self.headline, self.detail, self.status):
            texts.addWidget(widget)
        chip_row = QHBoxLayout()
        chip_row.setContentsMargins(0, 2, 0, 0)
        chip_row.addWidget(self.pending_chip)
        chip_row.addStretch(1)
        texts.addLayout(chip_row)
        texts.addStretch(1)
        body = QHBoxLayout()
        body.setContentsMargins(14, 14, 14, 0)
        body.setSpacing(18)
        body.addWidget(self.orb, 0, Qt.AlignmentFlag.AlignTop)
        body.addLayout(texts, 1)
        # Room around the buttons: the Read now glow is drawn outside the button.
        buttons = QHBoxLayout()
        buttons.setContentsMargins(14, 0, 14, 0)
        buttons.setSpacing(6)
        for button in (self.read_button, self.short_button, self.long_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        footer = QHBoxLayout()
        footer.setContentsMargins(12, 0, 14, 0)
        footer.addWidget(self.dismiss_button)
        footer.addStretch(1)
        footer.addWidget(self.countdown)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(body, 1)
        layout.addSpacing(14)
        layout.addLayout(buttons)
        layout.addSpacing(8)
        layout.addLayout(footer)

    def set_content(self, headline: str, detail: str, status: str, status_is_error: bool,
                    can_read: bool) -> None:
        self.headline.setText(headline)
        self._set_detail(detail)
        self.status.setText(status)
        self.status.setVisible(bool(status))
        _set_status_style(self.status, status_is_error, hud.TEXT_SOFT)
        for button in (self.read_button, self.short_button, self.long_button):
            button.setEnabled(can_read)

    def _set_detail(self, text: str) -> None:
        prose = len(text) > _DETAIL_CAPS_MAX or "\n" in text
        if prose != self._detail_prose:
            self._detail_prose = prose
            self.detail.setFont(hud.body_font(13) if prose else _caps(hud.mono_font(11, 400, 0.08)))
            hud.set_label_color(self.detail, hud.TEXT_SOFT if prose else hud.TEXT_MUTED)
        self.detail.setText(text)
        self.detail.setVisible(bool(text))

    def set_countdown(self, text: str) -> None:
        self.countdown.setText(text)
        self.countdown.setVisible(bool(text))

    def set_state(self, state: str) -> None:
        """Orb and state label: waiting on the user, working (first fetch) or standby (problem)."""
        self.orb.set_state(state)
        if state != self.state_label.state():
            self.state_label.set_state(state)

    def set_pending(self, count: int) -> None:
        """The amber "2 NEED YOUR OK" chip (hidden when nothing waits for a decision)."""
        if count > 0:
            self.pending_chip.set_text(_needs_ok(count))
        self.pending_chip.setVisible(count > 0)


# --------------------------------------------------------------------------
# Views: reading
# --------------------------------------------------------------------------

_PROPORTIONAL = QTextBlockFormat.LineHeightTypes.ProportionalHeight.value
_FIXED_HEIGHT = QTextBlockFormat.LineHeightTypes.FixedHeight.value
_PAUSE_GAP_PX = 8.0
_HEADING_TOP_PX = 18.0
_ROW_GAP_PX = 4.0
_ROW_PAD_PX = 3.0             # highlight band above and below the item's text
_INDENT_PX = 18
_DOC_MARGIN_PX = 14
_SCROLL_ANCHOR = 0.35          # highlighted block sits this far down the panel
_MANUAL_SCROLL_HOLD_S = 4.0
_BULLET = "\u2022 "   # typographic bullet before list entries
_LIST_PREFIX_RE = re.compile(r"^(?:\d+\.\s|\[[ xX]\]\s)")
_SECTIONS_POPOVER_WIDTH = 300  # the SECTIONS list (the artboard's left-column width)
_SECTIONS_POPOVER_MIN_PX = 220  # it may reach past the window bottom rather than get smaller
_ITEM_COLORS = {ITEM_NOTE: hud.AMBER, ITEM_INTRO: hud.TEXT_SOFT, ITEM_OUTRO: hud.TEXT_SOFT,
                ITEM_SUBHEADING: hud.TEXT_BRIGHT}
_NOT_READ_SUFFIX = "  (not read aloud)"


def _line_percent(font: QFont, css_line_height: float) -> int:
    """Qt's proportional line height for a CSS ``line-height`` (Qt's is relative to the font's own height)."""
    natural = QFontMetricsF(font).height()
    return round(100 * css_line_height * font.pixelSize() / natural) if natural > 0 else 100


class _TranscriptStyle:
    """Fonts and line heights of the transcript (built once the fonts are loaded)."""

    def __init__(self) -> None:
        self.body = hud.body_font(14)
        self.heading = _caps(hud.mono_font(11, 500, 0.16))
        self.subheading = hud.body_font(14, 600)
        self.body_metrics = QFontMetricsF(self.body)
        self.body_line = _line_percent(self.body, 1.6)
        self.heading_line = _line_percent(self.heading, 1.5)


class _Transcript(QTextBrowser):
    """The reading panel's text on a transparent ground.

    The current item is drawn like the artboard's agenda rows (a glowing 3 px
    accent bar on the left and a left-to-right cyan gradient) under the text,
    plus an ExtraSelection that brightens the item's own text.
    """

    def __init__(self, style: _TranscriptStyle) -> None:
        super().__init__()
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.viewport().setAutoFillBackground(False)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setUndoRedoEnabled(False)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.document().setDefaultFont(style.body)
        self.document().setDocumentMargin(_DOC_MARGIN_PX)
        self.document().setIndentWidth(_INDENT_PX)
        self._row = -1

    def set_row(self, block_number: int) -> None:
        """Draw the agenda-row highlight behind this block (-1: none)."""
        if block_number != self._row:
            self._row = block_number
            self.viewport().update()

    def row(self) -> int:
        return self._row

    def row_rect(self) -> QRectF | None:
        """The highlighted row in viewport coordinates, or None."""
        if self._row < 0:
            return None
        block = self.document().findBlockByNumber(self._row)
        layout = block.layout() if block.isValid() and block.text() else None
        if layout is None or layout.lineCount() == 0:
            return None
        first, last = layout.lineAt(0), layout.lineAt(layout.lineCount() - 1)
        top = layout.position().y() + first.y()
        bottom = layout.position().y() + last.y() + last.height()
        offset = self.verticalScrollBar().value()
        return QRectF(2, top - offset - _ROW_PAD_PX, self.viewport().width() - 4,
                      bottom - top + 2 * _ROW_PAD_PX)

    def paintEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        rect = self.row_rect()
        if rect is not None:
            painter = QPainter(self.viewport())
            try:
                hud.paint_row_highlight(painter, rect, hud.ACCENT, dpr=self.devicePixelRatioF())
            finally:
                painter.end()
        super().paintEvent(event)


class _DashedRule(QWidget):
    """A 1 px dashed line (the artboard's ``border-bottom: 1px dashed``)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(1)

    def paintEvent(self, _event: Any) -> None:  # noqa: N802 - Qt override
        painter = QPainter(self)
        try:
            pen = QPen(hud.rgba(hud.ACCENT, 0.2), 1)
            pen.setDashPattern([4.0, 3.0])
            painter.setPen(pen)
            painter.drawLine(0, 0, self.width(), 0)
        finally:
            painter.end()


@dataclasses.dataclass(frozen=True)
class _Tier:
    """Column widths and orb size for reading views at least ``min_width`` wide."""

    min_width: int
    left: int
    right: int
    orb: int


# Wide (artboard), default 1120 px window, minimum 900 px window, and screens too small for that.
_TIERS = (_Tier(1320, 300, 372, 168), _Tier(1040, 260, 340, 168), _Tier(860, 230, 300, 112),
          _Tier(0, 190, 250, 96))
# A reading view shorter than this (a window under ~580 px; with Ask's command bar, add its height)
# gets a smaller orb, a 2-line spoken line and a tighter panel strip: room for the JARVIS / BRIEFING tabs.
_SHORT_VIEW_BELOW = 520
_SHORT_STRIP_PAD = 6
_SPEECH_LINES = 3          # the spoken line under the orb is cut to this many lines
STRIP_CAPTION = f"Conversation {DOT} the last day"   # the centre panel's strip on the JARVIS tab
STRIP_CAPTION_SHORT = "Conversation"                 # ... when the whole caption does not fit
CLEAR_CONVERSATION_TEXT = "Clear conversation"       # the Transcript drawer's head
CLEAR_CONVERSATION_TIP = ("Clear this conversation, here and on this PC (conversation.json): Jarvis forgets what "
                          "was said. Notes, cards and LIVE stay")
LIVE_AWAY_TEXT = live_view.AWAY_TEXT                  # the Live screen while the pop-out shows the steps
POP_OUT_TEXT = live_view.POP_OUT_LABEL                # the name of the Live strip's Pop out (an icon)
POP_OUT_TIP = "Show LIVE in its own window - put it on a second screen"
CLEAR_TEXT = "Clear"
CLEAR_TIP = "Clear what is shown here (nothing else changes; nothing was saved)"
DOCK_TIP = "Put LIVE back in the main window"
# The hologram's screens (HOLOGRAM_SPEC 11.1; round 1): Home and the panel pages keep the old tab numbers.
SCREEN_HOME = hud.TAB_JARVIS
SCREEN_BRIEFING = hud.TAB_BRIEFING
SCREEN_LIVE = hud.TAB_LIVE
SCREEN_MEMORY = hud.TAB_MEMORY
SCREEN_APPROVALS = 4
SCREEN_FOLLOWUPS = 5
SCREEN_SETTINGS = 6
SCREEN_MEETINGS = 7                 # [meetings]: the recorded meetings and the start card
SCREEN_AGENTS = 8                   # [standing]: the standing agents and rules, their receipts and reports
SCREEN_DOCS = 9                     # [docs]: the documents and datasheets kept on this PC (build plan item 5)
SCREENS = (SCREEN_HOME, SCREEN_BRIEFING, SCREEN_LIVE, SCREEN_MEMORY, SCREEN_APPROVALS, SCREEN_FOLLOWUPS,
           SCREEN_SETTINGS, SCREEN_MEETINGS, SCREEN_AGENTS, SCREEN_DOCS)
# The motion prototype: the Dock shows each screen's name from this reading-view width (a window of about
# 1,036 px: the main column keeps the 824 px of the smallest window), and folds to glyphs below it.
DOCK_LABELS_FROM = holo.DOCK_WIDTH_LABELLED + 824
FIND_ACTION_HINT = "ACTION"
FIND_ASK_HINT = "ENTER"
FIND_RECORD_KEY = "meetings:record"     # the Find list's "Record a meeting": opens the start card, never records
FIND_RECORD_LABEL = "Record a meeting"
FIND_DESKTOP_KEY = "desktop:switch"     # the Find list's "Desktop": exactly the Dock's Desktop (the HUD switch)
_FIND_ICONS = {dock_mod.HOME: "home", **dock_mod.GLYPHS}
_SCREEN_SLOTS = {SCREEN_HOME: dock_mod.HOME, SCREEN_BRIEFING: dock_mod.BRIEFING, SCREEN_LIVE: dock_mod.LIVE,
                 SCREEN_MEMORY: dock_mod.MEMORY, SCREEN_APPROVALS: dock_mod.APPROVALS,
                 SCREEN_FOLLOWUPS: dock_mod.FOLLOWUPS, SCREEN_SETTINGS: dock_mod.SETTINGS,
                 SCREEN_MEETINGS: dock_mod.MEETINGS, SCREEN_AGENTS: dock_mod.AGENTS, SCREEN_DOCS: dock_mod.DOCS}
_SLOT_SCREENS = {slot: screen for screen, slot in _SCREEN_SLOTS.items()}
_LIST_HEIGHT_MAX = 100_000          # ... whose cards take the screen's whole height
# Statuses the Briefing screen's transport already says (its quiet line leaves them out).
_QUIET_STATUS_RE = re.compile(r"^(?:Playing|Paused|Finished|Loading)(?: \(([^)]*)\))?(?: - (.*))?$", re.S)


def _briefing_notice(status: str) -> str:
    """What the Briefing screen's quiet line keeps of the reading status: "Playing" goes (the transport
    says it), "Playing (offline voice) - Your PM briefing is due" reads "Offline voice \u00b7 Your PM ..."."""
    match = _QUIET_STATUS_RE.match(status or "")
    if match is None:
        return status or ""
    extra, note = match.group(1) or "", match.group(2) or ""
    return f" {hud.MIDDLE_DOT} ".join(part for part in (extra[:1].upper() + extra[1:], note) if part)

HOME_BRIEFING_CHIP = "Briefing ready"
_CONFIRMED_CARDS = (hud.CARD_ADDED, hud.CARD_EXISTS, hud.CARD_DONE, hud.CARD_SENT)  # a card that flies to Approvals
HOME_PLAN_CHIP = "Plan ready"        # cyan: the plan just made is in the Transcript (its blocks on Approvals)
HOME_BRIEF_CHIP = "Brief ready"      # cyan: the meeting brief just made is in the Transcript
MOMENT_PLAN = "plan"                 # Home's plan moment (plan_view.PlanStage, HOLOGRAM_SPEC 16.4)
MOMENT_BRIEF = "brief"               # Home's brief moment (brief_view.BriefStage, HOLOGRAM_SPEC 16.5)
DAY_VIEW_TITLE = "Day view"
TRANSCRIPT_TITLE = "Transcript"
BOARD_TITLE = "Board"                # the board as a drawer (the safety net of a frames area under 360 px)
BOARD_SHORTCUT = "Ctrl+B"            # the new look: fold the board away and back (the header's Board button)


def board_chip_text(count: int) -> str:
    """Folded Home's chip that brings the board back: "9 on the board" (DESIGN-SPEC 2.4)."""
    return f"{max(0, int(count))} on the board"


# What the hero orb shows for the old activity states (spec 12.6).
_ORB_BASE = {hud.ORB_SPEAKING: orb_mod.SPEAKING, hud.ORB_WORKING: orb_mod.THINKING,
             hud.ORB_LISTENING: orb_mod.LISTENING, hud.ORB_WAITING: orb_mod.WAITING}
PAUSED_WORD = "PAUSED"
TASK_STOP_TEXT = "Stop"                  # beside Home's chip of a task
# Home's error tiles (HOLOGRAM_SPEC 16.7): one sentence and one action each; the first by this order shows.
ERROR_BRIEFING = "briefing"             # the briefing could not be loaded: Retry (the Briefing screen's own Retry)
ERROR_SIGN_IN = "claude"                # Claude Code isn't signed in: How to fix (its existing help text)
ERROR_MAIL = "mail:"                    # + the card's action id: Gmail refused a Reply / Email: Retry (opens it)
BRIEFING_ERROR = states_view.ErrorInfo(ERROR_BRIEFING, "Not loaded", "Couldn't load your briefing.",
                                       states_view.RETRY_TEXT)
SIGN_IN_SENTENCE = "Claude Code isn't signed in."
SIDE_CHIP_CAP = 44                      # the desk's side chip: the tile's words, cut to this many characters
SIGN_IN_HELP = "Sign Claude Code in to your claude.ai plan, then ask again."
MAIL_REFUSED_SENTENCE = "Gmail refused the {what}."


def needs_ok_chip(count: int) -> str:
    """The amber Home chip: "1 needs your OK" / "3 need your OK"."""
    return f"{count} needs your OK" if count == 1 else f"{count} need your OK"
SHOW_WINDOW_TEXT = live_view.SHOW_WINDOW_TEXT
BRING_BACK_TEXT = live_view.BRING_BACK_TEXT
SEE_STEPS_TEXT = "See every step"                    # the link under an Ask's answer in the conversation
LOCAL_SPOKEN_LEAD = "This is from the simpler model on this PC, {sir}."   # said before an answer made here
# Canvas part 3: the ask line's status line never repeats what the caption carried (ReadingView.caption_said).
CAPTION_CARRIED = 6                  # the caption's last lines kept for the check
CAPTION_MATCH = 10                   # a line's first words that must be found as they are, in order
_WORD = re.compile(r"\w+")


def _caption_words(text: str) -> list[str]:
    """A line's words for the canvas's check: letters and digits only, lower case (punctuation, marks and a source's
    [1] apart, as the caption and the status line may write them)."""
    return [word for word in _WORD.findall((text or "").casefold()) if not word.isdigit() or len(word) > 1]


def _words_run(part: list[str], whole: list[str]) -> bool:
    """``part`` (not empty) stands in ``whole`` as it is, in order."""
    size = len(part)
    return 0 < size <= len(whole) and any(whole[at:at + size] == part for at in range(len(whole) - size + 1))


def _words_carried(words: list[str], carried: list[list[str]]) -> bool:
    """These words are what the caption carried: its line's first words stand in them, or they stand in its line."""
    if not words:
        return False
    for line in carried:
        if len(line) < 3 or len(words) < 3:     # a line of a word or two: only the same words
            if line == words:
                return True
        elif _words_run(line[:CAPTION_MATCH], words) or _words_run(words[:CAPTION_MATCH], line):
            return True
    return False


def _error_rank(key: str) -> tuple[int, str]:
    """Home shows the briefing's error first, then Claude Code's sign-in, then a refused mail."""
    return ({ERROR_BRIEFING: 0, ERROR_SIGN_IN: 1}.get(key, 2), key)


class ReadingView(QWidget):
    """The assistant screen (the reading screen of older versions), in the hologram's round 1 layout.

    HOLOGRAM_SPEC 11 / 16.0: ``dock`` (the Dock, left edge) opens the screens, ``header``
    (home.HoloHeader: wordmark, state word, the clock that opens the Day view, mute, minimize, close)
    sits over them. Screens (``set_tab(index)``, ``current_tab()``, ``tabChanged``; Ctrl+1..6, Ctrl+,):
    Home (SCREEN_HOME = hud.TAB_JARVIS: ``stage`` with the ``hero`` orb, ``echo``, ``captions``, one
    quiet chip, the command bar, the Transcript drawer holding ``conversation`` (round 2, part 3a: a
    transcript_view.TranscriptLog; the app keeps its last day on this PC, and the drawer's Clear
    conversation, ``transcript_clear_button``, emits ``clearConversation``), an open offer as ONE amber
    tile beside the orb (``offer_tile``,
    ``set_offers``: its commit is the offer's own link, ``homeLink``; Not now, ``offerNotNow``) and the plan or
    the brief in place of the orb (``show_plan`` / ``show_brief``: ``plan_stage``, ``brief_stage``; the brief's
    reply cards are NEEDS YOUR OK's own, lent while it shows)), Briefing (STATUS and
    the orb row, the controls and the panel with the transcript, as before), Approvals (NEEDS YOUR OK),
    Live (round 2, HOLOGRAM_SPEC 16.3: ``live_stage``, a live_view.LiveStage - the strip with ``live_status``
    (a live_view.LiveReadout), Pop out and Clear, the timeline ``live_log`` with ACTIVITY under it and the
    focal picture; "LIVE is in its own window, sir." while the pop-out shows it), Memory (round 2, part 2b:
    ``memory_view``, a memory_view.MemoryStage - the focal suggestion tile, the Add field, the notes), Follow-ups
    (``followups_stage``, a followups_view.FollowupsStage - WAITING ON YOU / OWED TO YOU with the focal row; both
    for the bundle) and Settings (``settings_page``, a settings_view.SettingsStage: the groups, read only). The
    agenda panel lives in the Day view's drawer (TODAY / DEADLINES; its Connect link emits ``connectCalendar``).
    ``tabChanged(index)`` when the current screen changes (the Dock, Ctrl+1..6, Ctrl+,, ``set_tab``).
    Desktop ([desktop] on: ``set_desktop_available``) is the Dock's switch to the HUD, not a screen: its click,
    Ctrl+8 and the Find list's "Desktop" emit ``desktopRequested`` and change nothing else. While Jarvis is on the
    desktop HUD (desktop_ui; the window hidden, never closed) ``hold_screens(record)`` makes ``set_tab`` only record
    the screen asked for, ``set_hud_present`` counts that time as present for the start-up, and ``glanceChanged``
    tells the HUD's chips and orb that "Briefing ready", "N need your OK", REC or the look changed
    (``is_new_briefing()``, ``pending_count()``, ``recording_state()``, ``look()``); back in the window after the
    switch's flight, ``replay_screen()`` assembles the screen shown as a screen change does.

    Alive (the approved motion prototype; ``[ui] motion`` through holo.motion_level): the Dock is labelled
    (each screen's glyph and name, 200 px) from ``DOCK_LABELS_FROM`` px wide and folds to glyphs below;
    Ctrl+K or the header's "Find or ask anything" open ``find_overlay`` (a find_view.FindOverlay;
    ``open_find()``, ``find_items(query)``): the screens with what waits on them, an open offer's link
    while the productivity bundle is on (``set_find_actions``) and "Ask Jarvis: <text>" - a pick does exactly
    what the Dock button, the link (``homeLink``) or Enter in the command bar does. Each screen change plays
    ``transition`` (an alive.ScreenTransition: the scan-line wipe and the panels assembling; it never blocks
    a click or the focus), and ``arm_startup()`` (the app started) makes the first showing - and one after
    more than 30 minutes hidden (``startup``, an alive.StartupPresence; ``sync_presence()``) - play the
    start-up: the hero orb assembles, J.A.R.V.I.S. types in, ``scan_sweep`` crosses the window.

    The states (round 2, part 3b, HOLOGRAM_SPEC 16.7): ``set_waiting(waiting, run, readout)`` (the orb waits,
    "Checking for your AM briefing, sir." and when Jarvis checks), ``set_offline_voice(offline, retry)``
    (OFFLINE VOICE, the line and the steel WINDOWS VOICE badge), ``set_muted_look`` (MUTED, the pressed mute),
    ``set_quiet_probe(probe)`` (QUIET HOURS UNTIL 8:00 AM, the idle orb at 70 %) and Home's error tiles
    (``error_tile``: a briefing that could not load, ``set_ask_signed_out``, ``set_mail_refused``),
    each with one sentence and one action that only does what the screen it stands for already does.

    The old transcript panel (``transcript_panel``: the briefing's transcript with its step chips and LIVE
    marker, ``text``) and the hidden STATUS values (``status_panel``) are kept for the app's state; neither is
    shown since round 2.

    The new look's desk (part 5a; desk_ui.DeskController feeds it, desk_view draws it): while the board can be
    (``set_board_available``: [look] board on) the header's Board button, Ctrl+B (``toggle_board``) and empty Home's
    hint line (``set_board_hint``: "When I find something to show you ...", until the owner has seen the board three
    times); once the board holds frames (``set_board_count``) Home shows ``desk()`` instead of its stage - the
    conversation column (the ring's head, the turns from the Transcript's own entries, the chip row and the command
    bar moved into it: the amber chip first) beside the board's one view (``set_board_view``), the ring flying to the
    column head as it forms (``deskShown(True)``). Ctrl+B and the button fold it (Home's stage with "9 on the board",
    ``board_chip``) and bring it back; a moment (the plan, the brief) takes the stage while it shows; under a 360 px
    frames area the board is a drawer (``board_drawer``). ``board_count()`` is the HUD's "9 on the board";
    ``open_card(action_id)``: Approvals at that card (the board's go_approvals). Part 5b: F6 / Shift+F6
    (``cycle_focus``) go round the desk - the ask bar, the conversation (``focus_conversation``), the board and its
    index strip (``boardFocusRequested``: the page's own parts) - and Esc in the board or the conversation comes back to
    the ask bar (``focus_ask_bar``). Part 5c: ``set_board_held`` keeps the desk while a Clear's Bring back is offered
    with nothing left on the board (the header's count says 0); ``set_frame_lit`` halves every ring's core glow while
    a frame is lit (``glow_share()``: the HUD's ring follows through glanceChanged); open big's native dim of the Dock
    and the header (``set_chrome_dim``) and ``set_board_big`` (F6 then skips the covered conversation).

    The canvas (PLAN-canvas part 1; canvas_ui.CanvasController turns it on with ``set_canvas(True)`` while ``[look]
    board`` is on and the board's page can be): Home is ``canvas_page()`` (canvas_view.CanvasPage) - the board's one
    view over the whole of Home, with the ask line (``command_bar`` in its canvas look), the caption band and the chip
    row at its bottom centre and the one offer / error tile at its left. No Dock in canvas mode and no header on Home
    (the page draws the corners' controls); every other screen, and a moment (the plan, the brief), opens over the
    canvas as it is today, with the header and its Back (``header.back_button``; Esc does the same: ``go_home``). The
    desk never forms: ``desk_shown()`` then means "the board shows frames on the canvas" (deskShown still says so),
    ``desk_page()`` stays None, Ctrl+B folds the board away and brings it back, F6 goes the ask line, the board, its
    strip and the corner buttons. ``mic_level()`` / ``voice_level()`` are what the orb in the page follows.
    ``set_canvas(False)`` (the page could not start, or its renderer died for good): Home exactly as before the
    canvas - the Dock, the header, the native ring, and the read-only tiles in the desk.
    """

    playPause = Signal()
    skip = Signal()
    readEverything = Signal()
    openNotion = Signal()
    done = Signal()
    sectionClicked = Signal(int)
    approveClicked = Signal(str)
    denyClicked = Signal(str)
    lockedClicked = Signal(str)
    openLink = Signal(str)
    openSource = Signal(str)     # a card's Open (tools row): the action id, never the URL
    copyText = Signal(str)       # a card's Copy (tools row): the action id
    undoAction = Signal(str)     # a card's Undo (a hold, or Jarvis's calendar change): the action id
    holdUndo = Signal()          # the header's Undo (a Send's hidden hold, its card out of sight)
    editAction = Signal(str)     # a card's Edit (tools row): the action id
    recipientTicked = Signal(str, str, bool)   # a NEW RECIPIENT tick on a card: (action id, address, ticked)
    signInAccount = Signal(str)  # a card's Sign in (tools row): the action id
    connectCalendar = Signal()
    tabChanged = Signal(int)     # hud.TAB_JARVIS / TAB_BRIEFING / TAB_LIVE / TAB_MEMORY became current
    livePopOut = Signal()        # the LIVE page's Pop out
    liveDock = Signal()          # "Bring it back here" (the pop-out docks)
    liveClear = Signal()         # the LIVE page's Clear
    liveShowWindow = Signal()    # "Show window" (raise the pop-out)
    liveLink = Signal(str)       # a result link or an internal link id in the LIVE log
    openConfig = Signal()        # Settings: Open config.toml
    openDataFolder = Signal()    # Settings: Open the data folder
    homeLink = Signal(str)       # an offer tile's commit, a moment's See every step: the Transcript's own link
    clearConversation = Signal()  # the Transcript's Clear conversation (the app forgets what was said)
    offerNotNow = Signal(int)    # an offer tile's Not now (Home only): the offer id
    recordMeeting = Signal()     # the Find list's "Record a meeting": the start card opens (it never records)
    stopRecording = Signal()     # Stop on the header's REC or Home's (the pill and Meetings have their own)
    recordNextMeeting = Signal()  # Record on Home's next-meeting tile: that meeting's start card opens (only)
    recordAgendaRow = Signal(str)  # Record on a Day view meeting row (its key): that meeting's start card (only)
    desktopRequested = Signal()  # the Dock's Desktop, Ctrl+8 or the Find list's Desktop: switch to the HUD (only)
    glanceChanged = Signal()     # Briefing ready, N need your OK, REC or the look changed (the desktop HUD's mirror)
    taskChipClicked = Signal()   # Home's chip of a task (agent_feed; only while [agent] is on)
    taskStopClicked = Signal()   # ... and its Stop
    # The new look's desk (part 5a; desk_ui.DeskController feeds it): the desk formed (True) or Home went back to its
    # stage (False); a turn's "4 frames on the board" (its entry id); the desk's layout changed (compact or not).
    deskShown = Signal(bool)
    boardTokenClicked = Signal(int)
    deskLayoutChanged = Signal()
    # Part 5b: F6's cycle reached the board - "board" / "strip" (into the page), "next" / "prev" (on from where the
    # focus is in it); the desk controller hands it to the page (board.view.BoardView.focus_part).
    boardFocusRequested = Signal(str)
    # The canvas (PLAN-canvas part 1): canvas mode went on (True) or off (False: the fallback); the window follows.
    canvasChanged = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._style = _TranscriptStyle()
        self._block_numbers: dict[tuple[int, int], int] = {}
        self._current = (-1, -1)
        self._user_scrolled_at = -math.inf
        self._speech_fallback = ""
        self._speech_text = ""                # what set_speech was given ("" shows the fallback)
        self._new_label = ""                  # "Your AM briefing is ready to view" while NEW
        self._rows: tuple[hud.SectionRowInfo, ...] = ()
        self._steps: list[tuple[str, str]] = []
        self._shown_section: int | None = None
        self._tier: _Tier | None = None
        self._short = False                   # a very short view (_fit_short)
        self._doc_folded = False              # ... on the narrowest tier: no title line on BRIEFING
        self._state_text: str | None = None   # the state label's own text (PLANNING), None for the state's
        self._marker_live = True              # the briefing's LIVE marker should show (as built; not on LIVE)
        self._has_script = False              # a briefing is loaded (else the Briefing screen loads / failed)
        self._controls = ("Play", False)      # (primary text, can skip) as set_controls had them
        self._minutes = 0                     # about how long the briefing reads
        self._lens_previous = ""              # the lens's previous line (same section only)
        self._lens_section = -1
        self._make_status_column()
        self._make_center_column()
        self._make_sections_popover()
        self._make_side_column()
        self._make_hologram()
        self._scroll_animation = QPropertyAnimation(self.text.verticalScrollBar(), b"value", self)
        self._scroll_animation.setDuration(220)
        self._scroll_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.text.verticalScrollBar().actionTriggered.connect(self._on_user_scroll)
        # Space plays/pauses unless a button has focus (BriefingWindow.event lets the button have it).
        shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        shortcut.setAutoRepeat(False)   # holding Space must not toggle over and over
        shortcut.activated.connect(lambda: self.playPause.emit())
        # The Dock's Ctrl+1..6 and Ctrl+, (HOLOGRAM_SPEC 11.1; the old tabs were Ctrl+1..4), and Ctrl+Space:
        # Home with the command bar focused (the owner's own key, so the focus may move).
        self._shortcuts = self.dock.install_shortcuts(self)
        ask = QShortcut(QKeySequence("Ctrl+Space"), self)
        ask.setContext(Qt.ShortcutContext.WindowShortcut)
        ask.activated.connect(self.focus_command_bar)
        self._shortcuts.append(ask)
        find = QShortcut(QKeySequence(find_view.FIND_SHORTCUT), self)     # the Find list (the motion prototype)
        find.setContext(Qt.ShortcutContext.WindowShortcut)
        find.setAutoRepeat(False)
        find.activated.connect(self.open_find)
        self._shortcuts.append(find)
        # The new look: Ctrl+B folds the board away and brings it back (only while the board can be).
        self._board_shortcut = QShortcut(QKeySequence(BOARD_SHORTCUT), self)
        self._board_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._board_shortcut.setAutoRepeat(False)
        self._board_shortcut.setEnabled(False)
        self._board_shortcut.activated.connect(self.toggle_board)
        self._shortcuts.append(self._board_shortcut)
        # F6 / Shift+F6 cycle the desk's parts: the ask bar, the conversation, the board and its index strip (part 5b,
        # DESIGN-SPEC 3.6; only while the board can be, and only on the desk). The board's key filter lets them reach
        # these from the page too.
        self._cycle_shortcuts: list[QShortcut] = []
        for sequence, forward in ((QKeySequence(Qt.Key.Key_F6), True),
                                  (QKeySequence(Qt.KeyboardModifier.ShiftModifier | Qt.Key.Key_F6), False)):
            cycle = QShortcut(sequence, self)
            cycle.setContext(Qt.ShortcutContext.WindowShortcut)
            cycle.setEnabled(False)
            cycle.activated.connect(lambda forward=forward: self.cycle_focus(forward))
            self._cycle_shortcuts.append(cycle)
            self._shortcuts.append(cycle)
        self._build_layout()
        self._show_screen(SCREEN_HOME)

    # ---- construction ----------------------------------------------------

    def _make_status_column(self) -> None:
        # Compact (tighter than the artboard), so the agenda below gets the room.
        self.status_panel = hud.ChamferPanel("Status", padding=(16, 12, 16, 12), spacing=8)
        self.progress_bar = hud.TelemetryBar("Progress", "0 / 0", 0.0, hud.ACCENT)
        self.voice_bar = hud.TelemetryBar("Voice", "--", 0.0, hud.TEXT_DIM)
        self.updated_bar = hud.TelemetryBar("Updated", "--", 0.0, hud.TEXT_DIM)
        self.approvals_bar = hud.TelemetryBar("Needs your OK", "0", 0.0, hud.AMBER)
        self.status = _label(hud.mono_font(11, 400, 0.02), hud.TEXT_SOFT, wrap=True, name="status")
        for widget in (self.progress_bar, self.voice_bar, self.updated_bar, self.approvals_bar,
                       self.status):
            self.status_panel.body_layout.addWidget(widget)
        # Technical readouts live in LIVE only (the owner's decision): STATUS keeps the values, unshown.
        self.status_panel.setParent(self)
        self.status_panel.hide()
        self.agenda_panel = hud.AgendaPanel("Today")
        self.agenda_panel.linkClicked.connect(self.connectCalendar)
        self.agenda_panel.recordClicked.connect(self._on_agenda_record)

    def _make_sections_popover(self) -> None:
        """SECTIONS: a button before the Briefing screen's section track and the list it opens (rows keep
        their states)."""
        self.sections_button = briefing_view.SectionsButton()
        self.sections_button.setToolTip("The briefing's sections: click one to play from there")
        self.sections_button.setEnabled(False)
        self.sections_button.toggled.connect(self._on_sections_toggled)
        self.sections_popover = hud.Popover("Sections", "", parent=self)
        self.sections_popover.closed.connect(self._on_sections_closed)
        self.sections_panel = self.sections_popover.panel
        _caps_meta(self.sections_panel)
        self.sections = hud.SectionList()
        self.sections.rowClicked.connect(self._on_section_row)
        self.sections_panel.body_layout.addWidget(self.sections, 1)

    def _make_center_column(self) -> None:
        # The activity state (orb / state_label: STANDBY, SPEAKING, WORKING, PLANNING ...): kept for the
        # app's state, not shown since round 2 (the compact orb on Briefing and the header's word show it).
        self.orb = hud.Orb(168, hud.ORB_WORKING, parent=self)
        self.orb.hide()
        self.state_label = hud.StateLabel(hud.ORB_WORKING, parent=self)
        self.state_label.hide()
        # The line being read: the Briefing screen's reading lens (Sora 22 / 33, ink-1).
        self.speech = hud.SpeechLabel(font=holo.font("lens"), color=holo.INK_1, line_height=1.5,
                                      max_lines=_SPEECH_LINES)
        self.speech.setObjectName("speech")
        self._make_buttons()
        self.title = _label(_caps(hud.display_font(15, 600, 0.12)), hud.TEXT_BRIGHT, name="title")
        self._title_dot = _label(hud.mono_font(11), hud.TEXT_DIM)
        self._title_dot.setText(DOT)
        self.subtitle = _label(_caps(hud.mono_font(11, 400, 0.08)), hud.TEXT_MUTED, wrap=True,
                               name="subtitle")
        self.stale = _label(hud.mono_font(11, 400, 0.04), hud.AMBER, wrap=True, name="stale")
        self.stale.hide()
        self.text = _Transcript(self._style)
        self.transcript_panel = hud.MainPanel()
        self.transcript_panel.steps.installEventFilter(self)   # re-fit the chips when it resizes
        self.transcript_panel.strip.installEventFilter(self)   # and the JARVIS caption
        self._step_meter = hud.StepStrip(self)                # measures chips, never shown
        self._step_meter.setVisible(False)
        # Ask Jarvis's command bar: Home's pill at the bottom of the stage (HOLOGRAM_SPEC 11.3), shown
        # only while [ask] is enabled (set_ask_available).
        self.command_bar = hud.CommandBar()
        self.command_bar.set_holo(True)
        self.command_bar.setMaximumWidth(holo.COMMAND_MAX_WIDTH + 2 * 4)
        self._command_holder = QWidget()
        holder = QHBoxLayout(self._command_holder)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.setSpacing(0)
        holder.addStretch(1)
        holder.addWidget(self.command_bar, 1000)       # up to its maximum width, centred
        holder.addStretch(1)
        self._command_holder.setVisible(False)
        # The conversation: Home's Transcript drawer. The panel's strip caption names the LIVE and
        # MEMORY pages (where the step chips and SECTIONS are hidden).
        self.conversation = transcript_view.TranscriptLog()
        self.strip_caption = _label(_caps(hud.mono_font(11, 400, 0.12)), hud.TEXT_DIM, name="stripCaption")
        self.strip_caption.setText(STRIP_CAPTION)
        self._make_live_page()
        self._make_memory_page()

    def _make_memory_page(self) -> None:
        """The Memory screen's stage (round 2, part 2b: memory_view.MemoryStage; the productivity bundle's
        notes, its Dock slot hidden until ``set_memory_available(True)``)."""
        self.memory_view = memory_view.MemoryStage()

    def _make_live_page(self) -> None:
        """The Live screen (round 2, HOLOGRAM_SPEC 16.3): live_view.LiveStage around the timeline
        (``live_log``). The old names stay: ``live_status`` (the strip's readout), ``live_pop_button``,
        ``live_clear_button``, ``live_away`` / ``live_away_label`` / ``live_show_button`` /
        ``live_back_button`` (while the pop-out shows the steps) and ``live_page`` (the stage)."""
        self._live_summary = ""
        # One line per step (the owner's choice): the focal frame shows the step; a hold's payload opens.
        self.live_log = hud.LiveLog(thumb=live_view.THUMB, fold=True)
        self.live_log.linkClicked.connect(self.liveLink)
        self.live_stage = stage = live_view.LiveStage(self.live_log)
        self.live_page = stage
        self.live_status = stage.readout
        self.live_pop_button = stage.pop_button
        self.live_pop_button.setToolTip(POP_OUT_TIP)
        self.live_clear_button = stage.clear_button
        self.live_clear_button.setToolTip(CLEAR_TIP)
        self.live_away = stage.away
        self.live_away_label = stage.away_label
        self.live_show_button = stage.show_button
        self.live_back_button = stage.back_button
        stage.popOutClicked.connect(lambda: self.livePopOut.emit())
        stage.clearClicked.connect(lambda: self.liveClear.emit())
        stage.showWindowClicked.connect(lambda: self.liveShowWindow.emit())
        stage.bringBackClicked.connect(lambda: self.liveDock.emit())
        self.set_live_summary("Nothing running")

    def _make_buttons(self) -> None:
        # The Briefing transport (HOLOGRAM_SPEC 6 / 16.1): Play / Pause / Replay / Retry as the 56 px go button
        # (its glyph follows its text), Skip section and Open in Notion as 40 px icons, Read everything a ghost.
        self.play_button = briefing_view.TransportButton("Play", holo.GO, size=holo.SIZE_LG)
        self.skip_button = briefing_view.TransportButton("Skip section", holo.ICON, icon="skip", diameter=40)
        self.skip_button.setToolTip("Skip section")
        self.everything_button = holo.HoloButton("Read everything", holo.GHOST, icon="read_all")
        self.notion_button = briefing_view.TransportButton("Open in Notion", holo.ICON, icon="notion", diameter=40)
        self.notion_button.setToolTip("Open in Notion")
        # Done = the header's close (round 2: no Done button on the Briefing screen); kept for its tooltip (R34).
        self.done_button = hud.HudButton("Done", parent=self)
        self.done_button.hide()
        self.play_button.clicked.connect(lambda: self.playPause.emit())
        self.skip_button.clicked.connect(lambda: self.skip.emit())
        self.everything_button.clicked.connect(lambda: self.readEverything.emit())
        self.notion_button.clicked.connect(lambda: self.openNotion.emit())
        self.done_button.clicked.connect(lambda: self.done.emit())

    def _make_side_column(self) -> None:
        # Approvals (round 2, HOLOGRAM_SPEC 16.2): the cards as the focal column and the queue at their right.
        self.approvals = hud.ActionList(max_height=_LIST_HEIGHT_MAX)
        self.approvals_stage = approvals_view.ApprovalsStage(self.approvals)
        self.approvals_queue = self.approvals_stage.queue
        self.activity_panel = live_view.ActivityPanel()   # under Live's timeline, in the hologram look
        self.activity = hud.ActivityLog()
        self.activity_panel.body_layout.addWidget(self.activity, 1)

    def _make_hologram(self) -> None:
        """Round 1 of the hologram (HOLOGRAM_SPEC 11, 14, 16.0): the Dock, the header, Home's stage,
        echo, captions and chips, and the Settings page."""
        self._screen = -1
        self._agenda_slot: QVBoxLayout | None = None
        self._activity = hud.ORB_WORKING
        self._typing = False
        self._caption_carried: list[list[str]] = []   # what the caption carried lately (canvas part 3: _carried)
        self._talking = False           # the talk key's microphone is open (talk_ui): the orb listens
        self._pending = 0
        self._desktop_waiting = 0              # p2r-5: NEEDS YOUR OK cards waiting on the desktop HUD
        self._offers = 0
        self._muted_look = False
        self._offline_voice = False
        self._on_call = False              # quiet during calls: Home's resting line says so
        self._paused = False
        self._waiting = False
        self._waiting_run = ""                    # the run waited for ("AM" / "PM"; "" unknown)
        self._waiting_readout = ""                # when Jarvis checks for it ("EVERY MINUTE . UNTIL 10:27 AM")
        self._offline_retry = ""                  # when the usual voice is tried again ("" unknown)
        self._quiet_probe: Callable[[], str] | None = None   # "8:00 AM" while quiet hours hold (the bundle)
        self._quiet_until = ""
        self._address = "sir"
        self._greeting = ""
        self._errors: dict[str, states_view.ErrorInfo] = {}   # Home's error tiles (one shows), by key
        self._mail_errors: dict[str, str] = {}    # error key -> the refused Reply / Email card's action id
        self._service_states: dict[str, tuple[str, str]] = {}   # the service chips' (status, tooltip), by name
        self._new_briefing = False
        self._offer_infos: tuple[offer_view.OfferInfo, ...] = ()   # the open offers, oldest first
        self._not_now: set[int] = set()                     # offers put away on Home with Not now
        self._answer: tuple[str, int, str] = ("", 0, "")    # the answer just given: (chip text, entry id, moment)
        self._moment = ""                                   # Home's moment: "", MOMENT_PLAN or MOMENT_BRIEF
        self._moment_sync = False
        self._memory_unread = False
        self._live_activity = ""
        self._live_state = hud.LIVE_IDLE
        self.dock = dock_mod.Dock(labelled=READING_SIZE.width() >= DOCK_LABELS_FROM)
        self.dock.set_slot_visible(dock_mod.MEMORY, False)       # the productivity bundle shows them
        self.dock.set_slot_visible(dock_mod.FOLLOWUPS, False)
        self.dock.set_slot_visible(dock_mod.MEETINGS, False)     # [meetings] shows it
        self.dock.set_slot_visible(dock_mod.AGENTS, False)       # [standing] shows it (standing_ui)
        self.dock.set_slot_visible(dock_mod.DESKTOP, False)      # [desktop] shows it (set_desktop_available)
        self._desktop_on = False
        self._screen_hold: Callable[[int], None] | None = None   # on the desktop HUD: set_tab only records
        self._hud_present = False                 # on the desktop HUD: present for the start-up's clock
        self.dock.slotActivated.connect(self._on_dock_slot)
        self.header = home.HoloHeader()
        # A meeting records: REC, the time and Stop in the header (every screen) and on Home (meetings_ui).
        self._meetings_on = False
        self._recording = ""
        self._recording_warning = ""              # "No call audio" beside REC while it records ("" none)
        self._rec_badges: list[QWidget] = []      # REC in other headers (the frame's, over the prompt view)
        self.rec_badge = meetings_view.RecBadge()
        self.rec_badge.stopClicked.connect(self.stopRecording)
        self.header.add_rec_badge(self.rec_badge)
        # "Hey Jarvis" (wake_ui): HEY JARVIS in the header (every screen) and the frame header's, hidden while it is off.
        from .wake_ui import LOOK_OFF, WakeBadge

        self._wake: tuple[str, str] = ("", LOOK_OFF)
        self._wake_short = ""                   # its few words for the canvas (set_wake; canvas part 3)
        self._wake_badges: list[Any] = []
        self.wake_badge = WakeBadge()
        self.header.add_rec_badge(self.wake_badge)      # (any badge goes left of the hold note, REC's place)
        self.home_rec = meetings_view.RecBadge(home=True)
        self.home_rec.stopClicked.connect(self.stopRecording)
        self._close_tip = self.header.close_button.toolTip()
        self.header.clockClicked.connect(self.open_day_view)
        self.header.findClicked.connect(self.open_find)
        self.header.undoClicked.connect(self.holdUndo)
        self.header.boardClicked.connect(self.toggle_board)
        self.header.backClicked.connect(self.go_home)
        # The canvas (PLAN-canvas part 1): Home is the board's page (set_canvas; canvas_ui.CanvasController).
        self._canvas = False                      # canvas mode is on
        self._canvas_page: canvas_view.CanvasPage | None = None
        self._canvas_bar = False                  # the ask line is on the canvas now (else in Home's own holder)
        self._mic_level: float | None = None      # the microphone's level (0..1; None: not open)
        self._voice_level: Callable[[], float | None] | None = None   # the voice's level now (None: not timed)
        # The new look's desk (part 5a): the board beside the conversation while it holds frames. Nothing of it is made
        # until the board can be (set_board_available: [look] board on), and the desk itself at its first use.
        self._board_on = False                    # the board can be (the header's button, Ctrl+B, the hint line)
        self._board_count = 0                     # frames on the board
        self._board_held = False                  # part 5c: a Clear's Bring back is offered: the desk stays for it
        self._frame_lit = False                   # part 5c: a frame is lit (every ring's core glow halves)
        self._board_big = False                   # part 5c: a frame is open big (the view spans both columns)
        self._chrome_dim = 1.0                    # part 5c: the Dock and the header's strength (open big: 0.2)
        self._chrome_effects: list[Any] = []
        self._chrome_anim: Any = None
        self._board_folded = False                # Ctrl+B folded it: Home's stage with "9 on the board"
        self._board_hint = False                  # empty Home's hint line may show (seen fewer than three times)
        self._board_view: QWidget | None = None   # the board's one view (desk_ui makes it), in the desk or the drawer
        self._desk: desk_view.DeskPage | None = None
        self._desk_shown = False
        self._ring_flight: desk_view.RingFlight | None = None
        self._ground_painter: Callable[..., Any] | None = None   # the window's ground under the desk's ring
        self._turn_frames: Callable[[int], int] = lambda _entry: 0
        self.board_drawer: home.Drawer | None = None
        self.board_chip: holo.ActionChip | None = None   # folded Home's "9 on the board" (made at first use)
        self.board_hint = desk_view.BoardHint()
        self.board_hint.hide()
        self._find_actions = False   # an open offer's link in the Find list (the productivity bundle)
        self._hold_word = ""   # "Sent" / "Cancelled" while a Send's hidden hold runs
        self.stage = home.HomeStage()
        self.hero = self.stage.hero
        self.stage.transcript_button.clicked.connect(self.open_transcript)
        self.stage.contextClicked.connect(self._on_context_clicked)
        self._filed: set[str] = set()       # brief reply cards whose Send / Cancel went: back on Approvals
        self.echo = home.EchoPill()
        _retain_size(self.echo)
        self.echo.hide()
        self.captions = home.CaptionView()
        self.captions.setFixedHeight(2 * holo.line_height("caption") + 4)
        self.captions.stateChanged.connect(self._on_caption_state)
        self.briefing_chip = holo.ActionChip(HOME_BRIEFING_CHIP, holo.CHIP_CYAN, ping=True)
        self.briefing_chip.clicked.connect(lambda: self.set_tab(SCREEN_BRIEFING))
        self.approvals_chip = holo.ActionChip(needs_ok_chip(1), holo.CHIP_AMBER)
        self.approvals_chip.clicked.connect(lambda: self.set_tab(SCREEN_APPROVALS))
        # The desk hides Home's stage, and with it the offer's or the error's tile: while one waits, the desk's chips
        # row starts with an amber chip in the tile's own words, and it shows the stage with the tile (the final
        # review's integration 0). Only the desk shows it.
        self.side_chip = holo.ActionChip("", holo.CHIP_AMBER)
        self.side_chip.clicked.connect(self.show_side_tile)
        self.side_chip.hide()
        self._side_folded = False                 # the desk folded for the side tile: it comes back once that goes
        # An open offer is ONE amber tile bottom-right of the orb (round 2, part 3a): its commit hands the
        # offer's own link to the app (homeLink), exactly what a click on its Transcript link does; Not now
        # puts it away on Home only. The answer just given (cyan chip) opens its moment or the Transcript.
        self.offer_tile = offer_view.OfferTile()
        self.offer_tile.commitClicked.connect(self.homeLink)
        self.offer_tile.notNowClicked.connect(self._on_offer_not_now)
        self.stage.set_side_tile(self.offer_tile)
        self.answer_chip = holo.ActionChip("", holo.CHIP_CYAN)
        self.answer_chip.clicked.connect(self._on_answer_chip)
        self.task_chip: holo.ActionChip | None = None    # a task's chip and its Stop (set_task_chip): made as they show
        self.timer_chip: holo.ActionChip | None = None   # Jarvis's timers (set_timer_chip): made as one first runs
        self.task_stop: holo.HoloButton | None = None
        self._task_look = ""
        self._task_word = ""
        # The states (round 2, part 3b, HOLOGRAM_SPEC 16.7): the waiting readout and the offline voice's steel
        # badge in the chip row (when no chip shows), an error as ONE tile at the focal point (where an offer's
        # tile sits; an open offer goes first), and quiet hours read again every half minute.
        self.waiting_readout = states_view.QuietReadout()
        self.voice_badge = states_view.StateBadge()
        self.error_tile = states_view.ErrorTile(self.stage)
        self.error_tile.actionClicked.connect(self._on_error_action)
        self._quiet_timer = QTimer(self)
        self._quiet_timer.setInterval(30_000)
        self._quiet_timer.timeout.connect(self.refresh_quiet)
        # Home's moments (round 2, part 3a): the day plan (Add block goes through each block's own approval
        # card) and the meeting brief (its reply cards are the approval cards themselves, lent while it shows).
        self.plan_stage = plan_view.PlanStage()
        self.plan_stage.addBlock.connect(self._on_plan_add)
        self.plan_stage.undoBlock.connect(self.undoAction)
        self.plan_stage.openLink.connect(self.openLink)
        self.plan_stage.linkClicked.connect(self.homeLink)
        self.plan_stage.closeRequested.connect(self.close_moment)
        self.brief_stage = brief_view.BriefStage()
        self.brief_stage.linkClicked.connect(self.homeLink)
        self.brief_stage.closeRequested.connect(self.close_moment)
        self.approvals.changed.connect(self._schedule_moment_sync)
        self.approvals.changed.connect(self._check_mail_errors)
        for chip in self._home_chips():
            chip.hide()
        self.settings_page = settings_view.SettingsStage()
        self.settings_page.openConfig.connect(self.openConfig)
        self.settings_page.openDataFolder.connect(self.openDataFolder)
        self.command_bar.statusChanged.connect(self._on_bar_status)
        self.command_bar.typingChanged.connect(self._on_typing)
        self.conversation.set_sub_filter(home.quiet_sub)   # the Transcript is on Home: no readouts there

    def _build_home(self) -> QWidget:
        """Home: the stage, the YOU echo, the caption band and one quiet chip - or a moment in their place (the
        plan, the brief) - then the command bar. The new look: the desk in its place while the board holds frames
        (made at its first use: ``_home_switch`` shows one of the two)."""
        page = QWidget()
        self._home_stage_page = page
        column = QVBoxLayout(page)
        column.setContentsMargins(holo.GUTTER_SIDE, 0, holo.GUTTER_SIDE, 12)
        column.setSpacing(6)
        self._home_column = column
        self._home_rest = QWidget()
        rest = QVBoxLayout(self._home_rest)
        rest.setContentsMargins(0, 0, 0, 0)
        rest.setSpacing(6)
        rest.addWidget(self.stage, 1)
        rest.addWidget(self.echo, 0, Qt.AlignmentFlag.AlignHCenter)
        rest.addWidget(self.home_rec, 0, Qt.AlignmentFlag.AlignHCenter)
        rest.addWidget(self.captions)
        rest.addWidget(self.board_hint)          # the new look: empty Home's one line (hidden: no room taken)
        self._chip_row = QWidget()
        chips = QHBoxLayout(self._chip_row)
        chips.setContentsMargins(0, 0, 0, 0)
        chips.addStretch(1)
        chips.addWidget(self.side_chip)
        for chip in self._home_chips():
            chips.addWidget(chip)
        chips.addWidget(self.waiting_readout)
        chips.addWidget(self.voice_badge)
        chips.addStretch(1)
        self._chip_row.setFixedHeight(holo.ActionChip.HEIGHT + 2 * holo.ActionChip.MARGIN)
        rest.addWidget(self._chip_row)
        self._rest_layout = rest
        self._home_pages = _PageSwitch()
        for widget in (self._home_rest, self.plan_stage, self.brief_stage):
            self._home_pages.addWidget(widget)
        column.addWidget(self._home_pages, 1)
        column.addWidget(self._command_holder)
        self._home_switch = _PageSwitch()
        self._home_switch.addWidget(page)
        return self._home_switch

    def _build_layout(self) -> None:
        self._build_center()
        self.briefing_screen = self._build_briefing()
        # Approvals: the NEEDS YOUR OK cards (the focal column) and the queue, inside the stage brackets.
        self.approvals_screen = QWidget()
        row = QHBoxLayout(self.approvals_screen)
        row.setContentsMargins(holo.GUTTER_SIDE, 0, holo.GUTTER_SIDE, 12)
        row.addWidget(self.approvals_stage, 1)
        # Live (round 2, HOLOGRAM_SPEC 16.3): the stage - the strip, the timeline with ACTIVITY under it
        # (spec 11.7: its rows stay on Live) and the focal picture.
        self.live_screen = QWidget()
        row = QHBoxLayout(self.live_screen)
        row.setContentsMargins(holo.GUTTER_SIDE, 0, holo.GUTTER_SIDE, 12)
        row.addWidget(self.live_stage, 1)
        self.live_stage.set_activity(self.activity_panel)
        # Memory and Follow-ups (round 2, part 2b, HOLOGRAM_SPEC 16.6): each its own stage.
        self.memory_screen = QWidget()
        self._memory_slot = QVBoxLayout(self.memory_screen)
        self._memory_slot.setContentsMargins(0, 0, 0, 0)
        self._memory_slot.addWidget(self.memory_view, 1)
        self.followups_screen = QWidget()
        self._followups_slot = QVBoxLayout(self.followups_screen)
        self._followups_slot.setContentsMargins(0, 0, 0, 0)
        self.followups_stage = followups_view.FollowupsStage()
        self._followups_slot.addWidget(self.followups_stage, 1)
        self.meetings_stage = meetings_view.MeetingsStage()      # [meetings] (meetings_ui fills it)
        # Part 2: a meeting's summary lends its draft and Add block cards from NEEDS YOUR OK, like the brief.
        self.meetings_stage.pageChanged.connect(self._schedule_moment_sync)
        self.meetings_stage.summaryLinkClicked.connect(self.homeLink)
        self.agents_stage = standing_view.AgentsStage()          # [standing] (standing_ui fills it)
        self.docs_stage = docs_view.DocsStage()                  # [docs] (docs_ui fills it)
        self.home_screen = self._build_home()
        self._screens = _PageSwitch()
        for screen in (self.home_screen, self.briefing_screen, self.live_screen, self.memory_screen,
                       self.approvals_screen, self.followups_screen, self.settings_page, self.meetings_stage,
                       self.agents_stage, self.docs_stage):
            self._screens.addWidget(screen)                   # in SCREENS order
        self._main = QWidget()
        column = QVBoxLayout(self._main)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.header)
        column.addWidget(self._screens, 1)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.dock)
        layout.addWidget(self._main, 1)
        self.transcript_drawer = home.Drawer(TRANSCRIPT_TITLE, self._main)
        self.transcript_drawer.body_layout.addWidget(self.conversation, 1)
        self.transcript_drawer.closed.connect(self._sync_echo)
        # Clear conversation: only while there is one (the app clears it here and on this PC).
        self.transcript_clear_button = holo.HoloButton(CLEAR_CONVERSATION_TEXT, holo.GHOST, size=holo.SIZE_SM)
        self.transcript_clear_button.setToolTip(CLEAR_CONVERSATION_TIP)
        self.transcript_clear_button.clicked.connect(lambda: self.clearConversation.emit())
        self.transcript_drawer.add_head_button(self.transcript_clear_button)
        self.conversation.changed.connect(self._sync_transcript_clear)
        self.conversation.changed.connect(self._sync_desk_turns)      # the desk's turns: the same entries
        self._sync_transcript_clear()
        self.day_drawer = home.Drawer(DAY_VIEW_TITLE, self._main)
        self._place_agenda(self.day_drawer.body_layout, hud.AGENDA_DAY)
        self._apply_tier(READING_SIZE.width())
        # Alive (the motion prototype): the screen change over the screens' area, the start-up's scan line and
        # the Find list over everything. All of them ignore the mouse except the open Find list.
        self.transition = alive.ScreenTransition(self._screens)
        self.scan_sweep = alive.ScanSweep(self)
        self.card_flight = alive.CardFlight(self)    # a card leaving Home's plan or brief flies to Approvals
        self.startup = alive.StartupPresence(self._play_startup)
        self.find_overlay = find_view.FindOverlay(self)
        self.find_overlay.picked.connect(self._on_find_pick)

    # ---- screens and the Dock (HOLOGRAM_SPEC 11.1) ----------------------------------------------------

    def _on_dock_slot(self, key: str) -> None:
        if key == dock_mod.DESKTOP:             # the switch to the HUD: no screen of its own, nothing else changes
            if self._desktop_on:
                self.desktopRequested.emit()
            return
        screen = _SLOT_SCREENS.get(key, SCREEN_HOME)
        if screen == SCREEN_HOME and self._screen == SCREEN_HOME:
            self.close_moment()                 # Home on Home: back to the orb
        self.set_tab(screen)

    def _show_screen(self, index: int) -> None:
        if index == self._screen:
            return
        self.transcript_drawer.close_drawer()
        self.day_drawer.close_drawer()
        if self.board_drawer is not None:
            self.board_drawer.close_drawer()
        self.find_overlay.close_list()
        if index != SCREEN_HOME:
            self.stage.context.dismiss()        # the context tiles go when the owner leaves Home
        self._screen = index
        self._sync_brief_cards()                # a brief's lent reply cards go back before another screen shows
        self._sync_summary_cards()              # ... and a meeting summary's draft and block cards
        page = self._screens.widget(index)
        self._screens.setCurrentWidget(page)
        self._sync_canvas_chrome()              # the canvas: the header (with Back) on every screen but Home
        if not (self._canvas and index == SCREEN_HOME):
            self.transition.play(page)          # the wipe and the panels assembling (never blocks a click)
        else:
            self._retrace_home()                # the canvas's Home: its frames' outlines draw once more (part C)
        if index == SCREEN_MEMORY:
            self._set_memory_unread(False)
        elif index == SCREEN_APPROVALS:
            self.approvals_stage.open_first()   # the screen opens on the first undecided card
        self._sync_header_hold()
        self.sections_popover.hide()
        self.tabChanged.emit(index)

    def _retrace_home(self) -> bool:
        """Back on the canvas's Home from another screen: the board's frames re-trace their outlines (a short staggered
        effect in the page, ~450 ms; nothing when motion is off, nothing before the page is up). Never blocks a click."""
        view = self._board_view
        retrace = getattr(view, "retrace", None) if view is not None and shiboken6.isValid(view) else None
        if not callable(retrace):
            return False
        try:
            return bool(retrace())
        except Exception as exc:  # noqa: BLE001 - an effect only
            logger.debug("Home: the retrace did not play (%s)", type(exc).__name__)
            return False

    def replay_screen(self) -> bool:
        """The screen shown assembles again as at a screen change (alive.ScreenTransition): the window is back from
        the desktop HUD (desktop_ui, once it shows - the transition refuses a hidden stage). False when nothing
        plays (motion off, hidden)."""
        return self.transition.play(self._screens.currentWidget())

    # ---- the Find list (Ctrl+K; the motion prototype) ---------------------------------------------------

    def open_find(self) -> None:
        """Ctrl+K or the header's pill: the Find list over the screen; Esc closes it and focus goes back."""
        self.sections_popover.hide()
        self.find_overlay.open_list(self.find_items)

    def set_find_actions(self, available: bool) -> None:
        """An open offer's link may show in the Find list (only while the productivity bundle is on)."""
        self._find_actions = bool(available)

    def find_items(self, query: str = "") -> list[find_view.FindItem]:
        """What the Find list offers for ``query``: every screen the Dock shows (its shortcut, what waits on it
        in words), "Desktop" while [desktop] is on (the Dock's switch to the HUD), the links that exist right now
        (an open offer's Plan my day / Prepare brief, with the bundle) and, for text that matches nothing,
        "Ask Jarvis: <text>" while the command bar is on and idle."""
        items = []
        for key in self.dock.visible_slots():
            if key == dock_mod.DESKTOP:
                continue                        # not a screen: its action follows the screens
            words = self.dock.signal_words(key)
            label = f"{dock_mod.LABELS[key]} - {words}" if words else dock_mod.LABELS[key]
            items.append(find_view.FindItem(find_view.KIND_SCREEN, key, label, dock_mod.SHORTCUTS[key].upper(),
                                            _FIND_ICONS.get(key, "")))
        if self._desktop_on:
            items.append(find_view.FindItem(find_view.KIND_ACTION, FIND_DESKTOP_KEY, dock_mod.LABELS[dock_mod.DESKTOP],
                                            dock_mod.SHORTCUTS[dock_mod.DESKTOP].upper(),
                                            _FIND_ICONS.get(dock_mod.DESKTOP, "")))
        if self._find_actions:
            for offer in self._offer_infos:
                if any(item.key == offer.link_id for item in items):
                    continue
                if offer.kind == "prep":
                    label = f"Prepare a brief for {offer.title}" if offer.title else "Prepare a brief"
                    items.append(find_view.FindItem(find_view.KIND_ACTION, offer.link_id, label, FIND_ACTION_HINT,
                                                    "prep"))
                elif offer.kind == "record":   # the start card opens; only its Start records
                    items.append(find_view.FindItem(find_view.KIND_ACTION, offer.link_id, offer.title,
                                                    FIND_ACTION_HINT, "record"))
                else:
                    items.append(find_view.FindItem(find_view.KIND_ACTION, offer.link_id, PLAN_OFFER_LINK,
                                                    FIND_ACTION_HINT, "plan"))
        if self._meetings_on and not self._recording:
            items.append(find_view.FindItem(find_view.KIND_ACTION, FIND_RECORD_KEY, FIND_RECORD_LABEL,
                                            FIND_ACTION_HINT, "record"))
        text = " ".join(query.split())
        found = find_view.filter_items(items, text)
        if found or not text:
            return found
        if self.ask_available() and not self.command_bar.is_running():
            return [find_view.FindItem(find_view.KIND_ASK, text, f"{find_view.ASK_PREFIX}{text}", FIND_ASK_HINT,
                                       "ask")]
        return [find_view.FindItem(find_view.KIND_NONE, "", find_view.NOTHING_TEXT)]

    def _on_find_pick(self, item: find_view.FindItem) -> None:
        """A pick does exactly what its counterpart does, nothing more: a screen = its Dock button; an offer's
        action = its link (``homeLink``: the tile's commit, the Transcript link); "Ask Jarvis: <text>" = the
        text in the command bar and Enter there. Nothing is approved, sent or changed here."""
        if item.kind == find_view.KIND_SCREEN:
            self.dock.activate(item.key)
        elif item.kind == find_view.KIND_ACTION:
            if item.key == FIND_DESKTOP_KEY:
                if self._desktop_on:
                    self.dock.activate(dock_mod.DESKTOP)   # exactly the Dock's Desktop
                return
            if item.key == FIND_RECORD_KEY:
                if self._meetings_on and not self._recording:
                    self.recordMeeting.emit()       # the start card opens; only its Start records
                return
            if self._find_actions and any(offer.link_id == item.key for offer in self._offer_infos):
                self.homeLink.emit(item.key)
        elif item.kind == find_view.KIND_ASK:
            if not self.ask_available() or self.command_bar.is_running():
                return
            self.set_tab(SCREEN_HOME)
            self.command_bar.set_text(item.key)
            self.command_bar.focus_input()
            self.command_bar.submit()
            return
        focus = QApplication.focusWidget()
        if focus is None or not focus.isVisible() or focus.window() is not self.window():
            self.header.find_button.setFocus(Qt.FocusReason.OtherFocusReason)

    # ---- the start-up (the motion prototype) -----------------------------------------------------------

    def arm_startup(self) -> None:
        """The app started: the first showing of this screen plays the start-up (and so does one after more
        than 30 minutes hidden or minimised)."""
        self.startup.arm()
        self.sync_presence()

    def sync_presence(self) -> None:
        """Shown, hidden or minimised (the window tells it too): alive.StartupPresence decides. Time on the desktop
        HUD counts as present (``set_hud_present``)."""
        if not shiboken6.isValid(self):
            return
        window = self.window()
        shown = self.isVisible() and not (window is not None and window.isMinimized())
        self.startup.note_shown(shown or self._hud_present)

    def set_hud_present(self, present: bool) -> None:
        """Jarvis is on the desktop HUD (the window hidden by Jarvis, never closed): that time counts as present, so
        coming back after a long HUD session never replays the start-up (SPEC 8.2)."""
        self._hud_present = bool(present)
        self.sync_presence()

    def _play_startup(self) -> None:
        """The hero orb's rings assemble from the centre out, J.A.R.V.I.S. types in and one scan line sweeps
        the window (lively, about 1.8 s; calm: the rings only, slower; off: nothing). Nothing waits for it."""
        level = holo.motion_level()
        if level == holo.MOTION_OFF or self._canvas:      # (the canvas: its orb assembles in the page, by itself)
            return
        self.hero.play_intro(calm=level == holo.MOTION_CALM)
        if level == holo.MOTION_LIVELY:
            self.header.type_wordmark()
            self.scan_sweep.play()

    def set_hold(self, word: str = "") -> None:
        """A Send's or Cancel's hidden hold runs ("Sent" / "Cancelled"; "" none): never a number."""
        self._hold_word = word or ""
        self._sync_header_hold()

    def _sync_header_hold(self) -> None:
        """During a Send's hidden hold the header shows "Sent" with its Undo on every screen but Approvals
        (there the card itself has it): leaving the card never leaves the Undo out of sight."""
        if not self._hold_word or self._screen == SCREEN_APPROVALS:
            self.header.set_hold()
        else:
            self.header.set_hold(self._hold_word)

    def _place_agenda(self, slot: QVBoxLayout, mode: str) -> None:
        """The agenda panel: in the Day view's drawer (TODAY / DEADLINES)."""
        if slot is not self._agenda_slot:
            if self._agenda_slot is not None:
                self._agenda_slot.removeWidget(self.agenda_panel)
            slot.addWidget(self.agenda_panel, 1)
            self._agenda_slot = slot
            self.agenda_panel.setVisible(True)
        self.agenda_panel.set_mode(mode)

    def screen_widget(self, index: int) -> QWidget | None:
        return self._screens.widget(index)

    def focus_command_bar(self) -> None:
        """Ctrl+Space: Home with the command bar focused (while Ask is on)."""
        if not self.ask_available():
            return
        self.set_tab(SCREEN_HOME)
        self.command_bar.focus_input()

    def open_transcript(self, entry_id: int = 0) -> None:
        """The Transcript drawer on Home (the owner's click): the whole conversation, from ``entry_id``
        when it is given (an offer's or an answer's chip) and still there, else at the newest entry."""
        self.set_tab(SCREEN_HOME)
        self.stage.set_unread(False)
        self.transcript_drawer.open_drawer(self.command_bar.input if self._canvas else self.stage.transcript_button)
        if entry_id and self.conversation.entry(entry_id) is not None:
            self.conversation.follow_from(entry_id)
        self.conversation.scroll_to_newest()
        if self._answer[0]:
            self._answer = ("", 0, "")          # seen: the answer's chip goes
            self._sync_chip()

    def _sync_transcript_clear(self) -> None:
        """The Transcript's Clear conversation shows only while there is a conversation to clear."""
        if shiboken6.isValid(self.transcript_clear_button):
            self.transcript_clear_button.setVisible(bool(self.conversation.entry_widgets()))

    def open_day_view(self) -> None:
        """The Day view (the header clock): TODAY / DEADLINES in a drawer over the current screen."""
        self._place_agenda(self.day_drawer.body_layout, hud.AGENDA_DAY)
        self.transcript_drawer.close_drawer()
        self.day_drawer.open_drawer(self.command_bar.input if self._canvas_home() else self.header.clock)

    # ---- Home: the look, captions, chips (HOLOGRAM_SPEC 12.6, 14, 16.0) -------------------------------

    def look(self) -> tuple[str, bool, bool]:
        """(base, muted, offline) of the hero orb, from the app's states (priority speaking > thinking >
        listening > needs you > waiting > idle)."""
        base = _ORB_BASE.get(self._activity, orb_mod.IDLE)
        if base not in (orb_mod.SPEAKING, orb_mod.THINKING):
            # Typing leans the hologram's ring as if it listened; on the canvas typing is not listening (canvas part 3:
            # the state word said LISTENING and the meter's words ran beside a badge that said it was not listening).
            if self._talking or (self._typing and not self._canvas):
                base = orb_mod.LISTENING
            elif self._task_look:
                base = self._task_look   # a task works, or a card of it waits (set_task_look)
            elif self._pending > 0 or self._offers > 0 or self._errors:
                base = orb_mod.NEEDS     # an error waits on the owner's action too (spec 12.6)
            elif self._waiting or base == orb_mod.WAITING:
                base = orb_mod.WAITING
            else:
                base = orb_mod.IDLE
        return base, self._muted_look, self._offline_voice

    def voice_listening(self) -> bool:
        """LISTENING is the owner's voice (the talk key or "Hey Jarvis"), not typing: the ring comes level and locks
        (typing only leans it)."""
        return self._talking and self.look()[0] == orb_mod.LISTENING

    def _sync_look(self) -> None:
        base, muted, offline = self.look()
        voice = self._talking and base == orb_mod.LISTENING
        desk_ring = self._desk.head.orb if self._desk is not None else None
        for ring in (self.hero, self.dock.mini_orb(), self.briefing_orb, self.plan_stage.orb, desk_ring):
            if ring is not None:
                ring.set_voice_listening(voice)      # before the look: the ring turns once, to the right pose
        self.hero.set_look(base, muted=muted, offline=offline)
        if desk_ring is not None:
            desk_ring.set_look(base, muted=muted, offline=offline)     # the desk's ring is Home's ring there
        self.dock.set_orb_look(base, muted=muted, offline=offline)
        # Briefing's compact orb: as the hero, but never amber (nothing there waits on a decision).
        self.briefing_orb.set_look(orb_mod.IDLE if base == orb_mod.NEEDS else base, muted=muted, offline=offline)
        self.plan_stage.orb.set_look(base, muted=muted, offline=offline)
        word = orb_mod.state_word(base, muted, offline)
        if word == orb_mod.READOUTS[orb_mod.WAITING]:
            word = states_view.waiting_word(self._waiting_run)
        if self._paused and base == orb_mod.IDLE and not muted:
            word = PAUSED_WORD
        word = self.task_word(base, muted) or word
        # Quiet hours (spec 16.7): the idle orb at 70 % and QUIET HOURS UNTIL 8:00 AM.
        quiet = bool(self._quiet_until) and word == orb_mod.READOUTS[orb_mod.IDLE]
        if quiet:
            word = states_view.quiet_word(self._quiet_until)
        self.hero.set_dim(states_view.QUIET_DIM if quiet else 1.0)
        if word == orb_mod.READOUTS[orb_mod.NEEDS]:
            tone = home.TONE_AMBER
        elif muted or quiet or word in (PAUSED_WORD, orb_mod.READOUTS[orb_mod.OFFLINE]):
            tone = home.TONE_STEEL
        else:
            tone = home.TONE_HOLO
        self.header.set_state_word(word, tone)
        if desk_ring is not None and self._desk is not None:
            desk_ring.set_dim(states_view.QUIET_DIM if quiet else 1.0)
            self._desk.head.set_state_word(word, amber=tone == home.TONE_AMBER)   # the compact head's word
        self.glanceChanged.emit()

    def state_word(self) -> str:
        return self.header.state_word()

    def set_muted_look(self, muted: bool) -> None:
        """Jarvis's own voice is muted: the orb's modifier and the header's MUTED."""
        self._muted_look = bool(muted)
        self.header.set_muted(self._muted_look)
        self._sync_look()

    def set_offline_voice(self, offline: bool, retry: str = "") -> None:
        """The Windows voice speaks (the online one is out of reach; HOLOGRAM_SPEC 16.7): the orb's modifier,
        OFFLINE VOICE in the header (instead of its service note), Home's resting line "My usual voice is out
        of reach, sir. I'll keep trying." and the steel WINDOWS VOICE badge (with " . RETRY 10:14" when the
        app knows when the usual voice is tried again: ``retry``)."""
        offline = bool(offline)
        retry = retry if offline else ""
        if (offline, retry) == (self._offline_voice, self._offline_retry):
            return
        self._offline_voice, self._offline_retry = offline, retry
        self.voice_badge.set_text(states_view.offline_badge(retry))
        self._sync_service_notes()
        self._sync_resting()
        self._sync_look()
        self._sync_chip()

    def offline_voice(self) -> bool:
        return self._offline_voice

    def set_on_call(self, on: bool) -> None:
        """Quiet during calls: Home's resting line "You're on a call, sir: I'll keep to captions." while another app
        uses the microphone (shown, never said)."""
        if bool(on) == self._on_call:
            return
        self._on_call = bool(on)
        self._sync_resting()

    def on_call(self) -> bool:
        return self._on_call

    def set_briefing_paused(self, paused: bool) -> None:
        if bool(paused) != self._paused:
            self._paused = bool(paused)
            self._sync_look()

    def set_waiting(self, waiting: bool, run: str = "", readout: str = "") -> None:
        """A run's briefing is waited for (HOLOGRAM_SPEC 16.7): the orb's waiting state, WAITING FOR THE AM
        BRIEFING (``run``: "AM" / "PM"), Home's resting line "Checking for your AM briefing, sir." and, while
        Jarvis checks, when (``readout``: "EVERY MINUTE . UNTIL 10:27 AM") in the chip row."""
        waiting = bool(waiting)
        run, readout = (run or "", readout or "") if waiting else ("", "")
        if (waiting, run, readout) == (self._waiting, self._waiting_run, self._waiting_readout):
            return
        self._waiting, self._waiting_run, self._waiting_readout = waiting, run, readout
        self.waiting_readout.set_text(readout)
        self._sync_resting()
        self._sync_look()
        self._sync_chip()

    def waiting(self) -> tuple[bool, str, str]:
        """(waiting, the run, the readout)."""
        return self._waiting, self._waiting_run, self._waiting_readout

    # ---- quiet hours, the address and the resting line (HOLOGRAM_SPEC 14.10, 16.7) ------------------

    def set_quiet_probe(self, probe: Callable[[], str] | None) -> None:
        """Quiet hours (the bundle's [productivity] quiet_from / quiet_until): ``probe()`` says until when
        ("8:00 AM") while they hold, else "" (None: no quiet hours). Read now and every half minute while the
        screen shows; offers already stay text only then (the bundle's own rule)."""
        self._quiet_probe = probe
        self.refresh_quiet()
        self._sync_quiet_timer()

    def refresh_quiet(self) -> None:
        until = ""
        if self._quiet_probe is not None:
            try:
                until = str(self._quiet_probe() or "")
            except Exception:  # noqa: BLE001 - unknown: no quiet hours shown
                until = ""
        if until != self._quiet_until:
            self._quiet_until = until
            self._sync_look()

    def quiet_until(self) -> str:
        return self._quiet_until

    def _sync_quiet_timer(self) -> None:
        if self._quiet_probe is not None and self.isVisible():
            self._quiet_timer.start()
        else:
            self._quiet_timer.stop()

    def set_address(self, address: str) -> None:
        """How Jarvis addresses the owner in the states' lines ([assistant] address: "sir")."""
        self._address = address if isinstance(address, str) else "sir"
        self._sync_resting()

    def _sync_resting(self) -> None:
        """Home's resting line: "You're on a call, sir: I'll keep to captions." on a call (quiet during calls),
        "Checking for your AM briefing, sir." while Jarvis waits for one, "My usual
        voice is out of reach, sir. I'll keep trying." on the Windows voice, else the greeting (an open offer's
        question shows over any of them)."""
        if self._on_call:
            text = states_view.call_line(self._address)
        elif self._waiting:
            text = states_view.waiting_line(self._waiting_run, self._address)
        elif self._offline_voice:
            text = states_view.offline_line(self._address)
        else:
            text = self._greeting
        self.captions.set_resting(text)

    # ---- errors as tiles (HOLOGRAM_SPEC 11.7, 16.7) ----------------------------------------------

    def _set_error(self, key: str, info: states_view.ErrorInfo | None) -> None:
        if info is None:
            if self._errors.pop(key, None) is None:
                return
        elif self._errors.get(key) == info:
            return
        else:
            self._errors[key] = info
        self._sync_side()
        self._sync_service_notes()
        self._sync_look()
        self._sync_chip()                        # the desk's side chip says it (or goes)
        self._sync_side_fold()

    def errors(self) -> list[states_view.ErrorInfo]:
        """The errors waiting on Home, the one shown first."""
        return [self._errors[key] for key in sorted(self._errors, key=_error_rank)]

    def set_ask_signed_out(self, signed_out: bool, help_text: str = "") -> None:
        """Claude Code isn't signed in (Ask's SIGN IN): Home's error tile; How to fix shows ``help_text`` (the
        sign-in help Ask already gives) in the tile. Nothing is run from it."""
        info = (states_view.ErrorInfo(ERROR_SIGN_IN, "Sign-in needed", SIGN_IN_SENTENCE,
                                      states_view.HOW_TO_FIX_TEXT, help_text or SIGN_IN_HELP)
                if signed_out else None)
        self._set_error(ERROR_SIGN_IN, info)

    def set_mail_refused(self, action_id: str, what: str = "reply") -> None:
        """Gmail refused a Reply / Email (nothing was sent; its card says why): Home's error tile "Gmail refused
        the reply." with Retry, which only opens that same card on Approvals - its own Retry sends it again
        (Sent with Undo, as every Send); nothing is ever sent from the tile. It goes once the card is no longer
        failed."""
        card = self.approvals.card(action_id)
        if card is None or card.status() != hud.CARD_FAILED:
            return
        key = f"{ERROR_MAIL}{action_id}"
        self._mail_errors[key] = action_id
        self._set_error(key, states_view.ErrorInfo(key, "Not sent", MAIL_REFUSED_SENTENCE.format(what=what or "reply"),
                                                   states_view.RETRY_TEXT))

    def _check_mail_errors(self) -> None:
        """A refused card retried, denied or gone: its tile goes."""
        for key, action_id in list(self._mail_errors.items()):
            card = self.approvals.card(action_id)
            if card is None or card.status() != hud.CARD_FAILED:
                del self._mail_errors[key]
                self._set_error(key, None)

    def _on_error_action(self, key: str) -> None:
        """An error tile's ONE action: Retry loads the briefing again exactly as the Briefing screen's Retry
        does; a refused mail's Retry opens its card on Approvals (the owner's click there decides); How to fix
        shows its help in the tile (ErrorTile)."""
        if key == ERROR_BRIEFING:
            self.playPause.emit()
        elif key.startswith(ERROR_MAIL):
            action_id = self._mail_errors.pop(key, "")
            self._set_error(key, None)                       # seen: the card itself carries it now
            self.set_tab(SCREEN_APPROVALS)
            card = self.approvals.card(action_id) if action_id else None
            if card is not None:
                self.approvals_stage.select(action_id)
                card.flash()

    def _sync_side(self) -> None:
        """Home's ONE tile beside the orb: an open offer's, else the first error's."""
        offer = self.offer_tile.info() is not None
        errors = self.errors()
        shown = errors[0] if errors and not offer else None
        tile = self.error_tile if shown is not None else self.offer_tile
        page = self._canvas_page if self._canvas else None
        if page is not None:                      # the canvas: the one tile at its left
            if page.side_tile() is not tile:
                if self.stage.side_tile() is tile:
                    self.stage.set_side_tile(None)
                page.set_side_tile(tile)
            self.error_tile.set_error(shown)
            page.place_side_tile()
            return
        if self.stage.side_tile() is not tile:
            self.stage.set_side_tile(tile)
        self.error_tile.set_error(shown)
        self.stage.place_side_tile()

    def set_service_note(self, name: str, status: str, tooltip: str = "") -> None:
        """A service chip's state for the header's notes (home.HoloHeader.set_service), except where a state
        says it now: the Windows voice (OFFLINE VOICE), a briefing that could not load and Claude Code's
        sign-in (their error tiles)."""
        self._service_states[name] = (status, tooltip)
        self._sync_service_notes(name)

    def _sync_service_notes(self, only: str = "") -> None:
        for name, (status, tooltip) in self._service_states.items():
            if only and name != only:
                continue
            replaced = ((name == "voice" and status == hud.STATUS_WARN and self._offline_voice)
                        or (name == "notion" and self._error_tile_says(ERROR_BRIEFING))
                        or (name == ASK_CHIP and self._error_tile_says(ERROR_SIGN_IN)))
            self.header.set_service(name, hud.STATUS_OFF if replaced else status, tooltip)

    def _error_tile_says(self, key: str) -> bool:
        """Home's error tile shows this error now (so the header's note need not say it): it is the first error, no
        offer's tile is in its place, and the desk does not hide the stage (the final review's integration 0)."""
        errors = self.errors()
        return (bool(errors) and errors[0].key == key and self.offer_tile.info() is None
                and (self._canvas or not self._desk_shown))

    def set_offers(self, offers: Sequence[offer_view.OfferInfo]) -> None:
        """The open offers, oldest first (the productivity bundle). Those not put away with Not now count as
        needs you; the newest of them is Home's ONE amber tile (bottom-right of the orb) and its spoken
        question the caption's resting line until it is answered or expires (spec 14.5, 16.4, 16.5). The
        tile never acts by itself: its commit hands the offer's link to the app (``homeLink``)."""
        self._offer_infos = tuple(offers)
        self._not_now &= {offer.offer_id for offer in self._offer_infos}
        waiting = offer_view.newest_waiting(self._offer_infos, self._not_now)
        newest = waiting[-1] if waiting else None
        self.offer_tile.set_offer(newest)
        self._sync_side()
        self.captions.set_question(newest.question if newest is not None else "")
        if len(waiting) != self._offers:
            self._offers = len(waiting)
            self._sync_look()
        self._sync_service_notes()               # an offer's tile in the error tile's place
        self._sync_chip()
        self._sync_side_fold()

    def _on_offer_not_now(self, offer_id: int) -> None:
        """Not now: the offer leaves Home (its tile, the question, the needs you); the Transcript keeps its
        link until it expires. Nothing is read, run or saved."""
        had_focus = _holds_focus(self.offer_tile)
        self._not_now.add(int(offer_id))
        self.set_offers(self._offer_infos)
        if had_focus:
            self.stage.transcript_button.setFocus(Qt.FocusReason.OtherFocusReason)
        self.offerNotNow.emit(int(offer_id))

    def set_answer_chip(self, text: str, entry: int, moment: str = "") -> None:
        """The answer just given (a plan, a brief): Home's cyan chip opens its ``moment`` again (the plan,
        the brief), else the Transcript at its entry, until it is opened or the next request is made (none
        while the drawer is open: the answer is in view)."""
        shown = bool(text and entry) and not self.transcript_drawer.is_open()
        self._answer = (text, int(entry), moment) if shown else ("", 0, "")
        self._sync_chip()

    def _on_answer_chip(self) -> None:
        _text, entry, moment = self._answer
        if moment and self.show_moment(moment):
            self._answer = ("", 0, "")
            self._sync_chip()
            return
        self.open_transcript(entry)

    def offer_question(self) -> str:
        info = self.offer_tile.info()
        return info.question if info is not None and not self.offer_tile.isHidden() else ""

    # ---- Home's moments: the plan and the brief (round 2, part 3a) ----------------------------

    def show_plan(self, info: plan_view.PlanInfo, *, hour24: bool = False) -> None:
        """The day plan as Home's focal point (HOLOGRAM_SPEC 16.4 moment 2), with each block's card state."""
        self.plan_stage.set_plan(info, hour24=hour24)
        self.plan_stage.sync_cards(self.approvals.card)
        self._set_moment(MOMENT_PLAN)

    def show_brief(self, info: brief_view.BriefInfo) -> None:
        """The meeting brief as Home's focal point (HOLOGRAM_SPEC 16.5 moment 2); its reply cards follow."""
        for card in self.brief_stage.held():
            self.brief_stage.release(card)
            self.approvals.take_back(card)
        self._filed.clear()
        self.brief_stage.set_brief(info)
        self._set_moment(MOMENT_BRIEF)

    def show_moment(self, moment: str) -> bool:
        """Home with the plan or the brief shown last (the cyan chip); False when there is none."""
        stage = {MOMENT_PLAN: self.plan_stage, MOMENT_BRIEF: self.brief_stage}.get(moment)
        if stage is None or stage.info() is None:
            return False
        self.set_tab(SCREEN_HOME)
        self._set_moment(moment)
        return True

    def close_moment(self) -> None:
        """Back to the orb (the close button, Esc, Home on Home, the next request); the plan and the brief
        stay in the Transcript, and the chip may open them again."""
        if not self._moment:
            return
        current = self._home_pages.currentWidget()
        had_focus = current is not None and _holds_focus(current)
        self._set_moment("")
        if had_focus:
            if self._canvas:
                self.focus_ask_bar()
            else:
                self.stage.transcript_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def moment(self) -> str:
        return self._moment

    def _set_moment(self, moment: str) -> None:
        if moment:
            self.stage.context.dismiss()        # the plan or the brief takes the orb's place
        self._moment = moment
        page = {MOMENT_PLAN: self.plan_stage, MOMENT_BRIEF: self.brief_stage}.get(moment, self._home_rest)
        self._home_pages.setCurrentWidget(page)
        self._sync_canvas_home()                # the canvas: a moment opens over it (the header, Back), then it is back
        self._sync_brief_cards()
        if self._board_on:
            self._sync_desk(fly=False)          # a moment takes Home's stage: the desk steps aside while it shows

    def _schedule_moment_sync(self) -> None:
        if not self._moment_sync:
            self._moment_sync = True
            QTimer.singleShot(0, self._moment_sync_now)

    def _moment_sync_now(self) -> None:
        self._moment_sync = False
        if not shiboken6.isValid(self):
            return
        if self.plan_stage.info() is not None:
            if self._moment == MOMENT_PLAN and self._screen == SCREEN_HOME:
                # an added block whose card was cleared flies to Approvals instead of vanishing (visual only)
                for tile in self.plan_stage.timeline.tiles():
                    if (tile.isVisible() and tile.mode() == plan_view.MODE_ADDED
                            and self.approvals.card(tile.block.action_id) is None):
                        self.fly_to_approvals(tile)
            self.plan_stage.sync_cards(self.approvals.card)
        self._sync_brief_cards()
        self._sync_summary_cards()

    def _sync_summary_cards(self) -> None:
        """A meeting summary's follow-up drafts and Add block cards are NEEDS YOUR OK's own cards: lent while the
        summary shows on the Meetings screen, back in their place otherwise (so Send, the NEW RECIPIENT tick on the
        card, the own-address refusal, Sent with its hidden hold and Undo, Add and its Undo are the same
        everywhere)."""
        stage = getattr(self, "meetings_stage", None)
        if stage is None or not shiboken6.isValid(stage):
            return
        view = stage.summary
        wanted = self._screen == SCREEN_MEETINGS and bool(stage.showing_summary())
        ids = view.card_ids() if wanted else ()
        for card in view.held():
            if card.action_id not in ids or self.approvals.card(card.action_id) is not card:
                view.release(card)
                self.approvals.take_back(card)
        held = view.held()
        blocks = set(view.block_ids())
        for action_id in ids:
            card = self.approvals.card(action_id)
            if card is not None and card not in held:
                self.approvals.lend(action_id)
                view.hold(card, block=action_id in blocks)

    def _sync_brief_cards(self) -> None:
        """The brief's reply cards are NEEDS YOUR OK's own cards: lent while the brief shows on Home, back in
        their place otherwise (so Send, the tick, Sent and its Undo are the same everywhere)."""
        wanted = self._moment == MOMENT_BRIEF and self._screen == SCREEN_HOME
        ids = tuple(i for i in self.brief_stage.card_ids() if i not in self._filed) if wanted else ()
        for card in self.brief_stage.held():
            if card.action_id not in ids or self.approvals.card(card.action_id) is not card:
                if (wanted and shiboken6.isValid(card) and card.action_id not in self._filed
                        and card.status() in _CONFIRMED_CARDS and self.approvals.card(card.action_id) is None):
                    self.fly_to_approvals(card)     # a confirmed card cleared from the brief (visual only)
                self.brief_stage.release(card)
                self.approvals.take_back(card)
        held = self.brief_stage.held()
        for action_id in ids:
            card = self.approvals.card(action_id)
            if card is not None and card not in held:
                self.approvals.lend(action_id)
                self.brief_stage.hold(card)

    def _on_plan_add(self, action_id: str) -> None:
        """A block's Add block: the click of that block's own approval card (its guards, ADDED and its Undo,
        exactly as on Approvals). A locked card only says so (as a click on its dimmed button)."""
        card = self.approvals.card(action_id)
        if card is None:
            return
        if card.is_locked():
            self.lockedClicked.emit(action_id)
        elif card.approve_button.isEnabled():
            card.approve_button.click()
        self._moment_sync_now()

    def _on_typing(self, typing: bool) -> None:
        self._typing = bool(typing)
        if typing:
            self.stage.context.dismiss()        # the owner types: the context tiles go
        self._sync_look()

    def set_talking(self, talking: bool) -> None:
        """The talk key's microphone is open (talk_ui): the orbs listen - Home's, the Dock's and the header's word -
        on every screen, while it lasts, as when the owner types."""
        if bool(talking) != self._talking:
            self._talking = bool(talking)
            self._sync_look()

    def _on_bar_status(self, text: str, tone: str) -> None:
        """What Jarvis is doing for a request becomes the caption's thinking line (no seconds)."""
        self.captions.set_thinking(text if tone == hud.TONE_WORKING else "")
        self._sync_echo()

    def set_greeting(self, text: str) -> None:
        """Home's resting line (spec 14.10: the greeting, at most 6 words); an open offer's question
        shows instead while it waits, and a state's line while Jarvis waits for a briefing or speaks with
        the Windows voice (_sync_resting)."""
        self._greeting = text or ""
        self._sync_resting()

    def say_caption(self, text: str, *, spoken: bool = True, duration_ms: int = 0,
                    timeline: voice_fx.VoiceTimeline | None = None,
                    position: Callable[[], int] | None = None) -> None:
        """Jarvis's words as Home's caption (what is spoken, never an email or a card body);
        ``duration_ms``: how long the audio says them (a briefing item), which paces the words;
        ``timeline`` + ``position()``: each word as the voice says it (part B of the motion prototype)."""
        self.captions.say(text, spoken=spoken, duration_ms=duration_ms, timeline=timeline, position=position)
        self._carried(text)
        self._sync_echo()

    def _carried(self, text: str) -> None:
        """The caption carries ``text`` (canvas part 3): kept (the last CAPTION_CARRIED, a growing stream as one) so
        the ask line's status line never repeats it on the canvas - also after the caption rests."""
        words = _caption_words(text)
        if not words:
            return
        carried = self._caption_carried
        if carried and words[:len(carried[-1])] == carried[-1]:
            carried[-1] = words                  # the same words, written further
        elif not carried or carried[-1][:len(words)] != words:
            carried.append(words)
            del carried[:-CAPTION_CARRIED]
        if self._canvas:
            self.command_bar.refresh_status()

    def caption_said(self, text: str) -> bool:
        """The caption carried these words (their first CAPTION_MATCH words, or all of a shorter line) - the canvas's
        check of the ask line's status line."""
        return _words_carried(_caption_words(text), self._caption_carried)

    def set_voice(self, timeline: voice_fx.VoiceTimeline | None, position: Callable[[], int] | None) -> None:
        """The utterance being said drives the hero's voice spikes (None: none, or not timed: the synthetic
        curve)."""
        desk_ring = self._desk.head.orb if self._desk is not None else None
        if timeline is None or position is None or not (timeline.has_words or timeline.has_envelope):
            self._voice_level = None
            self.hero.set_voice(None)
            if desk_ring is not None:
                desk_ring.set_voice(None)
            return

        def level() -> float | None:
            try:
                ms = int(position())
            except Exception:  # noqa: BLE001 - unknown: the synthetic curve
                return None
            return voice_fx.level_at(timeline, ms) if ms >= 0 else None

        self._voice_level = level               # the canvas's orb follows the same voice (voice_level)
        self.hero.set_voice(level)
        if desk_ring is not None:
            desk_ring.set_voice(level)          # the desk's ring speaks with the same voice

    # ---- Home's context tiles and cards flying to Approvals (part B of the motion prototype) ----------

    def show_context(self, infos: Sequence[context_view.TileInfo]) -> int:
        """The greeting's context tiles fly out of the orb, when Home shows the orb (else nothing); how many."""
        if (self._screen != SCREEN_HOME or self._moment or not self.isVisible() or not infos
                or not self.stage.isVisible() or self._canvas):
            return 0
        return self.stage.context.show_tiles(infos)

    def dismiss_context(self) -> None:
        self.stage.context.dismiss()

    def _on_agenda_record(self, key: str) -> None:
        """Record on a Day view meeting row: that meeting's start card opens (unticked); it never records."""
        if self._meetings_on and not self._recording and key:
            self.recordAgendaRow.emit(key)

    def _on_context_clicked(self, target: str) -> None:
        """A context tile never acts: it only opens its screen (the Day view, Follow-ups, Approvals)."""
        self.stage.context.dismiss()
        if target == context_view.TARGET_APPROVALS:
            self.set_tab(SCREEN_APPROVALS)
        elif target == context_view.TARGET_FOLLOWUPS and self.followups_available():
            self.set_tab(SCREEN_FOLLOWUPS)
        elif target == context_view.TARGET_DAY:
            self.open_day_view()
        elif target == context_view.TARGET_RECORD and self._meetings_on and not self._recording:
            self.recordNextMeeting.emit()       # that meeting's start card opens; only its Start records

    def approvals_target(self) -> QRectF:
        """The Dock's Approvals item on this view (where a leaving card flies)."""
        button = self.dock.button(dock_mod.APPROVALS)
        return QRectF(QRect(button.mapTo(self, QPoint(0, 0)), button.size()))

    def fly_to_approvals(self, widget: QWidget) -> bool:
        """A snapshot of ``widget`` shrinks and flies to the Dock's Approvals item (visual only)."""
        return self.card_flight.fly(widget, self.approvals_target())

    def file_card(self, action_id: str) -> bool:
        """A Send's or Cancel's hold ended: its reply card on Home's brief flies to Approvals and is shown
        there from now on (the card, its result and timings are untouched); False when it is not on Home."""
        if self._moment != MOMENT_BRIEF or self._screen != SCREEN_HOME:
            return False
        card = next((held for held in self.brief_stage.held() if held.action_id == action_id), None)
        if card is None or not card.isVisible():
            return False
        self.fly_to_approvals(card)
        self._filed.add(action_id)
        self._sync_brief_cards()
        return True

    def end_caption(self) -> None:
        """The voice stopped: the last page holds, then the band rests."""
        self.captions.finish()

    def retime_caption(self, timeline: voice_fx.VoiceTimeline | None) -> None:
        """The voice made more of what it says (its sentences come one by one): the caption's word times again."""
        self.captions.retime(timeline)

    def stream_caption(self, text: str, *, complete: bool = False, spoken: bool = True) -> None:
        """An answer's words as they are written, as Home's caption (home.CaptionView.stream): the voice takes the line
        over without typing it again."""
        self.captions.stream(text, complete=complete, spoken=spoken)
        self._carried(text)
        self._sync_echo()

    def correct_caption(self, text: str, *, alert: bool = False, spoken: bool = True) -> None:
        """The words on the band were wrong: ``text`` replaces them at once (``alert``: in coral)."""
        self.captions.correct(text, alert=alert, spoken=spoken)
        self._carried(text)
        self._sync_echo()

    def clear_stream_caption(self) -> None:
        """An answer's words leave the band at once (never a line of the briefing's or anything else's)."""
        if self.captions.streamed():
            self.captions.clear()
        self._sync_echo()

    def show_request(self, text: str) -> None:
        """The owner's request just made, as the YOU echo under the orb (until the band rests again);
        the last answer's chip goes."""
        self.echo.set_text(text)
        self._answer = ("", 0, "")
        self.stage.context.dismiss()            # the owner asks: the context tiles go
        self.close_moment()                     # a new request: the orb and its captions again
        self._sync_echo()
        self._sync_chip()

    def _on_caption_state(self, state: str) -> None:
        if state == home.RESTING:
            self.echo.set_text("")            # handled: the echo goes with the last caption
        self._sync_echo()
        self._sync_chip()
        self._sync_board_hint()

    def _sync_echo(self) -> None:
        self.echo.setVisible(bool(self.echo.text()))
        self._sync_desk_live()

    def _home_chips(self) -> tuple[holo.ActionChip, ...]:
        return (self.answer_chip, self.briefing_chip, self.approvals_chip)

    def _sync_desk_chips(self) -> None:
        """The desk's chips row: the amber chip first, then the answer just given and Briefing ready, whatever the
        caption does (the turns say what Jarvis says there); the compact column shows only the first."""
        needs_ok = self._pending + self._desktop_waiting
        side = self.side_words()
        due = ((self.side_chip, bool(side), side),
               (self.approvals_chip, needs_ok > 0, needs_ok_chip(needs_ok)),
               (self.answer_chip, bool(self._answer[0]), self._answer[0]),
               (self.briefing_chip, self._new_briefing, self.briefing_chip.text()))
        # The side tile's chip takes a place of its own: with it, the row keeps to two chips (the column's width).
        room = 1 if self.desk_compact() else 2 if side else len(due)
        was_shown = not self.briefing_chip.isHidden()
        for chip, wanted, text in due:
            shown = wanted and room > 0
            room -= 1 if shown else 0
            if shown and chip.text() != text:
                chip.setText(text)
                if chip is self.side_chip:
                    chip.setAccessibleName(f"{text}: show it on Home")
                chip.updateGeometry()
            chip.setVisible(shown)
        self.waiting_readout.setVisible(False)
        self.voice_badge.setVisible(False)
        if not self.briefing_chip.isHidden() and not was_shown:
            self.briefing_chip.start_ping()

    def side_words(self) -> str:
        """The words of Home's side tile while one waits - the open offer's title, else the first error's sentence,
        as the tile shows them (cut to SIDE_CHIP_CAP) -, else ""."""
        info = self.offer_tile.info()
        errors = self.errors()
        words = info.title if info is not None else errors[0].sentence if errors else ""
        words = " ".join(str(words or "").split())
        return words if len(words) <= SIDE_CHIP_CAP else words[:SIDE_CHIP_CAP - 3].rstrip() + "..."

    def show_side_tile(self) -> None:
        """The desk's side chip (and the toast's Prepare brief): Home's stage with the offer's or the error's tile,
        exactly as Ctrl+B folds the desk; the desk comes back once the tile is answered or dismissed and frames are
        still on the board (_sync_side_fold). Nothing on the canvas (its tile is on it) or while no tile waits."""
        if self._canvas or not self.side_words():
            return
        if self._screen != SCREEN_HOME:
            self.set_tab(SCREEN_HOME)
        self.close_moment()
        if not self._desk_shown:
            return
        had_keys = _holds_focus(self.side_chip)
        self._board_folded = True
        self._side_folded = True
        self._sync_desk(fly=False)
        tile = self.stage.side_tile()
        if had_keys and tile is not None:
            first = next((button for button in tile.findChildren(QAbstractButton) if button.isVisible()), None)
            (first or tile).setFocus(Qt.FocusReason.OtherFocusReason)

    def _sync_side_fold(self) -> None:
        """The tile the side chip showed was answered or dismissed: the desk comes back (frames still on the board)."""
        if self._side_folded and not self.side_words():
            self._side_folded = False
            if self._board_folded and not self._canvas:
                self._board_folded = False
                self._sync_desk(fly=False)

    def _sync_chip(self) -> None:
        """At most one quiet chip at rest and none while an offer's amber tile waits (one focal point): the
        answer just given (cyan: Plan ready / Brief ready), Briefing ready (cyan) before N need your OK
        (amber); the Dock carries the last two as well. On the desk: _sync_desk_chips."""
        if not self._desk_shown or self._canvas:
            self.side_chip.setVisible(False)     # only the desk hides the stage's tile
        if self._canvas:
            self._sync_canvas_chips()
            return
        if self._desk_shown:
            self._sync_desk_chips()
            return
        resting = self.captions.state() == home.RESTING
        offer = self._offers > 0
        answer = resting and not offer and bool(self._answer[0])
        briefing = resting and not (offer or answer) and self._new_briefing
        needs_ok = self._pending + self._desktop_waiting          # p2r-5: the HUD's chip says the same total
        approvals = resting and not (offer or answer or briefing) and needs_ok > 0
        # Without a chip: when Jarvis checks for the briefing he waits for, else the Windows voice's badge.
        quiet_row = resting and not (offer or answer or briefing or approvals)
        readout = quiet_row and self._waiting and bool(self._waiting_readout)
        self.waiting_readout.setVisible(readout)
        self.voice_badge.setVisible(quiet_row and not readout and self._offline_voice)
        for chip, shown, text in ((self.answer_chip, answer, self._answer[0]),
                                  (self.approvals_chip, approvals, needs_ok_chip(needs_ok))):
            if shown and chip.text() != text:
                chip.setText(text)
                chip.updateGeometry()
        was_shown = not self.briefing_chip.isHidden()
        self.answer_chip.setVisible(answer)
        self.briefing_chip.setVisible(briefing)
        self.approvals_chip.setVisible(approvals)
        if briefing and not was_shown:
            self.briefing_chip.start_ping()

    def _sync_canvas_chips(self) -> None:
        """The canvas's chip row (over the caption): only the answer just given (Plan ready / Brief ready), the
        waiting readout or the Windows voice's badge - Briefing ready and N need your OK are the page's own Briefing and
        Approvals buttons there. A task's chip with its Stop and a timer's are the row's own (set_task_chip,
        set_timer_chip)."""
        resting = self.captions.state() == home.RESTING
        answer = resting and bool(self._answer[0])
        quiet_row = resting and not answer
        readout = quiet_row and self._waiting and bool(self._waiting_readout)
        self.waiting_readout.setVisible(readout)
        self.voice_badge.setVisible(quiet_row and not readout and self._offline_voice)
        if answer and self.answer_chip.text() != self._answer[0]:
            self.answer_chip.setText(self._answer[0])
            self.answer_chip.updateGeometry()
        self.answer_chip.setVisible(answer)
        self.briefing_chip.setVisible(False)
        self.approvals_chip.setVisible(False)

    def set_task_look(self, base: str, word: str = "") -> None:
        """The orb while a task runs (agent_feed): it thinks; orb.NEEDS while a card of it waits; "" none. ``word``: the
        state word in place of its own (the plan's limit holds the task: at rest, and it says it waits)."""
        if (base, word) != (self._task_look, self._task_word):
            self._task_look, self._task_word = base, word
            self._sync_look()

    def task_word(self, base: str, muted: bool) -> str:
        """The state word a task gives this look, "" for its own (MUTED wins, and what the orb is at for the moment)."""
        return self._task_word if self._task_word and base == self._task_look and not muted else ""

    def set_task_chip(self, text: str, *, can_stop: bool = False) -> None:
        """Home's chip of a task (agent_feed): "Working - 3 of 6", with a Stop beside it while it runs; "" none. Made
        when it first shows: with [agent] off Home is as it was. It keeps its place: a way to stop is always there."""
        if self.task_chip is None:
            if not text:
                return
            self.task_chip = holo.ActionChip(text, holo.CHIP_CYAN)
            self.task_chip.clicked.connect(self.taskChipClicked)
            self.task_stop = holo.HoloButton(TASK_STOP_TEXT, holo.DANGER_GHOST, size=holo.SIZE_SM)
            self.task_stop.setAccessibleName("Stop the task")
            self.task_stop.clicked.connect(self.taskStopClicked)
            row = self._chip_row.layout()
            row.insertWidget(1, self.task_chip)
            row.insertWidget(2, self.task_stop)
        if text and self.task_chip.text() != text:
            self.task_chip.setText(text)
            self.task_chip.updateGeometry()
        self.task_chip.setVisible(bool(text))
        self.task_stop.setVisible(bool(text) and can_stop)

    def set_timer_chip(self, text: str, *, reminder: bool = False) -> None:
        """Home's chip of Jarvis's timers (instant answers): "Timer 4:59", "2 timers - 4:59", or - round 2, when a
        reminder comes first (``reminder``) - "Reminder 5:00 PM"; "" none. Made when one first runs: without a timer
        Home is as it was."""
        if self.timer_chip is None:
            if not text:
                return
            self.timer_chip = holo.ActionChip(text, holo.CHIP_CYAN)
            self._chip_row.layout().insertWidget(1, self.timer_chip)
        if text:
            self.timer_chip.setAccessibleName("Reminder" if reminder else "Timer")
            self.timer_chip.setToolTip('Say or type "what reminders do I have" or "cancel my reminder"' if reminder
                                       else 'Say or type "how long is left" or "cancel the timer"')
        if text and self.timer_chip.text() != text:
            self.timer_chip.setText(text)
            self.timer_chip.updateGeometry()
        self.timer_chip.setVisible(bool(text))

    def timer_chip_text(self) -> str:
        return self.timer_chip.text() if self.timer_chip is not None and not self.timer_chip.isHidden() else ""

    def task_chip_text(self) -> str:
        return self.task_chip.text() if self.task_chip is not None and not self.task_chip.isHidden() else ""

    def home_chip(self) -> str:
        """The chip Home shows ("" when none)."""
        for chip in self._home_chips():
            if not chip.isHidden():
                return chip.text()
        return ""

    # ---- the new look's desk (part 5a, DESIGN-SPEC 2; desk_ui.DeskController feeds it) -----------------------------

    def set_board_available(self, available: bool) -> None:
        """The board can be ([look] board on): the header's Board button, Ctrl+B, empty Home's hint line and the desk
        once the board holds frames. Off: Home is exactly as it was."""
        available = bool(available)
        if available == self._board_on:
            return
        self._board_on = available
        self.header.set_board_visible(available)
        self._board_shortcut.setEnabled(available)
        for cycle in self._cycle_shortcuts:
            cycle.setEnabled(available)
        self._sync_desk(fly=False)

    def board_available(self) -> bool:
        return self._board_on

    def set_board_hint(self, shown: bool) -> None:
        """Empty Home's hint line may show (the owner has seen the board fewer than three times)."""
        self._board_hint = bool(shown)
        self._sync_board_hint()

    def board_hint_shown(self) -> bool:
        return not self.board_hint.isHidden()

    def set_board_count(self, count: int) -> None:
        """The frames on the board: the header's badge, the desk (it forms with the first one, unless folded), folded
        Home's "9 on the board", the HUD's chip (glanceChanged)."""
        count = max(0, int(count))
        changed = count != self._board_count
        self._board_count = count
        self.header.set_board_count(count)
        if count == 0:
            self._board_folded = False          # nothing on the board: nothing folded away either
        self._sync_desk()
        if changed:
            self.glanceChanged.emit()

    def board_count(self) -> int:
        """The frames on the board (0 while the board can't be): the HUD's "9 on the board"."""
        return self._board_count if self._board_on else 0

    def set_board_held(self, held: bool) -> None:
        """A Clear's Bring back is offered (part 5c): the desk stays - the bar, the "Board cleared · N FRAMES · Bring
        back" row, the ring at the column head - even with nothing left on the board; released with nothing on it,
        the desk leaves through set_board_count's path and Home's stage returns."""
        held = bool(held)
        if held != self._board_held:
            self._board_held = held
            self._sync_desk()

    def board_held(self) -> bool:
        return self._board_held

    def set_frame_lit(self, lit: bool) -> None:
        """A frame on the board is lit (Jarvis speaks of it; part 5c): the core glow of every ring that mirrors the
        main one halves (DESIGN-SPEC 1: one thing bright at a time) - Home's, the desk's, the Dock's, Briefing's,
        Plan's, and the HUD's through glanceChanged."""
        lit = bool(lit)
        if lit == self._frame_lit:
            return
        self._frame_lit = lit
        share = self.glow_share()
        desk_ring = self._desk.head.orb if self._desk is not None else None
        for ring in (self.hero, self.dock.mini_orb(), self.briefing_orb, self.plan_stage.orb, desk_ring):
            if ring is not None:
                ring.set_glow_share(share)
        self.glanceChanged.emit()

    def frame_lit(self) -> bool:
        return self._frame_lit

    def glow_share(self) -> float:
        """The rings' core glow now: orb.LIT_GLOW while a frame is lit, else 1."""
        return orb_mod.LIT_GLOW if self._frame_lit else 1.0

    def set_board_big(self, big: bool) -> None:
        """A frame is open big (part 5c): the board's view covers the conversation, so F6 skips it. On the canvas the
        offer's or the error's tile hides meanwhile: it never covers the big frame (canvas part 5B)."""
        self._board_big = bool(big)
        if self._canvas_page is not None:
            self._canvas_page.set_side_covered(self._board_big and self._canvas)

    def board_big(self) -> bool:
        return self._board_big

    def set_chrome_dim(self, level: float, ms: int = 0) -> None:
        """Open big's native dim (part 5c, DESIGN-SPEC 3.5): the Dock and the header at ``level`` of their strength
        (0.2 while big, 1.0 back), eased over ``ms`` (expo-out; 0: at once). At 1.0 the effects go."""
        from PySide6.QtCore import QAbstractAnimation, QVariantAnimation
        from PySide6.QtWidgets import QGraphicsOpacityEffect

        level = max(0.0, min(1.0, float(level)))
        if self._canvas:                         # the canvas: the page dims its own corners with its board
            self._chrome_dim = level
            return
        if self._chrome_anim is not None:
            if shiboken6.isValid(self._chrome_anim):
                self._chrome_anim.stop()                 # (deleted when stopped: none is left behind)
            self._chrome_anim = None
        if level >= 1.0 and not self._chrome_effects:
            self._chrome_dim = 1.0
            return
        if not self._chrome_effects:
            for widget in (self.dock, self.header):
                effect = QGraphicsOpacityEffect(widget)
                effect.setOpacity(1.0)
                widget.setGraphicsEffect(effect)
                self._chrome_effects.append(effect)
        start = self._chrome_dim

        def apply(value: Any) -> None:
            self._chrome_dim = float(value)
            for effect in self._chrome_effects:
                if shiboken6.isValid(effect):
                    effect.setOpacity(self._chrome_dim)

        def finish() -> None:
            apply(level)
            self._chrome_anim = None
            if level >= 1.0:
                for widget in (self.dock, self.header):
                    if shiboken6.isValid(widget):
                        widget.setGraphicsEffect(None)       # deletes its effect: no offscreen pass any more
                self._chrome_effects = []

        if ms <= 0 or start == level:
            finish()
            return
        animation = QVariantAnimation(self)
        animation.setStartValue(float(start))
        animation.setEndValue(float(level))
        animation.setDuration(int(ms))
        animation.setEasingCurve(QEasingCurve.Type.OutExpo)
        animation.valueChanged.connect(apply)
        animation.finished.connect(finish)
        self._chrome_anim = animation
        animation.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)

    def chrome_dim(self) -> float:
        """The Dock and the header's strength now (1.0: not dimmed)."""
        return self._chrome_dim

    def board_folded(self) -> bool:
        return self._board_folded

    def set_ground_painter(self, painter_fn: Callable[..., Any] | None) -> None:
        """The window's ground, painted under the desk's ring (as under the hero)."""
        self._ground_painter = painter_fn
        if self._desk is not None and painter_fn is not None:
            self._desk.head.orb.set_ground(painter_fn)

    def ground_painter(self) -> Callable[..., Any] | None:
        """The window's ground painter (``fn(painter, widget)``): open big's backdrop is painted on it (part 5c)."""
        return self._ground_painter

    def set_turn_frames(self, frames_for: Callable[[int], int]) -> None:
        """How many frames a turn (its entry id) has on the board now: its "4 frames on the board"."""
        self._turn_frames = frames_for
        self.refresh_turn_frames()

    def refresh_turn_frames(self) -> None:
        if self._desk is not None:
            self._sync_desk_turns()

    def desk(self) -> desk_view.DeskPage:
        """The desk (made at its first use; Home shows it while the board holds frames)."""
        if self._desk is None:
            page = desk_view.DeskPage()
            page.setAccessibleName("Conversation and board")
            page.tokenClicked.connect(self.boardTokenClicked)
            page.linkClicked.connect(lambda link_id: self.conversation.linkClicked.emit(link_id))
            page.earlierClicked.connect(lambda: self.open_transcript())
            page.geometryChanged.connect(self.deskLayoutChanged)
            page.turns.escaped.connect(self.focus_ask_bar)
            page.set_folded_dock(self.width() < DOCK_LABELS_FROM if self.width() > 0 else False)
            page.head.orb.set_glow_share(self.glow_share())     # part 5c: a lit frame halves its glow too
            if self._ground_painter is not None:
                page.head.orb.set_ground(self._ground_painter)
            page.head.orb.set_recording(bool(self._recording))   # a meeting that records already: its coral ring
            self._home_switch.addWidget(page)
            self._desk = page
            self._sync_desk_turns()
            self._sync_look()
        return self._desk

    def desk_page(self) -> desk_view.DeskPage | None:
        """The desk if it was made (never makes it)."""
        return self._desk

    def desk_shown(self) -> bool:
        """Home shows the desk now (its page is the current one)."""
        return self._desk_shown

    def desk_compact(self) -> bool:
        """The desk's narrow column (the folded Dock's): one chip, the last exchange, the bar without its count."""
        return not self._canvas and self.width() > 0 and self.width() < DOCK_LABELS_FROM

    def set_board_view(self, view: QWidget | None) -> None:
        """The board's one view (desk_ui makes it once): in the desk's board column, or the drawer."""
        self._board_view = view
        self._place_board_view()

    def board_view(self) -> QWidget | None:
        return self._board_view

    def _home_area(self) -> QSize:
        size = self._screens.size()
        return size if size.width() > 0 else QSize(READING_SIZE.width() - holo.DOCK_WIDTH_LABELLED - 12,
                                                   READING_SIZE.height() - 12 - home.HEADER_HEIGHT)

    def board_in_drawer(self) -> bool:
        """The frames area would be under 360 px: the board opens as today's drawer instead (DESIGN-SPEC 2.3)."""
        if self._canvas:
            return False                         # the canvas: the board's box is the page's own
        area = self._home_area()
        return desk_view.desk_geometry(area.width(), area.height(), folded_dock=self.desk_compact()).drawer

    def _board_drawer_widget(self) -> home.Drawer:
        if self.board_drawer is None:
            self.board_drawer = home.Drawer(BOARD_TITLE, self._main)
        return self.board_drawer

    def _place_board_view(self) -> None:
        view = self._board_view
        if view is None or not shiboken6.isValid(view):
            return
        if self._canvas:                         # the canvas: the view is the whole of Home
            if self._canvas_page is not None:
                self._canvas_page.set_board(view)
            return
        if self.board_in_drawer():
            drawer = self._board_drawer_widget()
            if view.parentWidget() is not drawer:
                if self._desk is not None and self._desk.board() is view:
                    self._desk.set_board(None)
                drawer.body_layout.addWidget(view, 1)
                view.show()
        else:
            if self.board_drawer is not None and view.parentWidget() is self.board_drawer:
                self.board_drawer.body_layout.removeWidget(view)
                self.board_drawer.close_drawer()
            self.desk().set_board(view)

    def toggle_board(self) -> None:
        """Ctrl+B and the header's Board button: on Home, the board folds away (Home's stage with "9 on the board")
        and comes back; from another screen, Home with the board; the board as a drawer opens and closes it. Nothing
        while the board is empty."""
        if not self._board_on or self._board_count == 0:
            return
        self._side_folded = False                # the owner folds or unfolds it: the side chip's fold is theirs now
        if self._canvas:                         # the canvas: the board's box folds away and comes back
            if self._screen != SCREEN_HOME or self._moment:
                self._board_folded = False
                self.close_moment()
                self.set_tab(SCREEN_HOME)
            else:
                self._board_folded = not self._board_folded
            self._sync_desk(fly=False)
            self.glanceChanged.emit()
            return
        if self.board_in_drawer():
            drawer = self._board_drawer_widget()
            self._place_board_view()
            if drawer.is_open():
                drawer.close_drawer()
            else:
                self.set_tab(SCREEN_HOME)
                drawer.open_drawer(self.header.board_button)
            return
        if self._screen != SCREEN_HOME:
            self._board_folded = False
            self.set_tab(SCREEN_HOME)
            self._sync_desk(fly=False)
            return
        self._board_folded = not self._board_folded
        self._sync_desk()

    def show_board(self, folded: bool = False) -> None:
        """The board on Home, unfolded (``folded`` False; the HUD's "9 on the board" brings the window back to it)."""
        self._board_folded = bool(folded) and self._board_count > 0
        self._sync_desk(fly=False)

    def _desk_wanted(self) -> bool:
        return (self._board_on and (self._board_count > 0 or self._board_held) and not self._board_folded
                and not self._moment and not self.board_in_drawer())

    def _sync_desk(self, *, fly: bool = True) -> None:
        wanted = self._desk_wanted()
        if wanted != self._desk_shown:
            self._show_desk(wanted, fly=fly)
        self._sync_board_chip()
        self._sync_board_hint()
        self._sync_chip()

    def _show_desk(self, shown: bool, *, fly: bool) -> None:
        """Home's page: the desk (the command bar and the chip row move into its column; the ring flies from the stage
        to the column head) or the stage again (they move back)."""
        if self._canvas:                         # the canvas: no desk forms - the board shows its frames, or not
            self._desk_shown = bool(shown)
            self.deskShown.emit(bool(shown))
            return
        # The command bar and the chips change parents as the desk forms or folds, and Qt takes the keyboard from a
        # widget it reparents: whichever of them had it gets it back after the switch (the final review's int. 1).
        bar_focus = _holds_focus(self.command_bar)
        chip_focus = next((chip for chip in self._chip_row.findChildren(QWidget) if chip is QApplication.focusWidget()),
                          None)
        self._show_desk_now(shown, fly=fly)
        self._sync_service_notes()               # the stage's error tile in or out of sight
        if bar_focus:
            self.command_bar.focus_input()
        elif chip_focus is not None and chip_focus.isVisible():
            chip_focus.setFocus(Qt.FocusReason.OtherFocusReason)
        self.deskShown.emit(shown)

    def _show_desk_now(self, shown: bool, *, fly: bool) -> None:
        if shown:
            desk = self.desk()
            flight = fly and self._screen == SCREEN_HOME and self.stage.isVisible() and self.isVisible()
            start = QRectF(QRect(self.hero.mapTo(self, QPoint(0, 0)), self.hero.size())) if flight else QRectF()
            pixmap = self.hero.snapshot() if flight else None
            desk.setGeometry(QRect(QPoint(0, 0), self._home_area()))     # Home's whole area (the screens')
            self._desk_shown = True
            self._move_home_parts(True)
            self._home_switch.setCurrentWidget(desk)
            desk.apply_geometry()
            self._place_board_view()
            self._sync_desk_turns()
            self._sync_look()
            if pixmap is not None:
                self._fly_ring(pixmap, start)
        else:
            if self._ring_flight is not None:
                self._ring_flight.stop(finish=True)
            self._desk_shown = False
            self._move_home_parts(False)
            self._home_switch.setCurrentWidget(self._home_stage_page)

    def _fly_ring(self, pixmap: QPixmap, start: QRectF) -> None:
        """The ring flies from the stage to the column head (420 ms ease-out-expo; calm x1.6; off: it is there)."""
        desk = self._desk
        if desk is None:
            return
        orb = desk.head.orb
        end = QRectF(QRect(orb.mapTo(self, QPoint(0, 0)), orb.size()))
        if self._ring_flight is None:
            self._ring_flight = desk_view.RingFlight(self)
        orb.hide()
        if not self._ring_flight.fly(pixmap, start, end, done=lambda: self._land_ring(orb)):
            orb.show()

    @staticmethod
    def _land_ring(orb: QWidget) -> None:
        if shiboken6.isValid(orb):
            orb.show()

    def ring_flight(self) -> desk_view.RingFlight | None:
        return self._ring_flight

    def _move_home_parts(self, desk: bool) -> None:
        """The command bar and the chip row: into the desk's column (the bar its full width, the chips from its left
        edge, the amber one first) and back where they were."""
        bar, row = self.command_bar, self._chip_row
        chips = row.layout()
        if desk:
            page = self.desk()
            slot = page.ask_slot.layout()
            if slot is None:
                slot = QHBoxLayout(page.ask_slot)
                slot.setContentsMargins(0, 0, 0, 0)
            bar.setMaximumWidth(_QWIDGETSIZE_MAX)
            slot.addWidget(bar)
            page.ask_slot.setVisible(not self._command_holder.isHidden())
            chip_slot = page.chip_slot.layout()
            if chip_slot is None:
                chip_slot = QHBoxLayout(page.chip_slot)
                chip_slot.setContentsMargins(0, 0, 0, 0)
            chip_slot.addWidget(row)
            chips.removeWidget(self.approvals_chip)
            chips.insertWidget(1, self.approvals_chip)          # the amber chip first (DESIGN-SPEC 2.1)
            chips.removeWidget(self.side_chip)
            chips.insertWidget(1, self.side_chip)               # ... after the side tile's, which goes first of all
            chips.setStretch(0, 0)                              # from the column's left edge
        else:
            holder = self._command_holder.layout()
            bar.setMaximumWidth(holo.COMMAND_MAX_WIDTH + 2 * 4)
            holder.insertWidget(1, bar, 1000)
            self._rest_layout.addWidget(row)
            chips.removeWidget(self.approvals_chip)
            chips.insertWidget(chips.indexOf(self.briefing_chip) + 1, self.approvals_chip)
            chips.setStretch(0, 1)
        row.show()
        bar.show()

    def _sync_board_chip(self) -> None:
        """Folded Home's "9 on the board" (and the board as a drawer's): it brings the board back."""
        shown = self._board_on and self._board_count > 0 and not self._desk_shown and \
            (self._board_folded or self.board_in_drawer()) and not self._canvas    # (the canvas: the page's Show board)
        if self.board_chip is None:
            if not shown:
                return
            self.board_chip = holo.ActionChip("", holo.CHIP_CYAN, icon="board")
            self.board_chip.clicked.connect(self._on_board_chip)
            row = self._chip_row.layout()
            row.insertWidget(row.count() - 1, self.board_chip)
        if shown:
            text = board_chip_text(self._board_count)
            if self.board_chip.text() != text:
                self.board_chip.setText(text)
                self.board_chip.setAccessibleName(f"{text}: show the board")
                self.board_chip.updateGeometry()
        self.board_chip.setVisible(shown)

    def _on_board_chip(self) -> None:
        if self.board_in_drawer():
            self.toggle_board()
        else:
            self.show_board(False)

    def board_chip_words(self) -> str:
        """Folded Home's "9 on the board" as it shows ("" when it does not)."""
        return self.board_chip.text() if self.board_chip is not None and not self.board_chip.isHidden() else ""

    def _sync_board_hint(self) -> None:
        shown = (self._board_on and self._board_hint and self._board_count == 0 and not self._moment
                 and self.captions.state() == home.RESTING and not self._canvas)
        if shown != (not self.board_hint.isHidden()):
            self.board_hint.setVisible(shown)

    def _sync_desk_turns(self) -> None:
        """The desk's turns from the Transcript's own entries (the same data), and "Earlier · N turns"."""
        desk = self._desk
        if desk is None:
            return
        turns = []
        for entry in self.conversation.entry_widgets():
            role, stamp, text, _sub = entry.entry
            link_text, link_id = entry.link()
            turns.append(desk_view.Turn(entry.entry_id, role, stamp, text, entry.tone(), link_text, link_id))
        desk.turns.set_turns(turns, self._turn_frames)
        desk.head.set_earlier(desk.turns.earlier())

    def _sync_desk_live(self) -> None:
        """What Jarvis is saying now (the caption's line) as the desk's current turn until his turn comes."""
        desk = self._desk
        if desk is None:
            return
        state = self.captions.state()
        desk.turns.set_live(self.captions.full_text() if state in (home.SPEAKING, home.HOLDING) else "")
        desk.head.set_earlier(desk.turns.earlier())

    def cycle_focus(self, forward: bool = True) -> None:
        """F6 (Shift+F6 back) on the desk (part 5b, DESIGN-SPEC 3.6): the ask bar, the conversation, the board and its
        index strip, round. The board's own parts are the page's: ``boardFocusRequested`` ("board" or "strip" into it;
        "next" / "prev" on from where its focus is - past the strip it hands the focus back here). Nothing off the
        desk."""
        desk = self._desk
        focus = QApplication.focusWidget()

        def within(widget: QWidget | None) -> bool:
            return (focus is not None and widget is not None and shiboken6.isValid(widget)
                    and (focus is widget or widget.isAncestorOf(focus)))

        if self._canvas:
            # The canvas: the ask line, the board (its frames, then its strip), the page's corner buttons, round.
            if self._screen != SCREEN_HOME or self._moment:
                return
            if within(self._board_view):
                self.boardFocusRequested.emit("next" if forward else "prev")
            else:
                self.boardFocusRequested.emit("board" if forward else "controls")
            return
        if self._screen != SCREEN_HOME or not self._desk_shown or desk is None:
            return

        if self._board_big:                      # open big covers the conversation: the ask bar and the board only
            if within(self._board_view):
                self.focus_ask_bar()
            else:
                self.boardFocusRequested.emit("board")
            return
        if within(self._board_view):
            self.boardFocusRequested.emit("next" if forward else "prev")
        elif within(desk.turns):
            if forward:
                self.boardFocusRequested.emit("board")
            else:
                self.focus_ask_bar()
        elif within(self.command_bar):
            if forward:
                self.focus_conversation()
            else:
                self.boardFocusRequested.emit("strip")
        elif forward:
            self.focus_ask_bar()
        else:
            self.boardFocusRequested.emit("strip")

    def focus_ask_bar(self) -> None:
        """The keyboard focus on the ask bar (Esc in the board or the conversation; F6 past the board's strip); the
        conversation when the bar is not there (Ask off)."""
        if self.ask_available() and not self.command_bar.isHidden():
            self.command_bar.focus_input()
        else:
            self.focus_conversation()

    def focus_conversation(self) -> None:
        """The keyboard focus on the desk's conversation (F6): the arrows scroll it, Tab goes on to its tokens."""
        if self._canvas:
            if self.ask_available():
                self.command_bar.focus_input()   # the canvas has no conversation column: the ask line
            return
        if self._desk is not None and self._desk_shown:
            self._desk.turns.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def open_card(self, action_id: str) -> bool:
        """Approvals at that card (the board's "Reply waits on Approvals": Ctrl+3's path); False when it is not there
        (Approvals opens on its first waiting card)."""
        self.set_tab(SCREEN_APPROVALS)
        card = self.approvals.card(action_id) if action_id else None
        if card is None:
            return False
        self.approvals_stage.select(action_id)
        return True

    def ring_level(self, level: float | None) -> None:
        """The microphone's level on the ring the owner sees (Home's hero, and the desk's; the canvas's orb reads
        ``mic_level()``)."""
        self._mic_level = level
        self.hero.set_level(level)
        if self._desk is not None:
            self._desk.head.orb.set_level(level)

    # ---- the canvas (PLAN-canvas part 1) ---------------------------------------------------------------------------

    def set_canvas(self, on: bool) -> None:
        """Canvas mode on: Home is the board's page over the whole window - no Dock, no header on Home, the ask line,
        the caption and the chips at its bottom centre. Off (the page can't start): Home as before the canvas."""
        on = bool(on)
        if on == self._canvas:
            return
        if on:
            if self._canvas_page is None:
                self._canvas_page = canvas_view.CanvasPage()
                self._home_switch.addWidget(self._canvas_page)
            if self._desk_shown:                 # (never in the app: the canvas is chosen before any frame)
                self._show_desk(False, fly=False)
            self._canvas = True
            self.stage.context.dismiss()
            page = self._canvas_page
            self.captions.set_canvas(True)
            self.captions.setFixedHeight(self.captions.band_height())
            page.take_captions(self.captions)
            chips = self._chip_row.layout()
            page.take_chips(self._chip_row)
            chips.setStretch(0, 1)
            self.board_hint.hide()
            self.echo.hide()
        else:
            # Off first, then the desk: with frames on the board it forms below (_sync_desk), as beside a conversation,
            # and says so itself (deskShown) - nothing may count the canvas's "shown" as the desk's.
            self._canvas = False
            self._desk_shown = False
            self.captions.set_canvas(False)
            self.captions.setFixedHeight(self.captions.band_height())
            self._rest_layout.insertWidget(self._rest_layout.indexOf(self.board_hint), self.captions)
            self._rest_layout.addWidget(self._chip_row)
            self.captions.show()
            self._chip_row.show()
            if self._canvas_page is not None:
                self._canvas_page.set_side_tile(None)
                self._canvas_page.set_board(None)
        self.dock.setVisible(not on)
        holo.set_canvas_look(on)                # part 4: every other screen wears the canvas's frame style
        self._sync_canvas_home()
        self._sync_canvas_chrome()
        self._sync_side()
        self._place_board_view()
        self._sync_desk(fly=False)
        self._sync_look()
        self.canvasChanged.emit(on)

    def canvas_on(self) -> bool:
        return self._canvas

    def canvas_page(self) -> canvas_view.CanvasPage | None:
        """Home's page in canvas mode (made when the canvas first went on; None before)."""
        return self._canvas_page

    def _canvas_home(self) -> bool:
        """The canvas itself is what Home shows now (canvas mode, Home, no moment over it)."""
        return self._canvas and self._screen == SCREEN_HOME and not self._moment

    def canvas_shown(self) -> bool:
        """The owner sees the canvas: canvas mode, Home with no moment over it, the view up."""
        return self._canvas_home() and self.isVisible()

    def _sync_canvas_home(self) -> None:
        """Home's page in canvas mode: the canvas, or - a moment (the plan, the brief) - Home's own stage page over
        it, the ask line with it. Off: Home's stage page (the desk forms as before)."""
        on_canvas = self._canvas and not self._moment
        had_keys = self._place_canvas_bar(on_canvas)
        if self._canvas_page is None:
            return
        if on_canvas:
            self._home_switch.setCurrentWidget(self._canvas_page)
        elif self._home_switch.currentWidget() is self._canvas_page:
            self._home_switch.setCurrentWidget(self._home_stage_page)
        if had_keys and self.command_bar.isVisibleTo(self):
            self.command_bar.focus_input()       # part 5B (the integration review's 2): it keeps the keyboard it had
        self._sync_canvas_chrome()

    def _place_canvas_bar(self, on_canvas: bool) -> bool:
        """The ask line: on the canvas in its canvas look, or back in Home's own holder as the hologram pill. True when
        it had the keyboard as it moved (a new parent drops the focus: the caller gives it back once the page it went
        to shows - canvas part 5B, the integration review's 2)."""
        bar = self.command_bar
        if on_canvas == self._canvas_bar:
            return False
        self._canvas_bar = on_canvas
        had_keys = _holds_focus(bar)
        if on_canvas and self._canvas_page is not None:
            bar.set_canvas_said(self.caption_said)       # part 3: never what the caption carries, twice
            bar.set_canvas(True)
            self._canvas_page.take_bar(bar)
            bar.setVisible(self.ask_available())
        else:
            bar.set_canvas(False)
            bar.setMaximumWidth(holo.COMMAND_MAX_WIDTH + 2 * 4)
            self._command_holder.layout().insertWidget(1, bar, 1000)
            bar.show()
        return had_keys

    def _sync_canvas_chrome(self) -> None:
        """Canvas mode: the header shows on every screen but Home (and over a moment), with Back at its left."""
        if not hasattr(self, "_screens"):
            return
        if self._canvas:
            over = self._screen != SCREEN_HOME or bool(self._moment)
            self.header.setVisible(over)
            self.header.set_back_visible(True)
        else:
            self.header.setVisible(True)
            self.header.set_back_visible(False)

    def go_home(self) -> None:
        """The canvas's Back and Esc: a moment closes, another screen goes back to Home."""
        if self._screen == SCREEN_HOME and self._moment:
            self.close_moment()
        else:
            self.set_tab(SCREEN_HOME)
        if self._canvas:
            self.focus_ask_bar()

    def mic_level(self) -> float | None:
        """The microphone's level now (0..1; None while it is not open): the canvas's orb and meter."""
        return self._mic_level

    def voice_level(self) -> float | None:
        """Jarvis's voice's level now (0..1; None: not speaking, or not timed)."""
        level = self._voice_level
        if level is None:
            return None
        try:
            return level()
        except Exception:  # noqa: BLE001 - unknown: the page plays its own pulse
            return None

    def needs_ok_count(self) -> int:
        """The cards that wait for the owner's OK, in the window and on the desktop HUD (the amber chip's number)."""
        return self._pending + self._desktop_waiting

    def hold_word(self) -> str:
        """A Send's hidden hold as the header says it ("Sent" / "Cancelled"; "" none, and on Approvals)."""
        return "" if self._screen == SCREEN_APPROVALS else self._hold_word

    def _build_briefing(self) -> QWidget:
        """The Briefing screen (round 2, HOLOGRAM_SPEC 16.1): the stage with the compact orb, the ready view
        or the reading lens, the section track and the transport."""
        self.briefing_stage = briefing_view.BriefingStage(self.speech, self.play_button, self.skip_button,
                                                          self.everything_button, self.notion_button,
                                                          self.sections_button)
        self.briefing_orb = self.briefing_stage.orb
        self.briefing_stage.track.sectionClicked.connect(self._on_section_row)
        self.briefing_stage.approvalsClicked.connect(lambda: self.set_tab(SCREEN_APPROVALS))
        screen = QWidget()
        column = QVBoxLayout(screen)
        column.setContentsMargins(holo.GUTTER_SIDE, 0, holo.GUTTER_SIDE, 12)
        column.addWidget(self.briefing_stage, 1)
        return screen

    def _build_center(self) -> None:
        self._title_line = QWidget()
        title_row = QHBoxLayout(self._title_line)
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        title_row.addWidget(self.title, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addWidget(self._title_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addWidget(self.subtitle, 1, Qt.AlignmentFlag.AlignVCenter)
        self._doc_rule = _DashedRule()
        self._doc_header = doc_header = QWidget()
        doc_layout = QVBoxLayout(doc_header)
        doc_layout.setContentsMargins(_DOC_MARGIN_PX, 10, _DOC_MARGIN_PX, 2)
        doc_layout.setSpacing(4)
        doc_layout.addWidget(self._title_line)
        doc_layout.addWidget(self.stale)
        doc_layout.addSpacing(4)
        doc_layout.addWidget(self._doc_rule)
        strip = self.transcript_panel.strip_layout
        strip.insertWidget(0, self.strip_caption, 1, Qt.AlignmentFlag.AlignVCenter)
        # As tall as the step chips and SECTIONS it stands in for: the strip (and the tab row above
        # the panel) keeps its height when the tab changes.
        strip_height = max(hud.ChipButton("Sections").sizeHint().height(),
                           self.transcript_panel.steps.sizeHint().height())
        self.strip_caption.setMinimumHeight(strip_height)
        self.briefing_page = QWidget()
        briefing = QVBoxLayout(self.briefing_page)
        briefing.setContentsMargins(0, 0, 0, 0)
        briefing.setSpacing(0)
        briefing.addWidget(doc_header)
        briefing.addWidget(self.text, 1)
        self._pages = _PageSwitch()
        self._pages.addWidget(QWidget())              # hud.TAB_JARVIS: Home (the conversation is its drawer)
        self._pages.addWidget(self.briefing_page)     # hud.TAB_BRIEFING
        self._pages.addWidget(QWidget())              # hud.TAB_LIVE: the Live screen has its own stage (round 2)
        self._pages.addWidget(QWidget())              # hud.TAB_MEMORY: the Memory screen has its own stage (round 2)
        self.transcript_panel.body_layout.addWidget(self._pages, 1)

    def _apply_tier(self, width: int) -> None:
        tier = next(tier for tier in _TIERS if width >= tier.min_width)
        if tier == self._tier:
            return
        self._tier = tier
        self._fit_short(self._screens_height(self.height() if self.height() > 0 else READING_SIZE.height()))

    @staticmethod
    def _screens_height(view_height: int) -> int:
        return view_height - home.HEADER_HEIGHT

    def _fit_short(self, height: int) -> None:
        """The Briefing screen's orb at its tier's size, the spoken line in up to 3 lines and the strip's
        padding; a very short screen area (``height``, under about 520 px: a small screen's window) gets
        a smaller orb, 2 lines and a tighter strip, so the controls above the panel keep their room."""
        tier = self._tier
        if tier is None:
            return
        short = height < _SHORT_VIEW_BELOW
        self._short = short
        # A narrow transcript strip still needs room for a step chip beside SECTIONS.
        side = 20 if tier.orb >= 168 else 12
        pad = _SHORT_STRIP_PAD if short else 12
        self.transcript_panel.strip_layout.setContentsMargins(side, pad, side, pad)
        # Short and narrow (a 760 px window: the controls wrap into four rows): the BRIEFING page's
        # title line ("AM BRIEFING . UPDATED ...", also under STATUS and in the first spoken line) and
        # its rule fold away, so both pages need the same height and the tab row stays put.
        self._fold_doc_header(short and tier.orb < _TIERS[2].orb)

    def _fold_doc_header(self, folded: bool) -> None:
        if folded == self._doc_folded:
            return
        self._doc_folded = folded
        self._sync_doc_header()

    def _sync_doc_header(self) -> None:
        """The BRIEFING page's header: the title line and the rule unless folded (_fit_short); the
        amber stale line whenever there is one."""
        self._title_line.setVisible(not self._doc_folded)
        self._doc_rule.setVisible(not self._doc_folded)
        self._doc_header.setVisible(not self._doc_folded or bool(self.stale.text()))

    def doc_header_folded(self) -> bool:
        return self._doc_folded

    # ---- header, status and controls ---------------------------------------

    def set_header(self, title: str, subtitle: str, stale_text: str = "") -> None:
        """Briefing title and "Updated ..." above the transcript; the stale warning under them."""
        self.title.setText(title)
        self.subtitle.setText(subtitle)
        self.subtitle.setVisible(bool(subtitle))
        self._title_dot.setVisible(bool(subtitle))
        self.stale.setText(stale_text)
        self.stale.setVisible(bool(stale_text))
        self._sync_doc_header()
        self.briefing_stage.set_kicker(title, subtitle)
        self.briefing_stage.set_stale(stale_text)   # the warning always shows on the Briefing screen
        self._speech_fallback = title
        if not self._speech_text:
            self.speech.setText(self._new_label or self._speech_fallback)

    # ---- tabs ----------------------------------------------------------------------

    def set_tab(self, index: int) -> None:
        """Open a screen while its Dock slot shows: SCREEN_HOME (hud.TAB_JARVIS), SCREEN_BRIEFING
        (hud.TAB_BRIEFING), SCREEN_LIVE (hud.TAB_LIVE), SCREEN_MEMORY (hud.TAB_MEMORY), SCREEN_APPROVALS,
        SCREEN_FOLLOWUPS, SCREEN_SETTINGS, SCREEN_MEETINGS, SCREEN_AGENTS or SCREEN_DOCS. While Jarvis is on the desktop HUD (``hold_screens``) the hidden
        window keeps its screen: the one asked for is only recorded, and the window comes back on it."""
        key = _SCREEN_SLOTS.get(index)
        if key is None or not self.dock.is_slot_visible(key):
            return
        if self._screen_hold is not None:
            self._screen_hold(index)
            return
        self.dock.set_current(key)
        self._show_screen(index)

    def hold_screens(self, record: Callable[[int], None] | None) -> None:
        """Jarvis went onto the desktop HUD (``record``) or came back (None): meanwhile an automatic ``set_tab`` only
        calls ``record(index)`` - no screen changes, nothing comes forward (SPEC 1)."""
        self._screen_hold = record

    def current_tab(self) -> int:
        return self._screen

    def set_new_briefing(self, new: bool, label: str = "") -> None:
        """A briefing nobody has viewed yet: the Dock's cyan dot on Briefing, Home's "Briefing ready"
        chip, and ``label`` ("Your AM briefing is ready to view") as the Briefing screen's speech line
        while nothing is being said."""
        self._new_briefing = bool(new)
        self.dock.set_briefing_new(self._new_briefing)
        self.briefing_stage.set_new(self._new_briefing)
        self._new_label = label if new else ""
        if not self._speech_text:
            self.speech.setText(self._new_label or self._speech_fallback)
        self._sync_chip()
        self.glanceChanged.emit()

    def is_new_briefing(self) -> bool:
        return self._new_briefing

    def mark_unread(self) -> None:
        """Something was added to the conversation: a cyan dot on Home's Transcript button unless the
        drawer is open."""
        if not self.transcript_drawer.is_open():
            self.stage.set_unread(True)

    def unread(self) -> bool:
        return self.stage.unread()

    def _sync_marker(self) -> None:
        """The briefing's LIVE marker in the panel's strip (its space kept while hidden)."""
        marker = self.transcript_panel.live
        policy = marker.sizePolicy()
        if not policy.retainSizeWhenHidden():
            policy.setRetainSizeWhenHidden(True)
            marker.setSizePolicy(policy)
        marker.set_live(self._marker_live)

    # ---- the LIVE tab --------------------------------------------------------------

    def _set_slot_available(self, slot: str, screen: int, available: bool) -> None:
        self.dock.set_slot_visible(slot, bool(available))
        if not available and self._screen == screen:
            self.set_tab(SCREEN_HOME)

    def set_live_available(self, available: bool) -> None:
        """``[live] enabled``: the Dock's Live slot and its screen (hidden: Home when Live was current)."""
        self._set_slot_available(dock_mod.LIVE, SCREEN_LIVE, available)

    def live_available(self) -> bool:
        return self.dock.is_slot_visible(dock_mod.LIVE)

    def set_memory_available(self, available: bool) -> None:
        """The productivity bundle's memory: the Dock's Memory slot and its screen (hidden: Home when
        Memory was current)."""
        self._set_slot_available(dock_mod.MEMORY, SCREEN_MEMORY, available)

    def memory_available(self) -> bool:
        return self.dock.is_slot_visible(dock_mod.MEMORY)

    def set_meetings_available(self, available: bool) -> None:
        """[meetings] is on: the Dock's Meetings slot, its screen and the Find list's "Record a meeting"."""
        self._meetings_on = bool(available)
        self._set_slot_available(dock_mod.MEETINGS, SCREEN_MEETINGS, available)

    def meetings_available(self) -> bool:
        return self.dock.is_slot_visible(dock_mod.MEETINGS)

    def set_agents_available(self, available: bool) -> None:
        """[standing] is on (with Ask): the Dock's Agents slot (Ctrl+9) and its screen (hidden: Home when it was
        current)."""
        self._set_slot_available(dock_mod.AGENTS, SCREEN_AGENTS, available)

    def agents_available(self) -> bool:
        return self.dock.is_slot_visible(dock_mod.AGENTS)

    def set_docs_available(self, available: bool) -> None:
        """[docs] is on: the Dock's Documents slot (Ctrl+0) and its screen (hidden: Home when it was current)."""
        self._set_slot_available(dock_mod.DOCS, SCREEN_DOCS, available)

    def docs_available(self) -> bool:
        return self.dock.is_slot_visible(dock_mod.DOCS)

    def set_desktop_available(self, available: bool, hud_key: str = "") -> None:
        """[desktop] is on: the Dock's Desktop (the switch to the HUD; ``hud_key`` as people write it, "Ctrl+Alt+H",
        for its "<key> switches" line) and the Find list's "Desktop". There is no Desktop screen: nothing is switched
        away from when it goes."""
        self._desktop_on = bool(available)
        self.dock.set_hud_key(hud_key if available else "")
        self.dock.set_slot_visible(dock_mod.DESKTOP, self._desktop_on)

    def desktop_available(self) -> bool:
        return self.dock.is_slot_visible(dock_mod.DESKTOP)

    def add_rec_badge(self, badge: QWidget) -> None:
        """Another header's REC (the frame header over the prompt view): shown, timed and warned with this view's;
        its Stop is the header's Stop."""
        self._rec_badges.append(badge)
        badge.stopClicked.connect(self.stopRecording)
        badge.set_elapsed(self._recording or "0:00")
        badge.setVisible(bool(self._recording))

    def set_recording(self, elapsed: str = "", *, warning: str = "") -> None:
        """A meeting records (``elapsed`` "12:04"; "" when none): REC with the time and Stop in the header over
        every screen (also the frame header over the prompt view), Home's own Recording with Stop, the recording
        look on the orbs and the Dock's coral dot on Meetings; ``warning`` beside each REC ("No call audio").
        Nothing here starts or stops a recording."""
        self._recording = elapsed or ""
        recording = bool(elapsed)
        self._recording_warning = warning if recording else ""
        for badge in (self.rec_badge, self.home_rec, *self._rec_badges):
            badge.set_elapsed(elapsed or "0:00")
            badge.set_warning(warning if recording else "")
            badge.setVisible(recording)
        self.hero.set_recording(recording)
        self.briefing_orb.set_recording(recording)
        if self._desk is not None:               # the desk's ring is Home's ring while it shows (final review, int. 3)
            self._desk.head.orb.set_recording(recording)
        self.dock.set_recording(recording)
        self.meetings_stage.set_recording(recording)
        self.header._fit_notes()
        self.glanceChanged.emit()

    def recording_text(self) -> str:
        """What the header's REC says ("REC 12:04"; "" while nothing records)."""
        return self.rec_badge.text() if self._recording else ""

    def recording_state(self) -> tuple[str, str]:
        """(elapsed, warning) while a meeting records ("12:04", "No call audio"); ("", "") while none."""
        return self._recording, self._recording_warning

    def add_wake_badge(self, badge: Any) -> None:
        """Another header's HEY JARVIS (the frame header over the prompt view), shown as this view's is."""
        self._wake_badges.append(badge)
        badge.set_state(*self._wake)

    def set_wake(self, text: str, look: str, short: str = "") -> None:
        """"Hey Jarvis" (wake_ui): what it is doing in words and its look (wake_ui.LOOK_*) for HEY JARVIS in the
        headers and on the desktop HUD (hidden while it is off); ``short``: the same in a few words for the canvas's
        badge (wake_ui.WakeController.short_status; "": the words themselves)."""
        if (text, look) == self._wake and short == getattr(self, "_wake_short", ""):
            return
        self._wake_short = short
        self._wake = (text, look)
        for badge in (self.wake_badge, *self._wake_badges):
            badge.set_state(text, look)
        self.header._fit_notes()
        self.glanceChanged.emit()

    def wake_state(self) -> tuple[str, str]:
        """(words, wake_ui.LOOK_*) of "Hey Jarvis" for the desktop HUD's chip; LOOK_OFF while it is off."""
        return self._wake

    def wake_words(self) -> str:
        """"Hey Jarvis" in a few words, for the canvas's badge (its words when no short form was given)."""
        return getattr(self, "_wake_short", "") or self._wake[0]

    def set_followups_available(self, available: bool) -> None:
        """FOLLOW-UPS is on (the bundle): the Dock's Follow-ups slot and its screen."""
        self._set_slot_available(dock_mod.FOLLOWUPS, SCREEN_FOLLOWUPS, available)

    def followups_available(self) -> bool:
        return self.dock.is_slot_visible(dock_mod.FOLLOWUPS)

    def set_followups_waiting(self, count: int) -> None:
        """WAITING ON YOU threads: the Dock's amber count on Follow-ups."""
        self.dock.set_followups(max(0, int(count)))

    def mark_memory_unread(self) -> None:
        """A note was saved: the Dock's dot on Memory ("Memory, new") unless it is current."""
        if self._screen != SCREEN_MEMORY:
            self._set_memory_unread(True)

    def _set_memory_unread(self, unread: bool) -> None:
        self._memory_unread = bool(unread)
        self.dock.set_memory_new(self._memory_unread)

    def set_memory_suggestions(self, count: int) -> None:
        """Suggested notes waiting for Save or Dismiss: the Dock's dot ("Memory, 2 suggestions")."""
        self.dock.set_memory_suggestions(max(0, int(count)))

    def memory_unread(self) -> bool:
        return self._memory_unread

    def set_live_activity(self, activity: str) -> None:
        """The Live slot's dot: hud.ACTIVITY_WORKING while Jarvis works (still; never blinking); "" or
        hud.ACTIVITY_UNREAD show none (the Dock has no unread dot)."""
        self._live_activity = activity or ""
        self._sync_live_dot()

    def live_activity(self) -> str:
        return self._live_activity

    def _sync_live_dot(self) -> None:
        if self._live_activity != hud.ACTIVITY_WORKING:
            self.dock.set_live_activity(dock_mod.LIVE_IDLE)
        elif self._live_state == hud.LIVE_HOLD:
            self.dock.set_live_activity(dock_mod.LIVE_HOLD)
        else:
            self.dock.set_live_activity(dock_mod.LIVE_WORKING)

    def set_live_popped(self, popped: bool) -> None:
        """The pop-out window shows the steps (the screen says so, with Show window and Bring it back)
        or the screen shows them again."""
        self.live_stage.set_popped(popped)

    def live_popped(self) -> bool:
        return self.live_stage.popped()

    def live_room(self) -> int:
        """The height the Live screen's timeline has (estimated from the screen area while Live is not
        the current screen)."""
        if self.live_stage.isVisible() and not self.live_stage.popped():
            return self.live_stage.timeline_room()
        return max(0, self._screens.height() - 12 - self.live_stage.strip.height() - 12)

    def set_live_summary(self, text: str) -> None:
        """The LIVE summary ("3 tasks - 1 running"): the strip's status tag's tooltip and description."""
        self._live_summary = text or ""
        self.live_status.setToolTip(hud.plain_tooltip(self._live_summary) if self._live_summary else "")
        self.live_status.setAccessibleDescription(self._live_summary)

    def live_summary_text(self) -> str:
        return self._live_summary

    def set_live_state(self, state: str, text: str | None = None, *, since: float | None = None) -> None:
        """The Live strip's readout (hud.LiveStatus.set_state's arguments)."""
        self.live_stage.set_state(state, text, since=since)
        self._live_state = state
        self._sync_live_dot()

    def set_status(self, text: str, is_error: bool = False) -> None:
        self.status.setText(text)
        self.status.setVisible(bool(text))
        _set_status_style(self.status, is_error, hud.TEXT_SOFT)
        # The Briefing screen shows a status only when it says something the controls do not ("Playing",
        # "Paused" ... are the transport's; a note after them stays: "Playing - Your PM briefing is due").
        shown = _briefing_notice(text)
        self.briefing_stage.set_status(text if is_error and not shown else shown, is_error)

    def set_controls(self, primary: str, primary_enabled: bool, can_skip: bool) -> None:
        self.play_button.setText(primary)
        self.play_button.setAccessibleName(primary)
        self.play_button.setToolTip(primary)
        self.play_button.setEnabled(primary_enabled)
        self.skip_button.setEnabled(can_skip)
        self._controls = (primary, bool(can_skip))
        self._sync_briefing_phase()

    def _sync_briefing_phase(self) -> None:
        """The Briefing screen's phase from the controls and whether a briefing is loaded."""
        primary, can_skip = self._controls
        if not self._has_script:
            phase = briefing_view.FAILED if primary == "Retry" else briefing_view.LOADING
        elif primary == "Pause":
            phase = briefing_view.PLAYING
        elif primary == "Replay":
            phase = briefing_view.ENDED
        elif primary == "Retry":
            phase = briefing_view.FAILED
        else:
            phase = briefing_view.PAUSED if can_skip else briefing_view.READY
        if phase != self.briefing_stage.phase():
            self.briefing_stage.set_phase(phase)
        # Spec 16.7: a briefing that could not load is also Home's error tile, with the same Retry.
        failed = phase == briefing_view.FAILED and self.play_button.isEnabled()
        self._set_error(ERROR_BRIEFING, BRIEFING_ERROR if failed else None)

    def pace_line(self, duration_ms: int = 0) -> None:
        """The line just set (set_speech) is being read now: the lens lights its words one by one, over
        ``duration_ms`` when the audio's length is known (0: the voice's estimated pace)."""
        self.briefing_stage.start_words(duration_ms)

    def set_read_everything(self, enabled: bool, tooltip: str) -> None:
        self.everything_button.setEnabled(enabled)
        self.everything_button.setToolTip(tooltip)

    def set_rundown(self, kicker: str, heading: str, body: str) -> None:
        """The Briefing screen's short rundown ([briefing] rundown): its kicker, heading and what Jarvis says
        (briefing_view.BriefingStage.set_rundown); all three "" for the whole-page look."""
        self.briefing_stage.set_rundown(kicker, heading, body)

    def set_speech(self, text: str) -> None:
        """The line being read (the Briefing screen's lens); "" shows "Your AM briefing is ready to view"
        while the briefing is NEW, else the briefing title. The lens shows the line before it in the same
        section above it, in ink-4."""
        previous = self._speech_text
        if text and previous and text != previous and self._lens_section == self._current[0]:
            self._lens_previous = previous
        elif text != previous:
            self._lens_previous = ""
        self._lens_section = self._current[0]
        self._speech_text = text or ""
        self.briefing_stage.set_line(text or self._new_label or self._speech_fallback,
                                     self._lens_previous if text else "")

    def set_activity_state(self, state: str, live: bool, label: str | None = None) -> None:
        """Orb and state label (SPEAKING, STANDBY, WORKING, or ``label`` such as PLANNING) and the
        transcript's LIVE marker; Home's hero orb, the Dock's mini orb and the header's state word
        follow (``look()``)."""
        self._activity = state
        self._sync_look()
        self.orb.set_state(state)
        if state != self.state_label.state() or (label or None) != self._state_text:
            self.state_label.set_state(state, label or None)
            self._state_text = label or None
        self._marker_live = bool(live)
        self._sync_marker()

    def set_ask_available(self, available: bool) -> None:
        """Show Ask Jarvis's command bar on Home ([ask] enabled) or keep it out of the layout."""
        self._command_holder.setVisible(available)
        if self._canvas_bar:
            self.command_bar.setVisible(bool(available))     # the canvas's ask line is the same bar
        if self._desk is not None:
            self._desk.ask_slot.setVisible(bool(available) and self._desk_shown)

    def ask_available(self) -> bool:
        return not self._command_holder.isHidden()

    def set_done_tooltip(self, text: str) -> None:
        """The Done button's tooltip (the productivity bundle: while a meeting with guests remains
        today, Done says that prep offers stop; R34). "" restores the default (none)."""
        self.done_button.setToolTip(text or DONE_TOOLTIP)
        self.header.close_button.setToolTip(text or self._close_tip)

    def done_tooltip(self) -> str:
        return self.done_button.toolTip()

    def set_sections(self, rows: Sequence[hud.SectionRowInfo], meta: str, current: int | None = None) -> None:
        """Section rows; the list scrolls to ``current`` when it changes (not on every update)."""
        rows = tuple(rows)
        if rows != self._rows:
            self._rows = rows
            self.sections.set_rows(rows)
        self.sections_panel.set_meta(meta)
        self.sections_button.set_meta(str(len(rows)) if rows else "")
        self.sections_button.setEnabled(bool(rows))
        if not rows:
            self.sections_popover.hide()
        if current is not None and current != self._shown_section:
            self.sections.ensure_visible(current)
        self._shown_section = current
        self.briefing_stage.set_rows(rows, current)
        if rows:
            self.briefing_stage.set_summary(briefing_view.summary_text(len(rows), self._minutes))

    # ---- sections popover ------------------------------------------------------

    def open_sections(self) -> None:
        """Open the SECTIONS list under its button, with the current section in view."""
        if not self.sections_button.isChecked():
            self.sections_button.setChecked(True)   # toggled() comes back here
            return
        if self.sections_popover.isVisible() or not self._rows:
            return
        panel = self.sections_panel
        margins = panel.body_layout.contentsMargins()
        chrome = (margins.top() + margins.bottom() + panel.title_label.sizeHint().height()
                  + panel.body_layout.spacing() + 4)
        # A drop-down over the transcript: it ends at the bottom of this view and scrolls beyond.
        below = self.mapToGlobal(QPoint(0, self.height())).y() - self.sections_button.mapToGlobal(
            QPoint(0, self.sections_button.height())).y() - 2 * hud.Popover.MARGIN
        height = min(self.sections.content_height() + chrome, max(_SECTIONS_POPOVER_MIN_PX, below))
        self.sections_popover.open_below(self.sections_button, _SECTIONS_POPOVER_WIDTH, height)
        target = self._shown_section if self._shown_section is not None else 0
        self.sections.ensure_visible(target)
        if 0 <= target < self.sections.row_count() and self.sections.row(target).isEnabled():
            self.sections.row(target).setFocus(Qt.FocusReason.PopupFocusReason)

    def close_sections(self) -> None:
        self.sections_popover.hide()

    def _on_sections_toggled(self, checked: bool) -> None:
        if checked:
            self.open_sections()
        else:
            self.sections_popover.hide()

    def _on_sections_closed(self) -> None:
        self.sections_button.setChecked(False)

    def _on_section_row(self, index: int) -> None:
        self.sections_popover.hide()
        self.sectionClicked.emit(index)

    def set_steps(self, steps: Sequence[tuple[str, str]]) -> None:
        """Section chips above the transcript: as many as fit, always with the active one."""
        self._steps = list(steps)
        self._fit_steps()

    def _fit_steps(self) -> None:
        steps = list(self._steps)
        room = self.transcript_panel.steps.width()
        states = [state for _, state in steps]
        # Keep the active chip; with none (finished), the last one that was read.
        if hud.STEP_ACTIVE in states:
            active = states.index(hud.STEP_ACTIVE)
        else:
            active = max((i for i, state in enumerate(states) if state == hud.STEP_DONE), default=0)
        while len(steps) > 1:
            self._step_meter.set_steps(steps)
            if self._step_meter.sizeHint().width() <= room:
                break
            if active > len(steps) - 1 - active:   # drop the end farther from the active chip
                steps.pop(0)
                active -= 1
            else:
                steps.pop()
        if steps != self.transcript_panel.steps.steps():
            self.transcript_panel.steps.set_steps(steps)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt override
        if watched is self.transcript_panel.steps and event.type() == QEvent.Type.Resize:
            self._fit_steps()
        elif watched is self.transcript_panel.strip and event.type() == QEvent.Type.Resize:
            self._fit_caption()
        return super().eventFilter(watched, event)

    def _fit_caption(self) -> None:
        """The strip's caption in full, or "CONVERSATION" alone where it does not fit."""
        strip = self.transcript_panel.strip
        margins = strip.layout().contentsMargins()
        spacing = strip.layout().spacing()
        tag = self.transcript_panel.live
        full, short = STRIP_CAPTION, STRIP_CAPTION_SHORT
        room = (strip.width() - margins.left() - margins.right() - tag.sizeHint().width() - spacing)
        metrics = QFontMetricsF(self.strip_caption.font())
        text = full if metrics.horizontalAdvance(full) + 2 <= room else short
        if self.strip_caption.text() != text:
            self.strip_caption.setText(text)

    def set_pending(self, pending: int, total: int) -> None:
        """Pending proposals: the queue's count badge, the STATUS bar, the Dock's amber count, Home's chip
        and the orb's needs you."""
        self.approvals_queue.set_count(pending)
        self.briefing_stage.set_proposals(pending)
        self.approvals_bar.set_value(str(pending), pending / total if total else 0.0)
        self._pending = max(0, int(pending))
        self.dock.set_approvals(self._pending + self._desktop_waiting)
        self._sync_chip()
        self._sync_look()                       # ... and the desktop HUD's "N need your OK" (glanceChanged)

    def pending_count(self) -> int:
        """Proposals waiting for the owner's OK (``set_pending``; with ``set_desktop_waiting``'s cards: the Dock's
        amber count, Home's chip)."""
        return self._pending

    def set_desktop_waiting(self, count: int) -> None:
        """p2r-5: the NEEDS YOUR OK cards waiting on the desktop HUD (desktop_ui.waitingChanged) count with the
        proposals in Home's "N need your OK" chip and the Dock's amber Approvals count - the same total as the HUD's
        chip (which adds them to ``pending_count`` itself)."""
        count = max(0, int(count))
        if count == self._desktop_waiting:
            return
        self._desktop_waiting = count
        self.dock.set_approvals(self._pending + count)
        self._sync_chip()

    # ---- approval cards ------------------------------------------------------

    def clear_action_cards(self) -> None:
        self.approvals.clear()

    def add_action_card(self, action_id: str, kind: str, title: str, detail: str,
                        actionable: bool, **options: Any) -> hud.ActionCard:
        """A NEEDS YOUR OK card; ``options`` are ActionCard's keyword arguments
        (approve_text, body, title_lines, open_text, copy_text, edit_text, sign_in_text,
        check_line)."""
        card = hud.ActionCard(action_id, kind, title, detail, actionable=actionable, **options)
        card.approveClicked.connect(self.approveClicked)
        card.denyClicked.connect(self.denyClicked)
        card.lockedClicked.connect(self.lockedClicked)
        card.openClicked.connect(self.openLink)
        card.sourceClicked.connect(self.openSource)
        card.copyClicked.connect(self.copyText)
        card.undoClicked.connect(self.undoAction)
        card.editClicked.connect(self.editAction)
        card.signInClicked.connect(self.signInAccount)
        card.tickToggled.connect(self.recipientTicked)
        return self.approvals.add_card(card)

    def action_card(self, action_id: str) -> hud.ActionCard | None:
        return self.approvals.card(action_id)

    # ---- panel content ------------------------------------------------------

    def show_message(self, text: str, is_error: bool = False) -> None:
        """Replace the panel with one line (loading text or an error); the Briefing screen shows it in place
        of its ready line."""
        self._has_script = False
        self.briefing_stage.set_message(text, is_error)
        self._sync_briefing_phase()
        self._block_numbers = {}
        self._current = (-1, -1)
        self.text.set_row(-1)
        self.text.setExtraSelections([])
        document = self.text.document()
        document.clear()
        char_format = QTextCharFormat()
        char_format.setFont(self._style.body)
        char_format.setForeground(QColor(hud.AMBER if is_error else hud.TEXT_SOFT))
        block_format = QTextBlockFormat()
        block_format.setLineHeight(self._style.body_line, _PROPORTIONAL)
        cursor = QTextCursor(document)
        cursor.setBlockFormat(block_format)
        cursor.insertText(text, char_format)

    def set_script(self, script: Script, include_ignored: bool) -> None:
        """Render one text block per script item; keeps the scroll position and highlight. The Briefing
        screen's ready view gets its readout (sections, about how many minutes)."""
        self._has_script = True
        words = sum(len(item.spoken.split()) for index in script.section_indices(include_ignored)
                    for item in script.sections[index].items)
        self._minutes = briefing_view.estimate_minutes(words)
        self.briefing_stage.set_summary(briefing_view.summary_text(len(script.sections), self._minutes))
        self._sync_briefing_phase()
        bar = self.text.verticalScrollBar()
        scroll = bar.value()
        document = self.text.document()
        document.clear()
        cursor = QTextCursor(document)
        self._block_numbers = {}
        for section_index, section in enumerate(script.sections):
            dim = section.ignored and not include_ignored
            amber = section.key == ACTIONS_KEY
            for item_index, item in enumerate(section.items):
                first = not self._block_numbers
                block_format, char_format, text = _item_format(item, dim, first, self._style, amber)
                if first:
                    cursor.setBlockFormat(block_format)
                    cursor.setBlockCharFormat(char_format)
                else:
                    cursor.insertBlock(block_format, char_format)
                _insert_item_text(cursor, item, text, char_format, dim)
                self._block_numbers[(section_index, item_index)] = cursor.blockNumber()
        # The browser's own cursor is left at the end by the inserts, and showing the
        # panel scrolls to it. Move it to the start first: setTextCursor scrolls too,
        # so the saved position (kept when re-rendering) is restored after it.
        self.text.setTextCursor(QTextCursor(document))
        bar.setValue(scroll)
        self._apply_highlight(scroll_to=False)

    # ---- highlight and auto-scroll -----------------------------------------

    def highlight(self, section_index: int, item_index: int) -> None:
        """Highlight the spoken item; (-1, -1) clears the highlight."""
        self._current = (section_index, item_index)
        self._apply_highlight(scroll_to=True)

    def highlighted_block(self) -> int:
        """Block number of the agenda-row highlight (-1 when none)."""
        return self.text.row()

    def _apply_highlight(self, *, scroll_to: bool) -> None:
        number = self._block_numbers.get(self._current)
        block = self.text.document().findBlockByNumber(number) if number is not None else None
        if block is None or not block.isValid() or not block.text():
            self.text.set_row(-1)
            self.text.setExtraSelections([])
            return
        self.text.document().documentLayout().blockBoundingRect(block)   # make sure it is laid out
        self.text.setExtraSelections(_highlight_selections(block))
        self.text.set_row(number)
        if scroll_to:
            self._auto_scroll(block)

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        self.dock.set_labelled(event.size().width() >= DOCK_LABELS_FROM)
        self._apply_tier(event.size().width())
        self._fit_short(self._screens_height(event.size().height()))
        self._apply_highlight(scroll_to=False)   # line wrapping changed
        if self._desk is not None:
            self._desk.set_folded_dock(event.size().width() < DOCK_LABELS_FROM)
        QTimer.singleShot(0, self._place_drawers)

    def _place_drawers(self) -> None:
        if shiboken6.isValid(self):
            self.transcript_drawer.place()
            self.day_drawer.place()
            if self.board_drawer is not None:
                self.board_drawer.place()
            if self._board_on and self._board_view is not None:
                self._place_board_view()        # the desk's column, or the drawer under a 360 px frames area
                self._sync_desk(fly=False)

    def showEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        self._apply_highlight(scroll_to=True)    # an item highlighted while hidden comes into view
        self.refresh_quiet()
        self._sync_quiet_timer()
        self.sync_presence()

    def hideEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().hideEvent(event)
        self.sections_popover.hide()
        self._sync_quiet_timer()
        self.startup.note_shown(self._hud_present)     # hidden for the desktop HUD: still present

    def keyPressEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        board_open = self.board_drawer is not None and self.board_drawer.is_open()
        if event.key() == Qt.Key.Key_Escape and (self.transcript_drawer.is_open() or self.day_drawer.is_open()
                                                 or board_open):
            event.accept()
            self.transcript_drawer.close_drawer()
            self.day_drawer.close_drawer()
            if self.board_drawer is not None:
                self.board_drawer.close_drawer()
            return
        if (self._canvas and event.key() == Qt.Key.Key_Escape and event.modifiers() == Qt.KeyboardModifier.NoModifier
                and (self._screen != SCREEN_HOME or self._moment)):
            event.accept()                       # the canvas: Esc on a screen opened over it goes back to it
            self.go_home()
            return
        if self._canvas and event.key() == Qt.Key.Key_Escape and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            leave = getattr(self.window(), "leave_fullscreen", None)
            if callable(leave) and leave():      # part 5B: on the canvas itself, Esc leaves full screen
                event.accept()
                return
        super().keyPressEvent(event)

    def _auto_scroll(self, block: QTextBlock) -> None:
        if time.monotonic() - self._user_scrolled_at < _MANUAL_SCROLL_HOLD_S:
            return
        bar = self.text.verticalScrollBar()
        top = self.text.document().documentLayout().blockBoundingRect(block).top()
        target = int(top - self.text.viewport().height() * _SCROLL_ANCHOR)
        target = max(bar.minimum(), min(bar.maximum(), target))
        if abs(target - bar.value()) < 4:
            return
        self._scroll_animation.stop()
        self._scroll_animation.setStartValue(bar.value())
        self._scroll_animation.setEndValue(target)
        self._scroll_animation.start()

    def _on_user_scroll(self, _action: int) -> None:
        # actionTriggered fires for wheel, drag, clicks and keys, never for setValue().
        self._user_scrolled_at = time.monotonic()
        self._scroll_animation.stop()


def _holds_focus(widget: QWidget) -> bool:
    """The keyboard focus is on ``widget`` or inside it."""
    focus = QApplication.focusWidget()
    return focus is not None and (focus is widget or widget.isAncestorOf(focus))


def _retain_size(widget: QWidget) -> None:
    """A hidden ``widget`` keeps its room (a row that comes and goes never moves the rest)."""
    policy = widget.sizePolicy()
    policy.setRetainSizeWhenHidden(True)
    widget.setSizePolicy(policy)


def _item_format(item: ScriptItem, dim: bool, first: bool, style: _TranscriptStyle,
                 amber: bool) -> tuple[QTextBlockFormat, QTextCharFormat, str]:
    """Block format, character format and text for one script item."""
    block_format = QTextBlockFormat()
    block_format.setLineHeight(style.body_line, _PROPORTIONAL)
    block_format.setBottomMargin(_ROW_GAP_PX)
    char_format = QTextCharFormat()
    char_format.setFont(style.body)
    text = item.display
    if not text:   # a pause: a small visual gap, never a text line
        block_format.setLineHeight(_PAUSE_GAP_PX, _FIXED_HEIGHT)
        block_format.setBottomMargin(0)
        return block_format, char_format, ""
    color = _ITEM_COLORS.get(item.kind, hud.TEXT_BODY)
    if item.kind == ITEM_HEADING:
        char_format.setFont(style.heading)
        block_format.setLineHeight(style.heading_line, _PROPORTIONAL)
        block_format.setTopMargin(0 if first else _HEADING_TOP_PX)
        block_format.setBottomMargin(6)
        color = hud.AMBER if amber else hud.ACCENT
        text += _NOT_READ_SUFFIX if dim else ""
    elif item.kind == ITEM_SUBHEADING:
        char_format.setFont(style.subheading)
        block_format.setTopMargin(6)
        block_format.setIndent(item.depth)
    elif item.kind == ITEM_ENTRY:
        block_format.setIndent(item.depth + 1)
        text = _entry_text(text)
        _hang_first_line(block_format, text, style.body_metrics)
    else:
        block_format.setIndent(item.depth)
    char_format.setForeground(QColor(hud.TEXT_DIM if dim else color))
    return block_format, char_format, text


def _insert_item_text(cursor: QTextCursor, item: ScriptItem, text: str, char_format: QTextCharFormat,
                      dim: bool) -> None:
    """Insert ``text``; a list entry's bullet is drawn in a quiet accent."""
    if item.kind == ITEM_ENTRY and text.startswith(_BULLET):
        bullet_format = QTextCharFormat(char_format)
        bullet_format.setForeground(hud.rgba(hud.TEXT_DIM if dim else hud.ACCENT, 0.7))
        cursor.insertText(_BULLET, bullet_format)
        cursor.insertText(text[len(_BULLET):], char_format)
    else:
        cursor.insertText(text, char_format)


def _entry_text(display: str) -> str:
    return display if _LIST_PREFIX_RE.match(display) else _BULLET + display


def _hang_first_line(block_format: QTextBlockFormat, text: str, metrics: QFontMetricsF) -> None:
    """Wrapped lines of a list entry line up with its text, not with its bullet or number."""
    match = _LIST_PREFIX_RE.match(text)
    prefix = match.group(0) if match else _BULLET
    width = metrics.horizontalAdvance(prefix)
    block_format.setLeftMargin(width)
    block_format.setTextIndent(-width)


def _highlight_selections(block: QTextBlock) -> list[QTextEdit.ExtraSelection]:
    """Brighter text for the whole highlighted block (the row itself is painted by _Transcript)."""
    cursor = QTextCursor(block)
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
    char_format = QTextCharFormat()
    char_format.setForeground(QColor(hud.TEXT_BRIGHT))
    selection = QTextEdit.ExtraSelection()
    selection.cursor = cursor
    selection.format = char_format
    return [selection]


# --------------------------------------------------------------------------
# Window
# --------------------------------------------------------------------------

PROMPT_SIZE = QSize(600, 300)   # wide enough for the header's clock, chips, minimize and close
ASK_CHIP = "claude"             # Ask Jarvis's header chip ([ask] enabled only)
READING_ONLY_CHIPS = (ASK_CHIP,)   # hidden on the prompt (no room in 600 px)
READING_SIZE = QSize(1120, 700)
READING_MIN_SIZE = QSize(900, 600)
SCREEN_MARGIN = 24
_PROMPT_MARGINS = (10, 4, 10, 10)
_READING_MARGINS = (6, 4, 6, 6)     # the hologram: the Dock near the edge; 6 px stay the resize grab zone
_WM_SETTINGCHANGE = 0x001A          # Windows: "Show animations in Windows" (reduced motion) may have changed
_WM_DPICHANGED = 0x02E0             # Windows: the window's scaling changed (another screen, a Remote Desktop reconnect)
REFIT_DELAY_MS = 700                # a screen change settles (several messages come together) before the window re-fits
MAIN_WINDOW_TITLE = "Jarvis"                  # the taskbar button, Alt+Tab and the window's accessible name
HEADER_SUBTITLE = f"assistant {DOT} desktop"  # next to the JARVIS wordmark (the LIVE pop-out has its own)


class _PageSwitch(QWidget):
    """Shows one page at a time and sizes to that page only.

    Not a QStackedWidget: its layout reports the largest minimum and
    height-for-width of ALL pages, so the hidden reading view (whose wrapped
    text grows tall at the prompt's width) would prop the fixed-size prompt
    window open. Real Windows applies height-for-width to top-level windows
    (offscreen tests never do), which left the prompt 668 px tall with its
    buttons cut off. A hidden widget takes no part in layout, so hiding the
    other pages keeps every size hint to the current page.
    """

    currentChanged = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self._pages: list[QWidget] = []
        self._current: QWidget | None = None

    def addWidget(self, page: QWidget) -> None:  # noqa: N802 - mirrors QStackedWidget
        self._layout.addWidget(page)
        self._pages.append(page)
        if self._current is None:
            self._current = page
        else:
            page.hide()

    def currentWidget(self) -> QWidget | None:  # noqa: N802 - mirrors QStackedWidget
        return self._current

    def widget(self, index: int) -> QWidget | None:
        return self._pages[index] if 0 <= index < len(self._pages) else None

    def setCurrentWidget(self, page: QWidget) -> None:  # noqa: N802 - mirrors QStackedWidget
        changed = page is not self._current
        for other in self._pages:
            if other is not page:
                other.hide()
        self._current = page
        page.show()
        self.updateGeometry()
        if changed:
            self.currentChanged.emit(self._pages.index(page))


class BriefingWindow(hud.HudWindowFrame):
    """Frameless, always-on-top HUD window holding the prompt and reading views.

    The header bar is the title bar (drag to move); its close button and
    Alt+F4 go through ``closeRequested`` so the controller decides what
    closing means. Its minimize button minimizes the window to its taskbar
    button; ``visibilityChanged`` tells the controller.

    The reading view (the hologram, round 1) brings its own header (``reading.header``); the frame's
    ``header`` then stays hidden but keeps working (its speaker button carries the mute, Ctrl+M and
    ``muteToggled``; its chips the service states). The window paints the hologram ground there
    (``ground``, a holo.GroundCache the hero orb paints its slice of), and reads the Windows
    animation setting again on WM_SETTINGCHANGE (holo.refresh_reduced_motion).

    The canvas (PLAN-canvas part 1; ``reading.canvasChanged``): in canvas mode the window is an ordinary one - not
    always on top (a maximised window that stayed on top would cover every other app) - and the first time the
    reading view shows it opens maximised (the app remembers no size between starts; within a session it keeps what
    the owner made of it). F11 toggles full screen (``toggle_fullscreen``), ``toggle_maximized`` the page's
    maximise button, ``start_drag`` its wordmark. Maximised or full screen the frame has no margins and no cut
    corners; restored it has them again, and resizes down to READING_MIN_SIZE as before.

    The window brief: in canvas mode on real Windows the window is an ordinary Windows window with its caption hidden
    (window_chrome.NativeChrome: ``_sync_chrome`` sets the styles, ``nativeEvent`` hands it Windows' messages,
    ``chrome_hit`` says what each point is - the edges, the page's top band as the caption but for its controls, the
    page's maximise button as Windows' own -, ``set_page_chrome`` takes the page's report, ``maxHoverChanged`` lights
    the page's maximise button). Off Windows, under the tests' offscreen platform and with the canvas off, nothing of it
    runs.
    """

    closeRequested = Signal()
    visibilityChanged = Signal()   # shown, hidden, minimized or restored
    activeChanged = Signal(bool)   # the window became the active window (True) or stopped being it
    maxHoverChanged = Signal(bool)     # the window brief: the pointer is on Windows' own maximise button (the page's)

    def __init__(self, short_minutes: int, long_minutes: int) -> None:
        super().__init__(margins=_PROMPT_MARGINS)
        self.setObjectName("BriefingWindow")
        self.setWindowTitle(MAIN_WINDOW_TITLE)
        self.setWindowIcon(app_icon())
        assert self.header is not None
        self.header.set_subtitle(HEADER_SUBTITLE)
        for name in ("notion", "voice", "calendar"):
            self.header.set_service(name, hud.STATUS_OFF)
        self.prompt = PromptView(short_minutes, long_minutes)
        self.reading = ReadingView()
        # REC over the prompt view too ("Hear it now?" while a meeting records): the frame header's own.
        self.frame_rec = meetings_view.RecBadge()
        self.header.add_rec_badge(self.frame_rec)
        self.reading.add_rec_badge(self.frame_rec)
        from .wake_ui import WakeBadge

        self.frame_wake = WakeBadge()                    # HEY JARVIS over the prompt view too ("Hey Jarvis" on)
        self.header.add_rec_badge(self.frame_wake, wins_room=False)    # the service chips stay beside it
        self.reading.add_wake_badge(self.frame_wake)
        self.ground = holo.GroundCache()
        self.reading.hero.set_ground(orb_mod.ground_painter(self.ground))
        self.reading.briefing_orb.set_ground(orb_mod.ground_painter(self.ground))
        self.reading.set_ground_painter(orb_mod.ground_painter(self.ground))     # the desk's ring (made at first use)
        self.reading.transition.set_ground(orb_mod.ground_painter(self.ground))
        self.visibilityChanged.connect(self.reading.sync_presence)   # minimised / restored: the start-up's clock
        holo_header = self.reading.header
        holo_header.muteClicked.connect(self._on_holo_mute)
        holo_header.minimizeClicked.connect(self.showMinimized)
        holo_header.closeClicked.connect(self.close)
        self._stack = _PageSwitch()
        self._stack.addWidget(self.prompt)
        self._stack.addWidget(self.reading)
        self.body_layout.addWidget(self._stack)
        self.set_glow_anchor(self.prompt.orb)
        self._speaker_available = False   # [assistant] speak: the header's speaker button (assistant screen)
        mute = QShortcut(QKeySequence("Ctrl+M"), self)
        mute.setContext(Qt.ShortcutContext.WindowShortcut)
        mute.setAutoRepeat(False)
        mute.activated.connect(self._on_mute_shortcut)
        # The canvas (PLAN-canvas part 1): the window follows canvas mode; F11 is full screen while it is on.
        self._frame_cut = self._cut           # the frame's cut corners (none while maximised or full screen)
        self._canvas_sized = False            # the canvas window was opened maximised once (then the owner's size holds)
        self._before_full = Qt.WindowState.WindowNoState    # what F11 goes back to
        self._full_shortcut = QShortcut(QKeySequence(Qt.Key.Key_F11), self)
        self._full_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._full_shortcut.setAutoRepeat(False)
        self._full_shortcut.setEnabled(False)
        self._full_shortcut.activated.connect(self.toggle_fullscreen)
        self.reading.canvasChanged.connect(self._on_canvas)
        # The window brief: in canvas mode on real Windows the window behaves as any Windows window (window_chrome).
        self._chrome = window_chrome.NativeChrome(self)
        self._page_chrome: Any = None         # the page's top band (board.protocol "chrome"), for Windows' hit-test
        # The window is drawn solid (window_chrome.solid_ex_style): layered, it showed nothing in Remote Desktop and
        # at the PC after a graphics driver reset. A shown window looks again now and then: a fade or a flag change
        # makes Qt layer it again (a fade keeps its layer at the PC until it is whole).
        self._solid_timer = QTimer(self)
        self._solid_timer.setInterval(window_chrome.REMOTE_CHECK_MS)
        self._solid_timer.timeout.connect(self._keep_solid)
        self._solid_logged = False
        # A screen change (a Remote Desktop reconnect at another size or scaling, a monitor added or taken away, a new
        # resolution): the window lays itself out for the screen it is on now (``refit``), once things have settled.
        self._refit_timer = QTimer(self)
        self._refit_timer.setSingleShot(True)
        self._refit_timer.setInterval(REFIT_DELAY_MS)
        self._refit_timer.timeout.connect(self.refit)
        self._screens_watched = False
        self._watched_screens: list[Any] = []   # the screens whose size and scaling this window watches
        self.refits = 0                        # how many times the window re-fitted (the tests read it)
        self._session_watched = False          # Windows was asked for session changes (Remote Desktop, lock, unlock)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override
        event.ignore()   # the controller decides what closing means
        self.closeRequested.emit()

    def showEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        handle = self.windowHandle()
        if handle is not None:
            orb_mod.watch_input(handle)    # the owner's keys and mouse here end the orbs' deep idle
        self._watch_screens(handle)
        self._sync_chrome()                   # (a flag change made Qt set its own style again)
        self._keep_solid()
        if _native_windows():
            self._solid_timer.start()
            if not self._session_watched:
                self._session_watched = self._chrome.watch_session(int(self.winId()))
        self.visibilityChanged.emit()

    def hideEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().hideEvent(event)
        self._solid_timer.stop()
        self.visibilityChanged.emit()

    def _keep_solid(self) -> None:
        """The window is drawn solid (window_chrome.solid_ex_style): layered, it showed nothing in a Remote Desktop
        session and at the PC after a graphics driver reset. A fade (opacity under 1) keeps its layer at the PC. On
        real Windows only, while it is shown."""
        if (not _native_windows() or not self.isVisible()
                or not self.testAttribute(Qt.WidgetAttribute.WA_WState_Created)):
            return
        try:
            if (self._chrome.keep_solid(int(self.winId()), fading=self.windowOpacity() < 1.0)
                    and not self._solid_logged):
                self._solid_logged = True
                logger.info("Window: drawn solid")
        except Exception as exc:  # noqa: BLE001 - the window stays as Qt has it
            logger.debug("Window: not drawn solid (%s)", type(exc).__name__)

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802 - Qt override
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._sync_frame()                # maximised or full screen: no margins, no cut corners
            self._sync_chrome()               # out of full screen: Windows' own behaviour again
            self._keep_solid()
            self.visibilityChanged.emit()
        elif event.type() == QEvent.Type.ActivationChange:
            if self.isActiveWindow():
                orb_mod.note_activity()       # a window activation ends deep idle
                holo.refresh_reduced_motion() # the animation setting again (one call; it emits only on a real change)
            self.activeChanged.emit(self.isActiveWindow())

    def nativeEvent(self, event_type: Any, message: Any) -> Any:  # noqa: N802 - Qt override
        """WM_SETTINGCHANGE: Windows' animation setting may have changed (reduced motion, spec 12.9). The window brief:
        in canvas mode Windows' window messages are answered by window_chrome.NativeChrome."""
        try:
            if bytes(event_type) == b"windows_generic_MSG" and _native_windows():
                from ctypes import wintypes

                msg = wintypes.MSG.from_address(int(message))
                if msg.message == _WM_SETTINGCHANGE:
                    QTimer.singleShot(0, holo.refresh_reduced_motion)
                elif msg.message in (window_chrome.WM_DISPLAYCHANGE, window_chrome.WM_WTSSESSION_CHANGE):
                    QTimer.singleShot(0, self._keep_solid)   # Remote Desktop may have just connected
                    if msg.message == window_chrome.WM_WTSSESSION_CHANGE:
                        QTimer.singleShot(0, holo.refresh_reduced_motion)   # ... and its animation setting differs
                    self.screen_changed()
                elif msg.message == _WM_DPICHANGED:
                    self.screen_changed()
                answer = self._chrome.handle(msg)
                if answer is not None:
                    return answer
        except Exception:  # noqa: BLE001 - a message this cannot read changes nothing
            pass
        return super().nativeEvent(event_type, message)

    # ---- a screen change: the window re-fits the screen it is on now ---------------------------------------------------

    def _watch_screens(self, handle: Any) -> None:
        """Qt's own word that the screens changed (once per window): screens added or taken away, the primary one, the
        window going to another screen, a screen's size or scaling. Windows' WM_DISPLAYCHANGE and WM_DPICHANGED come
        through ``nativeEvent``."""
        if self._screens_watched:
            return
        app = QGuiApplication.instance()
        if app is None:
            return
        self._screens_watched = True
        for signal in (app.screenAdded, app.screenRemoved, app.primaryScreenChanged):
            signal.connect(self._on_screens)
        if handle is not None:
            handle.screenChanged.connect(self._on_screens)
        self._on_screens()
        self._refit_timer.stop()          # watching starts: nothing changed yet

    def _on_screens(self, *_args: Any) -> None:
        """A screen came, went or changed: watch every screen's size and scaling, then re-fit."""
        app = QGuiApplication.instance()
        if app is None:
            return
        for screen in app.screens():
            if any(screen is seen for seen in self._watched_screens):
                continue
            self._watched_screens.append(screen)
            screen.destroyed.connect(self._forget_screens)
            screen.geometryChanged.connect(self.screen_changed)
            screen.availableGeometryChanged.connect(self.screen_changed)
            screen.logicalDotsPerInchChanged.connect(self.screen_changed)
        self.screen_changed()

    def _forget_screens(self, *_args: Any) -> None:
        """A screen went away: keep only the ones Qt still has."""
        app = QGuiApplication.instance()
        alive = app.screens() if app is not None else []
        self._watched_screens = [screen for screen in self._watched_screens if any(screen is now for now in alive)]

    def screen_changed(self, *_args: Any) -> None:
        """Something about the screens changed: re-fit once it settles (REFIT_DELAY_MS after the last change)."""
        if self.isVisible():
            self._refit_timer.start()

    def refit(self) -> bool:
        """Lay the window out again for the screen it is on now (the walkthrough of 2026-11-28: after a Remote Desktop
        reconnect at another size the window kept the old layout - the top bar cut off, the Ask bar and the orb below
        the screen - until it was restored and maximised again). Maximised or full screen: out of it and back in, which
        makes Windows and Qt size it afresh. Its own size: moved and shrunk into the screen's free area where it no
        longer fits. False when there was nothing to do (hidden or minimised)."""
        if not self.isVisible() or self.isMinimized():
            return False
        screen = self.screen()
        state = self.windowState()
        if state & Qt.WindowState.WindowFullScreen:
            word = "full screen"
            self.setWindowState(state & ~Qt.WindowState.WindowFullScreen)
            self.setWindowState(state)
        elif state & Qt.WindowState.WindowMaximized:
            word = "maximised"
            self.setWindowState(state & ~Qt.WindowState.WindowMaximized)
            self.setWindowState(state)
        else:
            word = "own size"
            if screen is not None:
                area = screen.availableGeometry()
                frame = self.frameGeometry()
                width = min(frame.width(), area.width())
                height = min(frame.height(), area.height())
                left = min(max(frame.left(), area.left()), area.right() + 1 - width)
                top = min(max(frame.top(), area.top()), area.bottom() + 1 - height)
                if (left, top, width, height) != (frame.left(), frame.top(), frame.width(), frame.height()):
                    self.resize(max(1, self.width() - (frame.width() - width)),
                                max(1, self.height() - (frame.height() - height)))
                    self.move(left, top)
        self.refits += 1
        logger.info("Window: re-fitted to the screen after a screen change (%s)", word)
        return True

    # ---- the window brief: Windows' own window behaviour in canvas mode (window_chrome) ------------------------------

    def _sync_chrome(self) -> None:
        """The window has an ordinary Windows window's styles exactly while the canvas is what it shows (on real
        Windows only; full screen: Qt holds the style and gives it back after)."""
        if not _native_windows() or not self.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
            return
        try:
            full = bool(self.windowState() & Qt.WindowState.WindowFullScreen)
            self._chrome.sync(int(self.winId()), self.canvas_window(), apply=not full)
        except Exception as exc:  # noqa: BLE001 - the window stays as Qt has it
            logger.debug("Window: the native frame was not set (%s)", type(exc).__name__)

    def native_chrome(self) -> Any:
        """window_chrome.NativeChrome of this window (its wish and its answers)."""
        return self._chrome

    def set_page_chrome(self, report: Any) -> None:
        """The page's top band as it reported it (board.protocol's "chrome" Request): Windows' hit-test reads it."""
        self._page_chrome = report

    def chrome_hit(self, pos: QPointF) -> int:
        """What the point ``pos`` (this window's px) is for Windows (window_chrome.hit_test): the edges while the window
        is resizable and not maximised; on Home's canvas, the page's top band as the caption but for its own controls,
        and its maximise button as Windows' own; on another screen, its header's empty part as the caption."""
        child = self.childAt(pos.toPoint())
        band = None
        header = False
        reading = self.reading
        if self.canvas_window() and child is not None:
            board = reading.board_view()
            if board is not None and board.isVisible() and reading.canvas_shown() \
                    and (child is board or board.isAncestorOf(child)):
                origin = QPointF(board.mapTo(self, QPoint(0, 0)))
                band = window_chrome.band_from(self._page_chrome, origin, board.width())
            elif child is reading.header and reading.header.isVisible():
                header = True
        edges = bool(self._resizable) and not self._filled()
        return window_chrome.hit_test(pos, QSizeF(self.size()), edges=edges, band=band, header=header)

    def set_max_hover(self, hover: bool) -> None:
        self.maxHoverChanged.emit(bool(hover))

    def call_soon(self, fn: Callable[[], Any]) -> None:
        QTimer.singleShot(0, self, fn)

    def _render_ground(self, dpr: float, center: QPointF | None) -> QPixmap:
        """The hologram ground behind the reading view (void, the triangle grid, the vignette), the
        same pixels the hero orb paints under itself; the prompt keeps the HUD ground."""
        if not self.is_reading_view():
            return super()._render_ground(dpr, center)
        size = self.size()
        image = QImage(max(1, round(size.width() * dpr)), max(1, round(size.height() * dpr)),
                       QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(dpr)
        image.fill(Qt.GlobalColor.transparent)
        rect = QRectF(0, 0, size.width(), size.height())
        painter = QPainter(image)
        try:
            painter.drawPixmap(rect, self.ground.pixmap(size, dpr), QRectF(0, 0, size.width() * dpr,
                                                                         size.height() * dpr))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            outline = hud.chamfer_path(rect, self._cut, self._corners)
            outside = QPainterPath()
            outside.addRect(rect)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillPath(outside.subtracted(outline), QColor(0, 0, 0, 255))
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.setPen(QPen(holo.LINE, 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(hud.chamfer_path(rect.adjusted(0.5, 0.5, -0.5, -0.5), self._cut, self._corners))
        finally:
            painter.end()
        return QPixmap.fromImage(image)

    def event(self, event: QEvent) -> bool:
        # A Tab-focused button keeps Space (pressed, then clicked on release, as
        # everywhere else) and a text field types it (Ask Jarvis's bar, even while
        # it is read only); the reading view's Space shortcut only acts when
        # neither has focus.
        if (event.type() == QEvent.Type.ShortcutOverride and event.key() == Qt.Key.Key_Space
                and event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier)
                and _keeps_space(self.focusWidget())):
            event.accept()
            return True
        return super().event(event)

    def is_reading_view(self) -> bool:
        return self._stack.currentWidget() is self.reading

    # ---- the canvas's window (PLAN-canvas part 1) ---------------------------------------------------------------

    def _on_canvas(self, on: bool) -> None:
        """Canvas mode went on: an ordinary window (never always on top), F11 for full screen. Off (the page could
        not start, or stopped for good): out of full screen and maximised - the old look has no way back from either -
        at the old look's own size (canvas part 5B, the integration review's 1)."""
        self._full_shortcut.setEnabled(bool(on))
        if not on and self._filled():
            self.setWindowState(self.windowState() & ~(Qt.WindowState.WindowMaximized
                                                       | Qt.WindowState.WindowFullScreen))
            self._before_full = Qt.WindowState.WindowNoState
            if self.is_reading_view():
                room = self._screen_room()
                minimum = READING_MIN_SIZE.boundedTo(room)
                self._apply_size(READING_SIZE.boundedTo(room).expandedTo(minimum), minimum)
        if on and bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint):
            shown = self.isVisible()
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)
            if shown:
                self.show()                   # (changing a flag hides a window; the app turns the canvas on before it shows)
        self._sync_frame()
        self._sync_chrome()

    def canvas_window(self) -> bool:
        """The reading view shows in canvas mode: the window may be maximised and full screen."""
        return self.is_reading_view() and self.reading.canvas_on()

    def _filled(self) -> bool:
        return bool(self.windowState() & (Qt.WindowState.WindowMaximized | Qt.WindowState.WindowFullScreen))

    def _sync_frame(self) -> None:
        """The frame around the reading view: its margins (the resize grab zone) and cut corners while it is a
        window on the desktop; none while it fills the screen."""
        if not self.is_reading_view():
            return
        filled = self._filled()
        margins = (0, 0, 0, 0) if filled else _READING_MARGINS
        cut = 0 if filled else self._frame_cut
        current = self.layout().contentsMargins()
        if (current.left(), current.top(), current.right(), current.bottom()) != margins or cut != self._cut:
            self.layout().setContentsMargins(*margins)
            self._cut = cut
            self._cache = None
            self.update()

    def toggle_fullscreen(self) -> None:
        """F11 (canvas mode): full screen, and back to what the window was (maximised or its own size)."""
        if not self.canvas_window():
            return
        state = self.windowState()
        if state & Qt.WindowState.WindowFullScreen:
            self.setWindowState((state & ~Qt.WindowState.WindowFullScreen) | self._before_full)
        else:
            self._before_full = state & Qt.WindowState.WindowMaximized
            self.setWindowState((state & ~Qt.WindowState.WindowMaximized) | Qt.WindowState.WindowFullScreen)

    def leave_fullscreen(self) -> bool:
        """Esc on the canvas (part 5B, the walk's 11): out of full screen, back to what the window was before F11. False
        when it was not full screen (Esc then does what it did)."""
        state = self.windowState()
        if not self.canvas_window() or not state & Qt.WindowState.WindowFullScreen:
            return False
        self.setWindowState((state & ~Qt.WindowState.WindowFullScreen) | self._before_full)
        return True

    def toggle_maximized(self) -> None:
        """The page's maximise button (canvas mode): maximised, or the window's own size again (out of full screen
        first)."""
        if not self.canvas_window():
            return
        state = self.windowState()
        if state & Qt.WindowState.WindowFullScreen:
            self.setWindowState((state & ~Qt.WindowState.WindowFullScreen) | Qt.WindowState.WindowMaximized)
        elif state & Qt.WindowState.WindowMaximized:
            self.setWindowState(state & ~Qt.WindowState.WindowMaximized)
        else:
            self.setWindowState(state | Qt.WindowState.WindowMaximized)

    def start_drag(self) -> bool:
        """The page's wordmark was pressed (canvas mode): the system moves the window with the pointer, while it is
        not filling the screen. False when it does not."""
        if not self.canvas_window() or self._filled():
            return False
        handle = self.windowHandle()
        try:
            return bool(handle is not None and handle.startSystemMove())
        except Exception:  # noqa: BLE001 - no move rather than an error
            return False

    def set_hour24(self, hour24: bool) -> None:
        """The header clock and the activity times: "13:05" (True) or "1:05 PM" (False)."""
        assert self.header is not None
        self.header.set_hour24(hour24)
        self.reading.header.set_hour24(hour24)
        self.reading.activity.set_hour24(hour24)
        self.reading.conversation.set_hour24(hour24)
        self.reading.live_log.set_hour24(hour24)

    # ---- views and sizes ------------------------------------------------------

    def set_clock(self, now: Callable[[], datetime]) -> None:
        """Both headers' clocks (the prompt's and the hologram's) read ``now``."""
        assert self.header is not None
        self.header.set_clock(now)
        self.reading.header.set_clock(now)

    def set_muted(self, muted: bool) -> None:
        """Jarvis's own voice is muted: the speaker button, the hologram's mute button and MUTED."""
        assert self.header is not None
        self.header.set_muted(muted)
        self.reading.set_muted_look(muted)

    def _on_holo_mute(self) -> None:
        """The hologram header's mute button works the frame header's speaker button (muteToggled)."""
        assert self.header is not None
        self.header.speaker_button.click()
        self.reading.set_muted_look(self.header.muted())

    def show_prompt_view(self) -> None:
        self._stack.setCurrentWidget(self.prompt)
        assert self.header is not None
        self.header.show()
        self._cache = None
        self._show_reading_chips(False)
        if self._filled():                    # the canvas filled the screen: the prompt is a small window again
            self.setWindowState(self.windowState() & ~(Qt.WindowState.WindowMaximized
                                                        | Qt.WindowState.WindowFullScreen))
            self._canvas_sized = False        # (the canvas opens maximised again after it)
        self._cut = self._frame_cut
        self.layout().setContentsMargins(*_PROMPT_MARGINS)
        self.set_resizable(False)
        self._sync_chrome()                   # the prompt: Qt's frameless window again
        self.set_glow_anchor(self.prompt.orb)
        self.fit_prompt(force=True)

    def _show_reading_chips(self, shown: bool) -> None:
        """The header chips of the reading view only (``claude``: the narrow prompt has no room), and
        the speaker button (the assistant screen only)."""
        assert self.header is not None
        for name in READING_ONLY_CHIPS:
            self.header.set_service_visible(name, shown)
        self._show_speaker()

    def set_service(self, name: str, status: str, tooltip: str = "") -> None:
        """A service chip (notion, voice, calendar, claude): the title bar's chip, and in the hologram
        header a note while it is not OK (the reading view hides the old bar; round 2 makes them error
        tiles, spec 11.7)."""
        assert self.header is not None
        self.header.set_service(name, status, tooltip)
        self.reading.set_service_note(name, status, tooltip)

    def set_speaker_available(self, available: bool) -> None:
        """``[assistant] speak``: the header's speaker button (mute Jarvis's own voice) exists; it shows
        on the assistant screen only."""
        self._speaker_available = bool(available)
        self._show_speaker()

    def _show_speaker(self) -> None:
        assert self.header is not None
        self.header.set_speaker_visible(self._speaker_available and self.is_reading_view())
        self.reading.header.set_mute_visible(self._speaker_available)

    def _on_mute_shortcut(self) -> None:
        """Ctrl+M: the speaker button, while it shows."""
        assert self.header is not None
        if self.header.speaker_visible():
            self.header.speaker_button.click()

    def fit_prompt(self, *, force: bool = False) -> None:
        """Fixed width; tall enough for the current text, at least the nominal height."""
        if self.is_reading_view():
            return
        left, top, right, bottom = _PROMPT_MARGINS
        body = self.prompt.heightForWidth(PROMPT_SIZE.width() - left - right)
        header = self.header.height() if self.header is not None else 0
        height = max(PROMPT_SIZE.height(), top + header + body + bottom)
        size = QSize(PROMPT_SIZE.width(), height)
        if force or size != self.size() or self.maximumSize() != size:
            self._apply_size(size)

    def show_reading_view(self) -> None:
        self._stack.setCurrentWidget(self.reading)
        assert self.header is not None
        self.header.hide()                 # the hologram's own header (reading.header) is the title bar
        self._cache = None
        self._show_reading_chips(True)
        self.layout().setContentsMargins(*_READING_MARGINS)
        self.set_resizable(True)
        self.set_glow_anchor(None)
        room = self._screen_room()
        minimum = READING_MIN_SIZE.boundedTo(room)   # a small screen gets a smaller window
        if not (self.reading.canvas_on() and self._filled()):
            self._apply_size(READING_SIZE.boundedTo(room).expandedTo(minimum), minimum)
        else:
            self.setMinimumSize(minimum)      # filling the screen already: only the minimum it resizes down to
            self.setMaximumSize(_QWIDGETSIZE_MAX, _QWIDGETSIZE_MAX)
        self._sync_chrome()                   # (first: a maximise below asks Windows with the window's own styles)
        if self.reading.canvas_on() and not self._canvas_sized:
            # The canvas opens maximised (the app remembers no size between starts); after that the owner's own
            # size holds for the session.
            self._canvas_sized = True
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)
        self._sync_frame()
        self._sync_chrome()
        self.reading.setFocus(Qt.FocusReason.OtherFocusReason)

    def _screen_room(self) -> QSize:
        area = _screen_area(self.geometry().center() if self.isVisible() else QCursor.pos())
        return area.size() - QSize(2 * SCREEN_MARGIN, 2 * SCREEN_MARGIN)

    def _apply_size(self, size: QSize, minimum: QSize | None = None) -> None:
        """Resize (fixed when ``minimum`` is None), keeping a visible window's bottom-right corner."""
        corner = self.geometry().bottomRight() if self.isVisible() else None
        self.setMinimumSize(0, 0)
        self.setMaximumSize(_QWIDGETSIZE_MAX, _QWIDGETSIZE_MAX)
        if minimum is None:
            self.setFixedSize(size)
        else:
            self.setMinimumSize(minimum)
            self.resize(size)
        if corner is not None:
            self.move(corner.x() - self.width() + 1, corner.y() - self.height() + 1)
            self.keep_on_screen()

    # ---- placement --------------------------------------------------------------

    def place(self) -> None:
        """Bottom-right of the available area of the screen under the cursor."""
        area = _screen_area(QCursor.pos())
        x = area.x() + area.width() - self.width() - SCREEN_MARGIN
        y = area.y() + area.height() - self.height() - SCREEN_MARGIN
        self.move(max(area.x(), x), max(area.y(), y))

    def keep_on_screen(self) -> None:
        """Move the window fully inside the available area of its screen."""
        _keep_on_screen(self)


def _keep_on_screen(widget: QWidget) -> None:
    """Move the top-level ``widget`` fully inside the available area of its screen."""
    frame = QRect(widget.pos(), widget.size())
    area = _screen_area(frame.center())
    x = max(area.x(), min(frame.x(), area.x() + area.width() - frame.width()))
    y = max(area.y(), min(frame.y(), area.y() + area.height() - frame.height()))
    if (x, y) != (frame.x(), frame.y()):
        widget.move(x, y)


# --------------------------------------------------------------------------
# The LIVE view: the feed from the stream and the pop-out window
# --------------------------------------------------------------------------

LIVE_WINDOW_TITLE = "Jarvis - Live"
LIVE_WINDOW_SIZE = QSize(520, 680)
LIVE_WINDOW_MIN_SIZE = QSize(360, 320)
_LIVE_WINDOW_GAP = 12      # between the main window and the pop-out placed beside it
_LIVE_DRAIN_MS = 100       # the feed takes what changed at most this often
# A LIVE tab shorter than this (a small screen's window) shows hardly a step: with another screen,
# auto-open "tab" shows the pop-out there instead (without the focus).
LIVE_DOCKED_MIN_PX = 120
# Notion's page and block ids (a fetch error may quote one): never shown in the LIVE view.
_NOTION_ID_RE = re.compile(r"\b[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}\b")


@dataclasses.dataclass(frozen=True)
class LiveSummary:
    """What the LIVE view shows right now, for the tab's dot, the strip's tag and the pop-out's toolbar."""

    tasks: int = 0                        # the tasks shown (not the pinned "Background reads")
    running: int = 0                      # Asks and approved cards still running
    working_since: float | None = None    # the oldest of those started (monotonic)
    hold_word: str = ""                   # "SENDING" while a Send's / Cancel's hidden hold runs ("" none)
    attention: bool = False               # this update brought steps of an Ask or an approved card

    def text(self) -> str:
        """"3 tasks - 1 running", "3 tasks - nothing running", "Nothing running"."""
        if not self.tasks and not self.running:
            return "Nothing running"
        running = f"{self.running} running" if self.running else "nothing running"
        return f"{_plural(self.tasks, 'task')} - {running}"


class _LiveBridge(QObject):
    changed = Signal()


class _LiveFeed(QObject):
    """Drains the LIVE stream on the GUI thread and hands what changed to every attached view.

    The stream's listener (``poke``, called from any thread, at most once until the next drain)
    emits a queued signal; the first one starts a 100 ms single-shot timer, and its timeout takes
    ``stream.changes(version)`` and applies it to every view (hud.LiveLog), then emits
    ``updated(LiveSummary)``. So a burst of any size costs at most about ten drains a second and
    one pending event. ``attach(view)`` starts a view from the whole snapshot. Nothing on a worker
    thread touches Qt widgets and nothing here waits for a worker.
    """

    updated = Signal(object)   # LiveSummary

    def __init__(self, stream: _live.LiveStream, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._stream = stream
        self._bridge = _LiveBridge(self)
        self._bridge.changed.connect(self._on_changed, Qt.ConnectionType.QueuedConnection)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_LIVE_DRAIN_MS)
        self._timer.timeout.connect(self.drain)
        self._version = 0
        self._views: list[Any] = []
        self._tasks: dict[int, _live.TaskView] = {}
        self._stopped = False
        self.drains = 0
        self.summary_now = LiveSummary()
        if stream.enabled:
            stream.set_listener(self.poke)

    def poke(self) -> None:
        """The stream's listener (any thread): one queued signal to the GUI thread."""
        if self._stopped:
            return
        try:
            self._bridge.changed.emit()
        except RuntimeError:   # the bridge is gone (shutting down)
            pass

    def _on_changed(self) -> None:
        if not self._stopped and shiboken6.isValid(self._timer) and not self._timer.isActive():
            self._timer.start()

    def views(self) -> list[Any]:
        return list(self._views)

    def attach(self, view: Any) -> None:
        """Feed ``view`` too, starting from the whole stream as it is now."""
        if self._stopped or view in self._views:
            return
        self._views.append(view)
        self._apply(view, _live.LiveChanges(self._stream.version, self._stream.snapshot(), (), True))

    def detach(self, view: Any) -> None:
        if view in self._views:
            self._views.remove(view)

    def drain(self) -> None:
        """Take what changed since the last drain and show it everywhere (the timer calls it)."""
        if self._stopped:
            return
        changes = self._stream.changes(self._version)
        self._version = changes.version
        if changes.reset:
            self._tasks = {view.id: view for view in changes.tasks}
        else:
            for task_id in changes.removed:
                self._tasks.pop(task_id, None)
            for view in changes.tasks:
                self._tasks[view.id] = view
        if changes.tasks or changes.removed or changes.reset:
            for view in list(self._views):
                self._apply(view, changes)
        self.drains += 1
        attention = any(view.kind in _live.ATTENTION_KINDS for view in changes.tasks) and not changes.reset
        self.summary_now = self._summary(attention)
        try:
            self.updated.emit(self.summary_now)
        except RuntimeError:   # this feed's controller is gone
            self.stop()

    def _apply(self, view: Any, changes: _live.LiveChanges) -> None:
        if not shiboken6.isValid(view):
            self.detach(view)
            return
        try:
            view.apply(changes)
        except Exception as exc:  # noqa: BLE001 - a broken view never stops the feed or Jarvis
            logger.debug("Live view: apply failed (%s)", type(exc).__name__)

    def _summary(self, attention: bool) -> LiveSummary:
        shown = [view for view in self._tasks.values() if not view.pinned]
        running = [view for view in self._tasks.values()
                   if view.kind in _live.ATTENTION_KINDS and view.status == _live.STATUS_RUNNING]
        word = ""
        for view in running:
            step = next((step for step in reversed(view.steps)
                         if step.status == _live.STATUS_RUNNING and step.deadline is not None), None)
            if step is not None:
                word = step.status_text or "SENDING"
                break
        return LiveSummary(tasks=len(shown), running=len(running),
                           working_since=min((view.started for view in running), default=None),
                           hold_word=word, attention=attention)

    def stop(self) -> None:
        """Shutdown: no more drains, no views."""
        self._stopped = True
        self._views.clear()
        try:
            self._timer.stop()
        except RuntimeError:
            pass


class LiveWindow(hud.HudWindowFrame):
    """The LIVE view in a window of its own ("Pop out"; round 2, HOLOGRAM_SPEC 16.3): a normal resizable
    window with its own taskbar button (never on top), for a second screen, 520 wide. Its 44 px header
    (``header``, a live_view.PopOutHeader and the drag area: the mini orb, the readout ``status``, Clear
    ``clear_button``, "Bring it back" ``dock_button``, minimize and close); under it the focal picture
    full width with its exact text (``focal``) and the timeline as compact rows (``log``, its own
    hud.LiveLog with the details collapsed, fed by the same _LiveFeed as the Live screen), in one column
    of at most live_view.POP_COLUMN_MAX. The hologram ground. Close, Alt+F4 and Bring it back ask to
    dock (``dockRequested``): the controller hides it, it never quits.
    """

    dockRequested = Signal()
    clearRequested = Signal()
    linkClicked = Signal(str)

    def __init__(self) -> None:
        super().__init__(margins=(16, 4, 16, 16), always_on_top=False, with_header=False)
        self.setObjectName("LiveWindow")
        self.setWindowTitle(LIVE_WINDOW_TITLE)
        self.setWindowIcon(app_icon())
        self.set_resizable(True)
        self.setMinimumSize(LIVE_WINDOW_MIN_SIZE)
        self.resize(LIVE_WINDOW_SIZE)
        self.ground = holo.GroundCache()
        self.header = live_view.PopOutHeader()
        self.header.minimizeClicked.connect(self.showMinimized)
        self.header.closeClicked.connect(self.close)
        self.status = self.header.readout
        self.dock_button = self.header.back_button
        self.dock_button.setToolTip(DOCK_TIP)
        self.dock_button.clicked.connect(lambda: self.dockRequested.emit())
        self.clear_button = self.header.clear_button
        self.clear_button.setToolTip(CLEAR_TIP)
        self.clear_button.clicked.connect(lambda: self.clearRequested.emit())
        self.log = hud.LiveLog(hints=False, thumb=live_view.THUMB, fold=True)   # as the Live screen's
        self.log.linkClicked.connect(self.linkClicked)
        self.content = live_view.PopOutBody(self.log)
        self.focal = self.content.focal
        self.body_layout.addWidget(self.header)
        self.body_layout.addWidget(self.content, 1)
        self.set_summary(LiveSummary())

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override
        event.ignore()   # closing docks the view back into the main window; the app never quits here
        self.dockRequested.emit()

    def set_hour24(self, hour24: bool) -> None:
        self.log.set_hour24(hour24)

    def set_summary(self, summary: LiveSummary) -> None:
        text = summary.text()
        self.status.setToolTip(hud.plain_tooltip(text) if text else "")
        self.status.setAccessibleDescription(text)
        _show_live_state(self.header.set_state, summary)

    def keep_on_screen(self) -> None:
        _keep_on_screen(self)

    def _render_ground(self, dpr: float, center: QPointF | None) -> QPixmap:
        """The hologram ground (void, the triangle grid, the vignette) inside the window's outline."""
        size = self.size()
        image = QImage(max(1, round(size.width() * dpr)), max(1, round(size.height() * dpr)),
                       QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(dpr)
        image.fill(Qt.GlobalColor.transparent)
        rect = QRectF(0, 0, size.width(), size.height())
        painter = QPainter(image)
        try:
            painter.drawPixmap(rect, self.ground.pixmap(size, dpr), QRectF(0, 0, size.width() * dpr,
                                                                         size.height() * dpr))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            outside = QPainterPath()
            outside.addRect(rect)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillPath(outside.subtracted(hud.chamfer_path(rect, self._cut, self._corners)), QColor(0, 0, 0, 255))
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.setPen(QPen(holo.LINE, 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(hud.chamfer_path(rect.adjusted(0.5, 0.5, -0.5, -0.5), self._cut, self._corners))
        finally:
            painter.end()
        return QPixmap.fromImage(image)


def _show_live_state(set_state: Callable[..., None], summary: LiveSummary) -> None:
    """The strip's / pop-out's status tag (``set_state`` as hud.LiveStatus.set_state's): SENDING (a hidden
    hold: never a number), WORKING 0:12 or IDLE."""
    if summary.hold_word:
        set_state(hud.LIVE_HOLD, summary.hold_word)
    elif summary.running:
        set_state(hud.LIVE_WORKING, since=summary.working_since)
    else:
        set_state(hud.LIVE_IDLE)


# --------------------------------------------------------------------------
# Controller
# --------------------------------------------------------------------------

STATE_IDLE = "idle"
STATE_PROMPT = "prompt"
STATE_SNOOZED = "snoozed"
STATE_READING = "reading"        # the assistant screen (JARVIS / BRIEFING); not necessarily playing
STATE_WAITING = "waiting"        # a scheduled run polls with the window hidden (tray icon only)
STATE_QUITTING = "quitting"

TRAY_TOOLTIP = "Jarvis"
TOAST_VIEW = "view"                    # the toast's View: the Briefing screen
TOAST_PREP = "prep"                    # the toast's Prepare brief: Home with the prep offer's tile
TOAST_TIMER = "timer"                  # P2.4: a Jarvis timer ended - its OK only puts the toast away
TOAST_TIMER_TEXT = "OK"
TOAST_AGENTS = "agents"                # the toast's View agents: the Agents screen ([standing])
STANDING_TELL_DELAY_MS = 3000          # reading began: the standing news is told after the greeting
FOCUS_SPEECH_KEPT = 8                  # P2.5: sentences focus mode holds at most (memory only) ...
FOCUS_SPEECH_SAID = 3                  # ... and says, newest last, when it ends
FOCUS_TOAST_AFTER_MS = states_view.TOAST_MS + 250   # a held toast waits this long for the one showing as focus ends
VIEW_BRIEFING_TEXT = "View briefing"   # the announcement's link in the conversation
VIEW_BRIEFING_LINK = "view-briefing"
ASK_CANCELLED_ENTRY = "Cancelled; nothing was proposed."   # the conversation's entry for a cancelled Ask
ASK_ACK_KEY = "ask-ack"                  # "One moment, sir." while an Ask plans (dropped when it ends first)
_ASK_VOICE_LOG_LIMIT_S = 60.0                   # a voice that starts later than this is not an Ask's answer in time
ASK_ACK_HOLD_MS = 1500                   # ... said only when no word of the answer has come by this long after the request
ASK_SAY_KEY = "ask-say"                  # an Ask's say, spoken as soon as it is written (Stop, a new request: it goes)
TASK_SAY_KEY = "task-say"                # what a task says: a Stop takes it, playing or queued, and nothing else
# How a task ended, for later Asks (Turn.note): never a word of its report or of what a page said.
TASK_ENDED_LINE = "That task has ended ({how}). Its report is on the owner's screen and not here: say so if asked about it."
TASK_TURNED_OFF_LINE = "That task was stopped by a Turn off, and nothing of it is kept here: say so if asked about it."
# Memory (the productivity bundle): the conversation's links and texts (shown only; never logged).
MEMORY_UNDO_LINK = "mem-undo:"           # + an opaque counter: Undo a note saved or forgotten
MEMORY_SAVE_LINK = "mem-save:"           # + an opaque counter: Remember this (a suggestion)
MEMORY_OPEN_LINK = "mem-open"
MEMORY_UNDO_TEXT = "Undo"
MEMORY_REMEMBER_TEXT = "Remember this"
MEMORY_OPEN_TEXT = "Open memory"
MEMORY_SUGGESTION_SUB = "kept only on this PC"
MEMORY_CHANGED_TEXT = "Already changed in MEMORY."
MEMORY_NOT_KEPT_TEXT = "Not kept."
MEMORY_PUSHED_TEXT = "No longer pending - add it in MEMORY."
MEMORY_NO_MATCH_TEXT = "I have no note about that, {sir}."
MEMORY_DUPLICATE_HUD = "I already have that, {sir}."    # the desktop HUD's words for a duplicate (never the note)
# A desktop request typed before the owner's Turn on (the first-run card shows; the words stay in the bar), and after it.
DESKTOP_OFF_TEXT = "Jarvis on your desktop isn't turned on yet - nothing was done"
BRIEFING_NONE_TEXT = "No briefing yet today, {sir}."                # "pull up my briefing" with nothing to show (part B)
BRIEFING_NOT_NOW_TEXT = "I can't show the briefing on the desktop just now, {sir}."
TASK_RUNNING_TEXT = "A task is running; try that again when it's done"
DESKTOP_TURNED_ON_TEXT = "Jarvis on your desktop is on. Press Enter to ask again, {sir}."
MEMORY_SEVERAL_TEXT = "Which note, {sir}? I've opened MEMORY with the matches."
# Who gets the notes.
MEMORY_GIVEN_TO = "every Ask, plan, brief and draft"
MEMORY_SENT_WORDS = "Sent with your Asks, plans, briefs and drafts; never to web research"
MEMORY_STATUS = ("Kept only on this PC. Given to your Claude with {given} - never to web research. "
                 "{count} " + DOT + " {kb:.1f} of {cap} KB sent.")
MEMORY_STORED_WORDS = "memory.json (on this PC)"
MEMORY_DISMISSED_WORDS = ("memory.json keeps a short hash of each word, not the sentence (a common word or a name "
                          "can be guessed from its hash)")
MEMORY_TRASH_MS = 10_000                 # a note deleted in MEMORY can be put back this long
_MEMORY_LINKS_MAX = 200                  # Undo / Remember this links kept (their entries may be gone)
# Why a note was not saved, in LIVE (the reason word stays in the log).
_MEMORY_REFUSAL_WORDS = {"empty": "too short", "long": f"longer than {TEXT_CAP} characters",
                         "secret": "it looks like a password, code or account number",
                         "digits": "it holds a long number (an account or card number?)",
                         "full": "your memory is full", "read_only": "memory.json can't be read",
                         "duplicate": "you already have that note", "gone": "that note is gone"}
# Why a suggestion the planner's checks passed was still not offered, in LIVE (the word stays in the log).
_MEMORY_DROP_WORDS = {"read_only": "memory.json can't be read", "duplicate": "you already have that note",
                      "pending": "the same suggestion is already waiting"}
# How the conversation shows what Jarvis says after a card was carried out (persona.outcome_tone).
_RESULT_TONES = {OUTCOME_GOOD: hud.TONE_GOOD, OUTCOME_ERROR: hud.TONE_ERROR, OUTCOME_WARN: hud.TONE_WARN}
_GREETING_WAIT_MS = 3000          # an opening greeting waits this long for the first fetch answer
# The briefing's audio is made only after his start-up line was said (the local voice loads and says his line first),
# or at the latest this long after the start (2026-11-24).
_PRERENDER_WAIT_MS = 30_000
_GREETING_REPEAT_S = 120.0        # an open of a hidden or minimized window greets again after this
_LOCK_RECHECK_MS = 5000           # a held announcement checks the lock screen again this often
_CONVERSATION_SAVE_MS = 500       # conversation.json is written this long after the conversation changed
_CONVERSATION_PRUNE_MS = 3600 * 1000   # ... and hourly: an entry leaves it within the hour after a day

LOADING_TEXT = "Fetching your briefing from Notion..."
ACTIONS_FILE = "actions.json"
CALENDAR_SETUP_NOTE = "Google Calendar is not set up yet - see README step 8"
_SESSION_MAX_AGE_S = 12 * 3600
_AUDIO_CLEANUP_WAIT_S = 15.0
_AUDIO_RELEASE_WAIT_S = 3.0
_NOTE_DURATION_MS = 8000
# Read now on a briefing that is not fresh asks Notion once more, but waits at
# most this long before reading the copy it already has.
_RECHECK_WAIT_MS = 5000
_SAME_RUN_WINDOW = timedelta(hours=12)   # a relaunch this soon is the same run, not the next day's
_WARMUP_INDEX = -1                       # TTS job that only fills the cache (noted intro)
_PRIMARY_LABELS = {PLAYING: "Pause", WAITING: "Pause", PAUSED: "Play", FINISHED: "Replay"}
_STATUS_LABELS = {PLAYING: "Playing", PAUSED: "Paused", FINISHED: "Finished"}
_ORB_FOR_PLAYER = {PLAYING: hud.ORB_SPEAKING, WAITING: hud.ORB_WORKING}
_STEP_WINDOW = 5                         # section chips shown above the transcript
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

# Action worker stages (the card shows WORKING / WAITING FOR GOOGLE SIGN-IN), a Reply's, Email's or
# Cancel's hidden hold (the card shows SENT / CANCELLED with Undo; nothing has gone to Google yet) and
# an Undo on its way (the card shows WORKING). There is no countdown anywhere (the owner's decision of
# 2026-10-17).
_STAGE_WORKING = STAGE_WORKING
_STAGE_SIGNIN = STAGE_SIGNIN
_STAGE_SIGNED_IN = STAGE_SIGNED_IN
_STAGE_HOLD = "hold"                     # "SENT" + Undo: nothing has been sent yet ([actions] undo_seconds)
_STAGE_UNDOING = "undoing"               # the card's Undo is on its way to Google
_RESULT_KEY = "result"                   # the voice key of every "Done, sir" / "Sent, sir" sentence
_SIGN_IN_CHECK = "sign-in check"         # action worker job: report which accounts are signed in
_CARD_FOR_STATUS = {STATUS_CREATED: hud.CARD_ADDED, STATUS_EXISTS: hud.CARD_EXISTS,
                    STATUS_DENIED: hud.CARD_DENIED, STATUS_FAILED: hud.CARD_FAILED,
                    STATUS_DONE: hud.CARD_DONE, STATUS_SENT: hud.CARD_SENT,
                    STATUS_UNKNOWN: hud.CARD_UNKNOWN, STATUS_RUNNING: hud.CARD_WORKING,
                    STATUS_HELD: hud.CARD_SENT}
# The hidden hold ([actions] undo_seconds): how often its end is looked for (nothing on screen counts).
_HOLD_TICK_MS = 200
# A calendar change's Undo (delete the added event, put the answer back, move the event back) stays this
# long, or until its card is cleared.
UNDO_WINDOW_S = 600
_UNDO_TICK_MS = 1000
UNDO_TEXT = hud.UNDO_TEXT
HOLD_UNDONE_NOTE = "Not sent - undone."            # a Reply's / Email's Undo during its hold
HOLD_UNDONE_CANCEL_NOTE = "Not cancelled - undone."   # a Cancel's
# A calendar change Jarvis's Undo reversed: the card waits again and says so.
UNDONE_NOTES = {CALENDAR: "Undone - the event was removed from your calendar.",
                TODO: "Undone - the block was removed from your calendar.",
                RSVP: "Undone - your answer is back as it was.",
                MOVE: "Undone - the event is back at its old time."}
UNDO_FAILED_NOTE = "Undo didn't go through: {reason} - Retry tries again"
UNDO_UNKNOWN_NOTE = "Undo may or may not have gone through - Retry checks the event first"
UNDO_GONE_SUB = {CALENDAR: "removed from your calendar", TODO: "removed from your calendar",
                 RSVP: "your answer is back as it was", MOVE: "back at its old time"}
# The NEEDS YOUR OK group headers, in the order the groups are shown (_merged_actions).
_GROUP_TITLES = {SOURCE_ASK: "Ask", SOURCE_CAPTURE: "Capture", SOURCE_STANDING: "Agents",
                 SOURCE_BRIEFING: "Briefing"}
# Build plan item 3: the capture cards kept on screen (captures.json keeps them across a restart: capture_store); the
# oldest that is not on its way goes first.
_CAPTURE_CARDS_MAX = 100
CAPTURE_SOURCE_TEXT = "Source"        # a capture card's tool: its kept copy in Jarvis's own viewer
CAPTURE_LIST_PAGES = 40               # a capture's duplicate check reads up to 40 pages of 50 events
_ASK_CARDS_MAX = 16                    # Ask cards kept (this run, memory only); the oldest go first
# Standing agents' and rules' cards kept on screen (loaded from their run files of the last days, which keep
# them across a restart); the oldest that is not on its way goes first.
_STANDING_CARDS_MAX = 40
# A standing card's label says which kind of job proposed it ("Rule - Todo").
_STANDING_TITLES = {MODE_STANDING_AGENT: "Agent", MODE_STANDING_RULE: "Rule"}
# A planner mode's cards (the productivity bundle) say which mode proposed them ("Plan - block").
_MODE_TITLES = MODE_TITLES
PLAN_BLOCK_PASSED_NOTE = "This block's time has passed - plan again"
PREP_CHOICE_LINK = "prep-choice:"       # + an opaque counter: Prep this one (a meeting to brief)
PREP_THIS_ONE_TEXT = "Prep this one"
# Offers (the productivity bundle): "Plan my day" / "Prepare brief" links (an opaque counter), the Done
# button's tooltip while a meeting with guests remains today (R34; DONE_TOOLTIP is the default: none).
OFFER_LINK = "offer:"
# Meetings part 2: the Transcript's "Open the summary" link (+ the meeting's id), the summary run's words in LIVE
# (never a title), its entry and the Add block card's notes.
MEETING_SUMMARY_LINK = "meeting-summary:"
MEETING_SUMMARY_WORDS = "Summarise the recorded meeting"
MEETING_READY_ENTRY = "Your meeting summary is ready on the Meetings screen."
MEETING_OPEN_TEXT = "Open the summary"
MEETING_BLOCK_NOTES = "From your meeting"
MEETING_BLOCK_MINUTES = 30
RECORD_OFFER_LINK = "Open the start card"      # the record offer's link (meetings_ui.RECORD_OFFER_LINK)
RECORD_TILE_COMMIT = "Open card"               # ... and its commit on Home's tile (room for Not now)
DONE_TOOLTIP = ""
# Follow-ups (the productivity bundle, B5): the conversation's and the FOLLOW-UPS section's links (opaque
# counters; the targets stay in memory), the row menu's words.
FOLLOWUPS_SHOW = "followups:show"
FOLLOWUPS_ON = "followups:on"
FU_CONFIRM_LINK = "fu-confirm:"         # + an opaque counter: confirm that account's Google account
FU_SIGN_IN_LINK = "fu-signin:"          # + an opaque counter: sign that account in again
_FU_SIGN_IN_PROBLEMS = frozenset({"identity", "unreadable", "refused", "stopped"})   # their fix: Sign in
NUDGE_LINK = "nudge:"                   # + an opaque counter: Draft a nudge (a brief's "owes you an answer")
NUDGE_WORDS_LINK = "nudge-words:"       # + an opaque counter: Tell Jarvis what to say (a draft's question)
FOLLOWUP_MENU_DRAFT = {"waiting": "Draft a reply", "owed": "Draft a nudge"}
FOLLOWUP_MENU_SHOW = "Show the draft"
FOLLOWUP_MENU_WORDS = "Tell Jarvis what to say..."
FOLLOWUP_MENU_OPEN = "Open in Gmail"
FOLLOWUP_MENU_HIDE_DAYS = "Hide for 3 days"
FOLLOWUP_MENU_HIDE_NEW = "Hide until something new arrives"
FOLLOWUPS_MENU_RESCAN = "Rescan"
FOLLOWUPS_MENU_HIDDEN = "Show hidden ({count})"
FOLLOWUPS_MENU_OFF = "Turn off on this PC"
FOLLOWUPS_MENU_ON = "Turn on on this PC"
_NUDGE_GUARD_KINDS = frozenset({"replied_since", "answered_since", "changed"})
PROD_INLINE = False                    # tests and harnesses: the bundle's reads run on the GUI thread
PLANNED_NOTE = "Planned {hours} {day} (day plan)"   # on a Todo card a created plan block serves (R28)
_PLAN_FOCUS_GUARD_S = 1.0              # a key press this soon after Jarvis moved the focus never approves (R1)
ALREADY_LISTED_TEXT = ALREADY_LISTED   # an Ask card the briefing also proposes (information only)
ASK_PLANNING_LABEL = "PLANNING"        # the reading orb's label while an Ask plans
ASK_SIGN_IN_FIRST = "Finish the Google sign-in in your browser first, then ask again"
ASK_MAIL_BUSY = "Finish the approval or sign-in that is running first, then allow reading mail"
ASK_MAIL_WAIT = "Wait for Ask to finish, then allow reading mail"
# At exit, a change already on its way to Google is waited for this long (the window is hidden).
_QUIT_SEND_WAIT_S = 5.0
SIGN_IN_LINK_TEXT = "Sign in"
EDIT_LINK_TEXT = "Edit"
EDITED_MARK = f" {DOT} edited"
_EVENT_LINK_TEXT = "Open event"          # the result link of an answered, moved or cancelled event
UNKNOWN_CARD_TEXT = "check the calendar before retrying"   # after "UNKNOWN: " on the card
UNKNOWN_MAIL_CARD_TEXT = "check Sent mail before retrying"   # a Reply / Email's
CHECK_SOON_TEXT = "Checking the event with Google..."
CHECK_LATER_TEXT = "Not checked with Google yet"
CHECK_FIRST_NOTE = "Checking the event with Google first - click {button} again once it shows above"
SIGN_IN_FIRST_NOTE = "Finish the Google sign-in in your browser, then check the event above"
SIGNED_IN_NOTE = "Signed in - check the event above, then click {button} again"
NOT_READY_NOTE = "Nothing was sent - see the line above"
# The first Approve on a card whose event Google shows with another title or time than the line
# only says so (the line above shows Google's); the next click goes ahead.
MISMATCH_NOTE = "Google's event has {what} than the briefing - check the line above, then click {button} again"
_MISMATCH_WHAT = {"title": "another title", "time": "another time", "title+time": "another title and time"}
# After a change Google's view is what the change made (not the check from before it).
AFTER_PREFIX = "Google now: "
_ANSWERED = {"yes": "you accepted", "no": "you declined", "maybe": "you said maybe"}
# The end of gcal's unknown-outcome message: the card's UNKNOWN line already says it.
_CHECK_BEFORE_RETRY_RE = re.compile(r"\s*[-;:,]\s*check (?:the calendar |sent mail )?before retrying\.?\s*$",
                                    re.IGNORECASE)
# The check line's short form of an account's sign-in problem (the whole message is its tooltip).
_PROBLEM_LINES = {
    PROBLEM_BLOCKED: "Sign-in blocked by the {alias} account's administrator",
    PROBLEM_EXPIRED: "The {alias} account's Google sign-in expired - Sign in again",
    PROBLEM_DENIED: "Google sign-in for the {alias} account was cancelled or denied",
    PROBLEM_SCOPE: "The {alias} account did not allow Calendar access - Sign in again",
    PROBLEM_TIMEOUT: "Google sign-in for the {alias} account was not finished",
    PROBLEM_IDENTITY: "Not the {alias} account's Google account - Sign in with that one",
}
_PROBLEM_LINE_OTHER = "Google sign-in for the {alias} account failed - Sign in to try again"
OUTLOOK_SIGN_IN_LINE = "The {alias} Outlook account's sign-in needs renewing - Sign in again"
_VERBS = {RSVP: "answer", MOVE: "move", CANCEL: "cancel"}
# Sign-in problems of an account (google_auth PROBLEM_*): the card offers Sign in again.
_SIGN_IN_PROBLEMS = (PROBLEM_SIGNED_OUT, PROBLEM_EXPIRED, PROBLEM_BLOCKED, PROBLEM_DENIED, PROBLEM_SCOPE,
                     PROBLEM_TIMEOUT, PROBLEM_IDENTITY)
# A Reply / Email card: its Send signs the account in first (nothing is sent), opens Edit to read a
# long message, and only then sends (the card shows Sent with Undo at once; the call waits a hidden
# hold); a NEW RECIPIENT is ticked on the card itself (Send stays
# disabled until it is: the owner's decision of 2026-10-12). The card's amber note says what the
# last click on Send needs next.
# The notes never say "above": on a short window the card's FROM line may be scrolled out of view.
MAIL_SIGN_IN_NOTE = "Finish the Google sign-in in your browser; nothing is sent - then check From and click Send again"
MAIL_SIGNED_IN_NOTE = "Signed in - this card sends from {sender}; nothing is sent until you click Send"
REVIEW_NOTE = "Read the whole message in Edit, then click Send again"
REVIEW_BANNER = ("The card doesn't show all of this message. Read all of it here, to its end; Save keeps any "
                 "change. Nothing is sent until you click Send again.")
RSVP_REVIEW_NOTE = "Read the whole note in Edit, then click {button} again"
RSVP_REVIEW_BANNER = ("The card doesn't show all of this note, and it goes to the organizer with your answer. Read "
                      "all of it here, to its end; Save keeps any change. Nothing is sent until you click {button} "
                      "again.")
FROM_CHANGED_NOTE = ("The sending account changed before it went; nothing was sent - check From and click "
                     "Send again")
# A new binding (an alias's first sign-in): is it the right Google account? Nothing is sent or
# changed for the alias until you answer Yes in the dialog (hud.AccountDialog).
ACCOUNT_CONFIRM_NOTE = ("Is this the right Google account for {alias}? Answer in the dialog - nothing is sent or "
                        "changed until you do")
ACCOUNT_CONFIRMED_MAIL_NOTE = "Confirmed - this card sends from {sender}; nothing is sent until you click Send"
ACCOUNT_CONFIRMED_NOTE = "Confirmed - check the event above, then click {button} again"
ACCOUNT_NOT_CONFIRMED_NOTE = ("Not confirmed yet: click {button} to say whether this is the right Google account for "
                              "{alias} - nothing is sent or changed until then")
ACCOUNT_CONFIRM_FAILED_NOTE = "Not confirmed: the {alias} account changed meanwhile - click {button} to sign in again"
ACCOUNT_RECONNECT_NOTE = ("Pick the right Google account for {alias} in your browser; nothing is sent - then check "
                          "it and click {button} again")
# The saved sign-in is a Google account Jarvis has no binding for (accounts.json deleted or unreadable):
# the click signs in again, which binds and asks; nothing is changed until then.
ACCOUNT_UNKNOWN_NOTE = ("Jarvis doesn't know which Google account {alias} is signed in as - pick it in your browser; "
                        "nothing is changed until you confirm it")
# A Calendar event's or Todo block's Approve while its account has no confirmed Google account: the
# sign-in and the question come first (nothing is added before the account is confirmed).
ADD_SIGN_IN_FIRST_NOTE = ("Finish the Google sign-in in your browser; nothing is added - then confirm the account "
                          "and click {button} again")
ADD_SIGNED_IN_NOTE = "Signed in - click {button} again to add it"
ACCOUNT_CONFIRMED_ADD_NOTE = "Confirmed - click {button} again to add it"
# "No, use another account" when the saved sign-in can't be deleted: the account stays as it was.
DISCONNECT_FAILED_NOTE = "{message} - click {button} to answer again"
_ACCOUNT_NOTE_PREFIXES = tuple(text.split("{", 1)[0] for text in (
    ACCOUNT_CONFIRM_NOTE, ACCOUNT_CONFIRMED_NOTE, ACCOUNT_NOT_CONFIRMED_NOTE, ACCOUNT_CONFIRM_FAILED_NOTE,
    ACCOUNT_RECONNECT_NOTE, ACCOUNT_UNKNOWN_NOTE, ADD_SIGN_IN_FIRST_NOTE, ADD_SIGNED_IN_NOTE,
    ACCOUNT_CONFIRMED_ADD_NOTE)) + (DISCONNECT_FAILED_MESSAGE.split("{", 1)[0],)
MAIL_OFF_NOTE = "Google is turned off in config.toml ([calendar] enabled = false) - use {tools} instead"
# A Reply / Email that failed was certainly not sent: the result line says so; the reason is the note.
MAIL_FAILED_TEXT = "Nothing was sent"
_NOTHING_SENT_RE = re.compile(r"\s*;\s*nothing was sent\b.*$", re.IGNORECASE | re.DOTALL)
# A second click on the same card's Open this soon after the first opens nothing (no double tabs).
_SOURCE_OPEN_GUARD_S = 1.0
# The link next to BLOCK ADDED: the tools row may already have an "Open" (the Todo's own link).
_BLOCK_LINK_TEXT = "Open event"
# A key=value proposal's title (a subject can be 250 characters) in an ACTIVITY row; the card's
# tooltip has all of it.
_ACTIVITY_TITLE_CHARS = 80
# An Approve / Deny click this soon after the previous one (on any card) is
# ignored: a double click, or repeated clicks while the cards are updating,
# must never decide a second proposal.
_DECISION_CLICK_GUARD_S = 1.0
# While an approval (or a Connect sign-in) runs, the other cards are locked.
LOCK_TIP = "Finishing the previous approval..."
SIGN_IN_LOCK_TIP = "Finishing the Google sign-in..."
# While Add all runs (mail extras, part 1): every card is locked, one card at a time goes through its own path.
BATCH_LOCK_TIP = "Adding the list, one card at a time..."
BATCH_CHANGED_TEXT = "The list changed - check it again"
# The Edit dialog's Rewrite (mail extras, part 2): Jarvis's own words in its status line (never the model's).
REVISE_REQUEST_WORDS = "Rewrite the message"
REVISE_CARD_BUSY_NOTE = "This card is already being carried out or decided; nothing was changed."
REVISE_OFF_NOTE = "Rewrite needs Ask, which is off."
REVISE_BUSY_NOTE = "Jarvis is busy with another request; Rewrite again when it's done."
REVISE_NOT_STARTED_NOTE = "Jarvis couldn't start the rewrite now; the ask line says why."
REVISE_STOPPED_NOTE = "Stopped; the message is as it was."
REVISE_CHANGED_NOTE = "The message changed while Jarvis worked, so his rewrite was dropped. Rewrite again."
REVISE_QUESTION_NOTE = "Jarvis wasn't sure what to change. Try saying it another way."
REVISE_FAILED_NOTE = "Jarvis couldn't rewrite it this time{why}; the message is as it was."
REVISE_HELD_NOTES = {
    "": "Jarvis held the rewrite back; the message is as it was.",
    "empty": "Jarvis's rewrite came back empty; the message is as it was.",
    "too_long": "Jarvis's rewrite was too long; the message is as it was.",
    "new_address": ("Jarvis held the rewrite back: it had an email address that is in neither the message nor your "
                    "words."),
    "new_link": "Jarvis held the rewrite back: it had a link that is in neither the message nor your words.",
    "control": "Jarvis held the rewrite back: it had hidden characters.",
}
_LOCKED_MESSAGE = "Ignored an approval click: the previous approval is still running"
_SIGN_IN_LOCKED_MESSAGE = "Ignored an approval click: the Google sign-in is still running"

# The TODAY / TOMORROW agenda and DEADLINES (left column of the reading screen).
_AGENDA_TICK_MS = 60_000            # re-check "now" / "in 20 min" while the reading screen is visible
_AGENDA_REFRESH_S = 600.0           # ask Google again after this long (only while visible)
_AGENDA_INIT = "init"
_AGENDA_LOADING = "loading"
_AGENDA_OK = "ok"
_AGENDA_OFF = "off"                 # [calendar] enabled = false
_AGENDA_SETUP = "setup"             # no client secret file or Google packages
_AGENDA_SIGNED_OUT = "signedout"
_AGENDA_ERROR = "error"
AGENDA_OFF_TEXT = "Google Calendar is turned off (config.toml)"
AGENDA_SETUP_TEXT = "Google Calendar is not set up (README step 8)"
AGENDA_CONNECT_TEXT = "Connect Google Calendar to see your day"
AGENDA_CONNECT_LINK = "Connect"
AGENDA_SIGN_IN_TEXT = "Waiting for Google sign-in..."
AGENDA_LOADING_TEXT = "Loading..."
AGENDA_ERROR_TEXT = "Couldn't load the calendar"
AGENDA_EMPTY_TEXT = "Nothing on the calendar"
# Worker answers for the agenda ("" = the events came back).
_PROBLEM_SETUP = "setup"
_PROBLEM_SIGNED_OUT = "signedout"
_PROBLEM_ERROR = "error"
# Calendar worker job and stages for the agenda's Connect link.
_CONNECT_JOB = "connect"
_CONNECT_SIGN_IN = "signin"         # the browser sign-in is open
_CONNECT_SIGNED_IN = "signedin"     # signed in just now
_CONNECT_READY = "ready"            # was signed in already
_CONNECT_FAILED = "failed"
_CONNECT_KEPT = "kept"              # "No, use another account" could not forget the old sign-in


@dataclasses.dataclass(frozen=True)
class _AgendaJob:
    """One list_events call on the action worker (the range covers the agenda and the deadlines)."""

    request_id: int
    start: datetime
    end: datetime
    calendar_ids: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class _InstantCalendarJob:
    """Instant answers' read (round 2): every account's main calendar from ``start`` to ``end`` (never a sign-in)."""

    request_id: int
    start: datetime
    end: datetime


@dataclasses.dataclass(frozen=True)
class _ExecJob:
    """Carry out one approved proposal (executor.run_action). ``writes_running``: the click (a
    calendar change) or the end of its hidden hold (a Reply, Email or Cancel); "running" is saved
    right before its call to Google and the result right after, by the worker. ``expected_from``: a
    Reply / Email goes out only from this address (the one its card showed at the Send). ``flush``:
    Jarvis is closing during the hold, so it goes now (the owner already saw "Sent"): it runs even
    though the worker is stopping, never signs in, and sets ``done`` when it is over. ``hold_end``:
    the call of a hold that ended; should Jarvis close before the worker reaches it, it still goes
    like a flushed one (never a sign-in then), since the card already said Sent."""

    action: ProposedAction
    writes_running: bool
    expected_from: str = ""
    live: Any = None                    # the card's LIVE view task (live.LiveTask), None without one
    flush: bool = False
    done: threading.Event | None = None
    hold_end: bool = False


@dataclasses.dataclass(frozen=True)
class _UndoJob:
    """Reverse Jarvis's own change of one card (executor.run_undo): only ever the owner's click on that
    card's Undo."""

    action: ProposedAction
    record: Any                         # executor.UndoRecord


@dataclasses.dataclass(frozen=True)
class _PeekJob:
    """Read the events of these cards for their check lines (never signs in)."""

    request_id: int
    actions: tuple[ProposedAction, ...]


@dataclasses.dataclass(frozen=True)
class _ConnectJob:
    """The browser sign-in of one account (the agenda's Connect, a card's Sign in or Approve).
    ``action``: a Reply / Email whose Send signs its account in (executor.sign_in: sending must
    be allowed and the Google account known afterwards). ``disconnect``: forget the account's
    sign-in and binding first ("No, use another account"). ``force``: sign in even when the
    account is signed in already (Ask Jarvis's "Allow <alias> mail": one more consent that asks
    for every feature's permission, reading email included)."""

    alias: str
    action: ProposedAction | None = None
    disconnect: bool = False
    force: bool = False


class _Bridge(QObject):
    """Signals emitted by worker threads; connected queued, so slots run on the GUI thread."""

    fetchAttempt = Signal(int, object, object, int)   # fetch_id, Briefing | None, NotionError | None, attempt
    fetchDone = Signal(int, object)                   # fetch_id, PollResult
    ttsResult = Signal(int, int, object, object)      # generation, section index, SectionAudio | None, str | None
    calendarStatus = Signal(bool)                     # the personal account is signed in to Google Calendar
    accountStatus = Signal(object)                    # {alias: (signed in, PROBLEM_* or "", message)}
    actionProgress = Signal(str, str)                 # action id, _STAGE_*
    actionResult = Signal(str, object, object, str)   # action id, ExecResult | None, ExecError | None, status
    undoResult = Signal(str, object)                  # action id, executor.RunOutcome of its Undo
    eventPeek = Signal(int, object)                   # request id, {action id: (EventDetails | None, error | None)}
    agendaResult = Signal(int, object, str, str)      # request id, events | None, _PROBLEM_* or "", message
    instantCalendar = Signal(int, object, object)     # request id, {alias: events}, {alias: _PROBLEM_*} (round 2)
    outlookMail = Signal(object)                      # {alias: unread messages | [] | None}: Outlook's unread headers
    accountConnect = Signal(str, str, str, str)       # alias, _CONNECT_* stage, failure message, PROBLEM_*
    sayResult = Signal(int, object, object, bool)     # utterance seq, SectionAudio | None, error | None, the last of it ("tts-say")


def _local_now() -> datetime:
    return datetime.now().astimezone()


def _calendar_set_up(calendar: Any) -> bool:
    """One account's calendar has its OAuth client secret file (files only, no network)."""
    try:
        return calendar is not None and bool(calendar.is_configured())
    except Exception as exc:  # noqa: BLE001 - treated as not set up
        logger.debug("Could not check the Google Calendar setup (%s)", type(exc).__name__)
        return False


def _emit_from_worker(bridge: _Bridge, signal_name: str, stop: threading.Event, *args: Any) -> None:
    """Emit a bridge signal from a worker thread unless stopped or the bridge is already gone."""
    if stop.is_set():
        return
    try:
        getattr(bridge, signal_name).emit(*args)
    except RuntimeError:
        pass   # the bridge was deleted during shutdown


def _run_fetch(bridge: _Bridge, fetch_id: int, stop: threading.Event,
               fetch: Callable[[], Briefing], poll_options: dict[str, Any]) -> None:
    """Body of a fetch thread: poll Notion and report only through the bridge."""
    def on_attempt(briefing: Briefing | None, _freshness: Any, error: NotionError | None,
                   attempt: int) -> None:
        _emit_from_worker(bridge, "fetchAttempt", stop, fetch_id, briefing, error, attempt)

    try:
        result = poll_for_briefing(fetch, wait=stop.wait, on_attempt=on_attempt, **poll_options)
    except Exception as exc:  # noqa: BLE001 - poll_for_briefing guards fetch(); this is a last resort
        logger.exception("Fetching the briefing failed unexpectedly")
        error = NotionError(f"Unexpected error while fetching the briefing ({type(exc).__name__}).")
        result = PollResult(briefing=None, freshness=None, error=error, attempts=0,
                            timed_out=False, stopped=False)
    _emit_from_worker(bridge, "fetchDone", stop, fetch_id, result)


class _ActionWorker:
    """Runs Google calls one at a time on a daemon thread named "calendar".

    Jobs: a sign-in check (the header chip and the cards' Sign in links), an
    approved proposal (``_ExecJob`` through
    executor.run_action: a Calendar event, a Todo's block, an RSVP, Move or
    Cancel signs its account in first when needed; then "running" is saved
    right before the one call and the result right after, on this thread, so
    the result is kept even when the app quits meanwhile; a Reply or Email
    goes out only when its account still is the one its card showed), reading
    the agenda and the cards' events (never a sign-in), the browser sign-in of
    one account (a Reply / Email's through executor.sign_in) and a card's Undo
    (``_UndoJob`` through executor.run_undo). One at a time, so nothing is read
    while a sign-in runs. Results only go through the bridge. Once stopped it
    takes no new job but a hold Jarvis sends because it is closing (``flush``).
    ``outlook``: the Outlook accounts' calendars (outlook.OutlookCalendar): a
    signed-in one's events join the agenda's read and instant answers' read,
    the sign-in check reports whether its cards may change it, and a click on
    its card's Sign in signs it in here (Settings > Accounts' Connect is
    outlook_ui's); its cards go through the executor like Google's.
    """

    def __init__(self, executor: Executor, calendars: Mapping[str, Any], store: ActionStore,
                 bridge: _Bridge, stop: threading.Event,
                 tidy_token: Callable[[str], Path] | None = None,
                 outlook: Mapping[str, Any] | None = None, outlook_mail: Mapping[str, Any] | None = None) -> None:
        self._executor = executor
        self._tidy_token = tidy_token      # an alias's tidy-up sign-in file (google_auth.tidy_token_path)
        self._calendars = dict(calendars)
        # The Outlook accounts' calendars (outlook.OutlookCalendar): their events join the agenda's read and instant
        # answers' (never a sign-in by itself); their cards' changes go through the executor's Outlook backend.
        self._outlook = dict(outlook or {})
        # ... and their mail readers (outlook.OutlookMailReader): the unread headers, read right after the agenda's.
        self._outlook_mail = dict(outlook_mail or {})
        self._calendar = self._calendars.get(DEFAULT_ACCOUNT)
        self._store = store
        self._bridge = bridge
        self._stop = stop
        self._idle = threading.Event()
        self._idle.set()
        self._taking = threading.Lock()   # taking a job and marking the worker busy happen together
        self._jobs: queue.SimpleQueue[Any] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._run, name="calendar", daemon=True)
        self._thread.start()

    def check_sign_in(self) -> None:
        self._jobs.put(_SIGN_IN_CHECK)

    def approve(self, action: ProposedAction) -> None:
        """A Calendar event or a Todo's block the older way (nothing saved before the call). The app
        itself always uses execute."""
        self._jobs.put(_ExecJob(action, writes_running=False))

    def execute(self, action: ProposedAction, expected_from: str = "", live: Any = None, *,
                flush: bool = False, done: threading.Event | None = None, hold_end: bool = False) -> None:
        """An approved proposal: "running", the one call, the result. A Reply / Email goes out only
        from ``expected_from``. ``live``: its LIVE view task (finished here). ``flush``: Jarvis is
        closing during its hold; ``hold_end``: the call at the end of its hold (see _ExecJob)."""
        self._jobs.put(_ExecJob(action, writes_running=True, expected_from=expected_from, live=live,
                                flush=flush, done=done, hold_end=hold_end))

    def undo(self, action: ProposedAction, record: Any) -> None:
        """The owner's click on that card's Undo: reverse exactly Jarvis's own change (executor.run_undo)."""
        self._jobs.put(_UndoJob(action, record))

    def list_agenda(self, job: _AgendaJob) -> None:
        self._jobs.put(job)

    def read_calendars(self, job: _InstantCalendarJob) -> None:
        """Instant answers' read of every account's main calendar (round 2; never a sign-in)."""
        self._jobs.put(job)

    def peek(self, job: _PeekJob) -> None:
        self._jobs.put(job)

    def connect(self, alias: str = DEFAULT_ACCOUNT, action: ProposedAction | None = None, *,
                disconnect: bool = False, force: bool = False) -> None:
        self._jobs.put(_ConnectJob(alias, action, disconnect, force))

    def stop(self) -> None:
        self._jobs.put(None)

    def wait_idle(self, timeout: float) -> bool:
        """Wait up to ``timeout`` seconds for the job that is running (if any) to finish.

        Call it after ``stop`` was set: a job taken from the queue before that is then
        either running (and waited for) or never started.
        """
        with self._taking:
            pass
        return self._idle.wait(timeout)

    def _run(self) -> None:
        while True:
            job = self._jobs.get()
            with self._taking:
                if job is None:
                    return
                if self._stop.is_set() and not (isinstance(job, _ExecJob) and (job.flush or job.hold_end)):
                    continue   # closing: only a hold the owner already saw as "Sent" still goes
                self._idle.clear()
            try:
                self._dispatch(job)
            except Exception as exc:  # noqa: BLE001 - a bug must not end the worker
                logger.error("The action worker failed unexpectedly (%s)", type(exc).__name__)
                logger.debug("Where:\n%s", "".join(traceback.format_tb(exc.__traceback__)))
            finally:
                self._idle.set()

    def _dispatch(self, job: Any) -> None:
        if isinstance(job, _AgendaJob):
            self._list(job)
        elif isinstance(job, _InstantCalendarJob):
            self._read_calendars(job)
        elif isinstance(job, _ExecJob):
            try:
                self._exec(job)
            finally:
                if job.done is not None:
                    job.done.set()
        elif isinstance(job, _UndoJob):
            self._undo(job)
        elif isinstance(job, _PeekJob):
            self._peek(job)
        elif isinstance(job, _ConnectJob):
            if job.disconnect:
                failure = self._disconnect(job.alias)
                if failure:   # the wrong account's sign-in is still there: no new sign-in over it
                    self._emit("accountConnect", job.alias, _CONNECT_KEPT, failure, PROBLEM_FAILED)
                    return
            if job.action is not None:
                self._connect_mail(job.alias, job.action)
            else:
                self._connect(job.alias, force=job.disconnect or job.force)
        elif job == _SIGN_IN_CHECK:
            self._check_sign_ins()

    def _check_sign_ins(self) -> None:
        """Which accounts have a usable saved sign-in, and why not (files only, no network). An Outlook account counts
        as signed in for its cards only while its sign-in may change its calendar (_outlook_write_state)."""
        statuses: dict[str, tuple[bool, str, str]] = {}
        for alias, calendar in self._calendars.items():
            problem, message = "", ""
            getter = getattr(calendar, "sign_in_problem", None)
            if callable(getter):
                try:
                    problem, message = getter()
                except Exception as exc:  # noqa: BLE001 - only decides what a card says
                    logger.debug("Could not read the sign-in problem (%s)", type(exc).__name__)
            statuses[alias] = (self._signed_in(calendar), problem or "", message or "")
        for alias, calendar in self._outlook.items():
            if alias not in statuses:
                statuses[alias] = _outlook_write_state(calendar)
        self._emit("accountStatus", statuses)
        if self._calendar is not None:
            self._emit("calendarStatus", statuses[DEFAULT_ACCOUNT][0])

    def _list(self, job: _AgendaJob) -> None:
        """Read the events for the agenda; a missing sign-in is reported, never started. The signed-in Outlook
        accounts' events join a Google read that worked (outlook_events), stand alone when there is no Google
        calendar here at all, and come with the Google problem when Google is not set up or not signed in (TODAY then
        shows the Outlook rows above Google's Connect line). Then the Outlook accounts' unread mail (_read_unread)."""
        try:
            self._list_events(job)
        finally:
            self._read_unread()

    def _list_events(self, job: _AgendaJob) -> None:
        problem, message, events = "", "", None
        try:
            if self._calendar is None:
                if self._outlook_signed_in():
                    events = self._outlook_events(job, [])
                    self._emit("agendaResult", job.request_id, events, "", "")
                    return
                raise CalendarSetupError("Google Calendar is not set up")
            events = list(self._calendar.list_events(job.start, job.end, job.calendar_ids))
            events = self._outlook_events(job, events)
        except (CalendarSetupError, CalendarAuthError) as exc:   # CalendarNotSignedIn included
            problem = _PROBLEM_SETUP if isinstance(exc, CalendarSetupError) else _PROBLEM_SIGNED_OUT
            message = str(exc)
            if self._outlook_signed_in():   # the Outlook rows still show, with Google's line under them
                events = self._outlook_events(job, [])
        except CalendarError as exc:   # gcal already logged it, with a safe message
            problem, message = _PROBLEM_ERROR, str(exc) or type(exc).__name__
        except Exception as exc:  # noqa: BLE001 - a bug must not end the worker
            logger.warning("Reading the calendar failed unexpectedly (%s)", type(exc).__name__)
            logger.debug("Where:\n%s", "".join(traceback.format_tb(exc.__traceback__)))
            problem, message = _PROBLEM_ERROR, f"unexpected error ({type(exc).__name__})"
        self._emit("agendaResult", job.request_id, events, problem, message)

    def _outlook_signed_in(self) -> bool:
        return any(self._signed_in(calendar) for calendar in self._outlook.values())

    def _read_unread(self) -> None:
        """The Outlook accounts' unread mail (outlook.OutlookMailReader.unread: headers and snippet, memory only) for
        the canvas Now group: {alias: messages} - [] for an account that can't be read now (not connected, refused),
        None for one whose read failed just now (what the app holds stays). Logs: counts only."""
        if not self._outlook_mail or self._stop.is_set():
            return
        found: dict[str, Any] = {}
        for alias, reader in self._outlook_mail.items():
            try:
                if reader.available()[0]:
                    found[alias] = []
                    continue
                found[alias] = list(reader.unread())
            except Exception as exc:  # noqa: BLE001 - outlook logged a read failure; a bug must not end the worker
                logger.info("Unread mail: an Outlook account was not read (%s, %s)", logged_alias(alias),
                            type(exc).__name__)
                found[alias] = None
        self._emit("outlookMail", found)

    def _outlook_events(self, job: _AgendaJob, events: list[Any]) -> list[Any]:
        """``events`` with every signed-in Outlook account's events of the job's span, sorted by start as gcal sorts.
        An account that can't be read is left out (outlook logged why; the Google rows stay); one not signed in is
        never asked. Logs: counts only."""
        if not self._outlook:
            return events
        merged = list(events)
        read = 0
        for alias, calendar in self._outlook.items():
            if self._stop.is_set() or not self._signed_in(calendar):
                continue
            try:
                merged.extend(calendar.list_events(job.start, job.end))
                read += 1
            except CalendarError as exc:
                logger.info("Agenda: an Outlook calendar was not read (%s, %s)", logged_alias(alias),
                            type(exc).__name__)
            except Exception as exc:  # noqa: BLE001 - a bug must not end the worker or drop the Google rows
                logger.warning("Agenda: reading an Outlook calendar failed unexpectedly (%s)", type(exc).__name__)
        if read:
            merged.sort(key=_agenda_sort_key)
            logger.debug("Agenda: %d Outlook calendar(s) read", read)
        return merged

    def _read_calendars(self, job: _InstantCalendarJob) -> None:
        """Instant answers' read (round 2): each account's main calendar (``calendar_id``: [calendar] calendar_id for
        the personal one, "primary" for the others), one after another; an account that can't be read is reported
        with its _PROBLEM_* and never signed in. Logs: counts and kinds only."""
        events: dict[str, list[Any]] = {}
        problems: dict[str, str] = {}
        started = time.monotonic()
        # The Outlook accounts' calendars are read the same way (read only; one not signed in is reported, never asked).
        for alias, calendar in [*self._calendars.items(), *self._outlook.items()]:
            if self._stop.is_set():
                return
            try:
                if not _calendar_set_up(calendar):
                    raise CalendarSetupError("Google Calendar is not set up")
                events[alias] = list(calendar.list_events(job.start, job.end,
                                                          (getattr(calendar, "calendar_id", "") or "primary",)))
            except CalendarSetupError:
                problems[alias] = _PROBLEM_SETUP
            except CalendarAuthError:   # CalendarNotSignedIn included
                problems[alias] = _PROBLEM_SIGNED_OUT
            except CalendarError:       # gcal already logged it, with a safe message
                problems[alias] = _PROBLEM_ERROR
            except Exception as exc:  # noqa: BLE001 - a bug must not end the worker
                logger.warning("Instant: reading a calendar failed unexpectedly (%s)", type(exc).__name__)
                problems[alias] = _PROBLEM_ERROR
            if alias in problems:
                events.setdefault(alias, [])
        logger.info("Instant: %d calendar(s) read, %d not (%d event(s), %d ms)", len(events) - len(problems),
                    len(problems), sum(len(found) for found in events.values()),
                    int((time.monotonic() - started) * 1000))
        self._emit("instantCalendar", job.request_id, events, problems)

    def _peek(self, job: _PeekJob) -> None:
        """Google's own view of each card's event, for its check line (never signs in)."""
        results: dict[str, tuple[Any, BaseException | None]] = {}
        for action in job.actions:
            if self._stop.is_set():
                return
            try:
                results[action.id] = (self._executor.peek(action), None)
            except (CalendarError, ExecError) as exc:   # a safe message (gcal logged a failure)
                results[action.id] = (None, exc)
            except Exception as exc:  # noqa: BLE001 - a bug must not end the worker
                logger.warning("Checking an event failed unexpectedly (%s)", type(exc).__name__)
                logger.debug("Where:\n%s", "".join(traceback.format_tb(exc.__traceback__)))
                results[action.id] = (None, CalendarError(f"unexpected error ({type(exc).__name__})"))
        self._emit("eventPeek", job.request_id, results)

    def _disconnect(self, alias: str) -> str:
        """Forget ``alias``'s saved sign-in and which Google account it is (files only), so the sign-in
        that follows may pick another account. "" when done; else why not (the saved sign-in could
        not be deleted: the binding stays as it was, unconfirmed, and no sign-in may follow)."""
        try:
            self._executor.disconnect(alias)
        except ExecError as exc:   # executor logged it; a safe message
            return str(exc) or DISCONNECT_FAILED_MESSAGE.format(alias=alias)
        except Exception as exc:  # noqa: BLE001 - a bug must not end the worker
            logger.warning("Could not disconnect the %s account (%s)", logged_alias(alias), type(exc).__name__)
            return DISCONNECT_FAILED_MESSAGE.format(alias=alias)
        logger.info("Disconnected the %s account's Google account (it was not the right one)", logged_alias(alias))
        self._forget_tidy(alias)
        return ""

    def _forget_tidy(self, alias: str) -> None:
        """The account's tidy-up sign-in (google_token_<alias>.tidy.json) goes with its main one: it was made for the
        Google account just forgotten, and a sign-in that may change mail labels must not outlive it. A file that
        can't be deleted is logged; the main sign-in is gone already, so the sign-in that follows still starts (a
        tidy-up checks its account before every change, and refuses another one)."""
        if self._tidy_token is None:
            return
        try:
            path = self._tidy_token(alias)
            if not path.exists():
                return
            path.unlink()
        except OSError as exc:
            logger.warning("Could not delete the %s account's tidy-up sign-in (%s)", logged_alias(alias),
                           type(exc).__name__)
            return
        logger.info("Deleted the %s account's tidy-up sign-in with its main sign-in", logged_alias(alias))

    def _connect(self, alias: str, *, force: bool = False) -> None:
        """One account's browser sign-in, unless a usable sign-in of a Google account Jarvis knows is
        saved already. ``force``: always (right after "No, use another account"). An Outlook account's (a click on
        its card's Sign in): unless its sign-in may already change its calendar."""
        calendar = self._calendars.get(alias)
        if calendar is None and alias in self._outlook:
            calendar = self._outlook[alias]
            force = force or not _outlook_write_state(calendar)[0]
        if calendar is None:
            self._emit("accountConnect", alias, _CONNECT_FAILED, CALENDAR_SETUP_NOTE, "")
            return
        if not force and self._signed_in(calendar) and not self._account_unknown(calendar):
            self._emit("accountConnect", alias, _CONNECT_READY, "", "")
            return
        self._emit("accountConnect", alias, _CONNECT_SIGN_IN, "", "")
        try:
            calendar.sign_in()
        except CalendarError as exc:   # gcal already logged it, with a safe message
            self._emit("accountConnect", alias, _CONNECT_FAILED, str(exc) or type(exc).__name__,
                       getattr(exc, "problem", "") or "")
            return
        except Exception as exc:  # noqa: BLE001 - a bug must not end the worker
            logger.error("Google sign-in failed unexpectedly (%s)", type(exc).__name__)
            logger.debug("Where:\n%s", "".join(traceback.format_tb(exc.__traceback__)))
            self._emit("accountConnect", alias, _CONNECT_FAILED, f"unexpected error ({type(exc).__name__})", "")
            return
        self._emit("accountConnect", alias, _CONNECT_SIGNED_IN, "", "")

    def _connect_mail(self, alias: str, action: ProposedAction) -> None:
        """A Reply / Email's Send on an account that can't send yet: its browser sign-in (every
        feature of the account, and which Google account it is)."""
        self._emit("accountConnect", alias, _CONNECT_SIGN_IN, "", "")
        try:
            self._executor.sign_in(action)
        except ExecError as exc:   # a safe message (google_auth / gmail logged the failure)
            self._emit("accountConnect", alias, _CONNECT_FAILED, str(exc) or type(exc).__name__,
                       exc.problem or PROBLEM_FAILED)
            return
        except Exception as exc:  # noqa: BLE001 - a bug must not end the worker
            logger.error("Google sign-in failed unexpectedly (%s)", type(exc).__name__)
            logger.debug("Where:\n%s", "".join(traceback.format_tb(exc.__traceback__)))
            self._emit("accountConnect", alias, _CONNECT_FAILED, f"unexpected error ({type(exc).__name__})",
                       PROBLEM_FAILED)
            return
        self._emit("accountConnect", alias, _CONNECT_SIGNED_IN, "", "")

    @staticmethod
    def _signed_in(calendar: Any) -> bool:
        try:
            return bool(calendar.is_signed_in())
        except Exception as exc:  # noqa: BLE001 - only decides whether to sign in first
            logger.debug("Could not check the Google sign-in (%s)", type(exc).__name__)
            return False

    @staticmethod
    def _account_unknown(calendar: Any) -> bool:
        """The saved sign-in is a Google account Jarvis has no binding for (accounts.json deleted,
        edited or unreadable): a sign-in click signs in again, which binds and asks."""
        getter = getattr(calendar, "change_problem", None)
        if not callable(getter):
            return False
        try:
            return getter()[0] == PROBLEM_IDENTITY
        except Exception as exc:  # noqa: BLE001 - only decides whether to sign in; changes are refused anyway
            logger.debug("Could not check which Google account the sign-in is (%s)", type(exc).__name__)
            return False

    def _exec(self, job: _ExecJob) -> None:
        action = job.action
        task = job.live if job.live is not None else _live.NO_TASK

        def on_stage(stage: str) -> None:
            self._emit("actionProgress", action.id, stage)

        # A hold's call Jarvis reaches only once it is closing goes like a flushed one (never a sign-in).
        flush = job.flush or (job.hold_end and self._stop.is_set())
        if flush and not self._executor.signed_in(action):
            # Closing: no browser sign-in may open now, so it is not sent (the card says so next time).
            logger.info("Action %s (%s, %s) not sent: Jarvis closed first", action.id, action.kind,
                        logged_alias(action.account))
            self._store.set(action.id, STATUS_FAILED, message=closed_first_text(action), kind=action.kind,
                            account=action.account)
            return
        if job.writes_running and action.sends_mail:
            problem = _mail_from_problem(self._executor, action, job.expected_from)
            if problem:   # never from another account than the card showed: nothing is sent
                logger.info("Action %s (%s, %s) not sent: the sending account is not the one the card showed",
                            action.id, action.kind, logged_alias(action.account))
                self._store.set(action.id, STATUS_FAILED, message=problem, kind=action.kind, account=action.account)
                _live_exec_refused(task, problem)
                self._emit("actionResult", action.id, None, ExecError(problem), STATUS_FAILED)
                return
        extra = {"live": job.live} if job.live is not None else {}
        # Closing only stops a call that waited for a browser sign-in; a hold's call needing none goes.
        steady = flush or (job.hold_end and self._executor.signed_in(action))
        proceed = (lambda: True) if steady else (lambda: not self._stop.is_set())
        outcome = run_action(self._executor, action, store=self._store if job.writes_running else None,
                             writes_running=job.writes_running, on_stage=on_stage, proceed=proceed, **extra)
        _live_exec_finished(task, action, outcome)
        self._emit("actionResult", action.id, outcome.result, outcome.error, outcome.status)

    def _undo(self, job: _UndoJob) -> None:
        """One Undo: executor.run_undo (it never raises; "running" is saved first)."""
        outcome = run_undo(self._executor, job.action, job.record, store=self._store)
        self._emit("undoResult", job.action.id, outcome)

    def _emit(self, signal_name: str, *args: Any) -> None:
        _emit_from_worker(self._bridge, signal_name, self._stop, *args)


_CalendarWorker = _ActionWorker   # its name before it also answered, moved and cancelled events


def closed_first_text(action: ProposedAction) -> str:
    """What a card says when Jarvis closed before its hold could go out (nothing was sent)."""
    if action.kind == UNSUBSCRIBE:
        return CLOSED_FIRST_UNSUBSCRIBE_MESSAGE
    return CLOSED_FIRST_CANCEL_MESSAGE if action.kind == CANCEL else CLOSED_FIRST_MESSAGE


def _outlook_write_state(calendar: Any) -> tuple[bool, str, str]:
    """(may its cards change it now, PROBLEM_*, why not) of an Outlook calendar (outlook.OutlookCalendar.write_problem:
    files only). Signed in with the first version's read-only permissions it reads (PROBLEM_SCOPE, "Sign in again to
    let Jarvis change this account"): the card's button is Sign in; the Day view keeps reading it meanwhile."""
    try:
        problem, message = calendar.write_problem()
    except Exception as exc:  # noqa: BLE001 - only decides what a card says; the executor refuses anyway
        logger.debug("Could not check an Outlook sign-in (%s)", type(exc).__name__)
        return False, PROBLEM_FAILED, ""
    if problem == PROBLEM_SIGNED_OUT:
        return False, "", ""
    return not problem, str(problem or ""), str(message or "")


def _mail_from_problem(executor: Executor, action: ProposedAction, expected: str) -> str:
    """Why a Reply / Email may not go out now from ``expected`` (the address its card showed at the
    Send): "" when the account is ready and still that address."""
    try:
        status = executor.mail_status(action)
    except Exception as exc:  # noqa: BLE001 - treated as not ready: nothing is sent
        logger.debug("Could not check the sending account (%s)", type(exc).__name__)
        return FROM_CHANGED_NOTE
    if not expected or status.sender.casefold() != expected.casefold():
        return FROM_CHANGED_NOTE
    if not status.ready:
        return status.note or FROM_CHANGED_NOTE
    return ""


def _default_calendars(config: Config) -> dict[str, GoogleCalendar]:
    """One GoogleCalendar per account (executor.build_calendars): "personal" (the agenda,
    Calendar proposals, to-do blocks) and every [accounts.<alias>] with the calendar feature.
    The single google_token.json of older versions becomes the personal account's sign-in."""
    return build_calendars(config)


def _default_calendar(config: Config) -> GoogleCalendar:
    """The personal account's calendar."""
    return _default_calendars(config)[DEFAULT_ACCOUNT]


def agenda_read_title(aliases: Sequence[str]) -> str:
    """The LIVE step of an agenda read, naming the calendars it asks by account name only: "Agenda: read the personal
    calendar (read only)", or "Agenda: read the calendars (personal, school) (read only)"."""
    names = [str(alias) for alias in aliases if alias] or [DEFAULT_ACCOUNT]
    if len(names) == 1:
        return f"Agenda: read the {names[0]} calendar (read only)"
    return f"Agenda: read the calendars ({', '.join(names)}) (read only)"


def _agenda_sort_key(event: Any) -> tuple[datetime, int, str]:
    """The agenda's order (gcal's): by start, an all-day event first on its day (local midnight)."""
    title = str(getattr(event, "title", "") or "").casefold()
    start = getattr(event, "start", None)
    if start is not None:
        return (start if start.utcoffset() is not None else start.astimezone()), 1, title
    day = getattr(event, "all_day_start", None) or date(2000, 1, 1)
    return datetime.combine(day, datetime.min.time()).astimezone(), 0, title


def _agenda_fetch_range(now: datetime, agenda: AgendaConfig) -> tuple[datetime, datetime]:
    """One list_events range for both panels: today 00:00 to the end of the agenda day or the
    deadline horizon, whichever is later."""
    _, start, end = agenda_window(now, agenda.evening_from_hour)
    _, today, _ = agenda_window(now, 24)   # 24: always today's bounds
    return min(start, today), max(end, now + timedelta(days=agenda.deadline_days))


def _agenda_rows(events: Sequence[CalendarEvent], now: datetime, start: datetime,
                 end: datetime, hour24: bool = False, *,
                 records: dict[str, Any] | None = None) -> list[hud.AgendaRowInfo]:
    """The Day view's rows. With ``records`` (meeting recording on, nothing recording) a timed meeting on now or later
    gets a Record button: its key goes into ``records`` with the event (the click opens that meeting's start card)."""
    rows = []
    for index, event in enumerate(ordered_events(events_in_window(events, start, end), now)):
        row = event_rows([event], now, hour24=hour24)[0]
        key = ""
        if records is not None and event.start is not None and row.state != hud.AGENDA_PAST:
            wall = event.start.astimezone(now.tzinfo) if now.tzinfo is not None else event.start
            if row.state == hud.AGENDA_NOW or wall.date() == now.date():      # today's meetings only
                key = f"row{index}"
                records[key] = event
        rows.append(hud.AgendaRowInfo(row.time_text, row.title, row.meta, row.state, record=key))
    return rows


def _deadline_rows(deadlines: Sequence[Deadline], now: datetime) -> list[hud.DeadlineRowInfo]:
    rows = []
    for item in deadlines:
        text, urgency = due_label(item.due, now)
        rows.append(hud.DeadlineRowInfo(item.title, item.source, text, urgency))
    return rows


def _next_days(days: int) -> str:
    """"next 14 days" / "next day" (the empty DEADLINES line)."""
    return "next day" if days == 1 else f"next {days} days"


def _normalize_run(value: Any) -> str | None:
    text = str(value).strip().upper() if value else ""
    return text if text in ("AM", "PM") else None


def _launch_kind(launch: str | None, *, now_mode: bool, ask_mode: bool, expected_run: str | None,
                 classic: bool = False) -> str:
    """``launch`` when it is one of LAUNCH_KINDS; else derived from the older arguments: ``now_mode``
    READ, ``ask_mode`` OPEN, an expected run SCHEDULED, nothing OPEN (in the classic mode, where a
    plain start used to show the prompt, nothing is SCHEDULED: the prompt without a run, as before).
    The app always passes ``launch``; the derivation keeps older constructors working."""
    if launch in LAUNCH_KINDS:
        return str(launch)
    if launch is not None:
        logger.warning("Unknown launch kind %r; deriving it from the other arguments", str(launch)[:20])
    if now_mode:
        return LAUNCH_READ
    if ask_mode:
        return LAUNCH_OPEN
    return LAUNCH_SCHEDULED if expected_run or classic else LAUNCH_OPEN


def _ready_headline(run: str | None) -> str:
    return f"Your {run} briefing is ready. Hear it now?" if run else "Your briefing is ready. Hear it now?"


def _split_startup_error(error: str) -> tuple[str, str]:
    """(headline, detail): the first sentence of a startup error and the rest.

    "Notion page ID missing. Add BRIEFING_PAGE_ID ..." -> ("Notion page ID missing.", "Add BRIEFING_PAGE_ID ...").
    """
    head, separator, rest = error.partition(". ")
    if not separator:
        return error, ""
    return head + ".", rest.strip()


def _startup_error_chip(error: str) -> str:
    """"Notion: token missing (see README)" for the header's notion chip."""
    headline = _split_startup_error(error)[0].rstrip(".")
    return f"Notion: {headline.removeprefix('Notion ')} (see README)"


def _describe_poll(result: PollResult) -> str:
    if result.stopped:
        return "stopped"
    if result.timed_out:
        return "gave up waiting for a fresh briefing"
    if result.error is not None:
        return f"error: {result.error}"
    return "fresh" if result.freshness is not None and result.freshness.fresh else "done"


def _clock_text(moment: datetime, now: datetime, hour24: bool = False) -> str:
    """"10:04 AM" (or "10:04" with ``hour24``) in ``now``'s time zone, like the HUD clock."""
    try:
        local = moment.astimezone(now.tzinfo) if now.tzinfo is not None else moment
    except (TypeError, ValueError, OverflowError):
        local = moment
    return format_time(local, hour24=hour24)


def _short_updated(header: BriefingHeader, now: datetime, hour24: bool = False, *,
                   compact: bool = False) -> str:
    """"today 10:04 AM", "yesterday 11:31 PM", "Oct 2 9:00 AM" or "not yet" (STATUS telemetry).

    ``hour24``: "today 10:04", "yesterday 23:31", "Oct 2 09:00". ``compact``
    names yesterday by its weekday ("Mon 11:31 PM") and an older day by its
    date alone ("Oct 2"), for a narrow STATUS column.
    """
    updated = header.updated_at
    if updated is None:
        return "not yet"
    try:
        local = updated.astimezone(now.tzinfo) if now.tzinfo is not None else updated
        days = (now.date() - local.date()).days
    except (TypeError, ValueError, OverflowError):
        return "unknown"
    clock = format_time(local, hour24=hour24)
    if days == 0:
        return f"today {clock}"
    if days == 1:
        return f"{_WEEKDAYS[local.weekday()]} {clock}" if compact else f"yesterday {clock}"
    day = f"{_MONTHS[local.month - 1]} {local.day}"
    return day if compact else f"{day} {clock}"


_MODE_ACTIVITY_WORDS = {MODE_PLAN: "a plan block", MODE_PREP: "a prep reply", MODE_NUDGE: "a follow-up reply"}


def _activity_title(action: ProposedAction) -> str:
    """``action``'s title for an ACTIVITY row: cut to one line for key=value kinds (Calendar as before).
    A planner mode's card (the productivity bundle) is named by its kind only: ACTIVITY never holds a
    block title or a subject from the bundle (spec 14), nor from a meeting summary."""
    if action.mode == MODE_MEETING:
        return "a block from a meeting" if action.kind == CALENDAR else "a meeting follow-up"
    if action.mode in _MODE_ACTIVITY_WORDS:
        return _MODE_ACTIVITY_WORDS[action.mode]
    return _short(action.title, _ACTIVITY_TITLE_CHARS) if action.structured else action.title


def _card_options(action: ProposedAction, view: CardView) -> dict[str, Any]:
    """ActionCard keyword arguments for ``view`` (a CardView of ``action``)."""
    options: dict[str, Any] = {"approve_text": view.approve_text or "Approve", "body": view.body,
                               "open_text": view.open_text, "copy_text": view.copy_text,
                               "title_lines": 2 if action.structured else 0, "deny_text": view.deny_text}
    if action.source == SOURCE_CAPTURE:
        options["open_text"] = CAPTURE_SOURCE_TEXT     # its kept copy in Jarvis's own viewer (never a link)
    if action.sends_mail:
        # A Reply / Email: FROM and the recipients' chips, the text as sent (line breaks kept,
        # links highlighted, 10 lines), Edit; the right-hand button reads Send, Retry or Done.
        options.update(edit_text=EDIT_LINK_TEXT, mail=True, body_lines=view.body_lines,
                       body_links=body_links(action.body), approve_alternatives=(SEND_TEXT, DONE_TEXT))
        return options
    if view.editable:
        # An RSVP, Move or Cancel: the check line, and Edit in a place that shows Sign in instead
        # while its account is blocked, or Google's own "Open event" when the line has no link.
        options.update(edit_text=EDIT_LINK_TEXT, check_line=view.check, sign_in_text=SIGN_IN_LINK_TEXT,
                       event_text="" if view.open_text else hud.OPEN_EVENT_TEXT)
    return options


def _review_digest(subject: str, body: str) -> str:
    """What a review in the Edit dialog covered: the subject and the message as the card has them
    (whitespace as an edit keeps it). A digest, in memory only."""
    subject = " ".join(str(subject or "").split())
    body = str(body or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    return hashlib.sha256(f"{subject}\0{body}".encode("utf-8", "surrogatepass")).hexdigest()


def _for_button(note: str, button: str) -> str:
    """A Reply / Email note's "click Send ..." in the words of the button the card shows (Retry)."""
    return re.sub(r"\bclick Send\b", f"click {button}", note) if button and button != SEND_TEXT else note


@dataclasses.dataclass
class _SendHold:
    """The hidden hold of one approved Reply, Email or Cancel: its card shows "Sent" / "Cancelled" with
    Undo at once, and nothing goes to Google before the hold ends ([actions] undo_seconds; no number is
    ever shown). It goes on while the window is minimised or the session locked."""

    action: ProposedAction       # exactly what will be carried out (the Edit dialog's changes included)
    deadline: float              # time.monotonic() when it ends
    started: float               # time.monotonic() of the click that started it (Undo's double-click guard)
    sender: str = ""             # a Reply / Email: the From address its card showed (it goes out only from it)
    task: Any = _live.NO_TASK    # its LIVE view task (live.LiveTask)


@dataclasses.dataclass
class _Batch:
    """Add all while it runs (mail extras, part 1): the confirmed cards' ids in card order, carried out one at a time
    through the card's own path. Memory only."""

    ids: list[str]
    rows: dict[str, Any] = dataclasses.field(default_factory=dict)   # id -> the confirmed batch.Row (what it adds)
    added: int = 0
    index: int = 0               # the next card to start
    current: str = ""            # the card being added now ("" between two cards)
    stop: bool = False           # the owner's Stop: it ends after the card being added now


@dataclasses.dataclass
class _UndoOffer:
    """A calendar change Jarvis made (an added event or block, an answer, a move) whose card offers Undo:
    for UNDO_WINDOW_S or until the card is cleared. Memory only."""

    action: ProposedAction       # what was carried out
    record: Any                  # executor.UndoRecord: exactly what the Undo reverses
    until: float                 # time.monotonic() when the Undo goes
    shown: float                 # time.monotonic() when it appeared (Undo's double-click guard)
    at: datetime                 # when the change was made (the card's "ADDED - 2:41 PM")
    note: str = ""               # why the last Undo did not go through (its Undo then says Retry)


def _couldnt_words(action: ProposedAction) -> str:
    """"Couldn't move Project sync"; an Unsubscribe's own title reads on ("Couldn't unsubscribe from Acme Deals")."""
    title = _kind_title(action)
    if action.kind == UNSUBSCRIBE and title[:1].isupper():
        return f"Couldn't {title[:1].lower()}{title[1:]}"
    return f"Couldn't {_VERBS.get(action.kind, 'do')} {title}"


def _action_phrase(action: ProposedAction) -> str:
    """"Accept Speaker series", "Move Project sync", "Cancel Study group", "Add Project sync",
    "Add a block for Problem set 3", or a Reply's / Email's subject (activity rows)."""
    title = _activity_title(action)
    if action.kind == CALENDAR:
        return f"Add {title}"
    if action.kind == TODO:
        return f"Add a block for {title}"
    if action.kind in (REPLY, EMAIL, UNSUBSCRIBE):   # an Unsubscribe's title says it ("Unsubscribe from Acme Deals")
        return _kind_title(action)
    if action.kind == RSVP:
        verb = {"yes": "Accept", "no": "Decline", "maybe": "Answer maybe to"}.get(action.field("answer"), "Answer")
        return f"{verb} {title or 'an invitation'}"
    verb = "Move" if action.kind == MOVE else "Cancel"
    return f"{verb} {title or 'a meeting'}"


def _kind_title(action: ProposedAction) -> str:
    """``action``'s title for an ACTIVITY row, or what it is when the line has no title."""
    title = _activity_title(action)
    if title:
        return title
    return {RSVP: "an invitation", MOVE: "a meeting", CANCEL: "a meeting", REPLY: "a reply",
            EMAIL: "an email"}.get(action.kind, action.kind)


def _card_detail(action: ProposedAction, view: CardView, today: Any) -> str:
    """The card's detail line: a Reply / Email shows only when it is due ("Due tomorrow"), since
    its recipients are chips; every other card its CardView detail."""
    if not action.sends_mail:
        return view.detail
    words = due_words(action, today)
    return words[:1].upper() + words[1:]


def _adds_event(action: ProposedAction) -> bool:
    """A Calendar event or a Todo's block (added to the personal calendar)."""
    return action.kind in (CALENDAR, TODO)


def _recipient_count(count: int) -> str:
    return f"{count} recipient" + ("" if count == 1 else "s")


def _time_texts(action: ProposedAction, hour24: bool = False) -> tuple[str, str, str]:
    """A Move's new time for the Edit dialog, on the app's clock: ("2026-10-08", "2:00 PM",
    "3:00 PM"), or "14:00" / "15:00" with ``hour24``; empty otherwise."""
    if action.kind != MOVE or action.start is None or action.end is None:
        return "", "", ""

    def clock(moment: datetime) -> str:
        if hour24:
            return moment.strftime("%H:%M")
        return f"{(moment.hour % 12) or 12}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"

    return action.start.date().isoformat(), clock(action.start), clock(action.end)


def _remove_audio_dir_after(workers: threading.Thread | Sequence[threading.Thread] | None, audio_dir: Path) -> None:
    """Delete ``audio_dir`` again once the speech workers (the briefing's "tts-worker" and Jarvis's
    own "tts-say") have finished the job they are running.

    After stop() a worker still completes its current job, which writes
    into (and may recreate) the folder after shutdown removed it, and the media
    players can keep the last file open for a moment after they stopped. This
    non-daemon thread keeps the process alive for at most
    _AUDIO_CLEANUP_WAIT_S + _AUDIO_RELEASE_WAIT_S so no file outlives the app.
    """
    if workers is None:
        threads: list[threading.Thread] = []
    elif isinstance(workers, threading.Thread):
        threads = [workers]
    else:
        threads = list(workers)

    def run() -> None:
        deadline = time.monotonic() + _AUDIO_CLEANUP_WAIT_S
        for worker in threads:
            worker.join(max(0.0, deadline - time.monotonic()))
        deadline = time.monotonic() + _AUDIO_RELEASE_WAIT_S
        shutil.rmtree(audio_dir, ignore_errors=True)
        while audio_dir.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
            shutil.rmtree(audio_dir, ignore_errors=True)
        if audio_dir.exists():
            logger.debug("Could not remove the audio folder %s; the next start cleans it up",
                         audio_dir.name)

    threading.Thread(target=run, name="audio-cleanup", daemon=False).start()


def _with_picked_voice(config: Any) -> Any:
    """``config`` with Settings > Voice's pick (the data folder's voice.json) as [voice] local_voice, while the voice is
    made on this PC; ``config`` itself when nothing was picked or the pick can't apply."""
    try:
        if getattr(getattr(config, "voice", None), "engine", "") != LOCAL:
            return config
        from . import local_voice

        picked = local_voice.VoicePick(Path(config.data_dir) / local_voice.PICK_FILE).get()
        if not picked or picked == config.voice.local_voice:
            return config
        return dataclasses.replace(config, voice=dataclasses.replace(config.voice, local_voice=picked))
    except Exception:  # noqa: BLE001 - the voice in config.toml, as before
        return config


def _remove_old_sessions(root: Path, keep: Path) -> None:
    """Best-effort removal of audio folders left behind by earlier runs (older than 12 h)."""
    try:
        candidates = [path for path in root.glob("session-*") if path.is_dir() and path != keep]
        for path in candidates:
            if time.time() - path.stat().st_mtime > _SESSION_MAX_AGE_S:
                shutil.rmtree(path, ignore_errors=True)
                logger.debug("Removed old audio folder %s", path.name)
    except OSError as exc:
        logger.debug("Could not clean old audio folders: %s", exc)


# --------------------------------------------------------------------------
# The LIVE view's steps of approved cards and briefing fetches (on screen only; quiet)
# --------------------------------------------------------------------------

_LIVE_KIND_WORDS = {CALENDAR: "Add event", TODO: "Add block", RSVP: "RSVP", MOVE: "Move", CANCEL: "Cancel",
                    REPLY: "Reply", EMAIL: "Email"}


def _live_action_title(action: ProposedAction) -> str:
    """"Reply work: Re: Budget", "Move work: Project sync", "Add event: Dentist"."""
    word = _LIVE_KIND_WORDS.get(action.kind, action.kind.capitalize())
    title = action.title or _kind_title(action)
    if action.kind in (CALENDAR, TODO):
        return f"{word}: {title}"
    return f"{word} {action.account}: {title}" if action.account else f"{word}: {title}"


@_live.quiet()
def _live_hold_ended(hold: _SendHold, summary: str = "sending now") -> None:
    hold.task.find(_live.ACTION_HOLD).done(_live.STATUS_OK, summary=summary)


@_live.quiet()
def _live_hold_end(hold: _SendHold, status: str, word: str, summary: str, *, task_summary: str = "") -> None:
    """The hold ended without a call (Undo, the sending account changed, Jarvis closed)."""
    task = hold.task
    task.find(_live.ACTION_HOLD).done(status, status_text=word, summary=summary)
    task.finish(status, status_text=word, summary=task_summary or summary)


def _without_ids(text: str) -> str:
    """A fetch error for the LIVE view: any Notion page or block id it quotes is left out."""
    return _NOTION_ID_RE.sub("[id not shown]", text)


@_live.quiet()
def _live_fetch_task(stream: _live.LiveStream, poll_run: str | None) -> Any:
    """A briefing fetch's compact LIVE view task (the page id is never shown: it is in .env)."""
    task = stream.task(_live.TASK_BRIEFING, f"{poll_run} briefing from Notion" if poll_run else "Briefing from Notion",
                       compact=True)
    fields = [("Waiting for", f"the {poll_run} run")] if poll_run else []
    task.step(_live.BRIEFING_FETCH, "Read the briefing page in Notion (read only)", fields=fields)
    return task


@_live.quiet()
def _live_exec_refused(task: Any, problem: str) -> None:
    task.step(_live.ACTION_CHECKS, "Last checks before the call", status=_live.STATUS_BLOCKED, summary=problem)
    task.finish(_live.STATUS_BLOCKED, summary=problem)


@_live.quiet()
def _live_exec_finished(task: Any, action: ProposedAction, outcome: Any) -> None:
    """The approved card's LIVE view task ends as run_action did."""
    status = outcome.status
    if status in (STATUS_CREATED, STATUS_EXISTS, STATUS_SENT) and outcome.result is not None:
        words = outcome.result.result_text or result_text(action, status) or {
            STATUS_CREATED: "Added", STATUS_EXISTS: "Already on the calendar"}.get(status, "Done")
        task.finish(_live.STATUS_OK, summary=words)
    elif status == STATUS_UNKNOWN:
        task.finish(_live.STATUS_WARN, status_text="UNKNOWN",
                    summary="it may have happened - check Sent mail / the calendar before retrying")
    else:
        task.finish(_live.STATUS_FAILED, summary=str(outcome.error or "") or "it did not happen")


@dataclasses.dataclass
class _SayStream:
    """One Ask's say as it is written (memory only, never logged): its run, what the band shows of it, what Jarvis began
    saying the moment it was whole ("" when nothing was) and whether it is whole."""

    seq: int
    number: int = 0
    shown: str = dataclasses.field(default="", repr=False)
    early: str = dataclasses.field(default="", repr=False)
    complete: bool = False
    head: str = dataclasses.field(default="", repr=False)   # its first sentence, said while the rest was still written
    head_tried: bool = False                               # that sentence was looked at (said, or not fit to say alone)
    rest: str = dataclasses.field(default="", repr=False)  # what was said after ``head`` when the say was whole


class AppController(QObject):
    """State machine behind the window: prompt -> (snoozed ->) reading -> quit.

    A launch for a newer run takes the reading screen back to the prompt once
    nothing is playing there. Proposed actions are shown as cards. There is no
    visible countdown (the owner's decision of 2026-10-17): Approve creates an
    event, Add block a Todo's block, Accept / Decline / Maybe and Move answer
    an invitation or move an event at once, and the card then shows its result
    (ADDED / ACCEPTED / MOVED and the time) with Undo beside it for 10 minutes
    or until the card is cleared; Undo reverses exactly that change through
    the same account (only the owner's click on it; never voice, never by
    itself), unless the event is gone or changed since. Send (a Reply or
    Email) and Cancel event show Sent / Cancelled with Undo at once while the
    call waits a hidden hold (``[actions] undo_seconds``); Undo during the hold
    sends nothing; the hold goes on when the window is minimised, and Jarvis
    closing sends it at once. An event change goes only after the card shows
    Google's own view of that event, its check line read by id, and that view
    allows it; a Reply or Email only once its account is signed in and its
    card shows From, every new recipient was ticked on the card and a long
    message was read in Edit. "running" is saved before that call; a call that may or may not
    have happened shows UNKNOWN with Retry and is never retried by itself.
    Each account signs in only on a click (a card's Sign in, Approve or Send,
    the agenda's Connect). Edit changes such a card in memory, and what the
    card shows is what is carried out. The other proposals are hand-offs:
    Open (an allowlisted link, only on a click), Copy (the drafted text to the
    clipboard), Done and Deny; nothing is sent.
    ``calendar_factory(config)`` builds the calendar clients (tests inject a
    fake): one calendar (the personal account's) or a mapping alias ->
    calendar; ``sender_factory(config)`` the Gmail senders (a mapping alias ->
    sender). Without either, both are built from one Google account per alias
    (one sign-in each); with only one of them injected, the other is empty
    (tests never reach a real account). Neither is called when ``[calendar]
    enabled`` is false (Google is off). An Approve
    or Deny within ``_DECISION_CLICK_GUARD_S`` of the previous one is ignored;
    ``click_clock`` (seconds, monotonic; default ``time.monotonic``, looked up
    at each click so tests may also patch it) times that. While an approval
    (or the agenda's Connect sign-in) runs, the other cards are locked.

    The reading screen's agenda (TODAY / TOMORROW and the calendar part of
    DEADLINES) is read on the calendar worker when the reading screen opens,
    every 10 minutes while it is visible, after a sign-in and after an
    Approve; it never signs in by itself. ``slots`` and ``run_state`` record
    which scheduled briefing was shown and answered (for the catch-up launch).

    Ask Jarvis (``[ask] enabled``; ask_ui.AskController) adds the command bar to
    the reading screen and a ``claude`` chip to its header. Its proposals are
    cards like the briefing's (an ASK group above the BRIEFING one; one list
    per source, merged for the cards), never read out with the briefing, and
    carried out only through the same click, Undo and executor path.
    ``ask_factory(config, calendars, senders, accounts)`` builds the planner
    (tests inject a fake; the app's runs the owner's own Claude Code).
    ``ask_mode`` (``--ask``): open the reading screen with the bar focused,
    without playing the briefing or settling a scheduled slot.

    ``launch`` (models.LAUNCH_*) says how this start was asked for; None derives
    it from the older arguments (``now_mode`` READ, ``ask_mode`` OPEN,
    ``expected_run`` SCHEDULED, else OPEN). OPEN shows the assistant screen on
    its JARVIS tab with a greeting; READ reads at once on the BRIEFING tab;
    SCHEDULED waits invisibly (STATE_WAITING) for the run's fresh briefing,
    then shows it without taking the focus and announces it once ("Sir, your
    AM briefing is ready to view."), or with ``[assistant] scheduled_prompt``
    shows the classic "Hear it now?" prompt. A briefing nobody has viewed is
    NEW (badge, speech line, STATUS, tray) until its BRIEFING tab is seen in
    the active window or it is played; announced and viewed briefings are
    remembered in ``run_state`` (in memory without one). Jarvis's own words go
    to the JARVIS conversation and to ``voice`` (speech.Voice: a SilentVoice
    unless ``voice_factory(controller)`` builds one; the real voice is made by
    ``start()`` only). ``locked()`` says whether the session is locked (an
    announcement waits for the unlock).

    Page pictures of web research (``[live] page_snapshots``, with ``[live]
    enabled``): a snapshot_engine.PageSnapshotter, or what
    ``snapshot_factory(controller)`` builds (tests inject a fake: no web
    engine), is handed to the Ask planner; an Ask's Cancel stops its pictures,
    LIVE's Clear drops the ones nobody would see, and quitting stops them all.

    Jarvis on your desktop (``[desktop] enabled``; desktop_ui.DesktopController, ``desktop``): the Dock's Desktop
    (and the Find list's) hides the window - never closes it - and shows the HUD (``desktop_factory(config)`` makes
    its windows; tests pass one with a fake native seam). The HUD is a sub-state of STATE_READING
    (``_hud_active()``): nothing comes forward by itself meanwhile (no force_foreground, no synthetic Alt), an
    automatic screen change only records the screen the window comes back on, Live never opens by itself, the
    offers and the announcement take the toast path, and the HUD counts as present (the agenda, the start-up).
    Bring Jarvis back, a chip, the tray's Bring Jarvis back or the toast's click bring the window back - not a
    restore, so no greeting. The keys (SPEC 9; ``handle_activation``): the window key on the HUD brings the window
    back; the HUD key (the hotkey agent's "desktop" message; ``desktop_launch``: --hud, it started Jarvis) goes onto
    the HUD from any state of the window with the HUD's bar taking the keyboard, gives the bar the keyboard on the
    HUD, and goes back to the window when the bar has it; while Jarvis is in control (Phase 3) both are ignored. Ask
    is bound to the HUD's bar while the HUD shows (AskController.set_bar): a request typed there runs as the window's
    would, its cards go to Approvals and the HUD's caption says only Jarvis's own words. A desktop request typed
    there (or in the window's bar, which goes onto the HUD first) goes to the desktop thread (desktop_ui: its local
    route opens on this PC, anything else is ONE desktop planner run whose checked plan is carried out through the
    desktop thread; ``desktop_backend()`` makes that thread's backend - the real one by default); what came of it
    floats beside the window it opened as result cards (desktop_results; ``desktop_window_api``: the window seam
    their winwatch uses - None: winwatch's default). Before the owner's Turn on (THE CONSENT GATE, stored in
    assistant.json), the Dock's and the Find list's Desktop, the HUD key, a --hud start and a typed desktop request
    show the first-run "Jarvis on your desktop" card in the window instead (desktop_view.ConsentCard); Settings >
    Desktop shows "Your OK" and has Turn off. P2.5's focus mode keeps Jarvis quiet while it runs (``_focus_quiet``):
    his toasts and voice are held and the offers see no activity; when it ends - at its end, by the focus chip's Undo,
    by Undo all or by a Turn off (``focusChanged``) - the newest toast and the last few sentences come back and the
    offers tick again. The owner's own timers still end with their toast.

    Quiet during calls ([voice] quiet_in_calls, on by default; smaller items part 7): from start() on, calls.CallWatch
    asks every 3 s whether another app uses the microphone (``call_probe`` replaces that read: tests). While it does
    (``_call_quiet``) his voice is captions only, as while a meeting records (nothing kept for later); the soft sounds
    and the timers' and reminders' end sounds keep quiet (their toasts still show); "Hey Jarvis" pauses; a standing
    line waits; a scheduled briefing's arrival waits for the call's end (within the catch-up window); Home's resting
    line says "You're on a call, sir: I'll keep to captions." (shown, never said).
    """

    call_probe: Callable[[], bool] | None = None     # quiet during calls: None is calls.py's registry read
    _call_watch: Any = None
    _call_timer: QTimer | None = None
    _call_arrival_held = False                      # a scheduled arrival waits for the call's end
    _call_deadline: QTimer | None = None            # ... at most until the catch-up window closes

    def __init__(self, config: Config, client: NotionClient, *, expected_run: str | None,
                 now_mode: bool, startup_error: str | None = None, volume: float = 1.0,
                 now_func: Callable[[], datetime] = _local_now,
                 calendar_factory: Callable[[Config], Any] | None = None,
                 sender_factory: Callable[[Config], Any] | None = None,
                 action_store: ActionStore | None = None,
                 click_clock: Callable[[], float] | None = None,
                 slots: Mapping[str, str] | None = None,
                 run_state: RunState | None = None,
                 on_shutdown: Callable[[], Any] | None = None,
                 ask_factory: Callable[..., Any] | None = None,
                 ask_mode: bool = False,
                 launch: str | None = None,
                 voice_factory: Callable[[Any], Voice] | None = None,
                 locked: Callable[[], bool] | None = None,
                 prefs: AssistantPrefs | None = None,
                 snapshot_factory: Callable[[Any], Any] | None = None,
                 desktop_factory: Callable[[Any], Any] | None = None,
                 desktop_launch: bool = False,
                 desktop_backend: Callable[[], Any] | None = None,
                 desktop_window_api: Any = None,
                 agent_factory: Callable[..., Any] | None = None,
                 board_factory: Callable[[Any], Any] | None = None) -> None:
        super().__init__()
        self.config = _with_picked_voice(config)   # Settings > Voice's pick (voice.json) wins over [voice] local_voice
        # The new look's board (desk_ui; [look] board): ``board_factory(parent)`` makes its one view (None: the real
        # board.view.BoardView - never on a test platform, where Home then stays as it was).
        self._board_factory = board_factory
        self.client = client
        self._on_shutdown = on_shutdown   # e.g. an exit watchdog (the app passes one; tests do not)
        self._desktop_launch = bool(desktop_launch)   # --hud (the HUD key started Jarvis): onto the HUD once ready
        # The desktop's backend (made on the desktop thread at the first desktop request; None: the real one, which
        # refuses to be made while the tests run - they pass a fake).
        self._desktop_backend = desktop_backend
        # The window seam the result cards' winwatch uses (None: desktop.winwatch's default - nothing while the tests
        # run; tests and the harness pass a fake over pretend windows).
        self._desktop_window_api = desktop_window_api
        self._desktop_consent_card: Any = None        # the first-run "Jarvis on your desktop" card (made at first use)
        self._desktop_consent_later = ""              # p2r-6: the updated card asked for on the HUD: at the way back
        self._desktop_settings: Any = None            # Settings > Desktop's own part (Turn off)
        self._snapshot_factory = snapshot_factory   # tests: a fake page snapshotter (no web engine)
        self.expected_run = _normalize_run(expected_run)
        self.now_mode = bool(now_mode)
        self.ask_mode = bool(ask_mode)
        self.launch = _launch_kind(launch, now_mode=self.now_mode, ask_mode=self.ask_mode,
                                   expected_run=self.expected_run, classic=config.assistant.scheduled_prompt)
        self.startup_error = startup_error
        self.state = STATE_IDLE
        self._minimized = False            # the window is minimized (_on_window_state)
        self._now = now_func
        self._click_clock = click_clock
        # Scheduled run times ({"AM": "10:12", "PM": "23:42"}) and where answers are
        # remembered for the catch-up launch; without a run state nothing is recorded.
        self.slots: dict[str, str] = dict(slots or {})
        self.run_state = run_state
        self._closing = threading.Event()
        self._shut_down = False
        self._bridge = _Bridge(self)
        # The LIVE view's event stream ([live]; memory only): created before the Ask controller.
        live_config = getattr(config, "live", None)
        self.live = _live.LiveStream(enabled=bool(getattr(live_config, "enabled", True)),
                                     keep_text=bool(getattr(live_config, "text", True)),
                                     hour24=bool(config.display.hour24),
                                     pictures=bool(getattr(live_config, "pictures", True)))
        self._volume = volume
        # [ui] motion (lively / calm / off; Windows' "Show animations" off counts as off), set before the window.
        holo.set_motion_level(getattr(getattr(config, "ui", None), "motion", holo.MOTION_LIVELY))
        self.window = BriefingWindow(config.prompt.later_short_minutes, config.prompt.later_long_minutes)
        self.window.reading.arm_startup()   # the app started: its first showing plays the start-up
        self.window.set_hour24(config.display.hour24)
        self.window.set_clock(now_func)
        self.player = self._create_player()
        self.tray: QSystemTrayIcon | None = None
        self._tray_menu: QMenu | None = None
        self._tray_quit_action: Any = None
        self._tray_back_action: Any = None   # Bring Jarvis back ([desktop]; shown only on the desktop HUD)
        self._tray_wake_action: Any = None   # Listen for "Hey Jarvis" (wake_ui; only with the talk)
        self._tray_mark = ""                 # the tray icon's mark ("Hey Jarvis": listening / a problem)
        self._tts: TtsWorker | None = None
        self._audio_dir: Path | None = None
        if action_store is None:
            action_store = ActionStore(config.data_dir / ACTIONS_FILE)
        self._store = action_store
        self._todo_done = todo_done.TodoDoneStore(Path(config.data_dir) / todo_done.TODO_DONE_FILE)   # ticked deadlines
        self._calendars: dict[str, Any]
        self._senders: dict[str, Any]
        self._google_accounts: dict[str, Any] = {}   # build_accounts' (no factories): shared by Ask's readers
        self._calendars, self._senders = self._create_google(calendar_factory, sender_factory)
        # The Outlook accounts ([accounts.<alias>] backend "microsoft"): their sign-ins, calendars, mail readers and
        # senders, kept apart from the Google ones; their events join the agenda's read, and their cards go to the
        # executor's Outlook backends (outlook_actions) through the same Approve / Send.
        self._outlook_senders: dict[str, Any] = {}
        self._outlook_accounts, self._outlook_calendars, self._outlook_readers = self._create_outlook()
        self._outlook_unread: dict[str, list[Any]] = {}   # alias -> unread headers (memory only; the canvas's Now)
        self.calendar = self._calendars.get(DEFAULT_ACCOUNT)   # the agenda's and Calendar proposals'
        self._history = recipient_history(config)   # whom Jarvis sent to (recipients.json; read on use)
        outlook_backends = ({"outlook_calendars": self._outlook_calendars, "outlook_senders": self._outlook_senders}
                            if self._outlook_accounts else {})
        self._executor = build_executor(config, self._calendars, self._senders, history=self._history,
                                        now=now_func, **outlook_backends)
        self._calendar_worker: _ActionWorker | None = None
        self._init_fetch_state()
        self._init_script_state()
        self._init_action_state()
        self._init_agenda_state()
        self._init_talk_state(prefs, locked)
        self._init_timers()
        self._connect_signals()
        self._init_conversation()                       # the last day's conversation (conversation.json)
        self._init_live_view()
        self._init_memory_state()
        self.ask: Any = self._create_ask(ask_factory)   # ask_ui.AskController, or None while [ask] is off
        self.instant: Any = self._create_instant()      # [instant]: Jarvis's own answers and timers, or None
        self._create_memory()                           # the productivity bundle's memory (needs Ask)
        self.productivity: Any = self._create_productivity()   # the bundle's day read and offers (needs Ask)
        self.meetings: Any = self._create_meetings()    # [meetings]: the meeting recorder, or None while it is off
        self._init_desktop(desktop_factory)             # [desktop]: the Dock's Desktop, Settings > Desktop, the HUD
        self.task_feed: Any = None                     # the task's panel and cards (agent_feed), with the agent
        self.site_signins: Any = self._create_site_signins()   # Settings > LIVE and privacy: sites used signed in
        self.rundown: Any = self._create_rundown()      # [briefing] rundown: the short spoken briefing and its board group
        self.blocks: Any = blocks_ui.BlocksController(self)   # the rundown as blocks on the BRIEFING screen (blocks_ui)
        self.agent: Any = self._create_agent(agent_factory)   # [agent]: a task worked through, or None while it is off
        self.talk: Any = self._create_talk()            # [talk]: the talk key's listening, or None while it is off
        self.wake: Any = self._create_wake()            # "Hey Jarvis" (wake_ui) beside the talk, or None without it
        self.voice_download: Any = self._create_voice_settings()   # [voice] engine "local": Settings > Voice's part
        self.outlook_connect: Any = self._create_outlook_settings()   # Settings > Accounts' Outlook part, or None
        self.standing: Any = self._create_standing()    # [standing]: the Agents screen and its cards, or None
        self.capture: Any = self._create_capture()      # build plan item 3: drops, pastes and the CAPTURE cards
        self.docs: Any = self._create_docs()            # build plan item 5: [docs] documents and datasheets, or None
        self.window.reading.set_find_actions(self.productivity is not None)   # offers' links in the Find list
        # Jarvis's own voice: silent unless injected; start() builds the real one ([assistant] speak).
        self._voice_injected = voice_factory is not None
        self.voice: Voice = voice_factory(self) if voice_factory is not None else SilentVoice()
        self.window.set_speaker_available(bool(config.assistant.speak))
        self._sync_speaker()
        self._init_hologram()
        self._say_network_use()                         # the canvas's engine start never opens a usable gate
        self.look: Any = self._create_look()            # the new look: the soft sounds and Settings > Look

    def _init_hologram(self) -> None:
        """Round 1 of the hologram: the orbs stop while the session is locked (the existing probe,
        polled while an orb moves) and rest deeper after two quiet minutes (any input wakes them);
        Settings names where config.toml and the data folder are."""
        orb_mod.set_lock_probe(self._locked)        # the lock screen check the announcements use
        reading = self.window.reading
        reading.settings_page.set_paths(str(self._config_path()), str(self.config.data_dir))
        reading.settings_page.set_config(self.config)         # shown; config.toml is never written back
        # Smaller items part 4: Change on a comfort row writes settings.json in the data folder (used after a restart)
        reading.settings_page.set_store(overrides.SettingsStore(overrides.settings_file(self.config.data_dir)))
        reading.set_address(self.config.assistant.address)
        reading.set_greeting(self._resting_greeting())
        # Round 2, part 3b (HOLOGRAM_SPEC 16.7): quiet hours are the bundle's (no bundle: none shown), and the
        # toast is made on its first post.
        reading.set_quiet_probe(self._quiet_until_text if self.productivity is not None else None)
        self._toast_window: states_view.Toast | None = None

    # ---- the states (HOLOGRAM_SPEC 16.7) ----------------------------------------------------------------

    def _quiet_until_text(self) -> str:
        """"8:00 AM" while the bundle's quiet hours ([productivity] quiet_from / quiet_until, the offers' own
        rule) hold now, else "" (the wall time of the personal calendar's zone, as the offers use)."""
        if self.productivity is None:
            return ""
        from .ask.offers import clock_time, in_quiet_hours

        settings = self.config.productivity
        start, until = getattr(settings, "quiet_from", "22:00"), getattr(settings, "quiet_until", "08:00")
        if not in_quiet_hours(self._offer_wall(None), start, until):
            return ""
        return states_view.clock_text(clock_time(until), bool(self.config.display.hour24))

    def _waiting_view(self) -> tuple[bool, str, str]:
        """(waiting, run, readout) for the reading screen: a run due during a reading whose briefing is not in
        yet, or the run waited for in the background before its fresh briefing lands; the readout says when
        Jarvis checks ("every minute . until 10:27 AM") while he polls for it."""
        if self._pending_run and self._pending_briefing is None:
            run = self._pending_run
        elif self._keeps_polling():
            run = self._background_run or self.expected_run or ""
        else:
            return False, "", ""
        readout = ""
        if self._polling and self._fetch_poll_run == run:
            readout = states_view.waiting_readout(self._interval_text(), format_time(self._poll_deadline))
        return True, run, readout

    def _toast(self) -> states_view.Toast:
        if self._toast_window is None:
            self._toast_window = states_view.Toast()
            self._toast_window.actionClicked.connect(self._on_toast_action)
            self._toast_window.avoid = self._toast_avoid     # part 5B: never over the canvas's orb
            if getattr(self, "desktop", None) is not None:
                self.desktop.set_toast(self._toast_window)    # the desktop HUD keeps it under its bar
        return self._toast_window

    def _toast_avoid(self) -> Any:
        """Canvas part 5B (the walk's 22): while Jarvis's window shows the canvas, its orb's corner on the screen (global
        px) - the toast goes above it; None otherwise."""
        window = self.window
        reading = window.reading
        page = reading.canvas_page() if hasattr(reading, "canvas_page") else None
        if page is None or not window.isVisible() or window.isMinimized() or not reading.canvas_shown():
            return None
        from . import canvas_view

        box = canvas_view.orb_corner(page.width(), page.height())
        return QRect(page.mapToGlobal(box.topLeft()), box.size())

    def _post_toast(self, line: str, action: str, key: str) -> None:
        """Jarvis's own toast (never a Windows notification, never the focus), only where the app already
        surfaces something while the owner is elsewhere: the briefing's announcement, a prep offer that
        flashes the taskbar button, a Jarvis timer's end (P2.4: its OK only puts the toast away)."""
        if self.state == STATE_QUITTING or self._shut_down or not line:
            return
        if key != TOAST_TIMER and self._focus_quiet():
            # P2.5: focus mode holds Jarvis's toasts (the owner's own timers still say they ended): the newest comes
            # back when focus ends (_on_focus_changed), as a newer toast would have replaced it anyway.
            self._focus_toast = (line, action, key)
            logger.info("Toast held (focus mode)")
            return
        try:
            self._toast().post(line, action, key, look=self.window.reading.look())
        except Exception as exc:  # noqa: BLE001 - the window and the entry already say it
            logger.debug("No toast (%s)", type(exc).__name__)

    def _on_toast_action(self, key: str) -> None:
        """The toast's ONE action (the owner's click, so the focus may move): View opens the Briefing screen,
        Prepare brief opens Home with the prep offer's tile (its own click prepares anything). Nothing runs."""
        if self.state != STATE_READING or self._shut_down or key == TOAST_TIMER:
            return                                     # a timer's OK: the toast went; nothing else moves
        reading = self.window.reading
        if self._hud_active():
            # On the desktop HUD: the click brings the window back on the toast's screen (leave_hud comes forward on
            # this click, never with force_foreground's synthetic Alt).
            screen = {TOAST_VIEW: SCREEN_BRIEFING, TOAST_PREP: SCREEN_HOME, TOAST_AGENTS: SCREEN_AGENTS}.get(key)
            if self.desktop.leave_hud(screen) and key == TOAST_PREP:
                reading.close_moment()
                reading.show_side_tile()               # the stage with the tile, also over the desk
            return
        if key == TOAST_VIEW:
            reading.set_tab(SCREEN_BRIEFING)
        elif key == TOAST_PREP:
            reading.set_tab(SCREEN_HOME)
            reading.close_moment()
            reading.show_side_tile()                   # the stage with the prep offer's tile, also over the desk
        elif key == TOAST_AGENTS:
            reading.set_tab(SCREEN_AGENTS)
        force_foreground(self.window)

    def _config_path(self) -> Path:
        return Path(getattr(self.config, "project_root", None) or PROJECT_ROOT) / CONFIG_FILE_NAME

    def _resting_greeting(self) -> str:
        """Home's resting line: the plain greeting of the hour ("Good evening, sir.")."""
        try:
            return salutation(self._now()).text(self.config.assistant.address)
        except Exception:  # noqa: BLE001 - no greeting rather than no Home
            return ""

    def _open_config(self) -> None:
        """Settings: config.toml in the owner's editor (a file on this PC; nothing leaves it)."""
        logger.info("Settings: open config.toml")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._config_path())))

    def _open_data_folder(self) -> None:
        logger.info("Settings: open the data folder")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.config.data_dir)))

    def _init_fetch_state(self) -> None:
        self._fetch_id = 0
        self._fetch_stop: threading.Event | None = None
        self._fetch_task: Any = _live.NO_TASK      # the current fetch's LIVE view task
        self._fetch_poll_run: str | None = None
        self._fetch_attempts = 0                 # attempts finished by the current fetch
        self._poll_deadline = self._now()
        self._briefing: Briefing | None = None
        self._fetch_error: NotionError | None = None
        self._checked_at = -math.inf             # time.monotonic() of the last successful fetch
        # When the current run began waiting: freshness is judged against that day
        # too, so a PM briefing that was fresh at 23:42 is still fresh at 00:12.
        self._run_started = self._now()
        self._logged_fetch = ""                  # content key / error last written to the activity log
        self._logged_error = ""

    def _init_script_state(self) -> None:
        self._prefetch: Script | None = None     # script prepared while the prompt shows
        self._prerender_held = False             # the briefing's audio waits for the start-up line (local voice)
        self._prerender_due: tuple[Script, bool] | None = None   # what waits: the script and its include_note
        self._prerender_heard = False            # an utterance started while it waited (its end lets the audio go)
        self._prerender_began = 0.0
        self._script: Script | None = None       # frozen script on the reading screen
        self._generation = 0
        self._audio: dict[int, SectionAudio] = {}
        self._failed: set[int] = set()
        self._engine: str | None = None
        self._include_ignored = False
        self._has_played = False
        self._note = ""
        self._pending_run: str | None = None    # a newer run that launched during a reading
        self._reading_error = False              # the reading screen shows a load error
        self._audio_ready_logged = False
        self._sections_started: set[int] = set()
        self._last_section: int | None = None    # for "Read <section>" in the activity log
        self._skip_pending = False               # the next section start follows a skip or jump

    def _init_action_state(self) -> None:
        self._actions: list[ProposedAction] = []   # the cards shown: ASK + AGENTS + BRIEFING (_merged_actions)
        # One list per source (memory only; the decisions are saved by id like every card's).
        self._source_lists: dict[str, list[ProposedAction]] = {SOURCE_ASK: [], SOURCE_CAPTURE: [],
                                                               SOURCE_STANDING: [], SOURCE_BRIEFING: []}
        self._ask_busy = False                     # an Ask is planning (the orb says PLANNING)
        self._autoplay = True                      # the reading starts playing once it is shown (not --ask)
        self._reading_settled = False              # this reading answered its scheduled slot (Read now, Play)
        self._actions_key = ""                   # content key of the page the actions came from
        self._actions_lines: tuple = ()
        self._jobs: dict[str, str] = {}            # action id -> _STAGE_* while held, queued, running or undoing
        self._running: dict[str, tuple[ProposedAction, bool]] = {}   # id -> (what was sent, writes_running)
        self._send_hold: _SendHold | None = None   # at most one: the other cards are locked meanwhile
        self._batch: _Batch | None = None          # Add all while it runs (every card locked meanwhile)
        self._batch_dialog: hud.BatchConfirmDialog | None = None
        self._hold_ends: list[threading.Event] = []   # a hold's call queued at its end: set when it is over
        self._undos: dict[str, _UndoOffer] = {}    # action id -> the Undo its card offers (calendar changes)
        self._result_notes: dict[str, str] = {}    # action id -> why its Undo left the change as it is
        self._calendar_signed_in = False
        self._decision_clicked_at = -math.inf      # click clock of the last Approve / Deny click
        self._source_opened_at: dict[str, float] = {}   # action id -> click clock of its last Open
        self._connect_alias: str | None = None     # the account whose sign-in is queued or running
        self._connect_card = ""                    # the card whose Sign in / Approve started it
        self._connect_note = ""                    # why the last personal sign-in failed (the agenda line)
        self._accounts_state: dict[str, tuple[bool, str, str]] = {}   # alias -> (signed in, PROBLEM_*, message)
        self._checks: dict[str, EventCheck] = {}   # action id -> Google's view of its event (the check line)
        self._peek_seq = 0
        self._peeking: set[str] = set()            # action ids whose check is on its way
        self._hints: dict[str, str] = {}           # action id -> what its last Approve click needs next
        self._edits: dict[str, ActionEdit] = {}    # action id -> the Edit dialog's changes (memory only)
        self._carried: dict[str, ProposedAction] = {}   # action id -> what Jarvis carried out (this run)
        self._mismatch_seen: dict[str, EventCheck] = {}   # action id -> the check whose mismatch was shown
        self._dialog: hud.EditDialog | None = None
        # The first sign-in's question (is it the right Google account?) and the card that led to it.
        self._account_dialog: hud.AccountDialog | None = None
        self._confirm_card = ""
        self._confirm_action: ProposedAction | None = None
        # That question when it came up on the desktop HUD: (alias, card id, action), asked once the window is back.
        self._account_ask_later: tuple[str, str, ProposedAction | None] | None = None
        # Reply / Email id -> _review_digest of the subject and message the Edit dialog showed whole, RSVP id ->
        # of its note (this run, memory only): the click skips the review only while the card still says exactly that.
        self._reviewed: dict[str, str] = {}
        # Mail extras (part 2): the Edit dialog's Rewrite on its way ((card id, digest of what the dialog showed)), and
        # the cards whose saved message is a rewrite (Send opens the dialog to read it whole first).
        self._revise_run: tuple[str, str] | None = None
        self._revise_asking = False    # a Rewrite's Ask run was started and has not ended (its cancel says nothing)
        self._rewritten: set[str] = set()
        self._connect_mail = False                 # the queued / running sign-in is a Reply / Email's Send
        self._read_slot: str | None = None         # the scheduled slot this reading settled
        # The day plan (the productivity bundle; memory only): Todo card id -> the day a created plan
        # block serves it (R28) and that card's note; the plan card the focus just moved to and until
        # when a key press on it is ignored (R1); the plan run whose own auto-open made LIVE current
        # (its answer brings JARVIS back unless the owner changed tabs meanwhile, R33).
        self._planned_todos: dict[str, date] = {}
        self._planned_notes: dict[str, str] = {}
        self._plan_focus_guard: tuple[str, float] = ("", -math.inf)
        self._mode_auto_opened = 0
        # The meeting brief (memory only): "Prep this one" links by counter -> the meeting, the link's
        # words and the entries of the same choice (one click starts one brief: the others lose their
        # link).
        self._prep_choices: dict[int, tuple[Any, str, tuple[int, ...]]] = {}
        self._prep_choice_seq = 0

    @property
    def _calendar_jobs(self) -> dict[str, str]:
        """The older name of ``_jobs``."""
        return self._jobs

    @property
    def _connect_running(self) -> bool:
        """A sign-in (the agenda's Connect, a card's Sign in or Approve) is queued or running."""
        return self._connect_alias is not None

    def _init_agenda_state(self) -> None:
        self._agenda_status = _AGENDA_INIT
        self._agenda_events: list[CalendarEvent] | None = None   # from the last successful read
        self._agenda_range: tuple[datetime, datetime] | None = None   # what that read covered
        self._agenda_problem = ""                  # reason of the last failure (tooltips only)
        self._agenda_job: _AgendaJob | None = None   # the read on the calendar worker
        self._agenda_again = False                 # read again once that one answers
        self._agenda_seq = 0
        self._agenda_requested_at = -math.inf     # time.monotonic() of the last read
        self._page_deadlines: list[Deadline] = []  # the page's "Deadlines" section
        self._merged_deadlines: list[Deadline] = []   # DEADLINES as last shown (page + calendar; a plan's d rows)
        self._context_tiles: list[context_view.TileInfo] = []   # Home's context tiles waiting for the line to start
        self._context_timer: QTimer | None = None

    def _init_talk_state(self, prefs: AssistantPrefs | None, locked: Callable[[], bool] | None) -> None:
        """NEW / announced / viewed, the greeting and the conversation (memory only)."""
        self._prefs = prefs                        # assistant.json; opened on first use (_prefs_store)
        self._locked = locked or session_locked
        self._rng = random.Random()
        self._viewed_keys: set[str] = set()        # briefing keys viewed (also without a run state)
        self._announced_keys: set[str] = set()     # briefing keys announced (also without a run state)
        self._held_key: str | None = None          # an announcement waiting for the unlock
        self._held_text = ""
        self._held_kind = KIND_ANNOUNCE
        self._announce_when_shown = False          # announce the next briefing rendered (late arrival)
        self._arriving = False                     # a scheduled arrival is being shown (announces itself)
        self._greeting_pending = False             # waiting for the first fetch answer (<= 3 s)
        self._greeting_line: Greeting | None = None
        self._greeting_entry: int | None = None
        self._last_greeting_at = -math.inf         # time.monotonic() of this process's last greeting
        self._background_run: str | None = None    # a run polled for while the assistant screen shows
        self._pending_briefing: Briefing | None = None   # a newer briefing waiting for the reading to end
        self._say_worker: SayWorker | None = None  # Jarvis's own speech worker ("tts-say"; start() only)
        self._local_client: Any = None             # [voice] engine "local": the voice made on this PC (start() only)
        self._utterance = ""                       # what Jarvis is saying right now (orb SPEAKING, speech line)
        self._briefing_speech = ""                 # the briefing's line for the speech line
        self._briefing_caption = ""                # ... and what the voice says for it (Home's caption)
        self._briefing_caption_ms = 0              # ... and how long its audio says it (0: unknown)
        self._last_ack = ""                        # the last "One moment, sir." template (never twice in a row)
        self._say_stream: _SayStream | None = None   # the running or last Ask's say as it was written
        self._ask_t0: float | None = None            # when the running Ask started (the log line of his answer's voice)
        self._ack_timer = self._make_timer(self._say_ack, single_shot=True)

    def _init_timers(self) -> None:
        self._ignore_timer = self._make_timer(self._on_prompt_ignored, single_shot=True)
        self._tick_timer = self._make_timer(self._update_countdown, single_shot=False, interval_ms=1000)
        self._snooze_timer = self._make_timer(self._on_snooze_timeout, single_shot=True)
        self._note_timer = self._make_timer(self._clear_note, single_shot=True)
        self._recheck_timer = self._make_timer(self._on_recheck_timeout, single_shot=True)
        # Only while the reading screen is visible (no timer at all while hidden).
        self._agenda_timer = self._make_timer(self._on_agenda_tick, single_shot=False,
                                              interval_ms=_AGENDA_TICK_MS)
        # Only while a Send's or Cancel's hidden hold runs (it goes on when minimised or locked).
        self._send_hold_timer = self._make_timer(self._on_send_hold_tick, single_shot=False,
                                                 interval_ms=_HOLD_TICK_MS)
        # Add all: the pause between one card's result and the next card's start.
        self._batch_timer = self._make_timer(self._batch_step, single_shot=True, interval_ms=batch.STEP_GAP_MS)
        # Only while a card offers Undo (it goes after UNDO_WINDOW_S).
        self._undo_timer = self._make_timer(self._on_undo_tick, single_shot=False, interval_ms=_UNDO_TICK_MS)
        # The opening greeting waits at most this long for the first fetch answer.
        self._greeting_timer = self._make_timer(self._finish_greeting, single_shot=True,
                                                interval_ms=_GREETING_WAIT_MS)
        # An announcement held while the session is locked looks again.
        self._held_timer = self._make_timer(self._on_held_timer, single_shot=True, interval_ms=_LOCK_RECHECK_MS)
        # The briefing's audio waits at most this long for the start-up line.
        self._prerender_timer = self._make_timer(lambda: self._release_prerender("30 s"), single_shot=True,
                                                 interval_ms=_PRERENDER_WAIT_MS)

    def _make_timer(self, slot: Callable[[], None], *, single_shot: bool, interval_ms: int = 0) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(single_shot)
        timer.setInterval(interval_ms)
        if single_shot:
            timer.setTimerType(Qt.TimerType.PreciseTimer)   # coarse timers may be 5% late
        timer.timeout.connect(slot)
        return timer

    def _connect_signals(self) -> None:
        queued = Qt.ConnectionType.QueuedConnection
        bridge = self._bridge
        bridge.fetchAttempt.connect(self._on_fetch_attempt, queued)
        bridge.fetchDone.connect(self._on_fetch_done, queued)
        bridge.ttsResult.connect(self._on_tts_result, queued)
        bridge.calendarStatus.connect(self._on_calendar_status, queued)
        bridge.accountStatus.connect(self._on_account_status, queued)
        bridge.actionProgress.connect(self._on_action_progress, queued)
        bridge.actionResult.connect(self._on_action_result, queued)
        bridge.undoResult.connect(self._on_undo_result, queued)
        bridge.eventPeek.connect(self._on_event_peek, queued)
        bridge.agendaResult.connect(self._on_agenda_result, queued)
        bridge.outlookMail.connect(self._on_outlook_mail, queued)
        bridge.instantCalendar.connect(self._on_instant_calendar, queued)
        bridge.accountConnect.connect(self._on_account_connect, queued)
        prompt, reading = self.window.prompt, self.window.reading
        prompt.readNow.connect(self.read_now)
        prompt.later.connect(self.later)
        prompt.dismiss.connect(self.dismiss)
        reading.playPause.connect(self.toggle_play)
        reading.skip.connect(self.skip_section)
        reading.readEverything.connect(self.read_everything)
        reading.openNotion.connect(self.open_in_notion)
        reading.done.connect(self.done)
        reading.sectionClicked.connect(self.jump_to_section)
        reading.approveClicked.connect(self.approve_action)
        reading.approvals_stage.batchRequested.connect(self.request_batch)
        reading.approvals_stage.batchStopRequested.connect(self.stop_batch)
        reading.approvals_stage.overdueDoneRequested.connect(self.request_overdue_done)
        reading.denyClicked.connect(self.deny_action)
        reading.lockedClicked.connect(self._on_locked_click)
        reading.openLink.connect(self.open_action_link)
        reading.openSource.connect(self.open_action_source)
        reading.copyText.connect(self.copy_action_text)
        reading.undoAction.connect(self.undo_action)
        reading.holdUndo.connect(self._undo_send_hold)
        reading.editAction.connect(self.edit_action)
        reading.recipientTicked.connect(self.tick_recipient)
        reading.signInAccount.connect(self.sign_in_account)
        reading.connectCalendar.connect(self.connect_calendar)
        reading.tabChanged.connect(self._on_tab_changed)
        reading.conversation.linkClicked.connect(self._on_conversation_link)
        reading.homeLink.connect(self._on_conversation_link)      # Home's offer tile and moments: the same links
        reading.offerNotNow.connect(self._on_offer_not_now)
        reading.openConfig.connect(self._open_config)
        reading.openDataFolder.connect(self._open_data_folder)
        self.window.header.muteToggled.connect(self._on_mute_toggled)
        self.window.closeRequested.connect(self._on_close_requested)
        self.window.visibilityChanged.connect(self._sync_agenda_timer)
        self.window.visibilityChanged.connect(self._on_window_state)
        self.window.activeChanged.connect(self._on_window_active)

    def _init_live_view(self) -> None:
        """The LIVE tab ([live]): the feed from the stream to the views (the LIVE tab's log, and the
        pop-out's once it is made), the tab's dot, and what auto-open remembers (memory only)."""
        live_config = getattr(self.config, "live", None)
        self._live_mode = str(getattr(live_config, "auto_open", "tab"))
        self._live_feed = _LiveFeed(self.live, self)
        self._live_feed.updated.connect(self._on_live_updated)
        self._live_summary = LiveSummary()
        self._live_window: LiveWindow | None = None   # the pop-out, made on the first Pop out (kept)
        self._live_placed = False                  # the pop-out was placed once this session
        self._live_restored = False                # assistant.json's pop-out was looked at (once)
        self._live_unread = False                  # Ask / card steps came while LIVE was not in sight
        self._live_opened: list[int] = []          # tasks that already switched to LIVE (one switch each)
        self._ask_task_id = 0                      # the running (or last) Ask's LIVE task
        self._ask_desktop = False                  # the running request is a desktop one (its HUD caption answers)
        self._ask_you_entry = 0                    # ... and its YOU entry in the conversation
        self._ask_web_only = False                 # ... and it is a "web:" request (never given to a later Ask)
        self._live_peeks = [0, 0, 0]               # event checks on their way: jobs, cards, problems
        # The calendar days Jarvis already read (today's agenda, Ask's reads): a day picture draws a
        # day's other events only from these (memory only; never a Google call for a picture).
        self._known_days = _pictures.KnownDays()
        # The pictures of the pages a web research read or cites ([live] page_snapshots; None when off).
        self._snapshots: Any = self._create_snapshotter(live_config)
        reading = self.window.reading
        reading.set_live_available(self.live.enabled)
        if self.live.enabled:
            self._live_feed.attach(reading.live_log)
        reading.livePopOut.connect(self.pop_out_live)
        reading.liveDock.connect(self.dock_live)
        reading.liveClear.connect(self.clear_live)
        reading.liveShowWindow.connect(self.show_live_window)
        reading.liveLink.connect(self._on_live_link)

    def _create_snapshotter(self, live_config: Any) -> Any:
        """The page snapshotter while LIVE and its page pictures are on (``snapshot_factory``'s
        object, else the real one: QtWebEngine is loaded only at the first picture); None when off
        or when it cannot be made (the research works the same without it)."""
        if not self.live.enabled or not bool(getattr(live_config, "page_snapshots", True)):
            return None
        from . import snapshots as _snapshots

        research = getattr(self.config, "research", None)
        try:
            fetches = int(getattr(research, "max_fetches", _snapshots.MAX_PER_RUN))
        except (TypeError, ValueError):
            fetches = _snapshots.MAX_PER_RUN
        try:
            if self._snapshot_factory is not None:
                return self._snapshot_factory(self)
            from .snapshot_engine import PageSnapshotter

            return PageSnapshotter(self, keep_text=self.live.keep_text,
                                   max_per_run=max(0, min(_snapshots.MAX_PER_RUN, fetches)))
        except Exception as exc:  # noqa: BLE001 - pictures are optional
            logger.warning("Page pictures could not be set up (%s)", type(exc).__name__)
            return None

    @_live.quiet()
    def _snapshots_call(self, name: str, *args: Any) -> None:
        """One call on the page snapshotter (when there is one); it never changes what Jarvis does."""
        snapper = self._snapshots
        if snapper is not None:
            getattr(snapper, name)(*args)

    def retry_picture(self, step_id: int) -> str:
        """The board's Try again on a page picture that failed (the owner's click): the snapshotter takes the same page
        again on that LIVE step, once ("" queued), else why not ("off": no page pictures now; the snapshotter's own
        reason). Never raises."""
        snapper = self._snapshots
        retry = getattr(snapper, "retry", None) if snapper is not None else None
        if not callable(retry):
            return "off"
        try:
            return str(retry(step_id) or "")
        except Exception as exc:  # noqa: BLE001 - a Try again never changes what Jarvis does
            logger.debug("Page pictures: Try again failed (%s)", type(exc).__name__)
            return "off"

    def _create_player(self) -> BriefingPlayer:
        player = BriefingPlayer(self, section_gap_ms=self.config.voice.section_gap_ms,
                                volume=self._volume)
        player.itemChanged.connect(self._on_item_changed)
        player.sectionStarted.connect(self._on_section_started)
        player.stateChanged.connect(self._on_player_state)
        player.errorOccurred.connect(self._on_player_error)
        return player

    def _replace_player(self) -> None:
        """A new player for a new frozen script; the old one keeps the old audio registered."""
        old = self.player
        old.blockSignals(True)
        old.stop()
        old.deleteLater()
        self.player = self._create_player()

    def _create_google(self, calendar_factory: Callable[[Config], Any] | None,
                       sender_factory: Callable[[Config], Any] | None) -> tuple[dict[str, Any], dict[str, Any]]:
        """(calendars, senders) by alias; both empty when [calendar] enabled = false.

        Without factories one GoogleAccount per alias is shared by its calendar and its sender
        (one sign-in and one accounts.json binding per alias); nothing here opens the browser or
        talks to Google. An injected factory replaces its half; the other half is then empty.
        """
        if not self.config.calendar.enabled:
            return {}, {}
        if calendar_factory is None and sender_factory is None:
            try:
                accounts = build_accounts(self.config)
                built = build_calendars(self.config, accounts), build_senders(self.config, accounts)
            except Exception as exc:  # noqa: BLE001 - the briefing works without Google
                logger.warning("Could not set up the Google accounts (%s)", type(exc).__name__)
                return {}, {}
            self._google_accounts = dict(accounts)
            return built
        calendars = self._create_calendars(calendar_factory) if calendar_factory is not None else {}
        senders: dict[str, Any] = {}
        if sender_factory is not None:
            try:
                built = sender_factory(self.config)
            except Exception as exc:  # noqa: BLE001 - the cards stay Copy / Open hand-offs
                logger.warning("Could not set up sending email (%s)", type(exc).__name__)
                built = None
            if isinstance(built, Mapping):
                senders = {str(alias): sender for alias, sender in built.items() if sender is not None}
        return calendars, senders

    def _create_outlook(self) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        """(accounts, calendars, mail readers) of the Outlook aliases (executor.build_microsoft_accounts /
        build_outlook_calendars / build_outlook_readers); calendars, readers and senders (``_outlook_senders``:
        build_outlook_senders, for the cards' Send) only while [calendar] enabled (they work on the action worker).
        Building them opens nothing and talks to no one."""
        try:
            if not microsoft_aliases(self.config):
                return {}, {}, {}
            accounts = build_microsoft_accounts(self.config)
            enabled = bool(self.config.calendar.enabled)
            calendars = build_outlook_calendars(self.config, accounts) if enabled else {}
            readers = build_outlook_readers(self.config, accounts) if enabled else {}
            senders = build_outlook_senders(self.config, accounts) if enabled else {}
        except Exception as exc:  # noqa: BLE001 - the app works without Outlook
            logger.warning("Could not set up the Outlook accounts (%s)", type(exc).__name__)
            return {}, {}, {}
        self._outlook_senders = dict(senders)
        return dict(accounts), dict(calendars), dict(readers)

    def _on_outlook_mail(self, found: Any) -> None:
        """The worker read the Outlook accounts' unread mail: kept in memory for the canvas's Now group (a None keeps
        what was held: that read failed just now)."""
        if not isinstance(found, Mapping):
            return
        for alias, messages in found.items():
            if messages is None:
                continue
            if messages:
                self._outlook_unread[str(alias)] = list(messages)
            else:
                self._outlook_unread.pop(str(alias), None)

    def _create_rundown(self) -> rundown_ui.RundownController:
        """The short briefing (rundown_ui; PLAN-briefing parts 2-4): made always (Settings > Briefing times lists the
        owner's briefing answers); with [briefing] rundown off it never makes a rundown and the whole page is read as
        before."""
        self._announce_deferred: bool | None = None      # an announcement that waits for the rundown (its greeting)
        self._announce_waited = False
        self._rundown_rescript_due = False               # answers changed the rundown while it played: before the next
        self._rundown_announce_timer = QTimer(self)      # ... Play. The announcement waits at most this long:
        self._rundown_announce_timer.setSingleShot(True)
        self._rundown_announce_timer.timeout.connect(self._on_rundown_announce_timeout)
        self._rundown_grace_timer = QTimer(self)         # the wait screen's Play works past WAIT_GRACE_S
        self._rundown_grace_timer.setSingleShot(True)
        self._rundown_grace_timer.timeout.connect(self._on_rundown_grace)
        controller = rundown_ui.RundownController(self)
        controller.readyChanged.connect(self._on_rundown_ready)
        try:
            self.window.reading.settings_page.attach_extra("times", controller.make_panel())
        except Exception as exc:  # noqa: BLE001 - the list is a convenience; the answers still work
            logger.warning("Briefing answers: no Settings list (%s)", type(exc).__name__)
        if controller.enabled:
            logger.info("Briefing: the short rundown is on (%d answer(s) kept)", len(controller.prefs))
        return controller

    def _create_site_signins(self) -> Any:
        """Settings > LIVE and privacy's "Sites Jarvis may use signed in" (site_signins_ui): the owner's list
        (site_signins.json), his own Sign in... in a window of Jarvis's, Remove and Forget every sign-in. The sign-in
        profile is made only when first needed, and only a task's page on a listed site uses it. None if it could not
        be set up (every page stays off the record)."""
        try:
            from . import site_signins_ui

            lender = site_signins_ui.SignInProfile(self.config.data_dir, parent=self)
            panel = site_signins_ui.SitesPanel()
            control = site_signins_ui.SitesControl(lender, panel, parent=self)
            self.window.reading.settings_page.attach_extra("live", panel)
        except Exception as exc:  # noqa: BLE001 - Jarvis works without it: nothing is used signed in
            logger.warning("Signed-in sites: not set up (%s)", type(exc).__name__)
            return None
        logger.info("Signed-in sites: %d listed", len(lender.hosts()))
        return control

    def _signins_option(self) -> dict[str, Any]:
        """The agent's ``signins`` (the sign-in profile's lender), when Settings' part is there."""
        control = getattr(self, "site_signins", None)
        return {"signins": control.lender} if control is not None else {}

    def _create_outlook_settings(self) -> Any:
        """Settings > Accounts' Outlook part (outlook_ui): Connect / Disconnect per Outlook account, only on a click.
        None without an Outlook account in config.toml."""
        if not self._outlook_accounts:
            return None
        from . import outlook_ui

        panel = outlook_ui.OutlookAccountsPanel(list(self._outlook_accounts))
        connect = outlook_ui.OutlookConnect(self._outlook_accounts, parent=self)
        connect.attach_panel(panel)
        connect.finished.connect(self._on_outlook_connect)
        settings = self.window.reading.settings_page
        settings.attach_extra("accounts", panel)
        settings.groupChanged.connect(lambda key: connect.refresh() if key == "accounts" else None)
        return connect

    def _on_outlook_connect(self, alias: str, outcome: str, message: str) -> None:
        """An Outlook sign-in or disconnect ended: the activity line, Settings' rows, and the Day view read again."""
        from . import outlook_ui

        if outcome == outlook_ui.CONNECTED:
            self._activity(hud.TAG_DONE, f"Connected to Outlook ({alias} account)", "")
        elif outcome == outlook_ui.DISCONNECTED:
            self._outlook_unread.pop(alias, None)   # its unread headers go with its sign-in
            self._activity(hud.TAG_DONE, f"Disconnected Outlook ({alias} account)", "")
        else:
            self._activity(hud.TAG_STOP, f"Outlook sign-in did not finish ({alias} account)", _short(message))
        if self._calendar_worker is not None:   # its cards' Sign in / Approve follow the new sign-in
            self._calendar_worker.check_sign_in()
        self._update_service_chips()
        if outcome != outlook_ui.FAILED:
            self._request_agenda()

    def _outlook_states(self) -> dict[str, bool]:
        connect = getattr(self, "outlook_connect", None)
        return connect.states() if connect is not None else {}

    def _create_calendars(self, factory: Callable[[Config], Any] | None) -> dict[str, Any]:
        """alias -> calendar ({} when [calendar] enabled = false or it could not be set up).

        ``factory`` may return one calendar (the personal account's) or a mapping. Building
        them opens nothing and talks to no one; the single sign-in of older versions becomes
        the personal account's here (executor.build_calendars).
        """
        if not self.config.calendar.enabled:
            return {}
        try:
            built = (factory or _default_calendars)(self.config)
        except Exception as exc:  # noqa: BLE001 - the briefing works without a calendar
            logger.warning("Could not set up Google Calendar (%s)", type(exc).__name__)
            return {}
        if built is None:
            return {}
        if isinstance(built, Mapping):
            return {str(alias): calendar for alias, calendar in built.items() if calendar is not None}
        return {DEFAULT_ACCOUNT: built}

    # ---- startup ------------------------------------------------------------------

    def start(self) -> None:
        logger.info("Controller starting (launch: %s, expected run: %s, read immediately: %s)",
                    self.launch, self.expected_run or "any", self.launch == LAUNCH_READ)
        self._run_started = self._scheduled_start(self.expected_run)
        self._audio_dir = self._prepare_audio_dir()
        self._store.prune()
        self._adopt_older_answers()
        self._start_tts()
        self._start_voice()
        if self._local_client is not None:
            self._local_client.warm()   # the voice loads in the background now: his first line needs no wait
            self._hold_prerender()      # ... and says his start-up line before the briefing's audio is made
        self._create_tray()
        self._wake_call("start")    # "Hey Jarvis": the listener runs from now while it is on (never before start)
        self._start_calls()         # quiet during calls: another app using the microphone is watched from now
        if self.meetings is not None:
            self.meetings.start()   # a recording a crash left is saved; retention; nothing records by itself
        else:
            self._sweep_meetings()  # [meetings] off: meetings kept from before still go at 7 / 30 days
        self._start_calendar()
        self._update_service_chips()
        if self.ask is not None:
            self.ask.start()   # checks Claude Code on the ask thread (no model request)
        if self.standing is not None:
            self.standing.start()   # the run files' cards, the folder check (nothing is said before reading)
        if self.launch == LAUNCH_STANDING:
            self._standing_show()
            return
        if self.launch == LAUNCH_READ:
            self.enter_reading()
            force_foreground(self.window)
            return
        if self.launch == LAUNCH_OPEN:
            if self.expected_run and not self.startup_error and not self.ask_mode:
                # --run X --open: the X briefing is waited for in the background and announced.
                self._background_run = self.expected_run
                self._start_fetch(self.expected_run)
            if not (self._desktop_launch and self._start_on_hud()):
                self.open_assistant(ask_requested=self.ask_mode)
                self._start_consent()
            self._begin_greeting(wait=True)
            return
        if self._classic():
            if not self.startup_error:
                self._start_fetch(self.expected_run)
            self.show_prompt(take_focus=True)
            return
        self._start_waiting()

    def _adopt_older_answers(self) -> None:
        """The first start of this version: a briefing an older version read through its prompt
        (answered "read" / "done" in runstate.json) counts as viewed, so it is never announced as
        "ready to view" after the update (assistant.json remembers that this was done)."""
        if self.run_state is None:
            return
        prefs = self._prefs_store()
        if prefs.answers_adopted:
            return
        self.run_state.adopt_heard_answers()
        prefs.set_answers_adopted()

    def _classic(self) -> bool:
        """``[assistant] scheduled_prompt``: scheduled runs show the "Hear it now?" prompt."""
        return bool(self.config.assistant.scheduled_prompt)

    def _start_voice(self) -> None:
        """Jarvis's own voice, only here (a controller that is never started never speaks): kept as
        injected, else the real voice when ``[assistant] speak`` is on (``_create_voice``)."""
        if self._voice_injected or not self.config.assistant.speak:
            return
        try:
            voice = self._create_voice()
        except Exception as exc:  # noqa: BLE001 - Jarvis then shows his words without speaking
            logger.warning("Could not set up Jarvis's voice (%s); his words are shown only", type(exc).__name__)
            voice = None
        if voice is not None:
            self.voice = voice
        self._sync_speaker()

    def _ensure_local_voice(self) -> Any:
        """[voice] engine "local": the one local_voice.LocalVoiceClient both speech threads share (made here, on the
        GUI thread, before either starts); None for the online voice."""
        settings = self.config.voice
        if getattr(settings, "engine", "") != LOCAL or self._closing.is_set():
            return None
        if self._local_client is None:
            from . import local_voice

            self._local_client = local_voice.LocalVoiceClient(
                local_voice.models_root(self.config), self.config.audio_root, voice=settings.local_voice,
                keep_warm_s=float(settings.keep_warm_minutes) * 60.0)
            reason = self._local_client.reason()
            logger.info("Jarvis's voice: made on this PC (%s)%s", settings.local_voice,
                        f"; not ready yet ({reason}): the Windows voice speaks meanwhile" if reason else "")
        return self._local_client

    def _create_voice_settings(self) -> Any:
        """[voice] engine "local": Settings > Voice's own part under its rows (local_voice_ui: whether the voice can
        run, Download - only on a click - and the add-ons' lines). None for the online voice."""
        if getattr(self.config.voice, "engine", "") != LOCAL:
            return None
        from . import local_voice, local_voice_ui

        reading = self.window.reading
        root = local_voice.models_root(self.config)
        panel = local_voice_ui.VoiceSettingsPanel()
        download = local_voice_ui.VoiceDownload(
            root, voice=self.config.voice.local_voice, on_ready=self._local_voice_downloaded, parent=self,
            reason=lambda: (self._local_client.reason() if self._local_client is not None
                            else local_voice.missing_reason(root)),
            current=lambda: self.config.voice.local_voice)
        download.attach_panel(panel, refresh=reading.settings_page.refresh)
        panel.picker.picked.connect(self._pick_voice)
        reading.settings_page.attach_extra("voice", panel)
        reading.settings_page.groupChanged.connect(lambda key: download.refresh() if key == "voice" else None)
        return download

    def _pick_voice(self, name: str) -> None:
        """Settings > Voice: the owner clicked a voice (owner decision 2026-11-12). It is his voice from the next line on -
        kept in voice.json, so it stays after a restart - and he says the preview line in it at once."""
        from . import local_voice

        if name not in local_voice.VOICE_NAMES or getattr(self.config.voice, "engine", "") != LOCAL:
            return
        if name != self.config.voice.local_voice:
            self.config = dataclasses.replace(self.config, voice=dataclasses.replace(self.config.voice, local_voice=name))
            if not local_voice.VoicePick(Path(self.config.data_dir) / local_voice.PICK_FILE).set(name):
                logger.warning("Voice: the pick could not be saved; it holds until Jarvis closes")
            if self._local_client is not None:
                self._local_client.voice = name
            self.window.reading.settings_page.set_config(self.config)
            self._update_service_chips()
            logger.info("Voice: the owner picked %s", name)
        if self.voice_download is not None:
            self.voice_download.refresh()
        self.voice.stop_key(local_voice.PREVIEW_KEY)                # a quick second click: only the newest is said
        self._say(KIND_NOTICE, with_address(local_voice.PREVIEW_LINE, self.config.assistant.address),
                  key=local_voice.PREVIEW_KEY)

    def _local_voice_downloaded(self) -> None:
        """The local voice's download ended whole: a failed load before it is forgotten, and it loads now, so his next
        line is in it."""
        if self._local_client is not None:
            self._local_client.forget_failure()
            self._local_client.warm()

    def _synth_factory(self, out_dir: Path, *, urgent: bool) -> Callable[[], SpeechSynthesizer]:
        """A SpeechSynthesizer maker with the [voice] settings, for a speech worker's own thread (SAPI/COM is
        thread-bound): the local voice (shared; ``urgent`` for Jarvis's own lines) with the Windows voice as its
        fallback, or the online voice."""
        settings, client = self.config.voice, self._ensure_local_voice()

        def factory() -> SpeechSynthesizer:
            return SpeechSynthesizer(voice=settings.voice, rate=settings.rate, volume=settings.volume,
                                     offline_voice=settings.offline_voice, out_dir=out_dir,
                                     divider_pause_ms=settings.divider_pause_ms,
                                     engine=getattr(settings, "engine", ONLINE), local=client,
                                     local_voice=lambda: getattr(self.config.voice, "local_voice", "bm_george"),
                                     urgent=urgent)   # read at each line: Settings > Voice's pick holds at once

        return factory

    def _create_voice(self) -> Voice | None:
        """The real voice: voice_ui.AssistantVoice with its own speech worker ("tts-say": the
        module-level SpeechSynthesizer with the [voice] settings - the local voice made on this PC, or
        Ryan online, with the Windows voice as fallback - writing into the session's "say" folder), its
        own player at the controller's volume, and assistant.json's mute switch. None keeps the
        SilentVoice."""
        from . import voice_ui

        out_dir = (self._audio_dir if self._audio_dir is not None else self.config.audio_root) / "say"
        bridge, closing = self._bridge, self._closing
        factory = self._synth_factory(out_dir, urgent=True)   # runs on the worker thread

        def on_result(seq: int, audio: SectionAudio | None, error: str | None, final: bool = True) -> None:
            _emit_from_worker(bridge, "sayResult", closing, seq, audio, error, final)

        worker = SayWorker(factory, on_result)
        player = voice_ui.UtterancePlayer(self, volume=self._volume)
        voice = voice_ui.AssistantVoice(worker=worker, player=player, briefing_player=lambda: self.player,
                                        hold_active=lambda: (self._send_hold is not None or self._focus_quiet()
                                                             or self._talk_live()),
                                        prefs=self._prefs_store(), parent=self)
        bridge.sayResult.connect(voice.on_audio, Qt.ConnectionType.QueuedConnection)
        voice.speakingChanged.connect(self._on_voice_speaking)
        voice.audioGrew.connect(self._on_voice_grew)
        worker.start()
        self._say_worker = worker
        voice.prewarm([with_address(ack, self.config.assistant.address) for ack in ACKS])   # "One moment, sir." at once
        logger.info("Jarvis's voice is ready (%s)", "muted" if voice.muted else "on")
        return voice

    def _start_waiting(self) -> None:
        """A scheduled run (or the catch-up): wait invisibly for the run's fresh briefing; it is shown
        without the focus and announced when it arrives (_arrive). A setup error shows at once."""
        if self.startup_error:
            self._arrive()
            return
        self.state = STATE_WAITING
        self._start_fetch(self.expected_run)
        self._update_tray()
        logger.info("Waiting for the %s briefing with the window hidden", self.expected_run or "next")

    def _prepare_audio_dir(self) -> Path:
        root = self.config.audio_root
        audio_dir = root / f"session-{os.getpid()}"
        try:
            audio_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            logger.warning("Could not create the audio folder %s: %s", audio_dir, exc)
        _remove_old_sessions(root, keep=audio_dir)
        return audio_dir

    def _start_tts(self) -> None:
        out_dir = self._audio_dir if self._audio_dir is not None else self.config.audio_root
        bridge, closing = self._bridge, self._closing
        factory = self._synth_factory(out_dir, urgent=False)   # runs on the worker thread

        def on_result(generation: int, index: int, audio: SectionAudio | None, error: str | None) -> None:
            _emit_from_worker(bridge, "ttsResult", closing, generation, index, audio, error)

        self._tts = TtsWorker(factory, on_result)
        self._tts.start()

    def _start_calendar(self) -> _ActionWorker | None:
        """The action worker, started once Google Calendar or sending email is set up (it checks
        the sign-ins first)."""
        outlook = getattr(self, "_outlook_calendars", {})
        if self._calendar_worker is None and (self._any_google_configured() or outlook) and not self._closing.is_set():
            data_dir = Path(self.config.data_dir)
            self._calendar_worker = _ActionWorker(self._executor, self._calendars, self._store, self._bridge,
                                                  self._closing,
                                                  tidy_token=lambda alias: tidy_token_path(data_dir, alias),
                                                  outlook=outlook, outlook_mail=getattr(self, "_outlook_readers", {}))
            self._calendar_worker.check_sign_in()
        return self._calendar_worker

    def _calendar_configured(self) -> bool:
        """The personal account's calendar (the agenda, Calendar proposals) is set up."""
        return self._configured(self.calendar)

    def _any_calendar_configured(self) -> bool:
        return any(self._configured(calendar) for calendar in self._calendars.values())

    def _any_google_configured(self) -> bool:
        return self._any_calendar_configured() or any(self._configured(sender) for sender in self._senders.values())

    @staticmethod
    def _configured(calendar: Any) -> bool:
        try:
            return calendar is not None and bool(calendar.is_configured())
        except Exception as exc:  # noqa: BLE001 - treated as not set up
            logger.debug("Could not check the Google Calendar setup (%s)", type(exc).__name__)
            return False

    def _create_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            logger.info("No system tray available; continuing without a tray icon")
            return
        menu = self._make_tray_menu()
        tray = QSystemTrayIcon(app_icon(), self)
        tray.setToolTip(TRAY_TOOLTIP)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self.tray, self._tray_menu = tray, menu

    def _make_tray_menu(self) -> QMenu:
        """The tray's menu: Bring Jarvis back ([desktop] on; shown only while Jarvis is on the desktop HUD), Show
        briefing, and Dismiss / Quit."""
        menu = QMenu()
        if getattr(self, "desktop", None) is not None:
            from .desktop_ui import BRING_BACK_TEXT

            self._tray_back_action = menu.addAction(BRING_BACK_TEXT)
            self._tray_back_action.triggered.connect(self._on_tray_bring_back)
            self._tray_back_action.setVisible(self._hud_active())
        menu.addAction("Show briefing").triggered.connect(self._on_tray_show)
        if getattr(self, "wake", None) is not None:
            from .wake_ui import PHRASE

            self._tray_wake_action = menu.addAction(f"Listen for {PHRASE}")
            self._tray_wake_action.setCheckable(True)
            self._tray_wake_action.setChecked(bool(self.wake.on))
            self._tray_wake_action.triggered.connect(lambda checked: self.wake.set_on(bool(checked)))
        self._tray_quit_action = menu.addAction("Dismiss")
        self._tray_quit_action.triggered.connect(self._on_tray_quit)
        self._tray_menu = menu
        return menu

    # ---- tray -------------------------------------------------------------------------

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._on_tray_show()

    def _on_tray_bring_back(self) -> None:
        """The tray's Bring Jarvis back (only while on the desktop HUD): the window on the screen it would have had,
        else Home - not a restore: no greeting."""
        if self._hud_active():
            self.desktop.leave_hud()

    def _on_tray_show(self) -> None:
        """Show briefing (tray menu or a click): a restore, never an "open" - no greeting. On the desktop HUD it is
        Bring Jarvis back."""
        if self._hud_active():
            self.desktop.leave_hud()
            return
        if self.state == STATE_SNOOZED:
            self.show_prompt(take_focus=True)
        elif self.state == STATE_WAITING:
            self._open_from_waiting(greet=False)
        elif self.state in (STATE_PROMPT, STATE_READING):
            force_foreground(self.window)

    def _on_tray_quit(self) -> None:
        logger.info("Quit from the tray menu")
        if self.state == STATE_READING:
            self._record_done()
        elif self.state in (STATE_PROMPT, STATE_SNOOZED):
            self.record_answer("dismissed")   # the menu item says Dismiss there
        self.quit()   # waiting (nothing shown yet): nothing is recorded

    def _update_tray(self, tooltip: str | None = None) -> None:
        """The tray tooltip (``tooltip``, else the state's: waiting, "AM briefing ready to view"
        while one is NEW, else the app's name) and the menu's Quit / Dismiss."""
        if self.tray is not None:
            recording = self._recording_tooltip()
            self.tray.setToolTip(recording or (tooltip if tooltip is not None else self._tray_tooltip()))
            mark = self._wake_tray_mark()
            if mark != self._tray_mark:
                self._tray_mark = mark
                self.tray.setIcon(app_icon(mark))
        if self._tray_quit_action is not None:
            quits = self.state in (STATE_READING, STATE_WAITING)
            self._tray_quit_action.setText("Quit" if quits else "Dismiss")
        if self._tray_back_action is not None:
            self._tray_back_action.setVisible(self._hud_active())   # only while on the desktop HUD

    def _recording_tooltip(self) -> str:
        """"Jarvis: Recording 12:04" while a meeting records (it wins over every other tooltip), else ""."""
        meetings = getattr(self, "meetings", None)
        return meetings.tray_text() if meetings is not None else ""

    def _tray_tooltip(self) -> str:
        recording = self._recording_tooltip()
        if recording:
            return recording
        if self.state == STATE_WAITING:
            return f"Jarvis: waiting for the {self.expected_run or 'next'} briefing"
        if self._new_key() is not None:
            run = self._run_label()
            return f"Jarvis: {run + ' ' if run else ''}briefing ready to view"
        wake = getattr(self, "wake", None)
        return (wake.tray_text() if wake is not None else "") or TRAY_TOOLTIP

    # ---- activity log and header chips -------------------------------------------------

    def _activity(self, tag: str, message: str, sub: str = "") -> None:
        self.window.reading.activity.add(tag, message, sub, when=self._now())

    def _update_service_chips(self) -> None:
        window = self.window
        window.set_service("notion", *self._notion_chip())
        window.set_service("voice", *self._voice_chip())
        window.set_service("calendar", *self._calendar_chip())
        states = getattr(self, "_accounts_state", {})
        connected = {alias: state[0] for alias, state in states.items()}
        connected.update(self._outlook_states())   # the Outlook accounts' own sign-ins (files only)
        window.reading.settings_page.set_connected(connected)
        connect = getattr(self, "outlook_connect", None)
        if connect is not None:
            connect.refresh()

    def _notion_chip(self) -> tuple[str, str]:
        if self.startup_error:
            return hud.STATUS_ERROR, _startup_error_chip(self.startup_error)
        if self._fetch_error is not None:
            if self.fetching:
                return hud.STATUS_WARN, f"Notion: retrying - {_short(str(self._fetch_error))}"
            return hud.STATUS_ERROR, f"Notion: {_short(str(self._fetch_error))}"
        if self._briefing is not None:
            return hud.STATUS_OK, "Notion: connected"
        return hud.STATUS_OFF, "Notion: checking..."

    def _voice_chip(self) -> tuple[str, str]:
        if self._uses_offline_voice():
            if getattr(self.config.voice, "engine", "") == LOCAL:
                return hud.STATUS_WARN, "Voice: Windows voice - the local voice can't run now (Settings > Voice)"
            return hud.STATUS_WARN, "Voice: offline (Windows voice)"
        if self._engine == LOCAL:
            return hud.STATUS_OK, f"Voice: on this PC - {voice_label(self.config.voice.local_voice)}"
        if self._engine is not None:
            return hud.STATUS_OK, "Voice: online (edge-tts)"
        if self._failed and not self._audio:
            return hud.STATUS_ERROR, "Voice: speech synthesis failed"
        return hud.STATUS_OFF, "Voice: no audio prepared yet"

    def _calendar_chip(self) -> tuple[str, str]:
        pending = len(self._pending_actions())
        waiting = f" - {_needs_ok(pending)}" if pending else ""
        if not self.config.calendar.enabled:
            return hud.STATUS_OFF, "Google Calendar: turned off in config.toml" + waiting
        if not self._calendar_configured():
            return hud.STATUS_OFF, "Google Calendar: not set up (README step 8)" + waiting
        others = self._other_accounts_text()
        if self._calendar_signed_in:
            return hud.STATUS_OK, "Google Calendar: signed in" + others + waiting
        return (hud.STATUS_WARN, "Google Calendar: not signed in (Approve opens the sign-in)" + others
                + waiting)

    def _other_accounts_text(self) -> str:
        """"; work account: not signed in" for each account besides the personal one."""
        parts = []
        for alias in self._calendars:
            if alias == DEFAULT_ACCOUNT:
                continue
            signed_in, problem, _message = self._accounts_state.get(alias, (False, "", ""))
            if signed_in:
                state = "signed in"
            elif self._connect_alias == alias:
                state = "signing in"
            elif problem == PROBLEM_BLOCKED:
                state = "blocked by its administrator"
            elif problem in (PROBLEM_EXPIRED, PROBLEM_DENIED, PROBLEM_SCOPE, PROBLEM_TIMEOUT, PROBLEM_FAILED,
                             PROBLEM_IDENTITY):
                state = "sign in again"
            else:
                state = "not signed in"
            parts.append(f"; {alias} account: {state}")
        return "".join(parts)

    # ---- fetching ----------------------------------------------------------------------

    @property
    def fetching(self) -> bool:
        return self._fetch_stop is not None

    @property
    def _polling(self) -> bool:
        """Waiting for the expected run's briefing (not a single fetch)."""
        return self.fetching and self._fetch_poll_run is not None

    def _freshness(self, briefing: Briefing) -> Freshness:
        return check_freshness(briefing.header, self.expected_run, self._now(),
                               run_started=self._run_started)

    def _cached_is_fresh(self) -> bool:
        """The briefing we have is today's (and the expected run's, if one is expected)."""
        return self._briefing is not None and self._freshness(self._briefing).fresh

    def _checked_recently(self) -> bool:
        """Notion was read successfully less than one polling interval ago."""
        return time.monotonic() - self._checked_at < self.config.polling.interval_seconds

    def _needs_recheck(self) -> bool:
        """Nothing is fetching and the briefing we have is not fresh: worth asking Notion again."""
        return (not self.startup_error and not self.fetching and self._briefing is not None
                and not self._cached_is_fresh())

    def _start_fetch(self, poll_run: str | None) -> None:
        """Start a fetch thread; ``poll_run`` set means keep polling until that run is fresh."""
        self._fetch_task.finish(_live.STATUS_CANCELLED, summary="replaced")   # a fetch still running
        self._stop_fetch()
        self._fetch_id += 1
        stop = threading.Event()
        self._fetch_stop = stop
        self._fetch_poll_run = poll_run
        self._fetch_error = None
        self._fetch_attempts = 0
        polling = self.config.polling
        self._poll_deadline = self._now() + timedelta(minutes=polling.timeout_minutes)
        client, page_id = self.client, self.config.page_id
        options = {"expected_run": poll_run, "interval_s": float(polling.interval_seconds),
                   "timeout_s": polling.timeout_minutes * 60.0, "now": self._now,
                   "run_started": self._run_started}
        thread = threading.Thread(
            target=_run_fetch, name=f"fetch-{self._fetch_id}", daemon=True,
            args=(self._bridge, self._fetch_id, stop, lambda: fetch_briefing(client, page_id), options))
        self._fetch_task = _live_fetch_task(self.live, poll_run)
        thread.start()
        logger.info("Fetching the briefing (%s)",
                    f"waiting for the {poll_run} run" if poll_run else "first successful fetch")

    def _stop_fetch(self) -> None:
        if self._fetch_stop is not None:
            self._fetch_stop.set()
            self._fetch_stop = None
        self._fetch_task.finish(_live.STATUS_CANCELLED, summary="stopped")   # nothing once it ended

    def _on_fetch_attempt(self, fetch_id: int, briefing: Briefing | None, error: NotionError | None,
                          attempt: int) -> None:
        if fetch_id != self._fetch_id or self.state == STATE_QUITTING:
            return
        self._fetch_attempts += 1
        self._live_fetch_attempt(briefing, error, attempt)
        if briefing is None:
            logger.info("Fetch attempt %d failed: %s", attempt, error)
            self._fetch_error = error
            self._log_fetch_error(error)
            self._on_loading_error()
        else:
            logger.info("Fetch attempt %d: updated=%r run=%s fresh=%s", attempt,
                        briefing.header.updated_raw, briefing.header.run or "-",
                        self._freshness(briefing).fresh)
            self._fetch_error = None
            self._checked_at = time.monotonic()
            self._log_fetch(briefing)
            if self._fetch_attempts == 1 and self._polling and not self._freshness(briefing).fresh:
                self._activity(hud.TAG_WAIT, f"Waiting for the {self._fetch_poll_run} briefing",
                               f"checking Notion {self._interval_text()}")
            self._accept_briefing(briefing)
            if self.state == STATE_WAITING and self._cached_is_fresh():
                self._arrive()
        self._refresh_views()
        if self._greeting_pending and self._fetch_attempts == 1:
            self._finish_greeting()   # the first answer (a briefing or an error) is in: greet now

    def _log_fetch(self, briefing: Briefing) -> None:
        """One activity row per new page content (polling re-reads the same page every minute)."""
        key = briefing.content_key
        if key == self._logged_fetch:
            return
        first = not self._logged_fetch
        self._logged_fetch, self._logged_error = key, ""
        run = briefing.header.run
        sub = _plural(len(briefing.lines), "line") + (f" {DOT} {run} run" if run else "")
        self._activity(hud.TAG_DONE, "Fetched briefing" if first else "Briefing updated", sub)

    def _log_fetch_error(self, error: NotionError | None) -> None:
        text = _short(str(error)) if error is not None else ""
        if text and text != self._logged_error:
            self._logged_error = text
            self._activity(hud.TAG_STOP, "Couldn't load the briefing", text)

    def _accept_briefing(self, briefing: Briefing) -> None:
        if self._script is not None:
            if self._is_newer_briefing(briefing):
                self._newer_briefing(briefing)
            else:
                logger.info("Ignoring a newer briefing: the reading screen already shows one")
            return
        self._briefing = self._take_actions(briefing)
        self.rundown.ensure(self._briefing)     # [briefing] rundown: made once per page, on the ask thread
        if self.state == STATE_READING:
            self._begin_reading()
        else:
            self._refresh_prefetch()

    # ---- the short rundown ([briefing] rundown; rundown_ui) -----------------------------------------------------

    def _reading_script(self, include_note: bool) -> Script | None:
        """The script the reading screen plays: the whole page, or (the rundown on) the rundown first and the whole
        page after it; None while this page's rundown is being made (never the whole page in its place)."""
        full = self._build_script(include_note)
        if not self.rundown.enabled:
            return full
        made = self.rundown.ensure(self._briefing)
        if made is None:
            return None
        return rundown_ui.rundown_script(full, made, address=self.config.assistant.address)

    def _show_rundown_wait(self) -> None:
        """The BRIEFING screen while the rundown is made: "Putting your briefing together..." (Play waits; past
        rundown_ui.WAIT_GRACE_S it plays Jarvis's own ranking at once)."""
        reading = self.window.reading
        self._reading_error = False
        run = self._run_label()
        reading.set_header(f"{run} briefing" if run else "Briefing", "")
        reading.set_rundown("", "", "")
        self.blocks.clear()
        reading.show_message(rundown_ui.WAIT_TEXT)
        reading.set_status("Putting it together")
        self._set_briefing_speech("")
        waited = self.rundown.waited_s(self._briefing)
        reading.set_controls("Play", waited >= rundown_ui.WAIT_GRACE_S, False)
        reading.set_read_everything(False, "Available once the briefing is ready")
        self._update_reading_controls()
        if waited < rundown_ui.WAIT_GRACE_S:
            self._rundown_grace_timer.start(int((rundown_ui.WAIT_GRACE_S - waited) * 1000) + 50)

    def _on_rundown_grace(self) -> None:
        """The rundown is still out past the grace: the wait screen's Play works (it plays Jarvis's own ranking)."""
        if self.state == STATE_READING and self._script is None and self.rundown.pending(self._briefing):
            self.window.reading.set_controls("Play", True, False)
            self._update_reading_controls()

    def _rundown_fallback_now(self) -> bool:
        """The rundown is still out: Jarvis's own ranking shows at once (Claude's lands in its place later). True when
        it does: the reading screen that waited shows it, the prompt prepares its audio."""
        if self.rundown.fallback_now(self._briefing) is None:
            return False
        self._rundown_grace_timer.stop()
        if self.state == STATE_READING:
            if self._script is None and not self.startup_error:
                self._begin_reading()
        else:
            self._refresh_prefetch()
        self._post_rundown_board()
        return True

    def _rundown_count(self) -> int | None:
        """How many things the rundown of the shown page has (None: no rundown, or not in yet)."""
        made = self.rundown.current(self._briefing)
        return len(made.items) if made is not None else None

    def _on_rundown_ready(self, key: str) -> None:
        """A page's rundown is in: the reading screen that waited for it reads it, the prompt prepares its audio, the
        board gets the Briefing group and an announcement that waited says the count."""
        if self.state == STATE_QUITTING or self._briefing is None or key != self.rundown.key_of(self._briefing):
            return
        self._rundown_grace_timer.stop()
        script = self._script
        if self.state == STATE_READING:
            if script is None and not self.startup_error:
                self._begin_reading()
            elif script is not None and script.rundown and self._rundown_changed(script):
                # Claude's rundown landed after Jarvis's own was shown: in its place now while that reading has not
                # started (or has finished), else for the next Play.
                if self.player.state in (IDLE, FINISHED):
                    self._rescript_rundown()
                else:
                    self._rundown_rescript_due = True
        else:
            self._refresh_prefetch()
        self._post_rundown_board()
        self._release_announce()

    def _rundown_changed(self, script: Script) -> bool:
        """The shown rundown's words differ from the script's first section (a newer rundown is in)."""
        made = self.rundown.current(self._briefing)
        if made is None or not script.sections:
            return False
        full = dataclasses.replace(script, sections=script.sections[1:], rundown=False)
        fresh = rundown_ui.rundown_script(full, made, address=self.config.assistant.address)
        return fresh.sections[0] != script.sections[0]

    def _post_rundown_board(self) -> None:
        if self.state != STATE_QUITTING:
            self.rundown.post_board(self._briefing)

    def on_briefing_button(self, frame_id: str, row: int, act: str, token: str = "") -> None:
        """A button of the board's Briefing group (desk_ui): rundown_ui acts on it (it never sends or approves; a
        token that is not the row's now does nothing)."""
        if self.state != STATE_QUITTING:
            self.rundown.on_request(frame_id, row, act, token)

    def on_rundown_answered(self) -> None:
        """The owner's answer changed the shown rundown (no new run): the board's group again, and the words for the
        next Play (at once while nothing plays, else when this reading ends)."""
        self._post_rundown_board()
        script = self._script
        if script is not None and script.rundown:
            if self.player.state in (IDLE, FINISHED):
                self._rescript_rundown()
            else:
                self._rundown_rescript_due = True
        elif self.state not in (STATE_READING, STATE_QUITTING):
            self._refresh_prefetch()

    def _rescript_rundown(self) -> None:
        """The shown rundown's words again (after an answer): the same whole page after it."""
        self._rundown_rescript_due = False
        script, made = self._script, self.rundown.current(self._briefing)
        if script is None or not script.rundown or made is None:
            return
        full = dataclasses.replace(script, sections=script.sections[1:], rundown=False)
        self._script = rundown_ui.rundown_script(full, made, address=self.config.assistant.address)
        self._submit_all(self._script)
        self._render_reading()

    def plan_tomorrow_from_briefing(self) -> None:
        """The Briefing group's Plan tomorrow (a packed day): the day plan for tomorrow, as a click starts one; its
        blocks are cards that wait for the owner's own Add."""
        if self.ask is None or not self._plan_on():
            self._jarvis("Day plans need Ask and the productivity bundle on.", tone=hud.TONE_WARN)
            return
        if not self.ask.submit_mode(ModeRequest(MODE_PLAN, ORIGIN_CHOICE, part=PART_TOMORROW), "Plan tomorrow"):
            logger.info("Briefing: Plan tomorrow did not start (busy)")

    def _defer_announce(self, greeting: bool) -> bool:
        """The rundown of this page is being made: the announcement waits for its count (at most the run's time).
        True when it waits."""
        if self._announce_waited or not self.rundown.pending(self._briefing):
            return False
        if self._announce_deferred is None:
            wait_s = min(150.0, self.rundown.timeout_s + 15.0)
            self._rundown_announce_timer.start(int(wait_s * 1000))
            logger.info("The announcement waits for the rundown")
        self._announce_deferred = bool(greeting) or bool(self._announce_deferred)
        return True

    def _release_announce(self) -> None:
        greeting = self._announce_deferred
        if greeting is None:
            return
        self._announce_deferred = None
        self._rundown_announce_timer.stop()
        self._announce_waited = True
        try:
            self._announce(greeting=greeting)
        finally:
            self._announce_waited = False

    def _on_rundown_announce_timeout(self) -> None:
        if self.state != STATE_QUITTING:
            if self._rundown_fallback_now():
                logger.info("The rundown took too long: Jarvis's own ranking is shown, and announced")
            else:
                logger.info("The rundown took too long: the announcement goes without its count")
            self._release_announce()

    def _on_fetch_done(self, fetch_id: int, result: PollResult) -> None:
        if fetch_id != self._fetch_id or self.state == STATE_QUITTING:
            return
        self._fetch_stop = None
        self._live_fetch_done(result)
        logger.info("Fetching finished after %d attempt(s): %s", result.attempts, _describe_poll(result))
        if result.briefing is None and result.error is not None:
            self._fetch_error = result.error
        if self.state == STATE_WAITING and self._call_arrival_held:
            logger.info("The %s briefing is in; it comes forward when the call ends", self.expected_run or "new")
            return
        if self.state == STATE_WAITING:
            # Nothing new arrived in time (or Notion kept failing): nothing is shown or said; the
            # slot stays open, so the catch-up looks again at the next logon or unlock.
            logger.info("No new %s briefing arrived; nothing shown", self.expected_run or "")
            self.quit()
            return
        background = self._background_run
        self._background_run = None
        if result.timed_out and self.expected_run:
            later = "the last one stays under BRIEFING" if background else "Read now plays the last one"
            self._activity(hud.TAG_WAIT, f"No new {self.expected_run} briefing yet", later)
        if self.state == STATE_READING and self._script is None:
            if self._briefing is not None:
                self._begin_reading()
            else:
                self._on_loading_error()
            self._update_service_chips()
            return
        self._refresh_prefetch()
        self._refresh_views()

    @_live.quiet()
    def _live_fetch_attempt(self, briefing: Briefing | None, error: NotionError | None, attempt: int) -> None:
        """One note per attempt on the fetch's LIVE view step (the page id is never shown)."""
        step = self._fetch_task.find(_live.BRIEFING_FETCH)
        if step is _live.NO_STEP:
            return
        if briefing is None:
            step.note(f"Attempt {attempt}: {_without_ids(str(error)) if error else 'no answer'}")
            return
        hour24 = self.config.display.hour24
        run = f", {briefing.header.run} run" if briefing.header.run else ""
        fresh = self._freshness(briefing).fresh
        state = ("new" if fresh else "not new yet") if self._fetch_poll_run else "read"
        step.note(f"Attempt {attempt}: updated {_short_updated(briefing.header, self._now(), hour24)}{run} - {state}")

    @_live.quiet()
    def _live_fetch_done(self, result: PollResult) -> None:
        task = self._fetch_task
        step = task.find(_live.BRIEFING_FETCH)
        if step is _live.NO_STEP:
            return
        briefing = result.briefing
        if briefing is not None:
            step.field("Updated", _short_updated(briefing.header, self._now(), self.config.display.hour24))
            if briefing.header.run:
                step.field("Run", briefing.header.run)
            step.field("Lines", str(len(briefing.lines)))
            step.field("Proposals found", str(len(self._source_lists.get(SOURCE_BRIEFING, ()))))
            step.field("Deadlines found", str(len(self._page_deadlines)))
        if result.stopped:
            status, word, summary = _live.STATUS_CANCELLED, "", "stopped"
        elif result.timed_out:
            status, word = _live.STATUS_WARN, "NOTHING NEW"
            summary = f"no new {self._fetch_poll_run or ''} briefing yet"
        elif briefing is None and result.error is not None:
            status, word, summary = _live.STATUS_FAILED, "", _without_ids(str(result.error))
        else:
            status, word, summary = _live.STATUS_OK, "", _plural(result.attempts, "attempt")
        step.done(status, status_text=word, summary=summary)
        task.finish(status, status_text=word, summary=summary)

    # ---- proposed actions ------------------------------------------------------------------

    def _take_actions(self, briefing: Briefing) -> Briefing:
        """Move the page's "Proposed actions" section into the approval cards and its
        "Deadlines" section into DEADLINES; neither is shown in the transcript or spoken.

        Polling reads the same page every minute, so the sections are only
        parsed again when the page content changed.
        """
        key = briefing.content_key
        if key != self._actions_key:
            # Deadlines first, ending at a "Proposed actions" heading: either section may be
            # nested inside the other and both still land where they belong.
            headings = self.config.actions.headings
            deadlines, lines = extract_deadlines(briefing.lines, stop_names=headings)
            actions, lines = extract_actions(lines, headings, link_hosts=self.config.actions.link_hosts)
            self._actions_key, self._actions_lines = key, tuple(lines)
            self._page_deadlines = deadlines
            self._set_source(SOURCE_BRIEFING, actions)
            self._render_agenda()
        if len(self._actions_lines) == len(briefing.lines):
            return briefing
        return dataclasses.replace(briefing, lines=self._actions_lines)

    def _pending_actions(self) -> list[ProposedAction]:
        """Proposals that take a decision and have not been decided yet (as their cards show
        them: with the Edit dialog's changes), Ask's included."""
        return [self._effective(action) for action in self._actions
                if action.decidable and not self._store.is_decided(action.id)]

    def _pending_page_actions(self) -> list[ProposedAction]:
        """The briefing's own pending proposals: what the spoken "Needs your OK" reads (never an
        Ask card, never a standing agent's or rule's) and what Ask sees of the briefing."""
        return [action for action in self._pending_actions() if action.source == SOURCE_BRIEFING]

    def _set_source(self, source: str, actions: Sequence[ProposedAction]) -> None:
        """Replace one source's cards (the briefing's on a new page, Ask's after an answer); the
        cards shown are all sources merged (_merged_actions), so a briefing refresh keeps the Ask
        cards and an Ask keeps the briefing's."""
        self._source_lists[source] = list(actions)
        self._set_actions(self._merged_actions())

    def _merged_actions(self) -> list[ProposedAction]:
        """ASK first, then CAPTURE (build plan item 3), then AGENTS (standing agents' and rules'), then BRIEFING. A
        card whose id the briefing
        also has is information only ("Already in your list under BRIEFING"): the briefing's card stays the one
        to decide (the same id is the same proposal and has one decision); a standing card whose id an Ask card
        has already is left out."""
        briefing = self._source_lists[SOURCE_BRIEFING]
        page_ids = {action.id for action in briefing}
        merged: list[ProposedAction] = []
        seen: set[str] = set()
        for source in (SOURCE_ASK, SOURCE_CAPTURE, SOURCE_STANDING):
            for action in self._source_lists.get(source, ()):
                if action.id in page_ids and not action.error:
                    action = with_error(action, ALREADY_LISTED_TEXT)
                if action.id not in seen and action.id not in page_ids:
                    seen.add(action.id)
                    merged.append(action)
        return merged + briefing

    def _take_ask_cards(self, cards: Sequence[ProposedAction], replace_mode: str = "", window: Any = None,
                        thread: tuple[str, str] | None = None) -> None:
        """An Ask's cards, above the earlier Ask cards. A card in its hidden hold, queued or on its way
        keeps its content (the same id from the new answer is left out); at most _ASK_CARDS_MAX
        stay, the oldest that is not on its way going first. ``replace_mode`` "plan" with the new
        plan's ``window`` (dayplan.PlanWindow): the earlier plan cards that are still undecided,
        unedited, not held or on their way, on that day and overlapping its hours go (R39);
        every other earlier plan card stays ("plan my morning" then "plan my afternoon" keeps both).
        ``replace_mode`` "nudge" with ``thread`` (account, thread id): a "Tell Jarvis what to say" draft
        replaces only the unedited, undecided nudge card of that thread (R31)."""
        old = self._source_lists[SOURCE_ASK]
        if replace_mode == MODE_NUDGE and thread is not None:
            gone_ids = {action.id for action in old if self._replaceable_nudge_card(action, thread)}
            for action_id in gone_ids:
                for kept in (self._edits, self._hints, self._reviewed):
                    kept.pop(action_id, None)
            old = [action for action in old if action.id not in gone_ids]
        if replace_mode == MODE_PLAN and window is not None:
            gone = [action for action in old if self._replaceable_plan_card(action, window)]
            if gone:
                kept = sum(1 for action in old if action.mode == MODE_PLAN) - len(gone)
                logger.info("Plan: replaced %d earlier plan card(s), kept %d", len(gone), kept)
                self._live_replaced(len(gone), kept, window)
                gone_ids = {action.id for action in gone}
                old = [action for action in old if action.id not in gone_ids]
        old_ids = {action.id for action in old}
        fresh = [card for card in cards if not (card.id in self._jobs and card.id in old_ids)]
        fresh_ids = {card.id for card in fresh}
        merged = fresh + [action for action in old if action.id not in fresh_ids]
        while len(merged) > _ASK_CARDS_MAX:
            victim = next((action for action in reversed(merged) if action.id not in self._jobs), None)
            if victim is None:
                break
            merged.remove(victim)
        self._set_source(SOURCE_ASK, merged)

    def _take_standing_cards(self, cards: Sequence[ProposedAction]) -> None:
        """The standing agents' and rules' cards (standing_ui loads them from their run files): they replace the
        earlier ones, a card in its hidden hold, queued or on its way keeping its content (and staying even when
        the new list leaves it out); at most _STANDING_CARDS_MAX stay, the oldest that is not on its way going
        first. A card of another source or without a standing mode is refused here (logged by count)."""
        old = {action.id: action for action in self._source_lists[SOURCE_STANDING]}
        fresh: list[ProposedAction] = []
        refused = 0
        for card in cards:
            if card.source != SOURCE_STANDING or card.mode not in STANDING_MODES:
                refused += 1
                continue
            if card.id in self._jobs and card.id in old:
                card = old[card.id]
            if all(card.id != kept.id for kept in fresh):
                fresh.append(card)
        fresh_ids = {card.id for card in fresh}
        fresh += [action for action in old.values() if action.id in self._jobs and action.id not in fresh_ids]
        while len(fresh) > _STANDING_CARDS_MAX:
            victim = next((action for action in reversed(fresh) if action.id not in self._jobs), None)
            if victim is None:
                break
            fresh.remove(victim)
        if refused:
            logger.warning("Standing: %d card(s) of another source refused", refused)
        self._set_source(SOURCE_STANDING, fresh)

    def _take_capture_cards(self, pairs: Sequence[tuple[str, ProposedAction]]) -> None:
        """Build plan item 3: the capture cards (capture_ui: every kept capture's cards, from captures.json) replace the
        earlier ones; a card in its hidden hold, queued or on its way keeps its content (and stays even when the new
        list leaves it out); at most _CAPTURE_CARDS_MAX stay, the oldest that is not on its way going first. A card of
        another source or mode is refused here (logged by count)."""
        old = {action.id: action for action in self._source_lists[SOURCE_CAPTURE]}
        fresh: list[ProposedAction] = []
        refused = 0
        groups: dict[str, list[ProposedAction]] = {}
        for capture_id, card in pairs:
            groups.setdefault(capture_id, []).append(card)
        ordered = [card for capture_id in reversed(list(groups)) for card in groups[capture_id]]
        for card in ordered:                                      # the newest capture first, each in its own order
            if card.source != SOURCE_CAPTURE or card.mode != MODE_CAPTURE:
                refused += 1
                continue
            if card.id in self._jobs and card.id in old:
                card = old[card.id]
            if all(card.id != kept.id for kept in fresh):
                fresh.append(card)
        fresh_ids = {card.id for card in fresh}
        fresh += [action for action in old.values() if action.id in self._jobs and action.id not in fresh_ids]
        while len(fresh) > _CAPTURE_CARDS_MAX:
            victim = next((action for action in reversed(fresh) if action.id not in self._jobs), None)
            if victim is None:
                break
            fresh.remove(victim)
        if refused:
            logger.warning("Capture: %d card(s) of another source refused", refused)
        self._set_source(SOURCE_CAPTURE, fresh)

    def _replaceable_nudge_card(self, action: ProposedAction, thread: tuple[str, str]) -> bool:
        """An unedited, undecided nudge card of ``thread`` (account, thread id), not held or on its way: what
        a "Tell Jarvis what to say" draft replaces (R31)."""
        if action.mode != MODE_NUDGE or (action.account, action.field("thread")) != thread:
            return False
        if action.id in self._jobs or self._store.is_decided(action.id) or self._is_edited(action):
            return False
        return not (self._send_hold is not None and self._send_hold.action.id == action.id)

    def _replaceable_plan_card(self, action: ProposedAction, window: Any) -> bool:
        """An earlier plan card a new plan of ``window`` replaces (R39): undecided, unedited, not held or in a
        job, on the window's day and overlapping its hours."""
        if action.mode != MODE_PLAN or action.start is None or action.end is None:
            return False
        if action.id in self._jobs or self._store.is_decided(action.id) or self._is_edited(action):
            return False
        if self._send_hold is not None and self._send_hold.action.id == action.id:
            return False
        start, end = action.start.replace(tzinfo=None), action.end.replace(tzinfo=None)
        return start.date() == window.day and start < window.end and window.start < end

    @_live.quiet()
    def _live_replaced(self, gone: int, kept: int, window: Any) -> None:
        """The plan's "Answer and cards" step says which earlier plan cards it replaced."""
        ask = self.ask
        task = getattr(ask, "finishing_task", _live.NO_TASK) if ask is not None else _live.NO_TASK
        step = task.find(_live.ASK_CARDS)
        step.note(f"Replaced {_plural(gone, 'earlier plan card')} of {window.label}; kept {_plural(kept, 'other')}")

    def _action(self, action_id: str) -> ProposedAction | None:
        """The proposal as the page has it."""
        return next((action for action in self._actions if action.id == action_id), None)

    def _current(self, action_id: str) -> ProposedAction | None:
        """The proposal as its card shows it (and as Approve carries it out): the page's line
        with the Edit dialog's changes."""
        action = self._action(action_id)
        return self._effective(action) if action is not None else None

    def _shown(self, action_id: str) -> ProposedAction | None:
        """The proposal as its card shows it: while it is held, queued or on its way, and after Jarvis
        carried it out, exactly what was sent (a newer page with the
        same id never changes that card); otherwise as _current."""
        running = self._running.get(action_id)
        if running is not None and running[1]:
            return running[0]
        if action_id in self._carried and self._store.get(action_id):
            return self._carried[action_id]
        return self._current(action_id)

    def _is_edited(self, page: ProposedAction) -> bool:
        """The Edit dialog changed what the card carries out (ticking new recipients alone does not
        count: the message is the same)."""
        if page.id not in self._edits:
            return False
        effective = self._effective(page)
        return dataclasses.replace(effective, confirmed=page.confirmed) != page

    def _effective(self, action: ProposedAction) -> ProposedAction:
        edit = self._edits.get(action.id)
        if edit is None:
            return action
        try:
            return apply_edit(action, edit)
        except EditError:
            # The page changed under the edit (same id, other content): the card shows the page.
            logger.info("Dropped the edit of action %s: it no longer fits the briefing's line", action.id)
            self._edits.pop(action.id, None)
            return action

    def _set_actions(self, actions: list[ProposedAction]) -> None:
        """Show ``actions`` (all sources, merged) as the cards. With Ask or standing cards among them each
        source gets a group header (ASK, AGENTS, then BRIEFING), Ask's labels read "ASK \u00b7 MOVE" and a
        standing card's "RULE \u00b7 TODO" (or "AGENT \u00b7 ...")."""
        if actions == self._actions:
            return
        self._actions = list(actions)
        ids = {action.id for action in self._actions}
        for kept in (self._edits, self._checks, self._hints, self._carried, self._mismatch_seen, self._reviewed,
                     self._result_notes):
            for action_id in [key for key in kept if key not in ids]:
                del kept[action_id]
        for action_id in [key for key in self._undos if key not in ids]:
            # Its card was cleared: its Undo goes (logged by id only).
            del self._undos[action_id]
            logger.info("Undo of action %s is no longer offered (its card was cleared)", action_id)
        self._sync_undo_timer()
        hold = self._send_hold
        if hold is not None and hold.action.id not in ids:
            # Its card goes away during the hold: the owner already saw "Sent", so it goes now.
            self._finish_send_hold()
        if self._dialog is not None and self._dialog.action_id not in ids:
            self._dialog.reject()
        reading = self.window.reading
        reading.clear_action_cards()
        today = self._now().date()
        grouped = any(action.source != SOURCE_BRIEFING for action in self._actions)
        group = None
        for page_action in self._actions:
            if grouped and page_action.source != group:
                group = page_action.source
                reading.approvals.add_group_header(_GROUP_TITLES.get(group, group),
                                                   sum(1 for action in self._actions if action.source == group))
            action = self._shown(page_action.id) or self._effective(page_action)
            view = card_view(action, today)
            label = view.kind_label + (EDITED_MARK if self._is_edited(page_action) else "")
            if page_action.source == SOURCE_ASK:
                label = f"{_MODE_TITLES.get(page_action.mode) or _GROUP_TITLES[SOURCE_ASK]} {DOT} {label}"
            elif page_action.source == SOURCE_STANDING:
                label = f"{_STANDING_TITLES.get(page_action.mode) or _GROUP_TITLES[SOURCE_STANDING]} {DOT} {label}"
            elif page_action.source == SOURCE_CAPTURE:
                label = f"{_GROUP_TITLES[SOURCE_CAPTURE]} {DOT} {label}"
            reading.add_action_card(action.id, label, view.title, _card_detail(action, view, today),
                                    view.decidable, **_card_options(action, view))
            self._show_card_state(action.id)   # also sets the note (warnings) while it waits
        self._sync_card_locks()
        self._refresh_actions_ui()
        self._request_peeks()

    def _show_card_state(self, action_id: str) -> None:
        """The card's status from its hold, the running job (an Undo included) or the saved decision.

        While the card waits for a decision (pending, or failed / unknown and kept for
        a retry) its note is shown again: WORKING... clears the note. An RSVP, Move or
        Cancel card also gets its check line, its Edit / Copy links and the text of its
        right-hand button (Accept, Sign in, Retry, or Done when Jarvis may not change
        the event) here; a Reply / Email card its FROM line and recipient chips, Edit
        and Send / Retry (Done when Jarvis can't send it: Copy and Open instead).
        """
        card = self.window.reading.action_card(action_id)
        if card is None or not card.actionable:
            return
        action = self._shown(action_id)
        stage = self._jobs.get(action_id)
        entry = self._store.get(action_id) or {}
        status = entry.get("status", "")
        event = action is not None and action.changes_event
        mail = action is not None and action.sends_mail
        mail_status = self._mail_status(action) if mail else None
        if event:
            self._sync_event_card(card, action, status, stage)
        elif mail and mail_status is not None:
            self._sync_mail_card(card, action, status, stage, mail_status)
        elif action is not None and _adds_event(action) and stage is None:
            # After an unknown outcome the button says what it does: count down and add again
            # (Google is asked for the existing event first, so a retry never adds a second one).
            approve = card_view(action, self._now().date()).approve_text or "Approve"
            card.set_approve_text(RETRY_TEXT if status == STATUS_UNKNOWN else approve)
        running = self._running.get(action_id)
        if action is not None and (stage == _STAGE_HOLD or (action.held and stage == _STAGE_WORKING
                                                              and running is not None and running[1])):
            # A Send / Cancel: "Sent" at once (its hidden hold, then its call); Undo only during the hold.
            card.set_status(hud.CARD_SENT, sent_text(action) or "Sent")
            card.set_undo(UNDO_TEXT if stage == _STAGE_HOLD else "")
            return
        if stage is not None:
            if stage == _STAGE_SIGNIN:
                card.set_status(hud.CARD_SIGNIN,
                                f"Waiting for Google sign-in ({action.account})" if event or mail else "")
            else:
                card.set_status(hud.CARD_WORKING)
            return
        if status == STATUS_FAILED:
            # A Reply / Email that failed was certainly not sent: say that on the result line (two
            # lines at most); Gmail's reason goes into the note, which shows all of it.
            message = MAIL_FAILED_TEXT if mail else entry.get("message", "")
        elif status == STATUS_UNKNOWN and action is not None and action.carried:
            message = UNKNOWN_MAIL_CARD_TEXT if mail else UNKNOWN_CARD_TEXT
        elif status == STATUS_SENT:
            message = entry.get("message", "") or (result_text(action, status) if action is not None else "")
        else:
            message = result_text(action, status) if action is not None else ""
        shown = _CARD_FOR_STATUS.get(status, hud.CARD_PENDING)
        block = action is not None and action.kind == TODO
        link_text = _BLOCK_LINK_TEXT if block else (_EVENT_LINK_TEXT if event else "")
        offer = self._undos.get(action_id)
        if offer is not None and shown in (hud.CARD_ADDED, hud.CARD_SENT):
            # The confirmed state with the time of the change while its Undo is offered ("ADDED - 2:41 PM").
            when = _clock_text(offer.at, self._now(), self.config.display.hour24)
            message = f"{message or result_text(offer.action, status) or 'Added'} {DOT} {when}"
        card.set_status(shown, message, entry.get("link", ""), link_text)
        if action is None or shown not in (hud.CARD_PENDING, hud.CARD_FAILED, hud.CARD_UNKNOWN):
            if offer is not None and shown in (hud.CARD_ADDED, hud.CARD_SENT):
                card.set_undo(RETRY_TEXT if offer.note else UNDO_TEXT, "Reverses exactly this change")
                card.set_note(offer.note)
            else:   # no Undo (any more): 10 minutes passed, it was reversed or refused, or none was offered
                card.set_undo("")
                if self._result_notes.get(action_id):
                    card.set_note(self._result_notes[action_id])
                elif entry.get("undo") == UNDO_INTERRUPTED:   # its result, no Retry: check the calendar
                    card.set_note(UNDO_INTERRUPTED_NOTE)
            return
        if event:
            card.set_note(self._event_note(action, status, entry))
        elif mail and mail_status is not None:
            card.set_note(self._mail_card_note(action, status, entry, mail_status))
        elif status == STATUS_UNKNOWN and _adds_event(action):
            reason = _CHECK_BEFORE_RETRY_RE.sub("", entry.get("message", ""))
            card.set_note(f" {DOT} ".join(part for part in (reason, card_view(action, self._now().date()).note)
                                          if part))
        elif card.note() != CALENDAR_SETUP_NOTE:
            # A Calendar event or a Todo's block: the question about its account, if any, first; a
            # to-do a created plan block serves says so (R28).
            hint = self._hints.get(action_id, "")
            note = f" {DOT} ".join(part for part in (hint, self._planned_notes.get(action_id, ""),
                                                     card_view(action, self._now().date()).note) if part)
            if note or card.note().startswith(_ACCOUNT_NOTE_PREFIXES):
                card.set_note(note)

    def _sync_event_card(self, card: hud.ActionCard, action: ProposedAction, status: str,
                         stage: str | None) -> None:
        """An RSVP, Move or Cancel card's check line, tools row (Edit / Sign in / Open event,
        Copy) and button text."""
        decided = self._store.is_decided(action.id)
        idle = stage is None and not decided and self.state != STATE_QUITTING
        text, tooltip, warn = self._check_view(action, status)
        card.set_check_line(text, tooltip, warn=warn)
        card.set_tool_slot(self._tool_slot(action, status))
        card.set_edit_enabled(self._tools_enabled(action.id))
        card.set_copy_text(self._copy_label(action))
        if idle:
            card.set_approve_text(self._approve_text(action, status))

    # ---- Reply / Email cards ------------------------------------------------------------------

    def _mail_status(self, action: ProposedAction) -> MailStatus:
        """What a Reply / Email card shows about sending (executor.mail_status; files only)."""
        try:
            status = self._executor.mail_status(action)
        except Exception as exc:  # noqa: BLE001 - the card becomes a hand-off, nothing is sent
            logger.warning("Could not check the sending account of action %s (%s)", action.id, type(exc).__name__)
            return MailStatus(action.account, "", f"From: {action.account}", PROBLEM_SETUP,
                              f"Couldn't check the {action.account} account - use {hand_off_tools(action)} instead",
                              hand_off=True)
        if not self.config.calendar.enabled and status.hand_off:
            status = dataclasses.replace(status, note=MAIL_OFF_NOTE.format(tools=hand_off_tools(action)))
        return status

    def _recipient_chips(self, action: ProposedAction, status: MailStatus, *,
                         badges: bool = True) -> tuple[list[hud.RecipientChip], list[hud.RecipientChip]]:
        """The card's (or Edit dialog's) To and Cc chips: what is sent, each new one red until it is
        ticked in Edit; the sending account's own address red with SENDING ACCOUNT (Send refuses
        until it is removed in Edit)."""
        review = status.review
        if review is None:
            return ([hud.RecipientChip(address) for address in action.recipients()],
                    [hud.RecipientChip(address) for address in action.cc()])
        ticked = {address.casefold() for address in action.confirmed}

        def chip(address: str) -> hud.RecipientChip:
            kind = review.kind_of(address)
            if badges and kind == RECIPIENT_OWN_KIND:   # the sending account itself: Send refuses
                return hud.RecipientChip(address, hud.RECIPIENT_OWN)
            if not badges or kind != RECIPIENT_NEW_KIND:
                return hud.RecipientChip(address)
            confirmed = address.casefold() in ticked
            return hud.RecipientChip(address, hud.RECIPIENT_CONFIRMED if confirmed else hud.RECIPIENT_NEW)

        return [chip(address) for address in review.to], [chip(address) for address in review.cc]

    def _recipient_state(self, status: MailStatus, address: str) -> str:
        """An address typed into the Edit dialog: hud.RECIPIENT_OWN / _NEW / _KNOWN."""
        try:
            kind = classify([address], own=status.sender, trusted_domains=self.config.actions.trusted_domains,
                            history=self._history).get(address, RECIPIENT_NEW_KIND)
        except Exception as exc:  # noqa: BLE001 - unknown counts as new (it needs a tick)
            logger.debug("Could not classify a recipient (%s)", type(exc).__name__)
            kind = RECIPIENT_NEW_KIND
        if kind == RECIPIENT_OWN_KIND:
            return hud.RECIPIENT_OWN
        return hud.RECIPIENT_NEW if kind == RECIPIENT_NEW_KIND else hud.RECIPIENT_KNOWN

    def _sync_mail_card(self, card: hud.ActionCard, action: ProposedAction, status: str, stage: str | None,
                        mail: MailStatus) -> None:
        """A Reply / Email card's FROM line, chips, Edit and button text."""
        decided = self._store.is_decided(action.id)
        idle = stage is None and not decided and self.state != STATE_QUITTING
        to, cc = self._recipient_chips(action, mail, badges=not mail.hand_off and not decided)
        card.set_recipients(mail.from_text.removeprefix("From: "), to, cc)
        card.set_edit_enabled(self._tools_enabled(action.id))
        if idle:
            card.set_approve_text(self._mail_button(status, mail))

    @staticmethod
    def _mail_button(status: str, mail: MailStatus) -> str:
        """Done while Jarvis can't send from this card (not set up, blocked, empty: Copy / Open
        instead); Retry after an unknown outcome, and after a failure unless the account must sign
        in again first (the note then says "click Send to sign in again"); else Send."""
        if mail.hand_off:
            return DONE_TEXT
        if status == STATUS_UNKNOWN or (status == STATUS_FAILED and not mail.sign_in):
            return RETRY_TEXT
        return SEND_TEXT

    def _mail_card_note(self, action: ProposedAction, status: str, entry: Mapping[str, Any],
                        mail: MailStatus) -> str:
        """A Reply / Email card's amber note: what its last Send click needs next, why its outcome
        is unknown, why it can't send (sign-in, new recipients), then the line's own notes."""
        button = self._mail_button(status, mail)   # the notes name the button the card shows
        parts = [_for_button(self._hints.get(action.id, ""), button)]
        if status == STATUS_UNKNOWN:
            parts.append(_CHECK_BEFORE_RETRY_RE.sub("", entry.get("message", "")))
        elif status == STATUS_FAILED:
            parts.append(_NOTHING_SENT_RE.sub("", entry.get("message", "")))
        asking = self._account_dialog is not None and self._account_dialog.alias == action.account
        # The NEW RECIPIENT note is the card's own helper line under its ticks ("Tick ... first, then Send.").
        if not self._signing_in(action.account) and not asking and mail.note != NEW_RECIPIENT_NOTE:
            parts.append(_for_button(mail.note, button))
        parts.append(card_view(action, self._now().date()).note)
        return f" {DOT} ".join(dict.fromkeys(part for part in parts if part))

    def _approve_text(self, action: ProposedAction, status: str) -> str:
        """Done while Jarvis can't act for the card's account (not set up for it, or its
        administrator blocks the app: the card is a hand-off, as in earlier versions); Sign in
        while the account is signed out (that click opens Google's sign-in); Done when Google's
        view of the event does not let Jarvis carry the card out; Retry after a failure or an
        unknown outcome; else Accept / Decline / Maybe, Move or Cancel event. A click does what
        the button says (approve_action asks this same function)."""
        if self._hand_off(action):
            return DONE_TEXT
        if self._needs_sign_in(action):
            return SIGN_IN_LINK_TEXT
        if self._blocked(action.id):
            return DONE_TEXT
        if status in (STATUS_FAILED, STATUS_UNKNOWN):
            return RETRY_TEXT
        return card_view(action, self._now().date()).approve_text or "Approve"

    def _hand_off(self, action: ProposedAction) -> bool:
        """Jarvis can't carry out cards of this account here: it is not set up for them
        (executor.readiness) or its administrator blocks the app (until a new Sign in works)."""
        if self._executor.readiness(action):
            return True
        state = self._accounts_state.get(action.account)
        return (state is not None and not state[0] and state[1] == PROBLEM_BLOCKED
                and self._connect_alias != action.account)

    def _tool_slot(self, action: ProposedAction, status: str) -> str:
        """The tools row's last place: Sign in while the account's administrator blocks the app
        (its right-hand button is Done), Google's own "Open event" when the line has no link and
        Jarvis won't act on the event or its outcome is unknown (to check it), else Edit."""
        if not self._executor.readiness(action) and self._hand_off(action):
            return hud.TOOL_SIGN_IN
        if (not action.link and self._google_link(action.id)
                and (self._blocked(action.id) or status == STATUS_UNKNOWN)):
            return hud.TOOL_OPEN
        return hud.TOOL_EDIT

    def _tools_enabled(self, action_id: str) -> bool:
        """Edit and Sign in open a dialog or the browser: only while nothing else runs (no hold,
        job or sign-in on any card), so nothing ever covers a held card's Undo."""
        return (self.state != STATE_QUITTING and not self._jobs and self._send_hold is None
                and not self._connect_running and self._batch is None and not self._store.is_decided(action_id))

    def _copy_label(self, action: ProposedAction) -> str:
        """The tools row's Copy: a Move's or Cancel's note (never sent); an RSVP's note too when
        Jarvis won't send the answer (the card is a hand-off or Done)."""
        label = copy_text(action)
        if not label and action.kind == RSVP and action.body and (self._hand_off(action) or self._blocked(action.id)):
            return "Copy note"
        return label

    def _google_link(self, action_id: str) -> str:
        """Google's own page of the card's event (from the check), when it is an allowed https link."""
        check = self._checks.get(action_id)
        link = check.link if check is not None else ""
        return link if link.startswith("https://") and link_allowed(link, self.config.actions.link_hosts) else ""

    def _blocked(self, action_id: str) -> bool:
        """Google's view of the card's event says Jarvis may not carry it out (not the
        organizer, not a guest, a series, all-day, not found)."""
        check = self._checks.get(action_id)
        return check is not None and not check.allowed and bool(check.reason)

    def _account_signed_in(self, alias: str) -> bool:
        state = self._accounts_state.get(alias)
        return state is not None and state[0]

    def _needs_sign_in(self, action: ProposedAction) -> bool:
        """The card's account is known to be signed out (its right-hand button reads Sign in)."""
        if self._executor.readiness(action):
            return False
        state = self._accounts_state.get(action.account)
        return state is not None and not state[0] and self._connect_alias != action.account

    def _check_view(self, action: ProposedAction, status: str = "") -> tuple[str, str, bool]:
        """The check line (text, tooltip, amber): Google's own view of the event (in amber when
        its title or time is not the line's), why Jarvis won't act on it, or why it is not
        shown (setup, sign-in); after Jarvis carried the card out, what Google has now.
        Everything that arrives by itself (a check, a sign-in state) goes here, in the room the
        card reserved for it, so it never moves a card; the amber note below the buttons only
        changes after a click on that card."""
        if status == STATUS_SENT:
            return self._after_view(action)
        reason = self._executor.readiness(action)
        if reason:
            return reason, "", True
        alias = action.account
        if self._connect_alias == alias:
            return f"Waiting for the Google sign-in of the {alias} account...", "", False
        signed_in, problem, message = self._accounts_state.get(alias, (True, "", ""))
        if not signed_in and problem and problem != PROBLEM_SIGNED_OUT and alias in getattr(self, "_outlook_calendars",
                                                                                              {}):
            line = message or OUTLOOK_SIGN_IN_LINE.format(alias=alias)   # Outlook's own words, never "Google"
            return line, line, True
        if not signed_in and problem and problem != PROBLEM_SIGNED_OUT:
            line = _PROBLEM_LINES.get(problem, _PROBLEM_LINE_OTHER).format(alias=alias)
            return line, sign_in_note(alias, problem=problem, message=message, sends_mail=self._sends_mail(alias),
                                      reads_mail=self._reads_mail(alias)), True
        check = self._checks.get(action.id)
        if check is not None:
            if check.reason:   # Jarvis won't act on this event: the reason, Google's view on hover
                return check.reason, f"{check.reason}\n{check.tooltip or check.text}", True
            return check.text, check.tooltip, not check.allowed or bool(check.mismatch)
        if action.id in self._peeking:
            return CHECK_SOON_TEXT, "", False
        if alias in self._accounts_state and not signed_in:
            return check_failure(action, CalendarNotSignedIn(problem=PROBLEM_SIGNED_OUT)).text, "", False
        return CHECK_LATER_TEXT, "", False

    def _after_view(self, action: ProposedAction) -> tuple[str, str, bool]:
        """The check line once Jarvis carried the card out: what Google has now, by the answer
        Google gave ("Google now: Speaker series \u00b7 you accepted")."""
        check = self._checks.get(action.id)
        title = check.title if check is not None else ""
        if action.kind == RSVP:
            what = _ANSWERED.get(action.field("answer"), "answered")
        elif action.kind == MOVE:
            what = when_text(action, self._now().date())
        else:
            what = "cancelled"
        text = AFTER_PREFIX + f" {DOT} ".join(part for part in (title, what) if part)
        return text, "", False

    def _event_note(self, action: ProposedAction, status: str, entry: Mapping[str, Any]) -> str:
        """The amber note of an RSVP, Move or Cancel card: what the last click on it needs next,
        why its outcome is unknown, then the line's own warnings."""
        parts = [self._hints.get(action.id, "")]
        if status == STATUS_UNKNOWN:   # why (the line above the note already says to check first)
            parts.append(_CHECK_BEFORE_RETRY_RE.sub("", entry.get("message", "")))
        parts.append(card_view(action, self._now().date()).note)
        return f" {DOT} ".join(dict.fromkeys(part for part in parts if part))

    def _sends_mail(self, alias: str) -> bool:
        """The account has the gmail_send feature in config.toml (its sign-ins ask to send email)."""
        account = self.config.accounts.get(alias)
        return account is not None and GMAIL_FEATURE in account.features

    def _reads_mail(self, alias: str) -> bool:
        """The account has the gmail_read feature in config.toml (its sign-ins ask to read email)."""
        account = self.config.accounts.get(alias)
        return account is not None and GMAIL_READ_FEATURE in account.features

    def _hint(self, action_id: str, text: str) -> None:
        """What the card's last Approve click needs next (its amber note until the next click)."""
        if text:
            self._hints[action_id] = text
        else:
            self._hints.pop(action_id, None)
        self._show_card_state(action_id)

    def _refresh_editable_cards(self) -> None:
        """Check lines, links, buttons and notes of every RSVP, Move and Cancel card, and the FROM
        line, chips and notes of every Reply / Email card (a sign-in changes them)."""
        for action in self._actions:
            if action.editable:
                self._show_card_state(action.id)

    def _refresh_actions_ui(self) -> None:
        """Pending count on the prompt chip, the STATUS bar, the panel meta and the calendar chip."""
        pending = len(self._pending_actions())
        total = sum(1 for action in self._actions if action.decidable)
        self.window.prompt.set_pending(pending)
        self.window.reading.set_pending(pending, total)
        self._look_call("on_pending", pending)          # the soft "waits on you" when a new card waits
        self._sync_mail_cards()
        self._sync_batch_bar()
        self._update_service_chips()
        self._render_followups()   # a row whose reply card waits reads "draft waiting" (R31)

    def _sync_mail_cards(self) -> None:
        """Every Reply / Email card that waits for a decision shows its recipients as they are now: an
        address Jarvis has just sent to is known, so its tick (and the disabled Send) goes from the other
        cards too. Nothing is sent; a card being carried out or decided keeps what it shows."""
        for action in self._actions:
            if (action.sends_mail and action.decidable and action.id not in self._jobs
                    and not self._store.is_decided(action.id)):
                self._show_card_state(action.id)

    def _decision_click_too_soon(self) -> bool:
        """True (and logged) for an Approve / Deny within 1 s of the previous one, on any card.

        Every click counts, also an ignored one, so a burst of clicks decides
        at most one proposal until the mouse rests for a second.
        """
        now = self._click_now()
        previous, self._decision_clicked_at = self._decision_clicked_at, now
        if now - previous < _DECISION_CLICK_GUARD_S:
            logger.info("Ignored a second approval click within 1 s")
            return True
        return False

    def _click_now(self) -> float:
        return self._click_clock() if self._click_clock is not None else time.monotonic()

    # ---- approval lock ----------------------------------------------------------------------

    def _lock_tip(self) -> str:
        """Why the cards are locked ("" when they are not)."""
        if self._connect_running:
            return SIGN_IN_LOCK_TIP
        if self._batch is not None:
            return BATCH_LOCK_TIP
        return LOCK_TIP if self._jobs else ""

    def _sync_card_locks(self) -> None:
        """Lock every card but the one being approved while an approval (a Send's hidden hold included),
        an Undo or a sign-in runs."""
        tip = self._lock_tip()
        for card in self.window.reading.approvals.cards():
            card.set_locked(bool(tip) and card.action_id not in self._jobs, tip)
            action = self._action(card.action_id)
            if card.actionable and action is not None and action.editable:
                card.set_edit_enabled(self._tools_enabled(card.action_id))   # never a dialog beside Undo
        self._sync_batch_bar()   # Add all waits while anything else runs

    def _locked_out(self, action_id: str) -> bool:
        """True (and logged, without titles) for an Approve / Deny on a locked card."""
        if self._connect_running:
            logger.info(_SIGN_IN_LOCKED_MESSAGE)
            return True
        if self._batch is not None:
            logger.info("Ignored an approval click: Add all is running")
            return True
        if self._jobs and action_id not in self._jobs:
            logger.info(_LOCKED_MESSAGE)
            return True
        return False

    def _on_locked_click(self, action_id: str) -> None:
        """A click on a dimmed Deny / Approve: ignored, but it counts for the 1 s guard."""
        if not self._decision_click_too_soon() and not self._locked_out(action_id):
            logger.info(_LOCKED_MESSAGE)

    # ---- Add all (mail extras, part 1): own-calendar adds, one confirm, one card at a time -----------------

    def _batch_candidates(self) -> list[ProposedAction]:
        """The cards Add all would add now (batch.eligible), as their cards show them."""
        if self.state == STATE_QUITTING or not self.config.calendar.enabled:
            return []
        alias = DEFAULT_ACCOUNT
        signed_in = self._account_signed_in(alias)
        confirmed = (not self._account_unconfirmed(alias) and not self._account_unknown(alias)
                     and not self._pending_account(alias))
        pending = self._pending_actions()
        reading = self.window.reading
        noted, tried = set(), set()
        for action in pending:
            card = reading.action_card(action.id)
            if card is None or card.note():
                noted.add(action.id)   # an amber note (or no card to show it): it waits for its own click
            if (self._store.get(action.id) or {}).get("status") in (STATUS_FAILED, STATUS_UNKNOWN):
                tried.add(action.id)
        decided = {action.id for action in self._actions if self._store.is_decided(action.id)}
        return batch.eligible(pending, decided=decided, jobs=set(self._jobs), signed_in=signed_in,
                              confirmed=confirmed, now=self._plan_now_wall(), noted=noted, tried=tried)

    def _batch_blocked(self) -> bool:
        """Something else runs (an approval, a hold, a sign-in, a dialog): the bar waits."""
        standing = getattr(self, "standing", None)
        checking = bool(getattr(standing, "_reply_checking", None)) if standing is not None else False
        return bool(self._jobs or self._send_hold is not None or self._connect_running
                    or self._dialog is not None or self._account_dialog is not None
                    or self._batch_dialog is not None or self.state == STATE_QUITTING
                    or checking)   # a standing Reply read again may start its Send hold when it passes

    def _sync_batch_bar(self) -> None:
        """Approvals' batch bar: "Add all N to calendar..." while N >= 2 cards could go together and nothing else
        runs; "Adding 2 of 5..." with Stop while a batch runs; hidden else."""
        stage = getattr(self.window.reading, "approvals_stage", None)
        if stage is None:
            return
        run = self._batch
        if run is not None:
            shown = min(run.index, len(run.ids)) or 1
            text = "Stopping..." if run.stop else f"Adding {shown} of {len(run.ids)}..."
            stage.set_batch(len(run.ids), approvals_view.BATCH_RUNNING, text)
            return
        blocked = self._batch_blocked()
        count = 0 if blocked else len(self._batch_candidates())
        stage.set_batch(count, approvals_view.BATCH_IDLE if count >= batch.MIN_BATCH else approvals_view.BATCH_HIDDEN)
        overdue = 0 if blocked else len(self._overdue_candidates())
        stage.set_overdue(overdue if overdue >= batch.MIN_DONE else 0)

    # ---- the overdue to-dos' Mark done (the walkthrough of 2026-11-28): one confirm, each card's own Done ----------

    def _overdue_candidates(self) -> list[ProposedAction]:
        """The to-do hand-offs due before today that "Mark N overdue to-dos done..." would mark done now."""
        if self.state == STATE_QUITTING:
            return []
        decided = {action.id for action in self._actions if self._store.is_decided(action.id)}
        return [action for action in batch.overdue_todos(self._pending_actions(), decided=decided,
                                                         jobs=set(self._jobs), today=self._now().date())
                if not self._locked_out(action.id)]

    def request_overdue_done(self) -> None:
        """The bar's "Mark N overdue to-dos done...": the confirm lists each one; nothing is marked before its
        "Mark N done". Only this click opens it (never voice, Ask, the canvas or the HUD)."""
        if self._decision_click_too_soon() or self._batch is not None or self._batch_blocked():
            return
        listed = self._overdue_candidates()
        if len(listed) < batch.MIN_DONE:
            self._sync_batch_bar()
            return
        rows = batch.done_rows(listed, self._now().date())
        others = max(0, len(self._pending_actions()) - len(listed))
        dialog = hud.BatchConfirmDialog(rows, others, parent=self.window, words=hud.DONE_ALL_WORDS)
        dialog.confirmed.connect(self._on_overdue_confirmed)
        dialog.finished.connect(self._on_batch_dialog_closed)
        self._batch_dialog = dialog
        logger.info("Overdue to-dos: listing %d card(s) (%d other(s) wait for their own click)", len(rows), others)
        self._sync_batch_bar()
        dialog.open()

    def _on_overdue_confirmed(self, shown: str) -> None:
        """"Mark N done": the list is made again now; it goes only when it is exactly the one the dialog showed, and
        each card goes through its own Done (_mark_done)."""
        self._batch_dialog = None
        listed = self._overdue_candidates()
        if (self._batch is not None or self._batch_blocked() or not listed
                or batch.digest(batch.done_rows(listed, self._now().date())) != shown):
            logger.info("Overdue to-dos: the list changed before the confirm; nothing marked")
            self._activity(hud.TAG_WAIT, BATCH_CHANGED_TEXT, "MARK DONE")
            self._sync_batch_bar()
            return
        self._decision_clicked_at = self._click_now()   # a second click right after never decides a card
        for action in listed:
            self._mark_done(action)
        logger.info("Overdue to-dos: marked %d done", len(listed))
        self._sync_batch_bar()

    def request_batch(self) -> None:
        """The bar's "Add all N to calendar...": the confirm dialog lists exactly what each card adds. Only this
        click opens it (never voice, Ask, the canvas or the HUD); nothing is added before its "Add N"."""
        if self._decision_click_too_soon() or self._batch is not None or self._batch_blocked():
            return
        listed = self._batch_candidates()
        if len(listed) < batch.MIN_BATCH:
            self._sync_batch_bar()
            return
        rows = batch.rows(listed, self._now().date())
        others = max(0, len(self._pending_actions()) - len(listed))
        dialog = hud.BatchConfirmDialog(rows, others, parent=self.window)
        dialog.confirmed.connect(self._on_batch_confirmed)
        dialog.finished.connect(self._on_batch_dialog_closed)
        self._batch_dialog = dialog
        logger.info("Add all: listing %d card(s) (%d other(s) wait for their own click)", len(rows), others)
        self._sync_batch_bar()
        dialog.open()

    def _on_batch_dialog_closed(self, _result: int = 0) -> None:
        dialog, self._batch_dialog = self._batch_dialog, None
        if dialog is not None:
            dialog.deleteLater()
        self._sync_batch_bar()

    def _on_batch_confirmed(self, shown: str) -> None:
        """"Add N": the list is made again now; it goes only when it is exactly the one the dialog showed."""
        self._batch_dialog = None
        if self._batch is not None or self._batch_blocked():
            logger.info("Add all: something else started before the confirm; nothing added")
            self._activity(hud.TAG_WAIT, BATCH_CHANGED_TEXT, "ADD ALL")
            self._sync_batch_bar()
            return
        listed = self._batch_candidates()
        confirmed = batch.rows(listed, self._now().date())
        if not listed or batch.digest(confirmed) != shown:
            logger.info("Add all: the list changed before the confirm; nothing added")
            self._activity(hud.TAG_WAIT, BATCH_CHANGED_TEXT, "ADD ALL")
            self._sync_batch_bar()
            return
        self._decision_clicked_at = self._click_now()   # a second click right after never decides a card
        self._batch = _Batch(ids=[action.id for action in listed], rows={row.action_id: row for row in confirmed})
        logger.info("Add all: adding %d card(s), one at a time", len(listed))
        self._sync_card_locks()
        self._batch_step()

    def stop_batch(self) -> None:
        """The bar's Stop: the batch ends after the card being added now (each added card keeps its Undo)."""
        run = self._batch
        if run is None or run.stop:
            return
        run.stop = True
        logger.info("Add all: Stop")
        if not run.current:
            self._batch_timer.stop()
            self._end_batch(batch.REASON_STOPPED)
            return
        self._sync_batch_bar()

    def _batch_step(self) -> None:
        """The next card of the batch, through the card's own path (_carry_out), after the same checks as its own
        click; anything else that started meanwhile, or a card that no longer goes, ends the batch."""
        run = self._batch
        if run is None:
            return
        run.current = ""
        if self.state == STATE_QUITTING:
            self._end_batch(batch.REASON_QUIT)
            return
        if run.stop:
            self._end_batch(batch.REASON_STOPPED)
            return
        if self._send_hold is not None:
            self._end_batch(batch.REASON_HOLD)
            return
        if self._connect_running or self._signing_in():
            self._end_batch(batch.REASON_SIGN_IN)
            return
        if run.index >= len(run.ids):
            self._end_batch(batch.REASON_DONE)
            return
        if self._jobs:
            self._end_batch(batch.REASON_CHANGED)
            return
        action_id = run.ids[run.index]
        if action_id not in {action.id for action in self._batch_candidates()}:
            self._end_batch(batch.REASON_CHANGED)
            return
        action = self._current(action_id)
        if action is None or batch.rows([action], self._now().date())[0] != run.rows.get(action_id):
            # Not exactly what the confirm listed (its place or notes changed too, which the id leaves out).
            self._end_batch(batch.REASON_CHANGED)
            return
        if self._start_calendar() is None or self._executor.readiness(action):
            self._end_batch(batch.REASON_NOT_READY)
            return
        run.index += 1
        run.current = action_id
        self._sync_batch_bar()
        self._carry_out(action)
        if action_id not in self._jobs:   # the worker was gone or Jarvis is closing: nothing started
            run.current = ""
            self._end_batch(batch.REASON_NOT_READY)

    def _batch_result(self, action_id: str, result: Any, error: Any, status: str) -> None:
        """A batch card's result: on to the next one after a short pause, or the end (failed, unknown, sign-in)."""
        run = self._batch
        if run is None or action_id != run.current:
            return
        run.current = ""
        ok = result is not None and error is None
        reason = batch.stop_reason(status) if ok else (
            batch.REASON_UNKNOWN if status == STATUS_UNKNOWN else batch.REASON_FAILED)
        problem = getattr(error, "problem", "") or ""
        if problem in _SIGN_IN_PROBLEMS or problem == PROBLEM_CONFIRM:
            reason = batch.REASON_SIGN_IN
        if ok and not reason:
            run.added += 1
        if reason:
            self._end_batch(reason)
            return
        if run.stop:
            self._end_batch(batch.REASON_STOPPED)
            return
        self._sync_batch_bar()
        self._batch_timer.start()

    def _end_batch(self, reason: str) -> None:
        """The batch is over: one activity row ("Added 3 of 5; stopped: failed"), the cards unlock."""
        run, self._batch = self._batch, None
        self._batch_timer.stop()
        if run is None:
            return
        total = len(run.ids)
        batch.log_end(run.added, total, reason)
        if self.state != STATE_QUITTING:
            self._activity(hud.TAG_STOP if reason else hud.TAG_DONE, batch.summary(run.added, total, reason),
                           f"ADD ALL {DOT} GOOGLE CALENDAR")
            self._sync_card_locks()
            self._refresh_actions_ui()

    # ---- the day plan's cards (the productivity bundle) -----------------------------------------

    def _plan_zone(self) -> str:
        """The personal calendar's time zone as Jarvis already has it (never a Google call on this
        thread), else "" (this PC's)."""
        calendar = self._calendars.get(DEFAULT_ACCOUNT)
        cached = getattr(calendar, "cached_timezone", None) if calendar is not None else None
        try:
            zone = cached() if callable(cached) else None
        except Exception:  # noqa: BLE001 - this PC's zone instead
            zone = None
        return zone if isinstance(zone, str) else ""

    def _plan_now_wall(self) -> datetime:
        """Now as a wall time in the personal calendar's zone (the frame of a plan block's times)."""
        now = self._now()
        zone = self._plan_zone()
        if zone:
            return wall_in_zone(now, zone)
        return now.replace(tzinfo=None)   # the app's clock is this PC's: its own wall time

    def _plan_block_passed(self, action: ProposedAction) -> bool:
        """A plan block whose start is now or earlier (it would be added in the past)."""
        return action.start is not None and action.start.replace(tzinfo=None) <= self._plan_now_wall()

    def _plan_key_too_soon(self, action_id: str) -> bool:
        """A key press (Space / Enter) on the plan card Jarvis moved the focus to less than a second
        ago: ignored, so a key meant for something else never approves it (R1 / R25)."""
        guarded, until = self._plan_focus_guard
        if guarded != action_id or time.monotonic() >= until:
            return False
        card = self.window.reading.action_card(action_id)
        if card is None or not card.approve_button.by_key():
            return False
        logger.info("Approve %s: ignored a key press right after the focus moved", action_id)
        return True

    def _plan_focus_next(self, finished_id: str) -> None:
        """After a plan block's result: the keyboard focus moves to the next undecided plan card's Add
        block, but only from the finished card itself or the NEEDS YOUR OK list (or nowhere), in the
        active window with no dialog open; never out of a text field, a dialog or the command bar
        (R1). A key press on it within a second is then ignored."""
        reading = self.window.reading
        if not self.window.isActiveWindow() or QApplication.activeModalWidget() is not None:
            return
        if self._dialog is not None or self._account_dialog is not None or getattr(self, "_nudge_dialog", None):
            return
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QTextEdit, QPlainTextEdit)):
            return
        if focus is not None and not reading.approvals.isAncestorOf(focus):
            return
        # The owner was using the keyboard (the focus, or the finished card's own button, showed its
        # ring): the moved focus shows its ring too, so he sees which card the next key decides. A
        # mouse never gives these buttons the focus, so a mouse user's never had one.
        finished = reading.action_card(finished_id)
        keyed = bool(getattr(focus, "_focus_visible", False)) or bool(
            finished is not None and getattr(finished.approve_button, "_focus_visible", False))
        ids = [action.id for action in self._actions]
        start = ids.index(finished_id) + 1 if finished_id in ids else 0
        for action in self._actions[start:] + self._actions[:start]:
            if (action.mode != MODE_PLAN or action.id == finished_id or not action.actionable
                    or action.id in self._jobs or self._store.is_decided(action.id)):
                continue
            card = reading.action_card(action.id)
            if card is None or not card.approve_button.isVisible() or not card.approve_button.isEnabled():
                continue
            reading.approvals.ensureWidgetVisible(card)
            card.approve_button.setFocus(Qt.FocusReason.OtherFocusReason)
            if keyed:
                card.approve_button.show_focus_ring()
            self._plan_focus_guard = (action.id, time.monotonic() + _PLAN_FOCUS_GUARD_S)
            return

    def _note_served_todo(self, block: ProposedAction) -> None:
        """A created plan block's Todo card gets "Planned 10:30-12:00 today (day plan)" (a note, not a
        decision: its own Add block still works) and the next plan leaves that to-do out (R28)."""
        todo_id = block.serves
        if not todo_id or block.start is None or block.end is None:
            return
        day = block.start.date()
        today = self._plan_now_wall().date()
        words = ("today" if day == today else "tomorrow" if day == today + timedelta(days=1)
                 else f"on {_WEEKDAYS[day.weekday()]} {_MONTHS[day.month - 1]} {day.day}")
        hours = hours_text(block.start.replace(tzinfo=None), block.end.replace(tzinfo=None),
                           self.config.display.hour24)
        self._planned_todos[todo_id] = day
        self._planned_notes[todo_id] = PLANNED_NOTE.format(hours=hours, day=words)
        logger.info("Plan: a served to-do was noted")
        self._show_card_state(todo_id)

    def approve_action(self, action_id: str) -> None:
        """The card's right-hand button.

        Approve (a Calendar event) and Add block (a Todo's block) go to the action
        worker at once (it signs in when needed and adds the event; the card then
        offers Undo). Accept / Decline / Maybe and Move (and Retry) go at once,
        and Cancel event starts its hidden hold, once the card shows Google's own
        view of its event and that view allows it; before that the click signs the
        account in or checks the event, and the card says to click again. Send (a
        Reply or Email) signs its account in first, opens Edit to read a long
        message, and otherwise shows Sent with Undo while its hidden hold runs. Done
        (cards Jarvis does not carry out, or whose event Jarvis may not change,
        or a message it can't send) records that you handled it.

        A day plan's Add block is refused when the block's start has passed (nothing added), and a
        key press on a plan card within a second of Jarvis moving the focus there never approves
        it (R1 / R25).
        """
        if self._plan_key_too_soon(action_id):
            return
        if self._decision_click_too_soon() or self._locked_out(action_id):
            return
        action = self._current(action_id)
        if (action is None or not action.decidable or self.state == STATE_QUITTING
                or action_id in self._jobs or self._store.is_decided(action_id)
                or self._account_dialog is not None):
            return
        if not action.actionable:
            self._mark_done(action)
            return
        if action.mode == MODE_PLAN and self._plan_block_passed(action):
            logger.info("Approve %s: a plan block whose time has passed; nothing added", action_id)
            self._hint(action_id, PLAN_BLOCK_PASSED_NOTE)
            return
        if action.changes_event:
            status = (self._store.get(action_id) or {}).get("status", "")
            if self._approve_text(action, status) == DONE_TEXT:   # what the button says
                self._mark_done(action)
                return
            self._approve_event(action)
            return
        if action.sends_mail:
            self._approve_mail(action)
            return
        if action.kind == TODO and action.block_event() is None:
            return
        if action.kind == UNSUBSCRIBE:
            self._approve_unsubscribe(action)
            return
        card = self.window.reading.action_card(action_id)
        worker = self._start_calendar()
        if worker is None or self._executor.readiness(action):
            logger.info("Approve %s: Google Calendar is not set up", action_id)
            if card is not None:
                card.set_note(CALENDAR_SETUP_NOTE)
            self._activity(hud.TAG_WAIT, "Google Calendar is not set up", "README step 8")
            return
        alias = account_of(action)
        unknown = self._account_unknown(alias)
        if unknown or (not self._account_signed_in(alias) and self._account_unconfirmed(alias)):
            # Its sign-in binds a Google account to confirm first: sign in and ask before anything is
            # added, so nothing goes for an event that can't be added.
            logger.info("Approve %s: signing in to the %s account first (its Google account is confirmed before "
                        "anything is added)", action_id, logged_alias(alias))
            button = self._confirm_button(action_id)
            self._hint(action_id, ACCOUNT_UNKNOWN_NOTE.format(alias=alias) if unknown
                       else ADD_SIGN_IN_FIRST_NOTE.format(button=button))
            self._start_sign_in(alias, card_id=action_id)
            return
        if self._ask_account(alias, card_id=action_id):
            logger.info("Approve %s: asking first whether the %s account is the right Google account", action_id,
                        logged_alias(alias))
            return
        self._carry_out(action)   # a Todo's block keeps the Todo's id, so the result lands on its card

    def _approve_mail(self, action: ProposedAction) -> None:
        """Send / Retry on a Reply or Email: refuse while a NEW RECIPIENT is not ticked on the card (Send
        is disabled then; nothing is sent, no dialog opens), sign in first (nothing is sent) while its
        account can't send, ask whether a new binding is the right Google account, refuse while a
        recipient is the sending account itself (the note says so; Edit fixes it), open Edit while a
        long message was not read there, else show Sent with Undo and hold it. Done (Jarvis can't send
        it here) records
        that you handled it."""
        action_id = action.id
        mail = self._mail_status(action)
        if mail.hand_off:
            self._mark_done(action)
            return
        if mail.needs_edit:
            # A NEW RECIPIENT is not ticked on the card: its Send is disabled, so only a key or a program
            # gets here. Nothing is sent and nothing opens; the card's helper line says what to tick.
            review = mail.review
            logger.info("Send %s: not sent - %d new recipient(s) not ticked on the card", action_id,
                        len(review.unconfirmed) if review is not None else 0)
            card = self.window.reading.action_card(action_id)
            if card is not None:
                card.ticks.nudge()
            return
        if self._start_calendar() is None:   # no sending account is set up at all
            self._hint(action_id, mail.note or MAIL_OFF_NOTE.format(tools=hand_off_tools(action)))
            return
        if mail.sign_in:
            logger.info("Send %s: signing in to the %s account first", action_id, logged_alias(action.account))
            self._hint(action_id, MAIL_SIGN_IN_NOTE)
            self._start_sign_in(action.account, card_id=action_id, action=action)
            return
        if mail.confirm:
            logger.info("Send %s: asking first whether the %s account is the right Google account", action_id,
                        logged_alias(action.account))
            if not self._ask_account(action.account, card_id=action_id, action=action):
                self._hint(action_id, mail.note)
            return
        if mail.refused:
            review = mail.review
            own = bool(review is not None and review.own)
            logger.info("Send %s: not sent - %s", action_id,
                        "a recipient is the sending account itself" if own else "nobody is in To")
            self._hint(action_id, "")   # the note says why (it names the address): edit the recipients
            self._activity(hud.TAG_STOP, f"Not sent: {_kind_title(action)}",
                           f"{kind_label(action).upper()} {DOT} "
                           + ("a recipient is the sending account itself" if own else "nobody in To"))
            return
        if self._unread(action):
            logger.info("Send %s: opening Edit to read the whole message first", action_id)
            self._hint(action_id, REVIEW_NOTE)
            self._open_mail_dialog(action, REVIEW_BANNER)
            return
        if not mail.ready:
            self._hint(action_id, mail.note or NOT_READY_NOTE)
            return
        if getattr(self, "standing", None) is not None and self.standing.reply_wait(action):
            return   # a standing Reply's thread is read again first; Send goes on by itself when it passes
        self._start_send_hold(action, sender=mail.sender)

    def _approve_unsubscribe(self, action: ProposedAction) -> None:
        """Unsubscribe (mail extras): the card's link is checked again (a public https host, the one-click link Jarvis
        read from the message itself); then UNSUBSCRIBED with Undo at once while the one POST waits the hidden hold
        (the same hold as a Send: Undo during it sends nothing, its end makes exactly one call, quitting sends it)."""
        url = action.field("url")
        reason = "" if web_link_allowed(url) else UNSUBSCRIBE_LINK_NOTE
        reason = reason or self._executor.readiness(action)
        if not reason and self._start_calendar() is None:
            reason = CALENDAR_SETUP_NOTE
        if reason:
            logger.info("Unsubscribe %s: not started (the link or the setup)", action.id)
            self._hint(action.id, reason)
            return
        self._start_send_hold(action)

    def _unread(self, action: ProposedAction) -> bool:
        """A Reply / Email whose card does not show all of its subject or message (cut at the card's
        width, or more lines than the card has) and whose Edit dialog has not shown exactly this
        subject and message whole yet: Send opens the dialog to read it first."""
        card = self.window.reading.action_card(action.id)
        cut = body_needs_review(action) or card is None or card.mail_cut() or action.id in self._rewritten
        return cut and self._reviewed.get(action.id) != _review_digest(action.title, action.body)

    def _note_unread(self, action: ProposedAction) -> bool:
        """An RSVP whose note goes to the organizer but does not fit on its card, and whose Edit dialog has not shown
        exactly this note to its end yet: the click opens the dialog to read it first. A note that fits was on screen
        beside the button."""
        if action.kind != RSVP or not action.body:
            return False
        card = self.window.reading.action_card(action.id)
        cut = card is None or card.body_cut()
        return cut and self._reviewed.get(action.id) != _review_digest("", action.body)

    def _approve_event(self, action: ProposedAction) -> None:
        """Accept / Move / Cancel event / Retry: sign in or check first when needed, else carry it out (an
        RSVP or Move at once; a Cancel after its hidden hold)."""
        action_id = action.id
        card = self.window.reading.action_card(action_id)
        button = card.approve_text() if card is not None else "Approve"
        reason = self._executor.readiness(action)
        if not reason and self._start_calendar() is None:
            reason = CALENDAR_SETUP_NOTE
        if reason:
            logger.info("Approve %s: Jarvis can't carry it out here (%s, %s)", action_id, action.kind,
                        logged_alias(action.account))
            self._hint(action_id, NOT_READY_NOTE if reason == self._check_view(action)[0] else reason)
            self._activity(hud.TAG_WAIT, f"Can't {_VERBS.get(action.kind, 'do')} this yet: {_kind_title(action)}",
                           _short(reason))
            return
        unknown = self._account_unknown(action.account)
        if unknown or not self._account_signed_in(action.account):
            logger.info("Approve %s: signing in to the %s account first%s", action_id, logged_alias(action.account),
                        " (Jarvis has no binding for its saved sign-in)" if unknown else "")
            self._hint(action_id, ACCOUNT_UNKNOWN_NOTE.format(alias=action.account) if unknown else SIGN_IN_FIRST_NOTE)
            self._start_sign_in(action.account, card_id=action_id)
            return
        if self._ask_account(action.account, card_id=action_id):
            logger.info("Approve %s: asking first whether the %s account is the right Google account", action_id,
                        logged_alias(action.account))
            return
        check = self._checks.get(action_id)
        if check is None or not check.allowed:
            logger.info("Approve %s: checking the event with Google first", action_id)
            self._hint(action_id, CHECK_FIRST_NOTE.format(button=button))
            self._request_peeks([action], force=True)
            return
        if check.mismatch and self._mismatch_seen.get(action_id) != check:
            # Google's title or time is not the line's: say so once; the next click goes ahead.
            logger.info("Approve %s: Google's event differs from the line (%s); asking again", action_id,
                        check.mismatch)
            self._mismatch_seen[action_id] = check
            self._hint(action_id, MISMATCH_NOTE.format(what=_MISMATCH_WHAT.get(check.mismatch, "other details"),
                                                       button=button))
            return
        if self._note_unread(action):
            logger.info("Approve %s: opening Edit to read the whole note first", action_id)
            self._hint(action_id, RSVP_REVIEW_NOTE.format(button=button))
            self._open_event_dialog(action, RSVP_REVIEW_BANNER.format(button=button))
            return
        if action.held:
            self._start_send_hold(action)
        else:
            self._carry_out(action)

    # ---- carrying out: at once (calendar changes) or after a hidden hold (Send, Cancel event) ----------

    def _carry_out(self, action: ProposedAction) -> None:
        """A Calendar event, Todo block, RSVP or Move: to the action worker at once (nothing to wait out). Its card
        shows WORKING, then the result with Undo beside it (the result brings the UndoRecord)."""
        worker = self._calendar_worker
        if worker is None or self.state == STATE_QUITTING:
            return
        self._hints.pop(action.id, None)
        self._result_notes.pop(action.id, None)
        task = self._live_action_task(action)
        self._live_auto_open(_live.TASK_ACTION, task.id)
        self._jobs[action.id] = _STAGE_WORKING
        self._running[action.id] = (action, True)
        logger.info("Approved action %s (%s, %s): carrying it out now", action.id, action.kind,
                    logged_alias(account_of(action)))
        self._show_card_state(action.id)
        self._sync_card_locks()
        if action.kind == CALENDAR:
            self._activity(hud.TAG_RUN, f"Adding {_activity_title(action)}", "Google Calendar")
        elif action.kind == TODO:
            self._activity(hud.TAG_RUN, f"Adding a block for {_activity_title(action)}", "Google Calendar")
        else:
            self._activity(hud.TAG_RUN, f"Sending: {_action_phrase(action)}", self._activity_sub(action))
        # An earlier card's "Done, sir" that has not started yet is dropped (its entry is shown):
        # said after this approval it would sound like this card's result, which only comes later.
        self._voice_call("cancel_key", _RESULT_KEY)
        worker.execute(action, live=task if task is not _live.NO_TASK else None)

    def _start_send_hold(self, action: ProposedAction, *, sender: str = "") -> None:
        """A Reply, Email or Cancel event: its card shows Sent / Cancelled with Undo at once, while the call
        waits the hidden hold ([actions] undo_seconds; no number anywhere). "held" is saved, so a Jarvis
        that closes before it could go shows the card as not sent next time. ``sender``: a Reply / Email's
        From address as its card shows it; it goes out only from that address."""
        seconds = int(self.config.actions.undo_seconds)
        now = time.monotonic()
        self._hints.pop(action.id, None)
        self._result_notes.pop(action.id, None)
        self._send_hold = _SendHold(action, deadline=now + seconds, started=now, sender=sender)
        self._send_hold.task = self._live_action_task(action, hold_end=now + seconds)
        self._live_auto_open(_live.TASK_ACTION, self._send_hold.task.id)
        self._jobs[action.id] = _STAGE_HOLD
        self._running[action.id] = (action, True)   # the card shows exactly this, whatever the page says now
        self._store.set(action.id, STATUS_HELD, kind=action.kind, account=action.account)
        self.window.reading.set_hold(sent_text(action) or "Sent")
        logger.info("Approved action %s (%s, %s): shown as done, held before the call", action.id, action.kind,
                    logged_alias(account_of(action)))
        self._show_card_state(action.id)
        self._sync_card_locks()
        self._activity(hud.TAG_RUN, f"Sending: {_action_phrase(action)}", self._activity_sub(action))
        self._send_hold_timer.start()
        # An earlier card's "Done, sir" that has not started yet is dropped (its entry is shown):
        # said after this approval it would sound like this card's result, which only comes later.
        self._voice_call("cancel_key", _RESULT_KEY)
        self._pump_voice()   # nothing Jarvis says starts during the hold
        self._refresh_actions_ui()

    @_live.quiet(_live.NO_TASK)
    def _live_action_task(self, action: ProposedAction, *, hold_end: float | None = None) -> Any:
        """An approved card's LIVE view task: "You approved", what it sends or changes exactly
        (Executor.preview: no network) and, for a Send / Cancel, its hidden hold ("SENDING": the truth,
        never a number)."""
        if not self.live.enabled:
            return _live.NO_TASK
        saved = self._store.get(action.id) or {}
        retry = saved.get("status") in (STATUS_FAILED, STATUS_UNKNOWN)
        task = self.live.task(_live.TASK_ACTION, _live_action_title(action) + (" (retry)" if retry else ""))
        today = self._now().date()
        view = card_view(action, today)
        kind = {RSVP: "RSVP"}.get(action.kind, action.kind.upper())
        if action.mode in _MODE_TITLES:
            card_words = f"{_MODE_TITLES[action.mode].upper()} {kind_label(action).upper()}"
        elif action.mode in _STANDING_TITLES:
            card_words = f"{_STANDING_TITLES[action.mode].upper()} {kind}"
        else:
            card_words = f"{action.source.upper()} {kind}"
        fields: list[Any] = [("Card", card_words), ("Account", account_of(action)),
                             ("Card says", " - ".join(part for part in (view.title, _card_detail(action, view, today))
                                                      if part))]
        check = self._checks.get(action.id)
        if action.changes_event and check is not None:
            fields.append(("Google's event now", check.text))
        if retry:
            fields.append(("Retry", f"the last try ended {str(saved.get('status')).upper()}"))
        task.step(_live.ACTION_APPROVED, "You approved", status=_live.STATUS_OK, fields=fields)
        preview = self._executor.preview(action)
        if preview is not None:
            payload = task.step(_live.ACTION_PAYLOAD, preview.title, status_text="SENDING")
            payload.show(preview)   # a Reply / Email's picture comes with it
            if action.kind in (CALENDAR, TODO, MOVE, CANCEL, RSVP):
                payload.picture(self._live_day_picture(action))
        if hold_end is not None:
            task.step(_live.ACTION_HOLD, "Undo hold (the card already shows it as done)", status_text="SENDING",
                      deadline=hold_end, fields=[("Undo", "on the card until it goes")])
        return task

    def _activity_sub(self, action: ProposedAction) -> str:
        """"MOVE \u00b7 WORK"; a Reply / Email adds its recipient count ("REPLY \u00b7 WORK \u00b7 2 recipients")."""
        label = kind_label(action).upper()
        if not action.sends_mail:
            return label
        review = self._mail_status(action).review
        count = len(review.recipients) if review is not None else len(action.mail_recipients())
        return f"{label} {DOT} {_recipient_count(count)}"

    def _on_send_hold_tick(self) -> None:
        hold = self._send_hold
        if hold is None:
            self._send_hold_timer.stop()
            return
        if hold.deadline - time.monotonic() <= 0:
            self._finish_send_hold()

    def _finish_send_hold(self) -> None:
        """The hold ended (or its card went away): queue the one call (the worker saves "running" right
        before it). The card keeps saying Sent; its Undo goes."""
        hold, self._send_hold = self._send_hold, None
        self._send_hold_timer.stop()
        self.window.reading.set_hold()
        self._pump_voice()   # what waited for the hold may be said now (never "Done": the result says that)
        if hold is None:
            return
        self._after_send_hold()
        action = hold.action
        worker = self._calendar_worker
        if self.state == STATE_QUITTING or worker is None:
            return   # shutdown sends a hold itself
        if action.sends_mail:
            problem = _mail_from_problem(self._executor, action, hold.sender)
            if problem:   # the account (or its address) changed under the hold: nothing is sent
                _live_hold_end(hold, _live.STATUS_BLOCKED, "",
                               "the sending account changed before it went - nothing was sent")
                self._jobs.pop(action.id, None)
                self._running.pop(action.id, None)
                self._store.set(action.id, STATUS_FAILED, message=problem, kind=action.kind, account=action.account)
                logger.info("Action %s (%s, %s) not sent: the sending account changed during the hold",
                            action.id, action.kind, logged_alias(action.account))
                self._activity(hud.TAG_STOP, f"Not sent: {_kind_title(action)}", _short(problem))
                self._show_card_state(action.id)
                self._sync_card_locks()
                self._refresh_actions_ui()
                # The card said Sent: it flips to the error tile path (nothing was sent).
                self.window.reading.set_mail_refused(action.id, "reply" if action.kind == REPLY else "email")
                self._tell_not_sent(action)
                return
        self._jobs[action.id] = _STAGE_WORKING
        self._running[action.id] = (action, True)
        self._show_card_state(action.id)
        self.window.reading.file_card(action.id)   # on Home's brief it flies to Approvals (visual only)
        _live_hold_ended(hold)
        task = hold.task
        # The owner already saw Sent: Jarvis closing before the worker reaches it still sends it (hold_end).
        done = threading.Event()
        self._hold_ends = [event for event in self._hold_ends if not event.is_set()] + [done]
        worker.execute(action, expected_from=hold.sender, live=task if task is not _live.NO_TASK else None,
                       hold_end=True, done=done)

    def _undo_send_hold(self) -> None:
        """The header's Undo: the held card is on another screen than Approvals."""
        if self._send_hold is not None:
            self.undo_action(self._send_hold.action.id)

    def undo_action(self, action_id: str) -> None:
        """A card's Undo (on Approvals, Home's plan block or brief reply card, or the header's): only ever the
        owner's click on it, never voice, never by itself.

        During a Send's / Cancel's hidden hold: nothing is sent, "held" is forgotten and the card waits again
        ("Not sent - undone."). After a calendar change (10 minutes, until the card is cleared): the worker
        reverses exactly that change (run_undo; "running" first) unless the event is gone or changed since.
        A click in the first double-click interval after the Undo appeared is ignored, so a double click on
        Accept never undoes it at once; while another card's approval runs, an Undo waits for it (ignored).
        """
        if self.state == STATE_QUITTING:
            return
        hold = self._send_hold
        if hold is not None and hold.action.id == action_id:
            if (time.monotonic() - hold.started) * 1000 < QApplication.doubleClickInterval():
                logger.info("Ignored an Undo click right after the approval")
                return
            action = hold.action
            # An Undo counts as a decision click: a second Space / Enter right after it never re-sends.
            self._decision_clicked_at = self._click_now()
            self._cancel_send_hold("undone")
            self._activity(hud.TAG_STOP, f"Undone: {_action_phrase(action)}",
                           f"{kind_label(action).upper()} {DOT} nothing was sent")
            self._refresh_actions_ui()
            return
        offer = self._undos.get(action_id)
        if offer is None:
            return
        now = time.monotonic()
        if now >= offer.until:
            self._expire_undos()
            return
        if (now - offer.shown) * 1000 < QApplication.doubleClickInterval():
            logger.info("Ignored an Undo click right after the approval")
            return
        if self._jobs or self._connect_running or self._send_hold is not None or self._batch is not None:
            logger.info(_LOCKED_MESSAGE)
            return
        worker = self._calendar_worker
        if worker is None:
            return
        action = offer.action
        self._decision_clicked_at = self._click_now()   # a second Space right after never re-applies it
        self._jobs[action_id] = _STAGE_UNDOING
        logger.info("Undo of action %s (%s, %s) asked for", action_id, action.kind,
                    logged_alias(account_of(action)))
        self._show_card_state(action_id)
        self._sync_card_locks()
        self._activity(hud.TAG_RUN, f"Undoing: {_action_phrase(action)}", kind_label(action).upper())
        worker.undo(action, offer.record)

    def _on_undo_result(self, action_id: str, outcome: Any) -> None:
        """A card's Undo came back: UNDONE (the card waits again and says so), UNDO_REFUSED (gone or changed
        since: left as it is, the card says so in one sentence) or a failure (the card keeps its result and
        its Undo reads Retry)."""
        if self.state == STATE_QUITTING:
            return
        self._jobs.pop(action_id, None)
        if getattr(self, "instant", None) is not None:
            self.instant.forget_calendar()               # round 2: an Undo may have changed a calendar
        offer = self._undos.get(action_id)
        action = offer.action if offer is not None else self._shown(action_id)
        status = getattr(outcome, "status", "")
        if action is None:
            self._undos.pop(action_id, None)
        elif status == UNDONE:
            self._undos.pop(action_id, None)
            self._carried.pop(action_id, None)
            self._hints[action_id] = UNDONE_NOTES.get(action.kind, "Undone.")
            self._activity(hud.TAG_STOP, f"Undone: {_action_phrase(action)}",
                           f"{kind_label(action).upper()} {DOT} {UNDO_GONE_SUB.get(action.kind, 'undone')}")
            if action.mode == MODE_PLAN and action.serves:
                self._planned_todos.pop(action.serves, None)
                self._planned_notes.pop(action.serves, None)
                self._show_card_state(action.serves)
            if account_of(action) == DEFAULT_ACCOUNT:
                self._request_agenda()   # the agenda may show the change
        elif status == UNDO_REFUSED:
            self._undos.pop(action_id, None)
            self._result_notes[action_id] = UNDO_CHANGED_TEXT
            self._activity(hud.TAG_WAIT, f"Not undone: {_action_phrase(action)}", "changed since - left as it is")
        elif offer is not None:
            error = getattr(outcome, "error", None)
            if status == STATUS_UNKNOWN:
                offer.note = UNDO_UNKNOWN_NOTE
                offer.record = dataclasses.replace(offer.record, uncertain=True)
            else:
                reason = _short(_CHECK_BEFORE_RETRY_RE.sub("", str(error or "")) or "unknown error")
                offer.note = UNDO_FAILED_NOTE.format(reason=reason.rstrip("."))
            self._activity(hud.TAG_STOP, f"Couldn't undo: {_action_phrase(action)}", _short(str(error or "")))
        self._sync_undo_timer()
        self._show_card_state(action_id)
        self._sync_card_locks()
        self._refresh_actions_ui()

    def _offer_undo(self, action: ProposedAction, record: Any) -> None:
        """Jarvis's calendar change can be reversed: its card's Undo, for UNDO_WINDOW_S or until it is cleared."""
        now = time.monotonic()
        self._undos[action.id] = _UndoOffer(action, record, until=now + UNDO_WINDOW_S, shown=now, at=self._now())
        self._result_notes.pop(action.id, None)
        self._sync_undo_timer()

    def _on_undo_tick(self) -> None:
        self._expire_undos()

    def _expire_undos(self) -> None:
        """Offers older than UNDO_WINDOW_S go (their cards keep the result, without Undo)."""
        now = time.monotonic()
        for action_id in [key for key, offer in self._undos.items()
                          if now >= offer.until and self._jobs.get(key) != _STAGE_UNDOING]:
            del self._undos[action_id]
            logger.info("Undo of action %s is no longer offered (10 minutes passed)", action_id)
            self._show_card_state(action_id)
        self._sync_undo_timer()

    def _sync_undo_timer(self) -> None:
        if self._undos and self.state != STATE_QUITTING:
            if not self._undo_timer.isActive():
                self._undo_timer.start()
        else:
            self._undo_timer.stop()

    def _cancel_send_hold(self, reason: str) -> None:
        """The hold ends without a call (the owner's Undo): nothing is sent, "held" is forgotten and the card
        waits again ("Not sent - undone.")."""
        hold, self._send_hold = self._send_hold, None
        self._send_hold_timer.stop()
        self.window.reading.set_hold()
        self._pump_voice()
        if hold is None:
            return
        self._after_send_hold()
        action = hold.action
        action_id = action.id
        self._jobs.pop(action_id, None)
        self._running.pop(action_id, None)
        self._store.forget(action_id, (STATUS_HELD,))
        logger.info("Action %s undone (%s); nothing was sent", action_id, reason)
        self._hints[action_id] = HOLD_UNDONE_CANCEL_NOTE if action.kind == CANCEL else HOLD_UNDONE_NOTE
        _live_hold_end(hold, _live.STATUS_CANCELLED, "UNDONE", "nothing was sent",
                       task_summary="Undone - nothing was sent")
        self._show_card_state(action_id)
        self._sync_card_locks()

    def _send_in_flight(self) -> bool:
        """A call (or an Undo) is queued or on its way to Google ("running" is or is about to be saved);
        not while its account's browser sign-in waits (nothing was sent then)."""
        return (any(writes and self._jobs.get(action_id) == _STAGE_WORKING
                    for action_id, (_action, writes) in self._running.items())
                or _STAGE_UNDOING in self._jobs.values())

    # ---- other decisions and the tools row -----------------------------------------------------

    def _mark_done(self, action: ProposedAction) -> None:
        """Done on a card Jarvis does not carry out: you handled it yourself."""
        logger.info("Marked action %s done", action.id)
        self._hints.pop(action.id, None)
        self._store.set(action.id, STATUS_DONE, kind=action.kind, account=action.account)
        self._show_card_state(action.id)
        self._activity(hud.TAG_DONE, f"Done: {_activity_title(action)}", kind_label(action).upper())
        self._refresh_actions_ui()

    def on_todo_tick(self, key: str, done: bool) -> bool:
        """The box of a row of the board's to-do frame (desk_ui, after the page's "todo" request and its own check that
        the frame has the row). A Todo card whose block was added: Done as the Approvals Done makes it, or - an un-tick -
        back to the status it had before (actions.ActionStore.tick_done / reopen_done); a card that waits on the owner's
        OK, is dismissed, runs or is held, or whose Undo is on offer, is never ticked here. A deadline (a key of
        agenda.deadline_key that the deadlines now shown still have): kept in the done list (todo_done), so it stays done
        through every rescan of the page and the calendar. True when the press was taken; False when it was not (the
        caller tells the page, which puts the row back as the app last showed it)."""
        if self.state == STATE_QUITTING or not isinstance(key, str):
            return False
        if key.startswith(DEADLINE_KEY_PREFIX):
            now = self._now()
            if key not in {deadline_key(item.title, item.due, now) for item in self._merged_deadlines}:
                return False
            logger.info("A deadline was %s on the board", "ticked" if done else "un-ticked")
            self._todo_done.set(key, bool(done))
            return True
        action = self._current(key)
        if action is None or action.kind != TODO or key in self._jobs or key in self._undos:
            return False
        if done:
            changed = self._store.tick_done(key, kind=action.kind, account=action.account)
        else:
            changed = self._store.reopen_done(key)
        if not changed:
            return False
        logger.info("Action %s %s on the board", key, "ticked" if done else "un-ticked")
        self._hints.pop(key, None)
        self._show_card_state(key)
        if done:
            self._activity(hud.TAG_DONE, f"Done: {_activity_title(action)}", kind_label(action).upper())
        self._refresh_actions_ui()
        return True

    def deny_action(self, action_id: str) -> None:
        if self._decision_click_too_soon() or self._locked_out(action_id):
            return
        action = self._current(action_id)
        if (action is None or not action.decidable or action_id in self._jobs
                or self._store.is_decided(action_id)):
            return
        logger.info("Denied action %s", action_id)
        self._hints.pop(action_id, None)
        self._store.set(action_id, STATUS_DENIED, kind=action.kind, account=action.account)
        self._show_card_state(action_id)
        if action.kind == CALENDAR:
            self._activity(hud.TAG_STOP, f"Denied {_activity_title(action)}", "nothing was created")
        elif action.kind == TODO:
            self._activity(hud.TAG_STOP, f"Dismissed {_activity_title(action)}", "nothing was created")
        elif action.changes_event:   # Skip: its card reads SKIPPED
            self._activity(hud.TAG_STOP, f"Skipped {_kind_title(action)}", "nothing was sent")
        else:
            self._activity(hud.TAG_STOP, f"Dismissed {_kind_title(action)}", "nothing was sent")
        self._refresh_actions_ui()

    def open_action_source(self, action_id: str) -> None:
        """A card's Open (tools row): its own link, checked again, in the browser; never by itself.
        A web research card's link (``action.web``: a source's Open page, a Todo with a source's
        link) follows the web rule instead of the Open allowlist: any public https site
        (actions.web_link_allowed), never a local or private address, checked again here."""
        action = self._action(action_id)
        if action is None or self.state == STATE_QUITTING:
            return
        if action.source == SOURCE_CAPTURE:
            # Build plan item 3: a capture card's Source - the kept copy in Jarvis's own viewer, never a link or app.
            if getattr(self, "capture", None) is not None:
                self.capture.show_source(action_id)
            return
        link = action.link or (self._google_link(action_id) if action.changes_event else "")
        if not link:
            return
        now = self._click_now()
        previous, self._source_opened_at[action_id] = self._source_opened_at.get(action_id, -math.inf), now
        if now - previous < _SOURCE_OPEN_GUARD_S:
            logger.info("Ignored a second Open of action %s within 1 s", action_id)
            return
        url = QUrl(link, QUrl.ParsingMode.StrictMode)
        host = url.host(QUrl.ComponentFormattingOption.FullyEncoded).rstrip(".").casefold()
        allowed = web_link_allowed(link) if action.web else link_allowed(link, self.config.actions.link_hosts)
        if not allowed or not url.isValid() or url.scheme() != "https" or host != link_host(link):
            logger.info("Not opening the link of action %s: not an allowed https link", action_id)
            return
        logger.info("Open the link of action %s (%s)", action_id, action.kind)
        QDesktopServices.openUrl(url)

    def copy_action_text(self, action_id: str) -> None:
        """A card's Copy (tools row): the drafted text as the card shows it on the clipboard;
        decides nothing."""
        action = self._current(action_id)
        if action is None or not action.body or self.state == STATE_QUITTING:
            return
        if not (self._copy_label(action) if action.changes_event else copy_text(action)):
            return
        QGuiApplication.clipboard().setText(action.body)
        card = self.window.reading.action_card(action_id)
        if card is not None:
            card.show_copied()
        self._activity(hud.TAG_DONE, copied_text(action), kind_label(action).upper())
        logger.info("Copied the text of action %s (%s, %d characters)", action_id, action.kind,
                    len(action.body))

    def open_action_link(self, link: str) -> None:
        """A result's Open (the event, or the sent message's thread): only an allowlisted https link."""
        if not link.startswith("https://") or not link_allowed(link, self.config.actions.link_hosts):
            logger.info("Not opening a result link that is not an allowed https link")
            return
        logger.info("Open the result of an action")
        QDesktopServices.openUrl(QUrl(link))

    # ---- the NEW RECIPIENT ticks on the card --------------------------------------------------------

    def tick_recipient(self, action_id: str, address: str, ticked: bool) -> None:
        """A NEW RECIPIENT ticked (or unticked) on its Reply / Email card (the owner's decision of 2026-10-12:
        the tick is on the card, Send waits for it). Kept in memory with the card's other changes (same id);
        nothing is sent. Ignored while the card is being carried out or decided, or beside another
        approval or a dialog (the card then shows its ticks as they were)."""
        page = self._action(action_id)
        busy = (self.state == STATE_QUITTING or page is None or not page.sends_mail or action_id in self._jobs
                or self._store.is_decided(action_id) or self._dialog is not None
                or self._account_dialog is not None or self._locked_out(action_id))
        if busy:
            if page is not None:
                self._show_card_state(action_id)
            return
        current = self._effective(page)
        key = email_address(address).casefold()
        if not key:
            return
        confirmed = set(current.confirmed)
        if ticked:
            confirmed.add(key)
        else:
            confirmed.discard(key)
        edit = dataclasses.replace(self._edits.get(action_id) or ActionEdit(), confirmed_new=frozenset(confirmed))
        try:
            edited = apply_edit(page, edit)
        except EditError:
            logger.info("A tick on action %s did not fit its line; nothing changed", action_id)
            self._show_card_state(action_id)
            return
        if edited == page:
            self._edits.pop(action_id, None)
        else:
            self._edits[action_id] = edit
        self._hints.pop(action_id, None)
        review = self._mail_status(edited).review
        logger.info("Recipient %s on action %s (%d of %d new recipient(s) ticked)",
                    "ticked" if ticked else "unticked", action_id,
                    len(review.new) - len(review.unconfirmed) if review is not None else 0,
                    len(review.new) if review is not None else 0)
        self._show_card_state(action_id)
        self._activity(hud.TAG_DONE, f"{'Recipient confirmed' if ticked else 'Tick removed'}: {_kind_title(edited)}",
                       f"{kind_label(edited).upper()} {DOT} nothing was sent")
        self._refresh_actions_ui()

    # ---- the Edit dialog --------------------------------------------------------------------------

    def edit_action(self, action_id: str) -> None:
        """A card's Edit: the window-modal Edit dialog of an RSVP, Move, Cancel, Reply or Email.
        Save keeps the changes on the card (memory only, same id); nothing is sent."""
        if self.state == STATE_QUITTING or self._dialog is not None or self._account_dialog is not None:
            return
        if self._send_hold is not None or self._jobs or self._connect_running or self._batch is not None:
            # The dialog is window-modal: beside another card's hold it would cover that card's Undo
            # while the hold runs out (and Add all locks every card while it runs).
            logger.info("Ignored Edit of action %s: another card's approval or sign-in is running", action_id)
            return
        action = self._current(action_id)
        if action is None or not action.editable or self._store.is_decided(action_id):
            return
        if action.sends_mail:
            self._open_mail_dialog(action)
            return
        self._open_event_dialog(action)

    def _open_event_dialog(self, action: ProposedAction, banner: str = "") -> None:
        """The Edit dialog of an RSVP, Move or Cancel: its answer or time, Notify guests and the note."""
        if self.state == STATE_QUITTING or self._dialog is not None or self._account_dialog is not None:
            return
        action_id = action.id
        hour24 = self.config.display.hour24
        date_text, start_text, end_text = _time_texts(action, hour24)
        view = card_view(action, self._now().date())
        check_text, check_tip, _warn = self._check_view(action)
        dialog = hud.EditDialog(action_id, action.kind, kind_label(action), view.title,
                                answer=action.field("answer", "yes"), notify=action.field("notify", "all"),
                                date_text=date_text, start_text=start_text, end_text=end_text,
                                note=action.body, check_text=check_tip or check_text, hour24=hour24,
                                banner=banner, parent=self.window)
        dialog.saved.connect(self._on_edit_saved)
        dialog.finished.connect(self._on_edit_closed)
        self._dialog = dialog
        logger.info("Edit action %s (%s)", action_id, action.kind)
        dialog.open()
        self._sync_card_locks()

    def _open_mail_dialog(self, action: ProposedAction, banner: str = "") -> None:
        """The Edit dialog of a Reply / Email: FROM, To / Cc (new recipients red, each with a
        "Send to <address>" tick; the sending account's own address red with SENDING ACCOUNT, to
        remove), the subject and the message exactly as it will be sent."""
        if self.state == STATE_QUITTING or self._dialog is not None or self._account_dialog is not None:
            return
        mail = self._mail_status(action)
        to, cc = self._recipient_chips(action, mail)
        dialog = hud.EditDialog(action.id, action.kind, kind_label(action), action.title,
                                sender=mail.from_text.removeprefix("From: "), to=to, cc=cc, body=action.body,
                                classify=lambda address: self._recipient_state(mail, address),
                                normalize=email_address, find_links=body_links, banner=banner,
                                max_recipients=MAX_RECIPIENTS, revise=self._revise_on(), parent=self.window)
        dialog.saved.connect(self._on_edit_saved)
        dialog.reviseRequested.connect(self._on_revise_requested)
        dialog.reviseStopped.connect(self._on_revise_stopped)
        dialog.finished.connect(self._on_edit_closed)
        self._dialog = dialog
        logger.info("Edit action %s (%s)", action.id, action.kind)
        dialog.open()
        self._sync_card_locks()

    def _mail_edit(self, page: ProposedAction, values: Mapping[str, Any]) -> ActionEdit:
        """The Edit dialog's Reply / Email values as an edit of the page's line: only what differs from
        the line is changed (the recipients as the card shows them, without the account's own address,
        count as unchanged). The ticks of the new recipients are the card's (the dialog has none): they
        stay for the addresses that remain, and an address added here is NEW until it is ticked."""
        shown = self._mail_status(page).review
        ticked = self._effective(page).confirmed

        def addresses(key: str, before: Sequence[str]) -> tuple[str, ...] | None:
            typed = tuple(values.get(key) or ())
            return None if [a.casefold() for a in typed] == [a.casefold() for a in before] else typed

        to = addresses("to", shown.to if shown is not None else page.recipients())
        cc = addresses("cc", shown.cc if shown is not None else page.cc())
        subject = values.get("subject") if page.kind == EMAIL else None
        body = values.get("body", "")
        return ActionEdit(to=to, cc=cc, subject=None if subject == page.title else subject,
                          body=None if body == page.body else body, confirmed_new=frozenset(ticked))

    def _on_edit_saved(self, action_id: str, values: Any) -> None:
        """Save in the Edit dialog: checked like a line; a problem keeps the dialog open."""
        dialog = self._dialog
        if dialog is None or dialog.action_id != action_id:
            return
        page = self._action(action_id)
        if page is None or self.state == STATE_QUITTING:
            dialog.reject()
            return
        if action_id in self._jobs or self._store.is_decided(action_id):
            dialog.show_error("This card is already being carried out or decided; nothing was changed")
            return
        values = dict(values) if isinstance(values, Mapping) else {}
        try:
            if page.sends_mail:
                edit = self._mail_edit(page, values)
            else:
                start = end = None
                if page.kind == MOVE:
                    start, end = parse_time_range(values.get("date", ""), values.get("start", ""),
                                                  values.get("end", ""))
                edit = ActionEdit(answer=values.get("answer") if page.kind == RSVP else None,
                                  notify=values.get("notify"), start=start, end=end, body=values.get("note", ""))
            edited = apply_edit(page, edit)
        except (EditInvalid, EditError) as exc:
            dialog.show_error(str(exc))
            return
        if edited == page:
            self._edits.pop(action_id, None)
        else:
            self._edits[action_id] = edit
        if getattr(dialog, "rewrite_kept", None) is not None and dialog.rewrite_kept():
            self._rewritten.add(action_id)   # Jarvis wrote this message: Send reads it whole first
        elif page.sends_mail:
            self._rewritten.discard(action_id)
        dialog.accept()
        self._hints.pop(action_id, None)
        card = self.window.reading.action_card(action_id)
        if card is not None:
            view = card_view(edited, self._now().date())
            card.set_texts(view.kind_label + (EDITED_MARK if self._is_edited(page) else ""), view.title,
                           _card_detail(edited, view, self._now().date()))
            card.set_body(view.body, body_links(edited.body) if edited.sends_mail else ())
        self._show_card_state(action_id)
        logger.info("Edited action %s (%s)", action_id, edited.kind)
        # Save with the message as it was: say so (the ticks are the card's).
        what = "Edited"
        if edited.sends_mail and not self._is_edited(page):
            what = "Saved, unchanged"
        self._activity(hud.TAG_DONE, f"{what}: {_kind_title(edited)}",
                       f"{kind_label(edited).upper()} {DOT} nothing was sent")
        self._refresh_actions_ui()

    def _on_edit_closed(self, _result: int = 0) -> None:
        dialog, self._dialog = self._dialog, None
        self._cancel_revise("closed")
        if dialog is not None:
            if dialog.mail and dialog.whole_seen():
                # What the dialog showed whole (saved or not): Send needs no review while the card
                # says exactly this. A Cancel after typing leaves the card's text unread.
                values = dialog.values()
                self._reviewed[dialog.action_id] = _review_digest(values.get("subject", ""), values.get("body", ""))
            elif dialog.kind == hud.EDIT_RSVP and dialog.whole_seen():
                self._reviewed[dialog.action_id] = _review_digest("", dialog.values().get("note", ""))
            dialog.deleteLater()
        if self.state != STATE_QUITTING:
            self._sync_card_locks()

    # ---- the Edit dialog's Rewrite (mail extras, part 2) -------------------------------------------------

    def _revise_on(self) -> bool:
        """The Edit dialog has its revise row: Ask is on (a Rewrite is an Ask run)."""
        return self.ask is not None and bool(getattr(self.config.ask, "enabled", False))

    def _on_revise_requested(self, action_id: str, words: str, draft: str) -> None:
        """Rewrite: one Ask run that sees only this message and the owner's words. Nothing changes until its answer is
        offered in this dialog, and nothing is kept until Save."""
        dialog = self._dialog
        if dialog is None or dialog.action_id != action_id or self.state == STATE_QUITTING:
            return
        action = self._current(action_id)
        if (action is None or not action.sends_mail or action_id in self._jobs
                or self._store.is_decided(action_id)):
            dialog.show_revise_note(REVISE_CARD_BUSY_NOTE, warn=True)
            return
        if self.ask is None or not self._revise_on():
            dialog.show_revise_note(REVISE_OFF_NOTE, warn=True)
            return
        if self.ask.busy or self._revise_run is not None:
            dialog.show_revise_note(REVISE_BUSY_NOTE, warn=True)
            return
        subject = str(dialog.values().get("subject", ""))
        digest = _review_digest(subject, draft)
        job = RevisionJob(action_id, action.kind, subject, draft, digest)
        request = ModeRequest(MODE_REVISE, ORIGIN_CHOICE, typed=words, target=action_id, payload=job)
        if not self.ask.submit_mode(request, REVISE_REQUEST_WORDS):
            dialog.show_revise_note(REVISE_NOT_STARTED_NOTE, warn=True)
            return
        self._revise_run = (action_id, digest)
        self._revise_asking = True
        dialog.set_revising(True)
        logger.info("Revise %s: asked (%d word character(s), %d message character(s))", action_id, len(words),
                    len(draft))

    def _on_revise_stopped(self, action_id: str) -> None:
        """Stop in the dialog: the run is cancelled; the message stays as it was."""
        run = self._revise_run
        if run is None or run[0] != action_id:
            return
        self._cancel_revise("stopped")
        dialog = self._dialog
        if dialog is not None and dialog.action_id == action_id:
            dialog.set_revising(False)
            dialog.show_revise_note(REVISE_STOPPED_NOTE)

    def _cancel_revise(self, why: str) -> None:
        run, self._revise_run = self._revise_run, None
        if run is None:
            return
        if self.ask is not None and self.ask.busy and self.ask.running_mode == MODE_REVISE:
            self.ask.cancel()
        logger.info("Revise %s: %s", run[0], why)

    def _on_revise_outcome(self, outcome: Any) -> None:
        """A Rewrite's answer: offered in the same dialog while it still shows exactly what was sent (else dropped);
        a question back or a failure in Jarvis's own words (the model's say and question are never shown)."""
        run, self._revise_run = self._revise_run, None
        self._revise_asking = False
        dialog = self._dialog
        brief = getattr(outcome, "brief", None)
        digest, reason = brief if isinstance(brief, tuple) and len(brief) == 2 else ("", "")
        if (run is None or dialog is None or dialog.action_id != run[0] or getattr(outcome, "target", None) != run[0]
                or digest != run[1]):
            logger.info("Revise: an answer for a dialog that is gone or changed was dropped")
            if run is not None and dialog is not None and dialog.action_id == run[0]:
                # Its own dialog still waits (Jarvis was busy, stopped by an error, or the answer names nothing):
                # the row is free again and says so in Jarvis's own words.
                message = (getattr(outcome, "message", "") or "").strip()
                dialog.set_revising(False)
                dialog.show_revise_note(REVISE_FAILED_NOTE.format(why=f" ({message.rstrip('.')})" if message else ""),
                                        warn=True)
            return
        values = dialog.values()
        if _review_digest(str(values.get("subject", "")), str(values.get("body", ""))) != digest:
            dialog.set_revising(False)
            dialog.show_revise_note(REVISE_CHANGED_NOTE, warn=True)
            logger.info("Revise %s: the message changed meanwhile; the answer was dropped", run[0])
            return
        revised = getattr(outcome, "revised", "")
        if outcome.ok and revised:
            dialog.offer_rewrite(revised)
            logger.info("Revise %s: offered (%d character(s))", run[0], len(revised))
            return
        dialog.set_revising(False)
        if outcome.ok and outcome.kind == REVISE_QUESTION:
            dialog.show_revise_note(REVISE_QUESTION_NOTE, warn=True)
        elif outcome.ok and outcome.kind == REVISE_HELD:
            dialog.show_revise_note(REVISE_HELD_NOTES.get(reason, REVISE_HELD_NOTES[""]), warn=True)
        else:
            message = (outcome.message or "").strip()
            dialog.show_revise_note(REVISE_FAILED_NOTE.format(why=f" ({message.rstrip('.')})" if message else ""),
                                    warn=True)
        logger.info("Revise %s: not offered (%s)", run[0], outcome.kind)

    # ---- results from the action worker ------------------------------------------------------------

    def _on_calendar_status(self, signed_in: bool) -> None:
        if self.state == STATE_QUITTING:
            return
        self._calendar_signed_in = bool(signed_in)
        self._update_service_chips()

    def _on_account_status(self, statuses: Any) -> None:
        """Which accounts are signed in (and why not): the cards' check lines and buttons."""
        if self.state == STATE_QUITTING or not isinstance(statuses, Mapping):
            return
        for alias, (signed_in, problem, message) in statuses.items():
            previous = self._accounts_state.get(alias)
            if not signed_in and not problem and previous is not None and not previous[0]:
                problem, message = previous[1], previous[2]   # keep why the last sign-in failed
            self._accounts_state[alias] = (bool(signed_in), problem or "", message or "")
        self._refresh_editable_cards()
        self._update_service_chips()
        self._request_peeks()
        self._refresh_ask()   # which accounts' mail Ask may read

    def _request_peeks(self, actions: Sequence[ProposedAction] | None = None, *, force: bool = False) -> None:
        """Read the events of RSVP / Move / Cancel cards for their check lines: only signed-in
        accounts (never a sign-in), only cards still waiting, one read job at a time per card."""
        worker = self._calendar_worker
        if worker is None or self.state == STATE_QUITTING:
            return
        if actions is None:
            actions = [self._effective(action) for action in self._actions]
        todo = []
        for action in actions:
            if (not action.changes_event or action.id in self._peeking or action.id in self._jobs
                    or self._store.is_decided(action.id) or (action.id in self._checks and not force)):
                continue
            if self._executor.readiness(action) or not self._account_signed_in(action.account):
                continue
            todo.append(action)
        if not todo:
            return
        self._peek_seq += 1
        self._peeking.update(action.id for action in todo)
        self._live_peeks_started(len(todo))
        worker.peek(_PeekJob(self._peek_seq, tuple(todo)))
        for action in todo:
            self._show_card_state(action.id)

    def _on_event_peek(self, _request_id: int, results: Any) -> None:
        """Google's view of the cards' events came back: their check lines and buttons."""
        if self.state == STATE_QUITTING or not isinstance(results, Mapping):
            return
        today = self._now().date()
        accounts_changed = False
        for action_id, (details, error) in results.items():
            self._peeking.discard(action_id)
            action = self._current(action_id)
            if action is None:
                continue
            if details is not None:
                self._checks[action_id] = check_event(action, details, today)
                logger.info("Checked the event of action %s with Google", action_id)
                continue
            problem = getattr(error, "problem", "") or ""
            if isinstance(error, CalendarNotSignedIn) or problem in _SIGN_IN_PROBLEMS:
                # The account's saved sign-in is missing or was rejected: Sign in again.
                self._checks.pop(action_id, None)
                text = "" if problem in ("", PROBLEM_SIGNED_OUT) else str(error)
                previous = self._accounts_state.get(action.account)
                if not text and previous is not None and not previous[0] and previous[1]:
                    problem, text = previous[1], previous[2]   # keep why it was rejected (expired, ...)
                self._accounts_state[action.account] = (False, "" if problem == PROBLEM_SIGNED_OUT else problem,
                                                        text)
                accounts_changed = True
            else:
                self._checks[action_id] = check_failure(action, error)
            logger.info("Could not check the event of action %s (%s)", action_id, type(error).__name__)
        self._live_peeks_done(results)
        self._refresh_editable_cards()
        if accounts_changed:
            self._update_service_chips()

    def _on_action_progress(self, action_id: str, stage: str) -> None:
        if self.state == STATE_QUITTING or action_id not in self._jobs:
            return
        running = self._running.get(action_id)
        alias = account_of(running[0]) if running is not None else DEFAULT_ACCOUNT
        if stage == _STAGE_SIGNIN:
            self._jobs[action_id] = _STAGE_SIGNIN
            self._activity(hud.TAG_WAIT, "Google sign-in", "finish in your browser")
        elif stage == _STAGE_SIGNED_IN:
            self._jobs[action_id] = _STAGE_WORKING
            self._accounts_state[alias] = (True, "", "")
            if alias == DEFAULT_ACCOUNT:
                self._calendar_signed_in = True
                self._connect_note = ""
                self._activity(hud.TAG_DONE, "Signed in to Google Calendar")
                self._request_agenda()   # queued behind this approval
            else:
                self._activity(hud.TAG_DONE, f"Signed in to Google ({alias} account)")
            self._update_service_chips()
        else:
            return   # the call itself is on its way: the card already reads WORKING...
        self._show_card_state(action_id)
        self._render_agenda()

    def _on_action_result(self, action_id: str, result: ExecResult | None, error: ExecError | None,
                          status: str) -> None:
        if self.state == STATE_QUITTING:
            return
        self._jobs.pop(action_id, None)
        self._look_call("on_action_result", status, error is not None)   # the soft "done" / "failed"
        running = self._running.pop(action_id, None)
        action = running[0] if running is not None else self._current(action_id)
        writes_running = running[1] if running is not None else bool(action is not None and action.carried)
        if getattr(self, "instant", None) is not None and not getattr(action, "sends_mail", False):
            self.instant.forget_calendar()               # round 2: a card changed a calendar: read it again next time
        if writes_running and action is not None and not _adds_event(action):
            self._carried_result(action, result, error, status)
        else:   # the worker saved the result itself (writes_running)
            self._calendar_result(action_id, action, result, error, status, saved=writes_running)
        record = getattr(result, "undo", None) if error is None else None
        if action is not None and action.undoable and record is not None and status in (STATUS_CREATED,
                                                                                         STATUS_SENT):
            self._offer_undo(action, record)
        plan_block = action is not None and action.mode == MODE_PLAN
        if plan_block and result is not None and error is None and status in (STATUS_CREATED, STATUS_EXISTS):
            self._note_served_todo(action)
        self._show_card_state(action_id)
        self._sync_card_locks()
        if (action is not None and action.sends_mail and writes_running and status == STATUS_FAILED
                and (result is None or error is not None)):
            # Gmail refused it (nothing was sent): Home's error tile; its Retry only opens this card.
            self.window.reading.set_mail_refused(action_id, "reply" if action.kind == REPLY else "email")
        if plan_block:
            self._plan_focus_next(action_id)
        if self._calendar_worker is not None:
            self._calendar_worker.check_sign_in()   # a revoked sign-in turns the chip amber again
        self._refresh_actions_ui()
        self._render_agenda()   # a sign-in that waited may be over
        if (getattr(error, "problem", "") == PROBLEM_CONFIRM and action is not None
                and not action.sends_mail):
            # A sign-in during the run bound an account you have not confirmed (nothing was
            # changed): ask now, so the next click goes ahead.
            self._ask_account(account_of(action), card_id=action_id)
        self._batch_result(action_id, result, error, status)

    def _calendar_result(self, action_id: str, action: ProposedAction | None, result: ExecResult | None,
                         error: ExecError | None, status: str, *, saved: bool = False) -> None:
        """A Calendar event or a Todo's block: created / exists / failed / unknown. ``saved``: the
        worker saved it already; else it is saved here (the older way)."""
        title = _activity_title(action) if action is not None else "the event"
        today = self._now().date()
        block = action is not None and action.kind == TODO
        event = action.block_event() if block else action   # a Todo's block: its time is the detail
        detail = event.describe(today) if event is not None else ""
        kind = action.kind if action is not None else ""
        account = action.account if action is not None else ""
        if result is not None and error is None:
            if not saved:
                self._store.set(action_id, status, link=result.link, kind=kind, account=account)
            if status == STATUS_EXISTS:
                self._activity(hud.TAG_DONE, f"Already on the calendar: {title}", detail)
            elif block:
                self._activity(hud.TAG_DONE, f"Added a block for {title}", detail)
            else:
                self._activity(hud.TAG_DONE, f"Added {title}", detail)
            self._request_agenda()   # the new event may be on today's agenda
            self._tell_result(action, STATUS_EXISTS if status == STATUS_EXISTS else STATUS_CREATED)
        else:
            message = (str(error) if error is not None else "") or "unknown error"
            if not saved:
                self._store.set(action_id, STATUS_FAILED, message=message, kind=kind, account=account)
            if status == STATUS_UNKNOWN and action is not None:
                self._activity(hud.TAG_WAIT, f"Unknown: {_action_phrase(action)}", UNKNOWN_CARD_TEXT)
            else:
                failed = f"Couldn't add a block for {title}" if block else f"Couldn't add {title}"
                self._activity(hud.TAG_STOP, failed, _short(message))
            self._tell_result(action, STATUS_UNKNOWN if status == STATUS_UNKNOWN else STATUS_FAILED)

    def _carried_result(self, action: ProposedAction, result: ExecResult | None, error: ExecError | None,
                        status: str) -> None:
        """An RSVP, Move, Cancel, Reply or Email: the worker saved sent / failed / unknown over
        "running"."""
        self._hints.pop(action.id, None)
        label = kind_label(action).upper()
        mail = action.sends_mail
        sub = self._activity_sub(action) if mail else label
        if result is not None and error is None:
            self._carried[action.id] = action   # the card keeps showing what was sent
            text = result.result_text or result_text(action, STATUS_SENT) or "Done"
            self._activity(hud.TAG_DONE, f"{text}: {_kind_title(action)}", sub)
            if not mail and account_of(action) == DEFAULT_ACCOUNT:
                self._request_agenda()   # the agenda may show the change
            if action.kind == REPLY and action.mode in (MODE_NUDGE, MODE_PREP):
                # A listed follow-up's thread: its row reads "replied - checking" and its headers are read
                # again at once (R47); a thread that is not listed triggers no read.
                self._prod_call("refetch_thread", action.account, action.field("thread"), "sent")
            self._tell_result(action, STATUS_SENT)
            return
        message = (str(error) if error is not None else "") or "unknown error"
        problem = getattr(error, "problem", "") or ""
        self._tell_result(action, STATUS_UNKNOWN if status == STATUS_UNKNOWN else STATUS_FAILED)
        if mail:   # the worker's sign-in check refreshes the accounts; the card says why
            if status == STATUS_UNKNOWN:
                self._activity(hud.TAG_WAIT, f"Unknown: {_action_phrase(action)}", UNKNOWN_MAIL_CARD_TEXT)
            else:
                self._activity(hud.TAG_STOP, f"Couldn't send {_kind_title(action)}", _short(message))
            return
        if problem in _SIGN_IN_PROBLEMS:
            self._accounts_state[action.account] = (False, "" if problem == PROBLEM_SIGNED_OUT else problem,
                                                    "" if problem == PROBLEM_SIGNED_OUT else message)
            self._update_service_chips()
            self._refresh_editable_cards()   # every card of that account: Sign in, and why
        if status == STATUS_UNKNOWN:
            self._activity(hud.TAG_WAIT, f"Unknown: {_action_phrase(action)}", UNKNOWN_CARD_TEXT)
        else:
            self._activity(hud.TAG_STOP, _couldnt_words(action),
                           _short(message))
        self._request_peeks([action], force=True)   # Google's view now, before any Retry

    # ---- sign-in per account ---------------------------------------------------------------------

    def _signing_in(self, alias: str | None = None) -> bool:
        """A browser sign-in is queued or open (``alias``: that account's)."""
        if self._connect_alias is not None and alias in (None, self._connect_alias):
            return True
        for action_id, stage in self._jobs.items():
            if stage != _STAGE_SIGNIN:
                continue
            running = self._running.get(action_id)
            if alias is None or running is None or account_of(running[0]) == alias:
                return True
        return False

    def _set_signed_in(self, signed_in: bool) -> None:
        if signed_in != self._calendar_signed_in:
            self._calendar_signed_in = signed_in
            self._update_service_chips()

    def connect_calendar(self) -> None:
        """The agenda's Connect link: the personal account's Google sign-in, only on this click."""
        if self.state != STATE_READING or self._signing_in() or self._send_hold is not None:
            return
        if self._start_calendar() is None:
            self._render_agenda()
            return
        logger.info("Connect Google Calendar")
        self._start_sign_in(DEFAULT_ACCOUNT)

    def sign_in_account(self, action_id: str) -> None:
        """A card's Sign in link: that account's Google sign-in in the browser, only on this click."""
        if self.state == STATE_QUITTING or self._signing_in() or self._send_hold is not None or self._jobs:
            return
        action = self._current(action_id)
        if action is None or not action.changes_event or self._store.is_decided(action_id):
            return
        reason = self._executor.readiness(action)
        if not reason and self._start_calendar() is None:
            reason = CALENDAR_SETUP_NOTE
        if reason:
            self._hint(action_id, NOT_READY_NOTE if reason == self._check_view(action)[0] else reason)
            return
        logger.info("Sign in to Google for action %s (%s account)", action_id, logged_alias(action.account))
        self._start_sign_in(action.account, card_id=action_id)

    def _start_sign_in(self, alias: str, *, card_id: str = "", action: ProposedAction | None = None,
                       disconnect: bool = False, force: bool = False) -> None:
        """``alias``'s browser sign-in on the action worker; ``action``: a Reply / Email whose Send
        started it (sending must be allowed and the Google account known afterwards).
        ``disconnect``: forget the account's sign-in and binding first ("No, use another
        account"), so Google's chooser may pick another account. ``force``: sign in even when
        signed in already (one more consent, e.g. so Ask may read the account's mail)."""
        worker = self._start_calendar()
        if worker is None:
            return
        self._prod_call("cancel_scan")   # a running header scan stops between two reads (R19)
        self._connect_alias = alias
        self._connect_card = card_id
        self._connect_mail = action is not None
        if alias == DEFAULT_ACCOUNT and action is None:
            self._connect_note = ""
        self._sync_card_locks()
        self._refresh_editable_cards()
        self._update_service_chips()
        self._live_background().step(_live.ACCOUNT_SIGNIN, f"Google sign-in for {alias} in your browser",
                                     key=f"signin:{alias}", fields=[("Account", alias)])
        worker.connect(alias, action, disconnect=disconnect, force=force)
        self._render_agenda()

    # ---- the first sign-in's question: is it the right Google account? -----------------------

    def _account_unknown(self, alias: str) -> bool:
        """``alias``'s saved sign-in is a Google account Jarvis has no binding for (accounts.json deleted,
        edited or unreadable): its next click signs in again, which binds and asks (files only)."""
        try:
            return self._executor.change_problem(alias) == PROBLEM_IDENTITY
        except Exception as exc:  # noqa: BLE001 - the executor still refuses to act
            logger.debug("Could not check the %s account's binding (%s)", logged_alias(alias), type(exc).__name__)
            return False

    def _account_unconfirmed(self, alias: str) -> bool:
        """``alias`` has no Google account you confirmed: its next sign-in leaves one to confirm."""
        try:
            return self._executor.needs_confirmation(alias)
        except Exception as exc:  # noqa: BLE001 - the executor still refuses to act
            logger.debug("Could not check the %s account's binding (%s)", logged_alias(alias), type(exc).__name__)
            return False

    def _pending_account(self, alias: str) -> str:
        """The address ``alias`` was bound to while you have not confirmed it ("" = nothing to ask)."""
        try:
            return self._executor.pending_confirmation(alias)
        except Exception as exc:  # noqa: BLE001 - nothing to ask; the executor still refuses to act
            logger.debug("Could not read the %s account's binding (%s)", logged_alias(alias), type(exc).__name__)
            return ""

    def _ask_account(self, alias: str, *, card_id: str = "", action: ProposedAction | None = None) -> bool:
        """Ask "Signed in as X for "alias" - is that right?" while ``alias``'s binding is not
        confirmed (hud.AccountDialog): True when there is something to confirm (the dialog is open
        now, or waits for the window), False when there is not. Nothing is sent or changed for the
        alias until Yes. On the desktop HUD the dialog never opens over the hidden window (nothing
        comes forward by itself there): the card says what it waits for and the question is asked
        once the window is back (``_ask_account_later``), once."""
        address = self._pending_account(alias)
        if not address or self.state == STATE_QUITTING:
            return False
        if self._account_dialog is not None or self._dialog is not None:
            return True
        if self._hud_active():
            if self._account_ask_later is None:
                self._account_ask_later = (alias, card_id, action)
                if card_id:
                    self._hints[card_id] = ACCOUNT_CONFIRM_NOTE.format(alias=alias)
                    self._show_card_state(card_id)   # a Calendar event's or Todo's card too
                self._refresh_editable_cards()
                logger.info("The %s account's Google account question waits for the window (on the desktop HUD)",
                            logged_alias(alias))
            return True
        dialog = hud.AccountDialog(alias, address, sends_mail=self._sends_mail(alias), parent=self.window)
        dialog.answered.connect(self._on_account_answered)
        dialog.finished.connect(self._on_account_dialog_closed)
        self._account_dialog = dialog
        self._confirm_card, self._confirm_action = card_id, action
        if card_id:
            self._hints[card_id] = ACCOUNT_CONFIRM_NOTE.format(alias=alias)
            self._show_card_state(card_id)   # a Calendar event's or Todo's card too
        self._refresh_editable_cards()
        logger.info("Asking whether the %s account's Google account is the right one", logged_alias(alias))
        self._activity(hud.TAG_WAIT, f"Is this the right Google account? ({alias} account)",
                       "answer in the dialog - nothing is sent until you do")
        dialog.open()
        self._sync_card_locks()
        return True

    def _confirm_button(self, card_id: str) -> str:
        card = self.window.reading.action_card(card_id) if card_id else None
        return card.approve_text() if card is not None else "Send"

    def _on_account_answered(self, alias: str, address: str, yes: bool) -> None:
        """Yes: the binding is confirmed (accounts.json) and the card says what is next. No: the
        account is disconnected and its sign-in opens again, to pick another account."""
        if self.state == STATE_QUITTING:
            return
        card_id, action = self._confirm_card, self._confirm_action
        card_action = self._current(card_id) if card_id else None
        button = self._confirm_button(card_id)
        if yes:
            if self._executor.confirm_account(alias, address):
                logger.info("The %s account's Google account was confirmed", logged_alias(alias))
                self._activity(hud.TAG_DONE, f"Google account confirmed ({alias} account)", "nothing was sent")
                if card_id:
                    if card_action is not None and card_action.sends_mail:
                        sender = self._mail_status(card_action).from_text.removeprefix("From: ")
                        self._hints[card_id] = ACCOUNT_CONFIRMED_MAIL_NOTE.format(sender=sender)
                    elif card_action is not None and _adds_event(card_action):
                        self._hints[card_id] = ACCOUNT_CONFIRMED_ADD_NOTE.format(button=button)
                    else:
                        self._hints[card_id] = ACCOUNT_CONFIRMED_NOTE.format(button=button)
            else:
                logger.info("The %s account's binding changed before it was confirmed", logged_alias(alias))
                if card_id:
                    self._hints[card_id] = ACCOUNT_CONFIRM_FAILED_NOTE.format(alias=alias, button=button)
        else:
            logger.info("The %s account's Google account was not the right one: signing in again",
                        logged_alias(alias))
            self._activity(hud.TAG_STOP, f"Not the right Google account ({alias} account)",
                           "signing in again - nothing was sent")
            if card_id:
                self._hints[card_id] = ACCOUNT_RECONNECT_NOTE.format(alias=alias, button=button)
            mail = action if action is not None and action.sends_mail else None
            if getattr(self, "standing", None) is not None:
                self.standing.forget_tidy(alias)    # its tidy-up sign-in was the wrong Google account's too
            self._start_sign_in(alias, card_id=card_id, action=mail, disconnect=True)
        if card_id:   # a Calendar event's or Todo's card is not among the editable cards
            self._show_card_state(card_id)
        self._refresh_editable_cards()
        self._update_service_chips()
        self._render_agenda()

    def _ask_account_later(self) -> None:
        """The account question that came up on the desktop HUD, now that the window is back: asked once (back on
        the HUD meanwhile, it waits again). With nothing left to confirm, the card's waiting note goes."""
        if self._account_ask_later is None or self.state == STATE_QUITTING:
            return
        alias, card_id, action = self._account_ask_later
        self._account_ask_later = None
        if self._ask_account(alias, card_id=card_id, action=action):
            return
        if card_id and self._hints.get(card_id) == ACCOUNT_CONFIRM_NOTE.format(alias=alias):
            self._hints.pop(card_id, None)
            self._show_card_state(card_id)
            self._refresh_editable_cards()

    def _on_account_dialog_closed(self, _result: int = 0) -> None:
        dialog, self._account_dialog = self._account_dialog, None
        card_id = self._confirm_card
        self._confirm_card, self._confirm_action = "", None
        if dialog is not None:
            dialog.deleteLater()
            if card_id and self._hints.get(card_id, "").startswith(ACCOUNT_CONFIRM_NOTE.split("{", 1)[0]):
                # Closed without an answer: the card says how to answer later (a Reply / Email's
                # own note says it already).
                card_action = self._current(card_id)
                if card_action is not None and card_action.sends_mail:
                    self._hints.pop(card_id, None)
                else:
                    self._hints[card_id] = ACCOUNT_NOT_CONFIRMED_NOTE.format(button=self._confirm_button(card_id),
                                                                             alias=dialog.alias)
        if self.state != STATE_QUITTING:
            if card_id:
                self._show_card_state(card_id)
            self._refresh_editable_cards()
            self._sync_card_locks()

    def _on_account_connect(self, alias: str, stage: str, message: str, problem: str) -> None:
        if self.state == STATE_QUITTING or self._connect_alias != alias:
            return
        self._account_connect_stage(alias, stage, message, problem)
        if getattr(self, "standing", None) is not None:   # the Agents screen's Sign in <alias> hears how it went
            self.standing.on_sign_in(alias, stage, problem, message)

    def _account_connect_stage(self, alias: str, stage: str, message: str, problem: str) -> None:
        self._live_sign_in(alias, stage, message)
        personal = alias == DEFAULT_ACCOUNT
        if stage == _CONNECT_SIGN_IN:
            self._activity(hud.TAG_WAIT, "Google sign-in",
                           "finish in your browser" if personal else f"{alias} account {DOT} finish in your browser")
            return
        card_id = self._connect_card
        self._connect_alias, self._connect_card = None, ""
        self._refresh_ask()   # a sign-in may have allowed (or not) reading this account's mail
        self._prod_call("on_signed_in", alias)   # the offers' day read may read that calendar now
        if stage == _CONNECT_KEPT:
            self._connect_mail = False
            self._account_kept(alias, message, card_id)
            return
        if self._connect_mail:
            self._connect_mail = False
            self._mail_connected(alias, stage, message, problem, card_id)
            return
        if stage == _CONNECT_FAILED:
            note = message or "the sign-in did not finish"
            self._accounts_state[alias] = (False, problem or PROBLEM_FAILED, note)
            if personal:
                self._connect_note = note
            failed_action = self._current(card_id) if card_id else None
            if failed_action is not None and _adds_event(failed_action):   # its button is Approve, not Sign in
                self._hints[card_id] = f"{note} - click {self._confirm_button(card_id)} to try again"
            elif card_id:   # the card whose click started it says why, in full
                self._hints[card_id] = sign_in_note(alias, problem=problem or PROBLEM_FAILED, message=note,
                                                    sends_mail=self._sends_mail(alias),
                                                    reads_mail=self._reads_mail(alias))
            self._activity(hud.TAG_STOP, "Google sign-in did not finish" if personal
                           else f"Google sign-in did not finish ({alias} account)", _short(note))
            if self._calendar_worker is not None:
                self._calendar_worker.check_sign_in()
        else:
            self._accounts_state[alias] = (True, "", "")
            if stage == _CONNECT_SIGNED_IN:
                self._activity(hud.TAG_DONE, "Signed in to Google Calendar" if personal
                               else f"Signed in to Google ({alias} account)")
            if personal:
                self._set_signed_in(True)
                self._request_agenda()
            card = self.window.reading.action_card(card_id) if card_id else None
            if card is not None:
                card_action = self._current(card_id)
                adds = card_action is not None and _adds_event(card_action)
                self._hints[card_id] = (ADD_SIGNED_IN_NOTE if adds else SIGNED_IN_NOTE).format(
                    button=card.approve_text())
            self._request_peeks([self._effective(action) for action in self._actions
                                 if action.account == alias], force=True)
        if card_id:   # a Calendar event's or Todo's card is not among the editable cards
            self._show_card_state(card_id)
        self._sync_card_locks()
        self._refresh_editable_cards()
        self._update_service_chips()
        self._render_agenda()
        if stage in (_CONNECT_SIGNED_IN, _CONNECT_READY):   # a first sign-in: is it the right Google account?
            self._ask_account(alias, card_id=card_id)

    def _account_kept(self, alias: str, message: str, card_id: str) -> None:
        """"No, use another account" could not forget the old sign-in (its file is in use): nothing
        changed, the account is still signed in and not confirmed, and no sign-in opened. The card
        says so; its next click asks again."""
        note = message or DISCONNECT_FAILED_MESSAGE.format(alias=alias)
        if card_id:
            self._hints[card_id] = DISCONNECT_FAILED_NOTE.format(message=note, button=self._confirm_button(card_id))
            self._show_card_state(card_id)
        self._activity(hud.TAG_STOP, f"Could not forget the Google sign-in ({alias} account)",
                       "nothing was sent - try again")
        if self._calendar_worker is not None:
            self._calendar_worker.check_sign_in()
        self._sync_card_locks()
        self._refresh_editable_cards()
        self._update_service_chips()
        self._render_agenda()

    def _mail_connected(self, alias: str, stage: str, message: str, problem: str, card_id: str) -> None:
        """A Reply / Email's sign-in finished: its card says what is next (check From, click Send
        again) or why it failed. The calendar's state of that account is read again by the worker
        (a partial grant may leave Calendar working while sending is not allowed, or the other way)."""
        card_action = self._current(card_id) if card_id else None
        if stage == _CONNECT_FAILED:
            note = message or "the sign-in did not finish"
            if card_id:
                tools = hand_off_tools(card_action) if card_action is not None else "Copy and Open"
                self._hints[card_id] = mail_note(alias, problem or PROBLEM_FAILED, note, tools=tools)
            self._activity(hud.TAG_STOP, f"Google sign-in did not finish ({alias} account)", _short(note))
        else:
            if stage == _CONNECT_SIGNED_IN:
                self._activity(hud.TAG_DONE, f"Signed in to Google ({alias} account)", "sending email")
            if card_id:
                sender = (self._mail_status(card_action).from_text.removeprefix("From: ")
                          if card_action is not None and card_action.sends_mail else alias)
                self._hints[card_id] = MAIL_SIGNED_IN_NOTE.format(sender=sender)
            if alias == DEFAULT_ACCOUNT:
                self._request_agenda()
            self._request_peeks([self._effective(action) for action in self._actions
                                 if action.account == alias], force=True)
        if self._calendar_worker is not None:
            self._calendar_worker.check_sign_in()
        self._sync_card_locks()
        self._refresh_editable_cards()
        self._update_service_chips()
        self._render_agenda()
        if stage == _CONNECT_SIGNED_IN:   # a first sign-in: is it the right Google account?
            self._ask_account(alias, card_id=card_id, action=card_action)

    # ---- agenda: TODAY / TOMORROW and DEADLINES -----------------------------------------------

    def _agenda_active(self) -> bool:
        """The reading screen is up and visible - or Jarvis is on the desktop HUD, which counts as present (SPEC 12):
        the only time the agenda refreshes by itself."""
        window = self.window
        if self.state != STATE_READING or not window.is_reading_view():
            return False
        return self._hud_active() or (window.isVisible() and not window.isMinimized())

    def _sync_agenda_timer(self) -> None:
        """The agenda timer runs only while the reading screen is visible; it catches up when shown."""
        if not self._agenda_active():
            self._agenda_timer.stop()
            return
        if not self._agenda_timer.isActive():
            self._agenda_timer.start()
            self._on_agenda_tick()

    def _on_agenda_tick(self) -> None:
        """Every minute while visible: read again when 10 minutes have passed, re-draw the times."""
        if not self._agenda_active():
            self._agenda_timer.stop()
            return
        if time.monotonic() - self._agenda_requested_at >= _AGENDA_REFRESH_S:
            self._request_agenda()
        self._render_agenda()

    def _request_agenda(self) -> None:
        """Read the agenda on the calendar worker: one read at a time, never a sign-in."""
        if self.state != STATE_READING or not self.config.calendar.enabled:
            return
        worker = self._start_calendar()
        if worker is None:
            return
        if self._agenda_job is not None:
            self._agenda_again = True   # once the read on its way answers
            return
        agenda = self.config.agenda
        start, end = _agenda_fetch_range(self._now(), agenda)
        self._agenda_seq += 1
        self._agenda_job = _AgendaJob(self._agenda_seq, start, end, tuple(agenda.calendars))
        self._agenda_requested_at = time.monotonic()
        if self._agenda_events is None and (self._agenda_status == _AGENDA_INIT or (
                self._agenda_status == _AGENDA_SIGNED_OUT and self._calendar_signed_in)):
            self._agenda_status = _AGENDA_LOADING
        self._live_agenda_started(self._agenda_job)
        worker.list_agenda(self._agenda_job)

    def _on_agenda_result(self, request_id: int, events: list[CalendarEvent] | None, problem: str,
                          message: str) -> None:
        job = self._agenda_job
        if self.state == STATE_QUITTING or job is None or job.request_id != request_id:
            return   # stale: not the read this controller waits for
        self._agenda_job = None
        self._live_agenda_done(events, problem, message)
        if not problem:
            self._agenda_events, self._agenda_range = list(events or ()), (job.start, job.end)
            self._remember_days(DEFAULT_ACCOUNT, _pictures.SOURCE_AGENDA, job.start, job.end, self._agenda_events,
                                self._now())
            self._agenda_status, self._agenda_problem, self._connect_note = _AGENDA_OK, "", ""
            logger.debug("Agenda: %d event(s)", len(self._agenda_events))
            self._set_signed_in(True)
        elif problem == _PROBLEM_ERROR:
            self._agenda_status, self._agenda_problem = _AGENDA_ERROR, message   # older rows stay
        else:
            # Google is not set up or not signed in; a signed-in Outlook account's rows (events) still show, above
            # Google's line (_render_agenda).
            self._agenda_events = list(events) if events is not None else None
            self._agenda_range = (job.start, job.end) if events is not None else None
            self._agenda_status = _AGENDA_SETUP if problem == _PROBLEM_SETUP else _AGENDA_SIGNED_OUT
            self._agenda_problem = message
            if problem == _PROBLEM_SIGNED_OUT and not self._signing_in(DEFAULT_ACCOUNT):
                self._set_signed_in(False)
        if self._agenda_again:
            self._agenda_again = False
            self._request_agenda()
        self._render_agenda()

    def _agenda_covers(self, start: datetime, end: datetime) -> bool:
        """The last read covers the agenda day from ``start`` to ``end``."""
        if self._agenda_range is None:
            return False
        first, last = self._agenda_range
        try:
            return first <= start and end <= last
        except TypeError:   # naive and aware times mixed: never ask again because of it
            return True

    def _render_agenda(self) -> None:
        """TODAY / TOMORROW (rows or one state line) and DEADLINES, as of now."""
        panel = self.window.reading.agenda_panel
        agenda = self.config.agenda
        now = self._now()
        label, start, end = agenda_window(now, agenda.evening_from_hour)
        events = self._agenda_events
        if events is not None and not self._agenda_covers(start, end):
            events = None   # the day moved past what was read (after midnight, at 18:00): read again
            if self._agenda_job is None:
                self._request_agenda()
        panel.set_title(label)
        if events is None:
            text, color, link, tip = self._agenda_line()
            panel.set_meta("")
            # Google's error text and sign-in messages: never read as HTML.
            panel.set_message(text, color, link=link, tooltip=hud.plain_tooltip(tip))
        else:
            records: dict[str, Any] = {}
            rows = _agenda_rows(events, now, start, end, self.config.display.hour24,
                                records=records if self._record_buttons_on() else None)
            self._agenda_record = records
            self._show_agenda_rows(panel, rows)
            if self._agenda_status in (_AGENDA_SETUP, _AGENDA_SIGNED_OUT):
                # Outlook's rows with Google not set up / not signed in: Google's line (and its Connect) under them.
                text, color, link, tip = self._agenda_line()
                if rows:
                    panel.show_note(text, color, link=link, tooltip=hud.plain_tooltip(tip))
                else:
                    panel.set_message(text, color, link=link, tooltip=hud.plain_tooltip(tip))
        self._show_deadlines(panel, now)
        self._look_call("on_events", self._agenda_events or ())    # the new look: the second screen's NEXT

    def _agenda_line(self) -> tuple[str, str, str, str]:
        """(text, colour, link, tooltip) of TODAY when there are no rows to show."""
        status = self._agenda_status
        if not self.config.calendar.enabled:
            return AGENDA_OFF_TEXT, hud.TEXT_DIM, "", ""
        if status == _AGENDA_SETUP or not self._calendar_configured():
            return AGENDA_SETUP_TEXT, hud.TEXT_DIM, "", self._agenda_problem
        if self._signing_in(DEFAULT_ACCOUNT):
            return AGENDA_SIGN_IN_TEXT, hud.TEXT_SOFT, "", "Finish the Google sign-in in your browser"
        if status == _AGENDA_SIGNED_OUT:
            if self._connect_note:
                return _short(self._connect_note, 70), hud.AMBER, AGENDA_CONNECT_LINK, self._connect_note
            return (AGENDA_CONNECT_TEXT, hud.TEXT_SOFT, AGENDA_CONNECT_LINK,
                    "Opens the Google sign-in in your browser")
        if status == _AGENDA_ERROR:
            return AGENDA_ERROR_TEXT, hud.AMBER, "", self._agenda_problem
        return AGENDA_LOADING_TEXT, hud.TEXT_DIM, "", ""

    def _show_agenda_rows(self, panel: hud.AgendaPanel, rows: list[hud.AgendaRowInfo]) -> None:
        stale = self._agenda_status == _AGENDA_ERROR   # the last read failed: older rows
        if stale:
            panel.set_meta("not updated", hud.AMBER)
        else:
            panel.set_meta(_plural(len(rows), "block") if rows else "", hud.TEXT_DIM)
        panel.meta_label.setToolTip(hud.plain_tooltip(self._agenda_problem) if stale else "")
        if rows:
            panel.set_events(rows)
        else:
            panel.set_message(AGENDA_EMPTY_TEXT, hud.TEXT_DIM)

    def _show_deadlines(self, panel: hud.AgendaPanel, now: datetime) -> None:
        """The page's deadlines and calendar events named like deadlines, soonest first."""
        agenda = self.config.agenda
        from_calendar = deadlines_from_events(self._agenda_events or (), now, agenda.deadline_days,
                                              agenda.deadline_keywords)
        items = merge_deadlines(self._page_deadlines, from_calendar, now, agenda.deadline_days)
        self._merged_deadlines = list(items)   # a day plan's deadline rows (_mode_inputs)
        panel.set_deadlines(_deadline_rows(items, now), f"No deadlines in the {_next_days(agenda.deadline_days)}")
        panel.set_deadlines_meta(_plural(agenda.deadline_days, "day"))   # the horizon: "14 DAYS"

    # ---- the LIVE view's "Background reads" ([live] background) -----------------------------------

    @_live.quiet(_live.NO_TASK)
    def _live_background(self) -> Any:
        """The rolling "Background reads" task (pinned, never finished; its steps are replaced in
        place), or NO_TASK when [live] background is off."""
        live_config = getattr(self.config, "live", None)
        if not getattr(live_config, "background", True) or not self.live.enabled:
            return _live.NO_TASK
        return self.live.task(_live.TASK_BACKGROUND, _live.BACKGROUND_TITLE, compact=True, key=_live.BACKGROUND_KEY)

    @_live.quiet()
    def _live_agenda_started(self, job: _AgendaJob) -> None:
        first, last = job.start, job.end
        span = (f"{_WEEKDAYS[first.weekday()]} {_MONTHS[first.month - 1]} {first.day} to "
                f"{_WEEKDAYS[last.weekday()]} {_MONTHS[last.month - 1]} {last.day}")
        self._live_background().step(_live.AGENDA_READ, agenda_read_title(self._agenda_aliases()),
                                     key="agenda", fields=[("Range", span),
                                                           ("Calendars", ", ".join(job.calendar_ids))])

    def _agenda_aliases(self) -> list[str]:
        """The accounts whose calendars this agenda read asks (files only): "personal" while its Google calendar is
        signed in (or when nothing else is: its read then says why), then each signed-in Outlook account."""
        names = [DEFAULT_ACCOUNT] if self.calendar is not None and _ActionWorker._signed_in(self.calendar) else []
        names += [alias for alias, calendar in getattr(self, "_outlook_calendars", {}).items()
                  if _ActionWorker._signed_in(calendar)]
        return names or [DEFAULT_ACCOUNT]

    @_live.quiet()
    def _live_agenda_done(self, events: Any, problem: str, message: str) -> None:
        step = self._live_background().find(_live.AGENDA_READ, "agenda")
        if not problem:
            step.field("Events", str(len(events or ())))
            step.done(_live.STATUS_OK, summary=_plural(len(events or ()), "event"))
        elif problem == _PROBLEM_ERROR:
            step.done(_live.STATUS_FAILED, summary=message or "Google Calendar could not be read")
        else:
            step.done(_live.STATUS_WARN, summary=message or "not signed in - not read")

    @_live.quiet()
    def _remember_days(self, alias: str, source: str, start: datetime, end: datetime, events: Any,
                       at: datetime) -> None:
        """A calendar read Jarvis did anyway, kept for the LIVE day pictures (memory only; only while
        LIVE keeps pictures)."""
        if self.live.enabled and self.live.pictures:
            self._known_days.remember(alias, source, start, end, events or (), at=at)

    @_live.quiet()
    def _remember_ask_read(self, outcome: Any) -> None:
        read = getattr(outcome, "calendar_read", None)
        if read is None:
            return
        for alias, briefs in read.events:
            self._remember_days(alias, _pictures.SOURCE_ASK, read.start, read.end, briefs, read.at)

    @_live.quiet(None)
    def _live_day_picture(self, action: ProposedAction) -> Any:
        """A calendar card's change drawn on its day (no network: what Jarvis already read)."""
        return _pictures.day_change_picture(action, now=self._now(), hour24=self.config.display.hour24,
                                            check=self._checks.get(action.id), known=self._known_days)

    @staticmethod
    def _live_peeks_title(count: int) -> str:
        cards = "1 card's" if count == 1 else f"{count} cards'"
        return f"Checked {cards} events with Google (read only)"

    @_live.quiet()
    def _live_peeks_started(self, count: int) -> None:
        """A read job for cards' events: one "event checks" step for every job on its way (a second
        job while one runs adds its cards to the same step, which ends when the last job is back)."""
        jobs, cards, _problems = self._live_peeks
        background = self._live_background()
        if jobs:
            self._live_peeks = [jobs + 1, cards + count, _problems]
            background.find(_live.EVENT_CHECK, "peek").update(title=self._live_peeks_title(cards + count))
            return
        self._live_peeks = [1, count, 0]
        background.step(_live.EVENT_CHECK, self._live_peeks_title(count), key="peek")

    @_live.quiet()
    def _live_peeks_done(self, results: Any) -> None:
        jobs, cards, problems = self._live_peeks
        jobs = max(0, jobs - 1)
        step = self._live_background().find(_live.EVENT_CHECK, "peek")
        for action_id, (details, _error) in results.items():
            check = self._checks.get(action_id)
            if details is not None and check is not None:
                step.item(check.text, status=_live.STATUS_OK if check.allowed else _live.STATUS_WARN,
                          note=check.reason)
            else:
                problems += 1
                step.item(check.text if check is not None else "not checked (the account is not signed in)",
                          status=_live.STATUS_WARN)
        self._live_peeks = [jobs, cards, problems]
        if jobs:
            return   # another job's events are still being read
        step.done(_live.STATUS_WARN if problems else _live.STATUS_OK,
                  summary=f"{_plural(cards, 'event')} checked")

    @_live.quiet()
    def _live_sign_in(self, alias: str, stage: str, message: str) -> None:
        step = self._live_background().find(_live.ACCOUNT_SIGNIN, f"signin:{alias}")
        if stage == _CONNECT_SIGN_IN:
            step.note("Google's sign-in is open in your browser")
        elif stage == _CONNECT_SIGNED_IN:
            step.done(_live.STATUS_OK, summary="signed in")
        elif stage == _CONNECT_READY:
            step.done(_live.STATUS_OK, summary="was signed in already")
        elif stage == _CONNECT_KEPT:
            step.done(_live.STATUS_BLOCKED, summary=message or "the old sign-in could not be forgotten")
        else:
            step.done(_live.STATUS_FAILED, summary=message or "the sign-in did not finish")

    # ---- Ask Jarvis -------------------------------------------------------------------------

    def _create_ask(self, factory: Callable[..., Any] | None) -> Any:
        """The command bar's controller while [ask] is enabled; None otherwise, or when the planner
        could not be set up (the bar stays hidden and nothing else changes)."""
        if not self.config.ask.enabled:
            return None
        from . import ask_ui

        try:
            planner = (factory or ask_ui.default_planner)(self.config, self._calendars, self._senders,
                                                          self._google_accounts)
        except Exception as exc:  # noqa: BLE001 - the briefing works without Ask
            logger.warning("Could not set up Ask Jarvis (%s)", type(exc).__name__)
            return None
        if self._snapshots is not None and hasattr(planner, "page_snapshots"):
            planner.page_snapshots = self._snapshots   # the pages a research read or cites, pictured in LIVE
        reading = self.window.reading
        controller = ask_ui.AskController(self.config, planner, reading.command_bar, context=self._ask_context,
                                          blocked=self._ask_blocked, calendars=self._calendars, live=self.live,
                                          route_flags=self._route_flags, memory=self._memory_given,
                                          mode_inputs=self._mode_inputs, desktop_request=self._desktop_request,
                                          conversation=self._conversation_turns,
                                          parent=self)
        controller.busyChanged.connect(self._on_ask_busy)
        controller.outcomeReady.connect(self._on_ask_outcome)
        controller.askStarted.connect(self._on_ask_started)
        controller.askCancelled.connect(self._on_ask_cancelled)
        controller.sayWritten.connect(self._on_ask_say)
        controller.askStopping.connect(self._on_ask_stopping)
        controller.chipChanged.connect(self._set_ask_chip)
        controller.mailSignInRequested.connect(self.sign_in_for_mail)
        controller.memoryRequested.connect(self._on_memory_route)
        controller.followupsRequested.connect(self._on_followups_route)
        controller.briefingRequested.connect(self._on_briefing_route)
        reading.command_bar.cancelRequested.connect(self._on_ask_cancel_clicked)   # after the controller's
        reading.set_ask_available(True)
        self._set_ask_chip(*controller.chip())
        return controller

    def _set_ask_chip(self, state: str, tooltip: str) -> None:
        """The header's ``claude`` chip (reading screen only): OK, SIGN IN, LIMIT, OFF or ERR."""
        from .ask.planner import CHIP_SIGN_IN
        from .ask_ui import CHIP_STATUSES

        self.window.set_service(ASK_CHIP, CHIP_STATUSES.get(state, hud.STATUS_OFF), tooltip)
        self.window.header.set_service_visible(ASK_CHIP, self.window.is_reading_view())
        # Spec 16.7: not signed in is Home's error tile; How to fix shows the chip's own help text.
        signed_out = state == CHIP_SIGN_IN
        self.window.reading.set_ask_signed_out(signed_out, tooltip.split(" - ", 1)[-1] if signed_out else "")

    def _ask_context(self) -> tuple[Any, list[str]]:
        """What an Ask may see of the briefing (its pending cards, sections and deadlines; never the
        Ask cards) and the ids of the briefing's cards (an Ask card with one of them is information
        only). GUI thread."""
        from .ask.planner import briefing_context

        page_cards = [action for action in self._actions if action.source == SOURCE_BRIEFING]
        try:
            context = briefing_context(self._briefing, self._pending_page_actions(), self._page_deadlines,
                                       config=self.config, now=self._now())
        except Exception as exc:  # noqa: BLE001 - the Ask goes on with the calendar alone
            logger.warning("Ask: could not prepare the briefing for the request (%s)", type(exc).__name__)
            context = None
        return context, [action.id for action in page_cards]

    def _ask_blocked(self) -> str:
        """Why an Ask may not start now ("" when it may): a Google sign-in is open in the browser
        (the calendar can't be read meanwhile), or a desktop request is being looked up on this PC. While a task runs
        nothing else starts, so the bar stays the task's (D4)."""
        if self.state == STATE_QUITTING:
            return "Jarvis is closing"
        if getattr(getattr(self, "agent", None), "running", False):
            return TASK_RUNNING_TEXT
        if self._signing_in():
            return ASK_SIGN_IN_FIRST
        desktop = getattr(self, "desktop", None)
        if desktop is not None and desktop.busy():
            from .desktop_ui import BUSY_TEXT

            return BUSY_TEXT                # a desktop request is being looked up on this PC: one at a time
        return ""

    def _on_ask_busy(self, busy: bool) -> None:
        """An Ask started (the briefing pauses; the orb shows PLANNING at once; "One moment, sir." only if
        no word of the answer has come ASK_ACK_HOLD_MS after the request: it never delays the reply) or ended."""
        self._ask_busy = bool(busy)
        if not busy:
            self._ack_timer.stop()
        if busy and self.ask is not None and self.ask.running_mode in (MODE_MEETING, MODE_DESKTOP, MODE_CAPTURE, MODE_REVISE):
            # A meeting summary runs in the background, a desktop request on the HUD (its caption says what Jarvis
            # is doing): nothing pauses or is said.
            self._update_reading_controls()
            return
        if busy:
            self._voice_call("owner_acted")   # the Ask holds the briefing now: the voice never resumes it
            if self.state == STATE_READING and self.player.state in (PLAYING, WAITING):
                self.player.pause()
            self._ack_timer.start(ASK_ACK_HOLD_MS)
        self._update_reading_controls()

    def _say_ack(self) -> None:
        """A short acknowledgement while a slow Ask plans (dropped if the answer is there first)."""
        assistant = self.config.assistant
        if not assistant.speak_replies or not self._ask_busy or self.state == STATE_QUITTING:
            return
        self._last_ack = pick_ack(self._last_ack, self._rng)
        self._say(KIND_ACK, with_address(self._last_ack, assistant.address), key=ASK_ACK_KEY)

    def _on_ask_started(self, _seq: int, text: str) -> None:
        """An Ask really started: the owner's words as a YOU entry and Home's YOU echo. Asked from Home
        (the bar is there), Home stays: the thinking line, then the answer as captions, Stop on the bar;
        Live works on behind its Dock dot. [live] auto_open = "window" shows the pop-out; from another
        screen "tab" brings LIVE up (a "web:" request's WEB task as an Ask's), else Home comes up."""
        if self.state == STATE_QUITTING:
            return
        self._ask_t0 = None
        self._look_call("on_ask_started")       # the soft "thinking" if nothing is said within 400 ms
        if self.ask is None or self.ask.running_mode != MODE_MEETING:
            self._end_say_stream()              # a new request: what the last answer was still saying goes
        self._ask_desktop = bool(self.ask is not None and self.ask.running_mode == MODE_DESKTOP)
        if self.ask is not None and self.ask.running_mode in (MODE_MEETING, MODE_DESKTOP, MODE_CAPTURE, MODE_REVISE):
            # A capture's reading (its Capture frame answers), a meeting summary the owner asked for (the start card's tick, or Summarise), or a desktop request on the
            # HUD (its caption answers): no YOU entry, the screen stays where the owner is; LIVE has its steps.
            self._ask_task_id = self.ask.task_id
            return
        self._ask_t0 = time.monotonic()         # "Ask: reply voice started after ..." when his answer's voice starts
        kind = (self.ask.running_kind if self.ask is not None else "") or _live.TASK_ASK
        # A "web:" request is never given to a later Ask as the conversation (ISO-4), nor is its answer.
        self._ask_web_only = kind == _live.TASK_WEB
        self._ask_you_entry = self._you(text, context=not self._ask_web_only)
        self._ask_task_id = self.ask.task_id if self.ask is not None else 0
        self._look_call("on_answer_started", self._ask_task_id, text)   # the new look: its group on the board
        self._mode_auto_opened = 0
        was_live = self.window.reading.current_tab() == hud.TAB_LIVE
        if not self._live_auto_open(kind, self._ask_task_id):
            self.window.reading.set_tab(hud.TAB_JARVIS)
        elif kind in (_live.TASK_PLAN, _live.TASK_PREP) and not was_live:
            # LIVE came up only through this run: its answer brings JARVIS back, unless the owner
            # changes tabs meanwhile (_on_tab_changed forgets it; R33). The owner's own LIVE stays.
            self._mode_auto_opened = self._ask_task_id

    def _on_ask_cancel_clicked(self) -> None:
        """Cancel on the bar: the running Ask's page pictures stop at once (the run itself stops
        within a second; _on_ask_cancelled follows)."""
        ask = self.ask
        task_id = ask.task_id if ask is not None and ask.busy else 0
        if task_id:
            self._snapshots_call("cancel_task", task_id)

    def _end_say_stream(self) -> None:
        """An Ask's say stops here and now: it leaves the band (never another line) and its utterance goes, playing or
        waiting. Nothing it wrote later shows (the controller drops it)."""
        if self._say_stream is None:
            return
        self._say_stream = None
        self._voice_call("stop_key", ASK_SAY_KEY)
        self.window.reading.clear_stream_caption()

    def _on_ask_stopping(self, _seq: int) -> None:
        """Stop (the bar's Cancel, Esc, a Turn off): no acknowledgement and no more words, at once; the run itself ends
        within a second (_on_ask_cancelled follows)."""
        self._ack_timer.stop()
        self._voice_call("cancel_key", ASK_ACK_KEY)
        self._end_say_stream()

    def _on_ask_say(self, seq: int, number: int, text: str, shown: str, complete: bool, mail: bool) -> None:
        """The planner's say as it is written (AskController.sayWritten; never logged). Home's caption shows the words
        (``shown``) as they come; the voice starts with the say's first sentence as soon as that is whole (``_say_head``)
        and says the rest when the say is whole - it does not wait for the cards' lines -, through the same guards as
        the final reply (persona.ask_say_speech: one that claims something was done or repeats a memory note waits for
        the final answer's own words). The final plan stays the source of truth (_converse_ask). A second run's say
        replaces the first's on the band; what the first still has to say and has not started goes."""
        if self.state == STATE_QUITTING:
            return
        stream = self._say_stream
        self._look_call("on_ask_answer")                 # words came: no thinking sound
        if stream is None or stream.seq != seq:
            stream = self._say_stream = _SayStream(seq)
            self._ack_timer.stop()                       # the first words are here: no acknowledgement
            self._voice_call("cancel_key", ASK_ACK_KEY)
        if number != stream.number:
            if stream.early or stream.head:
                self._voice_call("cancel_key", ASK_SAY_KEY)
            stream.number, stream.early, stream.complete = number, "", False
            stream.head, stream.head_tried, stream.rest = "", False, ""
        before, stream.shown = stream.shown, shown
        reading = self.window.reading
        on_screen = self.state == STATE_READING
        if not complete:
            if on_screen:
                reading.stream_caption(shown)
            self._say_head(stream, text, mail)
            return
        assistant = self.config.assistant
        early = (ask_say_speech(text, read_mail=mail, address=assistant.address, notes=self._memory_spoken_guard())
                 if assistant.speak_replies else "")
        if stream.complete and stream.early == early and before == shown:
            return
        if stream.early:                                 # the tool was called again with other words
            self._voice_call("stop_key", ASK_SAY_KEY)
            stream.head = stream.rest = ""
        stream.early, stream.complete = early, True
        if on_screen:
            reading.stream_caption(shown, complete=True, spoken=bool(early))
        words = early
        if stream.head and early.startswith(stream.head):
            words = early[len(stream.head):].strip()     # its first sentence is being said already: only the rest follows
            stream.rest = words
        elif stream.head:                                # the whole say is not what began (or may not be said): the final
            if early:                                    # answer's own words win; none of the rest was ever made
                self._voice_call("stop_key", ASK_SAY_KEY)
                stream.head = ""
        if words and not self._say(KIND_REPLY, words, key=ASK_SAY_KEY) and on_screen:
            reading.stream_caption(shown, complete=True, spoken=False)   # no voice is coming: the muted pace

    def _say_head(self, stream: _SayStream, text: str, mail: bool) -> None:
        """The say is still being written but its first sentence is whole: it is said now, as it would be on its own
        (persona.ask_say_speech's guards: never a claim that something was done, never a memory note repeated), the
        rest following when the say is whole. A say that later fails the guards keeps nothing of the rest: it was never
        started (what the final answer says wins, as ever)."""
        assistant = self.config.assistant
        if stream.head_tried or not assistant.speak_replies or self._voice_silent():
            return
        first = ask_say_first(text, read_mail=mail)
        if not first:
            return
        stream.head_tried = True
        words = ask_say_speech(first, read_mail=mail, address=assistant.address, notes=self._memory_spoken_guard())
        if words and self._say(KIND_REPLY, words, key=ASK_SAY_KEY):
            stream.head = words

    def _on_ask_cancelled(self, _seq: int) -> None:
        self._offer_running = 0
        self._ack_timer.stop()
        self._end_say_stream()
        if self._ask_task_id:
            self._snapshots_call("cancel_task", self._ask_task_id)   # its queued and running pictures stop
        if self.state == STATE_QUITTING:
            return
        if self._revise_asking:
            # A Rewrite's run (Stop, closing the dialog, or Esc in the ask line): no conversation entry; the dialog's
            # row is free again.
            self._revise_asking = False
            run, self._revise_run = self._revise_run, None
            dialog = self._dialog
            if dialog is not None and run is not None and dialog.action_id == run[0] and dialog.is_revising():
                dialog.set_revising(False)
                dialog.show_revise_note(REVISE_STOPPED_NOTE)
            return
        meetings = getattr(self, "meetings", None)
        if meetings is not None and meetings.summary_running():
            meetings.on_summary_cancelled()      # Esc on a meeting summary: Summarise starts it again
            return
        if getattr(self, "_ask_desktop", False):
            self._ask_desktop = False            # a desktop request: the HUD's bar says so; no conversation entry
            return
        self._voice_call("cancel_key", ASK_ACK_KEY)
        self._jarvis(ASK_CANCELLED_ENTRY, tone=hud.TONE_IDLE)

    def _converse_ask(self, outcome: Any) -> None:
        """A finished Ask in the conversation: one JARVIS entry with the whole answer (the planner's
        say and question and Jarvis's own note; the bar above keeps its short preview) or the whole
        reason nothing was proposed; then what Jarvis says about it ([assistant] speak_replies)."""
        from .ask_ui import _SOFT_KINDS, AskController

        assistant = self.config.assistant
        if outcome.ok and getattr(outcome, "research", None) is not None:
            self._converse_research(outcome)
            return
        if outcome.ok and getattr(outcome, "local", None) is not None:
            self._converse_local(outcome)
            return
        if outcome.ok:
            decidable = sum(1 for card in outcome.cards if not card.error)
            sub = [f"{_plural(decidable, 'proposal')} under NEEDS YOUR OK" if decidable else "no proposals"]
            if getattr(outcome, "agent_task", ""):
                sub = ["a task: Live has its steps"]
            if outcome.runs:
                sub.append(f"{outcome.duration_ms / 1000:.1f} s")
            question_only = bool(outcome.question) and not outcome.cards
            task_id = self._ask_task_id
            link = (SEE_STEPS_TEXT, f"live:{task_id}") if self.live.enabled and task_id else ("", "")
            self._jarvis(AskController._answer(outcome), tone=hud.TONE_WARN if question_only else hud.TONE_DONE,
                         sub=f" {DOT} ".join(sub), link=link)
            stream = self._say_stream if self._say_stream is not None and self._say_stream.number == outcome.runs else None
            if assistant.speak_replies:
                notes = self._memory_spoken_guard()
                early = stream.early if stream is not None else ""
                rest = ask_reply_rest(outcome, early, assistant.address, notes=notes) if early else None
                if rest is not None:   # it was said as it was written: only its question is left
                    self._say_rest(early, rest)
                    return
                spoken = ask_reply_note_speech(outcome, assistant.address, notes=notes)
                if spoken:
                    logger.info("Ask reply not spoken as written (it repeats a memory note)")
                else:
                    reply = ask_reply_speech(outcome, assistant.address)
                    if reply.guarded:
                        logger.info("Ask reply not spoken as written (it claimed something was done)")
                    spoken = reply.text
                self._correct_say(stream, spoken)
                self._say(KIND_REPLY, spoken, key=TASK_SAY_KEY if getattr(outcome, "agent_task", "") else "")
            elif stream is not None and stream.shown != ask_final_shown(outcome):
                self.window.reading.correct_caption(ask_final_shown(outcome), spoken=False)
            return
        if outcome.kind in ("empty", "busy"):
            return
        if outcome.kind == "cancelled":
            self._on_ask_cancelled(0)
            return
        self._jarvis(outcome.message or "Ask failed; nothing was proposed.",
                     tone=hud.TONE_WARN if outcome.kind in _SOFT_KINDS else hud.TONE_ERROR)
        spoken = ask_failure_speech(outcome.kind, assistant.address) if assistant.speak_replies else ""
        self._say_failed(spoken or outcome.message or "Ask failed; nothing was proposed.", bool(spoken))
        if spoken:
            self._say(KIND_REPLY, spoken)
        else:
            self._voice_call("cancel_key", ASK_ACK_KEY)

    def _say_rest(self, early: str, rest: str) -> None:
        """The final answer is what was written: only its question is left to say. With no voice the band shows it
        after the say, with the say's own line kept."""
        if not rest:
            return
        if self._voice_silent() and self.state == STATE_READING:
            self.window.reading.say_caption(f"{early} {rest}", spoken=False)
            if self._focus_quiet():
                self._hold_for_focus(KIND_REPLY, rest, "")   # the say is held already (under its key)
        else:
            self._say(KIND_REPLY, rest, key=ASK_SAY_KEY)

    def _correct_say(self, stream: _SayStream | None, spoken: str) -> None:
        """The final answer is not what was written: what was being said of it goes and the band says the final words at
        once (their voice takes them over from there)."""
        if stream is None or not (stream.shown or stream.early):
            return
        self._voice_call("stop_key", ASK_SAY_KEY)
        if self.state == STATE_READING:
            self.window.reading.correct_caption(spoken, spoken=not self._voice_silent())

    def _say_failed(self, words: str, spoken: bool) -> None:
        """The run failed after its words were out: they go, and the band says so in coral (the bar's status line and
        the conversation entry say why, as always)."""
        stream = self._say_stream
        if stream is None or not (stream.shown or stream.early):
            return
        self._say_stream = None
        self._voice_call("stop_key", ASK_SAY_KEY)
        if self.state == STATE_READING:
            self.window.reading.correct_caption(words, alert=True, spoken=spoken and not self._voice_silent())

    def _converse_local(self, outcome: Any) -> None:
        """An answer made on this PC by the simpler model (local_llm): one JARVIS entry, its label first ("Answered on
        this PC by a simpler model (why)") and the sub line saying so again, never a card; then Jarvis says the answer
        (through the same guards as an Ask's, after a short line that says where it came from). Words Claude had
        already begun to say before its run failed go first. The answer never reaches a later Ask's conversation (a
        simpler model's words are not Claude's context)."""
        from . import local_llm
        from .ask_ui import AskController

        assistant = self.config.assistant
        stream, self._say_stream = self._say_stream, None
        sub = [local_llm.SUB_WORDS, f"{outcome.duration_ms / 1000:.1f} s"]
        task_id = self._ask_task_id
        link = (SEE_STEPS_TEXT, f"live:{task_id}") if self.live.enabled and task_id else ("", "")
        self._jarvis(AskController._answer(outcome), tone=hud.TONE_DONE, sub=f" {DOT} ".join(sub), link=link,
                     context=False)
        if not assistant.speak_replies:
            return
        reply = ask_reply_speech(outcome, assistant.address)
        if reply.guarded:
            logger.info("Answer on this PC not spoken as written (it claimed something was done)")
        spoken = " ".join(part for part in (with_address(LOCAL_SPOKEN_LEAD, assistant.address), reply.text) if part)
        self._correct_say(stream, spoken)
        self._say(KIND_REPLY, spoken)

    def _converse_research(self, outcome: Any) -> None:
        """A web research's answer in the conversation: one JARVIS entry with the answer and its
        numbered sources (each with its site; what was left out and why), a sub line of counts and
        "See every step"; then Jarvis says the answer without its [n] marks, that the sources are on
        screen and how many suggestions wait for the OK (persona.research_reply_speech)."""
        from .ask.research_validate import cards_words, entry_text, steps_words
        from .ask.research_validate import notes as research_notes
        from .ask_ui import research_proposals

        assistant = self.config.assistant
        self._say_stream = None     # run 1's words said it would look it up: they stand
        report = outcome.research
        text = entry_text(report)
        # Jarvis's own notes the entry does not already show (a thread the planner could not read,
        # Claude Code refusing its web tools); the left-out lines are in the entry itself.
        shown = {note for note in research_notes(report) if "left out" in note}
        extra = [note for note in (outcome.message or "").split("; ") if note and note not in shown]
        for note in extra:
            note = note[:1].upper() + note[1:]
            text += "\n" + (note if note.endswith((".", "!", "?", ")")) else note + ".")
        proposals = research_proposals(outcome)
        cards = cards_words(len(report.sources), proposals)
        sub = ["web research", f"{cards} under NEEDS YOUR OK" if report.sources or proposals else cards]
        if outcome.runs:
            sub.append(f"{outcome.duration_ms / 1000:.1f} s")
        sub.append(steps_words(report))
        task_id = self._ask_task_id
        link = (SEE_STEPS_TEXT, f"live:{task_id}") if self.live.enabled and task_id else ("", "")
        # Nothing the web research found ever reaches a later Ask (ISO-4, both ways: web text must not get to the
        # planner, which reads mail and the calendar): its answer stays out of the conversation Ask is given, always.
        # A "web:" request stays out too. A request the planner handed over is the owner's own words in his own
        # conversation (his "yes" and follow-ups refer to it), so that YOU entry stays context for the next Ask.
        if self._ask_you_entry and getattr(self, "_ask_web_only", False):
            self.window.reading.conversation.update(self._ask_you_entry, context=False)
        self._jarvis(text, tone=hud.TONE_DONE, sub=f" {DOT} ".join(sub), link=link, context=False)
        if assistant.speak_replies:
            reply = research_reply_speech(report.answer, sources=len(report.sources), cards=proposals,
                                          address=assistant.address)
            if reply.guarded:
                logger.info("Web research answer not spoken as written (it claimed something was done)")
            self._say(KIND_REPLY, reply.text)

    def _on_ask_outcome(self, outcome: Any) -> None:
        """A finished Ask: its cards go under ASK (above the briefing's; a hold on another card goes
        on), the conversation gets the whole answer (and Jarvis says it), and ACTIVITY
        gets one row of counts (never the request or the answer)."""
        if self.state == STATE_QUITTING:
            return
        self._look_call("on_ask_answer")                 # the answer came: no thinking sound
        self._remember_ask_read(outcome)
        self._note_doc_tables(outcome)                   # [docs]: the board's tables a document run may be given
        if getattr(outcome, "mode", "") == MODE_DOC:
            self._on_doc_outcome(outcome)
            return
        if getattr(outcome, "mode", "") == MODE_PLAN:
            self._offer_running = 0
            self._on_plan_outcome(outcome)
            return
        if getattr(outcome, "mode", "") == MODE_PREP:
            self._on_prep_outcome(outcome)
            self._offer_outcome(outcome)
            return
        if getattr(outcome, "mode", "") == MODE_NUDGE:
            self._on_nudge_outcome(outcome)
            return
        if getattr(outcome, "mode", "") == MODE_MEETING:
            self._on_meeting_outcome(outcome)
            return
        if getattr(outcome, "mode", "") == MODE_DESKTOP:
            self._on_desktop_outcome(outcome)
            return
        if getattr(outcome, "mode", "") == MODE_CAPTURE:
            if getattr(self, "capture", None) is not None:
                self.capture.on_outcome(outcome)
            return
        if getattr(outcome, "mode", "") == MODE_REVISE:
            self._on_revise_outcome(outcome)
            return
        self._offer_running = 0
        if outcome.ok and getattr(outcome, "agent_task", "") and self._task_cant_start(outcome):
            return
        self._converse_ask(outcome)
        if outcome.ok and getattr(outcome, "agent_task", ""):
            self._activity(hud.TAG_ASK, "Handed to a task", f"{outcome.duration_ms / 1000:.1f} s")
            self._start_agent(outcome.agent_task)
            return
        if outcome.ok and getattr(outcome, "doc_job", "") and getattr(self, "docs", None) is not None:
            # The owner's own words go to one document run (the name only finds the item, or names a new one).
            self._activity(hud.TAG_ASK, "Handed to a document" if outcome.doc_job == "doc" else "Handed to a sheet",
                           f"{outcome.duration_ms / 1000:.1f} s")
            self.docs.from_words(outcome.doc_job, getattr(outcome, "doc_name", ""), getattr(outcome, "doc_words", ""))
            return
        if outcome.ok and getattr(outcome, "standing_job", "") and getattr(self, "standing", None) is not None:
            self._activity(hud.TAG_ASK, "Handed to the standing setup", f"{outcome.duration_ms / 1000:.1f} s")
            self.standing.setup_from_words(outcome.standing_job, getattr(outcome, "standing_words", ""))
            return
        if outcome.ok and getattr(outcome, "suggestion", ""):
            self._offer_memory_suggestion(outcome.suggestion)
        report = getattr(outcome, "research", None) if outcome.ok else None
        local = getattr(outcome, "local", None) if outcome.ok else None
        if local is not None:
            # Answered on this PC: counts and times only (never the question or the answer); never a card.
            self._activity(hud.TAG_ASK, "Answered on this PC (simpler model)",
                           f" {DOT} ".join([f"{outcome.duration_ms / 1000:.1f} s",
                                            _plural(local.output_tokens, "token")]))
        elif report is not None:
            # Web research: counts only (never the question, the answer, a title or a site).
            from .ask.research_validate import cards_words, steps_words
            from .ask_ui import research_proposals

            self._take_ask_cards(list(outcome.cards))
            message = "Web research: " + cards_words(len(report.sources), research_proposals(outcome))
            sub = [f"{outcome.duration_ms / 1000:.1f} s", _plural(outcome.runs, "run"), steps_words(report)]
            self._activity(hud.TAG_ASK, message, f" {DOT} ".join(sub))
            logger.info("Ask: %d card(s) shown under ASK (%d not doable)", len(outcome.cards), outcome.refused)
        elif outcome.ok:
            self._take_ask_cards(list(outcome.cards))
            decidable = sum(1 for card in outcome.cards if not card.error)
            if decidable:
                message = _plural(decidable, "proposal")
            else:
                message = "A question back" if outcome.question and not outcome.cards else "No proposals"
            if outcome.refused:
                message += f", {outcome.refused} not doable"
            sub = [f"{outcome.duration_ms / 1000:.1f} s", _plural(outcome.runs, "planner run")]
            if outcome.mail.threads:
                sub.append(f"read {_plural(outcome.mail.threads, 'mail thread')}")
            self._activity(hud.TAG_ASK, message, f" {DOT} ".join(sub))
            logger.info("Ask: %d card(s) shown under ASK (%d not doable)", len(outcome.cards), outcome.refused)
        elif outcome.kind not in ("empty", "busy"):
            self._activity(hud.TAG_STOP, "Ask: nothing was proposed", _short(outcome.message or outcome.kind))
        self._refresh_actions_ui()
        self._look_call("on_ask_outcome", outcome, self._ask_task_id)    # the new look: its frames on the board

    # ---- the day plan (the productivity bundle) ----------------------------------------------

    def _plan_on(self) -> bool:
        """"plan my day" is a shortcut: the bundle is on (and Ask, since the bar exists)."""
        productivity = getattr(self.config, "productivity", None)
        return self.ask is not None and bool(getattr(productivity, "enabled", False))

    def _mode_inputs(self) -> ModeInputs:
        """What a planner mode run is handed (GUI thread, memory only): the pending Todo cards of both
        sources (with the day a created plan block serves each, R28; the run leaves those out for that
        day), DEADLINES as shown, [agenda] evening_from_hour. No Google call here."""
        pending = [action for action in self._pending_actions() if action.kind == TODO]
        from .ask.planner import deadline_lines

        counts, participants = None, {}
        controller = getattr(self, "productivity", None)
        if controller is not None:
            try:   # the follow-up list: two counts for a plan, the participants index for prep (memory)
                counts, participants = controller.followup_counts(), controller.participants()
            except Exception as exc:  # noqa: BLE001 - the run goes on without them
                logger.warning("Follow-ups: the counts could not be read (%s)", type(exc).__name__)
        return ModeInputs(todos=todo_facts(pending, planned=self._planned_todos),
                          deadlines=tuple(deadline_lines(self._merged_deadlines)), followup_counts=counts,
                          participants=participants, evening_from_hour=int(self.config.agenda.evening_from_hour))

    def _on_plan_outcome(self, outcome: Any) -> None:
        """A finished day plan: the entry (the blocks, the planner's say, or why there was no run),
        what Jarvis says (counts and times only), the blocks under ASK replacing only the earlier
        plan cards of the same hours (R39), one ACTIVITY row of counts."""
        self._converse_plan(outcome)
        if outcome.ok and getattr(outcome, "suggestion", ""):
            self._offer_memory_suggestion(outcome.suggestion)
        if outcome.ok and outcome.note_kind:
            self._activity(hud.TAG_ASK, f"Plan: no run ({plan_no_run_words(outcome.note_kind)})", "no planner run")
        elif outcome.ok:
            valid = sum(1 for card in outcome.cards if not card.error)
            # Only a plan with a block to approve replaces the earlier blocks of its hours: a question
            # back, or every block refused, keeps them (R39).
            self._take_ask_cards(list(outcome.cards), replace_mode=MODE_PLAN if valid else "",
                                 window=outcome.window if valid else None)
            if valid:
                self._record_planned(outcome)   # the plan offer of that day retires (3.2 step 9, R29)
                message = f"Plan: {_plural(valid, 'block')} proposed"
            else:
                message = "Plan: a question back" if outcome.question else "Plan: no block proposed"
            if outcome.refused:
                message += f" ({outcome.refused} refused)"
            sub = [f"{outcome.duration_ms / 1000:.1f} s", _plural(outcome.runs, "planner run")]
            self._activity(hud.TAG_ASK, message, f" {DOT} ".join(sub))
            logger.info("Plan: %d card(s) shown under ASK (%d refused)", len(outcome.cards), outcome.refused)
        elif outcome.kind not in ("empty", "busy"):
            self._activity(hud.TAG_STOP, "Plan: nothing was proposed", _short(outcome.message or outcome.kind))
        self._refresh_actions_ui()
        self._look_call("on_ask_outcome", outcome, self._ask_task_id)    # the new look: the plan's day on the board

    def _converse_plan(self, outcome: Any) -> None:
        assistant = self.config.assistant
        if not outcome.ok:
            self._converse_ask(outcome)   # the same failure entry and words as an Ask's
            self._plan_gives_way()
            return
        address = assistant.address
        window = outcome.window
        label = getattr(window, "label", "today")
        task_id = self._ask_task_id
        if outcome.note_kind:
            self._jarvis(outcome.message, tone=hud.TONE_WARN, sub="no planner run")
            self._plan_gives_way()
            spoken = plan_no_run_speech(outcome.note_kind, address, label) if assistant.speak_replies else ""
            if spoken:
                self._say(KIND_REPLY, spoken)
            else:
                self._voice_call("cancel_key", ASK_ACK_KEY)
            return
        hour24 = self.config.display.hour24
        valid = [card for card in outcome.cards if not card.error]
        text = plan_answer_text([block_line(card, hour24) for card in valid], outcome.say, outcome.question,
                                address, label=label, late=bool(getattr(window, "switched", False)),
                                refused=outcome.refused)
        note = (outcome.message or "").strip()
        if note:
            note = note[:1].upper() + note[1:]
            text += "\n" + (note if note.endswith((".", "!", "?", ")")) else note + ".")
        sub = [_plural(len(valid), "block") if valid else "no block", _plural(outcome.runs, "planner run"),
               f"{outcome.duration_ms / 1000:.1f} s"]
        link = (SEE_STEPS_TEXT, f"live:{task_id}") if self.live.enabled and task_id else ("", "")
        entry = self._jarvis(text, tone=hud.TONE_DONE if valid else hud.TONE_WARN, sub=f" {DOT} ".join(sub),
                             link=link)
        self._plan_gives_way()
        if valid:
            # Home's plan moment (HOLOGRAM_SPEC 16.4): the timeline with each block's Add block; the list
            # is in the Transcript too, and the cyan chip opens the plan again.
            starts = [card.start for card in valid if card.start is not None]
            caption = plan_result_speech(len(valid), min(starts) if starts else None, label, address)
            reading = self.window.reading
            reading.show_plan(self._plan_info(outcome, valid, caption, link[1]), hour24=hour24)
            reading.set_answer_chip(HOME_PLAN_CHIP, entry, MOMENT_PLAN)
        if not assistant.speak_replies:
            return
        if valid:
            first = min(card.start for card in valid if card.start is not None)
            spoken = plan_result_speech(len(valid), first, label, address)
        elif outcome.question:
            spoken = plan_question_speech(address)
        else:
            spoken = plan_result_speech(0, None, label, address)
        self._say(KIND_REPLY, spoken)   # built here from counts and times: never a title or the planner's say

    def _plan_info(self, outcome: Any, valid: Sequence[ProposedAction], caption: str,
                   steps_link: str) -> plan_view.PlanInfo:
        """What Home's plan moment shows (memory only): the blocks (their cards' ids, times, titles and the
        to-dos they serve), the day's events as last read for TODAY, the day's DUE items, now (on today's
        plan), the spoken sentence as the caption and See every step's link. Never a technical readout."""
        hour24 = self.config.display.hour24
        window = getattr(outcome, "window", None)
        now_wall = self._plan_now_wall()
        day = getattr(window, "day", None) or now_wall.date()
        zone = getattr(window, "zone", "") or self._plan_zone()

        def wall(moment: datetime) -> datetime:
            if moment.utcoffset() is None:
                return moment
            return wall_in_zone(moment, zone) if zone else moment.astimezone().replace(tzinfo=None)

        titles = {action.id: action.title for action in self._actions}
        blocks = []
        for card in valid:
            if card.start is None or card.end is None:
                continue
            start, end = card.start.replace(tzinfo=None), card.end.replace(tzinfo=None)
            served = titles.get(card.serves, "") if card.serves else ""
            blocks.append(plan_view.PlanBlock(card.id, start, end, hours_text(start, end, hour24), card.title,
                                              f"For: {served}" if served else ""))
        events = []
        for event in self._agenda_events or ():
            if event.all_day or event.start is None or event.end is None:
                continue
            start, end = wall(event.start), wall(event.end)
            if start.date() == day:
                events.append(plan_view.PlanEvent(start, end, hours_text(start, end, hour24),
                                                  event.title or "(No title)"))
        due = []
        for item in self._merged_deadlines:
            item_day = wall(item.due).date() if isinstance(item.due, datetime) else item.due
            if item_day != day:
                continue
            text, _urgency = due_label(item.due, self._now())
            if day == now_wall.date():
                word = "DUE TONIGHT" if text.startswith("TONIGHT") else "DUE TODAY"
            else:
                word = "DUE TOMORROW" if day == now_wall.date() + timedelta(days=1) else f"DUE {day:%a}".upper()
            due.append((word, item.title))
        name = "TODAY" if day == now_wall.date() else "TOMORROW" if day == now_wall.date() + timedelta(days=1) \
            else f"{day:%A}".upper()
        return plan_view.PlanInfo(f"{name} {DOT} {day:%a} {day.day} {day:%b}".upper(), tuple(blocks), tuple(events),
                                  tuple(due), now_wall if day == now_wall.date() else None, caption, steps_link)

    def _plan_gives_way(self) -> None:
        """LIVE became current only through this plan or brief run's own auto-open and the owner has not
        changed tabs since: JARVIS comes back with the answer in view (R33)."""
        reading = self.window.reading
        if self._mode_auto_opened and self._mode_auto_opened == self._ask_task_id \
                and reading.current_tab() == hud.TAB_LIVE:
            reading.set_tab(hud.TAB_JARVIS)
            reading.conversation.scroll_to_newest()
        self._mode_auto_opened = 0

    # ---- the meeting brief (the productivity bundle) -------------------------------------------

    def _prep_on(self) -> bool:
        """"prep me" is a shortcut: the bundle is on, with Ask (the bar exists) and [calendar] on."""
        productivity = getattr(self.config, "productivity", None)
        return (self.ask is not None and bool(getattr(productivity, "enabled", False))
                and bool(getattr(self.config.calendar, "enabled", False)))

    def _on_prep_outcome(self, outcome: Any) -> None:
        """A finished meeting brief: the brief entry (or the choices, or why there is none), what
        Jarvis says (the meeting's time only), its Reply cards under ASK, one ACTIVITY row of counts."""
        self._converse_prep(outcome)
        brief = getattr(outcome, "brief", None)
        if outcome.ok and brief is not None:
            self._take_ask_cards(list(outcome.cards))
            if outcome.note_kind:
                message = "Prep: brief without a planner run"
                sub = [prep_no_run_words(outcome.note_kind)]
            else:
                message = f"Prep: brief ready ({_plural(outcome.mail.threads, 'thread')} read)"
                sub = [f"{outcome.duration_ms / 1000:.1f} s", _plural(outcome.runs, "planner run")]
            replies = sum(1 for card in outcome.cards if not card.error)
            if replies:
                message += f", {_plural(replies, 'reply')}"
            if outcome.refused:
                message += f" ({outcome.refused} refused)"
            self._activity(hud.TAG_ASK, message, f" {DOT} ".join(sub))
            logger.info("Prep: %d card(s) shown under ASK (%d refused)", len(outcome.cards), outcome.refused)
        elif outcome.ok:
            self._activity(hud.TAG_ASK, f"Prep: no run ({prep_no_run_words(outcome.note_kind)})", "no planner run")
        elif outcome.kind not in ("empty", "busy"):
            self._activity(hud.TAG_STOP, "Prep: nothing was proposed", _short(outcome.message or outcome.kind))
        self._refresh_actions_ui()

    def _converse_prep(self, outcome: Any) -> None:
        """The brief in JARVIS (prep.brief_text: shown only, never logged or spoken), with "See every
        step"; the choices, each with "Prep this one"; or why there is no brief. LIVE opened by this
        run gives way to JARVIS (R33); then the spoken sentence, which says where the brief is."""
        from .ask.prep import brief_text

        assistant = self.config.assistant
        address = assistant.address
        if not outcome.ok:
            self._converse_ask(outcome)   # the same failure entry and words as an Ask's
            self._plan_gives_way()
            return
        brief = getattr(outcome, "brief", None)
        if brief is None and outcome.note_kind == "choices" and outcome.choices:
            self._prep_choice_entries(outcome)
            self._plan_gives_way()
            self._prep_say(prep_no_run_speech("choices", address, choices=len(outcome.choices)))
            return
        if brief is None:
            self._jarvis(outcome.message, tone=hud.TONE_WARN, sub="no planner run")
            self._plan_gives_way()
            self._prep_say(outcome.message)   # Jarvis's own fixed words (persona.prep_no_run_text): no title
            return
        hour24 = self.config.display.hour24
        text = brief_text(brief, hour24)
        if not outcome.note_kind:
            for note in (part for part in (outcome.message or "").split("; ") if part):
                note = note[:1].upper() + note[1:]
                text += "\n" + (note if note.endswith((".", "!", "?", ")")) else note + ".")
        sub = ["prep brief"]
        if outcome.note_kind:
            sub.append("no planner run")
        else:
            sub += [f"{_plural(outcome.mail.threads, 'thread')} read", _plural(outcome.runs, "planner run"),
                    f"{outcome.duration_ms / 1000:.1f} s"]
        if brief.dropped:
            sub.append(f"{_plural(brief.dropped, 'item')} left out")
        task_id = self._ask_task_id
        link = (SEE_STEPS_TEXT, f"live:{task_id}") if self.live.enabled and task_id else ("", "")
        entry = self._jarvis(text, tone=hud.TONE_DONE, sub=f" {DOT} ".join(sub), link=link)
        reading = self.window.reading
        # Home's brief moment (HOLOGRAM_SPEC 16.5): the brief panel with its reply cards under it; the brief
        # is in the Transcript too, and the cyan chip opens it again.
        nudges = self._brief_nudge_entries(brief)
        reading.show_brief(self._brief_info(brief, outcome, link[1], nudges))
        self._plan_gives_way()
        reading.set_answer_chip(HOME_BRIEF_CHIP, entry, MOMENT_BRIEF)
        in_jarvis = reading.current_tab() == hud.TAB_JARVIS or self.window.isMinimized() or self._hud_active()
        self._prep_say(prep_result_speech(brief.start, address, in_jarvis_tab=in_jarvis, day=brief.day))

    def _brief_info(self, brief: Any, outcome: Any, steps_link: str,
                    nudges: Sequence[tuple[str, str]] = ()) -> brief_view.BriefInfo:
        """What Home's brief moment shows (memory only: never logged or spoken): the brief's own parts, the
        follow-up nudges with their Draft a nudge links (the Transcript's own), the valid reply cards' ids
        (they show under it) and See every step's link."""
        from .ask.prep import WAITING_WORDS

        threads = []
        for who, label, summary, waiting in brief.threads:
            text = f"{who} - {label}" if who else label
            if summary:
                text += f": {summary.rstrip('.')}."
                tail = WAITING_WORDS.get(waiting, "")
                if tail:
                    text += f" {tail}"
            threads.append(text)
        notes = [brief.note] if brief.note else []
        if not outcome.note_kind:
            notes += [part for part in (outcome.message or "").split("; ") if part]
        note = " ".join((part[:1].upper() + part[1:]).rstrip(".") + "." for part in notes)
        cards = tuple(card.id for card in outcome.cards if not card.error)
        return brief_view.BriefInfo(brief.title or "(No title)", brief.when(self.config.display.hour24), brief.alias,
                                    brief_view.people_of(brief.who, brief.threads, brief.missing), tuple(threads),
                                    tuple(brief.open), tuple(brief.points), tuple(brief.notes), note, cards,
                                    steps_link, tuple(nudges))

    def _prep_say(self, spoken: str) -> None:
        """Say a brief's sentence ([assistant] speak_replies; built here from its time only)."""
        if spoken and self.config.assistant.speak_replies:
            self._say(KIND_REPLY, spoken)
        else:
            self._voice_call("cancel_key", ASK_ACK_KEY)

    def _prep_choice_entries(self, outcome: Any) -> None:
        """"Which meeting shall I prepare, sir? ...", then one entry per meeting with "Prep this one"
        (the link maps, in memory only, to the meeting's account, calendar and id)."""
        hour24 = self.config.display.hour24
        conversation = self.window.reading.conversation
        lead = self._jarvis(outcome.message or prep_choices_text(len(outcome.choices), self.config.assistant.address),
                            tone=hud.TONE_WARN, sub="no planner run")
        made: list[tuple[int, Any, str]] = []
        entries: list[int] = []
        for choice in outcome.choices:
            self._prep_choice_seq += 1
            number = self._prep_choice_seq
            text = prep_choice_text(choice.title, choice.start, choice.ref.alias, day=choice.day, hour24=hour24)
            entries.append(self._jarvis(text, tone=hud.TONE_IDLE,
                                        link=(PREP_THIS_ONE_TEXT, f"{PREP_CHOICE_LINK}{number}")))
            made.append((number, choice.ref, f"{PREP_THIS_ONE_TEXT}: {text}"))
        for number, ref, words in made:
            self._prep_choices[number] = (ref, words, tuple(entries))
        while len(self._prep_choices) > 30:   # memory only: the oldest group goes, whole, links included
            gone = self._prep_choices[next(iter(self._prep_choices))][2]
            for key in [key for key, value in self._prep_choices.items() if value[2] == gone]:
                self._prep_choices.pop(key)
            for entry in gone:
                conversation.update(entry, link_text="", link_id="")
        conversation.follow_from(lead)   # the question first, then the choices (never a bare link on top)

    def _prep_choice_link(self, number_text: str) -> None:
        """"Prep this one": a brief of that meeting (a click-started run: the bar's text stays, R23 - the
        typed words that led to these choices left it when that request started). A gone link does
        nothing; a click while busy is refused and the link stays."""
        try:
            number = int(number_text)
        except ValueError:
            return
        found = self._prep_choices.get(number)
        if found is None or self.ask is None or self.state == STATE_QUITTING:
            logger.info("Prep: a choice link that is gone")
            return
        ref, words, entries = found
        started = self.ask.submit_mode(ModeRequest(MODE_PREP, ORIGIN_CHOICE, event=ref), words)
        if not started:
            return
        conversation = self.window.reading.conversation
        for gone in [key for key, value in self._prep_choices.items() if value[2] == entries]:
            self._prep_choices.pop(gone, None)
        for entry in entries:
            conversation.update(entry, link_text="", link_id="")

    def _refresh_ask(self) -> None:
        """A Google sign-in changed: which accounts' mail Ask may read (never Claude Code's checks)."""
        if self.ask is not None:
            self.ask.refresh(full=False)

    def sign_in_for_mail(self, alias: str) -> None:
        """The command bar's "Allow <alias> mail": that account's Google sign-in once more, asking
        for every feature's permission (reading email included), only on this click. Never while
        an Ask runs: the sign-in holds the account's calendar for the whole browser flow, and the
        Ask would wait on it (the bar hides the link meanwhile; this is the second guard)."""
        if self.state == STATE_QUITTING or alias not in self._calendars:
            return
        if self.ask is not None and self.ask.busy:
            logger.info("Ask: the mail sign-in waits for the running Ask")
            self._flash_note(ASK_MAIL_WAIT)
            return
        if self._signing_in() or self._send_hold is not None or self._jobs:
            self.window.reading.command_bar.set_status(ASK_MAIL_BUSY, hud.TONE_WARN)
            return
        if self._start_calendar() is None:
            return
        logger.info("Google sign-in again for the %s account, so Ask may read its mail", logged_alias(alias))
        self._start_sign_in(alias, force=True)

    def open_ask(self) -> None:
        """``--ask``, or an activation with "ask": true: the assistant screen with the command bar
        focused (open_assistant; with [ask] off the status says so)."""
        self.open_assistant(ask_requested=True)

    def open_assistant(self, *, focus_bar: bool = True, ask_requested: bool = False) -> None:
        """An OPEN launch: the assistant screen in front, the JARVIS tab when it was not showing,
        the command bar focused. The briefing does not start playing and no scheduled slot is
        settled (Play does both); a reading in progress just comes forward. The greeting and the
        announcement are the caller's (start, handle_activation)."""
        if self.state == STATE_QUITTING:
            return
        if ask_requested:
            logger.info("Opening Ask Jarvis (%s)", "on" if self.ask is not None else "off")
        else:
            logger.info("Opening the assistant screen")
        if self.state != STATE_READING:
            self.enter_reading(autoplay=False, settle=False)
        force_foreground(self.window)
        if self.ask is not None and focus_bar:
            self.window.reading.command_bar.focus_input()
        elif self.ask is None and ask_requested:
            from .ask.planner import DISABLED_MESSAGE

            self._flash_note(DISABLED_MESSAGE)

    # ---- Jarvis on your desktop ([desktop]) -------------------------------------------------------------

    def _init_desktop(self, factory: Callable[[Any], Any] | None = None) -> None:
        """[desktop] on: the Dock's Desktop with the HUD key's "<key> switches" line (none while [hotkey] is off: no
        key can be registered then), the Find list's Desktop, Settings > Desktop (its values read only, "Your OK" -
        Turned on or Not turned on yet - and Turn off once it is on: desktop_view.DesktopSettingsPanel) and the HUD
        (``desktop``: desktop_ui.DesktopController; the Dock's Desktop and the Find list's go onto it - before the
        owner's Turn on, the first-run "Jarvis on your desktop" card shows instead: ``_show_desktop_consent``). Off:
        ``desktop`` is None - no Desktop surface, no HUD window, no hook, no card. With the HUD, the application's
        aboutToQuit is heard (``_on_about_to_quit``: Windows ending the session while on the HUD)."""
        from .desktop_view import DesktopSettingsPanel

        self.desktop: Any = None
        self._focus_toast: tuple[str, str, str] | None = None     # P2.5: the newest toast focus mode held
        self._focus_speech: list[tuple[str, str, str]] = []       # ... and what Jarvis would have said (memory only)
        desktop = getattr(self.config, "desktop", None)
        if not getattr(desktop, "enabled", False):
            return
        reading = self.window.reading
        hud_key = settings_view.effective_hud_key(self.config)
        reading.set_desktop_available(True, describe_combo(hud_key) if hud_key else "")
        self._desktop_settings = DesktopSettingsPanel()
        self._desktop_settings.turnOffClicked.connect(self._on_desktop_turn_off)
        reading.settings_page.add_group(settings_view.DESKTOP_GROUP, settings_view.DESKTOP_TITLE,
                                        note=settings_view.DESKTOP_NOTE, how=settings_view.DESKTOP_HOW,
                                        rows=lambda: settings_view.desktop_rows(
                                            self.config, turned_on=self._desktop_turned_on(),
                                            current=self._desktop_ok_current(), tasks=not self._task_update_due()),
                                        extra=self._desktop_settings)
        self.desktop = self._create_desktop(factory)
        if self.desktop is not None:
            self._add_desktop_waiting_row()
        self._sync_desktop_settings()
        app = QCoreApplication.instance()
        if self.desktop is not None and app is not None:
            app.aboutToQuit.connect(self._on_about_to_quit)

    def _create_desktop(self, factory: Callable[[Any], Any] | None) -> Any:
        """desktop_ui.DesktopController over the HUD's windows (``factory(config)``, else hud_overlay.create): the
        chips go back to Briefing, Approvals and Meetings, the meetings pill (made when a recording starts) and the
        toast (made at its first post) are handed to it, and leaving it comes forward only on the owner's click."""
        from . import desktop_ui, hud_overlay

        overlay = (factory or hud_overlay.create)(self.config)
        if overlay is None:
            logger.warning("Desktop: no HUD windows could be made; Desktop does nothing")
            return None
        controller = desktop_ui.DesktopController(
            self.config, self.window, overlay,
            chip_screens={hud_overlay.CHIP_BRIEFING: SCREEN_BRIEFING, hud_overlay.CHIP_APPROVALS: SCREEN_APPROVALS,
                          hud_overlay.CHIP_REC: SCREEN_MEETINGS, hud_overlay.CHIP_BOARD: SCREEN_HOME},
            home_screen=SCREEN_HOME, may_enter=self._may_enter_hud, bring_forward=bring_forward_on_click,
            address=self.config.assistant.address, live=self.live,
            backend_factory=getattr(self, "_desktop_backend", None), consent_store=self._prefs_store,
            window_api=getattr(self, "_desktop_window_api", None), click_guard=self._desktop_click_guard,
            timers=self._shared_timer_book(), parent=self)
        controller.chime_quiet = self._call_quiet            # quiet during calls: a timer's end sound
        controller.hudChanged.connect(self._on_hud_changed)
        controller.hudLeaving.connect(lambda: self.blocks.put_away("window back"))   # the briefing's column, part B
        controller.answered.connect(self._on_desktop_answered)
        controller.plannerNeeded.connect(self._on_desktop_planner)
        controller.consentNeeded.connect(self._show_desktop_consent)
        controller.consentChanged.connect(lambda _on: self._sync_desktop_settings())
        controller.timerEnded.connect(lambda line: self._post_toast(line, TOAST_TIMER_TEXT, TOAST_TIMER))
        controller.focusChanged.connect(self._on_focus_changed)
        instant = getattr(self, "instant", None)
        if instant is not None and instant.timers is not None:
            controller.shared_timers_changed = instant.timers.poke   # a timer set on the HUD: the app checks it
        meetings = getattr(self, "meetings", None)
        if meetings is not None:
            meetings.pillCreated.connect(controller.set_rec_pill)
            controller.set_rec_pill(meetings.pill)
        bar = controller.bar()
        if self.ask is not None:
            bar.cancelRequested.connect(self._on_ask_cancel_clicked)   # a Cancel there while Ask is bound to it
        else:
            bar.submitted.connect(self._on_hud_submit_without_ask)
            bar.statusDismissed.connect(lambda: bar.set_status("", hud.TONE_IDLE))
        return controller

    def _desktop_click_guard(self, action_id: str) -> bool:
        """A NEEDS YOUR OK card's click on the desktop (P2.3; ``action_id`` in the "dsk:" namespace) through the
        approvals' own click guards: True - ignore it - within 1 s of another decision, or while the cards are
        locked (an approval or a sign-in running)."""
        return self._decision_click_too_soon() or self._locked_out(action_id)

    def _add_desktop_waiting_row(self) -> None:
        """P2.3: Approvals' reminder while a NEEDS YOUR OK card of file steps waits on the desktop - "Waiting on your
        desktop" and "Show me" (onto the HUD, where the card is) over the cards; hidden while none waits. Made only
        while [desktop] is on (off: the screen is as it was)."""
        from .desktop_view import WaitingRow

        reading = self.window.reading
        screen, stage = reading.approvals_screen, reading.approvals_stage
        row = screen.layout()
        index = row.indexOf(stage)
        row.removeWidget(stage)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        waiting = WaitingRow(screen)
        waiting.showClicked.connect(self._on_desktop_show_me)
        column.addWidget(waiting)
        column.addWidget(stage, 1)
        row.insertLayout(max(0, index), column, 1)
        self._desktop_waiting = waiting
        self.desktop.waitingChanged.connect(waiting.set_count)
        waiting.set_count(self.desktop.waiting_count())
        self.desktop.waitingChanged.connect(reading.set_desktop_waiting)     # p2r-5: Home's chip, the Dock's badge
        reading.set_desktop_waiting(self.desktop.waiting_count())

    def _on_desktop_show_me(self) -> None:
        """Approvals' "Show me": onto the HUD, where the NEEDS YOUR OK card waits (the owner's click)."""
        desktop = getattr(self, "desktop", None)
        if desktop is not None and desktop.waiting_count() and not self._shut_down:
            logger.info("Desktop: Approvals' Show me - onto the HUD")
            desktop.enter_hud()

    def _hud_active(self) -> bool:
        """Jarvis is on the desktop HUD: a sub-state of STATE_READING with the window hidden by Jarvis (never
        closed). Meanwhile nothing comes forward by itself (SPEC hard rule 13)."""
        desktop = getattr(self, "desktop", None)
        return desktop is not None and desktop.is_hud()

    def _focus_quiet(self) -> bool:
        """P2.5: focus mode runs (desktop_ui.DesktopController.in_focus) - Jarvis keeps quiet: his offers, toasts and
        voice are held until it ends; the owner's own timers still say they ended."""
        desktop = getattr(self, "desktop", None)
        try:
            return desktop is not None and bool(desktop.in_focus())
        except Exception:  # noqa: BLE001 - unknown: not quiet (nothing is lost either way)
            return False

    def _on_focus_changed(self, on: bool) -> None:
        """P2.5: focus mode started - Jarvis quiet: the offers stop (the bundle sees no activity), his toasts and voice
        are held - or ended (at its end, early by the owner's Undo, or turned off): what was held comes back - the
        offers at their next tick, the last few sentences, and the newest toast (after the one showing, if any)."""
        self._prod_call("sync")
        self._wake_call("refresh_holds")         # "Hey Jarvis" pauses in focus mode
        if on:
            logger.info("Focus mode: Jarvis keeps quiet")
            return
        toast, self._focus_toast = self._focus_toast, None
        speech, self._focus_speech = list(self._focus_speech), []
        logger.info("Focus mode over: %d toast(s) and %d sentence(s) held come back", int(toast is not None),
                    min(len(speech), FOCUS_SPEECH_SAID))
        if self.state == STATE_QUITTING or self._shut_down:
            return
        for kind, text, key in speech[-FOCUS_SPEECH_SAID:]:
            self._say(kind, text, key=key)
        self._pump_voice()
        if toast is not None:
            window = self._toast_window
            if window is not None and window.isVisible():
                QTimer.singleShot(FOCUS_TOAST_AFTER_MS, self, lambda held=toast: self._post_toast(*held))
            else:
                self._post_toast(*toast)

    # ---- the first-run "Jarvis on your desktop" card (hard rule 15; SPEC 10.3) ---------------------------------

    def _desktop_turned_on(self) -> bool:
        """The owner's OK is stored (THE CONSENT GATE: desktop_ui.DesktopController.consent_given; fail-closed)."""
        desktop = getattr(self, "desktop", None)
        return desktop is not None and desktop.consent_given()

    def _desktop_ok_current(self) -> bool:
        """p2r-6: the owner's OK covers today's card (desktop_ui.CONSENT_VERSION: Phase 2's rows too)."""
        desktop = getattr(self, "desktop", None)
        return desktop is not None and desktop.consent_current()

    def _task_update_due(self) -> bool:
        """Tasks are on and the owner's OK is on a card that did not list them (desktop_ui.needs_task_update)."""
        desktop = getattr(self, "desktop", None)
        return desktop is not None and desktop.needs_task_update()

    def _desktop_update_needed(self, text: str, *, on_hud: bool) -> bool:
        """p2r-6: ``text`` asks for a PC control while the owner's OK is Phase 1's card's - nothing runs: the bar says
        why in coral (the words stay) and the updated card shows (in the window now, or when he brings it back from
        the HUD). False when it may go on."""
        from .desktop_ui import ENTRY_REQUEST, ENTRY_UPDATE, UPDATE_NEEDED_HUD_TEXT, UPDATE_NEEDED_TEXT

        desktop = getattr(self, "desktop", None)
        if desktop is None or not desktop.needs_update(text):
            return False
        said = with_address(UPDATE_NEEDED_HUD_TEXT if on_hud else UPDATE_NEEDED_TEXT, self.config.assistant.address)
        if self.ask is not None:
            self.ask.show_note(said, hud.TONE_ERROR, hud_text=said)
        else:
            desktop.bar().set_status(said, hud.TONE_ERROR)
        logger.info("Desktop: a request for a PC control waits for the updated card")
        self._show_desktop_consent(ENTRY_UPDATE if on_hud else ENTRY_REQUEST)
        return True

    def _show_desktop_consent(self, entry: str) -> None:
        """Before the owner's Turn on, the Dock's Desktop (and the Find list's), the HUD key, a --hud start and a typed
        desktop request show the first-run card in the window instead (desktop_view.ConsentCard, over the screen
        shown). It never brings the window forward by itself: the Dock and the Find list are clicked in it, the HUD
        key and a --hud start bring it forward as the window key does (the owner's own key) before this, and a request
        is typed in it. Nothing is stored until his Turn on."""
        from .desktop_ui import ENTRY_UPDATE

        desktop = getattr(self, "desktop", None)
        window = self.window
        if desktop is None or self._shut_down or not window.isVisible() or not window.is_reading_view():
            logger.info("Desktop: the first-run card waits (the window is not up)")
            if desktop is not None and entry == ENTRY_UPDATE:
                self._desktop_consent_later = entry          # p2r-6: it shows as the owner brings the window back
            return
        self._desktop_consent_later = ""
        reading = window.reading
        card = self._desktop_consent_card
        if card is None:
            from .desktop_view import ConsentCard

            card = ConsentCard(reading)
            card.turnOnClicked.connect(self._on_consent_turn_on)
            card.notNowClicked.connect(self._on_consent_not_now)
            window.visibilityChanged.connect(self._on_window_visibility_for_desktop)
            self._desktop_consent_card = card
        reading.find_overlay.close_list(restore_focus=False)
        task_row = ""
        if desktop.tasks_on():
            from .agent.web import engine_order
            from .desktop_view import consent_task_row

            first, *others = (engine.name for engine in engine_order(self.config.agent.search_engine))
            task_row = consent_task_row(first, " and ".join(others), local=is_local(self.config))
        drive_row = ""
        if desktop.drive_on():                               # build plan item 7: filling in pages (version 4)
            from .desktop_view import CONSENT_DRIVE_ROW

            drive_row = CONSENT_DRIVE_ROW
        card.open_card(entry, updated=desktop.consent_given() and not desktop.consent_current(), task_row=task_row,
                       task_new=desktop.consent_given() and not desktop.consent_for_tasks(), drive_row=drive_row,
                       drive_new=desktop.consent_given() and not desktop.consent_for_drive())
        logger.info("Desktop: the first-run card shows (%s)", entry)

    def _show_desktop_consent_later(self) -> None:
        """p2r-6: the updated card asked for on the HUD shows now the window is back (once; not when turned on by
        then)."""
        from .desktop_ui import UPDATE_NEEDED_TEXT

        entry, self._desktop_consent_later = self._desktop_consent_later, ""
        desktop = getattr(self, "desktop", None)
        if entry and desktop is not None and desktop.consent_given() and (not desktop.consent_current()
                                                                          or desktop.needs_task_update()):
            if self.ask is not None:                         # the HUD's "Bring Jarvis back to read it" is done with
                from .desktop_ui import TASK_UPDATE_TEXT

                said = UPDATE_NEEDED_TEXT if not desktop.consent_current() else TASK_UPDATE_TEXT
                self.ask.show_note(with_address(said, self.config.assistant.address), hud.TONE_ERROR)
            self._show_desktop_consent(entry)

    def _on_consent_turn_on(self, entry: str) -> None:
        """The owner's Turn on: stored first (it counts only once saved - else the card says so and nothing is on),
        then on to what he asked for: the switch to the HUD (the Dock's Desktop, the HUD key, a --hud start - never
        the bar's keyboard: the HUD key or a click in the bar gives it that), or for a typed request its words wait in
        the bar for his Enter (nothing is carried out on this click)."""
        from .desktop_ui import ENTRY_KEY, ENTRY_REQUEST, ENTRY_START
        from .desktop_view import NOT_SAVED_TEXT

        desktop = getattr(self, "desktop", None)
        card = self._desktop_consent_card
        if desktop is None or card is None:
            return
        if not desktop.turn_on():
            card.set_problem(NOT_SAVED_TEXT)
            return
        card.close_card()
        self._sync_desktop_settings()
        if entry == ENTRY_REQUEST:
            if self.ask is not None:
                self.ask.show_note(with_address(DESKTOP_TURNED_ON_TEXT, self.config.assistant.address),
                                   hud.TONE_DONE)
            return
        if entry in (ENTRY_KEY, ENTRY_START):
            self._reading_for_hud()
        if not desktop.enter_hud():
            logger.info("Desktop: turned on, but the HUD could not open now")

    def _on_consent_not_now(self, entry: str) -> None:
        """Not now: nothing is stored or started (the next Desktop shows the card again)."""
        logger.info("Desktop: the first-run card was put away (Not now, %s); nothing is on", entry)

    def _on_window_visibility_for_desktop(self) -> None:
        """The window was hidden or minimised while the first-run card showed: it goes, as Not now."""
        card = self._desktop_consent_card
        window = self.window
        if card is not None and card.is_open() and (not window.isVisible() or window.isMinimized()):
            card.close_card(restore_focus=False)
            self._on_consent_not_now(card.entry())

    def _on_desktop_turn_off(self) -> None:
        """Settings > Desktop's Turn off: the owner's OK goes (for this run even when it couldn't be saved - then the
        panel says it will be on again after a restart), and what is on its way stops at once - the desktop's own jobs
        (desktop_ui.turn_off: nothing opens after it), a desktop request's planner run and an Ask whose words are
        coming (cancelled). With tasks on, the voice's task and Ask lines go first (a task's start is an Ask's), the task
        ended or not, and what focus mode held of them, so that focus ending here hands none of them to the voice; then
        the task stops, before the desktop's own turn_off ends its file card (that card's end would reach its model)."""
        from .desktop_view import TURN_OFF_NOT_SAVED_TEXT

        desktop = getattr(self, "desktop", None)
        if desktop is None:
            return
        if getattr(self, "agent", None) is not None:
            self._voice_call("stop_key", TASK_SAY_KEY)
            self._voice_call("stop_key", ASK_SAY_KEY)      # (a task's spoken start)
            # R8: a task ends at once, and none is offered while it is off; first, for the desktop's turn_off ends the
            # task's file card, and the model must not hear of that and finish before the Stop
            self.agent.stop("turned off")
        saved = desktop.turn_off()
        if getattr(self, "agent", None) is not None and self.task_feed is not None:
            self.task_feed.consent_gone()   # a result card up: nothing of it stays
        ask = self.ask
        if ask is not None and ask.running_mode == MODE_DESKTOP:
            logger.info("Desktop: turned off while a desktop request's planner run was on its way; cancelled")
            ask.cancel()
        elif ask is not None and ask.busy and not ask.running_mode and ask.running_kind == _live.TASK_ASK:
            logger.info("Desktop: turned off while an Ask was being answered; cancelled")
            ask.cancel()               # its words stop at once too (AskController.askStopping)
        if ask is not None:
            ask.forget_desktop_ahead()  # no Claude Code waits for a desktop request that can't come
        self._sync_desktop_settings("" if saved else TURN_OFF_NOT_SAVED_TEXT)

    def _sync_desktop_settings(self, problem: str = "") -> None:
        """Settings > Desktop as the owner's OK is now: "Your OK" and its panel (Turn off while it is on)."""
        panel = self._desktop_settings
        if panel is not None and shiboken6.isValid(panel):
            panel.set_state(self._desktop_turned_on(), problem)
        settings = self.window.reading.settings_page
        if settings.current_group() == settings_view.DESKTOP_GROUP:
            settings.refresh()

    def _desktop_activation(self) -> None:
        """The HUD key ([desktop] hud_key: the hotkey agent's "desktop" message, or --hud into a running app), by SPEC
        9's second table:

        * [desktop] off: nothing (the agent registers the key only while it is on);
        * in control (Phase 3): ignored - Esc or Stop first;
        * the HUD, the bar with the keyboard: back to the window, on the screen it would have had, else Home;
        * the HUD, the bar without it: the bar takes the keyboard (on the way in: as the HUD shows; on the way back:
          nothing);
        * not turned on yet (THE CONSENT GATE's no): the window comes forward as for the window key, on its first-run
          "Jarvis on your desktop" card (``_show_desktop_consent``);
        * the window, in any state (in front, behind, minimised, hidden, the classic prompt, a hidden wait for a run):
          the assistant screen comes up - not shown - then the HUD, and the bar takes the keyboard (as soon as it
          shows). If the HUD cannot open (a dialog waits for an answer), the window comes forward instead.

        Nothing goes through force_foreground or a synthetic Alt on the way onto the HUD or on it: the bar is
        activated through the HUD's native seam, and going back comes forward as the window key does
        (bring_forward_on_click; the agent let Jarvis set the foreground before it wrote the message)."""
        desktop = self.desktop
        if desktop is None:
            logger.info("The HUD key: [desktop] is off; nothing happens")
            return
        if desktop.quitting():
            return
        if desktop.in_control():
            logger.info("The HUD key while Jarvis is in control: ignored (Esc or Stop first)")
            return
        if self._hud_active():
            if desktop.has_keyboard():
                logger.info("The HUD key: the bar had the keyboard; back to the window")
                desktop.leave_hud()
            elif desktop.take_keyboard():
                logger.info("The HUD key: the bar takes the keyboard")
            else:
                logger.info("The HUD key on the way back to the window: nothing more")
            return
        if not desktop.consent_given():
            from .desktop_ui import ENTRY_KEY

            logger.info("The HUD key: Jarvis on your desktop is not turned on yet; the window comes forward")
            self._open_activation(ask=False)
            self._show_desktop_consent(ENTRY_KEY)
            return
        self._reading_for_hud()
        if desktop.enter_hud():
            desktop.take_keyboard()
            return
        logger.info("The HUD key: the HUD could not open now; the window comes forward")
        self._open_activation(ask=False)

    def _reading_for_hud(self) -> None:
        """The HUD key from another state (the classic prompt or its snooze, a hidden wait for a run): the assistant
        screen comes up first - not shown: the HUD shows instead - a run waited for going on in the background and
        announced when it arrives (as an OPEN from the wait does); no greeting."""
        if self.state == STATE_READING:
            return
        if self.state == STATE_WAITING and self.expected_run and self.fetching:
            self._background_run = self.expected_run
        self._stop_prompt_timers()
        self.enter_reading(autoplay=False, settle=False)

    def _start_on_hud(self) -> bool:
        """--hud: the HUD key started Jarvis (SPEC 9's "App not running" row). Once the assistant screen is up - the
        window never shown - Jarvis goes onto the HUD while [desktop] is on and turned on. False: the window opens as
        for --open - [desktop] off, not turned on yet (then on the first-run "Jarvis on your desktop" card:
        ``_start_consent``), a setup error to show (the window says what is missing) or the HUD could not open."""
        desktop = self.desktop
        if desktop is None or not desktop.consent_given() or self.startup_error:
            logger.info("Started by the HUD key, but %s: the window opens",
                        "[desktop] is off" if desktop is None else "a setup error waits" if self.startup_error
                        else "Jarvis on your desktop is not turned on yet")
            return False
        self.enter_reading(autoplay=False, settle=False)
        if desktop.enter_hud():
            logger.info("Started by the HUD key: onto the desktop HUD")
            return True
        logger.info("Started by the HUD key, but the HUD could not open: the window opens")
        return False

    def _start_consent(self) -> None:
        """--hud before the owner's Turn on: the window opened as for --open, on the first-run card (none while a
        setup error is what the window must say first)."""
        desktop = self.desktop
        if self._desktop_launch and desktop is not None and not self.startup_error and not desktop.consent_given():
            from .desktop_ui import ENTRY_START

            self._show_desktop_consent(ENTRY_START)

    def _on_hud_submit_without_ask(self, text: str) -> None:
        """Enter in the HUD's bar while Ask is off ([ask] enabled = false): a desktop request still goes to the
        desktop thread (desktop_ui.request with no planner), where a local route is carried out on this PC (no planner
        needed; ``_on_desktop_answered``); anything else - the planner is Ask's - makes the caption say Ask is off
        (``_on_desktop_planner``), and so does a request that is not a desktop one; nothing is sent (Esc in the
        empty bar puts the note away)."""
        from .ask.planner import DISABLED_MESSAGE
        from .ask.routes import ROUTE_DESKTOP, RouteFlags, route
        from .desktop_ui import BUSY_TEXT, LOOKING_TEXT

        desktop = self.desktop
        if desktop is None or self.ask is not None:
            return
        bar = desktop.bar()
        wanted = False
        try:
            wanted = route(text, RouteFlags(desktop=True)).kind == ROUTE_DESKTOP
        except Exception as exc:  # noqa: BLE001 - the note below instead
            logger.warning("Desktop: a request typed with Ask off could not be read (%s)", type(exc).__name__)
        if wanted and self._desktop_update_needed(text, on_hud=True):
            return                                            # p2r-6: Phase 1's OK - the updated card first
        if wanted and desktop.request(text, planner=False):
            bar.set_status(LOOKING_TEXT, hud.TONE_WORKING)    # the words stay until it is handled
            return
        # Not done (hard rule 17: coral - amber is for a decision that waits).
        bar.set_status(BUSY_TEXT if wanted and desktop.busy() else DISABLED_MESSAGE, hud.TONE_ERROR)

    def _desktop_request(self, text: str) -> Any:
        """A typed desktop request (AskController's ROUTE_DESKTOP; SPEC 3). From the window's bar Jarvis goes onto the
        HUD first (``enter_hud``: the window hidden, never closed) and the request continues there: it leaves the
        window's bar at once (R23: take_request - Up there brings it back) and goes on in the HUD's bar, now Ask's, as
        if typed there - so it leaves that bar too as it is handled (Up brings it back there) and comes back to it
        when refused before any run (give_back); a draft the HUD's bar already holds is never replaced. Before the
        owner's Turn on, the first-run card shows instead, the bar says Jarvis on your desktop isn't turned on yet and
        the words stay (Enter again once it is on). When the HUD can't open now (a dialog waits, a switch on its way)
        or the last desktop request is still being looked up, nothing runs, the bar says so and the words stay where
        they were typed. On the HUD the
        request goes to the desktop thread (desktop_ui.request; the caption says "Looking on this PC..."): a local
        route is carried out there and answered (``_on_desktop_answered``: taken from the bar), anything else comes
        back as the planner's job for ONE desktop planner run (``_on_desktop_planner``), which takes the words from
        the bar as it starts. None always: nothing for the AskController to run now. Never logged: the words."""
        from .ask_ui import DESKTOP_NOT_NOW_TEXT
        from .desktop_ui import BUSY_TEXT, LOOKING_TEXT

        desktop = getattr(self, "desktop", None)
        ask = self.ask
        if desktop is None or ask is None:
            return None
        if desktop.busy():
            ask.show_note(BUSY_TEXT, hud.TONE_ERROR)  # one at a time: the words stay (not done: coral)
            return None
        if self.task_feed is not None:
            self.task_feed.new_request()
        if self._desktop_update_needed(text, on_hud=self._hud_active()):
            return None                              # p2r-6: Phase 1's OK - the updated card first
        if not self._hud_active():
            window_bar = self.window.reading.command_bar
            if not desktop.consent_given():
                from .desktop_ui import ENTRY_REQUEST

                ask.show_note(DESKTOP_OFF_TEXT, hud.TONE_WARN)     # the words stay: Enter again after Turn on
                self._show_desktop_consent(ENTRY_REQUEST)
                return None
            if not desktop.enter_hud():
                ask.show_note(DESKTOP_NOT_NOW_TEXT, hud.TONE_WARN)
                return None
            logger.info("Desktop: a request typed in the window goes onto the HUD")
            window_bar.take_request(text)            # it left the window's bar (R23: Up there brings it back)
            hud_bar = desktop.bar()
            if ask.bar is hud_bar and not hud_bar.text():
                hud_bar.set_text(text)               # it goes on in the HUD's bar, which lets it go as it is taken
        if not desktop.request(text, planner=True):
            ask.show_note(BUSY_TEXT, hud.TONE_ERROR)
            return None
        ask.show_note(LOOKING_TEXT, hud.TONE_WORKING, hud_text=LOOKING_TEXT)
        return None

    def _on_desktop_answered(self, said: str, tone: str, words: str, taken: bool) -> None:
        """A desktop request handled without the planner (desktop_ui.answered): a local route carried out on this PC
        - its words leave the bar it is in (R23: Up brings them back) - or nothing could be looked at (the words
        stay); the caption says Jarvis's own words in their tone (amber only while a decision waits, coral when it
        was not done: hard rule 17)."""
        desktop = getattr(self, "desktop", None)
        if desktop is None:
            return
        ask = self.ask
        bar = ask.bar if ask is not None else desktop.bar()
        if taken:
            bar.take_request(words)
        if ask is not None:
            ask.show_note(said, tone, hud_text=said)
        else:
            bar.set_status(said, tone)

    def _on_desktop_planner(self, job: Any, words: str) -> None:
        """A desktop request no local route takes (desktop_ui.plannerNeeded): ONE desktop planner run with its job
        (this PC's candidates; its checked plan carried out through the desktop thread) - typed, so its words leave
        the bar as it starts; refused before any run, they come back. With Ask off (no job) the caption says Ask is
        off and the words stay."""
        desktop = getattr(self, "desktop", None)
        if desktop is None:
            return
        if job is None or self.ask is None:
            from .ask.planner import DISABLED_MESSAGE

            desktop.bar().set_status(DISABLED_MESSAGE, hud.TONE_ERROR)    # not done: coral (hard rule 17)
            return
        self.ask.submit_mode(ModeRequest(MODE_DESKTOP, ORIGIN_TYPED, typed=words, typed_route=True, payload=job),
                             words)

    def _on_desktop_outcome(self, outcome: Any) -> None:
        """A desktop request's planner run ended (MODE_DESKTOP): the checked plan and what came of it go to the desktop
        controller (which keeps them) - the HUD's bar already says Jarvis's own words for them - and ACTIVITY gets one
        row of counts (never the request, a name or Claude's text). No conversation entry: the HUD answers."""
        self._ask_desktop = False
        self._voice_call("cancel_key", ASK_ACK_KEY)
        if outcome.ok and getattr(outcome, "agent_task", ""):
            self._activity(hud.TAG_ASK, "Desktop: handed to a task", f"{outcome.duration_ms / 1000:.1f} s")
            self._start_agent(outcome.agent_task)      # the HUD's bar says Jarvis's own words for it
            return
        desktop = getattr(self, "desktop", None)
        if desktop is not None:
            desktop.report_plan(outcome)
        plan = getattr(outcome, "brief", None)
        if outcome.ok and plan is not None:
            message = f"Desktop: {_plural(len(plan.accepted()), 'step')} checked"
            if plan.refused():
                message += f", {len(plan.refused())} refused"
            sub = [f"{outcome.duration_ms / 1000:.1f} s", _plural(outcome.runs, "planner run"),
                   desktop_mode.run_summary(getattr(outcome, "desktop_run", None))]
            self._activity(hud.TAG_ASK, message, f" {DOT} ".join(sub))
        elif outcome.kind not in ("empty", "busy"):
            self._activity(hud.TAG_STOP, "Desktop: nothing was planned", _short(outcome.message or outcome.kind))

    def _may_enter_hud(self) -> bool:
        """The app side of entering the HUD: the assistant screen is up (not the prompt, a hidden wait or quitting)
        and no dialog waits for an answer (it would stay over a hidden window)."""
        return (self.state == STATE_READING and not self._shut_down and self.window.is_reading_view()
                and QApplication.activeModalWidget() is None)

    def _on_hud_changed(self, entered: bool) -> None:
        """Jarvis went onto the desktop HUD (``entered``) or came back to the window: Ask is bound to the HUD's bar or
        the window's again (AskController.set_bar: one bar at a time; what it shows goes with it), the tray's Bring
        Jarvis back, the agenda's and the offers' timers follow (the HUD counts as present; its offers take the toast
        path); a newer run that waited for the window (the classic prompt) and an account question that came up on
        the HUD are asked about now it is back."""
        if self.ask is not None and self.desktop is not None:
            self.ask.set_bar(self.desktop.bar() if entered else self.window.reading.command_bar)
        self._update_tray()
        self._sync_agenda_timer()
        self._prod_sync()
        if not entered and self._pending_run:
            QTimer.singleShot(0, self._offer_pending_run)
        if not entered and self._account_ask_later is not None:
            QTimer.singleShot(0, self._ask_account_later)
        if not entered and self._desktop_consent_later:
            QTimer.singleShot(0, self._show_desktop_consent_later)

    def _on_about_to_quit(self) -> None:
        """The application quits while Jarvis may be on the desktop HUD: Windows ends the session (sign-out, shut
        down, restart, an installer's restart manager) and Qt emits aboutToQuit before its quit, which closes every
        visible window and is cancelled while one will not close. On the HUD the hidden window is not closed by
        Qt and the HUD's own close would bring the window back, so Jarvis takes the hidden window's outside-close
        path itself: the HUD lets its close through from now on, "done" is recorded and Jarvis quits (shutdown: a
        Send in its hold goes, a recording is saved, the HUD's windows go) - nothing comes forward. In the window
        nothing changes: the window's own close does it, as before."""
        if self._shut_down or self.state == STATE_QUITTING or not self._hud_active():
            return
        logger.info("The application quits while on the desktop HUD (Windows ends the session)")
        self.desktop.set_quitting()
        self._quit_from_hud()

    def _quit_from_hud(self) -> None:
        """Jarvis closes while on the desktop HUD (Windows closed the hidden window, or ends the session): as the
        tray's Quit - "done" recorded, then quit - never back to the prompt over the HUD."""
        self._record_done()
        self.quit()

    # ---- a task Jarvis works through ([agent]) ----------------------------------------------------------

    def _create_agent(self, factory: Callable[..., Any] | None) -> Any:
        """agent_ui.AgentController while [agent] is on, with [desktop] and [ask] (agent.policy.agent_on). Off: None,
        and nothing of it is imported, offered or started: no endpoint, no new word in any prompt or schema."""
        if not getattr(getattr(self.config, "agent", None), "enabled", False):
            return None
        from .agent.policy import agent_on

        desktop = getattr(self, "desktop", None)
        if not agent_on(self.config) or self.ask is None or desktop is None or not hasattr(self.ask.planner, "engine"):
            logger.info("Agent: [agent] is on, but it needs [desktop] and [ask] on; nothing is offered")
            return None
        from . import agent_ui

        planner = self.ask.planner
        things = agent_ui.AppThings(planner, desktop, conversation=self._conversation_turns,
                                    take_cards=self._take_task_cards, withdraw_cards=self._withdraw_task_cards,
                                    briefing=lambda: self._ask_context()[0], parent=self)
        try:
            controller = (factory or agent_ui.AgentController)(self.config, planner, live=self.live,
                                                               consent=desktop.consent_given,
                                                               tasks_consent=desktop.consent_for_tasks,
                                                               drive_consent=desktop.consent_for_drive, parent=self,
                                                               window_avoid=self._hud_reach, things=things,
                                                               **self._signins_option())
        except Exception as exc:  # noqa: BLE001 - Jarvis works without tasks
            logger.warning("Could not set up tasks (%s)", type(exc).__name__)
            return None
        from . import agent_feed

        self.task_feed = agent_feed.TaskFeed(controller, desktop, self.window.reading, words=self._agent_words,
                                             reveal_live=self._reveal_live, parent=self)
        controller.said.connect(self._on_agent_said)
        controller.noticed.connect(self._on_agent_noticed)
        controller.acknowledged.connect(lambda text: self._agent_words(text, hud.TONE_DONE, speak=False))
        controller.questionAsked.connect(self._on_agent_question)
        controller.taskEnded.connect(self._on_agent_ended)
        self.ask.set_agent_gate(controller.take_request)   # D4: what is typed while a task runs goes to it
        planner.agent_allowed = controller.offered         # the first planner run may hand a request to a task
        logger.info("Agent: tasks are on (model %s; at most %d a day)", self.config.agent.model,
                    self.config.agent.tasks_per_day)
        return controller

    def _take_task_cards(self, cards: Sequence[ProposedAction]) -> None:
        """A task's propose_action: its cards wait under ASK in Approvals, on the HUD's chip, as an Ask's do. GUI thread."""
        self._take_ask_cards(list(cards))
        self._activity(hud.TAG_ASK, _plural(len(cards), "proposal"), "from a task")
        logger.info("Agent: %d card(s) shown under ASK", len(cards))

    def _withdraw_task_cards(self, card_ids: Sequence[str]) -> None:
        """A task was stopped (or turned off): its Ask cards still waiting leave NEEDS YOUR OK. One held, on its way or
        decided keeps its result. GUI thread."""
        hold = self._send_hold.action.id if self._send_hold is not None else ""
        gone = {card_id for card_id in card_ids if card_id not in self._jobs and card_id != hold
                and not self._store.is_decided(card_id)}
        if gone:
            self._set_source(SOURCE_ASK, [action for action in self._source_lists[SOURCE_ASK] if action.id not in gone])
            self._refresh_actions_ui()
            logger.info("Agent: %d card(s) withdrawn", len(gone))

    def _hud_reach(self) -> Any:
        """Where the HUD is, while it shows: the window Jarvis reads in keeps clear of it."""
        desktop = getattr(self, "desktop", None)
        overlay = getattr(desktop, "overlay", None)
        # (On its way too, in flight: the HUD is placed already, and it lands where the window would be.)
        return overlay.hud.occupied_rect() if overlay is not None and (overlay.is_shown() or desktop.is_hud()) else None

    def _start_agent(self, words: str) -> None:
        """A first planner run handed the request to a task: it starts with the owner's own words."""
        agent = getattr(self, "agent", None)
        if agent is None or self.state == STATE_QUITTING:
            return
        if self._task_update_due():
            self._task_update_needed(words)
            return
        if not agent.start(words) and self.ask is not None:
            self.ask.bar.give_back(words)      # refused, in words (``noticed``): they wait in the bar to send again later

    def _task_cant_start(self, outcome: Any) -> bool:
        """A first planner run handed the request to a task, and the task can't start now: nothing says it does. Its say
        goes, spoken or on its way, with no entry of "a task: Live has its steps"; the conversation has the true words,
        and the owner's come back to the bar (_start_agent says why, as ever). False: it may start."""
        agent = getattr(self, "agent", None)
        if agent is None or self.state == STATE_QUITTING:
            return False
        update = self._task_update_due()
        why = agent.refusal() if not update else ""
        if not update and not why:
            return False
        if update:
            from .desktop_ui import TASK_UPDATE_HUD_TEXT, TASK_UPDATE_TEXT

            why = with_address(TASK_UPDATE_HUD_TEXT if self._hud_active() else TASK_UPDATE_TEXT,
                               self.config.assistant.address)
        self._voice_call("cancel_key", ASK_ACK_KEY)
        self._say_failed(why, not update)
        if self.ask is not None:
            self.ask.forget_task_meta()
        self._jarvis(why, tone=hud.TONE_ERROR)
        self._activity(hud.TAG_STOP, "A task was not started", f"{outcome.duration_ms / 1000:.1f} s")
        self._start_agent(outcome.agent_task)
        return True

    def _task_update_needed(self, words: str) -> None:
        """A task asked for while the owner's OK is on a card that did not list tasks: nothing starts, the bar says why
        in coral, the words come back to the bar and the updated card shows (in the window now, or when the owner brings
        it back from the HUD)."""
        from .desktop_ui import ENTRY_REQUEST, ENTRY_UPDATE, TASK_UPDATE_HUD_TEXT, TASK_UPDATE_TEXT

        on_hud = self._hud_active()
        said = with_address(TASK_UPDATE_HUD_TEXT if on_hud else TASK_UPDATE_TEXT, self.config.assistant.address)
        ask = self.ask
        if ask is not None:
            ask.bar.give_back(words)
            ask.show_note(said, hud.TONE_ERROR, hud_text=said)
        logger.info("Agent: a task waits for the updated card")
        self._show_desktop_consent(ENTRY_UPDATE if on_hud else ENTRY_REQUEST)

    def _agent_words(self, text: str, tone: str, *, speak: bool = True, said: str | None = None) -> None:
        """Words about the task on the caption line of the bar Ask is bound to (the HUD's, or the window's status line)
        and Home's caption, and said aloud. The status line never while a request runs: the bar belongs to it then.
        ``said``: what the voice gets instead of ``text`` ("": nothing). A line the model wrote always comes with what
        the agent's one gate gave for it (AgentController.spoken): only Jarvis's own fixed words come without."""
        if self.state == STATE_QUITTING or not text:
            return
        shown = scrub_for_speech(text)
        if self.ask is not None:
            self.ask.show_note(shown, tone, hud_text=shown)
        voice = (text if said is None else said) if speak else ""
        if voice and self.config.assistant.speak_replies:
            self._say(KIND_REPLY, voice, key=TASK_SAY_KEY)
        elif self.state == STATE_READING:
            self.window.reading.say_caption(shown, spoken=False)

    def _on_agent_said(self, text: str) -> None:
        """A line the model wrote (the plan's "found", say): through the gate, and on the caption whatever it says."""
        self._agent_words(text, hud.TONE_DONE, said=self.agent.spoken(text))

    def _on_agent_noticed(self, text: str, tone: str) -> None:
        self._agent_words(text, tone)

    def _on_agent_question(self, question: Any) -> None:
        """A question for the owner: its card waits on the HUD (agent_feed); on the caption and in the conversation, in
        amber (a decision waits). What is typed next answers ask_owner's (AgentController.take_request). The firewall's
        (kind "web") is never said aloud or kept on this PC, and only a click on its card answers it: its words may be
        private. The Send card's (kind "submit": a page's button words and host) is the same. ask_owner's (kind "task")
        is the model's, so it goes through the voice's gate and is not kept on this
        PC either. Keep going is said, and answered by a click too. With the HUD away, those only a click answers say on
        screen how to reach the card: nothing else there shows that one waits for a click."""
        web_card, asked = question.kind in ("web", "submit"), question.kind == "task"   # (a file card: only that it waits)
        feed = getattr(self, "task_feed", None)
        reach = feed.reach_words() if feed is not None and not asked else ""
        shown = f"{question.text} {reach}" if reach else question.text
        self._agent_words(shown, hud.TONE_WARN, speak=not web_card,
                          said=self.agent.spoken_question(question.text) if asked else question.text)
        self._jarvis(shown, tone=hud.TONE_WARN, keep=not (web_card or asked), context=False)

    def _on_agent_ended(self, end: Any) -> None:
        """The task ended: the whole report (or Jarvis's own words) on its result card and in the conversation, its
        first sentence or two on the caption and, through the voice's gate when the model wrote them, said aloud
        (agent_feed.spoken_summary), and one row of counts in ACTIVITY. Never given to a later Ask as the conversation:
        it may hold what pages said; and a report is never kept on this PC (D11): it may quote a mail or a file.
        Jarvis's own words for how a task ended are, and a later Ask hears only that it ended (_note_task_ended). After the
        owner's Stop or Turn off, whatever the outcome (a Stop in the seconds after finish keeps its report on its card), it
        stops talking: the line being said and those behind it go (under their own keys: a briefing reads on, and nothing
        else the voice is at is touched), and nothing more is said. A Turn off leaves nothing of it: no report and no entry
        in the conversation, and on the caption only Jarvis's own word that it stopped."""
        from .agent.tools import OUTCOME_DONE, OUTCOME_FAILED
        from .agent_feed import spoken_summary
        from .agent_ui import TURNED_OFF

        if self.state == STATE_QUITTING:
            return
        tone = {OUTCOME_FAILED: hud.TONE_ERROR, "stopped": hud.TONE_IDLE}.get(end.outcome, hud.TONE_DONE)
        words = {OUTCOME_DONE: "done", OUTCOME_FAILED: "failed", "stopped": "stopped"}.get(end.outcome, "partly done")
        stopped_by = self.agent.stopped_by
        quiet = bool(stopped_by) or end.outcome == "stopped"
        if quiet:
            self._voice_call("stop_key", TASK_SAY_KEY)
            self._voice_call("stop_key", ASK_SAY_KEY)       # (its spoken start: no other Ask runs beside a task)
        turned_off = stopped_by == TURNED_OFF
        self._note_task_ended(words, TASK_TURNED_OFF_LINE if turned_off else TASK_ENDED_LINE)
        sub = [f"task {words}", _plural(end.tools, "step"), _live.elapsed_text(end.worked_s)]
        opening = spoken_summary(end.summary)
        if end.own_words or not turned_off:
            self._agent_words(opening, tone, speak=not quiet,
                              said=None if end.own_words else self.agent.spoken_report(end, opening))
        if not turned_off:
            files = f"\nFiles: {', '.join(end.outputs)}" if end.outputs else ""
            self._jarvis(end.summary + files, tone=tone, sub=f" {DOT} ".join(sub), keep=end.own_words, context=False)
        self._activity(hud.TAG_ASK, f"Task: {words}", f" {DOT} ".join(sub[1:]))

    def _note_task_ended(self, how: str, line: str = TASK_ENDED_LINE) -> None:
        """One line of Jarvis's own for later Asks, never shown: without it <conversation> ends on the promise to do the
        task, and a follow-up has nothing to stand on. Not a word of the report: it may hold what pages said."""
        now = self._now()
        self._task_notes = [*recent_turns(self._task_notes, now),
                            Turn(hud.ROLE_JARVIS, line.format(how=how), now if now.utcoffset() is not None
                                 else now.astimezone(), hud.TONE_DONE, note=True)]
        self._on_conversation_changed()

    # ---- offers (the productivity bundle) ----------------------------------------------------------

    def _create_meetings(self) -> Any:
        """[meetings] on: meetings_ui.MeetingsController (the Meetings screen, the start card, REC and the pill);
        off: None, and no Meetings surface shows anywhere - but meetings recorded before it was turned off still go
        by the owner's retention (``_sweep_meetings`` at start-up and daily)."""
        self._meetings_sweep_timer: QTimer | None = None
        self._agenda_record: dict[str, Any] = {}        # a Day view row's Record key -> its calendar event
        self._next_meeting_event: Any = None            # the event Home's next-meeting tile names
        if not getattr(getattr(self.config, "meetings", None), "enabled", False):
            return None
        from . import meetings_ui

        reading = self.window.reading
        controller = meetings_ui.MeetingsController(self.config, reading, now=self._now, on_tray=self._update_tray,
                                                    show_screen=lambda: reading.set_tab(SCREEN_MEETINGS),
                                                    on_screen=lambda: reading.current_tab() == SCREEN_MEETINGS,
                                                    parent=self)
        controller.meetings_now = self._meetings_now_infos
        self.window.visibilityChanged.connect(self._on_window_visibility_for_meetings)
        reading.recordNextMeeting.connect(self._record_next_meeting)
        reading.recordAgendaRow.connect(self._record_agenda_row)
        controller.recordingChanged.connect(self._on_recording_changed)
        # Part 2: summaries by the owner's own Claude Code (only while Ask Jarvis is on), the summary view's clicks,
        # and the record offer (with the bundle's offers).
        self._meeting_cards: dict[str, tuple[str, ...]] = {}       # meeting id -> its follow-up cards (in order)
        self._meeting_blocks: dict[str, dict[int, str]] = {}       # meeting id -> action index -> block card ("": none)
        self._meeting_notes: dict[str, list[int]] = {}             # meeting id -> its notes' suggestion ids
        if self.ask is not None:
            controller.summary_runner = self._start_meeting_summary
            self.ask.busyChanged.connect(lambda busy: None if busy else QTimer.singleShot(0, self._pump_summaries))
        controller.summaryOpened.connect(self._render_meeting_summary)
        controller.summaryChanged.connect(self._on_meeting_summary_changed)
        controller.meetingDeleted.connect(self._on_meeting_deleted)
        controller.recordingChanged.connect(lambda on: self._prod_call("retire_record_offers") if on else None)
        stage = reading.meetings_stage
        stage.addBlockClicked.connect(self._on_meeting_add_block)
        stage.keepNoteClicked.connect(self._on_meeting_keep_note)
        stage.dismissNoteClicked.connect(self._on_meeting_dismiss_note)
        if self.productivity is not None:
            self.productivity.record_offer_on = lambda: self.meetings is not None and not self.meetings.is_recording()
        return controller

    def _sweep_meetings(self) -> None:
        """[meetings] off: meetings recorded while it was on still go by the owner's retention (audio after 7 days,
        text and summary after 30) and a crash or a half-done Delete is tidied - at start-up and daily. Nothing is
        made when there is no meetings folder; no Meetings surface shows."""
        from . import meetings as mt

        if self.meetings is not None or self.state == STATE_QUITTING:
            return
        mt.sweep(mt.meetings_root(self.config), self._now())
        if self._meetings_sweep_timer is None:
            self._meetings_sweep_timer = self._make_timer(self._sweep_meetings, single_shot=False,
                                                          interval_ms=24 * 3600 * 1000)
            self._meetings_sweep_timer.start()

    def _on_window_visibility_for_meetings(self) -> None:
        """The window was hidden or minimised: the start card closes (a consent tick is never carried over). Going
        onto the desktop HUD hides the window, so an open start card closes then too, as Not now: unticked, nothing
        recorded."""
        meetings = getattr(self, "meetings", None)
        window = self.window
        if meetings is not None and (not window.isVisible() or window.isMinimized()):
            meetings.window_hidden()

    def _on_recording_changed(self, recording: bool) -> None:
        """A recording started or stopped: the Day view's Record buttons go or come back; an announcement held while
        it recorded (Jarvis keeps quiet then) is said now."""
        self._render_agenda()
        if not recording and self._held_key is not None:
            self._held_timer.start(0)

    def _meeting_recording(self) -> bool:
        """A meeting records now: Jarvis's own voice keeps quiet (text and captions only; announcements wait)."""
        meetings = getattr(self, "meetings", None)
        try:
            return meetings is not None and bool(meetings.is_recording())
        except Exception:  # noqa: BLE001 - unknown: not recording
            return False

    # ---- quiet during calls (smaller items part 7) -----------------------------------------------------------

    def _call_quiet(self) -> bool:
        """The owner is on a call - another app uses the microphone - and [voice] quiet_in_calls is on."""
        watch = self._call_watch
        return watch is not None and bool(watch.on_call)

    def _start_calls(self) -> None:
        """From start(): the watch and its 3 s poll, only while [voice] quiet_in_calls is on (off: nothing is read)."""
        if not bool(getattr(self.config.voice, "quiet_in_calls", True)):
            logger.info("Calls: not watched (quiet during calls is off)")
            return
        from . import calls

        self._call_watch = calls.CallWatch(self.call_probe)
        self._call_timer = self._make_timer(self._poll_call, single_shot=False, interval_ms=int(calls.POLL_S * 1000))
        self._call_timer.start()
        self._poll_call()

    def _poll_call(self) -> None:
        watch = self._call_watch
        if watch is None or self.state == STATE_QUITTING:
            return
        from . import calls

        try:
            change = watch.poll()
        except Exception as exc:  # noqa: BLE001 - the watch never stops the app
            logger.warning("Calls: the check failed (%s)", type(exc).__name__)
            return
        if change is not None:
            self._on_call_changed(change == calls.ON)

    def _on_call_changed(self, on: bool) -> None:
        """A call started: his line and a playing briefing stop (the owner's Play resumes it), "Hey Jarvis" pauses,
        Home says so. It ended: all of that comes back, and a scheduled arrival that waited comes forward now (past
        the catch-up window nothing is shown, as for a briefing that never came)."""
        self.window.reading.set_on_call(on)
        self._wake_call("refresh_holds")
        if on:
            self._voice_call("stop")
            if self._script is not None and self.player.state in (PLAYING, WAITING):
                self.player.pause()
            self._update_reading_controls()
            return
        if not self._call_arrival_held:
            return
        self._release_arrival_hold()
        if self.state != STATE_WAITING:
            return
        from .runstate import CATCH_UP_MAX_AGE

        if self._now() - self._run_started > CATCH_UP_MAX_AGE:
            logger.info("Calls: the briefing waited past its catch-up window; nothing shown")
            self.quit()
            return
        self._arrive()

    def _hold_arrival_for_call(self) -> None:
        """A scheduled arrival waits for the call's end - at most until the catch-up window (CATCH_UP_MAX_AGE from
        the run's start) closes: a single-shot timer then ends the hidden run, showing nothing."""
        if self._call_arrival_held:
            return
        from .runstate import CATCH_UP_MAX_AGE

        self._call_arrival_held = True
        left_ms = int((self._run_started + CATCH_UP_MAX_AGE - self._now()).total_seconds() * 1000)
        self._call_deadline = self._make_timer(self._call_deadline_passed, single_shot=True,
                                               interval_ms=max(0, left_ms))
        self._call_deadline.start()
        logger.info("Calls: the %s briefing waits for the call to end (at most %d min)", self.expected_run or "new",
                    max(0, left_ms) // 60_000)

    def _release_arrival_hold(self) -> None:
        self._call_arrival_held = False
        timer, self._call_deadline = self._call_deadline, None
        if timer is not None:
            timer.stop()
            timer.deleteLater()

    def _call_deadline_passed(self) -> None:
        """The catch-up window closed while a call still held the arrival: nothing is shown; the hidden run ends."""
        if not self._call_arrival_held:
            return
        self._release_arrival_hold()
        if self.state != STATE_WAITING:
            return
        logger.info("Calls: the briefing waited past its catch-up window; nothing shown")
        self.quit()

    def _timer_chime(self) -> None:
        """A timer's or a reminder's end sound (instant_ui's), kept quiet on a call (its toast still shows)."""
        if self._call_quiet():
            logger.info("Instant: the end sound kept quiet (call)")
            return
        from . import instant_ui

        instant_ui._chime()

    def _record_buttons_on(self) -> bool:
        """Record on Home's next-meeting tile and the Day view's meeting rows: [meetings] on, nothing records."""
        return getattr(self, "meetings", None) is not None and not self._meeting_recording()

    # ---- meeting summaries (meetings part 2) ---------------------------------------------------------------

    def _meetings_now_infos(self) -> list[Any]:
        """The calendar meetings a start card may link (its "Link a calendar meeting"): those on now, the likeliest
        first (meetings_ui.meeting_rank: a real meeting before a block of time, then the start closest to now, so at
        2:52 the 3:00 call wins over the 2:00-3:00 meeting that is ending), then the rest of today's not over yet by
        their start - from the bundle's day read when there is one (the invite's guests come with it: a follow-up
        only ever goes to one of them), else from the agenda (title and times only)."""
        from . import meetings_ui
        from .ask.offers import event_span
        from .ask.prep import other_guests

        controller = getattr(self, "productivity", None)
        now = self._now()
        if controller is not None:
            try:
                day = controller.day_briefs()
                own = controller._own()
            except Exception:  # noqa: BLE001 - the agenda below
                day, own = {}, frozenset()
            found = []
            later = []
            for alias, briefs in day.items():
                for brief in briefs:
                    span = event_span(brief, now)
                    if span is None or getattr(brief, "self_response", "") == "declined":
                        continue
                    start, end = span
                    if start - meetings_ui.START_LEAD <= now < end:
                        block = bool(getattr(brief, "free", False)) or getattr(brief, "event_type", "") in (
                            "focusTime", "outOfOffice")
                        rank = meetings_ui.meeting_rank(start, now, block=block, guests=other_guests(brief, own))
                        found.append((rank, meetings_ui.meeting_info_of(alias, brief, own)))
                    elif meetings_ui.later_today(start, end, now):
                        later.append((start, meetings_ui.meeting_info_of(alias, brief, own)))
            if found or later:
                infos = [info for _rank, info in sorted(found, key=lambda item: item[0])]
                infos += [info for _start, info in sorted(later, key=lambda item: item[0])]
                return infos[:meetings_ui.LINK_MAX]
        return meetings_ui.meetings_today(self._agenda_events, now)

    def _meeting_info_for_event(self, event: Any) -> Any:
        """A calendar event of the agenda (Home's next-meeting tile, a Day view row) as the start card's MeetingInfo:
        with its invite from the bundle's day read when that has the same event (title and start), else its title
        and times only."""
        from . import meetings as mt
        from . import meetings_ui

        controller = getattr(self, "productivity", None)
        if controller is not None:
            try:
                day = controller.day_briefs()
                own = controller._own()
            except Exception:  # noqa: BLE001 - title and times only
                day, own = {}, frozenset()
            title = " ".join(str(getattr(event, "title", "") or "").split()).casefold()
            for alias, briefs in day.items():
                for brief in briefs:
                    same = brief.start is not None and event.start is not None and brief.start == event.start
                    if same and " ".join(str(brief.title or "").split()).casefold() == title:
                        return meetings_ui.meeting_info_of(alias, brief, own)
        return mt.MeetingInfo(getattr(event, "title", ""), getattr(event, "start", None), getattr(event, "end", None))

    def _record_next_meeting(self) -> None:
        """Record on Home's next-meeting tile: the start card opens linked to that meeting (unticked); it never
        records."""
        meetings = getattr(self, "meetings", None)
        event = self._next_meeting_event
        if meetings is None or event is None or self.state == STATE_QUITTING:
            return
        meetings.open_start_card(self._meeting_info_for_event(event))
        logger.info("Home's next-meeting tile: the start card opened")

    def _record_agenda_row(self, key: str) -> None:
        """Record on a Day view meeting row: the start card opens linked to that meeting (unticked); it never
        records."""
        meetings = getattr(self, "meetings", None)
        event = self._agenda_record.get(key)
        if meetings is None or event is None or self.state == STATE_QUITTING:
            return
        meetings.open_start_card(self._meeting_info_for_event(event))
        logger.info("Day view: the start card opened from a meeting row")

    def _start_meeting_summary(self, job: Any, origin: str) -> str:
        """The meetings controller's summary runner: one planner mode run on the owner's own Claude Code (Ask's
        engine: never an API key), in the background - no YOU entry, nothing paused or said. "busy" while another
        request runs or a Google sign-in is open (it waits and starts when the Ask is free)."""
        from .meetings_ui import SUMMARY_BUSY, SUMMARY_OFF, SUMMARY_STARTED

        ask = self.ask
        if ask is None or self.state == STATE_QUITTING:
            return SUMMARY_OFF
        if ask.busy or self._ask_blocked():
            return SUMMARY_BUSY
        request = ModeRequest(MODE_MEETING, origin, payload=job)
        return SUMMARY_STARTED if ask.submit_mode(request, MEETING_SUMMARY_WORDS) else SUMMARY_BUSY

    def _pump_summaries(self) -> None:
        meetings = getattr(self, "meetings", None)
        if meetings is not None and self.state != STATE_QUITTING:
            meetings.pump_summaries()

    def _on_meeting_outcome(self, outcome: Any) -> None:
        """A summary run ended: the meetings controller keeps the summary (or the failure, Retry); its follow-up
        drafts go under ASK as approval cards (nothing is sent without Send), its notes wait under MEMORY for
        Keep (nothing is kept without it); one Transcript entry with Open the summary (never the title); one
        ACTIVITY row of counts."""
        meetings = getattr(self, "meetings", None)
        if meetings is None:
            return
        # A run that stopped before it named its meeting (an unexpected error, the planner busy) is the running
        # summary's: it always ends there, so the meeting gets Retry and the next summary can start.
        meeting_id = str(getattr(outcome, "target", "") or meetings.summary_running() or "")
        if not meeting_id:
            return
        summary = meetings.on_summary(outcome, self._ask_task_id, meeting_id=meeting_id)
        if summary is not None:
            self._take_ask_cards(list(outcome.cards))
            notes = [self._meeting_note_offer(text) for text in summary.memory]
            # Summarise again: the new summary's cards start fresh - the earlier summary's draft and block cards
            # and notes still waiting go (a decided one keeps its result: nothing sent or added is redone).
            retired = self._retire_meeting_cards(meeting_id, keep={card.id for card in outcome.cards},
                                                 keep_notes=set(notes))
            if any(retired):
                logger.info("Meeting %s: %d earlier card(s) and %d note(s) retired for the new summary", meeting_id,
                            *retired)
            self._meeting_cards[meeting_id] = tuple(card.id for card in outcome.cards)
            self._meeting_notes[meeting_id] = notes
            drafts = sum(1 for card in outcome.cards if not card.error)
            message = f"Meeting: summary ready, {_plural(drafts, 'follow-up draft')}"
            if outcome.refused:
                message += f" ({outcome.refused} refused)"
            sub = [f"{outcome.duration_ms / 1000:.1f} s", _plural(outcome.runs, "planner run")]
            self._activity(hud.TAG_ASK, message, f" {DOT} ".join(sub))
            link = (MEETING_OPEN_TEXT, f"{MEETING_SUMMARY_LINK}{meeting_id}")
            self._jarvis(MEETING_READY_ENTRY, tone=hud.TONE_DONE,
                         sub=f"meeting summary {DOT} {_plural(drafts, 'follow-up draft')}" if drafts
                         else "meeting summary", link=link)
            logger.info("Meeting %s: %d card(s) shown under ASK (%d refused), %d note(s) offered", meeting_id,
                        len(outcome.cards), outcome.refused, sum(1 for item in self._meeting_notes[meeting_id] if item))
        elif outcome.kind not in ("busy",):
            self._activity(hud.TAG_STOP, "Meeting: the summary was not written",
                           _short(outcome.message or outcome.kind))
        if meetings.stage.showing_summary() == meeting_id:
            self._render_meeting_summary(meeting_id)
        self._refresh_actions_ui()

    def _on_meeting_summary_changed(self, meeting_id: str) -> None:
        meetings = getattr(self, "meetings", None)
        if meetings is not None and meetings.stage.showing_summary() == meeting_id:
            self._render_meeting_summary(meeting_id)

    def _on_meeting_deleted(self, meeting_id: str) -> None:
        """Delete removes the meeting's audio, transcript and summary at once: its follow-up drafts and block cards
        still waiting (not held, not on their way, not decided) leave NEEDS YOUR OK, and its notes still waiting
        leave MEMORY's suggestions. A decided card keeps its result."""
        gone, notes = self._retire_meeting_cards(meeting_id)
        logger.info("Meeting %s: deleted with %d waiting card(s) and %d note(s)", meeting_id, gone, notes)

    def _retire_meeting_cards(self, meeting_id: str, *, keep: set[str] | frozenset[str] = frozenset(),
                              keep_notes: set[int] | frozenset[int] = frozenset()) -> tuple[int, int]:
        """A meeting's follow-up drafts and block cards still waiting (not held, not on their way, not decided)
        leave NEEDS YOUR OK and its notes still waiting leave MEMORY's suggestions - but ``keep`` / ``keep_notes``
        (a new summary's own). A decided card keeps its result. The meeting's cards and notes are forgotten.
        Returns (cards, notes) counted as before: those that went, and the meeting's waiting notes."""
        ids = set(self._meeting_cards.pop(meeting_id, ()))
        ids |= {card_id for card_id in self._meeting_blocks.pop(meeting_id, {}).values() if card_id}
        hold = self._send_hold.action.id if self._send_hold is not None else ""
        gone = {card_id for card_id in ids - set(keep) if card_id not in self._jobs and card_id != hold
                and not self._store.is_decided(card_id)}
        if gone:
            self._set_source(SOURCE_ASK, [action for action in self._source_lists[SOURCE_ASK] if action.id not in gone])
            self._refresh_actions_ui()
        notes = {item for item in self._meeting_notes.pop(meeting_id, []) if item} - set(keep_notes)
        if notes and any(item.id in notes for item in self._memory_suggestions):
            self._memory_suggestions = [item for item in self._memory_suggestions if item.id not in notes]
            self._render_memory()
        return len(gone), len(notes)

    def _open_meeting_summary(self, meeting_id: str) -> None:
        """The Transcript's Open the summary: the Meetings screen with that summary."""
        meetings = getattr(self, "meetings", None)
        if meetings is None or self.state == STATE_QUITTING:
            return
        self.window.reading.set_tab(SCREEN_MEETINGS)
        meetings.open_summary(meeting_id)

    def _meeting_card_ids(self, meeting_id: str, summary: Any, record: Any) -> list[str]:
        """The follow-up drafts' card ids, one per follow-up in order: this session's, else made again from
        summary.json (each line checked again against the invite: validate.to_cards with FollowupCheck); a card
        not decided yet goes back under ASK. A meeting not linked to a calendar meeting has none."""
        from .ask import meeting_summary as ms

        if not record.linked:
            return []                                # not linked to a calendar meeting: no guests, no drafts
        known = self._meeting_cards.get(meeting_id, ())
        if len(known) == len(summary.follow_ups):
            return list(known)
        alias = record.alias or DEFAULT_ACCOUNT
        labels = ms.guest_labels(tuple(ms.MeetingGuest(name, address) for name, address in record.invite))
        cards = ms.followup_cards(summary, labels, alias=alias, aliases=tuple(self.config.accounts),
                                  can_send=alias in self._senders, now=self._now(),
                                  link_hosts=self.config.actions.link_hosts, meeting_id=meeting_id).cards
        fresh = [card for card in cards if self.window.reading.approvals.card(card.id) is None
                 and not self._store.is_decided(card.id)]
        if fresh:
            self._take_ask_cards(fresh)
            self._refresh_actions_ui()
        ids = tuple(card.id for card in cards)
        self._meeting_cards[meeting_id] = ids
        return list(ids)

    def _render_meeting_summary(self, meeting_id: str) -> None:
        """The summary view with what the app knows: each draft's card (lent while it shows) or where it stands,
        each of your items' block card, each note's state (Memory's Keep / Dismiss)."""
        from . import meeting_summary_view as sv

        meetings = getattr(self, "meetings", None)
        if meetings is None or self.state == STATE_QUITTING:
            return
        record = meetings.store.load(meeting_id)
        summary = meetings.summary_of(meeting_id) if record is not None else None
        if record is None or summary is None:
            return
        approvals = self.window.reading.approvals
        follow: list[tuple[str, str]] = []
        for card_id in self._meeting_card_ids(meeting_id, summary, record):
            if approvals.card(card_id) is not None:
                follow.append(("", card_id))
                continue
            saved = self._store.get(card_id) or {}
            words = {STATUS_SENT: "Sent", STATUS_DENIED: "Dismissed", STATUS_HELD: "Sending"}.get(
                str(saved.get("status") or ""), "No longer listed")
            follow.append((words, card_id))
        blocks: dict[int, tuple[str, str]] = {}
        for index, card_id in self._meeting_blocks.get(meeting_id, {}).items():
            saved = str((self._store.get(card_id) or {}).get("status") or "") if card_id else ""
            listed = bool(card_id) and approvals.card(card_id) is not None
            if not card_id:
                blocks[index] = (sv.BLOCK_NO_TIME, "")
            elif saved in (STATUS_CREATED, STATUS_EXISTS) or (saved in (STATUS_RUNNING, STATUS_UNKNOWN)
                                                             and not listed):
                blocks[index] = (sv.BLOCK_ADDED, card_id)        # its card's own Add (the card keeps its Undo)
            elif saved == STATUS_DENIED:
                blocks[index] = (sv.BLOCK_DISMISSED, card_id)
            elif listed:
                blocks[index] = (sv.BLOCK_PROPOSED, card_id)
            # an undecided card no longer listed (pushed out by later Ask cards): Add block proposes a new one
        notes = self._meeting_note_states(meeting_id, summary)
        meetings.render_summary(meeting_id, blocks=blocks, follow_ups=follow, notes=notes)
        self.window.reading._schedule_moment_sync()   # the draft and block cards are lent to the view

    def _meeting_note_states(self, meeting_id: str, summary: Any) -> list[str]:
        """Each suggested note: pending (Keep / Dismiss under MEMORY too), kept, dismissed, or off (no Memory). A
        note neither pending, kept nor dismissed (Jarvis restarted since) waits again, quietly."""
        from . import meeting_summary_view as sv
        from .memory import check_suggestion

        store = self.memory_store
        if store is None or store.read_only:
            return [sv.NOTE_OFF for _text in summary.memory]
        ids = list(self._meeting_notes.get(meeting_id, []))
        ids += [0] * (len(summary.memory) - len(ids))
        pending = {item.id for item in self._memory_suggestions}
        states = []
        for index, text in enumerate(summary.memory):
            if ids[index] in pending:
                states.append(sv.NOTE_PENDING)
            elif store.duplicate_of(text) is not None:
                states.append(sv.NOTE_KEPT)
            elif check_suggestion(text, index=None, command="", titles=[text],
                                  dismissed=tuple(store.dismissed())) == "dismissed":
                states.append(sv.NOTE_DISMISSED)
            else:
                ids[index] = self._meeting_note_offer(text)
                states.append(sv.NOTE_PENDING if ids[index] else sv.NOTE_DISMISSED)
        self._meeting_notes[meeting_id] = ids
        return states

    def _meeting_note_offer(self, text: str) -> int:
        """A summary's note as a suggestion waiting under MEMORY (quietly: no Transcript entry); the same note
        already waiting (from an Ask, say) is that one. Its id (0: not offered - kept already, or refused)."""
        folded = " ".join(text.casefold().split())
        waiting = next((item.id for item in self._memory_suggestions
                        if " ".join(item.text.casefold().split()) == folded), 0)
        return waiting or self._offer_memory_suggestion(text, quiet=True)

    def _meeting_note_id(self, meeting_id: str, index: int) -> int:
        ids = self._meeting_notes.get(meeting_id, [])
        return ids[index] if 0 <= index < len(ids) else 0

    def _on_meeting_keep_note(self, meeting_id: str, index: int) -> None:
        """Keep on a suggested note: Memory's own Keep (the note is kept only now, on this click)."""
        suggestion_id = self._meeting_note_id(meeting_id, index)
        if suggestion_id:
            self._on_memory_suggestion_saved(suggestion_id)
        self._render_meeting_summary(meeting_id)

    def _on_meeting_dismiss_note(self, meeting_id: str, index: int) -> None:
        """Dismiss on a suggested note: Memory's own Dismiss."""
        suggestion_id = self._meeting_note_id(meeting_id, index)
        if suggestion_id:
            self._on_memory_suggestion_dismissed(suggestion_id)
        self._render_meeting_summary(meeting_id)

    def _on_meeting_add_block(self, meeting_id: str, index: int) -> None:
        """Add block on one of the owner's action items: a Calendar card (MEETING . CALENDAR) for the first free
        half hour Jarvis sees on the agenda, under ASK and under the item - nothing is added until that card's own
        Add (and Undo takes it back). Nothing at all happens without this click, and never for a meeting in person
        or not linked to a calendar meeting (meetings_ui.blocks_allowed)."""
        from .ask import meeting_summary as ms
        from .ask.context import ContextIndex
        from .ask.validate import to_cards
        from .meetings_ui import blocks_allowed

        meetings = getattr(self, "meetings", None)
        summary = meetings.summary_of(meeting_id) if meetings is not None else None
        if summary is None or not 0 <= index < len(summary.actions) or not summary.actions[index].mine:
            return
        record = meetings.store.load(meeting_id)
        if record is None or not blocks_allowed(record):
            return                                   # in person or not linked: no Add block (owner decision)
        earlier = self._meeting_blocks.get(meeting_id, {}).get(index)
        if earlier and (self.window.reading.approvals.card(earlier) is not None
                        or str((self._store.get(earlier) or {}).get("status") or "") not in ("", STATUS_FAILED)):
            return                                   # one block card per item (it shows below, or it was decided)
        item = summary.actions[index]
        now = self._now()
        busy = [(event.start, event.end) for event in self._agenda_events or ()
                if event.start is not None and event.end is not None]
        productivity = self.config.productivity
        slot = ms.free_block(busy, now, minutes=MEETING_BLOCK_MINUTES, day_start=productivity.day_start,
                             day_end=productivity.day_end, due=item.due)
        blocks = self._meeting_blocks.setdefault(meeting_id, {})
        if slot is None:
            blocks[index] = ""
            logger.info("Meeting %s: no free half hour for a block", meeting_id)
            self._render_meeting_summary(meeting_id)
            return
        title = ms.block_title(item.what)
        line = f"Calendar: {title} | {slot[0]:%Y-%m-%d %H:%M}-{slot[1]:%H:%M} | | | {MEETING_BLOCK_NOTES}"
        made = to_cards([line], ContextIndex(), now=now, link_hosts=self.config.actions.link_hosts,
                        kinds=frozenset({CALENDAR}), mode=MODE_MEETING, max_cards=1)
        card = made.cards[0] if made.cards else None
        if card is None or card.error:
            blocks[index] = ""
            self._render_meeting_summary(meeting_id)
            return
        self._take_ask_cards([card])
        blocks[index] = card.id
        logger.info("Meeting %s: a block was proposed for one of your action items", meeting_id)
        self._refresh_actions_ui()
        self._render_meeting_summary(meeting_id)

    def _record_offer_info(self, offer: Any, link_id: str, question: str, entry: int) -> offer_view.OfferInfo:
        """Home's tile for a record offer (memory only): the meeting's time, title, account and guest count; its
        commit only opens the start card."""
        try:
            minutes = math.ceil((offer.start - self._now()).total_seconds() / 60)
        except TypeError:
            minutes = 0
        when = format_time(self._offer_wall(offer.start), hour24=self.config.display.hour24)
        kicker = f"{when} {DOT} IN {minutes} MIN" if minutes > 0 else f"{when} {DOT} NOW"
        guests = max(0, int(getattr(offer, "guests", 0) or 0))
        alias = str(getattr(offer, "alias", "") or "")
        who = f"{guests} guest{'' if guests == 1 else 's'}"
        meta = (f"{alias.capitalize()} {DOT} {who}" if alias else who, "Nothing records until you tick and click "
                "Start.")
        title = f"Record {getattr(offer, 'event_title', '') or '(No title)'}?"
        return offer_view.OfferInfo(int(offer.id), "record", link_id, kicker, title, RECORD_TILE_COMMIT, meta,
                                    question, entry)

    def _record_offer_link(self, offer: Any, state: str) -> None:
        """The record offer's link: the start card opens linked to that meeting (unticked, every time); it never
        records - only the card's Start does, after the owner's consent tick. An offer gone since says so."""
        from . import meetings as mt
        from .meetings_ui import meeting_info_of

        meetings = getattr(self, "meetings", None)
        controller = self.productivity
        if state or meetings is None or controller is None:
            logger.info("Record offer link: %s", state or "gone")
            return
        brief = getattr(offer, "brief", None)
        try:
            own = controller._own()
        except Exception:  # noqa: BLE001
            own = frozenset()
        info = (meeting_info_of(offer.alias, brief, own) if brief is not None else
                mt.MeetingInfo(getattr(offer, "event_title", ""), getattr(offer, "start", None)))
        controller.record_used(offer.id)
        meetings.open_start_card(info)
        logger.info("Record offer link: the start card opened")

    def _create_productivity(self) -> Any:
        """Jarvis's own day read and his offers (productivity_ui.ProductivityController): only while
        the bundle is on and Ask exists; None otherwise (nothing is read, offered or timed). An offer
        never acts: its link starts the plan or the brief, as a click-started run."""
        self._offer_running = 0            # the offer whose click started the running plan or brief
        self._offers_not_now: set[int] = set()     # offers put away on Home with Not now (memory only)
        self._offer_entries: dict[int, int] = {}   # offer id -> its JARVIS entry (memory only)
        # Follow-ups (memory only): link counters -> (ThreadTarget, subject, row id), the accounts behind
        # the fix lines' links, the draft running now, the open menus and dialog, the counts last shown.
        self._nudge_links: dict[int, tuple[Any, str, str]] = {}
        self._nudge_seq = 0
        self._fu_aliases: dict[int, str] = {}
        self._nudge_running: tuple[Any, str, str, str, str] | None = None   # target, row id, subject, words, replaced
        self._followup_menu: QMenu | None = None
        self._nudge_dialog: Any = None
        self._followups_shown: tuple[int, int] | None = None
        self._prod_hint_checked = False    # assistant.json's prod_hint_shown was looked at (R34)
        productivity = getattr(self.config, "productivity", None)
        if self.ask is None or not getattr(productivity, "enabled", False):
            return None
        from .prepseries import SERIES_FILE, SeriesStore
        from .productivity_ui import ProductivityController

        sources = getattr(getattr(self.ask, "planner", None), "sources", None)
        if sources is None:
            from .ask.planner import GoogleSources

            sources = GoogleSources(self.config, self._calendars, self._senders)
        try:
            series: Any = SeriesStore(self.config.data_dir / SERIES_FILE)
        except Exception as exc:  # noqa: BLE001 - offers come without the ignored-series counts
            logger.warning("Could not read the ignored meeting series (%s)", type(exc).__name__)
            series = None
        from .followups import FOLLOWUPS_FILE, HiddenStore

        try:
            hidden: Any = HiddenStore(self.config.data_dir / FOLLOWUPS_FILE)
        except Exception as exc:  # noqa: BLE001 - nothing is hidden then
            logger.warning("Could not read the hidden follow-ups (%s)", type(exc).__name__)
            hidden = None
        try:
            controller = ProductivityController(
                self.config, sources=sources, live=self.live, now=self._now, activity=self._prod_activity,
                facts=self._prod_facts, ask_state=self._prod_ask_state, inputs=self._mode_inputs,
                known_recipient=self._history.knows, prefs=self._prefs_store(), hidden=hidden,
                series=series, refresh_caps=self._prod_refresh_caps,
                signing_in=self._signing_in, run_state=self.run_state, caps=lambda: getattr(self.ask, "caps", None),
                parent=self, inline=PROD_INLINE)
        except Exception as exc:  # noqa: BLE001 - the app works without the offers
            logger.warning("Could not set up the productivity offers (%s)", type(exc).__name__)
            return None
        controller.offerPosted.connect(self._on_offer_posted)
        controller.offerPosted.connect(self._sync_offers_waiting)
        controller.offerRetired.connect(self._sync_offers_waiting)
        controller.offerSpeak.connect(self._on_offer_speak)
        controller.offerRetired.connect(self._on_offer_retired)
        controller.offerChanged.connect(self._on_offer_changed)
        controller.offerChanged.connect(self._sync_offers_waiting)
        controller.offerUnsaid.connect(self._on_offer_unsaid)
        controller.dayChanged.connect(self._update_done_tooltip)
        controller.ticked.connect(self._on_prod_ticked)
        controller.followupsChanged.connect(self._on_followups_changed)
        stage = self.window.reading.followups_stage
        stage.followupActivated.connect(self._on_followup_activated)
        stage.followupsLinkClicked.connect(self._on_followups_link)
        stage.followupsMenuRequested.connect(self._on_followups_menu)
        stage.draftRequested.connect(self._on_followup_draft)
        stage.wordsRequested.connect(self._words_row)
        stage.hideRequested.connect(self._on_followup_hide)
        stage.openRequested.connect(self._open_row)
        self.window.visibilityChanged.connect(self._prod_sync)
        return controller

    def _prod_call(self, name: str, *args: Any, **kwargs: Any) -> Any:
        """One hook on the bundle's controller (when there is one): its answer, None without one or
        on an error; it never stops the app."""
        controller = getattr(self, "productivity", None)
        if controller is None or self.state == STATE_QUITTING:
            return None
        try:
            return getattr(controller, name)(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - the offers are optional
            logger.warning("Productivity: a %s hook failed (%s)", name, type(exc).__name__)
            return None

    def _prod_sync(self) -> None:
        """The bundle's timer follows the reading screen: visible, minimized or off (spec 15). When the
        reading screen goes away (hidden WAITING, the prompt) or is minimized, an offer's sentence still
        queued that may not be said there is taken back (offerUnsaid, 4.1 / 4.2); it is held and may be
        said once the screen is back, in its window."""
        controller = getattr(self, "productivity", None)
        if controller is None:
            return
        self._prod_call("sync")
        self._update_done_tooltip()

    def _prod_activity(self) -> str:
        """"visible": the reading screen is up and in sight; "minimized": the reading screen minimized - or Jarvis on
        the desktop HUD (its offers take the toast path; Phase 2-3: none in focus mode or while in control); "off":
        anything else (hidden WAITING, the prompt, quitting) - and while focus mode runs (P2.5: the offers are held,
        back when it ends)."""
        window = self.window
        if self._focus_quiet():
            return "off"
        if self.state == STATE_READING and not self._shut_down and self._hud_active():
            return "minimized"
        if self.state != STATE_READING or self._shut_down or not window.isVisible():
            return "off"
        if window.isMinimized():
            return "minimized"
        return "visible" if window.is_reading_view() else "off"

    def _prod_facts(self) -> Any:
        """What the offers' quiet rules need at a tick (memory only; the lock is polled, R18)."""
        from .ask.offers import QuietFacts

        assistant = self.config.assistant
        try:
            muted = bool(self.voice.muted)
            speaking = bool(self.voice.speaking)
        except Exception:  # noqa: BLE001 - unknown: as if muted
            muted, speaking = True, False
        playing = self.state == STATE_READING and self.player.state in (PLAYING, WAITING)
        busy = bool(self.ask is not None and self.ask.busy) or speaking or bool(self._utterance)
        return QuietFacts(activity=self._prod_activity(), locked=self._locked_now(),
                          speak_ok=bool(assistant.speak and assistant.speak_replies) and not muted
                          and not self._meeting_recording() and not self._call_quiet(), playing=playing,
                          card_busy=self._send_hold is not None or bool(self._jobs), busy=busy)

    def _prod_ask_state(self) -> tuple[bool, bool, float]:
        """(Claude Code ready, the cached caps allow a bundle run, the caps' age in seconds): memory
        only, never a file or a request (R13)."""
        from .ask.offers import caps_ok

        ask = self.ask
        if ask is None:
            return False, False, math.inf
        ready = bool(getattr(getattr(ask, "ready", None), "ok", False))
        return ready, caps_ok(getattr(ask, "caps", None), self._prod_reserve()), float(ask.caps_age())

    def _prod_reserve(self) -> int:
        """[productivity] reserve_ask_runs as a bundle run keeps it (usage.reserve_kept: never so many
        that [ask] max_per_hour has no room for the run itself), so an offer is posted exactly when
        its click could run (pure arithmetic; no file)."""
        reserve = int(getattr(self.config.productivity, "reserve_ask_runs", 3))
        usage = getattr(getattr(self.ask, "planner", None), "usage", None)
        kept = getattr(usage, "reserve_kept", None)
        if callable(kept):
            try:
                return int(kept(reserve))
            except Exception:  # noqa: BLE001 - the config's own limit below
                pass
        return max(0, min(reserve, int(self.config.ask.max_per_hour) - 1))

    def _prod_refresh_caps(self) -> None:
        """An old cached CapCheck is asked for again on the ask thread (no model request)."""
        if self.ask is not None:
            self.ask.refresh(full=False)

    def _offer_wall(self, moment: datetime | None) -> datetime:
        """``moment`` (now when None) as a wall time in the zone of the bundle's last day read."""
        moment = moment or self._now()
        zone = self.productivity.day_zone() if self.productivity is not None else ""
        return wall_in_zone(moment, zone) if zone else moment.replace(tzinfo=None)

    def _offer_entry_text(self, offer: Any) -> str:
        address = self.config.assistant.address
        if offer.kind == "record" and offer.start is not None:
            from .meetings_ui import record_offer_text

            minutes = int(round((offer.start - offer.posted_at).total_seconds() / 60))
            return record_offer_text(offer.event_title, self._offer_wall(offer.start), offer.alias, minutes,
                                     offer.guests, hour24=self.config.display.hour24)
        if offer.kind != "prep" or offer.start is None:
            return plan_offer_text(address)
        minutes = max(0, int(round((offer.start - offer.posted_at).total_seconds() / 60)))
        return prep_offer_text(offer.event_title, self._offer_wall(offer.start), offer.alias, minutes, offer.guests,
                               address, hour24=self.config.display.hour24)

    def _on_offer_posted(self, offer: Any) -> None:
        """An offer: one JARVIS entry with its one link and its cost (never raised, restored or
        focused); a minimized prep offer flashes the taskbar button - never on the desktop HUD, where
        the window is hidden and the toast carries the offer. Nothing is read or run."""
        if self.state == STATE_QUITTING:
            return
        self._show_prod_hint()   # the one-time hint first, so the offer is the newest entry
        link_text = {"prep": PREP_OFFER_LINK, "record": RECORD_OFFER_LINK}.get(offer.kind, PLAN_OFFER_LINK)
        entry = self._jarvis(self._offer_entry_text(offer), tone=hud.TONE_IDLE, sub=offer.sub,
                             link=(link_text, f"{OFFER_LINK}{offer.id}"))
        self._prod_call("set_entry", offer.id, entry)
        self._offer_entries[offer.id] = entry
        while len(self._offer_entries) > 64:   # memory only: the oldest go
            self._offer_entries.pop(next(iter(self._offer_entries)))
        if offer.group and offer.id != offer.group[0] and offer.group[0] in self._offer_entries:
            # Back-to-back meetings offered together: read from the first one (R51).
            self.window.reading.conversation.follow_from(self._offer_entries[offer.group[0]])
        if offer.flash:
            if not self._hud_active():   # on the desktop HUD nothing of the hidden window's flashes: the toast says it
                try:
                    QApplication.alert(self.window, 0)   # the taskbar button flashes; the window stays where it is
                except Exception as exc:  # noqa: BLE001
                    logger.debug("No taskbar flash (%s)", type(exc).__name__)
            if offer.kind == "prep" and offer.start is not None:
                # The toast's Prepare brief only opens Home with the offer's tile: its own click prepares.
                minutes = max(0, int(round((offer.start - offer.posted_at).total_seconds() / 60)))
                self._post_toast(states_view.toast_prep_line(offer.event_title, minutes,
                                                             self.config.assistant.address),
                                 states_view.PREP_TEXT, TOAST_PREP)

    def _sync_offers_waiting(self, *_args: Any) -> None:
        """Offers that wait for the owner's answer count as Home's needs you; the newest one is Home's ONE
        amber tile (its commit is the offer's own link) and its question the resting line."""
        controller = getattr(self, "productivity", None)
        try:
            offers = tuple(controller.open_offers()) if controller is not None else ()
        except Exception:  # noqa: BLE001 - unknown: none
            offers = ()
        self.window.reading.set_offers([self._offer_info(offer) for offer in offers])

    def _offer_info(self, offer: Any) -> offer_view.OfferInfo:
        """Home's tile for one offer (memory only): the plan offer's fixed words, or the meeting's time,
        minutes left, title, account and guest count (what its Transcript entry says; nothing is read)."""
        offer_id = int(getattr(offer, "id", 0))
        entry = self._offer_entries.get(offer_id, 0) or int(getattr(offer, "entry_id", 0) or 0)
        question = str(getattr(offer, "speech", "") or "")
        link_id = f"{OFFER_LINK}{offer_id}"
        start = getattr(offer, "start", None)
        if getattr(offer, "kind", "") == "record" and start is not None:
            return self._record_offer_info(offer, link_id, question, entry)
        if getattr(offer, "kind", "") != "prep" or start is None:
            return offer_view.OfferInfo(offer_id, "plan", link_id, offer_view.PLAN_KICKER, offer_view.PLAN_TITLE,
                                        PLAN_OFFER_LINK, (offer_view.PLAN_META,), question, entry)
        try:
            minutes = math.ceil((start - self._now()).total_seconds() / 60)
        except TypeError:   # one of them without a zone: the minutes as posted
            minutes = int(getattr(offer, "lead_minutes", 0) or 0)
        when = format_time(self._offer_wall(start), hour24=self.config.display.hour24)
        kicker = f"{when} {DOT} IN {minutes} MIN" if minutes > 0 else f"{when} {DOT} NOW"
        guests = max(0, int(getattr(offer, "guests", 0) or 0))
        alias = str(getattr(offer, "alias", "") or "")
        who = f"{guests} guest{'' if guests == 1 else 's'}"
        meta = (f"{alias.capitalize()} {DOT} {who}" if alias else who, offer_view.PREP_META)
        title = getattr(offer, "event_title", "") or "(No title)"
        return offer_view.OfferInfo(offer_id, "prep", link_id, kicker, title, PREP_OFFER_LINK, meta, question, entry)

    def _on_offer_not_now(self, offer_id: int) -> None:
        """An offer tile's Not now (Home only): its sentence is not said any more (text only, never
        retried); its Transcript link stays until it expires. Nothing is read or run."""
        self._offers_not_now.add(int(offer_id))
        while len(self._offers_not_now) > 64:   # memory only
            self._offers_not_now.pop()
        self._voice_call("cancel_key", f"{OFFER_LINK}{offer_id}")
        logger.info("Offer %d: not now (put away on Home)", int(offer_id))

    def _on_offer_speak(self, offer: Any) -> None:
        """The offer's one sentence (times and counts only; KIND_NOTICE, key offer:<id>). It counts as
        spoken only when the voice starts it (_on_voice_speaking, R26). One put away with Not now is not
        said (text only)."""
        if offer.id in getattr(self, "_offers_not_now", ()) or not self._say(KIND_NOTICE, offer.speech,
                                                                              key=f"{OFFER_LINK}{offer.id}"):
            self._prod_call("speech_failed", offer.id)

    def _on_offer_retired(self, offer: Any, how: str) -> None:
        """The offer's entry loses its link: expired, planned, ended, or its brief is below (R50)."""
        self._voice_call("cancel_key", f"{OFFER_LINK}{offer.id}")
        if self.state == STATE_QUITTING or not offer.entry_id:
            return
        hour24 = self.config.display.hour24
        if offer.kind == "record":
            from .meetings_ui import record_offer_gone_text, record_offer_used_text

            text = (record_offer_used_text(self._offer_wall(offer.read_at), hour24) if how == "used" else
                    record_offer_gone_text(offer.event_title, self._offer_wall(offer.start), hour24))
            entry = self.window.reading.conversation.entry(offer.entry_id)
            if entry is not None:
                entry.set_content(text=text, sub="", link_text="", link_id="")
            return
        if how == "planned":
            text = plan_offer_planned_text(self._offer_wall(None), hour24)
        elif how == "expired":
            text = plan_offer_expired_text(self._offer_wall(offer.posted_at), hour24)
        elif how == "used":
            text = brief_ready_text(self._offer_wall(offer.read_at), hour24)
        else:
            text = prep_offer_ended_text(offer.event_title, self._offer_wall(offer.start), hour24)
        conversation = self.window.reading.conversation
        if how in ("planned", "used"):   # the owner just acted: the conversation follows as for any answer
            conversation.update(offer.entry_id, text=text, sub="", link_text="", link_id="")
            return
        entry = conversation.entry(offer.entry_id)   # a timer's change: an owner reading above stays there
        if entry is not None:
            entry.set_content(text=text, sub="", link_text="", link_id="")

    def _on_offer_unsaid(self, offer: Any) -> None:
        """The offer's queued sentence is taken from the voice before it started: the reading screen
        went away, the window was minimized or the session locked (it is held), or a later read found
        its meeting moved or cancelled (text only)."""
        self._voice_call("cancel_key", f"{OFFER_LINK}{offer.id}")

    def _on_offer_changed(self, offer: Any) -> None:
        """The offer's sub line, re-validated on a tick (R49); the view stays where the owner is."""
        if offer.entry_id and self.state != STATE_QUITTING:
            entry = self.window.reading.conversation.entry(offer.entry_id)
            if entry is not None:
                entry.set_content(sub=offer.sub)

    def _offer_link(self, number_text: str) -> None:
        """"Plan my day" / "Prepare brief": the plan or the brief as a click-started run (the bar's
        text stays, R23). Everything is checked again inside the run before anything is read. A gone
        link does nothing; one that expired since the last tick says so at once (its entry changes;
        a prep offer's meeting that ended: "That meeting has ended, sir."), with no read; a click
        while busy is refused and the link stays (4.1)."""
        try:
            number = int(number_text)
        except ValueError:
            return
        controller = self.productivity
        if controller is None or self.ask is None or self.state == STATE_QUITTING:
            logger.info("Offer link: gone")
            return
        offer, state = controller.link(number)
        if offer is not None and offer.kind == "record":
            self._record_offer_link(offer, state)
            return
        if state == "ended":
            text = prep_no_run_text("ended", self.config.assistant.address)
            self._jarvis(text, tone=hud.TONE_WARN, sub="nothing was read")
            self._prep_say(text)
            return
        if offer is None or state:
            return
        if offer.kind == "prep" and offer.event is not None and offer.start is not None:
            when = format_time(self._offer_wall(offer.start), hour24=self.config.display.hour24)
            words = f"{PREP_OFFER_LINK}: {offer.event_title or '(No title)'} at {when} ({offer.alias})"
            request = ModeRequest(MODE_PREP, ORIGIN_OFFER, event=offer.event, offer_id=offer.id)
        else:
            words = PLAN_OFFER_WORDS
            request = ModeRequest(MODE_PLAN, ORIGIN_OFFER, part=PART_DAY, offer_id=offer.id)
        if not self.ask.submit_mode(request, words):
            logger.info("Offer link: busy")
            return
        controller.use_offer(offer.id)
        self._voice_call("cancel_key", f"{OFFER_LINK}{offer.id}")
        self._offer_running = offer.id

    def _record_planned(self, outcome: Any) -> None:
        """A plan with at least one valid block: its day's AM slot counts as planned (today's, or
        tomorrow's for an evening "plan tomorrow", R29); an open plan offer for it is retired."""
        day = getattr(outcome, "plan_for", None)
        if day is None:
            return
        key = f"{day:%Y-%m-%d} AM"
        if self.productivity is not None:
            self._prod_call("planned", key)
        elif self.run_state is not None:
            self.run_state.record_planned(key)

    def _offer_outcome(self, outcome: Any) -> None:
        """A plan or brief ended: a brief started from a prep offer turns that offer's entry into
        "Brief ready below" (R50); any brief starts its recurring series' count afresh (R38)."""
        offer_id, self._offer_running = self._offer_running, 0
        brief = getattr(outcome, "brief", None) if outcome.ok else None
        if brief is None:
            return
        self._prod_call("on_brief", brief)
        if offer_id:
            self._prod_call("brief_ready", offer_id, self._now())

    def _update_done_tooltip(self) -> None:
        """Done says prep offers stop while a meeting with other guests remains today (R34)."""
        controller = getattr(self, "productivity", None)
        settings = getattr(self.config, "productivity", None)
        text = ""
        if controller is not None and getattr(settings, "prep_offers", False) and self.state == STATE_READING:
            try:
                if controller.guest_meeting_left_today(self._now()):
                    text = DONE_PREP_TOOLTIP
            except Exception as exc:  # noqa: BLE001
                logger.debug("Done tooltip unchanged (%s)", type(exc).__name__)
        self.window.reading.set_done_tooltip(text)

    def _on_prod_ticked(self) -> None:
        self._update_done_tooltip()
        self._show_prod_hint()
        self._sync_offers_waiting()      # a prep tile's minutes left

    def _show_prod_hint(self) -> None:
        """Once (assistant.json prod_hint_shown): offers and follow-ups work while Jarvis is open or
        minimized, so minimize instead of Done (R34; never spoken)."""
        if self._prod_hint_checked or self._prod_activity() != "visible":
            return
        settings = getattr(self.config, "productivity", None)
        if not (getattr(settings, "prep_offers", False) or getattr(settings, "followups", False)):
            return
        self._prod_hint_checked = True
        prefs = self._prefs_store()
        if prefs.prod_hint_shown:
            return
        self._jarvis(prod_hint_text(self.config.assistant.address), tone=hud.TONE_IDLE)
        prefs.set_prod_hint_shown()
        logger.info("Productivity: the Done hint was shown")

    # ---- Follow-ups and nudges (the productivity bundle, B5) -------------------------------------

    def _followups_section_on(self) -> bool:
        """FOLLOW-UPS is shown (and "any follow-ups?" answered): the bundle with Ask, [productivity]
        followups, and an account set up to read mail (gmail_read). Memory and the config only."""
        controller = getattr(self, "productivity", None)
        settings = getattr(self.config, "productivity", None)
        if controller is None or not getattr(settings, "followups", False):
            return False
        if controller.scan_aliases():
            return True
        accounts = getattr(self.config, "accounts", {}) or {}
        return not self.config.ask.read_mail and any("gmail_read" in getattr(account, "features", ())
                                                     for account in accounts.values())

    def _pending_reply(self, alias: str, thread_id: str) -> ProposedAction | None:
        """An undecided Reply card (any source: the briefing, an Ask, a brief, a draft) for that account
        and thread, as its card shows it."""
        for action in self._pending_actions():
            if (action.kind == REPLY and not action.error and action.account == alias
                    and action.field("thread") == thread_id):
                return action
        return None

    def _followup_alias_link(self, prefix: str, alias: str) -> str:
        for number, known in self._fu_aliases.items():
            if known == alias:
                return f"{prefix}{number}"
        number = len(self._fu_aliases) + 1
        self._fu_aliases[number] = alias
        return f"{prefix}{number}"

    def _render_followups(self) -> None:
        """FOLLOW-UPS under DEADLINES from the controller's list (memory only): its meta, fix lines, rows
        (with "draft waiting" / "replied - checking", R31 / R47) or why it is empty; hidden while off."""
        controller = getattr(self, "productivity", None)
        reading = self.window.reading
        panel = reading.followups_stage
        if controller is None or not self._followups_section_on() or self.state == STATE_QUITTING:
            panel.set_followups(None)
            reading.set_followups_available(False)
            reading.set_followups_waiting(0)
            return
        reading.set_followups_available(True)
        view = controller.followups()
        settings = self.config.productivity
        reading.set_followups_waiting(0 if view.off else len(view.waiting))
        if view.off:
            panel.set_followups(hud.FollowupsInfo(meta=FOLLOWUPS_OFF_META, notes=(
                (FOLLOWUPS_OFF_LINE, FOLLOWUPS_ON_LINK, FOLLOWUPS_ON),), shown=int(settings.followups_shown)))
            return
        notes: list[tuple[str, str, str]] = []
        for alias, problem in view.notes:
            if problem == "read_off":
                notes.append((FOLLOWUPS_FIX_READ_OFF, "", ""))
            elif problem == "unconfirmed":
                notes.append((FOLLOWUPS_FIX_CONFIRM.replace("{alias}", alias), FOLLOWUPS_CONFIRM_LINK,
                              self._followup_alias_link(FU_CONFIRM_LINK, alias)))
            else:
                notes.append((FOLLOWUPS_FIX_SIGN_IN.replace("{alias}", alias), "Sign in",
                              self._followup_alias_link(FU_SIGN_IN_LINK, alias)))
        now = self._now()
        hour24 = self.config.display.hour24

        def row(item: Any) -> hud.FollowupRowInfo:
            from .followups import age_words

            state, words = "", ""
            if controller.checking(item.row_id):
                state, words = hud.FOLLOWUP_CHECKING, FOLLOWUPS_CHECKING
            elif self._pending_reply(item.alias, item.thread_id) is not None:
                state, words = hud.FOLLOWUP_DRAFT_WAITING, FOLLOWUPS_DRAFT_WAITING
            tip = f"{item.alias} {DOT} {item.reason}" + (f"\n{item.subject}" if item.subject else "")
            return hud.FollowupRowInfo(item.row_id, item.kind, item.who or item.who_address,
                                       age_words(item.since, now) if item.since is not None else "", item.subject,
                                       tip, state, words)

        waiting = tuple(row(item) for item in view.waiting)
        owed = tuple(row(item) for item in view.owed)
        color = hud.TEXT_DIM
        updated = (f"updated {clock_text(self._offer_wall(view.scanned_at), hour24)}"
                   if view.scanned_at is not None else "")
        if view.scanning:
            meta = FOLLOWUPS_SCANNING_META
        elif view.partial:
            meta, color = FOLLOWUPS_PARTIAL_META, hud.TEXT_BODY    # not amber: no decision waits on it
        elif waiting or owed:   # the header readout: "2 waiting . 1 owed . updated 10:41 AM" (spec 16.6)
            meta = f" {DOT} ".join(part for part in (followups_meta(len(waiting), len(owed)), updated) if part)
        else:
            meta = updated
        empty = FOLLOWUPS_EMPTY if view.scanned_at is not None and not view.scanning and not notes else ""
        panel.set_followups(hud.FollowupsInfo(meta=meta, meta_color=color, waiting=waiting, owed=owed,
                                              shown=int(settings.followups_shown), notes=tuple(notes),
                                              empty_text=empty, waiting_label=FOLLOWUPS_WAITING_LABEL,
                                              owed_label=FOLLOWUPS_OWED_LABEL))

    def _on_followups_changed(self, view: Any) -> None:
        """A scan or a re-fetch landed, a row was hidden: the section follows; after a scan ACTIVITY gets
        one row of counts when they changed (never a subject or a name)."""
        if self.state == STATE_QUITTING:
            return
        self._render_followups()
        if view is None or view.scanning or view.scanned_at is None or view.off:
            return
        counts = (len(view.waiting), len(view.owed))
        if counts != self._followups_shown:
            self._followups_shown = counts
            self._activity(hud.TAG_DONE, followups_activity(*counts), "headers only")

    def _on_followup_activated(self, row_id: str) -> None:
        """A row's menu (click or Enter): Draft a reply / nudge (or Show the draft while one waits),
        Tell Jarvis what to say..., Open in Gmail, Hide. Off while the row is being checked."""
        controller = self.productivity
        item = controller.item(row_id) if controller is not None else None
        if item is None or self.state == STATE_QUITTING:
            logger.info("Follow-ups: that row is gone")
            return
        if controller.checking(row_id):
            return
        panel = self.window.reading.followups_stage
        widget = panel.followup_row(row_id)
        menu = QMenu(self.window)
        pending = self._pending_reply(item.alias, item.thread_id)
        if pending is not None:
            menu.addAction(FOLLOWUP_MENU_SHOW).triggered.connect(
                lambda _checked=False, action_id=pending.id: self._show_draft(action_id))
        else:
            menu.addAction(FOLLOWUP_MENU_DRAFT.get(item.kind, "Draft a reply")).triggered.connect(
                lambda _checked=False: self._draft_row(row_id))
        menu.addAction(FOLLOWUP_MENU_WORDS).triggered.connect(lambda _checked=False: self._words_row(row_id))
        menu.addAction(FOLLOWUP_MENU_OPEN).triggered.connect(lambda _checked=False: self._open_row(row_id))
        menu.addSeparator()
        menu.addAction(FOLLOWUP_MENU_HIDE_DAYS).triggered.connect(
            lambda _checked=False: self._prod_call("hide", row_id, days=3))
        menu.addAction(FOLLOWUP_MENU_HIDE_NEW).triggered.connect(
            lambda _checked=False: self._prod_call("hide", row_id, days=None))
        self._popup(menu, widget)

    def _popup(self, menu: QMenu, anchor: QWidget | None) -> None:
        old, self._followup_menu = self._followup_menu, menu
        if old is not None:
            old.close()
            old.deleteLater()
        if anchor is not None:
            menu.popup(anchor.mapToGlobal(QPoint(0, anchor.height())))
        else:
            menu.popup(QCursor.pos())

    def _on_followups_menu(self) -> None:
        """The section's "...": Rescan, Show hidden (n) with Unhide, Turn off (or on) on this PC."""
        controller = self.productivity
        if controller is None or self.state == STATE_QUITTING:
            return
        view = controller.followups()
        menu = QMenu(self.window)
        rescan = menu.addAction(FOLLOWUPS_MENU_RESCAN)
        rescan.setEnabled(not view.off and not view.scanning)
        rescan.triggered.connect(lambda _checked=False: self._prod_call("request_scan", "rescan"))
        hidden = menu.addMenu(FOLLOWUPS_MENU_HIDDEN.replace("{count}", str(len(view.hidden))))
        hidden.setEnabled(bool(view.hidden))
        for item in view.hidden:
            words = " - ".join(part for part in (item.who or item.who_address, item.subject) if part)
            hidden.addAction(f"Unhide: {words}").triggered.connect(
                lambda _checked=False, row_id=item.row_id: self._prod_call("unhide", row_id))
        if view.off:
            menu.addAction(FOLLOWUPS_MENU_ON).triggered.connect(
                lambda _checked=False: self._prod_call("set_off", False))
        else:
            menu.addAction(FOLLOWUPS_MENU_OFF).triggered.connect(
                lambda _checked=False: self._prod_call("set_off", True))
        self._popup(menu, self.window.reading.followups_stage.followups_menu_button)

    def _on_followup_draft(self, row_id: str) -> None:
        """The open row's Draft a reply / Draft a nudge (or Show the draft while a draft for its thread waits):
        what the row menu's first item does. A draft is only a draft (its card, the approval, its Undo)."""
        controller = self.productivity
        item = controller.item(row_id) if controller is not None else None
        if item is None or self.state == STATE_QUITTING:
            logger.info("Follow-ups: that row is gone")
            return
        if controller.checking(row_id):
            return
        pending = self._pending_reply(item.alias, item.thread_id)
        if pending is not None:
            self._show_draft(pending.id)
        else:
            self._draft_row(row_id)

    def _on_followup_hide(self, row_id: str) -> None:
        """The open row's Hide: for how long (the row menu's two choices), under the button."""
        controller = self.productivity
        if controller is None or controller.item(row_id) is None or self.state == STATE_QUITTING:
            return
        menu = QMenu(self.window)
        menu.addAction(FOLLOWUP_MENU_HIDE_DAYS).triggered.connect(
            lambda _checked=False: self._prod_call("hide", row_id, days=3))
        menu.addAction(FOLLOWUP_MENU_HIDE_NEW).triggered.connect(
            lambda _checked=False: self._prod_call("hide", row_id, days=None))
        row = self.window.reading.followups_stage.followup_row(row_id)
        self._popup(menu, row.hide_button if row is not None else None)

    def _on_followups_link(self, link_id: str) -> None:
        """A fix line's link (also from the conversation): Turn on, Confirm (that account's Google account)
        or Sign in (that account's mail)."""
        if self.state == STATE_QUITTING:
            return
        if link_id == FOLLOWUPS_ON:
            self._prod_call("set_off", False)
            return
        for prefix in (FU_CONFIRM_LINK, FU_SIGN_IN_LINK):
            if not link_id.startswith(prefix):
                continue
            try:
                alias = self._fu_aliases.get(int(link_id[len(prefix):]), "")
            except ValueError:
                alias = ""
            if not alias:
                return
            if prefix == FU_CONFIRM_LINK and self._ask_account(alias):
                return
            self.sign_in_for_mail(alias)
            return

    def _show_draft(self, action_id: str) -> None:
        """Show the draft: its card scrolled into view, its frame flashed; the focus stays (R1, R31)."""
        self.window.reading.approvals.reveal(action_id)

    def _target_of(self, item: Any) -> Any:
        from .ask.modes import ThreadTarget

        return ThreadTarget(item.alias, item.thread_id, item.kind, item.last_gmail_id, item.auto_ids)

    def _draft_row(self, row_id: str) -> None:
        controller = self.productivity
        item = controller.item(row_id) if controller is not None else None
        if item is None:
            logger.info("Follow-ups: that row is gone")
            return
        self._start_nudge(self._target_of(item), ORIGIN_LIST, row_id=row_id, subject=item.subject)

    def _words_row(self, row_id: str) -> None:
        controller = self.productivity
        item = controller.item(row_id) if controller is not None else None
        if item is None:
            logger.info("Follow-ups: that row is gone")
            return
        self._open_nudge_words(self._target_of(item), item.subject, row_id)

    def _open_row(self, row_id: str) -> None:
        from .gmail import thread_link

        controller = self.productivity
        item = controller.item(row_id) if controller is not None else None
        if item is None:
            logger.info("Follow-ups: that row is gone")
            return
        sender = self._senders.get(item.alias)
        try:
            address = sender.from_address() if sender is not None else ""
        except Exception:  # noqa: BLE001 - Gmail opens its own default account then
            address = ""
        link = thread_link(address, item.thread_id)
        if link:
            self.open_action_link(link)

    def _open_nudge_words(self, target: Any, subject: str, row_id: str = "") -> None:
        """"Tell Jarvis what to say...": one line for this draft; nothing is bound to the command bar."""
        if self._nudge_dialog is not None or self.state == STATE_QUITTING:
            return
        dialog = hud.NudgeWordsDialog(subject, parent=self.window)
        dialog.words.connect(lambda words: self._start_nudge(target, ORIGIN_LIST if row_id else ORIGIN_BRIEF,
                                                             row_id=row_id, subject=subject, words=words))
        dialog.finished.connect(self._on_nudge_dialog_closed)
        self._nudge_dialog = dialog
        dialog.open()

    def _on_nudge_dialog_closed(self, _result: int = 0) -> None:
        dialog, self._nudge_dialog = self._nudge_dialog, None
        if dialog is not None:
            dialog.deleteLater()

    def _start_nudge(self, target: Any, origin: str, *, row_id: str = "", subject: str = "", words: str = "") -> None:
        """A drafted reply or nudge (spec 3.4) as a click-started run. First, on this thread: a Reply card
        for that thread already waiting under NEEDS YOUR OK -> no run, the card shown (R31); only "Tell
        Jarvis what to say" replaces an unedited nudge card that is not counting down."""
        if self.ask is None or self.state == STATE_QUITTING:
            return
        pending = self._pending_reply(target.alias, target.thread_id)
        replaced = ""
        if pending is not None:
            page = self._action(pending.id)
            replaceable = bool(words) and page is not None and self._replaceable_nudge_card(page, (
                target.alias, target.thread_id))
            if not replaceable:
                logger.info("Nudge: no run (draft_waiting)")
                self._jarvis(nudge_waiting_text(self.config.assistant.address), tone=hud.TONE_WARN,
                             sub="no planner run")
                self._show_draft(pending.id)
                return
            replaced = pending.id
        kind_words = "WAITING ON YOU" if target.kind == "waiting" else "OWED TO YOU"
        if words:
            label = f"{FOLLOWUP_MENU_WORDS.rstrip('.')}: {words}"
        elif origin == ORIGIN_BRIEF:
            label = f"{NUDGE_DRAFT_LINK} under a brief ({target.alias})"
        else:
            label = f"{FOLLOWUP_MENU_DRAFT.get(target.kind, 'Draft a reply')} on a {kind_words} row ({target.alias})"
        request = ModeRequest(MODE_NUDGE, origin, typed=words, thread=target)
        if not self.ask.submit_mode(request, label):
            return
        self._nudge_running = (target, row_id, subject, words, replaced)

    def _nudge_link(self, number_text: str) -> None:
        """A brief's "Draft a nudge" (R32): the nudge run of that thread (origin brief)."""
        try:
            found = self._nudge_links.get(int(number_text))
        except ValueError:
            found = None
        if found is None:
            logger.info("Nudge: a link that is gone")
            return
        target, subject, row_id = found
        self._start_nudge(target, ORIGIN_LIST if row_id else ORIGIN_BRIEF, row_id=row_id, subject=subject)

    def _nudge_words_link(self, number_text: str) -> None:
        """A draft's question: "Tell Jarvis what to say" opens the dialog for that thread (R46)."""
        try:
            found = self._nudge_links.get(int(number_text))
        except ValueError:
            found = None
        if found is None:
            logger.info("Nudge: a link that is gone")
            return
        target, subject, row_id = found
        self._open_nudge_words(target, subject, row_id)

    def _nudge_link_id(self, prefix: str, target: Any, subject: str, row_id: str) -> str:
        self._nudge_seq += 1
        self._nudge_links[self._nudge_seq] = (target, subject, row_id)
        while len(self._nudge_links) > 60:   # memory only: the oldest links go
            self._nudge_links.pop(next(iter(self._nudge_links)))
        return f"{prefix}{self._nudge_seq}"

    def _brief_nudge_entries(self, brief: Any) -> list[tuple[str, str]]:
        """Under a brief: 'Ana Lima owes you an answer in "Budget numbers" (Oct 8).' with Draft a nudge
        (R32), when the follow-up list is on; the link maps to the thread in memory only. Returns (text,
        link id) of each, for the brief on Home."""
        if not getattr(brief, "nudges", ()) or not self._followups_section_on():
            return []
        controller = self.productivity
        made = []
        for who, subject, when, target in brief.nudges:
            listed = controller.row_of(target.alias, target.thread_id) if controller is not None else None
            link = self._nudge_link_id(NUDGE_LINK, target, subject, "")
            if listed is not None:   # a listed row: its own row id, so a guard stop re-fetches it (R47)
                self._nudge_links[self._nudge_seq] = (target, subject, listed.row_id)
            text = owes_answer_text(who, subject, when)
            self._jarvis(text, tone=hud.TONE_IDLE, link=(NUDGE_DRAFT_LINK, link))
            made.append((text, link))
        return made

    def _on_nudge_outcome(self, outcome: Any) -> None:
        """A finished draft: no run (the guard re-fetches the row at once, R47; gone; unreadable), or its
        Reply card under ASK (a denied draft of the same message reopened, R15; a "Tell Jarvis what to say"
        draft replacing the unedited one, R31), its entry, a question's "Tell Jarvis what to say" (R46),
        one spoken sentence without the subject, one ACTIVITY row of counts."""
        running, self._nudge_running = self._nudge_running, None
        target = getattr(outcome, "target", None) or (running[0] if running is not None else None)
        row_id = running[1] if running is not None else ""
        subject = running[2] if running is not None else ""
        words = running[3] if running is not None else ""
        assistant = self.config.assistant
        address = assistant.address
        if not outcome.ok:
            self._converse_ask(outcome)
            self._plan_gives_way()
            if outcome.kind not in ("empty", "busy"):
                self._activity(hud.TAG_STOP, "Nudge: nothing was proposed", _short(outcome.message or outcome.kind))
            return
        if outcome.note_kind:
            self._jarvis(outcome.message, tone=hud.TONE_WARN, sub="no planner run")
            self._plan_gives_way()
            self._prep_say(outcome.message)   # Jarvis's own fixed words: no subject, no name
            if outcome.note_kind in _NUDGE_GUARD_KINDS and row_id:
                self._prod_call("refetch", row_id, "guard")
            self._activity(hud.TAG_ASK, f"Nudge: no run ({nudge_no_run_words(outcome.note_kind)})", "no planner run")
            return
        cards = list(outcome.cards)
        valid = [card for card in cards if not card.error]
        decided = False
        for card in valid:
            saved = self._store.get(card.id) or {}
            if saved.get("status") == STATUS_DENIED and running is not None and self._store.reopen(card.id):
                for kept in (self._edits, self._hints, self._reviewed, self._checks):
                    kept.pop(card.id, None)   # the denied card's Edit never carries over to the new draft (R15)
                logger.info("Nudge: a denied draft was replaced")
                self._live_nudge_note("A denied draft for this message was replaced")
            elif saved and self._store.is_decided(card.id):
                decided = True
        thread = (target.alias, target.thread_id) if target is not None else None
        self._take_ask_cards(cards, replace_mode=MODE_NUDGE if words and running is not None and running[4] else "",
                             thread=thread)
        alias = target.alias if target is not None else ""
        if not subject and valid:
            subject = re.sub(r"^\s*re:\s*", "", valid[0].field("subject") or valid[0].title or "", flags=re.I)
        task_id = self._ask_task_id
        link = (SEE_STEPS_TEXT, f"live:{task_id}") if self.live.enabled and task_id else ("", "")
        sub = f" {DOT} ".join([_plural(outcome.runs, "planner run"), f"{outcome.duration_ms / 1000:.1f} s"])
        if valid and decided:
            self._jarvis(nudge_decided_text(address), tone=hud.TONE_WARN, sub=sub, link=link)
        elif valid:
            self._jarvis(nudge_drafted_text(subject, alias), tone=hud.TONE_DONE, sub=sub, link=link)
        elif cards and cards[0].error == ALREADY_LISTED:
            self._jarvis(nudge_listed_text(address), tone=hud.TONE_WARN, sub=sub, link=link)
        else:
            self._jarvis(nudge_held_text(subject, alias, address), tone=hud.TONE_WARN, sub=sub, link=link)
        if outcome.question and target is not None:
            words_link = self._nudge_link_id(NUDGE_WORDS_LINK, target, subject, row_id)
            self._jarvis(nudge_question_text(outcome.question), tone=hud.TONE_WARN,
                         link=(NUDGE_QUESTION_LINK, words_link))
        self._plan_gives_way()
        if valid and not decided and assistant.speak_replies:
            self._say(KIND_REPLY, nudge_result_speech(address))   # never the subject or the draft
        else:
            self._voice_call("cancel_key", ASK_ACK_KEY)
        message = f"Nudge: {_plural(len(valid), 'draft')}" + (f" ({outcome.refused} held back)" if outcome.refused
                                                               else "")
        self._activity(hud.TAG_ASK, message, f"{outcome.duration_ms / 1000:.1f} s")
        logger.info("Nudge: %d card(s) shown under ASK (%d refused)", len(cards), outcome.refused)
        self._refresh_actions_ui()

    @_live.quiet()
    def _live_nudge_note(self, text: str) -> None:
        ask = self.ask
        task = getattr(ask, "finishing_task", _live.NO_TASK) if ask is not None else _live.NO_TASK
        step = task.find(_live.ASK_VALIDATE)
        step.note(text)

    # ---- instant answers ([instant]: Jarvis's own answers, typed or spoken, and his timers) -----------------------

    def _create_instant(self) -> Any:
        """instant_ui.InstantController and its TimerController while [instant] and the Ask bar are on, else None. The
        timers are restored once the app runs (a timer that ended while Jarvis was closed is said then)."""
        cfg = getattr(self.config, "instant", None)
        if self.ask is None or cfg is None or not getattr(cfg, "enabled", False):
            return None
        from . import instant_ui
        from .desktop import pcctl

        try:
            folder = pcctl.timers_folder(self.config.data_dir)
        except Exception as exc:  # noqa: BLE001 - the timers then last until Jarvis closes
            logger.warning("Instant: no folder for the timers (%s); they are kept in memory only", type(exc).__name__)
            folder = None
        from .instant import wall

        # The app's clock for the timers too (round 2: a reminder's time is read on it), on this PC's wall clock.
        timers = instant_ui.TimerController(folder, address=self.config.assistant.address,
                                            hour24=self.config.display.hour24,
                                            now=lambda: self._instant_now().astimezone(timezone.utc),
                                            local=lambda moment: wall(moment, self._instant_now()),
                                            say_labels=is_local(self.config), chime=self._timer_chime,
                                            parent=self)
        self._instant_calendar_job: Any = None          # round 2: the calendars' read on its way (one at a time)
        self._instant_calendar_seq = 0
        calendar_read = self._instant_calendar_read if self._any_calendar_configured() else None
        store = instant_ui.TownStore(instant_ui.instant_file(self.config.data_dir))   # round 2: the weather's town
        controller = instant_ui.InstantController(self.config, timers=timers, calendar_read=calendar_read,
                                                  now=self._instant_now, store=store, parent=self)
        controller.answered.connect(self._on_instant)
        controller.waiting.connect(self._on_instant_waiting)
        controller.fallback.connect(self._on_instant_fallback)
        settings = self.window.reading.settings_page                   # round 2: Settings > Instant answers
        settings.add_group(instant_ui.SETTINGS_KEY, instant_ui.SETTINGS_TITLE, note=instant_ui.SETTINGS_NOTE,
                           how=instant_ui.SETTINGS_HOW, rows=controller.settings_rows,
                           edits=settings_view.INSTANT_EDITS)
        controller.townChanged.connect(settings.refresh)
        timers.ended.connect(self._on_instant_timer_ended)
        timers.changed.connect(self._on_instant_timers_changed)
        self._timer_chip_tick = self._make_timer(self._sync_timer_chip, single_shot=False, interval_ms=1000)
        self.ask.set_instant(controller.take)
        QTimer.singleShot(0, timers.start)
        logger.info("Instant answers are on (weather %s, currency %s, calendar %s)", "on" if cfg.weather else "off",
                    "on" if cfg.currency else "off", "on" if controller.flags().calendar else "off")
        return controller

    def _instant_now(self) -> datetime:
        """The app's clock for instant answers (aware: a naive one is read as this PC's local time)."""
        moment = self._now()
        return moment if moment.utcoffset() is not None else moment.astimezone()

    def _instant_calendar_read(self) -> bool:
        """Round 2: read every account's main calendar for today and tomorrow on the calendar worker (one read at a
        time; never a sign-in); the result reaches instant answers through ``_on_instant_calendar``. False when the
        calendar is off or not set up (the question then goes to Claude, as before)."""
        if self.state == STATE_QUITTING or not self.config.calendar.enabled or not self._any_calendar_configured():
            return False
        if self._instant_calendar_job is not None:
            return True                                  # one is on its way: its answer serves this question too
        worker = self._start_calendar()
        if worker is None:
            return False
        from . import instant_calendar

        start, end = instant_calendar.read_range(self._instant_now())
        self._instant_calendar_seq += 1
        self._instant_calendar_job = _InstantCalendarJob(self._instant_calendar_seq, start, end)
        worker.read_calendars(self._instant_calendar_job)
        return True

    def _on_instant_calendar(self, request_id: int, events: Any, problems: Any) -> None:
        job = getattr(self, "_instant_calendar_job", None)
        if self.state == STATE_QUITTING or job is None or job.request_id != request_id:
            return                                       # stale: not the read on its way
        self._instant_calendar_job = None
        instant = getattr(self, "instant", None)
        if instant is None:
            return
        from . import instant_calendar

        read = instant_calendar.CalendarRead(events=dict(events or {}), problems=dict(problems or {}),
                                             start=job.start, end=job.end)
        instant.calendar_done(read)

    def _shared_timer_book(self) -> Any:
        """The one timer book the desktop's HUD shares while instant answers are on (None: the desktop keeps its own)."""
        instant = getattr(self, "instant", None)
        return instant.timers.book if instant is not None and instant.timers is not None else None

    def _on_instant(self, reply: Any, words: str, spoken: bool, ms: int) -> None:
        """Jarvis's own answer (no planner run, nothing of the Claude plan): YOU and JARVIS in the conversation (kept,
        and given to a later Ask), the bar's status line (on the HUD his short words) and his voice ([assistant]
        speak_replies). Never logged: the words or the answer."""
        if self.state == STATE_QUITTING:
            return
        self._you(words)
        sub = f"{reply.source} {DOT} {ms / 1000:.1f} s" if reply.source else f"on this PC {DOT} {ms} ms"
        self._jarvis(reply.text, sub=sub)
        self._look_call("on_instant_answer", reply, words)   # the new look: a sum's working as a maths frame
        if self.ask is not None:
            brief = getattr(reply, "brief", "")          # round 2: a calendar's day has a one-line form for the bar
            self.ask.show_note(brief or reply.text, hud_text=brief or reply.speech)
        if self.config.assistant.speak_replies:
            self._say(KIND_RESULT, reply.speech)

    def _on_instant_waiting(self, text: str) -> None:
        if self.ask is not None and self.state != STATE_QUITTING:
            self.ask.show_note(text, hud.TONE_WORKING)

    def _on_instant_fallback(self, words: str, spoken: bool) -> None:
        """The weather or the rate could not be had for sure: the words go to Claude exactly as before."""
        if self.ask is None or self.state == STATE_QUITTING:
            return
        if self.ask.busy:
            logger.info("Instant: no answer, and another request is running; nothing was sent on")
            return
        self.ask.submit_claude(words, spoken)

    def _on_instant_timer_ended(self, text: str, speech: str) -> None:
        """A timer ended (its chime has played): Jarvis's toast, a JARVIS entry (never given to Ask) and his voice."""
        if self.state == STATE_QUITTING:
            return
        self._post_toast(text, TOAST_TIMER_TEXT, TOAST_TIMER)
        self._jarvis(text, context=False)
        self._say(KIND_RESULT, speech)

    def _on_instant_timers_changed(self) -> None:
        self._sync_timer_chip()
        desktop = getattr(self, "desktop", None)
        if desktop is not None and hasattr(desktop, "timers_changed"):
            desktop.timers_changed()                     # the HUD's timer chip

    def _sync_timer_chip(self) -> None:
        """Home's timer chip follows the timers, ticking once a second while one runs (the text changes only while
        the window shows)."""
        instant = getattr(self, "instant", None)
        if instant is None or instant.timers is None or self.state == STATE_QUITTING:
            return
        text = instant.timers.chip_text()
        tick = self._timer_chip_tick
        # Round 2: a reminder's chip changes only at midnight ("tomorrow") or when the timers change.
        interval = 1000 if instant.timers.ticking() else 30_000
        if text and tick.interval() != interval:
            tick.setInterval(interval)
        if text and not tick.isActive():
            tick.start()
        elif not text and tick.isActive():
            tick.stop()
        if not text or self.window.isVisible() or not self.window.reading.timer_chip_text():
            self.window.reading.set_timer_chip(text, reminder=bool(text) and not instant.timers.ticking())

    def _on_briefing_route(self, text: str) -> None:
        """"Pull up my briefing" (typed or said; briefing blocks part B): the rundown starts reading, as the BRIEFING tab's
        Play would start it. On the desktop HUD its blocks show in a column over the desktop (the window stays hidden); in
        the window the BRIEFING tab comes up and shows them. No briefing yet (or, on the HUD, no rundown to show as blocks):
        Jarvis says so, in the HUD's caption too, and nothing shows. The words are never logged."""
        if self.state == STATE_QUITTING:
            return
        self._you(text)
        on_hud = self._hud_active()
        script = self._script
        if script is None or (on_hud and not (script.rundown and self.blocks.parts)):
            self._briefing_not_yet(BRIEFING_NONE_TEXT)
            return
        if on_hud and not (self.desktop.overlay.is_shown() and self.blocks.show_hud()):
            self._briefing_not_yet(BRIEFING_NOT_NOW_TEXT)      # no page can start here, or the HUD is not up yet
            return
        logger.info("Briefing: pulled up by request (%s)", "HUD" if on_hud else "window")
        if self.player.state in (FINISHED, IDLE):
            self.toggle_play()                    # the BRIEFING tab's own Play (Replay once it has been read)
            return
        self._owner_playback()                    # reading or paused: from the top, as a Replay would
        self._autoplay = True
        self._show_briefing_tab()
        self._settle_reading()
        self._start_playback(script.section_indices(self._include_ignored))

    def _briefing_not_yet(self, words: str) -> None:
        """No briefing to pull up: Jarvis says so on the line the owner is looking at (the bar's status, which on the HUD
        is its caption line)."""
        answer = with_address(words, self.config.assistant.address)
        self._jarvis(answer, tone=hud.TONE_WARN)
        if self.ask is not None:
            self.ask.show_note(answer, hud.TONE_WARN, hud_text=answer)
        logger.info("Briefing: nothing to pull up (%s)", "none yet" if words == BRIEFING_NONE_TEXT else "no column")

    def stop_briefing(self) -> None:
        """The HUD column's Close (or Esc): the reading stops and Jarvis stops talking at once."""
        if self.player.state in (PLAYING, PAUSED, WAITING):
            self._owner_playback()
            self.player.stop()

    def _on_followups_route(self, text: str) -> None:
        """A typed "any follow-ups?" (R45): the YOU entry and one JARVIS entry from the list as it is
        (no run, nothing read; while no scan ran yet it starts one)."""
        if self.state == STATE_QUITTING:
            return
        self._you(text)
        controller = self.productivity
        address = self.config.assistant.address
        link = ("", "")
        if controller is None:
            return
        view = controller.followups()
        unconfirmed = [alias for alias, problem in view.notes if problem == "unconfirmed"]
        unreadable = [alias for alias, problem in view.notes if alias and problem in _FU_SIGN_IN_PROBLEMS]
        scanned = any(report.scanned for report in view.reports)
        if view.off:
            answer, link = FOLLOWUPS_OFF_TEXT, (FOLLOWUPS_ON_LINK, FOLLOWUPS_ON)
        elif ("", "read_off") in view.notes:
            answer = followups_read_off_text()          # no scan can run: none is asked for
        elif unconfirmed and not scanned:
            answer = followups_confirm_text(unconfirmed[0])
            link = (FOLLOWUPS_CONFIRM_LINK, self._followup_alias_link(FU_CONFIRM_LINK, unconfirmed[0]))
        elif unreadable and not scanned:                 # nothing was checked: never "nothing waits"
            answer = followups_sign_in_text(unreadable[0])
            link = ("Sign in", self._followup_alias_link(FU_SIGN_IN_LINK, unreadable[0]))
        elif view.scanning or view.scanned_at is None:
            if view.scanning or self._prod_call("request_scan", "typed") is True:
                answer = followups_scanning_text(address)
            elif self._signing_in():
                answer = ASK_SIGN_IN_FIRST + "."         # the scan waits for the sign-in (R19)
            else:
                answer = followups_not_started_text(address)
        else:
            partial = any(report.partial and report.problem == "rate_limit" for report in view.reports)
            answer = followups_text(len(view.waiting), len(view.owed), self._offer_wall(view.scanned_at), address,
                                    partial=partial, hour24=self.config.display.hour24)
            if view.waiting or view.owed:
                link = (FOLLOWUPS_SHOW_LINK, FOLLOWUPS_SHOW)
        self._jarvis(answer, tone=hud.TONE_DONE, link=link)
        if self.ask is not None:
            self.ask.show_note(answer)
        logger.info("Follow-ups: answered a typed request (no run)")

    # ---- Memory (the productivity bundle) -------------------------------------------------------

    def _init_memory_state(self) -> None:
        """The notes are memory.json's (MemoryStore); everything else here is memory only."""
        self.memory_store: MemoryStore | None = None
        self._memory_notes: tuple[tuple[str, ...], int] = ((), 0)   # what a plan gets (newest), how many left out
        self._memory_all: tuple[str, ...] = ()                       # every note, newest first (the planner picks)
        self._memory_asked: tuple[str, ...] = ()                     # the notes the last typed Ask started with
        self._memory_dismissed: tuple[frozenset[str], ...] = ()
        self._memory_links: dict[int, _MemoryLink] = {}               # Undo / Remember this, by counter
        self._memory_link_seq = 0
        self._memory_suggestions: list[_MemorySuggestion] = []        # pending, oldest first (at most 5)
        self._memory_suggestion_seq = 0
        self._memory_trash: dict[str, tuple[MemoryEntry, int]] = {}   # deleted in MEMORY (and where): Undo, 10 s
        self._memory_filter = ""

    def _create_memory(self) -> None:
        """MEMORY, "remember that ..." and the notes the planner gets: only while the productivity
        bundle and its memory are on and Ask exists ([ask] enabled)."""
        productivity = getattr(self.config, "productivity", None)
        reading = self.window.reading
        if self.ask is None or not getattr(productivity, "enabled", False) or not getattr(productivity, "memory",
                                                                                          False):
            reading.set_memory_available(False)
            return
        self.memory_store = MemoryStore(self.config.data_dir / MEMORY_FILE, max_entries=productivity.max_memory,
                                        clock=self._now)
        view = reading.memory_view
        view.added.connect(self._on_memory_added)
        view.edited.connect(self._on_memory_edited)
        view.deleted.connect(self._on_memory_deleted)
        view.undoDelete.connect(self._on_memory_undo_delete)
        view.suggestionSaved.connect(self._on_memory_suggestion_saved)
        view.suggestionDismissed.connect(self._on_memory_suggestion_dismissed)
        view.filterCleared.connect(self._on_memory_filter_cleared)
        reading.set_memory_available(True)
        planner = getattr(self.ask, "planner", None)
        if planner is not None:
            planner.memory = self._memory_prompt_notes          # read on the ask thread: a tuple, swapped whole
            # Asked on the ask thread for each run 1: never while memory.json can't be changed.
            planner.memory_suggestions = self._memory_suggestions_on if productivity.memory_suggestions else False
            planner.memory_dismissed = self._memory_dismissed_marks
        self._render_memory()
        logger.info("Memory: on (%d note(s)%s)", len(self.memory_store),
                    "; memory.json can't be read, kept read-only" if self.memory_store.read_only else "")

    def _route_flags(self) -> RouteFlags:
        """The typed shortcuts on now: memory ("remember that ..."), the day plan ("plan my day"),
        the meeting brief ("prep me for my 2 PM"), the follow-up list ("any follow-ups?"), and desktop
        requests ("open my LING essay") only while [desktop] is enabled (the HUD exists)."""
        standing = getattr(self, "standing", None)
        return RouteFlags(memory=self.memory_store is not None, plan=self._plan_on(), prep=self._prep_on(),
                          followups=self._followups_section_on(), desktop=getattr(self, "desktop", None) is not None,
                          standing=standing is not None, briefing=True,
                          standing_names=standing.live_agent_names() if standing is not None else ())

    def _memory_prompt_notes(self) -> tuple[str, ...]:
        """Every note, newest first: the planner gives a run the ones that fit, an Ask's the closest to its
        command first (any thread: the GUI thread swaps the whole tuple)."""
        return self._memory_all

    def _memory_dismissed_marks(self) -> tuple[frozenset[str], ...]:
        return self._memory_dismissed

    def _memory_suggestions_on(self) -> bool:
        """A suggestion could be kept: memory.json can be written (any thread: one attribute read)."""
        store = self.memory_store
        return store is not None and not store.read_only

    def _memory_given(self, command: str = "") -> tuple[tuple[str, ...], int] | None:
        """"Memory given" in a request's "Your request" step: the notes the planner gets for ``command``
        (an Ask's words: the closest first when they don't all fit; "" for a planner mode: the newest) and
        how many were left out (None while memory is off). Asked as the request starts: memory.json is
        taken again first (the owner may have changed or deleted it by hand), so the planner gets what the
        file holds now."""
        store = self.memory_store
        if store is None:
            return None
        self._memory_refresh()
        given = store.prompt_notes(command)
        self._memory_asked = given[0]
        return given

    def _memory_spoken_guard(self) -> tuple[str, ...]:
        """The notes an Ask's spoken answer must not repeat: those the planner started with and those
        kept now (() while memory is off)."""
        store = self.memory_store
        if store is None:
            return ()
        return tuple(dict.fromkeys((*self._memory_asked, *(entry.text for entry in store.entries()))))

    def _memory_refresh(self) -> None:
        """memory.json as it is now (edited or deleted by hand while Jarvis runs): MEMORY and the
        planner's notes follow it, and LIVE says so."""
        store = self.memory_store
        if store is None or not store.refresh():
            return
        if store.read_only:   # no notes now, nothing can change; an Undo says so when clicked
            self._live_memory("memory.json can't be read: no notes are given, nothing will change it", "",
                              status=_live.STATUS_WARN)
        else:
            self._live_memory(f"Took memory.json as changed outside Jarvis ({_plural(len(store), 'note')})", "")
        self._render_memory()

    def _memory_follow_store(self) -> None:
        """The entries whose Undo would act on a note that is no longer as it was saved (changed or
        removed in memory.json by hand) say so and lose their link (R44)."""
        store = self.memory_store
        if store is None or store.read_only:   # read-only: an Undo says why when clicked
            return
        kept = {entry.id: entry for entry in store.entries()}
        changed = {link.note.id for link in self._memory_links.values()
                   if link.kind == "undo_add" and link.note is not None and kept.get(link.note.id) != link.note}
        for note_id in changed:
            self._memory_follow(note_id)

    def _address(self) -> str:
        return self.config.assistant.address

    # ---- typed shortcuts ("remember that ...", "forget that ...", "what do you remember?")

    def _on_memory_route(self, route: Any, text: str) -> None:
        store = self.memory_store
        if self.state == STATE_QUITTING or store is None:
            return
        self._memory_refresh()   # "forget that ..." matches the notes memory.json holds now
        if route.kind == ROUTE_MEMORY_SHOW:
            if self._memory_filter:   # every note, not the matches of an earlier "forget"
                self._memory_filter = ""
                self._render_memory()
            self.window.reading.set_tab(hud.TAB_MEMORY)   # its typed words left the bar when it was taken
            return
        self._you(text, keep=False)   # shown only: the note reaches Ask through <memory>
        if route.kind == ROUTE_MEMORY_SAVE:
            self._memory_save_typed(route.payload)
        elif route.kind == ROUTE_MEMORY_FORGET:
            self._memory_forget_typed(route.payload)

    def _memory_bar(self, text: str, tone: str = hud.TONE_DONE, *, hud_text: str | None = None) -> None:
        """A memory shortcut's answer in the command bar's status line (its typed words left the bar when
        the shortcut was taken: Up brings them back to edit; ``hud_text``: the desktop HUD's caption says that
        instead - Jarvis's own words, never the note it quotes)."""
        ask = self.ask
        if ask is not None and text:
            ask.show_note(text, tone, hud_text=hud_text)

    def _memory_save_typed(self, note: str) -> None:
        store = self.memory_store
        assert store is not None
        result = store.add(note, source=SOURCE_TOLD)
        if isinstance(result, str):
            text = self._memory_refused(result, note)
            link = (MEMORY_OPEN_TEXT, MEMORY_OPEN_LINK) if result == "full" else ("", "")
            self._jarvis(text, tone=hud.TONE_WARN, link=link, keep=False)
            self._memory_bar(text, hud.TONE_WARN, hud_text=with_address(MEMORY_DUPLICATE_HUD, self._address())
                             if result == "duplicate" else None)       # the HUD never quotes the note kept
            if result in SPOKEN_REFUSALS and self.config.assistant.speak_replies:
                self._say(KIND_RESULT, memory_refused_speech(self._address()))
            return
        number, link = self._memory_link("undo_add", result)
        text = memory_saved_text(result.text, self._address())
        link.entry_id = self._jarvis(text, link=(MEMORY_UNDO_TEXT, f"{MEMORY_UNDO_LINK}{number}"), keep=False)
        self._memory_saved(result, SOURCE_TOLD)
        self._memory_bar(text, hud_text=memory_saved_speech(self._address()))
        if self.config.assistant.speak_replies:
            self._say(KIND_RESULT, memory_saved_speech(self._address()))

    def _memory_forget_typed(self, words: str) -> None:
        store = self.memory_store
        assert store is not None
        address = self._address()
        if store.read_only:
            text = self._memory_refused("read_only", "")
            self._jarvis(text, tone=hud.TONE_WARN, keep=False)
            self._memory_bar(text, hud.TONE_WARN)
            return
        matches = store.match(words)
        if not matches:
            text = with_address(MEMORY_NO_MATCH_TEXT, address)
            self._jarvis(text, tone=hud.TONE_WARN, keep=False)
            self._memory_bar(text, hud.TONE_WARN)
            return
        if len(matches) > 1:
            text = with_address(MEMORY_SEVERAL_TEXT, address)
            self._jarvis(text, keep=False)
            self._memory_filter = " ".join(words.split())
            self._render_memory()
            self.window.reading.set_tab(hud.TAB_MEMORY)
            self._memory_bar(text)
            return
        place = store.position(matches[0].id)
        removed = store.delete(matches[0].id)
        if removed is None:
            self._render_memory()
            return
        self._memory_follow(removed.id)
        number, link = self._memory_link("undo_forget", removed)
        link.place = place
        text = memory_forgotten_text(removed.text, address)
        link.entry_id = self._jarvis(text, link=(MEMORY_UNDO_TEXT, f"{MEMORY_UNDO_LINK}{number}"), keep=False)
        self._memory_removed(removed)
        self._memory_bar(text, hud_text=memory_forgotten_speech(address))
        if self.config.assistant.speak_replies:
            self._say(KIND_RESULT, memory_forgotten_speech(address))

    # ---- the conversation's links

    def _memory_link(self, kind: str, note: MemoryEntry | None = None, suggestion: int = 0) -> tuple[int, Any]:
        self._memory_link_seq += 1
        link = _MemoryLink(kind, note=note, suggestion=suggestion)
        self._memory_links[self._memory_link_seq] = link
        if len(self._memory_links) > _MEMORY_LINKS_MAX:
            for number in sorted(self._memory_links)[:len(self._memory_links) - _MEMORY_LINKS_MAX]:
                self._memory_links.pop(number, None)
        return self._memory_link_seq, link

    def _memory_entry(self, entry_id: int, text: str) -> None:
        """An entry follows what happened to its note or suggestion; its link and its sub line
        ("kept only on this PC" under a suggestion) go."""
        if entry_id:
            self.window.reading.conversation.update(entry_id, text=text, sub="", link_text="", link_id="")

    def _memory_undo(self, number_text: str) -> None:
        store = self.memory_store
        try:
            number = int(number_text)
        except ValueError:
            return
        link = self._memory_links.pop(number, None)
        if store is None or link is None or self.state == STATE_QUITTING:
            return
        self._memory_refresh()
        if link.kind == "undo_add":
            current = store.entry(link.note.id)
            removed = store.delete(link.note.id) if current == link.note else None
            if removed is None:
                self._memory_undo_failed(link)
                return
            self._memory_entry(link.entry_id, "Forgotten: " + quoted_note(removed.text))
            self._memory_follow(removed.id)
            self._memory_removed(removed)
        elif link.kind == "undo_forget":
            if not store.restore(link.note, at=link.place):
                self._memory_undo_failed(link)
                return
            self._memory_entry(link.entry_id, "Restored: " + quoted_note(link.note.text))
            self._memory_restored(link.note)

    def _memory_undo_failed(self, link: Any) -> None:
        """An Undo in the conversation did nothing: memory.json can't be changed (the entry keeps its
        words, loses its link, and a new entry says why), or the note changed in MEMORY meanwhile."""
        store = self.memory_store
        if store is not None and store.read_only:
            if link.entry_id:
                self.window.reading.conversation.update(link.entry_id, link_text="", link_id="")
            self._jarvis(self._memory_refused("read_only", ""), tone=hud.TONE_WARN, keep=False)
            return
        logger.info("Memory: undo ignored (already changed)")
        self._memory_entry(link.entry_id, MEMORY_CHANGED_TEXT)

    def _memory_save_link(self, number_text: str) -> None:
        """Remember this: the suggestion is saved (only if it is still pending)."""
        try:
            number = int(number_text)
        except ValueError:
            return
        link = self._memory_links.get(number)
        if link is None or link.kind != "save_suggestion" or self.memory_store is None:
            return
        suggestion = next((item for item in self._memory_suggestions if item.id == link.suggestion), None)
        if suggestion is not None:
            self._memory_save_suggestion(suggestion, from_conversation=True)

    def _memory_follow(self, note_id: str) -> None:
        """A note changed or went in MEMORY (or by "forget"): the entries whose Undo would act on it
        say so and lose their link."""
        for number, link in list(self._memory_links.items()):
            if link.kind == "undo_add" and link.note is not None and link.note.id == note_id:
                self._memory_links.pop(number, None)
                self._memory_entry(link.entry_id, MEMORY_CHANGED_TEXT)

    # ---- suggestions

    def _offer_memory_suggestion(self, text: str, *, quiet: bool = False) -> int:
        """A note the planner suggested (already grounded and checked): a JARVIS entry with Remember
        this and a row under MEMORY > JARVIS SUGGESTS. Never spoken; saved only on a click. ``quiet`` (a
        meeting summary's notes): the row under MEMORY only, no entry. The suggestion's id (0: not offered)."""
        store = self.memory_store
        if store is None or not text:
            return 0
        self._memory_refresh()   # the notes as memory.json holds them now
        reason = ("read_only" if store.read_only else
                  "duplicate" if store.duplicate_of(text) is not None else
                  "pending" if any(" ".join(item.text.casefold().split()) == " ".join(text.casefold().split())
                                   for item in self._memory_suggestions) else "")
        if reason:
            logger.info("Memory: a suggestion was dropped (%s)", reason)
            self._live_memory(f"Suggestion not offered: {_MEMORY_DROP_WORDS[reason]}", text,
                              status=_live.STATUS_WARN)
            return 0
        self._memory_suggestion_seq += 1
        number, entry_id = 0, 0
        if not quiet:
            number, link = self._memory_link("save_suggestion", suggestion=self._memory_suggestion_seq)
            entry_id = self._jarvis(memory_suggestion_text(text, self._address()), sub=MEMORY_SUGGESTION_SUB,
                                    link=(MEMORY_REMEMBER_TEXT, f"{MEMORY_SAVE_LINK}{number}"), keep=False)
            link.entry_id = entry_id
        self._memory_suggestions.append(_MemorySuggestion(self._memory_suggestion_seq, text, entry_id, number))
        while len(self._memory_suggestions) > MAX_PENDING_SUGGESTIONS:
            old = self._memory_suggestions.pop(0)
            self._memory_links.pop(old.link, None)
            self._memory_entry(old.entry_id, MEMORY_PUSHED_TEXT)
        logger.info("Memory: a suggestion was offered")
        self._render_memory()                       # the Dock counts it ("Memory, 1 suggestion")
        return self._memory_suggestion_seq

    def _memory_save_suggestion(self, suggestion: Any, *, from_conversation: bool) -> MemoryEntry | None:
        """Keep a pending suggestion (the owner's click: Remember this, or Keep on Memory's focal tile); the
        note kept, None when it was refused."""
        store = self.memory_store
        assert store is not None
        result = store.add(suggestion.text, source=SOURCE_SUGGESTED)
        if isinstance(result, str):
            text = self._memory_refused(result, suggestion.text)
            if from_conversation:
                self._jarvis(text, tone=hud.TONE_WARN, keep=False,
                             link=(MEMORY_OPEN_TEXT, MEMORY_OPEN_LINK) if result == "full" else ("", ""))
            else:
                self.window.reading.memory_view.set_refusal(text)
            return None
        self._memory_suggestions = [item for item in self._memory_suggestions if item.id != suggestion.id]
        self.window.reading.set_memory_suggestions(len(self._memory_suggestions))
        old = self._memory_links.pop(suggestion.link, None)
        text = "Remembered: " + quoted_note(result.text)
        if from_conversation:
            number, link = self._memory_link("undo_add", result)
            link.entry_id = suggestion.entry_id
            self.window.reading.conversation.update(suggestion.entry_id, text=text, sub="",
                                                    link_text=MEMORY_UNDO_TEXT,
                                                    link_id=f"{MEMORY_UNDO_LINK}{number}")
        elif old is not None or suggestion.entry_id:
            self._memory_entry(suggestion.entry_id, text)
        logger.info("Memory: suggestion saved")
        self._memory_saved(result, SOURCE_SUGGESTED)
        return result

    # ---- MEMORY's own clicks

    def _on_memory_added(self, text: str) -> None:
        store = self.memory_store
        if store is None:
            return
        view = self.window.reading.memory_view
        result = store.add(text, source=SOURCE_TOLD)
        if isinstance(result, str):
            view.set_refusal(self._memory_refused(result, text))
            return
        view.set_refusal("")
        view.clear_input()
        self._memory_filter = ""   # the new note is in sight
        self._memory_saved(result, SOURCE_TOLD)

    def _on_memory_edited(self, entry_id: str, text: str) -> None:
        store = self.memory_store
        if store is None:
            return
        view = self.window.reading.memory_view
        before = store.entry(entry_id)
        result = store.edit(entry_id, text)
        if isinstance(result, str):
            words = self._memory_refused(result, text, besides=entry_id)
            if result == "gone":   # no row to say it under any more
                view.stop_editing()
                self._render_memory()
                view.set_refusal(words)
            elif result == "read_only":   # MEMORY now shows the banner and closed the edit
                view.set_refusal(words)
            else:   # under the note being edited, in view (the Add field may be far above)
                view.set_refusal(words, entry_id)
            return
        view.set_refusal("")
        view.stop_editing()
        if result != before:
            logger.info("Memory: changed a note")
            self._activity(hud.TAG_DONE, "Memory: 1 note changed")
            self._live_memory("Changed a note", result.text)
            self._memory_follow(entry_id)
        self._render_memory()

    def _on_memory_deleted(self, entry_id: str) -> None:
        store = self.memory_store
        if store is None:
            return
        place = store.position(entry_id) or 0
        removed = store.delete(entry_id)
        if removed is None:
            self._render_memory()
            return
        self._memory_trash[removed.id] = (removed, place)
        QTimer.singleShot(MEMORY_TRASH_MS, self, lambda: self._memory_drop_trash(removed.id))
        self._memory_follow(removed.id)
        self._memory_removed(removed)

    def _memory_drop_trash(self, entry_id: str) -> None:
        if not shiboken6.isValid(self) or self.state == STATE_QUITTING:
            return
        if self._memory_trash.pop(entry_id, None) is not None and self.memory_store is not None:
            self._render_memory()

    def _on_memory_undo_delete(self, entry_id: str) -> None:
        store = self.memory_store
        trashed = self._memory_trash.pop(entry_id, None)
        if store is None or trashed is None:
            return
        entry, place = trashed
        if not store.restore(entry, at=place):
            reason = ("read_only" if store.read_only else
                      "duplicate" if store.duplicate_of(entry.text) is not None else "full")
            words = self._memory_refused(reason, entry.text)
            self._memory_trash[entry_id] = trashed   # "Deleted. Undo" stays (its 10 s run on) and says why
            self._render_memory()
            self.window.reading.memory_view.set_refusal(words, entry_id)
            return
        self.window.reading.memory_view.set_refusal("")
        self._memory_restored(entry)

    def _on_memory_suggestion_saved(self, suggestion_id: int) -> None:
        suggestion = next((item for item in self._memory_suggestions if item.id == suggestion_id), None)
        if suggestion is not None and self.memory_store is not None:
            kept = self._memory_save_suggestion(suggestion, from_conversation=False)
            if kept is not None:   # the focal tile: KEPT and the time, the note as kept (HOLOGRAM_SPEC 16.6)
                self.window.reading.memory_view.show_kept(
                    kept.text, _memory_meta(kept), clock_text(self._now(), self.config.display.hour24))

    def _on_memory_suggestion_dismissed(self, suggestion_id: int) -> None:
        store = self.memory_store
        suggestion = next((item for item in self._memory_suggestions if item.id == suggestion_id), None)
        if store is None or suggestion is None:
            return
        self._memory_suggestions = [item for item in self._memory_suggestions if item.id != suggestion_id]
        self._memory_links.pop(suggestion.link, None)
        store.dismiss(suggestion.text)   # a hash of each word, never the sentence
        self._memory_entry(suggestion.entry_id, MEMORY_NOT_KEPT_TEXT)
        logger.info("Memory: suggestion dismissed")
        self._live_memory("Dismissed a suggestion", "", stored=MEMORY_DISMISSED_WORDS)
        self._render_memory()

    def _on_memory_filter_cleared(self) -> None:
        self._memory_filter = ""
        self._render_memory()

    # ---- what every change does

    def _memory_saved(self, entry: MemoryEntry, source: str) -> None:
        store = self.memory_store
        assert store is not None
        count = len(store)
        logger.info("Memory: saved a note (%s; %d in all)", source, count)
        if source == SOURCE_SUGGESTED:
            self._activity(hud.TAG_DONE, "Memory: suggestion saved")
            self._live_memory("Kept a suggestion", entry.text)
        else:
            self._activity(hud.TAG_DONE, f"Memory: 1 note saved ({count} in all)")
            self._live_memory("Saved a note (on this PC)", entry.text)
        self._render_memory()
        self.window.reading.mark_memory_unread()

    def _memory_removed(self, entry: MemoryEntry) -> None:
        store = self.memory_store
        assert store is not None
        count = len(store)
        logger.info("Memory: removed a note (%d in all)", count)
        self._activity(hud.TAG_DONE, f"Memory: 1 note removed ({count} in all)")
        self._live_memory("Removed a note", entry.text)
        self._render_memory()

    def _memory_restored(self, entry: MemoryEntry) -> None:
        store = self.memory_store
        assert store is not None
        logger.info("Memory: restored a note (%d in all)", len(store))
        self._live_memory("Restored a note", entry.text)
        self._render_memory()

    def _memory_refused(self, reason: str, note: str, *, besides: str = "") -> str:
        """The words of a refusal (9.3), logged with its reason word only; LIVE says why. ``besides``:
        the note being edited, never the kept note a duplicate quotes."""
        store = self.memory_store
        kept = store.duplicate_of(note, besides=besides) if store is not None and reason == "duplicate" else None
        logger.info("Memory: refused a note (%s)", reason)
        if (reason == "read_only" and store is not None
                and store.read_only != self.window.reading.memory_view.read_only()):
            self._render_memory()   # memory.json became unreadable meanwhile: MEMORY shows the banner now
        shown = "" if reason in ("secret", "digits") else note   # never a password-like note, even in LIVE
        self._live_memory(f"Not saved: {_MEMORY_REFUSAL_WORDS.get(reason, reason)}", shown,
                          status=_live.STATUS_BLOCKED)
        return memory_refusal_text(reason, self._address(), kept=kept.text if kept is not None else "", cap=TEXT_CAP,
                                   max_notes=store.max_entries if store is not None else 100)

    @_live.quiet()
    def _live_memory(self, title: str, note: str, *, status: str = _live.STATUS_OK, stored: str = "") -> None:
        """A step of LIVE's rolling MEMORY task (with [live] text = false the note as its size)."""
        if not self.live.enabled:
            return
        task = self.live.task(_live.TASK_MEMORY, _live.MEMORY_TITLE, compact=True, key=_live.MEMORY_KEY)
        fields: list[tuple[str, str]] = []
        if note:
            fields.append(("Note", note if self.live.keep_text else f"{len(note)} characters - not kept "
                                                                    "([live] text = false)"))
        fields += [("Stored in", stored or MEMORY_STORED_WORDS), ("Given to", MEMORY_SENT_WORDS)]
        store = self.memory_store
        summary = f"{_plural(len(store), 'note')} kept" if store is not None else ""
        task.step(_live.MEMORY_SAVE, title, status=status, fields=fields, summary=summary)

    def _render_memory(self) -> None:
        """MEMORY shows the store as it is now; the planner's notes and the dismissed hashes are
        taken again (swapped whole: the ask thread reads them)."""
        store = self.memory_store
        if store is None:
            return
        self._memory_follow_store()
        entries = store.entries()
        given, left_out = store.prompt_entries()   # without a request: the newest that fit (the others when relevant)
        sent = tuple(entry.text for entry in given)
        self._memory_notes = (sent, left_out)
        self._memory_all = tuple(entry.text for entry in entries)
        self._memory_dismissed = store.dismissed()
        shown = set(entry.id for entry in store.match(self._memory_filter)) if self._memory_filter else None
        sent_ids = {entry.id for entry in given}
        rows = [(entry, False) for entry in entries if shown is None or entry.id in shown]
        for entry, place in sorted(self._memory_trash.values(), key=lambda item: item[1]):
            rows.insert(min(place, len(rows)), (entry, True))   # "Deleted. Undo" where the note was
        view = self.window.reading.memory_view
        view.set_filter(self._memory_filter)
        view.set_read_only(store.read_only)
        view.set_rows([hud.MemoryRowInfo(entry.id, entry.text, _memory_meta(entry), sent=entry.id in sent_ids
                                         or deleted, deleted=deleted) for entry, deleted in rows])
        view.set_suggestions([hud.SuggestionRowInfo(item.id, item.text) for item in self._memory_suggestions])
        self.window.reading.set_memory_suggestions(len(self._memory_suggestions))
        count = _plural(len(entries), "note") if entries else "No notes"
        view.set_status(MEMORY_STATUS.format(given=MEMORY_GIVEN_TO, count=count,
                                             kb=sum(len(text) for text in sent) / 1000, cap=PROMPT_CAP // 1000))
        if store.read_only:
            view.set_banner(hud.MEMORY_READ_ONLY_TEXT)
        elif not store.saved:
            view.set_banner(hud.MEMORY_NOT_SAVED_TEXT)
        else:
            view.set_banner("")

    # ---- the conversation and Jarvis's voice ----------------------------------------------

    def _jarvis(self, text: str, *, tone: str = hud.TONE_DONE, sub: str = "",
                link: tuple[str, str] = ("", ""), keep: bool = True, context: bool = True) -> int:
        """A JARVIS entry in the conversation (display only: never logged); its id for later updates.
        A dot on the JARVIS tab tells the owner when another tab is current. ``keep`` False: shown only,
        never kept on this PC or given to Ask as the conversation (memory's answers, which quote notes);
        ``context`` False: kept, never given to Ask (a web research's answer, ISO-4)."""
        reading = self.window.reading
        entry = reading.conversation.add(hud.ROLE_JARVIS, text, when=self._now(), tone=tone, sub=sub,
                                         link_text=link[0], link_id=link[1], keep=keep, context=context)
        reading.mark_unread()
        return entry

    def _you(self, text: str, *, keep: bool = True, context: bool = True) -> int:
        """A YOU entry (the owner's request, as typed; display only, never logged) and Home's YOU echo.
        ``keep`` False: shown only (a memory shortcut: its note reaches Ask only through <memory>);
        ``context`` False: kept, never given to Ask (a "web:" request, ISO-4)."""
        self.window.reading.show_request(text)
        return self.window.reading.conversation.add(hud.ROLE_YOU, text, when=self._now(), keep=keep, context=context)

    # ---- the conversation kept on this PC (conversation.json) ------------------------------------

    def _init_conversation(self) -> None:
        """The last day's conversation: shown again at a start (what is older than a day leaves the file
        now and within the hour after it turns a day old), kept on this PC a moment after it changes and at
        the quit, and cleared with the Transcript's Clear conversation. Ask's <conversation> comes from it.
        Never logged: counts only."""
        self._conversation_store = ConversationStore(self.config.data_dir / CONVERSATION_FILE, clock=self._now)
        reading = self.window.reading
        turns = self._conversation_store.turns()
        self._task_notes = [turn for turn in turns if turn.note]   # how tasks ended, for later Asks: never shown
        for turn in turns:
            if not turn.note:
                reading.conversation.add(turn.role, turn.text, when=turn.at, stamp=self._turn_stamp(turn.at),
                                         tone=turn.tone or hud.TONE_DONE, context=turn.context)
        if turns:
            logger.info("Conversation: %d entr%s of the last day shown again", len(turns),
                        "y" if len(turns) == 1 else "ies")
        self._conversation_store.prune()
        self._conversation_timer = self._make_timer(self._save_conversation, single_shot=True,
                                                    interval_ms=_CONVERSATION_SAVE_MS)
        self._conversation_prune_timer = self._make_timer(self._save_conversation, single_shot=False,
                                                          interval_ms=_CONVERSATION_PRUNE_MS)
        self._conversation_prune_timer.start()
        reading.conversation.changed.connect(self._on_conversation_changed)
        reading.clearConversation.connect(self.clear_conversation)

    def _turn_stamp(self, at: datetime) -> str:
        """A kept entry's time as the conversation shows it again: "9:41 AM", or "Yesterday 9:41 PM"."""
        now = self._now()
        local = at.astimezone(now.tzinfo) if now.tzinfo is not None else at
        clock = format_time(local, hour24=self.config.display.hour24)
        return clock if local.date() == now.date() else f"Yesterday {clock}"

    def _conversation_turns(self) -> tuple[Turn, ...]:
        """The window's conversation of the last day as conversation.Turn, oldest first (an entry without its
        time is left out). GUI thread: what is kept on this PC, and what an Ask is handed as it starts."""
        turns = []
        for role, when, text, tone, context in self.window.reading.conversation.kept_entries():
            if when is None or not text.strip():
                continue
            turns.append(Turn(role, text, when if when.utcoffset() is not None else when.astimezone(), tone,
                              context))
        if self._task_notes:
            turns = sorted((*turns, *self._task_notes), key=lambda turn: turn.at)
        return recent_turns(turns, self._now())

    def _on_conversation_changed(self) -> None:
        """What the conversation says changed: kept on this PC a moment later (one write for a burst)."""
        if self.state != STATE_QUITTING and not self._shut_down:
            self._conversation_timer.start()

    def _save_conversation(self) -> None:
        """conversation.json as the window's conversation is now (the last day, at most 100 entries); also
        hourly, so an entry leaves the file within the hour after it turns a day old. Never once Jarvis is
        quitting (shutdown() saves it before that)."""
        self._conversation_timer.stop()
        if self.state == STATE_QUITTING or not shiboken6.isValid(self.window):
            return
        try:
            self._conversation_store.save(self._conversation_turns())
        except Exception as exc:  # noqa: BLE001 - the conversation stays on screen either way
            logger.warning("Conversation: not kept (%s)", type(exc).__name__)

    def clear_conversation(self) -> None:
        """The Transcript's Clear conversation: the window forgets what was said and so does this PC
        (conversation.json is deleted), and the next Ask gets no earlier exchange. Notes, cards, ACTIVITY
        and LIVE stay."""
        if self.state == STATE_QUITTING:
            return
        conversation = self.window.reading.conversation
        count = len(conversation.entry_widgets())
        self._task_notes = []
        conversation.clear()
        self._conversation_timer.stop()
        self._conversation_store.clear()
        logger.info("Conversation: cleared (%d entr%s)", count, "y" if count == 1 else "ies")

    def _say(self, kind: str, text: str, *, key: str = "") -> bool:
        """Hand ``text`` to Jarvis's voice; False when it will not be spoken (muted, off, failed, the app is
        closing, or a meeting records: his voice would be heard by the others and land in the recording - he
        keeps to captions and text until it stops)."""
        if self.state == STATE_QUITTING:
            return False
        if self._focus_quiet():
            self._hold_for_focus(kind, text, key)
            said = False
        elif self._meeting_recording() or self._call_quiet():
            said = False                  # a call: his voice would be heard by the others (captions only)
        else:
            try:
                said = bool(self.voice.say(kind, text, key=key))
            except Exception as exc:  # noqa: BLE001 - his words are on screen either way
                logger.warning("Jarvis's voice failed (%s); shown only", type(exc).__name__)
                said = False
        if not said and text and self.state == STATE_READING and self._voice_silent():
            # Muted (or no voice): the same words as Home's caption, text only (HOLOGRAM_SPEC 14.7).
            self.window.reading.say_caption(scrub_for_speech(text), spoken=False)
        if not said and kind in (KIND_GREETING, KIND_ANNOUNCE):
            self._release_prerender("text only")   # the start-up line was not said: nothing to wait for
        return said

    def _hold_for_focus(self, kind: str, text: str, key: str) -> None:
        """P2.5: focus mode holds Jarvis's voice - kept (memory only; an acknowledgement is pointless later) and said
        when focus ends; meanwhile his words show as text, as when muted."""
        held = getattr(self, "_focus_speech", None)
        if held is not None and text and kind != KIND_ACK:
            held[:] = [item for item in held if not (key and item[2] == key)] + [(kind, text, key)]
            del held[:-FOCUS_SPEECH_KEPT]

    def _voice_silent(self) -> bool:
        """Jarvis's voice is muted or off, a meeting records, focus mode runs (P2.5) or the owner is on a call
        (``_call_quiet``): what he would say shows as a caption only."""
        if (not self.config.assistant.speak or self._meeting_recording() or self._focus_quiet()
                or self._call_quiet()):
            return True
        try:
            return bool(self.voice.muted)
        except Exception:  # noqa: BLE001 - unknown: as if it spoke
            return False

    def _voice_call(self, name: str, *args: Any) -> None:
        """``voice.<name>(*args)``; a broken voice never stops the app. What focus mode holds goes the same way: a
        cancelled key's sentence, or all of it when the voice is stopped (P2.5)."""
        held = getattr(self, "_focus_speech", None)
        if held:
            if name in ("cancel_key", "stop_key") and args:
                held[:] = [item for item in held if item[2] != args[0]]
            elif name == "stop":
                held.clear()
        try:
            getattr(self.voice, name)(*args)
        except Exception as exc:  # noqa: BLE001 - his words are on screen either way
            logger.warning("Jarvis's voice failed (%s)", type(exc).__name__)

    def _pump_voice(self) -> None:
        """The voice looks again whether it may start the next utterance (a hold started or ended, the
        briefing's playback changed)."""
        self._voice_call("pump")

    def _owner_playback(self) -> None:
        """The owner pressed Play, Pause, Skip, a section or Read everything: Jarvis stops talking at
        once (his queue goes) and never resumes the briefing on his own; the owner's action wins."""
        self._voice_call("owner_acted")
        self._voice_call("stop")
        self._prod_call("on_speech_dropped")   # a queued offer sentence that never started is held again
        self._release_prerender("play")         # the owner plays the briefing: its audio is made now

    def _on_voice_speaking(self, text: str) -> None:
        """Jarvis started saying ``text`` (the orb says SPEAKING and the speech line shows his words)
        or finished (""; the briefing's own state and line come back)."""
        self._utterance = text or ""
        if text and self._ask_t0 is not None:
            self._note_reply_voice()
        if self._prerender_held:                 # his start-up line: the briefing's audio is made once it ends
            if text:
                self._prerender_heard = True
            elif self._prerender_heard:
                self._release_prerender("said")
        self._wake_call("refresh_holds")         # "Hey Jarvis" pauses while he speaks: he never wakes himself
        self._look_call("on_speaking")           # the soft sounds never play over him
        if text:
            self._prod_call("on_speaking", text)   # an offer's sentence counts as spoken from now (R26)
        if self.state != STATE_READING:
            return
        reading = self.window.reading
        reading.set_speech(self._utterance or self._briefing_speech)
        if text:
            # Home's caption: what he says now, each word as he says it; the orb's spikes follow his voice. An
            # answer's line being written, or waiting for its own voice, is left alone by anything else he says.
            timeline = self._voice_timeline()
            stream = self._say_stream
            if not reading.captions.waits_for_words() or reading.captions.holds_line(text):
                reading.say_caption(text, timeline=timeline, position=self._voice_position)
            elif stream is not None and stream.rest and text == stream.rest and stream.early:
                # the rest of an answer whose first sentence was said while it was written: the caption's line (the whole
                # say) goes on as it is and its end is the voice's (it was waiting for a voice that says all of it)
                reading.say_caption(stream.shown or stream.early)
            reading.set_voice(timeline, self._voice_position)
            self._show_context_tiles()             # the greeting's tiles fly out as he starts the line
        else:
            reading.set_voice(None, None)
            if not self._briefing_speech or self.player.state != PLAYING:
                reading.end_caption()
        self._update_reading_controls()

    def _note_reply_voice(self) -> None:
        """An Ask's answer began to be said: how long after the Ask started, once (numbers only)."""
        began, self._ask_t0 = self._ask_t0, None
        current = getattr(self.voice, "current", None)
        utterance = current() if callable(current) else None
        if began is None or getattr(utterance, "kind", "") != KIND_REPLY:
            self._ask_t0 = began                 # not an answer (an acknowledgement): the answer's own voice is next
            return
        took = time.monotonic() - began
        if took < _ASK_VOICE_LOG_LIMIT_S:
            logger.info("Ask: reply voice started after %.2f s (understood -> first audio)", took)

    def _on_voice_grew(self, text: str) -> None:
        """More of the line being said was made (a reply is made sentence by sentence): when its words are said (the
        caption, the orb's voice) is worked out again from the longer audio."""
        if not text or text != self._utterance or self.state != STATE_READING:
            return
        reading = self.window.reading
        timeline = self._voice_timeline()
        reading.set_voice(timeline, self._voice_position)
        reading.retime_caption(timeline)

    def _voice_timeline(self) -> voice_fx.VoiceTimeline | None:
        """The utterance being said: its word boundaries or level envelope (None: unknown)."""
        try:
            getter = getattr(self.voice, "timeline", None)
            timeline = getter() if callable(getter) else None
        except Exception:  # noqa: BLE001 - the timing only animates
            return None
        return timeline if isinstance(timeline, voice_fx.VoiceTimeline) else None

    def _voice_position(self) -> int:
        """How far the utterance's audio is (ms); -1 when unknown."""
        try:
            getter = getattr(self.voice, "position_ms", None)
            return int(getter()) if callable(getter) else -1
        except Exception:  # noqa: BLE001 - unknown: the caption waits a moment
            return -1

    def _set_briefing_speech(self, text: str) -> None:
        """The speech line for the briefing (the line being read; "" for its fallback). While Jarvis
        says something himself, his words stay until he is done."""
        self._briefing_speech = text or ""
        if not self._utterance:
            self.window.reading.set_speech(self._briefing_speech)
            if text and self.player.state == PLAYING and self.state == STATE_READING:
                # the Briefing screen's lens lights the words as they are read
                self.window.reading.pace_line(self._briefing_caption_ms if self._briefing_caption else 0)
                # the line being read, its words paced by the item's audio when its length is known
                self.window.reading.say_caption(self._briefing_caption or text,
                                                duration_ms=self._briefing_caption_ms if self._briefing_caption else 0)

    def _on_mute_toggled(self, muted: bool) -> None:
        """The header's speaker button (or Ctrl+M): Jarvis's own voice off or on (remembered in
        assistant.json); the briefing still plays when you press Play."""
        self._voice_call("set_muted", bool(muted))
        if muted:
            self._prod_call("on_muted")   # an offer not said yet stays text only: unmuting never says it (R37)
        self._look_call("on_muted", bool(muted))   # the new look: a lit frame and its cue line go with his voice
        self._sync_speaker()

    def _sync_speaker(self) -> None:
        """The speaker button shows the voice's mute state."""
        try:
            muted = bool(self.voice.muted)
        except Exception:  # noqa: BLE001 - unknown: shown as on
            muted = False
        self.window.set_muted(muted)

    # ---- what Jarvis says after a card was carried out ---------------------------------------

    def _tell_result(self, action: ProposedAction | None, status: str) -> None:
        """One sentence after the executor's result for an approved card (created / exists / sent,
        failed, unknown): a JARVIS entry, spoken unless [assistant] speak_results is off. Never at
        the click or during a hold: only here. Titles and subjects only; never the error
        message (the card says why), a body or a recipient."""
        if action is None or self.state == STATE_QUITTING:
            return
        assistant = self.config.assistant
        answer = action.field("answer") if action.kind == RSVP else ""
        when = self._spoken_when(action)
        text = outcome_text(action.kind, status, action.title, when=when, answer=answer, address=assistant.address)
        self._jarvis(text, tone=_RESULT_TONES.get(outcome_tone(status), hud.TONE_DONE))
        # A planner mode's card (a plan block; later a prep or nudge reply) is said without its title or
        # subject (R27): the entry keeps it on screen only.
        said = (outcome_text(action.kind, status, "", when=when, answer=answer, address=assistant.address)
                if action.mode else text)
        spoken = assistant.speak_results and self._say(KIND_RESULT, said, key=_RESULT_KEY)
        logger.info("Told the result of action %s (%s, %s)", action.id, outcome_tone(status),
                    "spoken" if spoken else "text only")

    def _tell_not_sent(self, action: ProposedAction) -> None:
        """A Reply / Email not sent at the end of its hold (the sending account changed)."""
        if self.state == STATE_QUITTING:
            return
        assistant = self.config.assistant
        text = not_sent_text(action.kind, action.title, assistant.address)
        self._jarvis(text, tone=hud.TONE_WARN)
        if assistant.speak_results:
            said = not_sent_text(action.kind, "", assistant.address) if action.mode else text   # R27
            self._say(KIND_RESULT, said, key=_RESULT_KEY)

    def _spoken_when(self, action: ProposedAction) -> str:
        """When an approved card's event is, said aloud: a Calendar event's start, a Todo's block, a
        Move's new time ("tomorrow at 3 PM"); "" for the other kinds."""
        try:
            now = self._now()
            if action.kind == CALENDAR:
                if action.all_day_start is not None:
                    return spoken_when(action.all_day_start, None, now, all_day=True)
                return spoken_when(action.start, None, now)
            if action.kind == TODO:
                block = action.block_event()
                return spoken_when(block.start, None, now) if block is not None else ""
            if action.kind == MOVE:
                return spoken_when(action.start, None, now)
        except Exception as exc:  # noqa: BLE001 - the sentence goes on without the time
            logger.debug("No spoken time for action %s (%s)", action.id, type(exc).__name__)
        return ""

    def _prefs_store(self) -> AssistantPrefs:
        """assistant.json (mute, the recent greetings), opened on first use."""
        if self._prefs is None:
            self._prefs = AssistantPrefs(self.config.data_dir / PREFS_FILE)
        return self._prefs

    def _on_conversation_link(self, link_id: str) -> None:
        if link_id == VIEW_BRIEFING_LINK:
            self.window.reading.set_tab(hud.TAB_BRIEFING)
        elif link_id.startswith("standing:") and getattr(self, "standing", None) is not None:
            self.window.reading.set_tab(SCREEN_AGENTS)
        elif link_id.startswith("live:"):
            self._reveal_live(link_id)
        elif link_id.startswith(MEMORY_UNDO_LINK):
            self._memory_undo(link_id[len(MEMORY_UNDO_LINK):])
        elif link_id.startswith(MEMORY_SAVE_LINK):
            self._memory_save_link(link_id[len(MEMORY_SAVE_LINK):])
        elif link_id == MEMORY_OPEN_LINK and self.memory_store is not None:
            self.window.reading.set_tab(hud.TAB_MEMORY)
        elif link_id.startswith(PREP_CHOICE_LINK):
            self._prep_choice_link(link_id[len(PREP_CHOICE_LINK):])
        elif link_id.startswith(OFFER_LINK):
            self._offer_link(link_id[len(OFFER_LINK):])
        elif link_id.startswith(MEETING_SUMMARY_LINK):
            self._open_meeting_summary(link_id[len(MEETING_SUMMARY_LINK):])
        elif link_id == FOLLOWUPS_SHOW:
            self.window.reading.set_tab(SCREEN_FOLLOWUPS)
            self.window.reading.followups_stage.reveal_followups()
        elif link_id == FOLLOWUPS_ON or link_id.startswith((FU_CONFIRM_LINK, FU_SIGN_IN_LINK)):
            self._on_followups_link(link_id)
        elif link_id.startswith(NUDGE_WORDS_LINK):
            self._nudge_words_link(link_id[len(NUDGE_WORDS_LINK):])
        elif link_id.startswith(NUDGE_LINK):
            self._nudge_link(link_id[len(NUDGE_LINK):])

    # ---- the LIVE view -----------------------------------------------------------------------

    def _on_live_updated(self, summary: LiveSummary) -> None:
        """The feed drained: the summary, the strip's tag (and the pop-out's), the tab's dot."""
        self._live_summary = summary
        reading = self.window.reading
        reading.set_live_summary(summary.text())
        _show_live_state(reading.set_live_state, summary)
        window = self._live_window
        if window is not None:
            window.set_summary(summary)
        if summary.attention and not self._live_popped() and reading.current_tab() != hud.TAB_LIVE:
            self._live_unread = True
        self._sync_live_dot()

    def _live_popped(self) -> bool:
        """The pop-out window shows the steps (shown or minimized)."""
        window = self._live_window
        return window is not None and window.isVisible()

    def _sync_live_dot(self) -> None:
        """The LIVE tab's dot: blinking while an Ask or an approved card runs, steady for steps the
        owner has not seen; none while LIVE is current or popped out."""
        reading = self.window.reading
        if self._live_popped() or reading.current_tab() == hud.TAB_LIVE or not self.live.enabled:
            self._live_unread = False
            reading.set_live_activity("")
            return
        if self._live_summary.running:
            reading.set_live_activity(hud.ACTIVITY_WORKING)
        else:
            reading.set_live_activity(hud.ACTIVITY_UNREAD if self._live_unread else "")

    def _live_auto_open(self, kind: str, task_id: int) -> bool:
        """[live] auto_open when Jarvis starts on an Ask or an approved card (once per task): "tab"
        makes LIVE current (not for an Ask from Home, where it plays out under the orb, spec 16.0; not
        while the briefing plays, for a card; not on Approvals, for a card), "window" shows the
        pop-out without the focus, "off" nothing. "tab" shows the pop-out too (without the focus)
        when the LIVE tab would be shorter than LIVE_DOCKED_MIN_PX and there is another screen.
        Never while the main window is hidden, minimized or on the prompt, and never on the desktop
        HUD (not even a minimized pop-out is restored there; SPEC 10.1); an open pop-out keeps
        everything as with "off" (a minimized one is restored without the focus). True when LIVE
        became the current tab."""
        if not self.live.enabled or not task_id or self.state == STATE_QUITTING or task_id in self._live_opened:
            return False
        self._live_opened = (self._live_opened + [task_id])[-64:]
        if self._hud_active():
            return False
        mode = self._live_mode
        window = self._live_window
        if window is not None and window.isVisible():
            if mode != "off" and window.isMinimized():
                _restore_without_activating(window)
            return False
        if mode == "off":
            return False
        main = self.window
        if self.state != STATE_READING or not main.isVisible() or main.isMinimized() or not main.is_reading_view():
            return False
        if mode == "tab" and kind != _live.TASK_ACTION and self.window.reading.current_tab() == SCREEN_HOME:
            # An Ask from Home's bar keeps Home (the YOU echo, the thinking line, the captions, Stop on
            # the bar): Live gets its working dot and the Transcript's "See every step" opens it.
            return False
        if mode == "window" or (self.window.reading.live_room() < LIVE_DOCKED_MIN_PX and self._other_screen()):
            # "window"; or the LIVE tab would show hardly a step and there is another screen for it.
            self.pop_out_live(activate=False)
            return False
        if kind == _live.TASK_ACTION and self.player.state in (PLAYING, WAITING):
            return False   # the briefing plays on BRIEFING: the tab stays, LIVE gets its working dot
        if kind == _live.TASK_ACTION and self.window.reading.current_tab() == SCREEN_APPROVALS:
            return False   # the owner decides cards there (Sent, Undo, the next card): Live gets its dot
        if kind == _live.TASK_ACTION and self.window.reading.current_tab() == SCREEN_HOME \
                and self.window.reading.moment():
            return False   # ... and on Home's plan or brief (a block's Add block, the reply's Send): the same
        self.window.reading.set_tab(hud.TAB_LIVE)
        return True

    def _other_screen(self) -> bool:
        """There is a screen besides the main window's (tests replace this)."""
        main = self.window.screen()
        return any(screen is not main for screen in QGuiApplication.screens())

    def _ensure_live_window(self) -> LiveWindow:
        window = self._live_window
        if window is None:
            window = self._live_window = LiveWindow()
            window.set_hour24(self.config.display.hour24)
            window.dockRequested.connect(self.dock_live)
            window.clearRequested.connect(self.clear_live)
            window.linkClicked.connect(self._on_live_link)
            window.set_summary(self._live_summary)
            from . import second_screen

            second_screen.broker().watch(window, second_screen.LIVE)   # the new look: it goes first on that screen
        return window

    def pop_out_live(self, *, activate: bool = True) -> None:
        """Pop out: the LIVE view in its own window (made once, kept for the session), on another
        screen when there is one; the LIVE tab says where it is. ``activate``: the owner clicked
        (the window comes to the front with the focus); else it shows without the focus."""
        if self.state == STATE_QUITTING or not self.live.enabled:
            return
        window = self._ensure_live_window()
        if not window.isVisible():
            self._live_feed.attach(window.log)
            self._place_live_window(window)
            self.window.reading.set_live_popped(True)
            if activate:
                force_foreground(window)
            else:
                show_without_activating(window)
            logger.info("LIVE popped out")
            self._remember_live_window(popped=True)
        elif activate:
            force_foreground(window)
        else:
            show_without_activating(window)
        self._sync_live_dot()

    def show_live_window(self) -> None:
        """"Show window" on the LIVE tab: the pop-out to the front (restored when minimized)."""
        window = self._live_window
        if window is None or not window.isVisible():
            self.pop_out_live()
            return
        force_foreground(window)

    def dock_live(self) -> None:
        """Dock (the pop-out's close button, Alt+F4, Dock, or "Bring it back here"): the window hides
        (it is kept, never quits) and the LIVE tab shows the steps again. The hidden window's log is
        emptied (no fed view keeps steps or pictures: Clear and the picture caps reach every view
        that is seen) and a picture it showed larger closes; popping out again replays the stream."""
        window = self._live_window
        if window is not None and window.isVisible():
            self._remember_live_window(popped=False)
            window.hide()
            self._live_feed.detach(window.log)
            window.log.clear()
            logger.info("LIVE docked")
        self.window.reading.set_live_popped(False)
        self._sync_live_dot()

    def clear_live(self) -> None:
        """Clear: every finished task leaves both views (a running one stays whole); nothing else
        changes and nothing was saved. A page picture still to be taken for a step that went is not
        taken (nobody would see it)."""
        self.live.clear()
        self._snapshots_call("drop_cleared")
        self._live_unread = False
        self._sync_live_dot()

    def _close_live_window(self) -> None:
        """Quitting: the pop-out goes too (its place and whether it was open are remembered)."""
        window, self._live_window = self._live_window, None
        if window is None:
            return
        try:
            self._remember_live_window(popped=window.isVisible(), window=window)
        except Exception as exc:  # noqa: BLE001 - quitting goes on
            logger.debug("Could not remember the LIVE window (%s)", type(exc).__name__)
        self._live_feed.detach(window.log)
        window.hide()
        window.deleteLater()

    def _place_live_window(self, window: LiveWindow) -> None:
        """The pop-out's first place this session: where it was left last time (assistant.json, if
        that is still on a screen), else on another screen than the main window's (centred), else
        beside the main window (left if it fits, else right), else overlapping it 40 px down-left.
        Later it stays where the owner left it."""
        if self._live_placed:
            window.keep_on_screen()
            return
        self._live_placed = True
        saved = self._saved_live_geometry()
        if saved is not None:
            window.setGeometry(saved)
            window.keep_on_screen()
            return
        main = self.window
        main_screen = main.screen() if main.isVisible() else QGuiApplication.primaryScreen()
        others = [screen for screen in QGuiApplication.screens() if screen is not main_screen]
        target = others[0] if others else main_screen
        area = target.availableGeometry() if target is not None else QRect(0, 0, 1280, 800)
        if others:                                   # the new look: clear of the second screen's strip there
            from . import second_screen

            area = second_screen.broker().room(target.geometry(), area, second_screen.LIVE)
        window.resize(LIVE_WINDOW_SIZE.boundedTo(area.size() - QSize(2 * SCREEN_MARGIN, 2 * SCREEN_MARGIN))
                      .expandedTo(LIVE_WINDOW_MIN_SIZE))
        width, height = window.width(), window.height()
        if others or not main.isVisible():
            x, y = area.x() + (area.width() - width) // 2, area.y() + (area.height() - height) // 2
        else:
            frame = main.frameGeometry()
            y = max(area.top(), min(frame.top(), area.bottom() - height))
            if frame.left() - _LIVE_WINDOW_GAP - width >= area.left():
                x = frame.left() - _LIVE_WINDOW_GAP - width
            elif frame.right() + _LIVE_WINDOW_GAP + width <= area.right():
                x = frame.right() + _LIVE_WINDOW_GAP
            else:
                x, y = frame.left() - 40, frame.top() + 40
        window.move(x, y)
        window.keep_on_screen()

    def _saved_live_geometry(self) -> QRect | None:
        """The pop-out's rectangle from assistant.json, when its centre is still on a screen."""
        try:
            saved = self._prefs_store().live_window
        except Exception:  # noqa: BLE001 - placed afresh then
            return None
        if saved is None:
            return None
        rect = QRect(*saved)
        if rect.width() < LIVE_WINDOW_MIN_SIZE.width() or rect.height() < LIVE_WINDOW_MIN_SIZE.height():
            rect.setSize(rect.size().expandedTo(LIVE_WINDOW_MIN_SIZE))
        center = rect.center()
        if not any(screen.availableGeometry().contains(center) for screen in QGuiApplication.screens()):
            return None
        return rect

    def _remember_live_window(self, *, popped: bool, window: LiveWindow | None = None) -> None:
        """assistant.json keeps the pop-out's place and size and whether it was open (U7b)."""
        window = window or self._live_window
        if window is None:
            return
        rect = window.normalGeometry() if window.isMinimized() else window.geometry()
        if rect.width() <= 0 or rect.height() <= 0:
            return
        self._prefs_store().set_live_window((rect.x(), rect.y(), rect.width(), rect.height()), popped)

    def _restore_live_window(self) -> None:
        """The first time the assistant screen opens: the pop-out comes back (without the focus) when
        it was open when Jarvis last quit."""
        if self._live_restored or not self.live.enabled:
            return
        self._live_restored = True
        try:
            popped = self._prefs_store().live_popped_out
        except Exception:  # noqa: BLE001 - not restored then
            popped = False
        if popped:
            self.pop_out_live(activate=False)

    def _reveal_live(self, link_id: str) -> None:
        """"See every step" (live:<task id>): LIVE comes up (the pop-out to the front when it is
        out) with that task in view and open."""
        try:
            task_id = int(link_id.partition(":")[2])
        except ValueError:
            return
        window = self._live_window
        if window is not None and window.isVisible():
            self.show_live_window()
            window.log.reveal(task_id)
            return
        reading = self.window.reading
        reading.set_tab(hud.TAB_LIVE)
        if reading.current_tab() == hud.TAB_LIVE:
            reading.live_log.reveal(task_id)

    def _on_live_link(self, link: str) -> None:
        """A link in the LIVE log: "tab:jarvis" makes JARVIS current, "live:<id>" shows that task,
        and a result link opens only if it is an allowed https link (open_action_link checks)."""
        if link == "tab:jarvis":
            self.window.reading.set_tab(hud.TAB_JARVIS)
            if self._live_popped() and self.window.isVisible():
                force_foreground(self.window)
        elif link.startswith("live:"):
            self._reveal_live(link)
        elif link.startswith("https://"):
            self.open_action_link(link)

    # ---- NEW briefings and viewing ---------------------------------------------------------

    def _shown_key(self) -> str | None:
        """The briefing key (runstate.briefing_key) of the briefing on the BRIEFING tab, or None
        (nothing rendered yet, a setup error, or a page without an "Updated:" time)."""
        if self.startup_error or self._script is None or self._briefing is None:
            return None
        return briefing_key(self._briefing.header, self.slots)

    def _new_key(self) -> str | None:
        """The shown briefing's key while it is NEW: not viewed, and at most 18 hours old."""
        key = self._shown_key()
        if key is None or self._is_viewed(key):
            return None
        updated = self._briefing.header.updated_at if self._briefing is not None else None
        try:
            if updated is None or self._now() - updated > ANSWER_MAX_AGE:
                return None
        except TypeError:   # naive and aware times mixed: not called new
            return None
        return key

    def _is_viewed(self, key: str) -> bool:
        return key in self._viewed_keys or (self.run_state is not None and self.run_state.is_viewed(key))

    def _is_announced(self, key: str) -> bool:
        return key in self._announced_keys or (self.run_state is not None and self.run_state.is_announced(key))

    def _run_label(self) -> str:
        """"AM" / "PM" of the shown briefing (its run, else the expected run), or ""."""
        if self._script is not None and self._script.run_label in ("AM", "PM"):
            return self._script.run_label
        run = self._briefing.header.run if self._briefing is not None else None
        return run if run in ("AM", "PM") else (self.expected_run or "")

    def _window_active(self) -> bool:
        """The window is the active one (the owner can see the BRIEFING tab); tests replace this."""
        return self.window.isActiveWindow()

    def _on_tab_changed(self, index: int) -> None:
        if index != hud.TAB_LIVE:
            self._mode_auto_opened = 0   # the owner (or an answer) changed tabs: a plan's give-way is spent
        if index == hud.TAB_LIVE:
            self._live_unread = False
        elif index == hud.TAB_MEMORY:
            self._memory_refresh()   # MEMORY shows what memory.json holds now
        elif index == hud.TAB_BRIEFING and self._script is not None and self._script.rundown:
            self._post_rundown_board()   # the rundown's Briefing group on the board (built again in place)
        self._sync_live_dot()
        self._mark_viewed_if_seen()
        self._prod_call("on_tab_changed", index)

    def _on_window_active(self, active: bool) -> None:
        if active:
            self._memory_refresh()   # memory.json may have been edited or deleted meanwhile
        self._mark_viewed_if_seen()

    def _show_briefing_tab(self) -> None:
        """Play, Replay, a section or Read everything from the JARVIS tab: the transcript comes up."""
        if self.window.reading.current_tab() != hud.TAB_BRIEFING:
            self.window.reading.set_tab(hud.TAB_BRIEFING)

    def _mark_viewed_if_seen(self) -> None:
        """A NEW briefing counts as viewed once its BRIEFING tab is current in the active window."""
        if self.state != STATE_READING:
            return
        key = self._new_key()
        if key is None or self.window.reading.current_tab() != hud.TAB_BRIEFING:
            return
        try:
            active = self._window_active()
        except Exception:  # noqa: BLE001 - unknown: not seen yet
            active = False
        if active:
            self._mark_viewed(key)

    def _mark_viewed(self, key: str) -> None:
        """The briefing ``key`` was viewed (or played): remembered, any announcement of it still to
        come is dropped, and every NEW indicator goes."""
        if key not in self._viewed_keys:
            self._viewed_keys.add(key)
            recorded = self.run_state.record_viewed(key) if self.run_state is not None else False
            if not recorded:
                logger.info("The %s briefing was viewed", key)
        self.voice.cancel_key(f"announce:{key}")
        if self._held_key == key:
            self._held_key = None
            self._held_timer.stop()
        self._announce_when_shown = False
        self._sync_new_indicators()
        self._prod_call("on_viewed", key)

    def _sync_new_indicators(self) -> None:
        """NEW everywhere or nowhere: the BRIEFING tab's badge, the speech line while idle, STATUS
        "Updated" and the tray tooltip."""
        key = self._new_key()
        run = self._run_label()
        label = f"Your {run + ' ' if run else ''}briefing is ready to view"
        self.window.reading.set_new_briefing(key is not None, label)
        if self.state == STATE_READING:
            self._update_telemetry()
        if self.state in (STATE_READING, STATE_WAITING):
            self._update_tray()

    def _after_briefing_shown(self) -> None:
        """A briefing was rendered on the BRIEFING tab: NEW indicators, viewing, and the late
        announcement of an open whose greeting could not wait for it."""
        self._sync_new_indicators()
        self._mark_viewed_if_seen()
        if self._announce_when_shown and not self._greeting_pending and not self._arriving:
            self._announce_when_shown = False
            self._announce()

    # ---- greeting and announcement ---------------------------------------------------------

    def _pick_greeting(self) -> Greeting:
        """A random greeting for now that was not heard recently (never the last one); remembered."""
        prefs = self._prefs_store()
        line = pick_greeting(self._now(), prefs.recent_greetings, self._rng)
        prefs.remember_greeting(line.id)
        return line

    def _begin_greeting(self, *, wait: bool) -> None:
        """An OPEN (a new process, or an activation that restores a hidden or minimized window): the
        greeting line goes into the conversation at once; it is spoken (with "Your AM briefing is
        ready to view." and one safe fact folded in) once the first fetch answered, at most 3 s
        later (``wait``), or at once when the briefing is already known."""
        self._last_greeting_at = time.monotonic()
        assistant = self.config.assistant
        self._greeting_timer.stop()
        self._greeting_line = self._pick_greeting() if assistant.greet else None
        self._greeting_entry = None
        if self._greeting_line is not None:
            self._greeting_entry = self._jarvis(self._greeting_line.text(assistant.address))
        self._greeting_pending = True
        if wait and self._script is None and self.fetching and not self.startup_error:
            self._greeting_timer.start(_GREETING_WAIT_MS)
        else:
            self._finish_greeting()

    def _finish_greeting(self) -> None:
        """Compose and say the greeting (at most three sentences); an announcement that could not
        be folded in comes on its own (now, or when the briefing is rendered)."""
        if not self._greeting_pending:
            return
        self._greeting_pending = False
        self._greeting_timer.stop()
        assistant = self.config.assistant
        line = self._greeting_line
        key = self._new_key()
        if key is None and self._script is None and not self.startup_error:
            self._announce_when_shown = True   # announced on its own once it is shown
        fold = (key is not None and not self._is_announced(key) and key != self._held_key
                and not self._hold_speech_now())
        if line is None:
            if key is not None:
                self._announce()
            return
        announce_text = (announcement(self._run_label(), assistant.address, after_greeting=True,
                                      count=self._rundown_count()) if fold else "")
        context = self._greeting_context() if assistant.greeting_context else ""
        # A question ("How can I help, sir?") or a second "ready" never comes before the rest.
        text = compose_opening(line.text(assistant.address), announce_text, context,
                               plain=salutation(self._now()).text(assistant.address))
        if self._greeting_entry is not None:
            link = (VIEW_BRIEFING_TEXT, VIEW_BRIEFING_LINK) if fold else (None, None)
            self.window.reading.conversation.update(self._greeting_entry, text=text, link_text=link[0],
                                                    link_id=link[1])
        spoken = self._say(KIND_GREETING, text, key=f"announce:{key}" if fold else "")
        logger.info("Greeting %s%s (%s)", line.id, " with the announcement" if fold else "",
                    "spoken" if spoken else "text only")
        self._queue_context_tiles(spoken)
        if fold and key is not None:
            self._set_announced(key, spoken)
        elif key is not None:
            self._announce()   # e.g. held while the session is locked

    def _greeting_context(self) -> str:
        """ONE short sentence that is safe to say aloud: counts and times only, never a name, a title, a subject
        or an address ("Your next meeting is at 2 PM, and two replies are waiting."); proposals waiting alone
        keep "Two proposals are waiting for your OK." Only data already loaded; never waits for Google."""
        try:
            return context_view.spoken_context(self._context_facts())
        except Exception as exc:  # noqa: BLE001 - the greeting goes on without a fact
            logger.debug("No greeting fact (%s)", type(exc).__name__)
            return ""

    def _context_facts(self) -> context_view.ContextFacts:
        """What Home's context tiles show (memory only, never logged): the next timed meeting today, the oldest
        thread waiting on the owner (the bundle's follow-ups), the nearest deadline and the waiting proposals."""
        now = self._now()
        meeting = None
        self._next_meeting_event = None
        if self._agenda_status == _AGENDA_OK and self._agenda_events:
            today = []
            for event in self._agenda_events:
                if event.start is None or event.all_day:
                    continue
                start = event.start.astimezone(now.tzinfo) if now.tzinfo is not None else event.start
                if now < event.start and start.date() == now.date():
                    today.append((event.start, start, event.title, event))
            if today:
                _key, start, title, event = min(today, key=lambda item: item[0])
                meeting = (start, title)
                self._next_meeting_event = event        # Record on the tile opens this meeting's start card
        thread, replies = None, 0
        controller = getattr(self, "productivity", None)
        if controller is not None and self._followups_section_on():
            view = controller.followups()
            if not view.off and view.waiting:
                oldest = view.waiting[0]                  # oldest first
                thread, replies = (oldest.who, oldest.subject), len(view.waiting)
        deadline, deadline_at = None, None
        agenda = self.config.agenda
        from_calendar = deadlines_from_events(self._agenda_events or (), now, agenda.deadline_days,
                                              agenda.deadline_keywords)
        for item in merge_deadlines(self._page_deadlines, from_calendar, now, agenda.deadline_days):
            label, _urgency = due_label(item.due, now)
            if label == "OVERDUE":
                continue
            deadline = (label, item.title)
            if isinstance(item.due, datetime):
                due = item.due.astimezone(now.tzinfo) if (item.due.tzinfo and now.tzinfo) else item.due
                if due.date() == now.date():
                    deadline_at = due
            break
        meetings = getattr(self, "meetings", None)        # Record on the tile: [meetings] on, nothing recording
        record = meetings is not None and not meetings.is_recording()
        return context_view.ContextFacts(meeting=meeting, thread=thread, deadline=deadline,
                                         deadline_at=deadline_at, approvals=len(self._pending_actions()),
                                         replies=replies, record=record)

    def _queue_context_tiles(self, spoken: bool) -> None:
        """The greeting or the announcement was said: Home's context tiles fly out as the line starts (at once
        when it is shown as text only; at the latest after 8 s). Logged by kind and count only."""
        try:
            infos = context_view.context_tiles(self._context_facts())
        except Exception as exc:  # noqa: BLE001 - Home goes on without its tiles
            logger.debug("No context tiles (%s)", type(exc).__name__)
            return
        if not infos or self.state != STATE_READING:
            return
        logger.info("Home context: %d tile(s) (%s)", len(infos), ", ".join(info.kind for info in infos))
        self._context_tiles = list(infos)
        if self._context_timer is None:
            self._context_timer = QTimer(self)
            self._context_timer.setSingleShot(True)
            self._context_timer.timeout.connect(self._show_context_tiles)
        self._context_timer.start(8000 if spoken else 0)

    def _show_context_tiles(self) -> None:
        infos, self._context_tiles = self._context_tiles, []
        if self._context_timer is not None:
            self._context_timer.stop()
        if infos and self.state == STATE_READING:
            self.window.reading.show_context(infos)

    def _locked_now(self) -> bool:
        try:
            return bool(self._locked())
        except Exception:  # noqa: BLE001 - unknown: not locked
            return False

    def _hold_speech_now(self) -> bool:
        """An announcement waits instead of being said: the session is locked, or a meeting records (said once it
        stops, if the briefing is still new)."""
        return self._locked_now() or self._meeting_recording()

    def _announce(self, *, greeting: bool = False) -> bool:
        """"Sir, your AM briefing is ready to view." once per briefing: a conversation entry with a
        View briefing link and one utterance (with a greeting before it when ``greeting``). Never
        for a viewed, old, placeholder or erroneous briefing. While the session is locked the entry
        is added at once and the utterance waits for the unlock. True when it was announced or
        held now."""
        key = self._new_key()
        if key is None or self._is_announced(key) or key == self._held_key:
            return False
        if self._defer_announce(greeting):
            return True
        assistant = self.config.assistant
        run = self._run_label()
        count = self._rundown_count()
        # A scheduled arrival: the owner did not open Jarvis, so no "Welcome back" or "How can I
        # help?" - the hour's plain "Good morning, sir." before the announcement.
        line = salutation(self._now()) if greeting and assistant.greet else None
        if line is not None:
            self._prefs_store().remember_greeting(line.id)
            self._last_greeting_at = time.monotonic()
            text = compose_opening(line.text(assistant.address),
                                   announcement(run, assistant.address, after_greeting=True, count=count))
            kind = KIND_GREETING
        else:
            text, kind = announcement(run, assistant.address, count=count), KIND_ANNOUNCE
        self._jarvis(text, link=(VIEW_BRIEFING_TEXT, VIEW_BRIEFING_LINK))
        if line is not None:
            logger.info("Greeting %s with the announcement", line.id)
        if self._hold_speech_now():
            self._held_key, self._held_text, self._held_kind = key, text, kind
            self._held_timer.start(_LOCK_RECHECK_MS)
            logger.info("Announced the %s briefing (held: %s)", key,
                        "a meeting records" if self._meeting_recording() else "session locked")
            return True
        spoken = self._say(kind, text, key=f"announce:{key}")
        self._set_announced(key, spoken)
        self._toast_announcement()
        self._queue_context_tiles(spoken)
        return True

    def _set_announced(self, key: str, spoken: bool) -> None:
        how = "spoken" if spoken else "text only"
        self._announced_keys.add(key)
        if self.run_state is not None:
            self.run_state.record_announced(key, how)
        logger.info("Announced the %s briefing (%s)", key, how)
        self._prod_call("on_announced", key)   # the AM one may bring the plan offer (4.3)

    def _toast_announcement(self) -> None:
        """The announcement made while the owner is elsewhere (a scheduled arrival shown without the focus, a
        newer briefing over a minimized window, one held for the unlock): Jarvis's toast with View too. Never
        for the greeting of an open the owner asked for (that one folds the announcement in itself)."""
        if not self._window_active():
            self._post_toast(states_view.toast_briefing_line(self._run_label(), self.config.assistant.address,
                                                             count=self._rundown_count()),
                             states_view.VIEW_TEXT, TOAST_VIEW)

    def _on_held_timer(self) -> None:
        """An announcement held while the session was locked: said after the unlock, if the
        briefing is still NEW and unannounced."""
        key = self._held_key
        if key is None or self.state == STATE_QUITTING:
            return
        if self._hold_speech_now():
            self._held_timer.start(_LOCK_RECHECK_MS)
            return
        self._held_key = None
        if self._new_key() != key or self._is_announced(key):
            return
        self._set_announced(key, self._say(self._held_kind, self._held_text, key=f"announce:{key}"))
        self._toast_announcement()

    # ---- scheduled arrival and newer briefings -----------------------------------------------

    def _show_assistant(self, *, take_focus: bool) -> None:
        """The assistant screen on its JARVIS tab: in front with the focus, or shown on top without
        taking it (a scheduled arrival; a minimized window is restored where it was)."""
        if self.state != STATE_READING:
            self.enter_reading(autoplay=False, settle=False)
        self.window.reading.set_tab(hud.TAB_JARVIS)
        if take_focus:
            force_foreground(self.window)
        else:
            show_without_activating(self.window)

    def _arrive(self) -> None:
        """The scheduled run's fresh briefing is here: shown without the focus and announced with a
        greeting before it, unless it was announced or viewed already (then the process just ends).
        A setup error is shown the same way, as text only (never held for a call: nothing is said). On a call
        (quiet during calls) the briefing waits for the call's end (_on_call_changed), at most until the catch-up
        window closes (_call_deadline: then nothing is shown and the hidden run ends)."""
        if self.startup_error:
            self._arriving = True
            try:
                self._show_assistant(take_focus=False)
            finally:
                self._arriving = False
            headline = _split_startup_error(self.startup_error)[0].rstrip(".")
            self._jarvis(f"I can't reach your briefing: {headline}.", tone=hud.TONE_WARN)
            logger.info("Showing the setup error without the focus (nothing is said)")
            return
        if self._call_quiet():
            self._hold_arrival_for_call()
            return
        key = briefing_key(self._briefing.header, self.slots) if self._briefing is not None else None
        if key is not None and (self._is_announced(key) or self._is_viewed(key)):
            logger.info("The %s briefing was already announced; nothing to show", self.expected_run or key)
            self.quit()
            return
        logger.info("The %s briefing arrived: showing it without the focus", self.expected_run or "new")
        self._arriving = True
        try:
            self._show_assistant(take_focus=False)
        finally:
            self._arriving = False
        self.record_shown()   # diagnostics: when its slot was first shown
        self._announce(greeting=True)

    def _open_from_waiting(self, *, greet: bool) -> None:
        """WAITING -> the assistant screen with the focus (an OPEN activation, or the tray's Show);
        the poll goes on in the background and its arrival is announced (no greeting)."""
        if self.expected_run and self.fetching:
            self._background_run = self.expected_run
        self._show_assistant(take_focus=True)
        if self.ask is not None:
            self.window.reading.command_bar.focus_input()
        if greet:
            self._begin_greeting(wait=False)
        else:
            self._announce_when_shown = self._script is None

    def _is_newer_briefing(self, briefing: Briefing) -> bool:
        """While a briefing is shown: the run waited for in the background has its fresh one, and it
        is another briefing (another key) than the one on screen."""
        if self._background_run is None or not self._freshness(briefing).fresh:
            return False
        return briefing_key(briefing.header, self.slots) != self._shown_key()

    def _newer_briefing(self, briefing: Briefing) -> None:
        """Show the newer briefing at once when nothing is playing; never cut a listen short (it
        shows when this reading ends; Done quits as usual), nor a Send's / Cancel's hidden hold (it
        shows when the hold is over: the Undo the card offers stays the whole hold)."""
        run = self._background_run or self.expected_run or ""
        self._background_run = None
        self._stop_fetch()
        if self.player.state in (IDLE, FINISHED) and self._send_hold is None:
            self._replace_briefing(briefing)
            return
        self._pending_briefing = briefing
        self._pending_run = run or "new"
        if self.player.state in (IDLE, FINISHED):
            logger.info("The %s briefing is ready; it shows when the hold is over", run)
            return
        logger.info("The %s briefing is ready; it shows when this reading ends", run)
        self._flash_note(self._pending_note(), sticky=True)

    def _replace_briefing(self, briefing: Briefing) -> None:
        """The shown briefing gives way to a newer one: rendered from the top, NEW, announced."""
        logger.info("Showing the newer %s briefing", briefing.header.run or "")
        self._reset_reading("a newer briefing replaced the shown one")
        self._autoplay = False
        self._briefing = self._take_actions(briefing)
        self._begin_reading()
        if self.window.isVisible() and self.window.isMinimized():
            show_without_activating(self.window)
        self._announce()

    def _reset_reading(self, reason: str) -> None:
        """Clear the reading screen for another briefing (nothing is playing)."""
        if self._send_hold is not None:   # the owner already saw "Sent": it goes now
            logger.info("Leaving the reading screen (%s) during a hold: sending it now", reason)
            self._finish_send_hold()
        if self._dialog is not None:
            self._dialog.reject()
        if self._account_dialog is not None:
            self._account_dialog.reject()   # unanswered: asked again at the next Send or Approve
        self._recheck_timer.stop()
        self._note_timer.stop()
        self._replace_player()
        self._script = None
        self._include_ignored = False
        self._has_played = False
        self._pending_run = None
        self._pending_briefing = None
        self._note = ""
        self._sections_started = set()
        self._last_section = None
        self._read_slot = None
        self._reading_settled = False
        self._autoplay = True
        reading = self.window.reading
        reading.show_message("")   # the next briefing renders from the top
        reading.set_rundown("", "", "")
        self.blocks.clear()
        self._rundown_rescript_due = False
        reading.set_sections([], "")
        reading.set_steps([])
        self._set_briefing_speech("")

    # ---- scripts and speech -------------------------------------------------------------

    def _build_script(self, include_note: bool) -> Script:
        briefing = self._briefing
        assert briefing is not None
        return build_script(
            briefing, now=self._now(), expected_run=self.expected_run,
            freshness=self._freshness(briefing),
            include_note=include_note, ignore_names=self.config.sections.ignore,
            announce=self.config.sections.announce, actions=self._pending_page_actions())

    def _refresh_prefetch(self) -> None:
        """Prepare audio for the briefing while the prompt shows (rebuilt when it changes); while the start-up line
        holds it (``_hold_prerender``) the newest script waits."""
        if self.state in (STATE_READING, STATE_QUITTING) or self._briefing is None:
            return
        # No stale note while still waiting for the run; a one-off re-check keeps it.
        include_note = not self._polling or self.expected_run is None
        script = self._reading_script(include_note)
        if script is None:
            return          # the rundown is being made: its audio is prepared once it is in
        unchanged = self._prefetch is not None and script.sections == self._prefetch.sections
        self._prefetch = script
        if self._prerender_held:
            if not unchanged or self._prerender_due is not None:
                self._prerender_due = (script, include_note)
            return
        if not unchanged:
            self._submit_all(script)
            if not include_note:
                self._warm_noted_intro(script)

    def _hold_prerender(self) -> None:
        """At start (the local voice): the briefing's audio is made only once his start-up line was said, or it was
        shown as text only, or the owner reads, or _PRERENDER_WAIT_MS went by - so his first words never wait behind
        the briefing's sections, nor come in the Windows voice for it. Nothing to wait for when he does not speak."""
        if not self.config.assistant.speak or self._voice_silent():
            return
        self._prerender_held, self._prerender_heard, self._prerender_due = True, False, None
        self._prerender_began = time.monotonic()
        self._prerender_timer.start()

    def _release_prerender(self, why: str) -> None:
        """The start-up line is over (``why``: a reason word): what waits is made now."""
        if not self._prerender_held:
            return
        self._prerender_held, self._prerender_heard = False, False
        self._prerender_timer.stop()
        due, self._prerender_due = self._prerender_due, None
        logger.info("Briefing audio: waited %d ms for the start-up line (%s)",
                    int((time.monotonic() - self._prerender_began) * 1000), why)
        if due is None or self.state == STATE_QUITTING:
            return
        script, include_note = due                      # the newest script (each change while held replaced it)
        self._submit_all(script)
        if not include_note:
            self._warm_noted_intro(script)

    def _warm_noted_intro(self, script: Script) -> None:
        """Also synthesize the intro with the stale note, so Read now during the wait starts at once.

        Audio files are content-addressed, so the reading script's intro is then a cache hit.
        """
        if script.rundown:
            return          # the rundown's section carries the note itself
        noted = self._build_script(include_note=True)
        if self._tts is None or not noted.stale or noted.sections[0] == script.sections[0]:
            return
        self._tts.submit(self._generation, _WARMUP_INDEX, noted.sections[0])

    def _submit_all(self, script: Script) -> None:
        """New TTS generation for ``script``: non-ignored sections first, ignored ones last."""
        self._generation += 1
        self._audio, self._failed = {}, set()
        self._audio_ready_logged = False
        if self._tts is None:
            return
        self._tts.set_generation(self._generation)
        order = script.section_indices(False)
        order += [index for index in range(len(script.sections)) if index not in order]
        for index in order:
            self._tts.submit(self._generation, index, script.sections[index])
        logger.info("Preparing audio for %d section(s)", len(order))
        self._activity(hud.TAG_RUN, "Preparing audio", _plural(len(order), "section"))

    def _on_tts_result(self, generation: int, index: int, audio: SectionAudio | None,
                       error: str | None) -> None:
        if generation != self._generation or self.state == STATE_QUITTING:
            return
        if index == _WARMUP_INDEX:   # only warmed the synthesizer's cache
            return
        if audio is None:
            self._on_tts_failed(index, error)
        else:
            self._on_tts_audio(index, audio)
        self._log_audio_ready()
        self._refresh_views()

    def _on_tts_audio(self, index: int, audio: SectionAudio) -> None:
        self._audio[index] = audio
        if audio.segments and audio.engine != self._engine:
            logger.info("Speech engine: %s", {SAPI: "Windows offline voice (SAPI)",
                                              LOCAL: "the local voice (made on this PC)"}.get(audio.engine,
                                                                                            "edge-tts online voice"))
            self._engine = audio.engine
        if self._script is not None:
            self.player.set_audio(index, audio)

    def _on_tts_failed(self, index: int, error: str | None) -> None:
        logger.warning("No audio for section %d: %s", index, error)
        self._failed.add(index)
        script = self._script or self._prefetch
        if script is not None and 0 <= index < len(script.sections):
            self._activity(hud.TAG_STOP, "Couldn't generate audio", _section_title(script.sections[index]))
        if self._script is not None:
            self.player.mark_failed(index)
            self._flash_note("Couldn't generate audio for one section")

    def _log_audio_ready(self) -> None:
        script = self._script or self._prefetch
        if script is None or self._audio_ready_logged:
            return
        needed = script.section_indices(False)
        if any(index not in self._audio and index not in self._failed for index in needed):
            return
        self._audio_ready_logged = True
        if all(index in self._failed for index in needed):
            return
        voice = ("offline voice" if self._uses_offline_voice() else "local voice" if self._engine == LOCAL
                 else "edge voice")
        self._activity(hud.TAG_DONE, "Audio ready", f"{voice} {DOT} {_plural(len(needed), 'section')}")

    def _uses_offline_voice(self) -> bool:
        return any(audio.engine == SAPI and audio.segments for audio in self._audio.values())

    # ---- prompt ------------------------------------------------------------------------

    def show_prompt(self, take_focus: bool) -> None:
        if self.state in (STATE_READING, STATE_QUITTING):
            return
        self._snooze_timer.stop()
        self.state = STATE_PROMPT
        if not self.startup_error and self._briefing is None and not self.fetching:
            self._start_fetch(self.expected_run)   # retry after an earlier failure
        elif self._needs_recheck():
            # One look, not a new 15-minute wait: the headline stays "may be stale"
            # until a fresh page arrives (e.g. a briefing that landed after the poll).
            logger.info("Re-checking Notion: the cached briefing is stale")
            self._start_fetch(None)
        minimized = self.window.isVisible() and self.window.isMinimized()
        if minimized:   # back where it was minimized, first, so it is laid out as a normal window
            self._bring_up(take_focus)
        self.window.show_prompt_view()
        self._refresh_prompt()
        if not minimized:
            self.window.place()
            self._bring_up(take_focus)
        self.window.keep_on_screen()
        self.window.prompt.setFocus(Qt.FocusReason.OtherFocusReason)
        self._start_prompt_timers()
        self._update_tray()
        self._sync_agenda_timer()
        logger.info("Prompt shown (%s)", "taking focus" if take_focus else "without taking focus")
        self.record_shown()   # only the first show of a slot is kept

    def _bring_up(self, take_focus: bool) -> None:
        if take_focus:
            force_foreground(self.window)
        else:
            show_without_activating(self.window)

    def _start_prompt_timers(self) -> None:
        if self.startup_error:   # Later is disabled, so there is nothing to count down to
            self._stop_prompt_timers()
            return
        self._ignore_timer.start(self.config.prompt.ignore_after_seconds * 1000)
        self._tick_timer.start()
        self._update_countdown()

    def _stop_prompt_timers(self) -> None:
        self._ignore_timer.stop()
        self._tick_timer.stop()
        self.window.prompt.set_countdown("")

    def _update_countdown(self) -> None:
        if not self._ignore_timer.isActive():
            self.window.prompt.set_countdown("")
            return
        seconds = math.ceil(max(0, self._ignore_timer.remainingTime()) / 1000)
        minutes = self.config.prompt.later_short_minutes
        self.window.prompt.set_countdown(
            f"Asking again in {minutes} min if there is no answer ({seconds // 60}:{seconds % 60:02d})")

    def later(self, minutes: int) -> None:
        """Hide the prompt and bring it back after ``minutes``."""
        if self.state != STATE_PROMPT or self.startup_error:
            return
        minutes = max(1, int(minutes))
        self._stop_prompt_timers()
        self.window.hide()
        self.state = STATE_SNOOZED
        self._snooze_timer.start(minutes * 60_000)
        at = format_time(self._now() + timedelta(minutes=minutes))
        self._update_tray(f"Briefing: asking again at {at}")
        logger.info("Later (%d min): asking again at %s", minutes, at)

    def _on_prompt_ignored(self) -> None:
        if self.state != STATE_PROMPT:
            return
        logger.info("Prompt ignored for %d s", self.config.prompt.ignore_after_seconds)
        self.later(self.config.prompt.later_short_minutes)

    def _on_snooze_timeout(self) -> None:
        if self.state == STATE_SNOOZED or (self.state == STATE_PROMPT and self._minimized):
            self.show_prompt(take_focus=self.config.prompt.refocus_on_reprompt)

    # ---- minimize ---------------------------------------------------------------------------

    def _on_window_state(self) -> None:
        """The window was minimized or restored: its minimize button, its taskbar button, Win+Down,
        the tray icon or the hotkey. Hiding it for the desktop HUD is not a minimize, and coming back
        from the HUD is not a restore."""
        window = self.window
        if self._hud_active():
            self._minimized = False
            return
        minimized = window.isVisible() and window.isMinimized()
        if minimized == self._minimized:
            return
        self._minimized = minimized
        if minimized:
            logger.info("Window minimized (%s)", self.state)
            self._on_minimized()
        elif window.isVisible():   # not when a minimized window is hidden (Close from the taskbar, quit)
            logger.info("Window restored (%s)", self.state)
            self._on_restored()

    def _on_minimized(self) -> None:
        """A prompt asks again after the short Later, from its taskbar button. The reading keeps playing,
        and a Send's hidden hold goes on (it was approved and shows Sent; nothing waits to be watched)."""
        if self.state == STATE_PROMPT and not self.startup_error:
            minutes = self.config.prompt.later_short_minutes
            self._stop_prompt_timers()
            self._snooze_timer.start(minutes * 60_000)
            at = format_time(self._now() + timedelta(minutes=minutes))
            self._update_tray(f"Briefing: asking again at {at}")
            logger.info("Prompt minimized: asking again at %s unless it is restored first", at)

    def _on_restored(self) -> None:
        """A prompt restored by hand waits for an answer again, with a new countdown."""
        if self.state == STATE_PROMPT and self.window.isVisible() and self._snooze_timer.isActive():
            self._snooze_timer.stop()
            self._start_prompt_timers()
            self._update_tray()

    def read_now(self) -> None:
        if self.state != STATE_PROMPT or self.startup_error:
            return
        logger.info("Read now")
        self.enter_reading()

    def dismiss(self) -> None:
        logger.info("Dismissed")
        self.record_answer("dismissed")
        self.quit()

    def _on_close_requested(self) -> None:
        if self.state == STATE_READING and self._hud_active():
            # Jarvis never closes the window it hid for the desktop HUD; a close from outside (Windows) quits as the
            # tray's Quit does - never back to the prompt over the HUD.
            logger.info("Window closed while on the desktop HUD")
            self._quit_from_hud()
        elif self.state == STATE_READING:
            logger.info("Window closed on the reading screen")
            self.done()
        elif self.state == STATE_PROMPT and self.startup_error:
            self.dismiss()
        elif self.state == STATE_PROMPT:
            logger.info("Window closed on the prompt")
            self.later(self.config.prompt.later_short_minutes)

    # ---- prompt text ----------------------------------------------------------------------

    def _refresh_views(self) -> None:
        if self.state in (STATE_PROMPT, STATE_SNOOZED):
            self._refresh_prompt()
        elif self.state == STATE_READING:
            self._update_reading_controls()
        self._update_service_chips()

    def _refresh_prompt(self) -> None:
        headline, detail, status, is_error = self._prompt_text()
        prompt = self.window.prompt
        prompt.set_content(headline, detail, status, is_error, can_read=not self.startup_error)
        prompt.set_state(self._prompt_orb_state())
        prompt.set_pending(len(self._pending_actions()))
        if self.state == STATE_PROMPT:
            self.window.fit_prompt()

    def _prompt_orb_state(self) -> str:
        """Waiting on the user; working while the first fetch runs; standby when there is a problem."""
        if self.startup_error:
            return hud.ORB_STANDBY
        if self._briefing is None:
            return hud.ORB_WORKING if self._fetch_error is None else hud.ORB_STANDBY
        return hud.ORB_WAITING

    def _prompt_text(self) -> tuple[str, str, str, bool]:
        """(headline, detail, status, status_is_error) for the current situation."""
        if self.startup_error:   # "Notion token missing." / "Notion page ID missing." and what to do
            headline, detail = _split_startup_error(self.startup_error)
            return headline, detail, "", False
        briefing = self._briefing
        run = self.expected_run or (briefing.header.run if briefing else None)
        if briefing is not None:
            return self._prompt_text_for(briefing, _ready_headline(run))
        if self._fetch_error is None:
            return _ready_headline(run), "Checking Notion...", "", False
        retry = f"Retrying {self._interval_text()}." if self.fetching else ""
        return "Couldn't load your briefing.", str(self._fetch_error), retry, True

    def _prompt_text_for(self, briefing: Briefing, ready: str) -> tuple[str, str, str, bool]:
        now = self._now()
        fresh = self._freshness(briefing).fresh
        label = updated_label(briefing.header, now) + self._run_suffix(briefing)
        audio_status, audio_error = self._audio_status()
        if not self.expected_run or fresh:
            return ready, label, audio_status, audio_error
        if self._polling:
            status = (f"Checking {self._interval_text()} until {format_time(self._poll_deadline)}. "
                      "Read now plays the last one.")
            return (f"Your {self.expected_run} briefing hasn't arrived yet.",
                    self._last_update_text(briefing, now), status, False)
        return (f"Your {self.expected_run} briefing may be stale. Hear it anyway?",
                label, audio_status, audio_error)

    def _run_suffix(self, briefing: Briefing) -> str:
        run = briefing.header.run
        return f" - {run} run" if self.expected_run and run and run != self.expected_run else ""

    @staticmethod
    def _last_update_text(briefing: Briefing, now: datetime) -> str:
        when = describe_updated(briefing.header.updated_at, now)
        if not when:
            return updated_label(briefing.header, now)
        run = f" ({briefing.header.run} run)" if briefing.header.run else ""
        return f"Last update: {when}{run}"

    def _audio_status(self) -> tuple[str, bool]:
        script = self._prefetch
        needed = script.section_indices(False) if script is not None else []
        if script is None or any(i not in self._audio and i not in self._failed for i in needed):
            return "Preparing audio...", False
        failed = [i for i in needed if i in self._failed]
        if failed:
            whole = len(failed) == len(needed)
            return ("Couldn't prepare the audio" if whole else "Audio ready, but part of it failed"), True
        return ("Audio ready (offline voice)" if self._uses_offline_voice() else "Audio ready"), False

    def _interval_text(self) -> str:
        seconds = self.config.polling.interval_seconds
        if seconds == 60:
            return "every minute"
        if seconds % 60 == 0:
            return f"every {seconds // 60} minutes"
        return f"every {seconds} seconds"

    # ---- reading -------------------------------------------------------------------------

    def enter_reading(self, *, autoplay: bool = True, settle: bool = True) -> None:
        """Switch to the reading screen (Read now, --now, or an activation with now=true).

        ``autoplay=False`` (``--ask``): the briefing waits for Play. ``settle=False``: the
        scheduled slot stays open until the briefing is played (Play), so the catch-up still asks
        about a briefing that was never heard."""
        if self.state in (STATE_READING, STATE_QUITTING):
            return
        self._stop_prompt_timers()
        self._snooze_timer.stop()
        was_visible = self.window.isVisible()
        self.state = STATE_READING
        self._autoplay = autoplay
        self._reading_settled = False
        if settle:
            self._settle_reading()   # Read now, --read, or an older hotkey
        # Reading at once shows the Briefing screen; opening for the assistant shows Home.
        self.window.reading.set_greeting(self._resting_greeting())
        self.window.reading.set_tab(hud.TAB_BRIEFING if autoplay else hud.TAB_JARVIS)
        self.window.show_reading_view()
        if not was_visible:
            self.window.place()
        self._update_tray()
        self._render_agenda()
        self._request_agenda()
        self._sync_agenda_timer()
        self._prod_sync()
        self._standing_soon()
        self._restore_live_window()
        if self.startup_error:
            self._show_reading_error(self.startup_error, can_retry=False)
        elif self._briefing is None:
            self._start_loading(restart=False)
        elif self._worth_rechecking_first():
            self._recheck_before_reading()
        else:
            self._begin_reading()

    def _settle_reading(self) -> None:
        """This reading answers its scheduled slot (once): at Read now, or at the first Play of a
        reading screen opened for Ask."""
        if self._reading_settled:
            return
        self._reading_settled = True
        if not self.startup_error:
            self._read_slot = self.record_answer("read")

    def _worth_rechecking_first(self) -> bool:
        """The briefing we have is not fresh and Notion may have a newer one by now."""
        if self._cached_is_fresh():
            return False
        if self.fetching:
            return self._fetch_attempts == 0   # its first answer is on the way
        return not self._checked_recently()

    def _recheck_before_reading(self) -> None:
        """Ask Notion once more before freezing a stale copy, but never wait long for it."""
        logger.info("Re-checking Notion before reading: the cached briefing is stale")
        self._show_loading()
        if not self.fetching:
            self._start_fetch(None)
        self._recheck_timer.start(_RECHECK_WAIT_MS)

    def _on_recheck_timeout(self) -> None:
        if self.state == STATE_READING and self._script is None and self._briefing is not None:
            logger.info("Notion did not answer in time; reading the briefing fetched earlier")
            self._begin_reading()

    def _start_loading(self, *, restart: bool) -> None:
        self._show_loading()
        if restart or not self.fetching or self._fetch_error is not None:
            # Take the first successful fetch now (freshness is still judged for the
            # note) instead of waiting out a polling interval after an error. A fetch
            # whose first attempt is still running (no briefing, no error) is left to
            # finish: that attempt hands over whatever it finds. A run waited for in the
            # background (a scheduled run the owner opened Jarvis into) keeps being
            # waited for: its poll starts over at once instead of giving way.
            keep = self._fetch_poll_run if self._background_run is not None and self._polling else None
            self._start_fetch(keep)

    def _show_loading(self) -> None:
        reading = self.window.reading
        self._reading_error = False
        reading.set_header(f"{self.expected_run} briefing" if self.expected_run else "Briefing", "")
        reading.show_message(LOADING_TEXT)
        reading.set_status("Loading")
        self._set_briefing_speech("")
        reading.set_controls("Play", False, False)
        reading.set_read_everything(False, "Available once the briefing has loaded")
        self._update_reading_controls()

    def _on_loading_error(self) -> None:
        """A fetch attempt failed while the reading screen waits for a briefing."""
        if self.state != STATE_READING or self._script is not None or self._fetch_error is None:
            return
        if self._briefing is not None:
            logger.info("Notion could not be reached; reading the briefing fetched earlier")
            self._begin_reading()
            return
        message = str(self._fetch_error)
        if self.fetching:
            message += f" Retrying {self._interval_text()}."
        self._show_reading_error(message, can_retry=True)

    def _show_reading_error(self, message: str, *, can_retry: bool) -> None:
        reading = self.window.reading
        self._reading_error = True
        if not reading.title.text():
            reading.set_header("Briefing", "")
        reading.show_message(message, is_error=True)
        reading.set_status("Couldn't load the briefing", is_error=True)
        self._set_briefing_speech("")
        reading.set_controls("Retry", can_retry, False)
        reading.set_read_everything(False, "Available once the briefing has loaded")
        self._update_reading_controls()

    def retry(self) -> None:
        if self.state != STATE_READING or self._script is not None or self.startup_error:
            return
        logger.info("Retry loading the briefing")
        self._start_loading(restart=True)

    def _begin_reading(self) -> None:
        """Freeze the briefing, render it and start playback (unless it waits for Play)."""
        if not self._keeps_polling():
            self._stop_fetch()
        self._recheck_timer.stop()
        script = self._reading_script(include_note=True)
        if script is None:
            self._show_rundown_wait()           # the rundown is being made: never the whole page in its place
            return
        if self._autoplay:
            self._release_prerender("reading")   # it plays now: nothing waits for the start-up line any more
        if self._prerender_held:                 # shown, waiting for Play: its audio still waits for his first line
            self._prerender_due = (script, True)
        elif self._prefetch is None or script.sections != self._prefetch.sections:
            self._submit_all(script)
        self._script = script
        self._include_ignored = False
        self._reading_error = False
        self._sections_started = set()
        self._last_section = None
        self._skip_pending = False
        logger.info("Reading the briefing: %d section(s)%s%s", len(script.section_indices(False)),
                    ", with a stale note" if script.stale else "", "" if self._autoplay else " (waiting for Play)")
        self._render_reading()
        if self._autoplay and (self._meeting_recording() or self._call_quiet()):
            self._autoplay = False                # a meeting records or a call: the briefing waits for Play
            logger.info("%s: the briefing waits for Play",
                        "A meeting records" if self._meeting_recording() else "On a call")
        if self._autoplay:
            self._start_playback(script.section_indices(False))
        self._after_briefing_shown()

    def _keeps_polling(self) -> bool:
        """A background wait for a run (--run X --open, a scheduled launch while the assistant screen
        shows) goes on after a briefing is shown, until that run's fresh one is in."""
        return self._background_run is not None and self._polling and not self._cached_is_fresh()

    def _render_reading(self) -> None:
        script, reading = self._script, self.window.reading
        assert script is not None
        title = f"{script.run_label} briefing" if script.run_label else "Briefing"
        stale = f"May be stale - {script.updated_label}" if script.stale else ""
        reading.set_header(title, script.updated_label, stale)
        reading.set_script(script, self._include_ignored)
        made = self.rundown.current(self._briefing) if script.rundown else None
        if made is not None:
            words = " ".join(item.spoken for item in script.sections[0].items)
            reading.set_rundown(rundown_ui.kicker_text(script.run_label, len(made.items), rundown_ui.say_seconds(words)),
                                rundown_ui.heading(len(made.items), self.config.assistant.address),
                                rundown_ui.rundown_body(made))
        else:
            reading.set_rundown("", "", "")
        self.blocks.on_script(script)             # the rundown as blocks over the lens (or the lens, with none)
        self._set_briefing_speech("")
        self._update_read_everything()
        self._update_reading_controls()

    def _start_playback(self, queue_: list[int]) -> None:
        for index, audio in self._audio.items():
            self.player.set_audio(index, audio)
        for index in self._failed:
            self.player.mark_failed(index)
        self._has_played = False
        key = self._shown_key()
        if key is not None:
            self._mark_viewed(key)   # playing it is viewing it
        self.player.start(queue_)
        # Sections whose audio already failed while the prompt showed are skipped
        # at once; say so instead of silently jumping ahead (or straight to "Finished").
        failed = [index for index in queue_ if index in self._failed]
        if len(failed) == len(queue_) and failed:
            self._flash_note("Couldn't generate the audio", sticky=True)
        elif failed:
            self._flash_note("Couldn't generate audio for one section" if len(failed) == 1
                             else f"Couldn't generate audio for {len(failed)} sections")

    def _update_read_everything(self) -> None:
        script = self._script
        if script is None:
            enabled, tip = False, "Available once the briefing has loaded"
        elif script.rundown:
            enabled, tip = ((False, "The whole page is being read") if self._include_ignored else
                            (True, "Read the whole page, the sections that are normally skipped too"))
        elif not script.has_ignored:
            enabled, tip = False, "Nothing was skipped in this briefing"
        elif self._include_ignored:
            enabled, tip = False, "The skipped sections are already included"
        else:
            names = ", ".join(section.title for section in script.sections if section.ignored)
            enabled, tip = True, f"Also read the sections that are normally skipped: {names}"
        self.window.reading.set_read_everything(enabled, tip)

    def _update_reading_controls(self) -> None:
        if self.state != STATE_READING:
            return
        reading = self.window.reading
        reading.set_waiting(*self._waiting_view())
        reading.set_briefing_paused(self._script is not None and self.player.state == PAUSED)
        if self._script is None:
            if self._utterance:   # Jarvis is saying something himself
                reading.set_activity_state(hud.ORB_SPEAKING, False)
            elif self._ask_busy:
                reading.set_activity_state(hud.ORB_WORKING, False, ASK_PLANNING_LABEL)
            else:
                reading.set_activity_state(hud.ORB_STANDBY if self._reading_error else hud.ORB_WORKING, False)
            self._apply_talk_look(reading)
            self._update_sections()
            self._update_telemetry()
            return
        state = self.player.state
        reading.set_controls(_PRIMARY_LABELS.get(state, "Play"), True, state in (PLAYING, PAUSED, WAITING))
        reading.set_status(self._reading_status(state), is_error=bool(self._note))
        if self._utterance:   # Jarvis is saying something himself (LIVE stays the briefing's)
            reading.set_activity_state(hud.ORB_SPEAKING, state == PLAYING)
        elif self._ask_busy and state != PLAYING:   # Ask is planning (Play during it speaks again)
            reading.set_activity_state(hud.ORB_WORKING, False, ASK_PLANNING_LABEL)
        else:
            reading.set_activity_state(_ORB_FOR_PLAYER.get(state, hud.ORB_STANDBY), state == PLAYING)
        self._apply_talk_look(reading)
        self._update_sections()
        self._update_telemetry()

    def _apply_talk_look(self, reading: Any) -> None:
        """A talk's orb wins over the others while it lasts (talk_ui: listening, understanding)."""
        look = getattr(self, "_talk_orb", None)
        if look is not None:
            reading.set_activity_state(look[0], False, look[1])

    def _reading_status(self, state: str) -> str:
        if state == WAITING:
            text = "Waiting for audio..." if self._has_played else "Preparing audio..."
        else:
            text = _STATUS_LABELS.get(state, "")
        if text and state in (PLAYING, PAUSED) and self._uses_offline_voice():
            text += " (offline voice)"
        if self._note:
            text = f"{text} - {self._note}" if text else self._note
        return text

    def _flash_note(self, note: str, *, sticky: bool = False) -> None:
        """Show ``note`` after the reading status (for a few seconds unless ``sticky``)."""
        self._note = note
        if sticky:
            self._note_timer.stop()
        else:
            self._note_timer.start(_NOTE_DURATION_MS)
        self._update_reading_controls()

    def _clear_note(self) -> None:
        self._note = self._pending_note()
        self._update_reading_controls()

    def _pending_note(self) -> str:
        if not self._pending_run:
            return ""
        if self._pending_briefing is not None:
            return f"Your {self._pending_run} briefing is ready - it shows when this reading ends"
        return f"Your {self._pending_run} briefing is due"

    # ---- sections, steps and telemetry ---------------------------------------------------

    def _current_section(self) -> int | None:
        """The section being read (also while paused or waiting for its audio)."""
        if self.player.state in (PLAYING, PAUSED, WAITING):
            return self.player.current_section
        return None

    def _update_sections(self) -> None:
        """Section rows on the left and the step chips above the transcript."""
        script, reading = self._script, self.window.reading
        if script is None:
            reading.set_sections([], "")
            reading.set_steps([])
            return
        current = self._current_section()
        order = script.section_indices(self._include_ignored)
        rows = [self._section_row(index, section, current, index in order or script.rundown)
                for index, section in enumerate(script.sections)]
        reading.set_sections(rows, _plural(len(script.sections), "section"), current)
        reading.set_steps(self._steps(script, order, current))

    def _section_row(self, index: int, section: Section, current: int | None,
                     included: bool) -> hud.SectionRowInfo:
        title = _section_title(section)
        if not included:
            return hud.SectionRowInfo(title, "not read", hud.ROW_IGNORED, clickable=False)
        meta = "no audio" if index in self._failed else self._section_meta(section)
        if index == current:
            return hud.SectionRowInfo(title, meta, hud.ROW_CURRENT, flag="now")
        state = hud.ROW_PLAYED if index in self._sections_started else hud.ROW_UPCOMING
        return hud.SectionRowInfo(title, meta, state)

    def _section_meta(self, section: Section) -> str:
        if section.key == "intro":
            # Short enough for the narrowest section column: "AM run · 10:04 AM" / "updated 10:04 AM".
            run = self._script.run_label if self._script is not None else ""
            updated = self._briefing.header.updated_at if self._briefing is not None else None
            clock = _clock_text(updated, self._now(), self.config.display.hour24) if updated is not None else ""
            if run:
                return f"{run} run {DOT} {clock}" if clock else f"{run} run"
            return f"updated {clock}" if clock else ""
        entries = sum(1 for item in section.items if item.kind == ITEM_ENTRY)
        if section.key == ACTIONS_KEY:
            return _plural(entries, "invite")
        return _plural(entries, "item") if entries else ""

    def _steps(self, script: Script, order: list[int], current: int | None) -> list[tuple[str, str]]:
        """The current section and its neighbours as step chips."""
        if not order:
            return []
        if current in order:
            position = order.index(current)
        elif self.player.state == FINISHED:
            position = len(order) - 1
        else:
            position = 0
        start = max(0, min(position - 2, len(order) - _STEP_WINDOW))
        steps = []
        for index in order[start:start + _STEP_WINDOW]:
            if index == current:
                state = hud.STEP_ACTIVE
            elif index in self._sections_started:
                state = hud.STEP_DONE
            else:
                state = hud.STEP_TODO
            steps.append((_section_title(script.sections[index]), state))
        return steps

    def _update_telemetry(self) -> None:
        reading, script = self.window.reading, self._script
        order = script.section_indices(self._include_ignored) if script is not None else []
        current = self._current_section()
        if current in order:
            position = order.index(current) + 1
        elif script is not None and self.player.state == FINISHED:
            position = len(order)
        else:
            position = 0
        reading.progress_bar.set_value(f"{position} / {len(order)}",
                                       position / len(order) if order else 0.0)
        reading.set_offline_voice(self._uses_offline_voice())
        if self._uses_offline_voice():
            reading.voice_bar.set_value("offline", 1.0, hud.AMBER)
        elif self._engine is not None:
            reading.voice_bar.set_value("local" if self._engine == LOCAL else "online", 1.0, hud.GREEN)
        else:
            reading.voice_bar.set_value("--", 0.0, hud.TEXT_DIM)
        briefing = self._briefing
        if briefing is None:
            reading.updated_bar.set_value("--", 0.0, hud.TEXT_DIM)
        else:
            stale = script.stale if script is not None else not self._cached_is_fresh()
            now, hour24 = self._now(), self.config.display.hour24
            # In a narrow column the longer 12-hour values give way to "Mon 11:31 PM" / "Oct 2" (24-hour ones fit).
            short = "" if hour24 else _short_updated(briefing.header, now, compact=True)
            value = _short_updated(briefing.header, now, hour24)
            if self._new_key() is not None:
                # NEW: "new . today 10:04 AM" in amber ("new . 10:04 AM" when that does not fit).
                updated = briefing.header.updated_at
                clock = _clock_text(updated, now, hour24) if updated is not None else ""
                reading.updated_bar.set_value(f"new {DOT} {value}", 1.0, hud.AMBER,
                                              short=f"new {DOT} {clock}" if clock else "", value_color=hud.AMBER)
            else:
                reading.updated_bar.set_value(value, 1.0, hud.AMBER if stale else hud.TEXT_DIM, short=short)

    # ---- player signals --------------------------------------------------------------------

    def _on_item_changed(self, section_index: int, item_index: int) -> None:
        if self.state != STATE_READING:
            return
        reading = self.window.reading
        reading.highlight(section_index, item_index)
        self._briefing_caption = self._item_spoken(section_index, item_index)
        try:
            self._briefing_caption_ms = max(0, int(self.player.current_item_ms()))   # 0: unknown
        except Exception:  # noqa: BLE001 - no timing: the estimated pace
            self._briefing_caption_ms = 0
        self._set_briefing_speech(self._item_text(section_index, item_index))
        self.blocks.on_item(section_index, item_index)

    def _item_spoken(self, section_index: int, item_index: int) -> str:
        """What the voice says for that item (Home's caption shows what is spoken)."""
        script = self._script
        if script is None or not 0 <= section_index < len(script.sections):
            return ""
        items = script.sections[section_index].items
        return items[item_index].spoken if 0 <= item_index < len(items) else ""

    def _item_text(self, section_index: int, item_index: int) -> str:
        script = self._script
        if script is None or not 0 <= section_index < len(script.sections):
            return ""
        items = script.sections[section_index].items
        if not 0 <= item_index < len(items):
            return ""
        return items[item_index].display or items[item_index].spoken

    def _on_section_started(self, section_index: int) -> None:
        self._has_played = True
        logger.debug("Section %d started", section_index)
        script = self._script
        if script is None or self.state != STATE_READING or not 0 <= section_index < len(script.sections):
            return
        previous = self._last_section
        if (previous is not None and previous != section_index and not self._skip_pending
                and 0 <= previous < len(script.sections)):
            self._activity(hud.TAG_DONE, f"Read {_section_title(script.sections[previous])}")
        self._skip_pending = False
        self._last_section = section_index
        self._sections_started.add(section_index)
        self.blocks.on_section_started(section_index)
        order = script.section_indices(self._include_ignored)
        position = order.index(section_index) + 1 if section_index in order else len(order)
        self._activity(hud.TAG_RUN, f"Reading {_section_title(script.sections[section_index])}",
                       f"section {position} of {len(order)}")
        self._update_reading_controls()

    def _on_player_state(self, state: str) -> None:
        self.blocks.on_state(state)
        self._look_call("on_speaking")           # the soft sounds never play over a briefing
        self._pump_voice()
        self._wake_call("refresh_holds")         # "Hey Jarvis" pauses while the briefing plays (any player, as it is
                                                 # replaced for each new briefing)
        if state != PLAYING and self.state == STATE_READING and not self._utterance:
            self.window.reading.end_caption()      # paused or finished: the last line holds, then rests
        if state == PLAYING and self.state == STATE_READING:
            self._prod_call("on_playback_started", self._shown_key() or "")
        elif state == FINISHED and self.state == STATE_READING:
            self._prod_call("on_playback_finished", self._shown_key() or "")
        if state == FINISHED and self.state == STATE_READING and self._last_section is not None:
            self._last_section = None
            self._activity(hud.TAG_DONE, "Finished the briefing",
                           _plural(len(self._sections_started), "section") + " read")
        self._update_reading_controls()
        if state == FINISHED and getattr(self, "_rundown_rescript_due", False) and self.state == STATE_READING:
            QTimer.singleShot(0, self._rescript_rundown)   # outside the player's signal
        if state == FINISHED and self._pending_run and self.state == STATE_READING:
            QTimer.singleShot(0, self._offer_pending_run)   # outside the player's signal

    def _offer_pending_run(self) -> None:
        """The reading ended (or a Send's / Cancel's hold is over) while a newer run was due: show that
        briefing now (or, in the classic mode, ask about it). Never during a hold: its Undo stays. On
        the desktop HUD the classic prompt waits until the window is back (it never shows over the HUD)."""
        if (self.state == STATE_READING and self._pending_run and self._send_hold is None
                and self.player.state in (IDLE, FINISHED)):
            if self._pending_briefing is not None:
                self._replace_briefing(self._pending_briefing)
            elif not self._hud_active():
                self._back_to_prompt(self._pending_run, take_focus=False)

    def _after_send_hold(self) -> None:
        """A hold is over (sent or undone): what waited for it shows now, outside the click or the tick."""
        if self._pending_run and self.state == STATE_READING:
            QTimer.singleShot(0, self._offer_pending_run)

    def _on_player_error(self, message: str) -> None:
        logger.warning("Playback problem: %s", message)
        self._flash_note("Could not play part of the audio")

    # ---- reading controls --------------------------------------------------------------------

    def toggle_play(self) -> None:
        """Play/Pause; Replay when finished; Retry when loading failed."""
        if self.state != STATE_READING:
            return
        if self._script is None:
            if self.rundown.pending(self._briefing):
                # "Putting your briefing together...": Play comes with it; past the grace (the rundown waits behind a
                # long Ask) Jarvis's own ranking plays at once and Claude's lands for the next Play.
                if self.rundown.waited_s(self._briefing) >= rundown_ui.WAIT_GRACE_S:
                    self._autoplay = True
                    self._rundown_fallback_now()
                return
            # Retry is offered while an error is shown, also between polling attempts.
            if self._fetch_error is not None or not self.fetching:
                self.retry()
            return
        self._owner_playback()   # the owner's Play / Pause wins over anything Jarvis is saying
        if self.player.state in (FINISHED, IDLE) and self._rundown_rescript_due:
            self._rescript_rundown()   # an answer changed the rundown while it played: the new words now
        if self.player.state in (FINISHED, IDLE):
            logger.info("Replay" if self._has_played or self.player.state == FINISHED else "Play")
            self._autoplay = True
            self._show_briefing_tab()
            self._settle_reading()   # a reading screen opened for Ask: the briefing is heard now
            self._start_playback(self._script.section_indices(self._include_ignored))
        else:
            if self.player.state == PAUSED:
                self._show_briefing_tab()   # Play again from the JARVIS tab shows the transcript
            self.player.toggle()

    def skip_section(self) -> None:
        if self.state == STATE_READING and self._script is not None:
            logger.info("Skip section")
            self._owner_playback()
            self._skip_pending = self.player.state in (PLAYING, PAUSED, WAITING)
            self.player.skip_section()

    def jump_to_section(self, index: int) -> None:
        """Play from section ``index`` (a click on the section list)."""
        script = self._script
        if self.state != STATE_READING or script is None:
            return
        if script.rundown and (index != 0) != self._include_ignored:
            self._include_ignored = index != 0      # a page section: the whole page; the rundown: the rundown
            self.window.reading.set_script(script, include_ignored=self._include_ignored)
            self._update_read_everything()
        order = script.section_indices(self._include_ignored)
        if index not in order:
            return
        logger.info("Jump to section %d", index)
        self._owner_playback()
        self._skip_pending = self._current_section() is not None
        self._show_briefing_tab()
        key = self._shown_key()
        if key is not None:
            self._mark_viewed(key)
        self.player.start([i for i in order if i >= index])

    def read_everything(self) -> None:
        """Also read the ignored sections, in document order from where playback is."""
        script = self._script
        if (self.state != STATE_READING or script is None or not script.has_ignored
                or self._include_ignored):
            return
        logger.info("Read everything")
        self._owner_playback()
        self._include_ignored = True
        self._show_briefing_tab()
        key = self._shown_key()
        if key is not None:
            self._mark_viewed(key)
        self.window.reading.set_script(script, include_ignored=True)
        self._update_read_everything()
        if script.rundown:
            self._activity(hud.TAG_RUN, "Reading everything", "the whole page")
            self.player.start(script.section_indices(True))
            self._update_reading_controls()
            return
        self._activity(hud.TAG_RUN, "Reading everything", "skipped sections included")
        ignored = [index for index, section in enumerate(script.sections) if section.ignored]
        current = self.player.current_section
        if self.player.state in (FINISHED, IDLE) or current is None:
            self.player.start(ignored)
        else:
            upcoming = [index for index in ignored if index < current]
            upcoming += list(range(current + 1, len(script.sections)))
            self.player.replace_upcoming(upcoming)
        self._update_reading_controls()

    def open_in_notion(self) -> None:
        logger.info("Open in Notion")
        QDesktopServices.openUrl(QUrl(self.config.notion_url))

    def done(self) -> None:
        logger.info("Done")
        if self.state == STATE_READING and self._pending_run and self._pending_briefing is None:
            self._back_to_prompt(self._pending_run, take_focus=True)   # it said "briefing is due"
            return
        self._record_done()   # a newer briefing waiting to be shown is NEW at the next open
        self.quit()

    # ---- run state (catch-up) -------------------------------------------------------------------

    def record_shown(self) -> str | None:
        """The prompt was shown: remember it for the current slot. The slot key, or None."""
        if self.run_state is None:
            return None
        return self.run_state.record_shown(self._now(), self.slots)

    def record_answer(self, how: str) -> str | None:
        """Read now / Dismiss / Done ("read", "dismissed", "done") settles the current slot."""
        if self.run_state is None:
            return None
        return self.run_state.record_answer(self._now(), self.slots, how)

    def _record_done(self) -> str | None:
        """Done on the reading screen settles the slot it read; a newer slot that came up
        meanwhile (its prompt was never shown here) stays open for the catch-up."""
        if self.run_state is None:
            return None
        if self.state == STATE_READING and not self._reading_settled:
            logger.info("Done: the briefing was not played on this reading screen (opened for Ask); "
                        "its slot stays open")
            return None
        if self.state == STATE_READING and self._read_slot is not None:
            key = handled_slot_key(self._now(), self.slots)
            if key is not None and key != self._read_slot:
                logger.info("Done: the %s slot was not read here; leaving it open", key)
                return None
        return self.record_answer("done")

    # ---- activation and shutdown ----------------------------------------------------------------

    def handle_activation(self, message: dict) -> None:
        """A second launch asked this instance to come forward.

        ``read`` -> READ; ``open`` or ``ask`` -> OPEN; an older launcher's ``now`` alone -> READ
        (its old meaning); a ``run`` alone -> SCHEDULED; nothing -> OPEN, or in the classic mode
        while the prompt is up or snoozed the prompt comes forward as before. ``desktop`` (the HUD
        key, or --hud) -> SPEC 9's HUD-key table (``_desktop_activation``). While Jarvis is in
        control on the desktop (Phase 3) the window key - OPEN or READ - is ignored: Esc or Stop
        first."""
        message = message if isinstance(message, dict) else {}
        if message.get("cmd") == "standing":
            # A background standing check has news: read the run files again and tell it; nothing comes forward.
            if getattr(self, "standing", None) is not None and self.state != STATE_QUITTING:
                self.standing.on_activation(message)
            return
        run = _normalize_run(message.get("run"))
        now = message.get("now") is True
        ask = message.get("ask") is True
        desktop_key = message.get("desktop") is True
        talk_key = message.get("talk") is True
        if message.get("read") is True:
            kind: str | None = LAUNCH_READ
        elif message.get("open") is True or ask:
            kind = LAUNCH_OPEN
        elif now:
            kind = LAUNCH_READ
        elif run:
            kind = LAUNCH_SCHEDULED
        else:
            kind = None
        logger.info("Another launch asked this instance to come forward (run=%s, now=%s, ask=%s, desktop=%s, "
                    "talk=%s, launch=%s, state=%s)", run or "-", now, ask, desktop_key, talk_key, kind or "-",
                    self.state)
        if self.state in (STATE_QUITTING, STATE_IDLE):
            return
        if talk_key:
            self._talk_activation()
            return
        if desktop_key:
            self._desktop_activation()
            return
        if self.state in (STATE_PROMPT, STATE_SNOOZED) and kind != LAUNCH_OPEN:
            # The classic prompt answers as it always did; READ (--read, or an older now:true) reads.
            self._legacy_activation(run, kind == LAUNCH_READ)
            return
        if kind is None:
            kind = LAUNCH_OPEN
        if kind in (LAUNCH_OPEN, LAUNCH_READ) and self._hud_active() and self.desktop.in_control():
            logger.info("The window key while Jarvis is in control: ignored (Esc or Stop first)")
            return
        if self.state == STATE_WAITING:
            self._activation_while_waiting(kind, run)
        elif kind == LAUNCH_SCHEDULED:
            self._scheduled_activation(run)
        elif kind == LAUNCH_READ:
            self._read_activation()
        else:
            self._open_activation(ask=ask)

    def _talk_activation(self) -> None:
        """The talk key ([talk] key: the hotkey agent's "talk" message): start listening, or end the talk under way
        (TalkController.toggle, which brings Jarvis forward in the mode he is in). While Jarvis is in control on the
        desktop it is ignored, like the window key (Esc or Stop first). With talking not set up here (no
        controller) it opens Jarvis as the window key does."""
        if self._hud_active() and self.desktop.in_control():
            logger.info("The talk key while Jarvis is in control: ignored (Esc or Stop first)")
            return
        talk = getattr(self, "talk", None)
        if talk is not None:
            talk.toggle()
            return
        if self.state == STATE_WAITING:
            self._activation_while_waiting(LAUNCH_OPEN, None)
        else:
            self._open_activation(ask=False)

    # ---- capture (build plan item 3) ----------------------------------------------------------------------

    def _create_capture(self) -> Any:
        """capture_ui.CaptureController: drops on the window, the ask line's capture paste and "capture:", the tray,
        the CAPTURE cards (kept in captures.json, loaded now) and the Source viewer. A picture, PDF or text needs Ask;
        a calendar file or link never goes to Claude. None when it can't start (logged by the error's type)."""
        try:
            from . import capture_ui
            from .capture_store import CaptureStore

            controller = capture_ui.CaptureController(
                self.window.reading.command_bar, self.window, store=CaptureStore(self.config.data_dir),
                data_dir=self.config.data_dir, submit_mode=self.ask.submit_mode if self.ask is not None else None,
                ask_enabled=lambda: self.ask is not None and bool(self.config.ask.enabled),
                decided=self._store.is_decided, decided_at=self._capture_decided_at,
                take_cards=self._take_capture_cards, show_frame=self._show_capture_frame,
                events=self._capture_events, zone=local_timezone, now=self._now, status=self._capture_status,
                parent=self)
            if self.ask is not None:
                self.ask.captureRequested.connect(controller.typed)
            controller.load()
            return controller
        except Exception as exc:  # noqa: BLE001 - Jarvis runs on without capture
            logger.warning("Capture: not started (%s)", type(exc).__name__)
            return None

    def _capture_decided_at(self, card_id: str) -> Any:
        entry = self._store.get(card_id) or {}
        if entry.get("status") not in DECIDED_STATUSES:
            return None
        try:
            moment = datetime.fromisoformat(str(entry.get("at", "")))
        except ValueError:
            return None
        return moment if moment.tzinfo is not None else moment.astimezone()

    def _capture_events(self, start: datetime, end: datetime) -> Any:
        """One read of the personal calendar for a capture's duplicate check (never a sign-in: list_events raises
        first); None when it can't be read (the cards are still made)."""
        calendar = self._calendars.get(DEFAULT_ACCOUNT)
        if calendar is None:
            return None
        start, end = (moment if moment.tzinfo is not None else moment.astimezone() for moment in (start, end))
        try:
            checked = getattr(calendar, "list_events_checked", None)
            if checked is None:
                return calendar.list_events(start, end)
            events, complete = checked(start, end, max_pages=CAPTURE_LIST_PAGES)
        except CalendarError as exc:
            logger.info("Capture: the calendar was not read (%s)", type(exc).__name__)
            return None
        if not complete:
            # More events than one read takes: some could be missed, so the check says it did not check.
            logger.info("Capture: the calendar has more events than one read takes; not checked")
            return None
        return events

    def _show_capture_frame(self, summary: Any, approvals: str, words: str) -> None:
        desk = getattr(getattr(self, "look", None), "desk", None)
        if desk is not None:
            desk.on_capture(summary, approvals=approvals, words=words)

    def _capture_status(self, text: str, tone: str) -> None:
        if self.ask is not None:
            self.ask.show_note(text, tone)
        else:
            self.window.reading.command_bar.set_status(text, tone)

    # ---- documents and datasheets ([docs]; build plan item 5) ----------------------------------------------------

    def _create_docs(self) -> Any:
        """[docs] on (the default): docs_ui.DocsController - the Dock's Documents (Ctrl+0) and its screen, kept in the
        docs folder of the data folder. Off: None, and nothing of it shows. None also when it can't start (logged by
        the error's type)."""
        settings = getattr(self.config, "docs", None)
        if not getattr(settings, "enabled", True):
            return None
        try:
            from . import docs_ui
            from .docs.store import DocsStore

            self._doc_tables_seen: list[tuple[str, tuple[str, ...], tuple[tuple[str, ...], ...]]] = []
            ask = self.ask
            controller = docs_ui.DocsController(
                self.window.reading, DocsStore(self.config.data_dir, clock=self._now),
                export_folder=getattr(settings, "export_folder", ""),
                submit_mode=ask.submit_mode if ask is not None else None,
                ask_on=lambda: self.ask is not None and bool(self.config.ask.enabled),
                conversation=self._conversation_turns, tables=lambda: tuple(self._doc_tables_seen),
                status=self._docs_status, board=self._docs_frame, parent=self)
            planner = getattr(ask, "planner", None) if ask is not None else None
            if planner is not None:   # an Ask's first run may hand a request to a document or a sheet
                planner.docs_allowed = lambda: not controller.store.read_only
            return controller
        except Exception as exc:  # noqa: BLE001 - Jarvis runs on without documents
            logger.warning("Docs: not started (%s)", type(exc).__name__)
            return None

    def _docs_frame(self, key: str, build: Any, refresh: bool) -> None:
        """A document's or sheet's frame on the board (desk_ui.on_doc), while the new look's board is there."""
        desk = getattr(getattr(self, "look", None), "desk", None)
        if desk is not None:
            desk.on_doc(key, build, refresh)

    def _docs_status(self, text: str) -> None:
        """Jarvis's own words about a document request (a question back: which one?) on the ask line."""
        if self.ask is not None:
            self.ask.show_note(text, hud.TONE_WARN)
        else:
            self.window.reading.command_bar.set_status(text, hud.TONE_WARN)

    def _note_doc_tables(self, outcome: Any) -> None:
        """The tables an Ask answer put on the board (at most the last 3): what a document run may be given as
        <tables> (titles, column words and cells only)."""
        if getattr(self, "docs", None) is None:
            return
        from .board import ask_frames

        found = []
        for frame in getattr(outcome, "frames", ()) or ():
            if isinstance(frame, ask_frames.AskFrame) and frame.kind == "table":
                body = frame.body or {}
                found.append((frame.title, tuple(str(c) for c in body.get("columns", ())),
                              tuple(tuple(str(cell) for cell in row) for row in body.get("rows", ()))))
        if found:
            self._doc_tables_seen = (self._doc_tables_seen + found)[-3:]

    def _on_doc_outcome(self, outcome: Any) -> None:
        """A document run's outcome: its changes wait in the item (docs_ui); the conversation gets Jarvis's words
        (his say and where the changes are, or why he held them back), never the changes themselves."""
        from .ask_ui import AskController

        if getattr(self, "docs", None) is not None:
            self.docs.on_outcome(outcome)
        if not outcome.ok:
            return
        count = len(getattr(getattr(outcome, "doc_proposal", None), "items", ()) or ())
        if count:
            sub = "1 change waits in Documents" if count == 1 else f"{count} changes wait in Documents"
        else:
            sub = "nothing waits"
        self._jarvis(AskController._answer(outcome), tone=hud.TONE_DONE if count else hud.TONE_WARN, sub=sub)
        self._activity(hud.TAG_ASK, "Document changes" if count else "No document changes",
                       f"{outcome.duration_ms / 1000:.1f} s")

    # ---- standing agents and rules ([standing]) ------------------------------------------------------------

    def _create_standing(self) -> Any:
        """[standing] on, with Ask Jarvis: standing_ui.StandingController - the Agents screen (Ctrl+9), the standing
        cards from the run files, the one spoken line and a standing Reply's check at click time. Off: None, and no
        Agents surface shows (the run files on this PC go when the background check prunes them)."""
        if not getattr(getattr(self.config, "standing", None), "enabled", False):
            return None
        if self.ask is None:
            logger.info("Standing: [standing] is on but Ask Jarvis is off; the Agents screen stays hidden")
            return None
        from . import standing_ui

        controller = standing_ui.StandingController(self, parent=self)
        self.window.reading.tabChanged.connect(self._on_tab_for_standing)
        # Setup from the chat: "agent:" / "rule:" and "run <name>" (ask.routes), and an Ask's first run may hand a
        # standing job's request to the setup (the owner's own words go, never the planner's).
        self.ask.standingRequested.connect(controller.on_route)
        planner = getattr(self.ask, "planner", None)
        if planner is not None:
            planner.standing_allowed = controller.handoff_allowed
        return controller

    def _on_tab_for_standing(self, index: int) -> None:
        if index == SCREEN_AGENTS and self.standing is not None and self._window_active():
            self.standing.on_screen_shown()

    def _standing_soon(self) -> None:
        """Reading began (an open, a scheduled arrival): the standing news is told a moment later, after the
        greeting or the announcement."""
        if getattr(self, "standing", None) is not None:
            QTimer.singleShot(STANDING_TELL_DELAY_MS, self, self._standing_tell)

    def _standing_tell(self) -> None:
        if getattr(self, "standing", None) is not None and self.state == STATE_READING and not self._shut_down:
            self.standing.announce()

    def _standing_show(self) -> None:
        """--standing-show: a background check found something that needs the owner while Jarvis was closed: shown
        without the focus (as a scheduled briefing arrives) and told once. Nothing left to tell (told meanwhile, or
        [standing] is off here) ends this start at once."""
        standing = getattr(self, "standing", None)
        if standing is None or not standing.has_news():
            logger.info("Standing: nothing to tell; not showing")
            self.quit()
            return
        logger.info("Standing: news from a background check; showing without the focus")
        self._arriving = True
        try:
            self._show_assistant(take_focus=False)
        finally:
            self._arriving = False
        standing.announce()

    # ---- talking to Jarvis ([talk]) -------------------------------------------------------------------------

    def _create_talk(self) -> Any:
        """[talk] on, with Ask Jarvis (which takes what was heard): talk_ui.TalkController - the talk key's
        listening - and Settings > Talk (the model's Download, the add-ons). Off: None, and the talk key opens Jarvis
        as the window key does."""
        self._talk_orb: tuple[str, str] | None = None
        if not getattr(getattr(self.config, "talk", None), "enabled", False):
            return None
        if self.ask is None:
            logger.info("Talk: [talk] is on but Ask Jarvis is off; the talk key opens Jarvis")
            return None
        from . import talk_ui

        reading = self.window.reading
        controller = talk_ui.TalkController(self.config, bring_forward=self._talk_bring_forward,
                                            before_talk=self._talk_before, show_status=self.ask.talk_status,
                                            submit=self.ask.submit_spoken, set_look=self._talk_look,
                                            set_level=self._talk_level, parent=self,
                                            chime=getattr(self, "_wake_chime", None))
        panel = talk_ui.TalkSettingsPanel(talk_ui.pip_command())
        controller.attach_panel(panel, refresh=reading.settings_page.refresh)
        self._talk_panel = panel                        # "Hey Jarvis" adds its part (_create_wake)
        visibility = getattr(self.window, "visibilityChanged", None)
        if visibility is not None:
            visibility.connect(self._talk_visibility)
        reading.settings_page.add_group(talk_ui.SETTINGS_KEY, talk_ui.SETTINGS_TITLE, note=talk_ui.SETTINGS_NOTE,
                                        how=talk_ui.SETTINGS_HOW, rows=controller.settings_rows, extra=panel,
                                        edits=settings_view.TALK_EDITS)
        # Canvas part 5B: Settings > Talk's Microphone row - the same saved pick as Settings > Meetings' (one setting:
        # either row changes it, both show it), listed whenever Settings > Talk opens
        controller.mic_picker = getattr(self, "_pick_microphone", None)
        group_changed = getattr(reading.settings_page, "groupChanged", None)
        if group_changed is not None:
            group_changed.connect(lambda key: controller.refresh_mic_row() if key == talk_ui.SETTINGS_KEY else None)
        meetings = getattr(self, "meetings", None)
        if meetings is not None:
            meetings.devicesPicked.connect(controller.refresh_mic_row)
            meetings.silent_mics = controller.silent_names
        return controller

    def _pick_microphone(self, name: str) -> None:
        """Canvas part 5B: a microphone picked in Settings > Talk ("" follows the Windows default). Saved where Settings >
        Meetings keeps it (one setting): through the meetings controller when [meetings] is on (it saves, shows it and
        tells "Hey Jarvis"), else straight into the same file and "Hey Jarvis"'s listener moves to it. Nothing else."""
        meetings = getattr(self, "meetings", None)
        if meetings is not None:
            meetings.pick_devices(microphone=name)
            return
        from . import meetings as meetings_mod

        meetings_mod.DevicePrefs(meetings_mod.meetings_root(self.config)).set(microphone=name)
        wake = getattr(self, "wake", None)
        if wake is not None:
            wake.mic_picked()

    # ---- "Hey Jarvis" (wake_ui) -----------------------------------------------------------------------------------

    def _create_wake(self) -> Any:
        """"Hey Jarvis" beside the talk (wake_ui.WakeController): its part of Settings > Talk, its marks (the header's,
        the frame header's and the HUD's HEY JARVIS; the tray's) and what pauses it. None without the talk. Nothing
        listens before start(), and only while the owner turned it on."""
        talk = getattr(self, "talk", None)
        if talk is None:
            return None
        from . import wake_ui

        voiceprint = self._create_voiceprint(talk)
        controller = wake_ui.WakeController(self.config, talk, holds=self._wake_holds,
                                            in_control=self._wake_in_control, voiceprint=voiceprint, parent=self)
        panel = wake_ui.WakePanel()
        self._talk_panel.add_part(panel)
        settings = self.window.reading.settings_page
        controller.attach_panel(panel, refresh=settings.refresh)
        if voiceprint is not None:
            from . import voiceprint_ui

            voice_panel = voiceprint_ui.VoicePanel()
            self._talk_panel.add_part(voice_panel)          # "Recognise my voice", under the "Hey Jarvis" part
            voiceprint.attach_panel(voice_panel, refresh=settings.refresh)
            voiceprint.recordingChanged.connect(lambda _on: controller.refresh_holds())
            voiceprint.warm()
        talk.extra_rows = controller.settings_rows
        talk.silent_mics = controller.silent_mics       # part 5B: "(silent)" in the microphone lists
        controller.changed.connect(self._on_wake_changed)
        recording = getattr(getattr(self, "meetings", None), "recordingChanged", None)
        if recording is not None:
            recording.connect(lambda _on: controller.refresh_holds())
        picked = getattr(getattr(self, "meetings", None), "devicesPicked", None)
        if picked is not None:
            picked.connect(controller.mic_picked)       # Settings > Meetings > Microphone: the listener moves to it
        self._on_wake_changed()
        return controller

    def _create_voiceprint(self, talk: Any) -> Any:
        """The voiceprint beside "Hey Jarvis" (voiceprint_ui.VoiceprintController): Settings > Talk's "Recognise my
        voice" and the check of each wake. None if it could not start (every wake then goes through, as before)."""
        self.voiceprint = None
        try:
            from . import voiceprint_ui

            self.voiceprint = voiceprint_ui.VoiceprintController(
                self.config, busy=self._voiceprint_busy, parent=self)
        except Exception as exc:  # noqa: BLE001 - the voiceprint never stops the app
            logger.warning("Voiceprint: not started (%s)", type(exc).__name__)
        return self.voiceprint

    def _voiceprint_busy(self) -> str:
        """What stops a recording of the owner's voice now (voiceprint_ui.BUSY_*; "" nothing): a talk under way, or
        Jarvis speaking or reading the briefing - the same as those holds of "Hey Jarvis"."""
        from . import voiceprint_ui, wake_ui

        holds = self._wake_holds()
        if wake_ui.HOLD_TALK in holds:
            return voiceprint_ui.BUSY_TALK
        if wake_ui.HOLD_SPEAKING in holds:
            return voiceprint_ui.BUSY_SPEAKING
        return ""

    def _say_network_use(self) -> None:
        """Tell the web engine whether a page picture ([live] page pictures) or an agent page ([agent]) can be asked
        for in this run: with neither, the board's engine starts with the dead proxy and Jarvis's network gate is
        never made (snapshot_engine.set_network_use; the final review's ship-gate finding)."""
        try:
            from . import snapshot_engine

            snapshot_engine.set_network_use(
                lambda: getattr(self, "_snapshots", None) is not None or getattr(self, "agent", None) is not None)
        except Exception as exc:  # noqa: BLE001 - unsaid: the gate binds sealed
            logger.debug("Web engine: the network use was not said (%s)", type(exc).__name__)

    def _create_look(self) -> Any:
        """The new look's controller (look_ui): the soft sounds and Settings > Look; None if it could not start."""
        try:
            from . import look_ui

            return look_ui.LookController(self)
        except Exception as exc:  # noqa: BLE001 - the new look never stops the app
            logger.warning("Look: not started (%s)", type(exc).__name__)
            return None

    def _look_call(self, name: str, *args: Any) -> Any:
        # Never while the app quits, nor on a controller (or app) whose Qt object is gone: a signal that reaches a
        # hook during the teardown must not touch objects that are being deleted.
        look = getattr(self, "look", None)
        if look is None or self.state == STATE_QUITTING or not shiboken6.isValid(self) \
                or not shiboken6.isValid(look):
            return None
        try:
            return getattr(look, name)(*args)
        except Exception as exc:  # noqa: BLE001 - the new look never stops the app
            logger.warning("Look: %s failed (%s)", name, type(exc).__name__)
            return None

    def _wake_call(self, name: str, *args: Any) -> Any:
        wake = getattr(self, "wake", None)
        if wake is None:
            return None
        try:
            return getattr(wake, name)(*args)
        except Exception as exc:  # noqa: BLE001 - "Hey Jarvis" never stops the app
            logger.warning("Wake: %s failed (%s)", name, type(exc).__name__)
            return None

    def _wake_holds(self) -> list[str]:
        """What pauses "Hey Jarvis" now (wake_ui.HOLD_*): a talk under way, Jarvis speaking or reading the briefing, a
        meeting recording, focus mode, a call (quiet during calls)."""
        from . import talk_ui, wake_ui

        holds: list[str] = []
        talk = getattr(self, "talk", None)
        if talk is not None and talk.state != talk_ui.IDLE:
            holds.append(wake_ui.HOLD_TALK)
        voice = getattr(self, "voice", None)
        # His words start (speakingChanged, _utterance) just before their sound plays (voice.speaking): either counts.
        speaking = bool(getattr(self, "_utterance", "")) or bool(getattr(voice, "speaking", False))
        if speaking or self.player.state in (PLAYING, WAITING):
            holds.append(wake_ui.HOLD_SPEAKING)
        meetings = getattr(self, "meetings", None)
        if meetings is not None and bool(meetings.is_recording()):
            holds.append(wake_ui.HOLD_MEETING)
        if self._focus_quiet():
            holds.append(wake_ui.HOLD_FOCUS)
        if self._call_quiet():
            holds.append(wake_ui.HOLD_CALL)
        voiceprint = getattr(self, "voiceprint", None)
        if voiceprint is not None and bool(voiceprint.recording()):
            holds.append(wake_ui.HOLD_VOICEPRINT)      # Settings > Talk records the owner's "Hey Jarvis"
        return holds

    def _wake_in_control(self) -> bool:
        """Jarvis is in control on the desktop: a wake is ignored, as the talk key is (Esc or Stop first)."""
        return bool(self._hud_active() and self.desktop.in_control())

    def _wake_chime(self) -> None:
        """The soft chime as a talk "Hey Jarvis" started listens (when nothing was said yet: talk_ui)."""
        from .wake_ui import play_chime

        self._look_call("on_wake_chime")          # the new look's "heard you" sound skips this one
        play_chime(self.config.data_dir)

    def _wake_tray_mark(self) -> str:
        """The tray icon's mark: "listening" while "Hey Jarvis" listens, "problem" when it cannot, "" otherwise."""
        wake = getattr(self, "wake", None)
        if wake is None:
            return ""
        from . import wake_ui

        look = wake.look()
        return look if look in (wake_ui.LOOK_LISTENING, wake_ui.LOOK_PROBLEM) else ""

    def _on_wake_changed(self) -> None:
        """What "Hey Jarvis" is doing changed: the HEY JARVIS marks (header, frame header, HUD), the tray's tooltip,
        mark and tick, and Settings > Talk while it is open."""
        wake = getattr(self, "wake", None)
        if wake is None:
            return
        text, look = wake.status()
        self.window.reading.set_wake(text, look, wake.short_status())
        self._update_tray()
        action = self._tray_wake_action
        if action is not None and action.isChecked() != bool(wake.on):
            action.blockSignals(True)
            action.setChecked(bool(wake.on))
            action.blockSignals(False)
        settings = self.window.reading.settings_page
        if settings.current_group() == "talk":
            settings.refresh()

    def _talk_bring_forward(self) -> None:
        """A talk starts: Jarvis comes forward in the mode he is in (on the HUD its bar shows the talk; a hidden or
        minimized window opens as the window key opens it)."""
        if self._hud_active():
            return
        if self.state == STATE_READING and self.window.isVisible() and not self.window.isMinimized():
            force_foreground(self.window)
        elif self.state == STATE_WAITING:
            self._activation_while_waiting(LAUNCH_OPEN, None)
        else:
            self._open_activation(ask=False)

    def _talk_before(self) -> None:
        """The microphone opens: Jarvis stops talking (his queue goes; his voice is held while the talk lasts:
        ``_talk_live``) and the briefing pauses - playing, or waiting between sections to play on - as the owner's
        Play or Pause would: the microphone hears neither, and neither resumes on its own. The calendars the question
        will need are read now, behind the listening (the talk key and "Hey Jarvis" both come here)."""
        ask = getattr(self, "ask", None)
        if ask is not None:
            ask.note_listening()
        self._owner_playback()
        if self._script is not None and self.player.state in (PLAYING, WAITING):
            self.player.pause()
        self._update_reading_controls()

    def _talk_live(self) -> bool:
        """A talk listens or is being understood (Jarvis's voice holds its queue meanwhile: the microphone must not
        hear him)."""
        talk = getattr(self, "talk", None)
        if talk is None:
            return False
        from . import talk_ui

        return talk.state != talk_ui.IDLE

    def _talk_look(self, state: str) -> None:
        """The orb while talking: listening (``ReadingView.set_talking``: Home's, the Dock's and the header's, on
        every screen) with the microphone's level on Home's, then working ("UNDERSTANDING") while the speech model
        reads it; back to the app's own look after, and the held voice may speak again."""
        from . import talk_ui

        self._talk_orb = {talk_ui.LISTENING: (hud.ORB_LISTENING, "LISTENING"),
                          talk_ui.UNDERSTANDING: (hud.ORB_WORKING, "UNDERSTANDING")}.get(state)
        setter = getattr(self.window.reading, "set_talking", None)
        if callable(setter):
            setter(state == talk_ui.LISTENING)
        self._look_call("on_talk_state", state)       # the soft "heard you" as listening opens
        self._update_reading_controls()
        if state == talk_ui.IDLE:
            self._pump_voice()

    def _talk_level(self, level: float | None) -> None:
        """The microphone's level on Home's orb (the one the owner sees: the hero, or the desk's ring)."""
        reading = self.window.reading
        ring_level = getattr(reading, "ring_level", None)
        if callable(ring_level):
            ring_level(level)
            return
        hero = getattr(reading, "hero", None)
        if hero is not None and hasattr(hero, "set_level"):
            hero.set_level(level)

    def _talk_visibility(self) -> None:
        """The window was hidden or minimised while listening (not by going onto the HUD, whose bar shows the
        talk): the talk is cancelled, so the microphone is never open without the owner seeing that it is."""
        talk = getattr(self, "talk", None)
        if talk is None or self._hud_active():
            return
        if not self.window.isVisible() or self.window.isMinimized():
            if talk.cancel():
                logger.info("Talk: the window went out of view while listening; cancelled")

    def _legacy_activation(self, run: str | None, read: bool) -> None:
        """The classic prompt (or its snooze) and a SCHEDULED or READ message: as before (``read``:
        Read now, as the older ``now: true`` always did)."""
        if self.window.isVisible() and self.window.isMinimized():
            self.window.showNormal()   # laid out again as a normal window; brought forward below
        if run and run != self.expected_run:
            self._switch_expected_run(run)
        elif run:
            self._restart_run(poll=not read)
        # show_prompt / enter_reading look at Notion again when the copy we have is stale.
        if read:
            self.enter_reading()
            force_foreground(self.window)
        else:
            self.show_prompt(take_focus=True)

    def _activation_while_waiting(self, kind: str, run: str | None) -> None:
        """WAITING (hidden, polling): OPEN shows the screen with a greeting, READ plays what is
        there now, SCHEDULED for another run waits for that one instead."""
        if kind == LAUNCH_SCHEDULED:
            if run and run != self.expected_run:
                self._switch_expected_run(run)
            else:
                logger.info("Already waiting for the %s briefing", self.expected_run or "next")
            return
        if kind == LAUNCH_READ:
            self._stop_fetch()
            self.enter_reading()
            force_foreground(self.window)
            return
        self._open_from_waiting(greet=True)

    def _open_activation(self, *, ask: bool) -> None:
        """OPEN into a running app: the legacy prompt gives way to the assistant screen; a hidden or
        minimized window is restored with a greeting (unless one was said in the last 2 minutes);
        a visible one just comes forward, its tab unchanged. A NEW briefing is announced once. On the
        desktop HUD (the window key; SPEC 9's window-key table, its HUD row) the window comes back on
        the screen it would have had, else Home - with ``ask`` (--ask) on Home with the command bar
        focused, or the note that Ask is off, as open_assistant does: leaving the HUD is not a
        restore, so there is no greeting."""
        window = self.window
        if self._hud_active():
            if self.desktop.leave_hud(SCREEN_HOME if ask else None) and ask:
                if self.ask is not None:
                    self.window.reading.command_bar.focus_input()   # --ask: Home with the bar focused
                else:
                    from .ask.planner import DISABLED_MESSAGE

                    self._flash_note(DISABLED_MESSAGE)
            self._announce()
            return
        restored = self.state != STATE_READING or not window.isVisible() or window.isMinimized()
        if window.isVisible() and window.isMinimized():
            window.showNormal()   # laid out again as a normal window; brought forward below
        if self.state != STATE_READING:
            self._stop_prompt_timers()
        self.open_assistant(ask_requested=ask)
        if restored and self.state == STATE_READING:
            self.window.reading.set_tab(hud.TAB_JARVIS)
        greet = restored and time.monotonic() - self._last_greeting_at >= _GREETING_REPEAT_S
        if greet:
            self._begin_greeting(wait=False)
        else:
            self._announce()

    def _read_activation(self) -> None:
        """READ into the assistant screen: in front on the BRIEFING tab, playing when it was not. On
        the desktop HUD the window comes back on BRIEFING (never force_foreground there)."""
        if self._hud_active():
            if not self.desktop.leave_hud(SCREEN_BRIEFING):
                return
        else:
            if self.window.isVisible() and self.window.isMinimized():
                self.window.showNormal()
            force_foreground(self.window)
        self._show_briefing_tab()
        if self._script is not None and self.player.state in (IDLE, FINISHED):
            self.toggle_play()

    def _scheduled_activation(self, run: str | None) -> None:
        """SCHEDULED for ``run`` while the assistant screen is open. Classic mode: as before (a
        newer run's prompt). Else nothing comes forward: when the shown briefing is not already that
        run's fresh one, it is waited for in the background and replaces the shown one (5.3)."""
        if self._classic():
            if self.window.isVisible() and self.window.isMinimized():
                self.window.showNormal()
            self._activation_while_reading(run)
            return
        if not run:
            return
        briefing = self._briefing
        if (self._script is not None and briefing is not None
                and check_freshness(briefing.header, run, self._now(), run_started=self._run_start_for(run)).fresh):
            logger.info("The %s briefing is already shown", run)
            return
        if self.startup_error:
            return
        if run != self.expected_run:
            self._switch_expected_run(run)
        else:
            self._run_started = self._run_start_for(run)
            if not self._polling:
                self._start_fetch(run)
        self._background_run = run
        logger.info("Waiting for the %s briefing in the background", run)

    def _switch_expected_run(self, run: str) -> None:
        logger.info("Now waiting for the %s briefing", run)
        self.expected_run = run
        self._run_started = self._scheduled_start(run)
        self._prefetch = None
        if not self.startup_error:
            self._start_fetch(run)
        self._refresh_prefetch()

    def _run_start_for(self, run: str | None) -> datetime:
        """When ``run`` began: a relaunch of the same run within hours keeps the original start,
        so last night's PM briefing is not called stale after midnight; anything else starts at
        its scheduled slot (when that passed within the catch-up window) or now."""
        now = self._now()
        if run == self.expected_run and now - self._run_started < _SAME_RUN_WINDOW:
            return self._run_started
        return self._scheduled_start(run)

    def _scheduled_start(self, run: str | None) -> datetime:
        """The time ``run``'s scheduled slot passed, when that was within the catch-up window
        (3 hours) before now; else now.

        A PM catch-up at 00:30 (or a PM task that started late) then waits for the PM
        briefing of the evening before, as the 23:42 task would have, instead of asking
        for one dated today. Without slots (tests, harnesses) it is always now.
        """
        now = self._now()
        if not run or run not in self.slots:
            return now
        slot = slot_for(now, {run: self.slots[run]})
        return slot.at if slot is not None else now

    def _restart_run(self, *, poll: bool) -> None:
        """The expected run was launched again (next day's task or by hand): wait for it anew."""
        self._run_started = self._run_start_for(self.expected_run)
        if poll and not self.startup_error and not self.fetching and not self._cached_is_fresh():
            logger.info("Waiting for the %s briefing again", self.expected_run)
            self._start_fetch(self.expected_run)

    def _activation_while_reading(self, run: str | None) -> None:
        """A launch while the reading screen is open: a newer run's briefing is offered. On the desktop
        HUD nothing comes forward by itself: the newer run is asked about once the window is back."""
        on_hud = self._hud_active()
        if not run or not self._reading_is_outdated(run):
            if not on_hud:
                force_foreground(self.window)
            return
        if on_hud or self._send_hold is not None or (self._script is not None
                                                     and self.player.state in (PLAYING, WAITING, PAUSED)):
            # Never cut off a listen in progress, nor a Send's / Cancel's hold (its Undo stays the whole
            # hold): ask about the new run when it ends (or on Done).
            logger.info("The %s briefing is due; asking about it after this reading", run)
            self._pending_run = run
            self._flash_note(self._pending_note(), sticky=True)
            if not on_hud:
                force_foreground(self.window)
            return
        self._back_to_prompt(run, take_focus=True)

    def _reading_is_outdated(self, run: str) -> bool:
        """Whether a launch for ``run`` asks for something other than what is on screen."""
        if self._script is None:   # still loading or showing an error
            return run != self.expected_run
        briefing = self._briefing
        return briefing is None or not check_freshness(
            briefing.header, run, self._now(), run_started=self._run_start_for(run)).fresh

    def _back_to_prompt(self, run: str, *, take_focus: bool) -> None:
        """Close the reading screen (nothing is playing) and ask about ``run``'s briefing."""
        logger.info("Leaving the reading screen to ask about the %s briefing", run)
        # A hold still running here is the owner's own Done (arrivals and launches wait for it): it goes now.
        self._reset_reading("the reading screen closed")
        self.state = STATE_PROMPT
        self._switch_expected_run(run)
        self.show_prompt(take_focus=take_focus)
        self._prod_sync()   # the offers stop here: no timer, no sentence over the prompt

    def quit(self) -> None:
        self.shutdown()

    def _flush_send_hold(self) -> threading.Event | None:
        """Jarvis is closing during a Send's / Cancel's hidden hold: the owner approved it and saw Sent, so
        it goes now (the worker sends it even though it is stopping; never a sign-in). The event is set when
        the worker is done with it; None when no hold ran. Without a worker the card is marked not sent."""
        hold, self._send_hold = self._send_hold, None
        if hold is None:
            return None
        self._send_hold_timer.stop()
        action = hold.action
        worker = self._calendar_worker
        if worker is None:
            self._store.set(action.id, STATUS_FAILED, message=closed_first_text(action), kind=action.kind,
                            account=action.account)
            return None
        logger.info("Action %s (%s, %s): Jarvis is closing during its hold; sending it now", action.id,
                    action.kind, logged_alias(account_of(action)))
        _live_hold_ended(hold, "Jarvis is closing - sending it now")
        done = threading.Event()
        self._jobs[action.id] = _STAGE_WORKING
        self._running[action.id] = (action, True)
        worker.execute(action, expected_from=hold.sender, flush=True, done=done)
        return done

    def shutdown(self) -> None:
        """Stop everything and quit the event loop. Safe to call more than once.

        A running Google sign-in is not waited for: its thread is a daemon
        and its result is dropped. A Send's or Cancel's hidden hold is sent now
        (the owner already approved it and saw Sent; it never signs in then);
        it and any change (or Undo) already on its way to Google are waited for
        at most 5 s, with the window already hidden, so the result is saved.
        After that the app exits regardless: the next start shows a card still
        held as "Not sent - Jarvis closed first", one mid-call as UNKNOWN.
        """
        if self._shut_down:
            return
        self._shut_down = True
        logger.info("Shutting down")
        if self._call_timer is not None:
            self._call_timer.stop()          # quiet during calls: nothing is read any more
        if getattr(getattr(self, "agent", None), "running", False):
            self._note_task_ended("stopped")   # closing ends it, and a later Ask sees that, not only its promise
        self._save_conversation()      # the conversation as it is now stays on this PC (its timers stop below)
        self._conversation_prune_timer.stop()
        self.live.set_listener(None)   # the LIVE view's feed hears nothing more
        self._live_feed.stop()
        if getattr(self, "instant", None) is not None:
            self.instant.shutdown()    # no network answer lands after this; the timers stay in their file
        if getattr(self, "wake", None) is not None:
            self.wake.shutdown()       # "Hey Jarvis": the listener ends (its microphone closes)
        if getattr(self, "voiceprint", None) is not None:
            self.voiceprint.shutdown()     # a recording of the owner's voice stops (nothing kept); a download stops
        if getattr(self, "talk", None) is not None:
            self.talk.shutdown()       # the microphone closes; the speech process ends
        if getattr(self, "voice_download", None) is not None:
            self.voice_download.shutdown()   # a download of the local voice stops (it carries on at the next click)
        if getattr(self, "meetings", None) is not None:
            self.meetings.shutdown()   # a recording stops and is saved; the pill goes
        if getattr(self, "standing", None) is not None:
            self.standing.shutdown()   # the folder check stops
        if getattr(self, "docs", None) is not None:
            self.docs.shutdown()       # what the owner typed and is not saved yet is saved now
        if getattr(self, "task_feed", None) is not None:
            self.task_feed.shutdown()  # the task's panel and cards: before the HUD's windows go
        if getattr(self, "desktop", None) is not None:
            if self.ask is not None:
                self.ask.set_bar(self.window.reading.command_bar)   # never bound to a HUD bar that is deleted
            self.desktop.shutdown()    # the HUD's windows go (the window itself is hidden below, never closed)
            app = QCoreApplication.instance()
            try:
                if app is not None:
                    app.aboutToQuit.disconnect(self._on_about_to_quit)
            except (RuntimeError, TypeError):   # never connected (no application then)
                pass
        if self._on_shutdown is not None:
            self._on_shutdown()
        flushed = self._flush_send_hold()   # before the worker stops: the owner already saw "Sent"
        self.state = STATE_QUITTING
        if self._batch is not None:
            self._end_batch(batch.REASON_QUIT)   # Add all ends here: the card on its way finishes as any card's would
        self._closing.set()
        for timer in (self._ignore_timer, self._tick_timer, self._snooze_timer, self._note_timer,
                      self._recheck_timer, self._agenda_timer, self._send_hold_timer, self._undo_timer,
                      self._greeting_timer, self._held_timer, self._ack_timer):
            timer.stop()
        self._undos.clear()
        if getattr(self, "agent", None) is not None:
            self.agent.shutdown()  # a running task is killed and stamped: no process is left
        if getattr(self, "site_signins", None) is not None:
            self.site_signins.shutdown()   # the sign-in window closes, then the sign-in profile goes
        if getattr(self, "blocks", None) is not None:
            self.blocks.shutdown()    # the blocks' page, its renderer and profile go
        if getattr(self, "rundown", None) is not None:
            self.rundown.shutdown()   # a rundown being made is never shown
            self._rundown_announce_timer.stop()
        if self.ask is not None:
            self.ask.shutdown()   # a running Ask is cancelled: nothing is proposed
        if self.productivity is not None:
            self.productivity.shutdown()   # its timer and the prod thread stop; nothing more is offered
        self._snapshots_call("shutdown")   # no page is opened any more; the hidden view goes
        look = getattr(self, "look", None)
        desk = getattr(look, "desk", None) if look is not None and shiboken6.isValid(look) else None
        if desk is not None:
            try:
                desk.shutdown()            # the new look's board: its page, renderer and profile go now
            except Exception as exc:  # noqa: BLE001 - the board never stops the quit
                logger.warning("Board: not shut down cleanly (%s)", type(exc).__name__)
        if look is not None and shiboken6.isValid(look) and callable(getattr(look, "shutdown", None)):
            try:
                look.shutdown()            # the new look's second screen: its window goes now
            except Exception as exc:  # noqa: BLE001 - the second screen never stops the quit
                logger.warning("Second screen: not shut down cleanly (%s)", type(exc).__name__)
        self._close_live_window()
        if self._dialog is not None:
            self._dialog.reject()
        if self._account_dialog is not None:
            self._account_dialog.reject()
        # Hide first: the media player has (rarely) hung in stop(), and the window
        # should be gone either way. Jarvis's voice has a media player of its own.
        self.window.hide()
        if getattr(self, "_toast_window", None) is not None:
            self._toast_window.dismiss()
        try:
            self.voice.shutdown()   # stops speaking and drops what was queued
        except Exception as exc:  # noqa: BLE001 - shutting down goes on
            logger.debug("Jarvis's voice did not shut down cleanly (%s)", type(exc).__name__)
        self.player.stop()
        self._stop_fetch()
        if self._tts is not None:
            self._tts.stop()
        client, self._local_client = self._local_client, None
        if client is not None:   # the voice's process is asked to end (it also ends when this app's pipe closes)
            threading.Thread(target=client.close, name="local-voice-close", daemon=True).start()
        if self._calendar_worker is not None:
            # A hold that ended just before (its call still queued behind another job) goes too: the
            # worker takes it even though it is stopping, like a flushed one.
            held = [event for event in (flushed, *self._hold_ends) if event is not None and not event.is_set()]
            if held:
                logger.info("Waiting up to %d s for the held send", int(_QUIT_SEND_WAIT_S))
                deadline = time.monotonic() + _QUIT_SEND_WAIT_S
                finished = all(event.wait(max(0.0, deadline - time.monotonic())) for event in held)
                logger.info("The held send %s", "finished" if finished
                            else "did not finish in time; the next start shows its card as not sent or unknown")
            elif self._send_in_flight():
                logger.info("Waiting up to %d s for a change on its way to Google", int(_QUIT_SEND_WAIT_S))
                finished = self._calendar_worker.wait_idle(_QUIT_SEND_WAIT_S)
                logger.info("The change on its way to Google %s", "finished" if finished
                            else "did not finish in time; it shows as unknown at the next start")
            self._calendar_worker.stop()
        self.live.close()   # a worker that still records hits no-ops (its pictures go too)
        self._known_days.clear()
        if self.tray is not None:
            self.tray.hide()
        if self._audio_dir is not None:
            shutil.rmtree(self._audio_dir, ignore_errors=True)
            busy = [worker for worker in (self._tts, self._say_worker) if worker is not None and worker.is_alive()]
            if busy or self._audio_dir.exists():
                _remove_audio_dir_after(busy, self._audio_dir)   # both speech workers ("tts-say" too)
        QCoreApplication.quit()
