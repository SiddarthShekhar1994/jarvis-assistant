"""One coding job (PLAN-coder sections 2, 3, 4, 6): the owner's Claude Code working in a project folder, with Jarvis answering
every permission prompt through its own ``approve`` tool. It is a ClaudeJob (briefing_reader/claude_job.py): the one-job slot,
the process, the endpoint, the clocks and the card queue are the base's; the git, the counts, the copies, scrap, backtrack,
the rules, "Allow for this job", the helpers and the texts are this file's.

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

import itertools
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

from .. import claude_job
from ..agent.endpoint import Call
from ..agent.tools import ToolResult
from ..claude_job import APPROVE, MCP_FILE, PRE_INIT_EVENTS, ClaudeJob, JobBusy, _allow, _deny, _Pending  # noqa: F401
from ..claude_job import ENDED_TEXT, UNREADABLE_TEXT  # noqa: F401 - names the tests and the screen reach through here
from . import argv as coder_argv
from . import policy
from . import state as cstate
from .git import GitError, GitJob

logger = logging.getLogger(__name__)

SNAPSHOT_DIR = "snapshots"
ANSWERS = {"allow": "allowed", "allow_job": "allowed_job", "allow_installs": "allowed_job", "deny": "denied",
           "stop": "stopped"}
OFFERS = {"allow_job": policy.OFFER_JOB, "allow_installs": policy.OFFER_INSTALLS}   # the button -> the card's offer
SNAPSHOT_CAP = 20 * 1024 * 1024        # a file bigger than this is never changed without a card (no copy to undo with)
SAID_CAP = 300                         # Claude's words on a card
FIRST_MESSAGE_CAP = 4000
PARENT_WAIT_S = 0.5                    # an approve call can come before the stream line that names its step

NO_TEST_LINE = "This project has no test command Jarvis could find."
TEST_LINE = "The project's test command: `{command}` (run it exactly like this)."
DENIED_TEXT = "The owner said no. Don't try that again another way."
NO_COPY_TEXT = ("Jarvis couldn't keep a copy of that file to undo with, so it wasn't changed. Don't try it again another "
                "way.")


def active_job() -> "CoderJob | None":
    """The running coding job; None when the slot is free or another kind of job holds it."""
    job = claude_job.active_job()
    return job if isinstance(job, CoderJob) else None


def job_dir_for(data_dir: Path | str, job_id: str) -> Path:
    return Path(data_dir) / "coder-jobs" / job_id


@dataclass(frozen=True)
class _Snap:
    n: int
    path: str = field(repr=False)      # never shown in a repr
    existed: bool


def _wait_words(seconds: float) -> str:
    return f"{max(1, round(seconds / 60))} minutes" if seconds >= 60 else "time"


class CoderJob(ClaudeJob):
    NAME = "Coder"
    ANSWERS = ANSWERS

    def __init__(self, task: str, title: str, folder: Path | str, rules: policy.JobRules, runner: Any, exe: Path | str,
                 *, job_dir: Path | str, git: GitJob | None = None, job_id: str = "", model: str = "opus",
                 sub_model: str = "sonnet", max_turns: int = coder_argv.DEFAULT_MAX_TURNS, wall_s: float = 45 * 60.0,
                 card_wait_s: float = float(coder_argv.CARD_WAIT_S), connect_s: float = 8.0, init_s: float = 60.0,
                 poll_s: float = 0.5, exit_grace_s: float = 5.0, settle_s: float = 1.0,
                 on_change: Callable[[], None] | None = None, clock: Callable[[], float] = time.monotonic,
                 first_note: str = "") -> None:
        super().__init__(job_id or (git.job_id if git is not None else secrets.token_hex(3)), runner, exe, job_dir=job_dir,
                         wall_s=wall_s, card_wait_s=card_wait_s, connect_s=connect_s, init_s=init_s, poll_s=poll_s,
                         exit_grace_s=exit_grace_s, settle_s=settle_s, on_change=on_change, clock=clock)
        self._first_note = " ".join(str(first_note or "").split())[:160]   # the job's first line ("Picked planner-app.")
        self.title = " ".join(str(title or "").split())[:80] or "Coding job"
        self.task = task
        self._folder = Path(folder)
        self._rules = rules
        self._git = git
        self._model, self._sub_model, self._max_turns = model, sub_model, int(max_turns)
        self.state = cstate.JobState(job_id=self.job_id, title=self.title, project=self._folder.name, task=task,
                                     model=model, sub_model=sub_model, max_turns=self._max_turns,
                                     folder=str(self._folder))
        self._parents: dict[str, str] = {}               # tool_use id -> the Agent tool_use id it ran under
        self._said: dict[str, str] = {}                  # agent -> its latest words
        self._snaps: list[_Snap] = []
        self._snap_numbers = itertools.count(1)
        self._edit_paths: dict[str, str] = {}            # tool_use id of an allowed edit -> its relative path
        self._counts: queue.Queue[str | None] = queue.Queue()
        self._counts_thread: threading.Thread | None = None

    # ---- the base's hooks -------------------------------------------------------------------------------------------

    def _cwd(self) -> Path:
        """The project folder."""
        return self._folder

    def _argv(self, mcp_file: Path) -> list[str]:
        """The coder's own command line."""
        return coder_argv.build_coder_argv(
            self._exe, model=self._model, mcp_config_file=mcp_file, agents=coder_argv.agents_json(self._sub_model),
            max_turns=self._max_turns)

    def _env(self) -> dict[str, str]:
        """The coder's own environment."""
        return coder_argv.coder_env()

    def _first_message(self) -> str:
        """The task, then the project's test command (or that there is none)."""
        test = self._rules.test
        line = TEST_LINE.format(command=test.command) if test is not None else NO_TEST_LINE
        return f"{' '.join(str(self.task).split())[:FIRST_MESSAGE_CAP]}\n\n{line}"

    def _check_init(self, event: Mapping[str, Any]) -> None:
        """The init event must pass check_coder_init for the project folder."""
        coder_argv.check_coder_init(event, self._folder)

    def _setup(self) -> bool:
        """The first line, then the checkpoint and branch (git) and the thread that counts changed lines."""
        if self._first_note:
            with self._lock:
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
        return True

    def _make_folders(self) -> None:
        """The job's folder and the one the copies of changed files go in."""
        super()._make_folders()
        (self._job_dir / SNAPSHOT_DIR).mkdir(exist_ok=True)

    def _start_detail(self) -> str:
        """The two models."""
        return f" (model {self._model}, helper {self._sub_model})"

    def _who(self, tool_id: str) -> str:
        """The agent an approve call came from: waits a moment for the stream line that names its step."""
        if tool_id:
            self._cond.wait_for(lambda: tool_id in self._parents or self._end is not None, timeout=PARENT_WAIT_S)
        return self.state.agent_for(self._parents.get(tool_id))

    def _accept(self, head: _Pending, choice: str, outcome: str) -> bool:
        """A button the card does not offer is refused; "Allow for this job" is remembered."""
        if choice in OFFERS and head.card.offer != OFFERS[choice]:
            return False
        if outcome == "allowed_job":
            self._grant(head.decision)
        return True

    def _take(self, event: Mapping[str, Any]) -> None:
        """The event goes to the helper tracking, the state, and (a finished edit) the line counts."""
        kind = event.get("type")
        if kind == "assistant":
            self._track(event)
        self.state.apply(event)
        if kind == "user":
            self._edits_done(event)

    def _open_tasks(self) -> int:
        """The helpers' tasks still open."""
        return self.state.open_tasks

    def _sealing(self) -> None:
        """What the owner allowed for this job ends with it."""
        self._rules.shapes.clear()
        self._rules.installs_ok = False

    def _carry_out(self, status: str, restore: str) -> None:
        """The counts thread ends; then the commit (done), the scrap or the backtrack; then the owner's branch."""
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

    def _tidy(self, restore: str) -> None:
        """The copies of changed files are no longer needed."""
        if restore or self._git is not None:
            shutil.rmtree(self._job_dir / SNAPSHOT_DIR, ignore_errors=True)

    def _end_summary(self) -> str:
        """Files, cards and turns."""
        return f", {len(self.state.files)} file(s), {self.state.asks} card(s), {self.state.turns} turn(s)"

    # ---- allow for this job, scrap, backtrack -----------------------------------------------------------------------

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

    def _decide(self, tool: str, given: Mapping[str, Any], tool_id: str, agent: str, call: Call) -> ToolResult:
        """policy.decide: allow (after a copy of the file), a plain refusal, or a card."""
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
        outcome = self._ask(
            lambda ask_id: cstate.AskCard(ask_id=ask_id, what=decision.what, detail=decision.detail,
                                          changes=decision.changes, kind=decision.kind, reason=said[:SAID_CAP],
                                          agent=agent, offer=decision.offer), call, decision)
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
