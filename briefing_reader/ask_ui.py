"""Ask Jarvis in the app: the command bar's controller and the thread its planner runs on.

    AskController(config, planner, bar, *, context, blocked, calendars, live, conversation, parent)
        start()           checks Claude Code (no model request) and which accounts' mail Ask can read,
                          on the "ask" thread; the header chip and the bar follow
        submit(text)      one Ask (the bar's Enter / Ask): planner.plan() on the "ask" thread
        cancel()          ends a running Ask (the CLI is gone within a second); nothing is proposed
        refresh(full)     checks again: Claude Code and the mail after a failed run, only the mail
                          (full=False) after a Google sign-in
        set_bar(bar)      binds Ask to another command bar (the desktop HUD's while it shows, the
                          window's again after): one bar at a time; it takes over what Ask shows
                          (running, Cancel, status, meta, link); on the HUD's bar a finished
                          request's answer is Jarvis's own words for where it is (HUD_IN_APPROVALS,
                          HUD_IN_WINDOW) - only a plain answer whose words it showed as they were written stays
        shutdown()        cancels a running Ask and stops the thread (a daemon: never waited for)
    Signals (GUI thread):
        busyChanged(bool)            an Ask's planning really started (its first stage: the checks
                                     passed; the app pauses the briefing, the orb plans) / ended. An
                                     Ask refused before that (Claude Code missing or signed out, a
                                     limit) never pauses anything
        outcomeReady(object)         planner.AskOutcome of a finished Ask that was not cancelled
        askStarted(int, str)         an Ask was accepted and queued (seq, the request as typed, whitespace
                                     collapsed); never for a refused Enter (busy, empty, blocked). The
                                     app shows the request in its conversation (and the bar is cleared
                                     at once: bar.take_request); it is never logged
        askCancelled(int)            the Ask ``seq`` was cancelled: nothing was proposed
        chipChanged(str, str)        the header's ``claude`` chip: planner.CHIP_* and its tooltip
        mailSignInRequested(str)     the bar's link: sign this account in again so Ask may read its mail
        memoryRequested(object, str) a typed memory shortcut (ask.routes: "remember that ...", "forget
                                     that ...", "what do you remember?") and the words as typed: the app
                                     handles it at once - no planner run, no caps, no askStarted
        followupsRequested(str)      a typed "any follow-ups?" (ask.routes FOLLOWUPS) and the words as
                                     typed: the app answers from its follow-up list at once (no run)
        sayWritten(int, int, str, str, bool, bool)  an Ask's say as it is written (ask.stream.SayWatch; never a mode's):
                                     seq, run number, the words so far, what the caption may show of them
                                     (persona.ask_say_shown; "" while it may show nothing), whether it is whole, and
                                     whether that run's stdin had mail. Never after a Cancel. Never logged
        askStopping(int)             Cancel was clicked: the Ask's words stop now (askCancelled follows when the run has
                                     ended, within a second)

An Ask's words come before its answer (sayWritten), and on the HUD's bar they are the caption line; the final
validated answer stays the source of truth (``outcomeReady``; on the HUD's bar: HUD_IN_APPROVALS when it proposed
something, a question back HUD_IN_WINDOW, else the final say's words). Ahead of the question: after each readiness check
and every SWEEP_EVERY_S the planner may prepare an idle Claude Code (planner.prestart_ask / prestart_sweep, only with its
prestart seam: the app's), and as the owner starts typing it reads the calendars an Ask would read (planner.read_ahead,
at most every READ_AHEAD_EVERY_S). shutdown() kills what waits.

The planner only proposes: its cards reach the app through ``outcomeReady`` and then go through the
same click, Undo and executor.run_action path as the briefing's. ``live`` (the app's
live.LiveStream): each accepted Ask is a LIVE view task, from "Your request" (ask.request) through
the planner's steps to "Answer and cards" (ask.cards), finished when the outcome is handed over
(or cancelled, or Jarvis closes); ``last_task_id`` is the last finished one. ``context()`` (GUI thread)
gives the briefing as Ask may see it and the briefing cards' ids; ``blocked()`` a reason not to start
now (a Google sign-in is open). ``conversation()`` (GUI thread) gives what was said before (the window's
conversation.Turn list of the last day): taken as an Ask is accepted - before its own words join it -
and handed to planner.plan() for its <conversation> block; "Your request" says how many earlier
exchanges that is (ask.context.conversation_exchanges: a count only). Never for web research or a
planner mode. Nothing here logs the request, the planner's text, the context, the conversation or an
address: counts, kinds and durations only. One Ask at a time; a run that is cancelled or ends after
shutdown proposes nothing.

The bar (R23): a request typed there that Jarvis accepts - an Ask or a typed mode is queued, a memory
or follow-ups shortcut is taken - leaves the bar at once (bar.take_request: its words are in the
conversation; Up in the empty bar brings them back). One typed or said while a request runs is the next
question: its words stay in the bar, marked (bar.hold), and are asked once that request is done and its
answer was said (_ask_held) - never by themselves after a Cancel, a failure, a question of Jarvis's or a
task's start (what they would answer then is not what the owner meant), and never a bare yes or "never mind";
they stay in the bar for the owner's Enter. One that is not accepted (blocked, empty, Jarvis closing)
keeps its words (said ones go into the bar), and one the planner refuses before any run (a limit, Claude
Code not ready, web research off) gets them back while the bar is still empty (bar.give_back). An outcome never
clears the bar, so nothing typed later is wiped, and a click-started run (an offer, a choice) never
touches what the owner may be typing.

Typed routes (the productivity bundle, ``route_flags``): after the stop and empty checks and when the
text does not start with "web:" or "local:" (the simpler model on this PC: local_llm; no shortcut or instant answer
takes it either), ask.routes.route() decides; a memory route is handed to the app
(``memoryRequested``) before the busy and blocked checks. The bar emits ``submitted`` only while idle
(Enter holds the words while a request runs), so in practice a memory route arrives when nothing runs; MEMORY's
own Add field saves a note meanwhile. ``memory(command)`` (the notes the planner would get for the
request - every note while they fit, else the closest to it first - and how many were left out) adds
"Memory given" to each Ask's "Your request" step. A plan route ("plan my day")
goes through the busy and blocked checks and starts a planner mode run: submit_mode(request, words)
(also what a click on an offer calls) runs planner.plan_mode() on the ask thread with
``mode_inputs()`` (the app's to-dos and deadlines, read on the GUI thread) as a LIVE task of the
mode's own kind (live.TASK_PLAN) whose first step is "Your request" (live.MODE_REQUEST). Its
outcome comes through ``outcomeReady`` like an Ask's (AskOutcome.mode set). Only a run typed into
the bar ever clears the bar's text, as it starts (R23): a click-started run leaves what the owner
was typing. A prep route ("prep me for my 2 PM") is a planner mode run the same way
(live.TASK_PREP): its words only pick the meeting (ModeRequest.target) and never reach Claude. A
follow-up draft (live.TASK_NUDGE) is only ever click-started (a FOLLOW-UPS row, a brief's "Draft a
nudge", "Tell Jarvis what to say"): submit_mode with ModeRequest(MODE_NUDGE, ...), so it never clears
the bar.

A setting route (ask.routes ROUTE_SETTING: "turn animations back on", typed or said) is taken like the memory ones, before
the busy and blocked checks: the app shows the recipe's card (``settingRequested`` with the recipe id, its value and the
owner's words; settings_ui). Words SAID while a settings card waits and that only say yes ("yes", "do it", "make the
changes") never go on: ``set_settings_gate(gate)`` asks ``gate(words)`` first for spoken words only and the card answers
that it needs a click - voice never approves.

A code route (ask.routes ROUTE_CODE: "code: <task>", "add dark mode to my planner app") is taken the same way (``codeRequested``
with the task, the project's name words and the owner's words; coder_ui shows its project picker and starts nothing until
the owner's click). While a coding job runs, ``set_coder_gate(gate)`` asks ``gate(words)`` first for SPOKEN words only
("stop the job", "backtrack"; "allow", "yes" are answered with "Click Allow or Deny on the card."); typed words never reach it.

A desktop request (ask.routes ROUTE_DESKTOP, only while [desktop] is on: clear desktop verbs) goes to the
app first (``desktop_request(text)``): from the window's bar Jarvis goes onto the HUD, where the request
continues on the desktop thread (desktop_ui; meanwhile the app's ``blocked`` refuses any other request); a local
route is carried out there on this PC (no planner run); anything else comes back later as an
ask.desktop_mode.DesktopJob, which the app runs through ``submit_mode`` as ONE planner mode run (MODE_DESKTOP,
live.TASK_DESKTOP, its first step desktop.request) - typed, so its words leave the bar as it starts (R23: the app
takes a local route's words itself, and a request from the window's bar leaves it and goes on in the HUD's). It gets
no notes and no conversation (owner decision D6: names only). Its checked plan is carried out through the desktop
thread before the run ends (AskOutcome.desktop_run), and its answer on the bar is Jarvis's own words for what came
of it (AskOutcome.message), never Claude's say or question; a Cancel after something opened still says what did.

A task (Jarvis, a true agent; only while the agent is on): ``set_agent_gate(gate)`` makes ``submit`` ask ``gate(words)``
first. While a task runs the gate takes whatever is typed (agent_ui.AgentController.take_request: it goes to the task as
the owner's message, or stops it) and it leaves the bar; no Ask starts (D4). Off: no gate, nothing here changes. A
planner that hands a request to a task says so in AskOutcome.agent_task; the app starts it (ui). The gate and that task
have the words with the line breaks a paste left in the bar's field (``_lines_of``): only a task's reading of what they
ask for at once sees them (agent.owner); the planner, the bar, Live and the conversation have them as one line.

Next up (part 3b): ``set_next_up_gate(gate)`` makes ``submit`` ask ``gate(words, spoken)`` right after the gates above and before the
shortcuts: "I'll do the survey tonight at 8", "postpone the lab write-up to tomorrow" and "undo" right after one are read by
next_up_say and acted on exactly as the board's Schedule and Later buttons (next_up_ui.NextUp.say); True: answered (no planner
run, no Claude); anything else goes on as before.

Instant answers (instant_ui.InstantController, only while [instant] is on): ``set_instant(take)`` makes ``submit``
ask ``take(words, spoken)`` after a running task's gate, "web:" and the memory, follow-up, plan and prep shortcuts,
and before the desktop's words (so a timer never flies Jarvis onto the HUD) - also while a request runs or a sign-in
is open, since it needs neither Claude nor Google. True: Jarvis answers it himself (the words leave the bar; no
planner run, no caps, no askStarted; the app shows and says the answer). A network question that comes back with no
answer for sure is handed to ``submit_claude``: the normal path, as if instant answers were off for those words.

Web research: a request that starts with "web:" (or "research:") is a WEB task (live.TASK_WEB;
``running_kind``) whose "Your request" says nothing is read from the accounts; the command still
goes to planner.plan() as typed, which runs only the research (ask.research). A request the
planner hands over to research stays in its ASK task. While the research runs the bar says
"Searching the web... N s"; its outcome (AskOutcome.research) ends the task with the cards in the
words every view uses (research_validate.cards_words: "2 source cards + 1 proposal"; CHECK when a
source or a suggestion was left out), and the "Answer and cards" step lists the sources' cards as
"ASK WEB - <site> - [n] <title>". Web research is part of Ask: it counts against the Ask caps and
its own ([research] max_per_hour, max_per_day); after a research (or its limit) the meta line shows
the web research runs left, and the research limit is its own kind (planner.RESEARCH_LIMIT).
"""

from __future__ import annotations

import dataclasses
import logging
import math
import re
import queue
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import shiboken6
from PySide6.QtCore import QObject, Qt, QTimer, Signal

from . import hud, local_llm
from .actions import is_web_open, link_host
from .ask import desktop_mode
from .ask import planner as ask_planner
from .ask import prestart as ask_prestart
from .ask.context import COMMAND_CAP, MEMORY_PROMPT_CAP, conversation_exchanges, kept_lines
from .ask.files import default_reader
from .ask.followup_block import about_followups
from .ask.modes import (MODE_CAPTURE, MODE_DESKTOP, MODE_DOC, MODE_MEETING, MODE_NUDGE, MODE_PLAN, MODE_PREP,
                        MODE_REVISE, MODE_TASKS,
                        MODE_TITLES, ORIGIN_AUTO, ORIGIN_CHOICE, ORIGIN_TYPED, ModeInputs, ModeRequest)
from .ask.research import forced_question
from .ask.research_validate import NO_ANSWER, cards_words, source_card_ids
from .ask.routes import (MEMORY_ROUTES, NO_ROUTE, ROUTE_BRIEFING, ROUTE_CAPTURE, ROUTE_CODE, ROUTE_DESKTOP,
                         ROUTE_FOLLOWUPS, ROUTE_PLAN, ROUTE_PREP, ROUTE_SETTING, ROUTE_STANDING, RouteFlags, route)
from .ask.stream import CANCELLED, LIMIT, RESEARCH_CAP
from .ask.usage import cap_words
from .config import Config
from .desktop import executor as desktop_executor
from .google_auth import PROBLEM_EXPIRED, PROBLEM_SCOPE, PROBLEM_SIGNED_OUT, logged_alias
from .persona import ask_final_shown, ask_say_shown, say_asks, with_address
from .voice_approve import is_yes
from .live import (
    ASK_CARDS,
    ASK_REQUEST,
    BACKGROUND_KEY,
    BACKGROUND_TITLE,
    CLAUDE_CHECK,
    DESKTOP_REQUEST,
    MODE_REQUEST,
    NO_STEP,
    NO_TASK,
    STATUS_BLOCKED,
    STATUS_CANCELLED,
    STATUS_FAILED,
    STATUS_OK,
    STATUS_WARN,
    TASK_ASK,
    TASK_BACKGROUND,
    TASK_WEB,
    LiveStep,
    LiveStream,
    LiveTask,
    quiet,
)

