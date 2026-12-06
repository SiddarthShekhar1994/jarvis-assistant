"""The sites the owner let tasks reach without a card (the "less friction" work, part B1; no Qt, standard library + Jarvis's
own modules).

Real use (Nov 29 - Dec 3): the firewall's amber card (agent.firewall) asked about 26 times in 8 tasks, one task 14 times in
four minutes, and the owner answered Allow nearly every time. Most of those cards asked WHERE: an address the run had not
seen, in a run that holds something private. So the card for that case now offers to remember the site:

    Allow this site         this call goes, and so does every later call to the same site for the rest of THIS task
    Always allow this site  the same, and the site is kept in ``agent_sites.json`` for every later task, listed in
                            Approvals > "What I do on my own" ("Open <site> during tasks") with Stop, which takes it out
    Don't                   as before: the call is refused in plain words and never comes back

A card that asks WHAT goes out never offers this and is never skipped by it: words of the private data the run read in the
call's address or question (a hit of the taint set), a number of the owner's own in an address, a search (every search card
is about its words: a hit, an odd or encoded query, an order to the engine), an address or question that reads like encoded
data, a site that was declined, any other call (a PC control). Those keep their one click for one call, as before. So a
remembered site only stands in for "is this address one the run may go to"; whatever the call carries is still checked.

``site_of(host)`` is the site: its registrable name, so sub.example.com and example.com are one, with one more label for
a country's second level (example.co.uk) and for a shared host (someone.github.io): actions.label_host's lists.
``SiteAllowances(directory)`` is the file: {"version": 1, "sites": {site: {"at": ISO time}}}, written whole and atomically
(LF, ascii), at most MAX_SITES. ``[autonomy] web_sites`` (and the master switch) off: ``sites_on(cfg)`` is False, the app
makes no store, every call asks as it did before and nothing saved is read or listed.

Voice and typed words never answer the card (agent.runner): only a click on one of its buttons. Logs: a site's hash and
counts only, never a host.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import threading
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import atomic
from ..actions import _SECOND_LEVELS, _SHARED_HOSTS

logger = logging.getLogger(__name__)

FILE = "agent_sites.json"
VERSION = 1
MAX_SITES = 100
HOST_CAP = 253
MAX_FILE_BYTES = 64 * 1024
_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def sites_on(cfg: Any) -> bool:
    """``[autonomy] web_sites`` and the master switch are both on (a config without the table: on)."""
    table = getattr(cfg, "autonomy", None)
    if table is None:
        return True
    return bool(getattr(table, "enabled", True)) and bool(getattr(table, "web_sites", True))


def site_of(host: Any) -> str:
    """The site a host belongs to ("" for none): "docs.example.com" and "example.com" are "example.com", and
    "www.example.co.uk" is "example.co.uk"; a shared host's own name keeps one more label ("me.github.io")."""
    if not isinstance(host, str):
        return ""
    labels = [label for label in host.strip().casefold().rstrip(".").split(".") if label]
    if len(labels) < 2 or not all(_LABEL_RE.fullmatch(label) for label in labels) or len(".".join(labels)) > HOST_CAP:
        return ""
    keep = 2
    if len(labels) > 2:
        if (len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVELS) or ".".join(labels[-2:]) in _SHARED_HOSTS:
            keep = 3
    return ".".join(labels[-keep:])


def site_hash(site: str) -> str:
    """What a log says of a site."""
    return hashlib.sha1(site.encode("utf-8", "replace")).hexdigest()[:10]


class SiteAllowances:
    """The file above, kept in memory. Thread-safe: a run's endpoint thread asks, the app's thread lists and revokes."""

    def __init__(self, directory: Path | str | None) -> None:
        self.path = Path(directory) / FILE if directory else None
        self._lock = threading.Lock()
        self._sites: dict[str, str] = {}          # site -> ISO time it was allowed
        self._load()

    def __repr__(self) -> str:        # a count only
        return f"SiteAllowances({len(self._sites)} sites)"

    def allowed(self, site: str) -> bool:
        with self._lock:
            return site in self._sites

    def listed(self) -> list[str]:
        """Every site, in the order they were allowed."""
        with self._lock:
            return list(self._sites)

    def add(self, site: str, now: datetime | None = None) -> bool:
        """Allow ``site`` for every later task (saved at once). False for a name that is no site, or when the list is full
        (the call that asked still went, and its task keeps the site)."""
        if not site or site != site_of(site):
            return False
        with self._lock:
            if site in self._sites:
                return True
            if len(self._sites) >= MAX_SITES:
                logger.info("Agent sites: the list is full; not kept")
                return False
            self._sites[site] = (now or datetime.now()).isoformat(timespec="seconds")
            self._save()
        logger.info("Agent sites: a site was allowed always (%s)", site_hash(site))
        return True

    def revoke(self, site: str) -> bool:
        """The owner's Stop: ``site`` asks again from now on (a task already running keeps what it was given)."""
        with self._lock:
            if site not in self._sites:
                return False
            del self._sites[site]
            self._save()
        logger.info("Agent sites: an allowance was stopped (%s)", site_hash(site))
        return True

    # ---- the file ----------------------------------------------------------------------------------

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            if self.path.stat().st_size > MAX_FILE_BYTES:
                logger.warning("%s is too large; it is ignored", FILE)
                return
            text = self.path.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            return
        except (OSError, UnicodeError) as exc:
            logger.warning("Could not read %s (%s); it is ignored", FILE, type(exc).__name__)
            return
        try:
            data = json.loads(text)
        except (ValueError, RecursionError, MemoryError):
            logger.warning("%s is not valid JSON; it is ignored", FILE)
            return
        if not isinstance(data, dict) or data.get("version") != VERSION or not isinstance(data.get("sites"), Mapping):
            logger.warning("%s is not a file of this version; it is ignored", FILE)
            return
        for site, item in data["sites"].items():
            if isinstance(site, str) and site == site_of(site) and isinstance(item, Mapping) \
                    and len(self._sites) < MAX_SITES:
                self._sites[site] = str(item.get("at") or "")[:40]

    def _save(self) -> bool:
        if self.path is None:
            return False
        body = {site: {"at": at} for site, at in self._sites.items()}
        text = json.dumps({"version": VERSION, "sites": body}, ensure_ascii=True, indent=1) + "\n"   # (in the order allowed)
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
            logger.warning("Could not save %s (%s); it is kept for this run only", FILE,
                           exc.strerror or type(exc).__name__)
            return False
        finally:
            if part is not None:
                try:
                    os.unlink(part)
                except OSError:
                    pass


__all__ = ["FILE", "MAX_SITES", "SiteAllowances", "site_hash", "site_of", "sites_on"]
