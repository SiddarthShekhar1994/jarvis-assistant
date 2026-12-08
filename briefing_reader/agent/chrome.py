"""The agent's Chrome: the owner's own browser as one more ``agent.web.Browser`` (the Jarvis Chrome extension, part 2 of
its build: reading pages). No Qt here: it drives a ``chrome_bridge.ChromeBridge`` (or anything with its
``request(op, timeout_s, cancelled, **args)`` and ``notify(op, **args)``).

    ChromeBrowser(bridge)   load (op ``open``, Jarvis's tab 1), script (op ``run``: a named script only), picture (op
                            ``picture``), close (op ``close``, never waits). ``load_file`` is never done here (a task's
                            file stays in Jarvis's own window), ``scheme_ready`` is False and ``other_way`` does nothing.

Every page that opens in Chrome carries the owner's own sign-ins, so a load's ShotResult says ``signed_in=True`` always:
agent.web's session then makes the run's firewall strict before a word of the page is read. The extension's answers are
mapped to the reasons the window's own engine gives (R_SITE_REFUSED with the HTTP status, R_LOAD_FAILED, R_TIMEOUT,
R_TOO_LARGE, R_BLANK), so agent.web's words for a failed load are the same. The extension's link going away is its own
reason (R_CHROME_GONE: "chrome_gone").

The extension can run only functions it ships, by name; so ``script`` takes a ``web.NamedScript`` (read, results, scroll)
and nothing else: any other source is refused here (``None``, and "Chrome: refused (unnamed_script)" in the log), never
sent. Every call waits at most its own ``timeout_s`` (a load: and a few seconds for the extension's own answer) and ends
the moment ``cancelled()`` is true: the bridge's wait is bounded the same way.

Logs hold kinds only: never an address, a title, page text or a secret. No repr holds one either.
"""

from __future__ import annotations

import base64
import binascii
import logging
import time
from collections.abc import Callable
from typing import Any

from .. import snapshots
from ..snapshots import ShotResult
from . import web
from .workspace import TaskFolder

logger = logging.getLogger(__name__)

TAB = 1                           # Jarvis's own number of the one Chrome tab it uses (the extension keeps the map)
LOAD_MARGIN_S = 3.0               # the extension's own answer to an open may take this long past the limit it was given

# The extension's answers' kinds that are more than a failure, and what each stands for.
_LOAD_REASONS = {
    "site_refused": snapshots.R_SITE_REFUSED, "load_failed": snapshots.R_LOAD_FAILED, "timeout": snapshots.R_TIMEOUT,
    "cancelled": snapshots.R_CANCELLED, "gone": snapshots.R_CHROME_GONE,
}
_PICTURE_REASONS = {
    "too_large": snapshots.R_TOO_LARGE, "blank": snapshots.R_BLANK, "cancelled": snapshots.R_CANCELLED,
    "gone": snapshots.R_CHROME_GONE, "timeout": snapshots.R_TIMEOUT,
}


def _status(answer: dict[str, Any]) -> int:
    status = answer.get("status")
    return status if isinstance(status, int) and not isinstance(status, bool) and 0 <= status <= 999 else 0


def _word(kind: str) -> str:
    """A kind from the extension, fit for a log line: one short word, else "refused"."""
    return kind if kind.isidentifier() and len(kind) <= 24 else "refused"


