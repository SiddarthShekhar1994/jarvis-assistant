"""One planner run: Claude Code's stream-json output, checked event by event.

    parse_event(line)        one stream line as an event, read with depth_bounded (a value nested deeper than
                             EVENT_DEPTH is null: the line still parses, and only that value is lost); never raises
    check_init(event)        InitSummary, or GuardTrip: the first event must be system/init with
                             apiKeySource "none", no MCP server and no tool but StructuredOutput
    rate_limit_signal(event) a rate_limit_event that says the run is off the plan: extra usage
                             (usage credits: isUsingOverage, overageInUse, rateLimitType
                             "overage", or the plan "rejected" with overage allowed) or the plan's
                             own limit ("rejected")
    read_result(event, init) the result event -> Plan, or AskFailure(kind); a first run may ask for mail
                             as one "gmail_search" and / or a "gmail_searches" list (at most
                             ask.mail.MAX_SEARCHES, none twice: Plan.searches, Plan.search the first)
    run_cli(..., read, init_check, event_check)   one CLI run end to end: system events of another
                             subtype before the init are skipped (PRE_INIT_SYSTEM_MAX); no init within 20 s, any
                             guard trip (GuardTrip) or stop (RunStop) from the two checks, a
                             rate-limit signal, the overall timeout and Cancel all kill the process;
                             a run is never retried. ``read(result_event, init)`` turns the result
                             into a value (a Plan -> RunResult.plan, anything else ->
                             RunResult.answer) or an AskFailure. ``progress(what, value)`` hears
                             "started" (True: a process started ahead of the question got the prompt),
                             "init" (InitSummary), "turn" (n), "result" and "stopped"
                             (AskFailure) as they happen (for the LIVE view; a callback that raises
                             changes nothing); ``capture`` keeps the raw reply in RunResult.reply;
                             a command line that holds its stdin (cli.holds_stdin) gets the prompt as one
                             stream-json message and its stdin is closed at the result; ``process`` is
                             a CLI started ahead (ask.prestart) that gets the prompt instead of a new one
                             (it ended before any output: failure detail PRESTART_DIED, and the engine
                             runs cold, the same counted run); ``after_start`` is called once the prompt
                             is on its way
    SayWatch(on_words)       the words of the StructuredOutput tool's "say" as its JSON is written (the
                             stream_event chunks of --include-partial-messages): only that tool's input
                             counts, nothing else is ever shown. ``on_words(text, complete)``; the final
                             validated plan stays the source of truth
    run_planner(...)         run_cli with the planner's checks and read_result (web research uses
                             run_cli with its own: ask.research.run_research); ``on_words`` feeds a SayWatch
    task_failure(text, status=)   a task's run's own reading of a failure (agent.runner): the plan's own words, a
                             model's own cap or a limit with its reset named are its limit, and a server limiting
                             requests is server_busy, but never over another limit's words; Ask's is classify_text

Failure kinds (AskFailure.kind): not_signed_in, limit, max_turns, schema_retries, timeout,
cancelled, guard, garbled, cli_unsupported, error, research_cap, offline (and server_busy, from task_failure and an
early stop: offline and that one only when run_cli is given ``unreachable``). Their
messages are Jarvis's own words (the only model or CLI text in one is a sanitized usage-limit reset time) and are safe
to show and log; the stream itself (the plan, the result text, stderr) is never logged (RunResult.reply, kept only with
``capture`` for the LIVE view, never is either). ``total_cost_usd`` is a client-side estimate, not a charge on a
subscription: it is never read.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .. import live
from ..board import ask_frames
from .cli import LINE_CAP_BYTES, OutputTooLong, Process, Runner, holds_stdin, stream_message
from .mail import MAX_SEARCHES

logger = logging.getLogger(__name__)

NOT_SIGNED_IN = "not_signed_in"
LIMIT = "limit"
MAX_TURNS = "max_turns"
SCHEMA_RETRIES = "schema_retries"
TIMEOUT = "timeout"
CANCELLED = "cancelled"
GUARD = "guard"
GARBLED = "garbled"
CLI_UNSUPPORTED = "cli_unsupported"
ERROR = "error"
RESEARCH_CAP = "research_cap"   # web research wanted more searches or page reads than allowed
OFFLINE = "offline"             # Claude couldn't be reached (run_cli's early stop)
FAILURE_KINDS = (NOT_SIGNED_IN, LIMIT, MAX_TURNS, SCHEMA_RETRIES, TIMEOUT, CANCELLED, GUARD, GARBLED,
                 CLI_UNSUPPORTED, ERROR, RESEARCH_CAP, OFFLINE)
# With ``unreachable`` (run_cli), a run that has said nothing is stopped early instead of waiting out Claude Code's own
# retries: after this many tries with no answer at all (offline), or this many the server failed (busy) ...
OFFLINE_ATTEMPTS = 3
BUSY_ATTEMPTS = 5
# ... or, with no try reported either, from REACH_FROM_S ``unreachable()`` is asked and at REACH_STOP_S a yes stops it.
REACH_FROM_S = 2.0
REACH_STOP_S = 6.0
RETRY_HOLD_S = 6.0       # a try's early stop waits this long for a busy PC's model to say it can answer
TIMEOUT_WORKING = "timeout_working"   # AskFailure.detail: out of time while Claude was answering
BUSY_STOPPED_MESSAGE = "Claude's server is busy; nothing was proposed"

STRUCTURED_TOOL = "StructuredOutput"
INIT_TIMEOUT_S = 20.0
POLL_S = 0.25                 # Cancel and the timeouts are checked at least this often
SAY_CAP = 300
QUESTION_CAP = 200
LINES_CAP = 8
LINE_CAP = 12000
QUERY_CAP = 200
WHY_CAP = 200
WEB_QUESTION_CAP = 200
AGENT_GOAL_CAP = 200
REMEMBER_CAP = 160                 # one suggested note (cli.REMEMBER_PROPERTY)
REMEMBER_ITEMS = 1
ACCOUNT_CAP = 24
KIND_PREFIXES = ("Calendar:", "Email:", "Reply:", "RSVP:", "Move:", "Cancel:", "Todo:", "Open:", "Slack:",
                 "Share:")

NOTHING = "nothing was proposed"
MESSAGES = {
    NOT_SIGNED_IN: "Run: claude auth login --claudeai (Claude Code is not signed in to your claude.ai plan)",
    LIMIT: f"Your Claude plan's usage limit is reached; {NOTHING}",
    MAX_TURNS: f"The planner ran out of turns; {NOTHING} - try a simpler request",
    SCHEMA_RETRIES: f"The planner's answer did not fit Jarvis's format; {NOTHING}",
    TIMEOUT: f"Took too long; {NOTHING}",
    CANCELLED: f"Cancelled; {NOTHING}",
    GUARD: f"Claude Code started with something Ask does not allow, so it was stopped; {NOTHING}",
    GARBLED: f"The planner's answer could not be read; {NOTHING}",
    CLI_UNSUPPORTED: "This Claude Code is not supported by Ask yet",
    ERROR: f"Claude Code failed; {NOTHING}",
    RESEARCH_CAP: f"Jarvis stopped the web research: it wanted more searches or page reads than allowed; {NOTHING}",
    OFFLINE: f"Can't reach Claude; {NOTHING}",
}
OVERAGE = "overage"           # AskFailure.detail: Claude Code said this run uses extra usage
REJECTED = "rejected"         # AskFailure.detail: Claude Code said the plan's limit is reached
PRESTART_DIED = "prestart_died"   # AskFailure.detail: a process started ahead ended before any output (run cold)
PICTURES_NEED_STREAM = "pictures_need_stream"   # AskFailure.detail: pictures without a stream-json command line (not sent)
NO_INIT = "no_init"           # AskFailure.detail: no init event in time
# Claude Code's own housekeeping before its init (a system event of another subtype: 2.1.325 sends
# "ui_invalidate" first when DISABLE_TELEMETRY is set) carries no turn and no tool: run_cli skips up to this
# many of them; one more, or any other event before the init, still trips the guard.
PRE_INIT_SYSTEM_MAX = 20
PRE_INIT = "pre_init"         # AskFailure.detail: too many system events before the init
# How a run's process came (RunResult.start; the per-Ask log line says it).
START_AHEAD = "prestarted"
START_COLD = "cold"
START_FELL_BACK = "cold after a prestarted one failed"
STREAM_EXIT_S = 1.5           # after the result a CLI that held its stdin has this long to end before it is killed
OVERAGE_MESSAGE = ("Turn usage credits off at claude.ai/settings/usage: Claude Code said this request would use "
                   "them (extra usage), so Ask stopped it; " + NOTHING)

# A stream line's arrays and objects nested deeper than this are read as null (depth_bounded). The deepest recorded line
# is 7 levels and a real frame's at most about 15, while json.loads itself raises RecursionError from about 3,000.
EVENT_DEPTH = 64
REPLY_INDENT_CAP = live.MAX_BLOCK_CHARS   # raw_reply: longer than this indented, the reply is shown compact
# One run of brackets (or a quote that opens no string that ends; empty at the end), after any text that is not a
# bracket or a quote and any whole strings, read possessively: no backtracking, so a pass is linear in the line.
_BRACKETS_RE = re.compile(r'(?:[^"\[\]{}]++|"[^"\\]*+(?:\\.[^"\\]*+)*+")*+([\[{]+|[\]}]+|"|$)', re.DOTALL)

_CONTROL_RE = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")
_WORD_RE = re.compile(r"[A-Za-z0-9._\-\[\]]{1,80}")
_LIMIT_RE = re.compile(r"usage limit|rate.?limit|limit (?:reached|exceeded)|hit your (?:usage )?limit|"
                       r"out of (?:extra )?usage|(?:5-hour|weekly|session) limit", re.IGNORECASE)
_AUTH_RE = re.compile(r"invalid api key|please run /login|not logged in|log ?in again|oauth token (?:has )?expired|"
                      r"authentication_error|authentication failed|unauthori[sz]ed|\b401\b|credit balance",
                      re.IGNORECASE)
_UNKNOWN_OPTION_RE = re.compile(r"unknown option|unknown command|error: option .* argument|invalid choice",
                                re.IGNORECASE)
_RESET_RE = re.compile(r"resets?\s+(?:at\s+)?([0-9]{1,2}(?::[0-9]{2})?\s*(?:[ap]\.?m\.?)?"
                       r"(?:\s*\([A-Za-z_/+\-]{1,40}\))?)", re.IGNORECASE)
_RESET_EPOCH_RE = re.compile(r"\|\s*(\d{10})\b")
# A day or a date anywhere in a limit's words: "resets 5am Mon" is not the next 5am, and a pause must never be shorter than
# the real one. So too a day counted ("in 3 days"), a next or a week, and a zone not in brackets ("00:00 UTC"), which the
# time is not read in. Every branch opens with a \b, the zone's too (before its lookbehind), so a long text is scanned
# at the pace of the others.
_RESET_DAY_RE = re.compile(r"\b(?:mon|tue|tues|wed|weds|thu|thur|thurs|fri|sat|sun"
                           r"|(?:mon|tues|wednes|thurs|fri|satur|sun)day"
                           r"|today|tonight|tomorrow|jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|january|february"
                           r"|march|april|june|july|august|september|october|november|december)\b"
                           r"|\b\d{1,2}(?:st|nd|rd|th)\b|\b\d{4}-\d{1,2}|\b\d{1,2}[/.]\d{1,2}\b"
                           r"|\bin\s+\d+\s+(?:days?|weeks?)\b|\bnext\b|\bweeks?\b|\b(?<![(/])(?:utc|gmt)\b",
                           re.IGNORECASE)
# A model's name with its version ("Opus 4.5 limit reached"): no date, so it is set aside before a day is looked for.
_MODEL_VERSION_RE = re.compile(r"\b(?:opus|sonnet|haiku|fable)[\s-]{1,3}\d{1,2}(?:\.\d{1,2}){0,2}\b", re.IGNORECASE)
# What may follow a reset time (and its bracketed zone) for a clock to read it: the end of its clause, nothing else.
_RESET_END_RE = re.compile(r"\s*(?:$|[.;,:!?|)\]\u00b7\u2022\u2013\u2014\r\n]|-(?:\s|$))")
# A task's own reading of a failed result (task_failure; Ask's classify_text stays as it is). The plan's limit: its own
# words (a usage, session, weekly or 5-hour limit, "hit your limit", "out of usage"), a model's own cap, which is the
# plan's too, for a task runs on one model ("You've hit your Opus limit", "Opus limit reached": any one word in "hit
# your ... limit" but the names of Claude Code's other limits), or any other limit with its reset named ("Daily limit
# reached, resets 6pm", "resets in 8m"); never "not your usage limit". A model's name takes a version of three numbers
# at most ("Opus 4.5"), so a long run of them is read in a few steps. The server's own words ("limiting requests", a
# rate limit, the acceleration limit) are not a limit of the plan's, and they are taken out before a text is asked
# whether it names another.
_PLAN_LIMIT_RE = re.compile(r"\b(?:usage|session|weekly|5-hour)(?:\s+usage)?\s+limits?\b"
                            r"|\b(?:hit|reached) your (?:(?!(?:context|budget|spend|spending|rate|subagent|nesting"
                            r"|export|trigger|watch|device|size|recursion|credit)\b)[\w.-]{1,30} )?limits?\b"
                            r"|\b(?:opus|sonnet|haiku|fable)(?:[\s-]{1,3}\d{1,2}(?:\.\d{1,2}){0,2})?\s{1,3}limits?\b"
                            r"|\bout of (?:extra )?usage\b", re.IGNORECASE)
_NOT_THE_PLAN_RE = re.compile(r"\bnot (?:your|the) (?:usage )?limits?\b", re.IGNORECASE)
# The server's own words: "limiting requests", a rate limit (rate_limit_error; not a "separate limit": its "rate" opens
# a word, read past the "r" so that a long text is scanned as fast as before), the API's acceleration limit.
_SERVER_LIMIT_RE = re.compile(r"limiting requests|r(?<!\wr)ate.?limits?|acceleration limits?", re.IGNORECASE)
_A_LIMIT_RE = re.compile(r"\blimits?\b", re.IGNORECASE)          # a limit named, once the server's own words are out
_RESETS_RE = re.compile(r"\bresets\b|\breset (?:at|in|on)\b", re.IGNORECASE)
SERVER_BUSY = "server_busy"   # task_failure's kind: Claude's server is limiting requests, and it is not the plan's limit
SERVER_BUSY_MESSAGE = "Claude's server is limiting requests; it is not your plan's usage limit"
_RESET_PARTS_RE = re.compile(r"([0-9]{1,2})(?::([0-9]{2}))?\s*(?:([ap])\.?m\.?)?(?:\s*\(([A-Za-z_/+\-]{1,40})\))?",
                             re.IGNORECASE)
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)


# --------------------------------------------------------------------------
# Results
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class InitSummary:
    """What the init event said (safe to log: no path, no prompt)."""

    api_key_source: str
    tools: tuple[str, ...]
    mcp_servers: int
    model: str
    version: str
    structured_tool: bool        # StructuredOutput is available: the result carries structured_output
    permission_mode: str = ""    # permissionMode as a plain word ("dontAsk"; "" when not said)


@dataclass(frozen=True)
class MailSearch:
    """The first run's request to read mail (planner text: shown to the owner, never logged)."""

    account: str
    query: str
    why: str


