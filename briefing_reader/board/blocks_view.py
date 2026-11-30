"""The briefing blocks' host (PLAN-blocks part A): ONE locked-down web view on Jarvis's own blocks page, inside the BRIEFING
screen. It starts the same way the board does (snapshot_engine: Chromium's sandbox and safety flags first, a profile off the
record, a request interceptor, the jarvis-board: scheme with the same fixed allowlist plus the blocks page's three files),
and it is only a smaller thing:

    BlocksView(parent, runner=None)
        send(message)        a message of briefing_reader.blocks (msg_*), encoded and run in the page as ``blocks.apply``;
                             queued until the page is ready (a "load" drops what was queued before it, an "amp" the
                             older amp): True when it was taken
        ready                the page is up (again, after its renderer stopped and came back: send the state again)
        actRequested(part, row, act, token)   a button of a block (checked: a part and row that were sent, an act on the
                             list, 8 hex characters of token); fullTextRequested(): the page's "Full text" button
        unavailable(reason)  the page can't start on this PC (no engine, a sandbox turned off, not ready in time, a
                             renderer that keeps stopping): no web view and no renderer are left, and the screen keeps its
                             own lens. ``reason`` is a fixed word
        set_motion(level)    "lively", "calm" or "off" (holo.motion_level)
        set_layout(mode)     "tab" (over the BRIEFING screen, the default) or "hud" (part B: the column over the desktop:
                             blocks fold to a strip as they are read, a Close button); closeRequested(): that Close, or Esc;
                             sizeRequested(px): the page's content height there (the column's window is fitted to it)
        shutdown()           the page, its renderer, profile and channel go now
    ``runner(text)`` (tests): no web engine at all; the view says it is ready at once and every message goes to the runner.

What the page may do is what the board's page may: its own files only (jarvis-board://board/blocks.html as the main frame,
its style, script, fonts and pictures: data: ones), no network, no window, dialog, download, permission, clipboard, context
menu or dev tools. Its channel has one slot, post(kind, payload), and Python checks every post (blocks.check_request).

Logs: counts and reason words only; never a row's words, a payload or an address.
"""

from __future__ import annotations

import json
import logging
import time
from collections import Counter, deque
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from .. import blocks, holo, snapshot_engine, snapshots
from . import scheme
from .view import (CRASHED, LOAD_FAILED, MAX_RESTARTS, NO_READY, NO_SCHEME, POSTS_PER_S, READY_TIMEOUT_MS, START_DELAY_MS,
                   WindowKeysFilter, _alive, _event_loop_running, _page_class, _quietly, _reason_word, _scheme_word)

logger = logging.getLogger(__name__)

QUEUE_CAP = 48
_IDLE, _WAITING, _LOADING, _READY, _FALLBACK, _SHUT = "idle", "waiting", "loading", "ready", "fallback", "shut"
_REFUSALS = (("fileSystemAccessRequested", "reject"), ("desktopMediaRequested", "cancel"),
             ("webAuthUxRequested", "cancel"), ("registerProtocolHandlerRequested", "reject"),
             ("fullScreenRequested", "reject"), ("certificateError", "rejectCertificate"),
             ("selectClientCertificate", "selectNone"))
GROUND = QColor("#000000")


