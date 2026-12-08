"""The link between Jarvis and his Chrome extension (Qt, GUI thread): a websocket server on this PC alone, the pairing
and the working copy of the extension. Part 1 of the extension build was hello and ping; part 2 adds the page scripts
(scripts.js and the reload when the extension holds old ones) and the requests that read pages (agent.chrome).

``ChromeBridge(data_dir, *, ports=PORTS, clock=time.monotonic, hello_wait_s=5.0, parent=None)``
    A ``QWebSocketServer`` (not secure; there is no network in it) listening on ``127.0.0.1`` only, on the first free
    port of ``PORTS``. ``start()`` -> the port, or 0 when none is free (nothing else runs then). ``shutdown()`` when
    Jarvis closes. It takes one client at a time and only one whose ``Origin`` is exactly
    ``chrome-extension://<EXTENSION_ID>`` (a web page cannot fake that header; the id is fixed by the public ``key`` in
    the extension's manifest.json). The pairing, protocol version 1 (JSON text frames):

    1. the server sends ``{"t":"challenge","v":1,"nonce":"<64 hex>"}``;
    2. the extension answers within ``hello_wait_s`` (5 s) ``{"t":"hello","mac":"<hex HMAC-SHA256(secret, nonce)>",
       "ext":"<its version>","scripts":"<hash or empty>"}``: the secret itself never crosses the socket;
    3. the server answers ``{"t":"ok"}``, or closes with 4401 (a wrong answer, or none in time), 4403 (a wrong
       origin), 4409 (a client is already here) or 4429 (locked out: 3 wrong answers within 60 s lock out every new
       connection for 60 s; a wrong origin never counts, so a web page cannot lock the extension out);
    4. then requests ``{"t":"req","id":<int>,"op":"<op>",...}`` from Jarvis, answers ``{"t":"res","id":<int>,
       "ok":true|false,"kind":"<word>",...}``, and ``{"t":"ping"}`` / ``{"t":"pong"}`` either way. A paired client
       that is silent for ``SILENT_S`` is dropped.

    The hello's ``scripts`` is the hash of the extension's scripts.js. When it is not the one Jarvis expects
    (``scripts_hash``, by default ``agent.web.chrome_scripts_hash()``; empty when the extension has none), the
    pairing is answered ``ok`` and then ``{"t":"req","op":"reload"}`` is sent (the working copy was rewritten when Jarvis
    started, so the extension restarts with the new scripts and says hello again): "Chrome bridge: reloading
    (old_scripts)". That connection is not ``connected`` and takes no request. A second reload within RELOAD_GAP_S of
    the last one is not sent: the client is let go ("Chrome bridge: refused (old_scripts)"), so a working copy that
    cannot be fixed never makes a loop.

    ``connected`` (a bool) and ``connectedChanged(bool)``. ``request(op, timeout_s, cancelled, **args)`` is called from
    any worker thread: it blocks that thread until the answer, the timeout or ``cancelled()``, and returns the answer
    without its ``t`` and ``id`` (``{"ok": ..., "kind": ..., ...}``); ``{"ok": False, "kind": "gone"}`` when no
    extension is paired, or it drops while the request waits, ``"timeout"`` and ``"cancelled"`` otherwise. The socket
    lives on the GUI thread; the call crosses to it by a queued signal (as agent.browser's BrowserClient does).
    ``notify(op, **args)`` is the same from any thread (the GUI thread too) and never waits: the answer is not wanted
    (the run's end closes Jarvis's Chrome tabs so).

``load_secret(data_dir)``
    The pairing secret: 32 random bytes (``secrets.token_bytes``) in ``chrome_bridge.key`` in the data folder, made
    once and reused. The data folder is private to the owner's Windows user already. Never logged, never in a repr,
    never sent over the socket.

``write_working_copy(template_dir, data_dir)``
    The folder the owner loads into Chrome: ``<data_dir>/chrome-extension``, the repo's template plus ``pair.js``
    (``export const SECRET_HEX``, ``export const PORTS``) and ``scripts.js`` (agent.web.chrome_scripts_js(): the page
    scripts the extension runs by name, and their hash). Only files whose bytes differ are written; a file in it that
    is not in the template is removed (but ``pair.js`` and ``scripts.js``).

Logs: ids, kinds and counts only ("Chrome bridge: listening (port n)", "connected", "refused (kind)", "gone"); never
an address, a page, a title, a secret.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
import threading
import time
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from typing import Any

import shiboken6
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtNetwork import QHostAddress
from PySide6.QtWebSockets import QWebSocketProtocol, QWebSocketServer

from .agent import web

logger = logging.getLogger(__name__)

# The extension's id, fixed by the public key in chrome-extension/manifest.json (sha256 of the key's DER bytes, the
# first 32 hex digits, each 0-f written a-p). A test recomputes it from the manifest.
EXTENSION_ID = "bmnnflkdjaphkblcmlildacjgginpmha"
ORIGIN = f"chrome-extension://{EXTENSION_ID}"
PORTS = (47613, 47614, 47615, 47616, 47617)
PROTOCOL = 1

KEY_FILE = "chrome_bridge.key"
SECRET_BYTES = 32
WORKING_FOLDER = "chrome-extension"
PAIR_FILE = "pair.js"
SCRIPTS_FILE = "scripts.js"
TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "chrome-extension"

# Why a connection was closed (the close codes of the protocol).
CLOSE_BAD_MAC, CLOSE_BAD_ORIGIN, CLOSE_BUSY, CLOSE_LOCKED = 4401, 4403, 4409, 4429
HELLO_WAIT_S = 5.0                # the extension answers the challenge within this
BAD_TRIES = 3                     # wrong answers within BAD_WINDOW_S ...
BAD_WINDOW_S = 60.0
LOCKOUT_S = 60.0                  # ... lock out new connections this long
SILENT_S = 70.0                   # a paired client heard from less recently than this is dropped (it pings every 20 s)
WATCH_MS = 10000                  # how often that is checked
UNPAIRED_MAX_BYTES = 64 * 1024    # one message, before pairing
PAIRED_MAX_BYTES = 16 * 1024 * 1024
POLL_S = 0.02                     # a waiting worker looks at cancelled() this often
RELOAD_GAP_S = 30.0               # an extension is asked to reload for old scripts at most this often

# Kinds of an answer that never came from the extension.
K_GONE, K_TIMEOUT, K_CANCELLED, K_BAD_REPLY = "gone", "timeout", "cancelled", "bad_reply"


def load_secret(data_dir: Path | str) -> bytes:
    """The pairing secret, made on the first call and read after (see the module docs)."""
    path = Path(data_dir) / KEY_FILE
    try:
        found = path.read_bytes()
    except OSError:
        found = b""
    if len(found) == SECRET_BYTES:
        return found
    made = secrets.token_bytes(SECRET_BYTES)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(KEY_FILE + ".part")
    partial.write_bytes(made)
    os.replace(partial, path)
    return made


def pair_js(secret: bytes, ports: tuple[int, ...] = PORTS) -> bytes:
    """The text of pair.js: what the extension imports. LF line ends."""
    return (f'export const SECRET_HEX = "{secret.hex()}";\n'
            f"export const PORTS = [{', '.join(str(port) for port in ports)}];\n").encode("ascii")


def scripts_js() -> bytes:
    """The text of scripts.js (the page scripts and their hash). LF line ends."""
    return web.chrome_scripts_js().encode("utf-8")


def _write_if_different(path: Path, data: bytes) -> bool:
    try:
        if path.read_bytes() == data:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return True


def write_working_copy(template_dir: Path | str, data_dir: Path | str, *, ports: tuple[int, ...] = PORTS) -> Path:
    """The extension's working copy in the data folder (see the module docs). Returns its folder."""
    template = Path(template_dir)
    folder = Path(data_dir) / WORKING_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    wanted: set[Path] = set()
    for source in sorted(template.rglob("*")):
        relative = source.relative_to(template)
        if (not source.is_file() or relative in (Path(PAIR_FILE), Path(SCRIPTS_FILE))
                or "__pycache__" in relative.parts):
            continue
        wanted.add(relative)
        _write_if_different(folder / relative, source.read_bytes())
    _write_if_different(folder / PAIR_FILE, pair_js(load_secret(data_dir), ports))
    _write_if_different(folder / SCRIPTS_FILE, scripts_js())
    for found in sorted(folder.rglob("*"), reverse=True):
        relative = found.relative_to(folder)
        if found.is_file() and relative not in wanted and relative not in (Path(PAIR_FILE), Path(SCRIPTS_FILE)):
            found.unlink()
        elif found.is_dir() and not any(found.iterdir()):
            found.rmdir()
    return folder


