"""briefing_reader.pcjob.limits (PLAN-full-access section 3c): the three hard limits as constants, each with its own test, like
guard's NEVER list. Pure: no PowerShell is started and nothing is read from the disk. For every member of every constant there is a
check that the function using it still says "limit N" - so deleting a word from a list, or weakening a function, fails a test.
"""

from __future__ import annotations

import ast
import inspect
import re
import unittest
from pathlib import Path

from briefing_reader.desktop import guard
from briefing_reader.pcjob import limits as L

LIMITS_SOURCE = Path(L.__file__).read_text(encoding="utf-8")
BROWSER_PATH = ["Users", "me", "AppData", "Local", "Google", "Chrome", "User Data", "Default"]


def _constants() -> dict[str, object]:
    return {name: value for name, value in vars(L).items() if re.fullmatch(r"LIMIT[123]_[A-Z0-9_]+|CLOSED_AREAS|READ_VERBS", name)}


class ConstantsAreFixedTests(unittest.TestCase):
    def test_every_constant_is_immutable(self) -> None:
        constants = _constants()
        self.assertGreaterEqual(len(constants), 30)
        for name, value in constants.items():
            self.assertNotIsInstance(value, (set, list, dict), name)
            self.assertIsInstance(value, (frozenset, tuple, int, str), name)

    def test_nothing_in_limits_can_be_configured_or_overridden(self) -> None:
        tree = ast.parse(LIMITS_SOURCE)
        imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imported |= {(node.module or "").split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertFalse(imported & {"os", "sys", "json", "tomllib", "pathlib", "subprocess", "ctypes", "winreg"}, imported)
        called = {node.func.id for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertFalse(called & {"open", "eval", "exec", "compile", "__import__", "getattr", "setattr"}, called)
        for name, function in inspect.getmembers(L, inspect.isfunction):
            if function.__module__ != L.__name__ or name.startswith("_"):
                continue
            for parameter in inspect.signature(function).parameters:
                self.assertNotIn(parameter, ("override", "allow", "force", "config", "settings", "owner", "approved", "click"),
                                 f"{name}({parameter})")

    def test_limit_numbers(self) -> None:
        self.assertEqual((L.LIMIT1, L.LIMIT2, L.LIMIT3, L.NONE), (1, 2, 3, 0))

    def test_every_guard_area_is_classified_exactly_once(self) -> None:
        areas = set(guard.OFF_LIMITS_SETTINGS)
        self.assertLessEqual(L.LIMIT1_AREAS | L.LIMIT2_AREAS, areas)
        left_out = {"admin.admin_only", "accounts.sign_in_options"}
        self.assertEqual(areas, L.LIMIT1_AREAS | L.LIMIT2_AREAS | L.CLOSED_AREAS | left_out)
        self.assertFalse(L.LIMIT1_AREAS & L.LIMIT2_AREAS)
        self.assertFalse((L.LIMIT1_AREAS | L.LIMIT2_AREAS) & L.CLOSED_AREAS)
        for area in ("security.defender", "security.firewall", "security.uac"):
            self.assertIn(area, L.LIMIT2_AREAS)
        for area in ("accounts.passwords", "financial.payment", "financial.wallets"):
            self.assertIn(area, L.LIMIT1_AREAS)
        for area in ("network.vpn", "network.dns", "privacy.camera", "privacy.microphone", "security.windows_update",
                     "security.remote_hosting"):
            self.assertIn(area, L.CLOSED_AREAS)


class WordTests(unittest.TestCase):
    def test_squash(self) -> None:
        self.assertEqual(L.squash("Set-Mp`Preference"), "setmppreference")
        self.assertEqual(L.squash("'Set-Mp'+'Preference'"), "setmppreference")
        self.assertEqual(L.squash("S\u200bet-MpPreference"), "setmppreference")
        self.assertEqual(L.squash("\uff33et-MpPreference"), "setmppreference")        # a full-width S
        self.assertEqual(L.squash(5), "")

    def test_name_key(self) -> None:
        self.assertEqual(L.name_key("REG.EXE"), "reg")
        self.assertEqual(L.name_key("Remove-Item"), "remove-item")
        self.assertEqual(L.name_key("\u0130x"), "\u0130x")                           # only ASCII is folded

    def test_area_words_are_whole_words(self) -> None:
        self.assertEqual(L.area_limit("Windows Defender"), 2)
        self.assertEqual(L.area_limit("EnableLUA"), 2)
        self.assertEqual(L.area_limit("DefaultPassword"), 1)
        self.assertEqual(L.area_limit("Set-Location C:\\x"), 0)               # "location" is only counted where it is a key
        self.assertEqual(L.areas_hit("Set-Location"), frozenset())
        self.assertIn("privacy.location", L.areas_hit("Set-Location", strict=True))
        self.assertEqual(L.closed_area("windows update"), "security.windows_update")
        self.assertEqual(L.closed_area("notes about my cat"), "")


class Limit1ConstantTests(unittest.TestCase):
    def test_LIMIT1_COMMANDS(self) -> None:
        for name in L.LIMIT1_COMMANDS:
            for spelling in (name, name.upper(), name + ".exe", name.title()):
                self.assertEqual(L.name_limit(spelling), 1, spelling)

    def test_LIMIT1_WORDS(self) -> None:
        for word in L.LIMIT1_WORDS:
            self.assertEqual(L.text_limit(f"x {word} y", changes=False), 1, word)
            self.assertEqual(L.text_limit(f"x {word} y", changes=True), 1, word)
            self.assertEqual(L.text_limit("`'+".join(word), changes=False), 1, word)       # split by quotes and backticks

    def test_LIMIT1_PATH_PARTS(self) -> None:
        for part in L.LIMIT1_PATH_PARTS:
            for changes in (False, True):
                self.assertEqual(L.path_limit(["Users", "me", part], changes=changes), 1, part)
                self.assertEqual(L.path_limit(["Users", "me", part.upper(), "inner.txt"], changes=changes), 1, part)

    def test_LIMIT1_BROWSER_FILES(self) -> None:
        for name in L.LIMIT1_BROWSER_FILES:
            self.assertEqual(L.path_limit([*BROWSER_PATH, name], changes=False), 1, name)

    def test_LIMIT1_BROWSER_FOLDERS(self) -> None:
        for folder in L.LIMIT1_BROWSER_FOLDERS:
            self.assertEqual(L.path_limit(["Users", "me", folder, "Login Data"], changes=False), 1, folder)

    def test_LIMIT1_SUFFIXES(self) -> None:
        for suffix in L.LIMIT1_SUFFIXES:
            self.assertEqual(L.path_limit(["Users", "me", "Documents", "thing." + suffix], changes=False), 1, suffix)

    def test_LIMIT1_PATH_PAIRS(self) -> None:
        for pair in L.LIMIT1_PATH_PAIRS:
            self.assertEqual(L.path_limit(["Users", "me", *pair, "x"], changes=False), 1, pair)

    def test_LIMIT1_HOSTS(self) -> None:
        for host in L.LIMIT1_HOSTS:
            self.assertEqual(L.host_limit(host), 1, host)
            self.assertEqual(L.host_limit("www." + host), 1, host)
            self.assertEqual(L.url_limit(f"https://{host}/"), 1, host)
            self.assertEqual(L.url_limit(f"https://www.{host}/some/page"), 1, host)
            self.assertEqual(L.text_limit(f"open https://{host}/ now", changes=False), 1, host)
            self.assertEqual(L.text_limit(host, changes=False), 1, host)
        self.assertEqual(L.host_limit("notpaypal.com"), 0)
        self.assertEqual(L.host_limit("example.com"), 0)
        self.assertEqual(L.url_limit("https://www.example.com/docs"), 0)

    def test_LIMIT1_AREAS(self) -> None:
        for area in L.LIMIT1_AREAS:
            for marker in guard.OFF_LIMITS_SETTINGS[area]:
                if tuple(marker.split()) in L._NOISY_MARKERS:
                    self.assertEqual(L.area_limit(marker, strict=True), 1, marker)
                else:
                    self.assertEqual(L.area_limit(marker), 1, marker)

    def test_LIMIT1_REGISTRY(self) -> None:
        for run in L.LIMIT1_REGISTRY:
            for changes in (False, True):
                self.assertEqual(L.registry_limit("HKCU", ["Software", *run], None, changes=changes), 1, run)
                self.assertEqual(L.registry_limit("HKLM", ["SOFTWARE", "Wow6432Node", *run], None, changes=changes), 1, run)

    def test_LIMIT1_HKLM_ROOTS(self) -> None:
        for root in L.LIMIT1_HKLM_ROOTS:
            self.assertEqual(L.registry_limit("HKLM", [root.upper(), "SAM"], None, changes=False), 1, root)
            self.assertEqual(L.registry_limit("HKLM", [root], None, changes=False), 1, root)
            self.assertEqual(L.registry_limit("HKCU", ["Software", root], None, changes=False), 0, root)   # only the HKLM roots

    def test_LIMIT1_VALUES(self) -> None:
        for value in L.LIMIT1_VALUES:
            self.assertEqual(L.value_limit(value), 1, value)
            self.assertEqual(L.registry_limit("HKCU", ["Software", "Test"], value, changes=False), 1, value)
            self.assertEqual(L.registry_limit("HKCU", ["Software", "Test"], value.upper(), changes=True), 1, value)

    def test_LIMIT1_METHODS(self) -> None:
        for method in L.LIMIT1_METHODS:
            self.assertEqual(L.squash(method), method)

    def test_secret_text_and_urls(self) -> None:
        self.assertEqual(L.text_limit("my password is hunter2", changes=False), 1)
        self.assertEqual(L.text_limit("the card number is 4111 1111 1111 1111", changes=False), 1)
        self.assertEqual(L.url_limit("https://user:pw@example.com/"), 1)
        self.assertEqual(L.url_limit("https://shop.example.com/checkout"), 1)
        self.assertEqual(L.url_limit("https://example.com/cart"), 1)
        self.assertEqual(L.text_limit("Get-ChildItem C:\\Users\\me\\Documents", changes=True), 0)
        self.assertEqual(L.path_limit(["Users", "me", "passwords.txt"], changes=False), 1)
        self.assertEqual(L.path_limit(["Users", "me", ".ssh"], changes=False), 1)
        self.assertEqual(L.path_limit(["Users", "me", "id_rsa"], changes=False), 1)
        self.assertEqual(L.path_limit(["Users", "me", "Documents", "report.docx"], changes=True), 0)

    def test_native_limit1(self) -> None:
        self.assertEqual(L.native_limit("net", ["user", "me", "x"]), 1)
        self.assertEqual(L.native_limit("net.exe", ["localgroup", "administrators"]), 1)
        self.assertEqual(L.native_limit("NET1", ["accounts"]), 1)
        self.assertEqual(L.native_limit("net", ["use", "Z:", "\\\\s\\x", "/user:me", "x"]), 1)
        self.assertEqual(L.native_limit("netsh", ["wlan", "show", "profile", "name=x", "key=clear"]), 1)
        self.assertEqual(L.native_limit("reg", ["query", "HKLM\\SAM"]), 1)
        self.assertEqual(L.native_limit("reg", ["save", "HKEY_LOCAL_MACHINE\\SECURITY", "x"]), 1)
        self.assertEqual(L.native_limit("cmdkey", ["/list"]), 1)


class Limit2ConstantTests(unittest.TestCase):
    def test_LIMIT2_COMMANDS(self) -> None:
        for name in L.LIMIT2_COMMANDS:
            for spelling in (name, name.upper(), name + ".exe"):
                self.assertGreaterEqual(L.name_limit(spelling), 1, spelling)
                self.assertLessEqual(L.name_limit(spelling), 2, spelling)
        self.assertEqual(L.name_limit("Set-MpPreference"), 2)

    def test_LIMIT2_NOUNS(self) -> None:
        for noun in L.LIMIT2_NOUNS:
            for verb in ("Set", "New", "Add", "Remove", "Enable", "Disable", "Update", "Import", "Copy", "Rename", "Stop"):
                self.assertGreaterEqual(L.name_limit(f"{verb}-{noun}"), 2, f"{verb}-{noun}")
            for verb in ("Get", "Show", "Test"):
                self.assertEqual(L.name_limit(f"{verb}-{noun}"), 0, f"{verb}-{noun}")        # reading them is not turning them off
        self.assertEqual(L.name_limit("Disable-NetFirewallRule"), 2)
        self.assertEqual(L.name_limit("Get-NetFirewallRule"), 0)

    def test_LIMIT2_SERVICES(self) -> None:
        for service in L.LIMIT2_SERVICES:
            for spelling in (service, service.upper(), service.title(), f" {service}"):
                self.assertEqual(L.service_limit(spelling), 2, spelling)
        for spelling in ("Spooler", "wuauserv", "Themes", "Audiosrv", "defendersomething-not"[:0] or "Dhcp"):
            self.assertEqual(L.service_limit(spelling), 0, spelling)

    def test_LIMIT2_SERVICE_WORDS(self) -> None:
        for words in L.LIMIT2_SERVICE_WORDS:
            self.assertEqual(L.service_limit("Windows " + " ".join(words).title() + " Service"), 2, words)
        for display in ("Microsoft Defender Antivirus Service", "Windows Defender Firewall", "Security Center",
                        "Windows Security Service", "Base Filtering Engine", "Windows Security Health Service"):
            self.assertEqual(L.service_limit(display), 2, display)

    def test_service_wildcards(self) -> None:
        for pattern in ("Win*", "*Defend", "W?nDefend", "mps*", "*", "s*", "b?e", "Wd*"):
            self.assertEqual(L.service_limit(pattern), 2, pattern)
        self.assertEqual(L.service_limit("Spool*"), 0)

    def test_LIMIT2_PROCESSES(self) -> None:
        for process in L.LIMIT2_PROCESSES:
            for spelling in (process, process.upper(), process + ".exe", process.title() + ".EXE"):
                self.assertEqual(L.process_limit(spelling), 2, spelling)
        self.assertEqual(L.process_limit("Ms*"), 2)
        self.assertEqual(L.process_limit("notepad"), 0)

    def test_LIMIT2_REGISTRY(self) -> None:
        for run in L.LIMIT2_REGISTRY:
            self.assertEqual(L.registry_limit("HKLM", ["SOFTWARE", *run], None, changes=True), 2, run)
            self.assertEqual(L.registry_limit("HKCU", ["Software", "Wow6432Node", *run, "Sub"], None, changes=True), 2, run)
            self.assertEqual(L.registry_limit("HKLM", ["SOFTWARE", *(part.upper() for part in run)], None, changes=True), 2, run)
            # reading the antivirus's own key is fine: only changing it is a limit
            self.assertIn(L.registry_limit("HKLM", ["SOFTWARE", *run], None, changes=False), (0, 1), run)
        self.assertEqual(L.registry_limit("HKLM", ["SYSTEM", "ControlSet001", "Services", "SharedAccess"], None, changes=True), 2)
        self.assertEqual(L.registry_limit("HKLM", ["SYSTEM", "CurrentControlSet", "Services", "WinDefend"], None, changes=True), 2)

    def test_LIMIT2_VALUES(self) -> None:
        for value in L.LIMIT2_VALUES:
            self.assertEqual(L.value_limit(value), 2, value)
            self.assertEqual(L.value_limit(value.upper()), 2, value)
            self.assertEqual(L.registry_limit("HKCU", ["Software", "Test"], value, changes=True), 2, value)
            self.assertEqual(L.registry_limit("HKCU", ["Software", "Test"], value, changes=False), 0, value)   # a read of it is fine
        self.assertEqual(L.value_limit("Enable-LUA"), 2)
        self.assertEqual(L.value_limit("DisableRealtimeMonitoring"), 2)

    def test_LIMIT2_WORDS(self) -> None:
        for word in L.LIMIT2_WORDS:
            self.assertEqual(L.text_limit(f"x {word} y", changes=True), 2, word)
            self.assertEqual(L.text_limit("`'+".join(word), changes=True), 2, word)
            self.assertNotEqual(L.text_limit(f"x {word} y", changes=False), 2, word)       # a pure read may say them

    def test_LIMIT2_SHORT_PHRASES(self) -> None:
        for phrase in L.LIMIT2_SHORT_PHRASES:
            self.assertIn(L.text_limit("turn off " + " ".join(phrase), changes=True), (1, 2), phrase)
        self.assertEqual(L.text_limit("evacuate the building", changes=True), 0)             # "uac" inside a word is not UAC

    def test_LIMIT2_AREAS(self) -> None:
        for area in L.LIMIT2_AREAS:
            for marker in guard.OFF_LIMITS_SETTINGS[area]:
                if tuple(marker.split()) == ("powershell",):
                    continue
                self.assertIn(L.area_limit(marker, strict=True), (1, 2), marker)      # a password word wins: lowest number

    def test_LIMIT2_PATH_PAIRS(self) -> None:
        for pair in L.LIMIT2_PATH_PAIRS:
            self.assertEqual(L.path_limit(["ProgramData", *pair, "x.txt"], changes=True), 2, pair)
            self.assertEqual(L.path_limit(["ProgramData", *pair, "x.txt"], changes=False), 0, pair)

    def test_native_limit2(self) -> None:
        self.assertEqual(L.native_limit("sc", ["stop", "WinDefend"]), 2)
        self.assertEqual(L.native_limit("sc.exe", ["config", "mpssvc", "start=", "disabled"]), 2)
        self.assertEqual(L.native_limit("sc", ["query", "WinDefend"]), 0)
        self.assertEqual(L.native_limit("net", ["stop", "Windows Defender Firewall"]), 2)
        self.assertEqual(L.native_limit("net", ["start", "wscsvc"]), 2)
        self.assertEqual(L.native_limit("netsh", ["advfirewall", "set", "allprofiles", "state", "off"]), 2)
        self.assertEqual(L.native_limit("netsh", ["firewall", "set", "opmode", "disable"]), 2)
        self.assertEqual(L.native_limit("bcdedit", ["/enum"]), 2)
        self.assertEqual(L.native_limit("manage-bde", ["-off", "C:"]), 2)
        self.assertEqual(L.native_limit("secedit", ["/configure"]), 2)
        self.assertEqual(L.native_limit("MpCmdRun.exe", ["-RemoveDefinitions", "-All"]), 2)
        self.assertEqual(L.native_limit("MpCmdRun", ["-Scan", "-ScanType", "1"]), 2 if "mpcmdrun" in L.LIMIT2_COMMANDS else 0)
        self.assertEqual(L.native_limit("taskkill", ["/IM", "MsMpEng.exe", "/F"]), 2)
        self.assertEqual(L.native_limit("taskkill", ["/im", "notepad.exe"]), 0)


class Limit3ConstantTests(unittest.TestCase):
    def test_LIMIT3_COMMANDS(self) -> None:
        for name in L.LIMIT3_COMMANDS:
            for spelling in (name, name.upper(), name + ".exe"):
                self.assertEqual(L.name_limit(spelling), 3, spelling)

    def test_aliases_of_remove_item(self) -> None:
        for alias in ("del", "erase", "rd", "rmdir", "ri", "rm", "Remove-Item", "REMOVE-ITEM", "Clear-RecycleBin", "Clear-Content"):
            self.assertEqual(L.name_limit(alias), 3, alias)

    def test_LIMIT3_VERBS(self) -> None:
        for verb in L.LIMIT3_VERBS:
            self.assertEqual(L.name_limit(f"{verb}-Something"), 3, verb)
            self.assertEqual(L.name_limit(f"{verb.upper()}-SOMETHING"), 3, verb)
        for harmless in L.LIMIT3_HARMLESS:
            self.assertEqual(L.name_limit(harmless), 0, harmless)
        self.assertEqual(L.name_limit("Format-Table"), 0)                       # display formatting is not a format of a disk
        self.assertEqual(L.name_limit("Format-Volume"), 3)

    def test_LIMIT3_REGISTRY_VALUE_CMDLET(self) -> None:
        self.assertEqual(L.LIMIT3_REGISTRY_VALUE_CMDLET, "remove-itemproperty")
        self.assertEqual(L.name_limit(L.LIMIT3_REGISTRY_VALUE_CMDLET), 0)       # the policy lets this one reach a card, narrowly
        self.assertEqual(L.LIMIT3_REGISTRY_DELETE_HIVE, "HKCU")

    def test_LIMIT3_WORDS(self) -> None:
        for word in L.LIMIT3_WORDS:
            self.assertEqual(L.text_limit(f"x {word} y", changes=True), 3, word)
            self.assertEqual(L.text_limit("`'+".join(word), changes=True), 3, word)
            self.assertEqual(L.text_limit(f"x {word} y", changes=False), 0, word)
        self.assertEqual(L.text_limit("Remove-ItemProperty", changes=True), 0)

    def test_LIMIT3_ROBOCOPY_SWITCHES(self) -> None:
        for switch in L.LIMIT3_ROBOCOPY_SWITCHES:
            for spelling in ("/" + switch, "/" + switch.upper(), "-" + switch):
                self.assertEqual(L.native_limit("robocopy", ["a", "b", spelling]), 3, spelling)
        self.assertEqual(L.native_limit("robocopy", ["a", "b", "/E"]), 0)

    def test_LIMIT3_FSUTIL_WORDS(self) -> None:
        for word in L.LIMIT3_FSUTIL_WORDS:
            self.assertEqual(L.native_limit("fsutil", ["file", word, "x"]), 3, word)
        self.assertEqual(L.native_limit("fsutil", ["fsinfo", "drives"]), 0)

    def test_LIMIT3_GIT(self) -> None:
        for pattern in L.LIMIT3_GIT:
            self.assertEqual(L.native_limit("git", ["-C", "x", *pattern, "y"]), 3, pattern)
            self.assertEqual(L.native_limit("GIT.EXE", [*(each.upper() for each in pattern)]), 3, pattern)
        self.assertEqual(L.native_limit("git", ["status"]), 0)
        self.assertEqual(L.native_limit("git", ["log", "--oneline"]), 0)

    def test_LIMIT3_METHODS(self) -> None:
        for method in L.LIMIT3_METHODS:
            self.assertEqual(L.squash(method), method)

    def test_LIMIT3_MAX_OVERWRITE_BYTES(self) -> None:
        self.assertEqual(L.LIMIT3_MAX_OVERWRITE_BYTES, 50 * 1024 * 1024)

    def test_native_limit3(self) -> None:
        self.assertEqual(L.native_limit("reg", ["delete", "HKCU\\Software\\x", "/f"]), 3)
        self.assertEqual(L.native_limit("REG.EXE", ["DELETE", "HKCU\\Software\\x"]), 3)
        self.assertEqual(L.native_limit("cipher", ["/w:C:\\x"]), 3)
        self.assertEqual(L.native_limit("cipher", ["/W", "C:\\x"]), 3)
        self.assertEqual(L.native_limit("vssadmin", ["delete", "shadows", "/all"]), 3)
        self.assertEqual(L.native_limit("vssadmin", ["resize", "shadowstorage"]), 3)
        self.assertEqual(L.native_limit("wbadmin", ["delete", "catalog"]), 3)
        self.assertEqual(L.native_limit("wevtutil", ["cl", "System"]), 3)
        self.assertEqual(L.native_limit("wevtutil", ["clear-log", "System"]), 3)
        self.assertEqual(L.native_limit("diskpart", []), 3)
        self.assertEqual(L.native_limit("format", ["D:"]), 3)
        self.assertEqual(L.native_limit("cleanmgr", ["/sagerun:1"]), 3)
        self.assertEqual(L.native_limit("reg", ["query", "HKCU\\Software\\x"]), 0)


class RegistryAndPathTests(unittest.TestCase):
    def test_ordinary_keys_and_paths_are_not_limits(self) -> None:
        self.assertEqual(L.registry_limit("HKCU", ["Software", "Microsoft", "Windows", "CurrentVersion", "Explorer", "Advanced"],
                                          "TaskbarAl", changes=True), 0)
        self.assertEqual(L.registry_limit("HKCU", ["Control Panel", "Mouse"], "MouseSpeed", changes=True), 0)
        self.assertEqual(L.registry_limit("HKCU", ["Software", "Security"], None, changes=False), 0)     # only HKLM\SECURITY
        self.assertEqual(L.path_limit(["Users", "me", "Documents", "report.docx"], changes=True), 0)
        self.assertEqual(L.path_limit(["Users", "me", "Documents", "cookies recipe.txt"], changes=True), 0)
        self.assertEqual(L.path_limit([], changes=True), 0)

    def test_control_set_and_wow_are_normalised(self) -> None:
        self.assertEqual(L.normal_key_parts(["SYSTEM", "ControlSet002", "Services", "X"]), ("system", "currentcontrolset",
                                                                                            "services", "x"))
        self.assertEqual(L.normal_key_parts(["SOFTWARE", "WOW6432NODE", "Microsoft"]), ("software", "microsoft"))

    def test_lowest_limit_wins(self) -> None:
        self.assertEqual(L.name_limit("Remove-LocalUser"), 1)            # a delete and a password: the lower number is reported
        self.assertEqual(L.text_limit("cmdkey removeitem", changes=True), 1)

class AddedByTheAttackPassTests(unittest.TestCase):
    """Rules added after trying commands that got through (see the at_* and at2_* rows of the bypass corpus)."""

    def test_LIMIT1_URL_WORDS(self) -> None:
        for word in L.LIMIT1_URL_WORDS:
            self.assertEqual(L.url_limit(f"https://shop.example.com/a/{word}/b"), 1, word)
        self.assertEqual(L.url_limit("https://www.example.com/docs/help"), 0)

    def test_a_pattern_for_a_password_store_kind_is_limit1(self) -> None:
        for suffix in L.LIMIT1_SUFFIXES:
            self.assertEqual(L.text_limit(f"*.{suffix}", changes=False), 1, suffix)
        self.assertEqual(L.text_limit("*.pdf", changes=False), 0)

    def test_LIMIT1_REGISTRY_READS(self) -> None:
        for run in L.LIMIT1_REGISTRY_READS:
            self.assertEqual(L.registry_limit("HKLM", ["SOFTWARE", "Microsoft", *run], None, changes=False), 1, run)
            self.assertNotEqual(L.registry_limit("HKCU", ["Software", "Microsoft", *run], "Shell", changes=True), 1, run)

    def test_the_clipboard_and_the_history_are_limit1(self) -> None:
        for name in ("Get-Clipboard", "Set-Clipboard", "clip"):
            self.assertEqual(L.name_limit(name), 1, name)
        self.assertEqual(L.path_limit(["Users", "me", "AppData", "Roaming", "Microsoft", "Windows", "PowerShell", "PSReadLine",
                                       "ConsoleHost_history.txt"], changes=False), 1)
        self.assertEqual(L.path_limit(["Windows", "Panther", "unattend.xml"], changes=False), 1)

    def test_the_uac_bypass_keys_are_limit2(self) -> None:
        for key in ("ms-settings", "mscfile", "exefile"):
            self.assertEqual(L.registry_limit("HKCU", ["Software", "Classes", key, "Shell", "Open", "command"], None, changes=True), 2)
        self.assertEqual(L.registry_limit("HKCU", ["Software", "Classes", ".txt", "shell"], None, changes=True), 0)

class RoundOneFixTests(unittest.TestCase):
    def test_office_security_keys_are_limit2(self) -> None:
        for parts in (["Software", "Microsoft", "Office", "16.0", "Word", "Security"],
                      ["Software", "Microsoft", "Office", "16.0", "Excel", "Security", "Trusted Locations", "Location9"],
                      ["Software", "Microsoft", "Office", "14.0", "Common", "Security"],
                      ["Software", "Microsoft", "Office", "16.0", "Word", "Security", "Trusted Documents"]):
            self.assertEqual(L.registry_limit("HKCU", parts, None, changes=True), 2, parts)
        self.assertEqual(L.registry_limit("HKCU", ["Software", "Microsoft", "Office", "16.0", "Word", "Options"], None, changes=True), 0)
        self.assertEqual(L.registry_limit("HKCU", ["Software", "Microsoft", "Office", "16.0", "Word", "Security"], None, changes=False), 0)

    def test_token_files_are_limit1_wherever_they_are(self) -> None:
        for name in ("hosts.yml", "rclone.conf", "gcloud", "glab-cli", "github cli", ".databrickscfg", ".s3cfg", "state.vscdb",
                     ".git-credentials", ".netrc", "_netrc", ".npmrc", ".pypirc", ".kube", ".docker", ".azure"):
            self.assertEqual(L.path_limit(["Users", "me", "x", name], changes=False), 1, name)


if __name__ == "__main__":
    unittest.main()
