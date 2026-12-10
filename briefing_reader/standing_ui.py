"""Standing agents and rules in the app (Qt, no widgets of its own): their cards, the Agents screen (Ctrl+9), the one
spoken line, and a standing Reply's check at click time.

    StandingController(host)   made by ui.AppController while [standing] and [ask] are on; ``host`` is the controller
        start()                the first load, then a folder check every 30 seconds (the run files, standing.json,
                               standing_app.json and standing_state.json: what changed is read again), and the
                               fallback: while no scheduled check ran in 15 minutes (install-schedule.ps1 not rerun),
                               Jarvis starts --standing-run --origin app himself every 5 minutes while he is open
        reload(announce=True)  the definitions, the app's state and the run files read again: the cards go to
                               Approvals (host._take_standing_cards), the screen gets its AgentsInfo, and the runs that
                               need the owner and were not told yet are announced
        on_activation(message) {"cmd": "standing", "runs": [...]} from a background check: read again now, announce
        has_news() / announce()   --standing-show: anything to tell, and telling it
        on_screen_shown()      the Agents screen was seen: its Dock dot goes, the runs on it count as told
        on_sign_in(alias, stage, problem, message)   the app's sign-in of an account moved on (ui: open in the
                               browser, signed in, or not): a draft's row and setup card say so
        reply_wait(action)     True while a standing Reply's thread is being checked again (Send goes on by itself
                               when it passes; the card says why when it does not)
        shutdown()

The screen's answers
    A click on the Agents screen is answered on it: a line under the status line (_note: the app's own note shows
    only on the Briefing screen), the row's or card's own words, or the bar on Home where words go (New rule, New
    agent, Edit: the cursor after them, nothing selected). The screen is built again whenever it comes up, so a
    sign-in made elsewhere shows at once. A card put away with Not now (consent, a tidy-up's sign-in) leaves a line
    whose link brings it back.

Sign in <alias>
    A draft's row and its setup card have Sign in <alias> for each account the job reads that is not signed in to
    Jarvis (Turn on waits for it after the consent, and a rule's dry run reads that mail). The click starts that
    account's own Google sign-in, the app's (AppController._start_sign_in: a card's Sign in and the Day view's Connect
    start the same one; the owner signs in, in the browser, and answers the app's question about which Google account
    it is). Meanwhile the button is off and the row and card say "Finish the sign-in in your browser..."; then, for
    SCREEN_NOTE_FOR, whether it signed in (and what comes next: Turn on is ready, or the next step), was cancelled or
    failed, with the app's own words. No new path to Google: it is the app's own sign-in, and what the screen says is
    what the app heard from it (ui.AppController._on_account_connect calls on_sign_in). While a sign-in of one of its
    accounts is open (again after the question's "No, use another account"), a draft's Turn on waits.

Loading run files
    Files no older than keep_days. Reports and receipts show only for runs started after the last Clear; a cleared
    run holding a card still waiting keeps that card (and its file) until the card is decided. Each card goes through
    standing.cards.card_from (its line parsed again, its kind limited, its account one Jarvis has, its id rebuilt,
    every recipient unverified); a decided card (actions.json), a withdrawn one (Undo, Pause, Delete) and one whose
    job recorded another Google account for that alias than the app's are left out.

The click-time Reply check
    Before a standing Reply's hidden hold, the thread is read again on a worker with the app's own Gmail reader for
    the card's account: the message must still be there, the owner must not have written in it since, and the
    recipients the run proposed must be on that message (its From, Reply-To, To or Cc). It passes once for two
    minutes; nothing is sent on a refusal, and the card says why.

Tidy-up (a rule may star, label or archive the mail it matched, without a click)
    Each receipt's tidy-up has its own ACTIVITY row: what Jarvis did, or why he did not. Its Undo (for UNDO_DAYS) takes
    off exactly Jarvis's change, through the account's own tidy-up sign-in, and only when the message's labels are
    still exactly what he left; a change a crash left unknown (the journal's "doing" with nothing after it) shows as
    such. A rule with a tidy-up on an account with the gmail_tidy feature shows the tidy-up's own card first: its
    words are the consent, and its button starts that sign-in (the owner signs in, in the browser).

The spoken line
    A fixed line with counts (never the model's words); the job's name only with the local voice ([voice] engine
    "local": nothing leaves the PC). It waits while the PC is locked, during [standing] quiet hours, while a meeting
    records, during focus mode, or while Windows says the owner is busy (presentation mode, a full-screen program);
    the conversation shows it at once. Each run is told once (AppState "announced"), never older than 12 hours.

LIVE
    Standing runs happen in the background check, outside Jarvis's process, so LIVE cannot watch them as they go. Each
    run file read for the first time since Jarvis started goes to LIVE once as a finished task (TASK_STANDING, tag
    AGENTS; it never opens LIVE by itself), at the run's own time and length: what started it (the trigger and which
    check), what it read (counts, or why it read nothing), the run (how long, a reason word when it failed) and what
    it made, each line as its ACTIVITY row says it. Runs from before this start are not posted (LIVE is this session
    only).

Running now
    The runner writes a small mark per job while its Claude run lasts (standing.running: ``standing_running/<id>.json``).
    The controller watches that folder (QFileSystemWatcher, a short wake after the last event; the 30 s folder check is the
    fallback) and, only while the Agents screen is shown, builds it again when the set of running jobs changed:
    ``JobRow.running`` gives the row its heartbeat. A mark whose process is gone, that is older than its run's time limit
    or that cannot be read is not a run, so a crash never leaves a heart beating.

Radar (build plan item 6)
    The Radar card offers the ready-made agents not added yet (standing.radar; with Documents off only the Morning
    inbox, which needs no sheet) and Hide
    (AppState "radar_hidden"; the line's link "standing:radar" brings it back); it steps aside while a setup card shows
    or a setup or dry run runs. A button adds that preset's draft (standing_setup.add_preset: no run, no usage) on the setup card, whose
    first line is "Does: <its words>"; Turn on, Edit and Discard are a setup's.

Logs: run ids, job ids, kinds, counts, statuses and problem codes only; never a name, sentence, report, subject or
address.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

from . import digest, holo, owner_rules, standing_setup
from . import live as live_events
from .board.resting import AgentLine
from .actions import CALENDAR, REPLY, SOURCE_STANDING, STANDING_MODES, STATUS_DENIED, TODO, ProposedAction
from .google_auth import PROBLEM_DENIED, PROBLEM_SIGNED_OUT, logged_alias
from .standing import cards as standing_cards
from .standing import inbox as inbox_mod
from .standing import dupes, radar, schedule
from .standing import tidy as tidy_mod
from .standing.model import (KIND_AGENT, KIND_RULE, STATUS_DRAFT, STATUS_LIVE, STATUS_PAUSED, STATUS_TRIED,
                             TRIGGER_EVERY, TRIGGER_MAIL, TRIGGER_TIME, WEEKDAYS, Agent,
                             DefinitionError, Rule, with_status)
from .standing.store import (AppState, Definitions, RunFiles, RunRequests, StandingFiles, Usage, parse_stamp,
                             read_runner_state)
from .standing.running import RunningFiles
from .standing.running import folder as running_folder
from .standing.setup import SetupRefused, check_words
from .standing_view import (LOOK_AMBER, LOOK_DANGER, LOOK_GHOST, LOOK_GO, SIGN_IN_TEXT, ActivityRow, AgentsInfo,
                            CardButton, JobRow, NoticeCard, ReportRow)
from .text_prep import format_time

logger = logging.getLogger(__name__)

TEST_GUARD_ENV = "JARVIS_DESKTOP_TEST_GUARD"     # "1" while the tests run: no runner process is ever started
CHECK_MS = 30_000                 # the folder check
FALLBACK_MS = 5 * 60_000          # the app starts a check itself this often while no scheduled check is fresh
HELD_RECHECK_MS = 60_000          # a held line is tried again
RUNNING_WAKE_MS = 150             # a change in the running marks is read this long after the last event
TELL_WITHIN = timedelta(hours=12)   # an older run that needs the owner is shown, never said
FRESH_CHECK = timedelta(minutes=15)  # a background check this recent: background runs are on
REPLY_OK_FOR_S = 120.0            # a passed Reply check holds this long
REPLY_RESUME_S = 30.0             # Send goes on by itself only this soon after its click
DELETE_UNDO = timedelta(minutes=10)
SCREEN_NOTE_FOR = timedelta(minutes=2)   # the answer to a click on the Agents screen stays on it this long
VIEW_LINK = "standing:view"       # the conversation entry's "View agents" (ui handles the link)
VIEW_TEXT = "View agents"
UNDO_DELETE_LINK = "standing:undo-delete"
INSTALLER_LINK = "standing:installer"
CONSENT_LINK = "standing:consent"     # the consent card back after its Not now
TIDY_LINK = "standing:tidy:"          # + the alias: a tidy-up's sign-in card back after its Not now
DOCS_LINK = "standing:docs:"          # + an item's id: its Open (build plan item 5: an agent's rows wait there)
DOCS_OPEN_TEXT = "Open"
DOCS_OFF_TEXT = standing_setup.DOCS_OFF_TEXT
DOCS_NOT_MADE_TEXT = "Jarvis couldn't make the document or sheet this agent writes to; nothing was turned on"
ANNOUNCE_KEY = "standing:"        # + the run id: the spoken line's key (KIND_NOTICE)

# What the screen says.
EMPTY_TEXT = ("No agents or rules yet. Type agent: or rule: in the bar with what you want, and Jarvis sets it up "
              "for you to check first.")
REPLY_CHECKING_NOTE = "Checking that conversation again before it goes..."
REPLY_AGAIN_NOTE = "Checked: click Send again."
REPLY_PROBLEMS = {
    "gone": "That message is not in the conversation any more: nothing was sent.",
    "replied": "You wrote in that conversation since this draft was made: nothing was sent.",
    "not_on_message": "A recipient of this draft is not on that message: nothing was sent.",
    "unreadable": "Jarvis couldn't read that conversation again: nothing was sent. Try again in a moment.",
    "no_reader": "Jarvis can't read that account's mail here, so this draft can't be checked: nothing was sent.",
}
UNDO_TIP = "Withdraw this card from Approvals (nothing was sent)"
NEITHER_TEXT = ("That doesn't sound like something to do again and again. Ask it as a normal request, or say when it "
                "should happen.")
SETUP_BUSY_TEXT = "Jarvis is already setting one up; a moment."
SETUP_FAILED_TEXT = "Jarvis couldn't set that up just now; try again."
INSTALLER_TEXT = ("Background runs: run install-schedule.ps1 again (README, step 6). It adds the \"Briefing agents\" "
                  "task, which checks every 5 minutes, also while Jarvis is closed.")
CONSENT_CARD, SETUP_CARD, START_CARD = "consent", "setup", "start"
# Radar (build plan item 6): ready-made agents, each added as a draft by a click (no run: standing.radar).
RADAR_CARD = "radar"
RADAR_LINK = "standing:radar"     # the Radar card back after its Hide
RADAR_KICKER = "Radar · ready-made agents"
RADAR_TITLE = "Keep an eye on internships, hackathons, deadlines, subscriptions and your morning inbox"
RADAR_LINES = (
    "Each is an agent set up for you: it reads only the mail its filter matches and lines up rows in a sheet of its "
    "own for your Keep.",
    "Add one and it is a draft to check first: nothing runs and nothing leaves this PC until you Turn it on.",
)
RADAR_HIDDEN_TEXT = "Radar's ready-made agents are hidden."
RADAR_SHOW_TEXT = "Show them"
SIGN_IN_ACTION = "signin:"        # + the alias: the setup card's Sign in <alias>
SIGN_IN_RUNNING = "Finish the sign-in in your browser..."
SIGNED_IN_TEXT = "The {alias} account is signed in."
TURN_ON_READY = "Turn on is ready."
SIGN_IN_CANCELLED = "The {alias} account's sign-in was cancelled, or Google did not allow it"
SIGN_IN_FAILED = "The {alias} account's sign-in did not finish"
SIGN_IN_AGAIN = "Click Sign in {alias} to try again."
SIGN_IN_BUSY = "An approval is on its way to Google: click Sign in {alias} again in a moment."
SIGN_IN_UNKNOWN = "Jarvis has no {alias} account in config.toml; nothing changed."
START_LINES = (
    "A rule watches new mail from one sender and does one thing with each match: a to-do, an event, a reply draft, "
    "or a star, label or archive.",
    "An agent wakes at a time, every few hours or on new mail, reads only what you allow, and lines up cards for "
    "your OK.",
    "For example - rule: when billing@acme.com sends an invoice, make me a to-do to pay it",
    "Or - agent: every weekday at 8, tell me what my professors sent and list their deadlines",
    "Jarvis sets it up from your words for you to check, try and turn on.",
)
TIDY_CARD = "tidy:"               # + the alias: a tidy-up's own sign-in card
UNDO_FILE = "standing_tidy_undo.jsonl"   # the app's Undo journal (the runner's is standing_tidy.jsonl)
TIDY_DONE_WORDS = {"star": "Starred", "label": "Labelled", "archive": "Archived"}
TIDY_NOT_WORDS = {"star": "Not starred", "label": "Not labelled", "archive": "Not archived"}
TIDY_HELD_WORDS = {
    "orders": "a mail in that batch read like instructions to Jarvis",
    "jump": "far more of that batch said yes than in its dry run",
    "dmarc": "the mail did not pass Gmail's sender check",
    "own": "it is your own mail",
    "sent": "it is sent mail or a draft",
    "starred": "starred or important mail is never archived",
    "broad": "its filter must name a sender and match few mails",
    "not_set_up": "the account has no gmail_tidy feature in config.toml",
    "not_signed_in": "the tidy-up's own sign-in is not done yet",
    "account": "the account's tidy-up sign-in changed since Turn on",
    "written": "you have written to that sender",
    "cap": "the rule's tidy-ups for today are used up",
    "paused": "everything was paused",
    "failed": "Gmail refused it",
    "already": "it was already so",
}
UNDO_PROBLEMS = {"changed": "Not undone: the mail's labels changed since Jarvis's change; nothing was changed.",
                 "too_old": f"Not undone: a tidy-up can be undone for {tidy_mod.UNDO_DAYS} days.",
                 "not_done": "There is nothing of Jarvis's to undo.",
                 "signed_out": "Sign in for tidy-up first (the card on the Agents screen).",
                 "failed": "Gmail refused the Undo; nothing changed."}
TIDY_CARD_LINES = (
    "A rule of yours may star, label or archive the mail it matched, without a click. Jarvis does that through a "
    "sign-in of its own for this account, with Gmail's permission to change labels.",
    "He changes only the one message a rule matched, and only star, the one label you picked, or archive. He never "
    "sends, deletes, marks as read or touches any other label, and never archives mail from people you write to.",
    "Every tidy-up has an Undo on the Agents screen for 7 days. Pause all stops them at once.",
)
STATUS_WORDS = {STATUS_LIVE: "LIVE", STATUS_PAUSED: "PAUSED", STATUS_DRAFT: "DRAFT", STATUS_TRIED: "TRIED"}
RUN_LINES = {   # a run that made nothing to show as a receipt: its activity line
    "capped": "Reached its runs for today; it waits until tomorrow.",
    "missed": "Missed a run while the PC was off or asleep.",
    "failed": "Couldn't finish a run.",
    "signed_out": "Run now: its mail account couldn't be read, so it didn't run.",
    "held": "Held: your Claude plan's limit.",
    "nothing": "Run now: no new mail since its last look, so nothing to report.",
}
FIRST_LOOK_LINE = ("Run now: its first look at your mail. It reads only mail that comes from now on, so there was "
                   "nothing to report yet.")
_RUN_BADGES = {"nothing": "Nothing new", "signed_out": "Not read"}
# Why a run failed, in the owner's words, from its failure kind (and a few fixed detail codes). Never text from Claude
# Code or the mail: only these lines are shown.
FAIL_WHY = {
    "guard": "Claude Code started in a way Jarvis doesn't allow, so Jarvis stopped it before it read anything",
    "not_signed_in": "Claude Code is signed out. Sign in to Claude Code, then press Run now",
    "limit": "your Claude plan's limit was reached",
    "timeout": "it ran past its time limit",
    "max_turns": "Claude needed more tries than a run allows",
    "schema_retries": "Claude's answer didn't fit the form Jarvis asks for",
    "garbled": "Claude's answer couldn't be read",
    "cli_unsupported": "this Claude Code version doesn't take Jarvis's settings. Update Claude Code",
    "cancelled": "the background check ran out of time before this run finished",
    "server_busy": "Claude's servers were busy",
    "error": "Claude Code stopped with an error",
}
FAIL_WHY_DETAIL = {
    "start": "Claude Code couldn't be started",
    "not_found": "Claude Code wasn't found on this PC",
    "workdir": "Jarvis couldn't prepare the empty folder a run starts in",
    "auth": "Claude Code is signed out. Sign in to Claude Code, then press Run now",
}
FAIL_WHY_UNKNOWN = "Jarvis didn't record why"
_HOLD_WHY = {"limit": "your Claude plan's limit", "overage": "extra usage would pay for it",
             "warning": "Claude Code said you are near your limit"}
_CARD_WORDS = {TODO: "To-do", CALENDAR: "Event", REPLY: "Reply draft"}
# LIVE (a run told after the fact, from its run file)
LIVE_KIND_WORDS = {KIND_AGENT: "Agent", KIND_RULE: "Rule"}
LIVE_TRIGGER_WORDS = {"time": "Its set time", "every": "Its interval", "mail": "New mail", "manual": "Run now"}
LIVE_ORIGIN_WORDS = {"task": "The background check (Windows)", "app": "Jarvis's own check while he is open",
                     "now": "Your Run now"}
LIVE_RAN = ("ok", "failed")                  # the statuses of a run that read and ran (the others never ran)
LIVE_STATUSES = {"ok": live_events.STATUS_OK, "nothing": live_events.STATUS_OK,
                 "signed_out": live_events.STATUS_WARN, "missed": live_events.STATUS_WARN,
                 "capped": live_events.STATUS_BLOCKED, "held": live_events.STATUS_BLOCKED,
                 "failed": live_events.STATUS_FAILED}
DOT = "\u00b7"


# ---------------------------------------------------------------------------------------------------------------
# What a run file holds, as the app reads it
# ---------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class RunView:
    id: str
    name: str                      # the file's name
    job_kind: str
    job_id: str
    job_name: str
    status: str
    started: datetime | None
    ended: datetime | None
    trigger: str = ""
    origin: str = ""
    report: str = ""
    summary: str = ""
    needs_owner: bool = False
    cards: tuple[Mapping[str, Any], ...] = ()
    receipts: tuple[Mapping[str, Any], ...] = ()
    problem: str = ""
    counts: Mapping[str, Any] = field(default_factory=dict)
    lands: tuple[str, str] = ()                                  # build plan item 5: where an agent's run landed
    rows: tuple[tuple[str, ...], ...] = ()                       # ... and a sheet's rows, as the run gave them
    detail: str = ""                                             # a failed run: its failure's fixed code
    counted: bool = True                                         # ... False: given back to the day's runs
    retry_at: datetime | None = None                             # ... the job's next try after its wait
    inbox: Mapping[str, Any] = field(default_factory=dict)       # the morning inbox run's counts (standing.inbox), else {}


def _lands_of(record: Mapping[str, Any]) -> tuple[tuple[str, str], tuple[tuple[str, ...], ...]]:
    lands = record.get("lands")
    if not isinstance(lands, Mapping) or lands.get("kind") not in ("doc", "sheet") or not isinstance(
            lands.get("id"), str):
        return (), ()
    raw = record.get("rows")
    rows = tuple(tuple(str(cell)[:500] for cell in row[:20] if isinstance(cell, str)) for row in raw[:20]
                 if isinstance(row, list)) if isinstance(raw, list) else ()
    return (lands["kind"], lands["id"]), rows


def run_view(record: Mapping[str, Any], name: str) -> RunView | None:
    """A run file's record as the app reads it (None when its job is not one: a damaged or foreign file)."""
    job = record.get("job")
    if not isinstance(job, Mapping):
        return None
    kind, job_id = job.get("kind"), job.get("id")
    if kind not in (KIND_AGENT, KIND_RULE) or not isinstance(job_id, str):
        return None

    def text(key: str, limit: int) -> str:
        value = record.get(key)
        return value[:limit] if isinstance(value, str) else ""

    def items(key: str) -> tuple[Mapping[str, Any], ...]:
        value = record.get(key)
        return tuple(item for item in value if isinstance(item, Mapping))[:200] if isinstance(value, list) else ()

    counts = record.get("counts")
    inbox = record.get("inbox")
    return RunView(id=str(record.get("id")), name=name, job_kind=kind, job_id=job_id,
                   job_name=str(job.get("name") or "")[:60], status=text("status", 20),
                   started=parse_stamp(record.get("started")), ended=parse_stamp(record.get("ended")),
                   trigger=text("trigger", 20), origin=text("origin", 20), report=text("report", 4000),
                   summary=text("summary", 200), needs_owner=record.get("needs_owner") is True,
                   cards=items("cards"), receipts=items("receipts"), problem=text("problem", 40),
                   counts=dict(counts) if isinstance(counts, Mapping) else {}, detail=text("detail", 40),
                   counted=record.get("counted") is not False, retry_at=parse_stamp(record.get("retry_at")),
                   inbox=dict(inbox) if isinstance(inbox, Mapping) else {},
                   **dict(zip(("lands", "rows"), _lands_of(record))))


