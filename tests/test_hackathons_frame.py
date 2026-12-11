"""The Hackathons frame as the app sends it and the page may ask about it (the "Next up" plan, part 6): board.frames.from_hackathons,
board.protocol's "hackathons" body, "hackathon" request and Later on its cards, desk_ui's handlers, and the Now group's source.

Covered: the frame's cards (the order and cap it is given, the apply-by words, the summary left out when empty, Apply's and Details'
tokens - the links stay in Python behind go tokens, never in the message), its meta; every hostile body refused (a URL where a token
goes, no cards, five cards, a repeated ref, Details that is Apply, a host with no Apply, the popover's words missing); a Later or
Not for me press taken only for a card of a frame the app sent, a Not for me with one key, no other kind of press on its refs; the
desk opening Apply and Details only through the frame's own tokens, Later through NextUp's own store and Not for me through the
hackathons controller, the toast's Undo reaching it; the Now group offering the frame only while a card is open. Fakes only; every name
is invented."""

from __future__ import annotations

import json
import types
import unittest
from collections import Counter
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from briefing_reader import desk_ui, go_links, hackathons, next_up_time
from briefing_reader.board import frames, protocol
from tests.test_hackathons import CONTOSO, FABRIKAM, NORTHWIND

TODAY = date(2026, 12, 11)
NOW = datetime(2026, 12, 11, 9, 0)
FRAME = "now-hk"


def card(n: int, name: str, deadline: date | None = None, summary: str = "", link: str = "", apply: str = "",
         organizer: str = "Contoso Events") -> hackathons.Card:
    return hackathons.Card(hackathons.ref_of("s-000000000001", f"r-0000000{n}"), name, organizer, deadline, summary, link, apply,
                           "s-000000000001", f"r-0000000{n}", "c-000001")


CARDS = [card(1, "Contoso Build Night", TODAY, "A night of building", CONTOSO),
         card(2, "Fabrikam Code Jam", TODAY + timedelta(days=9), "", CONTOSO, FABRIKAM, "Fabrikam Events"),
         card(3, "Adatum Weekend", None, "A weekend jam with prizes", NORTHWIND, NORTHWIND)]


def build(cards=CARDS, links: go_links.GoLinks | None = None, total: int | None = None, later: int = 0) -> tuple[Any, go_links.GoLinks]:
    links = links if links is not None else go_links.GoLinks()      # (an empty table is falsy)
    plan = next_up_time.Plan(None, NOW)
    return frames.from_hackathons(cards, total=len(cards) if total is None else total, later=later, frame_id=FRAME, today=TODAY,
                                  plan=plan, token=links.token_for), links


