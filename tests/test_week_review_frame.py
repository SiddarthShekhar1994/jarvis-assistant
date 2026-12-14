"""The weekly review's frame as the app sends it and the page may ask about it (weekly review part 3, "The frame"):
board.frames.from_review, board.protocol's "review" body and request, desk_ui's handlers (Carry, Carry all, Schedule, Go, Keep, Open next
week) and the Now group's "review" source. Fakes only; every name is invented (Contoso, Fabrikam, Statistics); no Qt, Google or Notion.

Covered: every section of the frame (the four numbers with their words; "so far" and "Counted since ..."; a section that could not be read
says so in one line and shows no number; career rows marked; no slipped row says so; the rows past the cap; the rows put off or booked;
the free times from next Monday and the picker's days from then; the blocks of next week as dashed, kept or waiting); every hostile body
refused; the request checked against the refs the frame carries; the desk acting only on what the frame holds and the app's review,
never ticking a to-do or writing Notion; the source offered only while the app holds a review.
"""

from __future__ import annotations

import json
import tempfile
import types
import unittest
from collections import Counter
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from briefing_reader import canvas_now, day_strip, desk_ui, go_links, next_up_time, weekly_review
from briefing_reader.board import frames, protocol
from tests.board_review_probe import NOW, REF_A, REF_B, REF_C, events, review

FRAME = "now-review"
MONDAY = date(2026, 12, 14)


def build(value: weekly_review.Review | None = None, *, plan: Any = "plan", events_: Any = "events", links: Any = None,
          hour24: bool = False) -> tuple[Any, go_links.GoLinks]:
    links = links if links is not None else go_links.GoLinks()
    if plan == "plan":
        plan = next_up_time.Plan(next_up_time.LaterStore(tempfile.mkdtemp()), NOW, hour24=hour24, events=[], card_state=lambda _c: "")
    return frames.from_review(value if value is not None else review(), NOW, frame_id=FRAME, plan=plan,
                              events=events() if events_ == "events" else events_, hour24=hour24, token=links.token_for), links


def stat(frame: dict[str, Any], key: str) -> dict[str, Any]:
    return next(item for item in frame["body"]["stats"] if item["key"] == key)


def changed(**fields: Any) -> weekly_review.Review:
    import dataclasses

    return dataclasses.replace(review(), **fields)


