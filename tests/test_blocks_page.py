"""The briefing blocks' page with the real web engine (PLAN-blocks part A). Each case runs in a process of its own
(tests/blocks_probe.py), as the board's do (tests/test_board_lockdown.py), so QtWebEngine never starts inside the shared
unittest process: offscreen, with Chromium's proxy at a dead address (nothing can reach the network whatever happens).

What it proves: the page is up soon after the engine starts and takes what Python sent before it was ready; parts whose
strings are markup render as text and load nothing; open / fill / acts / rest do what the mock does (the block opens with a
beam, glows with its Reading tag, its row fills, the buttons come in, a finished block dims, the question is amber and
waits, rest shows every block whole with its buttons and the progress strip done); a button posts its part, row, act and
the row's token, "Full text" asks for the full text, and a forged request on a second channel is dropped with its reason;
script running in the page itself can't get out by any way it tries; motion "off" shows the end state at once with no beam;
and the whole app's BRIEFING screen (fake player signals, no sound) shows the page mid-reading and at rest, with a
screenshot of each. Part B: the app on the desktop HUD with "pull up my briefing" said to Ask - the page in the column window
folds a part to a strip as the next one opens, keeps the question and the top items open at the end, opens a strip on a click,
asks to close on its Close button and on Esc - with a screenshot mid-reading and at rest. Skipped when this PySide6 has no
QtWebEngine 6.8+."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from briefing_reader import snapshot_engine, snapshots

PROBE = Path(__file__).with_name("blocks_probe.py")
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CASES = ("page", "shots", "canvas", "hud", "orb", "trace")
REPORTS: dict[str, dict] = {}
FAILURES: dict[str, str] = {}
SHOTS = tempfile.TemporaryDirectory()
NETWORK_TRIES = ("fetch_http", "fetch_https", "fetch_lan", "fetch_loopback", "xhr_http", "xhr_lan", "websocket",
                 "image_http", "image_https", "image_lan", "image_file", "image_task", "css_remote",
                 "css_outside_allowlist", "font_remote")
HOSTILE = ("<img src=http://example.com/x.png onerror=window.pwned=1><script>window.pwned=2</script> "
           "javascript:window.pwned=3")


def _run(case: str) -> tuple[str, dict | None, str]:
    env = {key: value for key, value in os.environ.items() if key not in ("QTWEBENGINE_DISABLE_SANDBOX",
                                                                          "QTWEBENGINE_CHROMIUM_FLAGS")}
    env.update(QT_QPA_PLATFORM="offscreen", JARVIS_DESKTOP_TEST_GUARD="1", PYTHONIOENCODING="utf-8")
    env["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(snapshots.OFFLINE_FLAGS)
    env.pop("QT_SCALE_FACTOR", None)
    try:
        done = subprocess.run([sys.executable, "-B", str(PROBE), case, SHOTS.name], cwd=PROJECT_ROOT, env=env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=150)
    except subprocess.TimeoutExpired:
        return case, None, "the probe did not finish within 150 s"
    lines = [line for line in done.stdout.splitlines() if line.startswith("{")]
    if done.returncode != 0 or not lines:
        tail = "\n".join(line for line in done.stderr.splitlines() if "gpu_channel_manager" not in line)[-2000:]
        return case, None, f"rc={done.returncode}\n{tail}"
    return case, json.loads(lines[-1]), ""


def setUpModule() -> None:
    if not snapshot_engine.webengine_available():
        return
    with ThreadPoolExecutor(max_workers=len(CASES)) as pool:
        for case, report, failure in pool.map(_run, CASES):
            if report is not None:
                REPORTS[case] = report
            else:
                FAILURES[case] = failure
    for case in list(FAILURES):                # a machine busy with the whole suite: once more, alone
        case, report, failure = _run(case)
        if report is not None:
            REPORTS[case] = report
            del FAILURES[case]
        else:
            FAILURES[case] = failure


def tearDownModule() -> None:
    SHOTS.cleanup()


@unittest.skipUnless(snapshot_engine.webengine_available(), "this PySide6 has no QtWebEngine 6.8+")
class BlocksProbeCase(unittest.TestCase):
    def report(self, case: str) -> dict:
        if case in FAILURES:
            self.fail(f"probe {case} failed: {FAILURES[case]}")
        self.assertIn(case, REPORTS)
        report = REPORTS[case]
        self.assertEqual(report["platform"], "offscreen")
        self.assertTrue(report["registered"], "jarvis-board: is registered before the QApplication")
        self.assertTrue(report["webengine_flags_offline"], "Chromium runs with the dead proxy in tests")
        self.assertTrue(report["motion_flag_in_engine"])
        self.assertEqual(report["inherited_flags_judged"], "")
        self.assertEqual(report["children_end"], 0, "no Chromium process is left")
        self.assertFalse(report["profile_warning"], "the profile always goes after its page")
        return report


class PageTests(BlocksProbeCase):
    def test_the_page_is_up_and_takes_what_was_sent_before_it_was(self) -> None:
        report = self.report("page")
        self.assertTrue(report["queued_before_ready"])
        self.assertTrue(report["ready"])
        self.assertLess(report["ready_s"], 15)
        loaded = report["loaded"]
        self.assertEqual((loaded["blocks"], loaded["segs"], loaded["open"], loaded["live"]), (5, 5, 0, 0))
        self.assertEqual(loaded["state"], "Briefing // Starting")

    def test_markup_in_a_row_is_text_and_loads_nothing(self) -> None:
        report = self.report("page")
        loaded = report["loaded"]
        self.assertEqual(loaded["hostile_row"], HOSTILE)
        self.assertEqual(loaded["hostile_sub"], HOSTILE)
        self.assertEqual(report["expected_hostile"], HOSTILE)
        self.assertEqual((loaded["imgs"], loaded["anchors"], loaded["pwned"]), (0, 0, "undefined"))
        self.assertEqual(loaded["scripts"], 2)                         # blocks.js and qwebchannel.js, nothing else
        for state in ("loaded", "mid", "second", "question", "rest"):
            self.assertEqual(report[state]["pwned"], "undefined", state)

    def test_a_part_opens_a_row_fills_the_buttons_come_in_and_a_finished_block_dims(self) -> None:
        report = self.report("page")
        mid = report["mid"]
        self.assertEqual((mid["open"], mid["live"], mid["rows_on"], mid["now"], mid["seg_live"]), (1, 1, 1, 1, 1))
        self.assertEqual(mid["headings"][0], "Three things today")
        self.assertEqual(mid["state"], "Briefing // Reading Top items")
        self.assertEqual(mid["acts"], 0)
        self.assertGreaterEqual(report["beams_seen"], 1)               # the beam from the orb
        second = report["second"]
        self.assertEqual((second["open"], second["live"], second["read"], second["seg_done"]), (2, 1, 1, 1))
        self.assertGreaterEqual(second["acts"], 1)
        self.assertGreaterEqual(second["shown_buttons"], 1)
        self.assertEqual((second["days_dropped"], second["count"]), (1, "4"))   # the week's number counts up to four
        self.assertEqual(second["headings"][:2], ["Three things today", "Four deadlines"])

    def test_the_question_is_amber_and_waits(self) -> None:
        report = self.report("page")
        question = report["question"]
        self.assertEqual((question["waits"], question["open"], question["read"]), (1, 3, 2))
        self.assertEqual(question["headings"][3], "Is this important?")

    def test_rest_shows_every_block_whole_with_its_buttons(self) -> None:
        rest = self.report("page")["rest"]
        self.assertEqual((rest["open"], rest["acts"], rest["live"], rest["read"], rest["seg_done"]), (5, 5, 0, 0, 5))
        self.assertEqual(rest["ops_on"], 2)
        self.assertEqual(rest["rows_on"], 5)
        self.assertEqual(rest["headings"], ["Three things today", "Four deadlines", "Two opportunities",
                                            "Is this important?", "Newsletters, in short"])
        self.assertEqual(rest["state"], "Briefing // Done · 1 question waits")
        self.assertEqual(rest["count"], "4")
        self.assertEqual(rest["shown_buttons"], rest["buttons"] - 2)    # every block button; the strip's own two are Full text + Close (hud)
        self.assertEqual(rest["waits"], 1)

    def test_a_button_posts_its_part_row_act_and_token_and_nothing_else(self) -> None:
        report = self.report("page")
        self.assertEqual(report["seen"], [
            ["ready"], ["act", "items", 0, "open", "a1b2c3d4"], ["act", "opps", 0, "open_all", "cafebabe"],
            ["act", "week", 0, "open_week", "deadbeef"], ["act", "ask", 0, "not_important", "abcdef01"], ["full"]])

    def test_a_forged_request_is_dropped_with_its_reason(self) -> None:
        report = self.report("page")
        self.assertEqual(report["seen_after_forged"], report["seen"])   # none of the forged ones reached the app
        counts = report["counts"]
        for reason in ("part", "row", "act", "token"):
            self.assertEqual(counts.get(f"dropped:{reason}"), 1, reason)
        self.assertEqual(counts.get("dropped:kind"), 2)
        self.assertEqual(counts.get("refused:delete"), 1)               # bridge.deleteLater() is refused
        builtin = {"deleteLater", "deleteLater()", "post", "post(QString,QString)", "propertyUpdate", "signalEmitted",
                   "unwrapProperties", "unwrapQObject"}
        self.assertEqual(set(report["bridge_methods"].split("|")), builtin)   # one slot of ours: post

    def test_every_way_out_fails(self) -> None:
        report = self.report("page")
        results = report["attempts"]["results"]
        for name in NETWORK_TRIES:
            self.assertNotRegex(results.get(name, "missing"), r"^(resolved|loaded|open|position)", name)
        self.assertEqual(results["window_open"], "null")
        self.assertEqual(results["base"], "jarvis-board://board/blocks.html")
        self.assertEqual(report["url_in_page"], "jarvis-board://board/blocks.html")
        self.assertEqual(report["blocks_after_attempts"], 5)
        self.assertGreaterEqual(report["counts_end"].get("refused:navigation", 0), 1)    # its own navigations refused
        self.assertEqual(report["counts_end"].get("allowed:other", 0), 0)

    def test_motion_off_plays_the_end_state_at_once(self) -> None:
        off = self.report("page")["off"]
        self.assertEqual(off["html_class"], "motion-off")
        self.assertEqual(off["beams"], 0)
        self.assertEqual(off["heading"], "Three things today")
        self.assertEqual((off["look"]["open"], off["look"]["rows_on"]), (1, 1))


class ScreenTests(BlocksProbeCase):
    def test_the_briefing_screen_shows_the_page_mid_reading_and_at_rest(self) -> None:
        report = self.report("shots")
        self.assertEqual(report["views"], 1)
        self.assertTrue(report["ready"])
        self.assertTrue(report["blocks_shown"])
        mid = report["mid_state"]
        self.assertEqual((mid["open"], mid["live"]), (1, 1))
        self.assertGreaterEqual(mid["on"], 1)                          # a row filling
        rest = report["rest_state"]
        self.assertEqual((rest["open"], rest["acts"], rest["live"]), (5, 5, 0))
        self.assertEqual(rest["state"], "Briefing // Done · 1 question waits")
        self.assertEqual(report["shots"], ["briefing-blocks-reading.png", "briefing-blocks-rest.png"])
        for name in report["shots"]:
            self.assertGreater((Path(SHOTS.name) / name).stat().st_size, 10_000, name)


class CanvasTests(BlocksProbeCase):
    """The app in its canvas mode ([look] board = true: the full-black Home; the BRIEFING screen opens over it)."""

    def test_the_parts_lie_like_the_mock_and_size_to_their_content(self) -> None:
        report = self.report("canvas")
        self.assertTrue(report["canvas_on"])
        self.assertTrue(report["blocks_shown"])
        rest = report["rest_1920"]
        items, week, opps, ask, news = (rest[name] for name in ("items", "week", "opps", "ask", "news"))
        self.assertEqual(items["t"], week["t"])                       # row 1: items | week ...
        self.assertGreaterEqual(week["l"], items["r"])
        self.assertLess(items["r"] - items["l"], week["r"] - week["l"])   # ... 4 / 6 of ten columns
        self.assertGreater(opps["t"], items["b"])                    # row 2: opportunities | question over newsletters
        self.assertGreaterEqual(ask["l"], opps["r"])
        self.assertEqual(ask["l"], news["l"])
        self.assertGreater(news["t"], ask["b"])
        self.assertAlmostEqual(opps["r"] - opps["l"], ask["r"] - ask["l"], delta=14)    # 5 / 5
        self.assertTrue(all(height < 80 for height in rest["item_rows"]), rest["item_rows"])   # packed, not spread
        self.assertLess(week["b"] - week["t"], 270)                   # the week strip a modest, fixed height
        self.assertIn("items items items items week", rest["areas"])

    def test_two_parts_are_open_mid_reading(self) -> None:
        mid = self.report("canvas")["mid"]
        self.assertEqual(mid["open"], 2)
        self.assertGreaterEqual(mid["on"], 2)

    def test_all_five_parts_fit_without_scrolling_at_1920x1080_and_1536x864(self) -> None:
        report = self.report("canvas")
        for name in ("rest_1920", "rest_1536"):
            rest = report[name]
            self.assertEqual(rest["open"], 5, name)
            self.assertLessEqual(rest["scroll"], rest["client"] + 1, name)

    def test_the_canvas_screenshots_were_taken(self) -> None:
        report = self.report("canvas")
        self.assertEqual(report["shots"], ["blocks-canvas-reading.png", "blocks-canvas-rest-1536.png",
                                           "blocks-canvas-rest.png"])
        for name in report["shots"]:
            self.assertGreater((Path(SHOTS.name) / name).stat().st_size, 10_000, name)


class HudTests(BlocksProbeCase):
    """Part B: the app on the desktop HUD, "pull up my briefing" said to Ask; the real page in the column window."""

    def blocks(self, state: dict) -> list[dict]:
        return [state["blocks"][str(i)] for i in range(5)]

    def test_the_column_is_a_solid_window_on_the_right_with_its_own_page(self) -> None:
        report = self.report("hud")
        self.assertTrue(report["entered"])
        self.assertTrue(report["window_hidden"])                      # Jarvis is on the HUD: the window is away
        self.assertEqual(report["views"], 2)                          # the BRIEFING screen's page and the column's
        self.assertTrue(report["column_up"])
        self.assertTrue(report["ready"])
        self.assertEqual(report["room"], [1356, 16, 540, 1008])            # 24 px in from the right, 16 from the top: its most
        self.assertEqual(report["column_start"], [1356, 16, 540, 84])      # until the page says what it holds: the header only
        self.assertTrue(report["solid"])
        self.assertFalse(report["translucent"])                       # never a layered window that can go blank
        self.assertEqual(report["starts"], [[0]])                     # the rundown section, as the tab's Play starts it

    def test_the_page_changes_to_the_column_look(self) -> None:
        mid = self.report("hud")["mid"]
        self.assertEqual(mid["html"], "motion-lively layout-hud")
        self.assertEqual(mid["bg"], "rgb(2, 8, 11)")                  # the page paints its own dark backdrop
        self.assertEqual(mid["segs_display"], "none")                 # no progress strip
        self.assertEqual(dict(mid["buttons"]), {"Full text": "none", "Close": "block"})
        self.assertEqual(mid["width"], 540)
        self.assertLessEqual(mid["scroll"], mid["client"] + 1)

    def test_a_read_part_folds_to_a_strip_and_the_part_being_read_is_full(self) -> None:
        report = self.report("hud")
        items, week, opps, ask, news = self.blocks(report["mid"])
        for strip in (items, week):
            self.assertTrue(strip["mini"] and strip["read"] and strip["here"], strip)
            self.assertLessEqual(strip["h"], 60)
            self.assertEqual((strip["role"], strip["expanded"]), ("button", "false"))     # a keyboard can open it
        self.assertTrue(opps["live"] and not opps["mini"] and opps["h"] > 90, opps)       # open, and as tall as what shows
        self.assertFalse(ask["here"] or news["here"])                 # not yet read: they take no room
        self.assertEqual(report["mid"]["state"], "Briefing // Reading Opportunities")
        self.assertEqual(report["caption_mid"], "Fabrikam's data role closes soon.")   # the HUD's own caption line

    def test_the_window_is_fitted_to_the_content_and_the_desktop_shows_below_it(self) -> None:
        report = self.report("hud")
        room = report["room"]
        mid, rest, opened = report["column_mid"], report["column_rest"], report["column_after_click"]
        for rect in (mid, rest, opened):
            self.assertEqual(rect[:3], room[:3])                      # the top stays at 16 px, the width and the place do not move
        self.assertEqual(mid[3], report["mid"]["height"])             # the page is as tall as its window
        self.assertLess(mid[3], 450)                                  # two strips and the block being read: not a slab
        self.assertLess(mid[3], rest[3])                              # more shows at the end ...
        self.assertLess(rest[3], room[3] - 100)                       # ... and the desktop still shows below it
        self.assertEqual(rest[3], report["rest"]["height"])
        self.assertEqual(opened[3], room[3])                          # a click opens a block: past the most, it fills the place
        self.assertGreater(report["sizes"], 5)                        # the page reported at the changes (open, fold, fill, end)
        self.assertLess(report["sizes"], 120)                         # ... a few a second, not a flood

    def test_an_open_block_is_only_as_tall_as_what_has_been_said(self) -> None:
        report = self.report("hud")
        opps = report["mid"]["blocks"]["2"]
        self.assertTrue(opps["live"])
        self.assertLess(opps["h"], 140)                               # its first card only: the second takes no room yet

    def test_the_end_keeps_the_question_and_the_top_items_open_with_their_buttons(self) -> None:
        report = self.report("hud")
        items, week, opps, ask, news = self.blocks(report["rest"])
        self.assertTrue(all(block["acts"] for block in (items, week, opps, ask, news)))
        for open_block in (items, ask):
            self.assertFalse(open_block["mini"], open_block)
            self.assertGreater(open_block["h"], 100)
        for strip in (week, opps, news):
            self.assertTrue(strip["mini"] and strip["read"], strip)
            self.assertLessEqual(strip["h"], 60)
        self.assertEqual(report["rest"]["state"], "Briefing // Done \u00b7 1 question waits")
        self.assertEqual(report["caption_rest"], "On your desktop, sir.")

    def test_a_click_on_a_strip_opens_it(self) -> None:
        report = self.report("hud")
        week = self.blocks(report["after_click"])[1]
        self.assertFalse(week["mini"])
        self.assertIsNone(week["role"])
        self.assertGreater(week["h"], 150)
        self.assertTrue(self.blocks(report["after_click"])[2]["mini"])      # the others stay folded

    def test_a_button_posts_its_act_and_close_and_esc_ask_to_close(self) -> None:
        report = self.report("hud")
        self.assertEqual(len(report["acted"]), 1)
        part, row, act, token = report["acted"][0]
        self.assertEqual((part, row, act), ("items", 0, "done"))
        self.assertRegex(token, r"^[0-9a-f]{8}$")
        self.assertEqual(report["closes_after_button"], 1)
        self.assertEqual(report["closes_after_esc"], 2)
        self.assertFalse(report["column_after_close"])                # the app put the column away on the first one

    def test_the_tab_look_comes_back_and_the_screenshots_were_taken(self) -> None:
        report = self.report("hud")
        self.assertEqual(report["tab_again"], "motion-lively")
        self.assertEqual(report["shots"], ["blocks-hud-opened.png", "blocks-hud-reading.png", "blocks-hud-rest.png"])
        for name in report["shots"]:
            self.assertGreater((Path(SHOTS.name) / name).stat().st_size, 10_000, name)


class SmallOrbTests(BlocksProbeCase):
    """Motion fixes part C1: the strip's small orb is a crisp canvas; a part that has been read dims by opacity alone."""

    def test_the_orb_is_one_canvas_at_the_screens_pixels_with_no_css_layers_left(self) -> None:
        first = self.report("orb")["first"]
        self.assertEqual((first["orbs"], first["old_layers"]), (1, 0))
        self.assertEqual(first["css"], [64.0, 64.0])                       # a little larger than its 46 px box: the glow spills
        self.assertEqual(first["box"], [46.0, 46.0])
        self.assertEqual(first["px"], [round(64 * first["dpr"])] * 2)      # one canvas pixel per screen pixel
        self.assertGreater(first["alpha"], 20000)                          # something is drawn

    def test_it_turns_and_breathes_at_30_hz_at_most(self) -> None:
        report = self.report("orb")
        self.assertNotEqual(report["first"]["hash"], report["second"]["hash"])          # the rings turn
        self.assertGreaterEqual(report["draws_per_second"], 10)
        self.assertLessEqual(report["draws_per_second"], 38)              # ~30 a second (a 60 Hz page would give 60)

    def test_his_voice_swells_it(self) -> None:
        report = self.report("orb")
        self.assertGreater(report["second"]["alpha"], report["quiet"]["alpha"])         # amp 0.5 (glow, ring) against 0

    def test_nothing_is_drawn_while_the_page_is_hidden_and_it_draws_again_when_shown(self) -> None:
        report = self.report("orb")
        self.assertTrue(report["hidden_flag"])
        self.assertEqual(report["hidden_draws"], 0)
        self.assertGreater(report["shown_draws"], 0)

    def test_motion_off_is_one_still_picture(self) -> None:
        report = self.report("orb")
        self.assertTrue(report["off_a"]["look"]["still"])
        self.assertEqual(report["off_a"]["hash"], report["off_b"]["hash"])
        self.assertEqual(report["off_a"]["look"]["draws"], report["off_b"]["look"]["draws"])

    def test_a_read_part_dims_by_opacity_with_no_filter(self) -> None:
        look = self.report("orb")["read_look"]
        self.assertTrue(look["found"])
        self.assertEqual(look["filter"], "none")
        self.assertAlmostEqual(float(look["opacity"]), 0.8, places=2)
        for filtered in look["beam_filters"]:
            self.assertEqual(filtered, "none")                              # the beams glow without a filter either


