"""The WEEK IN REVIEW frame in the real canvas page (weekly review part 3), run by tests/board_probe.py's "review" case (started by
tests.test_board_lockdown._run, so QtWebEngine never starts inside the shared unittest process). Every name is invented (Contoso,
Fabrikam, Northwind, Adatum, Tailspin): nothing real is read, run or sent.

The frame is made by the app's own builder, briefing_reader.board.frames.from_review (tested on its own in tests/test_week_review_frame.py)
from a weekly_review.Review, with a NEXT UP frame beside it in a resting group, as the Now group sends them. ``review_case`` draws it,
measures every text and button of the strip and of both columns (no two may cross), looks for a link in the DOM (there must be none),
presses every button with a real mouse click and a real key (a script's click is dropped), walks the Schedule popover, and with
JARVIS_PROBE_STILLS set saves the still of the 1440 x 900 window (frame) and of the open popover (popover).
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from briefing_reader import day_strip, next_up_time, weekly_review
from briefing_reader.board import frames, protocol
from briefing_reader.board.frames import NextUpItem
from briefing_reader.gcal import EventBrief
from briefing_reader.go_links import GoLinks, TodoGo
from briefing_reader.rundown import RundownItem
from briefing_reader.todo_notion import NotionTodo

SIZE = (1440, 900)
NOW = datetime(2026, 12, 13, 18, 0)                 # a Sunday evening, a wall time in the calendar's zone
MONDAY = date(2026, 12, 14)
REF_A, REF_B, REF_C = "nt-" + "0123456789abcdef" * 2, "nt-" + "fedcba9876543210" * 2, "dl-0123456789ab"


def review(partial: bool = False) -> weekly_review.Review:
    """The review the mock shows: 29 hours booked (8.5 meetings, 13 classes, 4.5 Jarvis blocks, 3 other), 12 done, 3 slipped (two career),
    next week 14 events with two blocks suggested."""
    slipped = (
        weekly_review.SlippedRow(REF_A, "Contoso online assessment", date(2026, 12, 11), weekly_review.ROW_TODO, True,
                                 "https://mail.google.com/mail/u/0/#all/abc123"),
        weekly_review.SlippedRow(REF_B, "Fabrikam application form", date(2026, 12, 12), weekly_review.ROW_TODO, True,
                                 "https://example.org/fabrikam"),
        weekly_review.SlippedRow(REF_C, "Statistics problem set 6", date(2026, 12, 10), weekly_review.ROW_DEADLINE, False, ""),
    )
    suggested = (day_strip.Suggestion(REF_A, "Contoso online assessment", "", datetime(2026, 12, 14, 16, 0), 60),
                 day_strip.Suggestion(REF_C, "Statistics problem set 6", "", datetime(2026, 12, 16, 19, 0), 60))
    return weekly_review.Review(
        MONDAY - timedelta(days=7), MONDAY - timedelta(days=1), partial, meetings_min=510, blocks_min=270, classes_min=780,
        other_min=180, done_ticks=5, done_cards=4, done_own=3, slipped=slipped, next_start=MONDAY, next_events=14, next_due=4,
        busiest_day=date(2026, 12, 16), busiest_min=420, free_min=1260, suggested=suggested)


def events() -> list[EventBrief]:
    """Next week's calendar (invented): Monday morning to 4 PM and Tuesday to 10 AM are taken, so the free times are the mock's."""
    def busy(day: int, first: int, last: int) -> EventBrief:
        return EventBrief(event_id=f"e{day}{first}", calendar_id="primary", title="Class", start=datetime(2026, 12, day, first),
                          end=datetime(2026, 12, day, last))
    return [busy(14, 8, 16), busy(15, 8, 10), busy(16, 8, 14)]


CARD_LOOK = r"""JSON.stringify((function () {
  function box(node) { var r = node.getBoundingClientRect(); return [Math.round(r.left * 10) / 10, Math.round(r.top * 10) / 10,
                                                                    Math.round(r.width * 10) / 10, Math.round(r.height * 10) / 10]; }
  var frame = document.querySelector('.rv-stats') ? document.querySelector('.rv-stats').closest('.frame') : null;
  if (!frame) { return null; }
  var texts = [];
  Array.prototype.forEach.call(frame.querySelectorAll('.rv-label, .rv-num, .rv-unit, .rv-bar-name, .rv-bar-val, .rv-line, .rv-note, '
      + '.rv-h, .rv-count, .rv-btn, .rv-block, .rv-empty, .td-text, .td-meta, .td-go'), function (n) {
    if (n.closest('.td-tools') && getComputedStyle(n.closest('.td-tools')).opacity === '0') { return; }
    texts.push({text: n.textContent, cls: n.className, box: box(n)});
  });
  return {
    frame: box(frame), title: (frame.querySelector('.f-title') || {}).textContent, meta: (frame.querySelector('.f-meta') || {}).textContent,
    stats: Array.prototype.map.call(frame.querySelectorAll('.rv-stat'), function (s) {
      return {key: s.className, label: s.querySelector('.rv-label').textContent, num: (s.querySelector('.rv-num') || {}).textContent,
              unit: (s.querySelector('.rv-unit') || {}).textContent, note: (s.querySelector('.rv-note') || {}).textContent,
              bars: Array.prototype.map.call(s.querySelectorAll('.rv-bar'), function (b) { return b.textContent; }),
              lines: Array.prototype.map.call(s.querySelectorAll('.rv-line'), function (b) { return b.textContent; }), box: box(s)};
    }),
    rows: Array.prototype.map.call(frame.querySelectorAll('.rv-row'), function (r) {
      return {text: r.querySelector('.td-text span').textContent, sum: (r.querySelector('.td-sum') || {}).textContent || '',
              meta: r.querySelector('.td-meta').textContent, cls: r.className,
              tools: Array.prototype.map.call(r.querySelectorAll('.td-tool'), function (b) { return b.textContent; }),
              go: !!r.querySelector('.td-go'), box: box(r)};
    }),
    heads: Array.prototype.map.call(frame.querySelectorAll('.rv-head'), function (h) {
      return {title: h.querySelector('.rv-h').textContent, count: (h.querySelector('.rv-count') || {}).textContent || '',
              buttons: Array.prototype.map.call(h.querySelectorAll('button'), function (b) { return b.textContent; })};
    }),
    blocks: Array.prototype.map.call(frame.querySelectorAll('.rv-block'), function (b) { return {text: b.textContent, cls: b.className}; }),
    notes: Array.prototype.map.call(frame.querySelectorAll('.rv-note, .rv-empty'), function (b) { return b.textContent; }),
    texts: texts, viewport: [window.innerWidth, window.innerHeight],
    cols: Array.prototype.map.call(frame.querySelectorAll('.rv-sec'), function (s) { return box(s); }),
    scroll: [frame.querySelector('.f-body').scrollHeight, frame.querySelector('.f-body').clientHeight]
  };
})())"""

POP = r"""JSON.stringify((function () {
  var pop = document.querySelector('.td-pop');
  if (!pop) { return null; }
  var active = document.activeElement;
  return {head: pop.querySelector('.td-pop-h').textContent,
          items: Array.from(pop.querySelectorAll('.td-slot')).map(function (b) { return b.firstChild.textContent; }),
          focus_in: pop.contains(active)};
})())"""

TOAST = r"""JSON.stringify((function () {
  var toast = document.querySelector('.td-toast');
  return toast ? {text: toast.querySelector('.td-toast-text').textContent, undo: !!toast.querySelector('.td-toast-undo')} : null;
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


def put_rest(board: Any, frame_list: list[dict[str, Any]], group: str = "g1") -> None:
    """The Now group as the app sends it: a resting group (its frames in even rows), its head "Now"."""
    board.apply({"type": "group", "id": group, "time": "", "topic": "Now", "frames": [], "older": False, "rest": True})
    for frame in frame_list:
        board.apply(dict(frame, group=group))
    board.apply({"type": "group", "id": group, "time": "", "topic": "Now", "frames": [frame["id"] for frame in frame_list],
                 "older": False, "rest": True})
    board.apply({"type": "bar", "frames": len(frame_list), "waits": 0, "pinned": 0, "compact": False})
    board.apply({"type": "desk", "state": "enter"})


def review_case(make: Any, wait_until: Any, pump: Any, main_world: Any, settle_end: Any) -> dict[str, Any]:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from tests.board_probe import _canvas2_start

    report: dict[str, Any] = {}
    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    store = next_up_time.LaterStore(tmp.name)
    links = GoLinks()
    go = TodoGo(links, [RundownItem(key="k1", title="Fill the Northwind survey", why="Survey link from the Northwind mail.",
                                    link="https://mail.google.com/mail/u/0/#all/abc123")])
    rows = [NotionTodo("0123456789abcdef0123456789abcdef", "Adatum online assessment", "Not started", date(2026, 12, 16), "",
                       kind="Homework")]
    brief = [NextUpItem(title="Prepare the Contoso demo", key="c1", why="Demo on Friday.", when="Fri",
                        link="https://example.org/demo", acts=("review",), token="0a1b2c3d", due=date(2026, 12, 15))]
    plan = next_up_time.Plan(store, NOW, events=[], card_state=lambda _card: "")
    next_up = frames.from_todos([], [], frame_id="nu1", now=NOW, notion=rows, go=go, briefing=brief, next_up=True, plan=plan)
    built = frames.from_review(review(), NOW, frame_id="rv1", plan=plan, events=events(), token=links.token_for)
    frame = dict(built.frame, changed=False)
    report["frame_body_keys"] = sorted(frame["body"])
    report["frame_title"], report["frame_meta"] = frame["title"], frame["meta"]
    report["protocol"] = bool(protocol.check_message(frame).text)
    report["refs"] = protocol.review_refs(frame)
    report["slots"] = {row["ref"]: [slot["text"] for slot in row.get("slots", [])] for row in frame["body"]["slipped"]["rows"]}
    partial = frames.from_review(review(partial=True), NOW, frame_id="rv1", plan=plan, events=events(), token=links.token_for)
    report["partial_meta"] = partial.frame["meta"]

    host, board = _canvas2_start(make, wait_until, pump, SIZE)
    report["ready"] = board.is_ready()
    board.set_motion("lively")
    asked: dict[str, list[Any]] = {"review": [], "schedule": [], "go": [], "later": [], "other": []}
    board.reviewRequested.connect(lambda frame_id, key, ref, refs: asked["review"].append([frame_id, key, ref, list(refs)]))
    board.scheduleRequested.connect(lambda frame_id, ref, slot, at_: asked["schedule"].append([frame_id, ref, slot, at_]))
    board.goItemRequested.connect(lambda frame_id, token: asked["go"].append([frame_id, token]))
    board.laterRequested.connect(lambda *args: asked["later"].append("later"))
    board.todoRequested.connect(lambda *args: asked["other"].append("todo"))
    stills = os.environ.get("JARVIS_PROBE_STILLS", "")

    def still(name: str) -> None:
        if stills:
            Path(stills).mkdir(parents=True, exist_ok=True)
            host.grab().save(str(Path(stills) / f"{name}.png"))

    def page(source: str) -> Any:
        return json.loads(main_world(board, "JSON.stringify((function () { %s })())" % source) or "null")

    def look() -> dict[str, Any]:
        return json.loads(main_world(board, CARD_LOOK) or "null") or {}

    def centre(selector: str, index: int = 0) -> QPoint:
        page("var n = document.querySelectorAll(%s)[%d]; n.scrollIntoView({block: 'center'}); return 1;" % (json.dumps(selector), index))
        pump(0.15)
        at_ = page("var r = document.querySelectorAll(%s)[%d].getBoundingClientRect(); return {x: r.left + r.width / 2, "
                   "y: r.top + r.height / 2};" % (json.dumps(selector), index))
        return QPoint(int(at_["x"]), int(at_["y"]))

    def hover_row(index: int) -> None:
        QTest.mouseMove(board.web_view().focusProxy(), centre(".rv-row", index))
        pump(0.4)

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
        QTest.mouseMove(board.web_view().focusProxy(), QPoint(40, 880))
        pump(0.4)

    def mark_cleared() -> None:
        for each in asked.values():
            del each[:]

    # 1. the frame draws, the NEXT UP frame beside it
    put_rest(board, [frame, dict(next_up.frame, changed=False)])
    pump(2.4)
    away()
    report["page_counts"] = page("return board.counts();")
    first = look()
    if not first:
        return report
    report["look"] = {key: value for key, value in first.items() if key not in ("texts",)}
    report["crossings"] = crossings(first.get("texts", []))
    report["inside"] = all(0 <= text["box"][0] and text["box"][0] + text["box"][2] <= first["viewport"][0]
                           for text in first.get("texts", []))
    report["page_urls"] = page("var out = []; Array.prototype.forEach.call(document.querySelectorAll('.rv-stats, .rv-cols'), function (r) { "
                               "Array.prototype.forEach.call(r.querySelectorAll('*'), function (n) { Array.prototype.forEach.call(n.attributes, "
                               "function (a) { if (/https?:|\\/\\//.test(a.value)) { out.push(a.name); } }); }); }); return out;")
    report["boxes"] = page("return document.querySelectorAll('.td-box').length;")
    still("frame")

    # 2. a script's click is dropped
    mark_cleared()
    main_world(board, "Array.prototype.forEach.call(document.querySelectorAll('.rv-btn, .rv-carry'), function (b) { b.click(); }); 1")
    pump(0.4)
    report["script_click"] = {key: list(value) for key, value in asked.items()}
    away()

    # 3. real clicks
    mark_cleared()
    hover_row(0)
    report["tools_on_hover"] = page("return Array.prototype.map.call(document.querySelectorAll('.rv-row')[0].querySelectorAll('.td-tool'), "
                                    "function (b) { return [b.textContent, getComputedStyle(b.parentNode).opacity]; });")
    click(".rv-carry", 0)
    report["carry_click"] = [list(item) for item in asked["review"]]
    away()
    mark_cleared()
    click(".rv-all", 0)
    report["carry_all_click"] = [list(item) for item in asked["review"]]
    away()
    mark_cleared()
    click(".rv-keep", 0)
    report["keep_click"] = [list(item) for item in asked["review"]]
    away()
    mark_cleared()
    click(".rv-week", 0)
    report["open_week_click"] = [list(item) for item in asked["review"]]
    away()
    mark_cleared()
    hover_row(0)
    click(".rv-row .td-go", 0)
    report["go_click"] = [list(item) for item in asked["go"]]
    away()
    pump(0.6)
    # the Schedule popover of the second row: its words, the free times from Monday, a click on one
    mark_cleared()
    hover_row(1)
    click(".rv-sched", 1)
    report["pop"] = json.loads(main_world(board, POP) or "null")
    still("popover")
    click_pop("Tue")
    report["schedule_click"] = [list(item) for item in asked["schedule"]]
    report["pop_after"] = json.loads(main_world(board, POP) or "null")
    away()
    # the picker offers next week's days only
    mark_cleared()
    hover_row(1)
    click(".rv-sched", 1)
    click_pop("Pick")
    report["pick_days"] = page("return Array.prototype.map.call(document.querySelectorAll('.td-pop .td-day'), function (b) { return b.textContent; });")
    QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Escape)
    pump(0.4)
    away()

    # 4. by keyboard: Enter on Keep, Space on Open next week, Enter on a row's Carry
    pump(1.0)
    mark_cleared()
    key(".rv-keep", Qt.Key.Key_Return, 0)
    report["key_keep"] = [list(item) for item in asked["review"]]
    pump(0.8)
    mark_cleared()
    key(".rv-week", Qt.Key.Key_Space, 0)
    report["key_week"] = [list(item) for item in asked["review"]]
    pump(0.8)
    mark_cleared()
    key(".rv-carry", Qt.Key.Key_Return, 2)
    report["key_carry"] = [list(item) for item in asked["review"]]
    report["others_after"] = {"later": list(asked["later"]), "other": list(asked["other"])}

    # 5. Tab walks the head buttons and the rows' buttons
    away()
    main_world(board, "document.querySelectorAll('.rv-all')[0].focus(); 1")
    pump(0.2)
    walked = [page("return document.activeElement.className;")]
    for _ in range(6):
        QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Tab)
        pump(0.12)
        walked.append(page("return document.activeElement.className;"))
    report["walked"] = walked

    # 6. a changed frame: one row carried, one scheduled, a block kept
    carried = review()
    mark_store = next_up_time.LaterStore(tempfile.mkdtemp())
    mark_store.hide(REF_A, datetime(2026, 12, 14, 9, 0), "Mon 9 AM", NOW)
    changed_plan = next_up_time.Plan(mark_store, NOW, events=[], card_state=lambda _card: "")
    again = frames.from_review(carried, NOW, frame_id="rv1", plan=changed_plan, events=events(), token=links.token_for)
    board.apply(dict(again.frame, changed=False, group="g1"))
    pump(1.5)
    away()
    second = look()
    report["after_carry"] = {"rows": second.get("rows"), "heads": second.get("heads")}
    still("carried")

    # 7. motion off: the frame at rest
    board.set_motion("off")
    pump(0.5)
    report["moving_off"] = page("var moving = []; Array.prototype.forEach.call(document.querySelectorAll('.rv-stats *, .rv-cols *'), "
                                "function (n) { var a = n.getAnimations ? n.getAnimations().filter(function (x) { return x.playState === "
                                "'running'; }) : []; if (a.length) { moving.push(n.className); } }); return moving;")
    board.set_motion("lively")
    return report
