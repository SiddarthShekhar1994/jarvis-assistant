"""Tests for briefing_reader.ask.backup: the reachability check (a fake connect: nothing is connected to), how long a
failure of Claude's is remembered, the words for Ask's own limit, and the capped calendar read."""

from __future__ import annotations

import os
import socket
import threading
import time
import unittest
from datetime import timedelta
from typing import Any
from unittest import mock

from briefing_reader import live
from briefing_reader.ask import backup
from briefing_reader.ask import stream as st
from briefing_reader.ask.usage import LIMIT_DAY, LIMIT_HOUR, CapCheck
from tests.ask_fakes import NOW


class Socket:
    def close(self) -> None:
        pass


def settle(reach: backup.Reach, want: bool, seconds: float = 2.0) -> bool:
    until = time.monotonic() + seconds
    while reach() is not want and time.monotonic() < until:
        time.sleep(0.01)
    return reach() is want


def failed(kind: str, *, detail: str = "", started: bool = True, limit: Any = None) -> st.RunResult:
    return st.RunResult(failure=st.failure(kind, detail), started=started, limit=limit)


class AddressTests(unittest.TestCase):
    def test_claudes_server_or_the_proxy(self) -> None:
        self.assertEqual(backup.reach_address({}), ("api.anthropic.com", 443))
        for proxy, address in (("http://proxy.example:3128", ("proxy.example", 3128)),
                               ("proxy.example:8080", ("proxy.example", 8080)),
                               ("https://proxy.example", ("proxy.example", 443)),
                               ("http://proxy.example", ("proxy.example", 80))):
            self.assertEqual(backup.reach_address({"https_proxy": proxy}), address)
        self.assertIsNone(backup.reach_address({"HTTPS_PROXY": "http://proxy.example:notaport"}))
        same = "http://proxy.example:3128"
        self.assertEqual(backup.reach_address({"HTTPS_PROXY": same, "HTTP_PROXY": same}), ("proxy.example", 3128))
        for other in ({"HTTP_PROXY": same}, {"ALL_PROXY": same}, {"HTTPS_PROXY": same, "NO_PROXY": "anthropic.com"},
                      {"HTTPS_PROXY": same, "HTTP_PROXY": "http://other.example:1"}):
            self.assertIsNone(backup.reach_address(other))           # another way out: nothing is said to be down

    def test_the_backup_is_not_asked_at_every_look(self) -> None:
        asked: list[int] = []
        reach = backup.Reach(lambda: {}, ready=lambda: bool(asked.append(1)))
        self.assertEqual((reach.may_stop(), reach.may_stop(), len(asked)), (False, False, 1))
        reach.begin().may_stop()
        self.assertEqual(len(asked), 2)

    def test_a_no_from_the_backup_holds_a_few_seconds_and_a_yes_for_the_run(self) -> None:
        answers, now = [False, True], [100.0]
        reach = backup.Reach(lambda: {}, ready=lambda: answers.pop(0), clock=lambda: now[0])
        self.assertFalse(reach.may_stop())
        now[0] += backup.MAY_AGAIN_S - 0.1
        self.assertFalse(reach.may_stop())
        now[0] += 0.2
        self.assertTrue(reach.may_stop())                       # Ollama was only slow to say
        now[0] += 60
        self.assertTrue(reach.may_stop())
        self.assertEqual(answers, [])

    def test_a_timeout_while_claude_was_answering_is_not_down(self) -> None:
        down = backup.DownMemory(lambda: NOW)
        down.note(st.RunResult(failure=st.failure(st.TIMEOUT, st.TIMEOUT_WORKING)))
        self.assertIsNone(down.active())
        down.note(st.RunResult(failure=st.failure(st.TIMEOUT, "timeout")))
        self.assertIsNotNone(down.active())

    def test_an_error_after_claude_wrote_something_is_not_down(self) -> None:
        down = backup.DownMemory(lambda: NOW)
        down.note(st.RunResult(failure=st.failure(st.ERROR), stats=st.RunStats(output_tokens=12)))
        self.assertIsNone(down.active())
        down.note(st.RunResult(failure=st.failure(st.ERROR), stats=st.RunStats()))
        self.assertEqual(down.active()[0], st.ERROR)


