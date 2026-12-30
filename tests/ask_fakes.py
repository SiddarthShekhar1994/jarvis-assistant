"""Fakes for the Ask Jarvis tests: a runner that never starts claude.exe, recorded stream-json runs,
a fake clock, fake Google sources and a fake Gmail reader. Every value is invented."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from briefing_reader.ask import cli
from briefing_reader.ask.context import AccountInfo
from briefing_reader.gcal import EventBrief, Guest
from briefing_reader.gmail import MailReadError, ScanIds

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ask"
HELP_TEXT = (FIXTURES / "help_2.1.293.txt").read_text(encoding="ascii")
PDT = timezone(timedelta(hours=-7), "PDT")
NOW = datetime(2026, 10, 7, 9, 30, tzinfo=PDT)        # a Wednesday
AUTH_OK = json.dumps({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty",
                      "email": "owner@example.edu", "orgName": "Example", "configDirectory": "C:/Users/example/.claude"})


def stream(name: str) -> list[str]:
    return (FIXTURES / f"{name}.jsonl").read_text(encoding="ascii").splitlines()


def init_event(**changes: Any) -> dict[str, Any]:
    return json.loads(stream("success")[0]) | changes


def result_event(structured: Any = None, **changes: Any) -> dict[str, Any]:
    event = json.loads(stream("success")[-1])
    event.pop("structured_output", None)
    if structured is not None:
        event["structured_output"] = structured
    event.update(changes)
    return event


def plan_stream(plan: Mapping[str, Any]) -> list[str]:
    """A recorded-shape run whose StructuredOutput is ``plan``."""
    lines = stream("success")
    call = json.loads(lines[1])
    call["message"]["content"][0]["input"] = dict(plan)
    return [lines[0], json.dumps(call), lines[2], json.dumps(result_event(dict(plan)))]


def without_stream_flags(argv: Sequence[str]) -> list[str]:
    """``argv`` as the plain path has it: without the three items of cli.build_argv(streaming=True)."""
    if cli.INPUT_FORMAT_FLAG not in argv:
        return list(argv)
    at = list(argv).index(cli.INPUT_FORMAT_FLAG)
    return [*argv[:at], *argv[at + 3:]]


def partial_event(inner: Mapping[str, Any], *, parent: str | None = None) -> str:
    """One --include-partial-messages line (the recorded shape of a run with the flag)."""
    return json.dumps({"type": "stream_event", "event": dict(inner), "session_id": "00000000-0000-4000-8000-00000000a5c1",
                       "parent_tool_use_id": parent, "uuid": "55555555-5555-4555-8555-555555555555"})


def tool_chunks(json_text: str, *, size: int | Sequence[int] = 7, name: str = "StructuredOutput", index: int = 0,
                parent: str | None = None) -> list[str]:
    """A tool call's input as it is written: the block's start, ``json_text`` in chunks of ``size`` characters
    (or of each of a list of sizes, the rest in one), the block's stop."""
    chunks: list[str] = []
    if isinstance(size, int):
        chunks = [json_text[at:at + size] for at in range(0, len(json_text), size)]
    else:
        at = 0
        for step in size:
            chunks.append(json_text[at:at + step])
            at += step
        chunks.append(json_text[at:])
    block = {"type": "tool_use", "id": "toolu_fake01", "name": name, "input": {}}
    lines = [partial_event({"type": "content_block_start", "index": index, "content_block": block}, parent=parent)]
    lines += [partial_event({"type": "content_block_delta", "index": index,
                             "delta": {"type": "input_json_delta", "partial_json": chunk}}, parent=parent)
              for chunk in chunks if chunk]
    lines.append(partial_event({"type": "content_block_stop", "index": index}, parent=parent))
    return lines


def words_stream(plan: Mapping[str, Any], *, size: int = 7) -> list[str]:
    """plan_stream with its StructuredOutput written as it comes (--include-partial-messages): the message's start, the
    tool's input in chunks, the whole assistant message, its tool result and the result. "say" is first, as written."""
    lines = plan_stream(plan)
    start = partial_event({"type": "message_start", "message": {"id": "msg_fake01", "role": "assistant", "content": []}})
    stop = partial_event({"type": "message_stop"})
    return [lines[0], start, *tool_chunks(json.dumps(dict(plan)), size=size), stop, *lines[1:]]


