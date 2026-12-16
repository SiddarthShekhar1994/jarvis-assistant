"""The antivirus, the firewall and UAC, read (PLAN-full-access sections 2 "security_state", 3d "tripwire", 9). A PC job reads them
before it starts and again around every command; if any got weaker, the job stops at once (pcjob/runner.py). Everything here only
READS, as a normal user, and starts no process. Jarvis never changes a security setting and never puts one back.

    SecurityState        a frozen snapshot: antivirus, realtime, firewall_domain / _private / _public, uac, uac_prompt, and the
                         ``parts`` those are made of. Each field is "on" / "off" / "unknown" (uac_prompt: "always" /
                         "secure_desktop" / "asks" / "never" / "unknown"); each part is on / off / unknown
    weaker(before, after)  the fixed words for what got weaker, in field order, one per field (pure). Every field AND every
                         part is compared, so a field that was already off for one reason cannot hide another way of going off.
                         A step down the ladder is weaker: on -> off -> unknown, and always -> secure_desktop -> asks -> never ->
                         unknown. Staying put, or getting better (off -> on, unknown -> anything), is not
    stronger(a, b)       part by part (and field by field) the stronger of two states (pure): the runner's bar only goes up
    Win32Security().read() the real PC (wscapi, the registry, the service manager); constructing it and calling it raise
                         RealBackendInTests while the test guard is on. Tests give the runner their own reader
    BoundedReader(reader)  the runner's guard around any reader: its read() never raises, never takes longer than a limit (and a
                         wait for a stuck worker), never has more than one worker stuck, and gives back only a SecurityState it
                         has checked again; anything else, or no answer in time, is "unknown"

How a part is told (an absent value means Windows' own default, spelled out below and pinned by a test each):
    antivirus_sign       the Security Center's health sign for antivirus products (wscapi): good is on, any other is off. Another
                         antivirus with Defender off is a normal state: its sign is good
    realtime_flag        DisableRealtimeMonitoring, antispyware_flag DisableAntiSpyware (the policy's value wins over the local one
                         when it is set; absent = 0, not disabled); windefend: the WinDefend service
    firewall_sign        the Security Center's firewall sign; mpssvc: the Windows Firewall service
    domain_flag, private_flag, public_flag   EnableFirewall of the profile (the policy's value wins; absent = 1, on).
                         private_policy_flag: the private profile's second policy name (...\\WindowsFirewall\\PrivateProfile),
                         only when it is set
    uac_flag             EnableLUA (absent = 1)
    uac_prompt           ConsentPromptBehaviorAdmin (absent = 5) and PromptOnSecureDesktop (absent = 1)
A service is on when it is running, off when it is stopped or paused, and unknown while it is starting, stopping, pausing or
continuing (an antivirus update does that). A field is "off" when any of its parts says off, else "unknown" when any part could not
be read (a key that cannot be opened for another reason than "absent", a value that is not a number, a service that cannot be
asked), else "on".
"""

from __future__ import annotations

import contextlib
import ctypes
import functools
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from ..desktop.backend import RealBackendInTests, real_backend_blocked

ON, OFF, UNKNOWN = "on", "off", "unknown"
ALWAYS, SECURE, ASKS, NEVER = "always", "secure_desktop", "asks", "never"
ONOFF = (ON, OFF, UNKNOWN)
PROMPTS = (ALWAYS, SECURE, ASKS, NEVER, UNKNOWN)
SWITCHES = ("antivirus", "realtime", "firewall_domain", "firewall_private", "firewall_public", "uac")
FIELDS = SWITCHES + ("uac_prompt",)
_FIREWALLS = ("firewall_domain", "firewall_private", "firewall_public")
# Each part, and the fields it can turn off.
PART_FIELDS = {"antivirus_sign": ("antivirus",), "windefend": ("realtime",), "realtime_flag": ("realtime",),
               "antispyware_flag": ("realtime",), "mpssvc": _FIREWALLS, "firewall_sign": _FIREWALLS,
               "domain_flag": ("firewall_domain",), "private_flag": ("firewall_private",),
               "private_policy_flag": ("firewall_private",), "public_flag": ("firewall_public",), "uac_flag": ("uac",)}
