"""The CODE screen in the real canvas page (coder part 4), run by tests/board_probe.py's "code" case (started by
tests.test_board_lockdown._run, so QtWebEngine never starts inside the shared unittest process). Every name is invented
(a project called "planner-app" in C:\\Projects\\planner-app): nothing real is read, run or sent.

The bodies are plain dicts in the shape of board.protocol's ``_code_body`` (the app's own builder, coder/frames.py, is tested
in tests/test_coder_frames.py), so the page is tested on its own. ``code_case`` plays the four states of the owner-approved
mock (pick, working, needs your OK, done) and the five endings, presses every button with a real mouse click, and with
JARVIS_PROBE_STILLS set saves the stills (step1..step4, and the motion-off ones) of the 1440 x 900 window.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

CANVAS_BUTTONS = ["briefing", "board", "agents", "code", "live", "memory", "settings"]
PROJECT = "planner-app"
SIZE = (1440, 900)

LOG = [("READ", "src/ \u00b7 42 files", "lead", ""), ("SEARCH", "\"color\" \u00b7 31 matches", "lead", ""),
       ("EDIT", "src/styles/theme.css", "coder", ""), ("EDIT", "src/App.tsx", "coder", ""),
       ("WRITE", "src/components/ThemeSwitch.tsx", "coder", ""),
       ("ASK", "npm install --save-dev @testing-library/user-event", "coder", "ask"),
       ("WRITE", "tests/theme.test.tsx", "coder", ""), ("RUN", "npm test \u00b7 24 pass", "checker", "")]
FILES = [("styles/theme.css", 48, 2, False), ("App.tsx", 12, 1, False), ("components/ThemeSwitch.tsx", 27, 0, True),
         ("tests/theme.test.tsx", 31, 0, True)]
DIFF = ("components/ThemeSwitch.tsx", [
    ("+", "export function ThemeSwitch({ value, onChange }) {"), ("+", "  const options = [\"light\", \"dark\", \"system\"];"),
    ("+", "  return ("), ("+", "    <fieldset aria-label=\"Theme\">"),
    ("+", "      {options.map(o => <label key={o}>\u2026</label>)}"), ("+", "    </fieldset>);")])
DIFF_TWO = ("styles/theme.css", [("-", "  --bg: #ffffff;"), ("+", "  color-scheme: light dark;"),
                                 ("+", "  --bg: light-dark(#ffffff, #101318);")])
ASK = {"id": "ask1", "what": "Install a package", "detail": "npm install --save-dev @testing-library/user-event",
       "changes": "One package from npm, one line in package.json. Undo removes it.",
       "reason": "The new test needs it to click the switch.", "kind": "install", "agent": "coder"}
MODEL = "Opus leads \u00b7 Sonnet codes"
GUARDED = 0.95        # seconds to wait for a new card's buttons: the page keeps them off for a fixed 700 ms


def body(state: str, **over: Any) -> dict[str, Any]:
    """A "code" body (every key present) for ``state``; ``over`` changes what a case needs."""
    base: dict[str, Any] = {
        "state": state, "title": "Dark mode", "project": PROJECT, "model": MODEL,
        "ring": ["done", "done", "live", "", ""], "blocks": 15, "seconds": 220, "turns": 14, "max_turns": 60, "asks": 0,
        "files_total": 3, "now": "Writing the new colours and a switch for Settings",
        "log": [{"verb": v, "text": t, "agent": a, "tone": tone} for v, t, a, tone in LOG[:5]],
        "files": [{"name": n, "added": a, "removed": r, "new": new} for n, a, r, new in FILES[:3]],
        "diff": {"file": DIFF[0], "lines": [{"sign": s, "text": t} for s, t in DIFF[1]]},
        "ask": None, "end": None, "pick": None, "reason": "", "acts": [{"key": "stop", "disabled": False}],
    }
    if state == "waits":
        base.update(ring=["done", "done", "wait", "", ""], blocks=15, seconds=241, asks=1, ask=dict(ASK),
                    now="Waiting for your OK to install a package",
                    acts=[{"key": "allow", "disabled": False}, {"key": "deny", "disabled": False},
                          {"key": "stop", "disabled": False}])
    elif state == "done":
        base.update(ring=["done"] * 5, blocks=30, seconds=372, asks=1, files_total=4,
                    now="Finished. The app starts and the switch works.",
                    log=[{"verb": v, "text": t, "agent": a, "tone": tone} for v, t, a, tone in LOG],
                    files=[{"name": n, "added": a, "removed": r, "new": new} for n, a, r, new in FILES],
                    end={"title": "Dark mode is in", "tests": "ok", "ran": 24, "passed": 24, "failed": 0,
                         "summary": "Planner-app follows the Windows light or dark setting, and Settings has a switch. "
                                    "One test added, one package installed with your OK.",
                         "branch": "jarvis/dark-mode", "git": True},
                    acts=[{"key": "open_project", "disabled": False}, {"key": "see_changes", "disabled": False},
                          {"key": "open_pr", "disabled": False}, {"key": "undo", "disabled": False}])
    base.update(over)
    return base


def pick_body() -> dict[str, Any]:
    """The picker's body, made by the app's own builder (no job state in it)."""
    from briefing_reader.coder import frames as coder_frames

    built = coder_frames.from_picker(
        [coder_frames.Candidate("pa", PROJECT, "C:\\Projects\\planner-app",
                                coder_frames.project_tags(opened="Opened today", git=True, tests=True), best=True),
         coder_frames.Candidate("po", "planner-old", "C:\\Archive\\planner-old",
                                coder_frames.project_tags(opened="March", git=False))],
        question="Which planner app?", heard="Jarvis, add dark mode to my planner app.")
    assert built is not None
    return built.frame["body"]


def frame(code_body: dict[str, Any], frame_id: str = "code") -> dict[str, Any]:
    metas = {"pick": "New job", "working": "Working", "waits": "Needs your OK", "done": "Done"}
    return {"type": "frame", "id": frame_id, "kind": "code", "title": code_body.get("title") or "Coding job",
            "meta": metas.get(code_body.get("state"), "Ended"), "body": code_body, "status": "ok", "status_text": "",
            "status_meta": "", "waits": "", "changed": False, "pinned": False, "closed": False}


LOOK = "JSON.stringify(board.code())"
HIDDEN_OR_MOVING = r"""JSON.stringify((function () {
  var root = document.documentElement, cd = document.getElementById('code');
  var moving = [], hidden = [];
  if (!cd) { return {moving: ['no screen'], hidden: [], off: root.classList.contains('motion-off')}; }
  Array.prototype.forEach.call(cd.querySelectorAll('*'), function (node) {
    var style = getComputedStyle(node);
    var anims = node.getAnimations ? node.getAnimations().filter(function (a) { return a.playState === 'running'; }) : [];
    if (anims.length) { moving.push((node.className.baseVal !== undefined ? node.className.baseVal : node.className) + ':' + (anims[0].animationName || 'transition')); }
    if (node.hasAttribute('hidden') || node.closest('[hidden]')) { return; }
    if (style.display === 'none' || !node.getClientRects().length && style.display !== 'contents') { return; }
    if (style.visibility === 'hidden' || (parseFloat(style.opacity) === 0 && !/cd-pulse|cd-glow|cd-beam|cd-stamp|cd-bar/.test(node.className.baseVal !== undefined ? node.className.baseVal : node.className))) {
      hidden.push((node.className.baseVal !== undefined ? node.className.baseVal : node.className) + ':' + style.opacity);
    }
  });
  return {moving: moving, hidden: hidden, off: root.classList.contains('motion-off')};
})())"""


CONTRAST = r"""JSON.stringify((function () {
  var cd = document.getElementById('code'), out = [];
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
    var panel = node.closest('.cd-ask') ? [13, 9, 3, 1] : (node.closest('.cd-fr, .cd-chip, .cd-cand') ? [3, 9, 12, 1] :
      (node.closest('.cd-you') ? [13, 9, 3, 1] : [0, 0, 0, 1]));
    var chain = [];
    for (var n = node; n && n !== cd.parentNode; n = n.parentNode) { chain.unshift(n); }
    chain.forEach(function (n) {
      var bg = parse(getComputedStyle(n).backgroundColor);
      if (bg && bg[3] > 0) { panel = over(bg, panel); }
    });
    return panel;
  }
  Array.prototype.forEach.call(cd.querySelectorAll('*'), function (node) {
    if (node.closest('.cd-dim, [hidden], .cd-stamp, .cd-wv, .cd-scan') || node.disabled || !node.getClientRects().length) { return; }
    var own = Array.prototype.filter.call(node.childNodes, function (c) { return c.nodeType === 3 && c.textContent.trim(); });
    if (!own.length) { return; }
    var style = getComputedStyle(node);
    var colour = parse(node instanceof SVGElement ? style.fill : style.color);
    if (!colour) { return; }
    var opacity = 1;
    for (var n = node; n && n !== cd.parentNode; n = n.parentNode) { opacity *= parseFloat(getComputedStyle(n).opacity); }
    var ground = groundOf(node);
    var fg = over([colour[0], colour[1], colour[2], colour[3] * opacity], ground);
    out.push([(node.className.baseVal !== undefined ? node.className.baseVal : node.className) || node.tagName,
              fg.slice(0, 3).map(Math.round), ground.slice(0, 3).map(Math.round), style.fontSize,
              own[0].textContent.trim().slice(0, 24)]);
  });
  return out;
})())"""


def ended(state: str, **over: Any) -> dict[str, Any]:
    """An ended job's body: what the end card needs, and the buttons of that ending."""
    end = {"title": "", "tests": "", "ran": 0, "passed": 0, "failed": 0, "summary": "", "branch": "jarvis/dark-mode",
           "git": True}
    acts = {"stopped": ["see_changes", "undo", "close"], "scrapped": ["see_changes", "close"],
            "backtracked": ["see_changes", "undo", "close"], "capped": ["see_changes", "undo", "close"],
            "failed": ["close"]}[state]
    base = body(state, ring=["done", "done", "", "", ""], now="", end=end, blocks=12,
                acts=[{"key": key, "disabled": False} for key in acts])
    base.update(over)
    if "end" in over:
        base["end"] = dict(end, **over["end"])
    return base


