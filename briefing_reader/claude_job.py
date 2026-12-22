"""The base of Jarvis's Claude Code jobs: one job at a time, the owner's Claude Code in a process of its own, with Jarvis
answering every permission prompt through its ``approve`` tool. A coding job (coder.runner.CoderJob) is the first kind.

    ClaudeJob(job_id, runner, exe, job_dir=..., wall_s=..., card_wait_s=..., on_change=..., ...)
        start()                     the job's thread: the loopback endpoint, the MCP config file, the process, the first
                                    message; raises JobBusy while any job of any kind runs (ONE slot for all kinds)
        answer(ask_id, choice)      the owner's click on the card that is shown (ANSWERS names the buttons). False when
                                    that card is not the one shown, the job has ended, or the job does not offer that button
        stop(reason)                kills the job's process tree
        snapshot()                  a copy of the state for the screen (read-only: nothing it holds is the job's own)
        join(timeout) / finished    the thread and everything it holds are gone

A kind is a subclass: it sets ``state`` and ``NAME`` (the word its log lines start with) and overrides the hooks below,
each a plain method. ``_decide`` is the one that answers an approve call; ``_ask`` is how it queues a card (one shown at a
time, first in first out; no answer within ``card_wait_s`` after it is shown is a Deny). ``state`` holds what the base
needs of it: status, ended, started_at, ended_at, ask, open_ask(card), close_ask(outcome), add_log(...), finish(...). A kind with
tools of its own (the PC job's look tool) also lists them (``_listing``), names them (``_known``) and answers them (``_tool``).

The end (any status) is decided by whoever asks first and carried out by the job's own thread: the process killed, the
endpoint closed, then what the kind adds, then the config file removed. ``on_change`` is called after every change of the
state, on whatever thread changed it and never under a lock of the job's: it must only queue. The wall cap rests while a
card waits (``_wall_used``).

Logs: the job's id, phases, decision kinds, counts, durations and fixed reason words only; never a path, a command, the
task or Claude's words.
"""

from __future__ import annotations

import copy
import itertools
import json
import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import config as app_config
from .agent.endpoint import Call, Endpoint
from .agent.tools import ToolResult, error
from .ask import cli
from .ask.stream import GuardTrip, parse_event
from .coder import state as cstate
from .desktop.backend import real_backend_blocked

logger = logging.getLogger(__name__)

MCP_FILE = "mcp.json"
APPROVE = "approve"
PRE_INIT_EVENTS = 20                   # system events tolerated before the init event
UNREADABLE_TEXT = "Jarvis couldn't read that step. Don't try it again."
ENDED_TEXT = "The job was stopped."


class JobBusy(Exception):
    """Another Claude job (of any kind) is still running (one at a time)."""


_guard = threading.Lock()
_active: "ClaudeJob | None" = None


def active_job() -> "ClaudeJob | None":
    """The job that holds the one slot, of whatever kind; None when it is free or the job has finished."""
    with _guard:
        return _active if _active is not None and not _active.finished else None


@dataclass
class _Pending:
    """A card on its way: shown when it is first in the queue; its answer, or its end, wakes its thread."""

    card: Any = field(repr=False)
    event: threading.Event = field(default_factory=threading.Event, repr=False)
    outcome: str = ""                  # allowed / allowed_job / denied / timed_out / stopped / ended
    shown_at: float | None = None
    decision: Any = field(default=None, repr=False)     # what the kind keeps with the card (the coder's policy.Decision)


def _allow(given: Mapping[str, Any]) -> ToolResult:
    return ToolResult(json.dumps({"behavior": "allow", "updatedInput": dict(given)}))


def _deny(message: str) -> ToolResult:
    return ToolResult(json.dumps({"behavior": "deny", "message": message}))


