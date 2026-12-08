"""The agent's Chrome: the owner's own browser as one more ``agent.web.Browser`` (the Jarvis Chrome extension, parts 2 and 3
of its build: reading pages, and filling them in). No Qt here: it drives a ``chrome_bridge.ChromeBridge`` (or anything with
its ``request(op, timeout_s, cancelled, **args)`` and ``notify(op, **args)``).

    ChromeBrowser(bridge)   load (op ``open``, Jarvis's tab 1), script (op ``run``: a named read script only), picture (op
                            ``picture``), close (op ``close``, never waits). ``load_file`` is never done here (a task's
                            file stays in Jarvis's own window), ``scheme_ready`` is False and ``other_way`` does nothing.
                            ``tab`` is Jarvis's number of its one Chrome tab.
                            The ``agent.drive.DriveBrowser`` methods (part 3): new_tab, switch_tab, close_tab (ops of the
                            same names), act (op ``act``: a named script, then a navigation it started or the settle time),
                            seal / unseal (ops ``seal``, ``unseal``: the tab's network cut by the extension) and
                            press_approved (op ``press``: only the ``drive_press`` script, with the card's hosts).

Every page that opens in Chrome carries the owner's own sign-ins, so a load's ShotResult says ``signed_in=True`` always:
agent.web's session then makes the run's firewall strict before a word of the page is read. The extension's answers are
mapped to the reasons the window's own engine gives (R_SITE_REFUSED with the HTTP status, R_LOAD_FAILED, R_TIMEOUT,
R_TOO_LARGE, R_BLANK), so agent.web's words for a failed load are the same. The extension's link going away is its own
reason (R_CHROME_GONE: "chrome_gone").

The extension can run only functions it ships, by name; so ``script`` takes a ``web.NamedScript`` (read, results, scroll)
and nothing else: any other source is refused here (``None``, and "Chrome: refused (unnamed_script)" in the log), never
sent. Every call waits at most its own ``timeout_s`` (a load: and a few seconds for the extension's own answer) and ends
the moment ``cancelled()`` is true: the bridge's wait is bounded the same way.

Fail-closed, as the owner's rules for Chrome ask: ``seal`` is True only when the extension answered that the tab's rule is
in ("sealed"), and agent.drive types nothing before that; ``act`` and ``press_approved`` take only a named script, ``act``
never runs ``drive_press`` (a press goes through ``press_approved`` alone, which sends the hosts the owner's card named, at
least one), and a source with no name is refused here and never sent. Closing a tab drops its rules in the extension.

Logs hold kinds only ("Chrome: sealed tab", "Chrome: refused (unnamed_script)"): never an address, a title, page text, a
value or a secret. No repr holds one either.
"""

from __future__ import annotations

import base64
import binascii
import logging
import time
from collections.abc import Callable, Sequence
from typing import Any

from .. import snapshots
from ..snapshots import ShotResult
from . import web
from .drive import CHROME_PREFIX, ActResult
from .workspace import TaskFolder

logger = logging.getLogger(__name__)

