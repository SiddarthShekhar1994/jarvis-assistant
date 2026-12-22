"""One-time codes, card numbers, keys and passwords never reach the planner from mail (ask.mail_secrets): every path an
Ask reads a thread by (a search, the latest mail, a briefing's card, a drafted reply, a meeting brief), before anything
trims it; LIVE's picture of the mail keeps the mail as it is; a security thread is still caught; the <mail> block's note
only with a mark. FakeRunner and invented mail only; the card numbers are the networks' test numbers."""

from __future__ import annotations

import unittest
from datetime import timedelta
from typing import Any

from briefing_reader import live
from briefing_reader.actions import parse_action_line
from briefing_reader.ask import mail, planner
from briefing_reader.ask.context import MAIL_NOTE, BriefingContext, _mail_block, thread_text
from briefing_reader.ask.mail import RECENT_QUERY, sensitive_thread, thread_from_api
from briefing_reader.ask.mail_secrets import (LEFT_OUT_NOTE, holds_mark, same_subject, scrub_thread,
                                              thread_mailboxes)
from briefing_reader.ask.modes import ModeInputs, ThreadRef
from briefing_reader.desktop import guard
from briefing_reader.recipients import mailbox_key
from tests.ask_fakes import NOW, FakeReader, gmail_message, gmail_thread, plan_stream, stream
from tests.test_ask_nudge import REPLY_LINE, SAY, nudge_request
from tests.test_ask_planner import BRIEFING_REPLY, PREP_CONFIG, PlannerTestCase, prep_meeting, prep_request

CODE, CARD, PASSWORD, KEY = "482913", "4111 1111 1111 1111", "Hunter22Zq", "ghp_FAKEfakeFAKEfake1234"
SECRETS = (CODE, "4111", PASSWORD, KEY)
BODY = (f"Your verification code is {CODE}\nThe card on file is {CARD}.\nYour temporary password is {PASSWORD}\n"
        f"Deploy with {KEY}\nSee you on Friday about order number 7731.")
AT = 1791200000000


def secret_thread(thread_id: str = "thr0000777", *, subject: str = "Budget review", body: str = BODY,
                  sender: str = "Ana Lima <ana@example.edu>") -> dict[str, Any]:
    return gmail_thread(thread_id, [gmail_message(
        "msg0000777", sender=sender, to="you@example.edu", subject=subject, body=body,
        msgid="<CAB7@mail.example.edu>", at_ms=AT)])


class ScrubThreadTests(unittest.TestCase):
    def test_every_subject_and_text_and_nothing_else(self) -> None:
        made = thread_from_api(secret_thread(subject=f"{CODE} is your Example code"), "work")
        scrubbed = scrub_thread(made)
        assert made is not None and scrubbed is not None
        for text in (scrubbed.subject, scrubbed.messages[0].subject, scrubbed.messages[0].text):
            for secret in SECRETS:
                self.assertNotIn(secret, text)
        self.assertIn(guard.SECRET_MARK, scrubbed.subject)
        self.assertIn("order number 7731", scrubbed.messages[0].text)
        self.assertEqual((scrubbed.thread_id, scrubbed.messages[0].sender), (made.thread_id, made.messages[0].sender))
        self.assertIn(CODE, made.messages[0].text)                 # the read thread itself is not changed
        self.assertEqual(scrub_thread(scrubbed), scrubbed)
        self.assertIsNone(scrub_thread(None))

    def test_a_thread_caught_before_is_still_caught(self) -> None:
        self.assertIsNotNone(mail._SENSITIVE_RE.search(guard.SECRET_MARK))   # why: the mark names a key, a password
        subjects = (f"{CODE} is your verification code", f"Your code is {CODE}", f"Use {CODE} to sign in to Example",
                    f"Password: {PASSWORD}", f"Your PIN is 4821", f"Card {CARD}", f"sign-in token={KEY}",
                    "Security alert", "Your verification code expires soon", "Bank details", "Reset your password")
        for subject in subjects:
            with self.subTest(subject=subject):
                made = thread_from_api(secret_thread(subject=subject, body="Hello"), "work")
                assert made is not None
                scrubbed = scrub_thread(made)
                assert scrubbed is not None
                if sensitive_thread(made) or scrubbed.subject != made.subject:
                    self.assertTrue(sensitive_thread(scrubbed))

    def test_the_note_only_with_a_mark(self) -> None:
        plain = thread_from_api(secret_thread(body="Can you confirm the Q4 budget by Friday?"), "work")
        assert plain is not None
        self.assertEqual(scrub_thread(plain), plain)
        self.assertFalse(holds_mark([plain]))
        self.assertEqual(_mail_block([plain], redact=False), f"{MAIL_NOTE}\n{thread_text(plain)}")
        self.assertEqual(_mail_block([plain], redact=False, note="2 of 3 read"),
                         f"{MAIL_NOTE}\n2 of 3 read\n{thread_text(plain)}")
        secret = scrub_thread(thread_from_api(secret_thread(), "work"))
        assert secret is not None
        for redact in (False, True):     # the dry run's block says it too
            self.assertEqual(_mail_block([plain, secret], redact=redact).split("\n")[1], LEFT_OUT_NOTE)
        self.assertNotIn("\n", LEFT_OUT_NOTE)


