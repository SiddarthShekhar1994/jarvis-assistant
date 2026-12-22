"""Go targets and one-line summaries of the board's to-do rows (the "Next up" plan, part 1).

Covered: go_links.GoLinks (token -> public https link only; an unknown, expired, malformed or non-https one opens nothing),
each link source (a Todo card's own link, a deadline's calendar page, the briefing item of exactly the same title, the Notion
page, a follow-up's Gmail thread) and where it falls back, the summaries, board.frames.from_todos with and without ``go``, the
checker of the new row fields and of the "go_item" request (board.protocol), and desk_ui's own check before a link is opened.
Nothing here starts the web engine (tests/board_probe.py's "todo_go" case does, with test_board_lockdown). Every name is
invented; nothing reaches the network.
"""

from __future__ import annotations

import json
import unittest
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

from briefing_reader import actions, agenda, desk_ui, go_links
from briefing_reader.agenda import Deadline
from briefing_reader.board import frames, protocol
from briefing_reader.go_links import GoLinks, TodoGo
from briefing_reader.rundown import RundownItem
from briefing_reader.todo_notion import NotionTodo

NOW = datetime(2026, 11, 17, 10, 0)
PAGE = "0123456789abcdef0123456789abcdef"
SURVEY = "https://docs.google.com/forms/d/abc123/viewform"
EVENT = "https://www.google.com/calendar/event?eid=abc123"
MAIL = "https://mail.google.com/mail/u/0/#all/abc123"


def card(title: str = "Fill the Fabrikam survey", link: str = "", due: str = "2026-11-19") -> actions.ProposedAction:
    return actions.parse_action_line(f"Todo: title={title} | due={due} | block= | acct= | link={link}")


def notion_row(title: str = "Tailspin online assessment", kind: str = "Homework", due: date | None = date(2026, 11, 20),
               page_id: str = PAGE) -> NotionTodo:
    return NotionTodo(page_id, title, "Not started", due, "", kind=kind)


def item(title: str, why: str = "", link: str | None = None, key: str = "k1") -> RundownItem:
    return RundownItem(key=key, title=title, why=why, link=link)


def rows_of(built: frames.Built) -> list[dict]:
    return built.frame["body"]["rows"]


class TokenTests(unittest.TestCase):
    def test_a_public_https_link_gets_a_token_that_gives_it_back(self) -> None:
        links = GoLinks()
        token = links.token_for(SURVEY)
        self.assertRegex(token, r"^g[0-9a-f]{20}$")
        self.assertRegex(token, protocol.GO_TOKEN_RE.pattern)
        self.assertEqual(links.resolve(token), SURVEY)
        self.assertEqual(links.token_for(SURVEY), token)                      # a row built again keeps its token
        self.assertEqual(len(links), 1)

    def test_a_link_that_is_not_public_https_gets_no_token(self) -> None:
        links = GoLinks()
        for link in ("http://forms.example.org/x", "javascript:alert(1)", "file:///C:/secret.txt", "https://localhost/x",
                     "https://192.168.1.5/x", "https://127.0.0.1/", "https://user:pw@example.org/", "https://example.org:8443/",
                     "ftp://example.org/x", "", None, 7, "https://exa mple.org/"):
            self.assertEqual(links.token_for(link), "", link)
        self.assertEqual(len(links), 0)

    def test_an_unknown_expired_or_malformed_token_resolves_to_nothing(self) -> None:
        links = GoLinks(limit=2)
        first = links.token_for("https://example.org/one")
        links.token_for("https://example.org/two")
        links.token_for("https://example.org/three")                           # the oldest one goes
        self.assertEqual(links.resolve(first), "")
        self.assertEqual(links.resolve("g" + "0" * 20), "")                    # well formed, never made
        for bad in ("", "g", "G" + "0" * 20, "g" + "0" * 19, "g" + "0" * 21, "g" + "z" * 20, None, 5, ["g" + "0" * 20]):
            self.assertEqual(links.resolve(bad), "", repr(bad))

    def test_a_link_in_the_table_is_checked_again_when_it_is_asked_for(self) -> None:
        links = GoLinks()
        token = links.token_for(SURVEY)
        links._links[token] = "http://example.org/downgraded"                  # noqa: SLF001 - a table that was tampered with
        self.assertEqual(links.resolve(token), "")

    def test_open_with_opens_only_a_public_https_link(self) -> None:
        opened: list[str] = []

        def opener(link: str) -> bool:
            opened.append(link)
            return True

        self.assertTrue(go_links.open_with(SURVEY, opener))
        for link in ("http://example.org/", "file:///x", "", "https://localhost/"):
            self.assertFalse(go_links.open_with(link, opener))
        self.assertEqual(opened, [SURVEY])


class SourceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.links = GoLinks()

    def link_of(self, target: go_links.Target) -> str:
        return self.links.resolve(target.token)

    def test_a_card_opens_its_own_link_and_says_where_it_came_from(self) -> None:
        target = TodoGo(self.links).card(card(link=SURVEY))
        self.assertEqual(self.link_of(target), SURVEY)
        self.assertEqual(target.summary, "From the briefing")

    def test_a_card_with_no_link_and_no_briefing_item_has_no_go(self) -> None:
        target = TodoGo(self.links).card(card())
        self.assertEqual((target.token, target.summary), ("", "From the briefing"))

    def test_a_card_takes_the_why_and_the_link_of_the_briefing_item_of_exactly_its_title(self) -> None:
        briefing = [item("Fill the Fabrikam survey", "Closes tonight, link in the Fabrikam mail.", MAIL)]
        target = TodoGo(self.links, briefing).card(card())
        self.assertEqual(self.link_of(target), MAIL)
        self.assertEqual(target.summary, "Closes tonight, link in the Fabrikam mail.")
        own = TodoGo(self.links, briefing).card(card(link=SURVEY))               # its own link comes first
        self.assertEqual(self.link_of(own), SURVEY)

    def test_a_generic_title_never_takes_an_unrelated_items_link_or_why(self) -> None:
        other = item("Reply to email", "An unrelated mail.", MAIL)
        also = item("Submit assignment", "Another one.", MAIL, key="k2")
        go = TodoGo(self.links, [other, also])
        for title in ("Reply to email", "Submit assignment", "Complete the form", "Apply", "Meeting"):
            self.assertFalse(go_links.matchable(title), title)
        self.assertEqual(go.card(card("Reply to email", link="")).token, "")                    # no borrowed link
        self.assertEqual(go.card(card("Reply to email", link="")).summary, "From the briefing")  # no borrowed why
        self.assertEqual(go.deadline(Deadline("Submit assignment", date(2026, 11, 19), "Canvas")).token, "")
        self.assertEqual(go.card_link(card("Submit assignment", link="")), "")

    def test_a_title_with_three_words_and_one_of_its_own_still_matches(self) -> None:
        go = TodoGo(self.links, [item("Reply to Contoso recruiter", "Asked for times.", MAIL)])
        for title in ("Reply to Contoso recruiter", "reply to contoso recruiter!", "DUE: Reply to Contoso recruiter"):
            self.assertTrue(go_links.matchable(title), title)
        target = go.card(card("Reply to Contoso recruiter", link=""))
        self.assertEqual((self.links.resolve(target.token), target.summary), (MAIL, "Asked for times."))
        self.assertFalse(go_links.matchable("Contoso recruiter"))                               # two words only

    def test_a_title_that_is_only_close_is_not_a_match(self) -> None:
        briefing = [item("Fabrikam survey", "Not the same task.", MAIL), item("Fill the Fabrikam survey today", "No.", MAIL)]
        target = TodoGo(self.links, briefing).card(card())
        self.assertEqual((target.token, target.summary), ("", "From the briefing"))

    def test_a_lead_word_and_case_do_not_stop_a_match(self) -> None:
        briefing = [item("FILL the Fabrikam survey!", "A match.", MAIL)]
        self.assertEqual(self.link_of(TodoGo(self.links, briefing).deadline(Deadline("DUE: Fill the Fabrikam survey",
                                                                                     date(2026, 11, 19)))), MAIL)

    def test_a_shared_card_is_never_a_match(self) -> None:
        group = RundownItem(key="today:due", title="Fill the Fabrikam survey", why="x", link=MAIL)
        self.assertTrue(group.is_group)
        self.assertEqual(TodoGo(self.links, [group]).card(card()).token, "")

    def test_a_briefing_link_that_is_not_https_is_dropped(self) -> None:
        briefing = [item("Fill the Fabrikam survey", "Words only.", "http://forms.example.org/x")]
        target = TodoGo(self.links, briefing).card(card())
        self.assertEqual((target.token, target.summary), ("", "Words only."))

    def test_a_calendar_deadline_opens_its_event_page(self) -> None:
        due = Deadline("Final exam", datetime(2026, 11, 19, 9, 0), "Calendar", agenda.ORIGIN_CALENDAR, link=EVENT)
        target = TodoGo(self.links).deadline(due)
        self.assertEqual(self.link_of(target), EVENT)
        self.assertEqual(target.summary, "On your calendar")

    def test_a_page_deadline_with_no_briefing_item_has_no_go(self) -> None:
        target = TodoGo(self.links).deadline(Deadline("Essay draft", date(2026, 11, 19), "Canvas"))
        self.assertEqual((target.token, target.summary), ("", "From the briefing"))

    def test_an_unsafe_event_link_is_dropped(self) -> None:
        due = Deadline("Final exam", date(2026, 11, 19), "Calendar", agenda.ORIGIN_CALENDAR, link="http://example.org/e")
        self.assertEqual(TodoGo(self.links).deadline(due).token, "")

    def test_events_made_into_deadlines_keep_their_page(self) -> None:
        from briefing_reader.gcal import CalendarEvent

        event = CalendarEvent("Final exam", all_day_start=date(2026, 11, 19), all_day_end=date(2026, 11, 19), link=EVENT)
        found = agenda.deadlines_from_events([event], NOW)
        self.assertEqual([(d.title, d.link) for d in found], [("Final exam", EVENT)])
        self.assertEqual(found[0], Deadline("Final exam", date(2026, 11, 19), "Calendar", agenda.ORIGIN_CALENDAR))

    def test_a_notion_row_opens_its_page_and_never_a_briefing_link(self) -> None:
        briefing = [item("Tailspin online assessment", "Assessment link is in the Tailspin mail.", MAIL)]
        target = TodoGo(self.links, briefing).notion(notion_row())
        self.assertEqual(self.link_of(target), f"https://www.notion.so/{PAGE}")
        self.assertEqual(target.summary, "Assessment link is in the Tailspin mail.")      # the why, not the link
        plain = TodoGo(self.links).notion(notion_row())
        self.assertEqual(plain.summary, "Homework to-do in your Notion list")
        self.assertEqual(TodoGo(self.links).notion(notion_row(kind="")).summary, "To-do in your Notion list")

    def test_a_notion_row_with_a_bad_page_id_has_no_go(self) -> None:
        for page_id in ("", "short", PAGE.upper(), PAGE + "0", "g" * 32):
            self.assertEqual(TodoGo(self.links).notion(notion_row(page_id=page_id)).token, "", page_id)

    def test_a_followups_thread_opens_in_gmail_as_the_account(self) -> None:
        link = go_links.followup_link("me@example.edu", "18c0ffee12345678")
        self.assertEqual(link, "https://mail.google.com/mail/?authuser=me@example.edu#all/18c0ffee12345678")
        self.assertTrue(go_links.public_https(link))
        self.assertTrue(self.links.token_for(link))
        self.assertEqual(go_links.followup_link("", "18c0ffee12345678"),
                         "https://mail.google.com/mail/#all/18c0ffee12345678")
        self.assertEqual(go_links.followup_link("me@example.edu", "not a thread!"), "")

    def test_todo_go_reads_the_briefing_items_the_host_shows_and_survives_one_that_fails(self) -> None:
        made = SimpleNamespace(items=(item("Fill the Fabrikam survey", "From the mail.", MAIL),))
        host = SimpleNamespace(_briefing=object(), rundown=SimpleNamespace(current=lambda briefing: made))
        self.assertEqual(go_links.todo_go(host, self.links).card(card()).summary, "From the mail.")

        def broken(_briefing: object) -> object:
            raise RuntimeError("boom")

        host.rundown = SimpleNamespace(current=broken)
        self.assertEqual(go_links.todo_go(host, self.links).card(card()).summary, "From the briefing")
        self.assertEqual(go_links.todo_go(SimpleNamespace(), self.links).card(card()).summary, "From the briefing")