class FrameTests(unittest.TestCase):
    def test_the_four_numbers_say_what_the_week_was(self) -> None:
        frame = build()[0].frame
        self.assertEqual((frame["kind"], frame["title"], frame["meta"], frame["status"]), ("review", "WEEK IN REVIEW", "Mon 7 - Sun 13 Dec", "ok"))
        time, done, slipped, ahead = (stat(frame, key) for key in protocol.REVIEW_STATS)
        self.assertEqual((time["figure"], time["unit"]), ("29", "h"))
        self.assertEqual([(bar["name"], bar["text"], bar["pct"]) for bar in time["bars"]],
                         [("Meetings", "8.5 h", 29), ("Classes", "13 h", 45), ("Jarvis blocks", "4.5 h", 16), ("Other", "3 h", 10)])
        self.assertEqual(done["figure"], "12")
        self.assertEqual([(line["n"], line["text"]) for line in done["lines"]],
                         [("5", "to-dos ticked"), ("4", "cards carried out"), ("3", "done on its own")])
        self.assertEqual((slipped["figure"], slipped["note"]), ("3", "Due this week, still open"))
        self.assertEqual([(line["n"], line["text"]) for line in slipped["lines"]], [("2", "career"), ("1", "other")])
        self.assertEqual((ahead["figure"], ahead["unit"]), ("14", "events"))
        self.assertEqual([(line["n"], line["text"]) for line in ahead["lines"]],
                         [("4", "due"), ("2", "blocks suggested"), ("", "Busiest day: Wed")])

    def test_a_week_that_is_not_over_says_so_and_a_ledger_that_began_in_it_says_since_when(self) -> None:
        frame = build(changed(partial=True, done_since=datetime(2026, 12, 9, 7, 0)))[0].frame
        self.assertEqual(frame["meta"], "Mon 7 - Sun 13 Dec · so far")
        self.assertEqual(stat(frame, "done")["note"], "Counted since Dec 9")
        self.assertEqual(stat(frame, "slipped")["note"], "Due so far this week, still open")
        self.assertEqual(stat(build()[0].frame, "done")["note"], "")                 # (a whole ledger: no such words)

    def test_an_hour_less_week_and_a_short_one_are_worded_as_they_are(self) -> None:
        none = changed(meetings_min=0, blocks_min=0, classes_min=0, other_min=0, done_ticks=0, done_cards=0, done_own=0)
        frame = build(none)[0].frame
        self.assertEqual((stat(frame, "time")["figure"], stat(frame, "time")["bars"]), ("0", []))
        self.assertEqual(stat(frame, "time")["note"], "Nothing booked on the calendar")
        self.assertEqual((stat(frame, "done")["figure"], stat(frame, "done")["note"], stat(frame, "done")["lines"]), ("0", "Nothing counted yet", []))
        short = build(changed(meetings_min=45, blocks_min=0, classes_min=0, other_min=0))[0].frame
        self.assertEqual((stat(short, "time")["figure"], stat(short, "time")["unit"]), ("45", "min"))

    def test_a_section_that_could_not_be_read_says_so_in_a_line_and_shows_no_number(self) -> None:
        frame = build(changed(time_read=False, time_note="signed_out", todos_read=False, todos_note="share", next_read=False,
                              next_note="failed", slipped=()))[0].frame
        for key, words in (("time", "Google Calendar is not signed in"), ("slipped", "Share the to-do database with Jarvis in Notion"),
                           ("next", "Google Calendar could not be read")):
            item = stat(frame, key)
            self.assertEqual((item["figure"], item["bars"], item["lines"], item["note"]), ("", [], [], words), key)
        self.assertEqual(frame["body"]["slipped"]["note"], "Share the to-do database with Jarvis in Notion")
        self.assertEqual(frame["body"]["next"]["note"], "Google Calendar could not be read")
        self.assertEqual(frame["body"]["next"]["blocks"], [])
        self.assertEqual(stat(frame, "done")["figure"], "12")                        # (done is arithmetic on what Jarvis holds)
        protocol.check_message(frame)
        other = build(changed(time_read=False, time_note="failed", todos_read=False, todos_note="unread"))[0].frame
        self.assertEqual(stat(other, "time")["note"], "Google Calendar could not be read")
        self.assertEqual(stat(other, "slipped")["note"], "The to-dos could not be read")

    def test_nothing_slipped_says_all_handled_and_the_list_says_so(self) -> None:
        frame = build(changed(slipped=()))[0].frame
        self.assertEqual((stat(frame, "slipped")["figure"], stat(frame, "slipped")["note"], stat(frame, "slipped")["lines"]),
                         ("0", "All handled. Nothing left from this week", []))
        self.assertEqual(frame["body"]["slipped"], {"rows": [], "more": 0, "note": ""})        # (no picker: nothing to schedule)
        protocol.check_message(frame)

    def test_a_slipped_row_has_its_words_its_day_a_career_mark_and_a_go_that_holds_no_link(self) -> None:
        built, links = build()
        rows = built.frame["body"]["slipped"]["rows"]
        self.assertEqual([row["text"] for row in rows], ["Contoso online assessment", "Fabrikam application form", "Statistics problem set 6"])
        self.assertEqual([row["meta"] for row in rows], ["Was Fri", "Was Sat", "Was Thu"])
        self.assertEqual([row.get("career") for row in rows], [True, True, None])
        self.assertEqual([row.get("summary") for row in rows], ["Career", "Career", None])
        self.assertTrue(all(row["state"] == "open" and "key" not in row for row in rows))     # (no box: the review never ticks)
        self.assertEqual(links.resolve(rows[0]["go"]), "https://mail.google.com/mail/u/0/#all/abc123")
        self.assertNotIn("host", rows[0])                                            # (Gmail is one of Jarvis's own sites)
        self.assertEqual(rows[1]["host"], "example.org")                             # (any other site is shown)
        self.assertNotIn("go", rows[2])                                              # (no link: no Go)
        self.assertNotIn("http", json.dumps(built.frame))

    def test_a_block_that_did_not_happen_is_said_on_its_row(self) -> None:
        row = weekly_review.SlippedRow(REF_A, "Contoso online assessment", date(2026, 12, 11), weekly_review.ROW_BLOCK, False, "",
                                       datetime(2026, 12, 9, 14, 0))
        frame = build(changed(slipped=(row,)))[0].frame
        self.assertEqual(frame["body"]["slipped"]["rows"][0]["summary"], "Booked Wed 2 PM, it passed")

    def test_rows_past_the_cap_are_counted_and_a_row_with_no_words_or_no_key_is_left_out(self) -> None:
        many = tuple(weekly_review.SlippedRow("nt-" + f"{n:032x}", f"Task {n}", date(2026, 12, 10), weekly_review.ROW_TODO)
                     for n in range(1, 10))
        odd = (weekly_review.SlippedRow("not a key!", "Odd", None, weekly_review.ROW_TODO),
               weekly_review.SlippedRow(REF_A, "", None, weekly_review.ROW_TODO))
        frame = build(changed(slipped=odd + many))[0].frame
        body = frame["body"]["slipped"]
        self.assertEqual((len(body["rows"]), body["more"]), (protocol.REVIEW_SLIPPED_CAP, 3))
        self.assertEqual(stat(frame, "slipped")["figure"], "11")                     # (the number is the review's: all of them)
        protocol.check_message(frame)

    def test_the_schedule_popover_offers_free_times_from_next_monday_for_five_days(self) -> None:
        frame = build()[0].frame
        rows = frame["body"]["slipped"]["rows"]
        self.assertEqual([slot["at"] for slot in rows[1]["slots"]], ["2026-12-14T16:00", "2026-12-15T10:00", "2026-12-16T14:00"])
        self.assertEqual([slot["text"] for slot in rows[1]["slots"]], ["Tomorrow 4-4:30 PM", "Tue 10-10:30 AM", "Wed 2-2:30 PM"])
        self.assertTrue(all(len(row["slots"]) == 3 for row in rows))
        self.assertEqual(rows[0]["slots"][0]["text"], "Tomorrow 4-5 PM")             # (an hour for a task, half an hour for a form)
        picked = frame["body"]["slipped"]["pick"]
        self.assertEqual([day["day"] for day in picked["days"]],
                         [(MONDAY + timedelta(days=n)).isoformat() for n in range(6)])      # next week's days only: not today
        self.assertEqual(frame["body"]["slipped"]["pick"]["h24"], False)
        none = build(events_=None)[0].frame["body"]["slipped"]["rows"]
        self.assertTrue(all("slots" not in row for row in none))                     # no calendar read: no free times, the picker stays

    def test_a_row_carried_or_booked_shows_it_and_has_no_second_button(self) -> None:
        store = next_up_time.LaterStore(tempfile.mkdtemp())
        store.hide(REF_A, datetime(2026, 12, 14, 9, 0), "Mon 9 AM", NOW)
        store.block(REF_B, "a1b2c3d4e5f60718", datetime(2026, 12, 15, 10, 0), datetime(2026, 12, 15, 10, 30), "Tue 10 AM")
        plan = next_up_time.Plan(store, NOW, events=[], card_state=lambda card: next_up_time.STATE_ADDED)
        rows = build(plan=plan)[0].frame["body"]["slipped"]["rows"]
        self.assertEqual((rows[0]["later"], "slots" in rows[0], "sched" in rows[0]), ("Mon 9 AM", False, False))
        self.assertEqual((rows[1]["sched"], "slots" in rows[1], "later" in rows[1]), ("✓ Tue 10 AM", False, False))
        self.assertEqual(("later" in rows[2], "sched" in rows[2], len(rows[2]["slots"])), (False, False, 3))
        waiting = next_up_time.Plan(store, NOW, events=[], card_state=lambda card: next_up_time.STATE_WAITS)
        self.assertEqual(build(plan=waiting)[0].frame["body"]["slipped"]["rows"][1]["sched_wait"], True)
        refs, blocks = protocol.review_refs(build(plan=plan)[0].frame)
        self.assertEqual(refs, (REF_B, REF_C))                                       # (a carried row is not one Carry may name again)

    def test_next_week_lists_the_blocks_dashed_until_kept_and_the_free_hours(self) -> None:
        frame = build()[0].frame
        ahead = frame["body"]["next"]
        self.assertEqual([(block["text"], block["when"], block["state"]) for block in ahead["blocks"]],
                         [("Contoso online assessment", "Mon 4 PM", "suggest"), ("Statistics problem set 6", "Wed 7 PM", "suggest")])
        self.assertEqual(ahead["lines"], [{"n": "21", "text": "free hours, 8 AM to 10 PM"}])
        self.assertEqual(protocol.review_refs(frame)[1], (REF_A, REF_C))
        store = next_up_time.LaterStore(tempfile.mkdtemp())
        store.block(REF_A, "a1b2c3d4e5f60718", datetime(2026, 12, 14, 16, 0), datetime(2026, 12, 14, 17, 0), "Mon 4 PM")
        store.block(REF_C, "b1b2c3d4e5f60718", datetime(2026, 12, 16, 19, 0), datetime(2026, 12, 16, 20, 0), "Wed 7 PM")
        states = {"a1b2c3d4e5f60718": next_up_time.STATE_ADDED, "b1b2c3d4e5f60718": next_up_time.STATE_WAITS}
        plan = next_up_time.Plan(store, NOW, events=[], card_state=states.get)
        again = build(plan=plan)[0].frame
        self.assertEqual([block["state"] for block in again["body"]["next"]["blocks"]], ["kept", "waits"])
        self.assertEqual(protocol.review_refs(again)[1], ())                         # (nothing left to Keep)
        h24 = build(hour24=True)[0].frame["body"]["next"]["lines"][0]["text"]
        self.assertEqual(h24, "free hours, 08:00 to 22:00")

    def test_no_review_no_frame_and_a_bad_frame_id_raises(self) -> None:
        self.assertEqual(frames.from_review(None, NOW).messages, ())
        with self.assertRaises(ValueError):
            frames.from_review(review(), NOW, frame_id="bad id")

    def test_the_frame_passes_the_pages_check_with_every_row_field_in_it(self) -> None:
        built, _ = build()
        checked = json.loads(protocol.check_message(built.frame).text)
        self.assertEqual(checked["body"], json.loads(json.dumps(built.frame["body"])))
        self.assertEqual(checked["title"], "WEEK IN REVIEW")

    def test_words_are_cut_to_the_pages_caps(self) -> None:
        long = weekly_review.SlippedRow(REF_A, "T" * 200, date(2026, 12, 11), weekly_review.ROW_TODO, True)
        frame = build(changed(slipped=(long,), suggested=(day_strip.Suggestion(REF_A, "S" * 200, "", datetime(2026, 12, 14, 16), 60),)))[0].frame
        self.assertLessEqual(protocol.units(frame["body"]["slipped"]["rows"][0]["text"]), protocol.TITLE_CAP)
        self.assertLessEqual(protocol.units(frame["body"]["next"]["blocks"][0]["text"]), protocol.TITLE_CAP)
        protocol.check_message(frame)


