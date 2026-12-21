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
Logs: the job's id, decision kinds, counts, durations and fixed reason words only (a look: its kind, how many entries, a fixed
outcome word); never a command, a path, a key, a name, a text or any words.
"""

from __future__ import annotations

import ctypes
import logging
import secrets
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
from . import security as sec
from . import state as pstate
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


def _same_card(shown: dec.Decision, now: dec.Decision) -> bool:
    keys = ("verdict", "kind", "risk", "what", "detail", "undo_shape", "targets")
    return all(getattr(shown, key) == getattr(now, key) for key in keys)


class PcJob(ClaudeJob):
    NAME = "PC"

    def __init__(self, words: str, runner: Any, exe: Path | str, parser: Any, *, job_dir: Path | str,
                 jarvis_dirs: tuple[str, ...], disk: Disk, security: Any, look_reader: Any = None, job_id: str = "",
                 model: str = pc_argv.DEFAULT_MODEL,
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
        self._own = pc_argv.own_tool_names((*own_tools, *((plook.TOOL,) if look_reader is not None and plook.TOOL not in own_tools
                                                          else ())))
        self._max_turns = int(max_turns)
        self._work = self._job_dir / WORK_DIR
        self._environ = pc_argv.pc_env(environ)
        self._policy_job = policy.PolicyJob(parser=parser, environ=self._environ, jarvis_dirs=tuple(jarvis_dirs),
                                            folder=str(self._work), disk=disk)
        self._elevated = elevated if elevated is not None else _is_elevated
        self._ledger = Ledger(self._own)
        self._check = sec.BoundedReader(security)         # the reader, bounded: it never raises and never takes long
        self._looker = (plook.Look(look_reader, environ=self._environ, jarvis_dirs=tuple(jarvis_dirs), folder=str(self._work),
                                 disk=disk, security=sec.BoundedReader(security)) if look_reader is not None else None)
        self._baseline: sec.SecurityState | None = None   # the state when the job started
        self._last_read = 0.0
        self._settling = ""                               # the allowed command whose result came and is being checked
        self._holding = ""                               # the tool_use id of an allowed command with no result yet
        self._hold_until = 0.0
        self.state = pstate.PcJobState(job_id=self.job_id, title="PC job", model=model, max_turns=self._max_turns)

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
        """The approve tool, and the look tool when the job has one."""
        return [*super()._listing(), *([self._looker.listing()] if self._looker is not None else [])]

    def _known(self, name: Any) -> bool:
        return name == APPROVE or (self._looker is not None and name == plook.TOOL_NAME)

    def _tool(self, name: str, args: Any, call: Call) -> ToolResult:
        """A look: answered here, on the endpoint's thread, never under the job's lock and with no card. A stop (or a call Claude Code
        gave up on) ends the wait at once. The state keeps the count and the kind; the log the kind, the number of entries and a
        fixed outcome word."""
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
        """The result of an allowed command is in: the security is read (no lock) before the next card may be shown."""
        with self._lock:
            tool_id, self._settling = self._settling, ""
        if not tool_id:
            return
        words = self._look()
        if words:
            self._tripwire(words)                        # the slot stays taken, and the job is ending: no card is shown
            return
        with self._lock:
            self._release(tool_id)

    def _carry_out(self, status: str, restore: str) -> None:
        """What was running died with the process: it stopped halfway. What was waiting never ran."""
        with self._lock:
            self.state.end_steps()
            self._holding = ""
            self._settling = ""

    def _wrap_up(self) -> None:
        """The process tree is killed first; then one last look at the security however the job ended; if it is weaker (or the
        tripwire had gone off), the end is FAILED "tripwire" whatever it was. The look stands alone: whatever goes wrong in it, the
        clean-up that follows still runs."""
        process = self._process
        if process is not None:
            self._alone("kill", process.kill)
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
        held = _Held(decision, tool_id, description if isinstance(description, str) else None,
                     max(1, int(min(float(timeout), TIMEOUT_CAP_MS))) if timeout is not None else None)
        reason = " ".join(str(description or "").split())[:SAID_CAP]
        with self._lock:
            if self._end is not None:
                self._ledger.answered(tool_id, DENY)
                return _deny(ENDED_TEXT)
            self.state.add_step(decision.what, decision.detail, decision.risk, decision.undo_shape, pstate.S_WAITING, tool_id)
        outcome = self._ask(lambda ask_id: pstate.PcAskCard(ask_id=ask_id, what=decision.what, detail=decision.detail,
                                                            risk=decision.risk, undo_shape=decision.undo_shape,
                                                            reason=reason), call, held)
        if outcome == "allowed":
            return self._go(tool, given, held, call)
        status, text = {"timed_out": (pstate.S_TIMED_OUT, f"The owner didn't answer in {_minutes(self._card_wait_s)}; "
                                                          "don't try that again."),
                        "busy": (pstate.S_DENIED, BUSY_TEXT), "ended": (pstate.S_DENIED, ENDED_TEXT),
                        "stopped": (pstate.S_DENIED, ENDED_TEXT)}.get(outcome, (pstate.S_DENIED, DENIED_TEXT))
        with self._lock:
            return self._turn_away(held, status, text)

    def _go(self, tool: str, given: Mapping[str, Any], held: _Held, call: Call) -> ToolResult:
        """After the click: decide again on the same text; then, unless the job has ended or the call was given up on, record the
        approval, and only then answer."""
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
            if not self._ledger.answered(held.tool_id, ALLOW):
                return self._turn_away(held, pstate.S_DENIED, REPEAT_TEXT)
            self._holding = held.tool_id                              # (already so from the click)
            self._hold_until = self._clock() + held.timeout_s + BUSY_MARGIN_S
            self.state.set_step(held.tool_id, pstate.S_RUNNING)
            updated = held.updated_input()
        logger.info("PC %s: allowed by the owner", self.job_id)
        return _allow(updated)

    def _turn_away(self, held: _Held, status: str, text: str) -> ToolResult:
        """Nothing runs for this call (the lock is held): the deny is recorded, the step ends, the slot is free."""
        self._ledger.answered(held.tool_id, DENY)
        self.state.set_step(held.tool_id, status)
        self._release(held.tool_id)
        return _deny(text)


def _minutes(seconds: float) -> str:
    return f"{max(1, round(seconds / 60))} minutes" if seconds >= 60 else "time"