def fail_why(run: RunView) -> str:
    """Why ``run`` failed, in plain words (FAIL_WHY; a run file from before Jarvis recorded it: FAIL_WHY_UNKNOWN)."""
    return FAIL_WHY_DETAIL.get(run.detail) or FAIL_WHY.get(run.problem) or FAIL_WHY_UNKNOWN


def _failed_alone(run: RunView) -> bool:
    return run.status == "failed" and not run.receipts


def failure_streaks(runs: Iterable[RunView]) -> dict[str, tuple[RunView, ...]]:
    """Failed runs of one job in a row, for the same reason, with no other run of that job between them: each
    streak (oldest first) keyed by its NEWEST run's id. ``runs`` oldest first. The Activity column shows a streak as
    one row ("Failed 6 times since 12:05 AM: ...") at its newest run."""
    open_: dict[str, list[RunView]] = {}
    streaks: dict[str, tuple[RunView, ...]] = {}
    for run in runs:
        current = open_.get(run.job_id)
        if current and _failed_alone(run) and fail_why(current[-1]) == fail_why(run):
            current.append(run)
            continue
        if current:                                         # the streak ends: kept as it was
            streaks[current[-1].id] = tuple(current)
            del open_[run.job_id]
        if _failed_alone(run):
            open_[run.job_id] = [run]
    for current in open_.values():
        streaks[current[-1].id] = tuple(current)
    return streaks


def _since_text(moment: datetime | None, now: datetime, hour24: bool) -> str:
    text = when_text(moment, now, hour24)
    return text[0].lower() + text[1:] if text.startswith(("Yesterday", "Tomorrow")) else text


def failure_row(streak: Sequence[RunView], *, now: datetime, hour24: bool, latest: bool) -> tuple[str, str]:
    """A streak's row: (its line, its detail). ``latest``: the streak is its job's newest run (a next try shows)."""
    first, last = streak[0], streak[-1]
    why = fail_why(last)
    if len(streak) == 1:
        line = f"Couldn't finish a run: {why}."
    else:
        line = f"Failed {len(streak)} times since {_since_text(first.started, now, hour24)}: {why}."
    parts = []
    if len(streak) > 1:
        parts.append(f"Last try {_since_text(last.started, now, hour24)}")
    if not any(run.counted for run in streak):
        parts.append("Not counted in today's runs" if len(streak) == 1 else "None counted in today's runs")
    if latest and last.retry_at is not None and last.retry_at > now:
        parts.append(f"Next try after {_since_text(last.retry_at, now, hour24)}")
    return line, f" {DOT} ".join(parts)


# ---------------------------------------------------------------------------------------------------------------
# Words
# ---------------------------------------------------------------------------------------------------------------

