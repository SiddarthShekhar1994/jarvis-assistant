"""Guided settings pages, the "not in the library" answer and the off-limits answer (plan "Jarvis changes Windows
settings", part 6): desktop.settings_guided - the local route's phrases and the near-misses that must NOT match, the
tables (every page is on guard.SETTINGS_PAGES, every off-limits area is guard.OFF_LIMITS_SETTINGS' own), the ask tally
(kinds and counts only, never a word of the owner's, written atomically) and the route through settings_recipes /
ask.routes. The cards themselves are in tests/test_settings_ui.py. Nothing here reaches the real PC.
"""

from __future__ import annotations

import ast
import json
import logging
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from briefing_reader.ask import routes
from briefing_reader.desktop import guard
from briefing_reader.desktop import settings_guided as sg
from briefing_reader.desktop import settings_recipes as sr

# Each guided recipe's own phrases: what must route to it.
GUIDED_PHRASES = {
    (sg.SOUND_OUTPUT, "headphones"): ["switch to my headphones", "Switch to headphones", "switch over to the headphones",
                                      "change to my headphones please", "use my headphones", "Jarvis, switch to headphones.",
                                      "can you switch to my headphones?", "how do I switch to headphones"],
    (sg.SOUND_OUTPUT, "speakers"): ["switch to my speakers", "go to the speakers", "use the speakers"],
    (sg.SOUND_OUTPUT, "output"): ["change sound output", "change my sound output device", "switch the audio output",
                                  "choose my audio device", "change where the sound plays"],
    (sg.NIGHT_LIGHT, "on"): ["turn on night light", "turn on the night light", "turn night light on", "enable night light",
                             "night light on", "switch on nightlight", "please turn on night light!"],
    (sg.NIGHT_LIGHT, "off"): ["turn off night light", "night light off", "disable the night light", "turn night light off"],
    (sg.DO_NOT_DISTURB, "on"): ["turn on do not disturb", "turn on don't disturb", "enable do not disturb",
                                "do not disturb on", "turn do not disturb on", "Turn on do not disturb mode"],
    (sg.DO_NOT_DISTURB, "off"): ["turn off do not disturb", "do not disturb off", "disable do not disturb",
                                 "switch off dont disturb"],
    (sg.DEFAULT_APPS, "pdf_edge"): ["open pdfs in edge", "Open PDFs in Edge", "open my pdfs in Microsoft Edge",
                                    "open pdf files with edge", "make edge open pdfs", "how do I open pdfs in edge"],
    (sg.DEFAULT_APPS, "browser"): ["change my default browser", "change the default browser", "set my default browser",
                                   "make chrome my default browser", "can you change my default browser?"],
    (sg.DEFAULT_APPS, "apps"): ["change default apps", "open default apps", "show me my default apps"],
}
# A kind of ask no recipe covers.
LIBRARY_PHRASES = {
    "display": ["change my screen resolution", "change the display resolution", "set the monitor scaling",
                "open display settings", "change the resolution", "change my refresh rate", "change the screen orientation"],
    "bluetooth": ["turn on bluetooth", "turn off bluetooth", "turn bluetooth on", "open bluetooth settings",
                  "enable bluetooth", "can you turn on bluetooth?"],
    "mouse": ["change my mouse speed", "adjust the mouse sensitivity", "open mouse settings", "turn off the touchpad"],
    "pointer": ["make my mouse pointer bigger", "make the cursor larger", "change the mouse pointer size",
                "change my cursor size"],
    "keyboard": ["open keyboard settings", "change the keyboard layout", "turn off autocorrect", "open typing settings"],
    "power": ["change the power plan", "open power settings", "change the sleep settings", "change the screen timeout",
              "change when my pc goes to sleep"],
    "storage": ["open storage settings", "turn on storage sense", "free up space", "show me my storage"],
    "wallpaper": ["how do I change my wallpaper", "change my wallpaper", "change the desktop background",
                  "can you change my desktop picture"],
    "taskbar": ["change the taskbar", "open taskbar settings", "hide the taskbar", "move the taskbar to the left",
                "change the taskbar alignment"],
    "date_time": ["change the date and time", "set my time zone", "open date and time settings", "change the clock"],
    "language": ["change the display language", "change my language", "open region settings", "change my region"],
    "printers": ["open printer settings", "add a printer", "change my default printer", "set up a new printer"],
    "app_volume": ["open the volume mixer", "change app volume", "open per app volume settings"],
    "sound": ["open sound settings", "change my sound settings", "show me the audio settings"],
    "screen_saver": ["change my screen saver", "turn on the screen saver", "open screen saver settings"],
}
# One ask per off-limits area.
OFF_LIMITS_EXAMPLES = {
    "security.defender": "turn off windows defender", "security.firewall": "turn off the firewall",
    "security.uac": "turn off uac", "security.smartscreen": "disable smartscreen", "security.bitlocker": "turn off bitlocker",
    "security.windows_update": "pause windows updates", "security.core_isolation": "turn off memory integrity",
    "security.developer_mode": "turn on developer mode", "security.execution_policy": "change the execution policy",
    "security.remote_hosting": "enable remote desktop", "security.remote_assistance": "turn on remote assistance",
    "accounts.sign_in_options": "change my sign-in options", "accounts.passwords": "change my windows password",
    "accounts.pins": "change my pin", "accounts.windows_hello": "disable windows hello",
    "accounts.users_family": "turn off parental controls", "accounts.linked_accounts": "remove my microsoft account",
    "privacy.camera": "turn off the camera", "privacy.microphone": "turn off microphone access",
    "privacy.location": "turn off location", "privacy.screen_capture": "turn on screen capture access",
    "network.wifi_passwords": "show my wifi password", "network.vpn": "turn on the vpn",
    "network.proxy": "change my proxy settings", "network.dns": "change my dns", "network.sharing": "turn on file sharing",
    "financial.payment": "change my payment methods", "financial.store_purchases": "turn off store purchases",
    "financial.wallets": "open my wallet", "admin.admin_only": "change group policy",
}
# What must NOT match: other asks, longer sentences, other meanings of the same words.
NEAR_MISSES = [
    "", "   ", "bluetooth", "night light", "do not disturb", "headphones", "default browser", "pdfs in edge",
    "turn on bluetooth for the speaker and email sam", "turn on bluetooth and then send the report",
    "change my screen resolution in the video", "open bluetooth.pdf", "open the bluetooth folder",
    "what is the best screen resolution for a monitor", "what's the default browser for work", "who has night light",
    "remind me to turn on night light at ten", "switch to my headphones tomorrow", "switch to the next meeting",
    "set a reminder to change my wallpaper", "change my display name", "change my email signature", "set the time of the meeting",
    "set a timer for ten minutes", "turn up the volume", "volume 30", "mute", "open my animations folder", "open the pdf",
    "show me my printers invoice", "change the language of this document", "set the clock for the demo", "open the payment email from bob",
    "send my password to bob", "forward the vpn invoice", "turn off the lights", "turn off my phone", "open the camera",
    "what is a firewall", "is the firewall on", "what's my location tomorrow", "find a printer near me",
    "make edge my favourite", "add a user story", "the firewall report", "x" * 130,
]