class FrameTests(unittest.TestCase):
    def test_a_card_has_its_name_organizer_apply_by_words_summary_and_tokens(self) -> None:
        built, links = build()
        frame = built.frame
        self.assertEqual((frame["kind"], frame["title"], frame["meta"], frame["status"]), ("hackathons", "HACKATHONS", "3 new", "ok"))
        one, two, three = frame["body"]["rows"]
        self.assertEqual((one["name"], one["org"], one["by"], one["summary"]), ("Contoso Build Night", "Contoso Events", "today",
                                                                                 "A night of building"))
        self.assertEqual(links.resolve(one["apply"]), CONTOSO)
        self.assertNotIn("details", one)                                            # the Link is Apply: Details is hidden
        self.assertEqual((two["by"], two["org"]), ("Sun Dec 20", "Fabrikam Events"))
        self.assertNotIn("summary", two)                                            # no summary: nothing
        self.assertEqual((links.resolve(two["apply"]), links.resolve(two["details"])), (FABRIKAM, CONTOSO))
        self.assertEqual(three["by"], "")                                           # no deadline: no words
        self.assertNotIn("details", three)                                          # Apply and Link the same
        self.assertEqual(links.resolve(three["apply"]), NORTHWIND)
        self.assertIn("later", frame["body"])
        self.assertIn("pick", frame["body"])

    def test_the_message_passes_the_pages_check_and_holds_no_link(self) -> None:
        built, _links = build()
        checked = protocol.check_message(built.frame)
        text = checked.text
        self.assertNotIn("http", text)
        self.assertNotIn("://", text)
        self.assertNotIn("/hack-one", text)                                         # no path of a link either
        self.assertNotIn("r-0000000", text)                                         # no row id
        self.assertNotIn("s-000000000001", text)                                    # no sheet id
        self.assertEqual(protocol.hackathon_refs(json.loads(text)), tuple(c.ref for c in CARDS))
        for row in json.loads(text)["body"]["rows"]:
            self.assertTrue(set(row) <= {"ref", "name", "org", "by", "summary", "apply", "details", "host"})

    def test_a_link_that_is_not_public_https_gets_no_token_and_no_button(self) -> None:
        odd = card(4, "Tailspin Jam", None, "", "http://hack.example/x", "")
        none = card(5, "Harbor Lights Jam", None, "", "", "")
        built, _ = build([odd, none])
        rows = built.frame["body"]["rows"]
        self.assertTrue(all("apply" not in row and "details" not in row and "host" not in row for row in rows))   # (the cell was dropped before)

    def test_the_host_apply_opens_is_shown_for_a_site_that_is_not_jarvis_s_own(self) -> None:
        built, _ = build()
        hosts = [row.get("host") for row in built.frame["body"]["rows"]]
        self.assertEqual(hosts, ["hack.contoso.example", "events.fabrikam.example", "northwind.example"])

    def test_the_meta_counts_all_that_are_open_and_those_put_off(self) -> None:
        built, _ = build(CARDS[:2], total=5, later=2)
        self.assertEqual(built.frame["meta"], "5 new · 2 later")
        built, _ = build(CARDS[:1], total=1)
        self.assertEqual(built.frame["meta"], "1 new")

    def test_no_card_no_frame_and_the_cap_holds(self) -> None:
        self.assertEqual(build([])[0].messages, ())
        many = [card(n, f"Jam {n}") for n in range(1, 8)]
        built, _ = build(many, total=7)
        self.assertEqual(len(built.frame["body"]["rows"]), protocol.HACK_CAP)
        self.assertEqual(built.frame["meta"], "7 new")

    def test_words_are_cleaned_and_cut_to_the_pages_caps(self) -> None:
        long = card(1, "N" * 200, TODAY, "S" * 400, CONTOSO, organizer="O" * 200)
        built, _ = build([long])
        row = built.frame["body"]["rows"][0]
        self.assertLessEqual(protocol.units(row["name"]), protocol.TITLE_CAP)
        self.assertLessEqual(protocol.units(row["org"]), protocol.META_CAP)
        self.assertLessEqual(protocol.units(row["summary"]), protocol.HACK_SUMMARY_CAP)
        protocol.check_message(built.frame)

    def test_a_bad_frame_id_raises_and_a_card_with_a_bad_ref_is_left_out(self) -> None:
        with self.assertRaises(ValueError):
            frames.from_hackathons(CARDS, total=3, later=0, frame_id="bad id", today=TODAY, plan=next_up_time.Plan(None, NOW),
                                   token=lambda link: "")
        broken = hackathons.Card("not a ref!", "Jam", "", None, "", "", "", "s", "r", "c")
        built, _ = build([broken, CARDS[0]])
        self.assertEqual([row["name"] for row in built.frame["body"]["rows"]], ["Contoso Build Night"])


def good_body() -> dict[str, Any]:
    built, _ = build()
    return json.loads(json.dumps(built.frame["body"]))


