"""The CODE screen's frames (PLAN-coder sections 2, 3, 5 and 6): a JobState - or the project picker's candidates - as the
board's "code" frame (board.protocol's ``_code_body``), which the page draws round the canvas's own orb. Qt-free and
pure: no file, no log, no clock (the caller stamps ``now``), no network; nothing here raises for odd data (only a frame id
that is not one raises ValueError: the caller's mistake).

    from_job(job, *, frame_id, now, remote) -> Built
        the job as it stands: its ring (READ PLAN CHANGE TEST CHECK: what is passed, what goes on, what waits for the
        owner), the progress blocks, the clock, turns used of the cap, the lead's latest words, the log's last rows, the
        files changed (oldest first: the page shows the newest three on beams), the latest change as a small diff, the
        amber card while Jarvis's approve tool waits, and - once it ended - the end card with its right buttons.
        ``remote``: whether the folder has a GitHub remote (None: not known yet) - it decides between "Open a PR..." and
        "No GitHub remote"
    from_picker(candidates, *, question, heard, frame_id) -> Built | None
        "Which project?": the folders Jarvis found, the best match first. None when there is none
    project_tags(opened=, git=, tests=) -> tuple of (words, tone)       a candidate's tags, in the page's three tones
    orb_state(job) -> str          the canvas orb's state word for the job: needs (a card waits), thinking, idle (ended)
    short_path(path) -> str        a folder shortened from the left to fit the frame

Every string goes through board.frames.clean (secrets redacted, control and bidi characters shown as "<U+202E>", cut to
its cap as the page counts it). Nothing here approves, stops, pushes or undoes anything: the buttons the frame carries
are the page's own words for keys the app answers itself - and voice never sends one (PLAN-coder section 3).
Never a log line from here: the caller logs a state word and counts, never a path, a command or Claude's words.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from ..board import protocol
from ..board.frames import Built, _check_id, _frame, clean
from . import policy, state as job_state

FRAME_ID = "code"
ELLIPSIS = "…"
SEPARATOR = " · "
UNTITLED = "Coding job"                # a job whose title never came
SAVED = "Opus leads · Sonnet codes"    # the job's own agents (PLAN-coder "Owner's answers" 1)
INDENT_CAP = 16                        # a diff line keeps this many leading spaces at most
TAB = "  "

# The job's status as the page's state word.
_STATES = {job_state.STARTING: "working", job_state.WORKING: "working", job_state.WAITING: "waits",
           job_state.DONE: "done", job_state.FAILED: "failed", job_state.STOPPED: "stopped",
           job_state.CAPPED: "capped", job_state.SCRAPPED: "scrapped", job_state.BACKTRACKED: "backtracked"}
_AGENTS = {"lead": "lead", "coder": "coder", "checker": "checker"}
_ASK_KINDS = {policy.K_INSTALL: "install", policy.K_NETWORK: "network", policy.K_PUSH: "push",
              policy.K_DELETE: "delete", policy.K_OUTSIDE: "outside", policy.K_PROTECTED: "protected",
              policy.K_COMMAND: "command", policy.K_SECRET: "secret"}
_FAMILIES = ("opus", "sonnet", "haiku")


@dataclass(frozen=True)
class Candidate:
    """One folder the picker offers (the project finder's own data: coder part 5). Every word is the owner's own, shown
    as text. repr: the count of tags only."""

    key: str                                  # an id the app looks the folder up by ("pick:<key>")
    name: str                                 # the folder's name
    where: str                                # its path (shortened here)
    tags: tuple[tuple[str, str], ...] = ()    # (words, tone): protocol.CODE_TAG_TONES
    best: bool = False

    def __repr__(self) -> str:
        return f"Candidate({len(self.tags)} tags, best={self.best})"


def project_tags(*, opened: str = "", git: bool | None = None, tests: bool | None = None) -> tuple[tuple[str, str], ...]:
    """A candidate's tags as the picker shows them: when it was last opened (plain), "Git · undo works" (good) or "No git ·
    undo not possible" (a warning; nothing when not known), and "Has tests" (plain)."""
    tags: list[tuple[str, str]] = []
    if opened:
        tags.append((opened, ""))
    if git is True:
        tags.append(("Git · undo works", "ok"))
    elif git is False:
        tags.append(("No git · undo not possible", "warn"))
    if tests:
        tags.append(("Has tests", ""))
    return tuple(tags)


def short_path(path: Any, cap: int = protocol.CODE_PATH_CAP) -> str:
    """A path cleaned and, when it is longer than ``cap``, cut from the left ("…\\Projects\\planner-app")."""
    text = clean(path)
    if len(text) <= cap and protocol.units(text) <= cap:
        return text
    tail = text[-(cap - 1):]
    cut_at = min((tail.find(sep) for sep in ("\\", "/") if sep in tail), default=-1)
    if 0 <= cut_at < len(tail) - 1:
        tail = tail[cut_at:]
    return ELLIPSIS + tail


def _count(value: Any, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    return max(0, min(high, number))


def _safe_id(value: Any, fallback: str) -> str:
    text = re.sub(r"[^A-Za-z0-9_-]", "", str(value or ""))[: protocol.ID_CAP]
    return text or fallback


def _family(model: Any) -> str:
    text = str(model or "").lower()
    for name in _FAMILIES:
        if name in text:
            return name
    return ""


def model_words(model: Any, sub_model: Any = "") -> str:
    """The header's words for who does what: "Opus leads · Sonnet codes" (the job's own agents: the lead plans, the
    subagents write and check). A model Jarvis does not know by family is shown as its name, cut."""
    lead, sub = _family(model), _family(sub_model)
    if not lead:
        return clean(model, protocol.META_CAP)
    if lead == "opus" and not sub:
        sub = "sonnet"                       # (Jarvis defines the two subagents itself: --agents, both sonnet)
    if not sub or sub == lead:
        return lead.capitalize()
    return f"{lead.capitalize()} leads{SEPARATOR}{sub.capitalize()} codes"


def _state_of(job: Any) -> str:
    return _STATES.get(str(getattr(job, "status", "")), "working")


def orb_state(job: Any) -> str:
    """The canvas orb's state word (protocol.ORB_STATES) while the CODE screen shows: ``needs`` (amber) while a card
    waits, ``thinking`` while it works, ``idle`` once it ended."""
    state = _state_of(job)
    if state == "waits":
        return "needs"
    return "thinking" if state == "working" else "idle"


def _ring(job: Any, state: str) -> list[str]:
    """The five steps: a passed step "done" (also one the job came back from), the current one "live" (or "wait" while
    a card waits), the rest ""; a finished job has them all passed."""
    current = str(getattr(job, "phase", ""))
    passed = set(getattr(job, "passed", None) or ())
    steps: list[str] = []
    for phase in job_state.PHASES:
        if state == "done" or (phase in passed and phase != current):
            steps.append("done")
        elif phase == current and state in ("working", "waits"):
            steps.append("wait" if state == "waits" else "live")
        else:
            steps.append("")
    return steps


def _blocks(ring: Sequence[str]) -> int:
    """How many of the progress blocks are lit: a step done is a whole fifth, one going on half of one."""
    fifths = sum(1.0 if step == "done" else (0.5 if step in ("live", "wait") else 0.0) for step in ring)
    return max(0, min(protocol.CODE_BLOCKS, round(fifths / protocol.CODE_STEPS * protocol.CODE_BLOCKS)))


def _seconds(job: Any, now: Any) -> int:
    began = getattr(job, "started_at", 0.0) or 0.0
    ended = getattr(job, "ended_at", 0.0) or 0.0
    stop = ended if ended else (now if isinstance(now, (int, float)) and not isinstance(now, bool) else began)
    if not began or stop < began:
        return 0
    return min(protocol.TASK_SECONDS_MAX, int(stop - began))


def _code_line(text: Any) -> str:
    """One line of code: its leading spaces kept (up to INDENT_CAP; a tab is two), the rest cleaned and cut."""
    raw = str(text or "").replace("\t", TAB)
    lead = min(INDENT_CAP, len(raw) - len(raw.lstrip(" ")))
    return " " * lead + clean(raw.strip(), protocol.CODE_LINE_CAP - lead)


def _log(job: Any) -> list[dict[str, Any]]:
    rows = []
    for row in list(getattr(job, "log", None) or ())[-protocol.CODE_LOG_CAP:]:
        verb = str(getattr(row, "verb", ""))
        tone = str(getattr(row, "tone", ""))
        agent = str(getattr(row, "agent", "lead"))
        rows.append({"verb": verb if verb in protocol.CODE_VERBS else "NOTE",
                     "text": clean(getattr(row, "text", ""), protocol.CODE_LINE_CAP),
                     "agent": _AGENTS.get(agent, "helper"), "tone": tone if tone in protocol.CODE_TONES else ""})
    return rows


def _files(job: Any) -> list[dict[str, Any]]:
    rows = []
    for change in list((getattr(job, "files", None) or {}).values())[-protocol.CODE_FILES_CAP:]:
        name = clean(getattr(change, "path", ""), protocol.CODE_PATH_CAP)
        if not name:
            continue
        rows.append({"name": name, "added": _count(getattr(change, "added", 0), protocol.CODE_COUNT_MAX),
                     "removed": _count(getattr(change, "removed", 0), protocol.CODE_COUNT_MAX),
                     "new": getattr(change, "new", False) is True})
    return rows


def _diff(job: Any) -> dict[str, Any]:
    lines = []
    for sign, text in list(getattr(job, "latest_lines", None) or ())[: protocol.CODE_DIFF_CAP]:
        if sign in ("+", "-"):
            lines.append({"sign": sign, "text": _code_line(text)})
    return {"file": clean(getattr(job, "latest_path", ""), protocol.CODE_PATH_CAP) if lines else "", "lines": lines}


def _ask(job: Any) -> dict[str, Any] | None:
    card = getattr(job, "ask", None)
    if card is None:
        return None
    agent = str(getattr(card, "agent", "lead"))
    return {"id": _safe_id(getattr(card, "ask_id", ""), "ask"),
            "what": clean(getattr(card, "what", ""), protocol.TITLE_CAP) or "Do something it needs your OK for",
            "detail": clean(getattr(card, "detail", ""), protocol.CODE_DETAIL_CAP),
            "changes": clean(getattr(card, "changes", ""), protocol.WORDS_CAP),
            "reason": clean(getattr(card, "reason", ""), protocol.CODE_REASON_CAP),
            "kind": _ASK_KINDS.get(str(getattr(card, "kind", "")), "unknown"), "agent": _AGENTS.get(agent, "helper")}


def _reason(job: Any, state: str) -> str:
    code = str(getattr(job, "end_reason", ""))
    if state == "capped":
        return "time" if code == "wall_cap" else "turns"
    if state == "failed":
        return "start" if code.startswith("init") else "error"
    return ""


def _end(job: Any, state: str) -> dict[str, Any] | None:
    if state not in protocol.CODE_ENDED:
        return None
    tests = getattr(job, "tests", None)
    ran = _count(getattr(tests, "ran", 0), protocol.CODE_COUNT_MAX)
    passed = min(ran, _count(getattr(tests, "passed", 0), protocol.CODE_COUNT_MAX))
    failed = min(ran, _count(getattr(tests, "failed", 0), protocol.CODE_COUNT_MAX))
    verdict = getattr(tests, "ok", None)
    kind = "" if not ran and verdict is None else ("ok" if verdict else "bad")
    if kind == "bad" and not ran:
        failed = 0                                  # a run that said "failed" with no count: no numbers, only the verdict
    # A git job that changed nothing was put back on the owner's own branch (state.reverted): its branch is not shown, and
    # git with no branch is how the page knows to say "Nothing was changed" (a job with git always has a branch otherwise).
    reverted = getattr(job, "reverted", False) is True
    return {"title": clean(getattr(job, "summary_title", ""), protocol.TITLE_CAP),
            "summary": clean(getattr(job, "summary", ""), protocol.TEXT_CAP), "tests": kind, "ran": ran,
            "passed": passed, "failed": failed,
            "branch": "" if reverted else clean(getattr(job, "branch", ""), protocol.CODE_PATH_CAP),
            "git": getattr(job, "git", False) is True}


def _acts(job: Any, state: str, remote: bool | None) -> list[dict[str, Any]]:
    """The buttons of each state, in the order the page draws them (its own words say what each does)."""
    changed = bool(getattr(job, "files", None))
    git = getattr(job, "git", False) is True
    keys: list[str]
    if state == "working":
        keys = ["stop"]
    elif state == "waits":
        offer = str(getattr(getattr(job, "ask", None), "offer", "") or "")
        second = {policy.OFFER_JOB: ["allow_job"], policy.OFFER_INSTALLS: ["allow_installs"]}.get(offer, [])
        keys = ["allow", *second, "deny", "stop"]
    elif state == "done":
        keys = ["open_project", "see_changes", "open_pr" if remote is not False else "no_remote"]
        if git:
            keys.append("undo")
    elif state == "scrapped":
        keys = ["see_changes", "close"] if changed else ["close"]
    elif state == "pick":
        keys = ["cancel"]
    else:                                           # stopped, backtracked, capped, failed
        keys = []
        if changed:
            keys.append("see_changes")
        if git and getattr(job, "reverted", False) is not True:
            keys.append("undo")                     # (a job that changed nothing was put back already: nothing to undo)
        keys.append("close")
    return [{"key": key, "disabled": key == "no_remote"} for key in keys]


def from_job(job: Any, *, frame_id: str = FRAME_ID, now: Any = None, remote: bool | None = None) -> Built:
    """The job as a "code" frame (see the module doc)."""
    frame_id = _check_id(frame_id)
    state = _state_of(job)
    ring = _ring(job, state)
    files = _files(job)
    title = clean(getattr(job, "title", ""), protocol.TITLE_CAP) or UNTITLED
    project = clean(getattr(job, "project", ""), protocol.META_CAP)
    body = {
        "state": state, "title": title, "project": project,
        "model": model_words(getattr(job, "model", ""), getattr(job, "sub_model", "")),
        "ring": ring, "blocks": _blocks(ring), "seconds": _seconds(job, now),
        "turns": _count(getattr(job, "turns", 0), protocol.CODE_TURNS_MAX),
        "max_turns": _count(getattr(job, "max_turns", 0), protocol.CODE_TURNS_MAX),
        "asks": _count(getattr(job, "asks", 0), protocol.CODE_COUNT_MAX),
        "files_total": _count(len(getattr(job, "files", None) or ()), protocol.CODE_COUNT_MAX),
        "now": clean(getattr(job, "now", ""), protocol.CODE_NOW_CAP),
        "log": _log(job), "files": files, "diff": _diff(job), "ask": _ask(job) if state == "waits" else None,
        "end": _end(job, state), "pick": None, "reason": _reason(job, state), "acts": _acts(job, state, remote),
    }
    if state == "waits" and body["ask"] is None:     # a card that went away as the frame was made: still working
        body["state"] = "working"
        body["ring"] = [("live" if step == "wait" else step) for step in ring]
        body["acts"] = _acts(job, "working", remote)
    meta = {"working": "Working", "waits": "Needs your OK", "done": "Done", "stopped": "Stopped",
            "scrapped": "Scrapped", "backtracked": "Backed up one change", "capped": "Stopped at its limit",
            "failed": "Didn't finish"}[body["state"]]
    return Built((_frame(frame_id, "code", title, meta=meta, body=body),))


def from_picker(candidates: Iterable[Candidate], *, question: Any, heard: Any = "",
                frame_id: str = FRAME_ID) -> Built | None:
    """"Which project?" (see the module doc): up to CODE_CANDIDATES_CAP folders, the best match first, each once."""
    frame_id = _check_id(frame_id)
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    best = False
    for item in candidates or ():
        if not isinstance(item, Candidate) or len(rows) >= protocol.CODE_CANDIDATES_CAP:
            continue
        key = _safe_id(item.key, "")
        name = clean(item.name, protocol.TITLE_CAP)
        if not key or key in seen or not name:
            continue
        seen.add(key)
        tags = [{"words": clean(words, protocol.META_CAP), "tone": tone if tone in protocol.CODE_TAG_TONES else ""}
                for words, tone in list(item.tags)[: protocol.CODE_TAGS_CAP] if clean(words)]
        is_best = item.best is True and not best
        best = best or is_best
        rows.append({"key": key, "name": name, "where": short_path(item.where), "tags": tags, "best": is_best})
    if not rows:
        return None
    rows.sort(key=lambda row: not row["best"])        # (stable: the best one first, the rest as they came)
    ask = clean(question, protocol.TITLE_CAP) or "Which project?"
    body = {
        "state": "pick", "title": ask, "project": "", "model": "", "ring": [""] * protocol.CODE_STEPS, "blocks": 0,
        "seconds": 0, "turns": 0, "max_turns": 0, "asks": 0, "files_total": 0, "now": "", "log": [], "files": [],
        "diff": {"file": "", "lines": []}, "ask": None, "end": None,
        "pick": {"question": ask, "heard": clean(heard, protocol.WORDS_CAP), "candidates": rows},
        "reason": "", "acts": [{"key": "cancel", "disabled": False}],
    }
    return Built((_frame(frame_id, "code", ask, meta="New job", body=body),))


__all__ = ["Candidate", "FRAME_ID", "from_job", "from_picker", "model_words", "orb_state", "project_tags", "short_path"]
