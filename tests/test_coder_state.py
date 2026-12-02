"""coder.state (PLAN-coder section 2): Claude Code's stream-json events and Jarvis's own decisions folded into one JobState.
Pure: no process, no file but the optional spike recording. Every name and word is invented."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from briefing_reader.coder import policy
from briefing_reader.coder import state as cstate
from briefing_reader.coder.state import JobState, diff_lines, first_sentence, parse_tests

SPIKE = Path(r"C:\Jarvis-move\work\coder\spike\events-run1.jsonl")


def job(folder: str = "") -> JobState:
    return JobState(job_id="j1", title="Add sub", project="proj", task="add a sub function", folder=folder)


def assistant(*blocks: dict, parent: str | None = None) -> dict:
    return {"type": "assistant", "message": {"role": "assistant", "content": list(blocks)}, "parent_tool_use_id": parent}


def tool_use(tool_id: str, name: str, **given: object) -> dict:
    return {"type": "tool_use", "id": tool_id, "name": name, "input": given}


def tool_result(tool_id: str, content: str, decision: str = "accept", parent: str | None = None) -> dict:
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tool_id, "content": content}]}, "parent_tool_use_id": parent,
        "tool_result_meta": [{"id": tool_id, "permission_decision": {"decision": decision, "source": "config"}}]}


class ParseTestsTests(unittest.TestCase):
    def test_jest(self) -> None:
        self.assertEqual(parse_tests("Tests:       3 passed, 3 total\nTime: 1s"), (3, 3, 0))
        self.assertEqual(parse_tests("Tests:       1 failed, 2 passed, 3 total"), (3, 2, 1))
        self.assertEqual(parse_tests("Tests:       1 skipped, 2 passed, 3 total"), (3, 2, 0))

    def test_vitest(self) -> None:
        self.assertEqual(parse_tests(" Test Files  1 passed (1)\n      Tests  4 passed (4)\n"), (4, 4, 0))
        self.assertEqual(parse_tests("      Tests  1 failed | 4 passed (5)\n"), (5, 4, 1))

    def test_pytest(self) -> None:
        self.assertEqual(parse_tests("===== 5 passed in 0.12s ====="), (5, 5, 0))
        self.assertEqual(parse_tests("===== 1 failed, 4 passed, 1 warning in 0.30s ====="), (5, 4, 1))
        self.assertEqual(parse_tests("....\n4 passed in 0.02s\n"), (4, 4, 0))
        self.assertEqual(parse_tests("1 failed, 3 passed in 0.5s"), (4, 3, 1))

    def test_unittest(self) -> None:
        self.assertEqual(parse_tests("....\n----\nRan 4 tests in 0.003s\n\nOK\n"), (4, 4, 0))
        self.assertEqual(parse_tests("Ran 1 test in 0.001s\n\nOK"), (1, 1, 0))
        self.assertEqual(parse_tests("Ran 5 tests in 0.010s\n\nFAILED (failures=2)\n"), (5, 3, 2))
        self.assertEqual(parse_tests("Ran 5 tests in 0.010s\n\nFAILED (failures=1, errors=1)\n"), (5, 3, 2))
        self.assertEqual(parse_tests("Ran 5 tests in 0.010s\n\nFAILED (errors=1)\n"), (5, 4, 1))

    def test_cargo(self) -> None:
        self.assertEqual(parse_tests("test result: ok. 7 passed; 0 failed; 0 ignored; 0 measured"), (7, 7, 0))
        self.assertEqual(parse_tests("test result: FAILED. 6 passed; 1 failed; 0 ignored"), (7, 6, 1))

    def test_go(self) -> None:
        verbose = "=== RUN   TestA\n--- PASS: TestA (0.00s)\n=== RUN   TestB\n--- PASS: TestB (0.00s)\nPASS\nok  \texample.test/pkg\t0.004s\n"
        self.assertEqual(parse_tests(verbose), (2, 2, 0))
        self.assertEqual(parse_tests("ok  \texample.test/a\t0.004s\nok  \texample.test/b\t(cached)\n"), (2, 2, 0))
        failing = "--- FAIL: TestB (0.00s)\n    b_test.go:9: nope\nFAIL\nFAIL\texample.test/pkg\t0.005s\nFAIL\n"
        self.assertEqual(parse_tests(failing), (1, 0, 1))
        mixed = "ok  \texample.test/a\t0.004s\n--- FAIL: TestB (0.00s)\nFAIL\nFAIL\texample.test/b\t0.005s\n"
        self.assertEqual(parse_tests(mixed), (2, 1, 1))
        self.assertEqual(parse_tests("FAIL\texample.test/c [build failed]\n"), (1, 0, 1))

    def test_nothing_and_the_newest_wins(self) -> None:
        self.assertIsNone(parse_tests(""))
        self.assertIsNone(parse_tests("hello world\nall fine"))
        self.assertIsNone(parse_tests("nothing in 3s"))
        text = "Ran 2 tests in 0.001s\n\nFAILED (failures=1)\n\n...later...\nRan 2 tests in 0.001s\n\nOK\n"
        self.assertEqual(parse_tests(text), (2, 2, 0))
        mixed = "Tests:       1 failed, 2 passed, 3 total\n===== 9 passed in 0.12s ====="
        self.assertEqual(parse_tests(mixed), (9, 9, 0))


class TextTests(unittest.TestCase):
    def test_first_sentence(self) -> None:
        self.assertEqual(first_sentence("I'll read `app.py` first. Then edit it."), "I'll read app.py first.")
        self.assertEqual(first_sentence("**Done** with it!  More words."), "Done with it!")
        self.assertEqual(first_sentence("no stop at all here"), "no stop at all here")
        self.assertEqual(first_sentence(""), "")
        self.assertEqual(first_sentence(None), "")
        long = first_sentence("word " * 80)
        self.assertLessEqual(len(long), cstate.NOW_CAP)
        self.assertTrue(long.endswith("…"))

    def test_diff_lines(self) -> None:
        got = diff_lines("Edit", {"old_string": "a\nb\nc\n", "new_string": "a\nB\nc\nd\n"})
        self.assertEqual(got, [("-", "b"), ("+", "B"), ("+", "d")])
        self.assertEqual(diff_lines("Write", {"content": "x\ny\n"}), [("+", "x"), ("+", "y")])
        multi = diff_lines("MultiEdit", {"edits": [{"old_string": "one", "new_string": "uno"},
                                                    {"old_string": "two", "new_string": "two\nthree"}]})
        self.assertEqual(multi, [("-", "one"), ("+", "uno"), ("+", "three")])
        self.assertEqual(diff_lines("Edit", {}), [])
        self.assertEqual(diff_lines("Edit", {"old_string": "same", "new_string": "same"}), [])


class ApplyTests(unittest.TestCase):
    """The event shapes of the real thing (Claude Code 2.1.325), cut down."""

    def test_init_sets_working_and_the_model(self) -> None:
        state = job()
        self.assertEqual(state.status, cstate.STARTING)
        state.apply({"type": "system", "subtype": "init", "model": "claude-opus-5-5"})
        self.assertEqual((state.status, state.model), (cstate.WORKING, "claude-opus-5-5"))

    def test_the_spike_run(self) -> None:
        state = job()
        state.apply({"type": "system", "subtype": "init", "model": "m"})
        state.apply(assistant(tool_use("r1", "Read", file_path="app.py")))
        self.assertEqual((state.phase, state.log[-1].verb, state.log[-1].text), (cstate.READ, "READ", "app.py"))
        state.apply(tool_result("r1", "1\tdef add(a, b):"))
        state.apply(assistant(tool_use("a1", "Agent", description="Add sub", subagent_type="coder", prompt="x")))
        self.assertEqual((state.log[-1].verb, state.log[-1].text), ("HAND", "coder: Add sub"))
        state.apply({"type": "system", "subtype": "task_started", "tool_use_id": "a1", "description": "Add sub"})
        self.assertEqual(state.open_tasks, 1)
        state.apply({"type": "system", "subtype": "task_progress", "tool_use_id": "a1", "description": "Editing app.py"})
        self.assertEqual(state.now, "Editing app.py")
        state.apply(assistant(tool_use("g1", "Grep", pattern="def "), parent="a1"))
        self.assertEqual((state.log[-1].verb, state.log[-1].agent), ("SEARCH", "coder"))
        state.apply({"type": "system", "subtype": "task_notification", "tool_use_id": "a1", "status": "completed"})
        self.assertEqual(state.open_tasks, 0)
        state.apply(assistant({"type": "text", "text": "The helper added it. Now the tests."}))
        self.assertEqual(state.now, "The helper added it.")
        state.apply({"type": "result", "subtype": "success", "is_error": False, "num_turns": 6,
                     "result": "Added sub().\nIt is in app.py and tested."})
        self.assertEqual((state.turns, state.end_reason, state.summary_title), (6, "done", "Added sub()"))
        self.assertIn("tested", state.summary)

    def test_a_rejected_read_is_a_denied_row(self) -> None:
        state = job()
        state.apply(assistant(tool_use("r1", "Read", file_path=".env")))
        state.apply(tool_result("r1", "denied", decision="reject"))
        self.assertEqual((state.log[-1].verb, state.log[-1].tone), ("DENIED", "bad"))

    def test_phases_come_and_go(self) -> None:
        state = job()
        self.assertEqual(state.phase, cstate.READ)
        state.apply(assistant({"type": "text", "text": "Here is the plan."}))
        self.assertEqual(state.phase, cstate.PLAN)
        decision = policy.Decision(policy.ALLOW, policy.K_EDIT, "Change a file")
        state.note_decision("Edit", {"file_path": "app.py", "old_string": "a", "new_string": "b"}, decision, "lead")
        self.assertEqual((state.phase, state.passed), (cstate.CHANGE, [cstate.READ, cstate.PLAN]))
        state.apply(assistant(tool_use("r2", "Read", file_path="app.py")))
        self.assertEqual(state.phase, cstate.READ)          # back again: CHANGE counts as passed
        self.assertIn(cstate.CHANGE, state.passed)
        state.finish(cstate.DONE, "done", 5.0)
        self.assertEqual((state.phase, state.status), (cstate.CHECK, cstate.DONE))
        self.assertEqual(state.passed, [cstate.READ, cstate.PLAN, cstate.CHANGE, cstate.TEST])

    def test_a_test_run_is_read_back_from_its_output(self) -> None:
        state = job()
        allow = policy.Decision(policy.ALLOW, policy.K_TEST, "Run the tests")
        state.apply(assistant(tool_use("b1", "Bash", command="python -m unittest")))
        state.note_decision("Bash", {"command": "python -m unittest"}, allow, "lead", "b1")
        self.assertEqual((state.phase, state.log[-1].verb), (cstate.TEST, "RUN"))
        state.apply(tool_result("b1", "Ran 3 tests in 0.002s\n\nFAILED (failures=1)"))
        self.assertEqual((state.tests.ran, state.tests.passed, state.tests.failed, state.tests.ok), (3, 2, 1, False))
        self.assertEqual((state.tests.runs, state.log[-1].tone), (1, "bad"))
        self.assertIn("2 / 3 pass", state.log[-1].text)
        state.apply(assistant(tool_use("b2", "Bash", command="python -m unittest")))
        state.note_decision("Bash", {"command": "python -m unittest"}, allow, "lead", "b2")
        state.apply(tool_result("b2", "Ran 3 tests in 0.002s\n\nOK"))
        self.assertEqual((state.tests.ok, state.tests.runs, state.log[-1].tone), (True, 2, "good"))

    def test_output_with_no_counts_falls_back_to_the_error_flag(self) -> None:
        state = job()
        allow = policy.Decision(policy.ALLOW, policy.K_TEST, "Run the tests")
        state.apply(assistant(tool_use("b1", "Bash", command="make test")))
        state.note_decision("Bash", {"command": "make test"}, allow, "lead", "b1")
        state.apply(tool_result("b1", "all fine"))
        self.assertEqual((state.tests.ok, state.tests.ran), (True, 0))
        self.assertTrue(state.log[-1].text.endswith("passed"))

    def test_error_results(self) -> None:
        state = job()
        state.apply({"type": "result", "subtype": "error_max_turns", "is_error": True, "num_turns": 40, "result": ""})
        self.assertEqual(state.end_reason, "max_turns")
        state.apply({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "It broke."})
        self.assertEqual(state.end_reason, "error")

    def test_odd_events_do_nothing(self) -> None:
        state = job()
        for event in ({"type": "rate_limit_event"}, {"type": "assistant", "message": "x"}, {"type": "user"},
                      {"type": "user", "message": {"content": "text"}}, {"type": "system"}, {}):
            state.apply(event)
        self.assertEqual((state.status, len(state.log)), (cstate.STARTING, 0))

    def test_the_log_is_capped(self) -> None:
        state = job()
        for number in range(cstate.LOG_CAP + 25):
            state.add_log("NOTE", f"row {number}")
        self.assertEqual(len(state.log), cstate.LOG_CAP)
        self.assertEqual(state.log[-1].text, f"row {cstate.LOG_CAP + 24}")


class DecisionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory(prefix="coder-state-")
        self.folder = os.path.realpath(self.dir.name)
        Path(self.folder, "old.py").write_text("x\n")

    def tearDown(self) -> None:
        self.dir.cleanup()

    def test_edits_add_up_per_file_and_the_newest_is_last(self) -> None:
        state = job(self.folder)
        allow = policy.Decision(policy.ALLOW, policy.K_EDIT, "Change a file")
        state.note_decision("Edit", {"file_path": os.path.join(self.folder, "old.py"), "old_string": "x", "new_string": "y"},
                            allow, "coder")
        state.note_decision("Write", {"file_path": "new.py", "content": "a\nb\n"}, allow, "coder")
        state.note_decision("Edit", {"file_path": "old.py", "old_string": "y", "new_string": "z\nw"}, allow, "coder")
        self.assertEqual(list(state.files), ["new.py", "old.py"])
        self.assertTrue(state.files["new.py"].new)
        self.assertFalse(state.files["old.py"].new)
        self.assertEqual((state.files["old.py"].added, state.files["old.py"].removed), (3, 2))
        self.assertEqual(state.latest_path, "old.py")
        self.assertEqual(state.latest_lines, [("-", "y"), ("+", "z"), ("+", "w")])
        self.assertEqual([row.verb for row in state.log], ["EDIT", "WRITE", "EDIT"])
        self.assertEqual(state.log[0].agent, "coder")
        state.set_counts("old.py", 1, 1)
        self.assertEqual((state.files["old.py"].added, state.files["old.py"].removed), (1, 1))
        state.set_counts("missing.py", 9, 9)
        self.assertNotIn("missing.py", state.files)

    def test_a_refusal_is_a_bad_row_and_counts(self) -> None:
        state = job(self.folder)
        refuse = policy.Decision(policy.REFUSE, policy.K_SECRET, "Change a secret file")
        state.note_decision("Write", {"file_path": ".env"}, refuse, "lead")
        self.assertEqual((state.denied, state.log[-1].verb, state.log[-1].tone), (1, "REFUSED", "bad"))
        self.assertEqual(len(state.files), 0)

    def test_a_card_opens_and_closes(self) -> None:
        state = job()
        card = cstate.AskCard("j1-1", "Install a package", "npm install left-pad", "Downloads code.", policy.K_INSTALL)
        state.open_ask(card)
        self.assertEqual((state.status, state.asks, state.ask), (cstate.WAITING, 1, card))
        self.assertEqual(state.log[-1].verb, "ASK")
        state.close_ask("denied")
        self.assertEqual((state.status, state.ask, state.denied, card.outcome), (cstate.WORKING, None, 1, "denied"))
        self.assertTrue(state.log[-1].text.endswith("denied"))
        state.open_ask(card)
        state.close_ask("allowed")
        self.assertEqual((state.denied, state.status), (1, cstate.WORKING))
        state.close_ask("denied")                       # none open: nothing happens
        self.assertEqual(state.denied, 1)

    def test_relative_paths(self) -> None:
        state = job(self.folder)
        self.assertEqual(state.relative(os.path.join(self.folder, "a", "b.py")), "a/b.py")
        self.assertEqual(state.relative("a\\b.py"), "a/b.py")
        self.assertEqual(state.relative(""), "")
        outside = os.path.join(os.path.dirname(self.folder), "elsewhere", "x.py")
        self.assertEqual(state.relative(outside), "x.py")

    def test_repr_holds_no_words(self) -> None:
        state = job(self.folder)
        state.note_decision("Write", {"file_path": "secretish_name.py", "content": "x"},
                            policy.Decision(policy.ALLOW, policy.K_EDIT, "Change a file"), "lead")
        self.assertNotIn("secretish", repr(state))
        self.assertNotIn("sub function", repr(state))
        self.assertEqual(repr(state), "JobState(j1, starting, change, 1 files)")

    def test_the_pieces_of_a_job_show_no_words_in_their_repr(self) -> None:
        card = cstate.AskCard("j1-1", "Install SECRETWHAT", "npm install SECRETCMD", "writes SECRETPATH", policy.K_INSTALL,
                              reason="SECRETSAID", agent="coder")
        row = cstate.LogRow("EDIT", "SECRETPATH/file.py", "coder")
        change = cstate.FileChange("SECRETPATH/file.py", 4, 2, True)
        for text in (repr(card), repr(row), repr(change), repr([card, row, change]), str(card), str(row), str(change)):
            self.assertNotIn("SECRET", text)
            self.assertNotIn("npm", text)
            self.assertNotIn("file.py", text)
        self.assertEqual(repr(card), f"AskCard(j1-1, {policy.K_INSTALL}, coder, open)")
        self.assertEqual(repr(row), "LogRow(EDIT, coder, -)")
        self.assertEqual(repr(change), "FileChange(+4 -2, new=True)")
        state = job()
        state.open_ask(card)
        state.add_log("RUN", "SECRETCMD --flag")
        self.assertNotIn("SECRET", repr(state))

    def test_finish_stamps_the_end(self) -> None:
        state = job()
        state.open_ask(cstate.AskCard("a", "x", "y", "z", policy.K_COMMAND))
        state.finish(cstate.STOPPED, "stopped", 12.5)
        self.assertEqual((state.status, state.end_reason, state.ended_at, state.ask, state.ended),
                         (cstate.STOPPED, "stopped", 12.5, None, True))


@unittest.skipUnless(SPIKE.is_file(), "the spike recording is not on this PC")
class SpikeRecordingTests(unittest.TestCase):
    def test_every_recorded_event_applies(self) -> None:
        state = job()
        count = 0
        for line in SPIKE.read_text(encoding="utf-8").splitlines():
            if line.strip():
                state.apply(json.loads(line))
                count += 1
        self.assertGreater(count, 30)
        self.assertEqual(state.end_reason, "done")
        self.assertEqual(state.open_tasks, 0)
        self.assertTrue(state.summary_title)
        self.assertGreaterEqual(state.turns, 1)
        self.assertTrue(any(row.verb == "HAND" for row in state.log))
        self.assertTrue(any(row.verb == "DENIED" for row in state.log))


if __name__ == "__main__":
    unittest.main()
