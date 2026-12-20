"""pcjob.state: what a PC job shows. Pure; the repr of every part holds no contents."""

from __future__ import annotations

import copy
import unittest

from briefing_reader.coder import state as cstate
from briefing_reader.pcjob import state as ps

SENTINEL = "SENTINEL-COMMAND-C:\\secret\\path"


def new() -> ps.PcJobState:
    return ps.PcJobState(job_id="j1", title="PC job", max_turns=20)


class StatusWordsTests(unittest.TestCase):
    def test_the_job_words_are_the_coders(self) -> None:
        for name in ("STARTING", "WORKING", "WAITING", "DONE", "FAILED", "STOPPED", "CAPPED", "ENDED"):
            self.assertIs(getattr(ps, name), getattr(cstate, name))

    def test_the_step_words(self) -> None:
        self.assertEqual(set(ps.STEP_STATUSES), {"waiting", "running", "done", "failed", "denied", "timed_out", "refused",
                                                 "changed", "stopped_halfway"})


class EventTests(unittest.TestCase):
    def test_init_then_words_then_a_result(self) -> None:
        state = new()
        state.apply({"type": "system", "subtype": "init", "model": "claude-fake"})
        self.assertEqual((state.status, state.model), (ps.WORKING, "claude-fake"))
        state.apply({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "text", "text": "I will look at the folder. Then I will change it."}]}})
        self.assertEqual(state.now, "I will look at the folder.")
        state.apply({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "id": "t1"}]}})
        self.assertEqual(state.now, "I will look at the folder.")                # a tool call is not words
        state.apply({"type": "result", "subtype": "success", "result": "Changed it.", "num_turns": 7})
        self.assertEqual((state.turns, state.final), (7, "Changed it."))

    def test_a_result_with_no_text_keeps_the_last_words(self) -> None:
        state = new()
        state.apply({"type": "assistant", "message": {"content": [{"type": "text", "text": "All done here."}]}})
        state.apply({"type": "result", "subtype": "success", "num_turns": 3})
        self.assertEqual(state.final, "All done here.")

    def test_odd_events_change_nothing(self) -> None:
        state = new()
        for event in ({}, {"type": "assistant"}, {"type": "assistant", "message": "x"},
                      {"type": "assistant", "message": {"content": "x"}}, {"type": "user"}, {"type": "system"}):
            state.apply(event)
        self.assertEqual((state.status, state.now, state.final, state.turns), (ps.STARTING, "", "", 0))


class StepTests(unittest.TestCase):
    def test_steps_are_numbered_and_found_by_the_call(self) -> None:
        state = new()
        first = state.add_step("Reads a folder", "Get-ChildItem C:\\x", "plain", "", ps.S_WAITING, "t1")
        second = state.add_step("Refused: a permanent delete", "Remove-Item C:\\x", "plain", "", ps.S_REFUSED, "t2")
        self.assertEqual((first.n, second.n), (1, 2))
        self.assertIs(state.step_for("t1"), first)
        self.assertIsNone(state.step_for("nope"))
        self.assertIsNone(state.step_for(""))
        self.assertEqual(state.refused, 1)

    def test_set_step_only_from_the_words_given(self) -> None:
        state = new()
        step = state.add_step("a", "b", "plain", "", ps.S_WAITING, "t1")
        state.set_step("t1", ps.S_DONE, (ps.S_RUNNING,))
        self.assertEqual(step.status, ps.S_WAITING)
        state.set_step("t1", ps.S_RUNNING)
        state.set_step("t1", ps.S_DONE, (ps.S_RUNNING,))
        self.assertEqual(step.status, ps.S_DONE)
        state.set_step("t1", "nonsense")
        self.assertEqual(step.status, ps.S_DONE)

    def test_a_job_that_ends_stops_the_running_step_halfway_and_drops_the_waiting_one(self) -> None:
        state = new()
        for tool_id, status in (("a", ps.S_RUNNING), ("b", ps.S_WAITING), ("c", ps.S_DONE), ("d", ps.S_REFUSED),
                                ("e", ps.S_FAILED), ("f", ps.S_CHANGED)):
            state.add_step("x", "y", "plain", "", status, tool_id)
        state.end_steps()
        self.assertEqual([step.status for step in state.steps], [ps.S_STOPPED, ps.S_DENIED, ps.S_DONE, ps.S_REFUSED,
                                                                 ps.S_FAILED, ps.S_CHANGED])

    def test_the_list_is_capped(self) -> None:
        state = new()
        for index in range(ps.STEP_CAP + 5):
            state.add_step("x", "y", "plain", "", ps.S_DONE, f"t{index}")
        self.assertEqual((len(state.steps), state.steps[0].n), (ps.STEP_CAP, 6))


