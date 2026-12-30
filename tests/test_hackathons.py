"""The Hackathons frame's data and its sheet writes (the "Next up" plan, part 6): hackathons.py, docs_ui.DocsController.set_cell, and
docs_ui.import_runs adding the radar's Summary and Apply columns.

Covered: which rows are cards (Status New, a deadline of today or later or none, a name; the soonest first, undated last); an older
sheet with the first five columns working with empty Summary and Apply; Apply (the Apply link, else the Link) and Details (the Link,
hidden when it is Apply's); links that are not public https dropped; the card's ref opaque and stable; Later hiding a card through
NEXT UP's own store; the cache (a sheet read again only when it changed or was invalidated); Not for me writing Skipped through the
Documents' own cell edit, leaving every other cell, row and waiting change as it was, with Undo putting the old Status back (and
refusing when the owner changed it since) and no Claude run; a run's Summary and Apply landing on an older sheet as ONE pending column
change (kept first, appended to the right, no column reordered, renamed or removed, no repeat, no column the sheet has already) and on
a new sheet in place. Fakes only: temporary folders, a fake Claude Code that only records; every name is invented (Contoso, Fabrikam,
Northwind, Adatum, Tailspin, Harbor Lights)."""

from __future__ import annotations

import tempfile
import types
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtWidgets import QApplication

from briefing_reader import hackathons, next_up_time
from briefing_reader.docs import model, proposals
from briefing_reader.docs import store as st
from briefing_reader.standing import radar
from tests.ui_fakes import AppHarness, fonts

_app: QApplication | None = None
TODAY = date(2026, 12, 11)
OLD = ("Hackathon", "Organizer", "Deadline", "Link", "Status")
FULL = (*OLD, "Summary", "Apply")
STATUS = ["New", "Registered", "Submitted", "Skipped"]
CONTOSO = "https://hack.contoso.example/hack-one"
FABRIKAM = "https://events.fabrikam.example/apply/two"
NORTHWIND = "https://northwind.example/hack-three"


def setUpModule() -> None:
    global _app
    _app = QApplication.instance() or QApplication(["test_hackathons", "-platform", "offscreen"])
    fonts()


def columns_for(names: tuple[str, ...]) -> list[model.Column]:
    made: list[model.Column] = []
    for name in names:
        spec = next(item for item in radar.preset_of("hackathons").columns if item[0] == name)
        column, _why = model.check_column(spec[0], spec[1], spec[2], taken=tuple(c.name for c in made))
        assert column is not None
        made.append(column)
    return made


def make_sheet(store: st.DocsStore, names: tuple[str, ...] = FULL, rows: list[dict[str, str]] | None = None) -> str:
    """A Hackathons sheet with ``names`` as columns (the radar's types) and one row per dict (column name -> value)."""
    columns = columns_for(names)
    sheet_id, reason = store.create_sheet("Hackathons", columns, keys=[columns[0].id])
    assert sheet_id, reason
    sheet = store.read_sheet(sheet_id)
    by_name = {column.name: column for column in sheet.columns}
    for number, row in enumerate(rows or []):
        cells = {}
        for name, value in row.items():
            if name in by_name:
                parsed, why = model.parse_value(by_name[name], value)
                assert not why, (name, value, why)
                cells[by_name[name].id] = parsed
        sheet.rows.append(st.Row(f"r-0000000{number}", cells))
    assert not store.save_sheet(sheet_id, sheet)
    return sheet_id


def row(name: str, status: str = "New", deadline: str = "", **more: str) -> dict[str, str]:
    return {"Hackathon": name, "Status": status, "Deadline": deadline, **more}


class CardsTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.store = st.DocsStore(Path(tmp.name))

    def cards(self, rows: list[dict[str, str]], names: tuple[str, ...] = FULL, today: date = TODAY) -> list[hackathons.Card]:
        sheet_id = make_sheet(self.store, names, rows)
        return hackathons.cards_of(self.store.read_sheet(sheet_id), today)

    def test_only_new_rows_with_a_name_and_a_deadline_of_today_or_later_or_none_are_cards_soonest_first(self) -> None:
        found = self.cards([
            row("Fabrikam Code Jam", deadline="2026-12-20"),
            row("Contoso Build Night", deadline="2026-12-11"),                  # today: still open
            row("Northwind Hack", deadline="2026-12-10"),                       # yesterday: closed
            row("Adatum Weekend", status="Registered", deadline="2026-12-15"),
            row("Tailspin Jam", status="Skipped", deadline="2026-12-15"),
            row("Harbor Lights Hack"),                                          # no deadline: open, after the dated ones
            row("", deadline="2026-12-13"),                                     # no name
            row("Contoso Late Show", status="", deadline="2026-12-14"),         # no status is not New
            row("Adatum Spring Jam", deadline="2026-12-12"),
        ])
        self.assertEqual([card.name for card in found],
                         ["Contoso Build Night", "Adatum Spring Jam", "Fabrikam Code Jam", "Harbor Lights Hack"])

    def test_the_same_day_keeps_the_sheets_order_and_undated_rows_follow_it(self) -> None:
        found = self.cards([row("Undated B"), row("Dated B", deadline="2026-12-14"), row("Undated A"),
                            row("Dated A", deadline="2026-12-14")])
        self.assertEqual([card.name for card in found], ["Dated B", "Dated A", "Undated B", "Undated A"])

    def test_an_older_sheet_with_the_first_five_columns_works_and_has_no_summary_or_apply(self) -> None:
        found = self.cards([row("Fabrikam Code Jam", deadline="2026-12-20", Organizer="Fabrikam Events", Link=FABRIKAM)], OLD)
        self.assertEqual(len(found), 1)
        card = found[0]
        self.assertEqual((card.organizer, card.summary, card.apply, card.link), ("Fabrikam Events", "", "", FABRIKAM))
        self.assertEqual((card.apply_link, card.details_link), (FABRIKAM, ""))     # the Link is Apply; Details is hidden

    def test_apply_is_the_apply_link_else_the_link_and_details_is_the_link_unless_it_is_the_same(self) -> None:
        found = self.cards([
            row("A one", Link=CONTOSO),                                         # Link only
            row("B two", Link=CONTOSO, Apply=FABRIKAM),                         # both, different
            row("C three", Link=CONTOSO, Apply=CONTOSO),                        # both, the same
            row("D four", Apply=FABRIKAM),                                      # Apply only
            row("E five"),                                                      # neither
        ])
        got = {card.name: (card.apply_link, card.details_link) for card in found}
        self.assertEqual(got, {"A one": (CONTOSO, ""), "B two": (FABRIKAM, CONTOSO), "C three": (CONTOSO, ""),
                               "D four": (FABRIKAM, ""), "E five": ("", "")})

    def test_a_link_that_is_not_public_https_is_never_kept(self) -> None:
        found = self.cards([row("A one", Link="http://hack.contoso.example/x", Apply="https://127.0.0.1/apply"),
                            row("B two", Link="https://192.168.1.5/x")])
        self.assertTrue(all(card.link == "" and card.apply == "" for card in found))

    def test_the_summary_is_one_clean_line(self) -> None:
        found = self.cards([row("A one", Summary="A 48-hour build\nwith prizes   for the best app")])
        self.assertEqual(found[0].summary, "A 48-hour build with prizes for the best app")

    def test_a_sheet_without_a_name_or_status_column_has_no_cards(self) -> None:
        sheet_id = make_sheet(self.store, ("Hackathon", "Deadline"), [{"Hackathon": "A one"}])
        self.assertEqual(hackathons.cards_of(self.store.read_sheet(sheet_id), TODAY), [])
        self.assertEqual(hackathons.cards_of(None, TODAY), [])

    def test_the_ref_is_opaque_and_stable_and_names_no_row_or_sheet(self) -> None:
        sheet_id = make_sheet(self.store, FULL, [row("A one"), row("B two")])
        first = hackathons.cards_of(self.store.read_sheet(sheet_id), TODAY)
        again = hackathons.cards_of(self.store.read_sheet(sheet_id), TODAY)
        self.assertEqual([c.ref for c in first], [c.ref for c in again])
        self.assertEqual(len({c.ref for c in first}), 2)
        for card in first:
            self.assertRegex(card.ref, r"^hk-[0-9a-f]{20}$")
            self.assertNotIn(card.row_id, card.ref)
            self.assertNotIn(sheet_id, card.ref)

    def test_apply_by_words(self) -> None:
        self.assertEqual(hackathons.by_words(None, TODAY), "")
        self.assertEqual(hackathons.by_words(TODAY, TODAY), "today")
        self.assertEqual(hackathons.by_words(TODAY + timedelta(days=1), TODAY), "tomorrow")
        self.assertEqual(hackathons.by_words(date(2027, 1, 9), TODAY), "Sat Jan 9")


