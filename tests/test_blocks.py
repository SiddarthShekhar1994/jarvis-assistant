"""The briefing blocks' model (PLAN-blocks part A; briefing_reader.blocks): a Rundown as block parts, which part and row each
spoken sentence is about (by shared words, no model), what the page is sent and what it may ask back. Qt-free; made-up
names only."""

from __future__ import annotations

import json
import re
import unittest
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

from briefing_reader import blocks, rundown_ui
from briefing_reader.board import scheme
from briefing_reader.rundown import (DeadlineRow, Newsletter, Opportunity, Question, Rundown, RundownItem)

TODAY = date(2026, 10, 5)                         # a Monday
ITEMS = (
    RundownItem(key="northwind account setup", title="Set up your Northwind account", why="You start Tuesday.",
                when="Tue", kind="career", rank=1, link="https://www.example.com/northwind"),
    RundownItem(key="riley essay draft", title="Review Riley's essay draft", why="Due today.", when="Today",
                kind="school", rank=2),
    RundownItem(key="day:2026-10-05", title="Monday is packed", kind="school", rank=3,
                lines=("11:00 Coaching with Sam", "1 PM Seminar with Jordan")),
    RundownItem(key="tailspin club dues", title="Pay the Tailspin club dues", why="Due Friday.", when="Fri",
                kind="extracurricular", rank=4),
)
OPPS = (Opportunity(key="fabrikam swe intern", org="Fabrikam", role="SWE intern", place="Remote",
                    link="https://jobs.example.com/fabrikam", note="Closes Friday; asks for Python."),
        Opportunity(key="litware data intern", org="Litware", role="Data intern", place="Austin",
                    link="https://jobs.example.org/litware"))
FULL = Rundown(
    say="x", items=ITEMS, opportunities=OPPS,
    questions=(Question(key="contoso hackathon", text="Contoso Hackathon shows an old date. Still on?"),),
    newsletters=(Newsletter("Tech Weekly", "Small teams ship faster with plain tools."),),
    deadlines=(DeadlineRow("essay final", TODAY + timedelta(days=1), "Essay final", "11 PM"),
               DeadlineRow("lab report", TODAY + timedelta(days=2), "Lab report"),
               DeadlineRow("quiz two", TODAY + timedelta(days=2), "Quiz two"),
               DeadlineRow("club dues", TODAY + timedelta(days=4), "Club dues"),
               DeadlineRow("far away", TODAY + timedelta(days=9), "Far away"),
               DeadlineRow("past", TODAY - timedelta(days=1), "Past")))


def parts_of(rundown: Rundown = FULL, **kwargs) -> list[blocks.BlockPart]:
    return blocks.build_parts(rundown, TODAY, token=rundown_ui.row_token, **kwargs)


