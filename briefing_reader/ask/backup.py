"""When Claude can't be used and the model on this PC can (local_llm): what Ask needs to get to it fast. No Qt.

``Reach``: can Claude's server be reached at all? A TCP connect (to the HTTPS proxy when there is one), asked only while
a run has said nothing; stream.run_cli stops the run early on a no.
``DownMemory``: Claude just couldn't be used, so the next Ask goes straight to this PC for a little while.
``caps_words``: why Ask's own count refused, for the label.
``capped`` and ``Gate``: the calendar read for the model on this PC, given up on when it is slow.
``unreachable_text``: the briefing rundown's run, stopped early the same way.
``while_reachable``: a Google read before Claude's run, given up on once Claude can't be reached either.

Nothing here logs anything but error types.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from ..live import NO_STEP, LiveStep, LiveTask
from ..local_llm import TEST_GUARD_ENV
from .stream import (ERROR, GARBLED, GUARD, LIMIT, MAX_TURNS, NO_INIT, NOT_SIGNED_IN, OFFLINE, REACH_STOP_S,
                     SCHEMA_RETRIES, SERVER_BUSY, TIMEOUT, TIMEOUT_WORKING, RunResult, clock_words, failure)
from .usage import LIMIT_DAY, LIMIT_HOUR, CapCheck

logger = logging.getLogger(__name__)

REACH_HOST = "api.anthropic.com"
REACH_PORT = 443
REACH_TRIES = 2
REACH_TRY_S = 2.0
REACH_GIVE_UP_S = 4.0            # nothing connected in this long (a name lookup that hangs): not reachable
MAY_WAIT_S = 0.5                 # the model on this PC is asked whether it can answer: waited for this long at first
MAY_AGAIN_S = 3.0                # it could not: asked again after this
REMEMBER_S = 30.0
REMEMBER_LIMIT_S = 300.0         # a plan limit: until it resets, at most this long
CALENDAR_CAP_S = 2.5
READ_FROM_S = 1.0                # a Google read still going after this: can Claude be reached at all? ...
READ_STOP_S = REACH_STOP_S       # ... and at this a no ends the wait: a read that is only slow has long finished
# A run that ended like this did reach Claude.
_ANSWERED = (GARBLED, SCHEMA_RETRIES, MAX_TURNS)


def _same_proxy(env: Mapping[str, str]) -> bool:
    """HTTPS_PROXY is set and nothing else says otherwise (HTTP_PROXY the same, no ALL_PROXY or NO_PROXY)."""
    found = {name.upper(): value.strip() for name, value in env.items() if value.strip()}
    return bool(found.get("HTTPS_PROXY")) and found.get("HTTP_PROXY", found["HTTPS_PROXY"]) == found["HTTPS_PROXY"] \
        and "ALL_PROXY" not in found and "NO_PROXY" not in found


def reach_address(env: Mapping[str, str]) -> tuple[str, int] | None:
    """Where the check connects: the child environment's HTTPS proxy when it has one, else Claude's server. None when
    Claude Code may go another way than this can tell (another proxy setting, or one that can't be read): then nothing
    is said to be unreachable."""
    if any(value.strip() for name, value in env.items() if name.upper() in ("HTTP_PROXY", "ALL_PROXY", "NO_PROXY")) \
            and not _same_proxy(env):
        return None
    proxy = next((value.strip() for name, value in env.items() if name.upper() == "HTTPS_PROXY" and value.strip()), "")
    if not proxy:
        return REACH_HOST, REACH_PORT
    try:
        parts = urlsplit(proxy if "://" in proxy else f"http://{proxy}")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        return (parts.hostname, port) if parts.hostname else None
    except ValueError:
        return None


class Reach:
    """``begin()`` before a run; calling it then says whether Claude can't be reached: False until the check it starts
    on the first call has failed REACH_TRIES times, or nothing connected in REACH_GIVE_UP_S. ``answered(result)`` after
    the run: an answer from a server the check called unreachable means the check is wrong on this network, and it is
    not trusted again this session. ``may_stop()``: ``ready`` says the model on this PC can answer (asked only when a
    run is about to be stopped: it connects to Ollama, which a busy PC can make slow to say, so it is asked on a thread
    of its own and a no only holds MAY_AGAIN_S; the check itself then starts afresh too). ``connect`` (tests) replaces
    socket.create_connection; without it, under the test guard, nothing is connected to."""

    def __init__(self, environ: Callable[[], Mapping[str, str]], *, ready: Callable[[], bool] = lambda: True,
                 connect: Callable[..., Any] | None = None, clock: Callable[[], float] = time.monotonic) -> None:
        self._environ = environ
        self._connect = connect
        self._ready = ready
        self._clock = clock
        self.trusted = True
        self.begin()

    def begin(self, *, busy_stops: bool = True) -> Reach:
        self.busy_stops = busy_stops         # False (the rundown): a busy server is not an unreachable one
        self._started: float | None = None
        self._connected = threading.Event()
        self._failed = threading.Event()
        self._said = False
        self._may = False
        self._may_from = float("-inf")       # when may_stop() may ask (again)
        self._look: tuple[threading.Event, list[bool]] | None = None     # its question on the way
        return self

    def may_stop(self) -> bool:
        if self._may:
            return True
        if self._look is None:
            if self._clock() < self._may_from:
                return False
            self._look = self._ask_ready()
            self._look[0].wait(MAY_WAIT_S)       # never longer: Cancel, Claude's words or the read may come meanwhile
        done, said = self._look
        if not done.is_set():
            return False
        self._look = None
        self._may = bool(said and said[0])
        if not self._may:
            self._may_from = self._clock() + MAY_AGAIN_S
            self._started, self._connected, self._failed = None, threading.Event(), threading.Event()
        return self._may

    def _ask_ready(self) -> tuple[threading.Event, list[bool]]:
        done: threading.Event = threading.Event()
        said: list[bool] = []

        def ask() -> None:
            try:
                said.append(bool(self._ready()))
            except Exception:  # noqa: BLE001 - unknown: a no
                pass
            finally:
                done.set()

        threading.Thread(target=ask, name="ask-ready", daemon=True).start()
        return done, said

    def __call__(self) -> bool:
        if not self.trusted:
            return False
        if self._started is None:
            self._start()
            return False
        down = not self._connected.is_set() and (self._failed.is_set()
                                                 or self._clock() - self._started >= REACH_GIVE_UP_S)
        self._said = self._said or down
        return down

    def _start(self) -> None:
        self._started = self._clock()
        connect, connected, failed = self._connect, self._connected, self._failed
        if connect is None and os.environ.get(TEST_GUARD_ENV, "") != "1":
            connect = socket.create_connection
        address = reach_address(self._environ()) if connect is not None else None
        if address is None:
            connected.set()
            return

        def tries() -> None:
            for _attempt in range(REACH_TRIES):
                try:
                    connect(address, timeout=REACH_TRY_S).close()
                except (OSError, ValueError):
                    continue
                connected.set()
                return
            failed.set()

        threading.Thread(target=tries, name="ask-reach", daemon=True).start()

    def answered(self, result: RunResult) -> None:
        if self._said and (result.failure is None or result.failure.kind in _ANSWERED):
            self.trusted = False
            logger.info("Ask: Claude answered although the check said it couldn't be reached; not checked again")


class DownMemory:
    """Claude couldn't be used moments ago. ``note(result)`` after every run (``mark`` False: a planner mode's run,
    which only ever clears it), ``active()`` -> (kind, message) while it holds, ``clear()``."""

    def __init__(self, clock: Callable[[], datetime]) -> None:
        self._clock = clock
        self._held: tuple[str, str, datetime, datetime] | None = None    # kind, message, from, until

    def note(self, result: RunResult, *, mark: bool = True) -> None:
        failure = result.failure
        if failure is None:
            self.clear()
            return
        if not mark or not result.started:
            return
        if failure.detail == TIMEOUT_WORKING or (failure.kind == ERROR and result.stats.output_tokens > 0):
            return                                  # Claude was answering: slow, or stuck on this one request
        now = self._clock()
        if failure.kind == LIMIT:
            resets = result.limit.resets_at if result.limit is not None else None
            seconds = REMEMBER_LIMIT_S if resets is None else min(REMEMBER_LIMIT_S, (resets - now).total_seconds())
        elif failure.kind in (OFFLINE, TIMEOUT, ERROR, SERVER_BUSY, NOT_SIGNED_IN) \
                or (failure.kind == GUARD and failure.detail == NO_INIT):
            seconds = REMEMBER_S
        else:
            return
        self._held = (failure.kind, failure.message, now, now + timedelta(seconds=seconds))

    def active(self) -> tuple[str, str] | None:
        held = self._held
        if held is None:
            return None
        kind, message, since, until = held
        if not since <= self._clock() < until:      # over (or the PC's clock was set back)
            self._held = None
            return None
        return kind, message

    def clear(self) -> None:
        self._held = None


def caps_words(caps: CapCheck | None, max_hour: int, max_day: int, now: datetime) -> str:
    """"this hour's 20 Ask runs are used up; Claude is back at 2:15 PM" for the Ask count's own refusal, else ""."""
    if caps is None or caps.limit not in (LIMIT_HOUR, LIMIT_DAY):
        return ""
    span, cap = ("this hour's", max_hour) if caps.limit == LIMIT_HOUR else ("today's", max_day)
    when = clock_words(caps.retry_at, now) if caps.retry_at is not None else "later"
    return f"{span} {cap} Ask runs are used up; Claude is back at {when}"


