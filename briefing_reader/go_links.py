"""Go targets for the board's to-do rows (the "Next up" plan, part 1; no Qt, standard library + Jarvis's own modules).

A to-do row on the board gets a one-line ``summary`` and, when Jarvis knows where the task is done, a ``go`` token. The
page never receives a link: ``GoLinks`` holds token -> https link in Python, and the page's "go_item" request names only
the token. Pressing Go resolves it here and opens the link through the public-https-only path (rundown_ui.open_link).

Where a row's link comes from (the first that has one; nothing is guessed, and no mail is matched by its words):

    a Todo card        its own ``link`` (the line's link= field: the source it was proposed with)
    a deadline         its own ``link`` (a calendar event's page, Google's htmlLink), else the link of the briefing item
                       that has exactly the same title (no lead word, case or punctuation aside)
    a Notion to-do     1. the link kept for its page when Jarvis made the row from a card that had one (``NotionLinkStore``:
                          todo_links.json in the data folder, page id -> https link; nothing is written to Notion);
                       2. a Career row with no kept link: a Gmail SEARCH for the title's distinctive words (a list of mail,
                          so it can never open the wrong one);
                       3. the Notion page itself: https://www.notion.so/<id>

A follow-up's Gmail thread is ``followup_link`` (the very builder the follow-ups' "Open in Gmail" uses).

The summary is the matching briefing item's ``why`` when the title matches exactly, else a short fact already in hand
(its kind, the source). It adds no Claude run.

Logs: counts and words only, at DEBUG; never a link, a token or a title.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import actions, agenda, atomic, career

logger = logging.getLogger(__name__)

TOKEN_PREFIX = "g"
TOKEN_HEX = 20
TOKEN_RE = re.compile(r"%s[0-9a-f]{%d}" % (TOKEN_PREFIX, TOKEN_HEX))   # board.protocol.GO_TOKEN_RE says the same
MAX_LINKS = 600                     # tokens kept (the board shows far fewer rows); the oldest go first
SUMMARY_CAP = 100                   # board.protocol.SUMMARY_CAP
NOTION_PAGE = "https://www.notion.so/{page_id}"
_HEX32 = re.compile(r"[0-9a-f]{32}")
LINKS_FILE = "todo_links.json"
LINKS_VERSION = 1
MAX_KEPT = 1000                     # kept links; the oldest go first
SEARCH_WORDS = 6                    # a Gmail search's words at most
GMAIL_SEARCH = "https://mail.google.com/mail/u/{user}/#search/{words}"
# Words that say what kind of step a title is, or only join words: left out of a search (the org and the task's nouns stay).
_KIND_WORDS = frozenset("""a an the and or of to for in on at by with from your my our this that it is be as into
    apply applying application applications complete completing completion submit submitting fill finish send sign
    form forms due deadline reply respond response review check update remind reminder todo task tasks please
    asap today tomorrow tonight monday tuesday wednesday thursday friday saturday sunday""".split())
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'\u2019-]*")
# A title is matched to a briefing item (its why, its link) only when it says something of its own: at least MATCH_WORDS words and
# not only kind words, so "Reply to email" or "Submit assignment" never takes an unrelated item's link.
MATCH_WORDS = 3
_GENERIC_WORDS = _KIND_WORDS | frozenset("""email emails mail mails assignment assignments homework meeting meetings class classes
    event events""".split())


def public_https(link: Any) -> bool:
    """A link the board may ever open: https on a public site (actions.web_link_allowed), nothing else."""
    return isinstance(link, str) and link.startswith("https://") and actions.web_link_allowed(link)


class GoLinks:
    """Token -> link, for the rows the page shows. A token is a hash of its link, so a row built again keeps its token."""

    def __init__(self, limit: int = MAX_LINKS) -> None:
        self._limit = max(1, int(limit))
        self._links: OrderedDict[str, str] = OrderedDict()

    def token_for(self, link: Any) -> str:
        """The token of ``link``, kept; "" when it is not a public https link (no token, so no Go)."""
        if not public_https(link):
            return ""
        token = TOKEN_PREFIX + hashlib.sha256(link.encode("utf-8")).hexdigest()[:TOKEN_HEX]
        self._links[token] = link
        self._links.move_to_end(token)
        while len(self._links) > self._limit:
            self._links.popitem(last=False)
        return token

    def resolve(self, token: Any) -> str:
        """The link kept for ``token``, or "" for a token that is unknown, expired or not a token."""
        if type(token) is not str or not TOKEN_RE.fullmatch(token):
            return ""
        link = self._links.get(token, "")
        return link if public_https(link) else ""      # (checked again: only a public https link ever leaves here)

    def __len__(self) -> int:
        return len(self._links)


def search_words(title: Any) -> list[str]:
    """The distinctive words of a to-do's title for a mail search: lead word ("DUE:") off, kind and joining words
    (apply, complete, submit, form, due ...) dropped, the org and the task's nouns kept in the title's order, each once,
    at most SEARCH_WORDS, punctuation never in them. [] when nothing is left."""
    found: list[str] = []
    seen: set[str] = set()
    for word in _WORD.findall(agenda.strip_lead(str(title or ""))):
        word = word.strip("'\u2019-")
        key = word.casefold()
        if len(key) < 2 or key in _KIND_WORDS or key in seen:
            continue
        seen.add(key)
        found.append(word)
        if len(found) >= SEARCH_WORDS:
            break
    return found


def mail_search_link(words: Iterable[str], user: str = "0") -> str:
    """A Gmail search for ``words`` in the account ``user`` (an index, "0" the browser's first Google account); ""
    when there are no words or the link is not a public https one."""
    kept = [word for word in words if isinstance(word, str) and word]
    user = user if isinstance(user, str) and re.fullmatch(r"[0-9]{1,2}", user) else "0"
    link = GMAIL_SEARCH.format(user=user, words=quote(" ".join(kept), safe="")) if kept else ""
    return link if public_https(link) else ""


class NotionLinkStore:
    """Page id -> the https link of the thing a Notion row Jarvis made is about (todo_links.json in the data folder).

    Written by Jarvis only when it makes a row from a card that has a link; read when the row is built for the board.
    Nothing here ever goes to Notion. A file that is missing, not valid JSON or not of this version is an empty store
    (never an error); only a public https link is kept; the oldest go past MAX_KEPT. Used on the app's thread only."""

    def __init__(self, directory: Path | str) -> None:
        self.path = Path(directory) / LINKS_FILE
        self._links: OrderedDict[str, str] = OrderedDict()
        self._load()

    def get(self, page_id: Any) -> str:
        link = self._links.get(page_id, "") if isinstance(page_id, str) else ""
        return link if public_https(link) else ""

    def remember(self, page_id: Any, link: Any) -> bool:
        """Keep ``link`` for ``page_id`` (32 lowercase hex); False when either is not usable. Saved at once."""
        if not (isinstance(page_id, str) and _HEX32.fullmatch(page_id)) or not public_https(link):
            return False
        self._links[page_id] = link
        self._links.move_to_end(page_id)
        while len(self._links) > MAX_KEPT:
            self._links.popitem(last=False)
        self._save()
        return True

    def __len__(self) -> int:
        return len(self._links)

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return
        except (OSError, UnicodeError, ValueError, RecursionError, MemoryError) as exc:
            logger.warning("Could not read %s (%s); it is ignored", LINKS_FILE, type(exc).__name__)
            return
        links = data.get("links") if isinstance(data, dict) and data.get("version") == LINKS_VERSION else None
        if not isinstance(links, dict):
            logger.warning("%s is not a file of this version; it is ignored", LINKS_FILE)
            return
        for page_id, item in links.items():
            link = item.get("link") if isinstance(item, dict) else None
            if isinstance(page_id, str) and _HEX32.fullmatch(page_id) and public_https(link):
                self._links[page_id] = link

    def _save(self) -> bool:
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        body = {page_id: {"link": link, "at": stamp} for page_id, link in self._links.items()}
        text = json.dumps({"version": LINKS_VERSION, "links": body}, ensure_ascii=True, indent=1) + "\n"
        part: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, part = tempfile.mkstemp(prefix=f"{self.path.name}.", suffix=".tmp", dir=self.path.parent)
            with os.fdopen(fd, "w", encoding="ascii", newline="\n") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            atomic.replace(part, self.path)
            part = None
            return True
        except OSError as exc:
            logger.warning("Could not save %s (%s); it is kept for this run only", LINKS_FILE,
                           exc.strerror or type(exc).__name__)
            return False
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass


@dataclass(frozen=True)
class Target:
    """What a row gets: its Go ``token`` ("" none) and its one-line ``summary`` ("" none)."""

    token: str = ""
    summary: str = ""


def _key(title: Any) -> str:
    """A title as the exact-match rule reads it: lead word ("DUE:"), case and punctuation aside."""
    return " ".join(re.sub(r"[\W_]+", " ", agenda.strip_lead(str(title or "")).casefold()).split())


title_key = _key        # the same rule for the "Next up" list's merge (board.frames.from_todos): exact, never fuzzy

FILLER_TAIL = frozenset({"only"})      # a last word that adds nothing to what a to-do is ("X" and "X only" are one task)


def fold_key(title: Any) -> str:
    """``title_key`` with a trailing filler word (FILLER_TAIL) dropped, so "X" and "X only" read the same. Nothing is dropped
    when that would leave no words. Never fuzzy: every other word has to match."""
    words = _key(title).split()
    if len(words) > 1 and words[-1] in FILLER_TAIL:
        words.pop()
    return " ".join(words)


_NOTION_LINK = re.compile(r"https://(?:www\.)?notion\.so/(?:[^/?#]+/)?(?:[^/?#]*-)?([0-9a-fA-F]{32}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})/?(?:[?#].*)?\Z")


def notion_page_of(link: Any) -> str:
    """The page id (32 lowercase hex) a Notion page link names; "" for any other link."""
    found = _NOTION_LINK.match(link) if isinstance(link, str) else None
    return found.group(1).replace("-", "").lower() if found else ""


def matchable(title: Any) -> bool:
    """A title that may be matched to a briefing item by its exact words: MATCH_WORDS or more words, and at least one that is
    not a kind or joining word (reply, email, submit, assignment, form, apply, complete, homework, task, meeting ...)."""
    words = _key(title).split()
    return len(words) >= MATCH_WORDS and any(word not in _GENERIC_WORDS for word in words)


def followup_link(address: str, thread_id: str) -> str:
    """A follow-up's thread in Gmail, opened as ``address`` (gmail.thread_link: the builder "Open in Gmail" uses); ""
    without a usable thread id."""
    from .gmail import thread_link

    return thread_link(address, thread_id)


def notion_page_link(page_id: Any) -> str:
    """The Notion page of a to-do row (32 lowercase hex), "" for anything else."""
    return NOTION_PAGE.format(page_id=page_id) if isinstance(page_id, str) and _HEX32.fullmatch(page_id) else ""


class TodoGo:
    """The Go target and summary of each kind of to-do row the board builds (board.frames.from_todos' ``go``).

    ``briefing``: the briefing's own items (rundown.RundownItem: title, why, link), when the rundown is made; a row that
    has the same title as one takes its ``why`` and, when it has no link of its own (never a Notion row), its link."""

    def __init__(self, links: GoLinks, briefing: Iterable[Any] = (), kept: NotionLinkStore | None = None,
                 mail_user: str = "0") -> None:
        self.links = links
        self._kept = kept
        self._mail_user = mail_user
        self._items: dict[str, Any] = {}
        for item in briefing or ():
            if getattr(item, "is_day", False) or getattr(item, "is_group", False):
                continue                         # a shared card is not one task
            key = _key(getattr(item, "title", ""))
            if key and matchable(key) and key not in self._items:
                self._items[key] = item

    def _match(self, title: Any) -> Any:
        key = _key(title)
        return self._items.get(key) if key and matchable(key) else None

    def _why(self, title: Any) -> str:
        item = self._match(title)
        return " ".join(str(getattr(item, "why", "") or "").split()) if item is not None else ""

    def _link_of_match(self, title: Any) -> str:
        item = self._match(title)
        link = getattr(item, "link", None) if item is not None else None
        return link if public_https(link) else ""

    def _target(self, link: str, summary: str) -> Target:
        return Target(self.links.token_for(link), summary)

    def card_link(self, action: Any) -> str:
        """The link a Todo card is about: its own, else the briefing item's of exactly the same title; "" when neither."""
        own = getattr(action, "link", "")
        return own if public_https(own) else self._link_of_match(getattr(action, "title", ""))

    def card(self, action: Any) -> Target:
        """A Todo card: its own link, else the briefing item's of the same title."""
        title = getattr(action, "title", "")
        link = getattr(action, "link", "")
        link = link if public_https(link) else self._link_of_match(title)
        source = getattr(action, "source", "")
        said = {actions.SOURCE_BRIEFING: "From the briefing", actions.SOURCE_ASK: "From Ask",
                actions.SOURCE_STANDING: "From a standing agent"}.get(source, "To-do")
        return self._target(link, self._why(title) or said)

    def deadline(self, item: Any) -> Target:
        """A deadline: its own link (a calendar event's page), else the briefing item's of the same title."""
        title = getattr(item, "title", "")
        link = getattr(item, "link", "")
        link = link if public_https(link) else self._link_of_match(title)
        said = "On your calendar" if getattr(item, "origin", "") == agenda.ORIGIN_CALENDAR else "From the briefing"
        return self._target(link, self._why(title) or said)

    def item(self, item: Any) -> Target:
        """A briefing item shown in the "Next up" list (board.frames.NextUpItem): its own link, its why as the summary."""
        return self._target(getattr(item, "link", ""), " ".join(str(getattr(item, "why", "") or "").split())
                            or "From the briefing")

    def notion(self, row: Any) -> Target:
        """A Notion to-do: the link kept when Jarvis made the row from a card with one; else, for a Career row, a Gmail
        search for the title's words (summary "Opens your mail about ..."); else the Notion page. The summary is the
        briefing's why on an exact title match, else the row's kind."""
        title = getattr(row, "title", "")
        page_id = getattr(row, "page_id", "")
        kind = " ".join(str(getattr(row, "kind", "") or "").split())
        said = f"{kind} to-do in your Notion list" if kind else "To-do in your Notion list"
        kept = self._kept.get(page_id) if self._kept is not None else ""
        if kept:
            return self._target(kept, self._why(title) or said)
        if kind.casefold() == career.CAREER_TYPE:
            words = search_words(title)
            link = mail_search_link(words, self._mail_user)
            if link:
                return self._target(link, f"Opens your mail about {' '.join(words[:3])}")
        return self._target(notion_page_link(page_id), self._why(title) or said)


def todo_go(host: Any, links: GoLinks) -> TodoGo:
    """The ``go`` of from_todos for the app ``host``: the briefing's rundown items as shown now (none when the rundown is
    off or not made yet) with the link table ``links``."""
    items: Iterable[Any] = ()
    try:
        controller = getattr(host, "rundown", None)
        made = controller.current(getattr(host, "_briefing", None)) if controller is not None else None
        items = tuple(getattr(made, "items", ()) or ()) if made is not None else ()
    except Exception as exc:  # noqa: BLE001 - no briefing words then: the rows keep their own facts
        logger.debug("Go: the briefing's items were not read (%s)", type(exc).__name__)
    kept = getattr(host, "_tl", None)
    # (mail_user is left at "0": a Gmail search opens in the first Google account of the owner's browser, the accepted default
    # for Google web apps since 2026-12-06)
    return TodoGo(links, items, kept if isinstance(kept, NotionLinkStore) else None)


def open_with(link: str, opener: Callable[[str], bool]) -> bool:
    """Open ``link`` through ``opener`` (rundown_ui's open_link: the public-https-only path) once it passes the same check
    here; True when it was opened."""
    if not public_https(link):
        logger.debug("Go: a link that is not a public https site was not opened")
        return False
    return bool(opener(link))


__all__ = ["GoLinks", "LINKS_FILE", "MAX_KEPT", "MAX_LINKS", "NotionLinkStore", "SEARCH_WORDS", "SUMMARY_CAP", "TOKEN_RE", "Target", "TodoGo", "followup_link", "mail_search_link",
           "notion_page_link", "open_with", "public_https", "matchable", "search_words", "title_key", "todo_go"]