class SubjectTests(unittest.TestCase):
    def test_a_subject_is_not_cut_inside_a_card_number(self) -> None:
        subject = "Notes " * 31 + f"card {CARD} end"
        self.assertLess(subject.index(CARD), 197)                     # the 200 cut falls inside the number
        self.assertGreater(subject.index(CARD) + len(CARD), 197)
        made = thread_from_api(secret_thread(subject=subject, body="Hello"), "work")
        assert made is not None
        for text in (made.subject, made.messages[0].subject):
            self.assertNotIn("4111", text)
        honest = "Notes " * 50
        long = thread_from_api(secret_thread(subject=honest, body="Hello"), "work")
        assert long is not None
        self.assertEqual(long.subject, mail.clean_line(honest, 200))
        self.assertTrue(same_subject(f"Re: {long.subject}", long.subject))

    def test_a_cut_subject_is_refused_when_the_part_it_does_not_show_left_something_out(self) -> None:
        stem = "Minutes of the Example Robotics Club " * 3
        real = f"{stem}and your sign-in code is {CODE}"
        self.assertTrue(same_subject(f"Re: {guard.scrub_secrets(real)[0]}", real))
        self.assertTrue(same_subject(f"Re: {stem.strip()}...", f"{stem}and the agenda"))
        for shown in (stem.strip(), f"{stem}and your sign-in code is [left"):
            with self.subTest(shown=shown[-20:]):
                self.assertFalse(same_subject(f"Re: {shown}...", real))

    def test_who_is_on_the_thread_leaves_drafts_spam_and_trash_aside(self) -> None:
        messages = [gmail_message(f"msg000077{number}", sender=f"{name}@example.edu", to="you@example.edu",
                                  subject="Budget", body="Hello", msgid=f"<{name}@mail.example.edu>", at_ms=AT,
                                  labels=(label,))
                    for number, (name, label) in enumerate((("ana", "INBOX"), ("dan", "DRAFT"), ("eve", "SPAM"),
                                                            ("mal", "TRASH")))]
        self.assertEqual(thread_mailboxes(gmail_thread("thr0000777", messages)),
                         {mailbox_key("ana@example.edu"), mailbox_key("you@example.edu")})


