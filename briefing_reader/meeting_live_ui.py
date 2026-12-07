"""The live meeting helper, part 5: the wiring (``[meetings] live`` on; the app makes one ``MeetingLiveUi``, like coder_ui's
one job). It owns ONE call at a time and joins the pieces the earlier parts built - the recorder's tap, the warm live speech
process (meeting_live), the live checks and the running notes (meeting_watch), the cards (meeting_cards), the final pass
(meeting_pipeline) and the MEETING screen (meeting_frames, the board's "meeting" frame) - to the Meetings controller
(meetings_ui) and the app (ui.py).

Start. The controller's ``start_recording`` asks ``start_problem`` (the live speech needs its add-on and model: missing, the
start is REFUSED with a plain line on the start card and nothing is recorded - the audio would not be kept either), makes
the record (``settings_of``), then ``begin`` builds the pipeline and hands back the recorder's tap and ``started`` lets the
worker run. Every recording is heard through the same pipeline; "Live helper" off is a plain recording (no captions, no
cards, the same words and notes). The MEETING screen is pushed to the canvas when the helper starts and never raises or
focuses Jarvis's window.

During the call. Speech has a thread of its own (meeting_live.LiveListener.run_thread); one worker thread runs
``pipeline.tick()`` - the live checks (Claude on Haiku through the owner's own Claude Code, only when a rule marked a
line, or every few minutes with "Summarise as we go") and the final pass's Claude Code started ahead - so a slow check
never holds the words up. The GUI thread pushes the screen at most ~4 times a second and only when it changed. A check's
items become waiting cards (MeetingCards.add); NOTHING is made until the owner's click on that card - except, under
``[autonomy] meetings`` (autonomy.py), a to-do and an own-calendar hold: those touch only the owner's own Notion list and
calendar and can be undone, so they are kept as they are found (``MeetingCards.keep_auto``: no guest is ever invited,
the same 10-minute Undo on the card, an ACTIVITY line "Added on my own: a to-do from the call", one entry in the
autonomy log). A card that does not go that way waits for a click as before.

End call. The recorder stops, ``pipeline.stop()`` writes the live transcript (nothing is written down again), the meeting
is "Transcript ready" at once, then (if the summary was asked) the final pass streams the summary into the screen, the
overview first, and the follow-up emails go into NEEDS YOUR OK exactly as a meeting summary's drafts do (the screen's
Send presses THAT card), then the saved list; the careful pass over kept audio (a worker, never the old child process)
comes last and replaces the transcript only when it found words.

Presses (the page's "meeting" request, the owner's click; voice never presses one): keep (with the card's invite tick),
undo, not_this, edit (an email card's own editor), invite:on / invite:off, send, end_call / stop_listening (= Stop),
open_transcript, open_meetings, open:<id>, start (opens the start card, never records), keep_transcript,
delete_transcript (asked once more, "Delete for good?", a second press within 5 seconds). A not_this may carry the owner's
optional reason (the card's "Why? I'll remember" field): once the card is declined it goes to the app's ``on_board_why``,
which keeps it as a rule or a note exactly as the Approvals card's own Why field does; never logged.

Logs: ids, kinds, counts, durations and statuses only - never a caption, a title, a name, an address or a date the owner said.
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import shutil
import threading
import time
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal

from . import autonomy, gcal, hud
from . import meeting_audio as ma
from . import meeting_cards as mcd
from . import meeting_frames as mfr
from . import meeting_live as ml
from . import meeting_pipeline as mp
from . import meeting_speech as sp
from . import meeting_watch as mw
from . import meetings as mt
from . import orb as orb_mod
from .ask import meeting_check as mc
from .ask import meeting_summary as ms
from .config import DEFAULT_ACCOUNT

logger = logging.getLogger(__name__)

FRAME_ID = mfr.FRAME_ID
PUSH_MS = 250                      # the screen is looked at this often (4 a second at most), sent only when it changed
SAVED_PUSH_MS = 2000               # the saved list is looked at this often (a send's hold ending, a keep)
TICK_S = 0.25                      # the worker's step
WORKER_JOIN_S = 8.0                # End call waits this long for a check that is still running (it is cancelled)
SAVED_AFTER_S = 12.0               # the finished summary stays this long before the saved list
DELETE_CONFIRM_S = 5.0             # "Delete for good?": the second press within this long
LEVEL_FULL = 9000                  # a 16-bit sample this loud fills a level bar
BUSY_DAYS = 14
BUSY_EVERY_S = 600.0               # the calendar's busy times are read again after this long
RECENT_ROWS = 6
LINE_PARTIAL_N = 900_000           # a caption still being said: n = this + 0 (You) / 1 (Others)

WORDS_ADDON = ("Live needs the Python add-on faster-whisper to write the call down on this PC. It is installed with "
               "your OK; Jarvis never installs it. Nothing was recorded.")
WORDS_MODEL = ("Live needs the speech model {name} ({size}) on this PC. It is downloaded only when you click Download "
               "(Settings > Talk); Jarvis never downloads it. Nothing was recorded.")
WORDS_ASK_DELETE = "Delete this meeting for good? Press Delete it now again within 5 seconds, or leave it."
WORDS_NO_SUMMARY = "The summary didn't come out. Summarise on the meeting tries again; the transcript is kept."
WORDS_KEPT = "Kept. The transcript stays until you delete it."


class _Delivery(QObject):
    """Results of a worker thread, emitted there and delivered (queued) on the GUI thread."""

    delivered = Signal(object, object)


class _Summary:
    """The final pass as it streams in (the screen's ScreenSummary, as plain fields)."""

    def __init__(self) -> None:
        self.overview = ""
        self.overview_done = False
        self.decisions: tuple[str, ...] = ()
        self.decisions_done = False
        self.actions: tuple[tuple[str, str, str], ...] = ()
        self.actions_done = False
        self.questions: tuple[str, ...] = ()
        self.questions_done = False
        self.first_ms = 0
        self.full_ms = 0


class _Call:
    """One call's state (memory only)."""

    def __init__(self, record: mt.MeetingRecord, folder: Path, request: mt.StartRequest) -> None:
        self.record = record
        self.folder = folder
        self.request = request
        self.helper = request.live_helper is True
        self.summarise = False
        self.claude = False
        self.pipeline: mp.MeetingPipeline | None = None
        self.cards: mcd.MeetingCards | None = None
        self.checker: mw.LiveChecker | None = None
        self.recorder: Any = None
        self.phase = "live"
        self.stopped = False
        self.deleted = False
        self.thread: threading.Thread | None = None
        self.stop = threading.Event()
        self.cancel = threading.Event()                  # a check or the final pass that runs is stopped at End call
        self.final_cancel = threading.Event()
        self.started_mono = 0.0
        self.ended_mono = 0.0
        self.final_seconds = 0.0
        self.partials: dict[str, str] = {}
        self.level = {mt.MIC: 0.0, mt.LOOPBACK: 0.0}
        self.flags: dict[int, str] = {}                  # caption line number -> the kind of the card it made
        self.card_line: dict[str, int] = {}
        self.invite: set[str] = set()                    # the calendar cards whose "Invite <guest> too" tick is on
        self.busy_cards: set[str] = set()                # a keep or undo is running
        self.email_ids: list[str] = []
        self.sum = _Summary()
        self.busy: list[tuple[datetime, datetime, str]] = []
        self.busy_at: float | None = None
        self.notes_sig = ""
        self.notes_version = 0
        self.note_marks: list[float] = []
        self.after = ""
        self.sig = ""


class MeetingLiveUi(QObject):
    """See the module doc. ``host``: the app (``config``, ``client`` (Notion), ``ask``, ``_calendars``, ``_senders``,
    ``_history``, ``window``, ``look``, ``meeting_own``, ``take_meeting_summary``, ``send_meeting_email``,
    ``meeting_email_state``, ``edit_action`` / ``undo_action`` / ``deny_action``, ``_jarvis``); ``controller``: the
    MeetingsController. Replaceable (tests): ``client_factory``, ``runner`` / ``locate`` / ``environ`` (Claude),
    ``notion``, ``calendar_for``, ``transcriber_factory``, ``board_getter``, ``missing`` (what the live speech lacks);
    ``inline`` runs the workers' calls at once on the GUI thread and starts no thread or timer (the test drives
    ``step()`` and ``push()``)."""

    def __init__(self, host: Any, controller: Any, *, inline: bool = False,
                 clock: Callable[[], float] = time.monotonic, now: Callable[[], datetime] = datetime.now,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.host = host
        self.controller = controller
        self.config = host.config
        self.inline = bool(inline)
        self._clock = clock
        self._now = now
        self.client_factory: Callable[..., Any] = ml.live_client
        self.runner: Any = None
        self.locate: Any = None
        self.environ: Any = None
        self.notion: Any = None
        self.calendar_for: Callable[[str], Any] = self._default_calendar
        self.transcriber_factory: Callable[[], Any] = self._default_transcriber
        self.board_getter: Callable[[], Any] = self._default_board
        self.missing: Callable[[], str] = self._missing
        self.counts: dict[str, int] = {}
        self._call: _Call | None = None
        self._pending: _Call | None = None
        self._visible = False                    # the MEETING screen is wanted on the canvas
        self._sent = False
        self._sig = ""
        self._orb_on = False
        self._orb_before = ""
        self._delete_armed = 0.0
        self._closed = False
        self._pool: concurrent.futures.ThreadPoolExecutor | None = None
        self._futures: set[concurrent.futures.Future[Any]] = set()    # work still on the workers (join waits for it)
        self._delivery = _Delivery(self)
        self._delivery.delivered.connect(self._deliver)
        self._timer = QTimer(self)
        self._timer.setInterval(PUSH_MS)
        self._timer.timeout.connect(self.push)
        controller.meetingDeleted.connect(self.on_deleted)

    # ---- what is on ----------------------------------------------------------------------------------------------

    def on(self) -> bool:
        cfg = self.config.meetings
        return bool(cfg.enabled and cfg.live) and not self._closed

    def _count(self, word: str) -> None:
        self.counts[word] = self.counts.get(word, 0) + 1

    def device_word(self) -> str:
        """"cpu" or "gpu": where the speech is written down (the start card says so)."""
        return "cpu" if getattr(self.config.meetings, "device", "auto") == "cpu" else "gpu"

    def ask_ready(self) -> bool:
        """The owner's own Claude Code can be asked (Ask Jarvis is on)."""
        return bool(getattr(self.config.ask, "enabled", False)) and getattr(self.host, "ask", None) is not None

    def claude_on(self) -> bool:
        """The live checks and the running notes may use Claude (``[meetings] live_claude``)."""
        return bool(self.config.meetings.live_claude) and self.ask_ready()

    def settings_of(self, request: mt.StartRequest) -> dict[str, Any]:
        """What the record keeps of this call's settings (flags and short words, no text)."""
        return {"helper": request.live_helper, "summarise": bool(request.summarise),
                "model": str(self.config.meetings.live_model), "claude": self.claude_on()}

    # ---- the start: refused when the speech is not there --------------------------------------------------------------

    def _live_model(self) -> sp.SpeechModel:
        return sp.SPEECH_MODELS.get(self.config.meetings.live_model) or sp.SPEECH_MODELS[ml.LIVE_MODEL]

    def _missing(self) -> str:
        """"addon", "model" or "" (the live speech can be served). The model is never downloaded here."""
        controller = self.controller
        if controller.speech_missing():
            return "addon"
        model = self._live_model()
        return "" if sp.model_ready(sp.model_dir(controller.models, model), model) else "model"

    def problem_code(self, request: mt.StartRequest | None = None) -> str:
        return self.missing()

    def start_problem(self, request: mt.StartRequest | None = None) -> str:
        """The plain line the start card shows when the live speech can't be served ("" when it can): the start is
        refused (nothing recorded - with no audio kept the call would be lost)."""
        code = self.missing()
        if code == "addon":
            return WORDS_ADDON
        if code:
            model = self._live_model()
            return WORDS_MODEL.format(name=model.name, size=model.size_text)
        return ""

    # ---- begin: the pipeline of one call ------------------------------------------------------------------------------

    def _own(self, alias: str) -> tuple[str, ...]:
        """The owner's own addresses, the meeting account's sending address first (recipients.review's sender)."""
        try:
            allowed = tuple(sorted(self.host.meeting_own()))
        except Exception as exc:  # noqa: BLE001 - unknown: none known
            logger.info("Meeting live: the owner's addresses were not read (%s)", type(exc).__name__)
            allowed = ()
        sender = ""
        try:
            handle = (getattr(self.host, "_senders", None) or {}).get(alias)
            getter = getattr(handle, "from_address", None)
            sender = str(getter() or "") if callable(getter) else ""
        except Exception:  # noqa: BLE001 - that one stays unknown
            sender = ""
        return tuple(([sender.casefold()] if sender else []) + [a for a in allowed if a.casefold() != sender.casefold()])

    def _default_calendar(self, alias: str) -> Any:
        return (getattr(self.host, "_calendars", None) or {}).get(alias or DEFAULT_ACCOUNT)

    def _default_transcriber(self) -> Any:
        model = sp.MEETING_MODEL
        return sp.FasterWhisperTranscriber(sp.model_dir(self.controller.models, model),
                                           device=getattr(self.config.meetings, "device", "auto"))

    def begin(self, record: mt.MeetingRecord, request: mt.StartRequest) -> Callable[[str, bytes], Any]:
        """The pipeline of this call; returns the recorder's tap. Raises when it can't be made (the controller then
        deletes the empty meeting)."""
        cfg = self.config.meetings
        folder = self.controller.store.folder(record.id)
        call = _Call(record, folder, request)
        call.claude = self.claude_on()
        call.summarise = bool(request.summarise) and self.ask_ready()
        alias = record.alias or DEFAULT_ACCOUNT
        own = self._own(alias)
        guests = tuple(ms.MeetingGuest(name, address) for name, address in record.invite) if record.linked else ()
        labels = ms.guest_labels(guests, own)
        job = mc.LiveJob(record.id, record.shown_title(), record.kind, labels, notes_on=call.summarise,
                         time_zone=_zone())
        data_dir = Path(self.config.data_dir)
        usage = getattr(getattr(self.host, "ask", None), "usage", None)
        common: dict[str, Any] = dict(ask_config=self.config.ask, data_dir=data_dir, folder=folder, usage=usage,
                                      runner=self.runner, environ=self.environ, locate=self.locate,
                                      clock=self._clock, wall=self._now)
        client = self.client_factory(self.controller.models, cfg.live_model, cfg.device)
        checker = mw.LiveChecker(job, busy=lambda c=call: self._busy_of(c), claude_on=call.claude,
                                 cards_on=call.helper, **common)
        final = mp.FinalPass(record.id, **common) if self.ask_ready() else None
        notion = self.notion if self.notion is not None else getattr(self.host, "client", None)
        cards = mcd.MeetingCards(record.id, folder, checker=checker, notion=notion,
                                 calendar=self.calendar_for(alias), todo_database=self._todo_database(),
                                 wall=self._now, own=own, labels=labels, history=getattr(self.host, "_history", None),
                                 trusted_domains=tuple(getattr(self.config.actions, "trusted_domains", ()) or ()))
        pipeline = mp.MeetingPipeline(record, folder, client, checker=checker, final=final, clock=self._clock,
                                      on_line=lambda line, c=call: self._on_line(c, line),
                                      on_partial=lambda channel, words, c=call: self._on_partial(c, channel, words))
        call.pipeline, call.cards, call.checker = pipeline, cards, checker
        self._pending = call
        logger.info("Meeting live %s: begins (helper: %s, summary: %s, audio kept: %s, claude: %s, %s)", record.id,
                    call.helper, call.summarise, record.audio_kept, call.claude, self.device_word())
        return lambda channel, data, c=call: self._tap(c, channel, data)

    def _todo_database(self) -> str:
        return str(getattr(getattr(self.config, "todo", None), "notion_database", "") or "")

    def abort(self, meeting_id: str) -> None:
        """The recorder could not start: the pipeline made for it is let go."""
        call, self._pending = self._pending, None
        if call is not None and call.record.id == meeting_id and call.pipeline is not None:
            call.pipeline.close()

    def started(self, recorder: Any, request: mt.StartRequest) -> None:
        """The recorder runs: the worker starts and the MEETING screen comes up (only with the helper on)."""
        call, self._pending = self._pending, None
        if call is None:
            return
        old = self._call
        self._call = call
        call.recorder = recorder
        call.started_mono = self._clock()
        self._delete_armed = 0.0
        if old is not None and old is not call:
            old.stop.set()
        if not self.inline:
            call.pipeline.listener.run_thread()
            call.thread = threading.Thread(target=self._run, args=(call,), name="meeting-live-ui", daemon=True)
            call.thread.start()
            self._timer.start()
        if call.helper:
            self._visible = True
            self.push(force=True)
        self._sync_orb()

    # ---- the call: speech, checks, cards -------------------------------------------------------------------------------

    def _tap(self, call: _Call, channel: str, data: bytes) -> None:
        """The recorder's tap (its thread): the level bars, and the audio to the pipeline."""
        try:
            level = min(1.0, ma.peak(data) / LEVEL_FULL)
            if level > call.level.get(channel, 0.0):
                call.level[channel] = level
        except Exception:  # noqa: BLE001 - the bars are for show
            pass
        call.pipeline.feed(channel, data)

    def _on_line(self, call: _Call, line: Any) -> None:
        call.partials.pop(getattr(line, "channel", ""), None)

    def _on_partial(self, call: _Call, channel: str, words: str) -> None:
        call.partials[channel] = words

    def _run(self, call: _Call) -> None:
        while not call.stop.wait(TICK_S):
            self.step(call)

    def step(self, call: _Call | None = None) -> Any:
        """One worker step (the worker thread's loop body; a test calls it): a live check when one is due, the final
        pass's Claude Code started ahead when it is time. Its items become waiting cards. Never raises."""
        call = call or self._call
        if call is None or call.pipeline is None or call.stopped:
            return None
        try:
            outcome = call.pipeline.tick(call.cancel)
        except Exception as exc:  # noqa: BLE001 - one step failing never ends a call
            logger.warning("Meeting live %s: a step failed (%s)", call.record.id, type(exc).__name__)
            return None
        if outcome is not None:
            self._take_outcome(call, outcome)
        return outcome

    def _take_outcome(self, call: _Call, outcome: Any) -> None:
        for item in outcome.items:
            try:
                card = call.cards.add(item)
            except Exception as exc:  # noqa: BLE001 - a card that can't be made is skipped
                logger.warning("Meeting live %s: a card could not be made (%s)", call.record.id, type(exc).__name__)
                continue
            if card is None:
                continue
            number = self._line_of(call, item)
            if number:
                call.card_line[card.id] = number
                call.flags[number] = card.kind
            self._auto_keep(call, card)

        if outcome.notes_added or outcome.notes_dropped:
            call.note_marks.append(call.checker.notes.upto)

    def _auto_keep(self, call: _Call, card: mcd.MeetingCard) -> None:
        """Under ``[autonomy] meetings`` keep a new to-do or own-calendar hold at once, on a worker (never an invite; a card
        that cannot go that way is waiting again, untouched). Called on the worker thread that found the card."""
        cards = call.cards
        if cards is None or not autonomy.allowed(self.config, autonomy.MEETINGS) or card.id in call.invite:
            return
        if card.kind == mcd.KIND_EMAIL or not cards.can_keep_auto(card):
            return
        call.busy_cards.add(card.id)
        self._submit(lambda: cards.keep_auto(card.id), lambda _r: self._auto_done(call, card.id))

    def _auto_done(self, call: _Call, card_id: str) -> None:
        """A card kept on its own is in (GUI thread): the log and ACTIVITY say so; the card shows its Undo."""
        call.busy_cards.discard(card_id)
        card = call.cards.get(card_id) if call.cards is not None else None
        if card is not None and card.status == mcd.STATUS_KEPT and card.fields.get("auto") == "kept":
            logger.info("Meeting live %s: card %s kept on its own", call.record.id, card.id)
            log = getattr(self.host, "_al", None)
            try:
                if log is not None:
                    log.record(f"meeting:{card.id}", autonomy.MEETINGS, card.title, self._now())
                what = "a to-do" if card.kind == mcd.KIND_TODO else "a hold on your calendar"
                self.host._activity(hud.TAG_DONE, f"Added on my own: {what} from the call",   # noqa: SLF001
                                    "Undo on its card")
            except Exception as exc:  # noqa: BLE001 - the card stands; only the note is lost
                logger.info("Meeting live: the note of a card kept on its own was not made (%s)", type(exc).__name__)
        self._sweep_deleted(call)
        self.push(force=True)

    @staticmethod
    def _line_of(call: _Call, item: Any) -> int:
        """The caption line a card came from: the newest line that holds the words the item was made from; else the last
        line that ends by the time the check had read to (0: none)."""
        lines = list(call.pipeline.listener.lines)
        quote = _plain(getattr(item, "based_on", ""))
        if quote:
            for index in range(len(lines), 0, -1):
                if quote in _plain(lines[index - 1].text):
                    return index
        found = 0
        for index, line in enumerate(lines, start=1):
            if line.end <= item.call_at + 0.5:
                found = index
        return found

    # busy times (the calendar the app already reads; never the owner's own address)

    def _busy_of(self, call: _Call) -> list[tuple[datetime, datetime]]:
        """The next 14 days' busy times for the live checks (naive local times), read again every ten minutes."""
        now = self._clock()
        if call.busy_at is None or now - call.busy_at >= BUSY_EVERY_S:
            call.busy_at = now
            call.busy = self._read_busy(call)
        return [(start, end) for start, end, _title in call.busy]

    def _read_busy(self, call: _Call) -> list[tuple[datetime, datetime, str]]:
        calendar = self.calendar_for(call.record.alias or DEFAULT_ACCOUNT)
        lister = getattr(calendar, "list_events", None)
        if not callable(lister):
            return []
        wall = self._now()
        try:
            events = lister(wall, wall + timedelta(days=BUSY_DAYS))
        except Exception as exc:  # noqa: BLE001 - not signed in, offline: no busy times
            logger.info("Meeting live %s: the calendar's busy times were not read (%s)", call.record.id,
                        type(exc).__name__)
            return []
        busy = []
        for event in events or ():
            if event.start is None or event.end is None or getattr(event, "declined", False) \
                    or getattr(event, "free", False):
                continue
            busy.append((_naive(event.start), _naive(event.end), str(getattr(event, "title", "") or "")))
        return busy

    # ---- the screen ---------------------------------------------------------------------------------------------------

    def _board(self) -> Any:
        try:
            return self.board_getter()
        except Exception as exc:  # noqa: BLE001 - no board: the screen can't show
            logger.info("Meeting live: no board (%s)", type(exc).__name__)
            return None

    def _default_board(self) -> Any:
        desk = getattr(getattr(self.host, "look", None), "desk", None)
        return desk.ensure_board() if desk is not None else None

    def _reading(self) -> Any:
        return getattr(getattr(self.host, "window", None), "reading", None)

    def state(self) -> mfr.MeetingScreen:
        """The call as the screen shows it (see meeting_frames.MeetingScreen)."""
        call = self._call
        if call is None or call.pipeline is None:
            return mfr.MeetingScreen(phase="idle", recent=self._recent(None))
        record = call.record
        listener = call.pipeline.listener
        phase = call.phase
        lines = list(listener.lines)
        shown = [mfr.ScreenLine(index, line.speaker, line.text, line.start, call.flags.get(index, ""))
                 for index, line in enumerate(lines, start=1)]
        seconds = self._seconds(call)
        if phase == "live":
            for channel, words in list(call.partials.items()):
                if words:
                    shown.append(mfr.ScreenLine(LINE_PARTIAL_N + (1 if channel == mt.LOOPBACK else 0),
                                                listener.speakers.get(channel, "You"), words, seconds, "", True))
        cards = self._screen_cards(call, seconds)
        mic, call_level = call.level[mt.MIC], call.level[mt.LOOPBACK]
        call.level[mt.MIC] = call.level[mt.LOOPBACK] = 0.0
        stored = self.controller.store.load(record.id) or record
        kept = bool(stored.kept)
        return mfr.MeetingScreen(
            phase=phase, meeting_id=record.id, title=record.shown_title(), seconds=seconds,
            booked=self._booked(record), listening=self._listening(call, lines), lag_ms=lines[-1].lag_ms if lines else 0,
            mic=mic, call=call_level, device=self._device_of(call), audio_kept=bool(record.audio_kept),
            lines=shown, cards=cards, markers=self._markers(call, cards), notes=self._notes(call),
            summary=self._screen_summary(call) if phase in ("ending", "done") else None, kept=kept,
            delete_on=_day_words(record.started_at + timedelta(days=mt.TEXT_DAYS)) if record.started_at else "",
            recent=self._recent(call) if phase == "saved" else (), disabled=self._disabled(call))

    def _seconds(self, call: _Call) -> float:
        if call.phase == "live" and not call.stopped:
            try:
                return float(call.recorder.elapsed()) if call.recorder is not None else 0.0
            except Exception:  # noqa: BLE001
                return 0.0
        return call.final_seconds

    @staticmethod
    def _booked(record: mt.MeetingRecord) -> float:
        if record.scheduled_start is None or record.scheduled_end is None:
            return 0.0
        try:
            return max(0.0, (record.scheduled_end - record.scheduled_start).total_seconds())
        except TypeError:
            return 0.0

    def _listening(self, call: _Call, lines: list[Any]) -> str:
        listener = call.pipeline.listener
        if listener.state != ml.ST_LISTENING:
            return listener.state if listener.state in mfr.LISTENING else "listening"
        return "starting" if not lines and listener.pieces == 0 and self._seconds(call) < 3.0 else "listening"

    def _device_of(self, call: _Call) -> str:
        said = str(getattr(call.pipeline.listener.client, "device", "") or "")
        if said:
            return "cpu" if said == "cpu" else "gpu"
        return self.device_word()

    def _disabled(self, call: _Call) -> frozenset[str]:
        off = set()
        if call.phase in ("done", "saved") and not self.controller.store.transcript_path(call.record.id).is_file():
            off.add("open_transcript")
        return frozenset(off)

    # the cards

    def _screen_cards(self, call: _Call, seconds: float) -> list[mfr.ScreenCard]:
        out: list[mfr.ScreenCard] = []
        if call.cards is None:
            return out
        for card in call.cards.cards():
            made = self._screen_card(call, card)
            if made is not None:
                out.append(made)
        return out

    def _screen_card(self, call: _Call, card: mcd.MeetingCard) -> mfr.ScreenCard | None:
        fields = card.fields
        number = call.card_line.get(card.id, -1)
        common: dict[str, Any] = dict(id=card.id, kind=card.kind, title=card.title, line=number, call_at=card.call_at,
                                      note=card.message)
        if card.kind == mcd.KIND_EMAIL:
            return self._email_card(call, card, common)
        status = card.status if card.status in mfr.STATUSES else "waiting"
        undo = (card.status == mcd.STATUS_KEPT and bool(card.made_id) and fields.get("existed") is not True
                and call.cards._within_window(card))  # noqa: SLF001 - the window the cards' Undo itself uses
        if card.kind == mcd.KIND_TODO:
            return mfr.ScreenCard(status=status, detail=_due_words(fields.get("due")), quote=str(fields.get("based_on") or ""),
                                  undo=undo, **common)
        start, end = card.start, mcd._moment(fields.get("end"))  # noqa: SLF001
        if start is None:
            return None
        end = end or start + timedelta(minutes=30)
        guest = self._first_guest(call, fields.get("guests"))
        first, last = _strip_of(start)
        busy = []
        clash = ""
        for b_start, b_end, title in call.busy:
            if b_start.date() != start.date() and b_end.date() != start.date():
                continue
            lo, hi = _minutes(b_start, start), _minutes(b_end, start)
            busy.append((max(lo, first), min(hi, last)))
            if not clash and b_start < _naive(end) and b_end > _naive(start):
                clash = title or "a busy time"
        if fields.get("clash") is True and not clash:
            clash = "a busy time"
        return mfr.ScreenCard(status=status, detail=f"{_day_words(start)} {_clock(start)} to {_clock(end)}",
                              quote=str(fields.get("based_on") or ""), undo=undo, day=_day_words(start),
                              start_min=_minutes(start, start), end_min=_minutes(end, start), strip=(first, last),
                              busy=tuple(b for b in busy if b[1] > b[0]), clash=clash,
                              guest=guest, invite=card.id in call.invite and bool(guest), **common)

    def _first_guest(self, call: _Call, labels: Any) -> str:
        """The first name on the "Invite <name> too" tick: a guest of the invite who has an address (never the owner's)."""
        known = call.cards.labels
        for label in labels or ():
            guest = known.get(label)
            if guest is not None and guest.address and not any(
                    guest.address.casefold() == mine.casefold() for mine in call.cards.own):
                return str(label).split()[0] if str(label).split() else ""
        return ""

    def _email_card(self, call: _Call, card: mcd.MeetingCard, common: dict[str, Any]) -> mfr.ScreenCard:
        action = call.cards.email_action(card.id)
        status, undo, tag = "waiting", False, ""
        if action is not None:
            try:
                status, undo, tag = self.host.meeting_email_state(card.id)
            except Exception as exc:  # noqa: BLE001 - unknown: it waits
                logger.info("Meeting live %s: an email card's state was not read (%s)", call.record.id,
                            type(exc).__name__)
        names = []
        for address in card.fields.get("to") or ():
            for label, guest in call.cards.labels.items():
                if guest.address.casefold() == str(address).casefold():
                    names.append(label)
        first = names[0].split()[0] if names and names[0].split() else ""
        return mfr.ScreenCard(status=status if status in mfr.STATUSES else "waiting", undo=undo,
                              to=", ".join(names), tag=tag, subject=str(card.fields.get("subject") or ""),
                              body=str(card.fields.get("body") or ""), send_name=first, **common)

    def _markers(self, call: _Call, cards: list[mfr.ScreenCard]) -> list[mfr.ScreenMarker]:
        marks = [mfr.ScreenMarker(at, "notes") for at in call.note_marks]
        for card in cards:
            kind = card.kind if card.kind in ("todo", "calendar", "email") else "todo"
            status = card.status if card.status in ("waiting", "kept") else ""
            marks.append(mfr.ScreenMarker(card.call_at, kind, status))
        return sorted(marks, key=lambda mark: mark.at)

    def _notes(self, call: _Call) -> mfr.ScreenNotes:
        checker = call.checker
        if checker is None or not checker.job.notes_on:
            return mfr.ScreenNotes()
        notes = list(checker.notes.notes)
        kept = [card.title for card in call.cards.cards() if card.kind == mcd.KIND_TODO
                and card.status == mcd.STATUS_KEPT]
        topics = tuple(n.text for n in notes if n.kind == "topic")
        decisions = tuple(n.text for n in notes if n.kind == "decision")
        todos = tuple((n.text, any(mc.same_title(n.text, title) for title in kept)) for n in notes if n.kind == "todo")
        questions = tuple(n.text for n in notes if n.kind == "question")
        signature = json.dumps([topics, decisions, todos, questions], sort_keys=True)
        if signature != call.notes_sig:
            call.notes_sig = signature
            call.notes_version += 1
        return mfr.ScreenNotes(topics, decisions, todos, questions, float(checker.notes.upto), call.notes_version)

    def _screen_summary(self, call: _Call) -> mfr.ScreenSummary:
        s = call.sum
        since = s.full_ms or int(max(0.0, self._clock() - call.ended_mono) * 1000)
        return mfr.ScreenSummary(s.overview, s.overview_done, s.decisions, s.decisions_done, s.actions, s.actions_done,
                                 s.questions, s.questions_done, since, s.first_ms, s.full_ms)

    def _recent(self, call: _Call | None) -> list[mfr.ScreenMeeting]:
        rows = []
        for record in self.controller.store.list()[:RECENT_ROWS]:
            if record.status == mt.STATUS_RECORDING:
                continue
            tags: list[tuple[str, str]] = []
            if record.status == mt.STATUS_SUMMARY_READY:
                tags.append(("Summary", "ok"))
            cards = mcd.load_cards(self.controller.store.folder(record.id))
            kept = sum(1 for card in cards if card.status == mcd.STATUS_KEPT)
            waiting = sum(1 for card in cards if card.status in (mcd.STATUS_WAITING, mcd.STATUS_FAILED))
            if kept:
                tags.append((f"{kept} kept", "ok"))
            if waiting:
                tags.append((f"{waiting} waiting", "am"))
            if record.kept:
                tags.append(("Kept", "ok"))
            started = record.started_at
            rows.append(mfr.ScreenMeeting(
                record.id, _day_words(started) if started else "", _clock(started) if started else "",
                record.shown_title(), int(round(record.duration_s / 60.0)), tuple(tags[:5]),
                new=call is not None and call.record.id == record.id))
        return rows

    def view(self) -> dict[str, Any]:
        """The screen as the board's message."""
        return mfr.from_live(self.state(), now=time.time())

    def push(self, force: bool = False) -> bool:
        """The screen as it is now to the board, when it differs from what the board has (the push timer, a press, a
        change). Nothing is sent while the screen is not wanted. Never raises the window or takes the focus."""
        if self._closed or not self._visible:
            return False
        call = self._call
        if call is not None and not call.helper and call.phase == "live":
            return False                                   # a plain recording shows no screen
        try:
            message = self.view()
        except Exception as exc:  # noqa: BLE001 - the screen never stops a call
            logger.warning("Meeting live: the screen was not built (%s)", type(exc).__name__)
            return False
        want_ms = SAVED_PUSH_MS if call is not None and call.phase == "saved" else PUSH_MS
        if self._timer.interval() != want_ms:
            self._timer.setInterval(want_ms)
        signature = json.dumps(message, sort_keys=True)
        if signature == self._sig and not force:
            return False
        board = self._board()
        if board is None:
            return False
        try:
            taken = bool(board.apply(message))
        except Exception as exc:  # noqa: BLE001 - the board never stops a call
            logger.info("Meeting live: the screen was not sent (%s)", type(exc).__name__)
            taken = False
        if taken:
            self._sig, self._sent = signature, True
            self._count("sent")
        else:
            self._count("refused")
        self._sync_orb()
        return taken

    def _remove(self) -> None:
        if not self._sent:
            return
        self._sent, self._sig = False, ""
        board = self._board()
        if board is None:
            return
        try:
            board.apply({"type": "remove", "id": FRAME_ID})
        except Exception as exc:  # noqa: BLE001
            logger.info("Meeting live: the screen was not taken away (%s)", type(exc).__name__)

    def _sync_orb(self) -> None:
        reading = self._reading()
        if reading is None or not hasattr(reading, "set_task_look"):
            return
        call = self._call
        want = bool(self._visible and call is not None and call.cards is not None and call.phase == "live"
                    and any(card.status == mcd.STATUS_WAITING for card in call.cards.cards()))
        if want and not self._orb_on:
            self._orb_on = True
            self._orb_before = str(getattr(reading, "_task_look", "") or "")
            reading.set_task_look(orb_mod.NEEDS)
        elif not want and self._orb_on:
            self._orb_on = False
            reading.set_task_look(self._orb_before)

    def go_meeting(self) -> bool:
        """The canvas's MEETING button: the screen (the call, the summary, or the list of meetings); pressed again on the
        list it goes."""
        if self._closed:
            return False
        self._count("go")
        call = self._call
        phase = call.phase if call is not None and call.helper else "idle"
        if self._visible and self._sent and phase in ("idle", "saved"):
            self._visible = False
            self._remove()
            self._sync_orb()
            return True
        self._visible = True
        self.push(force=True)
        return True

    # ---- End call --------------------------------------------------------------------------------------------------

    def owns(self, meeting_id: str) -> bool:
        call = self._call
        return call is not None and call.record.id == meeting_id and not call.stopped

    def on_stopped(self, reason: str) -> None:
        """The recorder stopped (the controller, GUI thread): the words are made whole on a worker, then the summary and
        the careful pass follow. Nothing is written down again from audio."""
        call = self._call
        if call is None or call.stopped:
            return
        call.stopped = True
        call.ended_mono = self._clock()
        try:
            call.final_seconds = float(call.recorder.elapsed()) if call.recorder is not None else 0.0
        except Exception:  # noqa: BLE001
            call.final_seconds = 0.0
        asked = bool(call.record.summary_asked) and call.pipeline.final is not None
        call.phase = "ending" if asked else "saved"
        call.stop.set()
        call.cancel.set()
        logger.info("Meeting live %s: end call (%s, summary: %s)", call.record.id, reason, asked)
        self.push(force=True)
        self._submit(lambda: self._finish_work(call), lambda result: self._after_finish(call, result))

    def _finish_work(self, call: _Call) -> str:
        thread = call.thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(WORKER_JOIN_S)
        _transcript, after = call.pipeline.stop()
        return after

    def _after_finish(self, call: _Call, result: Any) -> None:
        if self._closed:
            return
        if isinstance(result, BaseException):
            logger.warning("Meeting live %s: the transcript could not be finished (%s)", call.record.id,
                           type(result).__name__)
            result = mp.AFTER_DONE
        call.after = str(result)
        self._sweep_deleted(call)
        if call.deleted:
            return
        store = self.controller.store
        status = mt.STATUS_TRANSCRIBED if store.transcript_path(call.record.id).is_file() else mt.STATUS_FAILED
        store.update(call.record.id, status=status, progress=100 if status == mt.STATUS_TRANSCRIBED else 0,
                     error="" if status == mt.STATUS_TRANSCRIBED else sp.ERR_WORKER)
        logger.info("Meeting live %s: transcript ready (%s)", call.record.id, status)
        self.controller.refresh()
        if call.phase == "ending" and status == mt.STATUS_TRANSCRIBED:
            store.update(call.record.id, status=mt.STATUS_SUMMARISING, summary_error="")
            self.controller.refresh()
            self._submit(lambda: self._final_work(call), lambda outcome: self._after_final(call, outcome))
        else:
            call.phase = "saved"
            self.push(force=True)
            self._careful(call)

    def _final_work(self, call: _Call) -> Any:
        pipeline = call.pipeline
        if pipeline.final is None:
            return mp.FinalOutcome(failure="no_claude")
        job = _job_of(self.controller.store, call.record)
        return pipeline.final.run(pipeline.final_job(job), ended_at=call.ended_mono,
                                  owner=str(getattr(self.config.assistant, "address", "") or ""), own=call.cards.own,
                                  zone=_zone(), on_section=lambda k, v, c: self._on_section(call, k, v, c),
                                  cancel=call.final_cancel)

    def _on_section(self, call: _Call, key: str, value: Any, complete: bool) -> None:
        """A part of the summary as it streams in (the final pass's thread): the overview grows first."""
        s = call.sum
        if key == "overview" and isinstance(value, str):
            if not s.first_ms and value:
                s.first_ms = int(max(0.0, self._clock() - call.ended_mono) * 1000)
            s.overview, s.overview_done = value, bool(complete)
        elif key == "decisions" and isinstance(value, list):
            s.decisions, s.decisions_done = tuple(str(item) for item in value), True
        elif key == "action_items" and isinstance(value, list):
            s.actions, s.actions_done = tuple(_streamed_action(item) for item in value if isinstance(item, dict)), True
        elif key == "open_questions" and isinstance(value, list):
            s.questions, s.questions_done = tuple(str(item) for item in value), True
        if self.inline:
            self.push()                                    # tests: the streamed parts are seen as they come

    def _after_final(self, call: _Call, outcome: Any) -> None:
        if self._closed:
            return
        self._sweep_deleted(call)
        if call.deleted:
            return
        store = self.controller.store
        if isinstance(outcome, BaseException) or outcome is None:
            outcome = mp.FinalOutcome(failure="error")
        if outcome.ok:
            summary = outcome.summary
            s = call.sum
            s.overview, s.overview_done = summary.overview, True
            s.decisions, s.decisions_done = tuple(summary.decisions), True
            s.questions, s.questions_done = tuple(summary.questions), True
            s.actions, s.actions_done = self._summary_actions(call, summary), True
            s.first_ms = outcome.first_ms if outcome.first_ms is not None else outcome.full_ms
            s.full_ms = outcome.full_ms
            store.update(call.record.id, status=mt.STATUS_SUMMARY_READY, summary_error="")
            self._email_cards(call, summary)
            call.phase = "done"
            if not self.inline:
                QTimer.singleShot(int(SAVED_AFTER_S * 1000), lambda: self.to_saved(call))
        else:
            store.update(call.record.id, status=mt.STATUS_TRANSCRIBED, summary_error=str(outcome.failure or "error")[:40])
            logger.info("Meeting live %s: no summary (%s)", call.record.id, str(outcome.failure or "error")[:40])
            call.phase = "saved"
            self._tell(WORDS_NO_SUMMARY)
        self.controller.refresh()
        self.controller.summaryChanged.emit(call.record.id)
        self.push(force=True)
        self._careful(call)

    def to_saved(self, call: _Call | None = None) -> None:
        """The finished summary gives way to the saved list (the timer, or a test)."""
        call = call or self._call
        if call is not None and call is self._call and call.phase == "done" and not self._closed:
            call.phase = "saved"
            self.push(force=True)

    def _summary_actions(self, call: _Call, summary: ms.MeetingSummary) -> tuple[tuple[str, str, str], ...]:
        """The checked summary's action items with their tags: in your to-dos / on your calendar (a kept card of that
        call), or waiting for your click."""
        items = []
        cards = call.cards.cards()
        for item in summary.actions:
            tag = ""
            for card in cards:
                if card.kind not in (mcd.KIND_TODO, mcd.KIND_CALENDAR) or not mc.same_title(item.what, card.title):
                    continue
                if card.status == mcd.STATUS_KEPT:
                    tag = "todo" if card.kind == mcd.KIND_TODO else "calendar"
                elif card.status in (mcd.STATUS_WAITING, mcd.STATUS_FAILED) and not tag:
                    tag = "waiting"
            who = "You" if item.mine else item.who
            due = _due_words(item.due)
            items.append((item.what, " · ".join(part for part in (who, due) if part), tag))
        return tuple(items)

    def _email_cards(self, call: _Call, summary: ms.MeetingSummary) -> None:
        """The follow-up emails: the existing send cards in NEEDS YOUR OK (through the same path as a meeting summary's
        drafts) and on the screen. Nothing is sent here."""
        record = call.record
        if not record.linked:
            return
        alias = record.alias or DEFAULT_ACCOUNT
        senders = getattr(self.host, "_senders", None) or {}
        try:
            made = call.cards.email_cards(summary, alias=alias, aliases=tuple(self.config.accounts),
                                          can_send=alias in senders, now=self._now(),
                                          link_hosts=tuple(getattr(self.config.actions, "link_hosts", ()) or ()),
                                          call_at=call.final_seconds)
        except Exception as exc:  # noqa: BLE001 - no email cards; the summary stands
            logger.warning("Meeting live %s: the follow-up cards could not be made (%s)", record.id, type(exc).__name__)
            return
        actions = [action for action in (call.cards.email_action(card.id) for card in made) if action is not None]
        call.email_ids = [card.id for card in made]
        try:
            self.host.take_meeting_summary(record.id, summary, actions)
        except Exception as exc:  # noqa: BLE001 - the cards stay on this screen
            logger.warning("Meeting live %s: the follow-up cards were not queued (%s)", record.id, type(exc).__name__)

    def _careful(self, call: _Call) -> None:
        """The careful pass (the audio was kept): last, on a worker; it replaces the transcript quietly only when it found
        words, and the open recap is told."""
        if call.after != mp.AFTER_CAREFUL or call.deleted or self._closed:
            return
        if not self.controller.ready_to_write():
            logger.info("Meeting live %s: careful pass not run (the speech model or add-on is missing)", call.record.id)
            return

        def work() -> bool:
            transcriber = self.transcriber_factory()
            try:
                return mp.careful_pass(call.folder, transcriber, call.record)
            finally:
                del transcriber

        def done(result: Any) -> None:
            self._sweep_deleted(call)
            if result is True and not call.deleted and not self._closed:
                self.controller.summaryChanged.emit(call.record.id)

        self._submit(work, done)

    def _sweep_deleted(self, call: _Call) -> None:
        """A meeting deleted while a worker still ran leaves nothing behind (a late file is removed again)."""
        if call.deleted:
            shutil.rmtree(call.folder, ignore_errors=True)

    # ---- the workers -----------------------------------------------------------------------------------------------

    def _submit(self, work: Callable[[], Any], done: Callable[[Any], None]) -> None:
        """``work()`` on a worker thread; ``done(result)`` on the GUI thread (an exception comes back as itself)."""
        def run() -> Any:
            try:
                return work()
            except Exception as exc:  # noqa: BLE001 - handed to the GUI thread, which decides what it means
                return exc

        if self.inline:
            done(run())
            return
        if self._pool is None:
            self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=3, thread_name_prefix="meeting-live-ui")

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

        future = self._pool.submit(run)
        self._futures.add(future)
        future.add_done_callback(self._futures.discard)
        future.add_done_callback(finish)

    def _deliver(self, done: Callable[[Any], None], result: Any) -> None:
        if not self._closed:
            try:
                done(result)
            except Exception as exc:  # noqa: BLE001 - one result never breaks the next
                logger.warning("Meeting live: a result was not taken (%s)", type(exc).__name__)

    def join(self, timeout: float = 10.0) -> None:
        """Tests: wait for what is on the workers (every piece of work handed to them, not just a free worker)."""
        pending = list(self._futures)
        if pending:
            concurrent.futures.wait(pending, timeout=timeout)

    # ---- the page's presses -------------------------------------------------------------------------------------------

    def on_meeting(self, frame_id: str, key: str, card: str = "", why: str = "") -> bool:
        """A press on the MEETING screen (desk_ui, after the page's "meeting" request and its checks): the owner's own
        click, taken only when it can be now. Voice never gets here. ``why``: the reason typed beside a Not this - handed
        to the app only after the card was declined (a stale press keeps nothing), where it becomes a rule or a note exactly
        as the Approvals card's own "Why?" field does."""
        if self._closed or frame_id != FRAME_ID or not isinstance(key, str):
            return False
        taken = self._take(key, card or "")
        self._count("click:taken" if taken else "click:stale")
        logger.info("Meeting live: a press (%s) was %s", key.split(":")[0], "taken" if taken else "not taken")
        if taken and why and key == "not_this":
            handler = getattr(self.host, "on_board_why", None)
            if callable(handler):
                handler(card or "", why)
        return taken

    def _take(self, key: str, card_id: str) -> bool:
        call = self._call
        if key in ("end_call", "stop_listening"):
            return bool(self.controller.stop())
        if key == "start":
            self.controller.open_start_card()
            return True
        if key == "open_meetings":
            self._show_meetings()
            return True
        if key.startswith("open:"):
            self._show_meetings()
            self.controller.open_summary(key[5:])
            return True
        if key == "open_transcript":
            if call is None:
                return False
            self._show_meetings()
            if not self.controller.open_summary(call.record.id):
                self.controller.stage.show_list()
            return True
        if key == "keep_transcript":
            return self._keep_transcript(call)
        if key == "delete_transcript":
            return self._delete_transcript(call)
        if call is None:
            return False
        return self._take_card(call, key, card_id)

    def _show_meetings(self) -> None:
        from .ui import SCREEN_MEETINGS

        reading = self._reading()
        if reading is not None:
            reading.set_tab(SCREEN_MEETINGS)

    def _keep_transcript(self, call: _Call | None) -> bool:
        if call is None or call.phase != "saved" or call.deleted:
            return False
        if self.controller.store.update(call.record.id, kept=True, kept_at=self._now()) is None:
            return False
        logger.info("Meeting live %s: the transcript is kept", call.record.id)
        self._tell(WORDS_KEPT)
        self.controller.refresh()
        self.push(force=True)
        return True

    def _delete_transcript(self, call: _Call | None) -> bool:
        """Delete it now: asked once more (a second press within DELETE_CONFIRM_S), then the controller's own Delete."""
        if call is None or call.phase not in ("done", "saved") or call.deleted:
            return False
        now = self._clock()
        if not self._delete_armed or now - self._delete_armed > DELETE_CONFIRM_S:
            self._delete_armed = now
            self._tell(WORDS_ASK_DELETE)
            return True
        self._delete_armed = 0.0
        meeting_id = call.record.id
        logger.info("Meeting live %s: deleted by the owner", meeting_id)
        self.controller.delete(meeting_id)               # on_deleted (the signal) takes the screen away
        return True

    def _take_card(self, call: _Call, key: str, card_id: str) -> bool:
        cards = call.cards
        card = cards.get(card_id) if cards is not None else None
        if card is None:
            return False
        if card.kind == mcd.KIND_EMAIL:
            return self._take_email(call, card, key)
        if key in ("invite:on", "invite:off"):
            if card.kind != mcd.KIND_CALENDAR or card.status != mcd.STATUS_WAITING:
                return False
            if key == "invite:on" and not self._first_guest(call, card.fields.get("guests")):
                return False
            (call.invite.add if key == "invite:on" else call.invite.discard)(card_id)
            self.push(force=True)
            return True
        if key == "not_this":
            if card.status not in (mcd.STATUS_WAITING, mcd.STATUS_FAILED):
                return False
            cards.not_this(card_id)
            self.push(force=True)
            return True
        if key == "keep":
            if card.status not in (mcd.STATUS_WAITING, mcd.STATUS_FAILED) or card_id in call.busy_cards:
                return False
            call.busy_cards.add(card_id)
            invite = card_id in call.invite
            self._submit(lambda: cards.keep(card_id, invite=invite), lambda _r: self._card_done(call, card_id))
            return True
        if key == "undo":
            if card.status != mcd.STATUS_KEPT or card_id in call.busy_cards:
                return False
            call.busy_cards.add(card_id)
            self._submit(lambda: cards.undo(card_id), lambda _r: self._card_done(call, card_id))
            return True
        return False                       # edit: only an email card has an editor (the approval card's own)

    def _card_done(self, call: _Call, card_id: str) -> None:
        call.busy_cards.discard(card_id)
        self._sweep_deleted(call)
        self.push(force=True)

    def _take_email(self, call: _Call, card: mcd.MeetingCard, key: str) -> bool:
        action = call.cards.email_action(card.id)
        host = self.host
        if action is None:
            return False                       # a card read back from cards.json has no send card any more
        if key == "send":
            result = host.send_meeting_email(card.id)
        elif key == "edit":
            host.edit_action(card.id)
            result = "edit"
        elif key == "undo":
            host.undo_action(card.id)
            result = "undo"
        elif key == "not_this":
            host.deny_action(card.id)
            result = "denied"
        else:
            return False
        self.push(force=True)
        return bool(result)

    # ---- changes from outside -------------------------------------------------------------------------------------------

    def on_deleted(self, meeting_id: str) -> None:
        """The owner's Delete (or retention) took a meeting: if it is the call on screen, the screen goes."""
        call = self._call
        if call is None or call.record.id != meeting_id:
            return
        call.deleted = True
        call.final_cancel.set()
        self._delete_armed = 0.0
        self._call = None
        self._sweep_deleted(call)
        self._visible = False
        self._remove()
        self._sync_orb()

    def _tell(self, words: str) -> None:
        """A line of Jarvis's, as text only (never spoken here: a call may be on)."""
        try:
            self.host._jarvis(words, tone=hud.TONE_DONE)  # noqa: SLF001 - the app's own line
        except Exception as exc:  # noqa: BLE001
            logger.info("Meeting live: a line was not shown (%s)", type(exc).__name__)

    def shutdown(self) -> None:
        """Jarvis is closing: a call that was live is made whole (its transcript saved), what runs is told to stop, the
        waiting Claude Code is let go. Nothing more is sent."""
        if self._closed:
            return
        call = self._call
        self._timer.stop()
        if call is not None and call.pipeline is not None:
            call.stop.set()
            call.cancel.set()
            call.final_cancel.set()
            if not call.stopped:
                call.stopped = True
                thread = call.thread
                if thread is not None and thread is not threading.current_thread():
                    thread.join(2.0)
                try:
                    call.pipeline.stop()
                    if self.controller.store.transcript_path(call.record.id).is_file():
                        self.controller.store.update(call.record.id, status=mt.STATUS_TRANSCRIBED, error="")
                except Exception as exc:  # noqa: BLE001 - closing goes on
                    logger.warning("Meeting live %s: the transcript was not finished at closing (%s)",
                                   call.record.id, type(exc).__name__)
            call.pipeline.close()
        self._closed = True
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
        if self._orb_on:
            reading = self._reading()
            if reading is not None and hasattr(reading, "set_task_look"):
                reading.set_task_look(self._orb_before)
            self._orb_on = False


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def _zone() -> str:
    try:
        return gcal.local_timezone()
    except Exception:  # noqa: BLE001 - no zone known: none given
        return ""


def _plain(text: Any) -> str:
    """Words for comparing a quote with a caption: lower case, letters and digits, one space between."""
    return " ".join("".join(ch if ch.isalnum() else " " for ch in str(text or "").casefold()).split())


def _naive(moment: datetime) -> datetime:
    return moment.astimezone().replace(tzinfo=None) if moment.tzinfo is not None else moment


def _minutes(moment: datetime, day_of: datetime) -> int:
    """Minutes of the day of ``day_of`` (0 to 1440: a later day is the end of this one)."""
    moment, day_of = _naive(moment), _naive(day_of)
    if moment.date() > day_of.date():
        return 1440
    if moment.date() < day_of.date():
        return 0
    return moment.hour * 60 + moment.minute


def _strip_of(start: datetime) -> tuple[int, int]:
    """The afternoon strip of a calendar card: from the hour before the slot, five hours."""
    first = max(0, (_naive(start).hour - 1) * 60)
    return first, min(1440, first + 300)


def _clock(moment: datetime | None) -> str:
    if moment is None:
        return ""
    return f"{moment.hour % 12 or 12}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"


def _day_words(moment: datetime) -> str:
    return f"{moment:%a} {moment.day} {moment:%b}"


def _due_words(due: Any) -> str:
    from .meetings_ui import due_text

    text = due_text(str(due or ""))
    return text


def _streamed_action(item: dict[str, Any]) -> tuple[str, str, str]:
    who = str(item.get("who") or "")
    due = _due_words(item.get("due"))
    return str(item.get("what") or ""), " · ".join(part for part in (who.capitalize() if who.lower() == "you"
                                                                         else who, due) if part), ""


def _job_of(store: mt.MeetingStore, record: mt.MeetingRecord) -> ms.MeetingJob:
    from .meetings_ui import job_of

    return job_of(store, store.load(record.id) or record)


__all__ = ["FRAME_ID", "MeetingLiveUi"]
