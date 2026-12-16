"""claude_job (the base of Jarvis's Claude Code jobs): the one slot is shared by every kind of job, and the coder's command
line and environment are pinned whole, so a later change to the base cannot alter them quietly. No process is started: the
runners here only record, or wait."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from briefing_reader import claude_job
from briefing_reader.ask import cli
from briefing_reader.coder import argv as coder_argv
from briefing_reader.coder import policy
from briefing_reader.coder import runner as crun
from briefing_reader.coder import state as cstate


class RecordingRunner:
    """Records what the job would start, then fails to start it (so no process exists). Can wait first."""

    def __init__(self, gate: threading.Event | None = None) -> None:
        self.gate = gate
        self.entered = threading.Event()
        self.calls: list[dict[str, Any]] = []

    def start(self, argv, *, stdin_text, env, cwd):
        self.calls.append({"argv": list(argv), "stdin_text": stdin_text, "env": dict(env), "cwd": cwd})
        self.entered.set()
        if self.gate is not None:
            self.gate.wait(20)
        raise OSError("not started")


class MiniJob(claude_job.ClaudeJob):
    """The smallest second kind: it holds the slot until its gate opens, then ends without a process."""

    NAME = "Mini"

    def __init__(self, job_dir: Path, gate: threading.Event) -> None:
        super().__init__("m1", RecordingRunner(), "claude-fake.exe", job_dir=job_dir, wall_s=60.0, card_wait_s=30.0)
        self.gate = gate
        self.in_setup = threading.Event()
        self.state = cstate.JobState(job_id="m1", title="Mini", project="mini", task="")

    def _setup(self) -> bool:
        self.in_setup.set()
        self.gate.wait(20)
        self._request_end(cstate.FAILED, "mini")
        return False


class JobCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="claude-job-"))
        self.folder = Path(os.path.realpath(self.root / "proj"))
        self.folder.mkdir()
        self.env = {"LOCALAPPDATA": str(self.root), "USERPROFILE": str(self.root)}
        self.gate = threading.Event()
        self.jobs: list[claude_job.ClaudeJob] = []

    def tearDown(self) -> None:
        self.gate.set()
        for job in self.jobs:
            job.stop("teardown")
            job.join(20)
        shutil.rmtree(self.root, ignore_errors=True)

    def coder(self, runner: RecordingRunner, **options: Any) -> crun.CoderJob:
        rules = policy.JobRules(folder=self.folder, refused=policy.refused_places(self.env), test=None, environ=self.env)
        job = crun.CoderJob("Add a sub function", "Add sub", self.folder, rules, runner, "claude-fake.exe",
                            job_dir=self.root / "jobs" / "j1", job_id="j1", connect_s=0.1, **options)
        self.jobs.append(job)
        return job

    def mini(self) -> MiniJob:
        job = MiniJob(self.root / "jobs" / "m1", self.gate)
        self.jobs.append(job)
        return job


class SlotTests(JobCase):
    def test_a_coding_job_cannot_start_beside_another_kind(self) -> None:
        mini = self.mini()
        mini.start()
        self.assertTrue(mini.in_setup.wait(10))
        self.assertIs(claude_job.active_job(), mini)
        self.assertIsNone(crun.active_job())                  # the coder's view holds only its own kind
        with self.assertRaises(claude_job.JobBusy):
            self.coder(RecordingRunner()).start()
        self.gate.set()
        self.assertTrue(mini.join(20))
        self.assertEqual((mini.state.status, mini.state.end_reason), (cstate.FAILED, "mini"))
        self.assertIsNone(claude_job.active_job())

    def test_another_kind_cannot_start_beside_a_coding_job(self) -> None:
        runner = RecordingRunner(self.gate)
        coder = self.coder(runner)
        coder.start()
        self.assertTrue(runner.entered.wait(10))
        self.assertIs(crun.active_job(), coder)
        self.assertIs(claude_job.active_job(), coder)
        with self.assertRaises(claude_job.JobBusy):
            self.mini().start()
        with self.assertRaises(crun.JobBusy):                 # one name for it, wherever it is reached from
            self.coder(RecordingRunner()).start()
        self.gate.set()
        self.assertTrue(coder.join(20))
        self.assertEqual((coder.state.status, coder.state.end_reason), (cstate.FAILED, "start"))
        self.assertIsNone(crun.active_job())

    def test_the_slot_is_free_again_after_either_kind_ends(self) -> None:
        mini = self.mini()
        self.gate.set()
        mini.start()
        self.assertTrue(mini.join(20))
        runner = RecordingRunner()
        coder = self.coder(runner)
        coder.start()
        self.assertTrue(coder.join(20))
        self.assertEqual(len(runner.calls), 1)

    def test_a_job_starts_once(self) -> None:
        mini = self.mini()
        self.gate.set()
        mini.start()
        self.assertTrue(mini.join(20))
        with self.assertRaises(RuntimeError):
            mini.start()


class OwnToolsTests(JobCase):
    """A kind with no tools of its own offers the approve tool and nothing else (the coding job and a second kind alike)."""

    def test_the_base_knows_the_approve_tool_only_and_answers_no_other(self) -> None:
        for job in (self.coder(RecordingRunner()), self.mini()):
            self.assertTrue(job._known("approve"))
            for name in ("look", "mcp__jarvis__approve", "", None, 3, ["approve"]):
                self.assertFalse(job._known(name), repr(name))
            answer = job._tool("look", {}, mock.Mock())
            self.assertTrue(answer.is_error)
            self.assertEqual([tool["name"] for tool in job._listing()], ["approve"])


class AnswerTests(JobCase):
    """A click is a card id and a button word, both text: anything else is False, never a TypeError (a list or a dict is not
    hashable, so it used to blow up the lookup of the button)."""

    ODD = (None, 1, 0.5, True, b"allow", ("allow",), ["allow"], {"allow": 1}, {"allow"}, [], {})

    def test_an_id_or_a_button_that_is_not_text_is_false_for_a_coding_job(self) -> None:
        job = self.coder(RecordingRunner())
        for odd in self.ODD:
            with self.subTest(repr(odd)):
                self.assertFalse(job.answer("j1-1", odd))
                self.assertFalse(job.answer(odd, "allow"))
                self.assertFalse(job.answer(odd, odd))

    def test_an_id_or_a_button_that_is_not_text_is_false_for_any_other_kind(self) -> None:
        job = self.mini()
        for odd in self.ODD:
            with self.subTest(repr(odd)):
                self.assertFalse(job.answer("m1-1", odd))
                self.assertFalse(job.answer(odd, "allow"))
        self.assertFalse(job.answer("m1-1", "allow"))                          # and plain text with no card is False too


class CoderPinTests(JobCase):
    """What the coder starts Claude Code with, whole. Change any of it on purpose and change this with it."""

    def run_one(self) -> dict[str, Any]:
        runner = RecordingRunner()
        job = self.coder(runner)
        job.start()
        self.assertTrue(job.join(20))
        self.assertEqual(len(runner.calls), 1)
        return runner.calls[0]

    def test_the_command_line_is_exactly_the_coders(self) -> None:
        call = self.run_one()
        agents = {
            "coder": {"description": "Makes the code changes the lead asks for.",
                      "prompt": ("You make the code change the lead gives you, inside the project folder, and then say in a few "
                                 "lines what you changed. Use Bash only for the project's test command, exactly as the lead "
                                 "gives it. Secret files are off limits. If a step is refused, don't try it another way."),
                      "tools": ["Read", "Glob", "Grep", "Edit", "Write", "Bash"], "model": "sonnet"},
            "checker": {"description": "Runs the project's tests and reviews the change; never edits.",
                        "prompt": ("You run the project's test command exactly as the lead gives it and review the change. You "
                                   "never edit files. Report: how many tests ran, how many passed, and anything wrong with "
                                   "the change."),
                        "tools": ["Read", "Glob", "Grep", "Bash"], "model": "sonnet"}}
        assets = Path(coder_argv.__file__).resolve().parent / "assets"
        self.assertEqual(call["argv"], [
            "claude-fake.exe", "-p", "--output-format", "stream-json", "--verbose", "--input-format", "stream-json",
            "--model", "opus",
            "--append-system-prompt-file", str(assets / "coder_prompt.md"),
            "--tools", "Read,Glob,Grep,Edit,Write,Bash,Agent",
            "--allowedTools", "Read,Glob,Grep",
            "--mcp-config", str(self.root / "jobs" / "j1" / "mcp.json"),
            "--strict-mcp-config",
            "--setting-sources", "",
            "--settings", str(assets / "coder_settings.json"),
            "--disable-slash-commands",
            "--permission-mode", "manual",
            "--permission-prompts", "host",
            "--permission-prompt-tool", "mcp__jarvis__approve",
            "--agents", json.dumps(agents, separators=(",", ":")),
            "--max-turns", "40",
            "--no-session-persistence", "--restricted"])
        coder_argv.check_coder_argv(call["argv"])

    def test_the_task_never_reaches_the_command_line_and_the_folder_is_the_projects(self) -> None:
        call = self.run_one()
        self.assertNotIn("Add a sub function", " ".join(call["argv"]))
        self.assertEqual(call["stdin_text"], "")
        self.assertEqual(Path(call["cwd"]), self.folder)

    def test_the_environment_switches(self) -> None:
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-invented", "GITHUB_TOKEN": "invented"}):
            call = self.run_one()
        env = call["env"]
        self.assertEqual(env, coder_argv.coder_env(os.environ))
        for name, value in (("DISABLE_TELEMETRY", "1"), ("DISABLE_ERROR_REPORTING", "1"), ("MCP_TOOL_TIMEOUT", "720000"),
                            ("ENABLE_CLAUDEAI_MCP_SERVERS", "false"), ("CLAUDE_CODE_DISABLE_AUTO_MEMORY", "1"),
                            ("DISABLE_AUTOUPDATER", "1")):
            self.assertEqual(env.get(name), value, name)
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertNotIn("GITHUB_TOKEN", env)
        self.assertEqual({name for name in env if name.upper() not in cli.CHILD_ENV_ALLOWED},
                         {"DISABLE_TELEMETRY", "DISABLE_ERROR_REPORTING", "MCP_TOOL_TIMEOUT", *cli.CHILD_ENV})


if __name__ == "__main__":
    unittest.main()
