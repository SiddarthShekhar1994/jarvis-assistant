"""The board on Home (the new look, part 5a; DESIGN-SPEC 2, 3.1, 3.5, 3.6 and 5): the controller that makes the board's
one view, feeds it from what Jarvis already makes, and forms and folds the desk (ui.ReadingView shows it).

``DeskController(host, factory=None)`` is made by look_ui.LookController while ``[look] board`` is on, and only then
(with it off Home is exactly as it was), and where a board can be (``can_have_board``). ``host`` is the app
(ui.AppController).

The board (board.view.BoardView, through ``factory(parent)``) is made once for the window's life, and started when the
first Ask starts (typed or voice) or the first group arrives, whichever comes first: never at the app's start, never on
its first paint (Chromium's first start holds the GUI thread for about a second). On a test platform (offscreen,
minimal) there is no board unless a factory is given (``can_have_board``): the web engine never starts inside a test
process. Its requests: ``go_approvals`` opens Approvals at that card (Ctrl+3's path) and does nothing else; part 5b's
ways (DESIGN-SPEC 3.5, 3.6), the app the source of truth (board.feed decides, the page shows it at once and gets a
frame's flags again when the app decided otherwise): pin (6 at most), close (the frame leaves CLOSE_S later unless
brought back; while its row has the pointer over it or the keyboard focus in it - the page's hold - it does not leave,
and its CLOSE_S starts again once the row has neither, as the page's own CLOSED_MS does), Clear (every unpinned frame
out of sight with Bring back for CLEAR_S, then gone; nothing left: the desk folds through
ReadingView.set_board_count), restore (that Bring back), show_new and reading (parking: a group that comes
while the owner reads the board - the pointer over it, the focus in it, a scroll or key in it within QUIET_S - parks
under the pill "New answer above · Show" and lands after QUIET_S quiet seconds or on Show; only then do older groups
fold), focus_out (Esc and F6 back to the ask bar or the conversation); F6 into the board (``focus_board``). Focus is
counted only. retry: a failed page picture's Try again (only a frame built with "retry": it failed for a passing
reason and was not tried again) - the app takes that same page again (``host.retry_picture``: the snapshotter's checks,
one try), the frame shows "Opening..." then the picture or the reason, with no button; when it can't be taken, the
frame is sent again with its words and no button.

Part 5c (DESIGN-SPEC 1, 3.4, 3.5, 7): ``cue`` (desk_cue.CueController: while Jarvis speaks, the frame the sentence names
is lit, every ring's glow halves, and the cue line runs to it; ``on_speech`` / ``on_muted`` from the app), ``big``
(desk_big.BigController: open big's two steps on the page's open request - Enter, a double click, its button), the
page's layout (the cue line's other end), a Clear with nothing pinned keeps the desk for its Bring back
(ReadingView.set_board_held), each frame's source key (``key``: the same thread, day, page or list; a later answer's
frame built from it is the same frame, "changed" when what it says differs), and the board's sounds through the look
controller (``look``): a frame lands (FRAME, by its place in its group: the first four), a group settles (SETTLED, once,
after its last frame), a changed light (CHANGED), open big and back (OPEN_BIG / CLOSE_BIG) - only while the desk is on
screen; SoundBoard's gate and LookController's quiet rules hold them otherwise.

What feeds it (board.feed.BoardFeed keeps the groups; board.frames builds the frames), one answer = one group (its time;
its topic: Ask's ``topic`` field, part 6, else the first frame's title):

- a LIVE step's picture of the answer's task once ready (``apply``: the app's LIVE feed hands every change here) - a
  mail thread Jarvis read, a web search, a page picture (also one that comes ready after the answer), a day plan's
  day - and the calendar Jarvis read when the answer is about the calendar (today's day, else the week);
- the answer (``on_ask_outcome``): a web research's answer with its sources, an answer made on this PC by the
  simpler model (its words under "On this PC" / "simpler model": local_llm), the cards that wait on Approvals - a Reply
  or Email as the mail it sends (a reply and the thread it answers are ONE frame: the mail as read with the reply's
  amber chip, whose go_approvals opens the reply's card), a calendar card's change on its day -, the to-dos the
  answer proposes or speaks of, and the follow-ups it speaks of;
- part 6: the answer's typed frames (``outcome.frames``: a table, a chart, a timeline, maths, as board.ask_frames
  checked them), each keyed by its kind and title; and an instant maths answer's working (``on_instant_answer``).

In a group a frame that waits on the owner comes first, then the order Jarvis speaks of them (board.feed.spoken_rank).
Limits: 24 frames and 8 groups (the oldest group without a pinned frame leaves whole). Frames last for the session,
except pins (board.pins, ``pins``: board_pins.json in the data folder): after every change of the board the pinned
frames board.pins may keep are saved (pin, unpin, a close or a rebuild of a pinned frame: written only when they
changed); when the board is made (on the canvas with the window, beside the conversation at the first Ask) they come
back pinned, in their order, in one group "Pinned" (its time: when it went up; no landing sounds). A pinned frame of
a kind that is never kept (mail, the calendar, a page picture, a web search's results, follow-ups, the canvas's "Now")
stays pinned for the session only. The desk forms with a group's first frame (ReadingView: the ring flies to the
column head, the view's geometry is set once, then ``desk: enter``); the first time in a session the empty Home's hint
is counted (prefs.note_board_hint; it stops after three).

Part 7: after every send that changed the board, the look controller's ``on_board_changed(feed)`` gives the second
screen the board as it is (its frames as the page has them; never the lit frame, a backdrop or open big).

The canvas (PLAN-canvas part 1; ``canvas``: canvas_ui.CanvasController, set by the look controller when Home is the
canvas): the board's view is Home itself and starts with the window, not at the first Ask (the canvas calls
``ensure_board``); the view is handed to the canvas as it is made (``on_board``: its black ground, the page's ``go``
requests, its ready and unavailable). No desk forms there: ReadingView's ``desk_shown()`` then says the board shows
frames on the canvas, and everything here that asks it works as before. Part 2: on the canvas a chart or a table that
carries a change also puts up its big-number frame (board.ask_frames.number_frame: built from the same checked data,
right after it); ``answer_group`` / ``answer_sources`` say what the task card needs; the canvas is told at once when
the board's count changed (the orb's form follows Clear view and its Bring back without waiting for its own timer).

Logs: ids, kinds, counts, durations and statuses only - never a frame's words, a turn's words or an address.
"""

from __future__ import annotations

import copy
import logging
import math
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from types import SimpleNamespace
from typing import Any

import shiboken6
from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication, QWidget

from . import go_links, holo, hud, next_up_time, persona, week_view
from . import live as live_events
from . import pictures, snapshots, todo_done, todo_notion, todo_rescan
from .board import answer_match, ask_frames
from .board import feed as feed_mod
from .board import frames as board_frames
from .board import pins as board_pins
from .board import protocol as board_protocol
from .board.feed import BoardFeed, ReadingWatch, spoken_rank
from .desk_big import BigController
from .desk_cue import CueController
from .followups import problem_words
from .text_prep import format_time

logger = logging.getLogger(__name__)

CHANGED_PASS_MS = 2500            # a resting frame kept current: its CHANGED tag goes this long after its light starts
ANSWERS_KEPT = 16                 # the answers whose late pictures may still join their group
HINT_SESSIONS = 3                 # empty Home's hint line until the owner has seen the board this many times
PINNED_TOPIC = "Pinned"           # the group the pins kept across a restart come back in

# What an answer is about, from the owner's words and Jarvis's (a calendar read is put up only for these; to-dos and
# follow-ups only when spoken of or proposed).
_CALENDAR_WORDS = re.compile(
    r"\b(?:calendar|schedule|agenda|meetings?|events?|appointments?|busy|free time|free|day look|my day|today|"
    r"tonight|this (?:morning|afternoon|evening|week)|tomorrow|next week|monday|tuesday|wednesday|thursday|friday|"
    r"saturday|sunday|check-in)\b", re.IGNORECASE)
_TODAY_WORDS = re.compile(r"\b(?:today|my day|this (?:morning|afternoon|evening)|tonight|right now|next meeting|"
                          r"rest of the day)\b", re.IGNORECASE)
_TODO_WORDS = re.compile(r"\b(?:to-?dos?|deadlines?|due|homework|assignments?|on my (?:list|plate)|my list|tasks?)\b",
                         re.IGNORECASE)
_FOLLOWUP_WORDS = re.compile(r"\b(?:follow[- ]?ups?|waiting on|waiting for (?:a )?(?:reply|answer)|owe|owed|"
                             r"haven't (?:heard|replied)|not replied|reply to)\b", re.IGNORECASE)
_KIND_WORDS = {
    "calendar": ("today", "tomorrow", "meeting", "meetings", "calendar", "schedule", "free", "event", "o'clock",
                 "first at", "check-in"),
    "mail_thread": ("mail", "email", "reply", "wrote", "sent", "message"),
    "mail_list": ("follow-up", "follow up", "waiting", "owe", "replied"),
    "todos": ("to-do", "todo", "due", "deadline", "list", "task"),
    "text": ("found", "search", "source", "according"),
    "picture": ("page", "picture", "site", "website"),
    "table": ("table", "rows", "lines", "columns"),                         # part 6's typed frames
    "chart": ("chart", "bars", "compare", "most", "least"),
    "timeline": ("timeline", "first", "then", "next", "due by"),
    "maths": ("works out", "comes to", "equals", "answer", "solve"),
}


def about_calendar(words: str) -> bool:
    return bool(_CALENDAR_WORDS.search(words or ""))


def about_today(words: str) -> bool:
    return bool(_TODAY_WORDS.search(words or ""))


def about_todos(words: str) -> bool:
    return bool(_TODO_WORDS.search(words or ""))


def about_followups(words: str) -> bool:
    return bool(_FOLLOWUP_WORDS.search(words or ""))


def picture_key(picture: Any, merge: str = "", plan: str = "") -> str:
    """A LIVE picture's source key (part 5c): the same mail thread (its merge key, "mail:work:t1"), the same page
    (its address), the same web search (its query) or the same day plan's picture; "" for none (never rebuilt across
    answers). A day picture has a key only in a day plan's answer (``plan``: the part it plans - "day", "morning" ...)
    and the key names what it is, never only its day: the day as Jarvis read it ("plan:Tue 17 Nov:read") or the blocks
    proposed for that part ("plan:Tue 17 Nov:blocks:morning"); any other day picture (a meeting brief's day on its own
    calendar) has none."""
    kind = getattr(picture, "kind", "")
    if kind == pictures.KIND_EMAIL:
        return merge
    if kind == pictures.KIND_PAGE:
        url = str(getattr(getattr(picture, "page", None), "url", "") or "")
        return f"page:{url}" if url else ""
    if kind == pictures.KIND_SEARCH:
        query = " ".join(str(getattr(getattr(picture, "search", None), "query", "") or "").split()).casefold()
        return f"{board_frames.SEARCH_KEY}{query}" if query else ""
    if kind == pictures.KIND_DAY:
        day = getattr(picture, "day", None)
        days = "|".join(str(item) for item in (getattr(day, "days", ()) or ()))
        if not days or not plan or getattr(day, "change", "") != pictures.CHANGE_PLAN:
            return ""
        proposed = any(getattr(block, "role", "") == pictures.ROLE_NEW for block in (getattr(day, "blocks", ()) or ()))
        return f"plan:{days}:blocks:{plan}" if proposed else f"plan:{days}:read"
    return ""


def default_factory(parent: QWidget) -> Any:
    """The board as the app makes it: board.view.BoardView (its web engine started through snapshot_engine)."""
    from .board import view

    return view.BoardView(parent)


