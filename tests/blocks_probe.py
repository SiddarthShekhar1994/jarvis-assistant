"""One case of the briefing blocks' page (briefing_reader.board.blocks_view.BlocksView) with the real web engine, run in a
process of its own by tests/test_blocks_page.py, so QtWebEngine never starts inside the shared unittest process.

    python -B tests/blocks_probe.py <case> [screenshot folder]      prints one JSON line (the case's findings)

Cases:
    page    the real page offscreen: parts whose strings are markup render as text and load nothing; open / fill / acts /
            rest do what the mock does (the block opens and glows, its row fills, the buttons come in, the finished block
            dims, rest shows every block whole with its buttons); a button posts its act, part, row and token and nothing
            else, a forged request on a second channel is dropped; "Full text" asks for the full text; then the worst
            case, script running in the page itself, tries every way out and gets none; off motion plays the end state
    orb     motion fixes part C1: the strip's small orb is a canvas drawn crisp (its pixels are the screen's), drawn at 30 Hz at
            most, not while the page is hidden, one still picture with motion off; and a part that has been read dims by
            opacity alone (no filter)
    canvas  the app in its canvas mode ([look] board = true), 1920x1080 and 1536x864: how the blocks lay out and fit, and the
            screenshots blocks-canvas-reading.png / -rest.png
    shots   the whole app offscreen (tests.ui_fakes.AppHarness: nothing real reached) with the real page on the BRIEFING
            screen: the player's signals (fake) read a rundown, one screenshot mid-reading (a block open, a row filling)
            and one at rest, written to the folder given (made-up names only)
    hud     part B: the app on the desktop HUD (AppHarness, the HUD's fake-less offscreen windows), "pull up my briefing" said
            to Ask: the real page in the column window (blocks_hud.HudColumn) in its "hud" layout. A part that has been read
            folds to a one-line strip while the next one is full, the end keeps the question and the top items open, a click
            on a strip opens it, the Close button and Esc ask to close (and the reading stops), the window is solid; and the
            screenshots blocks-hud-reading.png / blocks-hud-rest.png (the column on a plain dark 1920x1080 stand-in)
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

HOSTILE = "<img src=http://example.com/x.png onerror=window.pwned=1><script>window.pwned=2</script> javascript:window.pwned=3"
TOKENS = {"items": ["a1b2c3d4", "0f0f0f0f", "12345678"], "week": ["deadbeef"], "opps": ["cafebabe", "0badf00d"],
          "ask": ["abcdef01"], "news": ["99999999"]}


def sample_parts() -> list[Any]:
    """Made-up parts (blocks.BlockPart) with the page's own states: items, the week, opportunities, a question, newsletters."""
    from briefing_reader import blocks

    row = blocks.BlockRow
    items = blocks.BlockPart("items", "01 // Top items", "Three things today", (
        row(line="Set up your Northwind account", src="CAREER", sub="You start Tuesday.", chip="Tue", tone="a",
            acts=("open", "done", "not_important"), host="www.example.com", token=TOKENS["items"][0], what="item"),
        row(line=HOSTILE, src="SCHOOL", sub=HOSTILE, chip="Today", tone="a", acts=("send", "edit", "done"),
            token=TOKENS["items"][1], what="item"),
        row(line="Pay the Tailspin club dues", src="EXTRACURRICULAR", sub="Due Friday.", acts=("done", "not_important"),
            token=TOKENS["items"][2], what="item")))
    week = blocks.BlockPart("week", "02 // This week", "Four deadlines", (
        row(line="Essay final", src="Tue 11 PM", what="deadline", day=1, token=TOKENS["week"][0]),
        row(line="Lab report", src="Wed", what="deadline", day=2, token=TOKENS["week"][0]),
        row(line="Quiz two", src="Wed", what="deadline", day=2, token=TOKENS["week"][0]),
        row(line="Club dues", src="Fri", what="deadline", day=4, token=TOKENS["week"][0])),
        foot=("open_week",), count=4, days=(
            blocks.BlockDay("Mon", today=True), blocks.BlockDay("Tue", count=1, mark="Essay final"),
            blocks.BlockDay("Wed", count=2, mark="Lab report +1", hot=True), blocks.BlockDay("Thu"),
            blocks.BlockDay("Fri", count=1, mark="Club dues"), blocks.BlockDay("Sat"), blocks.BlockDay("Sun")))
    opps = blocks.BlockPart("opps", "03 // Opportunities", "Two opportunities", (
        row(line="Data intern", src="Fabrikam", sub="Closes Friday; asks for Python and SQL.", tags=("Remote",),
            acts=("open",), host="jobs.example.com", token=TOKENS["opps"][0], what="opportunity"),
        row(line="AI fellowship", src="Litware", sub="Two essays and one reference.", tags=("Austin",), acts=("open",),
            token=TOKENS["opps"][1], what="opportunity")), foot=("open_all",))
    ask = blocks.BlockPart("ask", "04 // A question", "Is this important?", (
        row(line="The Contoso hackathon shows an old date. Still on?", acts=("yes", "already_done", "not_important"),
            token=TOKENS["ask"][0], what="question"),), amber=True)
    news = blocks.BlockPart("news", "05 // Newsletters", "Newsletters, in short", (
        row(line="Small teams ship faster with plain tools.", src="Tech Weekly", token=TOKENS["news"][0],
            what="newsletter"),))
    return [items, week, opps, ask, news]


