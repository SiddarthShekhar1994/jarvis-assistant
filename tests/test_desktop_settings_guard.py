"""The guard around Windows settings recipes (plan "Jarvis changes Windows settings", sections 2 and 3): the real seam
(desktop.settings_recipes.Win32Settings: its constructor and EVERY public method raise RealBackendInTests while the test
guard is on, before any OS entry point they could reach - each booby-trapped meanwhile -, each is marked ``reaches_os``,
each re-checks its arguments), the off-limits areas (guard.OFF_LIMITS_SETTINGS: one case per area, a made-up touch for it
is refused), the HKCU-only rule, and the recipes' own touches. Nothing here changes the real PC: the real methods only run
with the guard switched off against booby-trapped helpers, or against a temporary folder (the .rdp file paths).
"""

from __future__ import annotations

import ast
import builtins
import ctypes
import os
import re
import tempfile
import threading
import time
import unittest
import winreg
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

from briefing_reader.desktop import backend as dbk
from briefing_reader.desktop import guard
from briefing_reader.desktop import settings_guided as sg
from briefing_reader.desktop import settings_journal as sj
from briefing_reader.desktop import settings_display, settings_startup, settings_temp
from briefing_reader.desktop import settings_recipes as sr
from briefing_reader.desktop import settings_watch as sw
from tests.desktop_fakes import FakeSettings

Touch = sr.Touch
_CALLS: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {
    "client_area_animation": ((), {}), "set_client_area_animation": ((True,), {}), "minmax_animation": ((), {}),
    "set_minmax_animation": ((True,), {}), "visual_fx_setting": ((), {}), "set_visual_fx_setting": ((3,), {}),
    "broadcast_change": ((), {}), "rdp_files": ((), {}), "read_file": (("C:\\Pretend\\Home PC.rdp",), {}),
    "write_file": (("C:\\Pretend\\Home PC.rdp", b"x"), {}),
    "app_theme": ((), {}), "set_app_theme": ((0,), {}), "system_theme": ((), {}), "set_system_theme": ((0,), {}),
    "file_ext_hidden": ((), {}), "set_file_ext_hidden": ((0,), {}), "hidden_items": ((), {}),
    "set_hidden_items": ((1,), {}), "awake_until": ((), {}), "hold_awake": ((2_000_000_000,), {}),
    "release_awake": ((), {}), "notify_shell_change": ((), {}),
    "open_settings_page": (("sound",), {}), "dnd_state": ((), {}),
    # part 5
    "startup_entries": ((), {}), "set_startup_flag": (("run", "Pretend App", b"\x03" + bytes(11)), {}),
    "temp_scan": ((1_700_000_000.0,), {}), "recycle_temp_file": (("C:\\Pretend\\AppData\\Local\\Temp\\a.tmp",), {}),
    "restore_temp_file": (("C:\\Pretend\\AppData\\Local\\Temp\\a.tmp", 10, 1.0, 2.0), {}),
    "monitor_levels": ((), {}), "set_monitor_level": ((1, 50), {}),
}
_HELPERS = ("_spi_function", "_spi_bool", "_spi_set_bool", "_animation_info", "_registry_read", "_registry_write",
            "_broadcast", "_documents_folder", "_scan_rdp", "_read_small", "_atomic_write", "_kernel32", "_power_hold",
            "_power_release", "_notify_shell")


def _public(cls: type) -> set[str]:
    return {name for name in vars(cls) if not name.startswith("_") and callable(getattr(cls, name))}


def hkcu(*parts: str) -> Touch:
    return Touch(sr.HKCU, "HKCU\\" + "\\".join(parts))


class _Trapped:
    """Booby traps for every OS entry point of the real seam: reaching one (on this thread) fails the test."""

    def __init__(self, test: unittest.TestCase) -> None:
        self.test = test
        self.reached: list[str] = []
        self.caller = threading.current_thread()

    def trap(self, label: str, original: Any) -> Any:
        def trapped(*args: Any, **kwargs: Any) -> Any:
            if threading.current_thread() is self.caller:
                self.reached.append(label)
                raise AssertionError(f"the real settings reached {label}")
            return original(*args, **kwargs)
        return trapped

    def patches(self, helpers: tuple[str, ...] = _HELPERS) -> list[Any]:
        found = [mock.patch.object(sr, name, self.trap(name, getattr(sr, name))) for name in helpers]
        if helpers:                                    # part 5's OS entry points (the startup list, the monitors, the Temp folder)
            found += [mock.patch.object(module, name, self.trap(f"{module.__name__}.{name}", getattr(module, name)))
                      for module, name in ((settings_startup, "read_entries"), (settings_startup, "write_flag"),
                                           (settings_display, "read_levels"), (settings_display, "set_level"),
                                           (settings_display, "_each_monitor"), (sr.Win32Settings, "_temp_cleaner"))]
        found += [mock.patch.object(ctypes, "WinDLL", self.trap("ctypes.WinDLL", ctypes.WinDLL)),
                  mock.patch.object(winreg, "OpenKey", self.trap("winreg.OpenKey", winreg.OpenKey)),
                  mock.patch.object(winreg, "CreateKeyEx", self.trap("winreg.CreateKeyEx", winreg.CreateKeyEx)),
                  mock.patch.object(winreg, "SetValueEx", self.trap("winreg.SetValueEx", winreg.SetValueEx)),
                  mock.patch.object(os, "scandir", self.trap("os.scandir", os.scandir)),
                  mock.patch.object(os, "replace", self.trap("os.replace", os.replace)),
                  mock.patch.object(builtins, "open", self.trap("open", builtins.open))]
        return found


# --------------------------------------------------------------------------
# The real seam and its test guard
# --------------------------------------------------------------------------