class ReachTests(unittest.TestCase):
    def reach(self, connect: Any, env: dict | None = None, clock: Any = time.monotonic) -> backup.Reach:
        return backup.Reach(lambda: env or {}, connect=connect, clock=clock).begin()

    def test_two_failed_tries_say_unreachable(self) -> None:
        tries: list[tuple] = []

        def refused(address: Any, timeout: float) -> Any:
            tries.append((address, timeout))
            raise OSError("no network")

        reach = self.reach(refused)
        self.assertEqual(tries, [])                              # nothing before it is asked
        self.assertFalse(reach())
        self.assertTrue(settle(reach, True))
        self.assertEqual(tries, [(("api.anthropic.com", 443), 2.0)] * 2)

    def test_one_connect_is_enough(self) -> None:
        connected = threading.Event()

        def fine(address: Any, timeout: float) -> Any:
            connected.set()
            return Socket()

        reach = self.reach(fine, {"HTTPS_PROXY": "http://proxy.example:3128"})
        self.assertFalse(reach())
        self.assertTrue(connected.wait(2))
        time.sleep(0.05)
        self.assertFalse(reach())

    def test_a_hung_name_lookup_is_unreachable_after_four_seconds(self) -> None:
        release, now = threading.Event(), [100.0]
        self.addCleanup(release.set)

        def hung(address: Any, timeout: float) -> Any:
            release.wait(5)
            raise OSError("late")

        reach = self.reach(hung, clock=lambda: now[0])
        self.assertFalse(reach())
        now[0] += 3.9
        self.assertFalse(reach())
        now[0] += 0.2
        self.assertTrue(reach())

    def test_no_real_connection_under_the_test_guard(self) -> None:
        with mock.patch.dict(os.environ, {backup.TEST_GUARD_ENV: "1"}), \
                mock.patch.object(socket, "create_connection", side_effect=AssertionError("a connection")):
            reach = backup.Reach(lambda: {}, clock=iter(range(0, 1000, 100)).__next__)
            self.assertEqual([reach(), reach(), reach()], [False, False, False])

    def test_an_answer_from_an_unreachable_server_ends_the_trust(self) -> None:
        def refused(address: Any, timeout: float) -> Any:
            raise OSError("no")

        reach = self.reach(refused)
        reach()
        self.assertTrue(settle(reach, True))
        reach.answered(failed(st.OFFLINE))                       # stopped, as it said: still trusted
        self.assertTrue(reach.trusted)
        reach.begin()
        reach.answered(st.RunResult())                           # this run never asked: says nothing
        self.assertTrue(reach.trusted)
        reach()
        self.assertTrue(settle(reach, True))
        with self.assertLogs("briefing_reader", level="INFO"):
            reach.answered(st.RunResult())
        self.assertFalse(reach.trusted)
        self.assertEqual([reach.begin()(), reach(), reach()], [False, False, False])


class DownMemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = NOW
        self.down = backup.DownMemory(lambda: self.now)

    def held_for(self, result: st.RunResult, seconds: float) -> None:
        self.now = NOW
        self.down.clear()
        self.down.note(result)
        self.now = NOW + timedelta(seconds=seconds - 1)
        self.assertEqual(self.down.active(), (result.failure.kind, result.failure.message), result.failure.kind)
        self.now = NOW + timedelta(seconds=seconds)
        self.assertIsNone(self.down.active(), result.failure.kind)

    def test_thirty_seconds_after_claude_could_not_be_used(self) -> None:
        for kind in (st.OFFLINE, st.TIMEOUT, st.ERROR, st.SERVER_BUSY, st.NOT_SIGNED_IN):
            self.held_for(failed(kind), 30)
        self.held_for(failed(st.GUARD, detail=st.NO_INIT), 30)

    def test_a_plan_limit_until_its_reset_at_most_five_minutes(self) -> None:
        self.held_for(failed(st.LIMIT, limit=st.LimitSignal(False, NOW + timedelta(seconds=90))), 90)
        self.held_for(failed(st.LIMIT, limit=st.LimitSignal(False, NOW + timedelta(hours=3))), 300)
        self.held_for(failed(st.LIMIT), 300)
        self.down.clear()
        self.now = NOW
        self.down.note(failed(st.LIMIT, limit=st.LimitSignal(False, NOW - timedelta(seconds=1))))
        self.assertIsNone(self.down.active())

    def test_never_for_an_answer_that_came(self) -> None:
        for result in (failed(st.GARBLED), failed(st.SCHEMA_RETRIES), failed(st.MAX_TURNS), failed(st.CANCELLED),
                       failed(st.GUARD, detail="tools"), failed(st.ERROR, started=False)):
            self.down.note(result)
            self.assertIsNone(self.down.active(), result.failure.kind)

    def test_a_good_run_clears_it_and_a_modes_failure_never_sets_it(self) -> None:
        self.down.note(failed(st.ERROR), mark=False)
        self.assertIsNone(self.down.active())
        self.down.note(failed(st.ERROR))
        self.down.note(st.RunResult(), mark=False)
        self.assertIsNone(self.down.active())

    def test_a_clock_set_back_forgets_it(self) -> None:
        self.down.note(failed(st.ERROR))
        self.now = NOW - timedelta(hours=1)
        self.assertIsNone(self.down.active())


