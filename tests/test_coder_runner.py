"""coder.runner (PLAN-coder sections 2, 3, 4, 6): a whole coding job against tests/coder_fake_cli.py, a REAL process that
stands in for Claude Code (through the real SubprocessRunner and its Job Object), really POSTs the approve tool to the job's
real loopback endpoint and really edits files in a temp project when allowed. The real Claude Code is never started and
nothing here touches the owner's files: every folder is a temp folder and every name is invented."""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from briefing_reader.ask import cli
from briefing_reader.coder import argv as coder_argv
from briefing_reader.coder import frames
from briefing_reader.coder import git as cgit
from briefing_reader.coder import policy
from briefing_reader.coder import runner as crun
from briefing_reader.coder import state as cstate
from briefing_reader.desktop.backend import TEST_GUARD_ENV
from tests import coder_fake_cli

FAKE_CLI = Path(__file__).resolve().parent / "coder_fake_cli.py"
APP = "def add(a, b):\n    return a + b\n"
TESTS = "import unittest\nfrom app import add\n\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n"
WORDS = "SENTINEL-TASK-WORDS"


class FakeRunner:
    """Starts the fake CLI as a real process (the real SubprocessRunner: the same Job Object, pipes and reader threads).
    Not a SubprocessRunner itself, so the test guard that refuses the real runner does not apply to it."""

    def __init__(self, scenario: dict[str, Any]) -> None:
        self.scenario = scenario
        self.real = cli.SubprocessRunner()
        self.argvs: list[list[str]] = []

    def start(self, argv, *, stdin_text, env, cwd):
        self.argvs.append(list(argv))
        env = {**env, "CODER_FAKE_SCENARIO": json.dumps(self.scenario)}
        return self.real.start([sys.executable, "-B", str(FAKE_CLI), *argv[1:]], stdin_text=stdin_text, env=env, cwd=cwd)


def process_gone(pid: int) -> bool:
    synchronize, timeout = 0x00100000, 0x00000102
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel32.OpenProcess(synchronize, False, pid)
    if not handle:
        return True
    try:
        return kernel32.WaitForSingleObject(handle, 0) != timeout
    finally:
        kernel32.CloseHandle(handle)


def sh(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *args], cwd=folder,
                          capture_output=True, check=True)
    return done.stdout.decode().strip()


class JobCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="coder-run-"))
        self.folder = Path(os.path.realpath(self.root / "proj"))
        self.folder.mkdir()
        (self.folder / "app.py").write_bytes(APP.encode())            # LF as written, whatever the PC's line endings
        (self.folder / "test_app.py").write_bytes(TESTS.encode())
        self.fake_log = self.root / "fake.log"
        self.job_dir = self.root / "jobs" / "j1"
        local = self.root / "Local"
        local.mkdir()
        (self.root / "me").mkdir()
        self.env = {"LOCALAPPDATA": str(local), "USERPROFILE": str(self.root / "me")}
        self.changes: list[int] = []
        self.jobs: list[crun.CoderJob] = []

    def tearDown(self) -> None:
        for job in self.jobs:
            job.stop("teardown")
            job.join(20)
        shutil.rmtree(self.root, ignore_errors=True)

    def rules(self, folder: Path | None = None) -> policy.JobRules:
        folder = folder or self.folder
        test = policy.find_test_command(folder)
        rules = policy.JobRules(folder=folder, refused=policy.refused_places(self.env), test=test, environ=self.env)
        if test is not None:
            rules.test_hash = policy.fingerprint(folder, test.files)
        return rules

    def make(self, scenario: dict[str, Any], *, git: bool = False, folder: Path | None = None, task: str = "Add a sub function",
             title: str = "Add sub", **options: Any) -> crun.CoderJob:
        scenario = {"log": str(self.fake_log), **scenario}
        self.runner = FakeRunner(scenario)
        gitjob = cgit.GitJob(folder or self.folder, "abc123def", self.job_dir) if git else None
        settings: dict[str, Any] = dict(poll_s=0.05, connect_s=5.0, init_s=20.0, exit_grace_s=4.0, settle_s=0.3,
                                        card_wait_s=30.0, wall_s=120.0, job_dir=self.job_dir, git=gitjob,
                                        on_change=lambda: self.changes.append(1), job_id="j1")
        settings.update(options)
        job = crun.CoderJob(task, title, folder or self.folder, self.rules(folder), self.runner, "claude-fake.exe",
                            **settings)
        self.jobs.append(job)
        return job

    def finish(self, job: crun.CoderJob, timeout: float = 40.0) -> cstate.JobState:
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

    def shown(self, job: crun.CoderJob) -> cstate.AskCard:
        self.until(lambda: job.snapshot().ask is not None, "a card")
        card = job.snapshot().ask
        assert card is not None
        return card

    def seen(self) -> list[dict[str, Any]]:
        if not self.fake_log.is_file():
            return []
        return [json.loads(line) for line in self.fake_log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def answers(self) -> list[dict[str, Any]]:
        return [entry for entry in self.seen() if "behavior" in entry]


class HappyPathTests(JobCase):
    def test_a_job_with_edits_a_test_run_and_a_result(self) -> None:
        job = self.make({"pre_init": 3, "steps": [
            {"say": "I'll add a sub function. Then the test."},
            {"read": "app.py"},
            {"tool": "Edit", "file": "app.py", "old": "    return a + b\n", "new": "    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"},
            {"tool": "Write", "file": "notes/NOTES.md", "content": "sub added\n"},
            {"bash": "python -m unittest 2>&1 | tail -20", "output": "Ran 2 tests in 0.001s\n\nOK"}]})
        state = self.finish(job)
        self.assertEqual((state.status, state.end_reason), (cstate.DONE, "done"))
        self.assertIn("def sub(a, b)", (self.folder / "app.py").read_text())
        self.assertEqual((self.folder / "notes" / "NOTES.md").read_text(), "sub added\n")
        self.assertEqual(list(state.files), ["app.py", "notes/NOTES.md"])
        self.assertTrue(state.files["notes/NOTES.md"].new)
        self.assertEqual((state.tests.ran, state.tests.passed, state.tests.ok), (2, 2, True))
        self.assertEqual(state.phase, cstate.CHECK)
        self.assertEqual((state.summary_title, state.turns), ("Added the change", 7))
        self.assertEqual((state.model, state.asks, state.denied), ("claude-fake", 0, 0))
        self.assertEqual([entry["behavior"] for entry in self.answers()], ["allow"] * 3)
        self.assertEqual([row.verb for row in state.log], ["READ", "EDIT", "WRITE", "RUN"])
        self.assertGreater(state.ended_at, state.started_at)
        self.assertGreater(len(self.changes), 5)
        self.assertTrue(job.finished)
        self.assertIsNone(crun.active_job())

    def test_the_first_message_names_the_test_command(self) -> None:
        state = self.finish(self.make({}))
        self.assertEqual(state.status, cstate.DONE)
        first = next(entry["first"] for entry in self.seen() if "first" in entry)
        self.assertTrue(first.startswith("Add a sub function"))
        self.assertIn("The project's test command: `python -m unittest` (run it exactly like this).", first)

    def test_a_project_with_no_test_command(self) -> None:
        bare = Path(os.path.realpath(self.root / "bare"))
        bare.mkdir()
        (bare / "readme.txt").write_text("x")
        state = self.finish(self.make({}, folder=bare))
        self.assertEqual(state.status, cstate.DONE)
        first = next(entry["first"] for entry in self.seen() if "first" in entry)
        self.assertIn(crun.NO_TEST_LINE, first)

    def test_the_command_line_is_the_coders_own(self) -> None:
        self.finish(self.make({}))
        argv = self.runner.argvs[0]
        coder_argv.check_coder_argv(argv)
        self.assertEqual(argv[0], "claude-fake.exe")
        self.assertEqual(argv[argv.index("--model") + 1], "opus")
        self.assertEqual(argv[argv.index("--max-turns") + 1], "40")
        self.assertNotIn(WORDS, " ".join(argv))        # the task goes over stdin, never the command line

    def test_the_config_file_with_the_token_is_gone_at_the_end(self) -> None:
        job = self.make({})
        self.finish(job)
        self.assertFalse((self.job_dir / crun.MCP_FILE).exists())
        self.assertTrue(job._endpoint is not None and job._endpoint.closed)

    def test_a_helper_runs_under_its_own_name(self) -> None:
        job = self.make({"steps": [
            {"agent": "coder", "id": "toolu_h1", "description": "Add sub"},
            {"tool": "Edit", "file": "app.py", "old": "a + b", "new": "b + a", "parent": "toolu_h1", "id": "toolu_e1"},
            {"agent_done": "toolu_h1"}]})
        state = self.finish(job)
        self.assertEqual(state.status, cstate.DONE)
        rows = {row.verb: row for row in state.log}
        self.assertEqual((rows["HAND"].agent, rows["EDIT"].agent), ("lead", "coder"))
        self.assertEqual(state.open_tasks, 0)

    def test_the_snapshot_is_a_copy(self) -> None:
        job = self.make({"end": "hang"})
        job.start()
        self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
        copy = job.snapshot()
        copy.status = "tampered"
        copy.log.append(cstate.LogRow("X", "y"))
        self.assertEqual(job.snapshot().status, cstate.WORKING)
        self.assertEqual(len(job.snapshot().log), 0)

    def test_on_change_is_never_called_under_the_jobs_lock(self) -> None:
        results: list[bool] = []
        holder: list[crun.CoderJob] = []

        def probe() -> None:
            got = holder[0]._lock.acquire(timeout=1.0)
            if got:
                holder[0]._lock.release()
            results.append(got)

        def on_change() -> None:
            worker = threading.Thread(target=probe)
            worker.start()
            worker.join()

        job = self.make({"steps": [{"tool": "Edit", "file": "app.py", "old": "a + b", "new": "b + a"}]},
                        on_change=on_change)
        holder.append(job)
        self.assertEqual(self.finish(job).status, cstate.DONE)
        self.assertGreater(len(results), 5)
        self.assertTrue(all(results))


class CardTests(JobCase):
    PROTECTED = {"tool": "Write", "file": ".claude/settings.json", "content": "{}\n"}

    def test_a_card_allowed_by_a_click(self) -> None:
        job = self.make({"steps": [{"say": "I need to change the tool settings. Then I'm done."}, self.PROTECTED]})
        job.start()
        card = self.shown(job)
        self.assertEqual((card.kind, card.what, card.agent), (policy.K_PROTECTED, "Change git or tool settings", "lead"))
        self.assertEqual(card.reason, "I need to change the tool settings. Then I'm done.")
        self.assertTrue(card.detail.endswith("settings.json"))
        self.assertEqual(job.snapshot().status, cstate.WAITING)
        self.assertFalse((self.folder / ".claude").exists())            # nothing happens before the click
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.assertTrue(job.join(30))
        state = job.snapshot()
        self.assertEqual((state.status, state.asks, state.denied), (cstate.DONE, 1, 0))
        self.assertEqual((self.folder / ".claude" / "settings.json").read_text(), "{}\n")
        self.assertIn(".claude/settings.json", state.files)

    def test_a_card_denied_by_a_click(self) -> None:
        job = self.make({"steps": [self.PROTECTED]})
        job.start()
        card = self.shown(job)
        self.assertTrue(job.answer(card.ask_id, "deny"))
        self.assertTrue(job.join(30))
        state = job.snapshot()
        self.assertEqual((state.status, state.asks, state.denied), (cstate.DONE, 1, 1))
        self.assertFalse((self.folder / ".claude").exists())
        self.assertEqual(self.answers()[0]["behavior"], "deny")
        self.assertEqual(self.answers()[0]["message"], crun.DENIED_TEXT)
        self.assertTrue(state.log[-1].text.endswith("denied"))

    def test_no_answer_is_a_deny(self) -> None:
        job = self.make({"steps": [self.PROTECTED]}, card_wait_s=0.4)
        state = self.finish(job)
        self.assertEqual((state.status, state.asks, state.denied), (cstate.DONE, 1, 1))
        self.assertFalse((self.folder / ".claude").exists())
        self.assertIn("didn't answer", self.answers()[0]["message"])
        self.assertTrue(state.log[-1].text.endswith("timed out"))

    def test_only_the_card_shown_can_be_answered_and_only_by_its_words(self) -> None:
        job = self.make({"steps": [self.PROTECTED]})
        self.assertFalse(job.answer("j1-1", "allow"))                    # nothing waits yet
        job.start()
        card = self.shown(job)
        self.assertFalse(job.answer("j1-99", "allow"))
        self.assertFalse(job.answer(card.ask_id, "yes"))
        self.assertFalse(job.answer(card.ask_id, "Allow"))
        self.assertFalse(job.answer(card.ask_id, ""))
        self.assertEqual(job.snapshot().status, cstate.WAITING)
        self.assertTrue(job.answer(card.ask_id, "deny"))
        self.assertFalse(job.answer(card.ask_id, "allow"))               # answered once
        self.assertTrue(job.join(30))
        self.assertFalse(job.answer(card.ask_id, "allow"))               # the job has ended

    def test_cards_come_one_at_a_time_first_in_first_out(self) -> None:
        job = self.make({"steps": [{"parallel": [
            {"tool": "Write", "file": ".claude/one.txt", "content": "1", "delay": 0},
            {"tool": "Write", "file": ".claude/two.txt", "content": "2", "delay": 0.6}]}]})
        job.start()
        first = self.shown(job)
        self.assertTrue(first.detail.endswith("one.txt"))
        self.until(lambda: job.pending_asks == 2, "the second card to queue")
        self.assertTrue(job.snapshot().ask.detail.endswith("one.txt"))   # still the first one that is shown
        self.assertFalse(job.answer("j1-2", "allow"))                    # the queued one cannot be answered yet
        self.assertTrue(job.answer(first.ask_id, "allow"))
        self.until(lambda: job.snapshot().ask is not None and job.snapshot().ask.ask_id == "j1-2", "the second card")
        self.assertTrue(job.snapshot().ask.detail.endswith("two.txt"))
        self.assertTrue(job.answer("j1-2", "deny"))
        self.assertTrue(job.join(30))
        self.assertTrue((self.folder / ".claude" / "one.txt").is_file())
        self.assertFalse((self.folder / ".claude" / "two.txt").exists())
        self.assertEqual(job.snapshot().asks, 2)

    def test_a_queued_card_waits_its_ten_minutes_from_when_it_is_shown(self) -> None:
        job = self.make({"steps": [{"parallel": [
            {"tool": "Write", "file": ".claude/one.txt", "content": "1", "delay": 0},
            {"tool": "Write", "file": ".claude/two.txt", "content": "2", "delay": 0.2}]}]}, card_wait_s=1.2)
        job.start()
        first = self.shown(job)
        self.until(lambda: job.pending_asks == 2, "the second card to queue")
        time.sleep(0.8)                                                  # past the second card's own wait if it counted
        self.assertEqual(job.pending_asks, 2)
        self.assertTrue(job.answer(first.ask_id, "deny"))
        self.assertTrue(job.join(30))
        self.assertEqual([entry["behavior"] for entry in self.answers()], ["deny", "deny"])
        self.assertIn("didn't answer", self.answers()[1]["message"])

    def test_stop_on_a_card_ends_the_job(self) -> None:
        job = self.make({"steps": [self.PROTECTED, {"tool": "Write", "file": "after.txt", "content": "x"}]})
        job.start()
        card = self.shown(job)
        self.assertTrue(job.answer(card.ask_id, "stop"))
        self.assertTrue(job.join(30))
        state = job.snapshot()
        self.assertEqual((state.status, state.end_reason), (cstate.STOPPED, "stopped"))
        self.assertFalse((self.folder / ".claude").exists())
        self.assertFalse((self.folder / "after.txt").exists())

    def test_an_allowed_install_is_logged_as_a_run(self) -> None:
        job = self.make({"steps": [{"bash": "pip install some-package", "output": "done"}]})
        job.start()
        card = self.shown(job)
        self.assertEqual((card.kind, card.what), (policy.K_INSTALL, "Install a package"))
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.assertTrue(job.join(30))
        state = job.snapshot()
        self.assertEqual([row.verb for row in state.log], ["ASK", "RUN"])
        self.assertEqual(self.answers()[0]["behavior"], "allow")

    def test_a_card_does_not_use_up_the_wall_cap(self) -> None:
        job = self.make({"steps": [self.PROTECTED]}, wall_s=1.0)
        job.start()
        card = self.shown(job)
        time.sleep(1.6)                                                  # past the cap, with the card up
        self.assertEqual(job.snapshot().status, cstate.WAITING)
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.assertTrue(job.join(30))
        self.assertEqual(job.snapshot().status, cstate.DONE)


class RefusalTests(JobCase):
    def test_a_secret_file_is_refused_with_no_card(self) -> None:
        job = self.make({"steps": [{"tool": "Write", "file": ".env", "content": "KEY=1"},
                                   {"tool": "Write", "file": "ok.txt", "content": "fine"}]})
        state = self.finish(job)
        self.assertEqual(state.status, cstate.DONE)
        self.assertFalse((self.folder / ".env").exists())
        self.assertEqual((self.folder / "ok.txt").read_text(), "fine")
        first = self.answers()[0]
        self.assertEqual(first["behavior"], "deny")
        self.assertTrue(first["message"].startswith("Jarvis refused: Change a secret file."))
        self.assertIn("Don't try this again another way", first["message"])
        self.assertEqual((state.asks, state.denied), (0, 1))
        self.assertEqual([row.verb for row in state.log], ["REFUSED", "WRITE"])

    def test_a_command_that_reaches_into_appdata_is_refused(self) -> None:
        job = self.make({"steps": [{"bash": "type C:\\Users\\Nobody\\AppData\\Local\\x\\y.json", "output": ""}]})
        state = self.finish(job)
        self.assertEqual(self.answers()[0]["behavior"], "deny")
        self.assertEqual(state.log[-1].verb, "REFUSED")

    def test_only_the_approve_tool_is_served(self) -> None:
        job = self.make({"end": "hang"})
        job.start()
        self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
        endpoint = job._endpoint
        assert endpoint is not None
        listed = coder_fake_cli.post(endpoint.url, endpoint.token, "tools/list", {})["result"]["tools"]
        self.assertEqual([tool["name"] for tool in listed], ["approve"])
        other = coder_fake_cli.post(endpoint.url, endpoint.token, "tools/call", {"name": "say", "arguments": {}})
        self.assertIn("error", other)
        job.stop()
        self.assertTrue(job.join(20))

    def test_an_edit_that_cannot_be_copied_is_not_made(self) -> None:
        job = self.make({"steps": [{"tool": "Edit", "file": "app.py", "old": "a + b", "new": "b + a"}]})
        with mock.patch.object(crun.CoderJob, "_snapshot", return_value=False):
            state = self.finish(job)
        self.assertEqual(state.status, cstate.DONE)
        self.assertEqual((self.folder / "app.py").read_text(), APP)
        self.assertEqual(self.answers()[0]["message"], crun.NO_COPY_TEXT)


class EndTests(JobCase):
    def test_stop_kills_the_whole_tree(self) -> None:
        pids = self.root / "pids.txt"
        job = self.make({"end": "hang", "child_pids": str(pids)})
        job.start()
        self.until(pids.is_file, "the pids")
        parent, child = (int(word) for word in pids.read_text().split())
        self.assertFalse(process_gone(parent))
        self.assertFalse(process_gone(child))
        self.assertTrue(job.stop("stopped"))
        self.assertTrue(job.join(20))
        self.until(lambda: process_gone(parent) and process_gone(child), "both processes to die", timeout=10)
        state = job.snapshot()
        self.assertEqual((state.status, state.end_reason), (cstate.STOPPED, "stopped"))
        self.assertFalse(job.stop())                                    # it had ended already

    def test_the_turn_cap(self) -> None:
        state = self.finish(self.make({"end": "max_turns", "steps": [{"say": "Working on it."}]}))
        self.assertEqual((state.status, state.end_reason), (cstate.CAPPED, "max_turns"))
        self.assertEqual(self.runner.argvs[0][self.runner.argvs[0].index("--max-turns") + 1], "40")

    def test_the_wall_cap(self) -> None:
        started = time.monotonic()
        state = self.finish(self.make({"end": "hang"}, wall_s=0.8))
        self.assertEqual((state.status, state.end_reason), (cstate.CAPPED, "wall_cap"))
        self.assertLess(time.monotonic() - started, 20)

    def test_an_error_result_fails_the_job(self) -> None:
        state = self.finish(self.make({"end": "error"}))
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "error"))

    def test_output_that_ends_with_no_result_fails_the_job(self) -> None:
        state = self.finish(self.make({"end": "eof"}))
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "exit"))

    def test_a_background_helper_keeps_the_job_open(self) -> None:
        job = self.make({"steps": [
            {"agent": "coder", "id": "toolu_bg", "description": "Work", "background": True},
            {"result": True},
            {"sleep": 0.8},
            {"notify": "toolu_bg"},
            {"sleep": 0.1}]})
        state = self.finish(job)
        self.assertEqual((state.status, state.end_reason, state.open_tasks), (cstate.DONE, "done", 0))
        seen = [next(iter(entry.items())) for entry in self.seen() if "notified" in entry or "result" in entry or "stdin" in entry]
        self.assertEqual(seen, [("result", "success"), ("notified", "toolu_bg"), ("result", "success"), ("stdin", "closed")])

    def test_stdin_closes_at_once_when_no_task_is_open(self) -> None:
        self.finish(self.make({}))
        seen = [next(iter(entry.items())) for entry in self.seen() if "result" in entry or "stdin" in entry]
        self.assertEqual(seen, [("result", "success"), ("stdin", "closed")])