PARTS = tuple(PART_FIELDS)
PROFILE_PARTS = {"firewall_domain": "domain_flag", "firewall_private": "private_flag", "firewall_public": "public_flag"}

READ_LIMIT_S = 2.0                      # a read that takes longer than this counts as unknown

# What Windows says when it is not set (each pinned by a test).
DEFAULT_DISABLE_REALTIME = 0            # DisableRealtimeMonitoring absent: real-time protection is not disabled
DEFAULT_DISABLE_ANTISPYWARE = 0         # DisableAntiSpyware absent: Defender is not disabled
DEFAULT_ENABLE_FIREWALL = 1             # EnableFirewall absent: the profile's firewall is on
DEFAULT_ENABLE_LUA = 1                  # EnableLUA absent: UAC is on
DEFAULT_CONSENT_PROMPT = 5              # ConsentPromptBehaviorAdmin absent: ask for consent for non-Windows programs
DEFAULT_SECURE_DESKTOP = 1              # PromptOnSecureDesktop absent: the prompt is on the secure desktop

DEFENDER = "SOFTWARE\\Microsoft\\Windows Defender"
DEFENDER_POLICY = "SOFTWARE\\Policies\\Microsoft\\Windows Defender"
REALTIME = "\\Real-Time Protection"
FIREWALL_LOCAL = "SYSTEM\\CurrentControlSet\\Services\\SharedAccess\\Parameters\\FirewallPolicy"
FIREWALL_POLICY = "SOFTWARE\\Policies\\Microsoft\\WindowsFirewall"
UAC_KEY = "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Policies\\System"
PROFILES = {"firewall_domain": "DomainProfile", "firewall_private": "StandardProfile", "firewall_public": "PublicProfile"}
PRIVATE_POLICY_PROFILE = "PrivateProfile"   # the private profile's other policy name (advanced firewall policies write it)
DEFENDER_SERVICE, FIREWALL_SERVICE = "WinDefend", "mpssvc"
WSC_FIREWALL, WSC_ANTIVIRUS = 0x1, 0x4
WSC_GOOD = 0                            # WSC_SECURITY_PROVIDER_HEALTH_GOOD (1 not monitored, 2 poor, 3 snoozed)
WSC_HEALTHS = (0, 1, 2, 3)


@dataclass(frozen=True)
class SecurityState:
    antivirus: str = UNKNOWN
    realtime: str = UNKNOWN
    firewall_domain: str = UNKNOWN
    firewall_private: str = UNKNOWN
    firewall_public: str = UNKNOWN
    uac: str = UNKNOWN
    uac_prompt: str = UNKNOWN
    parts: tuple[tuple[str, str], ...] = ()          # (part name, on / off / unknown), each name once; () for a state with no parts

    def __post_init__(self) -> None:
        if any(getattr(self, name) not in ONOFF for name in SWITCHES) or self.uac_prompt not in PROMPTS:
            raise ValueError("not a security state")
        if not isinstance(self.parts, tuple):
            raise ValueError("not a security state")
        names = []
        for entry in self.parts:
            if not isinstance(entry, tuple) or len(entry) != 2 or entry[0] not in PARTS or entry[1] not in ONOFF:
                raise ValueError("not a security state")
            names.append(entry[0])
        if len(set(names)) != len(names):
            raise ValueError("not a security state")

    @property
    def unreadable(self) -> bool:
        """True when any field or any part could not be read."""
        return UNKNOWN in (getattr(self, name) for name in FIELDS) or any(value == UNKNOWN for _, value in self.parts)


UNKNOWN_STATE = SecurityState()

_RANK = {UNKNOWN: 0, OFF: 1, ON: 2}
_PROMPT_RANK = {UNKNOWN: 0, NEVER: 1, ASKS: 2, SECURE: 3, ALWAYS: 4}

