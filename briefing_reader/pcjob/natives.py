"""The programs Windows ships (and winget, msiexec ...) read by their OWN syntax (PLAN-full-access section 3b): ``reg add``,
``sc stop``, ``powercfg /change``, ``winget install``. ``read_native(tool, args)`` turns a program's name and text arguments
into a ``Native``: what it reads, writes, opens, stops or changes, in Jarvis's plain words, or a refusal kind. The policy then
runs the same place, limit and admin checks it runs for a cmdlet.

``None`` means "a program Jarvis does not know": the policy marks its card "Jarvis can't fully check this one". Every program
named here is read for its limits first (limits.native_limit); this module adds what is NOT a hard limit: what needs admin, what
runs later, what is a closed area, what is an install, and which forms are only a read.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from . import decision as dec
from .limits import name_key

NATIVE_NAMES = frozenset({
    "assoc", "bcdedit", "cipher", "driverquery", "explorer", "find", "findstr", "fsutil", "ftype", "getmac",
    "hostname", "icacls", "ipconfig", "more", "msiexec", "mstsc", "net", "net1", "netsh", "powercfg", "reg",
    "robocopy", "sc", "schtasks", "setx", "systeminfo", "takeown", "taskkill", "tasklist", "whoami", "winget", "wmic",
    "xcopy",
})


@dataclass(frozen=True)
class Native:
    what: str
    risk: str = dec.RISK_PLAIN
    refuse: str = ""                       # a kind of decision.KINDS: the form is refused
    undo: str = ""
    reads: tuple[str, ...] = ()            # file paths read or listed
    writes: tuple[str, ...] = ()           # file paths written (a full path is needed)
    regs: tuple[tuple[str, str | None, bool], ...] = ()   # (key as typed, value name or None, written?)
    services: tuple[str, ...] = ()
    processes: tuple[str, ...] = ()
    opens: tuple[str, ...] = ()
    copies: tuple[tuple[str, str, bool], ...] = ()        # (source, destination, never overwrites)
    packages: tuple[str, ...] = ()         # the names a winget / msi command is about
    pure_read: bool = False
    recursive: bool = False                # a registry query that looks below the key (/s) or searches it (/f)

    def __repr__(self) -> str:
        return "Native()"


def _refuse(kind: str) -> Native:
    return Native(what="", refuse=kind)


def _sub(args: Sequence[str]) -> tuple[str, list[str]]:
    """The first argument without its ``/`` or ``-``, lower-cased, and the rest."""
    if not args:
        return "", []
    return str(args[0]).strip().casefold().lstrip("/-"), [str(each) for each in args[1:]]


_SWITCH_RE = re.compile(r"^[/-]{1,2}([A-Za-z?][A-Za-z0-9_+?-]*)(?:[:=](.*))?$", re.DOTALL)


def _switch(arg: str) -> tuple[str, str]:
    """(name, value) of a ``/name:value`` or ``-name=value`` argument, name lower-cased; ("", the text) for a plain argument."""
    text = str(arg).strip()
    match = _SWITCH_RE.match(text)
    if match:
        return match.group(1).casefold(), match.group(2) or ""
    return "", text


# ---- reg ------------------------------------------------------------------------------------------------------------------

_REG_QUERY_SWITCHES = frozenset({
    "c", "d", "e", "f", "k", "reg", "s", "se", "t", "v", "ve",
})
_REG_QUERY_VALUES = frozenset({
    "f", "se", "t", "v",
})
_REG_ADD_SWITCHES = frozenset({
    "d", "f", "reg", "t", "v", "ve",
})
_REG_ADD_VALUES = frozenset({
    "d", "t", "v",
})


def _reg(args: Sequence[str]) -> Native:
    sub, rest = _sub(args)
    if sub == "query":
        allowed, takes = _REG_QUERY_SWITCHES, _REG_QUERY_VALUES
    elif sub == "add":
        allowed, takes = _REG_ADD_SWITCHES, _REG_ADD_VALUES
    else:
        return _refuse(dec.K_UNREADABLE)                  # import, restore, load, unload, save, export, copy, compare, flags
    key: str | None = None
    value: str | None = None
    value_given = False
    scan = False
    index = 0
    while index < len(rest):
        name, attached = _switch(rest[index])
        if name in ("s", "f"):
            scan = True
        if name:
            if name not in allowed:
                return _refuse(dec.K_UNREADABLE)
            text = attached
            if name in takes and not attached:
                if index + 1 >= len(rest):
                    return _refuse(dec.K_UNREADABLE)
                text = rest[index + 1]
                index += 1
            if name == "v":
                value, value_given = text, True
            elif name == "ve":
                value, value_given = "", True
        elif key is None:
            key = rest[index]
        else:
            return _refuse(dec.K_UNREADABLE)
        index += 1
    if key is None:
        return _refuse(dec.K_UNREADABLE)
    if sub == "query":
        return Native(what="Looks at one registry key", regs=((key, value, False),), pure_read=True, recursive=scan)
    if value_given:
        return Native(what="Changes one registry value under your user", regs=((key, value, True),), undo=dec.U_REGISTRY_SET)
    return Native(what="Adds one registry key under your user", regs=((key, None, True),))


# ---- sc, net, netsh ------------------------------------------------------------------------------------------------------

_SC_READ = frozenset({
    "enumdepend", "getdisplayname", "getkeyname", "qc", "qdescription", "qfailure", "qfailureflag", "qmanagedaccount",
    "qpreferrednode", "qprivs", "qprotection", "qsidtype", "qtriggerinfo", "query", "queryex",
})
_SC_LATER = frozenset({
    "config", "create", "delete", "description", "failure", "failureflag", "managedaccount", "preferrednode", "privs",
    "sdset", "sidtype", "triggerinfo",
})
_SC_ADMIN = frozenset({
    "boot", "continue", "control", "lock", "notifyboot", "pause", "sdshow", "start", "stop",
})


def _sc(args: Sequence[str]) -> Native:
    sub, rest = _sub(args)
    if not args or str(args[0]).startswith("\\\\"):
        return _refuse(dec.K_UNREADABLE)                  # nothing, or a remote machine
    if sub in _SC_READ:
        names = tuple(each for each in rest if not _switch(each)[0] and "=" not in each)
        return Native(what="Looks at a Windows service", services=names, pure_read=True)
    if sub in _SC_LATER:
        return _refuse(dec.K_RUNS_LATER)
    if sub in _SC_ADMIN:
        return _refuse(dec.K_ADMIN)
    return _refuse(dec.K_UNREADABLE)


_NET_CLOSED = frozenset({
    "accounts", "computer", "config", "file", "files", "name", "print", "send", "session", "sessions", "share",
    "statistics", "time", "view",
})
_NET_SERVICE = frozenset({
    "continue", "pause", "start", "stop",
})


def _net(args: Sequence[str]) -> Native:
    sub, rest = _sub(args)
    if sub in ("help", "helpmsg", "?"):
        return Native(what="Looks up a Windows message", pure_read=True)
    if sub in _NET_SERVICE:
        return Native(what="", refuse=dec.K_ADMIN, services=tuple(rest))
    if sub in _NET_CLOSED:
        return _refuse(dec.K_OFF_LIMITS)
    return _refuse(dec.K_UNREADABLE)


def _netsh(args: Sequence[str]) -> Native:
    return _refuse(dec.K_OFF_LIMITS)                     # every netsh context is network or firewall (limits ran first)


# ---- powercfg, schtasks, wmic ------------------------------------------------------------------------------------------

_POWER_READ = frozenset({
    "a", "aliases", "availablesleepstates", "devicequery", "getactivescheme", "l", "lastwake", "lastwakeinfo", "list",
    "q", "qh", "query", "requests",
})
_POWER_CHANGE = frozenset({
    "change", "duplicatescheme", "s", "setactive", "setacvalueindex", "setdcvalueindex", "x",
})
_POWER_REPORT = frozenset({
    "batteryreport", "sleepstudy", "systempowerreport",
})


def _powercfg(args: Sequence[str]) -> Native:
    sub, rest = _sub(args)
    if sub in _POWER_READ:
        return Native(what="Looks at the power settings", pure_read=True)
    if sub in _POWER_CHANGE:
        return Native(what="Changes a power setting", undo=dec.U_POWERCFG)
    if sub in _POWER_REPORT:
        output = ""
        for index, each in enumerate(rest):
            name, attached = _switch(each)
            if name == "output" and index + 1 < len(rest):
                output = rest[index + 1]
            elif name == "output" and attached:
                output = attached
        if not output:
            return _refuse(dec.K_UNREADABLE)
        return Native(what="Writes a power report to a file", writes=(output,))
    if sub in ("hibernate", "h", "energy"):
        return _refuse(dec.K_ADMIN)
    return _refuse(dec.K_UNREADABLE)


def _schtasks(args: Sequence[str]) -> Native:
    sub, _ = _sub(args)
    if any(_switch(each)[0] in ("s", "u", "p", "rp", "ru") for each in args):
        return _refuse(dec.K_UNREADABLE)                  # another computer, or somebody else's account
    if not args or sub == "query":
        return Native(what="Looks at scheduled tasks", pure_read=True)
    return _refuse(dec.K_RUNS_LATER)


_WMIC_ALIASES = frozenset({
    "baseboard", "bios", "computersystem", "cpu", "csproduct", "diskdrive", "logicaldisk", "memorychip",
    "memphysical", "nic", "nicconfig", "os", "pagefile", "partition", "path", "startup", "timezone", "volume",
})
_WMIC_BANNED = frozenset({
    "append", "assoc", "authlevel", "authority", "call", "context", "create", "delete", "every", "failfast", "format",
    "implevel", "interactive", "locale", "namespace", "node", "output", "password", "privileges", "record", "rename",
    "repeat", "set", "terminate", "trace", "user",
})


def _wmic(args: Sequence[str]) -> Native:
    plain = [str(each).strip().casefold() for each in args]
    names = {_switch(each)[0] or each for each in plain}
    if not plain or plain[0] not in _WMIC_ALIASES or plain[0] == "path" or not ({"get", "list"} & set(plain)):
        return _refuse(dec.K_UNREADABLE)
    if any(word in _WMIC_BANNED or word.lstrip("/-").split(":")[0] in _WMIC_BANNED for word in names | set(plain)):
        return _refuse(dec.K_UNREADABLE)
    return Native(what="Looks up hardware details", pure_read=True)


# ---- permissions, environment, associations -----------------------------------------------------------------------------

_ICACLS_CHANGES = frozenset({
    "c", "deny", "grant", "inheritance", "l", "q", "remove", "reset", "restore", "save", "setintegritylevel",
    "setowner", "substitute", "t",
})


def _icacls(args: Sequence[str]) -> Native:
    texts = [str(each) for each in args]
    names = {_switch(each)[0] for each in texts if _switch(each)[0]}
    if names - {"findsid", "verify"}:
        return _refuse(dec.K_ADMIN)
    paths = tuple(each for each in texts if not _switch(each)[0])
    if len(paths) != 1:
        return _refuse(dec.K_UNREADABLE)
    return Native(what="Looks at who may use a file", reads=paths, pure_read=True)


# ---- the read-only utilities --------------------------------------------------------------------------------------------

_UTILITIES = {
    "tasklist": (frozenset({"fi", "fo", "v", "svc", "m", "nh", "apps"}), "Lists the running programs"),
    "systeminfo": (frozenset({"fo", "nh"}), "Shows details of this PC"),
    "whoami": (frozenset({"all", "groups", "priv", "user", "fo", "nh", "upn", "fqdn", "logonid", "?"}), "Shows who is signed in"),
    "hostname": (frozenset(), "Shows this PC's name"),
    "getmac": (frozenset({"fo", "nh", "v"}), "Lists the network adapters' addresses"),
    "driverquery": (frozenset({"v", "fo", "nh", "si"}), "Lists the installed drivers"),
}


_UTILITY_VALUES = frozenset({
    "fi", "fo", "m",
})


def _utility(key: str, args: Sequence[str]) -> Native:
    allowed, what = _UTILITIES[key]
    texts = [str(each) for each in args]
    index = 0
    while index < len(texts):
        name, attached = _switch(texts[index])
        if not name or name not in allowed:
            return _refuse(dec.K_UNREADABLE)             # /S /U /P (another machine, a password) and every stray word
        if name in _UTILITY_VALUES and not attached:
            index += 1
        index += 1
    return Native(what=what, pure_read=True)


def _ipconfig(args: Sequence[str]) -> Native:
    names = {_switch(each)[0] for each in args}
    if not names <= {"", "all", "displaydns", "?"}:
        return _refuse(dec.K_OFF_LIMITS)                 # /release /renew /flushdns /registerdns /setclassid
    return Native(what="Shows the network addresses of this PC", pure_read=True)


def _setx(args: Sequence[str]) -> Native:
    return _refuse(dec.K_RUNS_LATER)                     # HKCU\Environment: PATH, UserInitMprLogonScript


def _assoc(args: Sequence[str]) -> Native | None:
    if any("=" in str(each) for each in args):
        return _refuse(dec.K_RUNS_LATER)
    return None


# ---- taskkill -----------------------------------------------------------------------------------------------------------

def _taskkill(args: Sequence[str]) -> Native:
    names: list[str] = []
    index = 0
    texts = [str(each) for each in args]
    while index < len(texts):
        name, attached = _switch(texts[index])
        if name in ("im", "pid"):
            if not attached and index + 1 < len(texts):
                attached = texts[index + 1]
                index += 1
            if name == "pid":
                return _refuse(dec.K_SELF)                # a process id can't be told from Jarvis's or Claude's
            names.append(attached)
        elif name in ("f", "t"):
            pass
        else:
            return _refuse(dec.K_UNREADABLE)             # /FI, /S, /U, /P and anything else
        index += 1
    if not names:
        return _refuse(dec.K_UNREADABLE)
    return Native(what="Stops a program", processes=tuple(names))


# ---- copying --------------------------------------------------------------------------------------------------------------

def _robocopy(args: Sequence[str]) -> Native:
    plain: list[str] = []
    never = set()
    writes: list[str] = []
    for each in (str(a) for a in args):
        name, attached = _switch(each)
        if name:
            if name in ("job", "save", "quit", "unilog", "log", "log+", "unilog+", "tee"):
                if name in ("log", "log+", "unilog", "unilog+") and attached:
                    writes.append(attached)
                else:
                    return _refuse(dec.K_UNREADABLE)
            if name in ("xc", "xn", "xo"):
                never.add(name)
        else:
            plain.append(each)
    if len(plain) < 2:
        return _refuse(dec.K_UNREADABLE)
    source, destination = plain[0], plain[1]
    return Native(what="Copies files with robocopy", reads=(source,), writes=tuple(writes),
                  copies=((source, destination, never >= {"xc", "xn", "xo"}),), undo=dec.U_COPY)


def _xcopy(args: Sequence[str]) -> Native:
    plain = [str(each) for each in args if not _switch(each)[0]]
    if len(plain) != 2:
        return _refuse(dec.K_UNREADABLE)
    return Native(what="Copies files with xcopy", reads=(plain[0],), copies=((plain[0], plain[1], False),), undo=dec.U_COPY)


# ---- fsutil ---------------------------------------------------------------------------------------------------------------

def _fsutil(args: Sequence[str]) -> Native:
    plain = [str(each).strip().casefold() for each in args]
    reads = [("fsinfo",), ("volume", "diskfree"), ("behavior", "query"), ("dirty", "query"), ("8dot3name", "query")]
    if any(tuple(plain[:len(pattern)]) == pattern for pattern in reads):
        return Native(what="Looks at disk details", pure_read=True)
    return _refuse(dec.K_ADMIN)


# ---- opening --------------------------------------------------------------------------------------------------------------

def _explorer(args: Sequence[str]) -> Native:
    opens: list[str] = []
    reads: list[str] = []
    texts = [str(a) for a in args]
    index = 0
    while index < len(texts):
        each = texts[index]
        low = each.strip().casefold()
        if low in ("/select", "/root", "/e") or low.startswith(("/select,", "/root,", "/e,")):
            name, _, attached = each.strip().partition(",")
            if not attached and index + 1 < len(texts):         # PowerShell reads ``/select,C:\x`` as two items
                attached = texts[index + 1]
                index += 1
            if name.casefold() == "/select":
                reads.append(attached.strip('"'))
            elif attached:
                opens.append(attached.strip('"'))
        elif low in ("/n", "/separate"):
            pass
        elif low.startswith("shell:") or low.startswith("/"):
            return _refuse(dec.K_UNREADABLE)
        else:
            opens.append(each)
        index += 1
    if not opens and not reads:
        return Native(what="Opens File Explorer")
    return Native(what="Opens a folder or page", opens=tuple(opens), reads=tuple(reads))


# ---- reading the inside of files (findstr, find, more) ----------------------------------------------------------------

_FINDSTR_BANNED = frozenset({"s", "g", "f", "d"})        # a folder tree, a search file, a file list, a list of folders


def _file_reader(key: str, args: Sequence[str]) -> Native:
    """findstr, find and more read the CONTENT of the files they are given: exact file names only, no pattern, no folder tree."""
    texts = [str(each) for each in args]
    names = [_switch(each) for each in texts]
    if any(name in _FINDSTR_BANNED for name, _ in names):
        return _refuse(dec.K_UNREADABLE)
    words = [text for text, (name, _) in zip(texts, names) if not name]
    if key != "more" and not any(name == "c" for name, _ in names) and words:
        words = words[1:]                                  # the first word is what is searched for
    for text in words:
        if any(char in text for char in "*?<>|"):
            return _refuse(dec.K_UNREADABLE)
    return Native(what="Searches for text in files" if key != "more" else "Shows a file", reads=tuple(words), pure_read=True)


# ---- installing -------------------------------------------------------------------------------------------------------------

_WINGET_READ = frozenset({
    "--help", "--info", "--version", "-?", "-v", "features", "find", "hash", "info", "list", "ls", "search", "show",
    "source", "validate", "view",
})
_WINGET_INSTALL = frozenset({
    "add", "install", "remove", "repair", "rm", "uninstall", "update", "upgrade",
})
_WINGET_VALUE = frozenset({
    "a", "architecture", "count", "header", "id", "installer-type", "l", "locale", "location", "log", "moniker", "n",
    "name", "o", "q", "query", "s", "scope", "source", "v", "version",
})
_WINGET_PLAIN = frozenset({
    "accept-package-agreements", "accept-source-agreements", "all", "disable-interactivity", "e", "exact", "force",
    "h", "i", "ignore-versions", "ignore-warnings", "include-pinned", "include-unknown", "interactive", "no-upgrade",
    "nowarn", "preserve", "purge", "r", "rename", "silent", "skip-dependencies", "uninstall-previous", "verbose",
    "verbose-logs", "wait",
})
_WINGET_SOURCES = frozenset({
    "msstore", "winget",
})
_WINGET_PATH_VALUES = frozenset({
    "l", "location", "log", "o",
})
_JARVIS_PACKAGES = ("python", "node", "claude", "anthropic", "jarvis", "git", "briefing")


def _winget(args: Sequence[str]) -> Native:
    texts = [str(each) for each in args]
    plain = [each.strip().casefold() for each in texts]
    if not plain:
        return _refuse(dec.K_UNREADABLE)
    sub = plain[0]
    if sub == "source":
        if len(plain) > 1 and plain[1] in ("list", "export"):
            return Native(what="Looks at winget's sources", pure_read=True)
        return _refuse(dec.K_UNREADABLE)
    if sub in _WINGET_READ:
        for each in texts[1:]:
            name, _ = _switch(each)
            if name in ("manifest", "m", "override", "custom", "proxy"):
                return _refuse(dec.K_UNREADABLE)
        return Native(what="Looks up apps with winget", pure_read=True)
    if sub not in _WINGET_INSTALL:
        return _refuse(dec.K_UNREADABLE)                  # import, configure, download, settings, pin, export ...
    names: list[str] = []
    writes: list[str] = []
    everything = False
    index = 1
    while index < len(texts):
        name, attached = _switch(texts[index])
        if name == "all" and sub in ("upgrade", "update"):
            everything = True
        if not name:
            names.append(texts[index])                    # a bare word is a package query
        elif name in _WINGET_VALUE:
            value = attached
            if not value:
                if index + 1 >= len(texts):
                    return _refuse(dec.K_UNREADABLE)
                value = texts[index + 1]
                index += 1
            if name in ("id", "name", "n", "q", "query", "moniker"):
                names.append(value)
            elif name in ("source", "s") and value.casefold() not in _WINGET_SOURCES:
                return _refuse(dec.K_UNREADABLE)
            elif name == "scope" and value.casefold() != "user":
                return Native(what="", refuse=dec.K_ADMIN)
            elif name in _WINGET_PATH_VALUES:
                writes.append(value)
        elif name not in _WINGET_PLAIN:
            return _refuse(dec.K_UNREADABLE)             # --override, --custom, --manifest, --ignore-security-hash, --proxy ...
        index += 1
    if not names and sub in ("upgrade", "update") and not everything:
        return Native(what="Lists the apps winget can upgrade", pure_read=True)       # "winget upgrade" alone only lists
    if not names and not everything:
        return _refuse(dec.K_UNREADABLE)
    lowered = " ".join(names).casefold()
    if any(word in lowered for word in _JARVIS_PACKAGES):
        return Native(what="", refuse=dec.K_SELF)
    verb = "Installs" if sub in ("install", "add") else "Upgrades" if sub in ("upgrade", "update") else "Repairs" if sub == "repair" else "Removes"
    what = f"Runs a program: winget ({verb.lower()} {'every app it can' if everything and not names else 'an app'})"
    return Native(what=what, risk=dec.RISK_INSTALL, writes=tuple(writes), packages=tuple(names) or ("all",))


_MSI_PROPERTIES = frozenset({
    "accept_eula", "addlocal", "allusers", "arpsystemcomponent", "install_root", "installdir", "installlevel",
    "msiinstallperuser", "reboot", "remove", "targetdir",
})
_MSI_PLAIN = frozenset({
    "forcerestart", "l", "log", "norestart", "passive", "promptrestart", "q", "qb", "qb+", "qb-", "qf", "qn", "qn+",
    "qn-", "qr", "quiet",
})


def _msiexec(args: Sequence[str]) -> Native:
    texts = [str(each) for each in args]
    mode = ""
    package = ""
    writes: list[str] = []
    index = 0
    while index < len(texts):
        each = texts[index]
        name, attached = _switch(each)
        low = each.strip().casefold()
        if name in ("i", "package", "x", "uninstall"):
            mode = "uninstall" if name in ("x", "uninstall") else "install"
            package = attached or (texts[index + 1] if index + 1 < len(texts) else "")
            if not attached:
                index += 1
        elif name and (name in _MSI_PLAIN or re.fullmatch(r"q[nbrf]?[+-]?", name)):
            pass
        elif name and (name.startswith("l") and re.fullmatch(r"l[!ivwecmopurxa+*]*", name)):
            if index + 1 < len(texts):
                writes.append(texts[index + 1])
                index += 1
        elif name:
            return _refuse(dec.K_UNREADABLE)             # /a /f /j /y /z /regserver /m ...
        elif "=" in each:
            key, _, value = each.partition("=")
            if key.casefold() not in _MSI_PROPERTIES or not re.fullmatch(r"[A-Za-z0-9_]+", key):
                return _refuse(dec.K_UNREADABLE)
            if key.casefold() == "allusers" and value.strip().strip('"') in ("1", "2"):
                return Native(what="", refuse=dec.K_ADMIN)
        else:
            return _refuse(dec.K_UNREADABLE)
        index += 1
    if not mode or not package or "://" in package or package.startswith("\\\\"):
        return _refuse(dec.K_UNREADABLE)                 # an address or a share is not a file Jarvis can see
    reads = () if package.startswith("{") else (package,)
    verb = "installs" if mode == "install" else "removes"
    return Native(what=f"Runs a program: msiexec ({verb} an app)", risk=dec.RISK_INSTALL, reads=reads, writes=tuple(writes),
                  packages=(package,))


# ---- the table ------------------------------------------------------------------------------------------------------------

def read_native(tool: str, args: Sequence[str]) -> Native | None:
    """What a program called ``tool`` (its name without folder and ``.exe``) does with ``args``, or None for a program Jarvis
    does not know."""
    key = name_key(tool)
    if key == "reg":
        return _reg(args)
    if key == "sc":
        return _sc(args)
    if key in ("net", "net1"):
        return _net(args)
    if key == "netsh":
        return _netsh(args)
    if key == "powercfg":
        return _powercfg(args)
    if key == "schtasks":
        return _schtasks(args)
    if key == "wmic":
        return _wmic(args)
    if key == "icacls":
        return _icacls(args)
    if key == "takeown":
        return _refuse(dec.K_ADMIN)
    if key == "setx":
        return _setx(args)
    if key in ("assoc", "ftype"):
        return _assoc(args)
    if key == "winget":
        return _winget(args)
    if key == "msiexec":
        return _msiexec(args)
    if key == "fsutil":
        return _fsutil(args)
    if key == "robocopy":
        return _robocopy(args)
    if key == "xcopy":
        return _xcopy(args)
    if key == "taskkill":
        return _taskkill(args)
    if key in ("findstr", "find", "more"):
        return _file_reader(key, args)
    if key in _UTILITIES:
        return _utility(key, args)
    if key == "ipconfig":
        return _ipconfig(args)
    if key == "explorer":
        return _explorer(args)
    if key == "cipher":
        return _refuse(dec.K_UNREADABLE)
    if key == "mstsc":
        return _refuse(dec.K_OFF_LIMITS)
    return None
