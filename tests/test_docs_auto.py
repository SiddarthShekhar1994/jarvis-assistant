"""Changes Jarvis proposes in a document or sheet are kept on its own, with a saved version and Restore (less friction
part 4: ``[autonomy] docs``, docs_ui.py's ``auto_keep`` / ``restore_auto``).

Covered: an Ask's change and an agent's run are kept at once through Keep's own path after a version of the item as it was
is saved; the item's notice says "Kept on my own." with Restore, also when the item is opened later; Restore puts that
version back, hours later too, and is refused after 7 days; a sheet's row; a change marked "Changed since Jarvis read it"
stays waiting for its own Keep; the switch (and the master switch) off is the old behaviour (changes wait); the ACTIVITY line
and the autonomy log entry; logs hold no name or text. AppHarness: a fake Claude Code that only records, Qt offscreen, a
temp data folder; every name and text is invented."""

from __future__ import annotations

import logging
import types
import unittest
from datetime import datetime, timedelta

from PySide6.QtWidgets import QApplication

from briefing_reader import autonomy, autonomy_log, docs_ui, docs_view
from briefing_reader.docs import model, proposals
from briefing_reader.docs import store as st
from tests.ask_fakes import plan_stream
from tests.test_docs_app import ADD_BUDGET, ASKED, DOC, NEW_PACKING, doc_answer, handoff
from tests.ui_fakes import AppHarness, fonts, settle, wait_for

_app: QApplication | None = None
ON = "\n[autonomy]\ndocs = true\n"


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_docs_auto", "-platform", "offscreen"])
    fonts()


class Clock:
    """The controller's clock, movable."""

    def __init__(self) -> None:
        self.now = datetime.now().astimezone()

    def __call__(self) -> datetime:
        return self.now


class AutoDocs(unittest.TestCase):
    extra = ON

    def make(self, runs: list | None = None, extra: str | None = None) -> None:
        self.h = AppHarness(self, ask=True, runs=list(runs or []), config_extra=self.extra if extra is None else extra)
        self.h.reading(autoplay=False)
        self.c = self.h.c
        self.reading = self.c.window.reading
        self.docs = self.c.docs
        self.stage = self.reading.docs_stage
        self.store = self.docs.store
        self.clock = Clock()
        self.docs._clock = self.clock

    def submit(self, text: str) -> None:
        self.reading.command_bar.set_text(text)
        self.reading.command_bar.input.returnPressed.emit()
        settle()

    def finish(self, runs: int) -> None:
        self.assertTrue(wait_for(lambda: len(self.h.factory.runner.started) >= runs and not self.c.ask.busy
                                 and not self.docs._running, 10))
        settle(4)

    def pending(self, item_id: str) -> list:
        if model.kind_of(item_id) == model.KIND_DOC:
            return self.store.read_doc(item_id).pending  # type: ignore[union-attr]
        return self.store.read_sheet(item_id).pending  # type: ignore[union-attr]

    def outcome(self, item_id: str, items: list, title: str = "") -> types.SimpleNamespace:
        return types.SimpleNamespace(target=item_id, ok=True, doc_proposal=types.SimpleNamespace(items=items, title=title))

    def rows(self) -> list[str]:
        return [" ".join(entry) for entry in self.reading.activity.entries()]

    def ask_for_a_budget(self) -> str:
        item_id, _ = self.store.create_doc("Trip plan", DOC)
        self.docs.refresh_list()
        self.submit(ASKED)
        self.finish(2)
        return item_id


