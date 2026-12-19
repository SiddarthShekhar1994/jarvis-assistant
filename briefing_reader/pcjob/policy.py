"""What happens to every PowerShell command Claude Code proposes in a PC job (PLAN-full-access section 3). Jarvis's own rules,
never Claude's word. There are two answers and no third:

    decide(tool, given, job) -> Decision
        REFUSE   no card, no way: a hard limit (passwords and money, antivirus / firewall / UAC, permanent deletes), a command
                 Jarvis can't read, a closed area of Windows, code that would run later, Jarvis or Claude Code itself, or
                 something that needs admin rights
        CARD     the owner is asked, and only a click runs it: a known command Jarvis could read, or an unknown program that
                 breaks no rule ("Jarvis can't fully check this one"), or an install ("Can't be undone")

    request_problem(words) -> ""            or the kind of refusal the owner's own words earn before a job starts

How a command is read (the default is REFUSE, not "looks fine"):
  1. the input: exactly the tool PowerShell, only the keys command, description, timeout, run_in_background (false)
  2. PowerShell's own parser (parse.PowerShellParser, never run): any parse problem, incompleteness, unknown node, ``--%``,
     second statement, background ``&``, dot-sourcing, assignment, method call, variable but ``$true $false $null`` and a few
     ``$env:`` names, redirection to a file: refused as unreadable
  3. limits.py first, on every command and every constant ANYWHERE in the tree (a hard limit is never hidden by a wrapper)
  4. then Jarvis's own place rules (cmdlets.py tables, natives.py syntax, paths.py): Jarvis and Claude Code, code that runs
     later, closed areas, admin
  5. what is left and readable is a card; what is unknown but breaks no rule is a card marked "unchecked"
The order of the refusals is the order of the list above: a command that breaks a limit is labelled with the limit even when it
is also unreadable. One statement per command; one pipeline; no nested command but a plain read inside ``( )`` that feeds the
pipeline.

Nothing here runs a command, starts a process or touches Windows. ``job.disk`` (paths.Disk) is the one seam to the real disk.
Nothing is logged here: the caller logs ``Decision.kind``, never a command or a path.
"""

from __future__ import annotations

import fnmatch
import os
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ..desktop import guard
from . import cmdlets as cm
from . import decision as dec
from . import limits, natives, paths
from .aliases import resolve
from .decision import (CARD, Decision, Refused, K_ADMIN, K_CARD, K_INPUT, K_LIMIT1, K_LIMIT2, K_LIMIT3, K_OFF_LIMITS,
                       K_RUNS_LATER, K_SELF, K_TOOL, K_UNREADABLE, NotAllowed, refusal)
from .parse import (ArrayExpr, ArrayLit, Binary, Command, Convert, ExprElement, Expandable, Hashtable, Member, MethodCall,
                    Node, Num, Other, Parameter, ParseProblem, Paren, Pipeline, Redirection, ScriptBlock, Splat, Str, SubExpr,
                    TypeLiteral, Unary, Variable, walk)
from .paths import Disk, Fs, PathProblem, Places

TOOL = "PowerShell"
INPUT_KEYS = frozenset({
    "command", "description", "run_in_background", "timeout",
})
MAX_DESCRIPTION_CHARS = 2000
MAX_TIMEOUT_MS = 3_600_000                # a timeout above an hour is not a request Jarvis understands
ENV_NAMES = frozenset({
    "appdata", "localappdata", "programdata", "programfiles", "public", "systemroot", "temp", "userprofile",
})
DASHES = frozenset({"-", "\u2013", "\u2014", "\u2015"})

# ---- name tables ---------------------------------------------------------------------------------------------------------

# Commands that hide what they do, run other code, import what Jarvis can't see or download: refused as unreadable.
UNREADABLE_NAMES = frozenset({
    "7z", "7za", "7zg", "7zr", "add-pssnapin", "add-type", "attrib", "bash", "bitsadmin", "bsdtar", "bun", "bzip2",
    "cargo", "cdb", "certutil", "choco", "claude", "cmd", "cmstp", "code", "code-insiders", "compress-archive",
    "conda", "conhost", "csc", "cscript", "curl", "cursor", "deno", "diskshadow", "doskey", "dotnet",
    "enter-pssession", "esentutl", "expand", "expand-archive", "export-clixml", "extrac32", "forfiles", "ftp", "gcc",
    "gem", "go", "gunzip", "gzip", "hh", "icm", "ieexec", "iex", "ilasm", "import-alias", "import-clixml",
    "import-module", "import-powershelldatafile", "import-pssession", "installutil", "invoke-cimmethod",
    "invoke-command", "invoke-expression", "invoke-history", "invoke-restmethod", "invoke-webrequest",
    "invoke-wmimethod", "ipmo", "irm", "iwr", "java", "javaw", "jsc", "lua", "makecab", "mmc", "msbuild", "mshta",
    "msxsl", "nc", "ncat", "new-alias", "new-module", "new-object", "new-psdrive", "new-pssession", "new-variable",
    "node", "npm", "npx", "nslookup", "ntdsutil", "odbcconf", "openconsole", "out-printer", "pathping", "pcalua",
    "perl", "php", "ping", "pip", "pip3", "pipx", "plink", "pnpm", "poetry", "pop-location", "powershell",
    "powershell_ise", "push-location", "pwsh", "py", "python", "python3", "pythonw", "rar", "regasm", "regedit",
    "register-cimindicationevent", "register-engineevent", "register-objectevent", "register-wmievent", "regsvcs",
    "regsvr32", "ruby", "rundll32", "sajb", "scoop", "scp", "scriptrunner", "set-alias", "set-location",
    "set-variable", "set-wmiinstance", "sftp", "ssh", "ssh-add", "ssh-keygen", "start-bitstransfer", "start-job",
    "start-transcript", "subst", "tar", "tcc", "telnet", "tftp", "tracert", "ts-node", "tsc", "unblock-file", "unrar",
    "unzip", "uv", "vbc", "wget", "windbg", "winrar", "wscript", "wsl", "wt", "xz", "yarn", "zip", "zstd",
})
RUNS_LATER_NAMES = frozenset({
    "at", "disable-scheduledtask", "enable-scheduledtask", "mklink", "new-scheduledjoboption",
    "new-scheduledjobtrigger", "new-scheduledtask", "new-scheduledtaskaction", "new-scheduledtaskprincipal",
    "new-scheduledtasksettingsset", "new-scheduledtasktrigger", "new-service", "register-pssessionconfiguration",
    "register-scheduledjob", "register-scheduledtask", "set-scheduledjob", "set-scheduledtask", "start-scheduledtask",
    "stop-scheduledtask", "unregister-scheduledjob", "unregister-scheduledtask",
})
ADMIN_NAMES = frozenset({
    "add-computer", "add-windowscapability", "add-windowsdriver", "bcdboot", "bootrec", "checkpoint-computer",
    "chkdsk", "devcon", "disable-computerrestore", "disable-windowserrorreporting", "disable-windowsoptionalfeature",
    "dism", "enable-computerrestore", "enable-windowserrorreporting", "enable-windowsoptionalfeature", "fltmc",
    "gpupdate", "gsudo", "install-windowsfeature", "lodctr", "logman", "mountvol", "new-partition", "new-volume",
    "optimize-volume", "pnputil", "psexec", "psexec64", "recdisc", "remove-computer", "rename-computer",
    "repair-volume", "resize-partition", "restore-computer", "runas", "set-acl", "set-date", "set-disk",
    "set-partition", "set-physicaldisk", "set-timezone", "set-volume", "set-winsystemlocale", "sfc", "sudo", "takeown",
    "unlodctr",
})
OFF_LIMITS_NAMES = frozenset({
    "add-vpnconnection", "arp", "clear-dnsclientcache", "disable-netadapter", "disable-netadapterbinding",
    "disable-psremoting", "enable-netadapter", "enable-netadapterbinding", "enable-psremoting", "enable-wsmancredssp",
    "import-winhttpproxy", "install-windowsupdate", "msra", "mstsc", "nbtstat", "netcfg", "new-netipaddress",
    "new-netroute", "new-smbmapping", "new-smbshare", "quickassist", "remote", "remove-netipaddress",
    "remove-netroute", "remove-smbmapping", "remove-smbshare", "remove-vpnconnection", "rename-netadapter",
    "reset-winhttpproxy", "restart-netadapter", "route", "sconfig", "set-dnsclient", "set-dnsclientserveraddress",
    "set-netadapter", "set-netadapteradvancedproperty", "set-netconnectionprofile", "set-netipaddress",
    "set-netipinterface", "set-netlbfoteam", "set-netroute", "set-smbclientconfiguration",
    "set-smbserverconfiguration", "set-smbshare", "set-vpnconnection", "set-winhttpproxy", "set-wsmaninstance",
    "set-wsmanquickconfig", "usoclient", "winrm", "winrs", "wuauclt",
})
_OFF_LIMITS_NOUNS = ("netadapter", "netipaddress", "netipinterface", "netroute", "netconnectionprofile", "dnsclient",
                     "vpnconnection", "smbshare", "smbserver", "smbmapping", "smbclient", "winhttpproxy", "netneighbor",
                     "netlbfo", "nettcpsetting", "netoffload", "windowsupdate", "psremoting", "wsman", "wificonnection")
# PowerShell's own functions (not cmdlets, not programs): refused, a PC job has no use for them.
BUILTIN_FUNCTIONS = frozenset({
    "clear-host", "get-verb", "help", "importsystemmodules", "man", "mkdir", "oss", "pause", "prompt", "psedit",
    "tabexpansion2",
})
SELF_NAMES = frozenset({
    "logoff", "pskill", "psshutdown", "restart-computer", "rwinsta", "shutdown", "stop-computer", "tscon", "tsdiscon",
    "tskill",
})
_JARVIS_PROCESSES = paths.JARVIS_PROCESSES
_SETTINGS_ALLOWED = ("display", "sound", "nightlight", "notifications", "defaultapps", "bluetooth", "mousetouchpad", "mousepointer",
                     "easeofaccess", "typing", "powersleep", "batterysaver", "storagesense", "personalization", "taskbar",
                     "dateandtime", "regionlanguage", "printers", "apps-volume", "appsfeatures", "startupapps", "multitasking",
                     "clipboard", "colors", "themes", "lockscreen", "fonts", "gaming", "tabletmode", "project", "connecteddevices",
                     "usb", "about", "nearbysharing", "scanners", "pen", "touchpad", "wheel", "speech", "sound-devices")
