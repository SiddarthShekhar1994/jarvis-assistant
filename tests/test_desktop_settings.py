"""Changing Windows settings by recipe (desktop.settings_recipes, settings_journal, settings_watch; plan "Jarvis changes
Windows settings", parts 1 and 2). Pure and offline: every OS call goes through tests.desktop_fakes.FakeSettings over a
temporary folder (the pretend Remote Desktop files live there), nothing reaches the real PC and the broadcast is only
counted. Covers the card (rows already at their target are shown, never changed), the journal's write-ahead order (the
"doing" line with the before-value is on disk before the fake's setter is called), a change that doesn't stick, an OS
error, a cancel, Undo (happy path, a value that moved since, forced, after a restart of the control), the .rdp edit (only
the two lines change; UTF-16 LE with BOM, UTF-8 and ANSI keep every other byte; a path rdp_files() does not list is
refused; Undo refuses a file changed since), the settings journal's isolation from desktop.journal, the logs (ids, kinds
and counts only), the local route's words and the "Windows switched animations off again" watch. Every name is invented.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from briefing_reader.desktop import backend as dbk
from briefing_reader.desktop import guard
from briefing_reader.desktop import journal as desktop_journal
from briefing_reader.desktop import settings_journal as sj
from briefing_reader.desktop import settings_recipes as sr
from briefing_reader.desktop import settings_watch as sw
from tests.desktop_fakes import FakeSettings

START = 1_700_000_000.0
DAY = 86_400.0
UTF16_TEXT = ("screen mode id:i:2\r\nfull address:s:office-pc\r\nconnection type:i:7\r\ndisable menu anims:i:1\r\n"
              "username:s:owner\r\n")
UTF16 = b"\xff\xfe" + UTF16_TEXT.encode("utf-16-le")
UTF8_TEXT = "screen mode id:i:2\nconnection type:i:2\nfull address:s:lab-pc\ndisable menu anims:i:1\n"
UTF8 = UTF8_TEXT.encode("utf-8")
OTHER_NAME = "Spare PC.rdp"
HOME_NAME = "Home PC.rdp"
SECRET_NAME = "Secret Office PC.rdp"


class SettingsCase(unittest.TestCase):
    """A control over a FakeSettings in a temporary folder, with a clock the test moves."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.journal_folder = self.base / "journal"
        self.fake = FakeSettings(self.base)
        self.now = START
        self.control = self.make()

    def make(self, **kwargs: object) -> sr.SettingsControl:
        return sr.SettingsControl(lambda: self.fake, self.journal_folder, clock=lambda: self.now, **kwargs)

    def run_all(self, **kwargs: object) -> tuple[sr.SettingsCard, sr.SettingsRun]:
        card = self.control.propose(sr.ANIMATIONS, "on")
        run = self.control.carry_out(card, {row.seq for row in card.changing()}, **kwargs)
        return card, run

    def records(self, run_id: str) -> list[sj.Record]:
        return sj.SettingsJournal(self.journal_folder, run_id).records()

    def outcomes(self, run: sr.SettingsRun) -> dict[str, str]:
        return {end.key: end.outcome for end in run.ends}

    def reset_settings(self) -> None:
        """The pretend PC as it was before any change (so the next card has rows to change again)."""
        self.fake.client, self.fake.minmax, self.fake.visual_fx = False, False, 2


# --------------------------------------------------------------------------
# The library and the words
# --------------------------------------------------------------------------

class RecipeTests(unittest.TestCase):
    def test_the_library(self) -> None:
        self.assertEqual(set(sr.RECIPES), {sr.ANIMATIONS})
        self.assertEqual(sr.ANIMATIONS, "animations")
        self.assertEqual(sr.RECIPE_VALUES, {"animations": ("on",)})
        recipe = sr.RECIPES[sr.ANIMATIONS]
        self.assertEqual((recipe.title, recipe.needs_admin), ("Turn animations back on", False))
        self.assertTrue(recipe.risk_words and recipe.phrases)
        for recipe in sr.RECIPES.values():
            with self.subTest(recipe=recipe.recipe_id):
                self.assertEqual(guard.setting_recipe_problem(recipe), "")
                for touch in recipe.touches:
                    self.assertIn(touch.kind, sr.TOUCH_KINDS)
                    if touch.kind == sr.HKCU:
                        self.assertTrue(touch.where.startswith("HKCU\\"))
        self.assertEqual(sr.RECIPES[sr.ANIMATIONS].touches[2].where,
                         "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\VisualEffects\\VisualFXSetting")

    def test_the_pure_shapes(self) -> None:
        row = sr.SettingRow(1, sr.KEY_CLIENT, "Animation effects", "off", "on", "Off", "On", "Undo sets it back to Off")
        self.assertTrue(row.changes)
        self.assertFalse(sr.SettingRow(1, sr.KEY_CLIENT, "x", "on", "on").changes)
        with_path = sr.SettingRow(4, sr.KEY_RDP, "Remote Desktop (x.rdp)", "7,1", "6,0", path="C:\\Users\\Owner\\x.rdp")
        for shown in (repr(row), repr(with_path)):
            self.assertNotIn("Owner", shown)
            self.assertNotIn("x.rdp", shown)
            self.assertNotIn("off", shown)
        end = sr.RowEnd(1, sr.KEY_CLIENT, sr.DONE, label="Animation effects")
        self.assertEqual(repr(end), "RowEnd(1, client_area_animation, done)")
        run = sr.SettingsRun("set-a", sr.ANIMATIONS, "on", (end, sr.RowEnd(2, sr.KEY_MINMAX, sr.FAILED, sr.DIDNT_STICK)))
        self.assertEqual({key: value for key, value in run.counts().items() if value}, {"done": 1, "failed": 1})
        self.assertEqual(run.undoable, (1,))
        self.assertEqual(set(run.counts()), set(sr.OUTCOMES))


class RouteWordsTests(unittest.TestCase):
    YES = ("turn animations back on", "Turn the animations back on", "turn animation effects on",
           "Turn on animation effects", "turn on the animations", "enable animations", "enable the animation effects",
           "put the animations back", "bring animations back on", "switch the animations back on",
           "Fix the animation effects", "fix animations", "Windows keeps disabling animation effects",
           "windows keeps turning off the animations", "Windows keeps switching off animation effects",
           "my animations are off", "my animations keep turning off", "my animations keep going off",
           "my animations are turning off", "Jarvis, please turn animations back on.", "please fix animations!",
           "  turn   animations\tback  on  ", "TURN ANIMATIONS BACK ON?")
    NO = ("turn the volume up", "open my animations folder", "turn animations back on and email Ana",
          "turn animations off", "disable animations", "what are animation effects", "animations",
          "turn the animations back on for the presentation", "fix the animation in my slides deck",
          "my animations folder is off", "windows keeps disabling the sound", "turn on the lights", "", "   ", None, 7)

    def test_the_owners_words_are_taken(self) -> None:
        for text in self.YES:
            with self.subTest(text=text):
                self.assertEqual(sr.settings_request(text), ("animations", "on"))

    def test_other_words_are_not(self) -> None:
        for text in self.NO:
            with self.subTest(text=text):
                self.assertIsNone(sr.settings_request(text))

    def test_what_it_asks_for_is_a_recipe_with_that_value(self) -> None:
        recipe_id, value = sr.settings_request("turn animations back on") or ("", "")
        self.assertIn(value, sr.RECIPE_VALUES[recipe_id])


