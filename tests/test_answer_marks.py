"""The "Next up" plan, part 7: an Ask answer about the owner's tasks gives one list, and its rows that are NEXT UP rows get the buttons.

Covered: the planner prompts' new rule (both, the same words; the research prompt, which knows nothing of the owner's tasks, left as it
was) and the FRAMES section staying small; the guard in board.answer_match, which desk_ui runs as it puts an answer's frames up (a timeline and a list of the same items - one
list stays, with its own title and the answer's topic; different items keep both; half of the smaller frame's items is "mostly"; a
short title counts only with the same day; charts and maths are never dropped); board.answer_match (the day words it reads; marks for the
table rows and timeline nodes that are an open NEXT UP row by the exact-title rules, including the same-day rule for a short title;
the NEXT UP row's own token, ref and free times and never a word of the answer's text; a row used once); canvas_now's marks (the open
rows as the frame has them, with their day); the protocol's "marks" on a table and a timeline (hostile bodies refused) and the Later /
Schedule requests about their refs; desk_ui's handlers (Go by the frame's own token, Later and Schedule through the NEXT UP row the ref
names now, anything else refused). Fakes only; every name is invented.
"""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from collections import Counter
from datetime import date, datetime
from types import SimpleNamespace
from typing import Any

from briefing_reader import actions, canvas_now, desk_ui, go_links, next_up_time
from briefing_reader.ask import cli
from briefing_reader.board import answer_match, ask_frames, frames, protocol

NOW = datetime(2026, 12, 11, 9, 0)              # a Friday
TODAY = NOW.date()
SURVEY = "https://forms.example.com/fabrikam/viewform"
DEMO = "https://example.org/contoso-demo"
EVIL = "http://e.io/p"

SURVEY_TITLE = "Fill the Fabrikam survey"
DEMO_TITLE = "Prepare the Contoso demo"
NORTH_TITLE = "Northwind budget review notes"
SHORT_TITLE = "Pay dues"


def table(title: str = "Pressing items", rows: list[list[str]] | None = None, **changes: Any) -> dict:
    frame = {"kind": "table", "title": title, "columns": ["Task", "Due"],
             "rows": rows if rows is not None else [[SURVEY_TITLE, "Sat"], [DEMO_TITLE, "Fri"], [NORTH_TITLE, "Mon"]]}
    frame.update(changes)
    return frame


def timeline(title: str = "Coming up", nodes: list[dict] | None = None, **changes: Any) -> dict:
    frame = {"kind": "timeline", "title": title, "today": 0,
             "nodes": nodes if nodes is not None else [{"when": "Fri", "words": DEMO_TITLE, "state": "due"},
                                                       {"when": "Sat", "words": SURVEY_TITLE, "state": "next"},
                                                       {"when": "Mon", "words": NORTH_TITLE, "state": ""}]}
    frame.update(changes)
    return frame


def chart() -> dict:
    return {"kind": "chart", "title": "Hours", "bars": [{"label": "Mon", "value": 2}, {"label": "Tue", "value": 3}]}


def checked(*frame_list: dict, topic: str = "Your week") -> ask_frames.AskFrames:
    return ask_frames.check_answer({"topic": topic, "frames": list(frame_list)})


def kept(*frame_list: dict) -> list[ask_frames.AskFrame]:
    """The frames of an answer as the desk puts them up: checked, then the ones that repeat another's items left out."""
    return answer_match.drop_repeats(checked(*frame_list).frames)[0]


def kinds(found: list[ask_frames.AskFrame]) -> list[str]:
    return [frame.kind for frame in found]


class PromptTests(unittest.TestCase):
    RULE = "The owner's tasks or plans: ONE list, never a timeline plus a table of them."

    def test_both_planner_prompts_say_one_list_in_the_same_words(self) -> None:
        for path in (cli.PROMPT_FILE, cli.PROMPT_FILE_AGENT):
            text = path.read_bytes().decode("ascii")
            self.assertNotIn("\r", text)
            part = text.split("\nFRAMES (topic, frames)\n")[1].split("\n\n")[0]
            self.assertIn(self.RULE, " ".join(part.split()), path.name)

    def test_the_research_prompt_knows_nothing_of_the_owners_tasks_and_is_left_alone(self) -> None:
        text = cli.RESEARCH_PROMPT_FILE.read_bytes().decode("ascii")
        self.assertNotIn("ONE list", text)

    def test_the_frames_section_stays_small(self) -> None:
        text = cli.PROMPT_FILE.read_bytes().decode("ascii")
        self.assertLessEqual(len(text.split("FRAMES (topic, frames)")[1].split("EXAMPLE (invented)")[0]), 640)