class StoreTests(unittest.TestCase):
    PAGE_B = "fedcba9876543210fedcba9876543210"

    def setUp(self) -> None:
        self.dir = TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / go_links.LINKS_FILE

    def test_a_link_survives_a_reload_and_the_file_is_ascii_with_lf_and_no_part_files_are_left(self) -> None:
        store = go_links.NotionLinkStore(self.dir.name)
        self.assertEqual(store.get(PAGE), "")
        self.assertTrue(store.remember(PAGE, MAIL))
        self.assertEqual(go_links.NotionLinkStore(self.dir.name).get(PAGE), MAIL)
        raw = self.path.read_bytes()
        raw.decode("ascii")
        self.assertNotIn(b"\r", raw)
        self.assertEqual(json.loads(raw)["version"], go_links.LINKS_VERSION)
        self.assertEqual([p.name for p in Path(self.dir.name).iterdir()], [go_links.LINKS_FILE])

    def test_a_missing_or_broken_file_is_an_empty_store(self) -> None:
        self.assertEqual(len(go_links.NotionLinkStore(self.dir.name)), 0)
        for text in ("", "not json", "[]", "null", '{"version": 2, "links": {}}', '{"version": 1}', '{"version": 1, "links": 5}',
                     '\ufeff{"broken": '):
            self.path.write_text(text, encoding="utf-8")
            self.assertEqual(len(go_links.NotionLinkStore(self.dir.name)), 0, text)
        self.path.write_bytes(b"\xff\xfe\x00bad")
        self.assertEqual(len(go_links.NotionLinkStore(self.dir.name)), 0)
        self.assertTrue(go_links.NotionLinkStore(self.dir.name).remember(PAGE, MAIL))      # and it can be written over

    def test_an_entry_that_is_not_usable_is_skipped_and_the_rest_kept(self) -> None:
        self.path.write_text(json.dumps({"version": 1, "links": {
            PAGE: {"link": MAIL}, "short": {"link": MAIL}, self.PAGE_B: {"link": "http://example.org/x"},
            "f" * 32: "not a table", "e" * 32: {"link": 5}}}), encoding="utf-8")
        store = go_links.NotionLinkStore(self.dir.name)
        self.assertEqual(len(store), 1)
        self.assertEqual((store.get(PAGE), store.get(self.PAGE_B)), (MAIL, ""))

    def test_only_a_public_https_link_for_a_real_page_id_is_kept(self) -> None:
        store = go_links.NotionLinkStore(self.dir.name)
        for page_id, link in ((PAGE, "http://example.org/x"), (PAGE, "javascript:alert(1)"), (PAGE, ""), (PAGE, None),
                              ("short", MAIL), (PAGE.upper(), MAIL), (None, MAIL), (7, MAIL)):
            self.assertFalse(store.remember(page_id, link), (page_id, link))
        self.assertEqual(len(store), 0)
        self.assertFalse(self.path.exists())                                                 # nothing refused is written

    def test_the_oldest_go_past_the_cap_and_a_newer_link_replaces_an_older_one(self) -> None:
        with mock.patch.object(go_links, "MAX_KEPT", 2):
            store = go_links.NotionLinkStore(self.dir.name)
            for number in range(3):
                store.remember(f"{number:032x}", f"https://example.org/{number}")
            self.assertEqual(len(store), 2)
            self.assertEqual(store.get(f"{0:032x}"), "")
            store.remember(f"{1:032x}", "https://example.org/new")
            self.assertEqual(store.get(f"{1:032x}"), "https://example.org/new")

    def test_a_save_that_fails_keeps_the_link_for_this_run_and_raises_nothing(self) -> None:
        store = go_links.NotionLinkStore(self.dir.name)
        with mock.patch("briefing_reader.go_links.atomic.replace", side_effect=OSError("disk full")):
            self.assertTrue(store.remember(PAGE, MAIL))
        self.assertEqual(store.get(PAGE), MAIL)
        self.assertEqual([p.name for p in Path(self.dir.name).iterdir()], [])                # the part file is cleaned up