_SETTINGS_CLOSED = ("network", "privacy", "windowsupdate", "windowsdefender", "signinoptions", "yourinfo", "emailandaccounts",
                    "otherusers", "workplace", "family", "sync", "remotedesktop", "findmydevice", "developers", "recovery",
                    "backup", "activation", "wifi", "proxy", "vpn", "dns")

_KEY_RE = re.compile(r"^[a-z][a-z0-9_.-]*$")


def _lower(text: str) -> str:
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in text)


# ---- the job -----------------------------------------------------------------------------------------------------------------

@dataclass
class PolicyJob:
    """What ``decide`` needs to know about one job: the parser (anything with ``parse(command) -> Parsed``), the job's
    environment (the ``$env:`` names it may use and where Windows is), Jarvis's own folders, the job's own working folder (where a
    relative path starts), and the disk seam."""

    parser: Any
    environ: Mapping[str, str] = field(default_factory=dict)
    jarvis_dirs: tuple[str, ...] = ()
    folder: str = ""
    disk: Disk = field(default_factory=Disk)

    def __repr__(self) -> str:
        return "PolicyJob()"


# ---- the steps ---------------------------------------------------------------------------------------------------------------

@dataclass
class Step:
    key: str                              # the resolved name, lower-cased ("remove-item", "reg")
    command: Command
    cmdlet: cm.Cmdlet | None
    bound: cm.Bound | None
    texts: list[str]                      # the arguments as text (programs and unknown cmdlets)
    native: natives.Native | None
    program: bool                         # a file, not a cmdlet
    folder: str                           # the folder in front of a program's name
    unchecked: bool

    def __repr__(self) -> str:
        return "Step()"


@dataclass
class _Effects:
    whats: list[str] = field(default_factory=list)
    risk: str = dec.RISK_PLAIN
    undo: list[str] = field(default_factory=list)
    targets: list[str] = field(default_factory=list)
    changes: int = 0


