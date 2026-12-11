"""The "Next up" plan, part 2: the Now group's to-dos frame is NEXT UP, one ranked list - the to-do cards, deadlines, Notion
to-dos and the briefing's top items, each task once. Pure (no Qt window): board.frames.from_todos, the rundown's own
NextUpItem list, canvas_now's frame and the checker. Every name is made up."""

from __future__ import annotations

import json
import unittest
from dataclasses import replace
from datetime import date, datetime
from types import SimpleNamespace

from briefing_reader import actions, agenda, canvas_now, go_links
from briefing_reader.agenda import Deadline
from briefing_reader.board import feed, frames, protocol
from briefing_reader.board.frames import NextUpItem
from briefing_reader.go_links import GoLinks, TodoGo
from briefing_reader.rundown import RundownItem
from briefing_reader.todo_notion import NotionTodo

NOW = datetime(2026, 11, 17, 10, 0)
PAGE = "0123456789abcdef0123456789abcdef"
PAGE2 = "fedcba9876543210fedcba9876543210"
MAIL = "https://mail.google.com/mail/u/0/#all/abc123"
EVENT = "https://www.google.com/calendar/event?eid=abc123"
SURVEY = "https://forms.example.com/abc123/viewform"
TOKEN = "0123abcd"


def notion_row(title: str = "Tailspin online assessment", due: date | None = date(2026, 11, 20), page_id: str = PAGE,
               kind: str = "Homework", done: bool = False) -> NotionTodo:
    return NotionTodo(page_id, title, "Done" if done else "Not started", due, "", kind=kind)


def card(title: str, due: str = "2026-11-19") -> actions.ProposedAction:
    when = f" | due={due}" if due else ""
    return actions.parse_action_line(f"Todo: title={title}{when} | block= | acct= | link=")


def up(title: str, *, why: str = "", when: str = "", link: str = "", acts: tuple[str, ...] = (), token: str = "",
       key: str = "", action_id: str = "", due: date | None = None, **flags) -> NextUpItem:
    return NextUpItem(title=title, key=key or title.casefold(), why=why, when=when, link=link, acts=acts, token=token,
                      action_id=action_id, due=due, **flags)


def open_status(*cards: actions.ProposedAction) -> dict[str, str]:
    """The cards as ones whose block was added: open to-dos with a tick (a card that waits has none)."""
    return {item.id: actions.STATUS_CREATED for item in cards}


def rows_of(built: frames.Built) -> list[dict]:
    return built.frame["body"]["rows"]


class MergeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.links = GoLinks()
        self.go = TodoGo(self.links)

    def build(self, **kwargs) -> frames.Built:
        return frames.from_todos(kwargs.pop("todos", []), kwargs.pop("deadlines", []), frame_id="n1", now=NOW, go=self.go,
                                 next_up=True, **kwargs)

    def test_the_frame_is_called_next_up(self) -> None:
        built = self.build(notion=[notion_row()])
        self.assertEqual(built.frame["title"], "NEXT UP")
        protocol.check_message(built.frame, set())

    def test_a_task_in_notion_and_in_the_briefing_shows_once_with_the_tick_the_why_and_the_items_buttons(self) -> None:
        item = up("DUE: Tailspin online assessment!", why="The link closes Friday.", when="Fri", link=MAIL,
                  acts=("review", "done", "not_important"), token=TOKEN)
        rows = rows_of(self.build(notion=[notion_row()], briefing=[item]))
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["text"], "Tailspin online assessment")
        self.assertEqual(row["key"], "nt-" + PAGE)                           # the Notion row's own tick stays
        self.assertEqual(row["summary"], "The link closes Friday.")          # the briefing's why
        self.assertEqual(row["state"], "open")
        self.assertEqual(self.links.resolve(row["go"]), f"https://www.notion.so/{PAGE}")     # part 1's Go is kept
        self.assertEqual((row["acts"], row["act_token"]), (["review", "not_important"], TOKEN))   # Done is the row's tick
        self.assertEqual(row["meta"], agenda.due_label(date(2026, 11, 20), NOW)[0])          # the row's own due words

    def test_a_card_is_merged_by_its_title_or_by_the_card_the_item_acts_on(self) -> None:
        mine = card("Fill the Fabrikam survey")
        by_title = up("fill the fabrikam survey", why="Survey link in the mail.", acts=("done",), token=TOKEN)
        by_id = up("Something worded quite differently", why="Same card.", acts=("review",), token=TOKEN,
                   action_id=mine.id)
        for item in (by_title, by_id):
            rows = rows_of(self.build(todos=[mine], statuses=open_status(mine), briefing=[item]))
            self.assertEqual(len(rows), 1, item)
            self.assertEqual(rows[0]["summary"], item.why)
            self.assertEqual(rows[0]["key"], mine.id)

    def test_a_deadline_is_merged_and_a_title_that_is_only_close_is_not(self) -> None:
        deadline = Deadline("Chemistry final exam", datetime(2026, 11, 18, 9, 0), "Calendar", agenda.ORIGIN_CALENDAR, link=EVENT)
        rows = rows_of(self.build(deadlines=[deadline], briefing=[up("Chemistry final exam", why="Room 4.", acts=("open",),
                                                                     token=TOKEN, link=MAIL)]))
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.links.resolve(rows[0]["go"]), EVENT)                      # its own Go, not the item's
        self.assertNotIn("acts", rows[0])                                               # Open is left to Go
        rows = rows_of(self.build(deadlines=[deadline], briefing=[up("Chemistry final exam review session", why="x")]))
        self.assertEqual(len(rows), 2)

    def test_a_briefing_item_with_no_row_is_a_row_of_its_own_with_its_go_and_buttons_and_no_tick(self) -> None:
        item = up("Reply to the Contoso recruiter", why="Asked for times.", when="Today", link=MAIL,
                  acts=("send", "edit", "done", "not_important"), token=TOKEN)
        row = rows_of(self.build(briefing=[item]))[0]
        self.assertEqual((row["text"], row["meta"], row["state"], row["key"]), ("Reply to the Contoso recruiter", "Today",
                                                                               "open", ""))
        self.assertEqual(row["summary"], "Asked for times.")
        self.assertEqual(self.links.resolve(row["go"]), MAIL)
        self.assertEqual((row["acts"], row["act_token"]), (["send", "edit", "done", "not_important"], TOKEN))

    def test_a_generic_title_is_never_merged_by_its_words_but_the_card_it_acts_on_is(self) -> None:
        mine = card("Submit assignment")
        item = up("Submit assignment", why="From another class.", acts=("review",), token=TOKEN)
        rows = rows_of(self.build(todos=[mine], statuses=open_status(mine), briefing=[item]))
        self.assertEqual(len(rows), 2)                                                   # two rows: no borrowed words
        self.assertEqual(sum(1 for row in rows if row.get("summary") == "From another class."), 1)
        self.assertEqual([row["key"] for row in rows].count(mine.id), 1)
        self.assertNotIn("acts", next(row for row in rows if row["key"] == mine.id))
        rows = rows_of(self.build(todos=[mine], statuses=open_status(mine), briefing=[replace(item, action_id=mine.id)]))
        self.assertEqual(len(rows), 1)                                                   # its own id is not a words match

    def test_a_short_title_merges_only_when_both_are_due_the_same_day(self) -> None:
        tomorrow = date(2026, 11, 18)
        row = notion_row("Final exam", due=tomorrow)
        same = up("Final exam", why="Room 4.", due=tomorrow, acts=("review",), token=TOKEN)
        rows = rows_of(self.build(notion=[row], briefing=[same]))
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["key"], rows[0]["summary"]), ("nt-" + PAGE, "Room 4."))
        for other in (up("Final exam", why="x", due=date(2026, 11, 19)), up("Final exam", why="x"),
                      up("Final exam", why="x", due=tomorrow, action_id="")):
            rows = rows_of(self.build(notion=[notion_row("Final exam", due=date(2026, 11, 20))], briefing=[other]))
            self.assertEqual(len(rows), 2, other)
        undated = rows_of(self.build(notion=[notion_row("Final exam", due=None)], briefing=[same]))
        self.assertEqual(len(undated), 2)                                    # a row with no day is never the same day

    def test_one_row_has_one_way_to_mark_it_done(self) -> None:
        acts = ("send", "edit", "done", "not_important")
        mine = card("Fill the Fabrikam survey")
        deadline = Deadline("Chemistry paper outline", date(2026, 11, 19), "Canvas")
        briefing = [up("Fill the Fabrikam survey", acts=acts, token="00000001"),
                    up("Chemistry paper outline", acts=acts, token="00000002"),
                    up("Tailspin online assessment", acts=acts, token="00000003"),
                    up("Pay the Tailspin club dues", acts=acts, token="00000004")]
        for statuses, name in ((open_status(mine), "a card with a tick"), ({}, "a card that waits")):
            rows = {row["text"]: row for row in rows_of(self.build(todos=[mine], statuses=statuses, deadlines=[deadline],
                                                                   notion=[notion_row()], briefing=briefing))}
            for text, row in rows.items():
                self.assertEqual(bool(row["key"]) and "done" in row.get("acts", []), False, (name, text))   # a tick: no Done
            self.assertIn("done", rows["Pay the Tailspin club dues"]["acts"])                        # no tick: Done stays
            if not statuses:
                self.assertEqual(rows["Fill the Fabrikam survey"]["state"], "waits")
                self.assertIn("done", rows["Fill the Fabrikam survey"]["acts"])                     # (it has no tick either)

    def test_an_item_that_has_no_why_or_link_still_makes_a_row(self) -> None:
        row = rows_of(self.build(briefing=[up("Pay the Tailspin club dues")]))[0]
        self.assertEqual(row["summary"], "From the briefing")
        self.assertNotIn("go", row)
        self.assertNotIn("acts", row)

    def test_a_done_row_takes_the_why_but_no_buttons_and_no_go(self) -> None:
        item = up("Tailspin online assessment", why="Closes Friday.", acts=("review", "done"), token=TOKEN, link=MAIL)
        row = rows_of(self.build(notion=[notion_row(done=True)], briefing=[item]))[0]
        self.assertEqual((row["state"], row["summary"]), ("done", "Closes Friday."))
        self.assertNotIn("acts", row)
        self.assertNotIn("go", row)

    def test_an_item_is_one_row_even_when_two_rows_have_its_words(self) -> None:
        rows = rows_of(self.build(notion=[notion_row("Read chapter 3", due=date(2026, 11, 20)),
                                          notion_row("Read chapter 3", due=date(2026, 11, 22), page_id=PAGE2)],
                                  briefing=[up("Read chapter 3", why="Quiz Monday.", acts=("review",), token=TOKEN)]))
        self.assertEqual(len(rows), 2)
        self.assertEqual(sum(1 for row in rows if row.get("acts")), 1)           # the first row is the item; no second one
        self.assertEqual(sum(1 for row in rows if row.get("summary") == "Quiz Monday."), 1)

    def test_empty_sources_make_the_empty_frame_and_a_note_alone_keeps_the_frame(self) -> None:
        built = self.build()
        self.assertEqual((built.frame["status"], built.frame["title"]), ("empty", "NEXT UP"))
        self.assertEqual(rows_of(self.build(note="share")), [])
        only = self.build(briefing=[up("Only the briefing has it")])
        self.assertEqual(only.frame["status"], "ok")

    def test_no_briefing_means_the_rows_are_exactly_what_they_were(self) -> None:
        deadline = Deadline("Chemistry final exam", datetime(2026, 11, 18, 9, 0), "Calendar", agenda.ORIGIN_CALENDAR, link=EVENT)
        kwargs = dict(todos=[card("Fill the Fabrikam survey")], deadlines=[deadline], notion=[notion_row()])
        plain = frames.from_todos(kwargs["todos"], kwargs["deadlines"], frame_id="n1", now=NOW, notion=kwargs["notion"])
        merged = self.build(**kwargs, briefing=[])
        self.assertEqual([row["text"] for row in rows_of(plain)], [row["text"] for row in rows_of(merged)])
        self.assertEqual(plain.frame["title"], frames.TODOS_TITLE)          # the Ask answer's frame keeps its name

    def test_every_row_passes_the_checker_and_a_press_cannot_carry_more_than_a_token(self) -> None:
        items = [up("Reply to Contoso", why="x" * 300, when="Today", link=MAIL, acts=("send", "edit", "done", "not_important",
                                                                                 "yes", "plan_tomorrow"), token=TOKEN),
                 up("Pay the dues", acts=("done",), token="nothex!!")]
        built = self.build(notion=[notion_row()], briefing=items)
        clean = json.loads(protocol.check_message(built.frame, set()).text)
        rows = clean["body"]["rows"]
        self.assertTrue(all(len(row.get("acts", [])) <= protocol.BRIEFING_ROW_ACTS_CAP for row in rows))
        self.assertNotIn("act_token", rows[-1] if rows[-1]["text"] == "Pay the dues" else {})
        for row in rows:
            self.assertEqual("acts" in row, "act_token" in row)


