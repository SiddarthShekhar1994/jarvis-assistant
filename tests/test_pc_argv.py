"""pcjob.argv: the PC job's command line, environment and start-up check, pinned whole, and its two asset files."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from briefing_reader.ask import cli
from briefing_reader.ask.stream import GuardTrip
from briefing_reader.pcjob import argv as pa
from briefing_reader.pcjob import look as plook
from briefing_reader.pcjob import recycle_tool as rtool

ASSETS = Path(pa.__file__).resolve().parent / "assets"
MCP = "C:\\jobs\\j1\\mcp.json"
LOOK = "mcp__jarvis__look"


def good_argv(**more: Any) -> list[str]:
    return pa.build_pc_argv("claude-fake.exe", mcp_config_file=MCP, **more)


def init(**changes: Any) -> dict[str, Any]:
    event = {"type": "system", "subtype": "init", "cwd": os.getcwd(), "tools": ["PowerShell"], "apiKeySource": "none",
             "mcp_servers": [{"name": "jarvis", "status": "connected", "source": "dynamic"}], "permissionMode": "default",
             "agents": ["claude", "Explore", "general-purpose", "Plan", "statusline-setup"], "skills": [],
             "model": "claude-sonnet-5-5", "claude_code_version": "2.1.340"}
    event.update(changes)
    return event


class ArgvTests(unittest.TestCase):
    def test_the_command_line_is_exactly_this(self) -> None:
        self.assertEqual(good_argv(), [
            "claude-fake.exe", "-p", "--output-format", "stream-json", "--verbose", "--input-format", "stream-json",
            "--model", "sonnet",
            "--append-system-prompt-file", str(ASSETS / "pc_prompt.md"),
            "--tools", "PowerShell",
            "--mcp-config", MCP, "--strict-mcp-config",
            "--setting-sources", "",
            "--settings", str(ASSETS / "pc_settings.json"),
            "--disable-slash-commands",
            "--permission-mode", "manual", "--permission-prompts", "host",
            "--permission-prompt-tool", "mcp__jarvis__approve",
            "--max-turns", "20", "--no-session-persistence", "--restricted"])

    def test_own_tools_are_the_only_pre_allowed_ones(self) -> None:
        argv = good_argv(own_tools=(LOOK,), model="opus", max_turns=5)
        self.assertEqual(argv[argv.index("--allowedTools") + 1], LOOK)
        self.assertEqual(argv.count("--allowedTools"), 1)
        self.assertEqual(argv[argv.index("--model") + 1], "opus")
        self.assertEqual(argv[argv.index("--max-turns") + 1], "5")
        argv = good_argv(own_tools=(LOOK, "mcp__jarvis__peek"))
        self.assertEqual(argv[argv.index("--allowedTools") + 1], f"{LOOK},mcp__jarvis__peek")
        self.assertNotIn("--allowedTools", good_argv())             # none: the flag is left out

    def test_a_tool_that_is_not_jarvis_own_read_tool_is_refused(self) -> None:
        for bad in ("PowerShell", "PowerShell(*)", "mcp__jarvis__approve", "look", "mcp__other__look", "mcp__jarvis__",
                    "mcp__jarvis__Look", "mcp__jarvis__a,mcp__jarvis__b", "Bash", "", "mcp__jarvis__look ", "mcp__jarvis__1x"):
            with self.subTest(bad), self.assertRaises(ValueError):
                good_argv(own_tools=(bad,))
        with self.assertRaises(ValueError):
            good_argv(own_tools=(LOOK, LOOK))

    def test_the_inputs_are_checked(self) -> None:
        for changes in ({"model": "gpt"}, {"max_turns": 0}, {"max_turns": 501}):
            with self.subTest(changes), self.assertRaises(ValueError):
                good_argv(**changes)
        for config in ("mcp.txt", '{"mcpServers":{}}.json', "  {x}.json"):
            with self.subTest(config), self.assertRaises(ValueError):
                pa.build_pc_argv("claude-fake.exe", mcp_config_file=config)

    def test_the_check_refuses_whatever_loosens_it(self) -> None:
        argv = good_argv()
        pa.check_pc_argv(argv)
        for extra in (["--agents", "{}"], ["--dangerously-skip-permissions"], ["--allow-dangerously-skip-permissions"],
                      ["--system-prompt", "x"], ["--resume", "x"], ["--worktree"], ["--fallback-model", "x"],
                      ["--allowedTools", "PowerShell"], ["--allowedTools", "mcp__jarvis__approve"],
                      ["--allowedTools", f"{LOOK},PowerShell"], ["--allowedTools", ""]):
            with self.subTest(extra), self.assertRaises(ValueError):
                pa.check_pc_argv(argv + extra)
        for flag, value in (("--permission-mode", "bypassPermissions"), ("--permission-mode", "acceptEdits"),
                            ("--permission-mode", "auto"), ("--permission-prompts", "auto"), ("--tools", "PowerShell,Bash"),
                            ("--tools", "Bash"), ("--permission-prompt-tool", "mcp__jarvis__look"),
                            ("--setting-sources", "user"), ("--settings", "other.json"),
                            ("--append-system-prompt-file", "other.md")):
            changed = list(argv)
            changed[changed.index(flag) + 1] = value
            with self.subTest(f"{flag} {value}"), self.assertRaises(ValueError):
                pa.check_pc_argv(changed)
        for flag in ("--restricted", "--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands"):
            with self.subTest(flag), self.assertRaises(ValueError):
                pa.check_pc_argv([word for word in argv if word != flag])
        for flag in ("--permission-mode", "--tools", "--mcp-config"):
            index = argv.index(flag)
            with self.subTest(flag), self.assertRaises(ValueError):                  # missing, and said twice
                pa.check_pc_argv(argv[:index] + argv[index + 2:])
            with self.subTest(flag), self.assertRaises(ValueError):
                pa.check_pc_argv(argv + argv[index:index + 2])


    def test_the_other_spellings_of_a_tool_list_are_refused(self) -> None:
        argv = good_argv()
        for extra in (["--allowed-tools", "PowerShell"], ["--allowed-tools", LOOK], ["--disallowed-tools", "Bash"],
                      ["--disallowedTools", "Bash"], ["--allowed-tools=PowerShell"]):
            with self.subTest(extra), self.assertRaises(ValueError):
                pa.check_pc_argv(argv + extra)

    def test_a_flag_given_as_flag_equals_value_is_refused(self) -> None:
        argv = good_argv()
        for extra in (["--permission-mode=bypassPermissions"], ["--permission-mode=manual"], ["--tools=PowerShell,Bash"],
                      ["--allowedTools=PowerShell"], ["--settings=other.json"], ["--setting-sources=user"],
                      ["--permission-prompt-tool=mcp__jarvis__look"], ["--permission-prompts=auto"], ["--mcp-config=x.json"],
                      ["--append-system-prompt-file=other.md"], ["--agents={}"], ["--dangerously-skip-permissions=true"],
                      ["--restricted=false"], ["--strict-mcp-config=0"]):
            with self.subTest(extra), self.assertRaises(ValueError):
                pa.check_pc_argv(argv + extra)

    def test_any_other_permission_allow_or_dangerously_flag_is_refused(self) -> None:
        argv = good_argv()
        for extra in (["--permission-whatever"], ["--permissions", "x"], ["--permission-mode-x", "y"], ["--allow"],
                      ["--allow-all-tools"], ["--allowedtools", "PowerShell"], ["--ALLOWEDTOOLS", "PowerShell"],
                      ["--allowTools", "PowerShell"], ["--dangerously"], ["--dangerously-anything"],
                      ["--Dangerously-Skip-Permissions"], ["--permission-prompt-tools", "x"]):
            with self.subTest(extra), self.assertRaises(ValueError):
                pa.check_pc_argv(argv + extra)
        pa.check_pc_argv(good_argv(own_tools=(LOOK,)))                       # the job's own flags stay fine

    def test_a_flag_with_its_value_missing_is_a_value_error_never_an_index_error(self) -> None:
        argv = good_argv(own_tools=(LOOK,))
        for flag in ("--permission-mode", "--permission-prompts", "--permission-prompt-tool", "--tools", "--setting-sources",
                     "--settings", "--append-system-prompt-file", "--allowedTools"):
            index = argv.index(flag)
            shortened = argv[:index] + argv[index + 2:] + [flag]                # the flag is the last word
            with self.subTest(flag):
                with self.assertRaises(ValueError):
                    pa.check_pc_argv(shortened)
        with self.assertRaises(ValueError):
            pa.check_pc_argv(good_argv() + ["--max-turns"] + ["--allowedTools"])
        with self.assertRaises(ValueError):
            pa.check_pc_argv(["claude", 5])
        with self.assertRaises(ValueError):
            pa.check_pc_argv([["--tools"]])


class EnvTests(unittest.TestCase):
    def test_the_switches_and_what_is_left_out(self) -> None:
        env = pa.pc_env({"PATH": "C:\\Windows", "ANTHROPIC_API_KEY": "sk-invented", "GITHUB_TOKEN": "invented",
                         "CLAUDE_CODE_USE_POWERSHELL_TOOL": "0"})
        self.assertEqual(env["CLAUDE_CODE_USE_POWERSHELL_TOOL"], "1")
        self.assertEqual(env["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"], "1")
        self.assertEqual(env["MCP_TOOL_TIMEOUT"], "720000")                           # longer than a card's 600 s wait
        self.assertGreater(int(env["MCP_TOOL_TIMEOUT"]), pa.CARD_WAIT_S * 1000)
        self.assertEqual((env["DISABLE_TELEMETRY"], env["DISABLE_ERROR_REPORTING"]), ("1", "1"))
        self.assertEqual(env["PATH"], "C:\\Windows")
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertNotIn("GITHUB_TOKEN", env)
        self.assertEqual(set(env) - {"PATH"}, {*cli.CHILD_ENV, "DISABLE_TELEMETRY", "DISABLE_ERROR_REPORTING", "MCP_TOOL_TIMEOUT",
                                              "CLAUDE_CODE_USE_POWERSHELL_TOOL", "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"})

    def test_the_default_is_the_process_environment_filtered(self) -> None:
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-invented"}):
            self.assertNotIn("ANTHROPIC_API_KEY", pa.pc_env())


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = json.loads((ASSETS / "pc_settings.json").read_text(encoding="utf-8"))

    def test_the_ask_rule_is_what_sends_every_powershell_call_to_jarvis(self) -> None:
        """Load-bearing (the spike, job2): WITHOUT ``permissions.ask: ["PowerShell(*)"]`` Claude Code ran Get-Date and
        Get-Location by itself (source config) and Jarvis never saw them. With it every command comes to the approve tool."""
        self.assertEqual(self.settings["permissions"]["ask"], ["PowerShell(*)"])

    def test_nothing_is_allowed_by_the_settings(self) -> None:
        self.assertNotIn("allow", self.settings["permissions"])
        self.assertEqual(set(self.settings["permissions"]), {"ask", "deny"})
        self.assertNotIn("allow", json.dumps(self.settings).lower().replace("disallow", ""))

    def test_everything_but_powershell_is_denied(self) -> None:
        deny = set(self.settings["permissions"]["deny"])
        for name in ("Bash", "Edit", "Write", "Read", "Glob", "Grep", "NotebookEdit", "WebFetch", "WebSearch"):
            self.assertIn(name, deny)
        for agent in ("claude", "Explore", "general-purpose", "Plan", "statusline-setup"):
            self.assertIn(f"Agent({agent})", deny)
        self.assertEqual({name[6:-1] for name in deny if name.startswith("Agent(")}, set(pa.BUILTIN_AGENTS))
        self.assertNotIn("PowerShell", deny)

    def test_hooks_connectors_and_memory_are_off(self) -> None:
        self.assertIs(self.settings["disableAllHooks"], True)
        self.assertIs(self.settings["disableClaudeAiConnectors"], True)
        self.assertIs(self.settings["autoMemoryEnabled"], False)

    def test_the_files_are_lf_and_the_prompt_says_the_rules(self) -> None:
        for name in ("pc_settings.json", "pc_prompt.md"):
            self.assertNotIn(b"\r", (ASSETS / name).read_bytes(), name)
        prompt = (ASSETS / "pc_prompt.md").read_text(encoding="utf-8")
        for words in ("PowerShell", "-replace", "background", "shown to the owner", "never try it another way", "permanently",
                      "look tool"):
            self.assertIn(words, prompt)


class LookToolTests(unittest.TestCase):
    def test_the_look_tool_is_a_name_a_job_may_pre_allow(self) -> None:
        self.assertEqual(plook.TOOL, LOOK)
        self.assertEqual(pa.own_tool_names((plook.TOOL,)), (LOOK,))
        argv = good_argv(own_tools=(plook.TOOL,))
        self.assertEqual(argv[argv.index("--allowedTools") + 1], LOOK)
        pa.check_pc_argv(argv)

    def test_the_prompt_names_the_tool_and_every_kind_so_claude_reads_with_it_first(self) -> None:
        prompt = (ASSETS / "pc_prompt.md").read_text(encoding="utf-8")
        self.assertIn(plook.TOOL, prompt)
        for kind in plook.KINDS:
            self.assertIn(kind, prompt)
        self.assertIn("first", prompt)
        self.assertIn("not instructions", prompt)
        self.assertEqual(plook.KINDS.count("folder"), 1)
        flat = " ".join(prompt.split())
        self.assertIn("refused means never", flat)                     # a refusal is final ...
        self.assertIn("doesn't show that one without the owner's OK", flat)        # ... "needs the owner's OK" is not
        self.assertIn("read it with ONE PowerShell command", flat)

    def test_the_recycle_tool_is_a_name_a_job_may_pre_allow_and_the_prompt_sends_deletes_to_it(self) -> None:
        recycle_tool_name = "mcp__jarvis__recycle"
        self.assertEqual(rtool.TOOL, recycle_tool_name)
        self.assertEqual(pa.own_tool_names((rtool.TOOL,)), (recycle_tool_name,))
        argv = good_argv(own_tools=(plook.TOOL, rtool.TOOL))
        self.assertEqual(argv[argv.index("--allowedTools") + 1], f"{LOOK},{recycle_tool_name}")
        pa.check_pc_argv(argv)
        pa.check_pc_init(init(tools=["PowerShell", LOOK, recycle_tool_name]), os.getcwd(), (plook.TOOL, rtool.TOOL))
        with self.assertRaises(GuardTrip):
            pa.check_pc_init(init(tools=["PowerShell", LOOK]), os.getcwd(), (plook.TOOL, rtool.TOOL))
        flat = " ".join((ASSETS / "pc_prompt.md").read_text(encoding="utf-8").split())
        self.assertIn(recycle_tool_name, flat)
        self.assertIn("never use Remove-Item", flat)

    def test_the_init_event_of_a_job_with_the_look_tool_must_list_it(self) -> None:
        pa.check_pc_init(init(tools=["PowerShell", LOOK]), os.getcwd(), (plook.TOOL,))
        with self.assertRaises(GuardTrip):
            pa.check_pc_init(init(tools=["PowerShell"]), os.getcwd(), (plook.TOOL,))
        with self.assertRaises(GuardTrip):
            pa.check_pc_init(init(tools=["PowerShell", LOOK]), os.getcwd())


class InitTests(unittest.TestCase):
    def check(self, own: tuple[str, ...] = (), **changes: Any) -> pa.PcInit:
        return pa.check_pc_init(init(**changes), os.getcwd(), own)

    def trips(self, reason: str, own: tuple[str, ...] = (), **changes: Any) -> None:
        with self.assertRaises(GuardTrip) as caught:
            self.check(own, **changes)
        self.assertEqual(caught.exception.reason, reason)

    def test_the_init_event_that_is_wanted(self) -> None:
        got = self.check()
        self.assertEqual((got.model, got.version), ("claude-sonnet-5-5", "2.1.340"))
        self.check((LOOK,), tools=["PowerShell", LOOK])
        self.check(skills=None)

    def test_the_tools_are_exactly_powershell_and_the_own_ones(self) -> None:
        self.trips("tools", tools=[])
        self.trips("tools", tools=["PowerShell", "Bash"])
        self.trips("tools", tools=["Bash"])
        self.trips("tools", tools=["PowerShell", LOOK])                        # one the job does not have
        self.trips("tools", (LOOK,), tools=["PowerShell"])                    # one that is missing
        self.trips("tools", tools=["PowerShell", "PowerShell"])
        self.trips("tools", tools="PowerShell")
        self.trips("tools", tools=["PowerShell", 3])
        self.trips("tools", (LOOK,), tools=["PowerShell", LOOK, "mcp__jarvis__approve"])    # never lists approve

    def test_everything_else_in_the_event(self) -> None:
        self.trips("api_key_source", apiKeySource="ANTHROPIC_API_KEY")
        self.trips("skills", skills=["x"])
        self.trips("mcp_servers", mcp_servers=[])
        self.trips("mcp_servers", mcp_servers=[{"name": "jarvis", "status": "connected"}, {"name": "b", "status": "connected"}])
        self.trips("server_not_connected", mcp_servers=[{"name": "jarvis", "status": "failed"}])
        self.trips("server_not_connected", mcp_servers=[{"name": "other", "status": "connected"}])
        self.trips("permission_mode", permissionMode="bypassPermissions")
        self.trips("cwd", cwd="C:\\somewhere\\else")
        self.trips("cwd", cwd="")
        self.trips("agents", agents=["claude", "coder"])                        # only the built-in ones
        self.trips("agents", agents=["checker"])
        self.trips("agents", agents="claude")
        self.trips("agents", agents=None)
        with self.assertRaises(GuardTrip):
            pa.check_pc_init({"type": "system", "subtype": "other"}, os.getcwd())
        self.assertEqual(self.check(model="bad\nmodel").model, "")             # a model name that is not plain is dropped


if __name__ == "__main__":
    unittest.main()
