"""Weekly review part 4: the typed or said "weekly review" (review_say) and how the Ask bar's words gate uses it (ui.AppController).

Covered: the phrases it takes ("weekly review", "how was my week", "review my week", "review last week" and close variants, with a polite
lead and tail), the look-alikes it leaves to Ask ("review this doc", "what's on next week", "weekly report for Dana"), that it never takes
a next_up_say phrase and next_up_say never takes its, the gate's order (the review first, then Later / Schedule, then an ordinary Ask),
and the app's answer on a stand-in window (the one line to the conversation, the bar and the voice; no planner run; "so far" kept).
Every name is made up."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from briefing_reader import next_up_say, review_say, ui

REVIEW_PHRASES = (
    "weekly review", "Weekly Review.", "my weekly review", "the weekly review", "show me my weekly review",
    "Jarvis, do the weekly review please", "can you show me the weekly review", "let's do my weekly review",
    "open the weekly review now", "week in review", "weekly recap", "give me a weekly recap", "review my week",
    "review the week so far", "recap my week", "how was my week", "How was my week?", "how's my week going",
    "how did my week go", "how did the week go", "how is the week going so far", "hey jarvis how was my week",
)
LAST_PHRASES = ("review last week", "Review my last week.", "how was last week", "how did last week go", "recap last week")
LOOK_ALIKES = (
    "review this doc", "review the Contoso doc", "what's on next week", "what's next week like", "weekly report for Dana",
    "weekly review meeting with Dana", "weekly review of the Fabrikam project", "review next week's plan",
    "what is my weekly review schedule", "postpone the weekly review to tomorrow", "how was my day", "how was the meeting",
    "weekly", "review", "week", "summarize my week of emails from Dana", "reply to the weekly review email", "",
)
NEXT_UP_PHRASES = (
    "I'll do the Fabrikam survey tonight at 8", "postpone the survey to tomorrow", "schedule the Contoso demo for tomorrow afternoon",
    "remind me about the survey tonight", "undo", "push the lab write-up to the weekend", "do the lab write-up Saturday at 10",
)


class ParseTests(unittest.TestCase):
    def test_the_phrases_it_takes(self) -> None:
        for text in REVIEW_PHRASES:
            with self.subTest(text=text):
                self.assertEqual(review_say.parse(text), review_say.Said(last=False))

    def test_last_week_is_marked(self) -> None:
        for text in LAST_PHRASES:
            with self.subTest(text=text):
                self.assertEqual(review_say.parse(text), review_say.Said(last=True))

    def test_the_look_alikes_are_left_to_ask(self) -> None:
        for text in LOOK_ALIKES:
            with self.subTest(text=text):
                self.assertIsNone(review_say.parse(text))

    def test_not_text_and_too_long(self) -> None:
        self.assertIsNone(review_say.parse(None))
        self.assertIsNone(review_say.parse(7))
        self.assertIsNone(review_say.parse("weekly review " + "x" * 200))

    def test_it_and_next_up_say_never_take_each_others_words(self) -> None:
        for text in NEXT_UP_PHRASES:
            with self.subTest(text=text):
                self.assertIsNone(review_say.parse(text))
        for text in (*REVIEW_PHRASES, *LAST_PHRASES):
            with self.subTest(text=text):
                self.assertIsNone(next_up_say.parse(text))


class _Calls:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, bool]] = []

    def gate(self, name: str, taken: bool):
        def run(text: str, spoken: bool) -> bool:
            self.calls.append((name, text, spoken))
            return taken
        return run


class GateOrderTests(unittest.TestCase):
    """AppController._words_gate: the review's words first, then next-up's, on a stand-in."""

    def window(self, *, review_taken: bool = False, next_taken: bool = False):
        calls = _Calls()
        fake = SimpleNamespace(_review_say=calls.gate("review", review_taken), _next_up_say=calls.gate("next_up", next_taken))
        return fake, calls

    def test_the_review_goes_first_and_a_taken_phrase_stops_there(self) -> None:
        fake, calls = self.window(review_taken=True)
        self.assertTrue(ui.AppController._words_gate(fake, "weekly review", False))
        self.assertEqual(calls.calls, [("review", "weekly review", False)])

    def test_what_the_review_leaves_goes_to_next_up_then_to_ask(self) -> None:
        fake, calls = self.window(next_taken=True)
        self.assertTrue(ui.AppController._words_gate(fake, "postpone the survey to tomorrow", True))
        self.assertEqual([name for name, *_ in calls.calls], ["review", "next_up"])
        fake, calls = self.window()
        self.assertFalse(ui.AppController._words_gate(fake, "what's the weather", False))
        self.assertEqual([name for name, *_ in calls.calls], ["review", "next_up"])

    def test_the_real_review_gate_does_not_eat_next_up_words(self) -> None:
        for text in NEXT_UP_PHRASES:
            with self.subTest(text=text):
                fake = SimpleNamespace(state=ui.STATE_READING, weekly_review=SimpleNamespace(ask=lambda *a, **k: self.fail("asked")))
                self.assertFalse(ui.AppController._review_say(fake, text, False))


class AppAnswerTests(unittest.TestCase):
    """AppController._review_say on a stand-in window with a fake controller that answers at once."""

    def window(self, *, review, line: str = "", speak: bool = True, state=None, ask_ok: bool = True):
        said: list[tuple[str, str]] = []
        asked: list[bool] = []
        chat: list[str] = []
        notes: list[tuple[str, str]] = []

        def ask(done, *, last=False) -> bool:
            asked.append(last)
            if ask_ok:
                done(review, line)
            return ask_ok

        fake = SimpleNamespace(
            state=ui.STATE_READING if state is None else state, weekly_review=SimpleNamespace(ask=ask),
            config=SimpleNamespace(assistant=SimpleNamespace(speak_replies=speak)), said=said, asked=asked, chat=chat, notes=notes,
            ask=SimpleNamespace(show_note=lambda text, hud_text="": notes.append((text, hud_text))))
        fake._you = lambda text: chat.append(f"YOU {text}")
        fake._jarvis = lambda text, **kw: chat.append(f"JARVIS {text}")
        fake._say = lambda kind, text, **kw: said.append((kind, text)) or True
        return fake

    def test_the_line_goes_to_the_conversation_the_bar_and_the_voice(self) -> None:
        line = "Week so far: 4 hours booked, 3 things done, 1 slipped. It's on your board."
        fake = self.window(review=object(), line=line)
        self.assertTrue(ui.AppController._review_say(fake, "how was my week", False))
        self.assertEqual(fake.chat, ["YOU how was my week", f"JARVIS {line}"])
        self.assertEqual(fake.notes, [(line, line)])
        self.assertEqual(fake.said, [(ui.KIND_RESULT, line)])
        self.assertEqual(fake.asked, [False])

    def test_last_week_is_asked_for_and_a_muted_reply_is_text_only(self) -> None:
        fake = self.window(review=object(), line="Week in review: nothing done, and nothing slipped. It's on your board.", speak=False)
        self.assertTrue(ui.AppController._review_say(fake, "review last week", True))
        self.assertEqual(fake.asked, [True])
        self.assertEqual(fake.said, [])

    def test_a_review_that_could_not_be_made_says_so(self) -> None:
        fake = self.window(review=None)
        self.assertTrue(ui.AppController._review_say(fake, "weekly review", False))
        self.assertIn(f"JARVIS {review_say.FAILED_LINE}", fake.chat)

    def test_a_controller_that_will_not_ask_says_so_too(self) -> None:
        fake = self.window(review=object(), ask_ok=False)
        self.assertTrue(ui.AppController._review_say(fake, "weekly review", False))
        self.assertIn(f"JARVIS {review_say.FAILED_LINE}", fake.chat)

    def test_other_words_closing_app_and_no_controller_are_an_ordinary_ask(self) -> None:
        fake = self.window(review=object(), line="x")
        for text in LOOK_ALIKES:
            self.assertFalse(ui.AppController._review_say(fake, text, False), text)
        self.assertEqual((fake.chat, fake.asked), ([], []))
        closing = self.window(review=object(), line="x", state=ui.STATE_QUITTING)
        self.assertFalse(ui.AppController._review_say(closing, "weekly review", False))
        none = self.window(review=object(), line="x")
        none.weekly_review = None
        self.assertFalse(ui.AppController._review_say(none, "weekly review", False))


if __name__ == "__main__":
    unittest.main()
