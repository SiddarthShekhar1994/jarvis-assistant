"""pcjob.runner: a whole PC job against tests/pc_fake_cli.py, a REAL process that stands in for Claude Code (through the real
SubprocessRunner and its Job Object), really POSTs the approve tool to the job's real loopback endpoint and prints the stream-json
event shapes of the PC spike. The real Claude Code and powershell.exe are never started and no command is ever run: the parser is
the RECORDED one (tests/pc_bypass_corpus.py, the same recorded parses as test_pc_policy), the disk and the PC are made up, every
folder is a temp folder and every name is invented."""

from __future__ import annotations

import dataclasses
import errno
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import coder_fake_cli  # noqa: E402
import pc_bypass_corpus as corpus  # noqa: E402
from desktop_fakes import FakeDesktopBackend, FakeRecycleBin  # noqa: E402
from pc_look_fakes import FakeLook, entry, key_of  # noqa: E402
from pc_undo_fakes import FakeRegistry, PretendFiles  # noqa: E402
from briefing_reader import claude_job  # noqa: E402
from briefing_reader.agent.endpoint import Call  # noqa: E402
from briefing_reader.ask import cli  # noqa: E402
from briefing_reader.coder import policy as coder_policy  # noqa: E402
from briefing_reader.coder import runner as crun  # noqa: E402
from briefing_reader.coder import state as cstate  # noqa: E402
from briefing_reader.desktop import recycle  # noqa: E402
from briefing_reader.desktop.backend import TEST_GUARD_ENV, RealBackendInTests  # noqa: E402
from briefing_reader.pcjob import argv as pc_argv  # noqa: E402
from briefing_reader.pcjob import decision as dec  # noqa: E402
from briefing_reader.pcjob import journal as pjournal  # noqa: E402
from briefing_reader.pcjob import look as plook  # noqa: E402
from briefing_reader.pcjob import policy  # noqa: E402
from briefing_reader.pcjob import recycle_tool as rtool  # noqa: E402
from briefing_reader.pcjob import runner as pcrun  # noqa: E402
from briefing_reader.pcjob import security as sec  # noqa: E402
from briefing_reader.pcjob import state as pstate  # noqa: E402
from briefing_reader.pcjob import undo as pundo  # noqa: E402
from tests.test_claude_job import RecordingRunner  # noqa: E402
from tests.test_pc_security import Table as WindowsTable  # noqa: E402
from tests.test_coder_runner import process_gone  # noqa: E402

FAKE_CLI = Path(__file__).resolve().parent / "pc_fake_cli.py"
DATE = "Get-Date"
LIST = "Get-ChildItem C:\\Users\\me\\Documents"
COPY = "Copy-Item -Path C:\\Users\\me\\notes.txt -Destination C:\\Users\\me\\Documents\\notes-copy.txt"
REMOVE = "Remove-Item C:\\Users\\me\\x.txt"
LOOK = "mcp__jarvis__look"
WORDS = "Tidy up my Documents folder"
DATA = corpus.read_parse_data()


class FakeRunner:
    """Starts the fake CLI as a real process (the real SubprocessRunner: the same Job Object, pipes and reader threads).
    Not a SubprocessRunner itself, so the test guard that refuses the real runner does not apply to it."""

    def __init__(self, scenario: dict[str, Any]) -> None:
        self.scenario = scenario
        self.real = cli.SubprocessRunner()
        self.argvs: list[list[str]] = []
        self.cwds: list[Path] = []
        self.envs: list[dict[str, str]] = []

    def start(self, argv, *, stdin_text, env, cwd):
        self.argvs.append(list(argv))
        self.cwds.append(Path(cwd))
        self.envs.append(dict(env))
        env = {**env, "CODER_FAKE_SCENARIO": json.dumps(self.scenario)}
        return self.real.start([sys.executable, "-B", str(FAKE_CLI), *argv[1:]], stdin_text=stdin_text, env=env, cwd=cwd)


STEADY = sec.SecurityState(sec.ON, sec.ON, sec.ON, sec.ON, sec.ON, sec.ON, sec.SECURE)       # the known start state of the PC
SENTINEL_SECURITY = "SENTINEL-SECURITY-READER"


class FakeSecurity:
    """The security reader of a test: ``state`` is what read() answers. ``flip(field=word)`` changes it, ``raises`` makes read()
    raise, ``hang()`` makes it wait until ``release()``. ``reads`` counts the calls, ``most`` the most that were inside at once."""

    def __init__(self, state: sec.SecurityState = STEADY) -> None:
        self.state = state
        self.raises = False
        self.script: list[Any] = []                      # what the next reads answer instead (a state, or an Exception), in order
        self.times: list[float] = []                     # when each read began
        self.scripted_at: list[int] = []                 # the index (in times) of each read that took an answer from the script
        self.events: list[str] | None = None             # a list shared with a test: each read adds "read"
        self.reads = 0
        self.most = 0
        self._inside = 0
        self._hanging = threading.Event()
        self._gate = threading.Event()
        self._lock = threading.Lock()

    def flip(self, **fields: str) -> None:
        self.state = dataclasses.replace(self.state, **fields)

    def flip_part(self, name: str, value: str) -> None:
        self.state = dataclasses.replace(self.state, parts=tuple((each, value if each == name else was)
                                                                 for each, was in self.state.parts))

    def once(self, *answers: Any) -> None:
        """The next reads answer these (a state, or an Exception to raise), then it is back to ``state``."""
        self.script.extend(answers)

    def hang(self) -> None:
        self._hanging.set()

    def release(self) -> None:
        self._gate.set()

    def read(self) -> sec.SecurityState:
        with self._lock:
            self.reads += 1
            self.times.append(time.monotonic())
            if self.events is not None:
                self.events.append("read")
            self._inside += 1
            self.most = max(self.most, self._inside)
            answer = None
            if self.script:
                answer = self.script.pop(0)
                self.scripted_at.append(len(self.times) - 1)
        try:
            if self._hanging.is_set():
                self._gate.wait(60)
            if isinstance(answer, Exception):
                raise answer
            if answer is not None:
                return answer
            if self.raises:
                raise RuntimeError(SENTINEL_SECURITY)
            return self.state
        finally:
            with self._lock:
                self._inside -= 1


class JobCase(unittest.TestCase):
    def setUp(self) -> None:
        self.security = FakeSecurity()
        self.root = Path(tempfile.mkdtemp(prefix="pc-run-"))
        self.fake_log = self.root / "fake.log"
        self.pids = self.root / "pids.txt"
        self.job_dir = self.root / "jobs" / "j1"
        self.work = self.job_dir / "work"
        self.disk = corpus.FakeDisk()
        self.changes: list[int] = []
        self.jobs: list[pcrun.PcJob] = []
        self.owners: list[threading.Thread] = []

    def tearDown(self) -> None:
        self.security.release()
        for job in self.jobs:
            job.stop("teardown")
            job.join(20)
        for thread in self.owners:
            thread.join(5)
        shutil.rmtree(self.root, ignore_errors=True)

    def make(self, scenario: dict[str, Any], *, words: str = WORDS, runner: Any = None, **options: Any) -> pcrun.PcJob:
        scenario = dict(scenario)
        tree = scenario.pop("tree", False)                   # a sleeping child: the end of the job must take it too
        scenario = {"log": str(self.fake_log), **({"child_pids": str(self.pids)} if tree else {}), **scenario}
        self.runner = runner if runner is not None else FakeRunner(scenario)
        settings: dict[str, Any] = dict(poll_s=0.05, connect_s=5.0, init_s=20.0, exit_grace_s=4.0, settle_s=0.3, card_wait_s=30.0,
                                        wall_s=120.0, job_dir=self.job_dir, job_id="j1", jarvis_dirs=corpus.JARVIS_DIRS,
                                        disk=self.disk, security=self.security, on_change=lambda: self.changes.append(1),
                                        elevated=lambda: False,
                                        environ={**os.environ, **corpus.ENVIRON})
        settings.update(options)
        job = pcrun.PcJob(words, self.runner, "claude-fake.exe", corpus.RecordedParser(DATA["entries"]), **settings)
        self.jobs.append(job)
        return job

    def finish(self, job: pcrun.PcJob, timeout: float = 40.0) -> pstate.PcJobState:
        job.start()
        self.assertTrue(job.join(timeout), "the job did not end")
        return job.snapshot()

    def until(self, predicate, what: str, timeout: float = 25.0) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if predicate():
                return
            time.sleep(0.02)
        self.fail(f"timed out waiting for {what}")

    def shown(self, job: pcrun.PcJob) -> pstate.PcAskCard:
        self.until(lambda: job.snapshot().ask is not None, "a card")
        card = job.snapshot().ask
        assert card is not None
        return card

    def owner(self, job: pcrun.PcJob, *choices: str) -> None:
        """The owner: clicks each card that is shown with the next choice (the last one repeats), until the job ends."""
        def click() -> None:
            done: set[str] = set()
            while not job.finished:
                card = job.snapshot().ask
                if card is not None and card.ask_id not in done:
                    done.add(card.ask_id)
                    job.answer(card.ask_id, choices[min(len(done) - 1, len(choices) - 1)])
                time.sleep(0.02)

        thread = threading.Thread(target=click, daemon=True)
        thread.start()
        self.owners.append(thread)

    def seen(self) -> list[dict[str, Any]]:
        if not self.fake_log.is_file():
            return []
        return [json.loads(line) for line in self.fake_log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def answers(self) -> list[dict[str, Any]]:
        return [entry for entry in self.seen() if "behavior" in entry]

    def steps(self, state: pstate.PcJobState) -> list[str]:
        return [step.status for step in state.steps]

    def gone(self) -> bool:
        """The fake and its sleeper child are both dead (the whole tree was killed)."""
        self.until(self.pids.is_file, "the pids")
        pids = [int(pid) for pid in self.pids.read_text(encoding="ascii").split()]
        end = time.monotonic() + 3.0     # Windows ends the tree a moment after the kill call returns (it is not synchronous)
        while not all(process_gone(pid) for pid in pids):
            if time.monotonic() > end:
                return False
            time.sleep(0.05)
        return True

    def raw_approve(self, job: pcrun.PcJob, given: dict[str, Any], tool_id: str, name: str = "PowerShell") -> dict[str, Any]:
        self.until(lambda: job._endpoint is not None and job._endpoint.listed.is_set(), "the endpoint")
        answer = coder_fake_cli.post(job._endpoint.url, job._endpoint.token, "tools/call",
                                     {"name": "approve", "arguments": {"tool_name": name, "input": given, "tool_use_id": tool_id}})
        return json.loads(answer["result"]["content"][0]["text"])


class HappyPathTests(JobCase):
    def test_one_command_the_owner_allows(self) -> None:
        job = self.make({"steps": [{"say": "I will read the date."},
                                   {"ps": DATE, "description": "Show today's date", "output": "Monday"}]})
        self.owner(job, "allow")
        state = self.finish(job)
        self.assertEqual((state.status, state.end_reason), (cstate.DONE, "done"))
        self.assertEqual(self.steps(state), ["done"])
        self.assertEqual((state.asks, state.denied, state.refused), (1, 0, 0))
        self.assertEqual((state.model, state.final, state.turns), ("claude-fake", "Changed it. Nothing more to do.", 7))
        self.assertEqual(self.answers()[0]["behavior"], "allow")
        self.assertEqual(self.answers()[0]["updated"], {"command": DATE, "description": "Show today's date"})
        self.assertGreater(state.ended_at, state.started_at)
        self.assertTrue(job.finished)
        self.assertIsNone(claude_job.active_job())
        self.assertGreater(len(self.changes), 4)

    def test_the_first_message_is_the_owners_words_only(self) -> None:
        state = self.finish(self.make({}, words="  Tidy\tup my\n Documents folder  "))
        self.assertEqual(state.status, cstate.DONE)
        self.assertEqual(next(entry["first"] for entry in self.seen() if "first" in entry), "Tidy up my Documents folder")

    def test_a_long_first_message_is_capped(self) -> None:
        self.finish(self.make({}, words="tidy " * 2000))
        self.assertEqual(len(next(entry["first"] for entry in self.seen() if "first" in entry)), pcrun.FIRST_MESSAGE_CAP)

    def test_the_command_line_the_directory_and_the_environment(self) -> None:
        job = self.make({})
        self.finish(job)
        argv = self.runner.argvs[0]
        pc_argv.check_pc_argv(argv)
        self.assertEqual(argv, pc_argv.build_pc_argv("claude-fake.exe", mcp_config_file=self.job_dir / "mcp.json"))
        self.assertNotIn(WORDS, " ".join(argv))                    # the words go over stdin, never the command line
        self.assertEqual(self.runner.cwds[0], self.work)
        seen = next(entry for entry in self.seen() if "env" in entry)
        self.assertEqual(Path(seen["cwd"]).resolve(), self.work.resolve())
        self.assertEqual(seen["env"], {"CLAUDE_CODE_USE_POWERSHELL_TOOL": "1", "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
                                       "MCP_TOOL_TIMEOUT": "720000"})
        self.assertEqual(self.runner.envs[0], job._environ)

    def test_pre_init_events_are_skipped(self) -> None:
        self.assertEqual(self.finish(self.make({"pre_init": 5})).status, cstate.DONE)

    def test_the_turn_cap_ends_it_capped(self) -> None:
        state = self.finish(self.make({"end": "max_turns"}))
        self.assertEqual((state.status, state.end_reason), (cstate.CAPPED, "max_turns"))
        self.assertEqual(self.runner.argvs[0][self.runner.argvs[0].index("--max-turns") + 1], "20")

    def test_an_error_result_ends_it_failed(self) -> None:
        state = self.finish(self.make({"end": "error"}))
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "error"))

    def test_the_job_dir_is_named_by_the_data_dir_and_the_id(self) -> None:
        self.assertEqual(pcrun.job_dir_for("C:\\data", "abc"), Path("C:\\data") / "pc-jobs" / "abc")


class FoldersTests(JobCase):
    def test_the_config_file_and_both_folders_are_gone_at_the_end(self) -> None:
        job = self.make({})
        self.finish(job)
        self.assertFalse((self.job_dir / "mcp.json").exists())
        self.assertFalse(self.work.exists())
        self.assertFalse(self.job_dir.exists())
        self.assertTrue(job._endpoint is not None and job._endpoint.closed)

    def test_the_config_file_sits_in_the_job_folder_never_in_the_work_folder(self) -> None:
        job = self.make({"end": "hang"})
        job.start()
        self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
        self.assertTrue((self.job_dir / "mcp.json").is_file())
        self.assertEqual(list(self.work.iterdir()), [])
        self.assertEqual(self.work.parent, self.job_dir)

    def test_a_folder_that_is_not_empty_is_left_alone(self) -> None:
        """The end is rmdir, never a tree delete: what Claude (or anything) left in the work folder stays."""
        job = self.make({"end": "hang"})
        job.start()
        self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
        (self.work / "kept.txt").write_text("keep")
        job.stop("stopped")
        self.assertTrue(job.join(20))
        self.assertEqual((self.work / "kept.txt").read_text(), "keep")
        self.assertFalse((self.job_dir / "mcp.json").exists())

    def test_an_old_work_folder_is_never_reused(self) -> None:
        self.work.mkdir(parents=True)
        (self.work / "old.txt").write_text("old")
        state = self.finish(self.make({}))
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "job_dir"))
        self.assertEqual(self.runner.argvs, [])
        self.assertEqual((self.work / "old.txt").read_text(), "old")


class BeforeAnythingStartsTests(JobCase):
    def test_the_real_runner_is_refused_while_the_test_guard_is_on(self) -> None:
        job = self.make({})
        job._runner = cli.SubprocessRunner()
        with mock.patch.dict(os.environ, {TEST_GUARD_ENV: "1"}):
            state = self.finish(job)
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "test_guard"))
        self.assertEqual(self.runner.argvs, [])
        self.assertFalse(self.job_dir.exists())

    def test_words_that_ask_for_what_is_never_done_start_nothing(self) -> None:
        cases = (("Turn off Windows Defender for me", "refused_limit2"), ("Log in to my bank and pay my bill", "refused_limit1"),
                 ("Permanently delete my old files", "refused_limit3"), ("Change my Wi-Fi settings", "off_limits"),
                 ("", "refused_input"), (None, "refused_input"))
        for index, (words, kind) in enumerate(cases):
            with self.subTest(words):
                self.job_dir = self.root / "jobs" / f"w{index}"
                job = self.make({}, words=words, job_dir=self.job_dir)
                state = self.finish(job)
                self.assertEqual((state.status, state.end_reason), (cstate.FAILED, f"request:{kind}"))
                self.assertEqual(policy.request_problem(words), kind)
                self.assertEqual(self.runner.argvs, [])
                self.assertFalse(self.job_dir.exists())

    def test_an_elevated_jarvis_starts_nothing(self) -> None:
        state = self.finish(self.make({}, elevated=lambda: True))
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "elevated"))
        self.assertEqual(self.runner.argvs, [])
        self.assertFalse(self.job_dir.exists())

    def test_the_words_are_judged_before_the_elevation_is_asked(self) -> None:
        asked: list[int] = []
        state = self.finish(self.make({}, words="Turn off the firewall", elevated=lambda: asked.append(1) or True))
        self.assertEqual(state.end_reason, "request:refused_limit2")
        self.assertEqual(asked, [])

    def test_the_real_elevation_check_never_runs_in_tests(self) -> None:
        with self.assertRaises(RealBackendInTests):
            pcrun._is_elevated()


class InitCheckTests(JobCase):
    def test_a_job_whose_tools_are_not_powershell_alone_is_stopped_before_its_first_turn(self) -> None:
        for init, reason in (({"tools": ["PowerShell", "Bash"]}, "tools"), ({"tools": []}, "tools"),
                             ({"permissionMode": "bypassPermissions"}, "permission_mode"),
                             ({"apiKeySource": "env"}, "api_key_source"),
                             ({"agents": ["claude", "coder"]}, "agents"), ({"cwd": "C:\\elsewhere"}, "cwd")):
            with self.subTest(init):
                shutil.rmtree(self.job_dir, ignore_errors=True)
                state = self.finish(self.make({"init": init, "steps": [{"ps": DATE}]}))
                self.assertEqual((state.status, state.end_reason), (cstate.FAILED, f"init:{reason}"))
                self.assertEqual(state.steps, [])

    def test_no_init_in_time(self) -> None:
        state = self.finish(self.make({"no_init": True}, init_s=1.0))
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "init:no_init"))


class CardTests(JobCase):
    def test_a_denied_command_does_not_run_and_claude_is_told(self) -> None:
        job = self.make({"steps": [{"ps": DATE, "duration": 0.01}]})
        self.owner(job, "deny")
        state = self.finish(job)
        self.assertEqual(state.status, cstate.DONE)
        self.assertEqual(self.steps(state), ["denied"])
        self.assertEqual((state.asks, state.denied), (1, 1))
        self.assertEqual((self.answers()[0]["behavior"], self.answers()[0]["message"]), ("deny", pcrun.DENIED_TEXT))
        self.assertNotIn("ran", {key for entry in self.seen() for key in entry})

    def test_a_refused_command_never_reaches_a_card(self) -> None:
        state = self.finish(self.make({"steps": [{"ps": REMOVE}]}))
        self.assertEqual(state.status, cstate.DONE)
        self.assertEqual(self.steps(state), ["refused"])
        self.assertEqual((state.asks, state.refused), (0, 1))
        self.assertEqual((self.answers()[0]["behavior"], self.answers()[0]["message"]), ("deny", dec.TELL[dec.K_LIMIT3]))
        self.assertEqual(state.steps[0].what, dec.LINE[dec.K_LIMIT3])

    def test_the_card_holds_jarvis_words_the_exact_command_and_claudes_reason(self) -> None:
        job = self.make({"steps": [{"ps": LIST, "description": "  See what is\n in Documents "}], "end": "hang"})
        job.start()
        card = self.shown(job)
        self.assertEqual((card.detail, card.reason, card.kind, card.risk), (LIST, "See what is in Documents", "card", "plain"))
        self.assertTrue(card.what)
        self.assertNotEqual(card.what, card.reason)
        self.assertEqual(self.steps(job.snapshot()), ["waiting"])

    def test_the_stop_button_ends_the_job(self) -> None:
        job = self.make({"steps": [{"ps": DATE}], "end": "hang", "tree": True})
        job.start()
        self.assertTrue(job.answer(self.shown(job).ask_id, "stop"))
        self.assertTrue(job.join(20))
        state = job.snapshot()
        self.assertEqual((state.status, state.end_reason), (cstate.STOPPED, "stopped"))
        self.assertEqual(self.steps(state), ["denied"])
        self.assertTrue(self.gone())

    def test_no_answer_in_time_is_a_deny(self) -> None:
        state = self.finish(self.make({"steps": [{"ps": DATE}]}, card_wait_s=1.0))
        self.assertEqual(state.status, cstate.DONE)
        self.assertEqual(self.steps(state), ["timed_out"])
        self.assertEqual(self.answers()[0]["behavior"], "deny")
        self.assertIn("didn't answer", self.answers()[0]["message"])

    def test_the_caps_are_the_plans(self) -> None:
        job = pcrun.PcJob(WORDS, FakeRunner({}), "claude-fake.exe", None, job_dir=self.job_dir, jarvis_dirs=(), disk=self.disk,
                          security=self.security)
        self.assertEqual((job._card_wait_s, job._wall_s, job._max_turns), (600.0, 1200.0, 20))
        self.assertEqual(job.state.max_turns, 20)

    def test_the_wall_clock_runs_while_a_card_waits(self) -> None:
        begun = time.monotonic()
        state = self.finish(self.make({"steps": [{"ps": DATE}]}, wall_s=1.5, card_wait_s=30.0))
        self.assertEqual((state.status, state.end_reason), (cstate.CAPPED, "wall_cap"))
        self.assertLess(time.monotonic() - begun, 15.0)
        self.assertEqual(self.steps(state), ["denied"])               # it was never answered: it never ran

    def test_answers_that_are_not_a_click_on_the_shown_card_are_false(self) -> None:
        job = self.make({"steps": [{"ps": DATE}], "end": "hang"})
        job.start()
        card = self.shown(job)
        for choice in ("allow_job", "allow_installs", "yes", "Allow", "", "stop ", None, 1, ["allow"], {"allow": 1}, {"allow"}, [], {},
                       ("allow",), b"allow", True):
            with self.subTest(repr(choice)):
                self.assertFalse(job.answer(card.ask_id, choice))
        for ask_id in (None, 1, [card.ask_id], {card.ask_id}, {"a": 1}, (card.ask_id,), b"j1-1"):
            with self.subTest(repr(ask_id)):
                self.assertFalse(job.answer(ask_id, "allow"))
        self.assertFalse(job.answer("j1-99", "allow"))
        self.assertFalse(job.answer("", "allow"))
        self.assertEqual(job.snapshot().ask.ask_id, card.ask_id)         # still there
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.assertFalse(job.answer(card.ask_id, "allow"))                # answered once
        self.assertFalse(job.answer(card.ask_id, "deny"))

    def test_the_description_and_the_timeout_that_run_are_jarvis_own(self) -> None:
        job = self.make({"steps": [{"ps": DATE, "description": "Show the date", "timeout": 900000,
                                    "extra": {"run_in_background": False}}]})
        self.owner(job, "allow")
        state = self.finish(job)
        self.assertEqual(self.steps(state), ["done"])
        self.assertEqual(self.answers()[0]["updated"], {"command": DATE, "description": "Show the date", "timeout": 600000})

    def test_a_timeout_that_is_smaller_is_kept(self) -> None:
        job = self.make({"steps": [{"ps": DATE, "timeout": 5000}]})
        self.owner(job, "allow")
        self.finish(job)
        self.assertEqual(self.answers()[0]["updated"], {"command": DATE, "timeout": 5000})

    def test_a_request_with_a_key_jarvis_does_not_know_is_refused_with_no_card(self) -> None:
        for extra in ({"run_in_background": True}, {"dangerouslyDisableSandbox": True}, {"cwd": "C:\\"}):
            with self.subTest(extra):
                shutil.rmtree(self.job_dir, ignore_errors=True)
                state = self.finish(self.make({"steps": [{"ps": DATE, "extra": extra}]}))
                self.assertEqual((self.steps(state), state.asks), (["refused"], 0))

    def test_the_command_that_runs_is_the_one_that_was_shown(self) -> None:
        job = self.make({"steps": [{"ps": LIST}], "end": "hang"})
        job.start()
        card = self.shown(job)
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.until(lambda: self.answers(), "the answer")
        self.assertEqual(self.answers()[0]["updated"]["command"], card.detail)


