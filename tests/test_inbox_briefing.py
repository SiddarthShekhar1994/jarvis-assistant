"""Tests for what the morning inbox run tells the briefing (chief of staff part 1): standing.inbox.latest_inbox_counts
reads today's inbox run files, rundown.build_request takes them (one fenced data line, one sentence for the say), the
Claude answer's say and the fallback's both get "While you slept I filed N emails, drafted N replies and flagged N as
urgent." (a part that is 0 left out, nothing when there was no run today). The page is tests/fixtures/briefing_page_
2026_11_29.txt (invented names); no model ever runs."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from briefing_reader import rundown
from briefing_reader.standing.inbox import InboxCounts, latest_inbox_counts
from briefing_reader.standing.store import RunFiles, StandingFiles, new_run_id, stamp
from tests.test_rundown import NOW, request

SLEPT = "While you slept I "
COUNTS = InboxCounts({"newsletter": 14, "receipt": 6, "alert": 3}, drafted=3, urgent=2)


class SentenceTests(unittest.TestCase):

    def test_all_three_parts(self) -> None:
        self.assertEqual(rundown.inbox_sentence(COUNTS),
                         "While you slept I filed 23 emails, drafted 3 replies and flagged 2 as urgent.")

    def test_a_part_that_is_zero_is_left_out(self) -> None:
        self.assertEqual(rundown.inbox_sentence(InboxCounts({"newsletter": 1}, 0, 0)),
                         "While you slept I filed 1 email.")
        self.assertEqual(rundown.inbox_sentence(InboxCounts({}, 1, 0)), "While you slept I drafted 1 reply.")
        self.assertEqual(rundown.inbox_sentence(InboxCounts({"alert": 4}, 0, 1)),
                         "While you slept I filed 4 emails and flagged 1 as urgent.")
        self.assertEqual(rundown.inbox_sentence(InboxCounts({}, 2, 2)),
                         "While you slept I drafted 2 replies and flagged 2 as urgent.")

    def test_nothing_when_there_was_no_run_or_it_did_nothing(self) -> None:
        self.assertEqual(rundown.inbox_sentence(None), "")
        self.assertEqual(rundown.inbox_sentence(InboxCounts({"newsletter": 0}, 0, 0)), "")
        self.assertEqual(rundown.inbox_sentence(InboxCounts()), "")

    def test_bad_numbers_count_as_zero(self) -> None:
        self.assertEqual(rundown.inbox_sentence(InboxCounts({"x": -4, "y": True, "z": "7"}, 1.5, None)), "")  # type: ignore[arg-type]


class RequestTests(unittest.TestCase):

    def test_the_prompt_gets_one_fenced_data_line_and_the_request_the_sentence(self) -> None:
        plain = request()
        with_inbox = request(inbox=COUNTS)
        self.assertNotIn("INBOX", plain.prompt)
        self.assertEqual(plain.inbox_say, "")
        nonce = with_inbox.nonce
        self.assertIn(f"<<<INBOX {nonce}>>>\nfiled 23 (3 alert, 14 newsletter, 6 receipt) | drafted 3 | urgent 2\n"
                      f"<<<END INBOX {nonce}>>>", with_inbox.prompt)
        self.assertIn("INBOX what the morning inbox run did", with_inbox.prompt)
        self.assertEqual(with_inbox.inbox_say, rundown.inbox_sentence(COUNTS))
        self.assertTrue(with_inbox.prompt.rstrip().endswith("Answer with the JSON only."))
        # everything else in the prompt is as it was without the run
        before = plain.prompt.replace(plain.nonce, "N")
        after = with_inbox.prompt.replace(nonce, "N")
        self.assertEqual(after.count("<<<"), before.count("<<<") + 2)

    def test_a_run_that_did_nothing_still_gets_its_data_line_but_no_sentence(self) -> None:
        zero = request(inbox=InboxCounts())
        self.assertIn("INBOX", zero.prompt)
        self.assertEqual(zero.inbox_say, "")
        self.assertEqual(zero.cache_key, request().cache_key)

    def test_the_cache_key_follows_the_counts(self) -> None:
        keys = {request().cache_key, request(inbox=COUNTS).cache_key, request(inbox=InboxCounts({"alert": 1})).cache_key}
        self.assertEqual(len(keys), 3)
        self.assertEqual(request(inbox=COUNTS).cache_key, request(inbox=COUNTS).cache_key)


class SayTests(unittest.TestCase):

    def answer(self, say: str) -> dict:
        return {"say": say, "items": [], "opportunities": [], "newsletters": [], "questions": []}

    def test_the_models_say_gets_the_sentence_as_its_second_sentence_once(self) -> None:
        req = request(inbox=COUNTS)
        made = rundown.parse_answer(self.answer("Good morning. Two things need you today. Then the day is clear."), req)
        self.assertEqual(made.say, "Good morning. While you slept I filed 23 emails, drafted 3 replies and flagged 2 as "
                                   "urgent. Two things need you today. Then the day is clear.")
        again = rundown.parse_answer(self.answer("Good morning. While you slept I filed 23 emails. Two things."), req)
        self.assertEqual(again.say.count("While you slept"), 1)
        self.assertEqual(rundown.parse_answer(self.answer("Good morning. Two things need you today."), request()).say,
                         "Good morning. Two things need you today.")

    def test_the_sentence_has_room_when_the_say_is_long(self) -> None:
        long_say = " ".join(f"Sentence number {n} of the morning." for n in range(1, 40))
        made = rundown.parse_answer(self.answer(long_say), request(inbox=COUNTS))
        self.assertIn(rundown.inbox_sentence(COUNTS), made.say)
        self.assertLessEqual(len(made.say.split()), rundown.SAY_WORD_CAP + 1)

    def test_the_fallback_says_it_too(self) -> None:
        made = rundown.fallback_rundown(request(inbox=COUNTS))
        self.assertIn(rundown.inbox_sentence(COUNTS), made.say)
        self.assertTrue(made.say.startswith("Here's your morning rundown. While you slept I filed 23 emails"))
        self.assertNotIn(SLEPT, rundown.fallback_rundown(request()).say)
        self.assertNotIn(SLEPT, rundown.fallback_rundown(request(inbox=InboxCounts())).say)
        self.assertEqual(made.cache_key, request(inbox=COUNTS).cache_key)

    def test_make_rundown_without_an_engine_falls_back_with_the_sentence(self) -> None:
        made = rundown.make_rundown(request(inbox=COUNTS), engine=None)
        self.assertEqual(made.origin, rundown.ORIGIN_FALLBACK)
        self.assertIn(rundown.inbox_sentence(COUNTS), made.say)


class CountsTests(unittest.TestCase):

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.files = StandingFiles(Path(tmp.name))
        self.today = date(2026, 12, 7)

    def write(self, started: datetime, *, kind: str = "agent", status: str = "ok", inbox: object = "default") -> None:
        started = started.astimezone()
        record = {"id": new_run_id(), "job": {"kind": kind, "id": "a-000000000001", "name": "Morning inbox"},
                  "trigger": "time", "origin": "task", "started": stamp(started), "ended": stamp(started),
                  "status": status, "cards": [], "receipts": []}
        if inbox == "default":
            inbox = {"sorted": 30, "filed": {"newsletter": 14, "receipt": 6, "alert": 3}, "starred": 2, "drafted": 3,
                     "kept": 5, "held": {"written": 1}, "tidy_ids": [], "signin": False}
        if inbox is not None:
            record["inbox"] = inbox
        self.assertIsNotNone(RunFiles(self.files).write(record, started))

    def test_today_run_gives_its_counts(self) -> None:
        self.write(datetime(2026, 12, 7, 5, 1))
        counts = latest_inbox_counts(self.files, self.today)
        self.assertEqual((dict(counts.filed), counts.drafted, counts.urgent, counts.filed_total),
                         ({"newsletter": 14, "receipt": 6, "alert": 3}, 3, 2, 23))
        self.assertEqual(rundown.inbox_sentence(counts),
                         "While you slept I filed 23 emails, drafted 3 replies and flagged 2 as urgent.")

    def test_no_run_today_is_none(self) -> None:
        self.assertIsNone(latest_inbox_counts(self.files, self.today))      # no folder at all
        self.write(datetime(2026, 12, 6, 5, 1))                             # yesterday's
        self.write(datetime(2026, 12, 8, 5, 1))                             # tomorrow's (a clock that moved)
        self.assertIsNone(latest_inbox_counts(self.files, self.today))
        self.assertEqual(latest_inbox_counts(self.files, date(2026, 12, 6)).drafted, 3)

    def test_only_agent_runs_that_went_through_with_inbox_counts_count(self) -> None:
        self.write(datetime(2026, 12, 7, 5, 1), status="failed")
        self.write(datetime(2026, 12, 7, 5, 2), inbox=None)                 # another agent's run
        self.write(datetime(2026, 12, 7, 5, 3), kind="rule")
        self.write(datetime(2026, 12, 7, 5, 4), inbox="not a mapping")
        self.assertIsNone(latest_inbox_counts(self.files, self.today))

    def test_two_runs_today_are_added_and_bad_numbers_are_zero(self) -> None:
        self.write(datetime(2026, 12, 7, 5, 1), inbox={"filed": {"newsletter": 2}, "starred": 1, "drafted": 1})
        self.write(datetime(2026, 12, 7, 11, 0), inbox={"filed": {"receipt": 3, "alert": "x", "evil": 99},
                                                        "starred": -5, "drafted": True})
        counts = latest_inbox_counts(self.files, self.today)
        self.assertEqual((dict(counts.filed), counts.drafted, counts.urgent),
                         ({"newsletter": 2, "receipt": 3, "alert": 0}, 1, 1))

    def test_a_run_that_did_nothing_is_a_run_with_zeros(self) -> None:
        self.write(datetime(2026, 12, 7, 5, 1), inbox={"filed": {}, "starred": 0, "drafted": 0})
        counts = latest_inbox_counts(self.files, self.today)
        self.assertEqual((counts.filed_total, counts.drafted, counts.urgent), (0, 0, 0))
        self.assertEqual(rundown.inbox_sentence(counts), "")

    def test_a_damaged_run_file_is_skipped(self) -> None:
        self.write(datetime(2026, 12, 7, 5, 1))
        (self.files.runs / "20261207-050200-aaaaaaaaaaaa.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(latest_inbox_counts(self.files, self.today).drafted, 3)
        json.loads((next(self.files.runs.glob("20261207-0501*")).read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