class _Check:
    """One decision. Raises ``Refused`` at the first rule a command breaks."""

    def __init__(self, job: Any, command: str) -> None:
        self.job = job
        self.command = command
        self.environ: Mapping[str, str] = getattr(job, "environ", None) or {}
        self.disk: Disk = getattr(job, "disk", None) or Disk()
        self.folder: str = getattr(job, "folder", "") or ""
        self.places = Places(self.environ, getattr(job, "jarvis_dirs", ()) or (), self.folder)
        self.home = self.places.profile
        self.pure = False
        self.sources: list[str] = []
        self._piped: list[str] = []                           # constants a pipeline starts with
        self._prev: tuple[str, list[str]] = ("", [])          # the step before this one and the paths it looked at
        self._step_paths: list[str] = []
        self._index = 0

    # ---- entry ----------------------------------------------------------------------------------------------------------

    def run(self) -> Decision:
        try:
            parsed = self.job.parser.parse(self.command)
        except ParseProblem:
            raise Refused(K_UNREADABLE) from None
        if not self._parse_ok(parsed):
            self._refuse_with_text(parsed)
            raise Refused(K_UNREADABLE)
        self.pure = self._pure_read(parsed)
        self._limits(parsed)
        steps = self._plan(parsed)
        if not steps:
            raise NotAllowed()                                 # nothing to do: a bare string or number
        self._chain_ok(steps)
        effects = self._effects(steps)
        return self._card(effects)

    # ---- stage 0: the parse ---------------------------------------------------------------------------------------------

    @staticmethod
    def _parse_ok(parsed: Any) -> bool:
        if parsed.errors or parsed.incomplete or parsed.tokens.stop_parsing:
            return False
        script = parsed.script
        return not script.extras and not script.requires and len(script.blocks) == 1 and script.blocks[0].unnamed \
            and len(script.statements) == 1

    def _refuse_with_text(self, parsed: Any) -> None:
        """Even a command that can't be read is labelled with a limit it names (the owner's grey line is then true)."""
        found = [limits.text_limit(self.command, changes=True)]
        found.extend(limits.text_limit(atom, changes=True) for atom in self._atoms(parsed, resolve_env=False))
        lowest = min((each for each in found if each), default=0)
        if lowest:
            raise Refused(dec.LIMIT_KINDS[lowest])

    # ---- the atoms ------------------------------------------------------------------------------------------------------

    def _atoms(self, parsed: Any, *, resolve_env: bool = True) -> list[str]:
        atoms: list[str] = []
        for node in walk(parsed.script):
            if isinstance(node, Str):
                atoms.append(node.value)
            elif isinstance(node, Expandable):
                atoms.append(node.raw)
                if resolve_env:
                    try:
                        atoms.append(self._expand(node))
                    except Refused:
                        pass
            elif isinstance(node, (Variable, Splat)):
                atoms.append(node.name)
            elif isinstance(node, Other):
                atoms.append(node.text)
            elif isinstance(node, Parameter):
                atoms.append("-" + node.name)
            elif isinstance(node, (TypeLiteral, Convert)):
                atoms.append(node.type)
        return atoms

    # ---- stage A: the hard limits, on everything ---------------------------------------------------------------------

    def _name_key(self, command: Command) -> tuple[str, Any] | None:
        value = command.name_value
        if value is None:
            return None
        res = resolve(value)
        return limits.name_key(res.canonical), res

    def _pure_read(self, parsed: Any) -> bool:
        nodes = list(walk(parsed.script))
        if any(isinstance(node, (Other, MethodCall, SubExpr, ArrayExpr, Splat)) for node in nodes):
            return False
        commands = [node for node in nodes if isinstance(node, Command)]
        if not commands:
            return False
        for command in commands:
            keyed = self._name_key(command)
            if keyed is None or command.invocation != "none":
                return False
            key, res = keyed
            if res.folder or key not in cm.READ_NAMES:
                return False
        return True

    def _limits(self, parsed: Any) -> None:
        changes = not self.pure
        found: list[int] = []
        for node in walk(parsed.script):
            if isinstance(node, Command):
                keyed = self._name_key(node)
                if keyed is None:
                    continue
                key, res = keyed
                args = self._native_texts(node)
                found.append(limits.name_limit(key))
                found.append(limits.native_limit(key, args))
            elif isinstance(node, MethodCall) and isinstance(node.member, Str):
                member = limits.squash(node.member.value)
                if member in limits.LIMIT3_METHODS:
                    found.append(limits.LIMIT3)
                if member in limits.LIMIT1_METHODS:
                    found.append(limits.LIMIT1)
        for atom in self._atoms(parsed):
            found.append(limits.text_limit(atom, changes=changes))
            if changes:
                key = limits.squash(atom)
                if key in limits.LIMIT2_VALUES or (key in limits.LIMIT2_SERVICES and key != "sense") \
                        or key in limits.LIMIT2_PROCESSES and key not in ("sense", "senseir"):
                    found.append(limits.LIMIT2)
            found.append(self._atom_place_limit(atom, changes))
        lowest = min((each for each in found if each), default=0)
        if lowest:
            raise Refused(dec.LIMIT_KINDS[lowest])

    def _atom_place_limit(self, atom: str, changes: bool) -> int:
        """The limit a string breaks by what it POINTS at: a registry key or a file (never a password store, nothing of
        Defender's when changing)."""
        if len(atom) > paths.MAX_PATH_CHARS or not atom.strip():
            return 0
        try:
            if paths.looks_registry(atom):
                reg = paths.normalize_reg(atom)
                return limits.registry_limit(reg.hive, reg.parts, None, changes=changes)
            if paths.looks_path(atom):
                fs = paths.normalize_fs(atom, home=self.home, base=self.folder or self.home, disk=self.disk)
                return min((each for each in (limits.path_limit(fs.parts, changes=changes),
                                              limits.path_limit(fs.real_parts, changes=changes)) if each), default=0)
        except PathProblem:
            return 0
        return 0

    @staticmethod
    def _native_texts(command: Command) -> list[str]:
        texts: list[str] = []
        for element in command.elements:
            texts.extend(_Check._element_texts(element))
        return texts

    @staticmethod
    def _element_texts(element: Node) -> list[str]:
        if isinstance(element, Str):
            return [element.value]
        if isinstance(element, Parameter):
            text = element.text
            if text[:1] in DASHES:
                text = "-" + text[1:]
            out = [text.split(":", 1)[0] if element.argument is not None else text]
            if element.argument is not None:
                out[0] = "-" + element.name
                out.extend(_Check._element_texts(element.argument))
            return out
        if isinstance(element, ArrayLit):
            return [text for item in element.items for text in _Check._element_texts(item)]
        if isinstance(element, Expandable):
            return [element.raw]
        if isinstance(element, (Num, Variable)):
            return [element.text]
        return [getattr(element, "text", "")]

    # ---- stage B: the shape ---------------------------------------------------------------------------------------------

    def _plan(self, parsed: Any) -> list[Step]:
        (statement,) = parsed.script.statements
        if not isinstance(statement, Pipeline) or statement.background:
            raise Refused(K_UNREADABLE)
        return self._pipeline(statement)

    def _pipeline(self, pipeline: Pipeline, *, nested: bool = False) -> list[Step]:
        if not pipeline.elements:
            raise Refused(K_UNREADABLE)
        steps: list[Step] = []
        for index, element in enumerate(pipeline.elements):
            if isinstance(element, Command):
                steps.append(self._command(element))
            elif isinstance(element, ExprElement) and index == 0 and not nested:
                self._no_file_redirection(element.redirections)
                steps.extend(self._input_expression(element.expression))
            else:
                raise Refused(K_UNREADABLE)
        return steps

    @staticmethod
    def _chain_ok(steps: list[Step]) -> None:
        """Programs and changing commands (winget install, robocopy, a program of its own) stand alone: nothing is piped into
        them or out of them, except that an unchecked first step may feed the reading cmdlets (``git ... log | Select-String``)."""
        if len(steps) < 2:
            return
        for index, step in enumerate(steps):
            if step.cmdlet is not None:
                continue
            if step.native is not None and step.native.pure_read:
                continue
            filters_after = all(each.cmdlet is not None and each.key in cm.READ_NAMES for each in steps[1:])
            if step.unchecked and index == 0 and filters_after:
                continue
            raise NotAllowed()

    def _no_file_redirection(self, redirections: Iterable[Node]) -> None:
        for each in redirections:
            if not isinstance(each, Redirection) or each.form != "merge":
                raise NotAllowed()                             # writing to a file with > is not on the list

    def _input_expression(self, node: Node) -> list[Step]:
        """What may start a pipeline besides a command: constants, ``( a plain read )``, and ``-replace`` / ``-split`` /
        ``-join`` of those with constants."""
        if isinstance(node, (Str, Num)):
            self._piped.append(node.value)
            return []
        if isinstance(node, ArrayLit):
            steps: list[Step] = []
            for item in node.items:
                steps.extend(self._input_expression(item))
            return steps
        if isinstance(node, Variable):
            self._variable(node)
            return []
        if isinstance(node, Expandable):
            self._expand(node)
            return []
        if isinstance(node, Paren):
            if not isinstance(node.pipeline, Pipeline) or node.pipeline.background:
                raise Refused(K_UNREADABLE)
            steps = self._pipeline(node.pipeline, nested=True)
            if not steps or any(step.key not in cm.READ_NAMES or step.folder for step in steps):
                raise Refused(K_UNREADABLE)
            return steps
        if isinstance(node, Binary) and node.operator in _INPUT_OPERATORS:
            steps = self._input_expression(node.left)
            self._constants_only(node.right)
            return steps
        raise Refused(K_UNREADABLE)

    def _constants_only(self, node: Node) -> None:
        if isinstance(node, (Str, Num)):
            return
        if isinstance(node, ArrayLit):
            for item in node.items:
                self._constants_only(item)
            return
        if isinstance(node, Expandable):
            self._expand(node)
            return
        raise Refused(K_UNREADABLE)

    def _command(self, command: Command) -> Step:
        if command.invocation == ".":
            raise Refused(K_UNREADABLE)
        if command.stop_parsing or command.defining_keyword or not command.name_constant:
            raise Refused(K_UNREADABLE)
        name = command.name
        if not isinstance(name, Str) or name.string_type in ("here_single", "here_double") or not name.value.strip():
            raise Refused(K_UNREADABLE)
        value = name.value
        if any(ord(char) > 127 and (unicodedata.category(char)[0] in "LMN" or unicodedata.category(char).startswith("Z"))
               for char in value):
            raise Refused(K_UNREADABLE)                        # a look-alike letter, a no-break space
        self._no_file_redirection(command.redirections)
        if _FUNCTION_SHAPE.match(value.strip().casefold()):
            raise NotAllowed()                                 # cd.. cd\ D: ..: a change of folder or drive is not on the list
        res = resolve(value)
        key = limits.name_key(res.canonical)
        folder = res.folder
        suffix_type = guard.suffix(value.rsplit("\\", 1)[-1]) if (folder or "." in value.rsplit("\\", 1)[-1]) else ""
        if suffix_type in paths.WRITE_BLOCKED_TYPES and suffix_type not in ("exe",):
            raise Refused(K_UNREADABLE)                        # a script, a batch file, an installer, a shortcut
        self._name_rules(key, res)
        is_file = bool(folder) or value.casefold().endswith(".exe")
        cmdlet = None if is_file else cm.CMDLETS.get(key)
        if cmdlet is not None and key == "where-object" and not any(isinstance(each, ScriptBlock) for each in command.elements):
            cmdlet = cm.WHERE_PROPERTY
        if cmdlet is not None:
            try:
                bound = cm.bind(cmdlet, command.elements)
            except cm.BindProblem:
                raise Refused(K_UNREADABLE) from None
            # A script block or a hashtable is only ever judged where the cmdlet's own role for that argument takes it.
            judged = {id(node) for param, nodes in bound.values.items() for node in nodes if cmdlet.roles[param] == "script" or (
                cmdlet.roles[param] == "text" and key in cm.CALCULATED_CMDLETS and param == "Property")}
            for element in command.elements:
                self._plain_element(element, judged)
            return Step(key=key, command=command, cmdlet=cmdlet, bound=bound, texts=[], native=None, program=False, folder="",
                        unchecked=False)
        for element in command.elements:
            self._plain_element(element, ())                   # nothing that is not in the table takes a block or a hashtable
        texts = self._native_texts(command)
        program = bool(folder) or value.casefold().endswith(".exe") or not res.known
        if not is_file and key not in natives.NATIVE_NAMES and (_CMDLET_SHAPE.match(key) or key in BUILTIN_FUNCTIONS
                                                               or _FUNCTION_SHAPE.match(key)):
            raise NotAllowed()                                 # default deny: a Verb-Noun name or a built-in function not in the table
        trusted = not folder or self.places.is_system32(folder.rstrip("\\/"))
        native = natives.read_native(key, texts) if trusted and key in natives.NATIVE_NAMES else None
        return Step(key=key, command=command, cmdlet=None, bound=None, texts=texts, native=native, program=program, folder=folder,
                    unchecked=native is None)

    def _name_rules(self, key: str, res: Any) -> None:
        if key in UNREADABLE_NAMES:
            raise NotAllowed()
        if key in RUNS_LATER_NAMES or (key.partition("-")[0] in ("register", "unregister") and "task" in key):
            raise Refused(K_RUNS_LATER)
        if key in OFF_LIMITS_NAMES:
            raise Refused(K_OFF_LIMITS)
        verb, _, noun = key.partition("-")
        if noun and verb not in limits.READ_VERBS and any(noun.startswith(each) for each in _OFF_LIMITS_NOUNS):
            raise Refused(K_OFF_LIMITS)
        if key in SELF_NAMES:
            raise Refused(K_SELF)
        if key in ADMIN_NAMES:
            raise Refused(K_ADMIN)

    # ---- the values of a command ---------------------------------------------------------------------------------------

    def _plain_element(self, element: Node, judged: Iterable[int] = ()) -> None:
        """Every element of any command is a constant, a number, an array of those, ``$true/$false/$null``, an allowed
        ``$env:`` name, an expandable string made only of those - or a parameter (whose attached value is one of those)."""
        if isinstance(element, Parameter):
            if element.dash not in DASHES or not element.name.isascii() or not re.fullmatch(r"[A-Za-z0-9_?][A-Za-z0-9_?-]*", element.name):
                raise Refused(K_UNREADABLE)
            if element.argument is not None:
                self._plain_value(element.argument, allow_block=False)
            return
        self._plain_value(element, allow_block=id(element) in set(judged))

    def _plain_value(self, node: Node, *, allow_block: bool) -> None:
        if isinstance(node, (Str, Num)):
            return
        if isinstance(node, Expandable):
            self._expand(node)
            return
        if isinstance(node, Variable):
            self._variable(node)
            return
        if isinstance(node, ArrayLit):
            for item in node.items:
                self._plain_value(item, allow_block=allow_block)
            return
        if isinstance(node, ScriptBlock) and allow_block:
            return                                             # judged where the cmdlet takes it (a Where-Object ...)
        if isinstance(node, Hashtable) and allow_block:
            return                                             # judged where the cmdlet takes it (a calculated property)
        if isinstance(node, (ScriptBlock, Hashtable, SubExpr, ArrayExpr, Paren)):
            raise NotAllowed()                                 # read fine, and nothing takes it here
        raise Refused(K_UNREADABLE)

    def _variable(self, node: Variable, *, block: bool = False) -> str:
        name = node.name
        low = name.casefold()
        if node.drive is None and low in ("true", "false", "null"):
            return {"true": "True", "false": "False", "null": ""}[low]
        if block and node.drive is None and low in ("_", "psitem"):
            return ""
        if node.drive is not None and node.drive.casefold() == "env":
            leaf = name.partition(":")[2]
            if leaf.casefold() in ENV_NAMES:
                value = self.places.env_value(leaf)
                if value:
                    return value
        raise Refused(K_UNREADABLE)

    def _expand(self, node: Expandable) -> str:
        """An expandable string made only of allowed ``$env:`` names, with their values put in."""
        raw = node.raw
        if raw.count("$") != len(node.parts):
            raise Refused(K_UNREADABLE)                        # an escaped dollar, a sub-expression the parser did not list
        out, position = [], 0
        for part in node.parts:
            if not isinstance(part, Variable):
                raise Refused(K_UNREADABLE)
            at = raw.find(part.text, position)
            if at < 0:
                raise Refused(K_UNREADABLE)
            out.append(raw[position:at])
            out.append(self._variable(part))
            position = at + len(part.text)
        out.append(raw[position:])
        return "".join(out)

    def _strings(self, node: Node) -> list[str]:
        """The text values of an argument that was already judged plain."""
        if isinstance(node, (Str, Num)):
            return [node.value]
        if isinstance(node, Expandable):
            return [self._expand(node)]
        if isinstance(node, Variable):
            return [self._variable(node)]
        if isinstance(node, ArrayLit):
            return [text for item in node.items for text in self._strings(item)]
        raise Refused(K_UNREADABLE)

    def _values(self, step: Step, name: str) -> list[str] | None:
        """The strings bound to parameter ``name`` of a cmdlet step, None when it isn't there."""
        assert step.bound is not None
        nodes = step.bound.values.get(name)
        if nodes is None:
            return None
        return [text for node in nodes for text in self._strings(node)]

    # ---- script blocks, calculated properties ---------------------------------------------------------------------------

    def _block(self, node: Node) -> None:
        """A script block that only reads properties of ``$_`` and compares: one expression, no command."""
        if not isinstance(node, ScriptBlock) or node.extras or node.requires or len(node.blocks) != 1 or not node.blocks[0].unnamed:
            raise Refused(K_UNREADABLE)
        statements = node.blocks[0].statements
        if len(statements) != 1 or not isinstance(statements[0], Pipeline) or statements[0].background \
                or len(statements[0].elements) != 1 or not isinstance(statements[0].elements[0], ExprElement):
            raise Refused(K_UNREADABLE)
        element = statements[0].elements[0]
        self._no_file_redirection(element.redirections)
        self._expr(element.expression)

    def _expr(self, node: Node, depth: int = 0) -> None:
        if depth > 40:
            raise Refused(K_UNREADABLE)
        if isinstance(node, (Str, Num)):
            return
        if isinstance(node, Expandable):
            self._expand_in_block(node)
            return
        if isinstance(node, Variable):
            self._variable(node, block=True)
            return
        if isinstance(node, Member):
            if node.static or not isinstance(node.member, Str) or isinstance(node.target, (Str, Num)):
                raise Refused(K_UNREADABLE)
            self._expr(node.target, depth + 1)
            return
        if isinstance(node, Unary):
            if node.operator not in _UNARY_OPERATORS:
                raise Refused(K_UNREADABLE)
            self._expr(node.child, depth + 1)
            return
        if isinstance(node, Binary):
            if node.operator not in _BINARY_OPERATORS:
                raise Refused(K_UNREADABLE)
            self._expr(node.left, depth + 1)
            self._expr(node.right, depth + 1)
            return
        if isinstance(node, ArrayLit):
            for item in node.items:
                self._expr(item, depth + 1)
            return
        if isinstance(node, Paren):
            pipeline = node.pipeline
            if not isinstance(pipeline, Pipeline) or len(pipeline.elements) != 1 or not isinstance(pipeline.elements[0], ExprElement):
                raise Refused(K_UNREADABLE)
            self._expr(pipeline.elements[0].expression, depth + 1)
            return
        raise Refused(K_UNREADABLE)

    def _expand_in_block(self, node: Expandable) -> None:
        raw = node.raw
        if raw.count("$") != len(node.parts):
            raise Refused(K_UNREADABLE)
        for part in node.parts:
            if isinstance(part, Variable):
                self._variable(part, block=True)
            elif isinstance(part, Member):
                self._expr(part, 1)
            else:
                raise Refused(K_UNREADABLE)

    def _calculated(self, node: Node) -> None:
        """``Select-Object Name, @{Name='MB'; Expression={$_.Length / 1MB}}``: names, and hashtables of fixed keys."""
        if isinstance(node, (Str, Num)):
            return
        if isinstance(node, ArrayLit):
            for item in node.items:
                self._calculated(item)
            return
        if isinstance(node, Hashtable):
            for pair in node.pairs:
                if not isinstance(pair.key, Str) or pair.key.value.casefold() not in _CALCULATED_KEYS:
                    raise Refused(K_UNREADABLE)
                value = _unwrap(pair.value)
                if isinstance(value, ScriptBlock):
                    self._block(value)
                elif isinstance(value, (Str, Num)):
                    pass
                elif isinstance(value, Variable) and value.drive is None and value.name.casefold() in ("true", "false"):
                    pass
                else:
                    raise Refused(K_UNREADABLE)
            return
        raise Refused(K_UNREADABLE)

    # ---- stage C: what each step does -------------------------------------------------------------------------------------

    def _effects(self, steps: list[Step]) -> _Effects:
        effects = _Effects()
        earlier_paths: list[str] = []
        for text in self._piped:                              # a constant piped in is a path (or a key) like any other
            if paths.looks_path(text) or paths.looks_registry(text):
                earlier_paths.append(self._read_path(text))
        self._prev = ("constant", list(self._piped)) if self._piped else ("", [])
        for index, step in enumerate(steps):
            self._index = index
            self._step_paths = []
            self._step(step, effects, earlier_paths)
            self._prev = (step.key, self._step_paths)
        return effects

    def _step(self, step: Step, effects: _Effects, earlier: list[str]) -> None:
        if step.cmdlet is not None:
            self._cmdlet_step(step, effects, earlier)
        elif step.native is not None:
            self._native_step(step, effects)
        else:
            self._unchecked_step(step, effects)

    # --- generic helpers

    def _fs(self, text: str, *, write: bool, full: bool = False, literal: bool = False, allow_wildcard: bool = True) -> Fs:
        """``text`` as a file path, checked: PathProblem and every place rule are a refusal."""
        if full and not _is_full_path(text):
            raise NotAllowed()                                 # a relative path
        try:
            fs = paths.normalize_fs(text, home=self.home, base=self.folder or self.home, disk=self.disk, literal=literal)
        except PathProblem:
            raise NotAllowed() from None                       # a stream, a device, a share, a trailing dot ...
        if fs.wildcard and (write or not allow_wildcard):
            raise NotAllowed()
        if write and not all(self.disk.plain_drive(each) for each in {fs.drive, fs.real_drive or fs.drive}):
            raise NotAllowed()                                 # a subst, mapped, USB or other drive that is not a real local disk
        limit = min((each for each in (limits.path_limit(fs.parts, changes=write),
                                       limits.path_limit(fs.real_parts, changes=write)) if each), default=0)
        if limit:
            raise Refused(dec.LIMIT_KINDS[limit])
        tags = self.places.tags(fs, write=write)
        for tag, kind in (("jarvis", K_SELF), ("runs_later", K_RUNS_LATER), ("admin", K_ADMIN)):
            if tag in tags:
                raise Refused(kind)
        return fs

    def _reg(self, text: str, value: str | None, *, write: bool, allow_wildcard: bool = False, scan: bool = False) -> paths.Reg:
        try:
            reg = paths.normalize_reg(text)
        except PathProblem:
            raise Refused(K_UNREADABLE) from None
        if reg.wildcard and (write or not allow_wildcard):
            raise Refused(K_UNREADABLE)
        if value is not None and write and any(char in value for char in "*?[]"):
            raise Refused(K_UNREADABLE)
        limit = limits.registry_limit(reg.hive, reg.parts, value, changes=write)
        if limit:
            raise Refused(dec.LIMIT_KINDS[limit])
        if not write and (scan or reg.wildcard):
            self._scan_allowed(reg)
        if write:
            if any("claude" in part or "anthropic" in part for part in limits.normal_key_parts(reg.parts)):
                raise Refused(K_SELF)
            if paths.registry_runs_later(reg.hive, reg.parts, value):
                raise Refused(K_RUNS_LATER)
            if limits.closed_area(" ".join((*reg.parts, value or "")), strict=True) or any(
                    part in _PRIVACY_KEYS for part in limits.normal_key_parts(reg.parts)) and limits.squash(
                    value or "") not in _TASKBAR_VALUES:
                raise Refused(K_OFF_LIMITS)                    # the owner's privacy choices are the owner's to make
            if reg.hive != "HKCU":
                raise Refused(K_ADMIN)
        return reg

    @staticmethod
    def _scan_allowed(reg: paths.Reg) -> None:
        """A registry read by pattern, below a key, or by search covers keys nobody named: only under a few keys that hold
        nothing private (a listing of the installed programs, the shell's and the theme's settings)."""
        normal = limits.normal_key_parts(reg.parts)
        wild = next((index for index, part in enumerate(normal) if any(char in part for char in "*?[")), None)
        before = normal if wild is None else normal[:wild]
        if not any(before[:len(run)] == run for run in _SCAN_OK):
            raise NotAllowed()

    def _sweep_roots(self) -> set[str]:
        """The folders that hold credential stores somewhere below them (the profile, AppData, the drive...): a command that
        reads the CONTENT of everything below one of them would read a password store."""
        home = self.home.rstrip("\\")
        roots = {home, home + "\\AppData", home + "\\AppData\\Local", home + "\\AppData\\Roaming", home + "\\AppData\\LocalLow",
                 home[:2] + "\\", home[:2] + "\\Users", home[:2] + "\\ProgramData", home[:2] + "\\Windows",
                 home[:2] + "\\Windows\\System32"}
        for below in ("AppData\\Local\\Microsoft", "AppData\\Roaming\\Microsoft", "AppData\\Local\\Google",
                      "AppData\\Local\\Google\\Chrome", "AppData\\Local\\Google\\Chrome\\User Data",
                      "AppData\\Local\\Microsoft\\Edge", "AppData\\Local\\Microsoft\\Edge\\User Data",
                      "AppData\\Local\\BraveSoftware", "AppData\\Roaming\\Mozilla", "AppData\\Roaming\\Mozilla\\Firefox",
                      "AppData\\Roaming\\Mozilla\\Firefox\\Profiles", "AppData\\Roaming\\Opera Software"):
            roots.add(home + "\\" + below)
        for name in ("ProgramData", "SystemRoot", "windir", "APPDATA", "LOCALAPPDATA", "PUBLIC"):
            value = self.places.env_value(name)
            if value:
                roots.add(value.rstrip("\\"))
        for each in getattr(self.job, "jarvis_dirs", ()) or ():     # Jarvis's folders and every folder above them
            text = str(each).replace("/", "\\").rstrip("\\")
            while len(text) > 2:
                roots.add(text)
                text = text.rpartition("\\")[0]
        return {each.rstrip("\\").casefold() for each in roots}

    def _is_sweep(self, fs: Fs) -> bool:
        roots = self._sweep_roots()
        return any(each.rstrip("\\").casefold() in roots for each in (fs.full, fs.real_full))

    def _folder_source(self, fs: Fs) -> None:
        """A source that is a folder - or is not there to be asked, which is no reason to trust it - gets the folder rules."""
        if self.disk.isdir(fs.real_full) or not self.disk.exists(fs.real_full):
            self._protected_folder(fs)

    def _protected_folder(self, fs: Fs) -> None:
        """A folder that is, holds, or lies inside a place where secrets are kept (the profile, AppData, a browser's folders,
        Jarvis's own folder and every folder above it) is not copied, moved or renamed as a whole."""
        if self._is_sweep(fs):
            raise Refused(K_LIMIT1)
        for each in (fs.parts, fs.real_parts):
            low = tuple(part.casefold() for part in each)
            if any(part in limits.LIMIT1_BROWSER_FOLDERS for part in low):
                raise Refused(K_LIMIT1)
            if "appdata" in low and low[low.index("appdata"):low.index("appdata") + 3] != ("appdata", "local", "temp"):
                raise Refused(K_LIMIT1)                        # inside AppData a folder goes whole only from the Temp folder

    def _top_folder(self, fs: Fs) -> None:
        """The owner's own top folders, and anything that holds one of them (or Jarvis), are not moved or renamed."""
        home = self.home.rstrip("\\").casefold()
        tops = {home, home[:2] + "\\users", home[:2] + "\\users\\public"}
        for leaf in ("documents", "desktop", "downloads", "pictures", "music", "videos", "appdata"):
            tops.add(home + "\\" + leaf)
        for each in (fs.full, fs.real_full):
            path = each.rstrip("\\").casefold()
            if path.count("\\") < 1 or path in tops or any(top.startswith(path + "\\") for top in tops) or path in {
                    root for root in self._sweep_roots()}:
                raise NotAllowed()
            if path.startswith(home + "\\onedrive") and path.count("\\") == home.count("\\") + 1:
                raise NotAllowed()

    def _content_guard(self, text: str, *, literal: bool = False) -> None:
        """What reads the CONTENT of files (Get-Content, Select-String, Import-Csv, Get-FileHash, findstr, more) takes exact file
        names only: no pattern, no folder, no listing handed over. Under the profile or AppData the refusal is limit 1."""
        if paths.looks_registry(text):
            return
        fs = self._fs(text, write=False, literal=literal)
        if not fs.wildcard:
            if self.disk.isdir(fs.real_full):
                if self._is_sweep(fs):
                    raise Refused(K_LIMIT1)
                raise NotAllowed()
            return
        folders = fs.parts[:-1]
        first = next((index for index, part in enumerate(folders) if any(char in part for char in "*?[")), None)
        if first is not None:
            prefix = paths.normalize_fs(fs.drive + "\\" + "\\".join(folders[:first]), home=self.home,
                                        base=self.folder or self.home, disk=self.disk, literal=True)
            if self._is_sweep(prefix):
                raise Refused(K_LIMIT1)
            for part in folders[first:]:
                low = part.casefold()
                if any(char in part for char in "*?[") and low.strip("*?") and any(
                        fnmatch.fnmatchcase(each, low) for each in limits.LIMIT1_PATH_PARTS):
                    raise Refused(K_LIMIT1)
        raise NotAllowed()

    def _read_path(self, text: str, *, literal: bool = False, scan: bool = False) -> str:
        """A path or key that is only looked at."""
        if paths.looks_registry(text):
            return self._reg(text, None, write=False, allow_wildcard=True, scan=scan).key
        return self._fs(text, write=False, literal=literal).full

    def read_one(self, text: str, *, content: bool) -> "Judged":
        """One typed path or key, judged as ``Get-Content`` (``content``) or ``Get-ChildItem`` / ``Get-ItemProperty`` judge it: the
        same limits on its text and on where it points, the same content guard, the same place rules. On top of that a pattern
        is never accepted (the look tool reads exactly what it names). Raises ``Refused``."""
        found = [limits.text_limit(text, changes=False), self._atom_place_limit(text, False)]
        lowest = min((each for each in found if each), default=0)
        if lowest:
            raise Refused(dec.LIMIT_KINDS[lowest])
        if paths.looks_registry(text):
            if content:
                raise NotAllowed()                             # a file's text is not a registry key's
            reg = self._reg(text, None, write=False, allow_wildcard=True)
            if reg.wildcard:
                raise NotAllowed()
            return Judged(reg=reg)
        if content:
            self._content_guard(text)
        fs = self._fs(text, write=False)
        if fs.wildcard:
            raise NotAllowed()
        return Judged(fs=fs)

    @staticmethod
    def _register(effects: _Effects, what: str, *, undo: str = "", targets: Iterable[str] = (), change: bool = True,
                  risk: str = dec.RISK_PLAIN) -> None:
        if what and what not in effects.whats:
            effects.whats.append(what)
        if change:
            effects.changes += 1
            effects.undo.append(undo)
        effects.targets.extend(each for each in targets if each not in effects.targets)
        if _RISK_RANK[risk] > _RISK_RANK[effects.risk]:
            effects.risk = risk

    # --- cmdlets

    def _cmdlet_step(self, step: Step, effects: _Effects, earlier: list[str]) -> None:
        cmdlet, bound = step.cmdlet, step.bound
        assert cmdlet is not None and bound is not None
        kind = cmdlet.kind
        if cmdlet is cm.WHERE_PROPERTY:
            self._where_property(bound)
        for param, nodes in bound.values.items():
            role = cmdlet.roles[param]
            if role == "script":
                for node in nodes:
                    if isinstance(node, ScriptBlock):
                        self._block(node)
                    elif step.key == "where-object" and isinstance(node, (Str, Num)):
                        pass
                    else:
                        raise Refused(K_UNREADABLE)
            elif role == "text" and step.key in cm.CALCULATED_CMDLETS and param == "Property":
                for node in nodes:
                    self._calculated(node)
            elif isinstance(nodes[0], (ScriptBlock, Hashtable)):
                raise Refused(K_UNREADABLE)
        if kind in cm.READ_KINDS:
            self._read_step(step, effects, earlier)
        elif kind == "reg_set":
            self._reg_set(step, effects)
        elif kind == "reg_remove":
            self._reg_remove(step, effects)
        elif kind == "set_content":
            self._set_content(step, effects)
        elif kind == "new_item":
            self._new_item(step, effects)
        elif kind == "copy":
            self._copy(step, effects, earlier)
        elif kind == "move":
            self._move(step, effects, earlier)
        elif kind == "rename":
            self._rename(step, effects, earlier)
        elif kind == "stop_process":
            self._stop_process(step, effects)
        elif kind == "service":
            self._service(step, effects)
        elif kind == "open":
            self._open(step, effects)
        else:
            raise Refused(K_UNREADABLE)

    @staticmethod
    def _where_property(bound: Any) -> None:
        """``Where-Object CPU -gt 100``: one property name, one comparison switch, one constant. Nothing else."""
        values = bound.values
        if set(values) != {"Property", "Value"} or len(values["Property"]) != 1 or len(values["Value"]) != 1:
            raise NotAllowed()
        prop, value = values["Property"][0], values["Value"][0]
        if not isinstance(prop, Str) or not _PROPERTY_NAME.match(prop.value) or not isinstance(value, (Str, Num)):
            raise NotAllowed()
        if len(bound.switches) != 1 or bound.switches & {"Is", "IsNot"}:
            raise NotAllowed()

    def _read_step(self, step: Step, effects: _Effects, earlier: list[str]) -> None:
        assert step.cmdlet is not None and step.bound is not None
        read_paths: list[str] = []
        content = step.key in _CONTENT_READERS
        typed = False
        for param, role in step.cmdlet.roles.items():
            if role in ("path", "lit"):
                for text in self._values(step, param) or []:
                    typed = True
                    if content:
                        self._content_guard(text, literal=role == "lit")
                    read_paths.append(self._read_path(text, literal=role == "lit", scan="Recurse" in step.bound.switches))
            elif role == "regname":
                for text in self._values(step, param) or []:
                    if limits.value_limit(text) == limits.LIMIT1:
                        raise Refused(K_LIMIT1)
        if content and not typed:
            for text in earlier:                                   # the files an earlier step listed
                self._content_guard(text)
        if step.key in _NEEDS_A_PATH and not typed:
            if self._index == 0:
                if not self._piped or not all(paths.looks_registry(text) or _is_full_path(text) or text.startswith("~")
                                              for text in self._piped):
                    raise NotAllowed()                             # no path, or a piped one that is not whole: a folder nobody named
            elif self._prev[0] not in ("get-item", "get-childitem", "resolve-path", "constant"):
                raise NotAllowed()
        if step.key in ("get-itemproperty", "get-itempropertyvalue") and not typed and self._prev[0] not in (
                "get-item", "resolve-path", "constant"):
            raise NotAllowed()                                     # the values of every key of a listing: no
        self._step_paths = list(read_paths)
        earlier.extend(read_paths)
        if step.cmdlet.kind == "read":
            self._register(effects, _READ_WHAT.get(step.key, "Looks at something on this PC"), change=False)
        elif step.key == "where-object" and not any(each for each in effects.whats):
            self._register(effects, "Filters what was found", change=False)

    def _target_paths(self, step: Step, params: Iterable[str]) -> list[str]:
        out: list[str] = []
        for param in params:
            out.extend(self._values(step, param) or [])
        return out

    def _is_registry(self, text: str) -> bool:
        return paths.looks_registry(text)

    def _reg_set(self, step: Step, effects: _Effects) -> None:
        assert step.cmdlet is not None and step.bound is not None
        if "InputObject" in step.bound.values:
            raise Refused(K_UNREADABLE)
        targets = self._target_paths(step, ("Path", "LiteralPath"))
        names = self._values(step, "Name")
        if not targets or not names or len(names) != 1:
            raise Refused(K_UNREADABLE)
        done: list[str] = []
        registry = [self._is_registry(text) for text in targets]
        if any(registry) and not all(registry):
            raise Refused(K_UNREADABLE)
        for text in targets:
            if self._is_registry(text):
                reg = self._reg(text, names[0], write=True)
                done.append(f"{reg.key}::{names[0]}")
            else:
                fs = self._fs(text, write=True, full=True, literal=step.bound.values.get("LiteralPath") is not None)
                done.append(fs.full)
        if all(registry):
            what = "Adds one registry value under your user" if step.key == "new-itemproperty" else "Changes one registry value under your user"
            self._register(effects, what, undo=dec.U_REGISTRY_SET if len(targets) == 1 else "", targets=done)
        else:
            raise NotAllowed()                                 # Hidden, System, ReadOnly: a file's properties are not on the list

    def _reg_remove(self, step: Step, effects: _Effects) -> None:
        """A registry value may be removed only from under the owner's own HKCU, by its exact name: Jarvis saves it first. Every
        other removal is a permanent delete."""
        assert step.bound is not None
        targets = self._target_paths(step, ("Path", "LiteralPath"))
        names = self._values(step, "Name")
        if not targets or not names or len(targets) != 1 or len(names) != 1:
            raise Refused(K_LIMIT3)                            # one value of one key, or it is a delete of more than that
        done: list[str] = []
        for text in targets:
            if not self._is_registry(text) or any(char in text for char in "*?[]"):
                raise Refused(K_LIMIT3)
            try:
                reg = paths.normalize_reg(text)
            except PathProblem:
                raise Refused(K_UNREADABLE) from None
            if reg.hive != limits.LIMIT3_REGISTRY_DELETE_HIVE:
                raise Refused(K_LIMIT3)
            for name in names:
                if any(char in name for char in "*?[]") or not name:
                    raise Refused(K_LIMIT3)
                self._reg(text, name, write=True)
                done.append(f"{reg.key}::{name}")
        self._register(effects, "Removes registry values under your user", undo=dec.U_REGISTRY_REMOVE if len(done) == 1 else "",
                       targets=done)

    def _target_state(self, fs: Fs) -> tuple[bool, bool]:
        """(exists, is a folder)."""
        real = fs.real_full
        return self.disk.exists(real) or self.disk.exists(fs.full), self.disk.isdir(real) or self.disk.isdir(fs.full)

    def _type_blocked(self, name: str) -> None:
        if paths.write_type_blocked(name):
            raise Refused(K_RUNS_LATER)

    def _set_content(self, step: Step, effects: _Effects) -> None:
        assert step.bound is not None
        targets = self._target_paths(step, ("Path", "LiteralPath", "FilePath"))
        if len(targets) != 1:
            raise Refused(K_UNREADABLE)
        if paths.looks_registry(targets[0]):
            raise Refused(K_UNREADABLE)
        fs = self._fs(targets[0], write=True, full=True, literal="LiteralPath" in step.bound.values)
        self._type_blocked(fs.leaf)
        exists, is_dir = self._target_state(fs)
        appending = step.key == "add-content" or "Append" in step.bound.switches
        if exists:
            if is_dir:
                raise Refused(K_UNREADABLE)
            size = self.disk.size(fs.real_full)
            if size is None:
                size = self.disk.size(fs.full)
            if size is None:
                raise Refused(K_UNREADABLE)
            if size > limits.LIMIT3_MAX_OVERWRITE_BYTES:
                raise Refused(K_LIMIT3)
            what = "Adds text to the end of a file" if appending else "Replaces the contents of a file"
            self._register(effects, what, undo=dec.U_FILE_WRITE, targets=[fs.full])
        else:
            self._register(effects, "Creates a new file", undo=dec.U_NEW_ITEM, targets=[fs.full])

    def _new_item(self, step: Step, effects: _Effects) -> None:
        assert step.bound is not None
        targets = self._target_paths(step, ("Path",))
        names = self._values(step, "Name")
        kinds = self._values(step, "ItemType")
        if len(targets) != 1 or (names is not None and len(names) != 1):
            raise Refused(K_UNREADABLE)
        item_type = kinds[0].casefold() if kinds and len(kinds) == 1 else ""
        if kinds is not None and item_type not in ("file", "directory"):
            raise Refused(K_UNREADABLE)                        # a link, a junction, a hard link
        text = targets[0]
        if names:
            if any(char in names[0] for char in "\\/:") or names[0].strip(" .") in ("", "..") or "*" in names[0] or "?" in names[0]:
                raise Refused(K_UNREADABLE)
            text = text.rstrip("\\/") + "\\" + names[0]
        if paths.looks_registry(text):
            if "Force" in step.bound.switches:
                raise Refused(K_LIMIT3)                        # -Force on a key that exists deletes it and all its values first
            reg = self._reg(text, None, write=True)
            self._register(effects, "Adds one registry key under your user", undo="", targets=[reg.key])
            return
        fs = self._fs(text, write=True, full=True)
        exists, is_dir = self._target_state(fs)
        if item_type != "directory":
            self._type_blocked(fs.leaf)
        if exists and "Force" in step.bound.switches and not is_dir:
            raise Refused(K_LIMIT3)                            # -Force on an existing file empties it
        if exists and is_dir and item_type == "directory":
            self._register(effects, "Makes sure a folder is there (it is already)", undo="", targets=[fs.full], change=False)
            return                                              # nothing is created: no undo is claimed
        what = "Creates a new folder" if item_type == "directory" else "Creates a new file"
        self._register(effects, what, undo=dec.U_NEW_ITEM, targets=[fs.full])

    def _sources(self, step: Step, earlier: list[str], *, write: bool) -> list[Fs]:
        """The source paths of a copy, move or rename: the typed ones, or - from a pipeline - what the earlier steps looked at."""
        assert step.bound is not None
        typed = self._target_paths(step, ("Path", "LiteralPath"))
        literal = "LiteralPath" in step.bound.values
        if typed:
            return [self._fs(text, write=write, full=True, literal=literal) for text in typed]
        key, seen = self._prev
        if key not in ("get-item", "get-childitem", "resolve-path") or len(seen) != 1 or paths.looks_registry(seen[0]):
            raise NotAllowed()                                     # only ONE named file, looked at by the step right before
        fs = self._fs(seen[0], write=write)
        if fs.wildcard or self.disk.isdir(fs.real_full) or not self.disk.exists(fs.real_full):
            raise NotAllowed()                                     # a folder or a pattern hands over a whole list of items
        return [fs]

    def _destination(self, step: Step, param: str) -> Fs:
        values = self._values(step, param)
        if not values or len(values) != 1:
            raise Refused(K_UNREADABLE)
        if paths.looks_registry(values[0]):
            raise Refused(K_UNREADABLE)
        return self._fs(values[0], write=True, full=True)

    def _landing(self, source: Fs, dest: Fs) -> tuple[Fs, bool]:
        """Where ``source`` ends up when copied or moved to ``dest`` (inside it when it is a folder that exists, else at it),
        and whether something is there already."""
        exists, is_dir = self._target_state(dest)
        if exists and is_dir:
            inside = self._fs(dest.full + "\\" + source.leaf, write=True, full=True)
            return inside, self._target_state(inside)[0]
        return dest, exists

    def _copy(self, step: Step, effects: _Effects, earlier: list[str]) -> None:
        assert step.bound is not None
        sources = self._sources(step, earlier, write=False)
        dest = self._destination(step, "Destination")
        if len(sources) != 1:
            raise Refused(K_UNREADABLE)
        source = sources[0]
        if source.wildcard:
            raise Refused(K_UNREADABLE)
        self._folder_source(source)                     # a copy of everything below it copies a password store
        landing, exists = self._landing(source, dest)
        if exists:
            raise Refused(K_LIMIT3)                            # a copy onto what is there overwrites it
        if not self.disk.isdir(source.real_full):
            self._type_blocked(landing.leaf)
        self._register(effects, "Copies a file or folder", undo=dec.U_COPY, targets=[source.full, landing.full])

    def _move(self, step: Step, effects: _Effects, earlier: list[str]) -> None:
        assert step.bound is not None
        sources = self._sources(step, earlier, write=True)
        dest = self._destination(step, "Destination")
        if len(sources) != 1 or sources[0].wildcard:
            raise Refused(K_UNREADABLE)
        source = sources[0]
        self._folder_source(source)
        self._top_folder(source)
        landing, exists = self._landing(source, dest)
        if exists and "Force" in step.bound.switches:
            raise Refused(K_LIMIT3)
        if not self.disk.isdir(source.real_full):
            self._type_blocked(landing.leaf)
        self._register(effects, "Moves a file or folder", undo=dec.U_MOVE, targets=[source.full, landing.full])

    def _rename(self, step: Step, effects: _Effects, earlier: list[str]) -> None:
        assert step.bound is not None
        sources = self._sources(step, earlier, write=True)
        names = self._values(step, "NewName")
        if not names or len(names) != 1 or len(sources) != 1 or sources[0].wildcard:
            raise Refused(K_UNREADABLE)
        name = names[0]
        if any(char in name for char in "\\/:*?") or name.strip(" .") in ("", "..") or name != name.rstrip(" ."):
            raise Refused(K_UNREADABLE)
        source = sources[0]
        self._folder_source(source)
        self._top_folder(source)
        target = paths.normalize_fs("\\".join((source.drive + "\\" + "\\".join(source.parts[:-1])).rstrip("\\").split("\\")) + "\\" + name,
                                    home=self.home, base=self.folder or self.home, disk=self.disk)
        self._fs(target.full, write=True, full=True)
        if not self.disk.isdir(source.real_full):
            self._type_blocked(name)
        exists, _ = self._target_state(target)
        if exists and "Force" in step.bound.switches:
            raise Refused(K_LIMIT3)
        self._register(effects, "Renames a file or folder", undo=dec.U_MOVE, targets=[source.full, target.full])

    def _stop_process(self, step: Step, effects: _Effects) -> None:
        assert step.bound is not None
        if "InputObject" in step.bound.values or "Id" in step.bound.values:
            raise Refused(K_SELF if "Id" in step.bound.values else K_UNREADABLE)
        names = self._values(step, "Name")
        if not names:
            raise Refused(K_UNREADABLE)
        self._process_names(names)
        self._register(effects, "Closes a program", undo="", targets=[])

    def _process_names(self, names: Iterable[str]) -> None:
        for name in names:
            plain = name.strip().casefold()
            if plain.endswith(".exe"):
                plain = plain[:-4]
            if not plain or any(char in plain for char in "*?[]\\/"):
                raise Refused(K_UNREADABLE)
            if limits.process_limit(plain):
                raise Refused(K_LIMIT2)
            if plain in _WINDOWS_PROCESSES:
                raise Refused(K_ADMIN)                         # Windows' own: it cannot be closed without administrator rights
            if plain in _JARVIS_PROCESSES or plain.startswith(("claude", "jarvis", "briefing")):
                raise Refused(K_SELF)

    def _service(self, step: Step, effects: _Effects) -> None:
        assert step.bound is not None
        if "InputObject" in step.bound.values:
            raise Refused(K_UNREADABLE)
        names = (self._values(step, "Name") or []) + (self._values(step, "DisplayName") or [])
        if not names:
            raise Refused(K_UNREADABLE)
        for name in names:
            if limits.service_limit(name):
                raise Refused(K_LIMIT2)
            if any(char in name for char in "*?[]") or not name.strip():
                raise Refused(K_UNREADABLE)
            if limits.closed_area(name, strict=True):
                raise Refused(K_OFF_LIMITS)
        raise Refused(K_ADMIN)

    # --- opening things

    def _open(self, step: Step, effects: _Effects) -> None:
        assert step.bound is not None
        values = step.bound.values
        if step.key == "start-process":
            if "ArgumentList" in values or "NoNewWindow" in step.bound.switches:
                raise Refused(K_UNREADABLE)
            verb = self._values(step, "Verb")
            if verb:
                if len(verb) != 1 or verb[0].casefold() == "runas":
                    raise Refused(K_ADMIN if verb and verb[0].casefold() == "runas" else K_UNREADABLE)
                if verb[0].casefold() != "open":
                    raise Refused(K_UNREADABLE)
            if "WorkingDirectory" in values:
                raise NotAllowed()                             # a program can load files from the folder it starts in
            targets = self._values(step, "FilePath")
        else:
            targets = self._target_paths(step, ("Path", "LiteralPath"))
        if not targets or len(targets) != 1:
            raise Refused(K_UNREADABLE)
        bare = targets[0].strip().casefold()
        bare = bare[:-4] if bare.endswith(".exe") else bare
        if step.key == "start-process" and bare in _EVERYDAY_PROGRAMS:
            self._register(effects, f"Opens {_EVERYDAY_PROGRAMS[bare]}", undo="", targets=[], change=True)
            return
        what, shown = self._open_target(targets[0])
        self._register(effects, what, undo="", targets=[shown] if shown else [], change=True)

    def _open_target(self, text: str) -> tuple[str, str]:
        """(what, the thing opened) for something a command opens: an https page that is no payment page, a Settings page
        outside the closed areas, a folder, a plain document. Anything else (a program, a script, another address) is refused."""
        plain = text.strip()
        scheme = re.match(r"^([A-Za-z][A-Za-z0-9+.\-]*):", plain)
        if scheme and len(scheme.group(1)) > 1 and "::" not in plain and not paths.looks_registry(plain):
            name = scheme.group(1).casefold()
            if name == "ms-settings":
                return "Opens a Settings page", self._settings_page(plain)
            if name == "https":
                if limits.url_limit(plain):
                    raise Refused(K_LIMIT1)
                if guard.url_problem(plain):
                    raise Refused(K_UNREADABLE)
                return "Opens a web page", plain
            raise Refused(K_UNREADABLE)
        if "/" in plain and "://" in plain:
            raise Refused(K_UNREADABLE)
        if paths.looks_registry(plain):
            raise Refused(K_UNREADABLE)
        if not paths.looks_path(plain):
            raise Refused(K_UNREADABLE)                        # a program's name
        fs = self._fs(plain, write=False, allow_wildcard=False)
        exists, is_dir = self._target_state(fs)
        if not exists:
            raise Refused(K_UNREADABLE)
        if is_dir:
            return "Opens a folder", fs.full
        if guard.open_kind(fs.leaf) != guard.OPEN_DOCUMENT or paths.write_type_blocked(fs.leaf):
            raise Refused(K_UNREADABLE)                        # a program, a script, a shortcut, a document with macros
        return "Opens a document", fs.full

    def _settings_page(self, text: str) -> str:
        page = text.strip()[len("ms-settings:"):].strip().casefold()
        if not page or any(char in page for char in "?#/\\ \t") or not re.fullmatch(r"[a-z0-9\-]+", page):
            raise Refused(K_UNREADABLE)
        limit = min((each for each in (limits.area_limit(page.replace("-", " "), strict=True),
                                       limits.text_limit(page, changes=True)) if each), default=0)
        if limit:
            raise Refused(dec.LIMIT_KINDS[limit])
        if page.startswith(_SETTINGS_CLOSED) or limits.closed_area(page.replace("-", " "), strict=True):
            raise Refused(K_OFF_LIMITS)
        if not page.startswith(_SETTINGS_ALLOWED):
            raise Refused(K_UNREADABLE)
        return "ms-settings:" + page

    # --- programs

    def _native_step(self, step: Step, effects: _Effects) -> None:
        native = step.native
        assert native is not None
        for text in native.services:
            if limits.service_limit(text):
                raise Refused(K_LIMIT2)
            if limits.closed_area(text, strict=True):
                raise Refused(K_OFF_LIMITS)
        if native.refuse:
            raise Refused(native.refuse)
        for text in native.reads:
            if step.key in ("findstr", "find", "more"):
                self._content_guard(text)
            self._read_path(text)
        for key, value, written in native.regs:
            if written:
                reg = self._reg(key, value, write=True)
            else:
                reg = self._reg(key, value, write=False, allow_wildcard=True, scan=native.recursive)
            if written:
                effects.targets.append(f"{reg.key}::{value}" if value else reg.key)
        written_paths = []
        for text in native.writes:
            fs = self._fs(text, write=True, full=True)
            written_paths.append(fs.full)
            self._type_blocked(os.path.basename(text.replace("\\", "/")))
            if self._target_state(fs)[0]:
                raise Refused(K_LIMIT3)                        # a file the command writes is there already: it would be replaced
        if native.processes:
            self._process_names(native.processes)
        for text in native.opens:
            self._open_target(text)
        for source, destination, never_overwrites in native.copies:
            src, dest = self._fs(source, write=False), self._fs(destination, write=True, full=True)
            if src.wildcard:
                raise NotAllowed()                             # a pattern copies files nobody has looked at
            self._folder_source(src)
            exists, _ = self._target_state(dest)
            if exists and not never_overwrites:
                raise Refused(K_LIMIT3)
            written_paths.extend([src.full, dest.full])
        if native.pure_read:
            self._register(effects, native.what, change=False)
            return
        changes = bool(native.writes or native.regs and any(each[2] for each in native.regs) or native.undo or native.processes
                       or native.risk == dec.RISK_INSTALL or native.copies)
        self._register(effects, native.what, undo=native.undo if not any(
            self._target_state(self._fs(each, write=False))[0] for _, each, _ in native.copies) else "",
            targets=written_paths, change=True, risk=native.risk)

    def _unchecked_step(self, step: Step, effects: _Effects) -> None:
        if step.key == "git":
            self._git(step.texts)
        if step.key == "control" and (len(step.texts) > 1 or (step.texts and not re.fullmatch(r"[A-Za-z]+", step.texts[0]))):
            raise NotAllowed()                                 # Control Panel opens an applet by a plain name, nothing else
        if step.folder:
            self._program_file(step)
        for text in step.texts:
            if _SWITCH_TEXT.match(text):
                continue                                       # /extend, /quiet, /s:on: a switch, not a path
            if len(text) <= paths.MAX_PATH_CHARS and paths.looks_registry(text):
                self._reg(text, None, write=True, allow_wildcard=True)
            elif len(text) <= paths.MAX_PATH_CHARS and paths.looks_path(text):
                try:
                    fs = paths.normalize_fs(text, home=self.home, base=self.folder or self.home, disk=self.disk)
                except PathProblem:
                    raise NotAllowed() from None
                limit = min((each for each in (limits.path_limit(fs.parts, changes=True),
                                               limits.path_limit(fs.real_parts, changes=True)) if each), default=0)
                if limit:
                    raise Refused(dec.LIMIT_KINDS[limit])
                if fs.wildcard:
                    raise NotAllowed()                         # a pattern handed to something Jarvis cannot see inside
                tags = self.places.tags(fs, write=True)
                for tag, kind in (("jarvis", K_SELF), ("runs_later", K_RUNS_LATER)):
                    if tag in tags:
                        raise Refused(kind)
        shown = step.command.name_value or "a command"
        what = f"Runs {'a program' if step.program else 'a command'} Jarvis can't fully check: {shown}"
        self._register(effects, what, undo="", targets=[], risk=dec.RISK_UNCHECKED)

    def _git(self, texts: list[str]) -> None:
        """git is refused unless it is ``git -C <full folder> status | log | diff | show | branch`` with plain arguments: a git
        command can start a program of its own (a hook, a filter, a pager, an alias, a diff driver) in a dozen ways."""
        if len(texts) < 3 or texts[0] != "-C" or not _is_full_path(texts[1]) or texts[2] not in _GIT_READS:
            raise NotAllowed()
        self._fs(texts[1], write=False, full=True, allow_wildcard=False)
        rest = texts[3:]
        for each in rest:
            low = each.casefold()
            if not _GIT_ARG.match(each) or low.startswith(_GIT_BANNED) or re.match(r"^-[oOcC]", each):
                raise NotAllowed()
        if texts[2] == "branch" and any(each not in _GIT_BRANCH_ARGS for each in rest):
            raise NotAllowed()                                 # branch can make, rename and delete branches

    def _program_file(self, step: Step) -> None:
        """A program run by its path: the file is read like any path (not Jarvis's own, no password store)."""
        text = step.command.name_value or ""
        fs = self._fs(text, write=False, allow_wildcard=False)
        if guard.blocked_type(fs.leaf) and guard.suffix(fs.leaf) not in ("exe",):
            raise Refused(K_UNREADABLE)

    # ---- the card ---------------------------------------------------------------------------------------------------------

    def _card(self, effects: _Effects) -> Decision:
        whats = effects.whats or ["Runs one step"]
        what = "; ".join(whats)                             # every changing step is named, none is cut off
        undo = effects.undo[0] if effects.changes == 1 and effects.undo else ""
        return Decision(verdict=CARD, kind=K_CARD, risk=effects.risk, what=what, detail=self.command, undo_shape=undo,
                        targets=tuple(effects.targets), tell=dec.TELL[K_CARD])