class AskTests(AutoDocs):
    def test_an_asks_change_is_kept_at_once_after_a_version_and_restore_puts_it_back(self) -> None:
        self.make([handoff(), doc_answer([ADD_BUDGET, NEW_PACKING])])
        item_id = self.ask_for_a_budget()
        doc = self.store.read_doc(item_id)
        self.assertIn("## Budget\n\nHotel: 200", doc.text)
        self.assertIn("- adapter", doc.text)
        self.assertEqual(doc.pending, [])
        versions = self.store.versions(item_id)
        self.assertTrue(versions and versions[0].reason == st.VERSION_KEEP, "a version of what it was, before the Keep")
        self.assertEqual(self.store.read_version(item_id, versions[0].name), DOC)
        self.assertTrue(any("Kept on my own: Trip plan" in row and "Restore on its notice" in row for row in self.rows()),
                        self.rows())
        entry = next(e for e in autonomy_log.Log(self.c.config.data_dir).done.values() if e.kind == autonomy.DOCS)
        self.assertEqual(entry.title, "Trip plan")
        self.docs.open(item_id)                                              # opened later: the notice is there
        notice = self.stage.doc_editor.notice
        self.assertEqual(notice.text(), docs_ui.AUTO_KEPT_TEXT)
        self.assertEqual(notice.first.text(), docs_view.RESTORE_TEXT)
        self.assertFalse(notice.first.isHidden())
        notice.first.click()
        settle()
        self.assertEqual(self.store.read_doc(item_id).text, DOC)
        self.assertTrue(self.store.versions(item_id)[0].reason == st.VERSION_RESTORE, "what was there became a version")

    def test_restore_still_works_hours_later_and_not_after_seven_days(self) -> None:
        self.make([handoff(), doc_answer([ADD_BUDGET])])
        item_id = self.ask_for_a_budget()
        self.assertIn("Hotel: 200", self.store.read_doc(item_id).text)
        self.clock.now += timedelta(hours=6)                                  # well past the 10 minutes of an Undo
        self.docs.open(item_id)
        self.stage.doc_editor.notice.first.click()
        settle()
        self.assertEqual(self.store.read_doc(item_id).text, DOC)
        # a second, later one: past 7 days it is refused and nothing changes
        self.docs.on_outcome(self.outcome(item_id, [proposals.doc_add("## Food\n\nCafe: 30", after="Packing")]))
        self.assertIn("Cafe: 30", self.store.read_doc(item_id).text)
        self.clock.now += timedelta(days=8)
        self.docs.open(item_id)
        notice = self.stage.doc_editor.notice
        notice.first.click()
        settle()
        self.assertIn("Cafe: 30", self.store.read_doc(item_id).text)
        self.assertEqual(notice.text(), docs_ui.AUTO_RESTORE_GONE_TEXT)

    def test_the_switch_off_and_the_master_switch_off_leave_the_changes_waiting(self) -> None:
        for extra in ("\n[autonomy]\ndocs = false\n", "\n[autonomy]\nenabled = false\ndocs = true\n"):
            with self.subTest(extra=extra):
                self.make([handoff(), doc_answer([ADD_BUDGET, NEW_PACKING])], extra=extra)
                item_id = self.ask_for_a_budget()
                self.assertEqual(self.store.read_doc(item_id).text, DOC)
                self.assertEqual(len(self.pending(item_id)), 2)
                self.assertEqual([row for row in self.rows() if "Kept on my own" in row], [])
                self.assertIsNone(self.docs._restore)

    def test_the_logs_hold_no_name_or_text(self) -> None:
        self.make([handoff(), doc_answer([ADD_BUDGET, NEW_PACKING])])
        with self.assertLogs("briefing_reader", level="DEBUG") as logs:
            self.ask_for_a_budget()
        text = "\n".join(logs.output)
        self.assertIn("on its own", text)
        for secret in ("Trip", "Packing", "budget", "Hotel", "passport", "adapter"):
            self.assertNotIn(secret, text)