def can_have_board(factory: Callable[[QWidget], Any] | None) -> bool:
    """A board can be made here: a factory was given (tests, probes, stills), or Qt is not on a test platform
    (offscreen, minimal) - the web engine never starts inside a test process, and there Home stays as it was."""
    if factory is not None:
        return True
    from . import snapshot_engine

    return not snapshot_engine.on_test_platform()


@dataclass
class _Item:
    """One picture of an answer's LIVE task: its source, the picture, its merge key and its place among the steps."""

    source: str
    picture: Any
    merge: str
    seq: int


@dataclass
class _Answer:
    key: int
    request: str
    when: str
    seen: dict[str, tuple[Any, ...]] = field(default_factory=dict)
    pending: dict[str, _Item] = field(default_factory=dict)
    week: Any = None
    done: bool = False
    say: str = ""
    plan: str = ""                  # a day plan's answer: the part it plans ("day", "morning" ...; its day pictures' key)
    topic: str = ""                 # part 6: Ask's topic, the group's header words ("" - its first frame's title)
    cited: int = 0                  # part 5B: the sources its research frame lists (the group's count never says fewer)

    def __repr__(self) -> str:      # ids and counts only
        return f"_Answer(key={self.key}, pending={len(self.pending)}, done={self.done})"


def _listed_tasks(todos: Any, deadlines: Any, notion: Any, now: Any) -> list[dict[str, Any]]:
    """The tasks a to-do frame shows, as {"text", "day"} (the day it is due, or None): what an answer's timeline of the same tasks is
    compared with (board.answer_match.mostly_listed)."""
    found: list[dict[str, Any]] = []
    for source, due_of in ((todos, lambda item: item.due()), (deadlines, lambda item: getattr(item, "due", None)),
                           (notion, lambda item: getattr(item, "due", None))):
        for item in source or ():
            try:
                due = due_of(item)
            except Exception:  # noqa: BLE001 - an odd line: no day
                due = None
            day = due.date() if isinstance(due, datetime) else due if isinstance(due, date) else None
            found.append({"text": str(getattr(item, "title", "") or ""), "day": day})
    return found


def _toast_outcomes(toast: Any, outcomes: list[Any]) -> None:
    """One toast for the blocks one Keep press asked for: the one block's own words (with its Undo), or how many were added, wait for
    the owner's OK or were not added. (``toast``: the desk's toast.)"""
    if len(outcomes) == 1:
        toast(outcomes[0].text, outcomes[0].undo)
        return
    added = [item for item in outcomes if item.ok and not item.waits]
    waits = [item for item in outcomes if item.ok and item.waits]
    parts = []
    if added:
        parts.append(f"Adding {len(added)} blocks to Google Calendar")
    if waits:
        parts.append(f"{len(waits)} waiting for your OK in Approvals")
    if len(added) + len(waits) < len(outcomes):
        parts.append(f"{len(outcomes) - len(added) - len(waits)} not added")
    toast(" · ".join(parts) if parts else outcomes[0].text)


def _todo_rows(message: dict[str, Any]) -> list[Any] | None:
    """The rows of a to-do frame the app sent: those the board shows and the "rest" open big adds; None for any other frame."""
    if message.get("kind") != "todos":
        return None
    body = message.get("body") or {}
    return [*(body.get("rows") or ()), *(body.get("rest") or ())]