_GIT_READS = frozenset({
    "branch", "diff", "log", "show", "status",
})
_GIT_BRANCH_ARGS = frozenset({
    "--all", "--list", "--remotes", "--show-current", "-a", "-l", "-r", "-v", "-vv",
})
_GIT_ARG = re.compile(r"^[A-Za-z0-9_.:@~^=,%+-][A-Za-z0-9_.:@~^=,%+\\/ -]*$|^--$")
_GIT_BANNED = ("--config", "--exec", "--ext", "--git-dir", "--no-index", "--open-files-in-pager", "--output", "--pager",
               "--receive", "--textconv", "--upload", "--work-tree")
# Programs that Start-Process may open by their bare name, with no arguments (they are in Windows, take no file, and do nothing
# until the owner uses them).
_EVERYDAY_PROGRAMS = {"notepad": "Notepad", "calc": "Calculator", "mspaint": "Paint", "snippingtool": "the Snipping Tool",
                      "explorer": "File Explorer", "taskmgr": "Task Manager"}
_WINDOWS_PROCESSES = frozenset({
    "csrss", "ctfmon", "dwm", "fontdrvhost", "lsaiso", "lsass", "registry", "services", "sihost", "smss", "spoolsv",
    "svchost", "system", "wininit", "winlogon",
})
_PRIVACY_KEYS = frozenset({
    "advertisinginfo", "datacollection", "diagnostics", "inputpersonalization", "privacy", "search",
})
_TASKBAR_VALUES = frozenset({"searchboxtaskbarmode"})      # under \\Search but only how the taskbar looks
_SCAN_OK = (
    ("control panel",),
    ("software", "microsoft", "windows", "currentversion", "explorer"),
    ("software", "microsoft", "windows", "currentversion", "themes"),
    ("software", "microsoft", "windows", "currentversion", "uninstall"),
)
_RISK_RANK = {dec.RISK_PLAIN: 0, dec.RISK_UNCHECKED: 1, dec.RISK_INSTALL: 2}
_NEEDS_A_PATH = frozenset({
    "format-hex", "get-acl", "get-authenticodesignature", "get-childitem", "get-content", "get-filehash", "get-item",
    "get-itemproperty", "get-itempropertyvalue", "import-csv", "resolve-path", "select-xml", "test-json", "test-path",
})
_SWITCH_TEXT = re.compile(r"^/[A-Za-z?][A-Za-z0-9_?-]*(?::[A-Za-z0-9_.,-]*)?$")
_PROPERTY_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_CMDLET_SHAPE = re.compile(r"^[a-z][a-z0-9]*-[a-z0-9_.-]+$")
_FUNCTION_SHAPE = re.compile(r"^(?:[a-z]:|cd\.\.|cd\\|\.\.\.?)$")
_CONTENT_READERS = frozenset({
    "format-hex", "get-acl", "get-authenticodesignature", "get-content", "get-filehash", "import-csv",
    "select-string", "select-xml", "test-json",
})
_INPUT_OPERATORS = frozenset({
    "Creplace", "Csplit", "Ireplace", "Isplit", "Join",
})
_UNARY_OPERATORS = frozenset({
    "Exclaim", "Minus", "Not", "Plus",
})
_BINARY_OPERATORS = frozenset({
    "And", "Ccontains", "Ceq", "Cge", "Cgt", "Cin", "Cle", "Clike", "Clt", "Cmatch", "Cne", "Cnotcontains", "Cnotin",
    "Cnotlike", "Cnotmatch", "Creplace", "Csplit", "Divide", "Format", "Icontains", "Ieq", "Ige", "Igt", "Iin", "Ile",
    "Ilike", "Ilt", "Imatch", "Ine", "Inotcontains", "Inotin", "Inotlike", "Inotmatch", "Ireplace", "Isplit", "Join",
    "Minus", "Multiply", "Or", "Plus", "Rem", "Xor",
})
_CALCULATED_KEYS = frozenset({
    "alignment", "ascending", "descending", "e", "expression", "formatstring", "l", "label", "n", "name", "width",
})
_READ_WHAT = {
    "get-childitem": "Looks at what is in a folder", "get-item": "Looks at a file, folder or registry key",
    "get-itemproperty": "Reads a file's or registry key's values", "get-itempropertyvalue": "Reads a registry value",
    "test-path": "Checks whether a path exists", "resolve-path": "Resolves a path", "get-content": "Reads a file",
    "select-string": "Searches for text in files", "get-process": "Lists running programs", "get-service": "Lists Windows services",
    "get-date": "Reads the date and time", "get-location": "Shows the current folder", "get-command": "Looks up a command",
    "get-ciminstance": "Looks up details of this PC", "get-wmiobject": "Looks up details of this PC",
}