# --------------------------------------------------------------------------
# The card
# --------------------------------------------------------------------------

class CardTests(SettingsCase):
    def test_three_rows_and_the_steps_when_no_rdp_file_is_found(self) -> None:
        card = self.control.propose(sr.ANIMATIONS, "on")
        self.assertEqual([(row.seq, row.key, row.before, row.after, row.changes) for row in card.rows],
                         [(1, "client_area_animation", "off", "on", True), (2, "minmax_animation", "off", "on", True),
                          (3, "visual_fx_preset", "2", "3", True)])
        self.assertEqual([row.label for row in card.rows], ["Animation effects",
                         "Animate windows when minimizing and maximizing", "Visual effects preset"])
        self.assertEqual([(row.before_words, row.after_words) for row in card.rows],
                         [("Off", "On"), ("Off", "On"), ("Best performance", "Custom")])
        self.assertEqual(card.rows[0].undo_words, "Undo sets it back to Off")
        self.assertEqual(len(card.changing()), 3)
        self.assertFalse(card.rdp_found)
        self.assertTrue(re.fullmatch(r"set-[0-9a-f]{12}", card.run_id))
        self.assertEqual(card.made_at, START)
        self.assertEqual(len(card.steps), 4)
        self.assertIn("Show Options", card.steps[0])
        self.assertIn("LAN (10 Mbps or higher)", card.steps[1])
        self.assertIn("Menu and window animation", card.steps[2])
        self.assertIn("Save", card.steps[3])
        self.assertEqual(sr.card_words(card), "3 changes to make. No Remote Desktop file was found here; the steps for "
                                              "the device you connect from are on the card.")
        self.assertEqual(self.fake.broadcasts, 0)
        self.assertFalse(any(call.startswith("set_") for call in self.fake.methods()))

    def test_a_row_already_at_its_target_is_kept_and_never_changed(self) -> None:
        self.fake.client, self.fake.minmax, self.fake.visual_fx = True, False, 3
        card = self.control.propose(sr.ANIMATIONS, "on")
        self.assertEqual([row.changes for row in card.rows], [False, True, False])
        self.assertEqual([row.before_words for row in card.rows], ["On", "Off", "Custom"])
        self.assertEqual(card.rows[0].undo_words, "")
        self.assertEqual(sr.card_words(card), "1 change to make; 2 already fine. No Remote Desktop file was found here;"
                                              " the steps for the device you connect from are on the card.")
        run = self.control.carry_out(card, {1, 2, 3})                          # ticked, but row 1 and 3 are fine
        self.assertEqual(self.outcomes(run), {"client_area_animation": "already", "minmax_animation": "done",
                                              "visual_fx_preset": "already"})
        self.assertEqual([call for call in self.fake.methods() if call.startswith("set_")], ["set_minmax_animation"])

    def test_everything_already_fine(self) -> None:
        self.fake.client, self.fake.minmax, self.fake.visual_fx = True, True, 3
        card = self.control.propose(sr.ANIMATIONS, "on")
        self.assertEqual(sr.card_words(card), "Nothing to change: everything is already fine.")
        run = self.control.carry_out(card, {1, 2, 3})
        self.assertEqual(sr.run_words(run), "Nothing needed changing: everything was already fine.")
        self.assertEqual(self.fake.broadcasts, 0)
        self.assertEqual(self.records(card.run_id), [])

    def test_the_visual_effects_preset_only_moves_from_best_performance(self) -> None:
        for value, words in ((0, "Let Windows choose"), (1, "Best appearance"), (3, "Custom"), (None, "Let Windows choose")):
            with self.subTest(preset=value):
                self.fake.visual_fx = value
                row = self.control.propose(sr.ANIMATIONS, "on").rows[2]
                self.assertFalse(row.changes)
                self.assertEqual((row.before_words, row.after_words), (words, words))
        self.fake.visual_fx = 2
        row = self.control.propose(sr.ANIMATIONS, "on").rows[2]
        self.assertEqual((row.before, row.after, row.changes), ("2", "3", True))

    def test_a_recipe_or_value_that_is_not_in_the_library_is_refused(self) -> None:
        for recipe_id, value in (("registry", "on"), ("animations", "off"), ("animations", ""), ("", "on"),
                                 ("animations", None), (None, "on")):
            with self.subTest(recipe=recipe_id, value=value), self.assertRaises(ValueError):
                self.control.propose(recipe_id, value)  # type: ignore[arg-type]
        self.assertEqual(self.fake.calls, [])

    def test_the_real_settings_can_not_be_made_in_a_test(self) -> None:
        control = sr.SettingsControl(sr.Win32Settings, self.journal_folder)
        with self.assertLogs("briefing_reader.desktop.settings_recipes", "WARNING") as logs:
            self.assertIsNone(control.backend())
            with self.assertRaises(sr.SettingsUnavailable):
                control.propose(sr.ANIMATIONS, "on")
        self.assertIn("RealBackendInTests", logs.output[0])
        run = control.carry_out(sr.SettingsCard("set-x", sr.ANIMATIONS, "on", (
            sr.SettingRow(1, sr.KEY_CLIENT, "Animation effects", "off", "on"),)), {1})
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "unavailable")])

    def test_a_current_value_that_cannot_be_read_makes_no_card(self) -> None:
        self.fake.errors["minmax_animation"] = OSError(0, "denied", None, 5)
        with self.assertLogs("briefing_reader.desktop.settings_recipes", "WARNING") as logs, \
                self.assertRaises(sr.SettingsUnavailable):
            self.control.propose(sr.ANIMATIONS, "on")
        self.assertNotIn("denied", " ".join(logs.output))
        self.assertIn("PermissionError 5", " ".join(logs.output))


# --------------------------------------------------------------------------
# Making the changes
# --------------------------------------------------------------------------