class CardTests(unittest.TestCase):
    def test_a_card_opens_and_closes(self) -> None:
        state = new()
        state.status = ps.WORKING
        card = ps.PcAskCard("j1-1", "Reads a folder", "Get-ChildItem C:\\x", "plain", "")
        state.open_ask(card)
        self.assertEqual((state.status, state.asks, state.ask), (ps.WAITING, 1, card))
        state.close_ask("allowed")
        self.assertEqual((state.status, state.denied, state.ask, card.outcome), (ps.WORKING, 0, None, "allowed"))
        state.open_ask(card)
        state.close_ask("denied")
        self.assertEqual(state.denied, 1)
        state.close_ask("denied")                                                  # none open: nothing changes
        self.assertEqual(state.denied, 1)

    def test_finish(self) -> None:
        state = new()
        state.open_ask(ps.PcAskCard("j1-1", "a", "b", "plain", ""))
        state.finish(ps.STOPPED, "stopped", 12.5)
        self.assertEqual((state.status, state.end_reason, state.ended_at, state.ask, state.ended), (ps.STOPPED, "stopped", 12.5,
                                                                                                   None, True))


class LookTests(unittest.TestCase):
    def test_a_look_leaves_a_count_and_the_latest_kind_only(self) -> None:
        state = new()
        self.assertEqual((state.looks, state.last_look, state.look_line), (0, "", ""))
        state.looked("folder")
        self.assertEqual(state.look_line, "Looked at 1 thing")
        for kind in ("registry", "services", "display"):
            state.looked(kind)
        self.assertEqual((state.looks, state.last_look, state.look_line), (4, "display", "Looked at 4 things"))
        state.looked("C:\\not a word")                                # only a fixed word is kept
        self.assertEqual((state.looks, state.last_look), (5, ""))
        self.assertNotIn("display", repr(state))
        self.assertEqual(copy.deepcopy(state).looks, 5)


class NoContentsTests(unittest.TestCase):
    def test_no_repr_shows_a_command_a_path_or_words(self) -> None:
        state = new()
        step = state.add_step(SENTINEL, SENTINEL, "plain", "", ps.S_WAITING, SENTINEL)
        card = ps.PcAskCard("j1-1", SENTINEL, SENTINEL, "plain", "", reason=SENTINEL)
        state.open_ask(card)
        state.add_note(SENTINEL, "bad")
        state.apply({"type": "assistant", "message": {"content": [{"type": "text", "text": SENTINEL}]}})
        text = " ".join(repr(each) for each in (state, step, card, state.notes[0], ps.PcJobState("j", "t")))
        self.assertNotIn("SENTINEL", text)
        self.assertNotIn("secret", text)

    def test_the_undo_words_are_kept_with_the_step_and_never_shown_in_a_repr(self) -> None:
        state = new()
        step = state.add_step("a", "b", "plain", "file_write", ps.S_WAITING, "t1", SENTINEL)
        card = ps.PcAskCard("j1-1", "a", "b", "plain", "file_write", undo_line=SENTINEL)
        self.assertEqual((step.undo_line, step.undo_state, step.undo_reason, card.undo_line), (SENTINEL, "", "", SENTINEL))
        self.assertEqual(ps.PcAskCard("j1-1", "a", "b", "plain", "").undo_line, "")
        state.set_undo(1, ps.U_ASKS)
        self.assertEqual(state.steps[0].undo_state, "asks")
        state.set_undo(1, ps.U_REFUSED, "not_undoable")
        self.assertEqual((state.steps[0].undo_state, state.steps[0].undo_reason), ("refused", "not_undoable"))
        state.set_undo(1, "bogus", "x")                                      # not a state: nothing changes
        state.set_undo(9, ps.U_UNDONE)                                       # not a step: nothing changes
        self.assertEqual((state.steps[0].undo_state, len(state.steps)), ("refused", 1))
        state.set_undo(1, ps.U_UNDONE, "C:\\a path\\x")                      # a reason is a word: a path is dropped
        self.assertEqual((state.steps[0].undo_state, state.steps[0].undo_reason), ("undone", ""))
        self.assertEqual(copy.deepcopy(state).steps[0].undo_state, "undone")
        text = " ".join(repr(each) for each in (state, step, card))
        self.assertNotIn("SENTINEL", text)

    def test_a_snapshot_is_a_copy(self) -> None:
        state = new()
        state.add_step("x", "y", "plain", "", ps.S_WAITING, "t1")
        copied = copy.deepcopy(state)
        copied.steps[0].status = ps.S_DONE
        self.assertEqual(state.steps[0].status, ps.S_WAITING)

    def test_the_tripwire_words_are_kept_with_the_state_and_copied(self) -> None:
        state = new()
        self.assertEqual(state.tripped, ())
        state.tripped = ("firewall_public_off", "uac_off")
        self.assertEqual(copy.deepcopy(state).tripped, ("firewall_public_off", "uac_off"))
        self.assertEqual(repr(state), "PcJobState(j1, starting, 0 steps)")             # the words are not in the repr

    def test_notes_are_capped(self) -> None:
        state = new()
        for index in range(ps.NOTE_CAP + 3):
            state.add_note(f"n{index}")
        self.assertEqual(len(state.notes), ps.NOTE_CAP)


if __name__ == "__main__":
    unittest.main()