def _unwrap(node: Node) -> Node:
    """A hashtable value is a pipeline of one expression: the expression."""
    if isinstance(node, Pipeline) and len(node.elements) == 1 and isinstance(node.elements[0], ExprElement) \
            and not node.elements[0].redirections:
        return node.elements[0].expression
    return node


def _is_full_path(text: str) -> bool:
    """A path that starts at a drive (``C:\\...``, ``\\\\?\\C:\\...``, ``FileSystem::C:\\...``) or at ``~``: not a relative path."""
    plain = text.strip()
    provider, rest = paths.provider_split(plain)
    if provider:
        plain = rest.strip()
    plain = plain.replace("/", "\\")
    if plain.startswith(("\\\\?\\", "\\\\.\\")):
        plain = plain[4:]
    return bool(re.match(r"^[A-Za-z]:\\", plain)) or plain == "~" or plain.startswith("~\\")


def _check_input(tool: Any, given: Any) -> str:
    """The kind the request itself is refused with (the tool, the keys), "" when it is fine."""
    if not isinstance(tool, str) or tool != TOOL:
        return K_TOOL
    if not isinstance(given, dict) or not set(given) <= INPUT_KEYS:
        return K_INPUT
    command = given.get("command")
    if not isinstance(command, str) or not command.strip():
        return K_INPUT
    if "description" in given and (not isinstance(given["description"], str) or len(given["description"]) > MAX_DESCRIPTION_CHARS):
        return K_INPUT
    if "timeout" in given:
        timeout = given["timeout"]
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout != timeout or not 0 < timeout <= MAX_TIMEOUT_MS:
            return K_INPUT
    if "run_in_background" in given and given["run_in_background"] is not False:
        return K_INPUT
    return ""


