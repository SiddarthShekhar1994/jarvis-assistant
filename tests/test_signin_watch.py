"""Bug hunt 2026-12-08, batch 1 items 3-4: Claude Code signed out for 22 h and nobody was told; agents waited out
their backoff after it came back; a failed set-time run was never tried again."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from briefing_reader import signin_watch
from briefing_reader.ask import stream
from briefing_reader.standing import runner
from briefing_reader.standing.store import RunFiles, stamp
from tests import test_standing_runner as _runner_tests

T0 = datetime(2026, 12, 8, 9, 0).astimezone()


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def settle(watch: signin_watch.SigninWatch) -> str:
    """One tick that starts a check, wait for its thread, then the tick that takes the answer."""
    watch.tick()
    for _ in range(200):
        if watch._answer is not None or not watch._busy:
            break
        time.sleep(0.01)
    return watch.tick(start=False)


class WatchTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / signin_watch.SIGNIN_FILE
        self.answer = ""
        self.clock = Clock()
        self.wall = T0

    def watch(self) -> signin_watch.SigninWatch:
        return signin_watch.SigninWatch(self.path, lambda: self.answer, clock=self.clock, wall=lambda: self.wall)

    def test_out_then_back(self) -> None:
        watch = self.watch()
        self.assertEqual(settle(watch), "")                     # signed in: nothing to say
        self.answer = "not_signed_in"
        self.clock.t += signin_watch.OK_EVERY_S
        self.assertEqual(settle(watch), signin_watch.OUT)
        self.assertTrue(watch.out and not watch.told)
        self.assertEqual(signin_watch.load(self.path)["state"], "out")
        watch.mark_told()
        self.assertTrue(signin_watch.load(self.path)["told"])
        self.clock.t += signin_watch.OUT_EVERY_S                 # still out: no second OUT
        self.assertEqual(settle(watch), "")
        self.answer = ""
        self.wall = T0 + timedelta(hours=6)
        self.clock.t += signin_watch.OUT_EVERY_S
        self.assertEqual(settle(watch), signin_watch.BACK)
        self.assertEqual(signin_watch.load(self.path), {"state": "ok", "since": self.wall.isoformat(timespec="seconds"),
                                                        "told": False})

    def test_told_is_kept_across_a_restart(self) -> None:
        self.answer = "not_signed_in"
        first = self.watch()
        settle(first)
        first.mark_told()
        again = self.watch()
        self.assertTrue(again.out and again.told)

    def test_checks_are_spaced(self) -> None:
        calls = []
        watch = signin_watch.SigninWatch(self.path, lambda: calls.append(1) or "", clock=self.clock)
        settle(watch)
        watch.tick()
        self.assertEqual(len(calls), 1)                          # within OK_EVERY_S: no new check

    def test_other_problems_change_nothing(self) -> None:
        self.answer = "cli_missing"
        watch = self.watch()
        self.assertEqual(settle(watch), "")
        self.assertFalse(watch.out)

    def test_back_since(self) -> None:
        self.path.write_text(json.dumps({"state": "ok", "since": T0.isoformat()}), encoding="utf-8")
        self.assertTrue(signin_watch.back_since(self.path, T0 - timedelta(hours=1)))
        self.assertFalse(signin_watch.back_since(self.path, T0 + timedelta(minutes=1)))
        self.assertFalse(signin_watch.back_since(self.path, None))
        self.path.write_text(json.dumps({"state": "out", "since": T0.isoformat()}), encoding="utf-8")
        self.assertFalse(signin_watch.back_since(self.path, T0 - timedelta(hours=1)))


class RunnerWaitTests(unittest.TestCase):
    """E-B12 through the real check: a rule that failed "not signed in" retries as soon as the window saw the sign-in
    back, not after BACKOFF_MINUTES. The runner tests' own harness (its setUp and helpers, not its tests)."""

    setUp = _runner_tests.CheckTests.setUp
    deps = _runner_tests.CheckTests.deps
    check = _runner_tests.CheckTests.check
    later = _runner_tests.CheckTests.later
    mail = _runner_tests.CheckTests.mail

    def test_back_sign_in_ends_the_wait(self) -> None:
        from briefing_reader.standing.engine import StandingResult
        self.check()
        self.later()
        self.mail(1)
        self.engine.next = [StandingResult(failure=stream.failure(stream.NOT_SIGNED_IN, "not_signed_in"))]
        self.check()
        self.assertEqual(RunFiles.read(RunFiles(self.files).paths()[-1])["status"], "failed")
        (self.data_dir / signin_watch.SIGNIN_FILE).write_text(
            json.dumps({"state": "ok", "since": stamp(self.now + timedelta(minutes=1))}), encoding="utf-8")
        self.later(6)                                            # still inside the 10-minute wait
        self.check()
        self.assertEqual(len(self.engine.prompts), 2)            # tried again at once

    def test_other_failures_keep_their_wait(self) -> None:
        from briefing_reader.standing.engine import StandingResult
        self.check()
        self.later()
        self.mail(1)
        self.engine.next = [StandingResult(failure=stream.failure(stream.TIMEOUT, "timeout"))]
        self.check()
        (self.data_dir / signin_watch.SIGNIN_FILE).write_text(
            json.dumps({"state": "ok", "since": stamp(self.now + timedelta(minutes=1))}), encoding="utf-8")
        self.later(6)                                            # inside the wait: a timeout keeps it
        self.check()
        self.assertEqual(len(self.engine.prompts), 1)