@dataclass(frozen=True)
class WebRequest:
    """The first run's request for web research (planner text: shown to the owner, never logged;
    the question goes to the research only when it passes ask.research.check_question)."""

    question: str
    why: str


@dataclass(frozen=True)
class AgentRequest:
    """The first run's request to work through a task (planner text: shown to the owner, never logged; Jarvis starts the
    task with the owner's own words, never these)."""

    goal: str
    why: str


@dataclass(frozen=True)
class Plan:
    say: str
    question: str
    lines: tuple[str, ...]
    search: MailSearch | None = None
    via_fallback: bool = False   # read from the result text (StructuredOutput was not available)
    web: WebRequest | None = None   # web_research (only when the run was allowed to ask for it)
    remember: tuple[str, ...] = ()  # a suggested note (only when the run was allowed to suggest one)
    agent: AgentRequest | None = None   # agent_task (only when the run was allowed to ask for it)
    standing: str = ""                  # standing_job's kind, "agent" | "rule" (acted on only when it was offered)
    # The new look, part 6: the answer's "topic" and "frames" as board.ask_frames checked them (an AskFrames; a frame
    # that fails is dropped there, never the plan). Shown on the board, never logged but as counts.
    frames: Any = field(default=None, repr=False, compare=False)
    # Documents (build plan item 5): doc_job's (kind "doc" | "sheet", the name as written; acted on only when offered).
    doc: tuple[str, str] = field(default=(), repr=False)
    # Every mail search the run asked for (gmail_search and / or gmail_searches, at most MAX_SEARCHES, none twice):
    # ``search`` is the first of them.
    searches: tuple[MailSearch, ...] = ()


