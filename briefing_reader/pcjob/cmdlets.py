"""The cmdlets Jarvis knows: their parameters (with PowerShell's shortened names resolved), which of them are paths, registry
values, services, processes or addresses, and the positions the plain arguments fall into. A cmdlet that is not here is
"unknown": it can still reach a card, marked "Jarvis can't fully check this one" (unless a rule refuses it).

    CMDLETS[name.lower()] -> Cmdlet       the table (kind, roles, aliases, positions)
    bind(cmdlet, elements) -> Bound       a command's elements sorted into parameters and values; BindProblem for an
                                          unknown, ambiguous or repeated parameter, a missing value, a stray argument

A parameter's role says what its value is: ``path`` (read or listed), ``lit`` (a literal path: no wildcards), ``pathw`` (a
path written to), ``dest`` (a destination), ``newname`` (a new name only), ``regname`` (a registry value's name), ``service``,
``process``, ``procid``, ``open`` (what is opened), ``script`` (a script block), ``obj`` (pipeline input), ``text`` (anything
else: a filter, a number, an encoding ...) and ``!`` (a switch, no value). Written from the documentation of Windows PowerShell
5.1: a name missing from a table makes the command refused, a name too many does no harm (PowerShell would reject it).
"""

from __future__ import annotations

import dataclasses

from collections.abc import Mapping
from dataclasses import dataclass, field

from .parse import Node, Parameter, Variable