logger = logging.getLogger(__name__)

DOT = hud.MIDDLE_DOT
STAGE_TEXTS = {
    ask_planner.STAGE_CONTEXT: "Reading your calendar...",
    ask_planner.STAGE_PLANNING: "Planning...",
    ask_planner.STAGE_MAIL: "Searching your mail...",
    ask_planner.STAGE_PLANNING_AGAIN: "Planning with your mail...",
    ask_planner.STAGE_RESEARCH: "Searching the web...",
    ask_planner.STAGE_DAY: "Reading your calendar...",
    ask_planner.STAGE_PREP_MAIL: "Reading your mail...",
    ask_planner.STAGE_THREAD: "Reading the thread...",
    ask_planner.STAGE_LOCAL: "Answering on this PC...",
}
_TIMED_STAGES = (ask_planner.STAGE_PLANNING, ask_planner.STAGE_PLANNING_AGAIN, ask_planner.STAGE_RESEARCH,
                 ask_planner.STAGE_LOCAL)
LOCAL_META = "answered on this PC by a simpler model"
# A planner mode's status while it runs (with the seconds; the meta line says Esc cancels).
MODE_STATUS = {MODE_PLAN: "Planning your day...", MODE_PREP: "Preparing your brief...",
               MODE_NUDGE: "Drafting a reply...", MODE_MEETING: "Writing the meeting summary...",
               MODE_DESKTOP: "Planning...", MODE_REVISE: "Rewriting the message...",
               MODE_DOC: "Writing in the document..."}
# A document's or sheet's run (build plan item 5): where its changes are, in Jarvis's own words (his say stays beside them
# in the conversation); a held-back answer says why (docs_mode.REASON_TEXT).
DOC_DONE_TEXT = "Jarvis's changes wait in the document for your Keep."
DOC_HANDOFF_TEXT = "Jarvis is writing in the document; his changes will wait for your Keep."
# A revise (mail extras, part 2): the bar says only where its answer is, in Jarvis's own words (never the model's say or
# question: the Edit dialog shows Jarvis's own note).
REVISE_DONE_TEXT = "The rewrite is in the Edit dialog."
REVISE_QUESTION_TEXT = "Jarvis wasn't sure what to change; the Edit dialog says so."
REVISE_HELD_TEXT = "Jarvis held the rewrite back; the Edit dialog says why."
# A desktop request typed in the window's bar when Jarvis can't go onto the desktop now (a dialog waits, a switch is
# on its way, not turned on yet): nothing runs.
DESKTOP_NOT_NOW_TEXT = "Jarvis can't go onto your desktop right now; nothing was done"
DESKTOP_ROUTE_TEXT = "the planner - Claude plans with names only, Jarvis checks every step"
MEETING_READY_TEXT = "Your meeting summary is ready on the Meetings screen"
# A click on an offer while a request runs: refused, nothing queued, the link stays (spec 4.1).
CLICK_BUSY_TEXT = "Jarvis is busy with another request; click the offer again when it's done"
CHOICE_BUSY_TEXT = "Jarvis is busy with another request; click Prep this one again when it's done"
NOTICE_S = 4.0       # a refused click's words stay this long before the running request's stage comes back
RUNNING_META = f"uses your Claude plan {DOT} Esc cancels"
IDLE_HINT = ("Type a request: Jarvis plans it with your calendar and today's briefing, and every "
             "proposal waits under NEEDS YOUR OK")
# The field's tooltip adds this while web research is on ([research] enabled).
WEB_HINT = ("Start with web: to look something up on the web: a separate search that gets only your words "
            "and today's date, never your calendar, mail or briefing")
WEB_MODE_TEXT = "web research (you started it with web:) - nothing is read from your accounts"
WEB_BRIEFING_TEXT = "none - web research gets only your words and today's date"
RESEARCH_LIMIT_META = "web research limit reached"   # the meta line while the research caps refuse
CHECKING_TEXT = "Checking Claude Code..."
STARTING_TEXT = "Starting..."
CANCELLING_TEXT = "Cancelling..."
CANCELLED_TEXT = "Cancelled; nothing was proposed"
EMPTY_TEXT = "Type what you'd like Jarvis to do"
BUSY_TEXT = "Jarvis is still finishing the last request; try again in a moment"
PLANNING_TEXT = "Jarvis is already planning; wait or Cancel it"
# Words typed or said while a request runs (bar.hold):
NEXT_TEXT = "I'll answer that next, as soon as this one is done"
LATER_TEXT = "Kept. I'll answer that after the one before it"
KEPT_TEXT = "I'm still busy. Your words stay here; press Enter when I'm done"
NEXT_PAUSE_S = 1.5       # the last answer shows (and its voice starts) before the held question is asked ...
NEXT_WAIT_MAX_S = 60.0   # ... which waits while Jarvis says it, this long at most
_NEXT_TICK_MS = 300
NOTHING_TEXT = "Nothing to propose for that"
MAIL_LINK_TEXT = "Allow {alias} mail"
MAIL_LINK_TIP = ("{message}. Opens Google's sign-in for the {alias} account in your browser: tick the box for "
                 "reading email (read only; Ask uses it only for the request you type)")
# The desktop HUD's bar (set_bar; SPEC 3): a finished request says where its answer is, in Jarvis's own words (the
# window's conversation has the planner's, and Jarvis says them). Only the words Jarvis is saying show on its caption
# line as they are written, and a plain answer stays there (_hud_answer).
HUD_IN_APPROVALS = "That's in Approvals, {sir}."     # it proposed something: the cards wait there (the chip counts them)
HUD_IN_WINDOW = "That's in the window, {sir}."       # an answer or a question back: in the window's conversation
DEFAULT_META = f"uses your Claude plan {DOT} nothing happens without your OK"
AGENT_META = "a task: Live has its steps"                # the meta line when a request was handed to a task
AGENT_HANDED_TEXT = "handed to a task"                   # its LIVE task's end
_TICK_MS = 1000
READ_AHEAD_EVERY_S = 30.0      # the calendars are read ahead at most this often as the owner starts typing
# The header chip's colour for each planner.CHIP_* state.
CHIP_STATUSES = {ask_planner.CHIP_OK: hud.STATUS_OK, ask_planner.CHIP_SIGN_IN: hud.STATUS_WARN,
                 ask_planner.CHIP_LIMIT: hud.STATUS_WARN, ask_planner.CHIP_OFF: hud.STATUS_OFF,
                 ask_planner.CHIP_ERR: hud.STATUS_ERROR}
# What a mail reader's problem means for the bar: these are fixed by one more Google sign-in.
_SIGN_IN_FIXES = (PROBLEM_SIGNED_OUT, PROBLEM_SCOPE, PROBLEM_EXPIRED)
_SOFT_KINDS = (ask_planner.EMPTY, ask_planner.CAPS, "busy", CANCELLED,   # amber, not red
               ask_planner.RESEARCH_OFF, RESEARCH_CAP, ask_planner.RESEARCH_LIMIT)


@dataclasses.dataclass(frozen=True)
class MailNeed:
    """An account whose mail Ask could read after one more Google sign-in (the message names no address)."""

    alias: str
    message: str


@dataclasses.dataclass(frozen=True)
class _CheckJob:
    seq: int
    full: bool = True          # Claude Code too (False: only which accounts' mail can be read)


@dataclasses.dataclass(frozen=True)
class _PlanJob:
    seq: int
    text: str
    briefing: Any
    page_ids: tuple[str, ...]
    cancel: threading.Event
    live: Any = None                    # the Ask's LiveTask (None: no LIVE view; the planner gets no keyword)
    conversation: tuple[Any, ...] = dataclasses.field(default=(), repr=False)   # said before (never "web:")
    # The follow-up list's rows for a question about replies / follow-ups (ask.followup_block; None: not that question)
    followups: Any = dataclasses.field(default=None, repr=False)


@dataclasses.dataclass(frozen=True)
class _ModeJob:
    seq: int
    request: ModeRequest
    inputs: ModeInputs
    briefing: Any
    page_ids: tuple[str, ...]
    cancel: threading.Event
    live: Any = None


@dataclasses.dataclass(frozen=True)
class _AheadJob:
    """Something done ahead of the question, on the ask thread: planner.<method>() when the planner has it."""

    method: str


@dataclasses.dataclass(frozen=True)
class _SideJob:
    """Other work with a Claude run of its own (the briefing rundown's: rundown_ui): ``call()`` on the side thread, one
    at a time; an Ask never waits for it. ``call`` reports its own result."""

    call: Callable[[], None] = dataclasses.field(repr=False)


@dataclasses.dataclass
class _Running:
    seq: int
    cancel: threading.Event
    started: float                      # time.monotonic() of the submit
    stage: str = ""                     # "" until the planner's first stage (its checks passed)
    cancel_requested: bool = False
    busy_sent: bool = False             # busyChanged(True) went out (on the first stage)
    task: LiveTask = NO_TASK            # the Ask's LIVE view task
    kind: str = TASK_ASK                # TASK_WEB: a request that starts with "web:" (web research only);
                                        # a planner mode's own task kind (live.TASK_PLAN)
    typed: bool = True                  # typed into the bar (its words left the bar as it started, R23)
    mode: str = ""                      # a planner mode's run (ask.modes.MODE_PLAN); "" for an Ask
    bar: Any = None                     # the bar bound when it started (set_bar: the HUD's or the window's)
    # A typed request's words (memory only, never logged): back to the empty bar when it is refused
    # before any planner run.
    words: str = dataclasses.field(default="", repr=False)
    # What may be shown of its say so far (memory only, never logged): the HUD's caption line while it runs.
    said: str = dataclasses.field(default="", repr=False)
    # The same words with a paste's line breaks (only while the agent is on; memory only, never logged): what a task
    # they are handed to starts with (_on_planned), "" when they had none.
    lines: str = dataclasses.field(default="", repr=False)


@dataclasses.dataclass(frozen=True)
class _Waiting:
    """Words that wait behind what the bar holds: a question to ask (``ask``), or words for the owner's Enter."""

    text: str = dataclasses.field(repr=False)
    spoken: bool = False
    ask: bool = True


_STOP_WORDS = re.compile(r"(?:jarvis[,:]?\s+)?(?:never\s?mind|cancel(?: (?:it|that))?|stop(?: (?:it|that|talking))?|forget it"
                         r"|be quiet|no(?:pe|,? thanks|,? thank you)?)"
                         r"(?:,?\s+(?:please|jarvis))?[.!]?", re.IGNORECASE)


def _never_next(text: str) -> bool:
    """Words about what is on screen now (a yes, a "never mind"): asked later they would answer something else."""
    return is_yes(text) or bool(_STOP_WORDS.fullmatch(" ".join(text.split())))


class _AskBridge(QObject):
    """Signals the ask thread emits; connected queued, so the slots run on the GUI thread."""

    checked = Signal(int, object, object, object)   # seq, Readiness, CapCheck, [MailNeed]
    stage = Signal(int, str)                        # seq, planner.STAGE_*
    planned = Signal(int, object)                   # seq, AskOutcome
    words = Signal(int, int, str, bool, bool)       # seq, run number, the say so far, whole, mail in that run's stdin


