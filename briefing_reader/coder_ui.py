"""Jarvis codes for you: the app's side of the CODE screen (PLAN-coder sections 2, 3, 5, 6 and 8 part 5). Qt, GUI thread; the work
(the project search, the checkpoint, Undo, the PR's plan and push) goes to worker threads, the job itself runs on its own.

``CoderUi(host, ...)`` is made by ui.AppController (``host.coder_ui``). It holds the ONE thing the CODE screen shows - the project
picker, the job (running or ended), or the confirm card of a pull request - and sends it to the board as the "code" frame
(coder.frames) whenever it changes. What it is given:

* a typed or said request ("code: add dark mode to my planner app", "fix the login bug in my planner project"; ask.routes
  ROUTE_CODE) reaches ``on_route``: the folders under [coder] roots that match the name are found (coder.finder; a folder Jarvis
  never works in is never offered) and the picker shows them. With several folders, or one that only half matches, NOTHING
  starts until the owner CLICKS "Use this one" on a project: that click is the OK to spend a job. Exactly ONE folder that
  clearly is the project said (the finder's "best match") starts at once, with no click: the job's first line says "Picked
  <project>." and Stop is on the screen as ever (``auto_start``; less friction B2). "Never mind" drops the picker. No match,
  no Claude Code on this PC, or a job still running: one plain line, nothing started.
* the page's presses (board "code" request, desk_ui then ``on_code``): the pick, Allow once / Deny / Stop the job on an ask card
  (``answer`` of the runner: the card's id must be the one shown, a stale press does nothing; a card that offers it also has
  "Allow for this job" or "Allow installs for this job", see coder.policy), Open the project, See what changed,
  Undo the changes (git: back to the checkpoint on a worker thread), Open a PR... (the confirm card), Close. Every one is a click: voice
  and typed words never answer a card, an Undo or a push.
* the "Open a PR..." confirm card (coder.pr's plan: the remote, branch, commits, files, title, the secret scan) is the amber ask
  card with a kind of its own; a hit or a refusal switches its button off and says where (a file, a line, a kind - never the
  text). Only "Allow" on it runs the push (``pr.open_pr`` on a worker thread); the result is the done card again: the pull
  request's address (its "Open a PR..." button opens it) or the reason.
* spoken words (``take_spoken``, ask_ui's coder gate, SPOKEN words only, only while a job runs): "stop the job", "stop coding",
  "kill the project", "scrap it", "cancel the job" scrap it (the process tree ends and every change is put back, Undo, the work
  first kept on its branch); "backtrack", "go back a step", "undo the last change" put back only the last change. Words that
  only say yes or no ("allow", "yes", "approve", "go ahead", "deny", "no") while a card waits get "Click Allow or Deny on the
  card." and nothing else happens. Typed words never come here (they go to Ask as usual).
* Jarvis's own sentences while it works (coder.speech: fixed lines with counts, at most one every 20 s; a card's line and the
  end line always go). Claude's own words are shown, never spoken but the first sentence of its summary at the end.
* the canvas orb is amber ("needs") while an ask card or the PR card is open, and as it was after.

Logs: job ids, kinds, counts, states and exception types only - never a path, a command, the task or Claude's words.
"""

from __future__ import annotations

import concurrent.futures
import copy
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices

from . import hud
from . import orb as orb_mod
from .ask import cli
from .board import protocol
from .coder import finder
from .coder import frames as cframes
from .coder import git as cgit
from .coder import policy
from .coder import pr as cpr
from .coder import runner as crunner
from .coder import speech as cspeech
from .coder import state as cstate
from .config import CoderConfig
from .persona import with_address
from .speech import KIND_RESULT

logger = logging.getLogger(__name__)

FRAME_ID = cframes.FRAME_ID
TICK_MS = 1000                        # the clock on the screen while a job runs
TITLE_WORDS = 7
TITLE_CAP = 48
CREATE_NO_WINDOW = 0x08000000

PICK_QUESTION = "Which project?"
NO_JOB = "No coding job, {sir}. Say: code: <task> in my <project>."
BUSY_LINE = "I'm still on {title}, {sir}. Stop it first?"
NO_CLAUDE = "I can't find Claude Code on this PC, {sir}."
NO_BOARD = "I can't show the code screen here, {sir}. The board isn't available."
NOT_FOUND = "I can't find a project called {name} in {roots}, {sir}."
NO_NAME = "I can't find any project in {roots}, {sir}."
PICK_LINE = "Which project, {sir}? Pick one on the screen."
NOT_THERE = "That folder isn't one I can work in, {sir}."
START_LINE = "On it, {sir}."
PICKED_NOTE = "Picked {project}."
PICKED_LINE = "On it, {sir}. I picked {project}."
AUTO_START = True                     # exactly one clear project match starts the job with no "which project?" click
NO_GIT_LINE = "This folder has no git, so I can't undo this job, {sir}."
START_FAILED = "I couldn't start that job, {sir}."
SCRAP_LINE = "Stopping, {sir}, and putting everything back."
BACKTRACK_LINE = "Going back one change, {sir}."
CLICK_LINE = cspeech.CLICK_LINE
PR_CLICK_LINE = "Click Allow on the card to push, {sir}. I never push on a spoken yes."
PR_READY = "The pull request is ready to check, {sir}. It's on the card."
PR_BLOCKED = "{Sir}, I can't push this one. The card says why."
PR_OPENED = "The pull request is open, {sir}."
PR_PUSHED = "Pushed, {sir}. GitHub's compare page is ready on the card."
PR_FAILED = "That didn't go through, {sir}. The card says why."
UNDO_LINE = "Undone, {sir}."
UNDO_FAILED = "I couldn't undo that, {sir}."
PR_TITLE = "Push the branch and open a pull request"
SECRETS_NOTE = "Blocked: {first}{more}"
SIGNED = "Made by Jarvis with Claude Code."

