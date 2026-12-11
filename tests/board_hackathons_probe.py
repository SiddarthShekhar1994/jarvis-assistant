"""The HACKATHONS frame in the real canvas page (the "Next up" plan, part 6), run by tests/board_probe.py's "hackathons" case (started
by tests.test_board_lockdown._run, so QtWebEngine never starts inside the shared unittest process). Every name is invented
(Contoso, Fabrikam, Northwind, Adatum, Tailspin, Harbor Lights): nothing real is read, run or sent.

The frame is made by the app's own builder, briefing_reader.board.frames.from_hackathons (tested on its own in
tests/test_hackathons_frame.py), next to a NEXT UP frame, so the pair is tested together: what Python makes is what the page draws.
``hackathons_case`` draws three cards (one with no summary, one whose Apply is a separate link, one whose Link is Apply too), measures
every text box of every card (no two may cross), looks for a link in the DOM (there must be none), presses every button with a real
mouse click and a real key (a script's click is dropped), walks the cards with the Tab key, and with JARVIS_PROBE_STILLS set saves the
still of the 1440 x 900 window (part6).
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Any

from briefing_reader import hackathons, next_up_time
from briefing_reader.board import frames, protocol
from briefing_reader.board.frames import NextUpItem
from briefing_reader.go_links import GoLinks, TodoGo
from briefing_reader.rundown import RundownItem
from briefing_reader.todo_notion import NotionTodo

SIZE = (1440, 900)
NOW = datetime(2026, 12, 10, 9, 15)
TODAY = NOW.date()
SITE = "https://hack.example.org/"


def card(name: str, organizer: str, deadline: date | None, summary: str, link: str, apply: str = "", index: int = 0) -> hackathons.Card:
    return hackathons.Card(hackathons.ref_of("sheet", f"row-{index}"), name, organizer, deadline, summary, link, apply,
                           "sheet", f"row-{index}", "status")


CARDS = [
    card("Harbor Lights Hack Night", "Contoso Labs", date(2026, 12, 12),
         "A 24-hour build sprint on civic data, in teams of four, with a travel prize for the winning team.",
         SITE + "harbor", SITE + "harbor/register", 0),
    card("Northwind Climate Jam", "Northwind Foundation", date(2026, 12, 20), "", SITE + "northwind", "", 1),
    card("Tailspin Open Data Weekend", "Tailspin Civic", None,
         "Online, two days, any open dataset; the theme is public transport.", SITE + "tailspin", "", 2),
]

CARDS_LOOK = r"""JSON.stringify((function () {
  function box(node) { var r = node.getBoundingClientRect(); return [Math.round(r.left * 10) / 10, Math.round(r.top * 10) / 10,
                                                                    Math.round(r.width * 10) / 10, Math.round(r.height * 10) / 10]; }
  var cards = Array.prototype.map.call(document.querySelectorAll('.hk-card'), function (node) {
    var texts = [];
    Array.prototype.forEach.call(node.querySelectorAll('.hk-name, .hk-org, .hk-by, .hk-host, .hk-sum'), function (n) {
      texts.push({text: n.textContent, cls: n.className, box: box(n)});
    });
    var buttons = Array.prototype.map.call(node.querySelectorAll('button'), function (b) {
      return {text: b.textContent, cls: b.className, id: b.id, tab: b.tabIndex, label: b.getAttribute('aria-labelledby'),
              popup: b.getAttribute('aria-haspopup'), box: box(b), disabled: b.disabled};
    });
    return {name: (node.querySelector('.hk-name') || {}).textContent, texts: texts, buttons: buttons, box: box(node),
            summary: node.querySelector('.hk-sum') ? node.querySelector('.hk-sum').textContent : null,
            by: node.querySelector('.hk-by') ? node.querySelector('.hk-by').textContent : null,
            html: node.outerHTML};
  });
  var frame = document.querySelector('.hk-card') ? document.querySelector('.hk-card').parentNode : null;
  var holder = frame && frame.closest ? frame.closest('.frame, .f-frame, [data-id]') : null;
  return {cards: cards, title: holder ? (holder.querySelector('.f-title, .f-head') || {}).textContent : null,
          viewport: [window.innerWidth, window.innerHeight]};
})())"""

MOVING = r"""JSON.stringify((function () {
  var moving = [];
  Array.prototype.forEach.call(document.querySelectorAll('.hk-card, .hk-card *'), function (node) {
    var anims = node.getAnimations ? node.getAnimations().filter(function (a) { return a.playState === 'running'; }) : [];
    if (anims.length) { moving.push(node.className + ':' + (anims[0].animationName || 'transition')); }
  });
  return {moving: moving, off: document.documentElement.classList.contains('motion-off')};
})())"""

POP = r"""JSON.stringify((function () {
  var pop = document.querySelector('.td-pop');
  if (!pop) { return null; }
  var active = document.activeElement;
  return {head: pop.querySelector('.td-pop-h').textContent,
          items: Array.from(pop.querySelectorAll('.td-slot')).map(function (b) { return b.firstChild.textContent; }),
          focus_in: pop.contains(active)};
})())"""


def crossings(texts: list[dict[str, Any]]) -> list[list[str]]:
    """Every pair of drawn boxes whose boxes cross by more than a pixel each way."""
    found: list[list[str]] = []
    for index, first in enumerate(texts):
        for second in texts[index + 1:]:
            ax, ay, aw, ah = first["box"]
            bx, by, bw, bh = second["box"]
            if min(ax + aw, bx + bw) - max(ax, bx) > 1 and min(ay + ah, by + bh) - max(ay, by) > 1:
                found.append([first["text"], second["text"]])
    return found


def hackathons_case(make: Any, wait_until: Any, pump: Any, main_world: Any, settle_end: Any) -> dict[str, Any]:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from tests.board_probe import _canvas2_put, _canvas2_start

    report: dict[str, Any] = {}
    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    store = next_up_time.LaterStore(tmp.name)
    links = GoLinks()
    mail = "https://mail.google.com/mail/u/0/#all/abc123"
    go = TodoGo(links, [RundownItem(key="k1", title="Fill the Harbor Lights survey", why="Survey link from the Harbor Lights mail.",
                                    link=mail)])
    rows = [NotionTodo("0123456789abcdef0123456789abcdef", "Adatum online assessment", "Not started", date(2026, 12, 12), "",
                       kind="Homework"),
            NotionTodo("fedcba9876543210fedcba9876543210", "Fill the Harbor Lights survey", "Not started", date(2026, 12, 11), "",
                       kind="Homework")]
    brief = [NextUpItem(title="Prepare the Contoso demo", key="c1", why="Demo on Friday.", when="Fri",
                        link="https://example.org/demo", acts=("review",), token="0a1b2c3d", due=date(2026, 12, 11))]
    plan = next_up_time.Plan(store, NOW, events=[], card_state=lambda _card: "")
    next_up = frames.from_todos([], [], frame_id="nu1", now=NOW, notion=rows, go=go, briefing=brief, next_up=True, plan=plan)
    built = frames.from_hackathons(CARDS, total=3, later=1, frame_id="hk1", today=TODAY, plan=plan, token=links.token_for)
    hack = dict(built.frame, changed=False)
    report["frame_body_keys"] = sorted(hack["body"])
    report["frame_title"] = hack["title"]
    report["frame_meta"] = hack.get("meta", "")
    report["protocol"] = bool(protocol.check_message(hack).text)
    report["tokens"] = {row["name"]: [row.get("apply", ""), row.get("details", "")] for row in hack["body"]["rows"]}
    report["refs"] = [row["ref"] for row in hack["body"]["rows"]]

    host, board = _canvas2_start(make, wait_until, pump, SIZE)
    report["ready"] = board.is_ready()
    board.set_motion("lively")
    asked: dict[str, list[Any]] = {"go": [], "later": [], "hack": [], "other": []}
    board.goItemRequested.connect(lambda frame_id, token: asked["go"].append([frame_id, token]))
    board.laterRequested.connect(lambda frame_id, ref, word, at_: asked["later"].append([frame_id, ref, word, at_]))
    board.hackathonRequested.connect(lambda frame_id, ref, key: asked["hack"].append([frame_id, ref, key]))
    board.scheduleRequested.connect(lambda *args: asked["other"].append("schedule"))
    board.todoRequested.connect(lambda *args: asked["other"].append("todo"))
    stills = os.environ.get("JARVIS_PROBE_STILLS", "")

    def still(name: str) -> None:
        if stills:
            Path(stills).mkdir(parents=True, exist_ok=True)
            host.grab().save(str(Path(stills) / f"{name}.png"))

    def page(source: str) -> Any:
        return json.loads(main_world(board, "JSON.stringify((function () { %s })())" % source) or "null")

    def look() -> dict[str, Any]:
        return json.loads(main_world(board, CARDS_LOOK) or "null") or {}

    def centre(selector: str, index: int = 0) -> QPoint:
        page("var n = document.querySelectorAll(%s)[%d]; n.scrollIntoView({block: 'center'}); return 1;" % (json.dumps(selector), index))
        pump(0.15)
        at_ = page("var r = document.querySelectorAll(%s)[%d].getBoundingClientRect(); return {x: r.left + r.width / 2, "
                   "y: r.top + r.height / 2};" % (json.dumps(selector), index))
        return QPoint(int(at_["x"]), int(at_["y"]))

    def click(selector: str, index: int = 0) -> None:
        QTest.mouseClick(board.web_view().focusProxy(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         centre(selector, index))
        pump(0.4)

    def key(selector: str, which: Any, index: int = 0) -> None:
        main_world(board, "document.querySelectorAll(%s)[%d].focus(); 1" % (json.dumps(selector), index))
        pump(0.15)
        QTest.keyClick(board.web_view().focusProxy(), which)
        pump(0.4)

    def click_pop(text: str) -> None:
        box = page("var r = Array.from(document.querySelectorAll('.td-pop .td-slot')).find(function (x) { return "
                   "x.textContent.indexOf(%s) >= 0; }).getBoundingClientRect(); return {x: r.left + r.width / 2, "
                   "y: r.top + r.height / 2};" % json.dumps(text))
        QTest.mouseClick(board.web_view().focusProxy(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(int(box["x"]), int(box["y"])))
        pump(0.4)

    def away() -> None:
        main_world(board, "document.activeElement && document.activeElement.blur && document.activeElement.blur(); 1")
        QTest.mouseMove(board.web_view().focusProxy(), QPoint(40, 700))
        pump(0.4)

    def mark_cleared() -> None:
        for each in asked.values():
            del each[:]

    # 1. the frame draws: three cards, the NEXT UP frame beside it
    _canvas2_put(board, [dict(next_up.frame, changed=False), hack])
    pump(2.2)
    away()
    first = look()
    report["look"] = {"title": first.get("title"), "viewport": first.get("viewport"),
                      "cards": [{key: value for key, value in one.items() if key not in ("html", "texts")} for one in first["cards"]]}
    report["names"] = [one["name"] for one in first["cards"]]
    report["button_words"] = [[button["text"] for button in one["buttons"]] for one in first["cards"]]
    report["summaries"] = [one["summary"] for one in first["cards"]]
    report["bys"] = [one["by"] for one in first["cards"]]
    report["hosts"] = [[text["text"] for text in one["texts"] if "hk-host" in text["cls"]] for one in first["cards"]]
    report["labels"] = [[button["label"] for button in one["buttons"]] for one in first["cards"]]
    report["crossings"] = [crossings(one["texts"] + [{"text": b["text"], "box": b["box"]} for b in one["buttons"]])
                           for one in first["cards"]]
    report["card_crossings"] = crossings([{"text": one["name"], "box": one["box"]} for one in first["cards"]])
    report["inside"] = [all(0 <= box[0] and box[0] + box[2] <= first["viewport"][0] for box in
                            [text["box"] for text in one["texts"]] + [b["box"] for b in one["buttons"]]) for one in first["cards"]]
    report["no_url"] = [one["html"] for one in first["cards"] if "http" in one["html"] or "://" in one["html"] or "href" in one["html"]]
    report["page_urls"] = page("var out = []; Array.prototype.forEach.call(document.querySelectorAll('.hk-card *'), function (n) "
                               "{ Array.prototype.forEach.call(n.attributes, function (a) { if (/https?:|\\/\\//.test(a.value)) "
                               "{ out.push(a.name); } }); }); return out;")
    report["tab_indexes"] = [[button["tab"] for button in one["buttons"]] for one in first["cards"]]
    report["moving_lively"] = json.loads(main_world(board, MOVING))
    still("part6")

    # 2. a script's click is dropped
    mark_cleared()
    main_world(board, "Array.prototype.forEach.call(document.querySelectorAll('.hk-btn'), function (b) { b.click(); }); 1")
    pump(0.4)
    report["script_click"] = {key: list(value) for key, value in asked.items()}
    away()

    # 3. real clicks: Apply and Details (card 0), Apply only (card 1), Not for me (card 2), Later (card 1)
    mark_cleared()
    click(".hk-apply", 0)
    report["apply_click"] = [list(item) for item in asked["go"]]
    away()
    mark_cleared()
    click(".hk-details", 0)
    report["details_click"] = [list(item) for item in asked["go"]]
    away()
    mark_cleared()
    click(".hk-apply", 1)
    report["apply_only_click"] = [list(item) for item in asked["go"]]
    away()
    pump(1.0)
    mark_cleared()
    click(".hk-later", 1)
    report["later_pop"] = json.loads(main_world(board, POP) or "null")
    still("part6-later")
    click_pop("Tomorrow")
    report["later_click"] = [list(item) for item in asked["later"]]
    report["pop_after"] = json.loads(main_world(board, POP) or "null")
    away()
    mark_cleared()
    click(".hk-skip", 2)
    report["skip_click"] = [list(item) for item in asked["hack"]]
    away()
    report["others_after_clicks"] = list(asked["other"])

    # 4. by keyboard: Enter on Details, Space on Not for me, Enter on Later opens the choices (focus inside), Escape closes
    pump(1.2)
    mark_cleared()
    key(".hk-details", Qt.Key.Key_Return, 0)
    report["key_details"] = [list(item) for item in asked["go"]]
    pump(1.0)
    mark_cleared()
    key(".hk-skip", Qt.Key.Key_Space, 0)
    report["key_skip"] = [list(item) for item in asked["hack"]]
    pump(1.0)
    mark_cleared()
    key(".hk-later", Qt.Key.Key_Return, 0)
    report["key_later_pop"] = json.loads(main_world(board, POP) or "null")
    QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Escape)
    pump(0.4)
    report["key_later_closed"] = json.loads(main_world(board, POP) or "null")

    # 5. Tab walks every button of every card, in order
    away()
    main_world(board, "document.querySelectorAll('.hk-btn')[0].focus(); 1")
    pump(0.2)
    walked = [page("return document.activeElement.id;")]
    for _ in range(9):
        QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Tab)
        pump(0.12)
        walked.append(page("return document.activeElement.id;"))
    report["walked"] = walked
    report["button_ids"] = page("return Array.prototype.map.call(document.querySelectorAll('.hk-btn'), function (b) { return b.id; });")
    report["focus_visible_box"] = page("var r = document.activeElement.getBoundingClientRect(); return [r.width > 0, r.height > 0];")

    # 6. motion off: the cards at rest
    board.set_motion("off")
    pump(0.5)
    report["moving_off"] = json.loads(main_world(board, MOVING))
    board.set_motion("lively")
    return report