def good_body() -> dict[str, Any]:
    return json.loads(json.dumps(build()[0].frame["body"]))


class ProtocolTests(unittest.TestCase):
    def frame(self, body: Any) -> dict[str, Any]:
        return dict(build()[0].frame, body=body)

    def test_a_good_body_passes_and_is_rebuilt_field_by_field(self) -> None:
        body = good_body()
        checked = json.loads(protocol.check_message(self.frame(body)).text)
        self.assertEqual(checked["body"], body)

    def test_the_kind_and_the_request_are_on_the_lists(self) -> None:
        self.assertIn("review", protocol.KINDS)
        self.assertIn("review", protocol.REQUEST_KINDS)
        self.assertEqual(protocol.kind_word("review"), "review")

    def test_every_hostile_body_is_refused(self) -> None:
        body = good_body()
        row = body["slipped"]["rows"][0]
        stats = body["stats"]
        bad: list[Any] = [
            dict(body, extra=1), {k: v for k, v in body.items() if k != "next"}, {k: v for k, v in body.items() if k != "stats"},
            dict(body, stats=stats[:3]), dict(body, stats=stats[::-1]), dict(body, stats=[dict(stats[0], key="mood")] + stats[1:]),
            dict(body, stats=[dict(stats[0], figure="x" * 9)] + stats[1:]), dict(body, stats=[dict(stats[0], note="x" * 81)] + stats[1:]),
            dict(body, stats=[dict(stats[0], bars=stats[0]["bars"] * 2)] + stats[1:]),
            dict(body, stats=[dict(stats[0], bars=[{"name": "", "text": "1 h", "pct": 5}])] + stats[1:]),
            dict(body, stats=[dict(stats[0], bars=[{"name": "A", "text": "1 h", "pct": 101}])] + stats[1:]),
            dict(body, stats=[dict(stats[0], bars=[{"name": "A", "text": "1 h", "pct": True}])] + stats[1:]),
            dict(body, stats=[dict(stats[0], lines=[{"n": "1", "text": ""}])] + stats[1:]),
            dict(body, stats=[dict(stats[0], figure="", note="")] + stats[1:]),            # no number and no reason
            dict(body, stats=[dict(stats[0], figure="", note="why")] + stats[1:]),         # no number but bars
            dict(body, stats=[dict(stats[0], url="https://x.example")] + stats[1:]),
            dict(body, slipped=dict(body["slipped"], rows=[row] * 2)),                     # a repeated ref
            dict(body, slipped=dict(body["slipped"], rows=[row] * 7)),
            dict(body, slipped=dict(body["slipped"], more=1000)), dict(body, slipped=dict(body["slipped"], extra=1)),
            dict(body, slipped=dict(body["slipped"], rows=[dict(row, key=REF_A)])),        # a tick key: the review has no box
            dict(body, slipped=dict(body["slipped"], rows=[dict(row, unsaved=True)])),
            dict(body, slipped=dict(body["slipped"], rows=[dict(row, acts=["done"], act_token="a" * 8)])),
            dict(body, slipped=dict(body["slipped"], rows=[dict(row, back=True)])),
            dict(body, slipped=dict(body["slipped"], rows=[dict(row, state="done")])),
            dict(body, slipped=dict(body["slipped"], rows=[dict(row, text="")])),
            dict(body, slipped=dict(body["slipped"], rows=[{k: v for k, v in row.items() if k != "ref"}])),
            dict(body, slipped=dict(body["slipped"], rows=[dict(row, ref="bad ref")])),
            dict(body, slipped=dict(body["slipped"], rows=[dict(row, go="https://x.example/y")])),       # a link where a token goes
            dict(body, slipped=dict(body["slipped"], rows=[dict(row, career=False)])),
            dict(body, slipped=dict(body["slipped"], rows=[dict(row, later="")])),
            dict(body, slipped=dict(body["slipped"], rows=[dict(row, later="Mon 9 AM")])),    # carried rows have no free times
            dict(body, slipped=dict(body["slipped"], pick={"days": [], "h24": False})),
            dict(body, next=dict(body["next"], blocks=body["next"]["blocks"] * 2)),
            dict(body, next=dict(body["next"], blocks=[dict(body["next"]["blocks"][0], state="done")])),
            dict(body, next=dict(body["next"], blocks=[dict(body["next"]["blocks"][0], ref="bad ref")])),
            dict(body, next=dict(body["next"], blocks=[dict(body["next"]["blocks"][0], text="")])),
            dict(body, next=dict(body["next"], blocks=[body["next"]["blocks"][0]] * 6)),
            dict(body, next=dict(body["next"], lines=[{"n": "1", "text": ""}])), dict(body, next=dict(body["next"], extra=1)),
            dict(body, next="x"), dict(body, slipped=[]), [], None,
        ]
        for item in bad:
            with self.subTest(body=str(item)[:100]), self.assertRaises(protocol.Refused):
                protocol.check_message(self.frame(item))

    def test_a_carried_row_may_say_when_and_has_no_slots(self) -> None:
        body = good_body()
        carried = {k: v for k, v in body["slipped"]["rows"][0].items() if k != "slots"}
        body["slipped"]["rows"][0] = dict(carried, later="Mon 9 AM")
        protocol.check_message(self.frame(body))

    def test_review_refs_only_for_a_review_frame(self) -> None:
        message = json.loads(protocol.check_message(self.frame(good_body())).text)
        rows, blocks = protocol.review_refs(message)
        self.assertEqual((len(rows), len(blocks)), (3, 2))
        self.assertEqual(protocol.review_refs(dict(message, kind="todos")), ((), ()))
        self.assertEqual(protocol.review_refs(None), ((), ()))
        self.assertEqual(protocol.review_refs({"kind": "review", "body": 3}), ((), ()))

    def test_next_up_rows_gives_the_slot_count_of_each_row_for_a_review_frame_and_not_a_carried_one(self) -> None:
        message = json.loads(protocol.check_message(self.frame(good_body())).text)
        self.assertEqual(protocol.next_up_rows(message), {REF_A: 3, REF_B: 3, REF_C: 3})
        body = good_body()
        body["slipped"]["rows"][0] = {k: v for k, v in dict(body["slipped"]["rows"][0], later="Mon 9 AM").items() if k != "slots"}
        message = json.loads(protocol.check_message(self.frame(body)).text)
        self.assertEqual(protocol.next_up_rows(message), {REF_B: 3, REF_C: 3})


