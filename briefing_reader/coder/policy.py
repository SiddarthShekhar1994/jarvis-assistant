"""What a coding job may do without the owner (PLAN-coder section 3): Jarvis's own rules, never Claude's word.

Claude Code allows Read, Glob and Grep itself (``--allowedTools``; ``--restricted`` keeps them inside the folder and
the deny rules of ``coder_settings.json`` keep secret files out of all three). Every other step comes to Jarvis's
``approve`` tool, which asks ``decide``:

    decide(tool, given, job) -> Decision
        ALLOW   no card: an Edit / Write of a plain file inside the folder; the project's own test command (while the
                files that define it are unchanged); a subagent of the job's own; Claude Code's own to-do list.
        ASK     the amber card: any other command (installs, network, git push, deleting, outside paths), writes to
                git / settings / tool-config files, an edit that resolves outside the folder, anything unknown.
        REFUSE  no card, no way: a secret file, Jarvis's own data, the owner's Claude settings, AppData, Windows,
                Program Files, the installed Jarvis; web tools; another MCP server's tools.

    folder_problem(folder, environ, jarvis_dirs) -> ""      or the reason code a folder can't be a job's folder
    find_test_command(folder) -> TestCommand | None         the project's own test command and the files defining it
    fingerprint(folder, files) -> str                       their hash now (a changed hash makes the next test a card)

Pure but for reading the folder (``os.path.realpath``, a few small files). Nothing is logged here: the caller logs a
decision's ``kind`` (a fixed word), never a path or a command.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shlex
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any

ALLOW, ASK, REFUSE = "allow", "ask", "refuse"

# Why (Decision.kind: fixed words, the only thing a log may hold).
K_EDIT, K_TEST, K_AGENT, K_TODO = "edit_inside", "test", "subagent", "todo"
K_SECRET, K_REFUSED_PLACE, K_WEB, K_OTHER_MCP = "secret", "refused_place", "web", "other_mcp"
K_OUTSIDE, K_PROTECTED, K_INSTALL, K_NETWORK, K_PUSH, K_DELETE, K_COMMAND, K_UNKNOWN = (
    "outside", "protected", "install", "network", "push", "delete", "command", "unknown")

# The job's own subagents (argv.agents_json); the built-in ones are denied by coder_settings.json.
OWN_AGENTS = frozenset({"coder", "checker"})
EDIT_TOOLS = frozenset({"Edit", "Write", "MultiEdit"})
LOOK_TOOLS = frozenset({"Read", "Glob", "Grep"})
TODO_TOOLS = frozenset({"TodoWrite", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet"})
WEB_TOOLS = frozenset({"WebFetch", "WebSearch"})

# Secret files: the same names as coder_settings.json's deny rules (fnmatch on the file name, case-insensitive).
SECRET_NAMES = (".env", ".env.*", "*.env", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", "id_ecdsa*",
                "credentials", "credentials.*", "*credentials*.json", "secrets.*", "*secret*.json", "*.secret", "*token*.json",
                ".npmrc", ".pypirc", ".netrc", ".git-credentials", "google_client_secret*.json", "accounts.json")
# Inside the folder but never written without a card: git's own folder, Claude Code's settings and instructions,
# MCP servers, the editor's settings.
PROTECTED_PARTS = frozenset({".git", ".claude", ".husky", ".githooks"})
PROTECTED_FILES = frozenset({".mcp.json", "claude.md", "claude.local.md", "agents.md", ".gitattributes"})
PROTECTED_PATHS = (".vscode/settings.json", ".vscode/tasks.json", ".vscode/launch.json")

# Test commands: what a project defines -> the command Claude runs, and the files that define it.
TEST_DEFINING = ("package.json", "pyproject.toml", "setup.cfg", "setup.py", "tox.ini", "pytest.ini", "conftest.py",
                 "noxfile.py", "Makefile", "go.mod", "Cargo.toml", "jest.config.js", "jest.config.ts",
                 "jest.config.mjs", "jest.config.cjs", "vitest.config.ts", "vitest.config.js", "vitest.config.mjs",
                 "vite.config.ts", "vite.config.js", "babel.config.js", ".babelrc", "tsconfig.json", ".npmrc")
NPM_NO_TEST = "no test specified"
# What Claude adds to a test command that changes nothing it runs (seen in the spike): "2>&1" and "| tail -50".
_SAFE_SUFFIX_RE = re.compile(r"(?:\s+2>&1)?(?:\s*\|\s*(?:tail|head)(?:\s+-n)?\s+-?\d{1,4})?\s*$")
# A test argument Jarvis lets through: a relative path, a test name, a plain flag. Nothing a shell would act on.
_TEST_ARG_RE = re.compile(r"(?:--|-{1,2}[A-Za-z][\w-]*(?:=[\w./:,-]+)?|[\w][\w./:,\[\]-]*)")
_SHELL_META = set(";&|<>`$()\n\r*?~!{}\\'\"%^")

_INSTALL_RE = re.compile(
    r"\b(?:npm\s+(?:i|install|add|ci|update|uninstall)|npx|pnpm\s+(?:i|install|add|update|dlx)|yarn\s+(?:add|install|up)|"
    r"bun\s+(?:add|install|x)|bunx|pip3?\s+install|python\d*(?:\.\d+)?\s+-m\s+pip|py\s+-m\s+pip|uv\s+(?:add|pip|sync)|"
    r"poetry\s+(?:add|install)|pipx|conda\s+install|cargo\s+(?:add|install)|go\s+(?:get|install)|gem\s+install|"
    r"choco|winget|scoop|apt(?:-get)?|brew|dotnet\s+(?:add|tool))\b", re.IGNORECASE)
_PUSH_RE = re.compile(r"\bgit\b[^\n]*\bpush\b", re.IGNORECASE)
_NETWORK_RE = re.compile(
    r"\b(?:curl|wget|invoke-webrequest|invoke-restmethod|iwr|irm|ssh|scp|sftp|ftp|nc|ncat|telnet|rsync|"
    r"git\s+(?:fetch|pull|clone|remote|submodule|ls-remote)|gh|http|https?://)\b", re.IGNORECASE)
_DELETE_RE = re.compile(
    r"(?:^|[\s;&|])(?:rm|rmdir|del|erase|rd|unlink|shred|remove-item|ri)\b|\bgit\s+(?:rm|clean|reset|checkout\s+--|"
    r"restore|stash)\b", re.IGNORECASE)


@dataclass(frozen=True)
class TestCommand:
    command: str                       # what Claude runs ("npm test")
    also: tuple[str, ...] = ()         # the same run in other words ("npm run test")
    files: tuple[str, ...] = ()        # the folder's files that define it (relative)

    def __repr__(self) -> str:
        return f"TestCommand({len(self.files)} files)"


@dataclass
class JobRules:
    """What decide needs to know about one job."""
    folder: Path                       # the job's folder, resolved
    refused: tuple[Path, ...] = ()     # refused_places(...): never touched, never asked
    test: TestCommand | None = None
    test_hash: str = ""                # fingerprint at the start
    environ: Mapping[str, str] = field(default_factory=dict)

    def __repr__(self) -> str:
        return "JobRules()"


@dataclass(frozen=True)
class Decision:
    verdict: str                       # ALLOW / ASK / REFUSE
    kind: str                          # K_*: fixed words
    what: str = ""                     # the card's plain words ("Install a package")
    detail: str = field(default="", repr=False)    # the exact command or path, for the card's mono box
    changes: str = field(default="", repr=False)   # what it would change, in plain words
    path: str = field(default="", repr=False)      # an allowed edit's resolved path (for the job's file list)

    @property
    def allowed(self) -> bool:
        return self.verdict == ALLOW


# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------

def _real(path: Path | str) -> Path:
    """``path`` resolved the way Windows opens it: junctions, symlinks, ``..`` and 8.3 names followed."""
    return Path(os.path.realpath(os.path.abspath(str(path))))


def _norm(path: Path) -> str:
    return os.path.normcase(str(path)).rstrip("\\/")


def inside(path: Path, folder: Path) -> bool:
    """``path`` (resolved) is ``folder`` (resolved) or under it."""
    p, f = _norm(path), _norm(folder)
    return p == f or p.startswith(f + os.sep)


def resolve_in(given: Any, folder: Path) -> Path | None:
    """A tool's path argument resolved against the job's folder (relative ones from it), or None when it is not a
    plain path (empty, too long, a device or UNC name, an embedded NUL)."""
    text = str(given or "").strip()
    if not text or len(text) > 1024 or "\x00" in text:
        return None
    if text.startswith(("\\\\", "//")):          # UNC, \\?\ and \\.\ device paths: never
        return None
    after_drive = text[len(PureWindowsPath(text).drive):]
    if ":" in after_drive:                       # an NTFS stream ("x::$DATA", "x:hidden"): not a plain path
        return None
    if any(part not in (".", "..") and part != part.rstrip(" .") for part in re.split(r"[\\/]+", after_drive) if part):
        return None                              # "name." / "name ": Windows drops the end and opens another name
    raw = Path(text)
    if not raw.is_absolute():
        if PureWindowsPath(text).drive or text.startswith(("\\", "/")):
            return None                          # "C:foo" or a rooted path with no drive: not plain
        raw = folder / raw
    try:
        return _real(raw)
    except (OSError, ValueError):
        return None


def is_secret(name: str) -> bool:
    # Windows opens ".env::$DATA" (a stream) and ".env. " (trailing dots and spaces dropped) as ".env": test that name
    lowered = name.split(":", 1)[0].rstrip(" .").casefold() or name.casefold()
    return any(fnmatch.fnmatchcase(lowered, pattern.casefold()) for pattern in SECRET_NAMES)


def is_protected(path: Path, folder: Path) -> bool:
    """``path`` (resolved, inside ``folder``) is under .git or .claude, or is one of the tool-config files."""
    if not inside(path, folder):
        return False
    relative = str(path)[len(str(folder).rstrip("\\/")):].lstrip("\\/")
    parts = [part.casefold() for part in re.split(r"[\\/]+", relative) if part]
    if not parts:
        return False
    if any(part in PROTECTED_PARTS for part in parts):
        return True
    if parts[-1] in PROTECTED_FILES:
        return True
    return "/".join(parts) in PROTECTED_PATHS


def refused_places(environ: Mapping[str, str], jarvis_dirs: Iterable[Path | str] = ()) -> tuple[Path, ...]:
    """Where a job never goes and its folder may never be: Jarvis's own folders (its data and the installed app),
    the owner's Claude settings, AppData, Windows, Program Files and ProgramData."""
    places: list[Path] = []
    for name in ("LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "SYSTEMROOT", "WINDIR", "PROGRAMFILES", "PROGRAMFILES(X86)",
                 "PROGRAMW6432", "ALLUSERSPROFILE"):
        value = (environ.get(name) or "").strip()
        if value:
            places.append(_real(value))
    profile = (environ.get("USERPROFILE") or "").strip()
    if profile:
        for leaf in (".claude", ".ssh", ".aws", ".azure", ".config", ".gnupg", ".docker", ".kube", "AppData"):
            places.append(_real(Path(profile) / leaf))
    places.extend(_real(path) for path in jarvis_dirs if str(path).strip())
    unique: dict[str, Path] = {}
    for place in places:
        unique.setdefault(_norm(place), place)
    return tuple(unique.values())


