"""The same to-do said again in other words (L-B5 of the bug hunt of 2026-12-08): standing.dupes's rule (same due day,
similar titles; a different task on the same day is kept), the runner leaving out a reworded to-do a later run
proposes, one the owner declined and one already on the To-do list (with one log line, no title in it), and the
Approvals list folding the repeats already waiting into the newest card. Everything is fake and in a temp folder."""

from __future__ import annotations

import logging
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from briefing_reader import standing_ui, todo_notion
from briefing_reader.actions import parse_action_line
from briefing_reader.config import AskConfig, StandingConfig
from briefing_reader.standing import cards as standing_cards
from briefing_reader.standing import dupes, model, runner
from briefing_reader.standing.agents import AgentAnswer
from briefing_reader.standing.engine import StandingResult
from briefing_reader.standing.store import AppState, Definitions, RunFiles, StandingFiles
from tests.test_standing_google import message
from tests.test_standing_model import AGENT
from tests.test_standing_runner import T0, Engine, Reader

EVALS = ["Complete all course evaluations (5 classes)", "Complete all 5 course evaluations (by 23:30)",
         "Complete course evaluations for early grade access, all 5 classes"]
FINAL = ["HIST 10 final exam (online, lockdown browser)", "Take the HIST 10 final exam (lockdown browser and webcam)"]


class RuleTests(unittest.TestCase):

    def test_reworded_titles_are_the_same_thing(self) -> None:
        for group in (EVALS, FINAL, ["Optional: CHEM 2 extra credit", "CHEM 2 extra credit (optional)"]):
            for other in group[1:]:
                self.assertTrue(dupes.similar(group[0], other), (group[0], other))

    def test_other_tasks_are_not(self) -> None:
        for one, two in (("CHEM 2 design project video: start drafting", "CHEM 2 course exam (window 5:30-10 pm)"),
                         ("Register for the Contoso hackathon", "Register for the Fabrikam hackathon"),
                         ("MATH 3 mock final 4", "MATH 3 worksheet check"),
                         ("Reply to Dana about the offer", "Reply to Riley about the offer form")):
            self.assertFalse(dupes.similar(one, two), (one, two))

    def test_the_due_day_must_match(self) -> None:
        self.assertTrue(dupes.same_thing(FINAL[0], "2026-11-20T14:30", FINAL[1], "2026-11-20T15:00"))
        self.assertFalse(dupes.same_thing(FINAL[0], "2026-11-20T14:30", FINAL[1], "2026-11-21"))
        self.assertFalse(dupes.same_thing(FINAL[0], "", FINAL[1], "2026-11-20"))

    def test_keys(self) -> None:
        keys = [f"{EVALS[0].casefold()}|2026-11-20T23:30", "personal|m0001"]
        self.assertEqual(dupes.twin_key(f"{EVALS[1].casefold()}|2026-11-20T23:30", keys), keys[0])
        self.assertEqual(dupes.twin_key(f"{EVALS[1].casefold()}|2026-11-21", keys), "")
        self.assertEqual(dupes.twin_key("personal|m0002", keys), "")          # a reply's key is never a twin
        self.assertEqual(dupes.twin_row("Hist 10: take the final exam (lockdown browser, webcam)", "2026-11-20",
                                        [("HIST 10: take the final exam (LockDown Browser, webcam, 2 hrs)",
                                          "2026-11-20")]),
                         "HIST 10: take the final exam (LockDown Browser, webcam, 2 hrs)")


def todo(title: str, due: str = "2026-11-20 23:30") -> str:
    return f"Todo: title={title} | due={due} | block= | acct= | link="