class RequestTests(unittest.TestCase):
    SLIPPED = (REF_A, REF_B, REF_C)
    BLOCKS = (REF_A, REF_C)
    REVIEWS = {FRAME: (SLIPPED, BLOCKS)}

    def check(self, kind: str, payload: dict, reviews: Any = REVIEWS, known=(FRAME, "other"), next_up: Any = None) -> protocol.Request:
        return protocol.check_request(kind, json.dumps(payload), set(known), next_up=next_up, reviews=reviews)

    def refused(self, kind: str, payload: dict, **kw: Any) -> str:
        with self.assertRaises(protocol.Refused) as caught:
            self.check(kind, payload, **kw)
        return caught.exception.reason

    def test_each_key_is_taken_with_what_it_needs(self) -> None:
        found = self.check("review", {"id": FRAME, "key": "carry", "ref": REF_B})
        self.assertEqual((found.kind, found.frame_id, found.key, found.ref, found.refs), ("review", FRAME, "carry", REF_B, ()))
        self.assertEqual(self.check("review", {"id": FRAME, "key": "carry_all"}).key, "carry_all")
        self.assertEqual(self.check("review", {"id": FRAME, "key": "open_week"}).key, "open_week")
        found = self.check("review", {"id": FRAME, "key": "keep", "refs": [REF_A, REF_C]})
        self.assertEqual((found.key, found.refs), ("keep", (REF_A, REF_C)))

    def test_a_press_the_frame_did_not_offer_is_refused(self) -> None:
        self.assertEqual(self.refused("review", {"id": "other", "key": "carry_all"}), protocol.R_ID)          # another frame
        self.assertEqual(self.refused("review", {"id": "nowhere", "key": "carry_all"}), protocol.R_ID)        # never sent
        self.assertEqual(self.refused("review", {"id": FRAME, "key": "carry_all"}, reviews=None), protocol.R_ID)
        self.assertEqual(self.refused("review", {"id": FRAME, "key": "carry", "ref": "nt-" + "9" * 32}), protocol.R_ID)
        self.assertEqual(self.refused("review", {"id": FRAME, "key": "keep", "refs": [REF_B]}), protocol.R_ID)     # not a block of it
        self.assertEqual(self.refused("review", {"id": FRAME, "key": "keep", "refs": [REF_A, REF_A]}), protocol.R_ID)
        self.assertEqual(self.refused("review", {"id": FRAME, "key": "keep", "refs": []}), protocol.R_ID)
        self.assertEqual(self.refused("review", {"id": FRAME, "key": "keep", "refs": [REF_A] * 6}), protocol.R_TOO_LONG)
        # a frame with nothing left to Keep: any Keep is refused
        self.assertEqual(self.refused("review", {"id": FRAME, "key": "keep", "refs": [REF_A]}, reviews={FRAME: (self.SLIPPED, ())}),
                         protocol.R_ID)

    def test_keys_and_fields_that_are_not_part_of_the_request_are_refused(self) -> None:
        for key in ("done", "tick", "notion", "delete", "Carry"):
            self.assertEqual(self.refused("review", {"id": FRAME, "key": key}), protocol.R_FIELD, key)
        self.assertEqual(self.refused("review", {"id": FRAME, "key": "carry"}), protocol.R_FIELD)            # needs its row
        self.assertEqual(self.refused("review", {"id": FRAME, "key": "carry", "ref": REF_A, "refs": []}), protocol.R_FIELD)
        self.assertEqual(self.refused("review", {"id": FRAME, "key": "carry_all", "ref": REF_A}), protocol.R_FIELD)
        self.assertEqual(self.refused("review", {"id": FRAME, "key": "open_week", "refs": [REF_A]}), protocol.R_FIELD)
        self.assertEqual(self.refused("review", {"id": FRAME, "key": "keep"}), protocol.R_FIELD)
        self.assertEqual(self.refused("review", {"id": FRAME, "key": "keep", "refs": [REF_A], "ref": REF_A}), protocol.R_FIELD)
        for extra in ("at", "when", "url", "title", "slot", "token"):
            self.assertEqual(self.refused("review", {"id": FRAME, "key": "carry_all", extra: "x"}), protocol.R_FIELD, extra)

    def test_schedule_on_a_review_row_is_the_same_schedule_request_about_its_slots(self) -> None:
        rows = {FRAME: {REF_A: 3, REF_B: 0}}
        found = self.check("schedule", {"id": FRAME, "ref": REF_A, "slot": 2}, next_up=rows)
        self.assertEqual((found.frame_id, found.ref, found.slot), (FRAME, REF_A, 2))
        found = self.check("schedule", {"id": FRAME, "ref": REF_A, "at": "2026-12-15T10:30"}, next_up=rows)
        self.assertEqual(found.at, "2026-12-15T10:30")
        self.assertEqual(self.refused("schedule", {"id": FRAME, "ref": REF_A, "slot": 3}, next_up=rows), protocol.R_SHAPE)
        self.assertEqual(self.refused("schedule", {"id": FRAME, "ref": REF_C, "slot": 0}, next_up=rows), protocol.R_ID)

    def test_the_bridge_hands_the_frames_refs_to_the_check(self) -> None:
        from briefing_reader.board.view import BoardBridge

        delivered: list[protocol.Request] = []
        bridge = BoardBridge(None, known=lambda: {FRAME}, deliver=delivered.append, reviews=lambda: self.REVIEWS)
        bridge.post("review", json.dumps({"id": FRAME, "key": "carry", "ref": REF_A}))
        bridge.post("review", json.dumps({"id": FRAME, "key": "carry", "ref": "nt-" + "9" * 32}))
        bridge.post("review", json.dumps({"id": FRAME, "key": "open_week"}))
        self.assertEqual([(item.key, item.ref) for item in delivered], [("carry", REF_A), ("open_week", "")])
        self.assertEqual(bridge.counts().get("accepted:review"), 2)
        bare = BoardBridge(None, known=lambda: {FRAME}, deliver=delivered.append)
        bare.post("review", json.dumps({"id": FRAME, "key": "open_week"}))
        self.assertEqual(len(delivered), 2)                                          # (no table of reviews: nothing is taken)