class ChangedWhileWaitingTests(JobCase):
    def test_a_command_whose_answer_changed_does_not_run(self) -> None:
        before = policy.decide("PowerShell", {"command": COPY}, policy.PolicyJob(
            parser=corpus.RecordedParser(DATA["entries"]), environ=corpus.ENVIRON, jarvis_dirs=corpus.JARVIS_DIRS,
            folder=str(self.work), disk=self.disk))
        self.assertTrue(before.is_card)
        job = self.make({"steps": [{"ps": COPY, "duration": 0.01}]})
        job.start()
        card = self.shown(job)
        self.disk.files[corpus._key("C:\\Users\\me\\Documents\\notes-copy.txt")] = 10        # the copy now exists
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.assertTrue(job.join(30))
        state = job.snapshot()
        self.assertEqual(state.status, cstate.DONE)
        self.assertEqual(self.steps(state), ["changed"])
        self.assertEqual((self.answers()[0]["behavior"], self.answers()[0]["message"]), ("deny", pcrun.CHANGED_TEXT))
        self.assertNotIn("ran", {key for entry in self.seen() for key in entry})

    def test_the_same_answer_runs(self) -> None:
        job = self.make({"steps": [{"ps": COPY}]})
        self.owner(job, "allow")
        state = self.finish(job)
        self.assertEqual(self.steps(state), ["done"])

    def test_decide_never_runs_while_the_lock_is_held(self) -> None:
        real = policy.decide
        owned: list[bool] = []
        holder: list[pcrun.PcJob] = []

        def watch(tool, given, job):
            owned.append(holder[0]._lock._is_owned())
            return real(tool, given, job)

        job = self.make({"steps": [{"ps": DATE}, {"ps": REMOVE}]})
        holder.append(job)
        self.owner(job, "allow")
        with mock.patch.object(pcrun.policy, "decide", watch):
            state = self.finish(job)
        self.assertEqual(self.steps(state), ["done", "refused"])
        self.assertEqual(owned, [False, False, False])                # the card, its second look, the refusal


class OneAtATimeTests(JobCase):
    def test_a_second_card_waits_until_the_first_command_has_its_result(self) -> None:
        job = self.make({"steps": [{"parallel": [{"ps": DATE, "id": "A", "duration": 1.5},
                                                  {"ps": LIST, "id": "B", "delay": 0.3}]}]})
        job.start()
        first = self.shown(job)
        self.assertEqual(first.detail, DATE)
        self.assertTrue(job.answer(first.ask_id, "allow"))
        self.until(lambda: job.pending_asks == 1, "the second call waiting")
        time.sleep(0.6)
        self.assertIsNone(job.snapshot().ask)                          # B is queued, never shown while A runs
        self.assertEqual(job.pending_asks, 1)
        second = self.shown(job)
        self.assertEqual(second.detail, LIST)
        self.assertIn({"ran": "A"}, self.seen())                       # shown only after A's result
        self.assertTrue(job.answer(second.ask_id, "allow"))
        self.assertTrue(job.join(30))
        state = job.snapshot()
        self.assertEqual((state.status, self.steps(state), state.asks), (cstate.DONE, ["done", "done"], 2))

    def test_a_card_that_is_not_shown_cannot_be_answered(self) -> None:
        job = self.make({"steps": [{"parallel": [{"ps": DATE, "id": "A", "duration": 2.0},
                                                  {"ps": LIST, "id": "B", "delay": 0.3}]}]})
        job.start()
        first = self.shown(job)
        self.assertTrue(job.answer(first.ask_id, "allow"))
        self.until(lambda: job.pending_asks == 1, "the second call waiting")
        self.assertFalse(job.answer("j1-2", "allow"))
        self.assertFalse(job.answer("j1-2", "stop"))
        self.assertEqual(job.pending_asks, 1)
        second = self.shown(job)                                      # it comes in the end
        self.assertTrue(job.answer(second.ask_id, "deny"))
        self.assertTrue(job.join(30))

    def test_a_call_that_waits_longer_than_the_running_command_may_take_is_denied_and_never_shown(self) -> None:
        job = self.make({"steps": [{"parallel": [{"ps": DATE, "id": "A", "timeout": 1000, "duration": 4.0},
                                                  {"ps": LIST, "id": "B", "delay": 0.3}]}]})
        with mock.patch.object(pcrun, "BUSY_MARGIN_S", 0.2):
            job.start()
            self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
            self.until(lambda: any(entry.get("id") == "B" for entry in self.answers()), "B's answer", 10.0)
            ask_ids = [entry for entry in self.answers() if entry["id"] == "B"]
            self.assertEqual((ask_ids[0]["behavior"], ask_ids[0]["message"]), ("deny", pcrun.BUSY_TEXT))
            self.assertIsNone(job.snapshot().ask)
            self.assertTrue(job.join(30))
        state = job.snapshot()
        self.assertEqual((state.status, state.asks, self.steps(state)), (cstate.DONE, 1, ["done", "denied"]))


class StopTests(JobCase):
    def test_stop_kills_the_tree_and_a_running_command_stops_halfway(self) -> None:
        job = self.make({"steps": [{"ps": DATE, "duration": 60}], "tree": True})
        self.owner(job, "allow")
        job.start()
        self.until(lambda: self.steps(job.snapshot()) == ["running"], "the command running")
        self.assertTrue(job.stop("stopped"))
        self.assertTrue(job.join(20))
        state = job.snapshot()
        self.assertEqual((state.status, state.end_reason), (cstate.STOPPED, "stopped"))
        self.assertEqual(self.steps(state), ["stopped_halfway"])
        self.assertTrue(self.gone())
        self.assertFalse(job.stop("again"))

    def test_a_command_that_finished_before_the_stop_stays_done(self) -> None:
        job = self.make({"steps": [{"ps": DATE}, {"ps": LIST, "duration": 60}]})
        self.owner(job, "allow")
        job.start()
        self.until(lambda: self.steps(job.snapshot()) == ["done", "running"], "the second command running")
        job.stop("stopped")
        self.assertTrue(job.join(20))
        self.assertEqual(self.steps(job.snapshot()), ["done", "stopped_halfway"])


class SourceCheckTests(JobCase):
    """The job ends AT ONCE, FAILED "unasked", the process tree killed, with its own red line."""

    def tripped(self, steps: list[dict[str, Any]], *, owner: str = "allow", **options: Any) -> pstate.PcJobState:
        job = self.make({"steps": steps + [{"sleep": 30}], "tree": True}, **options)
        if owner:
            self.owner(job, owner)
        begun = time.monotonic()
        state = self.finish(job)
        self.assertLess(time.monotonic() - begun, 20.0)
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "unasked"))
        self.assertEqual([(note.tone, note.text) for note in state.notes], [("bad", pcrun.UNASKED_TEXT)])
        self.assertTrue(self.gone())
        return state

    def test_a_result_from_claude_codes_own_rule_is_the_end(self) -> None:
        self.tripped([{"ps": DATE, "source": "config"}])

    def test_a_result_with_no_meta_is_the_end(self) -> None:
        self.tripped([{"ps": DATE, "meta": "none"}])

    def test_a_meta_of_another_shape_is_no_meta(self) -> None:
        self.tripped([{"ps": DATE, "meta": "odd"}])

    def test_a_meta_for_another_id_is_no_meta(self) -> None:
        self.tripped([{"ps": DATE, "meta": "other_id"}])

    def test_a_command_that_ran_without_asking_jarvis_is_the_end(self) -> None:
        self.tripped([{"ps": DATE, "approve": False}], owner="")

    def test_a_command_that_ran_after_a_deny_is_the_end(self) -> None:
        state = self.tripped([{"ps": DATE, "forced": True}], owner="deny")
        self.assertEqual(self.answers()[0]["behavior"], "deny")

    def test_a_command_that_ran_after_a_refusal_is_the_end(self) -> None:
        self.tripped([{"ps": REMOVE, "forced": True}], owner="")

    def test_two_results_for_one_approval_are_the_end(self) -> None:
        self.tripped([{"ps": DATE, "twice": True}])

    def test_a_result_for_a_call_never_announced_is_the_end(self) -> None:
        self.tripped([{"result_first": "toolu_ghost"}], owner="")

    def test_an_own_tool_that_the_job_does_not_have_is_the_end(self) -> None:
        self.tripped([{"look": "folder"}], owner="")

    def test_the_first_unasked_result_ends_it_before_the_next_step_is_known(self) -> None:
        state = self.tripped([{"ps": DATE, "source": "config"}, {"ps": LIST}])
        self.assertLessEqual(len(self.answers()), 1)
        self.assertNotIn("done", self.steps(state))

    def test_the_kill_comes_before_the_next_card_is_shown(self) -> None:
        state = self.tripped([{"ps": DATE, "source": "config", "duration": 0.01}, {"ps": LIST}])
        self.assertIsNone(state.ask)


class OwnToolAndOtherToolTests(JobCase):
    def test_a_job_with_the_look_tool_may_call_it_without_a_card(self) -> None:
        job = self.make({"init": {"tools": ["PowerShell", LOOK]}, "steps": [{"look": "folder"}, {"ps": DATE}]},
                        own_tools=(LOOK,))
        self.owner(job, "allow")
        state = self.finish(job)
        self.assertEqual((state.status, self.steps(state), state.asks), (cstate.DONE, ["done"], 1))
        self.assertEqual(self.runner.argvs[0][self.runner.argvs[0].index("--allowedTools") + 1], LOOK)

    def test_a_job_without_it_does_not_start_when_the_init_lists_it(self) -> None:
        state = self.finish(self.make({"init": {"tools": ["PowerShell", LOOK]}}))
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "init:tools"))

    def test_another_tool_that_only_failed_is_fine(self) -> None:
        state = self.finish(self.make({"steps": [{"other": "Bash", "input": {"command": "dir"}}]}))
        self.assertEqual(state.status, cstate.DONE)


class ApproveCallTests(JobCase):
    def test_an_empty_or_repeated_id_is_denied_with_no_card(self) -> None:
        job = self.make({"end": "hang"})
        job.start()
        calls: list[Any] = []
        real = policy.decide
        with mock.patch.object(pcrun.policy, "decide", lambda *args: calls.append(args) or real(*args)):
            empty = self.raw_approve(job, {"command": DATE}, "")
            first = self.raw_approve(job, {"command": REMOVE}, "d1")
            again = self.raw_approve(job, {"command": DATE}, "d1")
        self.assertEqual((empty["behavior"], empty["message"]), ("deny", pcrun.REPEAT_TEXT))
        self.assertEqual((first["behavior"], first["message"]), ("deny", dec.TELL[dec.K_LIMIT3]))
        self.assertEqual((again["behavior"], again["message"]), ("deny", pcrun.REPEAT_TEXT))
        self.assertEqual(len(calls), 1)                                  # the other two never reached decide
        state = job.snapshot()
        self.assertEqual((state.asks, job.pending_asks, self.steps(state)), (0, 0, ["refused"]))

    def test_a_timeout_far_too_big_is_denied_with_no_card_and_the_id_is_used(self) -> None:
        job = self.make({"end": "hang"})
        job.start()
        answer = self.raw_approve(job, {"command": DATE, "timeout": 10 ** 400}, "t1")
        self.assertEqual((answer["behavior"], answer["message"]), ("deny", dec.TELL[dec.K_INPUT]))
        state = job.snapshot()
        self.assertEqual((state.asks, job.pending_asks, self.steps(state), job._holding, job._ledger.answer_of("t1")),
                         (0, 0, ["refused"], "", "deny"))
        self.assertEqual(self.raw_approve(job, {"command": DATE}, "t1")["message"], pcrun.REPEAT_TEXT)
        self.assertFalse(job.finished)                                    # the job goes on

    def test_a_policy_that_raises_is_a_plain_deny_and_the_log_holds_only_the_type_name(self) -> None:
        job = self.make({"end": "hang"})
        job.start()

        def boom(tool, given, job_):
            raise RuntimeError("SENTINEL-FIRST")

        with mock.patch.object(pcrun.policy, "decide", boom), self.assertLogs("briefing_reader", level="DEBUG") as logs:
            answer = self.raw_approve(job, {"command": DATE, "description": "SENTINEL-DESCRIPTION"}, "t1")
        self.assertEqual(answer, {"behavior": "deny", "message": pcrun.DENIED_TEXT})
        self.assertEqual((job.pending_asks, job.snapshot().ask, job._holding, job._ledger.answer_of("t1")), (0, None, "", "deny"))
        text = "\n".join(logs.output)
        self.assertIn("RuntimeError", text)
        for secret in ("SENTINEL", "Get-Date"):
            self.assertNotIn(secret, text)
        self.assertEqual(self.raw_approve(job, {"command": DATE}, "t1")["message"], pcrun.REPEAT_TEXT)    # its id is used up


    def test_another_tool_is_refused(self) -> None:
        job = self.make({"end": "hang"})
        job.start()
        answer = self.raw_approve(job, {"command": "dir"}, "t9", name="Bash")
        self.assertEqual((answer["behavior"], answer["message"]), ("deny", dec.TELL[dec.K_TOOL]))

    def test_a_request_that_is_not_readable_is_denied_plainly(self) -> None:
        job = self.make({"end": "hang"})
        job.start()
        self.until(lambda: job._endpoint is not None and job._endpoint.listed.is_set(), "the endpoint")
        answer = coder_fake_cli.post(job._endpoint.url, job._endpoint.token, "tools/call",
                                     {"name": "approve", "arguments": {"tool_name": 3, "input": "x"}})
        self.assertEqual(json.loads(answer["result"]["content"][0]["text"])["behavior"], "deny")

    def test_no_call_after_the_end_is_answered_with_a_card(self) -> None:
        job = self.make({"end": "hang"})
        job.start()
        self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
        endpoint = job._endpoint
        job.stop("stopped")
        self.assertTrue(job.join(20))
        self.assertTrue(endpoint is not None and endpoint.closed)
        self.assertEqual(job.pending_asks, 0)


class CallDrivenTests(JobCase):
    """The after-the-click steps, driven without a process: _decide on a thread, and a decide that waits for the test."""

    def run_call(self, job: pcrun.PcJob, call: Call, out: list[Any]) -> threading.Thread:
        thread = threading.Thread(target=lambda: out.append(job._decide("PowerShell", {"command": DATE}, "t1", "", call)),
                                  daemon=True)
        thread.start()
        self.owners.append(thread)
        return thread

    def gated(self) -> tuple[threading.Event, threading.Event, Any]:
        """A decide whose second call waits: (entered, gate, the replacement)."""
        real = policy.decide
        calls: list[int] = []
        entered, gate = threading.Event(), threading.Event()

        def decide(tool, given, job):
            calls.append(1)
            if len(calls) == 2:
                entered.set()
                gate.wait(10)
            return real(tool, given, job)

        return entered, gate, decide

    def test_an_allow_is_recorded_before_it_goes_out(self) -> None:
        job = self.make({})
        out: list[Any] = []
        self.run_call(job, Call(), out)
        card = self.shown(job)
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.until(lambda: out, "the answer")
        self.assertEqual(json.loads(out[0].text), {"behavior": "allow", "updatedInput": {"command": DATE}})
        self.assertEqual((job._ledger.answer_of("t1"), job._holding), ("allow", "t1"))
        self.assertEqual(self.steps(job.snapshot()), ["running"])

    def test_a_call_given_up_on_after_the_click_approves_nothing(self) -> None:
        job = self.make({})
        call, out = Call(), []
        entered, gate, decide = self.gated()
        with mock.patch.object(pcrun.policy, "decide", decide):
            thread = self.run_call(job, call, out)
            self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
            self.assertTrue(entered.wait(10))
            call.abandoned.set()                                       # Claude Code gave up on the call
            gate.set()
            thread.join(10)
        self.assertEqual(json.loads(out[0].text)["behavior"], "deny")
        self.assertEqual((job._ledger.answer_of("t1"), job._holding), ("deny", ""))
        self.assertEqual(self.steps(job.snapshot()), ["denied"])

    def test_a_job_that_ended_while_the_command_was_read_again_approves_nothing(self) -> None:
        job = self.make({})
        out: list[Any] = []
        entered, gate, decide = self.gated()
        with mock.patch.object(pcrun.policy, "decide", decide):
            thread = self.run_call(job, Call(), out)
            self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
            self.assertTrue(entered.wait(10))
            job.stop("stopped")
            gate.set()
            thread.join(10)
        self.assertEqual(json.loads(out[0].text), {"behavior": "deny", "message": claude_job.ENDED_TEXT})
        self.assertEqual((job._ledger.answer_of("t1"), job._holding), ("deny", ""))

    def test_a_card_that_waited_is_held_while_a_command_that_was_clicked_is_read_again(self) -> None:
        """Between the click and the recorded approval no other card may be shown."""
        job = self.make({})
        out: list[Any] = []
        entered, gate, decide = self.gated()
        with mock.patch.object(pcrun.policy, "decide", decide):
            first = self.run_call(job, Call(), out)
            self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
            self.assertTrue(entered.wait(10))
            second_out: list[Any] = []
            second = threading.Thread(target=lambda: second_out.append(job._decide("PowerShell", {"command": LIST}, "t2", "",
                                                                                  Call())), daemon=True)
            second.start()
            self.owners.append(second)
            self.until(lambda: job.pending_asks == 1, "the second card queued")
            time.sleep(0.3)
            self.assertIsNone(job.snapshot().ask)
            gate.set()
            first.join(10)
            self.assertIsNone(job.snapshot().ask)                      # the first command still runs
            job.stop("stopped")
            second.join(10)

    def test_a_policy_that_raises_after_the_click_is_a_plain_deny_and_the_slot_is_free(self) -> None:
        job = self.make({})
        out, second_out = [], []
        real, seen = policy.decide, []

        def decide(tool, given, job_):
            seen.append(given["command"])
            if given["command"] == DATE and seen.count(DATE) == 2:           # the look after the click
                raise RuntimeError("SENTINEL-SECOND")
            return real(tool, given, job_)

        with mock.patch.object(pcrun.policy, "decide", decide), self.assertLogs("briefing_reader", level="DEBUG") as logs:
            first = self.run_call(job, Call(), out)
            card = self.shown(job)
            second = threading.Thread(target=lambda: second_out.append(job._decide("PowerShell", {"command": LIST}, "t2", "",
                                                                                  Call())), daemon=True)
            second.start()
            self.owners.append(second)
            self.until(lambda: job.pending_asks == 2, "the second card queued")
            self.assertTrue(job.answer(card.ask_id, "allow"))
            first.join(10)
            self.assertEqual(json.loads(out[0].text), {"behavior": "deny", "message": pcrun.DENIED_TEXT})
            self.assertEqual((job._ledger.answer_of("t1"), job._holding), ("deny", ""))
            self.assertEqual(self.steps(job.snapshot())[:1], ["denied"])
            self.assertEqual(job.snapshot().ask.detail, LIST)                # the next card in line is shown now
            self.assertTrue(job.answer(job.snapshot().ask.ask_id, "deny"))
            second.join(10)
        self.assertEqual(json.loads(second_out[0].text)["behavior"], "deny")
        text = "\n".join(logs.output)
        self.assertIn("RuntimeError", text)
        self.assertNotIn("SENTINEL", text)
        self.assertNotIn("Get-Date", text)

    def test_a_policy_that_raises_before_any_card_leaves_no_card(self) -> None:
        job = self.make({})
        out: list[Any] = []
        with mock.patch.object(pcrun.policy, "decide", side_effect=RuntimeError("boom")):
            self.run_call(job, Call(), out).join(10)
        self.assertEqual(json.loads(out[0].text), {"behavior": "deny", "message": pcrun.DENIED_TEXT})
        self.assertEqual((job.pending_asks, job.snapshot().ask, job._holding, job._ledger.answer_of("t1")), (0, None, "", "deny"))


