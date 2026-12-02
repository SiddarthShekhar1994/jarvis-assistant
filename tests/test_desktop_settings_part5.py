"""Part 5 of "Jarvis changes Windows settings": startup apps, clearing the temp files and the brightness
(desktop.settings_recipes' three new recipes, desktop.settings_startup / settings_temp / settings_display, and the guard,
paths, recycle and journal pieces they stand on). Pure and offline: every OS call goes through tests.desktop_fakes.FakeSettings
(a pretend startup list, pretend monitors, pretend temp files on a pretend disk with a pretend Recycle Bin) over a temporary
folder; nothing reaches the real PC. Covers the owner's words (and the near-misses that must not match), the cards, the
write-ahead journal, the flag bytes and their exact Undo, the all-users entries that are shown and never written, the temp
scan's skips and caps, the Recycle Bin's one narrow exception, the brightness read-back tolerance, and that no log line carries
an app's name, a path or a monitor. Every name is invented.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from briefing_reader.desktop import backend as dbk
from briefing_reader.desktop import fileops as fo
from briefing_reader.desktop import guard, paths, recycle
from briefing_reader.desktop import settings_display, settings_guided, settings_startup, settings_temp
from briefing_reader.desktop import settings_journal as sj
from briefing_reader.desktop import settings_recipes as sr
from tests.desktop_fakes import OWNER, TEMP_ROOT, FakeSettings

START = 1_700_000_000.0
DAY = 86_400.0
OFF_THEN = settings_startup.off_flag(START - 1000)


class Part5Case(unittest.TestCase):
    """A control over a FakeSettings in a temporary folder, with a clock the test moves (the pretend Recycle Bin and the
    pretend files' ages read the same clock)."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.journal_folder = self.base / "journal"
        self.now = START
        self.fake = FakeSettings(self.base)
        self.fake.clock = lambda: self.now
        self.control = sr.SettingsControl(lambda: self.fake, self.journal_folder, clock=lambda: self.now)

    def everything(self, card: sr.SettingsCard) -> set[int]:
        return {row.seq for row in card.changing()}

    def records(self, run_id: str) -> list[sj.Record]:
        return sj.SettingsJournal(self.journal_folder, run_id).records()

    def change(self, recipe_id: str, value: str, **kwargs: object) -> tuple[sr.SettingsCard, sr.SettingsRun]:
        card = self.control.propose(recipe_id, value)
        return card, self.control.carry_out(card, self.everything(card), **kwargs)


# --------------------------------------------------------------------------
# The owner's words
# --------------------------------------------------------------------------

class RouteTests(unittest.TestCase):
    def test_the_startup_list(self) -> None:
        for words in ("show my startup apps", "Show me the startup programs", "list my startup apps",
                      "what starts with windows", "what apps start with windows", "Jarvis, please show my startup apps.",
                      "what starts up with windows?"):
            with self.subTest(words=words):
                self.assertEqual(sr.settings_request(words), (sr.STARTUP_APPS, "list"))

    def test_one_app_turned_off_at_startup_carries_the_owners_name(self) -> None:
        for words, name in (("turn off Steam at startup", "Steam"), ("Turn off Spare Sync when Windows starts", "Spare Sync"),
                            ("stop Spotify from starting with Windows", "Spotify"),
                            ("please stop Pretend App from launching when windows starts up", "Pretend App"),
                            ("don't start Pretend App with windows", "Pretend App"),
                            ("do not let Pretend App run at windows startup", "Pretend App")):
            with self.subTest(words=words):
                self.assertEqual(sr.settings_request(words), (sr.STARTUP_APPS, "off:" + name))
                self.assertEqual(sr.recipe_problem(sr.STARTUP_APPS, "off:" + name), "")

    def test_near_misses_are_not_the_startup_recipe(self) -> None:
        for words in ("turn off steam", "turn off it at startup", "turn off everything at startup", "turn off all apps at startup",
                      "stop them from starting with windows", "turn off at startup", "show my apps", "what starts the car",
                      "turn on steam at startup", "remove steam at startup", "show startup", "turn off " + "x" * 80 + " at startup"):
            with self.subTest(words=words):
                found = sr.settings_request(words)
                self.assertTrue(found is None or found[0] != sr.STARTUP_APPS, found)

    def test_an_off_limits_name_at_startup_is_the_off_limits_answer(self) -> None:
        found = sr.settings_request("turn off windows defender at startup")
        assert found is not None
        self.assertEqual(found[0], settings_guided.OFF_LIMITS)

    def test_the_temp_files(self) -> None:
        for words in ("clear temp files", "Clean up my temp files", "clear out the temporary files", "delete my temp files",
                      "please clear the temp files.", "free up space from temp files",
                      "free up some disk space by clearing the temp files"):
            with self.subTest(words=words):
                self.assertEqual(sr.settings_request(words), (sr.CLEAR_TEMP, "clear"))

    def test_near_misses_are_not_the_temp_recipe(self) -> None:
        for words in ("delete my files", "delete everything", "clear my downloads", "clear the cache", "clear temp",
                      "clear the windows temp folder", "delete all temporary internet files and cookies", "empty the recycle bin"):
            with self.subTest(words=words):
                found = sr.settings_request(words)
                self.assertTrue(found is None or found[0] != sr.CLEAR_TEMP, found)

    def test_the_brightness(self) -> None:
        for words, value in (("brightness up", "up"), ("turn the brightness down", "down"), ("Turn up the brightness", "up"),
                             ("make the screen brighter", "up"), ("make the display dimmer", "down"),
                             ("set brightness to 70", "70"), ("set the screen brightness to 40%", "40"),
                             ("change brightness to 100 percent", "100"), ("please put the brightness at 10.", "10")):
            with self.subTest(words=words):
                self.assertEqual(sr.settings_request(words), (sr.BRIGHTNESS, value))
                self.assertEqual(sr.recipe_problem(sr.BRIGHTNESS, value), "")

    def test_near_misses_are_not_the_brightness_recipe(self) -> None:
        for words in ("set brightness to 75", "set brightness to 0", "set brightness to 101", "set brightness to 1000",
                      "brightness", "turn the brightness", "turn off the brightness", "make it brighter", "dim the lights"):
            with self.subTest(words=words):
                found = sr.settings_request(words)
                self.assertTrue(found is None or found[0] != sr.BRIGHTNESS, found)

    def test_a_plan_can_carry_only_the_tables_values_but_the_local_route_names_an_app(self) -> None:
        self.assertEqual(sr.RECIPE_VALUES[sr.STARTUP_APPS], ("list",))
        for value in ("list", "off:Pretend App", "off:a"):
            self.assertEqual(sr.recipe_problem(sr.STARTUP_APPS, value), "")
        for value in ("off:", "off:" + "x" * 61, "off: padded", "off:padded ", "off:bad\nname", "off:\x00", "OFF:x", "off", "on",
                      "", "all", "off:\u200bx"):
            with self.subTest(value=value):
                self.assertNotEqual(sr.recipe_problem(sr.STARTUP_APPS, value), "")
        for recipe_id, value in ((sr.CLEAR_TEMP, "off:x"), (sr.BRIGHTNESS, "off:x"), (sr.BRIGHTNESS, "75"), (sr.BRIGHTNESS, "0"),
                                 (sr.CLEAR_TEMP, "all"), (sr.CLEAR_TEMP, ""), (sr.DARK_MODE, "off:x")):
            with self.subTest(recipe=recipe_id, value=value):
                self.assertNotEqual(sr.recipe_problem(recipe_id, value), "")

    def test_every_phrase_a_recipe_lists_is_read_as_that_recipe(self) -> None:
        for recipe_id in (sr.STARTUP_APPS, sr.CLEAR_TEMP, sr.BRIGHTNESS):
            phrases = sr.RECIPES[recipe_id].phrases
            self.assertTrue(phrases)
            for phrase in phrases:
                with self.subTest(recipe=recipe_id, phrase=phrase):
                    found = sr.settings_request(phrase)
                    assert found is not None
                    self.assertEqual(found[0], recipe_id)

    def test_the_words(self) -> None:
        self.assertEqual(sr.recipe_title(sr.STARTUP_APPS, "list"), "Startup apps")
        self.assertEqual(sr.recipe_title(sr.STARTUP_APPS, "off:Pretend App"), "Turn off at startup")   # never the name
        self.assertEqual(sr.recipe_title(sr.CLEAR_TEMP, "clear"), "Clear temp files")
        self.assertEqual(sr.recipe_title(sr.BRIGHTNESS, "up"), "Brightness up")
        self.assertEqual(sr.recipe_title(sr.BRIGHTNESS, "70"), "Brightness 70%")
        self.assertEqual(sr.temp_words("214:1395864371:0"), "214 files, 1.3 GB, older than a week")
        self.assertEqual(sr.temp_words("1:1:0"), "1 file, 1 byte, older than a week")
        self.assertEqual(sr.temp_words("3:2048:0"), "3 files, 2 KB, older than a week")
        self.assertEqual(sr.temp_words("2:300000000:1"), "2 files, 286 MB, older than a week")
        self.assertEqual(sr.temp_words("bin"), "In the Recycle Bin")
        for text in ("", "x", "1:2", "1:2:3", "a:b:c", "-1:2:0", "1:2:0:4"):
            self.assertEqual(sr.temp_words(text), "Unknown")
        self.assertEqual(sr.value_words(sr.KEY_BRIGHTNESS, "70"), "70%")
        self.assertEqual(sr.value_words(sr.KEY_BRIGHTNESS, "none"), "No answer")
        self.assertEqual(sr.row_label(sr.KEY_BRIGHTNESS, "2"), "Monitor 2")
        self.assertEqual(sr.row_label(sr.KEY_STARTUP, "folder|Pretend Notes.lnk"), "Pretend Notes")
        self.assertEqual(sr.row_label(sr.KEY_STARTUP, "run|Pretend App"), "Pretend App")


# --------------------------------------------------------------------------
# Startup apps
# --------------------------------------------------------------------------

class StartupBase(Part5Case):
    def setUp(self) -> None:
        super().setUp()
        self.fake.add_startup("run", "Alpha Sync")                                              # no flag: on
        self.fake.add_startup("run", "Beta Helper", OFF_THEN)
        self.fake.add_startup("folder", "Gamma Notes.lnk", settings_startup.on_flag())
        self.fake.add_startup("machine", "Delta Service")

    def flag_of(self, origin: str, name: str) -> bytes | None:
        return next(entry.flag for entry in self.fake.startup if (entry.origin, entry.name) == (origin, name))

    def sets(self) -> list[str]:
        return [method for method in self.fake.methods() if method.startswith("set_")]


class StartupCardTests(StartupBase):
    def test_the_list_shows_every_entry_unticked_the_all_users_one_last_and_locked(self) -> None:
        card = self.control.propose(sr.STARTUP_APPS, "list")
        self.assertEqual([row.label for row in card.rows], ["Alpha Sync", "Gamma Notes", "Beta Helper", "Delta Service"])
        self.assertTrue(card.untick)
        self.assertEqual(card.info, "")
        self.assertEqual([row.path for row in card.rows],
                         ["run|Alpha Sync", "folder|Gamma Notes.lnk", "run|Beta Helper", "machine|Delta Service"])
        self.assertEqual([(row.before, row.after, row.changes) for row in card.rows],
                         [("on", "off", True), ("on", "off", True), ("off", "on", True), ("on", "on", False)])
        locked = card.rows[3]
        self.assertEqual(locked.problem, sr.STARTUP_LOCKED_WORDS)
        self.assertEqual(sr.STARTUP_LOCKED_WORDS, "Needs admin: not offered")
        self.assertEqual(len(card.changing()), 3)
        self.assertEqual(self.sets(), [])

    def test_a_name_picks_its_row_ticked_even_with_a_loose_match(self) -> None:
        for asked in ("alpha sync", "ALPHA SYNC", "Alpha  Sync", "alpha", "sync"):
            with self.subTest(asked=asked):
                card = self.control.propose(sr.STARTUP_APPS, "off:" + asked)
                self.assertEqual([row.path for row in card.rows], ["run|Alpha Sync"])
                self.assertFalse(card.untick)
                self.assertEqual((card.rows[0].before, card.rows[0].after), ("on", "off"))
        shortcut = self.control.propose(sr.STARTUP_APPS, "off:gamma notes")        # the shortcut's own ending is not part of it
        self.assertEqual([row.path for row in shortcut.rows], ["folder|Gamma Notes.lnk"])

    def test_part_of_a_word_is_not_a_match(self) -> None:
        for asked in ("alp", "ync", "elp", "gamma notes.exe.exe", "zeta"):
            with self.subTest(asked=asked):
                card = self.control.propose(sr.STARTUP_APPS, "off:" + asked)
                self.assertEqual((card.rows, card.changing()), ((), ()))
                self.assertIn(asked, card.info)                                  # on the card only (the owner's own words)

    def test_two_matches_start_unticked(self) -> None:
        self.fake.add_startup("run", "Alpha Tools")
        card = self.control.propose(sr.STARTUP_APPS, "off:alpha")
        self.assertEqual([row.label for row in card.rows], ["Alpha Sync", "Alpha Tools"])
        self.assertTrue(card.untick)

    def test_an_app_already_off_has_nothing_to_change(self) -> None:
        card = self.control.propose(sr.STARTUP_APPS, "off:beta helper")
        self.assertEqual([(row.before, row.after, row.changes) for row in card.rows], [("off", "off", False)])
        self.assertEqual(card.changing(), ())

    def test_an_all_users_app_is_shown_but_never_offered(self) -> None:
        card = self.control.propose(sr.STARTUP_APPS, "off:delta service")
        self.assertEqual([(row.problem, row.changes) for row in card.rows], [(sr.STARTUP_LOCKED_WORDS, False)])
        self.assertEqual(card.info, "")

    def test_a_flag_in_a_form_nobody_knows_is_shown_and_left_alone(self) -> None:
        self.fake.add_startup("run", "Odd App", b"\x09" + bytes(11))
        card = self.control.propose(sr.STARTUP_APPS, "off:odd app")
        self.assertEqual([(row.problem, row.changes) for row in card.rows], [(sr.STARTUP_UNKNOWN_WORDS, False)])

    def test_only_eight_rows_show_and_the_card_says_so(self) -> None:
        for number in range(10):
            self.fake.add_startup("run", f"Filler {number:02d}")
        card = self.control.propose(sr.STARTUP_APPS, "list")
        self.assertEqual(len(card.rows), 8)
        self.assertEqual(card.extra, "Showing 8 of 14. Name one and I'll turn it off.")
        self.assertNotIn("Delta Service", [row.label for row in card.rows])          # the locked one goes last, so it is cut first
        self.assertEqual([row.seq for row in card.rows], list(range(1, 9)))

    def test_an_empty_list_is_said_in_words(self) -> None:
        self.fake.startup.clear()
        card = self.control.propose(sr.STARTUP_APPS, "list")
        self.assertEqual((card.rows, card.info), ((), "Nothing is set to start with Windows for you."))


class StartupChangeTests(StartupBase):
    def test_the_flag_flips_and_is_read_back_and_nothing_else_moves(self) -> None:
        card, run = self.change(sr.STARTUP_APPS, "off:alpha sync")
        self.assertEqual([(end.outcome, end.key) for end in run.ends], [("done", sr.KEY_STARTUP)])
        self.assertEqual(self.flag_of("run", "Alpha Sync"), settings_startup.off_flag(START))
        self.assertEqual(len(self.flag_of("run", "Alpha Sync") or b""), 12)
        self.assertEqual(settings_startup.flag_state(self.flag_of("run", "Alpha Sync")), "off")
        self.assertEqual(self.flag_of("run", "Beta Helper"), OFF_THEN)                        # the others are as they were
        self.assertEqual(self.flag_of("folder", "Gamma Notes.lnk"), settings_startup.on_flag())
        self.assertIsNone(next(entry.flag for entry in self.fake.startup if entry.origin == "machine"))
        self.assertEqual([(entry.origin, entry.name) for entry in self.fake.startup],
                         [("run", "Alpha Sync"), ("run", "Beta Helper"), ("folder", "Gamma Notes.lnk"),
                          ("machine", "Delta Service")])                                       # the entries themselves stay
        self.assertEqual([call for call in self.fake.calls if call[0] == "set_startup_flag"],
                         [("set_startup_flag", ("run", "Alpha Sync"))])
        self.assertEqual(self.fake.broadcasts, 0)                                              # nothing for Windows to be told

    def test_the_list_flips_only_what_is_ticked_both_ways(self) -> None:
        card = self.control.propose(sr.STARTUP_APPS, "list")
        run = self.control.carry_out(card, {2, 3})                                             # Gamma off, Beta on
        self.assertEqual([end.outcome for end in run.ends], ["skipped", "done", "done", "already"])
        self.assertEqual(settings_startup.flag_state(self.flag_of("folder", "Gamma Notes.lnk")), "off")
        self.assertEqual(self.flag_of("folder", "Gamma Notes.lnk"), settings_startup.off_flag(START))
        self.assertEqual(self.flag_of("run", "Beta Helper"), settings_startup.on_flag())
        self.assertIsNone(self.flag_of("run", "Alpha Sync"))

    def test_write_ahead_the_old_and_new_bytes_are_on_disk_before_the_flag_is_written(self) -> None:
        seen: list[list[tuple[int, str, str, str]]] = []
        card = self.control.propose(sr.STARTUP_APPS, "off:gamma notes")

        def hook(method: str, _argument: object) -> None:
            if method == "set_startup_flag":
                seen.append([(r.seq, r.state, r.before, r.after) for r in self.records(card.run_id)])

        self.fake.before_call = hook
        self.control.carry_out(card, {1})
        old, new = settings_startup.on_flag().hex(), settings_startup.off_flag(START).hex()
        self.assertEqual(seen, [[(1, "doing", old, new)]])
        self.assertEqual([(r.state, r.before, r.after, r.path) for r in self.records(card.run_id)],
                         [("doing", old, new, "folder|Gamma Notes.lnk"), ("done", old, new, "folder|Gamma Notes.lnk")])

    def test_an_entry_with_no_flag_is_journalled_as_none(self) -> None:
        card, _run = self.change(sr.STARTUP_APPS, "off:alpha sync")
        self.assertEqual({r.before for r in self.records(card.run_id)}, {"none"})

    def test_undo_writes_the_exact_old_bytes_or_deletes_the_flag_it_made(self) -> None:
        card = self.control.propose(sr.STARTUP_APPS, "list")
        self.control.carry_out(card, {1, 2, 3})
        self.assertNotEqual(self.flag_of("run", "Alpha Sync"), None)
        run = self.control.undo(card.run_id)
        self.assertEqual({end.outcome for end in run.ends}, {"undone"})
        self.assertIsNone(self.flag_of("run", "Alpha Sync"))                                   # it had none: the one made is gone
        self.assertEqual(self.flag_of("folder", "Gamma Notes.lnk"), settings_startup.on_flag())
        self.assertEqual(self.flag_of("run", "Beta Helper"), OFF_THEN)                         # byte for byte, time and all
        self.assertEqual(self.records(card.run_id)[-1].state, "undone")

    def test_undo_after_a_restart_of_the_control(self) -> None:
        card, _run = self.change(sr.STARTUP_APPS, "off:alpha sync")
        again = sr.SettingsControl(lambda: self.fake, self.journal_folder, clock=lambda: self.now)
        self.assertEqual([end.outcome for end in again.undo(card.run_id).ends], ["undone"])
        self.assertIsNone(self.flag_of("run", "Alpha Sync"))

    def test_a_flag_changed_since_is_asked_about_and_forced_only_on_request(self) -> None:
        card, _run = self.change(sr.STARTUP_APPS, "off:alpha sync")
        elsewhere = settings_startup.off_flag(START + 500)                                     # the owner switched it again
        self.fake.startup[0] = settings_startup.StartupEntry("run", "Alpha Sync", elsewhere)
        before = len(self.sets())
        run = self.control.undo(card.run_id)
        self.assertEqual([(end.outcome, end.now_words) for end in run.ends],
                         [("changed", "Now Off, put back to On?")])
        self.assertEqual((self.flag_of("run", "Alpha Sync"), len(self.sets())), (elsewhere, before))
        forced = self.control.undo(card.run_id, force=True)
        self.assertEqual([end.outcome for end in forced.ends], ["undone"])
        self.assertIsNone(self.flag_of("run", "Alpha Sync"))

    def test_a_flag_already_back_is_not_written_again(self) -> None:
        card, _run = self.change(sr.STARTUP_APPS, "off:alpha sync")
        self.fake.startup[0] = settings_startup.StartupEntry("run", "Alpha Sync", None)         # the owner put it back
        before = len(self.sets())
        run = self.control.undo(card.run_id)
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("undone", "already_back")])
        self.assertEqual(len(self.sets()), before)

    def test_an_entry_gone_since_the_change_is_not_put_back(self) -> None:
        card, _run = self.change(sr.STARTUP_APPS, "off:alpha sync")
        del self.fake.startup[0]
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            run = self.control.undo(card.run_id)
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "gone")])

    def test_an_entry_gone_since_the_card_is_not_changed(self) -> None:
        card = self.control.propose(sr.STARTUP_APPS, "off:alpha sync")
        del self.fake.startup[0]
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            run = self.control.carry_out(card, {1})
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "gone")])
        self.assertEqual(self.sets(), [])

    def test_a_flag_that_moved_since_the_card_is_left_alone(self) -> None:
        card = self.control.propose(sr.STARTUP_APPS, "off:alpha sync")
        self.fake.startup[0] = settings_startup.StartupEntry("run", "Alpha Sync", OFF_THEN)    # the owner got there first
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            run = self.control.carry_out(card, {1})
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "changed")])
        self.assertEqual(self.flag_of("run", "Alpha Sync"), OFF_THEN)
        self.assertEqual(self.sets(), [])

    def test_a_flag_that_does_not_stick_says_so(self) -> None:
        card = self.control.propose(sr.STARTUP_APPS, "off:alpha sync")
        self.fake.stuck.add("set_startup_flag")
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            run = self.control.carry_out(card, {1})
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "didnt_stick")])
        self.assertEqual(self.records(card.run_id)[-1].state, "failed")

    def test_an_os_error_fails_that_row(self) -> None:
        card = self.control.propose(sr.STARTUP_APPS, "off:alpha sync")
        self.fake.errors["set_startup_flag"] = PermissionError(5, "denied")
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            run = self.control.carry_out(card, {1})
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "os_error")])

    def test_when_the_journal_cannot_be_saved_nothing_is_written(self) -> None:
        blocker = self.base / "not-a-folder"
        blocker.write_text("x", encoding="utf-8")
        control = sr.SettingsControl(lambda: self.fake, blocker, clock=lambda: self.now)
        card = control.propose(sr.STARTUP_APPS, "off:alpha sync")
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            run = control.carry_out(card, {1})
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "not_saved")])
        self.assertEqual(self.sets(), [])

    def test_an_all_users_entry_is_never_written(self) -> None:
        card = self.control.propose(sr.STARTUP_APPS, "list")
        run = self.control.carry_out(card, {1, 2, 3, 4})
        self.assertEqual(run.ends[3].outcome, "already")                                       # not a row that changes
        self.assertNotIn(("set_startup_flag", ("machine", "Delta Service")), self.fake.calls)
        forged = replace(card.rows[3], problem="", after="off")                                # a card made up to change it
        card = replace(card, rows=(forged,))
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            run = self.control.carry_out(card, {forged.seq})
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "refused")])
        self.assertNotIn(("set_startup_flag", ("machine", "Delta Service")), self.fake.calls)
        for origin in ("machine", "HKLM", "", "Run", "run/..", None):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                self.fake.set_startup_flag(origin, "Delta Service", settings_startup.off_flag(START))   # type: ignore[arg-type]

    def test_a_forged_state_word_is_refused_before_the_seam(self) -> None:
        card = self.control.propose(sr.STARTUP_APPS, "off:alpha sync")
        forged = replace(card.rows[0], after="maybe")
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            run = self.control.carry_out(replace(card, rows=(forged,)), {1})
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "refused")])
        self.assertEqual(self.sets(), [])

    def test_no_log_line_has_an_apps_name(self) -> None:
        with self.assertLogs(level="DEBUG") as logged:
            card = self.control.propose(sr.STARTUP_APPS, "list")
            self.control.carry_out(card, {1, 2, 3})
            self.control.undo(card.run_id)
            self.control.propose(sr.STARTUP_APPS, "off:zeta quasar")
            self.fake.stuck.add("set_startup_flag")
            self.control.carry_out(self.control.propose(sr.STARTUP_APPS, "off:alpha sync"), {1})
        text = "\n".join(logged.output)
        for word in ("Alpha", "Beta", "Gamma", "Delta", "Sync", "Helper", "Notes", "Service", "zeta", "quasar", ".lnk"):
            self.assertNotIn(word.casefold(), text.casefold())


