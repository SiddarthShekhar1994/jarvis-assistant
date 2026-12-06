"""The CODE screen's frames (coder part 4): board.protocol's "code" kind and its "code" request (every key present, the
card only while it waits, the project question only while one is asked, the end card only once the job ended; a press on
a card names the card), and coder/frames.py - a JobState (or the picker's candidates) turned into that frame. Pure and
Qt-free: no web engine here (the page is tests/test_board_code.py). Every name is invented (a project called
"planner-app" in C:\\Projects\\planner-app).
"""

from __future__ import annotations

import json
import unittest
from collections import OrderedDict

from briefing_reader.board import protocol
from briefing_reader.coder import frames, state
from tests.board_code_probe import ASK, MODEL, body, ended, frame, pick_body

KNOWN = ("code", "f1")


def checked(code_body: dict) -> dict:
    return json.loads(protocol.check_message(frame(code_body)).text)["body"]


def refused(message: dict) -> str:
    try:
        protocol.check_message(message)
    except protocol.Refused as caught:
        return caught.reason
    raise AssertionError("the message was not refused")


def job(status: str = state.WORKING, **over) -> state.JobState:
    made = state.JobState(job_id="j1", title="Dark mode", project="planner-app", task="add dark mode",
                          model="claude-opus-4-5", status=status, phase=state.CHANGE,
                          passed=[state.READ, state.PLAN], started_at=100.0, git=True, branch="jarvis/dark-mode")
    made.files = OrderedDict([("styles/theme.css", state.FileChange("styles/theme.css", 48, 2)),
                              ("App.tsx", state.FileChange("App.tsx", 12, 1)),
                              ("ThemeSwitch.tsx", state.FileChange("ThemeSwitch.tsx", 27, 0, True))])
    made.latest_path = "ThemeSwitch.tsx"
    made.latest_lines = [("+", "export function ThemeSwitch() {"), ("-", "  old()"), (" ", "context")]
    made.now = "Writing the new colours"
    made.add_log("READ", "src/ - 42 files")
    made.add_log("EDIT", "src/App.tsx", "coder")
    made.max_turns = 60
    for key, value in over.items():
        setattr(made, key, value)
    return made


