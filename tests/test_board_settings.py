"""The Windows settings card in the real canvas page (plan "Jarvis changes Windows settings", part 3): board.js and
board.css drawing the "settings" frame, a real click or key posting "setting", and the page refusing what the protocol
refuses. One probe, run in a process of its own (tests/board_probe.py's "settings" case, started by
tests.test_board_lockdown._run) so QtWebEngine never starts inside the shared unittest process; the cards in it are made
by settings_ui.SettingsUi over a FakeSettings, so nothing real is reached. Every name is invented.

The rest of the card (the protocol, the builder, the controller, Now) is in tests/test_settings_ui.py.
"""

from __future__ import annotations

import unittest

from briefing_reader import snapshot_engine
from tests.test_board_lockdown import _run

REPORT: dict = {}
FAILURE: list[str] = []


def setUpModule() -> None:
    if not snapshot_engine.webengine_available():
        return
    case, report, failure = _run("settings")
    if report is None:                          # a machine that is busy: once more
        case, report, failure = _run("settings")
    if report is None:
        FAILURE.append(failure)
    else:
        REPORT.update(report)


@unittest.skipUnless(snapshot_engine.webengine_available(), "this PySide6 has no QtWebEngine 6.8+")
class SettingsCardPageTests(unittest.TestCase):
    def report(self) -> dict:
        if FAILURE:
            self.fail(f"probe settings failed: {FAILURE[0]}")
        self.assertTrue(REPORT)
        return REPORT

    def test_the_card_waits_with_its_rows_and_buttons_and_nothing_cut(self) -> None:
        report = self.report()
        self.assertTrue(report["ready"])
        self.assertEqual(report["state"], "waits")
        look = report["waits_look"]
        self.assertEqual((look["title"], look["meta"]), ("Turn animations back on", "Waits for your OK"))
        self.assertIn("st-waits", look["body"])
        self.assertEqual(report["waits_frame_class"], "frame waits needs")       # amber, like what waits on the owner
        self.assertEqual(look["bold"], ["LAN", "Menu and window animation"])
        self.assertEqual([(act["text"], act["disabled"]) for act in look["acts"]],
                         [("Make these changes", False), ("Not now", False)])
        self.assertEqual(look["cut"], 0)
        self.assertEqual(look["scroll"][0], look["scroll"][1])
        self.assertEqual([(row["what"], row["change"]) for row in report["waits_rows"]],
                         [("Animation effects", "Off→On"),
                          ("Animate windows when minimizing and maximizing", "Off→On"),
                          ("Visual effects preset", "Best performance→Custom"),
                          ("Remote Desktop (Home PC.rdp)", "Not set→LAN, menu animation on")])
        self.assertEqual(report["waits_protocol"], "waits")

    def test_a_box_is_a_real_checkbox_with_a_hit_area_of_32_px_or_more(self) -> None:
        for row in self.report()["waits_rows"]:
            self.assertEqual((row["tag"], row["role"], row["checked"], row["cls"]),
                             ("BUTTON", "checkbox", "true", "st-row ticked"))
            self.assertTrue(row["label"].startswith("st-t-"))                 # named by reference to its words
            self.assertGreaterEqual(float(row["area"][0][:-2]), 32)
            self.assertGreaterEqual(float(row["area"][1][:-2]), 32)

    def test_a_real_click_posts_the_press_and_the_page_waits_for_the_app(self) -> None:
        report = self.report()
        self.assertEqual(report["asked_tick"], [["st1", "tick:1", False]])       # ticked now: asks to untick
        self.assertEqual(report["box_after_press"], "true")                       # the page flips nothing itself
        self.assertEqual(report["unticked_rows"][0], ["st-row unticked", "false"])
        self.assertEqual(report["asked_go"], [["st1", "go", False]])
        self.assertEqual(report["asked_turn_on"], [["st1", "turn_on", False]])
        self.assertEqual(report["asked_undo"], [["st1", "undo", False]])

    def test_the_keyboard_presses_and_stays_on_its_box(self) -> None:
        report = self.report()
        self.assertEqual(report["asked_space"], [["st1", "tick:2", False]])
        self.assertEqual(report["kb_focus"], {"tag": "BUTTON", "index": 1})

    def test_make_these_changes_waits_while_nothing_is_ticked(self) -> None:
        report = self.report()
        self.assertTrue(report["go_off"]["disabled"])
        self.assertEqual(report["asked_go_off"], 0)

    def test_the_states_after_the_click(self) -> None:
        report = self.report()
        self.assertEqual(report["running_seen"], 4)
        running = report["running_look"]
        self.assertEqual((running["meta"], [act["disabled"] for act in running["acts"]]), ("Changing · 2 of 4", [True]))
        self.assertEqual([(row["cls"], row["state"]) for row in report["running_rows"]],
                         [("st-row done", "Checked"), ("st-row checking", "Checking"), ("st-row unticked", ""),
                          ("st-row unticked", "")])
        self.assertEqual([row["tag"] for row in report["running_rows"]], ["SPAN"] * 4)    # nothing to press while it runs
        done = report["done_look"]
        self.assertEqual((done["title"], done["meta"], [act["text"] for act in done["acts"]]),
                         ("Animations are back on", "Done · 4 of 4 checked", ["Undo"]))
        self.assertEqual(report["done_frame_class"], "frame")                     # no longer amber
        self.assertEqual({row["cls"] for row in report["done_rows"]}, {"st-row done"})
        partial = report["partial_look"]
        self.assertEqual((partial["meta"], [act["text"] for act in partial["acts"]]),
                         ("2 of 3 · 1 didn't stick", ["Undo", "Try the last one again"]))
        failed = report["partial_rows"][1]
        self.assertEqual((failed["cls"], failed["state"], failed["why"]),
                         ("st-row failed", "Didn't stick", "Windows didn't keep the change. Try again."))
        for look in (report["done_look"], report["partial_look"], report["undo_look"], report["flip_look"]):
            self.assertLessEqual(look["cut"], 0)

    def test_undo_that_asks_first_and_the_quiet_card(self) -> None:
        report = self.report()
        self.assertEqual(report["undo_state"], "undo_waits")
        undo = report["undo_look"]
        self.assertEqual((undo["title"], undo["meta"]), ("Undo: one changed since", "Waits for your OK"))
        self.assertEqual([(act["text"], act["disabled"]) for act in undo["acts"]],
                         [("Put back", True), ("Leave it", False)])
        self.assertEqual([(row["cls"], row["tag"]) for row in report["undo_rows"]],
                         [("st-row back", "SPAN"), ("st-row back", "SPAN"), ("st-row unticked", "BUTTON")])
        self.assertEqual({row["cls"] for row in report["undone_rows"]}, {"st-row back"})
        self.assertEqual(report["flip_state"], "flip")
        flip = report["flip_look"]
        self.assertEqual((flip["title"], flip["meta"], flip["body"]), ("Animations are off again", "Off again once this week",
                                                                       "f-body st-body st-flip"))
        self.assertEqual([act["text"] for act in flip["acts"]], ["Turn back on", "Not now"])

    def test_a_guided_card_asks_amber_with_numbered_steps_and_a_press_only_asks(self) -> None:
        report = self.report()
        self.assertEqual(report["guided_protocol"], "guided")
        self.assertEqual(report["guided_frame_class"], "frame waits needs")        # it asks for the owner's click: amber
        look = report["guided_look"]
        self.assertEqual((look["title"], look["meta"], look["body"]), ("Headphones: you pick this one", "Guided",
                                                                      "f-body st-body st-guided"))
        self.assertIn("I'll open the Sound page", look["lead"])
        self.assertEqual([(act["text"], act["disabled"]) for act in look["acts"]],
                         [("Open that page", False), ("Not now", False)])
        self.assertEqual(look["cut"], 0)
        steps = report["guided_rows"]
        self.assertEqual([(row["cls"], row["what"], row["tag"], row["role"]) for row in steps],
                         [("st-row step", "I open Settings at Sound.", "SPAN", "img"),
                          ("st-row step", "Under Output, pick your headphones.", "SPAN", "img")])
        self.assertEqual([row["label"] for row in steps], ["Step 1", "Step 2"])        # the page's own count: no box to press
        self.assertEqual(report["asked_open_page"], [["st1", "open_page", False]])
        self.assertEqual(report["opened_by_the_page"], [])                              # the page opened nothing itself

    def test_the_opened_card_the_no_recipe_card_and_the_off_limits_card(self) -> None:
        report = self.report()
        opened = report["opened_look"]
        self.assertEqual((opened["meta"], opened["body"], [act["text"] for act in opened["acts"]]),
                         ("Opened · waiting for you", "f-body st-body st-opened", ["Done"]))
        self.assertEqual(report["opened_frame_class"], "frame")                          # not amber any more
        info = report["info_look"]
        self.assertEqual((info["title"], info["meta"], info["body"]), ("Mouse pointer size", "Not in the library",
                                                                      "f-body st-body st-info"))
        self.assertEqual([(act["text"], act["disabled"]) for act in info["acts"]],
                         [("Open that page", False), ("Not now", False)])
        self.assertIn("not your words", info["note"])
        self.assertEqual([row["what"] for row in report["info_rows"]],
                         ["Settings, Accessibility, Mouse pointer and touch.", "Drag Size to the right until it suits you."])
        self.assertEqual(report["info_frame_class"], "frame")
        limit = report["limit_look"]
        self.assertEqual((limit["title"], limit["meta"], limit["body"]), ("Firewall", "Off limits", "f-body st-body st-off_limits"))
        self.assertEqual([act["text"] for act in limit["acts"]], ["Close"])               # the one button
        self.assertEqual(report["limit_rows"], [])
        self.assertIn("off limits", limit["lead"])
        self.assertEqual(report["limit_frame_class"], "frame")
        self.assertRegex(report["limit_red"], r"^true rgba?\(2\d\d, 1?\d{1,2}, \d{1,2}")      # red all through (no transition on the title)
        self.assertEqual(report["asked_close"], [["st1", "close", False]])
        for look in (opened, info, limit, report["guided_look"]):
            self.assertLessEqual(look["cut"], 0)

    def test_lively_motion_plays_on_every_kind_of_settings_card(self) -> None:
        motion = self.report()["motion"]

        def names(key: str) -> set[str]:
            return {item["name"] for item in motion[key] if item["name"]}

        self.assertLessEqual({"st-in", "st-up", "st-sheen"}, names("arrive"))            # out of a blur, the rows one by one
        self.assertLessEqual({"st-scan", "st-sheen", "breathe"}, names("steady_waits"))  # scan, shine, the glow
        breathing = {item["duration"] for item in motion["steady_waits"] if item["name"] == "breathe"}
        self.assertEqual(breathing, {1700})                                              # amber and quick while it waits
        self.assertLessEqual({"st-pop", "st-flash", "st-blink", "st-nudge"}, names("running"))
        self.assertEqual({item["duration"] for item in motion["done_steady"] if item["name"] == "breathe"}, {3000})  # green
        self.assertEqual({item["duration"] for item in motion["limit_steady"] if item["name"] == "breathe"}, {1800})  # red
        self.assertIn("st-shake", names("limit_arrive"))                                 # the red card shakes once
        self.assertNotIn("st-shake", names("arrive"))
        self.assertNotIn("st-shake", names("limit_steady"))
        for key in ("arrive", "steady_waits", "running", "done_steady", "limit_steady"):
            for item in motion[key]:                                                     # only opacity and transform move
                self.assertNotIn(item["name"], {"", "relayout"}, item)
        self.assertGreaterEqual(motion["running_views"], 2)

    def test_motion_off_leaves_nothing_running_on_a_settings_card(self) -> None:
        motion = self.report()["motion"]
        self.assertIn("motion-off", motion["off_root"].split())
        self.assertEqual(set(motion["off_cards"]), {"waits", "done", "guided", "opened", "info", "off_limits"})
        for name, card in motion["off_cards"].items():
            self.assertTrue(card["found"], name)                       # (the card is on the page, so "none" is not "no card")
            self.assertEqual((card["running"], card["infinite"], card["count"]), ([], [], 0), name)

    def test_hostile_words_stay_text(self) -> None:
        markup = self.report()["no_markup"]
        self.assertEqual(markup["pwned"], "undefined")
        self.assertFalse(markup["attrs"])
        self.assertEqual(markup["made"], 0)
        self.assertEqual(markup["what"], "<script>window.pwned=42</script>")
        self.assertEqual(markup["lead"], "<img src=x onerror=window.pwned=41> lead")
        self.assertEqual(markup["bold"], ["<img src=x onerror=window.pwned=43>"])

    def test_a_card_in_a_tile_shows_only_its_title_and_fact_and_its_buttons_work_once_it_opens(self) -> None:
        report = self.report()
        samples = report["tile_samples"]
        self.assertTrue(all(samples), samples)
        folded = [sample for sample in samples if sample["sat"]]
        self.assertTrue(folded, samples)                              # it lands in a tile at the restored window's size
        for sample in folded:                                         # never its buttons over its title
            self.assertEqual((sample["body_shown"], sample["acts_shown"], sample["head_shown"], sample["row_shown"]),
                             (False, False, False, True), sample)
            self.assertEqual((sample["title"], sample["fact"]), ("Light mode", "Waits for your OK"), sample)
        frame, row = folded[-1]["frame"], folded[-1]["row"]                # drawn in: the row fills the tile, not under it
        self.assertTrue(frame[1] <= row[1] + 1 and row[1] + row[3] <= frame[1] + frame[3] + 1, folded[-1])
        grown = report["tile_grown"]
        self.assertEqual((grown["sat"], grown["head_shown"], grown["body_shown"], grown["acts_shown"]),
                         (False, True, True, True))
        self.assertEqual(report["tile_grown_asked"], [["sx1", "not_now", False]])

    def test_the_page_refuses_what_the_protocol_refuses(self) -> None:
        report = self.report()
        self.assertEqual(report["page_refuses"], [False] * 15)
        self.assertEqual(report["protocol_refuses"], [True] * 15)
        self.assertEqual(report["bad_frames"], 0)


if __name__ == "__main__":
    unittest.main()