class CapsWordsTests(unittest.TestCase):
    def test_which_limit_and_when_it_frees_up(self) -> None:
        hour = CapCheck(False, 0, 10, "full", NOW + timedelta(minutes=45), limit=LIMIT_HOUR)
        self.assertEqual(backup.caps_words(hour, 20, 60, NOW),
                         "this hour's 20 Ask runs are used up; Claude is back at 10:15 AM")
        day = CapCheck(False, 5, 0, "full", NOW + timedelta(hours=22), limit=LIMIT_DAY)
        self.assertEqual(backup.caps_words(day, 20, 60, NOW),
                         "today's 60 Ask runs are used up; Claude is back at Thu 7:30 AM")
        self.assertEqual(backup.caps_words(CapCheck(False, 0, 0, held=True), 20, 60, NOW), "")
        self.assertEqual(backup.caps_words(None, 20, 60, NOW), "")


class CappedReadTests(unittest.TestCase):
    def test_in_time(self) -> None:
        self.assertEqual(backup.capped(lambda: 7, 2.0), 7)

    def test_too_slow_failed_or_cancelled(self) -> None:
        release = threading.Event()
        self.addCleanup(release.set)
        began = time.monotonic()
        self.assertIsNone(backup.capped(lambda: release.wait(5), 0.2))
        self.assertLess(time.monotonic() - began, 1.5)
        with self.assertLogs("briefing_reader", level="INFO"):
            self.assertIsNone(backup.capped(lambda: 1 / 0, 2.0))
        cancel = threading.Event()
        cancel.set()
        began = time.monotonic()
        self.assertIsNone(backup.capped(lambda: release.wait(5), 5.0, cancel))
        self.assertLess(time.monotonic() - began, 1.0)

    def test_a_shut_gate_takes_nothing(self) -> None:
        stream_ = live.LiveStream(keep_text=True)
        gate = backup.Gate(stream_.task(live.TASK_ASK, "request"))
        self.assertTrue(gate.enabled)
        step = gate.step(live.CALENDAR_READ, "Calendar")
        step.field("Window", "today")
        gate.shut()
        step.field("work", "3 events")
        step.done(live.STATUS_OK)
        gate.step(live.CALENDAR_READ, "Again").field("x", "y")
        steps = stream_.snapshot()[0].steps
        self.assertEqual([(found.title, [field.label for field in found.fields], found.status) for found in steps],
                         [("Calendar", ["Window"], live.STATUS_RUNNING)])


