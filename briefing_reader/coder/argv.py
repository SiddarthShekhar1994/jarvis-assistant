"""A coding job's own Claude Code command line, environment and start-up check (PLAN-coder section 1; the spike on
Claude Code 2.1.325 in C:\\Jarvis-move\\work\\coder\\spike\\SPIKE.md).

Ask's command lines (ask.cli.build_argv, build_research_argv, build_fetch_argv, build_agent_argv) and its
FORBIDDEN_FLAGS are not touched: the coder has its own builder and its own forbidden list (Ask's, less ``--agents``,
which the coder needs for its two subagents, plus every flag value that would loosen permissions).

    build_coder_argv(exe, *, model, mcp_config_file, agents, max_turns, prompt_file, settings_file, effort="")
    coder_env(environ)          ask.cli.clean_env + no telemetry + an MCP tool timeout longer than a card's wait
    agents_json(sub_model)      the job's two subagents: ``coder`` (changes code) and ``checker`` (tests, reviews)
    check_coder_init(event, folder) -> CoderInit     or GuardTrip: the job is ended before its first turn
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..ask import cli
from ..ask.stream import GuardTrip

ASSETS = Path(__file__).resolve().parent / "assets"
PROMPT_FILE = ASSETS / "coder_prompt.md"
SETTINGS_FILE = ASSETS / "coder_settings.json"

SERVER = cli.AGENT_SERVER                      # "jarvis": the job's one MCP server, Jarvis's own endpoint
APPROVE_TOOL = f"mcp__{SERVER}__approve"
TOOLS = "Read,Glob,Grep,Edit,Write,Bash,Agent"   # nothing that reaches the web, no PowerShell, no notebooks
PRE_ALLOWED = "Read,Glob,Grep"                 # inside the folder (--restricted); secret files denied by settings
INIT_TOOLS = frozenset({"Task", "Read", "Glob", "Grep", "Edit", "Write", "Bash"})   # the init event names Agent "Task"
BUILTIN_AGENTS = frozenset({"claude", "Explore", "general-purpose", "Plan", "statusline-setup"})  # denied by settings
OWN_AGENTS = ("coder", "checker")
PERMISSION_MODE = "manual"                     # the init event reports it as "default"
INIT_PERMISSION_MODE = "default"
MODELS = ("opus", "sonnet", "haiku")
DEFAULT_MODEL, DEFAULT_SUB_MODEL = "opus", "sonnet"   # the owner's pick: Opus leads, Sonnet codes and checks
DEFAULT_MAX_TURNS = 40
CARD_WAIT_S = 600                              # a card waits 10 minutes, then it is a Deny
MCP_TOOL_TIMEOUT_MS = str((CARD_WAIT_S + 120) * 1000)

CODER_FORBIDDEN = tuple(flag for flag in cli.FORBIDDEN_FLAGS if flag != "--agents") + (
    "--fallback-model", "--worktree", "-w", "--tmux", "--append-system-prompt", "--system-prompt",
    "--system-prompt-file", "--allow-dangerously-skip-permissions", "--dangerously-skip-permissions")
_LOOSE_VALUES = frozenset({"bypassPermissions", "acceptEdits", "auto", "dontAsk", "plan"})
_SUB_TOOLS = {"coder": ["Read", "Glob", "Grep", "Edit", "Write", "Bash"], "checker": ["Read", "Glob", "Grep", "Bash"]}
_SUB_PROMPTS = {
    "coder": ("You make the code change the lead gives you, inside the project folder, and then say in a few lines "
              "what you changed. Use Bash only for the project's test command, exactly as the lead gives it. Secret "
              "files are off limits. If a step is refused, don't try it another way."),
    "checker": ("You run the project's test command exactly as the lead gives it and review the change. You never "
                "edit files. Report: how many tests ran, how many passed, and anything wrong with the change."),
}
_SUB_DESCRIPTIONS = {"coder": "Makes the code changes the lead asks for.",
                     "checker": "Runs the project's tests and reviews the change; never edits."}


@dataclass(frozen=True)
class CoderInit:
    model: str
    version: str
    agents: tuple[str, ...]


def agents_json(sub_model: str = DEFAULT_SUB_MODEL) -> str:
    if sub_model not in MODELS:
        raise ValueError("not a model")
    return cli.compact_json({name: {"description": _SUB_DESCRIPTIONS[name], "prompt": _SUB_PROMPTS[name],
                                    "tools": _SUB_TOOLS[name], "model": sub_model} for name in OWN_AGENTS})


def build_coder_argv(exe: Path | str, *, model: str, mcp_config_file: Path | str, agents: str,
                     max_turns: int = DEFAULT_MAX_TURNS, prompt_file: Path = PROMPT_FILE,
                     settings_file: Path = SETTINGS_FILE, effort: str = "") -> list[str]:
    """The job's exact command line. The task goes to stdin (stream-json), never into argv; the endpoint's token sits
    in ``mcp_config_file`` (the job's own folder), never on the command line."""
    if model not in MODELS:
        raise ValueError("not a model name")
    if effort and effort not in cli.AGENT_EFFORTS:
        raise ValueError("not an effort level")
    turns = int(max_turns)
    if not 1 <= turns <= 500:
        raise ValueError("turn cap out of range")
    config_file = str(mcp_config_file)
    if not config_file.endswith(".json") or config_file.lstrip().startswith("{"):   # never inline: it holds the token
        raise ValueError("not an MCP config file")
    try:
        parsed = json.loads(agents)
    except ValueError as exc:
        raise ValueError("agents is not JSON") from exc
    if not isinstance(parsed, dict) or tuple(sorted(parsed)) != tuple(sorted(OWN_AGENTS)):
        raise ValueError("agents must be the job's own two")
    argv = [str(exe), "-p", "--output-format", "stream-json", "--verbose", cli.INPUT_FORMAT_FLAG, "stream-json",
            "--model", model]
    if effort:
        argv += ["--effort", effort]
    argv += ["--append-system-prompt-file", str(prompt_file), "--tools", TOOLS, "--allowedTools", PRE_ALLOWED,
             "--mcp-config", config_file, "--strict-mcp-config", "--setting-sources", "", "--settings",
             str(settings_file), "--disable-slash-commands", "--permission-mode", PERMISSION_MODE,
             "--permission-prompts", "host", "--permission-prompt-tool", APPROVE_TOOL, "--agents", agents,
             "--max-turns", str(turns), "--no-session-persistence", "--restricted"]
    check_coder_argv(argv)
    return argv


def check_coder_argv(argv: list[str]) -> None:
    """ValueError when ``argv`` holds a forbidden flag or a value that loosens permissions (whatever changes above)."""
    if set(argv) & set(CODER_FORBIDDEN):
        raise ValueError("a forbidden flag")
    if set(argv) & _LOOSE_VALUES:
        raise ValueError("a permission mode that skips Jarvis")
    for flag, wanted in (("--permission-mode", PERMISSION_MODE), ("--permission-prompts", "host"),
                         ("--permission-prompt-tool", APPROVE_TOOL), ("--allowedTools", PRE_ALLOWED),
                         ("--tools", TOOLS), ("--setting-sources", "")):
        if argv.count(flag) != 1 or argv[argv.index(flag) + 1] != wanted:
            raise ValueError(f"{flag} is not the coder's")
    for flag in ("--restricted", "--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands"):
        if flag not in argv:
            raise ValueError(f"{flag} is missing")


def coder_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The job's environment (and so its test runs'): Ask's allowlist (no API key, token or Jarvis .env value), no
    telemetry or error reports, and an MCP tool timeout longer than a card's wait."""
    return {**cli.clean_env(environ), **cli.PRIVATE_RUN_ENV, "MCP_TOOL_TIMEOUT": MCP_TOOL_TIMEOUT_MS}


