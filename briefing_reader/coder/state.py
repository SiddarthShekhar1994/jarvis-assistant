"""What a coding job shows (PLAN-coder section 2): Claude Code's stream-json events and Jarvis's own decisions folded
into one JobState, which the CODE screen draws (coder.frames) and the spoken lines read (coder.speech).

Pure and Qt-free: no file, no log, no clock (the caller stamps ``now``). ``apply(event)`` takes one parsed event;
``note_decision`` / ``open_ask`` / ``close_ask`` take Jarvis's own approve-tool steps. Everything here is for the owner's
screen: the logger never sees a path, a command or Claude's words.

Phases (the B2 step ring): READ (Read / Glob / Grep), PLAN (the lead's words or a to-do list before any change),
CHANGE (an allowed Edit / Write), TEST (the project's test command), CHECK (the end). A phase may come back (READ after
CHANGE); ``phase`` is the current one and ``passed`` the ones already seen.
"""

from __future__ import annotations

import difflib
import os
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

READ, PLAN, CHANGE, TEST, CHECK = "read", "plan", "change", "test", "check"
PHASES = (READ, PLAN, CHANGE, TEST, CHECK)

# Status of the job as a whole.
STARTING, WORKING, WAITING, DONE, FAILED, STOPPED, CAPPED, SCRAPPED, BACKTRACKED = (
    "starting", "working", "waiting", "done", "failed", "stopped", "capped", "scrapped", "backtracked")
ENDED = frozenset({DONE, FAILED, STOPPED, CAPPED, SCRAPPED, BACKTRACKED})

LOG_CAP = 60
LATEST_LINES = 8
LINE_CAP = 160
NOW_CAP = 90
AGENT_LEAD = "lead"

# Test runners' own count lines (the newest match wins).
_TEST_PATTERNS = (
    (re.compile(r"Tests:\s+(?:(\d+) failed,\s+)?(?:\d+ skipped,\s+)?(?:(\d+) passed,\s+)?(\d+) total"), "jest"),
    (re.compile(r"Tests\s+(?:(\d+) failed\s*\|\s*)?(\d+) passed\s*\((\d+)\)"), "vitest"),
    (re.compile(r"(?:^|=+ )(?:(\d+) failed,? ?)?(?:(\d+) passed)?[^=\n]* in [\d.]+s", re.MULTILINE), "pytest"),
    (re.compile(r"Ran (\d+) tests? in [\d.]+s\s+(OK|FAILED \((?:failures|errors)=(\d+)(?:, (?:errors|failures)=(\d+))?)"),
     "unittest"),
    (re.compile(r"test result: (ok|FAILED)\. (\d+) passed; (\d+) failed"), "cargo"),
)


def _cut(text: Any, cap: int) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= cap else flat[: cap - 1].rstrip() + "…"


def first_sentence(text: Any, cap: int = NOW_CAP) -> str:
    flat = " ".join(str(text or "").replace("`", "").replace("**", "").split())
    match = re.match(r"(.+?[.!?])(?:\s|$)", flat)
    return _cut(match.group(1) if match else flat, cap)


@dataclass
class LogRow:
    verb: str                 # READ, SEARCH, EDIT, WRITE, RUN, HAND, ASK, DENIED, REFUSED, NOTE
    text: str
    agent: str = AGENT_LEAD   # lead / coder / checker
    tone: str = ""            # "" / "ask" / "bad" / "good"

    def __repr__(self) -> str:   # the verb, the agent and the tone only: never the text (a path, a command, Claude's words)
        return f"LogRow({self.verb}, {self.agent}, {self.tone or '-'})"


@dataclass
class FileChange:
    path: str                 # relative to the folder, forward slashes
    added: int = 0
    removed: int = 0
    new: bool = False

    def __repr__(self) -> str:   # counts only: never the path
        return f"FileChange(+{self.added} -{self.removed}, new={self.new})"


