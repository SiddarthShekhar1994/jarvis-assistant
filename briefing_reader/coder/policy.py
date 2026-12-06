"""What a coding job may do without the owner (PLAN-coder section 3): Jarvis's own rules, never Claude's word.

Claude Code allows Read, Glob and Grep itself (``--allowedTools``; ``--restricted`` keeps them inside the folder and
the deny rules of ``coder_settings.json`` keep secret files out of all three). Every other step comes to Jarvis's
``approve`` tool, which asks ``decide``:

    decide(tool, given, job) -> Decision
        ALLOW   no card: an Edit / Write of a plain file inside the folder; the project's own test command (while the
                files that define it are unchanged); read-only and in-project commands (``is_safe_command``: git status /
                diff / log / show / branch listing, ls / dir / tree / cat / type, the project's own build / lint /
                format-check scripts, python / node running a file inside the folder, ruff / black / flake8 / mypy in
                their read-only forms); a subagent of the job's own; Claude Code's own to-do list. Also what the owner
                allowed "for this job" on a card (``JobRules.shapes``, ``installs_ok``): the same tool with the same
                command head, edits of the same file, installs inside the folder once the job has a git checkpoint.
        ASK     the amber card: any other command (installs, network, git push, deleting, outside paths), writes to
                git / settings / tool-config files, an edit that resolves outside the folder, anything unknown. A card
                that may be allowed "for this job" says so in ``Decision.offer`` ("job" or "installs"), never on a push,
                a delete, a network command or a path outside the folder.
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
K_SAFE = "safe_command"                # a read-only or in-project command: no card
OFFER_JOB, OFFER_INSTALLS = "job", "installs"      # a card's second button: "Allow for this job" / "Allow installs for this job"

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
    scripts: tuple[str, ...] = ()      # find_safe_scripts at the start: the project's own build / lint / format-check
    scripts_hash: str = ""             # package.json's fingerprint at the start (a changed file ends their no-card run)
    checkpoint: bool = False           # the job has a git checkpoint (Undo works): installs may be allowed for the job
    # What the owner allowed "for this job" (runner.CoderJob sets them on the click and clears them when the job ends).
    shapes: set[str] = field(default_factory=set)
    installs_ok: bool = False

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
    offer: str = ""                    # "" / OFFER_JOB / OFFER_INSTALLS: the card's second button
    shape: str = field(default="", repr=False)     # what "Allow for this job" would remember (a tool and a command head)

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
# Commands that need no card: read-only and in-project (B2 of "less friction")
# --------------------------------------------------------------------------
# Strict by design: the command is cut into its parts (``&&``, ``||``, ``;``, ``|``), every part must be one of the forms
# below, and a quote, a redirect, a variable, a glob, a sub-shell or a path that leaves the folder makes the whole line a
# card again. The caller (``_command_decision``) has already sent pushes, installs, network tools, deletes and paths
# outside the folder to their cards before this runs.

# After the end's own "2>&1" and "| tail -N" are cut, none of these may be in the line.
_SAFE_BAD = set("`$(){}<>\"'*?!%^#[]")
_SPLIT_RE = re.compile(r"\s*(?:&&|\|\||;|\|)\s*")
_FLAG_RE = re.compile(r"-{1,2}[A-Za-z][\w-]*(?:=[\w./@,+-]*)?")
_PLAIN_FLAG_RE = re.compile(r"-{1,2}[A-Za-z][\w-]*")
_NUM_FLAG_RE = re.compile(r"-\d{1,4}")
_REV_RE = re.compile(r"[\w@./+-]+(?:~\d*)*(?:\.\.\.?[\w@./+-]+(?:~\d*)*)?")
_WORD_ARG_RE = re.compile(r"(?:--?[A-Za-z][\w-]*(?:=[\w./@,+-]*)?|\w[\w./@,+-]*)")
_SCRIPT_NAME_RE = re.compile(r"(?:build|lint)(?:[:-][\w-]+)?|typecheck|type-check|check|format[:-]check|check[:-]format|"
                             r"prettier[:-]check")
_SCRIPT_BAD_RE = re.compile(r"--fix|--write|--unsafe|\s-w\b|\brimraf\b|\bdel-cli\b|\bnpx\b|\bsudo\b|\bsetx?\b|\bstart\b",
                            re.IGNORECASE)
_GIT_READ = frozenset({"status", "diff", "log", "show"})
_GIT_DENIED = frozenset({"output", "ext-diff", "textconv", "no-index", "open-files-in-pager", "git-dir", "work-tree",
                         "exec-path", "namespace", "super-prefix"})
_GIT_BRANCH_FLAGS = frozenset({"-a", "-r", "-v", "-vv", "--list", "--all", "--remotes", "--verbose", "--show-current"})
_PY_TOOLS = ("ruff", "black", "flake8", "mypy")
_RUFF_CHECK = frozenset({"--no-cache", "--statistics", "-q", "--quiet", "-v", "--verbose", "--diff", "--no-fix"})
_RUFF_FORMAT = frozenset({"--check", "--diff", "--no-cache", "-q", "--quiet"})
_BLACK = frozenset({"--check", "--diff", "-q", "--quiet", "-v", "--verbose"})
_FLAKE8 = frozenset({"-q", "--quiet", "-v", "--verbose", "--statistics", "--count"})
_MYPY = frozenset({"--strict", "--ignore-missing-imports", "--no-error-summary", "--pretty", "-q", "--quiet",
                   "--show-error-codes"})
# Installs Jarvis may allow for a job: a package manager's own add / install of named packages (no global, no URL, no
# local path, no other index) inside the folder.
_INSTALL_FLAGS = frozenset({"-D", "--save-dev", "-S", "--save", "-E", "--save-exact", "--dev", "--no-audit", "--no-fund",
                            "--legacy-peer-deps", "--frozen-lockfile", "--ignore-scripts", "-q", "--quiet", "-U",
                            "--upgrade", "--prefer-offline"})
_PKG_RE = re.compile(r"(?:@[\w.-]+/)?[A-Za-z0-9][\w.-]*(?:(?:@|==|~=)[\w.+*-]+)?")
_PKG_FILE_END = (".tgz", ".zip", ".whl", ".gz", ".tar", ".jar")
# A command head that never gets "Allow for this job": it runs whatever follows it.
_NO_SHAPE_HEADS = frozenset({"bash", "sh", "zsh", "cmd", "powershell", "pwsh", "wsl", "eval", "exec", "sudo", "runas", "start",
                             "iex", "env", "xargs", "source", "call", "invoke-expression"})
_SHAPE_WORD_RE = re.compile(r"[A-Za-z][\w:-]*")
_SHAPE_FILE_RE = re.compile(r"\w[\w./\\-]*")
_RUNNERS = frozenset({"npm", "pnpm", "yarn", "bun"})
# Claude's own edits it may be allowed to make for the job: its instruction files, never git, hooks, MCP or the editor.
_OFFER_EDIT_FILES = frozenset({"claude.md", "claude.local.md", "agents.md"})


def _strip_exe(head: str) -> str:
    head = head.casefold()
    return head[:-4] if head.endswith(".exe") else head


def _script_body_unsafe(body: str) -> bool:
    return bool(_SCRIPT_BAD_RE.search(body) or _NETWORK_RE.search(body) or _INSTALL_RE.search(body)
                or _PUSH_RE.search(body) or _DELETE_RE.search(body))


def find_safe_scripts(folder: Path) -> tuple[str, ...]:
    """The names of package.json's own build / lint / type-check / format-check scripts that Jarvis lets run with no card:
    a plain name, a body (and its pre / post hook) with no network, install, push, delete, ``--fix`` or ``--write`` in it."""
    package = _read_small(folder / "package.json")
    if not package:
        return ()
    try:
        scripts = json.loads(package).get("scripts") or {}
    except (ValueError, AttributeError):
        return ()
    if not isinstance(scripts, dict):
        return ()
    found: list[str] = []
    for name, body in scripts.items():
        if not isinstance(name, str) or not isinstance(body, str) or not _SCRIPT_NAME_RE.fullmatch(name):
            continue
        bodies = [scripts[key] for key in (name, "pre" + name, "post" + name) if key in scripts]
        if all(isinstance(item, str) and item.strip() and not _script_body_unsafe(item) for item in bodies):
            found.append(name)
    return tuple(found[:40])


def _inside_arg(token: str, rules: JobRules) -> Path | None:
    """A word of a command that names a place, resolved: None unless it is inside the folder (and not a secret file or one
    of Jarvis's refused places). No drive, no stream, no rooted path, no ``..``."""
    if not token or token[0] in "-/\\~" or ":" in token:
        return None
    if any(part == ".." for part in re.split(r"[\\/]+", token)):
        return None
    resolved = resolve_in(token, rules.folder)
    if resolved is None or not inside(resolved, rules.folder) or is_secret(resolved.name):
        return None
    if any(inside(resolved, place) for place in rules.refused):
        return None
    return resolved


def _safe_git(args: Sequence[str], rules: JobRules) -> bool:
    if not args:
        return False
    sub, rest = args[0], args[1:]
    if sub == "branch":
        return all(token in _GIT_BRANCH_FLAGS for token in rest)          # a listing: no name, so nothing is made
    if sub not in _GIT_READ:
        return False
    after_dashes = False
    for token in rest:
        if after_dashes:
            if _inside_arg(token, rules) is None:
                return False
        elif token == "--":
            after_dashes = True
        elif token.startswith("-"):
            if token.startswith("-O") or ("=" in token and ".." in token):
                return False
            if _NUM_FLAG_RE.fullmatch(token):
                continue
            if not _FLAG_RE.fullmatch(token) or token.lstrip("-").split("=", 1)[0] in _GIT_DENIED:
                return False
        elif not _REV_RE.fullmatch(token) or _inside_arg(token, rules) is None:
            return False
    return True


def _safe_look(head: str, args: Sequence[str], rules: JobRules) -> bool:
    places: list[Path] = []
    for token in args:
        if token.startswith("-"):
            if head == "cat" and token in ("-n", "-b", "-s"):
                continue
            if head in ("cat", "type") or not _PLAIN_FLAG_RE.fullmatch(token):
                return False
            continue
        place = _inside_arg(token, rules)
        if place is None:
            return False
        places.append(place)
    if head in ("cat", "type"):
        return bool(places) and all(place.is_file() for place in places)
    return True


def _plain_args(args: Sequence[str], rules: JobRules) -> bool:
    """The arguments of a script: plain flags and words; a path among them stays inside the folder."""
    for token in args:
        if not _WORD_ARG_RE.fullmatch(token) or ".." in token:
            return False
        value = token.split("=", 1)[1] if token.startswith("-") and "=" in token else ("" if token.startswith("-") else token)
        if value.startswith("/") or ("/" in value and _inside_arg(value, rules) is None):
            return False
    return True


def _safe_script(head: str, args: Sequence[str], rules: JobRules) -> bool:
    """``npm run build`` and the like: only a script of find_safe_scripts, while package.json is as it was at the start."""
    if not rules.scripts or not rules.scripts_hash or not args:
        return False
    if head == "yarn" and len(args) == 1 and args[0] != "check":
        name = args[0]
    elif head in ("npm", "pnpm", "yarn", "bun") and len(args) == 2 and args[0] in (
            ("run", "run-script") if head == "npm" else ("run",)):
        name = args[1]
    else:
        return False
    if name not in rules.scripts:
        return False
    return fingerprint(rules.folder, ("package.json",)) == rules.scripts_hash


def _safe_pytool(tool: str, args: Sequence[str], rules: JobRules) -> bool:
    """ruff / black / flake8 / mypy that only look: black and ruff format need ``--check`` or ``--diff``."""
    needs_check = False
    if tool == "ruff":
        if not args or args[0] not in ("check", "format"):
            return False
        needs_check = args[0] == "format"
        allowed = _RUFF_FORMAT if needs_check else _RUFF_CHECK
        args = args[1:]
    else:
        allowed = {"black": _BLACK, "flake8": _FLAKE8, "mypy": _MYPY}[tool]
        needs_check = tool == "black"
    seen: set[str] = set()
    for token in args:
        if token.startswith("-"):
            if token not in allowed:
                return False
            seen.add(token)
        elif _inside_arg(token, rules) is None:
            return False
    return not needs_check or bool(seen & {"--check", "--diff"})


def _safe_run(head: str, args: Sequence[str], rules: JobRules) -> bool:
    """``python x.py`` / ``node x.js`` for a file that is inside the folder (and one of ruff / black / flake8 / mypy as
    ``python -m <tool>``)."""
    index = 0
    if head in ("python", "python3", "py"):
        while index < len(args) and (args[index] in ("-u", "-B") or (head == "py" and re.fullmatch(r"-3(?:\.\d+)?", args[index]))):
            index += 1
        if index + 1 < len(args) and args[index] == "-m" and args[index + 1] in _PY_TOOLS:
            return _safe_pytool(args[index + 1], args[index + 2:], rules)
        suffixes: tuple[str, ...] = (".py",)
    else:
        suffixes = (".js", ".mjs", ".cjs")
    if index >= len(args):
        return False
    script = _inside_arg(args[index], rules)
    if (script is None or script.suffix.casefold() not in suffixes or not script.is_file()
            or is_protected(script, rules.folder)):
        return False
    return _plain_args(args[index + 1:], rules)


def _safe_segment(segment: str, rules: JobRules) -> bool:
    tokens = segment.split()
    if not tokens:
        return False
    if rules.test is not None and is_test_run(segment, rules.test):
        return not (rules.test_hash and fingerprint(rules.folder, rules.test.files) != rules.test_hash)
    head, args = _strip_exe(tokens[0]), tokens[1:]
    if head == "git":
        return _safe_git(args, rules)
    if head in ("ls", "dir", "tree", "cat", "type"):
        return _safe_look(head, args, rules)
    if head in _RUNNERS:
        return _safe_script(head, args, rules)
    if head in ("python", "python3", "py", "node"):
        return _safe_run(head, args, rules)
    if head in _PY_TOOLS:
        return _safe_pytool(head, args, rules)
    return False


def is_safe_command(command: str, rules: JobRules) -> bool:
    """``command`` only looks or builds inside the job's folder (see the section's note): every part of it is a form Jarvis
    lets run with no card. Anything else - a quote, a redirect, a pipe into something unknown, a path outside - is False."""
    raw = str(command or "")
    if any(ord(char) < 32 or ord(char) == 127 for char in raw):
        return False                    # (checked before the whitespace is folded: a newline separates commands)
    text = " ".join(raw.split())
    match = _SAFE_SUFFIX_RE.search(text)
    core = text[:match.start()] if match else text
    if not core or any(char in _SAFE_BAD for char in core):
        return False
    segments = _SPLIT_RE.split(core)
    if any(not part or "&" in part for part in segments):
        return False
    return all(_safe_segment(part, rules) for part in segments)


def is_plain_install(command: str) -> bool:
    """``command`` is one package manager's add / install of named packages and nothing else: no global or user install, no
    URL, no local path or archive, no other index, no chain, no quote."""
    raw = str(command or "")
    if any(ord(char) < 32 or ord(char) == 127 for char in raw):
        return False
    text = " ".join(raw.split())
    if not text or any(char in _SAFE_BAD or char in ";&|" for char in text):
        return False
    tokens = text.split()
    head = _strip_exe(tokens[0])
    if head in ("npm", "pnpm", "bun") and len(tokens) > 1 and tokens[1] in (("i", "install", "add", "ci") if head == "npm"
                                                                             else ("i", "install", "add")):
        rest = tokens[2:]
    elif head == "yarn" and len(tokens) > 1 and tokens[1] in ("add", "install"):
        rest = tokens[2:]
    elif head in ("pip", "pip3") and len(tokens) > 1 and tokens[1] == "install":
        rest = tokens[2:]
    elif head in ("python", "python3", "py") and tokens[1:4] == ["-m", "pip", "install"]:
        rest = tokens[4:]
    elif head == "uv" and len(tokens) > 1 and tokens[1] in ("add", "sync"):
        rest = tokens[2:]
    elif head == "uv" and tokens[1:3] == ["pip", "install"]:
        rest = tokens[3:]
    elif head == "poetry" and len(tokens) > 1 and tokens[1] in ("add", "install"):
        rest = tokens[2:]
    else:
        return False
    index = 0
    while index < len(rest):
        token = rest[index]
        if token in _INSTALL_FLAGS:
            pass
        elif token in ("-r", "--requirement") and index + 1 < len(rest) and re.fullmatch(r"[\w][\w./-]*", rest[index + 1]) \
                and ".." not in rest[index + 1]:
            index += 1
        elif _PKG_RE.fullmatch(token) and not token.casefold().endswith(_PKG_FILE_END):
            pass
        else:
            return False
        index += 1
    return True


def shape_of_command(command: str) -> str:
    """What "Allow for this job" remembers of a command: its head and subcommand (``git add``, ``npm run build``,
    ``make build``), lower-case. "" when no shape can be made: a chain, a pipe, a redirect, a quote, a variable, a shell or
    an interpreter's own flag (``bash -c``, ``python -c``) - such a command is a card every time."""
    raw = str(command or "")
    if any(ord(char) < 32 or ord(char) == 127 for char in raw):
        return ""
    text = " ".join(raw.split())
    if not text or any(char in _SAFE_BAD or char in ";&|" for char in text):
        return ""
    tokens = text.split()
    head = _strip_exe(tokens[0])
    if head in _NO_SHAPE_HEADS or not re.fullmatch(r"[a-z][\w.-]*", head):
        return ""
    parts = [head]
    if len(tokens) > 1:
        second = tokens[1]
        if _SHAPE_WORD_RE.fullmatch(second):
            parts.append(second.casefold())
            if head in _RUNNERS and second in ("run", "run-script") and len(tokens) > 2:
                if not _SHAPE_WORD_RE.fullmatch(tokens[2]):
                    return ""
                parts.append(tokens[2].casefold())
        elif _SHAPE_FILE_RE.fullmatch(second) and ".." not in second and ":" not in second:
            parts.append(second.casefold())
        else:
            return ""                   # a flag straight after the head ("python -c", "rm -rf"): too wide to remember
    return "bash " + " ".join(parts)


def edit_shape(tool: str, path: Path, folder: Path) -> str:
    """What "Allow for this job" remembers of an edit: the tool and the folder (inside the job's own) the file is in."""
    try:
        relative = os.path.normcase(str(path.parent))[len(os.path.normcase(str(folder))):].strip("\\/")
    except (ValueError, OSError):
        return ""
    return f"{tool} {relative or '.'}"


def _offerable_edit(path: Path, folder: Path) -> bool:
    """A protected file that may be allowed for the whole job: Claude's instruction files only."""
    return path.name.casefold() in _OFFER_EDIT_FILES and inside(path, folder) and not any(
        part.casefold() in PROTECTED_PARTS for part in path.parts[len(folder.parts):])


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
        plain = is_plain_install(text)
        if plain and rules.installs_ok and rules.checkpoint:      # the owner allowed installs for this job (it has a checkpoint)
            return Decision(ALLOW, K_INSTALL, "Install a package", shown)
        return Decision(ASK, K_INSTALL, "Install a package", shown,
                        "Downloads code from the internet and may change package files. Undo puts the files back "
                        "but not node_modules or other ignored folders.",
                        offer=OFFER_INSTALLS if plain and rules.checkpoint else "")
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
    if is_safe_command(text, rules):
        return Decision(ALLOW, K_SAFE, "Run a command", shown)
    shape = shape_of_command(text)
    if shape and shape in rules.shapes:                            # the owner allowed this kind of step for this job
        return Decision(ALLOW, K_COMMAND, "Run a command", shown)
    return Decision(ASK, K_COMMAND, "Run a command", shown, "Runs a command in the project folder.",
                    offer=OFFER_JOB if shape else "", shape=shape)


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
        shape = edit_shape(tool, path, rules.folder) if _offerable_edit(path, rules.folder) else ""
        if shape and shape in rules.shapes:                        # allowed for this job: this tool, this folder
            return Decision(ALLOW, K_EDIT, "Change a file", shown, path=str(path))
        return Decision(ASK, K_PROTECTED, "Change git or tool settings", shown,
                        "Changes how git, Claude Code or the editor behaves in this project.",
                        offer=OFFER_JOB if shape else "", shape=shape)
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
