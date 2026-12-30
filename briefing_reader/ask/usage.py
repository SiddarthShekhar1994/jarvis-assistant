"""How many planner runs Ask Jarvis made: the optional hourly and daily caps, and the extra-usage pause.

[ask] max_per_hour and max_per_day are 0 by default: no limit (the owner chose that on 2026-12-20). With 0 the Ask
count never refuses a run, a check reports UNLIMITED_LEFT runs left (CapCheck.no_hour_limit / no_day_limit say it
is no real number) and a bundle run keeps nothing back for typed Asks (there is nothing to reserve). A number the
owner sets still caps exactly as it always did. The extra-usage pause, the web research caps, the bundle's daily cap
and the standing agents' caps are not touched by this.

    UsageLog(path, max_per_hour=0, max_per_day=0, clock=..., max_research_per_hour=6,
             max_research_per_day=20, max_bundle_per_day=20)
        check(runs=1, research=0, bundle=0, reserve=0)   CapCheck: may ``runs`` more runs start
                         now, ``research`` of them web research runs, ``bundle`` of them runs of the
                         productivity bundle (a day plan, a meeting brief, a drafted nudge) while
                         ``reserve`` Ask runs stay free this hour for the owner's own requests? (and
                         how many of each are left: every check fills them all)
        start(kind="plan")   records a run as it starts (it counts even if Jarvis stops mid-run);
                         kind="research" for a web research run, KIND_PLAN_DAY / KIND_PREP /
                         KIND_NUDGE for a bundle run
        finish(run, ...) adds its duration, turns, token totals and outcome kind
        hold(until)      no run may start before ``until`` (Claude Code said a run would use extra
                         usage: Ask pauses until the plan's limit resets)
        counts(kind=None)   (runs in the last hour, in the last 24 hours), of one kind or all

A live meeting check (``kind="meeting_live"``, meeting_watch) is recorded here too but never counts
against any cap of this file: the live helper keeps its own per-call caps. ``counts(kind="meeting_live")``
gives those runs; every other kind leaves them out.

Every run counts against the Ask caps ([ask] max_per_hour / max_per_day, when they are not 0), web
research runs included; web research runs also count against their own caps ([research]
max_per_hour / max_per_day), and bundle runs against [productivity] max_runs_per_day; a bundle run is
refused when it would leave fewer than [productivity] reserve_ask_runs Ask runs this hour (typed Asks
never use that reserve; with no hourly cap there is no reserve).

%LOCALAPPDATA%\\briefing-reader\\ask_usage.json holds one entry per run: a random id, when it
started, how long it took, turns, input / output / cache token totals and the outcome kind (a web
research run also ``"kind": "research"``, a bundle run ``"kind": "plan_day" | "prep" | "nudge"``; a
planner run's entry has no kind); and the pause, when there is one. Never the request, the context
or anything the planner or the research wrote. Entries older than two days are pruned. An older
Jarvis reading the file counts a bundle run as a planner run (right for the Ask caps); one running
at the same time may write the file without the bundle kinds, which only undercounts the bundle
cap.

The file is the count for every Jarvis process (the app and ``--ask-text`` from the command line):
each check and each write reads it again under a lock file (ask_usage.json.lock), so runs made
by another process count here too and a write never drops them. An unreadable file counts as
empty (logged once, without its content); a failed write keeps this process's runs in memory, so
the caps still hold for it.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

USAGE_FILE = "ask_usage.json"
KEEP = timedelta(days=2)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
MAX_HOLD = timedelta(days=8)
LOCK_TIMEOUT_S = 3.0
_FIELDS = ("duration_ms", "turns", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
KIND_PLAN = "plan"
KIND_RESEARCH = "research"
# The productivity bundle's runs (each is also an Ask run): a day plan, a meeting brief, a nudge draft.
KIND_PLAN_DAY = "plan_day"
KIND_PREP = "prep"
KIND_NUDGE = "nudge"
BUNDLE_KINDS = frozenset({KIND_PLAN_DAY, KIND_PREP, KIND_NUDGE})
KIND_BUNDLE = "bundle"         # counts(kind=...): any bundle run
KIND_MEETING_LIVE = "meeting_live"   # a live meeting check (meeting_watch): counted, never against Ask's caps
# The scheduled briefing's rundown (rundown_ui.run_rundown): it counts for Ask's caps like any run, but Ask's caps never
# refuse it (heavy Ask use turned the next briefing into Jarvis's own ranking: bug hunt E-B7); it has its own daily cap.
KIND_RUNDOWN = "rundown"
LIMIT_HOUR, LIMIT_DAY = "hour", "day"   # CapCheck.limit
NO_LIMIT = 0                   # [ask] max_per_hour / max_per_day: no cap on the Ask count
UNLIMITED_LEFT = 1_000_000     # CapCheck.left_hour / left_day while there is no cap (never shown: no_hour_limit)
LIMIT_READ_PREFIX = "no (Ask limit used up"   # what limit_read_text says in <accounts> (planner.unreadable_note maps it)
OUTCOME_LIMITED = "limited"    # a run's outcome (usage file, traces): it ran, but the Ask cap kept its mail search off
OUTCOME_REFUSED = "refused"    # a run's outcome: it asked for a mail search and Jarvis ran none (every one refused, or no mail to read)
MAX_RUNDOWN_PER_DAY = 12       # a rundown per page (AM, PM), made again when follow-ups land, catch-up: a few a day
_KEPT_KINDS = BUNDLE_KINDS | {KIND_RESEARCH, KIND_MEETING_LIVE, KIND_RUNDOWN}


@dataclass(frozen=True)
class CapCheck:
    allowed: bool
    left_hour: int
    left_day: int
    message: str = ""          # why not (safe to show and log: no request text)
    retry_at: datetime | None = None
    held: bool = False         # refused by the extra-usage pause (not by a count)
    left_research_hour: int = 0    # web research runs left this hour ([research] max_per_hour)
    left_research_day: int = 0     # ... and today
    research_limit: bool = False   # refused by the web research caps (the Ask caps allow it)
    left_bundle_day: int = 0       # bundle runs left in the last 24 hours ([productivity] max_runs_per_day)
    bundle_limit: bool = False     # refused by the bundle's daily cap (the Ask caps allow it)
    limit: str = ""                # LIMIT_HOUR / LIMIT_DAY: the Ask count that refused it ("" for any other reason)
    no_hour_limit: bool = False    # [ask] max_per_hour is 0: left_hour is UNLIMITED_LEFT, not a count to show
    no_day_limit: bool = False     # [ask] max_per_day is 0: left_day is UNLIMITED_LEFT, not a count to show


def cap_words(cap: int) -> str:
    """An [ask] cap in plain words: the number, or "no limit" for 0."""
    return "no limit" if int(cap) <= NO_LIMIT else str(int(cap))


def left_hour_words(caps: CapCheck, noun: str = "run") -> str:
    """"7 runs" left this hour, or "no limit" while [ask] max_per_hour is 0 (``noun`` pluralised by the count)."""
    if caps.no_hour_limit:
        return "no limit"
    return f"{caps.left_hour} {noun}{'' if caps.left_hour == 1 else 's'}"


def _clock_words(moment: datetime, now: datetime | None = None) -> str:
    hour = moment.hour % 12 or 12
    text = f"{hour}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"
    if now is not None:
        try:
            if moment - now >= timedelta(hours=20):
                return f"{moment.strftime('%a')} {text}"
        except TypeError:
            pass
    return text


def limit_words(caps: CapCheck, max_hour: int, max_day: int, now: datetime | None = None) -> str:
    """Why a run that needed two Ask runs can't have them, in plain words and when it frees up: "I've used this hour's
    20 Ask runs; mail search is back at 2:15 PM". For the Ask count's own refusal (CapCheck.limit); "" for any other
    reason. No request text."""
    if caps.limit not in (LIMIT_HOUR, LIMIT_DAY):
        return ""
    hour = caps.limit == LIMIT_HOUR
    used_up = (caps.left_hour if hour else caps.left_day) <= 0
    span, cap = ("this hour's", max_hour) if hour else ("today's", max_day)
    when = _clock_words(caps.retry_at, now) if caps.retry_at is not None else "later"
    if used_up:
        return f"I've used {span} {cap} Ask runs; mail search is back at {when}."
    return (f"I have only one of {span} {cap} Ask runs left and a mail search needs two; "
            f"mail search is back at {when}.")


def limit_read_text(caps: CapCheck, now: datetime | None = None) -> str:
    """What <accounts> says of an account's mail while the Ask count keeps mail search off ("no (Ask limit used up;
    back at 2:15 PM)"): the model reads it, so it names the reason and the time and promises nothing."""
    if caps.limit not in (LIMIT_HOUR, LIMIT_DAY) or caps.retry_at is None:
        return ""
    return f"{LIMIT_READ_PREFIX}; mail search back at {_clock_words(caps.retry_at, now)})"