class ChangeTests(AutoDocs):
    def test_a_change_marked_changed_since_jarvis_read_it_keeps_its_own_keep(self) -> None:
        self.make()
        item_id, _ = self.store.create_doc("Trip plan", DOC)
        base = proposals.section_hash(DOC, "Packing")
        change = proposals.doc_replace("Packing", "## Packing\n\n- passport\n- adapter", base=base)
        self.store.save_doc(item_id, DOC.replace("- passport", "- passport\n- charger"))        # edited since it was read
        self.docs.on_outcome(self.outcome(item_id, [change]))
        self.assertEqual(len(self.pending(item_id)), 1, "still waiting")
        self.assertNotIn("adapter", self.store.read_doc(item_id).text)
        self.assertIsNone(self.docs._restore)
        self.assertEqual([row for row in self.rows() if "Kept on my own" in row], [])

    def test_a_stale_change_whose_section_has_gone_waits_while_the_others_go(self) -> None:
        self.make()
        item_id, _ = self.store.create_doc("Trip plan", DOC)
        gone = proposals.doc_replace("No such heading", "## No such heading\n\nx")
        fine = proposals.doc_add("## Food\n\nCafe: 30", after="Packing")
        self.docs.on_outcome(self.outcome(item_id, [gone, fine]))
        self.assertIn("Cafe: 30", self.store.read_doc(item_id).text)
        left = self.pending(item_id)
        self.assertEqual([item["id"] for item in left], [gone["id"]])

    def test_a_sheets_row_is_kept_and_restore_takes_it_out(self) -> None:
        self.make()
        columns = [model.Column("c-a1b2c3", "Item"), model.Column("c-d4e5f6", "Cost")]
        item_id, _ = self.store.create_sheet("Budget", columns, ["c-a1b2c3"])
        first = proposals.sheet_row({"c-a1b2c3": "Hotel", "c-d4e5f6": "200"})
        self.docs.on_outcome(self.outcome(item_id, [first]))
        sheet = self.store.read_sheet(item_id)
        self.assertEqual([row.cells for row in sheet.rows], [{"c-a1b2c3": "Hotel", "c-d4e5f6": "200"}])
        self.assertEqual(sheet.pending, [])
        self.assertTrue(self.store.versions(item_id), "the sheet as it was is saved first")
        self.docs.open(item_id)
        notice = self.stage.sheet_editor.notice
        self.assertEqual(notice.text(), docs_ui.AUTO_KEPT_TEXT)
        notice.first.click()
        settle()
        self.assertEqual(self.store.read_sheet(item_id).rows, [])

    def test_an_agents_run_is_taken_in_and_kept(self) -> None:
        self.make()
        item_id, _ = self.store.create_doc("Trip plan", DOC)
        run = types.SimpleNamespace(id="run1", job_kind="agent", status="ok", lands=("doc", item_id), job_id="job1",
                                    job_name="Fare watcher", started=datetime(2026, 12, 3, 8, 0).astimezone(),
                                    report="Found a cheap flight on Friday.", rows=())
        self.assertEqual(self.docs.import_runs([run], {}), 1)
        text = self.store.read_doc(item_id).text
        self.assertIn("Found a cheap flight on Friday.", text)
        self.assertEqual(self.pending(item_id), [])
        self.assertTrue(any("Kept on my own: Trip plan" in row for row in self.rows()))
        self.assertEqual(self.store.read_version(item_id, self.store.versions(item_id)[0].name), DOC)

    def test_an_agents_run_waits_with_the_switch_off(self) -> None:
        self.make(extra="\n[autonomy]\ndocs = false\n")
        item_id, _ = self.store.create_doc("Trip plan", DOC)
        run = types.SimpleNamespace(id="run1", job_kind="agent", status="ok", lands=("doc", item_id), job_id="job1",
                                    job_name="Fare watcher", started=datetime(2026, 12, 3, 8, 0).astimezone(),
                                    report="Found a cheap flight on Friday.", rows=())
        self.docs.import_runs([run], {})
        self.assertEqual(self.store.read_doc(item_id).text, DOC)
        self.assertEqual(len(self.pending(item_id)), 1)

    def test_the_item_open_on_the_stage_is_not_taken_away_by_another_items_keep(self) -> None:
        self.make()
        mine, _ = self.store.create_doc("My notes", "# Notes\n\nOne.\n")
        other, _ = self.store.create_doc("Trip plan", DOC)
        self.docs.refresh_list()
        self.docs.open(mine)
        self.docs.on_outcome(self.outcome(other, [proposals.doc_add("## Food\n\nCafe: 30", after="Packing")]))
        self.assertEqual(self.docs.current(), mine)
        self.assertIn("Cafe: 30", self.store.read_doc(other).text)


if __name__ == "__main__":
    unittest.main()