class FakeNextUp:
    def __init__(self) -> None:
        self.carried: list[list[str]] = []
        self.scheduled: list[tuple[Any, ...]] = []
        self.ok = True

    def carry(self, refs: list[str]) -> Any:
        self.carried.append(list(refs))
        return SimpleNamespace(ok=self.ok, text="Later: Mon 9 AM" if self.ok else "That time has passed", undo="u" + "a" * 12 if self.ok else "")

    def schedule(self, ref: str, title: str, link: str, start: datetime, minutes: int, *, offered: bool) -> Any:
        self.scheduled.append((ref, title, link, start, minutes, offered))
        return SimpleNamespace(ok=True, text="Adding to Google Calendar: Tue 10 AM", undo="", waits=False)


class FakeWeek:
    def __init__(self) -> None:
        self.kept: list[tuple[list[str], list[Any]]] = []
        self.opened: list[Any] = []

    def keep(self, refs: list[str], suggestions: Any = None) -> list[Any]:
        self.kept.append((list(refs), list(suggestions or ())))
        return [SimpleNamespace(ok=True, text="Adding to Google Calendar: Mon 4 PM", undo="", waits=False) for _ in refs]

    def go_calendar(self, start_day: Any = None) -> bool:
        self.opened.append(start_day)
        return True