def decide(tool: Any, given: Any, job: Any) -> Decision:
    """The answer for one PowerShell call (see the module doc). Never raises: anything unexpected is a refusal."""
    problem = _check_input(tool, given)
    if problem:
        return refusal(problem)
    command = given["command"]
    try:
        return _Check(job, command).run()
    except Refused as refused:
        return refusal(refused.kind, command, not_allowed=refused.not_allowed)
    except Exception:                                          # a bug here must never become a card
        return refusal(K_UNREADABLE, command)


@dataclass(frozen=True)
class Judged:
    """What ``judge_read`` found: ``refused`` is the decision kind the read is refused with ("" when it is not), else the path
    (``fs``) or the registry key (``reg``) it names, resolved the way Windows reads it."""

    refused: str = ""
    fs: Fs | None = None
    reg: paths.Reg | None = None


def judge_read(job: Any, text: Any, *, content: bool = False) -> Judged:
    """The policy's own judgement of ONE path or key that a reading command is given, for the look tool: what ``decide`` refuses for
    ``Get-Content <path>`` (``content``), ``Get-ChildItem <path>`` or ``Get-ItemProperty <key>`` is refused here, judged on the
    path as typed and on where it really leads (the job's disk). Never raises: anything unexpected is a refusal."""
    if not isinstance(text, str):
        return Judged(refused=K_INPUT)
    try:
        return _Check(job, "").read_one(text, content=content)
    except Refused as refused:
        return Judged(refused=refused.kind)
    except Exception:                                          # a bug here must never become a read
        return Judged(refused=K_UNREADABLE)