class ChromeBrowser:
    """See the module docs."""

    def __init__(self, bridge: Any, *, tab: int = TAB) -> None:
        self._bridge = bridge
        self._tab = int(tab)

    def __repr__(self) -> str:        # never an address
        return f"ChromeBrowser(tab={self._tab})"

    def load(self, url: str, *, timeout_s: float, cancelled: Callable[[], bool]) -> ShotResult:
        """The address opened in Jarvis's Chrome tab. ``signed_in`` is True whatever the page is."""
        started = time.monotonic()
        wait = max(0.0, float(timeout_s))
        answer = self._bridge.request("open", wait + LOAD_MARGIN_S, cancelled, tab=self._tab, url=url,
                                      timeout_ms=int(wait * 1000))
        took = int((time.monotonic() - started) * 1000)
        kind = str(answer.get("kind", ""))
        if answer.get("ok") is True:
            final = answer.get("final_url")
            return ShotResult(True, final_url=final if isinstance(final, str) else "", took_ms=took,
                              still_loading=answer.get("still_loading") is True, signed_in=True)
        if kind not in _LOAD_REASONS:
            logger.info("Chrome: an open did not work (%s)", _word(kind))
        return ShotResult(False, _LOAD_REASONS.get(kind, snapshots.R_LOAD_FAILED), took_ms=took,
                          http_status=_status(answer) if kind == "site_refused" else 0, signed_in=True)

    def load_file(self, name: str, folder: TaskFolder, *, timeout_s: float,
                  cancelled: Callable[[], bool]) -> ShotResult:
        """A task's own file stays in Jarvis's own window: never shown in Chrome."""
        return ShotResult(False, snapshots.R_LOAD_FAILED)

    def script(self, source: str, *, timeout_s: float, cancelled: Callable[[], bool]) -> Any:
        """The named script's answer (its JSON text). None: no answer. NO_PAGE: no page is open in the tab. A source
        with no name is refused (the extension runs only the functions it ships)."""
        if not isinstance(source, web.NamedScript):
            logger.info("Chrome: refused (unnamed_script)")
            return None
        answer = self._bridge.request("run", max(0.0, float(timeout_s)), cancelled, tab=self._tab, name=source.name,
                                      args=source.args)
        kind = str(answer.get("kind", ""))
        if answer.get("ok") is True:
            value = answer.get("value")
            return value if isinstance(value, str) else None
        if kind in ("no_page", "not_ours"):
            return web.NO_PAGE
        if kind not in ("gone", "timeout", "cancelled"):
            logger.info("Chrome: a script did not run (%s)", _word(kind))
        return None

    def picture(self, max_width: int, max_bytes: int, *, timeout_s: float,
                cancelled: Callable[[], bool]) -> ShotResult:
        """What Jarvis's Chrome tab shows, as a JPEG within the caps (not ok: no page, a minimized window, too big)."""
        answer = self._bridge.request("picture", max(0.0, float(timeout_s)), cancelled, tab=self._tab,
                                      max_width=int(max_width), max_bytes=int(max_bytes))
        if answer.get("ok") is not True:
            return ShotResult(False, _PICTURE_REASONS.get(str(answer.get("kind", "")), snapshots.R_LOAD_FAILED))
        image = answer.get("image")
        try:
            data = base64.b64decode(image, validate=True) if isinstance(image, str) else b""
        except (binascii.Error, ValueError):
            data = b""
        if not data:
            return ShotResult(False, snapshots.R_LOAD_FAILED)
        if len(data) > max(0, int(max_bytes)):
            return ShotResult(False, snapshots.R_TOO_LARGE)
        width, height = answer.get("width"), answer.get("height")
        return ShotResult(True, image=data, image_format="JPG",
                          width=width if isinstance(width, int) and not isinstance(width, bool) else 0,
                          height=height if isinstance(height, int) and not isinstance(height, bool) else 0)

    def scheme_ready(self) -> bool:
        return False

    def other_way(self, host: str, reading: bool) -> None:
        """Nothing: Chrome has no strip to say a page is read another way."""

    def close(self) -> None:
        """The run is over: Jarvis's Chrome tabs and window close. Never waits (the GUI thread calls it)."""
        notify = getattr(self._bridge, "notify", None)
        if callable(notify):
            try:
                notify("close")
            except Exception as exc:  # noqa: BLE001 - the tabs stay until the next run's first open
                logger.info("Chrome: a close was not sent (%s)", type(exc).__name__)


__all__ = ["ChromeBrowser"]