class GuardTests(unittest.TestCase):
    def test_a_timeline_and_a_list_of_the_same_items_leave_one_list_with_its_own_title(self) -> None:
        found = kept(timeline(), table())
        self.assertEqual(kinds(found), ["table"])
        self.assertEqual(found[0].title, "Pressing items")
        self.assertEqual(checked(timeline(), table()).topic, "Your week")             # (the answer's topic is the group's own)
        self.assertEqual(kinds(checked(timeline(), table()).frames), ["timeline", "table"])      # (the check itself keeps what it was given)

    def test_the_desk_puts_up_only_the_list_and_says_so_in_one_log_line(self) -> None:
        outcome = SimpleNamespace(frames=checked(timeline(), table(), chart()).frames)
        here = SimpleNamespace(_on_canvas=lambda: False, _now=lambda: NOW, _with_marks=lambda built: built)
        with self.assertLogs("briefing_reader.desk_ui", level="INFO") as logged:
            entries = desk_ui.DeskController._frame_entries(here, outcome)  # noqa: SLF001
        self.assertEqual([entry[4] for entry in entries], ["table:pressing items", "chart:hours"])
        self.assertEqual([entry[0] for entry in entries], ["ask:1", "ask:2"])             # (each keeps its place in the answer)
        self.assertEqual(len(logged.records), 1)
        self.assertNotIn("Pressing", logged.output[0])                                   # (counts only)

    def test_it_does_not_matter_which_comes_first(self) -> None:
        self.assertEqual(kinds(kept(table(), timeline())), ["table"])

    def test_different_items_keep_both(self) -> None:
        other = timeline(nodes=[{"when": "Tue", "words": "Adatum coursework hand in", "state": ""},
                                {"when": "Wed", "words": "Tailspin lab write up", "state": ""}])
        self.assertEqual(kinds(kept(table(), other)), ["table", "timeline"])

    def test_two_tables_of_the_same_items_keep_the_first_and_two_timelines_too(self) -> None:
        self.assertEqual([frame.title for frame in kept(table("One"), table("Two"))], ["One"])
        self.assertEqual([frame.title for frame in kept(timeline("One"), timeline("Two"))], ["One"])

    def test_mostly_is_at_least_half_of_the_smaller_frames_items(self) -> None:
        two = timeline(nodes=[{"when": "Fri", "words": DEMO_TITLE, "state": ""}, {"when": "Tue", "words": "Adatum lab report draft", "state": ""}])
        self.assertEqual(kinds(kept(table(), two)), ["table"])             # one of two: half
        four = timeline(nodes=[{"when": "Fri", "words": DEMO_TITLE, "state": ""}] + [
            {"when": "Tue", "words": f"Adatum lab report {word}", "state": ""} for word in ("draft", "final", "notes")])
        self.assertEqual(kinds(kept(table(), four)), ["table", "timeline"])  # one of four: not mostly

    def test_a_short_title_counts_only_with_the_same_day_on_both_sides(self) -> None:
        short_table = table(rows=[[SHORT_TITLE, "Sat"]])
        same_day = timeline(nodes=[{"when": "Sat", "words": SHORT_TITLE, "state": ""}])
        other_day = timeline(nodes=[{"when": "Mon", "words": SHORT_TITLE, "state": ""}])
        self.assertEqual(kinds(kept(short_table, same_day)), ["table"])
        self.assertEqual(kinds(kept(short_table, other_day)), ["table", "timeline"])
        no_day = table(rows=[[SHORT_TITLE, ""]])
        self.assertEqual(kinds(kept(no_day, timeline(nodes=[{"when": "", "words": SHORT_TITLE, "state": ""}]))), ["table", "timeline"])

    def test_the_same_words_with_a_lead_word_case_and_punctuation_aside_are_the_same_item(self) -> None:
        loud = timeline(nodes=[{"when": "Fri", "words": "DUE: " + DEMO_TITLE.upper() + "!", "state": ""}])
        self.assertEqual(kinds(kept(table(rows=[[DEMO_TITLE, "Fri"]]), loud)), ["table"])

    def test_a_chart_and_maths_are_never_dropped_and_a_lone_frame_stays(self) -> None:
        self.assertEqual(kinds(kept(table(), chart())), ["table", "chart"])
        self.assertEqual(kinds(kept(timeline())), ["timeline"])

    def test_a_table_cell_of_numbers_or_a_day_is_no_title(self) -> None:
        first = table(rows=[["Mon", "1,200"], ["Tue", "900"]])
        second = timeline(nodes=[{"when": "Mon", "words": "Mon", "state": ""}, {"when": "Tue", "words": "Tue", "state": ""}])
        self.assertEqual(kinds(kept(first, second)), ["table", "timeline"])


