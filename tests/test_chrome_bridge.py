"""The Jarvis Chrome extension, parts 1 and 2: the bridge (briefing_reader.chrome_bridge), the extension template
(chrome-extension/) with its page scripts (scripts.js) and what it does with a Jarvis tab (read from its source; its
pure functions also run under node when node is on this PC), the Settings line and the config switch.

The server is the real one, on a loopback port picked free for each test; the extension's side is a real QWebSocket
client in the test, with the origin it is given, in a temporary data folder. Nothing touches the owner's data folder
or the network. The extension's own service worker is checked by reading its source (and ``node --check`` in the
check command of the build), not by running Chrome.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QUrl
from PySide6.QtWebSockets import QWebSocket
from PySide6.QtWidgets import QApplication

from briefing_reader import chrome_bridge, site_signins_ui, ui
from briefing_reader.actions import web_link_problem
from briefing_reader.agent import web
from briefing_reader.chrome_bridge import (EXTENSION_ID, ORIGIN, TEMPLATE_DIR, ChromeBridge, load_secret,
                                           write_working_copy)
from briefing_reader.config import load_config
from tests.ui_fakes import fonts

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOGGER = "briefing_reader.chrome_bridge"
_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_chrome_bridge", "-platform", "offscreen"])
    fonts()


def _spin_until(condition: Any, seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        if condition():
            return True
        time.sleep(0.005)
    QCoreApplication.processEvents()
    return bool(condition())


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _code(value: Any) -> int:
    return int(getattr(value, "value", value))


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Extension(QObject):
    """A real websocket client standing in for the extension."""

    def __init__(self, port: int, origin: str = ORIGIN) -> None:
        super().__init__()
        self.port = port
        self.socket = QWebSocket(origin)
        self.messages: list[dict[str, Any]] = []
        self.raw: list[str] = []
        self.closed = False
        self.answers: dict[str, dict[str, Any]] = {}      # op -> the answer's fields (a request is answered at once)
        self.socket.textMessageReceived.connect(self._on_text)
        self.socket.disconnected.connect(self._on_closed)

    def open(self) -> "Extension":
        self.socket.open(QUrl(f"ws://127.0.0.1:{self.port}"))
        return self

    def _on_text(self, text: str) -> None:
        self.raw.append(text)
        message = json.loads(text)
        self.messages.append(message)
        if message.get("t") == "req" and message.get("op") in self.answers:
            self.send({"t": "res", "id": message["id"], **self.answers[message["op"]]})

    def _on_closed(self) -> None:
        self.closed = True

    def send(self, message: dict[str, Any]) -> None:
        self.socket.sendTextMessage(json.dumps(message))

    def code(self) -> int:
        return _code(self.socket.closeCode())

    def challenge(self) -> dict[str, Any] | None:
        _spin_until(lambda: any(m.get("t") == "challenge" for m in self.messages) or self.closed)
        return next((m for m in self.messages if m.get("t") == "challenge"), None)

    def hello(self, secret: bytes, *, mac: str | None = None, scripts: str | None = None) -> None:
        """The answer to the challenge; ``scripts`` is the hash of the extension's scripts.js (Jarvis's own by default)."""
        nonce = self.challenge()["nonce"]
        good = hmac.new(secret, nonce.encode("ascii"), hashlib.sha256).hexdigest()
        self.send({"t": "hello", "mac": good if mac is None else mac, "ext": "0.1.0",
                   "scripts": web.chrome_scripts_hash() if scripts is None else scripts})

    def paired(self) -> bool:
        return any(m.get("t") == "ok" for m in self.messages)

    def wait_closed(self) -> bool:
        return _spin_until(lambda: self.closed)

    def end(self) -> None:
        if not self.closed:
            self.socket.close()
            _spin_until(lambda: self.closed, 2.0)


class BridgeCase(unittest.TestCase):
    hello_wait_s = 5.0

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.port = _free_port()
        self.clock = FakeClock()
        self.bridge = ChromeBridge(self.data, ports=(self.port,), clock=self.clock, hello_wait_s=self.hello_wait_s)
        self.addCleanup(self.bridge.shutdown)
        self.states: list[bool] = []
        self.bridge.connectedChanged.connect(self.states.append)
        self.assertEqual(self.bridge.start(), self.port)
        self.secret = load_secret(self.data)
        self.clients: list[Extension] = []
        self.addCleanup(self._end_clients)

    def _end_clients(self) -> None:
        for client in self.clients:
            client.end()

    def client(self, origin: str = ORIGIN) -> Extension:
        made = Extension(self.port, origin).open()
        self.clients.append(made)
        return made

    def pair(self) -> Extension:
        made = self.client()
        made.hello(self.secret)
        self.assertTrue(_spin_until(lambda: self.bridge.connected))
        return made

    def call(self, op: str, timeout_s: float = 5.0, cancelled: Any = lambda: False, **args: Any) -> dict[str, Any]:
        box: list[dict[str, Any]] = []
        worker = threading.Thread(target=lambda: box.append(self.bridge.request(op, timeout_s, cancelled, **args)))
        worker.start()
        self.assertTrue(_spin_until(lambda: bool(box), timeout_s + 3))
        worker.join(2)
        return box[0]


class TestPairing(BridgeCase):
    def test_right_answer_pairs(self) -> None:
        client = self.client()
        challenge = client.challenge()
        self.assertEqual(challenge["t"], "challenge")
        self.assertEqual(challenge["v"], 1)
        self.assertRegex(challenge["nonce"], r"^[0-9a-f]{64}$")
        client.hello(self.secret)
        self.assertTrue(_spin_until(lambda: self.bridge.connected))
        self.assertTrue(_spin_until(client.paired))
        self.assertEqual(self.states, [True])
        self.assertFalse(client.closed)

    def test_each_connection_gets_its_own_nonce(self) -> None:
        first = self.client()
        nonce = first.challenge()["nonce"]
        first.end()
        self.assertTrue(_spin_until(lambda: self.bridge.port == self.port))
        second = self.client()
        self.assertNotEqual(second.challenge()["nonce"], nonce)

    def test_wrong_answer_is_4401(self) -> None:
        client = self.client()
        client.hello(self.secret, mac="00" * 32)
        self.assertTrue(client.wait_closed())
        self.assertEqual(client.code(), 4401)
        self.assertFalse(self.bridge.connected)
        self.assertEqual(self.states, [])

    def test_a_message_that_is_not_a_hello_is_4401(self) -> None:
        client = self.client()
        client.challenge()
        client.send({"t": "req", "id": 1, "op": "ping"})
        self.assertTrue(client.wait_closed())
        self.assertEqual(client.code(), 4401)

    def test_junk_is_4401(self) -> None:
        client = self.client()
        client.challenge()
        client.socket.sendTextMessage("not json")
        self.assertTrue(client.wait_closed())
        self.assertEqual(client.code(), 4401)

    def test_a_wrong_origin_is_4403(self) -> None:
        for origin in ("https://example.com", "chrome-extension://" + "a" * 32, ""):
            client = self.client(origin)
            self.assertTrue(client.wait_closed(), origin)
            self.assertEqual(client.code(), 4403, origin)
        self.assertFalse(self.bridge.connected)

    def test_a_wrong_origin_never_locks_the_extension_out(self) -> None:
        for _ in range(5):
            self.assertTrue(self.client("https://example.com").wait_closed())
        self.pair()

    def test_a_second_client_while_paired_is_4409(self) -> None:
        first = self.pair()
        second = self.client()
        self.assertTrue(second.wait_closed())
        self.assertEqual(second.code(), 4409)
        self.assertFalse(first.closed)
        self.assertTrue(self.bridge.connected)

    def test_three_bad_tries_in_a_minute_lock_out_for_a_minute(self) -> None:
        for _ in range(3):
            client = self.client()
            client.hello(self.secret, mac="ff" * 32)
            self.assertTrue(client.wait_closed())
            self.assertEqual(client.code(), 4401)
            self.clock.now += 5
        locked = self.client()
        # the door is shut: no challenge is even sent
        self.assertTrue(locked.wait_closed())
        self.assertEqual(locked.code(), 4429)
        self.assertFalse(self.bridge.connected)
        self.clock.now += 50                # 55 s after the third bad try: still shut
        again = self.client()
        self.assertTrue(again.wait_closed())
        self.assertEqual(again.code(), 4429)
        self.clock.now += 10                # 65 s after it: open again
        self.pair()

    def test_bad_tries_older_than_a_minute_do_not_add_up(self) -> None:
        for _ in range(2):
            client = self.client()
            client.hello(self.secret, mac="ff" * 32)
            self.assertTrue(client.wait_closed())
        self.clock.now += 61
        client = self.client()
        client.hello(self.secret, mac="ff" * 32)
        self.assertTrue(client.wait_closed())
        self.assertEqual(client.code(), 4401)
        self.pair()                         # three tries in all, but not within a minute: no lockout

    def test_a_client_that_drops_frees_the_place(self) -> None:
        first = self.pair()
        first.end()
        self.assertTrue(_spin_until(lambda: not self.bridge.connected))
        self.assertEqual(self.states, [True, False])
        self.pair()
        self.assertEqual(self.states, [True, False, True])

    def test_the_secret_never_crosses_the_socket(self) -> None:
        client = self.pair()
        self.call("ping")
        text = " ".join(client.raw)
        self.assertNotIn(self.secret.hex(), text)


class TestLateHello(BridgeCase):
    hello_wait_s = 0.2

    def test_no_answer_in_time_is_4401(self) -> None:
        client = self.client()
        client.challenge()
        self.assertTrue(client.wait_closed())
        self.assertEqual(client.code(), 4401)
        self.assertFalse(self.bridge.connected)

    def test_late_tries_count_toward_the_lockout(self) -> None:
        for _ in range(3):
            client = self.client()
            self.assertTrue(client.wait_closed())
        locked = self.client()
        self.assertTrue(locked.wait_closed())
        self.assertEqual(locked.code(), 4429)


class TestRequests(BridgeCase):
    def test_ping_round_trip(self) -> None:
        client = self.pair()
        client.answers["ping"] = {"ok": True, "kind": "pong"}
        answer = self.call("ping")
        self.assertEqual(answer, {"ok": True, "kind": "pong"})
        sent = [m for m in client.messages if m.get("t") == "req"]
        self.assertEqual(len(sent), 1)
        self.assertEqual((sent[0]["op"], sent[0]["id"]), ("ping", 1))

    def test_arguments_and_ids(self) -> None:
        client = self.pair()
        client.answers["open"] = {"ok": False, "kind": "not_yet", "extra": 3}
        first = self.call("open", tab=2)
        second = self.call("open", tab=3)
        self.assertEqual(first, {"ok": False, "kind": "not_yet", "extra": 3})
        self.assertEqual(second, first)
        sent = [m for m in client.messages if m.get("t") == "req"]
        self.assertEqual([(m["id"], m["tab"]) for m in sent], [(1, 2), (2, 3)])

    def test_ping_frames_are_answered_with_pong(self) -> None:
        client = self.pair()
        client.send({"t": "ping"})
        self.assertTrue(_spin_until(lambda: any(m.get("t") == "pong" for m in client.messages)))

    def test_a_reply_that_is_not_an_answer_is_bad_reply(self) -> None:
        client = self.pair()
        client.answers["ping"] = {"ok": "yes"}
        self.assertEqual(self.call("ping"), {"ok": False, "kind": "bad_reply"})

    def test_not_connected_is_gone_at_once(self) -> None:
        began = time.monotonic()
        self.assertEqual(self.bridge.request("ping", 5.0, lambda: False), {"ok": False, "kind": "gone"})
        self.assertLess(time.monotonic() - began, 1.0)

    def test_a_drop_fails_every_waiting_request_as_gone(self) -> None:
        client = self.pair()
        boxes: list[list[dict[str, Any]]] = []
        for _ in range(2):
            box: list[dict[str, Any]] = []
            boxes.append(box)
            threading.Thread(target=lambda b=box: b.append(self.bridge.request("ping", 10.0, lambda: False))).start()
        self.assertTrue(_spin_until(lambda: len([m for m in client.messages if m.get("t") == "req"]) == 2))
        client.end()
        self.assertTrue(_spin_until(lambda: all(boxes), 5.0))
        self.assertEqual([box[0] for box in boxes], [{"ok": False, "kind": "gone"}] * 2)

    def test_a_timeout(self) -> None:
        self.pair()
        began = time.monotonic()
        self.assertEqual(self.call("ping", timeout_s=0.3), {"ok": False, "kind": "timeout"})
        self.assertLess(time.monotonic() - began, 3.0)
        # the give-up reaches the GUI thread as a queued signal: let it land
        self.assertTrue(_spin_until(lambda: len(self.bridge._waiting) == 0))

    def test_a_late_answer_after_a_timeout_is_ignored(self) -> None:
        client = self.pair()
        self.assertEqual(self.call("ping", timeout_s=0.2), {"ok": False, "kind": "timeout"})
        req = next(m for m in client.messages if m.get("t") == "req")
        client.send({"t": "res", "id": req["id"], "ok": True, "kind": "pong"})
        _spin_until(lambda: False, 0.2)
        self.assertTrue(self.bridge.connected)

    def test_cancel(self) -> None:
        self.pair()
        flag = threading.Event()
        threading.Timer(0.2, flag.set).start()
        self.assertEqual(self.call("ping", timeout_s=10.0, cancelled=flag.is_set), {"ok": False, "kind": "cancelled"})
        self.assertEqual(self.bridge.request("ping", 5.0, lambda: True), {"ok": False, "kind": "cancelled"})

    def test_t_and_id_are_the_bridges_own(self) -> None:
        with self.assertRaises(ValueError):
            self.bridge.request("ping", 1.0, lambda: False, id=7)
        with self.assertRaises(ValueError):
            self.bridge.request("ping", 1.0, lambda: False, t="res")

    def test_shutdown_fails_waiting_requests_and_frees_the_port(self) -> None:
        self.pair()
        box: list[dict[str, Any]] = []
        threading.Thread(target=lambda: box.append(self.bridge.request("ping", 10.0, lambda: False))).start()
        _spin_until(lambda: len(self.bridge._waiting) == 1)
        self.bridge.shutdown()
        self.assertTrue(_spin_until(lambda: bool(box)))
        self.assertEqual(box[0], {"ok": False, "kind": "gone"})
        self.assertFalse(self.bridge.connected)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", self.port))


class TestStart(unittest.TestCase):
    def test_the_first_free_port_wins(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        first, second = _free_port(), _free_port()
        with socket.socket() as blocker:
            blocker.bind(("127.0.0.1", first))
            blocker.listen(1)
            bridge = ChromeBridge(Path(tmp.name), ports=(first, second))
            self.addCleanup(bridge.shutdown)
            self.assertEqual(bridge.start(), second)
            self.assertEqual(bridge.start(), second)      # again: the port it has

    def test_no_free_port_is_0(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        port = _free_port()
        with socket.socket() as blocker:
            blocker.bind(("127.0.0.1", port))
            blocker.listen(1)
            bridge = ChromeBridge(Path(tmp.name), ports=(port,))
            self.addCleanup(bridge.shutdown)
            self.assertEqual(bridge.start(), 0)
            self.assertFalse(bridge.connected)

    def test_it_listens_on_this_pc_alone_and_the_ports_are_the_planned_ones(self) -> None:
        self.assertEqual(chrome_bridge.PORTS, (47613, 47614, 47615, 47616, 47617))
        source = (PROJECT_ROOT / "briefing_reader" / "chrome_bridge.py").read_text(encoding="utf-8")
        self.assertIn("SpecialAddress.LocalHost", source)
        self.assertNotIn("SpecialAddress.Any", source)


class TestSecret(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"          # does not exist yet

    def test_made_once_and_reused(self) -> None:
        first = load_secret(self.data)
        self.assertEqual(len(first), 32)
        path = self.data / "chrome_bridge.key"
        self.assertEqual(path.read_bytes(), first)
        self.assertEqual(load_secret(self.data), first)
        self.assertEqual(path.read_bytes(), first)
        bridge = ChromeBridge(self.data, ports=(_free_port(),))
        self.addCleanup(bridge.shutdown)
        self.assertEqual(path.read_bytes(), first)
        self.assertEqual([p.name for p in self.data.iterdir()], ["chrome_bridge.key"])

    def test_a_damaged_file_is_made_again(self) -> None:
        self.data.mkdir(parents=True)
        (self.data / "chrome_bridge.key").write_bytes(b"short")
        made = load_secret(self.data)
        self.assertEqual(len(made), 32)
        self.assertEqual(load_secret(self.data), made)

    def test_two_folders_two_secrets(self) -> None:
        other = self.data.parent / "other"
        self.assertNotEqual(load_secret(self.data), load_secret(other))

    def test_never_in_a_repr_or_a_log(self) -> None:
        port = _free_port()
        bridge = ChromeBridge(self.data, ports=(port,), clock=FakeClock())
        self.addCleanup(bridge.shutdown)
        secret = load_secret(self.data)
        marks = (secret.hex(), base64.b64encode(secret).decode(), repr(secret))
        with self.assertLogs(LOGGER, logging.DEBUG) as logs:
            bridge.start()
            good = Extension(port).open()
            self.addCleanup(good.end)
            good.hello(secret)
            _spin_until(lambda: bridge.connected)
            nonce = good.challenge()["nonce"]
            box: list[Any] = []
            threading.Thread(target=lambda: box.append(bridge.request("ping", 0.2, lambda: False))).start()
            _spin_until(lambda: bool(box))
            bad = Extension(port).open()
            self.addCleanup(bad.end)
            bad.wait_closed()
            wrong = Extension(port, "https://example.com").open()
            self.addCleanup(wrong.end)
            wrong.wait_closed()
            good.end()
            _spin_until(lambda: not bridge.connected)
            texts = [repr(bridge), str(bridge)]
        shown = "\n".join(logs.output + texts)
        for mark in marks + (nonce,):
            self.assertNotIn(mark, shown)
        words = [record.getMessage() for record in logs.records]
        self.assertEqual(words[0], f"Chrome bridge: listening (port {port})")
        self.assertIn("Chrome bridge: connected", words)
        self.assertIn("Chrome bridge: refused (busy)", words)
        self.assertIn("Chrome bridge: refused (origin)", words)
        self.assertIn("Chrome bridge: gone", words)
        for word in words:
            self.assertTrue(word.startswith("Chrome bridge: "), word)


class TestWorkingCopy(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.template = self.root / "template"
        (self.template / "icons").mkdir(parents=True)
        (self.template / "sw.js").write_bytes(b"// worker\n")
        (self.template / "manifest.json").write_bytes(b"{}\n")
        (self.template / "icons" / "a.png").write_bytes(b"png")
        self.data = self.root / "data"

    def written(self, **patches: Any) -> list[str]:
        """The files write_working_copy writes, as names relative to the working copy."""
        seen: list[str] = []
        real = Path.write_bytes

        def spy(path: Path, data: bytes) -> int:
            seen.append(path.name)
            return real(path, data)

        with mock.patch.object(Path, "write_bytes", spy):
            write_working_copy(self.template, self.data)
        return sorted(seen)

    def test_the_folder_and_pair_js(self) -> None:
        folder = write_working_copy(self.template, self.data)
        self.assertEqual(folder, self.data / "chrome-extension")
        self.assertEqual((folder / "sw.js").read_bytes(), b"// worker\n")
        self.assertEqual((folder / "icons" / "a.png").read_bytes(), b"png")
        secret = load_secret(self.data)
        pair = (folder / "pair.js").read_bytes()
        self.assertEqual(pair, (f'export const SECRET_HEX = "{secret.hex()}";\n'
                                "export const PORTS = [47613, 47614, 47615, 47616, 47617];\n").encode())
        self.assertNotIn(b"\r", pair)

    def test_only_files_that_differ_are_rewritten(self) -> None:
        write_working_copy(self.template, self.data)
        self.assertEqual(self.written(), [])
        (self.template / "sw.js").write_bytes(b"// worker 2\n")
        self.assertEqual(self.written(), ["sw.js"])
        (self.data / "chrome-extension" / "manifest.json").write_bytes(b"changed in the copy")
        self.assertEqual(self.written(), ["manifest.json"])
        (self.data / "chrome-extension" / "pair.js").write_bytes(b"old")
        self.assertEqual(self.written(), ["pair.js"])

    def test_files_not_in_the_template_are_removed_but_pair_js(self) -> None:
        folder = write_working_copy(self.template, self.data)
        (folder / "old.js").write_bytes(b"x")
        (folder / "gone").mkdir()
        (folder / "gone" / "deeper.js").write_bytes(b"x")
        write_working_copy(self.template, self.data)
        names = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())
        self.assertEqual(names, ["icons/a.png", "manifest.json", "pair.js", "scripts.js", "sw.js"])
        self.assertFalse((folder / "gone").exists())

    def test_a_pair_js_in_the_template_is_never_copied(self) -> None:
        (self.template / "pair.js").write_bytes(b"export const SECRET_HEX = 'template';\n")
        folder = write_working_copy(self.template, self.data)
        self.assertNotIn(b"template", (folder / "pair.js").read_bytes())

    def test_the_real_template(self) -> None:
        folder = write_working_copy(TEMPLATE_DIR, self.data)
        for name in ("manifest.json", "sw.js", "README.md", "pair.js", "scripts.js", "icons/grey-16.png",
                     "icons/green-128.png"):
            self.assertTrue((folder / name).is_file(), name)
        self.assertIn(load_secret(self.data).hex().encode(), (folder / "pair.js").read_bytes())
        self.assertEqual((folder / "sw.js").read_bytes(), (TEMPLATE_DIR / "sw.js").read_bytes())


class TestTemplate(unittest.TestCase):
    def manifest(self) -> dict[str, Any]:
        return json.loads((TEMPLATE_DIR / "manifest.json").read_text(encoding="utf-8"))

    def test_the_manifest(self) -> None:
        manifest = self.manifest()
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertEqual(manifest["name"], "Jarvis")
        self.assertEqual(manifest["version"], "0.1.0")
        self.assertEqual(manifest["background"], {"service_worker": "sw.js", "type": "module"})
        self.assertEqual(manifest["action"]["default_title"], "Jarvis")
        self.assertEqual(manifest["permissions"], ["tabs", "tabGroups", "scripting", "webNavigation", "webRequest",
                                                   "declarativeNetRequest", "downloads", "storage", "alarms"])
        self.assertEqual(manifest["host_permissions"], ["<all_urls>"])
        for banned in ("debugger", "cookies", "history", "bookmarks"):
            self.assertNotIn(banned, manifest["permissions"])
            self.assertNotIn(banned, manifest.get("optional_permissions", []))
        for path in list(manifest["action"]["default_icon"].values()) + list(manifest["icons"].values()):
            self.assertTrue((TEMPLATE_DIR / path).is_file(), path)

    def test_the_key_gives_the_extension_id(self) -> None:
        der = base64.b64decode(self.manifest()["key"], validate=True)
        digits = hashlib.sha256(der).hexdigest()[:32]
        made = "".join(chr(ord("a") + int(digit, 16)) for digit in digits)
        self.assertEqual(made, EXTENSION_ID)
        self.assertEqual(ORIGIN, f"chrome-extension://{EXTENSION_ID}")
        self.assertEqual(der[:4], bytes.fromhex("30820122"))     # a 2048-bit RSA SubjectPublicKeyInfo
        self.assertNotIn(b"PRIVATE", der)

    def test_the_template_holds_no_secret(self) -> None:
        self.assertFalse((TEMPLATE_DIR / "pair.js").exists())
        self.assertFalse((TEMPLATE_DIR / "scripts.js").exists())
        ignored = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("chrome-extension/pair.js", ignored)
        self.assertIn("chrome-extension/scripts.js", ignored)
        for path in TEMPLATE_DIR.rglob("*"):
            self.assertNotIn("key", path.suffix.lower(), path.name)
            self.assertNotEqual(path.name, "chrome_bridge.key")

    def test_the_icons_are_pngs(self) -> None:
        for colour in ("grey", "green"):
            for size in (16, 32, 48, 128):
                data = (TEMPLATE_DIR / "icons" / f"{colour}-{size}.png").read_bytes()
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                self.assertEqual(int.from_bytes(data[16:20], "big"), size)

    def test_the_service_worker_runs_no_text_as_code(self) -> None:
        source = (TEMPLATE_DIR / "sw.js").read_text(encoding="utf-8")
        for banned in ("eval(", "new Function", "importScripts", "import(", "innerHTML", "document.write"):
            self.assertNotIn(banned, source)
        self.assertIn('from "./pair.js"', source)
        for op in ("ping", "reload", "open", "close", "run", "picture", "seal", "unseal"):
            self.assertIn(f'"{op}"', source)
        self.assertIn("unknown_op", source)
        self.assertNotIn("not_yet", source)             # seal and unseal are real now
        self.assertIn("Jarvis: connected", source)
        self.assertIn("Jarvis: not connected", source)

    def test_no_file_has_a_carriage_return(self) -> None:
        mine = [PROJECT_ROOT / "briefing_reader" / "chrome_bridge.py", Path(__file__),
                PROJECT_ROOT / "briefing_reader" / "agent" / "chrome.py",
                PROJECT_ROOT / "briefing_reader" / "agent" / "drive.py", PROJECT_ROOT / "briefing_reader" / "agent" / "web.py",
                PROJECT_ROOT / "tests" / "chrome_sw_probe.mjs", PROJECT_ROOT / "tests" / "agent_fakes.py"]
        for path in list(TEMPLATE_DIR.rglob("*")) + mine:
            if path.is_file() and path.suffix != ".png":
                self.assertNotIn(b"\r", path.read_bytes(), path.name)


class TestScriptsFile(BridgeCase):
    """Part 2: scripts.js in the working copy, and the reload when the extension holds old page scripts."""

    def test_scripts_js_is_written_with_the_hash_of_the_python_scripts(self) -> None:
        folder = write_working_copy(TEMPLATE_DIR, self.data)
        text = (folder / "scripts.js").read_text(encoding="utf-8")
        self.assertEqual(text, web.chrome_scripts_js())
        self.assertIn(f'export const SCRIPTS_HASH = "{web.chrome_scripts_hash()}";', text)
        self.assertRegex(web.chrome_scripts_hash(), r"^[0-9a-f]{64}$")
        self.assertTrue(text.startswith("export const SCRIPTS = {"))
        names = ["read", "results", "scroll", "drive_controls", "drive_type", "drive_choose", "drive_click", "drive_press",
                 "drive_form", "drive_scroll"]
        for name in names:
            self.assertIn(f"\n{name}: function (A) {{", text)
        self.assertEqual(sorted(web.chrome_scripts()), sorted(names))
        self.assertTrue(text.isascii())
        self.assertNotIn("\r", text)

    def test_a_new_script_changes_the_hash(self) -> None:
        before = web.chrome_scripts_hash()
        with mock.patch.object(web, "_SCROLL_BODY", web._SCROLL_BODY + "\n"):
            self.assertNotEqual(web.chrome_scripts_hash(), before)
        self.assertEqual(web.chrome_scripts_hash(), before)

    def test_the_right_hash_connects_and_no_reload_is_sent(self) -> None:
        client = self.pair()
        _spin_until(lambda: False, 0.2)
        self.assertEqual([m for m in client.messages if m.get("t") == "req"], [])

    def test_a_stale_hash_gets_a_reload_and_is_not_connected(self) -> None:
        client = self.client()
        with self.assertLogs(LOGGER, "INFO") as logs:
            client.hello(self.secret, scripts="0" * 64)
            self.assertTrue(_spin_until(lambda: any(m.get("op") == "reload" for m in client.messages)))
        self.assertTrue(client.paired())
        reload = next(m for m in client.messages if m.get("op") == "reload")
        self.assertEqual(reload, {"t": "req", "op": "reload"})
        self.assertIn(f"INFO:{LOGGER}:Chrome bridge: reloading (old_scripts)", logs.output)
        self.assertFalse(self.bridge.connected)
        self.assertEqual(self.states, [])
        self.assertEqual(self.bridge.request("ping", 1.0, lambda: False), {"ok": False, "kind": "gone"})

    def test_no_scripts_at_all_gets_a_reload_too(self) -> None:
        client = self.client()
        client.hello(self.secret, scripts="")
        self.assertTrue(_spin_until(lambda: any(m.get("op") == "reload" for m in client.messages)))

    def test_after_the_reload_the_new_hello_connects(self) -> None:
        old = self.client()
        old.hello(self.secret, scripts="1" * 64)
        self.assertTrue(_spin_until(lambda: any(m.get("op") == "reload" for m in old.messages)))
        old.end()
        self.assertTrue(_spin_until(lambda: self.bridge._peer is None))
        self.assertEqual(self.states, [])               # the old one was never connected, so it is not "gone" either
        self.pair()
        self.assertEqual(self.states, [True])

    def test_a_second_reload_so_soon_is_not_sent(self) -> None:
        first = self.client()
        first.hello(self.secret, scripts="2" * 64)
        self.assertTrue(_spin_until(lambda: any(m.get("op") == "reload" for m in first.messages)))
        first.end()
        self.assertTrue(_spin_until(lambda: self.bridge._peer is None))
        second = self.client()
        with self.assertLogs(LOGGER, "INFO") as logs:
            second.hello(self.secret, scripts="2" * 64)
            self.assertTrue(second.wait_closed())
        self.assertIn(f"INFO:{LOGGER}:Chrome bridge: refused (old_scripts)", logs.output)
        self.assertFalse(any(m.get("op") == "reload" for m in second.messages))
        self.clock.now += 31                             # past the gap: it is asked again
        third = self.client()
        third.hello(self.secret, scripts="2" * 64)
        self.assertTrue(_spin_until(lambda: any(m.get("op") == "reload" for m in third.messages)))

    def test_a_stale_hash_is_not_a_bad_try(self) -> None:
        for _ in range(4):
            client = self.client()
            client.hello(self.secret, scripts="3" * 64)
            _spin_until(lambda: False, 0.1)
            client.end()
            self.clock.now += 31
            _spin_until(lambda: self.bridge._peer is None)
        self.pair()

    def test_notify_sends_and_never_waits(self) -> None:
        client = self.pair()
        began = time.monotonic()
        self.bridge.notify("close")
        self.assertLess(time.monotonic() - began, 0.5)
        self.assertTrue(_spin_until(lambda: any(m.get("op") == "close" for m in client.messages)))
        sent = next(m for m in client.messages if m.get("op") == "close")
        self.assertEqual((sent["t"], sent["op"]), ("req", "close"))
        self.assertEqual(self.bridge._waiting, {})
        client.send({"t": "res", "id": sent["id"], "ok": True, "kind": "closed"})      # its answer is let fall
        _spin_until(lambda: False, 0.1)
        self.assertTrue(self.bridge.connected)

    def test_notify_with_no_extension_does_nothing(self) -> None:
        self.bridge.notify("close")
        with self.assertRaises(ValueError):
            self.bridge.notify("close", id=3)


class TestServiceWorkerSource(unittest.TestCase):
    """The service worker, read as text (and checked by node when it is there)."""

    source = (TEMPLATE_DIR / "sw.js").read_text(encoding="utf-8")

    def test_every_tab_query_names_the_jarvis_window(self) -> None:
        calls = re.findall(r"chrome\.tabs\.query\(([^)]*)\)", self.source)
        self.assertTrue(calls)
        for arguments in calls:
            self.assertIn("windowId", arguments)

    def test_it_reaches_a_tab_only_through_the_registry(self) -> None:
        for banned in ("chrome.debugger", "eval(", "new Function", "chrome.cookies", "chrome.history"):
            self.assertNotIn(banned, self.source)
        self.assertNotIn("chrome.tabs.query({})", self.source)
        self.assertNotIn("chrome.tabs.query({ active", self.source)
        self.assertIn("not_ours", self.source)
        self.assertIn('world: "ISOLATED"', self.source)
        self.assertIn("func: SCRIPTS[name]", self.source)
        self.assertIn("focused: false", self.source)
        self.assertIn("GROUP_TITLE", self.source)
        self.assertIn('"Jarvis"', self.source)
        self.assertIn('"blue"', self.source)

    def test_it_says_its_scripts_hash_in_the_hello(self) -> None:
        self.assertIn('from "./scripts.js"', self.source)
        self.assertIn("SCRIPTS_HASH))", self.source)

    def test_it_keeps_itself_connected_by_an_alarm(self) -> None:
        self.assertIn("chrome.alarms.create(ALARM_NAME, { periodInMinutes: ALARM_MINUTES })", self.source)
        self.assertIn("ALARM_MINUTES = 1", self.source)
        # the tab events only wake it: they are given no tab to read
        self.assertIn("chrome.tabs.onActivated.addListener(() => connectLoop())", self.source)
        self.assertIn("chrome.tabs.onCreated.addListener(() => connectLoop())", self.source)

    def test_downloads_from_jarvis_tabs_are_cancelled_and_erased(self) -> None:
        self.assertIn("chrome.downloads.onCreated.addListener(onDownload)", self.source)
        self.assertIn("chrome.downloads.cancel(item.id)", self.source)
        self.assertIn("chrome.downloads.erase({ id: item.id })", self.source)
        self.assertIn("DOWNLOAD_MS = 5000", self.source)

    def test_every_network_rule_it_adds_is_for_one_tab(self) -> None:
        """Part 3: the seal. Rules are made in one place, and the condition they are made with names a tab."""
        self.assertEqual(self.source.count("addRules:"), 1)
        self.assertIn("addRules: [rule]", self.source)
        self.assertIn("const rule = sessionRule(tabId, kind, hosts);", self.source)
        conditions = [found.start() for found in re.finditer(r"const condition = \{", self.source)]
        self.assertEqual(len(conditions), 1)
        self.assertIn("tabIds: [tabId]", self.source[conditions[0]:conditions[0] + 120])
        calls = re.findall(r"updateSessionRules\(\{([^}]*)\}", self.source)
        self.assertTrue(calls)
        for arguments in calls:
            self.assertTrue(arguments.strip().startswith(("removeRuleIds", "removeRuleIds: [rule.id], addRules")), arguments)
        self.assertNotIn("updateDynamicRules", self.source)
        self.assertNotIn("updateEnabledRulesets", self.source)
        self.assertNotIn("regexFilter", self.source)

    def test_the_seal_covers_every_resource_type_and_the_press_lets_hosts_through_above_it(self) -> None:
        self.assertIn("chrome.declarativeNetRequest.ResourceType", self.source)
        for kind in ("main_frame", "websocket", "xmlhttprequest", "sub_frame", "other"):
            self.assertIn(f'"{kind}"', self.source)
        self.assertIn("requestDomains = hosts", self.source)
        self.assertIn('priority: kind === "allow" ? 2 : 1', self.source)
        self.assertIn("block 4 * id + 1", self.source)

    def test_the_new_commands_are_listed_and_the_press_has_one_way_in(self) -> None:
        for op in ("new_tab", "switch_tab", "close_tab", "act", "seal", "unseal", "press"):
            self.assertIn(f'"{op}"', self.source)
        self.assertIn('PRESS_SCRIPT = "drive_press"', self.source)
        self.assertIn('return fail("use_press")', self.source)
        self.assertIn('SEALED_SCRIPTS = ["drive_type", "drive_choose"]', self.source)
        self.assertIn('fail("not_sealed")', self.source)
        self.assertIn("READ_SCRIPTS.includes(name)", self.source)
        self.assertIn("chrome.runtime.reload()", self.source)


@unittest.skipUnless(shutil.which("node"), "node is not on this PC")
class TestUnderNode(unittest.TestCase):
    """The extension's files parse, and its address rule agrees with Jarvis's own (actions.web_link_problem)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.data = Path(cls.tmp.name)
        cls.folder = write_working_copy(TEMPLATE_DIR, cls.data)
        (cls.folder / "package.json").write_text('{"type": "module"}\n', encoding="utf-8")
        (cls.folder / "probe.mjs").write_text(
            'import { urlProblem } from "./sw.js";\n'
            'import { SCRIPTS, SCRIPTS_HASH } from "./scripts.js";\n'
            "const urls = JSON.parse(process.argv[2]);\n"
            "console.log(JSON.stringify({problems: urls.map((u) => urlProblem(u)), "
            "names: Object.keys(SCRIPTS), kinds: Object.values(SCRIPTS).map((f) => typeof f), "
            "hash: SCRIPTS_HASH}));\n", encoding="utf-8")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def node(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["node", *args], capture_output=True, text=True, timeout=60, check=False,
                              cwd=self.folder)

    def test_the_service_worker_and_the_scripts_parse(self) -> None:
        for name in ("sw.js", "scripts.js"):
            done = self.node("--check", name)
            self.assertEqual(done.returncode, 0, done.stderr)

    URLS = [
        "https://www.bbc.com/news", "https://example.com:443/x", "https://example.com:8443/", "http://example.com",
        "https://user:pw@example.com/", "https://localhost/", "https://foo.local/", "https://a.internal/",
        "https://127.0.0.1/", "https://10.0.0.1/", "https://169.254.169.254/", "https://[::1]/",
        "https://192.168.1.1.nip.io/", "https://10.0.0.1.example.net/", "https://127-0-0-1.example.net/",
        "https://example.com/a/../b", "https://example.com/a/%2e%2e/b", "https://EXAMPLE.com./x",
        "https://m\u00fcnchen.de/", "https://xn--mnchen-3ya.de/", "https://example/", "https://example.c0m/",
        "https://exa mple.com/", "https://example.com/<x>", "https://example.com/a|b", "https://fritz.box/",
        "https://sub.routerlogin.net/", "https://a.b.com/?q=1#f", "https://example.com:/x", "https://2130706433/",
        "https://example.com/\u200bx", "https://1.2.3.4.example.net/", "https://example.com\\evil.com/",
        "https://172.16.0.1/", "https://100.64.0.1/", "https://printer.corp/", "https://x.home.arpa/",
        "file:///c:/windows/win.ini", "chrome://settings", "javascript:alert(1)", "about:blank", "", "https://",
    ]

    def test_the_extension_and_jarvis_agree_on_which_addresses_open(self) -> None:
        import json

        done = self.node("probe.mjs", json.dumps(self.URLS))
        self.assertEqual(done.returncode, 0, done.stderr)
        found = json.loads(done.stdout)
        for url, problem in zip(self.URLS, found["problems"]):
            self.assertEqual(problem == "", web_link_problem(url) == "", (url, problem))
        self.assertEqual(found["names"], list(web.chrome_scripts()))
        self.assertEqual(found["kinds"], ["function"] * len(web.chrome_scripts()))
        self.assertEqual(found["hash"], web.chrome_scripts_hash())