class OrderTests(unittest.TestCase):
    """NOW is Tue 17 Nov 10:00: an exam within 24 h, then overdue / due today (the briefing's items first), then career in the
    next 2 days, then the rest by day, then the undated, done last."""

    def setUp(self) -> None:
        self.go = TodoGo(GoLinks())

    def titles(self, **kwargs) -> list[str]:
        built = frames.from_todos(kwargs.pop("todos", []), kwargs.pop("deadlines", []), frame_id="n1", now=NOW, go=self.go,
                                  next_up=True, **kwargs)
        return [row["text"] for row in rows_of(built)]

    def test_the_full_order(self) -> None:
        exam = Deadline("Chemistry final exam", datetime(2026, 11, 18, 9, 0), "Calendar", agenda.ORIGIN_CALENDAR)
        today = Deadline("Essay draft", datetime(2026, 11, 17, 15, 0), "Canvas")
        earlier = Deadline("Lab sheet", datetime(2026, 11, 17, 11, 0), "Canvas")
        later = Deadline("Later essay", date(2026, 11, 25), "Canvas")
        career = notion_row("Contoso application checklist", due=date(2026, 11, 19), kind="Career")
        briefing = [up("Contoso demo prep", due=date(2026, 11, 20), career=True),
                    up("Pay the dues", due=date(2026, 11, 17)),
                    up("Read the newsletter")]
        self.assertEqual(self.titles(deadlines=[later, today, earlier, exam], notion=[career], briefing=briefing),
                         ["Chemistry final exam",                                   # an exam within a day
                          "Pay the dues",                                           # due today: the briefing's first ...
                          "Lab sheet", "Essay draft",                               # ... then the rest by time
                          "Contoso application checklist",                          # career in the next 2 days
                          "Contoso demo prep", "Later essay",                       # the rest by day
                          "Read the newsletter"])                                   # undated

    def test_a_row_due_today_is_above_a_briefing_item_due_friday(self) -> None:
        mine = card("Fill the Harbor Lights survey", "2026-11-17")
        order = self.titles(todos=[mine], statuses=open_status(mine),
                            briefing=[up("Prepare the Contoso demo", due=date(2026, 11, 20), when="Fri")])
        self.assertEqual(order, ["Fill the Harbor Lights survey", "Prepare the Contoso demo"])

    def test_overdue_comes_with_due_today_and_the_briefings_order_decides_among_its_items(self) -> None:
        old = Deadline("Old report", date(2026, 11, 12), "Canvas")
        briefing = [up("Second in rank", due=date(2026, 11, 17)), up("Overdue thing here", overdue=True, when="Overdue 2d"),
                    up("Third after that", due=date(2026, 11, 17))]
        self.assertEqual(self.titles(deadlines=[old], briefing=briefing),
                         ["Second in rank", "Overdue thing here", "Third after that", "Old report"])

    def test_on_the_same_day_the_briefings_items_keep_their_order_and_come_first(self) -> None:
        early = Deadline("Early thing", datetime(2026, 11, 20, 8, 0), "Canvas")
        briefing = [up("Brief two", due=date(2026, 11, 20)), up("Brief one", due=date(2026, 11, 20)),
                    up("Brief earlier day", due=date(2026, 11, 19))]
        self.assertEqual(self.titles(deadlines=[early], briefing=briefing),
                         ["Brief earlier day", "Brief two", "Brief one", "Early thing"])

    def test_an_exam_the_rundown_names_is_first_and_a_study_session_is_not_an_exam(self) -> None:
        study = Deadline("Final exam review session", datetime(2026, 11, 18, 8, 0), "Calendar")
        far = Deadline("Chemistry final exam", datetime(2026, 11, 20, 8, 0), "Calendar")
        today = Deadline("Essay draft", date(2026, 11, 17), "Canvas")
        self.assertEqual(self.titles(deadlines=[today, study, far]), ["Essay draft", "Final exam review session",
                                                                      "Chemistry final exam"])
        self.assertEqual(self.titles(deadlines=[today], briefing=[up("Math midterm paper", due=date(2026, 11, 18), exam=True)]),
                         ["Math midterm paper", "Essay draft"])

    def test_the_notion_lists_today_first_order_still_decides_the_rest(self) -> None:
        rows = [notion_row("Later", due=date(2026, 11, 25), page_id=PAGE), notion_row("Today", due=date(2026, 11, 17), page_id=PAGE2),
                notion_row("Overdue", due=date(2026, 11, 14), page_id="bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"),
                notion_row("Undated", due=None, page_id="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")]
        self.assertEqual(self.titles(notion=rows), ["Today", "Overdue", "Later", "Undated"])
        self.assertEqual(self.titles(notion=rows, briefing=[up("Brief only")]), ["Today", "Overdue", "Later", "Brief only", "Undated"])

    def test_done_rows_stay_last_even_when_they_are_the_briefings(self) -> None:
        rows = [notion_row("Ticked reading list", done=True), notion_row("Open reading list", page_id=PAGE2)]
        self.assertEqual(self.titles(notion=rows, briefing=[up("Ticked reading list"), up("Open reading list")]),
                         ["Open reading list", "Ticked reading list"])

    def test_the_other_frames_keep_their_old_order(self) -> None:
        deadlines = [Deadline("Later essay", date(2026, 11, 25), "Canvas"), Deadline("Soon quiz", date(2026, 11, 18), "Canvas")]
        built = frames.from_todos([], deadlines, frame_id="n1", now=NOW)
        self.assertEqual([row["text"] for row in rows_of(built)], ["Soon quiz", "Later essay"])
        self.assertEqual(built.frame["title"], frames.TODOS_TITLE)

    def test_the_row_cap_and_more_row_are_as_before(self) -> None:
        briefing = [up(f"Task number {number}", token=f"{number:08x}") for number in range(10)]
        rows = rows_of(frames.from_todos([], [], frame_id="n1", now=NOW, briefing=briefing, next_up=True))
        self.assertEqual(len(rows), protocol.ROWS_CAP)
        self.assertEqual((rows[-1]["text"], rows[-1]["meta"]), ("", "+3 MORE"))