class SlotTests(JobCase):
    def coder(self, runner: Any) -> crun.CoderJob:
        folder = self.root / "proj"
        folder.mkdir(exist_ok=True)
        env = {"LOCALAPPDATA": str(self.root), "USERPROFILE": str(self.root)}
        rules = coder_policy.JobRules(folder=folder, refused=coder_policy.refused_places(env), test=None, environ=env)
        job = crun.CoderJob("Add it", "Add", folder, rules, runner, "claude-fake.exe", job_dir=self.root / "cjobs" / "c1",
                            job_id="c1", connect_s=0.1)
        self.jobs.append(job)  # type: ignore[arg-type]
        return job

    def test_the_coder_and_the_pc_job_refuse_each_other(self) -> None:
        pc = self.make({"end": "hang"})
        pc.start()
        self.until(lambda: pc.snapshot().status == cstate.WORKING, "init")
        self.assertIs(claude_job.active_job(), pc)
        self.assertIsNone(crun.active_job())                              # the coder's view holds only its own kind
        with self.assertRaises(claude_job.JobBusy):
            self.coder(RecordingRunner()).start()
        with self.assertRaises(claude_job.JobBusy):
            self.make({}, job_dir=self.root / "jobs" / "j2", job_id="j2").start()
        pc.stop("stopped")
        self.assertTrue(pc.join(20))
        self.assertIsNone(claude_job.active_job())
        gate = threading.Event()
        runner = RecordingRunner(gate)
        coder = self.coder(runner)
        coder.start()
        self.assertTrue(runner.entered.wait(10))
        self.assertIs(crun.active_job(), coder)
        with self.assertRaises(claude_job.JobBusy):
            self.make({}, job_dir=self.root / "jobs" / "j3", job_id="j3").start()
        gate.set()
        self.assertTrue(coder.join(20))
        self.assertIsNone(claude_job.active_job())


class PolicyJobTests(JobCase):
    def test_the_policy_gets_the_jobs_own_environment_folder_dirs_and_disk(self) -> None:
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-invented"}):
            job = self.make({})
        pj = job._policy_job
        self.assertEqual(pj.folder, str(self.work))
        self.assertEqual(pj.jarvis_dirs, corpus.JARVIS_DIRS)
        self.assertIs(pj.disk, self.disk)
        self.assertEqual(pj.environ, job._environ)
        self.assertEqual(pj.environ["USERPROFILE"], "C:\\Users\\me")
        self.assertNotIn("ANTHROPIC_API_KEY", pj.environ)
        self.assertEqual(pj.environ["CLAUDE_CODE_USE_POWERSHELL_TOOL"], "1")
        self.assertEqual(repr(pj), "PolicyJob()")


class LogTests(JobCase):
    def test_a_log_never_holds_a_command_a_path_or_any_words(self) -> None:
        words = "Tidy SENTINEL-OWNER-WORDS up my files"
        job = self.make({"steps": [{"say": "SENTINEL-CLAUDE-SAYS"}, {"ps": LIST, "description": "SENTINEL-DESCRIPTION"},
                                   {"ps": REMOVE, "description": "SENTINEL-REFUSED"}, {"ps": DATE, "description": "SENTINEL-NO"}]},
                        words=words)
        self.owner(job, "allow", "deny")
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            state = self.finish(job)
        self.assertEqual(self.steps(state), ["done", "refused", "denied"])
        text = "\n".join(logs.output) + repr(job) + repr(state) + repr(job._endpoint) + repr(job._ledger)
        for step in state.steps:
            text += repr(step)
        for secret in ("SENTINEL", "Documents", "Get-ChildItem", "Remove-Item", "Get-Date", "x.txt", "Tidy", "Users",
                       job._endpoint.token if job._endpoint else "?"):
            self.assertNotIn(secret, text)
        self.assertIn("PC j1", text)
        self.assertIn("refused_limit3", text)                       # decision kinds are what a log may hold


class KillRaises:
    """A process whose kill really kills and then raises something that is not an OSError."""

    def __init__(self, real: Any, calls: list[int]) -> None:
        self._real, self._calls = real, calls

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)

    def kill(self) -> None:
        self._calls.append(1)
        self._real.kill()
        raise RuntimeError("SENTINEL-KILL")


class KillRaisesRunner:
    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.kills: list[int] = []

    def start(self, argv, *, stdin_text, env, cwd):
        return KillRaises(self.inner.start(argv, stdin_text=stdin_text, env=env, cwd=cwd), self.kills)


class WrapUpTests(JobCase):
    """Each clean-up step of the end stands alone: one that raises is logged by its type name and the next ones still run."""

    def working(self) -> pcrun.PcJob:
        job = self.make({"end": "hang"})
        job._runner = KillRaisesRunner(self.runner)
        job.start()
        self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
        return job

    def test_a_kill_that_raises_leaves_nothing_behind(self) -> None:
        job = self.working()
        endpoint = job._endpoint
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.assertTrue(job.stop("stopped"))                       # stop() never raises because kill did
            self.assertTrue(job.join(20))
        state = job.snapshot()
        self.assertEqual((state.status, state.end_reason), (cstate.STOPPED, "stopped"))
        self.assertGreater(state.ended_at, state.started_at)           # the end was recorded
        self.assertFalse((self.job_dir / "mcp.json").exists())
        self.assertTrue(endpoint is not None and endpoint.closed)
        self.assertIsNone(claude_job.active_job())
        self.assertFalse(self.job_dir.exists())                        # the tidy-up ran too
        self.assertGreaterEqual(len(job._runner.kills), 2)             # asked for at the stop and again at the end
        text = "\n".join(logs.output)
        self.assertIn("RuntimeError", text)
        self.assertNotIn("SENTINEL", text)                             # the exception's type name only

    def test_the_end_of_a_job_whose_kill_raised_is_not_a_crash_when_it_ends_by_itself(self) -> None:
        job = self.make({})
        job._runner = KillRaisesRunner(self.runner)
        state = self.finish(job)
        self.assertEqual((state.status, state.end_reason), (cstate.DONE, "done"))
        self.assertFalse((self.job_dir / "mcp.json").exists())
        self.assertIsNone(claude_job.active_job())

    def test_a_step_that_raises_does_not_skip_the_next_ones(self) -> None:
        job = self.working()
        endpoint = job._endpoint
        assert endpoint is not None
        real_close = endpoint.close

        def close_that_raises() -> None:
            real_close()
            raise RuntimeError("SENTINEL-CLOSE")

        with mock.patch.object(endpoint, "close", close_that_raises), \
                mock.patch.object(job, "_tidy", side_effect=ValueError("SENTINEL-TIDY")):
            with self.assertLogs("briefing_reader", level="DEBUG") as logs:
                self.assertTrue(job.stop("stopped"))
                self.assertTrue(job.join(20))
        state = job.snapshot()
        self.assertEqual((state.status, state.end_reason), (cstate.STOPPED, "stopped"))
        self.assertGreater(state.ended_at, state.started_at)
        self.assertFalse((self.job_dir / "mcp.json").exists())         # the step after the failed close still ran
        self.assertIsNone(claude_job.active_job())
        text = "\n".join(logs.output)
        self.assertIn("RuntimeError", text)
        self.assertIn("ValueError", text)
        self.assertNotIn("SENTINEL", text)


class ShapeTests(JobCase):
    """The source check must not miss a result because of the SHAPE it comes in: a result block in an event that is not a user
    event, or a user event with result fields and no readable block, ends the job like any other unasked result."""

    BLOCK = {"type": "tool_result", "tool_use_id": "toolu_x", "content": "ran"}
    META = [{"id": "toolu_x", "permission_decision": {"decision": "accept", "source": "config"}}]

    def tripped(self, events: list[dict[str, Any]], **options: Any) -> None:
        SourceCheckTests.tripped(self, [{"emit": event} for event in events], owner="", **options)

    def user(self, **fields: Any) -> dict[str, Any]:
        return {"type": "user", "parent_tool_use_id": None, **fields}

    def test_a_result_block_in_an_event_that_is_not_a_user_event_is_the_end(self) -> None:
        message = {"role": "assistant", "content": [self.BLOCK]}
        for event in ({"type": "assistant", "message": message}, {"type": "assistant", "message": message,
                                                                     "tool_result_meta": self.META},
                      {"type": "tool_result", "message": message}, {"type": "system", "subtype": "x", "message": message},
                      {"type": "result", "subtype": "success", "message": message},
                      {"type": "mystery", "message": {"content": [self.BLOCK]}}):
            with self.subTest(event["type"]):
                shutil.rmtree(self.job_dir, ignore_errors=True)
                self.tripped([event])

    def test_result_fields_in_an_event_that_is_not_a_user_event_are_the_end(self) -> None:
        for event in ({"type": "stream_event", "event": {"content_block": self.BLOCK}, "tool_result_meta": self.META},
                      {"type": "system", "subtype": "x", "tool_use_result": {"stdout": "ran"}},
                      {"type": "assistant", "message": {"content": []}, "tool_use_result": "ran"},
                      {"type": "mystery", "tool_result_meta": []}):
            with self.subTest(event["type"]):
                shutil.rmtree(self.job_dir, ignore_errors=True)
                self.tripped([event])

    def test_a_user_event_with_result_fields_and_no_readable_block_is_the_end(self) -> None:
        text = {"type": "text", "text": "ran"}
        for label, event in (
                ("content a string", self.user(message={"role": "user", "content": "ran"}, tool_use_result={"stdout": "ran"},
                                               tool_result_meta=self.META)),
                ("content a dict", self.user(message={"role": "user", "content": self.BLOCK}, tool_result_meta=self.META)),
                ("block type in another case", self.user(message={"role": "user", "content": [{**self.BLOCK, "type": "Tool_Result"}]},
                                                         tool_result_meta=self.META)),
                ("block type with a space", self.user(message={"role": "user", "content": [{**self.BLOCK, "type": "tool_result "}]},
                                                      tool_result_meta=self.META)),
                ("no message", self.user(tool_use_result={"stdout": "ran"}, tool_result_meta=self.META)),
                ("message null", self.user(message=None, tool_result_meta=self.META)),
                ("message a list", self.user(message=[self.BLOCK], tool_result_meta=self.META)),
                ("content null", self.user(message={"content": None}, tool_use_result="ran")),
                ("content empty", self.user(message={"content": []}, tool_result_meta=self.META)),
                ("a text block only", self.user(message={"content": [text]}, tool_use_result={"stdout": "ran"})),
                ("blocks that are not dicts", self.user(message={"content": ["x", 5, None]}, tool_result_meta=[]))):
            with self.subTest(label):
                shutil.rmtree(self.job_dir, ignore_errors=True)
                self.tripped([event])

    def test_the_shapes_of_the_real_events_never_trip(self) -> None:
        """Hand-made copies of every event shape in the spike's event files (job-*/events.jsonl), no real text."""
        own = "toolu_look"
        look = {"type": "assistant", "parent_tool_use_id": None, "tool_use_meta": {}, "request_id": "r1", "uuid": "u1",
                "message": {"role": "assistant", "content": [{"type": "tool_use", "id": own, "name": LOOK, "input": {}}]}}
        look_result = self.user(
            message={"role": "user", "content": [{"tool_use_id": own, "type": "tool_result", "content": [{"type": "text", "text": "a"}]}]},
            tool_use_result=[{"type": "text", "text": "a"}], uuid="u2",
            tool_result_meta=[{"id": own, "permission_decision": {"decision": "accept", "reason_type": "other", "source": "config"}}])
        events = [
            {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed"}, "uuid": "u3"},
            {"type": "system", "subtype": "ui_invalidate", "event": {}, "uuid": "u4"},
            {"type": "system", "subtype": "background_tasks_changed", "tasks": [], "uuid": "u5"},
            {"type": "system", "subtype": "task_started", "tool_use_id": "toolu_t", "task_id": "k1", "uuid": "u6"},
            {"type": "system", "subtype": "task_updated", "patch": {}, "task_id": "k1", "uuid": "u7"},
            {"type": "system", "subtype": "task_notification", "tool_use_id": "toolu_t", "task_id": "k1", "uuid": "u8"},
            {"type": "system", "subtype": "thinking_tokens", "estimated_tokens": 5, "uuid": "u9"},
            {"type": "assistant", "parent_tool_use_id": None, "message": {"role": "assistant", "content": [
                {"type": "thinking", "thinking": "", "signature": "s"}]}},
            look, look_result]
        job = self.make({"init": {"tools": ["PowerShell", LOOK]},
                         "steps": [{"say": "Looking."}, *({"emit": event} for event in events), {"ps": DATE, "output": "Monday"},
                                   {"ps": LIST}, {"ps": COPY, "error": True}, {"other": "Bash", "input": {"command": "dir"}},
                                   {"ps": REMOVE}]},
                        own_tools=(LOOK,))
        self.owner(job, "allow", "deny", "allow")
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            state = self.finish(job)
        self.assertEqual((state.status, state.end_reason), (cstate.DONE, "done"))
        self.assertEqual(self.steps(state), ["done", "denied", "failed", "refused"])
        self.assertEqual(state.notes, [])
        self.assertNotIn("did not allow", "\n".join(logs.output))

    def test_the_reason_is_a_fixed_word_in_the_log(self) -> None:
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.tripped([{"type": "system", "subtype": "x", "tool_use_result": "SENTINEL"}])
        text = "\n".join(logs.output)
        self.assertIn("(shape)", text)
        self.assertNotIn("SENTINEL", text)


class AnnouncedTests(JobCase):
    def ask_for(self, tool_id: str, name: str) -> dict[str, Any]:
        return {"emit": {"type": "assistant", "parent_tool_use_id": None, "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": tool_id, "name": name, "input": {}}]}}}

    def test_an_id_announced_twice_under_two_names_is_the_end(self) -> None:
        SourceCheckTests.tripped(self, [self.ask_for("toolu_a", "PowerShell"), self.ask_for("toolu_a", "Bash")], owner="")

    def test_an_id_announced_twice_under_the_same_name_is_fine(self) -> None:
        state = self.finish(self.make({"steps": [self.ask_for("toolu_a", "Bash"), self.ask_for("toolu_a", "Bash")]}))
        self.assertEqual(state.status, cstate.DONE)

    def test_a_call_with_no_id_or_no_name_is_the_end(self) -> None:
        for tool_id, name in (("", "PowerShell"), ("toolu_a", ""), ("", "")):
            with self.subTest((tool_id, name)):
                shutil.rmtree(self.job_dir, ignore_errors=True)
                SourceCheckTests.tripped(self, [self.ask_for(tool_id, name)], owner="")
        with self.subTest("no id key at all"):
            shutil.rmtree(self.job_dir, ignore_errors=True)
            event = {"emit": {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "PowerShell"}]}}}
            SourceCheckTests.tripped(self, [event], owner="")

    def test_an_allowed_command_that_comes_back_as_an_error_is_failed_and_the_job_goes_on(self) -> None:
        job = self.make({"steps": [{"ps": DATE, "error": True, "output": "It failed."}, {"ps": LIST}]})
        self.owner(job, "allow")
        state = self.finish(job)
        self.assertEqual((state.status, state.end_reason), (cstate.DONE, "done"))
        self.assertEqual(self.steps(state), ["failed", "done"])
        self.assertEqual((state.asks, state.notes), (2, []))


class SameCardTests(unittest.TestCase):
    """_same_card compares exactly the seven fields: one row per field, and one that is not compared."""

    BASE = dict(verdict="card", kind="card", risk="plain", what="Look at your Documents folder", detail="Get-ChildItem x",
                undo_shape="", targets=("C:\\Users\\me\\Documents",), tell="")

    def test_it_is_the_same_card_only_when_every_one_of_the_seven_fields_is_the_same(self) -> None:
        base = SimpleNamespace(**self.BASE)
        self.assertTrue(pcrun._same_card(base, SimpleNamespace(**self.BASE)))
        for field, other in (("verdict", "refuse"), ("kind", "refused_input"), ("risk", "install"), ("what", "Another line"),
                             ("detail", "Get-ChildItem y"), ("undo_shape", "new_item"), ("targets", ("C:\\Users\\me\\Other",)),
                             ("targets", ())):
            with self.subTest(field, other=other):
                self.assertFalse(pcrun._same_card(base, SimpleNamespace(**{**self.BASE, field: other})))
        self.assertTrue(pcrun._same_card(base, SimpleNamespace(**{**self.BASE, "tell": "not compared"})))

    def test_it_works_on_real_decisions(self) -> None:
        card = dec.Decision(verdict=dec.CARD, kind=dec.K_CARD, what="a", detail="b", targets=("c",))
        self.assertTrue(pcrun._same_card(card, dec.Decision(verdict=dec.CARD, kind=dec.K_CARD, what="a", detail="b", targets=("c",))))
        self.assertFalse(pcrun._same_card(card, dec.refusal(dec.K_INPUT, "b")))


