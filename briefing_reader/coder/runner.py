"""One coding job (PLAN-coder sections 2, 3, 4, 6): the owner's Claude Code working in a project folder, with Jarvis answering
every permission prompt through its own ``approve`` tool.

    CoderJob(task, title, folder, rules, runner, exe, job_dir=..., git=GitJob|None, on_change=..., ...)
        start()                     the job's thread: checkpoint and branch (git), the loopback endpoint, the MCP config
                                    file, the process; raises JobBusy while another job runs (one at a time)
        answer(ask_id, choice)      the owner's click on the card that is shown: "allow", "deny" or "stop" - or, on a card
                                    that offers it, "allow_job" / "allow_installs" (this step and every later one of the
                                    same shape in this job; installs, with a git checkpoint). The only way a card is
                                    answered (voice and typed words never reach it). False when that card is not the one
                                    shown, or does not offer that button
        stop(reason)                kills the job's process tree; what it changed stays as it is
        scrap()                     stops, keeps the work on the job's branch as "scrapped" (git), then undoes every
                                    change; the project folder itself is never deleted. Waits for it; True when done
        backtrack()                 stops and puts back only the last file change
        snapshot()                  a copy of the JobState for the screen (read-only: nothing it holds is the job's own)
        join(timeout) / finished    the thread and everything it holds are gone

``approve`` (policy.decide): ALLOW answers at once, after a copy of the file an Edit / Write is about to change (what
"backtrack" and a no-git scrap put back); REFUSE answers a plain refusal; ASK queues a card (one shown at a time, first in
first out) and waits for ``answer`` up to ``card_wait_s`` after it is shown: no answer is a Deny. ``on_change`` is called
after every change of the state, on whatever thread changed it and never under a lock of the job's: it must only queue.

The end (one of DONE / FAILED / STOPPED / CAPPED / SCRAPPED / BACKTRACKED) is decided by whoever asks first and carried out
by the job's own thread: the process killed, the endpoint closed, then the commit (done) or the restore (scrap, backtrack).
A git job that ends any other way (stopped, backtracked, capped, failed - also one that failed to start after the branch
was made) with no file changed is put back on the owner's own branch at once (``state.reverted``); with a change it stays
on its branch and the end card offers Undo.

Logs: the job's id, phases, decision kinds, counts, durations and fixed reason words only; never a path, a command, the
task or Claude's words.
"""

from __future__ import annotations

import copy
import itertools
import json
import logging
import queue
import secrets
import shutil
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .. import config as app_config
from ..agent.endpoint import Call, Endpoint
from ..agent.tools import ToolResult
from ..ask import cli
from ..ask.stream import GuardTrip, parse_event
from ..desktop.backend import real_backend_blocked
from . import argv as coder_argv
from . import policy
from . import state as cstate
from .git import GitError, GitJob

logger = logging.getLogger(__name__)

MCP_FILE = "mcp.json"
SNAPSHOT_DIR = "snapshots"
APPROVE = "approve"
ANSWERS = {"allow": "allowed", "allow_job": "allowed_job", "allow_installs": "allowed_job", "deny": "denied",
           "stop": "stopped"}
OFFERS = {"allow_job": policy.OFFER_JOB, "allow_installs": policy.OFFER_INSTALLS}   # the button -> the card's offer
SNAPSHOT_CAP = 20 * 1024 * 1024        # a file bigger than this is never changed without a card (no copy to undo with)
SAID_CAP = 300                         # Claude's words on a card
FIRST_MESSAGE_CAP = 4000
PRE_INIT_EVENTS = 20                   # system events tolerated before the init event
PARENT_WAIT_S = 0.5                    # an approve call can come before the stream line that names its step

NO_TEST_LINE = "This project has no test command Jarvis could find."
TEST_LINE = "The project's test command: `{command}` (run it exactly like this)."
DENIED_TEXT = "The owner said no. Don't try that again another way."
UNREADABLE_TEXT = "Jarvis couldn't read that step. Don't try it again."
ENDED_TEXT = "The job was stopped."
NO_COPY_TEXT = ("Jarvis couldn't keep a copy of that file to undo with, so it wasn't changed. Don't try it again another "
                "way.")