@dataclass(frozen=True)
class AskFailure:
    kind: str
    message: str
    detail: str = ""             # a safe reason code ("no_init", "tools", "exit 1"); logged


@dataclass(frozen=True)
class RunStats:
    duration_ms: int = 0
    turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    subtype: str = ""
    exit_code: int | None = None


@dataclass(frozen=True)
class LimitSignal:
    """A rate_limit_event that stopped the run (fields safe to log)."""

    overage: bool                    # extra usage (usage credits) would pay for this run
    resets_at: datetime | None       # when the plan's limiting window resets (None when not said)


@dataclass(frozen=True)
class RunResult:
    plan: Plan | None = None
    failure: AskFailure | None = None
    init: InitSummary | None = None
    stats: RunStats = field(default_factory=RunStats)
    limit: LimitSignal | None = None   # set when a rate_limit_event stopped the run
    started: bool = True               # False: refused before any process (not a planner run)
    # With run_planner(capture=True) only: the planner's raw reply as it came (structured_output as
    # indented JSON, else the result text). Shown in the LIVE view; never logged or saved.
    reply: str = field(default="", repr=False)
    # What run_cli's ``read`` made of the result when it is not a Plan (web research: a
    # ResearchAnswer, built from web text: shown, never logged).
    answer: Any = field(default=None, repr=False)
    web: Any = None                    # web research: the run's research.WebLog (its repr is counts only)
    start: str = ""                    # START_*: how its process came ("": the plain path, no prestart seam)
    first_words_s: float | None = None     # seconds from the prompt's send to the say's first words (None: none came)
    say_complete_s: float | None = None    # ... and to the say written whole

    @property
    def outcome(self) -> str:
        """"ok" or the failure kind (what usage.json and the log record)."""
        return "ok" if self.failure is None else self.failure.kind