def folder_problem(folder: Path | str, environ: Mapping[str, str], jarvis_dirs: Iterable[Path | str] = ()) -> str:
    """"" when ``folder`` can be a job's folder, else why not (a fixed word): "missing", "drive_root", "profile_root",
    "refused" (it is or is under a refused place) or "holds_refused" (a refused place is inside it)."""
    try:
        real = _real(folder)
    except (OSError, ValueError):
        return "missing"
    if not real.is_dir():
        return "missing"
    if real.parent == real or len(real.parts) <= 1:
        return "drive_root"
    profile = (environ.get("USERPROFILE") or "").strip()
    if profile and _norm(real) == _norm(_real(profile)):
        return "profile_root"
    if profile and _norm(real) == _norm(_real(Path(profile).parent)):
        return "profile_root"            # C:\Users
    for place in refused_places(environ, jarvis_dirs):
        if inside(real, place):
            return "refused"
        if inside(place, real):
            return "holds_refused"
    return ""


# --------------------------------------------------------------------------
# The project's own test command
# --------------------------------------------------------------------------

def _read_small(path: Path, cap: int = 512 * 1024) -> str:
    try:
        if path.is_file() and path.stat().st_size <= cap:
            return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        pass
    return ""


def find_test_command(folder: Path) -> TestCommand | None:
    """The project's own test command, from what it defines: package.json's "test" script (npm, or pnpm / yarn / bun
    by their lock file), pytest (pytest.ini, a [tool.pytest...] table, conftest.py, a [tool:pytest] section),
    unittest (test_*.py at the top or in tests/), go.mod, Cargo.toml. None when there is none."""
    present = tuple(name for name in TEST_DEFINING if (folder / name).is_file())
    package = _read_small(folder / "package.json")
    if package:
        try:
            scripts = json.loads(package).get("scripts") or {}
        except (ValueError, AttributeError):
            scripts = {}
        test = scripts.get("test") if isinstance(scripts, dict) else None
        if isinstance(test, str) and test.strip() and NPM_NO_TEST not in test:
            if (folder / "pnpm-lock.yaml").is_file():
                return TestCommand("pnpm test", ("pnpm run test",), present)
            if (folder / "yarn.lock").is_file():
                return TestCommand("yarn test", ("yarn run test",), present)
            if (folder / "bun.lockb").is_file() or (folder / "bun.lock").is_file():
                return TestCommand("bun run test", ("bun test",), present)
            return TestCommand("npm test", ("npm run test", "npm run-script test", "npm t"), present)
    pyproject = _read_small(folder / "pyproject.toml")
    setup_cfg = _read_small(folder / "setup.cfg")
    if ((folder / "pytest.ini").is_file() or (folder / "conftest.py").is_file() or "[tool.pytest" in pyproject
            or "[tool:pytest]" in setup_cfg):
        return TestCommand("python -m pytest", ("pytest", "py -m pytest", "python3 -m pytest"), present)
    tests_dir = folder / "tests"
    if any(folder.glob("test_*.py")) or (tests_dir.is_dir() and any(tests_dir.glob("test_*.py"))):
        return TestCommand("python -m unittest", ("py -m unittest", "python3 -m unittest", "python -m unittest discover",
                                                  "python -m unittest discover -s tests"), present)
    if (folder / "go.mod").is_file():
        return TestCommand("go test ./...", ("go test",), present)
    if (folder / "Cargo.toml").is_file():
        return TestCommand("cargo test", (), present)
    return None