# ---- the NEXT UP rows an answer is matched to ----------------------------------------------------------------------

def next_row(text: str, day: date | None, ref: str = "", go: str = "", **more: Any) -> dict:
    return {"text": text, "day": day, **({"ref": ref} if ref else {}), **({"go": go} if go else {}), **more}


SLOTS = [{"at": "2026-12-11T10:00", "text": "Today 10 AM"}]
LATER = [{"word": "tonight", "text": "Tonight 7 PM"}]
PICK = {"days": [{"day": "2026-12-11", "text": "Today", "from": "10:00"}], "h24": False}
G1, G2, G3 = ("g" + str(n) * 20 for n in (1, 2, 3))
ROWS = [next_row(SURVEY_TITLE, date(2026, 12, 12), "ti-" + "a" * 20, G1, host="forms.example.com", slots=SLOTS),
        next_row(DEMO_TITLE, date(2026, 12, 11), "ti-" + "b" * 20, G2, sched="✓ Today 4 PM"),
        next_row(SHORT_TITLE, date(2026, 12, 12), "ti-" + "c" * 20, G3)]


def built_table(rows: list[list[str]] | None = None) -> dict:
    return ask_frames.build(checked(table(rows=rows)).frames[0], frame_id="a1").frame


def built_timeline(nodes: list[dict] | None = None) -> dict:
    return ask_frames.build(checked(timeline(nodes=nodes)).frames[0], frame_id="a2").frame


class DayTests(unittest.TestCase):
    def test_the_days_it_reads(self) -> None:
        self.assertEqual(answer_match.read_day("due Sat", TODAY), date(2026, 12, 12))
        self.assertEqual(answer_match.read_day("Friday", TODAY), TODAY)
        self.assertEqual(answer_match.read_day("tomorrow", TODAY), date(2026, 12, 12))
        self.assertEqual(answer_match.read_day("Dec 14", TODAY), date(2026, 12, 14))
        self.assertEqual(answer_match.read_day("14 December", TODAY), date(2026, 12, 14))
        self.assertEqual(answer_match.read_day("12/14", TODAY), date(2026, 12, 14))
        self.assertEqual(answer_match.read_day("2026-12-20", TODAY), date(2026, 12, 20))
        self.assertEqual(answer_match.read_day("Jan 5", TODAY), date(2027, 1, 5))
        for text in ("", "soon", "13/45", "Foo 99", "Feb 30"):
            self.assertIsNone(answer_match.read_day(text, TODAY), text)