class DeskController(QObject):
    """See the module doc."""

    # How long a closed frame and a Clear offer Bring back, and how much quiet lands a parked answer (seconds; a probe
    # may shorten them on the class before it makes the controller).
    CLOSE_S = feed_mod.CLOSE_S
    CLEAR_S = feed_mod.CLEAR_S
    QUIET_S = feed_mod.QUIET_S

    def __init__(self, host: Any, *, factory: Callable[[QWidget], Any] | None = None,
                 clock: Callable[[], float] = time.monotonic, look: Any = None) -> None:
        super().__init__(host if isinstance(host, QObject) else None)
        self.host = host
        self.look = look                    # look_ui.LookController: the board's sounds (part 5c)
        self.canvas: Any = None             # canvas_ui.CanvasController while Home is the canvas (PLAN-canvas part 1)
        self.reading = host.window.reading
        self.feed = BoardFeed(close_s=self.CLOSE_S, clear_s=self.CLEAR_S)
        self.go_links = go_links.GoLinks()  # a to-do row's Go token -> its link (the page never has a link)
        self.board: Any = None
        self._factory = factory or default_factory
        self._clock = clock
        self._landed: set[str] = set()      # frames whose landing was heard of (a page that restarts: no sound again)
        self._done: dict[str, set[str]] = {}    # group id -> its frames whose draw-in is done
        self._settled: set[str] = set()     # groups that settled (SETTLED once each)
        self.quiet_groups: set[str] = set()     # part 3B: groups whose frames land without a sound (the canvas's "Now")
        self._made = False                  # the factory ran (once: one board for the window's life)
        self._answers: dict[int, _Answer] = {}
        self._todo_listed: list[dict[str, Any]] = []       # the tasks the answer's to-do frame lists (part 7's guard)
        self._current = 0
        self._synthetic = 0
        self._formed = False                # the desk formed in this session (the hint counts once)
        self._followups_wanted: tuple[Any] | None = None   # a typed follow-ups question whose list is still being read
        self._followups_first = ""          # the side the last typed question asked about (its rows go first)
        self._readies = 0
        self._started_at = 0.0
        self._watch = ReadingWatch(self.QUIET_S)     # is the owner reading the board? (a new answer parks)
        self._due_timer = QTimer(self)      # the next closed frame (or Clear) whose Bring back is over
        self._due_timer.setSingleShot(True)
        self._due_timer.timeout.connect(self._on_due)
        self._land_timer = QTimer(self)     # a parked answer lands when the owner has been quiet QUIET_S
        self._land_timer.setSingleShot(True)
        self._land_timer.timeout.connect(self._schedule_landing)
        self._pass_timer = QTimer(self)     # canvas part 5A: a resting frame's CHANGED goes once its light has played
        self._pass_timer.setSingleShot(True)
        self._pass_timer.setInterval(CHANGED_PASS_MS)
        self._pass_timer.timeout.connect(lambda: self._send(self.feed.pass_changed()))
        self.counts: Counter[str] = Counter()
        self.first_frame_ms: list[int] = []     # answer -> its first frame sent, ms (measured, not assumed)
        data_dir = getattr(getattr(host, "config", None), "data_dir", None)
        self.pins = board_pins.PinStore(data_dir) if data_dir else None   # the pins kept across a restart
        self._pins_read = False             # board_pins.json was read (nothing is saved before that)
        self._pin_group = ""                # the group the kept pins came back in (no landing sounds)
        self._briefing_key = 0              # the briefing rundown's group: its answer key (0 none yet) ...
        self._briefing_ids: dict[str, str] = {}     # ... and its frames by source
        reading = self.reading
        reading.set_board_available(True)
        reading.set_board_hint(self._hints_left())
        reading.set_turn_frames(self._turn_frames)
        self.cue = CueController(self)      # part 5c: the lit frame and the cue line
        self.big = BigController(self)      # ... and open big
        reading.deskShown.connect(self._on_desk_shown)
        reading.boardTokenClicked.connect(self._on_token)
        reading.deskLayoutChanged.connect(self._sync_compact)
        reading.deskLayoutChanged.connect(self.big.on_layout)
        reading.boardFocusRequested.connect(self.focus_board)
        reading.tabChanged.connect(self._on_tab)
        feed = getattr(host, "_live_feed", None)
        if feed is not None:
            feed.attach(self)               # every LIVE change, on the GUI thread (apply)

    # ---- the board -----------------------------------------------------------------------------------------------

    def _hints_left(self) -> bool:
        store = self._prefs()
        try:
            return store is None or store.look.board_hints < HINT_SESSIONS
        except Exception:  # noqa: BLE001 - no prefs: the hint shows
            return True

    def _prefs(self) -> Any:
        try:
            return self.host._prefs_store()
        except Exception:  # noqa: BLE001
            return None

    def ensure_board(self) -> Any:
        """The board, made and started now if it was not (once for the window's life); None when it can't be."""
        if self._made:
            return self.board
        self._made = True
        try:
            view = self._factory(self.reading)
        except Exception as exc:  # noqa: BLE001 - the board never stops the app
            logger.warning("Board: not made (%s)", type(exc).__name__)
            view = None
        if view is None:
            self.reading.set_board_available(False)
            return None
        self.board = view
        view.ready.connect(self._on_ready)
        view.unavailable.connect(self._on_unavailable)
        view.approvalsRequested.connect(self._on_go_approvals)
        view.frameFocused.connect(lambda _frame_id: self._count_request("frameFocused"))
        view.openRequested.connect(self._on_open)
        view.layoutChanged.connect(self._on_layout)
        view.frameLanded.connect(self._on_landed)
        view.bigStep.connect(self.big.on_step)
        view.pinRequested.connect(self._on_pin)
        view.closeRequested.connect(self._on_close)
        view.bringBackRequested.connect(self._on_bring_back)
        hold = getattr(view, "holdRequested", None)
        if hold is not None:
            hold.connect(self._on_hold)
        briefing = getattr(view, "briefingRequested", None)
        if briefing is not None:
            briefing.connect(self._on_briefing_button)
        tick = getattr(view, "todoRequested", None)
        if tick is not None:
            tick.connect(self._on_todo_tick)
        go_item = getattr(view, "goItemRequested", None)
        if go_item is not None:
            go_item.connect(self._on_go_item)
        followup = getattr(view, "followupRequested", None)
        if followup is not None:
            followup.connect(self._on_followup_row)
        for name, handler in (("laterRequested", self._on_later), ("scheduleRequested", self._on_schedule),
                              ("keepBlockRequested", self._on_keep_block), ("nextUndoRequested", self._on_next_undo),
                              ("weekRequested", self._on_week), ("hackathonRequested", self._on_hackathon),
                              ("reviewRequested", self._on_review)):
            signal = getattr(view, name, None)
            if signal is not None:
                signal.connect(handler)
        setting = getattr(view, "settingRequested", None)
        if setting is not None:
            setting.connect(self._on_setting)
        code = getattr(view, "codeRequested", None)
        if code is not None:
            code.connect(self._on_code)
        meeting = getattr(view, "meetingRequested", None)
        if meeting is not None:
            meeting.connect(self._on_meeting)
        send_these = getattr(view, "sendTheseRequested", None)
        if send_these is not None:
            send_these.connect(self._on_send_these)
        retry = getattr(view, "retryRequested", None)
        if retry is not None:
            retry.connect(self._on_retry)
        view.clearRequested.connect(self._on_clear)
        view.restoreRequested.connect(self._on_restore)
        view.showNewRequested.connect(self._on_show_new)
        view.readingChanged.connect(self._on_reading)
        view.focusOutRequested.connect(self._on_focus_out)
        canvas = self.canvas
        if canvas is not None and shiboken6.isValid(canvas):
            try:
                canvas.on_board(view)            # the canvas: this view is Home itself
            except Exception as exc:  # noqa: BLE001 - the canvas never stops the board
                logger.warning("Canvas: the board was not taken (%s)", type(exc).__name__)
        self.reading.set_board_view(view)
        self._started_at = time.monotonic()
        view.start()
        logger.info("Board: made and starting")
        self._restore_pins()
        return view

    # ---- the pins kept across a restart (board.pins) ---------------------------------------------------------------

    def _restore_pins(self) -> None:
        """The pins board_pins.json holds, back on the board pinned, in their order, in one group "Pinned" (queued on
        the page until it is ready). Once only, when the board is made; nothing is saved before this ran."""
        store = self.pins
        if store is None or self._pins_read:
            return
        try:
            kept = store.load()
        except Exception as exc:  # noqa: BLE001 - the board never stops for its pins
            logger.warning("Board: the kept pins were not read (%s)", type(exc).__name__)
            kept = []
        self._pins_read = True
        if not kept:
            return
        self._synthetic -= 1
        key = self._synthetic
        when = format_time(self._now(), hour24=self._hour24())
        messages: list[dict[str, Any]] = []
        for index, pin in enumerate(kept[:board_protocol.MAX_PINS]):
            source = f"{pin.source}#{index}"
            frame_id = self.feed.frame_id(key, source, "", pin.key)
            messages += self.feed.put(key, source, [pin.message(frame_id)], when=when, topic=PINNED_TOPIC,
                                      approvals=pin.approvals, rank=float(index), key=pin.key, pinned=True)
        self._pin_group = self.feed.group_for(key)
        self._send(messages)
        self._sync_counts()
        logger.info("Board: %d kept pin(s) came back", self.feed.pinned())

    def _save_pins(self) -> None:
        """The pinned frames board.pins may keep, saved (written only when they changed)."""
        store = self.pins
        if store is None or not self._pins_read:
            return
        try:
            store.save(board_pins.kept(self.feed.pinned_view(), self.quiet_groups))
        except Exception as exc:  # noqa: BLE001 - a pin that is not kept never stops the board
            logger.warning("Board: the pins were not saved (%s)", type(exc).__name__)

    def _count_request(self, word: str) -> None:
        self.counts[f"request:{word}"] += 1      # counts only

    # ---- part 5c: the desk on screen, the cue line's layout, open big, the board's sounds --------------------------

    def on_screen(self) -> bool:
        """The desk is what the owner sees now: Home, the desk shown, the window up (not minimised)."""
        reading = self.reading
        if not reading.desk_shown() or reading.current_tab() != hud.TAB_JARVIS or not reading.isVisible():
            return False
        window = reading.window()
        return not (window is not None and window.isMinimized())

    def _look_call(self, name: str, *args: Any) -> None:
        """A look controller's hook (part 7: on_board_changed, the board as it is now to the second screen, which
        never sounds); never stops the board."""
        look = self.look
        if look is None or (isinstance(look, QObject) and not shiboken6.isValid(look)):
            return
        try:
            getattr(look, name)(*args)
        except Exception as exc:  # noqa: BLE001 - the second screen never stops the board
            logger.debug("Board: the look controller's %s failed (%s)", name, type(exc).__name__)

    def sound(self, name: str, *args: Any) -> None:
        """One of the look controller's board sounds (its gate and SoundBoard's decide); never stops the board."""
        look = self.look
        if look is None or (isinstance(look, QObject) and not shiboken6.isValid(look)):
            return
        try:
            getattr(look, name)(*args)
        except Exception as exc:  # noqa: BLE001 - a sound never stops the board
            logger.debug("Board: a sound failed (%s)", type(exc).__name__)

    def on_speech(self, text: str) -> None:
        """An utterance of Jarvis's started ("": he is done, stopped or muted): the lit frame and the cue line."""
        self.cue.on_speech(text)

    def on_muted(self) -> None:
        self.cue.on_muted()

    def _on_layout(self, layout: Any) -> None:
        self._count_request("layoutChanged")
        self.cue.on_layout(layout)

    def _on_open(self, frame_id: str) -> None:
        self._count_request("openRequested")
        if self._open_doc(frame_id):
            return
        self.big.open(frame_id)

    def _open_doc(self, frame_id: str) -> bool:
        """Build plan item 5: a document's or sheet's frame opens the item itself (docs_ui: on the canvas the pane over
        the frames' area, else the Documents screen), never open big."""
        key = self.feed.key_of(frame_id)
        kind, _sep, item_id = key.partition(":")
        docs = getattr(self.host, "docs", None)
        if kind not in ("doc", "sheet") or not item_id or docs is None:
            return False
        try:
            docs.open(item_id, wide=True)
        except Exception as exc:  # noqa: BLE001 - the frame stays as it is
            logger.info("Board: a document's frame did not open (%s)", type(exc).__name__)
        return True

    def _on_tab(self, index: int) -> None:
        if index != hud.TAB_JARVIS:
            self.big.end_now()                   # another screen: the Dock and the header are never left dim
            self.cue.clear()

    def _on_landed(self, frame_id: str, step: str) -> None:
        """A frame drew in on the page: its outline complete (FRAME, the first four of its group, by its place), then
        its draw-in done (SETTLED once its group's last frame is done, groups of two or more). A frame heard of before
        (a page that came back after its renderer stopped) never sounds again."""
        self._count_request(f"landed:{step}")
        group = self.feed.group_of(frame_id)
        if not group or group in self.quiet_groups or group == self._pin_group:
            return
        if step == "outline":
            if frame_id in self._landed:
                return
            self._landed.add(frame_id)
            order = self.feed.group_order(group)
            place = order.index(frame_id) if frame_id in order else -1
            if 0 <= place < 4 and self.on_screen():
                self.sound("on_frame_landed", place)
            return
        self._landed.add(frame_id)
        done = self._done.setdefault(group, set())
        done.add(frame_id)
        members = [member for member in self.feed.group_order(group)
                   if not self.feed.flags(member).get("closed") and not self.feed.flags(member).get("cleared")]
        if group in self._settled or len(members) < 2 or not all(member in done for member in members):
            return
        self._settled.add(group)
        if self.on_screen():
            self.sound("on_group_settled")

    # ---- the owner's own ways (part 5b, DESIGN-SPEC 3.5): the feed decides, the page gets what differs -------------

    def _on_pin(self, frame_id: str, on: bool) -> None:
        self._count_request("pinRequested")
        before = self.feed.counts()["pins_refused"]
        self._send(self.feed.pin(frame_id, on))
        if self.feed.counts()["pins_refused"] > before:
            logger.info("Board: a pin was refused (%d pinned at most)", board_protocol.MAX_PINS)

    def _on_close(self, frame_id: str) -> None:
        self._count_request("closeRequested")
        self._send(self.feed.close(frame_id, self._clock()))
        self._schedule_due()

    def _on_bring_back(self, frame_id: str) -> None:
        self._count_request("bringBackRequested")
        self._send(self.feed.bring_back(frame_id))
        self._schedule_due()

    def _on_hold(self, frame_id: str, on: bool) -> None:
        """A closed frame's row has the pointer or the keyboard focus (it does not leave), or has neither any more (it
        leaves CLOSE_S from now, as the page offers its Bring back CLOSED_MS again)."""
        self._count_request("holdRequested")
        self._send(self.feed.hold(frame_id, on, self._clock()))
        self._schedule_due()

    def _release_holds(self) -> None:
        """The page can no longer say the owner left a closed row (it came up again, fell back, or the desk folded):
        every held closed frame leaves CLOSE_S from now."""
        self.feed.release_holds(self._clock())
        self._schedule_due()

    def _on_clear(self) -> None:
        """The bar's Clear: every unpinned frame out of sight (Bring back for CLEAR_S); nothing left, the desk folds."""
        self._count_request("clearRequested")
        messages = self.feed.clear_unpinned(self._clock())
        self._send(messages)
        self._schedule_due()
        logger.info("Board: cleared (%d frame(s) kept)", self.feed.frames())

    def _on_restore(self) -> None:
        self._count_request("restoreRequested")
        self._send(self.feed.restore())
        self._schedule_due()

    def _schedule_due(self) -> None:
        """The timer for the next closed frame (or Clear) whose Bring back is over."""
        at = self.feed.next_due()
        if at is None:
            self._due_timer.stop()
            return
        self._due_timer.start(max(0, math.ceil((at - self._clock()) * 1000)) + 5)

    def _on_due(self) -> None:
        self._send(self.feed.due(self._clock()))
        self._schedule_due()

    # ---- parking: a new answer waits while the owner reads the board (DESIGN-SPEC 3.5 "Reading is safe") ----------

    def _reading_now(self) -> bool:
        """The owner reads the board: the desk shows (Home, unfolded, the window not minimised) and the page says the
        pointer is over it, the focus in it, or there was a scroll or a key in it within QUIET_S. Never while the
        page is not up (it fell back to the read-only tiles, or it loads again after its renderer stopped): only a page
        that is up reports that the owner left it (the final review's resilience 1)."""
        reading = self.reading
        board = self.board
        if board is None or not shiboken6.isValid(board) or not board.is_ready():
            return False
        if not reading.desk_shown() or not reading.isVisible():
            return False
        window = reading.window()
        if window is not None and window.isMinimized():
            return False
        return self._watch.reading(self._clock())

    def _on_reading(self, pointer: bool, focus: bool) -> None:
        self._watch.note(pointer, focus, self._clock())
        self._schedule_landing()

    def _schedule_landing(self) -> None:
        """A parked answer lands as soon as the owner is no longer reading (after QUIET_S quiet seconds)."""
        if not self.feed.parked_groups():
            self._land_timer.stop()
            return
        if not self._reading_now():
            self._land()
            return
        at = self._watch.quiet_at(self._clock())
        if at is None:
            self._land_timer.stop()              # the pointer or the focus is there: its leaving says so
            return
        self._land_timer.start(max(0, math.ceil((at - self._clock()) * 1000)) + 5)

    def _land(self) -> None:
        self._land_timer.stop()
        messages = self.feed.land()
        if messages:
            logger.info("Board: a parked answer landed")
            self._send(messages)

    def _on_show_new(self) -> None:
        """The pill's Show (or a parked answer's dashed entry): it lands now."""
        self._count_request("showNewRequested")
        self._land()

    # ---- the keyboard (DESIGN-SPEC 3.6): F6 into the board, Esc and F6 out of it ------------------------------------

    def focus_board(self, part: str) -> None:
        """F6's cycle reached the board (ReadingView.boardFocusRequested): the page takes it, or - no page to (it can't
        start, not ready yet) - the next part of the cycle does."""
        board = self.board
        if board is not None and shiboken6.isValid(board) and board.focus_part(part):
            self.counts[f"focus:{part}"] += 1
            return
        if part in ("board", "next"):
            self.reading.focus_ask_bar()
        else:
            self.reading.focus_conversation()

    def _on_focus_out(self, to: str) -> None:
        """Esc in the board (the ask bar), or F6 past its strip (the ask bar) or back before its frames (the
        conversation)."""
        self._count_request("focusOutRequested")
        if to == "conversation":
            self.reading.focus_conversation()
        else:
            self.reading.focus_ask_bar()

    def _on_ready(self) -> None:
        self._readies += 1
        if self._readies == 1:
            logger.info("Board: ready %d ms after it started", int((time.monotonic() - self._started_at) * 1000))
            return
        # The page came back after its renderer stopped: it holds nothing - the board as it is, again (open big ends
        # at once: the page lost it; the lit frame is sent again with the cue). Part 5c fixes, round 2: a big frame that
        # had the keyboard gives it to the board (its frame in view), never to the new page's <body>.
        keys_here = bool(self.big.state()) and self._keys_in_board()
        self.big.end_now()
        self.cue.reset_page()
        self._watch.reset()                      # the old page's last "reading" report ended with it
        self._release_holds()                    # ... and its holds of closed rows (the new page starts CLOSED_MS)
        self._send(self.feed.resend())
        if self.reading.desk_shown():
            self._send([{"type": "desk", "state": "enter"}])
        if keys_here:
            self.focus_board("board")
        self._schedule_landing()                 # what parked meanwhile lands (nobody reads the new page yet)

    def _keys_in_board(self) -> bool:
        """The window's keyboard focus is in the board's view."""
        board = self.board
        focus = QApplication.focusWidget()
        return board is not None and shiboken6.isValid(board) and focus is not None \
            and (focus is board or board.isAncestorOf(focus))

    def _on_unavailable(self, reason: str) -> None:
        self.counts[f"fallback:{reason}"] += 1
        self.big.end_now()
        self.cue.clear()
        self._watch.reset()                      # the dead page can never say the owner left it
        self._release_holds()                    # ... nor a closed row
        logger.info("Board: read-only tiles in its place (%s)", reason)
        self._land()                             # a parked answer shows as read-only tiles

    def _send(self, messages: list[dict[str, Any]]) -> None:
        board = self.board
        if board is None or not shiboken6.isValid(board):
            return
        for message in messages:
            if board.apply(message):
                self.counts[f"sent:{message.get('type', '')}"] += 1
            else:
                self.counts["refused"] += 1
        if not messages or any(message.get("type") not in ("lit", "backdrop", "big", "focus_part", "motion")
                               for message in messages):
            self._sync_counts()                  # (also when the feed changed and the page has it already)
            self._after_board_change()

    def _after_board_change(self) -> None:
        """The board changed: the changed light's sound, the lit frame matched again, a big frame that left goes."""
        changed = self.feed.take_changed()
        if changed and holo.motion_level() == holo.MOTION_LIVELY and self.on_screen():
            self.sound("on_frame_changed")       # the page runs its one light (calm: the badge only, no light)
        if changed:
            logger.info("Board: %d frame(s) changed", len(changed))
        if self.feed.passing() and not self._pass_timer.isActive():
            self._pass_timer.start()             # a resting frame's light plays (quietly), then its tag goes
        self.cue.refresh()
        self.big.check()
        self._save_pins()                        # the pins kept across a restart, as they are now
        self._look_call("on_board_changed", self.feed)    # part 7: the board as it is now, to the second screen

    def _sync_counts(self) -> None:
        # A Clear's Bring back keeps the desk (part 5c) even with nothing left: held before the count when it starts, so
        # the count's 0 never folds it while the row is offered, and let go only after the count when it ends (Bring
        # back, or a new answer making room), so the desk never folds and forms again between the two.
        clearing = self.feed.clearing()
        if clearing:
            self.reading.set_board_held(True)
        self.reading.set_board_count(self.feed.frames())
        if not clearing:
            self.reading.set_board_held(False)
        self.reading.refresh_turn_frames()
        canvas = self.canvas
        if canvas is not None and shiboken6.isValid(canvas):
            canvas.sync()                        # the canvas: the orb's form follows the frames at once

    def _turn_frames(self, entry_id: int) -> int:
        return self.feed.turn_frames(entry_id)[1]

    # ---- the desk ------------------------------------------------------------------------------------------------

    def _on_desk_shown(self, shown: bool) -> None:
        """The desk formed (``desk: enter``: the board's fade and slide; the bar again) or folded (``leave``)."""
        if shown:
            self._sync_compact()
            board = self.board
            if board is not None and shiboken6.isValid(board):
                from . import holo

                board.set_motion(holo.motion_level())   # [ui] motion and reduced motion, as they are now
            self._send(self.feed.bar_again() + [{"type": "desk", "state": "enter"}])
            if not self._formed:
                self._formed = True             # seen once more this session: empty Home's hint counts it
                store = self._prefs()
                if store is not None:
                    try:
                        store.note_board_hint()
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("Board: the hint count was not saved (%s)", type(exc).__name__)
                self.reading.set_board_hint(self._hints_left())
        else:
            self.big.end_now()                  # part 5c: open big ends at once, the Dock and the header undimmed
            self.cue.clear()
            self._watch.reset()                 # out of sight: nobody reads it (a parked answer lands)
            self._release_holds()               # ... nor holds a closed row
            self._send([{"type": "desk", "state": "leave"}])
            self._land()

    def _sync_compact(self) -> None:
        self._send(self.feed.set_compact(self.reading.desk_compact()))

    def _on_token(self, entry_id: int) -> None:
        """A turn's "4 frames on the board": the board (back on Home if folded) scrolls to that group."""
        group, count = self.feed.turn_frames(entry_id)
        if not group or not count:
            return
        if not self.reading.desk_shown():
            self.reading.show_board(False)
        if self.feed.is_parked(group):
            self._land()                        # the owner asked for it: it lands, then the board goes to it
        self._send([{"type": "reveal", "group": group}])

    def _on_go_approvals(self, frame_id: str) -> None:
        """The amber chip's go_approvals: Approvals at that card (Ctrl+3's path); nothing else. A document's or sheet's
        chip ("2 changes wait on you") opens the item where its changes wait (they are kept only by Keep there)."""
        if self._open_doc(frame_id):
            self.counts["go_approvals"] += 1
            return
        action_id = self.feed.approvals_for(frame_id)
        self.counts["go_approvals"] += 1
        self.reading.open_card(action_id)

    def _on_todo_tick(self, frame_id: str, key: str, done: bool) -> None:
        """The box of a to-do row (board.protocol's "todo" request, checked): only a row this frame has - the frame is a
        to-do frame and the key one of its open or done rows (never a WAITS row) - goes to the app (host.on_todo_tick),
        which looks the key up in its own to-do cards and deadlines. Counted by word only."""
        message = self.feed.frame_message(frame_id) or {}
        rows = _todo_rows(message)
        row = next((item for item in rows or () if isinstance(item, dict) and item.get("key") == key), None)
        if not key or row is None or row.get("state") not in ("open", "done"):
            self._todo_refused(frame_id, key)
            return
        handler = getattr(self.host, "on_todo_tick", None)
        taken = handler(key, done) if callable(handler) else None
        if taken is False:                       # (a host that says nothing took it, as before)
            self._todo_refused(frame_id, key)
            return
        self.counts["todo:ticked" if done else "todo:unticked"] += 1

    def _on_go_item(self, frame_id: str, token: str) -> None:
        """The Go of a to-do row (board.protocol's "go_item" request, checked): only a row this frame has - the frame is a
        to-do frame and one of its rows carries the token - is looked up in this controller's own table of links
        (go_links.GoLinks); the link it holds opens in the owner's browser through the rundown's public-https-only path
        (rundown_ui.open_link). A token that is unknown, expired or not on the frame does nothing (a DEBUG line, no word
        of the row or the link). Counted by word only."""
        message = self.feed.frame_message(frame_id) or {}
        body = message.get("body") or {}
        rows = _todo_rows(message)
        if message.get("kind") == "calendar":          # the Today strip's events: each has its own Google Calendar page
            rows = (body.get("strip") or {}).get("events") if isinstance(body.get("strip"), dict) else None
        if message.get("kind") in answer_match.KINDS:  # an answer's table or timeline: the marks of its NEXT UP items
            rows = body.get("marks")
        shown = any(isinstance(item, dict) and item.get("go") == token for item in rows or ())
        if message.get("kind") == "hackathons":        # a card's Apply or Details: the frame's own tokens, nothing else
            shown = any(isinstance(item, dict) and token in (item.get("apply"), item.get("details"))
                        for item in body.get("rows") or ())
        if message.get("kind") == "review":            # a slipped row's Go: the frame's own tokens, nothing else
            slipped = body.get("slipped") if isinstance(body.get("slipped"), dict) else {}
            shown = any(isinstance(item, dict) and item.get("go") == token for item in slipped.get("rows") or ())
        week = getattr(self.host, "week_ui", None)
        if not shown and frame_id == week_view.FRAME_ID and week is not None:     # the CALENDAR screen: an event's or a chip's Go
            shown = bool(week.shows(token))
        link = self.go_links.resolve(token) if shown else ""
        opener = getattr(getattr(self.host, "rundown", None), "open_link", None)
        if not link or not callable(opener):
            self.counts["go_item:none"] += 1
            logger.debug("Board: a Go press did nothing (%s)", "no link" if not link else "no browser path")
            return
        opened = go_links.open_with(link, opener)
        self.counts["go_item:opened" if opened else "go_item:refused"] += 1

    def _on_followup_row(self, frame_id: str, ref: str) -> None:
        """A press on a row of the FOLLOW-UPS frame (board.protocol's "followup" request, checked): only a row this frame
        has - the frame is a mail list and one of its rows carries the ref - goes to the app (host.on_board_followup),
        which looks it up in its own follow-ups and shows that row's menu. Counted by word only."""
        message = self.feed.frame_message(frame_id) or {}
        rows = (message.get("body") or {}).get("rows") if message.get("kind") == "mail_list" else None
        handler = getattr(self.host, "on_board_followup", None)
        if not ref or not callable(handler) or not any(isinstance(item, dict) and item.get("ref") == ref
                                                        for item in rows or ()):
            self.counts["followup:refused"] += 1
            return
        self.counts["followup:asked"] += 1
        handler(ref)

    def _next_up_row(self, frame_id: str, ref: str) -> dict[str, Any] | None:
        """The open row of a NEXT UP frame the app sent that has ``ref`` (what a Later or Schedule press may be about); None for any
        other frame or row."""
        message = self.feed.frame_message(frame_id) or {}
        if message.get("kind") in answer_match.KINDS:     # an answer's table or timeline: a mark is the NEXT UP row it names
            return self._marked_row(message, ref)
        if message.get("kind") == "review":               # the weekly review's slipped rows (Schedule on one; Carry is its own request)
            slipped = (message.get("body") or {}).get("slipped")
            return next((item for item in (slipped or {}).get("rows") or () if isinstance(item, dict) and item.get("ref") == ref
                         and item.get("text") and "later" not in item), None)
        if message.get("kind") != "todos" or message.get("title") != board_protocol.NEXT_UP_TITLE:
            return None
        rows = _todo_rows(message)
        return next((item for item in rows or () if isinstance(item, dict) and item.get("ref") == ref
                     and item.get("state") == "open" and item.get("text")), None)

    def _marked_row(self, message: dict[str, Any], ref: str) -> dict[str, Any] | None:
        """The row an answer's mark with ``ref`` stands for: the mark's own go and free times (what the app sent in that frame), the
        title and summary of the open NEXT UP row that has the ref NOW (the app's own table); None when the frame has no such mark or
        that row is not an open NEXT UP row any more (put off, done, gone)."""
        marks = (message.get("body") or {}).get("marks")
        mark = next((item for item in marks or () if isinstance(item, dict) and item.get("ref") == ref), None)
        row = next((item for item in self.next_up_rows() if item.get("ref") == ref), None)
        if mark is None or row is None:
            return None
        return {"ref": ref, "state": "open", "text": row["text"], "summary": row.get("summary", ""),
                "go": mark.get("go", ""), "slots": mark.get("slots") or []}

    def _hack_card(self, frame_id: str, ref: str) -> dict[str, Any] | None:
        """The card of a Hackathons frame the app sent that has ``ref`` (what a Later or Not for me press may be about); None for any
        other frame or ref."""
        message = self.feed.frame_message(frame_id) or {}
        if message.get("kind") != "hackathons":
            return None
        rows = (message.get("body") or {}).get("rows")
        return next((item for item in rows or () if isinstance(item, dict) and item.get("ref") == ref), None)

    def _on_hackathon(self, frame_id: str, ref: str, key: str) -> None:
        """A press on a card of the Hackathons frame (board.protocol's "hackathon" request, checked: a frame the app sent as that frame,
        one of its refs, the key "skip"): Not for me. The app's hackathons controller looks the ref up in its own table of the sheet's
        rows and sets that row's Status to Skipped through the Documents' own cell edit - on this click only - and the toast says so with
        its Undo. The page names a ref, never a link or a place in the sheet. Counted by word only."""
        controller = getattr(self.host, "hackathons", None)
        if self._hack_card(frame_id, ref) is None or controller is None or key != "skip":
            self.counts["hackathon:refused"] += 1
            return
        outcome = controller.skip(ref, self._now().date())
        self.counts["hackathon:taken" if outcome.ok else "hackathon:refused"] += 1
        self.toast(outcome.text, outcome.undo)
        self._refresh_now()

    def _on_later(self, frame_id: str, ref: str, when: str, at: str) -> None:
        """The Later of a NEXT UP row (board.protocol's "later" request, checked): only an open row this frame has goes to the app's
        next_up controller, which hides it until that time (a file on this PC; Notion is never written) and says so in a toast
        with its Undo. Counted by word only."""
        controller = getattr(self.host, "next_up", None)
        review = (self.feed.frame_message(frame_id) or {}).get("kind") == "review"   # (a review's rows have Carry, never this Later)
        row = None if review else self._next_up_row(frame_id, ref) or self._hack_card(frame_id, ref)    # (a Hackathons card's Later is the same Later)
        moment = next_up_time.parse_moment(at) if at else None
        if row is None or controller is None or (at and moment is None) or bool(when) == bool(at):
            self.counts["later:refused"] += 1
            return
        self._next_up_done("later", controller.later(ref, word=when, at=moment))

    def _on_schedule(self, frame_id: str, ref: str, slot: int, at: str) -> None:
        """The Schedule of a NEXT UP row (board.protocol's "schedule" request, checked): an open row this frame has, and either the
        slot of that row it was sent (its time is read from the frame the app sent, never from the page) or a picker time. The
        app's next_up controller asks for the Google Calendar block through its own cards (every rule of theirs holds); the row's
        title and its Go link (the app's own table: the page never has it) are the event's title and notes."""
        controller = getattr(self.host, "next_up", None)
        row = self._next_up_row(frame_id, ref)
        if row is None or controller is None:
            self.counts["schedule:refused"] += 1
            return
        slots = row.get("slots") or []
        if slot >= 0:
            start = next_up_time.parse_moment(slots[slot]["at"]) if slot < len(slots) else None
        else:
            start = next_up_time.parse_moment(at)
        if start is None or (slot >= 0) == bool(at):
            self.counts["schedule:refused"] += 1
            return
        title = str(row.get("text") or "")
        link = self.go_links.resolve(row.get("go", "")) if row.get("go") else ""
        minutes = next_up_time.block_minutes(title, row.get("summary", ""))
        self._next_up_done("schedule", controller.schedule(ref, title, link, start, minutes, offered=slot >= 0))

    def _on_keep_block(self, frame_id: str, refs: list[str]) -> None:
        """Keep (or Keep both) on the Today strip (board.protocol's "keep_block" request, checked): each ref must be a block the day
        frame the app sent suggests, and the app's own table of what it last suggested (canvas_now's ``suggestion``) must say the same
        time for it - the page sends neither a time nor a title nor a link. Each goes through the app's next_up controller exactly as
        a Schedule press on an offered slot does (a free time, checked again against the calendar as it is now; its own cards, rules
        and 10-minute Undo; the row gets its mark), and one toast says what came of them. Counted by word only."""
        controller = getattr(self.host, "next_up", None)
        now = getattr(getattr(self, "canvas", None), "now", None)
        message = self.feed.frame_message(frame_id) or {}
        strip = (message.get("body") or {}).get("strip") if message.get("kind") == "calendar" else None
        blocks = {block.get("ref"): block for block in (strip or {}).get("blocks") or ()
                  if isinstance(block, dict) and block.get("state") == "suggest"}
        outcomes: list[Any] = []
        for ref in refs:
            block = blocks.get(ref)
            made = now.suggestion(ref) if now is not None and block is not None else None
            if controller is None or made is None or made.start.isoformat(timespec="minutes") != block.get("at"):
                self.counts["keep_block:refused"] += 1
                continue
            outcomes.append(controller.schedule(ref, made.title, made.link, made.start, made.minutes, offered=True))
        if not outcomes:
            self._refresh_now()
            return
        for outcome in outcomes:
            self.counts["keep_block:taken" if outcome.ok else "keep_block:refused"] += 1
        _toast_outcomes(self.toast, outcomes)
        self._refresh_now()

    def _on_week(self, frame_id: str, key: str, refs: list[str]) -> None:
        """A press on the CALENDAR screen (board.protocol's "week" request, checked: a "week" frame the app sent, and for a Keep refs of
        blocks that frame suggests): its way back, or each block asked for exactly as a Keep on the Today strip does (the app's week_ui
        holds what it suggested and asks the next_up controller: a free time, checked again; its own cards, rules and 10-minute Undo; the
        row gets its mark). One toast says what came of them. Counted by word only."""
        week = getattr(self.host, "week_ui", None)
        if week is None or frame_id != week_view.FRAME_ID:
            self.counts["week:refused"] += 1
            return
        if key == "close":
            week.close()
            self.counts["week:close"] += 1
            return
        outcomes = week.keep(refs)
        if not outcomes:
            self.counts["week:refused"] += 1
            return
        for outcome in outcomes:
            self.counts["week:taken" if outcome.ok else "week:refused"] += 1
        _toast_outcomes(self.toast, outcomes)
        self._refresh_now()

    def _on_review(self, frame_id: str, key: str, ref: str, refs: list[str]) -> None:
        """A press on the weekly review frame (board.protocol's "review" request, checked: a review frame the app sent; Carry names one of
        its slipped rows, Keep blocks it offered). The page names refs only: the app holds the review (``host.weekly_review_shown``)
        and does the rest - Carry (and Carry all): the same Later as NEXT UP's, to the first Monday 9 AM, one toast and one Undo; Keep:
        WeekController.keep for the blocks the review suggested (a free time, checked again; the app's own cards, rules and 10-minute
        Undo); Open next week: the CALENDAR screen from next Monday. Never ticks a to-do and never writes Notion. Counted by word only."""
        review = getattr(self.host, "weekly_review_shown", None)
        message = self.feed.frame_message(frame_id) or {}
        if review is None or message.get("kind") != "review":
            self.counts["review:refused"] += 1
            return
        if key in ("carry", "carry_all"):
            controller = getattr(self.host, "next_up", None)
            if key == "carry":
                targets = [ref] if self._review_row(message, ref) is not None else []
            else:
                targets = [item.ref for item in review.slipped if board_protocol.is_todo_key(item.ref)]
            outcome = controller.carry(targets) if controller is not None and targets else None
            if outcome is None:
                self.counts["review:refused"] += 1
                return
            self.counts["review:carried" if outcome.ok else "review:refused"] += 1
            self.toast(outcome.text, outcome.undo)
            self._refresh_now()
        elif key == "keep":
            week = getattr(self.host, "week_ui", None)
            outcomes = week.keep(list(refs), suggestions=list(review.suggested)) if week is not None else []
            if not outcomes:
                self.counts["review:refused"] += 1
                return
            for outcome in outcomes:
                self.counts["review:kept" if outcome.ok else "review:refused"] += 1
            _toast_outcomes(self.toast, outcomes)
            self._refresh_now()
        elif key == "open_week":
            week = getattr(self.host, "week_ui", None)
            opened = week is not None and bool(week.go_calendar(review.next_start))
            self.counts["review:opened" if opened else "review:refused"] += 1
        else:
            self.counts["review:refused"] += 1

    @staticmethod
    def _review_row(message: dict[str, Any], ref: str) -> dict[str, Any] | None:
        """The slipped row of a review frame the app sent that has ``ref`` and is not carried; None for any other."""
        slipped = (message.get("body") or {}).get("slipped")
        return next((item for item in (slipped or {}).get("rows") or () if isinstance(item, dict) and item.get("ref") == ref
                     and "later" not in item), None)

    def _on_next_undo(self, token: str) -> None:
        """The toast's Undo (board.protocol's "next_undo" request, checked): the app's next_up controller brings a row back or
        runs the card's own Undo, only for a token it gave. Counted by word only."""
        controller = getattr(self.host, "next_up", None)
        taken = controller is not None and bool(controller.undo(token))
        if not taken:                                  # (a Not for me's Undo: the hackathons controller gave that token)
            hacks = getattr(self.host, "hackathons", None)
            taken = hacks is not None and bool(hacks.undo(token))
        self.counts["next_undo:taken" if taken else "next_undo:refused"] += 1
        if taken:
            self._refresh_now()

    def week_rows(self) -> list[Any]:
        """The open NEXT UP rows now (week_view.Due: due chips and suggestions of the CALENDAR screen); [] while the Now group is not
        there."""
        now = getattr(getattr(self, "canvas", None), "now", None)
        return list(now.week_rows()) if now is not None else []

    def next_up_rows(self) -> list[dict[str, Any]]:
        """The open NEXT UP rows now ({"ref", "text", "summary", "link"}) for typed or said Later and Schedule (app.next_up.say); []
        while the Now group is not there."""
        now = getattr(getattr(self, "canvas", None), "now", None)
        return list(now.next_up_rows()) if now is not None else []

    def _next_up_done(self, word: str, outcome: Any) -> None:
        self.counts[f"{word}:taken" if outcome.ok else f"{word}:refused"] += 1
        self.toast(outcome.text, outcome.undo)
        self._refresh_now()

    def toast(self, text: str, undo: str = "") -> None:
        """The app's one line to the page about a Later or Schedule press (the board's "toast" message); ``undo`` is the token of
        its Undo ("" none). Never raises."""
        words = board_frames.clean(" ".join(str(text or "").split()), board_protocol.TITLE_CAP)
        if words:
            self._send([{"type": "toast", "text": words, "undo": undo if board_protocol.NEXT_UNDO_RE.fullmatch(undo or "") else ""}])

    def _refresh_now(self) -> None:
        """The Now group is drawn again at once (the row that left or came, its mark), not at its next sync."""
        try:
            now = getattr(getattr(self, "canvas", None), "now", None)
            if now is not None:
                now.refresh()
        except Exception as exc:  # noqa: BLE001 - the next sync does it
            logger.debug("Board: the Now group was not refreshed (%s)", type(exc).__name__)

    def _on_setting(self, frame_id: str, key: str, on: bool) -> None:
        """A press on the settings card (board.protocol's "setting" request, checked): only a frame this board holds as a
        "settings" frame goes to the app (host.on_setting: settings_ui), which looks the key up in its own card and takes
        it only when that card can take it now. Counted by word only; nothing of the card's words is kept."""
        message = self.feed.frame_message(frame_id) or {}
        handler = getattr(self.host, "on_setting", None)
        mine = message.get("kind") == "settings"
        taken = mine and callable(handler) and bool(handler(key, bool(on)))
        self.counts["setting:taken" if taken else "setting:refused"] += 1
        if not taken:                            # (one line by kind: where a press that did nothing stopped)
            logger.info("Board: a settings press was not taken (%s)", "app" if mine else "not_settings")

    def _on_code(self, frame_id: str, key: str, ask: str) -> None:
        """A press on the CODE screen (board.protocol's "code" request: the frame is one the app sent, the key a word of
        CODE_ACTS or a pick): it goes to the app (host.on_code: coder_ui), which looks the key up in its own state and takes
        it only when it can now (a press on a card that has been answered since does nothing). Counted by word only."""
        handler = getattr(self.host, "on_code", None)
        taken = callable(handler) and bool(handler(frame_id, key, ask))
        self.counts["code:taken" if taken else "code:refused"] += 1

    def _on_meeting(self, frame_id: str, key: str, card: str, why: str = "") -> None:
        """A press on the MEETING screen (board.protocol's "meeting" request: the frame is one the app sent, the key a
        button's word, a card's key with a card the frame names, or "open:<meeting>" of a row it lists): it goes to the app
        (host.on_meeting: meeting_live_ui), which takes it only when it can now. ``why``: the owner's optional reason with a
        Not this (the app keeps it as the Approvals card's own "Why?" field does, only when the press was taken). Counted by
        word only; voice never gets here."""
        handler = getattr(self.host, "on_meeting", None)
        taken = callable(handler) and bool(handler(frame_id, key, card, why) if why else handler(frame_id, key, card))
        self.counts["meeting:taken" if taken else "meeting:refused"] += 1

    def _on_send_these(self, frame_id: str) -> None:
        """The "Send these N" button of the "waits for your OK" frame (board.protocol's "send_these" request, checked: the
        frame is one the app sent). Only an approvals frame that offers it (its body's "send") goes on: the app's own
        ``request_send_all`` - the very click of the Approvals screen's button - runs with that N, and starts nothing when the
        group of ready sends is not exactly N now (a stale press). The owner's click only: never voice, Ask or a timer.
        Counted by word only."""
        message = self.feed.frame_message(frame_id) or {}
        body = message.get("body") if message.get("kind") == "approvals" else None
        shown = body.get("send") if isinstance(body, dict) else None
        handler = getattr(self.host, "request_send_all", None)
        if type(shown) is not int or shown < 2 or not callable(handler):
            self.counts["send_these:refused"] += 1
            return
        self.counts["send_these:asked"] += 1
        handler(shown)

    def _todo_refused(self, frame_id: str, key: str) -> None:
        """A box's press the app did not take (the frame has no such row, or the host said no): the page lets go of the
        owner's tick and shows the frame as the app last sent it ("todo_refused"), so the row is as it was. One log
        line, never a word of the data."""
        self.counts["todo:refused"] += 1
        logger.info("Board: a to-do tick was not taken")
        if self.feed.frame_message(frame_id) and board_protocol.is_todo_key(key):
            self._send([{"type": "todo_refused", "id": frame_id, "key": key}])

    def _on_retry(self, frame_id: str) -> None:
        """A failed frame's Try again (the owner's click; the view passes one per offer): the app takes that same page
        picture again (host.retry_picture: the snapshotter's own checks and its one retry), and the frame updates in
        place through the LIVE feed - "Opening...", then the picture or the reason, with no other Try again. When it
        can't be taken (the frame's answer or LIVE step is gone, the snapshotter refused), the frame is sent again
        with its words and no button. Never a second try by itself."""
        self.counts["retry:asked"] += 1
        source = self.feed.retry_source(frame_id)
        step_text = source[len("step:"):] if source.startswith("step:") else ""
        step_id = int(step_text) if step_text.isdigit() else 0
        kept = step_id > 0 and any(source in answer.seen for answer in self._answers.values())
        reason = "gone"
        if kept:
            retry = getattr(self.host, "retry_picture", None)
            try:
                reason = str(retry(step_id) or "") if callable(retry) else "off"
            except Exception as exc:  # noqa: BLE001 - a Try again never stops the board
                logger.debug("Board: a Try again failed (%s)", type(exc).__name__)
                reason = "error"
        if not reason:
            self.counts["retry:taken"] += 1
            logger.info("Board: a failed frame is tried again")
            return
        self.counts["retry:refused"] += 1
        logger.info("Board: a Try again could not be taken (%s)",
                    reason if reason in ("gone", "off", "error") else snapshots.reason_kind(reason))
        self._send(self.feed.drop_retry(frame_id))

    # ---- answers ---------------------------------------------------------------------------------------------------

    def _now(self) -> datetime:
        now = getattr(self.host, "_now", None)
        try:
            return now() if callable(now) else datetime.now()
        except Exception:  # noqa: BLE001
            return datetime.now()

    def _hour24(self) -> bool:
        return bool(getattr(getattr(getattr(self.host, "config", None), "display", None), "hour24", False))

    def on_ask_started(self) -> None:
        """An Ask started (typed or voice): the board starts now if it has not."""
        self.ensure_board()

    def on_answer_started(self, task_id: int, text: str) -> None:
        """An Ask shown on Home started: its group-to-be (the LIVE task's pictures join it)."""
        self.ensure_board()
        key = int(task_id or 0)
        if key <= 0:
            self._synthetic -= 1
            key = self._synthetic
        self._answers[key] = _Answer(key, str(text or ""), format_time(self._now(), hour24=self._hour24()))
        self._current = key
        while len(self._answers) > ANSWERS_KEPT:
            self._answers.pop(next(iter(self._answers)))

    def apply(self, changes: Any) -> None:
        """The app's LIVE feed: what changed (LiveChanges). A picture of an answer's task, once ready, joins its
        group (or waits for the answer when it is not in yet)."""
        try:
            for task in getattr(changes, "tasks", ()):
                answer = self._answers.get(getattr(task, "id", 0))
                if answer is None:
                    continue
                for step in getattr(task, "steps", ()):
                    if getattr(step, "picture", None) is not None:
                        self._take_picture(answer, step)
        except Exception as exc:  # noqa: BLE001 - the board never stops the LIVE view
            logger.debug("Board: a LIVE change was not read (%s)", type(exc).__name__)

    def _take_picture(self, answer: _Answer, step: Any) -> None:
        picture = step.picture
        kind = getattr(picture, "kind", "")
        state = getattr(picture, "state", "")
        if kind not in (pictures.KIND_EMAIL, pictures.KIND_WEEK, pictures.KIND_DAY, pictures.KIND_PAGE,
                        pictures.KIND_SEARCH) or state == live_events.PICTURE_DROPPED:
            return
        source = f"step:{step.id}"
        mark = (getattr(step, "revision", 0), state, id(picture))
        if answer.seen.get(source) == mark:
            return
        answer.seen[source] = mark
        if kind == pictures.KIND_WEEK:
            answer.week = picture              # put up only when the answer is about the calendar
            return
        merge = f"mail:{step.key}" if getattr(step, "kind", "") == live_events.MAIL_THREAD and step.key else ""
        item = _Item(source, picture, merge, int(getattr(step, "seq", 0)))
        if answer.done:
            self._put(answer, [self._picture_entry(answer, item)])
        else:
            answer.pending[source] = item

    def _picture_entry(self, answer: _Answer, item: _Item) -> tuple[Any, ...]:
        return (item.source, lambda frame_id: board_frames.from_picture(item.picture, frame_id=frame_id,
                                                                       now=self._now(), hour24=self._hour24()),
                item.merge, "", picture_key(item.picture, item.merge, answer.plan))

    def on_ask_outcome(self, outcome: Any, task_id: int = 0) -> None:
        """A finished answer: its frames go up as one group (see the module doc)."""
        began = time.monotonic()
        feed = getattr(self.host, "_live_feed", None)
        if feed is not None:
            try:
                feed.drain()                    # the answer's pictures the LIVE feed has not handed over yet
            except Exception as exc:  # noqa: BLE001
                logger.debug("Board: the LIVE feed was not drained (%s)", type(exc).__name__)
        key = int(task_id or 0) or self._current
        answer = self._answers.get(key)
        if answer is None:
            self.on_answer_started(key, "")
            answer = self._answers[self._current]
        answer.done = True
        if not getattr(outcome, "ok", False):
            return
        answer.say = str(getattr(outcome, "say", "") or "")
        answer.topic = str(getattr(outcome, "topic", "") or "")     # part 6: the group's header words
        words = f"{answer.request} {answer.say}"
        planned = getattr(outcome, "mode", "") == "plan"      # a day plan: its own day picture shows its blocks
        if planned:
            answer.plan = str(getattr(getattr(outcome, "window", None), "part", "") or "day")
        entries: list[tuple[Any, ...]] = [self._picture_entry(answer, item)
                                          for item in sorted(answer.pending.values(), key=lambda item: item.seq)]
        answer.pending.clear()
        if not planned:
            entries += self._calendar_entries(answer, outcome, words)
        report = getattr(outcome, "research", None)
        answer.cited = len(tuple(getattr(report, "sources", ()) or ())) if report is not None else 0
        entries += self._research_entries(outcome)
        entries += self._local_entries(outcome)
        todo_entries = self._todo_entries(outcome, words)
        entries += self._frame_entries(outcome, self._todo_listed if todo_entries else ())
        if not planned:
            entries += self._card_entries(outcome)
        entries += todo_entries
        entries += self._followup_entries(words)
        if not entries:
            return
        self._put(answer, entries)
        self.feed.set_turn(answer.key, self._answer_entry())
        self._sync_counts()
        took = int((time.monotonic() - began) * 1000)
        self.first_frame_ms.append(took)
        logger.info("Board: an answer put up %d frame(s) in %d ms", len(entries), took)

    def _answer_entry(self) -> int:
        """The conversation turn of the answer just given (Jarvis's newest)."""
        from . import hud

        for entry in reversed(self.reading.conversation.entry_widgets()):
            if entry.role == hud.ROLE_JARVIS:
                return entry.entry_id
        return 0

    def _put(self, answer: _Answer, entries: list[tuple[Any, ...]]) -> None:
        """Each (source, build(frame_id) -> Built, merge key, approvals action id) into the answer's group."""
        messages: list[dict[str, Any]] = []
        if self.ensure_board() is None:
            return
        # The owner reads the board: a new answer parks under the pill (its group, when it is a new one), the scroll
        # holds, and it lands after QUIET_S quiet seconds or on Show. Not reading: one parked before lands first.
        park = self._reading_now()
        if not park and self.feed.parked_groups():
            self._land()
        for entry in entries:
            source, build, merge, approvals = entry[:4]
            key = str(entry[4] or "") if len(entry) > 4 else ""      # part 5c: the frame's source key
            frame_id = self.feed.frame_id(answer.key, source, merge, key)
            try:
                built = build(frame_id)
            except Exception as exc:  # noqa: BLE001 - one frame that can't be built never stops the others
                logger.debug("Board: a frame was not built (%s)", type(exc).__name__)
                continue
            if not built.messages:
                continue
            frame = built.messages[0]
            rank = spoken_rank(answer.say, self._rank_words(frame))
            messages += self.feed.put(answer.key, source, built.messages, when=answer.when, topic=answer.topic,
                                      merge=merge, approvals=approvals, rank=rank, park=park, key=key,
                                      not_ready=bool(getattr(built, "not_ready", False)))   # a LIVE picture's own state
            self.counts[f"frame:{frame.get('kind', '')}"] += 1
        self._send(messages)
        if self.feed.parked_groups():
            self._schedule_landing()

    @staticmethod
    def _rank_words(frame: dict[str, Any]) -> list[str]:
        """The words that say Jarvis speaks of a frame: its kind's own, its sender's first name, its title's first
        word."""
        kind = str(frame.get("kind", ""))
        words = list(_KIND_WORDS.get(kind, ()))
        body = frame.get("body") or {}
        sender = str(body.get("sender", "") or "") if isinstance(body, dict) else ""
        if sender and not sender.startswith("To "):
            words.append(sender.split()[0])
        title = [word for word in re.split(r"\W+", str(frame.get("title", ""))) if len(word) > 3]
        if title:
            words.append(title[0])
        return words

    # ---- what an answer puts up -------------------------------------------------------------------------------------

    def _calendar_entries(self, answer: _Answer, outcome: Any, words: str) -> list[tuple[Any, ...]]:
        """The calendar Jarvis read, when the answer is about it: today's day (with its now line) when it speaks of
        today, else the week as read."""
        if not about_calendar(words):
            return []
        read = getattr(outcome, "calendar_read", None)
        if about_today(words) and read is not None:
            events = dict(getattr(read, "events", ()) or ())
            now = self._now()

            def today(frame_id: str) -> Any:
                picture = pictures.plan_picture(events, (), day=now.date(), now=now, hour24=self._hour24())
                return board_frames.from_picture(picture, frame_id=frame_id, now=now, hour24=self._hour24(),
                                                 title="Today")

            return [("calendar:today", today, "", "", f"day:{now.date().isoformat()}")]
        if answer.week is not None:
            week = answer.week
            return [("calendar:week", lambda frame_id: board_frames.from_picture(week, frame_id=frame_id,
                                                                                 now=self._now(),
                                                                                 hour24=self._hour24()), "", "",
                     f"week:{self._now().date().isoformat()}")]
        return []

    def _research_entries(self, outcome: Any) -> list[tuple[Any, ...]]:
        report = getattr(outcome, "research", None)
        if report is None:
            return []
        sources = tuple((getattr(item, "title", ""), getattr(item, "url", ""))
                        for item in getattr(report, "sources", ()))
        numbers = [int(getattr(item, "number", 0) or 0) for item in getattr(report, "sources", ())]

        def research(frame_id: str) -> Any:
            built = board_frames.from_research(SimpleNamespace(answer=report.answer, sources=sources),
                                               frame_id=frame_id)
            rows = built.messages[0]["body"].get("rows", []) if built.messages else []
            for row, number in zip(rows, numbers):           # the answer's [1] marks: its rows numbered
                if number > 0 and (row.get("text") or row.get("meta")):
                    row["lead"] = str(number)
            return built

        return [("research", research, "", "")]

    @staticmethod
    def _local_entries(outcome: Any) -> list[tuple[Any, ...]]:
        """An answer made on this PC by the simpler model: its words as one text frame labelled "On this PC" /
        "simpler model" (board.frames.from_local). Never a card: such an answer has none."""
        if getattr(outcome, "local", None) is None:
            return []
        words = str(getattr(outcome, "say", "") or "")
        return [("local", lambda frame_id: board_frames.from_local(words, frame_id=frame_id), "", "")]

    def _on_canvas(self) -> bool:
        """Home is the canvas now (never once it fell back to the native ring and the read-only tiles)."""
        canvas = self.canvas
        try:
            return canvas is not None and shiboken6.isValid(canvas) and not canvas.fallen()
        except Exception:  # noqa: BLE001 - unknown: not the canvas
            return False

    def _frame_entries(self, outcome: Any, listed: Any = ()) -> list[tuple[Any, ...]]:
        """Part 6: the answer's typed frames (a table, a chart, a timeline, maths: board.ask_frames checked them), each
        with its source key - its kind and its title folded ("table:budget lines") - so a later answer with the same
        frame builds it again in its place (changed only when what it says differs). The canvas, part 2: a chart or a
        table that carries a change is followed by its big-number frame (ask_frames.number_frame: the same checked
        data, keyed "number:" and its frame's key)."""
        entries: list[tuple[Any, ...]] = []
        numbers = self._on_canvas()
        today = self._now().date()
        given = list(getattr(outcome, "frames", ()) or ())
        kept, repeats = answer_match.drop_repeats([frame for frame in given if isinstance(frame, ask_frames.AskFrame)])
        if repeats:                                  # (a timeline and a list of the same tasks: the list stays)
            logger.info("Board: %d frame(s) that repeat another's items were left out", repeats)
        shown = {id(frame) for frame in kept}
        for index, frame in enumerate(given):
            if isinstance(frame, ask_frames.AskFrame) and id(frame) in shown:
                if listed and frame.kind == "timeline" and answer_match.mostly_listed(frame.kind, frame.body, listed, today):
                    continue                        # (a timeline of tasks the answer's to-do list shows already: the list stays)
                entries.append((f"ask:{index}",
                                lambda frame_id, frame=frame: self._with_marks(ask_frames.build(frame, frame_id=frame_id)), "", "",
                                frame.key))
                number = ask_frames.number_frame(frame) if numbers else None
                if number is not None:
                    entries.append((f"ask:{index}:number",
                                    lambda frame_id, frame=number: ask_frames.build(frame, frame_id=frame_id), "", "",
                                    number.key))
        return entries

    def _with_marks(self, built: Any) -> Any:
        """The "Next up" plan, part 7: an answer's table row or timeline node that is an open NEXT UP row (its exact words, and for a
        short title its day too: board.answer_match) gets that row's Go, Later and Schedule - the app's own tokens, refs and free times,
        never a link or a time from the answer's text. Any trouble leaves the frame as the answer made it."""
        try:
            now = getattr(getattr(self, "canvas", None), "now", None)
            message = built.frame
            if now is None or message is None or message.get("kind") not in answer_match.KINDS:
                return built
            rows, later, pick, today = now.next_up_marks()
            shown = copy.deepcopy(message)
            if not rows or not answer_match.attach(shown, rows, today, later, pick):
                return built
            board_protocol.check_message(shown)         # (a body the board would refuse is never sent: the frame stays as made)
            return board_frames.Built((shown, *built.messages[1:]), built.refused, built.not_ready)
        except Exception as exc:  # noqa: BLE001 - the answer's frame as it is
            logger.debug("Board: an answer's rows were not matched to NEXT UP (%s)", type(exc).__name__)
            return built

    # ---- what the canvas's task card asks (part 2) --------------------------------------------------------------

    def answer_group(self, task_id: int = 0) -> str:
        """The group an answer's frames went to ("" - it put none on the board)."""
        key = int(task_id or 0) or self._current
        group = self.feed.group_for(key)
        return group if group and self.feed.group_order(group) else ""

    def answer_sources(self, task_id: int = 0) -> int:
        """How many sources Jarvis read for an answer so far: its LIVE task's pictures (a mail thread, a page, a
        web search, a day) - and once it is done, never fewer than its research frame lists (canvas part 5B, the walk's
        15: the group's head said "1 source" over a frame of 2)."""
        answer = self._answers.get(int(task_id or 0) or self._current)
        return max(len(answer.seen), answer.cited) if answer is not None else 0

    def on_instant_answer(self, reply: Any, words: str) -> None:
        """Part 6: Jarvis's own instant answer (instant.InstantReply). A sum whose working has a step between the sum as
        read and its result (instant_maths) gets a maths frame of that working, checked by board.ask_frames as Ask's
        frames are, in an answer's group of its own (its turn's "1 frame on the board"). Anything else puts nothing up.
        The log says a reason word only."""
        working = getattr(reply, "working", None)
        if not working:
            return
        frame = ask_frames.check_frame(working)
        if isinstance(frame, str):
            logger.info("Board: an instant working was not shown (%s)", frame)
            return
        self._synthetic -= 1
        answer = _Answer(self._synthetic, str(words or ""), format_time(self._now(), hour24=self._hour24()), done=True,
                         say=str(getattr(reply, "speech", "") or ""))
        self._answers[answer.key] = answer
        while len(self._answers) > ANSWERS_KEPT:
            self._answers.pop(next(iter(self._answers)))
        self._put(answer, [("instant", lambda frame_id: ask_frames.build(frame, frame_id=frame_id), "", "",
                            frame.key)])
        self.feed.set_turn(answer.key, self._answer_entry())
        self._sync_counts()

    def on_capture(self, summary: Any, *, approvals: str = "", words: str = "") -> str:
        """Build plan item 3: what a capture found as a Capture frame (board.frames.from_capture), in an answer's group
        of its own; its amber chip's go_approvals opens Approvals at ``approvals`` (the first card that waits) and
        approves nothing. Returns the frame's id ("" when nothing went up). The log says counts only."""
        self._synthetic -= 1
        answer = _Answer(self._synthetic, str(words or ""), format_time(self._now(), hour24=self._hour24()), done=True,
                         say="", topic="Capture")
        self._answers[answer.key] = answer
        while len(self._answers) > ANSWERS_KEPT:
            self._answers.pop(next(iter(self._answers)))
        made: list[str] = []

        def build(frame_id: str) -> Any:
            made.append(frame_id)
            return board_frames.from_capture(summary, frame_id=frame_id)

        self._put(answer, [("capture", build, "", approvals, "")])
        self._sync_counts()
        logger.info("Board: a capture's frame went up (%d row(s))", len(getattr(summary, "rows", ()) or ()))
        return made[0] if made else ""

    def on_doc(self, key: str, build: Any, refresh: bool = False, topic: str = "Documents") -> str:
        """Build plan item 5: a document's or sheet's frame (board.frames.from_doc / from_sheet), keyed ``key``
        ("doc:<id>" / "sheet:<id>") so a later one redraws it in its place (its changed light when what it says
        differs). ``refresh``: only when it is on the board already (after a Keep or an agent's rows). Returns the
        frame's id ("" none). The log says the kind only."""
        if refresh and not self.feed.holds(key):
            return ""
        self._synthetic -= 1
        answer = _Answer(self._synthetic, "", format_time(self._now(), hour24=self._hour24()), done=True, say="",
                         topic=topic)
        self._answers[answer.key] = answer
        while len(self._answers) > ANSWERS_KEPT:
            self._answers.pop(next(iter(self._answers)))
        made: list[str] = []

        def built(frame_id: str) -> Any:
            made.append(frame_id)
            return build(frame_id)

        self._put(answer, [(key.partition(":")[0], built, "", "", key)])
        self._sync_counts()
        logger.info("Board: a %s frame %s", key.partition(":")[0], "drawn again" if refresh else "went up")
        return made[0] if made else ""

    def on_card(self, key: str, build: Any) -> str:
        """An answer's calendar card frame ("card:<id>", _card_entries) drawn again in its place, only when it is on the
        board (its change was undone: the fixes of 2026-12-03). Returns the frame's id ("" none)."""
        return self.on_doc(key, build, refresh=True)

    def on_briefing(self, entries: list[tuple[str, Callable[[str], Any]]]) -> dict[str, str]:
        """The briefing rundown's group "Briefing" (PLAN-briefing part 3; rundown_ui builds the entries: each (source,
        build(frame_id) -> Built), in the group's order; the source is also the frame's key). The first time it is a
        group of its own; after that the same frames are built again in place (CHANGED when what they say differs) and
        a frame whose source is no longer given leaves (an answered question). Returns {source: frame id} of the frames
        on the board. A button on a frame comes back to the app (host.on_briefing_button): it acts on nothing here."""
        if self.ensure_board() is None:
            return {}
        feed = self.feed
        answer = self._answers.get(self._briefing_key) if self._briefing_key else None
        if answer is None or not feed.group_for(answer.key):
            self._synthetic -= 1
            answer = _Answer(self._synthetic, "", format_time(self._now(), hour24=self._hour24()), done=True, say="",
                             topic="Briefing")
            self._answers[answer.key] = answer
            while len(self._answers) > ANSWERS_KEPT:
                self._answers.pop(next(iter(self._answers)))
            self._briefing_key = answer.key
            self._briefing_ids = {}
            first = True
        else:
            first = False
        on_board = set(feed.frame_ids())
        given = {source for source, _build in entries}
        messages: list[dict[str, Any]] = []
        for source, frame_id in list(self._briefing_ids.items()):
            if source not in given or frame_id not in on_board:
                if frame_id in on_board:
                    messages += feed.remove(frame_id)       # nothing left to say: its frame goes
                del self._briefing_ids[source]
        for rank, (source, build) in enumerate(entries):
            frame_id = feed.frame_id(answer.key, source, "", source)
            try:
                built = build(frame_id)
            except Exception as exc:  # noqa: BLE001 - one frame that can't be built never stops the others
                logger.debug("Board: a briefing frame was not built (%s)", type(exc).__name__)
                continue
            if built is None or not built.messages:
                continue
            messages += feed.put(answer.key, source, built.messages, when=answer.when, topic=answer.topic,
                                 rank=float(rank), key=source, again=not first)
            if frame_id in feed.frame_ids():
                self._briefing_ids[source] = frame_id
            self.counts[f"frame:{built.messages[0].get('kind', '')}"] += 1
        self._send(messages)
        self._sync_counts()
        logger.info("Board: the briefing group %s (%d frame(s))", "went up" if first else "was drawn again",
                    len(self._briefing_ids))
        return dict(self._briefing_ids)

    def _on_briefing_button(self, frame_id: str, row: int, act: str, token: str = "") -> None:
        """A button on a briefing frame (board.protocol's "briefing" request, checked): to the app, which looks the row
        up in its own table and checks the row's token. The log says the word only."""
        self.counts[f"briefing:{act}"] += 1
        handler = getattr(self.host, "on_briefing_button", None)
        if callable(handler):
            handler(frame_id, row, act, token)

    def _card_entries(self, outcome: Any) -> list[tuple[Any, ...]]:
        """The answer's cards that wait on Approvals: a Reply or Email as the mail it sends (a reply merges with the
        thread it answers), a calendar card's change on its day."""
        from . import actions

        entries: list[tuple[Any, ...]] = []
        host = self.host
        for card in getattr(outcome, "cards", ()):
            if getattr(card, "error", "") or not getattr(card, "decidable", False):
                continue
            if card.kind in (actions.REPLY, actions.EMAIL):
                merge = f"mail:{card.account}:{card.field('thread')}" if card.kind == actions.REPLY else ""

                def outgoing(frame_id: str, card: Any = card) -> Any:
                    picture = pictures.outgoing_picture(self._mail_of(card), account=card.account)
                    return board_frames.from_picture(picture, frame_id=frame_id, now=self._now(),
                                                     hour24=self._hour24())

                entries.append((f"card:{card.id}", outgoing, merge, card.id, merge or f"card:{card.id}"))
            elif card.kind in (actions.CALENDAR, actions.MOVE, actions.CANCEL, actions.RSVP):
                def change(frame_id: str, card: Any = card) -> Any:
                    picture = host._live_day_picture(card)
                    return board_frames.from_picture(picture, frame_id=frame_id, now=self._now(),
                                                     hour24=self._hour24())

                entries.append((f"card:{card.id}", change, "", "", f"card:{card.id}"))
        return entries

    def _mail_of(self, card: Any) -> SimpleNamespace:
        """A Reply or Email card's message as its card shows it while it waits (the To, Cc, subject and text it
        carries; the account's own address when Jarvis knows it). Nothing is built to send: the card's own checks
        (new recipients ticked, the account ready) still stand before its Send."""
        from . import actions

        current = None
        try:
            current = self.host._current(card.id)
        except Exception:  # noqa: BLE001 - the answer's own card then
            current = None
        card = current or card
        reply = card.kind == actions.REPLY
        sender = getattr(self.host, "_senders", {}).get(card.account)
        try:
            from_addr = str(sender.from_address() or "") if sender is not None else ""
        except Exception:  # noqa: BLE001 - unknown: "(Gmail fills it in)"
            from_addr = ""
        return SimpleNamespace(from_addr=from_addr, to=card.field("to"), cc=card.field("cc"),
                               subject=card.field("subject") or getattr(card, "title", ""),
                               in_reply_to=card.field("msgid") if reply else "",
                               thread_id=card.field("thread") if reply else "", body=getattr(card, "body", ""))

    def _todo_entries(self, outcome: Any, words: str) -> list[tuple[Any, ...]]:
        """The to-dos the answer proposes or speaks of: the to-do cards (waiting on the owner's OK, done, open) and
        the deadlines as Jarvis shows them. With none left, a to-do list still on the board is built again empty (its
        last item left its sources: a rule paused, the cards' cap, a briefing update) - never a new empty frame, also
        when an earlier frame of the same answer made room by taking the list's group, or when what is left is only
        to-dos the owner dismissed (they stay among the cards, but are no rows): decided on the list as it is built.
        The app's own DEADLINES and Approvals say "none" the same way whether or not the briefing or the calendar was
        read, so an empty list here is the app's own "none" too."""
        from . import actions

        self._todo_listed = []
        proposed = [card for card in getattr(outcome, "cards", ()) if getattr(card, "kind", "") == actions.TODO]
        if not proposed and not about_todos(words):
            return []
        host = self.host
        todos = [action for action in getattr(host, "_actions", ()) if action.kind == actions.TODO]
        known = {action.id for action in todos}
        todos += [card for card in proposed if card.id not in known]
        store = getattr(host, "_store", None)
        statuses = {}
        for action in todos:
            record = store.get(action.id) if store is not None else None
            if record:
                statuses[action.id] = str(record.get("status", ""))
        deadlines = list(getattr(host, "_merged_deadlines", ()) or ())
        mine = todo_notion.view_of(host)         # the owner's Notion to-do database, when it is on and read (part 2)
        if mine is not None and mine.replaces:
            deadlines = []                       # (the board's list is the database's; Ask's own inputs are untouched)
        notion, note = (mine.rows, mine.note) if mine is not None else ((), "")
        if not todos and not deadlines and not notion and not note and not self.feed.holds("todos"):
            return []
        self._todo_listed = _listed_tasks(todos, deadlines, notion, self._now())      # (what the list shows: part 7's guard)
        ticked = todo_done.done_keys(host)
        links = getattr(self, "go_links", None)
        go = go_links.todo_go(host, links) if links is not None else None

        def build(frame_id: str) -> Any:
            built = board_frames.from_todos(todos, deadlines, frame_id=frame_id, now=self._now(), statuses=statuses,
                                            done_keys=ticked, as_of=todo_rescan.as_of(host), hour24=self._hour24(),
                                            notion=notion, note=note, go=go)
            if (built.frame or {}).get("status") == "empty" and not self.feed.holds("todos"):
                return board_frames.Built()      # empty, and its frame is not on the board (or left for this answer's
            return built                         # room): no new empty one

        return [("todos", build, "", "", "todos")]

    def _followup_entries(self, words: str) -> list[tuple[Any, ...]]:
        """The follow-ups, when the answer speaks of them (the productivity bundle's list, waiting first; a typed
        question's time window while it holds). With none left, a follow-ups list still on the board is built again
        empty (a scan dropped its rows, a row was hidden) - only when the list is known to be empty by the app's own
        rule (a scan ran and none runs now, no account's note, not turned off on this PC: never "Nothing waits on you"
        from a list nobody read), and never as a new empty frame, also when an earlier frame of the same answer made
        room by taking the list's group (checked again as it is built)."""
        if not about_followups(words):
            return []
        listed = self._followups_list()
        if listed is None:
            return []
        view, rows, state = listed
        if not rows and (state or not self.feed.holds("followups")):
            return []
        return [("followups", self._followups_build(view, rows), "", "", "followups")]

    def drop_followups_wanted(self) -> None:
        """The owner asked something else meanwhile: a list still being read no longer goes up as a new frame."""
        self._followups_wanted = None

    def on_followups(self, put: bool = False, first: str = "") -> None:
        """The follow-up list changed, or (``put``) a typed request asked for it, about the ``first`` side. A FOLLOW-UPS
        frame already on the board is always built again from the list as it is now: its rows, or why it has none. Only
        ``put`` brings a new frame up; a list still being read goes up once it lands, while that question's window
        holds."""
        controller = getattr(self.host, "productivity", None)
        if controller is None:
            return
        question = (controller.typed_window(),)
        if put:
            self._followups_wanted = question
            self._followups_first = first
        elif self._followups_wanted != question:
            self._followups_wanted = None            # that question's window is over, or another one was asked
        frames = self.feed.keyed("followups")
        if not frames and self._followups_wanted is None:
            return
        listed = self._followups_list()
        if listed is None:
            return
        view, rows, state = listed
        self._followups_redraw(frames, view, rows, state)
        if self._followups_wanted is None:
            return
        if rows and not self.feed.holds("followups"):
            self.on_doc("followups", self._followups_build(view, rows), topic=board_frames.FOLLOWUPS_TITLE)
        if rows or not state or view.off or (not view.scanning and (put or view.scanned_at is not None)):
            self._followups_wanted = None            # it is up, or there is nothing to wait for

    def _followups_redraw(self, frames: list[str], view: Any, rows: list[Any], state: str) -> None:
        """Each of ``frames`` built again where it is - a closed or cleared one too, so Bring back never brings old rows
        back. A state in place of rows lights no CHANGED."""
        messages: list[dict[str, Any]] = []
        now = self._now()
        for frame_id in frames:
            try:
                built = board_frames.from_followups(rows, frame_id=frame_id, now=now, first=self._followups_first,
                                                    empty=state, **self._followups_scope(view))
            except Exception as exc:  # noqa: BLE001 - the board never stops the app
                logger.debug("Board: the follow-ups frame was not built (%s)", type(exc).__name__)
                continue
            messages += self.feed.redraw(frame_id, built.messages[0], quiet=bool(state))
        if messages:
            self._send(messages)

    def _followups_list(self) -> tuple[Any, list[Any], str] | None:
        """(the follow-ups view, its rows, why it has none - "" when it has rows or is known to be empty); None when
        there is none to read."""
        controller = getattr(self.host, "productivity", None)
        if controller is None:
            return None
        try:
            view = controller.followups(windowed=True)
            rows = list(view.rows)
            state = "" if rows else self._followups_state(view)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Board: the follow-ups were not read (%s)", type(exc).__name__)
            return None
        return view, rows, state

    def _followups_state(self, view: Any) -> str:
        """What a follow-ups list with no row says in place of "Nothing waits on you"; "" only when it is known to be
        empty: a whole scan ran, none runs now, no account's note, not turned off on this PC."""
        if getattr(view, "off", False):
            return persona.FOLLOWUPS_OFF_LINE
        if getattr(view, "scanning", False):
            return persona.FOLLOWUPS_SCANNING_META
        for alias, problem in getattr(view, "notes", ()):
            if problem == "read_off":
                return persona.FOLLOWUPS_FIX_READ_OFF
            words = persona.FOLLOWUPS_FIX_CONFIRM if problem == "unconfirmed" else persona.FOLLOWUPS_FIX_SIGN_IN
            return words.replace("{alias}", alias)
        if getattr(view, "scanned_at", None) is None:
            return persona.followups_not_started_text(self.host.config.assistant.address)
        for report in getattr(view, "reports", ()):
            if report.partial:
                return problem_words(report.problem or "error")
        return ""

    @staticmethod
    def _followups_scope(view: Any) -> dict[str, Any]:
        """from_followups' words about how much of the mail ``view``'s list covers: a cut or incomplete list."""
        return {"cut_read": getattr(view, "cut_read", 0), "incomplete": getattr(view, "incomplete", False)}

    def _followups_build(self, view: Any, rows: list[Any]) -> Any:
        now = self._now()

        def build(frame_id: str) -> Any:
            if not rows and not self.feed.holds("followups"):
                return board_frames.Built()      # its frame left for this answer's room: no new empty one
            return board_frames.from_followups(rows, frame_id=frame_id, now=now, first=self._followups_first,
                                               **self._followups_scope(view))

        return build

    # ---- teardown --------------------------------------------------------------------------------------------------

    def shutdown(self) -> None:
        """Jarvis closes: the board's page, renderer and profile go now."""
        self._due_timer.stop()
        self._land_timer.stop()
        self._pass_timer.stop()
        self._save_pins()                        # (saved after every change already: nothing new, nothing written)
        self.cue.shutdown()
        self.big.shutdown()
        canvas = self.canvas
        if canvas is not None and shiboken6.isValid(canvas):
            canvas.shutdown()
        feed = getattr(self.host, "_live_feed", None)
        if feed is not None:
            try:
                feed.detach(self)
            except Exception:  # noqa: BLE001
                pass
        board = self.board
        if board is not None and shiboken6.isValid(board):
            board.shutdown()


__all__ = ["DeskController", "about_calendar", "about_followups", "about_today", "about_todos", "can_have_board",
           "default_factory"]