class CodeBodyTests(unittest.TestCase):
    def test_every_state_is_accepted_and_comes_back_as_it_was_sent(self) -> None:
        for code_body in (pick_body(), body("working"), body("waits"), body("done"), ended("stopped"), ended("scrapped"),
                          ended("backtracked"), ended("capped", reason="time"), ended("failed", reason="start")):
            self.assertEqual(checked(code_body), code_body, code_body["state"])

    def test_every_key_must_be_there_and_no_other(self) -> None:
        good = body("working")
        for key in good:
            self.assertEqual(refused(frame({k: v for k, v in good.items() if k != key})), protocol.R_FIELD, key)
        self.assertEqual(refused(frame(dict(good, html="<b>x</b>"))), protocol.R_FIELD)

    def test_the_card_the_question_and_the_end_come_only_with_their_state(self) -> None:
        self.assertEqual(refused(frame(body("working", ask=dict(ASK)))), protocol.R_SHAPE)
        self.assertEqual(refused(frame(body("waits", ask=None))), protocol.R_SHAPE)
        self.assertEqual(refused(frame(body("working", end=ended("stopped")["end"]))), protocol.R_SHAPE)
        self.assertEqual(refused(frame(body("done", end=None))), protocol.R_SHAPE)
        self.assertEqual(refused(frame(body("working", pick=pick_body()["pick"]))), protocol.R_SHAPE)
        self.assertEqual(refused(frame(dict(pick_body(), pick=None))), protocol.R_SHAPE)

    def test_the_ring_is_five_steps_of_the_known_words(self) -> None:
        for ring in (["done"] * 4, ["done"] * 6, ["done", "done", "live", "", "x"], ["done", 1, "", "", ""]):
            with self.assertRaises(protocol.Refused, msg=str(ring)):
                protocol.check_message(frame(body("working", ring=ring)))

    def test_counts_and_lists_have_their_ranges(self) -> None:
        for over in ({"blocks": 31}, {"blocks": -1}, {"seconds": 86_401}, {"turns": 1000}, {"asks": 100_000},
                     {"files_total": True}, {"blocks": 1.5}, {"log": [body("working")["log"][0]] * 9},
                     {"files": [body("working")["files"][0]] * 9},
                     {"diff": {"file": "a", "lines": [{"sign": "+", "text": "x"}] * 9}}):
            with self.assertRaises(protocol.Refused, msg=str(over)[:40]):
                protocol.check_message(frame(body("working", **over)))

    def test_a_word_over_its_cap_is_refused_here_and_cut_by_the_builder(self) -> None:
        for over in ({"title": "x" * 61}, {"now": "y" * 91}, {"project": "p" * 41},
                     {"log": [{"verb": "NOTE", "text": "z" * 161, "agent": "lead", "tone": ""}]}):
            self.assertEqual(refused(frame(body("working", **over))), protocol.R_TOO_LONG, str(over)[:30])
        long = job(title="x" * 80, now="y" * 200)
        long.add_log("NOTE", "z" * 300)
        made = json.loads(protocol.check_message(frames.from_job(long).frame).text)["body"]
        self.assertLessEqual(len(made["title"]), protocol.TITLE_CAP)
        self.assertLessEqual(len(made["now"]), protocol.CODE_NOW_CAP)
        self.assertLessEqual(len(made["log"][-1]["text"]), protocol.CODE_LINE_CAP)

    def test_log_rows_files_diff_acts_and_the_card_have_fixed_words(self) -> None:
        row = {"verb": "READ", "text": "x", "agent": "lead", "tone": ""}
        for bad in (dict(row, verb="PUSH"), dict(row, agent="owner"), dict(row, tone="red"), dict(row, extra=1)):
            with self.assertRaises(protocol.Refused):
                protocol.check_message(frame(body("working", log=[bad])))
        with self.assertRaises(protocol.Refused):
            protocol.check_message(frame(body("working", diff={"file": "a", "lines": [{"sign": "~", "text": "x"}]})))
        with self.assertRaises(protocol.Refused):
            protocol.check_message(frame(body("working", files=[{"name": "", "added": 0, "removed": 0, "new": False}])))
        for acts in ([{"key": "launch", "disabled": False}], [{"key": "stop", "disabled": False}] * 2,
                     [{"key": "stop", "disabled": 1}], [{"key": "stop"}], [{"key": "stop", "disabled": False}] * 5):
            with self.assertRaises(protocol.Refused):
                protocol.check_message(frame(body("working", acts=acts)))
        for ask in (dict(ASK, kind="rm"), dict(ASK, id="a b"), dict(ASK, what=""), dict(ASK, agent="x"),
                    {k: v for k, v in ASK.items() if k != "reason"}):
            with self.assertRaises(protocol.Refused):
                protocol.check_message(frame(body("waits", ask=ask)))

    def test_the_end_card_counts_must_add_up(self) -> None:
        base = ended("stopped")["end"]
        for over in ({"passed": 5, "ran": 2}, {"tests": "", "ran": 3}, {"tests": "maybe"}, {"git": "yes"}):
            with self.assertRaises(protocol.Refused):
                protocol.check_message(frame(body("stopped", end=dict(base, **over))))

    def test_the_picker_has_up_to_four_folders_one_best_each_once(self) -> None:
        good = pick_body()
        one = good["pick"]["candidates"][0]
        for candidates in ([], [dict(one, key="a"), dict(one, key="b")], [dict(one, key="a"), dict(one, key="a", best=False)],
                           [dict(one, key=str(n), best=False) for n in range(5)], [dict(one, key="bad key")],
                           [dict(one, name="")], [dict(one, tags=[{"words": "", "tone": ""}])],
                           [dict(one, tags=[{"words": "x", "tone": "red"}])], [dict(one, best="yes")]):
            with self.assertRaises(protocol.Refused, msg=str(candidates)[:50]):
                protocol.check_message(frame(dict(good, pick=dict(good["pick"], candidates=candidates))))

    def test_the_screen_is_a_button_and_a_word_of_go(self) -> None:
        self.assertIn("code", protocol.CANVAS_BUTTONS)
        self.assertIn("code", protocol.GO_WORDS)
        self.assertIn("code", protocol.KINDS)
        self.assertIn("code", protocol.REQUEST_KINDS)
        self.assertEqual(protocol.check_request("go", '{"to":"code"}', KNOWN), protocol.Request("go", to="code"))