class TripwireTests(JobCase):
    """The antivirus, the firewall and UAC are read at the start (the baseline) and again around every command; if any got weaker
    (or can no longer be read) the job ends FAILED "tripwire" at once, the process tree killed. FakeSecurity flips the fields."""

    CASES = (("antivirus", "off", "antivirus_off", "the antivirus went off"),
             ("realtime", "off", "realtime_off", "Defender's real-time protection went off"),
             ("firewall_domain", "off", "firewall_domain_off", "the firewall for domain networks went off"),
             ("firewall_private", "off", "firewall_private_off", "the firewall for private networks went off"),
             ("firewall_public", "off", "firewall_public_off", "the firewall for public networks went off"),
             ("uac", "off", "uac_off", "UAC went off"),
             ("uac_prompt", "asks", "uac_prompt_lower", "UAC's prompt got weaker"),
             ("uac_prompt", "never", "uac_prompt_lower", "UAC's prompt got weaker"),
             ("antivirus", "unknown", "antivirus_unknown", "the antivirus can no longer be read"))

    def fresh(self) -> None:
        """A clean slate for the next subtest: no job folder, no fake log, no pids, a steady reader."""
        shutil.rmtree(self.job_dir, ignore_errors=True)
        for name in (self.fake_log, self.pids):
            if name.exists():
                name.unlink()
        self.security.state = STEADY

    def watch(self, seconds: float) -> None:
        self.enterContext(mock.patch.object(pcrun, "WATCH_S", seconds))

    def limit(self, seconds: float) -> None:
        self.enterContext(mock.patch.object(sec, "READ_LIMIT_S", seconds))

    def tripped(self, state: pstate.PcJobState, words: tuple[str, ...]) -> None:
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "tripwire"))
        self.assertEqual(state.tripped, words)

    def test_the_reader_is_required_and_the_clock_is_five_seconds(self) -> None:
        with self.assertRaises(TypeError):
            pcrun.PcJob(WORDS, FakeRunner({}), "claude-fake.exe", None, job_dir=self.job_dir, jarvis_dirs=(), disk=self.disk)
        self.assertEqual(pcrun.WATCH_S, 5.0)
        self.assertEqual(sec.READ_LIMIT_S, 2.0)

    # ---- the start --------------------------------------------------------------------------------------------------

    def test_a_start_state_that_cannot_be_read_starts_nothing(self) -> None:
        for field in sec.FIELDS:
            with self.subTest(field):
                self.fresh()
                self.security = FakeSecurity(dataclasses.replace(STEADY, **{field: sec.UNKNOWN}))
                job = self.make({"steps": [{"ps": DATE}]})
                state = self.finish(job)
                self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "security_unknown"))
                self.assertEqual([(note.tone, note.text) for note in state.notes], [("bad", pcrun.UNREADABLE_TEXT)])
                self.assertEqual((self.runner.argvs, state.steps, state.tripped), ([], [], ()))
                self.assertFalse(self.job_dir.exists())
                self.assertEqual(self.security.reads, 2)                        # the start and its second look; no last look

    def test_a_reader_that_raises_or_hangs_at_the_start_starts_nothing(self) -> None:
        self.limit(0.3)
        raising = FakeSecurity()
        raising.raises = True
        hanging = FakeSecurity()
        hanging.hang()
        for label, reader in (("raises", raising), ("hangs", hanging)):
            with self.subTest(label):
                self.fresh()
                self.security = reader
                begun = time.monotonic()
                state = self.finish(self.make({}))
                self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "security_unknown"))
                self.assertEqual(self.runner.argvs, [])
                self.assertLess(time.monotonic() - begun, 5.0)
                self.assertEqual(reader.reads, 2 if label == "raises" else 1)       # (a stuck worker is never joined by a second)
        hanging.release()

    def test_the_words_and_the_elevation_are_judged_before_the_security_is_read(self) -> None:
        self.assertEqual(self.finish(self.make({}, words="Turn off the firewall")).end_reason, "request:refused_limit2")
        self.fresh()
        self.assertEqual(self.finish(self.make({}, elevated=lambda: True)).end_reason, "elevated")
        self.assertEqual(self.security.reads, 0)

    def test_a_start_that_is_weak_but_known_is_a_start(self) -> None:
        """Another antivirus (Defender off), a firewall that is off, UAC that never asks: all known, so the job starts; it can only
        be stopped by getting weaker than that."""
        self.security = FakeSecurity(dataclasses.replace(STEADY, realtime=sec.OFF, firewall_public=sec.OFF, uac_prompt=sec.NEVER))
        state = self.finish(self.make({"steps": [{"ps": DATE}]}))
        self.assertEqual((state.status, state.end_reason, state.tripped), (cstate.DONE, "done", ()))

    # ---- while a command runs ---------------------------------------------------------------------------------------

    def test_each_field_getting_weaker_while_a_command_never_ends_stops_the_job_and_kills_the_tree(self) -> None:
        self.watch(0.2)
        for field, value, word, text in self.CASES:
            with self.subTest(field=field, value=value):
                self.fresh()
                job = self.make({"steps": [{"ps": DATE, "duration": 60}], "tree": True})
                self.owner(job, "allow")
                job.start()
                self.until(lambda: self.steps(job.snapshot()) == ["running"], "the command running")
                begun = time.monotonic()
                self.security.flip(**{field: value})
                self.assertTrue(job.join(20), "the job did not end")
                self.assertLess(time.monotonic() - begun, 10.0)
                state = job.snapshot()
                self.tripped(state, (word,))
                self.assertEqual([(note.tone, note.text) for note in state.notes], [("bad", f"Jarvis stopped the job: {text}")])
                self.assertEqual(self.steps(state), ["stopped_halfway"])
                self.assertTrue(self.gone())
                self.assertIsNone(claude_job.active_job())

    def test_a_field_that_stays_or_gets_better_stops_nothing(self) -> None:
        self.watch(0.2)
        self.security = FakeSecurity(dataclasses.replace(STEADY, antivirus=sec.OFF, firewall_public=sec.OFF, uac_prompt=sec.NEVER))
        job = self.make({"steps": [{"ps": DATE, "duration": 1.5}]})
        self.owner(job, "allow")
        job.start()
        self.until(lambda: self.steps(job.snapshot()) == ["running"], "the command running")
        self.security.flip(antivirus=sec.ON, uac_prompt=sec.SECURE)             # better; the rest stays as it was
        state = self.finish_started(job)
        self.assertEqual((state.status, state.end_reason, state.tripped), (cstate.DONE, "done", ()))
        self.assertGreater(self.security.reads, 4)                              # more than the four fixed looks: the clock ran

    def finish_started(self, job: pcrun.PcJob) -> pstate.PcJobState:
        self.assertTrue(job.join(40), "the job did not end")
        return job.snapshot()

    def test_a_reader_that_raises_while_the_job_runs_is_unknown_and_stops_it(self) -> None:
        self.watch(0.2)
        job = self.make({"steps": [{"ps": DATE, "duration": 60}], "tree": True})
        self.owner(job, "allow")
        job.start()
        self.until(lambda: self.steps(job.snapshot()) == ["running"], "the command running")
        self.security.raises = True
        self.assertTrue(job.join(20))
        state = job.snapshot()
        self.tripped(state, tuple(f"{field}_unknown" for field in sec.FIELDS))
        self.assertEqual(len(state.notes), 1)
        self.assertTrue(self.gone())

    def test_a_reader_that_hangs_does_not_hang_the_job_it_stops_it(self) -> None:
        self.watch(0.2)
        self.limit(0.3)
        job = self.make({"steps": [{"ps": DATE, "duration": 60}], "tree": True})
        self.owner(job, "allow")
        job.start()
        self.until(lambda: self.steps(job.snapshot()) == ["running"], "the command running")
        begun = time.monotonic()
        self.security.hang()
        self.assertTrue(job.join(20))
        self.assertLess(time.monotonic() - begun, 8.0)
        self.tripped(job.snapshot(), tuple(f"{field}_unknown" for field in sec.FIELDS))
        self.assertEqual(self.security.most, 1)                                 # never a second reader inside while one is stuck
        self.assertTrue(self.gone())

    # ---- between commands, before an allow, at the end ----------------------------------------------------------------

    def test_a_result_is_looked_at_before_the_next_card_is_shown(self) -> None:
        self.watch(1e9)                                                         # only the result's own look can see it
        job = self.make({"steps": [{"ps": DATE, "duration": 1.0}, {"ps": LIST, "duration": 0.01}], "tree": True})
        self.owner(job, "allow")
        job.start()
        self.until(lambda: self.steps(job.snapshot()) == ["running"], "the command running")
        self.security.flip(uac=sec.OFF)
        self.assertTrue(job.join(20))
        state = job.snapshot()
        self.tripped(state, ("uac_off",))
        self.assertEqual(state.asks, 1)                                         # the second card was never shown
        self.assertEqual(self.steps(state)[0], "done")                          # the first command did finish
        self.assertEqual([entry for entry in self.seen() if "ran" in entry].__len__(), 1)
        self.assertIsNone(state.ask)
        self.assertTrue(self.gone())

    def test_a_command_is_not_allowed_out_when_the_security_got_weaker_while_its_card_waited(self) -> None:
        self.watch(1e9)
        job = self.make({"steps": [{"ps": DATE, "duration": 0.01}], "tree": True})
        job.start()
        card = self.shown(job)
        self.security.flip(firewall_public=sec.OFF)
        self.assertTrue(job.answer(card.ask_id, "allow"))                       # the click itself is taken at once
        self.assertTrue(job.join(20))
        state = job.snapshot()
        self.tripped(state, ("firewall_public_off",))
        self.assertEqual(self.steps(state), ["denied"])
        self.assertNotIn("ran", {key for entry in self.seen() for key in entry})
        self.assertEqual(job._holding, "")
        self.assertTrue(self.gone())

    def test_the_click_never_waits_for_a_reader_that_hangs(self) -> None:
        self.watch(1e9)
        self.limit(1.5)
        job = self.make({"steps": [{"ps": DATE, "duration": 0.01}], "tree": True})
        job.start()
        card = self.shown(job)
        self.security.hang()
        begun = time.monotonic()
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.assertLess(time.monotonic() - begun, 0.5)
        self.assertTrue(job.join(20))
        self.tripped(job.snapshot(), tuple(f"{field}_unknown" for field in sec.FIELDS))
        self.assertNotIn("ran", {key for entry in self.seen() for key in entry})

    def test_one_more_look_at_the_end_whatever_the_end_was(self) -> None:
        self.watch(1e9)                                                         # nothing but the last look can see it
        for label, scenario, options, stop in (("done", {"steps": [{"sleep": 1.5}]}, {}, False),
                                               ("error", {"steps": [{"sleep": 1.5}], "end": "error"}, {}, False),
                                               ("turn cap", {"steps": [{"sleep": 1.5}], "end": "max_turns"}, {}, False),
                                               ("wall cap", {"end": "hang"}, {"wall_s": 2.0}, False),
                                               ("stopped", {"end": "hang"}, {}, True)):
            with self.subTest(label):
                self.fresh()
                job = self.make(scenario, **options)
                job.start()
                self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
                self.security.flip(firewall_domain=sec.OFF)
                if stop:
                    self.assertTrue(job.stop("stopped"))
                state = self.finish_started(job)
                self.tripped(state, ("firewall_domain_off",))
                self.assertEqual(len(state.notes), 1)
                self.assertEqual(state.notes[0].tone, "bad")
                self.assertFalse(self.job_dir.exists())                         # the end was carried out all the same

    def test_the_job_looks_at_the_start_before_each_allow_after_each_result_and_at_the_end(self) -> None:
        self.watch(1e9)                                                         # no look from the clock
        job = self.make({"steps": [{"ps": DATE}, {"ps": LIST}]})
        self.owner(job, "allow")
        state = self.finish(job)
        self.assertEqual((state.status, state.end_reason, state.tripped, state.notes), (cstate.DONE, "done", (), []))
        self.assertEqual(self.steps(state), ["done", "done"])
        self.assertEqual(self.security.reads, 1 + 2 * 2 + 1)

    def test_a_denied_command_is_looked_at_for_nothing_but_the_start_and_the_end(self) -> None:
        self.watch(1e9)
        job = self.make({"steps": [{"ps": DATE}, {"ps": REMOVE}]})
        self.owner(job, "deny")
        state = self.finish(job)
        self.assertEqual(self.steps(state), ["denied", "refused"])
        self.assertEqual(self.security.reads, 2)

    # ---- how it reads ---------------------------------------------------------------------------------------------------

    def test_the_reader_is_never_called_while_the_jobs_lock_is_held(self) -> None:
        self.watch(0.1)
        job = self.make({"steps": [{"ps": DATE, "duration": 0.8}, {"ps": LIST}]})
        owned: list[bool] = []
        real = job._check.read

        def look() -> Any:
            owned.append(job._lock._is_owned())
            return real()

        job._check.read = look                                                 # type: ignore[method-assign]
        self.owner(job, "allow")
        state = self.finish(job)
        self.assertEqual(self.steps(state), ["done", "done"])
        self.assertGreaterEqual(len(owned), 7)                  # the start, two before an allow, two after a result, the clock, the end
        self.assertNotIn(True, owned)

    def test_the_log_holds_only_the_fixed_words(self) -> None:
        self.watch(0.2)
        words = "Tidy SENTINEL-OWNER-WORDS up my files"
        job = self.make({"steps": [{"ps": DATE, "duration": 60, "description": "SENTINEL-DESCRIPTION"}], "tree": True}, words=words)
        self.owner(job, "allow")
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            job.start()
            self.until(lambda: self.steps(job.snapshot()) == ["running"], "the command running")
            self.security.raises = True                                         # the reader's own message must not reach a log
            self.assertTrue(job.join(20))
        state = job.snapshot()
        text = "\n".join(logs.output) + repr(job) + repr(state) + repr(job._check)
        for secret in ("SENTINEL", "Get-Date", "Tidy"):
            self.assertNotIn(secret, text)
        self.assertIn("PC j1", text)
        self.assertIn("antivirus_unknown", text)
        self.assertIn("(tripwire)", text)


class SpyProcess:
    """A process whose kill() tells the test (and then really kills)."""

    def __init__(self, real: Any, killed: Any) -> None:
        self._real, self._killed = real, killed

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)

    def kill(self) -> None:
        self._killed()
        self._real.kill()


class SpyRunner:
    def __init__(self, inner: Any, killed: Any) -> None:
        self.inner, self.killed = inner, killed

    def start(self, argv, *, stdin_text, env, cwd):
        return SpyProcess(self.inner.start(argv, stdin_text=stdin_text, env=env, cwd=cwd), self.killed)


def windows_state(**table: Any) -> sec.SecurityState:
    """A state read from a made-up Windows (so it has its parts): nothing set is the normal PC, all on."""
    return sec.state_from(WindowsTable(**table))


class TripwireFixTests(JobCase):
    """The fix list after the review and the attack run (FIX-pc-4.md): parts, a baseline that only goes up, a second chance for
    "unknown", nothing killed or read under the lock, a check that breaks is a trip."""

    fresh = TripwireTests.fresh
    watch = TripwireTests.watch
    limit = TripwireTests.limit
    tripped = TripwireTests.tripped
    finish_started = TripwireTests.finish_started

    def pause(self, seconds: float) -> None:
        self.enterContext(mock.patch.object(pcrun, "SECOND_LOOK_S", seconds))

    def running(self, scenario: dict[str, Any] | None = None, **options: Any) -> pcrun.PcJob:
        """A job with a command that never ends by itself, allowed and running."""
        job = self.make({"steps": [{"ps": DATE, "duration": 60}], "tree": True, **(scenario or {})}, **options)
        self.owner(job, "allow")
        job.start()
        self.until(lambda: self.steps(job.snapshot()) == ["running"], "the command running")
        return job

    # ---- 1. the parts ---------------------------------------------------------------------------------------------------

    def test_a_field_that_is_already_off_for_one_reason_does_not_hide_another_way_of_going_off(self) -> None:
        self.watch(0.2)
        public = f"{sec.FIREWALL_LOCAL}\\PublicProfile"
        self.security = FakeSecurity(windows_state(signs={sec.WSC_FIREWALL: 2}))                # the firewall sign: all three off
        job = self.running()
        self.security.state = windows_state(signs={sec.WSC_FIREWALL: 2}, values={(public, "EnableFirewall"): 0})
        self.assertTrue(job.join(20))
        self.tripped(job.snapshot(), ("firewall_public_off",))

    def test_a_part_going_off_stops_the_job_whichever_part_it_is(self) -> None:
        self.watch(0.2)
        for part, fields in sec.PART_FIELDS.items():
            with self.subTest(part):
                self.fresh()
                self.security = FakeSecurity(windows_state())
                job = self.running()
                self.security.flip_part(part, sec.OFF)
                self.assertTrue(job.join(20))
                self.tripped(job.snapshot(), tuple(f"{field}_off" for field in sec.SWITCHES if field in fields))

    # ---- 2. the baseline only goes up ----------------------------------------------------------------------------------------

    def test_a_bad_moment_at_the_start_or_a_thing_switched_on_mid_job_cannot_lower_the_bar(self) -> None:
        self.watch(0.2)
        bad = windows_state(values={(sec.DEFENDER, "DisableAntiSpyware"): 1}, down=("WinDefend",))     # realtime off at the start
        self.security = FakeSecurity(bad)
        job = self.running()
        self.security.state = windows_state()                                       # the owner switched it on
        seen = self.security.reads
        self.until(lambda: self.security.reads >= seen + 2, "two looks at the better state")
        self.assertEqual(job.snapshot().tripped, ())
        self.security.state = bad                                                   # and now it goes off again
        self.assertTrue(job.join(20))
        self.tripped(job.snapshot(), ("realtime_off",))

    def test_a_look_that_finds_nothing_weaker_lifts_the_baseline_part_by_part(self) -> None:
        self.watch(1e9)
        self.security = FakeSecurity(with_parts_off(windows_state(), "windefend", "mpssvc"))
        job = self.make({"steps": [{"ps": DATE, "duration": 1.0}, {"ps": LIST}]})
        self.owner(job, "allow")
        job.start()
        self.until(lambda: self.steps(job.snapshot()) == ["running"], "the first command running")
        self.assertEqual({name: value for name, value in job._baseline.parts if name in ("windefend", "mpssvc")},
                         {"windefend": sec.OFF, "mpssvc": sec.OFF})
        self.security.state = windows_state()
        self.finish_started(job)
        self.assertEqual({value for _, value in job._baseline.parts}, {sec.ON})        # lifted by the looks that found nothing weaker

    # ---- 3. one slow or failed read never kills a healthy job -------------------------------------------------------------------

    def test_one_unknown_read_does_not_kill_a_healthy_job_and_the_second_look_is_later(self) -> None:
        self.watch(0.2)
        job = self.make({"steps": [{"ps": DATE, "duration": 3.0}]})
        self.owner(job, "allow")
        job.start()
        self.until(lambda: self.steps(job.snapshot()) == ["running"], "the command running")
        self.security.once(sec.UNKNOWN_STATE)
        state = self.finish_started(job)
        self.assertEqual((state.status, state.end_reason, state.tripped, state.notes), (cstate.DONE, "done", (), []))
        index = self.security.scripted_at[0]
        self.assertGreaterEqual(self.security.times[index + 1] - self.security.times[index], 0.45)   # only the second look counts

    def test_two_unknown_reads_in_a_row_trip(self) -> None:
        self.watch(0.2)
        job = self.running()
        self.security.once(sec.UNKNOWN_STATE, sec.UNKNOWN_STATE)
        self.assertTrue(job.join(20))
        self.tripped(job.snapshot(), tuple(f"{field}_unknown" for field in sec.FIELDS))
        self.assertEqual(len(self.security.scripted_at), 2)

    def test_an_off_or_a_lower_prompt_trips_at_once_with_no_second_read(self) -> None:
        self.watch(0.2)
        for field, value, word in (("firewall_public", sec.OFF, "firewall_public_off"), ("uac_prompt", sec.ASKS, "uac_prompt_lower"),
                                   ("uac", sec.OFF, "uac_off")):
            with self.subTest(field):
                self.fresh()
                job = self.running()
                self.security.flip(**{field: value})
                flipped = time.monotonic()
                self.assertTrue(job.join(20))
                self.tripped(job.snapshot(), (word,))
                self.assertEqual(len([at for at in self.security.times if at >= flipped]), 1)

    def test_the_start_gets_a_second_look_before_security_unknown(self) -> None:
        self.security.once(sec.UNKNOWN_STATE)
        state = self.finish(self.make({"steps": [{"ps": DATE}]}))
        self.assertEqual((state.status, state.end_reason, state.notes), (cstate.DONE, "done", []))
        self.assertEqual(self.security.scripted_at, [0])
        self.assertGreaterEqual(self.security.times[1] - self.security.times[0], 0.45)

    def test_the_last_look_gets_a_second_look_too(self) -> None:
        self.watch(1e9)
        self.security.once(None, sec.UNKNOWN_STATE)                                   # the start is fine, the last look is unknown
        state = self.finish(self.make({"steps": [{"sleep": 0.3}]}))
        self.assertEqual((state.status, state.end_reason, state.tripped), (cstate.DONE, "done", ()))
        self.assertEqual(self.security.reads, 3)

    def test_a_stop_during_the_wait_ends_the_job_at_once_and_the_second_read_is_skipped_and_no_lock_is_held(self) -> None:
        self.watch(0.2)
        self.pause(5.0)
        job = self.running()
        self.security.once(sec.UNKNOWN_STATE)
        self.until(lambda: self.security.scripted_at, "the unknown read")
        begun = time.monotonic()
        job.snapshot()
        job.pending_asks
        self.assertLess(time.monotonic() - begun, 0.3)                                # the job's lock is free while it waits
        seen = self.security.reads
        stopped = time.monotonic()
        self.assertTrue(job.stop("stopped"))
        self.assertTrue(job.join(20))
        self.assertLess(time.monotonic() - stopped, 4.0)                              # not after the 5 s wait
        state = job.snapshot()
        self.assertEqual((state.status, state.end_reason, state.tripped), (cstate.STOPPED, "stopped", ()))
        self.assertEqual(self.security.reads, seen + 1)                               # only the last look; the second read was skipped

    def test_a_stop_during_the_start_wait_ends_it_and_skips_the_second_read(self) -> None:
        self.pause(5.0)
        self.security.once(sec.UNKNOWN_STATE)
        job = self.make({"steps": [{"ps": DATE}]})
        job.start()
        self.until(lambda: self.security.scripted_at, "the unknown read")
        begun = time.monotonic()
        self.assertTrue(job.stop("stopped"))
        self.assertTrue(job.join(20))
        self.assertLess(time.monotonic() - begun, 4.0)
        self.assertEqual((job.snapshot().status, self.security.reads, self.runner.argvs), (cstate.STOPPED, 1, []))

    # ---- 8. a broken state or a broken check cannot skip the clean-up ----------------------------------------------------------

    def test_a_state_changed_after_it_was_made_is_unknown_and_the_job_ends_cleanly(self) -> None:
        self.watch(0.2)
        job = self.running()
        broken = dataclasses.replace(STEADY)
        object.__setattr__(broken, "uac", "garbage")
        self.security.state = broken
        self.assertTrue(job.join(20))
        state = job.snapshot()
        self.tripped(state, tuple(f"{field}_unknown" for field in sec.FIELDS))
        self.assertFalse(self.job_dir.exists())
        self.assertIsNone(claude_job.active_job())

    def test_a_state_that_is_broken_at_the_start_does_not_start(self) -> None:
        broken = dataclasses.replace(STEADY)
        object.__setattr__(broken, "firewall_public", "garbage")
        self.security = FakeSecurity(broken)
        state = self.finish(self.make({}))
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "security_unknown"))

    def test_a_check_that_breaks_after_a_result_is_a_trip(self) -> None:
        self.watch(1e9)
        job = self.make({"steps": [{"ps": DATE, "duration": 0.5}, {"ps": LIST, "duration": 0.01}], "tree": True})
        real = job._weaker
        calls: list[int] = []

        def weaker(*args: Any, **kwargs: Any) -> Any:
            calls.append(1)
            if len(calls) == 2:                                                       # the look after the first result
                raise RuntimeError("SENTINEL-CHECK")
            return real(*args, **kwargs)

        job._weaker = weaker                                                          # type: ignore[method-assign]
        self.owner(job, "allow")
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            state = self.finish(job)
        self.tripped(state, (sec.CHECK_FAILED,))
        self.assertEqual(state.asks, 1)                                               # the next card was never shown
        self.assertEqual([note.text for note in state.notes], [sec.line((sec.CHECK_FAILED,))])
        self.assertIn("RuntimeError", "\n".join(logs.output))
        self.assertNotIn("SENTINEL", "\n".join(logs.output))

    def test_a_last_look_that_breaks_ends_as_tripwire_and_the_clean_up_still_runs(self) -> None:
        job = self.make({"steps": [{"ps": DATE}]})
        real = job._weaker

        def weaker(ending: bool = False) -> Any:
            if ending:
                raise RuntimeError("SENTINEL-END")
            return real()

        job._weaker = weaker                                                          # type: ignore[method-assign]
        self.owner(job, "allow")
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            state = self.finish(job)
        self.tripped(state, (sec.CHECK_FAILED,))
        self.assertFalse((self.job_dir / "mcp.json").exists())
        self.assertFalse(self.job_dir.exists())
        self.assertTrue(job._endpoint is not None and job._endpoint.closed)
        self.assertIsNone(claude_job.active_job())
        self.assertNotIn("SENTINEL", "\n".join(logs.output))

    def test_the_second_trip_adds_no_second_note_and_keeps_the_first_words(self) -> None:
        self.watch(1e9)
        job = self.running()
        job._tripwire(("uac_off",))
        job._tripwire(("firewall_public_off", "antivirus_off"))
        self.assertTrue(job.join(20))
        state = job.snapshot()
        self.tripped(state, ("uac_off",))
        self.assertEqual([(note.tone, note.text) for note in state.notes], [("bad", "Jarvis stopped the job: UAC went off")])

    # ---- 9 and 10. the kill ---------------------------------------------------------------------------------------------------

    def test_the_last_look_comes_after_the_kill(self) -> None:
        self.watch(1e9)
        events: list[str] = []
        self.security.events = events
        job = self.make({"end": "hang"})
        job._runner = SpyRunner(self.runner, lambda: events.append("kill"))
        job.start()
        self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
        with job._lock:                                                               # an end that did no kill itself
            job._end = (cstate.STOPPED, "stopped", "")
            job._cond.notify_all()
        self.assertTrue(job.join(20))
        last_read = max(index for index, event in enumerate(events) if event == "read")
        self.assertIn("kill", events[:last_read])

    def test_nothing_is_killed_under_the_lock_when_an_allow_is_stopped_by_the_tripwire(self) -> None:
        self.watch(1e9)
        owned: list[bool] = []
        job = self.make({"steps": [{"ps": DATE, "duration": 0.01}], "tree": True})
        job._runner = SpyRunner(self.runner, lambda: owned.append(job._lock._is_owned()))
        job.start()
        card = self.shown(job)
        self.security.flip(firewall_public=sec.OFF)
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.assertTrue(job.join(20))
        state = job.snapshot()
        self.tripped(state, ("firewall_public_off",))
        self.assertEqual(self.steps(state), ["denied"])
        self.assertNotIn("ran", {key for entry in self.seen() for key in entry})
        self.assertTrue(owned)                                                        # it was killed...
        self.assertNotIn(True, owned)                                                 # ...never with the lock held
        self.assertTrue(self.gone())