def hold_message(until: datetime, now: datetime | None = None) -> str:
    return (f"Ask is paused until {_clock_words(until, now)}: turn usage credits off at claude.ai/settings/usage "
            "(Claude Code said a request would use them)")


class _FileLock:
    """An exclusive lock on ``path`` shared by every process (msvcrt on Windows, fcntl elsewhere).
    When it can't be had within ``timeout`` the caller goes on without it (logged once)."""

    def __init__(self, path: Path, timeout: float = LOCK_TIMEOUT_S) -> None:
        self.path = path
        self.timeout = timeout
        self.locked = False
        self._fh: Any = None

    def __enter__(self) -> _FileLock:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(self.path, "a+b")   # noqa: SIM115 - closed in __exit__
        except OSError:
            self._fh = None
            return self
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                self._lock()
                self.locked = True
                return self
            except OSError:
                if time.monotonic() >= deadline:
                    return self
                time.sleep(0.02)

    def _lock(self) -> None:
        if sys.platform == "win32":
            import msvcrt

            self._fh.seek(0)
            msvcrt.locking(self._fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def __exit__(self, *_exc: Any) -> None:
        if self._fh is None:
            return
        try:
            if self.locked:
                if sys.platform == "win32":
                    import msvcrt

                    self._fh.seek(0)
                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            self.locked = False
            try:
                self._fh.close()
            except OSError:
                pass
            self._fh = None


# The lock under another name for other Jarvis files shared by processes (standing.store's counts).
FileLock = _FileLock


class UsageLog:
    def __init__(self, path: Path, *, max_per_hour: int = NO_LIMIT, max_per_day: int = NO_LIMIT,
                 clock: Callable[[], datetime] | None = None, max_research_per_hour: int = 6,
                 max_research_per_day: int = 20, max_bundle_per_day: int = 20,
                 max_rundown_per_day: int = MAX_RUNDOWN_PER_DAY) -> None:
        self.path = Path(path)
        self.lock_path = self.path.with_name(self.path.name + ".lock")
        self.max_per_hour = max(NO_LIMIT, int(max_per_hour))     # 0: no limit
        self.max_per_day = max(NO_LIMIT, int(max_per_day))
        self.max_research_per_hour = max(1, int(max_research_per_hour))
        self.max_research_per_day = max(1, int(max_research_per_day))
        self.max_bundle_per_day = max(1, int(max_bundle_per_day))
        self.max_rundown_per_day = max(1, int(max_rundown_per_day))
        self._clock = clock or (lambda: datetime.now().astimezone())
        self._lock = threading.Lock()
        # This process's runs by id: they count even when the file could not be written.
        self._local: dict[str, dict[str, Any]] = {}
        self._local_hold: datetime | None = None
        self._warned: set[str] = set()

    # ---- the file ----------------------------------------------------------------------------

    def _warn_once(self, key: str, text: str, *args: Any) -> None:
        if key not in self._warned:
            self._warned.add(key)
            logger.warning(text, *args)

    def _read(self) -> tuple[list[dict[str, Any]], datetime | None]:
        """The file's entries and pause (an unreadable file counts as empty)."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return [], None
        except (OSError, ValueError) as exc:
            self._warn_once("read", "Ask: could not read the usage counts (%s); counting from now",
                            type(exc).__name__)
            return [], None
        if not isinstance(data, dict):
            return [], None
        entries: list[dict[str, Any]] = []
        runs = data.get("runs")
        for item in runs if isinstance(runs, list) else ():
            if not isinstance(item, dict) or not isinstance(item.get("at"), str):
                continue
            at = _aware(item["at"])
            if at is None:
                continue
            entry: dict[str, Any] = {"at": at, "outcome": str(item.get("outcome") or "")[:30]}
            kind = item.get("kind")
            if isinstance(kind, str) and kind in _KEPT_KINDS:   # anything else (or none) is a planner run
                entry["kind"] = kind
            run_id = item.get("id")
            if isinstance(run_id, str) and run_id.isalnum() and len(run_id) <= 40:
                entry["id"] = run_id
            for name in _FIELDS:
                value = item.get(name)
                entry[name] = value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0
            entries.append(entry)
        hold = _aware(data.get("hold_until")) if isinstance(data.get("hold_until"), str) else None
        return entries, hold

    def _state(self, now: datetime) -> tuple[list[dict[str, Any]], datetime | None]:
        """Every run that counts now (the file's and this process's unsaved ones) and the pause."""
        entries, hold = self._read()
        for run_id in [run_id for run_id, entry in self._local.items() if not _recent(entry, now)]:
            del self._local[run_id]
        saved = {entry.get("id") for entry in entries}
        entries = [entry for entry in entries if _recent(entry, now)]
        entries += [dict(entry) for run_id, entry in self._local.items() if run_id not in saved]
        holds = [moment for moment in (hold, self._local_hold) if moment is not None and moment > now]
        if self._local_hold is not None and self._local_hold <= now:
            self._local_hold = None
        return entries, (max(holds) if holds else None)

    def _write(self, entries: list[dict[str, Any]], hold: datetime | None) -> bool:
        data: dict[str, Any] = {"runs": [{"id": entry.get("id", ""), "at": entry["at"].isoformat(timespec="seconds"),
                                          "outcome": entry["outcome"], **{name: entry[name] for name in _FIELDS},
                                          **({"kind": entry["kind"]} if entry.get("kind") in _KEPT_KINDS else {})}
                                         for entry in sorted(entries, key=lambda item: item["at"])]}
        if hold is not None:
            data["hold_until"] = hold.isoformat(timespec="seconds")
        part: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, part = tempfile.mkstemp(prefix=f"{self.path.name}.", suffix=".tmp", dir=self.path.parent)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(data, indent=1) + "\n")
            os.replace(part, self.path)
            part = None
            return True
        except OSError as exc:
            logger.warning("Ask: could not save the usage counts (%s); kept for this run only",
                           exc.strerror or type(exc).__name__)
            return False
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass

    # ---- reading ---------------------------------------------------------------------------

    def counts(self, now: datetime | None = None, kind: str | None = None) -> tuple[int, int]:
        """(runs in the last hour, runs in the last 24 hours): every run (None), every planner run
        (``kind="plan"``: all but web research, bundle runs included), the web research runs
        (``"research"``), one bundle kind (KIND_PLAN_DAY, KIND_PREP, KIND_NUDGE) or any bundle run
        (``"bundle"``)."""
        now = now or self._clock()
        with self._lock, _FileLock(self.lock_path):
            entries, _ = self._state(now)
        if kind is not None and kind != KIND_MEETING_LIVE:
            entries = [entry for entry in entries if not _is_live(entry)]
        if kind == KIND_MEETING_LIVE:
            entries = [entry for entry in entries if _is_live(entry)]
        elif kind == KIND_BUNDLE:
            entries = [entry for entry in entries if entry.get("kind") in BUNDLE_KINDS]
        elif kind in BUNDLE_KINDS:
            entries = [entry for entry in entries if entry.get("kind") == kind]
        elif kind is not None:
            entries = [entry for entry in entries if _is_research(entry) == (kind == KIND_RESEARCH)]
        return (sum(1 for entry in entries if now - entry["at"] < HOUR),
                sum(1 for entry in entries if now - entry["at"] < DAY))

    def hold_until(self, now: datetime | None = None) -> datetime | None:
        """When the extra-usage pause ends (None when there is none)."""
        now = now or self._clock()
        with self._lock, _FileLock(self.lock_path):
            return self._state(now)[1]

    def reserve_kept(self, reserve: int, runs: int = 1) -> int:
        """The Ask runs a bundle run of ``runs`` leaves this hour for the owner's own requests:
        [productivity] reserve_ask_runs, but never so many that [ask] max_per_hour has no room for
        the run itself (that reserve would refuse every plan, with no time it could ever run;
        warned once)."""
        wanted = max(0, int(reserve))
        if self.max_per_hour <= NO_LIMIT:
            return 0                  # no hourly cap: nothing to keep free, nothing to warn about
        kept = max(0, min(wanted, self.max_per_hour - max(1, int(runs))))
        if kept < wanted:
            self._warn_once("reserve", "Ask: [productivity] reserve_ask_runs (%d) leaves no room in [ask] "
                            "max_per_hour (%d); keeping %d", wanted, self.max_per_hour, kept)
        return kept

    def check(self, runs: int = 1, now: datetime | None = None, research: int = 0, bundle: int = 0,
              reserve: int = 0, rundown: bool = False) -> CapCheck:
        """May ``runs`` more runs start now, ``research`` of them web research runs, ``bundle`` of
        them bundle runs that leave ``reserve`` Ask runs this hour for the owner's own requests?
        Every run counts against the Ask caps; the research runs also against the research caps,
        the bundle runs against the bundle's daily cap and the reserve (reserve_kept). Whatever the arguments,
        the answer says how many runs of each kind are left (``left_bundle_day`` included). ``rundown=True``: the
        scheduled briefing's run, refused only by the pause or its own daily cap (max_rundown_per_day), never by
        Ask's caps."""
        now = now or self._clock()
        with self._lock, _FileLock(self.lock_path):
            entries, hold = self._state(now)
        entries = [entry for entry in entries if not _is_live(entry)]     # live meeting checks: their own caps
        entries.sort(key=lambda entry: entry["at"])
        hour = [entry["at"] for entry in entries if now - entry["at"] < HOUR]
        day = [entry["at"] for entry in entries if now - entry["at"] < DAY]
        no_hour, no_day = self.max_per_hour <= NO_LIMIT, self.max_per_day <= NO_LIMIT
        left_hour = UNLIMITED_LEFT if no_hour else self.max_per_hour - len(hour)
        left_day = UNLIMITED_LEFT if no_day else self.max_per_day - len(day)
        research_hour = [entry["at"] for entry in entries if _is_research(entry) and now - entry["at"] < HOUR]
        research_day = [entry["at"] for entry in entries if _is_research(entry) and now - entry["at"] < DAY]
        bundle_day = [entry["at"] for entry in entries if entry.get("kind") in BUNDLE_KINDS and now - entry["at"] < DAY]
        left_r_hour = self.max_research_per_hour - len(research_hour)
        left_r_day = self.max_research_per_day - len(research_day)
        left_b_day = self.max_bundle_per_day - len(bundle_day)
        lefts = {"left_research_hour": max(0, left_r_hour), "left_research_day": max(0, left_r_day),
                 "left_bundle_day": max(0, left_b_day), "no_hour_limit": no_hour, "no_day_limit": no_day}
        if hold is not None:
            return CapCheck(False, max(0, left_hour), max(0, left_day), hold_message(hold, now), hold, held=True,
                            **lefts)
        if rundown:                       # the scheduled briefing: only its own daily cap (and the pause above)
            rundown_day = [entry["at"] for entry in entries
                           if entry.get("kind") == KIND_RUNDOWN and now - entry["at"] < DAY]
            if len(rundown_day) + runs > self.max_rundown_per_day:
                retry = rundown_day[max(0, len(rundown_day) - self.max_rundown_per_day + runs - 1)] + DAY
                return CapCheck(False, max(0, left_hour), max(0, left_day),
                                f"Today's briefing runs are used up ({self.max_rundown_per_day} a day); "
                                f"try again after {_clock_words(retry, now)}", retry, **lefts)
            return CapCheck(True, max(0, left_hour), max(0, left_day), **lefts)
        if left_day < runs:
            index = max(0, len(day) - self.max_per_day + runs - 1)
            retry = day[index] + DAY if day else now
            return CapCheck(False, max(0, left_hour), max(0, left_day),
                            f"Ask's daily limit reached; try again after {_clock_words(retry, now)} "
                            f"({self.max_per_day} planner runs a day: [ask] max_per_day)", retry, limit=LIMIT_DAY,
                            **lefts)
        if left_hour < runs:
            index = max(0, len(hour) - self.max_per_hour + runs - 1)
            retry = hour[index] + HOUR if hour else now
            return CapCheck(False, max(0, left_hour), max(0, left_day),
                            f"Ask limit reached; try again after {_clock_words(retry, now)} "
                            f"({self.max_per_hour} planner runs an hour: [ask] max_per_hour)", retry,
                            limit=LIMIT_HOUR, **lefts)
        if research > 0 and left_r_day < research:
            index = max(0, len(research_day) - self.max_research_per_day + research - 1)
            retry = research_day[index] + DAY if research_day else now
            return CapCheck(False, left_hour, left_day,
                            f"Web research's daily limit reached; try again after {_clock_words(retry, now)} "
                            f"({self.max_research_per_day} research runs a day: [research] max_per_day)", retry,
                            research_limit=True, **lefts)
        if research > 0 and left_r_hour < research:
            index = max(0, len(research_hour) - self.max_research_per_hour + research - 1)
            retry = research_hour[index] + HOUR if research_hour else now
            return CapCheck(False, left_hour, left_day,
                            f"Web research limit reached; try again after {_clock_words(retry, now)} "
                            f"({self.max_research_per_hour} research runs an hour: [research] max_per_hour)", retry,
                            research_limit=True, **lefts)
        if bundle > 0 and left_b_day < bundle:
            index = max(0, len(bundle_day) - self.max_bundle_per_day + bundle - 1)
            retry = bundle_day[index] + DAY if bundle_day else now
            return CapCheck(False, left_hour, left_day,
                            f"Today's limit for plans, briefs and drafts is reached; try again after "
                            f"{_clock_words(retry, now)} ([productivity] max_runs_per_day)", retry,
                            bundle_limit=True, **lefts)
        reserve = self.reserve_kept(reserve, runs) if bundle > 0 else 0
        if bundle > 0 and left_hour - runs < reserve:
            index = max(0, min(len(hour) - 1, len(hour) - self.max_per_hour + runs + reserve - 1))
            retry = hour[index] + HOUR if hour else now
            return CapCheck(False, left_hour, left_day,
                            f"Jarvis keeps {reserve} Ask run{'' if reserve == 1 else 's'} this hour for your own "
                            f"requests; try again after {_clock_words(retry, now)}", retry, **lefts)
        return CapCheck(True, left_hour, left_day, **lefts)

    # ---- writing ---------------------------------------------------------------------------

    def start(self, now: datetime | None = None, kind: str = KIND_PLAN) -> str:
        """Record a run that starts now (``kind="research"`` for a web research run, a
        BUNDLE_KINDS word for a bundle run); returns its handle for finish()."""
        now = now or self._clock()
        run_id = uuid.uuid4().hex[:16]
        entry: dict[str, Any] = {"id": run_id, "at": now, "outcome": "started"}
        entry.update({name: 0 for name in _FIELDS})
        if isinstance(kind, str) and kind in _KEPT_KINDS:
            entry["kind"] = kind
        with self._lock, _FileLock(self.lock_path):
            self._local[run_id] = entry
            entries, hold = self._state(now)
            self._write(entries, hold)
        return run_id

    def finish(self, run: str, *, outcome: str, duration_ms: int = 0, turns: int = 0, input_tokens: int = 0,
               output_tokens: int = 0, cache_read_tokens: int = 0, cache_write_tokens: int = 0) -> None:
        values = {"duration_ms": duration_ms, "turns": turns, "input_tokens": input_tokens,
                  "output_tokens": output_tokens, "cache_read_tokens": cache_read_tokens,
                  "cache_write_tokens": cache_write_tokens}
        now = self._clock()
        with self._lock, _FileLock(self.lock_path):
            local = self._local.get(run)
            if local is not None:
                local["outcome"] = str(outcome)[:30]
                for name, value in values.items():
                    local[name] = int(value) if isinstance(value, int) and value >= 0 else 0
            entries, hold = self._state(now)
            for entry in entries:
                if entry.get("id") == run and local is not None:
                    entry.update({key: local[key] for key in ("outcome", *_FIELDS)})
            self._write(entries, hold)

    def relabel(self, run: str, outcome: str) -> None:
        """Change a finished run's outcome word (OUTCOME_LIMITED: the answer was partial). Nothing else changes."""
        now = self._clock()
        with self._lock, _FileLock(self.lock_path):
            local = self._local.get(run)
            if local is not None:
                local["outcome"] = str(outcome)[:30]
            entries, hold = self._state(now)
            changed = False
            for entry in entries:
                if entry.get("id") == run:
                    entry["outcome"] = str(outcome)[:30]
                    changed = True
            if changed or local is not None:
                self._write(entries, hold)

    def hold(self, until: datetime, now: datetime | None = None) -> datetime:
        """Pause Ask until ``until`` (kept to at most MAX_HOLD from now); returns the pause's end."""
        now = now or self._clock()
        until = min(until, now + MAX_HOLD)
        with self._lock, _FileLock(self.lock_path):
            if self._local_hold is None or until > self._local_hold:
                self._local_hold = until
            entries, hold = self._state(now)
            hold = max(hold, until) if hold is not None else until
            self._write(entries, hold)
        return hold


def _aware(text: Any) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def _is_live(entry: dict[str, Any]) -> bool:
    return entry.get("kind") == KIND_MEETING_LIVE


def _is_research(entry: dict[str, Any]) -> bool:
    return entry.get("kind") == KIND_RESEARCH


def _recent(entry: dict[str, Any], now: datetime) -> bool:
    return now - entry["at"] < KEEP and entry["at"] <= now + HOUR