class MarkTests(unittest.TestCase):
    def test_a_row_that_is_a_next_up_row_gets_its_token_ref_and_free_times(self) -> None:
        message = built_table()
        self.assertTrue(answer_match.attach(message, ROWS, TODAY, LATER, PICK))
        marks = message["body"]["marks"]
        self.assertEqual([mark["at"] for mark in marks], [0, 1])                      # the Northwind row is none of NEXT UP's
        self.assertEqual(marks[0], {"at": 0, "ref": "ti-" + "a" * 20, "go": G1, "host": "forms.example.com", "slots": SLOTS})
        self.assertEqual(marks[1], {"at": 1, "ref": "ti-" + "b" * 20, "go": G2, "sched": "✓ Today 4 PM"})
        self.assertEqual((message["body"]["later"], message["body"]["pick"]), (LATER, PICK))
        protocol.check_message(message)

    def test_a_timeline_node_is_marked_the_same_way(self) -> None:
        message = built_timeline()
        self.assertTrue(answer_match.attach(message, ROWS, TODAY, LATER, PICK))
        self.assertEqual([(mark["at"], mark["go"]) for mark in message["body"]["marks"]], [(0, G2), (1, G1)])
        protocol.check_message(message)

    def test_an_item_with_no_match_is_untouched_and_so_is_a_frame_with_none(self) -> None:
        rows = [[NORTH_TITLE, "Mon"], ["Adatum lab report draft", "Tue"]]
        message = built_table(rows)
        before = copy.deepcopy(message)
        self.assertFalse(answer_match.attach(message, ROWS, TODAY, LATER, PICK))
        self.assertEqual(message, before)

    def test_no_link_or_word_is_ever_taken_from_the_answers_text(self) -> None:
        rows = [[SURVEY_TITLE + " " + EVIL, "Sat"], [DEMO_TITLE, f"{EVIL} Fri"], ["Fill the Fabrikam survey", EVIL]]
        message = built_table(rows)
        self.assertTrue(answer_match.attach(message, ROWS, TODAY, LATER, PICK))
        text = json.dumps(message["body"]["marks"])
        self.assertNotIn("e.io", text)
        self.assertNotIn("http", text)
        self.assertEqual([mark["at"] for mark in message["body"]["marks"]], [1, 2])     # (a title with a link in it is not the title)

    def test_a_short_title_needs_the_same_day_on_both_sides(self) -> None:
        self.assertEqual([m["at"] for m in answer_match.marks("table", built_table([[SHORT_TITLE, "Sat"]])["body"], ROWS, TODAY)], [0])
        self.assertEqual(answer_match.marks("table", built_table([[SHORT_TITLE, "Mon"]])["body"], ROWS, TODAY), [])
        self.assertEqual(answer_match.marks("table", built_table([[SHORT_TITLE, ""]])["body"], ROWS, TODAY), [])
        node = built_timeline([{"when": "Sat", "words": SHORT_TITLE, "state": ""}])["body"]
        self.assertEqual([m["at"] for m in answer_match.marks("timeline", node, ROWS, TODAY)], [0])
        other = built_timeline([{"when": "Tue", "words": SHORT_TITLE, "state": ""}])["body"]
        self.assertEqual(answer_match.marks("timeline", other, ROWS, TODAY), [])

    def test_a_generic_or_close_title_is_not_matched(self) -> None:
        rows = [["Fill the Fabrikam survey soon", "Sat"], ["Fabrikam survey", "Sat"]]
        self.assertEqual(answer_match.marks("table", built_table(rows)["body"], ROWS, TODAY), [])

    def test_a_row_serves_one_item_only(self) -> None:
        rows = [[SURVEY_TITLE, "Sat"], [SURVEY_TITLE.upper(), "Sun"]]
        self.assertEqual([m["at"] for m in answer_match.marks("table", built_table(rows)["body"], ROWS, TODAY)], [0])

    def test_a_row_that_is_no_longer_open_gives_no_mark(self) -> None:
        self.assertEqual(answer_match.marks("table", built_table()["body"], [], TODAY), [])

    def test_with_no_later_words_only_go_is_taken(self) -> None:
        message = built_table()
        self.assertTrue(answer_match.attach(message, ROWS, TODAY, None, None))
        self.assertEqual(message["body"]["marks"], [{"at": 0, "go": G1, "host": "forms.example.com"}, {"at": 1, "go": G2}])
        self.assertNotIn("later", message["body"])
        protocol.check_message(message)

    def test_another_kind_of_frame_is_left_alone(self) -> None:
        message = ask_frames.build(checked(chart()).frames[0], frame_id="a3").frame
        self.assertFalse(answer_match.attach(message, ROWS, TODAY, LATER, PICK))


# ---- the protocol ---------------------------------------------------------------------------------------------------

def with_marks(message: dict, marks: list[dict], later: Any = LATER, pick: Any = PICK) -> dict:
    out = copy.deepcopy(message)
    out["body"]["marks"] = marks
    if later is not None:
        out["body"]["later"] = later
    if pick is not None:
        out["body"]["pick"] = pick
    return out