class Gate:
    """A LIVE task (or one of its steps) that takes nothing more once ``shut()``: a read given up on must not write
    over what came after it."""

    def __init__(self, target: Any, shut: threading.Event | None = None, lock: Any = None) -> None:
        self._target = target
        self._shut = shut or threading.Event()
        self._lock = lock or threading.RLock()

    def shut(self) -> None:
        with self._lock:
            self._shut.set()

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._target, name)
        if not callable(value):
            return value

        def call(*args: Any, **kwargs: Any) -> Any:
            with self._lock:
                if self._shut.is_set():
                    return NO_STEP               # takes anything, keeps nothing
                result = value(*args, **kwargs)
            if isinstance(result, (LiveTask, LiveStep)):
                return Gate(result, self._shut, self._lock)
            return result

        return call


def capped(work: Callable[[], Any], cap_s: float, cancel: threading.Event | None = None) -> Any:
    """``work()`` on a thread of its own: its result, or None when it failed, took longer than ``cap_s`` or Cancel was
    clicked (the thread is left to finish; its result is dropped)."""
    done = threading.Event()
    found: list[Any] = []

    def run() -> None:
        try:
            found.append(work())
        except Exception as exc:  # noqa: BLE001 - it answers without it
            logger.info("Local model: the calendar could not be read (%s)", type(exc).__name__)
        finally:
            done.set()

    threading.Thread(target=run, name="ask-calendar", daemon=True).start()
    until = time.monotonic() + cap_s
    while not done.wait(0.05) and time.monotonic() < until and not (cancel is not None and cancel.is_set()):
        pass
    return found[0] if done.is_set() and found else None