class CarryOutTests(SettingsCase):
    def test_all_three_rows_done_and_checked(self) -> None:
        card, run = self.run_all()
        self.assertEqual(self.outcomes(run), {"client_area_animation": "done", "minmax_animation": "done",
                                              "visual_fx_preset": "done"})
        self.assertEqual((self.fake.client, self.fake.minmax, self.fake.visual_fx), (True, True, 3))
        self.assertEqual(self.fake.broadcasts, 1)                              # one broadcast after the rows
        self.assertEqual(sr.run_words(run), "Animations are back on. 3 of 3 changed and checked.")
        self.assertEqual(sr.live_note(run), "settings animations change: done=3")
        self.assertEqual((run.run_id, run.recipe_id, run.value, run.kind), (card.run_id, "animations", "on", "change"))
        sets = [call for call in self.fake.methods() if call.startswith("set_") or call == "broadcast_change"]
        self.assertEqual(sets, ["set_client_area_animation", "set_minmax_animation", "set_visual_fx_setting",
                                "broadcast_change"])
        # each row was read back after its set
        calls = self.fake.methods()
        self.assertLess(calls.index("set_client_area_animation"), len(calls) - calls[::-1].index("client_area_animation"))
        states = [(record.seq, record.state, record.before, record.after) for record in self.records(card.run_id)]
        self.assertEqual(states, [(1, "doing", "off", "on"), (1, "done", "off", "on"), (2, "doing", "off", "on"),
                                  (2, "done", "off", "on"), (3, "doing", "2", "3"), (3, "done", "2", "3")])

    def test_write_ahead_the_before_value_is_saved_before_each_change(self) -> None:
        card = self.control.propose(sr.ANIMATIONS, "on")
        seen: list[tuple[str, list[tuple[int, str, str]]]] = []

        def hook(method: str, argument: object) -> None:
            if method.startswith("set_"):
                seen.append((method, [(r.seq, r.state, r.before) for r in self.records(card.run_id)]))

        self.fake.before_call = hook
        with mock.patch("os.fsync", wraps=os.fsync) as fsync:
            self.control.carry_out(card, {1, 2, 3})
        self.assertEqual([method for method, _lines in seen],
                         ["set_client_area_animation", "set_minmax_animation", "set_visual_fx_setting"])
        self.assertEqual(seen[0][1], [(1, "doing", "off")])
        self.assertEqual(seen[1][1][-1], (2, "doing", "off"))
        self.assertEqual(seen[1][1][:2], [(1, "doing", "off"), (1, "done", "off")])
        self.assertEqual(seen[2][1][-1], (3, "doing", "2"))
        self.assertGreaterEqual(fsync.call_count, 6)                          # every line flushed to disk

    def test_when_the_before_value_cannot_be_saved_nothing_is_done(self) -> None:
        blocker = self.base / "not-a-folder"
        blocker.write_text("x", encoding="utf-8")
        self.journal_folder = blocker                                         # its "settings" subfolder can't be made
        self.control = self.make()
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            card, run = self.run_all()
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "not_saved")] * 3)
        self.assertEqual([call for call in self.fake.methods() if call.startswith("set_")], [])
        self.assertEqual((self.fake.client, self.fake.minmax, self.fake.visual_fx), (False, False, 2))
        self.assertEqual(self.fake.broadcasts, 0)
        self.assertEqual(sr.run_words(run), "3 couldn't be changed: Animation effects (couldn't be saved to the journal "
                                            "first, so it was left alone), Animate windows when minimizing and "
                                            "maximizing (couldn't be saved to the journal first, so it was left alone), "
                                            "Visual effects preset (couldn't be saved to the journal first, so it was "
                                            "left alone). 0 of 3 changed and checked.")

    def test_a_change_that_does_not_stick(self) -> None:
        self.fake.stuck.add("set_client_area_animation")
        card, run = self.run_all()
        self.assertEqual(self.outcomes(run), {"client_area_animation": "failed", "minmax_animation": "done",
                                              "visual_fx_preset": "done"})
        self.assertEqual(run.ends[0].reason, sr.DIDNT_STICK)
        self.assertEqual(sr.run_words(run), "1 didn't stick: Animation effects. 2 of 3 changed and checked.")
        self.assertFalse(self.fake.client)
        failed = [r for r in self.records(card.run_id) if r.seq == 1]
        self.assertEqual([(r.state, r.reason_code) for r in failed], [("doing", ""), ("failed", "didnt_stick")])
        self.assertEqual(self.fake.broadcasts, 1)                              # the other two did change
        self.assertEqual(sr.live_note(run), "settings animations change: done=2 failed=1")

    def test_an_os_error_fails_that_row_and_the_others_go_on(self) -> None:
        self.fake.errors["set_minmax_animation"] = OSError(0, "denied", None, 5)
        card, run = self.run_all()
        self.assertEqual(self.outcomes(run), {"client_area_animation": "done", "minmax_animation": "failed",
                                              "visual_fx_preset": "done"})
        self.assertEqual(run.ends[1].reason, sr.OS_ERROR)
        self.assertEqual(sr.run_words(run), "1 couldn't be changed: Animate windows when minimizing and maximizing "
                                            "(Windows said no). 2 of 3 changed and checked.")
        failed = [r for r in self.records(card.run_id) if r.seq == 2]
        self.assertEqual([(r.state, r.reason_code) for r in failed], [("doing", ""), ("failed", "os_error")])

    def test_a_cancel_stops_before_the_next_row(self) -> None:
        cancel = threading.Event()
        card = self.control.propose(sr.ANIMATIONS, "on")
        self.fake.before_call = lambda method, argument: cancel.set() if method == "set_client_area_animation" else None
        run = self.control.carry_out(card, {1, 2, 3}, cancel)
        self.assertEqual([(end.outcome, end.reason) for end in run.ends],
                         [("done", ""), ("skipped", "cancelled"), ("skipped", "cancelled")])
        self.assertEqual(sr.run_words(run), "Stopped. 1 of 3 changed and checked. The rest were left as they were.")
        self.assertEqual((self.fake.client, self.fake.minmax, self.fake.visual_fx), (True, False, 2))
        self.assertEqual(self.fake.broadcasts, 1)

    def test_a_cancel_before_the_start_changes_nothing(self) -> None:
        cancel = threading.Event()
        cancel.set()
        card = self.control.propose(sr.ANIMATIONS, "on")
        run = self.control.carry_out(card, {1, 2, 3}, cancel)
        self.assertEqual(self.outcomes(run), {"client_area_animation": "skipped", "minmax_animation": "skipped",
                                              "visual_fx_preset": "skipped"})
        self.assertEqual(sr.run_words(run), "Stopped. 0 of 3 changed and checked. The rest were left as they were.")
        self.assertEqual(self.fake.broadcasts, 0)
        self.assertEqual([call for call in self.fake.methods() if call.startswith("set_")], [])

    def test_a_row_the_owner_did_not_tick_is_left_alone(self) -> None:
        card = self.control.propose(sr.ANIMATIONS, "on")
        run = self.control.carry_out(card, {1})
        self.assertEqual([(end.outcome, end.reason) for end in run.ends],
                         [("done", ""), ("skipped", "unticked"), ("skipped", "unticked")])
        self.assertEqual(sr.run_words(run), "Animations are back on. 1 of 1 changed and checked. "
                                            "2 rows you didn't tick were left alone.")
        self.assertEqual((self.fake.client, self.fake.minmax, self.fake.visual_fx), (True, False, 2))
        none = self.control.carry_out(card, ())
        self.assertEqual(sr.run_words(none), "Nothing was changed.")

    def test_a_card_for_a_recipe_the_library_does_not_have_changes_nothing(self) -> None:
        forged = sr.SettingsCard("set-forged", "registry", "on", (sr.SettingRow(1, sr.KEY_CLIENT, "Animation effects",
                                                                              "off", "on"),))
        with self.assertLogs("briefing_reader.desktop", "INFO"):
            run = self.control.carry_out(forged, {1})
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "refused")])
        self.assertEqual(self.fake.calls, [])

    def test_a_forged_row_key_is_refused_by_the_last_guard(self) -> None:
        forged = sr.SettingsCard("set-forged", sr.ANIMATIONS, "on", (sr.SettingRow(1, "registry_value", "x", "a", "b"),))
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            run = self.control.carry_out(forged, {1})
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "os_error")])
        self.assertEqual(self.fake.broadcasts, 0)

    def test_the_broadcast_failing_does_not_fail_the_rows(self) -> None:
        self.fake.errors["broadcast_change"] = OSError(0, "timeout", None, 1460)
        with self.assertLogs("briefing_reader.desktop", "INFO") as logs:
            _card, run = self.run_all()
        self.assertEqual(sr.run_words(run), "Animations are back on. 3 of 3 changed and checked.")
        self.assertIn("1460", " ".join(logs.output))
        self.assertNotIn("timeout", " ".join(logs.output))