# --------------------------------------------------------------------------
# Clear temp files
# --------------------------------------------------------------------------

class TempBase(Part5Case):
    def setUp(self) -> None:
        super().setUp()
        self.a = self.fake.add_temp("a.tmp", size=10, age_days=10)
        self.b = self.fake.add_temp("sub\\b.tmp", size=20, age_days=12)
        self.c = self.fake.add_temp("sub\\deep\\c.tmp", size=30, age_days=30)
        self.new = self.fake.add_temp("new.tmp", size=5, age_days=1)

    def exists(self, path: str) -> bool:
        assert self.fake.disk is not None
        return bool(self.fake.disk.exists(path))


class TempCardTests(TempBase):
    def test_one_row_says_how_many_files_and_how_much(self) -> None:
        card = self.control.propose(sr.CLEAR_TEMP, "clear")
        self.assertEqual(len(card.rows), 1)
        row = card.rows[0]
        self.assertEqual((row.key, row.before, row.after), (sr.KEY_TEMP, "3:60:0", "bin"))
        self.assertEqual((row.before_words, row.after_words), ("3 files, 60 bytes, older than a week", "In the Recycle Bin"))
        self.assertEqual(card.extra, "")
        self.assertEqual(len(card.changing()), 1)
        self.assertEqual([m for m in self.fake.methods() if m != "temp_scan"], [])               # looking only
        self.assertTrue(all(self.exists(path) for path in (self.a, self.b, self.c, self.new)))

    def test_nothing_old_is_nothing_to_change(self) -> None:
        for path in (self.a, self.b, self.c):
            os.utime(self.fake.disk.real(path), (self.now, self.now))
        card = self.control.propose(sr.CLEAR_TEMP, "clear")
        self.assertEqual((card.rows[0].before, card.changing()), ("0:0:0", ()))

    def test_a_week_is_the_line(self) -> None:
        fresh = self.fake.add_temp("edge-new.tmp", size=1, age_days=6.9)
        older = self.fake.add_temp("edge-old.tmp", size=1, age_days=7.1)
        scan = self.fake.temp_scan(self.now)
        listed = {file.path for file in scan.files}
        self.assertIn(older, listed)
        self.assertNotIn(fresh, listed)

    def test_the_scan_is_oldest_first(self) -> None:
        self.assertEqual([file.path for file in self.fake.temp_scan(self.now).files], [self.c, self.b, self.a])

    def test_a_scan_that_hit_a_cap_says_it_is_the_first_batch(self) -> None:
        with mock.patch.object(settings_temp, "MAX_FILES", 2):
            card = self.control.propose(sr.CLEAR_TEMP, "clear")
        self.assertEqual(card.rows[0].before, "2:50:1")
        self.assertEqual(card.extra, "That's the first 2 files. Ask again for more.")


