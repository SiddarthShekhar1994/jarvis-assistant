"""Bug hunt 2026-12-08 item 6: the career actions are said once a day without Play (career_daily + the window's tick)."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from briefing_reader import career_daily, todo_notion, ui

TODAY = date(2026, 12, 8)
NOW = datetime(2026, 12, 8, 10, 0)


def row(number: int, title: str, due: date | None, *, kind: str = "Career", status: str = "Not started",
        looks_done: str = "") -> todo_notion.NotionTodo:
    return todo_notion.NotionTodo(f"{number:032x}", title, status, due, kind=kind, looks_done=looks_done)


ROWS = [
    row(1, "Fabrikam: complete the online assessment", TODAY + timedelta(days=1)),
    row(2, "Contoso: finish the Workday task", TODAY - timedelta(days=4)),
    row(3, "Northwind: complete the questionnaire", TODAY - timedelta(days=4)),
    row(4, "Litware: submit the application form", TODAY - timedelta(days=5)),
    row(5, "Adatum: complete the skills assessment", TODAY - timedelta(days=5), looks_done="2026-12-03"),
    row(6, "Read chapter 4", TODAY, kind="Homework"),
]


class LineTests(unittest.TestCase):
    def test_soon_by_name_overdue_by_count(self) -> None:
        text = career_daily.line(ROWS, TODAY, "sir")
        self.assertTrue(text.startswith("Career first, sir: Fabrikam, complete the online assessment due tomorrow."))
        self.assertIn("Three career tasks are overdue:", text)
        self.assertIn("Contoso Workday task, 4 days", text)

    def test_looks_done_and_non_career_never_said(self) -> None:
        text = career_daily.line(ROWS, TODAY, "sir")
        self.assertNotIn("Adatum", text)
        self.assertNotIn("chapter", text)
        self.assertEqual(career_daily.counts(ROWS, TODAY), (1, 3))

    def test_one_overdue_by_name(self) -> None:
        text = career_daily.line([ROWS[1]], TODAY, "")
        self.assertEqual(text, "Career first: Contoso, finish the Workday task is overdue 4 days.")

    def test_nothing_due(self) -> None:
        self.assertEqual(career_daily.line([ROWS[4], ROWS[5]], TODAY), "")
        far = row(7, "Fabrikam: interview", TODAY + timedelta(days=9))
        self.assertEqual(career_daily.line([far], TODAY), "")


class AudioHoldTests(unittest.TestCase):
    def test_holds(self) -> None:
        self.assertEqual(career_daily.audio_hold(False, "", False), career_daily.HOLD_NO_DEVICE)
        self.assertEqual(career_daily.audio_hold(True, "Speakers (Realtek)", True), career_daily.HOLD_REMOTE)
        self.assertEqual(career_daily.audio_hold(True, "Remote Audio", True), "")
        self.assertEqual(career_daily.audio_hold(True, "Speakers (Realtek)", False), "")


class LedgerTests(unittest.TestCase):
    def test_kept_across_restarts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / career_daily.DAILY_FILE
            ledger = career_daily.Ledger(path)
            self.assertFalse(ledger.told(TODAY))
            ledger.mark(TODAY)
            again = career_daily.Ledger(path)
            self.assertTrue(again.told(TODAY))
            self.assertFalse(again.told(TODAY + timedelta(days=1)))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"version": 1, "told": "2026-12-08"})

    def test_unreadable_file_is_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / career_daily.DAILY_FILE
            path.write_text("{not json", encoding="utf-8")
            self.assertFalse(career_daily.Ledger(path).told(TODAY))


class TickTests(unittest.TestCase):
    """AppController._career_daily_tick on a stand-in window."""

    def window(self, *, holds: str = "", audio: str = "", fresh: bool = True, busy: bool = False,
               playing: bool = False, speaking: bool = False, spoken: bool = True, ledger=None):
        read_before = datetime(2026, 12, 7, 23, 0)
        store = SimpleNamespace(rows=list(ROWS), unshared=False,
                                read_at=datetime(2026, 12, 8, 9, 59) if fresh else read_before)
        fake = SimpleNamespace(
            _tn=store, _career_daily=ledger or career_daily.Ledger(None), _career_daily_read_at=read_before,
            _career_daily_since=None, _career_daily_hold="", _career_done_busy=busy, state=ui.STATE_READING,
            _shut_down=False, said=[], chat=[], clock=[NOW],
            player=SimpleNamespace(state=ui.PLAYING if playing else ui.IDLE),
            voice=SimpleNamespace(speaking=speaking))
        fake._now = lambda: fake.clock[0]
        fake._address = lambda: "sir"
        fake._digest_holds = lambda now: holds
        fake._career_daily_audio = lambda: audio
        fake._career_daily_holds = lambda now: ui.AppController._career_daily_holds(fake, now)
        fake._jarvis = lambda text, **kw: fake.chat.append(text)

        def say(kind, text, *, key=""):
            fake.said.append((kind, text, key))
            return spoken

        fake._say = say
        return fake

    def tick(self, fake) -> None:
        ui.AppController._career_daily_tick(fake)

    def test_said_once_a_day_with_a_chat_line(self) -> None:
        fake = self.window()
        self.tick(fake)
        self.assertEqual(len(fake.said), 1)
        kind, text, key = fake.said[0]
        self.assertEqual(kind, ui.KIND_NOTICE)
        self.assertEqual(key, "career-daily:20261208")
        self.assertTrue(text.startswith("Career first, sir:"))
        self.assertEqual(fake.chat, [text])
        self.tick(fake)
        self.assertEqual(len(fake.said), 1)

    def test_a_restart_the_same_day_says_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / career_daily.DAILY_FILE
            first = self.window(ledger=career_daily.Ledger(path))
            with self.assertLogs("briefing_reader.ui", "INFO") as logs:
                self.tick(first)
            self.assertIn("Career daily: told 1 due soon and 3 overdue (spoken)", "\n".join(logs.output))
            second = self.window(ledger=career_daily.Ledger(path))
            self.tick(second)
            self.assertEqual(second.said, [])
            tomorrow = self.window(ledger=career_daily.Ledger(path))
            tomorrow.clock[0] = NOW + timedelta(days=1)
            self.tick(tomorrow)
            self.assertEqual(len(tomorrow.said), 1)

    def test_each_hold_waits_then_it_is_said(self) -> None:
        for kwargs, why in (({"holds": "quiet hours"}, "quiet hours"), ({"holds": "locked"}, "locked"),
                            ({"audio": career_daily.HOLD_NO_DEVICE}, career_daily.HOLD_NO_DEVICE),
                            ({"audio": career_daily.HOLD_REMOTE}, career_daily.HOLD_REMOTE),
                            ({"playing": True}, "the briefing plays"), ({"speaking": True}, "Jarvis is speaking")):
            with self.subTest(why=why):
                fake = self.window(**kwargs)
                with self.assertLogs("briefing_reader.ui", "INFO") as logs:
                    self.tick(fake)
                    self.tick(fake)
                self.assertEqual(fake.said, [])
                self.assertEqual(sum(f"held ({why})" in line for line in logs.output), 1)   # logged once
                self.assertFalse(fake._career_daily.told(TODAY))
                fake._digest_holds = lambda now: ""
                fake._career_daily_audio = lambda: ""
                fake.player.state = ui.IDLE
                fake.voice.speaking = False
                self.tick(fake)
                self.assertEqual(len(fake.said), 1)

    def test_waits_for_the_first_read_at_most_ten_minutes(self) -> None:
        fake = self.window(fresh=False)
        self.tick(fake)
        self.assertEqual(fake.said, [])
        fake.clock[0] = NOW + ui.CAREER_DAILY_READ_WAIT - timedelta(seconds=30)
        self.tick(fake)
        self.assertEqual(fake.said, [])
        fake.clock[0] = NOW + ui.CAREER_DAILY_READ_WAIT
        self.tick(fake)
        self.assertEqual(len(fake.said), 1)

    def test_waits_for_the_done_check(self) -> None:
        fake = self.window(busy=True)
        self.tick(fake)
        self.assertEqual(fake.said, [])
        fake._career_done_busy = False
        self.tick(fake)
        self.assertEqual(len(fake.said), 1)

    def test_muted_is_text_only_and_told(self) -> None:
        fake = self.window(spoken=False)
        self.tick(fake)
        self.assertEqual(len(fake.chat), 1)
        self.assertTrue(fake._career_daily.told(TODAY))

    def test_nothing_due_says_nothing(self) -> None:
        fake = self.window()
        fake._tn.rows = [ROWS[4], ROWS[5]]
        self.tick(fake)
        self.assertEqual((fake.said, fake.chat), ([], []))
        self.assertFalse(fake._career_daily.told(TODAY))


if __name__ == "__main__":
    unittest.main()
