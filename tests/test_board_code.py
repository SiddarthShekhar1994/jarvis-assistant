"""The CODE screen in the real canvas page (coder part 4; the owner-approved mock B2): board.js and board.css drawing the
"code" frame - the project picker, the job at work (ring, typed Now line, log with CODER / CHECKER, newest files on beams,
latest change), the amber card that asks, the end card and the five endings - a real click or key posting "code", a script's
click dropped, hostile words kept as text, the page refusing what the protocol refuses, motion off leaving every state at
rest with nothing hidden. One probe, run in a process of its own (tests/board_probe.py's "code" case, started by
tests.test_board_lockdown._run; the bodies are made by tests/board_code_probe.py) so QtWebEngine never starts inside the
shared unittest process. Every name is invented. The protocol and the builder are in tests/test_coder_frames.py.

The static tests at the end read board.js and board.css (no engine): the page's lists are Python's, and the screen's motion
rules keep the house rules (only under motion on, x --k, only transform and opacity, nothing endless on a hidden page).
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from briefing_reader import snapshot_engine
from briefing_reader.board import protocol
from tests.test_board_lockdown import _run

ASSETS = Path(__file__).resolve().parent.parent / "briefing_reader" / "board" / "assets"
REPORT: dict = {}
FAILURE: list[str] = []


def setUpModule() -> None:
    if not snapshot_engine.webengine_available():
        return
    case, report, failure = _run("code")
    if report is None:                          # a machine that is busy: once more
        case, report, failure = _run("code")
    if report is None:
        FAILURE.append(failure)
    else:
        REPORT.update(report)


def luminance(colour: list[int]) -> float:
    def channel(value: float) -> float:
        value /= 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(colour[0]) + 0.7152 * channel(colour[1]) + 0.0722 * channel(colour[2])


def contrast(front: list[int], back: list[int]) -> float:
    high, low = sorted((luminance(front), luminance(back)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@unittest.skipUnless(snapshot_engine.webengine_available(), "this PySide6 has no QtWebEngine 6.8+")
class CodePageTests(unittest.TestCase):
    def report(self) -> dict:
        if FAILURE:
            self.fail(f"probe code failed: {FAILURE[0]}")
        self.assertTrue(REPORT)
        return REPORT

    def test_the_page_has_no_screen_until_the_app_sends_one_and_a_code_button_asks_for_it(self) -> None:
        report = self.report()
        self.assertTrue(report["ready"])
        self.assertEqual(report["no_screen"], "null")
        self.assertIn("Code", report["buttons"])
        self.assertEqual(report["go_code"], ["code"])                       # Enter on the button: go {to: "code"}
        self.assertTrue(all(report["protocol"]))                            # every body the probe sent passed Python's check

    def test_the_picker_asks_which_project_with_the_best_match_first_on_beams(self) -> None:
        report = self.report()
        look = report["pick"]
        self.assertEqual(look["pick"]["question"], "Which planner app?")
        self.assertEqual(look["pick"]["heard"], "\u201cJarvis, add dark mode to my planner app.\u201d")
        best, other = look["pick"]["cards"]
        self.assertEqual((best["cls"], best["kick"], best["name"], best["path"], best["button"]),
                         ("cd-cand best", "Best match", "planner-app", "C:\\Projects\\planner-app", "Use this one"))
        self.assertEqual(best["tags"], [["cd-tag", "Opened today"], ["cd-tag ok", "Git \u00b7 undo works"],
                                        ["cd-tag", "Has tests"]])
        self.assertEqual((other["cls"], other["kick"]), ("cd-cand", "Also found"))
        self.assertEqual(other["tags"][1], ["cd-tag warn", "No git \u00b7 undo not possible"])
        self.assertEqual(look["pick"]["back"], ["Never mind"])
        self.assertLess(best["box"][0] + best["box"][2], 720)               # one folder each side of the orb
        self.assertGreater(other["box"][0], 720)
        self.assertEqual(sum(1 for beam in look["beams"] if beam), 2)       # a beam to each
        self.assertEqual(look["orb_scale"], 0.68)                           # the canvas's own orb, a little smaller
        self.assertIn("code-on", report["pick_root"])
        self.assertIn("cd-wave", " ".join(report["pick_moving"]))           # (lively: the heard words' bars move)

    def test_a_job_at_work_has_the_header_the_task_the_log_and_the_ring(self) -> None:
        report = self.report()
        look = report["working_after"]
        self.assertEqual((look["state"], look["where"], look["run"], look["stat"]),
                         ("working", "Code // PLANNER-APP // Working", "Turns 14 / 60", "Claude Code working"))
        self.assertEqual((look["title"], look["model"], look["counts"], look["blocks"]),
                         ("Dark modeplanner-app", "Opus leads \u00b7 Sonnet codes", "3 files / 0 asks", 15))
        self.assertEqual(look["ring"], ["done", "done", "live", "", ""])
        self.assertEqual(look["labels"], ["Read", "Plan", "Change", "Test", "Check"])
        self.assertEqual(look["now"], "Writing the new colours and a switch for Settings")
        self.assertEqual(look["clock"][:3], "03:")
        self.assertEqual([row.rstrip("coderchecker")[:6] for row in look["log"][:2]], ["READsr", "SEARCH"])
        self.assertTrue(look["log"][2].endswith("coder"))                    # the log's rows say CODER and CHECKER
        self.assertEqual(look["diff_file"], "components/ThemeSwitch.tsx")
        self.assertEqual([row[0] for row in look["diff"]], ["a"] * 6)
        self.assertEqual([chip["name"] for chip in look["chips"]],
                         ["styles/theme.css", "App.tsx", "components/ThemeSwitch.tsx"])
        self.assertEqual([chip["cur"] for chip in look["chips"]], [False, False, True])
        self.assertEqual([chip["what"] for chip in look["chips"]], ["Changed", "Changed", "New file"])
        self.assertEqual(sum(1 for beam in look["beams"] if beam), 1)        # one beam: to the file being written
        self.assertEqual(look["stop"]["where"], "cd-strip open")             # Stop sits in the header band
        self.assertEqual(look["stop"]["box"][3], 44)
        self.assertEqual(look["orb"], [720, 430])
        self.assertEqual(look["orb_scale"], 0.584)
        panels = look["panels"]                                              # B2's places at 1440 x 900
        self.assertEqual(panels["task"][:3], [28, 116, 430])
        self.assertEqual(panels["diff"][:4], [950, 116, 462, 256])
        self.assertEqual([chip["box"][:3] for chip in look["chips"]], [[950, 386, 462], [950, 469, 462], [950, 552, 462]])

    def test_the_lead_s_words_are_typed_in_and_the_page_ends_on_the_whole_line(self) -> None:
        report = self.report()
        typed = report["working_typing"]
        self.assertTrue(0 < typed < len(report["working_after"]["now"]), typed)
        self.assertGreater(report["done_counting"], "")

    def test_the_amber_card_asks_with_three_buttons_and_says_voice_cannot_approve(self) -> None:
        report = self.report()
        look = report["waits_after"]
        ask = look["ask"]
        self.assertEqual((look["state"], look["stat"], look["ring"]),
                         ("waits", "Paused for your OK", ["done", "done", "wait", "", ""]))
        self.assertEqual(ask["head"], "Needs your OK // Install a package \u00b7 coder")
        self.assertEqual(ask["title"], "Claude Code wants to install a package")
        self.assertEqual(ask["cmd"], "npm install --save-dev @testing-library/user-event")
        self.assertEqual((ask["why"], ask["why_shown"]), ("The new test needs it to click the switch.", True))
        self.assertEqual(ask["changes"], "One package from npm, one line in package.json. Undo removes it.")
        self.assertEqual([(act["key"], act["text"]) for act in ask["acts"]],
                         [("allow", "Allow once"), ("deny", "Deny"), ("stop", "Stop the job")])
        self.assertEqual(ask["novoice"], "Voice can\u2019t approve. Click to decide.")
        self.assertEqual(sorted({act["box"][3] for act in ask["acts"]}), [44])
        self.assertEqual(look["beams"][3], "cd-beam am on")                    # an amber beam from the orb to the card
        self.assertEqual(look["model"], "Opus leads \u00b7 Sonnet codes")
        self.assertIn("cd-glitch", " ".join(report["waits_glitch"]))         # it glitches in (lively)

    def test_a_card_that_has_just_come_keeps_its_buttons_off_for_700_ms(self) -> None:
        report = self.report()
        off = lambda acts: [act["disabled"] for act in acts]                       # noqa: E731
        # the first card of a job: off while it is new, on after, and a click inside the 700 ms asks nothing
        self.assertEqual(off(report["waits"]["ask"]["acts"]), [True, True, True])
        self.assertEqual(report["guard_first_press"], [])
        self.assertEqual(off(report["waits_after"]["ask"]["acts"]), [False, False, False])
        self.assertEqual(report["guard_first_head"], "Needs your OK // Install a package · coder")
        # a card that replaces another at once says so in its head, and is guarded the same
        new = report["guard_new"]
        self.assertEqual(new["head"], "Needs your OK // Another request · Run a command · coder")
        self.assertEqual(off(new["acts"]), [True, True, True])
        self.assertEqual(report["guard_new_press"], [])
        self.assertEqual(off(report["guard_new_late"]["acts"]), [False, False, False])
        self.assertTrue(report["guard_new_late"]["head"].startswith("Needs your OK // Another request"))
        self.assertEqual(report["press_allow_second"], [["code", "allow", "ask2"]])   # (after the 700 ms it answers)
        # a fixed 700 ms: motion off does not shorten it
        self.assertEqual(off(report["guard_off_early"]), [True, True, True])
        self.assertEqual(report["guard_off_press"], [])
        self.assertEqual(off(report["guard_off_late"]), [False, False, False])

    def test_the_open_a_pr_card_is_jarvis_s_own_with_push_and_cancel(self) -> None:
        card = self.report()["pr_card"]
        self.assertEqual(card["head"], "Needs your OK // Open a PR")
        self.assertEqual(card["title"], "Push the branch and open a pull request")
        self.assertEqual(card["acts"], ["Push and open the PR", "Cancel"])
        self.assertTrue(card["timeout"])                                     # no "10 minutes" line on it

    def test_the_done_card_counts_up_and_offers_the_four_buttons(self) -> None:
        report = self.report()
        look = report["done_after"]
        end = look["end"]
        self.assertEqual((look["state"], look["ring"], look["blocks"]), ("done", ["done"] * 5, 30))
        self.assertEqual((end["head"], end["title"]), ("Done in 6m 12s", "Dark mode is in"))
        self.assertEqual(end["tests"], "24 / 24")
        self.assertEqual((end["files"], end["tests_cls"]), ("4 files", "cd-fact ok"))
        self.assertEqual([row[:4] for row in end["rows"]], ["csss", "tsxA", "tsxc", "tsxt"])
        self.assertEqual(end["note"], "On a new branch, jarvis/dark-mode. Nothing pushed. Undo goes back to the checkpoint "
                                      "from before the job.")
        self.assertEqual([(act["key"], act["text"]) for act in end["acts"]],
                         [("open_project", "Open the project"), ("see_changes", "See what changed"),
                          ("open_pr", "Open a PR\u2026"), ("undo", "Undo the changes")])
        self.assertEqual(look["stop"], None)
        self.assertEqual(look["beams"], [""] * 8)                            # the beams are gone: nothing to watch
        self.assertEqual(report["done_counting"].isdigit(), True)
        self.assertLess(int(report["done_counting"]), 24)                    # (read while it was still counting up)

    def test_each_ending_says_plain_words_and_offers_what_can_be_done(self) -> None:
        ends = self.report()["ends"]
        words = {name: (look["end"]["head"].split(" \u00b7 ")[0], look["end"]["sum"], [a["key"] for a in look["end"]["acts"]])
                 for name, look in ends.items()}
        self.assertEqual(words["stopped"], ("Stopped", "Stopped. Nothing is pushed.", ["see_changes", "undo", "close"]))
        self.assertEqual(words["scrapped"],
                         ("Scrapped", "Scrapped. Every change was put back. Nothing is pushed.", ["see_changes", "close"]))
        # a git job that changed nothing was put back on the owner's own branch: git with no branch says so
        self.assertEqual(words["stopped_unchanged"],
                         ("Stopped", "Stopped. Nothing is pushed. Nothing was changed, so you’re back on your own branch.",
                          ["close"]))
        self.assertEqual(ends["stopped_unchanged"]["end"]["note"], "")
        self.assertEqual(words["backtracked"][0], "Backed up one change")
        self.assertEqual(words["capped_turns"][1], "It reached the turn limit and stopped. Nothing is pushed.")
        self.assertEqual(words["capped_time"][1], "It reached the time limit and stopped. Nothing is pushed.")
        self.assertEqual(words["failed_start"][1], "Claude Code didn\u2019t start the way Jarvis expects, so nothing ran.")
        self.assertEqual(words["failed_start"][2], ["close"])
        self.assertEqual(words["failed_error"][1], "Claude Code stopped before it finished. Nothing is pushed.")
        self.assertEqual(ends["capped_time"]["end"]["head"], "Stopped at its limit \u00b7 30m 0s")
        for name in ("failed_start", "failed_error"):
            self.assertIn("bad", ends[name]["end"]["cls"].split())            # red, not green
        self.assertNotIn("ok", ends["stopped"]["end"]["cls"].split())
        # Nothing to undo: no note about it; a done job without git says so
        self.assertEqual(ends["scrapped"]["end"]["note"], "")
        self.assertEqual(ends["failed_start"]["end"]["note"], "")
        self.assertEqual(ends["done_tests_failed"]["end"]["note"], "This folder has no git, so Undo isn\u2019t possible. "
                                                                  "Nothing pushed.")
        failed_tests = ends["done_tests_failed"]["end"]
        self.assertEqual((failed_tests["tests"], failed_tests["tests_cls"]), ("22 / 24", "cd-fact bad"))
        self.assertNotIn("ok", failed_tests["cls"].split())                   # done, but not green: its tests failed
        self.assertEqual([(a["key"], a["disabled"]) for a in failed_tests["acts"]],
                         [("open_project", False), ("see_changes", False), ("no_remote", True)])

    def test_a_real_click_posts_the_right_request_and_the_page_changes_nothing_itself(self) -> None:
        report = self.report()
        self.assertEqual(report["press_allow"], [["code", "allow", "ask1"]])    # the card it answers is named
        self.assertEqual(report["allow_stamp"], "Allowed once")
        self.assertEqual(report["allow_state_after"], "waits")                  # (the app's frame decides what follows)
        self.assertTrue(all(act["disabled"] for act in report["allow_held"]))   # held until the app answers
        self.assertEqual(report["press_while_held"], [])                        # ... a second press asks nothing
        self.assertFalse(any(act["disabled"] for act in report["released"]))    # (and the buttons come back if it never does)
        self.assertEqual(report["press_deny"], [["code", "deny", "ask1"]])
        self.assertEqual(report["press_stop_card"], [["code", "stop", ""]])
        # a card that offers it has "Allow for this job" between Allow once and Deny, named by its own id
        self.assertEqual(report["offer_acts"], [["allow", "Allow once", False], ["allow_job", "Allow for this job", False],
                                                ["deny", "Deny", False], ["stop", "Stop the job", False]])
        self.assertEqual(report["press_allow_job"], [["code", "allow_job", "ask1"]])
        self.assertEqual(report["allow_job_stamp"], "Allowed for this job")
        self.assertEqual(report["press_allow_second"], [["code", "allow", "ask2"]])   # a new card, its own id
        self.assertEqual(report["press_stop"], [["code", "stop", ""]])
        self.assertEqual(report["press_pick"], [["code", "pick:po", ""]])
        self.assertEqual(report["press_cancel"], [["code", "cancel", ""]])
        self.assertEqual(report["press_done"], [["code", "open_project", ""], ["code", "see_changes", ""],
                                                 ["code", "undo", ""]])           # (No GitHub remote: off, asks nothing)
        self.assertEqual(report["press_pr"], [["code", "open_pr", ""]])
        self.assertEqual(report["press_close"], [["code", "close", ""]])
        self.assertEqual([act[2] for act in report["done_acts"]], [False, False, True, False])

    def test_a_script_s_click_is_dropped_and_the_keyboard_presses_with_a_visible_ring(self) -> None:
        report = self.report()
        self.assertEqual(report["script_click"], [])
        self.assertEqual(report["press_allow_key"], [["code", "allow", "ask1"]])
        ring = report["focus_ring"]
        self.assertIn("cd-btn", ring["cls"])
        self.assertEqual(ring["outline"], "solid 2px")
        self.assertIn("keys", ring["root"].split())

    def test_every_button_is_44_px_tall_at_every_size_and_inside_the_window(self) -> None:
        report = self.report()
        for name, look in report["sizes"].items():
            width, height = (int(part) for part in name.split("-")[0].split("x"))
            self.assertTrue(look["buttons_boxes"], name)
            for x, y, w, h in look["buttons_boxes"]:
                self.assertGreaterEqual(h, 44, name)
                self.assertGreaterEqual(w, 44, name)
                self.assertTrue(x >= 0 and y >= 0 and x + w <= width and y + h <= height, (name, [x, y, w, h]))
        for box in report["done_boxes"]:
            self.assertGreaterEqual(box[3], 44)

    def test_the_columns_stay_out_of_the_ring_and_the_window_at_other_sizes(self) -> None:
        report = self.report()
        for name, look in report["sizes"].items():
            width, height = (int(part) for part in name.split("-")[0].split("x"))
            centre_x, centre_y = look["orb"]
            reach = (178 + 44) * look["fit"]                                   # the ring and its labels
            for cls, x, y, w, h in look["panel_boxes"]:
                self.assertTrue(x >= 0 and y >= 0 and x + w <= width and y + h <= height, (name, cls, [x, y, w, h]))
                if look["state"] == "pick" or "cd-cand" in cls:
                    continue
                nearest_x = min(max(centre_x, x), x + w)
                nearest_y = min(max(centre_y, y), y + h)
                self.assertGreaterEqual((nearest_x - centre_x) ** 2 + (nearest_y - centre_y) ** 2, (reach - 1) ** 2,
                                        (name, cls, [x, y, w, h]))

    def test_the_orb_is_the_canvas_s_own_smaller_and_whole_again_when_the_screen_goes(self) -> None:
        report = self.report()
        self.assertEqual(report["working_orb"]["form"], "badge")
        self.assertEqual(report["working_orb"]["state"], "thinking")
        self.assertEqual(report["pick_orb"]["state"], "listening")
        self.assertEqual(report["removed"], "null")
        self.assertNotIn("code-on", report["removed_root"].split())
        self.assertAlmostEqual(report["removed_orb"]["size"], 0.998, places=2)   # (the orb's own size again)
        self.assertLess(report["working_orb"]["size"], 1.0)

    def test_motion_off_leaves_every_state_at_rest_with_nothing_hidden(self) -> None:
        report = self.report()
        self.assertIn("motion-off", report["off_root"].split())
        for name in ("pick", "working", "waits", "done"):
            motion = report["off"][name]["motion"]
            self.assertTrue(motion["off"], name)
            self.assertEqual(motion["moving"], [], name)                       # nothing animates, nothing transitions
            self.assertEqual(motion["hidden"], [], name)                       # nothing is left at opacity 0 or hidden
        off_working = report["off"]["working"]["look"]
        self.assertEqual(off_working["now"], "Writing the new colours and a switch for Settings")   # typed whole at once
        self.assertEqual(report["off"]["done"]["look"]["end"]["tests"], "24 / 24")                  # no count-up
        self.assertEqual(report["off"]["waits"]["look"]["ask"]["stamp"], "")
        self.assertEqual(off_working["shocks"], 0)

    def test_motion_on_moves_it_and_a_hidden_page_would_not(self) -> None:
        report = self.report()
        working = " ".join(report["working_moving"])
        self.assertIn("breathe", working)                                       # the live arc breathes
        self.assertIn("cd-spin", working)                                       # the sweep turns
        self.assertIn("cd-run", working)                                        # a dot runs down the beam
        self.assertIn("cd-shock", " ".join(report["waits_glitch"]))            # a ring leaves the orb as the card appears

    def test_every_word_of_the_data_stays_text(self) -> None:
        report = self.report()
        self.assertEqual(report["hostile"]["title"], "<b>Dark</b> mode<i>app</i>")
        self.assertEqual(report["hostile"]["now"], "<img src=x onerror=window.pwned=1>")
        self.assertEqual(report["hostile"]["ask"]["title"], "Claude Code wants to <u>Do it</u>")
        self.assertEqual(report["hostile"]["ask"]["cmd"], "<img src=x onerror=window.pwned=3>")
        self.assertEqual(report["hostile_dom"], {"tags": [], "pwned": True, "attrs": False})

    def test_the_page_refuses_what_the_protocol_refuses(self) -> None:
        report = self.report()
        self.assertEqual(set(report["refused"].values()), {1})                  # each one dropped, once
        self.assertGreaterEqual(len(report["refused"]), 19)
        self.assertEqual(report["title_after_refusals"][0], report["title_after_refusals"][1])   # the screen did not change
        self.assertEqual(report["dropped"].get("shape"), len(report["refused"]))
        self.assertNotIn("error", report["dropped"])                           # (no exception behind any drop)

    def test_the_text_is_readable_on_the_black_canvas_aa(self) -> None:
        report = self.report()
        checked = 0
        for name, look in list(report["off"].items()) + [(n, v) for n, v in report["ends"].items() if "contrast" in v]:
            for cls, front, back, size, text in look["contrast"]:
                checked += 1
                self.assertGreaterEqual(contrast(front, back), 4.5, (name, cls, size, text))
        self.assertGreater(checked, 250)

    def test_the_probe_left_no_engine_child_behind(self) -> None:
        report = self.report()
        self.assertEqual(report["children_end"], 0)
        self.assertFalse(report["profile_warning"])


class CodePageParityTests(unittest.TestCase):
    """No engine: the page's lists and caps are Python's, and the screen's motion keeps the house rules."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.js = (ASSETS / "board.js").read_text(encoding="utf-8")
        cls.css = (ASSETS / "board.css").read_text(encoding="utf-8")
        cls.code_css = cls.css[cls.css.index("the CODE screen (coder part 4"):]

    def js_list(self, name: str) -> list[str]:
        found = re.search(rf"var {name} = \[([^\]]*)\]", self.js)
        self.assertIsNotNone(found, name)
        return re.findall(r"'([^']*)'", found.group(1))

    def test_the_page_s_lists_are_pythons(self) -> None:
        for name, values in (("CODE_STATES", protocol.CODE_STATES), ("CODE_ENDED", protocol.CODE_ENDED),
                             ("CODE_RING", protocol.CODE_RING), ("CODE_VERBS", protocol.CODE_VERBS),
                             ("CODE_AGENTS", protocol.CODE_AGENTS), ("CODE_TONES", protocol.CODE_TONES),
                             ("CODE_TAG_TONES", protocol.CODE_TAG_TONES), ("CODE_ASK_KINDS", protocol.CODE_ASK_KINDS),
                             ("CODE_REASONS", protocol.CODE_REASONS), ("CODE_TESTS", protocol.CODE_TESTS),
                             ("CODE_ACTS", protocol.CODE_ACTS)):
            self.assertEqual(self.js_list(name), list(values), name)

    def test_the_guard_is_a_fixed_700_ms_that_never_follows_motion(self) -> None:
        self.assertIn("var CODE_GUARD_MS = 700;", self.js)
        guard = self.js[self.js.index("function codeGuarded"):self.js.index("function holdCode")]
        self.assertIn("performance.now() < cd.guardUntil", guard)
        self.assertEqual(re.findall(r"\bK\b", guard), [])                       # (not times --k)
        self.assertIn("another: 'Another request", self.js)

    def test_the_page_s_caps_are_pythons(self) -> None:
        found = re.search(r"var CODE_CAPS = \{([^}]*)\}", self.js).group(1)
        caps = {key: int(value) for key, value in re.findall(r"(\w+): (\d+)", found)}
        self.assertEqual(caps, {"line": protocol.CODE_LINE_CAP, "now": protocol.CODE_NOW_CAP, "path": protocol.CODE_PATH_CAP,
                                "files": protocol.CODE_FILES_CAP, "diff": protocol.CODE_DIFF_CAP, "log": protocol.CODE_LOG_CAP,
                                "cands": protocol.CODE_CANDIDATES_CAP, "tags": protocol.CODE_TAGS_CAP,
                                "detail": protocol.CODE_DETAIL_CAP, "reason": protocol.CODE_REASON_CAP,
                                "count": protocol.CODE_COUNT_MAX, "turns": protocol.CODE_TURNS_MAX,
                                "seconds": protocol.TASK_SECONDS_MAX, "blocks": protocol.CODE_BLOCKS,
                                "steps": protocol.CODE_STEPS, "acts": protocol.CODE_ACTS_CAP, "words": protocol.WORDS_CAP})

    def test_the_page_reads_every_key_python_does(self) -> None:
        keys = re.search(r"function checkCode\(d\) \{[^\[]*\[([^\]]*)\]", self.js).group(1)
        self.assertEqual(re.findall(r"'(\w+)'", keys),
                         ["state", "title", "project", "model", "ring", "blocks", "seconds", "turns", "max_turns", "asks",
                          "files_total", "now", "log", "files", "diff", "ask", "end", "pick", "reason", "acts"])

    def test_only_a_real_click_or_key_asks_and_voice_has_no_button(self) -> None:
        self.assertIn("event.isTrusted === false", self.js)
        self.assertEqual(len(re.findall(r"post\('code'", self.js)), 2)         # a button press and a project's
        for word in ("speak", "voice.approve", "recogn"):
            self.assertNotIn(word, self.js[self.js.index("the CODE screen (coder part 4"):self.js.index("function apply(text)")])

    def test_every_animation_of_the_screen_is_under_motion_on_and_times_x_k(self) -> None:
        for selector, body in re.findall(r"([^{}@]+)\{([^{}]*)\}", self.code_css):
            if "animation" not in body or "@keyframes" in selector or re.search(r"animation:\s*none", body):
                continue                                                         # (none: only takes one away)
            for part in selector.split(","):
                self.assertIn(":root.canvas:not(.motion-off)", part, part.strip())
            for duration in re.findall(r"animation(?:-duration)?:[^;]*?(\d+ms)", body):
                self.assertIn(f"{duration}", body)
            self.assertIn("var(--k)", body, selector.strip())
            if "infinite" in body:
                for part in selector.split(","):
                    self.assertIn(":not(.page-hidden)", part, part.strip())          # nothing endless on a hidden page

    def test_every_transition_of_the_screen_is_times_x_k(self) -> None:
        for selector, body in re.findall(r"([^{}@]+)\{([^{}]*)\}", self.code_css):
            for transition in re.findall(r"transition:([^;]*);", body):
                for part in transition.split(","):
                    self.assertIn("var(--k)", part, (selector.strip(), part))

    def test_what_the_screen_keyframes_move_is_transform_and_opacity_only(self) -> None:
        for name, body in re.findall(r"@keyframes (cd-[\w-]+) \{(.*?)\}\s*(?=\n[@:.]|\Z)", self.code_css, re.S):
            properties = set(re.findall(r"([a-z-]+):", body))
            self.assertLessEqual(properties, {"transform", "opacity"}, name)

    def test_motion_off_draws_no_motion_only_marks(self) -> None:
        self.assertIn(":root.motion-off .cd-shock, :root.motion-off .cd-pulse { display: none; }", self.code_css)
        self.assertNotIn("display: none; }\n.cd-fr.open", self.code_css)

    def test_the_buttons_have_a_ring_a_press_and_a_step_under_the_pointer(self) -> None:
        self.assertIn(".cd-btn:focus-visible, :root.keys .cd-btn:focus { outline: 2px solid var(--focus); outline-offset: 2px; }",
                      self.css)
        self.assertIn("min-height: 44px", self.code_css)
        self.assertIn(".cd-btn:active:not([disabled]) { transform: translateY(1px); }", self.css)
        self.assertIn(":root.canvas:not(.motion-off) .cd-btn:not([disabled]):hover { transform: translateY(-2px); }", self.css)

    def test_the_assets_are_lf_only_and_the_screen_uses_no_markup_or_style_attribute(self) -> None:
        for name in ("board.js", "board.css"):
            self.assertNotIn(b"\r", (ASSETS / name).read_bytes(), name)
        screen = self.js[self.js.index("the CODE screen (coder part 4"):self.js.index("function apply(text)")]
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "setAttribute('style'",
                          "new Function", "window.open", "location"):
            self.assertNotIn(forbidden, screen, forbidden)


if __name__ == "__main__":
    unittest.main()
