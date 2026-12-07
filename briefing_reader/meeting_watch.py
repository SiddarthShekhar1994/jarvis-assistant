"""The live meeting helper, part 2: when a live check runs, and running it (no Qt).

Two steps, so Claude runs only when it is likely to find something (PLAN-meeting.md):

1. Every new line of the live transcript (meeting_live.LiveListener's ``on_line``) goes through the free word rules
   (meeting_rules). A hit marks the moment.
2. A live check (ask.meeting_check: the owner's Claude Code on Haiku, no tools) runs when the word rules marked
   something, or - with the running notes asked for ("Summarise as we go") - when ``NOTES_TALK_S`` (3 minutes) of
   new talk or ``NOTES_WORDS`` (600) words have built up since the notes were last brought up to date. Never sooner
   than ``SPACING_S`` (45 s) after the last check, never while one runs, and only after the speaker finished
   (``QUIET_S``, 2 s without a new line). Caps: ``HOUR_MAX`` (20) checks in any hour of the call and ``CALL_MAX``
   (40) in all; past a cap the live checks stop (logged once) and the end summary still runs. A pause Claude Code
   asked for (usage.UsageLog.hold) stops them too.
   Even pacing (quick fixes 2026-12-06): a check every 45 s used up an hour's 20 in about 16 minutes, and a real
   96-minute call was then blind for about 45 minutes. Checks are now earned like a token bucket: ``BURST`` (3) may
   run 45 s apart, then one more each ``PACE_S`` (3600 / (HOUR_MAX - BURST), about 212 s). So any hour holds at most
   BURST + (HOUR_MAX - BURST) = HOUR_MAX checks, the hour cap is never what stops them, and the 40 a call last
   about 2 h 10 min of steady talk. No check more than before: the same caps, only spread out.

Each check is recorded in ask_usage.json as kind "meeting_live" (usage.KIND_MEETING_LIVE): counted, but never
against Ask's own caps. With ``claude_on`` False (Local only) nothing about the call goes to Claude: the word rules
only mark lines (``marks``). With ``cards_on`` False (a plain recording on the same pipeline, meeting_pipeline) a
word-rule mark runs nothing, only the running notes' trigger does, and any item a run finds is dropped
(DROP_NO_CARDS): no card during the call.

``LiveChecker(job, ask_config=, data_dir=, ...)``: ``on_line(line)``, ``due() -> reason`` ("mark", "notes" or ""),
``maybe_run(cancel)`` -> CheckOutcome or None, ``run(reason, cancel)``, ``found`` (cards already found: part 3 adds
to it, "not this" included), ``notes`` (ask.meeting_check.RunningNotes; saved to notes.json in ``folder``),
``emails_later`` (the email_later items, kept for the end summary), ``marks`` ((seconds into the call, rules) per
marked line), ``runs``.

Logs: "Meeting live <id>: check n=.. reason=.. tokens_in=.. tokens_out=.. ms=.. found todo=.. calendar=.. email=..
dropped=.." and "Meeting <id>: notes run n=.. tokens_in=.. tokens_out=.. ms=.." - numbers, kinds and codes only.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from . import meeting_rules
from .ask import meeting_check as mc

logger = logging.getLogger(__name__)

SPACING_S = 45.0
QUIET_S = 2.0
NOTES_TALK_S = 180.0
NOTES_WORDS = 600
HOUR_MAX = 20
CALL_MAX = 40
BURST = 3                          # checks that may run back to back (SPACING_S apart) after a quiet stretch
PACE_S = 3600.0 / (HOUR_MAX - BURST)   # then one more is earned this often (about 212 s): never blind for long
TIMEOUT_S = 60.0
MAX_TURNS = 3                      # the answer, a schema retry and one spare

REASON_MARK = "mark"
REASON_NOTES = "notes"

DROP_NO_CARDS = "no_cards"         # a plain recording's run found items: none becomes a card

NOT_RUN_CAP = "cap"
NOT_RUN_HELD = "held"


@dataclass(frozen=True)
class CheckOutcome:
    number: int
    reason: str
    items: tuple[mc.LiveItem, ...] = ()
    dropped: Mapping[str, int] = field(default_factory=dict)
    notes_added: int = 0
    notes_dropped: int = 0
    failure: str = ""              # "" or the run's failure kind (a refused run: "refused:<kind>")
    tokens_in: int = 0
    tokens_out: int = 0
    ms: int = 0

    @property
    def ok(self) -> bool:
        return not self.failure


class LiveChecker:
    """See the module docstring. ``on_line`` may come on any thread; ``maybe_run`` / ``run`` block (a worker's
    thread). ``busy()`` gives the owner's busy times for the next 14 days (naive local datetimes)."""

    def __init__(self, job: mc.LiveJob, *, ask_config: Any = None, data_dir: Path | None = None,
                 folder: Path | None = None, usage: Any = None, runner: Any = None,
                 environ: Mapping[str, str] | None = None, locate: Callable[..., Any] | None = None,
                 clock: Callable[[], float] = time.monotonic, wall: Callable[[], datetime] = datetime.now,
                 busy: Callable[[], Iterable[tuple[datetime, datetime]]] | None = None, claude_on: bool = True,
                 model: str = mc.MODEL, timeout_s: float = TIMEOUT_S, engine: Any = None,
                 cards_on: bool = True) -> None:
        self.job = job
        self.folder = Path(folder) if folder is not None else None
        self.usage = usage
        self.claude_on = claude_on is True
        self.cards_on = cards_on is True       # False: a plain recording (no cards, only the running notes)
        self.model = model
        self._clock, self._wall = clock, wall
        self._busy = busy
        self._timeout_s = float(timeout_s)
        self._environ = environ
        self._engine = engine
        if engine is None and self.claude_on and ask_config is not None and data_dir is not None:
            from .ask import cli
            from .ask.planner import ClaudeEngine

            self._engine = ClaudeEngine(ask_config, Path(data_dir), runner=runner, environ=environ,
                                        locate=locate or cli.locate_claude)
            self._engine.work_folder = Path(data_dir) / mc.WORK_FOLDER
        self._lock = threading.Lock()
        self.lines: list[Any] = []
        self.marks: list[tuple[float, tuple[str, ...]]] = []
        self.found: list[mc.FoundCard] = []
        self.emails_later: list[mc.LiveItem] = []
        self.notes = mc.RunningNotes.load(self.folder) if (self.folder is not None and job.notes_on) \
            else mc.RunningNotes()
        self.runs: list[float] = []            # when each check started (the clock)
        self._marked_at: float | None = None   # the clock when an unchecked line was marked
        self._last_line_at: float | None = None
        self._running = False
        self._stopped = ""                     # "cap" once a cap stopped the live checks (logged once)

    # ---- lines --------------------------------------------------------------------------------

    def on_line(self, line: Any) -> tuple[str, ...]:
        """A new line of the live transcript: kept, and marked when the word rules hit. Returns the rules that hit."""
        rules = meeting_rules.marks(getattr(line, "text", ""))
        with self._lock:
            self.lines.append(line)
            self._last_line_at = self._clock()
            if rules:
                self.marks.append((float(getattr(line, "end", 0.0)), rules))
                if self._marked_at is None:
                    self._marked_at = self._last_line_at
        return rules

    def add_found(self, kind: str, title: str, status: str = "waiting", start: datetime | None = None) -> None:
        """A card of this call (kept, waiting, "not this", undone ...): never proposed again. A card already in
        ``found`` (same kind, title and start) only has its status changed, so one card is one row."""
        card = mc.FoundCard(kind, title, status, start)
        with self._lock:
            for index, old in enumerate(self.found):
                if old.kind == kind and old.title == title and old.start == start:
                    self.found[index] = card
                    return
            self.found.append(card)

    def _new_talk(self) -> tuple[float, int]:
        """Seconds of call and words since the notes' reach."""
        new = [line for line in self.lines if float(line.end) > self.notes.upto]
        if not new:
            return 0.0, 0
        seconds = max(float(line.end) for line in new) - min(float(line.start) for line in new)
        words = sum(len(str(line.text).split()) for line in new)
        return seconds, words

    # ---- when -------------------------------------------------------------------------------

    def _capped(self, now: float) -> bool:
        return len(self.runs) >= CALL_MAX or sum(1 for at in self.runs if now - at < 3600.0) >= HOUR_MAX

    def _earned(self, now: float) -> float:
        """Checks earned now (see the module docstring): a bucket of BURST, one used per check, refilled one each
        PACE_S. Worked out from ``runs`` alone, so it needs no state of its own."""
        tokens, last = float(BURST), None
        for at in self.runs:
            if last is not None:
                tokens = min(float(BURST), tokens + (at - last) / PACE_S)
            tokens -= 1.0
            last = at
        if last is not None:
            tokens = min(float(BURST), tokens + (now - last) / PACE_S)
        return tokens

    def due(self) -> str:
        """Why a check should run now ("mark" or "notes"), or "" (see the module docstring)."""
        if not self.claude_on or self._engine is None:
            return ""
        now = self._clock()
        with self._lock:
            if self._running or self._last_line_at is None or now - self._last_line_at < QUIET_S:
                return ""
            if self.runs and now - self.runs[-1] < SPACING_S:
                return ""
            if self._earned(now) < 1.0 - 1e-9:
                return ""                     # paced: the next check is earned within PACE_S
            if self._capped(now):
                if not self._stopped:
                    self._stopped = NOT_RUN_CAP
                    logger.info("Meeting live %s: live checks stopped at the cap (%d this call)", self.job.meeting_id,
                                len(self.runs))
                return ""
            if self._marked_at is not None and self.cards_on:
                return REASON_MARK
            if self.job.notes_on:
                seconds, words = self._new_talk()
                if seconds >= NOTES_TALK_S or words >= NOTES_WORDS:
                    return REASON_NOTES
        return ""

    def maybe_run(self, cancel: threading.Event | None = None) -> CheckOutcome | None:
        reason = self.due()
        if not reason:
            return None
        return self.run(reason, cancel)

    # ---- the run -----------------------------------------------------------------------------

    def run(self, reason: str, cancel: threading.Event | None = None) -> CheckOutcome:
        from .ask import cli, stream
        from .ask.usage import KIND_MEETING_LIVE

        started = self._clock()
        with self._lock:
            self._running = True
            self.runs.append(started)
            number = len(self.runs)
            marked_at = self._marked_at
            lines = mc.window(self.lines, since=self.notes.upto if self.job.notes_on else None)
            found = list(self.found)
        try:
            if self.usage is not None and self.usage.hold_until() is not None:
                logger.info("Meeting live %s: check n=%d not run (%s)", self.job.meeting_id, number, NOT_RUN_HELD)
                return CheckOutcome(number, reason, failure=NOT_RUN_HELD)
            wall = self._wall()
            busy = list(self._busy()) if self._busy is not None else []
            prompt = mc.build_prompt(wall, self.job, lines, busy=busy, found=found,
                                     notes=self.notes if self.job.notes_on else None)
            engine = self._engine
            ready, refused = engine.preflight()
            if refused is not None:
                logger.info("Meeting live %s: check n=%d not run (%s)", self.job.meeting_id, number, refused.kind)
                return CheckOutcome(number, reason, failure=f"refused:{refused.kind}")
            argv = cli.build_argv(ready.exe.path, model=self.model, max_turns=MAX_TURNS, schema=mc.schema_text(),
                                  hardened=ready.hardened, prompt_file=mc.PROMPT_FILE,
                                  settings_file=cli.SETTINGS_FILE, streaming=False)
            env = {**cli.clean_env(self._environ), **cli.PRIVATE_RUN_ENV}
            run_id = self.usage.start(kind=KIND_MEETING_LIVE) if self.usage is not None else ""
            result = stream.run_cli(engine.runner, argv, prompt, env=env, cwd=engine.work_folder,
                                    timeout_s=self._timeout_s, read=mc.read_answer, cancel=cancel)
            stats = result.stats
            if self.usage is not None:
                self.usage.finish(run_id, outcome=result.outcome, duration_ms=stats.duration_ms, turns=stats.turns,
                                  input_tokens=stats.input_tokens, output_tokens=stats.output_tokens,
                                  cache_read_tokens=stats.cache_read_tokens,
                                  cache_write_tokens=stats.cache_write_tokens)
            tokens_in = stats.input_tokens + stats.cache_read_tokens + stats.cache_write_tokens
            ms = int(stats.duration_ms or (self._clock() - started) * 1000)
            if result.failure is not None:
                if result.failure.kind != stream.CANCELLED:
                    engine.forget()
                logger.info("Meeting live %s: check n=%d reason=%s failed (%s) tokens_in=%d tokens_out=%d ms=%d",
                            self.job.meeting_id, number, reason, result.failure.kind, tokens_in, stats.output_tokens,
                            ms)
                return CheckOutcome(number, reason, failure=result.failure.kind, tokens_in=tokens_in,
                                    tokens_out=stats.output_tokens, ms=ms)
            answer: mc.LiveAnswer = result.answer
            call_at = max((float(line.end) for line in lines), default=0.0)
            items, dropped = mc.check_items(answer, wall, self.job.guests, found=found, busy=busy, call_at=call_at)
            if not self.cards_on and items:               # a plain recording: no cards during the call
                dropped = {**dropped, DROP_NO_CARDS: len(items)}
                items = []
            added = removed = 0
            if self.job.notes_on:
                added, removed = self.notes.apply(answer, upto=call_at)
                if self.folder is not None:
                    try:
                        self.notes.save(self.folder)
                    except OSError as exc:
                        logger.warning("Meeting live %s: the notes could not be saved (%s)", self.job.meeting_id,
                                       type(exc).__name__)
                logger.info("Meeting %s: notes run n=%d tokens_in=%d tokens_out=%d ms=%d added=%d dropped=%d",
                            self.job.meeting_id, number, tokens_in, stats.output_tokens, ms, added, removed)
            with self._lock:
                if marked_at is not None and self._marked_at == marked_at:
                    self._marked_at = None             # checked; a line marked during the run stays marked
                for item in items:
                    if item.kind == mc.KIND_EMAIL_LATER:
                        self.emails_later.append(item)
                    self.found.append(mc.FoundCard(item.kind, item.title, "waiting", item.start))
            kinds = {kind: sum(1 for item in items if item.kind == kind) for kind in mc.KINDS}
            logger.info("Meeting live %s: check n=%d reason=%s tokens_in=%d tokens_out=%d ms=%d found todo=%d "
                        "calendar=%d email=%d dropped=%d", self.job.meeting_id, number, reason, tokens_in,
                        stats.output_tokens, ms, kinds[mc.KIND_TODO], kinds[mc.KIND_CALENDAR],
                        kinds[mc.KIND_EMAIL_LATER], sum(dropped.values()))
            return CheckOutcome(number, reason, tuple(items), dict(dropped), added, removed, "", tokens_in,
                                stats.output_tokens, ms)
        finally:
            with self._lock:
                self._running = False


__all__ = ["BURST", "CALL_MAX", "PACE_S", "CheckOutcome", "HOUR_MAX", "LiveChecker", "NOTES_TALK_S", "NOTES_WORDS", "QUIET_S",
           "REASON_MARK", "REASON_NOTES", "SPACING_S"]