class ProtocolTests(unittest.TestCase):
    def frame(self, body: Any) -> dict[str, Any]:
        built, _ = build()
        return dict(built.frame, body=body)

    def refused(self, body: Any) -> str:
        with self.assertRaises(protocol.Refused) as caught:
            protocol.check_message(self.frame(body))
        return caught.exception.reason

    def test_a_good_body_passes_and_is_rebuilt_field_by_field(self) -> None:
        body = good_body()
        checked = json.loads(protocol.check_message(self.frame(body)).text)
        self.assertEqual(checked["body"], body)

    def test_every_hostile_body_is_refused(self) -> None:
        body = good_body()
        row = body["rows"][1]
        bad: list[Any] = [
            dict(body, extra=1), {k: v for k, v in body.items() if k != "later"}, {k: v for k, v in body.items() if k != "pick"},
            dict(body, rows=[]), dict(body, rows=[body["rows"][0]] * 2), dict(body, rows=body["rows"] * 2),
            dict(body, rows=[dict(row, name="")]), dict(body, rows=[dict(row, summary="")]),
            dict(body, rows=[dict(row, summary="x" * 141)]), dict(body, rows=[dict(row, name="x" * 61)]),
            dict(body, rows=[dict(row, org="x" * 41)]), dict(body, rows=[dict(row, by="x" * 41)]),
            dict(body, rows=[dict(row, apply="https://hack.example/x")]),             # a link where a token goes
            dict(body, rows=[dict(row, details="https://hack.example/x")]),
            dict(body, rows=[dict(row, apply="g123")]), dict(body, rows=[dict(row, details=row["apply"])]),   # Details is Apply's
            dict(body, rows=[{k: v for k, v in row.items() if k != "apply"}]) if "host" in row else {},          # a host with no Apply
            dict(body, rows=[dict(row, url="https://hack.example/x")]), dict(body, rows=[dict(row, ref="bad ref")]),
            dict(body, rows=[dict(row, host="")]), dict(body, rows=[{k: v for k, v in row.items() if k != "ref"}]),
            dict(body, rows=[dict(row, sheet="s-000000000001")]), dict(body, rows=[dict(row, row="r-00000001")]),
            dict(body, later=[{"word": "never", "text": "x"}]), dict(body, later=body["later"] * 2),
            dict(body, pick={"days": [], "h24": False}), dict(body, rows="x"), [], None,
        ]
        for item in bad:
            if item == {}:
                continue
            with self.subTest(body=str(item)[:90]), self.assertRaises(protocol.Refused):
                protocol.check_message(self.frame(item))

    def test_a_card_with_only_a_name_is_fine(self) -> None:
        body = good_body()
        body["rows"] = [{"ref": "hk-" + "a" * 20, "name": "Tailspin Jam", "org": "", "by": ""}]
        protocol.check_message(self.frame(body))

    def test_hackathon_refs_only_for_a_hackathons_frame(self) -> None:
        message = json.loads(protocol.check_message(self.frame(good_body())).text)
        self.assertEqual(len(protocol.hackathon_refs(message)), 3)
        self.assertEqual(protocol.hackathon_refs(dict(message, kind="todos")), ())
        self.assertEqual(protocol.hackathon_refs(None), ())
        self.assertEqual(protocol.hackathon_refs({"kind": "hackathons", "body": 3}), ())


