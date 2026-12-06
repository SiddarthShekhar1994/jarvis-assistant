"""PC settings asked for in words run at once, and Windows' animation flip is put right by Jarvis (less friction part 3).

``[autonomy] settings`` (default on): a typed or said request for a recipe of the tested library is carried out the
moment its card is made - the very worker, journal and read-back a "Make these changes" click uses - and the card shows
Done with Undo; Startup apps and Clear Temp keep their card and click; guided, info and off-limits cards are as they
were; a said "yes" never approves. When Windows switches animations off again Jarvis turns them back on by himself:
once per flip event, at most FLIP_AUTO_PER_DAY a day, never after an Undo that day, quietly. With the switch (or the
master switch) off, every card and the quiet flip card behave as before.

Offscreen. Every OS call goes through tests.desktop_fakes.FakeSettings over a temporary folder: never the real registry
or Windows settings. Every name is invented.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from PySide6.QtWidgets import QApplication

from briefing_reader import autonomy, autonomy_log, config, settings_ui
from briefing_reader.desktop import settings_guided as sg
from briefing_reader.desktop import settings_pick as sp
from briefing_reader.desktop import settings_recipes as sr
from briefing_reader.desktop import settings_watch as sw
from tests.desktop_fakes import FakeSettings
from tests.test_settings_ui import HOME, RDP_TEXT, START, StubHost
from tests.ui_fakes import fonts

_app: QApplication | None = None


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_settings_auto", "-platform", "offscreen"])
    fonts()


class AutoHost(StubHost):
    """The app as SettingsUi sees it: a config with the ``[autonomy]`` table and the durable "done on my own" log."""

    def __init__(self, directory: Path, **switches: bool) -> None:
        super().__init__()
        self.config = SimpleNamespace(autonomy=config.AutonomyConfig(**switches))
        self._al = autonomy_log.Log(directory)


class AutoCase(unittest.TestCase):
    """A SettingsUi over a FakeSettings in a temporary folder, run on the GUI thread, with the switches ``switches``."""

    switches: dict[str, bool] = {}
    rdp = False
    persist = False

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.fake = FakeSettings(self.base, monitors=[60], visual_fx=0)
        self.rdp_path = self.fake.add_rdp(HOME, b"\xff\xfe" + RDP_TEXT.encode("utf-16-le")) if self.rdp else ""
        self.now = START
        self.fake.clock = lambda: self.now
        self.host = AutoHost(self.base / "data", **self.switches)
        self.watch = sw.AnimationWatch(self.base / "flips.json", clock=lambda: self.now)
        self.ui = self.make_ui(self.host)

    def make_ui(self, host: AutoHost) -> settings_ui.SettingsUi:
        ui = settings_ui.SettingsUi(host, backend_factory=lambda: self.fake, journal_folder=lambda: self.base / "journal",
                                    clock=lambda: self.now, watch=self.watch, inline=True, persist=self.persist)
        self.addCleanup(ui.shutdown)
        return ui

    def request(self, recipe: str, value: str, text: str = "") -> dict[str, Any] | None:
        self.ui.on_route(recipe, value, text or f"{recipe} {value}")
        return self.ui.view()

    def sets(self) -> list[str]:
        return [method for method in self.fake.methods()
                if method.startswith("set_") or method in ("write_file", "hold_awake", "release_awake",
                                                           "recycle_temp_file")]

    def acts(self) -> list[str]:
        return [act["key"] for act in (self.ui.view() or {})["acts"]]

    def entries(self) -> list[autonomy_log.Done]:
        return sorted(self.host._al.done.values(), key=lambda entry: entry.key)  # noqa: SLF001

    def flip(self) -> None:
        """Windows switches Animation effects off after they were on (the watch tells the controller). A minute passes
        first, so Jarvis's own last change (the watch's few seconds of "expected") is over."""
        self.now += 60
        self.fake.client = True
        self.ui.poll_now()
        self.fake.client = False
        self.ui.poll_now()


# --------------------------------------------------------------------------
# The switch itself
# --------------------------------------------------------------------------

class SwitchTests(unittest.TestCase):
    def test_settings_is_a_kind_and_both_switches_are_needed(self) -> None:
        self.assertIn("settings", autonomy.KINDS)
        self.assertEqual(autonomy.SETTINGS, "settings")
        self.assertTrue(autonomy.allowed(object(), "settings"))                   # no table: the defaults (on)
        self.assertTrue(config.AutonomyConfig().settings)
        self.assertFalse(autonomy.allowed(SimpleNamespace(autonomy=config.AutonomyConfig(settings=False)), "settings"))
        self.assertFalse(autonomy.allowed(SimpleNamespace(autonomy=config.AutonomyConfig(enabled=False)), "settings"))

    def test_the_key_is_read_from_config_toml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.toml").write_text("[autonomy]\nsettings = false\n", encoding="utf-8")
            cfg = config.load_config(root, environ={"LOCALAPPDATA": str(root / "local")})
        self.assertFalse(cfg.autonomy.settings)
        self.assertTrue(cfg.autonomy.todos)


# --------------------------------------------------------------------------
# A request in words is carried out at once
# --------------------------------------------------------------------------

class AtOnceTests(AutoCase):
    def test_each_recipe_runs_at_once_and_shows_done_with_undo(self) -> None:
        asks = (("animations", "on"), ("theme", "dark"), ("file_extensions", "show"), ("hidden_files", "show"),
                ("keep_awake", "2"), ("brightness", "70"))
        for recipe, value in asks:
            with self.subTest(recipe=recipe):
                self.setUp()
                card = self.request(recipe, value, "do it please")
                assert card is not None
                self.assertEqual(card["state"], "done")
                self.assertIn("undo", self.acts())
                self.assertTrue(self.sets())                                  # it was carried out
                self.assertEqual(self.ui.card_state(), "done")
                [entry] = self.entries()
                self.assertEqual((entry.kind, entry.title, entry.undone, entry.failed),
                                 ("settings", sr.recipe_title(recipe, value), False, False))
                self.assertEqual(self.host.activity[-1][1], f"Changed on my own: {sr.recipe_title(recipe, value)}")
                self.assertEqual(self.host.activity[-1][2], "Undo on its card")
                self.assertTrue(self.host.said)                               # the result is said, as after a click

    def test_it_is_exactly_what_the_click_does(self) -> None:
        """The same fake, asked by a stub host with no config (the click path): the same calls, the same final values."""
        auto = self.fake
        self.request("theme", "dark")
        by_click = FakeSettings(self.base / "click", monitors=[60])
        host = StubHost()
        ui = settings_ui.SettingsUi(host, backend_factory=lambda: by_click, journal_folder=lambda: self.base / "j2",
                                    clock=lambda: self.now, inline=True)
        self.addCleanup(ui.shutdown)
        ui.on_route("theme", "dark", "dark mode")
        self.assertEqual(ui.card_state(), "waits")
        ui.on_click("go")
        self.assertEqual(ui.card_state(), "done")
        self.assertEqual(self.sets(), [m for m in by_click.methods() if m.startswith("set_")])
        self.assertEqual((auto.apps_light, auto.system_light), (by_click.apps_light, by_click.system_light))
        self.assertEqual((auto.apps_light, auto.system_light), (0, 0))

    def test_undo_puts_it_back_and_the_log_remembers(self) -> None:
        self.request("theme", "dark")
        self.assertEqual((self.fake.apps_light, self.fake.system_light), (0, 0))
        self.assertTrue(self.ui.on_click("undo"))
        self.assertEqual((self.fake.apps_light, self.fake.system_light), (1, 1))
        self.assertEqual(self.ui.card_state(), "undone")
        [entry] = self.entries()
        self.assertTrue(entry.undone)

    def test_the_card_appears_fresh_and_does_not_wait(self) -> None:
        changes: list[bool] = []
        self.ui.changed.connect(changes.append)
        self.request("file_extensions", "show")
        self.assertEqual(changes[0], True)                                    # a new card on the canvas
        self.assertNotIn("waits", [self.ui.card_state()])

    def test_a_remote_desktop_file_row_goes_with_the_animations_and_undo_puts_the_file_back(self) -> None:
        self.rdp = True
        self.setUp()
        before = Path(self.rdp_path).read_bytes()
        card = self.request("animations", "on")
        assert card is not None
        self.assertEqual(card["state"], "done")
        self.assertNotEqual(Path(self.rdp_path).read_bytes(), before)
        self.ui.on_click("undo")
        self.assertEqual(Path(self.rdp_path).read_bytes(), before)

    def test_a_row_that_did_not_stick_is_a_partial_card_logged_as_failed(self) -> None:
        self.fake.stuck.add("set_app_theme")
        self.fake.stuck.add("set_system_theme")
        self.request("theme", "dark")
        self.assertEqual(self.ui.card_state(), "partial")
        [entry] = self.entries()
        self.assertTrue(entry.failed)
        self.assertEqual(self.host.activity[-1][1], "Changed Windows settings")   # not "on my own": nothing took
        self.assertEqual(self.host._al.today(entry.at), [])                          # noqa: SLF001 (failed: not listed)

    def test_nothing_to_change_still_says_so_and_runs_nothing(self) -> None:
        self.fake.client = self.fake.minmax = True
        self.request("animations", "on")
        self.assertIsNone(self.ui.view())
        self.assertEqual(self.sets(), [])
        self.assertEqual(self.entries(), [])

    def test_a_loosely_worded_ask_picked_by_claude_goes_the_same_way(self) -> None:
        self.ui.set_picker(lambda text: ("theme", "dark"))
        self.ui.on_route(sp.PICK, "", "my screen is too bright")
        self.assertEqual(self.ui.card_state(), "done")
        self.assertEqual(len(self.entries()), 1)

    def test_a_brightness_card_with_a_silent_monitor_still_runs_the_one_that_answers(self) -> None:
        self.fake.monitors = [60, None]
        card = self.request("brightness", "70")
        assert card is not None
        self.assertEqual(card["state"], "done")
        self.assertEqual(self.fake.monitors[0], 70)
        self.assertIn("unticked", [row["state"] for row in card["rows"]])        # the silent one is shown, left alone

    def test_a_second_request_while_one_runs_is_not_run_twice(self) -> None:
        self.request("file_extensions", "show")
        self.request("file_extensions", "show")                                   # already shown now: nothing to do
        self.assertEqual(len(self.entries()), 1)


# --------------------------------------------------------------------------
# What still waits for the click
# --------------------------------------------------------------------------

class ClickKeptTests(AutoCase):
    def test_startup_apps_keep_their_card_and_click(self) -> None:
        self.fake.add_startup("run", "Alpha Sync")
        card = self.request("startup_apps", "list", "show my startup apps")
        assert card is not None
        self.assertEqual(card["state"], "waits")
        self.assertEqual(self.sets(), [])
        self.assertEqual(self.entries(), [])
        card = self.request("startup_apps", sr.STARTUP_OFF + "Alpha Sync", "turn off alpha sync at startup")
        assert card is not None
        self.assertEqual(card["state"], "waits")
        self.assertEqual(self.sets(), [])
        self.assertEqual(self.entries(), [])

    def test_clear_temp_keeps_its_card_and_click(self) -> None:
        self.fake.add_temp("a.tmp", size=10, age_days=10)
        card = self.request("clear_temp", "clear", "clear my temp files")
        assert card is not None
        self.assertEqual(card["state"], "waits")
        self.assertEqual(self.sets(), [])
        self.assertEqual(self.entries(), [])
        self.assertIn("It's on the card", self.host.said[-1])
        self.assertTrue(self.ui.on_click("go"))                                   # the click still does it
        self.assertEqual(self.ui.card_state(), "done")

    def test_guided_info_and_off_limits_cards_are_as_they_were(self) -> None:
        for route, value, state in ((sg.SOUND_OUTPUT, "headphones", "guided"),
                                    (sg.OFF_LIMITS, "security.firewall", "off_limits")):
            with self.subTest(route=route):
                card = self.request(route, value, "x")
                assert card is not None
                self.assertEqual(card["state"], state)
        self.assertEqual(self.sets(), [])
        self.assertEqual(self.fake.opened, [])
        self.assertEqual(self.entries(), [])
        self.fake.monitors = [None]                                               # no monitor answers: an info card
        card = self.request("brightness", "70")
        assert card is not None
        self.assertEqual(card["state"], "info")
        self.assertEqual(self.entries(), [])

    def test_a_spoken_yes_never_approves_and_never_runs_anything(self) -> None:
        self.fake.add_temp("a.tmp", size=10, age_days=10)
        self.request("clear_temp", "clear")
        self.assertTrue(self.ui.take_spoken("yes"))
        self.assertEqual(self.host.said[-1], "It's on the card, sir. Click Make these changes.")
        self.assertEqual(self.ui.card_state(), "waits")
        self.assertEqual(self.sets(), [])
        self.request("theme", "dark")                                             # (it replaced nothing: a new ask is the OK)
        self.assertEqual(self.ui.card_state(), "done")
        done = len(self.sets())
        self.assertFalse(self.ui.take_spoken("yes"))                              # a done card asks nothing
        self.assertEqual(len(self.sets()), done)


class SwitchesOffTests(AutoCase):
    """``settings = false`` and ``enabled = false`` are exactly today's behaviour: a card, a click, the quiet flip card."""

    def test_settings_off_is_the_old_card_and_click(self) -> None:
        for off in ({"settings": False}, {"enabled": False}):
            with self.subTest(off=off):
                self.switches = off
                self.setUp()
                card = self.request("theme", "dark", "dark mode")
                assert card is not None
                self.assertEqual((card["state"], card["meta"]), ("waits", "Waits for your OK"))
                self.assertEqual(self.sets(), [])
                self.assertEqual(self.entries(), [])
                self.assertEqual(self.host.said, ["Dark mode is two changes, sir. On the card."])
                self.assertTrue(self.ui.take_spoken("yes"))
                self.assertEqual(self.sets(), [])
                self.assertTrue(self.ui.on_click("go"))
                self.assertEqual(self.ui.card_state(), "done")
                self.assertEqual(self.host.activity[-1][1], "Changed Windows settings")
                self.assertEqual(self.entries(), [])                              # a click is not "on my own"

    def test_settings_off_leaves_the_quiet_flip_card(self) -> None:
        self.switches = {"settings": False}
        self.setUp()
        self.flip()
        self.assertEqual(self.ui.card_state(), "flip")
        self.assertEqual(self.sets(), [])
        self.assertEqual(self.entries(), [])
        self.assertEqual((self.host.said, self.host.shown), ([], []))

    def test_a_host_with_no_config_never_goes_by_itself(self) -> None:
        self.host = StubHost()
        self.ui = self.make_ui(self.host)  # type: ignore[arg-type]
        self.request("theme", "dark")
        self.assertEqual(self.ui.card_state(), "waits")
        self.flip()
        self.assertEqual(self.ui.card_state(), "waits")                           # (a card that waits is not replaced)
        self.assertEqual(self.sets(), [])