class TempChangeTests(TempBase):
    def test_the_old_files_go_to_the_recycle_bin_and_the_new_one_stays(self) -> None:
        card, run = self.change(sr.CLEAR_TEMP, "clear")
        self.assertEqual([(end.outcome, end.note) for end in run.ends], [("done", "")])
        self.assertFalse(any(self.exists(path) for path in (self.a, self.b, self.c)))
        self.assertTrue(self.exists(self.new))
        assert self.fake.bin is not None
        self.assertEqual(sorted(self.fake.bin.recycled), sorted([self.a, self.b, self.c]))
        self.assertEqual(self.fake.bin.nuked, [])                                              # never a permanent delete
        self.assertEqual([(r.state, r.after) for r in self.records(card.run_id)], [("doing", "bin"), ("done", "3:0:60")])
        self.assertEqual(sj.SettingsJournal(self.journal_folder, card.run_id).read_list(1),
                         [(self.c, 30), (self.b, 20), (self.a, 10)])

    def test_never_more_than_the_card_showed(self) -> None:
        card = self.control.propose(sr.CLEAR_TEMP, "clear")
        late = self.fake.add_temp("late.tmp", size=10, age_days=9)                            # old enough, but after the card
        self.control.carry_out(card, {1})
        self.assertTrue(self.exists(late))
        self.assertFalse(self.exists(self.a))
        bigger = self.fake.add_temp("bigger.tmp", size=10_000, age_days=11)                   # older than a, but not shown
        card = self.control.propose(sr.CLEAR_TEMP, "clear")
        self.assertEqual(card.rows[0].before, "2:10010:0")                                      # late and bigger are left

    def test_the_write_ahead_list_is_on_disk_before_the_first_file_moves(self) -> None:
        card = self.control.propose(sr.CLEAR_TEMP, "clear")
        seen: list[tuple[list[tuple[str, int]] | None, list[str]]] = []

        def hook(method: str, _argument: object) -> None:
            if method == "recycle_temp_file" and not seen:
                seen.append((sj.SettingsJournal(self.journal_folder, card.run_id).read_list(1),
                             [r.state for r in self.records(card.run_id)]))

        self.fake.before_call = hook
        self.control.carry_out(card, {1})
        self.assertEqual(seen, [([(self.c, 30), (self.b, 20), (self.a, 10)], ["doing"])])

    def test_a_file_in_use_stays_and_is_counted(self) -> None:
        self.fake.in_use.add(self.b)
        card, run = self.change(sr.CLEAR_TEMP, "clear")
        self.assertEqual([(end.outcome, end.note) for end in run.ends], [("done", "1 was in use and stayed.")])
        self.assertTrue(self.exists(self.b))
        self.assertEqual(sj.SettingsJournal(self.journal_folder, card.run_id).read_list(1), [(self.c, 30), (self.a, 10)])
        self.assertEqual(self.records(card.run_id)[-1].after, "2:1:40")

    def test_every_file_in_use_is_a_failed_row_with_nothing_done(self) -> None:
        self.fake.in_use.update({self.a, self.b, self.c})
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            card, run = self.change(sr.CLEAR_TEMP, "clear")
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", sr.IN_USE)])
        self.assertTrue(all(self.exists(path) for path in (self.a, self.b, self.c)))
        self.assertEqual(self.records(card.run_id)[-1].state, "failed")

    def test_a_recycle_bin_that_is_off_stops_at_once(self) -> None:
        assert self.fake.bin is not None
        self.fake.bin.states["C:\\"] = recycle.BinState(False, 10 * 1024 ** 3, 0, 0)
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            card, run = self.change(sr.CLEAR_TEMP, "clear")
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", sr.BIN_REFUSED)])
        self.assertEqual(self.fake.methods().count("recycle_temp_file"), 1)                    # not tried again and again
        self.assertTrue(all(self.exists(path) for path in (self.a, self.b, self.c)))

    def test_the_time_limit_stops_the_rest_and_says_so(self) -> None:
        def slow(method: str, _argument: object) -> None:
            if method == "recycle_temp_file":
                time.sleep(0.05)

        self.fake.before_call = slow
        with mock.patch.object(sr, "TEMP_RUN_SECONDS", 0.02):
            _card, run = self.change(sr.CLEAR_TEMP, "clear")
        self.assertEqual(run.ends[0].outcome, "done")
        self.assertIn("It stopped at the time limit", run.ends[0].note)
        self.assertIn("were not tried", run.ends[0].note)
        self.assertEqual(self.fake.methods().count("recycle_temp_file"), 1)

    def test_a_first_batch_says_so_when_done(self) -> None:
        with mock.patch.object(settings_temp, "MAX_FILES", 2):
            _card, run = self.change(sr.CLEAR_TEMP, "clear")
        self.assertEqual(run.ends[0].note, "That was the first batch; ask again for more.")
        self.assertTrue(self.exists(self.a))                                                   # the 3rd file waits for the next ask

    def test_when_nothing_old_is_left_by_the_click_nothing_moves(self) -> None:
        card = self.control.propose(sr.CLEAR_TEMP, "clear")
        for path in (self.a, self.b, self.c):
            os.utime(self.fake.disk.real(path), (self.now, self.now))
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            run = self.control.carry_out(card, {1})
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "changed")])
        self.assertEqual(self.fake.methods().count("recycle_temp_file"), 0)

    def test_a_forged_row_text_is_refused(self) -> None:
        card = self.control.propose(sr.CLEAR_TEMP, "clear")
        forged = replace(card.rows[0], before="three:files:x")
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            run = self.control.carry_out(replace(card, rows=(forged,)), {1})
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "refused")])
        self.assertEqual(self.fake.methods().count("recycle_temp_file"), 0)

    def test_the_journal_not_saved_means_no_file_moves(self) -> None:
        blocker = self.base / "not-a-folder"
        blocker.write_text("x", encoding="utf-8")
        control = sr.SettingsControl(lambda: self.fake, blocker, clock=lambda: self.now)
        card = control.propose(sr.CLEAR_TEMP, "clear")
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            run = control.carry_out(card, {1})
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "not_saved")])
        self.assertEqual(self.fake.methods().count("recycle_temp_file"), 0)
        self.assertTrue(all(self.exists(path) for path in (self.a, self.b, self.c)))