class ClaudeJob:
    NAME = "Claude"                    # the word its log lines start with ("Coder <id>: ...")
    ANSWERS = {"allow": "allowed", "deny": "denied", "stop": "stopped"}      # a button -> the outcome it settles a card with

    def __init__(self, job_id: str, runner: Any, exe: Path | str, *, job_dir: Path | str, wall_s: float, card_wait_s: float,
                 connect_s: float = 8.0, init_s: float = 60.0, poll_s: float = 0.5, exit_grace_s: float = 5.0,
                 settle_s: float = 1.0, on_change: Callable[[], None] | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.job_id = job_id
        self._runner = runner
        self._exe = exe
        self._job_dir = Path(job_dir)
        self._wall_s, self._card_wait_s = float(wall_s), float(card_wait_s)
        self._connect_s, self._init_s, self._poll_s, self._exit_grace_s = connect_s, init_s, poll_s, exit_grace_s
        self._settle_s = float(settle_s)
        self._on_change = on_change
        self._clock = clock
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self.state: Any = None                           # the kind's own state: set by its __init__
        self._thread: threading.Thread | None = None
        self._finished = threading.Event()
        self._process: Any = None
        self._endpoint: Endpoint | None = None
        self._end: tuple[str, str, str] | None = None    # (status, reason word, restore word the kind carries out or "")
        self._sealed = False                             # the thread has begun to carry the end out
        self._init_seen = False
        self._pre_init = 0
        self._garbage = 0
        self._result = ""                                # "" / ok / error / max_turns: the newest result event
        self._deferred = False                           # that result came while a helper's task was still open
        self._last_event = 0.0
        self._stdin_closed_at: float | None = None
        self._started = 0.0
        self._ask_since: float | None = None
        self._waited = 0.0                               # time with a card waiting: the wall cap does not count it
        self._queue: list[_Pending] = []
        self._ask_numbers = itertools.count(1)

    def __repr__(self) -> str:             # never the task, a folder or a path
        return f"{type(self).__name__}({self.job_id}, {self.state.status})"

    # ---- the kind's own parts (hooks) -------------------------------------------------------------------------------

    def _cwd(self) -> Path:
        """The folder the process starts in, and the one its init event must report."""
        raise NotImplementedError

    def _argv(self, mcp_file: Path) -> list[str]:
        """The process's whole command line (a ValueError ends the job as "argv")."""
        raise NotImplementedError

    def _env(self) -> dict[str, str]:
        """The process's whole environment."""
        raise NotImplementedError

    def _first_message(self) -> str:
        """The one message that goes in when the process is up."""
        raise NotImplementedError

    def _check_init(self, event: Mapping[str, Any]) -> None:
        """The init event as the kind requires it, else GuardTrip(reason): the job ends before its first turn."""
        raise NotImplementedError

    def _decide(self, tool: str, given: Mapping[str, Any], tool_id: str, who: str, call: Call) -> ToolResult:
        """The answer to one approve call that was read (the job has not ended): allow, deny, or a card through _ask."""
        raise NotImplementedError

    def _known(self, name: Any) -> bool:
        """A tool of this job's own server: the approve tool, and the kind's own tools (``_tool``) when it has any."""
        return name == APPROVE

    def _tool(self, name: str, args: Any, call: Call) -> ToolResult:
        """A call of one of the kind's own tools (the endpoint's threads; never under a lock of the job's). Never raises."""
        return error("Unknown tool.", "unknown")

    def _setup(self) -> bool:
        """The kind's own start-up when the clock starts, before the folder and the process; False when it ended the job."""
        return True

    def _make_folders(self) -> None:
        """The job's folders (OSError ends the job as "job_dir")."""
        self._job_dir.mkdir(parents=True, exist_ok=True)

    def _start_detail(self) -> str:
        """The words that follow "Claude Code started" in the log."""
        return ""

    def _who(self, tool_id: str) -> str:
        """Who an approve call is for (the lock is held; may wait on the condition for the stream to name the step)."""
        return ""

    def _accept(self, head: _Pending, choice: str, outcome: str) -> bool:
        """The shown card takes this button (the lock is held); False when it does not offer it."""
        return True

    def _take(self, event: Mapping[str, Any]) -> None:
        """One stream event into the state (the lock is held)."""

    def _after_feed(self) -> None:
        """Once an event is in the state, with no lock held: what a kind does that must not run under the lock (a read of the
        PC, say). Never raises."""

    def _open_tasks(self) -> int:
        """Helpers' tasks still open: a result that came while one was open waits for its notification."""
        return 0

    def _sealing(self) -> None:
        """The thread has begun to carry the end out (the lock is held)."""

    def _carry_out(self, status: str, restore: str) -> None:
        """What the kind does about its end once the process and the endpoint are gone."""

    def _tidy(self, restore: str) -> None:
        """The last clean-up, after the config file is removed."""

    def _end_summary(self) -> str:
        """The counts at the end of the log line (", 3 file(s)"; the lock is held)."""
        return ""

    # ---- from outside -----------------------------------------------------------------------------------------------

    @property
    def finished(self) -> bool:
        return self._finished.is_set()

    def start(self) -> None:
        global _active
        with _guard:
            if _active is not None and not _active._finished.is_set():
                raise JobBusy()
            if self._thread is not None:
                raise RuntimeError("a job starts once")
            _active = self
            self._thread = threading.Thread(target=self._main, name=f"{self.NAME.lower()}-job", daemon=True)
        self._thread.start()

    def join(self, timeout: float | None = None) -> bool:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
            return not thread.is_alive()
        return True

    def snapshot(self) -> Any:
        with self._lock:
            return copy.deepcopy(self.state)

    @property
    def pending_asks(self) -> int:
        with self._lock:
            return len(self._queue)

    def answer(self, ask_id: str, choice: str) -> bool:
        """The owner's click on the card that is shown. False when it is not the one shown, or the job has ended."""
        if not isinstance(choice, str) or not isinstance(ask_id, str):
            return False                               # a click is two words; anything else is no click (never a TypeError)
        outcome = self.ANSWERS.get(choice)
        if outcome is None:
            return False
        with self._lock:
            head = self._queue[0] if self._queue else None
            if head is None or head.card.ask_id != ask_id or head.outcome or self._end is not None:
                return False
            if not self._accept(head, choice, outcome):
                return False                           # that button was not on this card
            self._settle(head, outcome)
        logger.info("%s %s: a card was answered (%s)", self.NAME, self.job_id, choice)
        if choice == "stop":
            self.stop("stopped")
        self._notify()
        return True

    def stop(self, reason: str = "stopped") -> bool:
        """Kills the job at once. False when it had ended already."""
        logger.info("%s %s: stop asked (%s)", self.NAME, self.job_id, reason if reason.isidentifier() else "other")
        return self._request_end(cstate.STOPPED, reason if reason.isidentifier() else "stopped")

    # ---- the thread -------------------------------------------------------------------------------------------------

    def _notify(self) -> None:
        if self._on_change is None:
            return
        try:
            self._on_change()
        except Exception as exc:  # noqa: BLE001 - what is shown never changes the job
            logger.debug("%s %s: a change report failed (%s)", self.NAME, self.job_id, type(exc).__name__)

    def _main(self) -> None:
        try:
            if self._prepare():
                self._loop()
        except Exception as exc:  # noqa: BLE001 - a job must never take the app down
            logger.warning("%s %s: stopped by an unexpected error (%s)", self.NAME, self.job_id, type(exc).__name__)
            self._request_end(cstate.FAILED, "internal")
        finally:
            try:
                self._wrap_up()
            except Exception as exc:  # noqa: BLE001
                logger.warning("%s %s: the end failed (%s)", self.NAME, self.job_id, type(exc).__name__)
                with self._lock:
                    if not self.state.ended:
                        self.state.finish(cstate.FAILED, "internal", self._clock())
            finally:
                self._finished.set()
                global _active
                with _guard:
                    if _active is self:
                        _active = None
                self._notify()

    def _prepare(self) -> bool:
        if isinstance(self._runner, cli.SubprocessRunner) and real_backend_blocked():
            logger.info("%s %s: refused (the test guard is on)", self.NAME, self.job_id)
            self._request_end(cstate.FAILED, "test_guard")
            return False
        self._started = self._clock()
        with self._lock:
            self.state.started_at = self._started
        if not self._setup():
            return False
        try:
            self._make_folders()
        except OSError:
            self._request_end(cstate.FAILED, "job_dir")
            return False
        endpoint = Endpoint(self._listing, self._invoke, self._known,
                            tool_timeout_s=self._card_wait_s + 30.0)
        endpoint.start()
        self._endpoint = endpoint
        app_config.register_secret(endpoint.token)
        mcp_file = self._job_dir / MCP_FILE
        try:
            mcp_file.write_text(cli.agent_mcp_config(endpoint.url, endpoint.token), encoding="ascii", newline="\n")
            argv = self._argv(mcp_file)
        except (OSError, ValueError) as exc:
            logger.info("%s %s: not started (%s)", self.NAME, self.job_id, type(exc).__name__)
            self._request_end(cstate.FAILED, "argv")
            return False
        with self._lock:
            if self._end is not None:
                return False
            try:
                self._process = self._runner.start(argv, stdin_text="", env=self._env(), cwd=self._cwd())
            except OSError as exc:
                logger.warning("%s %s: Claude Code could not be started (%s)", self.NAME, self.job_id, type(exc).__name__)
                self._request_end(cstate.FAILED, "start")
                return False
        logger.info("%s %s: Claude Code started%s", self.NAME, self.job_id, self._start_detail())
        began = time.monotonic()
        while not endpoint.listed.wait(0.02) and self._end is None:
            if time.monotonic() - began >= self._connect_s:
                logger.info("%s %s: not connected yet; the first message goes in anyway", self.NAME, self.job_id)
                break
        with self._lock:
            if self._end is not None:
                return False
            self._process.send(cli.stream_message(self._first_message()))
        self._notify()
        return True

    def _loop(self) -> None:
        process = self._process
        while True:
            if self._end is not None or self._tick():
                return
            try:
                line = process.read_line(self._poll_s)
            except cli.OutputTooLong:
                logger.warning("%s %s: a line of output was too long", self.NAME, self.job_id)
                self._request_end(cstate.FAILED, "garbled")
                return
            if line is None:
                self._eof()
                return
            if not line:
                continue
            event = parse_event(line)
            if event is None:
                self._garbage += 1
                continue
            try:
                with self._lock:
                    skip = self._guard_init(event)
                    if not skip:
                        self._feed(event)
            except GuardTrip as trip:
                logger.warning("%s %s: the guard stopped it (%s)", self.NAME, self.job_id, trip.reason)
                self._request_end(cstate.FAILED, f"init:{trip.reason}")
                return
            if not skip:
                self._alone("after event", self._after_feed)
                self._notify()

    def _guard_init(self, event: Mapping[str, Any]) -> bool:
        """True when the event is a system event before init (skipped). The init event must pass the kind's check."""
        if self._init_seen:
            return False
        if event.get("type") == "system" and event.get("subtype") != "init":
            self._pre_init += 1
            if self._pre_init > PRE_INIT_EVENTS:
                raise GuardTrip("no_init")
            return True
        self._check_init(event)
        self._init_seen = True
        return False

    def _wall_used(self, now: float) -> float:
        waiting = now - self._ask_since if self._ask_since is not None else 0.0
        return now - self._started - self._waited - waiting

    def _tick(self) -> bool:
        """The clocks. True when the loop is over."""
        now = self._clock()
        if not self._init_seen and now - self._started >= self._init_s:
            logger.warning("%s %s: no init event in time", self.NAME, self.job_id)
            self._request_end(cstate.FAILED, "init:no_init")
            return True
        if self._wall_used(now) >= self._wall_s:
            logger.info("%s %s: the wall cap was reached", self.NAME, self.job_id)
            self._request_end(cstate.CAPPED, "wall_cap")
            return True
        with self._lock:
            # A result with no task open ends the conversation at once. One that came while a helper's task was open
            # waits for its notification and then for a quiet moment: the lead may be about to answer it.
            closing = (self._result and self._stdin_closed_at is None and self._open_tasks() == 0
                       and (not self._deferred or now - self._last_event >= self._settle_s))
        if closing:
            self._stdin_closed_at = now
            try:
                self._process.close_stdin()
            except OSError:
                pass
        if self._stdin_closed_at is not None and now - self._stdin_closed_at >= self._exit_grace_s:
            logger.info("%s %s: the process did not exit after its result", self.NAME, self.job_id)
            self._eof()
            return True
        return False

    def _eof(self) -> None:
        """The output ended: how the job ends follows its newest result."""
        if self._result == "ok":
            self._request_end(cstate.DONE, "done")
        elif self._result == "max_turns":
            self._request_end(cstate.CAPPED, "max_turns")
        elif self._result == "error":
            self._request_end(cstate.FAILED, "error")
        else:
            self._request_end(cstate.FAILED, "exit")

    def _feed(self, event: Mapping[str, Any]) -> None:
        """One stream event into the state (the lock is held)."""
        self._last_event = self._clock()
        self._take(event)
        if event.get("type") == "result":
            subtype = event.get("subtype")
            self._deferred = self._open_tasks() > 0
            if subtype == "error_max_turns":
                self._result = "max_turns"
                self._request_end(cstate.CAPPED, "max_turns")
            else:
                self._result = "ok" if subtype == "success" and not event.get("is_error") else "error"
        self._cond.notify_all()

    # ---- the end ----------------------------------------------------------------------------------------------------

    def _request_end(self, status: str, reason: str, restore: str = "") -> bool:
        """The first end wins (a stop may become a restore until the thread has begun carrying it out). The process dies
        now; the thread does the rest."""
        with self._lock:
            if self._end is not None and not (restore and self._end[0] == cstate.STOPPED and not self._sealed):
                return False
            self._end = (status, reason, restore)
            process = self._process
            for pending in self._queue:
                if not pending.outcome:
                    pending.outcome = "ended"
                    pending.event.set()
            self._cond.notify_all()
        if process is not None:
            self._alone("kill", process.kill)
        return True

    def _alone(self, step: str, run: Callable[[], Any]) -> None:
        """One clean-up step: whatever it raises is logged by its type name and nothing else is skipped."""
        try:
            run()
        except Exception as exc:  # noqa: BLE001 - the next steps must still run (a missing config file is no news)
            if not isinstance(exc, FileNotFoundError):
                logger.warning("%s %s: the end's %s step failed (%s)", self.NAME, self.job_id, step, type(exc).__name__)

    def _wrap_up(self) -> None:
        with self._lock:
            self._sealed = True
            self._sealing()
            status, reason, restore = self._end or (cstate.FAILED, "internal", "")
        process, self._process = self._process, None
        if process is not None:                        # each clean-up step stands alone: one that raises never skips the next
            self._alone("kill", process.kill)
            self._alone("wait", lambda: process.wait(5.0))
            self._alone("close", process.close)
        endpoint = self._endpoint
        if endpoint is not None:
            self._alone("endpoint", endpoint.close)
        self._carry_out(status, restore)
        self._alone("config file", (self._job_dir / MCP_FILE).unlink)
        self._alone("tidy", lambda: self._tidy(restore))
        with self._lock:
            self.state.finish(status, reason, self._clock())
            took = self.state.ended_at - self._started
            logger.info("%s %s: ended %s (%s) after %.0f s%s", self.NAME, self.job_id, status,
                        reason if reason.replace(":", "").replace("_", "").isalnum() else "other", took,
                        self._end_summary())
        if self._garbage:
            logger.info("%s %s: skipped %d unreadable output line(s)", self.NAME, self.job_id, self._garbage)

    # ---- the approve tool (the endpoint's threads) -------------------------------------------------------------------

    def _listing(self) -> list[dict[str, Any]]:
        return [{"name": APPROVE, "description": "Jarvis decides whether one step of the job may run.",
                 "inputSchema": {"type": "object", "properties": {"tool_name": {"type": "string"},
                                                                  "input": {"type": "object"},
                                                                  "tool_use_id": {"type": "string"}},
                                 "required": ["tool_name", "input"]}}]

    def _invoke(self, name: str, args: Any, call: Call) -> ToolResult:
        try:
            return self._approve(args, call) if name == APPROVE else self._tool(name, args, call)
        finally:
            self._notify()

    def _approve(self, args: Any, call: Call) -> ToolResult:
        if not isinstance(args, Mapping):
            return _deny(UNREADABLE_TEXT)
        tool, given, tool_id = args.get("tool_name"), args.get("input"), str(args.get("tool_use_id") or "")
        if not isinstance(tool, str) or not isinstance(given, Mapping):
            return _deny(UNREADABLE_TEXT)
        with self._cond:
            if self._end is not None:
                return _deny(ENDED_TEXT)
            who = self._who(tool_id)
        return self._decide(tool, given, tool_id, who, call)

    # ---- the cards --------------------------------------------------------------------------------------------------

    def _ask(self, build: Callable[[str], Any], call: Call, decision: Any = None) -> str:
        """Queues the card ``build(ask_id)`` makes, waits for its end and returns the outcome (allowed, allowed_job,
        denied, timed_out, stopped or ended)."""
        with self._lock:
            pending = _Pending(build(f"{self.job_id}-{next(self._ask_numbers)}"), decision=decision)
            self._queue.append(pending)
            if len(self._queue) == 1:
                self._show(pending)
        self._notify()
        outcome = self._wait_for(pending, call)
        self._notify()
        return outcome

    def _show(self, pending: _Pending) -> None:
        """The card is shown now (the lock is held): its wait begins, and the wall cap rests."""
        now = self._clock()
        pending.shown_at = now
        if self._ask_since is None:
            self._ask_since = now
        self.state.open_ask(pending.card)

    def _settle(self, pending: _Pending, outcome: str) -> None:
        """A card's end (the lock is held). The first end wins; the next card in line is shown."""
        if pending.outcome:
            return
        pending.outcome = outcome
        shown = self.state.ask is pending.card
        if pending in self._queue:
            self._queue.remove(pending)
        if shown:
            self.state.close_ask(outcome)
        if self._queue and self._end is None:
            if self.state.ask is None:
                self._show(self._queue[0])
        elif not self._queue and self._ask_since is not None:
            self._waited += self._clock() - self._ask_since
            self._ask_since = None
        pending.event.set()

    def _wait_for(self, pending: _Pending, call: Call) -> str:
        while True:
            if pending.event.wait(0.05):
                return pending.outcome
            with self._lock:
                if pending.outcome:
                    return pending.outcome
                if self._end is not None:
                    pending.outcome = "ended"
                    return "ended"
                if call.abandoned.is_set():
                    self._settle(pending, "timed_out")
                elif pending.shown_at is not None and self._clock() - pending.shown_at >= self._card_wait_s:
                    self._settle(pending, "timed_out")
                else:
                    continue
                return pending.outcome