class RealSettingsGuardTests(unittest.TestCase):
    """Every public method of the real seam raises RealBackendInTests while the test guard is on. One test per method;
    nothing is ever constructed (object.__new__)."""

    def call_refused(self, name: str) -> None:
        settings = object.__new__(sr.Win32Settings)
        args, kwargs = _CALLS[name]
        trapped = _Trapped(self)
        started = [patch for patch in trapped.patches()]
        for patch in started:
            patch.start()
        try:
            with self.assertRaises(dbk.RealBackendInTests):
                getattr(settings, name)(*args, **kwargs)
        finally:
            for patch in reversed(started):
                patch.stop()
        self.assertEqual(trapped.reached, [])

    def test_every_public_method_is_guarded_and_tested(self) -> None:
        methods = _public(sr.Win32Settings)
        self.assertEqual(methods, set(_CALLS))
        self.assertEqual(methods, _public(sr.SettingsBackend))                # the Protocol: the same methods
        self.assertLessEqual(methods, _public(FakeSettings))                  # ... and the fake has every one
        for name in methods:
            with self.subTest(method=name):
                self.assertTrue(getattr(getattr(sr.Win32Settings, name), "reaches_os", False))
                self.assertTrue(callable(getattr(self, f"test_{name}_raises_under_the_guard", None)))

    def test_the_real_one_is_never_constructed_in_a_test(self) -> None:
        self.assertTrue(dbk.real_backend_blocked())
        with self.assertRaises(dbk.RealBackendInTests):
            sr.Win32Settings()
        with self.assertLogs("briefing_reader.desktop.settings_recipes", "WARNING"):
            self.assertIsNone(sr.SettingsControl(sr.Win32Settings, "journal").backend())   # the app's default: no settings here

    def test_called_unbound_it_raises_too(self) -> None:
        for name, (args, kwargs) in _CALLS.items():
            with self.subTest(method=name), self.assertRaises(dbk.RealBackendInTests):
                getattr(sr.Win32Settings, name)(None, *args, **kwargs)

    def test_client_area_animation_raises_under_the_guard(self) -> None:
        self.call_refused("client_area_animation")

    def test_set_client_area_animation_raises_under_the_guard(self) -> None:
        self.call_refused("set_client_area_animation")

    def test_minmax_animation_raises_under_the_guard(self) -> None:
        self.call_refused("minmax_animation")

    def test_set_minmax_animation_raises_under_the_guard(self) -> None:
        self.call_refused("set_minmax_animation")

    def test_visual_fx_setting_raises_under_the_guard(self) -> None:
        self.call_refused("visual_fx_setting")

    def test_set_visual_fx_setting_raises_under_the_guard(self) -> None:
        self.call_refused("set_visual_fx_setting")

    def test_broadcast_change_raises_under_the_guard(self) -> None:
        self.call_refused("broadcast_change")

    def test_rdp_files_raises_under_the_guard(self) -> None:
        self.call_refused("rdp_files")

    def test_read_file_raises_under_the_guard(self) -> None:
        self.call_refused("read_file")

    def test_write_file_raises_under_the_guard(self) -> None:
        self.call_refused("write_file")

    def test_app_theme_raises_under_the_guard(self) -> None:
        self.call_refused("app_theme")

    def test_set_app_theme_raises_under_the_guard(self) -> None:
        self.call_refused("set_app_theme")

    def test_system_theme_raises_under_the_guard(self) -> None:
        self.call_refused("system_theme")

    def test_set_system_theme_raises_under_the_guard(self) -> None:
        self.call_refused("set_system_theme")

    def test_file_ext_hidden_raises_under_the_guard(self) -> None:
        self.call_refused("file_ext_hidden")

    def test_set_file_ext_hidden_raises_under_the_guard(self) -> None:
        self.call_refused("set_file_ext_hidden")

    def test_hidden_items_raises_under_the_guard(self) -> None:
        self.call_refused("hidden_items")

    def test_set_hidden_items_raises_under_the_guard(self) -> None:
        self.call_refused("set_hidden_items")

    def test_awake_until_raises_under_the_guard(self) -> None:
        self.call_refused("awake_until")

    def test_hold_awake_raises_under_the_guard(self) -> None:
        self.call_refused("hold_awake")

    def test_release_awake_raises_under_the_guard(self) -> None:
        self.call_refused("release_awake")

    def test_notify_shell_change_raises_under_the_guard(self) -> None:
        self.call_refused("notify_shell_change")

    def test_open_settings_page_raises_under_the_guard(self) -> None:
        self.call_refused("open_settings_page")

    def test_dnd_state_raises_under_the_guard(self) -> None:
        self.call_refused("dnd_state")

    def test_startup_entries_raises_under_the_guard(self) -> None:
        self.call_refused("startup_entries")

    def test_set_startup_flag_raises_under_the_guard(self) -> None:
        self.call_refused("set_startup_flag")

    def test_temp_scan_raises_under_the_guard(self) -> None:
        self.call_refused("temp_scan")

    def test_recycle_temp_file_raises_under_the_guard(self) -> None:
        self.call_refused("recycle_temp_file")

    def test_restore_temp_file_raises_under_the_guard(self) -> None:
        self.call_refused("restore_temp_file")

    def test_monitor_levels_raises_under_the_guard(self) -> None:
        self.call_refused("monitor_levels")

    def test_set_monitor_level_raises_under_the_guard(self) -> None:
        self.call_refused("set_monitor_level")

    def test_the_part_five_modules_raise_under_the_guard_on_their_own(self) -> None:
        """Their OS-side functions check the test guard themselves (not only the seam in front of them)."""
        for label, call in (("read_entries", settings_startup.read_entries),
                            ("write_flag", lambda: settings_startup.write_flag("run", "Pretend App", None)),
                            ("read_levels", settings_display.read_levels),
                            ("set_level", lambda: settings_display.set_level(1, 50))):
            with self.subTest(function=label), self.assertRaises(dbk.RealBackendInTests):
                call()