class WhileReachableTests(unittest.TestCase):
    """A Google read before Claude's run: given up on only when Claude can't be reached and this PC can answer."""

    def setUp(self) -> None:
        self.release = threading.Event()
        self.addCleanup(self.release.set)
        patch = mock.patch.multiple(backup, READ_FROM_S=0.1, READ_STOP_S=0.4)
        patch.start()
        self.addCleanup(patch.stop)

    def reach(self, *, up: bool = False, ready: bool = True) -> backup.Reach:
        def connect(address: Any, timeout: float) -> Socket:
            if up:
                return Socket()
            raise OSError("no route")

        return backup.Reach(lambda: {}, ready=lambda: ready, connect=connect)

    def test_a_result_and_an_exception_pass_through(self) -> None:
        self.assertEqual(backup.while_reachable(lambda: 7, self.reach()), 7)
        with self.assertRaises(ZeroDivisionError):
            backup.while_reachable(lambda: 1 / 0, self.reach())

    def test_a_hung_read_is_given_up_on_when_claude_cant_be_reached(self) -> None:
        began = time.monotonic()
        with self.assertRaises(backup.GaveUp):
            backup.while_reachable(lambda: self.release.wait(10), self.reach())
        self.assertLess(time.monotonic() - began, 3.0)

    def test_a_slow_read_is_waited_for_while_claude_answers_or_nothing_else_can(self) -> None:
        for reach in (self.reach(up=True), self.reach(ready=False)):
            self.assertEqual(backup.while_reachable(lambda: self.release.wait(0.6) or "read", reach), "read")

    def test_a_read_that_is_only_slow_is_kept(self) -> None:        # unreachable at 0.1 s, the read done before 0.4 s
        self.assertEqual(backup.while_reachable(lambda: self.release.wait(0.25) or "read", self.reach()), "read")
        self.assertEqual(backup.READ_STOP_S, 0.4)

    def test_a_hung_read_is_given_up_on_once_a_busy_backup_says_it_can_answer(self) -> None:
        answers = [False, True]                                     # Ollama too slow to say the first time
        reach = self.reach()
        reach._ready = lambda: answers.pop(0)
        with mock.patch.object(backup, "MAY_AGAIN_S", 0.3), self.assertRaises(backup.GaveUp):
            backup.while_reachable(lambda: self.release.wait(5), reach)
        self.assertEqual(answers, [])

    def test_a_slow_backup_holds_up_neither_cancel_nor_a_read_that_ends(self) -> None:
        reach = self.reach()
        reach._ready = lambda: not self.release.wait(3)             # Ollama is slow to say
        read = threading.Event()
        threading.Timer(1.1, read.set).start()                      # asked at 0.4 s, the calendar comes at 1.1 s
        self.assertEqual(backup.while_reachable(lambda: read.wait(10) and "read", reach), "read")
        cancel, began = threading.Event(), time.monotonic()
        threading.Timer(1.1, cancel.set).start()
        with self.assertRaises(backup.GaveUp):
            backup.while_reachable(lambda: self.release.wait(10), reach, cancel)
        self.assertLess(time.monotonic() - began, 2.5)

    def test_a_read_that_ends_as_the_backup_says_yes_is_kept(self) -> None:
        reach, read = self.reach(), threading.Event()
        reach._ready = lambda: read.set() or not self.release.wait(0.3)
        self.assertEqual(backup.while_reachable(lambda: read.wait(10) and "read", reach), "read")

    def test_after_a_no_the_network_is_tried_again_too(self) -> None:
        up, answers = [False], [False, True]

        def connect(address: Any, timeout: float) -> Socket:
            if up[0]:
                return Socket()
            raise OSError("no route")

        def ready() -> bool:
            up[0] = True                                            # it comes back while the backup says no
            return answers.pop(0)

        reach = backup.Reach(lambda: {}, ready=ready, connect=connect)
        with mock.patch.object(backup, "MAY_AGAIN_S", 0.2):
            self.assertEqual(backup.while_reachable(lambda: self.release.wait(1.5) or "read", reach), "read")
        self.assertEqual(answers, [True])

    def test_each_read_asks_afresh(self) -> None:
        up = [True]

        def connect(address: Any, timeout: float) -> Socket:
            if up[0]:
                return Socket()
            raise OSError("no route")

        reach = backup.Reach(lambda: {}, connect=connect)
        self.assertEqual(backup.while_reachable(lambda: self.release.wait(0.5) or "read", reach), "read")
        up[0] = False                                               # the network goes between two reads
        with self.assertRaises(backup.GaveUp):
            backup.while_reachable(lambda: self.release.wait(5), reach)

    def test_cancel_ends_the_wait(self) -> None:
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(backup.GaveUp):
            backup.while_reachable(lambda: self.release.wait(10), self.reach(up=True), cancel)


if __name__ == "__main__":
    unittest.main()