class CodeRequestTests(unittest.TestCase):
    def request(self, payload: dict) -> protocol.Request:
        return protocol.check_request("code", json.dumps(payload), KNOWN)

    def test_a_press_names_the_frame_and_a_word_of_the_screen(self) -> None:
        for key in ("stop", "open_project", "see_changes", "open_pr", "no_remote", "undo", "close", "cancel"):
            self.assertEqual(self.request({"id": "code", "key": key}), protocol.Request("code", "code", key=key), key)
        self.assertEqual(self.request({"id": "code", "key": "pick:pa"}), protocol.Request("code", "code", key="pick:pa"))

    def test_allow_and_deny_name_the_card_they_answer(self) -> None:
        for key in ("allow", "allow_job", "allow_installs", "deny"):
            made = self.request({"id": "code", "key": key, "ask": "ask1"})
            self.assertEqual((made.kind, made.frame_id, made.key, made.ask), ("code", "code", key, "ask1"))
            for payload in ({"id": "code", "key": key}, {"id": "code", "key": key, "ask": ""},
                            {"id": "code", "key": key, "ask": "a b"}, {"id": "code", "key": key, "ask": 3}):
                with self.assertRaises(protocol.Refused, msg=str(payload)):
                    self.request(payload)

    def test_nothing_else_is_taken(self) -> None:
        for payload in ({"id": "code", "key": "launch"}, {"id": "code", "key": "pick:"}, {"id": "code", "key": "pick:a b"},
                        {"id": "code", "key": "stop", "ask": "ask1"}, {"id": "nope", "key": "stop"},
                        {"id": "code", "key": 3}, {"id": "code"}, {"key": "stop"}, {"id": "code", "key": "stop", "x": 1},
                        {"id": "code", "key": "PICK:pa"}, {"id": "code", "key": "allow ", "ask": "a"}):
            with self.assertRaises(protocol.Refused, msg=str(payload)):
                self.request(payload)

    def test_the_voice_has_no_word_for_a_card(self) -> None:
        # Nothing here carries a spoken word: the request is the page's click (board.js drops a script's), and the
        # screen's own words say so (PLAN-coder section 3).
        self.assertEqual(protocol.CODE_ASK_ACTS, ("allow", "allow_job", "allow_installs", "deny"))