class RequestTests(unittest.TestCase):
    REF = CARDS[0].ref
    HACKS = {FRAME: tuple(c.ref for c in CARDS)}

    def check(self, kind: str, payload: dict, hacks=HACKS, known=(FRAME, "other"), next_up=None) -> protocol.Request:
        return protocol.check_request(kind, json.dumps(payload), set(known), next_up=next_up, hacks=hacks)

    def refused(self, kind: str, payload: dict, **kw) -> str:
        with self.assertRaises(protocol.Refused) as caught:
            self.check(kind, payload, **kw)
        return caught.exception.reason

    def test_the_kind_is_on_the_list(self) -> None:
        self.assertIn("hackathon", protocol.REQUEST_KINDS)
        self.assertEqual(protocol.kind_word("hackathon"), "hackathon")

    def test_not_for_me_names_a_frame_a_ref_and_the_one_key(self) -> None:
        found = self.check("hackathon", {"id": FRAME, "ref": self.REF, "key": "skip"})
        self.assertEqual((found.kind, found.frame_id, found.ref, found.key), ("hackathon", FRAME, self.REF, "skip"))

    def test_a_press_that_is_not_one_the_app_sent_is_refused(self) -> None:
        good = {"id": FRAME, "ref": self.REF, "key": "skip"}
        self.assertEqual(self.refused("hackathon", dict(good, id="other")), protocol.R_ID)            # another frame
        self.assertEqual(self.refused("hackathon", dict(good, id="nowhere")), protocol.R_ID)          # never sent
        self.assertEqual(self.refused("hackathon", dict(good, ref="hk-" + "0" * 20)), protocol.R_ID)  # not a card of it
        self.assertEqual(self.refused("hackathon", dict(good, ref="r-00000001")), protocol.R_ID)      # a row id is no ref
        self.assertEqual(self.refused("hackathon", good, hacks=None), protocol.R_ID)                  # no such frame at all
        self.assertEqual(self.refused("hackathon", dict(good, key="delete")), protocol.R_FIELD)
        self.assertEqual(self.refused("hackathon", dict(good, key="Skipped")), protocol.R_FIELD)
        self.assertEqual(self.refused("hackathon", {"id": FRAME, "ref": self.REF}), protocol.R_FIELD)
        for extra in ("url", "link", "status", "sheet", "row", "name", "value", "token"):
            self.assertEqual(self.refused("hackathon", dict(good, **{extra: "x"})), protocol.R_FIELD, extra)

    def test_a_later_press_on_a_card_is_the_same_later_request(self) -> None:
        found = self.check("later", {"id": FRAME, "ref": self.REF, "when": "tomorrow"})
        self.assertEqual((found.kind, found.frame_id, found.ref, found.when), ("later", FRAME, self.REF, "tomorrow"))
        found = self.check("later", {"id": FRAME, "ref": self.REF, "at": "2026-12-12T09:30"})
        self.assertEqual(found.at, "2026-12-12T09:30")
        good = {"id": FRAME, "ref": self.REF, "when": "tonight"}
        self.assertEqual(self.refused("later", dict(good, ref="hk-" + "0" * 20)), protocol.R_ID)
        self.assertEqual(self.refused("later", dict(good, id="other")), protocol.R_ID)
        self.assertEqual(self.refused("later", good, hacks=None), protocol.R_ID)
        self.assertEqual(self.refused("later", dict(good, when="soon")), protocol.R_FIELD)

    def test_a_card_has_no_schedule_and_a_next_up_row_is_unchanged(self) -> None:
        self.assertEqual(self.refused("schedule", {"id": FRAME, "ref": self.REF, "at": "2026-12-12T09:30"}), protocol.R_ID)
        self.assertEqual(self.refused("schedule", {"id": FRAME, "ref": self.REF, "slot": 0}), protocol.R_ID)
        rows = {"now-nu": {"nt-" + "a" * 32: 2}}
        found = self.check("later", {"id": "now-nu", "ref": "nt-" + "a" * 32, "when": "tonight"}, next_up=rows, known=("now-nu",))
        self.assertEqual(found.frame_id, "now-nu")
        self.assertEqual(self.refused("later", {"id": "now-nu", "ref": self.REF, "when": "tonight"}, next_up=rows, known=("now-nu",)),
                         protocol.R_ID)                                                  # a card's ref is not a NEXT UP row

    def test_the_bridge_hands_the_frames_cards_to_the_check(self) -> None:
        from briefing_reader.board.view import BoardBridge

        delivered: list[protocol.Request] = []
        bridge = BoardBridge(None, known=lambda: {FRAME}, deliver=delivered.append, hacks=lambda: self.HACKS)
        bridge.post("hackathon", json.dumps({"id": FRAME, "ref": self.REF, "key": "skip"}))
        bridge.post("hackathon", json.dumps({"id": FRAME, "ref": "hk-" + "0" * 20, "key": "skip"}))
        bridge.post("later", json.dumps({"id": FRAME, "ref": self.REF, "when": "tomorrow"}))
        bridge.post("later", json.dumps({"id": FRAME, "ref": "hk-" + "0" * 20, "when": "tomorrow"}))
        self.assertEqual([item.kind for item in delivered], ["hackathon", "later"])
        self.assertEqual(bridge.counts().get("accepted:hackathon"), 1)


class FakeNextUp:
    def __init__(self) -> None:
        self.laters: list[tuple[str, str, Any]] = []

    def later(self, ref: str, *, word: str = "", at: Any = None) -> Any:
        self.laters.append((ref, word, at))
        return SimpleNamespace(ok=True, text="Later: Tonight 7 PM", undo="u" + "a" * 12)

    def undo(self, token: str) -> bool:
        return False