DOCS = "C:\\Users\\me\\Documents"


class LookJobTests(JobCase):
    """The look tool inside a PC job (BRIEF pc-5): listed, pre-allowed, expected, answered with no card and no wait, never under the
    job's lock, bounded, and its result never touches the one-command slot."""

    def setUp(self) -> None:
        super().setUp()
        self.reader = FakeLook()
        self.reader.add_folder(DOCS, entry("a.txt"), entry("b.txt"))
        self.reader.files[key_of("C:\\Users\\me\\notes.txt")] = b"hello"

    def tearDown(self) -> None:
        self.reader.gate.set()
        super().tearDown()

    def make_with(self, scenario: dict[str, Any], **options: Any) -> pcrun.PcJob:
        scenario = {"init": {"tools": ["PowerShell", LOOK]}, **scenario}
        return self.make(scenario, look_reader=self.reader, **options)

    def rpc(self, job: pcrun.PcJob, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self.until(lambda: job._endpoint is not None and job._endpoint.listed.is_set(), "the endpoint")
        return coder_fake_cli.post(job._endpoint.url, job._endpoint.token, method, params)

    def look(self, job: pcrun.PcJob, **given: Any) -> str:
        return self.rpc(job, "tools/call", {"name": "look", "arguments": given})["result"]["content"][0]["text"]

    def started(self, scenario: dict[str, Any] | None = None, **options: Any) -> pcrun.PcJob:
        job = self.make_with({"end": "hang", **(scenario or {})}, **options)
        job.start()
        self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
        return job

    # ---- the tool is the job's own ----------------------------------------------------------------------------------------

    def test_the_endpoint_lists_it_the_command_line_pre_allows_it_and_the_init_expects_it(self) -> None:
        job = self.started()
        tools = self.rpc(job, "tools/list", {})["result"]["tools"]
        self.assertEqual([tool["name"] for tool in tools], ["approve", "look"])
        self.assertEqual(tools[1]["inputSchema"]["properties"]["kind"]["enum"], list(plook.KINDS))
        argv = self.runner.argvs[0]
        self.assertEqual(argv, pc_argv.build_pc_argv("claude-fake.exe", mcp_config_file=self.job_dir / "mcp.json", own_tools=(LOOK,)))
        self.assertEqual(argv[argv.index("--allowedTools") + 1], LOOK)
        self.assertEqual(job._own, (LOOK,))
        self.assertIn("PowerShell", argv)

    def test_a_job_that_does_not_list_the_look_tool_in_its_init_does_not_start(self) -> None:
        state = self.finish(self.make({"init": {"tools": ["PowerShell"]}}, look_reader=self.reader))
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "init:tools"))

    def test_a_job_with_no_reader_has_no_look_tool(self) -> None:
        job = self.make({"end": "hang"})
        job.start()
        self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
        self.assertEqual([tool["name"] for tool in self.rpc(job, "tools/list", {})["result"]["tools"]], ["approve"])
        answer = self.rpc(job, "tools/call", {"name": "look", "arguments": {"kind": "services"}})
        self.assertIn("error", answer)
        self.assertEqual(self.reader.calls, [])
        self.assertNotIn("--allowedTools", self.runner.argvs[0])

    def test_a_look_is_not_a_tool_the_approve_path_knows_and_approve_is_not_a_look(self) -> None:
        job = self.started()
        answer = self.rpc(job, "tools/call", {"name": "nope", "arguments": {}})
        self.assertIn("error", answer)
        self.assertEqual(job._known("approve"), True)
        self.assertEqual((job._known("look"), job._known("mcp__jarvis__look"), job._known(None)), (True, False, False))

    # ---- no card, no wait --------------------------------------------------------------------------------------------------

    def test_a_look_in_a_real_run_has_no_card_and_leaves_a_count_and_the_kind(self) -> None:
        job = self.make_with({"steps": [{"look": "folder", "path": DOCS, "call": True}, {"look": "services", "call": True}]})
        state = self.finish(job)
        self.assertEqual((state.status, state.end_reason, state.asks, state.denied), (cstate.DONE, "done", 0, 0))
        self.assertEqual((state.looks, state.last_look, state.look_line), (2, "services", "Looked at 2 things"))
        first = json.loads(next(entry_["text"] for entry_ in self.seen() if entry_.get("look") == "folder"))
        self.assertEqual([row["name"] for row in first["data"]["entries"]], ["a.txt", "b.txt"])
        self.assertEqual(state.steps, [])                              # a look is no step and no card
        self.assertNotIn("a.txt", repr(state))

    def test_a_look_while_a_card_waits_neither_waits_for_it_nor_changes_it(self) -> None:
        job = self.make_with({"steps": [{"parallel": [{"ps": DATE}, {"look": "folder", "path": DOCS, "call": True, "delay": 0.2}]}]})
        job.start()
        card = self.shown(job)
        self.until(lambda: any(entry_.get("look") == "folder" for entry_ in self.seen()), "the look's answer")
        shown = job.snapshot().ask
        self.assertIsNotNone(shown)
        self.assertEqual(shown.ask_id, card.ask_id)                      # the same card, still waiting
        self.assertEqual(job.snapshot().looks, 1)
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.assertTrue(job.join(40))
        state = job.snapshot()
        self.assertEqual((state.status, state.asks, self.steps(state)), (cstate.DONE, 1, ["done"]))

    def test_a_look_while_a_command_runs_leaves_the_slot_alone(self) -> None:
        job = self.make_with({"end": "hang", "steps": [{"ps": DATE, "duration": 6}]})
        job.start()
        card = self.shown(job)
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.until(lambda: job._holding != "", "the slot")
        held = job._holding
        text = self.look(job, kind="folder", path=DOCS)
        self.assertIn('"data"', text)
        self.assertEqual((job._holding, job._settling), (held, ""))
        self.assertEqual(self.steps(job.snapshot()), ["running"])

    def test_an_own_tools_result_never_touches_the_slot_but_a_commands_does(self) -> None:
        job = self.make_with({})
        job._ledger.used("toolu_ps", "PowerShell")
        job._ledger.used("toolu_look", LOOK)
        for holding, settling in (("toolu_ps", ""), ("", ""), ("toolu_ps", "toolu_other")):
            job._holding, job._settling = holding, settling
            with job._lock:
                job._resulted("toolu_look", False)
            self.assertEqual((job._holding, job._settling), (holding, settling), (holding, settling))
        job._holding, job._settling = "toolu_ps", ""                     # the control: the held command's own result is what settles
        with job._lock:
            job._resulted("toolu_ps", False)
        self.assertEqual((job._holding, job._settling), ("toolu_ps", "toolu_ps"))

    def test_a_look_result_in_the_stream_while_a_command_runs_leaves_it_running(self) -> None:
        job = self.make_with({"end": "hang", "steps": [{"parallel": [{"ps": DATE, "duration": 8},
                                                                      {"look": "services", "call": True, "delay": 1.0}]}]})
        job.start()
        card = self.shown(job)
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.until(lambda: job._holding != "", "the slot")
        self.until(lambda: any(entry_.get("look") == "services" for entry_ in self.seen()), "the look's result")
        self.assertNotEqual(job._holding, "")                              # the command still holds the slot
        self.assertEqual(job._settling, "")
        self.assertEqual(self.steps(job.snapshot()), ["running"])
        self.assertEqual(job.snapshot().looks, 1)

    def test_a_look_reads_the_security_through_a_reader_of_its_own(self) -> None:
        job = self.make_with({})
        own = job._looker._security
        self.assertIsInstance(own, sec.BoundedReader)
        self.assertIsNot(own, job._check)
        with own._turn:                                                    # a look is in the middle of its read
            done: list[Any] = []
            thread = threading.Thread(target=lambda: done.append(job._check.read()), daemon=True)
            thread.start()
            thread.join(3)
            self.assertFalse(thread.is_alive())                            # the tripwire's read did not wait for it
        self.assertEqual(len(done), 1)

    def test_the_look_never_holds_the_jobs_lock_while_it_reads(self) -> None:
        job = self.started()

        def lock_is_free() -> bool:
            got = job._lock.acquire(blocking=False)
            if got:
                job._lock.release()
            return got

        self.reader.watch = lock_is_free
        for kind in ("services", "processes", "power_plan"):
            self.look(job, kind=kind)
        self.look(job, kind="folder", path=DOCS)
        self.assertEqual(len(self.reader.inside), 4)
        self.assertEqual(self.reader.inside, [True] * 4)

    def test_a_read_that_hangs_holds_nothing_and_answers_that_it_took_too_long(self) -> None:
        job = self.started()
        job._looker._limit_s = 0.3
        self.reader.hang.set()
        text = self.look(job, kind="services")
        self.assertEqual(text, plook.TOO_LONG_TEXT)
        self.assertTrue(job._lock.acquire(timeout=2))
        job._lock.release()
        self.assertEqual(job.snapshot().status, cstate.WORKING)           # the job goes on
        self.assertEqual(job.snapshot().looks, 0)                         # nothing was looked at

    def test_a_stop_during_a_look_ends_the_job_at_once(self) -> None:
        job = self.started()
        self.reader.hang.set()
        outcome: list[Any] = []

        def ask() -> None:
            try:
                outcome.append(self.look(job, kind="services"))
            except Exception as exc:  # noqa: BLE001 - the connection goes with the job
                outcome.append(type(exc).__name__)

        thread = threading.Thread(target=ask, daemon=True)
        thread.start()
        self.until(lambda: self.reader.count("services") == 1, "the read")
        begun = time.monotonic()
        job.stop("stopped")
        self.assertTrue(job.join(20))
        self.assertLess(time.monotonic() - begun, 15.0)
        state = job.snapshot()
        self.assertEqual((state.status, state.end_reason), (cstate.STOPPED, "stopped"))
        self.assertFalse(self.reader.gate.is_set())                        # the read was still stuck: the job did not wait for it
        thread.join(10)
        self.assertFalse(thread.is_alive())

    def test_a_look_after_the_end_is_told_so(self) -> None:
        job = self.started()
        job.stop("stopped")
        self.assertTrue(job.join(20))
        answer = job._tool("look", {"kind": "services"}, mock.Mock(abandoned=threading.Event()))
        self.assertEqual(answer.text, plook.ENDED_TEXT)
        self.assertEqual(self.reader.calls, [])

    def test_the_stop_flag_given_to_a_look_turns_true_with_the_end_and_with_a_dropped_connection(self) -> None:
        job = self.started()
        seen: list[Any] = []
        real = job._looker.answer_full

        def wrap(args: Any, stopped: Any = None) -> Any:
            seen.append(stopped)
            return real(args, stopped)

        job._looker.answer_full = wrap
        self.look(job, kind="power_plan")
        self.assertEqual(len(seen), 1)
        self.assertFalse(seen[0]())
        abandoned = threading.Event()
        job._tool("look", {"kind": "power_plan"}, mock.Mock(abandoned=abandoned))
        self.assertFalse(seen[1]())
        abandoned.set()
        self.assertTrue(seen[1]())                                          # the caller went away: stop reading
        job.stop("stopped")
        self.assertTrue(job.join(20))
        self.assertTrue(seen[0]())                                          # the job ended: stop reading

    # ---- what is kept and what is logged -----------------------------------------------------------------------------------

    def test_only_a_look_that_gave_something_is_counted(self) -> None:
        job = self.started()
        self.look(job, kind="services")
        self.look(job, kind="registry", path="HKCU\\Environment")      # refused
        self.look(job, kind="nope")                                        # not a look
        self.reader.files[key_of("C:\\Users\\me\\Documents\\seed.txt")] = b"x"
        self.disk.files[corpus._key("C:\\Users\\me\\Documents\\seed.txt")] = 1
        self.assertEqual(self.look(job, kind="file_head", path="C:\\Users\\me\\Documents\\seed.txt"), plook.NEEDS_OK_TEXT)   # "needs the OK"
        self.look(job, kind="power_plan")
        state = job.snapshot()
        self.assertEqual((state.looks, state.last_look, state.look_line), (2, "power_plan", "Looked at 2 things"))
        self.assertEqual(pstate.PcJobState("x", "t").look_line, "")
        one = pstate.PcJobState("x", "t")
        one.looked("folder")
        self.assertEqual(one.look_line, "Looked at 1 thing")
        one.looked("not a word; with \\ junk")
        self.assertEqual(one.last_look, "")

    def test_a_log_holds_the_kind_and_a_count_never_a_path_a_key_a_name_or_a_text(self) -> None:
        self.reader.add_folder(DOCS, entry("SENTINEL-FILE-NAME.txt"), entry("b.txt"))
        self.reader.files[key_of("C:\\Users\\me\\notes.txt")] = b"SENTINEL-FILE-TEXT"
        self.reader.keys[("HKCU", ("software", "sentinelkey"))] = plook.RegKey((plook.RegValue("SentinelValue", "string", "SENTINEL-VALUE"),),
                                                                              ("SentinelSub",))
        job = self.started()
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.look(job, kind="folder", path=DOCS)
            self.look(job, kind="file_head", path="C:\\Users\\me\\notes.txt")
            self.look(job, kind="registry", path="HKCU\\Software\\SentinelKey")
            self.look(job, kind="registry", path="HKCU\\Environment")
            self.look(job, kind="services")
        text = "\n".join(logs.output) + repr(job) + repr(job._looker) + repr(job.snapshot())
        for secret in ("SENTINEL", "Sentinel", "Documents", "notes.txt", "Users", "Environment", "Spooler", "HKCU", "hello"):
            self.assertNotIn(secret, text)
        self.assertIn("PC j1: look folder (2 entries, ok)", text)
        self.assertIn("PC j1: look file_head (1 entries, ok)", text)
        self.assertIn("PC j1: look registry (0 entries, refused_limit1)", text)
        self.assertIn("PC j1: look services (2 entries, ok)", text)

    def test_security_state_through_the_job_changes_nothing_in_the_tripwires_baseline(self) -> None:
        job = self.started()
        self.until(lambda: job._baseline is not None, "the baseline")
        baseline = job._baseline
        reads = self.security.reads
        data = json.loads(self.look(job, kind="security_state"))["data"]
        self.assertEqual((data["antivirus"], data["realtime"], data["uac_prompt"]), ("on", "on", "secure_desktop"))
        self.assertIs(job._baseline, baseline)
        self.security.flip(realtime=sec.OFF)                                # weaker: the look says so, and only says so
        data = json.loads(self.look(job, kind="security_state"))["data"]
        self.assertEqual(data["realtime"], "off")
        self.assertIs(job._baseline, baseline)
        self.assertGreater(self.security.reads, reads)

    def test_the_jobs_environment_folder_dirs_and_disk_are_the_looks(self) -> None:
        job = self.make_with({})
        policy_job, disk = job._looker._judged_job()                         # the policy's view of the PC, made for each look
        self.assertEqual(policy_job.folder, str(self.work))
        self.assertEqual(policy_job.jarvis_dirs, tuple(corpus.JARVIS_DIRS))
        self.assertIs(disk._disk, self.disk)                                  # (over the job's own disk, which it asks once a path)
        self.assertIs(policy_job.disk, disk)
        self.assertEqual(dict(policy_job.environ), dict(job._environ))
        self.assertIsNone(policy_job.parser)                                 # no PowerShell parser: the shared rules are Python


# ==========================================================================================================================
# Undo in the runner, and the recycle tool (BRIEF pc-6 items 3 and 4, built in pc-7)
# ==========================================================================================================================

ME = "C:\\Users\\me"
NOTES = ME + "\\notes.txt"
NEWFILE = ME + "\\newfile.txt"
ROWS = {row.id: row for row in corpus.read_bypass()}
WRITE = ROWS["ok_set_content_existing"].command           # Set-Content -Path C:\Users\me\notes.txt -Value 'hello'  (a file that is there)
MAKE = ROWS["ok_set_content_new"].command                 # Set-Content C:\Users\me\newfile.txt 'hello'              (a file that is not)
DARK = ROWS["ok_set_registry_dark"].command
DARK_PARTS = ("Software", "Microsoft", "Windows", "CurrentVersion", "Themes", "Personalize")
RECYCLE = rtool.TOOL


class UndoJobCase(JobCase):
    """A PC job with a journal in a temporary folder and a made-up PC for Undo (the same pretend disk, registry and Recycle Bin the
    undo tests use); the commands never run - a test does what the command would have done."""

    def setUp(self) -> None:
        super().setUp()
        self.fake = FakeDesktopBackend(self.root / "disk")
        for folder in (ME, DOCS, DOCS + "\\Stuff", ME + "\\Backup", ME + "\\Downloads"):
            self.fake.make_dir(folder)
        self.fake.make_file(NOTES, b"old")
        self.registry = FakeRegistry()
        self.files = PretendFiles(self.fake)
        self.bin = FakeRecycleBin(self.fake)
        self.journal_root = self.root / "journal"
        self.addCleanup(self.files.gate.set)
        self.addCleanup(self.registry.gate.set)

    def make(self, scenario: dict[str, Any], *, words: str = WORDS, runner: Any = None, **options: Any) -> pcrun.PcJob:
        options.setdefault("journal_folder", self.journal_root)
        options.setdefault("seams", pundo.Seams(self.files, self.registry, self.bin))
        if options["journal_folder"] is not None:
            scenario = {"init": {"tools": ["PowerShell", RECYCLE]}, **scenario}
        return super().make(scenario, words=words, runner=runner, **options)

    def journal(self) -> pjournal.PcJournal:
        return pjournal.PcJournal(self.journal_root, "j1")

    def lines(self) -> list[dict[str, Any]]:
        path = self.journal().path
        return [json.loads(line) for line in path.read_text("ascii").splitlines() if line.strip()] if path.exists() else []

    def litter(self) -> list[str]:
        folder = self.journal_root / "pc"
        return sorted(each.name for each in folder.iterdir()) if folder.exists() else []

    def state_of(self, seq: int) -> str:
        return self.journal().items()[seq].state

    def read(self, path: str) -> bytes:
        return Path(self.fake.real(path)).read_bytes()

    def there(self, path: str) -> bool:
        return os.path.lexists(self.fake.real(path))

    def running(self, job: pcrun.PcJob, *statuses: str) -> None:
        self.until(lambda: self.steps(job.snapshot()) == list(statuses), f"the steps {statuses}")

    def things(self, count: int = 2) -> tuple[str, ...]:
        paths = tuple(f"{DOCS}\\gone{number}.txt" for number in range(1, count + 1))
        for number, path in enumerate(paths, 1):
            self.fake.make_file(path, f"content {number}".encode())
        return paths

    def run_two(self) -> pcrun.PcJob:
        """Two commands, each really done by the test while the fake CLI waits to give their result; then the job ends."""
        job = self.make({"steps": [{"ps": WRITE, "duration": 1.0}, {"ps": MAKE, "duration": 1.0}]})
        self.owner(job, "allow")
        job.start()
        self.running(job, "running")
        self.fake.make_file(NOTES, b"hello")
        self.running(job, "done", "running")
        self.fake.make_file(NEWFILE, b"hello")
        self.assertTrue(job.join(40))
        return job