class ViewTests(unittest.TestCase):
    """Hackathons.view on a real DocsStore: the cap, Later, and the cache."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.tick = 0

        def clock() -> datetime:
            self.tick += 1
            return datetime(2026, 12, 11, 8, 0, 0) + timedelta(seconds=self.tick)

        self.store = st.DocsStore(self.tmp, clock=clock)
        self.reads = 0
        original = self.store.read_sheet

        def counting(item_id: str):  # type: ignore[no-untyped-def]
            self.reads += 1
            return original(item_id)

        self.store.read_sheet = counting  # type: ignore[method-assign]
        self.seconds = [0.0]
        self.app = types.SimpleNamespace(docs=types.SimpleNamespace(store=self.store))
        self.hacks = hackathons.Hackathons(self.app, clock=lambda: self.seconds[0])
        self.later = next_up_time.LaterStore(self.tmp)
        self.now = datetime(2026, 12, 11, 9, 0)
        self.plan = next_up_time.Plan(self.later, self.now)

    def test_at_most_four_cards_and_the_totals_count_all_open_ones(self) -> None:
        make_sheet(self.store, FULL, [row(f"Jam {n}", deadline=f"2026-12-{12 + n:02d}") for n in range(6)])
        view = self.hacks.view(self.plan, TODAY)
        self.assertEqual([card.name for card in view.cards], ["Jam 0", "Jam 1", "Jam 2", "Jam 3"])
        self.assertEqual((view.total, view.later), (6, 0))

    def test_no_sheet_no_docs_and_no_open_row_give_no_cards(self) -> None:
        self.assertEqual(self.hacks.view(self.plan, TODAY).cards, ())
        self.assertEqual(hackathons.Hackathons(types.SimpleNamespace(docs=None)).view(self.plan, TODAY).cards, ())
        self.assertEqual(hackathons.Hackathons(types.SimpleNamespace()).view(self.plan, TODAY).cards, ())
        make_sheet(self.store, FULL, [row("Done one", status="Registered")])
        self.assertEqual(self.hacks.view(self.plan, TODAY).cards, ())

    def test_later_hides_a_card_until_its_time_and_the_rest_move_up(self) -> None:
        make_sheet(self.store, FULL, [row(f"Jam {n}", deadline=f"2026-12-{12 + n:02d}") for n in range(5)])
        first = self.hacks.view(self.plan, TODAY).cards
        self.assertTrue(self.later.hide(first[0].ref, self.now + timedelta(hours=10), "Tonight", self.now))
        view = self.hacks.view(self.plan, TODAY)
        self.assertEqual([card.name for card in view.cards], ["Jam 1", "Jam 2", "Jam 3", "Jam 4"])
        self.assertEqual((view.total, view.later), (4, 1))
        later_plan = next_up_time.Plan(self.later, self.now + timedelta(hours=11))      # its time came: back, first again
        self.assertEqual(self.hacks.view(later_plan, TODAY).cards[0].name, "Jam 0")
        self.assertTrue(self.later.release(first[0].ref))                            # Undo of the Later: back at once
        self.assertEqual(self.hacks.view(self.plan, TODAY).cards[0].name, "Jam 0")

    def test_the_sheet_is_read_again_only_when_it_changed_was_invalidated_or_is_old(self) -> None:
        sheet_id = make_sheet(self.store, FULL, [row("Jam 0", deadline="2026-12-12")])
        self.hacks.view(self.plan, TODAY)
        before = self.reads
        for _ in range(5):
            self.hacks.view(self.plan, TODAY)
        self.assertEqual(self.reads, before)                                         # cached
        sheet = self.store.read_sheet(sheet_id)
        before = self.reads
        sheet.rows.append(st.Row("r-000000aa", {sheet.columns[0].id: "Jam 1", sheet.columns[4].id: "New"}))
        self.assertFalse(self.store.save_sheet(sheet_id, sheet))
        self.assertEqual([card.name for card in self.hacks.view(self.plan, TODAY).cards], ["Jam 0", "Jam 1"])   # a change shows
        self.assertGreater(self.reads, before)
        before = self.reads
        self.hacks.invalidate()
        self.hacks.view(self.plan, TODAY)
        self.assertEqual(self.reads, before + 1)
        before = self.reads
        self.seconds[0] += hackathons.CACHE_S + 1
        self.hacks.view(self.plan, TODAY)
        self.assertEqual(self.reads, before + 1)
        before = self.reads
        self.hacks.view(self.plan, date(2026, 12, 12))                               # another day: read again
        self.assertEqual(self.reads, before + 1)

    def test_a_deleted_sheet_has_no_cards(self) -> None:
        sheet_id = make_sheet(self.store, FULL, [row("Jam 0")])
        self.assertEqual(len(self.hacks.view(self.plan, TODAY).cards), 1)
        self.store.delete(sheet_id)
        self.assertEqual(self.hacks.view(self.plan, TODAY).cards, ())


class AppCase(unittest.TestCase):
    """One real app (offscreen, a fake Claude Code that only records) with a Documents controller and a Hackathons sheet."""

    names: tuple[str, ...] = FULL
    rows: list[dict[str, str]] = []

    def setUp(self) -> None:
        def prepare(config) -> None:  # type: ignore[no-untyped-def]
            self.sheet_id = make_sheet(st.DocsStore(config.data_dir), self.names, self.rows)

        self.h = AppHarness(self, ask=True, prepare=prepare)
        self.h.reading(autoplay=False)
        self.c = self.h.c
        self.docs = self.c.docs
        self.store = self.docs.store

    def sheet(self):  # type: ignore[no-untyped-def]
        return self.store.read_sheet(self.sheet_id)

    def status_of(self, name: str) -> str:
        sheet = self.sheet()
        column = next(c for c in sheet.columns if c.name == "Status")
        found = next(r for r in sheet.rows if r.cells.get(sheet.columns[0].id) == name)
        return str(found.cells.get(column.id, ""))


class NotForMeTests(AppCase):
    rows = [row("Fabrikam Code Jam", deadline="2026-12-20", Organizer="Fabrikam Events", Link=FABRIKAM, Summary="A weekend build"),
            row("Contoso Build Night", deadline="2026-12-14", Link=CONTOSO)]

    def cards(self) -> list[hackathons.Card]:
        self.c.hackathons.invalidate()
        return self.c.hackathons.cards(TODAY)

    def test_not_for_me_sets_that_rows_status_to_skipped_and_nothing_else_changes(self) -> None:
        before = self.sheet()
        pending = proposals.sheet_row({before.columns[0].id: "Waiting Jam"})
        before.pending = [pending]
        self.assertFalse(self.store.save_sheet(self.sheet_id, before))
        target = self.cards()[1]
        self.assertEqual(target.name, "Fabrikam Code Jam")
        outcome = self.c.hackathons.skip(target.ref, TODAY)
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.text, "Not for me: Fabrikam Code Jam")
        self.assertRegex(outcome.undo, r"^u[0-9a-f]{12}$")
        after = self.sheet()
        self.assertEqual(self.status_of("Fabrikam Code Jam"), "Skipped")
        self.assertEqual(self.status_of("Contoso Build Night"), "New")
        self.assertEqual([r.id for r in after.rows], [r.id for r in before.rows])
        self.assertEqual([c.id for c in after.columns], [c.id for c in before.columns])
        status = next(c for c in after.columns if c.name == "Status")
        for old, new in zip(before.rows, after.rows):
            same = {k: v for k, v in new.cells.items() if k != status.id}
            self.assertEqual(same, {k: v for k, v in old.cells.items() if k != status.id})
        self.assertEqual([item["id"] for item in after.pending], [pending["id"]])        # what waits for Keep still waits
        self.assertEqual([c.name for c in self.cards()], ["Contoso Build Night"])        # the card is gone from the frame
        self.assertEqual(self.h.factory.runner.started, [])                              # no Claude run

    def test_undo_puts_the_old_status_back_once(self) -> None:
        target = self.cards()[1]
        outcome = self.c.hackathons.skip(target.ref, TODAY)
        self.assertTrue(self.c.hackathons.undo(outcome.undo))
        self.assertEqual(self.status_of("Fabrikam Code Jam"), "New")
        self.assertFalse(self.c.hackathons.undo(outcome.undo))                           # used
        self.assertFalse(self.c.hackathons.undo("u" + "0" * 12))                         # never made
        self.assertEqual([c.name for c in self.cards()], ["Contoso Build Night", "Fabrikam Code Jam"])

    def test_undo_leaves_a_status_the_owner_changed_since(self) -> None:
        target = self.cards()[1]
        outcome = self.c.hackathons.skip(target.ref, TODAY)
        column = next(c for c in self.sheet().columns if c.name == "Status")
        found = self.sheet().rows[0]
        self.assertTrue(self.docs.set_cell(self.sheet_id, found.id, column.id, "Registered")[0])    # he changed it by hand
        self.assertFalse(self.c.hackathons.undo(outcome.undo))
        self.assertEqual(self.status_of("Fabrikam Code Jam"), "Registered")

    def test_a_ref_that_is_not_a_card_changes_nothing(self) -> None:
        before = (self.sheet().rows, self.store.info(self.sheet_id).changed)
        for ref in ("hk-" + "0" * 20, "", None, "r-00000000", self.sheet_id):
            self.assertFalse(self.c.hackathons.skip(ref, TODAY).ok)
        self.assertEqual((self.sheet().rows, self.store.info(self.sheet_id).changed), before)
        self.assertEqual(self.c.hackathons.counts.get("skip:taken", 0), 0)

    def test_a_card_whose_row_changed_since_it_was_drawn_is_refused(self) -> None:
        target = self.cards()[1]
        column = next(c for c in self.sheet().columns if c.name == "Status")
        self.assertTrue(self.docs.set_cell(self.sheet_id, self.sheet().rows[0].id, column.id, "Submitted")[0])
        self.assertFalse(self.c.hackathons.skip(target.ref, TODAY).ok)                   # no longer New: not a card now
        self.assertEqual(self.status_of("Fabrikam Code Jam"), "Submitted")

    def test_set_cell_refuses_what_does_not_fit_and_clears_with_none(self) -> None:
        sheet = self.sheet()
        status = next(c for c in sheet.columns if c.name == "Status")
        summary = next(c for c in sheet.columns if c.name == "Summary")
        row_id = sheet.rows[0].id
        self.assertEqual(self.docs.set_cell(self.sheet_id, row_id, status.id, "Maybe"), (False, None))   # not one of its choices
        self.assertEqual(self.docs.set_cell(self.sheet_id, "r-ffffffff", status.id, "Skipped"), (False, None))
        self.assertEqual(self.docs.set_cell(self.sheet_id, row_id, "c-ffffff", "Skipped"), (False, None))
        self.assertEqual(self.docs.set_cell("s-ffffffffffff", row_id, status.id, "Skipped"), (False, None))
        self.assertEqual(self.docs.set_cell(self.sheet_id, row_id, summary.id, None), (True, "A weekend build"))
        self.assertNotIn(summary.id, self.sheet().rows[0].cells)
        self.assertEqual(self.status_of("Fabrikam Code Jam"), "New")


class GrownColumnsTests(AppCase):
    """A run's Summary and Apply on an older sheet and on a new one (docs_ui.import_runs)."""

    names = OLD
    rows = [row("Fabrikam Code Jam", deadline="2026-12-20", Organizer="Fabrikam Events", Link=FABRIKAM)]

    def run_of(self, rows: list[list[str]], run_id: str = "run1", name: str = "Hackathons radar"):  # type: ignore[no-untyped-def]
        return types.SimpleNamespace(id=run_id, job_kind="agent", status="ok", lands=("sheet", self.sheet_id), job_id="job1",
                                     job_name=name, started=datetime(2026, 12, 11, 8, 0).astimezone(), report="", rows=rows)

    def take(self, rows: list[list[str]], **more: str) -> None:
        self.assertEqual(self.docs.import_runs([self.run_of(rows, **more)], {}), 1)

    def test_an_older_sheet_gets_one_pending_column_change_first_and_rows_wait_with_their_summary_and_apply(self) -> None:
        old = self.sheet()
        self.take([["Contoso Build Night", "Contoso Events", "2026-12-14", CONTOSO, "New", "A night of building", FABRIKAM]])
        sheet = self.sheet()
        kinds = [item["kind"] for item in sheet.pending]
        self.assertEqual(kinds, ["columns", "row"])                                      # the columns first, once
        self.assertEqual([c.id for c in sheet.columns], [c.id for c in old.columns])    # nothing kept yet: the sheet is as it was
        columns = [column["name"] for column in sheet.pending[0]["columns"]]
        self.assertEqual(columns, ["Summary", "Apply"])
        ids = {column["name"]: column["id"] for column in sheet.pending[0]["columns"]}
        cells = sheet.pending[1]["cells"]
        self.assertEqual((cells[ids["Summary"]], cells[ids["Apply"]]), ("A night of building", FABRIKAM))

    def test_keep_appends_the_two_columns_at_the_right_and_changes_nothing_that_was_there(self) -> None:
        old = self.sheet()
        self.take([["Contoso Build Night", "Contoso Events", "2026-12-14", CONTOSO, "New", "A night of building", ""]])
        self.docs.keep_all(self.sheet_id)
        new = self.sheet()
        self.assertEqual([c.name for c in new.columns], [*OLD, "Summary", "Apply"])
        self.assertEqual([(c.id, c.name, c.type) for c in new.columns[:5]], [(c.id, c.name, c.type) for c in old.columns])
        self.assertEqual(new.keys, old.keys)
        self.assertEqual(new.rows[0].cells, old.rows[0].cells)                           # the old row: as it was, no Summary, no Apply
        self.assertEqual(len(new.rows), 2)
        summary = next(c for c in new.columns if c.name == "Summary")
        apply = next(c for c in new.columns if c.name == "Apply")
        self.assertEqual(new.rows[1].cells[summary.id], "A night of building")
        self.assertNotIn(apply.id, new.rows[1].cells)                                    # an empty Apply stays empty
        self.assertEqual(new.pending, [])
        found = hackathons.cards_of(new, TODAY)
        self.assertEqual([c.name for c in found], ["Contoso Build Night", "Fabrikam Code Jam"])

    def test_a_second_run_before_the_keep_does_not_propose_the_columns_again(self) -> None:
        self.take([["Contoso Build Night", "Contoso Events", "2026-12-14", CONTOSO, "New", "A night of building", ""]])
        self.take([["Adatum Weekend", "", "2026-12-18", NORTHWIND, "New", "A weekend jam", FABRIKAM]], run_id="run2")
        sheet = self.sheet()
        self.assertEqual([item["kind"] for item in sheet.pending], ["columns", "row", "row"])
        first_ids = {column["name"]: column["id"] for column in sheet.pending[0]["columns"]}
        self.assertIn(first_ids["Summary"], sheet.pending[2]["cells"])                   # the same column ids as the first run's
        self.docs.keep_all(self.sheet_id)
        self.assertEqual([c.name for c in self.sheet().columns], [*OLD, "Summary", "Apply"])

    def test_a_run_for_a_known_row_proposes_its_summary_as_a_cell_change_and_never_touches_its_status(self) -> None:
        self.take([["Fabrikam Code Jam", "", "", "", "", "A weekend of building", FABRIKAM]])
        sheet = self.sheet()
        self.assertEqual([item["kind"] for item in sheet.pending], ["columns", "cell", "cell"])
        self.docs.keep_all(self.sheet_id)
        new = self.sheet()
        summary = next(c for c in new.columns if c.name == "Summary")
        self.assertEqual(new.rows[0].cells[summary.id], "A weekend of building")
        self.assertEqual(self.status_of("Fabrikam Code Jam"), "New")                    # (the blank Status cell changed nothing)
        self.assertEqual(sorted(item["column"] for item in sheet.pending[1:]),
                         sorted(column["id"] for column in sheet.pending[0]["columns"]))   # only the two new columns got cells

    def test_a_run_with_no_summary_or_apply_proposes_no_columns(self) -> None:
        self.take([["Contoso Build Night", "Contoso Events", "2026-12-14", CONTOSO, "New"]])    # five cells: the old shape
        self.take([["Adatum Weekend", "", "", "", "New", "", ""]], run_id="run2")                 # seven cells, both empty
        sheet = self.sheet()
        self.assertEqual([item["kind"] for item in sheet.pending], ["row", "row"])
        self.assertEqual([c.name for c in sheet.columns], list(OLD))

    def test_only_the_missing_header_cell_is_added(self) -> None:
        sheet = self.sheet()
        extra, _ = model.check_column("Summary", "text", (), taken=tuple(c.name for c in sheet.columns))
        sheet.columns.append(extra)
        self.assertFalse(self.store.save_sheet(self.sheet_id, sheet))
        self.take([["Contoso Build Night", "Contoso Events", "2026-12-14", CONTOSO, "New", "A night of building", FABRIKAM]])
        pending = self.sheet().pending
        self.assertEqual([item["kind"] for item in pending], ["columns", "row"])
        self.assertEqual([column["name"] for column in pending[0]["columns"]], ["Apply"])
        self.docs.keep_all(self.sheet_id)
        self.assertEqual([c.name for c in self.sheet().columns], [*OLD, "Summary", "Apply"])

    def test_another_agents_run_never_gets_the_columns(self) -> None:
        self.take([["Contoso Build Night", "Contoso Events", "2026-12-14", CONTOSO, "New", "extra", "extra2"]],
                  name="Internships radar")
        sheet = self.sheet()
        self.assertEqual([item["kind"] for item in sheet.pending], ["row"])
        self.assertEqual(len(sheet.pending[0]["cells"]), 5)                              # the sixth and seventh cells are not a column

    def test_a_sheet_with_no_room_for_two_more_columns_gets_none(self) -> None:
        sheet = self.sheet()
        for number in range(model.MAX_COLUMNS - len(sheet.columns) - 1):
            column, _ = model.check_column(f"Extra {number}", "text", (), taken=tuple(c.name for c in sheet.columns))
            sheet.columns.append(column)
        self.assertFalse(self.store.save_sheet(self.sheet_id, sheet))
        self.take([["Contoso Build Night", "Contoso Events", "2026-12-14", CONTOSO, "New", "A night", ""]])
        self.assertEqual([item["kind"] for item in self.sheet().pending], ["row"])