class TempUndoTests(TempBase):
    def done(self) -> sr.SettingsCard:
        card, _run = self.change(sr.CLEAR_TEMP, "clear")
        return card

    def test_undo_puts_every_file_back_from_the_bin(self) -> None:
        card = self.done()
        self.now += 120
        run = self.control.undo(card.run_id)
        self.assertEqual([(end.outcome, end.note) for end in run.ends],
                         [("undone", "Put back 3 of 3 from the Recycle Bin.")])
        self.assertTrue(all(self.exists(path) for path in (self.a, self.b, self.c)))
        assert self.fake.bin is not None
        self.assertEqual(self.fake.bin.binned, [])
        self.assertEqual(self.records(card.run_id)[-1].state, "undone")

    def test_a_file_that_is_there_now_is_never_overwritten(self) -> None:
        card = self.done()
        assert self.fake.disk is not None
        self.fake.disk.make_file(self.a, b"the owner's newer file")
        run = self.control.undo(card.run_id)
        self.assertEqual([(end.outcome, end.note) for end in run.ends],
                         [("undone", "Put back 2 of 3 from the Recycle Bin. 1 already had a file there.")])
        self.assertEqual(Path(self.fake.disk.real(self.a)).read_bytes(), b"the owner's newer file")

    def test_a_bin_the_owner_emptied_leaves_nothing_to_put_back(self) -> None:
        card = self.done()
        assert self.fake.bin is not None
        self.fake.bin.clear_bin()
        run = self.control.undo(card.run_id)
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("undone", "already_back")])
        self.assertIn("3 were no longer in the Recycle Bin", run.ends[0].note)
        self.assertFalse(any(self.exists(path) for path in (self.a, self.b, self.c)))

    def test_a_partial_undo_stays_open_for_another_try(self) -> None:
        card = self.done()
        assert self.fake.bin is not None
        self.fake.bin.restore_fails = True
        first = self.control.undo(card.run_id)
        self.assertEqual([(end.outcome, end.reason) for end in first.ends], [("failed", "os_error")])
        self.assertIn("The rest stays in the Recycle Bin.", first.ends[0].note)
        self.assertEqual(self.records(card.run_id)[-1].state, "undo_refused")
        self.fake.bin.restore_fails = False
        second = self.control.undo(card.run_id)
        self.assertEqual([end.outcome for end in second.ends], ["undone"])
        self.assertTrue(all(self.exists(path) for path in (self.a, self.b, self.c)))

    def test_only_the_files_that_moved_are_asked_for(self) -> None:
        self.fake.in_use.add(self.b)
        card = self.done()
        run = self.control.undo(card.run_id)
        self.assertEqual(run.ends[0].note, "Put back 2 of 2 from the Recycle Bin.")
        self.assertTrue(self.exists(self.b))

    def test_without_the_kept_list_nothing_is_guessed(self) -> None:
        card = self.done()
        (self.journal_folder / sj.SETTINGS_SUBFOLDER / f"{card.run_id}-1{sj.LIST_SUFFIX}").unlink()
        run = self.control.undo(card.run_id)
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "no_backup")])
        self.assertEqual(self.fake.methods().count("restore_temp_file"), 0)

    def test_an_undo_past_the_days_is_not_offered(self) -> None:
        card = self.done()
        self.now += 8 * DAY
        self.assertEqual(self.control.undo(card.run_id).ends, ())

    def test_a_file_of_the_same_name_in_the_bin_from_another_time_is_not_taken(self) -> None:
        card = self.done()
        assert self.fake.bin is not None
        for item in self.fake.bin.binned:                                                        # binned long before this run
            item.entry = replace(item.entry, deleted_at=START - 3600)
        run = self.control.undo(card.run_id)
        self.assertEqual([end.reason for end in run.ends], ["already_back"])                    # nothing binned in that window
        self.assertIn("3 were no longer in the Recycle Bin", run.ends[0].note)
        self.assertEqual(len(self.fake.bin.binned), 3)                                           # and none of them was taken out

    def test_no_log_line_has_a_path_or_a_name(self) -> None:
        with self.assertLogs(level="DEBUG") as logged:
            card = self.done()
            self.control.undo(card.run_id)
            self.fake.in_use.add(self.new)
        text = "\n".join(logged.output).casefold()
        for word in ("a.tmp", "b.tmp", "c.tmp", "new.tmp", "sub", "deep", "appdata", "owner", TEMP_ROOT.casefold(), "\\"):
            self.assertNotIn(word, text)


