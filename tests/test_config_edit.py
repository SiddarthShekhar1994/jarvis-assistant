"""Changing one true / false line of config.toml (config_edit.py, settings_switches.py): no Qt.

Every file is a temporary one made here; the repo's config.toml and the owner's are never read or written (the repo's is
checked to be unchanged)."""

from __future__ import annotations

import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from briefing_reader import config, config_edit, settings_switches
from briefing_reader.settings_switches import SWITCHES

_REPO_CONFIG = config.PROJECT_ROOT / config.CONFIG_FILE_NAME
_REPO_BYTES = _REPO_CONFIG.read_bytes()

# The owner-style file: sections removed and added again, hand-made comments, a multi-line list, [autonomy] without
# followups, [agent] holding only `enabled` at the very end.
OWNER = """# my settings (fixture)
[ask]
enabled = true
model = "sonnet"   # the quick one

[meetings]
enabled = false   # keep off for now
device = "auto"
live = false

[desktop]
enabled = true
folders = ["desktop",
           "documents"]
hud_key = "ctrl+alt+h"

[standing]
enabled = false

[talk]
# talk note
enabled = false
key = "ctrl+alt+space"

[autonomy]
enabled = true
todos = true
# calendar note
calendar = true
rsvp = true
settings = true
meetings = true
capture = true
docs = true
trust = true
# sites note
web_sites = true

[agent]
enabled = false
"""


def tearDownModule() -> None:
    if _REPO_CONFIG.read_bytes() != _REPO_BYTES:
        raise AssertionError("the repo's config.toml changed during test_config_edit")


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "config.toml"

    def write(self, text: str | bytes) -> Path:
        self.path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return self.path

    def text(self) -> str:
        return self.path.read_bytes().decode("utf-8-sig")

    def assertOnlyLine(self, old: str, new: str, was: str | None, now: str | None) -> None:
        """``new`` differs from ``old`` by one line only: ``was`` became ``now`` (None: added / not there)."""
        old_lines, new_lines = old.split("\n"), new.split("\n")
        if was is not None:
            self.assertEqual(len(new_lines), len(old_lines))
            changed = [(a, b) for a, b in zip(old_lines, new_lines) if a != b]
            self.assertEqual(changed, [(was, now)])
        else:
            self.assertEqual(len(new_lines), len(old_lines) + 1)
            self.assertEqual([line for line in new_lines if line not in old_lines], [now])
            rest = list(new_lines)
            rest.remove(now)
            self.assertEqual(rest, old_lines)