class BindProblem(Exception):
    """The elements of a command don't fit its cmdlet's parameters. ``reason`` is a fixed word."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Cmdlet:
    name: str
    kind: str
    roles: Mapping[str, str]              # canonical parameter name -> role
    lookup: Mapping[str, str]             # lower-case name or alias -> canonical parameter name
    positions: tuple[str, ...] = ()       # the parameters that take plain arguments, in order
    loose: bool = False                   # a read that takes any parameters (every constant is still checked)

    def __repr__(self) -> str:
        return f"Cmdlet({self.name})"


_COMMON = "Verbose! Debug! ErrorAction:text WarningAction:text InformationAction:text"
_COMMON_ALIASES = {"vb": "Verbose", "db": "Debug", "ea": "ErrorAction", "wa": "WarningAction", "infa": "InformationAction",
                   "wi": "WhatIf", "cf": "Confirm"}
_SHOULD = " WhatIf! Confirm!"


def _cmdlet(name: str, kind: str, spec: str, positions: str = "", aliases: Mapping[str, str] | None = None,
            should: bool = False) -> Cmdlet:
    roles: dict[str, str] = {}
    for item in (spec + " " + _COMMON + (_SHOULD if should else "")).split():
        if item.endswith("!"):
            roles[item[:-1]] = "!"
        else:
            param, _, role = item.partition(":")
            roles[param] = role
    lookup = {param.casefold(): param for param in roles}
    for alias, param in {**_COMMON_ALIASES, **(aliases or {})}.items():
        if param in roles:
            lookup[alias.casefold()] = param
    return Cmdlet(name=name, kind=kind, roles=roles, lookup=lookup, positions=tuple(positions.split()))


_FILTERS = "Filter:text Include:text Exclude:text"
_SELECT = {"PSPath": "LiteralPath", "LP": "LiteralPath"}

_TABLE = [
    # ---- reading the file system and the registry
    _cmdlet("Get-ChildItem", "read", f"Path:path LiteralPath:lit {_FILTERS} Recurse! Depth:text Force! Name! Attributes:text "
            "FollowSymlink! Directory! File! Hidden! ReadOnly! System!", "Path Filter",
            {**_SELECT, "ad": "Directory", "af": "File", "ah": "Hidden", "ar": "ReadOnly", "as": "System", "s": "Recurse"}),
    _cmdlet("Get-Item", "read", f"Path:path LiteralPath:lit {_FILTERS} Force!", "Path", _SELECT),
    _cmdlet("Get-ItemProperty", "read", f"Path:path LiteralPath:lit Name:regname {_FILTERS}", "Path Name", _SELECT),
    _cmdlet("Get-ItemPropertyValue", "read", f"Path:path LiteralPath:lit Name:regname {_FILTERS}", "Path Name", _SELECT),
    _cmdlet("Test-Path", "read", f"Path:path LiteralPath:lit {_FILTERS} PathType:text IsValid! NewerThan:text OlderThan:text",
            "Path", _SELECT),
    _cmdlet("Resolve-Path", "read", "Path:path LiteralPath:lit Relative!", "Path", _SELECT),
    _cmdlet("Get-Content", "read", f"Path:path LiteralPath:lit ReadCount:text TotalCount:text Tail:text Delimiter:text Raw! "
            f"{_FILTERS} Force! Encoding:text", "Path",
            {**_SELECT, "First": "TotalCount", "Head": "TotalCount", "Last": "Tail"}),
    _cmdlet("Select-String", "read", f"Pattern:text Path:path LiteralPath:lit InputObject:obj SimpleMatch! CaseSensitive! "
            "Quiet! List! Include:text Exclude:text NotMatch! AllMatches! Encoding:text Context:text", "Pattern Path", _SELECT),
    _cmdlet("Get-FileHash", "read", "Path:path LiteralPath:lit Algorithm:text InputStream:obj", "Path", _SELECT),
    _cmdlet("Import-Csv", "read", "Path:path LiteralPath:lit Delimiter:text Header:text Encoding:text UseCulture!", "Path", _SELECT),
    _cmdlet("Format-Hex", "read", "Path:path LiteralPath:lit InputObject:obj Count:text Offset:text Encoding:text", "Path", _SELECT),
    _cmdlet("Select-Xml", "read", "Xml:obj Path:path LiteralPath:lit XPath:text Content:text Namespace:obj", "XPath Path",
            _SELECT),
    _cmdlet("Test-Json", "read", "Json:text Path:path LiteralPath:lit Schema:text SchemaFile:text", "Json", _SELECT),
    # reads that used to be "loose": each with the parameters it may take (nothing that reaches another computer or a browser)
    _cmdlet("Get-NetAdapter", "read", "Name:text InterfaceDescription:text Physical! IncludeHidden!", "Name"),
    _cmdlet("Get-NetIPConfiguration", "read", "InterfaceAlias:text Detailed! All!", "InterfaceAlias"),
    _cmdlet("Get-NetIPAddress", "read", "InterfaceAlias:text AddressFamily:text IPAddress:text", "IPAddress"),
    _cmdlet("Get-DnsClientServerAddress", "read", "InterfaceAlias:text AddressFamily:text", "InterfaceAlias"),
    _cmdlet("Get-PhysicalDisk", "read", "FriendlyName:text", "FriendlyName"),
    _cmdlet("Get-Partition", "read", "DiskNumber:text DriveLetter:text", "DriveLetter"),
    _cmdlet("Get-PnpDevice", "read", "Class:text FriendlyName:text PresentOnly! Status:text", "FriendlyName"),
    _cmdlet("Get-Printer", "read", "Name:text", "Name"),
    _cmdlet("Get-ScheduledTaskInfo", "read", "TaskName:text TaskPath:text", "TaskName"),
    _cmdlet("Get-EventLog", "read", "LogName:text Newest:text EntryType:text Source:text List!", "LogName"),
    _cmdlet("Get-WinEvent", "read", "LogName:text ProviderName:text MaxEvents:text Oldest! ListLog:text", "LogName"),
    _cmdlet("Get-MpPreference", "read", ""),
    _cmdlet("Get-MpComputerStatus", "read", ""),
    _cmdlet("Get-NetFirewallProfile", "read", "Name:text", "Name"),
    _cmdlet("Get-NetFirewallRule", "read", "Name:text DisplayName:text Enabled:text Direction:text Action:text", "Name"),
    _cmdlet("Get-WindowsOptionalFeature", "read", "Online! FeatureName:text"),
    _cmdlet("Get-WindowsCapability", "read", "Online! Name:text", "Name"),
    _cmdlet("Get-AppxProvisionedPackage", "read", "Online!"),
    _cmdlet("Get-PSProvider", "read", "PSProvider:text", "PSProvider"),
    _cmdlet("Get-BitLockerVolume", "read", "MountPoint:text", "MountPoint"),
    _cmdlet("Get-LocalUser", "read", "Name:text", "Name"),
    _cmdlet("Get-LocalGroup", "read", "Name:text", "Name"),
    _cmdlet("Get-UICulture", "read", ""),
    _cmdlet("Get-Help", "read", "Name:text Category:text Full! Examples! Detailed!", "Name"),
    _cmdlet("Get-Member", "read", "InputObject:obj Name:text MemberType:text", "Name"),
    _cmdlet("Get-SmbShare", "read", "Name:text", "Name"),
    _cmdlet("Get-NetConnectionProfile", "read", "Name:text", "Name"),
    _cmdlet("Get-Random", "read", "Maximum:text Minimum:text Count:text InputObject:obj", "Maximum"),
    _cmdlet("Get-Tpm", "read", ""),
    _cmdlet("Get-Acl", "read", "Path:path LiteralPath:lit", "Path", _SELECT),
    _cmdlet("Get-AuthenticodeSignature", "read", "FilePath:path LiteralPath:lit", "FilePath", _SELECT),
    _cmdlet("Get-Process", "read", "Name:process Id:procid InputObject:obj Module! FileVersionInfo! IncludeUserName!", "Name",
            {"ProcessName": "Name", "PID": "Id"}),
    _cmdlet("Get-Service", "read", f"Name:service DisplayName:service DependentServices! RequiredServices! Include:service "
            "Exclude:service InputObject:obj", "Name", {"ServiceName": "Name"}),
    _cmdlet("Get-Date", "read", "Date:text Year:text Month:text Day:text Hour:text Minute:text Second:text Millisecond:text "
            "DisplayHint:text Format:text UFormat:text", "Date"),
    _cmdlet("Get-Location", "read", "PSProvider:text PSDrive:text Stack! StackName:text"),
    _cmdlet("Get-Command", "read", "Name:text Module:text Noun:text Verb:text CommandType:text All! ListImported! Syntax! "
            "TotalCount:text", "Name"),
    _cmdlet("Get-CimInstance", "read", "ClassName:text Namespace:text Filter:text Property:text Query:text KeyOnly! Shallow! "
            "QueryDialect:text OperationTimeoutSec:text", "ClassName"),
    _cmdlet("Get-WmiObject", "read", "Class:text Namespace:text Filter:text Property:text Query:text List!", "Class"),
    _cmdlet("Get-PSDrive", "read", "Name:text PSProvider:text Scope:text", "Name"),
    _cmdlet("Get-Volume", "read", "DriveLetter:text FileSystemLabel:text", "DriveLetter"),
    _cmdlet("Get-Disk", "read", "Number:text", "Number"),
    _cmdlet("Get-StartApps", "read", "Name:text", "Name"),
    _cmdlet("Get-HotFix", "read", "Id:text Description:text", "Id"),
    _cmdlet("Get-ComputerInfo", "read", "Property:text", "Property"),
    _cmdlet("Get-ScheduledTask", "read", "TaskName:text TaskPath:text", "TaskName"),
    _cmdlet("Get-AppxPackage", "read", "Name:text PackageTypeFilter:text", "Name"),
    _cmdlet("Get-Alias", "read", "Name:text Definition:text", "Name"),
    _cmdlet("Get-Module", "read", "Name:text ListAvailable!", "Name"),
    _cmdlet("Get-ExecutionPolicy", "read", "List! Scope:text"),
    _cmdlet("Get-TimeZone", "read", "Name:text ListAvailable!", "Name"),
    _cmdlet("Get-Culture", "read", ""),
    _cmdlet("Get-Host", "read", ""),
    # ---- filters, formatting, output (never touch the PC)
    _cmdlet("Where-Object", "filter", "FilterScript:script Property:text Value:text InputObject:obj EQ! CEQ! NE! CNE! GT! CGT! "
            "LT! CLT! GE! CGE! LE! CLE! Like! CLike! NotLike! CNotLike! Match! CMatch! NotMatch! CNotMatch! Contains! "
            "CContains! NotContains! CNotContains! In! CIn! NotIn! CNotIn! Is! IsNot!", "FilterScript"),
    _cmdlet("ForEach-Object", "filter", "Process:script InputObject:obj", "Process"),
    _cmdlet("Select-Object", "filter", "Property:text InputObject:obj ExcludeProperty:text ExpandProperty:text Unique! Last:text "
            "First:text Skip:text SkipLast:text Index:text", "Property"),
    _cmdlet("Sort-Object", "filter", "Property:text InputObject:obj Descending! Unique! Culture:text CaseSensitive!", "Property"),
    _cmdlet("Group-Object", "filter", "Property:text NoElement! AsHashTable! AsString! InputObject:obj CaseSensitive! Culture:text",
            "Property"),
    _cmdlet("Measure-Object", "filter", "Property:text InputObject:obj Sum! Average! Maximum! Minimum! Line! Word! Character! "
            "IgnoreWhiteSpace!", "Property"),
    _cmdlet("Get-Unique", "filter", "InputObject:obj AsString! OnType!"),
    _cmdlet("Compare-Object", "filter", "ReferenceObject:obj DifferenceObject:obj Property:text SyncWindow:text PassThru! "
            "ExcludeDifferent! IncludeEqual! CaseSensitive!", "ReferenceObject DifferenceObject"),
    _cmdlet("Format-Table", "filter", "Property:text AutoSize! HideTableHeaders! Wrap! GroupBy:text View:text ShowError! "
            "DisplayError! Force! Expand:text InputObject:obj", "Property"),
    _cmdlet("Format-List", "filter", "Property:text GroupBy:text View:text ShowError! DisplayError! Force! Expand:text "
            "InputObject:obj", "Property"),
    _cmdlet("Format-Wide", "filter", "Property:text AutoSize! Column:text GroupBy:text View:text ShowError! DisplayError! "
            "Force! Expand:text InputObject:obj", "Property"),
    _cmdlet("Out-String", "output", "Stream! Width:text InputObject:obj"),
    _cmdlet("Out-Null", "output", "InputObject:obj"),
    _cmdlet("Out-Host", "output", "InputObject:obj"),
    _cmdlet("Write-Output", "output", "InputObject:text NoEnumerate!", "InputObject"),
    _cmdlet("Write-Host", "output", "Object:text NoNewline! Separator:text ForegroundColor:text BackgroundColor:text", "Object"),
    _cmdlet("ConvertTo-Json", "output", "InputObject:obj Depth:text Compress!"),
    _cmdlet("ConvertFrom-Json", "output", "InputObject:text"),
    _cmdlet("ConvertTo-Csv", "output", "InputObject:obj NoTypeInformation! Delimiter:text"),
    _cmdlet("Start-Sleep", "output", "Seconds:text Milliseconds:text", "Seconds"),
    # ---- changing things
    _cmdlet("Set-ItemProperty", "reg_set", f"Path:path LiteralPath:lit Name:regname Value:text InputObject:obj Type:text "
            f"{_FILTERS} PassThru! Force!", "Path Name Value", {**_SELECT, "PropertyType": "Type"}, should=True),
    _cmdlet("New-ItemProperty", "reg_set", f"Path:path LiteralPath:lit Name:regname PropertyType:text Value:text {_FILTERS} "
            "Force!", "Path Name", {**_SELECT, "Type": "PropertyType"}, should=True),
    _cmdlet("Remove-ItemProperty", "reg_remove", f"Path:path LiteralPath:lit Name:regname {_FILTERS} Force! PassThru!",
            "Path Name", _SELECT, should=True),
    _cmdlet("Set-Content", "set_content", f"Path:pathw LiteralPath:pathw Value:text {_FILTERS} Encoding:text NoNewline! Force! "
            "PassThru!", "Path Value", _SELECT, should=True),
    _cmdlet("Add-Content", "set_content", f"Path:pathw LiteralPath:pathw Value:text {_FILTERS} Encoding:text NoNewline! Force! "
            "PassThru!", "Path Value", _SELECT, should=True),
    _cmdlet("Out-File", "set_content", "FilePath:pathw LiteralPath:pathw Encoding:text Append! Force! NoClobber! Width:text "
            "NoNewline! InputObject:obj", "FilePath Encoding", {"Path": "FilePath", "PSPath": "LiteralPath"}, should=True),
    _cmdlet("New-Item", "new_item", "Path:pathw Name:text ItemType:text Value:text Force!", "Path", {"Type": "ItemType"},
            should=True),
    _cmdlet("Copy-Item", "copy", f"Path:path LiteralPath:lit Destination:dest Container! Force! {_FILTERS} Recurse! PassThru!",
            "Path Destination", _SELECT, should=True),
    _cmdlet("Move-Item", "move", f"Path:path LiteralPath:lit Destination:dest Force! {_FILTERS} PassThru!", "Path Destination",
            _SELECT, should=True),
    _cmdlet("Rename-Item", "rename", "Path:path LiteralPath:lit NewName:newname Force! PassThru!", "Path NewName", _SELECT,
            should=True),
    _cmdlet("Stop-Process", "stop_process", "Name:process Id:procid InputObject:obj Force! PassThru!", "Id", {"ProcessName": "Name"},
            should=True),
    _cmdlet("Start-Service", "service", "Name:service DisplayName:service InputObject:obj PassThru!", "Name",
            {"ServiceName": "Name"}, should=True),
    _cmdlet("Stop-Service", "service", "Name:service DisplayName:service InputObject:obj Force! NoWait! PassThru!", "Name",
            {"ServiceName": "Name"}, should=True),
    _cmdlet("Restart-Service", "service", "Name:service DisplayName:service InputObject:obj Force! PassThru!", "Name",
            {"ServiceName": "Name"}, should=True),
    _cmdlet("Set-Service", "service", "Name:service DisplayName:service InputObject:obj StartupType:text Status:text "
            "Description:text PassThru!", "Name", {"ServiceName": "Name", "Set": "Status"}, should=True),
    # ---- opening things
    _cmdlet("Start-Process", "open", "FilePath:open ArgumentList:text WorkingDirectory:path Verb:text WindowStyle:text Wait! "
            "PassThru! NoNewWindow!", "FilePath ArgumentList", {"Path": "FilePath", "Args": "ArgumentList"}),
    _cmdlet("Invoke-Item", "open", f"Path:open LiteralPath:open {_FILTERS}", "Path", _SELECT, should=True),
]
CMDLETS: dict[str, Cmdlet] = {each.name.casefold(): each for each in _TABLE}

# Reads with no table of their own: any parameters are taken, every constant is still checked. All of them only read.
# Where-Object in its property form: ``Where-Object CPU -gt 100`` (one property, one comparison switch, one constant).
WHERE_PROPERTY = dataclasses.replace(CMDLETS["where-object"], positions=("Property", "Value"))

READ_KINDS = frozenset({"read", "filter", "output"})
# What reads and nothing else: every command of a pipeline is one of these.
READ_NAMES = frozenset(name for name, each in CMDLETS.items() if each.kind in READ_KINDS)
# Cmdlets that run a script block they are given: only these may hold one, and only a plain expression.
BLOCK_CMDLETS = frozenset({"where-object", "foreach-object"})
CALCULATED_CMDLETS = frozenset({"select-object", "sort-object", "format-table", "format-list", "group-object"})


@dataclass
class Bound:
    """A command's elements sorted: ``values`` maps a canonical parameter to its value nodes, ``switches`` are the switches
    that are on."""
    values: dict[str, list[Node]] = field(default_factory=dict)
    switches: set[str] = field(default_factory=set)


_TRUE_FALSE = {"true": True, "false": False}


def resolve_param(cmdlet: Cmdlet, typed: str) -> str:
    """The canonical name of a typed parameter: exact (name or alias), else the one name it is the start of. BindProblem when
    it is unknown or the start of several (PowerShell would refuse it too: Jarvis never guesses)."""
    name = typed.casefold()
    if not name or not name.isascii() or not name.replace("_", "").isalnum():
        raise BindProblem("parameter")
    exact = cmdlet.lookup.get(name)
    if exact:
        return exact
    found = {canonical for each, canonical in cmdlet.lookup.items() if each.startswith(name)}
    if len(found) == 1:
        return next(iter(found))
    raise BindProblem("ambiguous" if found else "unknown")


def bind(cmdlet: Cmdlet, elements: tuple[Node, ...]) -> Bound:
    """Sort a command's elements into its cmdlet's parameters. A switch followed by a plain argument leaves that argument for
    the positions (PowerShell reads it that way); a parameter that takes a value takes the next element."""
    bound = Bound()
    seen: set[str] = set()
    pending = ""
    loose: list[Node] = []
    for element in elements:
        if isinstance(element, Parameter):
            if pending:
                raise BindProblem("missing_value")
            canonical = resolve_param(cmdlet, element.name)
            if canonical in seen:
                raise BindProblem("repeated")
            seen.add(canonical)
            if cmdlet.roles[canonical] == "!":
                if element.argument is None:
                    bound.switches.add(canonical)
                else:
                    argument = element.argument
                    if not (isinstance(argument, Variable) and argument.drive is None
                            and argument.name.casefold() in _TRUE_FALSE):
                        raise BindProblem("switch_value")
                    if _TRUE_FALSE[argument.name.casefold()]:
                        bound.switches.add(canonical)
            elif element.argument is not None:
                bound.values[canonical] = [element.argument]
            else:
                pending = canonical
        elif pending:
            bound.values[pending] = [element]
            pending = ""
        else:
            loose.append(element)
    if pending:
        raise BindProblem("missing_value")
    for name in cmdlet.positions:
        if not loose:
            break
        if name in seen:
            continue
        bound.values[name] = [loose.pop(0)]
        seen.add(name)
    if loose:
        raise BindProblem("stray_argument")
    return bound