class GuardTests(JobCase):
    def test_a_wrong_init_ends_the_job_before_its_first_turn(self) -> None:
        for override, code in (({"apiKeySource": "ANTHROPIC_API_KEY"}, "init:api_key_source"),
                               ({"tools": ["Read", "WebFetch"]}, "init:tools"),
                               ({"permissionMode": "bypassPermissions"}, "init:permission_mode"),
                               ({"cwd": str(self.root)}, "init:cwd"),
                               ({"mcp_servers": []}, "init:mcp_servers"),
                               ({"agents": ["claude"]}, "init:agents")):
            with self.subTest(code=code):
                job = self.make({"init": override, "steps": [{"tool": "Write", "file": "late.txt", "content": "x"}]})
                state = self.finish(job)
                self.assertEqual((state.status, state.end_reason), (cstate.FAILED, code))
                self.assertFalse((self.folder / "late.txt").exists())
                self.assertEqual(self.answers(), [])
                self.fake_log.unlink(missing_ok=True)

    def test_no_init_in_time(self) -> None:
        state = self.finish(self.make({"no_init": True}, init_s=0.8))
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "init:no_init"))

    def test_too_many_system_events_before_init(self) -> None:
        state = self.finish(self.make({"pre_init": 25}))
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "init:no_init"))

    def test_the_real_runner_is_refused_while_the_test_guard_is_on(self) -> None:
        job = self.make({})
        job._runner = cli.SubprocessRunner()
        with mock.patch.dict(os.environ, {TEST_GUARD_ENV: "1"}):
            state = self.finish(job)
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "test_guard"))
        self.assertEqual(self.runner.argvs, [])

    def test_one_job_at_a_time(self) -> None:
        first = self.make({"end": "hang"})
        first.start()
        self.assertIs(crun.active_job(), first)
        self.until(lambda: first.snapshot().status == cstate.WORKING, "init")
        second = self.make({})
        with self.assertRaises(crun.JobBusy):
            second.start()
        self.assertEqual(second.snapshot().status, cstate.STARTING)
        self.assertTrue(first.stop())
        self.assertTrue(first.join(20))
        self.assertIsNone(crun.active_job())
        self.assertEqual(self.finish(second).status, cstate.DONE)
        with self.assertRaises(RuntimeError):
            second.start()                                               # a job starts once

    def test_nothing_private_reaches_the_log(self) -> None:
        job = self.make({"steps": [
            {"say": "Secret thoughts about quirkyname_widget."},
            {"read": "quirkyname_widget.py"},
            {"tool": "Write", "file": "quirkyname_widget.py", "content": "quirky = 1\n"},
            {"tool": "Write", "file": ".env", "content": "KEY=quirky"},
            {"bash": "python -m unittest quirkyname_widget", "output": "Ran 1 test in 0.001s\n\nOK"}]},
            task=f"{WORDS} quirkyname_widget")
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            state = self.finish(job)
        text = "\n".join(logs.output) + repr(job) + repr(state) + repr(job._endpoint)
        for word in (WORDS, "quirkyname", "Secret thoughts", str(self.folder), str(self.root), ".env", "python -m unittest",
                     job._endpoint.token if job._endpoint else "?"):
            self.assertNotIn(word, text)
        self.assertIn("Coder j1", text)


