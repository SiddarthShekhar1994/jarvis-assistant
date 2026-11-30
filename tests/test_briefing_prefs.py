"""Tests for briefing_prefs: the owner's answers about briefing items (briefing_prefs.json). Every value is invented."""

from __future__ import annotations

import json
import logging
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from briefing_reader.briefing_prefs import (
    DONE_DAYS,
    FILE_VERSION,
    PREFS_FILE,
    STATE_UNREADABLE,
    VERDICT_DONE,
    VERDICT_IMPORTANT,
    VERDICT_NOT_IMPORTANT,
    BriefingPrefs,
    PrefEntry,
    answer_expired,
    keys_match,
    match_tokens,
    normalise_key,
    prefs_path,
)

PST = timezone(timedelta(hours=-8), "PST")


class Clock:
    def __init__(self) -> None:
        self.t = datetime(2026, 11, 29, 7, 30, tzinfo=PST)

    def __call__(self) -> datetime:
        self.t += timedelta(seconds=1)
        return self.t


class NormaliseKeyTests(unittest.TestCase):
    def test_noise_removed(self) -> None:
        cases = {
            "Acme Hackathon Round 2 submission (old date\u2026)": "acme hackathon round 2 submission old date",
            "Acme Hackathon final submission": "acme hackathon final submission",
            "  Jordan's  PetMart   shoot schedule!! ": "jordan petmart shoot schedule",
            "CS 161 Problem set 7 | 2026-12-03 23:59": "cs 161 problem set 7",
            "CS 101 Problem set 3 (due Dec 3, 5pm)": "cs 101 problem set 3 due",
            "Essay due 12/4 at 9:30 am, or 3rd of December": "essay due",
            "RCC banquet RSVP due Mon, Nov 30 at 5pm": "rcc banquet rsvp due",
            "Reply to pat@example.com about https://docs.example.com/x": "reply",
            "": "",
            "2026-11-29 17:00": "",
        }
        for text, key in cases.items():
            with self.subTest(text=text):
                self.assertEqual(normalise_key(text), key)

    def test_not_text(self) -> None:
        self.assertEqual(normalise_key(None), "")      # type: ignore[arg-type]
        self.assertEqual(normalise_key(42), "")        # type: ignore[arg-type]

    def test_match_tokens_drop_task_words(self) -> None:
        self.assertEqual(match_tokens("Acme Hackathon Round 2 submission (old date)"),
                         frozenset({"acme", "hackathon", "2"}))       # the number is part of what it is
        self.assertEqual(match_tokens("Acme Hackathon final submission"), frozenset({"acme", "hackathon"}))
        self.assertEqual(match_tokens("Reply due today"), frozenset())


