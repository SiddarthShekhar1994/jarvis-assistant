"""PowerShell's own aliases, recorded once (never computed at run time), and ``resolve``: what a command name stands for.

``ALIASES`` is Windows PowerShell 5.1.26100.10248, a clean ``powershell -NoProfile`` session, ``Get-Alias | Sort-Object Name`` on
this PC (2026-12-14): 153 aliases, the alias in lower case -> the command it stands for, in the casing PowerShell gives
it. A session's own aliases and functions never count: this table is the only one the policy trusts.

    resolve(name) -> Resolved(canonical, known, folder, module)

    canonical   what the name stands for: ``rm`` -> "Remove-Item"; a name the table doesn't know comes back lower-cased
                (ASCII only, the way PowerShell compares names), a program without its folder and ``.exe``
    known       the table knows the name: an alias, or a command some alias stands for (``Remove-Item``). A program
                (a folder in front, or ``.exe``) is never known: PowerShell runs a file, not an alias, then
    folder      the folder in front of a program ("C:\\Windows\\System32" for ``C:\\Windows\\System32\\reg.exe``), else ""
    module      the module in front of a command (``Microsoft.PowerShell.Management\\Remove-Item``), else ""

Names compare case-insensitively. ``Mod\\name`` reads as a module prefix when ``Mod`` is a plain identifier and ``name``
has no dot; ``bin\\tool`` therefore reads as module "bin" (it could be a folder: the leaf is looked up either way, so
nothing is missed), anything with a drive, a leading dot or slash, several folders, or a dotted leaf is a program path.
A module-qualified alias is still resolved (the safe direction: PowerShell itself would not).
"""

from __future__ import annotations

from typing import NamedTuple

ALIASES: dict[str, str] = {
    '%': 'ForEach-Object',
    '?': 'Where-Object',
    'ac': 'Add-Content',
    'asnp': 'Add-PSSnapIn',
    'cat': 'Get-Content',
    'cd': 'Set-Location',
    'cfs': 'ConvertFrom-String',
    'chdir': 'Set-Location',
    'clc': 'Clear-Content',
    'clear': 'Clear-Host',
    'clhy': 'Clear-History',
    'cli': 'Clear-Item',
    'clp': 'Clear-ItemProperty',
    'cls': 'Clear-Host',
    'clv': 'Clear-Variable',
    'cnsn': 'Connect-PSSession',
    'compare': 'Compare-Object',
    'copy': 'Copy-Item',
    'cp': 'Copy-Item',
    'cpi': 'Copy-Item',
    'cpp': 'Copy-ItemProperty',
    'curl': 'Invoke-WebRequest',
    'cvpa': 'Convert-Path',
    'dbp': 'Disable-PSBreakpoint',
    'del': 'Remove-Item',
    'diff': 'Compare-Object',
    'dir': 'Get-ChildItem',
    'dnsn': 'Disconnect-PSSession',
    'ebp': 'Enable-PSBreakpoint',
    'echo': 'Write-Output',
    'epal': 'Export-Alias',
    'epcsv': 'Export-Csv',
    'epsn': 'Export-PSSession',
    'erase': 'Remove-Item',
    'etsn': 'Enter-PSSession',
    'exsn': 'Exit-PSSession',
    'fc': 'Format-Custom',
    'fhx': 'Format-Hex',
    'fl': 'Format-List',
    'foreach': 'ForEach-Object',
    'ft': 'Format-Table',
    'fw': 'Format-Wide',
    'gal': 'Get-Alias',
    'gbp': 'Get-PSBreakpoint',
    'gc': 'Get-Content',
    'gci': 'Get-ChildItem',
    'gcm': 'Get-Command',
    'gcs': 'Get-PSCallStack',
    'gdr': 'Get-PSDrive',
    'ghy': 'Get-History',
    'gi': 'Get-Item',
    'gjb': 'Get-Job',
    'gl': 'Get-Location',
    'gm': 'Get-Member',
    'gmo': 'Get-Module',
    'gp': 'Get-ItemProperty',
    'gps': 'Get-Process',
    'gpv': 'Get-ItemPropertyValue',
    'group': 'Group-Object',
    'gsn': 'Get-PSSession',
    'gsnp': 'Get-PSSnapIn',
    'gsv': 'Get-Service',
    'gu': 'Get-Unique',
    'gv': 'Get-Variable',
    'gwmi': 'Get-WmiObject',
    'h': 'Get-History',
    'history': 'Get-History',
    'icm': 'Invoke-Command',
    'iex': 'Invoke-Expression',
    'ihy': 'Invoke-History',
    'ii': 'Invoke-Item',
    'ipal': 'Import-Alias',
    'ipcsv': 'Import-Csv',
    'ipmo': 'Import-Module',
    'ipsn': 'Import-PSSession',
    'irm': 'Invoke-RestMethod',
    'ise': 'powershell_ise.exe',
    'iwmi': 'Invoke-WMIMethod',
    'iwr': 'Invoke-WebRequest',
    'kill': 'Stop-Process',
    'lp': 'Out-Printer',
    'ls': 'Get-ChildItem',
    'man': 'help',
    'md': 'mkdir',
    'measure': 'Measure-Object',
    'mi': 'Move-Item',
    'mount': 'New-PSDrive',
    'move': 'Move-Item',
    'mp': 'Move-ItemProperty',
    'mv': 'Move-Item',
    'nal': 'New-Alias',
    'ndr': 'New-PSDrive',
    'ni': 'New-Item',
    'nmo': 'New-Module',
    'npssc': 'New-PSSessionConfigurationFile',
    'nsn': 'New-PSSession',
    'nv': 'New-Variable',
    'ogv': 'Out-GridView',
    'oh': 'Out-Host',
    'popd': 'Pop-Location',
    'ps': 'Get-Process',
    'pushd': 'Push-Location',
    'pwd': 'Get-Location',
    'r': 'Invoke-History',
    'rbp': 'Remove-PSBreakpoint',
    'rcjb': 'Receive-Job',
    'rcsn': 'Receive-PSSession',
    'rd': 'Remove-Item',
    'rdr': 'Remove-PSDrive',
    'ren': 'Rename-Item',
    'ri': 'Remove-Item',
    'rjb': 'Remove-Job',
    'rm': 'Remove-Item',
    'rmdir': 'Remove-Item',
    'rmo': 'Remove-Module',
    'rni': 'Rename-Item',
    'rnp': 'Rename-ItemProperty',
    'rp': 'Remove-ItemProperty',
    'rsn': 'Remove-PSSession',
    'rsnp': 'Remove-PSSnapin',
    'rujb': 'Resume-Job',
    'rv': 'Remove-Variable',
    'rvpa': 'Resolve-Path',
    'rwmi': 'Remove-WMIObject',
    'sajb': 'Start-Job',
    'sal': 'Set-Alias',
    'saps': 'Start-Process',
    'sasv': 'Start-Service',
    'sbp': 'Set-PSBreakpoint',
    'sc': 'Set-Content',
    'select': 'Select-Object',
    'set': 'Set-Variable',
    'shcm': 'Show-Command',
    'si': 'Set-Item',
    'sl': 'Set-Location',
    'sleep': 'Start-Sleep',
    'sls': 'Select-String',
    'sort': 'Sort-Object',
    'sp': 'Set-ItemProperty',
    'spjb': 'Stop-Job',
    'spps': 'Stop-Process',
    'spsv': 'Stop-Service',
    'start': 'Start-Process',
    'sujb': 'Suspend-Job',
    'sv': 'Set-Variable',
    'swmi': 'Set-WMIInstance',
    'tee': 'Tee-Object',
    'trcm': 'Trace-Command',
    'type': 'Get-Content',
    'wget': 'Invoke-WebRequest',
    'where': 'Where-Object',
    'wjb': 'Wait-Job',
    'write': 'Write-Output',
}

