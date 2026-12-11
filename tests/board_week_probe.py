"""The CALENDAR screen in the real canvas page (the "Next up" plan, part 5), run by tests/board_probe.py's "week" case (started by
tests.test_board_lockdown._run, so QtWebEngine never starts inside the shared unittest process). Every name is invented
(Contoso, Fabrikam, Northwind, Adatum, Tailspin, Harbor Lights): nothing real is read, run or sent.

The bodies are made by the app's own builder, briefing_reader.week_view.build (tested on its own in tests/test_week_view.py), so
the pair is tested together: what Python makes is what the page draws. ``week_case`` plays the screen's steps (the button, the
week with overlaps, chips and three dashed suggestions, a click on an event, Keep on one block, Keep all suggested, the week again
after the blocks were asked for, Close), presses every button with a real mouse click or a real key, measures every name the
screen draws (no two boxes may cross), and with JARVIS_PROBE_STILLS set saves the stills of the 1440 x 900 window (part5 and
part5-after).
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from briefing_reader import next_up_time, week_view
from briefing_reader.gcal import CalendarEvent
from briefing_reader.go_links import GoLinks
from briefing_reader.next_up_time import LaterStore, Plan
from briefing_reader.week_view import Due

CANVAS_BUTTONS = ["history", "briefing", "approvals", "calendar", "agents", "live", "memory", "settings"]
SIZE = (1440, 900)
NOW = datetime(2026, 12, 10, 9, 15)                       # Thu 10 Dec, 9:15 AM
REFS = ["nt-" + char * 32 for char in "abcdefgh"]
LINK = "https://www.google.com/calendar/event?eid="


def at(hour: int, minute: int = 0, day: int = 10) -> datetime:
    return datetime(2026, 12, day, hour, minute)


def event(title: str, start: datetime, end: datetime, key: str = "") -> CalendarEvent:
    return CalendarEvent(title, start=start, end=end, link=LINK + key if key else "")


def all_day(title: str, day: date) -> CalendarEvent:
    return CalendarEvent(title, all_day_start=day, all_day_end=day)


EVENTS = [
    event("Contoso review", at(10, 0), at(11, 30), "a1"),
    event("Northwind sync", at(10, 30), at(11, 0), "a2"),
    event("Adatum call", at(11, 0), at(12, 0), "a3"),
    event("Harbor Lights set-up", at(14, 0), at(15, 0), "a4"),
    all_day("Tailspin team day", date(2026, 12, 11)),
    event("Fabrikam standup", at(9, 0, 11), at(9, 30, 11), "b1"),
    event("Design review with a very long name that cannot fit", at(9, 0, 11), at(10, 0, 11), "b2"),
    event("Lunch with Dana", at(12, 0, 11), at(13, 0, 11)),
    event("Contoso planning", at(13, 0, 14), at(15, 0, 14), "c1"),
    event("Northwind workshop", at(13, 30, 14), at(14, 30, 14), "c2"),
    event("Adatum 1:1", at(14, 0, 14), at(14, 30, 14), "c3"),
    event("Evening call", at(20, 0, 14), at(21, 0, 14), "c4"),
]
ROWS = [
    Due(REFS[0], "Send the Contoso invoice", day=date(2026, 12, 10)),
    Due(REFS[1], "Prepare the Fabrikam slides for the Friday review", day=date(2026, 12, 11)),
    Due(REFS[2], "Submit the Northwind survey", day=date(2026, 12, 14)),
    Due(REFS[3], "Review the Adatum contract and send the notes round", day=date(2026, 12, 15), marked=True),
    Due(REFS[4], "Reply to Tailspin", day=date(2026, 12, 10), late=True, marked=True),
    Due(REFS[5], "Book the Harbor Lights room", day=date(2026, 12, 16), marked=True),
]


def week(plan: Plan | None = None, rows: list[Due] | None = None, note: str = "") -> week_view.Result:
    links = GoLinks()
    chosen = [Due(row.ref, row.title, row.summary, row.link, links.token_for(LINK + "d" + str(index)), row.day, row.late, row.marked)
              for index, row in enumerate(ROWS if rows is None else rows)]
    return week_view.build(EVENTS, NOW, plan=plan, rows=chosen, token=links.token_for, note=note,
                           titles={row.ref: row.title for row in ROWS})


def frame(result: week_view.Result, frame_id: str = "week") -> dict[str, Any]:
    return dict(result.frame(), id=frame_id)


LOOK = "JSON.stringify(board.week())"
MOVING = r"""JSON.stringify((function () {
  var root = document.documentElement, wk = document.getElementById('week') || document.querySelector('.wk'), moving = [];
  if (!wk) { return {moving: ['no screen'], off: root.classList.contains('motion-off')}; }
  Array.prototype.forEach.call(wk.querySelectorAll('*'), function (node) {
    var anims = node.getAnimations ? node.getAnimations().filter(function (a) { return a.playState === 'running'; }) : [];
    if (anims.length) { moving.push((node.className.baseVal !== undefined ? node.className.baseVal : node.className) + ':' +
                                    (anims[0].animationName || 'transition')); }
  });
  return {moving: moving, off: root.classList.contains('motion-off')};
})())"""


def crossings(texts: list[dict[str, Any]]) -> list[list[str]]:
    """Every pair of drawn names whose boxes cross by more than a pixel each way."""
    found: list[list[str]] = []
    for index, first in enumerate(texts):
        for second in texts[index + 1:]:
            ax, ay, aw, ah = first["box"]
            bx, by, bw, bh = second["box"]
            if min(ax + aw, bx + bw) - max(ax, bx) > 1 and min(ay + ah, by + bh) - max(ay, by) > 1:
                found.append([first["text"], second["text"]])
    return found


def block_crossings(look: dict[str, Any]) -> list[list[str]]:
    """Every pair of blocks on one day whose boxes cross."""
    found: list[list[str]] = []
    for day in look["days"]:
        blocks = day["blocks"]
        for index, first in enumerate(blocks):
            for second in blocks[index + 1:]:
                ax, ay, aw, ah = first["box"]
                bx, by, bw, bh = second["box"]
                if min(ax + aw, bx + bw) - max(ax, bx) > 1 and min(ay + ah, by + bh) - max(ay, by) > 1:
                    found.append([day["date"], first["text"], second["text"]])
    return found


def week_case(make: Any, wait_until: Any, pump: Any, main_world: Any, settle_end: Any) -> dict[str, Any]:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from briefing_reader.board import protocol

    report: dict[str, Any] = {}
    host, board = make(canvas=True)
    host.resize(*SIZE)
    board.setGeometry(0, 0, *SIZE)
    host.show()
    wait_until(board.is_ready, 40)
    report["ready"] = board.is_ready()
    board.set_motion("lively")
    asked: list[list[Any]] = []
    went: list[str] = []
    go_asked: list[list[Any]] = []
    other: list[str] = []
    board.weekRequested.connect(lambda frame_id, key, refs: asked.append([frame_id, key, list(refs)]))
    board.goRequested.connect(went.append)
    board.goItemRequested.connect(lambda frame_id, token: go_asked.append([frame_id, token]))
    board.keepBlockRequested.connect(lambda *args: other.append("keep_block"))
    board.scheduleRequested.connect(lambda *args: other.append("schedule"))
    stills = os.environ.get("JARVIS_PROBE_STILLS", "")

    def still(name: str) -> None:
        if stills:
            Path(stills).mkdir(parents=True, exist_ok=True)
            host.grab().save(str(Path(stills) / f"{name}.png"))

    def look() -> dict[str, Any]:
        return json.loads(main_world(board, LOOK) or "null") or {}

    def page(source: str) -> Any:
        return json.loads(main_world(board, "JSON.stringify((function () { %s })())" % source) or "null")

    def centre(selector: str, index: int = 0) -> QPoint:
        at_ = page("var n = document.querySelectorAll(%s)[%d]; n.scrollIntoView({block: 'center'}); var r = n.getBoundingClientRect();"
                   " return {x: r.left + r.width / 2, y: r.top + r.height / 2};" % (json.dumps(selector), index))
        pump(0.15)
        at_ = page("var r = document.querySelectorAll(%s)[%d].getBoundingClientRect(); return {x: r.left + r.width / 2, "
                   "y: r.top + r.height / 2};" % (json.dumps(selector), index))
        return QPoint(int(at_["x"]), int(at_["y"]))

    def click(selector: str, index: int = 0) -> None:
        QTest.mouseClick(board.web_view().focusProxy(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         centre(selector, index))

    def key(selector: str, which: Any, index: int = 0) -> None:
        main_world(board, "document.querySelectorAll(%s)[%d].focus(); 1" % (json.dumps(selector), index))
        pump(0.15)
        QTest.keyClick(board.web_view().focusProxy(), which)

    def orb(state: str, form: str = "badge") -> None:
        board.apply({"type": "orb", "state": state, "form": form, "muted": False, "offline": False, "dim": False,
                     "level": 0, "voice": 0})

    def show(result: week_view.Result, seconds: float = 1.0) -> dict[str, Any]:
        sent = frame(result)
        report.setdefault("protocol", []).append(bool(protocol.check_message(sent).text))
        board.apply(sent)
        pump(seconds)
        return look()

    def settled() -> None:                                    # the pointer and the keyboard away, so no hover shows
        main_world(board, "document.activeElement && document.activeElement.blur && document.activeElement.blur(); 1")
        pump(0.3)

    board.apply({"type": "canvas", "clock": "Thu 10 Dec · 9:15 AM", "word": "Standby", "tone": "holo", "approvals": 0,
                 "buttons": CANVAS_BUTTONS, "briefing_new": False, "hold": "", "rec": "", "wake": "", "meter": True})
    orb("idle")
    pump(1.0)
    report["no_screen"] = main_world(board, LOOK)             # (null: nothing of it on the board)
    report["buttons"] = page("return Array.prototype.map.call(document.querySelectorAll('.c-tr .c-btn'), function (n) "
                             "{ return n.hidden ? '' : n.textContent; }).filter(Boolean);")
    main_world(board, "Array.prototype.filter.call(document.querySelectorAll('.c-tr .c-btn'), function (n) "
                      "{ return n.textContent === 'Calendar'; })[0].focus(); 1")
    pump(0.2)
    QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Return)
    pump(0.3)
    report["go_calendar"] = list(went)                        # Enter on the button: go {to: "calendar"}
    report["reach"] = page("var out = [], n = document.querySelectorAll('.c-tr .c-btn'); Array.prototype.forEach.call(n, function (b) "
                           "{ out.push([b.textContent, b.tabIndex, b.hidden]); }); return out;")

    # 1. the week: overlaps, chips, three dashed suggestions
    first = week()
    report["suggested"] = [item.title for item in first.suggestions]
    report["meta"] = first.meta
    report["week"] = show(first, 1.8)
    report["week_root"] = main_world(board, "document.documentElement.className")
    report["moving"] = json.loads(main_world(board, MOVING))
    report["crossings"] = crossings(report["week"]["texts"])
    report["block_crossings"] = block_crossings(report["week"])
    report["orb"] = json.loads(main_world(board, "JSON.stringify(board.orb())"))
    settled()
    still("part5")

    # 2. a click on an event opens it in Google Calendar (a go_item with its token), nothing else
    del go_asked[:]
    click(".wk-b.ev.opens", 0)
    pump(0.3)
    report["event_click"] = [list(item) for item in go_asked]
    report["event_tokens"] = [day_event["go"] for day in first.body["days"] for day_event in day["events"] if day_event.get("go")][:1]
    del asked[:]
    # a script's click is dropped: only a real press asks
    main_world(board, "document.querySelectorAll('.wk-b.suggest')[0].click(); document.querySelector('.wk-keepall').click(); 1")
    pump(0.3)
    report["script_click"] = [list(item) for item in asked]

    # 3. Keep on one block: a real click posts the one ref
    click(".wk-b.suggest", 1)
    pump(0.3)
    report["keep_one"] = [list(item) for item in asked]
    report["keep_one_disabled"] = page("return document.querySelectorAll('.wk-b.suggest')[1].getAttribute('aria-disabled');")
    pump(4.3)                                                 # (the hold ends: pressable again)
    del asked[:]

    # 4. Keep all suggested: one request with every ref of the dashed blocks, in the week's order
    report["keep_all_label"] = report["week"]["keep_all"]["text"]
    click(".wk-keepall")
    pump(0.3)
    report["keep_all"] = [list(item) for item in asked]
    report["keep_all_expected"] = [item.ref for item in first.suggestions]
    pump(4.3)
    del asked[:]

    # 5. by keyboard: Enter on a suggestion keeps it, Enter on Keep all keeps them all
    key(".wk-b.suggest", Qt.Key.Key_Return, 0)
    pump(0.3)
    report["key_keep_one"] = [list(item) for item in asked]
    pump(4.3)
    del asked[:]
    key(".wk-keepall", Qt.Key.Key_Space)
    pump(0.3)
    report["key_keep_all"] = [list(item) for item in asked]
    pump(4.3)
    del asked[:]
    report["focusables"] = look()["focusables"]
    report["other"] = list(other)

    # 6. after Keep all: the app sends the week again with the blocks asked for (one added, two waiting for the OK)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        store = LaterStore(tmp)
        states: dict[str, str] = {}
        for index, item in enumerate(first.suggestions):
            card = f"a1b2c3d4e5f6000{index + 1}"
            store.block(item.ref, card, item.start, item.end, "Block")
            states[card] = next_up_time.STATE_ADDED if index == 0 else next_up_time.STATE_WAITS
        plan = Plan(store, NOW, events=[], card_state=lambda card: states.get(card, ""))
        after = week(plan=plan, rows=[Due(row.ref, row.title, day=row.day, late=row.late, marked=True)
                                      if row.ref in {s.ref for s in first.suggestions} else row for row in ROWS])
    report["after_suggested"] = after.count
    report["after"] = show(after, 1.5)
    report["after_states"] = [block["cls"] for day in report["after"]["days"] for block in day["blocks"]]
    report["after_crossings"] = crossings(report["after"]["texts"]) + block_crossings(report["after"])
    report["after_keep_all_hidden"] = report["after"]["keep_all"]["hidden"]
    settled()
    still("part5-after")

    # 7. motion off: the same screen at rest, nothing moving
    board.set_motion("off")
    pump(0.4)
    report["off"] = json.loads(main_world(board, MOVING))
    board.set_motion("lively")
    pump(0.3)

    # 8. a note on a week that could not be read whole: shown as words, no suggestion
    report["note"] = show(week(note="Could not read your calendar. Showing what is on the board."), 0.8)["note"]

    # 9. Close (the on-screen button, a real click) asks the app; the app takes the screen away
    del asked[:]
    click(".wk-close")
    pump(0.3)
    report["close"] = [list(item) for item in asked]
    board.apply({"type": "remove", "id": "week"})
    pump(0.8)
    report["gone"] = main_world(board, LOOK)
    report["gone_root"] = main_world(board, "document.documentElement.className")
    report["gone_buttons"] = page("var b = Array.prototype.filter.call(document.querySelectorAll('.c-tr .c-btn'), function (n) "
                                  "{ return n.textContent === 'Calendar'; })[0]; return [b.classList.contains('on'), "
                                  "b.getAttribute('aria-pressed')];")

    # 10. the screen once more, then the MEETING screen takes the page: the week gives way and tells the app
    board.apply(frame(week()))
    pump(0.8)
    del asked[:]
    from tests.board_meeting_probe import frame as meeting_frame, idle

    board.apply(meeting_frame(idle()))
    pump(0.5)
    report["gives_way"] = [list(item) for item in asked]
    return report