# --------------------------------------------------------------------------
# Undo
# --------------------------------------------------------------------------

class UndoTests(SettingsCase):
    def test_undo_puts_everything_back(self) -> None:
        card, _run = self.run_all()
        self.fake.calls.clear()
        undone = self.control.undo(card.run_id)
        self.assertEqual(self.outcomes(undone), {"client_area_animation": "undone", "minmax_animation": "undone",
                                                 "visual_fx_preset": "undone"})
        self.assertEqual((self.fake.client, self.fake.minmax, self.fake.visual_fx), (False, False, 2))
        self.assertEqual(self.fake.broadcasts, 2)
        self.assertEqual(sr.run_words(undone), "Put back 3 of 3, checked.")
        self.assertEqual(undone.kind, "undo")
        self.assertEqual(sr.live_note(undone), "settings animations undo: undone=3")
        states = [(r.seq, r.state, r.undo) for r in self.records(card.run_id)]
        self.assertEqual(states[6:], [(1, "doing", True), (1, "undone", True), (2, "doing", True), (2, "undone", True),
                                      (3, "doing", True), (3, "undone", True)])
        again = self.control.undo(card.run_id)                                # nothing is left to put back
        self.assertEqual(again.ends, ())
        self.assertEqual(sr.run_words(again), "There was nothing to put back.")

    def test_a_value_that_moved_since_is_asked_about_then_forced(self) -> None:
        card, _run = self.run_all()
        self.fake.visual_fx = 1                                               # Windows (or the owner) changed it since
        self.fake.calls.clear()
        asked = self.control.undo(card.run_id)
        by_key = {end.key: end for end in asked.ends}
        self.assertEqual(by_key["visual_fx_preset"].outcome, "changed")
        self.assertEqual(by_key["visual_fx_preset"].now_words, "Now Best appearance, put back to Best performance?")
        self.assertEqual(by_key["client_area_animation"].outcome, "undone")
        self.assertEqual(self.fake.visual_fx, 1)                              # nothing was done to it
        self.assertNotIn(("set_visual_fx_setting", 2), self.fake.calls)
        self.assertEqual(sr.run_words(asked), "Put back 2 of 3, checked. Visual effects preset: Now Best appearance, put "
                                              "back to Best performance?")
        forced = self.control.undo(card.run_id, [3], force=True)
        self.assertEqual(self.outcomes(forced), {"visual_fx_preset": "undone"})
        self.assertEqual(self.fake.visual_fx, 2)

    def test_a_row_already_back_as_it_was_is_not_set_again(self) -> None:
        card, _run = self.run_all()
        self.fake.client = False                                              # Windows switched it off again
        self.fake.calls.clear()
        undone = self.control.undo(card.run_id, [1])
        self.assertEqual([(end.outcome, end.reason) for end in undone.ends], [("undone", "already_back")])
        self.assertNotIn("set_client_area_animation", self.fake.methods())

    def test_undo_works_after_a_restart(self) -> None:
        card, _run = self.run_all()
        fresh = self.make()                                                   # a new control: only the journal remains
        undone = fresh.undo(card.run_id)
        self.assertEqual(sr.run_words(undone), "Put back 3 of 3, checked.")
        self.assertEqual((self.fake.client, self.fake.minmax, self.fake.visual_fx), (False, False, 2))

    def test_only_the_rows_asked_for(self) -> None:
        card, _run = self.run_all()
        undone = self.control.undo(card.run_id, {2})
        self.assertEqual(self.outcomes(undone), {"minmax_animation": "undone"})
        self.assertEqual((self.fake.client, self.fake.minmax, self.fake.visual_fx), (True, False, 3))

    def test_only_rows_done_within_the_undo_days(self) -> None:
        card, _run = self.run_all()
        self.now += 6 * DAY
        self.assertEqual(len(self.control.undo(card.run_id, {1}).ends), 1)
        self.now += 2 * DAY                                                   # 8 days: past the 7 Undo is offered
        late = self.control.undo(card.run_id)
        self.assertEqual(late.ends, ())
        self.assertEqual((self.fake.minmax, self.fake.visual_fx), (True, 3))

    def test_a_row_that_failed_has_nothing_to_put_back(self) -> None:
        self.fake.stuck.add("set_client_area_animation")
        card, _run = self.run_all()
        undone = self.control.undo(card.run_id)
        self.assertEqual(set(self.outcomes(undone)), {"minmax_animation", "visual_fx_preset"})

    def test_an_undo_that_does_not_stick_can_be_tried_again(self) -> None:
        card, _run = self.run_all()
        self.fake.stuck.add("set_visual_fx_setting")
        first = self.control.undo(card.run_id, {3})
        self.assertEqual([(end.outcome, end.reason) for end in first.ends], [("failed", "didnt_stick")])
        self.assertEqual(self.records(card.run_id)[-1].state, "undo_refused")
        self.fake.stuck.clear()
        second = self.control.undo(card.run_id, {3})
        self.assertEqual(self.outcomes(second), {"visual_fx_preset": "undone"})
        self.assertEqual(self.fake.visual_fx, 2)

    def test_an_unknown_or_bad_run_id_has_nothing_to_put_back(self) -> None:
        for run_id in ("set-0123456789ab", "../x", "", "a b", None):
            with self.subTest(run_id=run_id):
                self.assertEqual(self.control.undo(run_id).ends, ())  # type: ignore[arg-type]
        self.assertEqual(self.fake.calls, [])

    def test_runs_and_the_last_run_for_activity(self) -> None:
        self.assertEqual(self.control.runs(), ())
        self.assertIsNone(self.control.last_run())
        card, _run = self.run_all()
        self.now += DAY
        self.reset_settings()
        second_card, _second = self.run_all()
        found = self.control.runs()
        self.assertEqual([run.run_id for run in found], [second_card.run_id, card.run_id])
        self.assertEqual(found[0].kind, "journal")
        self.assertEqual(found[0].undoable, (1, 2, 3))
        self.assertEqual(self.control.last_run().run_id, second_card.run_id)       # type: ignore[union-attr]
        self.control.undo(second_card.run_id)
        self.assertEqual(self.control.last_run().run_id, card.run_id)              # type: ignore[union-attr]
        self.now += 7 * DAY
        self.assertEqual([run.run_id for run in self.control.runs()], [second_card.run_id])    # the first is 8 days old
        self.assertEqual([run.run_id for run in self.control.runs(within_days=30)], [second_card.run_id, card.run_id])
        self.assertIsNone(self.make(undo_days=1).last_run())


