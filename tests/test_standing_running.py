"""Tests for the "running now" signal of standing jobs (standing.running, standing_ui): the runner writes a small mark
when a job's Claude run starts and removes it when the run ends however it ends; the app reads the marks and believes
only a fresh one (its process alive, younger than the run's time limit, not from the future, readable); a crashed
check never leaves a run showing. Everything is in a temporary folder, the engine and the clock are fakes; no real
Claude Code, no Gmail, no real data folder."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from collections.abc import Callable

from briefing_reader.config import AskConfig, StandingConfig
from briefing_reader.standing import model, runner
from briefing_reader.standing.agents import AgentAnswer
from briefing_reader.standing.engine import StandingResult
from briefing_reader.standing.running import GRACE_S, RunningFiles, folder, pid_alive
from briefing_reader.standing.store import (AppState, Definitions, RunRequests, StandingFiles, read_json, stamp,
                                            write_json)
from tests.test_standing_model import AGENT, RULE
from tests.test_standing_runner import T0, Engine, Reader

JOB = "a-0000000000b1"
OTHER = "a-0000000000b2"


def files_in(path: Path) -> StandingFiles:
    return StandingFiles(path)


class FileTests(unittest.TestCase):
    """The marks themselves: written atomically, read back, and every unbelievable one left out."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.files = files_in(Path(tmp.name))
        self.alive_pids: set[int] = {os.getpid()}
        self.marks = RunningFiles(self.files, alive=lambda pid: pid in self.alive_pids)
        self.now = T0

    def path(self, job: str = JOB) -> Path:
        return folder(self.files) / f"{job}.json"

    def test_begin_writes_the_mark_and_end_removes_it(self) -> None:
        self.assertEqual(self.marks.active(self.now), frozenset())
        self.assertTrue(self.marks.begin(JOB, "agent", self.now, 90))
        data, problem = read_json(self.path())
        self.assertEqual(problem, "")
        self.assertEqual((data["job"], data["kind"], data["pid"], data["limit_s"]), (JOB, "agent", os.getpid(), 90))
        self.assertEqual(data["started"], stamp(self.now))
        self.assertEqual(self.marks.active(self.now), frozenset({JOB}))
        self.marks.end(JOB)
        self.assertFalse(self.path().exists())
        self.assertEqual(self.marks.active(self.now), frozenset())
        self.marks.end(JOB)                                            # already gone: nothing happens

    def test_the_mark_is_written_atomically_no_temporary_file_is_left(self) -> None:
        self.marks.begin(JOB, "agent", self.now, 90)
        self.marks.begin(OTHER, "rule", self.now, 90)
        names = sorted(entry.name for entry in os.scandir(folder(self.files)))
        self.assertEqual(names, [f"{JOB}.json", f"{OTHER}.json"])

    def test_a_job_id_that_is_not_one_is_never_written(self) -> None:
        for bad in ("", "../x", "a-12", "x-0000000000b1"):
            self.assertFalse(self.marks.begin(bad, "agent", self.now, 90))
        self.assertFalse(folder(self.files).exists())

    def test_a_mark_whose_process_is_gone_is_ignored(self) -> None:
        self.marks.begin(JOB, "agent", self.now, 90, pid=987654)       # not in alive_pids: the runner died
        self.assertEqual(self.marks.active(self.now), frozenset())

    def test_a_mark_older_than_the_run_limit_is_ignored_even_if_its_pid_lives(self) -> None:
        self.marks.begin(JOB, "agent", self.now, 90)
        self.assertEqual(self.marks.active(self.now + timedelta(seconds=90 + GRACE_S)), frozenset({JOB}))
        self.assertEqual(self.marks.active(self.now + timedelta(seconds=90 + GRACE_S + 1)), frozenset())

    def test_a_mark_from_the_future_or_a_damaged_one_is_ignored(self) -> None:
        self.marks.begin(JOB, "agent", self.now + timedelta(hours=2), 90)
        self.assertEqual(self.marks.active(self.now), frozenset())
        folder(self.files).mkdir(parents=True, exist_ok=True)
        self.path(OTHER).write_text("{not json", encoding="utf-8")
        self.assertEqual(self.marks.active(self.now), frozenset())
        write_json(self.path(OTHER), {"job": OTHER, "pid": os.getpid(), "started": "yesterday", "limit_s": 90})
        self.assertEqual(self.marks.active(self.now), frozenset())
        write_json(self.path(OTHER), {"job": JOB, "pid": os.getpid(), "started": stamp(self.now), "limit_s": 90})
        self.assertEqual(self.marks.active(self.now), frozenset())    # a mark under another job's name
        write_json(self.path(OTHER), {"job": OTHER, "pid": True, "started": stamp(self.now), "limit_s": 90})
        self.assertEqual(self.marks.active(self.now), frozenset())    # a pid that is not a number

    def test_active_only_reads_and_sweep_removes_the_stale_ones_only(self) -> None:
        self.marks.begin(JOB, "agent", self.now, 90)
        self.marks.begin(OTHER, "agent", self.now, 90, pid=987654)
        self.assertEqual(self.marks.active(self.now), frozenset({JOB}))
        self.assertTrue(self.path(OTHER).exists())                     # reading deleted nothing
        self.assertEqual(self.marks.sweep(self.now), 1)
        self.assertEqual((self.path(JOB).exists(), self.path(OTHER).exists()), (True, False))

    def test_a_missing_folder_is_no_marks(self) -> None:
        self.assertEqual(self.marks.active(self.now), frozenset())
        self.assertEqual(self.marks.sweep(self.now), 0)

    def test_pid_alive_tells_this_process_from_one_that_ended(self) -> None:
        self.assertTrue(pid_alive(os.getpid()))
        done = subprocess.Popen([sys.executable, "-I", "-c", "pass"])
        done.wait(timeout=60)
        self.assertFalse(pid_alive(done.pid))
        for bad in (0, -1, None, True, "12"):
            self.assertFalse(pid_alive(bad))                            # type: ignore[arg-type]


