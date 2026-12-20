"""One PC job (PLAN-full-access sections 1, 3d, 8, 9): the owner's Claude Code at PC scope. Its only command tool is PowerShell,
and every command goes through ``policy.decide``: refused, or a card the owner clicks. A ClaudeJob (briefing_reader/claude_job.py):
the one-job slot (shared with the coding job), the process, the endpoint, the clocks and the card queue are the base's.

    PcJob(words, runner, exe, parser, *, job_dir, jarvis_dirs, disk, security, look_reader=None, on_change=..., ...)
        start()                     the job's thread; raises JobBusy while any Claude job runs
        answer(ask_id, choice)      the owner's click on the card that is SHOWN: "allow", "deny" or "stop". The only way a card is
                                    answered; any other word, or a card that is not shown, is False. No "allow for this job"
        stop(reason) / snapshot() / join(timeout) / finished     as the base's

Before anything starts: the test guard, ``policy.request_problem(words)`` (FAILED "request:<kind>"), and a Jarvis that is
elevated (FAILED "elevated"). The job works in a new empty folder of its own, ``<job_dir>\\work``; mcp.json sits in <job_dir>.
At the end mcp.json goes and the two folders are removed with rmdir, only while empty (never a tree delete).

The card's way: approve -> decide -> REFUSE (a refused step, ``decision.tell`` to Claude) or CARD. A card is shown only when no
allowed command is still waiting for its result (ONE COMMAND AT A TIME); a call that waits longer than that command's timeout
plus a margin is denied. After the click and BEFORE the allow goes out, ``decide`` runs again on the same text (files, links and
folders may have changed while the card waited): if it is not the same card nothing runs (step "changed"). The allow's
``updatedInput`` is built by Jarvis: the command that was parsed and shown, ``description`` and a capped ``timeout``, nothing else.
``decide`` (it starts PowerShell's parser) never runs while the job's lock is held.

The source check (ledger.py), on every ``user`` event: a PowerShell result Jarvis did not allow or deny, a result that was not
announced, one that came twice, or one in a shape that cannot be checked (a result block in an event that is not a ``user``
event, or a ``user`` event with result fields and no readable result block) ends the job AT ONCE (process tree killed,
FAILED "unasked"). ``_decide`` never raises: whatever goes wrong in it is a plain deny. A command that was running when
the job ended was killed with it: its step ends "stopped halfway", never "done".

Caps: 20 turns (Claude Code's own), 20 minutes of wall time with the card waits INCLUDED, a card 10 minutes, then Deny.

The tripwire (security.py): ``security`` (a reader with ``read() -> SecurityState``) is required: no default skips it. The state when
the job starts is the baseline; when anything in it is unknown then (after a second read ~0.5 s later), the job does not start
(FAILED "security_unknown"). It is compared with the baseline (every field and every part of it) right before an allow goes out
(weaker: nothing runs), as soon as an allowed command's result arrives and before the next card is shown, every 5 s from the job's
clock while it runs, and once more at the very end however the job ended (after the process was killed). The baseline only goes up:
after a look that trips nothing it becomes the stronger of the two, part by part. Weaker kills the process tree and ends the job
FAILED "tripwire" (also when it had ended some other way already), with ``state.tripped`` holding the fixed words and one red line;
a "lower" or "off" trips at once, but when all that got weaker is "unknown" (a read that was slow, failed or hung) the security is
read once more ~0.5 s later and only that second answer counts. Reading never happens under the job's lock, and nothing is killed
under it either. A check that itself breaks is a trip, and never skips the clean-up. Jarvis puts nothing back.
The look tool (look.py): with a ``look_reader`` the job's own tool ``mcp__jarvis__look`` is listed by the endpoint, pre-allowed on the
command line and expected in the init event. A look is answered on the endpoint's thread: no card, no wait for one (also while a card
waits), never under the job's lock, bounded, and a stop ends the job at once. Its result never touches the one-command slot
(``_holding`` / ``_settling``). The state keeps a count and the latest kind. Its security_state answers through a bounded reader
of its own over the same security reader (never the tripwire's, so a look can never make the owner's allow wait) and changes
nothing in the tripwire's baseline.
Undo (undo.py, journal.py; only with a ``journal_folder``): when a card is made Jarvis reads what the command will change (``prepare``:
by its own code, never from Claude's words) and the card carries its undo line (or "Can't be undone."). At the click, in this order:
policy again (``decide``) -> the security look -> before-state read again and compared with the card's (changed: the step is "changed",
nothing runs, Claude gets CHANGED_TEXT) -> the journal's "doing" line (kept bytes and the line, fsync'd; a JournalError: nothing runs)
-> the allow goes out. Any of them failing: nothing runs; a "doing" line whose command was then not allowed is closed as "failed"
("not_run"). When the result comes: the security look first, then (on a thread of its own, bounded: the job's watch never waits for
a slow disk) settle and the journal's "done" (or "failed" for an error result), before the next card may show. A job that ends
mid-command leaves "doing" (the step is "stopped halfway" and a note says it may be half done).
``undo(step, confirm)`` and ``undo_job(confirmed)`` work from the journal and only while this job is not running and nothing of it
is still moving or being closed (a job that was never started here - a restart - may); a job that was asked for an Undo starts no
more; they return pcjob.undo's Outcome / JobUndo, never raise, and the step's ``undo_state`` says undone / asks / refused (an
"undone" stays; a "busy" changes nothing). Nothing slow (prepare reads, hashes, the journal's fsync, an undo) ever runs under the
job's lock.
The recycle tool (recycle_tool.py; with a journal): ``mcp__jarvis__recycle`` {"paths": [...]} makes its card ITSELF inside the call:
the same queue, one-command-at-a-time slot, answer words and time-out as a command's card; judged by the policy's write rules and the
bin's checks and walk and its room for the whole batch (one bad path refuses the whole call), identity taken when the card is made
(a folder's contents too) and checked at the click, never a permanent delete. A "recycle" step in the journal; its undo takes the
items back out of the bin. The call never raises. The move stops when the job ends, and its worker is tracked until it REALLY ends:
while it is alive no Undo is allowed and the slot stays taken; when the time runs out Claude is told an item may still land in the
bin (its identity is void then, so a late call refuses), and the closing journal line is written when the worker ends.
Logs: the job's id, decision kinds, counts, durations and fixed reason words only (a look: its kind, how many entries, a fixed
outcome word; an undo step: its shape and state); never a command, a path, a key, a name, a text or any words.
"""