class FakeHacks:
    def __init__(self) -> None:
        self.skipped: list[tuple[str, date]] = []
        self.undone: list[str] = []

    def skip(self, ref: str, today: date) -> Any:
        self.skipped.append((ref, today))
        return hackathons.Outcome(True, "Not for me: Contoso Build Night", "u" + "b" * 12)

    def undo(self, token: str) -> bool:
        self.undone.append(token)
        return True


class DeskTests(unittest.TestCase):
    """desk_ui's checks before anything is acted on: the frame is a Hackathons frame the app sent and the card or token is its own."""

    def setUp(self) -> None:
        self.opened: list[str] = []
        self.links = go_links.GoLinks()
        built, _ = build(links=self.links)
        self.rows = built.frame["body"]["rows"]
        todos = frames.from_todos([], [], frame_id="f-td", now=NOW, statuses={})
        messages = {FRAME: built.frame, "f-td": todos.frame, "f-tx": {"kind": "text", "body": {"text": "x"}}}
        self.hacks, self.next_up = FakeHacks(), FakeNextUp()
        self.toasts: list[tuple[str, str]] = []
        self.refreshed = 0
        host = SimpleNamespace(rundown=SimpleNamespace(open_link=self.open), hackathons=self.hacks, next_up=self.next_up)
        self.desk = SimpleNamespace(feed=SimpleNamespace(frame_message=messages.get), counts=Counter(), go_links=self.links, host=host,
                                    toast=lambda text, undo="": self.toasts.append((text, undo)), _now=lambda: datetime(2026, 12, 11, 9, 0),
                                    _refresh_now=self.refresh)
        self.desk._hack_card = lambda frame_id, ref: desk_ui.DeskController._hack_card(self.desk, frame_id, ref)  # noqa: SLF001
        self.desk._next_up_row = lambda frame_id, ref: desk_ui.DeskController._next_up_row(self.desk, frame_id, ref)  # noqa: SLF001
        self.desk._next_up_done = lambda word, outcome: desk_ui.DeskController._next_up_done(self.desk, word, outcome)  # noqa: SLF001

    def refresh(self) -> None:
        self.refreshed += 1

    def open(self, link: str) -> bool:
        self.opened.append(link)
        return True

    def go(self, frame_id: str, token: str) -> None:
        desk_ui.DeskController._on_go_item(self.desk, frame_id, token)  # noqa: SLF001

    def test_apply_and_details_open_their_own_links_only(self) -> None:
        self.go(FRAME, self.rows[1]["apply"])
        self.go(FRAME, self.rows[1]["details"])
        self.assertEqual(self.opened, [FABRIKAM, CONTOSO])
        self.assertEqual(self.desk.counts["go_item:opened"], 2)

    def test_a_token_the_frame_does_not_carry_or_on_another_frame_opens_nothing(self) -> None:
        other = self.links.token_for("https://example.org/another")
        self.go(FRAME, other)                                                         # in the table, not on the frame
        self.go("f-td", self.rows[0]["apply"])                                        # a to-do frame
        self.go("f-tx", self.rows[0]["apply"])
        self.go("f-none", self.rows[0]["apply"])
        self.go(FRAME, "g" + "0" * 20)
        self.go(FRAME, "https://hack.contoso.example/hack-one")
        self.assertEqual(self.opened, [])
        self.assertEqual(self.desk.counts["go_item:none"], 6)

    def test_not_for_me_goes_to_the_hackathons_controller_with_the_ref_and_says_so_in_a_toast_with_its_undo(self) -> None:
        desk_ui.DeskController._on_hackathon(self.desk, FRAME, self.rows[0]["ref"], "skip")  # noqa: SLF001
        self.assertEqual(self.hacks.skipped, [(self.rows[0]["ref"], date(2026, 12, 11))])
        self.assertEqual(self.toasts, [("Not for me: Contoso Build Night", "u" + "b" * 12)])
        self.assertEqual((self.desk.counts["hackathon:taken"], self.refreshed), (1, 1))

    def test_not_for_me_for_anything_that_is_not_a_card_of_that_frame_does_nothing(self) -> None:
        for frame_id, ref, key in ((FRAME, "hk-" + "0" * 20, "skip"), ("f-td", self.rows[0]["ref"], "skip"),
                                   ("f-none", self.rows[0]["ref"], "skip"), (FRAME, self.rows[0]["ref"], "delete")):
            desk_ui.DeskController._on_hackathon(self.desk, frame_id, ref, key)  # noqa: SLF001
        self.assertEqual((self.hacks.skipped, self.toasts), ([], []))
        self.assertEqual(self.desk.counts["hackathon:refused"], 4)
        self.desk.host.hackathons = None
        desk_ui.DeskController._on_hackathon(self.desk, FRAME, self.rows[0]["ref"], "skip")  # noqa: SLF001
        self.assertEqual(self.desk.counts["hackathon:refused"], 5)

    def test_later_on_a_card_is_nexts_up_own_later_and_never_for_another_ref(self) -> None:
        desk_ui.DeskController._on_later(self.desk, FRAME, self.rows[0]["ref"], "tonight", "")  # noqa: SLF001
        self.assertEqual(self.next_up.laters, [(self.rows[0]["ref"], "tonight", None)])
        self.assertEqual(self.toasts, [("Later: Tonight 7 PM", "u" + "a" * 12)])
        desk_ui.DeskController._on_later(self.desk, FRAME, "hk-" + "0" * 20, "tonight", "")  # noqa: SLF001
        desk_ui.DeskController._on_later(self.desk, "f-td", self.rows[0]["ref"], "tonight", "")  # noqa: SLF001
        self.assertEqual(len(self.next_up.laters), 1)
        self.assertEqual(self.desk.counts["later:refused"], 2)

    def test_the_toasts_undo_reaches_the_hackathons_controller_when_next_up_does_not_know_the_token(self) -> None:
        desk_ui.DeskController._on_next_undo(self.desk, "u" + "b" * 12)  # noqa: SLF001
        self.assertEqual(self.hacks.undone, ["u" + "b" * 12])
        self.assertEqual((self.desk.counts["next_undo:taken"], self.refreshed), (1, 1))