class BlocksBridge(QObject):
    """The one object the page sees on its web channel, as "bridge": one slot, post(kind, payload). Each post is checked
    (blocks.check_request) and handed to ``deliver``; anything else is dropped and counted, as are posts past POSTS_PER_S a
    second. The web channel offers every QObject's public slots, deleteLater among them: a deleteLater the page asks for is
    refused (counted) until release()."""

    def __init__(self, parent: QObject | None = None, *, known: Callable[[], dict[str, int]],
                 deliver: Callable[[blocks.Request], None], counts: Counter[str],
                 clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__(parent)
        self._known = known
        self._deliver = deliver
        self._counts = counts
        self._clock = clock
        self._posts: deque[float] = deque()
        self._may_delete = False

    def release(self) -> None:
        self._may_delete = True

    def event(self, event: Any) -> bool:  # noqa: D102 - Qt override
        from PySide6.QtCore import QEvent

        if event.type() == QEvent.Type.DeferredDelete and not self._may_delete:
            self._counts["refused:delete"] += 1
            return True
        return super().event(event)

    @Slot(str, str)
    def post(self, kind: str, payload: str) -> None:
        """A request of the page: checked, then delivered, or dropped and counted. Never raises."""
        now = self._clock()
        while self._posts and now - self._posts[0] >= 1.0:
            self._posts.popleft()
        if len(self._posts) >= POSTS_PER_S:
            self._counts["dropped:rate"] += 1
            return
        self._posts.append(now)
        try:
            request = blocks.check_request(kind, payload, self._known())
        except blocks.Refused as refused:
            self._counts[f"dropped:{refused.reason}"] += 1
            return
        except Exception as exc:  # noqa: BLE001 - a post never raises into the channel
            self._counts["dropped:error"] += 1
            logger.debug("Blocks: a request was not read (%s)", type(exc).__name__)
            return
        self._counts[f"accepted:{request.kind}"] += 1
        try:
            self._deliver(request)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Blocks: a request was not handled (%s)", type(exc).__name__)


class BlocksView(QWidget):
    """The blocks page in a web view (see the module doc). GUI thread only."""

    ready = Signal()
    actRequested = Signal(str, int, str, str)
    fullTextRequested = Signal()
    closeRequested = Signal()
    sizeRequested = Signal(int)
    unavailable = Signal(str)

    def __init__(self, parent: QWidget | None = None, *, start_delay_ms: int = START_DELAY_MS,
                 ready_timeout_ms: int = READY_TIMEOUT_MS, engine: Callable[[], str] | None = None,
                 scheme_ready: Callable[[], bool] | None = None,
                 runner: Callable[[str], None] | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("blocksView")
        self._engine = engine or snapshot_engine.ensure_engine
        self._scheme_ready = scheme_ready or scheme.scheme_ready
        self._start_delay_ms = max(0, int(start_delay_ms))
        self._ready_timeout_ms = max(1, int(ready_timeout_ms))
        self._runner = runner
        self._phase = _READY if runner is not None else _IDLE
        self._reason = ""
        self._known: dict[str, int] = {}
        self._queue: deque[tuple[str, str]] = deque()      # (kind, text)
        self._motion = holo.motion_level()
        self._layout_mode = blocks.LAYOUT_TAB
        self._counts: Counter[str] = Counter()
        self._blocked: Counter[str] = Counter()
        self._allowed: Counter[str] = Counter()
        self._restarts = 0
        self._load_pending = False
        self._began = 0.0
        self._types: dict[str, Any] = {}
        self._main_world = 0
        self._view: Any = None
        self._page: Any = None
        self._profile: Any = None
        self._channel: Any = None
        self._bridge: BlocksBridge | None = None
        self._interceptor: Any = None
        self._handler: Any = None
        self._proxy: Any = None
        self._keys = WindowKeysFilter(self, self._check_proxy)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self._start_timer = QTimer(self)
        self._start_timer.setSingleShot(True)
        self._start_timer.timeout.connect(self._begin)
        self._ready_timer = QTimer(self)
        self._ready_timer.setSingleShot(True)
        self._ready_timer.timeout.connect(self._on_ready_timeout)
        holo.motion_settings().changed.connect(lambda _reduced: self.set_motion(holo.motion_level()))

    def __repr__(self) -> str:
        return f"BlocksView(phase={self._phase!r}, parts={len(self._known)}, reason={self._reason!r})"

    # ---- public --------------------------------------------------------------------------------------------------

    def start(self) -> None:
        """Start the page START_DELAY_MS later (also on the first show); once."""
        if self._phase == _IDLE:
            self._phase = _WAITING
            self._start_timer.start(self._start_delay_ms)

    def is_ready(self) -> bool:
        return self._phase == _READY

    def is_available(self) -> bool:
        return self._phase not in (_FALLBACK, _SHUT)

    def unavailable_reason(self) -> str:
        return self._reason

    def web_view(self) -> Any:
        return self._view

    def counts(self) -> dict[str, int]:
        return {**self._counts, **{f"blocked:{k}": v for k, v in self._blocked.items()},
                **{f"allowed:{k}": v for k, v in self._allowed.items()}}

    def known_parts(self) -> dict[str, int]:
        return dict(self._known)

    def set_motion(self, level: str) -> bool:
        self._motion = level if level in ("lively", "calm", "off") else "lively"
        return self.send(blocks.msg_motion(self._motion))

    def set_layout(self, mode: str) -> bool:
        self._layout_mode = mode if mode in blocks.LAYOUTS else blocks.LAYOUT_TAB
        return self.send(blocks.msg_layout(self._layout_mode))

    def layout_mode(self) -> str:
        return self._layout_mode

    def send(self, message: dict[str, Any]) -> bool:
        """One message to the page (see the module doc). False when the view can't take any (fallen back or shut)."""
        if self._phase in (_FALLBACK, _SHUT):
            return False
        kind = str(message.get("type", ""))
        try:
            text = blocks.encode(message)
        except Exception as exc:  # noqa: BLE001 - too long or not JSON: not sent
            self._counts["dropped:encode"] += 1
            logger.info("Blocks: a message was not sent (%s)", type(exc).__name__)
            return False
        if kind == "load":
            self._known = {str(part["id"]): len(part.get("rows", ())) for part in message.get("parts", ())}
        if self._phase == _READY:
            self._run(text)
            return True
        if kind == "load":
            self._queue.clear()
        elif kind == "amp":
            self._queue = deque(item for item in self._queue if item[0] != "amp")
        self._queue.append((kind, text))
        while len(self._queue) > QUEUE_CAP:
            self._queue.popleft()
        return True                                # the page starts when it is first shown (showEvent)

    def shutdown(self) -> None:
        """Jarvis closes (also without an event loop): the page, its renderer, profile and channel go now."""
        if self._phase == _SHUT:
            return
        self._phase = _SHUT
        self._start_timer.stop()
        self._ready_timer.stop()
        self._queue.clear()
        self._teardown()
        if self._blocked:
            logger.info("Blocks: closed (requests blocked: %s)",
                        ", ".join(f"{word} {count}" for word, count in sorted(self._blocked.items())))

    # ---- Qt ------------------------------------------------------------------------------------------------------

    def showEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        self.start()

    # ---- starting ------------------------------------------------------------------------------------------------

    def _begin(self) -> None:
        if self._phase != _WAITING:
            return
        if not self._scheme_ready():
            self._fall_back(NO_SCHEME)
            return
        reason = self._engine()
        if reason:
            self._fall_back(reason)
            return
        try:
            self._build()
        except Exception as exc:  # noqa: BLE001 - the engine said yes but the page could not be made
            logger.warning("Blocks: the page could not be set up (%s)", type(exc).__name__)
            self._fall_back(snapshots.R_ENGINE_FAILED)
            return
        self._load()

    def _build(self) -> None:
        """The profile, page, view and channel (the engine is ready): the board's own lockdown, for one page."""
        from PySide6 import QtQuickWidgets  # noqa: F401 - before the view's focus proxy is wrapped (as the board does)
        from PySide6.QtWebChannel import QWebChannel
        from PySide6.QtWebEngineCore import QWebEngineScript, QWebEngineSettings, QWebEngineUrlRequestInfo

        classes = snapshot_engine.engine_classes()
        kinds = QWebEngineUrlRequestInfo.ResourceType
        self._types = {
            "main": frozenset(getattr(kinds, name) for name in ("ResourceTypeMainFrame",
                                                                  "ResourceTypeNavigationPreloadMainFrame")
                              if hasattr(kinds, name)),
            "files": frozenset((kinds.ResourceTypeStylesheet, kinds.ResourceTypeScript, kinds.ResourceTypeFontResource,
                                kinds.ResourceTypeImage)),
            "image": kinds.ResourceTypeImage,
        }
        self._main_world = int(QWebEngineScript.ScriptWorldId.MainWorld.value)
        profile = snapshot_engine.private_profile(None)
        if profile is None:
            raise RuntimeError("the profile is not off the record")
        self._profile = profile
        self._interceptor = classes.Interceptor(self._judge, profile)
        profile.setUrlRequestInterceptor(self._interceptor)
        self._handler = scheme.handler(profile, blocks=True)
        profile.installUrlSchemeHandler(scheme.SCHEME_BYTES, self._handler)
        profile.downloadRequested.connect(lambda download: self._refuse("downloads", download, "cancel"))
        snapshot_engine.apply_web_settings(profile.settings(), local_storage=False)
        profile.settings().setAttribute(QWebEngineSettings.WebAttribute.ShowScrollBars, True)
        view = classes.QWebEngineView(self)
        view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        view.setAcceptDrops(False)
        view.setAccessibleName("Briefing blocks")
        page = _page_class()(profile, view, self._accept_navigation, self._count)
        profile.setParent(page)
        page.setBackgroundColor(GROUND)
        page.setAudioMuted(True)
        self._connect(page)
        channel = QWebChannel(page)
        bridge = BlocksBridge(page, known=lambda: self._known, deliver=self._on_request, counts=self._counts)
        channel.registerObject("bridge", bridge)
        page.setWebChannel(channel, self._main_world)
        view.setPage(page)
        self._view, self._page, self._channel, self._bridge = view, page, channel, bridge
        self._layout.addWidget(view)
        self._keys.view = view
        view.installEventFilter(self._keys)
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._on_focus_changed)

    def _connect(self, page: Any) -> None:
        page.renderProcessTerminated.connect(self._on_renderer_gone)
        page.loadFinished.connect(self._on_loaded)
        if hasattr(page, "permissionRequested"):          # Qt 6.8+
            page.permissionRequested.connect(lambda permission: self._refuse("permissions", permission, "deny"))
        for signal_name, method in _REFUSALS:
            signal = getattr(page, signal_name, None)
            if signal is not None:
                signal.connect(lambda request, name=signal_name, how=method: self._refuse(name, request, how))
        page.authenticationRequired.connect(lambda *_args: self._count("refused:authentication"))
        page.proxyAuthenticationRequired.connect(lambda *_args: self._count("refused:authentication"))
        page.newWindowRequested.connect(lambda _request: self._count("refused:new_window"))

    def _load(self) -> None:
        self._phase = _LOADING
        self._began = time.monotonic()
        self._load_pending = True
        self._ready_timer.start(self._ready_timeout_ms)
        self._page.load(QUrl(scheme.BLOCKS_URL))

    # ---- the page's hooks (GUI thread; never raise) ----------------------------------------------------------------

    def _count(self, name: str) -> None:
        self._counts[name] += 1

    def _refuse(self, name: str, request: Any, method: str) -> None:
        self._counts[f"refused:{name}"] += 1
        _quietly(lambda: getattr(request, method)())

    def _judge(self, info: Any) -> bool:
        """The interceptor: True blocks the request. Allowed: the blocks page itself as the main frame, the board's own
        files and the blocks style and script as a style, script, font or picture, and the page's data: pictures."""
        try:
            url = info.requestUrl()
            word = _scheme_word(url.scheme())
            kind = info.resourceType()
            allowed = False
            if not info.isDownload():
                if word == scheme.SCHEME and url.host() == scheme.HOST:
                    name = scheme.board_file(url, blocks=True)
                    if kind in self._types["main"]:
                        allowed = name == scheme.BLOCKS_PAGE
                    else:
                        allowed = bool(name) and name not in (scheme.PAGE, scheme.BLOCKS_PAGE) \
                            and kind in self._types["files"]
                elif word == "data":
                    allowed = kind == self._types["image"]
            (self._allowed if allowed else self._blocked)[word] += 1
            return not allowed
        except Exception:  # noqa: BLE001 - unsure: blocked
            self._blocked["other"] += 1
            return True

    def _accept_navigation(self, url: QUrl, main_frame: bool) -> bool:
        """Only the blocks page, as the main frame, when this view asked for it: never the page's own navigation."""
        if main_frame and self._load_pending and scheme.board_file(url, blocks=True) == scheme.BLOCKS_PAGE:
            self._load_pending = False
            return True
        self._counts["refused:navigation"] += 1
        return False

    def _on_loaded(self, ok: bool) -> None:
        self._check_proxy()
        if not ok and self._phase == _LOADING and not self._load_pending:
            self._fall_back(LOAD_FAILED)

    def _on_ready_timeout(self) -> None:
        if self._phase == _LOADING:
            self._fall_back(NO_READY)

    def _on_renderer_gone(self, status: Any, _code: Any = 0) -> None:
        if self._phase not in (_LOADING, _READY) or self._page is None:
            return
        self._counts["renderer_stopped"] += 1
        self._restarts += 1
        if self._restarts > MAX_RESTARTS:
            self._fall_back(CRASHED)
            return
        logger.info("Blocks: the page's renderer stopped; loading it again (%d of %d)", self._restarts, MAX_RESTARTS)
        self._phase = _LOADING
        self._ready_timer.stop()
        QTimer.singleShot(0, self, self._reload)

    def _reload(self) -> None:
        if self._phase == _LOADING and self._page is not None and _alive(self._page):
            self._load()

    # ---- the page's requests ---------------------------------------------------------------------------------------

    def _on_request(self, request: blocks.Request) -> None:
        if self._phase in (_FALLBACK, _SHUT):
            return
        if request.kind == "ready":
            self._on_ready()
        elif request.kind == "act":
            self.actRequested.emit(request.part, request.row, request.act, request.token)
        elif request.kind == "full":
            self.fullTextRequested.emit()
        elif request.kind == "close":
            self.closeRequested.emit()
        elif request.kind == "size":
            self.sizeRequested.emit(request.height)

    def _on_ready(self) -> None:
        if self._phase != _LOADING or self._load_pending:
            self._counts["dropped:ready_again"] += 1
            return
        self._ready_timer.stop()
        logger.info("Blocks: page ready in %d ms", int((time.monotonic() - self._began) * 1000))
        self._phase = _READY
        self._run(blocks.encode(blocks.msg_motion(self._motion)))
        if self._layout_mode != blocks.LAYOUT_TAB:
            self._run(blocks.encode(blocks.msg_layout(self._layout_mode)))
        queued = list(self._queue)
        self._queue.clear()
        for _kind, text in queued:
            self._run(text)
        self.ready.emit()

    def _run(self, text: str) -> None:
        """One message into the page, in its main world (where blocks.js and the web channel are)."""
        if self._runner is not None:
            self._runner(text)
            return
        page = self._page
        if page is None:
            return
        try:
            page.runJavaScript(f"blocks.apply({json.dumps(text)});", self._main_world)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Blocks: a message was not delivered (%s)", type(exc).__name__)

    # ---- keys ------------------------------------------------------------------------------------------------------

    def _check_proxy(self) -> None:
        """The view's focus proxy has the key filter (a renderer that restarts brings a new one): the window's keys still
        fire with the focus in the page."""
        view = self._view
        if view is None or not _alive(view):
            return
        try:
            view.installEventFilter(self._keys)
            proxy = view.focusProxy()
            if proxy is not None and proxy is not self._proxy:
                old, self._proxy = self._proxy, proxy
                if _alive(old):
                    old.removeEventFilter(self._keys)
            if proxy is not None:
                proxy.installEventFilter(self._keys)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Blocks: the key filter was not installed (%s)", type(exc).__name__)

    def _on_focus_changed(self, _old: Any, now: Any) -> None:
        view = self._view
        if view is not None and now is not None and _alive(view) and (now is view or view.isAncestorOf(now)):
            self._check_proxy()

    # ---- falling back, tearing down --------------------------------------------------------------------------------

    def _fall_back(self, reason: str) -> None:
        if self._phase in (_FALLBACK, _SHUT):
            return
        word = _reason_word(reason)
        self._phase = _FALLBACK
        self._reason = word
        self._start_timer.stop()
        self._ready_timer.stop()
        self._queue.clear()
        self._teardown()
        logger.info("Blocks: the page can't start on this PC (%s)", word)
        self.unavailable.emit(word)

    def _teardown(self) -> None:
        """No page, renderer, profile or channel is left (deleted now when no event loop runs any more)."""
        view, page, bridge, proxy = self._view, self._page, self._bridge, self._proxy
        self._view = self._page = self._profile = self._channel = self._bridge = None
        self._interceptor = self._handler = self._proxy = None
        self._keys.view = None
        self._load_pending = False
        app = QApplication.instance()
        if app is not None and view is not None:
            _quietly(lambda: app.focusChanged.disconnect(self._on_focus_changed))
        if _alive(proxy):
            _quietly(lambda: proxy.removeEventFilter(self._keys))
        if _alive(bridge):
            bridge.release()
        if _alive(page):
            _quietly(lambda: page.triggerAction(type(page).WebAction.Stop))
        if _alive(view):
            _quietly(lambda: view.removeEventFilter(self._keys))
            self._layout.removeWidget(view)
            view.hide()
            if _event_loop_running():
                view.deleteLater()
            else:
                import shiboken6

                shiboken6.delete(view)


__all__ = ["BlocksBridge", "BlocksView", "GROUND"]