class SetBoolTests(Case):
    def test_every_switch_flips_its_own_line_only(self) -> None:
        self.write(OWNER)
        for item in SWITCHES:
            before = self.text()
            old_doc = tomllib.loads(before)
            current = config_edit.read_bool(self.path, item.table, item.key)
            expected_old = current if current is not None else getattr(
                settings_switches._DEFAULTS[item.table](), item.key)
            self.assertTrue(config_edit.set_bool(self.path, item.table, item.key, not expected_old), item.name)
            after = self.text()
            doc = tomllib.loads(after)
            self.assertIs(doc[item.table][item.key], not expected_old, item.name)
            old_doc.setdefault(item.table, {})[item.key] = not expected_old
            self.assertEqual(doc, old_doc, item.name)                    # nothing else differs in meaning
            old_lines, new_lines = before.split("\n"), after.split("\n")
            if current is not None:
                self.assertEqual(len(new_lines), len(old_lines), item.name)
                self.assertEqual(sum(a != b for a, b in zip(old_lines, new_lines)), 1, item.name)
            elif f"[{item.table}]" not in before:                        # D1: [wake] is not in the fixture: added whole
                self.assertIn(len(new_lines) - len(old_lines), (2, 3), item.name)
            else:                                                        # the table is there, the key is not: one line
                self.assertEqual(len(new_lines), len(old_lines) + 1, item.name)

    def test_value_swapped_in_place_keeping_comment_and_indent(self) -> None:
        self.write(OWNER)
        self.assertTrue(config_edit.set_bool(self.path, "meetings", "enabled", True))
        self.assertOnlyLine(OWNER, self.text(), "enabled = false   # keep off for now",
                            "enabled = true   # keep off for now")
        self.assertEqual(self.text().count("# talk note\nenabled = false"), 1)    # [talk] untouched

    def test_missing_key_is_added_under_its_header(self) -> None:
        self.write(OWNER)
        self.assertTrue(config_edit.set_bool(self.path, "autonomy", "followups", False))
        new = self.text()
        self.assertOnlyLine(OWNER, new, None, "followups = false")
        lines = new.split("\n")
        self.assertEqual(lines[lines.index("[autonomy]") + 1], "followups = false")
        self.assertIs(config.load_config(self.dir, environ={"LOCALAPPDATA": str(self.dir / "l")}).autonomy.followups,
                      False)

    def test_missing_section_is_added_at_the_end(self) -> None:
        text = OWNER.replace("[standing]\nenabled = false\n\n", "")          # the owner removed a whole section
        self.write(text)
        self.assertTrue(config_edit.set_bool(self.path, "standing", "enabled", True))
        new = self.text()
        self.assertEqual(new, text + "\n[standing]\nenabled = true\n")
        self.assertIs(tomllib.loads(new)["standing"]["enabled"], True)

    def test_section_added_to_a_file_without_final_newline_and_to_an_empty_one(self) -> None:
        self.write("[ask]\nenabled = true")
        self.assertTrue(config_edit.set_bool(self.path, "talk", "enabled", True))
        self.assertEqual(self.text(), "[ask]\nenabled = true\n\n[talk]\nenabled = true\n")
        self.write("")
        self.assertTrue(config_edit.set_bool(self.path, "talk", "enabled", True))
        self.assertEqual(self.text(), "[talk]\nenabled = true\n")

    def test_the_agent_section_holding_only_enabled_at_the_end(self) -> None:
        self.write(OWNER)
        self.assertTrue(config_edit.set_bool(self.path, "agent", "enabled", True))
        self.assertTrue(self.text().endswith("[agent]\nenabled = true\n"))
        self.assertTrue(config_edit.set_bool(self.path, "agent", "enabled", False))
        self.assertEqual(self.text(), OWNER)                                  # and back, byte for byte

    def test_flip_and_flip_back_restores_every_byte(self) -> None:
        for item in SWITCHES:
            self.write(OWNER)
            current = config_edit.read_bool(self.path, item.table, item.key)
            if current is None:
                continue                                                     # an added line stays: not a flip back
            self.assertTrue(config_edit.set_bool(self.path, item.table, item.key, not current))
            self.assertTrue(config_edit.set_bool(self.path, item.table, item.key, current))
            self.assertEqual(self.path.read_bytes(), OWNER.encode("utf-8"), item.name)

    def test_crlf_and_bom_kept(self) -> None:
        crlf = OWNER.replace("\n", "\r\n").encode("utf-8")
        self.write(crlf)
        self.assertTrue(config_edit.set_bool(self.path, "meetings", "enabled", True))
        self.assertTrue(config_edit.set_bool(self.path, "autonomy", "followups", False))
        self.assertTrue(config_edit.set_bool(self.path, "wake_x", "enabled", True))
        data = self.path.read_bytes()
        self.assertEqual(data.count(b"\n"), data.count(b"\r\n"))             # every line ending is still CRLF
        self.assertIs(tomllib.loads(data.decode("utf-8"))["wake_x"]["enabled"], True)
        self.write(b"\xef\xbb\xbf" + OWNER.encode("utf-8"))
        self.assertTrue(config_edit.set_bool(self.path, "meetings", "enabled", True))
        data = self.path.read_bytes()
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(data[3:], OWNER.replace("enabled = false   # keep off", "enabled = true   # keep off")
                         .encode("utf-8"))

    def test_a_file_that_cannot_be_changed_safely_is_left_alone(self) -> None:
        cases = {
            "not toml": "[meetings\nenabled = false\n",
            "not a plain true or false": "[meetings]\nenabled = \"no\"\n",
            "a table given as a value": "meetings = { enabled = false }\n",
        }
        for name, text in cases.items():
            self.write(text)
            with self.assertLogs("briefing_reader.config_edit", level="WARNING"):
                self.assertFalse(config_edit.set_bool(self.path, "meetings", "enabled", True), name)
            self.assertEqual(self.text(), text, name)
        self.write(b"\xff\xfe[\x00")                                          # not UTF-8
        with self.assertLogs("briefing_reader.config_edit", level="WARNING"):
            self.assertFalse(config_edit.set_bool(self.path, "meetings", "enabled", True))
        with self.assertLogs("briefing_reader.config_edit", level="WARNING"):
            self.assertFalse(config_edit.set_bool(self.dir / "missing.toml", "meetings", "enabled", True))
        self.assertFalse((self.dir / "missing.toml").exists())
        self.assertFalse(config_edit.set_bool(self.path, "bad name", "enabled", True))
        self.assertFalse(config_edit.set_bool(self.path, "meetings", "enabled", "yes"))     # type: ignore[arg-type]

    def test_no_temporary_file_is_left_and_a_failed_replace_changes_nothing(self) -> None:
        self.write(OWNER)
        self.assertTrue(config_edit.set_bool(self.path, "talk", "enabled", True))
        self.assertEqual([item.name for item in self.dir.iterdir()], ["config.toml"])
        before = self.path.read_bytes()
        with mock.patch.object(config_edit.atomic, "replace", side_effect=PermissionError("busy")):
            with self.assertLogs("briefing_reader.config_edit", level="WARNING"):
                self.assertFalse(config_edit.set_bool(self.path, "talk", "enabled", False))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([item.name for item in self.dir.iterdir()], ["config.toml"])

    def test_logs_hold_names_only(self) -> None:
        self.write(OWNER)
        with self.assertLogs("briefing_reader.config_edit", level="INFO") as logs:
            config_edit.set_bool(self.path, "meetings", "enabled", True)
        self.assertEqual(logs.output, ["INFO:briefing_reader.config_edit:Config: meetings.enabled set to true"])

    def test_the_test_guard_keeps_it_inside_the_temporary_folder(self) -> None:
        outside = Path("C:/NotTheTempFolder/config.toml")
        with mock.patch.dict(os.environ, {"JARVIS_DESKTOP_TEST_GUARD": "1"}):
            with self.assertLogs("briefing_reader.config_edit", level="WARNING"):
                self.assertFalse(config_edit.set_bool(outside, "meetings", "enabled", True))
            self.assertIsNone(config_edit.read_bool(outside, "meetings", "enabled"))