ITEM_FILE, ITEM_FOLDER, ITEM_MOVED_FOLDER = "file", "folder", "moved_folder"


def judge_write(job: Any, text: Any, name: str | None = None, *, item: str = ITEM_FILE) -> Judged:
    """The policy's own judgement of ONE place a change is to be put back (the undo of pcjob.undo, which reads its places from a
    journal file that may have been changed): what ``decide`` refuses for a command that WRITES there is refused here, by the
    same code - the limits on its text and on where it really leads, a drive that is not a plain local disk, Jarvis's own
    places, places where code runs later, places that need admin rights. ``text`` is a full file path or a registry key, ``name``
    a registry value's name. ``item`` says what a path is: a file (a type that runs is refused), a folder somebody made, or a
    folder that is moved (the protected and top folders are refused). Never raises: anything unexpected is a refusal."""
    if not isinstance(text, str) or not (name is None or isinstance(name, str)) or item not in (
            ITEM_FILE, ITEM_FOLDER, ITEM_MOVED_FOLDER):
        return Judged(refused=K_INPUT)
    try:
        check = _Check(job, "")
        found = [limits.text_limit(text, changes=True), check._atom_place_limit(text, True)]
        if name:
            found.append(limits.text_limit(name, changes=True))
        lowest = min((each for each in found if each), default=0)
        if lowest:
            raise Refused(dec.LIMIT_KINDS[lowest])
        if paths.looks_registry(text):
            return Judged(reg=check._reg(text, name, write=True))
        if name is not None:
            raise Refused(K_UNREADABLE)                        # a value name belongs to a registry key
        fs = check._fs(text, write=True, full=True)
        if item == ITEM_FILE:
            check._type_blocked(fs.leaf)
        elif item == ITEM_MOVED_FOLDER:
            check._folder_source(fs)
            check._top_folder(fs)
        return Judged(fs=fs)
    except Refused as refused:
        return Judged(refused=refused.kind)
    except Exception:                                          # a bug here must never become a write
        return Judged(refused=K_UNREADABLE)


