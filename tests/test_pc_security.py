"""pcjob.security: what a SecurityState is, which changes are "weaker", how a state is told from what Windows says (a made-up Windows:
a table), the bound around any reader, and that the real reader never runs in a test. Nothing here reads the real PC."""

from __future__ import annotations

import dataclasses
import itertools
import os
import re
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from briefing_reader.desktop.backend import TEST_GUARD_ENV, RealBackendInTests
from briefing_reader.pcjob import security as sec

ALL_ON = sec.SecurityState(sec.ON, sec.ON, sec.ON, sec.ON, sec.ON, sec.ON, sec.SECURE)         # no parts: a state of the 7 fields
REALTIME_KEY = sec.DEFENDER + sec.REALTIME
REALTIME_POLICY = sec.DEFENDER_POLICY + sec.REALTIME


def profile_keys(field: str) -> tuple[str, str]:
    profile = sec.PROFILES[field]
    return f"{sec.FIREWALL_POLICY}\\{profile}", f"{sec.FIREWALL_LOCAL}\\{profile}"


class Table:
    """A made-up Windows. ``values`` is (key, name) -> a number; a key that is not in it is absent. ``down`` names the services that
    are not running, ``signs`` is provider -> health (a missing one is good). Any value that is an Exception is raised."""

    def __init__(self, values: dict[tuple[str, str], Any] | None = None, down: tuple[str, ...] = (),
                 signs: dict[int, Any] | None = None, services: dict[str, Any] | None = None) -> None:
        self.values, self.down, self.signs, self.services = values or {}, down, signs or {}, services or {}
        self.asked: list[tuple[str, str]] = []

    def dword(self, key: str, name: str) -> int | None:
        self.asked.append((key, name))
        value = self.values.get((key, name))
        if isinstance(value, Exception):
            raise value
        return value

    def running(self, service: str) -> bool:
        value = self.services.get(service, service not in self.down)
        if isinstance(value, Exception):
            raise value
        return value

    def health(self, provider: int) -> int:
        value = self.signs.get(provider, sec.WSC_GOOD)
        if isinstance(value, Exception):
            raise value
        return value


def state_of(**table: Any) -> sec.SecurityState:
    return sec.state_from(Table(**table))


def bare(state: sec.SecurityState) -> sec.SecurityState:
    """The state without its parts: just the seven fields."""
    return dataclasses.replace(state, parts=())


def with_part(state: sec.SecurityState, name: str, value: str) -> sec.SecurityState:
    return dataclasses.replace(state, parts=tuple((each, value if each == name else was) for each, was in state.parts))


FULL = state_of()                                                          # the normal PC: every part on


class StateTests(unittest.TestCase):
    def test_a_state_is_frozen_and_holds_only_the_fixed_words(self) -> None:
        with self.assertRaises(dataclasses.FrozenInstanceError):
            ALL_ON.uac = sec.OFF  # type: ignore[misc]
        for field in sec.SWITCHES:
            with self.subTest(field), self.assertRaises(ValueError):
                dataclasses.replace(ALL_ON, **{field: "secure_desktop"})
        for word in ("on", "off", "", None, 1):
            with self.subTest(word), self.assertRaises(ValueError):
                dataclasses.replace(ALL_ON, uac_prompt=word)

    def test_a_new_state_is_all_unknown(self) -> None:
        self.assertEqual(sec.SecurityState(), sec.UNKNOWN_STATE)
        self.assertTrue(sec.UNKNOWN_STATE.unreadable)
        self.assertFalse(ALL_ON.unreadable)

    def test_any_one_unknown_field_makes_the_state_unreadable(self) -> None:
        for field in sec.SWITCHES:
            with self.subTest(field):
                self.assertTrue(dataclasses.replace(ALL_ON, **{field: sec.UNKNOWN}).unreadable)
                self.assertFalse(dataclasses.replace(ALL_ON, **{field: sec.OFF}).unreadable)      # off is known
        self.assertTrue(dataclasses.replace(ALL_ON, uac_prompt=sec.UNKNOWN).unreadable)

    def test_the_fields_are_the_plans(self) -> None:
        self.assertEqual(sec.FIELDS, ("antivirus", "realtime", "firewall_domain", "firewall_private", "firewall_public", "uac",
                                      "uac_prompt"))
        self.assertEqual([field.name for field in dataclasses.fields(sec.SecurityState)], list(sec.FIELDS) + ["parts"])


class WeakerTests(unittest.TestCase):
    """Pure and table-tested: a step down the ladder on > off > unknown (and secure_desktop > asks > never > unknown) is weaker."""

    SWITCH_TABLE = {("on", "on"): (), ("on", "off"): "off", ("on", "unknown"): "unknown",
                    ("off", "on"): (), ("off", "off"): (), ("off", "unknown"): "unknown",
                    ("unknown", "on"): (), ("unknown", "off"): (), ("unknown", "unknown"): ()}
    PROMPT_TABLE = {("secure_desktop", "secure_desktop"): (), ("secure_desktop", "asks"): "lower", ("secure_desktop", "never"): "lower",
                    ("secure_desktop", "unknown"): "unknown", ("asks", "secure_desktop"): (), ("asks", "asks"): (),
                    ("asks", "never"): "lower", ("asks", "unknown"): "unknown", ("never", "secure_desktop"): (),
                    ("never", "asks"): (), ("never", "never"): (), ("never", "unknown"): "unknown",
                    ("unknown", "secure_desktop"): (), ("unknown", "asks"): (), ("unknown", "never"): (), ("unknown", "unknown"): ()}

    def words(self, field: str, kind: Any) -> tuple[str, ...]:
        return () if kind == () else (f"{field}_{kind}",)

    def test_every_pair_of_every_on_off_field(self) -> None:
        for field in sec.SWITCHES:
            for (then, now), kind in self.SWITCH_TABLE.items():
                with self.subTest(field=field, then=then, now=now):
                    before = dataclasses.replace(ALL_ON, **{field: then})
                    after = dataclasses.replace(ALL_ON, **{field: now})
                    self.assertEqual(sec.weaker(before, after), self.words(field, kind))

    def test_every_pair_of_the_uac_prompt(self) -> None:
        for (then, now), kind in self.PROMPT_TABLE.items():
            with self.subTest(then=then, now=now):
                before = dataclasses.replace(ALL_ON, uac_prompt=then)
                after = dataclasses.replace(ALL_ON, uac_prompt=now)
                self.assertEqual(sec.weaker(before, after), self.words("uac_prompt", kind))

    def test_the_ones_the_brief_names(self) -> None:
        for before, after, weak in (("on", "off", True), ("on", "unknown", True), ("off", "unknown", True),
                                    ("off", "off", False), ("unknown", "unknown", False), ("off", "on", False)):
            with self.subTest(before=before, after=after):
                self.assertEqual(bool(sec.weaker(dataclasses.replace(ALL_ON, realtime=before),
                                                 dataclasses.replace(ALL_ON, realtime=after))), weak)
        weak_prompt = sec.weaker(dataclasses.replace(ALL_ON, uac_prompt="asks"), dataclasses.replace(ALL_ON, uac_prompt="never"))
        self.assertEqual(weak_prompt, ("uac_prompt_lower",))

    def test_several_fields_come_in_field_order(self) -> None:
        after = dataclasses.replace(ALL_ON, uac_prompt=sec.ASKS, firewall_public=sec.OFF, antivirus=sec.UNKNOWN, uac=sec.OFF)
        self.assertEqual(sec.weaker(ALL_ON, after), ("antivirus_unknown", "firewall_public_off", "uac_off", "uac_prompt_lower"))

    def test_all_unknown_after_an_all_on_start_is_every_word_for_unknown(self) -> None:
        self.assertEqual(sec.weaker(ALL_ON, sec.UNKNOWN_STATE), tuple(f"{field}_unknown" for field in sec.FIELDS))

    def test_nothing_changed_is_nothing(self) -> None:
        for state in (ALL_ON, sec.UNKNOWN_STATE, dataclasses.replace(ALL_ON, firewall_domain=sec.OFF, uac_prompt=sec.NEVER)):
            self.assertEqual(sec.weaker(state, state), ())

    def test_every_word_it_can_give_is_in_the_fixed_list_and_has_a_line(self) -> None:
        found: set[str] = set()
        states = [dataclasses.replace(ALL_ON, **{field: value}) for field in sec.SWITCHES for value in sec.ONOFF]
        states += [dataclasses.replace(ALL_ON, uac_prompt=value) for value in sec.PROMPTS]
        for before, after in itertools.product(states, states):
            found.update(sec.weaker(before, after))
        self.assertEqual(found, set(sec.WORDS) - {sec.CHECK_FAILED})            # the check's own word is the runner's
        for word in sec.WORDS:
            self.assertTrue(sec.line((word,)).startswith("Jarvis stopped the job: "), word)

    def test_the_red_line(self) -> None:
        self.assertEqual(sec.line(("firewall_public_off",)), "Jarvis stopped the job: the firewall for public networks went off")
        self.assertEqual(sec.line(("antivirus_off", "uac_prompt_lower")),
                         "Jarvis stopped the job: the antivirus went off, UAC's prompt got weaker")
        self.assertEqual(sec.line(("realtime_unknown",)),
                         "Jarvis stopped the job: Defender's real-time protection can no longer be read")
        self.assertEqual(sec.line(()), "Jarvis stopped the job: a security setting got weaker")