class FakeClock:
    """time.monotonic stand-in that moves only when a fake process waits."""

    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class FakeProcess:
    def __init__(self, lines: Sequence[str], *, clock: FakeClock | None = None, exit_code: int = 0,
                 stderr: str = "", hang: bool = False, cancel_after: int | None = None,
                 cancel: threading.Event | None = None, too_long_at: int | None = None) -> None:
        self.lines = list(lines)
        self.clock = clock
        self.exit_code = exit_code
        self.stderr = stderr
        self.hang = hang
        self.killed = False
        self.closed = False
        self.reads = 0
        self.cancel_after = cancel_after
        self.cancel = cancel
        self.too_long_at = too_long_at
        self.sent: list[str] = []         # what send() wrote to its stdin, in order
        self.stdin_closed = False
        self.on_send: Callable[[str], None] | None = None

    def send(self, text: str) -> bool:
        if not self.alive():
            return False
        self.sent.append(text)
        if self.on_send is not None:
            self.on_send(text)
        return True

    def close_stdin(self) -> None:
        self.stdin_closed = True

    def alive(self) -> bool:
        return not self.killed and not self.closed

    def read_line(self, timeout: float) -> str | None:
        self.reads += 1
        if self.cancel_after is not None and self.reads > self.cancel_after and self.cancel is not None:
            self.cancel.set()
        if self.killed:
            return None
        if self.too_long_at is not None and self.reads > self.too_long_at:
            raise cli.OutputTooLong()
        if self.lines:
            return self.lines.pop(0)
        if self.hang:
            if self.clock is not None:
                self.clock.t += max(timeout, 0.01)
            return ""
        return None

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout: float) -> int | None:
        return -9 if self.killed else self.exit_code

    def stderr_tail(self) -> str:
        return self.stderr

    def close(self) -> None:
        self.closed = True


def message_text(stdin_text: str) -> str:
    """The prompt inside one stream-json user message (cli.stream_message); "" for none."""
    if not stdin_text:
        return ""
    event = json.loads(stdin_text)
    assert event["type"] == "user" and event["message"]["role"] == "user" and stdin_text.endswith("\n")
    return event["message"]["content"]


@dataclass
class Started:
    argv: list[str]
    stdin: str         # the prompt (a stream-json run's: the text of its one user message)
    env: dict[str, str]
    cwd: Path
    raw: str = ""      # exactly what the runner got as stdin_text


class FakeRunner:
    """Answers --version / --help / auth status like claude.exe 2.1.293; each start() takes the next
    queued process (FakeProcess or a list of lines). Records everything; never runs anything."""

    def __init__(self, *runs: Any, help_text: str = HELP_TEXT, version: str = "2.1.293 (Claude Code)",
                 auth: str = AUTH_OK, clock: FakeClock | None = None) -> None:
        self.runs = list(runs)
        self.help_text = help_text
        self.version = version
        self.auth = auth
        self.clock = clock
        self.started: list[Started] = []
        self.quick: list[tuple[list[str], dict[str, str]]] = []
        self.processes: list[FakeProcess] = []

    def start(self, argv: Sequence[str], *, stdin_text: str, env: Mapping[str, str], cwd: Path) -> FakeProcess:
        stream_input = cli.holds_stdin(argv)
        started = Started(list(argv), message_text(stdin_text) if stream_input else stdin_text, dict(env), Path(cwd),
                          stdin_text)
        self.started.append(started)
        if not self.runs:
            raise AssertionError("an unexpected planner run")
        item = self.runs.pop(0)
        process = item if isinstance(item, FakeProcess) else FakeProcess(item, clock=self.clock)
        self.processes.append(process)

        def sent_later(text: str) -> None:   # a process started ahead gets its prompt after it started
            started.raw, started.stdin = text, message_text(text)

        process.on_send = sent_later
        attach = getattr(process, "attach", None)    # tests.agent_fakes.FakeEngine: it reads what it was started with
        if callable(attach):
            attach(argv, stdin_text, env, cwd)
        return process

    def run(self, argv: Sequence[str], *, env: Mapping[str, str], cwd: Path | None, timeout: float) -> cli.Completed:
        self.quick.append((list(argv), dict(env)))
        tail = list(argv[1:])
        if tail == ["--version"]:
            return cli.Completed(0, self.version + "\n", "")
        if tail == ["--help"]:
            return cli.Completed(0, self.help_text, "")
        if tail == ["auth", "status", "--json"]:
            return cli.Completed(0 if '"loggedIn": true' in self.auth else 1, self.auth, "")
        raise AssertionError(f"unexpected quick run {tail}")


