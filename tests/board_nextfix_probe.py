"""The fix round after the real screen (the "Next up" features clicked through on the owner's maximised window), run by
tests/board_probe.py's "next_fixes" case (started by tests.test_board_lockdown._run from tests/test_next_up_fixes.py, so
QtWebEngine never starts inside the shared unittest process). Every name is invented; nothing real is read, run or sent.

The window is the app's own stack: the board's page full-bleed in canvas_view.CanvasPage with its bottom column on top (an ask
line and a caption) - the column is a 640 x 196 px widget over the page's bottom centre, and it took every click on that part of
the page. So every press here is a REAL pointer event through the window (QTest.mouseClick on the window's QWindow: the platform
finds the widget under the pointer), never one handed to the web view's own widget.

Checked: the toast's Undo (``document.elementFromPoint`` at its centre is the button; a real click posts "next_undo" with its
token) in the board and in the big frame; a Schedule popover's last free time pressed for real; the NEXT UP frame's rows (the board
frame keeps its cap and "+N MORE", open big draws the whole list and scrolls to its last row, with no "+N MORE"); the rows' meta
(no bare course code).

And the rows past the board's own eight (the frame's "rest"), in the big view, with a real pointer: the list scrolled to one of them,
its Later and Schedule shown by hovering it, each pressed at its real place - the menu opens and is on screen (the element at a
choice's centre is that choice), a choice posts its request with that row's ref; and the same after the app sent the frame again
(a changed meta, as it does when a list is read again) while the list was scrolled: the list stays where it was.
"""

from __future__ import annotations

import json
import tempfile
from datetime import date, datetime
from typing import Any

SIZE = (1542, 963)
NOW = datetime(2026, 11, 17, 10, 0)
ROWS = 40
TOKEN = "u0123456789ab"

ROW_LOOK = r"""JSON.stringify((function (scope) {
  var root = document.querySelector(scope);
  if (!root) { return null; }
  var rows = Array.from(root.querySelectorAll('.td-row'));
  var more = root.querySelector('.x-more');
  var body = root.matches('.f-body') ? root : root.querySelector('.f-body');
  return {rows: rows.length, titles: rows.slice(0, 3).map(function (r) { return r.querySelector('.td-text > span').textContent; }),
          last: rows.length ? rows[rows.length - 1].querySelector('.td-text > span').textContent : '',
          metas: rows.map(function (r) { return r.querySelector('.td-meta').textContent; }),
          more: more ? more.textContent : null,
          scrolls: body ? body.scrollHeight > body.clientHeight + 1 : null};
})(%s))"""

TOAST_LOOK = r"""JSON.stringify((function () {
  var b = document.querySelector('.td-toast-undo');
  if (!b) { return null; }
  var r = b.getBoundingClientRect();
  var x = r.left + r.width / 2, y = r.top + r.height / 2;
  var top = document.elementFromPoint(x, y);
  return {x: x, y: y, hit_button: !!top && !!top.closest('.td-toast-undo'), hit: top ? top.className : null,
          inside: r.left >= 0 && r.right <= window.innerWidth && r.bottom <= window.innerHeight};
})())"""


REST_ROW = 20                                    # a row of the big list past the board's own eight (the list has 40)

ROW_PLACE = r"""JSON.stringify((function (at, tool) {
  var row = document.querySelectorAll('#big .big-card .td-row')[at];
  var body = document.querySelector('#big .big-card .f-body');
  if (!row || !body) { return null; }
  var box = function (el) { var r = el.getBoundingClientRect(); return {left: r.left, top: r.top, width: r.width, height: r.height}; };
  var tools = row.querySelectorAll('.td-tool'), r = row.getBoundingClientRect(), b = body.getBoundingClientRect();
  return {title: row.querySelector('.td-text > span').textContent, text: box(row.querySelector('.td-text')),
          tool: tools[tool] ? box(tools[tool]) : null, tools: tools.length, scroll: body.scrollTop,
          visible: r.top >= b.top - 1 && r.bottom <= b.bottom + 1};
})(%d, %d))"""

HIT_AT = r"""JSON.stringify((function (x, y) {
  var top = document.elementFromPoint(x, y);
  return {tool: !!top && !!top.closest('.td-tool'), choice: !!top && !!top.closest('.td-slot'), hit: top ? top.className : null};
})(%s, %s))"""