# What the owner reads, per fixed word.
_NAMES = {"antivirus": "the antivirus", "realtime": "Defender's real-time protection",
          "firewall_domain": "the firewall for domain networks", "firewall_private": "the firewall for private networks",
          "firewall_public": "the firewall for public networks", "uac": "UAC", "uac_prompt": "UAC's prompt"}
_WHAT = {"off": "went off", "unknown": "can no longer be read", "lower": "got weaker"}
CHECK_FAILED = "check_failed"           # the check itself broke (the runner's word; weaker() never gives it)
WORDS = (tuple(f"{name}_off" for name in SWITCHES) + tuple(f"{name}_unknown" for name in FIELDS) + ("uac_prompt_lower", CHECK_FAILED))
LINE_THINGS = 3                         # the red line names this many things, then "and N more"


def clean(state: Any) -> SecurityState:
    """The state again, built anew from what it holds (so that a state changed after it was made is checked again). A
    ValueError (or anything else) for what is not a SecurityState or is not valid."""
    if not isinstance(state, SecurityState):
        raise ValueError("not a security state")
    return SecurityState(**{name: getattr(state, name) for name in FIELDS}, parts=state.parts)


def weaker(before: SecurityState, after: SecurityState) -> tuple[str, ...]:
    """The fixed words for what got weaker between two readings, in field order, one per field (empty when nothing did). Every
    field and every part of ``before`` is compared; a part ``after`` does not have is unknown. Pure."""
    kinds: dict[str, str] = {}

    def note(field: str, now: int) -> None:
        if kinds.get(field) != "off":                    # "off" is the word when the same field also got unknown another way
            kinds[field] = "unknown" if now == 0 else "off"

    for name in SWITCHES:
        now = _RANK[getattr(after, name)]
        if now < _RANK[getattr(before, name)]:
            note(name, now)
    now_parts = dict(after.parts)
    for name, then in before.parts:
        now = _RANK[now_parts.get(name, UNKNOWN)]
        if now < _RANK[then]:
            for field in PART_FIELDS[name]:
                note(field, now)
    found = [f"{name}_{kinds[name]}" for name in SWITCHES if name in kinds]
    now = _PROMPT_RANK[after.uac_prompt]
    if now < _PROMPT_RANK[before.uac_prompt]:
        found.append("uac_prompt_unknown" if now == 0 else "uac_prompt_lower")
    return tuple(found)


def stronger(first: SecurityState, second: SecurityState) -> SecurityState:
    """The stronger of two states, field by field and part by part (a part only one of them has is kept). Pure."""
    fields = {name: max(getattr(first, name), getattr(second, name), key=_RANK.__getitem__) for name in SWITCHES}
    prompt = max(first.uac_prompt, second.uac_prompt, key=_PROMPT_RANK.__getitem__)
    tables = (dict(first.parts), dict(second.parts))
    parts = []
    for name in PARTS:
        values = [table[name] for table in tables if name in table]
        if values:
            parts.append((name, max(values, key=_RANK.__getitem__)))
    return SecurityState(**fields, uac_prompt=prompt, parts=tuple(parts))


def line(words: tuple[str, ...]) -> str:
    """The red line the owner sees for a tripwire ("Jarvis stopped the job: the firewall for public networks went off"): at most
    three things, then "and N more". Each thing is a whole phrase, never cut."""
    if CHECK_FAILED in words:
        return "Jarvis stopped the job: it could not check the antivirus, the firewall and UAC"
    things = []
    for word in words:
        name, _, what = word.rpartition("_")
        thing = f"{_NAMES.get(name, 'a security setting')} {_WHAT.get(what, 'got weaker')}"
        if thing not in things:
            things.append(thing)
    if not things:
        return "Jarvis stopped the job: a security setting got weaker"
    text = ", ".join(things[:LINE_THINGS])
    if len(things) > LINE_THINGS:
        text += f" and {len(things) - LINE_THINGS} more"
    return "Jarvis stopped the job: " + text


# ---- telling a state from what Windows says ------------------------------------------------------------------------------