class ProtocolTests(unittest.TestCase):
    MARK = {"at": 0, "ref": "ti-" + "a" * 20, "go": G1, "host": "forms.example.com", "slots": SLOTS}

    def test_a_table_and_a_timeline_without_marks_are_as_before_and_with_them_pass(self) -> None:
        for message in (built_table(), built_timeline()):
            protocol.check_message(message)
            checked_ = protocol.check_message(with_marks(message, [self.MARK]))
            self.assertIn("marks", json.loads(checked_.text)["body"])

    def test_hostile_marks_are_refused(self) -> None:
        table_ = built_table()
        bad = [
            [dict(self.MARK, at=3)], [dict(self.MARK, at=-1)], [dict(self.MARK, at=True)], [dict(self.MARK, go="https://e.io/p")],
            [dict(self.MARK, go=EVIL)], [dict(self.MARK, ref="a b")], [dict(self.MARK, host="")], [dict(self.MARK, slots=[])],
            [dict(self.MARK, slots=[{"at": "tomorrow", "text": "x"}])], [dict(self.MARK, slots=SLOTS * 4)],
            [{"at": 0}], [{"at": 0, "go": G1, "slots": SLOTS}], [{"at": 0, "go": G1, "sched": "x"}], [{"at": 0, "go": G1, "extra": 1}],
            [dict(self.MARK, sched_wait=True)], [dict(self.MARK, link=EVIL)], [self.MARK, dict(self.MARK, ref="ti-" + "b" * 20)],
            [self.MARK, dict(self.MARK, at=1)], [], "x", [self.MARK] * 4,
        ]
        for marks in bad:
            with self.subTest(marks=str(marks)[:60]):
                with self.assertRaises(protocol.Refused):
                    protocol.check_message(with_marks(table_, marks))

    def test_a_ref_needs_the_later_popovers_words_and_they_need_a_ref(self) -> None:
        table_ = built_table()
        with self.assertRaises(protocol.Refused):
            protocol.check_message(with_marks(table_, [self.MARK], later=None, pick=None))
        with self.assertRaises(protocol.Refused):
            protocol.check_message(with_marks(table_, [self.MARK], pick=None))
        with self.assertRaises(protocol.Refused):
            protocol.check_message(with_marks(table_, [{"at": 0, "go": G1}]))                    # words with no ref to use them
        with self.assertRaises(protocol.Refused):
            protocol.check_message(with_marks(table_, [self.MARK], later=[{"word": "never", "text": "x"}]))
        with self.assertRaises(protocol.Refused):
            bare = copy.deepcopy(table_)
            bare["body"]["later"] = LATER                                                         # popover words with no marks
            protocol.check_message(bare)
        protocol.check_message(with_marks(table_, [{"at": 0, "go": G1}], later=None, pick=None))   # a Go alone needs none

    def test_the_refs_of_a_marked_frame_are_what_a_later_or_schedule_press_may_be_about(self) -> None:
        message = with_marks(built_table(), [self.MARK, {"at": 1, "ref": "ti-" + "b" * 20, "go": G2}])
        self.assertEqual(protocol.next_up_rows(message), {"ti-" + "a" * 20: 1, "ti-" + "b" * 20: 0})
        self.assertEqual(protocol.next_up_rows(built_table()), {})
        self.assertEqual(protocol.next_up_rows(with_marks(built_table(), [{"at": 0, "go": G1}], None, None)), {})
        rows = {"a1": protocol.next_up_rows(message)}
        later = protocol.check_request("later", json.dumps({"id": "a1", "ref": "ti-" + "a" * 20, "when": "tonight"}), {"a1"}, next_up=rows)
        self.assertEqual((later.kind, later.ref, later.when), ("later", "ti-" + "a" * 20, "tonight"))
        pick = protocol.check_request("schedule", json.dumps({"id": "a1", "ref": "ti-" + "a" * 20, "slot": 0}), {"a1"}, next_up=rows)
        self.assertEqual((pick.kind, pick.slot), ("schedule", 0))
        for kind, payload in (("later", {"id": "a1", "ref": "ti-" + "z" * 20, "when": "tonight"}),
                              ("schedule", {"id": "a1", "ref": "ti-" + "a" * 20, "slot": 1}),
                              ("schedule", {"id": "a1", "ref": "ti-" + "b" * 20, "slot": 0}),
                              ("later", {"id": "a2", "ref": "ti-" + "a" * 20, "when": "tonight"})):
            with self.subTest(kind=kind, payload=payload):
                with self.assertRaises(protocol.Refused):
                    protocol.check_request(kind, json.dumps(payload), {"a1", "a2"}, next_up=rows)