# Script in the page's own main world: every way out it could try (shared with the board's own probe).
def attempts() -> str:
    from tests.board_probe import ATTEMPTS

    return ATTEMPTS


def main(case: str, shots: str = "") -> dict[str, Any]:
    from briefing_reader import snapshot_engine, snapshots

    motion_flag = "--force-prefers-no-reduced-motion"
    snapshots.CHROMIUM_FLAGS = (*snapshots.CHROMIUM_FLAGS, motion_flag)
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(snapshots.OFFLINE_FLAGS)
    snapshot_engine.prepare_application()
    from briefing_reader.board import scheme

    registered = scheme.register_scheme()
    from PySide6.QtCore import QEventLoop, QTimer, qInstallMessageHandler
    from PySide6.QtWidgets import QApplication, QWidget

    app = QApplication([sys.argv[0], "-platform", "offscreen"])
    app.setQuitOnLastWindowClosed(False)
    messages: list[str] = []
    qInstallMessageHandler(lambda _mode, _context, text: messages.append(str(text)))

    import tests  # noqa: F401 - the desktop test guard
    from briefing_reader import blocks, hud
    from briefing_reader.board import blocks_view
    from tests.snapshot_probe import children

    hud.load_fonts(PROJECT_ROOT / "fonts")

    def wait_until(predicate: Any, timeout_s: float) -> bool:
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            if predicate():
                return True
            loop = QEventLoop()
            QTimer.singleShot(15, loop.quit)
            loop.exec()
        return bool(predicate())

    def pump(seconds: float) -> None:
        wait_until(lambda: False, seconds)

    def world(view: Any, source: str) -> Any:
        box: list[Any] = []
        view.web_view().page().runJavaScript(source, 0, box.append)
        wait_until(lambda: box, 10)
        return box[0] if box else None

    report: dict[str, Any] = {"case": case, "platform": app.platformName(), "registered": registered,
                              "webengine_flags_offline": "--proxy-server" in os.environ["QTWEBENGINE_CHROMIUM_FLAGS"]
                              or bool(snapshots.OFFLINE_FLAGS), "motion_flag": motion_flag}
    report["motion_flag_in_engine"] = motion_flag in snapshots.CHROMIUM_FLAGS
    report["inherited_flags_judged"] = snapshots.engine_flags_problem(
        {"QTWEBENGINE_CHROMIUM_FLAGS": " ".join(snapshots.OFFLINE_FLAGS)})

    def finish(*views: Any) -> None:
        for view in views:
            view.shutdown()
        pump(0.3)
        wait_until(lambda: not children(), 15)
        report["children_end"] = len(children())
        report["profile_warning"] = any("still not deleted" in text for text in messages)

    if case == "page":
        seen: list[list[Any]] = []
        host = QWidget()
        host.resize(1100, 560)
        view = blocks_view.BlocksView(host, start_delay_ms=0)
        view.setGeometry(0, 0, 1100, 560)
        view.ready.connect(lambda: seen.append(["ready"]))
        view.unavailable.connect(lambda why: seen.append(["unavailable", why]))
        view.actRequested.connect(lambda *args: seen.append(["act", *args]))
        view.fullTextRequested.connect(lambda: seen.append(["full"]))
        parts = sample_parts()
        view.send(blocks.msg_load(parts))                 # before the page is up: queued
        report["queued_before_ready"] = not view.is_ready()
        began = time.monotonic()
        host.show()
        wait_until(lambda: view.is_ready() or view.unavailable_reason(), 40)
        report["ready_s"] = round(time.monotonic() - began, 2)
        report["ready"] = view.is_ready()
        pump(0.6)
        look = r"""JSON.stringify((function () {
          function q(s) { return document.querySelectorAll(s).length; }
          var h = Array.prototype.map.call(document.querySelectorAll('.blk .h'), function (n) { return n.textContent; });
          return {blocks: q('.blk'), open: q('.blk.open'), live: q('.blk.live'), read: q('.blk.read'), acts: q('.blk.acts'),
                  rows_on: q('.r.on'), ops_on: q('.op.on'), now: q('.r.now'), days_dropped: q('.day.dropped'),
                  flare: q('.day.flare'), waits: q('.blk.waits'), segs: q('.seg'), seg_live: q('.seg.live'),
                  seg_done: q('.seg.done'), headings: h, state: document.querySelector('.state').textContent,
                  buttons: q('.btn'), shown_buttons: q('.blk.acts .btn'), count: (document.querySelector('.big .n') || {}).textContent,
                  imgs: q('img'), scripts: document.scripts.length, anchors: q('a, iframe, form, object, embed'),
                  hostile_row: (document.querySelectorAll('.blk')[0].querySelectorAll('.line')[1] || {}).textContent,
                  hostile_sub: (document.querySelectorAll('.blk')[0].querySelectorAll('.sub')[1] || {}).textContent,
                  pwned: typeof window.pwned, board_scroll: document.getElementById('board').scrollHeight,
                  board_h: document.getElementById('board').clientHeight,
                  hscroll: document.getElementById('board').scrollWidth > document.getElementById('board').clientWidth + 1};
        })())"""
        report["expected_hostile"] = HOSTILE
        report["loaded"] = json.loads(world(view, look))
        view.send(blocks.msg_open("items"))
        view.send(blocks.msg_fill("items", 0, 2000))
        view.send(blocks.msg_amp(0.6))
        pump(0.4)
        report["beams_seen"] = world(view, "document.querySelectorAll('#beams line').length")
        pump(0.5)
        report["mid"] = json.loads(world(view, look))
        view.send(blocks.msg_fill("items", 1, 800))
        view.send(blocks.msg_fill("items", 2, 800))
        view.send(blocks.msg_acts("items"))
        view.send(blocks.msg_open("week"))
        view.send(blocks.msg_fill("week", 0, 500))
        pump(2.0)
        report["second"] = json.loads(world(view, look))
        view.send(blocks.msg_open("ask"))
        view.send(blocks.msg_fill("ask", 0, 900))
        view.send(blocks.msg_acts("ask"))
        pump(1.0)
        report["question"] = json.loads(world(view, look))
        view.send(blocks.msg_rest())
        pump(1.0)
        report["rest"] = json.loads(world(view, look))
        # the buttons: a click posts its part, row, act and the row's token, once
        world(view, "(function(){var b=document.querySelectorAll('.blk')[0].querySelectorAll('.ra .btn');"
                    "b[0].click(); return b.length;})()")
        pump(0.3)
        world(view, "document.querySelectorAll('.blk')[2].querySelector('.ft .btn').click(); 1")       # Open all
        world(view, "document.querySelectorAll('.blk')[1].querySelector('.ft .btn').click(); 1")       # Open the week
        world(view, "document.querySelectorAll('.blk')[3].querySelectorAll('.ra .btn')[2].click(); 1")  # Not important
        world(view, "document.querySelector('#strip .btn').click(); 1")                                # Full text
        pump(0.5)
        report["seen"] = seen
        # a forged request on a second channel: a part that was not sent, a row out of range, an act off the list, a bad token
        world(view, """(function () {
          new QWebChannel(qt.webChannelTransport, function (channel) {
            var b = channel.objects.bridge;
            window.__bridgeKeys = Object.keys(b).filter(function (k) { return typeof b[k] === 'function'; }).sort().join('|');
            b.post('act', JSON.stringify({part: 'nope', row: 0, act: 'done', token: 'a1b2c3d4'}));
            b.post('act', JSON.stringify({part: 'items', row: 9, act: 'done', token: 'a1b2c3d4'}));
            b.post('act', JSON.stringify({part: 'items', row: 0, act: 'send_everything', token: 'a1b2c3d4'}));
            b.post('act', JSON.stringify({part: 'items', row: 0, act: 'done', token: 'ZZZZ'}));
            b.post('evil', '{}');
            b.post('act', 'x'.repeat(5000));
            b.deleteLater();
            window.__bridgeDone = true;
          });
          return 1;
        })()""")
        wait_until(lambda: world(view, "String(!!window.__bridgeDone)") == "true", 10)
        pump(0.4)
        report["bridge_methods"] = world(view, "window.__bridgeKeys")
        report["seen_after_forged"] = seen
        report["counts"] = view.counts()
        report["attempts_started"] = world(view, attempts())
        pump(3.5)
        found = world(view, "JSON.stringify(window.__probe || null)")
        report["attempts"] = json.loads(found) if isinstance(found, str) else None
        report["url_in_page"] = world(view, "document.URL")
        report["blocks_after_attempts"] = world(view, "document.querySelectorAll('.blk').length")
        # motion off: the end state at once (no beam, the heading whole, the row filled)
        view.set_motion("off")
        view.send(blocks.msg_load(parts))
        view.send(blocks.msg_open("items"))
        view.send(blocks.msg_fill("items", 0, 2000))
        pump(0.35)
        report["off"] = {"look": json.loads(world(view, look)), "beams": world(view, "document.querySelectorAll('#beams line').length"),
                         "heading": world(view, "document.querySelector('.blk .h').textContent"),
                         "html_class": world(view, "document.documentElement.className")}
        report["counts_end"] = view.counts()
        finish(view)

    elif case == "shots":
        from tests import test_rundown_app as t
        from tests.ui_fakes import AppHarness, settle
        from briefing_reader import ui
        from dataclasses import replace
        from datetime import timedelta

        class Shim:
            def __init__(self) -> None:
                self.cleanups: list = []

            def addCleanup(self, fn: Any, *args: Any) -> None:  # noqa: N802
                self.cleanups.append((fn, args))

        shim = Shim()
        harness = AppHarness(shim, config_extra=t.RUNDOWN_ON)
        c = harness.c
        today = c._now().replace(tzinfo=None).date()
        rundown = replace(t.RUNDOWN, deadlines=(
            t.DeadlineRow("essay final", today + timedelta(days=1), "Essay final", "11 PM"),
            t.DeadlineRow("lab report", today + timedelta(days=2), "Lab report", ""),
            t.DeadlineRow("quiz two", today + timedelta(days=2), "Quiz two", ""),
            t.DeadlineRow("club dues", today + timedelta(days=4), "Club dues", "")))

        def maker(request: Any, _cancel: Any) -> Any:
            made = replace(rundown, page_stamp=request.page_stamp, cache_key=request.cache_key)
            c.rundown.cache.put(made)
            return t.apply_prefs(made, request.prefs)

        c.rundown.maker = maker
        views: list[Any] = []

        def make_view(stage: Any) -> Any:
            made = blocks_view.BlocksView(stage, start_delay_ms=0)
            views.append(made)
            return made

        c.blocks._factory = make_view                      # the real page (the app makes none on a test platform)
        harness.reading(autoplay=False)
        wait_until(lambda: c._script is not None, 15)
        c.window.resize(1280, 800)
        c.window.reading.set_tab(ui.SCREEN_BRIEFING)
        c.window.show()
        settle()
        player = c.player
        c.toggle_play()                                    # Play: the fake player says "playing"
        player.current_section = 0
        player.sectionStarted.emit(0)
        report["views"] = len(views)
        wait_until(lambda: views and (views[0].is_ready() or views[0].unavailable_reason()), 40)
        report["ready"] = bool(views and views[0].is_ready())
        pump(0.5)
        items = c._script.sections[0].items
        report["items"] = len(items)
        out = Path(shots)
        out.mkdir(parents=True, exist_ok=True)
        stage = c.window.reading.briefing_stage
        report["blocks_shown"] = stage.blocks_shown()
        mid = max(2, len(items) - 3)
        for i in range(mid + 1):
            player.itemChanged.emit(0, i)
            pump(0.25)
        pump(0.5)
        c.window.grab().save(str(out / "briefing-blocks-reading.png"))
        report["mid_state"] = json.loads(world(views[0], "JSON.stringify({open: document.querySelectorAll('.blk.open').length, live: document.querySelectorAll('.blk.live').length, on: document.querySelectorAll('.r.on').length, now: document.querySelectorAll('.r.now').length})"))
        for i in range(mid + 1, len(items)):
            player.itemChanged.emit(0, i)
            pump(0.2)
        player.current_section = None
        player._set("finished")                            # the section ends: every block at rest
        pump(1.6)
        c.window.grab().save(str(out / "briefing-blocks-rest.png"))
        report["rest_state"] = json.loads(world(views[0], "JSON.stringify({open: document.querySelectorAll('.blk.open').length, acts: document.querySelectorAll('.blk.acts').length, live: document.querySelectorAll('.blk.live').length, state: document.querySelector('.state').textContent})"))
        report["shots"] = sorted(path.name for path in out.glob("briefing-blocks-*.png"))
        finish(*views)
        harness.close()
    elif case == "orb":
        host = QWidget()
        host.resize(1100, 640)
        view = blocks_view.BlocksView(host, start_delay_ms=0)
        view.setGeometry(0, 0, 1100, 640)
        host.show()
        wait_until(lambda: view.is_ready() or view.unavailable_reason(), 40)
        pump(0.6)
        ink = r"""(function () {
          var c = document.querySelector('canvas.orbc'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data, s = 0, h = 0;
          for (var i = 0; i < d.length; i += 4) { s += d[i + 3]; h = (h * 31 + d[i] + 7 * d[i + 1] + 13 * d[i + 2] + 17 * d[i + 3]) % 1000003; }
          var r = c.getBoundingClientRect(), b = c.parentNode.getBoundingClientRect();
          return JSON.stringify({alpha: s, hash: h, css: [r.width, r.height], px: [c.width, c.height], box: [b.width, b.height],
                                 dpr: window.devicePixelRatio, look: window.blocks.orb(), orbs: document.querySelectorAll('.orbc').length,
                                 old_layers: document.querySelectorAll('.orb, .ring, .gy').length});
        })()"""
        draws = "window.blocks.orb().draws"
        view.send(blocks.msg_load(sample_parts()))
        view.send(blocks.msg_amp(0.5))
        pump(0.6)
        report["first"] = json.loads(world(view, ink))
        n0 = world(view, draws)
        pump(1.0)
        n1 = world(view, draws)
        report["draws_per_second"] = n1 - n0
        report["second"] = json.loads(world(view, ink))
        view.send(blocks.msg_amp(0.0))
        pump(0.2)
        report["quiet"] = json.loads(world(view, ink))
        view.hide()
        pump(0.4)
        h0 = world(view, draws)
        pump(1.0)
        report["hidden_draws"] = world(view, draws) - h0
        report["hidden_flag"] = world(view, "document.hidden")
        view.show()
        pump(0.5)
        report["shown_draws"] = world(view, draws) - h0
        view.send(blocks.msg_motion("off"))
        pump(0.4)
        report["off_a"] = json.loads(world(view, ink))
        pump(1.0)
        report["off_b"] = json.loads(world(view, ink))
        view.send(blocks.msg_motion("lively"))
        view.send(blocks.msg_open("items"))
        view.send(blocks.msg_fill("items", 0, 300))
        pump(0.5)
        view.send(blocks.msg_open("week"))
        pump(1.5)
        report["read_look"] = json.loads(world(view, """JSON.stringify((function () {
          var n = document.querySelector('.blk.read'), cs = n ? getComputedStyle(n) : null;
          return {found: !!n, filter: cs ? cs.filter : '', opacity: cs ? cs.opacity : '',
                  beam_filters: Array.prototype.map.call(document.querySelectorAll('#beams *'), function (e) { return getComputedStyle(e).filter; })};
        })())"""))
        finish(view)
        host.close()
    elif case == "trace":
        # Part D6: a block opens and its outline traces in like a board frame boots: the corner brackets land first, then the
        # outline draws round it, ~450 ms in all (calm slower, off at once), moving nothing else; it is a one-shot, no loop
        host = QWidget()
        host.resize(1100, 640)
        view = blocks_view.BlocksView(host, start_delay_ms=0)
        view.setGeometry(0, 0, 1100, 640)
        host.show()
        wait_until(lambda: view.is_ready() or view.unavailable_reason(), 40)
        pump(0.6)
        recorder = r"""(function () {
          var t = window.__tr = {ev: [], opened: {}, t0: 0};
          function name(n) { return (n.className && n.className.baseVal !== undefined ? n.className.baseVal : n.className) || n.tagName; }
          ['transitionrun', 'transitionend', 'transitioncancel'].forEach(function (type) {
            document.addEventListener(type, function (e) {
              if (e.propertyName !== 'stroke-dashoffset' && e.propertyName !== 'transform') { return; }
              var blk = e.target.closest ? e.target.closest('.blk') : null;
              t.ev.push([Math.round(performance.now() - t.t0), type.slice(10) || 'run', e.propertyName, String(name(e.target)).slice(0, 20),
                         blk && blk.getAttribute('aria-label') ? blk.getAttribute('aria-label').slice(0, 12) : '']);
            }, true);
          });
          new MutationObserver(function (list) {
            list.forEach(function (r) {
              if (r.target.classList && r.target.classList.contains('blk') && r.target.classList.contains('open')
                  && !t.opened[r.target.getAttribute('aria-label')]) {
                t.opened[r.target.getAttribute('aria-label')] = Math.round(performance.now() - t.t0);
              }
            });
          }).observe(document.body, {attributes: true, subtree: true, attributeFilter: ['class']});
          t.start = function () { t.ev = []; t.opened = {}; t.t0 = performance.now(); return 1; };
          t.stop = function () {
            var r = document.querySelector('.blk.open svg.edge rect'), cn = document.querySelector('.blk.open .cn.a');
            var cs = r ? getComputedStyle(r) : null, cc = cn ? getComputedStyle(cn) : null;
            return JSON.stringify({ev: t.ev, opened: t.opened, path_length: r ? r.getAttribute('pathLength') : null,
                                   dasharray: cs ? cs.strokeDasharray : '', dashoffset: cs ? cs.strokeDashoffset : '',
                                   cn_transform: cc ? cc.transform : '', cn_opacity: cc ? cc.opacity : '',
                                   running: document.getAnimations().filter(function (a) { return a.playState === 'running'; }).length,
                                   hidden: document.hidden, html: document.documentElement.className});
          };
          return 1;
        })()"""
        view.send(blocks.msg_load(sample_parts()))
        pump(0.5)
        world(view, recorder)
        for level in ("lively", "calm", "off"):
            view.send(blocks.msg_motion(level))
            view.send(blocks.msg_load(sample_parts()))
            pump(0.5)
            world(view, "window.__tr.start()")
            view.send(blocks.msg_open("week"))
            pump(1.6 if level == "calm" else 1.0)
            report[f"trace_{level}"] = json.loads(world(view, "window.__tr.stop()"))
        view.send(blocks.msg_motion("lively"))
        view.send(blocks.msg_load(sample_parts()))
        pump(0.5)
        view.send(blocks.msg_open("week"))
        pump(1.0)
        # hidden: the open block is still; nothing runs on the page (the trace is a one-shot, and the page draws nothing)
        view.hide()
        pump(0.5)
        raf = r"""(function () {
          window.__raf = 0; function tick() { window.__raf += 1; requestAnimationFrame(tick); } requestAnimationFrame(tick); return 1;
        })()"""
        world(view, raf)
        clock = world(view, "document.timeline.currentTime")
        pump(1.0)
        report["hidden"] = {"hidden": world(view, "document.hidden"), "raf": world(view, "window.__raf"),
                            "timeline_moved": world(view, "document.timeline.currentTime") - clock}   # no animation advanced
        finish(view)
        host.close()
    elif case == "canvas":
        # The app in its canvas mode ([look] board = true: Home is the full-black canvas; the BRIEFING screen opens over it),
        # 1920x1080: the page mid-reading and at rest (screenshots), and how the page fits at 1920x1080 and 1536x864.
        from unittest import mock

        from briefing_reader import canvas_now, ui
        from dataclasses import replace
        from datetime import timedelta
        from tests import board_fakes
        from tests import test_rundown_app as t
        from tests.ui_fakes import AppHarness, settle

        class Shim:
            def __init__(self) -> None:
                self.cleanups: list = []

            def addCleanup(self, fn: Any, *args: Any) -> None:  # noqa: N802
                self.cleanups.append((fn, args))

        patcher = mock.patch.object(canvas_now.NowController, "start", lambda _self: None)
        patcher.start()
        boards: list = []
        harness = AppHarness(Shim(), config_extra=t.RUNDOWN_ON + "\n[look]\nboard = true\n", lines=(),
                             board_factory=board_fakes.stand_in_factory(boards, canvas=True))
        c = harness.c
        today = c._now().replace(tzinfo=None).date()
        say = ("Northwind starts Tuesday and your account still isn't set up. Riley's essay draft needs your review today. "
               "Monday is packed. Tailspin club dues are due Friday. This week has four deadlines. "
               "The lab report is due Wednesday. Fabrikam's data role closes soon. Litware's fellowship is next. "
               "One quick question is on the board. Tech Weekly says small teams ship faster.")
        rundown = replace(t.RUNDOWN, say=say, deadlines=(
            t.DeadlineRow("essay final", today + timedelta(days=1), "Essay final", "11 PM"),
            t.DeadlineRow("lab report", today + timedelta(days=2), "Lab report", ""),
            t.DeadlineRow("quiz two", today + timedelta(days=2), "Quiz two", ""),
            t.DeadlineRow("club dues", today + timedelta(days=4), "Club dues", "")))

        def maker(request: Any, _cancel: Any) -> Any:
            made = replace(rundown, page_stamp=request.page_stamp, cache_key=request.cache_key)
            c.rundown.cache.put(made)
            return t.apply_prefs(made, request.prefs)

        c.rundown.maker = maker
        views: list[Any] = []

        def make_view(stage: Any) -> Any:
            made = blocks_view.BlocksView(stage, start_delay_ms=0)
            views.append(made)
            return made

        c.blocks._factory = make_view
        harness.reading(autoplay=False)
        wait_until(lambda: c._script is not None, 15)
        from PySide6.QtCore import Qt

        c.window.setWindowState(Qt.WindowState.WindowNoState)
        c.window.resize(1920, 1080)
        c.window.reading.set_tab(ui.SCREEN_BRIEFING)
        c.window.show()
        settle(6)
        report["canvas_on"] = bool(c.window.reading.canvas_on())
        player = c.player
        c.toggle_play()
        player.current_section = 0
        player.sectionStarted.emit(0)
        wait_until(lambda: views and (views[0].is_ready() or views[0].unavailable_reason()), 40)
        report["ready"] = bool(views and views[0].is_ready())
        pump(0.5)
        items = c._script.sections[0].items
        out = Path(shots)
        out.mkdir(parents=True, exist_ok=True)
        report["blocks_shown"] = c.window.reading.briefing_stage.blocks_shown()
        texts = [i for i, item in enumerate(items) if item.kind in ("intro", "text")]
        for index in texts[:6]:                 # the intro, then the four items and "This week has four deadlines."
            player.itemChanged.emit(0, index)
            pump(0.12)
        player.itemChanged.emit(0, texts[6])    # the lab report: a week marker drops
        pump(0.35)
        c.window.grab().save(str(out / "blocks-canvas-reading.png"))
        measure = """JSON.stringify((function () {
          function box(sel) { var n = document.querySelector(sel); if (!n) { return null; } var r = n.getBoundingClientRect();
            return {l: Math.round(r.left), t: Math.round(r.top), r: Math.round(r.right), b: Math.round(r.bottom)}; }
          var board = document.getElementById('board');
          var rows = Array.prototype.map.call(document.querySelectorAll('.blk:first-of-type .r'), function (n) { return Math.round(n.getBoundingClientRect().height); });
          return {scroll: board.scrollHeight, client: board.clientHeight, width: board.clientWidth, areas: board.style.gridTemplateAreas,
                  open: document.querySelectorAll('.blk.open').length, on: document.querySelectorAll('.r.on, .day.dropped, .op.on').length,
                  items: box('.blk:nth-child(1)'), week: box('.blk:nth-child(2)'), opps: box('.blk:nth-child(3)'),
                  ask: box('.blk:nth-child(4)'), news: box('.blk:nth-child(5)'), item_rows: rows};
        })())"""
        report["mid"] = json.loads(world(views[0], measure))
        for index in texts[7:]:
            player.itemChanged.emit(0, index)
            pump(0.15)
        player.current_section = None
        player._set("finished")
        pump(1.6)
        c.window.grab().save(str(out / "blocks-canvas-rest.png"))
        report["rest_1920"] = json.loads(world(views[0], measure))
        c.window.resize(1536, 864)
        settle(6)
        pump(0.6)
        report["rest_1536"] = json.loads(world(views[0], measure))
        c.window.grab().save(str(out / "blocks-canvas-rest-1536.png"))
        c.window.resize(1920, 1080)
        settle(4)
        report["shots"] = sorted(path.name for path in out.glob("blocks-canvas-*.png"))
        finish(*views)
        harness.close()
        patcher.stop()
    elif case == "hud":
        from dataclasses import replace
        from datetime import timedelta

        from PySide6.QtCore import QRect, Qt
        from PySide6.QtGui import QColor, QImage, QPainter
        from PySide6.QtTest import QTest

        from briefing_reader import blocks_hud, holo
        from tests import test_rundown_app as t
        from tests.ui_fakes import AppHarness, settle

        class Shim:
            def __init__(self) -> None:
                self.cleanups: list = []

            def addCleanup(self, fn: Any, *args: Any) -> None:  # noqa: N802
                self.cleanups.append((fn, args))

        harness = AppHarness(Shim(), config_extra=t.RUNDOWN_ON + "\n[desktop]\nenabled = true\n")
        c = harness.c
        today = c._now().replace(tzinfo=None).date()
        say = ("Northwind starts Tuesday and your account still isn't set up. Riley's essay draft needs your review today. "
               "Monday is packed. Tailspin club dues are due Friday. This week has four deadlines. "
               "The lab report is due Wednesday. Fabrikam's data role closes soon. Litware's fellowship is next. "
               "One quick question is on the board. Tech Weekly says small teams ship faster.")
        rundown = replace(t.RUNDOWN, say=say, deadlines=(
            t.DeadlineRow("essay final", today + timedelta(days=1), "Essay final", "11 PM"),
            t.DeadlineRow("lab report", today + timedelta(days=2), "Lab report", ""),
            t.DeadlineRow("quiz two", today + timedelta(days=2), "Quiz two", ""),
            t.DeadlineRow("club dues", today + timedelta(days=4), "Club dues", "")))

        def maker(request: Any, _cancel: Any) -> Any:
            made = replace(rundown, page_stamp=request.page_stamp, cache_key=request.cache_key)
            c.rundown.cache.put(made)
            return t.apply_prefs(made, request.prefs)

        c.rundown.maker = maker
        views: list[Any] = []

        def make_view(parent: Any) -> Any:
            made = blocks_view.BlocksView(parent, start_delay_ms=0)
            views.append(made)
            return made

        c.blocks._factory = make_view                      # the real page (the app makes none on a test platform)
        harness.reading(autoplay=False)
        wait_until(lambda: c._script is not None, 15)
        holo.set_motion_level(holo.MOTION_OFF)             # the HUD switch is instant ...
        report["entered"] = bool(c.desktop.enter_hud())
        settle()
        holo.set_motion_level(holo.MOTION_LIVELY)          # ... and the page plays its motion
        report["window_hidden"] = not c.window.isVisible()
        out = Path(shots)
        out.mkdir(parents=True, exist_ok=True)
        player = c.player
        c.ask.submit("pull up my briefing")
        settle()
        report["views"] = len(views)
        column = c.blocks.column
        hud_view = c.blocks.hud_view
        report["column_up"] = bool(column is not None and column.isVisible())
        stand_in = QRect(0, 0, 1920, 1040)                 # the work area of a 1920x1080 screen above its taskbar
        column.place_in(stand_in)
        column.place_on = lambda *_args, **_kwargs: column.place_in(stand_in)   # the offscreen screen is 800x800: keep the 1920x1080 place
        report["room"] = [column._room.x(), column._room.y(), column._room.width(), column._room.height()]
        report["column_start"] = [column.geometry().x(), column.geometry().y(), column.geometry().width(), column.geometry().height()]
        sizes: list[int] = []
        hud_view.sizeRequested.connect(sizes.append)     # what the page says its content is: the window follows it
        report["solid"] = bool(column.is_solid())
        report["translucent"] = bool(column.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
        report["starts"] = player.starts
        wait_until(lambda: hud_view.is_ready() or hud_view.unavailable_reason(), 40)
        report["ready"] = bool(hud_view.is_ready())
        pump(0.5)
        player.current_section = 0
        player.sectionStarted.emit(0)
        items = c._script.sections[0].items
        texts = [i for i, item in enumerate(items) if item.kind in ("intro", "text")]
        report["sentences"] = len(texts)
        state = """JSON.stringify((function () {
          function cls(sel) { return Array.prototype.map.call(document.querySelectorAll(sel), function (n) { return n.id || n.getAttribute('aria-label'); }); }
          var out = {};
          Array.prototype.forEach.call(document.querySelectorAll('.blk'), function (n, i) {
            var r = n.getBoundingClientRect();
            out[i] = {here: n.classList.contains('here'), open: n.classList.contains('open'), live: n.classList.contains('live'),
                      read: n.classList.contains('read'), mini: n.classList.contains('mini'), acts: n.classList.contains('acts'),
                      h: Math.round(r.height), role: n.getAttribute('role'), expanded: n.getAttribute('aria-expanded')};
          });
          var board = document.getElementById('board'), strip = document.getElementById('strip').getBoundingClientRect();
          var buttons = Array.prototype.map.call(document.querySelectorAll('#strip .btn'), function (b) { return [b.textContent, getComputedStyle(b).display]; });
          return {html: document.documentElement.className, blocks: out, scroll: board.scrollHeight, client: board.clientHeight,
                  strip_h: Math.round(strip.height), state: document.querySelector('.state').textContent, buttons: buttons,
                  segs_display: getComputedStyle(document.querySelector('.segs')).display,
                  bg: getComputedStyle(document.body).backgroundColor, width: window.innerWidth, height: window.innerHeight};
        })())"""
        for index in texts[:8]:                    # the intro, the four items, the week's two sentences, the first opportunity
            player.itemChanged.emit(0, index)
            pump(0.2)
        pump(1.2)                                  # the folds and the fill settle
        report["mid"] = json.loads(world(hud_view, state))
        report["column_mid"] = [column.x(), column.y(), column.width(), column.height()]
        report["caption_mid"] = c.desktop.overlay.hud.caption_text()

        def compose(name: str) -> None:
            pixmap = column.grab()
            image = QImage(1920, 1080, QImage.Format.Format_RGB32)
            image.fill(QColor("#0b1219"))
            painter = QPainter(image)
            painter.fillRect(QRect(0, 1040, 1920, 40), QColor("#05090d"))      # where the taskbar would be
            painter.drawPixmap(column.geometry().topLeft(), pixmap)
            painter.end()
            image.save(str(out / name))

        compose("blocks-hud-reading.png")
        for index in texts[8:]:
            player.itemChanged.emit(0, index)
            pump(0.2)
        player.current_section = None
        player._set("finished")                    # the section ends: the end state
        pump(1.6)
        report["rest"] = json.loads(world(hud_view, state))
        report["column_rest"] = [column.x(), column.y(), column.width(), column.height()]
        report["caption_rest"] = c.desktop.overlay.hud.caption_text()
        compose("blocks-hud-rest.png")
        # a click on a folded strip opens it
        world(hud_view, "document.querySelectorAll('.blk')[1].click(); 1")
        pump(1.2)
        report["after_click"] = json.loads(world(hud_view, state))
        report["column_after_click"] = [column.x(), column.y(), column.width(), column.height()]
        report["sizes"] = len(sizes)
        compose("blocks-hud-opened.png")
        # a button of an open block posts its act (the app's handler: rundown.on_request); the Close button and Esc
        acted: list[Any] = []
        hud_view.actRequested.connect(lambda *args: acted.append(list(args)))
        world(hud_view, "document.querySelectorAll('.blk')[0].querySelectorAll('.ra .btn')[1].click(); 1")
        pump(0.4)
        report["acted"] = acted
        closes: list[bool] = []
        hud_view.closeRequested.connect(lambda: closes.append(True))
        world(hud_view, "document.querySelector('#strip .close').click(); 1")
        pump(0.3)
        report["closes_after_button"] = len(closes)
        world(hud_view, "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'})); 1")
        pump(0.3)
        report["closes_after_esc"] = len(closes)
        report["column_after_close"] = bool(column.isVisible())     # the app's own close handler ran with the first one
        report["shots"] = sorted(path.name for path in out.glob("blocks-hud-*.png"))
        # back to the tab layout: nothing of the column's look is left
        hud_view.set_layout("tab")
        pump(0.4)
        report["tab_again"] = json.loads(world(hud_view, state))["html"]
        finish(*views)
        harness.close()
    else:
        raise SystemExit(f"unknown case {case}")
    return report


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else ""), default=str))