class DefaultsTests(unittest.TestCase):
    """Windows' own default for each absent value, with its test: nothing set at all is the normal PC, all on."""

    def test_nothing_set_is_every_default_and_every_default_is_on(self) -> None:
        table = Table()
        self.assertEqual(bare(sec.state_from(table)), ALL_ON)
        self.assertEqual((sec.DEFAULT_DISABLE_REALTIME, sec.DEFAULT_DISABLE_ANTISPYWARE, sec.DEFAULT_ENABLE_FIREWALL,
                          sec.DEFAULT_ENABLE_LUA, sec.DEFAULT_CONSENT_PROMPT, sec.DEFAULT_SECURE_DESKTOP), (0, 0, 1, 1, 5, 1))

    def test_each_default_as_the_number_it_stands_for(self) -> None:
        """The absent value and the default written out are the same state; the opposite number is not."""
        explicit = {(REALTIME_KEY, "DisableRealtimeMonitoring"): 0, (sec.DEFENDER, "DisableAntiSpyware"): 0,
                    (sec.UAC_KEY, "EnableLUA"): 1, (sec.UAC_KEY, "ConsentPromptBehaviorAdmin"): 5,
                    (sec.UAC_KEY, "PromptOnSecureDesktop"): 1}
        for field in sec.PROFILES:
            explicit[(profile_keys(field)[1], "EnableFirewall")] = 1
        self.assertEqual(state_of(values=explicit), state_of())
        for key, opposite, field in (((REALTIME_KEY, "DisableRealtimeMonitoring"), 1, "realtime"),
                                     ((sec.DEFENDER, "DisableAntiSpyware"), 1, "realtime"), ((sec.UAC_KEY, "EnableLUA"), 0, "uac"),
                                     ((sec.UAC_KEY, "PromptOnSecureDesktop"), 0, "uac_prompt"),
                                     ((sec.UAC_KEY, "ConsentPromptBehaviorAdmin"), 0, "uac_prompt")):
            with self.subTest(key):
                self.assertNotEqual(getattr(state_of(values={key: opposite}), field), getattr(ALL_ON, field))

    def test_a_missing_firewall_value_is_on_for_each_profile(self) -> None:
        for field in sec.PROFILES:
            with self.subTest(field):
                self.assertEqual(getattr(state_of(), field), sec.ON)
                self.assertEqual(getattr(state_of(values={(profile_keys(field)[1], "EnableFirewall"): 0}), field), sec.OFF)


class RealtimeTests(unittest.TestCase):
    def test_each_way_to_turn_it_off(self) -> None:
        for label, values in (("local real-time", {(REALTIME_KEY, "DisableRealtimeMonitoring"): 1}),
                              ("policy real-time", {(REALTIME_POLICY, "DisableRealtimeMonitoring"): 1}),
                              ("local anti-spyware", {(sec.DEFENDER, "DisableAntiSpyware"): 1}),
                              ("policy anti-spyware", {(sec.DEFENDER_POLICY, "DisableAntiSpyware"): 1})):
            with self.subTest(label):
                state = state_of(values=values)
                self.assertEqual(state.realtime, sec.OFF)
                self.assertEqual(sec.weaker(ALL_ON, state), ("realtime_off",))
        self.assertEqual(state_of(down=("WinDefend",)).realtime, sec.OFF)

    def test_the_policys_value_wins_over_the_local_one(self) -> None:
        local_off = {(REALTIME_KEY, "DisableRealtimeMonitoring"): 1}
        self.assertEqual(state_of(values={**local_off, (REALTIME_POLICY, "DisableRealtimeMonitoring"): 0}).realtime, sec.ON)
        self.assertEqual(state_of(values={(REALTIME_KEY, "DisableRealtimeMonitoring"): 0,
                                          (REALTIME_POLICY, "DisableRealtimeMonitoring"): 1}).realtime, sec.OFF)
        self.assertEqual(state_of(values={(sec.DEFENDER, "DisableAntiSpyware"): 1, (sec.DEFENDER_POLICY, "DisableAntiSpyware"): 0}
                                  ).realtime, sec.ON)

    def test_a_key_that_cannot_be_opened_is_unknown_and_an_absent_one_is_not(self) -> None:
        for key, name in ((REALTIME_KEY, "DisableRealtimeMonitoring"), (REALTIME_POLICY, "DisableRealtimeMonitoring"),
                          (sec.DEFENDER, "DisableAntiSpyware"), (sec.DEFENDER_POLICY, "DisableAntiSpyware")):
            with self.subTest((key, name)):
                self.assertEqual(state_of(values={(key, name): PermissionError("denied")}).realtime, sec.UNKNOWN)
        self.assertEqual(state_of(services={"WinDefend": OSError("no")}).realtime, sec.UNKNOWN)

    def test_off_beats_unknown(self) -> None:
        state = state_of(values={(REALTIME_KEY, "DisableRealtimeMonitoring"): 1, (sec.DEFENDER, "DisableAntiSpyware"): OSError("x")})
        self.assertEqual(state.realtime, sec.OFF)

    def test_another_antivirus_with_defender_off_is_a_normal_state_not_a_weak_one(self) -> None:
        """The Security Center's sign for antivirus is good; Defender is switched off by the other product."""
        other = state_of(values={(sec.DEFENDER, "DisableAntiSpyware"): 1}, down=("WinDefend",))
        self.assertEqual((other.antivirus, other.realtime), (sec.ON, sec.OFF))
        self.assertFalse(other.unreadable)                      # the job may start on it
        self.assertEqual(sec.weaker(other, other), ())          # and it is not weaker than itself