# --------------------------------------------------------------------------
# A card brought back after a restart is never carried out by itself
# --------------------------------------------------------------------------

class RestartTests(AutoCase):
    persist = True
    switches = {"settings": False}

    def test_a_kept_waiting_card_comes_back_waiting_even_with_the_switch_on(self) -> None:
        self.request("theme", "dark")
        self.assertEqual(self.ui.card_state(), "waits")
        self.ui.shutdown()
        host = AutoHost(self.base / "data")                                       # now with everything on
        ui = self.make_ui(host)
        ui.restore()
        self.assertEqual(ui.card_state(), "waits")
        self.assertEqual(self.sets(), [])
        self.assertEqual(list(host._al.done), [])                                 # noqa: SLF001


# --------------------------------------------------------------------------
# The flip watch: Windows turned animations off again
# --------------------------------------------------------------------------

class FlipTests(AutoCase):
    def test_a_flip_is_put_right_at_once_quietly_with_undo(self) -> None:
        self.flip()
        card = self.ui.view()
        assert card is not None
        self.assertEqual(card["state"], "done")
        self.assertEqual(card["note"], settings_ui.FLIP_AUTO_NOTE)
        self.assertIn("undo", self.acts())
        self.assertTrue(self.fake.client)                                         # animations are on again
        self.assertEqual((self.host.said, self.host.shown), ([], []))             # no voice, no line
        self.assertEqual(self.host.activity[-1][1], "Windows turned animations off again; I turned them back on")
        self.assertEqual(self.host.activity[-1][2], "Undo on its card")
        [entry] = self.entries()
        self.assertEqual((entry.kind, entry.title, entry.undone), ("settings", settings_ui.FLIP_AUTO_TITLE, False))
        self.assertTrue(entry.key.startswith("flip:"))
        self.assertEqual(self.watch.flips, 1)                                     # the flip itself is still counted

    def test_its_own_turn_on_is_not_a_new_flip_and_undo_works(self) -> None:
        self.flip()
        self.ui.poll_now()                                                        # animations read on again
        self.assertEqual(self.watch.flips, 1)
        self.assertTrue(self.ui.on_click("undo"))
        self.assertFalse(self.fake.client)
        self.ui.poll_now()                                                        # (Jarvis's own Undo is no flip either)
        self.assertEqual(self.watch.flips, 1)
        self.assertEqual(self.ui.card_state(), "undone")
        [entry] = self.entries()
        self.assertTrue(entry.undone)

    def test_the_same_flip_event_is_handled_once(self) -> None:
        self.flip()
        count = len(self.entries())
        self.ui.flipped()                                                         # the same event told again
        self.assertEqual(len(self.entries()), count)
        self.assertEqual(self.ui.card_state(), "flip")                            # the old quiet card, not a second run

    def test_at_most_six_a_day_then_the_quiet_card(self) -> None:
        for number in range(settings_ui.FLIP_AUTO_PER_DAY):
            self.flip()
            self.assertEqual(self.ui.card_state(), "done", number)
        self.assertEqual(len(self.entries()), settings_ui.FLIP_AUTO_PER_DAY)
        self.flip()
        self.assertEqual(self.ui.card_state(), "flip")                            # past the cap: the old card, a click
        self.assertEqual(len(self.entries()), settings_ui.FLIP_AUTO_PER_DAY)
        self.now += 24 * 3600                                                     # the next day it may again
        self.assertTrue(self.ui.on_click("not_now"))
        self.flip()
        self.assertEqual(self.ui.card_state(), "done")

    def test_the_cap_holds_across_a_restart(self) -> None:
        for _ in range(settings_ui.FLIP_AUTO_PER_DAY):
            self.flip()
        self.ui.shutdown()
        self.host = AutoHost(self.base / "data")                                  # the log is read from its file
        self.ui = self.make_ui(self.host)
        self.flip()
        self.assertEqual(self.ui.card_state(), "flip")

    def test_after_an_undo_it_leaves_the_rest_of_the_day_to_the_owner(self) -> None:
        self.flip()
        self.ui.on_click("undo")
        self.flip()
        self.assertEqual(self.ui.card_state(), "flip")
        self.assertEqual(len(self.entries()), 1)

    def test_a_card_that_waits_is_not_replaced(self) -> None:
        self.fake.add_temp("a.tmp", size=10, age_days=10)
        self.request("clear_temp", "clear")
        self.flip()
        self.assertEqual(self.ui.card_state(), "waits")
        self.assertEqual(self.entries(), [])

    def test_a_flip_that_does_not_stick_leaves_the_card_to_say_so(self) -> None:
        self.fake.stuck.add("set_client_area_animation")
        self.flip()
        self.assertIn(self.ui.card_state(), ("partial", "done"))
        self.assertEqual(self.host.said, [])