POP_LOOK = r"""JSON.stringify((function () {
  var p = document.querySelector('.td-pop');
  if (!p) { return null; }
  var r = p.getBoundingClientRect();
  return {inside: r.left >= 0 && r.top >= 0 && r.right <= window.innerWidth && r.bottom <= window.innerHeight,
          top: r.top, bottom: r.bottom, left: r.left, right: r.right,
          items: Array.from(p.querySelectorAll('.td-slot')).map(function (b) {
            var q = b.getBoundingClientRect(); return {text: b.textContent, left: q.left, top: q.top, width: q.width, height: q.height};
          })};
})())"""


def next_fixes_case(make: Any, wait_until: Any, pump: Any, main_world: Any, settle_end: Any) -> dict[str, Any]:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLabel, QLineEdit

    from briefing_reader import canvas_view, next_up_time
    from briefing_reader.board import frames
    from briefing_reader.todo_notion import NotionTodo
    from tests.board_probe import _canvas2_put, _canvas2_start

    report: dict[str, Any] = {}
    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    store = next_up_time.LaterStore(tmp.name)
    rows = [NotionTodo(f"{n:032x}", f"Practice set {n}", "Not started", date(2026, 11, 18 + n % 6), "12345" if n % 2 else "",
                       kind="Homework") for n in range(1, ROWS + 1)]
    busy = [next_up_time.brief_of(type("E", (), dict(title="Class", start=datetime(2026, 11, 17, 10, 0),
                                                      end=datetime(2026, 11, 17, 12, 0), all_day_start=None, all_day_end=None,
                                                      free=False, declined=False, calendar_id="primary"))())]
    plan = next_up_time.Plan(store, NOW, events=busy, card_state=lambda _card: "")
    built = frames.from_todos([], [], frame_id="nl1", now=NOW, notion=rows, next_up=True, plan=plan)
    frame = dict(built.frame, group="g1", changed=False)
    report["rest_rows"] = len(frame["body"].get("rest", []))

    host, board = _canvas2_start(make, wait_until, pump, SIZE)
    report["ready"] = board.is_ready()
    board.set_motion("off")
    page = canvas_view.CanvasPage(host)              # the app's own Home: the page full-bleed, the column over its bottom
    page.setGeometry(0, 0, *SIZE)
    page.set_board(board)
    bar = QLineEdit()
    bar.setPlaceholderText("Ask Jarvis")
    page.take_bar(bar)
    words = QLabel("Standing by.")
    words.setFixedHeight(48)
    words.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    page.take_captions(words)
    page.show()
    page.place()
    pump(1.0)
    board.setGeometry(0, 0, *SIZE)
    window = host.windowHandle()
    undo_asked: list[str] = []
    sched_asked: list[list[Any]] = []
    later_asked: list[list[Any]] = []
    board.nextUndoRequested.connect(undo_asked.append)
    board.laterRequested.connect(lambda frame_id, ref, when, at_: later_asked.append([frame_id, ref, when, at_]))
    board.scheduleRequested.connect(lambda frame_id, ref, slot, at_: sched_asked.append([frame_id, ref, slot, at_]))
    _canvas2_put(board, [frame])
    pump(2.5)

    def look(scope: str) -> Any:
        return json.loads(main_world(board, ROW_LOOK % json.dumps(scope)) or "null")

    def point(box: dict[str, float]) -> QPoint:
        return QPoint(int(box["left"] + box["width"] / 2), int(box["top"] + box["height"] / 2))

    def click(at: QPoint) -> None:
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at)
        pump(0.5)

    def toast_and_undo(name: str) -> None:
        board.apply({"type": "toast", "text": "Later: Tomorrow 9 AM", "undo": TOKEN})
        pump(0.6)
        seen = json.loads(main_world(board, TOAST_LOOK) or "null")
        report[f"toast_{name}"] = seen
        if seen is None:
            return
        at = QPoint(int(seen["x"]), int(seen["y"]))
        under = page.childAt(at)                     # the widget the platform hands a press at that point
        report[f"toast_{name}_widget_is_the_page"] = bool(under is board or (under is not None and board.isAncestorOf(under)))
        report[f"toast_{name}_in_the_column_box"] = page.column.geometry().contains(at)
        before = len(undo_asked)
        click(at)
        report[f"undo_{name}"] = undo_asked[before:]
        report[f"toast_{name}_after"] = main_world(board, "document.querySelectorAll('.td-toast').length")

    # 1. the board-size frame: its own cap and "+N MORE", no bare course code
    report["board_rows"] = look("#board .frame")
    # 1b. a press on the board's lowest edge (the board's bottom is 160 px up, the column reaches 196 px up: a collapsed frame there
    # was dead to the pointer): the page gets the press, the first time
    main_world(board, "window.__downs = []; document.addEventListener('mousedown', function (e) { window.__downs.push([e.clientX,"
                      " e.clientY]); }, true); 1")
    spot = QPoint(SIZE[0] // 2, SIZE[1] - 160 - 14)                   # (the page's board ends 160 px up: css --board-bottom)
    report["low_in_the_column_box"] = page.column.geometry().contains(spot)
    click(spot)
    report["low_presses_at_the_page"] = main_world(board, "window.__downs.length")
    # 2. the toast's Undo with a real pointer, in the board
    toast_and_undo("board")
    # 3. a Schedule menu: hover the seventh row, press its Schedule, press the menu's last free time
    row_box = json.loads(main_world(board, "JSON.stringify((function () { var r = document.querySelectorAll('#board .td-row')[6]"
                                           ".querySelector('.td-text').getBoundingClientRect(); return {left: r.left, top: r.top,"
                                           " width: r.width, height: r.height}; })())"))
    QTest.mouseMove(window, point(row_box))
    pump(0.6)
    tool = json.loads(main_world(board, "JSON.stringify((function () { var r = document.querySelectorAll('#board .td-row')[6]"
                                        ".querySelectorAll('.td-tool')[1].getBoundingClientRect(); return {left: r.left, top: r.top,"
                                        " width: r.width, height: r.height}; })())"))
    click(point(tool))
    pop = json.loads(main_world(board, "JSON.stringify((function () { var p = document.querySelector('.td-pop');"
                                       "return p ? Array.from(p.querySelectorAll('.td-slot')).map(function (b) {"
                                       "var r = b.getBoundingClientRect(); return {text: b.textContent, left: r.left, top: r.top,"
                                       " width: r.width, height: r.height}; }) : null; })())"))
    report["schedule_menu"] = [item["text"] for item in pop or []]
    if pop:
        last = pop[-1]
        report["schedule_last_in_the_column_box"] = page.column.geometry().contains(point(last))
        click(point(pop[-2] if "Pick" in last["text"] and len(pop) > 1 else last))
    report["schedule_asked"] = [list(item) for item in sched_asked]
    # 4. open big: the whole list, scrolling to its last row, the toast's Undo in it
    board.apply({"type": "big", "state": "open", "id": "nl1", "x": 0, "y": 0, "w": SIZE[0], "h": SIZE[1]})
    pump(2.0)
    report["big_rows"] = look("#big .big-card .f-body")
    main_world(board, "(function () { var b = document.querySelector('#big .big-card .f-body'); b.scrollTop = b.scrollHeight; })()")
    pump(0.5)
    report["big_last_visible"] = json.loads(main_world(board, """JSON.stringify((function () {
      var rows = document.querySelectorAll('#big .big-card .td-row'), b = document.querySelector('#big .big-card .f-body');
      var r = rows[rows.length - 1].getBoundingClientRect(), w = b.getBoundingClientRect();
      return r.top >= w.top - 1 && r.bottom <= w.bottom + 1; })())"""))
    toast_and_undo("big")
    report["undo_asked"] = list(undo_asked)

    # 5. a row past the board's own eight, in the big view: its Later and Schedule pressed with the real pointer
    def scroll_to(at: int) -> None:
        main_world(board, "(function () { var rows = document.querySelectorAll('#big .big-card .td-row');"
                          "rows[%d].scrollIntoView({block: 'center'}); })()" % at)
        pump(0.5)

    def placed(at: int, tool_at: int) -> dict[str, Any] | None:
        return json.loads(main_world(board, ROW_PLACE % (at, tool_at)) or "null")

    def hit(box: dict[str, float]) -> Any:
        p = point(box)
        return json.loads(main_world(board, HIT_AT % (p.x(), p.y())))

    def press_tool(tag: str, at: int, tool_at: int) -> dict[str, Any] | None:
        """Hover the row (the pointer arrives from elsewhere), then press its Later (0) or Schedule (1) where it stands."""
        QTest.mouseMove(window, QPoint(300, SIZE[1] - 30))
        pump(0.3)
        row_at = placed(at, tool_at)
        report[f"{tag}_row"] = row_at
        if row_at is None or row_at["tool"] is None:
            return None
        QTest.mouseMove(window, point(row_at["text"]))
        pump(0.6)
        row_at = placed(at, tool_at)
        report[f"{tag}_tool_hit"] = hit(row_at["tool"])
        click(point(row_at["tool"]))
        look_ = json.loads(main_world(board, POP_LOOK) or "null")
        report[f"{tag}_pop"] = look_
        return look_

    def press_choice(tag: str, look_: dict[str, Any] | None) -> None:
        if not look_ or not look_["items"]:
            return
        choice = look_["items"][0]
        report[f"{tag}_choice_hit"] = hit(choice)
        later_before, sched_before = len(later_asked), len(sched_asked)
        click(point(choice))
        report[f"{tag}_later_asked"] = later_asked[later_before:]
        report[f"{tag}_schedule_asked"] = [list(item) for item in sched_asked[sched_before:]]
        report[f"{tag}_pop_after"] = main_world(board, "document.querySelectorAll('.td-pop').length")

    def near(row_at: dict[str, Any] | None, look_: dict[str, Any] | None) -> float | None:
        """How far the menu is (vertically) from the button it came from: 0 when they touch or overlap in height."""
        if not row_at or not row_at["tool"] or not look_:
            return None
        tool = row_at["tool"]
        below = look_["top"] - (tool["top"] + tool["height"])
        above = tool["top"] - look_["bottom"]
        return max(0.0, below, above)

    scroll_to(REST_ROW)
    report["rest_title"] = (placed(REST_ROW, 0) or {}).get("title")
    press_choice("rest_later", press_tool("rest_later", REST_ROW, 0))
    press_choice("rest_schedule", press_tool("rest_schedule", REST_ROW, 1))

    # 5b. the list scrolled deep (a third of the way, then to its very end): the first row whole at the top of the view - its Later and
    #     Schedule open a menu that is on screen, next to the button (not a scroll's worth of pixels away), and a choice posts
    for tag, deep in (("deep_mid", 333), ("deep_end", 100000)):
        main_world(board, "(function () { document.querySelector('#big .big-card .f-body').scrollTop = %d; })()" % deep)
        pump(0.5)
        top_row = json.loads(main_world(board, """JSON.stringify((function () {
          var b = document.querySelector('#big .big-card .f-body').getBoundingClientRect();
          var rows = Array.from(document.querySelectorAll('#big .big-card .td-row'));
          return rows.findIndex(function (r) { return r.getBoundingClientRect().top >= b.top + 10; }); })())"""))
        report[f"{tag}_at"] = top_row
        for kind, tool_at in (("later", 0), ("schedule", 1)):
            name = f"{tag}_{kind}"
            press_choice(name, press_tool(name, top_row, tool_at))
            report[f"{name}_near"] = near(report[f"{name}_row"], report[f"{name}_pop"])

    # 6. the app sends the frame again while the list is scrolled (a changed meta): the list stays where it was, and the same row's
    #    Later still works at the place it stands
    scroll_to(REST_ROW)
    report["redraw_scroll_before"] = (placed(REST_ROW, 0) or {}).get("scroll")
    again = json.loads(json.dumps(frame))
    again["meta"] = "40 · read again"
    _canvas2_put(board, [again])
    pump(1.0)
    report["redraw_row"] = placed(REST_ROW, 0)
    press_choice("redraw_later", press_tool("redraw_later", REST_ROW, 0))
    counts = board.counts()
    report["blocked"] = counts.get("blocked", {})
    report["requests_refused"] = {key: value for key, value in counts.items() if key.startswith("refused:")}
    settle_end(report, board)
    tmp.cleanup()
    return report