class TempScanSkipTests(Part5Case):
    """What the scan leaves alone: links, placeholders, hidden system files, secret names, code folders, depth."""

    def scan_paths(self) -> list[str]:
        return [file.path for file in self.fake.temp_scan(self.now).files]

    def test_a_junction_is_not_followed(self) -> None:
        assert self.fake.disk is not None
        outside = OWNER + "\\Elsewhere"
        self.fake.disk.make_dir(outside)
        self.fake.disk.make_file(outside + "\\old.tmp")
        os.utime(self.fake.disk.real(outside + "\\old.tmp"), (self.now - 20 * DAY,) * 2)
        self.fake.disk.junction(TEMP_ROOT + "\\Linked", outside)
        self.assertEqual(self.scan_paths(), [])

    def test_a_cloud_placeholder_and_a_hidden_system_file_are_left(self) -> None:
        assert self.fake.disk is not None
        cloud = self.fake.add_temp("cloud.tmp", age_days=20)
        hidden = self.fake.add_temp("hidden.tmp", age_days=20)
        plain = self.fake.add_temp("plain.tmp", age_days=20)
        self.fake.disk.set_attributes(cloud, dbk.FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS)
        self.fake.disk.set_attributes(hidden, dbk.FILE_ATTRIBUTE_HIDDEN | dbk.FILE_ATTRIBUTE_SYSTEM)
        self.assertEqual(self.scan_paths(), [plain])

    def test_secret_names_and_code_folders_are_left(self) -> None:
        for name in (".env", "id_rsa"):
            self.assertTrue(guard.secret_file(name), name)                                       # (so the case is a real one)
        self.fake.add_temp(".env", age_days=20)
        self.fake.add_temp("id_rsa", age_days=20)
        self.fake.add_temp(".git\\old.tmp", age_days=20)
        self.fake.add_temp("node_modules\\old.tmp", age_days=20)
        kept = self.fake.add_temp("fine.tmp", age_days=20)
        self.assertEqual(self.scan_paths(), [kept])

    def test_three_folders_deep_and_no_deeper(self) -> None:
        three = self.fake.add_temp("a\\b\\c\\ok.tmp", age_days=20)
        self.fake.add_temp("a\\b\\c\\d\\too-deep.tmp", age_days=20)
        self.assertEqual(self.scan_paths(), [three])

    def test_a_folder_is_never_listed_as_a_file(self) -> None:
        assert self.fake.disk is not None
        self.fake.disk.make_dir(TEMP_ROOT + "\\empty-old-folder")
        os.utime(self.fake.disk.real(TEMP_ROOT + "\\empty-old-folder"), (self.now - 20 * DAY,) * 2)
        self.assertEqual(self.scan_paths(), [])

    def test_the_entry_cap_stops_the_scan_and_says_so(self) -> None:
        for number in range(6):
            self.fake.add_temp(f"f{number}.tmp", age_days=20)
        with mock.patch.object(settings_temp, "MAX_ENTRIES", 3):
            scan = self.fake.temp_scan(self.now)
        self.assertTrue(scan.capped)
        self.assertLessEqual(scan.count, 3)

    def test_a_scan_that_runs_out_of_time_says_so(self) -> None:
        self.fake.add_temp("a.tmp", age_days=20)
        assert self.fake.cleaner is not None
        ticks = iter([0.0, 100.0, 200.0, 300.0])
        cleaner = settings_temp.TempCleaner(self.fake.disk, self.fake.bin, TEMP_ROOT, OWNER, clock=lambda: next(ticks))
        self.assertTrue(cleaner.scan(self.now).capped)

    def test_repr_hides_the_owners_paths(self) -> None:
        self.fake.add_temp("secretish name.tmp", age_days=20)
        scan = self.fake.temp_scan(self.now)
        self.assertNotIn("secretish", repr(scan) + repr(scan.files[0]) + repr(self.fake.cleaner))
        self.assertEqual(repr(scan.files[0]), "TempFile(size=10)")


class TempCleanerRefusalTests(Part5Case):
    """The cleaner touches only a plain file strictly inside the user's own Temp folder with no link on the way."""

    def refused(self, path: str) -> None:
        assert self.fake.cleaner is not None
        with self.assertRaises(fo.RecycleUnavailable):
            self.fake.cleaner.recycle(path)

    def test_nothing_outside_the_temp_folder(self) -> None:
        assert self.fake.disk is not None
        for folder in ("AppData\\Local\\Other", "AppData\\Roaming", "Documents", "AppData\\Local\\TempX"):
            self.fake.disk.make_file(f"{OWNER}\\{folder}\\x.tmp")
            with self.subTest(folder=folder):
                self.refused(f"{OWNER}\\{folder}\\x.tmp")
        self.refused(TEMP_ROOT)                                                                  # the folder itself
        self.refused(TEMP_ROOT + "\\")
        self.refused(TEMP_ROOT + "\\..\\Other\\x.tmp")
        self.refused(TEMP_ROOT + "\\a\\..\\..\\Other\\x.tmp")
        self.refused("C:\\Windows\\Temp\\x.tmp")
        self.refused("C:\\Users\\Someone Else\\AppData\\Local\\Temp\\x.tmp")
        self.refused("x.tmp")
        self.refused("")
        self.refused(TEMP_ROOT + "\\x.tmp:stream")

    def test_a_path_through_a_link_is_refused(self) -> None:
        assert self.fake.disk is not None
        target = OWNER + "\\Elsewhere"
        self.fake.disk.make_dir(target)
        self.fake.disk.make_file(target + "\\x.tmp")
        self.fake.disk.junction(TEMP_ROOT + "\\Linked", target)
        self.refused(TEMP_ROOT + "\\Linked\\x.tmp")
        self.assertEqual(self.fake.bin.recycled if self.fake.bin else [], [])

    def test_a_secret_name_and_a_code_folder_are_refused(self) -> None:
        self.fake.add_temp(".env")
        self.fake.add_temp(".git\\x.tmp")
        self.refused(TEMP_ROOT + "\\.env")
        self.refused(TEMP_ROOT + "\\.git\\x.tmp")

    def test_a_cleaner_is_made_only_for_the_users_own_temp(self) -> None:
        assert self.fake.disk is not None and self.fake.bin is not None
        for root in ("C:\\Windows\\Temp", OWNER + "\\AppData\\Local", OWNER + "\\AppData\\Local\\Temp\\sub", OWNER, "", "C:\\"):
            with self.subTest(root=root), self.assertRaises(ValueError):
                settings_temp.TempCleaner(self.fake.disk, self.fake.bin, root, OWNER)
        with self.assertRaises(ValueError):
            settings_temp.TempCleaner(self.fake.disk, self.fake.bin, TEMP_ROOT, "C:\\Users\\Someone Else")

    def test_the_temp_folder_is_resolved_then_checked(self) -> None:
        assert self.fake.disk is not None
        self.assertEqual(settings_temp.resolve_user_temp(self.fake.disk, TEMP_ROOT, OWNER), (TEMP_ROOT, OWNER))
        self.assertEqual(settings_temp.resolve_user_temp(self.fake.disk, TEMP_ROOT + "\\", OWNER + "\\"), (TEMP_ROOT, OWNER))
        for temp, profile in (("C:\\Windows\\Temp", OWNER), (OWNER + "\\AppData\\Local", OWNER), (None, OWNER), (TEMP_ROOT, None),
                              ("", OWNER), (TEMP_ROOT, ""), ("relative\\Temp", OWNER), (OWNER + "\\Missing\\Temp", OWNER),
                              (7, OWNER), ("\\\\server\\share\\Temp", OWNER)):
            with self.subTest(temp=temp, profile=profile), self.assertRaises(ValueError):
                settings_temp.resolve_user_temp(self.fake.disk, temp, profile)


# --------------------------------------------------------------------------
# The guard, the paths and the Recycle Bin: the one narrow exception
# --------------------------------------------------------------------------