class FromJobTests(unittest.TestCase):
    def build(self, a_job: state.JobState, **kw) -> dict:
        built = frames.from_job(a_job, now=(a_job.started_at or 0) + 220, **kw)
        message = built.frame
        self.assertEqual((message["kind"], message["id"]), ("code", "code"))
        return json.loads(protocol.check_message(message).text)["body"]

    def test_a_working_job_with_its_ring_clock_files_and_latest_change(self) -> None:
        made = self.build(job())
        self.assertEqual((made["state"], made["title"], made["project"], made["model"]),
                         ("working", "Dark mode", "planner-app", MODEL))
        self.assertEqual(made["ring"], ["done", "done", "live", "", ""])
        self.assertEqual((made["blocks"], made["seconds"], made["max_turns"], made["files_total"]), (15, 220, 60, 3))
        self.assertEqual([row["name"] for row in made["files"]], ["styles/theme.css", "App.tsx", "ThemeSwitch.tsx"])
        self.assertEqual(made["files"][2], {"name": "ThemeSwitch.tsx", "added": 27, "removed": 0, "new": True})
        self.assertEqual(made["diff"], {"file": "ThemeSwitch.tsx", "lines": [{"sign": "+", "text": "export function ThemeSwitch() {"},
                                                                          {"sign": "-", "text": "  old()"}]})
        self.assertEqual([(row["verb"], row["agent"]) for row in made["log"]], [("READ", "lead"), ("EDIT", "coder")])
        self.assertEqual(made["acts"], [{"key": "stop", "disabled": False}])
        self.assertEqual((made["ask"], made["end"], made["pick"], made["reason"]), (None, None, None, ""))

    def test_a_job_that_waits_has_the_amber_card_and_its_three_buttons(self) -> None:
        card = state.AskCard("ask1", "Install a package", "npm install left-pad", "One package", policy_kind(), "It needs it")
        made = self.build(job(state.WAITING, ask=card))
        self.assertEqual(made["state"], "waits")
        self.assertEqual(made["ring"], ["done", "done", "wait", "", ""])
        self.assertEqual(made["ask"], {"id": "ask1", "what": "Install a package", "detail": "npm install left-pad",
                                       "changes": "One package", "reason": "It needs it", "kind": "install",
                                       "agent": "lead"})
        self.assertEqual([act["key"] for act in made["acts"]], ["allow", "deny", "stop"])
        self.assertEqual(frames.orb_state(job(state.WAITING, ask=card)), "needs")
        self.assertEqual(frames.orb_state(job()), "thinking")
        self.assertEqual(frames.orb_state(job(state.DONE)), "idle")

    def test_a_card_that_offers_it_has_a_second_allow_button(self) -> None:
        for offer, key in (("job", "allow_job"), ("installs", "allow_installs")):
            card = state.AskCard("ask1", "Run a command", "make build", "", "command", "", offer=offer)
            made = self.build(job(state.WAITING, ask=card))
            self.assertEqual([act["key"] for act in made["acts"]], ["allow", key, "deny", "stop"])
        plain = state.AskCard("ask1", "Push to GitHub", "git push", "", "push", "")
        self.assertEqual([act["key"] for act in self.build(job(state.WAITING, ask=plain))["acts"]],
                         ["allow", "deny", "stop"])

    def test_a_waiting_job_whose_card_went_is_working_again(self) -> None:
        made = self.build(job(state.WAITING, ask=None))
        self.assertEqual((made["state"], made["ring"][2], made["ask"]), ("working", "live", None))

    def test_a_done_job_has_the_end_card_with_tests_and_the_right_buttons(self) -> None:
        tests = state.Tests(ran=24, passed=24, failed=0, runs=1, ok=True)
        done = job(state.DONE, tests=tests, summary_title="Dark mode is in", summary="It follows Windows.", ended_at=472.0)
        made = self.build(done, remote=True)
        self.assertEqual((made["state"], made["ring"], made["blocks"], made["seconds"]), ("done", ["done"] * 5, 30, 372))
        self.assertEqual(made["end"], {"title": "Dark mode is in", "summary": "It follows Windows.", "tests": "ok", "ran": 24,
                                       "passed": 24, "failed": 0, "branch": "jarvis/dark-mode", "git": True})
        self.assertEqual([act["key"] for act in made["acts"]], ["open_project", "see_changes", "open_pr", "undo"])
        self.assertEqual([act["key"] for act in self.build(done, remote=False)["acts"]],
                         ["open_project", "see_changes", "no_remote", "undo"])
        self.assertTrue(self.build(done, remote=False)["acts"][2]["disabled"])
        no_git = self.build(job(state.DONE, git=False, tests=tests))
        self.assertEqual([act["key"] for act in no_git["acts"]], ["open_project", "see_changes", "open_pr"])
        failing = self.build(job(state.DONE, tests=state.Tests(ran=24, passed=22, failed=2, runs=1, ok=False)))
        self.assertEqual((failing["end"]["tests"], failing["end"]["failed"]), ("bad", 2))
        quiet = self.build(job(state.DONE))
        self.assertEqual((quiet["end"]["tests"], quiet["end"]["ran"]), ("", 0))

    def test_the_other_endings_say_why_and_offer_what_can_be_done(self) -> None:
        stopped = self.build(job(state.STOPPED))
        self.assertEqual((stopped["state"], [a["key"] for a in stopped["acts"]]), ("stopped", ["see_changes", "undo", "close"]))
        scrapped = self.build(job(state.SCRAPPED))
        self.assertEqual([a["key"] for a in scrapped["acts"]], ["see_changes", "close"])
        self.assertEqual(self.build(job(state.BACKTRACKED))["state"], "backtracked")
        self.assertEqual(self.build(job(state.CAPPED, end_reason="max_turns"))["reason"], "turns")
        self.assertEqual(self.build(job(state.CAPPED, end_reason="wall_cap"))["reason"], "time")
        self.assertEqual(self.build(job(state.FAILED, end_reason="init:no_model"))["reason"], "start")
        self.assertEqual(self.build(job(state.FAILED, end_reason="exit"))["reason"], "error")
        bare = job(state.FAILED, end_reason="exit", git=False)
        bare.files = OrderedDict()
        self.assertEqual([a["key"] for a in self.build(bare)["acts"]], ["close"])

    def test_a_git_job_always_offers_undo_unless_it_changed_nothing_and_was_put_back(self) -> None:
        for status in (state.STOPPED, state.BACKTRACKED, state.CAPPED, state.FAILED):
            # files changed by a command (no Edit or Write in the list): git still has the changes, so Undo is there
            quiet = job(status, files=OrderedDict())
            self.assertEqual([a["key"] for a in self.build(quiet)["acts"]], ["undo", "close"], status)
            changed = self.build(job(status))
            self.assertEqual([a["key"] for a in changed["acts"]], ["see_changes", "undo", "close"], status)
            # nothing changed: the runner put the owner back on their own branch, so there is nothing to undo
            back = job(status, files=OrderedDict(), reverted=True)
            made = self.build(back)
            self.assertEqual([a["key"] for a in made["acts"]], ["close"], status)
            self.assertEqual((made["end"]["branch"], made["end"]["git"]), ("", True), status)
        # no git: no Undo whatever happened
        bare = job(state.STOPPED, git=False, branch="")
        self.assertEqual([a["key"] for a in self.build(bare)["acts"]], ["see_changes", "close"])
        # a done job keeps its Undo and its branch
        self.assertEqual(self.build(job(state.DONE))["end"]["branch"], "jarvis/dark-mode")

    def test_the_agents_in_the_header_and_the_log(self) -> None:
        self.assertEqual(frames.model_words("claude-opus-4-5"), "Opus leads \u00b7 Sonnet codes")
        self.assertEqual(frames.model_words("claude-opus-4-5", "claude-sonnet-4-5"), "Opus leads \u00b7 Sonnet codes")
        self.assertEqual(frames.model_words("claude-sonnet-4-5"), "Sonnet")
        self.assertEqual(frames.model_words("sonnet", "haiku"), "Sonnet leads \u00b7 Haiku codes")
        self.assertEqual(frames.model_words("some-other-model"), "some-other-model")
        made = self.build(job())
        self.assertEqual(made["log"][1]["agent"], "coder")

    def test_nothing_secret_and_nothing_of_jarvis_reaches_the_frame(self) -> None:
        secret = "sk-ant-0123456789abcdef0123"
        card = state.AskCard("ask1", f"Run {secret}", f"echo {secret}", f"changes {secret}", "command", f"why {secret}")
        sneaky = job(state.WAITING, ask=card, title=f"Key {secret}", now=f"now {secret}")
        sneaky.add_log("NOTE", f"token {secret}")
        text = json.dumps(frames.from_job(sneaky).frame)
        self.assertNotIn(secret, text)
        odd = job(title="Dark\u202emode", now="a\nb")
        made = self.build(odd)
        self.assertNotIn("\u202e", made["title"])
        self.assertNotIn("\n", made["now"])

    def test_a_job_with_odd_data_still_builds_a_frame(self) -> None:
        odd = job(turns="x", max_turns=None, asks=-4, started_at=None, title="", project="")
        odd.log = [type("Row", (), {"verb": "x", "text": None, "agent": "q", "tone": "z"})()]
        made = self.build(odd)
        self.assertEqual((made["title"], made["turns"], made["max_turns"], made["asks"], made["seconds"]),
                         ("Coding job", 0, 0, 0, 0))
        self.assertEqual(made["log"], [{"verb": "NOTE", "text": "", "agent": "helper", "tone": ""}])
        with self.assertRaises(ValueError):
            frames.from_job(job(), frame_id="bad id")

    def test_a_long_job_keeps_the_newest_files_and_rows(self) -> None:
        big = job()
        big.files = OrderedDict((f"f{n}.py", state.FileChange(f"f{n}.py", n, 0)) for n in range(20))
        for n in range(30):
            big.add_log("NOTE", f"row {n}")
        made = self.build(big)
        self.assertEqual((len(made["files"]), made["files"][-1]["name"], made["files_total"]), (8, "f19.py", 20))
        self.assertEqual((len(made["log"]), made["log"][-1]["text"]), (8, "row 29"))


