"""Bug hunt 2026-12-08 item 5: a career to-do that a mail shows done (a completion confirmation, a reply he sent) is not
nagged; the To-dos frame says "looks done (mail Dec 3)"; Notion is never written. Fake readers (metadata dicts) only;
every name is made up."""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from briefing_reader import career, career_done, todo_notion
from briefing_reader.board import frames, protocol

TODAY = date(2026, 12, 8)
NOW = datetime(2026, 12, 8, 20, 0, tzinfo=timezone.utc)
FILED = "2026-11-20T18:00:00.000Z"


def row(title: str, due: date = date(2026, 12, 3), *, page: str = "a" * 32, created: str = FILED,
        kind: str = "Career") -> todo_notion.NotionTodo:
    return todo_notion.NotionTodo(page, title, "Not started", due, kind=kind, created=created)


def meta(subject: str, sender: str, *, to: str = "Owner <owner@example.com>", when: datetime | None = None,
         sent: bool = False, mid: str = "m1") -> dict[str, Any]:
    when = when or datetime(2026, 12, 4, 7, 54, tzinfo=timezone.utc)
    return {"id": mid, "labelIds": ["SENT"] if sent else ["INBOX"], "internalDate": str(int(when.timestamp() * 1000)),
            "payload": {"headers": [{"name": "Subject", "value": subject}, {"name": "From", "value": sender},
                                    {"name": "To", "value": to}]}}


class FakeReader:
    def __init__(self, messages: list[dict[str, Any]]) -> None:
        self.messages = {item["id"]: item for item in messages}
        self.queries: list[str] = []
        self.calls = 0

    def list_messages(self, query: str, *, max_results: int) -> tuple[list[tuple[str, str]], int]:
        self.queries.append(query)
        self.calls += 1
        return [(mid, "t" + mid) for mid in self.messages][:max_results], len(self.messages)

    def message_metadata(self, message_id: str) -> dict[str, Any]:
        self.calls += 1
        return self.messages[message_id]


ASSESSMENT = row("Fabrikam: complete the Early Careers skills-based assessment")


class ProbeTests(unittest.TestCase):
    def test_completion_probe(self) -> None:
        probe = career_done.probe_of(ASSESSMENT)
        self.assertEqual((probe.kind, probe.org, probe.noun), (career_done.KIND_COMPLETION, ("fabrikam",), "assessment"))
        self.assertIn('"Fabrikam"', probe.query)
        self.assertIn("-in:sent", probe.query)

    def test_reply_probe(self) -> None:
        probe = career_done.probe_of(row("Contoso: reply to Dana Smith (CEO) or book the call"))
        self.assertEqual((probe.kind, probe.names), (career_done.KIND_REPLY, ("dana", "smith")))
        self.assertTrue(probe.query.startswith("in:sent "))
        bare = career_done.probe_of(row("Reply to Riley Jones on LinkedIn"))
        self.assertEqual(bare.names, ("riley", "jones"))

    def test_nothing_to_look_for(self) -> None:
        for title in ("Northwind: first day at the office", "complete the assessment"):   # no task noun / no org
            self.assertIsNone(career_done.probe_of(row(title)))
        self.assertIsNone(career_done.probe_of(row(ASSESSMENT.title, kind="Homework")))
        self.assertIsNone(career_done.probe_of(replace(ASSESSMENT, status="Done")))