# ---- canvas_now's marks and desk_ui's handlers ----------------------------------------------------------------------

def todo_card(title: str, due: str, link: str = "") -> actions.ProposedAction:
    return actions.parse_action_line(f"Todo: title={title} | due={due} | block= | acct= | link={link}",
                                     link_hosts=("forms.example.com", "example.org"))


LISTED = [{"text": DEMO_TITLE, "day": date(2026, 12, 11)}, {"text": SURVEY_TITLE, "day": date(2026, 12, 12)},
          {"text": SHORT_TITLE, "day": date(2026, 12, 12)}]


class ListedTests(unittest.TestCase):
    """An answer that also shows the to-do list does not draw a timeline of the same tasks."""

    def test_mostly_listed_is_at_least_half_the_items_by_the_exact_rules(self) -> None:
        body = built_timeline()["body"]                                      # Contoso demo, Fabrikam survey, Northwind notes
        self.assertTrue(answer_match.mostly_listed("timeline", body, LISTED, TODAY))                    # two of three
        self.assertFalse(answer_match.mostly_listed("timeline", body, LISTED[:1], TODAY))              # one of three
        self.assertFalse(answer_match.mostly_listed("timeline", body, [], TODAY))
        short = built_timeline([{"when": "Mon", "words": SHORT_TITLE, "state": ""}])["body"]
        self.assertFalse(answer_match.mostly_listed("timeline", short, LISTED, TODAY))                 # a short title needs its day
        same_day = built_timeline([{"when": "Sat", "words": SHORT_TITLE, "state": ""}])["body"]
        self.assertTrue(answer_match.mostly_listed("timeline", same_day, LISTED, TODAY))

    def test_the_desk_leaves_out_a_timeline_the_to_do_list_shows_but_keeps_a_table_and_other_timelines(self) -> None:
        other = timeline(title="Elsewhere", nodes=[{"when": "Tue", "words": "Adatum coursework hand in appendix", "state": ""}])
        outcome = SimpleNamespace(frames=checked(timeline(), other, chart()).frames)
        here = SimpleNamespace(_on_canvas=lambda: False, _now=lambda: NOW, _with_marks=lambda built: built)
        entries = desk_ui.DeskController._frame_entries(here, outcome, LISTED)  # noqa: SLF001
        self.assertEqual([entry[4] for entry in entries], ["timeline:elsewhere", "chart:hours"])
        every = desk_ui.DeskController._frame_entries(here, outcome)  # noqa: SLF001
        self.assertEqual(len(every), 3)
        table_outcome = SimpleNamespace(frames=checked(table()).frames)
        self.assertEqual(len(desk_ui.DeskController._frame_entries(here, table_outcome, LISTED)), 1)

    def test_the_tasks_a_to_do_frame_lists_are_read_with_their_days(self) -> None:
        card = todo_card(DEMO_TITLE, "2026-12-11")
        deadline = SimpleNamespace(title=SURVEY_TITLE, due=datetime(2026, 12, 12, 17, 0))
        notion = SimpleNamespace(title="Adatum lab", due=date(2026, 12, 14))
        found = desk_ui._listed_tasks([card], [deadline], [notion], NOW)  # noqa: SLF001
        self.assertEqual([(item["text"], item["day"]) for item in found],
                         [(DEMO_TITLE, date(2026, 12, 11)), (SURVEY_TITLE, date(2026, 12, 12)), ("Adatum lab", date(2026, 12, 14))])


class NowMarksTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.links = go_links.GoLinks()
        survey, demo, dues = (todo_card(SURVEY_TITLE, "2026-12-12", SURVEY), todo_card(DEMO_TITLE, "2026-12-11", DEMO),
                              todo_card(SHORT_TITLE, "2026-12-12"))
        store = SimpleNamespace(get=lambda _id: {"status": actions.STATUS_CREATED})
        plan = next_up_time.Plan(next_up_time.LaterStore(self.tmp.name), NOW, events=[], card_state=lambda _card: "")
        host = SimpleNamespace(_actions=[survey, demo, dues], _merged_deadlines=[], _store=store, rundown=None, _briefing=None,
                               next_up=SimpleNamespace(plan=lambda _h24: plan))
        self.here = SimpleNamespace(host=host, desk=SimpleNamespace(go_links=self.links), _now=lambda: NOW, _hour24=lambda: False,
                                    _listed=frozenset(), _plan_seen=None)
        self.here._todos = lambda probe=False: canvas_now.NowController._todos(self.here, probe)  # noqa: SLF001

    def marks(self) -> tuple[list[dict], Any, Any, date]:
        return canvas_now.NowController.next_up_marks(self.here)

    def test_the_open_rows_come_with_their_buttons_day_and_the_popovers_words(self) -> None:
        rows, later, pick, today = self.marks()
        self.assertEqual(today, TODAY)
        by_text = {row["text"]: row for row in rows}
        self.assertEqual(set(by_text), {SURVEY_TITLE, DEMO_TITLE, SHORT_TITLE})
        survey = by_text[SURVEY_TITLE]
        self.assertEqual((survey["day"], self.links.resolve(survey["go"])), (date(2026, 12, 12), SURVEY))
        self.assertTrue(survey["ref"])
        self.assertTrue(by_text[SHORT_TITLE]["ref"])
        self.assertEqual(survey["host"], "forms.example.com")
        self.assertTrue(later and pick["days"])
        self.assertIn("tonight", [item["word"] for item in later])
        self.assertEqual(survey["slots"][0]["at"][:10], "2026-12-11")

    def test_the_frame_marks_are_what_the_desk_attaches_and_the_checker_takes(self) -> None:
        rows, later, pick, today = self.marks()
        message = built_table([[SURVEY_TITLE, "Sat"], [SHORT_TITLE, "Sat"], [SHORT_TITLE, "Mon"], ["Something else entirely", "Fri"]])
        self.assertTrue(answer_match.attach(message, rows, today, later, pick))
        self.assertEqual([mark["at"] for mark in message["body"]["marks"]], [0, 1])
        protocol.check_message(message)

    def test_no_list_means_no_rows(self) -> None:
        self.here.host._actions = []
        rows, later, pick, _today = self.marks()
        self.assertEqual((rows, later, pick), ([], None, None))


