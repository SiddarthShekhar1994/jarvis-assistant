"""An Ask answer's list and timeline in the real canvas page (the "Next up" plan, part 7), run by tests/board_probe.py's "answer" case
(started by tests.test_board_lockdown._run, so QtWebEngine never starts inside the shared unittest process). Every name is invented
(Contoso, Fabrikam, Northwind, Adatum, Tailspin, Harbor Lights): nothing real is read, run or sent.

The frames are made by the app's own pieces: board.ask_frames checks the answer's frames (a timeline and a list of the same tasks: the
guard leaves the list), canvas_now.next_up_marks reads the open NEXT UP rows (cards on a fake host, a real next_up_time.Plan) and
desk_ui's _with_marks puts the marks on the built frame, so what Python makes is what the page draws. ``answer_case`` draws the list
with Go, Later and Schedule on its matched rows (and nothing on the others), presses every button with a real mouse click or a real
key (a script's click is dropped) and checks each posts only a token, a ref or a slot the app sent, looks for a link in the DOM (there
must be none), draws timelines with two names at one time, long names and eight nodes and measures every text they draw (no two may
cross, a long name ends in an ellipsis, names at one time are stacked, nothing leaves its slot), and with JARVIS_PROBE_STILLS set
saves the still of the 1440 x 900 window (part7).
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from briefing_reader import actions, canvas_now, desk_ui, go_links, next_up_time
from briefing_reader.board import ask_frames, protocol

SIZE = (1440, 900)
NOW = datetime(2026, 12, 11, 9, 0)                   # a Friday
SURVEY = "https://forms.example.com/fabrikam/viewform"
DEMO = "https://example.org/contoso-demo"
SURVEY_TITLE = "Fill the Fabrikam survey"
DEMO_TITLE = "Prepare the Contoso demo"
HARBOR_TITLE = "Harbor Lights volunteer shift"
NORTH_TITLE = "Northwind budget review notes"


def todo(title: str, due: str, link: str = "") -> actions.ProposedAction:
    return actions.parse_action_line(f"Todo: title={title} | due={due} | block= | acct= | link={link}",
                                     link_hosts=("forms.example.com", "example.org"))


# The answer: a timeline and a list of the same tasks (the guard leaves the list), the list's own title and a topic.
ANSWER = {"topic": "What is coming up", "frames": [
    {"kind": "timeline", "title": "Coming Up", "today": 0,
     "nodes": [{"when": "Fri", "words": DEMO_TITLE, "state": "due"}, {"when": "Sat", "words": SURVEY_TITLE, "state": "next"},
               {"when": "Sun", "words": HARBOR_TITLE, "state": ""}, {"when": "Mon", "words": NORTH_TITLE, "state": ""}]},
    {"kind": "table", "title": "Pressing Items", "columns": ["Task", "Due"],
     "rows": [[SURVEY_TITLE, "Sat"], [DEMO_TITLE, "Fri"], [HARBOR_TITLE, "Sun"], [NORTH_TITLE, "Mon"]]},
]}

# A timeline answer on its own: two of its nodes are NEXT UP rows (so it is a list of rows with their buttons), one is not.
TIMELINE_ANSWER = {"kind": "timeline", "title": "Coming Up", "today": 1,
                   "nodes": [{"when": "Fri", "words": DEMO_TITLE, "state": "due"}, {"when": "Sat", "words": SURVEY_TITLE, "state": "next"},
                             {"when": "Tue", "words": "Adatum coursework hand in appendix", "state": ""}]}

# Timelines with two names at one time, a 40-letter name, and eight nodes (nothing in them is a NEXT UP row).
SAME_TIME = {"kind": "timeline", "title": "Same time", "today": 2,
             "nodes": [{"when": "Fri 9 AM", "words": "Contoso report", "state": "done"},
                       {"when": "Fri 9 AM", "words": "Northwind survey form", "state": "next"},
                       {"when": "Sat", "words": "Adatum-coursework-appendix-coversheet-v2", "state": ""},
                       {"when": "Mon", "words": "Tailspin lab write up", "state": "due"}]}
EIGHT = {"kind": "timeline", "title": "Eight", "today": -1,
         "nodes": [{"when": f"Day {number}", "words": f"Fabrikam task {number} with a longer name", "state": ""}
                   for number in range(1, 9)]}

LOOK = r"""JSON.stringify((function () {
  function box(r) { return [Math.round(r.left * 10) / 10, Math.round(r.top * 10) / 10, Math.round(r.width * 10) / 10,
                            Math.round(r.height * 10) / 10]; }
  function drawn(node) {              // what of a text is seen: its words' own box, cut by the element's if it clips them
    var range = document.createRange();
    range.selectNodeContents(node);
    var r = range.getBoundingClientRect(), e = node.getBoundingClientRect();
    var clip = getComputedStyle(node).overflowX !== 'visible';
    var left = clip ? Math.max(r.left, e.left) : r.left, right = clip ? Math.min(r.right, e.right) : r.right;
    var top = clip ? Math.max(r.top, e.top) : r.top, bottom = clip ? Math.min(r.bottom, e.bottom) : r.bottom;
    return [Math.round(left * 10) / 10, Math.round(top * 10) / 10, Math.round(Math.max(0, right - left) * 10) / 10,
            Math.round(Math.max(0, bottom - top) * 10) / 10];
  }
  function frameOf(title) {
    return Array.prototype.find.call(document.querySelectorAll('.frame'), function (f) {
      var t = f.querySelector('.f-title, .f-head');
      return t && t.textContent.toLowerCase().indexOf(title.toLowerCase()) >= 0;
    });
  }
  var out = {viewport: [window.innerWidth, window.innerHeight], frames: {}};
  ['Pressing Items', 'Same time', 'Eight', 'Coming Up'].forEach(function (title) {
    var f = frameOf(title);
    if (!f) { return; }
    var item = {title: title, kind: f.dataset.kind || '', rows: [], slots: [], buttons: [], html: f.outerHTML.length};
    Array.prototype.forEach.call(f.querySelectorAll('tbody tr'), function (tr) {
      item.rows.push({cls: tr.className, cells: Array.prototype.map.call(tr.querySelectorAll('td:not(.tb-acts)'), function (td) {
        return {text: td.textContent, box: drawn(td)};
      }), buttons: Array.prototype.map.call(tr.querySelectorAll('button'), function (b) {
        return {text: b.textContent, cls: b.className, id: b.id, label: b.getAttribute('aria-labelledby'), box: box(b.getBoundingClientRect()),
                tab: b.tabIndex, shown: getComputedStyle(b.closest('.td-tools') || b).opacity};
      }), hosts: Array.prototype.map.call(tr.querySelectorAll('.td-host'), function (h) { return h.textContent; }),
        box: box(tr.getBoundingClientRect())});
    });
    var line = f.querySelector('.tline, .tlr');
    if (line) {
      item.line = {cls: line.className, columns: getComputedStyle(line).gridTemplateColumns.split(' ').length,
                   box: box(line.getBoundingClientRect())};
      Array.prototype.forEach.call(line.querySelectorAll('.tl-n'), function (n) {
        var texts = [];
        Array.prototype.forEach.call(n.querySelectorAll('.tl-when, .tl-words, .tl-state'), function (t) {
          if (t.textContent) {
            var style = getComputedStyle(t);
            texts.push({text: t.textContent, cls: t.className, box: drawn(t), full: box(t.getBoundingClientRect()),
                        clamp: style.webkitLineClamp, hidden: style.overflowY === 'hidden',
                        lines: Math.round(t.clientHeight / parseFloat(style.lineHeight || '16')),
                        cut: t.scrollHeight > t.clientHeight + 1, wide: t.scrollWidth > t.clientWidth + 1, over: t.scrollWidth - t.clientWidth,
                        sw: t.scrollWidth, cw: t.clientWidth});
          }
        });
        var buttons = Array.prototype.map.call(n.querySelectorAll('button'), function (b) {
          return {text: b.textContent, box: box(b.getBoundingClientRect()), tab: b.tabIndex};
        });
        item.slots.push({cls: n.className, box: box(n.getBoundingClientRect()), texts: texts, buttons: buttons,
                         names: Array.prototype.map.call(n.querySelectorAll('.tl-words'), function (w) { return w.textContent; })});
      });
    }
    item.html_has_url = /https?:|\/\/|href/.test(f.outerHTML);
    out.frames[title] = item;
  });
  return out;
})())"""

POP = r"""JSON.stringify((function () {
  var pop = document.querySelector('.td-pop');
  if (!pop) { return null; }
  return {head: pop.querySelector('.td-pop-h').textContent,
          items: Array.from(pop.querySelectorAll('.td-slot')).map(function (b) { return b.firstChild.textContent; }),
          focus_in: pop.contains(document.activeElement)};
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


def make_marks(links: go_links.GoLinks, tmp: str) -> Any:
    """canvas_now's ``next_up_marks`` over a fake host: three open to-do cards, a real Plan (free calendar)."""
    cards = [todo(SURVEY_TITLE, "2026-12-12", SURVEY), todo(DEMO_TITLE, "2026-12-11", DEMO), todo(HARBOR_TITLE, "2026-12-13")]
    store = SimpleNamespace(get=lambda _id: {"status": actions.STATUS_CREATED})
    plan = next_up_time.Plan(next_up_time.LaterStore(tmp), NOW, events=[], card_state=lambda _card: "")
    host = SimpleNamespace(_actions=cards, _merged_deadlines=[], _store=store, rundown=None, _briefing=None,
                           next_up=SimpleNamespace(plan=lambda _h24: plan))
    here = SimpleNamespace(host=host, desk=SimpleNamespace(go_links=links), _now=lambda: NOW, _hour24=lambda: False,
                           _listed=frozenset(), _plan_seen=None)
    here._todos = lambda probe=False: canvas_now.NowController._todos(here, probe)  # noqa: SLF001
    return lambda: canvas_now.NowController.next_up_marks(here)


def put(board: Any, frames: list[dict[str, Any]], group: str, topic: str) -> None:
    """One answer's group and its frames, as the feed sends them (tests.board_probe._canvas2_put with this answer's topic)."""
    board.apply({"type": "group", "id": group, "time": "9:41 AM", "topic": topic, "frames": [], "older": False})
    for frame in frames:
        board.apply(dict(frame, group=group))
    board.apply({"type": "group", "id": group, "time": "9:41 AM", "topic": topic, "frames": [frame["id"] for frame in frames],
                 "older": False})


def answer_case(make: Any, wait_until: Any, pump: Any, main_world: Any, settle_end: Any) -> dict[str, Any]:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from tests.board_probe import _canvas2_put, _canvas2_start

    report: dict[str, Any] = {}
    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    links = go_links.GoLinks()
    marks = make_marks(links, tmp.name)
    desk = SimpleNamespace(canvas=SimpleNamespace(now=SimpleNamespace(next_up_marks=marks)))

    # What Python makes: the guard and the marks, through the desk's own way of putting an answer's frames up.
    found = ask_frames.check_answer(ANSWER)
    report["checked"] = [(frame.kind, frame.title) for frame in found.frames]
    report["topic"] = found.topic
    here = SimpleNamespace(_on_canvas=lambda: False, _now=lambda: NOW,
                           _with_marks=lambda made: desk_ui.DeskController._with_marks(desk, made))  # noqa: SLF001
    entries = desk_ui.DeskController._frame_entries(here, SimpleNamespace(frames=found.frames))  # noqa: SLF001
    report["kept"] = [entry[4] for entry in entries]
    built = entries[0][1]("ans1")
    answer = dict(built.frame, changed=False)
    report["marks"] = [{key: value for key, value in mark.items() if key not in ("go", "slots")} for mark in answer["body"]["marks"]]
    report["mark_refs"] = [mark.get("ref") for mark in answer["body"]["marks"]]
    report["mark_tokens"] = [mark.get("go") for mark in answer["body"]["marks"]]
    report["mark_slots"] = [len(mark.get("slots") or ()) for mark in answer["body"]["marks"]]
    report["body_keys"] = sorted(answer["body"])
    report["protocol"] = bool(protocol.check_message(answer).text)
    plain = [dict(ask_frames.build(ask_frames.check_frame(frame), frame_id=name).frame, changed=False)
             for name, frame in (("tl1", SAME_TIME), ("tl2", EIGHT))]
    report["plain_protocol"] = [bool(protocol.check_message(frame).text) for frame in plain]

    host, board = _canvas2_start(make, wait_until, pump, SIZE)
    report["ready"] = board.is_ready()
    board.set_motion("lively")
    asked: dict[str, list[Any]] = {"go": [], "later": [], "schedule": [], "other": []}
    board.goItemRequested.connect(lambda frame_id, token: asked["go"].append([frame_id, token]))
    board.laterRequested.connect(lambda frame_id, ref, word, at_: asked["later"].append([frame_id, ref, word, at_]))
    board.scheduleRequested.connect(lambda frame_id, ref, slot, at_: asked["schedule"].append([frame_id, ref, slot, at_]))
    board.todoRequested.connect(lambda *args: asked["other"].append("todo"))
    stills = os.environ.get("JARVIS_PROBE_STILLS", "")

    def still(name: str) -> None:
        if stills:
            Path(stills).mkdir(parents=True, exist_ok=True)
            host.grab().save(str(Path(stills) / f"{name}.png"))

    def page(source: str) -> Any:
        return json.loads(main_world(board, "JSON.stringify((function () { %s })())" % source) or "null")

    def look() -> dict[str, Any]:
        return json.loads(main_world(board, LOOK) or "null") or {}

    def centre(selector: str, index: int = 0) -> QPoint:
        page("var n = document.querySelectorAll(%s)[%d]; n.scrollIntoView({block: 'center'}); return 1;" % (json.dumps(selector), index))
        pump(0.15)
        at_ = page("var r = document.querySelectorAll(%s)[%d].getBoundingClientRect(); return {x: r.left + r.width / 2, "
                   "y: r.top + r.height / 2};" % (json.dumps(selector), index))
        return QPoint(int(at_["x"]), int(at_["y"]))

    def hover(selector: str, index: int = 0) -> None:
        QTest.mouseMove(board.web_view().focusProxy(), centre(selector, index))
        pump(0.35)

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

    def cleared() -> None:
        for each in asked.values():
            del each[:]

    # 1. the answer's list: one list, its matched rows with buttons
    put(board, [answer], "g1", ANSWER["topic"])
    board.apply({"type": "bar", "frames": 1, "waits": 0, "pinned": 0, "compact": False})
    board.apply({"type": "desk", "state": "enter"})
    pump(2.4)
    away()
    first = look()
    frames_ = first.get("frames", {})
    report["viewport"] = first.get("viewport")
    lst = frames_.get("Pressing Items", {})
    report["row_cells"] = [[cell["text"] for cell in row["cells"]] for row in lst.get("rows", [])]
    report["row_classes"] = [row["cls"] for row in lst.get("rows", [])]
    report["row_buttons"] = [[button["text"] for button in row["buttons"]] for row in lst.get("rows", [])]
    report["row_hosts"] = [row["hosts"] for row in lst.get("rows", [])]
    report["row_labels"] = [[button["label"] for button in row["buttons"]] for row in lst.get("rows", [])]
    report["tab_indexes"] = [[button["tab"] for button in row["buttons"]] for row in lst.get("rows", [])]
    report["list_html_has_url"] = lst.get("html_has_url")
    report["row_tools_hidden"] = [[button["shown"] for button in row["buttons"] if "td-tool" in button["cls"]] for row in lst.get("rows", [])]
    report["list_crossings"] = [crossings([{"text": cell["text"], "box": cell["box"]} for cell in row["cells"]]) for row in lst.get("rows", [])]
    report["list_inside"] = all(0 <= cell["box"][0] and cell["box"][0] + cell["box"][2] <= first["viewport"][0]
                                for row in lst.get("rows", []) for cell in row["cells"])
    report["frame_count"] = page("return document.querySelectorAll('.frame').length;")


    # 2. a script's click on Later or Schedule posts nothing
    cleared()
    main_world(board, "Array.prototype.forEach.call(document.querySelectorAll('.mk-acts .td-tool'), function (b) { b.click(); }); 1")
    pump(0.4)
    report["script_click"] = {key_: list(value) for key_, value in asked.items()}
    report["pop_after_script"] = json.loads(main_world(board, POP) or "null")
    QTest.mouseClick(board.web_view().focusProxy(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(40, 700))
    pump(0.4)
    report["pop_after_outside_click"] = json.loads(main_world(board, POP) or "null")
    away()

    # 3. the buttons show on hover; the still of the answer
    hover(".tb tr.mk", 0)
    report["hover_tools_shown"] = page("var t = document.querySelectorAll('.tb tr.mk')[0].querySelector('.td-tools'); "
                                       "return getComputedStyle(t).opacity;")
    report["other_row_tools_shown"] = page("var t = document.querySelectorAll('.tb tr.mk')[1].querySelector('.td-tools'); "
                                           "return getComputedStyle(t).opacity;")
    hover_look = look()["frames"]["Pressing Items"]["rows"][0]
    # (Later and Schedule cover the row's due words while they show, as on the NEXT UP rows: the words that must stay clear are the
    # title, Go and each other)
    report["hover_crossings"] = crossings([{"text": hover_look["cells"][0]["text"], "box": hover_look["cells"][0]["box"]}]
                                          + [{"text": button["text"], "box": button["box"]} for button in hover_look["buttons"]])
    report["hover_buttons"] = [button["text"] for button in hover_look["buttons"]]
    still("part7")

    # 4. real clicks: Go on row 0, Later (Tomorrow), Schedule (the first free time), Go on row 1 (a row with its own host)
    cleared()
    click(".tb tr.mk .td-go", 0)
    report["go_click"] = [list(item) for item in asked["go"]]
    away()
    cleared()
    hover(".tb tr.mk", 0)
    click(".tb tr.mk .td-tool", 0)                         # Later
    report["later_pop"] = json.loads(main_world(board, POP) or "null")
    still("part7-later")
    click_pop("Tomorrow")
    report["later_click"] = [list(item) for item in asked["later"]]
    report["pop_after_later"] = json.loads(main_world(board, POP) or "null")
    away()
    cleared()
    tools = page("return Array.prototype.map.call(document.querySelectorAll('.tb tr.mk')[0].querySelectorAll('.td-tool'), "
                 "function (b) { return b.id; });")
    report["tool_ids"] = tools
    hover(".tb tr.mk", 0)
    click("#" + tools[1])                                  # Schedule of row 0
    report["schedule_pop"] = json.loads(main_world(board, POP) or "null")
    still("part7-schedule")
    first_slot = (report["schedule_pop"] or {"items": []})["items"][:1]
    if first_slot:
        click_pop(first_slot[0])
    report["schedule_click"] = [list(item) for item in asked["schedule"]]
    away()

    # 5. by keyboard: Enter on Go of row 1, Enter on Later (the popover opens with focus inside), Escape closes
    cleared()
    main_world(board, "document.querySelectorAll('.tb tr.mk .td-go')[1].focus(); 1")
    pump(0.15)
    QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Return)
    pump(0.4)
    report["key_go"] = [list(item) for item in asked["go"]]
    cleared()
    main_world(board, "document.querySelectorAll('.tb tr.mk')[1].querySelector('.td-tool').focus(); 1")
    pump(0.2)
    QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Return)
    pump(0.4)
    report["key_later_pop"] = json.loads(main_world(board, POP) or "null")
    QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Escape)
    pump(0.4)
    report["key_later_closed"] = json.loads(main_world(board, POP) or "null")
    report["others"] = list(asked["other"])
    report["tools_visible_with_focus"] = page("var t = document.querySelectorAll('.tb tr.mk')[1].querySelector('.td-tools'); "
                                              "return getComputedStyle(t).opacity;")
    # 6. two timelines in an answer of their own (nothing in them is a NEXT UP row): one slot for each distinct time
    put(board, plain, "g2", "Timelines")
    board.apply({"type": "bar", "frames": 3, "waits": 0, "pinned": 0, "compact": False})
    pump(2.4)
    away()
    first = look()
    frames_ = first.get("frames", {})
    # the timelines: one slot for each distinct time, the names stacked, long names with an ellipsis, nothing crossing
    for name, title in (("same", "Same time"), ("eight", "Eight")):
        frame = frames_.get(title, {})
        slots = frame.get("slots", [])
        texts = [text for slot in slots for text in slot["texts"]]
        report[f"{name}_line"] = frame.get("line")
        report[f"{name}_slots"] = [slot["names"] for slot in slots]
        report[f"{name}_slot_whens"] = [[text["text"] for text in slot["texts"] if "tl-when" in text["cls"]] for slot in slots]
        report[f"{name}_crossings"] = crossings(texts)
        report[f"{name}_slot_crossings"] = crossings([{"text": str(index), "box": slot["box"]} for index, slot in enumerate(slots)]) \
            if frame.get("line", {}).get("columns", 1) > 1 else []
        report[f"{name}_inside_slot"] = all(
            text["box"][0] >= slot["box"][0] - 1 and text["box"][0] + text["box"][2] <= slot["box"][0] + slot["box"][2] + 1
            for slot in slots for text in slot["texts"])
        report[f"{name}_long"] = [[text["text"], text["clamp"], text["cut"], text["over"], text["lines"]] for text in texts
                                  if "tl-words" in text["cls"] and len(text["text"]) > 30]
        report[f"{name}_tops"] = [[round(text["box"][1]) for text in slot["texts"] if "tl-words" in text["cls"]] for slot in slots]
    report["same_url"] = frames_.get("Same time", {}).get("html_has_url")
    still("part7-timelines")

    # 7. a timeline answer whose nodes are NEXT UP rows: one row for each node, the buttons of the matched ones, nothing crossing
    marked = desk_ui.DeskController._with_marks(desk, ask_frames.build(ask_frames.check_frame(TIMELINE_ANSWER), frame_id="ans2"))  # noqa: SLF001
    marked_frame = dict(marked.frame, changed=False)
    report["tl_marks"] = [mark["at"] for mark in marked_frame["body"].get("marks", [])]
    report["tl_protocol"] = bool(protocol.check_message(marked_frame).text)
    put(board, [marked_frame], "g3", "Timeline answer")
    board.apply({"type": "bar", "frames": 4, "waits": 0, "pinned": 0, "compact": False})
    pump(2.4)
    away()
    rows_ = look()["frames"].get("Coming Up", {})
    row_slots = rows_.get("slots", [])
    report["tl_line"] = rows_.get("line")
    report["tl_rows"] = [slot["names"] for slot in row_slots]
    report["tl_row_buttons"] = [[button["text"] for button in slot["buttons"]] for slot in row_slots]
    report["tl_row_crossings"] = [crossings([{"text": text["text"], "box": text["box"]} for text in slot["texts"]]
                                            + [{"text": button["text"], "box": button["box"]} for button in slot["buttons"]
                                               if button["text"].startswith("Go")]) for slot in row_slots]
    report["tl_rows_apart"] = crossings([{"text": str(index), "box": slot["box"]} for index, slot in enumerate(row_slots)])
    report["tl_url"] = rows_.get("html_has_url")
    hover(".tlr .tl-n.mk", 0)
    report["tl_hover_tools"] = page("var t = document.querySelector('.tlr .tl-n.mk .td-tools'); return getComputedStyle(t).opacity;")
    still("part7-timeline-rows")
    cleared()
    click(".tlr .tl-n.mk .td-go", 1)
    report["tl_go_click"] = [list(item) for item in asked["go"]]
    away()
    cleared()
    hover(".tlr .tl-n.mk", 1)
    click(".tlr .tl-n.mk .td-tool", 2)
    click_pop("Tonight")
    report["tl_later_click"] = [list(item) for item in asked["later"]]
    return report