@dataclass
class AskCard:
    ask_id: str
    what: str                 # Jarvis's plain words ("Install a package")
    detail: str               # the exact command or path
    changes: str              # what it would change
    kind: str                 # policy.K_*
    reason: str = ""          # Claude's own words, labelled as Claude's on the card
    agent: str = AGENT_LEAD
    outcome: str = ""         # "" while it waits; allowed / allowed_job / denied / timed_out / stopped
    offer: str = ""           # "" / "job" / "installs": the card's second button ("Allow for this job")

    def __repr__(self) -> str:   # the id and the kind only: never the command, the path or Claude's words
        return f"AskCard({self.ask_id}, {self.kind}, {self.agent}, {self.outcome or 'open'})"


@dataclass
class Tests:
    ran: int = 0
    passed: int = 0
    failed: int = 0
    runs: int = 0
    ok: bool | None = None


@dataclass
class JobState:
    job_id: str
    title: str
    project: str              # the folder's name
    task: str
    model: str = ""
    sub_model: str = ""
    status: str = STARTING
    phase: str = READ
    passed: list[str] = field(default_factory=list)
    log: list[LogRow] = field(default_factory=list)
    files: "OrderedDict[str, FileChange]" = field(default_factory=OrderedDict)
    latest_path: str = ""
    latest_lines: list[tuple[str, str]] = field(default_factory=list)   # ("+" / "-" / " ", text)
    now: str = ""
    tests: Tests = field(default_factory=Tests)
    turns: int = 0
    max_turns: int = 0
    asks: int = 0
    denied: int = 0
    ask: AskCard | None = None
    summary_title: str = ""
    summary: str = ""
    end_reason: str = ""      # a fixed word: done, max_turns, wall_cap, stopped, init:<code>, exit, ...
    git: bool = False
    branch: str = ""
    reverted: bool = False    # a git job that changed no file: the owner was put back on their own branch (no Undo needed)
    started_at: float = 0.0
    ended_at: float = 0.0
    folder: str = ""
    # Not drawn: the stream's own bookkeeping.
    _pending: dict[str, tuple[str, dict[str, Any], str]] = field(default_factory=dict, repr=False)
    _tasks: dict[str, str] = field(default_factory=dict, repr=False)   # Agent tool_use id -> subagent name
    _open_tasks: set[str] = field(default_factory=set, repr=False)
    _test_ids: set[str] = field(default_factory=set, repr=False)
    _lead_text: str = field(default="", repr=False)

    def __repr__(self) -> str:   # never the task, a path or Claude's words
        return f"JobState({self.job_id}, {self.status}, {self.phase}, {len(self.files)} files)"

    # ---- the ring ---------------------------------------------------------------------------------------------------

    def enter(self, phase: str) -> None:
        if phase not in PHASES:
            return
        if self.phase != phase and self.phase not in self.passed:
            self.passed.append(self.phase)
        self.phase = phase

    @property
    def ended(self) -> bool:
        return self.status in ENDED

    @property
    def open_tasks(self) -> int:
        return len(self._open_tasks)

    def add_log(self, verb: str, text: str, agent: str = AGENT_LEAD, tone: str = "") -> None:
        self.log.append(LogRow(verb, _cut(text, LINE_CAP), agent, tone))
        if len(self.log) > LOG_CAP:
            del self.log[: len(self.log) - LOG_CAP]

    def relative(self, path: Any) -> str:
        text = str(path or "")
        if not text:
            return ""
        if self.folder:
            try:
                folder = os.path.normcase(os.path.realpath(self.folder))
                full = os.path.realpath(text if os.path.isabs(text) else os.path.join(self.folder, text))
                if os.path.normcase(full).startswith(folder + os.sep):
                    return full[len(folder) + 1:].replace("\\", "/")
            except (OSError, ValueError):
                pass
        return text.replace("\\", "/").rsplit("/", 1)[-1] if os.path.isabs(text) else text.replace("\\", "/")

    def agent_for(self, parent_tool_use_id: Any) -> str:
        """Who a step belongs to: the lead, or the subagent the Agent tool_use ``parent_tool_use_id`` started."""
        if not parent_tool_use_id:
            return AGENT_LEAD
        return self._tasks.get(str(parent_tool_use_id), "helper")

    def _agent_of(self, event: Mapping[str, Any]) -> str:
        return self.agent_for(event.get("parent_tool_use_id"))

    # ---- events -----------------------------------------------------------------------------------------------------

    def apply(self, event: Mapping[str, Any]) -> None:
        kind = event.get("type")
        if kind == "system":
            self._system(event)
        elif kind == "assistant":
            self._assistant(event)
        elif kind == "user":
            self._user(event)
        elif kind == "result":
            self._result(event)

    def _system(self, event: Mapping[str, Any]) -> None:
        subtype = event.get("subtype")
        if subtype == "init":
            self.status = WORKING if self.status == STARTING else self.status
            self.model = _cut(event.get("model"), 40) or self.model
        elif subtype == "task_started":
            tool_id = str(event.get("tool_use_id") or "")
            if tool_id:
                self._open_tasks.add(tool_id)
        elif subtype == "task_progress":
            words = first_sentence(event.get("description"))
            if words:
                self.now = words
        elif subtype == "task_notification":
            self._open_tasks.discard(str(event.get("tool_use_id") or ""))

    def _assistant(self, event: Mapping[str, Any]) -> None:
        message = event.get("message")
        if not isinstance(message, Mapping):
            return
        agent = self._agent_of(event)
        for block in message.get("content") or []:
            if not isinstance(block, Mapping):
                continue
            if block.get("type") == "text":
                text = str(block.get("text") or "")
                if text.strip():
                    self.now = first_sentence(text) or self.now
                    if agent == AGENT_LEAD:
                        self._lead_text = text
                        if self.phase == READ and not self.files:
                            self.enter(PLAN)
            elif block.get("type") == "tool_use":
                self._tool_use(block, agent)

    def _tool_use(self, block: Mapping[str, Any], agent: str) -> None:
        name = str(block.get("name") or "")
        given = block.get("input") if isinstance(block.get("input"), Mapping) else {}
        tool_id = str(block.get("id") or "")
        self._pending[tool_id] = (name, dict(given), agent)
        if name == "Read":
            self.enter(READ)
            self.add_log("READ", self.relative(given.get("file_path")), agent)
        elif name in ("Glob", "Grep"):
            self.enter(READ)
            self.add_log("SEARCH", f"\"{_cut(given.get('pattern'), 60)}\"", agent)
        elif name in ("Agent", "Task"):
            helper = str(given.get("subagent_type") or "helper")[:20]
            self._tasks[tool_id] = helper
            self.add_log("HAND", f"{helper}: {_cut(given.get('description'), 80)}", agent)
        elif name in ("TodoWrite", "TaskCreate"):
            if not self.files:
                self.enter(PLAN)

    def _user(self, event: Mapping[str, Any]) -> None:
        message = event.get("message")
        content = message.get("content") if isinstance(message, Mapping) else None
        if not isinstance(content, list):
            return
        decisions = {str(meta.get("id")): (meta.get("permission_decision") or {}).get("decision")
                     for meta in event.get("tool_result_meta") or [] if isinstance(meta, Mapping)}
        for block in content:
            if not isinstance(block, Mapping) or block.get("type") != "tool_result":
                continue
            tool_id = str(block.get("tool_use_id") or "")
            pending = self._pending.pop(tool_id, None)
            if tool_id in self._test_ids:
                self._test_ids.discard(tool_id)
                self._test_output(_result_text(block.get("content")), bool(block.get("is_error")))
            if pending is None:
                continue
            name, given, agent = pending
            if decisions.get(tool_id) == "reject" and name not in ("Edit", "Write", "Bash", "MultiEdit"):
                self.add_log("DENIED", self.relative(given.get("file_path")) or name, agent, "bad")

    def _test_output(self, text: str, is_error: bool) -> None:
        self.tests.runs += 1
        found = parse_tests(text)
        if found is not None:
            self.tests.ran, self.tests.passed, self.tests.failed = found
            self.tests.ok = found[2] == 0 and found[0] > 0
        else:
            self.tests.ok = not is_error
        verb_text = (f"{self.tests.passed} / {self.tests.ran} pass" if found else ("passed" if self.tests.ok else
                                                                                   "failed"))
        if self.log and self.log[-1].verb == "RUN" and "·" not in self.log[-1].text:
            self.log[-1].text = _cut(f"{self.log[-1].text} · {verb_text}", LINE_CAP)
            self.log[-1].tone = "good" if self.tests.ok else "bad"

    def _result(self, event: Mapping[str, Any]) -> None:
        self.turns = int(event.get("num_turns") or self.turns or 0)
        text = str(event.get("result") or self._lead_text or "")
        lines = [line.strip().strip("#*").strip() for line in text.splitlines() if line.strip()]
        if lines:
            self.summary_title = _cut(lines[0].rstrip("."), 48)
            self.summary = _cut(" ".join(lines[1:]), 360)
        subtype = str(event.get("subtype") or "")
        if subtype == "error_max_turns":
            self.end_reason = "max_turns"
        elif subtype == "success" and not event.get("is_error"):
            self.end_reason = "done"
        else:
            self.end_reason = "error"

    # ---- Jarvis's own steps (the approve tool) ----------------------------------------------------------------------

    def note_decision(self, tool: str, given: Mapping[str, Any], decision: Any, agent: str, tool_id: str = "") -> None:
        """An approve-tool answer that needed no card (allowed or refused)."""
        if decision.verdict == "allow":
            if tool in ("Edit", "Write", "MultiEdit"):
                self._edit(tool, given, agent)
            elif tool == "Bash":
                self.enter(TEST)
                self.add_log("RUN", str(given.get("command") or ""), agent)
                if tool_id:
                    self._test_ids.add(tool_id)
        elif decision.verdict == "refuse":
            self.denied += 1
            self.add_log("REFUSED", f"{decision.what}", agent, "bad")

    def _edit(self, tool: str, given: Mapping[str, Any], agent: str) -> None:
        self.enter(CHANGE)
        path = self.relative(given.get("file_path"))
        change = self.files.get(path)
        new_file = change is None and tool == "Write" and not _exists(self.folder, path)
        if change is None:
            change = FileChange(path, new=new_file)
            self.files[path] = change
        self.files.move_to_end(path)
        lines = diff_lines(tool, given)
        change.added += sum(1 for sign, _ in lines if sign == "+")
        change.removed += sum(1 for sign, _ in lines if sign == "-")
        self.latest_path = path
        self.latest_lines = [(sign, _cut(text, LINE_CAP)) for sign, text in lines if sign in "+-"][:LATEST_LINES]
        self.add_log("WRITE" if new_file else "EDIT", path, agent)

    def set_counts(self, path: str, added: int, removed: int) -> None:
        """Git's own numbers for a file (against the checkpoint) replace the ones counted from the edits."""
        change = self.files.get(path)
        if change is not None:
            change.added, change.removed = max(0, int(added)), max(0, int(removed))

    def open_ask(self, card: AskCard) -> None:
        self.ask = card
        self.asks += 1
        self.status = WAITING
        self.add_log("ASK", card.detail or card.what, card.agent, "ask")

    def close_ask(self, outcome: str) -> None:
        if self.ask is None:
            return
        self.ask.outcome = outcome
        if not outcome.startswith("allowed"):
            self.denied += 1
            if self.log and self.log[-1].verb == "ASK":
                self.log[-1].text = _cut(f"{self.log[-1].text} · {outcome.replace('_', ' ')}", LINE_CAP)
        self.ask = None
        if self.status == WAITING:
            self.status = WORKING

    def finish(self, status: str, reason: str, now: float) -> None:
        self.status = status
        self.end_reason = reason or self.end_reason
        self.ended_at = now
        self.ask = None
        if status == DONE:
            self.enter(CHECK)
            self.passed = [phase for phase in PHASES if phase != CHECK]