from __future__ import annotations

import ctypes
import itertools
import logging
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..agent.endpoint import Call
from ..agent.tools import ToolResult, error
from ..claude_job import APPROVE, ENDED_TEXT, ClaudeJob, _allow, _deny, _Pending
from ..coder import state as cstate
from ..desktop.backend import RealBackendInTests, real_backend_blocked
from . import argv as pc_argv
from . import decision as dec
from . import look as plook
from . import policy
from . import recycle_tool as rtool
from . import security as sec
from . import state as pstate
from . import undo as pundo
from .journal import PcJournal
from .ledger import ALLOW, DENY, POWERSHELL, Ledger
from .paths import Disk

logger = logging.getLogger(__name__)

WORK_DIR = "work"
FIRST_MESSAGE_CAP = 4000
SAID_CAP = 300                         # Claude's description on a card
WALL_S = 20 * 60.0
TIMEOUT_CAP_MS = 600_000               # the most a command may run (ms), whatever Claude asks for
DEFAULT_TIMEOUT_MS = 120_000           # what a command with no timeout of its own is given time for (Claude Code's default)
BUSY_MARGIN_S = 30.0                   # a running command's result may come this long after its timeout
UNASKED_TEXT = "Claude Code ran a step Jarvis never approved. The job was stopped."
WATCH_S = 5.0                          # the security check runs this often while the job does
SECOND_LOOK_S = 0.5                    # an "unknown" is looked at once more this much later; only the second answer counts
UNREADABLE_TEXT = "Jarvis couldn't read whether the antivirus, the firewall and UAC are on, so the job did not start."

DENIED_TEXT = "The owner said no. Don't try that again another way."
BUSY_TEXT = "One command at a time: the one before this is still running. Wait for its result, then ask again."
CHANGED_TEXT = ("Things changed while the owner was deciding, so nothing ran. Look again and ask again if it is still "
                "needed.")
REPEAT_TEXT = "That step's id was missing or already used. Don't try it again."
JOURNAL_TEXT = "Jarvis couldn't save what it needs to undo this, so nothing ran. Don't try it again."
FAILED_TEXT = "Something went wrong inside Jarvis, so it stopped. Look at what was changed before going on; don't try another way."
HALF_DONE_TEXT = "A step was still running when the job ended, so it may be half done. Undo shows what can be put back."
UNDO_OFF = "no_undo"                      # undo asked for on a job with no journal
UNDO_WAIT = "job_running"                # undo asked for while this job still runs
UNDO_STARTED_TEXT = "An Undo was asked for on this job: it cannot be started now."
_CHANGED, _JOURNAL = "changed", "journal"
CLOSE_WAIT_S = 1.0                       # the end of a job waits this long (at most) for the closing lines of its steps: a slow
                                         # disk delays neither the last security look nor the end (an Undo then waits, see _undo_closed)


def job_dir_for(data_dir: Path | str, job_id: str) -> Path:
    return Path(data_dir) / "pc-jobs" / job_id


def _is_elevated() -> bool:
    """True when Jarvis itself runs as an administrator (a PC job never starts then), or when that can't be told."""
    if real_backend_blocked():
        raise RealBackendInTests("the elevation check never runs while the tests run")
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return True


@dataclass(frozen=True)
class _Held:
    """What a queued card keeps: the decision the owner was shown, and the parts of the call the allow is built from."""

    decision: dec.Decision = field(repr=False)
    tool_id: str = field(repr=False)
    description: str | None = field(repr=False)
    timeout_ms: int | None = field(repr=False)
    before: Any = field(default=None, repr=False)        # what was saved of the step when the card was made (pundo.Before) or None
    seq: int = 0                                         # the step's number: its line in the journal
    undo_line: str = field(default="", repr=False)

    @property
    def timeout_s(self) -> float:
        return (self.timeout_ms or DEFAULT_TIMEOUT_MS) / 1000.0

    def updated_input(self) -> dict[str, Any]:
        """The input that runs: the command that was shown, Claude's description, a capped timeout. No other key."""
        out: dict[str, Any] = {"command": self.decision.detail}
        if self.description is not None:
            out["description"] = self.description
        if self.timeout_ms is not None:
            out["timeout"] = self.timeout_ms
        return out


class _RecycleRun:
    """What one recycle call has done so far, for its catch-all: the step's token, whether the move was begun, and its worker."""

    def __init__(self) -> None:
        self.token = ""
        self.started = False
        self.move: pundo.Move | None = None


def _same_card(shown: dec.Decision, now: dec.Decision) -> bool:
    keys = ("verdict", "kind", "risk", "what", "detail", "undo_shape", "targets")
    return all(getattr(shown, key) == getattr(now, key) for key in keys)


