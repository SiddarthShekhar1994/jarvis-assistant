"""Career to-dos that look done: never nagged, shown as "looks done (mail Dec 3)" with the row's own tick.

Bug hunt 2026-12-08 item 5 (T-B3, L-B11, T-B11): an assessment completed on Dec 3 ("Thank you for completing your
assessment!") stayed a Not started Career row, and the rundown and the board said it was "overdue 5 days". The owner
decided (2026-12-08) that only he marks To-dos Done: nothing here writes to Notion. A row that looks done leaves the
career lists (career.is_action: the rundown, its overdue card, Ask's career lines, the day-before reminders) and the
To-dos frame says "looks done (mail <date>)" on it; his tick there is the one-tap Mark done, as for any row.

A row is checked only when it is a career action (career.is_action) and its title says what to look for; the match is
narrow on purpose (a wrong "looks done" hides a real deadline):

    COMPLETION   "Fabrikam: complete the online assessment": the title has an org ("<Org>: ...") and a task noun
                 (TASK_NOUNS). A mail counts when it came after the row was filed, is not one he sent, names the org in
                 its sender or subject, and its subject says the same task noun AND completion (COMPLETION_RE:
                 "Thank you for completing your assessment!", "Your questionnaire has been submitted").
    REPLY        "Reply to Dana Smith" / "Contoso: reply to Dana (recruiter) ...": a "Re:" mail he SENT after the row was filed
                 whose To or Cc names that person (a word of the name, 3 letters or more; the org alone never counts).

Gmail: read-only, metadata only (gmail.GmailReader.list_messages + message_metadata: headers, never a body). One list
per row per account and at most META_READS header reads; a row found done is never read again, one not found is read
again after RECHECK (career_done.json keeps both, by page id and the title's hash). Logs: counts only.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from email.utils import getaddresses
from pathlib import Path
from typing import Any

from . import atomic, career

logger = logging.getLogger(__name__)

DONE_FILE = "career_done.json"
VERSION = 1
RECHECK = timedelta(hours=6)          # a row not found done is looked at again after this
PASS_EVERY = timedelta(minutes=30)    # the window starts a pass at most this often
LIST_MAX = 5                          # messages listed per row and account
META_READS = 3                        # ... of which at most this many headers are read
KEEP_DAYS = 45
FILED_SLACK = timedelta(days=14)      # a row with no filing time: its due date minus this
KIND_COMPLETION, KIND_REPLY = "completion", "reply"

TASK_NOUNS = ("assessment", "questionnaire", "survey", "form", "test", "task", "application", "challenge",
              "video", "demo", "interview", "profile")
COMPLETION_RE = re.compile(
    r"\b(?:thank(?:s| you) for (?:completing|submitting|finishing|taking)|"
    r"(?:has|have) been (?:completed|submitted|received)|"
    r"you(?:'ve| have) (?:successfully )?(?:completed|submitted|finished)|"
    r"(?:successfully )?(?:completed|submitted|received)\s*[:!.]|"
    r"(?:completion|submission) (?:confirmation|confirmed|received)|confirmation of (?:completion|submission)|"
    r"we(?:'ve| have) received your)", re.IGNORECASE)
_NOUN_RE = re.compile(r"\b(" + "|".join(TASK_NOUNS) + r")s?\b", re.IGNORECASE)
_REPLY_RE = re.compile(r"^\s*(?:reply|respond|write back|get back)\s+to\s+(.+)$", re.IGNORECASE)
_NAME_END_RE = re.compile(r"\s*(?:\(|,|;|\bor\b|\band\b|\babout\b|\bto\b|\bwith\b|\bre\b|\bregarding\b|\bon\b|\bfor\b"
                          r"|-|—|:)", re.IGNORECASE)
_RE_SUBJECT = re.compile(r"^\s*(?:re|aw|sv)\s*(?:\[\d+\])?\s*:", re.IGNORECASE)
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'.&-]*")
_QUERY_WORD_RE = re.compile(r"[^A-Za-z0-9 ]+")
_STOP = frozenset({"the", "and", "inc", "llc", "ltd", "co", "corp", "team", "mr", "ms", "mrs", "dr"})


@dataclass(frozen=True)
class Probe:
    """What to look for for one row (probe_of)."""

    page_id: str
    sig: str                  # the title's hash: a renamed row is looked at again
    kind: str                 # KIND_COMPLETION / KIND_REPLY
    org: tuple[str, ...]      # the org's words (casefolded, 3+ letters), () none
    names: tuple[str, ...]    # a reply's person's words (casefolded, 3+ letters)
    noun: str                 # a completion's task noun
    after: datetime           # the row was filed then (aware, UTC)
    query: str                # Gmail's query (letters, digits and spaces of the title only)

    def __repr__(self) -> str:
        return f"Probe({self.kind})"


def title_sig(title: str) -> str:
    return hashlib.sha256(" ".join(str(title).split()).casefold().encode("utf-8", "surrogatepass")).hexdigest()[:12]


def _words(text: str) -> tuple[str, ...]:
    return tuple(word.casefold().strip("'.&-") for word in _WORD_RE.findall(text)
                 if len(word.strip("'.&-")) >= 3 and word.casefold() not in _STOP)


def _plain(text: str) -> str:
    return " ".join(_QUERY_WORD_RE.sub(" ", text).split())


def filed_at(row: Any) -> datetime | None:
    """When the row was filed (Notion's created time), else its due date minus FILED_SLACK; None without either."""
    created = str(getattr(row, "created", "") or "")
    if created:
        try:
            moment = datetime.fromisoformat(created.replace("Z", "+00:00"))
            return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    due = getattr(row, "due", None)
    if isinstance(due, date):
        return datetime(due.year, due.month, due.day, tzinfo=timezone.utc) - FILED_SLACK
    return None


def probe_of(row: Any) -> Probe | None:
    """What would show this row done, or None (not a career action, or a title that names nothing to look for)."""
    if not career.is_action(row):
        return None
    title = " ".join(str(getattr(row, "title", "") or "").split())
    after = filed_at(row)
    if after is None:
        return None
    org_text, colon, rest = title.partition(":")
    if not colon or len(org_text) > 40:
        org_text, rest = "", title
    org = _words(org_text)
    day = (after - timedelta(days=1)).strftime("%Y/%m/%d")       # Gmail's after: is a day; the time is checked here
    reply = _REPLY_RE.match(rest)
    if reply:
        name_text = _NAME_END_RE.split(reply.group(1), maxsplit=1)[0]
        names = _words(name_text)[:3]
        if not names:
            return None
        terms = " OR ".join(dict.fromkeys(names + org))
        return Probe(str(getattr(row, "page_id", "")), title_sig(title), KIND_REPLY, org, names, "", after,
                     f"in:sent after:{day} ({terms})")
    noun = _NOUN_RE.search(rest)
    if not org or noun is None:
        return None
    return Probe(str(getattr(row, "page_id", "")), title_sig(title), KIND_COMPLETION, org, (),
                 noun.group(1).casefold(), after, f'"{_plain(org_text)}" after:{day} -in:sent')


def _headers(meta: Mapping[str, Any]) -> dict[str, str]:
    payload = meta.get("payload") if isinstance(meta, Mapping) else None
    found: dict[str, str] = {}
    for item in (payload.get("headers") if isinstance(payload, Mapping) else None) or ():
        if isinstance(item, Mapping) and isinstance(item.get("name"), str) and isinstance(item.get("value"), str):
            found.setdefault(item["name"].casefold(), item["value"][:2000])
    return found


def _sent_at(meta: Mapping[str, Any]) -> datetime | None:
    raw = meta.get("internalDate") if isinstance(meta, Mapping) else None
    try:
        return datetime.fromtimestamp(int(raw) / 1000, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _people_words(value: str) -> frozenset[str]:
    words: set[str] = set()
    for name, address in getaddresses([value]):
        words.update(_words(name))
        local, _, domain = address.casefold().partition("@")
        words.update(part for part in re.split(r"[^a-z0-9]+", local) if len(part) >= 3)
        words.update(part for part in re.split(r"[^a-z0-9]+", domain) if len(part) >= 3)
    return frozenset(words)


def matches(meta: Mapping[str, Any], probe: Probe) -> bool:
    """This message shows the row done (see the module docs)."""
    when = _sent_at(meta)
    if when is None or when < probe.after:
        return False
    labels = meta.get("labelIds") if isinstance(meta.get("labelIds"), list) else []
    headers = _headers(meta)
    subject = headers.get("subject", "")
    if probe.kind == KIND_REPLY:
        # A reply he wrote: in his Sent mail, a "Re:" subject, to the person named (never only the org: a booking
        # notice or an e-signature request sent from his account to the org's domain is not a reply).
        if "SENT" not in labels or not _RE_SUBJECT.match(subject):
            return False
        people = _people_words(headers.get("to", "") + ", " + headers.get("cc", ""))
        return bool(people & set(probe.names))
    if "SENT" in labels:
        return False
    if not COMPLETION_RE.search(subject):
        return False
    nouns = {match.casefold() for match in _NOUN_RE.findall(subject)}
    if probe.noun not in nouns:
        return False
    sender = _people_words(headers.get("from", "")) | frozenset(_words(subject))
    return bool(sender & set(probe.org))


def find_done(probe: Probe, readers: Mapping[str, Any]) -> tuple[date | None, int]:
    """The day (local) of the first mail that shows ``probe``'s row done in any reader, or None; and how many Gmail
    requests it took. A reader that fails is skipped (logged as a count by the caller)."""
    calls = 0
    for alias in sorted(readers):
        reader = readers[alias]
        if not callable(getattr(reader, "list_messages", None)) or not callable(getattr(reader, "message_metadata",
                                                                                         None)):
            continue
        try:
            listed, _estimate = reader.list_messages(probe.query, max_results=LIST_MAX)
            calls += 1
            for message_id, _thread in listed[:META_READS]:
                meta = reader.message_metadata(message_id)
                calls += 1
                if matches(meta, probe):
                    when = _sent_at(meta)
                    return (when.astimezone().date() if when is not None else None), calls
        except Exception as exc:  # noqa: BLE001 - this account is skipped this time
            logger.info("Career done check: one account was not read (%s)", type(exc).__name__)
    return None, calls


class DoneStore:
    """career_done.json: ``{"version": 1, "rows": {page_id: {"sig", "checked", "done", "kind"}}}`` - per row the title's
    hash, when it was last looked at, the day of the mail that shows it done ("" not found) and the kind. Thread-safe;
    memory only when ``path`` is None; an unreadable file is empty."""

    def __init__(self, path: Path | None) -> None:
        self.path = Path(path) if path is not None else None
        self._lock = threading.Lock()
        self.rows: dict[str, dict[str, str]] = {}
        self._load()

    def marks(self, rows: Iterable[Any]) -> dict[str, str]:
        """page id -> the mail's day ("YYYY-MM-DD") for the rows (of ``rows``, same title) found done."""
        with self._lock:
            found = {}
            for row in rows:
                entry = self.rows.get(str(getattr(row, "page_id", "")))
                if entry and entry.get("done") and entry.get("sig") == title_sig(str(getattr(row, "title", ""))):
                    found[str(row.page_id)] = entry["done"]
            return found

    def due(self, probe: Probe, now: datetime) -> bool:
        with self._lock:
            entry = self.rows.get(probe.page_id)
        if entry is None or entry.get("sig") != probe.sig:
            return True
        if entry.get("done"):
            return False
        try:
            checked = datetime.fromisoformat(entry.get("checked", ""))
        except ValueError:
            return True
        if checked.tzinfo is None:
            checked = checked.replace(tzinfo=timezone.utc)
        return now - checked >= RECHECK

    def record(self, probe: Probe, done: date | None, now: datetime) -> None:
        with self._lock:
            self.rows[probe.page_id] = {"sig": probe.sig, "checked": now.isoformat(timespec="seconds"),
                                        "done": done.isoformat() if done is not None else "", "kind": probe.kind}
            low = (now - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
            self.rows = {key: entry for key, entry in self.rows.items() if entry.get("checked", "") >= low}
            self._save_locked()

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError, UnicodeError) as exc:
            logger.warning("%s could not be read (%s); it is ignored", DONE_FILE, type(exc).__name__)
            return
        rows = data.get("rows") if isinstance(data, dict) and data.get("version") == VERSION else None
        if isinstance(rows, dict):
            self.rows = {key: {name: value for name, value in entry.items() if isinstance(value, str)}
                         for key, entry in rows.items() if isinstance(key, str) and isinstance(entry, dict)}

    def _save_locked(self) -> None:
        if self.path is None:
            return
        text = json.dumps({"version": VERSION, "rows": self.rows}, ensure_ascii=True, indent=1, sort_keys=True) + "\n"
        part: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, part = tempfile.mkstemp(prefix=f"{self.path.name}.", suffix=".tmp", dir=self.path.parent)
            with os.fdopen(fd, "w", encoding="ascii", newline="\n") as fh:
                fh.write(text)
            atomic.replace(part, self.path)
            part = None
        except OSError as exc:
            logger.warning("Could not save %s (%s)", DONE_FILE, exc.strerror or type(exc).__name__)
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass


def run_pass(rows: Iterable[Any], readers: Mapping[str, Any], store: DoneStore, now: datetime) -> dict[str, str]:
    """Look at every career row that is due a look (DoneStore.due); the marks of all rows found done (new and old)."""
    rows = list(rows)
    looked = found = calls = 0
    for row in rows:
        probe = probe_of(row)
        if probe is None or not probe.page_id or not store.due(probe, now):
            continue
        done, used = find_done(probe, readers)
        looked += 1
        calls += used
        found += 1 if done is not None else 0
        store.record(probe, done, now)
    marks = store.marks(rows)
    if looked:
        logger.info("Career done check: %d row(s) looked at (%d Gmail request(s)), %d newly look done; %d in all",
                    looked, calls, found, len(marks))
    return marks
