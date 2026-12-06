"""Tests for the briefing's "is this important?" questions (less friction part B3): at most one a run, answers kept,
a later item about the same kind of thing decided from the answers with no question, never the same item twice."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from briefing_reader import rundown
from briefing_reader.briefing_prefs import (
    VERDICT_DONE,
    VERDICT_IMPORTANT,
    VERDICT_NOT_IMPORTANT,
    BriefingPrefs,
    PrefEntry,
    guess_from,
)
from tests.test_rundown import good_answer, request

NOW = datetime(2026, 11, 29, 9, 0)

UNSURE = ("Fabrikam club social", "Contoso lab open house", "Tailspin chess night", "Litware poster session",
          "Northwind trivia evening")


def question(text: str) -> rundown.Question:
    return rundown.Question(rundown.normalise_key(text), f"{text}. Is it important to you?")


def made(*texts: str) -> rundown.Rundown:
    return rundown.Rundown(say="Morning. Nothing urgent on the page.", questions=tuple(question(t) for t in texts),
                           origin=rundown.ORIGIN_CLAUDE)


class QuestionCapTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.prefs = BriefingPrefs(Path(tmp.name) / "briefing_prefs.json", clock=lambda: NOW.astimezone())

    def test_five_unsure_items_ask_one_question(self) -> None:
        shown = rundown.apply_prefs(made(*UNSURE), self.prefs, max_questions=1)
        self.assertEqual([q.key for q in shown.questions], [rundown.normalise_key(UNSURE[0])])

    def test_the_cap_comes_from_the_request_on_the_claude_path(self) -> None:
        questions = [{"key": rundown.normalise_key(t), "text": f"{t}. Important?", "choices": []} for t in UNSURE]
        one = rundown.parse_answer(good_answer(questions=questions), request(max_questions=1))
        self.assertEqual(len(one.questions), 1)
        self.assertEqual(len(rundown.apply_prefs(one, self.prefs, max_questions=1).questions), 1)

    def test_a_kept_rundown_of_three_is_cut_to_the_cap_now(self) -> None:
        shown = rundown.apply_prefs(made(*UNSURE[:3]), None, max_questions=1)
        self.assertEqual(len(shown.questions), 1)

    def test_cap_zero_never_asks(self) -> None:
        self.assertEqual(rundown.apply_prefs(made(*UNSURE), self.prefs, max_questions=0).questions, ())
        self.assertEqual(rundown.apply_prefs(made(*UNSURE), None, max_questions=0).questions, ())
        self.assertEqual(request(max_questions=0).max_questions, 0)

    def test_no_cap_given_changes_nothing(self) -> None:
        start = made(*UNSURE[:3])
        self.assertIs(rundown.apply_prefs(start, None), start)
        self.assertEqual(len(rundown.apply_prefs(start, self.prefs).questions), 3)

    def test_the_answer_is_kept_and_the_next_run_does_not_ask_again(self) -> None:
        first = rundown.apply_prefs(made(*UNSURE), self.prefs, max_questions=1)
        asked = first.questions[0]
        self.prefs.answer(asked.key, asked.text, VERDICT_NOT_IMPORTANT)
        # a new run of the same unsure items: the answered one is never asked again, the next one is
        second = rundown.apply_prefs(made(*UNSURE), self.prefs, max_questions=1)
        self.assertEqual([q.key for q in second.questions], [rundown.normalise_key(UNSURE[1])])
        # and the file was kept (a new store reads it)
        again = BriefingPrefs(self.prefs.path, clock=lambda: NOW.astimezone())
        self.assertEqual(again.verdict_for(asked.key), VERDICT_NOT_IMPORTANT)

    def test_answering_leaves_none_to_ask_in_the_same_run(self) -> None:
        shown = rundown.apply_prefs(made(*UNSURE), self.prefs, max_questions=1)
        self.prefs.answer(shown.questions[0].key, "x", VERDICT_IMPORTANT)
        self.assertEqual(rundown.apply_prefs(shown, self.prefs, max_questions=1).questions, ())


class GuessTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.prefs = BriefingPrefs(Path(tmp.name) / "briefing_prefs.json", clock=lambda: NOW.astimezone())

    def teach(self, verdict: str, *texts: str) -> None:
        for text in texts:
            self.prefs.answer(text, text, verdict)

    def test_two_agreeing_answers_decide_a_new_item_with_no_question(self) -> None:
        self.teach(VERDICT_NOT_IMPORTANT, "Jobsite digest: Fabrikam recruiter viewed your profile",
                   "Jobsite digest: Tailspin recruiter viewed your profile")
        new = "Jobsite digest: Litware recruiter viewed your profile"
        self.assertEqual(self.prefs.guess_for(new), VERDICT_NOT_IMPORTANT)
        start = made(new, *UNSURE[:1])
        shown = rundown.apply_prefs(start, self.prefs, max_questions=1)
        # the decided item is not asked; the next unsure one takes the one question
        self.assertEqual([q.key for q in shown.questions], [rundown.normalise_key(UNSURE[0])])
        self.assertEqual(shown.say, start.say)               # nothing extra said about a guess

    def test_a_decided_item_leaves_the_one_question_free_for_the_most_valuable(self) -> None:
        self.teach(VERDICT_IMPORTANT, "Career office: Fabrikam internship fair seats", "Career office: Contoso "
                   "internship fair seats")
        shown = rundown.apply_prefs(made("Career office: Tailspin internship fair seats", UNSURE[3]), self.prefs,
                                    max_questions=1)
        self.assertEqual([q.key for q in shown.questions], [rundown.normalise_key(UNSURE[3])])

    def test_one_answer_is_not_enough_to_guess(self) -> None:
        self.teach(VERDICT_NOT_IMPORTANT, "Jobsite digest: Fabrikam recruiter viewed your profile")
        new = "Jobsite digest: Litware recruiter viewed your profile"
        self.assertIsNone(self.prefs.guess_for(new))
        self.assertEqual(len(rundown.apply_prefs(made(new), self.prefs, max_questions=1).questions), 1)

    def test_answers_that_disagree_are_not_a_guess(self) -> None:
        self.teach(VERDICT_NOT_IMPORTANT, "Jobsite digest: Fabrikam recruiter viewed your profile")
        self.teach(VERDICT_IMPORTANT, "Jobsite digest: Tailspin recruiter viewed your profile")
        self.assertIsNone(self.prefs.guess_for("Jobsite digest: Litware recruiter viewed your profile"))

    def test_done_answers_never_make_a_guess(self) -> None:
        self.teach(VERDICT_DONE, "Jobsite digest: Fabrikam recruiter viewed your profile",
                   "Jobsite digest: Tailspin recruiter viewed your profile")
        self.assertIsNone(self.prefs.guess_for("Jobsite digest: Litware recruiter viewed your profile"))

    def test_a_different_kind_of_thing_is_not_guessed(self) -> None:
        self.teach(VERDICT_NOT_IMPORTANT, "Jobsite digest: Fabrikam recruiter viewed your profile",
                   "Jobsite digest: Tailspin recruiter viewed your profile")
        self.assertIsNone(self.prefs.guess_for("Chess club tournament signup"))
        self.assertIsNone(self.prefs.guess_for(""))

    def test_an_important_guess_ranks_a_matching_item_first(self) -> None:
        self.teach(VERDICT_IMPORTANT, "Career office: Fabrikam internship fair seats",
                   "Career office: Contoso internship fair seats")
        item = rundown.RundownItem(key="career office tailspin internship fair seats",
                                   title="Career office: Tailspin internship fair seats", rank=2)
        other = rundown.RundownItem(key="sam script", title="Sam's video script", rank=1)
        start = rundown.Rundown(say="Hi there you.", items=(other, item),
                                questions=(question("Career office: Tailspin internship fair seats"),))
        shown = rundown.apply_prefs(start, self.prefs, max_questions=1)
        self.assertEqual(shown.questions, ())
        self.assertEqual(shown.items[0].key, item.key)

    def test_a_guess_is_never_written(self) -> None:
        self.teach(VERDICT_NOT_IMPORTANT, "Jobsite digest: Fabrikam recruiter viewed your profile",
                   "Jobsite digest: Tailspin recruiter viewed your profile")
        before = self.prefs.path.read_bytes()
        rundown.apply_prefs(made("Jobsite digest: Litware recruiter viewed your profile"), self.prefs,
                            max_questions=1)
        self.assertEqual(self.prefs.path.read_bytes(), before)
        self.assertEqual(len(self.prefs), 2)

    def test_guess_from_works_on_plain_entries(self) -> None:
        entries = [PrefEntry("jobsite fabrikam recruiter viewed profile", "", VERDICT_IMPORTANT),
                   PrefEntry("jobsite tailspin recruiter viewed profile", "", VERDICT_IMPORTANT)]
        self.assertEqual(guess_from(entries, "Jobsite Litware recruiter viewed profile"), VERDICT_IMPORTANT)
        self.assertIsNone(guess_from([], "Jobsite Litware recruiter viewed profile"))

    def test_the_fallbacks_stale_question_is_not_asked_when_decided(self) -> None:
        plain = rundown.fallback_rundown(request(max_questions=3))
        self.assertTrue(plain.questions)
        entries = []
        for stale in plain.questions:
            entries += [PrefEntry(stale.key + " alpha", "", VERDICT_NOT_IMPORTANT),
                        PrefEntry(stale.key + " beta", "", VERDICT_NOT_IMPORTANT)]
        decided = rundown.fallback_rundown(request(max_questions=3, prefs=entries))
        self.assertEqual(decided.questions, ())
        capped = rundown.fallback_rundown(request(max_questions=1))
        self.assertLessEqual(len(capped.questions), 1)


if __name__ == "__main__":
    unittest.main()