class NotionRowTests(unittest.TestCase):
    """What a Notion row's Go opens: the kept link, a Career row's mail search, else the Notion page."""

    def setUp(self) -> None:
        self.links = GoLinks()
        self.dir = TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.kept = go_links.NotionLinkStore(self.dir.name)

    def go(self, row: NotionTodo, briefing=()) -> tuple[str, str]:
        target = TodoGo(self.links, briefing, self.kept).notion(row)
        return self.links.resolve(target.token), target.summary

    def test_a_kept_link_wins_even_for_a_career_row(self) -> None:
        self.kept.remember(PAGE, SURVEY)
        link, summary = self.go(notion_row("Northwind assessment", kind="Career"))
        self.assertEqual(link, SURVEY)
        self.assertEqual(summary, "Career to-do in your Notion list")

    def test_a_career_row_with_no_kept_link_opens_a_search_of_the_mail_for_its_words(self) -> None:
        row = notion_row("Northwind, complete the Applicant Nationality Questionnaire in Workday", kind="Career")
        link, summary = self.go(row)
        self.assertEqual(link, "https://mail.google.com/mail/u/0/#search/Northwind%20Applicant%20Nationality"
                               "%20Questionnaire%20Workday")
        self.assertEqual(summary, "Opens your mail about Northwind Applicant Nationality")

    def test_the_type_is_read_without_case_and_other_kinds_keep_the_notion_page(self) -> None:
        self.assertTrue(self.go(notion_row("Fabrikam assessment", kind="CAREER"))[0].startswith("https://mail.google.com/"))
        for kind in ("Homework", "", "Careers"):
            link, _summary = self.go(notion_row("Fabrikam assessment", kind=kind))
            self.assertEqual(link, f"https://www.notion.so/{PAGE}", kind)

    def test_a_career_title_with_no_distinctive_words_keeps_the_notion_page(self) -> None:
        link, summary = self.go(notion_row("Apply today", kind="Career"))
        self.assertEqual((link, summary), (f"https://www.notion.so/{PAGE}", "Career to-do in your Notion list"))

    def test_a_career_search_opens_the_mail_account_the_table_is_given(self) -> None:
        # (todo_go gives none, so the app's rows search the first Google account of the browser: the accepted default)
        target = TodoGo(self.links, (), self.kept, mail_user="2").notion(notion_row("Fabrikam assessment", kind="Career"))
        self.assertTrue(self.links.resolve(target.token).startswith("https://mail.google.com/mail/u/2/#search/"))

    def test_search_words_drop_kind_words_keep_the_org_and_nouns_and_stop_at_six(self) -> None:
        cases = {
            "Complete the Fabrikam online assessment": ["Fabrikam", "online", "assessment"],
            "DUE: Submit Contoso application form": ["Contoso"],
            "Northwind - Workday profile, due Friday": ["Northwind", "Workday", "profile"],
            "Fabrikam Fabrikam interview prep": ["Fabrikam", "interview", "prep"],
            "one two three four five six seven eight": ["one", "two", "three", "four", "five", "six"],
            "Reply to O'Brien & Sons re: offer letter": ["O'Brien", "Sons", "re", "offer", "letter"],
            "Apply": [], "": [], None: [], "the of and": [],
        }
        for title, expected in cases.items():
            self.assertEqual(go_links.search_words(title), expected, title)

    def test_a_search_link_has_only_encoded_words_and_a_bad_account_falls_back_to_the_first(self) -> None:
        link = go_links.mail_search_link(["A&B", "x#y", "p/q"], user="1")
        self.assertEqual(link, "https://mail.google.com/mail/u/1/#search/A%26B%20x%23y%20p%2Fq")
        self.assertTrue(go_links.mail_search_link(["x"], user="../..").startswith("https://mail.google.com/mail/u/0/"))
        self.assertEqual(go_links.mail_search_link([]), "")

    def test_nothing_here_touches_notion(self) -> None:
        import inspect

        source = inspect.getsource(go_links)
        for word in ("create_page", "archive_page", "NotionClient", "requests", "urlopen", "PATCH"):
            self.assertNotIn(word, source)