class TempExceptionTests(unittest.TestCase):
    def test_user_temp_problem(self) -> None:
        self.assertEqual(guard.user_temp_problem(TEMP_ROOT, OWNER), "")
        self.assertEqual(guard.user_temp_problem(TEMP_ROOT.lower(), OWNER.upper()), "")
        self.assertEqual(guard.user_temp_problem(TEMP_ROOT + "\\", OWNER + "\\"), "")
        self.assertEqual(guard.user_temp_problem(TEMP_ROOT.replace("\\", "/"), OWNER), "")
        for root, profile in (("C:\\Windows\\Temp", OWNER), (OWNER + "\\AppData\\Local", OWNER), (OWNER, OWNER),
                              (OWNER + "\\AppData\\Local\\Temp\\x", OWNER), (OWNER + "\\AppData\\LocalLow\\Temp", OWNER),
                              (OWNER + "\\AppData\\Roaming\\Temp", OWNER), (TEMP_ROOT, "C:\\Users\\Someone Else"),
                              (TEMP_ROOT, "C:\\"), (TEMP_ROOT, "C:"), (TEMP_ROOT, ""), ("", OWNER), (None, OWNER),
                              (TEMP_ROOT, None), (7, 8), ("\\\\server\\share\\AppData\\Local\\Temp", "\\\\server\\share"),
                              ("relative\\AppData\\Local\\Temp", "relative"), ("C:\\\\Users\\Owner\\AppData\\Local\\Temp", OWNER),
                              (TEMP_ROOT, "1:\\Users\\Owner")):
            with self.subTest(root=root, profile=profile):
                self.assertNotEqual(guard.user_temp_problem(root, profile), "")

    def test_under_user_temp(self) -> None:
        for path in (TEMP_ROOT + "\\a.tmp", TEMP_ROOT + "\\a\\b\\c.tmp", TEMP_ROOT.upper() + "\\A.TMP",
                     TEMP_ROOT.replace("\\", "/") + "/a.tmp", TEMP_ROOT + "\\a b\\c d.tmp"):
            with self.subTest(path=path):
                self.assertTrue(guard.under_user_temp(path, TEMP_ROOT))
        for path in (TEMP_ROOT, TEMP_ROOT + "\\", TEMP_ROOT + "X\\a.tmp", TEMP_ROOT + "\\..\\a.tmp", TEMP_ROOT + "\\.\\a.tmp",
                     TEMP_ROOT + "\\a\\..\\b.tmp", TEMP_ROOT + "\\\\a.tmp", TEMP_ROOT + "\\a.tmp:s", TEMP_ROOT + "\\a.tmp.",
                     TEMP_ROOT + "\\a.tmp ", TEMP_ROOT + "\\a \\b.tmp", OWNER + "\\AppData\\Local\\a.tmp",
                     OWNER + "\\AppData\\Roaming\\a.tmp", "C:\\Windows\\Temp\\a.tmp", "", None, 7, "a.tmp"):
            with self.subTest(path=path):
                self.assertFalse(guard.under_user_temp(path, TEMP_ROOT))
        self.assertFalse(guard.under_user_temp(TEMP_ROOT + "\\a.tmp", ""))
        self.assertFalse(guard.under_user_temp(TEMP_ROOT + "\\a.tmp", None))

    def test_the_paths_check_judges_below_the_temp_folder_only(self) -> None:
        self.assertEqual(paths.components_problem(TEMP_ROOT + "\\a\\b.tmp", TEMP_ROOT), "")
        self.assertEqual(paths.components_problem(TEMP_ROOT.lower() + "\\a\\b.tmp", TEMP_ROOT), "")
        self.assertNotEqual(paths.components_problem(TEMP_ROOT + "\\a\\b.tmp"), "")                  # AppData is never a place
        for path in (OWNER + "\\AppData\\Local\\Other\\a.tmp", OWNER + "\\AppData\\Roaming\\a.tmp", TEMP_ROOT,
                     OWNER + "\\AppData\\Local\\TempX\\a.tmp", "C:\\Windows\\Temp\\a.tmp"):
            with self.subTest(path=path):
                self.assertNotEqual(paths.components_problem(path, TEMP_ROOT), "")
        for path in (TEMP_ROOT + "\\.git\\a", TEMP_ROOT + "\\.env", TEMP_ROOT + "\\node_modules\\a.tmp", TEMP_ROOT + "\\id_rsa"):
            with self.subTest(path=path):
                self.assertNotEqual(paths.components_problem(path, TEMP_ROOT), "")
        self.assertEqual(paths.static_problem(TEMP_ROOT + "\\a.tmp", TEMP_ROOT), "")
        self.assertNotEqual(paths.static_problem(TEMP_ROOT + "\\a.tmp"), "")

    def test_the_recycle_bin_takes_the_exception_only_when_made_with_it(self) -> None:
        fake = FakeSettings(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(fake.disk.base if fake.disk else ".", ignore_errors=True))
        assert fake.disk is not None and fake.bin is not None
        plain = recycle.RecycleBin(fake.disk, fake.bin)
        narrow = recycle.RecycleBin(fake.disk, fake.bin, temp_root=TEMP_ROOT, profile=OWNER)
        inside = TEMP_ROOT + "\\a.tmp"
        self.assertNotEqual(plain.check(inside, size=1), "")
        self.assertEqual(narrow.check(inside, size=1), "")
        for path in (OWNER + "\\AppData\\Local\\Other\\a.tmp", OWNER + "\\AppData\\Roaming\\a.tmp", TEMP_ROOT,
                     TEMP_ROOT + "\\.git\\a", TEMP_ROOT + "\\.env", "C:\\Windows\\Temp\\a.tmp"):
            with self.subTest(path=path):
                self.assertNotEqual(narrow.check(path, size=1), "")
        for root, profile in (("C:\\Windows\\Temp", OWNER), (OWNER + "\\AppData\\Local", OWNER), (TEMP_ROOT, "C:\\Users\\Other")):
            with self.subTest(root=root), self.assertRaises(ValueError):
                recycle.RecycleBin(fake.disk, fake.bin, temp_root=root, profile=profile)

    def test_the_settings_touch_kinds_pass_only_with_their_exact_text(self) -> None:
        good = (sr.Touch(sr.STARTUP_FLAG, guard.STARTUP_FLAGS_RUN_WHERE),
                sr.Touch(sr.STARTUP_FLAG, guard.STARTUP_FLAGS_FOLDER_WHERE),
                sr.Touch(sr.TEMP_FILES, guard.TEMP_FILES_WHERE), sr.Touch(sr.MONITOR_BRIGHTNESS, guard.MONITOR_BRIGHTNESS_WHERE))
        for touch in good:
            with self.subTest(touch=touch):
                self.assertEqual(guard.setting_touch_problem(touch), "")
        self.assertEqual(guard.STARTUP_FLAG_WHERES, {guard.STARTUP_FLAGS_RUN_WHERE, guard.STARTUP_FLAGS_FOLDER_WHERE})
        for touch in (sr.Touch(sr.STARTUP_FLAG, guard.STARTUP_FLAGS_RUN_WHERE + "2"),
                      sr.Touch(sr.STARTUP_FLAG, guard.STARTUP_FLAGS_RUN_WHERE.replace("HKCU", "HKLM")),
                      sr.Touch(sr.STARTUP_FLAG, "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run"),
                      sr.Touch(sr.STARTUP_FLAG, ""), sr.Touch(sr.STARTUP_FLAG, guard.TEMP_FILES_WHERE),
                      sr.Touch(sr.TEMP_FILES, guard.TEMP_FILES_WHERE + " "), sr.Touch(sr.TEMP_FILES, "C:\\Windows\\Temp"),
                      sr.Touch(sr.TEMP_FILES, "Recycle Bin: any folder"), sr.Touch(sr.TEMP_FILES, guard.MONITOR_BRIGHTNESS_WHERE),
                      sr.Touch(sr.MONITOR_BRIGHTNESS, "dxva2 SetVCPFeature"), sr.Touch(sr.MONITOR_BRIGHTNESS, ""),
                      sr.Touch("startup_flags", guard.STARTUP_FLAGS_RUN_WHERE), sr.Touch("registry", guard.STARTUP_FLAGS_RUN_WHERE)):
            with self.subTest(touch=touch):
                self.assertNotEqual(guard.setting_touch_problem(touch), "")

    def test_off_limits_area(self) -> None:
        self.assertEqual(guard.off_limits_area("windows defender"), "security.defender")
        self.assertEqual(guard.off_limits_area("Windows  Firewall"), "security.firewall")
        for text in ("steam", "pretend app", "", "windows", "defender-free app"):
            with self.subTest(text=text):
                self.assertIn(guard.off_limits_area(text), ("", "security.defender"))
        self.assertEqual(guard.off_limits_area("steam"), "")
        self.assertEqual(guard.off_limits_area(None), "")                                           # type: ignore[arg-type]


# --------------------------------------------------------------------------
# Brightness
# --------------------------------------------------------------------------