class MatchTests(unittest.TestCase):
    probe = career_done.probe_of(ASSESSMENT)

    def test_a_completion_mail_matches(self) -> None:
        self.assertTrue(career_done.matches(meta("Thank you for completing your assessment!",
                                                 "Assessment from Fabrikam Foods <noreply@example.com>"), self.probe))
        self.assertTrue(career_done.matches(meta("Your assessment has been submitted", "Fabrikam <x@example.com>"),
                                            self.probe))

    def test_narrow(self) -> None:
        cases = [
            meta("Reminder: complete your assessment", "Fabrikam <x@example.com>"),        # not completion
            meta("Thank you for completing your questionnaire!", "Fabrikam <x@example.com>"),   # another task
            meta("Thank you for completing your assessment!", "Contoso <x@example.com>"),   # another org
            meta("Thank you for completing your assessment!", "Fabrikam <x@example.com>",
                 when=datetime(2026, 11, 19, tzinfo=timezone.utc)),                            # before it was filed
            meta("Thank you for completing your assessment!", "Fabrikam <x@example.com>", sent=True),   # his own
        ]
        for case in cases:
            self.assertFalse(career_done.matches(case, self.probe), case["payload"]["headers"][0]["value"])

    def test_reply_needs_a_re_to_the_person(self) -> None:
        probe = career_done.probe_of(row("Contoso: reply to Dana Smith (CEO) or book the call"))
        yes = meta("Re: Next steps", "Owner <owner@example.com>", to="Dana Smith <dana@contoso.example>", sent=True)
        self.assertTrue(career_done.matches(yes, probe))
        for case in (
            meta("Appointment canceled: 30 min with Dana", "Owner <owner@example.com>",
                 to="<bookings@contoso.example>", sent=True),                      # a booking notice, not a reply
            meta("Re: Next steps", "Owner <owner@example.com>", to="Pat <pat@contoso.example>", sent=True),   # org only
            meta("Re: Next steps", "Dana Smith <dana@contoso.example>", to="Owner <owner@example.com>"),    # not sent
        ):
            self.assertFalse(career_done.matches(case, probe))


class PassTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / career_done.DONE_FILE
        self.store = career_done.DoneStore(self.path)

    def test_found_once_kept_and_not_read_again(self) -> None:
        other = row("Litware: complete the Applicant Questionnaire in Workday", page="b" * 32)
        reader = FakeReader([meta("Thank you for completing your assessment!", "Fabrikam <x@example.com>")])
        marks = career_done.run_pass([ASSESSMENT, other], {"personal": reader}, self.store, NOW)
        self.assertEqual(marks, {"a" * 32: "2026-12-03"})            # Dec 4 07:54Z is Dec 3 in Los Angeles ...
        calls = reader.calls
        self.assertLessEqual(calls, 2 * (1 + career_done.META_READS))
        again = career_done.DoneStore(self.path)                     # a restart: the file keeps both answers
        self.assertEqual(career_done.run_pass([ASSESSMENT, other], {"personal": reader}, again, NOW), marks)
        self.assertEqual(reader.calls, calls)                        # nothing read again within RECHECK
        later = NOW + career_done.RECHECK + timedelta(minutes=1)
        career_done.run_pass([ASSESSMENT, other], {"personal": reader}, again, later)
        self.assertEqual(reader.calls, calls + 2)                    # only the one not found (1 list + 1 header)

    def test_a_failing_reader_is_skipped(self) -> None:
        class Broken(FakeReader):
            def list_messages(self, query: str, *, max_results: int):
                raise OSError("offline")

        self.assertEqual(career_done.run_pass([ASSESSMENT], {"work": Broken([])}, self.store, NOW), {})

    def test_the_window_tick_never_writes_notion(self) -> None:
        """The owner alone marks To-dos Done (TRIAGE "Correction to item 5"): the window's _career_done_tick finds the
        row done and marks it, with every Notion write path watched - none is called and nothing waits to be sent."""
        import threading
        from types import SimpleNamespace
        from unittest import mock

        from briefing_reader import notion_client, ui

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        store = todo_notion.TodoNotionStore(Path(tmp.name), "c" * 32)
        store.replace_rows([ASSESSMENT], NOW)
        reader = FakeReader([meta("Thank you for completing your assessment!", "Fabrikam <x@example.com>")])
        remade: list[str] = []
        fake = SimpleNamespace(
            _tn=store, _career_done=self.store, _career_done_lock=threading.Lock(), _career_done_result=None,
            _career_done_busy=False, _career_done_at=None, _shut_down=False, state=ui.STATE_READING,
            _now=lambda: NOW, _career_done_readers=lambda: {"personal": reader},
            rundown=SimpleNamespace(remake_if_changed=remade.append))
        writes: list[str] = []

        def watch(name: str):
            def called(*args: Any, **kwargs: Any) -> None:
                writes.append(name)
                raise AssertionError(f"Notion written: {name}")
            return called

        with mock.patch.object(todo_notion, "sync", watch("sync")), \
                mock.patch.object(notion_client.NotionClient, "update_page", watch("update_page")), \
                mock.patch.object(notion_client.NotionClient, "create_page", watch("create_page")), \
                mock.patch.object(notion_client.NotionClient, "archive_page", watch("archive_page")), \
                mock.patch.object(notion_client.NotionClient, "_request_json", watch("_request_json")):
            ui.AppController._career_done_tick(fake)                  # starts the pass on its thread
            for thread in threading.enumerate():
                if thread.name == "career-done":
                    thread.join(10)
            ui.AppController._career_done_tick(fake)                  # takes its answer
        self.assertEqual(writes, [])
        self.assertEqual(store.rows[0].looks_done, "2026-12-03")
        self.assertEqual(store.rows[0].status, "Not started")
        self.assertEqual(store.pending, {})
        self.assertEqual(store.failed, set())
        self.assertEqual(remade, ["a career to-do looks done"])

    def test_a_renamed_row_is_looked_at_again(self) -> None:
        reader = FakeReader([meta("Thank you for completing your assessment!", "Fabrikam <x@example.com>")])
        career_done.run_pass([ASSESSMENT], {"p": reader}, self.store, NOW)
        renamed = replace(ASSESSMENT, title="Fabrikam: complete the online assessment")
        self.assertEqual(self.store.marks([renamed]), {})
        self.assertTrue(self.store.due(career_done.probe_of(renamed), NOW))