class FrameTests(unittest.TestCase):
    def setUp(self) -> None:
        self.links = GoLinks()

    def build(self, **kwargs) -> list[dict]:
        go = kwargs.pop("go", TodoGo(self.links))
        return rows_of(frames.from_todos(kwargs.pop("todos", []), kwargs.pop("deadlines", []), frame_id="t1", now=NOW,
                                         go=go, **kwargs))

    def test_every_source_gets_a_summary_and_the_ones_with_a_link_a_token(self) -> None:
        exam = Deadline("Final exam", datetime(2026, 11, 18, 9, 0), "Calendar", agenda.ORIGIN_CALENDAR, link=EVENT)
        essay = Deadline("Essay draft", date(2026, 11, 19), "Canvas")
        rows = self.build(todos=[card(link=SURVEY)], deadlines=[exam, essay], notion=[notion_row()])
        by_text = {row["text"]: row for row in rows}
        self.assertEqual(len(rows), 4)
        self.assertEqual(self.links.resolve(by_text["Fill the Fabrikam survey"]["go"]), SURVEY)
        self.assertEqual(self.links.resolve(by_text["Final exam"]["go"]), EVENT)
        self.assertEqual(self.links.resolve(by_text["Tailspin online assessment"]["go"]), f"https://www.notion.so/{PAGE}")
        self.assertNotIn("go", by_text["Essay draft"])                                   # no link: no Go
        for row in rows:
            self.assertTrue(row["summary"], row)
            self.assertLessEqual(protocol.units(row["summary"]), protocol.SUMMARY_CAP)
        self.assertEqual(by_text["Essay draft"]["summary"], "From the briefing")

    def test_a_done_row_keeps_its_summary_and_has_no_go(self) -> None:
        exam = Deadline("Final exam", datetime(2026, 11, 18, 9, 0), "Calendar", agenda.ORIGIN_CALENDAR, link=EVENT)
        key = agenda.deadline_key(exam.title, exam.due, NOW)
        row = self.build(deadlines=[exam], done_keys={key})[0]
        self.assertEqual(row["state"], "done")
        self.assertEqual(row["summary"], "On your calendar")
        self.assertNotIn("go", row)

    def test_a_long_summary_is_cut_to_one_line_of_the_cap(self) -> None:
        why = "word " * 60
        go = TodoGo(self.links, [item("Fill the Fabrikam survey", why, MAIL)])
        row = self.build(todos=[card()], go=go)[0]
        self.assertLessEqual(protocol.units(row["summary"]), protocol.SUMMARY_CAP)
        self.assertTrue(row["summary"].endswith("\u2026"))

    def test_without_go_the_rows_are_exactly_what_they_were(self) -> None:
        rows = rows_of(frames.from_todos([card(link=SURVEY)], [Deadline("Final exam", date(2026, 11, 18))],
                                         frame_id="t1", now=NOW, notion=[notion_row()]))
        for row in rows:
            self.assertEqual(set(row), {"text", "meta", "state", "key"} | ({"unsaved"} & set(row)))

    def test_a_go_that_fails_leaves_the_row_as_it_was(self) -> None:
        class Broken:
            def card(self, _action: object) -> object:
                raise RuntimeError("boom")

        rows = self.build(todos=[card(link=SURVEY)], go=Broken())
        self.assertEqual(set(rows[0]), {"text", "meta", "state", "key"})

    def test_every_row_the_builder_makes_passes_the_checker(self) -> None:
        exam = Deadline("Final exam", datetime(2026, 11, 18, 9, 0), "Calendar", agenda.ORIGIN_CALENDAR, link=EVENT)
        built = frames.from_todos([card(link=SURVEY), card("Send the budget notes", due="2026-11-20")], [exam],
                                  frame_id="t1", now=NOW, notion=[notion_row()], statuses={}, go=TodoGo(self.links))
        checked = protocol.check_message(built.frame, set())
        self.assertEqual(json.loads(checked.text)["body"]["rows"], built.frame["body"]["rows"])