class UndoTests(JobCase):
    EDITS = [{"tool": "Edit", "file": "app.py", "old": "a + b", "new": "a - b"},
             {"tool": "Write", "file": "pkg/new.py", "content": "x = 1\n"}]

    def edited(self) -> bool:
        return (self.folder / "pkg" / "new.py").is_file() and "a - b" in (self.folder / "app.py").read_text()

    def test_scrap_puts_every_file_back(self) -> None:
        job = self.make({"steps": [*self.EDITS, {"tool": "Write", "file": ".claude/settings.json", "content": "{}"}],
                         "end": "hang"})
        job.start()
        card = self.shown(job)
        self.assertTrue(job.answer(card.ask_id, "allow"))
        self.until(lambda: self.edited() and (self.folder / ".claude" / "settings.json").is_file(), "the edits")
        self.assertTrue(job.scrap())
        self.assertEqual((self.folder / "app.py").read_text(), APP)
        self.assertFalse((self.folder / "pkg").exists())
        self.assertFalse((self.folder / ".claude").exists())
        self.assertTrue(self.folder.is_dir())                            # the project folder itself is never deleted
        self.assertTrue((self.folder / "test_app.py").is_file())
        state = job.snapshot()
        self.assertEqual((state.status, state.end_reason), (cstate.SCRAPPED, "scrapped"))
        self.assertFalse((self.job_dir / crun.SNAPSHOT_DIR).exists())

    def test_backtrack_puts_back_only_the_last_change(self) -> None:
        job = self.make({"steps": self.EDITS, "end": "hang"})
        job.start()
        self.until(self.edited, "the edits")
        self.assertTrue(job.backtrack())
        self.assertIn("a - b", (self.folder / "app.py").read_text())     # the first change stays
        self.assertFalse((self.folder / "pkg" / "new.py").exists())      # the last one is undone
        state = job.snapshot()
        self.assertEqual((state.status, state.end_reason), (cstate.BACKTRACKED, "backtracked"))
        self.assertTrue(state.log[-1].text.startswith("Went back one step"))

    def test_backtrack_twice_over_one_file_goes_back_one_step_at_a_time(self) -> None:
        job = self.make({"steps": [{"tool": "Edit", "file": "app.py", "old": "a + b", "new": "a - b"},
                                   {"tool": "Edit", "file": "app.py", "old": "a - b", "new": "a * b"}], "end": "hang"})
        job.start()
        self.until(lambda: "a * b" in (self.folder / "app.py").read_text(), "both edits")
        self.assertTrue(job.backtrack())
        self.assertIn("a - b", (self.folder / "app.py").read_text())

    def test_backtrack_with_nothing_changed(self) -> None:
        job = self.make({"end": "hang"})
        job.start()
        self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
        self.assertTrue(job.backtrack())
        self.assertEqual(job.snapshot().log[-1].text, "Nothing to go back to.")

    def test_a_stop_can_still_become_a_scrap_until_it_is_carried_out(self) -> None:
        job = self.make({"steps": self.EDITS, "end": "hang"})
        job.start()
        self.until(self.edited, "the edits")
        self.assertTrue(job.stop())
        self.assertTrue(job.scrap() or job.snapshot().status == cstate.STOPPED)   # whichever got there first
        self.assertTrue(job.join(20))
        self.assertFalse(job.scrap())                                    # ended: nothing more to do

    def test_scrap_and_backtrack_when_nothing_is_running(self) -> None:
        job = self.make({})
        self.assertTrue(job.join(1))                                     # never started
        self.assertEqual(self.finish(job).status, cstate.DONE)
        self.assertFalse(job.scrap())
        self.assertFalse(job.backtrack())