# --------------------------------------------------------------------------
# The Remote Desktop file
# --------------------------------------------------------------------------

class RdpEditTests(unittest.TestCase):
    """The pure edit: only the two experience lines change."""

    def test_utf16_with_bom_and_crlf_keeps_every_other_byte(self) -> None:
        edited = sr.edit_rdp(UTF16)
        want = UTF16_TEXT.replace("connection type:i:7", "connection type:i:6").replace(
            "disable menu anims:i:1", "disable menu anims:i:0")
        self.assertEqual(edited, b"\xff\xfe" + want.encode("utf-16-le"))
        self.assertEqual(sr.rdp_state(UTF16), "7,1")
        self.assertEqual(sr.rdp_state(edited), "6,0")

    def test_utf8_with_lf_endings(self) -> None:
        edited = sr.edit_rdp(UTF8)
        self.assertEqual(edited, UTF8_TEXT.replace("connection type:i:2", "connection type:i:6").replace(
            "disable menu anims:i:1", "disable menu anims:i:0").encode("utf-8"))

    def test_utf8_with_a_bom_and_non_ascii_text_keeps_both(self) -> None:
        data = b"\xef\xbb\xbf" + "full address:s:caf\u00e9-pc\r\nconnection type:i:7\r\n".encode("utf-8")
        edited = sr.edit_rdp(data)
        self.assertTrue(edited.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(edited, b"\xef\xbb\xbf" + ("full address:s:caf\u00e9-pc\r\nconnection type:i:6\r\n"
                                                   "disable menu anims:i:0\r\n").encode("utf-8"))

    def test_ansi_bytes_survive_exactly(self) -> None:
        data = b"full address:s:caf\xe9-pc\r\nconnection type:i:1\r\ndisable menu anims:i:1\r\n"
        self.assertEqual(sr.edit_rdp(data), b"full address:s:caf\xe9-pc\r\nconnection type:i:6\r\n"
                                            b"disable menu anims:i:0\r\n")

    def test_missing_lines_are_appended_in_the_same_encoding_and_endings(self) -> None:
        text = "screen mode id:i:2\r\nfull address:s:office-pc"                   # no final line ending
        for codec, bom in (("utf-16-le", b"\xff\xfe"), ("utf-8", b""), ("utf-8", b"\xef\xbb\xbf")):
            with self.subTest(codec=codec, bom=bom):
                edited = sr.edit_rdp(bom + text.encode(codec))
                self.assertEqual(edited, bom + (text + "\r\nconnection type:i:6\r\ndisable menu anims:i:0\r\n").encode(codec))
                self.assertEqual(sr.rdp_state(edited), "6,0")
        lf_only = sr.edit_rdp(b"a:i:1\nb:i:2\n")
        self.assertEqual(lf_only, b"a:i:1\nb:i:2\nconnection type:i:6\ndisable menu anims:i:0\n")
        only_one = sr.edit_rdp(b"connection type:i:6\r\n")
        self.assertEqual(only_one, b"connection type:i:6\r\ndisable menu anims:i:0\r\n")
        self.assertEqual(sr.edit_rdp(b""), b"connection type:i:6\r\ndisable menu anims:i:0\r\n")

    def test_utf16_without_a_bom_is_read_and_kept_as_it_is(self) -> None:
        data = "connection type:i:7\r\n".encode("utf-16-le")
        self.assertEqual(sr.edit_rdp(data), "connection type:i:6\r\ndisable menu anims:i:0\r\n".encode("utf-16-le"))

    def test_a_file_already_as_wanted_is_unchanged_byte_for_byte(self) -> None:
        data = b"\xff\xfe" + "x:i:1\r\nconnection type:i:6\r\ndisable menu anims:i:0\r\n".encode("utf-16-le")
        self.assertEqual(sr.edit_rdp(data), data)
        self.assertEqual(sr.rdp_state(data), "6,0")

    def test_every_repeat_of_a_line_is_edited_and_other_lines_that_look_alike_are_not(self) -> None:
        data = (b"connection type:i:7\r\nxconnection type:i:7\r\nconnection type:s:7\r\nconnection type:i:2\r\n"
                b"disable menu anims:i:1\r\n")
        self.assertEqual(sr.edit_rdp(data), b"connection type:i:6\r\nxconnection type:i:7\r\nconnection type:s:7\r\n"
                                            b"connection type:i:6\r\ndisable menu anims:i:0\r\n")

    def test_bytes_that_are_not_text_are_refused(self) -> None:
        for data in (b"\xff\xfe" + b"a\x00b", b"\xff\xfe\x00\xd8"):                # an odd length; a lone surrogate
            with self.subTest(data=data), self.assertRaises(UnicodeError):
                sr.edit_rdp(data)

    def test_the_words(self) -> None:
        self.assertEqual(sr.rdp_words("7,1"), "Auto-detect, menu animation off")
        self.assertEqual(sr.rdp_words("6,0"), "LAN, menu animation on")
        self.assertEqual(sr.rdp_words("-,-"), "Not set, menu animation not set")
        self.assertEqual(sr.value_words(sr.KEY_RDP, "2,0"), "Low-speed broadband, menu animation on")
        self.assertEqual(sr.row_label(sr.KEY_RDP, "C:\\Users\\Owner\\Documents\\Home PC.rdp"),
                         "Remote Desktop (Home PC.rdp)")


class RdpControlTests(SettingsCase):
    def setUp(self) -> None:
        super().setUp()
        self.home = self.fake.add_rdp(HOME_NAME, UTF16)
        self.spare = self.fake.add_rdp(OTHER_NAME, UTF8)

    def test_the_card_has_a_row_per_file(self) -> None:
        card = self.control.propose(sr.ANIMATIONS, "on")
        self.assertEqual([(row.seq, row.key) for row in card.rows[3:]], [(4, "rdp_experience"), (5, "rdp_experience")])
        home, spare = card.rows[3], card.rows[4]
        self.assertEqual((home.label, home.before, home.after), ("Remote Desktop (Home PC.rdp)", "7,1", "6,0"))
        self.assertEqual((home.before_words, home.after_words), ("Auto-detect, menu animation off",
                                                                 "LAN, menu animation on"))
        self.assertEqual((spare.label, spare.before_words), ("Remote Desktop (Spare PC.rdp)",
                                                             "Low-speed broadband, menu animation off"))
        self.assertEqual(home.path, self.home)
        self.assertNotIn(HOME_NAME, repr(home))
        self.assertNotIn(self.home, repr(card))
        self.assertTrue(card.rdp_found)
        self.assertEqual(len(card.steps), 4)                                  # the steps stay: the owner may connect from elsewhere
        self.assertEqual(sr.card_words(card), "5 changes to make.")

    def test_at_most_three_files(self) -> None:
        self.fake.add_rdp("Third.rdp", UTF8)
        self.fake.add_rdp("Fourth.rdp", UTF8)
        card = self.control.propose(sr.ANIMATIONS, "on")
        self.assertEqual(len([row for row in card.rows if row.key == sr.KEY_RDP]), 3)

    def test_a_file_that_cannot_be_read_is_left_out_of_the_card(self) -> None:
        self.fake.add_rdp("Broken.rdp", b"\xff\xfe" + b"a\x00b")
        card = self.control.propose(sr.ANIMATIONS, "on")
        self.assertEqual([row.label for row in card.rows[3:]], ["Remote Desktop (Home PC.rdp)",
                                                                "Remote Desktop (Spare PC.rdp)"])

    def test_the_files_are_edited_and_the_old_bytes_kept(self) -> None:
        card, run = self.run_all()
        self.assertEqual(sr.run_words(run), "Animations are back on. 5 of 5 changed and checked.")
        self.assertEqual(Path(self.home).read_bytes(), sr.edit_rdp(UTF16))
        self.assertEqual(Path(self.spare).read_bytes(), sr.edit_rdp(UTF8))
        self.assertEqual(sr.rdp_state(Path(self.home).read_bytes()), "6,0")
        kept = self.journal_folder / "settings" / f"{card.run_id}-4.rdp.bak"
        self.assertEqual(kept.read_bytes(), UTF16)
        self.assertEqual((self.journal_folder / "settings" / f"{card.run_id}-5.rdp.bak").read_bytes(), UTF8)
        done = [r for r in self.records(card.run_id) if r.seq == 4 and r.state == "done"][0]
        self.assertEqual(done.sha256, hashlib.sha256(Path(self.home).read_bytes()).hexdigest())
        self.assertEqual(done.backup, kept.name)
        self.assertEqual(done.path, self.home)
        self.assertEqual(self.fake.broadcasts, 1)

    def test_the_old_bytes_are_kept_before_the_file_is_written(self) -> None:
        card = self.control.propose(sr.ANIMATIONS, "on")
        seen: list[tuple[bool, str]] = []

        def hook(method: str, argument: object) -> None:
            if method == "write_file" and argument == self.home:
                kept = self.journal_folder / "settings" / f"{card.run_id}-4.rdp.bak"
                last = self.records(card.run_id)[-1]
                seen.append((kept.exists() and kept.read_bytes() == UTF16, f"{last.seq}:{last.state}"))

        self.fake.before_call = hook
        self.control.carry_out(card, {4})
        self.assertEqual(seen, [(True, "4:doing")])

    def test_a_path_rdp_files_does_not_list_is_refused(self) -> None:
        outside = self.base / "elsewhere.rdp"
        outside.write_bytes(UTF8)
        for path in (str(outside), str(self.base / "Documents" / "Home PC.txt"), "C:\\Windows\\win.ini", "", None):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    self.fake.read_file(path)  # type: ignore[arg-type]
                with self.assertRaises(ValueError):
                    self.fake.write_file(path, b"x")  # type: ignore[arg-type]
        forged = sr.SettingsCard("set-forged", sr.ANIMATIONS, "on", (
            sr.SettingRow(1, sr.KEY_RDP, "Remote Desktop (elsewhere.rdp)", "2,1", "6,0", path=str(outside)),))
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            run = self.control.carry_out(forged, {1})
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "os_error")])
        self.assertEqual(outside.read_bytes(), UTF8)

    def test_a_file_that_changed_since_the_card_is_left_alone(self) -> None:
        card = self.control.propose(sr.ANIMATIONS, "on")
        Path(self.home).write_bytes(sr.edit_rdp(UTF16).replace("6".encode("utf-16-le"), "2".encode("utf-16-le"), 1))
        before = Path(self.home).read_bytes()
        run = self.control.carry_out(card, {4})
        self.assertEqual([(end.outcome, end.reason) for end in run.ends if end.seq == 4], [("failed", "changed")])
        self.assertEqual(Path(self.home).read_bytes(), before)

    def test_a_write_that_does_not_stick(self) -> None:
        self.fake.stuck.add("write_file")
        card, run = self.run_all()
        self.assertEqual([(end.outcome, end.reason) for end in run.ends[3:]], [("failed", "didnt_stick")] * 2)
        self.assertEqual(Path(self.home).read_bytes(), UTF16)
        self.assertEqual(sr.run_words(run), "2 didn't stick: Remote Desktop (Home PC.rdp), Remote Desktop (Spare PC.rdp). "
                                            "3 of 5 changed and checked.")

    def test_undo_puts_the_old_bytes_back_exactly(self) -> None:
        card, _run = self.run_all()
        undone = self.control.undo(card.run_id)
        self.assertEqual(sr.run_words(undone), "Put back 5 of 5, checked.")
        self.assertEqual(Path(self.home).read_bytes(), UTF16)
        self.assertEqual(Path(self.spare).read_bytes(), UTF8)

    def test_undo_refuses_a_file_changed_since_even_when_forced(self) -> None:
        card, _run = self.run_all()
        changed = Path(self.home).read_bytes() + "username:s:other\r\n".encode("utf-16-le")
        Path(self.home).write_bytes(changed)
        undone = self.control.undo(card.run_id, {4, 5})
        by_seq = {end.seq: end for end in undone.ends}
        self.assertEqual(by_seq[4].outcome, "changed")
        self.assertEqual(by_seq[4].now_words, "The file changed since, so I left it as it is.")
        self.assertEqual(by_seq[5].outcome, "undone")
        forced = self.control.undo(card.run_id, {4}, force=True)
        self.assertEqual(forced.ends[0].outcome, "changed")                    # the owner's own edits are never thrown away
        self.assertEqual(Path(self.home).read_bytes(), changed)
        self.assertEqual(Path(self.spare).read_bytes(), UTF8)
        self.assertEqual(sr.live_note(forced), "settings animations undo: changed=1")

    def test_undo_after_a_restart_and_when_the_kept_bytes_are_gone(self) -> None:
        card, _run = self.run_all()
        (self.journal_folder / "settings" / f"{card.run_id}-5.rdp.bak").unlink()
        undone = self.make().undo(card.run_id)
        by_seq = {end.seq: end for end in undone.ends}
        self.assertEqual((by_seq[4].outcome, by_seq[5].outcome, by_seq[5].reason), ("undone", "failed", "no_backup"))
        self.assertEqual(Path(self.home).read_bytes(), UTF16)
        self.assertEqual(Path(self.spare).read_bytes(), sr.edit_rdp(UTF8))

    def test_undo_when_the_file_is_gone(self) -> None:
        card, _run = self.run_all()
        Path(self.spare).unlink()
        undone = self.control.undo(card.run_id, {5})
        self.assertEqual([(end.outcome, end.reason) for end in undone.ends], [("failed", "gone")])

    def test_a_file_that_is_the_old_one_again_counts_as_back(self) -> None:
        card, _run = self.run_all()
        Path(self.home).write_bytes(UTF16)
        undone = self.control.undo(card.run_id, {4})
        self.assertEqual([(end.outcome, end.reason) for end in undone.ends], [("undone", "already_back")])