class CheckerTests(unittest.TestCase):
    TOKEN = "g" + "0123456789abcdef0123"

    def frame(self, **row) -> dict:
        base = {"text": "Print the poster", "meta": "2D", "state": "open", "key": "a1b2c3d4e5f60718"}
        base.update(row)
        return {"type": "frame", "id": "t1", "kind": "todos", "title": "To-dos", "meta": "", "status": "ok",
                "status_text": "", "status_meta": "", "waits": "", "changed": False, "pinned": False, "closed": False,
                "body": {"rows": [base]}}

    def refused(self, **row) -> bool:
        try:
            protocol.check_message(self.frame(**row), set())
        except protocol.Refused:
            return True
        return False

    def test_the_new_row_fields_are_taken(self) -> None:
        checked = protocol.check_message(self.frame(summary="One line.", go=self.TOKEN), set())
        row = json.loads(checked.text)["body"]["rows"][0]
        self.assertEqual((row["summary"], row["go"]), ("One line.", self.TOKEN))
        self.assertFalse(self.refused(summary="x" * protocol.SUMMARY_CAP))
        self.assertFalse(self.refused(go=self.TOKEN, key=""))                                 # a row with no box can have a Go
        self.assertFalse(self.refused(go=self.TOKEN, state="waits", key=""))

    def test_bad_summaries_and_tokens_are_refused(self) -> None:
        for bad in ({"summary": ""}, {"summary": "x" * (protocol.SUMMARY_CAP + 1)}, {"summary": 7}, {"summary": None},
                    {"summary": "Words", "text": ""}, {"go": ""}, {"go": 7}, {"go": None}, {"go": "https://example.org/"},
                    {"go": self.TOKEN.upper()}, {"go": self.TOKEN + "0"}, {"go": self.TOKEN[:-1]}, {"go": "h" + self.TOKEN[1:]},
                    {"go": self.TOKEN, "state": "done"}, {"go": self.TOKEN, "text": ""}, {"link": "https://example.org/"}):
            self.assertTrue(self.refused(**bad), bad)

    def test_the_go_request_names_a_frame_and_a_token_only(self) -> None:
        known = {"t1"}
        request = protocol.check_request("go_item", json.dumps({"id": "t1", "token": self.TOKEN}), known)
        self.assertEqual((request.kind, request.frame_id, request.token), ("go_item", "t1", self.TOKEN))
        self.assertIn("go_item", protocol.REQUEST_KINDS)
        for payload in ({"id": "t1"}, {"token": self.TOKEN}, {"id": "t9", "token": self.TOKEN}, {"id": 1, "token": self.TOKEN},
                        {"id": "t1", "token": ""}, {"id": "t1", "token": "https://example.org/"},
                        {"id": "t1", "token": self.TOKEN + "0"}, {"id": "t1", "token": 5},
                        {"id": "t1", "token": self.TOKEN, "url": "https://example.org/"},
                        {"id": "t1", "token": self.TOKEN, "key": "x"}, {}, []):
            with self.assertRaises(protocol.Refused, msg=str(payload)):
                protocol.check_request("go_item", json.dumps(payload), known)
        with self.assertRaises(protocol.Refused):
            protocol.check_request("go_item", "not json", known)


