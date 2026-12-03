"""The live meeting helper, the summary part: one pipeline from the first word to the summary (no Qt).

Owner decisions (2026-12-02, PLAN-meeting.md "The summary: one pipeline, much faster"):

* The live transcript is the transcript. ``after_stop(record)`` says what happens after Stop: a meeting heard live
  (``record.live``: the helper, or a plain recording on the same pipeline) is DONE at once - nothing is written
  down again - unless the owner ticked "Also keep the audio" (``record.audio_kept``): then the careful ``medium.en``
  pass may run afterwards in the background (``careful_pass``) and replaces transcript.json quietly (the meeting's
  status and its summary are left alone). A meeting recorded the old way (not live) is TRANSCRIBED as today.
* A plain recording uses the same pipeline (``MeetingPipeline`` with ``helper`` off): the same tap, the same warm
  speech process and the same running notes when the summary was asked for, but no captions or cards on screen
  and no card checks (meeting_watch.LiveChecker ``cards_on`` False).
* The final pass (``FinalPass``): one Sonnet run (ask.meeting_final) from the running notes, the last
  unsummarised lines and the cards of the call, never the whole transcript (the whole transcript only when the
  notes are off or fell behind), streamed (``on_section``: the overview first). Its Claude Code is started
  ``AHEAD_S`` before the booked end and waits on its open input (``prepare``; ask.prestart.Prestarter's slot
  SLOT_FINAL), is used once (``run`` takes it), and is let go if the call ends with the summary off (``close``).
  The answer is checked by ask.meeting_summary as today's summary is, and saved to summary.json.

Nothing here is wired to the screen: the Meetings screen and the start card's ticks are phase 2, behind
``[meetings] live`` (off by default).

Log lines (numbers, kinds and codes only - never words, titles or names): "Meeting <id>: stop -> transcript .. ms",
"Meeting <id>: end -> first summary words .. ms, full summary .. ms", "Meeting <id>: final pass source=.. ...",
"Meeting <id>: careful pass ...".
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import meetings as mt
from .ask import meeting_check as mc
from .ask import meeting_final as mf
from .ask import meeting_summary as ms

logger = logging.getLogger(__name__)

AFTER_DONE = "done"                  # the live transcript stands: nothing is written down again
AFTER_CAREFUL = "careful_pass"       # ... and the careful pass may replace it (the audio was kept)
AFTER_TRANSCRIBE = "transcribe"      # recorded the old way: transcribed after Stop, as today

SLOT_FINAL = "meeting_final"
AHEAD_S = 180.0                      # the final pass's Claude Code starts this long before the booked end
FINAL_TIMEOUT_S = 180.0
FINAL_MAX_TURNS = 3                  # the answer, a schema retry and one spare


def after_stop(record: mt.MeetingRecord) -> str:
    """What happens after Stop (see the module docstring)."""
    if not record.live:
        return AFTER_TRANSCRIBE
    return AFTER_CAREFUL if record.audio_kept else AFTER_DONE


def careful_pass(folder: Path, transcriber: Any, record: mt.MeetingRecord, *,
                 clock: Callable[[], float] = time.monotonic) -> bool:
    """The careful pass over the kept audio, for a live meeting only (after_stop says AFTER_CAREFUL; anything else
    is refused and changes nothing). transcript.json is replaced when the pass found words; when it fails or finds
    none, the live transcript is put back as it was. The meeting's status and summary are not touched. True when
    the transcript was replaced."""
    from .meeting_speech import transcribe_meeting

    if after_stop(record) != AFTER_CAREFUL:
        logger.info("Meeting %s: careful pass not run (%s)", record.id, after_stop(record))
        return False
    path = Path(folder) / mt.TRANSCRIPT_FILE
    try:
        live = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        live = None
    began = clock()
    try:
        transcript = transcribe_meeting(Path(folder), transcriber, kind=record.kind)
    except Exception as exc:  # noqa: BLE001 - the live transcript stands
        _put_back(path, live)
        logger.info("Meeting %s: careful pass failed (%s); the live transcript stays", record.id, type(exc).__name__)
        return False
    ms_taken = int((clock() - began) * 1000)
    turns = len(transcript.get("turns") or [])
    if not turns and live is not None:
        _put_back(path, live)
        logger.info("Meeting %s: careful pass found no words in %d ms; the live transcript stays", record.id,
                    ms_taken)
        return False
    logger.info("Meeting %s: careful pass replaced the transcript (%d turns, %d ms)", record.id, turns, ms_taken)
    return True


def _put_back(path: Path, live: Any) -> None:
    if live is None:
        return
    try:
        mt._write_json(path, live)
    except OSError as exc:
        logger.warning("Meeting: the live transcript could not be put back (%s)", type(exc).__name__)


def _local_naive(moment: datetime) -> datetime:
    return moment.astimezone().replace(tzinfo=None) if moment.tzinfo is not None else moment


# --------------------------------------------------------------------------
# The final pass
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class FinalOutcome:
    summary: ms.MeetingSummary | None = None
    source: str = ""
    failure: str = ""                # "" or a short code ("used", "caps", the run's failure kind)
    prestarted: bool = False         # the Claude Code started ahead took the run
    first_ms: int | None = None      # End call -> the first overview words (None: nothing streamed)
    full_ms: int = 0                 # End call -> the whole summary checked
    tokens_in: int = 0
    tokens_out: int = 0

    @property
    def ok(self) -> bool:
        return not self.failure and self.summary is not None


class FinalPass:
    """See the module docstring. ``prepare`` and ``run`` block (the worker's thread); ``close`` may come from any
    thread. ``wall()`` is this PC's local time (naive)."""

    def __init__(self, meeting_id: str, *, ask_config: Any = None, data_dir: Path | None = None,
                 folder: Path | None = None, usage: Any = None, runner: Any = None,
                 environ: Mapping[str, str] | None = None, locate: Callable[..., Any] | None = None,
                 engine: Any = None, prestarter: Any = None, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], datetime] = datetime.now, model: str = mf.MODEL,
                 timeout_s: float = FINAL_TIMEOUT_S, ahead_s: float = AHEAD_S) -> None:
        from .ask import prestart

        self.meeting_id = meeting_id
        self.folder = Path(folder) if folder is not None else None
        self.usage = usage
        self.model = model
        self._clock, self._wall = clock, wall
        self._timeout_s, self._ahead_s = float(timeout_s), float(ahead_s)
        self._environ = environ
        self._engine = engine
        if engine is None and ask_config is not None and data_dir is not None:
            from .ask import cli
            from .ask.planner import ClaudeEngine

            self._engine = ClaudeEngine(ask_config, Path(data_dir), runner=runner, environ=environ,
                                        locate=locate or cli.locate_claude)
            self._engine.work_folder = Path(data_dir) / mc.WORK_FOLDER
        self.prestarter = prestarter if prestarter is not None else (
            prestart.Prestarter(self._engine.runner) if self._engine is not None else None)
        self._lock = threading.Lock()
        self.started_ahead = 0               # Claude Codes started ahead for this call (a dead one is replaced)
        self.used = False
        self.closed = False

    def _command(self, ready: Any) -> tuple[list[str], dict[str, str], Path]:
        from .ask import cli

        argv = cli.build_argv(ready.exe.path, model=self.model, max_turns=FINAL_MAX_TURNS, schema=mf.schema_text(),
                              hardened=ready.hardened, prompt_file=mf.PROMPT_FILE, settings_file=cli.SETTINGS_FILE,
                              streaming=bool(ready.streaming))
        env = {**cli.clean_env(self._environ), **cli.PRIVATE_RUN_ENV}
        return argv, env, self._engine.work_folder

    # ---- the waiting Claude Code ----------------------------------------------------------------

    def prepare(self, booked_end: datetime | None, *, summary_on: bool) -> bool:
        """On the worker's tick: from AHEAD_S before the booked end, with the summary asked for, one Claude Code
        waits for the final pass (nothing is sent to it: no model request). True when one waits now."""
        with self._lock:
            if (not summary_on or self.used or self.closed or self._engine is None or self.prestarter is None
                    or booked_end is None):
                return False
        if self._wall() < _local_naive(booked_end) - timedelta(seconds=self._ahead_s):
            return False
        if self.prestarter.holds(SLOT_FINAL):
            self.prestarter.sweep()              # one that died or idled too long is replaced
            return self.prestarter.holds(SLOT_FINAL)
        ready, refused = self._engine.preflight()
        if refused is not None or not ready.streaming:
            return False                         # it runs cold at the end (a plain command line can't wait)
        argv, env, cwd = self._command(ready)
        waits = bool(self.prestarter.fill(SLOT_FINAL, argv, env, cwd))
        with self._lock:
            if waits and self.closed:            # closed while it started
                self.prestarter.forget(SLOT_FINAL)
                return False
            if waits:
                self.started_ahead += 1
        if waits:
            logger.info("Meeting %s: final pass Claude Code started ahead", self.meeting_id)
        return waits

    def close(self) -> None:
        """The call ended with the summary off (or the app closes): the waiting Claude Code is let go unused."""
        with self._lock:
            self.closed = True
        if self.prestarter is not None and self.prestarter.holds(SLOT_FINAL):
            logger.info("Meeting %s: final pass Claude Code let go unused", self.meeting_id)
        if self.prestarter is not None:
            self.prestarter.forget(SLOT_FINAL)

    # ---- the run --------------------------------------------------------------------------------

    def run(self, final: mf.FinalJob, *, ended_at: float, owner: str = "", own: Collection[str] = (),
            zone: str = "", on_section: Callable[[str, Any, bool], None] | None = None,
            cancel: threading.Event | None = None) -> FinalOutcome:
        """The final pass, once (a second call is refused, "used"). ``ended_at``: the clock at End call."""
        from .ask import stream
        from .ask.usage import KIND_PLAN

        with self._lock:
            if self.used:
                return FinalOutcome(failure="used")
            self.used = True
        engine = self._engine
        if engine is None:
            return FinalOutcome(failure="no_claude")
        labels = ms.guest_labels(final.job.guests, own)
        wall = self._wall()
        prompt, source = mf.build_prompt(wall, owner, final, labels, zone=zone)
        if self.usage is not None:
            caps = self.usage.check()
            if not caps.allowed:
                self._let_go()
                logger.info("Meeting %s: final pass not run (caps)", self.meeting_id)
                return FinalOutcome(source=source, failure="caps")
        ready, refused = engine.preflight()
        if refused is not None:
            self._let_go()
            logger.info("Meeting %s: final pass not run (%s)", self.meeting_id, refused.kind)
            return FinalOutcome(source=source, failure=f"refused:{refused.kind}")
        argv, env, cwd = self._command(ready)
        process = self.prestarter.take(SLOT_FINAL, argv, env, cwd) if (
            self.prestarter is not None and ready.streaming) else None
        self._let_go()
        run_id = self.usage.start(kind=KIND_PLAN) if self.usage is not None else ""

        def go(waiting: Any) -> tuple[Any, mf.SummaryWatch]:
            watch = mf.SummaryWatch(on_section, clock=self._clock)
            result = stream.run_cli(engine.runner, argv, prompt, env=env, cwd=cwd, timeout_s=self._timeout_s,
                                    read=ms.read_summary_result, cancel=cancel,
                                    watch=watch.feed if ready.streaming else None, process=waiting)
            return result, watch

        result, watch = go(process)
        prestarted = process is not None
        if prestarted and result.failure is not None and result.failure.detail == stream.PRESTART_DIED:
            logger.info("Meeting %s: the Claude Code started ahead had ended; the final pass runs cold",
                        self.meeting_id)
            result, watch = go(None)
            prestarted = False
        stats = result.stats
        if self.usage is not None:
            self.usage.finish(run_id, outcome=result.outcome, duration_ms=stats.duration_ms, turns=stats.turns,
                              input_tokens=stats.input_tokens, output_tokens=stats.output_tokens,
                              cache_read_tokens=stats.cache_read_tokens, cache_write_tokens=stats.cache_write_tokens)
        tokens_in = stats.input_tokens + stats.cache_read_tokens + stats.cache_write_tokens
        full_ms = int(max(0.0, self._clock() - ended_at) * 1000)
        first_ms = int(max(0.0, watch.first_at - ended_at) * 1000) if watch.first_at is not None else None
        answer = result.answer
        if result.failure is not None or not isinstance(answer, ms.SummaryAnswer):
            kind = result.failure.kind if result.failure is not None else "error"
            if kind != stream.CANCELLED:
                engine.forget()
            logger.info("Meeting %s: final pass failed (%s) source=%s prestarted=%s tokens_in=%d tokens_out=%d ms=%d",
                        self.meeting_id, kind, source, "yes" if prestarted else "no", tokens_in,
                        stats.output_tokens, full_ms)
            return FinalOutcome(source=source, failure=kind, prestarted=prestarted, first_ms=first_ms,
                                full_ms=full_ms, tokens_in=tokens_in, tokens_out=stats.output_tokens)
        summary = ms.check_summary(answer, final.job, labels, own=own, now=wall)
        if self.folder is not None:
            try:
                mt._write_json(self.folder / mt.SUMMARY_FILE, ms.summary_json(summary))
            except OSError as exc:
                logger.warning("Meeting %s: the summary could not be saved (%s)", self.meeting_id,
                               type(exc).__name__)
        logger.info("Meeting %s: end -> first summary words %d ms, full summary %d ms", self.meeting_id,
                    first_ms if first_ms is not None else full_ms, full_ms)
        notes = len(final.notes.notes) if final.notes is not None else 0
        logger.info("Meeting %s: final pass source=%s prestarted=%s tokens_in=%d tokens_out=%d notes=%d lines=%d "
                    "cards=%d behind_s=%d", self.meeting_id, source, "yes" if prestarted else "no", tokens_in,
                    stats.output_tokens, notes, len(mf.unsummarised(final.lines, final.notes.upto))
                    if final.notes is not None else len(final.lines), len(final.cards), int(mf.behind_s(final)))
        return FinalOutcome(summary, source, "", prestarted, first_ms, full_ms, tokens_in, stats.output_tokens)

    def _let_go(self) -> None:
        if self.prestarter is not None:
            self.prestarter.forget(SLOT_FINAL)