def fake_exe(root: Path) -> cli.ClaudeExe:
    path = root / "bin" / "claude.exe"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"MZ fake")
    return cli.ClaudeExe(path, cli.SOURCE_STANDALONE)


def brief(event_id: str, title: str, start: datetime, minutes: int = 60, *, organizer_self: bool = True,
          guests: Sequence[tuple[str, str]] = (), calendar_id: str = "primary", recurring: bool = False,
          organizer: tuple[str, str] = ("", "")) -> EventBrief:
    return EventBrief(event_id, calendar_id, title, start=start, end=start + timedelta(minutes=minutes),
                      organizer_self=organizer_self, organizer_name=organizer[0], organizer_email=organizer[1],
                      guests=tuple(Guest(email, name, "needsAction") for name, email in guests), recurring=recurring)


def all_day(event_id: str, title: str, first: date, last: date | None = None) -> EventBrief:
    return EventBrief(event_id, "primary", title, all_day_start=first, all_day_end=last or first)


class FakeReader:
    """GmailReader stand-in: ``threads`` maps thread id -> users.threads.get JSON. A search returns
    ``found``, or with ``found_for`` (address -> thread ids) the ids of the first address the query
    names (none when it names none of them)."""

    def __init__(self, alias: str, threads: Mapping[str, dict] | None = None, *, problem: tuple[str, str] = ("", ""),
                 found: Sequence[str] = (), error: Exception | None = None,
                 found_for: Mapping[str, Sequence[str]] | None = None) -> None:
        self.alias = alias
        self.threads = dict(threads or {})
        self.problem = problem
        self.found = list(found)
        self.found_for = {address: list(ids) for address, ids in (found_for or {}).items()}
        self.error = error
        self.searches: list[str] = []
        self.reads: list[str] = []

    def available(self) -> tuple[str, str]:
        return self.problem

    def search(self, query: str, *, max_threads: int = 3) -> list[str]:
        self.searches.append(query)
        if self.error is not None:
            raise self.error
        if self.found_for:
            ids = next((ids for address, ids in self.found_for.items() if address in query), [])
            return ids[:max_threads]
        return self.found[:max_threads]

    def search_counted(self, query: str, *, count_to: int = 100) -> tuple[list[str], bool]:
        """The ids of up to ``count_to`` matches and whether there were more (gmail.GmailReader's); recorded like search."""
        ids = self.search(query, max_threads=count_to + 1)
        return ids[:count_to], len(ids) > count_to

    def list_messages(self, query: str, *, max_results: int) -> tuple[list[tuple[str, str]], int]:
        """(message id, thread id) of the newest inbox messages of ``threads``, newest first, and how many there are
        (gmail.GmailReader's); the query is recorded like search, its dates are not applied."""
        self.searches.append(query)
        if self.error is not None:
            raise self.error
        inbox = sorted((message for data in self.threads.values() for message in data["messages"]
                        if "INBOX" in message["labelIds"]), key=lambda message: int(message["internalDate"]),
                       reverse=True)
        return [(message["id"], message["threadId"]) for message in inbox[:max_results]], len(inbox)

    def message_metadata(self, message_id: str) -> dict:
        """One message of ``threads`` with its headers only."""
        self.reads.append(message_id)
        for data in self.threads.values():
            for message in data["messages"]:
                if message["id"] == message_id:
                    return dict(message, payload={"headers": message["payload"]["headers"]})
        raise MailReadError("Gmail has no such message", status=404)

    def thread(self, thread_id: str) -> dict:
        self.reads.append(thread_id)
        if thread_id not in self.threads:
            raise MailReadError("Gmail has no such thread", status=404)
        return self.threads[thread_id]


@dataclass
class FakeSources:
    accounts_list: list[AccountInfo] = field(default_factory=list)
    briefs: dict[str, list[EventBrief]] = field(default_factory=dict)
    readers: dict[str, FakeReader] = field(default_factory=dict)
    zone: str = "America/Los_Angeles"
    calls: list[tuple[str, datetime, datetime, tuple[str, ...]]] = field(default_factory=list)
    failing: dict[str, str] = field(default_factory=dict)

    def accounts(self) -> list[AccountInfo]:
        return list(self.accounts_list)

    def time_zone(self) -> str:
        return self.zone

    def event_briefs(self, alias: str, start: datetime, end: datetime,
                     calendars: Sequence[str]) -> tuple[list[EventBrief], str]:
        self.calls.append((alias, start, end, tuple(calendars)))
        if alias in self.failing:
            return [], self.failing[alias]
        return list(self.briefs.get(alias, [])), "yes"

    def reader(self, alias: str) -> FakeReader | None:
        return self.readers.get(alias)