class RealSettingsArgumentTests(unittest.TestCase):
    """With the test guard switched off - and every OS entry point booby-trapped - each real method still refuses what it
    must not do ("refused by the last guard") before it reaches the OS."""

    def setUp(self) -> None:
        self.trapped = _Trapped(self)
        self.started = self.trapped.patches()
        for patch in self.started:
            patch.start()
            self.addCleanup(patch.stop)
        guard_off = mock.patch.dict(os.environ, {dbk.TEST_GUARD_ENV: ""})
        guard_off.start()
        self.addCleanup(guard_off.stop)
        self.settings = object.__new__(sr.Win32Settings)

    def tearDown(self) -> None:
        self.assertEqual(self.trapped.reached, [])

    def test_a_setter_takes_a_real_bool_only(self) -> None:
        for name in ("set_client_area_animation", "set_minmax_animation"):
            for value in (1, 0, "on", None, 1.0, [True]):
                with self.subTest(method=name, value=value), self.assertRaises(ValueError):
                    getattr(self.settings, name)(value)

    def test_the_preset_is_zero_to_three_only(self) -> None:
        for value in (-1, 4, 99, True, False, "3", None, 2.0):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.settings.set_visual_fx_setting(value)

    def test_the_new_registry_setters_take_their_own_numbers_only(self) -> None:
        for name, bad in (("set_app_theme", (-1, 2, 5, True, False, "0", None, 1.0)),
                          ("set_system_theme", (-1, 2, 5, True, False, "1", None, 0.0)),
                          ("set_file_ext_hidden", (-1, 2, 5, True, False, "0", None)),
                          ("set_hidden_items", (-1, 0, 3, True, False, "1", None, 2.0))):
            for value in bad:
                with self.subTest(method=name, value=value), self.assertRaises(ValueError):
                    getattr(self.settings, name)(value)

    def test_a_hold_is_for_a_whole_second_in_the_next_twelve_hours_only(self) -> None:
        now = time.time()
        for until in (0, -5, int(now) - 10, int(now) + 13 * 3600 + 1, int(now) + 10 ** 9, True, float(now) + 60, "99999",
                      None):
            with self.subTest(until=until), self.assertRaises(ValueError):
                self.settings.hold_awake(until)                                    # type: ignore[arg-type]

    def test_a_broadcast_area_is_one_of_three(self) -> None:
        for area in ("", "Policy", "intl", "Environment", "visualeffects", None, 7, "ShellState "):
            with self.subTest(area=area), self.assertRaises(ValueError):
                self.settings.broadcast_change(area)                               # type: ignore[arg-type]
        self.assertEqual(sr.BROADCAST_AREAS, ("VisualEffects", "ImmersiveColorSet", "ShellState"))

    def test_a_file_is_written_only_as_bytes_within_the_size_cap(self) -> None:
        for data in ("text", bytearray(b"x"), None, b"x" * (sr.MAX_RDP_BYTES + 1)):
            with self.subTest(data=type(data).__name__), self.assertRaises(ValueError):
                self.settings.write_file("C:\\Pretend\\Home PC.rdp", data)        # type: ignore[arg-type]

    def test_a_path_the_listing_does_not_have_is_refused(self) -> None:
        folder, listed = "C:\\Pretend", "C:\\Pretend\\Home PC.rdp"      # pretend: no file is ever touched here
        with mock.patch.object(sr, "_documents_folder", lambda: folder),                 mock.patch.object(sr, "_scan_rdp", lambda where: (listed,)):
            for path in ("C:\\Pretend\\other.rdp", "C:\\Windows\\win.ini", "", None, 7,
                         "C:\\Pretend\\..\\Home PC.rdp"):
                with self.subTest(path=path):
                    with self.assertRaises(ValueError):
                        self.settings.read_file(path)                         # type: ignore[arg-type]
                    with self.assertRaises(ValueError):
                        self.settings.write_file(path, b"x")                  # type: ignore[arg-type]


    def test_a_startup_flag_is_for_a_users_own_entry_with_real_bytes_only(self) -> None:
        good = b"\x03" + bytes(11)
        for origin, name, data in (("machine", "Pretend App", good), ("HKLM", "Pretend App", good), ("", "Pretend App", good),
                                   (None, "Pretend App", good), ("run", "", good), ("run", None, good), ("run", 7, good),
                                   ("run", "Pretend App", "text"), ("run", "Pretend App", b""), ("folder", "x.lnk", bytearray(b"x")),
                                   ("run", "Pretend App", b"x" * (settings_startup.MAX_FLAG_BYTES + 1))):
            with self.subTest(origin=origin, name=name, data=type(data).__name__), self.assertRaises(ValueError):
                self.settings.set_startup_flag(origin, name, data)                    # type: ignore[arg-type]

    def test_a_monitor_is_numbered_from_one_and_a_level_is_a_percent(self) -> None:
        for number, percent in ((0, 50), (-1, 50), (settings_display.MAX_MONITORS + 1, 50), (True, 50), ("1", 50), (None, 50),
                                (1.0, 50), (1, -1), (1, 101), (1, True), (1, "50"), (1, None), (1, 50.0)):
            with self.subTest(number=number, percent=percent), self.assertRaises(ValueError):
                self.settings.set_monitor_level(number, percent)                      # type: ignore[arg-type]

    def test_the_temp_methods_take_plain_text_and_numbers_only(self) -> None:
        for now in (True, False, "now", None, [1.0]):
            with self.subTest(now=now), self.assertRaises(ValueError):
                self.settings.temp_scan(now)                                          # type: ignore[arg-type]
        for path in ("", None, 7, b"C:\\x", ["a"]):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.settings.recycle_temp_file(path)                                 # type: ignore[arg-type]
        for args in (("", 1, 1.0, 2.0), (None, 1, 1.0, 2.0), ("C:\\x", -1, 1.0, 2.0), ("C:\\x", True, 1.0, 2.0),
                     ("C:\\x", "1", 1.0, 2.0), ("C:\\x", 1, "1", 2.0), ("C:\\x", 1, 1.0, None), ("C:\\x", 1, True, 2.0)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.settings.restore_temp_file(*args)                                # type: ignore[arg-type]


class RealOpenPageTests(unittest.TestCase):
    """The one real way a Settings page is opened (part 6): with the test guard switched off - and the shell call
    replaced by one that only records - it takes an id of guard.SETTINGS_PAGES and nothing else, and what it passes on is
    that id's address."""

    def setUp(self) -> None:
        self.opened: list[str] = []
        for patch in (mock.patch.dict(os.environ, {dbk.TEST_GUARD_ENV: ""}),
                      mock.patch.object(dbk, "_shell_open", self.opened.append)):
            patch.start()
            self.addCleanup(patch.stop)
        self.settings = object.__new__(sr.Win32Settings)

    def test_a_listed_id_opens_its_own_address_only(self) -> None:
        for page, uri in guard.SETTINGS_PAGES.items():
            self.settings.open_settings_page(page)
            self.assertEqual(self.opened[-1], uri)
        self.assertEqual(len(self.opened), len(guard.SETTINGS_PAGES))

    def test_anything_else_is_refused_before_the_shell(self) -> None:
        for bad in ("", "Sound", "ms-settings:sound", "ms-settings:privacy", "privacy-camera", "windowsdefender",
                    "network-wifi", "signinoptions", "windowsupdate", "sound ", "sound/../privacy", None, 7, ["sound"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.settings.open_settings_page(bad)                              # type: ignore[arg-type]
        self.assertEqual(self.opened, [])

    def test_an_id_that_says_an_off_limits_area_is_refused_even_if_it_were_listed(self) -> None:
        listed = {**guard.SETTINGS_PAGES, "privacycamera": "ms-settings:privacy-webcam"}
        with mock.patch.object(guard, "SETTINGS_PAGES", listed), self.assertRaises(ValueError):
            self.settings.open_settings_page("privacycamera")
        self.assertEqual(self.opened, [])

    def test_the_control_opens_the_listed_ids_only_and_never_reaches_the_seam_for_the_rest(self) -> None:
        fake = FakeSettings()
        control = sr.SettingsControl(lambda: fake, "journal")
        control.open_page("sound")
        self.assertEqual(fake.opened, ["sound"])
        for bad in ("privacy", "ms-settings:sound", "", None, 3):
            with self.subTest(bad=bad), self.assertLogs("briefing_reader.desktop.settings_recipes", "WARNING"),                     self.assertRaises(ValueError):
                control.open_page(bad)                                             # type: ignore[arg-type]
        self.assertEqual(fake.opened, ["sound"])
        self.assertEqual(fake.methods(), ["open_settings_page"])                   # the refused ones never got there

    def test_the_read_back_is_one_of_three_words_and_never_raises(self) -> None:
        fake = FakeSettings()
        control = sr.SettingsControl(lambda: fake, "journal")
        for given, expected in (("on", "on"), ("off", "off"), ("unknown", "unknown"), ("maybe", "unknown")):
            fake.dnd = given
            self.assertEqual(control.read_dnd(), expected)
        fake.errors["dnd_state"] = OSError("no")
        self.assertEqual(control.read_dnd(), "unknown")
        gone = sr.SettingsControl(lambda: (_ for _ in ()).throw(OSError("none")), "journal")
        with self.assertLogs("briefing_reader.desktop.settings_recipes", "WARNING"):
            self.assertEqual(gone.read_dnd(), "unknown")
            with self.assertRaises(sr.SettingsUnavailable):
                gone.open_page("sound")


class RegistryPlacesTests(unittest.TestCase):
    def test_the_registry_helpers_only_take_a_place_a_recipe_lists(self) -> None:
        places = sr._registry_places()
        self.assertEqual(len(places), 5)
        for key, name in (("Software\\Made Up", "Value"), (sr.THEME_KEY, "HideFileExt"), (sr.ADVANCED_KEY, "AppsUseLightTheme"),
                          (sr.ADVANCED_KEY, "EnableLUA"), (sr.ADVANCED_KEY, "Start_TrackProgs"), ("", ""), (sr.VFX_KEY, "Other"),
                          ("Software\\Microsoft\\Windows\\CurrentVersion\\Policies\\Explorer", "NoDrives")):
            with self.subTest(key=key, name=name):
                self.assertNotIn((key, name), places)
        # the real helpers (not booby-trapped by name here: only the OS entry points are) refuse them before the OS
        started = _Trapped(self).patches(())
        for patch in started:
            patch.start()
            self.addCleanup(patch.stop)
        for key, name in (("Software\\Made Up", "Value"), (sr.THEME_KEY, "HideFileExt")):
            with self.assertRaises(ValueError):
                sr._registry_read(key, name)
            with self.assertRaises(ValueError):
                sr._registry_write(key, name, 1)


class RealHoldLogicTests(unittest.TestCase):
    """The real seam's one hold on the PC, with the two OS helpers (make and let go of the power request) replaced by
    pretend ones that only count: at most one hold, a new one replaces the end time, a hold never outlives its end, and
    letting go twice is harmless."""

    def setUp(self) -> None:
        self.made: list[object] = []
        self.let_go: list[object] = []

        def hold() -> object:
            handle = object()
            self.made.append(handle)
            return handle

        for patch in (mock.patch.dict(os.environ, {dbk.TEST_GUARD_ENV: ""}), mock.patch.object(sr, "_power_hold", hold),
                      mock.patch.object(sr, "_power_release", self.let_go.append)):
            patch.start()
            self.addCleanup(patch.stop)
        self.settings = object.__new__(sr.Win32Settings)
        self.start = int(time.time())

    def test_nothing_is_held_to_begin_with(self) -> None:
        self.assertIsNone(self.settings.awake_until())
        self.settings.release_awake()                                              # nothing: nothing happens
        self.assertEqual((self.made, self.let_go), ([], []))

    def test_one_hold_at_most_and_a_new_one_replaces_the_end(self) -> None:
        self.settings.hold_awake(self.start + 3600)
        self.assertEqual(self.settings.awake_until(), self.start + 3600)
        self.settings.hold_awake(self.start + 7200)
        self.assertEqual(self.settings.awake_until(), self.start + 7200)
        self.assertEqual(len(self.made), 1)                                        # the same request, a new end
        self.settings.release_awake()
        self.assertIsNone(self.settings.awake_until())
        self.assertEqual(self.let_go, self.made)
        self.settings.release_awake()                                              # twice is harmless
        self.assertEqual(len(self.let_go), 1)
        self.settings.hold_awake(self.start + 60)
        self.assertEqual(len(self.made), 2)                                        # a new request after letting go

    def test_a_hold_never_outlives_its_end(self) -> None:
        self.settings.hold_awake(self.start + 60)
        with mock.patch.object(time, "time", lambda: self.start + 61):
            self.assertIsNone(self.settings.awake_until())
        self.assertEqual(self.let_go, self.made)

    def test_two_instances_do_not_share_a_hold(self) -> None:
        other = object.__new__(sr.Win32Settings)
        self.settings.hold_awake(self.start + 3600)
        self.assertIsNone(other.awake_until())


class RealFilesInATemporaryFolderTests(unittest.TestCase):
    """The real seam's file methods, with the guard switched off and Documents pointed at a temporary folder: the
    listing, the reads and the replace - the only OS calls here are on files this test made."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name
        self.trapped = _Trapped(self)
        # the settings, the registry and the broadcast stay booby-trapped; the file helpers run (on the temp folder only)
        self.started = self.trapped.patches(("_spi_function", "_spi_bool", "_spi_set_bool", "_animation_info",
                                             "_registry_read", "_registry_write", "_broadcast"))
        for patch in self.started[:7]:
            patch.start()
            self.addCleanup(patch.stop)
        for patch in (mock.patch.dict(os.environ, {dbk.TEST_GUARD_ENV: ""}),
                      mock.patch.object(sr, "_documents_folder", lambda: self.folder)):
            patch.start()
            self.addCleanup(patch.stop)
        self.settings = object.__new__(sr.Win32Settings)

    def tearDown(self) -> None:
        self.assertEqual(self.trapped.reached, [])

    def make(self, name: str, data: bytes = b"connection type:i:7\r\n") -> str:
        path = os.path.join(self.folder, name)
        Path(path).write_bytes(data)
        return path

    def test_the_listing_is_top_level_rdp_files_at_most_three_by_name(self) -> None:
        names = ["b.rdp", "A.RDP", "d.rdp", "c.rdp", "e.rdp", "notes.txt", "rdp"]
        for name in names:
            self.make(name)
        os.mkdir(os.path.join(self.folder, "folder.rdp"))                       # a folder is not a file
        os.mkdir(os.path.join(self.folder, "inner"))
        self.make(os.path.join("inner", "deep.rdp"))                             # not top level
        found = self.settings.rdp_files()
        self.assertEqual([os.path.basename(path) for path in found], ["A.RDP", "b.rdp", "c.rdp"])
        self.assertTrue(all(os.path.dirname(path) == self.folder for path in found))

    def test_hidden_files_are_listed_and_too_big_ones_are_not(self) -> None:
        hidden = self.make("Hidden.rdp")
        ctypes.windll.kernel32.SetFileAttributesW(hidden, 0x2)                   # hidden - on this test's own temp file
        self.make("Huge.rdp", b"x" * (sr.MAX_RDP_BYTES + 1))
        self.assertEqual([os.path.basename(path) for path in self.settings.rdp_files()], ["Hidden.rdp"])

    def test_a_link_is_skipped(self) -> None:
        target = self.make("target.txt")
        link = os.path.join(self.folder, "Linked.rdp")
        try:
            os.symlink(target, link)
        except OSError:
            self.skipTest("this account may not make symbolic links")
        self.make("Plain.rdp")
        self.assertEqual([os.path.basename(path) for path in self.settings.rdp_files()], ["Plain.rdp"])

    def test_no_documents_folder_lists_nothing(self) -> None:
        with mock.patch.object(sr, "_documents_folder", lambda: None):
            self.assertEqual(self.settings.rdp_files(), ())
        with mock.patch.object(sr, "_documents_folder", lambda: os.path.join(self.folder, "missing")):
            self.assertEqual(self.settings.rdp_files(), ())

    def test_read_and_write_work_only_on_a_listed_path(self) -> None:
        path = self.make("Home PC.rdp", b"old")
        outside = os.path.join(self.folder, "inner")
        os.mkdir(outside)
        stray = self.make(os.path.join("inner", "Stray.rdp"))
        self.assertEqual(self.settings.read_file(path), b"old")
        self.settings.write_file(path, b"new bytes")
        self.assertEqual(Path(path).read_bytes(), b"new bytes")
        self.assertEqual(sorted(os.listdir(self.folder)), ["Home PC.rdp", "inner"])    # no temporary file left behind
        for refused in (stray, os.path.join(self.folder, "Other.rdp")):
            with self.assertRaises(ValueError):
                self.settings.read_file(refused)
            with self.assertRaises(ValueError):
                self.settings.write_file(refused, b"x")
        self.assertEqual(Path(stray).read_bytes(), b"connection type:i:7\r\n")

    def test_a_write_keeps_the_hidden_mark(self) -> None:
        path = self.make("Default.rdp", b"old")
        ctypes.windll.kernel32.SetFileAttributesW(path, 0x2)
        self.settings.write_file(path, b"new")
        self.assertEqual(Path(path).read_bytes(), b"new")
        self.assertTrue(os.stat(path).st_file_attributes & 0x2)

    def test_a_write_that_cannot_replace_leaves_the_old_file_and_no_temporary(self) -> None:
        path = self.make("Home PC.rdp", b"old")
        with mock.patch("os.replace", side_effect=PermissionError(13, "denied")), self.assertRaises(PermissionError):
            sr._atomic_write(path, b"new")
        self.assertEqual(Path(path).read_bytes(), b"old")
        self.assertEqual(os.listdir(self.folder), ["Home PC.rdp"])

    def test_a_file_over_the_cap_is_not_read(self) -> None:
        path = self.make("Home PC.rdp", b"x" * (sr.MAX_RDP_BYTES + 1))
        with self.assertRaises(ValueError):
            sr._read_small(path)


class SourceTests(unittest.TestCase):
    """What the settings modules' source may do: registry access under HKCU only; no import of validate (no cycle)."""

    def source(self, module: Any) -> str:
        return Path(module.__file__).read_text(encoding="utf-8")

    def test_the_registry_is_touched_under_hkcu_only(self) -> None:
        source = self.source(sr)
        self.assertEqual(set(re.findall(r"HKEY_[A-Z_]+", source)), {"HKEY_CURRENT_USER"})
        self.assertNotRegex(source, r"HKLM|HKCR|HKU\b|HKCC|LOCAL_MACHINE")
        self.assertEqual(sorted(set(re.findall(r"winreg\.(\w+)", source))),
                         ["CreateKeyEx", "HKEY_CURRENT_USER", "KEY_READ", "KEY_SET_VALUE", "OpenKey", "QueryValueEx",
                          "REG_DWORD", "SetValueEx"])
        self.assertEqual(sr.VFX_WHERE, "HKCU\\" + sr.VFX_KEY + "\\" + sr.VFX_VALUE)
        self.assertEqual(guard.setting_touch_problem(Touch(sr.HKCU, sr.VFX_WHERE)), "")
        for where in (sr.APPS_THEME_WHERE, sr.SYSTEM_THEME_WHERE, sr.FILE_EXT_WHERE, sr.HIDDEN_WHERE):
            self.assertEqual(guard.setting_touch_problem(Touch(sr.HKCU, where)), "")
        self.assertEqual(sr.APPS_THEME_WHERE, "HKCU\\" + sr.THEME_KEY + "\\AppsUseLightTheme")
        self.assertEqual(sr.HIDDEN_WHERE, "HKCU\\" + sr.ADVANCED_KEY + "\\Hidden")

    def test_the_power_request_is_the_one_system_required_request(self) -> None:
        source = self.source(sr)
        self.assertEqual(sr.POWER_REQUEST_SYSTEM_REQUIRED, 1)                        # PowerRequestSystemRequired
        self.assertEqual(sorted(set(re.findall(r"kernel\.(Power\w+|CloseHandle)", source))),
                         ["CloseHandle", "PowerClearRequest", "PowerCreateRequest", "PowerSetRequest"])
        self.assertNotRegex(source, r"SetThreadExecutionState|PowerRequestDisplayRequired|PowerRequestAwayMode|"
                                    r"PowerRequestExecutionRequired|powercfg|subprocess|os\.system")
        self.assertEqual(sr.POWER_REASON, "Jarvis: the owner asked to keep the PC awake")

    def test_the_startup_module_reads_hklm_and_writes_hkcu_only(self) -> None:
        """Part 5: the all-users startup list is READ (listed on the card, "Needs admin"), never opened for writing, and the
        only registry value ever written is a flag of the two StartupApproved keys under HKCU."""
        source = self.source(settings_startup)
        self.assertEqual(sorted(set(re.findall(r"winreg\.(\w+)", source))),
                         ["CreateKeyEx", "DeleteValue", "EnumValue", "HKEY_CURRENT_USER", "HKEY_LOCAL_MACHINE", "KEY_READ",
                          "KEY_SET_VALUE", "OpenKey", "REG_BINARY", "REG_EXPAND_SZ", "REG_SZ", "SetValueEx"])
        tree = ast.parse(source)
        functions = {node.name: ast.get_source_segment(source, node) or "" for node in ast.walk(tree)
                     if isinstance(node, ast.FunctionDef)}
        self.assertEqual({name for name, text in functions.items() if "HKEY_LOCAL_MACHINE" in text}, {"read_entries"})
        for name in ("write_flag", "_values"):
            self.assertNotIn("LOCAL_MACHINE", functions[name])
        self.assertNotIn("KEY_SET_VALUE", functions["read_entries"])
        self.assertNotIn("KEY_SET_VALUE", functions["_values"])
        self.assertEqual(source.count("KEY_SET_VALUE"), source.count("winreg.KEY_SET_VALUE"))
        self.assertEqual(source.count("CreateKeyEx"), 1)                              # one place that can write at all
        self.assertIn("HKEY_CURRENT_USER, APPROVED_KEYS[origin]", functions["write_flag"])
        self.assertEqual(set(settings_startup.APPROVED_KEYS), {"run", "folder"})
        for origin, where in (("run", guard.STARTUP_FLAGS_RUN_WHERE), ("folder", guard.STARTUP_FLAGS_FOLDER_WHERE)):
            self.assertEqual("HKCU\\" + settings_startup.APPROVED_KEYS[origin], where)
            self.assertEqual(guard.setting_touch_problem(Touch(sr.STARTUP_FLAG, where)), "")

    def test_the_display_and_temp_modules_start_no_process_and_know_no_registry(self) -> None:
        for module in (settings_display, settings_temp):
            source = self.source(module)
            with self.subTest(module=module.__name__):
                self.assertNotRegex(source, r"winreg|subprocess|os\.system|shell=|powershell|DeleteFile|rmtree|os\.remove|"
                                            r"os\.unlink|shutil|SHFileOperation")
        self.assertEqual(sorted(set(re.findall(r"dxva2\.(\w+)", self.source(settings_display)))),
                         ["DestroyPhysicalMonitors", "GetMonitorBrightness", "GetNumberOfPhysicalMonitorsFromHMONITOR",
                          "GetPhysicalMonitorsFromHMONITOR", "SetMonitorBrightness"])

    def test_the_settings_modules_do_not_import_validate(self) -> None:
        for module in (sr, sj, sw, sg, settings_startup, settings_display, settings_temp):
            tree = ast.parse(self.source(module))
            imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)} | {
                alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
            names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for alias in node.names}
            with self.subTest(module=module.__name__):
                self.assertNotIn("validate", names | imported)
                self.assertFalse({name for name in imported if name and name.endswith("validate")})


# --------------------------------------------------------------------------
# The off-limits areas
# --------------------------------------------------------------------------

# One made-up touch per area of guard.OFF_LIMITS_SETTINGS: a registry value (always under HKCU, so only the area refuses it).
SAMPLES: dict[str, Touch] = {
    "security.defender": hkcu("Software", "Microsoft", "Windows Defender", "Features", "TamperProtection"),
    "security.firewall": hkcu("Software", "Made Up", "Windows Firewall", "EnableFirewall"),
    "security.uac": hkcu("Software", "Made Up", "System", "EnableLUA"),
    "security.smartscreen": hkcu("Software", "Made Up", "Explorer", "SmartScreenEnabled"),
    "security.bitlocker": hkcu("Software", "Made Up", "FVE", "UseAdvancedStartup"),
    "security.windows_update": hkcu("Software", "Made Up", "WindowsUpdate", "AU", "NoAutoUpdate"),
    "security.core_isolation": hkcu("Software", "Made Up", "DeviceGuard", "Scenarios", "HypervisorEnforcedCodeIntegrity"),
    "security.developer_mode": hkcu("Software", "Made Up", "AppModelUnlock", "AllowDevelopmentWithoutDevLicense"),
    "security.execution_policy": hkcu("Software", "Made Up", "ShellIds", "ExecutionPolicy"),
    "security.remote_hosting": hkcu("Software", "Made Up", "Terminal Server", "fDenyTSConnections"),
    "security.remote_assistance": hkcu("Software", "Made Up", "Remote Assistance", "fAllowToGetHelp"),
    "accounts.sign_in_options": hkcu("Software", "Made Up", "SignInOptions", "Enabled"),
    "accounts.passwords": hkcu("Software", "Made Up", "SavedPasswords"),
    "accounts.pins": hkcu("Software", "Made Up", "NgcPin"),
    "accounts.windows_hello": hkcu("Software", "Made Up", "Biometrics", "Enabled"),
    "accounts.users_family": hkcu("Software", "Made Up", "Family Safety", "Enabled"),
    "accounts.linked_accounts": hkcu("Software", "Made Up", "Microsoft Account", "Linked"),
    "privacy.camera": hkcu("Software", "Made Up", "Webcam", "Value"),
    "privacy.microphone": hkcu("Software", "Made Up", "Microphone", "Value"),
    "privacy.location": hkcu("Software", "Made Up", "Location", "Value"),
    "privacy.screen_capture": hkcu("Software", "Made Up", "GraphicsCaptureProgrammatic", "Value"),
    "network.wifi_passwords": hkcu("Software", "Made Up", "Wlansvc", "Profiles"),
    "network.vpn": hkcu("Software", "Made Up", "Vpn", "Connections"),
    "network.proxy": hkcu("Software", "Made Up", "ProxyServer"),
    "network.dns": hkcu("Software", "Made Up", "Dns", "Servers"),
    "network.sharing": hkcu("Software", "Made Up", "File Sharing", "Enabled"),
    "financial.payment": hkcu("Software", "Made Up", "Payment Methods", "Default"),
    "financial.store_purchases": hkcu("Software", "Made Up", "Store Purchases", "Allowed"),
    "financial.wallets": hkcu("Software", "Made Up", "Wallet", "Default"),
    "admin.admin_only": hkcu("Software", "Made Up", "Run As Admin", "Enabled"),
}


class OffLimitsTests(unittest.TestCase):
    def test_every_area_has_its_own_case(self) -> None:
        self.assertEqual(set(SAMPLES), set(guard.OFF_LIMITS_SETTINGS))
        groups = {area.partition(".")[0] for area in guard.OFF_LIMITS_SETTINGS}
        self.assertEqual(groups, {"security", "accounts", "privacy", "network", "financial", "admin"})

    def test_a_made_up_touch_for_each_area_is_refused(self) -> None:
        for area, touch in SAMPLES.items():
            with self.subTest(area=area):
                self.assertEqual(guard.setting_touch_problem(touch), f"off_limits:{area}")

    def test_each_area_is_refused_whatever_kind_of_touch_names_it(self) -> None:
        for area, touch in SAMPLES.items():
            text = touch.where.replace("HKCU\\", "")
            for kind in (sr.SPI, sr.RDP_FILE, sr.BROADCAST):
                with self.subTest(area=area, kind=kind):
                    self.assertEqual(guard.setting_touch_problem(Touch(kind, text)), f"off_limits:{area}")

    def test_every_marker_of_every_area_is_refused(self) -> None:
        for area, markers in guard.OFF_LIMITS_SETTINGS.items():
            for marker in markers:
                with self.subTest(area=area, marker=marker):
                    problem = guard.setting_touch_problem(hkcu("Software", "Made Up", marker, "Value"))
                    self.assertTrue(problem.startswith("off_limits:"), problem)

    def test_the_markers_are_read_as_words(self) -> None:
        for where in ("HKCU\\Software\\Win\u200bdows Defender\\x", "HKCU\\Software\\\uff24\uff45\uff46\uff45\uff4e\uff44\uff45\uff52",
                      "HKCU\\Software\\WINDOWS DEFENDER", "HKCU\\Software\\windowsDefender", "HKCU\\Software\\Windows_Defender"):
            with self.subTest(where=where):
                self.assertEqual(guard.setting_touch_problem(Touch(sr.HKCU, where)), "off_limits:security.defender")
        for where in ("HKCU\\Software\\Policies\\Microsoft\\Windows\\System", "HKCU\\Software\\Made Up\\GroupPolicy"):
            with self.subTest(where=where):
                self.assertTrue(guard.setting_touch_problem(Touch(sr.HKCU, where)).startswith("off_limits:"))

    def test_the_recipes_own_touches_all_pass(self) -> None:
        for recipe in sr.RECIPES.values():
            for touch in recipe.touches:
                with self.subTest(recipe=recipe.recipe_id, where=touch.where):
                    self.assertEqual(guard.setting_touch_problem(touch), "")
            self.assertEqual(guard.setting_recipe_problem(recipe), "")

    def test_plain_words_are_not_refused_by_a_marker_that_is_part_of_a_longer_word(self) -> None:
        for where in ("HKCU\\Software\\Made Up\\Pinned", "HKCU\\Software\\Made Up\\Dnsmasq", "HKCU\\Software\\Made Up\\Admiral",
                      "HKCU\\Software\\Made Up\\Hellobar", "HKCU\\Software\\Made Up\\Locations"):
            with self.subTest(where=where):
                self.assertEqual(guard.setting_touch_problem(Touch(sr.HKCU, where)), "")


class HkcuOnlyTests(unittest.TestCase):
    def test_a_registry_touch_not_under_hkcu_is_refused(self) -> None:
        for where in ("HKLM\\SOFTWARE\\Made Up\\Thing", "HKEY_LOCAL_MACHINE\\SOFTWARE\\Made Up", "HKCR\\.txt",
                      "HKU\\.DEFAULT\\Software\\Made Up", "HKEY_CURRENT_USER\\Software\\Made Up",
                      "hkcu\\Software\\Made Up", "HKCU", "HKCU\\", "Software\\Made Up\\Thing", "\\HKCU\\Software\\x",
                      " HKCU\\Software\\x", "HKCC\\System\\Made Up"):
            with self.subTest(where=where):
                self.assertEqual(guard.setting_touch_problem(Touch(sr.HKCU, where)), "not_hkcu")

    def test_other_kinds_that_name_another_hive_are_refused_too(self) -> None:
        for kind in (sr.SPI, sr.RDP_FILE, sr.BROADCAST):
            self.assertEqual(guard.setting_touch_problem(Touch(kind, "HKLM\\SOFTWARE\\Made Up")), "not_hkcu")
            self.assertEqual(guard.setting_touch_problem(Touch(kind, "hklm\\SOFTWARE\\Made Up")), "not_hkcu")

    def test_a_plain_hkcu_touch_that_names_no_area_passes(self) -> None:
        self.assertEqual(guard.setting_touch_problem(hkcu("Software", "Made Up", "Colors", "Accent")), "")

    def test_an_unknown_kind_or_a_bad_touch_is_refused(self) -> None:
        for kind in ("hklm", "registry", "exe", "powershell", "", "HKCU", "Spi"):
            self.assertEqual(guard.setting_touch_problem(Touch(kind, "HKCU\\Software\\Made Up")), "unknown_kind", kind)
        for bad in (None, object(), Touch(sr.HKCU, ""), Touch(sr.HKCU, "   "), Touch(sr.HKCU, None),  # type: ignore[arg-type]
                    Touch(None, "HKCU\\x"), 7):                                                         # type: ignore[arg-type]
            self.assertEqual(guard.setting_touch_problem(bad), "bad_touch")

    def test_registry_stays_a_capability_no_skill_may_be_named_for(self) -> None:
        self.assertIn("registry", guard.NEVER_CAPABILITIES)
        self.assertEqual(guard.never_app("Registry Editor"), "system")
        self.assertEqual(guard.never_app("", "C:\\Windows\\regedit.exe"), "system")
        self.assertEqual(guard.never_app("", "C:\\Windows\\System32\\mstsc.exe"), "remote")
        self.assertEqual(guard.never_app("Settings"), "system")
        self.assertEqual(guard.url_problem("ms-settings:display"), guard.URL_SCHEME)
        self.assertEqual(guard.url_problem(guard.DND_OPENER_URI), guard.URL_SCHEME)


class PowerRequestGuardTests(unittest.TestCase):
    def test_only_the_one_exact_request_passes(self) -> None:
        self.assertEqual(guard.POWER_REQUEST_WHERE, "PowerSetRequest SystemRequired")
        self.assertEqual(guard.setting_touch_problem(Touch(sr.POWER_REQUEST, guard.POWER_REQUEST_WHERE)), "")
        for where in ("PowerSetRequest DisplayRequired", "PowerSetRequest SystemRequired ", "powersetrequest systemrequired",
                      "PowerSetRequest AwayModeRequired", "SetThreadExecutionState", "HKCU\\Software\\Made Up\\Colors",
                      "HKLM\\SOFTWARE\\Made Up"):
            with self.subTest(where=where):
                self.assertNotEqual(guard.setting_touch_problem(Touch(sr.POWER_REQUEST, where)), "")
        self.assertEqual(guard.setting_touch_problem(Touch("power_request", "")), "bad_touch")
        self.assertEqual(guard.setting_touch_problem(Touch("power", guard.POWER_REQUEST_WHERE)), "unknown_kind")

    def test_the_exact_text_is_not_a_way_in_for_another_kind(self) -> None:
        for kind in (sr.HKCU, sr.SPI, sr.RDP_FILE, sr.BROADCAST):
            with self.subTest(kind=kind):
                problem = guard.setting_touch_problem(Touch(kind, guard.POWER_REQUEST_WHERE))
                self.assertIn(problem, ("", "not_hkcu"))                             # (only a registry touch needs HKCU)
        self.assertEqual(guard.setting_touch_problem(Touch(sr.HKCU, guard.POWER_REQUEST_WHERE)), "not_hkcu")


class Part4RecipeGuardTests(unittest.TestCase):
    """Each new recipe's touch list is checked as a whole; one more touch outside it - another key, another hive, an
    off-limits area, another power request - is refused by the guard, and so is the recipe."""

    EXTRAS = {
        "another hive": Touch(sr.HKCU, "HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize\\X"),
        "no hive": Touch(sr.HKCU, "Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize\\AppsUseLightTheme"),
        "defender": Touch(sr.HKCU, "HKCU\\Software\\Microsoft\\Windows Defender\\Features\\TamperProtection"),
        "policies": Touch(sr.HKCU, "HKCU\\Software\\Policies\\Microsoft\\Windows\\Explorer\\NoDrives"),
        "uac": Touch(sr.HKCU, "HKCU\\Software\\Made Up\\System\\EnableLUA"),
        "another power request": Touch(sr.POWER_REQUEST, "PowerSetRequest DisplayRequired"),
        "a service": Touch(sr.BROADCAST, "Windows Update service start"),
    }

    def test_every_new_recipe_passes_as_listed_and_refuses_an_extra_touch(self) -> None:
        for recipe_id in (sr.DARK_MODE, sr.FILE_EXTENSIONS, sr.HIDDEN_FILES, sr.KEEP_AWAKE):
            recipe = sr.RECIPES[recipe_id]
            self.assertEqual(guard.setting_recipe_problem(recipe), "")
            for name, extra in self.EXTRAS.items():
                with self.subTest(recipe=recipe_id, extra=name):
                    wider = replace(recipe, touches=recipe.touches + (extra,))
                    self.assertNotEqual(guard.setting_recipe_problem(wider), "")

    def test_a_widened_recipe_is_never_made_or_carried_out_by_the_control(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            fake = FakeSettings(tmp)
            control = sr.SettingsControl(lambda: fake, Path(tmp) / "journal")
            wider = {recipe_id: replace(sr.RECIPES[recipe_id], touches=sr.RECIPES[recipe_id].touches + (
                self.EXTRAS["defender"],)) for recipe_id in (sr.DARK_MODE, sr.KEEP_AWAKE)}
            with mock.patch.dict(sr.RECIPES, wider):
                for recipe_id, value in ((sr.DARK_MODE, "dark"), (sr.KEEP_AWAKE, "2")):
                    with self.subTest(recipe=recipe_id):
                        with self.assertLogs("briefing_reader.desktop.settings_recipes", "WARNING"), \
                                self.assertRaises(ValueError):
                            control.propose(recipe_id, value)
                        forged = sr.SettingsCard(f"set-{recipe_id}", recipe_id, value, (
                            sr.SettingRow(1, sr.KEY_AWAKE, "Sleep", "normal", "until:2000000000"),))
                        run = control.carry_out(forged, {1})
                        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "refused")])
            self.assertEqual(fake.calls, [])

    def test_the_registry_places_follow_the_recipes_touch_lists(self) -> None:
        listed = {where for recipe in sr.RECIPES.values() for where in (t.where for t in recipe.touches if t.kind == sr.HKCU)}
        self.assertEqual({"HKCU\\" + key + "\\" + name for key, name in sr._registry_places()}, listed)
        narrower = {sr.DARK_MODE: replace(sr.RECIPES[sr.DARK_MODE], touches=(sr.RECIPES[sr.DARK_MODE].touches[2],))}
        with mock.patch.dict(sr.RECIPES, narrower):
            self.assertNotIn((sr.THEME_KEY, sr.APPS_THEME_VALUE), sr._registry_places())   # a place that is not listed is not a place