# What spoken words mean while a job runs (the whole sentence, any case; "Jarvis," and "please" may come first).
_LEAD = r"(?:jarvis[,:]?\s+)?(?:please\s+)?"
_TAIL = r"(?:\s*,?\s+please)?[.!]?"
_SCRAP = re.compile(_LEAD + r"(?:stop\s+the\s+job|stop\s+coding|kill\s+the\s+project|scrap\s+(?:it|the\s+job)|"
                    r"cancel\s+the\s+job)" + _TAIL, re.IGNORECASE)
_BACKTRACK = re.compile(_LEAD + r"(?:backtrack|go\s+back\s+a\s+step|undo\s+(?:the|that)\s+last\s+(?:step|change))" + _TAIL,
                        re.IGNORECASE)
_YES_NO = re.compile(_LEAD + r"(?:allow(?:\s+(?:it|once))?|yes|yeah|yep|yup|sure|ok|okay|approve(?:d)?(?:\s+it)?|go\s+ahead|"
                     r"do\s+it|push\s+it|deny(?:\s+it)?|no|nope|nah)" + _TAIL, re.IGNORECASE)


def title_of(task: str) -> str:
    """A short title for the job from the owner's own words (the branch and the commit are named from it)."""
    words = " ".join(str(task or "").replace("code:", " ", 1).split()).split(" ")[:TITLE_WORDS]
    text = " ".join(word for word in words if word)
    text = (text[:1].upper() + text[1:]).rstrip(".,;:!?")
    return text[:TITLE_CAP].rstrip() or "Coding job"


def is_scrap(text: str) -> bool:
    return bool(_SCRAP.fullmatch(" ".join(str(text or "").split())))


def is_backtrack(text: str) -> bool:
    return bool(_BACKTRACK.fullmatch(" ".join(str(text or "").split())))


def is_yes_or_no(text: str) -> bool:
    return bool(_YES_NO.fullmatch(" ".join(str(text or "").split())))


def editor_argv(code: str, path: str) -> list[str] | None:
    """The argv that opens ``path`` in the editor found at ``code``; None when there is no safe one. A folder's name goes in
    as ONE argument and never through a shell: a .cmd or .bat is run by cmd.exe, which would read an ``&`` in the name as a
    second command, so for VS Code's ``bin\\code.cmd`` the ``Code.exe`` beside its folder is started instead (none: None, and
    the folder opens in Explorer)."""
    if not code:
        return None
    if code.lower().endswith((".cmd", ".bat")):
        home = Path(code).resolve().parent.parent
        for name in ("Code.exe", "Code - Insiders.exe"):
            if (home / name).is_file():
                return [str(home / name), path]
        return None
    return [code, path]


class SystemOpener:
    """Opens the project folder (VS Code when it is installed, else Explorer) and a pull request's page (github.com only)."""

    def folder(self, path: str) -> bool:
        argv = editor_argv(shutil.which("code") or "", path)
        if argv:
            try:
                subprocess.Popen(argv, creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)  # noqa: S603
                return True
            except OSError as exc:
                logger.info("Coder UI: VS Code did not open (%s)", type(exc).__name__)
        return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(path)))

    def url(self, url: str) -> bool:
        if not str(url).startswith("https://github.com/"):
            return False
        return bool(QDesktopServices.openUrl(QUrl(url)))


class _Delivery(QObject):
    """Results of a worker thread and changes of the job, emitted there, delivered (queued) on the GUI thread."""

    delivered = Signal(object, object)
    changed = Signal()


class _PrCard:
    """The confirm card of a pull request: its plan, its number (the card's id) and whether the push is running."""

    def __init__(self, plan: Any, number: int) -> None:
        self.plan = plan
        self.card_id = f"pr{number}"
        self.running = False