def fingerprint(folder: Path, files: Sequence[str]) -> str:
    """One hash of the test-defining files as they are now (a missing file counts as missing)."""
    digest = hashlib.sha256()
    for name in sorted(files):
        digest.update(name.encode("utf-8") + b"\0")
        try:
            digest.update(hashlib.sha256((folder / name).read_bytes()).digest())
        except OSError:
            digest.update(b"missing")
    return digest.hexdigest()


def is_test_run(command: str, test: TestCommand | None) -> bool:
    """``command`` runs exactly the project's test command: one of its forms, then only plain arguments (no shell
    character at all), with at most Claude's own "2>&1" and "| tail -N" at the end."""
    if test is None:
        return False
    raw = str(command or "")
    if any(ord(char) < 32 or ord(char) == 127 for char in raw):
        return False      # a newline (or any control character) separates commands in a shell: checked BEFORE the
        #                   whitespace is folded below, which would turn "npm test<newline>git push" into plain words
    text = " ".join(raw.split())
    match = _SAFE_SUFFIX_RE.search(text)
    core = text[:match.start()] if match else text
    if not core or any(char in _SHELL_META for char in core):
        return False
    for form in (test.command, *test.also):
        if core == form:
            return True
        if core.startswith(form + " "):
            rest = core[len(form) + 1:]
            try:
                parts = shlex.split(rest, posix=True)
            except ValueError:
                return False
            if parts and all(_TEST_ARG_RE.fullmatch(part) and ".." not in part and ":" not in part.split("=")[-1][:2]
                             for part in parts):
                return True
    return False