class StateTests(Case):
    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for item in SWITCHES:
            if item.env:
                os.environ.pop(item.env, None)

    def config(self, text: str) -> config.Config:
        self.write(text)
        return config.load_config(self.dir, environ={"LOCALAPPDATA": str(self.dir / "l")})

    def test_state_follows_the_file_and_says_when_the_app_differs(self) -> None:
        cfg = self.config(OWNER)
        meetings = settings_switches.by_label("Meetings")
        self.assertEqual(settings_switches.state(cfg, meetings), settings_switches.SwitchState(on=False))
        self.assertTrue(config_edit.set_bool(self.path, "meetings", "enabled", True))
        state = settings_switches.state(cfg, meetings)
        self.assertEqual((state.on, state.pending, state.forced, state.writable), (True, True, False, True))

    def test_the_environment_decides_and_is_never_written(self) -> None:
        cfg = self.config(OWNER)
        meetings = settings_switches.by_label("Meetings")
        for value, on in (("true", True), ("false", False), ("on", True), ("0", False)):
            with mock.patch.dict(os.environ, {"JARVIS_MEETINGS_ENABLED": value}):
                state = settings_switches.state(cfg, meetings)
                self.assertEqual((state.on, state.forced, state.writable), (on, True, False))
                self.assertFalse(settings_switches.flip(cfg, meetings, not on))
        with mock.patch.dict(os.environ, {"JARVIS_MEETINGS_ENABLED": "maybe"}):     # not true / false: no force
            self.assertFalse(settings_switches.state(cfg, meetings).forced)
        self.assertEqual(self.text(), OWNER)

    def test_an_autonomy_line_reaches_the_running_config(self) -> None:
        from briefing_reader import autonomy

        cfg = self.config(OWNER)
        self.assertTrue(autonomy.allowed(cfg, autonomy.TODOS))
        self.assertTrue(settings_switches.flip(cfg, settings_switches.by_label("To-dos on their own"), False))
        self.assertFalse(autonomy.allowed(cfg, autonomy.TODOS))
        self.assertTrue(autonomy.allowed(cfg, autonomy.CALENDAR))
        self.assertTrue(settings_switches.flip(cfg, settings_switches.by_label("Everything on its own"), False))
        self.assertFalse(autonomy.allowed(cfg, autonomy.CALENDAR))
        # the next start agrees
        again = config.load_config(self.dir, environ={"LOCALAPPDATA": str(self.dir / "l")})
        self.assertEqual((again.autonomy.todos, again.autonomy.enabled), (False, False))
        self.assertEqual(config.AutonomyConfig().todos, True)                        # a fresh table is untouched
        with self.assertRaises(ValueError):
            cfg.autonomy.set_live("not_a_switch", True)

    def test_a_restart_line_does_not_touch_the_running_config(self) -> None:
        cfg = self.config(OWNER)
        self.assertTrue(settings_switches.flip(cfg, settings_switches.by_label("Desktop"), False))
        self.assertTrue(cfg.desktop.enabled)                                         # the app keeps what it started with
        self.assertIs(config_edit.read_bool(self.path, "desktop", "enabled"), False)

    def test_every_autonomy_flag_has_a_switch(self) -> None:
        own = {item.key for item in SWITCHES if item.table == "autonomy"}
        self.assertEqual(own, set(config.AUTONOMY_FLAGS))


if __name__ == "__main__":
    unittest.main()