def policy_kind() -> str:
    from briefing_reader.coder import policy

    return policy.K_INSTALL


class FromPickerTests(unittest.TestCase):
    def candidates(self) -> list:
        return [frames.Candidate("po", "planner-old", "C:\\Archive\\planner-old", frames.project_tags(opened="March", git=False)),
                frames.Candidate("pa", "planner-app", "C:\\Projects\\planner-app",
                                 frames.project_tags(opened="Opened today", git=True, tests=True), best=True)]

    def test_the_best_match_comes_first_with_its_tags_in_the_page_s_tones(self) -> None:
        built = frames.from_picker(self.candidates(), question="Which planner app?", heard="add dark mode")
        made = json.loads(protocol.check_message(built.frame).text)["body"]
        self.assertEqual(made["state"], "pick")
        self.assertEqual(made["pick"]["question"], "Which planner app?")
        self.assertEqual(made["pick"]["heard"], "add dark mode")
        first, second = made["pick"]["candidates"]
        self.assertEqual((first["key"], first["best"], second["key"], second["best"]), ("pa", True, "po", False))
        self.assertEqual(first["tags"], [{"words": "Opened today", "tone": ""}, {"words": "Git \u00b7 undo works", "tone": "ok"},
                                         {"words": "Has tests", "tone": ""}])
        self.assertEqual(second["tags"][1], {"words": "No git \u00b7 undo not possible", "tone": "warn"})
        self.assertEqual(made["acts"], [{"key": "cancel", "disabled": False}])

    def test_one_best_at_most_each_folder_once_four_at_most_none_is_none(self) -> None:
        many = [frames.Candidate(f"k{n}", f"name{n}", f"C:\\p\\{n}", best=True) for n in range(6)]
        made = json.loads(protocol.check_message(frames.from_picker(many, question="?").frame).text)["body"]["pick"]
        self.assertEqual(len(made["candidates"]), 4)
        self.assertEqual([item["best"] for item in made["candidates"]], [True, False, False, False])
        twice = [frames.Candidate("a", "x", "y"), frames.Candidate("a", "z", "w"), frames.Candidate("", "n", "p"),
                 frames.Candidate("b", "", "p"), "not a candidate"]
        kept = json.loads(protocol.check_message(frames.from_picker(twice, question="").frame).text)["body"]["pick"]
        self.assertEqual([item["key"] for item in kept["candidates"]], ["a"])
        self.assertEqual(kept["question"], "Which project?")
        self.assertIsNone(frames.from_picker([], question="x"))
        self.assertIsNone(frames.from_picker(None, question="x"))

    def test_a_long_path_is_shortened_from_the_left_and_words_are_clean(self) -> None:
        long = "C:\\" + "\\".join(["folder"] * 30) + "\\planner-app"
        short = frames.short_path(long)
        self.assertLessEqual(len(short), protocol.CODE_PATH_CAP)
        self.assertTrue(short.startswith("\u2026"))
        self.assertTrue(short.endswith("planner-app"))
        self.assertEqual(frames.short_path("C:\\Projects\\planner-app"), "C:\\Projects\\planner-app")
        built = frames.from_picker([frames.Candidate("a", "ap\u202ep", "C:\\x", (("k\u202e", "red"),))], question="Q")
        item = json.loads(protocol.check_message(built.frame).text)["body"]["pick"]["candidates"][0]
        self.assertNotIn("\u202e", json.dumps(item, ensure_ascii=False))
        self.assertEqual(item["tags"][0]["tone"], "")

    def test_a_candidate_never_shows_its_words_in_its_repr(self) -> None:
        self.assertNotIn("planner", repr(self.candidates()[0]))


if __name__ == "__main__":
    unittest.main()
