"""The MEETING screen in the real canvas page (live meeting helper part 4), run by tests/board_probe.py's "meeting" case
(started by tests.test_board_lockdown._run, so QtWebEngine never starts inside the shared unittest process). Every name is
invented (Ana Lima, Ben Okafor, Cleo Park, Dev Rao, example.com): nothing real is read, run or sent.

The bodies are made by the app's own builder, briefing_reader.meeting_frames.from_live (tested on its own in
tests/test_meeting_frames.py), so the pair is tested together: what Python makes is what the page draws. ``meeting_case``
plays the steps of the owner-approved mock (the live call with a kept and a waiting card, End call and the summary, the saved
list), presses every button with a real mouse click, and with JARVIS_PROBE_STILLS set saves the stills of the 1440 x 900
window (part4-live, part4-done, part4-saved and part4-live-calm, motion off).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from briefing_reader import meeting_frames as mf

CANVAS_BUTTONS = ["briefing", "board", "agents", "code", "meeting", "live", "memory", "settings"]
SIZE = (1440, 900)
GUARDED = 0.95        # seconds to wait for a new card's buttons: the page keeps them off for a fixed 700 ms

LINES = [
    (1, "others", "Hi, can you hear me all right?"),
    (2, "you", "Yes, loud and clear. Let's start with the pilot."),
    (3, "others", "Okay, so the pilot numbers look good this week."),
    (4, "you", "Yeah, sign-ups are up again. Fewer people drop off at the email step."),
    (5, "others", "Great. Can you send me the deck before the review?"),
    (6, "you", "Sure, I'll send you the deck by Friday."),
    (7, "others", "And we should talk again after the review."),
    (8, "you", "How about Tuesday at three? Half an hour."),
    (9, "others", "Tuesday at three works for me."),
]
OVERVIEW = ("The pilot looks good and sign-ups are up again, mostly from the new sign-up page. You send Ana the deck by "
            "Friday, and you meet again on Tuesday at 3, after the review.")
BODY = ("Thanks for today. I'll send the deck by Friday, ↵ and I've put our follow-up in for Tuesday at 3.")


def lines(upto: int = 9, flags: dict[int, str] | None = None) -> list[mf.ScreenLine]:
    flags = flags or {}
    return [mf.ScreenLine(n, who, text, 20.0 * n, flags.get(n, "")) for n, who, text in LINES[:upto]]


def todo_card(status: str = "kept", **over: Any) -> mf.ScreenCard:
    base = dict(id="c1", kind="todo", status=status, title="Send Ana the deck", detail="Fri 4 Dec", line=6, call_at=492,
                quote="Sure, I'll send you the deck by Friday.", undo=status == "kept")
    base.update(over)
    return mf.ScreenCard(**base)


def calendar_card(status: str = "waiting", **over: Any) -> mf.ScreenCard:
    base = dict(id="c2", kind="calendar", status=status, title="Follow-up call", line=9, call_at=1060, day="Tue 8 Dec",
                start_min=15 * 60, end_min=15 * 60 + 30, strip=(13 * 60, 18 * 60),
                busy=((13 * 60 + 30, 14 * 60 + 30), (16 * 60 + 30, 17 * 60 + 30)), guest="Ana", invite=False,
                undo=status == "kept")
    base.update(over)
    return mf.ScreenCard(**base)


def email_card(status: str = "waiting", **over: Any) -> mf.ScreenCard:
    base = dict(id="c3", kind="email", status=status, title="Recap to Ana", to="Ana", tag="emailed_before",
                subject="Today's sync, next steps", body=BODY, send_name="Ana", call_at=0)
    base.update(over)
    return mf.ScreenCard(**base)


def live(**over: Any) -> mf.MeetingScreen:
    base = dict(
        phase="live", meeting_id="m1", title="Weekly sync with Ana", seconds=1060, booked=1800, mic=0.35, call=0.6,
        lines=lines(flags={6: "todo", 9: "calendar"}), cards=[todo_card("kept"), calendar_card("waiting")],
        markers=[mf.ScreenMarker(312, "notes"), mf.ScreenMarker(492, "todo", "kept"), mf.ScreenMarker(727, "notes"),
                 mf.ScreenMarker(1060, "calendar", "waiting")],
        notes=mf.ScreenNotes(topics=("Pilot numbers look good this week", "Sign-ups up again; fewer drop at the email step"),
                             todos=(("You: send Ana the deck by Fri", True),), upto=510, version=3))
    base.update(over)
    return mf.MeetingScreen(**base)


def summary(**over: Any) -> mf.ScreenSummary:
    base = dict(
        overview=OVERVIEW, overview_done=True,
        decisions=("Meet again on Tuesday at 3, after the review", "Keep the new sign-up page as it is"),
        decisions_done=True,
        actions=(("Send Ana the deck", "You · due Fri 4 Dec", "todo"),
                 ("Follow-up call", "Tue 8 Dec · 3:00 to 3:30 PM", "calendar"),
                 ("Recap email to Ana", "Written from this summary", "waiting")),
        actions_done=True,
        questions=("Who presents at the review next Thursday", "Weekly or monthly numbers in the deck"),
        questions_done=True, since_ms=8400, first_ms=2100, full_ms=8400)
    base.update(over)
    return mf.ScreenSummary(**base)


def ended(phase: str = "done", **over: Any) -> mf.MeetingScreen:
    base = dict(
        phase=phase, meeting_id="m1", title="Weekly sync with Ana", seconds=1920, booked=1800,
        lines=lines(flags={6: "todo", 9: "calendar"}),
        cards=[todo_card("kept"), calendar_card("kept"), email_card("waiting")],
        markers=[mf.ScreenMarker(312, "notes"), mf.ScreenMarker(492, "todo", "kept"), mf.ScreenMarker(727, "notes"),
                 mf.ScreenMarker(1060, "calendar", "kept"), mf.ScreenMarker(1880, "email", "waiting")],
        notes=mf.ScreenNotes(upto=1920, version=6), summary=summary(), audio_kept=False, delete_on="Fri 1 Jan")
    base.update(over)
    return mf.MeetingScreen(**base)


def recent() -> list[mf.ScreenMeeting]:
    return [
        mf.ScreenMeeting("m1", "Wed 2 Dec", "2:14 PM", "Weekly sync with Ana", 32,
                         (("Summary", "ok"), ("2 kept", "ok"), ("1 waiting", "am"), ("On today's board", "")), True),
        mf.ScreenMeeting("m2", "Mon 30 Nov", "11:00 AM", "Design review", 45, (("Summary", "ok"), ("4 kept", "ok"))),
        mf.ScreenMeeting("m3", "Fri 27 Nov", "4:30 PM", "Planning call", 20, (("Transcript only", ""),)),
        mf.ScreenMeeting("m4", "Thu 26 Nov", "9:30 AM", "Budget check-in", 25, (("Summary", "ok"), ("1 kept", "ok"))),
        mf.ScreenMeeting("m5", "Tue 24 Nov", "3:00 PM", "Project kickoff", 50, (("Summary", "ok"), ("6 kept", "ok"))),
    ]


def saved(**over: Any) -> mf.MeetingScreen:
    base = dict(recent=recent())
    base.update(over)
    return ended("saved", **base)


def idle(**over: Any) -> mf.MeetingScreen:
    base = dict(phase="idle", recent=recent()[1:], title="", seconds=0, booked=0, lines=(), cards=(), markers=(),
                summary=None)
    base.update(over)
    return mf.MeetingScreen(**base)


def frame(screen: mf.MeetingScreen, frame_id: str = "meeting") -> dict[str, Any]:
    return mf.from_live(screen, frame_id=frame_id)


LOOK = "JSON.stringify(board.meeting())"
HIDDEN_OR_MOVING = r"""JSON.stringify((function () {
  var root = document.documentElement, mt = document.getElementById('meeting');
  var moving = [], hidden = [];
  if (!mt) { return {moving: ['no screen'], hidden: [], off: root.classList.contains('motion-off')}; }
  function name(node) { return node.className.baseVal !== undefined ? node.className.baseVal : node.className; }
  Array.prototype.forEach.call(mt.querySelectorAll('*'), function (node) {
    var style = getComputedStyle(node);
    var anims = node.getAnimations ? node.getAnimations().filter(function (a) { return a.playState === 'running'; }) : [];
    if (anims.length) { moving.push(name(node) + ':' + (anims[0].animationName || 'transition')); }
    if (node.hasAttribute('hidden') || node.closest('[hidden]')) { return; }
    if (node.closest('.mt-card:not(.kept):not(.undone) .mt-mini, .mt-card.kept .mt-full, .mt-card.undone .mt-full')) { return; }
    if (style.display === 'none' || !node.getClientRects().length && style.display !== 'contents') { return; }
    if (style.visibility === 'hidden' || (parseFloat(style.opacity) === 0 && !/mt-beam|mt-stamp|mt-pulse/.test(name(node)))) {
      hidden.push(name(node) + ':' + style.opacity + ':' + style.visibility);
    }
  });
  return {moving: moving, hidden: hidden, off: root.classList.contains('motion-off')};
})())"""

CONTRAST = r"""JSON.stringify((function () {
  var mt = document.getElementById('meeting'), out = [];
  function parse(text) {
    var m = /rgba?\(([^)]+)\)/.exec(text);
    if (!m) { return null; }
    var p = m[1].split(',').map(function (v) { return parseFloat(v); });
    return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1];
  }
  function over(top, base) {
    var a = top[3];
    return [top[0] * a + base[0] * (1 - a), top[1] * a + base[1] * (1 - a), top[2] * a + base[2] * (1 - a), 1];
  }
  function groundOf(node) {
    var panel = node.closest('.mt-card:not(.kept):not(.undone)') ? [8, 6, 4, 1] : (node.closest('.cd-fr') ? [3, 9, 12, 1] : [0, 0, 0, 1]);
    var chain = [];
    for (var n = node; n && n !== mt.parentNode; n = n.parentNode) { chain.unshift(n); }
    chain.forEach(function (n) {
      var bg = parse(getComputedStyle(n).backgroundColor);
      if (bg && bg[3] > 0) { panel = over(bg, panel); }
    });
    return panel;
  }
  Array.prototype.forEach.call(mt.querySelectorAll('*'), function (node) {
    if (node.closest('[hidden], .cd-stamp, .cd-scan, .mt-ghost') || node.disabled || !node.getClientRects().length) { return; }
    var own = Array.prototype.filter.call(node.childNodes, function (c) { return c.nodeType === 3 && c.textContent.trim(); });
    if (!own.length) { return; }
    var style = getComputedStyle(node);
    if (style.visibility === 'hidden') { return; }
    var colour = parse(node instanceof SVGElement ? style.fill : style.color);
    if (!colour) { return; }
    var opacity = 1;
    for (var n = node; n && n !== mt.parentNode; n = n.parentNode) { opacity *= parseFloat(getComputedStyle(n).opacity); }
    var ground = groundOf(node);
    var fg = over([colour[0], colour[1], colour[2], colour[3] * opacity], ground);
    out.push([name(node), fg.slice(0, 3).map(Math.round), ground.slice(0, 3).map(Math.round), style.fontSize,
              own[0].textContent.trim().slice(0, 24)]);
  });
  function name(node) { return (node.className.baseVal !== undefined ? node.className.baseVal : node.className) || node.tagName; }
  return out;
})())"""


def meeting_case(make: Any, wait_until: Any, pump: Any, main_world: Any, settle_end: Any) -> dict[str, Any]:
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
    whys: list[list[str]] = []
    went: list[str] = []
    board.meetingRequested.connect(lambda frame_id, key, card, why: asked.append([frame_id, key, card]))
    board.meetingRequested.connect(lambda frame_id, key, card, why: whys.append([key, why]))
    board.goRequested.connect(went.append)
    stills = os.environ.get("JARVIS_PROBE_STILLS", "")

    def still(name: str) -> None:
        if stills:
            Path(stills).mkdir(parents=True, exist_ok=True)
            host.grab().save(str(Path(stills) / f"{name}.png"))

    def look() -> dict[str, Any]:
        return json.loads(main_world(board, LOOK) or "null") or {}

    def centre(selector: str, index: int = 0) -> QPoint:
        at = json.loads(main_world(board, "JSON.stringify((function () { var r = document.querySelectorAll(%s)[%d]"
                                          ".getBoundingClientRect(); return {x: r.left + r.width / 2, y: r.top + "
                                          "r.height / 2}; })())" % (json.dumps(selector), index)))
        return QPoint(int(at["x"]), int(at["y"]))

    def click(selector: str, index: int = 0) -> None:
        QTest.mouseClick(board.web_view().focusProxy(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         centre(selector, index))

    def orb(state: str, form: str = "badge") -> None:
        board.apply({"type": "orb", "state": state, "form": form, "muted": False, "offline": False, "dim": False,
                     "level": 0, "voice": 0})

    def show(screen: mf.MeetingScreen, seconds: float = 1.0) -> dict[str, Any]:
        sent = frame(screen)
        report.setdefault("protocol", []).append(bool(protocol.check_message(sent).text))
        board.apply(sent)
        pump(seconds)
        return look()

    def settled() -> None:                                    # the pointer and the keyboard away, so no hover shows
        QTest.mouseClick(board.web_view().focusProxy(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(700, 880))
        main_world(board, "document.activeElement && document.activeElement.blur && document.activeElement.blur(); 1")
        pump(0.3)

    def page(source: str) -> Any:
        return json.loads(main_world(board, "JSON.stringify((function () { %s })())" % source) or "null")

    def motion_look() -> dict[str, Any]:
        return json.loads(main_world(board, HIDDEN_OR_MOVING))

    board.apply({"type": "canvas", "clock": "Wed 2 Dec · 2:14 PM", "word": "Standby", "tone": "holo",
                 "approvals": 0, "buttons": CANVAS_BUTTONS, "briefing_new": False, "hold": "", "rec": "", "wake": "",
                 "meter": True})
    orb("idle")
    pump(1.0)
    report["no_screen"] = main_world(board, LOOK)                 # (null: nothing of it on the board)
    report["buttons"] = page("return Array.prototype.map.call(document.querySelectorAll('.c-tr .c-btn'), function (n)"
                             " { return n.hidden ? '' : n.textContent; }).filter(Boolean);")
    main_world(board, "Array.prototype.filter.call(document.querySelectorAll('.c-tr .c-btn'), function (n) "
                      "{ return n.textContent === 'Meeting'; })[0].focus(); 1")
    pump(0.2)
    QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Return)
    pump(0.3)
    report["go_meeting"] = list(went)

    # 1. before any call: the list of meetings and "Start a meeting"
    orb("idle")
    report["idle"] = show(idle(), 1.6)
    report["idle_orb"] = json.loads(main_world(board, "JSON.stringify(board.orb())"))
    report["idle_root"] = main_world(board, "document.documentElement.className")
    settled()

    # 2. live (lively): the captions, the ring, the notes, a kept to-do and a calendar card that waits
    orb("listening")
    show(live(cards=[todo_card("kept")], lines=lines(5), markers=[mf.ScreenMarker(312, "notes")],
              notes=mf.ScreenNotes(upto=300, version=1)), 1.2)
    orb("needs")
    report["live_card_in"] = show(live(), 0.35)
    report["live_glitch"] = motion_look()["moving"]
    del asked[:]
    click("#meeting .mt-card.waiting .cd-btn.allow")           # 0.35 s after the card came: its buttons are off
    pump(0.1)
    report["guard_first_press"] = [list(item) for item in asked]
    pump(2.4)
    report["live"] = look()
    report["live_moving"] = motion_look()["moving"]
    report["live_orb"] = json.loads(main_world(board, "JSON.stringify(board.orb())"))
    report["live_root"] = main_world(board, "document.documentElement.className")
    settled()
    still("part4-live")

    # 3. End call: the summary streams in (the stopwatch counts), then it is whole and the email card waits
    orb("thinking")
    streaming = ended("ending", cards=[todo_card("kept"), calendar_card("kept")],
                      summary=summary(overview="The pilot looks good and sign-ups are up again, mostly from the new",
                                      overview_done=False, decisions=(), decisions_done=False, actions=(),
                                      actions_done=False, questions=(), questions_done=False, since_ms=3200, first_ms=2100,
                                      full_ms=0))
    report["ending"] = show(streaming, 0.5)
    report["ending_moving"] = motion_look()["moving"]
    report["ending_running"] = report["ending"]["running"]
    orb("needs")
    report["done"] = show(ended("done"), GUARDED)
    pump(4.2)                                                 # (the summary's items come up one by one)
    report["done_after"] = look()
    report["done_orb"] = json.loads(main_world(board, "JSON.stringify(board.orb())"))
    settled()
    still("part4-done")

    # 4. saved: the list again, the new meeting slides in
    orb("idle")
    report["saved"] = show(saved(), 0.4)
    report["saved_sliding"] = motion_look()["moving"]
    pump(1.2)
    report["saved_after"] = look()
    settled()
    still("part4-saved")

    # 5. the same states with motion off: each at rest in its final look, nothing hidden, nothing moving
    board.set_motion("off")
    pump(0.4)
    report["off"] = {}
    for name, screen in (("idle", idle()), ("live", live()), ("ending", ended("ending")), ("done", ended("done")),
                         ("saved", saved())):
        orb({"idle": "idle", "live": "needs", "ending": "thinking", "done": "needs", "saved": "idle"}[name])
        report["off"][name] = {"look": show(screen, 0.9), "motion": motion_look(),
                               "contrast": json.loads(main_world(board, CONTRAST))}
        settled()
        if name == "live":
            still("part4-live-calm")
    report["off_root"] = main_world(board, "document.documentElement.className")

    # 5a. a new card's buttons are off for a fixed 700 ms with motion off too, and a click inside it asks nothing
    orb("listening")
    show(live(cards=[todo_card("kept")]), 0.8)
    orb("needs")
    report["guard_off_early"] = show(live(), 0.25)["cards"][-1]["buttons"]
    del asked[:]
    click("#meeting .mt-card.waiting .cd-btn.allow")
    pump(0.1)
    report["guard_off_press"] = [list(item) for item in asked]
    pump(GUARDED - 0.35)
    report["guard_off_late"] = look()["cards"][-1]["buttons"]

    # 5b. other window sizes: the ring stays between the columns, everything stays in the window, buttons are 44 px tall
    report["sizes"] = {}
    for size in ((1920, 1080), (1280, 720), (1100, 700)):
        host.resize(*size)
        board.setGeometry(0, 0, *size)
        pump(0.5)
        for name, screen in (("idle", idle()), ("live", live()), ("done", ended("done")), ("saved", saved())):
            found = show(screen, 0.5)
            found["buttons_boxes"] = page(
                "return Array.prototype.filter.call(document.querySelectorAll('#meeting .cd-btn, #meeting .mt-chk'), "
                "function (n) { return n.getClientRects().length > 0; }).map(function (n) { var r = n.getBoundingClientRect(); "
                "return [n.dataset.key || 'tick', Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]; });")
            found["panel_boxes"] = page(
                "return Array.prototype.filter.call(document.querySelectorAll('#meeting .cd-fr, #meeting .mt-col, "
                "#meeting .mt-strip'), function (n) { return n.getClientRects().length > 0; }).map(function (n) { var r = n."
                "getBoundingClientRect(); return [n.className, Math.round(r.left), Math.round(r.top), Math.round(r.width), "
                "Math.round(r.height)]; });")
            if name == "live":
                found["ring"] = page("var r = document.querySelector('#meeting .mt-ring0.dash').getBoundingClientRect(); "
                                     "return [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)];")
            found["cap"].pop("lines", None)
            found["cards"] = [{"cls": card["cls"], "box": card["box"]} for card in found["cards"]]
            report["sizes"][f"{size[0]}x{size[1]}-{name}"] = found
    host.resize(*SIZE)
    board.setGeometry(0, 0, *SIZE)
    pump(0.5)

    # 6. presses (lively): a real click posts the right request and the page changes nothing itself
    board.set_motion("lively")
    pump(0.3)
    orb("needs")
    show(live(), GUARDED + 0.2)                               # (a new card: its buttons come on after 700 ms)
    del asked[:]
    click("#meeting .mt-card.waiting .cd-btn.allow")
    pump(0.3)
    report["press_keep"] = [list(item) for item in asked]
    report["keep_held"] = look()["cards"][-1]
    del asked[:]
    click("#meeting .mt-card.waiting .cd-btn.stop")
    pump(0.2)
    report["press_while_held"] = [list(item) for item in asked]      # a second press is held until the app answers
    pump(3.3)                                                          # (the app never answered: the buttons come back)
    report["released"] = look()["cards"][-1]["buttons"]

    def release() -> None:
        """What the app does after a press: its next frame (the card failed, then waiting again) - the hold ends."""
        show(live(cards=[todo_card("kept"), calendar_card("failed")]), 0.2)
        show(live(), 0.3)

    # only an email card has Edit (a to-do or event card has no editor): none on the calendar card
    report["edit_on_calendar"] = page("return document.querySelectorAll('#meeting .mt-card.calendar .cd-btn.deny')"
                                      ".length;")
    del asked[:], whys[:]
    click("#meeting .mt-card.waiting .cd-btn.stop")
    pump(0.2)
    report["press_not_this"] = [list(item) for item in asked]
    report["press_not_this_why"] = [list(item) for item in whys]          # no words typed: no reason with the press
    release()
    # the optional reason beside Not this: typed in its own field, sent with that press only (a Keep never carries it)
    report["why_field"] = page("var i = document.querySelector('#meeting .mt-card.waiting .mt-reason'); "
                               "if (!i) { return null; } var r = i.getBoundingClientRect(); "
                               "var card = i.closest('.mt-card').getBoundingClientRect(); "
                               "return {tag: i.tagName, type: i.type, placeholder: i.placeholder, label: i.getAttribute('aria-label'), "
                               "max: i.maxLength, tab: i.tabIndex, shown: i.getClientRects().length > 0, "
                               "inside: r.left >= card.left && r.right <= card.right + 0.5, "
                               "before: Array.prototype.indexOf.call(i.parentNode.children, i) < "
                               "Array.prototype.indexOf.call(i.parentNode.children, i.parentNode.querySelector('.mt-acts')), "
                               "count: Array.prototype.filter.call(document.querySelectorAll('#meeting input'), "
                               "function (n) { return getComputedStyle(n).visibility !== 'hidden' && n.getClientRects().length > 0; }).length, "
                               "sig: [i.autocomplete, i.spellcheck]};")
    click("#meeting .mt-card.waiting .mt-reason")
    QTest.keyClicks(board.web_view().focusProxy(), "never book my mornings")
    pump(0.2)
    report["why_typed"] = page("return document.querySelector('#meeting .mt-card.waiting .mt-reason').value;")
    del asked[:], whys[:]
    click("#meeting .mt-card.waiting .cd-btn.allow")                      # Keep: the reason is not sent with it
    pump(0.2)
    report["why_with_keep"] = [list(item) for item in whys]
    release()
    del asked[:], whys[:]
    click("#meeting .mt-card.waiting .cd-btn.stop")
    pump(0.2)
    report["why_with_not_this"] = [list(item) for item in asked] + [list(item) for item in whys]
    release()
    click("#meeting .mt-card.waiting .mt-reason")
    QTest.keyClicks(board.web_view().focusProxy(), "p pin Delete")        # the board's own keys (P, Delete) never take typing
    pump(0.1)
    report["why_keys_typed"] = page("return document.querySelector('#meeting .mt-card.waiting .mt-reason').value;")
    outs = []
    board.focusOutRequested.connect(outs.append)
    QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Escape)     # Esc in the field puts the words away ...
    pump(0.2)
    report["why_after_escape"] = page("var i = document.querySelector('#meeting .mt-card.waiting .mt-reason'); "
                                      "return i ? i.value : null;")
    report["why_escape_outs"] = list(outs)                               # ... and is not the board's "back to the ask bar"
    del asked[:]
    click("#meeting .mt-chk")                                          # the invite tick: it shows at once
    pump(0.15)
    report["press_invite_on"] = [list(item) for item in asked]
    report["invite_on"] = look()["cards"][-1]["chk"]
    click("#meeting .mt-chk")
    pump(0.15)
    report["press_invite_off"] = [list(item) for item in asked][1:]
    report["invite_off"] = look()["cards"][-1]["chk"]
    del asked[:]
    click("#meeting .mt-card.kept .cd-btn.undo")
    pump(0.2)
    report["press_undo"] = [list(item) for item in asked]
    del asked[:]
    click("#meeting .mt-foot .cd-btn.stop")
    pump(0.2)
    report["press_stop_listening"] = [list(item) for item in asked]
    del asked[:]
    click("#meeting .mt-strip .cd-btn.deny")
    pump(0.2)
    report["press_end_call"] = [list(item) for item in asked]
    report["end_call_box"] = look()["buttons"]

    # a script's click is not the owner's: nothing is posted
    release()
    del asked[:]
    main_world(board, "document.querySelector('#meeting .mt-card.waiting .cd-btn.allow').click(); "
                      "document.querySelector('#meeting .mt-card.waiting .cd-btn.stop').dispatchEvent("
                      "new MouseEvent('click', {bubbles: true})); document.querySelector('#meeting .mt-chk').click(); 1")
    pump(0.3)
    report["script_click"] = [list(item) for item in asked]
    report["script_invite"] = look()["cards"][-1]["chk"]

    # the keyboard: Enter on a focused button presses it, and its ring shows
    main_world(board, "document.querySelector('#meeting .mt-card.waiting .cd-btn.stop').focus(); 1")
    pump(0.2)
    QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Tab)    # (the keyboard now: the focus ring shows)
    QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)
    pump(0.2)
    report["focus_ring"] = page("var n = document.activeElement; var s = getComputedStyle(n); return {cls: n.className, "
                                "outline: s.outlineStyle + ' ' + s.outlineWidth, root: document.documentElement.className};")
    del asked[:]
    QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Return)
    pump(0.3)
    report["press_edit_key"] = [list(item) for item in asked]
    release()

    # a second card: its own id; a click inside its 700 ms asks nothing, the old card's buttons are off too
    second = todo_card("waiting", id="c4", title="Book the room", detail="Mon 7 Dec", line=8, quote="", call_at=1100)
    show(live(cards=[todo_card("kept"), calendar_card("waiting"), second]), 0.25)
    report["guard_new"] = [(card["id"], [b["disabled"] for b in card["buttons"]]) for card in look()["cards"]]
    del asked[:]
    click("#meeting .mt-card.waiting .cd-btn.allow", 1)
    pump(0.1)
    report["guard_new_press"] = [list(item) for item in asked]
    pump(GUARDED - 0.3)
    del asked[:]
    click("#meeting .mt-card.waiting .cd-btn.allow", 1)
    pump(0.3)
    report["press_second"] = [list(item) for item in asked]
    pump(3.2)

    # the owner kept the to-do: the card turns green with Undo, a stamp, a ring, a glowing box flies to the notes
    show(live(cards=[todo_card("kept"), calendar_card("waiting"), todo_card("kept", id="c4", title="Book the room")]), 0.25)
    report["kept_now"] = page(
        "return {stamp: !!document.querySelector('#meeting .mt-stamp.on'), ghosts: document.querySelectorAll('#meeting "
        ".mt-ghost').length, shocks: document.querySelectorAll('#meeting .mt-shock.ok').length, "
        "cls: document.querySelectorAll('#meeting .mt-card')[2].className};")
    pump(1.4)
    report["kept_later"] = page("return {stamp: !!document.querySelector('#meeting .mt-stamp.on'), ghosts: "
                                "document.querySelectorAll('#meeting .mt-ghost').length};")

    # the call goes on: a new line rises, the notes grow (the new line is bright, a beam runs to the notes)
    more = lines(9, {6: "todo", 9: "calendar"}) + [mf.ScreenLine(10, "you", "Let me write that down while we talk.", 1090)]
    show(live(lines=more, notes=mf.ScreenNotes(
        topics=("Pilot numbers look good this week", "Sign-ups up again; fewer drop at the email step"),
        decisions=("Meet again Tuesday at 3",), todos=(("You: send Ana the deck by Fri", True),), upto=1080, version=4)), 0.3)
    report["more_lines"] = look()
    report["more_moving"] = motion_look()["moving"]
    pump(3.0)
    report["more_later"] = look()["beams"]

    # a different speaker, a partial line and the listening trouble words
    show(live(lines=more, listening="speech_missing", lag_ms=4200), 0.4)
    report["trouble"] = look()
    show(live(lines=more, listening="failing"), 0.3)
    report["trouble_failing"] = look()["where"]

    # done: every button, and the one that is off asks nothing
    orb("needs")
    show(ended("done"), GUARDED + 0.3)
    del asked[:]
    click("#meeting .mt-sumfoot .cd-btn:not(.deny)")
    pump(0.2)
    click("#meeting .mt-sumfoot .cd-btn.deny")
    pump(0.2)
    report["press_done"] = [list(item) for item in asked]
    pump(3.2)                                                 # (the app never answered: a held button comes back)
    del asked[:]
    click("#meeting .mt-card.email .cd-btn.allow")
    pump(0.2)
    report["press_send"] = [list(item) for item in asked]
    del asked[:]
    click("#meeting .mt-card.kept .cd-btn.undo", 1)
    pump(0.2)
    report["press_undo_second"] = [list(item) for item in asked]
    show(ended("done", disabled=frozenset({"delete_transcript"})), 0.4)
    report["done_disabled"] = [(b["key"], b["disabled"]) for b in look()["buttons"] if b["key"] and not b["hidden"]
                               and b["key"] in ("open_transcript", "delete_transcript")]
    del asked[:]
    click("#meeting .mt-sumfoot .cd-btn.deny")
    pump(0.2)
    report["press_off"] = [list(item) for item in asked]

    # saved: Keep it, All meetings, a row's Open - then the kept state, then the list before any call
    show(saved(), 0.5)
    del asked[:]
    click("#meeting .mt-list > .mt-where .cd-btn")
    pump(0.2)
    click("#meeting .mt-list > .cd-hd .cd-btn")
    pump(0.2)
    click("#meeting .mt-row .cd-btn", 1)
    pump(0.2)
    report["press_saved"] = [list(item) for item in asked]
    report["saved_row_labels"] = page("return Array.prototype.map.call(document.querySelectorAll('#meeting .mt-row .cd-btn'), "
                                      "function (n) { return n.getAttribute('aria-label'); });")
    report["saved_kept"] = show(saved(kept=True), 0.4)["buttons"]
    show(idle(), 0.8)
    del asked[:]
    click("#meeting .mt-list > .mt-where .cd-btn.open_project")
    pump(0.2)
    report["press_start"] = [list(item) for item in asked]
    show(idle(recent=()), 0.5)
    report["idle_empty"] = look()["list"]

    # 7. hostile words stay text; nothing of the data becomes markup or an attribute
    hostile = live(
        title="<b>Sync</b> <i>weekly</i>",
        lines=[mf.ScreenLine(1, "you", "<img src=x onerror=window.pwned=1> hello"), mf.ScreenLine(2, "others", "**bold** [x](https://example.org)")],
        cards=[todo_card("waiting", title="<u>Do it</u>", detail="<a href=https://example.org>soon</a>",
                         quote="<script>window.pwned=2</script>", line=1, note="<b>note</b>"),
               email_card("waiting", to="<img src=x onerror=window.pwned=3>", subject="<b>Hi</b>",
                          body="<a href=https://example.org>click</a> ↵ <script>window.pwned=4</script>")],
        notes=mf.ScreenNotes(topics=("<img src=x onerror=window.pwned=5>",), upto=60, version=9),
        markers=[])
    report["hostile"] = show(hostile, GUARDED)
    report["hostile_dom"] = page("var m = document.getElementById('meeting'); return {tags: Array.prototype.map.call("
                                 "m.querySelectorAll('img,script,a,u'), function (n) { return n.tagName; }), "
                                 "pwned: window.pwned === undefined, text: m.textContent.indexOf('<img src=x onerror=') >= 0 && "
                                 "m.textContent.indexOf('<script>window.pwned=4</script>') >= 0, attrs: Array.prototype.some.call(m.querySelectorAll('*'), "
                                 "function (n) { return Array.prototype.some.call(n.attributes, function (a) { return "
                                 "/script|onerror|example\\.org/.test(a.value); }); })};")

    # 8. the page refuses what the protocol refuses (sent straight to the page: the app's check is its own)
    def refused(message: dict[str, Any]) -> int:
        before = page("return board.counts().shape || 0;")
        main_world(board, "board.apply(%s); 1" % json.dumps(json.dumps(message)))
        return int(page("return board.counts().shape || 0;")) - int(before)

    good = frame(live())
    shown = look()["where"]
    report["refused"] = {}

    def mutate(**changes: Any) -> dict[str, Any]:
        return dict(good, body=dict(good["body"], **changes))

    first_card = good["body"]["cards"][1]
    bad_cases = {
        "phase": mutate(phase="paused"),
        "extra_key": mutate(extra=1),
        "missing_key": dict(good, body={k: v for k, v in good["body"].items() if k != "acts"}),
        "listening": mutate(listening="sleeping"),
        "device": mutate(device="tpu"),
        "mic_high": mutate(mic=101),
        "mic_float": mutate(mic=1.5),
        "seconds_negative": mutate(seconds=-1),
        "title_long": mutate(title="x" * 61),
        "lines_unsorted": mutate(lines=[dict(good["body"]["lines"][1]), dict(good["body"]["lines"][0])]),
        "lines_thirteen": mutate(lines=[dict(good["body"]["lines"][0], n=n) for n in range(13)]),
        "line_who": mutate(lines=[dict(good["body"]["lines"][0], who="robot")]),
        "line_long": mutate(lines=[dict(good["body"]["lines"][0], text="x" * 241)]),
        "card_status": mutate(cards=[dict(first_card, status="done")]),
        "card_kind": mutate(cards=[dict(first_card, kind="note")]),
        "card_cal_on_todo": mutate(cards=[dict(good["body"]["cards"][0], cal=first_card["cal"])]),
        "card_no_cal": mutate(cards=[dict(first_card, cal=None)]),
        "card_id_twice": mutate(cards=[dict(first_card), dict(first_card)]),
        "card_id_bad": mutate(cards=[dict(first_card, id="a b")]),
        "invite_no_guest": mutate(cards=[dict(first_card, cal=dict(first_card["cal"], guest="", invite=True))]),
        "mail_on_todo": mutate(cards=[dict(good["body"]["cards"][0], mail={"to": "", "tag": "", "subject": "", "body": "", "name": ""})]),
        "summary_on_live": mutate(summary=frame(ended("done"))["body"]["summary"]),
        "no_summary_on_done": dict(frame(ended("done")), body=dict(frame(ended("done"))["body"], summary=None)),
        "notes_key": mutate(notes={"topics": []}),
        "notes_long": mutate(notes=dict(good["body"]["notes"], topics=["x" * 121])),
        "recent_two_new": mutate(recent=[dict(row, new=True) for row in frame(saved())["body"]["recent"][:2]]),
        "act_unknown": mutate(acts=[{"key": "launch", "disabled": False}]),
        "act_twice": mutate(acts=[{"key": "end_call", "disabled": False}, {"key": "end_call", "disabled": False}]),
        "marker_kind": mutate(markers=[{"at": 1, "kind": "photo", "status": ""}]),
        "id_other": dict(good, id="meeting2"),
        "group": dict(good, group="g1"),
        "code_frame_while_meeting": None,
    }
    from tests.board_code_probe import body as code_body, frame as code_frame

    bad_cases["code_frame_while_meeting"] = code_frame(code_body("working"))
    for name, message in bad_cases.items():
        report["refused"][name] = refused(message)
    report["where_after_refusals"] = (shown, look()["where"])
    report["dropped"] = page("return board.counts();")

    # 9. the app takes the screen away: the board and the orb as they were
    board.apply({"type": "remove", "id": "meeting"})
    pump(1.5)
    report["removed"] = main_world(board, LOOK)
    report["removed_root"] = main_world(board, "document.documentElement.className")
    report["removed_orb"] = json.loads(main_world(board, "JSON.stringify(board.orb())"))
    settle_end(report, board)
    return report
