"""Loosely worded settings asks (desktop.settings_pick): the gate, the answer check, the locked-down picker run and the
route. Every value is invented; no claude.exe is ever started (tests.ask_fakes.FakeRunner)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from briefing_reader.ask.routes import ROUTE_SETTING, RouteFlags, route
from briefing_reader.config import AskConfig
from briefing_reader.desktop import guard
from briefing_reader.desktop import settings_guided as sg
from briefing_reader.desktop import settings_pick as sp
from briefing_reader.desktop import settings_recipes as sr
from tests.ask_fakes import FakeRunner, fake_exe, plan_stream

FUZZY = ("my screen is too bright", "make it stop going to sleep", "I can't see file types", "the screen is too dim",
         "switch to dark mode please", "stop apps that start with windows", "free up disk space",
         "sound won't come out of my headphones", "keep the PC awake while I'm out")
NOT_SETTINGS = ("remind me to sleep at 10", "what's the weather", "make a pitch deck for my startup",
                "make a dark chocolate cake", "send an email about the screen", "play some music", "open my notes",
                "code: make the screen brighter in my app", "", "x" * 130, "summarise my inbox")


class GateTests(unittest.TestCase):
    def test_the_owners_examples_and_kin_go_to_the_picker(self) -> None:
        for text in FUZZY:
            with self.subTest(text=text):
                self.assertTrue(sp.sounds_like_setting(text))

    def test_other_work_never_goes_to_the_picker(self) -> None:
        for text in NOT_SETTINGS + (None, 7):
            with self.subTest(text=text):
                self.assertFalse(sp.sounds_like_setting(text))

    def test_the_route_sends_pick_and_the_strict_routes_come_first(self) -> None:
        flags = RouteFlags()
        for text in FUZZY[:3]:
            with self.subTest(text=text):
                found = route(text, flags)
                self.assertEqual((found.kind, found.payload, found.part), (ROUTE_SETTING, sp.PICK, ""))
        strict = route("turn animations back on", flags)
        self.assertEqual((strict.kind, strict.payload), (ROUTE_SETTING, sr.ANIMATIONS))
        self.assertNotEqual(route("what's the weather", flags).kind, ROUTE_SETTING)


class AnswerTests(unittest.TestCase):
    def test_the_schema_is_the_library_and_none(self) -> None:
        schema = json.loads(sp.schema_text())
        self.assertEqual(schema["properties"]["pick"]["enum"], [*sp.PICK_IDS, sp.NONE])
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(set(sp.PICK_IDS), set(sr.RECIPE_VALUES) | set(sg.GUIDED_RECIPES) | set(sg.LIBRARY))
        for area in guard.OFF_LIMITS_SETTINGS:
            self.assertNotIn(area, sp.PICK_IDS)
        self.assertNotIn(sg.OFF_LIMITS, sp.PICK_IDS)

    def test_the_prompt_names_every_id(self) -> None:
        text = sp.PROMPT_FILE.read_text(encoding="utf-8")
        for pick in sp.PICK_IDS:
            with self.subTest(pick=pick):
                self.assertIn(pick, text)

    def test_the_answer_is_checked_again(self) -> None:
        cases = [
            ({"pick": "brightness", "value": "down"}, ("brightness", "down")),
            ({"pick": "keep_awake", "value": "2"}, ("keep_awake", "2")),
            ({"pick": "night_light", "value": "on"}, ("night_light", "on")),
            ({"pick": "display", "value": ""}, (sg.NOT_IN_LIBRARY, "display")),
            ({"pick": "none", "value": ""}, (sp.NONE, "")),
            ({"pick": "brightness", "value": "max"}, (sp.NONE, "")),
            ({"pick": "night_light", "value": "dim"}, (sp.NONE, "")),
            ({"pick": "registry", "value": "x"}, (sp.NONE, "")),
            ({"pick": "brightness", "value": "down", "steps": "x"}, (sp.NONE, "")),
            ({"pick": "brightness"}, (sp.NONE, "")),
            ({"pick": 3, "value": "down"}, (sp.NONE, "")),
            ([], (sp.NONE, "")),
            (None, (sp.NONE, "")),
        ]
        for data, expected in cases:
            with self.subTest(data=data):
                self.assertEqual(sp.read_pick(data), expected)


class PickerTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def picker(self, runner: FakeRunner) -> sp.SettingsPicker:
        return sp.SettingsPicker(AskConfig(), self.root / "data", runner=runner, environ={},
                                 locate=lambda env: fake_exe(self.root))

    def test_the_run_is_locked_down_and_only_picks(self) -> None:
        runner = FakeRunner(plan_stream({"pick": "brightness", "value": "down"}))
        with self.assertLogs("briefing_reader.desktop.settings_pick", "INFO") as logs:
            picked = self.picker(runner).pick("my screen is <too> bright")
        self.assertEqual(picked, ("brightness", "down"))
        started = runner.started[0]
        argv = started.argv
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertEqual(Path(argv[argv.index("--system-prompt-file") + 1]), sp.PROMPT_FILE)
        self.assertEqual(json.loads(argv[argv.index("--json-schema") + 1]), json.loads(sp.schema_text()))
        self.assertIn("--no-session-persistence", argv)
        self.assertEqual(started.cwd, self.root / "data" / sp.WORK_FOLDER)
        self.assertEqual(started.env.get("DISABLE_TELEMETRY"), "1")
        self.assertEqual(started.stdin, "<request>my screen is (too) bright</request>")
        text = " ".join(logs.output)
        self.assertIn("chose a recipe", text)
        self.assertNotIn("bright", text)

    def test_an_answer_outside_the_library_is_none(self) -> None:
        runner = FakeRunner(plan_stream({"pick": "brightness", "value": "max"}))
        self.assertEqual(self.picker(runner).pick("my screen is too bright"), (sp.NONE, ""))

    def test_a_signed_out_cli_never_starts(self) -> None:
        runner = FakeRunner(auth=json.dumps({"loggedIn": False}))
        self.assertEqual(self.picker(runner).pick("my screen is too bright"), (sp.NONE, ""))
        self.assertEqual(runner.started, [])

    def test_the_repr_has_nothing(self) -> None:
        self.assertEqual(repr(self.picker(FakeRunner())), "SettingsPicker()")


if __name__ == "__main__":
    unittest.main()