class AskPathTests(PlannerTestCase):
    """What the planner is sent holds no secret, however the thread was read."""

    def setUp(self) -> None:
        super().setUp()
        self.reader.threads["thr0000777"] = secret_thread()

    def check(self, stdin: str) -> None:
        for secret in SECRETS:
            self.assertNotIn(secret, stdin)
        self.assertIn(guard.SECRET_MARK, stdin)
        self.assertIn(f"{MAIL_NOTE}\n{LEFT_OUT_NOTE}\n", stdin)
        self.assertIn("order number 7731", stdin)

    def search(self, query: str) -> dict[str, Any]:
        return {"say": "Looking.", "lines": [], "gmail_search": {"account": "work", "query": query, "why": "the ask"}}

    def test_a_search_and_live_keeps_the_owner_s_mail(self) -> None:
        self.reader.found = ["thr0000777"]
        ask = self.make(plan_stream(self.search("from:ana subject:budget")),
                        plan_stream({"say": "Read.", "lines": []}))
        self.stream = live.LiveStream()
        with self.assertLogs("briefing_reader", level="INFO") as logs:
            outcome = ask.plan("find Ana's budget email", live=self.stream.task(live.TASK_ASK, "request"))
        self.assertTrue(outcome.ok, outcome)
        self.check(self.stdin(1))
        for secret in SECRETS:
            self.assertNotIn(secret, "\n".join(logs.output))
        step = next(step for step in self.stream.snapshot()[0].steps if step.kind == live.MAIL_THREAD)
        self.assertIn(CODE, step.picture.mail.body)                  # the owner's picture: the mail as it is
        self.assertIn(CARD, step.picture.mail.body)
        given = next(block for block in step.blocks if block.label == "Text given to the planner")
        self.assertIn(guard.SECRET_MARK, given.text)
        self.assertNotIn(CODE, given.text)

    def test_the_latest_mail(self) -> None:
        self.reader.found = ["thr0000777"]
        ask = self.make(plan_stream(self.search(RECENT_QUERY)), plan_stream({"say": "Read.", "lines": []}))
        outcome = ask.plan("Pull the to-dos out of my most recent email that asks me to do something.")
        self.assertTrue(outcome.ok, outcome)
        self.check(self.stdin(1))

    def test_a_code_in_the_subject_keeps_the_thread_out_of_a_search(self) -> None:
        self.reader.threads["thr0000777"] = secret_thread(subject=f"{CODE} is your Example code")
        self.reader.found = ["thr0000777"]
        ask = self.make(plan_stream(self.search(RECENT_QUERY)), plan_stream({"say": "Nothing.", "lines": []}))
        outcome = ask.plan("Pull the to-dos out of my most recent email that asks me to do something.")
        self.assertTrue(outcome.ok, outcome)
        for started in self.runner.started:
            self.assertNotIn(CODE, started.stdin)
            self.assertNotIn("Example code", started.stdin)

    def test_a_briefing_card_s_thread_and_its_subject(self) -> None:
        made = secret_thread("18c0ffee00000001", subject=f"Budget review, code {CODE} to sign in: use {CARD}")
        self.reader.threads["18c0ffee00000001"] = made
        briefing = BriefingContext(pending=(parse_action_line(BRIEFING_REPLY),))
        ask = self.make(plan_stream({"say": "Drafted.", "lines": [BRIEFING_REPLY]}))
        outcome = ask.plan("reply to Ana's email: yes, Friday works", briefing=briefing)
        self.assertTrue(outcome.ok, outcome)
        self.check(self.stdin())

    def test_a_secret_where_the_trim_falls_goes_whole(self) -> None:
        filler = "word " * 1195 + "word"      # the newest message keeps 6,000 characters: the cut falls inside the number
        body = f"{filler}\ncard {CARD} and more. " + "x " * 500
        self.assertLessEqual(body.index(CARD) + len("4111 1111"), 6000 - len(mail.CUT_MARK))
        self.assertGreater(body.index(CARD) + len(CARD), 6000)
        self.reader.threads["thr0000777"] = secret_thread(body=body)
        self.reader.found = ["thr0000777"]
        ask = self.make(plan_stream(self.search("from:ana subject:budget")),
                        plan_stream({"say": "Read.", "lines": []}))
        outcome = ask.plan("find Ana's budget email")
        self.assertTrue(outcome.ok, outcome)
        self.assertNotIn("4111", self.stdin(1))


class ModePathTests(PlannerTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.write_config(PREP_CONFIG)
        self.reader = FakeReader("work", {"thr0000777": secret_thread()})
        self.sources.readers = {"work": self.reader}
        self.sources.briefs = {"work": [prep_meeting()]}

    def check(self, stdin: str) -> None:
        for secret in SECRETS:
            self.assertNotIn(secret, stdin)
        self.assertIn(f"{MAIL_NOTE}\n{LEFT_OUT_NOTE}\n", stdin)

    def test_a_drafted_reply(self) -> None:
        ask = self.make(plan_stream({"say": SAY, "question": "", "lines": [REPLY_LINE]}))
        outcome = ask.plan_mode(nudge_request())
        self.assertTrue(outcome.ok, outcome)
        self.check(self.stdin())

    def test_a_meeting_brief(self) -> None:
        participants = {"ana@example.edu": (ThreadRef("work", "thr0000777", NOW - timedelta(days=1)),)}
        ask = self.make(stream("prep_ok"))
        outcome = ask.plan_mode(prep_request("my 2 PM"), inputs=ModeInputs(participants=participants))
        self.assertTrue(outcome.ok, outcome)
        self.assertEqual(self.reader.reads[:1], ["thr0000777"])
        self.check(self.stdin())


if __name__ == "__main__":
    unittest.main()