# --------------------------------------------------------------------------
# The decision
# --------------------------------------------------------------------------

def _command_forms(command: str) -> str:
    """``command`` lower-case with forward slashes as backslashes and Git Bash drive paths (/c/...) as c:\\..."""
    text = os.path.normcase(command.replace("/", "\\"))
    return re.sub(r"(?<![\w:])\\([a-z])\\", lambda m: m.group(1) + ":\\", text)


def _mentions_refused(command: str, rules: JobRules) -> bool:
    forms = _command_forms(command)
    for place in rules.refused:
        if _norm(place) and _norm(place) in forms:
            return True
    words = ("appdata", "localappdata", "\\.claude", "\\.ssh", "\\.aws", "programdata", ":\\windows",
             "program files", ".git-credentials", "credential.helper", "credential-manager")
    return any(word in forms for word in words)


def _mentions_secret(command: str) -> bool:
    for token in re.split(r"[\s\"'=<>|;&()]+", command):
        name = token.replace("\\", "/").rsplit("/", 1)[-1]
        if name and is_secret(name):
            return True
    return False


def _paths_in(command: str) -> list[str]:
    found = re.findall(r"(?:[A-Za-z]:[\\/][^\s\"'|;&<>]*|(?<![\w.])/(?:[a-z]/)?[^\s\"'|;&<>]+|\.\.[\\/][^\s\"'|;&<>]*)",
                       command)
    return found