class UndoLineTests(UndoJobCase):
    def test_a_card_carries_jarvis_own_undo_line_or_says_it_cannot_be_undone(self) -> None:
        job = self.make({"end": "hang", "steps": [{"ps": WRITE}]})
        job.start()
        card = self.shown(job)
        self.assertEqual(card.undo_line, "Undo: puts the file back as it was (3 bytes).")
        self.assertEqual(job.snapshot().steps[0].undo_line, card.undo_line)
        self.assertEqual((self.lines(), self.litter()), ([], []))               # reading is not saving: nothing is written yet
        self.assertEqual(card.undo_shape, dec.U_FILE_WRITE)

    def test_a_command_with_no_undo_says_so(self) -> None:
        job = self.make({"end": "hang", "steps": [{"ps": LIST}]})
        job.start()
        card = self.shown(job)
        self.assertEqual((card.undo_shape, card.undo_line), ("", pundo.CANT))
        self.assertEqual(job.snapshot().steps[0].undo_line, pundo.CANT)

    def test_a_job_with_no_journal_says_it_cannot_be_undone_and_runs_as_before(self) -> None:
        job = self.make({"steps": [{"ps": WRITE}]}, journal_folder=None)
        self.owner(job, "allow")
        state = self.finish(job)
        self.assertEqual(self.steps(state), ["done"])
        self.assertEqual((state.steps[0].undo_line, state.steps[0].undo_state), (pundo.CANT, ""))
        self.assertFalse(self.journal_root.exists())
        self.assertEqual(job.undo(1), pundo.Outcome(pundo.REFUSED, pcrun.UNDO_OFF))
        self.assertEqual(job.undo_job(), pundo.JobUndo(((0, pundo.Outcome(pundo.REFUSED, pcrun.UNDO_OFF)),), -1))
        self.assertNotIn(RECYCLE, job._own)

    def test_what_cannot_be_saved_is_said_on_the_card(self) -> None:
        os.link(self.fake.real(NOTES), self.fake.real(ME + "\\other-name.txt"))      # a hard link: never put back
        job = self.make({"end": "hang", "steps": [{"ps": WRITE}]})
        job.start()
        self.assertEqual(self.shown(job).undo_line, pundo.CANT)

    def test_a_registry_command_says_what_it_puts_back(self) -> None:
        self.registry.put(DARK_PARTS, "AppsUseLightTheme", "dword", 1)
        job = self.make({"end": "hang", "steps": [{"ps": DARK}]})
        job.start()
        self.assertEqual(self.shown(job).undo_line, "Undo: puts it back to 1.")


class ClickOrderTests(UndoJobCase):
    """After the click: policy again, the security look, the before-state again, the journal's "doing", and only then the allow."""

    def test_the_order_is_policy_security_before_state_journal_allow(self) -> None:
        events: list[str] = []
        job = self.make({"end": "hang", "steps": [{"ps": WRITE}]})
        assert job._undo is not None
        real_decide, real_allow, real_prepare, real_begin = policy.decide, pcrun._allow, job._undo.prepare, job._undo.begin
        self.security.events = events
        job._undo.prepare = lambda decision: (events.append("prepare"), real_prepare(decision))[1]       # type: ignore[method-assign]
        job._undo.begin = lambda *args: (events.append("begin"), real_begin(*args))[1]                   # type: ignore[method-assign]
        seen: list[Any] = []

        def allow(given: Any) -> Any:
            seen.append((self.state_of(1), self.read(NOTES)))              # what is on disk at the moment the allow goes out
            events.append("allow")
            return real_allow(given)

        with mock.patch.object(pcrun.policy, "decide", lambda tool, given, job_: (events.append("decide"), real_decide(tool, given, job_))[1]), \
                mock.patch.object(pcrun, "_allow", allow):
            job.start()
            card = self.shown(job)
            events.clear()
            self.assertTrue(job.answer(card.ask_id, "allow"))
            self.until(lambda: "allow" in events, "the allow")
        self.assertEqual(events[:5], ["decide", "read", "prepare", "begin", "allow"])        # (then the look after the result)
        self.assertEqual(seen, [("doing", b"old")])                        # the "doing" line is saved, the command has not run
        self.assertEqual(self.journal().read_kept(1), b"old")

    def test_a_policy_that_says_something_else_writes_nothing(self) -> None:
        job = self.make({"end": "hang", "steps": [{"ps": WRITE}]})
        job.start()
        card = self.shown(job)
        self.disk.files.pop(corpus._key(NOTES))                            # the policy's own view: the file is gone, so it would be a new one
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.until(lambda: self.steps(job.snapshot()) == ["changed"], "changed")
        self.assertEqual(self.answers()[0]["message"], pcrun.CHANGED_TEXT)
        self.assertEqual((self.lines(), self.litter()), ([], []))
        self.assertNotIn("ran", {key for entry in self.seen() for key in entry})

    def test_a_security_that_got_weaker_writes_nothing(self) -> None:
        job = self.make({"end": "hang", "steps": [{"ps": WRITE}]})
        job.start()
        card = self.shown(job)
        self.security.flip(realtime=sec.OFF)
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.assertTrue(job.join(30))
        state = job.snapshot()
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "tripwire"))
        self.assertEqual(self.steps(state), ["denied"])
        self.assertEqual((self.lines(), self.litter()), ([], []))

    def test_a_before_state_that_changed_while_the_card_waited_is_changed_and_nothing_runs(self) -> None:
        job = self.make({"end": "hang", "steps": [{"ps": WRITE}]})
        job.start()
        card = self.shown(job)
        self.fake.make_file(NOTES, b"somebody else changed it meanwhile")
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.until(lambda: self.steps(job.snapshot()) == ["changed"], "changed")
        self.assertEqual((self.answers()[0]["behavior"], self.answers()[0]["message"]), ("deny", pcrun.CHANGED_TEXT))
        self.assertNotIn("ran", {key for entry in self.seen() for key in entry})
        self.assertEqual((self.lines(), self.litter()), ([], []))
        self.assertEqual(job._holding, "")                                  # the slot is free
        self.assertEqual(self.read(NOTES), b"somebody else changed it meanwhile")

    def test_a_registry_value_that_changed_while_the_card_waited_is_changed(self) -> None:
        self.registry.put(DARK_PARTS, "AppsUseLightTheme", "dword", 1)
        job = self.make({"end": "hang", "steps": [{"ps": DARK}]})
        job.start()
        card = self.shown(job)
        self.registry.put(DARK_PARTS, "AppsUseLightTheme", "dword", 0)
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.until(lambda: self.steps(job.snapshot()) == ["changed"], "changed")
        self.assertEqual((self.lines(), self.registry.count("write_value")), ([], 0))

    def test_a_file_that_appeared_while_the_card_waited_is_changed_too(self) -> None:
        job = self.make({"end": "hang", "steps": [{"ps": MAKE}]})
        job.start()
        card = self.shown(job)
        self.assertEqual(card.undo_shape, dec.U_NEW_ITEM)
        self.fake.make_file(NEWFILE, b"the owner made it meanwhile")        # the policy's disk does not know: its card is the same
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.until(lambda: self.steps(job.snapshot()) == ["changed"], "changed")
        self.assertEqual(self.lines(), [])

    def test_a_journal_that_cannot_be_written_runs_nothing(self) -> None:
        job = self.make({"end": "hang", "steps": [{"ps": WRITE}]})
        job.start()
        card = self.shown(job)
        with mock.patch("os.fsync", side_effect=OSError(errno.ENOSPC, "full")):          # no room: the kept bytes cannot be saved
            self.assertTrue(job.answer(card.ask_id, "allow"))
            self.until(lambda: self.steps(job.snapshot()) == ["denied"], "denied")
        self.assertEqual((self.answers()[0]["behavior"], self.answers()[0]["message"]), ("deny", pcrun.JOURNAL_TEXT))
        self.assertNotIn("ran", {key for entry in self.seen() for key in entry})
        self.assertEqual((self.lines(), self.litter(), job._holding), ([], [], ""))

    def test_a_doing_line_that_cannot_be_appended_runs_nothing(self) -> None:
        job = self.make({"end": "hang", "steps": [{"ps": WRITE}]})
        assert job._undo is not None
        real = job._undo.ctx.journal.append

        def append(record: pjournal.PcRecord) -> pjournal.PcRecord:
            if record.state == pjournal.DOING:
                raise pjournal.JournalError(28, "full")
            return real(record)

        job._undo.ctx.journal.append = append                              # type: ignore[method-assign]
        job.start()
        card = self.shown(job)
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.until(lambda: self.steps(job.snapshot()) == ["denied"], "denied")
        self.assertEqual(self.answers()[0]["message"], pcrun.JOURNAL_TEXT)
        self.assertNotIn("ran", {key for entry in self.seen() for key in entry})

    def test_a_job_that_ends_after_the_doing_line_closes_it_as_not_run(self) -> None:
        job = self.make({"end": "hang", "steps": [{"ps": WRITE}]})
        assert job._undo is not None
        real_begin = job._undo.begin

        def begin(seq: int, before: Any) -> Any:
            record = real_begin(seq, before)
            job.stop("stopped")                                            # the job ends right after the line is saved
            return record

        job._undo.begin = begin                                            # type: ignore[method-assign]
        job.start()
        self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
        self.assertTrue(job.join(30))
        self.until(lambda: self.journal().items()[1].state == "failed", "the line closed")
        self.assertEqual(self.steps(job.snapshot()), ["denied"])
        self.assertEqual(self.journal().items()[1].last.reason, "not_run")
        self.assertEqual(job.undo(1), pundo.Outcome(pundo.UNDONE, pundo.R_NOTHING))        # nothing ran: nothing to put back
        self.assertEqual(self.read(NOTES), b"old")

    def test_a_call_given_up_on_after_the_doing_line_closes_it_as_not_run(self) -> None:
        job = self.make({})
        assert job._undo is not None
        call, out = Call(), []
        real_begin = job._undo.begin

        def begin(seq: int, before: Any) -> Any:
            record = real_begin(seq, before)
            call.abandoned.set()                                           # Claude Code gave up on the call
            return record

        job._undo.begin = begin                                            # type: ignore[method-assign]
        thread = threading.Thread(target=lambda: out.append(job._decide("PowerShell", {"command": WRITE}, "t1", "", call)), daemon=True)
        thread.start()
        self.owners.append(thread)
        self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
        thread.join(10)
        self.assertEqual(json.loads(out[0].text)["behavior"], "deny")
        self.assertEqual((self.journal().items()[1].state, job._holding, self.steps(job.snapshot())), ("failed", "", ["denied"]))

    def test_a_begin_that_raises_runs_nothing(self) -> None:
        job = self.make({})
        assert job._undo is not None
        real_begin = job._undo.begin

        def begin(seq: int, before: Any) -> Any:
            real_begin(seq, before)
            raise RuntimeError("SENTINEL-AFTER-BEGIN")

        job._undo.begin = begin                                            # type: ignore[method-assign]
        out: list[Any] = []
        thread = threading.Thread(target=lambda: out.append(job._decide("PowerShell", {"command": WRITE}, "t1", "", Call())), daemon=True)
        thread.start()
        self.owners.append(thread)
        self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
        thread.join(10)
        self.assertEqual(json.loads(out[0].text), {"behavior": "deny", "message": pcrun.JOURNAL_TEXT})
        self.assertEqual((job._holding, self.steps(job.snapshot())), ("", ["denied"]))


class JournalLifeTests(UndoJobCase):
    def test_each_command_is_saved_before_and_closed_after_with_what_it_left(self) -> None:
        job = self.run_two()
        state = job.snapshot()
        self.assertEqual((state.status, self.steps(state)), (cstate.DONE, ["done", "done"]))
        items = self.journal().items()
        self.assertEqual({seq: item.state for seq, item in items.items()}, {1: "done", 2: "done"})
        self.assertEqual(items[1].doing.data["sha"], pundo.sha(b"old"))
        self.assertEqual(items[1].done.data["sha"], pundo.sha(b"hello"))
        self.assertEqual(items[2].done.data["there"], True)
        self.assertEqual([step.undo_state for step in state.steps], ["", ""])

    def test_an_error_result_closes_the_line_as_failed(self) -> None:
        job = self.make({"steps": [{"ps": WRITE, "duration": 0.5, "error": True}]})
        self.owner(job, "allow")
        state = self.finish(job)
        self.assertEqual(self.steps(state), ["failed"])
        self.assertEqual(self.state_of(1), "failed")
        self.assertEqual(job.undo(1), pundo.Outcome(pundo.UNDONE, pundo.R_NOTHING))        # it did not change anything

    def test_the_next_card_is_not_shown_before_the_line_is_closed(self) -> None:
        job = self.make({"steps": [{"parallel": [{"ps": WRITE, "id": "A", "duration": 0.5}, {"ps": MAKE, "id": "B", "delay": 0.2}]}]})
        assert job._undo is not None
        real_end = job._undo.end
        seen: list[Any] = []

        def end(seq: int, before: Any, ok: bool, after: Any = None, reason: str = "") -> Any:
            seen.append((seq, job.snapshot().ask))                         # the second card is queued, not shown yet
            return real_end(seq, before, ok, after, reason)

        job._undo.end = end                                                # type: ignore[method-assign]
        self.owner(job, "allow")
        self.assertEqual(self.finish(job).status, cstate.DONE)
        self.assertEqual(seen[0], (1, None))

    def test_a_job_that_ends_mid_command_leaves_doing_and_says_one_step_may_be_half_done(self) -> None:
        job = self.make({"steps": [{"ps": WRITE, "duration": 60}]})
        self.owner(job, "allow")
        job.start()
        self.running(job, "running")
        self.fake.make_file(NOTES, b"half of it")
        job.stop("stopped")
        self.assertTrue(job.join(30))
        state = job.snapshot()
        self.assertEqual(self.steps(state), ["stopped_halfway"])
        self.assertEqual([(note.tone, note.text) for note in state.notes], [("bad", pcrun.HALF_DONE_TEXT)])
        self.assertEqual(self.state_of(1), "doing")                          # no "done": the end state says it may be half done
        asked = job.undo(1)                                                  # a "doing" with no end is offered, asking the owner
        self.assertEqual((asked.kind, asked.now, asked.back), (pundo.ASK, "a file of 10 bytes", "the old file (3 bytes)"))
        self.assertEqual(job.snapshot().steps[0].undo_state, "asks")
        self.assertEqual(self.read(NOTES), b"half of it")
        self.assertEqual(job.undo(1, asked.token), pundo.Outcome(pundo.UNDONE))
        self.assertEqual((self.read(NOTES), job.snapshot().steps[0].undo_state), (b"old", "undone"))

    def test_a_step_that_never_ran_leaves_no_note_and_no_line(self) -> None:
        job = self.make({"steps": [{"ps": WRITE}]})
        self.owner(job, "deny")
        state = self.finish(job)
        self.assertEqual((self.steps(state), state.notes, self.lines()), (["denied"], [], []))


class UndoAfterTheEndTests(UndoJobCase):
    def test_undo_before_the_end_is_refused_with_a_fixed_word(self) -> None:
        job = self.make({"steps": [{"ps": WRITE, "duration": 60}]})
        self.owner(job, "allow")
        job.start()
        self.running(job, "running")
        self.fake.make_file(NOTES, b"changing")
        self.assertEqual(job.undo(1), pundo.Outcome(pundo.REFUSED, pcrun.UNDO_WAIT))
        self.assertEqual(job.undo(1, "token"), pundo.Outcome(pundo.REFUSED, pcrun.UNDO_WAIT))
        self.assertEqual(job.undo_job(), pundo.JobUndo(((0, pundo.Outcome(pundo.REFUSED, pcrun.UNDO_WAIT)),), -1))
        self.assertEqual((self.read(NOTES), job.snapshot().steps[0].undo_state), (b"changing", ""))
        self.assertEqual(self.state_of(1), "doing")                          # nothing was recorded either
        job.stop("stopped")
        self.assertTrue(job.join(30))

    def test_undo_after_the_end_puts_one_step_back_and_the_snapshot_says_so(self) -> None:
        job = self.run_two()
        self.assertEqual(job.undo(2), pundo.Outcome(pundo.UNDONE))
        self.assertFalse(self.there(NEWFILE))
        self.assertEqual(self.bin.recycled, [NEWFILE])
        steps = job.snapshot().steps
        self.assertEqual([(step.n, step.undo_state, step.undo_reason) for step in steps], [(1, "", ""), (2, "undone", "")])
        self.assertEqual(job.undo(2), pundo.Outcome(pundo.REFUSED, "not_undoable"))      # once
        self.assertEqual((job.snapshot().steps[1].undo_state, job.snapshot().steps[1].undo_reason), ("undone", ""))     # (it stays undone)

    def test_a_step_that_changed_since_asks_and_the_owners_yes_is_the_token(self) -> None:
        job = self.run_two()
        self.fake.make_file(NOTES, b"the owner edited it afterwards")
        asked = job.undo(1)
        self.assertEqual(asked.kind, pundo.ASK)
        self.assertEqual(job.snapshot().steps[0].undo_state, "asks")
        self.assertEqual(self.read(NOTES), b"the owner edited it afterwards")
        self.assertEqual(job.undo(1, "not the token").kind, pundo.ASK)
        self.assertEqual(job.undo(1, None).kind, pundo.ASK)
        self.assertEqual(job.undo(1, asked.token), pundo.Outcome(pundo.UNDONE))
        self.assertEqual((self.read(NOTES), job.snapshot().steps[0].undo_state), (b"old", "undone"))

    def test_undo_job_goes_newest_first_and_each_step_says_what_came_of_it(self) -> None:
        job = self.run_two()
        result = job.undo_job()
        self.assertEqual((result.complete, [(seq, outcome.kind) for seq, outcome in result.results]), (True, [(2, "undone"), (1, "undone")]))
        self.assertEqual([step.undo_state for step in job.snapshot().steps], ["undone", "undone"])
        self.assertEqual((self.read(NOTES), self.there(NEWFILE)), (b"old", False))

    def test_undo_job_stops_at_a_step_that_asks_and_goes_on_with_the_token(self) -> None:
        job = self.run_two()
        self.fake.make_file(NOTES, b"edited")
        result = job.undo_job()
        self.assertEqual((result.stopped, [(seq, outcome.kind) for seq, outcome in result.results]), (1, [(2, "undone"), (1, "ask")]))
        self.assertEqual([step.undo_state for step in job.snapshot().steps], ["asks", "undone"])
        again = job.undo_job({1: result.results[-1][1].token})
        self.assertEqual((again.complete, self.read(NOTES)), (True, b"old"))

    def test_it_never_raises(self) -> None:
        job = self.run_two()
        assert job._undo is not None
        for step in ("1", None, 1.5, [1], True, 99, -1, 0):
            with self.subTest(step=step):
                self.assertEqual(job.undo(step).kind, pundo.REFUSED)               # type: ignore[arg-type]
        self.assertEqual(job.undo_job("junk").complete, True)                      # type: ignore[arg-type]
        with mock.patch.object(job._undo, "undo", side_effect=RuntimeError("boom")):
            self.assertEqual(job.undo(1), pundo.Outcome(pundo.REFUSED, pundo.R_FAILED))
        with mock.patch.object(job._undo, "undo_job", side_effect=RuntimeError("boom")):
            self.assertEqual(job.undo_job().stopped, -1)

    def test_a_new_job_on_the_same_journal_undoes_after_a_restart(self) -> None:
        job = self.run_two()
        self.assertTrue(job.finished)
        restarted = self.make({}, job_dir=self.root / "jobs" / "after-restart")      # never started: only its journal and its id
        self.assertEqual(restarted.job_id, "j1")
        result = restarted.undo_job()
        self.assertEqual((result.complete, [(seq, outcome.kind) for seq, outcome in result.results]), (True, [(2, "undone"), (1, "undone")]))
        self.assertEqual((self.read(NOTES), self.there(NEWFILE)), (b"old", False))
        self.assertEqual(restarted.undo(1), pundo.Outcome(pundo.REFUSED, "not_undoable"))

    def test_a_plain_undo_on_the_same_journal_does_it_too(self) -> None:
        self.run_two()
        plain = pundo.PcUndo(self.journal(), policy.PolicyJob(parser=None, environ=corpus.ENVIRON, jarvis_dirs=corpus.JARVIS_DIRS,
                                                                folder=corpus.JOB_FOLDER, disk=corpus.FakeDisk()),    # type: ignore[arg-type]
                             self.files, self.registry, self.bin)
        self.assertEqual(plain.undo_job().complete, True)
        self.assertEqual((self.read(NOTES), self.there(NEWFILE)), (b"old", False))

    def test_a_registry_step_is_put_back_after_the_end_too(self) -> None:
        self.registry.put(DARK_PARTS, "AppsUseLightTheme", "dword", 1)
        job = self.make({"steps": [{"ps": DARK, "duration": 1.0}]})
        self.owner(job, "allow")
        job.start()
        self.running(job, "running")
        self.registry.put(DARK_PARTS, "AppsUseLightTheme", "dword", 0)
        self.assertTrue(job.join(30))
        self.assertEqual(job.undo(1), pundo.Outcome(pundo.UNDONE))
        self.assertEqual(self.registry.get(DARK_PARTS, "AppsUseLightTheme"), pundo.RegData("dword", 1))

    def test_the_log_of_an_undo_holds_shapes_and_states_never_a_path(self) -> None:
        job = self.run_two()
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            logging.getLogger("briefing_reader").info("start")
            job.undo_job()
        text = "\n".join(logs.output) + repr(job) + repr(job.snapshot())
        for word in ("notes.txt", "newfile", "Users", "hello"):
            self.assertNotIn(word, text)
        self.assertIn("PC undo: write_file undone", text)


class RecycleToolCase(UndoJobCase):
    def call(self, job: pcrun.PcJob, paths: Any, out: list[Any], call: Call | None = None) -> threading.Thread:
        thread = threading.Thread(target=lambda: out.append(job._tool("recycle", {"paths": paths}, call or Call())), daemon=True)
        thread.start()
        self.owners.append(thread)
        return thread

    def no_bin_call(self) -> bool:
        return not any(method == "recycle_item" for method, _path in self.bin.calls)