def code_case(make: Any, wait_until: Any, pump: Any, main_world: Any, settle_end: Any) -> dict[str, Any]:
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
    board.codeRequested.connect(lambda frame_id, key, ask: asked.append([frame_id, key, ask]))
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

    def show(code_body: dict[str, Any], seconds: float = 1.0) -> dict[str, Any]:
        sent = frame(code_body)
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

    def release(code_body: dict[str, Any]) -> None:
        """What the app does after a press: its next frame (another state, then this one) - the page's hold ends."""
        other = body("working") if code_body["state"] != "working" else body("waits")
        board.apply(frame(other))
        pump(0.15)
        show(code_body, GUARDED if code_body["state"] == "waits" else 0.3)    # (a card's buttons are off for 700 ms)

    def motion_look() -> dict[str, Any]:
        return json.loads(main_world(board, HIDDEN_OR_MOVING))

    board.apply({"type": "canvas", "clock": "Mon 30 Nov · 4:12 PM", "word": "Standby", "tone": "holo",
                 "approvals": 0, "buttons": CANVAS_BUTTONS, "briefing_new": False, "hold": "", "rec": "", "wake": "",
                 "meter": True})
    orb("idle")
    pump(1.0)
    report["no_screen"] = main_world(board, LOOK)                 # (null: nothing of it on the board)
    report["buttons"] = page("return Array.prototype.map.call(document.querySelectorAll('.c-tr .c-btn'), function (n)"
                             " { return n.hidden ? '' : n.textContent; }).filter(Boolean);")
    code_index = report["buttons"].index("Code")
    report["go_code"] = None
    main_world(board, "Array.prototype.filter.call(document.querySelectorAll('.c-tr .c-btn'), function (n) "
                      "{ return n.textContent === 'Code'; })[0].focus(); 1")
    pump(0.2)
    QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Return)
    pump(0.3)
    report["go_code"] = list(went)
    report["code_index"] = code_index

    # 1. the picker (lively): the orb a little smaller, the question, the two folders on beams
    orb("listening")
    report["pick"] = show(pick_body(), 1.8)
    report["pick_orb"] = json.loads(main_world(board, "JSON.stringify(board.orb())"))
    report["pick_root"] = main_world(board, "document.documentElement.className")
    report["pick_moving"] = motion_look()["moving"]
    settled()
    still("step1")

    # 2. working (lively): the ring, the lead's words typed in, the newest file on its beam
    orb("thinking")
    report["working"] = show(body("working"), 0.5)
    report["working_typing"] = page("return document.querySelector('#code .cd-nowt').textContent.length;")
    pump(1.8)
    report["working_after"] = look()
    report["working_orb"] = json.loads(main_world(board, "JSON.stringify(board.orb())"))
    report["working_moving"] = motion_look()["moving"]
    settled()
    still("step2")

    # 3. the amber card (lively): glitches in, the orb "needs"
    orb("needs")
    report["waits"] = show(body("waits"), 0.3)
    report["waits_glitch"] = motion_look()["moving"]
    del asked[:]
    click("#code .cd-btn.allow")                              # a click on the card 0.3 s after it came: the buttons are off
    pump(0.1)
    report["guard_first_press"] = [list(item) for item in asked]
    pump(1.5)
    report["waits_after"] = look()
    settled()
    still("step3")

    # 3b. Jarvis's own "Open a PR…" confirm card: its own words (not Claude Code's), no 10-minute line, no Stop
    pr_ask = dict(ASK, id="pr1", what="Push the branch and open a pull request", reason="", kind="pr", agent="lead",
                  detail="github.com/example/planner-app · jarvis/dark-mode → main",
                  changes="styles/theme.css, App.tsx and 2 more")
    show(body("working"), 0.3)                                # (the job came back to work first: not a card on a card)
    show(body("waits", ask=pr_ask, acts=[{"key": "allow", "disabled": False}, {"key": "deny", "disabled": False}]),
         0.6)
    report["pr_card"] = page(
        "var a = document.querySelector('#code .cd-ask'); return {head: a.querySelector('.cd-hd-t').textContent,"
        " title: a.querySelector('.cd-ah').textContent, timeout: a.querySelector('.cd-timeout').hidden,"
        " acts: Array.prototype.map.call(a.querySelectorAll('.cd-acts button'), function (b) { return b.textContent; })};")

    # 4. done (lively): the numbers count up
    orb("idle")
    report["done"] = show(body("done"), 0.35)
    report["done_counting"] = page("return document.querySelector('#code .cd-fact .cd-v span').textContent;")
    pump(1.6)
    report["done_after"] = look()
    settled()
    still("step4")

    # 5. the same states with motion off: each at rest in its final look, nothing hidden, nothing moving
    board.set_motion("off")
    pump(0.4)
    report["off"] = {}
    for name, code_body, shape in (("pick", pick_body(), "pick"), ("working", body("working"), "working"),
                                   ("waits", body("waits"), "waits"), ("done", body("done"), "done")):
        orb({"pick": "listening", "working": "thinking", "waits": "needs", "done": "idle"}[name])
        report["off"][name] = {"look": show(code_body, 0.8), "motion": motion_look(),
                               "contrast": json.loads(main_world(board, CONTRAST))}
        settled()
        if name in ("waits", "working"):
            still(f"step{2 if name == 'working' else 3}-motion-off")
    report["off_root"] = main_world(board, "document.documentElement.className")

    # 5a. a new card's buttons are off for a fixed 700 ms with motion off too, and a click inside it asks nothing
    orb("needs")
    report["guard_off_early"] = show(body("waits"), 0.25)["ask"]["acts"]
    del asked[:]
    click("#code .cd-btn.allow")
    pump(0.1)
    report["guard_off_press"] = [list(item) for item in asked]
    pump(GUARDED - 0.35)
    report["guard_off_late"] = look()["ask"]["acts"]

    # 5b. other window sizes: the columns stay out of the ring, everything stays in the window, buttons are 44 px tall
    report["sizes"] = {}
    for size in ((1920, 1080), (1280, 720), (1100, 700)):
        host.resize(*size)
        board.setGeometry(0, 0, *size)
        pump(0.5)
        for name, code_body in (("pick", pick_body()), ("working", body("working")), ("waits", body("waits")),
                                ("done", body("done"))):
            found = show(code_body, 0.5)
            found["buttons_boxes"] = page(
                "return Array.prototype.filter.call(document.querySelectorAll('#code .cd-btn'), function (n) { "
                "return n.getClientRects().length > 0; }).map(function (n) { var r = n.getBoundingClientRect(); "
                "return [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]; });")
            found["panel_boxes"] = page(
                "return Array.prototype.filter.call(document.querySelectorAll('#code .cd-fr, #code .cd-chip, #code "
                ".cd-cand'), function (n) { return n.getClientRects().length > 0; }).map(function (n) { var r = n."
                "getBoundingClientRect(); return [n.className, Math.round(r.left), Math.round(r.top), Math.round(r."
                "width), Math.round(r.height)]; });")
            found.pop("log", None)
            found.pop("diff", None)
            report["sizes"][f"{size[0]}x{size[1]}-{name}"] = found
    host.resize(*SIZE)
    board.setGeometry(0, 0, *SIZE)
    pump(0.5)

    # 6. the five endings (plain words, the right buttons)
    report["ends"] = {}
    for name, code_body in (
            ("stopped", ended("stopped")),
            ("stopped_unchanged", ended("stopped", files=[], files_total=0, end={"branch": ""},
                                        acts=[{"key": "close", "disabled": False}])),
            ("scrapped", ended("scrapped", files=[], files_total=0)),
            ("backtracked", ended("backtracked")),
            ("capped_turns", ended("capped", reason="turns", turns=60)),
            ("capped_time", ended("capped", reason="time", seconds=1800)),
            ("failed_start", ended("failed", reason="start", files=[], files_total=0, acts=[{"key": "close",
                                                                                              "disabled": False}])),
            ("failed_error", ended("failed", reason="error")),
            ("done_tests_failed", body("done", end={"title": "Dark mode is in", "tests": "bad", "ran": 24, "passed": 22,
                                                  "failed": 2, "summary": "Two tests fail.", "branch": "", "git": False},
                                      acts=[{"key": "open_project", "disabled": False},
                                            {"key": "see_changes", "disabled": False},
                                            {"key": "no_remote", "disabled": True}]))):
        orb("idle")
        report["ends"][name] = show(code_body, 0.6)
        if name in ("stopped", "failed_start", "capped_time", "done_tests_failed"):
            report["ends"][name]["contrast"] = json.loads(main_world(board, CONTRAST))
        if name in ("stopped", "failed_start", "capped_time"):
            settled()
            still(f"end-{name}")

    # 7. presses: a real click posts the right request and the page changes nothing itself
    orb("needs")
    show(body("waits"), GUARDED)                              # (a new card: its buttons come on after 700 ms)
    del asked[:]
    click("#code .cd-btn.allow")
    pump(0.3)
    report["press_allow"] = [list(item) for item in asked]
    report["allow_held"] = look()["ask"]["acts"]
    report["allow_stamp"] = look()["ask"]["stamp"]
    report["allow_state_after"] = look()["state"]                    # (the app's frame has not come: still the card)
    del asked[:]
    click("#code .cd-btn.deny")
    pump(0.2)
    report["press_while_held"] = [list(item) for item in asked]      # a second press is held until the app answers
    pump(3.3)                                                          # (the app never answered: the buttons come back)
    report["released"] = look()["ask"]["acts"]
    del asked[:]
    click("#code .cd-btn.deny")
    pump(0.3)
    report["press_deny"] = [list(item) for item in asked]
    release(body("waits"))
    del asked[:]
    click("#code .cd-btn.stop")
    pump(0.3)
    report["press_stop_card"] = [list(item) for item in asked]
    release(body("waits"))

    # a card that offers "Allow for this job" (less friction B2): a second button, answering under the card's own id
    offered = body("waits", acts=[{"key": "allow", "disabled": False}, {"key": "allow_job", "disabled": False},
                                  {"key": "deny", "disabled": False}, {"key": "stop", "disabled": False}])
    show(offered, GUARDED)
    report["offer_acts"] = [[act["key"], act["text"], act["disabled"]] for act in look()["ask"]["acts"]]
    del asked[:]
    click("#code .cd-btn.allow_job")
    pump(0.3)
    report["press_allow_job"] = [list(item) for item in asked]
    report["allow_job_stamp"] = look()["ask"]["stamp"]
    release(body("waits"))

    # a script's click is not the owner's: nothing is posted
    del asked[:]
    main_world(board, "document.querySelector('#code .cd-btn.allow').click(); document.querySelector('#code .cd-btn.deny')"
                      ".dispatchEvent(new MouseEvent('click', {bubbles: true})); 1")
    pump(0.3)
    report["script_click"] = [list(item) for item in asked]

    # the keyboard: Enter on a focused button presses it, and its ring shows
    main_world(board, "document.querySelector('#code .cd-btn.allow').focus(); 1")
    pump(0.2)
    QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Tab)    # (the keyboard now: the focus ring shows)
    QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)
    pump(0.2)
    report["focus_ring"] = page("var n = document.activeElement; var s = getComputedStyle(n); return {cls: n.className, "
                                "outline: s.outlineStyle + ' ' + s.outlineWidth, root: document.documentElement.className};")
    del asked[:]
    QTest.keyClick(board.web_view().focusProxy(), Qt.Key.Key_Return)
    pump(0.3)
    report["press_allow_key"] = [list(item) for item in asked]
    release(body("waits"))

    # a new card (another id) is answered under its own id
    card = body("waits")
    card["ask"] = dict(ASK, id="ask2", what="Run a command", kind="command", detail="python -m pytest -q")
    show(body("waits"), GUARDED)                              # (ask1 shown, its buttons on)
    report["guard_first_head"] = look()["ask"]["head"]
    show(card, 0.2)                                           # ask2 replaces it at once, under the owner's click
    report["guard_new"] = look()["ask"]
    del asked[:]
    click("#code .cd-btn.allow")
    pump(0.1)
    report["guard_new_press"] = [list(item) for item in asked]    # inside the 700 ms: nothing is asked
    pump(GUARDED - 0.3)
    report["guard_new_late"] = look()["ask"]
    del asked[:]
    click("#code .cd-btn.allow")
    pump(0.3)
    report["press_allow_second"] = [list(item) for item in asked]
    release(card)

    # working: Stop is in the header band
    show(body("working"), 0.6)
    report["working_stop"] = look()["stop"]
    del asked[:]
    click("#code .cd-strip .cd-btn.stop")
    pump(0.3)
    report["press_stop"] = [list(item) for item in asked]
    release(body("working"))

    # the picker: Use this one (each folder), Never mind
    show(pick_body(), 0.6)
    report["pick_look"] = look()["pick"]
    del asked[:]
    click("#code .cd-cand .cd-btn.pick", 1)
    pump(0.3)
    report["press_pick"] = [list(item) for item in asked]
    release(pick_body())
    del asked[:]
    click("#code .cd-pickbar .cd-btn.cancel")
    pump(0.3)
    report["press_cancel"] = [list(item) for item in asked]
    release(pick_body())

    # done: every button, and the one that is off asks nothing
    done_body = body("done", acts=[{"key": "open_project", "disabled": False}, {"key": "see_changes", "disabled": False},
                                   {"key": "no_remote", "disabled": True}, {"key": "undo", "disabled": False}])
    show(done_body, 0.6)
    report["done_acts"] = [(a["key"], a["text"], a["disabled"]) for a in look()["end"]["acts"]]
    report["done_boxes"] = [a["box"] for a in look()["end"]["acts"]]
    del asked[:]
    for key in ("open_project", "see_changes", "no_remote", "undo"):
        click(f"#code .cd-end .cd-btn.{key}")
        pump(0.25)
        release(done_body)
    report["press_done"] = [list(item) for item in asked]
    show(body("done", acts=[{"key": "open_project", "disabled": False}, {"key": "see_changes", "disabled": False},
                            {"key": "open_pr", "disabled": False}]), 0.6)
    del asked[:]
    click("#code .cd-end .cd-btn.open_pr")
    pump(0.3)
    report["press_pr"] = [list(item) for item in asked]
    release(ended("stopped"))
    show(ended("stopped"), 0.6)
    del asked[:]
    click("#code .cd-end .cd-btn.close")
    pump(0.3)
    report["press_close"] = [list(item) for item in asked]
    pump(0.1)

    # 8. hostile words stay text; nothing of the data becomes markup or an attribute
    hostile = body("waits", title="<b>Dark</b> mode", project="<i>app</i>", now="<img src=x onerror=window.pwned=1>",
                   log=[{"verb": "NOTE", "text": "<script>window.pwned=2</script>", "agent": "lead", "tone": ""}],
                   ask=dict(ASK, what="<u>Do it</u>", detail="<img src=x onerror=window.pwned=3>",
                            reason="<a href=https://example.org>why</a>", changes="**bold**"))
    report["hostile"] = show(hostile, 0.8)
    report["hostile_dom"] = page("var cd = document.getElementById('code'); return {tags: Array.prototype.map.call("
                                 "cd.querySelectorAll('img,script,a,u'), function (n) { return n.tagName; }), "
                                 "pwned: window.pwned === undefined, attrs: Array.prototype.some.call(cd.querySelectorAll('*'), "
                                 "function (n) { return Array.prototype.some.call(n.attributes, function (a) { return "
                                 "/script|onerror|example\\.org/.test(a.value); }); })};")

    # 9. the page refuses what the protocol refuses (sent straight to the page: the app's check is its own)
    def refused(message: dict[str, Any]) -> int:
        before = page("return board.counts().shape || 0;")
        main_world(board, "board.apply(%s); 1" % json.dumps(json.dumps(message)))
        return int(page("return board.counts().shape || 0;")) - int(before)

    good = frame(body("working"))
    shown = look()["title"]
    report["refused"] = {}
    bad_cases = {
        "state": dict(good, body=dict(good["body"], state="running")),
        "extra_key": dict(good, body=dict(good["body"], extra=1)),
        "missing_key": dict(good, body={k: v for k, v in good["body"].items() if k != "diff"}),
        "ring_four": dict(good, body=dict(good["body"], ring=["done", "", "", ""])),
        "ring_word": dict(good, body=dict(good["body"], ring=["done", "x", "", "", ""])),
        "blocks": dict(good, body=dict(good["body"], blocks=31)),
        "title_long": dict(good, body=dict(good["body"], title="x" * 61)),
        "now_long": dict(good, body=dict(good["body"], now="x" * 91)),
        "ask_on_working": dict(good, body=dict(good["body"], ask=dict(ASK))),
        "no_ask_on_waits": dict(frame(body("waits")), body=dict(body("waits"), ask=None)),
        "end_on_working": dict(good, body=dict(good["body"], end=ended("stopped")["end"])),
        "pick_on_working": dict(good, body=dict(good["body"], pick=pick_body()["pick"])),
        "act_unknown": dict(good, body=dict(good["body"], acts=[{"key": "launch", "disabled": False}])),
        "act_twice": dict(good, body=dict(good["body"], acts=[{"key": "stop", "disabled": False},
                                                              {"key": "stop", "disabled": False}])),
        "log_verb": dict(good, body=dict(good["body"], log=[{"verb": "PUSH", "text": "x", "agent": "lead", "tone": ""}])),
        "diff_sign": dict(good, body=dict(good["body"], diff={"file": "a", "lines": [{"sign": "~", "text": "x"}]})),
        "file_number": dict(good, body=dict(good["body"], files=[{"name": "a", "added": 1.5, "removed": 0, "new": False}])),
        "id_other": dict(good, id="code2"),
        "group": dict(good, group="g1"),
    }
    for name, message in bad_cases.items():
        report["refused"][name] = refused(message)
    report["title_after_refusals"] = (shown, look()["title"])
    report["dropped"] = page("return board.counts();")

    # 10. the app takes the screen away: the board and the orb as they were
    board.apply({"type": "remove", "id": "code"})
    pump(1.2)
    report["removed"] = main_world(board, LOOK)
    report["removed_root"] = main_world(board, "document.documentElement.className")
    report["removed_orb"] = json.loads(main_world(board, "JSON.stringify(board.orb())"))

    report["asked_all"] = asked
    settle_end(report, board)
    return report
