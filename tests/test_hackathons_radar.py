"""The Hackathons radar fills a one-line Summary and an Apply link in its one existing run (the "Next up" plan, part 6): the preset
(words and columns, the two new ones appended to the right), the columns a sheet made before this part lacks (``radar.grown_columns``),
the run's prompt and schema (the columns it is offered, the lines that say what Summary and Apply hold, rows read strictly with
seven cells or five), and the runner making exactly ONE Claude run and writing nothing into the docs folder. Fakes only; every name
is invented."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from briefing_reader.ask import stream
from briefing_reader.config import AskConfig, StandingConfig
from briefing_reader.docs import model as docs_model
from briefing_reader.docs import store as docs_store
from briefing_reader.standing import agents, model, radar, runner
from briefing_reader.standing.agents import AgentAnswer
from briefing_reader.standing.engine import StandingResult
from briefing_reader.standing.store import AppState, Definitions, RunFiles, RunRequests, StandingFiles
from tests.ask_fakes import result_event
from tests.standing_fakes import AGENT_ID, agent_data
from tests.test_standing_runner import T0, Reader

OLD = ("Hackathon", "Organizer", "Deadline", "Link", "Status")
SUMMARY_LINE = "Summary: one line"
CHARTERED = "Hackathons radar"


def snapshot(folder: Path) -> dict:
    return {path: (path.stat().st_size, path.stat().st_mtime_ns) for path in folder.rglob("*") if path.is_file()}


class PresetTests(unittest.TestCase):
    def test_the_presets_columns_keep_the_old_five_first_and_append_summary_and_apply(self) -> None:
        preset = radar.preset_of("hackathons")
        names = [column[0] for column in preset.columns]
        self.assertEqual(names, [*OLD, "Summary", "Apply"])
        self.assertEqual(dict((c[0], c[1]) for c in preset.columns)["Apply"], "link")
        self.assertEqual(dict((c[0], c[1]) for c in preset.columns)["Summary"], "text")
        self.assertEqual(preset.keys, 1)

    def test_the_words_ask_for_a_summary_and_an_apply_link_and_still_pass_the_setup_checks(self) -> None:
        from briefing_reader.standing.setup import check_words

        preset = radar.preset_of("hackathons")
        words = check_words(preset.words)
        self.assertIn("one-line summary", words)
        self.assertIn("apply link", words)
        self.assertIn("separate registration link", words)

    def test_the_agent_the_preset_makes_plans_all_seven_columns_in_a_new_sheet(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            agent = radar.preset_agent(radar.preset_of("hackathons"), ["personal"], calendar_ok=False, docs_dir=Path(tmp),
                                       now=T0, runs_per_day=4)
        self.assertEqual([column[0] for column in agent.lands_columns], [*OLD, "Summary", "Apply"])

    def test_grown_columns_are_what_an_older_sheet_lacks_for_the_hackathons_radar_only(self) -> None:
        self.assertEqual([c[0] for c in radar.grown_columns("Hackathons radar", OLD)], ["Summary", "Apply"])
        self.assertEqual([c[0] for c in radar.grown_columns("  hackathons RADAR ", [*OLD, "summary"])], ["Apply"])
        self.assertEqual(radar.grown_columns("Hackathons radar", [*OLD, "Summary", "Apply"]), ())
        self.assertEqual(radar.grown_columns("Internships radar", OLD), ())
        self.assertEqual(radar.grown_columns("Morning mail", OLD), ())
        self.assertEqual(radar.grown_columns(None, OLD), ())
        self.assertEqual(radar.column_hints("Hackathons radar").keys(), {"Summary", "Apply"})
        self.assertEqual(radar.column_hints("Internships radar"), {})


class PromptTests(unittest.TestCase):
    def test_the_sheet_block_tells_the_run_what_summary_and_apply_hold_and_other_blocks_are_unchanged(self) -> None:
        columns = [docs_model.Column("", "Hackathon", "text"), docs_model.Column("", "Summary", "text"),
                   docs_model.Column("", "Apply", "link")]
        plain = agents.sheet_block("Hackathons", columns)
        self.assertEqual(plain, '<sheet name="Hackathons">\ncolumns: Hackathon [text] | Summary [text] | Apply [link]\n</sheet>')
        hinted = agents.sheet_block("Hackathons", columns, radar.column_hints("Hackathons radar"))
        self.assertIn("columns: Hackathon [text] | Summary [text] | Apply [link]\n", hinted)
        self.assertIn("\nSummary: one line, at most 140 characters", hinted)
        self.assertIn("\nApply: the registration or apply link when the mail has one separate from Link; else empty", hinted)
        self.assertNotIn("Hackathon:", hinted)

    def test_a_run_reads_rows_of_seven_cells_or_five_and_no_more(self) -> None:
        init = stream.InitSummary("none", ("StructuredOutput",), 0, "claude-sonnet-4-5", "2.1.293", True)
        seven = ["Contoso Build Night", "Contoso Events", "2026-12-14", "https://hack.contoso.example/x", "New", "A night", ""]
        answer = {"report": "One new.", "summary": "One", "needs_owner": False}
        got = agents.agent_reader(7)(result_event(dict(answer, rows=[seven, seven[:5]])), init)
        self.assertEqual(got.rows, (tuple(seven), tuple(seven[:5])))  # type: ignore[union-attr]
        bad = agents.agent_reader(7)(result_event(dict(answer, rows=[seven + ["x"]])), init)
        self.assertEqual(getattr(bad, "kind", ""), stream.GARBLED)
        schema = agents.rows_property(7)
        self.assertEqual(schema["items"]["maxItems"], 7)


class SheetEngine:
    def __init__(self, rows) -> None:  # type: ignore[no-untyped-def]
        self.calls: list[dict] = []
        self.rows = rows

    def run(self, prompt, *, kind, model, timeout_s, read, cancel=None, **extra):  # type: ignore[no-untyped-def]
        self.calls.append({"prompt": prompt, "kind": kind, **extra})
        return StandingResult(answer=AgentAnswer("One came in.", "One new", False, (), tuple(self.rows)))


class RunnerTests(unittest.TestCase):
    """The run on an older sheet (five columns) and on one made from the new preset (seven)."""

    def make(self, names: tuple[str, ...], agent_name: str = CHARTERED) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.files = StandingFiles(self.data)
        self.now = T0
        self.config = SimpleNamespace(data_dir=self.data, standing=StandingConfig(enabled=True),
                                      ask=AskConfig(enabled=True), accounts={"personal": None})
        store = docs_store.DocsStore(self.data)
        made: list[docs_model.Column] = []
        for name in names:
            spec = next(item for item in radar.preset_of("hackathons").columns if item[0] == name)
            column, _ = docs_model.check_column(spec[0], spec[1], spec[2], taken=tuple(c.name for c in made))
            made.append(column)
        self.sheet_id, _ = store.create_sheet("Hackathons", made, keys=[made[0].id])
        agent = model.agent_from(dict(agent_data(), name=agent_name, mail=[], calendar_days=0, notes=True,
                                      trigger={"kind": "manual"},
                                      lands={"kind": "sheet", "id": self.sheet_id, "name": "Hackathons"}))
        Definitions(self.files).save([agent], [])
        AppState(self.files).set_consent(True)
        self.engine = SheetEngine([["Contoso Build Night", "Contoso Events", "2026-12-14", "https://hack.contoso.example/x",
                                    "New", "A night of building", "https://events.fabrikam.example/apply"]])

    def check(self) -> runner.CheckResult:
        RunRequests(self.files).ask(AGENT_ID, self.now)
        deps = runner.Deps(readers={"personal": Reader([])}, engine=self.engine, clock=lambda: self.now,
                           app_running=lambda: False, tell_app=lambda runs: True, start_app=lambda: True,
                           hold_extra_usage=lambda until: None, own=lambda: ["owner@example.com"],
                           notes=lambda: ["Prefers online events."])
        return runner.run_check(self.config, deps, origin=runner.ORIGIN_TASK)

    def test_an_older_sheet_is_offered_summary_and_apply_after_its_own_columns_in_the_one_run(self) -> None:
        self.make(OLD)
        before = snapshot(self.data / "docs")
        self.check()
        self.assertEqual(len(self.engine.calls), 1)                                       # one Claude run, no extra one
        call = self.engine.calls[0]
        self.assertIn("columns: Hackathon [text] | Organizer [text] | Deadline [date] | Link [link] | "
                      "Status [choice (New, Registered, Submitted, Skipped)] | Summary [text] | Apply [link]", call["prompt"])
        self.assertIn(SUMMARY_LINE, call["prompt"])
        self.assertIn("\nApply: the registration or apply link", call["prompt"])
        self.assertEqual(call["schema_extra"]["rows"]["items"]["maxItems"], 7)
        self.assertEqual(snapshot(self.data / "docs"), before)                            # the runner never writes there
        (path,) = RunFiles(self.files).paths()
        record = RunFiles.read(path)
        self.assertEqual(len(record["rows"][0]), 7)                                       # the run file holds what the run gave

    def test_a_sheet_with_all_seven_columns_is_offered_each_once(self) -> None:
        self.make((*OLD, "Summary", "Apply"))
        self.check()
        call = self.engine.calls[0]
        self.assertEqual(call["prompt"].count("Summary [text]"), 1)
        self.assertEqual(call["prompt"].count("Apply [link]"), 1)
        self.assertEqual(call["schema_extra"]["rows"]["items"]["maxItems"], 7)
        self.assertIn(SUMMARY_LINE, call["prompt"])

    def test_a_sheet_with_only_summary_is_offered_the_missing_apply(self) -> None:
        self.make((*OLD, "Summary"))
        self.check()
        prompt = self.engine.calls[0]["prompt"]
        self.assertEqual(prompt.count("Summary [text]"), 1)
        self.assertIn("| Summary [text] | Apply [link]\n", prompt)
        self.assertEqual(self.engine.calls[0]["schema_extra"]["rows"]["items"]["maxItems"], 7)

    def test_another_agent_on_the_same_sheet_is_offered_only_the_sheets_own_columns_and_no_hints(self) -> None:
        self.make(OLD, agent_name="Internships radar")
        self.check()
        call = self.engine.calls[0]
        self.assertNotIn("Summary", call["prompt"])
        self.assertEqual(call["schema_extra"]["rows"]["items"]["maxItems"], 5)


if __name__ == "__main__":
    unittest.main()