def _trace_times(run: dict) -> dict:
    """The page's own clock (ms from the open): when the block opened, when its corner brackets and its outline ended."""
    opened = next(iter(run["opened"].values()), None)
    ends = [row for row in run["ev"] if row[1] == "end"]
    runs = [row for row in run["ev"] if row[1] == "run"]
    outline = [row[0] for row in ends if row[2] == "stroke-dashoffset" and row[3] == "rect"]
    brackets = [row[0] for row in ends if row[2] == "transform" and row[3].startswith("cn")]
    return {"opened": opened, "outline_end": max(outline) if outline else None,
            "brackets_end": max(brackets) if brackets else None, "brackets": len(brackets), "runs": len(runs)}


class BlockTraceTests(BlocksProbeCase):
    """Part D6: a block opening traces its outline in like a board frame boots: brackets first, then the edges, ~450 ms."""

    def test_the_outline_has_a_length_the_brackets_land_first_then_the_edges_in_about_450_ms(self) -> None:
        run = self.report("trace")["trace_lively"]
        self.assertEqual(run["path_length"], "100")                          # it was a 1 px dotted line without one
        self.assertIn("100", run["dasharray"])
        times = _trace_times(run)
        self.assertEqual(times["brackets"], 4)                               # the four corners
        span = times["outline_end"] - times["opened"]
        self.assertTrue(380 <= span <= 700, span)                            # ~450 ms from the open to the last edge
        self.assertLess(times["brackets_end"], times["outline_end"])         # the brackets are in before the edges finish
        self.assertTrue(120 <= times["brackets_end"] - times["opened"] <= 380, times)   # ~200 ms
        self.assertEqual((run["dashoffset"], run["cn_transform"], run["cn_opacity"]), ("0px", "none", "1"))   # it ended whole

    def test_calm_is_slower_and_off_is_at_once(self) -> None:
        report = self.report("trace")
        lively, calm, off = (_trace_times(report[f"trace_{level}"]) for level in ("lively", "calm", "off"))
        self.assertGreater(calm["outline_end"] - calm["opened"], (lively["outline_end"] - lively["opened"]) * 1.3)
        self.assertEqual(off["runs"], 0)                                     # nothing runs: the outline is simply there
        self.assertEqual(report["trace_off"]["dashoffset"], "0px")
        self.assertEqual(report["trace_off"]["cn_transform"], "none")

    def test_only_transform_opacity_and_stroke_dashoffset_move_and_nothing_loops(self) -> None:
        sheet = (Path(__file__).resolve().parent.parent / "briefing_reader" / "board" / "assets" / "blocks.css").read_text(encoding="utf-8")
        rules = [rule for rule in sheet.split("}") if "svg.edge rect" in rule or ".cn" in rule.split("{")[0]]
        for rule in rules:
            self.assertNotIn("infinite", rule)
            self.assertNotIn("box-shadow", rule)
            self.assertNotIn("filter", rule)
            if "transition:" in rule:
                names = re.findall(r"(?:^|,)\s*([a-z-]+)\s+calc\(", rule.split("transition:")[1])
                self.assertTrue(names, rule)
                self.assertLessEqual(set(names), {"transform", "opacity", "stroke-dashoffset"}, rule)

    def test_the_hidden_page_runs_no_frame(self) -> None:
        hidden = self.report("trace")["hidden"]
        self.assertTrue(hidden["hidden"])
        self.assertEqual(hidden["raf"], 0)                                   # no paint callback
        self.assertEqual(hidden["timeline_moved"], 0)                        # and no animation advanced


if __name__ == "__main__":
    unittest.main()