class JobBusy(Exception):
    """Another coding job is still running (one at a time)."""


_guard = threading.Lock()
_active: "CoderJob | None" = None


def active_job() -> "CoderJob | None":
    with _guard:
        return _active if _active is not None and not _active.finished else None


def job_dir_for(data_dir: Path | str, job_id: str) -> Path:
    return Path(data_dir) / "coder-jobs" / job_id


@dataclass
class _Pending:
    """An ASK card on its way: shown when it is first in the queue; its answer, or its end, wakes its thread."""

    card: cstate.AskCard = field(repr=False)
    event: threading.Event = field(default_factory=threading.Event, repr=False)
    outcome: str = ""                  # allowed / allowed_job / denied / timed_out / stopped / ended
    shown_at: float | None = None
    decision: policy.Decision | None = field(default=None, repr=False)     # what "Allow for this job" would remember


@dataclass(frozen=True)
class _Snap:
    n: int
    path: str = field(repr=False)      # never shown in a repr
    existed: bool


def _allow(given: Mapping[str, Any]) -> ToolResult:
    return ToolResult(json.dumps({"behavior": "allow", "updatedInput": dict(given)}))


def _deny(message: str) -> ToolResult:
    return ToolResult(json.dumps({"behavior": "deny", "message": message}))


def _wait_words(seconds: float) -> str:
    return f"{max(1, round(seconds / 60))} minutes" if seconds >= 60 else "time"