class CoderUi(QObject):
    """See the module doc. ``host``: the app (``_say``, ``_you``, ``_jarvis``, ``_address``, ``window``, ``look``); ``settings``:
    the [coder] config; ``jarvis_dirs``: the folders a job never works in (Jarvis's own: its data and the installed app);
    ``job_factory``: makes the CoderJob (None: the real one); ``find_exe``: where Claude Code is; ``opener``: opens a folder or
    a page; ``pr_module``: coder.pr (a test's fake); ``owner_emails``: the owner's own addresses for the PR's secret scan;
    ``inline``: run the worker's calls on the GUI thread at once (tests); ``tick``: the 1 s clock timer runs;
    ``auto_start``: exactly one clear match starts at once (None: AUTO_START)."""

    def __init__(self, host: Any, *, settings: CoderConfig | None = None, data_dir: Path | str = ".",
                 jarvis_dirs: Iterable[Path | str] = (), environ: Mapping[str, str] | None = None,
                 job_factory: Callable[..., Any] | None = None, find_exe: Callable[[], Any] | None = None,
                 opener: Any = None, pr_module: Any = cpr, owner_emails: Callable[[], Iterable[str]] | None = None,
                 clock: Callable[[], float] = time.monotonic, now: Callable[[], datetime] = datetime.now,
                 inline: bool = False, tick: bool = True, auto_start: bool | None = None,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.host = host
        self._auto_start = AUTO_START if auto_start is None else bool(auto_start)
        self.settings = settings or CoderConfig()
        self._data_dir = Path(data_dir)
        self._jarvis_dirs = tuple(jarvis_dirs)
        self._environ = dict(os.environ if environ is None else environ)
        self._job_factory = job_factory
        self._find_exe = find_exe or (lambda: cli.locate_claude(self._environ))
        self._opener = opener or SystemOpener()
        self._pr_module = pr_module
        self._owner_emails = owner_emails
        self._clock = clock
        self._now = now
        self._inline = bool(inline)
        self._closed = False
        self._pool: concurrent.futures.ThreadPoolExecutor | None = None
        self._delivery = _Delivery(self)
        self._delivery.delivered.connect(self._deliver)
        self._delivery.changed.connect(self._on_changed)
        self._op = 0
        self.counts: dict[str, int] = {}
        # What the screen holds.
        self._job: Any = None                              # the CoderJob (running or ended)
        self._git: cgit.GitJob | None = None
        self._visible = False                              # the job's screen is up (Close takes it away)
        self._picker: dict[str, Any] | None = None         # {"task", "heard", "found": {key: Found}, "rows": [Candidate]}
        self._pr: _PrCard | None = None
        self._pr_number = 0
        self._pr_result: Any = None
        self._undone: tuple[int, int, int] | None = None   # (restored, removed, kept) of the Undo of this job
        self._undoing = False                              # an Undo is running (a second press is ignored)
        self._planning = False                             # the PR's plan is being made (a second press is ignored)
        self._remote: bool | None = None
        self._ended_handled = False
        self._narrator = cspeech.Narrator()
        self._sig = ""                                     # the frame the board has (its JSON)
        self._sent = False
        self._orb_on = False
        self._orb_before = ""
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._on_tick)
        self._tick_on = bool(tick) and not inline

    # ---- the worker -----------------------------------------------------------------------------------------------------

    def _count(self, word: str) -> None:
        self.counts[word] = self.counts.get(word, 0) + 1

    def _submit(self, work: Callable[[], Any], done: Callable[[Any], None]) -> None:
        """``work()`` on a worker thread; ``done(result)`` on the GUI thread (an exception comes back as itself)."""
        def run() -> Any:
            try:
                return work()
            except Exception as exc:  # noqa: BLE001 - handed to the GUI thread, which decides what it means
                return exc

        if self._inline:
            done(run())
            return
        if self._pool is None:
            self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="coder-ui")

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

        self._pool.submit(run).add_done_callback(finish)

    def _deliver(self, done: Callable[[Any], None], result: Any) -> None:
        if not self._closed:
            done(result)

    def join(self, timeout: float = 5.0) -> None:
        """Tests: wait for what is on the workers."""
        pool = self._pool
        if pool is not None:
            marker = threading.Event()
            pool.submit(marker.set)
            pool.submit(marker.set)
            marker.wait(timeout)

    def shutdown(self) -> None:
        self._closed = True
        self._timer.stop()
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
        job = self._job
        if job is not None and not getattr(job, "finished", True):
            try:
                job.stop("shutdown")
            except Exception as exc:  # noqa: BLE001
                logger.info("Coder UI: the job was not stopped at shutdown (%s)", type(exc).__name__)

    # ---- words ----------------------------------------------------------------------------------------------------------

    def _sir(self, template: str) -> str:
        return with_address(template, self.host._address())  # noqa: SLF001 - the app's own address word

    def _tell(self, template: str, *, tone: str = hud.TONE_DONE, speak: bool = True) -> None:
        """One line from Jarvis: in the conversation and, with ``speak``, in his voice (which keeps to captions when muted)."""
        words = self._sir(template)
        try:
            self.host._jarvis(words, tone=tone)  # noqa: SLF001
            if speak:
                self.host._say(KIND_RESULT, words)  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001 - his words never stop a job
            logger.warning("Coder UI: a line was not said (%s)", type(exc).__name__)

    def _you(self, text: str) -> None:
        if not text:
            return
        try:
            self.host._you(text)  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001
            logger.warning("Coder UI: the words were not shown (%s)", type(exc).__name__)

    def _roots_words(self) -> str:
        roots = [str(root) for root in self.settings.roots]
        return ", ".join(roots[:3]) + (" and more" if len(roots) > 3 else "")

    # ---- the board ------------------------------------------------------------------------------------------------------

    def _desk(self) -> Any:
        return getattr(getattr(self.host, "look", None), "desk", None)

    def _board(self) -> Any:
        desk = self._desk()
        if desk is None:
            return None
        try:
            return desk.ensure_board()
        except Exception as exc:  # noqa: BLE001 - no board: the screen can't show
            logger.info("Coder UI: no board (%s)", type(exc).__name__)
            return None

    def _reading(self) -> Any:
        return getattr(getattr(self.host, "window", None), "reading", None)

    # ---- the frame ------------------------------------------------------------------------------------------------------

    def _job_state(self) -> cstate.JobState | None:
        job = self._job
        return job.snapshot() if job is not None else None

    def _running(self) -> bool:
        """A job is on (started and not over)."""
        job = self._job
        if job is None:
            return False
        if getattr(job, "finished", False):
            return False
        state = job.snapshot()
        return state.status not in cstate.ENDED

    def waiting(self) -> bool:
        """A card of the job or of a pull request asks for the owner's click."""
        if self._pr is not None:
            return True
        state = self._job_state()
        return bool(state is not None and state.ask is not None and state.status not in cstate.ENDED)

    def _screen_message(self) -> dict[str, Any] | None:
        if self._picker is not None:
            built = cframes.from_picker(self._picker["rows"], question=PICK_QUESTION, heard=self._picker["heard"])
            return built.messages[0] if built is not None else None
        if self._job is None or not self._visible:
            return None
        state = self._job.snapshot()
        remote = self._remote
        built = cframes.from_job(state, now=self._clock(), remote=remote)
        message = copy.deepcopy(built.messages[0])
        if self._pr is not None:
            return self._pr_message(message, state)
        body = message["body"]
        end = body.get("end")
        if end is not None and self._undone is not None:
            restored, removed, kept = self._undone
            words = f"Undone. {restored} file{'' if restored == 1 else 's'} put back, {removed} removed."
            if kept:
                words += f" {kept} you changed since {'was' if kept == 1 else 'were'} left alone."
            end["summary"] = cframes.clean(words, protocol.TEXT_CAP)
            body["acts"] = [act for act in body["acts"] if act["key"] == "open_project"] + [
                {"key": "close", "disabled": False}]
        elif end is not None and self._pr_result is not None:
            end["summary"] = cframes.clean(self._pr_words(self._pr_result), protocol.TEXT_CAP)
        for act in body["acts"]:                      # a button whose work is running shows off (a second press does nothing)
            if (act["key"] == "undo" and self._undoing) or (act["key"] == "open_pr" and self._planning):
                act["disabled"] = True
        return message

    @staticmethod
    def _pr_words(result: Any) -> str:
        if getattr(result, "ok", False) and getattr(result, "kind", "") == "pr":
            return f"Pull request opened: {result.url}"
        if getattr(result, "ok", False):
            return f"Pushed. Open GitHub's compare page to make the pull request: {result.url}"
        reason = str(getattr(result, "reason", "") or "It didn't go through.")
        pushed = " The branch is on GitHub." if getattr(result, "pushed", False) else " Nothing was pushed."
        return f"The pull request wasn't opened. {reason}{pushed}"

    def _pr_message(self, message: dict[str, Any], state: cstate.JobState) -> dict[str, Any]:
        """The done card turned into the amber confirm card of the pull request (see the module doc)."""
        card = self._pr
        assert card is not None
        plan = card.plan
        body = message["body"]
        clean = cframes.clean
        blocked = ""
        if getattr(plan, "refusal", ""):
            blocked = plan.refusal
        elif getattr(plan, "hits", None):
            more = f" (and {len(plan.hits) - 1} more)" if len(plan.hits) > 1 else ""
            blocked = SECRETS_NOTE.format(first=plan.hits[0].words(), more=more)
        files = [path for _status, path in list(getattr(plan, "files", ()))]
        shown = ", ".join(files[:3]) + (f" and {len(files) - 3} more" if len(files) > 3 else "")
        facts = [str(getattr(plan, "remote_display", "")), f"{plan.branch} → {plan.base}",
                 f"{plan.commit_count} commit{'' if plan.commit_count == 1 else 's'}, "
                 f"{len(files)} file{'' if len(files) == 1 else 's'}", f"Title: {plan.title}"]
        body["state"] = "waits"
        body["end"] = None
        body["reason"] = ""
        body["ask"] = {"id": card.card_id, "what": clean(PR_TITLE, protocol.TITLE_CAP),
                       "detail": clean(" · ".join(part for part in facts if part), protocol.CODE_DETAIL_CAP),
                       "changes": clean(blocked or shown, protocol.WORDS_CAP), "reason": "", "kind": "pr",
                       "agent": "lead"}
        body["acts"] = [{"key": "allow", "disabled": bool(blocked) or card.running},
                        {"key": "deny", "disabled": card.running}]
        message["meta"] = "Needs your OK"
        message["title"] = clean(state.title or "Coding job", protocol.TITLE_CAP)
        return message

    def _push(self, force: bool = False) -> None:
        """The screen as it is now to the board (only when it differs from what the board has); nothing to show: the screen
        goes."""
        if self._closed:
            return
        message = self._screen_message()
        if message is None:
            self._remove()
            return
        signature = json.dumps(message, sort_keys=True)
        if signature == self._sig and not force:
            return
        board = self._board()
        if board is None:
            return
        try:
            taken = bool(board.apply(message))
        except Exception as exc:  # noqa: BLE001 - the board never stops a job
            logger.info("Coder UI: the screen was not sent (%s)", type(exc).__name__)
            taken = False
        if taken:
            self._sig, self._sent = signature, True
            self._count("sent")
        else:
            self._count("refused")

    def _remove(self) -> None:
        if not self._sent:
            return
        self._sent, self._sig = False, ""
        board = self._desk().board if self._desk() is not None else None
        if board is None:
            return
        try:
            board.apply({"type": "remove", "id": FRAME_ID})
        except Exception as exc:  # noqa: BLE001
            logger.info("Coder UI: the screen was not taken away (%s)", type(exc).__name__)

    def view(self) -> dict[str, Any] | None:
        """The screen as the board's message (None: nothing to show)."""
        return self._screen_message()

    # ---- the orb --------------------------------------------------------------------------------------------------------

    def _sync_orb(self) -> None:
        reading = self._reading()
        if reading is None or not hasattr(reading, "set_task_look"):
            return
        want = self.waiting()
        if want and not self._orb_on:
            self._orb_on = True
            self._orb_before = str(getattr(reading, "_task_look", "") or "")
            reading.set_task_look(orb_mod.NEEDS)
        elif not want and self._orb_on:
            self._orb_on = False
            reading.set_task_look(self._orb_before)

    # ---- a request ------------------------------------------------------------------------------------------------------

    def on_route(self, task: str, name: str = "", text: str = "") -> None:
        """A typed or said coding request (ask_ui's codeRequested): the owner's words in the conversation, the project
        picker (or one plain line). Nothing starts here."""
        if self._closed:
            return
        self._you(text)
        self._count("route")
        if self._running():
            state = self._job.snapshot()
            self._visible = True
            self._refresh()
            self._tell(BUSY_LINE.format(title=state.title, sir="{sir}"), tone=hud.TONE_WARN)
            return
        if self._pr is not None:
            self._tell("The pull request is waiting on its card, {sir}.", tone=hud.TONE_WARN)
            return
        if self._find_exe() is None:
            self._tell(NO_CLAUDE, tone=hud.TONE_WARN)
            return
        if self._board() is None:
            self._tell(NO_BOARD, tone=hud.TONE_WARN)
            return
        self._op += 1
        op = self._op
        roots = tuple(self.settings.roots)

        def work() -> Any:
            search = finder.find_projects(roots, name, environ=self._environ, jarvis_dirs=self._jarvis_dirs)
            return finder.candidates(search, self._now())

        self._submit(work, lambda result: self._found(op, task, name, text, result))

    def _found(self, op: int, task: str, name: str, heard: str, result: Any) -> None:
        if op != self._op or self._closed:
            return
        if isinstance(result, BaseException):
            logger.info("Coder UI: the project search failed (%s)", type(result).__name__)
            self._tell(START_FAILED, tone=hud.TONE_WARN)
            return
        rows = [row for _found, row in result]
        if not rows:
            line = NOT_FOUND.format(name=name, roots=self._roots_words(), sir="{sir}") if name else NO_NAME.format(
                roots=self._roots_words(), sir="{sir}")
            self._tell(line, tone=hud.TONE_WARN)
            return
        if self._auto_start and len(rows) == 1 and rows[0].best:
            # Exactly one folder, and it clearly is the project said: no "which project?" click. The job says which it
            # picked as its first line; Stop is on the screen as always.
            self._count("pick:auto")
            logger.info("Coder UI: one clear project match, the job starts")
            self._start(result[0][0], task, picked=rows[0].name)
            return
        self._picker = {"task": task, "heard": heard or task, "found": {row.key: found for found, row in result},
                        "rows": rows}
        self._visible = False
        logger.info("Coder UI: the picker shows %d project(s)", len(rows))
        self._push()
        self._tell(PICK_LINE)

    # ---- starting a job -------------------------------------------------------------------------------------------------

    def _start(self, found: finder.Found, task: str, picked: str = "") -> None:
        problem = policy.folder_problem(found.path, self._environ, self._jarvis_dirs)
        if problem:
            logger.info("Coder UI: a folder was refused (%s)", problem)
            self._picker = None
            self._push()
            self._tell(NOT_THERE, tone=hud.TONE_WARN)
            return
        exe = self._find_exe()
        if exe is None:
            self._tell(NO_CLAUDE, tone=hud.TONE_WARN)
            return
        title = title_of(task)
        job_id = secrets.token_hex(3)
        self._op += 1
        op = self._op

        def work() -> Any:
            folder = Path(os.path.realpath(str(found.path)))
            test = policy.find_test_command(folder)
            rules = policy.JobRules(folder=folder, refused=policy.refused_places(self._environ, self._jarvis_dirs),
                                    test=test, environ=self._environ)
            if test is not None:
                rules.test_hash = policy.fingerprint(folder, test.files)
            rules.scripts = policy.find_safe_scripts(folder)          # the project's own build / lint / format-check
            if rules.scripts:
                rules.scripts_hash = policy.fingerprint(folder, ("package.json",))
            git = None
            if cgit.probe(folder).repo:
                git = cgit.GitJob(folder, job_id, crunner.job_dir_for(self._data_dir, job_id))
            return folder, rules, git

        self._picker = None
        first_note = PICKED_NOTE.format(project=picked) if picked else ""
        self._submit(work, lambda result: self._begin(op, task, title, job_id, exe, result, first_note))

    def _begin(self, op: int, task: str, title: str, job_id: str, exe: Any, prepared: Any, first_note: str = "") -> None:
        if op != self._op or self._closed:
            return
        if isinstance(prepared, BaseException):
            logger.info("Coder UI: a job could not be prepared (%s)", type(prepared).__name__)
            self._push()
            self._tell(START_FAILED, tone=hud.TONE_WARN)
            return
        folder, rules, git = prepared
        path = getattr(exe, "path", exe)
        options = dict(task=task, title=title, folder=folder, rules=rules, git=git, job_id=job_id, exe=path,
                       model=self.settings.model, sub_model=self.settings.sub_model, max_turns=self.settings.max_turns,
                       job_dir=crunner.job_dir_for(self._data_dir, job_id), on_change=self._job_changed)
        if first_note:
            options["first_note"] = first_note                   # (only an auto-started job has one)
        try:
            job = self._job_factory(**options) if self._job_factory is not None else self._real_job(options)
            job.start()
        except crunner.JobBusy:
            self._push()
            active = crunner.active_job()
            self._tell(BUSY_LINE.format(title=active.title if active is not None else "a job", sir="{sir}"),
                       tone=hud.TONE_WARN)
            return
        except Exception as exc:  # noqa: BLE001 - a job that can't start is a plain line
            logger.warning("Coder UI: a job did not start (%s)", type(exc).__name__)
            self._push()
            self._tell(START_FAILED, tone=hud.TONE_WARN)
            return
        self._job, self._git, self._visible = job, git, True
        self._pr, self._pr_result, self._undone = None, None, None
        self._undoing = self._planning = False
        self._remote, self._ended_handled = None, False
        self._narrator = cspeech.Narrator()
        self._count("started")
        logger.info("Coder UI: job %s started (git %s)", job_id, git is not None)
        if self._tick_on:
            self._timer.start()
        self._push()
        self._tell((PICKED_LINE.replace("{project}", folder.name) if first_note else START_LINE) if git is not None
                   else NO_GIT_LINE)
        self._refresh()                       # (a change the job reported before it was held here is read now)

    def _real_job(self, options: dict[str, Any]) -> Any:
        return crunner.CoderJob(options["task"], options["title"], options["folder"], options["rules"], cli.SubprocessRunner(),
                                options["exe"], job_dir=options["job_dir"], git=options["git"], job_id=options["job_id"],
                                model=options["model"], sub_model=options["sub_model"], max_turns=options["max_turns"],
                                on_change=options["on_change"], first_note=options.get("first_note", ""))

    # ---- the job's changes ----------------------------------------------------------------------------------------------

    def _job_changed(self) -> None:
        """The job's own thread: something changed (only queued here)."""
        if self._closed:
            return
        try:
            self._delivery.changed.emit()
        except RuntimeError:
            pass

    def _on_changed(self) -> None:
        if not self._closed:
            self._refresh()

    def _on_tick(self) -> None:
        if self._closed or self._job is None:
            self._timer.stop()
            return
        if self._job.snapshot().status in cstate.ENDED:
            self._timer.stop()
        self._refresh()

    def _talking(self) -> bool:
        reading = self._reading()
        return bool(getattr(reading, "_talking", False))

    def _refresh(self) -> None:
        """The job as it is now: its sentence, the orb, the screen."""
        job = self._job
        if job is None:
            return
        state = job.snapshot()
        line = self._narrator.next(state, self._clock(), self._talking())
        if state.status in cstate.ENDED and not self._ended_handled:
            self._ended_handled = True
            self._timer.stop()
            self._read_remote(state)
        self._sync_orb()
        self._push()
        if line:
            self._tell(line, speak=True)

    def _read_remote(self, state: cstate.JobState) -> None:
        """Whether the folder has a GitHub remote (for "Open a PR..."): read once, off the GUI thread."""
        if not state.git:
            self._remote = False
            return
        folder = Path(state.folder)

        def work() -> bool:
            return bool(cgit.probe(folder).remote)

        def done(result: Any) -> None:
            self._remote = result if isinstance(result, bool) else False
            self._push()

        self._submit(work, done)

    # ---- the page's presses ---------------------------------------------------------------------------------------------

    def on_code(self, frame_id: str, key: str, ask: str = "") -> bool:
        """A press on the CODE screen (desk_ui, after the page's "code" request and its checks). True: it was taken."""
        if self._closed or frame_id != FRAME_ID or not isinstance(key, str):
            return False
        taken = self._take(key, ask or "")
        self._count("click:taken" if taken else "click:stale")
        if not taken:
            logger.info("Coder UI: a press was not taken")
        return taken

    def _take(self, key: str, ask: str) -> bool:
        if self._picker is not None:
            return self._take_pick(key)
        if self._pr is not None:
            return self._take_pr(key, ask)
        if self._job is None or not self._visible:
            return False
        state = self._job.snapshot()
        if state.status in cstate.ENDED:
            return self._take_end(key, state)
        return self._take_running(key, ask, state)

    def _take_pick(self, key: str) -> bool:
        picker = self._picker
        assert picker is not None
        if key == "cancel":
            self._picker = None
            self._count("pick:cancelled")
            self._push()
            return True
        match = protocol.CODE_PICK_RE.fullmatch(key)
        found = picker["found"].get(match.group(1)) if match else None
        if found is None:
            return False
        self._count("pick:chosen")
        self._start(found, picker["task"])
        return True

    def _take_running(self, key: str, ask: str, state: cstate.JobState) -> bool:
        job = self._job
        card = state.ask
        if key in ("allow", "allow_job", "allow_installs", "deny"):
            if card is None or ask != card.ask_id:
                return False
            return bool(job.answer(card.ask_id, key))      # (the job refuses a second button the card does not offer)
        if key == "stop":
            if card is not None:
                return bool(job.answer(card.ask_id, "stop"))
            return bool(job.stop("stopped"))
        return False

    def _take_end(self, key: str, state: cstate.JobState) -> bool:
        if key == "close":
            self._visible = False
            self._push()
            return True
        if key == "open_project":
            self._opener.folder(state.folder)
            return True
        if key == "see_changes":
            return self._see_changes(state)
        if key == "undo":
            return self._undo(state)
        if key == "open_pr":
            return self._open_pr(state)
        return False

    def go_code(self) -> bool:
        """The page's "code" button: the picker, the job (running, or the last that ended) or a plain line."""
        if self._closed:
            return False
        self._count("go")
        if self._picker is not None:
            self._push(force=True)
            return True
        if self._job is not None:
            ended = self._job.snapshot().status in cstate.ENDED
            if self._visible and self._sent and ended and self._pr is None:
                self._visible = False                       # the end card has no Close of its own: the button again leaves
                self._push()
                return True
            self._visible = True
            self._push(force=True)
            return True
        self._tell(NO_JOB, speak=False)
        return False

    # ---- the end card ---------------------------------------------------------------------------------------------------

    def _see_changes(self, state: cstate.JobState) -> bool:
        files = list(state.files.values())
        if not files:
            self._tell("Nothing changed, {sir}.", speak=False)
            return True
        rows = [f"{change.path} +{change.added} -{change.removed}" + (" (new)" if change.new else "")
                for change in files[:10]]
        more = f", and {len(files) - 10} more" if len(files) > 10 else ""
        self._tell(f"{len(files)} file{'' if len(files) == 1 else 's'} changed: " + "; ".join(rows) + more + ".",
                   speak=False)
        return True

    def _undo(self, state: cstate.JobState) -> bool:
        git = self._git
        if (git is None or not state.git or self._undone is not None or state.status == cstate.SCRAPPED
                or state.reverted or self._undoing):
            return False                               # (an Undo already running: a second press moves nothing again)
        self._undoing = True
        self._op += 1
        op = self._op
        self._push()                                   # (the button shows off while it runs)

        def work() -> Any:
            return git.undo()

        def done(result: Any) -> None:
            self._undoing = False
            if op != self._op:
                return
            if isinstance(result, BaseException):
                logger.info("Coder UI: Undo failed (%s)", type(result).__name__)
                self._push()
                self._tell(UNDO_FAILED, tone=hud.TONE_WARN)
                return
            self._undone = (int(result.restored), int(result.removed), len(result.kept))
            logger.info("Coder UI: Undo done (%d back, %d removed, %d kept)", result.restored, result.removed,
                        len(result.kept))
            self._push()
            self._tell(UNDO_LINE)

        self._submit(work, done)
        return True

    # ---- Open a PR ------------------------------------------------------------------------------------------------------

    def _open_pr(self, state: cstate.JobState) -> bool:
        result = self._pr_result
        if result is not None and getattr(result, "url", "") and (result.ok or result.pushed):
            self._opener.url(result.url)
            return True
        if (state.status != cstate.DONE or not state.git or self._remote is False or self._git is None
                or self._planning):
            return False                               # (the plan is being made already: a second press asks nothing)
        git, folder = self._git, Path(state.folder)
        base = str(git.meta.get("from_branch", ""))
        title = state.summary_title or state.title
        summary = state.summary
        branch = state.branch
        self._planning = True
        self._op += 1
        op = self._op
        self._push()                                   # (the button shows off while the plan is made)

        def work() -> Any:
            emails: tuple[str, ...] = ()
            if self._owner_emails is not None:
                try:
                    emails = tuple(self._owner_emails())
                except Exception as exc:  # noqa: BLE001 - the scan still runs without them
                    logger.info("Coder UI: the owner's addresses were not read (%s)", type(exc).__name__)
            return self._pr_module.plan_pr(folder, branch, base, title, summary, emails)

        def done(plan: Any) -> None:
            self._planning = False
            if op != self._op or self._closed:
                return
            if isinstance(plan, BaseException):
                logger.info("Coder UI: the PR plan failed (%s)", type(plan).__name__)
                self._push()
                self._tell(PR_FAILED, tone=hud.TONE_WARN)
                return
            self._pr_number += 1
            self._pr = _PrCard(plan, self._pr_number)
            self._count("pr:card")
            self._sync_orb()
            self._push()
            self._tell(PR_READY if plan.ok else PR_BLOCKED, tone=hud.TONE_DONE if plan.ok else hud.TONE_WARN)

        self._submit(work, done)
        return True

    def _take_pr(self, key: str, ask: str) -> bool:
        card = self._pr
        assert card is not None
        if key not in ("allow", "deny") or ask != card.card_id or card.running:
            return False
        if key == "deny":
            self._pr = None
            self._count("pr:cancelled")
            self._sync_orb()
            self._push()
            return True
        if not card.plan.ok:
            return False                           # a hit or a refusal: the button is off, and a stale press does nothing
        card.running = True
        self._count("pr:push")
        self._push()
        plan = card.plan
        self._op += 1
        op = self._op

        def work() -> Any:
            return self._pr_module.open_pr(plan)

        def done(result: Any) -> None:
            if op != self._op or self._closed:
                return
            self._pr = None
            if isinstance(result, BaseException):
                logger.info("Coder UI: the push failed (%s)", type(result).__name__)
                result = cpr.PrResult(False, reason="It didn't go through.")
            self._pr_result = result
            logger.info("Coder UI: the pull request ended (ok %s, %s, pushed %s)", result.ok, result.kind or "none",
                        result.pushed)
            self._sync_orb()
            self._push()
            if result.ok and result.kind == "pr":
                self._tell(PR_OPENED)
            elif result.ok:
                self._tell(PR_PUSHED)
            else:
                self._tell(PR_FAILED, tone=hud.TONE_WARN)

        self._submit(work, done)
        return True

    # ---- spoken words ---------------------------------------------------------------------------------------------------

    def take_spoken(self, text: str) -> bool:
        """Words SAID (never typed) while a job runs (ask_ui's coder gate): "stop the job" scraps it, "backtrack" puts back the
        last change, a plain yes or no while a card waits is answered "Click Allow or Deny on the card." and nothing else
        happens - voice never answers a card, an Undo or a push. True when they were taken here."""
        if self._closed:
            return False
        if self._pr is not None:
            if is_yes_or_no(text):
                self._count("voice_yes")
                self._you(text)
                self._tell(PR_CLICK_LINE, tone=hud.TONE_WARN)
                return True
            return False
        if not self._running():
            return False
        if is_scrap(text):
            self._you(text)
            self._count("voice_scrap")
            logger.info("Coder UI: job %s scrapped by voice", self._job.job_id)
            self._tell(SCRAP_LINE, tone=hud.TONE_WARN)
            self._submit(lambda: self._job.scrap(), lambda _result: self._refresh())
            return True
        if is_backtrack(text):
            self._you(text)
            self._count("voice_backtrack")
            logger.info("Coder UI: job %s backtracked by voice", self._job.job_id)
            self._tell(BACKTRACK_LINE, tone=hud.TONE_WARN)
            self._submit(lambda: self._job.backtrack(), lambda _result: self._refresh())
            return True
        state = self._job.snapshot()
        if state.ask is not None and is_yes_or_no(text):
            self._count("voice_yes")
            logger.info("Coder UI: spoken words were not taken as the owner's OK")
            self._you(text)
            self._tell(CLICK_LINE, tone=hud.TONE_WARN)
            return True
        return False


__all__ = ["CoderUi", "SystemOpener", "FRAME_ID", "is_backtrack", "is_scrap", "is_yes_or_no", "title_of"]