@unittest.skipUnless(shutil.which("node"), "node is not on this PC")
class TestServiceWorkerUnderNode(unittest.TestCase):
    """Part 3: the service worker's own logic (the seal's rules, acts and presses) run under node against a fake chrome
    (tests/chrome_sw_probe.mjs): no browser, no network. The rules are read back from the fake's session-rule store."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.folder = write_working_copy(TEMPLATE_DIR, Path(cls.tmp.name))
        (cls.folder / "package.json").write_text('{"type": "module"}\n', encoding="utf-8")
        shutil.copy(PROJECT_ROOT / "tests" / "chrome_sw_probe.mjs", cls.folder / "probe.mjs")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def probe(self, scenario: str, start: Any = None) -> dict[str, Any]:
        args = ["node", "probe.mjs", scenario] + ([json.dumps(start)] if start is not None else [])
        done = subprocess.run(args, capture_output=True, text=True, timeout=60, check=False, cwd=self.folder)
        self.assertEqual(done.returncode, 0, done.stderr)
        found = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertNotIn("crashed", found, found.get("crashed"))
        return found

    def kinds(self, found: dict[str, Any], *names: str) -> list[tuple[str, bool, str]]:
        return [(name, ok, kind) for event, name, ok, kind in (e for e in found["events"] if e[0] == "answer")
                if not names or name in names]

    def test_a_seal_is_acknowledged_with_its_rule_in_place_before_anything_is_typed(self) -> None:
        found = self.probe("seal_order")
        self.assertEqual(found["early"]["kind"], "not_sealed")        # no seal yet: nothing typed
        self.assertEqual(found["sealed"]["kind"], "sealed")
        (rule,) = found["standing"]
        tab_id = rule["tabIds"][0]
        self.assertEqual((rule["id"], rule["type"], rule["priority"], rule["tabIds"]), (4 * tab_id + 1, "block", 1, [tab_id]))
        for kind in ("main_frame", "sub_frame", "xmlhttprequest", "websocket", "image", "script", "other"):
            self.assertIn(kind, rule["types"])
        self.assertIsNone(rule["domains"])
        self.assertEqual(found["typed"]["kind"], "ran")
        scripts = [event for event in found["events"] if event[0] == "script"]
        self.assertEqual([(event[1], event[3]) for event in scripts], [("drive_type", [rule["id"]])])   # the rule was up
        order = [event[0] if event[0] != "answer" else event[1] for event in found["events"]]
        self.assertLess(order.index("rules"), order.index("script"))

    def test_a_seal_that_cannot_be_made_is_not_ok_and_nothing_is_typed_after_it(self) -> None:
        found = self.probe("seal_fails")
        self.assertEqual((found["sealed"]["ok"], found["sealed"]["kind"]), (False, "seal_failed"))
        self.assertEqual(found["standing"], [])
        self.assertEqual((found["typed"]["ok"], found["typed"]["kind"]), (False, "not_sealed"))
        self.assertEqual([event for event in found["events"] if event[0] == "script"], [])

    def test_only_jarvis_tabs_can_be_sealed_or_acted_on(self) -> None:
        found = self.probe("not_ours")
        self.assertEqual((found["sealed"]["kind"], found["acted"]["kind"]), ("not_ours", "not_ours"))
        self.assertEqual(found["standing"], [])

    def test_a_press_runs_only_through_press_and_run_never_runs_a_typing_script(self) -> None:
        found = self.probe("script_gates")
        self.assertEqual(found["press"]["kind"], "use_press")           # act refuses drive_press
        self.assertEqual(found["runType"]["kind"], "unknown_script")    # run: the read scripts only
        self.assertEqual(found["runRead"]["kind"], "ran")
        self.assertEqual(found["unknown"]["kind"], "unknown_script")
        self.assertEqual(found["badArgs"]["kind"], "bad_args")
        self.assertEqual(found["pressRead"]["kind"], "unknown_script")  # press runs drive_press and nothing else
        self.assertEqual([event[1] for event in found["events"] if event[0] == "script"], ["read"])

    def test_a_press_lets_the_cards_hosts_through_for_its_own_duration_and_the_block_stays(self) -> None:
        found = self.probe("press_stays")
        self.assertEqual((found["pressed"]["ok"], found["pressed"]["navigated"]), (True, False))
        block, allow = found["during"]
        self.assertEqual((block["type"], allow["type"]), ("block", "allow"))
        self.assertGreater(allow["priority"], block["priority"])
        self.assertEqual(allow["tabIds"], block["tabIds"])
        self.assertEqual(allow["domains"], ["www.example.org", "forms.example.net"])
        self.assertEqual(allow["id"], block["id"] + 1)
        self.assertEqual([rule["id"] for rule in found["after"]], [block["id"]])      # only the allow rule went

    def test_a_press_that_brings_a_new_page_lifts_both_rules(self) -> None:
        found = self.probe("press_navigates")
        self.assertEqual((found["pressed"]["ok"], found["pressed"]["navigated"]), (True, True))
        self.assertEqual(found["pressed"]["final_url"], "https://www.example.org/thanks")
        self.assertEqual(len(found["during"]), 2)
        self.assertEqual(found["after"], [])

    def test_a_press_that_lands_on_a_private_address_ends_on_a_blank_page_with_the_rules_gone(self) -> None:
        found = self.probe("press_goes_somewhere_private")
        self.assertEqual((found["pressed"]["ok"], found["pressed"]["kind"]), (False, "not_public"))
        self.assertEqual(found["after"], [])
        self.assertIn(["tabs.update", 100, ["url"]], found["events"])

    def test_a_press_with_no_good_host_is_not_run(self) -> None:
        found = self.probe("press_bad_hosts")
        self.assertEqual([answer["kind"] for answer in found["answers"]], ["bad_args"] * 6)
        self.assertEqual([event for event in found["events"] if event[0] == "script"], [])
        self.assertEqual(len(found["standing"]), 1)

    def test_a_press_whose_allow_rule_cannot_be_made_is_not_pressed(self) -> None:
        found = self.probe("press_cannot_allow")
        self.assertEqual((found["pressed"]["ok"], found["pressed"]["kind"]), (False, "seal_failed"))
        self.assertEqual([event for event in found["events"] if event[0] == "script"], [])
        self.assertEqual(len(found["standing"]), 1)

    def test_a_press_in_a_tab_that_holds_nothing_adds_no_rule(self) -> None:
        found = self.probe("unsealed_press")
        self.assertEqual(found["pressed"]["kind"], "ran")
        self.assertEqual(found["standing"], [])
        self.assertNotIn("rules", [event[0] for event in found["events"]])

    def test_closing_a_tab_drops_its_rules_and_only_its_own(self) -> None:
        found = self.probe("close_drops_rules")
        self.assertEqual(len(found["before"]), 2)
        self.assertEqual(found["closed"]["kind"], "closed")
        self.assertEqual([rule["tabIds"] for rule in found["mid"]], [found["before"][1]["tabIds"]])
        self.assertEqual(found["again"]["ok"], True)                    # closing it twice is nothing
        self.assertEqual(found["after"], [])                            # the end of the run drops the rest

    def test_the_owner_closing_a_jarvis_tab_drops_its_rules(self) -> None:
        self.assertEqual(self.probe("owner_closes_the_tab")["standing"], [])

    def test_at_start_allow_rules_and_rules_of_forgotten_tabs_go(self) -> None:
        block = {"action": {"type": "block"}, "condition": {"resourceTypes": ["main_frame"]}, "priority": 1}
        start = {"reg": {"windowId": 1, "groupId": 7, "tabs": {"1": 100}},
                 "rules": [{**block, "id": 401, "condition": {**block["condition"], "tabIds": [100]}},
                           {**block, "id": 402, "action": {"type": "allow"}, "condition": {**block["condition"], "tabIds": [100]}},
                           {**block, "id": 801, "condition": {**block["condition"], "tabIds": [200]}},
                           {**block, "id": 7, "condition": {**block["condition"], "tabIds": [1]}}]}
        found = self.probe("start_cleans", start)
        self.assertEqual([rule["id"] for rule in found["standing"]], [401])      # a held tab keeps its seal

    def test_tabs_are_numbered_one_to_eight_and_unknown_commands_are_refused(self) -> None:
        found = self.probe("switch_and_picture_gates")
        self.assertEqual((found["switched"]["kind"], found["missing"]["kind"], found["bad"]["kind"]),
                         ("switched", "not_ours", "bad_args"))
        self.assertEqual(found["unknown"]["kind"], "unknown_op")

    def test_an_act_waits_out_its_settle_or_a_navigation_it_started(self) -> None:
        waited = self.probe("act_waits_for_the_settle")
        self.assertGreaterEqual(waited["waited"], 250)                           # typing's time is waited for
        self.assertEqual(waited["done"]["navigated"], False)
        went = self.probe("act_with_a_click_that_navigates")
        self.assertEqual((went["done"]["navigated"], went["done"]["final_url"]), (True, "https://www.example.org/next"))
        self.assertLess(went["waited"], 3000)                                    # not the whole 5 s settle


class TestSettingsLine(unittest.TestCase):
    def setUp(self) -> None:
        self.panel = site_signins_ui.SitesPanel()
        self.addCleanup(self.panel.deleteLater)
        self.panel.show()

    def test_it_is_not_there_until_asked_for(self) -> None:
        self.assertFalse(self.panel._chrome_box.isVisible())

    def test_not_connected_then_connected(self) -> None:
        self.panel.show_chrome(False)
        self.assertTrue(self.panel._chrome_box.isVisible())
        self.assertEqual(self.panel.chrome_line.text(), "Chrome: not connected.")
        self.assertEqual(self.panel.chrome_how.text(), "How to add it")
        self.assertTrue(self.panel.chrome_how.isVisible())
        self.panel.show_chrome(True)
        self.assertEqual(self.panel.chrome_line.text(), "Chrome: connected")
        self.assertFalse(self.panel.chrome_how.isVisible())

    def test_how_to_add_it_shows_the_eight_steps(self) -> None:
        self.panel.show_chrome(False)
        self.assertFalse(self.panel.chrome_steps.isVisible())
        self.panel.chrome_how.click()
        self.assertTrue(self.panel.chrome_steps.isVisible())
        text = self.panel.chrome_steps.text()
        for number in range(1, 9):
            self.assertIn(f"{number}. ", text)
        self.assertIn("chrome://extensions", text)
        self.assertIn("Developer mode", text)
        self.assertIn("Load unpacked", text)
        self.assertIn("%LOCALAPPDATA%\\briefing-reader\\chrome-extension", text)
        self.panel.chrome_how.click()
        self.assertFalse(self.panel.chrome_steps.isVisible())

    def test_it_follows_the_bridge_live(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        port = _free_port()
        bridge = ChromeBridge(Path(tmp.name), ports=(port,))
        self.addCleanup(bridge.shutdown)
        bridge.connectedChanged.connect(self.panel.show_chrome)
        bridge.start()
        self.panel.show_chrome(bridge.connected)
        self.assertEqual(self.panel.chrome_line.text(), "Chrome: not connected.")
        client = Extension(port).open()
        self.addCleanup(client.end)
        client.hello(load_secret(Path(tmp.name)))
        self.assertTrue(_spin_until(lambda: self.panel.chrome_line.text() == "Chrome: connected"))
        client.end()
        self.assertTrue(_spin_until(lambda: self.panel.chrome_line.text() == "Chrome: not connected."))


class TestAppWiring(unittest.TestCase):
    """AppController._create_chrome_bridge on a stand-in (the real controller is far heavier than this)."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.panel = site_signins_ui.SitesPanel()
        self.addCleanup(self.panel.deleteLater)
        self.owner = QObject()
        self.owner.site_signins = SimpleNamespace(panel=self.panel)
        self.port = _free_port()
        real = ChromeBridge
        patch = mock.patch.object(chrome_bridge, "ChromeBridge",
                                  lambda data_dir, parent=None: real(data_dir, ports=(self.port,), parent=parent))
        patch.start()
        self.addCleanup(patch.stop)

    def make(self, *, on: bool = True, guard: str | None = None) -> Any:
        self.owner.config = SimpleNamespace(agent=SimpleNamespace(chrome_extension=on), data_dir=self.data)
        env = {k: v for k, v in os.environ.items() if k != "JARVIS_DESKTOP_TEST_GUARD"}
        if guard is not None:
            env["JARVIS_DESKTOP_TEST_GUARD"] = guard
        with mock.patch.dict(os.environ, env, clear=True):
            return ui.AppController._create_chrome_bridge(self.owner)

    def test_off_means_no_server_and_no_folder(self) -> None:
        self.assertIsNone(self.make(on=False))
        self.assertFalse((self.data / "chrome-extension").exists())
        self.assertFalse((self.data / "chrome_bridge.key").exists())
        self.assertFalse(self.panel._chrome_box.isVisible())

    def test_the_tests_guard_means_none_too(self) -> None:
        self.assertIsNone(self.make(guard="1"))
        self.assertFalse((self.data / "chrome-extension").exists())

    def test_on_listens_writes_the_copy_and_shows_the_line(self) -> None:
        self.panel.show()
        bridge = self.make()
        self.assertIsNotNone(bridge)
        self.addCleanup(bridge.shutdown)
        self.assertEqual(bridge.port, self.port)
        self.assertTrue((self.data / "chrome-extension" / "sw.js").is_file())
        self.assertTrue((self.data / "chrome-extension" / "pair.js").is_file())
        self.assertEqual(self.panel.chrome_line.text(), "Chrome: not connected.")
        client = Extension(self.port).open()
        self.addCleanup(client.end)
        client.hello(load_secret(self.data))
        self.assertTrue(_spin_until(lambda: self.panel.chrome_line.text() == "Chrome: connected"))

    def test_the_app_shuts_it_down_with_the_sign_in_profile(self) -> None:
        source = (PROJECT_ROOT / "briefing_reader" / "ui.py").read_text(encoding="utf-8")
        self.assertIn("self.chrome_bridge.shutdown()", source)
        self.assertIn("self.chrome_bridge: Any = self._create_chrome_bridge()", source)