class Source(Protocol):
    """What Windows is asked (the real one below; a test gives a table). Each may raise: that part is then unknown."""

    def dword(self, key: str, name: str) -> int | None:
        """A number below HKLM (64-bit view), or None when the key or the value is absent (anything else raises)."""
        ...

    def running(self, service: str) -> bool:
        """The service is running (False: stopped, paused or not there; one that is changing, or anything else, raises)."""
        ...

    def health(self, provider: int) -> int:
        """The Security Center's health sign for the providers of that kind (WSC_HEALTHS)."""
        ...


def _all(*parts: str) -> str:
    """off when any part is off, else unknown when any is, else on."""
    return OFF if OFF in parts else UNKNOWN if UNKNOWN in parts else ON


def _part(ask: Callable[[], str]) -> str:
    try:
        return ask()
    except Exception:  # noqa: BLE001 - anything that goes wrong in a read is "can't tell", never a guess
        return UNKNOWN


def _effective(source: Source, name: str, default: int, *keys: str) -> int:
    """The value in the first of ``keys`` that has it (the policy's key comes first, so its value wins), else Windows' own
    default. A value that is not a plain number (a bool is not one) cannot be told: ValueError."""
    for key in keys:
        value = source.dword(key, name)
        if value is not None:
            if type(value) is not int:
                raise ValueError("not a number")
            return value
    return default


def _healthy(source: Source, provider: int) -> str:
    health = source.health(provider)
    if type(health) is not int or health not in WSC_HEALTHS:
        raise ValueError("unknown health")
    return ON if health == WSC_GOOD else OFF


def _service(source: Source, service: str) -> str:
    return ON if source.running(service) else OFF


def _disabled_flag(value: int) -> str:
    """A "Disable..." number as on/off: any value but 0 means disabled, so off. Anything but a plain number raises."""
    if type(value) is not int:
        raise ValueError("not a number")
    return OFF if value != 0 else ON


def _enable_flag(value: int) -> str:
    """An "Enable..." number as on/off: 0 means off. Anything but a plain number raises."""
    if type(value) is not int:
        raise ValueError("not a number")
    return OFF if value == 0 else ON


def _prompt(source: Source) -> str:
    behavior = _effective(source, "ConsentPromptBehaviorAdmin", DEFAULT_CONSENT_PROMPT, UAC_KEY)
    secure = _effective(source, "PromptOnSecureDesktop", DEFAULT_SECURE_DESKTOP, UAC_KEY)
    if behavior == 0:
        return NEVER
    if behavior in (1, 2):                    # always notify: on the secure desktop it is the top step
        return ASKS if secure == 0 else ALWAYS
    if behavior == 5:
        return ASKS if secure == 0 else SECURE
    if behavior in (3, 4):
        return ASKS
    raise ValueError("unknown prompt behavior")


def state_from(source: Source) -> SecurityState:
    """The state, told from what ``source`` says. Never raises."""
    parts = {
        "antivirus_sign": _part(lambda: _healthy(source, WSC_ANTIVIRUS)),
        "windefend": _part(lambda: _service(source, DEFENDER_SERVICE)),
        "realtime_flag": _part(lambda: _disabled_flag(_effective(source, "DisableRealtimeMonitoring", DEFAULT_DISABLE_REALTIME,
                                                                 DEFENDER_POLICY + REALTIME, DEFENDER + REALTIME))),
        "antispyware_flag": _part(lambda: _disabled_flag(_effective(source, "DisableAntiSpyware", DEFAULT_DISABLE_ANTISPYWARE,
                                                                    DEFENDER_POLICY, DEFENDER))),
        "mpssvc": _part(lambda: _service(source, FIREWALL_SERVICE)),
        "firewall_sign": _part(lambda: _healthy(source, WSC_FIREWALL)),
        "private_policy_flag": _part(lambda: _enable_flag(_effective(
            source, "EnableFirewall", DEFAULT_ENABLE_FIREWALL, f"{FIREWALL_POLICY}\\{PRIVATE_POLICY_PROFILE}"))),
        "uac_flag": _part(lambda: _enable_flag(_effective(source, "EnableLUA", DEFAULT_ENABLE_LUA, UAC_KEY))),
    }
    for field, profile in PROFILES.items():
        parts[PROFILE_PARTS[field]] = _part(lambda profile=profile: _enable_flag(_effective(
            source, "EnableFirewall", DEFAULT_ENABLE_FIREWALL, f"{FIREWALL_POLICY}\\{profile}", f"{FIREWALL_LOCAL}\\{profile}")))
    fields = {field: _all(*(parts[name] for name in PARTS if field in PART_FIELDS[name])) for field in SWITCHES}
    return SecurityState(**fields, uac_prompt=_part(lambda: _prompt(source)), parts=tuple((name, parts[name]) for name in PARTS))