class PartTests(unittest.TestCase):
    def test_every_part_with_something_to_show_in_the_plan_s_order(self) -> None:
        parts = parts_of()
        self.assertEqual([part.id for part in parts], ["items", "week", "opps", "ask", "news"])
        self.assertEqual([part.kick for part in parts],
                         ["01 // Top items", "02 // This week", "03 // Opportunities", "04 // A question",
                          "05 // Newsletters"])
        self.assertEqual([part.title for part in parts],
                         ["Four things today", "Four deadlines", "Two opportunities", "Is this important?",
                          "Newsletters, in short"])
        self.assertEqual([part.frame_id for part in parts][:2], ["blocks:items", "blocks:week"])

    def test_an_empty_part_is_left_out_and_the_numbers_close_up(self) -> None:
        only = replace(FULL, items=(), opportunities=(), deadlines=())
        parts = parts_of(only)
        self.assertEqual([part.id for part in parts], ["ask", "news"])
        self.assertEqual([part.kick for part in parts], ["01 // A question", "02 // Newsletters"])
        self.assertEqual(parts_of(Rundown(say="x")), [])

    def test_titles_count_what_is_really_there(self) -> None:
        one = replace(FULL, items=ITEMS[:1], opportunities=OPPS[:1], deadlines=FULL.deadlines[:1],
                      questions=FULL.questions * 2)
        parts = {part.id: part for part in parts_of(one)}
        self.assertEqual(parts["items"].title, "One thing today")
        self.assertEqual(parts["week"].title, "One deadline this week")
        self.assertEqual(parts["opps"].title, "One opportunity")
        self.assertEqual(parts["ask"].kick, "04 // Questions")
        many = replace(FULL, items=ITEMS * 3)                                # 12 items: the part shows 8, and says 8
        self.assertEqual(parts_of(many)[0].title, "Eight things today")

    def test_the_week_strip_is_today_and_six_days_with_the_busiest_day_flaring(self) -> None:
        week = parts_of()[1]
        self.assertEqual(week.count, 4)                                  # the far-away and the past deadline are out
        self.assertEqual([day.name for day in week.days], ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"])
        self.assertTrue(week.days[0].today)
        self.assertEqual([day.count for day in week.days], [0, 1, 2, 0, 1, 0, 0])
        self.assertEqual([day.hot for day in week.days], [False, False, True, False, False, False, False])
        self.assertEqual(week.days[2].mark, "Lab report +1")
        self.assertEqual([row.day for row in week.rows], [1, 2, 2, 4])
        self.assertEqual(week.foot, (blocks.ACT_OPEN_WEEK,))
        self.assertEqual(week.rows[0].src, "Tue 11 PM")

    def test_one_deadline_per_day_flares_nothing(self) -> None:
        single = replace(FULL, deadlines=(FULL.deadlines[0], FULL.deadlines[3]))
        self.assertFalse(any(day.hot for day in parts_of(single)[1].days))

    def test_item_rows_say_their_kind_when_and_buttons(self) -> None:
        items = parts_of()[0]
        first, second, packed = items.rows[0], items.rows[1], items.rows[2]
        self.assertEqual((first.src, first.chip, first.tone), ("CAREER", "Tue", blocks.TONE_AMBER))
        self.assertEqual(first.acts, ("open", "done", "not_important"))   # its link opens, then Done / Not important
        self.assertEqual(second.acts, ("done", "not_important"))
        self.assertEqual(packed.acts, ("plan_tomorrow", "done"))          # a packed day: Plan tomorrow, never a saved no
        self.assertEqual(packed.chip, "")
        self.assertEqual(first.sub, "You start Tuesday.")

    def test_the_app_says_an_item_s_buttons_when_it_knows_better(self) -> None:
        parts = parts_of(item_view=lambda item: (("send", "edit", "done"), "“Thanks, Riley.”", "example.org"))
        row = parts[0].rows[0]
        self.assertEqual((row.acts, row.sub, row.host), (("send", "edit", "done"), "“Thanks, Riley.”", "example.org"))

    def test_a_row_s_token_is_the_boards_token_of_what_it_is_about(self) -> None:
        items, _week, opps, ask, _news = parts_of()
        self.assertEqual(items.rows[0].token, rundown_ui.row_token("item", "northwind account setup"))
        self.assertEqual(opps.rows[1].token, rundown_ui.row_token("opportunity", "litware data intern"))
        self.assertEqual(ask.rows[0].token, rundown_ui.row_token("question", "contoso hackathon"))
        self.assertEqual(blocks._default_token("item", "k"), rundown_ui.row_token("item", "k"))   # noqa: SLF001
        self.assertEqual(blocks.QUESTION_ACTS, rundown_ui.QUESTION_ACTS)

    def test_opportunities_and_the_question(self) -> None:
        _items, _week, opps, ask, news = parts_of()
        self.assertEqual((opps.rows[0].line, opps.rows[0].src, opps.rows[0].tags), ("SWE intern", "Fabrikam", ("Remote",)))
        self.assertEqual(opps.rows[0].acts, ("open",))
        self.assertEqual(opps.foot, ("open_all",))                        # two links: Open all
        self.assertTrue(ask.amber)
        self.assertEqual(ask.rows[0].acts, ("yes", "already_done", "not_important"))
        self.assertEqual((news.rows[0].src, news.rows[0].line), ("Tech Weekly", "Small teams ship faster with plain tools."))
        self.assertEqual(news.rows[0].acts, ())
        one = parts_of(replace(FULL, opportunities=OPPS[:1]))
        self.assertEqual([p for p in one if p.id == "opps"][0].foot, ())

    def test_no_row_is_ever_without_an_act_off_the_list(self) -> None:
        for part in parts_of():
            for row in part.rows:
                self.assertTrue(set(row.acts) <= set(blocks.ACTS), row.acts)
            self.assertTrue(set(part.foot) <= set(blocks.ACTS))


class MappingTests(unittest.TestCase):
    SAY = ["Northwind starts Tuesday and your account still isn't set up.", "Riley's essay draft needs your review today.",
           "Monday is packed.", "Tailspin club dues are due Friday.", "This week has four deadlines.",
           "The lab report on Wednesday is the big one.", "Two internships are worth your time.",
           "Fabrikam's data role closes Friday, and Litware's fellowship soon.", "One quick question is on the board.",
           "Tech Weekly says small teams ship faster."]

    def spots(self, say=None, parts=None):
        return blocks.map_sentences(say or self.SAY, parts or parts_of())

    def test_each_sentence_finds_its_row_by_shared_words(self) -> None:
        spots = self.spots()
        self.assertEqual(spots[0], blocks.Spot(0, 0))
        self.assertEqual(spots[1], blocks.Spot(0, 1))
        self.assertEqual(spots[2], blocks.Spot(0, 2))
        self.assertEqual(spots[3], blocks.Spot(0, 3))
        self.assertEqual(spots[5], blocks.Spot(1, 1))                     # the lab report row of the week
        self.assertEqual(spots[9], blocks.Spot(4, 0))

    def test_a_sentence_naming_only_a_part_opens_it_with_no_row(self) -> None:
        spots = self.spots()
        self.assertEqual(spots[4], blocks.Spot(1, -1))                    # "deadlines"
        self.assertEqual(spots[6], blocks.Spot(2, -1))                    # "internships" (the opportunities' own word)
        self.assertEqual(spots[8], blocks.Spot(3, -1))                    # "question"

    def test_a_sentence_that_matches_nothing_opens_nothing(self) -> None:
        self.assertEqual(self.spots(["Good luck out there.", "It is sunny.", ""]), [None, None, None])

    def test_a_word_two_rows_share_goes_to_the_next_row_not_an_earlier_one(self) -> None:
        both = replace(FULL, items=(RundownItem(key="a", title="Email Dana about the budget", kind="admin", rank=1),
                                    RundownItem(key="b", title="Email Sam about the budget", kind="admin", rank=2)))
        parts = parts_of(both)
        spots = blocks.map_sentences(["Email Dana.", "The budget email.", "Email Sam."], parts)
        self.assertEqual(spots[0], blocks.Spot(0, 0))
        self.assertEqual(spots[1], blocks.Spot(0, 0))                     # a tie stays at or after the last spot
        self.assertEqual(spots[2], blocks.Spot(0, 1))

    def test_the_second_line_counts_less_than_the_title(self) -> None:
        parts = parts_of()
        # "Tuesday" is only in the first item's second line ("You start Tuesday."): half a point is not enough alone.
        self.assertEqual(blocks.map_sentences(["Tuesday."], parts), [None])
        self.assertEqual(blocks.map_sentences(["Tuesday is early."], parts), [None])
        self.assertEqual(blocks.map_sentences(["Tuesday, you start."], parts), [blocks.Spot(0, 0)])   # two halves

    def test_plurals_meet_and_stop_words_never_match(self) -> None:
        self.assertEqual(blocks.stem("Opportunities"), "opportunity")
        self.assertEqual(blocks.stem("deadlines"), "deadline")
        self.assertEqual(blocks.stem("class"), "class")
        self.assertEqual(blocks.words_of("The", "and a", "Dana's budget"), ("dana", "budget"))

    def test_it_works_with_no_parts(self) -> None:
        self.assertEqual(blocks.map_sentences(["Anything at all."], []), [None])
        self.assertEqual(blocks.map_sentences([], parts_of()), [])

    def test_a_sentence_s_fill_time_is_its_audio_or_its_words(self) -> None:
        self.assertEqual(blocks.fill_ms("Four words in here.", 2400), 2400)
        self.assertEqual(blocks.fill_ms("a b c d e f g h i j", 0), 3800)
        self.assertEqual(blocks.fill_ms("Hi.", 0), blocks.MIN_FILL_MS)


class MessageTests(unittest.TestCase):
    def test_the_messages_the_page_is_sent(self) -> None:
        parts = parts_of()
        load = blocks.msg_load(parts)
        self.assertEqual(load["type"], "load")
        self.assertEqual([part["id"] for part in load["parts"]], ["items", "week", "opps", "ask", "news"])
        first = load["parts"][0]
        self.assertEqual(set(first), {"id", "kick", "title", "amber", "foot", "rows"})
        self.assertEqual(set(first["rows"][0]), {"line", "src", "sub", "chip", "tone", "tags", "acts", "host", "token", "day"})
        week = load["parts"][1]
        self.assertEqual((week["count"], len(week["days"])), (4, 7))
        self.assertEqual(set(week["days"][2]), {"name", "today", "n", "mark", "hot"})
        self.assertEqual(blocks.msg_open("items"), {"type": "open", "part": "items"})
        self.assertEqual(blocks.msg_fill("items", 2, 1500), {"type": "fill", "part": "items", "row": 2, "ms": 1500})
        self.assertEqual(blocks.msg_fill("items", 2, -5)["ms"], 0)
        self.assertEqual(blocks.msg_acts("ask"), {"type": "acts", "part": "ask"})
        self.assertEqual(blocks.msg_rest(), {"type": "rest"})
        self.assertEqual(blocks.msg_amp(0.456), {"type": "amp", "level": 0.46})
        self.assertEqual(blocks.msg_amp(7)["level"], 1.0)
        self.assertEqual(blocks.msg_amp(-3)["level"], -1.0)                # no timing: the page's own pulse
        self.assertEqual(blocks.msg_motion("off"), {"type": "motion", "level": "off"})
        self.assertEqual(blocks.msg_motion("nonsense"), {"type": "motion", "level": "lively"})

    def test_a_message_is_one_json_text_and_never_too_long(self) -> None:
        text = blocks.encode(blocks.msg_load(parts_of()))
        self.assertEqual(json.loads(text)["type"], "load")
        self.assertNotIn("\n", text)
        with self.assertRaises(ValueError):
            blocks.encode({"type": "load", "parts": ["x" * blocks.MAX_MESSAGE]})

    def test_words_stay_words_in_the_message(self) -> None:
        hostile = "<img src=x onerror=alert(1)> & ‮"
        text = blocks.encode(blocks.msg_load(parts_of(replace(FULL, items=(RundownItem(key="k", title=hostile),)))))
        self.assertEqual(json.loads(text)["parts"][0]["rows"][0]["line"], hostile)


class RequestTests(unittest.TestCase):
    KNOWN = {"items": 4, "week": 4, "ask": 1}

    def ask(self, kind="act", **fields):
        payload = {"part": "items", "row": 1, "act": "done", "token": "a1b2c3d4"}
        payload.update(fields)
        return blocks.check_request(kind, json.dumps(payload), self.KNOWN)

    def test_a_button_of_a_part_that_was_sent_is_taken(self) -> None:
        self.assertEqual(self.ask(), blocks.Request("act", "items", 1, "done", "a1b2c3d4"))
        self.assertEqual(self.ask(act="open_week", part="week", row=0).act, "open_week")
        self.assertEqual(blocks.check_request("ready", '{"v":1}', {}), blocks.Request("ready"))
        self.assertEqual(blocks.check_request("full", "{}", {}), blocks.Request("full"))

    def test_everything_else_is_refused_with_a_word(self) -> None:
        cases = [({"part": "nope"}, "part"), ({"row": 4}, "row"), ({"row": -1}, "row"), ({"row": True}, "row"),
                 ({"row": "1"}, "row"), ({"act": "send_all"}, "act"), ({"act": None}, "act"), ({"token": "ZZZZZZZZ"}, "token"),
                 ({"token": "a1b2c3"}, "token"), ({"token": 12345678}, "token")]
        for change, word in cases:
            with self.assertRaises(blocks.Refused, msg=str(change)) as caught:
                self.ask(**change)
            self.assertEqual(caught.exception.reason, word, change)
        for kind, payload, word in (("evil", "{}", "kind"), ("act", "x" * 500, "kind"), ("act", "not json", "json"),
                                    ("act", "[1]", "shape"), ("act", 5, "kind"), (None, "{}", "kind")):
            with self.assertRaises(blocks.Refused) as caught:
                blocks.check_request(kind, payload, self.KNOWN)
            self.assertEqual(caught.exception.reason, word, (kind, payload))

    def test_every_act_of_the_boards_briefing_is_on_the_list(self) -> None:
        from briefing_reader.board import protocol

        self.assertTrue(set(protocol.BRIEFING_ACTS) <= set(blocks.ACTS))
        self.assertIn("open_week", blocks.ACTS)


class PageFilesTests(unittest.TestCase):
    """The blocks page's three files on the board's own scheme: served only to the blocks view, with the board's policy."""

    ASSETS = Path(__file__).resolve().parent.parent / "briefing_reader" / "board" / "assets"

    def test_the_boards_own_allowlist_does_not_know_the_blocks_files(self) -> None:
        for name in ("blocks.html", "blocks.css", "blocks.js"):
            url = f"jarvis-board://board/{name}"
            self.assertEqual(scheme.board_file(url), "", name)             # the board's view and handler refuse them
            self.assertEqual(scheme.board_file(url, blocks=True), name)    # the blocks view's handler serves them
            self.assertNotIn(name, scheme.FILES)
        self.assertEqual(scheme.board_file("jarvis-board://board/../config.toml", blocks=True), "")
        self.assertEqual(scheme.board_file("jarvis-board://board/blocks.js?x=1", blocks=True), "")
        self.assertEqual(scheme.board_file("jarvis-board://board/blocks.html#top", blocks=True), "")
        self.assertEqual(scheme.board_file("https://board/blocks.js", blocks=True), "")
        self.assertEqual(scheme.BLOCKS_URL, "jarvis-board://board/blocks.html")

    def test_each_file_is_served_as_it_is_on_disk_with_its_content_type(self) -> None:
        kinds = {"blocks.html": "text/html;charset=utf-8", "blocks.css": "text/css;charset=utf-8",
                 "blocks.js": "text/javascript;charset=utf-8"}
        for name, kind in kinds.items():
            served = scheme.body(name)
            self.assertIsNotNone(served, name)
            self.assertEqual(served, (kind, (self.ASSETS / name).read_bytes()))
        self.assertIsNone(scheme.body("blocks.txt"))

    def test_the_page_has_the_boards_policy_and_makes_no_inline_markup(self) -> None:
        html = (self.ASSETS / "blocks.html").read_text(encoding="utf-8")
        board = (self.ASSETS / "board.html").read_text(encoding="utf-8")
        policy = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)"', html).group(1)
        self.assertEqual(policy, re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)"', board).group(1))
        self.assertNotRegex(html, r"<script>|\sstyle=|\son\w+=|<img|<a |<iframe")
        self.assertEqual(re.findall(r'(?:src|href)="([^"]+)"', html),
                         ["jarvis-board://board/tokens.css", "jarvis-board://board/blocks.css",
                          "jarvis-board://board/qwebchannel.js", "jarvis-board://board/blocks.js"])

    def test_the_script_sets_words_as_text_and_reaches_nowhere(self) -> None:
        script = (self.ASSETS / "blocks.js").read_text(encoding="utf-8")
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                       "fetch(", "XMLHttpRequest", "WebSocket", "sendBeacon", "window.open", "location", "setAttribute('style'",
                       "setAttribute('href'", "setAttribute('src'", "importScripts", "localStorage"):
            self.assertNotIn(banned, script, banned)
        css = (self.ASSETS / "blocks.css").read_text(encoding="utf-8")
        self.assertNotRegex(css, r"url\(|@import|https?:")
        for source in (script, css):
            self.assertNotIn(chr(13), source, source)                                  # LF only


if __name__ == "__main__":
    unittest.main()