class RouteTests(unittest.TestCase):
    def test_every_guided_phrase_routes_to_its_recipe(self) -> None:
        for (recipe_id, value), phrases in GUIDED_PHRASES.items():
            for phrase in phrases:
                with self.subTest(phrase=phrase):
                    self.assertEqual(sg.guided_request(phrase), (recipe_id, value))
                    self.assertEqual(sr.settings_request(phrase), (recipe_id, value))      # the route the app asks

    def test_every_kind_of_ask_with_no_recipe_routes_to_its_kind(self) -> None:
        for kind, phrases in LIBRARY_PHRASES.items():
            for phrase in phrases:
                with self.subTest(phrase=phrase):
                    self.assertEqual(sg.guided_request(phrase), (sg.NOT_IN_LIBRARY, kind))
        self.assertEqual(set(LIBRARY_PHRASES), set(sg.LIBRARY))                              # every kind has its asks

    def test_every_off_limits_area_has_an_ask_that_routes_to_it(self) -> None:
        self.assertEqual(set(OFF_LIMITS_EXAMPLES), set(guard.OFF_LIMITS_SETTINGS))
        for area, phrase in OFF_LIMITS_EXAMPLES.items():
            with self.subTest(area=area):
                self.assertEqual(sg.guided_request(phrase), (sg.OFF_LIMITS, area))
        self.assertEqual(set(sg.OFF_LIMITS_ASKS), set(guard.OFF_LIMITS_SETTINGS))

    def test_a_secret_asked_for_is_off_limits_too(self) -> None:
        for phrase, area in (("what's my wifi password?", "network.wifi_passwords"), ("What is my pin", "accounts.pins"),
                             ("what's my windows password", "accounts.passwords")):
            self.assertEqual(sg.guided_request(phrase), (sg.OFF_LIMITS, area), phrase)

    def test_near_misses_fall_through_to_a_normal_ask(self) -> None:
        for phrase in NEAR_MISSES:
            with self.subTest(phrase=phrase[:40]):
                self.assertIsNone(sg.guided_request(phrase))

    def test_it_is_a_full_match_with_the_usual_polite_edges(self) -> None:
        for phrase in ("  TURN   ON\tBluetooth  ", "Jarvis, please turn on bluetooth.", "please turn on bluetooth please!"):
            self.assertEqual(sg.guided_request(phrase), (sg.NOT_IN_LIBRARY, "bluetooth"), phrase)
        for phrase in ("turn on bluetooth now", "so turn on bluetooth", "turn on bluetooth, then wifi", "turn on bluetooth?!"):
            self.assertIsNone(sg.guided_request(phrase), phrase)

    def test_what_is_not_text_is_nothing(self) -> None:
        for value in (None, 7, b"turn on bluetooth", ["turn on bluetooth"], {}):
            self.assertIsNone(sg.guided_request(value))                                       # type: ignore[arg-type]

    def test_the_camera_the_app_is_not_a_settings_ask(self) -> None:
        self.assertIsNone(sg.guided_request("open the camera"))
        self.assertIsNone(sg.guided_request("open camera"))
        self.assertIsNotNone(sg.guided_request("turn off the camera"))

    def test_the_recipes_own_phrases_are_not_taken(self) -> None:
        """The part 1-4 routes come first and keep their answers (an animation, dark mode, file extensions, keep awake)."""
        for phrase, asked in (("turn animations back on", (sr.ANIMATIONS, "on")), ("dark mode", (sr.DARK_MODE, "dark")),
                              ("show file extensions", (sr.FILE_EXTENSIONS, "show")),
                              ("keep the pc awake for 3 hours", (sr.KEEP_AWAKE, "3")),
                              ("show hidden files", (sr.HIDDEN_FILES, "show"))):
            self.assertEqual(sr.settings_request(phrase), asked)
            self.assertIsNone(sg.guided_request(phrase))

    def test_ask_routes_gives_them_the_setting_route(self) -> None:
        flags = routes.RouteFlags()
        for phrase, recipe_id, value in (("turn on night light", sg.NIGHT_LIGHT, "on"),
                                         ("change my screen resolution", sg.NOT_IN_LIBRARY, "display"),
                                         ("turn off the firewall", sg.OFF_LIMITS, "security.firewall")):
            found = routes.route(phrase, flags)
            self.assertEqual((found.kind, found.payload, found.part), (routes.ROUTE_SETTING, recipe_id, value))
        for phrase in NEAR_MISSES[:20]:
            self.assertEqual(routes.route(phrase, flags), routes.NO_ROUTE, phrase)
        # even with the desktop route on, "open bluetooth settings" is a settings ask (the desktop planner could never open it)
        found = routes.route("open bluetooth settings", routes.RouteFlags(desktop=True))
        self.assertEqual((found.kind, found.part), (routes.ROUTE_SETTING, "bluetooth"))

    def test_the_route_ids_are_not_recipes(self) -> None:
        self.assertEqual(set(sg.ROUTE_IDS) & set(sr.RECIPES), set())
        self.assertEqual(set(sg.ROUTE_IDS), {sg.SOUND_OUTPUT, sg.NIGHT_LIGHT, sg.DO_NOT_DISTURB, sg.DEFAULT_APPS,
                                            sg.NOT_IN_LIBRARY, sg.OFF_LIMITS})
        for recipe_id in sg.ROUTE_IDS:
            with self.assertRaises(ValueError), self.assertLogs("briefing_reader.desktop.settings_recipes", "WARNING"):
                sr.SettingsControl(lambda: None, "journal").propose(recipe_id, "on")         # type: ignore[arg-type, return-value]