def _exists(folder: str, relative: str) -> bool:
    try:
        return bool(folder) and (Path(folder) / relative).exists()
    except (OSError, ValueError):
        return False


def _result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(part.get("text") or "") for part in content if isinstance(part, Mapping))
    return ""


def diff_lines(tool: str, given: Mapping[str, Any]) -> list[tuple[str, str]]:
    """An edit's changed lines from the tool's own input: Edit's old and new strings, MultiEdit's edits, Write's text
    (all added)."""
    if tool == "Write":
        return [("+", line) for line in str(given.get("content") or "").splitlines()]
    pairs: list[tuple[str, str]] = []
    if tool == "MultiEdit":
        pairs = [(str(edit.get("old_string") or ""), str(edit.get("new_string") or ""))
                 for edit in given.get("edits") or [] if isinstance(edit, Mapping)]
    else:
        pairs = [(str(given.get("old_string") or ""), str(given.get("new_string") or ""))]
    lines: list[tuple[str, str]] = []
    for old, new in pairs:
        for line in difflib.unified_diff(old.splitlines(), new.splitlines(), n=0, lineterm=""):
            if line.startswith(("+++", "---", "@@")):
                continue
            if line[:1] in "+-":
                lines.append((line[0], line[1:]))
    return lines


_GO_TEST_RE = re.compile(r"^\s*--- (PASS|FAIL): ", re.MULTILINE)
_GO_PACKAGE_RE = re.compile(r"^(ok|FAIL)\s+\S+\s+(?:[\d.]+s|\(cached\)|\[[^\]\n]*\])", re.MULTILINE)


