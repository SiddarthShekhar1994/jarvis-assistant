"""The short briefing in the app (PLAN-briefing parts 2-4): the rundown spoken, its board group and the owner's answers.

The owner (2026-11-29): only the few things that matter, with links to act on them, and a question when Jarvis is not
sure something matters. rundown.py picks them (one Claude run per page, or Jarvis's own ranking); this module wires it
into the app. ``[briefing] rundown = false`` keeps the whole-page reading exactly as it was: nothing here runs then.

Qt-free helpers (tested on their own):

    run_rundown(request, *, engine, usage, ask_enabled, timeout_s, cache, cancel) -> Rundown
        The rundown of one page on a worker thread (the ask thread: never beside an Ask). A cached rundown costs no run
        and counts nothing. Otherwise the test guard (the real runner is refused while JARVIS_DESKTOP_TEST_GUARD=1),
        Ask off, no engine, Claude Code not ready or Ask's caps reached give Jarvis's own ranking at once; a run that
        starts counts in Ask's usage log (ask_usage.json) as one planner run, finished with its time and outcome word.
    rundown_script(full, rundown, *, address) -> Script
        The script the reading screen plays: section 0 the rundown ("Four things today, sir." then what Jarvis says),
        then the whole page (models.Script.rundown: Play reads section 0 only, Read everything the whole page with its
        ignored sections; Skip and Sections are the whole page's).
    heading(count, address), kicker_text(run, count, seconds), say_seconds(text), item_acts(item, action)

``RundownController(app, maker=None)`` (Qt; made by ui.AppController): one rundown per page ("Updated" stamp), made on
the ask thread (AskController.run_side) or, without Ask, on a thread of its own (Jarvis's ranking only). ``readyChanged``
when one is in. ``post_board()`` puts the board's "Briefing" group up (desk_ui.DeskController.on_briefing): the top
items with their buttons, the quick questions (amber), the opportunities, the next 7 days (the page's own deadlines)
and one line per newsletter. ``on_request(frame_id, row, act)`` is a button on it: Send / Edit / Review open that card
on Approvals (the existing card does the sending, with its hold and Undo: nothing here sends or approves), Open opens
the link through the checked opener, Plan tomorrow starts the day plan for tomorrow, Done / Not important / a
question's answer keep the owner's word (briefing_prefs) and apply it at once with no new run. The Settings panel
"Briefing answers" (``panel``) lists the answers with Forget per row and Clear all.

Logs: page keys never; counts, act words, verdict words, origins and reason words only - never an item's words.
"""

from __future__ import annotations

import dataclasses
import logging
import re
import threading
import time
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from typing import Any

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from . import holo, hud
from .actions import EMAIL, OPEN, REPLY, ProposedAction, link_host, web_link_allowed
from .briefing_prefs import (VERDICT_DONE, VERDICT_IMPORTANT, VERDICT_NOT_IMPORTANT, BriefingPrefs, PrefEntry,
                             prefs_path)
from .models import ITEM_INTRO, ITEM_NOTE, ITEM_TEXT, Briefing, Script, ScriptItem, Section
from .persona import count_words, sentences, with_address
from .rundown import (ORIGIN_CLAUDE, Rundown, RundownCache, RundownItem, RundownRequest, apply_prefs,
                      build_request, cache_path, calendar_entries, fallback_rundown, make_rundown, stamp_of)
from .text_prep import to_spoken

logger = logging.getLogger(__name__)

RUNDOWN_KEY = "rundown"
RUNDOWN_TITLE = "Rundown"
WAIT_TEXT = "Putting your briefing together…"
WORDS_PER_MINUTE = 150
TOPIC = "Briefing"
DOT = " · "
# The board group's frames, in their order (each frame's source and key: a later post builds the same frame again).
SOURCE_ITEMS = "briefing:items"
SOURCE_QUESTIONS = "briefing:questions"
SOURCE_OPPORTUNITIES = "briefing:opportunities"
SOURCE_DAYS = "briefing:days"
SOURCE_NEWSLETTERS = "briefing:newsletters"
SOURCES = (SOURCE_ITEMS, SOURCE_QUESTIONS, SOURCE_OPPORTUNITIES, SOURCE_DAYS, SOURCE_NEWSLETTERS)
# The buttons (board.protocol.BRIEFING_ACTS; their words are the page's own).
ACT_SEND, ACT_EDIT, ACT_REVIEW, ACT_OPEN = "send", "edit", "review", "open"
ACT_PLAN_TOMORROW, ACT_DONE, ACT_NOT_IMPORTANT = "plan_tomorrow", "done", "not_important"
ACT_YES, ACT_ALREADY_DONE, ACT_OPEN_ALL = "yes", "already_done", "open_all"
# A question's answer -> the verdict kept (briefing_prefs).
QUESTION_ACTS = {VERDICT_IMPORTANT: ACT_YES, VERDICT_DONE: ACT_ALREADY_DONE, VERDICT_NOT_IMPORTANT: ACT_NOT_IMPORTANT}
ACT_VERDICTS = {ACT_DONE: VERDICT_DONE, ACT_NOT_IMPORTANT: VERDICT_NOT_IMPORTANT, ACT_YES: VERDICT_IMPORTANT,
                ACT_ALREADY_DONE: VERDICT_DONE}