# --------------------------------------------------------------------------
# One meeting's pipeline
# --------------------------------------------------------------------------

class MeetingPipeline:
    """One meeting heard live: the listener (meeting_live.LiveListener on the warm speech ``client``), the
    checker (meeting_watch.LiveChecker, or None: nothing goes to Claude during the call) and the final pass
    (FinalPass, or None). ``helper``: the live helper is on (captions and cards on screen); off, a plain recording
    on the same pipeline (``on_line`` / ``on_partial`` are not told, and the checker should have ``cards_on``
    False). ``tick`` is the worker's step; ``stop`` ends the hearing and says what happens next (after_stop)."""

    def __init__(self, record: mt.MeetingRecord, folder: Path | None, client: Any, *, checker: Any = None,
                 final: FinalPass | None = None, clock: Callable[[], float] = time.monotonic,
                 on_line: Callable[[Any], Any] | None = None,
                 on_partial: Callable[[str, str], Any] | None = None) -> None:
        from .meeting_live import LiveListener

        self.record = record
        self.checker = checker
        self.final = final
        self.helper = bool(record.live_settings.get("helper", True))
        self._clock = clock
        self._on_line = on_line if self.helper else None
        self.listener = LiveListener(client, kind=record.kind, folder=folder, meeting_id=record.id, clock=clock,
                                     on_line=self._line, on_partial=on_partial if self.helper else None)
        self.stopped_at: float | None = None

    def _line(self, line: Any) -> None:
        if self.checker is not None:
            self.checker.on_line(line)
        if self._on_line is not None:
            self._on_line(line)

    def feed(self, channel: str, data: bytes) -> None:
        """The recorder's tap (meeting_audio.Recorder ``tap``)."""
        self.listener.feed(channel, data)

    def tick(self, cancel: threading.Event | None = None) -> Any:
        """One worker step: the pieces written down (when no listener thread runs), a live check when one is due,
        the final pass's Claude Code started ahead when it is time. Returns the check's outcome, or None."""
        if self.listener._thread is None:
            self.listener.pump()
        outcome = self.checker.maybe_run(cancel) if self.checker is not None else None
        if self.final is not None:
            self.final.prepare(self.record.scheduled_end, summary_on=bool(self.record.summary_asked))
        return outcome

    def stop(self) -> tuple[dict[str, Any], str]:
        """Stop: the last pieces written down, transcript.json written; (the transcript, after_stop's word). With
        the summary off, the waiting Claude Code is let go."""
        began = self._clock()
        transcript = self.listener.finish()
        self.stopped_at = self._clock()
        logger.info("Meeting %s: stop -> transcript %d ms", self.record.id, int((self.stopped_at - began) * 1000))
        if self.final is not None and not self.record.summary_asked:
            self.final.close()
        return transcript, after_stop(self.record)

    def final_job(self, job: ms.MeetingJob) -> mf.FinalJob:
        """What the final pass gets: the notes (when they were kept), the live lines and the cards of the call."""
        notes = self.checker.notes if (self.checker is not None and self.checker.job.notes_on) else None
        cards = tuple(self.checker.found) if self.checker is not None else ()
        return mf.FinalJob(job, notes, tuple(self.listener.lines), cards)

    def close(self) -> None:
        self.listener.close()
        if self.final is not None:
            self.final.close()


__all__ = ["AFTER_CAREFUL", "AFTER_DONE", "AFTER_TRANSCRIBE", "AHEAD_S", "FinalOutcome", "FinalPass",
           "MeetingPipeline", "SLOT_FINAL", "after_stop", "careful_pass"]