class NowSourceTests(unittest.TestCase):
    """canvas_now's source: the frame is offered while a card is open, and not otherwise."""

    def source(self, view: hackathons.View, plan: Any = "plan") -> Any:
        from briefing_reader import canvas_now

        plan = next_up_time.Plan(None, NOW) if plan == "plan" else plan
        hacks = SimpleNamespace(view=lambda plan_, today: view, invalidate=lambda: None)
        next_up = SimpleNamespace(plan=lambda hour24=False: plan)
        links = go_links.GoLinks()
        here = SimpleNamespace(host=SimpleNamespace(hackathons=hacks, next_up=next_up), desk=SimpleNamespace(go_links=links),
                               _hour24=lambda: False)
        return canvas_now.NowController._hackathons(here)  # noqa: SLF001

    def test_the_frame_is_offered_only_while_a_card_is_open(self) -> None:
        self.assertIsNone(self.source(hackathons.View()))
        build_it = self.source(hackathons.View(tuple(CARDS), 3, 0))
        built = build_it("now-hk")
        self.assertEqual(built.frame["kind"], "hackathons")
        self.assertEqual(len(built.frame["body"]["rows"]), 3)

    def test_no_later_words_no_frame(self) -> None:
        self.assertIsNone(self.source(hackathons.View(tuple(CARDS), 3, 0), plan=None))

    def test_a_host_without_the_controller_has_no_frame(self) -> None:
        from briefing_reader import canvas_now

        here = types.SimpleNamespace(host=types.SimpleNamespace(), desk=types.SimpleNamespace())
        self.assertIsNone(canvas_now.NowController._hackathons(here))  # noqa: SLF001

    def test_the_source_sits_after_next_up_and_before_agents(self) -> None:
        from briefing_reader import canvas_now

        order = canvas_now.SOURCES
        self.assertEqual((order.index("todos") + 1, order.index("agents") - 1), (order.index("hackathons"),) * 2)


if __name__ == "__main__":
    unittest.main()