class TableTests(unittest.TestCase):
    def test_every_page_a_card_can_open_is_on_the_fixed_list(self) -> None:
        pages = {words.page for values in sg.GUIDED_RECIPES.values() for words in values.values()}
        pages |= {kind.page for kind in sg.LIBRARY.values() if kind.page}
        self.assertLessEqual(pages, set(guard.SETTINGS_PAGES))
        self.assertEqual(pages, set(guard.SETTINGS_PAGES))                      # ... and no page of the list is unused
        for page in pages:
            self.assertEqual(guard.settings_page_problem(page), "", page)

    def test_the_words_fit_the_card(self) -> None:
        cards = [(words.title, words.lead, words.steps) for values in sg.GUIDED_RECIPES.values() for words in values.values()]
        cards += [(kind.title, "", kind.steps) for kind in sg.LIBRARY.values()]
        for title, lead, steps in cards:
            with self.subTest(title=title):
                self.assertTrue(title.strip() and len(title) <= 60)
                self.assertLessEqual(len(lead), 200)
                self.assertTrue(1 <= len(steps) <= 6)
                for step in steps:
                    self.assertTrue(step.strip() and len(step) <= 160, step)

    def test_do_not_disturb_is_the_one_read_back_and_uses_the_notifications_page(self) -> None:
        for recipe_id, values in sg.GUIDED_RECIPES.items():
            for value, words in values.items():
                self.assertEqual(words.read_back, recipe_id == sg.DO_NOT_DISTURB, (recipe_id, value))
        for words in sg.GUIDED_RECIPES[sg.DO_NOT_DISTURB].values():
            self.assertEqual(words.page, "notifications")
            self.assertEqual(guard.settings_page_uri(words.page), guard.DND_OPENER_URI)
        self.assertEqual(sg.GUIDED_RECIPES[sg.NIGHT_LIGHT]["on"].page, "nightlight")
        self.assertEqual(sg.GUIDED_RECIPES[sg.SOUND_OUTPUT]["headphones"].page, "sound")
        self.assertEqual(sg.GUIDED_RECIPES[sg.DEFAULT_APPS]["pdf_edge"].page, "defaultapps")

    def test_a_kind_can_have_no_page_and_then_it_is_steps_only(self) -> None:
        self.assertEqual(sg.LIBRARY["screen_saver"].page, "")
        self.assertTrue(sg.LIBRARY["screen_saver"].steps)
        self.assertTrue(all(kind.page for name, kind in sg.LIBRARY.items() if name != "screen_saver"))

    def test_every_off_limits_area_has_its_words(self) -> None:
        for area in guard.OFF_LIMITS_SETTINGS:
            words = sg.off_limits_words(area)
            self.assertIsNotNone(words, area)
            title, where = words                                                               # type: ignore[misc]
            self.assertTrue(title.strip() and len(title) <= 60 and where.strip(), area)
        self.assertIsNone(sg.off_limits_words("security.nothing"))
        self.assertIsNone(sg.off_limits_words(None))
        self.assertIn("off limits", sg.OFF_LIMITS_LEAD)

    def test_the_lookups_take_only_what_is_in_the_tables(self) -> None:
        self.assertIsNotNone(sg.guided_words(sg.NIGHT_LIGHT, "on"))
        for recipe_id, value in ((sg.NIGHT_LIGHT, "maybe"), ("night", "on"), (None, "on"), (sg.NIGHT_LIGHT, None), ("", "")):
            self.assertIsNone(sg.guided_words(recipe_id, value))
        self.assertIsNone(sg.library_kind("registry"))
        self.assertIsNone(sg.library_kind(None))


class TallyTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = sg.tally_path(self.folder)

    def test_the_path_is_in_the_data_folder_next_to_the_flip_count(self) -> None:
        self.assertEqual(self.path, self.folder / "desktop" / "settings_asks.json")

    def test_kinds_are_counted_and_kept(self) -> None:
        tally = sg.AskTally(self.path)
        self.assertEqual(tally.counts(), {})
        self.assertEqual(tally.count("pointer"), 1)
        self.assertEqual(tally.count("pointer"), 2)
        self.assertEqual(tally.count("off_limits:network.vpn"), 1)
        self.assertEqual(tally.counts(), {"pointer": 2, "off_limits:network.vpn": 1})
        self.assertEqual(json.loads(self.path.read_text(encoding="ascii")),
                         {"v": 1, "kinds": {"off_limits:network.vpn": 1, "pointer": 2}})
        self.assertEqual(sg.AskTally(self.path).counts(), {"pointer": 2, "off_limits:network.vpn": 1})   # after a restart

    def test_the_file_never_holds_a_word_the_owner_said(self) -> None:
        tally = sg.AskTally(self.path)
        said = "change my screen resolution to something nicer"
        route = sg.guided_request("change my screen resolution")
        self.assertEqual(route, (sg.NOT_IN_LIBRARY, "display"))
        tally.count(sg.tally_kind(*route))                                                   # type: ignore[misc]
        for words in (said, "my password is hunter2", "off_limits:my.secret", "off_limits:", "", "display ", "DISPLAY", None, 7,
                      ["display"], "pointer\n", "../x"):
            self.assertEqual(tally.count(words), 0, words)                                   # not a kind: not counted
        raw = self.path.read_text(encoding="ascii")
        for word in ("resolution", "nicer", "hunter2", "password", "secret"):
            self.assertNotIn(word, raw)
        self.assertEqual(set(json.loads(raw)["kinds"]), {"display"})
        self.assertEqual(tally.counts(), {"display": 1})

    def test_the_kind_of_a_route_is_its_name_only(self) -> None:
        self.assertEqual(sg.tally_kind(sg.NOT_IN_LIBRARY, "pointer"), "pointer")
        self.assertEqual(sg.tally_kind(sg.OFF_LIMITS, "security.firewall"), "off_limits:security.firewall")
        for route, value in ((sg.NOT_IN_LIBRARY, "nonsense"), (sg.OFF_LIMITS, "nonsense"), (sg.NIGHT_LIGHT, "on"),
                             (sg.DO_NOT_DISTURB, "on"), (None, None), ("x", "y"), (sg.OFF_LIMITS, None)):
            self.assertEqual(sg.tally_kind(route, value), "")

    def test_what_the_file_holds_that_is_not_a_kind_is_dropped_on_load(self) -> None:
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({"v": 1, "kinds": {
            "display": 3, "turn on bluetooth for sam": 9, "off_limits:network.vpn": 2, "pointer": "x", "wallpaper": -1,
            "taskbar": True, "storage": 10 ** 9, "off_limits:made.up": 1}}), encoding="ascii")
        self.assertEqual(sg.AskTally(self.path).counts(), {"display": 3, "off_limits:network.vpn": 2})

    def test_a_broken_file_starts_again(self) -> None:
        self.path.parent.mkdir(parents=True)
        for content in (b"", b"not json", b"[]", b'{"kinds": 5}', b'{"kinds": []}', b"\xff\xfe\x00", b"{" * 5000):
            self.path.write_bytes(content)
            self.assertEqual(sg.AskTally(self.path).counts(), {}, content[:10])

    def test_it_is_written_whole_and_no_temporary_file_is_left(self) -> None:
        tally = sg.AskTally(self.path)
        replaced: list[tuple[str, str]] = []
        real = os.replace

        def spy(source: str, target: str) -> None:
            replaced.append((str(source), str(target)))
            self.assertTrue(Path(source).read_text(encoding="ascii").endswith("\n"))      # whole before it is put in place
            real(source, target)

        with mock.patch.object(os, "replace", spy):
            tally.count("display")
        self.assertEqual(len(replaced), 1)
        self.assertEqual(Path(replaced[0][1]), self.path)
        self.assertEqual([item.name for item in self.path.parent.iterdir()], ["settings_asks.json"])

    def test_a_file_that_cannot_be_written_is_logged_by_type_and_the_count_still_goes_up(self) -> None:
        tally = sg.AskTally(self.path)
        with mock.patch.object(os, "replace", side_effect=PermissionError("C:\\Users\\Owner\\secret")):
            with self.assertLogs("briefing_reader.desktop.settings_guided", "WARNING") as logs:
                self.assertEqual(tally.count("display"), 1)
        self.assertNotIn("secret", "\n".join(logs.output))
        self.assertIn("PermissionError", "\n".join(logs.output))
        self.assertEqual([item.name for item in self.path.parent.iterdir()], [])           # the temporary file is cleaned up

    def test_the_log_line_is_the_kind_and_the_count_only(self) -> None:
        tally = sg.AskTally(self.path)
        with self.assertLogs("briefing_reader.desktop.settings_guided", logging.INFO) as logs:
            tally.count("pointer")
        self.assertEqual(logs.output, ["INFO:briefing_reader.desktop.settings_guided:settings: an ask with no recipe, "
                                       "kind=pointer count=1"])
        self.assertNotIn(str(self.folder), repr(tally))


class SourceTests(unittest.TestCase):
    def test_the_module_only_reads_text_and_writes_its_own_count_file(self) -> None:
        source = Path(sg.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)} | {
            alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        banned = ("validate", "winreg", "subprocess", "ctypes", "settings_recipes")
        self.assertFalse({name for name in imported if name and any(word in name for word in banned)})
        self.assertNotRegex(source, r"HKEY_|winreg|subprocess|os\.system|ShellExecute|ms-settings")      # the list is guard's
        self.assertEqual(sorted(set(re.findall(r"\bos\.(\w+)", source))), ["replace"])
        self.assertNotRegex(source, r"\.\./|\\\\Users")
        self.assertEqual(sg.OPEN_LABEL, "Open that page")


if __name__ == "__main__":
    unittest.main()