# What the aliases stand for, by lower-case name (derived from the recorded table, once, at import).
_TARGETS: dict[str, str] = {_target.lower(): _target for _target in ALIASES.values()}
_MODULE_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.")
_LOWER = {ord(c): ord(c) + 32 for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}


class Resolved(NamedTuple):
    canonical: str
    known: bool
    folder: str = ""
    module: str = ""


def ascii_lower(text: str) -> str:
    """``text`` with A-Z lower-cased and nothing else (PowerShell's name comparison; no Kelvin sign or dotted I tricks)."""
    return text.translate(_LOWER)


def _is_module(prefix: str, leaf: str) -> bool:
    return (bool(prefix) and not prefix[0].isdigit() and "." not in leaf and all(char in _MODULE_CHARS for char in prefix)
            and prefix[0] not in ".")


def resolve(name: str) -> Resolved:
    """What ``name`` (a command name as PowerShell reads it) stands for; see the module docstring."""
    cut = max(name.rfind("\\"), name.rfind("/"))
    prefix, leaf = (name[:cut], name[cut + 1:]) if cut >= 0 else ("", name)
    folder = ""
    if cut == 0:
        folder = name[:1]
    elif cut > 0:
        folder = prefix
    elif ":" in leaf:                                 # C:reg.exe: a drive-relative file
        folder, leaf = leaf[:leaf.index(":") + 1], leaf[leaf.index(":") + 1:]
    program = ascii_lower(leaf).endswith(".exe")
    if program:
        leaf = leaf[:-4]
    if folder and not program and _is_module(prefix, leaf):
        return _lookup(leaf, module=prefix)
    if folder or program:
        return Resolved(ascii_lower(leaf), False, folder, "")
    return _lookup(leaf)


def _lookup(leaf: str, module: str = "") -> Resolved:
    key = ascii_lower(leaf)
    if key in ALIASES:
        return Resolved(ALIASES[key], True, "", module)
    if key in _TARGETS:
        return Resolved(_TARGETS[key], True, "", module)
    return Resolved(key, False, "", module)