class _Job:
    """One request waiting for its answer (the worker's thread waits on ``done``)."""

    def __init__(self, op: str, args: dict[str, Any]) -> None:
        self.op = op
        self.args = args
        self.id = 0
        self.value: dict[str, Any] = {"ok": False, "kind": K_GONE}
        self.done = threading.Event()
        self.dropped = False
        self.quiet = False            # notify: no answer is wanted


class _Peer:
    """One connection of the extension, from its handshake to its close."""

    def __init__(self, socket: Any, nonce: str) -> None:
        self.socket = socket
        self.nonce = nonce
        self.paired = False
        self.stale = False            # paired, but holding old page scripts: it is reloading, so it takes no request
        self.closed = False
        self.heard = 0.0
        self.deadline = QTimer()
        self.deadline.setSingleShot(True)


class ChromeBridge(QObject):
    """See the module docs."""

    connectedChanged = Signal(bool)
    _post = Signal(object)
    _drop = Signal(object)

    def __init__(self, data_dir: Path | str, *, ports: tuple[int, ...] = PORTS,
                 clock: Callable[[], float] = time.monotonic, hello_wait_s: float = HELLO_WAIT_S,
                 scripts_hash: str | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._secret = load_secret(data_dir)
        self._scripts_hash = web.chrome_scripts_hash() if scripts_hash is None else str(scripts_hash)
        self._reloaded_at: float | None = None
        self._ports = tuple(ports)
        self._clock = clock
        self._hello_wait_ms = max(1, int(hello_wait_s * 1000))
        self._server: QWebSocketServer | None = None
        self._port = 0
        self._peer: _Peer | None = None
        self._connected = False
        self._bad: list[float] = []
        self._locked_until = 0.0
        self._next_id = 0
        self._waiting: dict[int, _Job] = {}
        self._watch = QTimer(self)
        self._watch.setInterval(WATCH_MS)
        self._watch.timeout.connect(self._check_silence)
        self._post.connect(self._run, Qt.ConnectionType.QueuedConnection)
        self._drop.connect(self._dropped, Qt.ConnectionType.QueuedConnection)

    def __repr__(self) -> str:        # states and counts only: never the secret
        return (f"ChromeBridge(port={self._port}, connected={self._connected}, waiting={len(self._waiting)}, "
                f"locked={self._clock() < self._locked_until})")

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def port(self) -> int:
        return self._port

    # ---- GUI thread -----------------------------------------------------------------------------------------

    def start(self) -> int:
        """Listen on the first free port of ``ports``. Returns it, or 0 when none is free (or already started: the
        port it has)."""
        if self._server is not None:
            return self._port
        server = QWebSocketServer("Jarvis", QWebSocketServer.SslMode.NonSecureMode, self)
        server.setMaxPendingConnections(2)
        for port in self._ports:
            if server.listen(QHostAddress.SpecialAddress.LocalHost, port):
                self._server = server
                self._port = port
                server.newConnection.connect(self._on_new_connection)
                self._watch.start()
                logger.info("Chrome bridge: listening (port %d)", port)
                return port
        server.deleteLater()
        logger.info("Chrome bridge: refused (no_port)")
        return 0

    def shutdown(self) -> None:
        """Jarvis closes: the client is let go, every waiting request fails as gone, the port is freed."""
        self._watch.stop()
        peer, self._peer = self._peer, None
        if peer is not None:
            self._close(peer, QWebSocketProtocol.CloseCode.CloseCodeGoingAway, "")
        self._set_connected(False)
        self._fail_all()
        server, self._server = self._server, None
        if server is not None:
            server.close()
            server.deleteLater()
        self._port = 0

    def _on_new_connection(self) -> None:
        server = self._server
        while server is not None and server.hasPendingConnections():
            socket = server.nextPendingConnection()
            if socket is None:
                return
            self._meet(socket)

    def _meet(self, socket: Any) -> None:
        socket.setMaxAllowedIncomingMessageSize(UNPAIRED_MAX_BYTES)
        if socket.origin() != ORIGIN:
            self._refuse(socket, CLOSE_BAD_ORIGIN, "origin")
        elif self._clock() < self._locked_until:
            self._refuse(socket, CLOSE_LOCKED, "locked")
        elif self._peer is not None:
            self._refuse(socket, CLOSE_BUSY, "busy")
        else:
            peer = _Peer(socket, secrets.token_hex(32))
            self._peer = peer
            peer.deadline.setInterval(self._hello_wait_ms)
            peer.deadline.timeout.connect(lambda: self._late(peer))
            socket.textMessageReceived.connect(lambda text: self._on_text(peer, text))
            socket.binaryMessageReceived.connect(lambda _data: self._on_binary(peer))
            socket.disconnected.connect(lambda: self._on_disconnected(peer))
            peer.deadline.start()
            self._send(peer, {"t": "challenge", "v": PROTOCOL, "nonce": peer.nonce})

    def _refuse(self, socket: Any, code: int, kind: str) -> None:
        logger.info("Chrome bridge: refused (%s)", kind)
        socket.disconnected.connect(socket.deleteLater)     # after its close frame has gone
        socket.close(QWebSocketProtocol.CloseCode(code), kind)

    def _send(self, peer: _Peer, message: dict[str, Any]) -> None:
        if not peer.closed:
            peer.socket.sendTextMessage(json.dumps(message, separators=(",", ":")))

    def _close(self, peer: _Peer, code: Any, reason: str) -> None:
        if peer.closed:
            return
        peer.closed = True
        peer.deadline.stop()
        peer.socket.close(QWebSocketProtocol.CloseCode(code), reason)

    def _bad_try(self, peer: _Peer, kind: str) -> None:
        """A wrong or missing answer: the peer is closed 4401 and counts toward the lockout."""
        logger.info("Chrome bridge: refused (%s)", kind)
        now = self._clock()
        self._bad = [when for when in self._bad if now - when < BAD_WINDOW_S] + [now]
        if len(self._bad) >= BAD_TRIES:
            self._bad = []
            self._locked_until = now + LOCKOUT_S
        self._close(peer, CLOSE_BAD_MAC, kind)
        if self._peer is peer:
            self._peer = None

    def _late(self, peer: _Peer) -> None:
        if not peer.paired and not peer.closed:
            self._bad_try(peer, "late")

    def _on_binary(self, peer: _Peer) -> None:
        if not peer.paired and not peer.closed:
            self._bad_try(peer, "bad_hello")

    def _on_text(self, peer: _Peer, text: str) -> None:
        if peer.closed:
            return
        peer.heard = self._clock()
        try:
            message = json.loads(text)
        except ValueError:
            message = None
        if not isinstance(message, dict) or not isinstance(message.get("t"), str):
            if not peer.paired:
                self._bad_try(peer, "bad_hello")
            return
        if not peer.paired:
            self._on_hello(peer, message)
            return
        kind = message["t"]
        if kind == "ping":
            self._send(peer, {"t": "pong"})
        elif kind == "res":
            self._on_answer(message)

    def _on_hello(self, peer: _Peer, message: dict[str, Any]) -> None:
        mac = message.get("mac")
        if message["t"] != "hello" or not isinstance(mac, str):
            self._bad_try(peer, "bad_hello")
            return
        want = hmac.new(self._secret, peer.nonce.encode("ascii"), sha256).hexdigest()
        if not hmac.compare_digest(want.encode("ascii"), mac.encode("utf-8", "replace")):
            self._bad_try(peer, "mac")
            return
        peer.paired = True
        peer.deadline.stop()
        peer.socket.setMaxAllowedIncomingMessageSize(PAIRED_MAX_BYTES)
        self._bad = []
        self._send(peer, {"t": "ok"})
        scripts = message.get("scripts")
        if scripts != self._scripts_hash:
            self._reload(peer)
            return
        logger.info("Chrome bridge: connected")
        self._set_connected(True)

    def _reload(self, peer: _Peer) -> None:
        """The extension holds old page scripts (or none): it is asked to restart on the working copy, which Jarvis
        rewrote at its own start. Not twice in a row within RELOAD_GAP_S."""
        now = self._clock()
        if self._reloaded_at is not None and now - self._reloaded_at < RELOAD_GAP_S:
            logger.info("Chrome bridge: refused (old_scripts)")
            self._close(peer, QWebSocketProtocol.CloseCode.CloseCodeGoingAway, "old_scripts")
            return
        self._reloaded_at = now
        peer.stale = True
        logger.info("Chrome bridge: reloading (old_scripts)")
        self._send(peer, {"t": "req", "op": "reload"})

    def _on_disconnected(self, peer: _Peer) -> None:
        peer.closed = True
        peer.deadline.stop()
        was_paired = peer.paired
        if self._peer is peer:
            self._peer = None
        if shiboken6.isValid(peer.socket):
            peer.socket.deleteLater()
        if was_paired and not peer.stale:
            logger.info("Chrome bridge: gone")
            self._set_connected(False)
            self._fail_all()

    def _check_silence(self) -> None:
        peer = self._peer
        if peer is not None and peer.paired and self._clock() - peer.heard > SILENT_S:
            self._close(peer, QWebSocketProtocol.CloseCode.CloseCodeGoingAway, "silent")

    def _set_connected(self, value: bool) -> None:
        if value != self._connected:
            self._connected = value
            self.connectedChanged.emit(value)

    def _fail_all(self) -> None:
        waiting, self._waiting = self._waiting, {}
        for job in waiting.values():
            job.value = {"ok": False, "kind": K_GONE}
            job.done.set()

    def _on_answer(self, message: dict[str, Any]) -> None:
        job = self._waiting.pop(message.get("id") if isinstance(message.get("id"), int) else -1, None)
        if job is None:
            return
        if isinstance(message.get("ok"), bool) and isinstance(message.get("kind"), str):
            job.value = {key: value for key, value in message.items() if key not in ("t", "id")}
        else:
            job.value = {"ok": False, "kind": K_BAD_REPLY}
        job.done.set()

    def _run(self, job: _Job) -> None:
        peer = self._peer
        if job.dropped:
            return
        if peer is None or not peer.paired or peer.stale or peer.closed:
            job.done.set()            # its value is already "gone"
            return
        self._next_id += 1
        job.id = self._next_id
        if not job.quiet:
            self._waiting[job.id] = job
        self._send(peer, {"t": "req", "id": job.id, "op": job.op, **job.args})

    def _dropped(self, job: _Job) -> None:
        self._waiting.pop(job.id, None)

    # ---- any thread -----------------------------------------------------------------------------------------

    def request(self, op: str, timeout_s: float, cancelled: Callable[[], bool], **args: Any) -> dict[str, Any]:
        """Ask the extension to do ``op`` and wait here for its answer (see the module docs)."""
        if "t" in args or "id" in args:
            raise ValueError("a request's t and id are the bridge's own")
        if not self._connected:
            return {"ok": False, "kind": K_GONE}
        if cancelled():
            return {"ok": False, "kind": K_CANCELLED}
        job = _Job(str(op), args)
        try:
            self._post.emit(job)
        except RuntimeError:           # the bridge went with the app
            return {"ok": False, "kind": K_GONE}
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        while not job.done.wait(POLL_S):
            if cancelled():
                self._give_up(job)
                return {"ok": False, "kind": K_CANCELLED}
            if time.monotonic() >= deadline:
                self._give_up(job)
                return {"ok": False, "kind": K_TIMEOUT}
        return job.value

    def notify(self, op: str, **args: Any) -> None:
        """Ask the extension to do ``op`` and do not wait: no answer is wanted (a no-op when none is connected)."""
        if "t" in args or "id" in args:
            raise ValueError("a request's t and id are the bridge's own")
        if not self._connected:
            return
        job = _Job(str(op), args)
        job.quiet = True
        try:
            self._post.emit(job)
        except RuntimeError:           # the bridge went with the app
            return

    def _give_up(self, job: _Job) -> None:
        job.dropped = True
        try:
            self._drop.emit(job)
        except RuntimeError:
            pass


__all__ = ["EXTENSION_ID", "ORIGIN", "PORTS", "TEMPLATE_DIR", "ChromeBridge", "load_secret", "scripts_js",
           "write_working_copy"]