class SlotRetryTests(unittest.TestCase):
    """E-B11: a failed 08:00 run is tried again after its wait, while the slot is on time."""

    def check(self, now: datetime, catch_up: int = 3) -> SimpleNamespace:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return SimpleNamespace(now=now, cfg=SimpleNamespace(catch_up_hours=catch_up),
                               config=SimpleNamespace(data_dir=Path(tmp.name)))

    def entry(self, retry_at: datetime) -> dict:
        return {"due_key": "2026-12-08 08:00", "retry_slot": "2026-12-08 08:00", "retry_at": stamp(retry_at)}

    def test_retried_after_the_wait(self) -> None:
        eight = datetime(2026, 12, 8, 8, 0).astimezone()
        entry = self.entry(eight + timedelta(minutes=10))
        self.assertFalse(runner._Check.slot_retry(self.check(eight + timedelta(minutes=5)), entry))
        self.assertTrue(runner._Check.slot_retry(self.check(eight + timedelta(minutes=11)), entry))
        self.assertNotIn("retry_slot", entry)                    # a new failure sets it again

    def test_too_old_is_let_go(self) -> None:
        eight = datetime(2026, 12, 8, 8, 0).astimezone()
        entry = self.entry(eight + timedelta(minutes=10))
        self.assertFalse(runner._Check.slot_retry(self.check(eight + timedelta(hours=4)), entry))
        self.assertNotIn("retry_slot", entry)

    def test_a_newer_slot_is_not_a_retry(self) -> None:
        eight = datetime(2026, 12, 8, 8, 0).astimezone()
        entry = dict(self.entry(eight), due_key="2026-12-08 12:00")
        self.assertFalse(runner._Check.slot_retry(self.check(eight + timedelta(hours=4, minutes=5)), entry))


class RemakeTests(unittest.TestCase):
    def controller(self, origin: str, reason: str) -> SimpleNamespace:
        from briefing_reader import rundown_ui
        started = []
        made = SimpleNamespace(request=None, shown=SimpleNamespace(origin=origin, reason=reason))
        fake = SimpleNamespace(enabled=True, app=SimpleNamespace(_briefing=object()), _made={"k": made}, _running="",
                               key_of=lambda _b: "k", _request=lambda _b: "request",
                               _start=lambda key, request: started.append((key, request)))
        fake.started = started
        fake.remake = lambda: rundown_ui.RundownController.remake_fallback(fake)
        return fake

    def test_a_not_ready_fallback_is_made_again(self) -> None:
        fake = self.controller("fallback", "not_ready")
        self.assertTrue(fake.remake())
        self.assertEqual(fake.started, [("k", "request")])

    def test_claude_or_other_fallbacks_are_kept(self) -> None:
        for origin, reason in (("claude", ""), ("fallback", "limit"), ("fallback", "error"), ("fallback", "offline")):
            fake = self.controller(origin, reason)
            self.assertFalse(fake.remake())
            self.assertEqual(fake.started, [])


if __name__ == "__main__":
    unittest.main()