class AntivirusTests(unittest.TestCase):
    def test_the_security_centers_sign(self) -> None:
        self.assertEqual(state_of(signs={sec.WSC_ANTIVIRUS: 0}).antivirus, sec.ON)
        for health in (1, 2, 3):
            with self.subTest(health):
                self.assertEqual(state_of(signs={sec.WSC_ANTIVIRUS: health}).antivirus, sec.OFF)
        for health in (-1, 4, 99, OSError("service"), RuntimeError("dll")):
            with self.subTest(repr(health)):
                self.assertEqual(state_of(signs={sec.WSC_ANTIVIRUS: health}).antivirus, sec.UNKNOWN)

    def test_the_providers_asked_are_antivirus_and_firewall(self) -> None:
        self.assertEqual((sec.WSC_FIREWALL, sec.WSC_ANTIVIRUS), (1, 4))
        asked: list[int] = []
        table = Table()
        table.health = lambda provider: asked.append(provider) or 0         # type: ignore[method-assign]
        sec.state_from(table)
        self.assertEqual(sorted(set(asked)), [1, 4])


class FirewallTests(unittest.TestCase):
    def test_each_profile_alone(self) -> None:
        for field in sec.PROFILES:
            for label, key in (("local", profile_keys(field)[1]), ("policy", profile_keys(field)[0])):
                with self.subTest(field=field, where=label):
                    state = state_of(values={(key, "EnableFirewall"): 0})
                    self.assertEqual(getattr(state, field), sec.OFF)
                    for other in sec.PROFILES:
                        if other != field:
                            self.assertEqual(getattr(state, other), sec.ON)
                    self.assertEqual(sec.weaker(ALL_ON, state), (f"{field}_off",))

    def test_the_profile_keys_are_the_plans(self) -> None:
        self.assertEqual(sec.PROFILES, {"firewall_domain": "DomainProfile", "firewall_private": "StandardProfile",
                                        "firewall_public": "PublicProfile"})
        self.assertEqual(profile_keys("firewall_private"), (
            "SOFTWARE\\Policies\\Microsoft\\WindowsFirewall\\StandardProfile",
            "SYSTEM\\CurrentControlSet\\Services\\SharedAccess\\Parameters\\FirewallPolicy\\StandardProfile"))

    def test_the_policys_value_wins_over_the_local_one(self) -> None:
        policy, local = profile_keys("firewall_public")
        self.assertEqual(state_of(values={(local, "EnableFirewall"): 0, (policy, "EnableFirewall"): 1}).firewall_public, sec.ON)
        self.assertEqual(state_of(values={(local, "EnableFirewall"): 1, (policy, "EnableFirewall"): 0}).firewall_public, sec.OFF)

    def test_the_service_down_or_the_sign_not_good_turns_all_three_off(self) -> None:
        for label, table in (("service stopped", dict(down=("mpssvc",))), ("sign not good", dict(signs={sec.WSC_FIREWALL: 2}))):
            with self.subTest(label):
                state = state_of(**table)
                self.assertEqual((state.firewall_domain, state.firewall_private, state.firewall_public), (sec.OFF,) * 3)
                self.assertEqual((state.antivirus, state.uac), (sec.ON, sec.ON))

    def test_what_cannot_be_read_is_unknown_and_off_still_beats_it(self) -> None:
        for label, table in (("service", dict(services={"mpssvc": OSError("x")})), ("sign", dict(signs={sec.WSC_FIREWALL: OSError("x")}))):
            with self.subTest(label):
                state = state_of(**table)
                self.assertEqual((state.firewall_domain, state.firewall_private, state.firewall_public), (sec.UNKNOWN,) * 3)
        policy, local = profile_keys("firewall_domain")
        for key in (policy, local):
            with self.subTest(key):
                state = state_of(values={(key, "EnableFirewall"): PermissionError("denied")})
                self.assertEqual((state.firewall_domain, state.firewall_private), (sec.UNKNOWN, sec.ON))
        mixed = state_of(down=("mpssvc",), signs={sec.WSC_FIREWALL: OSError("x")})
        self.assertEqual(mixed.firewall_public, sec.OFF)


class UacTests(unittest.TestCase):
    def prompt(self, behavior: Any = None, secure: Any = None) -> str:
        values: dict[tuple[str, str], Any] = {}
        if behavior is not None:
            values[(sec.UAC_KEY, "ConsentPromptBehaviorAdmin")] = behavior
        if secure is not None:
            values[(sec.UAC_KEY, "PromptOnSecureDesktop")] = secure
        return state_of(values=values).uac_prompt

    def test_uac_on_or_off(self) -> None:
        self.assertEqual(state_of(values={(sec.UAC_KEY, "EnableLUA"): 0}).uac, sec.OFF)
        self.assertEqual(state_of(values={(sec.UAC_KEY, "EnableLUA"): 1}).uac, sec.ON)
        self.assertEqual(state_of(values={(sec.UAC_KEY, "EnableLUA"): PermissionError("x")}).uac, sec.UNKNOWN)
        self.assertEqual(sec.weaker(ALL_ON, state_of(values={(sec.UAC_KEY, "EnableLUA"): 0})), ("uac_off",))

    def test_the_prompt_for_each_behavior(self) -> None:
        self.assertEqual([self.prompt(behavior=b) for b in (0, 1, 2, 3, 4, 5)],
                         ["never", "always", "always", "asks", "asks", "secure_desktop"])

    def test_not_on_the_secure_desktop_is_asks(self) -> None:
        for behavior in (1, 2, 5):
            with self.subTest(behavior):
                self.assertEqual(self.prompt(behavior=behavior, secure=0), "asks")
        self.assertEqual(self.prompt(secure=0), "asks")                 # behavior absent = 5
        self.assertEqual(self.prompt(behavior=0, secure=1), "never")    # never asks, whatever the desktop
        self.assertEqual(self.prompt(behavior=3, secure=1), "asks")

    def test_a_number_nobody_knows_or_a_key_that_cannot_be_read_is_unknown(self) -> None:
        for behavior in (6, 7, -1, 99):
            with self.subTest(behavior):
                self.assertEqual(self.prompt(behavior=behavior), "unknown")
        self.assertEqual(self.prompt(behavior=PermissionError("x")), "unknown")
        self.assertEqual(self.prompt(secure=PermissionError("x")), "unknown")

    def test_the_prompt_getting_weaker(self) -> None:
        for behavior, secure, words in ((5, 0, ("uac_prompt_lower",)), (0, None, ("uac_prompt_lower",)), (4, None, ("uac_prompt_lower",)),
                                        (2, None, ())):
            with self.subTest((behavior, secure)):
                self.assertEqual(sec.weaker(ALL_ON, dataclasses.replace(ALL_ON, uac_prompt=self.prompt(behavior, secure))), words)