class NowFrameTests(unittest.TestCase):
    """canvas_now builds the frame from the host's cards, deadlines, Notion rows and the rundown's items."""

    def controller(self, items: list[RundownItem], notion=None):
        links = GoLinks()
        sent: list = []
        rundown = SimpleNamespace(
            current=lambda _b: SimpleNamespace(items=tuple(items)),
            next_up_items=lambda made: [up(item.title, why=item.why, when=item.when, link=item.link or "",
                                           acts=("done",), token=f"{index:08x}", key=item.key)
                                        for index, item in enumerate(made.items)],
            note_next_up=lambda frame_id, found, built: sent.append((frame_id, len(found))))
        mine = card("Fill the Fabrikam survey")
        store = SimpleNamespace(get=lambda _id: {"status": actions.STATUS_CREATED})
        host = SimpleNamespace(_actions=[mine], _merged_deadlines=[], _store=store, rundown=rundown,
                               _briefing=object(), _next_up_keys=None)
        here = SimpleNamespace(host=host, desk=SimpleNamespace(go_links=links), _now=lambda: NOW, _hour24=lambda: False,
                               _listed=frozenset())
        return here, sent

    def test_the_frame_is_next_up_lists_each_task_once_and_tells_the_rundown_its_rows(self) -> None:
        item = RundownItem(key="k1", title="Fill the Fabrikam survey", why="Survey link in the mail.", link=SURVEY)
        other = RundownItem(key="k2", title="Pay the Tailspin club dues", why="Due Friday.", when="Fri")
        here, sent = self.controller([item, other])
        build = canvas_now.NowController._todos(here)  # noqa: SLF001
        built = build("now-todos")
        rows = rows_of(built)
        self.assertEqual(built.frame["title"], "NEXT UP")
        self.assertEqual([row["text"] for row in rows], ["Fill the Fabrikam survey", "Pay the Tailspin club dues"])
        self.assertEqual(rows[0]["summary"], "Survey link in the mail.")
        self.assertTrue(rows[0]["key"])                                             # the card's tick
        self.assertEqual(sent, [("now-todos", 2)])
        self.assertEqual(here._listed, {"fill the fabrikam survey", "pay the tailspin club dues"})  # noqa: SLF001

    def test_with_no_rundown_the_frame_is_the_cards_and_deadlines_as_before(self) -> None:
        here, _sent = self.controller([])
        here.host.rundown = None
        rows = rows_of(canvas_now.NowController._todos(here)("now-todos"))  # noqa: SLF001
        self.assertEqual([row["text"] for row in rows], ["Fill the Fabrikam survey"])

    def test_the_app_is_told_what_is_listed_only_while_the_frame_is_up(self) -> None:
        posted: list = []
        host = SimpleNamespace(_next_up_keys=None, _briefing=object(), rundown=SimpleNamespace(
            post_board=lambda briefing: posted.append(briefing)))
        here = SimpleNamespace(host=host, _started=True, _ids={"todos": "f1"}, on_canvas=lambda: True,
                               _listed=frozenset({"a task"}))
        canvas_now.NowController._publish_next_up(here)  # noqa: SLF001
        self.assertEqual(host._next_up_keys, {"a task"})
        self.assertEqual(len(posted), 1)
        canvas_now.NowController._publish_next_up(here)  # noqa: SLF001
        self.assertEqual(len(posted), 1)                                            # no change: no redraw
        here.on_canvas = lambda: False                                              # cleared: the Briefing group shows all
        canvas_now.NowController._publish_next_up(here)  # noqa: SLF001
        self.assertIsNone(host._next_up_keys)
        self.assertEqual(len(posted), 2)


