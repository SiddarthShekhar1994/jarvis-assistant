"""The Jarvis Chrome extension, parts 2 and 3: agent.chrome.ChromeBrowser (the owner's own Chrome as a web.Browser, and as
agent.drive's DriveBrowser for filling in pages) over a fake bridge. No Chrome, no socket: the fake records each request and answers as scripted. What the extension itself does is
in the node checks of tests/test_chrome_bridge.py; what web.WebSession does with a Chrome browser is in
tests/test_agent_web.py (ChromeRoutingTests).

Nothing here reaches a network; every address and word is invented.
"""

from __future__ import annotations

import base64
import logging
import threading
import time
import unittest
from collections.abc import Callable
from typing import Any

from briefing_reader import snapshots
from briefing_reader.agent import drive, web
from briefing_reader.agent.chrome import ACT_MARGIN_S, LOAD_MARGIN_S, ChromeBrowser

LOGGER = "briefing_reader.agent.chrome"
Answer = dict[str, Any] | Callable[[dict[str, Any]], dict[str, Any]]


def never() -> bool:
    return False


class FakeBridge:
    """chrome_bridge.ChromeBridge's seam: ``request`` and ``notify``. ``answers``: op -> an answer (or a function of
    the request's arguments). ``"hang"`` waits as the real bridge does: until the timeout or the cancel."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, float, dict[str, Any]]] = []
        self.notices: list[tuple[str, dict[str, Any]]] = []
        self.answers: dict[str, Answer | str] = {}
        self.connected = True

    def request(self, op: str, timeout_s: float, cancelled: Callable[[], bool], **args: Any) -> dict[str, Any]:
        self.requests.append((op, timeout_s, args))
        answer = self.answers.get(op, {"ok": False, "kind": "not_yet"})
        if answer == "hang":
            end = time.monotonic() + timeout_s
            while time.monotonic() < end:
                if cancelled():
                    return {"ok": False, "kind": "cancelled"}
                time.sleep(0.005)
            return {"ok": False, "kind": "timeout"}
        return answer(args) if callable(answer) else dict(answer)       # type: ignore[arg-type]

    def notify(self, op: str, **args: Any) -> None:
        self.notices.append((op, args))


def opened(**fields: Any) -> dict[str, Any]:
    return {"ok": True, "kind": "loaded", "final_url": "https://www.example.org/news", "status": 200,
            "still_loading": False, **fields}


class ChromeCase(unittest.TestCase):
    def setUp(self) -> None:
        self.bridge = FakeBridge()
        self.chrome = ChromeBrowser(self.bridge)

    def load(self, url: str = "https://www.example.org/news", seconds: float = 20.0) -> snapshots.ShotResult:
        return self.chrome.load(url, timeout_s=seconds, cancelled=never)

    def reason(self, result: snapshots.ShotResult) -> str:
        return snapshots.reason_kind(result.reason)


class LoadTests(ChromeCase):
    def test_a_page_that_opened_is_ok_and_signed_in(self) -> None:
        self.bridge.answers["open"] = opened()
        result = self.load()
        self.assertTrue(result.ok)
        self.assertTrue(result.signed_in)
        self.assertEqual(result.final_url, "https://www.example.org/news")
        self.assertFalse(result.still_loading)
        op, wait, args = self.bridge.requests[0]
        self.assertEqual((op, args["tab"], args["url"], args["timeout_ms"]),
                         ("open", 1, "https://www.example.org/news", 20000))
        self.assertAlmostEqual(wait, 20.0 + LOAD_MARGIN_S)

    def test_every_chrome_page_is_signed_in_even_when_it_fails(self) -> None:
        for answer in (opened(), {"ok": False, "kind": "load_failed"}, {"ok": False, "kind": "gone"}):
            self.bridge.answers["open"] = answer
            self.assertTrue(self.load().signed_in)

    def test_a_refusal_has_its_status(self) -> None:
        for status in (401, 403, 429):
            self.bridge.answers["open"] = {"ok": False, "kind": "site_refused", "status": status}
            result = self.load()
            self.assertFalse(result.ok)
            self.assertEqual(self.reason(result), "site_refused")
            self.assertEqual(result.http_status, status)

    def test_the_words_of_a_refusal_are_todays(self) -> None:
        self.bridge.answers["open"] = {"ok": False, "kind": "site_refused", "status": 403}
        failure = web._load_failure(self.load(), 20.0)
        self.assertEqual(failure.code, web.W_REFUSED)
        self.assertIn("HTTP 403", failure.text)

    def test_a_page_that_did_not_load(self) -> None:
        self.bridge.answers["open"] = {"ok": False, "kind": "load_failed"}
        result = self.load()
        self.assertFalse(result.ok)
        self.assertEqual(self.reason(result), "load_failed")
        self.assertEqual(web._load_failure(result, 20.0).code, web.W_NOT_LOADED)

    def test_a_timeout_with_no_page_is_a_timeout(self) -> None:
        self.bridge.answers["open"] = {"ok": False, "kind": "timeout"}
        result = self.load()
        self.assertEqual(self.reason(result), "timeout")
        self.assertEqual(web._load_failure(result, 20.0).code, web.W_TOO_SLOW)

    def test_a_timeout_with_a_page_is_ok_and_still_loading(self) -> None:
        self.bridge.answers["open"] = opened(still_loading=True)
        result = self.load()
        self.assertTrue(result.ok)
        self.assertTrue(result.still_loading)

    def test_the_link_going_away_says_so(self) -> None:
        self.bridge.answers["open"] = {"ok": False, "kind": "gone"}
        result = self.load()
        self.assertFalse(result.ok)
        self.assertEqual(self.reason(result), "chrome_gone")
        failure = web._load_failure(result, 20.0)
        self.assertEqual(failure.code, web.W_CHROME_GONE)
        self.assertIn("Chrome", failure.text)

    def test_an_answer_that_is_none_of_these_is_a_failed_load(self) -> None:
        for answer in ({"ok": False, "kind": "bad_reply"}, {"ok": False, "kind": "not_public"},
                       {"ok": False, "kind": "x" * 500}):
            self.bridge.answers["open"] = answer
            self.assertEqual(self.reason(self.load()), "load_failed")

    def test_the_log_holds_a_kind_only(self) -> None:
        self.bridge.answers["open"] = {"ok": False, "kind": "not_public"}
        with self.assertLogs(LOGGER, logging.INFO) as logs:
            self.load("https://private.example.org/secret?token=abc")
        self.assertEqual(logs.output, [f"INFO:{LOGGER}:Chrome: an open did not work (not_public)"])

    def test_a_file_is_never_shown_in_chrome(self) -> None:
        result = self.chrome.load_file("a.html", None, timeout_s=5, cancelled=never)    # type: ignore[arg-type]
        self.assertFalse(result.ok)
        self.assertEqual(self.bridge.requests, [])

    def test_the_small_ones(self) -> None:
        self.assertFalse(self.chrome.scheme_ready())
        self.chrome.other_way("example.org", True)
        self.assertEqual(self.bridge.requests, [])
        self.assertEqual(repr(self.chrome), "ChromeBrowser(tab=1)")


class ScriptTests(ChromeCase):
    def test_a_plain_string_is_refused_and_never_sent(self) -> None:
        with self.assertLogs(LOGGER, logging.INFO) as logs:
            value = self.chrome.script("document.title", timeout_s=5, cancelled=never)
        self.assertIsNone(value)
        self.assertEqual(logs.output, [f"INFO:{LOGGER}:Chrome: refused (unnamed_script)"])
        self.assertEqual(self.bridge.requests, [])

    def test_a_str_that_looks_like_a_script_is_still_refused(self) -> None:
        self.assertIsNone(self.chrome.script(str(web.read_script()), timeout_s=5, cancelled=never))    # a plain str
        self.assertEqual(self.bridge.requests, [])

    def test_a_named_script_runs_with_its_name_and_args(self) -> None:
        self.bridge.answers["run"] = {"ok": True, "kind": "ran", "value": '{"text": "hello"}'}
        for script, name, args in ((web.read_script(), "read", {}),
                                   (web.results_script(web.ENGINES[1]), "results",
                                    {"results": "li.b_algo h2 a", "title": "", "box": "li.b_algo",
                                     "snippet": web.ENGINES[1].snippet}),
                                   (web.scroll_script(0.5), "scroll", {"share": 0.5})):
            self.bridge.requests.clear()
            self.assertEqual(self.chrome.script(script, timeout_s=4.0, cancelled=never), '{"text": "hello"}')
            op, wait, sent = self.bridge.requests[0]
            self.assertEqual((op, wait, sent), ("run", 4.0, {"tab": 1, "name": name, "args": args}))

    def test_what_the_extension_sends_never_holds_source(self) -> None:
        self.bridge.answers["run"] = {"ok": True, "kind": "ran", "value": "{}"}
        self.chrome.script(web.read_script(), timeout_s=4, cancelled=never)
        _op, _wait, sent = self.bridge.requests[0]
        self.assertNotIn("function", repr(sent))

    def test_no_page_and_not_ours_are_no_page(self) -> None:
        for kind in ("no_page", "not_ours"):
            self.bridge.answers["run"] = {"ok": False, "kind": kind}
            self.assertEqual(self.chrome.script(web.read_script(), timeout_s=4, cancelled=never), web.NO_PAGE)

    def test_other_failures_are_no_answer(self) -> None:
        for answer in ({"ok": False, "kind": "unknown_script"}, {"ok": False, "kind": "gone"},
                       {"ok": True, "kind": "ran", "value": None}, {"ok": True, "kind": "ran", "value": 7}):
            self.bridge.answers["run"] = answer
            self.assertIsNone(self.chrome.script(web.read_script(), timeout_s=4, cancelled=never))


class PictureTests(ChromeCase):
    JPEG = b"\xff\xd8\xff\xe0fake-jpeg-bytes"

    def answer(self, **fields: Any) -> dict[str, Any]:
        return {"ok": True, "kind": "picture", "image": base64.b64encode(self.JPEG).decode(), "width": 800,
                "height": 500, **fields}

    def test_a_picture(self) -> None:
        self.bridge.answers["picture"] = self.answer()
        shot = self.chrome.picture(1280, 300_000, timeout_s=5, cancelled=never)
        self.assertTrue(shot.ok)
        self.assertEqual((shot.image, shot.width, shot.height, shot.image_format), (self.JPEG, 800, 500, "JPG"))
        self.assertEqual(self.bridge.requests[0],
                         ("picture", 5.0, {"tab": 1, "max_width": 1280, "max_bytes": 300_000}))

    def test_too_large_and_blank_are_told_apart(self) -> None:
        for kind, word in (("too_large", "too_large"), ("blank", "blank"), ("gone", "chrome_gone"),
                           ("not_ours", "load_failed")):
            self.bridge.answers["picture"] = {"ok": False, "kind": kind}
            shot = self.chrome.picture(1280, 300_000, timeout_s=5, cancelled=never)
            self.assertFalse(shot.ok)
            self.assertEqual(self.reason(shot), word)

    def test_a_picture_over_the_cap_is_too_large_whatever_the_extension_says(self) -> None:
        self.bridge.answers["picture"] = self.answer()
        shot = self.chrome.picture(1280, 5, timeout_s=5, cancelled=never)
        self.assertEqual(self.reason(shot), "too_large")

    def test_bad_data_is_not_a_picture(self) -> None:
        for image in ("not base64 !!", "", None, 5):
            self.bridge.answers["picture"] = self.answer(image=image)
            self.assertFalse(self.chrome.picture(1280, 300_000, timeout_s=5, cancelled=never).ok)

    def test_the_words_are_todays(self) -> None:
        # look_at_page: too_large and blank give WebSession.look's own words
        self.bridge.answers["picture"] = {"ok": False, "kind": "blank"}
        self.assertEqual(self.reason(self.chrome.picture(1, 1, timeout_s=5, cancelled=never)), "blank")


class BoundTests(ChromeCase):
    def test_a_cancel_ends_every_call_at_once(self) -> None:
        for op in ("open", "run", "picture"):
            self.bridge.answers[op] = "hang"
        flag = {"stop": False}
        started = time.monotonic()

        def stop_soon() -> bool:
            flag["stop"] = flag["stop"] or time.monotonic() - started > 0.05
            return flag["stop"]

        load = self.chrome.load("https://www.example.org/", timeout_s=20, cancelled=stop_soon)
        script = self.chrome.script(web.read_script(), timeout_s=20, cancelled=stop_soon)
        picture = self.chrome.picture(1280, 1000, timeout_s=20, cancelled=stop_soon)
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(self.reason(load), "cancelled")
        self.assertIsNone(script)
        self.assertFalse(picture.ok)

    def test_a_timeout_ends_a_call_at_its_limit(self) -> None:
        for op in ("run", "picture"):
            self.bridge.answers[op] = "hang"
        started = time.monotonic()
        self.assertIsNone(self.chrome.script(web.read_script(), timeout_s=0.1, cancelled=never))
        self.assertFalse(self.chrome.picture(1280, 1000, timeout_s=0.1, cancelled=never).ok)
        self.assertLess(time.monotonic() - started, 2.0)

    def test_no_wait_is_over_the_calls_limit_by_more_than_the_load_margin(self) -> None:
        self.bridge.answers["open"] = opened()
        self.bridge.answers["run"] = {"ok": True, "kind": "ran", "value": "{}"}
        self.bridge.answers["picture"] = {"ok": False, "kind": "blank"}
        self.load(seconds=web.LOAD_TIMEOUT_S)
        self.chrome.script(web.read_script(), timeout_s=web.SCRIPT_TIMEOUT_S, cancelled=never)
        self.chrome.picture(1280, 1000, timeout_s=web.SCRIPT_TIMEOUT_S, cancelled=never)
        for _op, wait, _args in self.bridge.requests:
            self.assertLess(wait, 45.0 - 10.0)
        self.assertEqual([wait for _op, wait, _args in self.bridge.requests],
                         [web.LOAD_TIMEOUT_S + LOAD_MARGIN_S, web.SCRIPT_TIMEOUT_S, web.SCRIPT_TIMEOUT_S])

    def test_a_negative_limit_is_zero(self) -> None:
        self.bridge.answers["open"] = opened()
        self.load(seconds=-5)
        self.assertEqual(self.bridge.requests[0][1], LOAD_MARGIN_S)
        self.assertEqual(self.bridge.requests[0][2]["timeout_ms"], 0)


class DriveOpsTests(ChromeCase):
    """Part 3: agent.drive's DriveBrowser methods over the extension's tab, act, seal and press ops."""

    def test_tab_ops(self) -> None:
        for op, call in (("new_tab", lambda: self.chrome.new_tab(1, timeout_s=3, cancelled=never)),
                         ("switch_tab", lambda: self.chrome.switch_tab(2, timeout_s=3, cancelled=never)),
                         ("close_tab", lambda: self.chrome.close_tab(2, unseal=True, timeout_s=3, cancelled=never))):
            self.bridge.answers[op] = {"ok": True, "kind": "x"}
            self.assertTrue(call(), op)
            self.bridge.answers[op] = {"ok": False, "kind": "not_ours"}
            self.assertFalse(call(), op)
        self.assertEqual([(op, args) for op, _wait, args in self.bridge.requests],
                         [("new_tab", {"tab": 1})] * 2 + [("switch_tab", {"tab": 2})] * 2 + [("close_tab", {"tab": 2})] * 2)

    def test_the_tab_is_jarvis_s_one_chrome_tab(self) -> None:
        self.assertEqual(self.chrome.tab, 1)
        self.assertEqual(ChromeBrowser(self.bridge, tab=3).tab, 3)

    def test_a_seal_is_true_only_when_the_extension_says_sealed(self) -> None:
        self.bridge.answers["seal"] = {"ok": True, "kind": "sealed"}
        with self.assertLogs(LOGGER, logging.INFO) as logs:
            self.assertTrue(self.chrome.seal(True, timeout_s=3, cancelled=never))
        self.assertEqual(logs.output, [f"INFO:{LOGGER}:Chrome: sealed tab"])
        self.assertEqual(self.bridge.requests[0], ("seal", 3.0, {"tab": 1}))
        for answer in ({"ok": True, "kind": "ran"}, {"ok": True}, {"ok": False, "kind": "seal_failed"},
                       {"ok": False, "kind": "not_ours"}, {"ok": False, "kind": "gone"}, {"ok": False, "kind": "timeout"}):
            self.bridge.answers["seal"] = answer
            self.assertFalse(self.chrome.seal(True, timeout_s=3, cancelled=never), answer)

    def test_a_seal_that_is_not_answered_is_not_a_seal(self) -> None:
        self.bridge.answers["seal"] = "hang"
        started = time.monotonic()
        self.assertFalse(self.chrome.seal(True, timeout_s=0.1, cancelled=never))
        self.assertLess(time.monotonic() - started, 2.0)

    def test_the_seal_log_holds_a_kind_only(self) -> None:
        self.bridge.answers["seal"] = {"ok": False, "kind": "seal_failed"}
        with self.assertLogs(LOGGER, logging.INFO) as logs:
            self.chrome.seal(True, timeout_s=3, cancelled=never)
        self.assertEqual(logs.output, [f"INFO:{LOGGER}:Chrome: a seal did not hold (seal_failed)"])

    def test_unseal(self) -> None:
        self.bridge.answers["unseal"] = {"ok": True, "kind": "unsealed"}
        self.assertTrue(self.chrome.unseal(timeout_s=3, cancelled=never))
        self.assertEqual(self.bridge.requests[0], ("unseal", 3.0, {"tab": 1}))

    def test_an_act_sends_the_name_and_args_and_never_source(self) -> None:
        self.bridge.answers["act"] = {"ok": True, "kind": "ran", "value": '{"ok": 1}', "navigated": False, "final_url": ""}
        script = drive.type_script("g1", 3, "hello there", 5)
        done = self.chrome.act(1, script, settle_s=1.5, timeout_s=6.0, cancelled=never)
        self.assertEqual((done.ok, done.answer, done.navigated, done.final_url), (True, '{"ok": 1}', False, ""))
        op, wait, args = self.bridge.requests[0]
        self.assertEqual(op, "act")
        self.assertAlmostEqual(wait, 6.0 + ACT_MARGIN_S)
        self.assertEqual(args, {"tab": 1, "name": "drive_type", "args": script.args, "settle_ms": 1500, "timeout_ms": 6000})
        self.assertNotIn("function", repr(args))

    def test_an_act_that_brought_a_new_page(self) -> None:
        self.bridge.answers["act"] = {"ok": True, "kind": "ran", "value": "{}", "navigated": True,
                                      "final_url": "https://www.example.org/next"}
        done = self.chrome.act(1, drive.click_script("g1", 2), settle_s=2.0, timeout_s=7.0, cancelled=never)
        self.assertEqual((done.ok, done.navigated, done.final_url), (True, True, "https://www.example.org/next"))

    def test_an_act_refuses_a_plain_string_and_never_sends_it(self) -> None:
        with self.assertLogs(LOGGER, logging.INFO) as logs:
            done = self.chrome.act(1, "document.title", settle_s=0, timeout_s=5, cancelled=never)
        self.assertFalse(done.ok)
        self.assertEqual(logs.output, [f"INFO:{LOGGER}:Chrome: refused (unnamed_script)"])
        self.assertEqual(self.bridge.requests, [])
        plain = str(drive.click_script("g1", 2))                          # the same words, no name
        self.assertFalse(self.chrome.act(1, plain, settle_s=0, timeout_s=5, cancelled=never).ok)
        self.assertEqual(self.bridge.requests, [])

    def test_an_act_never_runs_a_press(self) -> None:
        with self.assertLogs(LOGGER, logging.INFO) as logs:
            done = self.chrome.act(1, drive.press_script("g1", 2, [1], "{}"), settle_s=0, timeout_s=5, cancelled=never)
        self.assertFalse(done.ok)
        self.assertEqual(logs.output, [f"INFO:{LOGGER}:Chrome: refused (press_not_approved)"])
        self.assertEqual(self.bridge.requests, [])

    def test_an_acts_failures(self) -> None:
        for kind in ("no_page", "not_ours"):
            self.bridge.answers["act"] = {"ok": False, "kind": kind}
            done = self.chrome.act(1, drive.controls_script("g1"), settle_s=0, timeout_s=5, cancelled=never)
            self.assertEqual((done.ok, done.answer), (True, web.NO_PAGE))
        for kind in ("not_sealed", "gone", "timeout", "unknown_script"):
            self.bridge.answers["act"] = {"ok": False, "kind": kind}
            done = self.chrome.act(1, drive.controls_script("g1"), settle_s=0, timeout_s=5, cancelled=never)
            self.assertFalse(done.ok, kind)
        self.bridge.answers["act"] = {"ok": True, "kind": "ran", "value": 7, "navigated": "yes", "final_url": 5}
        done = self.chrome.act(1, drive.controls_script("g1"), settle_s=0, timeout_s=5, cancelled=never)
        self.assertEqual((done.answer, done.navigated, done.final_url), (None, False, ""))

    def test_a_press_goes_only_through_press_approved_with_the_hosts(self) -> None:
        self.bridge.answers["press"] = {"ok": True, "kind": "ran", "value": '{"ok": 1}', "navigated": True,
                                        "final_url": "https://www.example.org/thanks"}
        script = drive.press_script("g1", 5, [1, 2], "expect")
        with self.assertLogs(LOGGER, logging.INFO) as logs:
            done = self.chrome.press_approved(1, script, ("www.example.org", "forms.example.net"), settle_s=25.0,
                                              timeout_s=30.0, cancelled=never)
        self.assertEqual((done.ok, done.navigated, done.final_url), (True, True, "https://www.example.org/thanks"))
        self.assertEqual(logs.output, [f"INFO:{LOGGER}:Chrome: approved press done"])
        op, wait, args = self.bridge.requests[0]
        self.assertEqual((op, wait), ("press", 30.0 + ACT_MARGIN_S))
        self.assertEqual(args, {"tab": 1, "name": "drive_press", "args": script.args,
                                "hosts": ["www.example.org", "forms.example.net"], "settle_ms": 25000, "timeout_ms": 30000})
        self.assertLess(wait, 45.0)

    def test_a_press_that_is_not_the_press_script_or_has_no_host_is_never_sent(self) -> None:
        for source, hosts in ((drive.click_script("g1", 5), ("www.example.org",)),
                              (str(drive.press_script("g1", 5)), ("www.example.org",)),
                              (drive.press_script("g1", 5), ()), (drive.press_script("g1", 5), ("", None))):
            done = self.chrome.press_approved(1, source, hosts, settle_s=1, timeout_s=5, cancelled=never)  # type: ignore[arg-type]
            self.assertFalse(done.ok)
        self.assertEqual(self.bridge.requests, [])

    def test_a_press_failure_is_not_ok(self) -> None:
        for answer in ({"ok": False, "kind": "seal_failed"}, {"ok": False, "kind": "not_public", "navigated": True},
                       {"ok": False, "kind": "gone"}):
            self.bridge.answers["press"] = answer
            done = self.chrome.press_approved(1, drive.press_script("g1", 5), ("www.example.org",), settle_s=1,
                                              timeout_s=5, cancelled=never)
            self.assertFalse(done.ok)

    def test_every_drive_call_ends_at_its_limit_and_at_a_cancel(self) -> None:
        for op in ("act", "press", "seal", "close_tab", "new_tab"):
            self.bridge.answers[op] = "hang"
        calls = (lambda c: self.chrome.act(1, drive.controls_script("g"), settle_s=0, timeout_s=0.1, cancelled=c),
                 lambda c: self.chrome.press_approved(1, drive.press_script("g", 1), ("a.example.org",), settle_s=0,
                                                      timeout_s=0.1, cancelled=c),
                 lambda c: self.chrome.seal(True, timeout_s=0.1, cancelled=c),
                 lambda c: self.chrome.close_tab(1, unseal=True, timeout_s=0.1, cancelled=c),
                 lambda c: self.chrome.new_tab(1, timeout_s=0.1, cancelled=c))
        started = time.monotonic()
        for call in calls:
            call(never)
        self.assertLess(time.monotonic() - started, 4 * ACT_MARGIN_S + 2.0)
        stop = time.monotonic()
        for call in calls:
            call(lambda: True)                 # cancelled from the start: the fake ends at its first look
        self.assertLess(time.monotonic() - stop, 4.0)

    def test_no_drive_wait_is_over_the_forty_five_second_rule(self) -> None:
        self.bridge.answers["act"] = {"ok": True, "kind": "ran", "value": "{}"}
        self.bridge.answers["press"] = {"ok": True, "kind": "ran", "value": "{}"}
        self.chrome.act(1, drive.controls_script("g"), settle_s=0, timeout_s=web.SCRIPT_TIMEOUT_S, cancelled=never)
        self.chrome.press_approved(1, drive.press_script("g", 1), ("a.example.org",), settle_s=drive.SETTLE_S,
                                   timeout_s=drive.SETTLE_S + web.SCRIPT_TIMEOUT_S, cancelled=never)
        for _op, wait, _args in self.bridge.requests:
            self.assertLess(wait, 45.0 - 5.0)


class DriveOverChromeTests(unittest.TestCase):
    """agent.drive.DriveSession over a real ChromeBrowser and a fake extension: the seal comes first, always."""

    URL = "https://www.example.org/apply"

    def setUp(self) -> None:
        from tests.agent_fakes import FakeChromeExtension, FakeControl, FakeDriveBrowser, FakePage

        form = FakePage(title="Apply", text="Fill this in.", final=self.URL, forms=[("post", self.URL + "/send")],
                        controls=[FakeControl("textbox", "Full name", kind="text", form=1, field="name"),
                                  FakeControl("submit", "Apply now", form=1)])
        self.ext = FakeChromeExtension({self.URL: form})
        self.own = FakeDriveBrowser({self.URL: FakePage(fails=snapshots.R_SITE_REFUSED)})
        self.session = drive.DriveSession(self.own, caps=drive.DriveCaps(), chrome=ChromeBrowser(self.ext))
        self.session.use_signins(lambda: (), lambda: None)
        self.call = web.Call(lambda: False, 45.0)
        self.session.open_page(self.URL, self.call)
        self.session.list_controls(self.call)

    def ops(self) -> list[tuple[str, str]]:
        return [(op, args.get("name", "")) for op, _wait, args in self.ext.requests if op in ("seal", "act", "press")]

    def test_the_seal_is_asked_for_and_answered_before_a_type_is_sent(self) -> None:
        self.session.type_text("e1", "Jordan", self.call, lambda _text: ())
        self.assertEqual(self.ops(), [("act", "drive_controls"), ("seal", ""), ("act", "drive_type")])
        self.assertEqual(self.ext.inner.typed_sealed, [True])

    def test_a_failed_seal_means_no_type_is_ever_sent(self) -> None:
        self.ext.inner.seal_ok = False
        for _ in range(2):
            with self.assertRaises(web.WebRefused) as raised:
                self.session.type_text("e1", "Jordan", self.call, lambda _text: ())
            self.assertEqual(raised.exception.code, drive.D_NO_SEAL)
        self.assertEqual(self.ops(), [("act", "drive_controls"), ("seal", ""), ("seal", "")])
        self.assertEqual(self.ext.acts("drive_type"), [])
        self.assertEqual(self.ext.inner.tabs[1].controls[0].value, "")

    def test_a_seal_the_extension_could_not_answer_is_no_seal(self) -> None:
        real = self.ext.request

        def silent(op: str, timeout_s: float, cancelled: Callable[[], bool], **args: Any) -> dict[str, Any]:
            if op == "seal":
                self.ext.requests.append((op, timeout_s, args))
                return {"ok": False, "kind": "timeout"}
            return real(op, timeout_s, cancelled, **args)

        self.ext.request = silent                                          # type: ignore[method-assign]
        with self.assertRaises(web.WebRefused) as raised:
            self.session.type_text("e1", "Jordan", self.call, lambda _text: ())
        self.assertEqual(raised.exception.code, drive.D_NO_SEAL)
        self.assertEqual(self.ext.acts("drive_type"), [])

    def test_a_press_is_never_an_act_and_carries_the_hosts(self) -> None:
        self.session.type_text("e1", "Jordan", self.call, lambda _text: ())
        plan = self.session.press("e2", self.call, lambda _text: ())
        self.assertEqual(self.ext.acts("drive_press"), [])
        outcomes: list[drive.SendOutcome] = []
        done = threading.Event()
        plan.decide(True, lambda outcome: (outcomes.append(outcome), done.set()), lambda: False)
        self.assertTrue(done.wait(5))
        self.assertEqual(self.ext.hosts, [("www.example.org",)])
        self.assertEqual(self.ext.refused, [])
        self.assertEqual([op for op, _name in self.ops()].count("press"), 1)

    def test_closing_the_tab_closes_it_in_chrome_and_unseals(self) -> None:
        self.session.type_text("e1", "Jordan", self.call, lambda _text: ())
        self.assertTrue(self.ext.inner.sealed)
        self.session.close_tab(1, self.call)
        self.assertIn("close_tab", [op for op, _wait, _args in self.ext.requests])
        self.assertFalse(self.ext.inner.sealed)


class CloseTests(ChromeCase):
    def test_close_never_waits_and_asks_for_close(self) -> None:
        self.chrome.close()
        self.assertEqual(self.bridge.notices, [("close", {})])
        self.assertEqual(self.bridge.requests, [])

    def test_a_bridge_that_fails_is_no_trouble(self) -> None:
        class Broken:
            def notify(self, op: str, **args: Any) -> None:
                raise RuntimeError("gone with the app")

        ChromeBrowser(Broken()).close()

    def test_a_bridge_with_no_notify_is_no_trouble(self) -> None:
        ChromeBrowser(object()).close()


class AgentUiWiringTests(unittest.TestCase):
    """agent_ui.AgentController gives a run a ChromeBrowser only when the extension is there to use, and closes its tabs
    when the run is over. On a stand-in with the controller's own methods (the real controller is far heavier)."""

    def stub(self, bridge: Any, *, on: bool = True) -> Any:
        from types import SimpleNamespace

        from briefing_reader import agent_ui
        from tests.agent_fakes import FakeBrowser

        made = SimpleNamespace(_chrome=bridge, _chrome_run=None, _browser=None,
                               config=SimpleNamespace(agent=SimpleNamespace(chrome_extension=on, search_engine="bing")))
        made._new_chrome = lambda: agent_ui.AgentController._new_chrome(made)
        made._end_chrome = lambda: agent_ui.AgentController._end_chrome(made)
        made._close_browser = lambda: agent_ui.AgentController._close_browser(made)
        made._new_browser = lambda drive=False: FakeBrowser()
        made.session = lambda: agent_ui.AgentController._new_session(made)
        return made

    def test_a_connected_extension_gives_the_run_a_chrome(self) -> None:
        bridge = FakeBridge()
        run = self.stub(bridge)
        session = run.session()
        self.assertIsInstance(session.chrome, ChromeBrowser)
        self.assertIs(session.chrome, run._chrome_run)

    def test_no_bridge_not_connected_or_off_is_todays_run(self) -> None:
        gone = FakeBridge()
        gone.connected = False
        for run in (self.stub(None), self.stub(gone), self.stub(FakeBridge(), on=False)):
            session = run.session()
            self.assertIsNone(session.chrome)
            self.assertIsNone(run._chrome_run)

    def test_a_bridge_that_cannot_say_is_no_chrome(self) -> None:
        class Odd:
            @property
            def connected(self) -> bool:
                raise RuntimeError("gone with the app")

        self.assertIsNone(self.stub(Odd()).session().chrome)

    def test_the_runs_chrome_closes_with_the_run_and_with_the_next_one(self) -> None:
        bridge = FakeBridge()
        run = self.stub(bridge)
        run.session()
        run._end_chrome()
        run._end_chrome()                                   # a second time is nothing
        self.assertEqual(bridge.notices, [("close", {})])
        run.session()
        run._close_browser()
        self.assertEqual(bridge.notices, [("close", {})] * 2)
        self.assertIsNone(run._chrome_run)

    def test_the_next_run_starts_with_its_own_chrome_closed_first(self) -> None:
        bridge = FakeBridge()
        run = self.stub(bridge)
        first = run.session().chrome
        second = run.session().chrome
        self.assertIsNot(first, second)
        self.assertEqual(bridge.notices, [("close", {})])   # the first run's tabs, closed as the second began

    def test_the_app_hands_the_controller_its_bridge(self) -> None:
        from types import SimpleNamespace

        from briefing_reader import ui

        bridge = FakeBridge()
        self.assertEqual(ui.AppController._chrome_option(SimpleNamespace(chrome_bridge=bridge)), {"chrome": bridge})
        self.assertEqual(ui.AppController._chrome_option(SimpleNamespace(chrome_bridge=None)), {})
        self.assertEqual(ui.AppController._chrome_option(SimpleNamespace()), {})


class FileTests(unittest.TestCase):
    def test_no_carriage_return(self) -> None:
        from pathlib import Path

        for path in (Path(__file__), Path(__file__).resolve().parent.parent / "briefing_reader" / "agent" / "chrome.py"):
            self.assertNotIn(b"\r", path.read_bytes(), path.name)


if __name__ == "__main__":
    unittest.main()