class PcJob(ClaudeJob):
    NAME = "PC"

    def __init__(self, words: str, runner: Any, exe: Path | str, parser: Any, *, job_dir: Path | str,
                 jarvis_dirs: tuple[str, ...], disk: Disk, security: Any, look_reader: Any = None,
                 journal_folder: Path | str | None = None, seams: pundo.Seams | None = None, undo_limit_s: float = pundo.LIMIT_S,
                 job_id: str = "", model: str = pc_argv.DEFAULT_MODEL,
                 own_tools: tuple[str, ...] = (), max_turns: int = pc_argv.DEFAULT_MAX_TURNS, wall_s: float = WALL_S,
                 card_wait_s: float = float(pc_argv.CARD_WAIT_S), connect_s: float = 8.0, init_s: float = 60.0,
                 poll_s: float = 0.5, exit_grace_s: float = 5.0, settle_s: float = 1.0,
                 on_change: Callable[[], None] | None = None, clock: Callable[[], float] = time.monotonic,
                 environ: Mapping[str, str] | None = None, elevated: Callable[[], bool] | None = None) -> None:
        super().__init__(job_id or secrets.token_hex(3), runner, exe, job_dir=job_dir, wall_s=wall_s,
                         card_wait_s=card_wait_s, connect_s=connect_s, init_s=init_s, poll_s=poll_s,
                         exit_grace_s=exit_grace_s, settle_s=settle_s, on_change=on_change, clock=clock)
        self._words = words
        self._model = model
        self._max_turns = int(max_turns)
        self._work = self._job_dir / WORK_DIR
        self._environ = pc_argv.pc_env(environ)
        self._policy_job = policy.PolicyJob(parser=parser, environ=self._environ, jarvis_dirs=tuple(jarvis_dirs),
                                            folder=str(self._work), disk=disk)
        self._elevated = elevated if elevated is not None else _is_elevated
        self._check = sec.BoundedReader(security)         # the reader, bounded: it never raises and never takes long
        self._looker = (plook.Look(look_reader, environ=self._environ, jarvis_dirs=tuple(jarvis_dirs), folder=str(self._work),
                                 disk=disk, security=sec.BoundedReader(security)) if look_reader is not None else None)
        self._undo: pundo.PcUndo | None = None
        if journal_folder is not None:                   # Undo and the recycle tool: the journal, and the seams to reach the PC with
            try:
                if seams is None:
                    from . import undo_win
                    seams = undo_win.real_seams()        # (RealBackendInTests while the tests run: they pass pretend seams)
                self._undo = pundo.PcUndo(PcJournal(journal_folder, self.job_id), self._policy_job, seams.files, seams.registry,
                                          seams.bin, limit_s=undo_limit_s)
            except Exception as exc:  # noqa: BLE001 - no Undo, no recycle tool: the job goes on and every card says "Can't be undone."
                logger.warning("PC %s: Undo is off (%s)", self.job_id, type(exc).__name__)
                self._undo = None
        extra = tuple(tool for tool, wanted in ((plook.TOOL, look_reader is not None), (rtool.TOOL, self._undo is not None))
                      if wanted and tool not in own_tools)
        self._own = pc_argv.own_tool_names((*own_tools, *extra))
        self._ledger = Ledger(self._own)
        self._open: dict[str, tuple[int, Any]] = {}      # tool id -> (step, what was saved): "doing" is journaled, no end yet
        self._recycles = itertools.count(1)
        self._moving: pundo.Move | None = None            # a recycle batch whose worker has not ended yet
        self._closers: list[threading.Thread] = []        # the threads writing the closing lines of finished commands
        self._undo_asked = False                          # an Undo was asked for on this job: it starts no more
        self._baseline: sec.SecurityState | None = None   # the state when the job started
        self._last_read = 0.0
        self._settling = ""                               # the allowed command whose result came and is being checked
        self._settling_error = False                      # ... and whether that result was an error
        self._holding = ""                               # the tool_use id of an allowed command with no result yet
        self._hold_until = 0.0
        self.state = pstate.PcJobState(job_id=self.job_id, title="PC job", model=model, max_turns=self._max_turns)

    def start(self) -> None:
        """The job's thread. Never after an Undo was asked for on this job (an Undo and a job never overlap)."""
        if self._undo_asked:
            raise RuntimeError(UNDO_STARTED_TEXT)
        super().start()

    # ---- the base's hooks -------------------------------------------------------------------------------------------

    def _cwd(self) -> Path:
        """The job's own empty work folder."""
        return self._work

    def _argv(self, mcp_file: Path) -> list[str]:
        """The PC job's own command line."""
        return pc_argv.build_pc_argv(self._exe, mcp_config_file=mcp_file, model=self._model, own_tools=self._own,
                                     max_turns=self._max_turns)

    def _env(self) -> dict[str, str]:
        """The PC job's own environment (the same one the policy reads)."""
        return dict(self._environ)

    def _listing(self) -> list[dict[str, Any]]:
        """The approve tool, and the look tool and the recycle tool when the job has them."""
        return [*super()._listing(), *([self._looker.listing()] if self._looker is not None else []),
                *([rtool.listing()] if self._undo is not None else [])]

    def _known(self, name: Any) -> bool:
        return name == APPROVE or (self._looker is not None and name == plook.TOOL_NAME) \
            or (self._undo is not None and name == rtool.TOOL_NAME)

    def _tool(self, name: str, args: Any, call: Call) -> ToolResult:
        """A look: answered here, on the endpoint's thread, never under the job's lock and with no card. A stop (or a call Claude Code
        gave up on) ends the wait at once. The state keeps the count and the kind; the log the kind, the number of entries and a
        fixed outcome word. A recycle: its card is made here, inside the call (``_recycle``)."""
        if self._undo is not None and name == rtool.TOOL_NAME:
            return self._recycle(args, call)
        look = self._looker
        if look is None or name != plook.TOOL_NAME:
            return error("Unknown tool.", "unknown")
        if self._end is not None:
            return ToolResult(plook.ENDED_TEXT)
        answer = look.answer_full(args, lambda: self._end is not None or call.abandoned.is_set())
        with self._lock:
            if answer.ok:
                self.state.looked(answer.kind)
        logger.info("PC %s: look %s (%d entries, %s)", self.job_id, answer.kind or "none", answer.entries, answer.outcome)
        return ToolResult(answer.text)

    def _first_message(self) -> str:
        """The owner's words only, capped."""
        return " ".join(str(self._words).split())[:FIRST_MESSAGE_CAP]

    def _check_init(self, event: Mapping[str, Any]) -> None:
        """The init event must pass check_pc_init for the work folder."""
        pc_argv.check_pc_init(event, self._work, self._own)

    def _setup(self) -> bool:
        """The owner's words must not ask for what is never done; Jarvis itself must not be elevated; the antivirus, the firewall
        and UAC must be readable (that reading is the baseline the tripwire compares with)."""
        problem = policy.request_problem(self._words)
        if problem:
            logger.info("PC %s: not started (%s)", self.job_id, problem)
            self._request_end(cstate.FAILED, f"request:{problem}")
            return False
        if self._elevated():
            logger.info("PC %s: not started (elevated)", self.job_id)
            self._request_end(cstate.FAILED, "elevated")
            return False
        baseline = self._check.read()                    # (the job thread; no lock)
        if baseline.unreadable:
            if not self._pause(SECOND_LOOK_S):
                return False                             # stopped meanwhile: the job is over, and no second read
            baseline = self._check.read()
        if baseline.unreadable:
            logger.info("PC %s: not started (security_unknown)", self.job_id)
            with self._lock:
                self.state.add_note(UNREADABLE_TEXT, "bad")
            self._request_end(cstate.FAILED, "security_unknown")
            return False
        self._baseline = baseline
        self._last_read = self._clock()
        return True

    def _make_folders(self) -> None:
        """The job's folder and a new empty work folder in it (an old one is an error, never reused)."""
        super()._make_folders()
        self._work.mkdir()

    def _start_detail(self) -> str:
        """The model."""
        return f" (model {self._model})"

    def _wall_used(self, now: float) -> float:
        """The wall clock does not rest while a card waits."""
        return now - self._started

    def _tick(self) -> bool:
        """The base's clocks, the calls that waited too long for a running command, and the security check every WATCH_S."""
        self._expire_held()
        if self._watch():
            return True
        return super()._tick()

    def _accept(self, head: _Pending, choice: str, outcome: str) -> bool:
        """Only a card that is shown takes a button. An allow holds the one command slot from the click on."""
        if head.shown_at is None:
            return False
        if outcome == "allowed" and isinstance(head.decision, _Held):
            self._holding = head.decision.tool_id
            self._hold_until = self._clock() + head.decision.timeout_s + BUSY_MARGIN_S
        return True

    def _show(self, pending: _Pending) -> None:
        """One command at a time: while an allowed command has no result, no card is shown (it is, when the result comes)."""
        if self._holding:
            return
        super()._show(pending)

    def _take(self, event: Mapping[str, Any]) -> None:
        """The event into the state, the announced tool calls and the source check."""
        self.state.apply(event)
        kind = event.get("type")
        message = event.get("message")
        content = message.get("content") if isinstance(message, Mapping) else None
        blocks = content if isinstance(content, list) else []
        results = [block for block in blocks if isinstance(block, Mapping) and block.get("type") == "tool_result"]
        reports = "tool_result_meta" in event or "tool_use_result" in event       # what only a result event carries
        if kind != "user":
            if results or reports:                       # a result in any other event is never one Jarvis can check
                self._trip("shape")
                return
            if kind == "assistant":
                for block in blocks:
                    if isinstance(block, Mapping) and block.get("type") == "tool_use":
                        if not self._ledger.used(str(block.get("id") or ""), str(block.get("name") or "")):
                            self._trip("announced")
                            return
            return
        if reports and not results:                      # a result that cannot be read is a result that cannot be checked
            self._trip("shape")
            return
        meta = event.get("tool_result_meta")
        for block in results:
            tool_id = str(block.get("tool_use_id") or "")
            reason = self._ledger.result(tool_id, meta, block.get("is_error"))
            if reason:
                self._trip(reason)
                return
            self._resulted(tool_id, block.get("is_error") is True)

    def _after_feed(self) -> None:
        """The result of an allowed command is in: the security is read first (no lock), then its journal line is closed (settle, then
        "done" or "failed") on a thread of its own - the job's watch never waits for a slow disk - and the next card may be shown
        only after both."""
        with self._lock:
            tool_id, self._settling = self._settling, ""
            errored, self._settling_error = self._settling_error, False
            entry = self._open.pop(tool_id, None) if tool_id else None
        if not tool_id:
            return
        words = self._look()
        if words:
            self._tripwire(words)                        # the slot stays taken, and the job is ending: no card is shown
        if entry is None:
            if not words:
                with self._lock:
                    self._release(tool_id)
            return
        self._close_later(tool_id, entry, not errored, release=not words)

    def _close_later(self, tool_id: str, entry: tuple[int, Any], ok: bool, *, release: bool) -> None:
        def close() -> None:
            try:
                self._journal_end(entry, ok, limit_s=pundo.SETTLE_S)
            finally:
                if release:
                    with self._lock:
                        self._release(tool_id)
                    self._notify()

        thread = threading.Thread(target=close, name="pc-close", daemon=True)
        with self._lock:
            self._closers = [each for each in self._closers if each.is_alive()]
            self._closers.append(thread)
        thread.start()

    def _closing(self) -> bool:
        with self._lock:
            return any(each.is_alive() for each in self._closers)

    def _wait_for_closers(self) -> None:
        """The end of the job waits (bounded) for the closing lines being written, so an Undo finds them."""
        end = time.monotonic() + CLOSE_WAIT_S
        with self._lock:
            threads = list(self._closers)
        for thread in threads:
            thread.join(max(0.0, end - time.monotonic()))

    def _carry_out(self, status: str, restore: str) -> None:
        """What was running died with the process: it stopped halfway. What was waiting never ran."""
        with self._lock:
            half = any(step.status == pstate.S_RUNNING and step.tool_id in self._open for step in self.state.steps)
            self.state.end_steps()
            if half:                                     # its "doing" line has no end: Undo offers it, asking the owner first
                self.state.add_note(HALF_DONE_TEXT, "bad")
            self._holding = ""
            self._settling = ""

    def _wrap_up(self) -> None:
        """The process tree is killed first; then one last look at the security however the job ended; if it is weaker (or the
        tripwire had gone off), the end is FAILED "tripwire" whatever it was. The look stands alone: whatever goes wrong in it, the
        clean-up that follows still runs."""
        process = self._process
        if process is not None:
            self._alone("kill", process.kill)
        self._alone("closers", self._wait_for_closers)
        try:
            self._last_look()
        except Exception as exc:  # noqa: BLE001 - the clean-up must run; a look that broke is a trip
            logger.warning("PC %s: the last security look failed (%s)", self.job_id, type(exc).__name__)
            self._broke()
        super()._wrap_up()

    def _last_look(self) -> None:
        if self._baseline is not None and not self.state.tripped:
            words = self._weaker(ending=True)
            if words:
                self._note_tripped(words)
        if self.state.tripped:
            self._end_as_tripwire()

    def _broke(self) -> None:
        """The check itself broke at the end: the end is FAILED "tripwire" all the same."""
        try:
            self._note_tripped((sec.CHECK_FAILED,))
        except Exception:  # noqa: BLE001
            pass
        self._end_as_tripwire()

    def _end_as_tripwire(self) -> None:
        with self._lock:
            if self._end is None or self._end[1] != "tripwire":
                self._end = (cstate.FAILED, "tripwire", "")

    def _tidy(self, restore: str) -> None:
        """The two folders go, only while empty (never a tree delete)."""
        for folder in (self._work, self._job_dir):
            try:
                folder.rmdir()
            except OSError:
                pass

    def _end_summary(self) -> str:
        """Steps, cards and turns."""
        return f", {len(self.state.steps)} step(s), {self.state.asks} card(s), {self.state.turns} turn(s)"

    # ---- the stream (the stream's thread; the lock is held) -------------------------------------------------------------

    def _trip(self, reason: str) -> None:
        """A tool call Jarvis did not allow: the job ends at once (the process tree is killed)."""
        logger.warning("PC %s: a step Jarvis did not allow (%s)", self.job_id, reason)
        self.state.add_note(UNASKED_TEXT, "bad")
        self._request_end(cstate.FAILED, "unasked")

    def _resulted(self, tool_id: str, errored: bool) -> None:
        """A result Jarvis let happen: its step is done (or failed). The slot of an allowed command stays taken until the
        security has been read (``_after_feed``, outside the lock); then the next card may be shown."""
        if self._ledger.name_of(tool_id) == POWERSHELL and self._ledger.answer_of(tool_id) == ALLOW:
            self.state.set_step(tool_id, pstate.S_FAILED if errored else pstate.S_DONE, (pstate.S_RUNNING,))
        if self._holding == tool_id:
            self._settling = tool_id
            self._settling_error = errored

    def _release(self, tool_id: str) -> None:
        """The command with this id no longer holds the slot: the next card in line is shown."""
        if self._holding == tool_id:
            self._holding = ""
            if self._queue and self.state.ask is None and self._end is None:
                self._show(self._queue[0])

    # ---- the tripwire -----------------------------------------------------------------------------------------------

    def _look(self) -> tuple[str, ...]:
        """_weaker, except that a check that breaks is a trip (the word CHECK_FAILED): nothing unchecked goes on."""
        try:
            return self._weaker()
        except Exception as exc:  # noqa: BLE001
            logger.warning("PC %s: the security check failed (%s)", self.job_id, type(exc).__name__)
            return (sec.CHECK_FAILED,)

    def _pause(self, seconds: float, ending: bool = False) -> bool:
        """Waits for the second look; False when the job was ended meanwhile (a stop ends it at once). While the job is ending
        there is nothing to wake up for. Never called with the lock held."""
        if ending:
            time.sleep(seconds)
            return True
        with self._cond:
            return not self._cond.wait_for(lambda: self._end is not None, seconds)

    def _weaker(self, ending: bool = False) -> tuple[str, ...]:
        """What got weaker since the job started, read now (never call this with the lock held). When all that got weaker is
        "unknown" the security is read once more a moment later and only that answer counts (a stop during the wait skips it).
        A look that finds nothing weaker lifts the baseline to the stronger of the two, part by part."""
        baseline = self._baseline
        if baseline is None:
            return ()
        now = self._check.read()
        self._last_read = self._clock()
        words = sec.weaker(baseline, now)
        if words and all(word.endswith("_unknown") for word in words):
            logger.info("PC %s: the security could not be read; looking again", self.job_id)
            if not self._pause(SECOND_LOOK_S, ending):
                return ()
            now = self._check.read()
            self._last_read = self._clock()
            words = sec.weaker(baseline, now)
        if not words:
            with self._lock:
                self._baseline = sec.stronger(self._baseline, now)
        return words

    def _watch(self) -> bool:
        """The check every WATCH_S. True when it ended the job."""
        if self._baseline is None or self._end is not None or self._clock() - self._last_read < WATCH_S:
            return False
        words = self._look()
        if words:
            self._tripwire(words)
            return True
        return False

    def _note_tripped(self, words: tuple[str, ...]) -> None:
        """The words and the one red line (once)."""
        with self._lock:
            if self.state.tripped:
                return
            self.state.tripped = words
            self.state.add_note(sec.line(words), "bad")
        logger.warning("PC %s: the security got weaker (%s)", self.job_id, " ".join(words))

    def _tripwire(self, words: tuple[str, ...]) -> None:
        """The job ends at once: the process tree is killed."""
        self._note_tripped(words)
        self._request_end(cstate.FAILED, "tripwire")

    def _expire_held(self) -> None:
        """A card that waited for a running command past its timeout plus a margin never shows: it is denied."""
        with self._lock:
            if not self._holding or self._clock() < self._hold_until:
                return
            for pending in list(self._queue):
                if pending.shown_at is None and not pending.outcome:
                    self._settle(pending, "busy")

    # ---- the approve tool (the endpoint's threads) -------------------------------------------------------------------

    def _decide(self, tool: str, given: Mapping[str, Any], tool_id: str, who: str, call: Call) -> ToolResult:
        """The answer to one approve call. Never raises: whatever goes wrong is a plain deny (an approve call that errors lets
        Claude Code's result through with no meta, which ends the job as "unasked")."""
        try:
            return self._judge(tool, given, tool_id, call)
        except Exception as exc:  # noqa: BLE001 - fail closed: nothing runs, whatever was waiting for this id ends
            logger.warning("PC %s: a step could not be judged (%s)", self.job_id, type(exc).__name__)
            return self._give_up(tool_id)

    def _give_up(self, tool_id: str) -> ToolResult:
        """The deny for an id whose call went wrong: it is recorded, its step ends denied, its card goes, the slot is freed."""
        with self._lock:
            self._ledger.asked(tool_id)                  # (a no-op when it was asked; the id must have an answer either way)
            self._ledger.answered(tool_id, DENY)
            self.state.set_step(tool_id, pstate.S_DENIED, (pstate.S_WAITING, pstate.S_RUNNING))
            for pending in list(self._queue):
                if isinstance(pending.decision, _Held) and pending.decision.tool_id == tool_id and not pending.outcome:
                    self._settle(pending, "denied")
            self._release(tool_id)
        self._close_unrun(tool_id)
        return _deny(DENIED_TEXT)

    def _judge(self, tool: str, given: Mapping[str, Any], tool_id: str, call: Call) -> ToolResult:
        """policy.decide on the call: a refusal, or a card whose click is the only way anything runs."""
        with self._lock:
            if not self._ledger.asked(tool_id):
                logger.info("PC %s: refused (repeated_id)", self.job_id)
                return _deny(REPEAT_TEXT)                # no card, and the first answer for the id stands
        decision = policy.decide(tool, given, self._policy_job)      # starts PowerShell's parser: never under the lock
        logger.info("PC %s: %s (%s)", self.job_id, decision.verdict, decision.kind)
        if not decision.is_card:
            with self._lock:
                self._ledger.answered(tool_id, DENY)
                self.state.add_step(decision.what, decision.detail, decision.risk, decision.undo_shape, pstate.S_REFUSED,
                                    tool_id)
            return _deny(decision.tell)
        description = given.get("description")
        timeout = given.get("timeout")
        before, line = self._read_before(decision)                  # reads the PC by Jarvis's own code: never under the lock
        reason = " ".join(str(description or "").split())[:SAID_CAP]
        with self._lock:
            if self._end is not None:
                self._ledger.answered(tool_id, DENY)
                return _deny(ENDED_TEXT)
            step = self.state.add_step(decision.what, decision.detail, decision.risk, decision.undo_shape, pstate.S_WAITING,
                                       tool_id, line)
            held = _Held(decision, tool_id, description if isinstance(description, str) else None,
                         max(1, int(min(float(timeout), TIMEOUT_CAP_MS))) if timeout is not None else None, before, step.n, line)
        outcome = self._ask(lambda ask_id: pstate.PcAskCard(ask_id=ask_id, what=decision.what, detail=decision.detail,
                                                            risk=decision.risk, undo_shape=decision.undo_shape,
                                                            reason=reason, undo_line=line), call, held)
        if outcome == "allowed":
            return self._go(tool, given, held, call)
        status, text = self._away(outcome)
        with self._lock:
            return self._turn_away(held, status, text)

    def _away(self, outcome: str) -> tuple[str, str]:
        """The step's end and what Claude is told for a card that was not allowed."""
        return {"timed_out": (pstate.S_TIMED_OUT, f"The owner didn't answer in {_minutes(self._card_wait_s)}; don't try that again."),
                "busy": (pstate.S_DENIED, BUSY_TEXT), "ended": (pstate.S_DENIED, ENDED_TEXT),
                "stopped": (pstate.S_DENIED, ENDED_TEXT)}.get(outcome, (pstate.S_DENIED, DENIED_TEXT))

    def _read_before(self, decision: dec.Decision) -> tuple[Any, str]:
        """What the command will change, read now (no lock), and the card's undo line: (the saved state or None, the words)."""
        undo = self._undo
        if undo is None or not decision.undo_shape or decision.undo_shape == dec.U_RECYCLE:
            return None, pundo.CANT
        before = undo.prepare(decision)
        if before is None:
            logger.info("PC %s: can't be undone (%s)", self.job_id, decision.undo_shape)
            return None, pundo.CANT
        return before, undo.line(before)

    def _go(self, tool: str, given: Mapping[str, Any], held: _Held, call: Call) -> ToolResult:
        """After the click, in this order: decide again on the same text; the security look; the before-state read again and compared
        with the card's; the journal's "doing" line; and only then, unless the job has ended or the call was given up on, record the
        approval and answer. Any of them failing: nothing runs. Nothing slow is done under the lock."""
        again = policy.decide(tool, given, self._policy_job)         # never under the lock
        words = self._look() if self._end is None else ()            # the last look before the allow goes out (no lock)
        with self._lock:
            if self._end is not None:
                return self._turn_away(held, pstate.S_DENIED, ENDED_TEXT)
            if words:                                                # nothing runs: the step ends denied, the slot stays taken
                self._ledger.answered(held.tool_id, DENY)            # (the job is ending: no other card is shown)
                self.state.set_step(held.tool_id, pstate.S_DENIED)
        if words:
            self._tripwire(words)                                    # the kill happens outside the lock
            return _deny(ENDED_TEXT)
        with self._lock:
            if self._end is not None:
                return self._turn_away(held, pstate.S_DENIED, ENDED_TEXT)
            if call.abandoned.is_set():
                return self._turn_away(held, pstate.S_DENIED, DENIED_TEXT)      # Claude Code gave up on it: nothing is approved
            if not _same_card(held.decision, again):
                logger.info("PC %s: changed while the card waited (%s)", self.job_id, again.kind)
                return self._turn_away(held, pstate.S_CHANGED, CHANGED_TEXT)
        why = self._journal_doing(held)                              # the before-state again, then "doing" on disk (no lock)
        if why == _CHANGED:
            logger.info("PC %s: changed while the card waited (%s)", self.job_id, held.decision.undo_shape or "state")
            with self._lock:
                return self._turn_away(held, pstate.S_CHANGED, CHANGED_TEXT)
        if why == _JOURNAL:
            with self._lock:
                return self._turn_away(held, pstate.S_DENIED, JOURNAL_TEXT)
        with self._lock:
            refusal = None
            if self._end is not None:
                refusal = (pstate.S_DENIED, ENDED_TEXT)
            elif call.abandoned.is_set():
                refusal = (pstate.S_DENIED, DENIED_TEXT)
            elif not self._ledger.answered(held.tool_id, ALLOW):
                refusal = (pstate.S_DENIED, REPEAT_TEXT)
            if refusal is not None:
                result = self._turn_away(held, *refusal)
            else:
                self._holding = held.tool_id                          # (already so from the click)
                self._hold_until = self._clock() + held.timeout_s + BUSY_MARGIN_S
                self.state.set_step(held.tool_id, pstate.S_RUNNING)
                updated = held.updated_input()
        if refusal is not None:
            self._close_unrun(held.tool_id)                           # its "doing" line is on disk: the command never ran
            return result
        logger.info("PC %s: allowed by the owner", self.job_id)
        return _allow(updated)

    def _turn_away(self, held: _Held, status: str, text: str) -> ToolResult:
        """Nothing runs for this call (the lock is held): the deny is recorded, the step ends, the slot is free."""
        self._drop(held, status)
        return _deny(text)

    def _drop(self, held: _Held, status: str) -> None:
        """The step ends ``status`` and its slot is free (the lock is held)."""
        self._ledger.answered(held.tool_id, DENY)
        self.state.set_step(held.tool_id, status)
        self._release(held.tool_id)

    # ---- undo: the journal (no lock held in any of these) -----------------------------------------------------------------

    def _journal_doing(self, held: _Held) -> str:
        """The before-state read again and compared with the card's, then the step's "doing" line on disk (kept bytes first). ""
        when the command may go on (also when the card said "Can't be undone."), else "changed" or "journal": nothing runs."""
        undo = self._undo
        if undo is None or held.before is None:
            return ""
        if undo.prepare(held.decision) != held.before:
            return _CHANGED
        try:
            undo.begin(held.seq, held.before)
        except Exception as exc:  # noqa: BLE001 - whatever stops it from being saved, the command does not run
            logger.info("PC %s: the journal could not be written (%s); nothing runs", self.job_id, type(exc).__name__)
            return _JOURNAL
        with self._lock:
            self._open[held.tool_id] = (held.seq, held.before)
        logger.info("PC %s: step journaled before it runs (%s)", self.job_id, held.before.shape)
        return ""

    def _journal_end(self, entry: tuple[int, Any], ok: bool, reason: str = "", limit_s: float | None = None) -> None:
        """The step's closing line: what the command left (settle, bounded), "done" or "failed". Never raises."""
        undo = self._undo
        if undo is None:
            return
        seq, before = entry
        try:
            undo.end(seq, before, ok, undo.settle(before, limit_s), reason)
        except Exception as exc:  # noqa: BLE001 - the step stays "doing": Undo offers it, asking the owner first
            logger.warning("PC %s: the end of a step was not saved (%s)", self.job_id, type(exc).__name__)
            return
        logger.info("PC %s: step closed (%s, %s)", self.job_id, before.shape, "done" if ok else "failed")

    def _close_unrun(self, tool_id: str) -> None:
        """A step whose "doing" line is on disk but whose command was then not allowed: it never ran, so it is closed as failed."""
        with self._lock:
            entry = self._open.pop(tool_id, None)
        if entry is not None:
            self._journal_end(entry, False, "not_run")

    # ---- the recycle tool (the endpoint's threads; never raises) -----------------------------------------------------------

    def _recycle(self, args: Any, call: Call) -> ToolResult:
        """``mcp__jarvis__recycle``: whatever goes wrong is a refusal and nothing more is moved."""
        run = _RecycleRun()
        try:
            return self._recycle_call(args, call, run)
        except Exception as exc:  # noqa: BLE001 - fail closed
            logger.warning("PC %s: a recycle could not be made (%s)", self.job_id, type(exc).__name__)
            token = run.token
            if token:
                try:
                    if run.move is not None:
                        run.move.finish()                              # nothing more is waited for
                    with self._lock:
                        self._moving = None if self._moving is run.move else self._moving
                        self.state.set_step(token, pstate.S_FAILED if run.started else pstate.S_DENIED,
                                            (pstate.S_WAITING, pstate.S_RUNNING))
                        for pending in list(self._queue):
                            if isinstance(pending.decision, _Held) and pending.decision.tool_id == token and not pending.outcome:
                                self._settle(pending, "denied")
                        self._release(token)
                    if run.started:                                    # the move began: its line closes as failed, not as "not run"
                        with self._lock:
                            entry = self._open.pop(token, None)
                        if entry is not None:
                            self._journal_end(entry, False, pundo.R_FAILED, limit_s=pundo.SETTLE_S)
                    else:
                        self._close_unrun(token)
                except Exception:  # noqa: BLE001
                    pass
            return ToolResult(FAILED_TEXT)

    def _recycle_call(self, args: Any, call: Call, run: _RecycleRun) -> ToolResult:
        undo = self._undo
        paths = rtool.parse(args)
        if paths is None or undo is None:
            logger.info("PC %s: recycle refused (input)", self.job_id)
            return ToolResult(rtool.BAD_INPUT_TEXT)
        if self._end is not None:
            return ToolResult(rtool.ENDED_TEXT)
        before = undo.prepare(rtool.draft(paths))                    # every path judged and read: no lock
        shown = pundo.recycle_paths(before) if before is not None else ()
        if before is None or not shown:
            logger.info("PC %s: recycle refused (%d path(s))", self.job_id, len(paths))
            return ToolResult(rtool.REFUSED_TEXT)
        decision = rtool.decision(paths, shown)
        line = undo.line(before)
        token = f"recycle-{next(self._recycles)}"
        run.token = token
        with self._lock:
            if self._end is not None:
                return ToolResult(rtool.ENDED_TEXT)
            step = self.state.add_step(decision.what, decision.detail, decision.risk, decision.undo_shape, pstate.S_WAITING, token,
                                       line)
            held = _Held(decision, token, None, None, before, step.n, line)
        logger.info("PC %s: recycle card (%d path(s))", self.job_id, len(shown))
        outcome = self._ask(lambda ask_id: pstate.PcAskCard(ask_id=ask_id, what=decision.what, detail=decision.detail,
                                                            risk=decision.risk, undo_shape=decision.undo_shape, undo_line=line),
                            call, held)
        if outcome != "allowed":
            status, text = self._away(outcome)
            with self._lock:
                self._drop(held, status)
            return ToolResult(text)
        return self._go_recycle(held, call, run)

    def _go_recycle(self, held: _Held, call: Call, run: _RecycleRun | None = None) -> ToolResult:
        """After the click, in this order: the security look; ``prepare`` again - the policy's rules (every path judged by the write
        rules, the bin's own checks and walk, the room for the whole batch) and the before-state (each one's identity, a folder's
        contents) read again in one go - compared with the card's; the journal's "doing" line; and only then the move itself, one call
        to the bin for each path, each looking first at whether the job has ended. Any step failing: nothing is moved. The worker is
        tracked until it really ends: its closing line is written then, and until then the slot stays taken and no Undo is allowed."""
        run = run if run is not None else _RecycleRun()
        undo = self._undo
        assert undo is not None
        words = self._look() if self._end is None else ()
        with self._lock:
            if self._end is not None:
                self._drop(held, pstate.S_DENIED)
                return ToolResult(rtool.ENDED_TEXT)
            if call.abandoned.is_set() and not words:
                self._drop(held, pstate.S_DENIED)
                return ToolResult(DENIED_TEXT)
            if words:                                                # nothing is moved; the job is ending, the slot stays taken
                self.state.set_step(held.tool_id, pstate.S_DENIED)
        if words:
            self._tripwire(words)
            return ToolResult(rtool.ENDED_TEXT)
        if undo.prepare(held.decision) != held.before:               # (the policy's rules and the identities, read again: no lock)
            logger.info("PC %s: changed while the card waited (recycle)", self.job_id)
            with self._lock:
                self._drop(held, pstate.S_CHANGED)
            return ToolResult(CHANGED_TEXT)
        try:
            undo.begin(held.seq, held.before)
        except Exception as exc:  # noqa: BLE001
            logger.info("PC %s: the journal could not be written (%s); nothing is moved", self.job_id, type(exc).__name__)
            with self._lock:
                self._drop(held, pstate.S_DENIED)
            return ToolResult(rtool.JOURNAL_TEXT)
        move = pundo.Move()
        total = int(held.before.data.get("n") or 0)
        with self._lock:
            self._open[held.tool_id] = (held.seq, held.before)
            gone = self._end is not None or call.abandoned.is_set()
            text = rtool.ENDED_TEXT if self._end is not None else DENIED_TEXT
            if gone:
                self._drop(held, pstate.S_DENIED)
            else:
                self.state.set_step(held.tool_id, pstate.S_RUNNING)
                self._hold_until = self._clock() + undo.ctx.limit_s + BUSY_MARGIN_S
                self._moving = run.move = move
        if gone:
            self._close_unrun(held.tool_id)
            return ToolResult(text)
        run.started = True                                           # from here on the step is "failed", never "not run"
        moved, why = undo.recycle(held.before, lambda: self._end is not None or call.abandoned.is_set(), move)
        if why == pundo.R_TOO_LONG and not move.over.is_set():       # the time ran out with the bin's call still going
            with self._lock:
                self.state.set_step(held.tool_id, pstate.S_FAILED, (pstate.S_RUNNING,))
            logger.info("PC %s: recycle %d of %d moved (time ran out, one call still going)", self.job_id, moved, total)
            move.when_over(lambda: self._recycle_over(held, move, pundo.R_TOO_LONG))
            return ToolResult(rtool.still_moving_text(moved, total))
        with self._lock:
            self.state.set_step(held.tool_id, pstate.S_FAILED if why else pstate.S_DONE, (pstate.S_RUNNING,))
        logger.info("PC %s: recycle %d of %d moved (%s)", self.job_id, moved, total, why or "ok")
        self._recycle_over(held, move, why)
        return ToolResult(rtool.stopped_text(moved, total, why) if why else rtool.moved_text(moved))

    def _recycle_over(self, held: _Held, move: pundo.Move, why: str) -> None:
        """The move's worker is over (really): the step's closing line with what really moved, the security look, the slot."""
        with self._lock:
            entry = self._open.pop(held.tool_id, None)
        if entry is not None:
            self._journal_end(entry, not why, why, limit_s=pundo.SETTLE_S)
        with self._lock:
            if self._moving is move:
                self._moving = None
        words = self._look() if self._end is None else ()
        if words:
            self._tripwire(words)                                    # the slot stays taken: the job is ending
        else:
            with self._lock:
                self._release(held.tool_id)
            self._notify()

    # ---- undo (the owner's click, after the job has ended) ---------------------------------------------------------------

    def _undo_closed(self) -> pundo.Outcome | None:
        """Why no Undo can be asked for now: this job has no journal, or it is still running, or one of its recycle moves is still
        in the bin's hands or a closing line is still being written; else None."""
        if self._undo is None:
            return pundo.Outcome(pundo.REFUSED, UNDO_OFF)
        if self._thread is not None and not self.finished:
            return pundo.Outcome(pundo.REFUSED, UNDO_WAIT)
        with self._lock:
            moving = self._moving is not None
        if moving or self._closing():
            return pundo.Outcome(pundo.REFUSED, UNDO_WAIT)
        self._undo_asked = True                                      # (no job is started here after this)
        return None

    def _undo_noted(self, step: int, outcome: pundo.Outcome) -> None:
        """The step's undo state follows the outcome - but an "undone" is never turned into a refusal, and a "busy" (another Undo is
        running) says nothing about this step."""
        with self._lock:
            was = next((each.undo_state for each in self.state.steps if each.n == step), "")
            if outcome.kind == pundo.UNDONE:
                self.state.set_undo(step, pstate.U_UNDONE, outcome.reason)
            elif was != pstate.U_UNDONE and outcome.reason != pundo.R_BUSY:
                self.state.set_undo(step, pstate.U_ASKS if outcome.kind == pundo.ASK else pstate.U_REFUSED,
                                    outcome.reason if outcome.kind != pundo.ASK else "")
        self._notify()

    def undo(self, step: int, confirm: str | None = None) -> pundo.Outcome:
        """Put step number ``step`` back, from the journal alone, once the job is not running. ``confirm``: the token of the ASK the
        owner said yes to (None: no yes yet). UNDONE, ASK(now, back, token) or REFUSED(a fixed word); never raises. A slow call:
        not for a UI thread."""
        closed = self._undo_closed()
        if closed is not None or self._undo is None:
            return closed or pundo.Outcome(pundo.REFUSED, UNDO_OFF)
        if isinstance(step, bool) or not isinstance(step, int):
            return pundo.Outcome(pundo.REFUSED, pundo.R_NO_STEP)
        try:
            outcome = self._undo.undo(step, confirm if isinstance(confirm, str) else "")
        except Exception as exc:  # noqa: BLE001
            logger.warning("PC %s: an Undo broke (%s)", self.job_id, type(exc).__name__)
            outcome = pundo.Outcome(pundo.REFUSED, pundo.R_FAILED)
        self._undo_noted(step, outcome)
        return outcome

    def undo_job(self, confirmed: Mapping[int, str] | None = None) -> pundo.JobUndo:
        """Every step that can be put back, newest first, stopping at the first one that is refused or needs the owner's word
        (``confirmed``: step -> the token of the ASK he said yes to), once the job is not running. Never raises."""
        closed = self._undo_closed()
        if closed is not None or self._undo is None:
            return pundo.JobUndo(((0, closed or pundo.Outcome(pundo.REFUSED, UNDO_OFF)),), -1)
        try:
            result = self._undo.undo_job(confirmed if isinstance(confirmed, Mapping) else None)
        except Exception as exc:  # noqa: BLE001
            logger.warning("PC %s: an Undo of the job broke (%s)", self.job_id, type(exc).__name__)
            return pundo.JobUndo(((0, pundo.Outcome(pundo.REFUSED, pundo.R_FAILED)),), -1)
        for step, outcome in result.results:
            if step > 0:
                self._undo_noted(step, outcome)
        return result


def _minutes(seconds: float) -> str:
    return f"{max(1, round(seconds / 60))} minutes" if seconds >= 60 else "time"