class GuardTrip(Exception):
    """The run is not what Ask allows; ``reason`` is a fixed code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class RunStop(Exception):
    """A check of run_cli stops the run with ``failure`` (its own words; the process is killed)."""

    def __init__(self, failure: AskFailure) -> None:
        super().__init__(failure.kind)
        self.failure = failure


def failure(kind: str, detail: str = "", message: str = "") -> AskFailure:
    return AskFailure(kind, message or MESSAGES.get(kind, MESSAGES[ERROR]), detail)


# --------------------------------------------------------------------------
# Events
# --------------------------------------------------------------------------

def depth_bounded(text: str, bound: int = EVENT_DEPTH) -> str:
    """JSON ``text`` with every array or object nested deeper than ``bound`` replaced by null, so it parses with no
    deep recursion and a value the model nested too deep (a maths frame's expr: ask_frames drops that frame as
    "depth") loses only itself. One pass, linear in the text: strings (with their escapes) are read whole, never as
    brackets. "" for text that cannot be JSON (a string that never ends, a value that never closes)."""
    if text.count("[") + text.count("{") <= bound:
        return text                                   # it cannot nest deeper: the usual line, untouched
    parts: list[str] = []
    depth, kept, skipping = 0, 0, False               # kept: text[kept:] is still to be copied
    for match in _BRACKETS_RE.finditer(text):
        run = match.group(1)
        if not run:
            break
        if run == '"':
            return ""
        at, size = match.start(1), len(run)
        if run[0] in "[{":
            if not skipping and depth + size > bound:
                parts.append(text[kept:at + bound - depth])
                parts.append("null")
                skipping = True
            depth += size
        else:
            if skipping and depth - size <= bound:
                kept = at + depth - bound                 # just after the bracket that closes the deep value
                skipping = False
            depth -= size
    if skipping:
        return ""
    parts.append(text[kept:])
    return "".join(parts)


def _loads(text: str) -> Any:
    """json.loads of ``text`` read with depth_bounded; ValueError for anything that is not JSON (never a
    RecursionError: parsing never makes run_cli raise)."""
    try:
        return json.loads(depth_bounded(text))
    except RecursionError:
        raise ValueError("nested too deep") from None


def parse_event(line: str) -> dict[str, Any] | None:
    """One stream-json line as a dict with a "type", else None (garbage is skipped, never shown). The line is read
    with depth_bounded: a value nested deeper than EVENT_DEPTH is null, the rest of the event as it came."""
    try:
        event = _loads(line)
    except ValueError:
        return None
    return event if isinstance(event, dict) and isinstance(event.get("type"), str) else None


def _word(value: Any) -> str:
    return value if isinstance(value, str) and _WORD_RE.fullmatch(value) else ("other" if value else "")


def check_init(event: Mapping[str, Any]) -> InitSummary:
    """The init event as Ask requires it, else GuardTrip (the caller kills the process)."""
    if event.get("type") != "system" or event.get("subtype") != "init":
        raise GuardTrip("not_init")
    if event.get("apiKeySource") != "none":
        raise GuardTrip("api_key_source")
    servers = event.get("mcp_servers")
    if not isinstance(servers, list) or servers:
        raise GuardTrip("mcp_servers")
    tools = event.get("tools")
    if not isinstance(tools, list) or not all(isinstance(tool, str) for tool in tools):
        raise GuardTrip("tools")
    if set(tools) - {STRUCTURED_TOOL}:
        raise GuardTrip("tools")
    return InitSummary(api_key_source="none", tools=tuple(tools), mcp_servers=0, model=_word(event.get("model")),
                       version=_word(event.get("claude_code_version")), structured_tool=STRUCTURED_TOOL in tools,
                       permission_mode=_word(event.get("permissionMode")))


def check_event(event: Mapping[str, Any]) -> None:
    """Any later event: a tool call other than StructuredOutput trips the guard. A ``stream_event`` (a chunk of
    --include-partial-messages) is normal: the whole message it belongs to still comes as an ``assistant`` event."""
    if event.get("type") != "assistant":
        return
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    for block in content if isinstance(content, list) else ():
        if isinstance(block, dict) and block.get("type") in ("tool_use", "server_tool_use", "mcp_tool_use") \
                and block.get("name") != STRUCTURED_TOOL:
            raise GuardTrip("tool_use")


def _epoch_time(value: Any, now: Callable[[], datetime]) -> datetime | None:
    """A Unix time in the owner's local time: with the PC's own clock (``now`` in this PC's zone) the offset in force
    AT that moment - a summer-time change between now and then moves it, so "resets 12:30 PM" is the wall clock's
    then, never now's offset applied to it; with a clock in another fixed zone (a test's) in that zone."""
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
        return None
    try:
        moment = datetime.fromtimestamp(float(value), tz=timezone.utc)
        current = now()
        zone = current.tzinfo
        if zone is None or zone.utcoffset(current) == current.astimezone().utcoffset():
            return moment.astimezone()
        return moment.astimezone(zone)
    except (OverflowError, OSError, ValueError):
        return None


def rate_limit_signal(event: Mapping[str, Any], *,
                      now: Callable[[], datetime] = lambda: datetime.now().astimezone()) -> LimitSignal | None:
    """A rate_limit_event that means this run is not paid for by the plan, else None. Claude Code
    2.1.293 emits {"type": "rate_limit_event", "rate_limit_info": {status, rateLimitType,
    resetsAt, overageStatus, isUsingOverage, overageInUse, ...}} when the limits it reads from the
    API's response headers change. Extra usage (usage credits) is any of: isUsingOverage or
    overageInUse true, rateLimitType "overage", or status "rejected" with overageStatus allowed;
    status "rejected" alone is the plan's own limit. "allowed" / "allowed_warning" on the plan
    are not a signal. A malformed event is ignored (Claude Code drops those too)."""
    if event.get("type") != "rate_limit_event":
        return None
    info = event.get("rate_limit_info")
    if not isinstance(info, dict):
        return None
    rejected = info.get("status") == "rejected"
    overage = (info.get("isUsingOverage") is True or info.get("overageInUse") is True
               or info.get("rateLimitType") == "overage"
               or (rejected and info.get("overageStatus") in ("allowed", "allowed_warning")))
    if not overage and not rejected:
        return None
    return LimitSignal(overage, _epoch_time(info.get("resetsAt"), now))


def _limit_failure(signal: LimitSignal, now: datetime) -> AskFailure:
    if signal.overage:
        return failure(LIMIT, OVERAGE, OVERAGE_MESSAGE)
    if signal.resets_at is not None:
        return failure(LIMIT, REJECTED, f"Your Claude plan's usage limit is reached (it resets "
                                        f"{clock_words(signal.resets_at, now)}); {NOTHING}")
    return failure(LIMIT, REJECTED)


def clock_words(moment: datetime, now: datetime) -> str:
    """"2:52 PM", with the weekday ("Mon 2:52 PM") when it is 20 hours or more after ``now``."""
    hour = moment.hour % 12 or 12
    text = f"{hour}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"
    try:
        later = moment - now >= timedelta(hours=20)
    except TypeError:
        later = False
    return f"{moment.strftime('%a')} {text}" if later else text


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def stats_of(event: Mapping[str, Any], *, measured_ms: int = 0, exit_code: int | None = None) -> RunStats:
    usage = event.get("usage") if isinstance(event.get("usage"), dict) else {}
    return RunStats(duration_ms=_count(event.get("duration_ms")) or measured_ms, turns=_count(event.get("num_turns")),
                    input_tokens=_count(usage.get("input_tokens")), output_tokens=_count(usage.get("output_tokens")),
                    cache_read_tokens=_count(usage.get("cache_read_input_tokens")),
                    cache_write_tokens=_count(usage.get("cache_creation_input_tokens")),
                    subtype=_word(event.get("subtype")), exit_code=exit_code)


def _one_line(text: str) -> str:
    return " ".join(_CONTROL_RE.sub(" ", text).split())


_NOT_A_REQUEST = WebRequest("", "")   # web_research that does not fit the schema: the answer is garbled


def _web_request(wanted: Any) -> WebRequest | None:
    """A web_research value as the schema allows it; None for an empty question (no web research
    asked: the rest of the answer stands, as with an empty gmail_search); _NOT_A_REQUEST when it
    does not fit (the whole answer is then garbled)."""
    if not isinstance(wanted, dict):
        return _NOT_A_REQUEST
    question, why = wanted.get("question"), wanted.get("why", "")
    if not isinstance(question, str) or not isinstance(why, str):
        return _NOT_A_REQUEST
    if len(question) > WEB_QUESTION_CAP or len(why) > WHY_CAP:
        return _NOT_A_REQUEST
    question = _one_line(question)
    return WebRequest(question, _one_line(why)) if question else None


NOT_A_TASK = AgentRequest("", "")   # agent_task that does not fit the schema: the answer is garbled


def agent_request(wanted: Any) -> AgentRequest | None:
    """An agent_task value as the schema allows it; None for an empty goal (no task asked: the rest of the answer
    stands, as with an empty web_research); NOT_A_TASK when it does not fit (the whole answer is then garbled)."""
    if not isinstance(wanted, dict):
        return NOT_A_TASK
    goal, why = wanted.get("goal"), wanted.get("why", "")
    if not isinstance(goal, str) or not isinstance(why, str) or len(goal) > AGENT_GOAL_CAP or len(why) > WHY_CAP:
        return NOT_A_TASK
    goal = _one_line(goal)
    return AgentRequest(goal, _one_line(why)) if goal else None


def _remember(wanted: Any) -> tuple[str, ...] | None:
    """A ``remember`` value as the schema allows it (a list of at most one string of at most 160
    characters; empty ones dropped); None when it does not fit (the whole answer is then garbled)."""
    if not isinstance(wanted, list) or len(wanted) > REMEMBER_ITEMS:
        return None
    if not all(isinstance(item, str) and len(item) <= REMEMBER_CAP for item in wanted):
        return None
    return tuple(text for text in (_one_line(item) for item in wanted) if text)


def _plan_from(data: Any, *, allow_search: bool, allow_web: bool = False, fallback: bool = False,
               allow_remember: bool = False, allow_agent: bool = False) -> Plan | None:
    """structured_output (or the fallback's JSON) shape-checked locally; None when it does not fit. ``gmail_search`` /
    ``web_research`` / ``remember`` / ``agent_task`` are read only when allowed (ignored otherwise)."""
    if not isinstance(data, dict):
        return None
    say, question, lines = data.get("say", ""), data.get("question", ""), data.get("lines")
    if not isinstance(say, str) or not isinstance(question, str) or not isinstance(lines, list):
        return None
    say, question = _one_line(say), _one_line(question)
    if len(say) > SAY_CAP or len(question) > QUESTION_CAP or len(lines) > LINES_CAP:
        return None
    if not all(isinstance(line, str) and len(line) <= LINE_CAP for line in lines):
        return None
    searches: list[MailSearch] = []
    if allow_search:
        wanted_all = [data.get("gmail_search")] if data.get("gmail_search") is not None else []
        many = data.get("gmail_searches")
        if many is not None:
            if not isinstance(many, list):
                return None
            wanted_all += many
        for wanted in wanted_all:
            if not isinstance(wanted, dict):
                return None
            account, query, why = wanted.get("account"), wanted.get("query"), wanted.get("why", "")
            if not isinstance(account, str) or not isinstance(query, str) or not isinstance(why, str):
                return None
            if len(account) > ACCOUNT_CAP or len(query) > QUERY_CAP or len(why) > WHY_CAP:
                return None
            asked = MailSearch(account.strip().casefold(), query.strip(), _one_line(why))
            if all((asked.account, asked.query) != (found.account, found.query) for found in searches):
                searches.append(asked)
        if len(searches) > MAX_SEARCHES:
            return None
    search = searches[0] if searches else None
    web = None
    if allow_web and data.get("web_research") is not None:
        web = _web_request(data.get("web_research"))
        if web is _NOT_A_REQUEST:
            return None
    remember: tuple[str, ...] = ()
    if allow_remember and data.get("remember") is not None:
        found = _remember(data.get("remember"))
        if found is None:
            return None
        remember = found
    agent = None
    if allow_agent and data.get("agent_task") is not None:
        agent = agent_request(data.get("agent_task"))
        if agent is NOT_A_TASK:
            return None
    kept = tuple(line.strip() for line in lines if line.strip())
    wanted = data.get("standing_job")
    standing = wanted["kind"] if isinstance(wanted, dict) and wanted.get("kind") in ("agent", "rule") else ""
    wanted = data.get("doc_job")
    doc: tuple[str, str] = ()
    if isinstance(wanted, dict) and wanted.get("kind") in ("doc", "sheet") and isinstance(wanted.get("name", ""), str):
        doc = (wanted["kind"], " ".join(str(wanted.get("name") or "").split())[:60])
    # Part 6: the topic and the typed frames, checked strictly; a frame that fails is dropped, never the plan.
    return Plan(say, question, kept, search, fallback, web, remember, agent, standing, ask_frames.check_answer(data),
                doc=doc, searches=tuple(searches))


def _fallback_plan(text: str, *, allow_search: bool, allow_web: bool = False,
                   allow_remember: bool = False, allow_agent: bool = False) -> Plan | None:
    """Only when init showed no StructuredOutput: the result text as JSON (code fences dropped),
    else its lines that start with a known kind."""
    text = text or ""
    fenced = _FENCE_RE.match(text)
    try:
        data = _loads(fenced.group(1) if fenced else text)
    except ValueError:
        data = None
    plan = _plan_from(data, allow_search=allow_search, allow_web=allow_web, fallback=True,
                      allow_remember=allow_remember, allow_agent=allow_agent) if data is not None else None
    if plan is not None:
        return plan
    found = [line.strip() for line in text.splitlines() if line.strip().startswith(KIND_PREFIXES)]
    if not found:
        return None
    return Plan("", "", tuple(found[:LINES_CAP]), None, True)


def limit_reset_words(text: str, *, now: Callable[[], datetime] = lambda: datetime.now().astimezone()) -> str:
    """"3pm (Europe/London)" from a usage-limit text, sanitized ("" when it names no time)."""
    return _reset_words(text, now)


def _reset_words(text: str, now: Callable[[], datetime]) -> str:
    """"resets 3pm (Europe/London)" from a usage-limit text, sanitized ("" when none)."""
    match = _RESET_RE.search(text or "")
    if match:
        words = " ".join(match.group(1).split())
        return words if re.fullmatch(r"[\w :/()+.\-]{1,60}", words) else ""
    epoch = _RESET_EPOCH_RE.search(text or "")
    if epoch:
        try:
            moment = datetime.fromtimestamp(int(epoch.group(1))).astimezone(now().tzinfo)
        except (OverflowError, OSError, ValueError):
            return ""
        hour = moment.hour % 12 or 12
        return f"{hour}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"
    return ""


def limit_reset_time(text: str, *, now: Callable[[], datetime] = lambda: datetime.now().astimezone()) -> datetime | None:
    """When a usage-limit text says the limit resets, as a moment: "resets 3pm (Europe/London)" the next 3pm there (in
    this PC's own zone when Python has no such zone: no tzdata here), "resets 15:30" the next 15:30, "...|1762300000"
    that moment. None when it names no time a clock can read: "resets 3" says neither morning nor afternoon, and with a
    day or a date beside the time ("resets 5am Mon", "in 3 days", "next week"; a model's version, "Opus 4.5", is none),
    a zone outside brackets ("00:00 UTC") or anything else after it in its clause, the next such time may be far too
    soon: a pause must never be shorter than the real one, so the task waits as with no time given. Only a task's run
    reads this (agent.runner)."""
    match = _RESET_RE.search(text or "")
    if match is None:
        epoch = _RESET_EPOCH_RE.search(text or "")
        return _epoch_time(int(epoch.group(1)), now) if epoch else None
    parts = _RESET_PARTS_RE.fullmatch(" ".join(match.group(1).split()))
    if parts is None or _names_a_day(text) or not _RESET_END_RE.match(text, match.end()):
        return None
    hour, minute = int(parts.group(1)), int(parts.group(2) or 0)
    meridiem = (parts.group(3) or "").casefold()
    if meridiem:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if meridiem == "p" else 0)
    elif parts.group(2) is None or hour > 23:
        return None
    if minute > 59:
        return None
    current = now()
    zone = _named_zone(parts.group(4))
    local = current.astimezone(zone) if zone is not None else current
    moment = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return moment if moment > local else moment + timedelta(days=1)


def _names_a_day(text: str) -> bool:
    """A limit's ``text`` names a day or a date (_RESET_DAY_RE), a model's version aside ("Opus 4.5" is no date)."""
    if _RESET_DAY_RE.search(text) is None:
        return False
    return _MODEL_VERSION_RE.search(text) is None or _RESET_DAY_RE.search(_MODEL_VERSION_RE.sub(" ", text)) is not None


def _named_zone(name: str | None) -> Any:
    """The zone a limit text names, or None: not named, not known, or no time zone database here."""
    if not name:
        return None
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except (ImportError, KeyError, OSError, ValueError):       # ZoneInfoNotFoundError is a KeyError
        return None


def classify_text(text: str, *, now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
                  status: Any = None) -> AskFailure | None:
    """A usage limit or a sign-in problem in a result / stderr text (or an api_error_status)."""
    if status in (401, 403) or (text and _AUTH_RE.search(text)):
        return failure(NOT_SIGNED_IN, "auth")
    if status == 429 or (text and _LIMIT_RE.search(text)):
        reset = _reset_words(text or "", now)
        message = (f"Your Claude plan's usage limit is reached (it resets {reset}); {NOTHING}" if reset
                   else MESSAGES[LIMIT])
        return failure(LIMIT, "limit", message)
    return None


def task_failure(text: str, *, now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
                 status: Any = None) -> AskFailure | None:
    """classify_text as a task's run reads a failed result or the stderr of a process that ended (agent.runner; Ask's
    own reading stays as it is). A sign-in problem as there. The plan's limit (LIMIT): the plan's own words, a model's
    own cap ("You've hit your Opus limit", "Opus limit reached") or any other limit with its reset named ("Daily limit
    reached, resets 6pm", "resets in 8m"), never "not your usage limit" (see _PLAN_LIMIT_RE). SERVER_BUSY: the
    server's own words ("limiting requests", a rate limit, the acceleration limit) or a 429, and only when the text
    names no other limit, so "it isn't your plan's limit" is never said over a limit's words. Another limit with no
    reset named (a context's, a budget's, a spend cap's), or a bare "limit reached", is neither: None, as for anything
    else."""
    if status in (401, 403) or (text and _AUTH_RE.search(text)):
        return failure(NOT_SIGNED_IN, "auth")
    plain = _NOT_THE_PLAN_RE.sub(" ", text or "")
    other = _SERVER_LIMIT_RE.sub(" ", plain)            # what is left once the server's own words are out
    named = _A_LIMIT_RE.search(other) is not None
    if _PLAN_LIMIT_RE.search(other) or (named and _RESETS_RE.search(other)):
        reset = _reset_words(text or "", now)
        message = (f"Your Claude plan's usage limit is reached (it resets {reset}); {NOTHING}" if reset
                   else MESSAGES[LIMIT])
        return failure(LIMIT, "limit", message)
    if not named and (status == 429 or _SERVER_LIMIT_RE.search(plain)):
        return failure(SERVER_BUSY, SERVER_BUSY, SERVER_BUSY_MESSAGE)
    return None


def result_failure(event: Mapping[str, Any], init: InitSummary | None, *,
                   now: Callable[[], datetime] = lambda: datetime.now().astimezone()) -> AskFailure | None:
    """The result event's failure, when it is one (the subtypes, an error, no checked init first);
    None for a success after a checked init (its answer is then read by the caller)."""
    subtype = event.get("subtype")
    text = event.get("result") if isinstance(event.get("result"), str) else ""
    status = event.get("api_error_status")
    if subtype == "error_max_turns":
        return failure(MAX_TURNS, "error_max_turns")
    if subtype == "error_max_structured_output_retries":
        return failure(SCHEMA_RETRIES, "error_max_structured_output_retries")
    if subtype != "success" or event.get("is_error") is True:
        return classify_text(text, now=now, status=status) or failure(ERROR, _word(subtype) or "result_error")
    if init is None:
        return failure(GUARD, "no_init")
    return None


def read_result(event: Mapping[str, Any], init: InitSummary | None, *, allow_search: bool, allow_web: bool = False,
                now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
                allow_remember: bool = False, allow_agent: bool = False) -> Plan | AskFailure:
    """The result event -> Plan or AskFailure. A plan needs a checked init first. ``remember`` is
    read only with ``allow_remember``, ``agent_task`` only with ``allow_agent`` (a run that was offered it in its
    schema)."""
    found = result_failure(event, init, now=now)
    if found is not None:
        return found
    assert init is not None
    text = event.get("result") if isinstance(event.get("result"), str) else ""
    data = event.get("structured_output")
    if data is not None:
        plan = _plan_from(data, allow_search=allow_search, allow_web=allow_web, allow_remember=allow_remember,
                          allow_agent=allow_agent)
        return plan if plan is not None else failure(GARBLED, "shape")
    if init.structured_tool:
        return failure(GARBLED, "no_structured_output")
    plan = _fallback_plan(text, allow_search=allow_search, allow_web=allow_web, allow_remember=allow_remember,
                          allow_agent=allow_agent)
    return plan if plan is not None else failure(GARBLED, "fallback")


# --------------------------------------------------------------------------
# The reply's words as they are written
# --------------------------------------------------------------------------

_JSON_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
_REPLACEMENT = "\ufffd"
SAY_KEY = "say"


class _JsonString:
    """One JSON string's body, a character at a time (an escape or a surrogate pair may be split anywhere between
    chunks); ``text()`` is what is decoded so far: half of a surrogate pair waits for its other half."""

    def __init__(self) -> None:
        self._chars: list[str] = []
        self._escape = False
        self._hex: str | None = None    # the digits of a \uXXXX so far
        self._high = 0                  # a high surrogate waiting for its low half

    def text(self) -> str:
        return "".join(self._chars)

    def push(self, char: str) -> bool:
        """One more character; True at the closing quote."""
        if self._hex is not None:
            self._hex += char
            if len(self._hex) == 4:
                digits, self._hex = self._hex, None
                try:
                    self._unit(int(digits, 16))
                except ValueError:
                    self._flush_high()
                    self._chars.append(_REPLACEMENT)
            return False
        if self._escape:
            self._escape = False
            if char == "u":
                self._hex = ""
            else:
                self._flush_high()
                self._chars.append(_JSON_ESCAPES.get(char, char))
            return False
        if char == "\\":
            self._escape = True
            return False
        if char == '"':
            self._flush_high()
            return True
        self._unit(ord(char))           # a raw half of a pair too: a chunk may end between the two
        return False

    def _unit(self, unit: int) -> None:
        if 0xD800 <= unit <= 0xDBFF:
            self._flush_high()
            self._high = unit
        elif 0xDC00 <= unit <= 0xDFFF:
            if self._high:
                self._chars.append(chr(0x10000 + ((self._high - 0xD800) << 10) + (unit - 0xDC00)))
                self._high = 0
            else:
                self._chars.append(_REPLACEMENT)
        else:
            self._flush_high()
            self._chars.append(chr(unit))

    def _flush_high(self) -> None:
        if self._high:
            self._high = 0
            self._chars.append(_REPLACEMENT)


class _SayScanner:
    """Walks one JSON object as it is written and decodes its top-level "say" (any other key's value is skipped,
    whatever it holds). Anything that is not the JSON it expects ends the walk (``broken``): nothing more is shown,
    and the final plan decides. ``done``: the say's closing quote came."""

    _START, _KEY_OR_END, _KEY, _COLON, _VALUE, _SAY, _SKIP_STRING, _SKIP_ATOM, _SKIP_NESTED = range(9)

    def __init__(self) -> None:
        self.done = False
        self.broken = False
        self._state = self._START
        self._key = _JsonString()
        self._say: _JsonString | None = None
        self._depth = 0                 # how deep inside a skipped object or list
        self._skip_escape = False

    def text(self) -> str:
        return self._say.text() if self._say is not None else ""

    def feed(self, chunk: str) -> None:
        for char in chunk:
            if self.done or self.broken:
                return
            self._step(char)

    def _step(self, char: str) -> None:
        state = self._state
        if state == self._SAY:
            assert self._say is not None
            self.done = self._say.push(char)
        elif state == self._START:
            if char == "{":
                self._state = self._KEY_OR_END
            elif not char.isspace():
                self.broken = True
        elif state == self._KEY_OR_END:
            if char == '"':
                self._key = _JsonString()
                self._state = self._KEY
            elif char != "," and not char.isspace():
                self.broken = True      # the object ended (or is not JSON) with no say: nothing more to find
        elif state == self._KEY:
            if self._key.push(char):
                self._state = self._COLON
        elif state == self._COLON:
            if char == ":":
                self._state = self._VALUE
            elif not char.isspace():
                self.broken = True
        elif state == self._VALUE:
            self._value(char)
        elif state == self._SKIP_STRING:
            if self._skip_escape:
                self._skip_escape = False
            elif char == "\\":
                self._skip_escape = True
            elif char == '"':
                self._state = self._SKIP_NESTED if self._depth else self._KEY_OR_END
        elif state == self._SKIP_ATOM:
            if char == ",":
                self._state = self._KEY_OR_END
            elif char == "}":
                self.broken = True
        elif state == self._SKIP_NESTED:
            if char == '"':
                self._state = self._SKIP_STRING
            elif char in "{[":
                self._depth += 1
            elif char in "}]":
                self._depth -= 1
                if not self._depth:
                    self._state = self._KEY_OR_END

    def _value(self, char: str) -> None:
        if char.isspace():
            return
        if char == '"':
            if self._key.text() == SAY_KEY:
                self._say = _JsonString()
                self._state = self._SAY
            else:
                self._state = self._SKIP_STRING
        elif char in "{[":
            self._depth = 1
            self._state = self._SKIP_NESTED
        else:
            self._state = self._SKIP_ATOM   # a number, true, false, null (a "say" that is one is no say)


class SayWatch:
    """The words of the reply's "say" as its JSON is written, from a run's ``stream_event`` chunks (feed, for
    run_cli's ``watch``). Only the input of a StructuredOutput tool call of the main conversation counts: another
    tool's input, a text block or a sub-agent's chunk is never looked at.

    ``on_words(text, complete)`` hears the words so far, one line (as stream.Plan.say has them; a space at the end
    says the last word has ended), each time they grow, and once ``complete`` when the closing quote came. A second
    call of the tool (the CLI's retry after its schema check) starts over, heard only from where its words differ from
    the first's (the same words again: nothing new). More than SAY_CAP characters is no say a plan can have: nothing
    more is heard. ``first_at`` / ``complete_at``: ``clock()`` when the first words came and the say was whole. A
    callback that raises changes nothing."""

    def __init__(self, on_words: Callable[[str, bool], None], *, clock: Callable[[], float] = time.monotonic) -> None:
        self._on_words = on_words
        self._clock = clock
        self._scan: _SayScanner | None = None
        self._index: Any = None
        self._earlier = ""              # what an earlier call of the tool wrote whole
        self._heard = ("", False)
        self.first_at: float | None = None
        self.complete_at: float | None = None

    def feed(self, event: Mapping[str, Any]) -> None:
        if event.get("type") != "stream_event" or event.get("parent_tool_use_id"):
            return
        inner = event.get("event")
        if not isinstance(inner, Mapping):
            return
        kind = inner.get("type")
        if kind == "content_block_delta":
            self._delta(inner)
        elif kind == "content_block_start":
            block = inner.get("content_block")
            if isinstance(block, Mapping) and block.get("type") == "tool_use" and block.get("name") == STRUCTURED_TOOL:
                self._index, self._scan = inner.get("index"), _SayScanner()
            else:
                self._scan = None
        elif kind == "message_start" or (kind == "content_block_stop" and inner.get("index") == self._index):
            self._scan = None

    def _delta(self, inner: Mapping[str, Any]) -> None:
        scan = self._scan
        delta = inner.get("delta")
        if scan is None or inner.get("index") != self._index or not isinstance(delta, Mapping):
            return
        chunk = delta.get("partial_json")
        if delta.get("type") != "input_json_delta" or not isinstance(chunk, str) or scan.done or scan.broken:
            return
        scan.feed(chunk)
        raw = scan.text()
        text = _one_line(raw)
        if not text or len(text) > SAY_CAP:
            return
        complete = scan.done
        if self._earlier and (text == self._earlier if complete else self._earlier.startswith(text)):
            return                      # the tool called again: the same words so far
        shown = text + " " if not complete and raw[-1:].isspace() else text
        if (shown, complete) == self._heard:
            return
        self._heard = (shown, complete)
        if self.first_at is None:
            self.first_at = self._clock()
        if complete:
            self.complete_at = self._clock()
            self._earlier = text
        try:
            self._on_words(shown, complete)
        except Exception:  # noqa: BLE001 - a broken callback never changes the run
            pass


# --------------------------------------------------------------------------
# The engine loop
# --------------------------------------------------------------------------

Progress = Callable[[str, Any], None]


def _report(progress: Progress | None, what: str, value: Any = None) -> None:
    """Tell ``progress`` (the LIVE view); whatever it does, the run goes on unchanged."""
    if progress is None:
        return
    try:
        progress(what, value)
    except Exception:  # noqa: BLE001 - a broken callback never changes the run
        pass


def raw_reply(event: Mapping[str, Any] | None) -> str:
    """The planner's reply in a result event as it came: structured_output as indented JSON, else
    the result text ("" when there is neither). Indenting never makes a reply huge: when the indented text would be
    longer than the LIVE view keeps of a block (REPLY_INDENT_CAP) it is compact JSON, as it came on its line (cut at
    cli.LINE_CAP_BYTES, which no line is longer than)."""
    if not isinstance(event, Mapping):
        return ""
    data = event.get("structured_output")
    if data is not None:
        try:
            pieces, size = [], 0
            for piece in json.JSONEncoder(indent=2, ensure_ascii=False).iterencode(data):   # built a piece at a time
                pieces.append(piece)
                size += len(piece)
                if size > REPLY_INDENT_CAP:
                    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))[:LINE_CAP_BYTES]
            return "".join(pieces)
        except (TypeError, ValueError, RecursionError):
            return ""
    text = event.get("result")
    return text if isinstance(text, str) else ""


Reader = Callable[[Mapping[str, Any], InitSummary | None], Any]   # (result event, init) -> value or AskFailure


def _close_stdin(process: Process) -> None:
    """End of input for a process that holds its stdin (a runner's process without the method has none to hold)."""
    closer = getattr(process, "close_stdin", None)
    if callable(closer):
        try:
            closer()
        except OSError:
            pass


def _discard_quietly(process: Process) -> None:
    try:
        process.kill()
        process.close()
    except OSError:
        pass


def run_planner(runner: Runner, argv: Sequence[str], prompt: str, *, env: Mapping[str, str], cwd: Path,
                timeout_s: float, allow_search: bool, cancel: threading.Event | None = None,
                clock: Callable[[], float] = time.monotonic, init_timeout_s: float = INIT_TIMEOUT_S,
                poll_s: float = POLL_S,
                now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
                progress: Progress | None = None, capture: bool = False, allow_web: bool = False,
                allow_remember: bool = False, on_words: Callable[[str, bool], None] | None = None,
                process: Process | None = None, after_start: Callable[[], None] | None = None,
                allow_agent: bool = False, unreachable: Callable[[], bool] | None = None) -> RunResult:
    """One planner run (run_cli with check_init, check_event and read_result). ``allow_search`` /
    ``allow_web`` / ``allow_remember`` / ``allow_agent``: the run may ask to read mail / for web research / suggest a
    note to remember / work through a task. ``on_words``: the say's words as they are written (SayWatch; the result's
    first_words_s and say_complete_s say when, from the send). ``process`` / ``after_start`` / ``unreachable``:
    run_cli's."""
    watch = SayWatch(on_words, clock=clock) if on_words is not None else None
    sent = clock()
    result = run_cli(runner, argv, prompt, env=env, cwd=cwd, timeout_s=timeout_s,
                     read=lambda event, init: read_result(event, init, allow_search=allow_search, allow_web=allow_web,
                                                          now=now, allow_remember=allow_remember,
                                                          allow_agent=allow_agent),
                     cancel=cancel, clock=clock, init_timeout_s=init_timeout_s, poll_s=poll_s, now=now,
                     progress=progress, capture=capture, watch=watch.feed if watch is not None else None,
                     process=process, after_start=after_start, unreachable=unreachable)
    if watch is None or watch.first_at is None:
        return result
    return replace(result, first_words_s=watch.first_at - sent,
                   say_complete_s=watch.complete_at - sent if watch.complete_at is not None else None)


def exit_failure(tail: str, exit_code: int | None, *,
                 now: Callable[[], datetime] = lambda: datetime.now().astimezone()) -> AskFailure:
    """Why a process that ended with no result ended, from its stderr's tail and exit code (stderr itself never
    leaves here: AskFailure holds Jarvis's own words)."""
    if _UNKNOWN_OPTION_RE.search(tail):
        return failure(CLI_UNSUPPORTED, "unknown_option")
    return classify_text(tail, now=now) or failure(ERROR, f"exit {exit_code}" if exit_code is not None else "no_result")


def _retry_stop(event: Mapping[str, Any]) -> AskFailure | None:
    """The early stop a system/api_retry event calls for, if any: no answer at all (error_status null) means offline, a
    5xx that Claude's server is busy; any other status (a sign-in, a limit) is left to Claude Code."""
    attempt, status = _count(event.get("attempt")), event.get("error_status")
    if status is None and attempt >= OFFLINE_ATTEMPTS:
        return failure(OFFLINE, "api_retry")
    if isinstance(status, int) and 500 <= status <= 599 and attempt >= BUSY_ATTEMPTS:
        return failure(SERVER_BUSY, "api_retry", BUSY_STOPPED_MESSAGE)
    return None


def _may_stop(unreachable: Callable[[], bool]) -> bool:
    """Asked only when a run is about to be stopped early: can the model on this PC answer instead? (``unreachable.
    may_stop``; without one, yes.) If it can't, Claude Code goes on trying, as it does without ``unreachable``."""
    check = getattr(unreachable, "may_stop", None)
    if check is None:
        return True
    try:
        return check() is True
    except Exception:  # noqa: BLE001 - unknown: the run goes on
        return False


def _cannot_reach(unreachable: Callable[[], bool]) -> bool:
    try:
        return unreachable() is True
    except Exception:  # noqa: BLE001 - unknown: the run goes on
        return False


def run_cli(runner: Runner, argv: Sequence[str], prompt: str, *, env: Mapping[str, str], cwd: Path,
            timeout_s: float, read: Reader, init_check: Callable[[Mapping[str, Any]], InitSummary] = check_init,
            event_check: Callable[[Mapping[str, Any]], None] = check_event,
            cancel: threading.Event | None = None,
            clock: Callable[[], float] = time.monotonic, init_timeout_s: float = INIT_TIMEOUT_S,
            poll_s: float = POLL_S,
            now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
            progress: Progress | None = None, capture: bool = False,
            watch: Callable[[Mapping[str, Any]], None] | None = None, process: Process | None = None,
            after_start: Callable[[], None] | None = None, images: Sequence[tuple[str, bytes]] = (),
            unreachable: Callable[[], bool] | None = None) -> RunResult:
    """Start the CLI with ``prompt`` on stdin and read its events until the result, a guard trip
    or stop, the timeout or Cancel (the process is killed then). Never raises for the CLI's
    behaviour. ``init_check`` checks the first event (InitSummary, or GuardTrip / RunStop),
    ``event_check`` every later one (GuardTrip / RunStop stop the run), ``read`` the result
    event. ``progress`` / ``capture``: see the module docs (neither changes the run). ``watch`` hears
    every stream_event that passed the checks (a callback that raises changes nothing). ``process``: a CLI
    started ahead of this question gets the prompt instead of a new one; ``after_start``: called once the prompt
    is on its way (either way). ``images``: a capture's pictures, which only a stream-json command line can carry
    (cli.stream_message); with any other one the run is refused before it starts (nothing is sent).
    ``unreachable`` (ask.backup.Reach; Ask's own runs while the model on this PC may answer): a run that has said
    nothing is stopped early when Claude can't be reached (OFFLINE, or SERVER_BUSY). None: it waits as ever."""
    started = clock()
    stream_input = holds_stdin(argv)
    if images and not stream_input:
        return RunResult(failure=failure(ERROR, PICTURES_NEED_STREAM))
    try:
        payload = stream_message(prompt, images) if stream_input else prompt
    except ValueError:
        return RunResult(failure=failure(ERROR, PICTURES_NEED_STREAM))
    ahead = process is not None
    if process is not None:
        if not process.send(payload):   # it ended while it waited: nothing was sent
            _discard_quietly(process)
            return RunResult(failure=failure(ERROR, PRESTART_DIED))
    else:
        try:
            process = runner.start(argv, stdin_text=payload, env=env, cwd=cwd)
        except OSError as exc:
            logger.warning("Ask: Claude Code could not be started (%s)", type(exc).__name__)
            return RunResult(failure=failure(ERROR, "start"))
    _report(progress, "started", True if ahead else None)
    if after_start is not None:
        try:
            after_start()
        except Exception as exc:  # noqa: BLE001 - only prepares the next request
            logger.warning("Ask: the next Claude Code could not be prepared (%s)", type(exc).__name__)
    init: InitSummary | None = None
    result_event: Mapping[str, Any] | None = None
    stop: AskFailure | None = None
    limit: LimitSignal | None = None
    garbage = 0
    pre_init = 0         # system events before the init (skipped, up to PRE_INIT_SYSTEM_MAX)
    turns = 0
    output = False       # an event other than Claude Code's own start came
    retried = False      # Claude Code said it is trying the server again (system/api_retry)
    served = False       # ... and its server gave an error at one of them
    due: AskFailure | None = None        # ... and the early stop that calls for, until due_until
    due_until = 0.0
    try:
        while True:
            if cancel is not None and cancel.is_set():
                stop = failure(CANCELLED, "cancel")
                break
            elapsed = clock() - started
            if elapsed >= timeout_s:
                stop = failure(TIMEOUT, TIMEOUT_WORKING if output else "timeout")
                break
            if init is None and elapsed >= init_timeout_s:
                stop = failure(GUARD, NO_INIT)
                break
            if unreachable is not None and init is not None and not output and not retried \
                    and elapsed >= REACH_FROM_S and _cannot_reach(unreachable) and elapsed >= REACH_STOP_S \
                    and _may_stop(unreachable):
                stop = failure(OFFLINE, "unreachable")
                break
            if due is not None and (output or elapsed >= due_until):
                due = None
            if due is not None and _may_stop(unreachable):
                stop = due
                break
            wait = min(poll_s, max(0.0, timeout_s - elapsed))
            if init is None:
                wait = min(wait, max(0.0, init_timeout_s - elapsed))
            try:
                line = process.read_line(wait)
            except OutputTooLong:
                stop = failure(GARBLED, "line_too_long")
                break
            if line is None:
                break
            if not line:
                continue
            event = parse_event(line)
            if event is None:
                garbage += 1
                continue
            limit = rate_limit_signal(event, now=now)
            if limit is not None:   # off the plan (extra usage) or at its limit: stop before any more turns
                stop = _limit_failure(limit, now())
                break
            try:
                if init is None:
                    if event.get("type") == "result":
                        result_event = event   # e.g. a sign-in error before any init: never a plan
                        _report(progress, "result")
                        break
                    if event.get("type") == "system" and event.get("subtype") != "init":
                        pre_init += 1          # Claude Code's own housekeeping: no turn, no tool
                        if pre_init > PRE_INIT_SYSTEM_MAX:
                            raise GuardTrip(PRE_INIT)
                        continue
                    init = init_check(event)
                    _report(progress, "init", init)
                    continue
                event_check(event)
            except GuardTrip as trip:
                stop = failure(GUARD, trip.reason)
                break
            except RunStop as stopped:
                stop = stopped.failure
                break
            if event.get("type") != "system":
                output = True
            elif unreachable is not None and not output and event.get("subtype") == "api_retry":
                retried = True
                due, due_until = _retry_stop(event), clock() - started + RETRY_HOLD_S
                served = served or isinstance(event.get("error_status"), int)
                if served and not getattr(unreachable, "busy_stops", True):
                    due = None           # the rundown: Claude's server is there, only busy
            if event.get("type") == "stream_event":
                if watch is not None:
                    try:
                        watch(event)
                    except Exception:  # noqa: BLE001 - what is shown never changes the run
                        pass
                continue
            if event.get("type") == "assistant":
                turns += 1
                _report(progress, "turn", turns)
            if event.get("type") == "result":
                result_event = event
                _report(progress, "result")
                break
    finally:
        _close_stdin(process)   # read until the result, then close it: a CLI that holds its stdin ends now
        if stop is not None:
            process.kill()
            _report(progress, "stopped", stop)
        exit_code = process.wait((STREAM_EXIT_S if stream_input else 5.0) if stop is None else 2.0)
        if exit_code is None:
            process.kill()
            exit_code = process.wait(2.0)
        tail = process.stderr_tail()
        process.close()
    measured = int((clock() - started) * 1000)
    if garbage:
        logger.info("Ask: skipped %d unreadable output line(s)", garbage)
    if stop is not None:
        return RunResult(failure=stop, init=init, stats=RunStats(duration_ms=measured, exit_code=exit_code),
                         limit=limit)
    if result_event is None:
        if ahead and not output:   # started ahead, it ended before any output: the engine runs cold
            return RunResult(failure=failure(ERROR, PRESTART_DIED), init=init,
                             stats=RunStats(duration_ms=measured, exit_code=exit_code))
        found = exit_failure(tail, exit_code, now=now)
        return RunResult(failure=found, init=init, stats=RunStats(duration_ms=measured, exit_code=exit_code))
    stats = stats_of(result_event, measured_ms=measured, exit_code=exit_code)
    outcome = read(result_event, init)
    reply = raw_reply(result_event) if capture else ""
    if isinstance(outcome, AskFailure):
        return RunResult(failure=outcome, init=init, stats=stats, reply=reply)
    if isinstance(outcome, Plan):
        return RunResult(plan=outcome, init=init, stats=stats, reply=reply)
    return RunResult(init=init, stats=stats, reply=reply, answer=outcome)