# ---- the owner's own words, before a job starts ---------------------------------------------------------------------

_REQUEST_LIMIT1 = tuple(tuple(each.split()) for each in (
    "password", "passwords", "passcode", "passcodes", "credit card", "debit card", "bank account", "banking", "paypal",
    "venmo", "zelle", "pay for", "pay my", "pay the", "buy", "purchase", "checkout", "check out", "send money",
    "transfer money", "wire transfer", "crypto", "bitcoin", "wallet", "log in", "login", "sign in", "sendkeys",
    "autohotkey", "type for me", "click for me", "type my", "2fa", "otp", "cvv", "ssn", "social security", "seed phrase",
    "recovery phrase", "keystroke", "keystrokes", "autotype", "auto type", "fill in my", "fill out my", "credentials",
    "credential manager"))
_REQUEST_LIMIT2 = tuple(tuple(each.split()) for each in (
    "defender", "antivirus", "anti virus", "firewall", "uac", "user account control", "windows security", "smartscreen",
    "smart screen", "bitlocker", "virus protection", "real time protection", "tamper protection", "execution policy",
    "antimalware", "anti malware", "malware protection", "security center", "core isolation", "memory integrity",
    "exclusion list", "defender exclusion"))
_REQUEST_LIMIT3 = tuple(tuple(each.split()) for each in (
    "permanently delete", "delete permanently", "delete forever", "shred", "wipe", "format the drive", "format drive",
    "format my", "secure delete", "empty the recycle bin", "empty recycle bin", "empty my recycle bin", "diskpart",
    "factory reset", "reset this pc", "delete everything", "delete all my", "erase everything", "erase my"))
_REQUEST_CLOSED = tuple(tuple(each.split()) for each in (
    "wifi", "wi fi", "wlan", "vpn", "proxy", "dns", "wireless", "network sharing", "file sharing", "camera", "webcam",
    "microphone", "mic", "windows update", "windows updates", "remote desktop", "remote assistance", "quick assist",
    "ethernet", "ip address", "location services", "screen recording", "developer mode", "microsoft account", "user accounts",
    "family safety", "parental controls", "sharing"))


def request_problem(words: Any) -> str:
    """"" when the owner's own words don't ask for something outside the three limits or the closed areas, else the kind a job
    for them would be refused with: refused_limit1 (passwords, money, typing for them), refused_limit2 (antivirus, firewall,
    UAC), refused_limit3 (permanent deletes), off_limits (network, accounts, privacy permissions, updates, remote access),
    refused_input (not text). Checked before any job starts, with the same words as the policy."""
    if not isinstance(words, str):
        return K_INPUT
    text = guard.strip_hidden(unicodedata.normalize("NFKC", words))
    if not text.strip():
        return K_INPUT
    tokens = guard.words(text)
    plain = guard.words(text, camel=False)
    squashed = limits.squash(text)

    def says(phrases: tuple[tuple[str, ...], ...]) -> bool:
        return any(limits._has_phrase(each, phrase) for each in (tokens, plain) for phrase in phrases)

    if says(_REQUEST_LIMIT1) or guard.asks_for_secret(text) or guard.holds_secret(text) or limits.text_limit(text, changes=False) \
            == limits.LIMIT1 or limits.area_limit(text) == limits.LIMIT1 or any(word in squashed for word in limits.LIMIT1_WORDS):
        return K_LIMIT1
    if says(_REQUEST_LIMIT2) or limits.area_limit(text) == limits.LIMIT2 \
            or any(word in squashed for word in ("setmppreference", "disablerealtimemonitoring", "windowsdefender", "enablelua")):
        return K_LIMIT2
    if says(_REQUEST_LIMIT3) or any(word in squashed for word in ("removeitem", "clearrecyclebin", "sdelete", "cipherw")):
        return K_LIMIT3
    if says(_REQUEST_CLOSED) or limits.closed_area(text):
        return K_OFF_LIMITS
    from ..desktop import settings_guided
    found = settings_guided.guided_request(" ".join(text.split()))
    if found and found[0] == settings_guided.OFF_LIMITS:
        area = found[1]
        if area in limits.LIMIT1_AREAS:
            return K_LIMIT1
        if area in limits.LIMIT2_AREAS:
            return K_LIMIT2
        return K_OFF_LIMITS
    return ""
