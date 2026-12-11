"""Go targets for the board's to-do rows (the "Next up" plan, part 1; no Qt, standard library + Jarvis's own modules).

A to-do row on the board gets a one-line ``summary`` and, when Jarvis knows where the task is done, a ``go`` token. The
page never receives a link: ``GoLinks`` holds token -> https link in Python, and the page's "go_item" request names only
the token. Pressing Go resolves it here and opens the link through the public-https-only path (rundown_ui.open_link).

Where a row's link comes from (the first that has one; nothing is guessed, and no mail is matched by its words):

    a Todo card        its own ``link`` (the line's link= field: the source it was proposed with)
    a deadline         its own ``link`` (a calendar event's page, Google's htmlLink), else the link of the briefing item
                       that has exactly the same title (no lead word, case or punctuation aside)
    a Notion to-do     the Notion page itself: https://www.notion.so/<id>. The code stores no link of the mail that made
                       the row and the database has no URL property that it reads, so the page is the target

A follow-up's Gmail thread is ``followup_link`` (the very builder the follow-ups' "Open in Gmail" uses).

The summary is the matching briefing item's ``why`` when the title matches exactly, else a short fact already in hand
(its kind, the source). It adds no Claude run.

Logs: counts and words only, at DEBUG; never a link, a token or a title.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from . import actions, agenda

logger = logging.getLogger(__name__)

TOKEN_PREFIX = "g"
TOKEN_HEX = 20
TOKEN_RE = re.compile(r"%s[0-9a-f]{%d}" % (TOKEN_PREFIX, TOKEN_HEX))   # board.protocol.GO_TOKEN_RE says the same
MAX_LINKS = 600                     # tokens kept (the board shows far fewer rows); the oldest go first
SUMMARY_CAP = 100                   # board.protocol.SUMMARY_CAP
NOTION_PAGE = "https://www.notion.so/{page_id}"
_HEX32 = re.compile(r"[0-9a-f]{32}")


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


@dataclass(frozen=True)
class Target:
    """What a row gets: its Go ``token`` ("" none) and its one-line ``summary`` ("" none)."""

    token: str = ""
    summary: str = ""


def _key(title: Any) -> str:
    """A title as the exact-match rule reads it: lead word ("DUE:"), case and punctuation aside."""
    return " ".join(re.sub(r"[\W_]+", " ", agenda.strip_lead(str(title or "")).casefold()).split())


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

    def __init__(self, links: GoLinks, briefing: Iterable[Any] = ()) -> None:
        self.links = links
        self._items: dict[str, Any] = {}
        for item in briefing or ():
            if getattr(item, "is_day", False) or getattr(item, "is_group", False):
                continue                         # a shared card is not one task
            key = _key(getattr(item, "title", ""))
            if key and key not in self._items:
                self._items[key] = item

    def _match(self, title: Any) -> Any:
        key = _key(title)
        return self._items.get(key) if key else None

    def _why(self, title: Any) -> str:
        item = self._match(title)
        return " ".join(str(getattr(item, "why", "") or "").split()) if item is not None else ""

    def _link_of_match(self, title: Any) -> str:
        item = self._match(title)
        link = getattr(item, "link", None) if item is not None else None
        return link if public_https(link) else ""

    def _target(self, link: str, summary: str) -> Target:
        return Target(self.links.token_for(link), summary)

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

    def notion(self, row: Any) -> Target:
        """A Notion to-do: the Notion page (the code keeps no mail link for it); the summary the briefing's why or its
        kind."""
        title = getattr(row, "title", "")
        kind = " ".join(str(getattr(row, "kind", "") or "").split())
        said = f"{kind} to-do in your Notion list" if kind else "To-do in your Notion list"
        return self._target(notion_page_link(getattr(row, "page_id", "")), self._why(title) or said)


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
    return TodoGo(links, items)


def open_with(link: str, opener: Callable[[str], bool]) -> bool:
    """Open ``link`` through ``opener`` (rundown_ui's open_link: the public-https-only path) once it passes the same check
    here; True when it was opened."""
    if not public_https(link):
        logger.debug("Go: a link that is not a public https site was not opened")
        return False
    return bool(opener(link))


__all__ = ["GoLinks", "MAX_LINKS", "SUMMARY_CAP", "TOKEN_RE", "Target", "TodoGo", "followup_link", "notion_page_link",
           "open_with", "public_https", "todo_go"]