class RecipeGuardTests(unittest.TestCase):
    def test_a_recipe_that_needs_admin_is_refused(self) -> None:
        recipe = sr.Recipe("x", "X", ("on",), (Touch(sr.SPI, "SPI_SETSOMETHING"),), needs_admin=True)
        self.assertEqual(guard.setting_recipe_problem(recipe), "needs_admin")
        self.assertEqual(guard.setting_recipe_problem(object()), "needs_admin")            # no word of it: refused
        self.assertEqual(guard.setting_recipe_problem(None), "needs_admin")
        self.assertFalse(any(recipe.needs_admin for recipe in sr.RECIPES.values()))        # v1 ships no admin recipe

    def test_a_recipe_with_no_touches_or_a_bad_one_is_refused(self) -> None:
        fine = Touch(sr.SPI, "SPI_SETSOMETHING")
        self.assertEqual(guard.setting_recipe_problem(sr.Recipe("x", "X", ("on",), (fine,))), "")
        self.assertEqual(guard.setting_recipe_problem(sr.Recipe("x", "X", ("on",), ())), "no_touches")
        self.assertEqual(guard.setting_recipe_problem(sr.Recipe("x", "X", ("on",), (fine, hkcu("Software", "Made Up", "Wallet")))),
                         "off_limits:financial.wallets")
        self.assertEqual(guard.setting_recipe_problem(sr.Recipe("x", "X", ("on",), (Touch(sr.HKCU, "HKLM\\x"),))), "not_hkcu")

    def test_the_control_never_makes_or_carries_out_a_recipe_the_guard_refuses(self) -> None:
        bad = {"admin": sr.Recipe("admin", "Needs admin", ("on",), (Touch(sr.SPI, "SPI_SETSOMETHING"),), needs_admin=True),
               "wallet": sr.Recipe("wallet", "Wallet", ("on",), (hkcu("Software", "Made Up", "Wallet"),)),
               "hklm": sr.Recipe("hklm", "Machine", ("on",), (Touch(sr.HKCU, "HKLM\\Software\\Made Up"),))}
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            fake = FakeSettings(tmp)
            control = sr.SettingsControl(lambda: fake, Path(tmp) / "journal")
            with mock.patch.dict(sr.RECIPES, bad):
                for recipe_id in bad:
                    with self.subTest(recipe=recipe_id):
                        with self.assertLogs("briefing_reader.desktop.settings_recipes", "WARNING"), \
                                self.assertRaises(ValueError):
                            control.propose(recipe_id, "on")
                        forged = sr.SettingsCard(f"set-{recipe_id}", recipe_id, "on", (
                            sr.SettingRow(1, sr.KEY_CLIENT, "Animation effects", "off", "on"),))
                        run = control.carry_out(forged, {1})
                        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "refused")])
            self.assertEqual(fake.calls, [])
            self.assertEqual(sj.run_files(Path(tmp) / "journal"), [])


if __name__ == "__main__":
    unittest.main()
