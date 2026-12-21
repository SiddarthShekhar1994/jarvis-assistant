"""A PC job's own Claude Code command line, environment and start-up check (PLAN-full-access section 1; the spike on Claude Code
2.1.340 in C:\\Jarvis-move\\work\\pc-settings\\spike\\SPIKE.md). The coder's builder and Ask's are not touched.

    build_pc_argv(exe, *, mcp_config_file, model="sonnet", own_tools=(), max_turns=20)
    check_pc_argv(argv)         ValueError when a flag is forbidden, a permission value is looser, or anything is not the job's own
    pc_env(environ)             ask.cli.clean_env + no telemetry + an MCP tool timeout longer than a card's wait + the two
                                switches the spike found (PowerShell on, background tasks off)
    check_pc_init(event, folder, own_tools) -> PcInit      or GuardTrip: the job is ended before its first turn

The only command tool is PowerShell, and ``--permission-prompt-tool`` sends every call of it to Jarvis (``permissions.ask`` in
pc_settings.json is what makes Claude Code ask at all: without it some calls ran by themselves). ``own_tools`` are Jarvis's own
tools (``mcp__jarvis__<word>``: the look tool, which only reads, and the recycle tool, whose owner's card Jarvis makes itself inside
the call): pre-allowed, never PowerShell and never the approve tool itself.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..ask import cli
from ..ask.stream import GuardTrip
from ..coder import argv as coder_argv

ASSETS = Path(__file__).resolve().parent / "assets"
PROMPT_FILE = ASSETS / "pc_prompt.md"
SETTINGS_FILE = ASSETS / "pc_settings.json"

SERVER = coder_argv.SERVER
APPROVE_TOOL = coder_argv.APPROVE_TOOL
TOOL = "PowerShell"
TOOLS = TOOL                                   # --tools: no Bash, Edit, Write, Read, Agent, web or notebooks
MODELS = coder_argv.MODELS
DEFAULT_MODEL = "sonnet"
DEFAULT_MAX_TURNS = 20
PERMISSION_MODE = coder_argv.PERMISSION_MODE
INIT_PERMISSION_MODE = coder_argv.INIT_PERMISSION_MODE
BUILTIN_AGENTS = coder_argv.BUILTIN_AGENTS     # denied by pc_settings.json
CARD_WAIT_S = coder_argv.CARD_WAIT_S
MCP_TOOL_TIMEOUT_MS = coder_argv.MCP_TOOL_TIMEOUT_MS
POWERSHELL_SWITCH = ("CLAUDE_CODE_USE_POWERSHELL_TOOL", "1")        # without it the job starts with no PowerShell tool
NO_BACKGROUND_SWITCH = ("CLAUDE_CODE_DISABLE_BACKGROUND_TASKS", "1")  # a background command kept claude.exe from exiting

PC_FORBIDDEN = coder_argv.CODER_FORBIDDEN + ("--agents", "--allowed-tools", "--disallowed-tools", "--disallowedTools")
_PINNED = ("--permission-mode", "--permission-prompts", "--permission-prompt-tool", "--tools", "--setting-sources", "--settings",
           "--append-system-prompt-file", "--mcp-config", "--allowedTools", "--restricted", "--strict-mcp-config",
           "--no-session-persistence", "--disable-slash-commands")
_NEVER_PREFIXES = ("--permission", "--allow", "--dangerously")     # only the job's own flags (_PINNED) may start so
_OWN_TOOL = re.compile(rf"{re.escape(cli.AGENT_TOOL_PREFIX)}[a-z][a-z0-9_]{{0,63}}")
_APPROVE_NAME = f"{cli.AGENT_TOOL_PREFIX}approve"


@dataclass(frozen=True)
class PcInit:
    model: str
    version: str


def own_tool_names(own_tools: Iterable[str]) -> tuple[str, ...]:
    """The job's own tools, each ``mcp__jarvis__<word>``; never the approve tool, never a repeat (else ValueError)."""
    names = tuple(own_tools)
    for name in names:
        if not isinstance(name, str) or not _OWN_TOOL.fullmatch(name) or name == _APPROVE_NAME:
            raise ValueError("not one of Jarvis's own tools")
    if len(set(names)) != len(names):
        raise ValueError("a tool listed twice")
    return names


def build_pc_argv(exe: Path | str, *, mcp_config_file: Path | str, model: str = DEFAULT_MODEL, own_tools: Iterable[str] = (),
                  max_turns: int = DEFAULT_MAX_TURNS) -> list[str]:
    """The job's exact command line. The owner's words go to stdin (stream-json), never into argv; the endpoint's token sits
    in ``mcp_config_file`` (the job's own folder), never on the command line."""
    if model not in MODELS:
        raise ValueError("not a model name")
    turns = int(max_turns)
    if not 1 <= turns <= 500:
        raise ValueError("turn cap out of range")
    config_file = str(mcp_config_file)
    if not config_file.endswith(".json") or config_file.lstrip().startswith("{"):   # never inline: it holds the token
        raise ValueError("not an MCP config file")
    own = own_tool_names(own_tools)
    argv = [str(exe), "-p", "--output-format", "stream-json", "--verbose", cli.INPUT_FORMAT_FLAG, "stream-json",
            "--model", model, "--append-system-prompt-file", str(PROMPT_FILE), "--tools", TOOLS]
    if own:
        argv += ["--allowedTools", ",".join(own)]
    argv += ["--mcp-config", config_file, "--strict-mcp-config", "--setting-sources", "", "--settings", str(SETTINGS_FILE),
             "--disable-slash-commands", "--permission-mode", PERMISSION_MODE, "--permission-prompts", "host",
             "--permission-prompt-tool", APPROVE_TOOL, "--max-turns", str(turns), "--no-session-persistence", "--restricted"]
    check_pc_argv(argv)
    return argv