class _AskWorker:
    """One daemon thread named "ask": readiness checks and planner runs, one at a time (a second, "ask-side", takes the
    side jobs)."""

    def __init__(self, planner: Any, bridge: _AskBridge, stop: threading.Event,
                 mail_needs: Callable[[], list[MailNeed]], background: Callable[[], LiveTask] | None = None,
                 name: str = "ask") -> None:
        self._planner = planner
        self._bridge = bridge
        self._stop = stop
        self._mail_needs = mail_needs
        self._background = background or (lambda: NO_TASK)   # the LIVE view's "Background reads"
        self._jobs: queue.SimpleQueue[Any] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()

    def put(self, job: Any) -> None:
        self._jobs.put(job)

    def stop(self) -> None:
        self._jobs.put(None)

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def join(self, timeout: float) -> None:
        self._thread.join(timeout)

    def _run(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None or self._stop.is_set():
                return
            try:
                if isinstance(job, _PlanJob):
                    self._plan(job)
                elif isinstance(job, _ModeJob):
                    self._mode(job)
                elif isinstance(job, _CheckJob):
                    self._check(job)
                elif isinstance(job, _AheadJob):
                    self._ahead(job.method)
                elif isinstance(job, _SideJob):
                    job.call()
            except Exception as exc:  # noqa: BLE001 - a bug must not end the thread (or take the app down)
                logger.error("The Ask thread failed unexpectedly (%s)", type(exc).__name__)
                if isinstance(job, (_PlanJob, _ModeJob)):
                    self._emit("planned", job.seq, ask_planner.AskOutcome(
                        False, "error", "Ask stopped because of an unexpected error; nothing was proposed",
                        mode=job.request.mode if isinstance(job, _ModeJob) else ""))

    def _check(self, job: _CheckJob) -> None:
        step = _claude_check_step(self._background()) if job.full else None
        ready = self._planner.engine.readiness() if job.full else None   # None: keep the last answer
        caps = self._planner.usage.check()
        if step is not None:
            _claude_checked(step, ready, caps)
        self._emit("checked", job.seq, ready, caps, self._mail_needs())
        if ready is not None and ready.ok:
            self._ahead("prestart_ask")

    def _ahead(self, method: str) -> None:
        """planner.<method>() when it has it and Jarvis is not closing: nothing a test's planner must know of."""
        call = getattr(self._planner, method, None)
        if callable(call) and not self._stop.is_set():
            call()

    def _plan(self, job: _PlanJob) -> None:
        def on_stage(stage: str) -> None:
            self._emit("stage", job.seq, stage)

        def on_words(number: int, text: str, complete: bool, mail: bool) -> None:
            self._emit("words", job.seq, number, text, complete, mail)

        # Only what there is: a planner without these keywords keeps working.
        extra: dict[str, Any] = {"live": job.live} if job.live is not None else {}
        if job.conversation:
            extra["conversation"] = job.conversation
        if job.followups is not None:
            extra["followups"] = job.followups
        if getattr(self._planner, "streams_words", False):
            extra["on_words"] = on_words
        outcome = self._planner.plan(job.text, briefing=job.briefing, page_ids=job.page_ids, cancel=job.cancel,
                                     on_stage=on_stage, **extra)
        self._emit("planned", job.seq, outcome)

    def _mode(self, job: _ModeJob) -> None:
        def on_stage(stage: str) -> None:
            self._emit("stage", job.seq, stage)

        outcome = self._planner.plan_mode(job.request, inputs=job.inputs, briefing=job.briefing,
                                          page_ids=job.page_ids, cancel=job.cancel, on_stage=on_stage,
                                          live=job.live)
        self._emit("planned", job.seq, outcome)

    def _emit(self, name: str, *args: Any) -> None:
        if self._stop.is_set():
            return
        try:
            getattr(self._bridge, name).emit(*args)
        except RuntimeError:
            pass   # the bridge was deleted during shutdown


class AskController(QObject):
    """The command bar's state machine: idle -> running (context, planning, mail, planning again)
    -> idle with the answer (or the reason nothing was proposed). See the module docs."""

    busyChanged = Signal(bool)
    outcomeReady = Signal(object)
    askStarted = Signal(int, str)
    askCancelled = Signal(int)
    chipChanged = Signal(str, str)
    mailSignInRequested = Signal(str)
    memoryRequested = Signal(object, str)
    followupsRequested = Signal(str)
    briefingRequested = Signal(str)         # briefing blocks part B: "pull up my briefing" (the owner's words)
    standingRequested = Signal(str, str)   # [standing]: ("agent" | "rule" | "run", the owner's words or a job's name)
    captureRequested = Signal(str)          # build plan item 3: "capture: <text>" (the text after the colon)
    settingRequested = Signal(str, str, str)   # a Windows setting by recipe: (recipe id, its value, the owner's words)
    codeRequested = Signal(str, str, str)      # "Jarvis codes for you": (the task, the project's name words, the owner's words)
    sayWritten = Signal(int, int, str, str, bool, bool)
    askStopping = Signal(int)

    def __init__(self, config: Config, planner: Any, bar: hud.CommandBar, *,
                 context: Callable[[], tuple[Any, Sequence[str]]],
                 blocked: Callable[[], str] = lambda: "",
                 calendars: Mapping[str, Any] | None = None,
                 monotonic: Callable[[], float] = time.monotonic,
                 live: LiveStream | None = None,
                 route_flags: Callable[[], RouteFlags] | None = None,
                 memory: Callable[[str], tuple[Sequence[str], int]] | None = None,
                 mode_inputs: Callable[[], ModeInputs] | None = None,
                 desktop_request: Callable[[str], Any] | None = None,
                 conversation: Callable[[], Sequence[Any]] | None = None,
                 followups: Callable[[str], Any] | None = None,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self.planner = planner
        self.bar = bar
        self.live = live
        self._route_flags = route_flags or RouteFlags
        self._memory = memory                 # (the notes the planner gets for a command, how many out); None: off
        self._conversation = conversation     # what was said before (conversation.Turn); None: no <conversation>
        # The follow-up list's rows for the command (ask.followup_block.FollowupsContext), asked only when its words are
        # about replies / follow-ups / waiting / owing (GUI thread; None: the planner never sees the list)
        self._followups = followups
        self._mode_inputs = mode_inputs or ModeInputs   # the app's to-dos and deadlines (GUI thread)
        # A typed desktop request (ROUTE_DESKTOP; [desktop] on): the app takes it onto the HUD and answers a local
        # route there (None), or hands back the planner's job (ask.desktop_mode.DesktopJob). None: no desktop.
        self._desktop_request = desktop_request
        self._agent_gate: Callable[[str], bool] | None = None   # a task running takes what is typed (None: agent off)
        self._instant: Callable[[str, bool], bool] | None = None  # Jarvis's own answers first ([instant] on)
        self._instant_skip = False                                # submit_claude: these words are Claude's
        self._settings_gate: Callable[[str], bool] | None = None  # words said while a settings card waits (voice never approves)
        self._coder_gate: Callable[[str], bool] | None = None     # words said while a coding job runs (stop / backtrack only)
        self._next_up_gate: Callable[[str, bool], bool] | None = None   # "do the survey tonight at 8": a NEXT UP row's Later / Schedule
        self._typed_lines = ("", "")          # the last words submitted and their line breaks (agent on: _lines_of)
        self.requests = 0                     # the owner's own words submitted (a late answer looks: anything since?)
        self._in_turn = False                 # what waited is being asked now (_ask_held)
        self.out_of_turn = False              # the words submitted now overtook a question that still waits
        self.last_task_id = 0                  # the LIVE view task of the last finished Ask (0: none)
        # While outcomeReady is handled: the LIVE task of that answer (still open; NO_TASK otherwise).
        self.finishing_task: LiveTask = NO_TASK
        self._context = context
        self._blocked = blocked
        self._calendars = dict(calendars or {})
        self._monotonic = monotonic
        self._stop = threading.Event()
        self._bridge = _AskBridge(self)
        queued = Qt.ConnectionType.QueuedConnection
        self._bridge.checked.connect(self._on_checked, queued)
        self._bridge.stage.connect(self._on_stage, queued)
        self._bridge.planned.connect(self._on_planned, queued)
        self._bridge.words.connect(self._on_words, queued)
        self._worker: _AskWorker | None = None
        self._side: _AskWorker | None = None   # run_side's own thread, from its first job on
        self._seq = 0
        self._running: _Running | None = None
        self.ready: Any = None                 # planner.Readiness of the last check (None before it)
        self.caps: Any = None                  # usage.CapCheck after the last check or Ask
        self.caps_at = -math.inf               # monotonic time of the last ``caps`` (offers re-check stale ones, R13)
        self.mail_needs: list[MailNeed] = []
        self._limit_message = ""               # the Claude plan's own limit, until a run succeeds
        self._answered = False                 # the status line shows an answer (not the idle hint)
        self._notice_until = 0.0               # monotonic: a refused click's words stay on the status line until then
        self._tick = QTimer(self)
        self._tick.setInterval(_TICK_MS)
        self._tick.timeout.connect(self._show_stage)
        self._line: list[_Waiting] = []        # words that wait behind what the bar holds (memory only, never logged)
        self._next_spoken = False              # the question the bar holds (bar.held) was said, not typed
        self._next_due = 0.0                   # monotonic: it is asked from then on
        self._next_wait: Callable[[], bool] = lambda: False    # the app: Jarvis still speaks, or the owner does
        self._next_timer = QTimer(self)
        self._next_timer.setInterval(_NEXT_TICK_MS)
        self._next_timer.timeout.connect(self._ask_held)
        self._sweep = QTimer(self)             # Claude Code started ahead: recycled, replaced (only with the seam)
        self._sweep.setInterval(int(ask_prestart.SWEEP_EVERY_S * 1000))
        self._sweep.timeout.connect(self._on_sweep)
        self._read_ahead_at = -math.inf        # monotonic time of the last read ahead
        # What the bound bar shows (replayed on the other bar by set_bar): its status line - ("status", text, tone,
        # keep_link, the HUD's words or None) or ("hint", text, tooltip) - and its meta line.
        self._shown: tuple = ("status", CHECKING_TEXT, hud.TONE_IDLE, False, None)
        self._meta_text = DEFAULT_META
        self._bind(bar)
        bar.set_status(CHECKING_TEXT, hud.TONE_IDLE)
        bar.set_meta(self._meta_text)

    def set_agent_gate(self, gate: Callable[[str], bool] | None) -> None:
        """While the agent is on: ``gate(words)`` is asked first for what is typed; True: it was taken (see the module
        docs). It has them with a paste's line breaks (_lines_of)."""
        self._agent_gate = gate

    def set_settings_gate(self, gate: Callable[[str], bool] | None) -> None:
        """``gate(words)`` is asked first for SPOKEN words (see the module docs); True: the card answered them and nothing
        else happens - never a change, never an Undo."""
        self._settings_gate = gate

    def set_coder_gate(self, gate: Callable[[str], bool] | None) -> None:
        """``gate(words)`` is asked first for SPOKEN words only, while a coding job runs (coder_ui.CoderUi.take_spoken);
        True: the job took them ("stop the job", "backtrack") or answered that a card needs a click. Typed words never
        come here."""
        self._coder_gate = gate

    def set_next_up_gate(self, gate: Callable[[str, bool], bool] | None) -> None:
        """``gate(words, spoken)`` is asked for typed or spoken words before any shortcut or planner run (see the module docs); True:
        the words were a clear Later or Schedule of one NEXT UP row (or the Undo of the last) and the app answered them. It is
        the board button's own path: voice approves nothing here and undoes nothing."""
        self._next_up_gate = gate

    def set_instant(self, take: Callable[[str, bool], bool] | None) -> None:
        """While [instant] is on: ``take(words, spoken)`` is asked before the planner (see the module docs); True: Jarvis
        answered it himself."""
        self._instant = take

    def submit_claude(self, text: str, spoken: bool = False) -> None:
        """``text`` the normal way, Jarvis's own answers left out (a network answer that could not be had): the
        shortcuts, the desktop, the planner - exactly as with [instant] off."""
        self._instant_skip, self._spoken_now = True, bool(spoken)
        try:
            self.submit(text)
        finally:
            self._instant_skip, self._spoken_now = False, False

    def _lines_of(self, text: str) -> str:
        """While the agent is on: ``text`` (submitted, whitespace collapsed) with the line breaks the bar's field holds
        (a paste keeps them: hud.CommandBar.raw_text), when the field holds those words; else ``text``. A task's reading
        of what they ask for at once is all that sees them (agent.owner): what follows a break is pasted. Off: ``text``,
        and nothing is read."""
        if self._agent_gate is None:
            return text
        raw = getattr(self.bar, "raw_text", None)
        lines = kept_lines(raw()) if callable(raw) else ""
        return lines if lines != text and lines.lstrip("\n").replace("\n", " ") == text else text

    # ---- the bar (the window's, or the desktop HUD's while it shows) -------------------------------

    def set_bar(self, bar: hud.CommandBar) -> None:
        """Bind Ask to ``bar`` (SPEC 8.3): the window's command bar, or the desktop HUD's while Jarvis is on the HUD
        (the app calls this as the HUD comes and goes). From now on that bar's Enter, Cancel and Esc, link and Esc in
        an empty field reach this controller and the other bar's no longer do - one bar is bound at a time - and
        ``bar`` shows what Ask shows now: running or not (with Cancel as it is), the status line, the meta line and the
        link. On the HUD's bar a finished request's answer is Jarvis's own words for where it is (HUD_IN_APPROVALS,
        HUD_IN_WINDOW), or a plain answer's own words when they showed there as they were written."""
        old = self.bar
        if bar is None or bar is old:
            return
        self._unbind(old)
        self.bar = bar
        self._bind(bar)
        held = old.held()
        if held:                               # the next question comes along; a draft there is never replaced
            old.clear_input()
            if bar.text():
                self._line.insert(0, _Waiting(held, self._next_spoken))
                self._next_timer.start()
            else:
                self._put_next(held, self._next_spoken)
        running = self._running
        bar.set_running(running is not None)
        if running is not None and running.cancel_requested:
            bar.set_cancel_enabled(False)
        self._replay()
        self._update_link()
        logger.info("Ask: the %s bar is bound", "desktop HUD's" if bar.is_hud() else "window's")

    def _bind(self, bar: hud.CommandBar) -> None:
        bar.submitted.connect(self.submit)
        bar.nextRequested.connect(self._on_next_typed)
        bar.heldReplaced.connect(self._on_held_replaced)
        bar.cancelRequested.connect(self.cancel)
        bar.linkClicked.connect(self._on_link)
        bar.statusDismissed.connect(self._show_idle)
        bar.typingChanged.connect(self._on_typing)

    def _unbind(self, bar: hud.CommandBar) -> None:
        for signal, slot in ((bar.submitted, self.submit), (bar.nextRequested, self._on_next_typed),
                             (bar.heldReplaced, self._on_held_replaced),
                             (bar.cancelRequested, self.cancel),
                             (bar.linkClicked, self._on_link), (bar.statusDismissed, self._show_idle),
                             (bar.typingChanged, self._on_typing)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):   # not connected (or the bar is gone): nothing to let go of
                pass

    def _replay(self) -> None:
        """The bound bar shows what Ask showed last: its status line (on the HUD's bar in the HUD's words) and meta."""
        kind, *rest = self._shown
        if kind == "hint":
            text, tooltip = rest
            self.bar.set_hint(text, tooltip=tooltip)
        else:
            text, tone, keep_link, hud_text = rest
            self.bar.set_status(self._words(text, hud_text), tone, keep_link=keep_link)
        self.bar.set_meta(self._meta_text)

    def _words(self, text: str, hud_text: str | None) -> str:
        """``text``, or on the desktop HUD's bar ``hud_text`` when there is one (Jarvis's own words for it)."""
        return hud_text if hud_text is not None and self.bar.is_hud() else text

    def _put_status(self, text: str, tone: str, *, keep_link: bool = False, hud_text: str | None = None) -> None:
        self._shown = ("status", text, tone, keep_link, hud_text)
        self.bar.set_status(self._words(text, hud_text), tone, keep_link=keep_link)

    def _put_hint(self, text: str, tooltip: str = "") -> None:
        self._shown = ("hint", text, tooltip)
        self.bar.set_hint(text, tooltip=tooltip)

    def _put_meta(self, text: str) -> None:
        self._meta_text = text
        self.bar.set_meta(text)

    # ---- lifecycle ----------------------------------------------------------------------------

    def start(self) -> None:
        """The ask thread, then a readiness check on it (no model request)."""
        if self._worker is None and not self._stop.is_set():
            self._worker = _AskWorker(self.planner, self._bridge, self._stop, self._read_mail_needs,
                                      background=self._background_task)
            logger.info("Ask Jarvis is on (model %s; planner runs an hour: %s, a day: %s)",
                        self.config.ask.model, cap_words(self.config.ask.max_per_hour),
                        cap_words(self.config.ask.max_per_day))
            if self._prepares_ahead():
                self._sweep.start()
        self.refresh()

    def refresh(self, full: bool = True) -> None:
        """Check Claude Code (``full``; it runs only --version, --help and auth status, and only when the
        last check failed) and which accounts' mail can be read, on the ask thread after anything queued."""
        if self._worker is not None and not self._stop.is_set():
            self._worker.put(_CheckJob(self._seq, full))

    def run_side(self, call: Callable[[], None]) -> bool:
        """``call()`` on a thread beside the ask thread, one at a time: an Ask sent meanwhile is not held up by it. The
        briefing rundown's one run (rundown_ui). False when there is no ask thread (Jarvis is closing, or Ask never
        started): the caller runs it elsewhere or not at all."""
        if self._worker is None or self._stop.is_set() or not self._worker.is_alive():
            return False
        if self._side is None:
            self._side = _AskWorker(self.planner, self._bridge, self._stop, self._read_mail_needs, name="ask-side")
        self._side.put(_SideJob(call))
        return True

    @property
    def usage(self) -> Any:
        """The planner's UsageLog (ask/usage.py), or None: every Claude run counts in it, the rundown's too."""
        return getattr(self.planner, "usage", None)

    def shutdown(self) -> None:
        running, self._running = self._running, None
        if running is not None:
            running.cancel.set()   # the CLI is killed within a second; its Job Object goes with the app
            logger.info("Ask cancelled (app closed); nothing was proposed")
            running.task.finish(STATUS_CANCELLED, summary="Jarvis closed")
        self._stop.set()
        self._tick.stop()
        self._next_timer.stop()
        self._sweep.stop()
        for worker in (self._worker, self._side):
            if worker is not None:
                worker.stop()
        closing = getattr(self.planner, "prestart_shutdown", None)
        if callable(closing):
            try:
                closing()          # what waits ahead of the question is killed; nothing starts after this
            except Exception as exc:  # noqa: BLE001 - shutting down goes on
                logger.warning("Ask: what was started ahead could not be closed (%s)", type(exc).__name__)

    def forget_desktop_ahead(self) -> None:
        """Desktop was turned off: no Claude Code waits for a desktop request any more (on the ask thread, in turn)."""
        if self._worker is not None and not self._stop.is_set() and self._prepares_ahead():
            self._worker.put(_AheadJob("prestart_forget_desktop"))

    def _prepares_ahead(self) -> bool:
        """The planner has a prestart seam (the app's real one; a test's only when it asks)."""
        return getattr(getattr(self.planner, "engine", None), "prestart", None) is not None

    def _on_sweep(self) -> None:
        if self._worker is not None and not self._stop.is_set() and self._running is None:
            self._worker.put(_AheadJob("prestart_sweep"))

    def _on_typing(self, typing: bool) -> None:
        """The owner starts typing: the calendars an Ask would read are read now, on the ask thread (a request sent
        meanwhile waits for them there, and then needs no read of its own)."""
        if not typing or self._worker is None or self._stop.is_set() or self._running is not None:
            return
        now = self._monotonic()
        if self._prepares_ahead() and now - self._read_ahead_at >= READ_AHEAD_EVERY_S:
            self._read_ahead_at = now
            self._worker.put(_AheadJob("read_ahead"))

    def note_listening(self) -> None:
        """The microphone opens (the talk key, "Hey Jarvis"): the question is coming, so the calendars it would read are
        read now, behind the listening - as when the owner starts typing (``_on_typing``): on the ask thread, at most
        every READ_AHEAD_EVERY_S, and a read still fresh (GoogleSources.recent_event_briefs) makes no request at all."""
        self._on_typing(True)

    @property
    def busy(self) -> bool:
        return self._running is not None

    @property
    def task_id(self) -> int:
        """The running Ask's LIVE view task id (0 when idle or without the LIVE view)."""
        return self._running.task.id if self._running is not None else 0

    def caps_age(self) -> float:
        """Seconds since ``caps`` was last updated (infinite before the first check; R13)."""
        return self._monotonic() - self.caps_at if self.caps is not None else math.inf

    @property
    def running_mode(self) -> str:
        """The running request's planner mode (ask.modes.MODE_MEETING ...; "" for an Ask or when idle)."""
        return self._running.mode if self._running is not None else ""

    @property
    def running_kind(self) -> str:
        """The running request's LIVE task kind: live.TASK_WEB for "web:" (web research only),
        live.TASK_ASK otherwise; "" when idle."""
        return self._running.kind if self._running is not None else ""

    def stage(self) -> str:
        """The running Ask's planner.STAGE_* ("" when idle)."""
        return self._running.stage if self._running is not None else ""

    def join(self, timeout: float) -> None:
        """Tests: wait for the ask thread (and the side thread) to end after shutdown()."""
        for worker in (self._worker, self._side):
            if worker is not None:
                worker.join(timeout)

    # ---- one Ask --------------------------------------------------------------------------------

    def submit(self, text: str) -> None:
        text = " ".join((text or "").split())
        if self._stop.is_set():
            return
        if text:
            self.requests += 1
        held = self.bar.held()                # (Enter on the held question itself: it is its turn)
        self.out_of_turn = not self._in_turn and held != text and (bool(held) or self._next_index() >= 0)
        lines = self._lines_of(text)
        self._typed_lines = (text, lines) if lines != text else ("", "")
        if (text and getattr(self, "_spoken_now", False) and self._coder_gate is not None
                and self._coder_gate(text)):
            logger.info("Ask: spoken words taken by the coding job")
            self.bar.take_request(text)
            return
        if text and self._agent_gate is not None and self._agent_gate(lines):
            logger.info("Ask: typed words went to the running task")
            self.bar.take_request(text)        # taken: the words leave the bar (Up brings them back)
            return
        if (text and getattr(self, "_spoken_now", False) and self._settings_gate is not None
                and self._settings_gate(text)):
            logger.info("Ask: spoken words answered by the settings card (nothing was done)")
            self.bar.take_request(text)
            return
        found = NO_ROUTE
        forced_local = local_llm.forced_question(text) is not None    # "local:" too: the model on this PC only
        if (text and self._next_up_gate is not None and forced_question(text) is None and not forced_local):
            try:
                taken = bool(self._next_up_gate(text, bool(getattr(self, "_spoken_now", False))))
            except Exception as exc:  # noqa: BLE001 - what the list can't answer is Ask's, as before
                logger.warning("Ask: the Next up list's own words failed (%s)", type(exc).__name__)
                taken = False
            if taken:
                logger.info("Ask: answered by the Next up list (no planner run)")
                self.bar.take_request(text)    # taken: the words leave the bar
                return
        if text and forced_question(text) is None and not forced_local:   # "web:" always wins over a shortcut
            found = self._route(text)
            if found.kind in MEMORY_ROUTES:
                logger.info("Ask: a typed %s shortcut (no planner run)", found.kind)
                self.bar.take_request(text)   # taken: the words leave the bar (the app shows them)
                self.memoryRequested.emit(found, text)
                return
            if found.kind == ROUTE_FOLLOWUPS:
                logger.info("Ask: a typed %s shortcut (no planner run)", found.kind)
                self.bar.take_request(text)
                self.followupsRequested.emit(text)
                return
            if found.kind == ROUTE_BRIEFING:
                logger.info("Ask: a typed %s shortcut (no planner run)", found.kind)
                self.bar.take_request(text)
                self.briefingRequested.emit(text)
                return
            if found.kind == ROUTE_CAPTURE:
                logger.info("Ask: a typed %s shortcut", found.kind)
                self.bar.take_request(text)
                self.captureRequested.emit(found.payload)
                return
            if found.kind == ROUTE_SETTING:
                # "turn animations back on": the app shows the recipe's card and carries it out at once ([autonomy]
                # settings; Startup apps and Clear Temp wait for a click).
                # ("my screen is too bright": the payload is settings_pick.PICK - Claude only picks the recipe id.)
                logger.info("Ask: a typed %s shortcut (%s)", found.kind,
                            "a recipe pick" if found.payload == "pick" else "no planner run")
                self.bar.take_request(text)
                self.settingRequested.emit(found.payload, found.part, text)
                return
            if found.kind == ROUTE_CODE:
                # "code: <task>" / "add dark mode to my planner app": the app shows its project picker; only a click starts.
                logger.info("Ask: a typed %s shortcut (no planner run)", found.kind)
                self.bar.take_request(text)
                self.codeRequested.emit(found.payload, found.part, text)
                return
            if found.kind == ROUTE_STANDING:
                # "agent: ..." / "rule: ..." (set up from the owner's own sentence) or "run <name>": the app's.
                logger.info("Ask: a typed %s shortcut (%s)", found.kind, found.part)
                self.bar.take_request(text)
                self.standingRequested.emit(found.part, found.payload)
                return
        if found.kind == ROUTE_PLAN:
            logger.info("Ask: a typed %s shortcut", found.kind)
            self.submit_mode(ModeRequest(MODE_PLAN, ORIGIN_TYPED, typed=found.payload, part=found.part,
                                         typed_route=True), text)
            return
        if found.kind == ROUTE_PREP:   # the words only pick the meeting: they never reach Claude
            logger.info("Ask: a typed %s shortcut", found.kind)
            self.submit_mode(ModeRequest(MODE_PREP, ORIGIN_TYPED, target=found.payload, typed_route=True), text)
            return
        if (text and self._instant is not None and not self._instant_skip and forced_question(text) is None
                and not forced_local):
            try:
                taken = bool(self._instant(text, bool(getattr(self, "_spoken_now", False))))
            except Exception as exc:  # noqa: BLE001 - what Jarvis can't answer himself is Claude's, as before
                logger.warning("Ask: an instant answer failed (%s)", type(exc).__name__)
                taken = False
            if taken:
                logger.info("Ask: answered by Jarvis himself (no planner run)")
                self.bar.take_request(text)    # taken: the words leave the bar (Up brings them back)
                return
        if found.kind == ROUTE_DESKTOP and self._desktop_request is not None:
            self._submit_desktop(text)
            return
        if self._running is not None:
            if text:
                self.keep_next(text, bool(getattr(self, "_spoken_now", False)))
            else:
                self._status(BUSY_TEXT if self._running.cancel_requested else PLANNING_TEXT, hud.TONE_WARN)
            return
        if not text:
            self._status(EMPTY_TEXT, hud.TONE_WARN)
            return
        reason = self._blocked()
        if reason:
            self.keep_in_box(text)               # typed: they are there; said: they go there
            self._status(reason, hud.TONE_WARN)
            return
        if self._worker is None:
            self.start()
        assert self._worker is not None
        briefing, page_ids = self._context()
        self._seq += 1
        kind = TASK_WEB if forced_question(text) is not None else TASK_ASK
        # What was said before this request (its own words join the conversation with askStarted): an
        # Ask's only - web research gets none.
        earlier = self._earlier() if kind == TASK_ASK else ()
        task = _request_task(self.live, text, briefing, kind=kind,
                             memory=self._memory_given(text[:COMMAND_CAP]) if kind == TASK_ASK else None,
                             conversation=len(conversation_exchanges(earlier))
                             if kind == TASK_ASK and self._conversation is not None else None,
                             spoken=getattr(self, "_spoken_now", False))
        running = _Running(self._seq, threading.Event(), self._monotonic(), task=task, kind=kind, words=text,
                           bar=self.bar, lines=lines if lines != text else "")
        self._running = running
        logger.info("Ask %d started", running.seq)
        self._worker.put(_PlanJob(running.seq, text, briefing, tuple(page_ids), running.cancel,
                                  live=task if task is not NO_TASK else None, conversation=earlier,
                                  followups=self._followups_given(text) if kind == TASK_ASK else None))
        self.bar.take_request(text)          # accepted: the words leave the bar at once (Up brings them back)
        self.askStarted.emit(running.seq, text)
        self.bar.set_running(True)
        self._put_meta(RUNNING_META)
        self._notice_until = 0.0
        self._show_stage()
        self._tick.start()
        # busyChanged(True) waits for the first stage: an Ask the planner refuses (Claude Code
        # missing or signed out, a limit) never pauses the briefing.

    def submit_spoken(self, text: str) -> None:
        """What the owner said with the talk key (talk_ui), exactly as typed words: the same routes and gates (a
        running task's gate, the shortcuts, the planner), so a card still needs a click - voice never approves or
        undoes. Only the LIVE view's "Your request" says "You said". Logged by its length, never its words."""
        logger.info("Ask: spoken words (%d characters)", len(text or ""))
        self._spoken_now = True
        try:
            self.submit(text)
        finally:
            self._spoken_now = False

    # ---- the next question (typed or said while a request runs) -------------------------------------

    def set_next_wait(self, waits: Callable[[], bool]) -> None:
        """``waits()`` True: the held question is not asked yet (the app: Jarvis still says the last answer)."""
        self._next_wait = waits

    def _on_next_typed(self, text: str) -> None:
        """Enter while a request runs: the bar holds its words as the next question."""
        self._next_spoken = False
        if _never_next(text):
            self.bar.release()
            self._notice(KEPT_TEXT)
            return
        logger.info("Ask: words typed while a request runs are held as the next question")
        index = self._next_index()
        if index < 0:
            self._notice(NEXT_TEXT)
            return
        self.bar.release()                     # one that came before it is still first: the bar shows that one
        self._line.append(_Waiting(text))
        first = self._line.pop(index)
        self._put_next(first.text, first.spoken)
        self._notice(LATER_TEXT)

    def keep_next(self, text: str, spoken: bool = False) -> None:
        """``text`` came while a request runs (said, or a shortcut that ended up here): the next question, in the
        bar where the owner sees it. While the bar holds other words (a question already waiting, a draft) it waits
        in line behind them (``_line``): two questions are never made one, and a draft is never sent."""
        if _never_next(text):                  # said to what is on screen now: nothing to ask later
            self._notice(PLANNING_TEXT, hud.TONE_WARN)
            return
        if self.bar.text() in ("", text):
            self._put_next(text, spoken)
            self._notice(NEXT_TEXT)
        else:
            later = bool(self.bar.held()) or self._next_index() >= 0
            self._line.append(_Waiting(text, spoken))
            self._next_timer.start()           # an empty bar shows it
            self._notice(LATER_TEXT if later else NEXT_TEXT)
        logger.info("Ask: words (%s) that came while a request runs wait to be asked next",
                    "said" if spoken else "typed")

    def _next_index(self) -> int:
        """Where the line's first question to ask is (-1: none; the rest are words for the owner's Enter)."""
        return next((i for i, waiting in enumerate(self._line) if waiting.ask), -1)

    def _put_next(self, text: str, spoken: bool) -> None:
        if self.bar.text() != text:
            self.bar.set_text(text)
        self._next_spoken = spoken
        self.bar.hold()

    def keep_in_box(self, text: str) -> None:
        """Words that can't be asked now go into the bar as a draft, for the owner's Enter - once it is empty: a
        desktop request being looked up is still there, and must leave as it was typed."""
        if not text or self.bar.text() == text:
            return
        if self.bar.text():
            self._line.append(_Waiting(text, ask=False))
            self._next_timer.start()
        else:
            self.bar.set_text(text)

    def _on_held_replaced(self, text: str) -> None:
        """Other words came into the bar over the next question (New rule, Find's "Ask Jarvis", another question typed
        right behind it): it still comes next."""
        self._line.insert(0, _Waiting(text, self._next_spoken))
        self._next_timer.start()

    def _let_go(self) -> None:
        """Nothing that waits is asked by itself any more: it waits for the owner's Enter, one after the other in the
        bar (each comes once the bar is empty, so none is mixed into another or into a draft)."""
        self.bar.release()
        self._line = [dataclasses.replace(waiting, ask=False) for waiting in self._line]

    def _notice(self, text: str, tone: str = hud.TONE_DONE) -> None:
        """``text`` on the status line for NOTICE_S seconds (the running request's stage comes back then)."""
        self._status(text, tone)
        self._notice_until = self._monotonic() + NOTICE_S

    @staticmethod
    def _next_may_follow(running: _Running, outcome: Any) -> bool:
        """What waits may be asked by itself after this request: after a whole answer or a Cancel (what waits then came
        after it), never after a failure, a question back or a task's start. A run the owner did not type or say (a
        meeting's summary, a draft or brief Jarvis makes on his own, a click) has no say in it."""
        if running.cancel_requested or outcome.kind == CANCELLED or not running.typed:
            return True
        no_run = bool(getattr(outcome, "note_kind", "")) and getattr(outcome, "brief", None) is None   # "Which meeting?"
        return bool(outcome.ok and not outcome.question and not say_asks(outcome.say) and not no_run
                    and not getattr(outcome, "agent_task", "") and not getattr(outcome, "doc_job", ""))

    def _ask_held(self) -> None:
        """The turn of what waits: once nothing runs, the last answer has shown for a moment and was said, the bar's
        held question is asked, then the line's, one at a time. Meanwhile an empty bar shows the line's next one."""
        if self._stop.is_set() or not (self.bar.held() or self._line):
            self._next_timer.stop()
            return
        if self._line and not self.bar.text():
            waiting = self._line.pop(0)
            if waiting.ask:
                self._put_next(waiting.text, waiting.spoken)
            else:
                self.bar.set_text(waiting.text)
        if self._running is not None:
            return                             # its end sets when the next one is due
        now = self._monotonic()
        if now < self._next_due or (now < self._next_due + NEXT_WAIT_MAX_S and self._next_wait()):
            return
        index = self._next_index()
        if not self.bar.held() and index < 0:
            return                             # only words for the owner's Enter wait for the bar
        reason = self._blocked()
        if reason:                             # a task started meanwhile (the words are not its answer), a sign-in ...
            self._let_go()
            self._status(reason, hud.TONE_WARN)
            return
        if self.bar.held():
            text, spoken = self.bar.held(), self._next_spoken
            self.bar.release()
        else:
            waiting = self._line.pop(index)
            text, spoken = waiting.text, waiting.spoken
        self._next_due = now + NEXT_PAUSE_S    # a shortcut's answer (no run) shows for a moment too
        logger.info("Ask: a question that waited is asked now")
        self._in_turn = True
        try:
            if spoken:
                self.submit_spoken(text)
            else:
                self.submit(text)
        finally:
            self._in_turn = False

    def talk_status(self, text: str, tone: str, *, hud_text: str | None = None) -> None:
        """A talk's state on the status line (talk_ui: listening, understanding, what is missing first); on the
        desktop HUD's bar ``hud_text`` when given."""
        self._put_status(text, tone, hud_text=hud_text)

    def submit_mode(self, request: ModeRequest, words: str) -> bool:
        """A planner mode run (the productivity bundle: a typed "plan my day", or a click on an offer):
        the same stop / busy / blocked guards as an Ask, then planner.plan_mode() on the ask thread.
        ``words``: what the owner typed (or the link's words for a click), shown as "Your request" and
        in the conversation; never logged. A typed run (``request.typed_route``) takes its words out of
        the bar as it starts; a click-started one never touches the bar (R23). False when it did not
        start (the status line says why, and keeps saying so for NOTICE_S seconds; nothing is queued,
        and the bar keeps its words)."""
        if self._stop.is_set():
            return False
        if self._running is not None:
            if request.typed_route:
                self.keep_next(words, bool(getattr(self, "_spoken_now", False)))
            else:
                self._status(CHOICE_BUSY_TEXT if request.origin == ORIGIN_CHOICE else CLICK_BUSY_TEXT, hud.TONE_WARN)
                self._notice_until = self._monotonic() + NOTICE_S   # the 1 s tick does not overwrite it
            return False
        reason = self._blocked()
        if reason:
            if request.typed_route:
                self.keep_in_box(words)
            self._status(reason, hud.TONE_WARN)
            return False
        if self._worker is None:
            self.start()
        assert self._worker is not None
        briefing, page_ids = self._context()
        try:
            inputs = self._mode_inputs()
        except Exception as exc:  # noqa: BLE001 - the plan goes on without the app's list
            logger.warning("Ask: the to-dos for a %s run could not be read (%s)", request.mode, type(exc).__name__)
            inputs = ModeInputs()
        self._seq += 1
        kind = MODE_TASKS.get(request.mode, TASK_ASK)
        # A mode's notes are the newest that fit (it has no command to pick them by); a summary or a desktop
        # plan gets none.
        task = _mode_task(self.live, request, words, kind=kind,
                          memory=None if request.mode in (MODE_MEETING, MODE_DESKTOP, MODE_CAPTURE, MODE_REVISE)
                          else self._memory_given(request.typed[:COMMAND_CAP] if request.mode == MODE_DOC else ""))
        last, lines = self._typed_lines          # a desktop request typed here: its line breaks, for a task (agent on)
        running = _Running(self._seq, threading.Event(), self._monotonic(), task=task, kind=kind,
                           typed=request.typed_route, mode=request.mode, words=words if request.typed_route else "",
                           bar=self.bar, lines=lines if request.typed_route and last and last == words else "")
        self._running = running
        logger.info("Ask %d started (mode %s, %s)", running.seq, request.mode, request.origin)
        self._worker.put(_ModeJob(running.seq, request, inputs, briefing, tuple(page_ids), running.cancel,
                                  live=task if task is not NO_TASK else None))
        if request.typed_route:
            self.bar.take_request(words)     # typed: its words leave the bar at once; a click never touches it
        self.askStarted.emit(running.seq, words)
        self.bar.set_running(True)
        self._put_meta(RUNNING_META)
        self._notice_until = 0.0
        self._show_stage()
        self._tick.start()
        return True

    def _submit_desktop(self, text: str) -> None:
        """A typed desktop request (ROUTE_DESKTOP, SPEC 3): busy first (nothing switches while a request runs), then
        the app's side - from the window's bar onto the HUD, where the request continues on the desktop thread; the
        app answers a local route there and later hands ONE desktop planner run's job to ``submit_mode`` itself (None
        comes back here) - or, when it hands a job back at once, ONE desktop planner run (MODE_DESKTOP) with it,
        typed in the bar now bound (the HUD's). Never logged: the words."""
        if self._running is not None:
            self.keep_next(text, bool(getattr(self, "_spoken_now", False)))
            return
        logger.info("Ask: a typed %s request", ROUTE_DESKTOP)
        try:
            job = self._desktop_request(text) if self._desktop_request is not None else None
        except Exception as exc:  # noqa: BLE001 - a desktop request must never take the app down
            logger.warning("Ask: the desktop request could not be set up (%s)", type(exc).__name__)
            self._status(DESKTOP_NOT_NOW_TEXT, hud.TONE_WARN)
            return
        if job is None:
            return                                    # answered on this PC, or it could not go onto the desktop
        self.submit_mode(ModeRequest(MODE_DESKTOP, ORIGIN_TYPED, typed=text, typed_route=True, payload=job), text)

    def _route(self, text: str) -> Any:
        try:
            return route(text, self._route_flags())
        except Exception as exc:  # noqa: BLE001 - a shortcut that can't be read is a normal Ask
            logger.warning("Ask: a typed shortcut could not be read (%s)", type(exc).__name__)
            return NO_ROUTE

    def _memory_given(self, command: str) -> tuple[Sequence[str], int] | None:
        """(the notes the planner gets for ``command``, how many were left out) for "Your request"; None
        while off."""
        if self._memory is None:
            return None
        try:
            return self._memory(command)
        except Exception:  # noqa: BLE001 - only what the LIVE step shows
            return None

    def _followups_given(self, text: str) -> Any:
        """The follow-up list's rows for ``text`` when it is about replies, follow-ups, waiting or owing (else, or when
        they can't be had, None: the Ask goes on without them)."""
        if self._followups is None or not about_followups(text):
            return None
        if not getattr(getattr(self.config, "ask", None), "read_mail", False):   # [ask] read_mail off: no mail list
            return None
        try:
            return self._followups(text)
        except Exception as exc:  # noqa: BLE001 - an Ask without the list is still an Ask
            logger.warning("Ask: the follow-up list could not be read for the request (%s)", type(exc).__name__)
            return None

    def _earlier(self) -> tuple[Any, ...]:
        """What was said before the request being accepted (conversation.Turn, oldest first); () without the
        conversation or when it can't be had (the Ask goes on without it)."""
        if self._conversation is None:
            return ()
        try:
            return tuple(self._conversation())
        except Exception as exc:  # noqa: BLE001 - an Ask without its conversation is still an Ask
            logger.warning("Ask: the conversation could not be read (%s)", type(exc).__name__)
            return ()

    def show_note(self, text: str, tone: str = hud.TONE_DONE, *, hud_text: str | None = None) -> None:
        """A shortcut's answer in the status line (its typed words left the bar when it was taken; ``hud_text``:
        what the desktop HUD's bar says instead - Jarvis's own words, never a note). Never while a request runs
        (the bar belongs to it then)."""
        if self._running is not None or self._stop.is_set():
            return
        self._status(text, tone, hud_text=hud_text)

    def forget_task_meta(self) -> None:
        """The task the last request was handed to did not start (agent_ui): its meta line says nothing of one."""
        self._show_meta()

    def cancel(self) -> None:
        running = self._running
        if running is None:
            self._let_go()                     # Esc while the next question waits for the last answer to be said
            return
        if running.cancel_requested:
            return
        running.cancel_requested = True
        running.cancel.set()
        logger.info("Ask %d: Cancel clicked", running.seq)
        running.task.note("Cancel clicked")
        self._let_go()                         # Stop means stop: what waited is not asked by itself (it stays there)
        self.bar.set_cancel_enabled(False)
        self._status(CANCELLING_TEXT, hud.TONE_WORKING)
        self.askStopping.emit(running.seq)

    def _on_stage(self, seq: int, stage: str) -> None:
        running = self._running
        if running is None or seq != running.seq or running.cancel_requested:
            return
        running.stage = stage
        if not running.busy_sent:
            running.busy_sent = True
            self.busyChanged.emit(True)
        self._show_stage()

    def _on_words(self, seq: int, number: int, text: str, complete: bool, mail: bool) -> None:
        """The say so far: a Cancel, a closing app or another request's seq and nothing shows any more."""
        running = self._running
        if running is None or seq != running.seq or running.cancel_requested or running.mode or self._stop.is_set():
            return
        running.said = ask_say_shown(text, complete=complete, read_mail=mail)
        self.sayWritten.emit(seq, number, text, running.said, complete, mail)
        if self.bar.is_hud():
            self._show_stage()

    def _show_stage(self) -> None:
        running = self._running
        if running is None or running.cancel_requested:
            return
        if self._monotonic() < self._notice_until:   # a refused click's words stay a few seconds
            return
        if running.said and self.bar.is_hud():       # the HUD's caption line: Jarvis's words as they are written
            self._status(running.said, hud.TONE_DONE)
            return
        if running.mode:   # "Planning your day... 9 s" from the click on (the meta line: Esc cancels)
            text = f"{MODE_STATUS.get(running.mode, STARTING_TEXT)} {round(self._monotonic() - running.started)} s"
            self._status(text, hud.TONE_WORKING)
            return
        text = STAGE_TEXTS.get(running.stage, STARTING_TEXT)
        if running.stage in _TIMED_STAGES:
            text += f" {round(self._monotonic() - running.started)} s"
        self._status(text, hud.TONE_WORKING)

    def _on_planned(self, seq: int, outcome: Any) -> None:
        running = self._running
        if running is None or seq != running.seq:
            return   # cancelled and replaced, or the app is closing
        self._running = None
        if running.lines and getattr(outcome, "agent_task", ""):
            outcome = _with_lines(outcome, running.lines)
        self._tick.stop()
        self._notice_until = 0.0
        self.bar.set_running(False)
        if self.bar.held() or self._line:
            if self._next_may_follow(running, outcome):
                self._next_due = self._monotonic() + NEXT_PAUSE_S
                self._next_timer.start()
            else:
                self._let_go()                 # the words stay in the bar for the owner's Enter
        if outcome.caps is not None:
            self.caps = outcome.caps
            self.caps_at = self._monotonic()
        if (running.cancel_requested or outcome.kind == CANCELLED) and not _desktop_acted(outcome):
            logger.info("Ask %d: cancelled; nothing was proposed", seq)
            self._finish_task(running.task, outcome, cancelled=True)
            self._status(CANCELLED_TEXT, hud.TONE_IDLE)
            self._show_meta()
            if running.busy_sent:
                self.busyChanged.emit(False)
            self.askCancelled.emit(seq)
            self._update_chip()
            return
        if outcome.ok:
            self._limit_message = ""
            keep_link = bool(outcome.mail_needed) and any(need.alias == outcome.mail_needed for need in self.mail_needs)
            # A mode with no run is amber, but a brief of Jarvis's own is an answer (it stays as done).
            soft = (outcome.question and not outcome.cards) or (bool(getattr(outcome, "note_kind", ""))
                                                                and getattr(outcome, "brief", None) is None)
            tone = hud.TONE_WARN if soft else hud.TONE_DONE
            if getattr(outcome, "mode", "") == MODE_DESKTOP and getattr(outcome, "agent_task", ""):
                tone = hud.TONE_DONE           # handed to a task: Jarvis's own words say so
            elif getattr(outcome, "mode", "") == MODE_DESKTOP:
                # A desktop plan: Jarvis's own words for it and what came of it - amber only while a step needs the
                # owner's OK on a card, coral when it was not done (no step passed, a step refused, failed or
                # stopped: hard rule 17).
                tone = _desktop_tone(outcome)
            # The bar is never touched here: a typed request left it as it started (Up brings it back),
            # and a click-started run never touches what the owner may be typing (R23).
            self._status(self._answer(outcome), tone, keep_link=keep_link,
                         hud_text=self._hud_answer(outcome, bool(running.said)))
        else:
            if outcome.kind == LIMIT:
                self._limit_message = outcome.message
            tone = hud.TONE_WARN if outcome.kind in _SOFT_KINDS else hud.TONE_ERROR
            if running.mode == MODE_DESKTOP:
                tone = hud.TONE_ERROR          # a desktop request not run (a limit, busy ...): coral, never amber
            self._status(outcome.message or "Ask failed; nothing was proposed", tone)
            if running.typed and running.words and not outcome.runs:
                # Refused before any planner run (a limit, Claude Code not ready, web research off):
                # nothing was asked, so the words come back to the empty bar to send again later.
                if not self.bar.give_back(running.words):
                    self.keep_in_box(running.words)        # the next question was typed there meanwhile
        self._show_meta(outcome, web=running.kind == TASK_WEB)
        if running.busy_sent:
            self.busyChanged.emit(False)
        if outcome.ok:
            _cards_step(running.task, outcome, bool(getattr(getattr(self.config, "display", None), "hour24", False)))
        self.finishing_task = running.task
        try:
            self.outcomeReady.emit(outcome)
        finally:
            self.finishing_task = NO_TASK
        self._finish_task(running.task, outcome)
        self._update_chip()
        local = getattr(outcome, "local", None)
        if (not outcome.ok and outcome.kind not in (ask_planner.EMPTY, "busy", ask_planner.LOCAL_OFF,
                                                    ask_planner.LOCAL_NOT_READY, ask_planner.LOCAL_FAILED))                 or (local is not None and not local.forced):
            self.refresh()   # a failed run checks Claude Code again (the planner forgot its readiness), also when
                             # the model on this PC answered in its place
        elif outcome.mail.threads or outcome.search or outcome.message:
            self.refresh(full=False)   # mail was read (or could not be): which accounts may read now

    @quiet(NO_TASK)
    def _background_task(self) -> LiveTask:
        """The LIVE view's rolling "Background reads" task ([live] background), else NO_TASK."""
        live_config = getattr(self.config, "live", None)
        if self.live is None or not getattr(live_config, "background", True):
            return NO_TASK
        return self.live.task(TASK_BACKGROUND, BACKGROUND_TITLE, compact=True, key=BACKGROUND_KEY)

    def _finish_task(self, task: LiveTask, outcome: Any, *, cancelled: bool = False) -> None:
        """The Ask's LIVE view task ends as its outcome did (the steps still running end with it)."""
        if task is NO_TASK:
            return
        status, summary = _finish_words(outcome, cancelled=cancelled)
        task.finish(status, summary=summary)
        self.last_task_id = task.id

    @staticmethod
    def _answer(outcome: Any) -> str:
        """The planner's words and Jarvis's own note as a sentence of its own (never in brackets).
        With nothing to decide the note comes first: it says what to do (and survives a cut). A web
        research's answer keeps its [n] source marks (the JARVIS tab numbers the sources). A planner
        mode that did not run (``note_kind``) shows only Jarvis's own words."""
        if getattr(outcome, "mode", "") == MODE_PREP and getattr(outcome, "brief", None) is not None:
            from .persona import PREP_READY_STATUS

            return outcome.message if getattr(outcome, "note_kind", "") else PREP_READY_STATUS
        if getattr(outcome, "mode", "") == MODE_MEETING and getattr(outcome, "brief", None) is not None:
            return MEETING_READY_TEXT   # never the title: the summary is on its own screen
        if getattr(outcome, "mode", "") == MODE_DESKTOP:
            return outcome.message      # Jarvis's own words for the checked plan (never Claude's say or question)
        if getattr(outcome, "mode", "") == MODE_REVISE:
            return {ask_planner.REVISE_QUESTION: REVISE_QUESTION_TEXT,
                    ask_planner.REVISE_HELD: REVISE_HELD_TEXT}.get(outcome.kind, REVISE_DONE_TEXT)
        if getattr(outcome, "doc_job", "") and outcome.ok:
            return DOC_HANDOFF_TEXT     # Jarvis's own words: the document run follows with the owner's words
        if getattr(outcome, "mode", "") == MODE_DOC and outcome.ok:
            if outcome.kind == ask_planner.DOC_HELD:
                from .ask.docs_mode import REASON_TEXT

                brief = getattr(outcome, "brief", None)
                reason = brief[1] if isinstance(brief, tuple) and len(brief) > 1 else ""
                return REASON_TEXT.get(reason, "Jarvis held his changes back; nothing waits.")
            if outcome.kind == ask_planner.DOC_QUESTION:
                return outcome.question or outcome.say or NOTHING_TEXT
            return " ".join(part for part in (outcome.say, DOC_DONE_TEXT) if part)
        if getattr(outcome, "note_kind", ""):
            return outcome.message
        # A search that gave nothing is told once: say's sentence for it goes where the note was (what to do first).
        say, note = outcome.say, (outcome.message or "").strip()
        told, sentence = getattr(outcome, "note_said", None) or ("", "")
        if told and sentence and told in note and say.endswith(sentence):
            say, note = say[:-len(sentence)].strip(), note.replace(told, sentence.rstrip("."), 1)
        # The question is asked once: a say that already ends with one stands alone (persona.say_asks).
        asked = say_asks(outcome.say) or (say_asks(say) and bool(outcome.question) and outcome.question in say)
        parts = [part for part in (say, "" if asked else outcome.question) if part]
        if not parts and getattr(outcome, "research", None) is not None:
            parts.append(NO_ANSWER)
        if not parts and not outcome.cards and not sentence:
            parts.append(NOTHING_TEXT + ("." if outcome.message else ""))
        if note:
            note = note[:1].upper() + note[1:]
            note = note if note.endswith((".", "!", "?", ")")) else note + "."
            first = not any(not card.error for card in outcome.cards)
            parts = [note, *parts] if first else [*parts, note]
        return " ".join(parts)

    def _hud_answer(self, outcome: Any, written: bool = False) -> str:
        """A finished request's words on the desktop HUD's bar: where the answer is - HUD_IN_APPROVALS when it proposed
        something (the "N need your OK" chip counts it), else HUD_IN_WINDOW (an answer or a question back, in the
        window's conversation). ``written``: its say was on the caption line as it was written, so a plain answer stays
        there, in the final plan's words. A brief, a meeting's summary and a mode that did not run say what ``_answer``
        says: those are Jarvis's own words already."""
        mode = getattr(outcome, "mode", "")
        if getattr(outcome, "note_kind", "") or mode in (MODE_DESKTOP, MODE_REVISE, MODE_DOC) or (mode in (MODE_PREP,
                                                                                                    MODE_MEETING)
                                                                         and getattr(outcome, "brief", None) is not None):
            return self._answer(outcome)
        if getattr(outcome, "agent_task", "") or getattr(outcome, "doc_job", ""):
            return self._answer(outcome)      # the task's spoken start (or a document's): its work goes on from here
        address = getattr(getattr(self.config, "assistant", None), "address", "sir")
        proposed = any(not card.error for card in outcome.cards)
        if written and not outcome.cards and not getattr(outcome, "question", ""):   # a refused card: not the say
            shown = ask_final_shown(outcome)
            if shown:
                return shown
        return with_address(HUD_IN_APPROVALS if proposed else HUD_IN_WINDOW, address)

    # ---- checks, chip and the idle bar -------------------------------------------------------

    def _on_checked(self, _seq: int, ready: Any, caps: Any, needs: Any) -> None:
        if self._stop.is_set():
            return
        if ready is not None:
            self.ready = ready
        self.caps, self.mail_needs = caps, list(needs or [])
        if caps is not None:
            self.caps_at = self._monotonic()
        self._update_chip()
        self._update_link()
        if self._running is None and not self._answered:
            self._show_idle()

    def _show_idle(self) -> None:
        """The bar with nothing to report: why Ask can't run (Claude Code, a limit), or the hint,
        which folds away (the last answer is put away)."""
        if self._running is not None or self._stop.is_set():
            return
        self._answered = False
        ready = self.ready
        caps = self.caps
        if ready is None:
            self._put_status(CHECKING_TEXT, hud.TONE_IDLE)
        elif not ready.ok:
            self._put_status(ready.message, hud.TONE_WARN)
        elif caps is not None and not caps.allowed:
            self._put_status(caps.message, hud.TONE_WARN)
        elif self._limit_message:
            self._put_status(self._limit_message, hud.TONE_WARN)
        else:
            self._put_hint(IDLE_HINT, f"{IDLE_HINT}.\n{WEB_HINT}." if self._research_on() else "")
        self._show_meta()

    def _research_on(self) -> bool:
        """[research] enabled (web research needs Ask on too, which it is while this bar exists)."""
        return bool(getattr(getattr(self.config, "research", None), "enabled", False))

    def _status(self, text: str, tone: str, *, keep_link: bool = False, hud_text: str | None = None) -> None:
        """The status line says ``text`` (on the desktop HUD's bar ``hud_text`` when given: Jarvis's own words)."""
        self._answered = True
        self._put_status(text, tone, keep_link=keep_link, hud_text=hud_text)

    def _show_meta(self, outcome: Any = None, *, web: bool = False) -> None:
        """The bar's meta line: what the last answer put under ASK, how long it took and the runs
        left this hour; after a web research (or a "web:" request, or the research limit) the web
        research runs left, which the research caps can make fewer."""
        parts: list[str] = []
        report = getattr(outcome, "research", None) if outcome is not None and outcome.ok else None
        if outcome is not None and getattr(outcome, "local", None) is not None:
            parts.append(LOCAL_META)       # the whole time (any Claude run that failed first included) follows
            if not outcome.runs:
                parts.append(f"{outcome.duration_ms / 1000:.1f} s")
        elif outcome is not None and getattr(outcome, "agent_task", ""):
            parts.append(AGENT_META)
        elif report is not None:
            # "2 source cards + 1 proposal under ASK": the sources' Open cards, then the suggestions.
            proposals = research_proposals(outcome)
            words = cards_words(len(report.sources), proposals)
            parts.append(f"{words} under ASK" if report.sources or proposals else words)
        elif outcome is not None and outcome.ok and getattr(outcome, "mode", "") == MODE_PREP:
            parts += _prep_meta(outcome)
        elif outcome is not None and outcome.ok and getattr(outcome, "mode", "") == MODE_MEETING:
            drafts = sum(1 for card in outcome.cards if not card.error)
            parts.append("summary" + (f" + {_plural(drafts, 'follow-up draft')} under ASK" if drafts else ""))
        elif outcome is not None and outcome.ok and getattr(outcome, "mode", "") == MODE_DESKTOP:
            parts += _desktop_meta(outcome)
        elif outcome is not None and outcome.ok:
            cards = sum(1 for card in outcome.cards if not card.error)
            noun = "block" if getattr(outcome, "mode", "") == MODE_PLAN else "proposal"
            if getattr(outcome, "note_kind", ""):
                parts.append("no planner run")
            else:
                parts.append(f"{cards} {noun}{'' if cards == 1 else 's'} under ASK" if cards else f"no {noun}s")
            if outcome.refused:   # a plan's refused blocks are "refused", as ACTIVITY and LIVE say
                parts.append(f"{outcome.refused} {'refused' if noun == 'block' else 'not doable'}")
        if outcome is not None and outcome.runs:
            parts.append(f"{outcome.duration_ms / 1000:.1f} s")
        caps = self.caps
        if caps is not None:
            research_on = self._research_on()
            web = web or report is not None or (outcome is not None
                                                and outcome.kind == ask_planner.RESEARCH_LIMIT)
            research_left = min(caps.left_hour, caps.left_research_hour, caps.left_research_day)
            if research_on and web:
                parts.append(f"{research_left} web research run{'' if research_left == 1 else 's'} left this hour")
            else:
                parts.append("no run limit" if caps.no_hour_limit
                             else f"{caps.left_hour} run{'' if caps.left_hour == 1 else 's'} left this hour")
                if research_on and min(caps.left_research_hour, caps.left_research_day) <= 0:
                    parts.append(RESEARCH_LIMIT_META)
        if not parts:
            parts.append("uses your Claude plan")
        self._put_meta(f" {DOT} ".join(parts))

    def chip(self) -> tuple[str, str]:
        """The ``claude`` chip now: (planner.CHIP_*, tooltip)."""
        if self.ready is None:
            return ask_planner.CHIP_OFF, "Ask Jarvis: checking Claude Code..."
        if self._limit_message and self.ready.ok:
            return ask_planner.CHIP_LIMIT, self._limit_message
        state, tip = ask_planner.chip_state(self.config.ask.enabled, self.ready, self.caps,
                                            research=self._research_on())
        return state, tip

    def _update_chip(self) -> None:
        state, tip = self.chip()
        self.chipChanged.emit(state, f"Ask Jarvis: {state} - {tip}" if tip else f"Ask Jarvis: {state}")

    def _read_mail_needs(self) -> list[MailNeed]:
        """Ask thread: the accounts whose mail one more Google sign-in would let Ask read (files only)."""
        if not self.config.ask.read_mail:
            return []
        sources = getattr(self.planner, "sources", None)
        reader_of = getattr(sources, "reader", None)
        if not callable(reader_of):
            return []
        needs = []
        for alias in self.config.accounts:
            reader = reader_of(alias)
            if reader is None:
                continue
            try:
                problem, message = reader.available()
            except Exception as exc:  # noqa: BLE001 - only decides whether the bar offers a sign-in
                logger.debug("Ask: could not check the %s account's mail (%s)", logged_alias(alias), type(exc).__name__)
                continue
            if problem not in _SIGN_IN_FIXES:
                continue
            calendar = self._calendars.get(alias)
            if calendar is None:
                continue   # the sign-in goes through the account's calendar (every feature at once)
            if problem == PROBLEM_SIGNED_OUT and not _signed_in(calendar):
                continue   # not signed in at all: the account's own Sign in / Connect is the way
            needs.append(MailNeed(alias, message))
        return needs

    def _update_link(self) -> None:
        need = self.mail_needs[0] if self.mail_needs else None
        if need is None:
            self.bar.set_link("")
            return
        self.bar.set_link(MAIL_LINK_TEXT.format(alias=need.alias),
                          MAIL_LINK_TIP.format(message=need.message.rstrip("."), alias=need.alias))

    def _on_link(self) -> None:
        need = self.mail_needs[0] if self.mail_needs else None
        if need is not None:
            logger.info("Ask: sign-in to read the %s account's mail requested", logged_alias(need.alias))
            self.mailSignInRequested.emit(need.alias)


# --------------------------------------------------------------------------
# The LIVE view's first and last steps of an Ask (on screen only; quiet)
# --------------------------------------------------------------------------

# Refusals before or instead of a planner run: Jarvis's own checks or guards stopped the Ask
# (a web research too: off, a Claude Code without --allowedTools, or more searches than allowed).
_BLOCKED_KINDS = frozenset({ask_planner.DISABLED, ask_planner.CAPS, ask_planner.CLI_MISSING, "not_signed_in",
                            ask_planner.NOT_SUBSCRIPTION, ask_planner.WORKDIR, "guard", LIMIT, "busy",
                            ask_planner.EMPTY, ask_planner.RESEARCH_OFF, ask_planner.RESEARCH_UNSUPPORTED,
                            RESEARCH_CAP, ask_planner.RESEARCH_LIMIT})


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" + ("" if count == 1 else "s")


def research_proposals(outcome: Any) -> int:
    """A web research's decidable suggestion cards (a Todo, a new event, an Open page it suggests):
    never the Open cards of its sources (those are counted as sources)."""
    report = getattr(outcome, "research", None)
    sources = source_card_ids(report) if report is not None else frozenset()
    return sum(1 for card in outcome.cards if not card.error and card.id not in sources)


def _briefing_words(briefing: Any) -> str:
    if briefing is None:
        return "none loaded"
    parts = [f"{_plural(len(getattr(briefing, 'pending', ()) or ()), 'card')} waiting",
             _plural(len(getattr(briefing, "sections", ()) or ()), "section"),
             _plural(len(getattr(briefing, "deadlines", ()) or ()), "deadline")]
    return "today's briefing: " + ", ".join(parts)


def memory_words(notes: Sequence[str], left_out: int) -> str:
    """"3 notes, 412 characters (1 not sent: over the 8 KB limit)", or "none", for "Memory given"."""
    if not notes and not left_out:
        return "none"
    text = f"{_plural(len(notes), 'note')}, {sum(len(note) for note in notes):,} characters"
    if left_out:
        text += f" ({left_out} not sent: over the {MEMORY_PROMPT_CAP // 1000} KB limit)"
    return text


def conversation_words(exchanges: int) -> str:
    """"3 earlier exchanges" (a count only, never what was said), or "none", for "Conversation given"."""
    return _plural(exchanges, "earlier exchange") if exchanges else "none"


@quiet(NO_TASK)
def _request_task(live: LiveStream | None, text: str, briefing: Any, *, kind: str = TASK_ASK,
                  memory: tuple[Sequence[str], int] | None = None, conversation: int | None = None,
                  spoken: bool = False) -> LiveTask:
    """A new Ask's LIVE view task and its "Your request" step (NO_TASK without the LIVE view).
    ``kind`` TASK_WEB: a "web:" request (web research only: nothing is read from the accounts).
    ``memory``: (the notes the planner gets, how many left out) while memory is on. ``conversation``:
    how many earlier exchanges the planner gets (None: no conversation is kept). ``spoken``: said with the
    talk key ("You said" instead of "You typed")."""
    if live is None:
        return NO_TASK
    task = live.task(kind, text)
    if task is NO_TASK:
        return NO_TASK
    words = ("You said" if spoken else "You typed", text)
    if kind == TASK_WEB:
        fields = [words, ("Mode", WEB_MODE_TEXT), ("Briefing given", WEB_BRIEFING_TEXT)]
    else:
        fields = [words, ("Briefing given", _briefing_words(briefing))]
        if memory is not None:
            fields.append(("Memory given", memory_words(*memory)))
        if conversation is not None:
            fields.append(("Conversation given", conversation_words(conversation)))
    step = task.step(ASK_REQUEST, "Your request", fields=fields)
    if len(text) > COMMAND_CAP:
        step.note(f"Jarvis uses the first {COMMAND_CAP:,} characters")
    step.done(STATUS_OK)
    return task


@quiet(NO_TASK)
def _mode_task(live: LiveStream | None, request: ModeRequest, words: str, *, kind: str,
               memory: tuple[Sequence[str], int] | None = None) -> LiveTask:
    """A planner mode run's LIVE view task (its own kind: live.TASK_PLAN) and its "Your request" step:
    what the owner typed or clicked (the planner adds what the plan is for and what it is given)."""
    if live is None:
        return NO_TASK
    title = words or f"{MODE_TITLES.get(request.mode, 'Ask')} request"
    task = live.task(kind, title)
    if task is NO_TASK:
        return NO_TASK
    if request.mode == MODE_DESKTOP:   # a desktop request: what was typed and its route (the planner here)
        step = task.step(DESKTOP_REQUEST, "Your request", fields=[("You typed", words or title),
                                                                  ("Route", DESKTOP_ROUTE_TEXT)])
        step.done(STATUS_OK)
        return task
    fields = [("You typed" if request.typed_route else "You clicked", words or title)]
    if request.mode == MODE_MEETING:   # a meeting summary: what started it, and that it gets no notes or mail
        started = ("your tick \"summarise it\" on the meeting's start card (it ran once the transcript was ready)"
                   if request.origin == ORIGIN_AUTO else "your click on Summarise")
        given = ("the transcript and the invite's guest names only" if getattr(request.payload, "linked", True)
                 else "the transcript only (not linked to a calendar meeting: no guests)")
        fields = [("Started by", started), ("Given", given)]
    if memory is not None:
        fields.append(("Memory given", memory_words(*memory)))
    step = task.step(MODE_REQUEST, "Your request", fields=fields)
    step.done(STATUS_OK)
    return task


def _card_words(card: Any, hour24: bool = False) -> str:
    """"ASK MOVE - work - Team sync (event abc123) - to Fri Oct 9 2:00-3:00 PM - notify all"; a web
    research source "ASK WEB - example.org - [1] Visit - Example Museum"; a day plan's block "PLAN
    BLOCK - personal - Work on: Lab report - Wed Oct 7 10:00-11:00 AM"."""
    if is_web_open(card):
        return " - ".join(part for part in ("ASK WEB", link_host(card.link), card.title or card.raw) if part)
    if getattr(card, "mode", "") == MODE_PLAN:
        return " - ".join(["PLAN BLOCK", "personal", *ask_planner.card_details(card, hour24)])
    if getattr(card, "mode", "") == MODE_PREP:
        return " - ".join(["PREP REPLY", *ask_planner.card_details(card, hour24)])
    if getattr(card, "mode", "") == MODE_NUDGE:
        return " - ".join(["NUDGE REPLY", *ask_planner.card_details(card, hour24)])
    kind = {"rsvp": "RSVP"}.get(card.kind, card.kind.upper())
    return " - ".join([f"ASK {kind}", *ask_planner.card_details(card, hour24)])


def _with_lines(outcome: Any, lines: str) -> Any:
    """An outcome that hands the owner's words to a task (``agent_task``, only while the agent is on), with the line
    breaks they were typed with: the same words, character for character, as far as the planner kept them. The task
    alone reads the breaks (agent.owner), one before the first word too; anything else it holds is as it was."""
    task = outcome.agent_task
    body = lines.lstrip("\n")
    if not dataclasses.is_dataclass(outcome) or body.replace("\n", " ")[:len(task)] != task:
        return outcome
    return dataclasses.replace(outcome, agent_task=lines[:len(lines) - len(body) + len(task)])


@quiet()
def _cards_step(task: LiveTask, outcome: Any, hour24: bool = False) -> None:
    """Right before the answer is handed over: what Jarvis says and the cards, as returned (a web
    research: its answer, how many sources it showed and left out, and the sources' cards)."""
    if task is NO_TASK or getattr(outcome, "mode", "") == MODE_DESKTOP or getattr(outcome, "agent_task", ""):
        return   # a desktop plan has no cards: its steps are in "Checking the plan" and "What Jarvis does with it"
    step = task.step(ASK_CARDS, "Answer and cards")
    for label, value in (("Jarvis says", outcome.say), ("Question", outcome.question), ("Note", outcome.message)):
        if value:
            step.field(label, value)
    report = getattr(outcome, "research", None)
    if report is not None:
        left = f" ({len(report.left_out)} left out)" if report.left_out else ""
        step.field("Sources", f"{len(report.sources)}{left}")
        if report.dropped:
            step.field("Suggestions left out", str(len(report.dropped)))
    for card in outcome.cards:
        if card.error:
            step.item(_card_words(card, hour24), status=STATUS_BLOCKED, note=f"information only: {card.error}")
        elif card.unverified:
            step.item(_card_words(card, hour24), status=STATUS_WARN,
                      note=f"{_plural(len(card.unverified), 'recipient')} you didn't type - check the card "
                           "before Send")
        else:
            step.item(_card_words(card, hour24), status=STATUS_OK)
    step.field("Answer", "in the JARVIS tab", link="tab:jarvis")
    decidable = sum(1 for card in outcome.cards if not card.error)
    if getattr(outcome, "mode", "") == MODE_PREP and getattr(outcome, "brief", None) is not None:
        summary = "a brief" + (f" and {_plural(decidable, 'reply')} under NEEDS YOUR OK" if decidable else "")
        if getattr(outcome, "note_kind", ""):
            summary += " (no planner run)"
    elif getattr(outcome, "note_kind", ""):
        summary = "no planner run"
    elif report is not None and decidable:
        summary = f"{cards_words(len(report.sources), research_proposals(outcome))} under NEEDS YOUR OK"
    elif decidable:
        summary = f"{_plural(decidable, 'card')} under NEEDS YOUR OK"
    elif outcome.question:
        summary = "a question back"
    else:
        summary = "no proposals"
    step.done(STATUS_OK, summary=summary)


@quiet(NO_STEP)
def _claude_check_step(task: LiveTask) -> LiveStep:
    return task.step(CLAUDE_CHECK, "Checked Claude Code (no model request)", key="claude")


@quiet()
def _claude_checked(step: LiveStep, ready: Any, caps: Any) -> None:
    if ready is None:
        return
    exe = getattr(ready, "exe", None)
    step.field("Version", f"{ready.version or 'unknown'}, {exe.source}" if exe is not None else "not found")
    auth = getattr(ready, "auth", None)
    if auth is not None:
        step.field("Sign-in", "claude.ai plan (claude auth status)" if auth.ok else
                   f"{auth.method or 'not signed in'} - not a claude.ai plan sign-in")
    if caps is not None:
        left_hour = "no limit" if getattr(caps, "no_hour_limit", False) else f"{caps.left_hour}"
        left_day = "no limit" if getattr(caps, "no_day_limit", False) else f"{caps.left_day}"
        step.field("Runs left", f"{left_hour} this hour, {left_day} today")
    if ready.ok:
        step.done(STATUS_OK, summary="ready")
    else:
        step.done(STATUS_BLOCKED, summary=ready.message or "not ready")


def _finish_words(outcome: Any, *, cancelled: bool) -> tuple[str, str]:
    """The Ask task's end: DONE, or CHECK (amber) when Jarvis refused or dropped a proposal or a card
    has a recipient you didn't type - the header says so without opening a step."""
    if cancelled or outcome.kind == CANCELLED:
        return STATUS_CANCELLED, "Cancelled; nothing was proposed"
    if outcome.ok and getattr(outcome, "local", None) is not None:
        return STATUS_OK, local_llm.LABEL     # plain words only: never a card
    if outcome.ok and getattr(outcome, "agent_task", ""):
        return STATUS_OK, AGENT_HANDED_TEXT
    report = getattr(outcome, "research", None)
    if outcome.ok and report is not None:
        # A web research: "2 source cards + 1 proposal"; CHECK when a source or a suggestion was left out.
        words = cards_words(len(report.sources), research_proposals(outcome))
        problems = [part for part in (f"{_plural(len(report.left_out), 'source')} left out" if report.left_out else "",
                                      f"{_plural(len(report.dropped), 'suggestion')} left out" if report.dropped
                                      else "",
                                      f"{outcome.refused} refused" if outcome.refused else "") if part]
        if problems:
            return STATUS_WARN, f"{words}, {', '.join(problems)}"
        return STATUS_OK, words
    if outcome.ok and getattr(outcome, "mode", "") == MODE_PREP:
        return _prep_finish_words(outcome)
    if outcome.ok and getattr(outcome, "mode", "") == MODE_MEETING:
        return _meeting_finish_words(outcome)
    if outcome.ok and getattr(outcome, "mode", "") == MODE_DESKTOP:
        return _desktop_finish_words(outcome)
    if outcome.ok and getattr(outcome, "mode", "") == MODE_NUDGE and getattr(outcome, "note_kind", ""):
        from .persona import nudge_no_run_words

        return STATUS_OK, f"no planner run ({nudge_no_run_words(outcome.note_kind)})"
    if outcome.ok and getattr(outcome, "note_kind", ""):
        from .persona import plan_no_run_words

        return STATUS_OK, f"no planner run ({plan_no_run_words(outcome.note_kind)})"
    if outcome.ok:
        decidable = sum(1 for card in outcome.cards if not card.error)
        noun = "block" if getattr(outcome, "mode", "") == MODE_PLAN else "card"
        if decidable:
            words = _plural(decidable, noun)
        else:
            words = "a question back" if outcome.question else f"no {noun}s" if noun == "block" else "no proposals"
        new = sum(len(card.unverified) for card in outcome.cards if not card.error)
        problems = [part for part in (f"{outcome.refused} refused" if outcome.refused else "",
                                      f"{outcome.dropped} dropped" if outcome.dropped else "",
                                      f"{_plural(new, 'recipient')} you didn't type" if new else "") if part]
        if problems:
            return STATUS_WARN, f"{words}, {', '.join(problems)}"
        return STATUS_OK, words
    if outcome.kind in _BLOCKED_KINDS:
        return STATUS_BLOCKED, outcome.message or "Ask was refused; nothing was proposed"
    return STATUS_FAILED, outcome.message or "Ask failed; nothing was proposed"


def _prep_meta(outcome: Any) -> list[str]:
    """The meta line after a meeting brief: "brief + 1 reply under ASK", "brief (no planner run)",
    "no planner run" (choices, no such meeting ...)."""
    replies = sum(1 for card in outcome.cards if not card.error)
    if getattr(outcome, "brief", None) is None:
        return ["no planner run"]
    words = "brief" + (f" + {_plural(replies, 'reply')} under ASK" if replies else "")
    return [words + (" (no planner run)" if getattr(outcome, "note_kind", "") else "")]


def _prep_finish_words(outcome: Any) -> tuple[str, str]:
    """A meeting brief's LIVE task end: "brief ready (2 threads read)", "brief without a planner run
    (no recent thread)", "no planner run (no such meeting)"; CHECK when an item or a reply was left
    out or refused, or a reply has a recipient you didn't type."""
    from .persona import prep_no_run_words

    brief = getattr(outcome, "brief", None)
    kind = getattr(outcome, "note_kind", "")
    if brief is None:
        return STATUS_OK, f"no planner run ({prep_no_run_words(kind)})"
    if kind:
        return STATUS_OK, f"brief without a planner run ({prep_no_run_words(kind)})"
    replies = sum(1 for card in outcome.cards if not card.error)
    words = f"brief ready ({_plural(outcome.mail.threads, 'thread')} read)"
    if replies:
        words += f", {_plural(replies, 'reply')}"
    new = sum(len(card.unverified) for card in outcome.cards if not card.error)
    problems = [part for part in (f"{brief.dropped} item(s) left out" if brief.dropped else "",
                                  f"{outcome.refused} refused" if outcome.refused else "",
                                  f"{outcome.dropped} dropped" if outcome.dropped else "",
                                  f"{_plural(new, 'recipient')} you didn't type" if new else "") if part]
    if problems:
        return STATUS_WARN, f"{words}, {', '.join(problems)}"
    return STATUS_OK, words


def _desktop_soft(outcome: Any) -> bool:
    """A desktop request is not simply done (LIVE's CHECK): no plan, every step refused or none accepted, or - carried
    out - a step refused, failed, cancelled or waiting for the owner's OK on a card (desktop.executor.run_soft)."""
    plan = getattr(outcome, "brief", None)
    if plan is None:
        return True
    run = getattr(outcome, "desktop_run", None)
    if run is not None and run.results:
        return desktop_executor.run_soft(run, plan)
    return desktop_mode.plan_tone_warn(plan)


def _desktop_tone(outcome: Any) -> str:
    """A desktop request's words on the bar (hard rule 17): amber only while a decision waits - a step held for the
    owner's OK on a NEEDS YOUR OK card -, coral when it was not done (``_desktop_soft``), else the done tone."""
    if desktop_executor.run_waits(getattr(outcome, "desktop_run", None)):
        return hud.TONE_WARN
    return hud.TONE_ERROR if _desktop_soft(outcome) else hud.TONE_DONE


def _desktop_acted(outcome: Any) -> bool:
    """A desktop request that opened something before its Cancel took effect: its words say what happened (one OS
    call in flight completes; nothing new starts after a cancel)."""
    run = getattr(outcome, "desktop_run", None)
    return getattr(outcome, "mode", "") == MODE_DESKTOP and run is not None and bool(run.done())


def _desktop_meta(outcome: Any) -> list[str]:
    """The meta line after a desktop plan: "desktop plan: 2 steps OK, 1 refused - 1 opened, 1 waiting for you"."""
    plan = getattr(outcome, "brief", None)
    if plan is None:
        return ["desktop plan"]
    words = f"desktop plan: {_plural(len(plan.accepted()), 'step')} OK"
    if plan.refused():
        words += f", {len(plan.refused())} refused"
    return [words + " - " + desktop_mode.run_summary(getattr(outcome, "desktop_run", None))]


def _desktop_finish_words(outcome: Any) -> tuple[str, str]:
    """A desktop request's LIVE task end: "plan checked: 2 steps OK - 1 opened, 1 waiting for you"; CHECK when a step
    was refused, failed or needs a card, or none passed."""
    plan = getattr(outcome, "brief", None)
    if plan is None:
        return STATUS_WARN, "no plan"
    words = f"plan checked: {_plural(len(plan.accepted()), 'step')} OK"
    if plan.refused():
        words += f", {len(plan.refused())} refused"
    words += " - " + desktop_mode.run_summary(getattr(outcome, "desktop_run", None))
    return (STATUS_WARN if _desktop_soft(outcome) else STATUS_OK), words


def _meeting_finish_words(outcome: Any) -> tuple[str, str]:
    """A meeting summary's LIVE task end: "summary ready (3 actions), 1 follow-up draft"; CHECK when an item was
    left out, a draft refused, or a draft has a recipient you didn't type (NEW until its tick)."""
    summary = getattr(outcome, "brief", None)
    counts = summary.counts() if summary is not None else {}
    drafts = sum(1 for card in outcome.cards if not card.error)
    words = f"summary ready ({_plural(int(counts.get('actions', 0)), 'action')})"
    if drafts:
        words += f", {_plural(drafts, 'follow-up draft')}"
    new = sum(len(card.unverified) for card in outcome.cards if not card.error)
    dropped = int(counts.get("dropped", 0))
    problems = [part for part in (f"{dropped} item(s) left out" if dropped else "",
                                  f"{outcome.refused} refused" if outcome.refused else "",
                                  f"{_plural(new, 'recipient')} you didn't type" if new else "") if part]
    if problems:
        return STATUS_WARN, f"{words}, {', '.join(problems)}"
    return STATUS_OK, words


def _signed_in(calendar: Any) -> bool:
    try:
        return bool(calendar.is_signed_in())
    except Exception:  # noqa: BLE001
        return False


def default_planner(config: Config, calendars: Mapping[str, Any], senders: Mapping[str, Any],
                    accounts: Mapping[str, Any] | None = None) -> Any:
    """The app's planner: the owner's Claude Code (ClaudeEngine) and the app's own Google objects,
    read only (GoogleSources). ``accounts`` are executor.build_accounts' (shared with the calendars
    and senders, one sign-in each); the Gmail readers of the "gmail_read" accounts are built on them."""
    from .config import CONFIG_FILE_NAME, PROJECT_ROOT
    from .executor import build_readers

    readers = build_readers(config, accounts) if accounts and config.ask.read_mail else {}
    engine = ask_planner.ClaudeEngine(config.ask, config.data_dir)
    # One idle Claude Code ahead of the question; recycled when these change too (the prompt, the settings and
    # claude.exe it watches anyway). While the test guard is on it never starts a real process.
    engine.prestart = ask_prestart.Prestarter(engine.runner, extra_files=(
        PROJECT_ROOT / CONFIG_FILE_NAME, ask_planner.cli.SCHEMA_FILE, ask_planner.cli.DESKTOP_SCHEMA_FILE))
    sources = ask_planner.GoogleSources(config, calendars, senders, readers)
    planner = ask_planner.AskPlanner(config, engine, sources)
    # The simpler model on this PC ([local_model]; None while it is off): nothing loads before its first answer.
    planner.local = local_llm.LocalModel.from_config(config)
    # A file the owner names by its full path is read for <files> (the desktop feature's path checks; the Jarvis
    # project and its data folder never). The backend is made at the first named path, never before.
    planner.file_reader = default_reader(config, PROJECT_ROOT)
    return planner