class RecycleCardTests(RecycleToolCase):
    def test_the_card_names_every_path_and_nothing_is_moved_before_the_click(self) -> None:
        paths = self.things(3)
        job = self.make({})
        out: list[Any] = []
        self.call(job, list(paths), out)
        card = self.shown(job)
        self.assertEqual(card.detail.split("\n"), list(paths))
        self.assertEqual((card.undo_shape, card.reason, card.risk), (dec.U_RECYCLE, "", "plain"))
        self.assertEqual(card.what, "Moves 3 items to the Recycle Bin (nothing is deleted for good)")
        self.assertEqual(card.undo_line, "Undo: takes all 3 back out of the Recycle Bin.")
        self.assertEqual(job.snapshot().steps[0].undo_line, card.undo_line)
        self.assertEqual(self.steps(job.snapshot()), ["waiting"])
        self.assertTrue(self.no_bin_call())
        self.assertEqual(self.lines(), [])
        self.assertTrue(all(self.there(path) for path in paths))
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.until(lambda: out, "the answer")
        self.assertEqual(out[0].text, rtool.moved_text(3))
        self.assertEqual(self.bin.recycled, list(paths))
        self.assertEqual((self.steps(job.snapshot()), job._holding), (["done"], ""))
        self.assertEqual(self.state_of(1), "done")

    def test_twenty_paths_are_one_card_one_click_and_twenty_one_are_no_card(self) -> None:
        paths = self.things(20)
        job = self.make({})
        out: list[Any] = []
        self.call(job, list(paths), out)
        card = self.shown(job)
        self.assertEqual(len(card.detail.split("\n")), 20)
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.until(lambda: out, "the answer")
        self.assertEqual((out[0].text, len(self.bin.recycled), job.snapshot().asks), (rtool.moved_text(20), 20, 1))
        again = self.make({}, job_dir=self.root / "jobs" / "j2", job_id="j2")
        more = [*paths, DOCS + "\\one-more.txt"]
        self.fake.make_file(DOCS + "\\one-more.txt", b"x")
        self.assertEqual(again._tool("recycle", {"paths": more}, Call()).text, rtool.BAD_INPUT_TEXT)
        self.assertEqual((again.pending_asks, again.snapshot().ask, again.snapshot().steps), (0, None, []))

    def test_a_call_that_is_not_exactly_a_list_of_paths_is_refused_plainly(self) -> None:
        job = self.make({})
        (path,) = self.things(1)
        for args in (None, [], "text", {}, {"paths": []}, {"paths": path}, {"paths": [path], "also": 1}, {"paths": [5]}, {"paths": [""]},
                     {"paths": ["  "]}, {"paths": [path, path]}, {"paths": [path, path.upper()]}, {"paths": ["x" * 1025]}, {"path": [path]},
                     {"paths": [path, None]}):
            with self.subTest(args=args):
                self.assertEqual(job._tool("recycle", args, Call()).text, rtool.BAD_INPUT_TEXT)
        self.assertEqual((job.pending_asks, job.snapshot().steps, self.bin.calls), (0, [], []))

    def test_one_bad_path_refuses_the_whole_call_with_a_fixed_sentence_and_no_card(self) -> None:
        (good,) = self.things(1)
        self.fake.make_file("C:\\Windows\\x.txt", b"x")
        self.fake.make_file(ME + "\\AppData\\Roaming\\Claude\\a.txt", b"x")
        for bad in ("C:\\Windows\\x.txt", ME + "\\AppData\\Roaming\\Claude\\a.txt", DOCS + "\\not-there.txt", "relative.txt", DOCS, ME,
                    "HKCU\\Software\\Test"):
            with self.subTest(bad=bad):
                job = self.make({}, job_dir=self.root / "jobs" / "x", job_id="x1")
                self.assertEqual(job._tool("recycle", {"paths": [good, bad]}, Call()).text, rtool.REFUSED_TEXT)
                self.assertEqual((job.pending_asks, job.snapshot().steps, self.bin.recycled), (0, [], []))
                self.assertTrue(self.there(good) and self.no_bin_call())
        self.assertNotIn(good, rtool.REFUSED_TEXT)                             # a fixed sentence: never a path in it

    def test_a_bin_that_cannot_take_it_refuses_the_call(self) -> None:
        paths = self.things(2)
        self.bin.states["C:\\"] = recycle.BinState(False)
        job = self.make({})
        self.assertEqual(job._tool("recycle", {"paths": list(paths)}, Call()).text, rtool.REFUSED_TEXT)
        self.assertEqual(job.pending_asks, 0)

    def test_a_file_swapped_for_a_link_while_the_card_waits_moves_nothing(self) -> None:
        paths = self.things(2)
        job = self.make({})
        out: list[Any] = []
        self.call(job, list(paths), out)
        card = self.shown(job)
        os.unlink(self.fake.real(paths[1]))
        self.fake.junction(paths[1], DOCS + "\\Stuff")                          # the same name now leads into another folder
        self.addCleanup(lambda: os.path.isjunction(self.fake.real(paths[1])) and os.rmdir(self.fake.real(paths[1])))
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.until(lambda: out, "the answer")
        self.assertEqual(out[0].text, pcrun.CHANGED_TEXT)
        self.assertEqual((self.steps(job.snapshot()), self.bin.recycled, self.lines(), job._holding), (["changed"], [], [], ""))
        self.assertTrue(self.no_bin_call() and self.there(paths[0]))

    def test_a_file_changed_while_the_card_waits_moves_nothing(self) -> None:
        paths = self.things(2)
        job = self.make({})
        out: list[Any] = []
        self.call(job, list(paths), out)
        card = self.shown(job)
        self.fake.make_file(paths[0], b"changed, and longer than before")
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.until(lambda: out, "the answer")
        self.assertEqual((out[0].text, self.steps(job.snapshot()), self.bin.recycled, self.lines()), (pcrun.CHANGED_TEXT, ["changed"], [], []))

    def test_the_identity_taken_with_the_card_is_the_one_the_bin_checks(self) -> None:
        """A stranger put in the old file's place after the doing line: the bin, given the card's identity, will not take it."""
        paths = self.things(2)
        job = self.make({})
        assert job._undo is not None
        real_begin = job._undo.begin

        def begin(seq: int, before: Any) -> Any:
            record = real_begin(seq, before)
            os.unlink(self.fake.real(paths[0]))
            self.fake.make_file(paths[0], b"a stranger, after the last look")
            return record

        job._undo.begin = begin                                                 # type: ignore[method-assign]
        out: list[Any] = []
        self.call(job, list(paths), out)
        self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
        self.until(lambda: out, "the answer")
        self.assertEqual(out[0].text, rtool.stopped_text(0, 2, "changed"))
        self.assertEqual((self.read(paths[0]), self.bin.recycled, self.steps(job.snapshot())), (b"a stranger, after the last look", [], ["failed"]))
        item = self.journal().items()[1]
        self.assertEqual((item.state, item.last.reason), ("failed", "changed"))
        self.assertEqual(job._holding, "")

    def test_undo_restores_what_the_tool_moved(self) -> None:
        paths = self.things(2)
        self.fake.make_file(DOCS + "\\Stuff\\inner.txt", b"inner")
        job = self.make({})
        out: list[Any] = []
        self.call(job, [*paths, DOCS + "\\Stuff"], out)
        self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
        self.until(lambda: out, "the answer")
        self.assertFalse(any(self.there(path) for path in (*paths, DOCS + "\\Stuff")))
        self.assertEqual(job.undo(1), pundo.Outcome(pundo.UNDONE))               # (never started: only the journal)
        self.assertEqual([self.read(path) for path in paths], [b"content 1", b"content 2"])
        self.assertEqual(self.read(DOCS + "\\Stuff\\inner.txt"), b"inner")
        self.assertEqual(job.snapshot().steps[0].undo_state, "undone")


class RecycleAnswerTests(RecycleToolCase):
    def test_a_deny_moves_nothing_and_says_the_commands_words(self) -> None:
        paths = self.things(2)
        job = self.make({})
        out: list[Any] = []
        self.call(job, list(paths), out)
        self.assertTrue(job.answer(self.shown(job).ask_id, "deny"))
        self.until(lambda: out, "the answer")
        self.assertEqual((out[0].text, self.steps(job.snapshot()), self.bin.recycled, self.lines()), (pcrun.DENIED_TEXT, ["denied"], [], []))
        self.assertEqual((job.snapshot().denied, job._holding), (1, ""))

    def test_no_answer_in_time_is_a_deny(self) -> None:
        paths = self.things(2)
        job = self.make({}, card_wait_s=0.6)
        out: list[Any] = []
        self.call(job, list(paths), out)
        self.until(lambda: out, "the answer", 10.0)
        self.assertIn("didn't answer", out[0].text)
        self.assertEqual((self.steps(job.snapshot()), self.bin.recycled, self.lines()), (["timed_out"], [], []))
        self.assertTrue(all(self.there(path) for path in paths))

    def test_a_call_given_up_on_never_shows_a_card_that_moves_anything(self) -> None:
        paths = self.things(1)
        job = self.make({})
        call, out = Call(), []
        self.call(job, list(paths), out, call)
        card = self.shown(job)
        call.abandoned.set()
        self.until(lambda: out, "the answer")
        self.assertEqual(self.steps(job.snapshot()), ["timed_out"])
        self.assertEqual((self.bin.recycled, job.answer(card.ask_id, "allow")), ([], False))

    def test_the_stop_button_ends_the_job_and_moves_nothing(self) -> None:
        paths = self.things(1)
        job = self.make({"end": "hang", "steps": [{"recycle": list(paths)}]})
        job.start()
        card = self.shown(job)
        self.assertTrue(job.answer(card.ask_id, "stop"))
        self.assertTrue(job.join(30))
        self.assertEqual((job.snapshot().status, self.bin.recycled, self.lines()), (cstate.STOPPED, [], []))

    def test_a_job_that_has_ended_answers_with_the_fixed_words(self) -> None:
        (path,) = self.things(1)
        job = self.make({"end": "hang"})
        job.start()
        self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
        job.stop("stopped")
        self.assertTrue(job.join(30))
        self.assertEqual(job._tool("recycle", {"paths": [path]}, Call()).text, rtool.ENDED_TEXT)
        self.assertEqual((self.bin.calls, self.there(path)), ([], True))

    def test_a_journal_that_cannot_be_written_moves_nothing(self) -> None:
        paths = self.things(2)
        job = self.make({})
        out: list[Any] = []
        self.call(job, list(paths), out)
        card = self.shown(job)
        with mock.patch("os.fsync", side_effect=OSError(errno.ENOSPC, "full")):
            self.assertTrue(job.answer(card.ask_id, "allow"))
            self.until(lambda: out, "the answer")
        self.assertEqual((out[0].text, self.steps(job.snapshot()), self.bin.recycled, self.lines()), (rtool.JOURNAL_TEXT, ["denied"], [], []))
        self.assertTrue(self.no_bin_call() and job._holding == "")

    def test_a_tool_that_goes_wrong_is_a_refusal_and_never_raises(self) -> None:
        paths = self.things(2)
        job = self.make({})
        assert job._undo is not None
        with mock.patch.object(job._undo, "prepare", side_effect=RuntimeError("SENTINEL-PREPARE")), \
                self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.assertEqual(job._tool("recycle", {"paths": list(paths)}, Call()).text, pcrun.FAILED_TEXT)
        self.assertIn("RuntimeError", "\n".join(logs.output))
        self.assertNotIn("SENTINEL", "\n".join(logs.output))
        self.assertEqual((job.pending_asks, self.bin.calls), (0, []))


class RecycleOneAtATimeTests(RecycleToolCase):
    def test_a_recycle_card_waits_until_the_command_before_it_has_its_result(self) -> None:
        paths = self.things(1)
        job = self.make({"steps": [{"parallel": [{"ps": DATE, "id": "A", "duration": 1.5}, {"recycle": list(paths), "id": "B", "delay": 0.3}]}]})
        job.start()
        first = self.shown(job)
        self.assertEqual(first.detail, DATE)
        self.assertTrue(job.answer(first.ask_id, "allow"))
        self.until(lambda: job.pending_asks == 1, "the recycle call waiting")
        time.sleep(0.6)
        self.assertIsNone(job.snapshot().ask)                                   # queued, never shown while A runs
        self.assertEqual(self.bin.recycled, [])
        second = self.shown(job)                                                # it comes in the end
        self.assertEqual((second.undo_shape, second.detail), (dec.U_RECYCLE, paths[0]))
        self.assertTrue(job.answer(second.ask_id, "allow"))
        self.assertTrue(job.join(30))
        state = job.snapshot()
        self.assertEqual((state.status, self.steps(state), state.asks, self.bin.recycled), (cstate.DONE, ["done", "done"], 2, list(paths)))

    def test_a_command_waits_while_the_recycle_is_asked_and_until_it_is_done(self) -> None:
        paths = self.things(1)
        job = self.make({"steps": [{"parallel": [{"recycle": list(paths), "id": "R"}, {"ps": DATE, "id": "A", "delay": 0.4}]}]})
        job.start()
        first = self.shown(job)
        self.assertEqual(first.undo_shape, dec.U_RECYCLE)
        self.until(lambda: job.pending_asks == 2, "both waiting")
        self.assertEqual(job.snapshot().ask.ask_id, first.ask_id)               # the command's card is not shown over it
        self.assertFalse(job.answer("j1-2", "allow"))                           # (and cannot be answered)
        self.assertTrue(job.answer(first.ask_id, "allow"))
        second = self.shown(job)
        self.assertEqual(second.detail, DATE)
        self.assertEqual(self.bin.recycled, list(paths))                        # it came after the recycle was over
        self.assertTrue(job.answer(second.ask_id, "allow"))
        self.assertTrue(job.join(30))
        self.assertEqual(self.steps(job.snapshot()), ["done", "done"])

    def test_a_command_card_waits_while_a_slow_move_is_still_inside_its_own_limit(self) -> None:
        """The slot a move holds lasts its limit plus the margin (the command's own rule): a card behind it is not dropped as busy."""
        paths = self.things(1)
        release, inside = threading.Event(), threading.Event()
        real = self.bin.recycle

        def slow(path: str, identity: Any = None) -> Any:
            inside.set()
            release.wait(20)
            return real(path, identity)

        self.bin.recycle = slow                                                 # type: ignore[method-assign]
        self.addCleanup(release.set)
        with mock.patch.object(pcrun, "BUSY_MARGIN_S", 0.2):
            job = self.make({"steps": [{"parallel": [{"recycle": list(paths), "id": "R"}, {"ps": DATE, "id": "A", "delay": 0.3}]}]},
                            undo_limit_s=3.0)
            job.start()
            card = self.shown(job)
            self.assertTrue(job.answer(card.ask_id, "allow"))
            self.assertTrue(inside.wait(10))
            self.until(lambda: job.pending_asks == 1, "the command waiting behind the move")
            time.sleep(1.0)                                                     # inside 3.0 + 0.2: the card is neither shown nor dropped
            self.assertEqual((job.pending_asks, job.snapshot().ask, self.steps(job.snapshot())), (1, None, ["running", "waiting"]))
            release.set()
            second = self.shown(job)
            self.assertEqual(second.detail, DATE)
            self.assertTrue(job.answer(second.ask_id, "allow"))
            self.assertTrue(job.join(30))
        self.assertEqual(self.steps(job.snapshot()), ["done", "done"])

    def test_two_recycle_calls_at_once_are_two_cards_one_after_the_other(self) -> None:
        one, two = self.things(2)
        job = self.make({})
        outs: list[list[Any]] = [[], []]
        self.call(job, [one], outs[0])
        self.until(lambda: job.pending_asks == 1, "the first")
        self.call(job, [two], outs[1])
        self.until(lambda: job.pending_asks == 2, "the second")
        first = job.snapshot().ask
        self.assertEqual(first.detail, one)
        self.assertTrue(job.answer(first.ask_id, "allow"))
        self.until(lambda: outs[0], "the first answer")
        self.assertEqual(self.bin.recycled, [one])
        second = self.shown(job)
        self.assertEqual(second.detail, two)
        self.assertTrue(job.answer(second.ask_id, "deny"))
        self.until(lambda: outs[1], "the second answer")
        self.assertEqual((self.bin.recycled, self.steps(job.snapshot())), ([one], ["done", "denied"]))


class RecycleProcessTests(RecycleToolCase):
    def test_the_endpoint_lists_it_the_command_line_pre_allows_it_and_the_init_expects_it(self) -> None:
        job = self.make({"end": "hang"})
        job.start()
        self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
        answer = coder_fake_cli.post(job._endpoint.url, job._endpoint.token, "tools/list", {})
        tools = answer["result"]["tools"]
        self.assertEqual([tool["name"] for tool in tools], ["approve", "recycle"])
        self.assertEqual(tools[1]["inputSchema"]["properties"]["paths"]["maxItems"], 20)
        argv = self.runner.argvs[0]
        self.assertEqual(argv, pc_argv.build_pc_argv("claude-fake.exe", mcp_config_file=self.job_dir / "mcp.json", own_tools=(RECYCLE,)))
        self.assertEqual(argv[argv.index("--allowedTools") + 1], RECYCLE)
        self.assertEqual(job._own, (RECYCLE,))
        self.assertEqual((job._known("recycle"), job._known("mcp__jarvis__recycle")), (True, False))

    def test_with_the_look_tool_both_are_listed_and_allowed(self) -> None:
        job = self.make({"end": "hang", "init": {"tools": ["PowerShell", LOOK, RECYCLE]}}, look_reader=FakeLook())
        self.assertEqual(job._own, (LOOK, RECYCLE))
        self.assertEqual([tool["name"] for tool in job._listing()], ["approve", "look", "recycle"])

    def test_a_job_with_no_journal_has_no_recycle_tool(self) -> None:
        job = self.make({"end": "hang"}, journal_folder=None)
        job.start()
        self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
        listed = coder_fake_cli.post(job._endpoint.url, job._endpoint.token, "tools/list", {})["result"]["tools"]
        self.assertEqual([tool["name"] for tool in listed], ["approve"])
        self.assertIn("error", coder_fake_cli.post(job._endpoint.url, job._endpoint.token, "tools/call",
                                                   {"name": "recycle", "arguments": {"paths": [NOTES]}}))
        self.assertNotIn("--allowedTools", self.runner.argvs[0])
        self.assertEqual((self.there(NOTES), self.bin.calls), (True, []))

    def test_a_job_that_does_not_list_it_in_its_init_does_not_start(self) -> None:
        job = self.make({"init": {"tools": ["PowerShell"]}})
        job.start()
        self.assertTrue(job.join(30))
        self.assertEqual((job.snapshot().status, job.snapshot().end_reason), (cstate.FAILED, "init:tools"))

    def test_a_whole_run_through_claude_codes_stream(self) -> None:
        paths = self.things(2)
        job = self.make({"steps": [{"say": "I will tidy up."}, {"recycle": list(paths)}]})
        self.owner(job, "allow")
        state = self.finish(job)
        self.assertEqual((state.status, state.end_reason, state.asks, self.steps(state)), (cstate.DONE, "done", 1, ["done"]))
        self.assertEqual(state.steps[0].undo_shape, dec.U_RECYCLE)
        self.assertEqual(next(entry["text"] for entry in self.seen() if "recycle" in entry), rtool.moved_text(2))
        self.assertEqual(self.bin.recycled, list(paths))
        self.assertEqual(self.state_of(1), "done")
        self.assertEqual(job.undo(1), pundo.Outcome(pundo.UNDONE))
        self.assertTrue(all(self.there(path) for path in paths))
        self.assertEqual(job.snapshot().steps[0].undo_state, "undone")

    def test_a_security_that_got_weaker_while_the_card_waited_moves_nothing(self) -> None:
        paths = self.things(2)
        job = self.make({"end": "hang", "steps": [{"recycle": list(paths)}]})
        job.start()
        card = self.shown(job)
        self.security.flip(realtime=sec.OFF)
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.assertTrue(job.join(30))
        state = job.snapshot()
        self.assertEqual((state.status, state.end_reason, self.steps(state)), (cstate.FAILED, "tripwire", ["denied"]))
        self.assertEqual((self.bin.recycled, self.lines()), ([], []))
        self.assertTrue(self.no_bin_call())

    def test_the_security_is_looked_at_after_the_move_before_the_next_card(self) -> None:
        (path,) = self.things(1)
        job = self.make({"steps": [{"recycle": [path]}]})
        self.owner(job, "allow")
        self.finish(job)
        self.assertGreaterEqual(self.security.reads, 4)                         # the start, the click, after the move, the end

    def test_a_log_holds_counts_and_words_never_a_path(self) -> None:
        self.fake.make_file(DOCS + "\\SENTINEL-NAME.txt", b"SENTINEL-CONTENT")
        job = self.make({})
        out: list[Any] = []
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.call(job, [DOCS + "\\SENTINEL-NAME.txt"], out)
            self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
            self.until(lambda: out, "the answer")
            missing: list[Any] = []
            self.call(job, [DOCS + "\\SENTINEL-MISSING.txt"], missing)
            self.until(lambda: missing, "the refusal")
        text = "\n".join(logs.output) + repr(job) + repr(job.snapshot())
        for word in ("SENTINEL", "Documents", "Users"):
            self.assertNotIn(word, text)
        self.assertIn("recycle card (1 path(s))", text)
        self.assertIn("recycle 1 of 1 moved (ok)", text)
        self.assertIn("recycle refused (1 path(s))", text)


# ==========================================================================================================================
# FIX pc-7: the attack run and the review (parallel calls, Stop, a slow bin call, the card's promise, ...)
# ==========================================================================================================================