def _plain(value: Any, cap: int = 60) -> str:
    text = str(value or "")
    return text[:cap] if re.fullmatch(r"[A-Za-z0-9._\-\[\] ]*", text) else ""


def check_coder_init(event: Mapping[str, Any], folder: Path | str) -> CoderInit:
    """The init event as a job requires it, else GuardTrip(reason) and the job ends before its first turn: no API key;
    exactly the coder's tools; no skills; Jarvis's one MCP server, connected; the permission mode that asks Jarvis;
    the job's folder as cwd; its own two subagents and no agent from the repo."""
    if event.get("type") != "system" or event.get("subtype") != "init":
        raise GuardTrip("not_init")
    if event.get("apiKeySource") != "none":
        raise GuardTrip("api_key_source")
    tools = event.get("tools")
    if not isinstance(tools, list) or not all(isinstance(tool, str) for tool in tools) or set(tools) != INIT_TOOLS:
        raise GuardTrip("tools")
    if event.get("skills") not in ([], None):
        raise GuardTrip("skills")
    servers = event.get("mcp_servers")
    if not isinstance(servers, list) or len(servers) != 1 or not isinstance(servers[0], Mapping):
        raise GuardTrip("mcp_servers")
    if servers[0].get("name") != SERVER or servers[0].get("status") != "connected":
        raise GuardTrip("server_not_connected")
    if event.get("permissionMode") != INIT_PERMISSION_MODE:
        raise GuardTrip("permission_mode")
    cwd = str(event.get("cwd") or "")
    if not cwd or os.path.normcase(os.path.realpath(cwd)) != os.path.normcase(os.path.realpath(str(folder))):
        raise GuardTrip("cwd")
    agents = event.get("agents")
    if not isinstance(agents, list) or not all(isinstance(agent, str) for agent in agents):
        raise GuardTrip("agents")
    if not set(OWN_AGENTS) <= set(agents) or not set(agents) <= set(OWN_AGENTS) | BUILTIN_AGENTS:
        raise GuardTrip("agents")
    return CoderInit(model=_plain(event.get("model")), version=_plain(event.get("claude_code_version"), 20),
                     agents=tuple(agents))