def b64(text: str) -> str:
    import base64

    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def gmail_message(gmail_id: str, *, sender: str, to: str, subject: str, body: str, msgid: str, at_ms: int,
                  html: str | None = None, cc: str = "", labels: Sequence[str] = ("INBOX",),
                  attachment: str | None = None) -> dict[str, Any]:
    headers = [{"name": "From", "value": sender}, {"name": "To", "value": to}, {"name": "Subject", "value": subject},
               {"name": "Message-ID", "value": msgid}, {"name": "Date", "value": "Mon, 5 Oct 2026 14:03:00 -0700"}]
    if cc:
        headers.append({"name": "Cc", "value": cc})
    parts: list[dict[str, Any]] = [{"mimeType": "text/plain", "headers": [{"name": "Content-Type",
                                                                          "value": "text/plain; charset=utf-8"}],
                                    "body": {"data": b64(body), "size": len(body)}}]
    if html is not None:
        parts.append({"mimeType": "text/html", "body": {"data": b64(html)}})
    if attachment is not None:
        parts.append({"mimeType": "text/plain", "filename": "notes.txt",
                      "headers": [{"name": "Content-Disposition", "value": "attachment; filename=notes.txt"}],
                      "body": {"data": b64(attachment), "attachmentId": "att1"}})
    payload = {"mimeType": "multipart/alternative", "headers": headers, "parts": parts}
    return {"id": gmail_id, "threadId": "thr0000001", "labelIds": list(labels), "internalDate": str(at_ms),
            "payload": payload}


def gmail_thread(thread_id: str, messages: Sequence[dict[str, Any]]) -> dict[str, Any]:
    return {"id": thread_id, "messages": [dict(message, threadId=thread_id) for message in messages]}


def gmail_meta_message(gmail_id: str, *, sender: str, to: str, subject: str, at: datetime, labels: Sequence[str] = (
        "INBOX",), cc: str = "", reply_to: str = "", headers: Mapping[str, str] | None = None,
                       msgid: str = "") -> dict[str, Any]:
    """One message as users.threads.get(format="metadata") answers it: ids, labels, date and the
    named headers only (no body, no snippet). ``headers``: List-Id, Auto-Submitted, Precedence ..."""
    items = [("From", sender), ("To", to), ("Subject", subject)]
    if cc:
        items.append(("Cc", cc))
    if reply_to:
        items.append(("Reply-To", reply_to))
    if msgid:
        items.append(("Message-ID", msgid))
    items += list((headers or {}).items())
    return {"id": gmail_id, "labelIds": list(labels), "internalDate": str(int(at.timestamp() * 1000)),
            "payload": {"headers": [{"name": name, "value": value} for name, value in items]}}