class RunnerTests(unittest.TestCase):

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name)
        self.files = StandingFiles(self.data_dir)
        self.config = SimpleNamespace(data_dir=self.data_dir, standing=StandingConfig(enabled=True),
                                      ask=AskConfig(enabled=True), accounts={"personal": None})
        self.agent = model.agent_from(dict(AGENT, mail=[{"account": "personal", "query": "from:prof@example.edu"}],
                                           trigger={"kind": "time", "times": ["08:00"]}, calendar_days=0,
                                           runs_per_day=4, proposes=["todo"]))
        Definitions(self.files).save([self.agent], [])
        AppState(self.files).set_consent(True)
        self.reader, self.engine = Reader([]), Engine()
        self.rows: list[tuple[str, str]] = []
        self.now = T0.replace(hour=8, minute=1)
        self.check()                                        # the slot's baseline
        self.now += timedelta(days=1)
        self.check()                                        # the mail mark's baseline (nothing to read: no run)
        self.mails = 0

    def check(self) -> None:
        deps = runner.Deps(readers={"personal": self.reader}, engine=self.engine, clock=lambda: self.now,
                           app_running=lambda: True, tell_app=lambda runs: True, own=lambda: ["owner@example.com"],
                           todos=lambda: list(self.rows))
        runner.run_check(self.config, deps, origin=runner.ORIGIN_TASK)

    def day(self, *lines: str) -> list[str]:
        """The next day's 08:00 run with one new mail; the titles of the cards it made."""
        self.now += timedelta(days=1)
        self.mails += 1
        item = message(self.mails, self.now - timedelta(minutes=30), body="Course notice")
        self.reader.messages[item["id"]] = item
        self.engine.next = [StandingResult(answer=AgentAnswer("Report.", "Summary", False, tuple(lines)))]
        self.check()
        record = RunFiles.read(RunFiles(self.files).paths()[-1])
        return [parse_action_line(card["line"]).title for card in record.get("cards") or []]

    def test_a_reworded_to_do_is_proposed_once(self) -> None:
        self.assertEqual(self.day(todo(EVALS[0])), [EVALS[0]])
        with self.assertLogs("briefing_reader.standing.runner", logging.INFO) as logs:
            made = self.day(todo(EVALS[1]), todo("MATH 3 worksheet check"))
        self.assertEqual(made, ["MATH 3 worksheet check"])                  # another task the same day is kept
        said = [line for line in logs.output if "left out" in line]
        self.assertEqual(len(said), 1)
        self.assertIn("1 card(s) left out", said[0])
        self.assertNotIn("evaluations", said[0].casefold())                 # no title in the log
        self.assertEqual(self.day(todo(EVALS[2])), [])
        self.assertEqual(len(self.engine.prompts), 3)

    def test_declined_is_not_proposed_again_and_another_day_is_new(self) -> None:
        self.day(todo(FINAL[0], "2026-11-20 14:30"))                        # (the owner declines it: still proposed)
        self.assertEqual(self.day(todo(FINAL[1], "2026-11-20 15:00")), [])
        self.assertEqual(self.day(todo(FINAL[1], "2026-11-27 15:00")), [FINAL[1]])   # the next week's: new

    def test_one_already_on_the_to_do_list_is_left_out(self) -> None:
        self.rows = [("HIST 10: take the final exam (LockDown Browser, webcam, 2 hrs)", "2026-11-20"),
                     ("CHEM 2: lab report", "")]
        self.assertEqual(self.day(todo(FINAL[1]), todo("CHEM 2 course exam (window 5:30-10 pm)")),
                         ["CHEM 2 course exam (window 5:30-10 pm)"])

    def test_the_saved_to_do_list_is_read(self) -> None:
        store = todo_notion.TodoNotionStore(self.data_dir, "0" * 32, clock=lambda: self.now)
        store.replace_rows([todo_notion.NotionTodo("1" * 32, "HIST 10: take the final exam", "Not started",
                                                   self.now.date()),
                            todo_notion.NotionTodo("2" * 32, "CHEM 2: lab report", "Done", None)], self.now)
        self.assertEqual(todo_notion.saved_titles(self.data_dir),
                         [("HIST 10: take the final exam", self.now.date().isoformat()), ("CHEM 2: lab report", "")])
        self.assertEqual(todo_notion.saved_titles(self.data_dir / "nothing"), [])


class ApprovalsTests(unittest.TestCase):
    """standing_ui.StandingController._cards on a fake host: the repeats already waiting are folded."""

    def record(self, title: str, due: str = "2026-11-20 23:30") -> dict:
        line = todo(title, due)
        key = f"{title.casefold()}|{due.replace(' ', 'T')}"
        card = standing_cards.with_job(parse_action_line(line), job_kind="agent", job_id=AGENT["id"], key=key)
        return standing_cards.record(card, line=line, job={"kind": "agent", "id": AGENT["id"]}, key=key)

    def controller(self, runs: list[list[dict]], *, decided: set[str] = frozenset(), rows=()) -> SimpleNamespace:
        host = SimpleNamespace(_store=SimpleNamespace(is_decided=lambda card_id: card_id in decided),
                               _source_lists={}, _tn=SimpleNamespace(rows=list(rows)))
        fake = SimpleNamespace(host=host, definitions=SimpleNamespace(problem=""), app_state=SimpleNamespace(
            is_withdrawn=lambda _id: False),
            runs=[SimpleNamespace(id=f"run{n}", job_id=AGENT["id"], cards=cards) for n, cards in enumerate(runs)])
        fake._jobs = lambda: {AGENT["id"]: object()}
        fake._aliases = lambda: ["personal"]
        fake._binding_ok = lambda job, alias: True
        fake._todo_rows = lambda: standing_ui.StandingController._todo_rows(fake)
        return fake

    def titles(self, fake: SimpleNamespace) -> list[str]:
        return [card.title for card in standing_ui.StandingController._cards(fake)]

    def test_the_newest_of_the_repeats_shows(self) -> None:
        fake = self.controller([[self.record(EVALS[0])], [self.record(EVALS[1]), self.record("MATH 3 worksheet")],
                                [self.record(EVALS[2])]])                  # runs: oldest first
        with self.assertLogs("briefing_reader.standing_ui", logging.INFO) as logs:
            self.assertEqual(self.titles(fake), [EVALS[2], "MATH 3 worksheet"])
        self.assertTrue(any("2 waiting card(s) left out" in line for line in logs.output))

    def test_a_decided_one_or_a_to_do_row_hides_its_repeats(self) -> None:
        old, new = self.record(FINAL[0], "2026-11-20 14:30"), self.record(FINAL[1], "2026-11-20 15:00")
        fake = self.controller([[old], [new]], decided={old["id"]})
        self.assertEqual(self.titles(fake), [])
        rows = [todo_notion.NotionTodo("1" * 32, "Course evaluations: complete all 5 classes", "Not started",
                                       T0.date().replace(day=20))]
        fake = self.controller([[self.record(EVALS[0])], [self.record("MATH 3 worksheet")]], rows=rows)
        self.assertEqual(self.titles(fake), ["MATH 3 worksheet"])


if __name__ == "__main__":
    unittest.main()