@unittest.skipUnless(shutil.which("git"), "git not installed")
class GitJobTests(JobCase):
    def setUp(self) -> None:
        super().setUp()
        sh(self.folder, "init", "-q", "-b", "main")
        sh(self.folder, "config", "user.name", "Owner")
        sh(self.folder, "config", "user.email", "owner@example.invalid")
        sh(self.folder, "add", "-A")
        sh(self.folder, "commit", "-qm", "start")

    def test_done_commits_the_work_on_the_jobs_branch_with_gits_own_counts(self) -> None:
        job = self.make({"steps": [{"tool": "Edit", "file": "app.py", "old": "a + b", "new": "a - b"},
                                   {"tool": "Write", "file": "extra.py", "content": "x = 1\ny = 2\n"}]}, git=True,
                        title="Add sub")
        state = self.finish(job)
        self.assertEqual(state.status, cstate.DONE)
        self.assertEqual((state.git, state.branch), (True, "jarvis/add-sub-abc123"))
        self.assertEqual(sh(self.folder, "symbolic-ref", "--short", "HEAD"), "jarvis/add-sub-abc123")
        self.assertEqual(sh(self.folder, "log", "-1", "--format=%s"), "Jarvis: Add sub")
        self.assertEqual(sh(self.folder, "status", "--porcelain"), "")
        self.assertEqual((state.files["app.py"].added, state.files["app.py"].removed), (1, 1))
        self.assertEqual((state.files["extra.py"].added, state.files["extra.py"].removed), (2, 0))
        self.assertEqual(sh(self.folder, "rev-parse", "main"), sh(self.folder, "rev-parse", "main"))

    def test_scrap_commits_the_work_as_scrapped_then_undoes_it(self) -> None:
        job = self.make({"steps": [*UndoTests.EDITS], "end": "hang"}, git=True, title="Add sub")
        job.start()
        self.until(lambda: (self.folder / "pkg" / "new.py").is_file() and "a - b" in (self.folder / "app.py").read_text(),
                   "the edits")
        before = sh(self.folder, "rev-parse", "main")
        self.assertTrue(job.scrap())
        self.assertEqual((self.folder / "app.py").read_text(), APP)
        self.assertFalse((self.folder / "pkg").exists())
        self.assertEqual(sh(self.folder, "symbolic-ref", "--short", "HEAD"), "main")
        self.assertEqual(sh(self.folder, "rev-parse", "main"), before)
        self.assertEqual(sh(self.folder, "log", "-1", "--format=%s", "jarvis/add-sub-abc123"), "Jarvis: Add sub (scrapped)")
        self.assertIn("a - b", sh(self.folder, "show", "jarvis/add-sub-abc123:app.py"))     # the work is kept
        self.assertEqual(job.snapshot().status, cstate.SCRAPPED)
        self.assertEqual(sh(self.folder, "status", "--porcelain"), "")
        self.assertTrue(self.folder.is_dir())

    def test_a_stopped_job_is_not_committed(self) -> None:
        job = self.make({"steps": [*UndoTests.EDITS], "end": "hang"}, git=True)
        job.start()
        self.until(lambda: (self.folder / "pkg" / "new.py").is_file(), "the edits")
        self.assertTrue(job.stop())
        self.assertTrue(job.join(20))
        self.assertEqual(sh(self.folder, "log", "-1", "--format=%s"), "start")
        self.assertNotEqual(sh(self.folder, "status", "--porcelain"), "")

    def test_a_repo_in_the_middle_of_a_merge_does_not_start(self) -> None:
        with mock.patch.object(cgit.GitJob, "prepare", side_effect=cgit.GitError("unmerged")):
            state = self.finish(self.make({}, git=True))
        self.assertEqual((state.status, state.end_reason), (cstate.FAILED, "git:unmerged"))
        self.assertEqual(self.runner.argvs, [])

    # ---- a job that changed no file leaves the owner on their own branch ------------------------------------------------

    def head(self) -> str:
        return sh(self.folder, "symbolic-ref", "--short", "HEAD")

    def acts(self, state: cstate.JobState) -> list[str]:
        return [act["key"] for act in frames.from_job(state, now=0.0, remote=True).frame["body"]["acts"]]

    def test_a_stopped_job_that_changed_nothing_puts_the_owner_back_on_their_branch(self) -> None:
        job = self.make({"end": "hang"}, git=True)
        job.start()
        self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
        self.assertEqual(self.head(), "jarvis/add-sub-abc123")            # while it works the job is on its own branch
        self.assertTrue(job.stop())
        self.assertTrue(job.join(20))
        state = job.snapshot()
        self.assertEqual((state.status, state.reverted), (cstate.STOPPED, True))
        self.assertEqual((self.head(), sh(self.folder, "status", "--porcelain")), ("main", ""))
        self.assertEqual(self.acts(state), ["close"])                      # nothing to undo
        self.assertEqual(frames.from_job(state, now=0.0).frame["body"]["end"]["branch"], "")
        self.assertTrue(state.log[-1].text.startswith("Nothing was changed"))
        self.assertEqual(sh(self.folder, "rev-parse", "jarvis/add-sub-abc123"), sh(self.folder, "rev-parse", "main"))

    def test_a_capped_or_failed_job_that_changed_nothing_does_too(self) -> None:
        for end, status in (("max_turns", cstate.CAPPED), ("error", cstate.FAILED), ("eof", cstate.FAILED)):
            with self.subTest(end=end):
                if self.has_branch():                                      # (the last round's, kept as it always is)
                    sh(self.folder, "branch", "-D", "jarvis/add-sub-abc123")
                state = self.finish(self.make({"end": end, "steps": [{"say": "Working on it."}]}, git=True))
                self.assertEqual((state.status, state.reverted), (status, True))
                self.assertEqual(self.head(), "main")
                self.assertEqual(self.acts(state), ["close"])

    def has_branch(self) -> bool:
        return bool(sh(self.folder, "branch", "--list", "jarvis/add-sub-abc123"))

    def test_a_job_that_cannot_start_after_its_branch_was_made_leaves_the_owner_on_their_branch(self) -> None:
        with mock.patch.object(crun.coder_argv, "build_coder_argv", side_effect=ValueError("no")):
            state = self.finish(self.make({}, git=True))
        self.assertEqual((state.status, state.end_reason, state.reverted), (cstate.FAILED, "argv", True))
        self.assertEqual(self.runner.argvs, [])
        self.assertEqual((self.head(), sh(self.folder, "status", "--porcelain")), ("main", ""))

    def test_a_job_that_changed_files_stays_on_its_branch_with_undo(self) -> None:
        job = self.make({"steps": [*UndoTests.EDITS], "end": "hang"}, git=True)
        job.start()
        self.until(lambda: (self.folder / "pkg" / "new.py").is_file(), "the edits")
        self.assertTrue(job.stop())
        self.assertTrue(job.join(20))
        state = job.snapshot()
        self.assertEqual((state.status, state.reverted), (cstate.STOPPED, False))
        self.assertEqual(self.head(), "jarvis/add-sub-abc123")
        self.assertEqual(self.acts(state), ["see_changes", "undo", "close"])

    def test_a_change_made_without_an_edit_still_keeps_the_branch_and_offers_undo(self) -> None:
        job = self.make({"end": "hang"}, git=True)
        job.start()
        self.until(lambda: job.snapshot().status == cstate.WORKING, "init")
        (self.folder / "made-by-a-command.txt").write_text("x\n")          # (an allowed command, not an Edit or Write)
        self.assertTrue(job.stop())
        self.assertTrue(job.join(20))
        state = job.snapshot()
        self.assertEqual((state.status, state.reverted, list(state.files)), (cstate.STOPPED, False, []))
        self.assertEqual(self.head(), "jarvis/add-sub-abc123")
        self.assertIn("undo", self.acts(state))

    def test_backtracking_the_only_change_puts_the_owner_back_too(self) -> None:
        job = self.make({"steps": [UndoTests.EDITS[0]], "end": "hang"}, git=True)
        job.start()
        self.until(lambda: "a - b" in (self.folder / "app.py").read_text(), "the edit")
        self.assertTrue(job.backtrack())
        state = job.snapshot()
        self.assertEqual((state.status, state.reverted), (cstate.BACKTRACKED, True))
        self.assertEqual((self.head(), (self.folder / "app.py").read_text()), ("main", APP))


class ReprTests(unittest.TestCase):
    def test_the_job_s_own_pieces_show_no_path_command_or_words_in_their_repr(self) -> None:
        card = cstate.AskCard("j1-1", "Run SECRETWHAT", "SECRETCMD --now", "changes SECRETPATH", policy.K_COMMAND,
                              reason="SECRETSAID")
        snap = crun._Snap(3, "C:/SECRETPATH/place.py", True)
        pending = crun._Pending(card)
        for text in (repr(snap), repr(pending), repr([snap, pending]), str(snap)):
            self.assertNotIn("SECRET", text)
            self.assertNotIn("place.py", text)
        self.assertEqual(repr(snap), "_Snap(n=3, existed=True)")
        self.assertTrue(repr(pending).startswith("_Pending("))


if __name__ == "__main__":
    unittest.main()