class DeskTests(unittest.TestCase):
    """desk_ui's checks before anything is acted on: the frame is a review frame the app sent, the row or block is its own, the review is
    the one the app holds."""

    def setUp(self) -> None:
        self.opened: list[str] = []
        self.links = go_links.GoLinks()
        built, _ = build(links=self.links)
        self.message = built.frame
        self.rows = built.frame["body"]["slipped"]["rows"]
        todos = frames.from_todos([], [], frame_id="f-td", now=NOW, statuses={})
        messages = {FRAME: self.message, "f-td": todos.frame, "f-tx": {"kind": "text", "body": {"text": "x"}}}
        self.next_up, self.week = FakeNextUp(), FakeWeek()
        self.toasts: list[tuple[str, str]] = []
        self.refreshed = 0
        self.review = review()
        host = SimpleNamespace(rundown=SimpleNamespace(open_link=self.open), next_up=self.next_up, week_ui=self.week,
                               weekly_review_shown=self.review)
        self.desk = SimpleNamespace(feed=SimpleNamespace(frame_message=messages.get), counts=Counter(), go_links=self.links, host=host,
                                    toast=lambda text, undo="": self.toasts.append((text, undo)), _now=lambda: NOW,
                                    _refresh_now=self.refresh)
        self.desk._review_row = lambda message, ref: desk_ui.DeskController._review_row(message, ref)  # noqa: SLF001
        self.desk._next_up_row = lambda frame_id, ref: desk_ui.DeskController._next_up_row(self.desk, frame_id, ref)  # noqa: SLF001
        self.desk._next_up_done = lambda word, outcome: desk_ui.DeskController._next_up_done(self.desk, word, outcome)  # noqa: SLF001

    def refresh(self) -> None:
        self.refreshed += 1

    def open(self, link: str) -> bool:
        self.opened.append(link)
        return True

    def press(self, key: str, ref: str = "", refs: tuple[str, ...] = (), frame_id: str = FRAME) -> None:
        desk_ui.DeskController._on_review(self.desk, frame_id, key, ref, list(refs))  # noqa: SLF001

    def test_carry_puts_that_one_row_off_with_one_toast_and_its_undo(self) -> None:
        self.press("carry", REF_B)
        self.assertEqual(self.next_up.carried, [[REF_B]])
        self.assertEqual(self.toasts, [("Later: Mon 9 AM", "u" + "a" * 12)])
        self.assertEqual((self.desk.counts["review:carried"], self.refreshed), (1, 1))

    def test_carry_all_carries_every_slipped_row_of_the_review_even_past_the_frames_cap(self) -> None:
        many = tuple(weekly_review.SlippedRow("nt-" + f"{n:032x}", f"Task {n}", date(2026, 12, 10), weekly_review.ROW_TODO)
                     for n in range(1, 9))
        self.desk.host.weekly_review_shown = changed(slipped=many)
        self.press("carry_all")
        self.assertEqual(self.next_up.carried, [[row.ref for row in many]])
        self.assertEqual(self.toasts, [("Later: Mon 9 AM", "u" + "a" * 12)])           # one toast, one Undo for all

    def test_a_carry_that_could_not_be_made_says_so_and_counts_a_refusal(self) -> None:
        self.next_up.ok = False
        self.press("carry", REF_A)
        self.assertEqual(self.toasts, [("That time has passed", "")])
        self.assertEqual((self.desk.counts["review:refused"], self.desk.counts["review:carried"]), (1, 0))

    def test_keep_asks_the_week_for_the_blocks_the_review_suggested(self) -> None:
        self.press("keep", refs=(REF_A, REF_C))
        self.assertEqual(len(self.week.kept), 1)
        refs, suggestions = self.week.kept[0]
        self.assertEqual(refs, [REF_A, REF_C])
        self.assertEqual([item.ref for item in suggestions], [REF_A, REF_C])           # the review's own, never the page's
        self.assertEqual(self.toasts, [("Adding 2 blocks to Google Calendar", "")])
        self.assertEqual((self.desk.counts["review:kept"], self.refreshed), (2, 1))

    def test_open_next_week_opens_the_calendar_on_next_monday(self) -> None:
        self.press("open_week")
        self.assertEqual(self.week.opened, [MONDAY])
        self.assertEqual(self.desk.counts["review:opened"], 1)
        self.assertEqual(self.toasts, [])

    def test_a_press_with_no_review_held_or_on_another_frame_does_nothing(self) -> None:
        self.press("carry_all", frame_id="f-td")
        self.press("carry_all", frame_id="f-tx")
        self.press("carry_all", frame_id="f-none")
        self.desk.host.weekly_review_shown = None
        self.press("carry_all")
        self.press("open_week")
        self.assertEqual((self.next_up.carried, self.week.opened, self.toasts), ([], [], []))
        self.assertEqual(self.desk.counts["review:refused"], 5)

    def test_a_carry_for_a_row_the_frame_does_not_hold_or_already_carried_does_nothing(self) -> None:
        self.press("carry", "nt-" + "9" * 32)
        self.assertEqual(self.next_up.carried, [])
        carried = dict(self.message["body"]["slipped"]["rows"][0], later="Mon 9 AM")
        self.message["body"]["slipped"]["rows"][0] = {k: v for k, v in carried.items() if k != "slots"}
        self.press("carry", REF_A)
        self.assertEqual((self.next_up.carried, self.desk.counts["review:refused"]), ([], 2))

    def test_an_unknown_key_does_nothing(self) -> None:
        self.press("tick", REF_A)
        self.assertEqual((self.next_up.carried, self.week.kept, self.week.opened), ([], [], []))
        self.assertEqual(self.desk.counts["review:refused"], 1)

    def test_a_keep_with_no_blocks_taken_is_refused_and_says_nothing(self) -> None:
        self.week.keep = lambda refs, suggestions=None: []
        self.press("keep", refs=(REF_A,))
        self.assertEqual((self.toasts, self.desk.counts["review:refused"]), ([], 1))

    def go(self, frame_id: str, token: str) -> None:
        desk_ui.DeskController._on_go_item(self.desk, frame_id, token)  # noqa: SLF001

    def test_go_opens_a_rows_own_link_only(self) -> None:
        self.go(FRAME, self.rows[0]["go"])
        self.go(FRAME, self.rows[1]["go"])
        self.assertEqual(self.opened, ["https://mail.google.com/mail/u/0/#all/abc123", "https://example.org/fabrikam"])
        other = self.links.token_for("https://example.org/another")
        self.go(FRAME, other)                                                        # in the table, not on the frame
        self.go("f-td", self.rows[0]["go"])
        self.go(FRAME, "g" + "0" * 20)
        self.assertEqual(len(self.opened), 2)
        self.assertEqual((self.desk.counts["go_item:opened"], self.desk.counts["go_item:none"]), (2, 3))

    def test_schedule_on_a_slipped_row_books_the_slot_the_frame_offered_for_it(self) -> None:
        desk_ui.DeskController._on_schedule(self.desk, FRAME, REF_B, 1, "")  # noqa: SLF001
        ref, title, link, start, minutes, offered = self.next_up.scheduled[0]
        self.assertEqual((ref, title, start, minutes, offered), (REF_B, "Fabrikam application form", datetime(2026, 12, 15, 10, 0), 30, True))
        self.assertEqual(link, "https://example.org/fabrikam")                       # (the app's own table of links)
        self.assertEqual(self.toasts, [("Adding to Google Calendar: Tue 10 AM", "")])
        desk_ui.DeskController._on_schedule(self.desk, FRAME, REF_B, 3, "")  # noqa: SLF001      (a slot it was not sent)
        desk_ui.DeskController._on_schedule(self.desk, FRAME, "nt-" + "9" * 32, 0, "")  # noqa: SLF001
        self.assertEqual(len(self.next_up.scheduled), 1)
        self.assertEqual(self.desk.counts["schedule:refused"], 2)

    def test_a_picker_time_is_taken_for_a_slipped_row_and_a_later_press_is_not(self) -> None:
        desk_ui.DeskController._on_schedule(self.desk, FRAME, REF_C, -1, "2026-12-16T19:00")  # noqa: SLF001
        self.assertEqual(self.next_up.scheduled[0][3], datetime(2026, 12, 16, 19, 0))
        self.assertFalse(self.next_up.scheduled[0][5])                               # (a picked time: the owner chose it)
        self.next_up.later = lambda *a, **k: self.fail("a review row has no Later")  # noqa: B010
        desk_ui.DeskController._on_later(self.desk, FRAME, REF_C, "tonight", "")  # noqa: SLF001
        self.assertEqual(self.desk.counts["later:refused"], 1)

    def test_nothing_is_ticked_and_nothing_goes_to_notion(self) -> None:
        asked: list[str] = []
        self.desk.host.on_todo_tick = lambda *args: asked.append("tick")
        self.desk.host._tn = SimpleNamespace(tick=lambda *a: asked.append("notion"))
        for key, ref, refs in (("carry", REF_A, ()), ("carry_all", "", ()), ("keep", "", (REF_A,)), ("open_week", "", ())):
            self.press(key, ref, refs)
        self.assertEqual(asked, [])