# --------------------------------------------------------------------------
# What is logged and kept
# --------------------------------------------------------------------------

class LogTests(AutoCase):
    rdp = True

    def test_logs_hold_no_value_name_or_path(self) -> None:
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.request("animations", "on", "turn animations back on")
            self.ui.on_click("undo")
            self.request("theme", "dark")
            self.flip()
        text = "\n".join(record.getMessage() for record in logs.records)
        for forbidden in ("Home PC", ".rdp", str(self.base), "Animation effects", "Dark mode", "Turn animations", "LAN",
                          settings_ui.FLIP_AUTO_TITLE, "@"):
            self.assertNotIn(forbidden, text)
        self.assertIn("on its own", text)

    def test_the_file_holds_kind_title_and_times_only(self) -> None:
        self.request("theme", "dark")
        text = (self.base / "data" / autonomy_log.LOG_FILE).read_text(encoding="ascii")
        data = json.loads(text)
        [item] = data["done"].values()
        self.assertEqual(set(item), {"kind", "at", "title", "undone", "failed"})
        self.assertEqual((item["kind"], item["title"]), ("settings", "Dark mode"))
        for forbidden in (str(self.base), "Home PC", ".rdp", "apps_theme", "HKCU"):
            self.assertNotIn(forbidden, text)


if __name__ == "__main__":
    unittest.main()