def check_pc_argv(argv: list[str]) -> None:
    """ValueError when ``argv`` holds a forbidden flag or a value that loosens permissions (whatever changes above)."""
    if not all(isinstance(token, str) for token in argv):
        raise ValueError("an argument that is not text")
    for token in argv:                            # no --flag=value form of a pinned or forbidden flag, no look-alike
        if token.partition("=")[0] in PC_FORBIDDEN + _PINNED and "=" in token:
            raise ValueError("a flag given as --flag=value")
        if token.lower().startswith(_NEVER_PREFIXES) and token not in _PINNED:
            raise ValueError("a permission flag that is not the job's")
    if set(argv) & set(PC_FORBIDDEN):
        raise ValueError("a forbidden flag")
    if set(argv) & coder_argv._LOOSE_VALUES:
        raise ValueError("a permission mode that skips Jarvis")
    for flag, wanted in (("--permission-mode", PERMISSION_MODE), ("--permission-prompts", "host"),
                         ("--permission-prompt-tool", APPROVE_TOOL), ("--tools", TOOLS), ("--setting-sources", ""),
                         ("--settings", str(SETTINGS_FILE)), ("--append-system-prompt-file", str(PROMPT_FILE))):
        if argv.count(flag) != 1 or _value(argv, flag) != wanted:
            raise ValueError(f"{flag} is not the PC job's")
    if argv.count("--mcp-config") != 1:
        raise ValueError("--mcp-config is not the PC job's")
    if argv.count("--allowedTools") > 1:
        raise ValueError("--allowedTools is not the PC job's")
    if "--allowedTools" in argv:                  # exactly Jarvis's own tools: never PowerShell, never approve
        value = _value(argv, "--allowedTools")
        if not value or not all(_OWN_TOOL.fullmatch(part) and part != _APPROVE_NAME for part in value.split(",")):
            raise ValueError("--allowedTools is not the PC job's")
    for flag in ("--restricted", "--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands"):
        if flag not in argv:
            raise ValueError(f"{flag} is missing")


def _value(argv: list[str], flag: str) -> str:
    """The word after ``flag``; a flag with nothing after it is a ValueError."""
    index = argv.index(flag) + 1
    if index >= len(argv):
        raise ValueError(f"{flag} has no value")
    return argv[index]


def pc_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The job's environment (and so its commands'): Ask's allowlist (no API key, token or Jarvis .env value), no telemetry or
    error reports, an MCP tool timeout longer than a card's wait, PowerShell on and background tasks off."""
    return {**cli.clean_env(environ), **cli.PRIVATE_RUN_ENV, "MCP_TOOL_TIMEOUT": MCP_TOOL_TIMEOUT_MS,
            POWERSHELL_SWITCH[0]: POWERSHELL_SWITCH[1], NO_BACKGROUND_SWITCH[0]: NO_BACKGROUND_SWITCH[1]}


def _plain(value: Any, cap: int = 60) -> str:
    text = str(value or "")
    return text[:cap] if re.fullmatch(r"[A-Za-z0-9._\-\[\] ]*", text) else ""


def check_pc_init(event: Mapping[str, Any], folder: Path | str, own_tools: Iterable[str] = ()) -> PcInit:
    """The init event as a PC job requires it, else GuardTrip(reason) and the job ends before its first turn: no API key;
    exactly PowerShell and the job's own tools (the init event never lists the approve tool); no skills; Jarvis's one MCP
    server, connected; the permission mode that asks Jarvis; the job's folder as cwd; no agent but Claude Code's built-in ones."""
    if event.get("type") != "system" or event.get("subtype") != "init":
        raise GuardTrip("not_init")
    if event.get("apiKeySource") != "none":
        raise GuardTrip("api_key_source")
    tools = event.get("tools")
    wanted = {TOOL, *own_tool_names(own_tools)}
    if not isinstance(tools, list) or not all(isinstance(tool, str) for tool in tools) or set(tools) != wanted \
            or len(tools) != len(wanted):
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
    if not isinstance(agents, list) or not all(isinstance(agent, str) for agent in agents) or not set(agents) <= BUILTIN_AGENTS:
        raise GuardTrip("agents")
    return PcInit(model=_plain(event.get("model")), version=_plain(event.get("claude_code_version"), 20))