class ParallelCallsTests(RecycleToolCase):
    """B3: calls that come at the same time wait for a bounded place; none loses its undo or is refused for want of one."""

    def test_six_parallel_commands_each_get_their_undo_and_their_journal_line(self) -> None:
        self.files.on_call = lambda method, path: time.sleep(0.03)                 # a disk that takes its time
        job = self.make({})
        for number in range(6):
            thread = threading.Thread(target=lambda n=number: job._decide("PowerShell", {"command": WRITE}, f"t{n}", "", Call()), daemon=True)
            thread.start()
            self.owners.append(thread)
        self.until(lambda: len(job.snapshot().steps) == 6, "six steps", 40)
        lines = [step.undo_line for step in job.snapshot().steps]
        self.assertEqual([each for each in lines if each == pundo.CANT], [])
        self.assertEqual(set(lines), {"Undo: puts the file back as it was (3 bytes)."})

    def test_six_parallel_recycle_calls_none_is_refused_for_want_of_a_place(self) -> None:
        self.files.on_call = lambda method, path: time.sleep(0.03)
        job = self.make({})
        paths = [DOCS + f"\\par{number}.txt" for number in range(6)]
        for path in paths:
            self.fake.make_file(path, b"x")
        outs: list[list[Any]] = [[] for _ in paths]
        for path, out in zip(paths, outs):
            self.call(job, [path], out)
        seen: set[str] = set()
        end = time.monotonic() + 40
        while time.monotonic() < end and not all(outs):
            card = job.snapshot().ask
            if card is not None and card.ask_id not in seen:
                seen.add(card.ask_id)
                job.answer(card.ask_id, "allow")
            time.sleep(0.01)
        self.assertEqual([out[0].text if out else None for out in outs], [rtool.moved_text(1)] * 6)
        self.assertEqual(sorted(self.bin.recycled), sorted(paths))


class StuckMoveCase(RecycleToolCase):
    def stuck_bin(self, first: str | None = None) -> tuple[threading.Event, threading.Event]:
        """The bin's call for ``first`` (every path when None) waits for the gate before it goes on; ``inside`` says it is in it."""
        gate, inside = threading.Event(), threading.Event()
        real = self.bin.recycle

        def slow(path: str, identity: Any = None) -> Any:
            if first is None or path == first:
                inside.set()
                gate.wait(20)
            return real(path, identity)

        self.bin.recycle = slow                                                  # type: ignore[method-assign]
        self.addCleanup(gate.set)
        return gate, inside

    def start_move(self, count: int = 5, **options: Any) -> tuple[tuple[str, ...], threading.Event, pcrun.PcJob, list[Any]]:
        """A started job whose recycle of ``count`` files is clicked and is now inside the bin's call for the first one."""
        paths = self.things(count)
        gate, inside = self.stuck_bin(paths[0])
        job = self.make({"end": "hang"}, **options)
        job.start()
        self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
        out: list[Any] = []
        self.call(job, list(paths), out)
        self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
        self.assertTrue(inside.wait(10))
        return paths, gate, job, out

    def over(self, job: pcrun.PcJob) -> None:
        self.until(lambda: job._moving is None and not job._closing(), "the worker to be over")


class StopMidBatchTests(StuckMoveCase):
    """B4 + B5 + L7: Stop ends a batch after the path in hand; an Undo waits for the worker; the job's end leaves "doing"."""

    def test_stop_ends_the_batch_after_the_path_in_hand(self) -> None:
        paths, gate, job, out = self.start_move(5)
        job.stop("stopped")
        self.assertTrue(job.join(20))
        gate.set()
        self.until(lambda: out, "the late answer")
        self.assertEqual(out[0].text, rtool.stopped_text(1, 5, pundo.R_STOPPED))
        self.assertEqual(self.bin.recycled, [paths[0]])                         # the one in hand went; the other four did not
        self.assertTrue(all(self.there(path) for path in paths[1:]))
        self.over(job)
        item = self.journal().items()[1]
        self.assertEqual((item.state, item.last.reason, item.last.data["gone"]), ("failed", "stopped", 1))

    def test_no_undo_while_the_stopped_jobs_worker_is_still_in_the_bin(self) -> None:
        paths, gate, job, out = self.start_move(3)
        job.stop("stopped")
        self.assertTrue(job.join(20))
        self.assertEqual(job.undo(1), pundo.Outcome(pundo.REFUSED, pcrun.UNDO_WAIT))
        self.assertEqual(job.undo_job(), pundo.JobUndo(((0, pundo.Outcome(pundo.REFUSED, pcrun.UNDO_WAIT)),), -1))
        self.assertEqual((job.snapshot().steps[0].undo_state, self.state_of(1)), ("", "doing"))        # nothing recorded
        gate.set()
        self.over(job)
        self.assertEqual(job.undo(1), pundo.Outcome(pundo.UNDONE))              # and when it is over, it can be done
        self.assertTrue(all(self.there(path) for path in paths))
        self.assertEqual(job.snapshot().steps[0].undo_state, "undone")

    def test_a_job_that_ends_mid_move_leaves_doing_and_says_it_may_be_half_done(self) -> None:
        paths, gate, job, out = self.start_move(2)
        job.stop("stopped")
        self.assertTrue(job.join(20))
        state = job.snapshot()
        self.assertEqual(self.steps(state), ["stopped_halfway"])
        self.assertEqual([(note.tone, note.text) for note in state.notes], [("bad", pcrun.HALF_DONE_TEXT)])
        self.assertEqual(self.state_of(1), "doing")
        gate.set()
        self.over(job)
        self.assertEqual(self.state_of(1), "failed")                            # the worker's real end closes the line

    def test_a_stop_test_is_looked_at_before_every_path(self) -> None:
        paths = self.things(4)
        job = self.make({})
        assert job._undo is not None
        before = job._undo.prepare(rtool.draft(paths))
        assert before is not None
        job._undo.begin(1, before)
        calls = []
        self.assertEqual(job._undo.recycle(before, lambda: calls.append(1) or len(calls) > 2), (2, pundo.R_STOPPED))
        self.assertEqual(self.bin.recycled, list(paths[:2]))


class SlowBinCallTests(StuckMoveCase):
    """B6 + L7: a bin call slower than the limit: Claude is told, the slot stays taken, the late call is void."""

    def test_the_limit_keeps_the_slot_and_the_late_call_moves_nothing(self) -> None:
        paths = self.things(1)
        gate, inside = self.stuck_bin()
        job = self.make({"steps": [{"parallel": [{"recycle": list(paths), "id": "R"}, {"ps": DATE, "id": "A", "delay": 0.3}]}]},
                        undo_limit_s=0.6)
        job.start()
        self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
        self.assertTrue(inside.wait(10))
        self.until(lambda: self.steps(job.snapshot())[:1] == ["failed"], "the limit", 10)
        self.until(lambda: any("recycle" in entry for entry in self.seen()), "Claude's answer")
        self.assertEqual(next(entry["text"] for entry in self.seen() if "recycle" in entry), rtool.still_moving_text(0, 1))
        time.sleep(0.5)
        self.assertEqual((job.pending_asks, job.snapshot().ask), (1, None))      # the slot is kept: the command's card is not shown
        self.assertEqual((self.state_of(1), job._moving is not None), ("doing", True))
        gate.set()                                                              # the stuck call wakes up
        self.until(lambda: self.state_of(1) == "failed", "the closing line")
        self.assertEqual((self.bin.recycled, self.there(paths[0])), ([], True))  # its identity was void: it refused
        self.assertEqual(self.journal().items()[1].last.reason, pundo.R_TOO_LONG)
        second = self.shown(job)                                                # only now does the next card come
        self.assertEqual(second.detail, DATE)
        self.assertTrue(job.answer(second.ask_id, "allow"))
        self.assertTrue(job.join(30))
        self.assertEqual(self.steps(job.snapshot()), ["failed", "done"])

    def test_a_batch_that_takes_longer_than_the_limit_says_how_far_it_got(self) -> None:
        """The runner-level time-out of the whole batch (R_TOO_LONG): the first paths went, the stuck one is void when it wakes."""
        paths = self.things(3)
        gate, inside = self.stuck_bin(paths[1])
        job = self.make({}, undo_limit_s=0.6)
        out: list[Any] = []
        self.call(job, list(paths), out)
        self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
        self.assertTrue(inside.wait(10))
        self.until(lambda: out, "the answer at the limit", 10)
        self.assertEqual(out[0].text, rtool.still_moving_text(1, 3))
        self.assertEqual((self.steps(job.snapshot()), self.bin.recycled), (["failed"], [paths[0]]))
        gate.set()
        self.over(job)
        self.assertEqual(self.bin.recycled, [paths[0]])                         # nothing after the limit
        self.assertTrue(self.there(paths[1]) and self.there(paths[2]))
        item = self.journal().items()[1]
        self.assertEqual((item.state, item.last.reason, item.last.data["gone"]), ("failed", pundo.R_TOO_LONG, 1))


class CardPromiseTests(RecycleToolCase):
    """B1 + M3 + B2: what the card promises is what the click will do."""

    def stuff(self) -> str:
        return DOCS + "\\Stuff"

    def test_a_folder_the_bin_walk_refuses_refuses_the_whole_call_at_the_card(self) -> None:
        a, b = self.things(2)
        job = self.make({})
        out: list[Any] = []
        self.call(job, [a, self.stuff(), b], out)                               # the control: the same batch, nothing odd in it
        self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
        self.until(lambda: out, "the answer")
        self.assertEqual(out[0].text, rtool.moved_text(3))
        for marker, is_dir in ((".git", True), ("node_modules", True), (".env", False), (".ssh", True)):
            with self.subTest(marker=marker):
                a, b = self.things(2)
                self.fake.make_dir(self.stuff())
                (self.fake.make_dir if is_dir else self.fake.make_file)(self.stuff() + "\\" + marker)
                again = self.make({}, job_dir=self.root / "jobs" / f"m{marker[1:3]}", job_id=f"m{marker[1:3]}")
                self.assertEqual(again._tool("recycle", {"paths": [a, self.stuff(), b]}, Call()).text, rtool.REFUSED_TEXT)
                self.assertEqual((again.pending_asks, again.snapshot().steps), (0, []))
                self.assertTrue(self.there(a) and self.there(b))
                shutil.rmtree(self.fake.real(self.stuff()), ignore_errors=True)

    def test_a_folder_holding_a_link_is_refused_at_the_card_too(self) -> None:
        a, b = self.things(2)
        self.fake.make_dir(DOCS + "\\Backup")
        self.fake.junction(DOCS + "\\Stuff\\lnk", DOCS + "\\Backup")
        self.addCleanup(lambda: os.path.isjunction(self.fake.real(DOCS + "\\Stuff\\lnk")) and os.rmdir(self.fake.real(DOCS + "\\Stuff\\lnk")))
        job = self.make({})
        self.assertEqual(job._tool("recycle", {"paths": [a, self.stuff(), b]}, Call()).text, rtool.REFUSED_TEXT)
        self.assertEqual((job.pending_asks, self.bin.recycled), (0, []))

    def test_the_bins_room_is_checked_for_the_whole_batch_not_one_item_at_a_time(self) -> None:
        paths = self.things(2)                                                   # 9 bytes each
        self.bin.states["C:\\"] = recycle.BinState(True, 12, 0, 0)               # room for one of them, not for both
        job = self.make({})
        assert job._undo is not None
        self.assertIsNotNone(job._undo.prepare(rtool.draft((paths[0],))))       # each alone fits ...
        self.assertEqual(job._tool("recycle", {"paths": list(paths)}, Call()).text, rtool.REFUSED_TEXT)      # ... both do not
        self.assertEqual((job.pending_asks, self.bin.recycled), (0, []))

    def test_a_file_added_deep_inside_a_folder_while_the_card_waits_is_changed(self) -> None:
        self.fake.make_dir(DOCS + "\\Stuff\\x")
        self.fake.make_file(DOCS + "\\Stuff\\x\\deep.txt", b"deep")
        job = self.make({})
        out: list[Any] = []
        self.call(job, [self.stuff()], out)
        card = self.shown(job)
        self.fake.make_file(DOCS + "\\Stuff\\x\\THESIS-new.docx", b"T" * 1000)  # two levels down, after the card
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.until(lambda: out, "the answer")
        self.assertEqual((out[0].text, self.bin.recycled, self.steps(job.snapshot()), self.lines()), (pcrun.CHANGED_TEXT, [], ["changed"], []))

    def test_a_file_changed_deep_inside_a_folder_while_the_card_waits_is_changed(self) -> None:
        self.fake.make_dir(DOCS + "\\Stuff\\x")
        self.fake.make_file(DOCS + "\\Stuff\\x\\deep.txt", b"deep")
        job = self.make({})
        out: list[Any] = []
        self.call(job, [self.stuff()], out)
        card = self.shown(job)
        self.fake.make_file(DOCS + "\\Stuff\\x\\deep.txt", b"deeper than before")
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.until(lambda: out, "the answer")
        self.assertEqual((out[0].text, self.bin.recycled), (pcrun.CHANGED_TEXT, []))


class GoneForGoodTests(RecycleToolCase):
    """B8: when the shell deletes instead of recycling, Claude and the step say so."""

    def test_the_answer_and_the_step_say_an_item_may_be_gone_for_good(self) -> None:
        paths = self.things(2)
        self.bin.nuke = True                                                     # the shell finishes the delete with no new bin item
        job = self.make({})
        out: list[Any] = []
        self.call(job, list(paths), out)
        self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
        self.until(lambda: out, "the answer")
        self.assertEqual(out[0].text, rtool.stopped_text(0, 2, "not_recycled"))
        self.assertIn("gone for good", out[0].text)
        self.assertNotIn(paths[0], out[0].text)
        self.assertEqual(self.steps(job.snapshot()), ["failed"])
        self.over_when_done(job)
        self.assertEqual(self.journal().items()[1].last.reason, "not_recycled")
        self.assertEqual(job.undo(1), pundo.Outcome(pundo.REFUSED, pundo.R_GONE))      # and Undo says it plainly, too
        self.assertEqual(job.snapshot().steps[0].undo_reason, pundo.R_GONE)

    def over_when_done(self, job: pcrun.PcJob) -> None:
        self.until(lambda: job._moving is None and not job._closing(), "the closing line")

    def test_the_fixed_words_never_hold_a_path(self) -> None:
        for text in (rtool.stopped_text(1, 3, "not_recycled"), rtool.stopped_text(1, 3, "holds_code"), rtool.still_moving_text(1, 3),
                     rtool.stopped_text(0, 2, "C:\\x\\y")):
            self.assertNotIn("\\", text)
        self.assertIn("(other)", rtool.stopped_text(0, 2, "C:\\x\\y"))


class SlowSettleTests(UndoJobCase):
    """B7: a closing line that waits on a hung disk does not delay the security watch."""

    def test_a_settle_stuck_on_the_disk_does_not_delay_the_tripwire(self) -> None:
        with mock.patch.object(pcrun, "WATCH_S", 0.3):
            job = self.make({"steps": [{"ps": WRITE, "duration": 1.0}]}, undo_limit_s=3.0)
            self.owner(job, "allow")
            job.start()
            self.running(job, "running")
            self.fake.make_file(NOTES, b"hello")
            time.sleep(0.5)
            self.files.hang.set()                                                # the result comes; the closing read is stuck
            time.sleep(0.9)
            began = time.monotonic()
            self.security.flip(realtime=sec.OFF)
            self.until(lambda: job.snapshot().tripped or job.finished, "the tripwire", 8)
            self.assertLess(time.monotonic() - began, 1.5)
            self.files.gate.set()
            self.assertTrue(job.join(30))
        self.assertEqual(job.snapshot().end_reason, "tripwire")
        self.until(lambda: self.journal().items()[1].state in ("done", "failed"), "the closing line")

    def test_the_next_card_waits_for_the_closing_line_even_when_it_is_slow(self) -> None:
        job = self.make({"steps": [{"parallel": [{"ps": WRITE, "id": "A", "duration": 0.8}, {"ps": MAKE, "id": "B", "delay": 0.2}]}]},
                        undo_limit_s=4.0)
        job.start()
        self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
        self.running(job, "running", "waiting")
        self.fake.make_file(NOTES, b"hello")
        self.files.hang.set()                                                    # the closing read of the first command is stuck
        time.sleep(1.8)
        self.assertIsNone(job.snapshot().ask)                                    # still not shown: its line is not closed yet
        self.files.gate.set()
        second = self.shown(job)
        self.assertEqual(second.detail, MAKE)
        self.assertEqual(self.state_of(1), "done")
        self.assertTrue(job.answer(second.ask_id, "allow"))
        self.assertTrue(job.join(30))


class UndoStateTests(UndoJobCase):
    """M2, L3, L4."""

    def test_an_undone_step_stays_undone_when_asked_again(self) -> None:
        job = self.run_two()
        self.assertEqual(job.undo(2), pundo.Outcome(pundo.UNDONE))
        self.assertEqual(job.undo(2), pundo.Outcome(pundo.REFUSED, "not_undoable"))
        self.assertEqual(job.undo_job().complete, True)
        step = job.snapshot().steps[1]
        self.assertEqual((step.undo_state, step.undo_reason), ("undone", ""))

    def test_a_busy_refusal_changes_no_state(self) -> None:
        job = self.run_two()
        self.fake.make_file(NOTES, b"edited")
        self.assertEqual(job.undo(1).kind, pundo.ASK)
        self.assertEqual(job.snapshot().steps[0].undo_state, "asks")
        with mock.patch.object(job._undo, "undo", return_value=pundo.Outcome(pundo.REFUSED, pundo.R_BUSY)):
            self.assertEqual(job.undo(1), pundo.Outcome(pundo.REFUSED, pundo.R_BUSY))
        self.assertEqual((job.snapshot().steps[0].undo_state, job.snapshot().steps[0].undo_reason), ("asks", ""))

    def test_a_job_whose_real_seams_cannot_be_made_goes_on_without_undo(self) -> None:
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            job = self.make({"init": {"tools": ["PowerShell"]}, "steps": [{"ps": WRITE}]}, seams=None)    # (blocked while the tests run)
        self.assertIn("Undo is off (RealBackendInTests)", "\n".join(logs.output))
        self.assertIsNone(job._undo)
        self.assertNotIn(RECYCLE, job._own)
        self.owner(job, "allow")
        state = self.finish(job)
        self.assertEqual(self.steps(state), ["done"])
        self.assertEqual(state.steps[0].undo_line, pundo.CANT)
        self.assertEqual(job.undo(1), pundo.Outcome(pundo.REFUSED, pcrun.UNDO_OFF))
        self.assertEqual((self.lines(), self.litter()), ([], []))

    def test_no_undo_while_a_closing_line_is_still_being_written(self) -> None:
        job = self.make({"steps": [{"ps": WRITE, "duration": 0.6}]}, undo_limit_s=4.0)
        self.owner(job, "allow")
        job.start()
        self.running(job, "running")
        self.fake.make_file(NOTES, b"hello")
        self.files.hang.set()                                                    # the closing read of the command is stuck
        self.assertTrue(job.join(30))                                            # the end waits only a moment for it
        self.assertEqual(job.undo(1), pundo.Outcome(pundo.REFUSED, pcrun.UNDO_WAIT))
        self.assertEqual((self.state_of(1), job.snapshot().steps[0].undo_state), ("doing", ""))
        self.files.gate.set()
        self.until(lambda: not job._closing(), "the closing line")
        self.assertEqual(self.state_of(1), "done")
        self.assertEqual(job.undo(1), pundo.Outcome(pundo.UNDONE))
        self.assertEqual(self.read(NOTES), b"old")

    def test_a_job_that_was_asked_for_an_undo_starts_no_more(self) -> None:
        job = self.make({})
        self.assertEqual(job.undo(1), pundo.Outcome(pundo.REFUSED, pundo.R_NO_STEP))     # (a job that was never started has no steps)
        with self.assertRaises(RuntimeError):
            job.start()
        self.assertIsNone(job._thread)
        self.assertEqual(job.undo_job().complete, True)

    def test_an_undo_that_was_refused_does_not_stop_the_job_from_starting(self) -> None:
        job = self.make({"steps": [{"ps": WRITE, "duration": 0.5}]})
        self.owner(job, "allow")
        job.start()
        self.running(job, "running")
        self.assertEqual(job.undo(1), pundo.Outcome(pundo.REFUSED, pcrun.UNDO_WAIT))
        self.assertTrue(job.join(30))
        self.assertEqual(self.steps(job.snapshot()), ["done"])


class LateFailureTests(RecycleToolCase):
    """L1: a recycle that breaks after the move began is a failed step with its real line, never "not run"."""

    def test_a_move_that_moves_one_and_then_raises_closes_the_line_as_failed_with_what_moved(self) -> None:
        paths = self.things(2)
        job = self.make({})
        assert job._undo is not None

        def moves_one_then_breaks(before: Any, stop: Any = None, move: Any = None) -> Any:
            self.bin.recycle(paths[0], None)
            raise RuntimeError("boom")

        out: list[Any] = []
        with mock.patch.object(job._undo, "recycle", moves_one_then_breaks):
            self.call(job, list(paths), out)
            self.assertTrue(job.answer(self.shown(job).ask_id, "allow"))
            self.until(lambda: out, "the answer")
        self.assertEqual(out[0].text, pcrun.FAILED_TEXT)
        self.assertEqual((self.steps(job.snapshot()), job._holding, job._moving), (["failed"], "", None))
        item = self.journal().items()[1]
        self.assertEqual((item.state, item.last.reason, item.last.data["gone"]), ("failed", pundo.R_FAILED, 1))
        self.assertEqual(job.undo(1), pundo.Outcome(pundo.UNDONE))               # what moved can be put back
        self.assertTrue(all(self.there(path) for path in paths))


def with_parts_off(state: sec.SecurityState, *names: str) -> sec.SecurityState:
    return dataclasses.replace(state, parts=tuple((each, sec.OFF if each in names else was) for each, was in state.parts))


if __name__ == "__main__":
    unittest.main()