class NewSheetTests(GrownColumnsTests):
    """A sheet made from the preset now has all seven columns: the run's cells land in them as they come."""

    names = FULL
    rows = []
    test_an_older_sheet_gets_one_pending_column_change_first_and_rows_wait_with_their_summary_and_apply = None  # type: ignore[assignment]
    test_keep_appends_the_two_columns_at_the_right_and_changes_nothing_that_was_there = None  # type: ignore[assignment]
    test_a_second_run_before_the_keep_does_not_propose_the_columns_again = None  # type: ignore[assignment]
    test_a_run_for_a_known_row_proposes_its_summary_as_a_cell_change_and_never_touches_its_status = None  # type: ignore[assignment]
    test_only_the_missing_header_cell_is_added = None  # type: ignore[assignment]
    test_a_sheet_with_no_room_for_two_more_columns_gets_none = None  # type: ignore[assignment]
    test_another_agents_run_never_gets_the_columns = None  # type: ignore[assignment]
    test_a_run_with_no_summary_or_apply_proposes_no_columns = None  # type: ignore[assignment]

    def test_rows_with_and_without_a_summary_and_an_apply_link_land_in_the_sheets_own_columns(self) -> None:
        self.take([["Contoso Build Night", "Contoso Events", "2026-12-14", CONTOSO, "New", "A night of building", FABRIKAM],
                   ["Adatum Weekend", "Adatum", "2026-12-18", NORTHWIND, "New", "", ""],
                   ["Tailspin Jam", "Tailspin", "", "", "New"]])
        self.docs.keep_all(self.sheet_id)
        found = {card.name: card for card in hackathons.cards_of(self.sheet(), TODAY)}
        self.assertEqual(set(found), {"Contoso Build Night", "Adatum Weekend", "Tailspin Jam"})
        self.assertEqual((found["Contoso Build Night"].summary, found["Contoso Build Night"].apply), ("A night of building", FABRIKAM))
        self.assertEqual((found["Adatum Weekend"].summary, found["Adatum Weekend"].apply), ("", ""))
        self.assertEqual((found["Tailspin Jam"].summary, found["Tailspin Jam"].apply), ("", ""))
        self.assertEqual([c.name for c in self.sheet().columns], list(FULL))             # no column change at all


if __name__ == "__main__":
    unittest.main()