def _go_summary(text: str) -> tuple[int, tuple[int, int, int]] | None:
    """go test has no summary line: count its "--- PASS/FAIL" lines (with -v, and every failure), else its per-package
    "ok" / "FAIL" lines. Position: the last such line (the newest summary wins)."""
    tests = list(_GO_TEST_RE.finditer(text))
    packages = list(_GO_PACKAGE_RE.finditer(text))
    if not packages and not tests:
        return None
    last = max([m.start() for m in tests + packages])
    if tests and (not packages or any(m.group(1) == "PASS" for m in tests)):
        failed = sum(1 for m in tests if m.group(1) == "FAIL")
        return last, (len(tests), len(tests) - failed, failed)
    failed = sum(1 for m in packages if m.group(1) == "FAIL") or sum(1 for m in tests if m.group(1) == "FAIL")
    count = len(packages)
    return last, (count, max(0, count - failed), failed)


def parse_tests(text: str) -> tuple[int, int, int] | None:
    """(ran, passed, failed) from a test runner's own summary line (jest, vitest, pytest, unittest, cargo; go's
    "--- PASS/FAIL" and "ok / FAIL <package>" lines), or None when none is there."""
    best: tuple[int, tuple[int, int, int]] | None = None
    go = _go_summary(text or "")
    if go is not None:
        best = go
    for pattern, runner in _TEST_PATTERNS:
        for match in pattern.finditer(text or ""):
            groups = match.groups()
            if runner == "jest":
                failed, passed, total = int(groups[0] or 0), int(groups[1] or 0), int(groups[2])
                found = (total, passed, failed)
            elif runner == "vitest":
                failed, passed = int(groups[0] or 0), int(groups[1])
                found = (passed + failed, passed, failed)
            elif runner == "pytest":
                failed, passed = int(groups[0] or 0), int(groups[1] or 0)
                if not failed and not passed:
                    continue
                found = (passed + failed, passed, failed)
            elif runner == "unittest":
                total = int(groups[0])
                failed = 0 if groups[1] == "OK" else int(groups[2] or 0) + int(groups[3] or 0)
                found = (total, total - failed, failed)
            else:
                passed, failed = int(groups[1]), int(groups[2])
                found = (passed + failed, passed, failed)
            if best is None or match.start() >= best[0]:
                best = (match.start(), found)
    return best[1] if best else None