TAB = 1                           # Jarvis's own number of the one Chrome tab it uses (the extension keeps the map)
LOAD_MARGIN_S = 3.0               # the extension's own answer to an open may take this long past the limit it was given
ACT_MARGIN_S = 3.0                # ... and to an act or a press, and to a seal
PRESS_SCRIPT = CHROME_PREFIX + "press"
SEAL_S = 8.0                      # a seal (or a tab's close) gets this long at most: it is one rule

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

    @property
    def tab(self) -> int:
        """Jarvis's number of the one Chrome tab this browser uses."""
        return self._tab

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

    # ---- agent.drive's DriveBrowser, over the extension's tab, act, seal and press ops (part 3) ---------------

    def new_tab(self, tab: int, *, timeout_s: float, cancelled: Callable[[], bool]) -> bool:
        """A blank tab in the Jarvis window and group under that number."""
        answer = self._bridge.request("new_tab", max(0.0, float(timeout_s)), cancelled, tab=int(tab))
        return answer.get("ok") is True

    def switch_tab(self, tab: int, *, timeout_s: float, cancelled: Callable[[], bool]) -> bool:
        answer = self._bridge.request("switch_tab", max(0.0, float(timeout_s)), cancelled, tab=int(tab))
        return answer.get("ok") is True

    def close_tab(self, tab: int, *, unseal: bool, timeout_s: float, cancelled: Callable[[], bool]) -> bool:
        """That tab closed; the extension drops its network rules first whatever ``unseal`` says. True once it is gone."""
        answer = self._bridge.request("close_tab", max(0.0, float(timeout_s)), cancelled, tab=int(tab))
        if answer.get("ok") is True:
            logger.info("Chrome: closed tab")
            return True
        return False

    def seal(self, cut: bool, *, timeout_s: float, cancelled: Callable[[], bool]) -> bool:
        """This browser's tab has its network blocked by the extension: True only on the extension's own "sealed"
        (``cut`` is the window's flag: here the block ends every request, so there is nothing more to cut)."""
        answer = self._bridge.request("seal", min(SEAL_S, max(0.0, float(timeout_s))), cancelled, tab=self._tab)
        if answer.get("ok") is True and answer.get("kind") == "sealed":
            logger.info("Chrome: sealed tab")
            return True
        kind = str(answer.get("kind", ""))
        if kind not in ("gone", "cancelled", "timeout"):
            logger.info("Chrome: a seal did not hold (%s)", _word(kind))
        return False

    def unseal(self, *, timeout_s: float, cancelled: Callable[[], bool]) -> bool:
        answer = self._bridge.request("unseal", min(SEAL_S, max(0.0, float(timeout_s))), cancelled, tab=self._tab)
        return answer.get("ok") is True

    def act(self, tab: int, source: str, *, settle_s: float, timeout_s: float,
            cancelled: Callable[[], bool]) -> ActResult:
        """The named script run in that tab; then a navigation it started is waited for, or ``settle_s``. A source with
        no name is refused and a press is never run here (``press_approved`` is the one way to press)."""
        if not isinstance(source, web.NamedScript):
            logger.info("Chrome: refused (unnamed_script)")
            return ActResult(ok=False)
        if source.name == PRESS_SCRIPT:
            logger.info("Chrome: refused (press_not_approved)")
            return ActResult(ok=False)
        wait = max(0.0, float(timeout_s))
        answer = self._bridge.request("act", wait + ACT_MARGIN_S, cancelled, tab=int(tab), name=source.name,
                                      args=source.args, settle_ms=int(max(0.0, float(settle_s)) * 1000),
                                      timeout_ms=int(wait * 1000))
        return self._acted(answer)

    def press_approved(self, tab: int, source: str, hosts: Sequence[str], *, settle_s: float, timeout_s: float,
                       cancelled: Callable[[], bool]) -> ActResult:
        """Only after the owner's click on the Send card: the extension lets ``hosts`` alone through for this tab, runs
        the ``drive_press`` script and waits for the page that follows. A source that is not that script, and no host,
        are refused here and nothing is sent."""
        names = [str(host) for host in hosts if isinstance(host, str) and host]
        if not isinstance(source, web.NamedScript) or source.name != PRESS_SCRIPT:
            logger.info("Chrome: refused (not_a_press)")
            return ActResult(ok=False)
        if not names:
            logger.info("Chrome: refused (no_hosts)")
            return ActResult(ok=False)
        wait = max(0.0, float(timeout_s))
        answer = self._bridge.request("press", wait + ACT_MARGIN_S, cancelled, tab=int(tab), name=source.name,
                                      args=source.args, hosts=names, settle_ms=int(max(0.0, float(settle_s)) * 1000),
                                      timeout_ms=int(wait * 1000))
        if answer.get("ok") is True:
            logger.info("Chrome: approved press done")
        return self._acted(answer)

    @staticmethod
    def _acted(answer: dict[str, Any]) -> ActResult:
        """The extension's answer to an act or a press as agent.drive's ActResult: the script's text, whether the tab went
        to another page, and where it is. No page in the tab: NO_PAGE. Anything else that failed: not ok."""
        kind = str(answer.get("kind", ""))
        if answer.get("ok") is True:
            value = answer.get("value")
            final = answer.get("final_url")
            return ActResult(value if isinstance(value, str) else None, answer.get("navigated") is True,
                             final if isinstance(final, str) else "")
        if kind in ("no_page", "not_ours"):
            return ActResult(web.NO_PAGE)
        if kind not in ("gone", "timeout", "cancelled"):
            logger.info("Chrome: a script did not run (%s)", _word(kind))
        return ActResult(ok=False)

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