def _command_decision(command: str, rules: JobRules) -> Decision:
    text = str(command or "").strip()
    shown = text[:600]
    if not text:
        return Decision(ASK, K_COMMAND, "Run a command", shown, "Unknown.")
    if _mentions_refused(text, rules):
        return Decision(REFUSE, K_REFUSED_PLACE, "Use Jarvis's or Windows's own folders", shown)
    if _mentions_secret(text):
        return Decision(REFUSE, K_SECRET, "Read or change a secret file", shown)
    if is_test_run(text, rules.test):
        if rules.test and rules.test_hash and fingerprint(rules.folder, rules.test.files) != rules.test_hash:
            return Decision(ASK, K_COMMAND, "Run the tests (their set-up was changed)", shown,
                            "Runs the project's tests with the set-up this job changed.")
        return Decision(ALLOW, K_TEST, "Run the tests", shown)
    if _PUSH_RE.search(text):
        return Decision(ASK, K_PUSH, "Push to GitHub", shown,
                        "Sends the code off this PC. Jarvis only pushes through \"Open a PR\": deny this.")
    if _INSTALL_RE.search(text):
        return Decision(ASK, K_INSTALL, "Install a package", shown,
                        "Downloads code from the internet and may change package files. Undo puts the files back "
                        "but not node_modules or other ignored folders.")
    if _NETWORK_RE.search(text):
        return Decision(ASK, K_NETWORK, "Use the internet", shown, "Reaches a server outside this PC.")
    if _DELETE_RE.search(text):
        return Decision(ASK, K_DELETE, "Delete files", shown, "Removes files. Undo brings back tracked ones.")
    for raw in _paths_in(text):
        cleaned = raw.rstrip(".,")
        candidate = cleaned
        if re.match(r"^/[a-z]/", cleaned):           # Git Bash: /c/Users/... -> C:/Users/...
            candidate = cleaned[1].upper() + ":" + cleaned[2:]
        resolved = resolve_in(candidate, rules.folder) if not cleaned.startswith("/") or candidate != cleaned \
            else None
        if resolved is None or not inside(resolved, rules.folder):
            return Decision(ASK, K_OUTSIDE, "Work outside the project folder", shown,
                            "Touches something outside the project folder.")
    return Decision(ASK, K_COMMAND, "Run a command", shown, "Runs a command in the project folder.")