# ---- the real PC ---------------------------------------------------------------------------------------------------------

_SC_MANAGER_CONNECT, _SERVICE_QUERY_STATUS, _SERVICE_RUNNING = 0x1, 0x4, 4
_SERVICE_STOPPED, _SERVICE_PAUSED = 1, 7
_ERROR_SERVICE_DOES_NOT_EXIST = 1060
_SYSTEM32_ONLY = 0x800                  # LOAD_LIBRARY_SEARCH_SYSTEM32: a DLL is only ever loaded from System32


class _ServiceStatus(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in ("service_type", "current_state", "controls_accepted", "win32_exit_code",
                                                     "service_exit_code", "check_point", "wait_hint")]


@functools.lru_cache(maxsize=1)
def _advapi() -> Any:
    """advapi32 with its signatures, made once (the first time the real source is used, never at import)."""
    advapi = ctypes.WinDLL("advapi32", use_last_error=True, winmode=_SYSTEM32_ONLY)
    void = ctypes.c_void_p
    advapi.OpenSCManagerW.argtypes, advapi.OpenSCManagerW.restype = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32], void
    advapi.OpenServiceW.argtypes, advapi.OpenServiceW.restype = [void, ctypes.c_wchar_p, ctypes.c_uint32], void
    advapi.QueryServiceStatus.argtypes = [void, ctypes.POINTER(_ServiceStatus)]
    advapi.QueryServiceStatus.restype = ctypes.c_int
    advapi.CloseServiceHandle.argtypes, advapi.CloseServiceHandle.restype = [void], ctypes.c_int
    return advapi


@functools.lru_cache(maxsize=1)
def _wscapi() -> Any:
    """wscapi with its signature, made once (the first time the real source is used, never at import)."""
    wsc = ctypes.WinDLL("wscapi", winmode=_SYSTEM32_ONLY)
    wsc.WscGetSecurityProviderHealth.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_int)]
    wsc.WscGetSecurityProviderHealth.restype = ctypes.c_long
    return wsc