class BrightnessTests(Part5Case):
    def sets(self) -> list[tuple[int, int]]:
        return [argument for method, argument in self.fake.calls if method == "set_monitor_level"]

    def test_one_row_per_monitor_and_a_silent_one_is_said(self) -> None:
        card = self.control.propose(sr.BRIGHTNESS, "up")
        self.assertEqual([(row.label, row.before, row.after, row.changes) for row in card.rows],
                         [("Monitor 1", "60", "80", True), ("Monitor 2", "none", "none", False)])
        self.assertEqual(card.rows[1].problem, sr.BRIGHTNESS_SILENT_WORDS)
        self.assertEqual((card.rows[0].before_words, card.rows[0].after_words), ("60%", "80%"))
        self.assertEqual((card.page, len(card.changing())), ("", 1))
        self.assertEqual(self.sets(), [])

    def test_up_down_and_a_percent_clamp_to_the_range(self) -> None:
        self.fake.monitors = [90, 10, 100, 0, 55]
        up = self.control.propose(sr.BRIGHTNESS, "up")
        self.assertEqual([row.after for row in up.rows], ["100", "30", "100", "20", "75"])
        down = self.control.propose(sr.BRIGHTNESS, "down")
        self.assertEqual([row.after for row in down.rows], ["70", "0", "80", "0", "35"])
        to = self.control.propose(sr.BRIGHTNESS, "30")
        self.assertEqual([row.after for row in to.rows], ["30"] * 5)
        self.assertEqual([row.changes for row in up.rows], [True, True, False, True, True])       # one already at the top

    def test_at_the_top_there_is_nothing_to_change(self) -> None:
        self.fake.monitors = [100]
        self.assertEqual(self.control.propose(sr.BRIGHTNESS, "up").changing(), ())

    def test_the_change_is_set_and_read_back(self) -> None:
        card, run = self.change(sr.BRIGHTNESS, "up")
        self.assertEqual([(end.outcome, end.key) for end in run.ends], [("done", sr.KEY_BRIGHTNESS), ("already", sr.KEY_BRIGHTNESS)])
        self.assertEqual(self.fake.monitors, [80, None])
        self.assertEqual(self.sets(), [(1, 80)])                                                   # the silent one is never asked
        self.assertEqual([(r.state, r.before, r.after) for r in self.records(card.run_id)],
                         [("doing", "60", "80"), ("done", "60", "80")])
        self.assertEqual(self.fake.broadcasts, 0)

    def test_a_monitor_that_rounds_a_little_is_still_set(self) -> None:
        original = self.fake.set_monitor_level

        def rounds(number: int, percent: int) -> None:
            original(number, percent)
            self.fake.monitors[number - 1] = percent + 2

        self.fake.set_monitor_level = rounds                                                       # type: ignore[method-assign]
        _card, run = self.change(sr.BRIGHTNESS, "up")
        self.assertEqual(run.ends[0].outcome, "done")

    def test_a_monitor_that_lands_far_off_did_not_stick(self) -> None:
        original = self.fake.set_monitor_level

        def far(number: int, percent: int) -> None:
            original(number, percent)
            self.fake.monitors[number - 1] = percent - 10

        self.fake.set_monitor_level = far                                                          # type: ignore[method-assign]
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            _card, run = self.change(sr.BRIGHTNESS, "up")
        self.assertEqual([(end.outcome, end.reason) for end in run.ends][0], ("failed", "didnt_stick"))

    def test_a_setter_that_does_nothing_did_not_stick(self) -> None:
        self.fake.stuck.add("set_monitor_level")
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            _card, run = self.change(sr.BRIGHTNESS, "down")
        self.assertEqual(run.ends[0].reason, "didnt_stick")

    def test_a_monitor_that_stopped_answering_fails_its_row(self) -> None:
        card = self.control.propose(sr.BRIGHTNESS, "up")
        self.fake.monitors[0] = None
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            run = self.control.carry_out(card, {1})
        self.assertEqual(run.ends[0].outcome, "failed")

    def test_no_monitor_that_answers_sends_the_owner_to_the_display_page(self) -> None:
        for monitors in ([None], [None, None], []):
            with self.subTest(monitors=monitors):
                self.fake.monitors = list(monitors)
                card = self.control.propose(sr.BRIGHTNESS, "up")
                self.assertEqual((card.page, card.changing()), (sr.BRIGHTNESS_PAGE, ()))
                self.assertEqual(guard.settings_page_problem(card.page), "")
                self.assertTrue(card.rows and all(row.problem for row in card.rows))

    def test_at_most_eight_monitors(self) -> None:
        self.fake.monitors = [10] * 12
        self.assertEqual(len(self.control.propose(sr.BRIGHTNESS, "up").rows), 8)

    def test_undo_sets_each_back_and_asks_when_it_moved_since(self) -> None:
        card, _run = self.change(sr.BRIGHTNESS, "up")
        self.fake.monitors[0] = 50                                                                 # the owner turned it again
        run = self.control.undo(card.run_id)
        self.assertEqual([(end.outcome, end.now_words) for end in run.ends], [("changed", "Now 50%, put back to 60%?")])
        forced = self.control.undo(card.run_id, force=True)
        self.assertEqual([end.outcome for end in forced.ends], ["undone"])
        self.assertEqual(self.fake.monitors[0], 60)

    def test_undo_when_nothing_moved(self) -> None:
        card, _run = self.change(sr.BRIGHTNESS, "up")
        run = self.control.undo(card.run_id)
        self.assertEqual([end.outcome for end in run.ends], ["undone"])
        self.assertEqual(self.fake.monitors, [60, None])
        self.assertEqual(self.sets(), [(1, 80), (1, 60)])

    def test_undo_when_the_monitor_is_already_back(self) -> None:
        card, _run = self.change(sr.BRIGHTNESS, "up")
        self.fake.monitors[0] = 60
        before = len(self.sets())
        run = self.control.undo(card.run_id)
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("undone", "already_back")])
        self.assertEqual(len(self.sets()), before)

    def test_undo_of_a_monitor_that_went_silent_fails_its_row(self) -> None:
        card, _run = self.change(sr.BRIGHTNESS, "up")
        self.fake.monitors[0] = None
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            run = self.control.undo(card.run_id)
        self.assertEqual([(end.outcome, end.reason) for end in run.ends], [("failed", "no_answer")])

    def test_the_fake_and_the_seam_refuse_a_made_up_monitor_or_level(self) -> None:
        for number, percent in ((0, 50), (3, 50), (True, 50), ("1", 50), (1, 101), (1, -1), (1, True), (1, 50.0)):
            with self.subTest(number=number, percent=percent), self.assertRaises(ValueError):
                self.fake.set_monitor_level(number, percent)                                       # type: ignore[arg-type]
        asked = len(self.sets())
        forged = replace(self.control.propose(sr.BRIGHTNESS, "up").rows[0], after="150")
        card = replace(self.control.propose(sr.BRIGHTNESS, "up"), rows=(forged,))
        with self.assertLogs("briefing_reader.desktop", "WARNING"):
            run = self.control.carry_out(card, {1})
        self.assertEqual(run.ends[0].outcome, "failed")
        self.assertEqual(len(self.sets()), asked)                                                  # never reached the seam


# --------------------------------------------------------------------------
# The startup module's real side, with the registry replaced
# --------------------------------------------------------------------------

class FlagTests(unittest.TestCase):
    def test_the_bytes(self) -> None:
        self.assertEqual(settings_startup.on_flag(), b"\x02" + bytes(11))
        off = settings_startup.off_flag(START)
        self.assertEqual((len(off), off[:4]), (12, b"\x03\x00\x00\x00"))
        self.assertEqual(int.from_bytes(off[4:], "little"), int((START + 11_644_473_600) * 10_000_000))
        self.assertEqual(len(settings_startup.off_flag(0.0)), 12)
        self.assertEqual(len(settings_startup.off_flag(-5.0)), 12)                                  # never negative

    def test_what_a_flag_says(self) -> None:
        for flag, state in ((None, "on"), (b"\x02" + bytes(11), "on"), (b"\x06" + bytes(11), "on"), (b"\x03" + bytes(11), "off"),
                            (b"\x07" + bytes(11), "off"), (b"\x00", ""), (b"\x01", ""), (b"\x09" + bytes(11), ""), (b"", ""),
                            ("text", ""), (bytearray(b"\x02"), ""), (7, "")):
            with self.subTest(flag=flag):
                self.assertEqual(settings_startup.flag_state(flag), state)                          # type: ignore[arg-type]
        self.assertEqual(sr.flag_text(b"\x09"), "unknown")

    def test_names(self) -> None:
        entry = settings_startup.StartupEntry("folder", "Pretend Notes.LNK")
        self.assertEqual(settings_startup.display_name(entry), "Pretend Notes")
        self.assertEqual(settings_startup.display_name(settings_startup.StartupEntry("run", "Pretend.lnk")), "Pretend.lnk")
        self.assertEqual(settings_startup.name_key("OneDrive"), settings_startup.name_key("onedrive.exe"))
        self.assertEqual(settings_startup.name_key("Pretend  Sync.lnk"), "pretend sync")
        self.assertNotEqual(settings_startup.name_key("One Drive"), settings_startup.name_key("OneDrive"))
        self.assertEqual(repr(entry), "StartupEntry(folder)")
        self.assertNotIn("Pretend", repr(entry))


class _Key:
    def __enter__(self) -> "_Key":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