class MatchRuleTests(unittest.TestCase):
    def test_both_ugreen_deadlines_match(self) -> None:
        # One Done answer "acme hackathon" covers both Acme Hackathon deadlines: its words are in both.
        self.assertTrue(keys_match("acme hackathon", "Acme Hackathon Round 2 submission (old date)"))
        self.assertTrue(keys_match("acme hackathon", "Acme Hackathon final submission"))
        # An answer about Round 2 itself does not cover the final submission.
        answer = normalise_key("Acme Hackathon Round 2 submission (old date)")
        self.assertFalse(keys_match(answer, "Acme Hackathon final submission"))

    def test_one_way_only_and_needs_two_words(self) -> None:
        self.assertTrue(keys_match("example corp", "Example Corp Software Engineering Intern"))
        self.assertFalse(keys_match("Example Corp Software Engineering Intern", "example corp"))   # never the reverse
        self.assertFalse(keys_match("example corp", "Example Labs data intern"))
        self.assertFalse(keys_match("jordan", "Jordan PetMart schedule"))   # one word is not enough for a subset

    def test_numbers_keep_problem_sets_apart(self) -> None:
        answer = normalise_key("CS 101 Problem set 3")
        self.assertFalse(keys_match(answer, "CS 101 Problem set 4"))
        self.assertFalse(keys_match(answer, "problem set 4 due Friday"))
        self.assertTrue(keys_match(answer, "CS 101 Problem set 3 (due Dec 3)"))

    def test_a_longer_answer_never_covers_a_shorter_item(self) -> None:
        answer = normalise_key("LinkedIn: Google recruiter viewed your profile")
        self.assertFalse(keys_match(answer, "Google recruiter"))
        self.assertFalse(keys_match(answer, "Reply to the Google recruiter about the onsite"))
        self.assertTrue(keys_match(answer, "LinkedIn: Google recruiter viewed your profile again"))

    def test_single_word_matches_only_itself(self) -> None:
        self.assertTrue(keys_match("northwind", "Northwind"))
        self.assertFalse(keys_match("northwind", "Northwind onboarding"))

    def test_nothing_matches_empty(self) -> None:
        self.assertFalse(keys_match("", ""))
        self.assertFalse(keys_match("due today", "due today"))


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = prefs_path(self.root)
        self.clock = Clock()

    def store(self, **kwargs: object) -> BriefingPrefs:
        return BriefingPrefs(self.path, clock=self.clock, **kwargs)   # type: ignore[arg-type]

    def test_path(self) -> None:
        self.assertEqual(self.path, self.root / PREFS_FILE)

    def test_missing_file_is_empty(self) -> None:
        prefs = self.store()
        self.assertEqual(prefs.entries(), ())
        self.assertIsNone(prefs.verdict_for("Acme Hackathon"))
        self.assertFalse(self.path.exists())

    def test_answer_and_verdict_for(self) -> None:
        prefs = self.store()
        entry = prefs.answer("acme hackathon", "Acme Hackathon Round 2 submission", VERDICT_DONE)
        self.assertIsNotNone(entry)
        self.assertEqual(entry.key, "acme hackathon")
        self.assertEqual(prefs.verdict_for("Acme Hackathon final submission"), VERDICT_DONE)
        self.assertEqual(prefs.verdict_for("Acme Hackathon Round 2 submission (old date)"), VERDICT_DONE)
        self.assertIsNone(prefs.verdict_for("Example Corp application"))

    def test_saved_and_read_again(self) -> None:
        prefs = self.store()
        prefs.answer("rcc banquet", "RCC banquet RSVP", VERDICT_NOT_IMPORTANT)
        prefs.answer("northwind onboarding", "Northwind onboarding", VERDICT_IMPORTANT)
        raw = self.path.read_bytes()
        self.assertTrue(raw.isascii())
        self.assertNotIn(b"\r", raw)
        data = json.loads(raw)
        self.assertEqual(data["version"], FILE_VERSION)
        again = self.store()
        self.assertEqual([entry.key for entry in again.entries()], ["northwind onboarding", "rcc banquet"])
        self.assertEqual(again.verdict_for("RCC banquet RSVP due tomorrow"), VERDICT_NOT_IMPORTANT)

    def test_same_key_replaces(self) -> None:
        prefs = self.store()
        prefs.answer("rcc banquet", "RCC banquet RSVP", VERDICT_IMPORTANT)
        prefs.answer("RCC banquet!", "RCC banquet RSVP", VERDICT_DONE)
        self.assertEqual(len(prefs), 1)
        self.assertEqual(prefs.verdict_for("rcc banquet"), VERDICT_DONE)

    def test_newest_answer_wins(self) -> None:
        prefs = self.store()
        prefs.answer("example corp", "Example Corp", VERDICT_NOT_IMPORTANT)
        prefs.answer("example corp internship", "Example Corp internship", VERDICT_IMPORTANT)
        self.assertEqual(prefs.verdict_for("Example Corp internship posting"), VERDICT_IMPORTANT)

    def test_refusals(self) -> None:
        prefs = self.store()
        self.assertIsNone(prefs.answer("rcc banquet", "RCC", "maybe"))
        self.assertIsNone(prefs.answer("2026-11-30", "", VERDICT_DONE))
        self.assertEqual(len(prefs), 0)
        self.assertFalse(self.path.exists())

    def test_label_used_when_key_has_no_words(self) -> None:
        entry = self.store().answer("", "Sam video script", VERDICT_DONE)
        self.assertEqual(entry.key, "sam video script")

    def test_oldest_dropped_past_the_cap(self) -> None:
        prefs = self.store(max_entries=3)
        for name in ("alpha club", "beta club", "gamma club", "delta club"):
            prefs.answer(name, name, VERDICT_DONE)
        self.assertEqual([entry.key for entry in prefs.entries()], ["delta club", "gamma club", "beta club"])
        self.assertEqual(len(self.store(max_entries=3)), 3)

    def test_forget_and_clear(self) -> None:
        prefs = self.store()
        prefs.answer("rcc banquet", "RCC banquet", VERDICT_DONE)
        prefs.answer("sam video script", "Sam video script", VERDICT_DONE)
        self.assertTrue(prefs.forget("RCC banquet"))
        self.assertFalse(prefs.forget("RCC banquet"))
        self.assertEqual([entry.key for entry in self.store().entries()], ["sam video script"])
        self.assertTrue(prefs.clear())
        self.assertEqual(self.store().entries(), ())

    def test_prompt_lines(self) -> None:
        prefs = self.store()
        prefs.answer("acme hackathon", "Acme Hackathon Round 2 submission", VERDICT_DONE)
        prefs.answer("rcc banquet", "rcc banquet", VERDICT_NOT_IMPORTANT)
        self.assertEqual(prefs.prompt_lines(),
                         ("not important: rcc banquet", "done: acme hackathon (Acme Hackathon Round 2 submission)"))
        self.assertEqual(prefs.prompt_lines(limit=1), ("not important: rcc banquet",))

    def test_corrupt_file_is_read_only_and_kept(self) -> None:
        for raw in (b"{not json", b'{"version": 9, "entries": []}', b'{"version": 1, "entries": [{"key": 1}]}',
                    b"[1, 2]"):
            with self.subTest(raw=raw):
                self.path.write_bytes(raw)
                with self.assertLogs("briefing_reader.briefing_prefs", logging.WARNING):
                    prefs = self.store()
                self.assertEqual(prefs.state, STATE_UNREADABLE)
                self.assertTrue(prefs.read_only)
                self.assertIsNone(prefs.answer("rcc banquet", "RCC", VERDICT_DONE))
                self.assertFalse(prefs.clear())
                self.assertEqual(self.path.read_bytes(), raw)

    def test_logs_hold_no_text(self) -> None:
        with self.assertLogs("briefing_reader.briefing_prefs", logging.INFO) as logs:
            prefs = self.store()
            prefs.answer("secret org", "Secret Org Fellowship", VERDICT_IMPORTANT)
            prefs.forget("secret org")
            self.store()
        text = "\n".join(logs.output).casefold()
        self.assertNotIn("secret", text)
        self.assertNotIn("fellowship", text)
        self.assertIn("important", text)

    def test_done_expires_and_the_others_stay(self) -> None:
        prefs = self.store()
        prefs.answer("cs 101 problem set 3", "CS 101 Problem set 3", VERDICT_DONE)
        prefs.answer("rcc banquet", "RCC banquet", VERDICT_NOT_IMPORTANT)
        prefs.answer("northwind onboarding", "Northwind onboarding", VERDICT_IMPORTANT)
        self.clock.t += timedelta(days=DONE_DAYS - 1)
        self.assertEqual(prefs.verdict_for("CS 101 Problem set 3"), VERDICT_DONE)      # still in force
        self.clock.t += timedelta(days=2)
        self.assertIsNone(prefs.verdict_for("CS 101 Problem set 3"))                   # expired: it shows again
        self.assertEqual(prefs.verdict_for("RCC banquet RSVP"), VERDICT_NOT_IMPORTANT)
        self.assertEqual(prefs.verdict_for("Northwind onboarding"), VERDICT_IMPORTANT)
        self.assertEqual(len(prefs), 2)
        self.assertEqual([entry.key for entry in prefs.entries()], ["northwind onboarding", "rcc banquet"])
        self.assertNotIn("problem set", " ".join(prefs.prompt_lines()))
        prefs.answer("sam video script", "Sam video script", VERDICT_DONE)          # a write drops it from the file
        keys = [entry["key"] for entry in json.loads(self.path.read_text(encoding="ascii"))["entries"]]
        self.assertEqual(keys, ["sam video script", "northwind onboarding", "rcc banquet"])

    def test_answer_expired_rule(self) -> None:
        now = datetime(2026, 11, 29, 8, 0, tzinfo=PST)
        old = (now - timedelta(days=DONE_DAYS, minutes=1)).isoformat()
        self.assertTrue(answer_expired(PrefEntry("rcc banquet", "", VERDICT_DONE, old), now))
        self.assertFalse(answer_expired(PrefEntry("rcc banquet", "", VERDICT_NOT_IMPORTANT, old), now))
        self.assertFalse(answer_expired(PrefEntry("rcc banquet", "", VERDICT_IMPORTANT, old), now))
        self.assertFalse(answer_expired(PrefEntry("rcc banquet", "", VERDICT_DONE, now.isoformat()), now))
        self.assertTrue(answer_expired(PrefEntry("rcc banquet", "", VERDICT_DONE, ""), now))   # no time: expired

    def test_repr_holds_no_text(self) -> None:
        entry = self.store().answer("secret org", "Secret Org", VERDICT_DONE)
        self.assertNotIn("secret", repr(entry).casefold())


if __name__ == "__main__":
    unittest.main()