class HostTests(unittest.TestCase):
    def test_a_site_of_jarvis_s_own_shows_no_host_and_any_other_shows_its_name(self) -> None:
        for link in (MAIL, EVENT, f"https://www.notion.so/{PAGE}", "https://notion.so/x", "https://docs.google.com/forms/d/1",
                     "https://calendar.google.com/calendar/u/0/r", "https://school.instructure.com/courses/1"):
            self.assertEqual(frames.go_host(link), "", link)
        self.assertEqual(frames.go_host("https://forms.example.com/abc"), "forms.example.com")
        self.assertEqual(frames.go_host("https://www.google.com/search?q=x"), "www.google.com")   # only /calendar/ is Jarvis's own
        self.assertEqual(frames.go_host(""), "")
        self.assertEqual(frames.go_host(None), "")

    def test_an_international_host_carries_the_warning_the_briefing_rows_use(self) -> None:
        shown = frames.go_host("https://xn--e1afmkfd.example.com/x")
        self.assertTrue(shown.startswith("xn--e1afmkfd.example.com"))
        self.assertTrue(shown.endswith(actions.IDN_WARNING))
        self.assertEqual(shown, frames.host_note("https://xn--e1afmkfd.example.com/x"))     # the very words rundown_ui's Open shows
        from briefing_reader import rundown_ui
        self.assertEqual(rundown_ui.link_note("https://xn--e1afmkfd.example.com/x"), shown)
        self.assertEqual(rundown_ui.link_note("https://forms.example.com/abc"), "forms.example.com")

    def test_a_long_host_is_cut_from_its_start(self) -> None:
        shown = frames.go_host("https://" + "a" * 30 + "." + "b" * 40 + ".example.com/x")
        self.assertTrue(shown.startswith("\u2026") and shown.endswith("example.com"))
        self.assertLessEqual(protocol.units(shown), frames.HOST_CAP)

    def test_a_row_with_a_go_to_such_a_site_has_the_host_and_the_checker_takes_it_only_there(self) -> None:
        links = GoLinks()
        go = TodoGo(links)
        item = up("Prepare the Contoso demo", link="https://forms.example.com/abc", acts=("review",), token=TOKEN)
        mail = up("Reply to the Contoso recruiter", link=MAIL)
        built = frames.from_todos([], [], frame_id="n1", now=NOW, go=go, briefing=[item, mail], next_up=True)
        demo, reply = rows_of(built)
        self.assertEqual(demo["host"], "forms.example.com")
        self.assertNotIn("host", reply)
        protocol.check_message(built.frame, set())
        frame = dict(built.frame)
        for bad in (dict(demo, go=None), {key: value for key, value in demo.items() if key != "go"}, dict(demo, host="")):
            if bad.get("go") is None:
                bad.pop("go", None)
            with self.assertRaises(protocol.Refused):
                protocol.check_message(dict(frame, body={"rows": [bad]}), set())


