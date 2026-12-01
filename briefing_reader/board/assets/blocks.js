/* The briefing blocks page (PLAN-blocks part A), ported from the approved mock. Python drives it:

     blocks.apply(<JSON text>)   {type: load | open | fill | acts | rest | amp | motion | layout, ...}  (see briefing_reader/blocks.py)

   and the page answers on its web channel with bridge.post(kind, <JSON text>): ready, act {part, row, act, token},
   full (the "Full text" button) and close (part B's Close button, or Esc). Every word is set as text (textContent);
   nothing here makes a request, a link or an inline style attribute. Reduced motion (the page's media query, or the
   app's motion level "off"): no beams, no scan, fills at once.

   Layout "hud" (part B: the column over the desktop): a block that is not open takes no room, a part that has been read
   folds to a one-line strip (its kicker, its title, "Read"), the part being read is full, a click on a strip opens it, and
   at the end only the question and the top items stay open. An open block is only as tall as what shows (a row that has
   not been said takes no room), and the page tells Python its content height at every change (post "size": the column's
   window is fitted to it, the desktop shows below the last block). */
(function () {
  'use strict';
  var NS = 'http://www.w3.org/2000/svg';
  var WORDS = {send: 'Send', edit: 'Edit', review: 'Review', open: 'Open', plan_tomorrow: 'Plan tomorrow',
               done: 'Done', not_important: 'Not important', yes: 'Yes', already_done: 'Already done',
               open_all: 'Open all', open_week: 'Open the week'};
  var CHARS = 'ABCDEFGHJKLMNPRSTUVXYZ0123456789/#';
  var bridge = null, readySent = false, level = 'lively', layoutMode = 'tab';
  var board, strip, beams, stateEl, segsEl, orbEl, waveBars = [];
  var parts = [], byId = {}, names = {}, liveId = '', ampLevel = 0, ampSynthetic = false, ampStart = 0;
  var orbCtx = null, orbAmp = 0, orbDirty = true, orbDrawn = 0, orbClock = 0, orbDpr = 0, orbDraws = 0;

  function reduced() { return level === 'off'; }     // the app's level only ("off" while Windows' animations are off)
  function make(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) { node.className = cls; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }
  function svgMake(tag) { return document.createElementNS(NS, tag); }
  function post(kind, payload) {
    if (bridge) { bridge.post(kind, JSON.stringify(payload || {})); }
  }
  function text(value, cap) { return typeof value === 'string' ? value.slice(0, cap) : ''; }
  function list(value, cap) { return Array.isArray(value) ? value.slice(0, cap) : []; }

  // ---- building ---------------------------------------------------------------------------------------------------

  function button(act, label, part, row, token) {
    var node = make('button', 'btn' + (act === 'yes' && part.amber ? ' amber' : ''), label);
    node.type = 'button';
    node.addEventListener('click', function () {
      if (node.classList.contains('done')) { return; }
      post('act', {part: part.id, row: row, act: act, token: token});
      if (part.amber || act === 'done' || act === 'not_important' || act === 'already_done') {
        node.classList.add('done');                // the answer is kept by Python; the page only shows it was pressed
      }
    });
    return node;
  }

  function actsOf(part, row, index) {
    var box = make('div', 'ra');
    list(row.acts, 6).forEach(function (act) {
      if (!WORDS[act]) { return; }
      box.appendChild(button(act, WORDS[act], part, index, row.token));
    });
    if (row.host && list(row.acts, 6).indexOf('open') >= 0) { box.appendChild(make('span', 'host', row.host)); }
    return box;
  }

  function genericRow(part, row, index) {
    var node = make('div', 'r');
    node.appendChild(make('span', 'tick'));
    var tx = make('span', 'tx');
    tx.appendChild(make('span', 'src', text(row.src, 90)));
    tx.appendChild(make('span', 'line', text(row.line, 200)));
    tx.appendChild(make('span', 'sub', text(row.sub, 240)));
    node.appendChild(tx);
    var side = make('span', 'rt');
    side.appendChild(make('span', 'chip ' + (row.tone === 'a' ? 'a' : row.tone === 'g' ? 'g' : 'c'), text(row.chip, 30)));
    side.appendChild(actsOf(part, row, index));
    node.appendChild(side);
    return node;
  }

  function weekBody(part, b) {
    var week = make('div', 'week');
    var big = make('div', 'big');
    big.appendChild(make('span', 'mono', 'Due'));
    b.count = make('span', 'n', '0');
    big.appendChild(b.count);
    big.appendChild(make('span', 'mono', 'Next 7 days'));
    var days = make('div', 'days');
    b.days = list(part.days, 7).map(function (day) {
      var node = make('div', 'day' + (day.today ? ' today' : '') + (day.hot ? ' hot' : ''));
      var col = make('div', 'col');
      var fill = make('div', 'fill');
      col.appendChild(fill);
      var mark = null;
      if (day.n > 0 && day.mark) {
        mark = make('div', 'mk');
        mark.appendChild(make('small', 'mono', text(day.name, 6)));
        mark.appendChild(document.createTextNode(text(day.mark, 40)));
        col.appendChild(mark);
        node.style.setProperty('--lift', (Math.min(day.n, 3) * 18 + 26) + 'px');
      }
      node.appendChild(col);
      node.appendChild(make('div', 'dl', text(day.name, 6)));
      days.appendChild(node);
      return {el: node, fill: fill, mark: mark, n: day.n | 0};
    });
    week.appendChild(big);
    week.appendChild(days);
    b.total = part.count | 0;
    return week;
  }

  function oppsBody(part, b) {
    var box = make('div', 'opps');
    b.rows = list(part.rows, 8).map(function (row, index) {
      var card = make('div', 'op');
      card.appendChild(make('div', 'org', text(row.src, 90)));
      card.appendChild(make('div', 'role', text(row.line, 200)));
      var tags = make('div', 'tags');
      list(row.tags, 3).forEach(function (tag) { tags.appendChild(make('span', '', text(tag, 40))); });
      card.appendChild(tags);
      card.appendChild(make('div', 'why', text(row.sub, 240)));
      card.appendChild(actsOf(part, row, index));
      box.appendChild(card);
      return card;
    });
    return box;
  }

  function buildPart(part) {
    var b = {id: part.id, part: part, rows: [], opened: false, filled: {}, el: null, h: null, count: null, days: null};
    var node = make('section', 'blk' + (part.amber ? ' ask' : ''));
    node.style.gridArea = part.id;
    node.setAttribute('aria-label', text(part.title, 90));
    node.appendChild(make('div', 'bg'));
    node.appendChild(make('div', 'glow'));
    node.appendChild(make('div', 'scan'));
    var edge = svgMake('svg');
    edge.setAttribute('class', 'edge');
    edge.setAttribute('aria-hidden', 'true');
    var outline = svgMake('rect');
    outline.setAttribute('pathLength', '100');   // the outline is 100 long whatever the block's size: blocks.css traces it in
    edge.appendChild(outline);
    node.appendChild(edge);
    ['a', 'b', 'c', 'd'].forEach(function (c) { node.appendChild(make('i', 'cn ' + c)); });
    var inner = make('div', 'in');
    var hd = make('div', 'hd');
    var kick = make('div', 'kick');
    kick.appendChild(make('span', 'mono', text(part.kick, 60)));
    var live = make('span', 'mono live-tag');
    var wave = make('span', 'wv');
    for (var i = 0; i < 4; i += 1) { wave.appendChild(make('i')); }
    live.appendChild(wave);
    live.appendChild(document.createTextNode('Reading'));
    kick.appendChild(live);
    kick.appendChild(make('span', 'mono read-tag', '✓ Read'));
    hd.appendChild(kick);
    inner.appendChild(hd);
    b.h = make('h2', 'h');
    inner.appendChild(b.h);
    if (part.id === 'week') {
      inner.appendChild(weekBody(part, b));
    } else if (part.id === 'opps') {
      inner.appendChild(oppsBody(part, b));
    } else {
      var rows = make('div', 'rows');
      b.rows = list(part.rows, 8).map(function (row, index) {
        var r = genericRow(part, row, index);
        rows.appendChild(r);
        return r;
      });
      inner.appendChild(rows);
    }
    var foot = make('div', 'ft');
    var first = (list(part.rows, 1)[0] || {}).token || '';
    list(part.foot, 2).forEach(function (act) {
      if (WORDS[act]) { foot.appendChild(button(act, WORDS[act], part, 0, first)); }
    });
    inner.appendChild(foot);
    node.appendChild(inner);
    b.el = node;
    node.addEventListener('click', function () { if (b.folded) { fold(b, false, false); } });
    node.addEventListener('keydown', function (event) {
      if (b.folded && event.target === node && (event.key === 'Enter' || event.key === ' ')) {
        event.preventDefault();
        fold(b, false, false);
      }
    });
    b.waves = Array.prototype.slice.call(live.querySelectorAll('i'));
    return b;
  }

  function buildStrip() {
    strip.textContent = '';
    var box = make('div', 'orbbox');
    box.setAttribute('role', 'img');
    box.setAttribute('aria-label', 'Jarvis’s orb, glowing with his voice');
    orbEl = make('canvas', 'orbc');            // the small orb, drawn crisp at the screen's own pixels (see "the small orb")
    orbEl.setAttribute('aria-hidden', 'true');
    orbCtx = orbEl.getContext ? orbEl.getContext('2d') : null;
    orbDirty = true;
    box.appendChild(orbEl);
    strip.appendChild(box);
    stateEl = make('span', 'mono state');
    strip.appendChild(stateEl);
    segsEl = make('div', 'segs');
    strip.appendChild(segsEl);
    var full = make('button', 'btn full', 'Full text');
    full.type = 'button';
    full.addEventListener('click', function () { post('full', {}); });
    strip.appendChild(full);
    var close = make('button', 'btn close', 'Close');
    close.type = 'button';
    close.setAttribute('aria-label', 'Close the briefing and stop reading');
    close.addEventListener('click', function () { post('close', {}); });
    strip.appendChild(close);
    setState('Starting', '');
  }

  function setState(word, tone) {
    stateEl.textContent = '';
    stateEl.appendChild(document.createTextNode('Briefing // '));
    stateEl.appendChild(make('em', tone, word));
  }

  function segFor(b) {
    var seg = make('div', 'seg' + (b.part.amber ? ' ask' : ''));
    seg.appendChild(make('span', 't', text(names[b.id] || b.id, 30)));
    var bar = make('span', 'p');
    b.bar = make('i');
    bar.appendChild(b.bar);
    seg.appendChild(bar);
    b.seg = seg;
    return seg;
  }

  // ---- messages ---------------------------------------------------------------------------------------------------

  function load(message) {
    board.textContent = '';
    segsEl.textContent = '';
    beams.textContent = '';
    parts = [];
    byId = {};
    liveId = '';
    names = (message.names && typeof message.names === 'object') ? message.names : {};
    list(message.parts, 6).forEach(function (part) {
      if (!part || typeof part.id !== 'string' || byId[part.id]) { return; }
      var b = buildPart(part);
      parts.push(b);
      byId[b.id] = b;
      board.appendChild(b.el);
      segsEl.appendChild(segFor(b));
    });
    board.scrollTop = 0;
    place();
    setState('Starting', '');
    lastSize = -1;
    watchSizes();
    scheduleSize();
  }

  // The parts on the grid like the mock: row 1 items | week (4 / 6 of ten columns), row 2 opportunities | question over
  // newsletters (5 / 5). A part that is not there gives its room to the other; below 900 px one column.
  function place() {
    var has = {};
    parts.forEach(function (b) { has[b.id] = true; });
    var narrow = window.matchMedia && window.matchMedia('(max-width: 899px)').matches;
    var rows = [];
    function cells(name, n) { return new Array(n + 1).join(name + ' ').trim(); }
    function pair(a, b, left) {
      if (a && b) { return cells(a, left) + ' ' + cells(b, 10 - left); }
      return cells(a || b, 10);
    }
    if (narrow) {
      parts.forEach(function (b) { rows.push(b.id); });
    } else {
      if (has.items || has.week) { rows.push(pair(has.items && 'items', has.week && 'week', 4)); }
      var right = [has.ask && 'ask', has.news && 'news'].filter(Boolean);
      if (has.opps && right.length) {
        right.forEach(function (name) { rows.push(pair('opps', name, 5)); });
      } else if (has.opps) {
        rows.push(cells('opps', 10));
      } else if (right.length === 2) {
        rows.push(pair('ask', 'news', 5));
      } else if (right.length === 1) {
        rows.push(cells(right[0], 10));
      }
    }
    board.style.gridTemplateAreas = rows.map(function (row) { return '"' + row + '"'; }).join(' ');
  }

  function decode(b, instant) {
    var title = text(b.part.title, 90);
    if (instant || reduced()) { b.h.textContent = title; return; }
    var started = performance.now(), span = 520;
    (function step() {
      var p = Math.min(1, (performance.now() - started) / span);
      var n = Math.floor(title.length * p);
      var shown = title.slice(0, n);
      for (var i = n; i < Math.min(title.length, n + 4); i += 1) {
        shown += title.charAt(i) === ' ' ? ' ' : CHARS.charAt(Math.floor(Math.random() * CHARS.length));
      }
      b.h.textContent = shown;
      if (p < 1) { b.h.appendChild(make('span', 'cur')); requestAnimationFrame(step); } else { b.h.textContent = title; }
    })();
  }

  function beam(b) {
    if (reduced() || !orbEl) { return; }
    var from = orbEl.parentNode.getBoundingClientRect();
    var to = b.el.getBoundingClientRect();
    var x1 = from.left + from.width / 2, y1 = from.top + from.height / 2;
    var x2 = Math.max(to.left + 2, 2), y2 = Math.max(Math.min(to.top + 2, window.innerHeight - 2), from.bottom);
    // The glow is a wider, fainter copy underneath (a filter: drop-shadow on the moving line was redrawn at every frame and was
    // the dearest thing on the page); the dot moves with a transform, the line draws itself with its dash.
    var length = Math.hypot(x2 - x1, y2 - y1);
    var made = [];
    function strand(glow) {
      var line = svgMake('line');
      line.setAttribute('class', glow ? 'g' : 'c');
      line.setAttribute('x1', x1); line.setAttribute('y1', y1); line.setAttribute('x2', x2); line.setAttribute('y2', y2);
      line.style.strokeDasharray = length;
      line.style.strokeDashoffset = length;
      line.style.transition = 'stroke-dashoffset .45s cubic-bezier(.6,0,.2,1),opacity .5s .5s';
      var dot = svgMake('circle');
      dot.setAttribute('class', glow ? 'g' : 'c');
      dot.setAttribute('r', glow ? 9 : 3.5); dot.setAttribute('cx', x1); dot.setAttribute('cy', y1);
      dot.style.transition = 'transform .45s cubic-bezier(.6,0,.2,1),opacity .4s .5s';
      beams.appendChild(line);
      beams.appendChild(dot);
      made.push(line, dot);
      return {line: line, dot: dot};
    }
    var strands = [strand(true), strand(false)];
    requestAnimationFrame(function () {
      requestAnimationFrame(function () {
        strands.forEach(function (one) {
          one.line.style.strokeDashoffset = 0; one.line.style.opacity = 0;
          one.dot.style.transform = 'translate(' + (x2 - x1) + 'px,' + (y2 - y1) + 'px)'; one.dot.style.opacity = 0;
        });
      });
    });
    setTimeout(function () { made.forEach(function (node) { node.remove(); }); }, 1400);
  }

  function countUp(node, to, ms) {
    var started = performance.now();
    (function step() {
      var p = Math.min(1, (performance.now() - started) / ms);
      node.textContent = String(Math.round(to * (1 - Math.pow(1 - p, 3))));
      if (p < 1 && !reduced()) { requestAnimationFrame(step); } else { node.textContent = String(to); }
    })();
  }

  // ---- the content height, for the column's window (layout "hud") ------------------------------------------------------

  var sizeTimer = 0, scrollTimer = 0, lastSize = -1, lastPost = 0, sizeWatch = null;

  function contentHeight() {
    var bottom = strip.getBoundingClientRect().bottom;
    parts.forEach(function (b) {
      if (b.el.classList.contains('here')) { bottom = Math.max(bottom, b.el.getBoundingClientRect().bottom + board.scrollTop); }
    });
    var pad = parseFloat(getComputedStyle(board).paddingBottom) || 0;
    return Math.ceil(bottom + pad + 1);
  }

  function scheduleSize() {
    if (layoutMode !== 'hud' || sizeTimer) { return; }
    var wait = Math.max(0, 50 - (performance.now() - lastPost));      // at most about 20 a second (the bridge allows 40)
    sizeTimer = setTimeout(function () {
      sizeTimer = 0;
      var height = contentHeight();
      if (height !== lastSize) {
        lastSize = height;
        lastPost = performance.now();
        post('size', {h: height});
      }
      if (scrollTimer) { clearTimeout(scrollTimer); }
      // a scroll bar only where the content stays taller than the window (the window's most): not while it catches up
      scrollTimer = setTimeout(function () {
        scrollTimer = 0;
        board.classList.toggle('scrolls', board.scrollHeight > board.clientHeight + 2);
      }, 450);
    }, wait);
  }

  function watchSizes() {
    if (!window.ResizeObserver) { return; }
    if (!sizeWatch) { sizeWatch = new ResizeObserver(scheduleSize); }
    sizeWatch.disconnect();
    sizeWatch.observe(strip);
    parts.forEach(function (b) { sizeWatch.observe(b.el); });
  }

  // Layout "hud": a part folds to a one-line strip and opens again (a click on the strip). The height animates between
  // the two sizes as pixels (a max-height of "none" can't be animated); no animation when motion is off or ``instant``.
  function fold(b, on, instant) {
    var el = b.el, inner = el.querySelector('.in');
    if (b.foldTimer) { clearTimeout(b.foldTimer); b.foldTimer = 0; }
    if (!!b.folded === on && !el.style.maxHeight) { return; }
    b.folded = on;
    if (on) {
      el.setAttribute('role', 'button');
      el.setAttribute('aria-expanded', 'false');
      el.tabIndex = 0;
    } else {
      el.removeAttribute('role');
      el.removeAttribute('aria-expanded');
      el.removeAttribute('tabindex');
    }
    if (instant || reduced() || layoutMode !== 'hud') {
      el.style.maxHeight = '';
      el.classList.toggle('mini', on);
      return;
    }
    if (on) {
      el.style.maxHeight = el.offsetHeight + 'px';
      void el.offsetHeight;
      el.classList.add('mini');
      el.style.maxHeight = '';
    } else {
      el.style.maxHeight = el.offsetHeight + 'px';
      void el.offsetHeight;
      el.classList.remove('mini');
      var cs = getComputedStyle(el);
      el.style.maxHeight = (inner.scrollHeight + parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom)) + 'px';
      b.foldTimer = setTimeout(function () { el.style.maxHeight = ''; b.foldTimer = 0; }, 700);
    }
  }

  function endLive() {
    var prev = byId[liveId];
    if (prev) {
      prev.el.classList.remove('live');
      prev.el.classList.add('read');
      if (layoutMode === 'hud') { fold(prev, true, false); }
      if (prev.seg) { prev.seg.className = 'seg done' + (prev.part.amber ? ' ask' : ''); prev.bar.style.width = '100%'; }
    }
    liveId = '';
  }

  function open(id, instant) {
    var b = byId[id];
    if (!b || b.opened) { return; }
    if (liveId && liveId !== id && !instant) { endLive(); }
    b.opened = true;
    if (layoutMode === 'hud') {
      b.el.classList.add('here');                // takes its room first, then the outline draws and the brackets snap in
      void b.el.offsetHeight;
    }
    b.el.classList.add('open');
    if (!instant) {
      b.el.classList.add('live');
      liveId = id;
      Array.prototype.forEach.call(segsEl.children, function (seg) { if (seg.classList.contains('live')) { seg.classList.remove('live'); } });
      b.seg.classList.add('live');
      setState('Reading ' + text(names[id] || id, 30), '');
      beam(b);
      try { b.el.scrollIntoView({block: 'nearest', behavior: reduced() ? 'auto' : 'smooth'}); } catch (ignored) { /* kept */ }
    }
    decode(b, instant);
    if (b.days) {
      countUp(b.count, b.total, instant ? 0 : 1400);
      b.days.forEach(function (day, i) {
        setTimeout(function () { day.fill.style.height = (day.n ? Math.min(90, 28 + day.n * 22) : 0) + '%'; },
                   reduced() || instant ? 0 : i * 170);
      });
    }
  }

  // Layout "hud": a row (or card) that has not been said takes no room; it slides open to its own height as it is said.
  function grow(node, quick) {
    if (layoutMode !== 'hud' || quick || node.classList.contains('on')) { return; }
    var pad = 20;                                               // the padding it has not got yet while it waits
    node.style.maxHeight = (node.scrollHeight + pad + 4) + 'px';
    setTimeout(function () { node.style.maxHeight = ''; }, 700);
  }

  function fill(id, row, ms, instant) {
    var b = byId[id];
    if (!b) { return; }
    if (!b.opened) { open(id, false); }
    var quick = instant || reduced();
    if (b.days) {
      var rowInfo = list(b.part.rows, 8)[row];
      var day = rowInfo ? b.days[rowInfo.day] : null;
      if (day) {
        if (day.mark) { day.el.classList.add('dropped'); }
        if (day.el.classList.contains('hot')) { day.el.classList.add('flare'); }
      }
    } else if (b.rows[row]) {
      var node = b.rows[row];
      b.rows.forEach(function (other) { other.classList.remove('now'); });
      node.style.setProperty('--d', (quick ? 0 : Math.max(0.15, ms * 0.00085)) + 's');
      grow(node, quick);
      node.classList.add('on');
      if (!instant) { node.classList.add('now'); }
    }
    b.filled[row] = true;
    if (b.bar && liveId === id) {
      b.bar.style.width = Math.min(100, Math.round(Object.keys(b.filled).length / Math.max(1, b.part.rows.length) * 100)) + '%';
    }
    if (b.part.amber && !instant) { b.el.classList.add('waits'); }
  }

  function acts(id, instant) {
    var b = byId[id];
    if (!b) { return; }
    if (!b.opened) { open(id, instant); }
    b.el.classList.add('acts');
    if (b.rows) { b.rows.forEach(function (node) { node.classList.remove('now'); }); }
  }

  function rest() {
    endLive();
    var waits = 0;
    parts.forEach(function (b) {
      if (!b.opened) { open(b.id, true); }
      b.el.classList.remove('live', 'read');
      b.rows.forEach(function (node) { node.classList.add('on'); node.classList.remove('now'); node.style.setProperty('--d', '0s'); });
      if (b.days) {
        b.days.forEach(function (day) {
          if (day.mark) { day.el.classList.add('dropped'); }
          day.fill.style.height = (day.n ? Math.min(90, 28 + day.n * 22) : 0) + '%';
        });
        b.count.textContent = String(b.total);
      }
      b.h.textContent = text(b.part.title, 90);
      b.el.classList.add('acts');
      if (layoutMode === 'hud') {                // the end: the question and the top items stay open, the rest are strips
        var keep = b.part.amber || b.id === 'items';
        fold(b, !keep, true);
        if (!keep) { b.el.classList.add('read'); }
      }
      if (b.part.amber) { b.el.classList.add('waits'); waits += list(b.part.rows, 8).length; }
      b.seg.className = 'seg done' + (b.part.amber ? ' ask' : '');
      b.bar.style.width = '100%';
    });
    if (waits) {
      setState('Done · ' + waits + (waits === 1 ? ' question waits' : ' questions wait'), 'wait');
    } else {
      setState(parts.length ? 'Done' : 'Nothing to show', '');
    }
  }

  // ---- the small orb ----------------------------------------------------------------------------------------------
  // Drawn on a 2D canvas, as the board's ring orb is, at the screen's own pixels (devicePixelRatio): every ring is a crisp
  // line, with its glow as soft bands (a tilted or turning CSS layer is drawn soft, and a tilted one is slow). The same six
  // rings as the installed orb, in its colours, in mock units (a 300 px orb, drawn 46 px): the dashed outer ring, the dotted
  // tick ring that turns (40 s), the cyan quarter arc that turns (5 s), the thick cyan ring that swells with his voice
  // (--amp: its glow and its size), the thin white ring and the white arc that turns back (9 s); the whole orb breathes
  // (7 s). 30 Hz at most; not at all while the page is hidden; one still frame while motion is off (the calm level turns
  // 1.5x slower). Only the canvas's own pixels change: no layout, no CSS animation.
  var ORB_CSS = 64, ORB_U = 46 / 300, ORB_MS = 28;
  var ICE = [143, 235, 255], WHITE = [242, 253, 255], CYAN = [53, 211, 240], TICK = [191, 244, 255];
  function rgba(c, a) { return 'rgba(' + c[0] + ',' + c[1] + ',' + c[2] + ',' + Math.max(0, Math.min(1, a)).toFixed(3) + ')'; }
  function thin(w) { return Math.max(w, 3.4); }       // a line is never finer than about 0.5 css px (it would be soft)

  function orbGlow(ctx, from, to, alpha, colour) {    // a soft band: ``alpha`` at radius ``from``, clear at ``to``
    var lo = Math.max(0, Math.min(from, to)), hi = Math.max(from, to), outward = to > from;
    var g = ctx.createRadialGradient(0, 0, lo, 0, 0, hi);
    [0, 0.2, 0.4, 0.6, 0.8, 1].forEach(function (s) {
      g.addColorStop(outward ? s : 1 - s, rgba(colour, alpha * Math.pow(1 - s, 2)));
    });
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(0, 0, hi, 0, 2 * Math.PI);
    ctx.arc(0, 0, lo, 0, 2 * Math.PI, true);
    ctx.fill('evenodd');
  }

  function orbRing(ctx, radius, width, colour, from, to) {
    ctx.lineWidth = width;
    ctx.strokeStyle = colour;
    ctx.beginPath();
    ctx.arc(0, 0, radius, from || 0, to === undefined ? 2 * Math.PI : to);
    ctx.stroke();
  }

  function drawOrbPicture(ctx, scale, breath, turn2, turn3, turn6, amp) {
    var TAU = 2 * Math.PI, pad = ORB_CSS / 2;
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    ctx.clearRect(0, 0, ORB_CSS, ORB_CSS);
    ctx.translate(pad, pad);
    ctx.scale(ORB_U, ORB_U);
    ctx.lineCap = 'butt';
    var bloom = ctx.createRadialGradient(0, 0, 0, 0, 0, 180);      // the light behind it
    bloom.addColorStop(0, rgba(CYAN, 0.22 + amp * 0.25));
    bloom.addColorStop(0.637, rgba(CYAN, 0.06));
    bloom.addColorStop(0.989, rgba(CYAN, 0));
    ctx.fillStyle = bloom;
    ctx.beginPath();
    ctx.arc(0, 0, 180, 0, TAU);
    ctx.fill();
    var grow = 1 + 0.045 * breath;                                // the whole orb breathes
    ctx.save();
    ctx.scale(grow, grow);
    ctx.globalAlpha = 0.92 + 0.08 * breath;
    ctx.save();                                                   // r1: the dashed outer ring
    ctx.setLineDash([9, 8]);
    orbRing(ctx, 136, thin(2.2), rgba(ICE, 0.32));
    ctx.restore();
    ctx.save();                                                   // r2: the dotted tick ring, turning
    ctx.rotate(turn2 * TAU);
    ctx.lineWidth = thin(2.4);
    ctx.strokeStyle = rgba(TICK, 1);
    ctx.beginPath();
    for (var i = 0; i < 60; i += 1) {
      var a = i * TAU / 60;
      ctx.moveTo(Math.cos(a) * 111, Math.sin(a) * 111);
      ctx.lineTo(Math.cos(a) * 122, Math.sin(a) * 122);
    }
    ctx.stroke();
    ctx.restore();
    orbGlow(ctx, 113.7, 130, 0.26, CYAN);                         // r3: its glow, and the quarter arc, turning
    ctx.save();
    ctx.rotate(turn3 * TAU);
    orbRing(ctx, 112.2, thin(3.1), rgba(CYAN, 1), -0.75 * Math.PI, -0.25 * Math.PI);
    ctx.restore();
    var swell = 1 + amp * 0.07, spread = 4 + amp * 8, blur = 24 + amp * 40;
    ctx.save();                                                   // r4: the thick ring, its glow in and out
    ctx.scale(swell, swell);
    orbGlow(ctx, 90, 90 + blur - spread, 0.54, CYAN);
    orbGlow(ctx, 83, 57, 0.4, CYAN);
    orbRing(ctx, 86.5, 7, rgba(CYAN, 1));
    ctx.restore();
    orbGlow(ctx, 68, 82, 0.45, ICE);                              // r5: the thin white ring
    orbRing(ctx, 67, 5, rgba(WHITE, 1));
    ctx.save();                                                   // r6: the white arc, turning back
    ctx.rotate(turn6 * TAU);
    orbRing(ctx, 77, 4.4, rgba(WHITE, 1), 0.75 * Math.PI, 2.25 * Math.PI);
    ctx.restore();
    ctx.restore();
  }

  function drawOrbFrame(now) {
    if (!orbCtx || !orbEl) { return; }
    if (document.hidden) { orbDrawn = 0; orbDirty = true; return; }   // not drawn while nobody sees it
    var still = reduced();
    if (still ? !orbDirty : now - orbDrawn < ORB_MS) { return; }
    var dt = orbDrawn ? Math.min(0.1, (now - orbDrawn) / 1000) : 0;
    orbDrawn = now;
    orbDirty = false;
    orbDraws += 1;
    if (!still) { orbClock += dt / (level === 'calm' ? 1.5 : 1); }
    var dpr = window.devicePixelRatio || 1;
    if (dpr !== orbDpr) {
      orbDpr = dpr;
      orbEl.width = orbEl.height = Math.max(1, Math.round(ORB_CSS * dpr));
    }
    var breath = 0.5 - 0.5 * Math.cos(2 * Math.PI * orbClock / 7);
    drawOrbPicture(orbCtx, orbEl.width / ORB_CSS, breath, orbClock / 40, orbClock / 5, -orbClock / 9, orbAmp);
  }

  function amp(value) {
    var v = Number(value);
    if (!isFinite(v)) { return; }
    ampSynthetic = v < 0;
    ampLevel = ampSynthetic ? 0.35 : Math.max(0, Math.min(1, v));
    paintAmp(ampLevel);
  }

  function paintAmp(v) {
    if (v !== orbAmp) { orbAmp = v; orbDirty = true; }
    var b = byId[liveId];
    if (b) {
      var t = performance.now() / 60;
      b.waves.forEach(function (bar, k) { bar.style.height = (3 + v * 7 * Math.abs(Math.sin(t + k * 1.3))) + 'px'; });
    }
  }

  function tick() {
    if (ampSynthetic && liveId) { paintAmp(0.3 + 0.3 * Math.abs(Math.sin(performance.now() / 140))); }
    drawOrbFrame(performance.now());
    requestAnimationFrame(tick);
  }

  function syncRoot() {
    document.documentElement.className = 'motion-' + level + (layoutMode === 'hud' ? ' layout-hud' : '');
  }

  function setMotion(word) {
    level = word === 'calm' || word === 'off' ? word : 'lively';
    syncRoot();
    orbDirty = true;
  }

  function setLayout(word) {
    var next = word === 'hud' ? 'hud' : 'tab';
    if (next === layoutMode) { return; }
    layoutMode = next;
    syncRoot();
    if (layoutMode !== 'hud') {
      parts.forEach(function (b) { fold(b, false, true); b.el.classList.remove('here'); });
    }
    place();
    lastSize = -1;
    scheduleSize();
  }

  function apply(raw) {
    var message;
    try { message = JSON.parse(raw); } catch (ignored) { return false; }
    if (!message || typeof message !== 'object') { return false; }
    switch (message.type) {
      case 'load': load(message); break;
      case 'open': if (typeof message.part === 'string') { open(message.part, false); } break;
      case 'fill': if (typeof message.part === 'string') { fill(message.part, message.row | 0, Number(message.ms) || 0, false); } break;
      case 'acts': if (typeof message.part === 'string') { acts(message.part, false); } break;
      case 'rest': rest(); break;
      case 'amp': amp(message.level); break;
      case 'motion': setMotion(message.level); break;
      case 'layout': setLayout(message.mode); break;
      default: return false;
    }
    return true;
  }

  // ---- start ------------------------------------------------------------------------------------------------------

  function connect() {
    var transport = window.qt && window.qt.webChannelTransport;
    if (typeof QWebChannel !== 'function' || !transport) { return; }
    new QWebChannel(transport, function (channel) {
      bridge = channel.objects.bridge || null;
      var done = false;
      function finish() {
        if (done) { return; }
        done = true;
        if (!readySent) { readySent = true; post('ready', {v: 1}); }
      }
      setTimeout(finish, 1500);
      try {
        var style = getComputedStyle(document.documentElement);
        var display = style.getPropertyValue('--font-display'), body = style.getPropertyValue('--font-body'),
            mono = style.getPropertyValue('--font-mono');
        Promise.all(['700 21px ' + display, '400 13px ' + body, '500 10px ' + mono]
          .map(function (spec) { return document.fonts.load(spec); })).then(finish, finish);
      } catch (ignored) { finish(); }
    });
  }

  function start() {
    board = document.getElementById('board');
    strip = document.getElementById('strip');
    beams = document.getElementById('beams');
    if (!board || !strip || !beams) { return; }
    buildStrip();
    document.addEventListener('dragstart', function (event) { event.preventDefault(); });
    document.addEventListener('keydown', function (event) {
      if (layoutMode === 'hud' && event.key === 'Escape') { event.preventDefault(); post('close', {}); }
    });
    if (window.matchMedia) {
      var narrow = window.matchMedia('(max-width: 899px)');
      if (narrow.addEventListener) { narrow.addEventListener('change', place); }
    }
    if (window.MutationObserver) {
      new MutationObserver(scheduleSize).observe(board, {attributes: true, subtree: true, attributeFilter: ['class']});
    }
    document.addEventListener('visibilitychange', function () { orbDrawn = 0; orbDirty = true; });
    requestAnimationFrame(tick);
    connect();
  }

  // what the orb shows, in numbers (the tests read it): how many pictures it has drawn, their pixels, the screen's ratio
  function orbLook() { return {draws: orbDraws, w: orbEl ? orbEl.width : 0, h: orbEl ? orbEl.height : 0, dpr: orbDpr, still: reduced()}; }
  window.blocks = {apply: apply, orb: orbLook};
  if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', start); } else { start(); }
})();