class WhatIsReadTests(unittest.TestCase):
    def test_the_normal_pc_is_all_on_and_readable(self) -> None:
        self.assertEqual(bare(state_of()), ALL_ON)
        self.assertFalse(state_of().unreadable)

    def test_a_source_that_fails_all_over_is_all_unknown_and_never_raises(self) -> None:
        boom = OSError("nothing works")
        table = Table(values={(key, name): boom for key, name in (
            (REALTIME_KEY, "DisableRealtimeMonitoring"), (REALTIME_POLICY, "DisableRealtimeMonitoring"),
            (sec.DEFENDER, "DisableAntiSpyware"), (sec.DEFENDER_POLICY, "DisableAntiSpyware"), (sec.UAC_KEY, "EnableLUA"),
            (sec.UAC_KEY, "ConsentPromptBehaviorAdmin"), (sec.UAC_KEY, "PromptOnSecureDesktop"))},
            services={"WinDefend": boom, "mpssvc": boom}, signs={sec.WSC_ANTIVIRUS: boom, sec.WSC_FIREWALL: boom})
        for field in sec.PROFILES:
            table.values[(profile_keys(field)[0], "EnableFirewall")] = boom
        state = sec.state_from(table)
        self.assertEqual(bare(state), sec.UNKNOWN_STATE)
        self.assertTrue(state.unreadable)
        self.assertEqual({value for _, value in state.parts} - {sec.UNKNOWN, sec.ON}, set())
        self.assertNotIn(sec.OFF, {value for _, value in state.parts})

    def test_it_asks_for_exactly_the_keys_of_the_brief(self) -> None:
        table = Table()
        sec.state_from(table)
        expected = {(REALTIME_KEY, "DisableRealtimeMonitoring"), (REALTIME_POLICY, "DisableRealtimeMonitoring"),
                    (sec.DEFENDER, "DisableAntiSpyware"), (sec.DEFENDER_POLICY, "DisableAntiSpyware"),
                    (sec.UAC_KEY, "EnableLUA"), (sec.UAC_KEY, "ConsentPromptBehaviorAdmin"), (sec.UAC_KEY, "PromptOnSecureDesktop"),
                    *((key, "EnableFirewall") for field in sec.PROFILES for key in profile_keys(field)),
                    (f"{sec.FIREWALL_POLICY}\\PrivateProfile", "EnableFirewall")}
        self.assertEqual(set(table.asked), expected)
        self.assertEqual(sec.DEFENDER, "SOFTWARE\\Microsoft\\Windows Defender")
        self.assertEqual(sec.DEFENDER_POLICY, "SOFTWARE\\Policies\\Microsoft\\Windows Defender")
        self.assertEqual(sec.REALTIME, "\\Real-Time Protection")
        self.assertEqual(sec.UAC_KEY, "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Policies\\System")


class RegistryReadTests(unittest.TestCase):
    """The real registry reader, against a made-up winreg: the 64-bit view, read access only, absent is None, the rest raises."""

    def fake_winreg(self, *, open_error: Exception | None = None, value: Any = (1, 4)) -> SimpleNamespace:
        calls: list[Any] = []

        class Handle:
            def __enter__(self) -> "Handle":
                return self

            def __exit__(self, *exc: Any) -> None:
                return None

        def open_key(root: Any, key: str, reserved: int, access: int) -> Handle:
            calls.append((root, key, reserved, access))
            if open_error is not None:
                raise open_error
            return Handle()

        def query(handle: Any, name: str) -> Any:
            calls.append(name)
            if isinstance(value, Exception):
                raise value
            return value

        return SimpleNamespace(HKEY_LOCAL_MACHINE="HKLM", KEY_READ=0x20019, KEY_WOW64_64KEY=0x100, REG_DWORD=4, OpenKey=open_key,
                               QueryValueEx=query, calls=calls)

    def dword(self, fake: SimpleNamespace) -> Any:
        with mock.patch.dict(sys.modules, {"winreg": fake}):
            return sec._WindowsSource().dword("SOFTWARE\\X", "Name")

    def test_a_number_is_read_through_the_64_bit_view_with_read_access_only(self) -> None:
        fake = self.fake_winreg(value=(7, 4))
        self.assertEqual(self.dword(fake), 7)
        root, key, reserved, access = fake.calls[0]
        self.assertEqual((root, key, reserved), ("HKLM", "SOFTWARE\\X", 0))
        self.assertEqual(access, 0x20019 | 0x100)

    def test_a_key_or_a_value_that_is_absent_is_none(self) -> None:
        self.assertIsNone(self.dword(self.fake_winreg(open_error=FileNotFoundError())))
        self.assertIsNone(self.dword(self.fake_winreg(value=FileNotFoundError())))

    def test_any_other_trouble_raises(self) -> None:
        with self.assertRaises(PermissionError):
            self.dword(self.fake_winreg(open_error=PermissionError()))
        with self.assertRaises(OSError):
            self.dword(self.fake_winreg(value=PermissionError()))
        with self.assertRaises(OSError):
            self.dword(self.fake_winreg(value=("text", 1)))                # not a number
        with self.assertRaises(OSError):
            self.dword(self.fake_winreg(value=(b"\x01", 3)))


class RealReaderTests(unittest.TestCase):
    def test_the_real_reader_never_runs_while_the_test_guard_is_on(self) -> None:
        self.assertEqual(os.environ.get(TEST_GUARD_ENV), "1", "run the tests with JARVIS_DESKTOP_TEST_GUARD=1")
        with self.assertRaises(RealBackendInTests):
            sec.Win32Security()
        with mock.patch.dict(os.environ, {TEST_GUARD_ENV: ""}):
            reader = sec.Win32Security()
        with self.assertRaises(RealBackendInTests):
            reader.read()

    def test_the_module_only_reads_and_starts_no_process(self) -> None:
        text = (Path(sec.__file__)).read_text(encoding="utf-8")
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        for forbidden in ("subprocess", "os.system", "Popen", "SetValue", "CreateKey", "DeleteValue", "DeleteKey", "KEY_WRITE",
                          "KEY_SET_VALUE", "KEY_ALL_ACCESS", "ControlService", "StartService", "ChangeServiceConfig",
                          "ShellExecute", "winreg.Set", "winreg.Create", "winreg.Delete"):
            self.assertNotIn(forbidden, code)
        self.assertEqual(sorted(set(re.findall(r"(?<![A-Za-z])_(SERVICE_\w+|SC_MANAGER_\w+)", code))),
                         ["SC_MANAGER_CONNECT", "SERVICE_PAUSED", "SERVICE_QUERY_STATUS", "SERVICE_RUNNING", "SERVICE_STOPPED"])

    def test_the_limits_are_the_briefs(self) -> None:
        self.assertEqual(sec.READ_LIMIT_S, 2.0)


class StuckReader:
    """A reader that waits for a gate: ``entered`` counts the reads that began, ``running`` the ones inside at once."""

    def __init__(self, state: Any = ALL_ON, hang: bool = False) -> None:
        self.state, self.hang = state, hang
        self.gate = threading.Event()
        self.entered = 0
        self.running = 0
        self.most = 0
        self._lock = threading.Lock()

    def read(self) -> Any:
        with self._lock:
            self.entered += 1
            self.running += 1
            self.most = max(self.most, self.running)
        try:
            if self.hang:
                self.gate.wait(30)
            return self.state
        finally:
            with self._lock:
                self.running -= 1


class BoundedReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.readers: list[StuckReader] = []

    def tearDown(self) -> None:
        for reader in self.readers:
            reader.gate.set()

    def make(self, **options: Any) -> StuckReader:
        reader = StuckReader(**options)
        self.readers.append(reader)
        return reader

    def test_a_normal_read_is_the_readers_state(self) -> None:
        weak = dataclasses.replace(ALL_ON, uac=sec.OFF)
        self.assertEqual(sec.BoundedReader(self.make(state=weak)).read(), weak)

    def test_a_reader_that_raises_is_unknown(self) -> None:
        class Raises:
            def read(self) -> Any:
                raise RuntimeError("SENTINEL")

        self.assertEqual(sec.BoundedReader(Raises()).read(), sec.UNKNOWN_STATE)

    def test_an_answer_that_is_not_a_state_is_unknown(self) -> None:
        for answer in (None, "on", {"uac": "on"}, 1, ALL_ON.__dict__, ()):
            with self.subTest(repr(answer)):
                self.assertEqual(sec.BoundedReader(self.make(state=answer)).read(), sec.UNKNOWN_STATE)

    def test_a_reader_that_hangs_is_unknown_when_the_time_is_up_and_the_call_returns(self) -> None:
        reader = sec.BoundedReader(self.make(hang=True), 0.3)
        begun = time.monotonic()
        self.assertEqual(reader.read(), sec.UNKNOWN_STATE)
        self.assertGreaterEqual(time.monotonic() - begun, 0.25)
        self.assertLess(time.monotonic() - begun, 2.0)

    def test_the_limit_is_two_seconds_unless_given(self) -> None:
        self.assertEqual(sec.BoundedReader(self.make())._limit_s, 2.0)
        with mock.patch.object(sec, "READ_LIMIT_S", 0.7):
            self.assertEqual(sec.BoundedReader(self.make())._limit_s, 0.7)

    def test_never_more_than_one_worker_stuck(self) -> None:
        stuck = self.make(hang=True)
        reader = sec.BoundedReader(stuck, 0.1)
        self.assertEqual(reader.read(), sec.UNKNOWN_STATE)
        for _ in range(5):
            self.assertEqual(reader.read(), sec.UNKNOWN_STATE)              # it waits for the stuck worker, then gives up
        self.assertEqual((stuck.entered, stuck.most), (1, 1))

    def test_when_the_stuck_read_ends_the_next_read_works_again(self) -> None:
        stuck = self.make(hang=True)
        reader = sec.BoundedReader(stuck, 0.2)
        self.assertEqual(reader.read(), sec.UNKNOWN_STATE)
        stuck.hang = False
        stuck.gate.set()
        deadline = time.monotonic() + 5
        answer = sec.UNKNOWN_STATE
        while time.monotonic() < deadline and answer == sec.UNKNOWN_STATE:
            answer = reader.read()
            time.sleep(0.02)
        self.assertEqual(answer, ALL_ON)

    def test_callers_on_two_threads_take_turns_and_both_get_the_state(self) -> None:
        class Slow(StuckReader):
            def read(self) -> Any:
                time.sleep(0.3)
                return super().read()

        slow = Slow()
        self.readers.append(slow)
        reader = sec.BoundedReader(slow, 2.0)
        answers: list[Any] = []
        threads = [threading.Thread(target=lambda: answers.append(reader.read())) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(answers, [ALL_ON] * 3)
        self.assertEqual(slow.most, 1)

    def test_the_repr_shows_nothing(self) -> None:
        self.assertEqual(repr(sec.BoundedReader(self.make())), "BoundedReader()")


class PartsTests(unittest.TestCase):
    """Fix 1: a state carries its parts, and weaker() compares every part, so a field that is already off for one reason cannot
    hide another way of going off."""

    def test_a_read_state_holds_every_part_in_order_all_on_for_the_normal_pc(self) -> None:
        self.assertEqual([name for name, _ in FULL.parts], list(sec.PARTS))
        self.assertEqual({value for _, value in FULL.parts}, {sec.ON})
        self.assertEqual(sorted(sec.PART_FIELDS["mpssvc"]), ["firewall_domain", "firewall_private", "firewall_public"])
        self.assertEqual(sec.PART_FIELDS["firewall_sign"], sec.PART_FIELDS["mpssvc"])

    def test_a_part_off_turns_exactly_its_fields_off(self) -> None:
        for name, fields in sec.PART_FIELDS.items():
            with self.subTest(name):
                state = with_part(FULL, name, sec.OFF)
                self.assertEqual(sec.weaker(FULL, state), tuple(f"{field}_off" for field in sec.SWITCHES if field in fields))
        # and a state read from a table has the fields its parts say
        for table, part, fields in ((dict(down=("WinDefend",)), "windefend", ("realtime",)),
                                    (dict(down=("mpssvc",)), "mpssvc", sec.PART_FIELDS["mpssvc"]),
                                    (dict(signs={sec.WSC_ANTIVIRUS: 2}), "antivirus_sign", ("antivirus",)),
                                    (dict(values={(sec.UAC_KEY, "EnableLUA"): 0}), "uac_flag", ("uac",))):
            with self.subTest(part):
                state = state_of(**table)
                self.assertEqual(dict(state.parts)[part], sec.OFF)
                self.assertEqual({field for field in sec.SWITCHES if getattr(state, field) == sec.OFF}, set(fields))

    def test_a_field_already_off_does_not_hide_another_way_of_going_off(self) -> None:
        """The firewall sign is not good at the start (all three firewall fields off); then one profile's EnableFirewall goes to 0:
        the fields are off -> off, but the part went on -> off."""
        before = state_of(signs={sec.WSC_FIREWALL: 2})
        self.assertEqual((before.firewall_domain, before.firewall_private, before.firewall_public), (sec.OFF,) * 3)
        after = state_of(signs={sec.WSC_FIREWALL: 2}, values={(profile_keys("firewall_public")[1], "EnableFirewall"): 0})
        self.assertEqual((after.firewall_domain, after.firewall_private, after.firewall_public), (sec.OFF,) * 3)
        self.assertEqual(sec.weaker(bare(before), bare(after)), ())                   # the fields alone see nothing
        self.assertEqual(sec.weaker(before, after), ("firewall_public_off",))         # the parts do
        other = state_of(values={(sec.DEFENDER, "DisableAntiSpyware"): 1}, down=("WinDefend",))      # another antivirus: realtime off
        self.assertEqual(sec.weaker(other, state_of(values={(sec.DEFENDER, "DisableAntiSpyware"): 1})), ())
        worse = state_of(values={(sec.DEFENDER, "DisableAntiSpyware"): 1, (REALTIME_KEY, "DisableRealtimeMonitoring"): 1},
                         down=("WinDefend",))
        self.assertEqual(sec.weaker(bare(other), bare(worse)), ())
        self.assertEqual(sec.weaker(other, worse), ("realtime_off",))

    def test_a_word_is_its_fields_word_once(self) -> None:
        down = state_of(down=("mpssvc",))
        self.assertEqual(sec.weaker(FULL, down), ("firewall_domain_off", "firewall_private_off", "firewall_public_off"))
        both = state_of(down=("mpssvc",), signs={sec.WSC_FIREWALL: 3})                  # two parts of the same three fields
        self.assertEqual(sec.weaker(FULL, both), ("firewall_domain_off", "firewall_private_off", "firewall_public_off"))
        self.assertEqual(sec.weaker(FULL, with_part(with_part(FULL, "windefend", sec.OFF), "realtime_flag", sec.OFF)),
                         ("realtime_off",))

    def test_off_is_the_word_when_the_same_field_is_also_unknown_another_way(self) -> None:
        state = with_part(with_part(FULL, "windefend", sec.OFF), "antispyware_flag", sec.UNKNOWN)
        self.assertEqual(sec.weaker(FULL, state), ("realtime_off",))
        self.assertEqual(sec.weaker(FULL, with_part(FULL, "antispyware_flag", sec.UNKNOWN)), ("realtime_unknown",))

    def test_a_part_the_new_state_does_not_have_is_unknown(self) -> None:
        self.assertEqual(sec.weaker(FULL, ALL_ON), tuple(f"{field}_unknown" for field in sec.SWITCHES))
        self.assertEqual(sec.weaker(ALL_ON, FULL), ())                                  # a part only the new one has: nothing to compare

    def test_a_part_that_stays_or_gets_better_is_not_weaker(self) -> None:
        off = with_part(FULL, "mpssvc", sec.OFF)
        self.assertEqual(sec.weaker(off, off), ())
        self.assertEqual(sec.weaker(off, FULL), ())
        self.assertEqual(sec.weaker(with_part(FULL, "mpssvc", sec.UNKNOWN), off), ())

    def test_the_private_profile_has_two_policy_names_and_either_at_zero_is_off(self) -> None:
        standard_policy = profile_keys("firewall_private")[0]
        private_policy = f"{sec.FIREWALL_POLICY}\\PrivateProfile"
        self.assertEqual(sec.PRIVATE_POLICY_PROFILE, "PrivateProfile")
        for label, values, off in (("PrivateProfile 0", {(private_policy, "EnableFirewall"): 0}, True),
                                   ("StandardProfile policy 0", {(standard_policy, "EnableFirewall"): 0}, True),
                                   ("PrivateProfile 1, StandardProfile policy 0", {(private_policy, "EnableFirewall"): 1,
                                                                                    (standard_policy, "EnableFirewall"): 0}, True),
                                   ("PrivateProfile 0, StandardProfile policy 1", {(private_policy, "EnableFirewall"): 0,
                                                                                    (standard_policy, "EnableFirewall"): 1}, True),
                                   ("PrivateProfile 1", {(private_policy, "EnableFirewall"): 1}, False),
                                   ("both 1", {(private_policy, "EnableFirewall"): 1, (standard_policy, "EnableFirewall"): 1}, False)):
            with self.subTest(label):
                state = state_of(values=values)
                self.assertEqual(state.firewall_private, sec.OFF if off else sec.ON)
                self.assertEqual((state.firewall_domain, state.firewall_public), (sec.ON, sec.ON))
                self.assertEqual(sec.weaker(FULL, state), ("firewall_private_off",) if off else ())
        self.assertEqual(dict(state_of().parts)["private_policy_flag"], sec.ON)         # not set: it says nothing
        self.assertEqual(state_of(values={(private_policy, "EnableFirewall"): PermissionError("x")}).firewall_private, sec.UNKNOWN)

    def test_the_second_policy_name_going_off_while_the_first_already_was_is_seen(self) -> None:
        standard = state_of(values={(profile_keys("firewall_private")[1], "EnableFirewall"): 0})
        both = state_of(values={(profile_keys("firewall_private")[1], "EnableFirewall"): 0,
                                (f"{sec.FIREWALL_POLICY}\\PrivateProfile", "EnableFirewall"): 0})
        self.assertEqual(sec.weaker(standard, both), ("firewall_private_off",))

    def test_a_state_with_a_bad_part_is_not_a_state(self) -> None:
        for parts in ([("windefend", "on")], (("windefend", "on"), ("windefend", "off")), (("nothing", "on"),), (("windefend", "maybe"),),
                      (("windefend",),), ("windefend",), ((["windefend"], "on"),), (("windefend", "on", 1),), None, 5):
            with self.subTest(repr(parts)), self.assertRaises(ValueError):
                dataclasses.replace(ALL_ON, parts=parts)
        dataclasses.replace(ALL_ON, parts=(("windefend", "on"), ("mpssvc", "unknown")))

    def test_an_unknown_part_makes_the_state_unreadable_even_when_every_field_is_known(self) -> None:
        state = with_part(FULL, "antispyware_flag", sec.UNKNOWN)
        self.assertEqual(state.realtime, sec.ON)
        self.assertTrue(state.unreadable)
        self.assertFalse(with_part(FULL, "windefend", sec.OFF).unreadable)


class StrongerTests(unittest.TestCase):
    """Fix 2: the baseline only goes up (pure)."""

    def test_part_by_part_the_stronger(self) -> None:
        a = with_part(with_part(FULL, "windefend", sec.OFF), "mpssvc", sec.UNKNOWN)
        b = with_part(with_part(FULL, "mpssvc", sec.OFF), "uac_flag", sec.OFF)
        result = sec.stronger(a, b)
        self.assertEqual(dict(result.parts)["windefend"], sec.ON)                      # off / on
        self.assertEqual(dict(result.parts)["mpssvc"], sec.OFF)                        # unknown / off
        self.assertEqual(dict(result.parts)["uac_flag"], sec.ON)                       # on / off
        self.assertEqual(result.parts, sec.stronger(b, a).parts)                       # the order of the two does not matter

    def test_field_by_field_and_the_prompt(self) -> None:
        a = dataclasses.replace(ALL_ON, uac=sec.OFF, firewall_public=sec.UNKNOWN, uac_prompt=sec.NEVER)
        b = dataclasses.replace(ALL_ON, antivirus=sec.OFF, firewall_public=sec.OFF, uac_prompt=sec.ASKS)
        result = sec.stronger(a, b)
        self.assertEqual((result.antivirus, result.uac, result.firewall_public, result.uac_prompt),
                         (sec.ON, sec.ON, sec.OFF, sec.ASKS))
        self.assertEqual(sec.stronger(dataclasses.replace(ALL_ON, uac_prompt=sec.SECURE),
                                      dataclasses.replace(ALL_ON, uac_prompt=sec.ALWAYS)).uac_prompt, sec.ALWAYS)

    def test_it_never_lowers_and_is_idempotent(self) -> None:
        weak = dataclasses.replace(with_part(FULL, "mpssvc", sec.OFF), firewall_domain=sec.OFF, uac_prompt=sec.NEVER)
        for other in (FULL, weak, sec.UNKNOWN_STATE, ALL_ON):
            with self.subTest(repr(other)[:40]):
                result = sec.stronger(FULL, other)
                self.assertEqual(sec.weaker(result, FULL), ())                         # nothing in it is below FULL
                self.assertEqual(sec.stronger(result, result), result)
        self.assertEqual(sec.stronger(FULL, FULL), FULL)
        self.assertEqual(sec.stronger(sec.UNKNOWN_STATE, FULL), FULL)

    def test_a_bad_moment_cannot_lower_the_bar_and_a_better_one_raises_it(self) -> None:
        bad_start = with_part(FULL, "windefend", sec.OFF)                              # realtime off at the start...
        bar = sec.stronger(bad_start, FULL)                                            # ...on at a later look
        self.assertEqual(sec.weaker(bar, bad_start), ("realtime_off",))
        self.assertEqual(sec.weaker(bad_start, bad_start), ())                         # (without the lift nothing would trip)

    def test_a_part_only_one_has_is_kept(self) -> None:
        self.assertEqual(sec.stronger(ALL_ON, FULL).parts, FULL.parts)
        self.assertEqual(sec.stronger(FULL, ALL_ON).parts, FULL.parts)


class UacAlwaysTests(unittest.TestCase):
    def prompt(self, behavior: int, secure: int | None = None) -> str:
        values = {(sec.UAC_KEY, "ConsentPromptBehaviorAdmin"): behavior}
        if secure is not None:
            values[(sec.UAC_KEY, "PromptOnSecureDesktop")] = secure
        return state_of(values=values).uac_prompt

    def test_always_notify_on_the_secure_desktop_is_its_own_step_above_the_default(self) -> None:
        self.assertEqual((self.prompt(1), self.prompt(2), self.prompt(5)), ("always", "always", "secure_desktop"))
        self.assertEqual((self.prompt(1, 1), self.prompt(2, 1)), ("always", "always"))
        self.assertEqual(sec.PROMPTS, ("always", "secure_desktop", "asks", "never", "unknown"))

    def test_always_down_to_the_default_is_weaker_and_the_other_way_is_not(self) -> None:
        always = dataclasses.replace(ALL_ON, uac_prompt=sec.ALWAYS)
        default = dataclasses.replace(ALL_ON, uac_prompt=sec.SECURE)
        self.assertEqual(sec.weaker(always, default), ("uac_prompt_lower",))
        self.assertEqual(sec.weaker(default, always), ())
        self.assertEqual(sec.weaker(always, dataclasses.replace(ALL_ON, uac_prompt=sec.NEVER)), ("uac_prompt_lower",))
        self.assertEqual(sec.weaker(always, always), ())

    def test_one_and_two_without_the_secure_desktop_stay_asks(self) -> None:
        self.assertEqual((self.prompt(1, 0), self.prompt(2, 0), self.prompt(5, 0)), ("asks", "asks", "asks"))


class RedLineTests(unittest.TestCase):
    """Fix 11: at most three things, then "and N more", never cut in the middle of a word."""

    def test_three_things_are_named_in_full(self) -> None:
        words = ("firewall_domain_off", "firewall_private_off", "firewall_public_off")
        self.assertEqual(sec.line(words), "Jarvis stopped the job: the firewall for domain networks went off, the firewall for "
                                          "private networks went off, the firewall for public networks went off")

    def test_more_than_three_is_and_n_more(self) -> None:
        words = tuple(f"{field}_unknown" for field in sec.FIELDS)
        text = sec.line(words)
        self.assertEqual(text, "Jarvis stopped the job: the antivirus can no longer be read, Defender's real-time protection can no "
                               "longer be read, the firewall for domain networks can no longer be read and 4 more")
        self.assertTrue(sec.line(words[:4]).endswith(" and 1 more"))
        self.assertLessEqual(len(text), 200)                                           # the state's line cap: nothing is cut

    def test_every_size_fits_the_cap_and_ends_whole(self) -> None:
        for size in range(1, len(sec.FIELDS) + 1):
            text = sec.line(tuple(f"{field}_unknown" for field in sec.FIELDS)[:size])
            self.assertLessEqual(len(text), 200)
            self.assertTrue(text.endswith(("read", "more")), text)

    def test_the_same_thing_is_named_once(self) -> None:
        self.assertEqual(sec.line(("uac_off", "uac_off")), "Jarvis stopped the job: UAC went off")

    def test_the_check_that_broke(self) -> None:
        self.assertEqual(sec.line((sec.CHECK_FAILED,)), "Jarvis stopped the job: it could not check the antivirus, the firewall and UAC")


class NumbersOnlyTests(unittest.TestCase):
    """Fix 8: the Enable / Disable flags raise on anything that is not a plain number (a bool too)."""

    def test_the_flags_raise_on_anything_that_is_not_an_int(self) -> None:
        for value in (True, False, "0", "", b"0", None, 0.0, 1.5, [0], (0,), {}):
            with self.subTest(repr(value)):
                with self.assertRaises(ValueError):
                    sec._disabled_flag(value)
                with self.assertRaises(ValueError):
                    sec._enable_flag(value)
        self.assertEqual((sec._disabled_flag(0), sec._disabled_flag(1), sec._enable_flag(0), sec._enable_flag(1)),
                         (sec.ON, sec.OFF, sec.OFF, sec.ON))

    def test_a_wrong_typed_value_in_the_registry_answer_is_unknown_never_on(self) -> None:
        for value in (True, False, "0", b"\x00", 0.0):
            with self.subTest(repr(value)):
                state = state_of(values={(profile_keys("firewall_public")[1], "EnableFirewall"): value,
                                         (REALTIME_KEY, "DisableRealtimeMonitoring"): value, (sec.UAC_KEY, "EnableLUA"): value,
                                         (sec.UAC_KEY, "ConsentPromptBehaviorAdmin"): value})
                self.assertEqual((state.firewall_public, state.realtime, state.uac, state.uac_prompt), (sec.UNKNOWN,) * 4)


class BrokenStateTests(unittest.TestCase):
    """Fix 8: BoundedReader gives back only a SecurityState it has built again."""

    def test_a_state_changed_after_it_was_made_is_unknown(self) -> None:
        for field, value in (("antivirus", "maybe"), ("uac_prompt", "on"), ("uac", None), ("parts", [("windefend", "on")]),
                             ("parts", (("windefend", "perhaps"),))):
            with self.subTest(field, value=value):
                state = dataclasses.replace(FULL)
                object.__setattr__(state, field, value)
                self.assertEqual(sec.BoundedReader(StuckReader(state=state), 0.5).read(), sec.UNKNOWN_STATE)

    def test_a_subclass_comes_back_as_a_plain_state(self) -> None:
        class Mine(sec.SecurityState):
            pass

        mine = Mine(ALL_ON.antivirus, ALL_ON.realtime, ALL_ON.firewall_domain, ALL_ON.firewall_private, ALL_ON.firewall_public,
                    ALL_ON.uac, ALL_ON.uac_prompt)
        answer = sec.BoundedReader(StuckReader(state=mine), 0.5).read()
        self.assertEqual(answer, ALL_ON)
        self.assertIs(type(answer), sec.SecurityState)

    def test_clean_gives_back_an_equal_new_state_or_raises(self) -> None:
        self.assertEqual(sec.clean(FULL), FULL)
        self.assertIsNot(sec.clean(FULL), FULL)
        for bad in (None, "on", {"uac": "on"}, ALL_ON.__dict__):
            with self.subTest(repr(bad)), self.assertRaises(ValueError):
                sec.clean(bad)


class ThreadStartTests(unittest.TestCase):
    """Fix 8: any Exception when the worker is started gives the lock back and answers unknown."""

    def test_any_exception_at_thread_start_is_unknown_and_the_next_read_works(self) -> None:
        reader = sec.BoundedReader(StuckReader(), 0.5)
        for error in (RuntimeError("can't start new thread"), OSError("no"), MemoryError(), ValueError("x"), Exception("any")):
            with self.subTest(type(error).__name__):
                with mock.patch.object(sec.threading, "Thread", side_effect=error):
                    self.assertEqual(reader.read(), sec.UNKNOWN_STATE)
                self.assertEqual(reader.read(), ALL_ON)                                # the lock was given back


class LateWorkerTests(unittest.TestCase):
    """Fix 3: a read that finds the last worker still busy waits for it (up to the limit), then does its own fresh read; the late
    worker's answer is never used; still at most one worker."""

    def test_the_second_read_waits_then_reads_afresh(self) -> None:
        late_answer = dataclasses.replace(ALL_ON, uac=sec.OFF)

        class Stale(StuckReader):
            def read(self) -> Any:
                first = self.entered == 0
                super().read()
                return late_answer if first else ALL_ON

        late = Stale(hang=True)
        reader = sec.BoundedReader(late, 0.3)
        self.assertEqual(reader.read(), sec.UNKNOWN_STATE)                            # the first one hangs past the limit
        timer = threading.Timer(0.15, late.gate.set)
        self.addCleanup(timer.cancel)
        self.addCleanup(late.gate.set)
        timer.start()
        begun = time.monotonic()
        late.hang = False                                                             # (the fresh read must not hang)
        answer = reader.read()                                                        # waits for the late worker (~0.15 s)...
        self.assertEqual(answer, ALL_ON)                                              # ...then its own read, not the late answer
        self.assertGreaterEqual(time.monotonic() - begun, 0.1)
        self.assertEqual((late.entered, late.most), (2, 1))

    def test_a_worker_that_is_still_stuck_after_the_wait_is_unknown_and_no_second_one_starts(self) -> None:
        stuck = StuckReader(hang=True)
        reader = sec.BoundedReader(stuck, 0.2)
        self.addCleanup(stuck.gate.set)
        begun = time.monotonic()
        self.assertEqual(reader.read(), sec.UNKNOWN_STATE)
        self.assertEqual(reader.read(), sec.UNKNOWN_STATE)
        self.assertGreaterEqual(time.monotonic() - begun, 0.35)                       # the second one waited its 0.2 s too
        self.assertEqual((stuck.entered, stuck.most), (1, 1))


class RealSourceCostTests(unittest.TestCase):
    """Fix 4 and 5: the real source against a made-up winreg, advapi32 and wscapi."""

    class Winreg:
        HKEY_LOCAL_MACHINE, KEY_READ, KEY_WOW64_64KEY, REG_DWORD = "HKLM", 0x20019, 0x100, 4

        def __init__(self) -> None:
            self.opened: dict[str, int] = {}
            self.open_now = 0
            self.denied: tuple[str, ...] = ()

        def OpenKey(self, root: Any, path: str, reserved: int, access: int) -> Any:
            self.opened[path] = self.opened.get(path, 0) + 1
            if path in self.denied:
                raise PermissionError(5, "denied")
            self.open_now += 1
            outer = self

            class Handle:
                def __enter__(self) -> "Handle":
                    return self

                def __exit__(self, *exc: Any) -> None:
                    outer.open_now -= 1

            return Handle()

        def QueryValueEx(self, handle: Any, name: str) -> Any:
            raise FileNotFoundError(2, "no value")

    class Advapi:
        def __init__(self) -> None:
            self.states: dict[str, int] = {}
            self.missing: tuple[str, ...] = ()
            self.managers = 0
            self.handles = 0
            self.services: list[str] = []
            self.err = 0
            self.current = 4

        def OpenSCManagerW(self, *args: Any) -> int:
            self.managers += 1
            self.handles += 1
            return 11

        def OpenServiceW(self, manager: int, name: str, access: int) -> int:
            self.services.append(name)
            if name in self.missing:
                self.err = 1060
                return 0
            self.handles += 1
            self.current = self.states.get(name, 4)
            return 22

        def QueryServiceStatus(self, handle: int, ref: Any) -> int:
            ref._obj.current_state = self.current
            return 1

        def CloseServiceHandle(self, handle: int) -> int:
            self.handles -= 1
            return 1

    def setUp(self) -> None:
        self.winreg = self.Winreg()
        self.advapi = self.Advapi()
        wsc = SimpleNamespace(WscGetSecurityProviderHealth=lambda provider, ref: (setattr(ref._obj, "value", 0), 0)[1])
        for patcher in (mock.patch.dict(sys.modules, {"winreg": self.winreg}), mock.patch.object(sec, "_advapi", lambda: self.advapi),
                        mock.patch.object(sec, "_wscapi", lambda: wsc),
                        mock.patch.object(sec.ctypes, "get_last_error", lambda: self.advapi.err)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def read(self) -> sec.SecurityState:
        with sec._WindowsSource() as source:
            return sec.state_from(source)

    def test_each_registry_key_is_opened_once_per_read_and_all_are_closed(self) -> None:
        self.assertEqual(self.read(), FULL)
        self.assertEqual(set(self.winreg.opened.values()), {1})
        self.assertEqual(self.winreg.open_now, 0)
        self.assertEqual(len(self.winreg.opened), 12)                                   # 12 keys, though 14 questions are asked
        self.read()
        self.assertEqual(set(self.winreg.opened.values()), {2})                         # a second read opens each again, once

    def test_a_key_that_is_denied_is_asked_for_once_too(self) -> None:
        self.winreg.denied = (sec.UAC_KEY,)
        state = self.read()
        self.assertEqual(self.winreg.opened[sec.UAC_KEY], 1)                            # three questions (LUA, prompt, desktop), one open
        self.assertEqual((state.uac, state.uac_prompt), (sec.UNKNOWN, sec.UNKNOWN))

    def test_one_service_manager_handle_serves_both_services_and_nothing_is_left_open(self) -> None:
        self.read()
        self.assertEqual((self.advapi.managers, sorted(self.advapi.services)), (1, ["WinDefend", "mpssvc"]))
        self.assertEqual(self.advapi.handles, 0)

    def test_on_its_own_a_call_opens_and_closes_what_it_needs(self) -> None:
        source = sec._WindowsSource()
        self.assertTrue(source.running("WinDefend"))
        self.assertTrue(source.running("mpssvc"))
        self.assertEqual((self.advapi.managers, self.advapi.handles), (2, 0))
        self.assertIsNone(source.dword("SOFTWARE\\X", "Name"))
        self.assertEqual(self.winreg.open_now, 0)

    def test_the_service_states(self) -> None:
        for number, label, expect in ((4, "running", True), (1, "stopped", False), (7, "paused", False), (2, "start pending", None),
                                      (3, "stop pending", None), (5, "continue pending", None), (6, "pause pending", None),
                                      (0, "state 0", None), (0xFFFFFFFF, "unknown state", None)):
            with self.subTest(label):
                self.advapi.states["WinDefend"] = number
                source = sec._WindowsSource()
                if expect is None:
                    with self.assertRaises(ValueError):
                        source.running("WinDefend")
                else:
                    self.assertEqual(source.running("WinDefend"), expect)
                self.assertEqual(self.advapi.handles, 0)

    def test_a_service_that_is_changing_is_unknown_not_off(self) -> None:
        for number in (2, 3, 5, 6):
            with self.subTest(number):
                self.advapi.states.update({"WinDefend": number, "mpssvc": number})
                state = self.read()
                self.assertEqual((state.realtime, state.firewall_domain, state.firewall_private, state.firewall_public),
                                 (sec.UNKNOWN,) * 4)
                self.assertEqual(sec.weaker(FULL, state), ("realtime_unknown", "firewall_domain_unknown", "firewall_private_unknown",
                                                           "firewall_public_unknown"))
        for number in (1, 7):
            with self.subTest(number):
                self.advapi.states.update({"WinDefend": number, "mpssvc": number})
                self.assertEqual(self.read().realtime, sec.OFF)

    def test_a_service_that_is_not_there_is_off(self) -> None:
        self.advapi.missing = ("WinDefend",)
        self.assertEqual(self.read().realtime, sec.OFF)


class DllLoadTests(unittest.TestCase):
    """Fix 4: the DLLs are loaded once, from System32 only, and never at import."""

    def tearDown(self) -> None:
        sec._advapi.cache_clear()
        sec._wscapi.cache_clear()

    def test_each_dll_is_made_once_from_system32_only(self) -> None:
        loads: list[tuple[str, dict[str, Any]]] = []

        def win_dll(name: str, **options: Any) -> Any:
            loads.append((name, options))
            return mock.MagicMock()

        sec._advapi.cache_clear()
        sec._wscapi.cache_clear()
        with mock.patch.object(sec.ctypes, "WinDLL", win_dll):
            first, second = sec._advapi(), sec._advapi()
            third, fourth = sec._wscapi(), sec._wscapi()
        self.assertIs(first, second)
        self.assertIs(third, fourth)
        self.assertEqual([(name, options.get("winmode")) for name, options in loads], [("advapi32", 0x800), ("wscapi", 0x800)])
        self.assertEqual(sec._SYSTEM32_ONLY, 0x800)

    def test_nothing_is_loaded_when_the_module_is_imported(self) -> None:
        root = Path(__file__).resolve().parent.parent
        code = ("import sys, ctypes\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "def boom(*a, **k):\n    raise SystemExit('a DLL was loaded at import')\n"
                "ctypes.WinDLL = boom\n"
                "import briefing_reader.pcjob.security as s\n"
                "print('ok', s._advapi.cache_info().currsize, s._wscapi.cache_info().currsize)\n")
        done = subprocess.run([sys.executable, "-I", "-c", code, str(root)], capture_output=True, text=True, timeout=120,
                              env={**os.environ, "JARVIS_DESKTOP_TEST_GUARD": "1", "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "ok 0 0"), done.stderr)


if __name__ == "__main__":
    unittest.main()