class DeskTests(unittest.TestCase):
    """desk_ui's checks: Go only through a token the answer's frame carries, Later and Schedule through the NEXT UP row now."""

    def setUp(self) -> None:
        self.opened: list[str] = []
        self.links = go_links.GoLinks()
        self.token = self.links.token_for(SURVEY)
        self.ref = "ti-" + "a" * 20
        mark = {"at": 0, "ref": self.ref, "go": self.token, "slots": SLOTS}
        self.message = with_marks(built_table([[SURVEY_TITLE, "Sat"], [NORTH_TITLE, "Mon"]]), [mark])
        self.message["id"] = "a1"
        self.live = [{"ref": self.ref, "text": SURVEY_TITLE, "summary": "From the mail", "link": SURVEY}]
        self.next_up = SimpleNamespace(laters=[], schedules=[], later=self.later, schedule=self.schedule)
        self.toasts: list[tuple[str, str]] = []
        host = SimpleNamespace(rundown=SimpleNamespace(open_link=self.open), next_up=self.next_up)
        messages = {"a1": self.message, "t1": {"kind": "text", "body": {"text": "x"}}}
        self.desk = SimpleNamespace(feed=SimpleNamespace(frame_message=messages.get), counts=Counter(), go_links=self.links, host=host,
                                    toast=lambda text, undo="": self.toasts.append((text, undo)), _now=lambda: NOW,
                                    _refresh_now=lambda: None, next_up_rows=lambda: self.live)
        for name in ("_next_up_row", "_marked_row", "_hack_card", "_next_up_done"):
            setattr(self.desk, name, getattr(desk_ui.DeskController, name).__get__(self.desk))

    def open(self, link: str) -> bool:
        self.opened.append(link)
        return True

    def later(self, ref: str, *, word: str = "", at: Any = None) -> Any:
        self.next_up.laters.append((ref, word))
        return SimpleNamespace(ok=True, text="Later: Tonight 7 PM", undo="u" + "a" * 12)

    def schedule(self, ref: str, title: str, link: str, start: datetime, minutes: int, *, offered: bool) -> Any:
        self.next_up.schedules.append((ref, title, link, start, offered))
        return SimpleNamespace(ok=True, text="Adding to Google Calendar", undo="")

    def test_go_opens_the_marks_own_link_and_nothing_else(self) -> None:
        desk_ui.DeskController._on_go_item(self.desk, "a1", self.token)  # noqa: SLF001
        self.assertEqual(self.opened, [SURVEY])
        other = self.links.token_for("https://example.org/else")
        for frame_id, token in (("a1", other), ("t1", self.token), ("a1", "g" + "0" * 20), ("a1", EVIL)):
            desk_ui.DeskController._on_go_item(self.desk, frame_id, token)  # noqa: SLF001
        self.assertEqual(self.opened, [SURVEY])

    def test_later_goes_to_the_next_up_row_the_ref_names(self) -> None:
        desk_ui.DeskController._on_later(self.desk, "a1", self.ref, "tonight", "")  # noqa: SLF001
        self.assertEqual(self.next_up.laters, [(self.ref, "tonight")])
        self.assertEqual(self.toasts, [("Later: Tonight 7 PM", "u" + "a" * 12)])

    def test_schedule_takes_the_title_and_link_from_the_row_and_the_time_from_the_frames_own_slot(self) -> None:
        desk_ui.DeskController._on_schedule(self.desk, "a1", self.ref, 0, "")  # noqa: SLF001
        self.assertEqual(self.next_up.schedules, [(self.ref, SURVEY_TITLE, SURVEY, datetime(2026, 12, 11, 10, 0), True)])

    def test_a_ref_the_frame_has_no_mark_for_or_a_row_that_is_gone_is_refused(self) -> None:
        desk_ui.DeskController._on_later(self.desk, "a1", "ti-" + "z" * 20, "tonight", "")  # noqa: SLF001
        desk_ui.DeskController._on_later(self.desk, "t1", self.ref, "tonight", "")  # noqa: SLF001
        self.live = []                                                       # put off or done since: no open NEXT UP row
        desk_ui.DeskController._on_later(self.desk, "a1", self.ref, "tonight", "")  # noqa: SLF001
        desk_ui.DeskController._on_schedule(self.desk, "a1", self.ref, 0, "")  # noqa: SLF001
        self.assertEqual((self.next_up.laters, self.next_up.schedules, self.toasts), ([], [], []))
        self.assertEqual((self.desk.counts["later:refused"], self.desk.counts["schedule:refused"]), (3, 1))

    def test_with_marks_attaches_the_frames_buttons_and_leaves_the_frame_as_made_on_any_trouble(self) -> None:
        rows, later, pick, today = [dict(ROWS[0])], LATER, PICK, TODAY
        now = SimpleNamespace(next_up_marks=lambda: (rows, later, pick, today))
        here = SimpleNamespace(canvas=SimpleNamespace(now=now))
        made = ask_frames.build(checked(table()).frames[0], frame_id="a1")
        sent = desk_ui.DeskController._with_marks(here, made)  # noqa: SLF001
        self.assertEqual([mark["at"] for mark in sent.frame["body"]["marks"]], [0])
        self.assertNotIn("marks", made.frame["body"])                         # (the answer's own frame is never changed)
        broken = SimpleNamespace(canvas=SimpleNamespace(now=SimpleNamespace(next_up_marks=lambda: 1 / 0)))
        self.assertIs(desk_ui.DeskController._with_marks(broken, made), made)  # noqa: SLF001
        no_canvas = SimpleNamespace(canvas=None)
        self.assertIs(desk_ui.DeskController._with_marks(no_canvas, made), made)  # noqa: SLF001
        refused = SimpleNamespace(canvas=SimpleNamespace(now=SimpleNamespace(
            next_up_marks=lambda: ([dict(ROWS[0], go="not a token")], later, pick, today))))
        self.assertIs(desk_ui.DeskController._with_marks(refused, made), made)  # noqa: SLF001


if __name__ == "__main__":
    unittest.main()
