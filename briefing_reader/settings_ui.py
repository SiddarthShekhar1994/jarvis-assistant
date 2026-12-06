"""The settings card: Jarvis changing the owner's Windows settings by recipe, from the canvas (plan "Jarvis changes Windows
settings", part 3). Qt, GUI thread; the work goes to one worker thread.

``SettingsUi(host, ...)`` is made by ui.AppController (``host.settings_ui``) and holds the ONE card the owner is shown:

* a typed or said request ("turn animations back on", "dark mode", "show file extensions", "keep the pc awake for 3
  hours"; ask.routes ROUTE_SETTING) reaches ``on_route``: the recipe is
  proposed on the worker thread (desktop.settings_recipes.SettingsControl.propose reads what is set now). Two ways on:
  - the card waits in Now - every change a row, ticked, each with Undo - while Jarvis says one line, and nothing is
    changed until the owner CLICKS "Make these changes" on it (the page's "setting" request: desk_ui, then ``on_setting``
    and ``on_click`` here). This is the way for Startup apps and Clear Temp always, for a list the owner ticks (untick),
    for a guided / info / off-limits card, and for everything when ``[autonomy] settings``
    or the master switch is off (or the host has no config: a test's stub);
  - otherwise (less friction part 3) the request IS the owner's OK: every ticked row is carried out at once, exactly as
    the "go" click would (same worker, journal and read-back), and the card shows "Done" with Undo; Activity says "Changed
    on my own" and autonomy_log.py keeps the run (kind "settings", the recipe's words as the title, never logged). Auto-
    running is the request itself, never a later yes: voice never approves - words said while a card waits that only
    say yes get "It's on the card" (``take_spoken``, ask_ui's settings gate) and nothing else. A card kept from last
    time (``restore``) is never carried out by itself.
* a click's key is "tick:<n>" (a row's box) or a button's word (board.protocol.SETTING_ACTS); every click is checked
  against the card's state now (a stale one is refused, the frame says so; one while the card runs is dropped).
  "go" carries the ticked rows out (carry_out on the worker; each row ends - done or failed - and the card follows
  it), "not_now" drops the card, "undo" puts the done rows back (undo), "undo_force" puts back the ticked rows Windows
  moved since (a .rdp file is never forced: the owner's own edits stay), "leave" drops that card, "retry" makes the
  rows that did not stick again, "turn_on" (the quiet card) asks for the full card.
* a done card stays in Now with Undo until the owner closes it or ``undo_days`` pass (an undone one for an hour); Activity
  gets one Done row (counts only).
* every recipe uses this one card (one "settings" frame): its title, lead, note, words and the Undo button's words come
  from the recipe and its value (``sr.recipe_words``); the Remote Desktop steps, the flip watch and the "Remote Desktop
  keeps switching them off" line are the animations recipe's only.
* keep awake (``sr.KEEP_AWAKE``): Jarvis holds the PC awake itself, so nothing in Windows changes. A single-shot QTimer
  runs to the hold's end; then the worker lets go (``SettingsControl.end_awake``: logged as kinds and counts), the done
  card turns into the quiet "The PC can sleep again" card (an hour, no buttons) and Activity gets one row. Undo ("Let it
  sleep") lets go early and stops the timer. After a restart nothing is held and no card is shown.
* a restart: with ``persist`` on, the card that is on screen is kept in ``shown_card.json``, in the settings folder beside the runs'
  journals (an atomic file; recipe, value, run id, which rows are ticked, the rows a done card shows - no more than the
  journal keeps) and ``restore()`` (called by ``start()``) brings it back: a card that waited is made again fresh (the PC is
  read again; ticks kept where the row still exists; nothing is carried out by itself), a done card with Undo is rebuilt
  within the undo days from the journal's run, a guided, info or off-limits card comes back as it was. A held keep-awake,
  an undone card and the quiet flip card are not kept. A damaged file is ignored (logged as a kind only) and removed.
* the watch: every 30 s while Jarvis runs the worker reads Windows' "Animation effects" and feeds the
  settings_watch.AnimationWatch; when Windows switched them off again and no card waits, Jarvis turns them back on by
  itself (the animations recipe run, journalled; the card shows "Done" with Undo and one quiet line, Activity says so; no
  voice, no sound) - once per flip event, at most FLIP_AUTO_PER_DAY times a day, and not after an Undo of such a run that
  day. Past that, or with ``[autonomy] settings`` off, the quiet "flip" card shows in Now as before (nothing changes
  until the owner says so). Never while the tests run unless a backend is injected, and then only when a test asks
  (``poll_now``).

* part 6, the answers for what Jarvis can't change itself (desktop.settings_guided; no journal row, no Undo, nothing
  is changed): a guided card ("switch to headphones", "turn on night light", "turn on do not disturb", "open pdfs in
  edge") shows numbered steps and one "Open that page" button - the click opens a Settings page from the fixed list
  guard.SETTINGS_PAGES (the page is the card's own, never the page's or a plan's), and nothing opens without it; Do Not
  Disturb is read back after the click (at once, then 2 s, 6 s and 15 s later, and on "Check it") and said. A kind of ask
  no recipe covers ("change my screen resolution") is an "info" card: steps and, for a kind with a page, the same button;
  it is counted as a KIND (desktop.settings_guided.AskTally: never the owner's words). An ask that names an off-limits
  area (a firewall, a Wi-Fi password ...) is the red "off_limits" card: one line, nothing opened, a Close button only.
  Voice never opens a page: words said while such a card waits that only say yes get "It's on the card".

``view()`` is the card as plain data (board.frames.from_settings turns it into the frame; canvas_now puts it up first
in Now); ``changed(fresh)`` says it changed (``fresh``: a new card). Logs: recipe ids, run ids, kinds, counts, states and
exception types only - never a value, a file name or a path.
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal

from . import autonomy, hud
from .desktop import guard
from .desktop import settings_guided as sg
from .desktop import settings_journal as sj
from .desktop import settings_pick as sp
from .desktop import settings_recipes as sr
from .persona import with_address
from .speech import KIND_RESULT

logger = logging.getLogger(__name__)

# The card's states (board.protocol.SETTING_STATES) that ask the owner or run, and the ones that are results.
WAITS, RUNNING, DONE, PARTIAL, UNDONE, UNDO_WAITS, FLIP = ("waits", "running", "done", "partial", "undone", "undo_waits",
                                                           "flip")
GUIDED, OPENED, INFO, OFF_LIMITS = "guided", "opened", "info", "off_limits"       # part 6: no recipe, nothing changed
ASKING = (WAITS, UNDO_WAITS, FLIP)
NOTICED = ASKING + (DONE, PARTIAL, UNDONE, GUIDED, OPENED, INFO)                  # the states a stale press's notice shows in
GUIDED_SHOWN_S = 3600.0          # an opened, info or off-limits card (and a checked one) goes after an hour
DND_READ_MS = (2000, 6000, 15000)    # Do Not Disturb read back this long after the click (as the HUD's chip does)
UNDONE_SHOWN_S = 3600.0          # an Undo's own card goes after an hour (a done one stays undo_days)
POLL_EVERY_MS = 30_000           # the watch reads Windows' animation setting this often while Jarvis runs
POLL_FIRST_MS = 3_000
CARD_FILE = "shown_card.json"    # the card that is on screen, kept so it comes back after a restart (see ``restore``)
MAX_CARD_BYTES = 64 * 1024
# Less friction part 3: what runs at once. A card for these two keeps its click (a list the owner ticks; files to the bin).
CLICK_ONLY = (sr.STARTUP_APPS, sr.CLEAR_TEMP)
FLIP_AUTO_PER_DAY = 6            # Windows' flips put right by Jarvis himself at most this many times a day
ASK_AUTO, FLIP_AUTO = "ask", "flip"      # why a card was carried out at once: the owner's request, or the flip watch
FLIP_AUTO_TITLE = "Animations turned back on"
FLIP_AUTO_NOTE = "Windows turned animations off again; I turned them back on."
ACTIVITY_AUTO = "Changed on my own"
ACTIVITY_UNDO_SUB = "Undo on its card"

TITLE_UNDO_WAITS = "Undo: {count} changed since"
LEAD = "Remote Desktop switched them off. {count}, each with Undo."
FLIP_TITLE = "Animations are off again"
FLIP_LEAD = ("Windows switched them off, likely after a Remote Desktop session. Nothing changes until you say so.")
NOTE = ("Connecting from another PC? On that one: Remote Desktop Connection › Show Options › Experience "
        "› **LAN**, tick **Menu and window animation**, then Save.")
DONE_NOTE = "I'll tell you if Windows switches them off again."
NO_PICK_WORDS = "That one isn't in my settings library, {sir}."
GENERIC_LEAD = "{count}, each with Undo."
AWAKE_LEAD = "Jarvis holds the PC awake itself. No Windows setting changes."
STARTUP_LEAD = "Tick the ones to switch. Only their on/off switch changes, each with Undo."
TEMP_LEAD = "Files older than a week in your own Temp folder go to the Recycle Bin, with Undo."
INFO_STARTUP_META = "Nothing to change"
INFO_DISPLAY_META = "Can't change it from here"
INFO_DISPLAY_LEAD = "None of your monitors takes brightness commands from here. Windows' Display page may have a slider."
AWAKE_ENDED_TITLE = "The PC can sleep again"
AWAKE_ENDED_META = "Awake time is over"
LET_SLEEP = "Let it sleep"
MAX_TIMER_MS = 13 * 3600 * 1000     # a hold is 12 hours at most: the timer never needs more
STALE = "That was for an older card, so nothing was changed."
NEED_TICK = "Tick at least one row first."
ALREADY_WORDS = "They're already on, {sir}."
ON_THE_CARD = {WAITS: "It's on the card, {sir}. Click Make these changes.",
               UNDO_WAITS: "It's on the card, {sir}. Click Put back.", FLIP: "It's on the card, {sir}. Click Turn back on.",
               GUIDED: "It's on the card, {sir}. Click Open that page.", INFO: "It's on the card, {sir}. Click Open that page."}
GUIDED_LINE = "That one is yours to click, {sir}. I can take you straight there."
INFO_LINE = "Not something I can change yet, {sir}. Here's how."
OFF_LIMITS_LINE = "That one's off limits for me, {sir}. You'd change it yourself in Settings."
INFO_LEAD = "I don't have a tested way to change this yet, so here are the steps."
INFO_LEAD_PAGE = " The page is on my list, so I can open it."
INFO_NOTE = "I've noted the kind of ask (not your words), so it can become a recipe later."
OPENED_LEAD = "The page is open. The change is yours to make there."
NOT_OPENED = "Windows didn't open the page. Try again."
# What a spoken yes is: it never carries anything out (see the module doc).
_YES = re.compile(r"(?:jarvis[,:]?\s+)?(?:please\s+)?(?:yes|yeah|yep|yup|sure|ok|okay|alright|do it|go ahead|go for it|"
                  r"make it so|approve(?:d)?|confirm(?:ed)?|proceed|make (?:the|these|those) changes|apply (?:them|it|the "
                  r"changes)|change them|yes please|please do|put (?:it|them) back|open (?:it|that|the page|that page))"
                  r"(?:,?\s+please)?[.!]?", re.IGNORECASE)
_NUMBER_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")

_WHY = {
    sr.DIDNT_STICK: "Windows didn't keep the change. Try again.", sr.OS_ERROR: "Windows said no. Try again.",
    sr.NOT_SAVED: "It couldn't be saved to the journal first, so it was left alone.",
    sr.REFUSED: "Jarvis isn't allowed to change that one.", sr.UNREADABLE: "The file couldn't be read, so it was left alone.",
    sr.GONE: "The file is gone.", sr.NO_BACKUP: "The kept copy is missing, so there is nothing to put back.",
    sr.UNAVAILABLE: "Jarvis couldn't reach the settings on this PC.", sr.INTERRUPTED: "It was interrupted.",
    sr.CHANGED: "It changed since the card was made, so it was left alone.",
    sr.IN_USE: "Every file was in use, so none moved. Try again later.",
    sr.NO_ANSWER: "Your monitor doesn't take brightness commands.",
    sr.BIN_REFUSED: "The Recycle Bin wouldn't take them, so they stayed.",
}
_WHY_BY_KEY = {(sr.KEY_STARTUP, sr.GONE): "That app isn't in the startup list any more.",
               (sr.KEY_TEMP, sr.GONE): "The folder isn't there.", (sr.KEY_TEMP, sr.CHANGED): "No old files are left to move.",
               (sr.KEY_STARTUP, sr.CHANGED): "Its switch changed since the card was made, so it was left alone.",
               (sr.KEY_TEMP, sr.OS_ERROR): "Some files wouldn't go. The rest are on the card.",
               (sr.KEY_TEMP, sr.NO_BACKUP): "The list of what moved is missing, so there is nothing to put back."}
_WHY_RDP_OPEN = "The file may be open in Remote Desktop, so it wasn't changed. Close it and try again."
_RETRY_REASONS = (sr.DIDNT_STICK, sr.OS_ERROR, sr.NOT_SAVED, sr.UNAVAILABLE, sr.IN_USE)


def _word(number: int) -> str:
    return _NUMBER_WORDS[number].capitalize() if 0 <= number < len(_NUMBER_WORDS) else str(number)


def _changes(number: int) -> str:
    return f"{_word(number)} change{'' if number == 1 else 's'}"


def ordinal(number: int) -> str:
    """1 -> "1st", 2 -> "2nd", 11 -> "11th"."""
    suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


def _from_words(row: sr.SettingRow) -> str:
    if row.key == sr.KEY_RDP and row.before == "-,-":      # an empty file: nothing set at all
        return "Not set"
    return row.before_words or sr.value_words(row.key, row.before)


def _why(end: sr.RowEnd) -> str:
    if end.key == sr.KEY_RDP and end.reason == sr.OS_ERROR:
        return _WHY_RDP_OPEN
    words = _WHY_BY_KEY.get((end.key, end.reason)) or _WHY.get(end.reason, "It didn't work.")
    return f"{words} {end.note}".strip() if end.note else words


@dataclass
class _Guided:
    """The card of a guided page, a kind of ask with no recipe, or an off-limits area (part 6): its ``route`` (a
    settings_guided route id), ``value``, ``title``, ``lead``, the plain ``steps``, the ``page`` its button opens (an id of
    guard.SETTINGS_PAGES, "" none), whether Do Not Disturb is read back (``read_back``), a ``note`` and what the last
    read-back said (``result``: "on", "off", "unknown", "" not read). Part 5 also makes an info card of its own (an app
    that is not in the startup list, a monitor that takes no commands): its ``meta`` is the card's own words."""

    route: str
    value: str
    title: str
    lead: str = ""
    steps: tuple[str, ...] = ()
    page: str = ""
    read_back: bool = False
    note: str = ""
    result: str = ""
    meta: str = ""