def gmail_meta_thread(thread_id: str, messages: Sequence[dict[str, Any]], history: str = "") -> dict[str, Any]:
    """A users.threads.get(format="metadata") answer; ``history`` defaults to the newest message's date."""
    newest = max((int(message.get("internalDate") or 0) for message in messages), default=0)
    return {"id": thread_id, "historyId": history or str(newest // 1000), "messages": list(messages)}


class FakeScanReader(FakeReader):
    """FakeReader with the follow-up scan's methods (gmail.GmailReader's): ``meta`` maps thread id ->
    metadata JSON (listed under a label when one of its messages has it; newest first), ``confirmed`` the
    confirmed bound address ("" = not scanned, ``problem_word`` says why), ``own`` the send-as addresses,
    ``errors`` thread id (or "list:<label>", or "own" for the own-address read) -> an exception raised
    once. A list asked on from a ``next_page`` goes on from there; ``listing_ends``: nothing more comes of it
    and there is still more (Gmail's page limit), so such a list stays cut. Every request is recorded."""

    def __init__(self, alias: str, threads: Mapping[str, dict] | None = None, *, meta: Mapping[str, dict] | None = None,
                 confirmed: str = "me@example.edu", problem_word: str = "", own: Sequence[str] = (),
                 identity: str = "100000000000000000001|me@example.edu", errors: Mapping[str, Exception] | None = None,
                 problem: tuple[str, str] = ("", "")) -> None:
        super().__init__(alias, threads, problem=problem)
        self.meta = dict(meta or {})
        self.confirmed = confirmed
        self.problem_word = problem_word
        self.own = tuple(own)
        self.identity = identity
        self.errors = dict(errors or {})
        self.lists: list[tuple[str, int, int]] = []
        self.tokens: list[str] = []          # the page token of each list request ("" = from the newest)
        self.listing_ends = False
        self.gets: list[str] = []
        self.own_calls = 0
        self.log_name = f"Gmail reading ({alias})"

    def scan_ids(self, *, label: str, days: int, max_threads: int, page_token: str = "") -> ScanIds:
        self.lists.append((label, days, max_threads))
        self.tokens.append(page_token)
        error = self.errors.pop(f"list:{label}", None)
        if error is not None:
            raise error
        found = []
        for thread_id, data in self.meta.items():
            messages = data.get("messages") or []
            if any(label in (message.get("labelIds") or []) for message in messages):
                newest = max(int(message.get("internalDate") or 0) for message in messages)
                found.append((newest, thread_id, str(data.get("historyId", ""))))
        found.sort(reverse=True)
        if page_token and self.listing_ends:
            return ScanIds(cut=True, next_page=page_token)
        start = int(page_token or 0)
        end = start + max_threads
        cut = len(found) > end
        return ScanIds([(thread_id, history) for _newest, thread_id, history in found[start:end]],
                       cut=cut, next_page=str(end) if cut else "")

    def thread_metadata(self, thread_id: str) -> dict:
        self.gets.append(thread_id)
        error = self.errors.pop(thread_id, None)
        if error is not None:
            raise error
        if thread_id not in self.meta:
            raise MailReadError("Gmail has no such thread", status=404)
        return self.meta[thread_id]

    def own_addresses(self) -> tuple[str, ...]:
        self.own_calls += 1
        error = self.errors.pop("own", None)
        if error is not None:
            raise error
        return self.own

    def confirmed_address(self) -> str:
        return self.confirmed

    def scan_problem(self) -> str:
        return self.problem_word if not self.confirmed else ""

    def identity_key(self) -> str:
        return self.identity


class QuotaScanReader(FakeScanReader):
    """FakeScanReader with gmail.GmailReader.thread_metadata_many and Gmail's quota: a header read beyond ``limit`` in
    any 60 s of ``clock`` (seconds) is refused (429), and a refused one counts too. ``read``: the threads whose headers
    were given, ``refused``: how many reads were not."""

    def __init__(self, *args, clock: Callable[[], float], limit: int = 150, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.clock = clock
        self.limit = limit
        self.asked: list[float] = []
        self.read: list[str] = []
        self.refused = 0

    def _answer(self, thread_id: str):
        now = self.clock()
        self.asked.append(now)
        if sum(1 for at in self.asked if now - at < 60) > self.limit:
            self.refused += 1
            return MailReadError("Gmail is limiting requests right now; try again later", status=429)
        self.read.append(thread_id)
        return self.meta[thread_id]

    def thread_metadata(self, thread_id: str) -> dict:
        answer = self._answer(thread_id)
        if isinstance(answer, MailReadError):
            raise answer
        return answer

    def thread_metadata_many(self, ids):
        return [self._answer(thread_id) for thread_id in ids]


Clock = Callable[[], datetime]


class StagedProcess(FakeProcess):
    """A CLI run whose lines wait at given places: ``stops`` maps a line's position to the Event it waits for (a run "in
    progress" stopped wherever a test wants it: after the say's first words, after the say, before the result)."""

    def __init__(self, lines: Sequence[str], stops: Mapping[int, threading.Event], *,
                 clock: FakeClock | None = None) -> None:
        super().__init__(lines, clock=clock)
        self.stops = dict(stops)
        self.given = 0

    def read_line(self, timeout: float) -> str | None:
        if self.killed:
            return None
        stop = self.stops.get(self.given)
        if stop is not None and not stop.is_set():
            stop.wait(min(timeout, 0.05))
            if not stop.is_set():
                return ""
        self.given += 1
        return super().read_line(timeout)


class GatedProcess(FakeProcess):
    """A CLI run whose lines after the first ``after`` lines wait for ``gate`` (a run "in progress"
    for the UI tests and harnesses; used by the Ask and the web research tests)."""

    def __init__(self, lines: Sequence[str], gate: threading.Event, *, after: int = 1,
                 clock: FakeClock | None = None) -> None:
        super().__init__(lines, clock=clock)
        self.gate = gate
        self.after = after
        self.given = 0

    def read_line(self, timeout: float) -> str | None:
        if self.killed:
            return None
        if self.given >= self.after and not self.gate.is_set():
            self.gate.wait(min(timeout, 0.05))
            if not self.gate.is_set():
                return ""
        self.given += 1
        return super().read_line(timeout)


# --------------------------------------------------------------------------
# Web research streams (invented; example.org / example.net / example.com only)
# --------------------------------------------------------------------------

SESSION = "00000000-0000-4000-8000-00000000b7e5"
RESEARCH_QUESTION = "what time does the Example Museum open on Saturday"
RESEARCH_QUERY = "Example Museum opening hours Saturday"
VISIT_URL = "https://www.example.org/visit"
HOURS_URL = "https://museum.example.net/hours"
RESEARCH_HITS = (("Visit - Example Museum", VISIT_URL), ("Hours and tickets", HOURS_URL),
                 ("Example Museum - Wikipedia", "https://en.example.com/wiki/Example_Museum"))
VISIT_TEXT = ("The Example Museum opens at 10 AM on Saturdays and closes at 6 PM. On the first Friday of the "
              "month it stays open until 9 PM.")
RESEARCH_ANSWER = {
    "answer": "The Example Museum opens at 10 AM on Saturday and closes at 6 PM [1]. On the first Friday of the "
              "month it stays open until 9 PM [2].",
    "sources": [{"title": "Visit - Example Museum", "url": VISIT_URL},
                {"title": "Hours and tickets", "url": HOURS_URL}],
    "suggestions": ["Todo: title=Visit the Example Museum | due=2026-10-10 18:00 | block=2026-10-10 10:00-12:00 | "
                    "acct= | link=" + VISIT_URL],
}


def research_init(**changes: Any) -> dict[str, Any]:
    """The init event of a research run (its own folder; StructuredOutput, WebFetch, WebSearch)."""
    event = {"type": "system", "subtype": "init", "cwd": "C:/Users/example/AppData/Local/briefing-reader/research",
             "session_id": SESSION, "tools": ["StructuredOutput", "WebFetch", "WebSearch"], "mcp_servers": [],
             "model": "claude-sonnet-4-5-20250929", "permissionMode": "dontAsk", "slash_commands": [],
             "apiKeySource": "none", "claude_code_version": "2.1.294", "output_style": "default", "agents": [],
             "skills": [], "plugins": [], "uuid": "33333333-3333-4333-8333-333333333333"}
    event.update(changes)
    return event


def assistant(*blocks: dict[str, Any], parent: str | None = None) -> dict[str, Any]:
    return {"type": "assistant", "session_id": SESSION, "parent_tool_use_id": parent,
            "message": {"id": "msg_research", "type": "message", "role": "assistant",
                        "model": "claude-sonnet-4-5-20250929", "content": list(blocks), "stop_reason": "tool_use",
                        "usage": {"input_tokens": 900, "output_tokens": 60}}}


def search_block(tool_id: str, query: str, **extra: Any) -> dict[str, Any]:
    return {"type": "tool_use", "id": tool_id, "name": "WebSearch", "input": {"query": query, **extra}}


def fetch_block(tool_id: str, url: str, prompt: str = "") -> dict[str, Any]:
    return {"type": "tool_use", "id": tool_id, "name": "WebFetch",
            "input": {"url": url, "prompt": prompt or "What does this page say about the question?"}}


def search_call(tool_id: str, query: str, *, text: str = "", parent: str | None = None, **extra: Any) -> dict:
    """An assistant event with one WebSearch call (``text``: a text block before it)."""
    blocks = ([{"type": "text", "text": text}] if text else []) + [search_block(tool_id, query, **extra)]
    return assistant(*blocks, parent=parent)


def fetch_call(tool_id: str, url: str, prompt: str = "", *, parent: str | None = None) -> dict:
    return assistant(fetch_block(tool_id, url, prompt), parent=parent)


def tool_result(tool_id: str, content: Any, *, structured: Any = None, error: bool = False,
                parent: str | None = None) -> dict[str, Any]:
    """A user event with one tool_result (``structured``: its tool_use_result)."""
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": tool_id, "content": content}
    if error:
        block["is_error"] = True
    event: dict[str, Any] = {"type": "user", "session_id": SESSION, "parent_tool_use_id": parent,
                             "message": {"role": "user", "content": [block]}}
    if structured is not None:
        event["tool_use_result"] = structured
    return event


def search_text(query: str, hits: Sequence[tuple[str, str]], summary: str = "") -> str:
    links = json.dumps([{"title": title, "url": url} for title, url in hits])
    return f'Web search results for query: "{query}"\n\nLinks: {links}\n\n{summary}'


def search_result(tool_id: str, hits: Sequence[tuple[str, str]], text: str = "", *, structured: bool = True,
                  query: str = RESEARCH_QUERY, summary: str = "The museum opens at 10 AM ...",
                  parent: str | None = None) -> dict[str, Any]:
    """WebSearch's result: the text Claude got (with a Links array) and, when ``structured``, the
    tool_use_result with the hits as one result group."""
    content = text or search_text(query, hits, summary)
    details = None
    if structured:
        details = {"query": query, "results": [{"tool_use_id": "srvtoolu_" + tool_id[-4:],
                                                "content": [{"title": title, "url": url} for title, url in hits]},
                                               summary], "durationSeconds": 2.4}
    return tool_result(tool_id, content, structured=details, parent=parent)


def fetch_result(tool_id: str, url: str = VISIT_URL, *, code: int = 200, text: str = VISIT_TEXT, size: int = 48213,
                 structured: bool = True, error: str = "", code_text: str = "OK",
                 parent: str | None = None) -> dict[str, Any]:
    """WebFetch's result: its summary of the page; ``error``: an is_error result with that text."""
    if error:
        return tool_result(tool_id, error, error=True, parent=parent,
                           structured=f"Error: {error}" if structured else None)
    details = {"bytes": size, "code": code, "codeText": code_text, "result": text, "durationMs": 1840,
               "url": url} if structured else None
    return tool_result(tool_id, text, structured=details, parent=parent)


def research_answer(answer: str, sources: Sequence[Mapping[str, str]] = (), suggestions: Sequence[str] = (),
                    **result_changes: Any) -> list[dict[str, Any]]:
    """The StructuredOutput call, its tool_result and the result event carrying structured_output."""
    output = {"answer": answer, "sources": [dict(source) for source in sources], "suggestions": list(suggestions)}
    return research_output(output, **result_changes)


def research_output(output: Any, **result_changes: Any) -> list[dict[str, Any]]:
    """As research_answer, with any structured_output (also a wrong shape)."""
    call = assistant({"type": "tool_use", "id": "toolu_answer", "name": "StructuredOutput", "input": output})
    done = tool_result("toolu_answer", "Structured output provided successfully")
    result = research_result(output, **result_changes)
    return [call, done, result]


def research_result(output: Any = None, **changes: Any) -> dict[str, Any]:
    event: dict[str, Any] = {"type": "result", "subtype": "success", "is_error": False, "duration_ms": 18400,
                             "duration_api_ms": 17100, "num_turns": 4, "result": "", "session_id": SESSION,
                             "total_cost_usd": 0.0456,
                             "usage": {"input_tokens": 21000, "cache_creation_input_tokens": 0,
                                       "cache_read_input_tokens": 9000, "output_tokens": 820,
                                       "service_tier": "standard"},
                             "modelUsage": {}, "permission_denials": [], "uuid": "44444444-4444-4444-8444-444444444444"}
    if output is not None:
        event["structured_output"] = output
    event.update(changes)
    return event


def research_stream(*events: Any, init: Mapping[str, Any] | None = None) -> list[str]:
    """JSON lines: the research init (or ``init``), then every event (an event list is flattened;
    a str is kept as a raw line)."""
    lines = [json.dumps(dict(init) if init is not None else research_init())]
    for item in events:
        for event in (item if isinstance(item, list) else [item]):
            lines.append(event if isinstance(event, str) else json.dumps(event))
    return lines


def success_events() -> list[Any]:
    """The research_success run's events after init (see tests/fixtures/ask/research_success.jsonl)."""
    return [search_call("toolu_s1", RESEARCH_QUERY, text="Let me look that up."),
            search_result("toolu_s1", RESEARCH_HITS),
            fetch_call("toolu_f1", VISIT_URL, "What are the opening hours on Saturday?"),
            fetch_result("toolu_f1"),
            research_answer(**RESEARCH_ANSWER)]