class FeedTests(unittest.TestCase):
    def test_a_rebuilt_frame_whose_buttons_changed_is_changed(self) -> None:
        row = {"text": "Pay", "meta": "", "state": "open", "key": "", "acts": ["done"], "act_token": TOKEN}
        before = {"kind": "todos", "title": "NEXT UP", "body": {"rows": [row]}}
        after = {"kind": "todos", "title": "NEXT UP", "body": {"rows": [dict(row, act_token="89abcdef")]}}
        self.assertNotEqual(feed.substance(before), feed.substance(after))
        self.assertNotEqual(feed.substance(before), feed.substance({"kind": "todos", "title": "NEXT UP",
                                                                    "body": {"rows": [dict(row, acts=["review"])]}}))


class SubstanceTests(unittest.TestCase):
    def test_a_rebuilt_frame_where_only_the_summary_or_the_go_changed_is_changed(self) -> None:
        row = {"text": "Pay", "meta": "", "state": "open", "key": "", "summary": "Due Friday.", "go": "g" + "0" * 20}
        before = {"kind": "todos", "title": "NEXT UP", "body": {"rows": [row]}}
        for change in ({"summary": "Due Monday."}, {"go": "g" + "1" * 20}, {"host": "example.org"}):
            after = {"kind": "todos", "title": "NEXT UP", "body": {"rows": [dict(row, **change)]}}
            self.assertNotEqual(feed.substance(before), feed.substance(after), change)
        same = {"kind": "todos", "title": "NEXT UP", "body": {"rows": [dict(row, meta="TODAY")]}}
        self.assertEqual(feed.substance(before), feed.substance(same))                   # the due words still never count