class NowSourceTests(unittest.TestCase):
    """canvas_now's source: the frame is offered while the app holds a review, first in the group, and not otherwise."""

    def here(self, held: Any, plan: Any = "plan", shown_events: Any = "events") -> Any:
        links = go_links.GoLinks()
        store = next_up_time.LaterStore(tempfile.mkdtemp())
        made = next_up_time.Plan(store, NOW, events=[], card_state=lambda _c: "") if plan == "plan" else plan
        host = SimpleNamespace(weekly_review_shown=held, weekly_review_events=events() if shown_events == "events" else shown_events,
                               next_up=SimpleNamespace(plan=lambda hour24=False: made))
        return SimpleNamespace(host=host, desk=SimpleNamespace(go_links=links), _hour24=lambda: False, _now=lambda: NOW,
                               _wall_zone=lambda plan_, now: (NOW, ""))

    def test_the_frame_is_offered_only_while_the_app_holds_a_review(self) -> None:
        self.assertIsNone(canvas_now.NowController._review(self.here(None)))  # noqa: SLF001
        build_it = canvas_now.NowController._review(self.here(review()))  # noqa: SLF001
        built = build_it("now-review")
        self.assertEqual((built.frame["kind"], built.frame["title"]), ("review", "WEEK IN REVIEW"))
        self.assertEqual(len(built.frame["body"]["slipped"]["rows"]), 3)
        self.assertEqual(len(built.frame["body"]["slipped"]["rows"][0]["slots"]), 3)       # (the app's held next week's calendar)

    def test_no_calendar_held_no_free_times_and_no_later_words_still_a_frame(self) -> None:
        build_it = canvas_now.NowController._review(self.here(review(), shown_events=None))  # noqa: SLF001
        self.assertTrue(all("slots" not in row for row in build_it("now-review").frame["body"]["slipped"]["rows"]))
        plain = canvas_now.NowController._review(self.here(review(), plan=None))  # noqa: SLF001
        built = plain("now-review")
        self.assertEqual(built.frame["kind"], "review")
        self.assertNotIn("pick", built.frame["body"]["slipped"])

    def test_a_host_without_the_holder_has_no_frame(self) -> None:
        here = types.SimpleNamespace(host=types.SimpleNamespace(), desk=types.SimpleNamespace())
        self.assertIsNone(canvas_now.NowController._review(here))  # noqa: SLF001

    def test_the_source_comes_right_after_settings_and_the_builder_is_known_to_the_group(self) -> None:
        self.assertEqual(canvas_now.SOURCES[:2], ("settings", "review"))   # Settings, opened on purpose, stays first
        self.assertEqual(len(canvas_now.SOURCES), len(set(canvas_now.SOURCES)))


class CloseTests(unittest.TestCase):
    """The owner's Close on the frame: the Now group's sync puts the review away (the app's holder) and the ledger notes the week."""

    def test_a_closed_review_frame_is_put_away_through_the_app_without_a_second_refresh(self) -> None:
        told: list[bool] = []
        host = SimpleNamespace(close_weekly_review=lambda refresh=True: told.append(refresh))
        feed = SimpleNamespace(frame_ids=lambda: ["now-review"], flags=lambda _id: {"closed": True}, remove=lambda _id: [],
                               clearing=lambda: False)
        here = types.SimpleNamespace(
            _started=True, _answer="now:1", _ids={"review": "now-review"}, _closed=set(), host=host, desk=SimpleNamespace(_send=lambda m: None),
            canvas=SimpleNamespace(fallen=lambda: False), _feed=lambda: feed, on_canvas=lambda: True, entries=lambda: {},
            _drop_prep=lambda: None, _put=lambda entries, first: None)
        canvas_now.NowController._refresh(here)  # noqa: SLF001
        self.assertEqual(told, [False])
        self.assertEqual((here._closed, here._ids), ({"review"}, {}))  # noqa: SLF001


if __name__ == "__main__":
    unittest.main()