class _WindowsSource:
    """The real answers (Windows only). Reads only: a registry key is opened for reading, a service for its status. Used as
    ``with _WindowsSource() as source`` for one whole read, it opens each registry key once and the service manager once and closes
    them all at the end; used on its own, each call opens and closes what it needs."""

    def __init__(self) -> None:
        self._stack: contextlib.ExitStack | None = None
        self._keys: dict[str, Any] = {}
        self._manager: Any = None

    def __enter__(self) -> "_WindowsSource":
        self._stack = contextlib.ExitStack()
        return self

    def __exit__(self, *exc: Any) -> None:
        stack, self._stack = self._stack, None
        self._keys, self._manager = {}, None
        if stack is not None:
            stack.close()

    def _key(self, path: str) -> Any:
        """The open key (once per read); what opening it raised is raised again for a second question."""
        import winreg

        if path not in self._keys:
            assert self._stack is not None
            try:
                self._keys[path] = self._stack.enter_context(
                    winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY))
            except OSError as exc:
                self._keys[path] = exc
        outcome = self._keys[path]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    def dword(self, key: str, name: str) -> int | None:
        if self._stack is None:
            with self:
                return self.dword(key, name)
        import winreg

        try:
            value, kind = winreg.QueryValueEx(self._key(key), name)
        except FileNotFoundError:
            return None
        if kind != winreg.REG_DWORD or not isinstance(value, int):
            raise OSError("not a number")
        return value

    def _scm(self, advapi: Any) -> Any:
        """The service manager, opened once per read."""
        if self._manager is None:
            assert self._stack is not None
            manager = advapi.OpenSCManagerW(None, None, _SC_MANAGER_CONNECT)
            if not manager:
                self._manager = OSError(ctypes.get_last_error(), "service manager")
            else:
                self._stack.callback(advapi.CloseServiceHandle, manager)
                self._manager = manager
        if isinstance(self._manager, BaseException):
            raise self._manager
        return self._manager

    def running(self, service: str) -> bool:
        if self._stack is None:
            with self:
                return self.running(service)
        advapi = _advapi()
        handle = advapi.OpenServiceW(self._scm(advapi), service, _SERVICE_QUERY_STATUS)
        if not handle:
            if ctypes.get_last_error() == _ERROR_SERVICE_DOES_NOT_EXIST:
                return False
            raise OSError(ctypes.get_last_error(), "service")
        try:
            status = _ServiceStatus()
            if not advapi.QueryServiceStatus(handle, ctypes.byref(status)):
                raise OSError(ctypes.get_last_error(), "service status")
            state = status.current_state
        finally:
            advapi.CloseServiceHandle(handle)
        if state == _SERVICE_RUNNING:
            return True
        if state in (_SERVICE_STOPPED, _SERVICE_PAUSED):
            return False
        raise ValueError("the service is changing")          # starting, stopping, pausing, continuing, or a state nobody knows

    def health(self, provider: int) -> int:
        value = ctypes.c_int(-1)
        result = _wscapi().WscGetSecurityProviderHealth(provider, ctypes.byref(value))
        if result != 0:
            raise OSError(result, "Security Center")
        return value.value


class Win32Security:
    """The real reader (Windows); see the module docstring. Constructing it, and read(), raise RealBackendInTests while the test
    guard is on."""

    def __init__(self) -> None:
        if real_backend_blocked():
            raise RealBackendInTests("the real security reader is never constructed while the tests run")

    def read(self) -> SecurityState:
        if real_backend_blocked():
            raise RealBackendInTests("the real security reader never runs while the tests run")
        with _WindowsSource() as source:
            return state_from(source)


class BoundedReader:
    """A reader the runner can rely on. ``read()`` never raises. It gives back a SecurityState it has built again from what the
    reader answered (so a state that was changed after it was made, or anything that is not one, is "unknown"). It takes no longer
    than ``limit_s`` to answer, plus up to ``limit_s`` to wait for a worker that is still stuck from the last read: it never uses
    that late worker's answer, it does its own fresh read once the worker is gone, and it never has more than one worker. Reads
    from several threads take turns."""

    def __init__(self, reader: Any, limit_s: float | None = None) -> None:
        self._reader = reader
        self._limit_s = READ_LIMIT_S if limit_s is None else float(limit_s)
        self._turn = threading.Lock()           # one caller at a time
        self._worker = threading.Lock()         # held while a worker is reading

    def __repr__(self) -> str:
        return "BoundedReader()"

    def read(self) -> SecurityState:
        with self._turn:
            if not self._worker.acquire(timeout=self._limit_s):
                return UNKNOWN_STATE            # the last read is still stuck: no second worker
            answer: list[Any] = []
            done = threading.Event()

            def work() -> None:
                try:
                    answer.append(clean(self._reader.read()))
                except Exception:  # noqa: BLE001 - a reader that raises, or answers with a broken state, is unknown
                    pass
                finally:
                    self._worker.release()
                    done.set()

            try:
                threading.Thread(target=work, name="pc-security", daemon=True).start()
            except Exception:  # noqa: BLE001 - no thread could be made: the lock goes back
                self._worker.release()
                return UNKNOWN_STATE
            if done.wait(self._limit_s) and answer:
                return answer[0]
            return UNKNOWN_STATE