# --------------------------------------------------------------------------
# The journal, apart from desktop.journal's
# --------------------------------------------------------------------------

class JournalTests(SettingsCase):
    def test_the_file_journal_never_sees_a_settings_run(self) -> None:
        self.fake.add_rdp(HOME_NAME, UTF16)
        card, _run = self.run_all()
        self.assertEqual(desktop_journal.journal_files(self.journal_folder), [])
        self.assertEqual([path.name for path in sj.run_files(self.journal_folder)], [f"{card.run_id}.jsonl"])
        self.assertEqual(desktop_journal.purge(self.journal_folder, now=START + 400 * DAY), 0)
        self.assertTrue((self.journal_folder / "settings" / f"{card.run_id}.jsonl").exists())
        report = desktop_journal.recover(self.journal_folder, mock.Mock())
        self.assertEqual((report.runs, report.items), (0, 0))

    def test_the_folder_and_the_default_one(self) -> None:
        self.assertEqual(sj.settings_folder(self.journal_folder), self.journal_folder / "settings")
        with self.assertRaises(dbk.RealBackendInTests):
            sj.default_folder()                                               # refuses under the test guard
        with self.assertRaises(dbk.RealBackendInTests):
            desktop_journal.default_folder()

    def test_records_round_trip_and_a_torn_line_is_skipped(self) -> None:
        journal = sj.SettingsJournal(self.journal_folder, "set-abc", clock=lambda: START)
        written = journal.append(sj.Record(1, "animations", "client_area_animation", "doing", "off", "on",
                                           path="C:\\x\\a.rdp", backup="set-abc-1.rdp.bak"))
        self.assertEqual(written.at, START)
        with open(journal.path, "ab") as handle:
            handle.write(b'{"seq":1,"recipe":"animations","key":"cli')          # a line a crash tore
        journal.append(sj.Record(1, "animations", "client_area_animation", "done", "off", "on"))
        records, bad = journal.read()
        self.assertEqual((len(records), bad), (2, 1))
        self.assertEqual(records[0], written)
        item = journal.items()[1]
        self.assertEqual((item.state, item.done == records[1], item.doing == records[0]), ("done", True, True))
        self.assertNotIn("a.rdp", repr(records[0]))
        self.assertNotIn("off", repr(records[0]))
        for bad_value in (None, [], {"seq": 0}, {"seq": 1, "key": "k", "state": "bogus"},
                          {"seq": 1, "key": "k", "state": "done", "sha256": "xyz"},
                          {"seq": True, "key": "k", "state": "done"}, {"seq": 1, "key": "", "state": "done"}):
            self.assertIsNone(sj.Record.from_json(bad_value))
        with self.assertRaises(ValueError):
            sj.SettingsJournal(self.journal_folder, "../evil")

    def test_a_kept_file_is_only_ever_named_by_the_run_and_the_row(self) -> None:
        journal = sj.SettingsJournal(self.journal_folder, "set-abc")
        self.assertEqual(journal.backup_name(4), "set-abc-4.rdp.bak")
        for seq in (0, -1, 10000, True, "4"):
            with self.assertRaises(ValueError):
                journal.backup_name(seq)  # type: ignore[arg-type]
        self.assertEqual(journal.keep_bytes(4, b"abc"), "set-abc-4.rdp.bak")
        self.assertEqual(journal.read_kept(4), b"abc")
        self.assertIsNone(journal.read_kept(5))
        self.assertEqual([p.name for p in (self.journal_folder / "settings").iterdir()], ["set-abc-4.rdp.bak"])

    def test_purge_removes_old_runs_with_their_kept_bytes(self) -> None:
        self.fake.add_rdp(HOME_NAME, UTF16)
        old, _ = self.run_all()
        self.now += 40 * DAY
        self.reset_settings()
        Path(self.fake.rdp_files()[0]).write_bytes(UTF16)
        fresh, _ = self.run_all()
        stray = self.journal_folder / "settings" / "notes.txt"
        stray.write_text("x", encoding="utf-8")
        self.assertEqual(sj.purge(self.journal_folder, now=self.now), 1)
        folder = self.journal_folder / "settings"
        self.assertFalse((folder / f"{old.run_id}.jsonl").exists())
        self.assertFalse((folder / f"{old.run_id}-4.rdp.bak").exists())
        self.assertTrue((folder / f"{fresh.run_id}.jsonl").exists())
        self.assertTrue((folder / f"{fresh.run_id}-4.rdp.bak").exists())
        self.assertTrue(stray.exists())
        self.assertEqual(sj.purge(self.journal_folder, now=self.now + 20 * DAY), 0)
        self.assertEqual(sj.purge(self.journal_folder, now=self.now + 31 * DAY, days=30), 1)