def _plural(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _clock(moment: datetime, hour24: bool) -> str:
    return format_time(moment, hour24=hour24)


def when_text(moment: datetime | None, now: datetime, hour24: bool = False) -> str:
    """"9:41 AM" today, "YESTERDAY 9:41 PM", "MON 9:41 AM" this week, else "NOV 3 9:41 AM"."""
    if moment is None:
        return ""
    local = moment.astimezone(now.tzinfo) if now.tzinfo is not None else moment
    clock = _clock(local, hour24)
    days = (now.date() - local.date()).days
    if days == 0:
        return clock
    if days == 1:
        return f"Yesterday {clock}"
    if days == -1:
        return f"Tomorrow {clock}"
    if 1 < days < 7 or -7 < days < -1:
        return f"{local.strftime('%a')} {clock}"
    return f"{local.strftime('%b')} {local.day} {clock}"


def _read_words(counts: Mapping[str, Any]) -> list[tuple[str, str]]:
    def number(key: str) -> int:
        value = counts.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0

    fields = [("Mail", _plural(number("mails"), "new mail", "new mails"))]
    if "events" in counts:
        fields.append(("Calendar", _plural(number("events"), "event", "events")))
    return fields


def live_run(stream: Any, run: RunView, name: str, made: Sequence[ActivityRow], *, now: datetime,
             hour24: bool = False) -> Any:
    """One standing run in LIVE (see the module docstring), finished, at its own time and length; None when LIVE is
    off. ``made``: its ACTIVITY rows (the cards, answers and tidy-ups, as the Agents screen says them)."""
    task = stream.task(live_events.TASK_STANDING, f"{LIVE_KIND_WORDS.get(run.job_kind, 'Job')}: {name}")
    if task is live_events.NO_TASK:
        return None
    status = LIVE_STATUSES.get(run.status, live_events.STATUS_WARN)
    took = (run.ended - run.started).total_seconds() if run.started is not None and run.ended is not None else None
    trigger = LIVE_TRIGGER_WORDS.get(run.trigger, "A check")
    origin = LIVE_ORIGIN_WORDS.get(run.origin, "A background check")
    fields = [("Started by", trigger), ("Checked by", origin)]
    fields += [(label, when_text(moment, now, hour24)) for label, moment in (("Started", run.started),
                                                                             ("Ended", run.ended)) if moment is not None]
    task.step(live_events.STANDING_START, "What started it", fields=fields).done(
        live_events.STATUS_OK, summary=f"{trigger} {DOT} {origin}")
    read = _read_words(run.counts)
    read_line = ", ".join(value for _label, value in read)
    if run.status not in LIVE_RAN:
        first = run.status == "nothing" and run.problem == "first"
        line = FIRST_LOOK_LINE if first else RUN_LINES.get(run.status, "It didn't run.")
        task.step(live_events.STANDING_READ, "What Jarvis read", fields=read if run.status == "nothing" else ()).done(
            status, status_text=_RUN_BADGES.get(run.status, ""), summary=line)
        task.finish(status, summary=line, at=run.started, took_s=took)
        return task
    task.step(live_events.STANDING_READ, "What Jarvis read", fields=read).done(live_events.STATUS_OK,
                                                                                summary=read_line)
    if run.status == "failed":
        why = fail_why(run)
        task.step(live_events.STANDING_RUN, "The run", fields=[("Why", why)]).done(
            status, summary=f"Couldn't finish a run: {why}.", took_s=took)
        task.finish(status, summary=RUN_LINES["failed"], at=run.started, took_s=took)
        return task
    task.step(live_events.STANDING_RUN, "The run").done(live_events.STATUS_OK, summary="Done", took_s=took)
    items = [live_events.Item(row.text, status_text=row.state_text, note=row.detail) for row in made]
    made_fields = [("Report", run.summary or "Written: under REPORTS on the Agents screen")] if run.report else []
    words = _plural(len(items), "thing", "things") + " to show you" if items else (
        "A report" if run.report else "Nothing to show you")
    task.step(live_events.STANDING_MADE, "What it made", fields=made_fields, items=items).done(
        live_events.STATUS_OK, summary=words)
    task.finish(live_events.STATUS_OK, summary=f"{read_line} {DOT} {words}", at=run.started, took_s=took)
    return task


def trigger_text(job: Agent | Rule, hour24: bool = False) -> str:
    """"Every day at 7:30 AM", "Mon, Wed at 7:30 AM and 5:00 PM", "Every 2 hours", "On new mail (work)"."""
    trigger = job.trigger
    if trigger.kind == TRIGGER_TIME:
        clocks = []
        for value in trigger.times:
            hour, minute = (int(part) for part in value.split(":"))
            clocks.append(_clock(datetime(2000, 1, 1, hour, minute), hour24))
        days = ("Every day" if not trigger.weekdays else
                "Weekdays" if tuple(trigger.weekdays) == (0, 1, 2, 3, 4) else
                ", ".join(WEEKDAYS[day].capitalize() for day in trigger.weekdays))
        return f"{days} at {' and '.join(clocks)}"
    if trigger.kind == TRIGGER_EVERY:
        minutes = trigger.every_minutes
        if minutes % 60 == 0:
            return "Every hour" if minutes == 60 else f"Every {minutes // 60} hours"
        return f"Every {minutes} minutes"
    if trigger.kind == TRIGGER_MAIL:
        accounts = ", ".join(job.accounts)
        return f"On new mail ({accounts})" if accounts else "On new mail"
    return "Only when you click Run now"


def agent_detail(agent: Agent, hour24: bool = False) -> str:
    sources = []
    if agent.mail:
        sources.append(f"mail ({', '.join(agent.accounts)})")
    if agent.calendar_days:
        sources.append("calendar" if agent.calendar_days == 1 else f"calendar, {agent.calendar_days} days")
    if agent.notes:
        sources.append("your notes")
    reads = f" {DOT} reads " + ", ".join(sources) if sources else ""
    return trigger_text(agent, hour24) + reads


def announcement_line(cards: int, items: int, *, address: str = "sir", name: str = "") -> str:
    """The fixed spoken line ("Sir, your agents left 2 cards for your OK."): counts only, the job's ``name`` only
    when the caller may say it (the local voice)."""
    from .persona import with_address

    who = name or "your agents"
    if cards and items:
        text = f"{{Sir}}, {who} left {_plural(cards, 'card', 'cards')} for your OK and {_plural(items, 'other item', 'other items')}."
    elif cards:
        text = f"{{Sir}}, {who} left {_plural(cards, 'card', 'cards')} for your OK."
    elif items:
        verb = "has" if name else "have"
        text = f"{{Sir}}, {who} {verb} {_plural(items, 'new item', 'new items')} for you."
    else:
        verb = "has" if name else "have"
        text = f"{{Sir}}, {who} {verb} something for you."
    return with_address(text, address)


def reply_problem(thread: Any, gmid: str, recipients: Iterable[str], own: Iterable[str]) -> str:
    """Why a standing Reply may not go now ("" when it may): the message it answers is gone from the thread
    ("gone"), the owner wrote in the thread after it ("replied"; an RSVP or auto-reply of his does not count), or a
    recipient the run proposed is not one of that message's people ("not_on_message": From, Reply-To, To, Cc)."""
    from .followups import from_owner, owner_automated

    own = tuple(own)
    messages = list(getattr(thread, "messages", ()) or ())
    ids = [message.gmail_id for message in messages]
    if not gmid or gmid not in ids:
        return "gone"
    index = ids.index(gmid)
    for message in messages[index + 1:]:
        if from_owner(message, own) and not owner_automated(message):
            return "replied"
    target = messages[index]
    people = set()
    for person in [target.sender, *target.reply_to, *target.to, *target.cc]:
        if person is not None and person.email:
            people.add(person.email.casefold())
    if any(address.casefold() not in people for address in recipients):
        return "not_on_message"
    return ""


def windows_busy() -> bool:
    """Windows says the owner is busy (standing.schedule.windows_busy; the background check asks it too)."""
    return schedule.windows_busy()


def _start_runner(origin: str = "now") -> bool:
    """One --standing-run in the background (windowless, outside Jarvis's process): Run now ("now"), or the app's
    fallback ("app"). Never while the tests run."""
    if os.environ.get(TEST_GUARD_ENV) == "1":
        logger.info("Standing: not starting a check while the tests run")
        return False
    from . import __main__ as entry

    return bool(entry._start_detached(["--standing-run", "--origin", origin], executable=entry._windowless_python()))


@dataclass(frozen=True)
class SignInSaid:
    """How an account's last sign-in went, as a draft's row and setup card say it (memory only)."""

    signed: bool                   # it ended signed in (or it was signed in already)
    text: str                      # else what to say (the app's own words: no address)
    at: datetime                   # said for SCREEN_NOTE_FOR from then
    seq: int = 0                   # the newest one of a job's accounts is said


# ---------------------------------------------------------------------------------------------------------------
# The controller
# ---------------------------------------------------------------------------------------------------------------

class StandingController(QObject):
    """See the module docstring."""

    changed = Signal()
    _replyChecked = Signal(str, str, int)      # action id, problem ("" passed), sequence (from the worker)
    _setupDone = Signal(object, int)           # SetupOutcome, sequence (from the worker)
    _dryDone = Signal(str, object, int)        # rule id, DryOutcome, sequence (from the worker)
    _tidyUndone = Signal(str, str)             # receipt key, problem ("" undone) (from the worker)
    _tidySigned = Signal(str, str)             # alias, problem ("" signed in) (from the worker)

    def __init__(self, host: Any, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.host = host
        self.config = host.config
        self.settings = host.config.standing
        self.files = StandingFiles(host.config.data_dir)
        self.definitions = Definitions(self.files, min_every=self.settings.min_every_minutes)
        self.app_state = AppState(self.files)
        self.run_files = RunFiles(self.files)
        self.requests = RunRequests(self.files)
        self.usage = Usage(self.files, clock=host._now)
        self.agents: list[Agent] = []
        self.rules: list[Rule] = []
        self.runs: list[RunView] = []                       # oldest first
        self._cache: dict[str, RunView | None] = {}         # file name -> what it holds (files are written once)
        self._loaded: dict[str, ProposedAction] = {}        # card id -> the card as its run file made it
        self._card_runs: dict[str, str] = {}                # card id -> its run id
        self._signature: tuple[Any, ...] = ()
        self._timer: QTimer | None = None
        self._held_timer: QTimer | None = None
        self._held: list[str] = []                          # run ids whose line waits (shown already)
        self._shown_runs: set[str] = set()                  # run ids whose entry is in the conversation
        self._live_since = self._now()                      # LIVE: only the runs that end after this start
        self._live_posted: set[str] = set()                 # run ids told to LIVE (or from before this start)
        self._deleted: dict[str, tuple[Agent | Rule, tuple[str, ...], datetime]] = {}   # job id -> its Undo
        self._screen_note: tuple[str, datetime] | None = None   # the answer to the last click on the screen
        self._reply_ok: dict[str, float] = {}               # card id -> monotonic time its check passed
        self._reply_checking: dict[str, tuple[int, float]] = {}   # card id -> (sequence, monotonic click time)
        self._reply_seq = 0
        self._closed = False
        # Seams the tests replace: Windows' busy state, starting a check, building a reader for an account.
        self.busy_probe: Callable[[], bool] = windows_busy
        self.start_runner: Callable[[], bool] = _start_runner
        self.start_app_check: Callable[[], bool] = lambda: _start_runner("app")
        self._fallback: QTimer | None = None
        self.running = RunningFiles(self.files)             # which job has a Claude run going (the runner writes it)
        self._running_seen: frozenset[str] = frozenset()    # ... as the screen last showed it
        self._running_watch: QFileSystemWatcher | None = None
        self._running_wake: QTimer | None = None
        self.reader_for: Callable[[str], Any] = self._reader
        self.thread_runner: Callable[[Callable[[], None]], None] = self._in_thread
        self.engine_factory: Callable[[], Any] = lambda: standing_setup.app_engine(self.config)
        self._engine: Any = None
        self._setup: standing_setup.SetupDraft | None = None   # the setup card (memory only)
        self._busy = ""                                      # "setup" or "dry:<rule id>" while one runs
        self._work_seq = 0
        self._consent_later = False
        self._turn_on_after = ""                             # a rule's id: its Turn on waits for the dry run it began
        self.tidy_accounts: Callable[[], Mapping[str, Any]] = self._tidy_accounts
        self.tidy_for: Callable[[str], Any] = self._tidy_client
        self._tidy_built: dict[str, Any] | None = None
        self._tidy_later: set[str] = set()
        self._tidy_busy: set[str] = set()
        self._tidy_refused: dict[str, str] = {}               # receipt key -> why its Undo was refused (memory)
        self._undo_queue: list[str] = []                      # an Undo all's receipt keys still waiting, one at a time
        self._sign_in_said: dict[str, SignInSaid] = {}       # alias -> how its last sign-in went (memory)
        self._said_seq = 0
        self._tidyUndone.connect(self._on_tidy_undone)
        self._tidySigned.connect(self._on_tidy_signed)
        self._replyChecked.connect(self._on_reply_checked)
        self._setupDone.connect(self._on_setup_done)
        self._dryDone.connect(self._on_dry_done)
        stage = self.stage
        stage.cardAction.connect(self._on_card)
        stage.dryRunRequested.connect(self.dry_run)
        stage.turnOnRequested.connect(self.turn_on)
        stage.signInRequested.connect(self._on_row_sign_in)
        stage.runNowRequested.connect(self.run_now)
        stage.pauseRequested.connect(self.toggle_pause)
        stage.deleteRequested.connect(self.delete_job)
        stage.editRequested.connect(self.edit_job)
        stage.undoRequested.connect(self.undo_receipt)
        stage.clearRequested.connect(self.clear_reports)
        stage.pauseAllRequested.connect(self.toggle_pause_all)
        stage.linkClicked.connect(self._on_link)
        host.window.reading.tabChanged.connect(self._on_tab)
        host.window.reading.set_agents_available(True)

    # ---- the host's parts -------------------------------------------------------------------------------------

    @property
    def stage(self) -> Any:
        return self.host.window.reading.agents_stage

    def _now(self) -> datetime:
        now = self.host._now()
        return now if now.tzinfo is not None else now.astimezone()

    def _hour24(self) -> bool:
        return bool(self.config.display.hour24)

    def _aliases(self) -> list[str]:
        return sorted(getattr(self.config, "accounts", {}) or {"personal": None})

    # ---- start, the folder check, shutdown ---------------------------------------------------------------------

    def start(self) -> None:
        if self._closed:
            return
        self.reload(announce=True)
        if self._timer is None:
            self._timer = QTimer(self)
            self._timer.setInterval(CHECK_MS)
            self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._watch_running()
        if self._fallback is None:
            self._fallback = QTimer(self)
            self._fallback.setInterval(FALLBACK_MS)
            self._fallback.timeout.connect(self.fallback_tick)
        self._fallback.start()

    def fallback_tick(self) -> bool:
        """Every 5 minutes while Jarvis is open: no check from the scheduled task in 15 minutes (the owner has not
        rerun install-schedule.ps1, or the PC skipped it) and something is on: Jarvis starts one check himself. True
        when one was started."""
        if self._closed or not self.app_state.consented() or self.app_state.paused_all:
            return False
        if not any(job.status == STATUS_LIVE for job in [*self.agents, *self.rules]):
            return False
        task_at = parse_stamp(read_runner_state(self.files).get("task_check"))
        if task_at is not None and self._now() - task_at <= FRESH_CHECK:
            return False
        started = bool(self.start_app_check())
        logger.info("Standing: no scheduled check lately; %s", "Jarvis started one" if started else "none started")
        return started

    def shutdown(self) -> None:
        self._closed = True
        for timer in (self._timer, self._held_timer, self._fallback, self._running_wake):
            if timer is not None:
                timer.stop()
        if self._running_watch is not None:
            self._running_watch.removePaths(self._running_watch.directories())

    def _files_signature(self) -> tuple[Any, ...]:
        def mtime(path: Path) -> float:
            try:
                return path.stat().st_mtime
            except OSError:
                return 0.0

        names = tuple(path.name for path in self.run_files.paths())
        return (names, mtime(self.files.definitions), mtime(self.files.app), mtime(self.files.state),
                mtime(self.files.usage))

    def _tick(self) -> None:
        """Every 30 seconds: read again what changed (the screen's times and counts are refreshed anyway while it
        shows)."""
        if self._closed:
            return
        if self._files_signature() != self._signature:
            self.reload(announce=True)
        elif self._on_screen():
            self._show()                    # (this also reads the running marks again: the watcher's fallback)

    # ---- which job runs now (standing_running/, written by the runner) -----------------------------------------

    def _watch_running(self) -> None:
        """Watch the runner's running marks: a mark appearing or going wakes ``refresh_running`` (no polling). The folder
        is made here so it can be watched before the first run; where watching fails the 30 s check still sees it."""
        if self._running_watch is not None:
            return
        folder = running_folder(self.files)
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return
        self._running_watch = QFileSystemWatcher(self)
        self._running_watch.addPath(str(folder))
        self._running_watch.directoryChanged.connect(self._on_running_dir)
        self._running_wake = QTimer(self)
        self._running_wake.setSingleShot(True)
        self._running_wake.setInterval(RUNNING_WAKE_MS)
        self._running_wake.timeout.connect(self.refresh_running)

    def _on_running_dir(self, _path: str) -> None:
        if not self._closed and self._running_wake is not None:
            self._running_wake.start()           # a start's write and its replace come as a burst: one look

    def refresh_running(self) -> bool:
        """Read the marks again; the screen is built again only when the set of running jobs changed. True then.
        Nothing is read while the Agents screen is not shown: it reads them when it comes up (``_on_tab``)."""
        if self._closed or not self._on_screen():
            return False
        if self.running.active(self._now()) == self._running_seen:
            return False
        self._show()
        return True

    def _on_tab(self, index: int) -> None:
        """The Agents screen comes up: built again now, so what changed elsewhere meanwhile (an account signed in
        from the Day view, the time) shows at once, not at the next folder check."""
        from .ui import SCREEN_AGENTS

        if index == SCREEN_AGENTS and not self._closed:
            self._show()

    def _on_screen(self) -> bool:
        from .ui import SCREEN_AGENTS

        try:
            return self.host.window.reading.current_tab() == SCREEN_AGENTS and self.host.window.isVisible()
        except Exception:  # noqa: BLE001 - unknown: not shown
            return False

    # ---- reading ------------------------------------------------------------------------------------------------

    def reload(self, *, announce: bool = True) -> None:
        if self._closed:
            return
        self._signature = self._files_signature()
        self.agents, self.rules = self.definitions.load()
        self.app_state.reload()
        self.runs = self._read_runs()
        self._import_to_docs()
        self._sweep_cleared()
        self.host._take_standing_cards(self._cards())
        self._post_to_live()
        self._show()
        if announce:
            self._announce_new()
        self.changed.emit()

    def _post_to_live(self) -> None:
        """Each run read for the first time since Jarvis started goes to LIVE once (live_run; module docstring)."""
        fresh = [run for run in self.runs if run.id not in self._live_posted]
        if not fresh:
            return
        self._live_posted.update(run.id for run in fresh)
        stream = getattr(self.host, "live", None)
        if stream is None:
            return
        now, hour24 = self._now(), self._hour24()
        jobs = self._jobs()
        waiting = self._waiting_ids()
        store = self.host._store
        for run in fresh:
            end = run.ended or run.started
            if end is None or end < self._live_since:
                continue
            try:
                job = jobs.get(run.job_id)
                name = job.name if job is not None else (run.job_name or "A deleted job")
                when = when_text(run.ended or run.started, now, hour24)
                made: list[ActivityRow] = []
                for receipt in run.receipts:
                    for row in (self._receipt_row(run, receipt, name, when, waiting, store),
                                self._tidy_row(run, receipt, name, when, now)):
                        if row is not None:
                            made.append(row)
                live_run(stream, run, name, made, now=now, hour24=hour24)
            except Exception as exc:  # noqa: BLE001 - LIVE only shows; the Agents screen goes on
                logger.debug("Standing: run %s not shown in LIVE (%s)", run.id, type(exc).__name__)

    def _import_to_docs(self) -> None:
        """Build plan item 5: the agents' runs that land in a document or a sheet, each taken in once (docs_ui: their
        report or rows wait there for the owner's Keep)."""
        docs = getattr(self.host, "docs", None)
        if docs is None:
            return
        try:
            docs.import_runs(self.runs, self._jobs())
        except Exception as exc:  # noqa: BLE001 - the Agents screen goes on; the runs are taken in next time
            logger.warning("Standing: runs not taken into documents (%s)", type(exc).__name__)

    def _docs_notes(self) -> list[tuple[str, str, str]]:
        """"12 rows wait in Internships" with Open, for each agent's document or sheet where its rows wait."""
        docs = getattr(self.host, "docs", None)
        if docs is None:
            return []
        notes: list[tuple[str, str, str]] = []
        seen: set[str] = set()
        for agent in self.agents:
            if not agent.lands or not agent.lands[1] or agent.lands[1] in seen:
                continue
            seen.add(agent.lands[1])
            info = docs.store.info(agent.lands[1])
            if info is None or info.trashed or not info.pending:
                continue
            noun = ("row waits" if info.pending == 1 else "rows wait") if info.kind == "sheet" else (
                "change waits" if info.pending == 1 else "changes wait")
            notes.append((f"{info.pending} {noun} in {info.name}", DOCS_OPEN_TEXT, f"{DOCS_LINK}{info.id}"))
        return notes

    def _read_runs(self) -> list[RunView]:
        now = self._now()
        oldest = now - timedelta(days=max(1, int(self.settings.keep_days)))
        found: list[RunView] = []
        names = set()
        for path in self.run_files.paths():
            names.add(path.name)
            started = RunFiles.started_of(path)
            if started is None or started < oldest:
                continue
            if path.name not in self._cache:
                record = RunFiles.read(path)
                self._cache[path.name] = run_view(record, path.name) if record is not None else None
            view = self._cache[path.name]
            if view is not None:
                found.append(view)
        for name in [name for name in self._cache if name not in names]:
            del self._cache[name]
        return found

    def _jobs(self) -> dict[str, Agent | Rule]:
        return {job.id: job for job in [*self.agents, *self.rules]}

    def _binding_ok(self, job: Agent | Rule | None, alias: str) -> bool:
        """The job recorded this alias's Google account at Turn on, and the app's account for the alias is still
        that one (unknown here - no sign-in yet - lets it through: the card's own checks come at the click)."""
        if job is None or not alias:
            return True
        recorded = dict(job.bindings).get(alias)
        if not recorded:
            return True
        account = (getattr(self.host, "_google_accounts", None) or {}).get(alias)
        binding = account.binding() if account is not None and callable(getattr(account, "binding", None)) else None
        sub = getattr(binding, "sub", "") if binding is not None else ""
        return not sub or sub == recorded

    def _cards(self) -> list[ProposedAction]:
        """The cards, newest run first (the cap drops the oldest): the waiting ones, and the ones decided while they
        showed (a card keeps its result and its Undo, as an Ask's does; decided before, it is left out)."""
        jobs = self._jobs()
        check_jobs = not self.definitions.problem
        aliases = self._aliases()
        store = self.host._store
        shown = {action.id for action in self.host._source_lists.get(SOURCE_STANDING, ())}
        cards: list[ProposedAction] = []
        seen: set[str] = set()
        dropped = folded = 0
        self._loaded, self._card_runs = {}, {}
        # L-B5 of the bug hunt of 2026-12-08: a waiting to-do that says again, in other words, what a newer card, a
        # card the owner already decided or a To-do row says is left out (folded into that one).
        covered = [str(record.get("key") or "") for run in self.runs for record in run.cards
                   if record.get("kind") in (TODO, CALENDAR) and store.is_decided(str(record.get("id") or ""))]
        todo_rows = self._todo_rows()
        for run in reversed(self.runs):
            job = jobs.get(run.job_id)
            if check_jobs and job is None:
                continue                                  # its job was deleted: its cards went with it
            for record in run.cards:
                card = standing_cards.card_from(record, aliases=aliases)
                if card is None:
                    dropped += 1
                    continue
                if card.id in seen or self.app_state.is_withdrawn(card.id):
                    continue
                if store.is_decided(card.id) and card.id not in shown:
                    continue
                if not self._binding_ok(job, card.account):
                    dropped += 1
                    continue
                key = str(record.get("key") or "")
                if card.kind in (TODO, CALENDAR) and key and not store.is_decided(card.id):
                    title, due = dupes.split_key(key)
                    if (key in covered or dupes.twin_key(key, covered)
                            or (card.kind == TODO and dupes.twin_row(title, due, todo_rows))):
                        folded += 1
                        continue
                    covered.append(key)
                seen.add(card.id)
                cards.append(card)
                self._loaded[card.id] = card
                self._card_runs[card.id] = run.id
        if dropped:
            logger.info("Standing: %d kept card(s) left out (unreadable, changed or another account)", dropped)
        if folded != getattr(self, "_folded", 0):
            self._folded = folded
            logger.info("Standing: %d waiting card(s) left out: the same to-do as a newer card, a decided one or a "
                        "To-do row", folded)
        return cards

    def _todo_rows(self) -> list[tuple[str, str]]:
        """The To-do list's rows (title, due day) as the app has them now; [] with no Notion list."""
        store = getattr(self.host, "_tn", None)
        rows = getattr(store, "rows", None) or ()
        return [(row.title, row.due.isoformat() if row.due else "") for row in rows]

    def _pending_ids(self) -> set[str]:
        """The standing cards a run file must stay for: still waiting, on their way (a hidden hold, queued,
        running) or still offering their Undo."""
        host = self.host
        pending = set(self._waiting_ids()) | set(getattr(host, "_jobs", {}) or {}) | set(getattr(host, "_undos", {}) or {})
        hold = getattr(host, "_send_hold", None)
        if hold is not None and getattr(hold, "action", None) is not None:
            pending.add(hold.action.id)
        return pending

    def _keeps(self, run: RunView, pending: set[str]) -> bool:
        """A run whose file must stay: a card of it still pending, or a tidy-up of it that can still be undone."""
        if any(str(record.get("id") or "") in pending for record in run.cards):
            return True
        now = self._now()
        for receipt in run.receipts:
            made = receipt.get("tidy")
            if isinstance(made, Mapping) and made.get("done") and not self.app_state.is_undone(
                    f"{run.id}:{receipt.get('id')}:tidy"):
                at = parse_stamp(made.get("at")) or run.ended
                if at is not None and now - at <= timedelta(days=tidy_mod.UNDO_DAYS):
                    return True
        return False

    def _waiting_ids(self) -> set[str]:
        """The standing cards still waiting for the owner (shown, undecided)."""
        store = self.host._store
        return {action.id for action in self.host._source_lists.get(SOURCE_STANDING, ())
                if not store.is_decided(action.id)}

    def _sweep_cleared(self) -> None:
        """Clear's runs whose last waiting card was decided since: their files go now."""
        cleared = self.app_state.cleared_before()
        if cleared is None:
            return
        pending = self._pending_ids()
        for run in list(self.runs):
            ended = run.ended or run.started
            if ended is None or ended >= cleared:
                continue
            if self._keeps(run, pending):
                continue
            try:
                (self.files.runs / run.name).unlink()
            except OSError:
                continue
            self._cache.pop(run.name, None)
            self.runs.remove(run)

    # ---- what the screen shows ------------------------------------------------------------------------------------

    def _visible_runs(self) -> list[RunView]:
        """The runs shown: those that ended after the last Clear, and the older ones kept for what still waits."""
        cleared = self.app_state.cleared_before()
        if cleared is None:
            return list(self.runs)
        pending = self._pending_ids()
        return [run for run in self.runs if ((run.ended or run.started) is not None
                                             and (run.ended or run.started) >= cleared) or self._keeps(run, pending)]

    def _cleared(self, run: RunView) -> bool:
        cleared = self.app_state.cleared_before()
        ended = run.ended or run.started
        return cleared is not None and (ended is None or ended < cleared)

    def _show(self) -> None:
        try:
            info = self.agents_info()
        except Exception as exc:  # noqa: BLE001 - the screen keeps what it showed
            logger.warning("Standing: the Agents screen could not be built (%s)", type(exc).__name__)
            return
        self.stage.set_agents(info)
        self.host.window.reading.dock.set_agents_new(bool(self._untold()))

    def agents_info(self) -> AgentsInfo:
        now = self._now()
        hour24 = self._hour24()
        state = read_runner_state(self.files)
        today = self.usage.peek()
        paused_all = self.app_state.paused_all
        consented = self.app_state.consented()
        self._running_seen = self.running.active(now)     # the jobs with a Claude run going now (a stale mark: none)
        meta, notes = self._status(now, state, today, paused_all, consented)
        notes = [*notes, *self._docs_notes()]
        jobs_rows = []
        runs_by_job: dict[str, int] = {}
        for agent in self.agents:
            runs_by_job[agent.id] = today.job(agent.id)
            jobs_rows.append(self._agent_row(agent, now, state, today, paused_all, consented, hour24))
        rule_rows = [self._rule_row(rule, now, today, hour24) for rule in self.rules]
        activity, reports = self._activity(now, hour24)
        return AgentsInfo(meta=meta, notes=tuple(notes), paused_all=paused_all, cards=tuple(self._notice_cards()),
                          agents=tuple(jobs_rows), rules=tuple(rule_rows), activity=tuple(activity), reports=tuple(reports),
                          empty_text="" if not (self.agents or self.rules) else EMPTY_TEXT,
                          can_clear=bool(reports or activity),
                          can_pause_all=bool(self.agents or self.rules or paused_all))

    def agent_lines(self) -> list[AgentLine]:
        """The canvas's Agents frame (PLAN-canvas part 3): each standing agent as the Agents screen shows it - its
        name, on / paused / not on yet (Pause all: paused), when it last ran and what came of that run (the cards it
        proposed; -1 when no run file says, or it did not finish), when it runs next (live only) and how many of its
        cards still wait on Approvals. Only what the app already holds: no run, no model, no network. [] while the
        owner has no agent (rules alone are not agents)."""
        if not self.agents:
            return []
        now = self._now()
        hour24 = self._hour24()
        state = read_runner_state(self.files)
        jobs_state = state.get("jobs") if isinstance(state.get("jobs"), Mapping) else {}
        paused_all = self.app_state.paused_all
        run_jobs = {run.id: run.job_id for run in self.runs}
        latest: dict[str, RunView] = {}
        for run in self.runs:                      # oldest first: the newest of each job stays
            latest[run.job_id] = run
        waiting = self._waiting_ids()
        waits: dict[str, int] = {}
        for card_id, run_id in self._card_runs.items():
            if card_id in waiting:
                job_id = run_jobs.get(run_id, "")
                waits[job_id] = waits.get(job_id, 0) + 1
        lines: list[AgentLine] = []
        for agent in self.agents:
            entry = jobs_state.get(agent.id) if isinstance(jobs_state.get(agent.id), Mapping) else {}
            live = agent.status == STATUS_LIVE
            if agent.status not in (STATUS_LIVE, STATUS_PAUSED):
                line_state = "off"
            else:
                line_state = "paused" if paused_all or agent.status == STATUS_PAUSED else "on"
            upcoming = None
            if live and not paused_all:
                if agent.trigger.kind == TRIGGER_TIME:
                    upcoming = schedule.next_time(agent.trigger, now)
                elif agent.trigger.kind == TRIGGER_EVERY:
                    upcoming = schedule.next_every(agent.trigger, parse_stamp(entry.get("last_run")), now)
            run = latest.get(agent.id)
            last = parse_stamp(entry.get("last_run")) if entry else None
            if last is None and run is not None:
                last = run.ended or run.started
            came = -1
            if run is not None and run.status not in ("failed", "signed_out", "held"):
                came = len(run.cards)
            lines.append(AgentLine(agent.name, line_state, last=when_text(last, now, hour24) if last else "",
                                   came=came, next=when_text(upcoming, now, hour24) if upcoming else "",
                                   waits=waits.get(agent.id, 0)))
        return lines

    def _status(self, now: datetime, state: Mapping[str, Any], today: Any, paused_all: bool,
                consented: bool) -> tuple[str, list[tuple[str, str, str]]]:
        dot = f" {DOT} "
        parts: list[str] = []
        notes: list[tuple[str, str, str]] = []
        if self._screen_note is not None:
            if now - self._screen_note[1] <= SCREEN_NOTE_FOR:
                notes.append((self._screen_note[0], "", ""))
            else:
                self._screen_note = None
        if paused_all:
            parts.append("Paused")
        check = state.get("check") if isinstance(state.get("check"), Mapping) else {}
        at = parse_stamp(check.get("at")) if check else None
        task_at = parse_stamp(state.get("task_check"))
        if task_at is not None and now - task_at <= FRESH_CHECK:
            parts.append("Background runs on")
        else:
            parts.append("Checks while Jarvis is open" if at is not None and now - at <= FRESH_CHECK
                         else "Background runs off")
            if self.agents or self.rules:
                notes.append(("Background runs need the scheduled task: run install-schedule.ps1 again. Until then "
                              "Jarvis checks every 5 minutes while he is open.", "How", INSTALLER_LINK))
        parts.append(f"{today.runs} of {self.settings.max_runs_per_day} runs today")
        upcoming = self._next_run(now, state)
        if upcoming is not None and not paused_all:
            parts.append(f"Next {when_text(upcoming, now, self._hour24())}")
        holds = state.get("holds") if isinstance(state.get("holds"), Mapping) else {}
        until = parse_stamp(holds.get("until")) if holds else None
        if until is not None and until > now:
            why = _HOLD_WHY.get(str(holds.get("why") or ""), "a limit")
            notes.append((f"No Claude runs until {when_text(until, now, self._hour24())} ({why}).", "", ""))
        problems = state.get("problems") if isinstance(state.get("problems"), Mapping) else {}
        for alias in sorted(problems):
            if isinstance(alias, str) and alias in self._aliases():
                notes.append((f"The {alias} account can't be read in the background: sign it in again in Jarvis.",
                              "", ""))
        if self.definitions.problem:
            notes.append(("standing.json can't be read as it is: the agents and rules are kept as they are, "
                          "read only.", "", ""))
        for job_id, (job, _cards, at_) in list(self._deleted.items()):
            if now - at_ <= DELETE_UNDO:
                notes.append((f"Deleted {job.name}.", "Undo", f"{UNDO_DELETE_LINK}:{job_id}"))
            else:
                del self._deleted[job_id]
        if not consented and (self.agents or self.rules):
            # After the card's Not now the card is gone for now: the line brings it back.
            notes.append(("Nothing runs until you say yes on the card that explains what agents read.",
                          *(("Show the card", CONSENT_LINK) if self._consent_later else ("", ""))))
        if consented and self._tidy_later:
            for alias in sorted(self._tidy_later & set(self._tidy_wanted(later=True))):
                notes.append((f"Your rules' tidy-up on the {alias} account waits for its own sign-in.",
                              "Show the card", TIDY_LINK + alias))
        if self.app_state.radar_hidden and self._radar_offer():
            notes.append((RADAR_HIDDEN_TEXT, RADAR_SHOW_TEXT, RADAR_LINK))
        return dot.join(parts), notes

    def _next_run(self, now: datetime, state: Mapping[str, Any]) -> datetime | None:
        jobs_state = state.get("jobs") if isinstance(state.get("jobs"), Mapping) else {}
        soonest: datetime | None = None
        for agent in self.agents:
            if agent.status != STATUS_LIVE:
                continue
            entry = jobs_state.get(agent.id) if isinstance(jobs_state.get(agent.id), Mapping) else {}
            nxt = None
            if agent.trigger.kind == TRIGGER_TIME:
                nxt = schedule.next_time(agent.trigger, now)
            elif agent.trigger.kind == TRIGGER_EVERY:
                nxt = schedule.next_every(agent.trigger, parse_stamp(entry.get("last_run")), now)
            if nxt is not None and (soonest is None or nxt < soonest):
                soonest = nxt
        return soonest

    def _agent_row(self, agent: Agent, now: datetime, state: Mapping[str, Any], today: Any, paused_all: bool,
                   consented: bool, hour24: bool) -> JobRow:
        jobs_state = state.get("jobs") if isinstance(state.get("jobs"), Mapping) else {}
        entry = jobs_state.get(agent.id) if isinstance(jobs_state.get(agent.id), Mapping) else {}
        meta = []
        if agent.status == STATUS_LIVE and not paused_all:
            nxt = None
            if agent.trigger.kind == TRIGGER_TIME:
                nxt = schedule.next_time(agent.trigger, now)
            elif agent.trigger.kind == TRIGGER_EVERY:
                nxt = schedule.next_every(agent.trigger, parse_stamp(entry.get("last_run")), now)
            if nxt is not None:
                meta.append(f"Next {when_text(nxt, now, hour24)}")
        last = parse_stamp(entry.get("last_run")) if entry else None
        if last is not None:
            meta.append(f"Last run {when_text(last, now, hour24)}")
        meta.append(f"{today.job(agent.id)} of {agent.runs_per_day} runs today")
        if agent.id in self.requests.pending():
            meta.append("Run now asked")
        live_or_paused = agent.status in (STATUS_LIVE, STATUS_PAUSED)
        detail = agent_detail(agent, hour24)
        draft = agent.status == STATUS_DRAFT
        problem = self._turn_on_problem(agent, edit=False) if draft else ""
        if draft:
            meta.append("Not on yet")
            line = self._sign_in_line(agent, problem) or problem
            detail = f"{detail}\n{line}" if line else detail
        return JobRow(agent.id, KIND_AGENT, agent.name, detail=detail,
                      meta=f" {DOT} ".join(meta), status=agent.status, status_text=STATUS_WORDS.get(agent.status, ""),
                      can_run=agent.status == STATUS_LIVE and consented and not paused_all,
                      can_pause=live_or_paused, paused=agent.status == STATUS_PAUSED,
                      can_turn_on=draft, turn_on_tip=self._turn_on_tip(agent, problem), tooltip=agent.words,
                      can_edit=draft and not self._busy,
                      sign_ins=self._sign_in_buttons(agent) if draft else (), running=agent.id in self._running_seen)

    def _rule_row(self, rule: Rule, now: datetime, today: Any, hour24: bool) -> JobRow:
        meta = [f"Watches {rule.account} mail"]           # which account, said on every row (live ones too)
        run = rule.dry_run
        if run is not None:
            meta.append(standing_setup.dry_words(rule))
        checks = today.checks_of(rule.id)
        if checks:
            meta.append(f"{_plural(checks, 'mail', 'mails')} checked today")
        if rule.tidy.kind:
            meta.append({"star": "Stars", "label": f"Labels {rule.tidy.label_name or ''}".rstrip(),
                         "archive": "Archives"}.get(rule.tidy.kind, "") + " what it matches")
        live_or_paused = rule.status in (STATUS_LIVE, STATUS_PAUSED) and self._busy != f"dry:{rule.id}"
        not_on = rule.status in (STATUS_DRAFT, STATUS_TRIED)
        problem = self._turn_on_problem(rule, edit=False) if not_on else ""
        line = ""
        if not_on:
            # Turn on runs a draft's dry run itself, which reads the account's mail: only a sign-in it waits for
            # shows on its row; a tried rule's row says why Turn on waits.
            missing = standing_setup.signed_out(rule, self._accounts())
            own = (problem if rule.status == STATUS_TRIED else
                   standing_setup.sign_in_first(missing, edit=False) if missing else "")
            line = self._sign_in_line(rule, problem) or own
        detail = f"{rule.sentence}\n{line}" if line else rule.sentence
        if rule.tidy.kind and not standing_setup.can_tidy(self.config, rule.account):
            # Its setup card said so; once it is on, the row says it (else "Stars what it matches" reads as done).
            detail += f"\nIts tidy-up waits until the {rule.account} account has the gmail_tidy feature in config.toml."
        return JobRow(rule.id, KIND_RULE, rule.name, detail=detail,
                      meta=f" {DOT} ".join(part for part in meta if part),
                      status=rule.status, status_text=STATUS_WORDS.get(rule.status, ""), can_pause=live_or_paused,
                      paused=rule.status == STATUS_PAUSED, can_dry_run=not self._busy,
                      can_turn_on=not_on and self._busy != f"dry:{rule.id}",
                      turn_on_tip=self._turn_on_tip(rule, problem) if not_on else "",
                      tooltip=rule.sentence, sign_ins=self._sign_in_buttons(rule) if not_on else (),
                      can_edit=not_on and not self._busy, running=rule.id in self._running_seen)

    def _activity(self, now: datetime, hour24: bool) -> tuple[list[ActivityRow], list[ReportRow]]:
        rows: list[ActivityRow] = []
        reports: list[ReportRow] = []
        jobs = self._jobs()
        waiting = self._waiting_ids()
        store = self.host._store
        visible = self._visible_runs()
        streaks = failure_streaks(visible)
        newest_of: dict[str, str] = {run.job_id: run.id for run in visible}
        for run in reversed(visible):
            job = jobs.get(run.job_id)
            name = job.name if job is not None else (run.job_name or "A deleted job")
            when = when_text(run.ended or run.started, now, hour24)
            if run.report and not self._cleared(run):
                reports.append(ReportRow(run.id, when, name, run.report, run.summary))
            if _failed_alone(run):
                streak = streaks.get(run.id)
                if streak is None:
                    continue                            # shown in its streak's row, at the streak's newest run
                line, detail = failure_row(streak, now=now, hour24=hour24, latest=newest_of.get(run.job_id) == run.id)
                rows.append(ActivityRow(f"{streak[0].id}:run", when, name, line, detail, state_text="FAILED",
                                        tone=holo.TONE_ALERT))
                continue
            if not run.receipts and run.status in RUN_LINES:
                first = run.status == "nothing" and run.problem == "first"
                line = FIRST_LOOK_LINE if first else RUN_LINES[run.status]
                rows.append(ActivityRow(f"{run.id}:run", when, name, line,
                                        state_text=_RUN_BADGES.get(run.status, run.status.replace("_", " ").upper()),
                                        tone=holo.TONE_ALERT if run.status in ("failed", "signed_out")
                                        else holo.TONE_STEEL))
                continue
            for receipt in run.receipts:
                row = self._receipt_row(run, receipt, name, when, waiting, store)
                if row is not None:
                    rows.append(row)
                tidy_row = self._tidy_row(run, receipt, name, when, now)
                if tidy_row is not None:
                    rows.append(tidy_row)
        rows += self._unknown_rows(now, hour24)
        return rows, reports

    def _tidy_row(self, run: RunView, receipt: Mapping[str, Any], name: str, when: str,
                  now: datetime) -> ActivityRow | None:
        made = receipt.get("tidy")
        receipt_id = receipt.get("id")
        if not isinstance(made, Mapping) or not isinstance(receipt_id, str):
            return None
        kind = str(made.get("kind") or "")
        key = f"{run.id}:{receipt_id}:tidy"
        subject = str(receipt.get("subject") or "a matched mail")
        sender = str(receipt.get("name") or receipt.get("from") or "")
        detail = f" {DOT} ".join(part for part in (sender, subject) if part)
        if made.get("done"):
            what = TIDY_DONE_WORDS.get(kind, "Tidied")
            if made.get("thread_stays"):
                detail += f" {DOT} its conversation stays in the inbox for its other messages"
            if self.app_state.is_undone(key):
                return ActivityRow(key, when, name, f"{what}, then undone: {subject}", detail, "Undone",
                                   holo.TONE_STEEL)
            refused = self._tidy_refused.get(key)
            if refused in ("changed", "too_old"):
                return ActivityRow(key, when, name, f"{what}: {subject}", detail,
                                   "Changed since" if refused == "changed" else what, holo.TONE_STEEL,
                                   undo_tip=UNDO_PROBLEMS[refused])
            done_at = parse_stamp(made.get("at")) or run.ended
            fresh = done_at is not None and now - done_at <= timedelta(days=tidy_mod.UNDO_DAYS)
            busy = key in self._tidy_busy
            return ActivityRow(key, when, name, f"{what} the matched mail", detail, what, holo.TONE_CYAN,
                               can_undo=fresh and not busy, undo_text="Undo",
                               undo_tip="Take off exactly Jarvis's change, if the mail is still as he left it")
        held = str(made.get("held") or "")
        if held in ("", "no"):
            return None
        why = TIDY_HELD_WORDS.get(held, held.replace("_", " "))
        return ActivityRow(key, when, name, f"{TIDY_NOT_WORDS.get(kind, 'Not tidied')}: {why}", detail,
                           "Gmail refused" if held == "failed" else "Not tidied",
                           holo.TONE_ALERT if held == "failed" else holo.TONE_STEEL)

    def _unknown_rows(self, now: datetime, hour24: bool) -> list[ActivityRow]:
        """Tidy-ups a crash left between "doing" and "done": Jarvis may or may not have changed that message."""
        rows: list[ActivityRow] = []
        oldest = now - timedelta(days=max(1, int(self.settings.keep_days)))
        held = {str((receipt.get("tidy") or {}).get("tidy") or "") for run in self.runs for receipt in run.receipts
                if isinstance(receipt.get("tidy"), Mapping)}
        for entry in tidy_mod.TidyJournal(self.files.tidy_journal).entries().values():
            at = parse_stamp(entry.at)
            if at is None or at < oldest or entry.id in held:
                continue
            what = TIDY_DONE_WORDS.get(entry.kind, "Tidied")
            key = f"journal:{entry.id}"
            if entry.state == tidy_mod.UNKNOWN:
                rows.append(ActivityRow(key, when_text(at, now, hour24), entry.account,
                                        f"Not known: Jarvis may have {what.lower()} one message (the check stopped "
                                        "midway). Look at it in Gmail.", state_text="Not known",
                                        tone=holo.TONE_AMBER))
            elif entry.state == tidy_mod.DONE and now - at > timedelta(minutes=20):
                undone = self.app_state.is_undone(key)
                rows.append(ActivityRow(key, when_text(at, now, hour24), entry.account,
                                        f"{what} one message; its receipt was lost (the check stopped midway).",
                                        state_text="Undone" if undone else what,
                                        tone=holo.TONE_STEEL if undone else holo.TONE_CYAN,
                                        can_undo=not undone and now - at <= timedelta(days=tidy_mod.UNDO_DAYS),
                                        undo_text="Undo"))
        return rows

    def _receipt_row(self, run: RunView, receipt: Mapping[str, Any], name: str, when: str, waiting: set[str],
                     store: Any) -> ActivityRow | None:
        receipt_id = receipt.get("id")
        if not isinstance(receipt_id, str) or not receipt_id:
            return None
        key = f"{run.id}:{receipt_id}"
        sender = str(receipt.get("name") or receipt.get("from") or "")
        subject = str(receipt.get("subject") or "")
        detail = f" {DOT} ".join(part for part in (sender, subject) if part)
        kind = receipt.get("kind")
        if kind == "tidy":
            return None                      # the morning inbox's filing: _tidy_row tells it (no "Matched a mail / Told")
        undone = self.app_state.is_undone(key)
        if kind == "card":
            card_id = str(receipt.get("card") or "")
            card_kind = str(receipt.get("card_kind") or "")
            title = str(receipt.get("title") or "")
            loaded = self._loaded.get(card_id)
            if not title and loaded is not None:
                title = loaded.title
            text = f"{_CARD_WORDS.get(card_kind, 'Card')}: {title}" if title else _CARD_WORDS.get(card_kind, "Card")
            if card_id in waiting:
                return ActivityRow(key, when, name, text, detail, "Waiting", holo.TONE_AMBER, can_undo=True,
                                   undo_tip=UNDO_TIP)
            if undone or self.app_state.is_withdrawn(card_id):
                return ActivityRow(key, when, name, text, detail, "Withdrawn", holo.TONE_STEEL)
            if store.is_decided(card_id):
                if (store.get(card_id) or {}).get("status") == STATUS_DENIED:
                    return ActivityRow(key, when, name, text, detail, "Denied", holo.TONE_STEEL)   # not "Decided"
                return ActivityRow(key, when, name, text, detail, "Decided", holo.TONE_OK)
            return ActivityRow(key, when, name, text, detail, "Gone", holo.TONE_STEEL)
        values = receipt.get("values") if isinstance(receipt.get("values"), Mapping) else {}
        found = ", ".join(f"{field_}: {value}" for field_, value in list(values.items())[:5]
                          if isinstance(field_, str) and isinstance(value, str) and value)
        text = f"Matched: {found}" if found else "Matched a mail"
        refused = str(receipt.get("refused") or "")
        return ActivityRow(key, when, name, text, detail, "Not made" if refused else "Told",
                           holo.TONE_STEEL if refused else holo.TONE_CYAN)

    # ---- the owner's clicks on the screen -------------------------------------------------------------------------

    def _note(self, text: str) -> None:
        """The answer to a click on the Agents screen, shown on it under the status line for SCREEN_NOTE_FOR (the
        app's own note shows only on the Briefing screen); away from it, the app's note as well."""
        self._screen_note = (text, self._now())
        self._show()
        if not self._on_screen():
            self.host._flash_note(text)

    def _save(self, agents: Sequence[Agent], rules: Sequence[Rule]) -> bool:
        if not self.definitions.save(agents, rules):
            self._note("Jarvis couldn't save the agents and rules (standing.json); nothing changed.")
            return False
        return True

    def _withdraw(self, card_ids: Iterable[str]) -> tuple[str, ...]:
        ids = tuple(card_id for card_id in card_ids if card_id and card_id not in self.host._jobs)
        if ids:
            self.app_state.mark("withdrawn", ids, self._now())
        return ids

    def _accounts(self) -> Mapping[str, Any]:
        return getattr(self.host, "_google_accounts", None) or {}

    def _signed_in(self, alias: str) -> bool:
        return standing_setup.signed_in(self._accounts().get(alias))

    def _turn_on_problem(self, job: Agent | Rule, *, edit: bool = True) -> str:
        """Why Turn on can't go yet ("" when it can). A draft's row says it on itself, and its Turn on is off, as
        the setup card's is (a click would change nothing on the screen). ``edit``: the setup card's words."""
        return standing_setup.turn_on_problem(job, self.config, self._accounts(), self.app_state.consented(),
                                              edit=edit)

    # ---- Sign in <alias>: the app's own sign-in of one account ------------------------------------------------

    def _signing(self, alias: str | None = None) -> bool:
        """The app's browser sign-in (``alias``: that account's) is queued or open."""
        try:
            return bool(self.host._signing_in(alias))
        except Exception:  # noqa: BLE001 - unknown: none
            return False

    def _signing_job(self, job: Agent | Rule) -> bool:
        """A sign-in of an account ``job`` reads is open (after "No, use another account" too): Turn on waits."""
        return any(self._signing(alias) for alias in job.accounts)

    def _turn_on_tip(self, job: Agent | Rule, problem: str) -> str:
        return problem or (SIGN_IN_RUNNING if self._signing_job(job) else "")

    def _sign_in_buttons(self, job: Agent | Rule) -> tuple[tuple[str, bool], ...]:
        """(alias, enabled) of each account ``job`` reads that is not signed in: all off while a sign-in is open (the
        app opens one at a time)."""
        busy = self._signing()
        return tuple((alias, not busy) for alias in standing_setup.signed_out(job, self._accounts()))

    def _sign_in_line(self, job: Agent | Rule, next_step: str, *, edit: bool = False) -> str:
        """What a draft's row or setup card says of its accounts' sign-in ("" when nothing): one open in the browser
        (its own, or another that keeps its Sign in off), else how the last one went (SCREEN_NOTE_FOR): signed in,
        then ``next_step`` (Turn on's problem now, or Turn on is ready); cancelled or failed (said while that account
        still waits for its sign-in)."""
        missing = standing_setup.signed_out(job, self._accounts())
        if self._signing_job(job) or (missing and self._signing()):
            return SIGN_IN_RUNNING
        now = self._now()
        latest: tuple[str, SignInSaid] | None = None
        for alias in job.accounts:
            said = self._sign_in_said.get(alias)
            if said is None or now - said.at > SCREEN_NOTE_FOR or (said.signed == (alias in missing)):
                continue                                  # old, or no longer true
            if latest is None or said.seq > latest[1].seq:
                latest = (alias, said)
        if latest is None:
            return ""
        alias, said = latest
        if said.signed:
            return f"{SIGNED_IN_TEXT.format(alias=alias)} {next_step or TURN_ON_READY}"
        return said.text + (" Or Edit and name another account." if edit else "")

    def _say_sign_in(self, alias: str, signed: bool, text: str = "") -> None:
        self._said_seq += 1
        self._sign_in_said[alias] = SignInSaid(signed, text, self._now(), self._said_seq)

    def _on_row_sign_in(self, _job_id: str, alias: str) -> None:
        self.sign_in(alias)

    def sign_in(self, alias: str) -> None:
        """Sign in <alias> (a draft's row or its setup card): that account's own Google sign-in, the app's
        (AppController._start_sign_in, as a card's Sign in and the Day view's Connect); the owner signs in, in the
        browser. Its row and card say "Finish the sign-in in your browser..." until on_sign_in hears how it went;
        a click that can't start it says why there."""
        host = self.host
        if self._closed or getattr(host, "state", "") == _quitting_state():
            return
        self._sign_in_said.pop(alias, None)
        if self._signed_in(alias) or self._signing():
            self._show()                                  # signed in meanwhile, or a sign-in is open (they say so)
            return
        why = ""
        if alias not in self._aliases():
            why = SIGN_IN_UNKNOWN.format(alias=alias)
        elif host._send_hold is not None or host._jobs:
            why = SIGN_IN_BUSY.format(alias=alias)        # the worker does one thing at a time: a Send, an approval
        elif alias not in (getattr(host, "_calendars", None) or {}) or host._start_calendar() is None:
            from .executor import CALENDAR_SETUP_NOTE

            why = f"{CALENDAR_SETUP_NOTE}; nothing changed."  # the app signs an account in through its calendar
        if why:
            self._say_sign_in(alias, False, why)
            logger.info("Standing: the %s account's sign-in did not start", logged_alias(alias))
            self._show()
            return
        logger.info("Standing: the %s account's sign-in, from the Agents screen", logged_alias(alias))
        host._start_sign_in(alias)
        self._show()

    def on_sign_in(self, alias: str, stage: str, problem: str = "", message: str = "") -> None:
        """The app's sign-in of ``alias`` moved on (ui.AppController._on_account_connect, whoever started it): open in
        the browser, or over: signed in (or it was already), or not (cancelled, failed, the old sign-in kept). The
        screen is built again: a draft's row and setup card say it (``message``: the app's own words, no address)."""
        if self._closed:
            return
        from .ui import _CONNECT_KEPT, _CONNECT_READY, _CONNECT_SIGN_IN, _CONNECT_SIGNED_IN

        try:
            if stage == _CONNECT_SIGN_IN:
                self._sign_in_said.pop(alias, None)     # a new try (again after "No, use another account")
            elif stage in (_CONNECT_SIGNED_IN, _CONNECT_READY):
                self._say_sign_in(alias, True)
                dialog = getattr(self.host, "_account_dialog", None)
                if dialog is not None and getattr(dialog, "alias", "") == alias:
                    # The app asks which Google account it is: its answer is heard at once ("No, use another
                    # account" opens the sign-in again, and Turn on waits for it).
                    dialog.finished.connect(lambda _result=0: None if self._closed else self._show())
            else:
                if stage == _CONNECT_KEPT:
                    text = f"{(message or SIGN_IN_FAILED.format(alias=alias)).rstrip('.')}."
                else:
                    why = (SIGN_IN_CANCELLED.format(alias=alias) if problem == PROBLEM_DENIED else
                           message.rstrip(". ") or SIGN_IN_FAILED.format(alias=alias))
                    text = f"{why}; nothing changed."
                if not self._signed_in(alias):
                    text += " " + SIGN_IN_AGAIN.format(alias=alias)
                self._say_sign_in(alias, False, text)
            self._show()
        except Exception as exc:  # noqa: BLE001 - the screen keeps what it showed
            logger.warning("Standing: a sign-in's end could not be shown (%s)", type(exc).__name__)

    def job_of(self, card_id: str) -> tuple[str, str] | None:
        """(job id, job name) of the agent or rule whose run brought the card ``card_id`` (trust.py names its kind group
        by it); None when the card is not one of a kept run."""
        run_id = self._card_runs.get(card_id)
        run = next((item for item in self.runs if item.id == run_id), None) if run_id is not None else None
        return (run.job_id, run.job_name) if run is not None else None

    def _cards_of(self, job_id: str) -> list[str]:
        waiting = self._waiting_ids()
        runs = {run.id: run for run in self.runs}
        return [card_id for card_id, run_id in self._card_runs.items()
                if card_id in waiting and runs.get(run_id) is not None and runs[run_id].job_id == job_id]

    def run_now(self, job_id: str) -> str:
        """Run now (an agent, live): asked through standing_requests, and a check started at once. Why not, in Jarvis's
        own words ("" when it was asked for)."""
        agent = next((item for item in self.agents if item.id == job_id), None)
        if agent is None or agent.status != STATUS_LIVE:
            return "That agent isn't on."
        if self.app_state.paused_all:
            return "Every agent is paused: Resume all on the Agents screen first."
        if not self.app_state.consented():
            return "First say yes on the Agents screen's card that explains what agents read."
        if not self.requests.ask(job_id, self._now()):
            self._note("Jarvis couldn't ask for that run; try again.")
            return "Jarvis couldn't ask for that run; try again."
        started = self.start_runner()
        logger.info("Standing: Run now for %s (%s)", job_id, "a check started" if started else "the next check takes it")
        self._show()
        return ""

    def toggle_pause(self, job_id: str) -> None:
        """Pause (its waiting cards are withdrawn) or Resume a live or paused job."""
        agents, rules = list(self.agents), list(self.rules)
        for group in (agents, rules):
            for index, job in enumerate(group):
                if job.id != job_id or job.status not in (STATUS_LIVE, STATUS_PAUSED):
                    continue
                pausing = job.status == STATUS_LIVE
                try:
                    group[index] = with_status(job, STATUS_PAUSED if pausing else STATUS_LIVE)
                except DefinitionError:
                    return
                if not self._save(agents, rules):
                    return
                withdrawn = self._withdraw(self._cards_of(job_id)) if pausing else ()
                if pausing and withdrawn:
                    self.app_state.keep_paused_cards(job_id, withdrawn)
                elif not pausing:
                    back = self.app_state.take_paused_cards(job_id)
                    if back:
                        self.app_state.unmark("withdrawn", back)
                logger.info("Standing: %s %s %s (%d card(s) withdrawn)", job.kind, job_id,
                            "paused" if pausing else "resumed", len(withdrawn))
                self.reload(announce=False)
                return

    def delete_job(self, job_id: str) -> None:
        """Delete a job (its waiting cards are withdrawn); Undo on the screen for ten minutes brings both back."""
        job = self._jobs().get(job_id)
        if job is None:
            return
        agents = [item for item in self.agents if item.id != job_id]
        rules = [item for item in self.rules if item.id != job_id]
        if not self._save(agents, rules):
            return
        withdrawn = self._withdraw(self._cards_of(job_id))
        self._deleted[job_id] = (job, withdrawn, self._now())
        logger.info("Standing: %s %s deleted (%d card(s) withdrawn)", job.kind, job_id, len(withdrawn))
        self.reload(announce=False)

    def undo_delete(self, job_id: str = "") -> None:
        if not self._deleted:
            return
        job_id = job_id or next(reversed(self._deleted))
        if job_id not in self._deleted:
            return
        job, withdrawn, _at = self._deleted.pop(job_id)
        agents, rules = list(self.agents), list(self.rules)
        if job.id not in self._jobs():
            (agents if isinstance(job, Agent) else rules).append(job)
            if not self._save(agents, rules):
                return
        if withdrawn:
            self.app_state.unmark("withdrawn", withdrawn)
        logger.info("Standing: %s %s brought back", job.kind, job.id)
        self.reload(announce=False)

    def toggle_pause_all(self) -> None:
        paused = not self.app_state.paused_all
        if not self.app_state.set_paused_all(paused):
            self._note("Jarvis couldn't save that (standing_app.json); nothing changed.")
            return
        logger.info("Standing: Pause all %s", "on" if paused else "off")
        self.reload(announce=False)

    def undo_receipt(self, key: str) -> None:
        """A receipt's Undo: its card, still waiting, is withdrawn from Approvals (nothing was sent); a tidy-up's row
        takes off Jarvis's change (undo_tidy)."""
        if key.endswith(":tidy"):
            self.undo_tidy(key)
            return
        if key.startswith("journal:"):
            entry = tidy_mod.TidyJournal(self.files.tidy_journal).entries().get(key.partition(":")[2])
            if entry is not None and entry.state == tidy_mod.DONE and not self.app_state.is_undone(key):
                self._undo_change(key, entry.account, entry.message, entry.thread,
                                  {"done": True, "kind": entry.kind, "add": list(entry.add),
                                   "remove": list(entry.remove)}, parse_stamp(entry.at), entry.rule)
            return
        run_id, _, receipt_id = key.partition(":")
        run = next((item for item in self.runs if item.id == run_id), None)
        receipt = next((item for item in (run.receipts if run is not None else ())
                        if item.get("id") == receipt_id), None)
        if receipt is None or receipt.get("kind") != "card":
            return
        card_id = str(receipt.get("card") or "")
        if card_id not in self._waiting_ids() or card_id in self.host._jobs:
            return
        self._withdraw([card_id])
        self.app_state.mark("undone", [key], self._now())
        logger.info("Standing: a card of run %s withdrawn from its receipt", run_id)
        self.reload(announce=False)

    def clear_reports(self) -> None:
        """Clear: the reports and receipts on this PC go now (a run still holding a waiting card keeps its file until
        that card is decided; its report and receipts no longer show)."""
        now = self._now()
        if not self.app_state.clear_runs(now):
            self._note("Jarvis couldn't clear them (standing_app.json); nothing changed.")
            return
        pending = self._pending_ids()
        kept = 0
        gone = 0
        for run in list(self.runs):
            if self._keeps(run, pending):
                kept += 1
                continue
            try:
                (self.files.runs / run.name).unlink()
                gone += 1
            except OSError:
                continue
        logger.info("Standing: cleared %d run file(s); %d kept for what still waits", gone, kept)
        self.reload(announce=False)

    def _on_link(self, link_id: str) -> None:
        if link_id.startswith(DOCS_LINK):
            docs = getattr(self.host, "docs", None)
            if docs is not None:
                docs.open(link_id[len(DOCS_LINK):], screen=True)
            return
        if link_id == UNDO_DELETE_LINK or link_id.startswith(UNDO_DELETE_LINK + ":"):
            self.undo_delete(link_id.partition(":undo-delete:")[2] if ":undo-delete:" in link_id else "")
        elif link_id == INSTALLER_LINK:
            self._note(INSTALLER_TEXT)
        elif link_id == CONSENT_LINK:
            self._consent_later = False
            self._show()
        elif link_id == RADAR_LINK:
            if not self.app_state.set_radar_hidden(False):
                self._note("Jarvis couldn't save that (standing_app.json); nothing changed.")
            self._show()
        elif link_id.startswith(TIDY_LINK):
            self._tidy_later.discard(link_id[len(TIDY_LINK):])
            self._show()

    # ---- tidy-up: its Undo and its own sign-in --------------------------------------------------------------------

    def _tidy_accounts(self) -> Mapping[str, Any]:
        """The app's tidy-up sign-ins (executor.build_tidy_accounts; the app saves them, as it does every sign-in)."""
        if self._tidy_built is None:
            if not getattr(getattr(self.config, "calendar", None), "enabled", True):
                self._tidy_built = {}
            else:
                from .executor import build_tidy_accounts

                self._tidy_built = dict(build_tidy_accounts(self.config, persist=True))
        return self._tidy_built

    def forget_tidy(self, alias: str) -> None:
        """The app's "No, use another account" for ``alias``: its tidy-up sign-in, kept in memory here, is forgotten
        too (on a worker: it deletes the file; the action worker deletes it as well, for when it was never loaded
        here), so no tidy-up or Undo uses the wrong Google account's sign-in. The next tidy-up asks for its own
        sign-in again."""
        account = (self._tidy_built or {}).get(alias)
        if account is None or not callable(getattr(account, "forget", None)):
            return
        logger.info("Standing: the %s account's tidy-up sign-in is forgotten with its main sign-in",
                    logged_alias(alias))

        def work() -> None:
            try:
                account.forget("disconnected", problem=PROBLEM_SIGNED_OUT)
            except Exception as exc:  # noqa: BLE001 - google_auth logged it; the action worker deletes the file too
                logger.warning("Standing: could not forget the %s account's tidy-up sign-in (%s)",
                               logged_alias(alias), type(exc).__name__)

        self.thread_runner(work)

    def _tidy_client(self, alias: str) -> Any:
        account = self.tidy_accounts().get(alias)
        return tidy_mod.GmailTidy(account) if account is not None else None

    def undo_tidy(self, key: str) -> None:
        """Take off exactly Jarvis's change (on a worker): the message's labels read again, and changed back only when
        they are still exactly what he left, within UNDO_DAYS; journalled before the call (standing_tidy_undo.jsonl)."""
        run_id, _, rest = key.partition(":")
        receipt_id = rest[:-len(":tidy")] if rest.endswith(":tidy") else ""
        run = next((item for item in self.runs if item.id == run_id), None)
        receipt = next((item for item in (run.receipts if run is not None else ()) if item.get("id") == receipt_id),
                       None)
        made = receipt.get("tidy") if receipt is not None else None
        if (receipt is None or not isinstance(made, Mapping) or self.app_state.is_undone(key)
                or key in self._tidy_busy):
            return
        self._undo_change(key, str(receipt.get("account") or ""), str(receipt.get("message") or ""),
                          str(receipt.get("thread") or ""), made,
                          parse_stamp(made.get("at")) or (run.ended if run is not None else None),
                          run.job_id if run is not None else "")

    def _undo_change(self, key: str, alias: str, message: str, thread: str, made: Mapping[str, Any],
                     done_at: datetime | None, rule_id: str) -> None:
        try:
            change = tidy_mod.Change(tuple(str(item) for item in list(made.get("add") or ())),
                                     tuple(str(item) for item in list(made.get("remove") or ()))).reverse()
        except TypeError:
            self._note(UNDO_PROBLEMS["changed"])
            return
        client = self.tidy_for(alias)
        if client is None:
            self._note(UNDO_PROBLEMS["signed_out"])
            return
        self._tidy_busy.add(key)
        self._show()
        now = self._now()
        journal = tidy_mod.TidyJournal(self.files.data_dir / UNDO_FILE)
        logger.info("Standing: undoing a tidy-up of rule %s", rule_id)

        def work() -> None:
            problem = ""
            try:
                labels_now = client.labels_of(message)
                problem = tidy_mod.undo_problem(made, labels_now, now, done_at)
                if not problem:
                    entry = journal.begin(rule=rule_id, account=alias, message=message,
                                          thread=thread, kind=f"undo-{made.get('kind')}",
                                          change=change, before=labels_now, now=now)
                    try:
                        after = client.modify(message, add=change.add, remove=change.remove)
                    except Exception:  # noqa: BLE001 - Gmail refused it: journalled
                        journal.failed(entry, now)
                        raise
                    journal.done(entry, after, now)
            except Exception as exc:  # noqa: BLE001 - nothing (more) changed
                logger.info("Standing: a tidy-up's Undo failed (%s)", type(exc).__name__)
                problem = problem or "failed"
            self._tidyUndone.emit(key, problem)

        self.thread_runner(work)

    def _on_tidy_undone(self, key: str, problem: str) -> None:
        self._tidy_busy.discard(key)
        if self._closed:
            self._undo_queue.clear()
            return
        if problem:
            self._note(UNDO_PROBLEMS.get(problem, UNDO_PROBLEMS["failed"]))
            if problem in ("changed", "too_old"):
                self._tidy_refused[key] = problem          # not offered again: it is not Jarvis's change any more
            else:
                self._undo_queue.clear()                   # Gmail or the sign-in said no: the rest would say it again
        else:
            self.app_state.mark("undone", [key], self._now())
            logger.info("Standing: a tidy-up was undone")
        self.reload(announce=False)
        self._undo_next()

    # ---- the morning inbox run in the Approvals lists (ui._own_items) ------------------------------------------------

    def inbox_live(self) -> bool:
        """A Morning inbox agent is on ([autonomy] inbox is the switch ui lists next to it)."""
        return any(agent.status == STATUS_LIVE and radar.is_inbox(agent) for agent in self.agents)

    def _inbox_undoable(self, run: RunView) -> list[str]:
        """The receipt keys of the mails an inbox run filed that its Undo can still take back (not undone, not left)."""
        keys: list[str] = []
        for receipt in run.receipts:
            made = receipt.get("tidy")
            receipt_id = receipt.get("id")
            if (receipt.get("kind") != "tidy" or not isinstance(made, Mapping) or made.get("kind") != "archive"
                    or not made.get("done") or not isinstance(receipt_id, str)):
                continue
            key = f"{run.id}:{receipt_id}:tidy"
            if self.app_state.is_undone(key) or self._tidy_refused.get(key) in ("changed", "too_old"):
                continue
            keys.append(key)
        return keys

    def inbox_filed_today(self) -> list[tuple[str, int, datetime, bool]]:
        """One entry for each morning inbox run that started today and filed mail that is still filed: (its run id, how
        many emails, when, whether an Undo is running), newest first."""
        today = self._now().astimezone().date()
        found: list[tuple[str, int, datetime, bool]] = []
        for run in reversed(self.runs):
            if run.job_kind != KIND_AGENT or not run.inbox or run.started is None:
                continue
            if run.started.astimezone().date() != today:
                continue
            keys = self._inbox_undoable(run)
            if keys:
                busy = any(key in self._tidy_busy or key in self._undo_queue for key in keys)
                found.append((run.id, len(keys), run.started, busy))
        return found

    def undo_inbox_run(self, run_id: str) -> None:
        """"Undo all" on a "Filed N emails" line: each filed mail goes back through the Agents screen's own Undo (labels read
        again, changed back only when still exactly as Jarvis left them), one after another."""
        run = next((item for item in self.runs if item.id == run_id), None)
        if run is None or self._closed or self._undo_queue:
            return
        self._undo_queue = [key for key in self._inbox_undoable(run) if key not in self._tidy_busy]
        logger.info("Standing: undoing %d filed mail(s) of an inbox run", len(self._undo_queue))
        self._undo_next()

    def _undo_next(self) -> None:
        while self._undo_queue:
            key = self._undo_queue.pop(0)
            self.undo_tidy(key)
            if key in self._tidy_busy:
                return                                    # on its way: its answer starts the next
            if not self.app_state.is_undone(key) and self._tidy_refused.get(key) is None:
                self._undo_queue.clear()                  # it did not start (signed out ...): its note said why

    def _tidy_wanted(self, *, later: bool = False) -> list[str]:
        """Accounts a rule of the owner's would tidy whose tidy-up sign-in (or its yes) is still missing (``later``:
        also those whose card the owner put away with Not now)."""
        wanted: list[str] = []
        accounts = [rule.account for rule in self.rules if rule.tidy.kind] + self._inbox_accounts()
        for alias in accounts:
            if alias in wanted or (alias in self._tidy_later and not later):
                continue
            if not standing_setup.can_tidy(self.config, alias):
                continue                                  # the setup card says how to add the feature
            account = self.tidy_accounts().get(alias)
            signed = False
            try:
                signed = account is not None and bool(account.is_signed_in(tidy_mod.TIDY_FEATURE))
            except Exception:  # noqa: BLE001 - unknown: ask
                signed = False
            if not signed or not self.app_state.tidy_consented(alias):
                wanted.append(alias)
        return wanted

    def _inbox_accounts(self) -> list[str]:
        """The accounts a live Morning inbox agent files mail of (nothing while [autonomy] inbox or inbox_file is off)."""
        table = getattr(self.config, "autonomy", None)
        if not inbox_mod.enabled(self.config) or not bool(getattr(table, "inbox_file", True)):
            return []
        found: list[str] = []
        for agent in self.agents:
            if agent.status == STATUS_LIVE and radar.is_inbox(agent):
                found += [source.account for source in agent.mail if source.account not in found]
        return found

    def tidy_sign_in(self, alias: str) -> None:
        """The tidy-up card's button: the owner's yes kept, then the account's tidy-up sign-in on a worker (the owner
        signs in, in the browser; nothing is asked for but gmail.modify and who the account is)."""
        account = self.tidy_accounts().get(alias)
        if account is None or alias in self._tidy_busy:
            return
        try:
            bound = account.binding() is not None
        except Exception:  # noqa: BLE001 - unknown: not bound
            bound = False
        if not bound:
            self._note(f"Sign the {alias} account in first (a card's Sign in, or Connect in the Day view); "
                       "the tidy-up's sign-in must be the same Google account.")
            return
        if not self.app_state.set_tidy_consent(alias, True, self._now()):
            self._note("Jarvis couldn't save that (standing_app.json); nothing changed.")
            return
        self._tidy_busy.add(alias)
        self._show()
        logger.info("Standing: the tidy-up sign-in of the %s account", alias)

        def work() -> None:
            problem = ""
            try:
                if not account.is_signed_in(tidy_mod.TIDY_FEATURE):
                    account.sign_in()
                if account.change_problem()[0] == "identity":
                    account.disconnect()                  # another Google account: its sign-in is not kept
                    problem = "identity"
            except Exception as exc:  # noqa: BLE001 - cancelled, denied or not set up: the card says so
                problem = problem or type(exc).__name__
            self._tidySigned.emit(alias, problem)

        self.thread_runner(work)

    def _on_tidy_signed(self, alias: str, problem: str) -> None:
        self._tidy_busy.discard(alias)
        if self._closed:
            return
        if problem == "identity":
            self._note(f"That was another Google account than the {alias} account's: sign in for tidy-up "
                       "with the same one. Nothing was kept.")
        elif problem:
            self._note("The tidy-up sign-in did not finish; nothing was changed. Try again from the card.")
        self.reload(announce=False)

    def _tidy_cards(self) -> list[NoticeCard]:
        cards = []
        inbox_only = set(self._inbox_accounts()) - {rule.account for rule in self.rules if rule.tidy.kind}
        for alias in self._tidy_wanted():
            busy = alias in self._tidy_busy
            what = "your morning inbox" if alias in inbox_only else "your rules"
            cards.append(NoticeCard(TIDY_CARD + alias, "Tidy-up needs its own sign-in",
                                    f"Let Jarvis tidy {alias} mail for {what}", TIDY_CARD_LINES,
                                    (CardButton("signin", "Sign in for tidy-up", LOOK_AMBER, enabled=not busy),
                                     CardButton("later", "Not now", LOOK_GHOST, enabled=not busy)),
                                    note="Finish the sign-in in your browser..." if busy else ""))
        return cards

    # ---- setting a job up ([standing]: "agent:" / "rule:", the planner's hand-off) --------------------------------

    def live_agent_names(self) -> tuple[str, ...]:
        """The live agents' names, for "run <name>" (ask.routes)."""
        return tuple(agent.name for agent in self.agents if agent.status == STATUS_LIVE)

    def handoff_allowed(self) -> bool:
        """An Ask's first run may hand a standing job's request to the setup (AskPlanner.standing_allowed)."""
        return not self._closed

    def on_route(self, kind: str, payload: str) -> None:
        """A typed shortcut (ask.routes ROUTE_STANDING): "run" with an agent's name, or "agent" / "rule" with the
        owner's own sentence."""
        if kind == "run":
            self.run_by_name(payload)
        else:
            self.setup_from_words(kind, payload)

    def run_by_name(self, name: str) -> None:
        agent = next((item for item in self.agents if item.status == STATUS_LIVE
                      and item.name.casefold() == " ".join(name.split()).casefold()), None)
        if agent is None:
            self.host._jarvis("No agent of that name is on.", tone=_warn_tone(), context=False)
            return
        problem = self.run_now(agent.id)
        if problem:
            self.host._jarvis(problem, tone=_warn_tone(), context=False)
            return
        self.host._jarvis(f"Running {agent.name} now; what it finds comes to the Agents screen.",
                          link=(VIEW_TEXT, VIEW_LINK), context=False)

    def _engine_obj(self) -> Any:
        if self._engine is None:
            self._engine = self.engine_factory()
        return self._engine

    def _open_screen(self) -> None:
        from .ui import SCREEN_AGENTS

        self.host.window.reading.set_tab(SCREEN_AGENTS)

    def setup_from_words(self, kind: str, words: str) -> None:
        """Set a job up from the owner's own sentence: one setup run on a worker, then a draft on the setup card (a
        rule's Turn on runs its dry run first). Never words a planner wrote."""
        if self._closed:
            return
        if self._busy:
            # Typed in the bar (or an Ask's hand-off): said there, and the sentence the bar took goes back into it.
            bar = self.host.window.reading.command_bar
            bar.give_back(bar.last_request())
            bar.set_status(SETUP_BUSY_TEXT, _warn_tone())
            return
        try:
            words = check_words(words)
        except SetupRefused as refused:
            self._setup = standing_setup.SetupDraft(" ".join(str(words or "").split())[:200], kind, note=str(refused))
            self._show()
            self._open_screen()
            return
        self._work_seq += 1
        seq = self._work_seq
        self._busy = "setup"
        self._setup = standing_setup.SetupDraft(words, kind if kind in (KIND_AGENT, KIND_RULE) else "", busy="setup")
        self._show()
        self._open_screen()
        engine, now = self._engine_obj(), self._now()
        logger.info("Standing: setting up a %s from the owner's sentence", kind or "job")

        def work() -> None:
            try:
                outcome = standing_setup.run_setup(engine, words, self.config, self.usage, now=now,
                                                   time_zone_name=now.tzname() or "", labels=self._labels,
                                                   accounts=getattr(self.host, "_google_accounts", None) or {})
            except Exception as exc:  # noqa: BLE001 - the card says so; nothing was saved
                logger.warning("Standing: a setup stopped (%s)", type(exc).__name__)
                outcome = standing_setup.SetupOutcome(refusal=SETUP_FAILED_TEXT)
            self._setupDone.emit(outcome, seq)

        self.thread_runner(work)

    def _labels(self, alias: str) -> list[tuple[str, str]]:
        """The account's own Gmail labels (a label tidy-up's label must be one of them): read on the worker."""
        reader = self.reader_for(alias)
        try:
            return list(reader.labels()) if reader is not None and callable(getattr(reader, "labels", None)) else []
        except Exception:  # noqa: BLE001 - none found: the setup says to make the label first
            return []

    def _on_setup_done(self, outcome: Any, seq: int) -> None:
        if seq != self._work_seq or self._closed:
            return
        self._busy = ""
        draft = self._setup or standing_setup.SetupDraft("")
        if outcome.job is None:
            self._setup = replace(draft, busy="", say=outcome.say,
                                  note=NEITHER_TEXT if outcome.neither else (outcome.refusal or SETUP_FAILED_TEXT))
            self._show()
            return
        job = outcome.job
        agents, rules = list(self.agents), list(self.rules)
        (agents if isinstance(job, Agent) else rules).append(job)
        if not self._save(agents, rules):
            self._setup = replace(draft, busy="", note="Jarvis couldn't save it (standing.json); nothing was kept.")
            self._show()
            return
        self._setup = replace(draft, busy="", job=job, say=outcome.say, note="")
        self.host._jarvis(f"I set up {job.name} as a draft: check it on the Agents screen before it goes on.",
                          link=(VIEW_TEXT, VIEW_LINK), context=False)
        self.reload(announce=False)

    def dry_run(self, rule_id: str) -> None:
        """A rule's dry run over the last 30 days of its mail, on a worker: nothing is proposed or tidied."""
        rule = next((item for item in self.rules if item.id == rule_id), None)
        if rule is None or self._closed:
            return
        if self._busy:
            self._note(SETUP_BUSY_TEXT)
            return
        self._work_seq += 1
        seq = self._work_seq
        self._busy = f"dry:{rule_id}"
        if self._setup is None or self._setup.job is None or self._setup.job.id != rule_id:
            self._setup = standing_setup.SetupDraft(rule.sentence, KIND_RULE, job=rule)
        self._setup = replace(self._setup, busy="dry", note="")
        self._show()
        self._open_screen()
        engine, now = self._engine_obj(), self._now()
        reader = self.reader_for(rule.account)
        logger.info("Standing: a dry run of rule %s", rule_id)

        def work() -> None:
            try:
                own = list(reader.own_addresses()) if reader is not None else []
            except Exception:  # noqa: BLE001 - without them a mail of the owner's is judged like any other
                own = []
            try:
                outcome = standing_setup.run_dry(engine, rule, reader, self.config, self.usage, now=now,
                                                 time_zone_name=now.tzname() or "", own=own)
            except Exception as exc:  # noqa: BLE001 - the card says so; nothing was kept
                logger.warning("Standing: a dry run stopped (%s)", type(exc).__name__)
                outcome = standing_setup.DryOutcome(refusal="Jarvis couldn't finish the dry run; try again.")
            self._dryDone.emit(rule_id, outcome, seq)

        self.thread_runner(work)

    def _on_dry_done(self, rule_id: str, outcome: Any, seq: int) -> None:
        if seq != self._work_seq or self._closed:
            return
        self._busy = ""
        turn_on = self._turn_on_after == rule_id
        self._turn_on_after = ""
        draft = self._setup
        self.agents, self.rules = self.definitions.load()          # as it is now: a click may have come meanwhile
        current = next((item for item in self.rules if item.id == rule_id), None)
        if outcome.rule is not None and current is not None and outcome.rule.dry_run is not None:
            merged = replace(current, dry_run=outcome.rule.dry_run)      # only the dry run is the run's
            if merged.status == STATUS_DRAFT:
                merged = with_status(merged, STATUS_TRIED)
            rules = [merged if item.id == rule_id else item for item in self.rules]
            if self._save(self.agents, rules):
                self.rules = rules
                current = merged
        job = current
        if draft is not None and draft.job is not None and draft.job.id == rule_id:
            self._setup = replace(draft, job=job, busy="", dry=outcome, note=outcome.refusal)
        self.reload(announce=False)
        if turn_on and not outcome.refusal and current is not None and current.dry_run is not None:
            self.turn_on(rule_id)

    def turn_on(self, job_id: str) -> None:
        """Turn on a draft agent or rule: consent given, and each of its accounts' Google account recorded (the
        background check refuses a changed one). A rule with no dry run yet gets it inside this one click: it goes on
        when the dry run found nothing wrong (a refusal or a failure leaves it as it was, with the reason on its card);
        what a reply or another card would do still waits for its own click."""
        job = self._jobs().get(job_id)
        if job is None or job.status not in (STATUS_DRAFT, STATUS_TRIED, STATUS_PAUSED):
            return
        accounts = self._accounts()
        on_card = self._setup is not None and self._setup.job is not None and self._setup.job.id == job_id
        problem = self._turn_on_problem(job, edit=on_card)
        if not problem and self._signing_job(job):
            self._show()                                  # its account's sign-in is open: the row and card say so
            return
        if problem:
            if on_card:
                self._setup = replace(self._setup, note=problem)
                self._show()
            else:
                self._note(problem)
            return
        if isinstance(job, Rule) and job.dry_run is None:
            # One Turn on: its dry run runs first, inside this click; when it finds nothing wrong the rule goes on
            # (_on_dry_done calls this again), and its row says what the dry run found.
            self._turn_on_after = job_id
            self.dry_run(job_id)
            if self._busy != f"dry:{job_id}":
                self._turn_on_after = ""                  # it did not start (something else runs): said there
            return
        landed = self._make_lands(job)
        if isinstance(landed, str):
            if on_card:
                self._setup = replace(self._setup, note=landed)
                self._show()
            else:
                self._note(landed)
            return
        job = landed
        try:
            on = with_status(replace(job, bindings=standing_setup.bindings_of(job, accounts)), STATUS_LIVE)
        except DefinitionError:
            return
        agents = [on if item.id == job_id else item for item in self.agents]
        rules = [on if item.id == job_id else item for item in self.rules]
        if not self._save(agents, rules):
            return
        if self._setup is not None and self._setup.job is not None and self._setup.job.id == job_id:
            self._setup = None
        logger.info("Standing: %s %s turned on", job.kind, job_id)
        found = standing_setup.dry_words(on) if isinstance(on, Rule) else ""
        self.host._jarvis(f"{job.name} is on." + (f" {found}." if found else ""), link=(VIEW_TEXT, VIEW_LINK),
                          context=False)
        self.reload(announce=False)

    def _make_lands(self, job: Agent | Rule) -> Agent | Rule | str:
        """Turn on approves where an agent writes: a new document or sheet is made now (empty: what each run writes
        waits in it for the owner's Keep). The job as it goes on, or why it can't."""
        if not isinstance(job, Agent) or not job.lands or job.lands[1]:
            return job
        docs = getattr(self.host, "docs", None)
        if docs is None:
            return DOCS_OFF_TEXT
        # One of that name made since the setup (or the Radar Add): used as it is, nothing written to it.
        found = docs.store.find_by_name(job.lands_name, job.lands[0])
        if found is not None:
            return replace(job, lands=(job.lands[0], found.id), lands_columns=(), lands_keys=1)
        item_id = docs.make_for_agent(job.lands[0], job.lands_name, job.lands_columns, keys=job.lands_keys)
        if not item_id:
            return DOCS_NOT_MADE_TEXT
        return replace(job, lands=(job.lands[0], item_id), lands_columns=(), lands_keys=1)

    def discard_setup(self) -> None:
        draft, self._setup = self._setup, None
        job = draft.job if draft is not None else None
        if job is not None and job.status in (STATUS_DRAFT, STATUS_TRIED):
            agents = [item for item in self.agents if item.id != job.id]
            rules = [item for item in self.rules if item.id != job.id]
            self._save(agents, rules)
            logger.info("Standing: draft %s %s discarded", job.kind, job.id)
        self.reload(announce=False)

    def _to_bar(self, text: str) -> None:
        """Home, with ``text`` in the bar and the cursor at its end, nothing selected (the Agents screen has no bar;
        and a field focused this way would select its whole text, so the owner's typing would replace "rule: ")."""
        from .ui import SCREEN_HOME

        reading = self.host.window.reading
        reading.set_tab(SCREEN_HOME)
        bar = reading.command_bar
        bar.set_text(text)
        bar.focus_input()
        bar.input.deselect()
        bar.input.end(False)

    def prefill(self, kind: str) -> None:
        """New rule / New agent: Home, with "rule: " or "agent: " in the bar and the cursor after it."""
        self._to_bar(f"{kind}: ")

    def edit_job(self, job_id: str) -> None:
        """A draft row's Edit (an agent or rule not on yet): Home, with its words back in the bar ("agent: ..." /
        "rule: ...") and the cursor at their end, to reword (name another account, say) and set up again; the draft
        goes, as the setup card's Edit does. Nothing else changes: it never ran, and its dry run read only."""
        job = self._jobs().get(job_id)
        if job is None or job.status not in (STATUS_DRAFT, STATUS_TRIED) or self._busy or self._closed:
            return
        if self._setup is not None and self._setup.job is not None and self._setup.job.id == job_id:
            self.edit_setup()
            return
        words = job.words if isinstance(job, Agent) else job.sentence
        if not self._save([item for item in self.agents if item.id != job_id],
                          [item for item in self.rules if item.id != job_id]):
            return
        logger.info("Standing: draft %s %s back in the bar to edit", job.kind, job_id)
        self.reload(announce=False)
        self._to_bar(f"{job.kind}: {words}")

    def edit_setup(self) -> None:
        """Edit: Home, with the owner's sentence back in the bar ("agent: ..." / "rule: ...") and the cursor at its
        end, to reword and set up again; the draft goes."""
        draft = self._setup
        if draft is None:
            return
        kind = draft.kind or (draft.job.kind if draft.job is not None else KIND_AGENT)
        self.discard_setup()
        self._to_bar(f"{kind}: {draft.words}")

    # ---- Radar: ready-made agents (build plan item 6) -------------------------------------------------------------

    def _docs_on(self) -> bool:
        return (getattr(getattr(self.config, "docs", None), "enabled", True)
                and getattr(self.host, "docs", None) is not None)

    def add_preset_card(self, key: str) -> None:
        """The Radar card's Internships / Hackathons / Deadlines / Subscriptions: that preset's draft, made here from
        fixed data (no run, no usage, nothing leaves the PC), saved as a setup's draft is and shown on the setup card
        to check, Turn on, Edit or Discard."""
        if self._closed:
            return
        if self._busy:
            self._note(SETUP_BUSY_TEXT)
            return
        preset = radar.preset_of(key)
        if preset is None:
            return
        outcome = standing_setup.add_preset(key, self.config, self._accounts(), now=self._now())
        if outcome.job is None:
            self._note(outcome.refusal or SETUP_FAILED_TEXT)
            return
        if not self._save([*self.agents, outcome.job], list(self.rules)):
            return
        self._setup = standing_setup.SetupDraft(preset.words, KIND_AGENT, job=outcome.job, preset=preset.key)
        self.reload(announce=False)
        self._open_screen()

    def _radar_offer(self) -> tuple[Any, ...]:
        """The ready-made agents the Radar card offers: those not added yet; with Documents off only the Morning inbox
        (it needs no sheet)."""
        offered = radar.missing(self.agents)
        if self._docs_on():
            return offered
        return tuple(preset for preset in offered if preset.key == radar.INBOX_KEY)

    def _radar_cards(self) -> list[NoticeCard]:
        offered = self._radar_offer()
        if not offered or self.app_state.radar_hidden or self._busy or self._setup is not None:
            return []
        buttons = [CardButton(preset.key, preset.label, LOOK_GO) for preset in offered]
        buttons.append(CardButton("hide", "Hide", LOOK_GHOST))
        return [NoticeCard(RADAR_CARD, RADAR_KICKER, RADAR_TITLE, RADAR_LINES, tuple(buttons), tone=holo.TONE_CYAN)]

    def _on_card(self, card_id: str, action: str) -> None:
        if card_id == START_CARD and action in (KIND_RULE, KIND_AGENT):
            self.prefill(action)
            return
        if card_id == RADAR_CARD:
            if action == "hide":
                if not self.app_state.set_radar_hidden(True):
                    self._note("Jarvis couldn't save that (standing_app.json); nothing changed.")
                self._show()
            else:
                self.add_preset_card(action)
            return
        if card_id.startswith(TIDY_CARD):
            alias = card_id[len(TIDY_CARD):]
            if action == "signin":
                self.tidy_sign_in(alias)
            elif action == "later":
                self._tidy_later.add(alias)
                self._show()
            return
        if card_id == CONSENT_CARD:
            if action == "yes":
                if self.app_state.set_consent(True, self._now()):
                    logger.info("Standing: the owner said yes to the consent card")
                else:
                    self._note("Jarvis couldn't save that (standing_app.json); nothing changed.")
            elif action == "later":
                self._consent_later = True
            self.reload(announce=False)
            return
        if card_id != SETUP_CARD or self._setup is None:
            return
        job = self._setup.job
        if action.startswith(SIGN_IN_ACTION) and job is not None:
            self.sign_in(action[len(SIGN_IN_ACTION):])
        elif action == "dry" and job is not None:
            self.dry_run(job.id)
        elif action == "on" and job is not None:
            self.turn_on(job.id)
        elif action == "edit":
            self.edit_setup()
        elif action in ("discard", "dismiss"):
            self.discard_setup()

    def _notice_cards(self) -> list[NoticeCard]:
        """The cards at the top of the Agents screen: the start, consent and tidy-up cards, the setup card, then the
        Radar card (while Documents are on, it is not hidden, no setup card shows, nothing runs and a preset is
        left)."""
        return self._job_cards() + self._radar_cards()

    def _job_cards(self) -> list[NoticeCard]:
        cards: list[NoticeCard] = []
        consented = self.app_state.consented()
        if not self.agents and not self.rules and self._setup is None:
            cards.append(NoticeCard(START_CARD, "Set one up", "Tell Jarvis what to keep an eye on", START_LINES,
                                    (CardButton("rule", "New rule", LOOK_GO),
                                     CardButton("agent", "New agent", LOOK_GHOST)), tone=holo.TONE_CYAN))
        if not consented and not self._consent_later and (self.agents or self.rules or self._setup is not None):
            cards.append(NoticeCard(CONSENT_CARD, standing_setup.CONSENT_KICKER, standing_setup.CONSENT_TITLE,
                                    standing_setup.consent_lines(self.settings),
                                    (CardButton("yes", standing_setup.CONSENT_YES, LOOK_AMBER),
                                     CardButton("later", standing_setup.CONSENT_LATER, LOOK_GHOST))))
        if consented:
            cards += self._tidy_cards()
        draft = self._setup
        if draft is None:
            return cards
        if draft.busy == "setup":
            cards.append(NoticeCard(SETUP_CARD, "Setting it up", draft.words,
                                    ("Jarvis is reading your sentence; this takes a few seconds.",), (),
                                    tone=holo.TONE_CYAN))
            return cards
        job = draft.job
        if job is None:
            cards.append(NoticeCard(SETUP_CARD, "Couldn't set that up", draft.words, (draft.note,),
                                    (CardButton("edit", "Edit", LOOK_GO), CardButton("dismiss", "Dismiss", LOOK_GHOST)),
                                    tone=holo.TONE_STEEL))
            return cards
        lines = list(standing_setup.job_lines(job, self.config, self._hour24(),
                                              does=job.words if draft.preset and isinstance(job, Agent) else ""))
        if draft.say:
            lines.append(f"Jarvis's note: {draft.say}")
        if draft.dry is not None:
            lines += list(standing_setup.dry_lines(job, draft.dry)) if isinstance(job, Rule) else []
        lines.append(standing_setup.PRIVACY_LINE)
        problem = self._turn_on_problem(job)              # the card's words: its Edit can name another account
        busy = draft.busy == "dry"
        not_on = job.status in (STATUS_DRAFT, STATUS_TRIED)
        # Sign in <alias> first: Turn on waits for it, and a rule's dry run reads that account's mail.
        buttons = [CardButton(SIGN_IN_ACTION + alias, SIGN_IN_TEXT.format(alias=alias), LOOK_GO,
                              enabled=enabled and not busy) for alias, enabled in self._sign_in_buttons(job)]
        if isinstance(job, Rule):
            buttons.append(CardButton("dry", "Dry run again" if job.dry_run is not None else "Dry run", LOOK_GO,
                                      enabled=not busy))
        if not_on:
            tip = self._turn_on_tip(job, problem)
            buttons.append(CardButton("on", "Turn on", LOOK_AMBER, enabled=not tip and not busy, tip=tip))
            buttons += [CardButton("edit", "Edit", LOOK_GHOST, enabled=not busy),
                        CardButton("discard", "Discard", LOOK_DANGER, enabled=not busy)]
            kicker = ("New rule" if isinstance(job, Rule) else "New agent") + f" {DOT} check it first"
        else:
            # A live or paused rule's own Dry run: its card only shows the try. Edit would set up a second rule beside
            # it, and Discard would read as deleting it; Close puts the card away (the rule stays as it is).
            buttons.append(CardButton("dismiss", "Close", LOOK_GHOST, enabled=not busy))
            kicker = f"{'Rule' if isinstance(job, Rule) else 'Agent'} {DOT} {STATUS_WORDS.get(job.status, '').lower()}"
        said = draft.note
        if isinstance(job, Rule) and said == standing_setup.sign_in_first(job.account):
            if self._signed_in(job.account):
                said = ""                             # a dry run's "sign in first", done since: what comes next shows
            elif not not_on:
                said = standing_setup.sign_in_first(job.account, edit=False)   # a live rule's card has no Edit
        signing = self._sign_in_line(job, problem if not_on else "Click Dry run again.", edit=not_on)
        note = ("Trying it on your recent mail..." if busy else signing or said or (problem if not_on else ""))
        cards.append(NoticeCard(SETUP_CARD, kicker, job.name, tuple(lines), tuple(buttons), note=note))
        return cards

    # ---- telling the owner ----------------------------------------------------------------------------------------

    def _untold(self, run_ids: Iterable[str] | None = None) -> list[RunView]:
        """Runs that need the owner, not told yet and not cleared (``run_ids``: only those)."""
        wanted = set(run_ids) if run_ids is not None else None
        return [run for run in self._visible_runs() if run.needs_owner and not self.app_state.is_announced(run.id)
                and (wanted is None or run.id in wanted)]

    def has_news(self) -> bool:
        now = self._now()
        untold = self._untold()
        if digest.active(self.config):
            untold = [run for run in untold if self._run_urgent(run, now)]     # the rest waits for the digest (E7)
        return any(run.ended is None or now - run.ended <= TELL_WITHIN for run in untold)

    def on_activation(self, message: Mapping[str, Any]) -> None:
        """A background check's {"cmd": "standing", "runs": [...]}: read again now and tell those runs."""
        runs = message.get("runs") if isinstance(message, Mapping) else None
        count = len(runs) if isinstance(runs, list) else 0
        logger.info("Standing: a background check says %d run(s) need you", count)
        self.reload(announce=True)

    def on_screen_shown(self) -> None:
        """The Agents screen was seen: the runs on it count as told (their line, if held, is not said)."""
        untold = [run.id for run in self._untold()]
        if untold:
            self.app_state.mark("announced", untold, self._now())
        self._held = []
        self.host.window.reading.dock.set_agents_new(False)

    def _announce_new(self) -> None:
        if self._on_screen() and self.host._window_active():
            self.on_screen_shown()
            return
        self.announce()

    def announce(self) -> None:
        """The runs that need the owner: one conversation entry for those not shown yet, and the fixed line said once
        (now, or when nothing holds it any more)."""
        if self.host.state != _reading_state():
            return
        now = self._now()
        untold = self._untold()
        if digest.active(self.config):
            # Chief of staff E7: news that is not urgent is not said as it comes - it waits for the next "needs you"
            # digest (digest_runs); an urgent run (a card about the next 2 hours, urgent mail, a sign-in problem) is told now.
            untold = [run for run in untold if self._run_urgent(run, now)]
        old = [run.id for run in untold if run.ended is not None and now - run.ended > TELL_WITHIN]
        if old:
            self.app_state.mark("announced", old, now)            # too old to say: shown on the screen only
        fresh = [run for run in untold if run.id not in old]
        new = [run for run in fresh if run.id not in self._shown_runs]
        if new:
            self.host._jarvis(self._line(new), link=(VIEW_TEXT, VIEW_LINK), context=False)
            self._shown_runs.update(run.id for run in new)
        for run in fresh:
            if run.id not in self._held:
                self._held.append(run.id)
        self._say_held()

    def _run_urgent(self, run: RunView, now: datetime) -> bool:
        """The run breaks through the digest: it carries a sign-in problem, or one of its waiting cards is urgent
        (digest.urgent: about the next 2 hours, from mail an owner rule marks urgent, a deadline today)."""
        if digest.sign_in_problem(run):
            return True
        rules = getattr(self.host, "_rules", None) if owner_rules.active(self.config) else None
        waiting = self._waiting_ids()
        return any(digest.urgent(self._loaded[card_id], now, rules) for card_id, run_id in self._card_runs.items()
                   if run_id == run.id and card_id in waiting and card_id in self._loaded)

    def digest_runs(self) -> list[RunView]:
        """The runs that need the owner, are not told yet and are not urgent: the news the next digest tells."""
        now = self._now()
        return [run for run in self._untold() if not self._run_urgent(run, now)]

    @staticmethod
    def digest_items(runs: Iterable[RunView]) -> int:
        """The other items (an agent's report, a "tell" receipt) of ``runs`` that the digest counts besides cards."""
        runs = list(runs)
        return sum(1 for run in runs for receipt in run.receipts if receipt.get("kind") == "tell") + sum(
            1 for run in runs if run.report)

    def digest_told(self, runs: Iterable[RunView]) -> None:
        """The digest told ``runs``: they count as told (not said again at the next one)."""
        ids = [run.id for run in runs]
        if not ids:
            return
        self.app_state.mark("announced", ids, self._now())
        self._shown_runs.update(ids)
        self._held = [run_id for run_id in self._held if run_id not in ids]
        self.host.window.reading.dock.set_agents_new(bool(self._untold()))

    def _holds(self) -> str:
        """Why the line waits now ("" when it may be said)."""
        host = self.host
        if host._locked_now():
            return "locked"
        if schedule.in_quiet(self._now(), self.settings.quiet_from, self.settings.quiet_until):
            return "quiet hours"
        if host._meeting_recording():
            return "a meeting records"
        if host._focus_quiet():
            return "focus mode"
        call = getattr(host, "_call_quiet", None)
        if callable(call) and call():
            return "on a call"                 # quiet during calls (the background check's probe asks it too)
        try:
            if self.busy_probe():
                return "Windows says busy"
        except Exception:  # noqa: BLE001 - unknown: not busy
            pass
        return ""

    def _say_held(self) -> None:
        held = self._untold(self._held)
        self._held = [run.id for run in held]
        if not held:
            return
        why = self._holds()
        if why:
            logger.info("Standing: the line for %d run(s) waits (%s)", len(held), why)
            if self._held_timer is None:
                self._held_timer = QTimer(self)
                self._held_timer.setSingleShot(True)
                self._held_timer.timeout.connect(self._say_held)
            self._held_timer.start(HELD_RECHECK_MS)
            return
        from .speech import KIND_NOTICE

        line = self._line(held, spoken=True)
        said = self.host._say(KIND_NOTICE, line, key=ANNOUNCE_KEY + held[-1].id)
        ids = [run.id for run in held]
        self.app_state.mark("announced", ids, self._now())
        self._held = []
        if not self.host._window_active():
            from .ui import TOAST_AGENTS

            self.host._post_toast(self._line(held), VIEW_TEXT, TOAST_AGENTS)
        logger.info("Standing: told %d run(s) (%s)", len(ids), "spoken" if said else "text only")

    def _line(self, runs: Sequence[RunView], *, spoken: bool = False) -> str:
        waiting = self._waiting_ids()
        run_ids = {run.id for run in runs}
        cards = sum(1 for card_id, run_id in self._card_runs.items() if run_id in run_ids and card_id in waiting)
        items = sum(1 for run in runs for receipt in run.receipts if receipt.get("kind") == "tell")
        items += sum(1 for run in runs if run.report)
        name = ""
        jobs = {run.job_id for run in runs}
        if spoken and len(jobs) == 1 and getattr(self.config.voice, "engine", "") == "local":
            job = self._jobs().get(next(iter(jobs)))
            name = job.name if job is not None else ""
        return announcement_line(cards, items, address=self.config.assistant.address, name=name)

    # ---- the click-time Reply check -------------------------------------------------------------------------------

    def reply_wait(self, action: ProposedAction) -> bool:
        """For Send on a standing Reply, just before its hidden hold: True while its thread is checked again (the
        check starts now if it has not passed in the last two minutes); False when it passed and Send may go on."""
        if action.kind != REPLY or action.mode not in STANDING_MODES:
            return False
        passed = self._reply_ok.get(action.id)
        if passed is not None and time.monotonic() - passed < REPLY_OK_FOR_S:
            return False
        if action.id in self._reply_checking:
            self.host._hint(action.id, REPLY_CHECKING_NOTE)
            return True
        original = self._loaded.get(action.id)
        if original is None:
            self.host._hint(action.id, REPLY_PROBLEMS["gone"])
            return True
        self._reply_seq += 1
        seq = self._reply_seq
        self._reply_checking[action.id] = (seq, time.monotonic())
        self.host._hint(action.id, REPLY_CHECKING_NOTE)
        alias = original.account
        thread_id, gmid = original.field("thread"), original.field("gmid")
        recipients = tuple(original.mail_recipients())
        reader = self.reader_for(alias)
        logger.info("Standing: checking the conversation of reply %s again before it goes", action.id)

        def work() -> None:
            self._replyChecked.emit(action.id, self._check_thread(reader, alias, thread_id, gmid, recipients), seq)

        self.thread_runner(work)
        return True

    @staticmethod
    def _in_thread(work: Callable[[], None]) -> None:
        threading.Thread(target=work, name="standing-reply-check", daemon=True).start()

    def _reader(self, alias: str) -> Any:
        """The app's own Gmail reader for ``alias``: Ask's, else one made on the app's Google account."""
        sources = getattr(getattr(self.host.ask, "planner", None), "sources", None)
        readers = getattr(sources, "readers", None)
        if isinstance(readers, Mapping) and readers.get(alias) is not None:
            return readers[alias]
        account = (getattr(self.host, "_google_accounts", None) or {}).get(alias)
        if account is None:
            return None
        try:
            from .executor import build_readers

            return build_readers(self.config, {alias: account}).get(alias)
        except Exception:  # noqa: BLE001 - no reader: the check refuses
            return None

    @staticmethod
    def _check_thread(reader: Any, alias: str, thread_id: str, gmid: str, recipients: Sequence[str]) -> str:
        if reader is None or not callable(getattr(reader, "thread", None)):
            return "no_reader"
        from .ask.mail import thread_from_api

        try:
            data = reader.thread(thread_id)
            thread = thread_from_api(data, alias)
        except Exception as exc:  # noqa: BLE001 - gone (404) or unreadable: nothing goes
            text = str(getattr(exc, "status", "") or "")
            return "gone" if "404" in text or "not found" in str(exc).casefold() else "unreadable"
        if thread is None:
            return "gone"
        try:
            own = list(reader.own_addresses())
        except Exception:  # noqa: BLE001 - without them a reply of the owner's can't be seen: refuse
            return "unreadable"
        return reply_problem(thread, gmid, recipients, own)

    def _on_reply_checked(self, action_id: str, problem: str, seq: int) -> None:
        checking = self._reply_checking.get(action_id)
        if checking is None or checking[0] != seq or self._closed:
            return
        del self._reply_checking[action_id]
        clicked = checking[1]
        host = self.host
        logger.info("Standing: reply %s checked again: %s", action_id, problem or "it may go")
        if problem:
            host._hint(action_id, REPLY_PROBLEMS.get(problem, REPLY_PROBLEMS["unreadable"]))
            return
        self._reply_ok[action_id] = time.monotonic()
        action = host._current(action_id)
        if (action is None or host._store.is_decided(action_id) or action_id in host._jobs
                or host.state != _reading_state() or host._send_hold is not None
                or getattr(host, "_batch", None) is not None or getattr(host, "_batch_dialog", None) is not None
                or getattr(host, "_dialog", None) is not None or host._jobs
                or time.monotonic() - clicked > REPLY_RESUME_S):
            # (mail extras: never a Send hold beside Add all, its confirm, an open dialog or another card's call)
            host._hint(action_id, REPLY_AGAIN_NOTE)
            return
        host._hint(action_id, "")
        host._approve_mail(action)


def _warn_tone() -> str:
    from . import hud

    return hud.TONE_WARN


def _reading_state() -> str:
    from .ui import STATE_READING

    return STATE_READING


def _quitting_state() -> str:
    from .ui import STATE_QUITTING

    return STATE_QUITTING