class CoderJob:
    def __init__(self, task: str, title: str, folder: Path | str, rules: policy.JobRules, runner: Any, exe: Path | str,
                 *, job_dir: Path | str, git: GitJob | None = None, job_id: str = "", model: str = "opus",
                 sub_model: str = "sonnet", max_turns: int = coder_argv.DEFAULT_MAX_TURNS, wall_s: float = 45 * 60.0,
                 card_wait_s: float = float(coder_argv.CARD_WAIT_S), connect_s: float = 8.0, init_s: float = 60.0,
                 poll_s: float = 0.5, exit_grace_s: float = 5.0, settle_s: float = 1.0,
                 on_change: Callable[[], None] | None = None, clock: Callable[[], float] = time.monotonic,
                 first_note: str = "") -> None:
        self._first_note = " ".join(str(first_note or "").split())[:160]   # the job's first line ("Picked planner-app.")
        self.job_id = job_id or (git.job_id if git is not None else secrets.token_hex(3))
        self.title = " ".join(str(title or "").split())[:80] or "Coding job"
        self.task = task
        self._folder = Path(folder)
        self._rules = rules
        self._runner = runner
        self._exe = exe
        self._job_dir = Path(job_dir)
        self._git = git
        self._model, self._sub_model, self._max_turns = model, sub_model, int(max_turns)
        self._wall_s, self._card_wait_s = float(wall_s), float(card_wait_s)
        self._connect_s, self._init_s, self._poll_s, self._exit_grace_s = connect_s, init_s, poll_s, exit_grace_s
        self._settle_s = float(settle_s)
        self._on_change = on_change
        self._clock = clock
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self.state = cstate.JobState(job_id=self.job_id, title=self.title, project=self._folder.name, task=task,
                                     model=model, sub_model=sub_model, max_turns=self._max_turns,
                                     folder=str(self._folder))
        self._thread: threading.Thread | None = None
        self._finished = threading.Event()
        self._process: Any = None
        self._endpoint: Endpoint | None = None
        self._end: tuple[str, str, str] | None = None    # (status, reason word, "" / "scrap" / "backtrack")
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
        self._parents: dict[str, str] = {}               # tool_use id -> the Agent tool_use id it ran under
        self._said: dict[str, str] = {}                  # agent -> its latest words
        self._snaps: list[_Snap] = []
        self._snap_numbers = itertools.count(1)
        self._edit_paths: dict[str, str] = {}            # tool_use id of an allowed edit -> its relative path
        self._counts: queue.Queue[str | None] = queue.Queue()
        self._counts_thread: threading.Thread | None = None

    def __repr__(self) -> str:             # never the task, a folder or a path
        return f"CoderJob({self.job_id}, {self.state.status})"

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
            self._thread = threading.Thread(target=self._main, name="coder-job", daemon=True)
        self._thread.start()

    def join(self, timeout: float | None = None) -> bool:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
            return not thread.is_alive()
        return True

    def snapshot(self) -> cstate.JobState:
        with self._lock:
            return copy.deepcopy(self.state)

    @property
    def pending_asks(self) -> int:
        with self._lock:
            return len(self._queue)

    def answer(self, ask_id: str, choice: str) -> bool:
        """The owner's click on the card that is shown. False when it is not the one shown, or the job has ended."""
        outcome = ANSWERS.get(choice)
        if outcome is None:
            return False
        with self._lock:
            head = self._queue[0] if self._queue else None
            if head is None or head.card.ask_id != ask_id or head.outcome or self._end is not None:
                return False
            if choice in OFFERS and head.card.offer != OFFERS[choice]:
                return False                           # that button was not on this card
            if outcome == "allowed_job":
                self._grant(head.decision)
            self._settle(head, outcome)
        logger.info("Coder %s: a card was answered (%s)", self.job_id, choice)
        if choice == "stop":
            self.stop("stopped")
        self._notify()
        return True

    def _grant(self, decision: policy.Decision | None) -> None:
        """The owner's "Allow for this job" (the lock is held): this shape of step, or installs, until the job ends."""
        if decision is None:
            return
        if decision.offer == policy.OFFER_INSTALLS and self._rules.checkpoint:
            self._rules.installs_ok = True
            self.state.add_log("NOTE", "Installs are allowed for the rest of this job.", tone="ask")
        elif decision.offer == policy.OFFER_JOB and decision.shape:
            self._rules.shapes.add(decision.shape)
            self.state.add_log("NOTE", f"Allowed for the rest of this job: {decision.shape.split(' ', 1)[-1]}", tone="ask")

    def stop(self, reason: str = "stopped") -> bool:
        """Kills the job at once; its files stay as they are. False when it had ended already."""
        logger.info("Coder %s: stop asked (%s)", self.job_id, reason if reason.isidentifier() else "other")
        return self._request_end(cstate.STOPPED, reason if reason.isidentifier() else "stopped")

    def scrap(self, timeout: float = 120.0) -> bool:
        """Stops and undoes the whole job (the work first kept on the job's branch as "scrapped", with git). Waits for it."""
        if not self._request_end(cstate.SCRAPPED, "scrapped", "scrap"):
            return False
        self.join(timeout)
        return self.state.status == cstate.SCRAPPED

    def backtrack(self, timeout: float = 60.0) -> bool:
        """Stops and puts back the last file change only. Waits for it."""
        if not self._request_end(cstate.BACKTRACKED, "backtracked", "backtrack"):
            return False
        self.join(timeout)
        return self.state.status == cstate.BACKTRACKED

    # ---- the thread -------------------------------------------------------------------------------------------------

    def _notify(self) -> None:
        if self._on_change is None:
            return
        try:
            self._on_change()
        except Exception as exc:  # noqa: BLE001 - what is shown never changes the job
            logger.debug("Coder %s: a change report failed (%s)", self.job_id, type(exc).__name__)

    def _main(self) -> None:
        try:
            if self._prepare():
                self._loop()
        except Exception as exc:  # noqa: BLE001 - a job must never take the app down
            logger.warning("Coder %s: stopped by an unexpected error (%s)", self.job_id, type(exc).__name__)
            self._request_end(cstate.FAILED, "internal")
        finally:
            try:
                self._wrap_up()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Coder %s: the end failed (%s)", self.job_id, type(exc).__name__)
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
            logger.info("Coder %s: refused (the test guard is on)", self.job_id)
            self._request_end(cstate.FAILED, "test_guard")
            return False
        self._started = self._clock()
        with self._lock:
            self.state.started_at = self._started
            if self._first_note:
                self.state.add_log("NOTE", self._first_note)
        if self._git is not None:
            try:
                branch = self._git.prepare(self.title)
            except GitError as exc:
                logger.info("Coder %s: not started (git %s)", self.job_id, exc.code)
                self._request_end(cstate.FAILED, f"git:{exc.code}")
                return False
            with self._lock:
                self.state.git, self.state.branch = True, branch
                self._rules.checkpoint = self._git.ready        # installs may be allowed for the job (Undo goes back)
            self._counts_thread = threading.Thread(target=self._counts_loop, name="coder-counts", daemon=True)
            self._counts_thread.start()
            self._notify()
        try:
            self._job_dir.mkdir(parents=True, exist_ok=True)
            (self._job_dir / SNAPSHOT_DIR).mkdir(exist_ok=True)
        except OSError:
            self._request_end(cstate.FAILED, "job_dir")
            return False
        endpoint = Endpoint(self._listing, self._invoke, lambda name: name == APPROVE,
                            tool_timeout_s=self._card_wait_s + 30.0)
        endpoint.start()
        self._endpoint = endpoint
        app_config.register_secret(endpoint.token)
        mcp_file = self._job_dir / MCP_FILE
        try:
            mcp_file.write_text(cli.agent_mcp_config(endpoint.url, endpoint.token), encoding="ascii", newline="\n")
            argv = coder_argv.build_coder_argv(
                self._exe, model=self._model, mcp_config_file=mcp_file, agents=coder_argv.agents_json(self._sub_model),
                max_turns=self._max_turns)
        except (OSError, ValueError) as exc:
            logger.info("Coder %s: not started (%s)", self.job_id, type(exc).__name__)
            self._request_end(cstate.FAILED, "argv")
            return False
        with self._lock:
            if self._end is not None:
                return False
            try:
                self._process = self._runner.start(argv, stdin_text="", env=coder_argv.coder_env(), cwd=self._folder)
            except OSError as exc:
                logger.warning("Coder %s: Claude Code could not be started (%s)", self.job_id, type(exc).__name__)
                self._request_end(cstate.FAILED, "start")
                return False
        logger.info("Coder %s: Claude Code started (model %s, helper %s)", self.job_id, self._model, self._sub_model)
        began = time.monotonic()
        while not endpoint.listed.wait(0.02) and self._end is None:
            if time.monotonic() - began >= self._connect_s:
                logger.info("Coder %s: not connected yet; the first message goes in anyway", self.job_id)
                break
        with self._lock:
            if self._end is not None:
                return False
            self._process.send(cli.stream_message(self._first_message()))
        self._notify()
        return True

    def _first_message(self) -> str:
        test = self._rules.test
        line = TEST_LINE.format(command=test.command) if test is not None else NO_TEST_LINE
        return f"{' '.join(str(self.task).split())[:FIRST_MESSAGE_CAP]}\n\n{line}"

    def _loop(self) -> None:
        process = self._process
        while True:
            if self._end is not None or self._tick():
                return
            try:
                line = process.read_line(self._poll_s)
            except cli.OutputTooLong:
                logger.warning("Coder %s: a line of output was too long", self.job_id)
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
                logger.warning("Coder %s: the guard stopped it (%s)", self.job_id, trip.reason)
                self._request_end(cstate.FAILED, f"init:{trip.reason}")
                return
            if not skip:
                self._notify()

    def _guard_init(self, event: Mapping[str, Any]) -> bool:
        """True when the event is a system event before init (skipped). The init event must pass check_coder_init."""
        if self._init_seen:
            return False
        if event.get("type") == "system" and event.get("subtype") != "init":
            self._pre_init += 1
            if self._pre_init > PRE_INIT_EVENTS:
                raise GuardTrip("no_init")
            return True
        coder_argv.check_coder_init(event, self._folder)
        self._init_seen = True
        return False

    def _wall_used(self, now: float) -> float:
        waiting = now - self._ask_since if self._ask_since is not None else 0.0
        return now - self._started - self._waited - waiting

    def _tick(self) -> bool:
        """The clocks. True when the loop is over."""
        now = self._clock()
        if not self._init_seen and now - self._started >= self._init_s:
            logger.warning("Coder %s: no init event in time", self.job_id)
            self._request_end(cstate.FAILED, "init:no_init")
            return True
        if self._wall_used(now) >= self._wall_s:
            logger.info("Coder %s: the wall cap was reached", self.job_id)
            self._request_end(cstate.CAPPED, "wall_cap")
            return True
        with self._lock:
            # A result with no task open ends the conversation at once. One that came while a helper's task was open
            # waits for its notification and then for a quiet moment: the lead may be about to answer it.
            closing = (self._result and self._stdin_closed_at is None and self.state.open_tasks == 0
                       and (not self._deferred or now - self._last_event >= self._settle_s))
        if closing:
            self._stdin_closed_at = now
            try:
                self._process.close_stdin()
            except OSError:
                pass
        if self._stdin_closed_at is not None and now - self._stdin_closed_at >= self._exit_grace_s:
            logger.info("Coder %s: the process did not exit after its result", self.job_id)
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
        kind = event.get("type")
        self._last_event = self._clock()
        if kind == "assistant":
            self._track(event)
        self.state.apply(event)
        if kind == "user":
            self._edits_done(event)
        elif kind == "result":
            subtype = event.get("subtype")
            self._deferred = self.state.open_tasks > 0
            if subtype == "error_max_turns":
                self._result = "max_turns"
                self._request_end(cstate.CAPPED, "max_turns")
            else:
                self._result = "ok" if subtype == "success" and not event.get("is_error") else "error"
        self._cond.notify_all()

    def _track(self, event: Mapping[str, Any]) -> None:
        message = event.get("message")
        if not isinstance(message, Mapping):
            return
        parent = str(event.get("parent_tool_use_id") or "")
        for block in message.get("content") or []:
            if not isinstance(block, Mapping):
                continue
            if block.get("type") == "tool_use" and block.get("id"):
                self._parents[str(block["id"])] = parent
                while len(self._parents) > 500:
                    del self._parents[next(iter(self._parents))]
            elif block.get("type") == "text" and str(block.get("text") or "").strip():
                self._said[self.state.agent_for(parent)] = str(block["text"])

    def _edits_done(self, event: Mapping[str, Any]) -> None:
        message = event.get("message")
        content = message.get("content") if isinstance(message, Mapping) else None
        if not isinstance(content, list) or self._git is None:
            return
        for block in content:
            if isinstance(block, Mapping) and block.get("type") == "tool_result":
                rel = self._edit_paths.pop(str(block.get("tool_use_id") or ""), "")
                if rel:
                    self._counts.put(rel)

    def _counts_loop(self) -> None:
        """Git's own numbers for an edited file, off the endpoint's thread and off the stream's."""
        while True:
            rel = self._counts.get()
            if rel is None:
                return
            try:
                added, removed = self._git.counts(rel) if self._git is not None else (0, 0)
            except GitError:
                continue
            with self._lock:
                self.state.set_counts(rel, added, removed)
            self._notify()

    # ---- the end ----------------------------------------------------------------------------------------------------

    def _request_end(self, status: str, reason: str, restore: str = "") -> bool:
        """The first end wins (a stop may become a scrap or a backtrack until the thread has begun carrying it out). The
        process dies now; the thread does the rest."""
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
            try:
                process.kill()
            except OSError:
                pass
        return True

    def _wrap_up(self) -> None:
        with self._lock:
            self._sealed = True
            self._rules.shapes.clear()                    # "Allow for this job" ends with the job
            self._rules.installs_ok = False
            status, reason, restore = self._end or (cstate.FAILED, "internal", "")
        process, self._process = self._process, None
        if process is not None:
            try:
                process.kill()
                process.wait(5.0)
                process.close()
            except OSError:
                pass
        endpoint = self._endpoint
        if endpoint is not None:
            endpoint.close()
        if self._counts_thread is not None:
            self._counts.put(None)
            self._counts_thread.join(15.0)
        if status == cstate.DONE:
            self._commit()
        elif restore == "scrap":
            self._scrap()
        elif restore == "backtrack":
            self._back_one()
        if status != cstate.DONE and restore != "scrap":
            self._leave_branch()
        try:
            (self._job_dir / MCP_FILE).unlink()
        except OSError:
            pass
        if restore or self._git is not None:
            shutil.rmtree(self._job_dir / SNAPSHOT_DIR, ignore_errors=True)
        with self._lock:
            self.state.finish(status, reason, self._clock())
            took = self.state.ended_at - self._started
            logger.info("Coder %s: ended %s (%s) after %.0f s, %d file(s), %d card(s), %d turn(s)", self.job_id, status,
                        reason if reason.replace(":", "").replace("_", "").isalnum() else "other", took,
                        len(self.state.files), self.state.asks, self.state.turns)
        if self._garbage:
            logger.info("Coder %s: skipped %d unreadable output line(s)", self.job_id, self._garbage)

    def _commit(self) -> None:
        if self._git is None:
            return
        try:
            self._git.commit(f"Jarvis: {self.title}")
        except GitError as exc:
            logger.warning("Coder %s: the commit failed (%s)", self.job_id, exc.code)
            with self._lock:
                self.state.add_log("NOTE", "Jarvis could not save a commit; the files are changed.", tone="bad")

    def _leave_branch(self) -> None:
        """A git job that ended (stopped, backtracked, capped or failed, also before it began) with no file changed: the
        owner goes back to their own branch at once. Undo does it with git's own plumbing and there is nothing to lose,
        since nothing changed. With a change, the branch stays and the end card offers "Undo the changes"."""
        git = self._git
        if git is None or not git.ready:
            return
        try:
            if git.changed():
                return
            git.undo()
        except (GitError, OSError) as exc:
            logger.warning("Coder %s: the owner's branch could not be put back (%s)", self.job_id,
                           exc.code if isinstance(exc, GitError) else type(exc).__name__)
            return
        with self._lock:
            self.state.reverted = True
            self.state.add_log("NOTE", "Nothing was changed, so you are back on your own branch.")
        logger.info("Coder %s: nothing changed, the owner's branch is back", self.job_id)

    def _scrap(self) -> None:
        """The work kept on the job's branch, then every change undone. The folder itself stays."""
        restored_by_git = False
        if self._git is not None:
            try:
                self._git.commit(f"Jarvis: {self.title} (scrapped)", kind="scrapped")
            except GitError as exc:
                logger.warning("Coder %s: the scrapped work could not be committed (%s)", self.job_id, exc.code)
            try:
                self._git.undo()
                restored_by_git = True
            except GitError as exc:
                logger.warning("Coder %s: undo failed (%s); the copies are put back instead", self.job_id, exc.code)
        for snap in reversed(self._snaps):
            if restored_by_git and self._inside(snap.path):
                continue                  # git put it back
            self._restore(snap)
        with self._lock:
            self.state.add_log("NOTE", "Scrapped: every change was undone.")

    def _back_one(self) -> None:
        with self._lock:
            snap = self._snaps[-1] if self._snaps else None
        if snap is not None and self._restore(snap):
            with self._lock:
                self.state.add_log("NOTE", "Went back one step: the last change was undone.")
        else:
            with self._lock:
                self.state.add_log("NOTE", "Nothing to go back to.")

    def _inside(self, path: str) -> bool:
        return policy.inside(Path(path), self._rules.folder)

    def _snap_file(self, n: int) -> Path:
        return self._job_dir / SNAPSHOT_DIR / str(n)

    def _restore(self, snap: _Snap) -> bool:
        target = Path(snap.path)
        try:
            if snap.existed:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(self._snap_file(snap.n), target)
            elif target.is_file() or target.is_symlink():
                target.unlink()
                parent = target.parent
                while parent != self._rules.folder and self._inside(str(parent)):
                    try:
                        parent.rmdir()
                    except OSError:
                        break
                    parent = parent.parent
            return True
        except OSError:
            logger.warning("Coder %s: a file could not be put back", self.job_id)
            return False

    def _snapshot(self, path: str) -> bool:
        """A copy of the file (or the fact it is absent) before it is changed. False: no copy, so no change."""
        target = Path(path)
        number = next(self._snap_numbers)
        try:
            existed = target.exists()
            if existed:
                if not target.is_file() or target.stat().st_size > SNAPSHOT_CAP:
                    return False
                shutil.copyfile(target, self._snap_file(number))
        except OSError:
            return False
        with self._lock:
            if self._end is not None:
                return False
            self._snaps.append(_Snap(number, str(target), existed))
        return True

    # ---- the approve tool (the endpoint's threads) -------------------------------------------------------------------

    def _listing(self) -> list[dict[str, Any]]:
        return [{"name": APPROVE, "description": "Jarvis decides whether one step of the job may run.",
                 "inputSchema": {"type": "object", "properties": {"tool_name": {"type": "string"},
                                                                  "input": {"type": "object"},
                                                                  "tool_use_id": {"type": "string"}},
                                 "required": ["tool_name", "input"]}}]

    def _invoke(self, name: str, args: Any, call: Call) -> ToolResult:
        try:
            return self._approve(args, call)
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
            if tool_id:
                self._cond.wait_for(lambda: tool_id in self._parents or self._end is not None, timeout=PARENT_WAIT_S)
            agent = self.state.agent_for(self._parents.get(tool_id))
        decision = policy.decide(tool, given, self._rules)
        logger.info("Coder %s: %s (%s)", self.job_id, decision.verdict, decision.kind)
        if decision.verdict == policy.REFUSE:
            with self._lock:
                self.state.note_decision(tool, given, decision, agent, tool_id)
            return _deny(f"Jarvis refused: {decision.what}. Don't try this again another way.")
        if decision.verdict == policy.ALLOW:
            return self._allowed(tool, given, decision, agent, tool_id, decision.path)
        return self._asked(tool, given, decision, agent, tool_id, call)

    def _allowed(self, tool: str, given: Mapping[str, Any], decision: policy.Decision, agent: str, tool_id: str,
                 path: str) -> ToolResult:
        if tool in policy.EDIT_TOOLS or tool == "NotebookEdit":
            if not path or not self._snapshot(path):
                return _deny(NO_COPY_TEXT)
        with self._lock:
            if self._end is not None:
                return _deny(ENDED_TEXT)
            if tool == "Bash" and decision.kind != policy.K_TEST:     # the owner allowed a command that is not the tests
                self.state.add_log("RUN", str(given.get("command") or ""), agent)
            else:
                self.state.note_decision(tool, given, decision, agent, tool_id)
            if tool in policy.EDIT_TOOLS and path and self._inside(path):
                self._edit_paths[tool_id] = self.state.relative(given.get("file_path"))
        return _allow(given)

    def _asked(self, tool: str, given: Mapping[str, Any], decision: policy.Decision, agent: str, tool_id: str,
               call: Call) -> ToolResult:
        said = " ".join(self._said.get(agent, self._said.get(cstate.AGENT_LEAD, "")).split())
        with self._lock:
            card = cstate.AskCard(ask_id=f"{self.job_id}-{next(self._ask_numbers)}", what=decision.what,
                                  detail=decision.detail, changes=decision.changes, kind=decision.kind,
                                  reason=said[:SAID_CAP], agent=agent, offer=decision.offer)
            pending = _Pending(card, decision=decision)
            self._queue.append(pending)
            if len(self._queue) == 1:
                self._show(pending)
        self._notify()
        outcome = self._wait_for(pending, call)
        self._notify()
        if outcome in ("allowed", "allowed_job"):
            path = ""
            if tool in policy.EDIT_TOOLS or tool == "NotebookEdit":
                resolved = policy.resolve_in(given.get("file_path") or given.get("notebook_path") or given.get("path"),
                                             self._rules.folder)
                path = str(resolved) if resolved is not None else ""
            allowed = replace(decision, verdict=policy.ALLOW)
            if tool == "Bash" and policy.is_test_run(str(given.get("command") or ""), self._rules.test):
                allowed = replace(allowed, kind=policy.K_TEST)
            return self._allowed(tool, given, allowed, agent, tool_id, path)
        if outcome == "timed_out":
            return _deny(f"The owner didn't answer in {_wait_words(self._card_wait_s)}; don't try that again.")
        if outcome in ("ended", "stopped"):
            return _deny(ENDED_TEXT)
        return _deny(DENIED_TEXT)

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