def _edit_decision(given: Mapping[str, Any], rules: JobRules, tool: str) -> Decision:
    raw = given.get("file_path") or given.get("notebook_path") or given.get("path")
    path = resolve_in(raw, rules.folder)
    shown = str(raw or "")[:400]
    if path is None:
        return Decision(ASK, K_UNKNOWN, "Change a file", shown, "Jarvis can't tell which file.")
    if is_secret(path.name):
        return Decision(REFUSE, K_SECRET, "Change a secret file", shown)
    for place in rules.refused:
        if inside(path, place):
            return Decision(REFUSE, K_REFUSED_PLACE, "Change a file in Jarvis's or Windows's own folders", shown)
    if not inside(path, rules.folder):
        return Decision(ASK, K_OUTSIDE, "Change a file outside the project", shown,
                        "Writes outside the project folder. Undo can't put it back.")
    if is_protected(path, rules.folder):
        return Decision(ASK, K_PROTECTED, "Change git or tool settings", shown,
                        "Changes how git, Claude Code or the editor behaves in this project.")
    return Decision(ALLOW, K_EDIT, "Change a file", shown, path=str(path))


def _look_decision(given: Mapping[str, Any], rules: JobRules) -> Decision:
    raw = given.get("file_path") or given.get("path") or "."
    path = resolve_in(raw, rules.folder)
    shown = str(raw)[:400]
    if path is None:
        return Decision(ASK, K_UNKNOWN, "Read a file", shown, "Jarvis can't tell which file.")
    if is_secret(path.name):
        return Decision(REFUSE, K_SECRET, "Read a secret file", shown)
    for place in rules.refused:
        if inside(path, place):
            return Decision(REFUSE, K_REFUSED_PLACE, "Read Jarvis's or Windows's own folders", shown)
    if not inside(path, rules.folder):
        return Decision(ASK, K_OUTSIDE, "Read outside the project", shown, "Reads a file outside the project folder.")
    return Decision(ALLOW, K_EDIT, "Read a file", shown)


def decide(tool: Any, given: Any, rules: JobRules) -> Decision:
    """What Jarvis answers Claude Code's permission prompt for ``tool`` with ``given`` (its input)."""
    name = str(tool or "")
    given = given if isinstance(given, Mapping) else {}
    if name in EDIT_TOOLS or name == "NotebookEdit":
        return _edit_decision(given, rules, name)
    if name == "Bash":
        return _command_decision(str(given.get("command") or ""), rules)
    if name in LOOK_TOOLS:
        return _look_decision(given, rules)
    if name in ("Agent", "Task"):
        kind = str(given.get("subagent_type") or "")
        if kind in OWN_AGENTS:
            return Decision(ALLOW, K_AGENT, "Start a helper")
        return Decision(REFUSE, K_AGENT, "Start another kind of helper", kind[:80])
    if name in TODO_TOOLS:
        return Decision(ALLOW, K_TODO, "Keep a to-do list")
    if name in WEB_TOOLS:
        return Decision(REFUSE, K_WEB, "Use the web", str(given.get("url") or given.get("query") or "")[:300])
    if name.startswith("mcp__"):
        return Decision(REFUSE, K_OTHER_MCP, "Use another tool server", name[:120])
    if name == "PowerShell":
        return Decision(REFUSE, K_COMMAND, "Run PowerShell", str(given.get("command") or "")[:600])
    return Decision(ASK, K_UNKNOWN, f"Use {name[:40] or 'a tool'}", json.dumps(given, default=str)[:600],
                    "A step Jarvis doesn't know.")