# --------------------------------------------------------------------------
# What is logged
# --------------------------------------------------------------------------

class LogTests(SettingsCase):
    def test_logs_hold_ids_kinds_and_counts_only(self) -> None:
        self.fake.add_rdp(SECRET_NAME, UTF16)
        self.fake.errors["set_minmax_animation"] = OSError(0, "denied for the secret C:\\Private\\place", None, 5)
        self.fake.stuck.add("set_visual_fx_setting")
        with self.assertLogs("briefing_reader.desktop", logging.DEBUG) as logs:
            card = self.control.propose(sr.ANIMATIONS, "on")
            run = self.control.carry_out(card, {1, 2, 3, 4})
            self.control.undo(card.run_id)
            self.fake.visual_fx = 1
            self.control.undo(card.run_id, force=False)
            self.make(undo_days=1).runs()
        text = "\n".join(logs.output)
        self.assertIn("settings: recipe=animations rows=4 done=2 failed=2", text)
        self.assertIn("settings: recipe=animations proposed rows=4 changing=4", text)
        for private in ("Secret", "Private", "denied", str(self.base), self.base.name, ".rdp", "Best performance", "Custom",
                        "Auto-detect", "LAN", "Animation effects", "office-pc", SECRET_NAME):
            self.assertNotIn(private, text)
        for record in logs.records:
            self.assertTrue(record.getMessage().startswith(("settings:", "Settings journal")), record.getMessage())
        self.assertEqual(sr.run_words(run).count("Secret"), 0)                   # (words are the owner's; not for logs)

    def test_a_journal_failure_is_logged_by_type(self) -> None:
        blocker = self.base / "blocked"
        blocker.write_text("x", encoding="utf-8")
        journal = sj.SettingsJournal(blocker, "set-abc")
        with self.assertLogs("briefing_reader.desktop.settings_journal", "WARNING") as logs, \
                self.assertRaises(sj.JournalError):
            journal.append(sj.Record(1, "animations", "client_area_animation", "doing", "off", "on"))
        self.assertIn("not saved", logs.output[0])
        self.assertNotIn(str(blocker), logs.output[0])