class RealStartupWritesTests(unittest.TestCase):
    """settings_startup's real functions with the guard switched off and winreg replaced: only HKCU, only the two
    StartupApproved keys, only a listed user entry."""

    def setUp(self) -> None:
        import winreg

        self.winreg = winreg
        self.opened: list[tuple[object, ...]] = []
        self.set_calls: list[tuple[object, ...]] = []
        self.deleted: list[str] = []

        def create(hive: object, path: str, reserved: int, access: int) -> _Key:
            self.opened.append((hive, path, reserved, access))
            return _Key()

        listed = (settings_startup.StartupEntry("run", "Pretend App"), settings_startup.StartupEntry("folder", "Pretend Notes.lnk"),
                  settings_startup.StartupEntry("machine", "Pretend Service"))
        for patch in (mock.patch.dict(os.environ, {dbk.TEST_GUARD_ENV: ""}),
                      mock.patch.object(winreg, "CreateKeyEx", create),
                      mock.patch.object(winreg, "SetValueEx", lambda *args: self.set_calls.append(args)),
                      mock.patch.object(winreg, "DeleteValue", lambda key, name: self.deleted.append(name)),
                      mock.patch.object(winreg, "OpenKey", side_effect=AssertionError("nothing is opened here")),
                      mock.patch.object(settings_startup, "read_entries", lambda: listed)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_listed_user_entry_is_written_under_hkcu_only(self) -> None:
        data = settings_startup.off_flag(START)
        settings_startup.write_flag("run", "Pretend App", data)
        settings_startup.write_flag("folder", "Pretend Notes.lnk", None)
        self.assertEqual(self.opened, [(self.winreg.HKEY_CURRENT_USER, settings_startup.APPROVED_KEYS["run"], 0,
                                        self.winreg.KEY_SET_VALUE),
                                       (self.winreg.HKEY_CURRENT_USER, settings_startup.APPROVED_KEYS["folder"], 0,
                                        self.winreg.KEY_SET_VALUE)])
        self.assertEqual(self.set_calls, [(self.winreg.HKEY_CURRENT_USER and self.set_calls[0][0], "Pretend App", 0,
                                           self.winreg.REG_BINARY, data)])
        self.assertEqual(self.deleted, ["Pretend Notes.lnk"])

    def test_anything_else_is_refused_before_the_registry(self) -> None:
        good = settings_startup.off_flag(START)
        for origin, name, data in (("machine", "Pretend Service", good), ("HKLM", "Pretend App", good), ("", "Pretend App", good),
                                   ("run", "Not Listed", good), ("run", "pretend app", good), ("run", "", good),
                                   ("run", None, good), ("run", "x" * 300, good), ("run", "bad\nname", good),
                                   ("run", "Pretend App", "text"), ("run", "Pretend App", b""),
                                   ("run", "Pretend App", b"x" * (settings_startup.MAX_FLAG_BYTES + 1)),
                                   ("folder", "Pretend App", good)):
            with self.subTest(origin=origin, name=name), self.assertRaises(ValueError):
                settings_startup.write_flag(origin, name, data)                                     # type: ignore[arg-type]
        self.assertEqual((self.opened, self.set_calls, self.deleted), ([], [], []))

    def test_a_missing_flag_deleted_is_harmless(self) -> None:
        with mock.patch.object(self.winreg, "DeleteValue", side_effect=FileNotFoundError):
            settings_startup.write_flag("run", "Pretend App", None)


class RealStartupReadTests(unittest.TestCase):
    def test_the_list_joins_each_entry_with_its_flag(self) -> None:
        import winreg

        off = settings_startup.off_flag(START)
        user, machine = winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE

        def values(hive: int, key_path: str, binary: bool) -> dict[str, bytes | str]:
            table: dict[tuple[int, str, bool], dict[str, bytes | str]] = {
                (user, settings_startup.RUN_KEY, False): {"Pretend App": "", "Other App": "", "bad\nname": ""},
                (user, settings_startup.APPROVED_KEYS["run"], True): {"PRETEND APP": off},
                (user, settings_startup.APPROVED_KEYS["folder"], True): {"pretend notes.lnk": off},
                (machine, settings_startup.RUN_KEY, False): {"Machine App": "", "Both App": ""},
                (machine, settings_startup.APPROVED_KEYS["run"], True): {"Machine App": off},
            }
            return table.get((hive, key_path, binary), {})

        user_flags = {(user, settings_startup.APPROVED_KEYS["run"], True): {"PRETEND APP": off, "both app": b"\x06" + bytes(11)}}
        with mock.patch.dict(os.environ, {dbk.TEST_GUARD_ENV: ""}), \
                mock.patch.object(settings_startup, "_values", lambda hive, key, binary: user_flags.get((hive, key, binary)) or values(hive, key, binary)), \
                mock.patch.object(settings_startup, "_folder_names", lambda folder: ["Pretend Notes.lnk", "Plain.lnk"]), \
                mock.patch.object(settings_startup, "_startup_folder", lambda: "C:\\Pretend\\Startup"):
            entries = settings_startup.read_entries()
        self.assertEqual([(entry.origin, entry.name, entry.state) for entry in entries],
                         [("run", "Other App", "on"), ("run", "Pretend App", "off"), ("folder", "Pretend Notes.lnk", "off"),
                          ("folder", "Plain.lnk", "on"), ("machine", "Both App", "on"), ("machine", "Machine App", "off")])
        self.assertEqual(entries[1].flag, off)

    def test_the_real_functions_refuse_while_the_tests_run(self) -> None:
        with self.assertRaises(dbk.RealBackendInTests):
            settings_startup.read_entries()
        with self.assertRaises(dbk.RealBackendInTests):
            settings_startup.write_flag("run", "Pretend App", None)


# --------------------------------------------------------------------------
# The display module's real side, with dxva2 replaced
# --------------------------------------------------------------------------

class _Dxva2:
    def __init__(self, ranges: dict[str, tuple[int, int, int] | None]) -> None:
        self.ranges = ranges
        self.set: list[tuple[object, int]] = []
        self.accepts = True

    def GetMonitorBrightness(self, handle: object, low: object, now: object, high: object) -> bool:   # noqa: N802
        found = self.ranges[handle]                                                          # type: ignore[index]
        if found is None:
            return False
        low._obj.value, now._obj.value, high._obj.value = found                              # type: ignore[attr-defined]
        return True

    def SetMonitorBrightness(self, handle: object, value: int) -> bool:           # noqa: N802 - the Windows name
        self.set.append((handle, value))
        return self.accepts


class RealDisplayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ranges: dict[str, tuple[int, int, int] | None] = {"h1": (0, 30, 100), "h2": (10, 55, 110), "h3": None,
                                                              "h4": (5, 5, 5), "h5": (0, 200, 100)}
        self.dxva2 = _Dxva2(self.ranges)

        def each(visit: object) -> None:
            for number, handle in enumerate(self.ranges, 1):
                visit(number, self.dxva2, handle)                                                    # type: ignore[operator]

        for patch in (mock.patch.dict(os.environ, {dbk.TEST_GUARD_ENV: ""}),
                      mock.patch.object(settings_display, "_each_monitor", each)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_levels_are_percent_of_each_monitors_own_range(self) -> None:
        self.assertEqual(settings_display.read_levels(), (30, 45, None, None, None))             # silent, flat and out of range: None

    def test_a_level_is_scaled_into_the_monitors_own_range(self) -> None:
        settings_display.set_level(1, 70)
        settings_display.set_level(2, 50)
        settings_display.set_level(2, 0)
        settings_display.set_level(2, 100)
        self.assertEqual(self.dxva2.set, [("h1", 70), ("h2", 60), ("h2", 10), ("h2", 110)])

    def test_a_silent_or_missing_monitor_or_a_refusal_raises_and_sets_nothing_wrong(self) -> None:
        for number in (3, 4, 5, 6):
            with self.subTest(number=number), self.assertRaises(OSError):
                settings_display.set_level(number, 50)
        self.assertEqual(self.dxva2.set, [])
        self.dxva2.accepts = False
        with self.assertRaises(OSError):
            settings_display.set_level(1, 50)

    def test_made_up_arguments_are_refused(self) -> None:
        for number, percent in ((0, 50), (settings_display.MAX_MONITORS + 1, 50), (True, 50), ("1", 50), (1, -1), (1, 101),
                                (1, True), (1, "50"), (1, 50.0), (None, 50), (1, None)):
            with self.subTest(number=number, percent=percent), self.assertRaises(ValueError):
                settings_display.set_level(number, percent)                                          # type: ignore[arg-type]
        self.assertEqual(self.dxva2.set, [])

    def test_the_real_functions_refuse_while_the_tests_run(self) -> None:
        with mock.patch.dict(os.environ, {dbk.TEST_GUARD_ENV: "1"}):
            with self.assertRaises(dbk.RealBackendInTests):
                settings_display.read_levels()
            with self.assertRaises(dbk.RealBackendInTests):
                settings_display.set_level(1, 50)


# --------------------------------------------------------------------------
# The journal's kept list of moved files
# --------------------------------------------------------------------------

class KeptListTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.journal = sj.SettingsJournal(self.folder, "set-abc123", clock=lambda: START)

    def test_a_list_comes_back_as_it_was_kept(self) -> None:
        files = [("C:\\Pretend\\Temp\\a.tmp", 10), ("C:\\Pretend\\Temp\\caf\u00e9 \u4e2d.tmp", 0), ("C:\\Pretend\\Temp\\b\"q.tmp", 5)]
        name = self.journal.keep_list(1, files)
        self.assertEqual(name, "set-abc123-1.temp.jsonl")
        self.assertEqual(self.journal.read_list(1), files)
        self.assertTrue(name.endswith(sj.LIST_SUFFIX))
        self.assertEqual(self.journal.list_name(7), "set-abc123-7.temp.jsonl")

    def test_a_new_list_replaces_the_old_one_and_none_is_none(self) -> None:
        self.assertIsNone(self.journal.read_list(1))
        self.journal.keep_list(1, [("C:\\x\\a.tmp", 1), ("C:\\x\\b.tmp", 2)])
        self.journal.keep_list(1, [("C:\\x\\b.tmp", 2)])
        self.assertEqual(self.journal.read_list(1), [("C:\\x\\b.tmp", 2)])
        self.assertEqual(sorted(path.name for path in (self.folder / sj.SETTINGS_SUBFOLDER).iterdir()), ["set-abc123-1.temp.jsonl"])

    def test_a_list_that_cannot_be_kept_is_refused(self) -> None:
        for files in ([(7, 1)], [("C:\\x", True)], [("C:\\x", "1")], [("C:\\x", 1.5)], [None]):
            with self.subTest(files=files), self.assertRaises((sj.JournalError, TypeError, ValueError)):
                self.journal.keep_list(1, files)                                                     # type: ignore[arg-type]
        with self.assertRaises(sj.JournalError):
            self.journal.keep_list(1, [("C:\\x\\a.tmp", 1)] * (sj.MAX_LISTED + 1))
        for seq in (0, -1, 10_000, True, "1", None):
            with self.subTest(seq=seq), self.assertRaises(ValueError):
                self.journal.list_name(seq)                                                          # type: ignore[arg-type]

    def test_a_line_that_is_not_a_path_and_a_size_is_left_out(self) -> None:
        self.journal.keep_list(1, [("C:\\x\\a.tmp", 1)])
        path = self.folder / sj.SETTINGS_SUBFOLDER / self.journal.list_name(1)
        def line(path_text: object, size: object) -> bytes:
            return json.dumps({"p": path_text, "s": size}).encode("ascii")

        junk = [b"not json", b"[1,2]", b'{"x":1}', line("", 1), line("C:\\x\\b.tmp", True), line("C:\\x\\b.tmp", -1),
                line(7, 1), b"\xff\xfe", line("C:\\x\\c.tmp", 3)]
        path.write_bytes(path.read_bytes() + b"\n".join(junk) + b"\n")
        self.assertEqual(self.journal.read_list(1), [("C:\\x\\a.tmp", 1), ("C:\\x\\c.tmp", 3)])

    def test_purging_an_old_run_removes_its_lists_too_and_the_list_is_not_a_run(self) -> None:
        self.journal.append(sj.Record(1, sr.CLEAR_TEMP, sr.KEY_TEMP, sj.DONE, "1:1:0", "1:0:1", at=START))
        self.journal.keep_list(1, [("C:\\x\\a.tmp", 1)])
        self.assertEqual([path.name for path in sj.run_files(self.folder)], ["set-abc123.jsonl"])
        self.assertEqual(sj.purge(self.folder, now=START + 40 * DAY), 1)
        self.assertEqual(list((self.folder / sj.SETTINGS_SUBFOLDER).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