class NowGroupTests(unittest.TestCase):
    """The resting "Now" group's to-dos frame gets its Go from the desk's own table of links."""

    def test_the_now_frame_has_the_summary_and_a_go_that_the_desks_table_resolves(self) -> None:
        from briefing_reader import canvas_now

        links = GoLinks()
        due = Deadline("Final exam", datetime(2026, 11, 18, 9, 0), "Calendar", agenda.ORIGIN_CALENDAR, link=EVENT)
        host = SimpleNamespace(_actions=[card(link=SURVEY)], _merged_deadlines=[due], _store=None,
                               rundown=SimpleNamespace(current=lambda _briefing: None))
        here = SimpleNamespace(host=host, desk=SimpleNamespace(go_links=links), _now=lambda: NOW, _hour24=lambda: False)
        build = canvas_now.NowController._todos(here)  # noqa: SLF001
        rows = rows_of(build("now-todos"))
        by_text = {row["text"]: row for row in rows}
        self.assertEqual(links.resolve(by_text["Fill the Fabrikam survey"]["go"]), SURVEY)
        self.assertEqual(links.resolve(by_text["Final exam"]["go"]), EVENT)
        self.assertTrue(all(row["summary"] for row in rows))

    def test_a_desk_with_no_table_makes_the_frame_as_before(self) -> None:
        from briefing_reader import canvas_now

        host = SimpleNamespace(_actions=[card(link=SURVEY)], _merged_deadlines=[], _store=None)
        here = SimpleNamespace(host=host, _now=lambda: NOW, _hour24=lambda: False)
        rows = rows_of(canvas_now.NowController._todos(here)("now-todos"))  # noqa: SLF001
        self.assertEqual(set(rows[0]), {"text", "meta", "state", "key"})