class ProbeEngine(Engine):
    """The engine of the runner tests, looking at the marks while a run is on."""

    def __init__(self, files: StandingFiles, clock: Callable[[], datetime]) -> None:
        super().__init__()
        self.files = files
        self.clock = clock
        self.seen: list[tuple[str, frozenset[str], dict[str, Any]]] = []
        self.raises: Exception | None = None
        self.marks = RunningFiles(files)

    def run(self, prompt: str, *, kind: str, model: str, timeout_s: float, read: Any, cancel: Any = None, **more: Any):
        active = self.marks.active(self.clock())
        data = {}
        for job in active:
            data, _problem = read_json(folder(self.files) / f"{job}.json")
        self.seen.append((kind, active, data or {}))
        if self.raises is not None:
            raise self.raises
        return super().run(prompt, kind=kind, model=model, timeout_s=timeout_s, read=read, cancel=cancel)


class RunnerTests(unittest.TestCase):
    """The runner writes the mark for the length of a Claude run and removes it however the run ends."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name)
        self.files = StandingFiles(self.data_dir)
        self.now = T0
        self.config = SimpleNamespace(data_dir=self.data_dir, standing=StandingConfig(enabled=True),
                                      ask=AskConfig(enabled=True), accounts={"personal": None})
        self.reader = Reader([])
        self.engine = ProbeEngine(self.files, lambda: self.now)
        self.rule = model.rule_from(dict(RULE, account="personal", tidy=None))
        Definitions(self.files).save([], [self.rule])
        AppState(self.files).set_consent(True)

    def check(self, origin: str = runner.ORIGIN_TASK) -> runner.CheckResult:
        deps = runner.Deps(readers={"personal": self.reader}, engine=self.engine, clock=lambda: self.now,
                           own=lambda: ["owner@example.com"])
        return runner.run_check(self.config, deps, origin=origin)

    def new_mail(self) -> None:
        from tests.test_standing_google import message

        self.check()                                                    # the first sight: a baseline
        self.now += timedelta(minutes=6)
        item = message(1, self.now - timedelta(minutes=1), body="Invoice 42 from Acme. Please pay $120.00 by Nov 20.")
        self.reader.messages[item["id"]] = item

    def marks(self) -> list[str]:
        try:
            return sorted(entry.name for entry in os.scandir(folder(self.files)))
        except FileNotFoundError:
            return []

    def test_a_rule_check_writes_its_mark_during_the_run_and_removes_it_after(self) -> None:
        self.new_mail()
        self.check()
        self.assertEqual(len(self.engine.seen), 1)
        kind, active, data = self.engine.seen[0]
        self.assertEqual((kind, active), ("rule", frozenset({RULE["id"]})))
        self.assertEqual((data["pid"], data["kind"], data["limit_s"]), (os.getpid(), "rule",
                                                                      self.config.standing.timeout_seconds))
        self.assertEqual(data["started"], stamp(self.now))
        self.assertEqual(self.marks(), [])                              # the run is over: no mark

    def test_an_agent_run_writes_its_mark_too(self) -> None:
        from tests.test_standing_google import message

        agent = model.agent_from(dict(AGENT, mail=[{"account": "personal", "query": "from:billing@acme.example"}],
                                      trigger={"kind": "time", "times": ["12:30"]}, calendar_days=0))
        Definitions(self.files).save([agent], [])
        self.check()                                                    # a baseline at 10:00
        self.now = T0.replace(hour=12, minute=31)
        item = message(1, self.now - timedelta(minutes=1), body="Invoice 42 from Acme.")
        self.reader.messages[item["id"]] = item
        self.check()                                                    # the mail mark's own baseline
        self.now = T0.replace(hour=12, minute=40)
        item = message(3, self.now - timedelta(minutes=1), body="Invoice 44 from Acme.")
        self.reader.messages[item["id"]] = item
        RunRequests(self.files).ask(agent.id)
        self.check()
        self.assertEqual([(kind, active) for kind, active, _data in self.engine.seen],
                         [("agent", frozenset({agent.id}))])
        self.assertEqual(self.marks(), [])

    def test_a_failed_run_and_a_run_that_raises_remove_their_mark(self) -> None:
        from briefing_reader.ask import stream

        self.new_mail()
        self.engine.next = [StandingResult(failure=stream.failure(stream.TIMEOUT, "timeout"))]
        self.check()
        self.assertEqual((len(self.engine.seen), self.marks()), (1, []))
        self.now += timedelta(minutes=runner.BACKOFF_MINUTES[0] + 1)      # past the failure's wait
        self.engine.raises = RuntimeError("the run broke")
        self.check()                                                    # the check goes on past one job's error
        self.assertEqual((len(self.engine.seen), self.marks()), (2, []))

    def test_a_mark_is_there_only_while_the_run_lasts_nothing_for_a_check_without_a_run(self) -> None:
        self.check()                                                    # a baseline: no Claude run
        self.assertEqual((self.engine.seen, self.marks()), ([], []))

    def test_a_check_removes_the_marks_of_a_check_that_died(self) -> None:
        marks = RunningFiles(self.files)
        marks.begin(OTHER, "agent", self.now - timedelta(hours=3), 90, pid=987654)
        self.assertTrue((folder(self.files) / f"{OTHER}.json").exists())
        self.check()
        self.assertEqual(self.marks(), [])


if __name__ == "__main__":
    unittest.main()