class _Delivery(QObject):
    """Results of the worker thread: emitted there, delivered (queued) on the GUI thread."""

    delivered = Signal(object, object)       # (the callback, its argument)
    progressed = Signal(object)              # (a row's end) while a change runs


class SettingsUi(QObject):
    """See the module doc. ``host``: the app (``_say``, ``_you``, ``_jarvis``, ``_activity``, ``_address``, ``state``);
    ``backend_factory``: makes the settings seam on the worker (None: settings_recipes.Win32Settings, which refuses to be
    made while the tests run - the card then says Jarvis can't reach the settings); ``journal_folder``: where the runs'
    journals go (a callable; None: the app's desktop journal folder); ``watch``: the settings_watch.AnimationWatch;
    ``inline``: run the worker's calls on the GUI thread at once (tests); ``poll``: the 30 s watch runs once ``start()``
    is called (the app: only when the real settings can be reached); ``tally``: the settings_guided.AskTally that counts
    the kinds of ask with no recipe (None: none is kept); ``dnd_read_ms``: how long after the click Do Not Disturb is read
    back again; ``persist``: keep the shown card on disk and bring it back after a restart; ``picker``: on the worker,
    the (id, value) Claude picks from the library for a loosely worded ask (settings_pick; None: such an ask is told
    Jarvis can't change that one)."""

    changed = Signal(bool)                   # the card changed (True: a new card, or the quiet one appearing)

    def __init__(self, host: Any, *, backend_factory: Callable[[], Any] | None = None,
                 journal_folder: Callable[[], Any] | None = None, clock: Callable[[], float] = time.time,
                 watch: Any = None, inline: bool = False, poll: bool = False, tally: Any = None,
                 dnd_read_ms: tuple[int, ...] = DND_READ_MS, persist: bool = False,
                 picker: Callable[[str], Any] | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.host = host
        self._backend_factory = backend_factory
        self._journal_folder = journal_folder
        self._clock = clock
        self._watch = watch
        self._inline = bool(inline)
        self._persist = bool(persist)
        self._saved_text: str | None = None
        self._poll_on = bool(poll)
        self._ctl: sr.SettingsControl | None = None
        self._ctl_failed = False
        self._pool: concurrent.futures.ThreadPoolExecutor | None = None
        self._delivery = _Delivery(self)
        self._delivery.delivered.connect(self._deliver)
        self._delivery.progressed.connect(self._on_progress)
        self._closed = False
        self._op = 0                                       # each thing handed to the worker: its number
        self._polling = False
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_EVERY_MS)
        self._timer.timeout.connect(self.poll_now)
        self._awake_timer = QTimer(self)                   # the end of Jarvis's hold on the PC (keep awake)
        self._awake_timer.setSingleShot(True)
        self._awake_timer.timeout.connect(self.awake_due)
        self._awake_end = 0                                # when the hold Jarvis made ends (epoch seconds; 0: none)
        self._ended = False                                # the done card of a hold that has ended
        self._tally = tally
        self._picker = picker                              # a loosely worded ask: settings_pick.SettingsPicker.pick
        self._guided: _Guided | None = None                # the card of a guided page / no recipe / off limits (part 6)
        self._dnd_read_ms = tuple(int(ms) for ms in dnd_read_ms)
        self._dnd_timers: list[QTimer] = []
        # The card.
        self._state = ""                                   # "" none, else one of the module's states
        self._card: sr.SettingsCard | None = None
        self._ticks: set[int] = set()
        self._ends: dict[int, sr.RowEnd] = {}              # the change's rows that ended (seq -> end)
        self._undo_ends: dict[int, sr.RowEnd] = {}         # the Undo's rows that ended
        self._undo_ticks: set[int] = set()
        self._running_kind = ""                            # "change", "retry" or "undo" while RUNNING
        self._flips = 0
        self._auto: tuple[str, str, str] | None = None     # the card carried out at once: (run id, ASK/FLIP_AUTO, log key)
        self._flip_event: int | None = None                # the flip event (watch.events) Jarvis last put right by himself
        self._flip_auto_times: list[float] = []            # when he did (the cap counts these and autonomy_log's)
        self._notice = ""
        self._finished_at = 0.0
        self.counts: dict[str, int] = {}

    # ---- the worker ------------------------------------------------------------------------------------------------

    def _count(self, word: str) -> None:
        self.counts[word] = self.counts.get(word, 0) + 1

    def _control(self) -> sr.SettingsControl | None:
        """The settings control, made at its first use (on the worker); None when it can't be."""
        if self._ctl is None and not self._ctl_failed:
            try:
                if self._journal_folder is not None:
                    folder = self._journal_folder()
                else:
                    from .desktop import journal as desktop_journal

                    folder = desktop_journal.default_folder()
                self._ctl = sr.SettingsControl(self._backend_factory or sr.Win32Settings, folder, clock=self._clock,
                                               watch=self._watch)
            except Exception as exc:  # noqa: BLE001 - RealBackendInTests in the tests; anything else: no settings
                self._ctl_failed = True
                logger.warning("Settings: the control can't be made (%s)", type(exc).__name__)
        return self._ctl

    def _submit(self, work: Callable[[], Any], done: Callable[[Any], None]) -> None:
        """``work()`` on the worker thread; ``done(result)`` on the GUI thread (an exception comes back as itself)."""
        def run() -> Any:
            try:
                return work()
            except Exception as exc:  # noqa: BLE001 - handed to the GUI thread, which decides what it means
                return exc

        if self._inline:
            done(run())
            return
        if self._pool is None:
            self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="settings")

        def finish(future: concurrent.futures.Future[Any]) -> None:
            try:
                result = future.result()
            except Exception as exc:  # noqa: BLE001
                result = exc
            if not self._closed:
                try:
                    self._delivery.delivered.emit(done, result)
                except RuntimeError:
                    pass                                    # the signal's object is gone (shutdown)

        self._pool.submit(run).add_done_callback(finish)

    def _deliver(self, done: Callable[[Any], None], result: Any) -> None:
        if not self._closed:
            done(result)

    def join(self, timeout: float = 5.0) -> None:
        """Tests: wait for what is on the worker."""
        pool = self._pool
        if pool is not None:
            marker = threading.Event()
            pool.submit(marker.set)
            marker.wait(timeout)

    def start(self) -> None:
        """The app started: the card that was on screen last time comes back (``restore``) and the watch runs from now
        (when it may)."""
        self.restore()
        if self._poll_on and not self._closed and not self._timer.isActive():
            QTimer.singleShot(POLL_FIRST_MS, self, self.poll_now)
            self._timer.start()

    def shutdown(self) -> None:
        self._closed = True
        self._timer.stop()
        self._awake_timer.stop()
        self._stop_dnd_reads()
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)

    # ---- the card as plain data ------------------------------------------------------------------------------------

    def waiting(self) -> bool:
        """A card asks for the owner's OK (it is on the canvas)."""
        return self._state in ASKING

    def card_state(self) -> str:
        return self._state

    def _expire(self) -> None:
        if self._guided is not None:
            if self._state in (OPENED, OFF_LIMITS, DONE) and self._clock() - self._finished_at > GUIDED_SHOWN_S:
                self._drop("expired")
            return
        if self._state in (DONE, PARTIAL, UNDONE) and self._finished_at:
            days = self._days()
            if self._clock() - self._finished_at > (UNDONE_SHOWN_S if self._state == UNDONE else days * 86_400.0):
                self._drop("expired")

    def _days(self) -> int:
        control = self._ctl
        return control.undo_days if control is not None else sr.UNDO_DAYS

    def view(self) -> dict[str, Any] | None:
        """The card as plain data for board.frames.from_settings: ``state``, ``title``, ``meta``, ``lead``, ``rows``,
        ``note`` and ``acts``; None when there is no card."""
        self._expire()
        state, card = self._state, self._card
        if not state:
            return None
        if self._guided is not None:
            return self._guided_view(state, self._guided)
        title = sr.recipe_title(card.recipe_id, card.value) if card is not None else ""
        if state == FLIP:
            return self._frame(FLIP, FLIP_TITLE, self._flip_meta(), [], lead=FLIP_LEAD,
                               acts=[self._act("turn_on", "Turn back on", "go"), self._act("not_now", "Not now", "quiet")])
        if card is None:
            return None
        if state == WAITS:
            return self._waits_view(card, title)
        if state == RUNNING:
            return self._running_view(card, title)
        if state in (DONE, PARTIAL):
            return self._result_view(card, state)
        return self._undo_view(card, state)

    @staticmethod
    def _lead(card: sr.SettingsCard, count: int) -> str:
        if card.recipe_id == sr.ANIMATIONS:
            return LEAD.format(count=_changes(count))
        if card.recipe_id == sr.STARTUP_APPS:
            return STARTUP_LEAD if card.untick else GENERIC_LEAD.format(count=_changes(count))
        if card.recipe_id == sr.CLEAR_TEMP:
            return TEMP_LEAD
        return AWAKE_LEAD if card.recipe_id == sr.KEEP_AWAKE else GENERIC_LEAD.format(count=_changes(count))

    @staticmethod
    def _note(card: sr.SettingsCard) -> str:
        """The note under a card that waits: Remote Desktop's tip for animations, else the recipe's own risk words."""
        if card.recipe_id == sr.ANIMATIONS:
            return NOTE
        recipe = sr.RECIPES.get(card.recipe_id)
        risk = recipe.risk_words if recipe is not None else ""
        return f"{card.extra} {risk}".strip() if card.extra else risk

    @staticmethod
    def _done_note(card: sr.SettingsCard) -> str:
        if card.recipe_id == sr.ANIMATIONS:
            return DONE_NOTE
        return sr.recipe_note(card.recipe_id, card.value)

    @staticmethod
    def _undo_label(card: sr.SettingsCard) -> str:
        """The Undo button's words: "Let it sleep" for a hold, else "Undo"."""
        return LET_SLEEP if card.recipe_id == sr.KEEP_AWAKE and card.value != "off" else "Undo"

    @staticmethod
    def _hold_end(card: sr.SettingsCard) -> int:
        """The end of the hold a keep-awake card asks for (0 for any other card, or "off")."""
        if card.recipe_id != sr.KEEP_AWAKE:
            return 0
        return max((sr.awake_end(row.after) for row in card.rows), default=0)

    @staticmethod
    def _act(key: str, words: str, style: str, disabled: bool = False) -> dict[str, Any]:
        return {"key": key, "words": words, "style": style, "disabled": disabled}

    def _frame(self, state: str, title: str, meta: str, rows: list[dict[str, Any]], *, lead: str = "", note: str = "",
               acts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        if self._notice and state in NOTICED:
            note = self._notice
        return {"state": state, "title": title, "meta": meta, "lead": lead, "rows": rows, "note": note,
                "acts": acts or []}

    @staticmethod
    def _row(n: int, what: str, before: str, after: str, state: str, why: str = "") -> dict[str, Any]:
        return {"n": n, "what": what, "from": before, "to": after, "state": state, "why": why}

    def _fine_row(self, row: sr.SettingRow) -> dict[str, Any]:
        if row.problem:                                   # part 5: shown, never ticked, and the row says why
            return self._row(0, row.label, _from_words(row), "", "unticked", row.problem)
        return self._row(0, row.label, f"{_from_words(row)} · already fine", "", "already")

    def _waits_view(self, card: sr.SettingsCard, title: str) -> dict[str, Any]:
        rows = []
        for row in card.rows:
            if row.changes:
                rows.append(self._row(row.seq, row.label, _from_words(row), row.after_words,
                                      "ticked" if row.seq in self._ticks else "unticked"))
            else:
                rows.append(self._fine_row(row))
        count = len(card.changing())
        return self._frame(WAITS, title, "Waits for your OK", rows, lead=self._lead(card, count), note=self._note(card),
                           acts=[self._act("go", "Make these changes", "go", not self._ticks),
                                 self._act("not_now", "Not now", "quiet")])

    def _change_rows(self, card: sr.SettingsCard, running: bool) -> list[dict[str, Any]]:
        """The card's rows after (or while) a change was made: each ticked row as its end says."""
        rows: list[dict[str, Any]] = []
        current = self._next_pending(card) if running else 0
        for row in card.rows:
            end = self._ends.get(row.seq)
            if not row.changes:
                rows.append(self._fine_row(row))
            elif end is not None and end.outcome == sr.DONE:
                rows.append(self._row(0, row.label, _from_words(row), row.after_words, "done", end.note))
            elif end is not None and end.outcome == sr.FAILED:
                rows.append(self._row(0, row.label, _from_words(row), row.after_words, "failed", _why(end)))
            elif row.seq == current:
                rows.append(self._row(0, row.label, _from_words(row), row.after_words, "checking"))
            else:
                waiting = row.seq in self._ticks
                rows.append(self._row(0, row.label, _from_words(row), row.after_words, "unticked",
                                      "" if waiting or running else "Left as it is"))
        return rows

    def _next_pending(self, card: sr.SettingsCard) -> int:
        for row in sorted(card.changing(), key=lambda each: each.seq):
            if row.seq in self._ticks and row.seq not in self._ends:
                return row.seq
        return 0

    def _running_view(self, card: sr.SettingsCard, title: str) -> dict[str, Any]:
        ticked = [row for row in card.changing() if row.seq in self._ticks]
        if self._running_kind == "undo":
            rows = self._undo_rows(card)
            return self._frame(RUNNING, "Put back", "Putting back", rows,
                               acts=[self._act("go", "Working", "quiet", True)])
        finished = sum(1 for row in ticked if row.seq in self._ends)
        meta = f"Changing · {min(len(ticked), finished + 1)} of {len(ticked)}"
        return self._frame(RUNNING, title, meta, self._change_rows(card, True),
                           lead=self._lead(card, len(card.changing())),
                           acts=[self._act("go", "Working", "quiet", True)])

    def _result_view(self, card: sr.SettingsCard, state: str) -> dict[str, Any]:
        done_words = sr.recipe_words(card.recipe_id, card.value).done.rstrip(".")
        ticked = [row for row in card.changing() if row.seq in self._ticks]
        done = sum(1 for end in self._ends.values() if end.outcome == sr.DONE)
        failed = [end for end in self._ends.values() if end.outcome == sr.FAILED]
        changing = len(ticked) if card.untick else len(card.changing())        # (a list card: the ones the owner ticked)
        rows = self._change_rows(card, False)
        acts: list[dict[str, Any]] = []
        if done:
            acts.append(self._act("undo", self._undo_label(card), "plain"))
        if state == DONE:
            title = done_words if done == changing else "Changes made"
            meta = f"Done · {done} of {changing} checked"
            if self._hold_end(card) and done:                      # a hold: the card says until when
                meta = f"Done · Awake until {sr.clock_words(self._hold_end(card), card.made_at)}"
            note = FLIP_AUTO_NOTE if self._auto_why(card) == FLIP_AUTO else self._done_note(card)
            return self._frame(DONE, title, meta, rows, note=note, acts=acts)
        retry = any(end.reason in _RETRY_REASONS for end in failed)
        if retry:
            acts.append(self._act("retry", "Try the last one again" if len(failed) == 1 else "Try the failed ones again",
                                  "plain"))
        title = done_words if done else "Couldn't change them"
        meta = f"{done} of {len(ticked)} · {len(failed)} didn't stick"
        return self._frame(PARTIAL, title, meta, rows, acts=acts)

    def _undo_rows(self, card: sr.SettingsCard) -> list[dict[str, Any]]:
        """Each row of the card the Undo asked about, as its end says."""
        rows: list[dict[str, Any]] = []
        for row in card.rows:
            end = self._undo_ends.get(row.seq)
            if end is None:
                if self._state == RUNNING and self._ends.get(row.seq) is not None \
                        and self._ends[row.seq].outcome == sr.DONE:
                    rows.append(self._row(0, row.label, row.after_words, row.before_words, "checking"))
                continue
            if end.outcome == sr.UNDONE and end.reason == sr.ALREADY_BACK:
                said = ("Already as it was · nothing to put back" if row.key in (sr.KEY_RDP, sr.KEY_AWAKE) else
                        "Nothing left to put back" if row.key == sr.KEY_TEMP else
                        f"Already {row.before_words.lower()} (Windows did it) · nothing to put back")
                rows.append(self._row(0, row.label, said, "", "already", end.note))
            elif end.outcome == sr.UNDONE:
                rows.append(self._row(0, row.label, row.after_words, row.before_words, "back", end.note))
            elif end.outcome == sr.CHANGED and row.key == sr.KEY_RDP:
                rows.append(self._row(0, row.label, "Saved again since, left as it is", "", "unticked"))
            elif end.outcome == sr.CHANGED:
                rows.append(self._row(row.seq if self._state != RUNNING else 0, row.label, end.now_words, "",
                                      "ticked" if row.seq in self._undo_ticks else "unticked",
                                      "" if row.seq in self._undo_ticks else "Unticked: Windows changed it since"))
            else:
                rows.append(self._row(0, row.label, row.after_words, row.before_words, "failed", _why(end)))
        return rows

    def _forceable(self) -> list[int]:
        return [seq for seq, end in self._undo_ends.items() if end.outcome == sr.CHANGED and end.key != sr.KEY_RDP]

    def _undo_view(self, card: sr.SettingsCard, state: str) -> dict[str, Any]:
        rows = self._undo_rows(card)
        ends = list(self._undo_ends.values())
        put = sum(1 for end in ends if end.outcome == sr.UNDONE)
        asked = sum(1 for end in ends if end.outcome in (sr.UNDONE, sr.CHANGED, sr.FAILED))
        if self._ended:                                        # the hold ran out by itself: nothing left to put back
            return self._frame(UNDONE, AWAKE_ENDED_TITLE, AWAKE_ENDED_META, rows)
        if state == UNDO_WAITS:
            forceable = len(self._forceable())
            title = ("Undo: one changed since" if forceable == 1 else TITLE_UNDO_WAITS.format(count=_word(forceable).lower()))
            return self._frame(UNDO_WAITS, title, "Waits for your OK", rows,
                               acts=[self._act("undo_force", "Put back", "go", not self._undo_ticks),
                                     self._act("leave", "Leave it", "quiet")])
        if not asked:
            return self._frame(UNDONE, "Nothing to put back", "", rows)
        left = asked - put
        meta = f"{put} of {asked}" + (f" · {left} left" if left else "")
        return self._frame(UNDONE, "Put back", meta, rows)

    def _flip_meta(self) -> str:
        flips = max(self._flips, 1)              # (the last 7 days: settings_watch.WINDOW_S)
        return "Off again once this week" if flips == 1 else f"Off again {flips} times this week"

    # ---- the owner's words ------------------------------------------------------------------------------------------

    def _sir(self, template: str) -> str:
        return with_address(template, self.host._address())  # noqa: SLF001 - the app's own address word

    def _tell(self, template: str, *, tone: str = hud.TONE_DONE) -> None:
        """One line from Jarvis: in the conversation and in his voice (which keeps to captions when muted)."""
        words = self._sir(template)
        try:
            self.host._jarvis(words, tone=tone)  # noqa: SLF001
            self.host._say(KIND_RESULT, words)  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001 - his words never stop a card
            logger.warning("Settings: a line was not said (%s)", type(exc).__name__)

    def on_route(self, recipe_id: str, value: str, text: str = "") -> None:
        """A typed or said request for a recipe (ask_ui's settingRequested): the owner's words in the conversation, the
        recipe proposed. Nothing is changed here."""
        if self._closed:
            return
        if text:
            try:
                self.host._you(text)  # noqa: SLF001
            except Exception as exc:  # noqa: BLE001
                logger.warning("Settings: the words were not shown (%s)", type(exc).__name__)
        if self._state == RUNNING:
            self._tell("I'm still changing settings, {sir}.", tone=hud.TONE_WARN)
            return
        self._count("route")
        if recipe_id == sp.PICK:                           # "my screen is too bright": Claude picks; still only a card
            self._pick(text)
            return
        if recipe_id in sg.ROUTE_IDS:                      # part 6: steps, a page the owner opens, or "off limits"
            self._show_guided(recipe_id, value)
            return
        self._propose(recipe_id, value, speak=True, auto=ASK_AUTO)

    def set_picker(self, picker: Callable[[str], Any] | None) -> None:
        """The picker for loosely worded asks (tests pass a fake)."""
        self._picker = picker

    def _pick(self, text: str) -> None:
        """A loosely worded ask: the picker (on the worker) names a recipe, a guided page or a kind with steps only, and
        that card is shown exactly as for the strict routes; nothing is changed here."""
        picker = self._picker
        if picker is None or not text:
            logger.info("Settings: a loosely worded ask was not picked (no picker)")
            self._tell(NO_PICK_WORDS, tone=hud.TONE_WARN)
            return
        self._op += 1
        op = self._op
        self._count("pick")
        self._submit(lambda: picker(text), lambda result: self._picked(op, result))

    def _picked(self, op: int, result: Any) -> None:
        if op != self._op or self._closed:
            return
        if self._state == RUNNING:
            self._tell("I'm still changing settings, {sir}.", tone=hud.TONE_WARN)
            return
        if not (isinstance(result, tuple) and len(result) == 2 and all(isinstance(item, str) for item in result)):
            logger.info("Settings: the picker gave nothing (%s)", type(result).__name__)
            result = (sp.NONE, "")
        recipe_id, value = result
        if recipe_id == sp.NONE or recipe_id == sg.OFF_LIMITS:
            self._count("pick:none")
            self._tell(NO_PICK_WORDS, tone=hud.TONE_WARN)
            return
        if recipe_id in sg.ROUTE_IDS:
            self._show_guided(recipe_id, value)
            return
        if recipe_id not in sr.RECIPE_VALUES or value not in sr.RECIPE_VALUES[recipe_id]:
            self._count("pick:none")
            self._tell(NO_PICK_WORDS, tone=hud.TONE_WARN)
            return
        self._propose(recipe_id, value, speak=True, auto=ASK_AUTO)

    def _propose(self, recipe_id: str, value: str, *, speak: bool, ticks: Any = None, auto: str = "") -> None:
        """``auto``: why the card may be carried out at once when it is made (ASK_AUTO: the owner's own request;
        FLIP_AUTO: Windows switched animations off again); "" for a card that only waits (the quiet card's "turn back
        on" click, a card brought back after a restart)."""
        self._op += 1
        op = self._op

        def work() -> Any:
            control = self._control()
            if control is None:
                raise sr.SettingsUnavailable("the settings can't be reached")
            return control.propose(recipe_id, value)

        self._submit(work, lambda result: self._proposed(op, result, speak, ticks, auto))

    def _proposed(self, op: int, result: Any, speak: bool, ticks: Any = None, auto: str = "") -> None:
        if op != self._op or self._state == RUNNING:
            return
        if isinstance(result, sr.SettingsUnavailable):
            logger.info("Settings: a card could not be made (unavailable)")
            if speak:
                self._tell("I can't reach the settings on this PC, {sir}.", tone=hud.TONE_WARN)
            elif auto == FLIP_AUTO:
                self._show_flip()                           # Jarvis couldn't look: the quiet card, as ever
            return
        if isinstance(result, BaseException) or not isinstance(result, sr.SettingsCard):
            logger.info("Settings: a card could not be made (%s)", type(result).__name__)
            if speak:
                self._tell("I can't change that one, {sir}.", tone=hud.TONE_WARN)
            elif auto == FLIP_AUTO:
                self._show_flip()
            return
        changing = result.changing()
        locked = (not changing and result.recipe_id == sr.STARTUP_APPS and bool(result.rows)
                  and all(row.problem for row in result.rows))
        if result.info or locked or (result.page and not changing):
            self._show_info(result, speak)                  # part 5: nothing to change here; the card says why
            return
        if not changing and not (result.recipe_id == sr.STARTUP_APPS and result.untick and result.rows):
            if self._state == FLIP and result.recipe_id == sr.ANIMATIONS:
                self._drop("already_on")
            if speak:
                self._tell(ALREADY_WORDS if result.recipe_id == sr.ANIMATIONS
                           else sr.recipe_words(result.recipe_id, result.value).already or ALREADY_WORDS)
            return
        if auto and ticks is None and self._auto_ok(result, changing):
            self._start_auto(result, auto)
            return
        if auto == FLIP_AUTO:
            self._show_flip()                               # not a card to carry out by itself: the quiet card
            return
        self._stop_dnd_reads()
        self._state, self._card, self._guided = WAITS, result, None
        self._ticks = set() if result.untick else {row.seq for row in changing}
        if ticks is not None:                                # a card brought back after a restart: the owner's ticks stay
            self._ticks = {seq for seq in ticks if seq in {row.seq for row in changing}}
        self._ends, self._undo_ends, self._undo_ticks = {}, {}, set()
        self._notice, self._finished_at, self._ended = "", 0.0, False
        self._count("card")
        logger.info("Settings: a card waits (%s, %d rows, %d changing)", result.run_id, len(result.rows), len(changing))
        self._announce(True)
        if speak:
            self._tell(self._proposal_line(result, len(changing)))

    # ---- carried out at once (less friction part 3) -----------------------------------------------------------------

    def _auto_on(self) -> bool:
        """``[autonomy] settings`` and the master switch are on. A host with no config (a test's stub) never goes by itself."""
        cfg = getattr(self.host, "config", None)
        return cfg is not None and autonomy.allowed(cfg, autonomy.SETTINGS)

    def _auto_ok(self, card: sr.SettingsCard, changing: tuple[sr.SettingRow, ...]) -> bool:
        """A card that may be carried out the moment it is made: the switches are on, it is not Startup apps or Clear Temp,
        it starts with every row it would change ticked (not an untick list) and has something to change. A row that can't
        be changed (a monitor that gives no answer) is shown unticked with its reason and is left alone, as on a click."""
        return (self._auto_on() and card.recipe_id not in CLICK_ONLY and not card.untick and not card.info
                and not card.page and bool(changing))

    def _log(self) -> Any:
        return getattr(self.host, "_al", None)

    def _log_now(self) -> datetime:
        return datetime.fromtimestamp(self._clock()).astimezone()

    def _start_auto(self, card: sr.SettingsCard, why: str) -> None:
        """The owner's request (or the flip) is the OK: record it, then carry the card's ticked rows out as the "go" click
        would. The log entry is written first, so a crash never lets it go twice. Nothing is said here: the result is."""
        self._stop_dnd_reads()
        self._state, self._card, self._guided = WAITS, card, None
        self._ticks = {row.seq for row in card.changing()}
        self._ends, self._undo_ends, self._undo_ticks = {}, {}, set()
        self._notice, self._finished_at, self._ended = "", 0.0, False
        key = f"flip:{card.run_id}" if why == FLIP_AUTO else card.run_id
        self._auto = (card.run_id, why, key)
        self._count("card")
        self._count(f"auto:{why}")
        title = FLIP_AUTO_TITLE if why == FLIP_AUTO else sr.recipe_title(card.recipe_id, card.value)
        log = self._log()
        if why == FLIP_AUTO:
            self._flip_auto_times.append(self._clock())
        if log is not None:
            try:
                log.record(key, autonomy.SETTINGS, title, self._log_now())
            except Exception as exc:  # noqa: BLE001 - a log that can't be kept never stops the change
                logger.warning("Settings: the autonomy log was not written (%s)", type(exc).__name__)
        logger.info("Settings: carrying %s out on its own (%s, %d rows, %s)", card.recipe_id, card.run_id,
                    len(self._ticks), why)
        self._run_change(card, sorted(self._ticks), "change", fresh=True)

    def _auto_why(self, card: sr.SettingsCard) -> str:
        """ASK_AUTO or FLIP_AUTO when ``card`` was carried out at once, else ""."""
        return self._auto[1] if self._auto is not None and self._auto[0] == card.run_id else ""

    def _auto_key(self, card: sr.SettingsCard) -> str:
        return self._auto[2] if self._auto is not None and self._auto[0] == card.run_id else ""

    def _flip_auto_allowed(self) -> bool:
        """Jarvis may put animations back himself for this flip: the switches are on, this flip event was not already handled,
        fewer than FLIP_AUTO_PER_DAY today, and the owner has not undone such a run today."""
        if not self._auto_on():
            return False
        event = getattr(self._watch, "events", None)
        event = event if isinstance(event, int) and not isinstance(event, bool) else None
        if event is not None and event == self._flip_event:
            return False
        today = self._log_now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        done = sum(1 for moment in self._flip_auto_times if moment >= today)
        log = self._log()
        if log is not None:
            mine = [entry for entry in log.today(self._log_now()) if entry.kind == autonomy.SETTINGS
                    and entry.key.startswith("flip:")]
            if any(entry.undone for entry in mine):
                return False
            done = max(done, len(mine))
        return done < FLIP_AUTO_PER_DAY

    def _show_info(self, card: sr.SettingsCard, speak: bool) -> None:
        """A part 5 card with nothing to change (an app that is not in the startup list, no monitor that answers): the
        quiet info card - its words, one Close button, or the Display page's button when the card has a page. Nothing is
        changed or opened here; an app's name is on the card only (never said, never logged)."""
        page = card.page if not guard.settings_page_problem(card.page) else ""
        title = sr.recipe_title(card.recipe_id, card.value)
        if card.recipe_id == sr.BRIGHTNESS:
            steps = tuple(row.problem for row in card.rows[:1])
            guided = _Guided(card.recipe_id, card.value, title, INFO_DISPLAY_LEAD, steps, page, False, "", "",
                             INFO_DISPLAY_META)
        else:
            lead = card.info or " ".join(f"{row.label}: {row.problem}." for row in card.rows[:3])
            guided = _Guided(card.recipe_id, card.value, title, lead, (), page, False, "", "", INFO_STARTUP_META)
        self._stop_dnd_reads()
        self._state, self._card, self._guided = INFO, None, guided
        self._ticks, self._ends, self._undo_ends, self._undo_ticks = set(), {}, {}, set()
        self._notice, self._ended, self._finished_at = "", False, self._clock()
        self._count("info")
        logger.info("Settings: an info card shows (%s)", card.recipe_id)
        self._announce(True)
        if speak:
            self._tell("I can't change that from here, {sir}." if card.recipe_id == sr.BRIGHTNESS
                       else "I can't find that in what starts with Windows, {sir}." if card.info
                       else "I can't change that one, {sir}.", tone=hud.TONE_WARN)

    @staticmethod
    def _proposal_line(card: sr.SettingsCard, changing: int) -> str:
        """The one line Jarvis says when the card is made."""
        if card.recipe_id == sr.STARTUP_APPS and card.untick:
            return "Here's what starts with Windows, {sir}. Tick the ones to switch; it's on the card."
        if card.recipe_id == sr.CLEAR_TEMP:
            shown = sr.temp_state(card.rows[0].before) if card.rows else None
            count = shown[0] if shown else changing
            return (f"I found {count} old temp file{'' if count == 1 else 's'}, {{sir}}. They'd go to the Recycle Bin. "
                    "It's on the card.")
        if card.recipe_id == sr.ANIMATIONS:
            return "Remote Desktop keeps switching them off, {sir}. " + _changes(changing) + ", on the card."
        if card.recipe_id == sr.KEEP_AWAKE:
            end = SettingsUi._hold_end(card)
            if not end:
                return "I can let it sleep again, {sir}. It's on the card."
            return f"I can keep it awake until {sr.clock_words(end, card.made_at)}, {{sir}}. It's on the card."
        subject = sr.recipe_words(card.recipe_id, card.value).subject or sr.recipe_title(card.recipe_id, card.value)
        return f"{subject} is {_changes(changing).lower()}, {{sir}}. On the card."

    def take_spoken(self, text: str) -> bool:
        """Words SAID (never typed) while a card waits: one that only says yes is answered ("It's on the card") and
        nothing is carried out - voice never approves. True when it was answered here."""
        if self._closed or not self._gate_open() or not _YES.fullmatch(" ".join(str(text or "").split())):
            return False
        self._count("voice_yes")
        logger.info("Settings: spoken words were not taken as the owner's OK (%s)", self._state)
        try:
            self.host._you(text)  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001
            logger.warning("Settings: the words were not shown (%s)", type(exc).__name__)
        self._tell(ON_THE_CARD[self._state], tone=hud.TONE_WARN)
        return True

    def _gate_open(self) -> bool:
        """A card waits for the owner's click: a recipe's, or a guided or info card that has a page to open."""
        if self._state in ASKING:
            return True
        return self._state in (GUIDED, INFO) and self._guided is not None and bool(self._guided.page)

    # ---- the clicks -------------------------------------------------------------------------------------------------

    def on_setting(self, key: str, on: bool = False) -> bool:
        """A press on the card (desk_ui, after the page's "setting" request and its checks). True: it was taken."""
        return self.on_click(key, on)

    def on_click(self, key: str, on: bool = False) -> bool:
        if self._closed or not isinstance(key, str):
            return False
        state = self._state
        if not state or state == RUNNING:                 # no card, or it is being made: the press does nothing
            self._count("click:ignored")
            logger.info("Settings: a click came with no card (%s)", "running" if state else "none")
            return False
        taken = self._take(state, key, bool(on))
        self._count("click:taken" if taken else "click:stale")
        if not taken:
            logger.info("Settings: a click was not taken (%s)", state)
            self._notice = STALE
            self._announce(False)
        return taken

    def _take(self, state: str, key: str, on: bool) -> bool:
        self._notice = ""
        if self._guided is not None:
            return self._take_guided(state, key)
        if key.startswith("tick:"):
            number = int(key[5:]) if key[5:].isdigit() else 0
            wanted = {row.seq for row in self._card.changing()} if self._card is not None and state == WAITS else (
                set(self._forceable()) if state == UNDO_WAITS else set())
            if number not in wanted:
                return False
            target = self._ticks if state == WAITS else self._undo_ticks
            (target.add if on else target.discard)(number)
            self._announce(False)
            return True
        if state == WAITS and key == "go":
            return self._go()
        if state == WAITS and key == "not_now":
            self._drop("not_now")
            return True
        if state == FLIP and key == "turn_on":
            self._propose(sr.ANIMATIONS, "on", speak=False)
            return True
        if state == FLIP and key == "not_now":
            self._drop("not_now")
            return True
        if state in (DONE, PARTIAL) and key == "undo":
            return self._undo(False)
        if state == PARTIAL and key == "retry":
            return self._retry()
        if state == UNDO_WAITS and key == "undo_force":
            return self._undo(True)
        if state == UNDO_WAITS and key == "leave":
            self._drop("leave")
            return True
        return False

    def _drop(self, why: str) -> None:
        logger.info("Settings: the card was put away (%s)", why)
        self._state, self._card, self._guided = "", None, None
        self._ticks, self._ends, self._undo_ends, self._undo_ticks = set(), {}, {}, set()
        self._notice, self._running_kind, self._ended = "", "", False
        self._stop_dnd_reads()
        self._op += 1                                       # an answer still on its way is not wanted
        self._announce(False)

    # ---- guided pages, kinds of ask with no recipe, and what is off limits (part 6) ---------------------------------

    @staticmethod
    def _guided_card(route: str, value: str) -> _Guided | None:
        """The card for a route of settings_guided and its value; None for one the tables don't have."""
        if route == sg.NOT_IN_LIBRARY:
            kind = sg.library_kind(value)
            if kind is None:
                return None
            lead = INFO_LEAD + (INFO_LEAD_PAGE if kind.page else "")
            return _Guided(route, value, kind.title, lead, kind.steps, kind.page, False, INFO_NOTE)
        if route == sg.OFF_LIMITS:
            words = sg.off_limits_words(value)
            if words is None:
                return None
            return _Guided(route, value, words[0], sg.OFF_LIMITS_LEAD, (), "", False,
                           f"{words[1]} {sg.OFF_LIMITS_NOTE}")
        words_ = sg.guided_words(route, value)
        if words_ is None or guard.settings_page_problem(words_.page):
            return None
        return _Guided(route, value, words_.title, words_.lead, words_.steps, words_.page, words_.read_back)

    def _show_guided(self, route: str, value: str) -> None:
        """Put up the card of a guided page, a kind of ask with no recipe or an off-limits area, and say one line. Nothing is
        opened here: the card's button is the owner's click."""
        guided = self._guided_card(route, value)
        if guided is None:
            logger.info("Settings: a guided card could not be made (unknown)")
            self._tell("I can't change that one, {sir}.", tone=hud.TONE_WARN)
            return
        self._op += 1                                       # a card still being made for an older ask is not wanted
        self._stop_dnd_reads()
        state = OFF_LIMITS if route == sg.OFF_LIMITS else INFO if route == sg.NOT_IN_LIBRARY else GUIDED
        self._state, self._card, self._guided = state, None, guided
        self._ticks, self._ends, self._undo_ends, self._undo_ticks = set(), {}, {}, set()
        self._notice, self._ended, self._finished_at = "", False, self._clock()
        self._count("guided" if state == GUIDED else state)
        kind = sg.tally_kind(route, value)
        if kind and self._tally is not None:
            try:
                self._tally.count(kind)                     # the KIND only (never the owner's words)
            except Exception as exc:  # noqa: BLE001 - a tally that can't be kept never stops the answer
                logger.warning("Settings: the ask was not counted (%s)", type(exc).__name__)
        logger.info("Settings: a %s card shows (%s)", state, route)
        self._announce(True)
        if state == OFF_LIMITS:
            self._tell(OFF_LIMITS_LINE, tone=hud.TONE_WARN)
        else:
            self._tell(INFO_LINE if state == INFO else GUIDED_LINE)

    def _guided_steps(self, guided: _Guided) -> list[dict[str, Any]]:
        return [self._row(0, step, "", "", "step") for step in guided.steps]

    def _guided_view(self, state: str, guided: _Guided) -> dict[str, Any]:
        """The guided card as plain data (see ``view``)."""
        open_act = self._act("open_page", sg.OPEN_LABEL, "go")
        if state == GUIDED:
            return self._frame(GUIDED, guided.title, "Guided", self._guided_steps(guided), lead=guided.lead,
                               acts=[open_act, self._act("not_now", "Not now", "quiet")])
        if state == INFO:
            acts = [open_act, self._act("not_now", "Not now", "plain")] if guided.page else [
                self._act("close", "Close", "plain")]
            return self._frame(INFO, guided.title, guided.meta or "Not in the library", self._guided_steps(guided),
                               lead=guided.lead,
                               note=guided.note, acts=acts)
        if state == OFF_LIMITS:
            return self._frame(OFF_LIMITS, guided.title, "Off limits", [], lead=guided.lead, note=guided.note,
                               acts=[self._act("close", "Close", "plain")])
        if state == DONE:                                   # Do Not Disturb read back as the owner asked
            words = f"Do not disturb is {guided.result}, read back from Windows"
            return self._frame(DONE, f"Do not disturb is {guided.result}", "Done · checked",
                               [self._row(0, words, "", "", "done")], acts=[self._act("close", "Close", "plain")])
        # OPENED
        note = self._opened_note(guided)
        acts = [self._act("check", "Check it", "go"), self._act("close", "Close", "plain")] if guided.read_back else [
            self._act("close", "Done", "plain")]
        meta = "Opened · waiting for you" if guided.route in sg.GUIDED_IDS else "Opened"
        return self._frame(OPENED, guided.title, meta, self._guided_steps(guided), lead=OPENED_LEAD, note=note, acts=acts)

    @staticmethod
    def _opened_note(guided: _Guided) -> str:
        if not guided.read_back:
            return sg.READ_BACK_DONE if guided.route in sg.GUIDED_IDS else guided.note
        if guided.result in ("on", "off"):
            return f"Do not disturb reads {guided.result} right now. I'll check again after you flip it."
        return "Windows won't say yet. Press Check it once you've flipped it."

    def _take_guided(self, state: str, key: str) -> bool:
        """A press on a guided, info or off-limits card: only what that card offers now is taken (a stale one is refused)."""
        guided = self._guided
        if guided is None:
            return False
        if state in (GUIDED, INFO) and key == "open_page" and guided.page:
            return self._open_page(guided)
        if state in (GUIDED, INFO) and key == "not_now" and (state == GUIDED or guided.page):
            self._drop("not_now")
            return True
        if state == OPENED and key == "check" and guided.read_back:
            self.dnd_read_now(speak=True)
            return True
        if key == "close" and (state in (OPENED, OFF_LIMITS, DONE) or (state == INFO and not guided.page)):
            self._drop("closed")
            return True
        return False

    def _open_page(self, guided: _Guided) -> bool:
        """The owner's click on "Open that page": the worker opens the card's own page (an id of the fixed list, checked
        again by the control and the seam) and, for Do Not Disturb, reads its state back."""
        page, read_back = guided.page, guided.read_back
        if guard.settings_page_problem(page):               # (the tables are checked in tests: this is the last guard)
            logger.warning("Settings: a page was refused (%s)", guard.settings_page_problem(page).partition(":")[0])
            return False
        self._op += 1
        op = self._op
        self._count("open_page")
        logger.info("Settings: a page opens (%s, the owner's click)", guided.route)

        def work() -> Any:
            control = self._control()
            if control is None:
                raise sr.SettingsUnavailable("the settings can't be reached")
            control.open_page(page)
            return control.read_dnd() if read_back else ""

        self._submit(work, lambda result: self._page_opened(op, result))
        return True

    def _page_opened(self, op: int, result: Any) -> None:
        guided = self._guided
        if op != self._op or guided is None or self._state not in (GUIDED, INFO):
            return
        if isinstance(result, BaseException):
            logger.info("Settings: the page was not opened (%s)", type(result).__name__)
            self._notice = NOT_OPENED
            self._announce(False)
            self._tell("I couldn't open that page, {sir}.", tone=hud.TONE_WARN)
            return
        self._state, self._finished_at = OPENED, self._clock()
        try:
            self.host._activity(hud.TAG_DONE, "Opened a Settings page", "YOUR CLICK")  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001
            logger.warning("Settings: Activity was not told (%s)", type(exc).__name__)
        if not guided.read_back:
            self._announce(False)
            self._tell("It's open, {sir}.")
            return
        self._schedule_dnd_reads()
        if not self._dnd_seen(guided, str(result), speak=False):
            self._announce(False)
            now = {"on": "on", "off": "off"}.get(str(result))
            self._tell(f"It's open, {{sir}}. Do not disturb reads {now} right now." if now
                       else "It's open, {sir}. I can't read Do not disturb right now.")

    def _dnd_seen(self, guided: _Guided, state: str, *, speak: bool) -> bool:
        """Do Not Disturb read back as ``state``: when it is what the owner asked, the card is done and says so (True).
        Else the card's note says what it reads."""
        guided.result = state if state in ("on", "off") else "unknown"
        self._count(f"dnd:{guided.result}")
        logger.info("Settings: Do Not Disturb read back as %s", guided.result)
        if guided.result == guided.value:
            self._stop_dnd_reads()
            self._state, self._finished_at = DONE, self._clock()
            try:
                self.host._activity(hud.TAG_DONE, "Checked Do not disturb", f"IT IS {guided.result.upper()}")  # noqa: SLF001
            except Exception as exc:  # noqa: BLE001
                logger.warning("Settings: Activity was not told (%s)", type(exc).__name__)
            self._announce(False)
            self._tell(f"Checked, {{sir}}. Do not disturb is {guided.result}.")
            return True
        if speak:
            self._announce(False)
            self._tell(f"Do not disturb still reads {guided.result}, {{sir}}." if guided.result != "unknown"
                       else "Windows won't say right now, {sir}.", tone=hud.TONE_WARN)
        return False

    def dnd_read_now(self, *, speak: bool = False) -> None:
        """Read Do Not Disturb back on the worker (the timers after the click, and "Check it"); read only."""
        guided = self._guided
        if self._closed or guided is None or not guided.read_back or self._state != OPENED:
            return
        self._op += 1
        op = self._op

        def work() -> Any:
            control = self._control()
            return control.read_dnd() if control is not None else "unknown"

        self._submit(work, lambda result: self._dnd_read(op, result, speak))

    def _dnd_read(self, op: int, result: Any, speak: bool) -> None:
        guided = self._guided
        if op != self._op or guided is None or self._state != OPENED or not guided.read_back:
            return
        self._dnd_seen(guided, str(result) if not isinstance(result, BaseException) else "unknown", speak=speak)
        if self._state == OPENED and not speak:
            self._announce(False)

    def _schedule_dnd_reads(self) -> None:
        self._stop_dnd_reads()
        for ms in self._dnd_read_ms:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self.dnd_read_now)
            timer.start(max(1, ms))
            self._dnd_timers.append(timer)

    def _stop_dnd_reads(self) -> None:
        for timer in self._dnd_timers:
            timer.stop()
            timer.deleteLater()
        self._dnd_timers = []

    # ---- the card kept across a restart -----------------------------------------------------------------------------

    def _announce(self, fresh: bool) -> None:
        """The card changed: keep what is shown (when it is worth keeping), then tell the canvas."""
        self._save_card()
        self.changed.emit(fresh)

    def _card_file(self) -> Any:
        """Where the shown card is kept (None: not kept - persistence off, or no journal folder: the tests' guard)."""
        if not self._persist:
            return None
        try:
            if self._journal_folder is not None:
                folder = self._journal_folder()
            else:
                from .desktop import journal as desktop_journal

                folder = desktop_journal.default_folder()
            return sj.settings_folder(folder) / CARD_FILE
        except Exception:  # noqa: BLE001 - RealBackendInTests in the tests; anything else: nothing is kept
            return None

    def _snapshot(self) -> dict[str, Any] | None | bool:
        """What to keep of the card now: a dict; None for nothing (an earlier file is removed); True while a change runs
        (the file as it was stays: a crash then brings back the card that waited)."""
        state, card, guided = self._state, self._card, self._guided
        if state == RUNNING:
            return True
        if guided is not None:
            if guided.route in sr.RECIPES:                     # a part 5 info card: made again (the PC is read again)
                return {"kind": "again", "recipe": guided.route, "value": guided.value}
            if state in (GUIDED, INFO, OFF_LIMITS, OPENED):
                return {"kind": "guided", "state": state, "route": guided.route, "value": guided.value,
                        "at": self._finished_at}
            return None
        if card is None:
            return None
        if state == WAITS:
            return {"kind": "waits", "recipe": card.recipe_id, "value": card.value, "ticks": sorted(self._ticks)}
        if card.recipe_id == sr.KEEP_AWAKE:                    # a hold is never brought back as held
            return None
        if state in (DONE, PARTIAL, UNDO_WAITS) and any(end.outcome == sr.DONE for end in self._ends.values()):
            return {"kind": "done", "run": card.run_id, "recipe": card.recipe_id, "value": card.value, "made": card.made_at,
                    "at": self._finished_at, "ticks": sorted(self._ticks), "untick": card.untick,
                    "rows": [{"n": row.seq, "key": row.key, "before": row.before, "after": row.after, "path": row.path,
                              "problem": row.problem} for row in card.rows]}
        return None

    def _save_card(self) -> None:
        path = self._card_file()
        if path is None:
            return
        snapshot = self._snapshot()
        if snapshot is True:
            return
        text = json.dumps(snapshot, separators=(",", ":")) + chr(10) if snapshot else ""
        if text == self._saved_text:
            return
        try:
            if not text:
                path.unlink(missing_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                temporary = path.with_name(f"{path.name}.{secrets.token_hex(3)}.tmp")
                with open(temporary, "w", encoding="utf-8", newline=chr(10)) as handle:
                    handle.write(text)
                os.replace(temporary, path)
            self._saved_text = text
        except OSError as exc:
            logger.warning("Settings: the shown card was not kept (%s)", type(exc).__name__)

    @staticmethod
    def _plain(value: Any, limit: int = 400) -> bool:
        return isinstance(value, str) and len(value) <= limit and not any(ord(char) < 0x20 for char in value)

    def _read_card(self, path: Any) -> dict[str, Any] | None:
        """The kept card, checked: its shape, its recipe and value (the library's own), its guided route. None for a
        missing file; a damaged one is removed and logged as a kind only."""
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        data: Any = None
        try:
            if len(raw) <= MAX_CARD_BYTES:
                data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            data = None
        if not self._card_ok(data):
            logger.info("Settings: a kept card was damaged and is ignored")
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            return None
        return data

    def _card_ok(self, data: Any) -> bool:
        if not isinstance(data, dict):
            return False
        kind = data.get("kind")
        if kind in ("waits", "again", "done"):
            recipe, value = data.get("recipe"), data.get("value")
            if not self._plain(recipe, 40) or not self._plain(value, 80) or sr.recipe_problem(recipe, value):
                return False
            if kind == "again":
                return True
            ticks = data.get("ticks")
            if not isinstance(ticks, list) or len(ticks) > 99 or not all(
                    isinstance(seq, int) and not isinstance(seq, bool) and 0 < seq < 100 for seq in ticks):
                return False
            if kind == "waits":
                return True
            rows, run = data.get("rows"), data.get("run")
            if not isinstance(rows, list) or not 0 < len(rows) <= 8 or not isinstance(run, str) or not sj.run_id_ok(run) \
                    or not isinstance(data.get("made"), (int, float)) or not isinstance(data.get("at"), (int, float)):
                return False
            return all(isinstance(row, dict) and isinstance(row.get("n"), int) and 0 < row["n"] < 100
                       and row.get("key") in sr.ROW_KEYS and all(self._plain(row.get(field), 300) for field in
                                                                  ("before", "after", "path", "problem"))
                       for row in rows)
        if kind == "guided":
            route, value = data.get("route"), data.get("value")
            return (data.get("state") in (GUIDED, INFO, OFF_LIMITS, OPENED) and self._plain(route, 60)
                    and self._plain(value, 80) and isinstance(data.get("at"), (int, float))
                    and self._guided_card(route, value) is not None)
        return False

    def restore(self) -> None:
        """Bring back the card that was on screen when Jarvis last closed (see the module doc). Nothing is carried out:
        a waiting card is only proposed again. Does nothing when a card is already shown or persistence is off."""
        path = self._card_file()
        if self._closed or path is None or self._state:
            return
        self._op += 1
        op = self._op

        def work() -> Any:
            data = self._read_card(path)
            if data is None:
                return None
            if data["kind"] in ("waits", "again"):
                control = self._control()
                if control is None:
                    raise sr.SettingsUnavailable("the settings can't be reached")
                return data, control.propose(data["recipe"], data["value"])
            if data["kind"] == "done":
                control = self._control()
                run = next((each for each in control.runs() if each.run_id == data["run"]), None) if control else None
                return data, run
            return data, None

        self._submit(work, lambda result: self._restored(op, result))

    def _restored(self, op: int, result: Any) -> None:
        if op != self._op or self._state or self._closed or not isinstance(result, tuple):
            return
        data, found = result
        kind = data["kind"]
        logger.info("Settings: a kept card comes back (%s)", kind)
        self._count("restore")
        if kind in ("waits", "again"):
            if isinstance(found, sr.SettingsCard):
                self._proposed(op, found, False, data.get("ticks") if kind == "waits" else None)
        elif kind == "done":
            self._restore_done(data, found)
        else:
            guided = self._guided_card(data["route"], data["value"])
            if guided is not None:
                self._state, self._card, self._guided = data["state"], None, guided
                self._ticks, self._ends, self._undo_ends, self._undo_ticks = set(), {}, {}, set()
                self._notice, self._ended, self._finished_at = "", False, float(data["at"])
                self._announce(True)
        if not self._state:
            self._save_card()                                   # nothing came back: the file goes

    def _restore_done(self, data: dict[str, Any], run: Any) -> None:
        """A done card with Undo, from the kept rows and the journal's run (only the rows still done there)."""
        if not isinstance(run, sr.SettingsRun):
            return
        done = {end.seq for end in run.ends if end.outcome == sr.DONE}
        rows = tuple(sr.SettingRow(row["n"], row["key"], sr.row_label(row["key"], row["path"]), row["before"], row["after"],
                                   sr.value_words(row["key"], row["before"]), sr.value_words(row["key"], row["after"]), "",
                                   row["path"], row["problem"]) for row in data["rows"])
        if not done or not any(row.seq in done for row in rows):
            return
        card = sr.SettingsCard(data["run"], data["recipe"], data["value"], rows, (), float(data["made"]),
                               bool(data.get("untick")))
        self._card, self._guided = card, None
        self._ticks = {seq for seq in data["ticks"]}
        self._ends = {row.seq: sr.RowEnd(row.seq, row.key, sr.DONE, "", row.label) for row in rows if row.seq in done}
        self._undo_ends, self._undo_ticks = {}, set()
        self._state, self._notice, self._ended = DONE, "", False
        self._finished_at = min(float(data["at"]), self._clock())
        self._announce(True)

    # ---- making the changes -----------------------------------------------------------------------------------------

    def _go(self) -> bool:
        card = self._card
        if card is None or not self._ticks:
            self._notice = NEED_TICK
            self._announce(False)
            return True                                     # taken: the card says what is missing
        self._ends, self._undo_ends = {}, {}
        self._ended = False
        return self._run_change(card, sorted(self._ticks), "change")

    def _retry(self) -> bool:
        card = self._card
        again = sorted(seq for seq, end in self._ends.items() if end.outcome == sr.FAILED
                       and end.reason in _RETRY_REASONS)
        if card is None or not again:
            return False
        for seq in again:
            del self._ends[seq]
        self._ticks = set(again) | {seq for seq in self._ticks if seq in self._ends}
        return self._run_change(card, again, "retry")

    def _run_change(self, card: sr.SettingsCard, seqs: list[int], kind: str, fresh: bool = False) -> bool:
        self._state, self._running_kind = RUNNING, kind
        self._op += 1
        op = self._op
        self._count(kind)
        logger.info("Settings: %s begins (%s, %d rows)", kind, card.run_id, len(seqs))
        self._announce(fresh)               # (fresh: a card carried out at once is new on the canvas)
        progress = self._delivery.progressed

        def work() -> Any:
            control = self._control()
            if control is None:
                raise sr.SettingsUnavailable("the settings can't be reached")
            return control.carry_out(card, seqs, progress=lambda end: progress.emit(end))

        self._submit(work, lambda result: self._changed_done(op, card, seqs, result))
        return True

    def _on_progress(self, end: sr.RowEnd) -> None:
        if self._state == RUNNING and self._running_kind != "undo":
            self._ends[end.seq] = end
            self._announce(False)

    def _changed_done(self, op: int, card: sr.SettingsCard, seqs: list[int], result: Any) -> None:
        if op != self._op or self._state != RUNNING:
            return
        if isinstance(result, sr.SettingsRun):
            for end in result.ends:
                if end.seq in seqs and end.outcome in (sr.DONE, sr.FAILED):
                    self._ends[end.seq] = end
        else:                                               # the worker could not run it: nothing was changed
            logger.info("Settings: the change could not be run (%s)", type(result).__name__)
        for seq in seqs:
            row = next((each for each in card.rows if each.seq == seq), None)
            if seq not in self._ends and row is not None:
                self._ends[seq] = sr.RowEnd(seq, row.key, sr.FAILED, sr.UNAVAILABLE, row.label)
        done = sum(1 for end in self._ends.values() if end.outcome == sr.DONE)
        failed = sum(1 for end in self._ends.values() if end.outcome == sr.FAILED)
        self._running_kind = ""
        self._state = PARTIAL if failed else DONE
        self._finished_at = self._clock()
        logger.info("Settings: %s ended (%s, done=%d failed=%d)", card.run_id, self._state, done, failed)
        self._arm_after_change(card)
        why = self._auto_why(card)
        log = self._log()
        if why and not done and log is not None:             # nothing took: the log says it did not go
            log.mark_failed(self._auto_key(card))
        self._activity_done(card, done, failed, len(self._ticks) if card.untick else len(card.changing()), why)
        self._announce(False)
        if why != FLIP_AUTO:                                  # (the flip's put-back is quiet: the card and Activity only)
            self._tell_result(card, done, failed)

    def _activity_done(self, card: sr.SettingsCard, done: int, failed: int, total: int, why: str = "") -> None:
        tag = hud.TAG_DONE if not failed else hud.TAG_STOP
        if why and done and not failed:                       # carried out at once: said as such, with where the Undo is
            words = ((FLIP_AUTO_NOTE.rstrip("."), ACTIVITY_UNDO_SUB) if why == FLIP_AUTO else
                     (f"{ACTIVITY_AUTO}: {sr.recipe_title(card.recipe_id, card.value)}", ACTIVITY_UNDO_SUB))
        elif card.recipe_id == sr.KEEP_AWAKE:
            words = ("Kept the PC awake", f"UNTIL {sr.clock_words(self._hold_end(card), card.made_at).upper()}") \
                if self._hold_end(card) else ("Let the PC sleep again", f"{done} OF {total}")
        else:
            words = ("Changed Windows settings", f"{done} OF {total} · UNDO {self._days()} DAYS")
        try:
            self.host._activity(tag, *words)  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001
            logger.warning("Settings: Activity was not told (%s)", type(exc).__name__)

    def _tell_result(self, card: sr.SettingsCard, done: int, failed: int) -> None:
        said = sr.recipe_words(card.recipe_id, card.value).done.rstrip(".") or "Done"
        total = len(self._ends)
        if not failed and card.recipe_id == sr.KEEP_AWAKE:
            end = self._hold_end(card)
            self._tell(f"The PC stays awake until {sr.clock_words(end, card.made_at)}, {{sir}}." if end
                       else f"{said}, {{sir}}.")
        elif not failed:
            note = self._done_note(card) if card.recipe_id in (sr.FILE_EXTENSIONS, sr.HIDDEN_FILES) else ""
            self._tell(f"{said}, {{sir}}. " + ("All " + _word(done).lower() + " checked." if done > 1 else "Checked.")
                       + (f" {note}" if note else ""))
        elif done:
            self._tell(f"{_word(done)} of {_word(total).lower()} changed, {{sir}}. {_word(failed)} didn't stick; "
                       "it's on the card.", tone=hud.TONE_WARN)
        else:
            self._tell("Nothing changed, {sir}. They didn't stick; it's on the card.", tone=hud.TONE_WARN)

    # ---- putting it back --------------------------------------------------------------------------------------------

    def _undo(self, force: bool) -> bool:
        card = self._card
        if card is None:
            return False
        if force:
            seqs: list[int] | None = sorted(self._undo_ticks)
            if not seqs:
                self._notice = NEED_TICK
                self._announce(False)
                return True
        else:
            seqs = None
            self._undo_ends = {}
        self._state, self._running_kind = RUNNING, "undo"
        self._ended = False
        self._op += 1
        op = self._op
        self._count("undo_force" if force else "undo")
        logger.info("Settings: undo begins (%s%s)", card.run_id, ", forced" if force else "")
        self._announce(False)

        def work() -> Any:
            control = self._control()
            if control is None:
                raise sr.SettingsUnavailable("the settings can't be reached")
            return control.undo(card.run_id, seqs, force=force)

        self._submit(work, lambda result: self._undone(op, card, force, result))
        return True

    def _undone(self, op: int, card: sr.SettingsCard, force: bool, result: Any) -> None:
        if op != self._op or self._state != RUNNING:
            return
        self._running_kind = ""
        if isinstance(result, sr.SettingsRun):
            for end in result.ends:
                self._undo_ends[end.seq] = end
            counts = result.counts()
            logger.info("Settings: undo ended (%s, undone=%d changed=%d failed=%d)", card.run_id,
                        counts[sr.UNDONE], counts[sr.CHANGED], counts[sr.FAILED])
        else:
            logger.info("Settings: the undo could not be run (%s)", type(result).__name__)
            for seq, end in self._ends.items():
                if end.outcome == sr.DONE and seq not in self._undo_ends:
                    self._undo_ends[seq] = sr.RowEnd(seq, end.key, sr.FAILED, sr.UNAVAILABLE, end.label)
        self._undo_ticks = set()
        self._finished_at = self._clock()
        forceable = self._forceable()
        self._state = UNDO_WAITS if forceable else UNDONE
        put = sum(1 for end in self._undo_ends.values() if end.outcome == sr.UNDONE)
        log, key = self._log(), self._auto_key(card)
        if put and key and log is not None:                   # the owner took Jarvis's own change back: the log keeps it
            log.mark_undone(key)
        self._arm_after_undo(card)
        self._activity_undone(card, put, len(self._undo_ends))
        self._announce(False)
        if forceable:
            self._tell(f"{_word(len(forceable))} changed since, {{sir}}. It's on the card.", tone=hud.TONE_WARN)
        elif put == len(self._undo_ends) and put and card.recipe_id == sr.KEEP_AWAKE and card.value != "off":
            self._tell("It can sleep again, {sir}.")
        elif put == len(self._undo_ends) and put:
            self._tell("They're back as they were, {sir}.")
        else:
            self._tell("I put back what I could, {sir}. The rest is on the card.", tone=hud.TONE_WARN)

    def _activity_undone(self, card: sr.SettingsCard, put: int, asked: int) -> None:
        what = "Let the PC sleep again" if card.recipe_id == sr.KEEP_AWAKE else "Put back Windows settings"
        try:
            self.host._activity(hud.TAG_DONE, what, f"{put} OF {asked}")  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001
            logger.warning("Settings: Activity was not told (%s)", type(exc).__name__)

    # ---- Jarvis's own hold on the PC (keep awake) -------------------------------------------------------------------

    def _arm_awake(self, end: int) -> None:
        """Run the timer to ``end`` (epoch seconds), a hold being on now."""
        self._awake_end = int(end)
        wait = int((self._awake_end - self._clock()) * 1000)
        self._awake_timer.start(max(1, min(wait, MAX_TIMER_MS)))

    def _disarm_awake(self) -> None:
        self._awake_end = 0
        self._awake_timer.stop()

    def _arm_after_change(self, card: sr.SettingsCard) -> None:
        """A keep-awake row that was made: the timer runs to its end ("off": no hold, no timer)."""
        if card.recipe_id != sr.KEEP_AWAKE or self._closed:
            return
        made = [row for row in card.rows if (end := self._ends.get(row.seq)) is not None and end.outcome == sr.DONE]
        if not made:
            return
        until = sr.awake_end(made[0].after)
        if until:
            self._arm_awake(until)
        else:
            self._disarm_awake()

    def _arm_after_undo(self, card: sr.SettingsCard) -> None:
        """A keep-awake row that was put back: the hold it had before (if still to come) or none."""
        if card.recipe_id != sr.KEEP_AWAKE or self._closed:
            return
        for row in card.rows:
            end = self._undo_ends.get(row.seq)
            if end is not None and end.outcome == sr.UNDONE:
                before = sr.awake_end(row.before)
                if before > self._clock():
                    self._arm_awake(before)
                else:
                    self._disarm_awake()

    def awake_due(self) -> None:
        """The hold's end has come (the timer, or the 30 s look): the worker lets go of it. Tests call this too."""
        end = self._awake_end
        if self._closed or not end:
            return
        if self._clock() < end:                                 # early (the timer's clock is not ours): wait the rest
            self._arm_awake(end)
            return
        self._awake_end = 0
        self._awake_timer.stop()                                # (the 30 s look may be first: the timer is not needed)

        def work() -> Any:
            control = self._control()
            return control.end_awake(end) if control is not None else ("none", 0)

        self._submit(work, lambda result: self._awake_ended(end, result))

    def _awake_ended(self, end: int, result: Any) -> None:
        if not isinstance(result, tuple) or len(result) != 2:
            logger.info("Settings: the hold could not be let go (%s)", type(result).__name__)
            return
        outcome, until = result
        if outcome == "still":                                  # a later hold took over: wait for its end
            self._arm_awake(int(until))
            return
        self._count("awake_end")
        logger.info("Settings: the hold ended (%s)", outcome)
        card = self._card
        if (card is not None and card.recipe_id == sr.KEEP_AWAKE and self._state in (DONE, PARTIAL)
                and self._hold_end(card) == end):
            row = card.rows[0]
            self._undo_ends = {row.seq: sr.RowEnd(row.seq, row.key, sr.UNDONE, "", row.label)}
            self._state, self._ended, self._finished_at = UNDONE, True, self._clock()
        try:
            self.host._activity(hud.TAG_DONE, "The PC can sleep again", "AWAKE TIME OVER")  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001
            logger.warning("Settings: Activity was not told (%s)", type(exc).__name__)
        self._announce(False)

    # ---- the watch --------------------------------------------------------------------------------------------------

    def poll_now(self) -> None:
        """Read Windows' "Animation effects" on the worker and tell the watch; one at a time. Not on its own while the tests
        run (``start`` runs it only when the real settings can be reached); a test calls this with its fake. A hold whose
        end has passed (a sleep the timer slept through) is let go here too."""
        if self._awake_end and self._clock() >= self._awake_end:
            self.awake_due()
        if self._closed or self._polling or self._watch is None:
            return
        self._polling = True

        def work() -> Any:
            control = self._control()
            backend = control.backend() if control is not None else None
            if backend is None:
                return None
            return bool(self._watch.observe(bool(backend.client_area_animation()), self._clock()))

        self._submit(work, self._polled)

    def _polled(self, result: Any) -> None:
        self._polling = False
        if isinstance(result, BaseException):
            logger.info("Settings: the watch could not read (%s)", type(result).__name__)
            return
        if result is True:
            self.flipped()

    def flipped(self) -> None:
        """Windows switched animations off again (the watch counted it), unless a card waits or runs. Jarvis puts them back
        on himself (the animations recipe, carried out at once, quiet) when ``_flip_auto_allowed``: once per flip event,
        FLIP_AUTO_PER_DAY a day at most. Else the quiet card, which waits for the owner's click."""
        if self._closed or self._state in (WAITS, RUNNING, UNDO_WAITS, GUIDED):
            return
        self._flips = int(getattr(self._watch, "flips", 1) or 1)
        if self._flip_auto_allowed():
            event = getattr(self._watch, "events", None)
            self._flip_event = event if isinstance(event, int) and not isinstance(event, bool) else None
            self._propose(sr.ANIMATIONS, "on", speak=False, auto=FLIP_AUTO)
            return
        self._show_flip()

    def _show_flip(self) -> None:
        """The quiet "Animations are off again" card (nothing changes until the owner says so)."""
        if self._closed or self._state in (WAITS, RUNNING, UNDO_WAITS, GUIDED):
            return
        self._stop_dnd_reads()
        self._state, self._card, self._guided = FLIP, None, None
        self._ticks, self._ends, self._undo_ends, self._undo_ticks = set(), {}, {}, set()
        self._notice, self._finished_at, self._ended = "", 0.0, False
        self._count("flip")
        logger.info("Settings: Windows switched animations off again (flips=%d)", self._flips)
        self._announce(True)


__all__ = ["ASKING", "DONE", "FLIP", "GUIDED", "INFO", "OFF_LIMITS", "OPENED", "PARTIAL", "RUNNING", "SettingsUi", "UNDONE",
           "UNDO_WAITS", "WAITS", "ordinal"]