def unreachable_text(engine: Any, reach: Reach | None, down: DownMemory, prompt: str, **run: Any) -> RunResult:
    """``engine.run_text`` (the briefing rundown) stopped early as an Ask is when Claude can't be reached (``reach``: the
    planner's, None while the model on this PC may not answer), and the next Ask knows it. A reachable Claude is waited
    for however slow or busy, and only "can't be reached" is remembered: any other failure may be this one run's."""
    if reach is None:
        return engine.run_text(prompt, **run)
    result = engine.run_text(prompt, unreachable=reach.begin(busy_stops=False), **run)
    down.note(result, mark=result.failure is not None and result.failure.kind == OFFLINE)
    reach.answered(result)
    return result


def unreachable_result() -> RunResult:
    """What a run stopped early for that reason ends as, for an Ask that never got to its run."""
    return RunResult(failure=failure(OFFLINE, "unreachable"), started=True)


class GaveUp(Exception):
    """A read before Claude's run was given up on: Claude can't be reached (or Cancel was clicked)."""


def while_reachable(work: Callable[[], Any], unreachable: Reach, cancel: threading.Event | None = None) -> Any:
    """``work()``, a Google read, on a thread of its own: its result, or its exception. On a network that hangs one such
    read takes a minute or more, before Claude is even asked: one still going after READ_FROM_S has ``unreachable``
    asked afresh, and at READ_STOP_S it is given up on (GaveUp; the thread is left to finish and its result dropped)
    when Claude can't be reached and the model on this PC can answer. While Claude can be reached it is waited for,
    however slow."""
    unreachable.begin()
    done = threading.Event()
    found: list[Any] = []
    raised: list[BaseException] = []

    def run() -> None:
        try:
            found.append(work())
        except Exception as exc:  # noqa: BLE001 - raised again where it was asked for
            raised.append(exc)
        finally:
            done.set()

    threading.Thread(target=run, name="ask-read", daemon=True).start()
    began = time.monotonic()
    while not done.wait(0.05):
        if cancel is not None and cancel.is_set():
            raise GaveUp
        waited = time.monotonic() - began
        if waited >= READ_FROM_S and unreachable() and waited >= READ_STOP_S and unreachable.may_stop() \
                and not done.is_set():
            raise GaveUp
    if raised:
        raise raised[0]
    return found[0]