class CheckerTests(unittest.TestCase):
    row = {"text": "x", "meta": "", "state": "open", "key": "", "acts": ["send", "done"], "act_token": TOKEN}

    def frame(self, row: dict) -> dict:
        return {"type": "frame", "id": "f1", "kind": "todos", "title": "NEXT UP", "meta": "", "status": "ok", "status_text": "",
                "status_meta": "", "waits": "", "changed": False, "pinned": False, "closed": False, "body": {"rows": [row]}}

    def test_the_buttons_and_their_token_are_taken(self) -> None:
        clean = json.loads(protocol.check_message(self.frame(self.row), set()).text)
        self.assertEqual(clean["body"]["rows"][0]["acts"], ["send", "done"])

    def test_bad_buttons_are_refused(self) -> None:
        bad = [dict(self.row, acts=[]), dict(self.row, acts=["rm -rf"]), dict(self.row, acts=["done", "done"]),
               dict(self.row, acts=["send", "edit", "review", "open", "done"]), dict(self.row, act_token="XYZ"),
               dict(self.row, act_token=""), dict(self.row, state="done", key="a1b2"), dict(self.row, text="", meta="+1 MORE"),
               {key: value for key, value in self.row.items() if key != "act_token"},
               {key: value for key, value in self.row.items() if key != "acts"}]
        for row in bad:
            with self.assertRaises(protocol.Refused, msg=row):
                protocol.check_message(self.frame(row), set())


if __name__ == "__main__":
    unittest.main()