# --------------------------------------------------------------------------
# "Windows switched animations off again"
# --------------------------------------------------------------------------

class WatchTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "desktop" / "flips.json"
        self.watch = sw.AnimationWatch(self.file)

    def test_a_flip_is_on_then_off_and_counted(self) -> None:
        self.assertFalse(self.watch.observe(False, START))                    # the first look only records
        self.assertFalse(self.watch.observe(True, START + 30))                # off -> on: not a flip
        self.assertFalse(self.watch.observe(True, START + 60))
        self.assertTrue(self.watch.observe(False, START + 90))                # on -> off: Windows switched it off
        self.assertFalse(self.watch.observe(False, START + 120))              # still off: said once
        self.assertEqual(self.watch.flips, 1)
        self.assertFalse(self.watch.observe(True, START + 150))
        self.assertTrue(self.watch.observe(False, START + 180))
        self.assertEqual(self.watch.flips, 2)

    def test_the_first_look_being_off_is_no_flip(self) -> None:
        self.assertFalse(self.watch.observe(False, START))
        self.assertEqual((self.watch.flips, self.watch.last_flip), (0, ""))
        self.assertFalse(self.file.exists())

    def test_jarvis_own_undo_is_not_a_flip(self) -> None:
        self.watch.observe(True, START)
        self.watch.expect(False, START + 10)                                  # Jarvis is about to switch it off
        self.assertFalse(self.watch.observe(False, START + 5))
        self.assertEqual(self.watch.flips, 0)
        self.assertFalse(self.watch.observe(True, START + 40))
        self.assertTrue(self.watch.observe(False, START + 70))                # later, on its own: a flip
        self.assertEqual(self.watch.flips, 1)

    def test_jarvis_own_change_is_the_new_state(self) -> None:
        self.watch.observe(False, START)
        self.watch.expect(True, START + 10)                                   # Jarvis switched it on
        self.assertFalse(self.watch.observe(True, START + 5))
        self.assertTrue(self.watch.observe(False, START + 60))                # Windows switched it off again
        self.assertEqual(self.watch.flips, 1)

    def test_an_expectation_does_not_outlive_its_seconds(self) -> None:
        self.watch.observe(False, START)
        self.watch.expect(True, START + 10)
        self.assertFalse(self.watch.observe(True, START + 5))
        self.assertTrue(self.watch.observe(False, START + 11))                # off at the first look after it ran out
        self.assertEqual(self.watch.flips, 1)
        self.watch.observe(True, START + 41)
        self.watch.expect(False, START + 50)
        self.assertFalse(self.watch.observe(False, START + 45))
        self.assertEqual(self.watch.flips, 1)

    def test_the_count_is_kept_as_counts_only_and_survives_a_restart(self) -> None:
        self.watch.observe(True, START)
        self.watch.observe(False, START + 30)
        saved = json.loads(self.file.read_text(encoding="ascii"))
        self.assertEqual(set(saved), {"flips", "last"})
        self.assertEqual(saved["flips"], 1)
        self.assertRegex(saved["last"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(self.file.read_text(encoding="ascii").count("\n"), 1)
        again = sw.AnimationWatch(self.file)
        self.assertEqual((again.flips, again.last_flip), (1, saved["last"]))
        again.observe(True, START + 60)
        again.observe(False, START + 90)
        self.assertEqual(sw.AnimationWatch(self.file).flips, 2)
        again.reset()
        self.assertEqual(sw.AnimationWatch(self.file).flips, 0)
        self.assertEqual([path.name for path in self.file.parent.iterdir()], ["flips.json"])

    def test_a_damaged_counts_file_starts_again_from_zero(self) -> None:
        self.file.parent.mkdir(parents=True)
        for text in ("", "not json", "[]", '{"flips":-4,"last":"2026-02-30"}', '{"flips":"7"}', '{"flips":true}'):
            with self.subTest(text=text):
                self.file.write_text(text, encoding="ascii")
                self.assertEqual(sw.AnimationWatch(self.file).flips, 0)
        self.file.write_text('{"flips":3,"last":"2026-02-03"}', encoding="ascii")
        loaded = sw.AnimationWatch(self.file)
        self.assertEqual((loaded.flips, loaded.last_flip), (3, "2026-02-03"))

    def test_the_apps_counts_path(self) -> None:
        self.assertEqual(sw.counts_path("D"), Path("D") / "desktop" / "animation_flips.json")

    def test_the_repr_has_no_path(self) -> None:
        self.assertEqual(repr(self.watch), "AnimationWatch(flips=0)")

    def test_settings_control_tells_the_watch_what_it_did_itself(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        fake = FakeSettings(tmp.name)
        clock = [START]
        control = sr.SettingsControl(lambda: fake, Path(tmp.name) / "journal", clock=lambda: clock[0], watch=self.watch)
        self.watch.observe(False, clock[0])
        card = control.propose(sr.ANIMATIONS, "on")
        control.carry_out(card, {1, 2, 3})
        self.assertFalse(self.watch.observe(True, clock[0] + 30))
        control.undo(card.run_id)                                             # Jarvis switches it off again itself
        self.assertFalse(self.watch.observe(False, clock[0] + 30))
        self.assertEqual(self.watch.flips, 0)
        self.assertEqual(sr.EXPECT_S, 10.0)
        self.watch.observe(True, clock[0] + 60)
        self.assertTrue(self.watch.observe(False, clock[0] + 90))
        self.assertEqual(self.watch.flips, 1)

    def test_a_watch_that_fails_does_not_fail_the_change(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        fake = FakeSettings(tmp.name)
        broken = mock.Mock()
        broken.expect.side_effect = RuntimeError("boom")
        control = sr.SettingsControl(lambda: fake, Path(tmp.name) / "journal", watch=broken)
        card = control.propose(sr.ANIMATIONS, "on")
        with self.assertLogs("briefing_reader.desktop.settings_recipes", "INFO") as logs:
            run = control.carry_out(card, {1, 2, 3})
        self.assertEqual(sr.run_words(run), "Animations are back on. 3 of 3 changed and checked.")
        self.assertIn("RuntimeError", " ".join(logs.output))
        self.assertNotIn("boom", " ".join(logs.output))


if __name__ == "__main__":
    unittest.main()