OPEN_ALL_MAX = 10
EXCERPT_CAP = 140
DAYS_AHEAD = 7
_OPENER_RE = re.compile(r"^here'?s your (?:morning |evening )?rundown\.?$", re.IGNORECASE)
_WEEKDAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")


# --------------------------------------------------------------------------
# Qt-free helpers
# --------------------------------------------------------------------------

def heading(count: int, address: str = "sir") -> str:
    """"Four things today, sir." / "One thing today, sir." / "Nothing urgent today, sir."."""
    if count <= 0:
        return with_address("Nothing urgent today, {sir}.", address)
    number = count_words(count)
    number = number[0].upper() + number[1:]
    return with_address(f"{number} {'thing' if count == 1 else 'things'} today, {{sir}}.", address)


def say_seconds(text: str) -> int:
    """About how long ``text`` takes to say, in seconds, to the next 5 (at least 5)."""
    words = len(str(text or "").split())
    seconds = words * 60 / WORDS_PER_MINUTE
    return max(5, int(-(-seconds // 5) * 5))


def run_words(run: str | None) -> str:
    return {"AM": "Morning briefing", "PM": "Evening briefing"}.get(run or "", "Briefing")


def kicker_text(run: str | None, count: int, seconds: int) -> str:
    """"Morning briefing · 4 things · about 45 s" (the stage shows it in capitals)."""
    things = "nothing urgent" if count <= 0 else f"{count} {'thing' if count == 1 else 'things'}"
    return f"{run_words(run)}{DOT}{things}{DOT}about {seconds} s"


def spoken_say(say: str) -> list[str]:
    """The rundown's sentences (a leading "Here's your morning rundown." is left out: the heading says it)."""
    found = sentences(say)
    if found and _OPENER_RE.match(found[0].strip()):
        found = found[1:]
    return found


def rundown_section(rundown: Rundown, *, address: str = "sir", note: str = "") -> Section:
    """Section 0 of a rundown script: the stale note (when the page is stale), the heading, then each sentence."""
    items: list[ScriptItem] = []
    if note:
        items.append(ScriptItem(ITEM_NOTE, note, note))
    head = heading(len(rundown.items), address)
    items.append(ScriptItem(ITEM_INTRO, head, head))
    for sentence in spoken_say(rundown.say):
        items.append(ScriptItem(ITEM_TEXT, to_spoken(sentence), sentence))
    return Section(key=RUNDOWN_KEY, title=RUNDOWN_TITLE, items=tuple(items))


def rundown_script(full: Script, rundown: Rundown, *, address: str = "sir") -> Script:
    """The rundown first, then the whole page (see the module docs)."""
    note = ""
    if full.stale and full.sections:
        note = next((item.spoken for item in full.sections[0].items if item.kind == ITEM_NOTE), "")
    return Script(sections=(rundown_section(rundown, address=address, note=note), *full.sections),
                  run_label=full.run_label, updated_label=full.updated_label, stale=full.stale, rundown=True)


def rundown_body(rundown: Rundown) -> str:
    """What the BRIEFING screen shows under the heading: what Jarvis says."""
    return " ".join(spoken_say(rundown.say))


def item_acts(item: RundownItem, action: ProposedAction | None, *, decided: bool = False) -> tuple[str, ...]:
    """An item's buttons: its action's (a drafted reply: Send and Edit; an Open card: Open; another card: Review), else
    Open for its link, Plan tomorrow for a packed day; then Done and (not for a day) Not important."""
    acts: list[str] = []
    if item.is_day:
        return (ACT_PLAN_TOMORROW, ACT_DONE)
    if action is not None and not decided:
        if action.kind in (REPLY, EMAIL) and action.body:
            acts += [ACT_SEND, ACT_EDIT]
        elif action.kind == OPEN and action.link:
            acts.append(ACT_OPEN)
        elif action.decidable:
            acts.append(ACT_REVIEW)
    elif item.link:
        acts.append(ACT_OPEN)
    return (*acts, ACT_DONE, ACT_NOT_IMPORTANT)


def run_rundown(request: RundownRequest, *, engine: Any = None, usage: Any = None, ask_enabled: bool = True,
                timeout_s: float = 90.0, cache: RundownCache | None = None,
                cancel: threading.Event | None = None) -> Rundown:
    """One page's rundown (see the module docs). Blocks: a worker thread only. Never raises for a failed run."""
    if cache is not None and request.page_stamp:
        kept = cache.get(request.page_stamp)
        if kept is not None:
            logger.info("Rundown: this page's rundown was kept (%s)", kept.origin)
            return apply_prefs(kept, request.prefs)
    if not ask_enabled or engine is None:
        return make_rundown(request, engine=None, ask_enabled=False)
    from .ask import cli
    from .desktop.backend import real_backend_blocked

    if isinstance(getattr(engine, "runner", None), cli.SubprocessRunner) and real_backend_blocked():
        logger.info("Rundown: no Claude run (the test guard is on)")
        return fallback_rundown(request, reason="test_guard")
    try:
        ready = engine.readiness()
    except Exception as exc:  # noqa: BLE001 - not ready: Jarvis's own ranking
        logger.info("Rundown: Claude Code was not checked (%s)", type(exc).__name__)
        ready = None
    if ready is None or not getattr(ready, "ok", False):
        return fallback_rundown(request, reason="not_ready")
    run_id = ""
    if usage is not None:
        try:
            caps = usage.check()
        except Exception as exc:  # noqa: BLE001
            logger.info("Rundown: Ask's caps were not read (%s)", type(exc).__name__)
            caps = None
        if caps is not None and not caps.allowed:
            logger.info("Rundown: Ask's limit is reached; Jarvis's own ranking")
            return fallback_rundown(request, reason="limit")
        try:
            run_id = usage.start()
        except Exception as exc:  # noqa: BLE001 - the run still counts in memory where it can
            logger.info("Rundown: the run was not counted (%s)", type(exc).__name__)
    started = time.monotonic()
    outcome = "error"
    try:
        result = make_rundown(request, engine=engine, ask_enabled=True, timeout_s=timeout_s, cancel=cancel,
                              cache=cache)
        outcome = "ok" if result.origin == ORIGIN_CLAUDE else (result.reason or "fallback")
        return result
    finally:
        if usage is not None and run_id:
            try:
                usage.finish(run_id, outcome=outcome[:30], duration_ms=int((time.monotonic() - started) * 1000))
            except Exception as exc:  # noqa: BLE001
                logger.info("Rundown: the run's end was not counted (%s)", type(exc).__name__)


def page_key(briefing: Briefing) -> str:
    """The rundown's page: its "Updated" stamp, else its content."""
    return stamp_of(briefing.header) or f"content:{briefing.content_key}"


def _day_lead(day: date, today: date) -> str:
    if day == today:
        return "TODAY"
    if day == today + timedelta(days=1):
        return "TMRW"
    return _WEEKDAYS[day.weekday()]


def _excerpt(text: str) -> str:
    flat = " ".join(str(text or "").split())
    if len(flat) > EXCERPT_CAP:
        flat = flat[:EXCERPT_CAP].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    return f"“{flat}”" if flat else ""


def _when_verdict(entry: PrefEntry, now: datetime) -> str:
    """"today 9:41 AM" / "Nov 28" (when an answer was given)."""
    try:
        moment = datetime.fromisoformat(entry.at)
    except (TypeError, ValueError):
        return ""
    wall = moment.astimezone().replace(tzinfo=None) if moment.tzinfo is not None else moment
    today = (now.astimezone().replace(tzinfo=None) if now.tzinfo is not None else now).date()
    if wall.date() == today:
        hour = wall.hour % 12 or 12
        return f"today {hour}:{wall.minute:02d} {'AM' if wall.hour < 12 else 'PM'}"
    return f"{wall:%b} {wall.day}"


VERDICT_WORDS = {VERDICT_IMPORTANT: "Important", VERDICT_NOT_IMPORTANT: "Not important", VERDICT_DONE: "Done"}


# --------------------------------------------------------------------------
# Settings > Briefing times: the owner's answers
# --------------------------------------------------------------------------

PANEL_TITLE = "Briefing answers"
PANEL_INTRO = ("What you told Jarvis about briefing items: Done and Not important ones are left out of the rundown, "
               "Important ones come first. Kept on this PC in briefing_prefs.json.")
PANEL_EMPTY = "No answers yet. Done, Not important and the quick questions on the board's Briefing group land here."
FORGET_TEXT = "Forget"
CLEAR_TEXT = "Clear all"
PANEL_ROWS = 40


def _label(text: str, px: int, color: str, *, wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    label.setFont(hud.body_font(px))
    hud.set_label_color(label, color)
    return label


class BriefingAnswersPanel(QWidget):
    """The list under Settings > Briefing times: label, verdict and when per row, Forget each, Clear all."""

    forgetAsked = Signal(str)
    clearAsked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(8)
        self.title = _label(PANEL_TITLE, 14, hud.TEXT_BRIGHT, wrap=False)
        self.title.setFont(hud.body_font(14, 600))
        layout.addWidget(self.title)
        self.intro = _label(PANEL_INTRO, 13, hud.TEXT_SOFT)
        layout.addWidget(self.intro)
        self.empty = _label(PANEL_EMPTY, 13, hud.TEXT_DIM)
        layout.addWidget(self.empty)
        self._rows_box = QVBoxLayout()
        self._rows_box.setContentsMargins(0, 0, 0, 0)
        self._rows_box.setSpacing(6)
        layout.addLayout(self._rows_box)
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 4, 0, 0)
        self.clear_button = holo.HoloButton(CLEAR_TEXT, holo.DANGER_GHOST, size=holo.SIZE_SM)
        self.clear_button.setAccessibleName("Clear every briefing answer")
        self.clear_button.clicked.connect(lambda _checked=False: self.clearAsked.emit())
        foot.addWidget(self.clear_button)
        foot.addStretch(1)
        layout.addLayout(foot)
        self.rows: list[tuple[str, QLabel, QLabel, Any]] = []      # (key, label, verdict + when, Forget)

    def show_entries(self, entries: Sequence[PrefEntry], now: datetime, *, read_only: bool = False) -> None:
        while self.rows:
            _key, label, meta, forget = self.rows.pop()
            for widget in (label, meta, forget):
                widget.hide()
                widget.deleteLater()
        while self._rows_box.count():
            item = self._rows_box.takeAt(0)
            if item.layout() is not None:
                item.layout().deleteLater()
        shown = list(entries)[:PANEL_ROWS]
        for entry in shown:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(10)
            label = _label(entry.label or entry.key, 13, hud.TEXT_BODY)
            when = _when_verdict(entry, now)
            meta = _label(VERDICT_WORDS.get(entry.verdict, entry.verdict) + (DOT + when if when else ""), 12,
                          hud.TEXT_DIM, wrap=False)
            forget = holo.HoloButton(FORGET_TEXT, holo.GHOST, size=holo.SIZE_SM)
            forget.setAccessibleName("Forget this briefing answer")
            forget.setEnabled(not read_only)
            forget.clicked.connect(lambda _checked=False, key=entry.key: self.forgetAsked.emit(key))
            row.addWidget(label, 1)
            row.addWidget(meta)
            row.addWidget(forget)
            self._rows_box.addLayout(row)
            self.rows.append((entry.key, label, meta, forget))
        self.empty.setVisible(not shown)
        self.clear_button.setEnabled(bool(shown) and not read_only)

    def row_texts(self) -> list[tuple[str, str]]:
        """(label, verdict and when) per row (tests)."""
        return [(label.text(), meta.text()) for _key, label, meta, _forget in self.rows]


# --------------------------------------------------------------------------
# The controller
# --------------------------------------------------------------------------

class _Bridge(QObject):
    done = Signal(int, object)          # seq, (page key, Rundown | None, RundownRequest) - from the worker thread


@dataclasses.dataclass
class _Made:
    request: RundownRequest
    shown: Rundown                      # with the owner's answers applied (and Done days of this session left out)


class RundownController(QObject):
    """See the module docs. ``maker(request, cancel) -> Rundown`` runs on the worker thread (None: run_rundown with
    Ask's engine, usage log and the cache)."""

    readyChanged = Signal(str)          # the page key whose rundown is in

    def __init__(self, app: Any, *, maker: Callable[[RundownRequest, threading.Event], Rundown] | None = None) -> None:
        super().__init__(app if isinstance(app, QObject) else None)
        self.app = app
        settings = getattr(app.config, "briefing", None)
        self.enabled = bool(getattr(settings, "rundown", False))
        self.max_items = int(getattr(settings, "max_items", 5))
        self.max_questions = int(getattr(settings, "max_questions", 3))
        self.timeout_s = float(getattr(settings, "timeout_s", 90))
        data_dir = app.config.data_dir
        self.prefs = BriefingPrefs(prefs_path(data_dir), clock=app._now)
        self.cache = RundownCache(cache_path(data_dir))
        self.maker = maker
        self._bridge = _Bridge(self)
        self._bridge.done.connect(self._on_done)
        self._seq = 0
        self._running = ""                              # the page whose rundown is being made
        self._made: dict[str, _Made] = {}               # page key -> its rundown (two pages kept)
        self._hidden_days: set[str] = set()             # a packed day's Done (this session only: never kept)
        self._cancel = threading.Event()
        self._rows: dict[str, list[tuple[str, str]]] = {}   # board frame id -> per row (what, key)
        self._frames: dict[str, str] = {}               # board frame id -> its source
        self.counts: dict[str, int] = {}
        self.panel: BriefingAnswersPanel | None = None

    # ---- the rundown of a page ----------------------------------------------------------------------------------

    def current(self, briefing: Briefing | None) -> Rundown | None:
        """This page's rundown as shown (answers applied), or None (not made yet, or the rundown is off)."""
        if not self.enabled or briefing is None:
            return None
        made = self._made.get(page_key(briefing))
        return made.shown if made is not None else None

    def pending(self, briefing: Briefing | None) -> bool:
        """This page's rundown is being made now."""
        return self.enabled and briefing is not None and self._running == page_key(briefing)

    def ensure(self, briefing: Briefing | None) -> Rundown | None:
        """This page's rundown when it is in; else it is started (once per page) and None."""
        if not self.enabled or briefing is None:
            return None
        key = page_key(briefing)
        made = self._made.get(key)
        if made is not None:
            return made.shown
        if self._running == key:
            return None
        try:
            request = self._request(briefing)
        except Exception as exc:  # noqa: BLE001 - the request can't be made: Jarvis's ranking of nothing
            logger.warning("Rundown: the request was not made (%s)", type(exc).__name__)
            return None
        self._seq += 1
        seq, self._running = self._seq, key
        ask = getattr(self.app, "ask", None)
        where = "ask thread"
        if ask is None or not ask.run_side(self._job(seq, key, request, claude=True)):
            # No ask thread: Jarvis's own ranking on a thread of its own (a Claude run only ever runs on the ask
            # thread, so never beside an Ask).
            where = "own thread"
            threading.Thread(target=self._job(seq, key, request, claude=False), name="rundown", daemon=True).start()
        logger.info("Rundown: started on the %s", where)
        return None

    def _request(self, briefing: Briefing) -> RundownRequest:
        app = self.app
        view = app._prod_call("followups")
        followups = (tuple(getattr(view, "waiting", ()) or ()) + tuple(getattr(view, "owed", ()) or ())
                     if view is not None else ())
        return build_request(
            briefing, deadlines=tuple(getattr(app, "_page_deadlines", ()) or ()),
            actions=tuple(app._pending_page_actions()),
            events=calendar_entries(getattr(app, "_agenda_events", None) or ()), followups=followups,
            notes=tuple(getattr(app, "_memory_all", ()) or ()), prefs=self.prefs, now=app._now(),
            max_items=self.max_items, max_questions=self.max_questions,
            ignore_names=tuple(app.config.sections.ignore))

    def _job(self, seq: int, key: str, request: RundownRequest, *, claude: bool) -> Callable[[], None]:
        maker = self.maker
        cancel = self._cancel
        if maker is None:
            ask = getattr(self.app, "ask", None)
            planner = getattr(ask, "planner", None) if ask is not None else None
            engine = getattr(planner, "engine", None)
            usage = getattr(planner, "usage", None)
            ask_enabled = claude and ask is not None and bool(getattr(self.app.config.ask, "enabled", False))
            cache, timeout = self.cache, self.timeout_s

            def maker(req: RundownRequest, stop: threading.Event) -> Rundown:
                return run_rundown(req, engine=engine, usage=usage, ask_enabled=ask_enabled, timeout_s=timeout,
                                   cache=cache, cancel=stop)

        bridge = self._bridge

        def call() -> None:
            result: Rundown | None = None
            try:
                result = maker(request, cancel)
            except Exception as exc:  # noqa: BLE001 - a failed maker: Jarvis's own ranking
                logger.warning("Rundown: the run failed (%s)", type(exc).__name__)
                try:
                    result = fallback_rundown(request, reason="error")
                except Exception:  # noqa: BLE001
                    result = None
            if cancel.is_set():
                return
            try:
                bridge.done.emit(seq, (key, result, request))
            except RuntimeError:
                pass        # Jarvis is closing: the bridge is gone

        return call

    def _on_done(self, seq: int, payload: Any) -> None:
        if seq != self._seq:
            return
        self._running = ""
        key, rundown, request = payload
        if rundown is None:
            rundown = Rundown(say="", page_stamp=request.page_stamp, reason="error")
        self._made[key] = _Made(request, self._session(apply_prefs(rundown, self.prefs.entries())))
        while len(self._made) > 2:
            self._made.pop(next(iter(self._made)))
        logger.info("Rundown: ready (%s%s): %s", rundown.origin, f", {rundown.reason}" if rundown.reason else "",
                    rundown.counts)
        self.readyChanged.emit(key)

    def _session(self, rundown: Rundown) -> Rundown:
        """Done days of this session left out (they are never kept)."""
        if not self._hidden_days:
            return rundown
        items = tuple(item for item in rundown.items if item.key not in self._hidden_days)
        if len(items) == len(rundown.items):
            return rundown
        return dataclasses.replace(rundown, items=tuple(dataclasses.replace(item, rank=number)
                                                        for number, item in enumerate(items, start=1)))

    def _raw(self, key: str) -> Rundown | None:
        """This page's rundown before the answers: the cached Claude one, else Jarvis's ranking made again."""
        made = self._made.get(key)
        if made is None:
            return None
        if made.shown.origin == ORIGIN_CLAUDE and made.request.page_stamp:
            kept = self.cache.get(made.request.page_stamp)
            if kept is not None:
                return kept
        try:
            return fallback_rundown(dataclasses.replace(made.request, prefs=()), reason=made.shown.reason)
        except Exception as exc:  # noqa: BLE001
            logger.info("Rundown: not made again (%s)", type(exc).__name__)
            return None

    def reapply(self, *, from_raw: bool = False) -> bool:
        """The owner's answers applied again to every kept rundown (no new run). ``from_raw``: start from the
        rundown before any answer (a Forget or Clear all can bring an item back). True when one changed."""
        changed = False
        entries = self.prefs.entries()
        for key, made in self._made.items():
            base = self._raw(key) if from_raw else made.shown
            if base is None:
                continue
            shown = self._session(apply_prefs(base, entries))
            if shown != made.shown:
                made.shown = shown
                changed = True
        return changed

    def shutdown(self) -> None:
        self._cancel.set()

    # ---- the board's Briefing group --------------------------------------------------------------------------------

    def _desk(self) -> Any:
        return getattr(getattr(self.app, "look", None), "desk", None)

    def post_board(self, briefing: Briefing | None) -> bool:
        """The Briefing group on the board (built again in place when it is there). False when there is no board or
        no rundown for this page."""
        rundown = self.current(briefing)
        desk = self._desk()
        if rundown is None or desk is None or not hasattr(desk, "on_briefing"):
            return False
        entries = self.board_entries(rundown)
        ids = desk.on_briefing(entries)
        self._frames = {frame_id: source for source, frame_id in ids.items()}
        self._rows = {frame_id: rows for frame_id, rows in self._rows.items() if frame_id in self._frames}
        self.counts["posted"] = self.counts.get("posted", 0) + 1
        logger.info("Rundown: the board's Briefing group went up (%d frame(s))", len(ids))
        return True

    def board_entries(self, rundown: Rundown) -> list[tuple[str, Callable[[str], Any]]]:
        """(source, build(frame_id) -> board.frames.Built) for each frame of the group that has something to show."""
        from .board import frames as board_frames

        app = self.app
        today = app._now().replace(tzinfo=None).date()
        entries: list[tuple[str, Callable[[str], Any]]] = []
        if rundown.items:
            rows, keys = [], []
            for item in rundown.items:
                action = app._action(item.action_ref) if item.action_ref else None
                decided = action is not None and app._store.is_decided(action.id)
                acts = item_acts(item, action, decided=decided)
                waits = action is not None and not decided and action.kind in (REPLY, EMAIL) and bool(action.body)
                text = _excerpt(action.body) if waits and action is not None else item.why
                rows.append(board_frames.BriefingRow(
                    chip=item.kind.upper(), due=f"DUE {item.when.upper()}" if item.when and not item.is_day else "",
                    title=item.title, text=text, lines=item.lines, acts=acts, waits=waits))
                keys.append(("item", item.key))
            count = len(rows)
            entries.append((SOURCE_ITEMS, self._builder(
                keys, lambda frame_id, rows=rows, count=count: board_frames.from_briefing(
                    "items", rows, frame_id=frame_id, title=f"Top {count}{DOT}act on them here",
                    meta="Most important first"))))
        if rundown.questions:
            rows, keys = [], []
            for question in rundown.questions:
                acts = tuple(QUESTION_ACTS[choice] for choice in question.choices if choice in QUESTION_ACTS)
                rows.append(board_frames.BriefingRow(title=question.text, acts=acts or (ACT_YES, ACT_NOT_IMPORTANT)))
                keys.append(("question", question.key))
            count = len(rows)
            entries.append((SOURCE_QUESTIONS, self._builder(
                keys, lambda frame_id, rows=rows, count=count: board_frames.from_briefing(
                    "questions", rows, frame_id=frame_id,
                    title=f"{count_words(count).capitalize()} quick question{'' if count == 1 else 's'}"))))
        if rundown.opportunities:
            rows, keys = [], []
            for opportunity in rundown.opportunities:
                title = DOT.join(part for part in (opportunity.org, opportunity.role) if part) or opportunity.note
                text = DOT.join(part for part in (opportunity.place, opportunity.note if title != opportunity.note
                                                  else "") if part)
                rows.append(board_frames.BriefingRow(title=title, text=text,
                                                     acts=(ACT_OPEN,) if opportunity.link else ()))
                keys.append(("opportunity", opportunity.key))
            count = len(rows)
            foot = (ACT_OPEN_ALL,) if sum(1 for item in rundown.opportunities if item.link) > 1 else ()
            entries.append((SOURCE_OPPORTUNITIES, self._builder(
                keys, lambda frame_id, rows=rows, count=count, foot=foot: board_frames.from_briefing(
                    "opportunities", rows, frame_id=frame_id,
                    title=f"{count} {'opportunity' if count == 1 else 'opportunities'} worth a look", foot=foot))))
        days = [row for row in rundown.deadlines if today <= row.date <= today + timedelta(days=DAYS_AHEAD)]
        if days:
            listed = [(_day_lead(row.date, today), row.label, row.time) for row in days]
            entries.append((SOURCE_DAYS, lambda frame_id, listed=listed: board_frames.from_briefing_list(
                listed, frame_id=frame_id, title="Next 7 days", note="Full list in the Day view.")))
        if rundown.newsletters:
            listed = [(letter.source, letter.line, "") for letter in rundown.newsletters]
            entries.append((SOURCE_NEWSLETTERS, lambda frame_id, listed=listed: board_frames.from_briefing_list(
                listed, frame_id=frame_id, title="Newsletters in one line")))
        return entries

    def _builder(self, keys: list[tuple[str, str]], build: Callable[[str], Any]) -> Callable[[str], Any]:
        def built(frame_id: str) -> Any:
            self._rows[frame_id] = list(keys)
            return build(frame_id)

        return built

    # ---- a button on the group -----------------------------------------------------------------------------------

    def on_request(self, frame_id: str, row: int, act: str) -> None:
        """A button on the Briefing group (board.protocol's "briefing" request: a frame the app sent, a row index and
        a fixed word). Nothing here sends, approves or adds anything: those stay the cards' own clicks."""
        self.counts[f"act:{act}"] = self.counts.get(f"act:{act}", 0) + 1
        rows = self._rows.get(frame_id)
        if rows is None:
            logger.info("Rundown: a board button of a frame that is gone (%s)", act)
            return
        rundown = self.current(getattr(self.app, "_briefing", None))
        if rundown is None:
            return
        if act == ACT_OPEN_ALL:
            self._open_all(rundown)
            return
        if not 0 <= row < len(rows):
            logger.info("Rundown: a board button of a row that is gone (%s)", act)
            return
        what, key = rows[row]
        logger.info("Rundown: board button %s on a %s", act, what)
        if what == "item":
            item = next((item for item in rundown.items if item.key == key), None)
            if item is not None:
                self._item_act(item, act)
        elif what == "question":
            question = next((question for question in rundown.questions if question.key == key), None)
            if question is not None and act in ACT_VERDICTS:
                self._answer(question.key, question.text, ACT_VERDICTS[act])
        elif what == "opportunity":
            opportunity = next((item for item in rundown.opportunities if item.key == key), None)
            if opportunity is not None and act == ACT_OPEN and opportunity.link:
                self.open_link(opportunity.link)

    def _item_act(self, item: RundownItem, act: str) -> None:
        app = self.app
        action = app._action(item.action_ref) if item.action_ref else None
        if act in (ACT_SEND, ACT_REVIEW, ACT_EDIT):
            if action is None:
                return
            app.window.reading.open_card(action.id)       # Approvals at that card: its own Send, hold and Undo
            if act == ACT_EDIT:
                app.edit_action(action.id)                # the card's Edit dialog (it keeps changes; sends nothing)
        elif act == ACT_OPEN:
            if action is not None and action.kind == OPEN:
                app.open_action_source(action.id)
            elif item.link:
                self.open_link(item.link)
        elif act == ACT_PLAN_TOMORROW:
            app.plan_tomorrow_from_briefing()
        elif act == ACT_DONE and item.is_day:
            self._hidden_days.add(item.key)
            self.reapply()
            app.on_rundown_answered()
        elif act in ACT_VERDICTS:
            self._answer(item.key, item.title, ACT_VERDICTS[act])

    def _answer(self, key: str, label: str, verdict: str) -> None:
        if self.prefs.answer(key, label, verdict) is None:
            return
        self.reapply()
        self.refresh_panel()
        self.app.on_rundown_answered()

    def _open_all(self, rundown: Rundown) -> None:
        opened = 0
        for opportunity in rundown.opportunities:
            if opportunity.link and opened < OPEN_ALL_MAX and self.open_link(opportunity.link):
                opened += 1
        logger.info("Rundown: Open all opened %d link(s)", opened)

    def open_link(self, link: str) -> bool:
        """A link from the page, in the browser: only a public https site (actions.web_link_allowed), checked again
        here. True when it was opened."""
        url = QUrl(link, QUrl.ParsingMode.StrictMode)
        host = url.host(QUrl.ComponentFormattingOption.FullyEncoded).rstrip(".").casefold()
        if (not web_link_allowed(link) or not url.isValid() or url.scheme() != "https"
                or host != link_host(link)):
            logger.info("Rundown: not opening a link that is not a public https site")
            return False
        QDesktopServices.openUrl(url)
        return True

    # ---- Settings > Briefing times -------------------------------------------------------------------------------

    def make_panel(self) -> BriefingAnswersPanel:
        panel = BriefingAnswersPanel()
        panel.forgetAsked.connect(self._forget)
        panel.clearAsked.connect(self._clear)
        self.panel = panel
        self.refresh_panel()
        return panel

    def refresh_panel(self) -> None:
        if self.panel is not None:
            self.panel.show_entries(self.prefs.entries(), self.app._now(), read_only=self.prefs.read_only)

    def _forget(self, key: str) -> None:
        if self.prefs.forget(key):
            self.reapply(from_raw=True)
            self.app.on_rundown_answered()
        self.refresh_panel()

    def _clear(self) -> None:
        if self.prefs.clear():
            logger.info("Briefing answers: cleared")
            self.reapply(from_raw=True)
            self.app.on_rundown_answered()
        self.refresh_panel()


__all__ = ["ACT_DONE", "ACT_EDIT", "ACT_NOT_IMPORTANT", "ACT_OPEN", "ACT_OPEN_ALL", "ACT_PLAN_TOMORROW",
           "ACT_REVIEW", "ACT_SEND", "ACT_YES", "BriefingAnswersPanel", "RUNDOWN_KEY", "RundownController",
           "SOURCES", "TOPIC", "WAIT_TEXT", "heading", "item_acts", "kicker_text", "page_key", "run_rundown",
           "rundown_body", "rundown_script", "say_seconds"]