class DeskTests(unittest.TestCase):
    """desk_ui's own check before a link is opened: the frame is a to-do frame the app sent and one of its rows carries the
    token, and the app's own table still has the link."""

    def setUp(self) -> None:
        self.opened: list[str] = []
        self.answer = True
        self.links = GoLinks()
        built = frames.from_todos([card(link=SURVEY), card("Send the budget notes", due="2026-11-20")], [], frame_id="f1",
                                  now=NOW, statuses={}, go=TodoGo(self.links))
        self.rows = built.frame["body"]["rows"]
        messages = {"f1": built.frame, "f2": {"kind": "text", "body": {"text": "x"}}}
        self.desk = SimpleNamespace(feed=SimpleNamespace(frame_message=messages.get), counts=Counter(),
                                    go_links=self.links, host=SimpleNamespace(rundown=SimpleNamespace(open_link=self.open)))

    def open(self, link: str) -> bool:
        self.opened.append(link)
        return self.answer

    def press(self, frame_id: str, token: str) -> None:
        desk_ui.DeskController._on_go_item(self.desk, frame_id, token)  # noqa: SLF001

    def token(self) -> str:
        return next(row["go"] for row in self.rows if "go" in row)

    def test_a_row_with_a_target_opens_its_link(self) -> None:
        self.press("f1", self.token())
        self.assertEqual(self.opened, [SURVEY])
        self.assertEqual(self.desk.counts["go_item:opened"], 1)

    def test_a_row_with_no_target_shows_no_go(self) -> None:
        self.assertEqual([("go" in row) for row in self.rows], [True, False])

    def test_unknown_expired_or_foreign_tokens_open_nothing(self) -> None:
        token = self.token()
        self.press("f1", "g" + "0" * 20)                                    # well formed, never made
        self.press("f2", token)                                             # a frame that is not a to-do frame
        self.press("f9", token)                                             # a frame the app never sent
        self.press("f1", "")
        self.press("f1", "https://example.org/")
        self.links._links.clear()                                           # noqa: SLF001 - the table forgot it
        self.press("f1", token)
        self.assertEqual(self.opened, [])
        self.assertEqual(self.desk.counts["go_item:none"], 6)

    def test_a_token_the_frame_does_not_carry_opens_nothing_even_when_the_table_has_it(self) -> None:
        other = self.links.token_for("https://example.org/another-task")
        self.press("f1", other)
        self.assertEqual(self.opened, [])

    def test_the_path_that_refuses_a_link_is_counted_and_nothing_else_happens(self) -> None:
        self.answer = False
        self.press("f1", self.token())
        self.assertEqual((self.desk.counts["go_item:refused"], self.desk.counts["go_item:opened"]), (1, 0))

    def test_a_host_with_no_browser_path_opens_nothing(self) -> None:
        self.desk.host = SimpleNamespace()
        self.press("f1", self.token())
        self.assertEqual(self.opened, [])


if __name__ == "__main__":
    unittest.main()