class NotNaggedTests(unittest.TestCase):
    def test_looks_done_rows_leave_every_career_list(self) -> None:
        late = row("Litware: complete the Applicant Questionnaire in Workday", page="b" * 32)
        marked = replace(ASSESSMENT, looks_done="2026-12-03")
        self.assertEqual(career.actions([marked, late], TODAY), (late,))
        self.assertNotIn("Fabrikam", " ".join(career.ask_lines([marked, late], TODAY)))
        self.assertEqual(career.due_nudges([replace(marked, due=TODAY)], TODAY, set()), [])

    def test_the_todos_frame_says_looks_done(self) -> None:
        marked = replace(ASSESSMENT, looks_done="2026-12-03")
        self.assertEqual(frames._notion_meta(marked, datetime(2026, 12, 8, 12, 0)),
                         "looks done (mail Dec 3) · Mark done?")
        late_month = replace(marked, looks_done="2026-12-13", course_code="CS 101")
        said = frames._notion_meta(late_month, datetime(2026, 12, 14, 12, 0))
        self.assertEqual(said, "looks done (mail Dec 13) · Mark done?")   # the course code no longer fits: left out
        self.assertLessEqual(protocol.units(said), protocol.META_CAP)
        self.assertNotIn("looks", frames._notion_meta(replace(marked, status="Done"), datetime(2026, 12, 8, 12, 0)))


class StoreTests(unittest.TestCase):
    def test_marks_survive_a_read_and_a_restart_and_notion_is_not_written(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        store = todo_notion.TodoNotionStore(Path(tmp.name), "c" * 32)
        store.replace_rows([ASSESSMENT], NOW)
        self.assertTrue(store.apply_marks({"a" * 32: "2026-12-03"}))
        self.assertEqual(store.rows[0].looks_done, "2026-12-03")
        self.assertEqual(store.pending, {})                          # nothing to write to Notion
        store.replace_rows([ASSESSMENT], NOW)                         # a fresh read keeps the mark
        self.assertEqual(store.rows[0].looks_done, "2026-12-03")
        again = todo_notion.TodoNotionStore(Path(tmp.name), "c" * 32)  # the saved copy (--ask-text) has it
        self.assertEqual(again.rows[0].looks_done, "2026-12-03")
        self.assertEqual(again.rows[0].created, FILED)
        self.assertEqual(career.actions(again.rows, TODAY), ())

    def test_created_time_is_read(self) -> None:
        from tests.test_todo_notion import page

        parsed = todo_notion.parse_results([page("d" * 32, "Fabrikam: complete the assessment", due="2026-12-03",
                                                 created_time=FILED)])
        self.assertEqual(parsed.rows[0].created, FILED)


if __name__ == "__main__":
    unittest.main()