class TestConfigKey(unittest.TestCase):
    def read(self, text: str) -> Any:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "config.toml").write_text(text, encoding="utf-8")
        return load_config(root, environ={"LOCALAPPDATA": str(root / "local")}).agent

    def test_true_by_default(self) -> None:
        self.assertTrue(self.read("").chrome_extension)
        self.assertTrue(self.read("[agent]\nmax_pages = 7\n").chrome_extension)

    def test_false_when_set(self) -> None:
        self.assertFalse(self.read("[agent]\nchrome_extension = false\n").chrome_extension)

    def test_true_when_set(self) -> None:
        self.assertTrue(self.read("[agent]\nchrome_extension = true\n").chrome_extension)

    def test_a_bad_value_is_the_default(self) -> None:
        self.assertTrue(self.read('[agent]\nchrome_extension = "no"\n').chrome_extension)


class WorkerStartsInChromeTest(unittest.TestCase):
    """Chrome throws at start for a filter on an event that takes none; the worker then never connects."""

    NO_FILTER_EVENTS = ("tabs.onUpdated", "tabs.onRemoved", "tabs.onCreated", "tabs.onActivated",
                        "windows.onRemoved", "downloads.onCreated", "alarms.onAlarm", "action.onClicked",
                        "runtime.onStartup", "runtime.onInstalled")

    def test_no_filter_on_events_without_filters(self) -> None:
        text = (TEMPLATE_DIR / "sw.js").read_text(encoding="utf-8")
        for event in self.NO_FILTER_EVENTS:
            for match in re.finditer(r"chrome\." + re.escape(event) + r"\.addListener\(([^;]*)\);", text):
                with self.subTest(event=event):
                    self.assertNotIn(",", match.group(1), f"{event} takes one listener and no filter")


if __name__ == "__main__":
    unittest.main()
