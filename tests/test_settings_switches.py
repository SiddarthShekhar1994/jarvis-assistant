"""Settings > On and off (settings_view.SettingsStage, settings_switches.py, config_edit.py): the switches write one
line of config.toml at once. Qt offscreen. Every file is a temporary one; the repo's config.toml is never touched."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from briefing_reader import autonomy, config, config_edit, settings_switches, settings_view
from briefing_reader.look_ui import SwitchButton
from tests.test_config_edit import OWNER
from tests.ui_fakes import fonts, settle

_app: QApplication | None = None
_REPO_CONFIG = config.PROJECT_ROOT / config.CONFIG_FILE_NAME
_REPO_BYTES = _REPO_CONFIG.read_bytes()
GROUP = settings_view.SWITCHES_GROUP


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_settings_switches", "-platform", "offscreen"])
    fonts()


def tearDownModule() -> None:
    if _REPO_CONFIG.read_bytes() != _REPO_BYTES:
        raise AssertionError("the repo's config.toml changed during test_settings_switches")


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for item in settings_switches.SWITCHES:
            if item.env:
                os.environ.pop(item.env, None)

    def stage(self, toml: str = OWNER) -> settings_view.SettingsStage:
        self.path = self.root / "config.toml"
        self.path.write_bytes(toml.encode("utf-8"))
        self.config = config.load_config(self.root, environ={"NOTION_TOKEN": "", "LOCALAPPDATA": str(self.root / "l")})
        stage = settings_view.SettingsStage()
        self.addCleanup(stage.deleteLater)
        stage.resize(1100, 1600)
        stage.set_config(self.config)
        stage.show()
        stage.select_group(GROUP)
        settle()
        return stage

    def notes(self, stage: settings_view.SettingsStage) -> list[str]:
        return [label.text() for label in stage.findChildren(QLabel) if label.objectName() == "settingsRowNote"]


class SwitchRowTests(Case):
    def test_the_group_lists_every_switch_in_the_existing_screen(self) -> None:
        stage = self.stage()
        self.assertIn(GROUP, stage.group_buttons)
        self.assertEqual(stage.group_buttons[GROUP].text(), "On and off")
        self.assertEqual([label for label, _ in stage.rows()], [item.label for item in settings_switches.SWITCHES])
        self.assertEqual(set(stage.switch_buttons), {item.label for item in settings_switches.SWITCHES})
        for label in ("Meetings", "Live meeting helper", "Desktop", "Agent", "Standing agents", "Talk"):
            self.assertIn(label, stage.switch_buttons)
        self.assertEqual(dict(stage.rows())["Meetings"], "Off")
        self.assertEqual(dict(stage.rows())["Desktop"], "On")
        self.assertEqual(dict(stage.rows())["Follow-up drafts"], "On")                 # the key the file lacks: default
        self.assertIn("config.toml, then restart Jarvis", stage.text_label.text())
        for label, button in stage.switch_buttons.items():                              # the existing switch, with a name
            self.assertIsInstance(button, SwitchButton)
            self.assertIn(button.accessibleName(), (f"{label}, on", f"{label}, off"))
            self.assertEqual(button.focusPolicy(), Qt.FocusPolicy.StrongFocus)
            self.assertTrue(button.isEnabled())

    def test_each_switch_flips_only_its_line_and_says_so(self) -> None:
        stage = self.stage()
        for item in settings_switches.SWITCHES:
            before = self.path.read_bytes()
            was = stage.switch_buttons[item.label].isChecked()
            stage.switch_buttons[item.label].click()
            settle()
            after = self.path.read_bytes()
            self.assertIs(config_edit.read_bool(self.path, item.table, item.key), not was, item.name)
            old_lines, new_lines = before.decode().split("\n"), after.decode().split("\n")
            room = 3 if f"[{item.table}]" not in before.decode() else 1   # a table the file lacks is added whole (D1: [wake])
            self.assertLessEqual(abs(len(new_lines) - len(old_lines)), room, item.name)
            self.assertLessEqual(len([line for line in new_lines if line not in old_lines]), room, item.name)
            self.assertLessEqual(len([line for line in old_lines if line not in new_lines]), 1, item.name)
            button = stage.switch_buttons[item.label]                                  # the screen follows the file
            self.assertIs(button.isChecked(), not was, item.name)
            self.assertEqual(button.accessibleName(), settings_switches.accessible_name(item.label, not was))
            self.assertEqual(dict(stage.rows())[item.label], "On" if not was else "Off")

    def test_flipping_twice_restores_the_file(self) -> None:
        stage = self.stage()
        before = self.path.read_bytes()
        for label in ("Meetings", "Agent", "Talk", "Calendar on its own"):
            stage.switch_buttons[label].click()
            settle()
            stage.switch_buttons[label].click()
            settle()
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_switch_the_file_lacks_adds_its_line_and_a_missing_section_is_added(self) -> None:
        stage = self.stage(OWNER.replace("[standing]\nenabled = false\n\n", ""))
        stage.switch_buttons["Standing agents"].click()
        settle()
        self.assertTrue(self.path.read_text(encoding="utf-8").endswith("\n[standing]\nenabled = true\n"))
        stage.switch_buttons["Follow-up drafts"].click()                                # absent from [autonomy]
        settle()
        self.assertIn("[autonomy]\nfollowups = false\n", self.path.read_text(encoding="utf-8"))

    def test_signal_names_the_key(self) -> None:
        stage = self.stage()
        seen: list[tuple[str, bool]] = []
        stage.switchChanged.connect(lambda name, value: seen.append((name, value)))
        stage.switch_buttons["Talk"].click()
        settle()
        stage.switch_buttons["Talk"].click()
        settle()
        self.assertEqual(seen, [("talk.enabled", True), ("talk.enabled", False)])

    def test_keyboard_toggles_and_stays_on_the_switch(self) -> None:
        stage = self.stage()
        QTest.keyClick(stage.switch_buttons["Live meeting helper"], Qt.Key.Key_Space)
        settle()
        self.assertIs(config_edit.read_bool(self.path, "meetings", "live"), True)
        self.assertEqual(stage.switch_buttons["Live meeting helper"].accessibleName(), "Live meeting helper, on")
        self.assertTrue(stage.switch_buttons["Live meeting helper"].hasFocus())


class WhenItAppliesTests(Case):
    def test_an_autonomy_switch_holds_at_once(self) -> None:
        stage = self.stage()
        self.assertTrue(autonomy.allowed(self.config, autonomy.CAPTURE))
        stage.switch_buttons["Capture on its own"].click()
        settle()
        self.assertFalse(autonomy.allowed(self.config, autonomy.CAPTURE))            # no restart, no reload
        self.assertNotIn(settings_switches.NEXT_OPEN, self.notes(stage))
        stage.switch_buttons["Everything on its own"].click()
        settle()
        self.assertFalse(autonomy.allowed(self.config, autonomy.TODOS))
        stage.switch_buttons["Everything on its own"].click()
        stage.switch_buttons["Capture on its own"].click()
        settle()
        self.assertTrue(autonomy.allowed(self.config, autonomy.CAPTURE))

    def test_approve_by_voice_holds_at_once(self) -> None:
        stage = self.stage()
        self.assertTrue(self.config.wake.approve_by_voice)
        self.assertTrue(stage.switch_buttons["Approve by voice"].isChecked())
        stage.switch_buttons["Approve by voice"].click()
        settle()
        self.assertFalse(self.config.wake.approve_by_voice)                          # the voice path reads it at decision time
        self.assertIs(config_edit.read_bool(self.path, "wake", "approve_by_voice"), False)
        self.assertNotIn(settings_switches.NEXT_OPEN, self.notes(stage))
        self.assertTrue(self.config.wake.only_my_voice)                              # the other [wake] key is not touched
        stage.switch_buttons["Approve by voice"].click()
        settle()
        self.assertTrue(self.config.wake.approve_by_voice)

    def test_the_others_say_on_next_open_and_leave_the_running_app_alone(self) -> None:
        stage = self.stage()
        for label, table in (("Meetings", "meetings"), ("Desktop", "desktop"), ("Agent", "agent"),
                             ("Standing agents", "standing"), ("Talk", "talk")):
            running = getattr(getattr(self.config, table), "enabled")
            stage.switch_buttons[label].click()
            settle()
            self.assertIs(getattr(getattr(self.config, table), "enabled"), running)
            self.assertEqual(stage.row_note(label), settings_switches.NEXT_OPEN, label)
            stage.switch_buttons[label].click()                                         # back to what is running
            settle()
            self.assertEqual(stage.row_note(label), "", label)
        stage.switch_buttons["Live meeting helper"].click()
        settle()
        self.assertEqual(stage.row_note("Live meeting helper"), settings_switches.NEXT_OPEN)
        again = config.load_config(self.root, environ={"LOCALAPPDATA": str(self.root / "l")})
        self.assertTrue(again.meetings.live)

    def test_a_later_start_agrees_with_every_switch(self) -> None:
        stage = self.stage()
        for label in stage.switch_buttons:
            stage.switch_buttons[label].click()
            settle()
        again = config.load_config(self.root, environ={"LOCALAPPDATA": str(self.root / "l")})
        for item in settings_switches.SWITCHES:
            self.assertIs(getattr(getattr(again, item.table), item.key), stage.switch_buttons[item.label].isChecked())


class EnvAndFailureTests(Case):
    def test_the_environment_decides_shown_greyed_and_never_written(self) -> None:
        os.environ["JARVIS_MEETINGS_ENABLED"] = "true"
        stage = self.stage()
        before = self.path.read_bytes()
        button = stage.switch_buttons["Meetings"]
        self.assertEqual(dict(stage.rows())["Meetings"], "On")                          # the file says off
        self.assertTrue(button.isChecked())
        self.assertFalse(button.isEnabled())
        self.assertEqual(button.accessibleDescription(), settings_switches.ENV_DECIDES)
        self.assertIn(settings_switches.ENV_DECIDES, stage.row_note("Meetings"))
        self.assertIn(settings_switches.ENV_DECIDES, self.notes(stage))
        QTest.keyClick(button, Qt.Key.Key_Space)
        button.click()
        settle()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue(stage.switch_buttons["Agent"].isEnabled())                       # the others still work

    def test_a_save_that_fails_changes_nothing_and_says_so(self) -> None:
        stage = self.stage()
        before = self.path.read_bytes()
        with mock.patch.object(config_edit.atomic, "replace", side_effect=PermissionError("busy")), \
                self.assertLogs("briefing_reader.config_edit", level="WARNING"):
            stage.switch_buttons["Talk"].click()
            settle()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(stage.switch_buttons["Talk"].isChecked())
        self.assertEqual(stage.row_note("Talk"), settings_switches.SAVE_FAILED)
        stage.switch_buttons["Talk"].click()                                             # the next try works, note gone
        settle()
        self.assertEqual(stage.row_note("Talk"), settings_switches.NEXT_OPEN)

    def test_no_config_file_means_no_switch_to_press(self) -> None:
        stage = self.stage()
        self.path.unlink()
        stage.refresh()
        settle()
        self.assertTrue(all(not button.isEnabled() for button in stage.switch_buttons.values()))
        self.assertFalse(self.path.exists())

    def test_nothing_is_shown_but_labels_and_words(self) -> None:
        stage = self.stage()
        for text in stage.shown_texts():
            self.assertNotIn("@", text)
            self.assertNotIn("token", text.lower())
        self.assertEqual(settings_view.settings_rows(None, GROUP), [])
        in_use = dict(settings_view.settings_rows(self.config, GROUP))
        self.assertEqual(in_use["Meetings"], "Off")


if __name__ == "__main__":
    unittest.main()
