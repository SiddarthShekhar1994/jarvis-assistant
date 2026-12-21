/* The board's page (the new look, parts 3, 4, 5a, 5b and 5c): Jarvis's own code, no library. Every element is made with
   createElement, every word is set with textContent and every listener with addEventListener: no markup is ever read,
   no address is ever opened. The app sends board.apply(<JSON text>), checked in Python first and checked here again;
   the page answers on its web channel with bridge.post(kind, <JSON text>), the short list Python accepts (ready, layout,
   focus, open, close, pin, bring_back, go_approvals, send_these - the "Send these N" button of the "waits for your OK"
   frame, drawn only when the app sends its number - clear, restore, show_new, reading, focus_out, landed, big,
   go, hold, retry - a failed frame's Try again, drawn only when the app sends the frame with "retry" - briefing: a
   button of the briefing rundown's frames, its frame, row and word only - todo: the box of a to-do row, its frame,
   the row's key and ticked or not, only - and followup: a FOLLOW-UPS row's press, its frame and the row's ref only). The canvas (PLAN-canvas part 1): the same page is Home itself - the orb and the corners' controls under
   the board (makeCanvas, at the first orb or canvas message; a board beside a conversation has none of it). Part 2: on
   the canvas the frames are laid out over the whole screen on a 12-column grid (packCanvas), in the mock's glowing
   style, with the task card, the boot of an arriving frame, Tidy and Clear view's lines into the orb.
   DESIGN-SPEC 3.1 (the bar, the groups, the index strip, "N more below" and the fades), 3.2 (the frame), 3.3 (the kinds
   and the satellite), 3.4 (its states: lit, changed), 3.5 (order, parking, pin, close, Clear, open big), 3.6 (the
   keyboard), 5 (motion) and 8 (the cue line's stub). The app is the source of truth: what the owner does shows here at
   once, the app decides and sends a frame's flags again when its decision differs. */
(function () {
  'use strict';

  var MESSAGE_CAP = 32768;                     // bytes of one message's JSON (board.protocol.MESSAGE_CAP) ...
  var TODOS_MESSAGE_CAP = 262144;              // a to-do frame's JSON may be this long: its "rest" (board.protocol.TODOS_MESSAGE_CAP)
  var TODO_REST_CAP = 300;                     // the rows of that "rest" (board.protocol.TODO_REST_CAP)
  var PICTURE_CAP = 419840;                    // ... a picture message's one data: URL apart (PICTURE_CAP)
  var PICTURE_PREFIX = 'data:image/jpeg;base64,';
  var BASE64 = /^[A-Za-z0-9+\/]*={0,2}$/;
  var ID = /^[A-Za-z0-9_-]{1,40}$/;
  var FOLLOWUP_REF = /^[0-9a-f]{16}$/;          // a follow-up row's ref (board.protocol.FOLLOWUP_REF_LEN)
  var SUMMARY_CAP = 100;                         // a to-do row's one-line summary (board.protocol.SUMMARY_CAP)
  var GO_TOKEN = /^g[0-9a-f]{20}$/;              // a to-do row's Go token (board.protocol.GO_TOKEN_RE): the app holds the link
  var CAPS = {title: 60, meta: 40, text: 400, status_text: 160, status_meta: 40, waits: 60, rows: 8, spans: 32,
              ticks: 13, tick: 8, pill: 16, topic: 40, time: 16};
  var DAY_MINUTES = 1440;
  var FRAME_FIELDS = ['type', 'id', 'kind', 'title', 'meta', 'body', 'status', 'status_text', 'status_meta', 'waits',
                      'changed', 'pinned', 'closed', 'fact', 'group', 'retry'];
  var MAX_GROUPS = 8;
  var DESK_STATES = ['enter', 'leave'];
  var FOCUS_PARTS = ['board', 'strip', 'next', 'prev', 'controls'];
  var GROUP_FADE_MS = 160;                     // a group that leaves for room fades, then goes
  var STATUSES = ['ok', 'failed', 'empty'];
  var CALENDAR_STATES = ['', 'past', 'now', 'next', 'free', 'new', 'struck', 'today'];
  var SPAN_KINDS = ['busy', 'next', 'free'];
  // The Today strip of the Now group's day frame (the "Next up" plan, part 4): board.protocol.STRIP_*.
  var STRIP = {labels: ['', 'TOMORROW'], eventStates: ['', 'past', 'now'], blockStates: ['suggest', 'kept', 'waits'],
               events: 16, blocks: 6, allday: 3, ticks: 16, lanes: 3, keep: 2};
  var STRIP_KEYS = ['day', 'first', 'last', 'label', 'now_min', 'ticks', 'events', 'allday', 'blocks'];
  var STRIP_EVENT_KEYS = ['start', 'end', 'title', 'time', 'lane', 'state', 'go'];
  var STRIP_BLOCK_KEYS = ['ref', 'at', 'start', 'end', 'title', 'time', 'lane', 'state'];
  var KEEP_HOLD_MS = 4000;                     // a Keep the app did not take is pressable again after this
  var TODO_STATES = ['open', 'waits', 'done'];
  var TODO_KEY = /^[A-Za-z0-9_-]{1,40}$/;      // a to-do row's key (board.protocol.TODO_KEY_CAP)
  var NOTION_KEY = /^nt-[0-9a-f]{32}$/;         // a Notion row's key (board.protocol._NOTION_KEY): exactly this, or no key
  var TODO_NOTES = ['unsaved', 'share'];       // the words under a to-do list, by code (board.protocol.TODO_NOTES)
  var LATER_WORDS = ['tonight', 'tomorrow', 'weekend'];     // a Later choice (board.protocol.LATER_WORDS)
  var MOMENT = /^20[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[03]0$/;   // a slot's start
  var PICK_DAY = /^20[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$/;
  var PICK_CLOCK = /^([01][0-9]|2[0-3]):[03]0$/;
  var PICK_FIRST = 7 * 60;                      // the picker's times: 7:00 to 23:00 every half hour (board.protocol.PICK_*)
  var PICK_LAST = 23 * 60;
  var PICK_STEP = 30;
  var UNDO_TOKEN = /^u[0-9a-f]{12}$/;           // a toast's Undo token (board.protocol.NEXT_UNDO_RE)
  var TOAST_MS = 12000;                         // a toast stays this long
  // The to-do tick (the mock's timings, each x --k except the beat): the row slides to its place SLIDE_MS after the
  // beat BEAT_MS (an un-tick: UNDO_MS), and the owner's tick stands in for the app's frame for HOLD_MS at most.
  var TICK = {beat: 900, undo: 250, slide: 340, hold: 8000, grace: 80};
  var CAPTURE_STATES = ['waits', 'on_calendar', 'decided', 'past', 'cant_add'];   // board.protocol.CAPTURE_STATES
  var MOTIONS = {lively: 1, calm: 1.6, off: 0};
  var MAX_FRAMES = 24;
  var MAX_PINS = 6;                            // a 7th pin says why in the frame's meta (board.protocol.MAX_PINS)
  var MAX_ANIMATED = 6;                        // frames of one arrival that draw in; the rest are there at once
  var STAGGER_MS = 80, DRAW_MS = 800, LAP_MS = 900, FADE_MS = 160, HEIGHT_MS = 200;
  var CLOSED_MS = 8000;                        // a closed frame's row offers Bring back this long (the app removes it);
                                               // never while the row has the pointer or the focus (hold), and its time
                                               // starts again once it has neither
  var NOTE_MS = 4000;                          // the 7th pin's note stays this long
  var ROOM_MS = 220;                           // a group arrives: room is made for it ...
  var ROOM_WAIT_MS = 40;                       // ... once the frames that came with it are in
  var LAYOUT_MS = 100;                         // at most 10 layouts a second ...
  var SCROLL_END_MS = 150;                     // ... and one more this long after a scroll stops
  var VIEW_MS = 16;                            // the strip, "N more below" and the fades follow a change this soon
  var READING_MS = 1000;                       // a sign of reading (a wheel, a key, a press) at most once a second
  var BATCH_MS = 300, FONT_WAIT_MS = 1500;
  // The frames area's own rules (DESIGN-SPEC 2.1, 2.3, 3.1): small kinds pair from a 500 px area and go three across
  // from 756 px (each at least 244 px); a frame is in view between 6 px from its top and 40 px from its end; one whose
  // bottom edge is inside the last 16 px is not fully in view (it counts in "N more below").
  var PAIRS_FROM = 500, TRIOS_FROM = 756, IN_VIEW_TOP = 6, IN_VIEW_END = 40, EDGE = 16;
  var SMALL_KINDS = ['todos', 'timeline', 'chart', 'maths'];
  // Part 5c: a frame lands when its outline is complete (260 ms into its draw-in); the cue line's stub draws in after
  // the app's native part (board.css: 200 ms, then 40 ms) and fades 400 ms after its sentence; it meets the frame in
  // the middle of the part of it in sight (at least 4 px: desk_cue.anchor does the same), its dot 6 px from the frame.
  // Open big scales 260 ms up and 220 ms down.
  var OUTLINE_MS = 260, CUE_FADE_MS = 400, MIN_SEEN = 4, DOT_GAP = 6;
  var SCALE_MS = 260, UNSCALE_MS = 220, BIG_LIMIT = 100000;
  // Part 6 fixes: open big steps a table's and maths' sizes down this many times (board.css fit-1 to fit-3, the last
  // the board's own) before its body scrolls; a key scrolls it a line of this many px (a page: its height less a line).
  var FIT_STEPS = 3, FIT_KINDS = ['table', 'maths'], LINE_PX = 40;
  var LANDED_STEPS = ['outline', 'done'];
  // Part 6, Ask's typed frames (board.protocol's caps; board.ask_frames made each one from the model's own, checked):
  // a table 6 x 12, a chart's 8 bars, a timeline's 8 nodes, maths' 8 steps and its tree (6 levels, 64 nodes a frame).
  var TABLE = {columns: 6, rows: 12, column: 24, cell: 40, unit: 12, change: 80, source: 60};
  var CHART = {bars: 8, label: 24, text: 24};
  var TIMELINE = {nodes: 8, when: 24, words: 40};
  var MATHS = {steps: 8, name: 24, depth: 6, nodes: 64, text: 24};
  var NUMBER_LIMIT = 1e15;                     // a number on the board is under this (and finite)
  var NODE_STATES = ['done', 'next', 'due', ''];
  // The canvas, part 3: the resting frames' counts and an agent's states (board.protocol's APPROVALS_MAX,
  // RESTING_COUNT_MAX and AGENT_STATES); the words of each state are the page's own.
  var RESTING = {approvals: 999, count: 999};
  var AGENT_STATES = ['on', 'paused', 'off'];
  var AGENT_WORDS = {on: 'On', paused: 'Paused', off: 'Not on yet'};
  // The briefing rundown (PLAN-briefing part 3): its frames' styles, caps and buttons (board.protocol's BRIEFING_*). Each
  // button's words are the page's own; a press asks the app "briefing" with the frame, the row and the word - never a
  // send, an approve or an add (Send and Review open the card on Approvals, where its own Send, hold and Undo are).
  var BRIEFING = {title: 90, text: 200, line: 80, lines: 4, acts: 4, foot: 2, host: 120};
  var BRIEFING_TOKEN = /^[0-9a-f]{8}$/;          // a row's token (board.protocol BRIEFING_TOKEN_LEN hex characters)
  var BRIEFING_STYLES = ['items', 'questions', 'opportunities'];
  var BRIEFING_ROW_ACTS = ['send', 'edit', 'review', 'open', 'plan_tomorrow', 'done', 'not_important', 'yes',
                           'already_done'];
  var BRIEFING_FOOT_ACTS = ['open_all'];
  var BRIEFING_WORDS = {send: 'Send', edit: 'Edit', review: 'Review', open: 'Open', plan_tomorrow: 'Plan tomorrow',
                        done: 'Done', not_important: 'Not important', yes: 'Yes', already_done: 'Already done',
                        open_all: 'Open all'};
  // The settings card (plan "Jarvis changes Windows settings", part 3; board.protocol's SETTING_*): a row per setting with a
  // box, what it is now and would become, buttons. The page's own words say the state of a row; a press asks the app
  // ("setting"): it never changes a setting itself.
  var SETTING = {words: 60, act: 40, acts: 3, n: 99};
  // Part 6: guided (a page the owner opens by clicking), opened, info (a kind of ask with no recipe: steps, maybe a page) and
  // off_limits (red, only Close); a "step" row is a numbered line of plain words (the box shows its number, never a tick).
  var SETTING_STATES = ['waits', 'running', 'done', 'partial', 'undone', 'undo_waits', 'flip', 'guided', 'opened', 'info',
                        'off_limits'];
  var SETTING_ROW_STATES = ['ticked', 'unticked', 'already', 'checking', 'done', 'failed', 'back', 'step'];
  var SETTING_STYLES = ['go', 'quiet', 'plain'];
  var SETTING_ACTS = ['go', 'not_now', 'undo', 'undo_force', 'leave', 'retry', 'turn_on', 'open_page', 'check', 'close'];
  var SETTING_ASKS = {waits: true, running: true, undo_waits: true, flip: true, guided: true};   // amber: it asks, or it is being made
  var SETTING_ROW_WORDS = {ticked: 'Will change', unticked: 'Left as it is', already: 'Already fine',
                           checking: 'Checking', done: 'Done', failed: "Didn't stick", back: 'Put back', step: 'Step'};
  var SETTING_STATE_LINE = {checking: 'Checking', failed: "Didn't stick"};
  var MATHS_OPS = Object.create(null);         // an op and how many arguments it takes (never a prototype's key)
  [['+', 2, 8], ['-', 1, 2], ['*', 2, 8], ['/', 2, 2], ['=', 2, 4], ['frac', 2, 2], ['pow', 2, 2], ['root', 1, 2],
   ['()', 1, 1], ['or', 2, 4]].forEach(function (op) { MATHS_OPS[op[0]] = [op[1], op[2]]; });
  var MINUS = '−';
  var NUMBER_TEXT = /^−?(?:0|[1-9][0-9]{0,2}(?:,[0-9]{3})*)(?:\.[0-9]+)?$/;      // "3,400", "0.25", "−4"
  var VALUE_TEXT = /^−?(?:0|[1-9][0-9]{0,2}(?:,[0-9]{3})*)(?:\.[0-9]+)?[kMBT]?$/;   // ... and "3.4k"
  var MATHS_NAME = /^[A-Za-zΑ-ΡΣ-Ωα-ω]{1,12}$/;
  var ZERO = /^[+\-−]?[$€£]?0+(?:[.,]0+)?%?$/;   // a cell that says none: INK_4
  var FIGURE = /^[+\-−]?[$€£]?[0-9]/;             // a delta line that starts with its figure ("+500")
  var FIGURE_TEXT = /^[+\-−]?[$€£]?[0-9][0-9,.]*[kMBT%]?$/;     // a big number's figure (board.protocol's)
  var SVG = 'http://www.w3.org/2000/svg';
  var WORDS = {
    changed: 'Changed', tryAgain: 'Try again', bringBack: 'Bring back', closed: 'Closed: ',
    keysFirst: 'Enter open big · P pin', keysSecond: 'Del close · Esc ask bar', dot: '·',
    approvalsKey: 'Ctrl 3', pin: 'Pin', unpin: 'Unpin', openBig: 'Open big', close: 'Close', frameWord: ' frame',
    waits: 'Waits', done: 'Done', tick: 'Mark done', untick: 'Mark not done', pictureOnly: 'Picture only', unread: 'Unread',
    notSaved: 'Not saved', go: 'Go \u2197', later: 'Later', schedule: 'Schedule', backFromLater: 'Back from later',
    applyBy: 'Apply by ', apply: 'Apply \u2197', details: 'Details \u2197', notForMe: 'Not for me',
    laterWhen: 'Come back when?', scheduleWhen: 'Do this when?', pickTime: 'Pick a time\u2026', pickTitle: 'Pick a time',
    free: 'Free', noFree: 'No free time found in the next days.', calNote: 'Adds a block to your Google Calendar.',
    laterNote: 'The row hides until then. Nothing else changes.', set: 'Set', backBack: 'Back', undo: 'Undo',
    daysWord: 'Day', timesWord: 'Time',
    allDay: 'All day', suggested: 'Suggested', keep: 'Keep', keepBoth: 'Keep both', onCalendar: 'On your calendar',
    waitsOk: 'Waits for your OK', stripTomorrow: 'Tomorrow', stripNow: 'Now',
    board: 'Board', frame: ' frame', frames: ' frames', waitsCount: ' waits', all: 'All', pinned: 'Pinned',
    clear: 'Clear', show: 'Show', newAbove: 'New answer above', moreBelow: ' more below', boardCleared: 'Board cleared',
    pinsFull: '6 pins at most · unpin one first', strip: 'Frames on the board', waitsOnYou: ', waits on you',
    newAnswer: 'New answer, ', showMore: ', show it in full', clearAll: 'Clear: take away every unpinned frame',
    bringBackCleared: 'Bring back the cleared frames', showNew: 'New answer above: show it',
    openBigMeta: 'Open big', backToBoard: 'Esc back to the board', today: 'Today',
    openApprovals: 'Open Approvals', sendThese: 'Send these ', openAgents: 'Open Agents', moreWait: ' more wait', moreAgents: ' more agents',
    ran: 'Ran ', nextRun: 'Next ', notRun: 'Not run yet', nothingNew: 'Nothing new', proposed: ' proposed',
    proposalWaits: '1 proposal waits', proposalsWait: ' proposals wait', dotSep: ' · '
  };
  // The line under a to-do list, by the code the app sent (board.protocol.TODO_NOTES): the words are the page's own.
  var TODO_NOTE_WORDS = {unsaved: "Notion didn't answer, so these are kept here. Jarvis saves them at the next rescan.",
                         share: "Share the To-do's database with Jarvis in Notion."};
  var STATE_WORDS = {done: 'Done', next: 'Next', due: 'Due'};   // a timeline node's state, its non-colour cue
  // Each kind's glyph (holo's icons, drawn by tokens.css) and its name (the index strip's accessible names).
  var GLYPHS = {text: 'read-all', calendar: 'calendar', mail_thread: 'mail', mail_list: 'inbox', todos: 'todos',
                picture: 'image', table: 'table', chart: 'chart', timeline: 'timeline', maths: 'maths',
                number: 'chart', approvals: 'diamond', agents: 'board', capture: 'calendar', briefing: 'todos',
                settings: 'settings', hackathons: 'calendar', review: 'calendar'};
  var KIND_WORDS = {text: 'Answer', calendar: 'Calendar', mail_thread: 'Mail', mail_list: 'Mail list',
                    todos: 'To-dos', picture: 'Picture', table: 'Table', chart: 'Chart', timeline: 'Timeline',
                    maths: 'Maths', number: 'Number', approvals: 'Waits for your OK', agents: 'Agents',
                    capture: 'Capture', briefing: 'Briefing', settings: 'Windows settings', hackathons: 'Hackathons',
                    review: 'Week in review'};
  // A capture's row states in words (build plan item 3): the non-colour cue of each.
  var CAPTURE_WORDS = {waits: 'Waits', on_calendar: 'On your calendar', decided: 'Decided', past: 'Past',
                       cant_add: "Can't add"};

  // The renderer table: one function per kind (DESIGN-SPEC 3.3). Each checks the frame's body as board.protocol does
  // (its keys, types, caps and lists) and throws on anything it can't show - the message is then dropped and nothing
  // changes - then fills the body from that data, every word as text. A row whose main words are empty is the
  // "+N MORE" row: only its meta shows.
  var KINDS = Object.create(null);

  KINDS.text = function (body, frame) {
    var data = frame.body;
    if (!onlyKeys(data, ['text', 'rows']) || !words(data.text, CAPS.text)) {
      throw new TypeError('text');
    }
    var rows = data.rows === undefined ? [] : rowsOf(data, ['lead', 'text', 'meta'], function (row) {
      return words(row.lead, CAPS.meta) && words(row.text, CAPS.title) && words(row.meta, CAPS.meta);
    });
    if (data.text) {
      body.appendChild(make('p', 'f-text t-body-sm', data.text));
    }
    if (!rows.length) {
      return;
    }
    var leads = rows.some(function (row) { return row.lead !== ''; });
    var table = make('div', 'tx-rows' + (leads ? ' leads' : ''));
    rows.forEach(function (row) {
      if (!row.lead && !row.text) {
        table.appendChild(more(row.meta));
        return;
      }
      var line = make('div', 'tx-row');
      if (leads) {
        line.appendChild(make('span', 'tx-lead t-frame-time', row.lead));
      }
      line.append(make('span', 'tx-text', row.text), make('span', 'tx-meta', row.meta));
      table.appendChild(line);
    });
    body.appendChild(table);
  };

  // ---- the Today strip (the "Next up" plan, part 4) -------------------------------------------------------------------
  // The hours from now to 11 PM, drawn from what the app sent: the owner's events solid (a click opens one in Google Calendar
  // through its Go token), the blocks he asked for solid (dashed while they wait on his OK) and up to two suggested blocks dashed,
  // each with a Keep, and Keep both when there are two. Overlapping events stack in lanes, one name per block, clipped by the block.
  // The page never sends a time, a title or a link: Keep names the refs, Go names the token.
  function stripOk(strip) {
    if (!exactKeys(strip, STRIP_KEYS) || typeof strip.day !== 'string' || !PICK_DAY.test(strip.day)
        || !whole(strip.first, 0, DAY_MINUTES) || !whole(strip.last, strip.first + 1, DAY_MINUTES)
        || STRIP.labels.indexOf(strip.label) < 0 || !whole(strip.now_min, -1, DAY_MINUTES)
        || (strip.now_min !== -1 && (strip.now_min < strip.first || strip.now_min > strip.last))
        || !list(strip.ticks, STRIP.ticks) || !list(strip.events, STRIP.events) || !list(strip.allday, STRIP.allday)
        || !list(strip.blocks, STRIP.blocks)) {
      return false;
    }
    var first = strip.first, last = strip.last;
    var refs = strip.blocks.map(function (block) { return block.ref; });
    return strip.ticks.every(function (tick) {
      return exactKeys(tick, ['at', 'text']) && whole(tick.at, first, last) && words(tick.text, CAPS.tick);
    }) && strip.events.every(function (event) {
      return onlyKeys(event, STRIP_EVENT_KEYS) && STRIP_EVENT_KEYS.every(function (key) { return key === 'go' || key in event; })
        && whole(event.start, first, last) && whole(event.end, event.start, last) && words(event.title, CAPS.title)
        && words(event.time, CAPS.meta) && whole(event.lane, 0, STRIP.lanes - 1) && STRIP.eventStates.indexOf(event.state) >= 0
        && (event.go === undefined || (typeof event.go === 'string' && GO_TOKEN.test(event.go)));
    }) && strip.allday.every(function (title) {
      return words(title, CAPS.title);
    }) && strip.blocks.every(function (block) {
      return exactKeys(block, STRIP_BLOCK_KEYS) && todoKey(block.ref) && typeof block.at === 'string' && MOMENT.test(block.at)
        && whole(block.start, first, last) && whole(block.end, block.start, last) && words(block.title, CAPS.title)
        && words(block.time, CAPS.meta) && whole(block.lane, 0, STRIP.lanes - 1) && STRIP.blockStates.indexOf(block.state) >= 0
        && (block.state !== 'suggest' || block.lane === 0);
    }) && new Set(refs).size === refs.length && strip.blocks.filter(function (block) {
      return block.state === 'suggest';
    }).length <= STRIP.keep;
  }

  function stripNode(item, span, first, tag, cls, tail) {      // a block on the strip: its name (clipped) and, for a reader, its time
    var node = tag === 'button' ? make('button', cls) : make('div', cls);
    if (tag === 'button') {
      node.type = 'button';
    }
    place(node, (item.start - first) / span, (item.end - item.start) / span);
    node.style.setProperty('--lane', String(item.lane));
    var tip = make('span', 'cal-tip', item.title + ' \u00b7 ' + item.time);   // the whole name and the time, on hover or focus
    tip.setAttribute('aria-hidden', 'true');
    node.append(make('span', 'cal-bt', item.title), make('span', 'cal-sr', ', ' + item.time + tail), tip);
    return node;
  }

  function keepPress(frameId, refs, nodes) {   // Keep: the app is asked once; the buttons stay (and keep the keyboard) but do nothing meanwhile
    if (nodes.some(function (node) { return node.getAttribute('aria-disabled') === 'true'; })) {
      return;
    }
    nodes.forEach(function (node) { node.setAttribute('aria-disabled', 'true'); });
    post('keep_block', {id: frameId, refs: refs});
    setTimeout(function () {
      nodes.forEach(function (node) { node.removeAttribute('aria-disabled'); });
    }, KEEP_HOLD_MS);
  }

  function dayStrip(frameId, strip, clock) {
    var span = strip.last - strip.first;
    var root = make('div', 'cal-strip');
    var lanes = 1;
    strip.events.concat(strip.blocks).forEach(function (item) { lanes = Math.max(lanes, item.lane + 1); });
    var head = make('div', 'cal-sh');
    if (strip.label) {
      head.appendChild(make('span', 'cal-sl t-badge', strip.label === 'TOMORROW' ? WORDS.stripTomorrow : strip.label));
    }
    strip.allday.forEach(function (title) {      // an all-day event: a thin label above the hours, never a block
      var line = make('span', 'cal-ad');
      line.append(make('i', 'cal-ad-w t-badge', WORDS.allDay), make('span', 'cal-ad-t', title));
      head.appendChild(line);
    });
    if (head.firstChild) {
      root.appendChild(head);
    }
    var hours = make('div', 'cal-st-hours');
    hours.setAttribute('aria-hidden', 'true');
    strip.ticks.forEach(function (tick) {
      var at = (tick.at - strip.first) / span;
      var label = make('span', at <= 0 ? 'start' : at >= 1 ? 'end' : '', tick.text);
      place(label, at, 0);
      hours.appendChild(label);
    });
    var plot = make('div', 'cal-plot');
    plot.style.setProperty('--lanes', String(lanes));
    plot.appendChild(make('i', 'cal-axis'));
    strip.ticks.forEach(function (tick) {
      var mark = make('i', 'cal-sk');
      mark.setAttribute('aria-hidden', 'true');
      place(mark, (tick.at - strip.first) / span, 0);
      plot.appendChild(mark);
    });
    if (strip.now_min >= 0) {
      var past = make('i', 'cal-past');            // the hours already gone, hatched
      past.setAttribute('aria-hidden', 'true');
      place(past, 0, (strip.now_min - strip.first) / span);
      var line = make('i', 'cal-now-mark');
      line.setAttribute('aria-hidden', 'true');
      line.appendChild(make('b', '', clock ? WORDS.stripNow + ' ' + clock : WORDS.stripNow));   // "NOW 6:40": the clock is its label
      place(line, (strip.now_min - strip.first) / span, 0);
      plot.append(past, line);
    }
    strip.events.forEach(function (event) {
      var node = stripNode(event, span, strip.first, event.go ? 'button' : 'div',
                           'cal-ev' + (event.state ? ' ' + event.state : '') + (event.go ? ' opens' : ''), '');
      if (event.go) {
        node.addEventListener('click', function (press) {
          press.stopPropagation();
          post('go_item', {id: frameId, token: event.go});
        });
      }
      plot.appendChild(node);
    });
    var wanted = [];
    strip.blocks.forEach(function (block) {
      var word = block.state === 'suggest' ? WORDS.suggested : block.state === 'waits' ? WORDS.waitsOk : WORDS.onCalendar;
      plot.appendChild(stripNode(block, span, strip.first, 'div', 'cal-bk ' + block.state, ', ' + word));
      if (block.state === 'suggest') {
        wanted.push(block);
      }
    });
    root.append(hours, plot);
    if (strip.now_min >= 0 && typeof ResizeObserver === 'function') {
      new ResizeObserver(function () { fitStrip(root); }).observe(root);     // (drawn once it has a width, and again at each resize)
    }
    if (wanted.length) {                         // the suggested blocks, each with its Keep; Keep both for the two
      var line2 = make('div', 'cal-sug');
      var buttons = [];
      line2.appendChild(make('span', 'cal-sug-w t-badge', WORDS.suggested));
      wanted.forEach(function (block) {
        todoSeq += 1;
        var item = make('span', 'cal-sg');
        var name = make('span', 'cal-sg-t', block.title);
        name.id = 'cal-sg-t-' + todoSeq;
        var press = make('button', 'f-act cal-keep', WORDS.keep);
        press.type = 'button';
        press.id = 'cal-sg-b-' + todoSeq;
        press.setAttribute('aria-labelledby', press.id + ' ' + name.id);       // "Keep" + the block's own words, by reference
        press.addEventListener('click', function (event) {
          event.stopPropagation();
          keepPress(frameId, [block.ref], [press]);
        });
        buttons.push(press);
        item.append(name, make('span', 'cal-sg-w', block.time), press);
        line2.appendChild(item);
      });
      if (wanted.length > 1) {
        var both = make('button', 'f-act cal-keep cal-keep-all', WORDS.keepBoth);
        both.type = 'button';
        both.addEventListener('click', function (event) {
          event.stopPropagation();
          keepPress(frameId, wanted.map(function (block) { return block.ref; }), buttons.concat([both]));
        });
        line2.appendChild(both);
      }
      root.appendChild(line2);
    }
    return root;
  }

  function fitStrip(root) {                    // the NOW label has its own place: an hour label it would touch steps aside
    var label = root.querySelector('.cal-now-mark b');
    var space = root.getBoundingClientRect();
    Array.prototype.forEach.call(root.querySelectorAll('.cal-st-hours span'), function (hour) {
      hour.removeAttribute('data-clash');
    });
    if (!label) {
      return;
    }
    label.removeAttribute('data-left');
    var box = label.getBoundingClientRect();
    if (box.right > space.right) {             // too near the end of the day: the label goes to the line's left
      label.setAttribute('data-left', '');
      box = label.getBoundingClientRect();
    }
    Array.prototype.forEach.call(root.querySelectorAll('.cal-st-hours span'), function (hour) {
      var other = hour.getBoundingClientRect();
      if (other.right + 6 > box.left && other.left - 6 < box.right) {
        hour.setAttribute('data-clash', '');
      }
    });
  }

  KINDS.calendar = function (body, frame) {
    var data = frame.body;
    if (!onlyKeys(data, ['first', 'last', 'now_min', 'ticks', 'spans', 'now', 'rows', 'strip'])
        || !whole(data.first, 0, DAY_MINUTES) || !whole(data.last, data.first, DAY_MINUTES)
        || !whole(data.now_min, -1, DAY_MINUTES) || !words(data.now, CAPS.pill)
        || !list(data.ticks, CAPS.ticks) || !list(data.spans, CAPS.spans)
        || (data.strip !== undefined && !stripOk(data.strip))) {
      throw new TypeError('calendar');
    }
    var bar = data.last > data.first;
    var ticksOk = data.ticks.every(function (tick) {
      return onlyKeys(tick, ['at', 'text']) && whole(tick.at, data.first, data.last) && words(tick.text, CAPS.tick);
    });
    var spansOk = data.spans.every(function (span) {
      return onlyKeys(span, ['start', 'end', 'kind']) && whole(span.start, data.first, data.last)
        && whole(span.end, span.start, data.last) && SPAN_KINDS.indexOf(span.kind) >= 0;
    });
    if (!ticksOk || !spansOk || (data.now_min !== -1 && (!bar || data.now_min < data.first || data.now_min > data.last))
        || (!bar && (data.ticks.length || data.spans.length))) {
      throw new TypeError('calendar');
    }
    var rows = rowsOf(data, ['time', 'title', 'meta', 'state'], function (row) {
      return words(row.time, CAPS.meta) && words(row.title, CAPS.title) && words(row.meta, CAPS.meta)
        && CALENDAR_STATES.indexOf(row.state) >= 0;
    });
    if (data.strip) {
      body.appendChild(dayStrip(frame.id, data.strip, data.now));  // the Today strip takes the day bar's place
    }
    if (bar && !data.strip) {
      var length = data.last - data.first;
      var strip = make('div', 'cal-bar');
      strip.setAttribute('aria-hidden', 'true');
      data.spans.forEach(function (span) {
        var piece = make('i', 'cal-span ' + span.kind);
        place(piece, (span.start - data.first) / length, (span.end - span.start) / length);
        strip.appendChild(piece);
      });
      if (data.now_min >= 0) {
        var tick = make('i', 'cal-tick');
        place(tick, (data.now_min - data.first) / length, 0);
        strip.appendChild(tick);
      }
      var hours = make('div', 'cal-hours');
      hours.setAttribute('aria-hidden', 'true');
      data.ticks.forEach(function (mark) {
        var at = (mark.at - data.first) / length;
        var label = make('span', at <= 0 ? 'start' : at >= 1 ? 'end' : '', mark.text);
        place(label, at, 0);
        hours.appendChild(label);
      });
      body.append(strip, hours);
    }
    var table = make('div', 'cal-rows');
    var horizon = -1;                          // the now-line goes between the past and what comes next
    if (data.now && !data.strip) {             // (the Today strip has its own NOW mark: no second badge over the rows)
      horizon = rows.length;
      for (var index = 0; index < rows.length; index += 1) {
        if (rows[index].state !== 'past') {
          horizon = index;
          break;
        }
      }
    }
    rows.forEach(function (row, index) {
      if (index === horizon) {
        table.appendChild(nowLine(data.now));
      }
      if (!row.time && !row.title) {
        table.appendChild(more(row.meta));
        return;
      }
      var line = make('div', 'cal-row' + (row.state ? ' ' + row.state : ''));
      line.append(make('span', 'cal-time t-frame-time', row.time), make('span', 'cal-title', row.title),
                  make('span', 'cal-meta', row.meta));
      table.appendChild(line);
    });
    if (horizon === rows.length && horizon >= 0) {
      table.appendChild(nowLine(data.now));
    }
    if (table.firstChild) {
      body.appendChild(table);
    }
  };

  KINDS.mail_thread = function (body, frame) {
    var data = frame.body;
    if (!onlyKeys(data, ['sender', 'time', 'text']) || !words(data.sender, CAPS.title) || !words(data.time, CAPS.meta)
        || !words(data.text, CAPS.text)) {
      throw new TypeError('mail_thread');
    }
    if (data.sender || data.time) {
      var from = make('div', 'mt-from');
      if (data.sender) {
        from.appendChild(make('b', 'mt-sender', data.sender));
      }
      if (data.time) {
        from.appendChild(make('span', 'mt-time t-badge', data.time));
      }
      body.appendChild(from);
    }
    if (data.text) {
      body.appendChild(make('p', 'mt-text', data.text));     // clamped to 3 lines by its style, never in its words
    }
  };

  var followupRefs = new WeakMap();            // a follow-up row's node -> its ref (never in an attribute)

  function followupFocus(within) {             // where the keyboard is on a follow-up row inside this: its place, and the
    var rows = Array.prototype.slice.call(within.querySelectorAll('.ml-row.opens'));    // refs to look for after a redraw -
    var at = rows.indexOf(document.activeElement);                                     // its own, those after it, then before
    if (at < 0) {
      return null;
    }
    var refs = rows.map(function (row) { return followupRefs.get(row); });
    return {at: at, refs: refs.slice(at).concat(refs.slice(0, at).reverse())};
  }

  function refocusFollowup(within, held) {     // a rebuilt body: the same row takes the keyboard back, else the next one
    var rows = Array.prototype.slice.call(within.querySelectorAll('.ml-row.opens'));
    var found = null;
    held.refs.some(function (ref) {
      found = rows.find(function (row) { return followupRefs.get(row) === ref; }) || null;
      return !!found;
    });
    found = found || rows[Math.min(held.at, rows.length - 1)];
    if (!found) {
      return false;
    }
    found.focus({preventScroll: true});
    return document.activeElement === found;
  }

  function followupRow(line, frameId, ref) {   // a follow-up's row: a click, Enter, Space or the menu key asks the app for
    function ask(event) {                      // its menu; only the frame and the row's ref go back
      event.preventDefault();
      event.stopPropagation();
      if (event.isTrusted !== false) {         // only the owner's own click or key: a script's click is dropped
        post('followup', {id: frameId, ref: ref});
      }
    }
    followupRefs.set(line, ref);
    line.tabIndex = 0;
    line.setAttribute('role', 'button');
    line.addEventListener('click', ask);
    line.addEventListener('contextmenu', ask);
    line.addEventListener('keydown', function (event) {                // (the menu key raises "contextmenu" by itself)
      if (event.key === 'Enter' || event.key === ' ' || (event.key === 'F10' && event.shiftKey)) {
        ask(event);
      }
    });
    line.addEventListener('dblclick', function (event) { event.stopPropagation(); });    // never open big
  }

  KINDS.mail_list = function (body, frame) {
    var data = frame.body;
    if (!onlyKeys(data, ['rows'])) {
      throw new TypeError('mail_list');
    }
    var rows = rowsOf(data, ['sender', 'time', 'subject', 'meta', 'unread', 'ref'], function (row) {
      return words(row.sender, CAPS.title) && words(row.time, CAPS.meta) && words(row.subject, CAPS.title)
        && words(row.meta, CAPS.meta) && typeof row.unread === 'boolean'
        && (row.ref === undefined || (typeof row.ref === 'string' && FOLLOWUP_REF.test(row.ref)));
    }, ['ref']);
    rows.forEach(function (row) {
      if (!row.sender && !row.subject) {
        body.appendChild(more(row.meta));
        return;
      }
      var line = make('div', 'ml-row' + (row.unread ? ' unread' : '') + (row.ref ? ' opens' : ''));
      var dot = make('i', 'ml-dot');
      if (row.unread) {
        dot.setAttribute('role', 'img');
        dot.setAttribute('aria-label', WORDS.unread);
      }
      var side = make('span', 'ml-side t-badge');
      if (row.meta) {
        side.appendChild(make('span', 'ml-meta', row.meta));
      }
      if (row.meta && row.time) {
        side.appendChild(make('span', 'ml-dotsep', WORDS.dot));
      }
      if (row.time) {
        side.appendChild(make('span', 'ml-time', row.time));
      }
      line.append(dot, make('span', 'ml-sender', row.sender), side, make('span', 'ml-subject', row.subject));
      if (row.ref) {
        followupRow(line, frame.id, row.ref);
      }
      body.appendChild(line);
    });
  };

  // ---- Later and Schedule on the NEXT UP rows (the "Next up" plan, part 3a) ---------------------------------------------
  // A row with a "ref" has two buttons that show on hover and while the keyboard is inside the row. Each opens a small popover
  // (kept on the body, over the frames): Later - the choices the app sent; Schedule - the free times the app sent for that row;
  // both end with "Pick a time...": a day (the next 7, the app's own words) and a half hour from 7:00 to 23:00. A press posts the
  // frame, the row's ref and the choice, a slot's index or the picked time - never a word of the row, never a link. The app
  // answers with a frame (the row leaves, or shows its time) and a toast.

  function slotOk(slot) {
    return onlyKeys(slot, ['at', 'text']) && typeof slot.at === 'string' && MOMENT.test(slot.at)
      && words(slot.text, CAPS.meta) && slot.text !== '';
  }

  function rowLaterOk(row) {                   // the fields of a NEXT UP row: all need its ref, and an open row with words
    var any = row.slots !== undefined || row.back !== undefined || row.sched !== undefined || row.sched_wait !== undefined;
    if (row.ref === undefined) {
      return !any;
    }
    return todoKey(row.ref) && row.state === 'open' && row.text !== ''
      && (row.slots === undefined || (list(row.slots, 3) && row.slots.length > 0 && row.slots.every(slotOk)))
      && (row.back === undefined || row.back === true)
      && (row.sched === undefined || (words(row.sched, CAPS.meta) && row.sched !== ''))
      && (row.sched_wait === undefined || (row.sched_wait === true && row.sched !== undefined));
  }

  function laterOk(choices) {
    return list(choices, LATER_WORDS.length) && choices.every(function (choice) {
      return onlyKeys(choice, ['word', 'text']) && LATER_WORDS.indexOf(choice.word) >= 0
        && words(choice.text, CAPS.meta) && choice.text !== '';
    }) && new Set(choices.map(function (choice) { return choice.word; })).size === choices.length;
  }

  function pickOk(pick) {
    return onlyKeys(pick, ['days', 'h24']) && typeof pick.h24 === 'boolean' && list(pick.days, 7) && pick.days.length > 0
      && pick.days.every(function (day) {
        return onlyKeys(day, ['day', 'text', 'from']) && typeof day.day === 'string' && PICK_DAY.test(day.day)
          && words(day.text, 16) && day.text !== '' && typeof day.from === 'string' && PICK_CLOCK.test(day.from)
          && clockMinutes(day.from) >= PICK_FIRST && clockMinutes(day.from) <= PICK_LAST;
      });
  }

  function clockMinutes(text) {                // "07:30" -> 450
    return parseInt(text.slice(0, 2), 10) * 60 + parseInt(text.slice(3), 10);
  }

  function clockText(minutes, h24) {           // 450 -> "7:30 AM" ("07:30" with the 24-hour clock)
    var h = Math.floor(minutes / 60), m = minutes % 60;
    if (h24) {
      return (h < 10 ? '0' : '') + h + ':' + (m < 10 ? '0' : '') + m;
    }
    return (h % 12 || 12) + ':' + (m < 10 ? '0' : '') + m + (h < 12 ? ' AM' : ' PM');
  }

  var tdPop = null;                            // the open popover: {el, trigger, row, close}

  function closeTdPop(refocus) {
    var pop = tdPop;
    if (!pop) {
      return false;
    }
    tdPop = null;
    pop.row.classList.remove('tools-open');
    if (pop.el.parentNode) {
      pop.el.parentNode.removeChild(pop.el);
    }
    if (refocus && pop.trigger && pop.trigger.isConnected && typeof pop.trigger.focus === 'function') {
      pop.trigger.focus({preventScroll: true});
    }
    return true;
  }

  function placePop(pop, trigger) {            // under the button (above it when there is no room), inside the view
    var box = trigger.getBoundingClientRect();
    var width = pop.offsetWidth, height = pop.offsetHeight;
    var left = Math.max(8, Math.min(box.right - width, window.innerWidth - width - 8));
    var top = box.bottom + 6;
    if (top + height > window.innerHeight - 8) {
      top = Math.max(8, box.top - height - 6);
    }
    pop.style.left = Math.round(left) + 'px';
    pop.style.top = Math.round(top) + 'px';
  }

  function popItems(el) {
    return Array.prototype.filter.call(el.querySelectorAll('button'), function (item) { return !item.disabled; });
  }

  function popKey(event) {                     // the arrows walk the buttons (Tab does too); Esc is the page's own (onKey)
    var key = event.key;
    var forward = key === 'ArrowDown' || key === 'ArrowRight', backward = key === 'ArrowUp' || key === 'ArrowLeft';
    if (!forward && !backward && key !== 'Home' && key !== 'End') {
      return;
    }
    var items = popItems(tdPop.el);
    var at = items.indexOf(document.activeElement);
    var next = key === 'Home' ? 0 : key === 'End' ? items.length - 1
      : (at < 0 ? 0 : (at + (forward ? 1 : -1) + items.length) % items.length);
    if (items[next]) {
      items[next].focus({preventScroll: true});
    }
    event.preventDefault();
    event.stopPropagation();
  }

  function popHead(pop, words_) {
    pop.appendChild(make('h4', 'td-pop-h', words_));
  }

  function postChoice(kind, payload) {         // the two requests the popovers make, each by its own word
    if (kind === 'later') {
      post('later', payload);
    } else {
      post('schedule', payload);
    }
  }

  function showPick(pop, frameId, row, data, kind) {       // the picker: a day, a half hour, Set
    pop.textContent = '';
    popHead(pop, WORDS.pickTitle);
    var days = data.pick ? data.pick.days : [];
    var h24 = !!(data.pick && data.pick.h24);
    var chosen = {day: days.length ? days[0] : null, time: ''};
    var dayBox = make('div', 'td-days');
    dayBox.setAttribute('role', 'group');
    dayBox.setAttribute('aria-label', WORDS.daysWord);
    var timeBox = make('div', 'td-times');
    timeBox.setAttribute('role', 'group');
    timeBox.setAttribute('aria-label', WORDS.timesWord);
    var set = button('f-act td-set', '', function () {
      if (!chosen.day || !chosen.time) {
        return;
      }
      var payload = {id: frameId, ref: row.ref, at: chosen.day.day + 'T' + chosen.time};
      closeTdPop(false);
      postChoice(kind, payload);
    });
    set.textContent = WORDS.set;
    set.disabled = true;
    function fillTimes() {
      timeBox.textContent = '';
      chosen.time = '';
      set.disabled = true;
      if (!chosen.day) {
        return;
      }
      for (var at = Math.max(PICK_FIRST, clockMinutes(chosen.day.from)); at <= PICK_LAST; at += PICK_STEP) {
        (function (minutes) {
          var stamp = (minutes < 600 ? '0' : '') + Math.floor(minutes / 60) + ':' + (minutes % 60 ? '30' : '00');
          var item = button('f-act td-time', '', function () {
            Array.prototype.forEach.call(timeBox.children, function (other) { other.setAttribute('aria-pressed', 'false'); });
            item.setAttribute('aria-pressed', 'true');
            chosen.time = stamp;
            set.disabled = false;
          });
          item.textContent = clockText(minutes, h24);
          item.setAttribute('aria-pressed', 'false');
          timeBox.appendChild(item);
        })(at);
      }
    }
    days.forEach(function (day) {
      var chip = button('f-act td-day', '', function () {
        Array.prototype.forEach.call(dayBox.children, function (other) { other.setAttribute('aria-pressed', 'false'); });
        chip.setAttribute('aria-pressed', 'true');
        chosen.day = day;
        fillTimes();
      });
      chip.textContent = day.text;
      chip.setAttribute('aria-pressed', String(day === chosen.day));
      dayBox.appendChild(chip);
    });
    var back = button('f-act td-back-btn', '', function () { showList(pop, frameId, row, data, kind, true); });
    back.textContent = WORDS.backBack;
    var foot = make('div', 'td-pop-foot');
    foot.append(back, set);
    pop.append(dayBox, timeBox, foot);
    fillTimes();
    var first = dayBox.firstChild;
    if (first) {
      first.focus({preventScroll: true});
    }
    placePop(pop, tdPop ? tdPop.trigger : pop);
  }

  function showList(pop, frameId, row, data, kind, focus) {   // the choices (Later) or the free times (Schedule), then "Pick a time"
    pop.textContent = '';
    var later = kind === 'later';
    popHead(pop, later ? WORDS.laterWhen : WORDS.scheduleWhen);
    var items = later ? (data.later || []).map(function (choice) {
      return {text: choice.text, tag: '', press: function () { return {when: choice.word}; }};
    }) : (row.slots || []).map(function (slot, index) {
      return {text: slot.text, tag: WORDS.free, press: function () { return {slot: index}; }};
    });
    items.forEach(function (item) {
      var node = button('f-act td-slot', '', function () {
        var payload = item.press();
        payload.id = frameId;
        payload.ref = row.ref;
        closeTdPop(false);
        postChoice(kind, payload);
      });
      node.appendChild(make('span', '', item.text));
      if (item.tag) {
        node.appendChild(make('small', 'td-slot-tag', item.tag));
      }
      pop.appendChild(node);
    });
    if (!later && items.length === 0) {
      pop.appendChild(make('p', 'td-pop-note', WORDS.noFree));
    }
    if (data.pick) {
      var pick = button('f-act td-slot td-pick', '', function () { showPick(pop, frameId, row, data, kind); });
      pick.appendChild(make('span', '', WORDS.pickTime));
      pop.appendChild(pick);
    }
    pop.appendChild(make('p', 'td-pop-note', later ? WORDS.laterNote : WORDS.calNote));
    if (focus !== false) {
      var firstItem = popItems(pop)[0];
      if (firstItem) {
        firstItem.focus({preventScroll: true});
      }
    }
    placePop(pop, tdPop ? tdPop.trigger : pop);
  }

  function openTdPop(kind, trigger, frameId, row, data, line) {
    var same = tdPop && tdPop.trigger === trigger;
    closeTdPop(false);
    if (same) {
      return;                                  // the button again: the popover goes
    }
    var pop = make('div', 'td-pop');
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', kind === 'later' ? WORDS.laterWhen : WORDS.scheduleWhen);
    pop.addEventListener('keydown', popKey);
    pop.addEventListener('mousedown', function (event) { event.stopPropagation(); });
    tdPop = {el: pop, trigger: trigger, row: line};
    line.classList.add('tools-open');
    document.body.appendChild(pop);
    showList(pop, frameId, row, data, kind);
  }

  function laterTools(frameId, row, data, title) {   // the two buttons of an open NEXT UP row (hover and focus within show them)
    todoSeq += 1;
    var tools = make('span', 'td-tools');
    title.id = title.id || 'td-tt-' + todoSeq;
    var line = null;
    [['later', WORDS.later], ['schedule', WORDS.schedule]].forEach(function (kind) {
      if (kind[0] === 'schedule' && row.sched) {
        return;                                // the block is on its way or made: no second one from here
      }
      var node = button('f-act td-tool', '', function () {
        openTdPop(kind[0], node, frameId, row, data, node.closest('.td-row') || tools);
      });
      node.textContent = kind[1];
      node.id = 'td-b-' + kind[0] + '-' + todoSeq;
      node.setAttribute('aria-labelledby', node.id + ' ' + title.id);      // "Later" + the row's own words, by reference
      node.setAttribute('aria-haspopup', 'dialog');
      tools.appendChild(node);
    });
    return tools;
  }

  document.addEventListener('mousedown', function (event) {    // a press outside the popover puts it away
    if (tdPop && !tdPop.el.contains(event.target) && !(event.target.closest && event.target.closest('.td-tool'))) {
      closeTdPop(false);
    }
  }, true);

  // The app's one line about a Later or Schedule press: a small bar over the frames, with Undo when the app gave a token.
  var tdToast = null;

  function showToast(text, undo) {
    if (tdToast) {
      clearTimeout(tdToast.timer);
      if (tdToast.el.parentNode) {
        tdToast.el.parentNode.removeChild(tdToast.el);
      }
    }
    var el = make('div', 'td-toast');
    el.setAttribute('role', 'status');
    el.appendChild(make('span', 'td-toast-text', text));
    var hide = function () {
      if (tdToast && tdToast.el === el) {
        clearTimeout(tdToast.timer);
        tdToast = null;
      }
      if (el.parentNode) {
        el.parentNode.removeChild(el);
      }
    };
    if (undo) {
      var press = button('f-act td-toast-undo', '', function () {
        hide();
        post('next_undo', {token: undo});
      });
      press.textContent = WORDS.undo;
      el.appendChild(press);
    }
    document.body.appendChild(el);
    tdToast = {el: el, timer: setTimeout(hide, TOAST_MS)};
  }

  KINDS.todos = function (body, frame, big) {     // ``big``: open big - the "rest" of the list is drawn in place of "+N MORE"
    var data = frame.body;
    var rest = data.rest;                       // (checked below with the rows' own checks; the body's other keys are checked here)
    if (rest !== undefined) {
      data = Object.assign({}, data);
      delete data.rest;
    }
    if (!onlyKeys(data, ['rows', 'note', 'later', 'pick'])
        || (data.note !== undefined && data.note !== '' && TODO_NOTES.indexOf(data.note) < 0)
        || (data.later !== undefined && !laterOk(data.later)) || (data.pick !== undefined && !pickOk(data.pick))) {
      throw new TypeError('todos');
    }
    var rowKeys = ['text', 'meta', 'state', 'key', 'unsaved', 'summary', 'go', 'host', 'acts', 'act_token',
                             'ref', 'slots', 'back', 'sched', 'sched_wait'];
    var rowOptional = ['key', 'unsaved', 'summary', 'go', 'host', 'acts', 'act_token', 'ref', 'slots', 'back', 'sched', 'sched_wait'];
    var rowOk = function (row) {
      return words(row.text, CAPS.title) && words(row.meta, CAPS.meta) && TODO_STATES.indexOf(row.state) >= 0
        && (row.summary === undefined          // one line under the words: only a row with words has one
            || (words(row.summary, SUMMARY_CAP) && row.summary !== '' && row.text !== ''))
        && (row.go === undefined               // a Go token (the app holds the link): a row with words, not done
            || (typeof row.go === 'string' && GO_TOKEN.test(row.go) && row.text !== '' && row.state !== 'done'))
        && (row.host === undefined             // the host that Go opens: only on a row with a Go
            || (words(row.host, BRIEFING.host) && row.host !== '' && typeof row.go === 'string'))
        && ((row.acts === undefined && row.act_token === undefined)    // a briefing item's buttons: a row with words, not done
            || (briefingActs(row.acts, BRIEFING_ROW_ACTS, BRIEFING.acts) && row.acts.length > 0 && row.text !== ''
                && row.state !== 'done' && typeof row.act_token === 'string' && BRIEFING_TOKEN.test(row.act_token)))
        && (row.key === undefined || row.key === ''       // a key: a row with words that is not WAITS (a box to press)
            || (todoKey(row.key) && row.text !== '' && row.state !== 'waits'))
        && (row.unsaved === undefined      // true only on a done row with a box: its change is kept here, not in Notion yet
            || (row.unsaved === true && row.state === 'done' && typeof row.key === 'string' && row.key !== ''))
        && rowLaterOk(row);
    };
    var rows = rowsOf(data, rowKeys, rowOk, rowOptional);
    if (rest !== undefined) {                   // the rows past the board's own (only open big draws them): the same rows, a "+N MORE" last at most
      if (!list(rest, TODO_REST_CAP) || rest.length === 0 || !rest.every(function (row, at) {
        return onlyKeys(row, rowKeys) && rowKeys.every(function (key) { return key in row || rowOptional.indexOf(key) >= 0; })
          && rowOk(row) && (row.text !== '' || at === rest.length - 1);
      })) {
        throw new TypeError('rest');
      }
      if (big) {
        var last = rows.length ? rows[rows.length - 1] : null;
        rows = (last && last.text === '' ? rows.slice(0, -1) : rows).concat(rest);
      }
    }
    var standing = false;                      // a row shows the owner's tick, not the app's state
    var anyGo = rows.some(function (row) { return row.go !== undefined && row.text !== ''; });   // (the rows share a Go column)
    rows.forEach(function (row, index) {
      if (!row.text) {
        body.appendChild(more(row.meta));
        return;
      }
      var key = row.key || '';
      var state = row.state;
      var mine = key ? ticks.get(frame.id + '|' + key) : undefined;
      var order = index;
      if (mine && (state === 'done') !== mine.done && performance.now() - mine.at <= TICK.hold) {
        state = mine.done ? 'done' : 'open';      // the owner's tick stands until the app's frame says the same
        order = !mine.done && mine.home !== undefined ? mine.home : index;     // (an un-tick: back where it was)
        standing = true;
      }
      var unsaved = row.unsaved === true && state === 'done';
      var line = make('div', 'td-row ' + state + (unsaved ? ' unsaved' : ''));
      var box = make(key ? 'button' : 'i', 'td-box');
      var text = make('span', 'td-text');
      var title = make('span', '', row.text);
      text.appendChild(title);                      // inside, so the line through the words runs across wrapped lines
      if (row.back && state === 'open') {
        text.appendChild(make('em', 'td-back t-badge', WORDS.backFromLater));   // it came back from Later: first in its bucket
      }
      if (row.summary) {
        text.appendChild(make('div', 'td-sum', row.summary));   // one line under the words, clipped (never wrapped)
      }
      var shown = row.sched || row.meta;               // a block already on the calendar takes the due words' place
      var side = make('span', 'td-meta t-badge' + (row.sched ? (row.sched_wait ? ' sched wait' : ' sched') : ''),
                      state === 'waits' ? WORDS.waits : state === 'done' ? (unsaved ? WORDS.notSaved : WORDS.done) : shown);
      var info = {frame: frame.id, key: key, order: order, meta: shown, done: state === 'done', box: box,
                  metaEl: side, word: null, timer: 0, unsaved: unsaved};
      if (state === 'waits') {
        box.appendChild(glyph('diamond', 'td-mark', true));
      } else if (key || state === 'done') {
        box.appendChild(tickMark());
      }
      if (row.acts && index < CAPS.rows && (state === 'open' || state === 'waits')) {    // (a press names its row's place: the first CAPS.rows only)
        if (!key && state === 'open' && row.acts.indexOf('done') >= 0) {
          line.classList.add('nobox');              // its Done button is its one way to mark it done: no empty box beside it
        }
        var acts = make('div', 'td-acts');          // a briefing item's own buttons (the briefing frame's words and request)
        row.acts.forEach(function (act) {
          acts.appendChild(briefingButton(frame.id, index, row.act_token, act));
        });
        text.appendChild(acts);
      }
      line.append(box, text, side);
      if (row.ref && state === 'open') {
        line.appendChild(laterTools(frame.id, row, data, title));      // Later and Schedule: on hover and keyboard focus
      }
      if (anyGo) {
        // The Go: a row with a token has the button, the others a gap of its width (see goButton).
        line.classList.add('has-go');
        if (row.go && state !== 'done') {
          var go = goButton(frame.id, row.go);
          go.textContent = WORDS.go;
          var cell = make('span', 'td-go-cell');      // the Go, and under it the host it opens when that is not Jarvis's own site
          cell.appendChild(go);
          if (row.host) {
            cell.appendChild(make('span', 'td-host t-badge', row.host));
          }
          line.appendChild(cell);
        } else {
          line.appendChild(make('i', 'td-go-gap'));
        }
      }
      if (key) {
        // A real checkbox, named by reference (the page's "Mark done" + the row's words): no attribute holds a word of the
        // data. The press asks the app (post "todo") and plays the tick at once; the app's frame follows.
        todoSeq += 1;
        info.word = make('span', '', state === 'done' ? WORDS.untick : WORDS.tick);
        info.word.hidden = true;
        info.word.id = 'td-w-' + todoSeq;
        title.id = title.id || 'td-t-' + todoSeq;
        box.type = 'button';
        box.setAttribute('role', 'checkbox');
        box.setAttribute('aria-checked', String(state === 'done'));
        box.setAttribute('aria-labelledby', info.word.id + ' ' + title.id);
        box.addEventListener('click', function (event) {
          event.stopPropagation();
          tickRow(line);
        });
        line.appendChild(info.word);
      }
      tickRows.set(line, info);
      body.appendChild(line);
    });
    if (standing) {
      placeIn(body, todoOrder(body));         // a tick the app's frame does not have yet is where the owner's tick put it
    }
    if (data.note) {
      body.appendChild(make('p', 'td-note', TODO_NOTE_WORDS[data.note]));
    }
  };

  // ---- the to-do tick (PLAN-todo part 1; the mock's timings) ---------------------------------------------------------

  function tickMark() {                        // the check, drawn by its stroke offset (board.css .g-check)
    var mark = glyph('check', 'td-mark');
    mark.firstChild.setAttribute('pathLength', '1');
    return mark;
  }

  function todoRows(frameId, key) {            // every copy of a row (the frame's and the open big frame's)
    return Array.prototype.filter.call(document.querySelectorAll('.td-row'), function (line) {
      var info = tickRows.get(line);
      return !!info && info.frame === frameId && info.key === key;
    });
  }

  function tickRow(line) {                     // the owner pressed a box: the state changes now, the app is told, the row settles
    var info = tickRows.get(line);
    if (!info || !info.key) {
      return;
    }
    var done = !info.done;
    var id = info.frame + '|' + info.key;
    var before = ticks.get(id);
    var home = before && before.home !== undefined ? before.home : (info.done ? undefined : info.order);   // its first place
    var at = performance.now();
    ticks.set(id, {done: done, at: at, home: home});
    post('todo', {id: info.frame, key: info.key, done: done});
    setTimeout(function () {                   // the app never took it (no frame said the same): the row is the app's again
      var entry = ticks.get(id);
      if (entry && entry.at === at) {
        ticks.delete(id);
        showTodos(frames.get(info.frame));
      }
    }, TICK.hold + TICK.grace);
    var beat = (done ? TICK.beat : TICK.undo) * (K > 0 ? K : 1);       // (motion off: the same beat, then it just moves)
    var rec = frames.get(info.frame);
    if (rec) {                                 // the app's frames wait while it plays: a rebuild never cuts or restarts it
      rec.tickUntil = Math.max(rec.tickUntil || 0, performance.now() + beat + TICK.slide * K + TICK.grace);
    }
    todoRows(info.frame, info.key).forEach(function (el) {
      tickTo(el, done, beat, done ? undefined : home);
    });
  }

  function goButton(frameId, token) {          // a row's Go: it names the token only - the app holds the link and opens it in
    return button('f-act td-go', '', function () {   // the owner's browser; nothing of the row comes back
      post('go_item', {id: frameId, token: token});
    });
  }

  function boxFocus(within) {                  // the key of the to-do box that has the keyboard inside this, if one has it
    var active = document.activeElement;
    if (!active || !active.classList || !active.classList.contains('td-box') || !within.contains(active)) {
      return '';
    }
    var info = tickRows.get(active.parentNode);
    return info && info.key ? info.key : '';
  }

  function refocusBox(within, key) {           // a rebuilt body: the box with the same key takes the keyboard back
    var line = Array.prototype.find.call(within.querySelectorAll('.td-row'), function (row) {
      var info = tickRows.get(row);
      return !!info && info.key === key;
    });
    if (!line || !line.firstChild || typeof line.firstChild.focus !== 'function') {
      return false;
    }
    line.firstChild.focus({preventScroll: true});
    return document.activeElement === line.firstChild;
  }

  function showTodos(rec) {                    // a to-do frame as the app last sent it (the owner's ticks it still holds apply)
    if (!rec || !current(rec) || rec.kind !== 'todos') {
      return;
    }
    var latest = rec.todoHold || rec.data;
    if (!latest || latest.kind !== 'todos' || latest.status !== 'ok') {
      return;
    }
    if (rec.todoTimer) {
      clearTimeout(rec.todoTimer);
      rec.todoTimer = 0;
    }
    rec.todoHold = null;
    if (!(rec.tickUntil > performance.now())) {
      HANDLERS.frame(latest);
    } else {
      rec.todoHold = latest;                   // (a tick still plays: it waits for it, as any frame of the app does)
      rec.todoTimer = setTimeout(function () {
        rec.todoTimer = 0;
        var held = rec.todoHold;
        rec.todoHold = null;
        if (held && current(rec)) {
          HANDLERS.frame(held);
        }
      }, Math.max(0, rec.tickUntil - performance.now()) + 20);
    }
  }

  function tickTo(el, done, beat, home) {
    var info = tickRows.get(el);
    if (!info) {
      return;
    }
    info.done = done;
    if (home !== undefined) {
      info.order = home;                       // an un-tick: back to where it was
    }
    el.classList.toggle('done', done);
    el.classList.toggle('open', !done);
    info.box.setAttribute('aria-checked', String(done));
    info.word.textContent = done ? WORDS.untick : WORDS.tick;
    if (!done) {
      info.unsaved = false;                    // (a row put back is not "not saved": the app says again when it is)
    }
    el.classList.toggle('unsaved', done && info.unsaved);
    info.metaEl.textContent = done ? (info.unsaved ? WORDS.notSaved : WORDS.done) : info.meta;
    clearTimeout(info.timer);
    info.timer = setTimeout(function () {
      info.timer = 0;
      settleTodos(el.parentNode);
    }, beat);
  }

  function todoOrder(parent) {                 // the body's nodes in order: open rows by their order, done rows last, then the rest
    var rows = Array.prototype.filter.call(parent.children, function (child) { return tickRows.has(child); });
    var others = Array.prototype.filter.call(parent.children, function (child) { return !tickRows.has(child); });
    return rows.sort(function (a, b) {
      var left = tickRows.get(a), right = tickRows.get(b);
      return (left.done ? 1 : 0) - (right.done ? 1 : 0) || left.order - right.order;
    }).concat(others);
  }

  function settleTodos(parent) {               // each row slides to its place
    if (!parent) {
      return;
    }
    var rows = Array.prototype.filter.call(parent.children, function (child) { return tickRows.has(child); });
    var first = new Map(rows.map(function (el) { return [el, el.getBoundingClientRect().top]; }));
    placeIn(parent, todoOrder(parent));
    slideRows(rows, first);
  }

  function slideRows(rows, first) {            // FLIP: each row that moved glides from where it was (none: motion off)
    if (!(K > 0)) {
      return;
    }
    rows.forEach(function (el) {
      var from = first.get(el);
      var dy = from === undefined ? 0 : from - el.getBoundingClientRect().top;
      if (!dy || typeof el.animate !== 'function') {
        return;
      }
      el.classList.add('sliding');
      after(el.animate([{transform: 'translateY(' + dy + 'px)'}, {transform: 'none'}],
                       {duration: TICK.slide * K, easing: 'cubic-bezier(.22, 1, .36, 1)'}),
            function () { el.classList.remove('sliding'); });
    });
  }

  function todoTops(body) {                    // key -> top, of a to-do body about to be replaced
    var tops = new Map();
    Array.prototype.forEach.call(body.querySelectorAll('.td-row'), function (line) {
      var info = tickRows.get(line);
      if (info && info.key) {
        tops.set(info.key, line.getBoundingClientRect().top);
      }
    });
    return tops;
  }

  function slideTodos(body, tops) {            // the new body's rows glide from where the same keys were
    var first = new Map();
    var rows = Array.prototype.slice.call(body.querySelectorAll('.td-row'));
    rows.forEach(function (line) {
      var info = tickRows.get(line);
      if (info && info.key && tops.has(info.key)) {
        first.set(line, tops.get(info.key));
      }
    });
    slideRows(rows, first);
  }

  function holdTodos(rec, message) {           // a to-do frame comes while the owner's tick plays: it waits (the newest one)
    if (message.kind !== 'todos' || rec.kind !== 'todos' || message.status !== 'ok'
        || !(rec.tickUntil > performance.now())) {
      return false;
    }
    makeBody(message);                         // data the kind can't show throws now (refused), not later
    rec.todoHold = message;
    if (!rec.todoTimer) {
      rec.todoTimer = setTimeout(function () {
        rec.todoTimer = 0;
        var held = rec.todoHold;
        rec.todoHold = null;
        if (held && current(rec)) {
          HANDLERS.frame(held);                // (held again while another tick still plays)
        }
      }, Math.max(0, rec.tickUntil - performance.now()) + 20);
    }
    return true;
  }

  function ownTicks(before, message) {         // what changed in a to-do frame is only the owner's own ticks (no CHANGED light)
    if (message.kind !== 'todos' || message.status !== 'ok' || !before || before.kind !== 'todos'
        || before.status !== 'ok' || before.title !== message.title || before.meta !== message.meta) {
      return false;
    }
    var rows = message.body.rows, was = before.body.rows;
    if (rows.length !== was.length) {
      return false;
    }
    var old = new Map();
    var loose = Object.create(null);           // the rows without a key, as words
    was.forEach(function (row) {
      if (row.key) {
        old.set(row.key, row);
      } else {
        loose[JSON.stringify(row)] = (loose[JSON.stringify(row)] || 0) + 1;
      }
    });
    return rows.every(function (row) {
      if (!row.key) {
        var text = JSON.stringify(row);
        return loose[text] > 0 && (loose[text] -= 1) >= 0;
      }
      var other = old.get(row.key);
      return !!other && other.text === row.text && other.meta === row.meta
        && (other.state === row.state || ticks.has(message.id + '|' + row.key));
    });
  }

  function settleTicks(message) {              // the app's frame is in: a tick it says the same of (or never took) is the app's now
    if (message.kind !== 'todos' || message.status !== 'ok') {
      return;
    }
    var states = new Map();
    message.body.rows.forEach(function (row) {
      if (row.key) {
        states.set(row.key, row.state);
      }
    });
    var now = performance.now();
    ticks.forEach(function (entry, id) {
      var at = id.indexOf('|');
      if (id.slice(0, at) !== message.id) {
        return;
      }
      var state = states.get(id.slice(at + 1));
      if ((state !== undefined && (state === 'done') === entry.done) || now - entry.at > TICK.hold) {
        ticks.delete(id);
      }
    });
  }

  // A capture (build plan item 3): what was found, a row each - WAITS (amber diamond: it waits on Approvals), ON YOUR
  // CALENDAR (a check), DECIDED, PAST or CAN'T ADD - its day and time, and a second line (a series' repeat, a can't-add
  // reason); the note last. Every word as text; the frame's amber chip opens Approvals and approves nothing.
  KINDS.capture = function (body, frame) {
    var data = frame.body;
    if (!onlyKeys(data, ['rows', 'note']) || !('rows' in data) || !('note' in data) || !words(data.note, CAPS.status_text)) {
      throw new TypeError('capture');
    }
    var rows = rowsOf(data, ['text', 'meta', 'state', 'detail'], function (row) {
      return words(row.text, CAPS.title) && words(row.meta, CAPS.meta) && words(row.detail, CAPS.status_text)
        && CAPTURE_STATES.indexOf(row.state) >= 0 && (row.text || !row.detail);
    });
    rows.forEach(function (row) {
      if (!row.text) {
        body.appendChild(more(row.meta));
        return;
      }
      var line = make('div', 'cp-row ' + row.state);
      var box = make('i', 'cp-box');
      if (row.state === 'waits') {
        box.appendChild(glyph('diamond', 'cp-mark', true));
      } else if (row.state === 'on_calendar') {
        box.appendChild(glyph('check', 'cp-mark'));
      }
      var main = make('span', 'cp-main');
      main.appendChild(make('span', 'cp-text', row.text));
      if (row.meta) {
        main.appendChild(make('span', 'cp-when t-badge', row.meta));
      }
      if (row.detail) {
        main.appendChild(make('span', 'cp-detail', row.detail));
      }
      line.append(box, main, make('span', 'cp-state t-badge', CAPTURE_WORDS[row.state]));
      body.appendChild(line);
    });
    if (data.note) {
      body.appendChild(make('p', 'cp-note', data.note));
    }
  };

  KINDS.picture = function (body, frame) {
    var data = frame.body;
    if (!onlyKeys(data, ['caption']) || !words(data.caption, CAPS.title)) {
      throw new TypeError('picture');
    }
    var caption = make('p', 'pic-cap');
    caption.append(make('span', 'pic-host', data.caption), make('span', 'pic-only t-badge', WORDS.pictureOnly));
    body.append(make('div', 'pic-slot'), caption);   // its JPEG comes in its own picture message, into the slot
  };

  // ---- the weekly review (weekly review part 3; the approved mock, work/weekly-review/mock-weekly-review.html) -----------------
  // One frame, "WEEK IN REVIEW": a strip of the four numbers (time booked with its split by kind, done, slipped, next week - a number the
  // app could not read says why in a note instead), then two columns - SLIPPED (a row each: the words, "Was Fri", and on hover or focus
  // Carry to Mon and Schedule, always Go; the NEXT UP rows' classes, popover and toast) and NEXT WEEK (free hours, the suggested blocks,
  // Keep N blocks and Open next week). A press posts "review" with a key and a ref the app sent, Schedule posts "schedule" with a slot
  // the app offered or a picker time, Go posts "go_item": the page never has a link, a time to book or a word of a row but the words it
  // is sent. Nothing here ticks a to-do: the rows have no box.
  var REVIEW = {stats: ['time', 'done', 'slipped', 'next'], bars: 4, lines: 4, rows: 6, blocks: 5, note: 80, figure: 8, unit: 12};
  var REVIEW_WORDS = {time: 'Time booked', done: 'Done', slipped: 'Slipped', next: 'Next week', stillOpen: ' still open',
                      carry: 'Carry to Mon', carryAll: 'Carry all to Mon', keep: 'Keep ', keepBlocks: ' blocks', keepOne: ' block',
                      kept: 'Kept', openWeek: 'Open next week ↗', later: 'Later', noBlocks: 'No blocks to suggest.',
                      nothingSlipped: 'Nothing slipped.', more: ' more',
                      carryNote: 'Carry puts a to-do back on your list for Monday at 9 AM, first in its group. Notion is not changed.'};
  var REVIEW_ROW_KEYS = ['text', 'meta', 'state', 'ref', 'summary', 'go', 'host', 'slots', 'sched', 'sched_wait', 'later', 'career'];

  function reviewLinesOk(lines, cap) {
    return list(lines, cap) && lines.every(function (line) {
      return onlyKeys(line, ['n', 'text']) && 'n' in line && 'text' in line && words(line.n, REVIEW.figure) && words(line.text, CAPS.meta)
        && line.text !== '';
    });
  }

  function reviewStatOk(stat) {
    var keys = ['key', 'figure', 'unit', 'note', 'bars', 'lines'];
    return onlyKeys(stat, keys) && keys.every(function (key) { return key in stat; }) && REVIEW.stats.indexOf(stat.key) >= 0
      && words(stat.figure, REVIEW.figure) && words(stat.unit, REVIEW.unit) && words(stat.note, REVIEW.note)
      && list(stat.bars, REVIEW.bars) && stat.bars.every(function (bar) {
        return onlyKeys(bar, ['name', 'text', 'pct']) && words(bar.name, CAPS.meta) && bar.name !== '' && words(bar.text, REVIEW.unit)
          && whole(bar.pct, 0, 100);
      }) && reviewLinesOk(stat.lines, REVIEW.lines)
      && (stat.figure !== '' || (stat.bars.length === 0 && stat.lines.length === 0 && stat.note !== ''));
  }

  function reviewRowOk(row) {
    return onlyKeys(row, REVIEW_ROW_KEYS) && ['text', 'meta', 'state', 'ref'].every(function (key) { return key in row; })
      && words(row.text, CAPS.title) && row.text !== '' && words(row.meta, CAPS.meta) && row.state === 'open' && todoKey(row.ref)
      && (row.summary === undefined || (words(row.summary, SUMMARY_CAP) && row.summary !== ''))
      && (row.go === undefined || (typeof row.go === 'string' && GO_TOKEN.test(row.go)))
      && (row.host === undefined || (words(row.host, BRIEFING.host) && row.host !== '' && row.go !== undefined))
      && (row.slots === undefined || (list(row.slots, 3) && row.slots.length > 0 && row.slots.every(slotOk)))
      && (row.sched === undefined || (words(row.sched, CAPS.meta) && row.sched !== ''))
      && (row.sched_wait === undefined || (row.sched_wait === true && row.sched !== undefined))
      && (row.later === undefined || (words(row.later, CAPS.meta) && row.later !== '' && row.slots === undefined && row.sched === undefined))
      && (row.career === undefined || row.career === true);
  }

  function reviewOk(data) {
    if (!onlyKeys(data, ['stats', 'slipped', 'next']) || !('stats' in data) || !('slipped' in data) || !('next' in data)) {
      return false;
    }
    var slipped = data.slipped, ahead = data.next;
    if (!list(data.stats, 4) || data.stats.length !== 4 || !data.stats.every(reviewStatOk)
        || !data.stats.every(function (stat, at) { return stat.key === REVIEW.stats[at]; })
        || !onlyKeys(slipped, ['rows', 'more', 'note', 'pick']) || !('rows' in slipped) || !('more' in slipped) || !('note' in slipped)
        || !list(slipped.rows, REVIEW.rows) || !slipped.rows.every(reviewRowOk) || !whole(slipped.more, 0, 999)
        || new Set(slipped.rows.map(function (row) { return row.ref; })).size !== slipped.rows.length
        || !words(slipped.note, REVIEW.note) || (slipped.pick !== undefined && !pickOk(slipped.pick))
        || !onlyKeys(ahead, ['note', 'lines', 'blocks']) || !('note' in ahead) || !('lines' in ahead) || !('blocks' in ahead)
        || !words(ahead.note, REVIEW.note) || !reviewLinesOk(ahead.lines, REVIEW.lines) || !list(ahead.blocks, REVIEW.blocks)) {
      return false;
    }
    return ahead.blocks.every(function (block) {
      return onlyKeys(block, ['ref', 'text', 'when', 'state']) && todoKey(block.ref) && words(block.text, CAPS.title) && block.text !== ''
        && words(block.when, CAPS.meta) && ['suggest', 'kept', 'waits'].indexOf(block.state) >= 0;
    }) && new Set(ahead.blocks.map(function (block) { return block.ref; })).size === ahead.blocks.length;
  }

  function reviewStat(stat) {
    var box = make('div', 'rv-stat rv-' + stat.key);
    box.appendChild(make('div', 'rv-label t-badge', REVIEW_WORDS[stat.key]));
    var fig = make('div', 'rv-fig' + (stat.figure === '' ? ' none' : ''));
    if (stat.figure !== '') {
      fig.appendChild(make('span', 'rv-num', stat.figure));
      if (stat.unit) {
        fig.appendChild(make('span', 'rv-unit', stat.unit));
      }
      box.appendChild(fig);
    }
    stat.bars.forEach(function (bar) {
      var line = make('div', 'rv-bar');
      var track = make('i', 'rv-track');
      var fill = make('i', 'rv-fill');
      fill.style.width = bar.pct + '%';
      track.appendChild(fill);
      line.append(make('span', 'rv-bar-name', bar.name), track, make('span', 'rv-bar-val t-badge', bar.text));
      box.appendChild(line);
    });
    stat.lines.forEach(function (line) {
      var item = make('div', 'rv-line');
      if (line.n !== '') {
        item.appendChild(make('b', 'rv-n', line.n));
      }
      item.appendChild(make('span', 'rv-line-text', line.text));
      box.appendChild(item);
    });
    if (stat.note) {
      box.appendChild(make('p', 'rv-note' + (stat.figure === '' ? ' unread' : ''), stat.note));
    }
    return box;
  }

  KINDS.review = function (body, frame) {
    var data = frame.body;
    if (!reviewOk(data)) {
      throw new TypeError('review');
    }
    function act(cls, label, press) {          // a button of the frame: only the owner's own click or key (a script's click is dropped)
      return button('f-act rv-btn ' + cls, '', function (event) {
        if (event && event.isTrusted === false) {
          return;
        }
        press(event);
      });
    }
    var strip = make('div', 'rv-stats');
    data.stats.forEach(function (stat) { strip.appendChild(reviewStat(stat)); });
    var cols = make('div', 'rv-cols');
    // ---- slipped
    var slipped = data.slipped;
    var slip = make('section', 'rv-sec rv-slip');
    var head = make('div', 'rv-head');
    var title = make('h3', 'rv-h', REVIEW_WORDS.slipped);
    head.appendChild(title);
    if (slipped.rows.length) {
      head.appendChild(make('span', 'rv-count t-badge', (slipped.rows.length + slipped.more) + REVIEW_WORDS.stillOpen));
    }
    var open = slipped.rows.filter(function (row) { return row.later === undefined; });
    if (open.length > 1) {
      var all = act('rv-all', '', function () { post('review', {id: frame.id, key: 'carry_all'}); });
      all.textContent = REVIEW_WORDS.carryAll;
      head.appendChild(all);
    }
    slip.appendChild(head);
    if (slipped.note) {
      slip.appendChild(make('p', 'rv-note unread', slipped.note));
    } else if (!slipped.rows.length) {
      slip.appendChild(make('p', 'rv-empty', REVIEW_WORDS.nothingSlipped));
    }
    slipped.rows.forEach(function (row) {
      todoSeq += 1;
      var line = make('div', 'td-row open rv-row has-go' + (row.later !== undefined ? ' carried' : '') + (row.career ? ' career' : ''));
      var text = make('span', 'td-text');
      var name = make('span', '', row.text);
      name.id = 'rv-t-' + todoSeq;
      text.appendChild(name);
      if (row.later !== undefined) {
        text.appendChild(make('em', 'td-back t-badge', REVIEW_WORDS.later));
      }
      if (row.summary) {
        text.appendChild(make('div', 'td-sum', row.summary));
      }
      var meta = row.later !== undefined ? row.later + ' ✓' : (row.sched || row.meta);
      var side = make('span', 'td-meta t-badge' + (row.later !== undefined ? ' sched' : row.sched ? (row.sched_wait ? ' sched wait' : ' sched') : ''),
                      meta);
      line.append(text, side);
      if (row.later === undefined) {
        var tools = make('span', 'td-tools');
        var carry = button('f-act td-tool rv-carry', '', function (event) {
          if (event && event.isTrusted === false) {
            return;
          }
          post('review', {id: frame.id, key: 'carry', ref: row.ref});
        });
        carry.textContent = REVIEW_WORDS.carry;
        carry.id = 'rv-b-carry-' + todoSeq;
        carry.setAttribute('aria-labelledby', carry.id + ' ' + name.id);
        tools.appendChild(carry);
        if (!row.sched) {
          var sched = button('f-act td-tool rv-sched', '', function () {
            openTdPop('schedule', sched, frame.id, row, slipped, line);
          });
          sched.textContent = WORDS.schedule;
          sched.id = 'rv-b-sched-' + todoSeq;
          sched.setAttribute('aria-labelledby', sched.id + ' ' + name.id);
          sched.setAttribute('aria-haspopup', 'dialog');
          tools.appendChild(sched);
        }
        line.appendChild(tools);
      }
      if (row.go) {
        var go = goButton(frame.id, row.go);
        go.textContent = WORDS.go;
        var cell = make('span', 'td-go-cell');
        cell.appendChild(go);
        if (row.host) {
          cell.appendChild(make('span', 'td-host t-badge', row.host));
        }
        line.appendChild(cell);
      } else {
        line.appendChild(make('i', 'td-go-gap'));
      }
      slip.appendChild(line);
    });
    if (slipped.more > 0) {
      slip.appendChild(more('+' + slipped.more + REVIEW_WORDS.more));
    }
    if (slipped.rows.length && !slipped.note) {
      slip.appendChild(make('p', 'rv-note', REVIEW_WORDS.carryNote));
    }
    // ---- next week
    var ahead = data.next;
    var nxt = make('section', 'rv-sec rv-next');
    var nhead = make('div', 'rv-head');
    nhead.appendChild(make('h3', 'rv-h', REVIEW_WORDS.next));
    var suggest = ahead.blocks.filter(function (block) { return block.state === 'suggest'; });
    if (suggest.length) {
      var keep = act('rv-keep', '', function () {
        post('review', {id: frame.id, key: 'keep', refs: suggest.map(function (block) { return block.ref; })});
      });
      keep.textContent = REVIEW_WORDS.keep + suggest.length + (suggest.length === 1 ? REVIEW_WORDS.keepOne : REVIEW_WORDS.keepBlocks);
      nhead.appendChild(keep);
    } else if (ahead.blocks.length) {
      nhead.appendChild(make('span', 'rv-kept t-badge', REVIEW_WORDS.kept + ' ✓'));
    }
    var week = act('rv-week', '', function () { post('review', {id: frame.id, key: 'open_week'}); });
    week.textContent = REVIEW_WORDS.openWeek;
    nhead.appendChild(week);
    nxt.appendChild(nhead);
    if (ahead.note) {
      nxt.appendChild(make('p', 'rv-note unread', ahead.note));
    }
    ahead.lines.forEach(function (line) {
      var item = make('div', 'rv-line');
      if (line.n !== '') {
        item.appendChild(make('b', 'rv-n', line.n));
      }
      item.appendChild(make('span', 'rv-line-text', line.text));
      nxt.appendChild(item);
    });
    ahead.blocks.forEach(function (block) {
      var item = make('div', 'rv-block ' + block.state);
      item.appendChild(make('span', 'rv-block-text', block.text));
      item.appendChild(make('span', 'rv-block-when t-badge', block.when + (block.state === 'kept' ? ' ✓' : '')));
      nxt.appendChild(item);
    });
    if (!ahead.note && !ahead.blocks.length) {
      nxt.appendChild(make('p', 'rv-empty', REVIEW_WORDS.noBlocks));
    }
    cols.append(slip, nxt);
    body.append(strip, cols);
  };

  // ---- Hackathons (the "Next up" plan, part 6; the mock's view A) ---------------------------------------------------------
  // A card for each open hackathon the app sent (1 to 4, the soonest apply-by first): its name, its organizer and "Apply by <day>", a
  // one-line summary when there is one, and four buttons - Apply and Details (each posts "go_item" with its token: the app holds the
  // links), Later (the NEXT UP rows' popover, the same "later" request about this card's ref) and Not for me (posts "hackathon" with the
  // ref and the key "skip"; the app sets the row's Status in the owner's sheet and says so in a toast with Undo). The page never has a
  // link, a place in the sheet or a word of the sheet but the words it is sent.
  var HACK = {cap: 4, summary: 140};
  var HACK_KEYS = ['ref', 'name', 'org', 'by', 'summary', 'apply', 'details', 'host'];

  function hackOk(row) {                       // a card's fields: exactly its keys, each checked as board.protocol._hack_row does
    return onlyKeys(row, HACK_KEYS) && ['ref', 'name', 'org', 'by'].every(function (key) { return key in row; })
      && todoKey(row.ref) && words(row.name, CAPS.title) && row.name !== '' && words(row.org, CAPS.meta) && words(row.by, CAPS.meta)
      && (row.summary === undefined || (words(row.summary, HACK.summary) && row.summary !== ''))
      && (row.apply === undefined || (typeof row.apply === 'string' && GO_TOKEN.test(row.apply)))
      && (row.details === undefined || (typeof row.details === 'string' && GO_TOKEN.test(row.details) && row.details !== row.apply))
      && (row.host === undefined || (words(row.host, BRIEFING.host) && row.host !== '' && row.apply !== undefined));
  }

  KINDS.hackathons = function (body, frame) {
    var data = frame.body;
    if (!onlyKeys(data, ['rows', 'later', 'pick']) || !('rows' in data) || !('later' in data) || !('pick' in data)
        || !list(data.rows, HACK.cap) || data.rows.length === 0 || !data.rows.every(hackOk)
        || new Set(data.rows.map(function (row) { return row.ref; })).size !== data.rows.length
        || !laterOk(data.later) || !pickOk(data.pick)) {
      throw new TypeError('hackathons');
    }
    data.rows.forEach(function (row) {
      todoSeq += 1;
      var card = make('div', 'hk-card');
      var name = make('div', 'hk-name', row.name);
      name.id = 'hk-n-' + todoSeq;
      var meta = make('div', 'hk-meta t-badge');
      if (row.org) {
        meta.appendChild(make('span', 'hk-org', row.org));
      }
      if (row.by) {
        var by = make('span', 'hk-by');
        by.append(WORDS.applyBy, make('b', '', row.by));
        meta.appendChild(by);
      }
      if (row.host) {
        meta.appendChild(make('span', 'hk-host', row.host));         // where Apply goes (never one of Jarvis's own sites)
      }
      card.appendChild(name);
      if (meta.firstChild) {
        card.appendChild(meta);
      }
      if (row.summary) {
        card.appendChild(make('p', 'hk-sum', row.summary));
      }
      var acts = make('div', 'hk-acts');
      function act(cls, label, press) {
        var node = button('f-act hk-btn ' + cls, '', function (event) {
          if (event && event.isTrusted === false) {          // only the owner's own click or key: a script's click is dropped
            return;
          }
          press(event);
        });
        node.textContent = label;
        node.id = 'hk-b-' + cls.split(' ')[0] + '-' + todoSeq;
        node.setAttribute('aria-labelledby', node.id + ' ' + name.id);       // "Apply" + the card's own words, by reference
        acts.appendChild(node);
        return node;
      }
      if (row.apply) {
        act('hk-apply', WORDS.apply, function () { post('go_item', {id: frame.id, token: row.apply}); });
      }
      if (row.details) {
        act('hk-details', WORDS.details, function () { post('go_item', {id: frame.id, token: row.details}); });
      }
      var later = act('hk-later', WORDS.later, function () { openTdPop('later', later, frame.id, row, data, card); });
      later.setAttribute('aria-haspopup', 'dialog');
      act('hk-skip', WORDS.notForMe, function () { post('hackathon', {id: frame.id, ref: row.ref, key: 'skip'}); });
      card.appendChild(acts);
      body.appendChild(card);
    });
  };

  // ---- part 6, Ask's typed frames (DESIGN-SPEC 3.3): each body exactly its keys, every list 1 to its cap, every number
  // finite and in the board's range, never a boolean; words as text and numbers' words made by the app ----------------

  // An answer's table row or timeline node that is an open NEXT UP row (the "Next up" plan, part 7) has a mark: {at, ref?, go?, host?,
  // slots?, sched?, sched_wait?} - the NEXT UP row's own token, ref and free times, sent by the app; the frame then has "later" and
  // "pick" too (the NEXT UP frame's words). The marked item gets Go (posts "go_item" with the token) and Later and Schedule (the NEXT
  // UP rows' popovers and requests, about that ref); the page never has a link and never takes a ref or a time from the item's words.
  var MARK_KEYS = ['at', 'ref', 'go', 'host', 'slots', 'sched', 'sched_wait'];

  function bodyKeys(data, keys) {              // a typed frame's body: exactly ``keys``, and the optional marks' three
    return onlyKeys(data, keys.concat(['marks', 'later', 'pick'])) && keys.every(function (key) { return key in data; });
  }

  function markOk(mark, count) {
    return onlyKeys(mark, MARK_KEYS) && whole(mark.at, 0, count - 1) && (mark.ref !== undefined || mark.go !== undefined)
      && (mark.ref === undefined ? mark.slots === undefined && mark.sched === undefined && mark.sched_wait === undefined
          : todoKey(mark.ref))
      && (mark.go === undefined || (typeof mark.go === 'string' && GO_TOKEN.test(mark.go)))
      && (mark.host === undefined || (words(mark.host, BRIEFING.host) && mark.host !== '' && mark.go !== undefined))
      && (mark.slots === undefined || (list(mark.slots, 3) && mark.slots.length > 0 && mark.slots.every(slotOk)))
      && (mark.sched === undefined || (words(mark.sched, CAPS.meta) && mark.sched !== ''))
      && (mark.sched_wait === undefined || (mark.sched_wait === true && mark.sched !== undefined));
  }

  function marksOk(data, count) {              // no marks (and no popover words), or marks as the app makes them
    if (data.marks === undefined) {
      return data.later === undefined && data.pick === undefined;
    }
    if (!some(data.marks, count) || !data.marks.every(function (mark) { return markOk(mark, count); })
        || new Set(data.marks.map(function (mark) { return mark.at; })).size !== data.marks.length) {
      return false;
    }
    var refs = data.marks.filter(function (mark) { return mark.ref !== undefined; }).map(function (mark) { return mark.ref; });
    if (new Set(refs).size !== refs.length) {
      return false;
    }
    return refs.length > 0 ? (data.later !== undefined && laterOk(data.later) && data.pick !== undefined && pickOk(data.pick))
                           : (data.later === undefined && data.pick === undefined);
  }

  function marksAt(data) {                     // the marks by the place of the item they are about
    var found = {};
    (data.marks || []).forEach(function (mark) { found[mark.at] = mark; });
    return found;
  }

  function markButtons(frameId, mark, data, title) {   // an item's Go, and Later and Schedule (hover and keyboard focus show them)
    var box = make('span', 'mk-acts' + (mark.go ? '' : ' no-go'));
    if (mark.ref) {
      box.appendChild(laterTools(frameId, mark, data, title));
    }
    if (mark.go) {
      var go = goButton(frameId, mark.go);
      go.textContent = WORDS.go;
      var cell = make('span', 'td-go-cell');
      cell.appendChild(go);
      if (mark.host) {
        cell.appendChild(make('span', 'td-host t-badge', mark.host));
      }
      box.appendChild(cell);
    }
    return box;
  }

  // A table: Mono caps headers, tabular cells (a zero in INK_4), the changed row banded with its change bright, the
  // change's delta line and a source footer. Full width: never paired. A row that is a NEXT UP row has its buttons in a last column.
  KINDS.table = function (body, frame) {
    var data = frame.body;
    if (!bodyKeys(data, ['columns', 'rows', 'unit', 'changed', 'change', 'source'])
        || !some(data.columns, TABLE.columns) || !some(data.rows, TABLE.rows)
        || !data.columns.every(function (word) { return words(word, TABLE.column); })
        || !data.rows.every(function (row) {
          return Array.isArray(row) && row.length === data.columns.length
            && row.every(function (cell) { return words(cell, TABLE.cell); });
        })
        || !whole(data.changed, -1, data.rows.length - 1) || !words(data.unit, TABLE.unit)
        || !words(data.change, TABLE.change) || !words(data.source, TABLE.source) || !marksOk(data, data.rows.length)) {
      throw new TypeError('table');
    }
    var table = make('table', 'tb');
    var heads = make('tr');
    data.columns.forEach(function (word) {
      var cell = make('th', '', word);
      cell.scope = 'col';
      heads.appendChild(cell);
    });
    var marked = marksAt(data);
    if (data.marks) {
      var gap = make('th', 'tb-ax');            // the buttons' column has no heading of its own
      gap.setAttribute('aria-hidden', 'true');
      heads.appendChild(gap);
    }
    var top = make('thead');
    top.appendChild(heads);
    var rows = make('tbody');
    data.rows.forEach(function (row, index) {
      var line = make('tr', [index === data.changed ? 'hot' : '', marked[index] ? 'mk' : ''].filter(Boolean).join(' '));
      var first = null;
      row.forEach(function (cell) {
        var node = make('td', ZERO.test(cell) ? 'z' : '', cell);
        first = first || node;
        line.appendChild(node);
      });
      if (data.marks) {
        var side = make('td', 'tb-acts');
        if (marked[index]) {
          side.appendChild(markButtons(frame.id, marked[index], data, first));
          if (marked[index].host) {
            side.classList.add('hosted');
            line.classList.add('hosted');
          }
        }
        line.appendChild(side);
      }
      rows.appendChild(line);
    });
    table.append(top, rows);
    body.appendChild(table);
    if (data.changed >= 0 && data.change) {
      body.appendChild(deltaLine(data.change));
    }
    if (data.source) {
      body.appendChild(make('p', 'tb-src t-badge', data.source));
    }
  };

  // A chart: bars from zero (labels and values in words, the values in Mono), the changed bar bright with a dashed
  // ghost tick at its old value, and its delta line ("+500 Software · was 2.9k on Friday"). Small: pairs.
  KINDS.chart = function (body, frame) {
    var data = frame.body;
    if (!exactKeys(data, ['bars', 'unit', 'changed', 'was', 'change']) || !some(data.bars, CHART.bars)
        || !data.bars.every(function (bar) {
          return exactKeys(bar, ['label', 'value', 'text']) && words(bar.label, CHART.label) && boardNumber(bar.value)
            && words(bar.text, CHART.text) && VALUE_TEXT.test(bar.text);
        })
        || !whole(data.changed, -1, data.bars.length - 1) || !words(data.unit, TABLE.unit)
        || !words(data.change, TABLE.change)
        || !(data.was === null || (boardNumber(data.was) && data.changed >= 0))) {
      throw new TypeError('chart');
    }
    var values = data.bars.map(function (bar) { return bar.value; });
    if (data.was !== null) {
      values.push(data.was);
    }
    var low = Math.min(0, Math.min.apply(null, values)), high = Math.max(0, Math.max.apply(null, values));
    var span = high - low || 1;
    var at = function (value) { return (value - low) / span; };
    var grid = make('div', 'ch-bars');
    data.bars.forEach(function (bar, index) {
      var track = make('div', 'ch-tr');
      track.setAttribute('aria-hidden', 'true');
      var fill = make('i', 'ch-fl' + (index === data.changed ? ' hot' : '') + (bar.value < 0 ? ' neg' : ''));
      reach(fill, Math.min(at(0), at(bar.value)), Math.abs(at(bar.value) - at(0)));
      track.appendChild(fill);
      if (index === data.changed && data.was !== null) {
        var ghost = make('i', 'ch-was');
        reach(ghost, at(data.was), 0);
        track.appendChild(ghost);
      }
      grid.append(make('span', 'ch-l', bar.label), track, make('span', 'ch-v', bar.text));
    });
    body.appendChild(grid);
    if (data.changed >= 0 && data.change) {
      body.appendChild(deltaLine(data.change));
    }
  };

  // A timeline: nodes with their words - DONE a mint check, NEXT a cyan ring, DUE - and a TODAY marker. In a row of
  // its own up to four nodes from a 300 px frame (opened big, any number); otherwise one node per row, TODAY its own
  // row. Small: pairs. Nodes that share a time are one slot, their names stacked (never two names in one place); a long name
  // ends in an ellipsis. A timeline with marks (an item is a NEXT UP row) is always one slot per row, with the item's buttons.
  function timelineSlots(nodes) {              // consecutive nodes with the same words of time are one slot
    var slots = [];
    nodes.forEach(function (node, index) {
      var last = slots[slots.length - 1];
      if (last && node.when !== '' && last.when === node.when) {
        last.nodes.push(node);
        last.end = index;
      } else {
        slots.push({when: node.when, nodes: [node], first: index, end: index});
      }
    });
    return slots;
  }

  function slotState(slot) {                   // a slot's dot: next first, then due, then done when every name is, else none
    var states = slot.nodes.map(function (node) { return node.state; });
    return states.indexOf('next') >= 0 ? 'next' : states.indexOf('due') >= 0 ? 'due'
      : states.every(function (state) { return state === 'done'; }) ? 'done' : '';
  }

  function slotNode(slot, index, count, mark, frame, data) {
    var state = slotState(slot);
    var item = make('div', 'tl-n' + (index === 0 ? ' first' : '') + (index === count - 1 ? ' last' : '') + (state ? ' ' + state : '')
                    + (mark ? ' mk' : '') + (mark && mark.host ? ' hosted' : ''));
    var dot = make('i', 'tl-o');
    if (state === 'done') {
      dot.appendChild(glyph('check', 'tl-mark'));
    }
    var title = null;
    item.append(dot, make('span', 'tl-when t-badge', slot.when));
    if (slot.nodes.length === 1) {
      var node = slot.nodes[0];
      title = make('span', 'tl-words', node.words);
      item.append(title, make('span', 'tl-state t-badge', node.state ? STATE_WORDS[node.state] : ''));
    } else {
      var names = make('div', 'tl-names');       // the names at one time, one under the other
      slot.nodes.forEach(function (node) {
        var one = make('div', 'tl-nm' + (node.state ? ' ' + node.state : ''));
        var words_ = make('span', 'tl-words', node.words);
        title = title || words_;
        one.append(words_, make('span', 'tl-state t-badge', node.state ? STATE_WORDS[node.state] : ''));
        names.appendChild(one);
      });
      item.appendChild(names);
    }
    if (mark) {
      var side = markButtons(frame.id, mark, data, title);
      side.classList.add('tl-side');
      item.appendChild(side);
    }
    return item;
  }

  KINDS.timeline = function (body, frame) {
    var data = frame.body;
    if (!bodyKeys(data, ['nodes', 'today']) || !some(data.nodes, TIMELINE.nodes)
        || !data.nodes.every(function (node) {
          return exactKeys(node, ['when', 'words', 'state']) && words(node.when, TIMELINE.when)
            && words(node.words, TIMELINE.words) && NODE_STATES.indexOf(node.state) >= 0;
        })
        || !whole(data.today, -1, data.nodes.length) || !marksOk(data, data.nodes.length)) {
      throw new TypeError('timeline');
    }
    var marked = marksAt(data);
    var slots = data.marks ? data.nodes.map(function (node, index) {      // marks: one row for each node
      return {when: node.when, nodes: [node], first: index, end: index};
    }) : timelineSlots(data.nodes);
    var count = slots.length;
    var line = data.marks ? make('div', 'tlr') : make('div', 'tline' + (count <= 4 ? ' few' : ''));   // (never "tl": a frame's corner)
    line.style.setProperty('--n', String(count));
    var rail = make('i', 'tl-rail');
    rail.setAttribute('aria-hidden', 'true');
    line.appendChild(rail);
    var before = slots.filter(function (slot) { return slot.end < data.today; }).length;   // TODAY stands before this slot
    var today = null;
    if (data.today >= 0) {
      line.style.setProperty('--today', todayAt(before, count));
      var past = make('i', 'tl-past');
      past.setAttribute('aria-hidden', 'true');
      line.appendChild(past);
      today = make('div', 'tl-today' + (before * 2 > count ? ' right' : ''));
      today.appendChild(make('span', 't-badge', WORDS.today));
    }
    slots.forEach(function (slot, index) {
      if (today && index === before) {
        line.appendChild(today);
      }
      line.appendChild(slotNode(slot, index, count, marked[slot.first], frame, data));
    });
    if (today && before === count) {
      line.appendChild(today);
    }
    body.appendChild(line);
  };

  // Maths: numbered steps - a name, then its line - and the answer boxed in HOLO_HI. Every element of an expression is
  // made here from the checked tree (createElement and textContent only): never markup, never TeX. Under 300 px a step's
  // name goes above its line. Small: pairs.
  KINDS.maths = function (body, frame) {
    var data = frame.body;
    var budget = {left: MATHS.nodes};
    if (!exactKeys(data, ['steps', 'answer']) || !some(data.steps, MATHS.steps)
        || !data.steps.every(function (step) { return mathsStep(step, budget); }) || !mathsStep(data.answer, budget)) {
      throw new TypeError('maths');
    }
    var grid = make('div', 'mx');
    data.steps.forEach(function (step, index) {
      mathsRow(grid, index + 1, step, false);
    });
    mathsRow(grid, data.steps.length + 1, data.answer, true);
    body.appendChild(grid);
  };

  // A big number (the canvas, part 2): the app builds it from a chart's or a table's change - the figure large, what
  // it was and is under it, and where it comes from as the frame's footer. Every word as text.
  KINDS.number = function (body, frame) {
    var data = frame.body;
    if (!exactKeys(data, ['figure', 'text', 'source']) || !words(data.figure, CHART.text) || !FIGURE_TEXT.test(data.figure)
        || !words(data.text, TABLE.change) || !words(data.source, TABLE.source)) {
      throw new TypeError('number');
    }
    body.appendChild(make('p', 'nb-fig', data.figure));
    if (data.text) {
      body.appendChild(make('p', 'nb-text', data.text));
    }
    if (data.source) {
      body.appendChild(make('p', 'nb-src t-badge', data.source));
    }
  };

  // The canvas, part 3: the resting frames (board.resting builds them from what the app already holds). Their one
  // button each opens a screen through the corners' own request word (go approvals, go agents), and shows only while
  // that corner button can work (the canvas message's buttons): never an approve, send, run or undo control.
  KINDS.approvals = function (body, frame) {
    var data = frame.body;
    var withSend = !!data && typeof data === 'object' && 'send' in data;     // "Send these N": its number, only when given
    if (!exactKeys(data, withSend ? ['count', 'rows', 'send'] : ['count', 'rows']) || !list(data.rows, CAPS.rows)
        || !data.rows.every(function (row) {
          return exactKeys(row, ['kind', 'title']) && words(row.kind, CAPS.meta) && words(row.title, CAPS.title);
        })
        || !whole(data.count, Math.max(1, data.rows.length), RESTING.approvals)
        || (withSend && !whole(data.send, 2, data.count))) {
      throw new TypeError('approvals');
    }
    var rows = make('div', 'rs-rows');
    data.rows.forEach(function (row) {
      var line = make('div', 'ap-row');
      line.append(glyph('diamond', 'ap-dia', true), make('span', 'ap-kind t-badge', row.kind),
                  make('span', 'ap-title', row.title));
      rows.appendChild(line);
    });
    if (data.count > data.rows.length) {
      rows.appendChild(more('+' + (data.count - data.rows.length) + WORDS.moreWait));
    }
    var foot = restingFoot('', 'approvals', WORDS.openApprovals, true);
    if (withSend) {
      // The Approvals screen's own "Send these N", one click of the owner's (a script's click is dropped). The app sends
      // nothing unless the group is still exactly this many; each mail keeps its own hold and Undo.
      var send = button('f-act rs-send need', '', function (event) {
        if (event && event.isTrusted === false) {
          return;
        }
        post('send_these', {id: frame.id});
      });
      send.textContent = WORDS.sendThese + data.send;
      foot.insertBefore(send, foot.lastChild);
    }
    body.append(rows, foot);
  };

  KINDS.agents = function (body, frame) {
    var data = frame.body;
    if (!exactKeys(data, ['rows', 'more', 'waits']) || !some(data.rows, CAPS.rows)
        || !whole(data.more, 0, RESTING.count) || !whole(data.waits, 0, RESTING.count)
        || !data.rows.every(function (row) {
          return exactKeys(row, ['name', 'state', 'last', 'came', 'next', 'waits']) && words(row.name, CAPS.title)
            && AGENT_STATES.indexOf(row.state) >= 0 && words(row.last, TIMELINE.when) && whole(row.came, -1, RESTING.count)
            && words(row.next, TIMELINE.when) && whole(row.waits, 0, RESTING.count);
        })
        || data.rows.reduce(function (sum, row) { return sum + row.waits; }, 0) > data.waits) {
      throw new TypeError('agents');
    }
    var rows = make('div', 'rs-rows');
    data.rows.forEach(function (row) {
      var line = make('div', 'ag-row ' + row.state);
      var top = make('div', 'ag-top');
      top.append(make('span', 'ag-name', row.name), make('span', 'ag-state t-badge', AGENT_WORDS[row.state]));
      line.appendChild(top);
      var when = [];
      if (row.last) {
        when.push(WORDS.ran + row.last + (row.came < 0 ? '' : WORDS.dotSep
          + (row.came === 0 ? WORDS.nothingNew : row.came + WORDS.proposed)));
      }
      if (row.next) {
        when.push(WORDS.nextRun + row.next);
      }
      if (!row.last && !row.next) {
        when.push(WORDS.notRun);
      }
      line.appendChild(make('p', 'ag-when t-badge', when.join(WORDS.dotSep)));
      if (row.waits > 0) {
        var wait = make('p', 'ag-wait t-badge');
        wait.append(glyph('diamond', 'ag-dia', true), make('span', '', proposals(row.waits)));
        line.appendChild(wait);
      }
      rows.appendChild(line);
    });
    if (data.more > 0) {
      rows.appendChild(more('+' + data.more + WORDS.moreAgents));
    }
    body.append(rows, restingFoot(data.waits > 0 ? proposals(data.waits) : '', 'agents', WORDS.openAgents, false));
  };

  function settingAsks(message) {             // the card asks for the owner's OK, or is being made: amber, like what waits
    return !!message && message.kind === 'settings' && !!message.body && SETTING_ASKS[message.body.state] === true;
  }

  function boldWords(text) {                   // **bold** pieces of the app's own note as b elements; every word as text
    var note = make('p', 'st-note');
    text.split('**').forEach(function (piece, index) {
      if (piece) {
        note.appendChild(index % 2 ? make('b', '', piece) : document.createTextNode(piece));
      }
    });
    return note;
  }

  KINDS.settings = function (body, frame) {
    var data = frame.body;
    if (!exactKeys(data, ['state', 'lead', 'rows', 'note', 'acts']) || SETTING_STATES.indexOf(data.state) < 0
        || !words(data.lead, CAPS.text) || !words(data.note, CAPS.text) || !list(data.rows, CAPS.rows)
        || !list(data.acts, SETTING.acts)
        || !data.rows.every(function (row) {
          return exactKeys(row, ['n', 'what', 'from', 'to', 'state', 'why']) && whole(row.n, 0, SETTING.n)
            && words(row.what, row.state === 'step' ? CAPS.status_text : SETTING.words) && row.what !== ''
            && words(row.from, SETTING.words)
            && words(row.to, SETTING.words) && SETTING_ROW_STATES.indexOf(row.state) >= 0
            && words(row.why, CAPS.status_text) && (row.n === 0 || row.state === 'ticked' || row.state === 'unticked');
        })
        || !data.acts.every(function (act) {
          return exactKeys(act, ['key', 'words', 'style', 'disabled']) && SETTING_ACTS.indexOf(act.key) >= 0
            && words(act.words, SETTING.act) && act.words !== '' && SETTING_STYLES.indexOf(act.style) >= 0
            && typeof act.disabled === 'boolean';
        })
        || new Set(data.acts.map(function (act) { return act.key; })).size !== data.acts.length
        || new Set(data.rows.filter(function (row) { return row.n > 0; }).map(function (row) { return row.n; })).size
          !== data.rows.filter(function (row) { return row.n > 0; }).length) {
      throw new TypeError('settings');
    }
    var id = frame.id;
    var running = data.state === 'running';
    body.classList.add('st-body', 'st-' + data.state);
    var main = make('div', 'st-main');
    if (data.lead) {
      main.appendChild(make('p', 'st-lead', data.lead));
    }
    var stepNo = 0;
    data.rows.forEach(function (row) {
      settingSeq += 1;
      var line = make('div', 'st-row ' + row.state);
      var what = make('span', 'st-what', row.what);
      what.id = 'st-t-' + settingSeq;
      var press = row.n > 0;
      var box = make(press ? 'button' : 'span', 'st-box');
      if (row.state === 'step') {              // a numbered line: the page's own count, never a word of the data
        stepNo += 1;
        box.classList.add('st-num');
        box.textContent = String(stepNo);
        box.setAttribute('role', 'img');
        box.setAttribute('aria-label', SETTING_ROW_WORDS.step + ' ' + stepNo);
        line.append(box, what);
        main.appendChild(line);
        return;
      }
      box.appendChild(glyph('check', 'st-tick'));
      if (row.state === 'failed') {
        box.appendChild(glyph('close', 'st-cross'));
      }
      if (press) {
        // A real checkbox named by reference (its row's words): no attribute holds a word of the data. The press asks the
        // app, whose frame follows; the page shows nothing the app did not say.
        box.type = 'button';
        box.setAttribute('role', 'checkbox');
        box.setAttribute('aria-checked', String(row.state === 'ticked'));
        box.setAttribute('aria-labelledby', what.id);
        settingKeys.set(box, 'tick:' + row.n);
        box.addEventListener('click', function (event) {
          event.stopPropagation();
          post('setting', {id: id, key: 'tick:' + row.n, on: row.state !== 'ticked'});
        });
      } else {
        box.setAttribute('role', 'img');
        box.setAttribute('aria-label', SETTING_ROW_WORDS[row.state]);
      }
      line.append(box, what);
      if (row.from || row.to) {
        var change = make('span', 'st-change');
        if (row.from) {
          change.appendChild(make('span', 'st-from', row.from));
        }
        if (row.to) {
          change.append(make('span', 'st-arrow', '→'), make('span', 'st-to', row.to));
        }
        line.appendChild(change);
      }
      if (row.why) {
        line.appendChild(make('span', 'st-why', row.why));
      }
      var said = SETTING_STATE_LINE[row.state] || (row.state === 'done' && running ? 'Checked' : '');
      if (said) {
        line.appendChild(make('span', 'st-state', said));
      }
      main.appendChild(line);
    });
    if (data.note) {
      main.appendChild(boldWords(data.note));
    }
    body.appendChild(main);
    if (data.acts.length) {
      var acts = make('div', 'st-acts');
      data.acts.forEach(function (act) {
        var node = button('f-act st-act ' + act.style, '', function () { post('setting', {id: id, key: act.key}); });
        if (act.key === 'undo') {
          node.appendChild(glyph('followups'));
        }
        node.appendChild(make('span', '', act.words));
        node.disabled = act.disabled;
        settingKeys.set(node, act.key);
        acts.appendChild(node);
      });
      body.appendChild(acts);
    }
  };

  function settingFocus(within) {              // the key of the settings box or button that has the keyboard inside this
    var active = document.activeElement;
    return active && within.contains(active) && settingKeys.get(active) || '';
  }

  function refocusSetting(within, key) {       // a rebuilt body: the box or button with the same key takes it back
    var found = Array.prototype.find.call(within.querySelectorAll('.st-box, .st-act'), function (node) {
      return settingKeys.get(node) === key && !node.disabled;
    });
    if (!found) {
      return false;
    }
    found.focus({preventScroll: true});
    return document.activeElement === found;
  }

  // The briefing rundown's frames: the top items (a kind chip and a due chip, the title, one line - the why or a
  // drafted reply's opening words -, a packed day's lines, its buttons), the quick questions (amber all through: the
  // frame's own class) and the opportunities (Open each, Open all at the foot).
  function briefingActs(value, allowed, cap) {
    return list(value, cap) && value.every(function (act) { return allowed.indexOf(act) >= 0; })
      && new Set(value).size === value.length;
  }

  KINDS.briefing = function (body, frame) {
    var data = frame.body;
    if (!exactKeys(data, ['style', 'rows', 'foot']) || BRIEFING_STYLES.indexOf(data.style) < 0
        || !some(data.rows, CAPS.rows) || !briefingActs(data.foot, BRIEFING_FOOT_ACTS, BRIEFING.foot)
        || !data.rows.every(function (row) {
          return exactKeys(row, ['chip', 'due', 'title', 'text', 'lines', 'acts', 'waits', 'token', 'host'])
            && words(row.chip, CAPS.meta) && words(row.due, CAPS.meta) && words(row.title, BRIEFING.title)
            && words(row.text, BRIEFING.text) && list(row.lines, BRIEFING.lines)
            && row.lines.every(function (line) { return words(line, BRIEFING.line); })
            && briefingActs(row.acts, BRIEFING_ROW_ACTS, BRIEFING.acts) && typeof row.waits === 'boolean'
            && typeof row.token === 'string' && (row.token === '' || BRIEFING_TOKEN.test(row.token))
            && words(row.host, BRIEFING.host);
        })) {
      throw new TypeError('briefing');
    }
    var id = frame.id;
    var rows = make('div', 'rs-rows bf-rows ' + data.style);
    data.rows.forEach(function (row, index) {
      var line = make('div', 'bf-row' + (row.waits ? ' waits' : ''));
      if (row.chip || row.due) {
        var chips = make('p', 'bf-chips t-badge');
        if (row.waits) {
          chips.appendChild(glyph('diamond', 'bf-dia', true));
        }
        if (row.chip) {
          chips.appendChild(make('span', 'bf-chip', row.chip));
        }
        if (row.due) {
          chips.appendChild(make('span', 'bf-due', row.due));
        }
        line.appendChild(chips);
      }
      line.appendChild(make('p', 'bf-title', row.title));
      if (row.text) {
        line.appendChild(make('p', 'bf-text', row.text));
      }
      row.lines.forEach(function (words) {
        line.appendChild(make('p', 'bf-line', words));
      });
      if (row.host) {
        line.appendChild(make('p', 'bf-host t-badge', row.host));   // where its Open goes (and the IDN warning)
      }
      if (row.acts.length && row.token) {
        var acts = make('div', 'bf-acts');
        row.acts.forEach(function (act) {
          acts.appendChild(briefingButton(id, index, row.token, act));
        });
        line.appendChild(acts);
      }
      rows.appendChild(line);
    });
    body.appendChild(rows);
    if (data.foot.length && data.rows[0].token) {
      var foot = make('div', 'rs-foot bf-foot');
      foot.appendChild(make('span', 'rs-waits t-badge', ''));
      data.foot.forEach(function (act) {
        foot.appendChild(briefingButton(id, 0, data.rows[0].token, act));
      });
      body.appendChild(foot);
    }
  };

  function briefingButton(id, row, token, act) {   // its words are the page's own; it asks the app, nothing else
    var node = button('f-act bf-act ' + act, '', function () {
      post('briefing', {id: id, row: row, token: token, act: act});   // the row's token: a stale press does nothing
    });
    node.textContent = BRIEFING_WORDS[act];
    return node;
  }

  function proposals(count) {                  // "1 proposal waits", "3 proposals wait"
    return count === 1 ? WORDS.proposalWaits : count + WORDS.proposalsWait;
  }

  function restingFoot(waits, word, label, amber) {   // a resting frame's footer: what waits (amber), its one button
    var foot = make('div', 'rs-foot');
    foot.appendChild(make('span', 'rs-waits t-badge', waits));
    var go = button('f-act rs-go' + (amber ? ' need' : ''), '', function () { post('go', {to: word}); });
    go.textContent = label;
    goWords.set(go, word);
    go.hidden = !goWorks(word);
    foot.appendChild(go);
    return foot;
  }

  function goWorks(word) {                     // the corner button of that word shows (pressing it works) on the canvas
    return !!canvas && !!canvas.shown && canvas.shown.indexOf(word) >= 0;
  }

  function syncGoButtons() {                   // the resting frames' buttons follow the corners' (a canvas message)
    Array.prototype.forEach.call(document.querySelectorAll('.rs-go'), function (node) {
      var word = goWords.get(node);
      node.hidden = !word || !goWorks(word);
    });
  }

  var goWords = new WeakMap();                 // a resting frame's button -> its request word (a fixed one)
  var root = null;
  var bridge = null;
  var readySent = false;
  var frames = new Map();                      // id -> the frame's record (in arrival order)
  var groups = new Map();                      // id -> a group's record (its section, header and frames' order)
  var barParts = null;                         // the board bar's elements, made with the first bar message
  var stripParts = null;                       // the index strip, "N more below" and the pill (the desk's)
  var clearedRow = null;                       // "Board cleared · 8 FRAMES · Bring back" (the first row of the board)
  var records = new WeakMap();                 // element -> record
  var sections = new WeakMap();                // a group's section -> its record
  var mathsLines = new WeakMap();              // a maths line (.mx-e) -> its checked tree, its layout (fitMaths)
  var mathsTimer = 0;                          // the board's maths measured once a change is laid out (scheduleMaths)
  var lit = '';
  var litCue = false;                          // the app draws the cue line's native part to the lit frame
  var stub = null;                             // the cue line's last 15 px: {el, id}
  var big = null;                              // open big: {id, rec, card, state: wait / open / closing / shut, box, turn}
  var bigTurn = 0;                             // bumped by each open asked, each step back and each "laid" made ready:
                                               // a "laid" is sent only while its own step is the latest (a close's
                                               // only when no open was asked since its "shut": big.turn)
  var bigLayer = null;                         // the big frame's layer over the whole view
  var focusOwed = false;                       // big ended with the keyboard and nothing on the board could take it:
                                               // the next frame shown does (refresh), never <body>
  var backdrop = null;                         // the conversation column as the app painted it
  var focused = '';
  var motion = 'lively';
  var K = 1;                                   // the motion's multiplier, as --k in board.css
  var easeOut = 'cubic-bezier(0.16, 1, 0.3, 1)';
  var batch = 0, batchTimer = 0;
  var layoutTimer = 0, lastLayout = 0, scrolling = false, scrollTimer = 0;
  var viewTimer = 0;
  var filter = 'all';                          // the bar's All | Pinned
  var barPinned = 0;                           // the app's count of pinned frames (its bar message)
  var reading = {pointer: false, focus: false, sentAt: 0, sent: ''};
  var dropped = Object.create(null);
  var tickRows = new WeakMap();                // a to-do row's element -> {frame, key, order, meta, done, box, metaEl, word, timer}
  var ticks = new Map();                       // 'frame|key' -> {done, at, home}: the owner's tick, until the app's frame says the same
  var todoSeq = 0;                             // ids of a to-do row's words (its box is named by reference, never by an attribute)
  var settingSeq = 0;                          // ... and of a settings row's words
  var settingKeys = new WeakMap();             // a settings box or button -> its request key (never an attribute)

  // ---- small helpers ------------------------------------------------------------------------------------------------

  function make(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) {
      node.className = cls;
    }
    if (text !== undefined) {
      node.textContent = text;
    }
    return node;
  }

  function glyph(name, cls, filled) {
    var svg = document.createElementNS(SVG, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('class', 'glyph' + (filled ? ' filled' : '') + (cls ? ' ' + cls : ''));
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    var path = document.createElementNS(SVG, 'path');
    path.setAttribute('class', 'g-' + name);
    svg.appendChild(path);
    return svg;
  }

  function border(cls) {                       // a rect over the frame's border: the traced outline, the changed light
    var svg = document.createElementNS(SVG, 'svg');
    svg.setAttribute('class', cls);
    svg.setAttribute('aria-hidden', 'true');
    var rect = document.createElementNS(SVG, 'rect');
    rect.setAttribute('pathLength', '100');
    svg.appendChild(rect);
    return svg;
  }

  function button(cls, label, press) {
    var node = make('button', cls);
    node.type = 'button';
    if (label) {
      node.setAttribute('aria-label', label);
    }
    node.addEventListener('click', function (event) {
      event.stopPropagation();
      press(event);
    });
    return node;
  }

  function words(value, cap) {
    return typeof value === 'string' && value.length <= cap;
  }

  function onlyKeys(value, keys) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
      return false;
    }
    return Object.keys(value).every(function (key) { return keys.indexOf(key) >= 0; });
  }

  function whole(value, low, high) {           // a whole number from low to high (never a boolean, never 1.5)
    return typeof value === 'number' && Math.floor(value) === value && value >= low && value <= high;
  }

  function list(value, cap) {
    return Array.isArray(value) && value.length <= cap;
  }

  function knownIds(value, cap) {              // a list of frame ids the app sent, each once
    return list(value, cap) && value.every(function (id) { return typeof id === 'string' && frames.has(id); })
      && new Set(value).size === value.length;
  }

  function todoKey(value) {                    // a to-do row's key: TODO_KEY, and a "nt-" one exactly NOTION_KEY
    return typeof value === 'string' && TODO_KEY.test(value) && (value.indexOf('nt-') !== 0 || NOTION_KEY.test(value));
  }

  function rowsOf(data, keys, check, optional) {   // a body's rows, each with exactly its keys (``optional`` ones may be
    var rows = data.rows;                          // left out) and checked; else throws
    if (!list(rows, CAPS.rows) || !rows.every(function (row) {
      return onlyKeys(row, keys) && keys.every(function (key) { return key in row || (optional || []).indexOf(key) >= 0; })
        && check(row);
    })) {
      throw new TypeError('rows');
    }
    return rows;
  }

  function more(text) {                        // the "+N MORE" row: its meta only
    return make('p', 'x-more t-badge', text);
  }

  function place(node, at, width) {            // a mark on the calendar's bar or under it, in fractions of the day
    node.style.setProperty('--at', (Math.max(0, Math.min(1, at)) * 100).toFixed(3) + '%');
    node.style.setProperty('--w', (Math.max(0, Math.min(1, width)) * 100).toFixed(3) + '%');
  }

  function nowLine(text) {                     // the now-line horizon: the pill, then a hairline fading out
    var line = make('div', 'cal-now');
    var rule = make('i', 'cal-rule');
    rule.setAttribute('aria-hidden', 'true');
    line.append(make('span', 'cal-pill', text), rule);
    return line;
  }

  // ---- part 6's helpers --------------------------------------------------------------------------------------------

  function exactKeys(value, keys) {            // an object with exactly ``keys``, each present
    return onlyKeys(value, keys) && keys.every(function (key) { return key in value; });
  }

  function some(value, cap) {                  // a list of 1 to ``cap`` items
    return list(value, cap) && value.length > 0;
  }

  function boardNumber(value) {                // a finite number in the board's range (never a boolean, never words)
    return typeof value === 'number' && isFinite(value) && Math.abs(value) < NUMBER_LIMIT;
  }

  function reach(node, from, width) {          // a chart's fill or ghost tick, in fractions of its track
    node.style.setProperty('--x0', (Math.max(0, Math.min(1, from)) * 100).toFixed(3) + '%');
    node.style.setProperty('--xw', (Math.max(0, Math.min(1, width)) * 100).toFixed(3) + '%');
  }

  function dotAt(index, count) {               // a timeline node's dot in a row: the first and last at the ends
    if (index <= 0) {
      return '9px';
    }
    if (index >= count - 1) {
      return 'calc(100% - 9px)';
    }
    return ((index + 0.5) / count * 100).toFixed(3) + '%';
  }

  function todayAt(today, count) {             // TODAY before node ``today``: half way from the node before it
    if (today <= 0) {
      return '0px';
    }
    if (today >= count) {
      return '100%';
    }
    return 'calc((' + dotAt(today - 1, count) + ' + ' + dotAt(today, count) + ') / 2)';
  }

  function deltaLine(text) {                   // a changed figure's words: the delta glyph, its figure first and bright
    var line = make('p', 'delta');
    line.appendChild(glyph('delta', 'delta-mark', true));
    var space = text.indexOf(' ');
    var lead = space > 0 ? text.slice(0, space) : text;
    if (FIGURE.test(lead)) {
      line.append(make('b', 'delta-lead', lead), document.createTextNode(space > 0 ? text.slice(space) : ''));
    } else {
      line.appendChild(document.createTextNode(text));
    }
    return line;
  }

  function mathsTree(node, depth, budget) {    // a checked expression (as board.protocol checks it)
    if (depth > MATHS.depth || (budget.left -= 1) < 0 || !Array.isArray(node) || !node.length
        || typeof node[0] !== 'string') {
      return false;
    }
    var head = node[0];
    if (head === 'num') {
      return node.length === 2 && words(node[1], MATHS.text) && NUMBER_TEXT.test(node[1]);
    }
    if (head === 'name') {
      return node.length === 2 && typeof node[1] === 'string' && MATHS_NAME.test(node[1]);
    }
    var arity = MATHS_OPS[head];
    if (!arity || node.length - 1 < arity[0] || node.length - 1 > arity[1]) {
      return false;
    }
    for (var index = 1; index < node.length; index += 1) {
      if (!mathsTree(node[index], depth + 1, budget)) {
        return false;
      }
    }
    return true;
  }

  function mathsStep(step, budget) {
    return exactKeys(step, ['name', 'expr']) && words(step.name, MATHS.name) && mathsTree(step.expr, 1, budget);
  }

  function mathsRow(grid, number, step, answer) {
    var line = make('div', 'mx-e');
    mathsLines.set(line, {expr: step.expr, answer: answer, laid: laysOut(step.expr), flat: false, width: 0});
    fillLine(line, false);
    grid.append(make('span', 'mx-i', String(number)), make('span', 'mx-k t-badge', step.name), line);
  }

  function laysOut(node) {                     // an expression with a fraction or a root in it (laid out, not one line)
    return node[0] === 'frac' || node[0] === 'root' || node.slice(1).some(function (arg) {
      return Array.isArray(arg) && laysOut(arg);
    });
  }

  function fillLine(line, flat) {              // a maths line from its tree: its fractions and roots laid out or inline
    var entry = mathsLines.get(line);
    var expression = mathsNode(entry.expr, flat);
    if (entry.answer) {
      var box = make('span', 'mx-ans');
      box.appendChild(expression);
      line.replaceChildren(box);
    } else {
      line.replaceChildren(expression);
    }
    entry.flat = flat;
  }

  function spills(line) {                      // a fraction or a root of the line that does not stay inside it, or that
    var edge = line.getBoundingClientRect();   // its own words overflow - or a root whose radicand wraps
    return Array.prototype.some.call(line.querySelectorAll('.mx-frac, .mx-root'), function (node) {
      var box = node.getBoundingClientRect();
      return box.left < edge.left - 0.5 || box.right > edge.right + 0.5 || node.scrollWidth > node.clientWidth + 1;
    }) || Array.prototype.some.call(line.querySelectorAll('.mx-rad'), wraps);
  }

  function wraps(radicand) {                   // its own words on more than one line (its sign would stand by the last
    var places = [];                           // one alone); a fraction's, a power's or a root's inside it keep theirs
    Array.prototype.forEach.call(radicand.querySelectorAll('.mx-n, .mx-v, .mx-op, .mx-b'), function (leaf) {
      var layout = leaf.parentElement.closest('.mx-frac, .mx-sup, .mx-root, .mx-idx');
      if (!layout || !radicand.contains(layout)) {
        places.push(leaf.getBoundingClientRect());
      }
    });
    return places.some(function (one) {
      return places.some(function (other) { return other.top >= one.bottom - 0.5; });
    });
  }

  // Measured after layout, never from data: a fraction or a root still wider than its line (a fraction shrinks and
  // wraps its parts first, board.css; a root whose radicand would wrap is too wide) reads inline there (a/b, √(…)); the
  // line is laid out again once it is wider than when it fell back (``fresh``: every line is - fitBig's new sizes).
  function fitMaths(scope, fresh) {
    Array.prototype.forEach.call(scope.querySelectorAll('.mx-e'), function (line) {
      var entry = mathsLines.get(line);
      var width = entry && entry.laid ? line.clientWidth : 0;
      if (!width) {
        return;                                // nothing laid out in it, or not shown (a satellite, a parked answer)
      }
      if (entry.flat && (fresh || width > entry.width)) {
        fillLine(line, false);
      }
      if (!entry.flat && spills(line)) {
        fillLine(line, true);
        entry.width = width;
      }
    });
  }

  function scheduleMaths() {                   // the board's maths, measured once this change is laid out (a task of
    if (!mathsTimer) {                         // its own; the big frame's: fitBig, at its fill and at each resize)
      mathsTimer = setTimeout(function () {
        mathsTimer = 0;
        if (root) {
          fitMaths(root);
        }
      }, 0);
    }
  }

  // How an expression reads (board.ask_frames.maths_text says the same in plain words): what binds tighter, where
  // brackets go, and when two factors stand side by side with no sign ("4x", "(x − 1)(x − 3)", "2√3").
  var PREC = {or: 0, '=': 1, '+': 2, '*': 3, '/': 3, pow: 5};

  function negative(node) {                    // a negation, a negative number, or a product that starts with one
    if (node[0] === '-') {
      return node.length === 2;
    }
    if (node[0] === 'num') {
      return node[1].charAt(0) === MINUS;
    }
    return node[0] === '*' && negative(node[1]);
  }

  function positive(node) {                    // a negative node without its sign
    if (node[0] === 'num') {
      return ['num', node[1].slice(1)];
    }
    if (node[0] === '*') {
      return ['*', positive(node[1])].concat(node.slice(2));
    }
    return node[1];
  }

  function prec(node) {
    if (node[0] === 'num') {
      return negative(node) ? 4 : 6;
    }
    if (node[0] === '-') {
      return node.length === 2 ? 4 : 2;
    }
    return node[0] in PREC ? PREC[node[0]] : 6;
  }

  function atom(node) {
    return node[0] === 'name' || node[0] === '()' || (node[0] === 'num' && !negative(node));
  }

  function factorBracketed(node, index) {
    return prec(node) <= 2 || (index > 0 && negative(node));
  }

  function negationBracketed(node) {
    return prec(node) <= 2 || negative(node);
  }

  function starts(node, bracketed) {           // what a factor shows first
    if (bracketed || node[0] === '()') {
      return 'open';
    }
    switch (node[0]) {
      case 'num': return negative(node) ? 'minus' : 'digit';
      case 'name': return node[1].length === 1 ? 'letter' : 'word';
      case 'root': return node.length === 3 ? 'index' : 'root';
      case 'pow': return starts(node[1], !atom(node[1]));
      case '*': return starts(node[1], factorBracketed(node[1], 0));
      case '-': return 'minus';
      default: return node[0];
    }
  }

  function ends(node, bracketed) {             // what a factor shows last
    if (bracketed || node[0] === '()') {
      return 'close';
    }
    switch (node[0]) {
      case 'num': return 'digit';
      case 'name': return node[1].length === 1 ? 'letter' : 'word';
      case 'pow': return 'sup';
      case '*': return ends(node[node.length - 1], factorBracketed(node[node.length - 1], node.length - 2));
      case '-': return node.length === 2 ? ends(node[1], negationBracketed(node[1])) : '-';
      default: return node[0];
    }
  }

  function joined(left, right) {
    return ['letter', 'open', 'root'].indexOf(right) >= 0 && ['digit', 'letter', 'close', 'sup'].indexOf(left) >= 0;
  }

  function mathsSign(text) {
    return make('span', 'mx-op', text);
  }

  function mathsGroup(node, bracketed, flat) { // a node, in brackets when it must be
    var built = mathsNode(node, flat);
    if (!bracketed) {
      return built;
    }
    var group = make('span', 'mx-g');
    group.append(make('span', 'mx-b', '('), built, make('span', 'mx-b', ')'));
    return group;
  }

  // An expression's elements, from the checked tree only. ``flat``: its fractions and roots inline, as
  // board.ask_frames.maths_text writes them (a/b, √(…), the index raised before the sign) - a line too narrow for them.
  function mathsNode(node, flat) {
    var head = node[0], args = node.slice(1), box;
    if (head === 'num') {
      return make('span', 'mx-n', node[1]);
    }
    if (head === 'name') {
      return make('span', 'mx-v', node[1]);
    }
    if (head === '()') {
      return mathsGroup(args[0], true, flat);
    }
    box = make('span', 'mx-x');
    if (head === 'or' || head === '=') {
      args.forEach(function (arg, index) {
        if (index) {
          box.appendChild(mathsSign(head === 'or' ? ' or ' : ' = '));
        }
        box.appendChild(mathsGroup(arg, prec(arg) <= (head === 'or' ? 0 : 1), flat));
      });
    } else if (head === '+') {
      box.appendChild(mathsGroup(args[0], prec(args[0]) <= 1, flat));
      args.slice(1).forEach(function (arg) {
        if (negative(arg)) {
          var shown = positive(arg);
          box.append(mathsSign(' ' + MINUS + ' '), mathsGroup(shown, arg[0] === '-' && negationBracketed(shown), flat));
        } else {
          box.append(mathsSign(' + '), mathsGroup(arg, prec(arg) <= 1, flat));
        }
      });
    } else if (head === '-' && args.length === 1) {
      box.append(mathsSign(MINUS), mathsGroup(args[0], negationBracketed(args[0]), flat));
    } else if (head === '-') {
      box.append(mathsGroup(args[0], prec(args[0]) <= 1, flat), mathsSign(' ' + MINUS + ' '),
                 mathsGroup(args[1], negationBracketed(args[1]), flat));
    } else if (head === '*') {
      args.forEach(function (arg, index) {
        var bracketed = factorBracketed(arg, index);
        if (index) {
          var before = args[index - 1];
          if (!joined(ends(before, factorBracketed(before, index - 1)), starts(arg, bracketed))) {
            box.appendChild(mathsSign(' × '));
          }
        }
        box.appendChild(mathsGroup(arg, bracketed, flat));
      });
    } else if (head === '/') {                 // a fraction that divides, inline: "6 ÷ (1/2)" (stacked: no brackets)
      box.append(mathsGroup(args[0], prec(args[0]) <= 2, flat), mathsSign(' ÷ '),
                 mathsGroup(args[1], prec(args[1]) <= 3 || negative(args[1]) || (flat && args[1][0] === 'frac'), flat));
    } else if (head === 'frac' && flat) {
      box.append(mathsGroup(args[0], !atom(args[0]), true), mathsSign('/'), mathsGroup(args[1], !atom(args[1]), true));
    } else if (head === 'frac') {
      box = make('span', 'mx-frac');
      var over = make('span', 'mx-top'), under = make('span', 'mx-bot');
      over.appendChild(mathsNode(args[0], false));
      under.appendChild(mathsNode(args[1], false));
      box.append(over, under);
    } else if (head === 'pow') {
      var power = make('span', 'mx-sup');
      power.appendChild(mathsNode(args[1], flat));
      box.append(mathsGroup(args[0], !atom(args[0]), flat), power);
    } else if (flat) {                         // root, inline: its index raised, the sign, the radicand in brackets
      if (args.length === 2) {
        var raised = make('span', 'mx-sup');
        raised.appendChild(mathsNode(args[1], true));
        box.appendChild(raised);
      }
      box.append(make('span', 'mx-sign', '√'), mathsGroup(args[0], !atom(args[0]), true));
    } else {                                   // root: its index (when it has one), the sign, the radicand under its bar
      box = make('span', 'mx-root');
      if (args.length === 2) {
        var index = make('span', 'mx-idx');
        index.appendChild(mathsNode(args[1], false));
        box.appendChild(index);
      }
      var radicand = make('span', 'mx-rad');
      radicand.appendChild(mathsNode(args[0], false));
      box.append(make('span', 'mx-sign', '√'), radicand);
    }
    return box;
  }

  function placePicture(rec) {                // a picture frame's slot (above its caption), else after the body
    if (!rec.picture) {
      return;
    }
    var slot = rec.body.querySelector('.pic-slot');
    if (slot) {
      slot.appendChild(rec.picture);
    } else {
      rec.body.after(rec.picture);
    }
  }

  function token(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function drop(why) {
    dropped[why] = (dropped[why] || 0) + 1;
    try {
      console.warn('board: a message was dropped');   // the app counts it and never keeps the words
    } catch (ignored) {
      // nothing to do
    }
    return false;
  }

  function post(kind, payload) {
    if (!bridge) {
      return;
    }
    try {
      bridge.post(kind, JSON.stringify(payload || {}));
    } catch (ignored) {
      // the app is going away
    }
  }

  function after(animation, done) {
    animation.finished.then(done, done);
  }

  function onDesk() {                          // the desk's board (the bar, the strip, parking): not parts 3 and 4's page
    return document.body.classList.contains('has-bar');
  }

  function placeIn(parent, nodes) {           // ``parent`` holds exactly ``nodes`` in order; a node in place never moves
    var cursor = parent.firstChild;
    nodes.forEach(function (node) {
      if (node === cursor) {
        cursor = cursor.nextSibling;
      } else {
        parent.insertBefore(node, cursor);
      }
    });
    while (cursor) {
      var next = cursor.nextSibling;
      parent.removeChild(cursor);
      cursor = next;
    }
  }

  // ---- a frame ------------------------------------------------------------------------------------------------------

  function build(id) {
    var art = make('article', 'frame');
    var rec = {id: id, el: art, kind: '', data: null, pinned: false, closed: false, picture: null,
               closedTimer: 0, drawTimer: 0, outlineTimer: 0, lapTimer: 0, noteTimer: 0, group: '', fact: '',
               closedRow: null, hover: false, held: false,
               sat: false, expanded: false, cleared: false, away: false, paired: '', mates: null, ix: null,
               ixGlyph: null, ixKind: '', fold: false, fx: false, rev: 0, nat: null, booting: false, wantBoot: false,
               folding: false};
    records.set(art, rec);
    art.tabIndex = 0;
    art.setAttribute('aria-labelledby', 'title-' + id);
    // A double click opens it big (part 5c), as Enter does; never on its own controls, and it selects no words.
    art.addEventListener('mousedown', function (event) {
      if (event.detail > 1) {
        event.preventDefault();
      }
    });
    art.addEventListener('dblclick', function (event) {
      if ((event.target.closest && event.target.closest('button')) || rec.sat || rec.closed || !current(rec)) {
        return;
      }
      askOpen(id);
    });
    art.appendChild(border('fx-outline'));
    ['tl', 'tr', 'bl', 'br'].forEach(function (corner) {
      art.appendChild(make('span', 'fx-tick ' + corner));
      art.appendChild(make('span', 'fx-bracket ' + corner));
    });
    art.appendChild(border('fx-light'));
    var skeleton = make('div', 'fx-skeleton');
    skeleton.append(make('i'), make('i'), make('i'));
    art.appendChild(skeleton);

    var head = make('div', 'f-head');
    rec.glyph = glyph('read-all', 'f-glyph');
    rec.heading = make('h2', 'f-title t-frame-title');
    rec.heading.id = 'title-' + id;
    rec.tag = make('span', 'f-tag t-badge', WORDS.changed);
    rec.pinMark = glyph('pin', 'f-pinned');
    rec.meta = make('span', 'f-meta t-badge');
    rec.note = make('span', 'f-note t-badge');  // the 7th pin's "6 pins at most": in the meta's place for 4 s
    rec.note.setAttribute('role', 'status');
    var controls = make('div', 'f-ctl');
    rec.pinButton = button('f-icon', WORDS.pin, function () { togglePin(rec); });
    rec.pinButton.appendChild(glyph('pin'));
    var openBig = button('f-icon', WORDS.openBig, function () { askOpen(id); });
    openBig.appendChild(glyph('expand'));
    var closer = button('f-icon', WORDS.close, function () { close(rec); });
    closer.appendChild(glyph('close'));
    rec.closer = closer;                       // (part 5B: named for its frame's kind once it has one - fill)
    controls.append(rec.pinButton, openBig, closer);
    head.append(rec.glyph, rec.heading, rec.tag, rec.pinMark, rec.meta, rec.note, controls);
    art.appendChild(head);

    rec.body = make('div', 'f-body');
    art.appendChild(rec.body);

    // The amber chip opens its card on Approvals (the native one) and does nothing else: a click never even moves the
    // focus (Enter and Space on it, from the keyboard, press it as any button).
    rec.wait = button('f-wait', '', function () { post('go_approvals', {id: id}); });
    rec.wait.addEventListener('mousedown', function (event) { event.preventDefault(); });
    rec.waitWords = make('span', 'f-words');
    rec.wait.append(glyph('diamond', 'f-dia', true), rec.waitWords, glyph('chevron', 'f-chev'),
                    make('span', 'f-key t-kbd', WORDS.approvalsKey));
    art.appendChild(rec.wait);

    var keys = make('div', 'f-keys t-badge');
    keys.append(make('span', '', WORDS.keysFirst), make('span', 'mid', WORDS.dot), make('span', '', WORDS.keysSecond));
    art.appendChild(keys);

    var closedRow = make('div', 'f-closed');
    rec.closedWhat = make('span', 'f-what t-body-sm');
    rec.bringBack = button('f-act', '', function () { bringBack(rec); });
    rec.bringBack.textContent = WORDS.bringBack;
    closedRow.append(glyph('close'), rec.closedWhat, rec.bringBack);
    art.appendChild(closedRow);
    rec.closedRow = closedRow;                 // the owner on it (the pointer, the focus) holds its Bring back
    closedRow.addEventListener('pointerenter', function () {
      rec.hover = true;
      checkHold(rec);
    });
    closedRow.addEventListener('pointerleave', function () {
      rec.hover = false;
      checkHold(rec);
    });
    closedRow.addEventListener('focusin', function () { checkHold(rec); });
    closedRow.addEventListener('focusout', function () {
      setTimeout(function () { checkHold(rec); }, 0);   // (the focus is between two elements now)
    });

    // The satellite (DESIGN-SPEC 3.3): an older answer's unpinned frame as one 48 px row - its glyph in a 30 px
    // square, its title and one fact - that a click or Enter expands in place.
    rec.satButton = button('f-sat', '', function () { expand(rec); });
    rec.satButton.tabIndex = -1;
    rec.satButton.setAttribute('aria-expanded', 'false');
    rec.satGlyphBox = make('span', 's-glyph');
    rec.satGlyph = glyph('read-all');
    rec.satGlyphBox.appendChild(rec.satGlyph);
    rec.satTitle = make('span', 's-title');
    rec.satFact = make('span', 's-fact t-badge');
    rec.satFactWords = make('span', 's-words');
    rec.satNote = make('span', 's-note');      // the 7th pin's note, in the fact's place while folded
    rec.satFact.append(glyph('diamond', 's-dia', true), rec.satFactWords, rec.satNote);
    // Its name is its own words plus the page's ", show it in full": named by reference, so no attribute ever holds
    // a word of the data (the final review's ship-gate 2).
    rec.satTitle.id = 'sat-t-' + id;
    rec.satFactWords.id = 'sat-f-' + id;
    rec.satNote.id = 'sat-n-' + id;
    var showMore = make('span', '', WORDS.showMore);
    showMore.id = 'sat-m-' + id;
    showMore.hidden = true;
    rec.satButton.appendChild(showMore);
    rec.satButton.setAttribute('aria-labelledby', ['sat-t-', 'sat-f-', 'sat-n-', 'sat-m-'].map(function (part) {
      return part + id;
    }).join(' '));
    rec.satButton.append(rec.satGlyphBox, rec.satTitle, rec.satFact);
    art.appendChild(rec.satButton);
    updatePinned(rec, false);
    return rec;
  }

  function makeBody(message, big) {            // ``big``: open big's body (a to-do frame then draws its whole list)
    var body = make('div', 'f-body');
    if (message.status === 'ok') {
      KINDS[message.kind](body, message, big);
      return body;
    }
    KINDS[message.kind](make('div'), message);  // the kind's data is checked all the same
    if (message.status === 'failed') {
      // Its warning and why. Try again only when the app says one can work ("retry": a page picture that failed for
      // a passing reason, not tried again yet): its one press asks the app to take that same page again, and the app
      // sends the frame back ("Opening...", then the picture or the reason). Any other failure has no button.
      var row = make('div', 'f-fail');
      row.append(glyph('warning'), make('p', 'f-words t-body-sm', message.status_text));
      body.append(row);
      if (message.retry === true) {
        var again = button('f-act alert f-retry', '', function () {
          again.disabled = true;               // one press: the app answers with the frame again
          post('retry', {id: message.id});
        });
        again.append(glyph('replay'), make('span', '', WORDS.tryAgain));
        body.appendChild(again);
      }
    } else {
      var empty = make('div', 'f-empty');
      var column = make('div');
      column.appendChild(make('p', 'f-words t-body-sm', message.status_text));
      if (message.status_meta) {
        column.appendChild(make('span', 'f-checked t-badge', message.status_meta));
      }
      empty.append(make('span', 'f-ring'), column);
      body.appendChild(empty);
    }
    return body;
  }

  function bootClock(body) {                   // ms the body's draw-in has run (its CSS animation's clock); null: none
    var list = typeof body.getAnimations === 'function' ? body.getAnimations() : [];
    return list.length && list[0].currentTime !== null ? Number(list[0].currentTime) : null;
  }

  function joinBoot(body, ran) {                // a body made while the frame boots: its animations (the rise, its bars)
    if (typeof body.getAnimations !== 'function') {      // were all started with the frame's boot class, so they take
      return;                                  // its clock and go on from where the old body was, not from the start
    }
    body.getAnimations({subtree: true}).forEach(function (animation) {
      animation.currentTime = ran;
    });
  }

  // The day frame a minute later (the Now group): the same events, the clock and the horizon moved. Its body is NOT replaced: the
  // rows take their new states in place and the now-line, a zero-height positioned line between two rows, slides to its new place
  // on transform (it is put in its place at once, drawn where it was, then let go to slide: FLIP; board.css has the transition,
  // --k scales it, motion off has none). False: not the same day (an event, a title or the count changed) - the caller replaces it.
  function dayRows(table) {
    return Array.prototype.filter.call(table.children, function (node) { return !node.classList.contains('cal-now'); });
  }

  function sameDay(old, fresh) {
    var table = old.querySelector('.cal-rows'), next = fresh.querySelector('.cal-rows');
    var strip = !!old.querySelector('.cal-strip');
    if (!table !== !next || (!table && !strip) || strip !== !!fresh.querySelector('.cal-strip')
        || old.childElementCount !== fresh.childElementCount) {
      return false;
    }
    if (!table) {
      return true;                             // the strip alone (a day with no row): patchDay moves its clock
    }
    var rows = dayRows(table), later = dayRows(next);
    if (rows.length !== later.length || !table.querySelector('.cal-now') !== !next.querySelector('.cal-now')) {
      return false;
    }
    return rows.every(function (row, index) {
      var other = later[index];
      if (row.tagName !== other.tagName || row.classList.contains('cal-row') !== other.classList.contains('cal-row')) {
        return false;
      }
      return !row.classList.contains('cal-row')
        || (row.firstChild.textContent === other.firstChild.textContent
            && row.children[1].textContent === other.children[1].textContent);       // the same time and title: the same event
    });
  }

  function alike(a, b, skip) {                 // the same element tree (tags, classes, places, words), compared node by node
    var left = Array.prototype.filter.call(a.childNodes, function (node) { return !(skip && node.nodeType === 1 && skip(node)); });
    var right = Array.prototype.filter.call(b.childNodes, function (node) { return !(skip && node.nodeType === 1 && skip(node)); });
    if (a.tagName !== b.tagName || a.className !== b.className || a.getAttribute('style') !== b.getAttribute('style')
        || left.length !== right.length) {
      return false;
    }
    return left.every(function (node, index) {
      var other = right[index];
      return node.nodeType === 3 ? other.nodeType === 3 && node.data === other.data
        : other.nodeType === 1 && alike(node, other, skip);
    });
  }

  function stripClock(node) {                  // the parts of the Today strip that move with the clock: the hatch and the now mark
    return node.classList.contains('cal-past') || node.classList.contains('cal-now-mark');
  }

  function patchStrip(was, now) {              // the strip a minute later: only the clock's parts move; any other change replaces it
    var buttons = Array.prototype.slice.call(was.querySelectorAll('button'));
    var held = buttons.indexOf(document.activeElement);
    if (!alike(was, now, stripClock)) {
      was.replaceWith(now);
      if (held >= 0) {                         // the keyboard stays on the same button
        var again = now.querySelectorAll('button')[held];
        if (again && again.className === buttons[held].className) {
          again.focus({preventScroll: true});
        }
      }
      return;
    }
    var plot = was.querySelector('.cal-plot'), fresh = now.querySelector('.cal-plot');
    Array.prototype.slice.call(plot.children).filter(stripClock).forEach(function (node) { node.remove(); });
    Array.prototype.slice.call(fresh.children).filter(stripClock).forEach(function (node) { plot.appendChild(node); });
    fitStrip(was);
  }

  function patchDay(old, fresh) {
    if (!sameDay(old, fresh)) {
      return false;
    }
    var table = old.querySelector('.cal-rows'), next = fresh.querySelector('.cal-rows');
    var wasStrip = old.querySelector('.cal-strip'), nowStrip = fresh.querySelector('.cal-strip');
    if (wasStrip && nowStrip) {
      patchStrip(wasStrip, nowStrip);
    }
    ['.cal-bar', '.cal-hours'].forEach(function (selector) {      // the day bar and its hours (the next event, the now tick)
      var was = old.querySelector(selector), now = fresh.querySelector(selector);
      if (was && now && !alike(was, now)) {
        was.replaceWith(now);
      }
    });
    if (!table) {
      return true;
    }
    var rows = dayRows(table), later = dayRows(next);
    rows.forEach(function (row, index) {
      var other = later[index];
      row.className = other.className;                           // its state (past, now, next ...)
      if (row.classList.contains('cal-row')) {
        row.children[2].textContent = other.children[2].textContent;   // "in 12 min" counts down in place
      } else {
        row.textContent = other.textContent;
      }
    });
    var line = table.querySelector('.cal-now'), mark = next.querySelector('.cal-now');
    if (line && mark) {
      line.firstChild.textContent = mark.firstChild.textContent;   // the pill: the clock
      var slot = rows[later.indexOf(mark.nextElementSibling)] || null;   // the row it goes before (none: after the last)
      if (line.nextElementSibling !== slot) {
        var from = line.getBoundingClientRect().top;
        table.insertBefore(line, slot);
        var by = from - line.getBoundingClientRect().top;
        if (K > 0 && by !== 0 && !document.hidden) {             // where it was, then released: the transition slides it
          line.style.transition = 'none';
          line.style.transform = 'translateY(' + by.toFixed(2) + 'px)';
          void line.offsetWidth;
          line.style.transition = '';
          line.style.transform = '';
        }
      }
    }
    return true;
  }

  function fill(rec, message, body) {
    var tops = rec.kind === 'todos' && message.kind === 'todos' && !rec.booting ? todoTops(rec.body) : null;
    var sameKind = rec.kind === message.kind;
    if (!sameKind) {
      var name = GLYPHS[message.kind] || 'read-all';
      var mark = glyph(name, 'f-glyph');
      rec.glyph.replaceWith(mark);
      rec.glyph = mark;
      var satMark = glyph(name);
      rec.satGlyph.replaceWith(satMark);
      rec.satGlyph = satMark;
      rec.kind = message.kind;
      // part 5B: "Close Table frame" - the page's own word for the kind, never a word of the data (the window's
      // own close is "Close Jarvis")
      rec.closer.setAttribute('aria-label', WORDS.close + ' ' + (KIND_WORDS[message.kind] || KIND_WORDS.text)
        + WORDS.frameWord);
    }
    rec.heading.textContent = message.title;
    rec.meta.textContent = message.meta;
    var drawn = rec.booting ? bootClock(rec.body) : null;   // filled again while it draws in: how far its rise has run
    if (sameKind && message.kind === 'calendar' && message.status === 'ok' && !rec.booting && rec.data
        && rec.data.status === 'ok' && patchDay(rec.body, body)) {
      body = rec.body;                         // the day went on in place (the now-line slides): nothing replaced
    } else {
      var held = boxFocus(rec.body);
      var heldSetting = settingFocus(rec.body);
      var heldRow = followupFocus(rec.body);
      rec.body.replaceWith(body);
      rec.body = body;
      if (held) {
        refocusBox(body, held);                // the owner's keyboard stays on the box it pressed (Space again un-ticks)
      }
      if (heldSetting) {
        refocusSetting(body, heldSetting);     // ... and on a settings box or button
      }
      if (heldRow && !refocusFollowup(body, heldRow)) {
        rec.el.focus({preventScroll: true});   // no follow-up row is left: the frame has it (never <body>)
      }
      if (drawn !== null) {
        joinBoot(body, drawn);                 // the new body takes the old one's place in the draw-in: never blank
      }
    }
    if (tops) {
      slideTodos(body, tops);                  // a to-do row the app moved glides there (none while motion is off)
    }
    placePicture(rec);                         // an update in place keeps the frame's picture
    rec.waitWords.textContent = message.waits;
    var asks = (message.kind === 'briefing' && message.body.style === 'questions')   // the quick questions: amber
      || settingAsks(message);                 // a settings card that asks or is being made: amber too
    rec.el.classList.toggle('waits', message.waits !== '' || message.kind === 'approvals' || asks);   // what waits: amber
    rec.el.classList.toggle('needs', message.kind === 'approvals' || asks);      // (its chip is its own button: no chip)
    rec.el.classList.toggle('failed', message.status === 'failed');
    rec.el.classList.toggle('empty', message.status === 'empty');
    rec.closedWhat.replaceChildren(document.createTextNode(WORDS.closed), make('b', '', message.title));
    rec.fact = message.fact === undefined ? '' : message.fact;
    rec.satTitle.textContent = message.title;
    rec.satFactWords.textContent = rec.fact;
    updatePinned(rec, message.pinned);
    rec.data = message;
    rec.rev += 1;                              // (the canvas measures it again)
    if (rec.ix) {
      labelIndex(rec);
    }
  }

  function differs(before, now) {
    return JSON.stringify([before.title, before.meta, before.body, before.status, before.status_text])
      !== JSON.stringify([now.title, now.meta, now.body, now.status, now.status_text]);
  }

  function validFrame(message) {
    return onlyKeys(message, FRAME_FIELDS)
      && typeof message.id === 'string' && ID.test(message.id)
      && typeof message.kind === 'string' && message.kind in KINDS
      && words(message.title, CAPS.title) && words(message.meta, CAPS.meta)
      && words(message.status_text, CAPS.status_text) && words(message.status_meta, CAPS.status_meta)
      && words(message.waits, CAPS.waits) && STATUSES.indexOf(message.status) >= 0
      && typeof message.changed === 'boolean' && typeof message.pinned === 'boolean'
      && typeof message.closed === 'boolean'
      && (message.fact === undefined || words(message.fact, CAPS.meta))     // a satellite's fact: a meta's length
      && (message.retry === undefined || message.retry === false
          || (message.retry === true && message.status === 'failed'))      // Try again: a failed frame's only
      && (message.group === undefined || (typeof message.group === 'string' && groups.has(message.group)))
      && !!message.body && typeof message.body === 'object' && !Array.isArray(message.body);
  }

  // ---- groups: one answer each, the newest on top (DESIGN-SPEC 3.1, 3.5) ----------------------------------------

  function makeGroup(id) {
    var section = make('section', 'group');
    section.setAttribute('aria-labelledby', 'group-' + id);
    var head = make('div', 'g-head');
    head.id = 'group-' + id;
    var rule = make('i', 'g-rule');
    rule.setAttribute('aria-hidden', 'true');
    var group = {id: id, el: section, time: make('span', 'g-time t-badge'), topic: make('span', 'g-topic'),
                 list: make('div', 'g-frames'), order: [], older: false, parked: false, seen: false, rest: false,
                 rule: make('i', 'ix-rule')};
    group.rule.setAttribute('aria-hidden', 'true');
    sections.set(section, group);
    head.append(group.time, group.topic, rule);
    section.append(head, group.list);
    return group;
  }

  function arrange(group) {                    // the group's frames in its order (a frame not in it stays at the end)
    var cursor = group.list.firstChild;
    group.order.forEach(function (id) {
      var rec = frames.get(id);
      if (!rec || rec.group !== group.id) {
        return;
      }
      if (rec.el === cursor) {
        cursor = cursor.nextSibling;
      } else {
        group.list.insertBefore(rec.el, cursor);
      }
    });
  }

  function placeFrame(rec, groupId) {          // a new frame: at its group's end, else at the board's
    var group = groupId ? groups.get(groupId) : null;
    if (group) {
      rec.group = group.id;
      group.list.appendChild(rec.el);
      arrange(group);
    } else {
      root.appendChild(rec.el);
    }
  }

  function groupOf(rec) {
    return rec.group ? groups.get(rec.group) || null : null;
  }

  function parked(rec) {                       // its answer waits out of sight (the pill), the board as it was
    var group = groupOf(rec);
    return !!(group && group.parked);
  }

  function current(rec) {                      // a frame (or a group) the board still has
    return !!rec && (rec.list ? groups.get(rec.id) === rec : frames.get(rec.id) === rec);
  }

  function boardFrames() {                     // the frames shown, in board order (every group's, top to bottom); never
    return Array.prototype.filter.call(root.querySelectorAll('.frame'), function (node) {   // one whose group has
      var rec = records.get(node);                                                         // left (its frames go next)
      return current(rec) && !rec.closed && !rec.away && !parked(rec) && !(rec.group && !groups.has(rec.group));
    }).map(function (node) { return records.get(node); });
  }

  function target(rec) {                       // what takes the keyboard focus for a frame (a satellite: its row)
    return rec.sat ? rec.satButton : rec.el;
  }

  // ---- the board's arrangement: satellites, what is out of sight, pairs, the strip ---------------------------------

  function refresh() {
    if (!root) {
      return;
    }
    var hadFocus = document.activeElement;
    var heldBy = hadFocus && hadFocus.closest ? hadFocus.closest('.frame') : null;
    frames.forEach(function (rec) {
      var group = groupOf(rec);
      rec.away = rec.cleared || (filter === 'pinned' && !rec.pinned);
      rec.sat = canvas ? (rec.fold && !rec.closed && (rec.sat || !rec.booting))   // the canvas: by room (packCanvas);
                                                                                  // an open one folds after its boot
        : (!!group && group.older && !rec.pinned && !rec.expanded && !rec.closed);
      rec.el.classList.toggle('away', rec.away && !rec.folding);
      rec.el.classList.toggle('sat', rec.sat);
      rec.el.tabIndex = rec.sat || rec.closed ? -1 : 0;
      rec.satButton.tabIndex = rec.sat ? 0 : -1;
    });
    pairUp();
    groups.forEach(function (group) {
      var shown = !group.parked && Array.prototype.some.call(group.list.children, function (node) {
        var rec = records.get(node);
        return current(rec) && !rec.away;
      });
      group.el.classList.toggle('parked', group.parked);
      group.el.classList.toggle('hollow', !group.parked && !shown);
      if (shown && !group.seen) {
        group.seen = true;
        makeRoom(group);
      }
    });
    var held = heldBy ? records.get(heldBy) : null;
    if (current(held) && !held.away && !held.closed) {  // a frame that folded or unfolded keeps the focus
      var want = target(held);
      var active = document.activeElement;
      if (active !== want && (active === held.el || active === held.satButton || held.sat)) {
        want.focus({preventScroll: true});
      }
    }
    syncBar();
    syncCleared();
    syncPill();
    buildStrip();
    if (focusOwed) {                           // the keyboard owed to the board since big ended with nothing on it
      var owed = document.activeElement;
      if (owed && owed !== document.body) {
        focusOwed = false;                     // it went somewhere meanwhile
      } else if (document.hasFocus()) {
        focusOwed = !focusBoard();
      }
    }
    scheduleView();
    scheduleLayout();
    scheduleMaths();
    schedulePack('');                          // the canvas: what changed is placed (never moves what stays)
  }

  function pairUp() {                          // small kinds side by side: two from a 500 px area, three from 756 (2.3)
    var across = root.classList.contains('trios') ? 3 : root.classList.contains('pairs') ? 2 : 1;
    frames.forEach(function (rec) {
      rec.paired = '';
      rec.mates = null;
    });
    groups.forEach(function (group) {
      var run = [];
      function rowUp() {                       // adjacent small kinds, at most ``across`` a row; one alone stays full
        while (run.length) {
          var row = run.splice(0, Math.min(across, run.length));
          if (row.length > 1) {
            row.forEach(function (rec, index) {
              rec.paired = 'abc'.charAt(index);
              rec.mates = row;
            });
          }
        }
      }
      Array.prototype.forEach.call(group.list.children, function (node) {
        var rec = records.get(node);
        if (!current(rec) || rec.away) {
          return;                              // out of sight: it neither joins a row nor breaks one
        }
        if (across > 1 && SMALL_KINDS.indexOf(rec.kind) >= 0 && !rec.sat && !rec.closed) {
          run.push(rec);
        } else {
          rowUp();
        }
      });
      rowUp();
    });
    frames.forEach(function (rec) {
      var size = rec.mates ? rec.mates.length : 0;
      rec.el.classList.toggle('pair-a', size === 2 && rec.paired === 'a');
      rec.el.classList.toggle('pair-b', size === 2 && rec.paired === 'b');
      rec.el.classList.toggle('trio', size === 3);
    });
  }

  function measureWidth(boxWidth) {            // the frames area's width: pairs from 500 px, three across from 756
    if (!root || (big && boxWidth === undefined)) {
      return;                                  // open big: the board under the card keeps the layout it had (it is
    }                                          // measured again once the view is its own size)
    var style = getComputedStyle(root);
    var outer = boxWidth === undefined ? root.clientWidth : boxWidth - (window.innerWidth - root.clientWidth);
    var width = outer - parseFloat(style.paddingLeft || '0') - parseFloat(style.paddingRight || '0');
    var pairs = width >= PAIRS_FROM, trios = width >= TRIOS_FROM;
    if (pairs !== root.classList.contains('pairs') || trios !== root.classList.contains('trios')) {
      root.classList.toggle('pairs', pairs);
      root.classList.toggle('trios', trios);
      refresh();
    }
  }

  function makeRoom(group) {                   // a group arrives: room made for it, 220 ms expo-out (5)
    if (K === 0 || !group.el.animate || !onDesk()) {
      return;
    }
    var el = group.el;
    el.classList.add('making');                // no room yet while the answer's frames come in: nothing jumps
    setTimeout(function () {
      var height = el.scrollHeight;
      el.classList.remove('making');
      if (!height || !el.isConnected) {
        return;
      }
      el.classList.add('sizing');
      after(el.animate([{height: '0px'}, {height: height + 'px'}], {duration: ROOM_MS * K, easing: easeOut}),
            function () {
              el.classList.remove('sizing');
              scheduleView();
              scheduleLayout();                // the frames moved: the cue line's other end follows
            });
    }, ROOM_WAIT_MS);
  }

  // ---- motion -------------------------------------------------------------------------------------------------------

  function setMotion(level) {
    motion = level;
    var html = document.documentElement;
    html.classList.remove('motion-lively', 'motion-calm', 'motion-off');
    html.classList.add('motion-' + level);
    K = MOTIONS[level];                        // the app decides (holo.motion_level: "off" while Windows' animations are off);
                                               // the page never asks Chromium, so CSS --k and this K cannot disagree
    if (canvas) {                              // the orb's own moves: calm slower, off still
      orbMotionChanged();
    }
    if (meetScreen && meetScreen.data) {       // the MEETING screen's bars and stopwatch run only with motion on
      syncTimers(meetScreen);
    }
  }

  function syncHidden() {                      // the page is not drawn (view hidden, window hidden or minimized): no loop runs
    document.documentElement.classList.toggle('page-hidden', document.hidden);   // (board.css takes its endless animations off)
  }

  function landed(rec, step) {                 // the board's sounds (part 5c): the app hears a frame land, then settle
    if (current(rec) && onDesk()) {
      post('landed', {id: rec.id, step: step});
    }
  }

  function arrive(rec) {                       // the outline traces, the ticks snap on, the content comes in
    if (canvas) {
      rec.wantBoot = true;                     // the canvas: it boots once it has its place (packCanvas)
      schedulePack('full');
      return;
    }
    var index = batch;
    batch += 1;
    clearTimeout(batchTimer);
    batchTimer = setTimeout(function () { batch = 0; }, BATCH_MS);
    if (K === 0 || index >= MAX_ANIMATED) {
      landed(rec, 'done');                     // filled at once
      return;
    }
    rec.el.style.setProperty('--i', String(index));
    rec.el.classList.add('arriving');
    clearTimeout(rec.drawTimer);
    clearTimeout(rec.outlineTimer);
    rec.outlineTimer = setTimeout(function () { landed(rec, 'outline'); }, (index * STAGGER_MS + OUTLINE_MS) * K);
    rec.drawTimer = setTimeout(function () {
      rec.el.classList.remove('arriving');
      rec.el.style.removeProperty('--i');
      if (rec.ix) {
        rec.ix.classList.remove('arr');
      }
      scheduleLayout();
      landed(rec, 'done');
    }, (index * STAGGER_MS + DRAW_MS) * K + 50);
  }

  function lap(rec) {                          // one light round the border, then CHANGED stays
    var el = rec.el;
    if (el.classList.contains('lap')) {
      return;                                  // one is running (a refill meanwhile): it is not cut - it finishes, and
    }                                          // its end shows CHANGED as the frame says by then
    clearTimeout(rec.lapTimer);
    if (motion !== 'lively' || K === 0) {
      el.classList.add('changed');             // calm: the badge only; off: the end state
      return;
    }
    if (!rec.lapListener) {
      rec.lapListener = function (event) {     // the light ends with its animation, not with a timer that can run ahead
        if ((event.animationName === 'changed-light' || event.animationName === 'lap') && el.classList.contains('lap')) {
          endLap(rec);
        }
      };
      el.addEventListener('animationend', rec.lapListener);
    }
    el.classList.remove('changed');
    void el.getBoundingClientRect();
    el.classList.add('lap');
    rec.lapTimer = setTimeout(function () {    // (the animation did not play - the page hidden: the end is the same)
      endLap(rec);
    }, LAP_MS * K + 600);
  }

  function endLap(rec) {
    var el = rec.el;
    clearTimeout(rec.lapTimer);
    el.classList.remove('lap');
    el.classList.toggle('changed', !!(rec.data && rec.data.changed));
    if (canvas && rec.fold && !rec.sat && !rec.closed) {
      schedulePack('');                        // it folds now if its place is a tile's (it waited out its light)
    }
  }

  function resize(el, from, done) {            // close / bring back / expand: fade 160 ms, height 200 ms
    if (canvas && K > 0 && el.animate) {       // the canvas: its cell keeps its size - the fade alone
      after(el.animate([{opacity: 0.25}, {opacity: 1}], {duration: FADE_MS * K, easing: easeOut}), function () {
        if (done) {
          done();
        }
      });
      return;
    }
    if (K === 0 || !el.animate) {
      if (done) {
        done();
      }
      return;
    }
    var to = el.getBoundingClientRect().height;
    el.classList.add('sizing');
    el.animate([{opacity: 0.25}, {opacity: 1}], {duration: FADE_MS * K, easing: easeOut});
    after(el.animate([{height: from + 'px'}, {height: to + 'px'}], {duration: HEIGHT_MS * K, easing: easeOut}),
          function () {
            el.classList.remove('sizing');
            scheduleView();
            scheduleLayout();                  // the frames below moved: the cue line's other end follows
            if (done) {
              done();
            }
          });
  }

  // ---- what the owner does on a frame ---------------------------------------------------------------------------------

  function updatePinned(rec, on) {
    rec.pinned = !!on;
    rec.el.classList.toggle('pinned', rec.pinned);
    rec.pinButton.classList.toggle('on', rec.pinned);
    rec.pinButton.setAttribute('aria-label', rec.pinned ? WORDS.unpin : WORDS.pin);
    rec.pinButton.setAttribute('aria-pressed', rec.pinned ? 'true' : 'false');
  }

  function pinnedCount() {
    var count = 0;
    frames.forEach(function (rec) {
      count += rec.pinned ? 1 : 0;
    });
    return count;
  }

  function note(rec, text) {                  // a few words in the meta's place for NOTE_MS (the 7th pin's why)
    clearTimeout(rec.noteTimer);
    rec.note.textContent = text;
    rec.satNote.textContent = text;
    rec.el.classList.add('noted');
    rec.noteTimer = setTimeout(function () {
      rec.el.classList.remove('noted');
      rec.note.textContent = '';
      rec.satNote.textContent = '';
    }, NOTE_MS);
  }

  function togglePin(rec) {
    if (!rec.pinned && pinnedCount() >= MAX_PINS) {
      note(rec, WORDS.pinsFull);               // never a 7th: the frame says why, and stays as it is
      return;
    }
    var from = rec.el.getBoundingClientRect().height;
    var wasSat = rec.sat;
    updatePinned(rec, !rec.pinned);
    post('pin', {id: rec.id, on: rec.pinned});
    refresh();
    if (wasSat && !rec.sat) {
      resize(rec.el, from);                    // a pinned satellite stays full
    }
  }

  // Bring back is offered CLOSED_MS; the app takes the frame away then (it is the source of truth). The keyboard on
  // its Bring back moves to the frame itself first (the same frame: no focus or reading report, no scroll): hidden,
  // the button would drop it to <body>, and the app's remove (which hands a leaving frame's keyboard to a staying one)
  // comes a few ms later.
  function armClosed(rec) {
    var el = rec.el;
    clearTimeout(rec.closedTimer);
    rec.closedTimer = setTimeout(function () {
      if (el.contains(document.activeElement)) {
        el.focus({preventScroll: true});
      }
      el.classList.add('expired');
    }, CLOSED_MS);
  }

  // The owner is on a closed frame's row: the pointer over it, or the keyboard focus in it while the page has the
  // focus. Then its Bring back stays (its CLOSED_MS waits) and the app is told (hold on: its removal waits too); once
  // the row has neither, both start their 8 s again (hold off; board.feed.CLOSE_S is the app's same 8 s).
  function onClosedRow(rec) {
    var active = document.activeElement;
    return rec.hover || (document.hasFocus() && !!active && !!rec.closedRow && rec.closedRow.contains(active));
  }

  function checkHold(rec) {
    if (!rec.closed || rec.el.classList.contains('expired') || frames.get(rec.id) !== rec) {
      rec.held = false;                        // (brought back, gone, or its Bring back already hidden)
      return;
    }
    var held = onClosedRow(rec);
    if (held === rec.held) {
      return;
    }
    rec.held = held;
    if (held) {
      clearTimeout(rec.closedTimer);
    } else {
      armClosed(rec);
    }
    post('hold', {id: rec.id, on: held});
  }

  function watchHolds() {                      // the window losing the focus lets a focused row go (and back: holds)
    ['blur', 'focus'].forEach(function (name) {
      window.addEventListener(name, function () {
        setTimeout(function () { frames.forEach(checkHold); }, 0);
      });
    });
  }

  function setClosed(rec, closed, byOwner) {
    var el = rec.el;
    var from = el.getBoundingClientRect().height;
    var hadFocus = el.contains(document.activeElement);
    clearTimeout(rec.closedTimer);
    rec.closed = closed;
    rec.held = false;
    if (!closed) {
      rec.hover = false;
    }
    el.classList.toggle('closed', closed);
    el.classList.remove('expired');
    if (closed) {
      armClosed(rec);
    }
    refresh();
    if (closed) {
      if (hadFocus) {
        rec.bringBack.focus();
      }
    } else if (byOwner) {
      target(rec).focus();
    }
    if (byOwner) {
      resize(el, from);
    }
  }

  function close(rec) {
    if (!rec.closed) {
      post('close', {id: rec.id});             // first: its row's hold (Bring back takes the focus) comes after it
      setClosed(rec, true, true);
    }
  }

  function bringBack(rec) {
    if (rec.closed) {
      setClosed(rec, false, true);
      post('bring_back', {id: rec.id});
    }
  }

  function expand(rec) {                       // a satellite unfolds in place (the focus goes with it)
    if (!rec.sat) {
      return;
    }
    var from = rec.el.getBoundingClientRect().height;
    rec.expanded = true;
    rec.satButton.setAttribute('aria-expanded', 'true');
    refresh();
    resize(rec.el, from);
  }

  function release(rec) {                      // the frame is no longer the board's (its element may stay a moment)
    if (frames.get(rec.id) === rec) {
      frames.delete(rec.id);
    }
    clearTimeout(rec.closedTimer);
    rec.held = false;
    clearTimeout(rec.drawTimer);
    clearTimeout(rec.outlineTimer);
    clearTimeout(rec.lapTimer);
    clearTimeout(rec.noteTimer);
    if (lit === rec.id) {
      lit = '';
      litCue = false;
      root.classList.remove('has-lit');
      fadeStub();
    }
    if (big && big.id === rec.id) {
      shrink(false);                           // its frame left the board: back at once (nothing to go back to)
    }
    if (focused === rec.id) {
      focused = '';
    }
  }

  function forget(rec, animate) {              // the frame leaves the board
    release(rec);
    var el = rec.el;
    if (!animate || K === 0 || !el.animate || rec.away || parked(rec)) {
      el.remove();
      refresh();
      return;
    }
    if (canvas) {                              // the canvas: it fades in its cell (the others stay where they are)
      el.classList.add('folding');
      after(el.animate([{opacity: 1, transform: 'none'}, {opacity: 0, transform: 'scale(0.97)'}],
                       {duration: FADE_MS * K, easing: easeOut, fill: 'forwards'}), function () {
        el.remove();
        refresh();
      });
      refresh();
      return;
    }
    var height = el.getBoundingClientRect().height;
    el.classList.add('sizing');
    after(el.animate([{opacity: 1}, {opacity: 0}], {duration: FADE_MS * K, easing: easeOut, fill: 'forwards'}),
          function () {
            var gone = {height: '0px', paddingTop: '0px', paddingBottom: '0px', borderTopWidth: '0px',
                        borderBottomWidth: '0px', marginTop: '-12px'};
            after(el.animate([{height: height + 'px'}, gone], {duration: HEIGHT_MS * K, easing: easeOut, fill: 'forwards'}),
                  function () {
                    el.remove();
                    refresh();
                  });
          });
    refresh();
  }

  // ---- the keyboard (DESIGN-SPEC 3.6) -----------------------------------------------------------------------------

  function rows() {                            // the frames shown as rows: a pair or three across is one row (Left / Right)
    var found = [];
    boardFrames().forEach(function (rec) {
      var last = found[found.length - 1];
      if (rec.mates && rec.mates[0] !== rec && last && last[0] === rec.mates[0]) {
        last.push(rec);
      } else {
        found.push([rec]);
      }
    });
    return found;
  }

  function goTo(rec) {
    if (!rec) {
      return;
    }
    var node = target(rec);
    node.focus({preventScroll: true});
    if (!canvas) {                             // (the canvas never scrolls)
      node.scrollIntoView({block: 'nearest', behavior: K === 0 ? 'auto' : 'smooth'});
    }
  }

  function move(rec, key) {
    if (canvas) {
      goTo(nextOnCanvas(rec, key));            // the canvas: by where the frames are on the screen
      return;
    }
    var all = rows();
    var at = -1, column = 0;
    all.forEach(function (row, index) {
      var found = row.indexOf(rec);
      if (found >= 0) {
        at = index;
        column = found;
      }
    });
    if (at < 0) {
      return;
    }
    var row = all[at];
    if (key === 'ArrowLeft' || key === 'ArrowRight') {
      goTo(row[column + (key === 'ArrowRight' ? 1 : -1)]);
    } else if (key === 'Home' || key === 'End') {
      var edge = key === 'Home' ? all[0] : all[all.length - 1];
      goTo(edge && edge[0]);
    } else {
      var next = all[at + (key === 'ArrowDown' ? 1 : -1)];
      goTo(next && next[Math.min(column, next.length - 1)]);
    }
  }

  var MOVES = ['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight', 'Home', 'End'];
  var BIG_KEYS = ['ArrowDown', 'ArrowUp', 'PageDown', 'PageUp', ' ', 'Home', 'End'];   // open big's body scrolls

  function onKey(event) {
    if (event.ctrlKey || event.altKey || event.metaKey) {
      return;
    }
    document.documentElement.classList.add('keys');   // the keyboard's own focus shows (as :focus-visible)
    if (event.key === 'Escape' && tdPop) {
      closeTdPop(true);                        // Later's or Schedule's popover first (the focus goes back to its button)
      event.preventDefault();
      return;
    }
    if (!inCanvasChrome(event.target)) {
      signOfReading();                         // (a key on one of the canvas's corner buttons is not the board's)
    }
    var key = event.key;
    if (key === 'Escape' && canvas && canvas.menu && !canvas.menu.hidden) {
      toggleMore(false);                       // part 5B: Esc closes More's list first
      canvas.more.focus({preventScroll: true});
      event.preventDefault();
      return;
    }
    if (big && (big.state === 'wait' || big.state === 'open')) {
      if (key === 'Escape') {
        shrink(true);                          // Esc leaves open big first (the board again; the next Esc: the ask bar)
        event.preventDefault();
      } else if (key === 'Tab') {
        cardTab(event.shiftKey);               // the focus stays in the big frame (the board under it is inert)
        event.preventDefault();
      } else if (BIG_KEYS.indexOf(key) >= 0
                 && !(key === ' ' && event.target.closest && event.target.closest('button'))) {
        scrollBig(key, event.shiftKey);        // its body scrolls (a control of it keeps its own Space)
        event.preventDefault();
      }
      return;                                  // the board's own keys wait under the big frame
    }
    if (key === 'Escape') {
      post('focus_out', {to: 'ask'});        // Esc with nothing big: back to the ask bar
      event.preventDefault();
      return;
    }
    var node = event.target;
    if (stripParts && stripParts.list.contains(node)) {
      stripKey(event);
      return;
    }
    var frameEl = node && node.closest ? node.closest('.frame') : null;
    var rec = frameEl ? records.get(frameEl) : null;
    if (!current(rec) || rec.closed || (node !== rec.el && node !== rec.satButton)) {
      return;                                  // a control inside a frame keeps its own keys
    }
    if (key === 'Enter') {
      if (node === rec.satButton) {
        return;                                // a satellite's row is a button: Enter presses it (it expands)
      }
      askOpen(rec.id);                         // part 5c opens it big
    } else if (key === 'p' || key === 'P') {
      togglePin(rec);
    } else if (key === 'Delete') {
      close(rec);
    } else if (MOVES.indexOf(key) >= 0) {
      move(rec, key);
    } else {
      return;
    }
    event.preventDefault();
  }

  function onFocusIn(event) {
    var node = event.target && event.target.closest ? event.target.closest('.frame') : null;
    var rec = node ? records.get(node) : null;
    if (rec && rec.id !== focused && frames.get(rec.id) === rec) {
      focused = rec.id;
      post('focus', {id: rec.id});
    }
  }

  function onFocusOut(event) {
    if (!root.contains(event.relatedTarget)) {
      focused = '';
    }
  }

  // ---- the owner at the board: the app parks a new answer while it is read (DESIGN-SPEC 3.5) ----------------------

  function sendReading(sign) {
    if (!onDesk()) {
      return;
    }
    var now = Date.now();
    var state = (reading.pointer ? 'p' : '-') + (reading.focus ? 'f' : '-');
    if (state === reading.sent && (!sign || now - reading.sentAt < READING_MS)) {
      return;
    }
    reading.sent = state;
    reading.sentAt = now;
    post('reading', {pointer: reading.pointer, focus: reading.focus});
  }

  function signOfReading() {
    sendReading(true);
  }

  function pageFocused() {
    return document.hasFocus() && !!document.activeElement && document.activeElement !== document.body;
  }

  function watchReading() {
    var html = document.documentElement;
    html.addEventListener('mouseenter', function () {
      if (canvas) {
        return;                                // the canvas is the whole window: the board's own box says so
      }
      reading.pointer = true;
      sendReading(true);
    });
    html.addEventListener('mouseleave', function () {
      reading.pointer = false;
      sendReading(true);
    });
    document.addEventListener('focusin', function (event) {
      reading.focus = !inCanvasChrome(event.target);
      sendReading(false);
    });
    document.addEventListener('focusout', function () {
      setTimeout(function () {
        reading.focus = pageFocused() && !inCanvasChrome(document.activeElement);
        sendReading(false);
      }, 0);
    });
    window.addEventListener('blur', function () {
      reading.focus = false;
      sendReading(false);
    });
    document.addEventListener('wheel', function (event) {
      if (!canvas || overBoard(event)) {
        signOfReading();
      }
    }, {passive: true, capture: true});
    document.addEventListener('pointerdown', function (event) {
      html.classList.remove('keys');           // a press: no keyboard focus ring until the next key
      if (!canvas || overBoard(event)) {
        signOfReading();
      }
    }, {passive: true, capture: true});
  }

  // ---- the bar's All | Pinned and Clear, the cleared row, the pill ----------------------------------------------------

  function setFilter(which) {
    if (which === filter) {
      return;
    }
    filter = which;
    refresh();
    root.scrollTo({top: 0});
    schedulePack('full');
    syncCanvasBoard();
  }

  function syncBar() {
    if (!barParts) {
      return;
    }
    var clearable = false;
    frames.forEach(function (rec) {
      clearable = clearable || (!rec.pinned && !rec.cleared && !parked(rec));
    });
    barParts.all.classList.toggle('on', filter === 'all');
    barParts.all.setAttribute('aria-pressed', filter === 'all' ? 'true' : 'false');
    barParts.pinned.classList.toggle('on', filter === 'pinned');
    barParts.pinned.setAttribute('aria-pressed', filter === 'pinned' ? 'true' : 'false');
    barParts.pinned.disabled = barPinned === 0 && filter !== 'pinned';
    barParts.clear.disabled = !clearable;
  }

  function makeCleared() {                     // the board's first row: "Board cleared · 8 FRAMES · Bring back"
    var row = make('div', 'cleared-row');
    row.setAttribute('role', 'status');
    var count = make('span', 'cr-count t-badge');
    var back = button('f-act', WORDS.bringBackCleared, function () { post('restore', {}); });
    back.textContent = WORDS.bringBack;
    row.append(glyph('board'), make('span', 'cr-words', WORDS.boardCleared), count, back);
    return {el: row, count: count, back: back};
  }

  function syncCleared() {
    if (!clearedRow) {
      return;
    }
    var count = 0;
    frames.forEach(function (rec) {
      count += rec.cleared ? 1 : 0;
    });
    clearedRow.count.textContent = count + (count === 1 ? WORDS.frame : WORDS.frames);
    clearedRow.el.classList.toggle('shown', count > 0);
  }

  function syncPill() {
    if (!stripParts) {
      return;
    }
    var any = false;
    groups.forEach(function (group) {
      any = any || group.parked;
    });
    var pill = stripParts.pill, shown = any && onDesk();
    if (shown && !pill.classList.contains('shown') && K > 0) {
      pill.classList.add('arriving');          // its fade in, dropped once over (entranceOver)
    }
    pill.classList.toggle('shown', shown);
    if (!shown) {
      pill.classList.remove('arriving');
    }
  }

  function entranceOver(event) {               // the desk's or the pill's entrance is over: it is dropped, since an
    if (event.animationName === 'desk-in') {   // animation left on the board, the bar or the pill - even one over -
      document.documentElement.classList.remove('desk-in');   // outranks open big's dim on their opacity: the dim
    } else if (event.animationName === 'show' && stripParts && event.target === stripParts.pill) {   // jumped there,
      stripParts.pill.classList.remove('arriving');            // or eased a frame behind the frame's growth
    }
  }

  // ---- the index strip, "N more below" and the fades (DESIGN-SPEC 3.1) ----------------------------------------------

  function makeStrip() {
    var nav = make('nav', '');
    nav.id = 'strip';
    nav.setAttribute('aria-label', WORDS.strip);
    var stripList = make('div', 's-list');
    var brace = make('span', 'ix-brace');
    brace.setAttribute('aria-hidden', 'true');
    stripList.appendChild(brace);
    nav.appendChild(stripList);
    var moreBelow = make('div', 't-badge');
    moreBelow.id = 'more';
    moreBelow.setAttribute('aria-hidden', 'true');    // the strip says the same to a screen reader
    var moreWords = make('span', '');
    moreBelow.append(glyph('chevron', 'more-chev'), moreWords);
    var pill = make('div', '');
    pill.id = 'pill';
    var pillButton = button('pill-btn', WORDS.showNew, function () { post('show_new', {}); });
    pillButton.append(glyph('send-arrow'), make('span', 'pill-words', WORDS.newAbove),
                      make('span', 'pill-show', WORDS.show));
    pill.appendChild(pillButton);
    document.body.append(nav, moreBelow, pill);
    return {nav: nav, list: stripList, brace: brace, more: moreBelow, moreWords: moreWords, pill: pill,
            pillButton: pillButton, roving: null};
  }

  function labelIndex(rec) {
    // Its name: the page's own words (new answer, the kind) + the frame's own title element + "waits on you", named by
    // reference, so no attribute ever holds a word of the data (the final review's ship-gate 2).
    if (!rec.ixLead) {
      rec.ixLead = make('span', '');
      rec.ixLead.id = 'ix-k-' + rec.id;
      rec.ixLead.hidden = true;
      rec.ixTail = make('span', '');
      rec.ixTail.id = 'ix-w-' + rec.id;
      rec.ixTail.hidden = true;
      rec.ix.append(rec.ixLead, rec.ixTail);
      rec.ix.setAttribute('aria-labelledby', 'ix-k-' + rec.id + ' title-' + rec.id + ' ix-w-' + rec.id);
    }
    rec.ixLead.textContent = (parked(rec) ? WORDS.newAnswer : '') + (KIND_WORDS[rec.kind] || KIND_WORDS.text) + ':';
    rec.ixTail.textContent = rec.data && rec.data.waits ? WORDS.waitsOnYou : '';
    if (rec.ixKind !== rec.kind) {             // the kind's glyph (the diamond pip after it stays)
      var fresh = glyph(GLYPHS[rec.kind] || 'read-all');
      if (rec.ixGlyph) {
        rec.ixGlyph.replaceWith(fresh);
      } else {
        rec.ix.insertBefore(fresh, rec.ix.firstChild);
      }
      rec.ixGlyph = fresh;
      rec.ixKind = rec.kind;
    }
  }

  function indexButton(rec) {
    if (!rec.ix) {
      rec.ix = button('ix', '', function (event) { onIndex(rec, event.detail === 0); });
      rec.ix.tabIndex = -1;
      rec.ix.appendChild(glyph('diamond', 'ix-pip', true));
      labelIndex(rec);
    }
    return rec.ix;
  }

  function onIndex(rec, byKeys) {             // a click scrolls to that frame (the keyboard's Enter also focuses it)
    if (!current(rec)) {
      return;
    }
    if (parked(rec)) {
      post('show_new', {});                    // the parked answer's dashed entry: Show
      return;
    }
    root.scrollTo({top: Math.max(0, rec.el.offsetTop - IN_VIEW_TOP), behavior: K === 0 ? 'auto' : 'smooth'});
    if (byKeys) {
      target(rec).focus({preventScroll: true});
    }
  }

  function buildStrip() {
    if (!stripParts) {
      return;
    }
    var nodes = [];
    var waiting = [];
    groups.forEach(function (group) {          // the parked answers' dashed entries on top, then a rule
      if (group.parked) {
        waiting.push(group);
      }
    });
    waiting.reverse().forEach(function (group) {
      Array.prototype.forEach.call(group.list.children, function (node) {
        var rec = records.get(node);
        if (current(rec)) {
          var ix = indexButton(rec);
          ix.className = 'ix arr parked' + (rec.data && rec.data.waits ? ' wait' : '');
          labelIndex(rec);
          nodes.push(ix);
        }
      });
    });
    if (nodes.length) {
      nodes.push(waiting[0].rule);
    }
    var first = true;
    Array.prototype.forEach.call(root.children, function (section) {
      var group = sections.get(section);
      if (!group || !current(group) || group.parked) {
        return;
      }
      var members = [];
      Array.prototype.forEach.call(group.list.children, function (node) {
        var rec = records.get(node);
        if (current(rec) && !rec.away && !rec.closed) {
          var ix = indexButton(rec);
          var keep = ix.classList.contains('in') ? ' in' : '';
          ix.className = 'ix' + keep + (rec.data && rec.data.waits ? ' wait' : '')
            + (rec.el.classList.contains('arriving') ? ' arr' : '');
          labelIndex(rec);
          members.push(ix);
        }
      });
      if (!members.length) {
        return;
      }
      if (!first) {
        nodes.push(group.rule);
      }
      first = false;
      nodes = nodes.concat(members);
    });
    nodes.push(stripParts.brace);
    placeIn(stripParts.list, nodes);
  }

  function scheduleView() {
    if (viewTimer) {
      return;
    }
    viewTimer = setTimeout(updateView, VIEW_MS);
  }

  function updateView() {                      // what is in view: the strip's brace, "N more below", the top fade
    clearTimeout(viewTimer);
    viewTimer = 0;
    if (!root || !stripParts) {
      return;
    }
    var desk = onDesk();
    root.classList.toggle('scrolled', root.scrollTop > 0);
    var box = root.getBoundingClientRect();
    var top = box.top + IN_VIEW_TOP, end = box.bottom - IN_VIEW_END, edge = box.bottom - EDGE;
    var below = 0, first = null, last = null;
    boardFrames().forEach(function (rec) {
      var place = rec.el.getBoundingClientRect();
      var seen = place.height > 0 && place.top < end && place.bottom > top;
      if (rec.ix) {
        rec.ix.classList.toggle('in', seen);
        if (seen) {
          first = first || rec.ix;
          last = rec.ix;
        }
      }
      if (place.height > 0 && place.bottom > edge) {
        below += 1;                            // not fully in view (inside the last 16 px or past it)
      }
    });
    stripParts.moreWords.textContent = below + WORDS.moreBelow;
    stripParts.more.classList.toggle('shown', desk && below > 0);
    var brace = stripParts.brace;
    if (first && first.parentNode === stripParts.list) {
      brace.style.setProperty('top', (first.offsetTop - 2) + 'px');
      brace.style.setProperty('height', (last.offsetTop + last.offsetHeight - first.offsetTop + 4) + 'px');
      brace.classList.add('shown');
      var list = stripParts.list;              // the brace stays in sight when the strip itself scrolls
      if (first.offsetTop - 4 < list.scrollTop) {
        list.scrollTop = Math.max(0, first.offsetTop - 4);
      } else if (last.offsetTop + last.offsetHeight + 4 > list.scrollTop + list.clientHeight) {
        list.scrollTop = Math.min(first.offsetTop - 4, last.offsetTop + last.offsetHeight + 4 - list.clientHeight);
      }
    } else {
      brace.classList.remove('shown');
    }
    rove(first);
    placeStub();
  }

  function stripButtons() {
    return Array.prototype.filter.call(stripParts.list.querySelectorAll('.ix'), function (node) {
      return node.parentNode === stripParts.list;
    });
  }

  function rove(preferred) {                   // one stop in the strip for Tab: the button in view (or the focused one)
    var all = stripButtons();
    var keep = all.indexOf(document.activeElement) >= 0 ? document.activeElement : null;
    var stop = keep || (preferred && all.indexOf(preferred) >= 0 ? preferred : all[0]) || null;
    all.forEach(function (node) {
      node.tabIndex = node === stop ? 0 : -1;
    });
    stripParts.roving = stop;
  }

  function stripKey(event) {
    var all = stripButtons();
    var at = all.indexOf(event.target);
    if (at < 0) {
      return;
    }
    var key = event.key, next = null;
    if (key === 'ArrowDown' || key === 'ArrowRight') {
      next = all[Math.min(all.length - 1, at + 1)];
    } else if (key === 'ArrowUp' || key === 'ArrowLeft') {
      next = all[Math.max(0, at - 1)];
    } else if (key === 'Home') {
      next = all[0];
    } else if (key === 'End') {
      next = all[all.length - 1];
    } else {
      return;                                  // Enter and Space press the button: it shows its frame
    }
    event.preventDefault();
    all.forEach(function (node) {
      node.tabIndex = node === next ? 0 : -1;
    });
    next.focus();
  }

  // ---- where the frames are (for the cue line) ------------------------------------------------------------------------

  function sendLayout() {
    lastLayout = Date.now();
    var places = [];
    frames.forEach(function (rec) {
      var box = rec.el.getBoundingClientRect();
      places.push({id: rec.id, top: Math.round(box.top), height: Math.round(box.height)});
    });
    post('layout', {frames: places.slice(0, MAX_FRAMES), scrolling: scrolling});
  }

  function scheduleLayout() {
    if (layoutTimer || !bridge) {
      return;
    }
    layoutTimer = setTimeout(function () {
      layoutTimer = 0;
      sendLayout();
    }, Math.max(0, LAYOUT_MS - (Date.now() - lastLayout)));
  }

  function onScroll() {
    if (!scrolling) {
      scrolling = true;
      scheduleLayout();
      placeStub();                             // the cue line hides while the board scrolls ...
    }
    scheduleView();
    clearTimeout(scrollTimer);
    scrollTimer = setTimeout(function () {
      scrolling = false;
      scheduleLayout();
      placeStub();                             // ... and is back 150 ms after it stops, without the draw-in
    }, SCROLL_END_MS);
  }

  // ---- the lit frame's cue line: its last 15 px, from the view's left edge to the frame (DESIGN-SPEC 8) -------------

  function cueY(rec) {                         // where the cue line meets the frame: desk_cue.anchor's whole numbers
    var box = root.getBoundingClientRect(), place = rec.el.getBoundingClientRect();
    var top = Math.round(place.top);
    var low = Math.max(top, Math.round(box.top));
    var high = Math.min(top + Math.round(place.height), Math.round(box.bottom));
    return high - low < MIN_SEEN ? null : Math.floor((low + high) / 2);
  }

  function fadeStub() {                        // 400 ms after its sentence (calm x1.6; off: at once)
    var gone = stub;
    stub = null;
    if (!gone) {
      return;
    }
    gone.el.classList.remove('drawing');
    if (K === 0 || gone.el.classList.contains('away')) {
      gone.el.remove();
      return;
    }
    gone.el.classList.add('leaving');
    setTimeout(function () { gone.el.remove(); }, CUE_FADE_MS * K + 40);
  }

  function showStub(rec, draw) {               // drawn in after the native part (lively), at once otherwise
    if (stub && stub.id !== rec.id) {
      fadeStub();
    }
    if (!stub) {
      var el = make('div', 'cue-stub');
      el.setAttribute('aria-hidden', 'true');
      el.append(make('i', 'cs-line'), make('i', 'cs-dot'));
      document.body.appendChild(el);
      stub = {el: el, id: rec.id};
      el.classList.toggle('drawing', !!draw && motion === 'lively' && K > 0);
    }
    placeStub();
  }

  function placeStub() {                       // from the frame's own place, so it never lags; away while scrolling
    if (!stub) {
      return;
    }
    var rec = frames.get(stub.id);
    var y = rec && litCue && lit === stub.id && !rec.away && !rec.closed && !parked(rec) ? cueY(rec) : null;
    var away = scrolling || y === null || !!big;
    stub.el.classList.toggle('away', away);
    if (away) {
      stub.el.classList.remove('drawing');     // it comes back without the draw-in
      return;
    }
    var dot = Math.max(DOT_GAP, Math.round(rec.el.getBoundingClientRect().left) - DOT_GAP);
    stub.el.classList.toggle('amber', rec.el.classList.contains('waits'));
    stub.el.style.setProperty('--y', y + 'px');
    stub.el.style.setProperty('--dot', dot + 'px');
  }

  // ---- the app's messages -----------------------------------------------------------------------------------------------

  var HANDLERS = Object.create(null);

  HANDLERS.frame = function (message) {
    if (message && message.kind === 'code') {
      return codeFrame(message);               // the CODE screen: a layer of its own, never a frame on the board
    }
    if (message && message.kind === 'meeting') {
      return meetingFrame(message);            // the MEETING screen: the same, a layer of its own
    }
    if (message && message.kind === 'week') {
      return weekFrame(message);               // the CALENDAR screen: the same, a layer of its own
    }
    if (!validFrame(message)) {
      return drop('shape');
    }
    var rec = frames.get(message.id);
    if (!rec && frames.size >= MAX_FRAMES) {
      return drop('full');
    }
    if (rec && holdTodos(rec, message)) {
      return true;                             // a to-do frame while the owner's tick plays: it comes right after
    }
    var mine = !!rec && ownTicks(rec.data, message);
    var body = makeBody(message);              // throws on data its kind can't show: nothing changes
    if (rec) {
      rec.todoHold = null;                     // (what was held is older than this one)
    }
    if (mine) {
      message.changed = false;                 // the owner's own tick is no change to light up
    }
    var before = rec ? rec.data : null;
    if (!rec) {
      rec = build(message.id);
      frames.set(message.id, rec);
      if (canvas) {
        rec.el.classList.add('unplaced');      // the canvas: out of sight until it has its place
      }
      placeFrame(rec, message.group || '');
    }
    fill(rec, message, body);
    settleTicks(message);
    if (!before) {
      if (!parked(rec)) {
        arrive(rec);                           // a parked answer's frames draw in when it lands
      }
      rec.el.classList.toggle('changed', message.changed);
    } else if (message.changed && (!before.changed || differs(before, message))) {
      lap(rec);
    } else if (!rec.el.classList.contains('lap')) {
      rec.el.classList.toggle('changed', message.changed);
    }
    if (message.closed !== rec.closed) {
      setClosed(rec, message.closed, false);
    }
    if (lit === message.id) {
      rec.el.classList.add('lit');
    }
    if (big && big.id === message.id && big.card && big.state === 'open') {
      fillCard(big.card, rec);                 // the big frame shows what its frame says now
    }
    refresh();
    return true;
  };

  // The frame Jarvis speaks of (part 5c, DESIGN-SPEC 3.4): its brackets close from 10 px out and its ground lights;
  // "cue": the app draws the cue line's native part to it, so the page draws the stub (drawn in for a new lit frame,
  // at once when the cue comes back for the same one). One thing bright at a time: an arriving frame traces in
  // LINE_FOCUS meanwhile.
  HANDLERS.lit = function (message) {
    if (!onlyKeys(message, ['type', 'id', 'cue']) || typeof message.id !== 'string'
        || (message.id !== '' && !ID.test(message.id))
        || (message.cue !== undefined && typeof message.cue !== 'boolean')) {
      return drop('shape');
    }
    var rec = message.id ? frames.get(message.id) || null : null;
    var same = !!rec && lit === message.id;
    if (!same) {
      var old = frames.get(lit);
      if (old) {
        old.el.classList.remove('lit');
      }
      lit = rec ? message.id : '';
      if (rec) {
        rec.el.classList.add('lit');
      }
      root.classList.toggle('has-lit', !!rec);
      fadeStub();
    }
    litCue = !!rec && message.cue === true;
    if (litCue) {
      showStub(rec, !same);
    } else {
      fadeStub();
    }
    return true;
  };

  HANDLERS.remove = function (message) {
    if (!onlyKeys(message, ['type', 'id']) || typeof message.id !== 'string' || !ID.test(message.id)) {
      return drop('shape');
    }
    if (codeScreen && codeScreen.id === message.id) {
      removeCode();
      return true;
    }
    if (meetScreen && meetScreen.id === message.id) {
      removeMeeting();
      return true;
    }
    if (weekScreen && weekScreen.id === message.id) {
      removeWeek();
      return true;
    }
    var rec = frames.get(message.id);
    if (rec) {
      var hadFocus = rec.el.contains(document.activeElement);
      forget(rec, true);
      if (hadFocus) {
        focusBoard();                          // the focus stays on the board (a closed frame's time was up)
      }
    }
    return true;
  };

  HANDLERS.clear = function (message) {
    if (!onlyKeys(message, ['type'])) {
      return drop('shape');
    }
    Array.from(frames.values()).forEach(function (rec) { forget(rec, false); });
    groups.forEach(function (group) {
      dropHead(group);
      group.el.remove();
      group.rule.remove();
    });
    groups.clear();
    lit = '';
    litCue = false;
    fadeStub();
    filter = 'all';
    root.classList.remove('has-lit');
    refresh();
    return true;
  };

  HANDLERS.group = function (message) {
    if (!onlyKeys(message, ['type', 'id', 'time', 'topic', 'frames', 'older', 'parked', 'below', 'rest'])
        || (message.below !== undefined && typeof message.below !== 'boolean')
        || (message.rest !== undefined && typeof message.rest !== 'boolean') || typeof message.id !== 'string'
        || !ID.test(message.id) || !words(message.time, CAPS.time) || !words(message.topic, CAPS.topic)
        || !list(message.frames, MAX_FRAMES) || typeof message.older !== 'boolean'
        || (message.parked !== undefined && typeof message.parked !== 'boolean')
        || !message.frames.every(function (id) { return typeof id === 'string' && frames.has(id); })) {
      return drop('shape');
    }
    var group = groups.get(message.id);
    var fresh = !group;
    if (!group) {
      if (groups.size >= MAX_GROUPS) {
        return drop('full');
      }
      group = makeGroup(message.id);
      groups.set(message.id, group);
      var under = null;                        // part 3B: "below" - under the groups there are (the resting group)
      if (message.below === true) {
        Array.prototype.forEach.call(root.children, function (node) {
          if (sections.has(node)) {
            under = node;
          }
        });
      }
      root.insertBefore(group.el, under ? under.nextSibling
        : (clearedRow ? clearedRow.el.nextSibling : root.firstChild));   // the newest on top
    }
    var lands = !!(fresh && !under) || !fresh;  // (a group put under the others takes no one's place)
    var wasParked = group.parked;
    var parkedNow = message.parked === true;
    group.time.textContent = message.time;
    group.topic.textContent = message.topic;
    group.el.classList.toggle('older', message.older);
    group.older = message.older;
    group.parked = parkedNow;
    group.rest = message.rest === true;        // the resting group "Now": on the canvas its frames go in even rows
    group.order = message.frames.slice();
    arrange(group);
    if ((fresh && !parkedNow && lands) || (wasParked && !parkedNow)) {
      // A new answer on top (or one that was parked lands): older ones fold again, expanded or not (3.5).
      frames.forEach(function (rec) {
        var owner = groupOf(rec);
        if (owner && owner !== group) {
          rec.expanded = false;
          rec.satButton.setAttribute('aria-expanded', 'false');
        }
      });
    }
    if (wasParked && !parkedNow) {             // it lands: its frames draw in, the board shows it on top
      group.seen = false;
      group.order.forEach(function (id) {
        var rec = frames.get(id);
        if (rec && rec.group === group.id) {
          arrive(rec);
        }
      });
    }
    if ((fresh && !parkedNow && lands) || (wasParked && !parkedNow)) {
      root.scrollTo({top: 0, behavior: K === 0 ? 'auto' : 'smooth'});   // nobody reads: the new answer on top
      schedulePack('full');                    // the canvas: the newest answer's frames take the best places
    } else if (fresh) {
      schedulePack('');                        // under the others: placed where there is room, nothing else moves
    }
    syncHead(group);
    refresh();
    return true;
  };

  HANDLERS.remove_group = function (message) {
    if (!onlyKeys(message, ['type', 'id']) || typeof message.id !== 'string' || !ID.test(message.id)) {
      return drop('shape');
    }
    var group = groups.get(message.id);
    if (!group) {
      return true;
    }
    groups.delete(message.id);
    dropHead(group);
    var before = document.activeElement;       // where the keyboard was (given back below only if this took it)
    var hadFocus = group.el.contains(before);
    Array.from(frames.values()).forEach(function (rec) {     // the whole group leaves, its frames with it
      if (rec.group === group.id) {
        release(rec);
      }
    });
    group.rule.remove();
    var el = group.el;
    el.setAttribute('aria-hidden', 'true');
    el.classList.add('leaving');
    if (K === 0 || !el.animate || group.parked || el.classList.contains('hollow')) {
      el.remove();
    } else {
      after(el.animate([{opacity: 1}, {opacity: 0}], {duration: GROUP_FADE_MS * K, easing: easeOut, fill: 'forwards'}),
            function () { el.remove(); refresh(); });
    }
    refresh();
    // The keyboard never stays with the group leaving, nor on <body> where this left it (its big frame's end dropped
    // it there); a <body> focus the owner made (a click beside the frames) stays as it is - nothing moves, nothing
    // scrolls. Never while the board is inert: big's own end gives the keyboard back (focusBack). Nothing on the board
    // just now: the next frame shown takes it.
    var active = document.activeElement;
    var dropped = (!active || active === document.body) && !!before && before !== document.body;
    if (!root.inert && (hadFocus || el.contains(active) || (dropped && document.hasFocus()))) {
      focusOwed = !focusBoard();
    }
    return true;
  };

  function makeBar() {                         // "Board", the counts, All | Pinned (a filter) and Clear (3.1, 3.5)
    var bar = make('header', 'bar');
    bar.id = 'bar';
    var waits = make('span', 'b-waits t-badge');
    var waitsWords = make('span', '');
    waits.append(glyph('diamond', 'b-dia', true), waitsWords);
    var seg = make('div', 'b-seg');
    seg.setAttribute('role', 'group');
    var all = button('on', '', function () { setFilter('all'); });
    all.textContent = WORDS.all;
    var pinned = button('', '', function () { setFilter('pinned'); });
    pinned.textContent = WORDS.pinned;
    var clear = button('b-clear', WORDS.clearAll, function () { post('clear', {}); });
    clear.textContent = WORDS.clear;
    seg.append(all, pinned);
    var count = make('span', 'b-count t-badge');
    bar.append(make('span', 'b-title', WORDS.board), count, waits, seg, clear);
    document.body.insertBefore(bar, root);
    return {bar: bar, count: count, waits: waits, waitsWords: waitsWords, all: all, pinned: pinned, clear: clear};
  }

  HANDLERS.bar = function (message) {
    if (!onlyKeys(message, ['type', 'frames', 'waits', 'pinned', 'compact'])
        || !whole(message.frames, 0, MAX_FRAMES) || !whole(message.waits, 0, message.frames)
        || !whole(message.pinned, 0, message.frames) || typeof message.compact !== 'boolean') {
      return drop('shape');
    }
    if (!barParts) {
      barParts = makeBar();
    }
    document.body.classList.add('has-bar');
    document.body.classList.toggle('compact', message.compact);
    barParts.count.textContent = message.frames + (message.frames === 1 ? WORDS.frame : WORDS.frames);
    barParts.waits.hidden = message.waits === 0;
    barParts.waitsWords.textContent = message.waits + WORDS.waitsCount;
    barParts.pinned.textContent = message.pinned ? WORDS.pinned + ' ' + message.pinned : WORDS.pinned;
    barPinned = message.pinned;
    barFrames = message.frames;
    syncCanvasBoard();
    if (barPinned === 0 && filter === 'pinned') {
      filter = 'all';                          // nothing pinned any more: the whole board again
      schedulePack('full');
    }
    measureWidth();
    refresh();
    return true;
  };

  HANDLERS.desk = function (message) {
    if (!onlyKeys(message, ['type', 'state']) || DESK_STATES.indexOf(message.state) < 0) {
      return drop('shape');
    }
    var html = document.documentElement;
    html.classList.remove('desk-in');
    deskOn = message.state === 'enter';
    syncCanvasBoard();                           // the canvas: the board's box shows, or is away (folded, empty)
    if (message.state === 'enter') {
      schedulePack('full');
    }
    if (message.state === 'enter' && K > 0 && !canvas) {    // (motion off: there at once, no entrance to drop; the
                                                            // canvas: each frame boots in its own place)
      void html.getBoundingClientRect();         // the fade and slide start again (dropped once over: entranceOver)
      html.classList.add('desk-in');
    }
    measureWidth();
    scheduleView();
    scheduleLayout();
    return true;
  };

  HANDLERS.reveal = function (message) {
    if (!onlyKeys(message, ['type', 'group']) || typeof message.group !== 'string' || !ID.test(message.group)) {
      return drop('shape');
    }
    var group = groups.get(message.group);
    if (!group) {
      return drop('id');
    }
    root.scrollTo({top: Math.max(0, group.el.offsetTop - 6), behavior: K === 0 ? 'auto' : 'smooth'});
    return true;
  };

  HANDLERS.cleared = function (message) {     // what the bar's Clear took away, out of sight; [] none
    if (!onlyKeys(message, ['type', 'frames']) || !knownIds(message.frames, MAX_FRAMES)) {
      return drop('shape');
    }
    var gone = new Set(message.frames);
    var hadFocus = null;
    var taken = [], back = [];
    frames.forEach(function (rec) {
      if (gone.has(rec.id) && rec.el.contains(document.activeElement)) {
        hadFocus = rec;
      }
      if (gone.has(rec.id) !== rec.cleared && !rec.closed && !parked(rec)) {
        (rec.cleared ? back : taken).push(rec);
      }
      rec.cleared = gone.has(rec.id);
    });
    drawIntoOrb(taken);                        // the canvas: each folds to a line the orb draws in ...
    refresh();
    drawOutOfOrb(back);                        // ... and Bring back lets them out again
    schedulePack('full');
    if (hadFocus && clearedRow) {
      clearedRow.back.focus();                 // the focus stays on the board: on Bring back
    }
    return true;
  };

  function focusBoard() {                      // the keyboard focus to the frame in view (else the first one)
    var shown = boardFrames();
    var box = root.getBoundingClientRect();
    var pick = null;
    shown.forEach(function (rec) {
      var place = rec.el.getBoundingClientRect();
      if (!pick && place.height > 0 && place.bottom > box.top + IN_VIEW_TOP && place.top < box.bottom - IN_VIEW_END) {
        pick = rec;
      }
    });
    pick = pick || shown[0] || null;
    if (pick) {
      target(pick).focus({preventScroll: true});
      target(pick).scrollIntoView({block: 'nearest'});
      return true;
    }
    if (clearedRow && clearedRow.el.classList.contains('shown')) {
      clearedRow.back.focus();
      return true;
    }
    if (stripParts && stripParts.pill.classList.contains('shown')) {
      stripParts.pillButton.focus();
      return true;
    }
    return false;
  }

  function focusStrip() {
    if (!stripParts || canvas) {               // (the canvas draws no strip)
      return false;
    }
    updateView();
    var stop = stripParts.roving;
    if (!stop) {
      return false;
    }
    stop.focus();
    return true;
  }

  HANDLERS.focus_part = function (message) {   // F6's cycle: the app moved the window's focus into the page
    if (!onlyKeys(message, ['type', 'part']) || FOCUS_PARTS.indexOf(message.part) < 0) {
      return drop('shape');
    }
    document.documentElement.classList.add('keys');
    if (big && big.card) {
      big.card.focus({preventScroll: true});   // open big: the keyboard is on the big frame (Esc goes back)
      return true;
    }
    var inStrip = !!stripParts && stripParts.nav.contains(document.activeElement);
    var inControls = inCanvasChrome(document.activeElement);
    var part = message.part;
    if (canvas) {                              // the canvas: the board, its strip, the corner buttons, the ask line
      if (part === 'next') {
        part = inControls ? 'ask' : (inStrip ? 'controls' : 'strip');
      } else if (part === 'prev') {
        part = inControls ? 'strip' : (inStrip ? 'board' : 'ask');
      }
      if (part === 'strip' && !focusStrip()) {
        part = message.part === 'prev' ? 'board' : 'controls';
      }
      if (part === 'board' && !focusBoard()) {
        part = message.part === 'prev' ? 'ask' : 'controls';
      }
      if (part === 'controls' && !focusControls()) {
        part = 'ask';
      }
    } else if (part === 'controls') {
      part = 'ask';                            // no canvas: nothing of it to take the keyboard
    } else if (part === 'next') {
      part = inStrip ? 'ask' : 'strip';
    } else if (part === 'prev') {
      part = inStrip ? 'board' : 'conversation';
    }
    if (part === 'strip' && !focusStrip()) {
      part = message.part === 'next' ? 'ask' : 'board';
    }
    if (part === 'board' && !focusBoard()) {
      part = message.part === 'prev' ? 'conversation' : 'ask';
    }
    if (part === 'ask' || part === 'conversation') {
      post('focus_out', {to: part});
    }
    return true;
  };

  HANDLERS.retrace = function (message) {     // Home is shown again: the frames' outlines draw once more (see retrace)
    if (!onlyKeys(message, ['type'])) {
      return drop('shape');
    }
    retrace();
    return true;
  };

  HANDLERS.toast = function (message) {       // the app's line about a Later or Schedule press (board.protocol "toast")
    if (!onlyKeys(message, ['type', 'text', 'undo']) || !words(message.text, CAPS.title) || message.text === ''
        || typeof message.undo !== 'string' || (message.undo !== '' && !UNDO_TOKEN.test(message.undo))) {
      return drop('shape');
    }
    showToast(message.text, message.undo);
    return true;
  };

  HANDLERS.todo_refused = function (message) {   // the app did not take a box's press: the row is as the app last had it
    if (!onlyKeys(message, ['type', 'id', 'key']) || typeof message.id !== 'string' || !ID.test(message.id)
        || !todoKey(message.key)) {
      return drop('shape');
    }
    var rec = frames.get(message.id);
    if (!rec) {
      return true;                             // (the frame has gone since: nothing to put back)
    }
    ticks.delete(message.id + '|' + message.key);
    rec.tickUntil = 0;                         // no animation plays for a press the app turned down
    showTodos(rec);
    return true;
  };

  HANDLERS.motion = function (message) {
    if (!onlyKeys(message, ['type', 'level']) || typeof message.level !== 'string'
        || !Object.prototype.hasOwnProperty.call(MOTIONS, message.level)) {
      return drop('shape');
    }
    setMotion(message.level);
    return true;
  };

  HANDLERS.picture = function (message) {
    if (!onlyKeys(message, ['type', 'id', 'src']) || typeof message.id !== 'string' || !ID.test(message.id)) {
      return drop('shape');
    }
    var src = message.src;
    if (typeof src !== 'string' || src.length > PICTURE_CAP || src.indexOf(PICTURE_PREFIX) !== 0
        || !BASE64.test(src.slice(PICTURE_PREFIX.length))) {
      return drop('picture');
    }
    var rec = frames.get(message.id);
    if (!rec) {
      return drop('id');
    }
    var picture = make('img', 'f-pic');
    picture.alt = '';
    picture.decoding = 'async';
    picture.draggable = false;                 // a picture only: never dragged out, never a link
    picture.src = src;                         // a data: picture the app re-encoded; nothing else loads (img-src data:)
    picture.addEventListener('load', function () {
      scheduleView();
      scheduleLayout();                        // its height came with it: the frames below moved
    });
    if (rec.picture) {
      rec.picture.remove();
    }
    rec.picture = picture;                     // one picture per frame: a new one replaces it
    placePicture(rec);
    if (big && big.id === message.id && big.card && big.state === 'open') {
      fillCard(big.card, rec);                 // the big frame shows its frame's new picture too
    }
    scheduleView();
    scheduleLayout();
    return true;
  };

  // ---- open big (part 5c, DESIGN-SPEC 3.5): the view is wide for a moment, the frame grows to the whole of it ---------

  function jpegUrl(src) {                      // ONE JPEG data: URL within the picture's caps (as Python checks it)
    return typeof src === 'string' && src.length <= PICTURE_CAP && src.indexOf(PICTURE_PREFIX) === 0
      && src.length > PICTURE_PREFIX.length && BASE64.test(src.slice(PICTURE_PREFIX.length));
  }

  HANDLERS.backdrop = function (message) {     // the conversation column, painted where it was while the view is wide
    if (!onlyKeys(message, ['type', 'src'])) {
      return drop('shape');
    }
    if (!jpegUrl(message.src)) {
      return drop('picture');
    }
    if (!backdrop) {
      backdrop = make('img', '');
      backdrop.id = 'backdrop';
      backdrop.alt = '';
      backdrop.draggable = false;
      backdrop.setAttribute('aria-hidden', 'true');
      backdrop.addEventListener('click', function () { shrink(true); });
      document.body.insertBefore(backdrop, document.body.firstChild);
    }
    backdrop.src = message.src;                // a data: picture the app made; nothing else loads (img-src data:)
    return true;
  };

  HANDLERS.big = function (message) {
    var state = message ? message.state : '';
    if (state === 'open') {
      if (!onlyKeys(message, ['type', 'state', 'id', 'x', 'y', 'w', 'h']) || typeof message.id !== 'string'
          || !ID.test(message.id) || !whole(message.x, 0, BIG_LIMIT) || !whole(message.y, 0, BIG_LIMIT)
          || !whole(message.w, 1, BIG_LIMIT) || !whole(message.h, 1, BIG_LIMIT)) {
        return drop('shape');
      }
      var rec = frames.get(message.id);
      if (!rec) {
        return drop('id');
      }
      var box = {x: message.x, y: message.y, w: message.w, h: message.h};
      if (big && big.id === message.id && (big.state === 'wait' || big.state === 'open')) {
        big.box = box;                         // the window was resized while big: the same frame, a new box
        placeBig();
        return true;
      }
      if (big) {
        endBig();
      }
      big = {id: message.id, rec: rec, card: null, state: 'wait', box: box};
      if (!canvas) {
        measureWidth(box.w);                   // the board's own width, as it was before the view went wide (a resize
      }                                        // that came first measured the wide view)
      placeBig();
      return true;
    }
    if (!onlyKeys(message, ['type', 'state', 'id']) || state !== 'close' || typeof message.id !== 'string'
        || (message.id !== '' && !ID.test(message.id))) {
      return drop('shape');
    }
    shrink(false);                             // the app's own reason (its frame left, the desk went): back
    return true;
  };

  function isWide() {                          // the view is as wide as the app made it: the board's box ends at its edge
    if (canvas) {
      return !!big && big.state !== 'shut';    // the canvas: the view is the whole window from the start
    }
    return !!big && big.box.x > 0 && Math.abs(window.innerWidth - (big.box.x + big.box.w)) <= 2;
  }

  function laidOut() {                         // the page shows itself at the view's new size: the app's still goes
    var mine = ++bigTurn;                      // (only while this step is the latest: never a "laid" for an open it
    requestAnimationFrame(function () {        // left, or for a close an open asked after)
      requestAnimationFrame(function () {
        if (mine === bigTurn) {
          post('big', {step: 'laid'});
        }
      });
    });
  }

  function askOpen(id) {                       // Enter, a double click, the Open big button: the app opens it big
    bigTurn += 1;
    post('open', {id: id});
  }

  function underBig(on) {                      // while a frame is big the board under it takes no key, no click and
    [barParts && barParts.bar, root, stripParts && stripParts.nav, stripParts && stripParts.more,   // no focus
     stripParts && stripParts.pill].forEach(function (node) {
      if (node) {
        node.inert = !!on;
      }
    });
    scheduleChrome();                          // part 5B: the top band is all the page's while big (and back after)
  }

  function bigHasFocus() {                     // the keyboard is the big frame's: in its layer, or on nothing while the
    var active = document.activeElement;       // page has it (a click beside it took it there)
    return (!!bigLayer && !!active && bigLayer.contains(active))
      || (document.hasFocus() && (!active || active === document.body));
  }

  function focusBack(rec) {                    // big is over: the keyboard goes back to its frame while the board still
    var node = current(rec) && !rec.away && !parked(rec) ? target(rec) : null;     // has it, else to the board (its
    if (node) {                                                                      // frame in view): never <body>
      node.focus({preventScroll: true});
    }
    if (!node || document.activeElement !== node) {
      focusOwed = !focusBoard();               // (nothing on the board just now: the next frame shown takes it)
    }
  }

  function cardTab(back) {                     // Tab in open big: the big frame, then its own controls, round
    if (!big || !big.card) {
      return;
    }
    var stops = [big.card].concat(Array.prototype.filter.call(big.card.querySelectorAll('button'), function (node) {
      return !node.disabled;
    }));
    var at = stops.indexOf(document.activeElement);
    var next = at < 0 ? stops[back ? stops.length - 1 : 0] : stops[(at + (back ? stops.length - 1 : 1)) % stops.length];
    next.focus({preventScroll: true});
  }

  function placeBig() {                        // on each big message and resize: the board keeps its own box
    var body = document.body;
    var wide = isWide();
    if (wide && !canvas) {
      body.style.setProperty('--bx', big.box.x + 'px');
      body.style.setProperty('--by', big.box.y + 'px');
      body.style.setProperty('--bw', big.box.w + 'px');
      body.style.setProperty('--bh', big.box.h + 'px');
    }
    body.classList.toggle('wide', wide && !canvas);   // (the canvas: the board's box is its own already)
    if (big && big.card && big.card.isConnected) {
      fitBig(big.card, big.rec);               // the card is the view's size: laid out for it again
    }
    if (big && big.state === 'wait' && wide) {
      big.state = 'open';
      grow();
    } else if (big && big.state === 'shut' && !wide) {
      var asked = big.turn !== bigTurn;        // an open asked since its "shut": that open's own "laid" answers the app
      big = null;                              // the app set the geometry back: the board is its own again, measured
      measureWidth();                          // at its real width (it re-flows only when that changed meanwhile)
      if (!asked) {
        laidOut();                             // (this close's "laid" only ever answers this close)
      }
    }
    placeStub();
  }

  function fillCard(card, rec) {               // the big frame: the frame's words at the whole view's size
    var data = rec.data;
    var body;
    try {
      body = makeBody(data, true);
    } catch (error) {
      return;
    }
    var head = make('div', 'f-head');
    var title = make('h2', 'f-title t-frame-title', data.title);
    title.id = 'big-title';
    head.append(glyph(GLYPHS[data.kind] || 'read-all', 'f-glyph'), title,
                make('span', 'f-meta t-badge', data.meta ? data.meta + ' · ' + WORDS.openBigMeta : WORDS.openBigMeta));
    var parts = [head, body];
    if (rec.picture) {
      var picture = make('img', 'f-pic');
      picture.alt = '';
      picture.draggable = false;
      picture.src = rec.picture.src;          // the frame's own data: picture again
      var slot = body.querySelector('.pic-slot');
      if (slot) {
        slot.appendChild(picture);
      } else {
        parts.push(picture);
      }
    }
    if (data.waits) {
      var chip = button('f-wait', '', function () { post('go_approvals', {id: rec.id}); });
      chip.addEventListener('mousedown', function (event) { event.preventDefault(); });
      chip.append(glyph('diamond', 'f-dia', true), make('span', 'f-words', data.waits), glyph('chevron', 'f-chev'),
                  make('span', 'f-key t-kbd', WORDS.approvalsKey));
      parts.push(chip);
    }
    parts.push(make('div', 'f-back t-badge', WORDS.backToBoard));
    card.className = 'frame big-card' + (data.waits || data.kind === 'approvals' || settingAsks(data) ? ' waits' : '') + (data.status === 'failed' ? ' failed' : '')
      + (data.status === 'empty' ? ' empty' : '');
    var inside = card.contains(document.activeElement) && document.activeElement !== card;
    var held = boxFocus(card);
    var heldSetting = settingFocus(card);
    var heldRow = followupFocus(card);
    var oldBody = card.querySelector(':scope > .f-body');
    var scrolled = oldBody ? oldBody.scrollTop : 0;      // the frame again (the app read its list again): the list stays where it was
    card.replaceChildren.apply(card, parts);
    body.addEventListener('scroll', function () { cutCue(body); }, {passive: true});
    if ((held && refocusBox(body, held)) || (heldSetting && refocusSetting(body, heldSetting))
        || (heldRow && refocusFollowup(body, heldRow))) {
      inside = false;                          // a to-do or settings box had it (or a follow-up row): it has it again
    }
    if (inside) {
      card.focus({preventScroll: true});       // a control of it had the focus: it stays in the big frame
    }
    if (card.isConnected) {
      fitBig(card, rec);                       // (a card that grows yet is fitted once it is in the view: grow)
      if (scrolled > 0) {
        body.scrollTop = scrolled;             // (never past the new list's end: the browser stops it there)
        cutCue(body);
      }
    }
  }

  // Open big (DESIGN-SPEC 3.5) lays a typed frame out to fit its card: a table's or maths' big sizes step down
  // (board.css fit-1 to fit-3, the board's own 448 px sizes, never smaller) until its body holds all of it; past that
  // the body scrolls, with its cue (cutCue) and its keys (scrollBig).
  function fitBig(card, rec) {
    var body = card.querySelector(':scope > .f-body');
    if (!body) {
      return;
    }
    var steps = FIT_KINDS.indexOf(rec.data.kind) >= 0 ? FIT_STEPS : 0;
    for (var level = 0; level <= steps; level += 1) {
      for (var step = 1; step <= FIT_STEPS; step += 1) {
        card.classList.toggle('fit-' + step, step === level);
      }
      fitMaths(card, true);
      if (body.scrollHeight <= body.clientHeight) {
        break;
      }
    }
    cutCue(body);
  }

  function cutCue(body) {                      // the cut edge fades while more of the body is out of sight that way
    var more = body.scrollHeight - body.clientHeight;
    body.classList.toggle('cut-start', more > 0 && body.scrollTop > 1);
    body.classList.toggle('cut-end', more > 0 && body.scrollTop < more - 1);
  }

  function scrollBig(key, back) {              // open big's keys (3.6): its body a line, a page or to an end
    var body = big && big.state === 'open' && big.card ? big.card.querySelector(':scope > .f-body') : null;
    if (!body) {
      return;
    }
    var page = Math.max(LINE_PX, body.clientHeight - LINE_PX);
    var by = {ArrowDown: LINE_PX, ArrowUp: -LINE_PX, PageDown: page, PageUp: -page}[key];
    var top = key === 'Home' ? 0 : key === 'End' ? body.scrollHeight
      : body.scrollTop + (by === undefined ? (back ? -page : page) : by);   // Space: a page down, Shift+Space up
    body.scrollTo({top: top, behavior: K === 0 ? 'auto' : 'smooth'});
  }

  function grow() {                            // the frame grows from its rectangle to the whole view (260 ms expo-out)
    var rec = big.rec;
    if (!bigLayer) {
      bigLayer = make('div', '');
      bigLayer.id = 'big';
      var scrim = make('div', 'big-scrim');
      scrim.setAttribute('aria-hidden', 'true');   // a click beside the big frame goes back (Esc says so for keys)
      scrim.addEventListener('click', function () { shrink(true); });
      bigLayer.appendChild(scrim);
    }
    var card = make('article', 'frame big-card');
    card.tabIndex = 0;                         // a stop of its own: a Tab into the view lands on it (never on <body>)
    card.setAttribute('aria-labelledby', 'big-title');
    card.addEventListener('mousedown', function (event) {
      if (event.detail > 1) {
        event.preventDefault();
      }
    });
    card.addEventListener('dblclick', function (event) {
      if (!(event.target.closest && event.target.closest('button'))) {
        shrink(true);
      }
    });
    fillCard(card, rec);
    big.card = card;
    var mine = big;
    // Held until it grows (part 5c fixes, round 2): there, unseen and untouched, nothing dimmed yet - every frame the
    // app's view can show before its growth starts is the board as it was, never the big frame at its full size. On the
    // layer: fillCard rewrites the card's own class.
    bigLayer.classList.add('held');
    bigLayer.appendChild(card);
    document.body.appendChild(bigLayer);
    fitBig(card, rec);                         // at the view's size (held: laid out, not yet seen)
    underBig(true);
    card.focus({preventScroll: true});         // the focus goes with it (the frame under it is inert now)
    var from = rec.el.getBoundingClientRect();
    var start = function () {
      if (big !== mine || mine.state !== 'open' || mine.card !== card) {
        return;                                // gone back (or another frame big) before its picture was ready
      }
      bigLayer.classList.remove('held');       // it grows from here, and the backdrop and the other frames go to 20 %
      document.body.classList.add('dim');      // with it
      laidOut();
      card.focus({preventScroll: true});
      if (K === 0 || !card.animate || from.width < 1 || from.height < 1) {
        return;                                // motion off: there at once
      }
      var room = card.getBoundingClientRect();
      var width = room.width || window.innerWidth, height = room.height || window.innerHeight;
      card.animate([
        {transform: 'translate(' + (from.left - room.left) + 'px, ' + (from.top - room.top) + 'px) scale('
          + (from.width / width) + ', ' + (from.height / height) + ')', opacity: 0.35},
        {opacity: 1, offset: 0.4},
        {transform: 'none', opacity: 1}
      ], {duration: SCALE_MS * K, easing: easeOut});
    };
    var decoded = backdrop && backdrop.decode ? backdrop.decode() : Promise.resolve();
    decoded.then(start, start);
  }

  function shrink(byOwner) {                   // back to the board: the scale-down (220 ms), then the app's geometry
    if (!big || big.state === 'closing' || big.state === 'shut') {
      return;
    }
    var card = big.card, rec = big.rec, mine = big;
    big.state = 'closing';
    bigTurn += 1;                              // its open's "laid", if still to come, is never sent now
    if (byOwner) {
      post('big', {step: 'back'});
    }
    document.body.classList.remove('dim');
    var hadFocus = bigHasFocus();
    var held = !!bigLayer && bigLayer.classList.contains('held');
    var done = function () {
      if (big !== mine) {
        return;
      }
      if (card) {
        card.remove();
      }
      if (bigLayer) {
        bigLayer.remove();                     // its scrim never stays over the board
      }
      underBig(false);
      mine.card = null;
      mine.state = 'shut';
      if (hadFocus) {
        focusBack(rec);
      }
      post('big', {step: 'shut'});
      mine.turn = bigTurn;                     // an open asked after this: the board's "laid" is that open's (placeBig)
      if (!isWide()) {
        placeBig();                            // the view was never wide (or is narrow again already)
      }
    };
    if (!card || K === 0 || !card.animate || !current(rec) || rec.away || rec.closed || held) {
      done();                                  // (held: it never grew, so it goes at once)
      return;
    }
    var to = rec.el.getBoundingClientRect();
    var room = card.getBoundingClientRect();
    var width = room.width || window.innerWidth, height = room.height || window.innerHeight;
    after(card.animate([
      {transform: 'none', opacity: 1},
      {opacity: 1, offset: 0.6},
      {transform: 'translate(' + (to.left - room.left) + 'px, ' + (to.top - room.top) + 'px) scale('
        + (to.width / width) + ', ' + (to.height / height) + ')', opacity: 0}
    ], {duration: UNSCALE_MS * K, easing: easeOut, fill: 'forwards'}), done);
  }

  function endBig() {                          // gone at once (another frame takes its place)
    if (!big) {
      return;
    }
    if (big.card) {
      big.card.remove();
    }
    if (bigLayer) {
      bigLayer.remove();
    }
    document.body.classList.remove('dim');
    underBig(false);
    big = null;
  }

  // ---- the canvas (PLAN-canvas part 1): Home is this page - the orb in three forms and the corners' controls --------
  // The app sends two kinds: "orb" (a state word, a form, two modifiers, quiet hours' dim and two levels) and "canvas"
  // (the corners' words, a count and which of this page's own buttons show). Every element is made here, once, at the
  // first of them; every label is this page's own (CANVAS_WORDS), and a press posts "go" with a word of the list
  // Python accepts (board.protocol.GO_WORDS) - or the board's own "clear" for Clear view. The orb is one 2D canvas
  // drawn here each frame (below: why, and how); its moves between forms are springs and a curve - the turn a
  // little past and back, the rings clicking shut, the curved trip with its trail and bounce. Calm: x1.6 and no
  // overshoot; off: cuts and a short fade, and nothing turns.

  var ORB_STATES = ['idle', 'listening', 'thinking', 'speaking', 'needs', 'waiting'];
  var ORB_FORMS = ['rings', 'badge', 'corner'];
  var CANVAS_TONES = ['holo', 'amber', 'steel'];
  var CANVAS_BUTTONS = ['history', 'board', 'briefing', 'calendar', 'approvals', 'followups', 'meetings', 'agents', 'documents',
                        'code', 'meeting', 'live', 'memory', 'settings', 'desktop', 'minimize', 'maximize', 'close', 'mute',
                        'day', 'now', 'mic_settings'];
  var CANVAS_CAPS = {clock: 40, word: 40, hold: 24, rec: 40, wake: 32, approvals: 999, level: 100, mic: 60,
                     side: 4000};
  // The window brief: "Hey Jarvis" on the canvas - listening, paused, can't hear you (its mark and the page's own word),
  // or "other" (the app's few words, as before) - and the note when Jarvis can't hear the owner.
  var HEAR_STATES = ['', 'listening', 'paused', 'cant_hear', 'other', 'hearing'];
  // (part 5B: "hearing" - a talk "Hey Jarvis" started is listening to the owner now)
  var HEAR_WORDS = {listening: 'Listening', paused: 'Paused', cant_hear: 'Can\u2019t hear you', hearing: 'Hearing you'};
  var DEAF_WORDS = {
    head: 'Jarvis can\u2019t hear you.', lead: 'The microphone is ', end: '.',
    pick: 'Pick yours in Settings\u00a0>\u00a0Talk.',              // (no break inside "Settings > Talk")
    pickAny: 'Pick your microphone in Settings\u00a0>\u00a0Talk.', button: 'Pick a microphone',
    buttonAll: 'Pick a microphone: open Settings, Talk'
  };
  // The window brief: the page's top band for Windows' hit-test (its controls' boxes; the maximise button's), sent when
  // it changes, at most every CHROME_MS (and checked again every CHROME_CHECK_MS: a font or a fold can move a button).
  var CHROME_MS = 60, CHROME_CHECK_MS = 1000, CHROME_HOLES = 40, CHROME_PAD = 2;
  var CANVAS_WORDS = {
    name: 'JARVIS', wordmark: 'J.A.R.V.I.S.', history: 'History', clear: 'Clear view', board: 'Show board',
    briefing: 'Briefing', calendar: 'Calendar', approvals: 'Approvals', followups: 'Follow-ups', meetings: 'Meetings', agents: 'Agents',
    documents: 'Documents', code: 'Code', meeting: 'Meeting', live: 'Live', memory: 'Memory', settings: 'Settings', desktop: 'Desktop', mute: 'Mute', unmute: 'Unmute',
    undo: 'Undo', stop: 'Stop', level: 'Lvl ', db: ' dB', micIdle: 'Mic idle',
    orb: 'Jarvis', minimize: 'Minimise the window', maximize: 'Maximise or restore the window',
    // part 5B: the window's close quits Jarvis - said where it is pressed (minimise keeps "Hey Jarvis" listening)
    close: 'Close Jarvis: \u201cHey Jarvis\u201d stops (minimise keeps him listening)',
    closeTip: 'Closes Jarvis: \u201cHey Jarvis\u201d stops. Minimise keeps him listening.',
    clearAll: 'Clear view: take away every unpinned frame', boardBack: 'Show the board again',
    desktopSwitch: 'Jarvis on your desktop', day: 'Today and deadlines', briefingNew: 'Briefing, ready',
    approvalsWait: ' waiting', more: 'More', moreAll: 'More buttons', now: 'Now', heyJarvis: 'Hey Jarvis',
    nowBack: 'Now: bring back the day, to-dos, what waits and your agents'
  };
  // Part 3: the top right row is ONE line at every width (it never wraps into the frames, and the frames' area never
  // moves when a button comes or goes). While it would not fit, these fold under More, the least used first; Approvals
  // and the window's own buttons never fold. TOP_ROW is the row's order (More's list keeps it).
  var TOP_FOLD = ['memory', 'live', 'meetings', 'followups', 'agents', 'meeting', 'code', 'documents', 'history', 'settings',
                  'calendar', 'briefing', 'desktop',
                  'pinned', 'tidy', 'now', 'board', 'clear'];
  var TOP_ROW = ['history', 'now', 'tidy', 'clear', 'pinned', 'board', 'briefing', 'calendar', 'approvals', 'followups', 'meetings',
                 'agents', 'documents', 'code', 'meeting', 'live', 'memory', 'settings', 'desktop'];
  var BOARD_TOP = 64;                          // the frames' area starts here, whatever the row holds
  var TL_ROOM = 402, TL_ROOM_NARROW = 312;     // the top left corner's room (from the window's left edge) ...
  var STATE_ROOM = 112, ROW_GAP = 24;          // ... with this for its state word, and this between the corners
  // The screens' buttons, left to right (the mock's order; the others take their place only while they can work).
  var SCREEN_BUTTONS = ['briefing', 'calendar', 'approvals', 'followups', 'meetings', 'agents', 'documents', 'code', 'meeting', 'live',
                        'memory', 'settings'];
  var canvas = null;                           // the canvas's elements and state, made at the first orb / canvas message
  var deskOn = false;                          // the board is on the canvas (desk: enter) or away (leave, folded)
  var barFrames = 0;                           // the bar's count of frames (Clear view shows while there are some)

  function clamp(value, low, high) {
    return Math.max(low, Math.min(high, value));
  }

  function canvasButton(word, label, cls, press) {
    var node = button('c-btn' + (cls ? ' ' + cls : ''), '', press || function () { post('go', {to: word}); });
    if (label) {
      node.textContent = label;
    }
    node.hidden = true;                        // shown only while the app says pressing it works
    return node;
  }

  function iconButton(word, icon, label) {
    var node = canvasButton(word, '', 'icon quiet');
    node.setAttribute('aria-label', label);
    node.appendChild(glyph(icon, ''));
    return node;
  }

  // ---- the orb: ONE 2D canvas, drawn by this page (PLAN-canvas part 1) ---------------------------------------------
  // The web engine runs without a GPU (Jarvis's own flags), so a stack of glowing layers turned in 3D is composited
  // on the processor - measured at about 9 frames a second at 1920 x 1080. The orb is therefore drawn here, each
  // frame, as what it is: rings in space on one lit axis. Each ring is a circle in its own plane; the pose (a 3 x 3
  // rotation) gives the plane, the ring's depth along the axis its place and its size (the mock's 1200 px
  // perspective), and the canvas's transform turns the circle into the ellipse the owner sees - so arcs, ticks and
  // dashes keep their places as the ring spins, and a stroke thins where it is seen edge on. A glow is the stroke
  // drawn again, wider and fainter, under itself. Everything is numbers: the model below (ORB), eased each frame.

  var POSE_Z = -15, POSE_Y = 57;               // the rings' pose (the mock's rotateZ(-15deg) rotateY(57deg))
  var PERSPECTIVE = 1200;                      // px, as the mock's stage
  var STAGE = 640, REACH_X = 720, REACH_Y = 620;   // the mock's stage; the canvas's own box around the orb's centre
  var CORNER_SCALE = 0.34, CORNER_INSET = 112, TRAIL = 3, METER_BARS = 8;
  var TRIP_MS = 900, INTRO_MS = 900, CUT_FADE_MS = 140, CLICK_MS = 170;
  // The rings, back to front along the axis: its radius (the mock's ring, to the middle of its line), its depth,
  // its line, how far its glow reaches and how strong it is, its colour key, its arcs (degrees, 0 at 3 o'clock,
  // clockwise) and its own turn (degrees a second). ``halo`` (the two whole rings): the glow as [px from the line,
  // strength] stops - one smooth fill in the ring's own plane, where the mock has a blurred shadow.
  var RINGS = [
    {name: 'far', r: 214, z: -190, w: 1.5, glow: 0, power: 0, key: 'hi', alpha: 0.55, dash: [4, 4], turn: 0},
    {name: 'need', r: 214, z: -190, w: 3.5, glow: 16, power: 0.9, key: 'amber', arcs: [[-150, -30]], turn: 138},
    {name: 'ticks', r: 178, z: -150, w: 2.4, glow: 0, power: 0, key: 'tick', ticks: 72, turn: 9},
    {name: 'arc', r: 163.5, z: -60, w: 3, glow: 14, power: 0.5, key: 'c', arcs: [[-135, -45]], turn: 51.4},
    {name: 'main', r: 131, z: 0, w: 8, glow: 34, power: 0.85, key: 'c', turn: 0,
     halo: [[-34, 0], [-26, 0.05], [-18, 0.16], [-10, 0.36], [-4, 0.62], [4, 0.74], [10, 0.52], [19, 0.28],
            [29, 0.13], [39, 0.05], [50, 0]]},
    {name: 'inner', r: 97, z: 0, w: 2, glow: 16, power: 0.8, key: 'white', turn: 0, haloKey: 'hi',
     halo: [[-15, 0], [-9, 0.12], [-4, 0.34], [-1, 0.6], [1, 0.72], [5, 0.42], [11, 0.16], [19, 0]]},
    {name: 'front', r: 111.5, z: 130, w: 3, glow: 14, power: 0.75, key: 'white', haloKey: 'hi', arcs: [[135, 405]],
     turn: 32.7},
    {name: 'front2', r: 149.2, z: 190, w: 1.5, glow: 10, power: 0.7, key: 'hi', arcs: [[-135, -45], [45, 135]],
     turn: -60}
  ];
  // How fast each ring turns in each state, as a rate of its own turn; thinking: against each other, fast.
  var RATES = {
    idle: {ticks: 1, arc: 1, front: 1, front2: 1}, listening: {ticks: 0.5, arc: 0.55, front: 0.6, front2: 0.6},
    thinking: {ticks: -11, arc: 3.4, front: -4.5, front2: 3}, speaking: {ticks: 1.4, arc: 1.5, front: 1.3, front2: 1.4},
    needs: {ticks: 0.8, arc: 0.8, front: 0.8, front2: 0.8}, waiting: {ticks: 0.45, arc: 0.4, front: 0.4, front2: 0.4}
  };
  var LEANS = {listening: [7, -25], thinking: [-5, 7]};      // the lean (degrees about x, about y) a state adds
  var INKS = {                                 // Jarvis's cyan as the mock draws it; the offline voice's steel
    live: {c: [53, 211, 240], hi: [143, 235, 255], tick: [191, 244, 255], white: [242, 253, 255], amber: [245, 177, 74]},
    steel: {c: [143, 169, 179], hi: [180, 198, 204], tick: [195, 210, 214], white: [226, 234, 237], amber: [245, 177, 74]}
  };
  var ORB = null;                              // the model (made with the canvas)

  function rgba(colour, alpha) {
    return 'rgba(' + colour[0] + ',' + colour[1] + ',' + colour[2] + ',' + Math.max(0, Math.min(1, alpha)).toFixed(3) + ')';
  }

  function makeOrb() {
    var orb = make('div', '');
    orb.id = 'orb';
    orb.setAttribute('role', 'img');
    orb.setAttribute('aria-label', CANVAS_WORDS.orb);
    var pic = document.createElement('canvas');
    pic.className = 'o-pic';
    pic.setAttribute('aria-hidden', 'true');
    orb.appendChild(pic);
    ORB = {
      state: 'idle', muted: false, offline: false, dim: false, away: false, form: '',
      lvl: 0, lvlTo: 0, voice: 0, voiceTo: 0,
      flat: 0, flatV: 0, flatTo: 0,            // 0: the rings' pose .. 1: facing (a spring: lively turns a little past)
      shut: 0, shutV: 0, shutTo: 0,            // 0: each ring at its depth .. 1: all in one plane (they click shut)
      leanX: 0, leanXV: 0, leanY: 0, leanYV: 0,
      spin: {far: 0, need: 0, ticks: 0, arc: 0, main: 0, inner: 0, front: 0, front2: 0},
      rate: {ticks: 1, arc: 1, front: 1, front2: 1},
      x: 0, y: 0, s: 1,                        // where its centre is (from the resting place) and its size
      trip: null,                              // the way to or from the corner: {from, to, began, ms, lively}
      ghosts: [],                              // the trail: [{x, y, s, a}] while it travels
      click: -1, born: -1, clock: 0, last: 0, frame: 0, raf: 0, parity: 0,
      q: 1, slow: 0, timed: 0,                 // the drawing's own resolution (lowered when frames come late)
      box: null, fit: 1, cut: null, sprites: {}
    };
    return {orb: orb, pic: pic, ctx: pic.getContext('2d')};
  }

  // ---- where it is ------------------------------------------------------------------------------------------------

  function orbPlaces() {                       // the orb's centre, from its resting place: the centre, the corner
    var w = window.innerWidth, h = window.innerHeight;
    var fit = clamp(Math.min((h * 0.71) / STAGE, (w * 0.62) / STAGE), 0.5, 1.15);
    return {
      fit: fit, rest: {x: w / 2, y: h * 0.478},
      centre: {x: 0, y: 0, s: 1},
      corner: {x: (w - CORNER_INSET) - w / 2, y: (h - CORNER_INSET) - h * 0.478,
               s: CORNER_SCALE * clamp(fit, 0.8, 1) / fit}
    };
  }

  function orbPlace(form) {
    var places = orbPlaces();
    if (form === 'corner') {
      return places.corner;
    }
    // (the CODE screen draws the orb smaller, so its step ring and labels fit between the columns: eased, codeOrbNow)
    return codeOrbNow < 1 || codeOrbAt.x !== 0 || codeOrbAt.y !== 0 ? {x: codeOrbAt.x, y: codeOrbAt.y, s: codeOrbNow}
      : places.centre;
  }

  function boxAround(points, fit) {            // the canvas's own box in the page: around every place the orb is drawn at
    var left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
    points.forEach(function (point) {
      var wide = REACH_X * fit * point.s / 2 + 2, tall = REACH_Y * fit * point.s / 2 + 2;
      left = Math.min(left, point.x - wide);
      top = Math.min(top, point.y - tall);
      right = Math.max(right, point.x + wide);
      bottom = Math.max(bottom, point.y + tall);
    });
    return {x: Math.floor(left), y: Math.floor(top), w: Math.ceil(right - left), h: Math.ceil(bottom - top)};
  }

  function setOrbBox(box) {                    // the canvas placed and sized (its pixels at the drawing's resolution)
    var c = canvas, o = ORB;
    var same = o.box && o.box.x === box.x && o.box.y === box.y && o.box.w === box.w && o.box.h === box.h
      && o.box.q === o.q;
    if (same) {
      return;
    }
    o.box = {x: box.x, y: box.y, w: box.w, h: box.h, q: o.q};
    c.pic.style.left = box.x + 'px';
    c.pic.style.top = box.y + 'px';
    c.pic.style.width = box.w + 'px';
    c.pic.style.height = box.h + 'px';
    c.pic.width = Math.max(1, Math.round(box.w * o.q));
    c.pic.height = Math.max(1, Math.round(box.h * o.q));
  }

  function topNode(word) {                     // a button of the top right row by its word
    var c = canvas;
    return word === 'tidy' ? c.tidy : (word === 'clear' ? c.clear : (word === 'pinned' ? c.pinned : c.buttons[word]));
  }

  function topRowRoom() {                      // the row's width at most: from the window's right gutter to the top
    var c = canvas, tl = c.tl.getBoundingClientRect(), stateWidth = 0;    // left corner (its state word counted at
    if (!c.state.hidden) {                     // STATE_ROOM, so the row does not change as the word does)
      stateWidth = c.state.getBoundingClientRect().width;
    }
    var left = Math.max(window.innerWidth > 1180 ? TL_ROOM : TL_ROOM_NARROW,
                        tl.right - stateWidth + Math.max(stateWidth, STATE_ROOM) + ROW_GAP);
    return window.innerWidth - 28 - left;
  }

  function fitTopRow() {                       // one line: fold the least used under More while it would not fit
    var c = canvas;
    TOP_FOLD.forEach(function (word) {
      topNode(word).classList.remove('folded');
    });
    c.more.hidden = true;
    var room = topRowRoom(), gap = 7, folded = [];
    var width = c.tr.getBoundingClientRect().width;
    if (width > room) {
      c.more.hidden = false;
      width = c.tr.getBoundingClientRect().width;
      var sizes = TOP_FOLD.map(function (word) {
        var node = topNode(word);
        return node.hidden ? 0 : node.getBoundingClientRect().width + gap;
      });
      for (var index = 0; index < TOP_FOLD.length && width > room; index += 1) {
        if (sizes[index] > 0) {
          folded.push(TOP_FOLD[index]);
          width -= sizes[index];
        }
      }
    }
    var need = false, fresh = false;
    folded.forEach(function (word) {
      var node = topNode(word);
      node.classList.add('folded');
      need = need || node.classList.contains('need');
      fresh = fresh || node.classList.contains('new');
    });
    c.twins.forEach(function (twin, word) {
      var node = topNode(word), on = folded.indexOf(word) >= 0;
      twin.hidden = !on;
      if (on) {
        twin.textContent = node.textContent;
        ['need', 'new', 'on'].forEach(function (cls) {
          twin.classList.toggle(cls, node.classList.contains(cls));
        });
        var pressed = node.getAttribute('aria-pressed');
        if (pressed === 'true' || pressed === 'false') {
          twin.setAttribute('aria-pressed', pressed);
        }
      }
    });
    c.folded = folded;
    c.more.hidden = folded.length === 0;
    c.more.classList.toggle('need', need);
    c.more.classList.toggle('new', fresh && !need);
    if (!folded.length) {
      toggleMore(false);
    } else if (!c.menu.hidden) {
      toggleMore(true);                        // (its place again)
    }
  }

  function toggleMore(open, keys) {            // More's list (open: true / false; else the other way)
    var c = canvas;
    if (!c || !c.menu) {
      return;
    }
    var on = open === undefined ? c.menu.hidden : !!open;
    on = on && !c.more.hidden;
    c.menu.hidden = !on;
    scheduleChrome();
    c.more.setAttribute('aria-pressed', on ? 'true' : 'false');
    c.more.classList.toggle('on', on);
    if (!on) {
      return;
    }
    var box = c.more.getBoundingClientRect();
    c.menu.style.top = Math.round(box.bottom + 6) + 'px';
    c.menu.style.right = Math.round(window.innerWidth - box.right) + 'px';
    if (keys) {
      var first = Array.prototype.filter.call(c.menu.children, function (node) { return !node.hidden; })[0];
      if (first) {
        first.focus({preventScroll: true});
      }
    }
  }

  function placeCanvas() {                     // on a resize, a new form, a new row of buttons
    var c = canvas;
    if (!c) {
      return;
    }
    // The board's box starts under the buttons' row - always one line (part 3: fitTopRow), so always at BOARD_TOP.
    fitTopRow();
    document.documentElement.style.setProperty('--board-top', BOARD_TOP + 'px');
    var places = orbPlaces(), o = ORB;
    if (o.fit !== places.fit) {
      o.fit = places.fit;
      o.sprites = {};                          // the bloom is painted again at the new size
    }
    if (!o.trip) {
      var place = orbPlace(o.form);
      o.x = place.x;
      o.y = place.y;
      o.s = place.s;
      setOrbBox(boxAround([{x: places.rest.x + o.x, y: places.rest.y + o.y, s: o.s}], o.fit));
    }
    wake();
    scheduleChrome();                          // the window brief: the band's controls may have moved
  }

  // ---- its moves ----------------------------------------------------------------------------------------------------

  function easeOutCubic(t) {
    return 1 - Math.pow(1 - t, 3);
  }

  function easeOutBack(t) {                    // past its end by a little, then back
    var c1 = 1.15, c3 = c1 + 1;
    return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2);
  }

  function tripAt(trip, own) {                 // where the orb is on its way, ``own`` 0..1 of it: a curve (out to the
    var places = orbPlaces();                  // side first, then down - back the same way); lively: a little past its
    var ctrl = {x: places.corner.x * 0.94, y: places.centre.y - 26};    // end and back, its size settling with a bounce
    var from = trip.from, to = trip.to;
    var u = trip.lively ? easeOutBack(own) : easeOutCubic(own);
    var s = from.s + (to.s - from.s) * easeOutCubic(clamp(own / 0.8, 0, 1));
    if (trip.lively && own > 0.8) {
      var tail = (own - 0.8) / 0.2;
      s *= 1 + 0.085 * Math.sin(2 * Math.PI * tail) * (1 - tail);
    }
    return {x: (1 - u) * (1 - u) * from.x + 2 * (1 - u) * u * ctrl.x + u * u * to.x,
            y: (1 - u) * (1 - u) * from.y + 2 * (1 - u) * u * ctrl.y + u * u * to.y, s: s};
  }

  function setForm(form) {
    var c = canvas, o = ORB, was = o.form;
    if (form === was) {
      return;
    }
    var from = {x: o.x, y: o.y, s: o.s}, to = orbPlace(form);
    var flat = form !== 'rings';
    o.form = c.form = form;
    o.flatTo = o.shutTo = flat ? 1 : 0;
    c.orb.classList.toggle('flat', flat);
    c.orb.classList.toggle('cornered', form === 'corner');
    var now = performance.now();
    if (!was) {                                // the page came up: the orb assembles, once (off: it is there)
      o.flat = o.flatTo;
      o.shut = K === 0 ? o.shutTo : 1;
      o.born = K === 0 ? -1 : now;
      placeCanvas();
      return;
    }
    if (K === 0) {                             // off: a cut and a short fade
      o.flat = o.flatTo;
      o.shut = o.shutTo;
      o.flatV = o.shutV = 0;
      if (o.trip) {
        o.q = o.trip.q;
      }
      o.trip = null;
      o.ghosts = [];
      placeCanvas();
      if (c.pic.animate) {
        c.pic.animate([{opacity: 0.2}, {opacity: 1}], {duration: CUT_FADE_MS});
      }
      return;
    }
    if ((was === 'corner') !== (form === 'corner')) {
      var places = orbPlaces();
      o.trip = {from: from, to: to, began: now, ms: TRIP_MS * K, lively: motion === 'lively', q: o.q};
      o.q = Math.min(o.q, 0.75);               // its canvas is large and it is moving: drawn a little coarser
      setOrbBox(boxAround([{x: places.rest.x + from.x, y: places.rest.y + from.y, s: Math.max(from.s, 1.1 * to.s)},
                           {x: places.rest.x + to.x, y: places.rest.y + to.y, s: Math.max(to.s, from.s * 0.4) * 1.12},
                           {x: places.rest.x + places.corner.x * 0.94, y: places.rest.y - 26, s: 0.7}], o.fit));
    }
    wake();
  }

  function spring(value, speed, target, stiffness, damping, dt) {
    var force = (target - value) * stiffness - speed * damping;
    speed += force * dt;
    return [value + speed * dt, speed];
  }

  function stepOrb(now, dt) {                  // the model, ``dt`` seconds on
    var o = ORB, lively = motion === 'lively';
    var slow = K > 1 ? K : 1;                  // calm: 1.6 times slower, and no overshoot
    o.clock += dt / slow;
    // the turn to face (and back): a spring - lively turns a little past and settles; calm does not
    var stiff = 150 / (slow * slow), damp = 2 * Math.sqrt(stiff) * (lively ? 0.52 : 1);
    var turned = spring(o.flat, o.flatV, o.flatTo, stiff, damp, dt);
    o.flat = turned[0];
    o.flatV = turned[1];
    // the rings along the axis: they close late and fast, a touch through, and click shut; they spring open
    var closing = o.shutTo === 1, due = closing ? o.flat > 0.45 : true;
    if (due) {
      var hard = (closing ? 420 : 170) / (slow * slow), ease = 2 * Math.sqrt(hard) * (lively ? 0.46 : 1);
      var before = o.shut;
      var shutting = spring(o.shut, o.shutV, o.shutTo, hard, ease, dt);
      o.shut = shutting[0];
      o.shutV = shutting[1];
      if (closing && before < 1 && o.shut >= 1 && lively && o.click < 0) {
        o.click = now;                         // the click: one small beat of the whole badge
      }
    }
    if (!closing) {
      o.click = -1;
    }
    // the lean a state adds
    var lean = LEANS[o.state] || [0, 0], hold = 60 / (slow * slow), give = 2 * Math.sqrt(hold) * (lively ? 0.6 : 1);
    var leanX = spring(o.leanX, o.leanXV, o.flatTo ? 0 : lean[0], hold, give, dt);
    var leanY = spring(o.leanY, o.leanYV, o.flatTo ? 0 : lean[1], hold, give, dt);
    o.leanX = leanX[0];
    o.leanXV = leanX[1];
    o.leanY = leanY[0];
    o.leanYV = leanY[1];
    // each ring's own turn, at its state's rate (eased, so a change of state never jumps)
    var rates = o.muted ? RATES.waiting : (RATES[o.state] || RATES.idle);
    var blend = 1 - Math.exp(-dt / 0.22);
    RINGS.forEach(function (ring) {
      if (!ring.turn) {
        return;
      }
      var want = ring.name === 'need' ? 1 : (rates[ring.name] || 1);
      var rate = o.rate[ring.name] === undefined ? want : o.rate[ring.name];
      rate += (want - rate) * blend;
      o.rate[ring.name] = rate;
      o.spin[ring.name] = (o.spin[ring.name] + ring.turn * rate * dt / slow) % 360;
    });
    // the levels: the microphone's and his voice's, eased a little
    var quick = 1 - Math.exp(-dt / 0.07);
    o.lvl += (o.lvlTo - o.lvl) * quick;
    o.voice += (o.voiceTo - o.voice) * quick;
    // the trip to the corner (or back)
    if (o.trip) {
      var own = clamp((now - o.trip.began) / o.trip.ms, 0, 1);
      var at = tripAt(o.trip, own);
      o.x = at.x;
      o.y = at.y;
      o.s = at.s;
      o.ghosts = [];
      if (o.trip.lively) {
        for (var i = 1; i <= TRAIL; i += 1) {
          var lag = 0.07 * i, behind = clamp((own - lag) / (1 - lag), 0, 1);
          var ghost = tripAt(o.trip, behind);
          ghost.a = 0.4 * Math.sin(Math.PI * own) * (1 - lag * 3);
          o.ghosts.push(ghost);
        }
      }
      if (own >= 1) {
        o.q = o.trip.q;
        o.trip = null;
        o.ghosts = [];
        placeCanvas();
      }
    }
    stepCodeOrb(now);
  }

  function orbBusy(now) {                      // something of it is lively: every frame is drawn (a move between
    var o = ORB;                               // forms, listening, thinking, speaking); at rest every other frame is
    return !!o.trip || !!codeEase || (!o.muted && (o.state === 'thinking' || o.state === 'listening' || o.state === 'speaking'))
      || Math.abs(o.flat - o.flatTo) > 0.002 || Math.abs(o.flatV) > 0.01
      || Math.abs(o.shut - o.shutTo) > 0.002 || Math.abs(o.shutV) > 0.01
      || Math.abs(o.leanXV) > 0.5 || Math.abs(o.leanYV) > 0.5
      || (o.born >= 0 && now - o.born < INTRO_MS * K) || (o.click >= 0 && now - o.click < CLICK_MS * 2);
  }

  // ---- the drawing ----------------------------------------------------------------------------------------------------

  function matrix(rx, ry, rz) {                // Rz * Ry * Rx (degrees), as CSS's rotateZ() rotateY() rotateX()
    var a = rx * Math.PI / 180, b = ry * Math.PI / 180, g = rz * Math.PI / 180;
    var ca = Math.cos(a), sa = Math.sin(a), cb = Math.cos(b), sb = Math.sin(b), cg = Math.cos(g), sg = Math.sin(g);
    return [cg * cb, cg * sb * sa - sg * ca, cg * sb * ca + sg * sa,
            sg * cb, sg * sb * sa + cg * ca, sg * sb * ca - cg * sa,
            -sb, cb * sa, cb * ca];
  }

  function times(m, n) {
    var out = [];
    for (var row = 0; row < 3; row += 1) {
      for (var col = 0; col < 3; col += 1) {
        out.push(m[row * 3] * n[col] + m[row * 3 + 1] * n[3 + col] + m[row * 3 + 2] * n[6 + col]);
      }
    }
    return out;
  }

  function orbPose() {                         // the whole pose now: the rings' own, the state's lean, the slow cone
    var o = ORB, open = clamp(1 - o.flat, -0.4, 1.2);
    var cone = (K === 0 || o.state === 'listening') ? 0 : clamp(1 - o.flat, 0, 1);
    var turn = 2 * Math.PI * o.clock / 14;
    var pose = matrix(0, POSE_Y * open, POSE_Z * open);
    var lean = matrix(o.leanX, o.leanY, 0);
    var sweep = matrix(4.5 * Math.sin(turn) * cone, 5.5 * (1 - Math.cos(turn)) * cone, -3 * (1 - Math.cos(turn)) * cone);
    return times(times(pose, lean), sweep);
  }

  function bloomSprite(key, size) {            // the soft light behind it, painted once for its size and colour
    var o = ORB, id = key + ':' + size;
    if (o.sprites[id]) {
      return o.sprites[id];
    }
    var sprite = document.createElement('canvas');
    sprite.width = sprite.height = size;
    var paint = sprite.getContext('2d'), half = size / 2;
    var inks = INKS[o.offline ? 'steel' : 'live'];
    // (the mock's gradient ends at 68 % of its 280 px: the sprite is only as large as what it lights)
    var light = paint.createRadialGradient(half, half, 0, half, half, half);
    light.addColorStop(0, rgba(key === 'amber' ? inks.amber : inks.c, key === 'amber' ? 0.2 : 0.30));
    light.addColorStop(0.62, rgba(inks.c, 0.09));
    light.addColorStop(1, rgba(inks.c, 0));
    paint.fillStyle = light;
    paint.fillRect(0, 0, size, size);
    o.sprites[id] = sprite;
    return sprite;
  }

  function haloFill(ctx, ring, inks, alpha, lift) {
    // A whole ring's glow: one fill of the band around its line with a radial gradient (smooth, as a blurred shadow
    // is), in the ring's own plane - so it is seen at the ring's angle. Made once for each colour.
    var id = ORB.offline ? 'steel' : 'live';
    ring.fills = ring.fills || {};
    var first = ring.halo[0][0], last = ring.halo[ring.halo.length - 1][0];
    var inner = ring.r + first, outer = ring.r + last;
    if (!ring.fills[id]) {
      var colour = inks[ring.haloKey || ring.key];
      var fill = ctx.createRadialGradient(0, 0, inner, 0, 0, outer);
      ring.halo.forEach(function (stop) {
        fill.addColorStop((stop[0] - first) / (last - first), rgba(colour, stop[1]));
      });
      var band = new Path2D();
      band.arc(0, 0, outer, 0, 2 * Math.PI);
      band.arc(0, 0, inner, 0, 2 * Math.PI, true);
      ring.fills[id] = {fill: fill, band: band};
    }
    ctx.globalAlpha = clamp(alpha * lift, 0, 1);
    ctx.fillStyle = ring.fills[id].fill;
    ctx.fill(ring.fills[id].band, 'evenodd');
    ctx.globalAlpha = 1;
  }

  function nameSprite(size, exact) {           // JARVIS in the display face with its glow, painted once for its size
    // (its exact size while the badge rests - a plain copy then - else the nearest tenth, drawn through the pose)
    var o = ORB, px = exact ? Math.max(0.1, size) : Math.max(0.2, Math.round(size * 10) / 10);
    var id = 'name:' + px.toFixed(4) + (o.offline ? ':steel' : '');
    if (Object.keys(o.sprites).length > 12) {
      o.sprites = {};                          // (sizes on the way of a trip: never kept for good)
    }
    if (o.sprites[id]) {
      return o.sprites[id];
    }
    var inks = INKS[o.offline ? 'steel' : 'live'];
    var pic = document.createElement('canvas');
    pic.width = Math.ceil(260 * px);
    pic.height = Math.ceil(96 * px);
    var paint = pic.getContext('2d');
    o.font = o.font || (token('--font-display') || 'sans-serif');
    paint.font = '600 ' + (37 * px).toFixed(2) + 'px ' + o.font;
    paint.textAlign = 'center';
    paint.textBaseline = 'middle';
    try {
      paint.letterSpacing = (3.3 * px).toFixed(2) + 'px';
    } catch (ignored) {
      // an engine without it: the name with its own spacing
    }
    paint.fillStyle = '#fff';
    [[34 * px, 0.8, inks.c], [14 * px, 0.95, inks.hi]].forEach(function (glow) {   // the mock's two shadows
      paint.shadowColor = rgba(glow[2], glow[1]);
      paint.shadowBlur = glow[0];
      paint.fillText(CANVAS_WORDS.name, pic.width / 2 + 1.6 * px, pic.height / 2 + px);
    });
    paint.shadowBlur = 0;
    paint.shadowColor = 'rgba(0,0,0,0)';
    paint.fillText(CANVAS_WORDS.name, pic.width / 2 + 1.6 * px, pic.height / 2 + px);
    o.sprites[id] = {pic: pic, px: px};
    return o.sprites[id];
  }

  function glowStroke(ctx, path, ring, colour, alpha, lift, glow) {
    // An arc's line, and its glow under it: ONE fill of the band around the line (a sector of a ring) with a radial
    // gradient, and a soft blob at each of its ends - wide strokes laid over each other cost several times more.
    if (ring.glow) {
      var id = ORB.offline ? 'steel' : 'live', reach = ring.glow * 1.15, rad = Math.PI / 180;
      ring.fills = ring.fills || {};
      if (!ring.fills[id]) {
        var ink = glow || colour, peak = 0.34 * ring.power;
        var fill = ctx.createRadialGradient(0, 0, ring.r - reach, 0, 0, ring.r + reach);
        [[0, 0], [0.22, 0.1], [0.38, 0.42], [0.5, 1], [0.62, 0.42], [0.78, 0.1], [1, 0]].forEach(function (stop) {
          fill.addColorStop(stop[0], rgba(ink, stop[1] * peak));
        });
        var band = new Path2D(), ends = [];
        (ring.arcs || [[0, 360]]).forEach(function (arc) {
          band.moveTo(Math.cos(arc[0] * rad) * (ring.r + reach), Math.sin(arc[0] * rad) * (ring.r + reach));
          band.arc(0, 0, ring.r + reach, arc[0] * rad, arc[1] * rad);
          band.arc(0, 0, ring.r - reach, arc[1] * rad, arc[0] * rad, true);
          band.closePath();
          ends.push([Math.cos(arc[0] * rad) * ring.r, Math.sin(arc[0] * rad) * ring.r],
                    [Math.cos(arc[1] * rad) * ring.r, Math.sin(arc[1] * rad) * ring.r]);
        });
        var blob = ctx.createRadialGradient(0, 0, 0, 0, 0, reach);
        blob.addColorStop(0, rgba(ink, 0.55 * peak));
        blob.addColorStop(0.45, rgba(ink, 0.2 * peak));
        blob.addColorStop(1, rgba(ink, 0));
        ring.fills[id] = {fill: fill, band: band, ends: ends, blob: blob, reach: reach};
      }
      var made = ring.fills[id];
      ctx.globalAlpha = clamp(alpha * lift, 0, 1);
      ctx.fillStyle = made.fill;
      ctx.fill(made.band);
      ctx.fillStyle = made.blob;
      made.ends.forEach(function (end) {
        ctx.translate(end[0], end[1]);
        ctx.beginPath();
        ctx.arc(0, 0, made.reach, 0, 2 * Math.PI);
        ctx.fill();
        ctx.translate(-end[0], -end[1]);
      });
      ctx.globalAlpha = 1;
    }
    ctx.lineWidth = ring.w;
    ctx.strokeStyle = rgba(colour, (ring.alpha || 1) * alpha);
    ctx.stroke(path);
  }

  function ringPath(ring) {                    // a ring's own line, in its own plane (made once)
    if (ring.path) {
      return ring.path;
    }
    var path = new Path2D(), rad = Math.PI / 180;
    if (ring.ticks) {
      for (var i = 0; i < ring.ticks; i += 1) {
        var angle = 2 * Math.PI * i / ring.ticks;
        path.moveTo(Math.cos(angle) * (ring.r - 6), Math.sin(angle) * (ring.r - 6));
        path.lineTo(Math.cos(angle) * (ring.r + 6), Math.sin(angle) * (ring.r + 6));
      }
    } else {
      (ring.arcs || [[0, 360]]).forEach(function (arc) {
        path.moveTo(Math.cos(arc[0] * rad) * ring.r, Math.sin(arc[0] * rad) * ring.r);
        path.arc(0, 0, ring.r, arc[0] * rad, arc[1] * rad);
      });
    }
    ring.path = path;
    return path;
  }

  function drawOrbAt(ctx, cx, cy, size, now) { // the whole orb, its centre at (cx, cy), ``size`` px a mock px
    var o = ORB, inks = INKS[o.offline ? 'steel' : 'live'];
    var m = orbPose(), open = 1 - o.shut;
    var dimmed = (o.muted ? 0.38 : 1) * (o.dim ? 0.7 : 1);
    var born = o.born >= 0 ? clamp((now - o.born) / (INTRO_MS * K || 1), 0, 1) : 1;
    var grown = 0.86 + 0.14 * easeOutCubic(born);
    var beat = 0;
    if (o.click >= 0) {
      var since = (now - o.click) / CLICK_MS;
      beat = since < 2 ? Math.sin(Math.PI * clamp(since, 0, 1)) * (since < 1 ? 1 : 0) : 0;
    }
    var scale = size * grown * (1 + 0.05 * beat);
    var breath = K === 0 ? 0.5 : 0.5 + 0.5 * Math.sin(2 * Math.PI * o.clock / 2.6);
    var slowBreath = K === 0 ? 0.5 : 0.5 + 0.5 * Math.sin(2 * Math.PI * o.clock / 5.2);
    var flatness = clamp(o.flat, 0, 1);
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.globalAlpha = 1;
    // the soft light behind it
    var bloomSize = Math.max(8, Math.round(382 * size));
    var bloom = bloomSprite(o.state === 'needs' && !o.muted ? 'amber' : 'c', bloomSize);
    ctx.globalAlpha = clamp(easeOutCubic(born) * dimmed * (0.72 + 0.2 * slowBreath + 0.3 * beat), 0, 1);
    ctx.drawImage(bloom, Math.round(cx - bloomSize / 2), Math.round(cy - bloomSize / 2));
    ctx.globalAlpha = easeOutCubic(born);
    ctx.lineCap = 'butt';
    // the axis's own line, and the parts along it, back to front
    var axisAlpha = clamp(1 - flatness * 1.7, 0, 1) * dimmed;
    if (o.state === 'thinking' && K > 0 && !o.muted) {     // thinking: the axis flickers
      var tick = Math.floor(o.clock * 17);
      axisAlpha *= [1, 1, 0.3, 1, 1, 0.55, 1, 0.2, 0.85, 1, 0.45, 1, 1][tick % 13];
    }
    function along(z) {                        // a point on the axis, on the canvas, and its size there
      var depth = m[8] * z, near = PERSPECTIVE / (PERSPECTIVE - depth * size);
      return {x: cx + m[2] * z * scale * near, y: cy + m[5] * z * scale * near, near: near};
    }
    function axisPiece(from, to) {
      if (axisAlpha <= 0.01) {
        return;
      }
      var a = along(from), b = along(to);
      var fade = function (z) { return clamp((380 - Math.abs(z)) / 296, 0, 1); };
      var mid = function (z) { return Math.abs(z) < 60 ? inks.white : inks.c; };
      var line = ctx.createLinearGradient(a.x, a.y, b.x, b.y);
      line.addColorStop(0, rgba(mid(from), fade(from) * axisAlpha));
      line.addColorStop(1, rgba(mid(to), fade(to) * axisAlpha));
      ctx.lineWidth = Math.max(1, 1.8 * scale);
      ctx.strokeStyle = line;
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
      ctx.stroke();
    }
    if (axisAlpha > 0.01) {                    // the axis's glow, once, under everything on it
      var tail = along(-380), head = along(380);
      [[20 * scale, 0.07], [10 * scale, 0.15], [4.5 * scale, 0.34]].forEach(function (pass) {
        var glow = ctx.createLinearGradient(tail.x, tail.y, head.x, head.y);
        glow.addColorStop(0, rgba(inks.c, 0));
        glow.addColorStop(0.24, rgba(inks.c, pass[1] * axisAlpha));
        glow.addColorStop(0.5, rgba(inks.hi, pass[1] * axisAlpha));
        glow.addColorStop(0.76, rgba(inks.c, pass[1] * axisAlpha));
        glow.addColorStop(1, rgba(inks.c, 0));
        ctx.lineWidth = pass[0];
        ctx.strokeStyle = glow;
        ctx.beginPath();
        ctx.moveTo(tail.x, tail.y);
        ctx.lineTo(head.x, head.y);
        ctx.stroke();
      });
    }
    function core() {                          // the lit point where the axis meets the main ring
      if (axisAlpha <= 0.01) {
        return;
      }
      var radius = 78 * scale, light = ctx.createRadialGradient(cx, cy, 0, cx, cy, radius);
      light.addColorStop(0, rgba([255, 255, 255], axisAlpha));
      light.addColorStop(0.115, rgba([255, 255, 255], axisAlpha));
      light.addColorStop(0.17, rgba(inks.hi, 0.9 * axisAlpha));
      light.addColorStop(0.3, rgba(inks.hi, 0.5 * axisAlpha));
      light.addColorStop(0.55, rgba(inks.c, 0.2 * axisAlpha));
      light.addColorStop(1, rgba(inks.c, 0));
      ctx.fillStyle = light;
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, 2 * Math.PI);
      ctx.fill();
    }
    var reach = -380;
    RINGS.forEach(function (ring) {
      var z = ring.z * open * (o.born >= 0 ? easeOutCubic(born) : 1);
      if (z > reach) {
        axisPiece(reach, Math.min(z, 380));
        reach = z;
      }
      if (ring.name === 'front') {
        core();
      }
      var alpha = dimmed, lift = 1, grow = 1;
      if (ring.name === 'need') {
        alpha = o.state === 'needs' && !o.muted ? dimmed : 0;
      } else if (ring.name === 'ticks') {
        if (o.state === 'listening') {         // the tick ring follows the microphone
          grow = 1 + o.lvl * 0.13;
          alpha *= 0.55 + 0.45 * o.lvl;
        } else if (o.state === 'waiting' && K > 0) {
          alpha *= 0.45 + 0.55 * slowBreath;
        }
      } else if (ring.name === 'main') {
        if (o.state === 'speaking') {          // the main ring pulses with his voice
          grow = 1 + o.voice * 0.055;
          lift = 0.75 + 0.85 * o.voice;
        } else {
          lift = 1 + 0.5 * breath;               // the breath
        }
        lift += 0.5 * beat;
      }
      if (alpha <= 0.01) {
        return;
      }
      var centre = along(z), k = scale * centre.near * grow;
      ctx.setTransform(m[0] * k, m[3] * k, m[1] * k, m[4] * k, centre.x, centre.y);
      ctx.rotate(o.spin[ring.name] * Math.PI / 180);
      if (ring.halo) {
        haloFill(ctx, ring, inks, alpha, ring.name === 'main' ? 0.7 * lift : 1);
        ctx.lineWidth = ring.w;
        ctx.strokeStyle = rgba(inks[ring.key], alpha);
        ctx.stroke(ringPath(ring));
      } else {
        ctx.setLineDash(ring.dash || []);
        glowStroke(ctx, ringPath(ring), ring, inks[ring.key], alpha, lift, ring.haloKey ? inks[ring.haloKey] : null);
        ctx.setLineDash([]);
      }
      ctx.setTransform(1, 0, 0, 1, 0, 0);
    });
    axisPiece(reach, 380);
    // the name, in the badge (it turns with it)
    var named = clamp((o.shut - 0.72) / 0.28, 0, 1) * (o.flatTo ? 1 : clamp(o.flat * 2 - 1, 0, 1)) * (o.muted ? 0.6 : 1)
      * (o.dim ? 0.7 : 1);
    if (named > 0.01) {
      var name = nameSprite(size, !o.trip && o.flat === o.flatTo);
      var facing = Math.abs(m[0] - 1) < 0.002 && Math.abs(m[4] - 1) < 0.002 && Math.abs(m[1]) < 0.002
        && Math.abs(scale - size) < 0.002 * size;
      ctx.globalAlpha = named * easeOutCubic(born);
      if (facing && name.px === size) {        // facing, at its own size: a plain copy (an image through a transform
        ctx.drawImage(name.pic, Math.round(cx - name.pic.width / 2), Math.round(cy - name.pic.height / 2));   // costs)
      } else {
        var per = 1 / name.px;                 // the sprite's pixels in the badge's own units
        ctx.setTransform(m[0] * scale * per, m[3] * scale * per, m[1] * scale * per, m[4] * scale * per, cx, cy);
        ctx.drawImage(name.pic, -name.pic.width / 2, -name.pic.height / 2);
        ctx.setTransform(1, 0, 0, 1, 0, 0);
      }
    }
    // muted: a slash across it
    if (o.muted) {
      ctx.globalAlpha = 0.9 * easeOutCubic(born);
      ctx.setTransform(m[0] * scale, m[3] * scale, m[1] * scale, m[4] * scale, cx, cy);
      ctx.rotate(-Math.PI / 4);
      [[10, 0.18], [3, 1]].forEach(function (pass) {
        ctx.lineWidth = pass[0];
        ctx.strokeStyle = rgba(inks.white, pass[1]);
        ctx.beginPath();
        ctx.moveTo(-180, 0);
        ctx.lineTo(180, 0);
        ctx.stroke();
      });
      ctx.setTransform(1, 0, 0, 1, 0, 0);
    }
    ctx.globalAlpha = 1;
  }

  function drawGhost(ctx, cx, cy, size, alpha) {      // a faint copy of the main ring, on the orb's way
    var inks = INKS[ORB.offline ? 'steel' : 'live'];
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    [[22 * size, 0.2], [6 * size, 0.8]].forEach(function (pass) {
      ctx.lineWidth = pass[0];
      ctx.strokeStyle = rgba(inks.c, pass[1] * alpha);
      ctx.beginPath();
      ctx.arc(cx, cy, 131 * size, 0, 2 * Math.PI);
      ctx.stroke();
    });
  }

  function drawOrb(now) {
    var c = canvas, o = ORB, box = o.box;
    if (!box) {
      return;
    }
    var ctx = c.ctx, places = orbPlaces(), q = o.q;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.globalAlpha = 1;
    ctx.clearRect(0, 0, c.pic.width, c.pic.height);
    var size = o.fit * q;
    o.ghosts.forEach(function (ghost) {
      drawGhost(ctx, (places.rest.x + ghost.x - box.x) * q, (places.rest.y + ghost.y - box.y) * q, size * ghost.s, ghost.a);
    });
    drawOrbAt(ctx, (places.rest.x + o.x - box.x) * q, (places.rest.y + o.y - box.y) * q, size * o.s, now);
    o.frame += 1;
  }

  function tickOrb(now) {                      // one frame: the model a step on, then the drawing
    var o = ORB;
    o.raf = -1;                                // in the frame: wake() asks for nothing (the frame itself goes on)
    if (!canvas || document.hidden) {
      o.last = 0;
      o.raf = 0;
      return;
    }
    var dt = o.last ? Math.min(0.05, (now - o.last) / 1000) : 0.016;
    var gap = o.last ? now - o.last : 16;
    o.last = now;
    if (K === 0) {
      stepOrb(now, 0);
      o.lvl = o.lvlTo;
      o.voice = o.voiceTo;
      drawOrb(now);
      o.raf = 0;
      return;                                  // off: drawn when something changes, never in a loop
    }
    stepOrb(now, dt);
    var busy = orbBusy(now);
    // At rest its moves are slow: every other frame is enough - every sixth while Jarvis's window is not the one the
    // owner works in (the app says so: "away"); a move or an active state draws every frame.
    var every = busy ? 1 : (o.away && !(o.state === 'needs' && !o.muted) ? 6 : 2);   // (needs you: that is the attention state)
    o.parity = (o.parity + 1) % every;
    if (o.parity === 0) {
      drawOrb(now);
    }
    // Frames that come late for a while (a busy PC, a very large window): the drawing's resolution steps down, once
    // or twice, so what is lively stays at the screen's own rate (it is a little softer then, never slower).
    if (busy && !o.trip) {
      o.timed += 1;
      o.slow += gap > 21 ? 1 : 0;
      if (o.timed >= 90) {
        if (o.slow >= 14 && o.q > 0.6) {
          o.q = o.q > 0.85 ? 0.8 : 0.64;
          if (!o.trip) {
            placeCanvas();
          }
        }
        o.timed = o.slow = 0;
      }
    }
    o.raf = requestAnimationFrame(tickOrb);
  }

  function wake() {                            // something changed: the next frame is drawn
    var o = ORB;
    if (canvas && o && o.raf === 0) {
      o.raf = requestAnimationFrame(tickOrb);
    }
  }

  function orbMotionChanged() {                // the motion level changed: lively, calm (slower, no overshoot), off (still)
    var o = ORB;
    if (!o) {
      return;
    }
    if (K === 0) {
      o.flat = o.flatTo;
      o.shut = o.shutTo;
      o.flatV = o.shutV = o.leanXV = o.leanYV = 0;
      var lean = LEANS[o.state] || [0, 0];
      o.leanX = o.flatTo ? 0 : lean[0];
      o.leanY = o.flatTo ? 0 : lean[1];
      if (o.trip) {
        o.q = o.trip.q;
      }
      o.trip = null;
      o.ghosts = [];
      o.born = o.click = -1;
      placeCanvas();
    }
    wake();
  }

  function orbLook() {                         // the orb as it is now, in numbers (the probes' own word on it)
    var o = ORB;
    if (!o) {
      return null;
    }
    var places = orbPlaces(), m = orbPose(), now = performance.now();
    var round = function (value) { return Math.round(value * 1000) / 1000; };
    return {
      state: o.state, form: o.form, muted: o.muted, offline: o.offline, dim: o.dim, away: o.away,
      flat: round(o.flat), shut: round(o.shut), tilt: round(Math.acos(clamp(m[8], -1, 1)) * 180 / Math.PI),
      lean: [round(o.leanX), round(o.leanY)], lvl: round(o.lvl), voice: round(o.voice),
      centre: [round(places.rest.x + o.x), round(places.rest.y + o.y)], size: round(o.fit * o.s),
      main: round(2 * 131 * o.fit * o.s), travelling: !!o.trip, ghosts: o.ghosts.length,
      name: round(clamp((o.shut - 0.72) / 0.28, 0, 1) * (o.flatTo ? 1 : clamp(o.flat * 2 - 1, 0, 1))),
      axis: round(clamp(1 - clamp(o.flat, 0, 1) * 1.7, 0, 1)),
      lively: !!(o.trip && o.trip.lively), tripMs: o.trip ? o.trip.ms : 0,
      rate: {ticks: round(o.rate.ticks), arc: round(o.rate.arc), front: round(o.rate.front),
             front2: round(o.rate.front2)},
      busy: orbBusy(now), looping: o.raf !== 0, frames: o.frame, q: o.q,
      box: o.box ? [o.box.x, o.box.y, o.box.w, o.box.h] : null, k: K
    };
  }

  function makeCanvas() {                      // once: the canvas layer under the board, its orb and its corners
    if (canvas) {
      return canvas;
    }
    var html = document.documentElement;
    var el = make('div', '');
    el.id = 'canvas';
    var parts = makeOrb();
    el.appendChild(parts.orb);

    // top left: the wordmark (the window is dragged by it), the state word, a Send's hold with its Undo, the clock
    var tl = make('div', 'c-corner c-tl');
    var wordmark = make('div', 'c-word c-drag', CANVAS_WORDS.wordmark);
    wordmark.addEventListener('mousedown', function (event) {
      if (event.button === 0) {
        post('go', {to: 'drag'});
      }
    });
    var state = make('span', 'c-mono c-state');
    state.setAttribute('aria-live', 'polite');
    var hold = make('span', 'c-mono c-hold');
    hold.hidden = true;
    var undo = canvasButton('undo', CANVAS_WORDS.undo, '');
    var clockText = make('span', 'c-mono c-clock');
    var clockButton = button('c-mono c-clock', CANVAS_WORDS.day, function () { post('go', {to: 'day'}); });
    clockButton.hidden = true;
    tl.append(wordmark, state, hold, undo, clockText, clockButton);

    // top right: History, Clear view, the folded board | the screens | the desktop HUD, the window
    var tr = make('div', 'c-corner c-tr');
    var buttons = {};
    buttons.history = canvasButton('history', CANVAS_WORDS.history, '');
    buttons.now = canvasButton('now', CANVAS_WORDS.now, '');      // part 3B: the resting group back (go now)
    buttons.now.setAttribute('aria-label', CANVAS_WORDS.nowBack);
    var clear = canvasButton('clear', CANVAS_WORDS.clear, '', function () { post('clear', {}); });
    clear.setAttribute('aria-label', CANVAS_WORDS.clearAll);
    buttons.board = canvasButton('board', CANVAS_WORDS.board, '');
    buttons.board.setAttribute('aria-label', CANVAS_WORDS.boardBack);
    // part 2: Tidy (only while there is something to tidy) and Pinned (a filter, only while something is pinned)
    var tidyButton = canvasButton('tidy', TASK_WORDS.tidy, '', function () { tidy(); });
    tidyButton.setAttribute('aria-label', TASK_WORDS.tidyAll);
    var pinnedButton = canvasButton('pinned', TASK_WORDS.pinned, '', function () {
      setFilter(filter === 'pinned' ? 'all' : 'pinned');
    });
    var rule1 = make('div', 'c-rule'), rule2 = make('div', 'c-rule');
    tr.append(buttons.history, buttons.now, tidyButton, clear, pinnedButton, buttons.board, rule1);
    SCREEN_BUTTONS.forEach(function (word) {
      buttons[word] = canvasButton(word, CANVAS_WORDS[word], '');
      tr.appendChild(buttons[word]);
    });
    // part 3: the row is one line at every width - the least-used buttons fold under More while it would not fit
    var moreButton = canvasButton('more', CANVAS_WORDS.more, 'quiet', function (event) {
      toggleMore(undefined, !!event && event.detail === 0);
    });
    moreButton.setAttribute('aria-label', CANVAS_WORDS.moreAll);
    moreButton.setAttribute('aria-pressed', 'false');          // (pressed: its list is open)
    tr.appendChild(moreButton);
    buttons.desktop = canvasButton('desktop', CANVAS_WORDS.desktop, '');
    buttons.desktop.setAttribute('aria-label', CANVAS_WORDS.desktopSwitch);
    buttons.minimize = iconButton('minimize', 'minimize', CANVAS_WORDS.minimize);
    buttons.maximize = iconButton('maximize', 'window', CANVAS_WORDS.maximize);
    buttons.close = iconButton('close', 'close', CANVAS_WORDS.close);
    buttons.close.classList.add('c-close');
    // part 5B: its tip says it too, drawn by the page (its own words, as text; no title attribute) under the button
    var closeTip = make('span', 'c-tip', CANVAS_WORDS.closeTip);
    closeTip.setAttribute('aria-hidden', 'true');      // (the button's own name says it to a screen reader)
    var windowGroup = make('div', 'c-group');     // the switch and the window's own three stay together on a row
    windowGroup.append(rule2, buttons.desktop, buttons.minimize, buttons.maximize, buttons.close, closeTip);
    tr.appendChild(windowGroup);

    // bottom left: the microphone's level and Mute, "Hey Jarvis", REC and its Stop
    var bl = make('div', 'c-corner c-bl');
    var meter = make('div', 'c-meter');
    meter.setAttribute('aria-hidden', 'true');
    meter.hidden = true;
    var bars = [];
    for (var b = 0; b < METER_BARS; b += 1) {
      var bar = make('i', '');
      bars.push(bar);
      meter.appendChild(bar);
    }
    var levelWords = make('span', 'c-mono');
    levelWords.hidden = true;
    buttons.mute = canvasButton('mute', CANVAS_WORDS.mute, '');
    var wake = make('span', 'c-mono c-state c-wake');      // (part 3: its words whole, on two lines when narrow)
    wake.hidden = true;
    // the window brief: HEY JARVIS's mark and its state (listening, paused, can't hear you) on a line of its own
    var hear = make('span', 'c-hear');
    hear.hidden = true;
    var hearDot = make('i', 'c-hear-dot');
    hearDot.setAttribute('aria-hidden', 'true');
    var hearWord = make('span', 'c-mono c-hear-word');
    hear.append(hearDot, make('span', 'c-mono c-hear-mark', CANVAS_WORDS.heyJarvis), hearWord);
    // ... and the note when Jarvis can't hear the owner: what to do, with its one button (Settings > Meetings)
    var note = make('div', 'c-note');
    note.hidden = true;
    note.setAttribute('role', 'status');
    var noteText = make('p', 'c-note-text');
    var noteLead = make('span', '', DEAF_WORDS.lead), noteName = make('span', 'c-note-name');
    var noteEnd = make('span', '', DEAF_WORDS.end + ' '), notePick = make('span', '');
    buttons.mic_settings = canvasButton('mic_settings', DEAF_WORDS.button, 'need');   // (at the end of its words:
    buttons.mic_settings.setAttribute('aria-label', DEAF_WORDS.buttonAll);             // the note stays low)
    noteText.append(make('span', 'c-note-head', DEAF_WORDS.head + ' '), noteLead, noteName, noteEnd, notePick,
                    buttons.mic_settings);
    note.append(noteText);
    var rec = make('span', 'c-mono c-rec');
    rec.hidden = true;
    var stopRec = canvasButton('stop_rec', CANVAS_WORDS.stop, 'need');
    bl.append(note, meter, levelWords, buttons.mute, wake, hear, rec, stopRec);
    el.append(tl, tr, bl);

    canvas = {
      el: el, orb: parts.orb, pic: parts.pic, ctx: parts.ctx, tl: tl, tr: tr, bl: bl,
      state: state, hold: hold, undo: undo, clockText: clockText, clockButton: clockButton, buttons: buttons,
      clear: clear, tidy: tidyButton, pinned: pinnedButton, rules: [rule1, rule2], meter: meter, bars: bars,
      levelWords: levelWords, wake: wake, rec: rec, more: moreButton, menu: null, twins: new Map(), folded: [],
      hear: hear, hearWord: hearWord, note: note, noteLead: noteLead, noteName: noteName, noteEnd: noteEnd,
      notePick: notePick,
      stopRec: stopRec, form: '', orbState: '', muted: false, level: -1, hasMeter: false, shown: [], side: [0, 0]
    };
    // More's list: over the frames (outside the canvas's layer, which the board is drawn over), each folded button's
    // twin - pressing it presses the button itself
    var menu = make('div', 'c-menu');
    menu.id = 'c-menu';
    menu.hidden = true;
    menu.setAttribute('role', 'group');
    menu.setAttribute('aria-label', CANVAS_WORDS.moreAll);
    TOP_ROW.forEach(function (word) {
      if (TOP_FOLD.indexOf(word) < 0) {
        return;
      }
      var twin = button('c-btn', '', function () {
        toggleMore(false);
        topNode(word).click();
      });
      twin.hidden = true;
      menu.appendChild(twin);
      canvas.twins.set(word, twin);
    });
    menu.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        toggleMore(false);
        moreButton.focus({preventScroll: true});
      }
    });
    canvas.menu = menu;
    document.addEventListener('mousedown', function (event) {
      if (!menu.hidden && !menu.contains(event.target) && !moreButton.contains(event.target)) {
        toggleMore(false);
      }
    }, true);
    html.classList.add('canvas');
    html.classList.toggle('board-off', !deskOn);
    document.body.insertBefore(el, document.body.firstChild);    // first: the board is drawn over it
    document.body.appendChild(menu);
    watchCanvasPointer();
    document.addEventListener('visibilitychange', wake);     // seen again: it moves again
    document.addEventListener('visibilitychange', showPending);   // ... and what came meanwhile draws in (boot)
    document.addEventListener('visibilitychange', function () {   // ... and the window's own re-layout that follows is no move
      if (!document.hidden) {
        lay.shownAt = performance.now();
      }
    });
    setInterval(scheduleChrome, CHROME_CHECK_MS);            // (a font, a fold, an open big card: sent only if moved)
    placeCanvas();
    if (stripParts) {                          // (nothing is "above" on the canvas: a parked answer is just new)
      var pillWords = stripParts.pill.querySelector('.pill-words');
      if (pillWords) {
        pillWords.textContent = TASK_WORDS.newAnswer;
      }
    }
    schedulePack('full');                      // frames that came before it take their places on the grid
    return canvas;
  }

  function setLevels(level, voice) {
    var c = canvas;
    ORB.lvlTo = level / 100;                   // the tick ring and the main ring follow them (eased in stepOrb)
    ORB.voiceTo = voice / 100;
    if (level === c.level) {
      return;
    }
    c.level = level;
    var lit = c.orbState === 'listening' ? Math.round(level / 100 * METER_BARS) : 0;
    c.bars.forEach(function (bar, index) {
      bar.className = index < lit ? 'on' : (index === lit && lit > 0 ? 'edge' : '');
    });
    syncLevelWords();
  }

  function syncLevelWords() {                  // "LVL −52 DB" while the microphone is open (the app's own range), else idle
    var c = canvas;
    c.levelWords.hidden = !c.hasMeter;
    if (c.orbState === 'listening' && c.level >= 0) {
      c.levelWords.textContent = CANVAS_WORDS.level + MINUS + Math.round(60 - c.level / 100 * 50) + CANVAS_WORDS.db;
    } else {
      c.levelWords.textContent = CANVAS_WORDS.micIdle;
    }
  }

  HANDLERS.chrome = function (message) {       // the window brief: the pointer on the maximise button (Windows' own)
    if (!onlyKeys(message, ['type', 'hover']) || typeof message.hover !== 'boolean') {
      return drop('shape');
    }
    if (canvas) {
      canvas.buttons.maximize.classList.toggle('hot', message.hover);
    }
    return true;
  };

  // ---- the window brief: the top band for Windows' hit-test ----------------------------------------------------------
  // The window is a Windows window with its caption hidden: Windows asks the app what each point of it is (the edges,
  // the caption, the maximise button). The page's top band (the wordmark's row) is the caption, but for the page's own
  // controls in it; the maximise button is Windows' own maximise button (Snap Layouts on hover). The page says where
  // they are, in its own px, with the width it measured (the app uses it only while the view is that wide).

  var chromeSent = '', chromeTimer = 0;

  function chromeBox(node) {
    var r = node.getBoundingClientRect();
    var x = Math.max(0, Math.floor(r.left) - CHROME_PAD), y = Math.max(0, Math.floor(r.top) - CHROME_PAD);
    return [x, y, Math.ceil(r.right) + CHROME_PAD - x, Math.ceil(r.bottom) + CHROME_PAD - y];
  }

  function shownNode(node) {
    return !!node && !node.hidden && node.getClientRects().length > 0;
  }

  function chromeLook() {                      // the band as it is now ({w, bar, holes, max}; null: no canvas)
    var c = canvas;
    if (!c) {
      return null;
    }
    var holes = [];
    var nodes = Array.prototype.slice.call(c.tl.querySelectorAll('button'))
      .concat(Array.prototype.slice.call(c.tr.querySelectorAll('button')));
    nodes.forEach(function (node) {
      if (node !== c.buttons.maximize && shownNode(node) && node.getBoundingClientRect().top < BOARD_TOP) {
        holes.push(chromeBox(node));
      }
    });
    [c.menu].concat(Array.prototype.slice.call(document.querySelectorAll('.frame.big-card'))).forEach(function (node) {
      if (shownNode(node) && node.getBoundingClientRect().top < BOARD_TOP) {
        holes.push(chromeBox(node));          // More's list, an open big card: over the band, the page's own
      }
    });
    var mx = c.buttons.maximize;
    if (bigLayer && bigLayer.parentNode) {     // part 5B: open big - its backdrop covers the band: all the page's
      return {w: Math.round(window.innerWidth), bar: BOARD_TOP, holes: [[0, 0, Math.round(window.innerWidth), BOARD_TOP]],
              max: []};
    }
    return {w: Math.round(window.innerWidth), bar: BOARD_TOP, holes: holes.slice(0, CHROME_HOLES),
            max: shownNode(mx) && !mx.classList.contains('folded') ? chromeBox(mx) : []};
  }

  function reportChrome() {
    chromeTimer = 0;
    var look = chromeLook();
    if (!look) {
      return;
    }
    var text = JSON.stringify(look);
    if (text !== chromeSent) {
      chromeSent = text;
      post('chrome', look);
    }
  }

  function scheduleChrome() {
    if (canvas && !chromeTimer) {
      chromeTimer = setTimeout(reportChrome, CHROME_MS);
    }
  }

  HANDLERS.orb = function (message) {
    if (!onlyKeys(message, ['type', 'state', 'form', 'muted', 'offline', 'dim', 'away', 'level', 'voice'])
        || ORB_STATES.indexOf(message.state) < 0 || ORB_FORMS.indexOf(message.form) < 0
        || typeof message.muted !== 'boolean' || typeof message.offline !== 'boolean'
        || typeof message.dim !== 'boolean' || typeof message.away !== 'boolean'
        || !whole(message.level, 0, CANVAS_CAPS.level)
        || !whole(message.voice, 0, CANVAS_CAPS.level)) {
      return drop('shape');
    }
    var c = makeCanvas();
    if (message.state !== c.orbState || message.muted !== c.muted) {
      ORB_STATES.forEach(function (name) {
        c.orb.classList.toggle('s-' + name, name === message.state);
      });
      c.orbState = message.state;
      c.muted = message.muted;
      c.buttons.mute.textContent = message.muted ? CANVAS_WORDS.unmute : CANVAS_WORDS.mute;
      c.buttons.mute.classList.toggle('on', message.muted);
      c.buttons.mute.setAttribute('aria-pressed', message.muted ? 'true' : 'false');
      c.level = -1;                            // the meter and its words follow the new state
    }
    c.orb.classList.toggle('muted', message.muted);
    c.orb.classList.toggle('offline', message.offline);
    c.orb.classList.toggle('dimmed', message.dim);
    var o = ORB;
    if (message.offline !== o.offline) {
      o.sprites = {};                          // the light behind it in the other colour
    }
    o.state = message.state;
    o.muted = message.muted;
    o.offline = message.offline;
    o.dim = message.dim;
    o.away = message.away;
    setLevels(message.level, message.voice);
    setFormSoon(message.form);
    if (K === 0) {                             // off: the state's lean at once
      var lean = LEANS[o.state] || [0, 0];
      o.leanX = o.flatTo ? 0 : lean[0];
      o.leanY = o.flatTo ? 0 : lean[1];
    }
    wake();
    return true;
  };

  HANDLERS.canvas = function (message) {
    var hearState = message && message.hear !== undefined ? message.hear : '';
    var deaf = message && message.deaf !== undefined ? message.deaf : false;
    var mic = message && message.mic !== undefined ? message.mic : '';
    var side = message && message.side !== undefined ? message.side : [0, 0];
    if (HEAR_STATES.indexOf(hearState) < 0 || typeof deaf !== 'boolean' || !words(mic, CANVAS_CAPS.mic)
        || !list(side, 2) || side.length !== 2 || !whole(side[0], 0, CANVAS_CAPS.side)
        || !whole(side[1], 0, CANVAS_CAPS.side)) {
      return drop('shape');
    }
    if (!onlyKeys(message, ['type', 'clock', 'word', 'tone', 'approvals', 'buttons', 'briefing_new', 'hold', 'rec',
                            'wake', 'meter', 'hear', 'deaf', 'mic', 'side'])
        || !words(message.clock, CANVAS_CAPS.clock) || !words(message.word, CANVAS_CAPS.word)
        || CANVAS_TONES.indexOf(message.tone) < 0 || !whole(message.approvals, 0, CANVAS_CAPS.approvals)
        || !list(message.buttons, CANVAS_BUTTONS.length) || typeof message.briefing_new !== 'boolean'
        || !words(message.hold, CANVAS_CAPS.hold) || !words(message.rec, CANVAS_CAPS.rec)
        || !words(message.wake, CANVAS_CAPS.wake) || typeof message.meter !== 'boolean') {
      return drop('shape');
    }
    var shown = message.buttons;
    if (!shown.every(function (word, index) {
      return typeof word === 'string' && CANVAS_BUTTONS.indexOf(word) >= 0 && shown.indexOf(word) === index;
    })) {
      return drop('shape');
    }
    var c = makeCanvas();
    c.shown = shown.slice();
    // part 5B: the offer's or the error's tile at the top left of the frames' area (the app's own widget): no frame,
    // no task card and no group's head goes under it; a change packs everything again
    var sideNow = side[0] > 0 && side[1] > 0 ? [side[0], side[1]] : [0, 0];
    if (sideNow[0] !== c.side[0] || sideNow[1] !== c.side[1]) {
      c.side = sideNow;
      schedulePack('full');
    }
    Object.keys(c.buttons).forEach(function (word) {
      c.buttons[word].hidden = shown.indexOf(word) < 0;
    });
    c.state.textContent = message.word;
    c.state.classList.toggle('amber', message.tone === 'amber');
    c.state.classList.toggle('steel', message.tone === 'steel');
    c.state.hidden = !message.word;
    var day = shown.indexOf('day') >= 0;       // the clock opens the Day view only while that works
    c.clockText.textContent = message.clock;
    c.clockButton.textContent = message.clock;
    c.clockText.hidden = day || !message.clock;
    c.clockButton.hidden = !day || !message.clock;
    var approvals = c.buttons.approvals;
    approvals.textContent = message.approvals ? CANVAS_WORDS.approvals + ' ' + message.approvals : CANVAS_WORDS.approvals;
    approvals.classList.toggle('need', message.approvals > 0);
    approvals.setAttribute('aria-label', message.approvals
      ? CANVAS_WORDS.approvals + ', ' + message.approvals + CANVAS_WORDS.approvalsWait : CANVAS_WORDS.approvals);
    c.buttons.briefing.classList.toggle('new', message.briefing_new);
    c.buttons.briefing.setAttribute('aria-label', message.briefing_new ? CANVAS_WORDS.briefingNew : CANVAS_WORDS.briefing);
    c.hold.textContent = message.hold;
    c.hold.hidden = !message.hold;
    c.undo.hidden = !message.hold;
    c.rec.textContent = message.rec;
    c.rec.hidden = !message.rec;
    c.stopRec.hidden = !message.rec;
    // "Hey Jarvis": its mark and the page's own word for listening, paused and can't hear you (amber); else its few
    // words as the app gives them (the window brief)
    var badge = hearState === 'listening' || hearState === 'paused' || hearState === 'cant_hear'
      || hearState === 'hearing';
    c.wake.textContent = badge ? '' : message.wake;
    c.wake.hidden = badge || !message.wake;
    c.hear.hidden = !badge;
    ['listening', 'paused', 'cant_hear', 'hearing'].forEach(function (name) {
      c.hear.classList.toggle('s-' + name, name === hearState);
    });
    c.hearWord.textContent = badge ? HEAR_WORDS[hearState] : '';
    // the note: "Jarvis can't hear you. The microphone is <its name>. Pick yours in Settings > Meetings." (the name on
    // screen only, as text)
    c.note.hidden = !deaf;
    c.noteName.textContent = deaf ? mic : '';
    c.noteLead.hidden = c.noteEnd.hidden = !(deaf && mic);
    c.notePick.textContent = mic ? DEAF_WORDS.pick : DEAF_WORDS.pickAny;
    c.buttons.mic_settings.hidden = !deaf || shown.indexOf('mic_settings') < 0;
    c.hasMeter = message.meter;
    c.meter.hidden = !message.meter;
    syncGoButtons();                           // part 3: the resting frames' buttons show only while theirs work
    syncLevelWords();
    syncCanvasBoard();
    return true;
  };

  function syncCanvasBoard() {                 // Clear view only while the board shows frames; the rules between groups
    var c = canvas;
    if (!c) {
      return;
    }
    document.documentElement.classList.toggle('board-off', !deskOn);
    c.clear.hidden = !(deskOn && barFrames > 0);
    c.tidy.hidden = !(deskOn && lay.untidy);
    var only = filter === 'pinned';
    c.pinned.hidden = !(deskOn && (barPinned > 0 || only));
    c.pinned.textContent = barPinned ? TASK_WORDS.pinned + ' ' + barPinned : TASK_WORDS.pinned;
    c.pinned.classList.toggle('on', only);
    c.pinned.setAttribute('aria-pressed', only ? 'true' : 'false');
    c.pinned.setAttribute('aria-label', TASK_WORDS.pinnedOnly);
    c.rules[0].hidden = false;
    c.rules[1].hidden = ['desktop', 'minimize', 'maximize', 'close'].every(function (word) {
      return c.shown.indexOf(word) < 0;
    });
    placeCanvas();
  }

  function overBoard(event) {                  // the pointer is on a frame (the canvas between the frames is not
    var node = event.target;                   // the board: part 2, the frames are spread over the whole of it)
    return deskOn && !!node && !!node.closest && !!node.closest('.frame');
  }

  function inCanvasChrome(node) {              // the orb's layer and its corner buttons: not the board
    return !!canvas && !!node && canvas.el.contains(node);
  }

  function watchCanvasPointer() {              // on the canvas "the owner at the board" means over the board's box
    document.addEventListener('mousemove', function (event) {
      var over = overBoard(event);
      if (over !== reading.pointer) {
        reading.pointer = over;
        sendReading(true);
      }
    }, {passive: true});
  }

  function focusControls() {                   // F6: the first corner button that shows
    if (!canvas) {
      return false;
    }
    var stops = Array.prototype.filter.call(canvas.el.querySelectorAll('button'), function (node) {
      return !node.hidden && node.getClientRects().length > 0;       // (a button folded under More is not one)
    });
    if (!stops.length) {
      return false;
    }
    stops[0].focus({preventScroll: true});
    return true;
  }

  // ---- the canvas, part 2 (PLAN-canvas part 2): frames across the screen ---------------------------------------------
  // On the canvas the board's frames are not a column: this page places each one on a grid of GRID_COLS columns over
  // the whole area between the top controls and the caption's strip (<body>'s box there: board.css). The area is cut
  // into rows and each row into sub-rows ("lines"): a frame takes a row at least, and as many lines more as what it
  // holds needs (up to two or three rows; a wide table or a long timeline twice the columns), and a folded one (a
  // tile: the board's satellite, its title and its fact) one line. The grid is as roomy as what is shown allows (densities: fewer, larger cells while few frames
  // are up); when not everything fits at the finest grid, frames fold to tiles, the oldest answer's first, never a
  // pinned one while anything else can fold. The orb's corner is never given to a frame. A group's first full frame
  // carries the group's head tile - a slim strip over it, in its own place's top HEAD_H px (the task card, shrunk,
  // once its answer arrived). Nothing scrolls.
  // What stays put: a close, a bring back, a pin and an opened tile never move the other frames (keepPack); a new
  // answer, a resize, the Pinned filter, Clear view and Tidy pack everything again (canonical). "Something to tidy"
  // means: a fresh pack would place something differently than it is now.
  // Frames glide to their new places with a spring (lively), without its overshoot (calm) or cut (off).
  //
  // MEASURED (the web engine has no GPU): everything here that moves - six or twelve frames booting, all of them
  // gliding at once, Clear view's lines - holds 58 to 60 frames a second at 1920 x 1080, as long as the frames'
  // area (<body> on the canvas) has NO ground of its own: an opaque background on that box, now the whole canvas,
  // halved the rate of everything moving on or under it (board.css says so where it is cleared).

  var GRID_COLS = 12, ROW_MIN = 165, ROW_MAX = 300, SPAN_TARGET = 410, SPAN_MAX = 640, TILE_MIN = 200, TILE_MAX = 480,
      LINE_TARGET = 54;
  var SPANS = [2, 3, 4, 6, 12];
  var SPREAD_MOST = 3, SPREAD_MAX = 940;       // part 3: up to three frames take up to this width each (spread)
  var HEAD_H = 30, HEAD_GAP = 8;               // a group's head tile over its first frame, and the gap under it
  var PACK_MS = 30;                            // a burst of messages is placed once
  // An arriving frame boots: its outline draws itself from one corner, a scan line wipes down it, the content comes
  // in behind the line, the heading decodes, numbers count up, bars grow a little past their end (board.css has the
  // drawn part; the words and numbers are set here). Frames of one arrival boot one after another.
  var BOOT = {first: 60, stagger: 90, outline: 420, content: 260, decode: 520, count: 700, total: 1050, max: 12};
  var GLIDE_MS = 560, FOLD_MS = 260, LINE_MS = 460, LINE_STAGGER = 26, SHRINK_MS = 360;
  var DECODE_GLYPHS = 'ABCDEFGHJKLMNPQRSTUVWXYZ0123456789#/+';
  var COUNT_TEXT = /^([+\-−]?[$€£]?)([0-9][0-9,]*)(\.[0-9]+)?([kMBT%]?)$/;
  var TASK_STATES = ['working', 'done', 'gone'];
  var TASK_CAPS = {title: 40, words: 60, seconds: 86400, count: 99};
  var TASK_BLOCKS = 10, CARD_WIDTH = 372;
  var TASK_WORDS = {stop: 'Stop', step: ' step', steps: ' steps', source: ' source', sources: ' sources',
                    more: 'More · Enter', tidy: 'Tidy', pinned: 'Pinned', newAnswer: 'New answer',
                    tidyAll: 'Tidy: put every frame back in its place',
                    pinnedOnly: 'Show the pinned frames only'};
  var lay = {timer: 0, mode: '', cells: new Map(), heads: new Map(), m: null, untidy: false, hold: 0, formTimer: 0,
             over: 0, packs: 0, heads_made: 0, adopted: 0, packedAt: null, shownAt: -1e6, snap: false, still: false};
  // The page is shown again after another screen (Settings -> Home): the window lays itself out once more, in two sizes a
  // moment apart (the page hears the size of the visit to the other screen, then its own), and packing for each put the
  // frames in a layout for the wrong size and glided them there and back. That is the window settling, not the owner moving
  // anything: for SHOWN_QUIET_MS after the page is shown, a resize waits until the sizes stop (SETTLE_MS), packs once for the
  // size it ended at (the same places as before: nothing moves) and, if the places did change, puts the frames there with
  // no glide. A pack on a hidden page is without glide too (it would play on the first frame shown).
  var SHOWN_QUIET_MS = 1000, SETTLE_MS = 250;
  var placed = new WeakMap();                  // an element -> the box it was last given (px, in the board's own box)
  var card = null;                             // the task card while Jarvis works (makeHead's parts)

  // ---- the grid -------------------------------------------------------------------------------------------------------

  function gridGap() {
    return root.clientWidth < 1100 ? 10 : 14;
  }

  function gridMetrics(span, rows, tight, narrow) {     // one grid: a frame ``span`` columns wide, ``rows`` rows of lines
    var w = root.clientWidth, h = root.clientHeight, gap = gridGap();
    var unit = (w + gap) / GRID_COLS;
    var rowH = (h - (rows - 1) * gap) / rows;
    var sub = clamp(Math.round((rowH + gap) / (LINE_TARGET + gap)), 2, 6) + (tight ? 1 : 0);
    var tile = span;                           // a tile is as wide as a frame (they line up), unless frames are
    if (tight || narrow || span * unit - gap > TILE_MAX) {     // wide here or room is short: the narrowest that reads
      SPANS.forEach(function (width) {
        if (width < tile && width * unit - gap >= TILE_MIN) {
          tile = Math.min(tile, width);
        }
      });
    }
    return {w: w, h: h, gap: gap, unit: unit, span: span, rows: rows, rowH: rowH, sub: sub,
            subH: (rowH - (sub - 1) * gap) / sub, tile: tile, lines: rows * sub, tight: !!tight};
  }

  function densities() {                       // the grids this size offers, the roomiest first; the last is the finest
    var w = root.clientWidth, h = root.clientHeight, gap = gridGap(), unit = (w + gap) / GRID_COLS;
    var want = SPAN_TARGET / unit;
    var base = SPANS.reduce(function (best, width) {
      return Math.abs(width - want) < Math.abs(best - want) ? width : best;
    }, SPANS[0]);
    var most = Math.max(1, Math.floor((h + gap) / (ROW_MIN + gap)));
    if (h >= 300 && most < 2) {
      most = 2;
    }
    var fewest = Math.max(1, Math.min(most, Math.ceil((h + gap) / (ROW_MAX + gap))));
    var found = [];
    SPANS.forEach(function (width) {
      if (width < base || (width > base && width * unit - gap > SPAN_MAX)) {
        return;
      }
      for (var rows = fewest; rows <= most; rows += 1) {
        found.push({span: width, rows: rows, area: (width * unit - gap) * ((h - (rows - 1) * gap) / rows)});
      }
    });
    found.sort(function (a, b) { return b.area - a.area; });
    return found;
  }

  function sideBox() {                         // part 5B: the app's side tile, in the board's own box (null: none)
    var side = canvas ? canvas.side : null;
    return side && side[0] > 0 && side[1] > 0 ? {x: 0, y: 0, w: side[0], h: side[1]} : null;
  }

  function blockedCells(m) {                   // the orb's corner and the side tile: no frame is ever placed over them
    var occ = new Uint8Array(GRID_COLS * m.lines);
    var box = root.getBoundingClientRect(), places = orbPlaces();
    var reach = STAGE * CORNER_SCALE * clamp(places.fit, 0.8, 1) * 0.36 + 16;
    var left = window.innerWidth - CORNER_INSET - reach - box.left;
    var top = window.innerHeight - CORNER_INSET - reach - box.top;
    var side = sideBox();
    for (var line = 0; line < m.lines; line += 1) {
      for (var col = 0; col < GRID_COLS; col += 1) {
        if ((col + 1) * m.unit - m.gap > left && (line + 1) * (m.subH + m.gap) - m.gap > top) {
          occ[line * GRID_COLS + col] = 1;
        }
        if (side && col * m.unit < side.w + m.gap && line * (m.subH + m.gap) < side.h + m.gap) {
          occ[line * GRID_COLS + col] = 1;
        }
      }
    }
    return occ;
  }

  function cellsFree(occ, cell) {
    for (var line = cell.cy; line < cell.cy + cell.ch; line += 1) {
      for (var col = cell.cx; col < cell.cx + cell.cw; col += 1) {
        if (occ[line * GRID_COLS + col]) {
          return false;
        }
      }
    }
    return true;
  }

  function takeCells(occ, cell) {
    for (var line = cell.cy; line < cell.cy + cell.ch; line += 1) {
      for (var col = cell.cx; col < cell.cx + cell.cw; col += 1) {
        occ[line * GRID_COLS + col] = 1;
      }
    }
  }

  function firstFit(occ, m, cw, ch, step, from) {   // the first free place in reading order, from the top left
    var startY = from ? from.cy : 0;               // (part 5B: or from ``from`` on - never before it)
    for (var cy = startY; cy + ch <= m.lines; cy += step) {
      for (var cx = from && cy === from.cy ? from.cx : 0; cx + cw <= GRID_COLS; cx += 1) {
        var cell = {cx: cx, cy: cy, cw: cw, ch: ch};
        if (cellsFree(occ, cell)) {
          takeCells(occ, cell);
          return cell;
        }
      }
    }
    return null;
  }

  // ---- what is placed: the frames shown, their sizes ---------------------------------------------------------------

  function packItems() {                       // the frames the canvas shows, in board order (closed ones too: their
    var list = [];                             // row keeps their place until the app takes them away)
    Array.prototype.forEach.call(root.querySelectorAll('.frame'), function (node) {
      var rec = records.get(node);
      if (current(rec) && !rec.away && !parked(rec) && !(rec.group && !groups.has(rec.group))) {
        list.push(rec);
      }
    });
    return list;
  }

  function isWideKind(rec) {                   // a wide table, a long timeline (its nodes in one row): twice the columns
    var data = rec.data, body = data && data.body;
    if (!body || data.status !== 'ok') {
      return false;
    }
    return rec.kind === 'review' || (rec.kind === 'table' && body.columns.length >= 4)
      || (rec.kind === 'timeline' && body.nodes.length > 4);
  }

  function frameCols(rec, m) {
    return isWideKind(rec) ? Math.min(GRID_COLS, m.span * 2) : m.span;
  }

  function colsPx(cols, m) {
    return Math.round(cols * m.unit - m.gap);
  }

  function measure(list, m, wide) {            // each frame's own height at the width its place would have (``wide``:
    var todo = list.filter(function (rec) {    // that many columns, the resting group's rows); what it looks like now
      var px = colsPx(wide || frameCols(rec, m), m);     // is put back at once (nothing is painted in between)
      if (!rec.nat || rec.nat.rev !== rec.rev) {
        rec.nat = {rev: rec.rev, sizes: {}};
      }
      return !rec.closed && rec.nat.sizes[px] === undefined;
    });
    if (!todo.length) {
      return;
    }
    var was = todo.map(function (rec) {
      var el = rec.el, cols = wide || frameCols(rec, m);
      var keep = {w: el.style.width, h: el.style.height, sat: el.classList.contains('sat'),
                  wide: el.classList.contains('wide'), cut: el.classList.contains('cut')};
      el.classList.add('measuring');
      el.classList.remove('sat', 'cut');
      el.classList.toggle('wide', cols > m.span);
      el.style.width = colsPx(cols, m) + 'px';
      el.style.height = 'auto';
      return keep;
    });
    todo.forEach(function (rec) {
      rec.nat.sizes[colsPx(wide || frameCols(rec, m), m)] = rec.el.offsetHeight;
    });
    todo.forEach(function (rec, index) {
      var el = rec.el, keep = was[index];
      el.classList.remove('measuring');
      el.classList.toggle('sat', keep.sat);
      el.classList.toggle('wide', keep.wide);
      el.classList.toggle('cut', keep.cut);
      el.style.width = keep.w;
      el.style.height = keep.h;
    });
  }

  var SHORT_KINDS = {approvals: true, agents: true, todos: true, capture: true, briefing: true, settings: true, hackathons: true, review: true};   // as tall as their rows

  function frameLines(rec, m, headed, wide) { // the lines a frame takes: a row at least, more for what it holds
    var most = Math.min(m.rows, m.rows >= 4 ? 3 : 2) * m.sub;      // (its group's head over it counted; ``wide``:
    if (rec.kind === 'review') {               // the weekly review: a strip over two columns, as tall as they are (a screen at most)
      most = m.rows * m.sub;
    }
    if (rec.kind === 'picture' && rec.data && rec.data.status === 'ok') {     // its width in columns, else its own)
      return Math.min(m.rows, 2) * m.sub;      // a page picture: two rows, the picture filling them
    }
    var need = (rec.nat && rec.nat.sizes[colsPx(wide || frameCols(rec, m), m)]) || 0;
    if (headed) {
      need += HEAD_H + HEAD_GAP;
    }
    // Part 3B: a frame that says there is nothing ("Nothing booked today", an emptied list) is only as tall as its
    // words, never a row of empty box. Part 5A: so are a failed frame (its warning and why: nothing else) and the
    // lists that may hold a line or two - "Waits for your OK", Agents and To-dos (part 3's leftover: a short one kept
    // a whole row of empty room at its foot).
    var least = rec.data && (rec.data.status === 'empty' || rec.data.status === 'failed' || SHORT_KINDS[rec.kind])
      ? 1 : m.sub;
    return clamp(Math.ceil((need + m.gap - 1) / (m.subH + m.gap)), least, most);
  }

  function foldOrder(list, reset) {            // who folds first: the oldest answer's frames, each from its end; one
    var plain = [], opened = [], pinned = [];  // the owner opened after them; a pinned one only when nothing else can
    list.slice().reverse().forEach(function (rec) {
      if (rec.closed) {
        return;
      }
      if (rec.pinned) {
        pinned.push(rec);
      } else if (rec.expanded && !reset) {
        opened.push(rec);
      } else {
        plain.push(rec);
      }
    });
    return plain.concat(opened, pinned);
  }

  // ---- the resting group's rows -------------------------------------------------------------------------------------
  // The resting group "Now" (its group message says "rest") is laid out in even rows, not frame by frame: as many
  // across as the width gives each frame at least SPAN_TARGET px (or the grid's own frame width, when narrower), the
  // frames shared out over the fewest rows so no row is left with a lone frame (4 across 3 -> 2 + 2, 5 -> 3 + 2), each
  // row's frames as wide as the row allows (the 12 columns shared out; one row alone at most SPREAD_MAX px a frame;
  // a row the orb's corner cuts into a little narrower, never under restLeast) and all as tall as the row's tallest,
  // its head tile over the whole first row; rows narrower than the grid centred, all or none. When the rows do not hold
  // every frame whole but placing the frames one by one at their own heights (as any group's) does, that placement is
  // used (a small window: nothing folds that would fit); when neither does, the rows, and the group's last frames fold
  // to tiles, as any group's do. A close leaves its gap (Tidy packs
  // again), but while the group is alone on the canvas a frame that comes or goes makes its rows again (keepPack).

  function restGroup(rec) {                    // the frame belongs to the resting group
    var group = rec.group ? groups.get(rec.group) : null;
    return !!(group && group.rest);
  }

  function restLeast(m) {                      // the narrowest a resting frame is made: SPAN_TARGET, or the grid's own
    return Math.min(SPAN_TARGET, colsPx(m.span, m));                            // frame width when that is narrower
  }

  function restAcross(m) {                     // how many frames a row of the resting group holds at this width
    var least = restLeast(m), across = 1;
    [2, 3, 4, 6].forEach(function (count) {
      if (colsPx(GRID_COLS / count, m) >= least) {
        across = count;
      }
    });
    return across;
  }

  function restCounts(count, across) {         // the frames of each row: the fewest rows, the fuller ones first
    var rows = Math.ceil(count / across), counts = [];
    for (var row = 0; row < rows; row += 1) {
      counts.push(Math.floor(count / rows) + (row < count % rows ? 1 : 0));
    }
    return counts;
  }

  function restSpot(occ, m, frames, first, line, last, narrow) {   // one row: its frames as wide as they can be where
    var wide = Math.floor(GRID_COLS / frames.length);     // they fit whole (narrower, never under restLeast, where the
    if (narrow) {                              // tiles must find room beside them: no wider than any group's frame
      wide = Math.min(wide, m.span);
    }
    while (first === 'alone' && wide > 1 && colsPx(wide, m) > SPREAD_MAX) {   // orb's corner takes the row's end)
      wide -= 1;                               // one row alone: no frame wider than a spread one
    }
    for (var most = wide; wide >= 1 && (wide === most || colsPx(wide, m) >= restLeast(m)); wide -= 1) {
      measure(frames, m, wide);
      var lines = 0, used = wide * frames.length;
      frames.forEach(function (rec) {
        lines = Math.max(lines, frameLines(rec, m, !!first, wide));
      });
      for (var cy = line; cy + lines <= m.lines; cy += 1) {
        for (var cx = last && cy === last.cy ? last.cx : 0; cx + used <= GRID_COLS; cx += 1) {
          if (cellsFree(occ, {cx: cx, cy: cy, cw: used, ch: lines})) {
            return {cx: cx, cy: cy, cw: used, ch: lines, wide: wide};
          }
        }
      }
    }
    return null;
  }

  function restRows(occ, m, members, from, narrow) {   // the group's frames in even rows, from ``from`` on; null: no room
    // The weekly review (one frame: a strip over two columns) has the first row to itself, the full width, when other frames follow it.
    var lead = members.filter(function (rec) { return rec.kind === 'review'; }).slice(0, 1);
    var others = lead.length && members.length > 1 ? members.filter(function (rec) { return rec !== lead[0]; }) : members.slice();
    var rowsOfFrames = lead.length && members.length > 1 ? [lead] : [];
    restCounts(others.length, restAcross(m)).forEach(function (count) {
      rowsOfFrames.push(others.splice(0, count));
    });
    var cells = new Map(), spots = [];
    var line = from ? from.cy : 0, last = from;
    for (var row = 0; row < rowsOfFrames.length; row += 1) {
      var frames = rowsOfFrames[row];
      var spot = restSpot(occ, m, frames, row > 0 ? '' : (rowsOfFrames.length === 1 ? 'alone' : 'first'), line, last, narrow);
      if (!spot) {
        return null;
      }
      takeCells(occ, spot);
      spots.push({spot: spot, frames: frames});
      line = spot.cy + spot.ch;
      last = {cy: spot.cy, cx: spot.cx + spot.cw - spot.wide};
    }
    // Rows narrower than the grid are centred - all of them, or none when one cannot be (the orb's corner, a frame
    // beside it): the block stays one block.
    var centred = spots.every(function (one) {
      var spot = one.spot;
      return spot.cw >= GRID_COLS || (spot.cx === 0
        && cellsFree(occ, {cx: spot.cw, cy: spot.cy, cw: GRID_COLS - spot.cw, ch: spot.ch}));
    });
    spots.forEach(function (one, index) {
      var spot = one.spot, dx = centred ? Math.floor((GRID_COLS - spot.cw) * m.unit / 2) : 0;
      one.frames.forEach(function (rec, place) {
        var cell = {cx: spot.cx + place * spot.wide, cy: spot.cy, cw: spot.wide, ch: spot.ch, kind: 'full'};
        if (index === 0) {
          cell.top = HEAD_H + HEAD_GAP;        // the head tile goes over the whole row: each frame under it
        }
        if (dx) {
          cell.dx = dx;
        }
        cells.set(rec.el, cell);
      });
    });
    var head = spots[0].frames[0].el;
    cells.get(head).headCols = spots[0].spot.cw;
    return {cells: cells, head: head, after: last};
  }

  // ---- the pack -----------------------------------------------------------------------------------------------------

  function tryPack(list, m, folded, withCard, lenient, plain, narrow) {   // (``plain``: the resting group placed as any
                                               // other; ``narrow``: its rows no wider than a frame of any group)
    var occ = blockedCells(m), cells = new Map(), heads = new Map(), headed = new Set(), ok = true, over = 0;
    var rested = new Set(), rest = false;      // the resting groups laid out in rows (each once, at its first frame)
    var after = null;                          // part 5B: the last frame's place - the next goes at or after it, so a
    if (withCard) {                            // group's frames stay together and in their order
      var spot = firstFit(occ, m, m.span, m.sub, 1);
      if (!spot) {
        return null;
      }
      spot.kind = 'card';
      cells.set(card.el, spot);
    }
    list.forEach(function (rec) {              // first the frames, each on whole rows
      if (!ok || rec.closed || folded.has(rec) || rested.has(rec.group)) {
        return;
      }
      if (!plain && restGroup(rec)) {          // the resting group: all its whole frames at once, in even rows
        rested.add(rec.group);
        var laid = restRows(occ, m, list.filter(function (one) {
          return one.group === rec.group && !one.closed && !folded.has(one);
        }), after, narrow);
        if (!laid) {
          ok = false;
          return;
        }
        laid.cells.forEach(function (cell, el) {
          cells.set(el, cell);
        });
        headed.add(rec.group);
        heads.set(rec.group, laid.head);
        after = laid.after;
        rest = true;
        return;
      }
      var head = !!rec.group && !headed.has(rec.group);
      var cols = frameCols(rec, m);
      var cell = firstFit(occ, m, cols, frameLines(rec, m, head), 1, after);
      if (!cell) {
        ok = false;
        return;
      }
      after = {cy: cell.cy, cx: cell.cx};
      if (head) {                              // its group's head tile takes the top of its place
        headed.add(rec.group);
        heads.set(rec.group, rec.el);
        cell.top = HEAD_H + HEAD_GAP;
      }
      cell.kind = 'full';
      cells.set(rec.el, cell);
    });
    if (!ok) {
      return null;
    }
    list.forEach(function (rec) {              // then the tiles, into what is left
      if (!(rec.closed || folded.has(rec))) {
        return;
      }
      var cell = ok || lenient ? firstFit(occ, m, m.tile, 1, 1) : null;
      if (!cell) {
        ok = false;
        over += 1;
        return;
      }
      cell.kind = 'tile';
      cells.set(rec.el, cell);
    });
    if (!ok && !lenient && !narrow && rest && folded.size && list.some(function (rec) {
      return rec.expanded && !rec.closed && !folded.has(rec) && restGroup(rec);
    })) {
      // The resting group's rows left the tiles no room (a lone frame the owner opened spreads over most of the
      // width): once more with its rows as wide as any group's frame, so the frame he opened opens instead of folding
      // back. Only then: a layout nobody opened anything in stays as it was.
      return tryPack(list, m, folded, withCard, lenient, plain, true);
    }
    return ok || lenient ? {m: m, cells: cells, heads: heads, over: over, rest: rest} : null;
  }

  function canonical(list, withCard, reset) {  // a fresh pack: the roomiest grid that holds everything; else the
    var none = new Set(), options = densities(), found = null, m = null;   // finest, the oldest folded until it does
    var finest = options[options.length - 1];
    // Every frame whole: the resting group in its even rows (at any grid, then the finest with its lines a little
    // lower); when those rows cannot hold all of it whole, its frames placed one by one at their own heights, as any
    // group's, if that holds them all whole (a small window); only when neither does, the even rows and the fold.
    var resting = list.some(function (rec) { return !rec.closed && restGroup(rec); });
    var ways = resting ? [false, true] : [false];
    for (var pass = 0; pass < ways.length; pass += 1) {
      for (var index = 0; index <= options.length; index += 1) {
        m = index < options.length ? gridMetrics(options[index].span, options[index].rows, false)
          : gridMetrics(finest.span, finest.rows, true);
        measure(list, m);
        found = tryPack(list, m, none, withCard, false, ways[pass]);
        if (found) {
          return withCard || index === options.length ? found : spread(found, list);
        }
      }
    }
    // Not everything fits whole: the finest grid, the oldest folded one by one until it does - with tiles as wide
    // as the frames, with narrow ones, then with every line a little lower; the way that folds the fewest is taken.
    var order = foldOrder(list, reset), folded = none, best = null;
    for (var way = 0; way < 3; way += 1) {
      m = gridMetrics(finest.span, finest.rows, way === 2, way === 1);
      measure(list, m);
      folded = new Set();
      for (var count = 0; count <= order.length; count += 1) {
        found = tryPack(list, m, folded, withCard, false);
        if (found) {
          for (var back = count - 1; back >= 0; back -= 1) {     // one that folded for another's sake may be whole
            folded.delete(order[back]);                          // after all (the newest of them first)
            var again = tryPack(list, m, folded, withCard, false);
            if (again) {
              found = again;
            } else {
              folded.add(order[back]);
            }
          }
          found.folds = folded.size;
          if (!best || found.folds < best.folds) {
            best = found;
          }
          break;
        }
        if (count < order.length) {
          folded.add(order[count]);
        }
      }
    }
    if (best) {
      return best;
    }
    return tryPack(list, m, folded, false, true);     // more than even tiles have room for: what fits, the rest counted
  }

  function oneBand(found) {                    // every frame whole, side by side in the top band: its columns used
    var used = 0, ok = found.cells.size > 0;
    found.cells.forEach(function (cell) {
      ok = ok && cell.kind === 'full' && cell.cy === 0;
      used = Math.max(used, cell.cx + cell.cw);
    });
    return ok ? used : 0;
  }

  function spread(found, list) {               // part 3: one to three frames use the screen - each wider (up to
    var count = list.filter(function (rec) { return !rec.closed; }).length;     // SPREAD_MAX) while they still stand
    if (count < 1 || count > SPREAD_MOST || found.rest || !oneBand(found)) {    // side by side, then the band centred
      return found;                            // (the resting group's rows are already as wide as they may be)
    }
    var best = found;
    SPANS.forEach(function (width) {
      var m = best.m;
      if (width <= m.span || width * m.unit - m.gap > SPREAD_MAX) {
        return;
      }
      var wider = gridMetrics(width, m.rows, false);
      measure(list, wider);
      var tried = tryPack(list, wider, new Set(), false, false);
      if (tried && oneBand(tried)) {
        best = tried;
      }
    });
    var m = best.m, dx = Math.floor((GRID_COLS - oneBand(best)) * m.unit / 2);
    if (dx > 0) {                              // centred - unless that would put a frame on the orb's corner
      var area = root.getBoundingClientRect(), places = orbPlaces();
      var reach = STAGE * CORNER_SCALE * clamp(places.fit, 0.8, 1) * 0.36 + 16;
      var orbLeft = window.innerWidth - CORNER_INSET - reach - area.left;
      var orbTop = window.innerHeight - CORNER_INSET - reach - area.top;
      var clear = true;
      best.cells.forEach(function (cell) {
        var box = cellBox(cell, m);
        clear = clear && !(box.x + dx + box.w > orbLeft && box.y + box.h > orbTop);
      });
      if (clear) {
        best.cells.forEach(function (cell) {
          cell.dx = dx;
        });
      }
    }
    return best;
  }

  function keepPack(list, withCard) {          // what is placed stays; what is new, or was opened, takes a free place
    var m = lay.m;
    if (!m || m.w !== root.clientWidth || m.h !== root.clientHeight) {
      return null;
    }
    measure(list, m);
    var occ = blockedCells(m), cells = new Map(), heads = new Map(), todo = [], ok = true;
    if (withCard) {
      var had = lay.cells.get(card.el);
      if (had) {
        cells.set(card.el, had);
        takeCells(occ, had);
      } else {
        todo.push(null);
      }
    }
    list.forEach(function (rec) {
      var was = lay.cells.get(rec.el);
      var full = rec.closed ? !!was && was.kind === 'full' : (!rec.fold || rec.pinned || rec.expanded);
      if (was && (was.kind === 'full') === full) {
        cells.set(rec.el, was);
        takeCells(occ, was);
      } else {
        todo.push({rec: rec, full: full});
      }
    });
    var shifted = false;
    cells.forEach(function (cell) {
      shifted = shifted || !!cell.dx;
    });
    if (shifted && todo.length) {
      return null;                             // a centred band and something new: packed afresh (part 3)
    }
    // The resting group alone on the canvas: a frame that came or went makes its rows again (they stay even). Under
    // answers, a resting group that is new as a whole takes its rows in the room left; else what is new is placed.
    var shown = list.filter(function (rec) { return !rec.closed; });
    var known = new Set(list.map(function (rec) { return rec.el; })), went = false;
    lay.cells.forEach(function (cell, el) {
      went = went || (cell.kind === 'full' && !known.has(el));
    });
    if (shown.length && shown.every(restGroup) && (went || todo.some(function (item) { return item && item.full; }))) {
      return null;
    }
    var restNew = new Map();
    todo.forEach(function (item) {
      if (item && item.full && restGroup(item.rec)) {
        restNew.set(item.rec.group, (restNew.get(item.rec.group) || []).concat([item.rec]));
      }
    });
    restNew.forEach(function (members, id) {
      var whole = list.every(function (rec) {  // (none of its whole frames placed already)
        var was = lay.cells.get(rec.el);
        return rec.group !== id || rec.closed || members.indexOf(rec) >= 0 || (!!was && was.kind === 'tile');
      });
      var laid = whole && ok ? restRows(occ, m, members, null) : null;
      if (!laid) {
        return;
      }
      laid.cells.forEach(function (cell, el) {
        cells.set(el, cell);
      });
      heads.set(id, laid.head);
      todo = todo.filter(function (item) { return !item || members.indexOf(item.rec) < 0; });
    });
    todo.forEach(function (item) {
      var cell = null;
      if (!ok) {
        return;
      }
      if (!item) {
        cell = firstFit(occ, m, m.span, m.sub, 1);
      } else if (item.full) {
        cell = firstFit(occ, m, frameCols(item.rec, m), frameLines(item.rec, m, false), 1);
      } else {
        cell = firstFit(occ, m, m.tile, 1, 1);
      }
      if (!cell) {
        ok = false;
        return;
      }
      cell.kind = !item ? 'card' : (item.full ? 'full' : 'tile');
      cells.set(item ? item.rec.el : card.el, cell);
    });
    lay.heads.forEach(function (el, id) {      // a head stays over its frame while that frame keeps its place
      var cell = cells.get(el);
      if (groups.has(id) && cell && cell.top) {
        heads.set(id, el);
      }
    });
    return ok ? {m: m, cells: cells, heads: heads, over: 0} : null;
  }

  function sameCell(a, b) {
    return !!a && !!b && a.cx === b.cx && a.cy === b.cy && a.cw === b.cw && a.ch === b.ch
      && (a.top || 0) === (b.top || 0) && (a.dx || 0) === (b.dx || 0) && (a.headCols || 0) === (b.headCols || 0);
  }

  function samePack(a, b) {                    // two packs place everything alike
    if (!a || !b || a.m.span !== b.m.span || a.m.rows !== b.m.rows || a.m.tight !== b.m.tight || a.m.tile !== b.m.tile
        || a.cells.size !== b.cells.size || a.heads.size !== b.heads.size) {
      return false;
    }
    var same = true;
    a.cells.forEach(function (cell, el) {
      same = same && sameCell(cell, b.cells.get(el));
    });
    a.heads.forEach(function (el, id) {
      same = same && el === b.heads.get(id);
    });
    return same;
  }

  function schedulePack(mode, wait) {         // '' places what changed; 'full' packs everything again; wait: later (once)
    if (!canvas) {
      return;
    }
    if (mode === 'full') {
      lay.mode = 'full';
    }
    if (wait) {
      clearTimeout(lay.timer);                 // (each call moves it on: the pack is for the size the window ends at)
      lay.timer = 0;
    }
    if (!lay.timer) {
      lay.timer = setTimeout(function () {
        lay.timer = 0;
        packCanvas(lay.mode);
      }, wait || PACK_MS);
    }
  }

  function packCanvas(mode) {
    clearTimeout(lay.timer);
    lay.timer = 0;
    lay.mode = '';
    if (!canvas || !root) {
      return;
    }
    lay.packedAt = [root.clientWidth, root.clientHeight];   // part 5A: the room the last pack was for (probes wait on it)
    lay.still = lay.snap || document.hidden;   // the window settling after the page came back: places, no glide
    lay.snap = false;
    // Part 3: the task card takes no part in the frames' pack (it never makes them jump, and never makes Tidy show):
    // it keeps the mock's size and takes a free place of its own (applyPack: cardGridBox).
    var list = packItems();
    var found = mode === 'full' ? null : keepPack(list, false);
    if (!found) {
      found = canonical(list, false, false);
    }
    try {
      applyPack(found, list);
    } finally {
      lay.still = false;
    }
    // Something to tidy: a fresh pack would place something otherwise (after a fresh pack: only what the owner opened)
    lay.untidy = list.length > 0 && (mode === 'full'
      ? list.some(function (rec) { return rec.expanded && !rec.pinned; })
      : !samePack(found, canonical(list, false, true)));
    lay.packs += 1;
    syncCanvasBoard();
  }

  // ---- a place given: where an element is, the glide to it ---------------------------------------------------------

  function springAt(t) {                       // a spring let go at 0, settled at 1: a little past its end and back
    var damping = 0.62, rate = 11.5, swing = rate * Math.sqrt(1 - damping * damping);
    return 1 - Math.exp(-damping * rate * t) * (Math.cos(swing * t) + (damping * rate / swing) * Math.sin(swing * t));
  }

  function glide(el, dx, dy) {                 // from where it was to its place: a spring (calm: no overshoot)
    if (K === 0 || !el.animate || (Math.abs(dx) < 1 && Math.abs(dy) < 1)) {
      return;
    }
    if (motion !== 'lively') {
      el.animate([{transform: 'translate(' + dx + 'px, ' + dy + 'px)'}, {transform: 'none'}],
                 {duration: GLIDE_MS * 0.7 * K, easing: easeOut});
      return;
    }
    var steps = [];
    for (var step = 0; step <= 18; step += 1) {
      var left = 1 - springAt(step / 18);
      steps.push({transform: 'translate(' + (dx * left).toFixed(1) + 'px, ' + (dy * left).toFixed(1) + 'px)'});
    }
    steps[steps.length - 1] = {transform: 'none'};
    el.animate(steps, {duration: GLIDE_MS * K, easing: 'linear'});
  }

  function cellBox(cell, m) {                  // a place in px (under its group's head tile, when it carries one)
    var top = cell.top || 0;                   // (dx: a few frames' band, centred - part 3)
    return {x: Math.round(cell.cx * m.unit) + (cell.dx || 0), y: Math.round(cell.cy * (m.subH + m.gap)) + top,
            w: Math.round(cell.cw * m.unit - m.gap), h: Math.round(cell.ch * (m.subH + m.gap) - m.gap) - top};
  }

  function putAt(el, box, fresh) {
    var was = placed.get(el);
    el.style.left = box.x + 'px';
    el.style.top = box.y + 'px';
    el.style.width = box.w + 'px';
    el.style.height = box.h ? box.h + 'px' : '';
    el.classList.remove('unplaced');
    placed.set(el, box);
    if (!was || fresh || K === 0 || lay.still) {
      return;
    }
    glide(el, was.x - box.x, was.y - box.y);
    if (el.classList.contains('task') && el.animate && box.h && was.h && (was.w !== box.w || was.h !== box.h)) {
      el.animate([{width: was.w + 'px', height: was.h + 'px'}, {width: box.w + 'px', height: box.h + 'px'}],
                 {duration: SHRINK_MS * K, easing: easeOut});     // the task card shrinks to its group's head tile
    }
  }

  function ensureFx(rec) {                     // the canvas's own parts of a frame, made once: the scan line, the
    if (rec.fx) {                              // changed light, "MORE" for a body its place cuts
      return;
    }
    rec.fx = true;
    var scan = make('span', 'fx-scanbox');
    scan.setAttribute('aria-hidden', 'true');
    scan.appendChild(make('i', 'fx-scan'));
    var pulse = make('span', 'fx-pulse');
    pulse.setAttribute('aria-hidden', 'true');
    var more = make('span', 'f-cut t-badge', TASK_WORDS.more);
    more.setAttribute('aria-hidden', 'true');
    rec.el.append(scan, pulse, more);
  }

  function cardFreeBox() {                     // nothing else on the canvas: the card beside the orb, as the mock has it
    var box = root.getBoundingClientRect(), places = orbPlaces(), el = card.el;
    var width = Math.round(Math.min(CARD_WIDTH, window.innerWidth * 0.34));
    var orbLeft = places.rest.x - STAGE * places.fit * 0.3;
    var x = Math.max(box.left, Math.min(window.innerWidth * 0.064, orbLeft - 20 - width));
    el.style.width = width + 'px';
    el.style.height = '';
    var height = el.offsetHeight;
    var y = Math.max(box.top, Math.min(window.innerHeight * 0.62, box.bottom - height - 8));
    return {x: Math.round(x - box.left), y: Math.round(y - box.top), w: width, h: 0};
  }

  function cardGridBox(found) {                // frames are up (part 3): the card at the mock's size in a free place,
    var m = found.m, el = card.el;             // the nearest the orb's corner; the frames keep theirs. null: none
    var width = Math.round(Math.min(CARD_WIDTH, window.innerWidth * 0.34));
    el.style.width = width + 'px';
    el.style.height = '';
    var height = el.offsetHeight;
    var taken = [];
    found.cells.forEach(function (cell) {      // each placed frame's whole place (its group's head included)
      taken.push({x: cell.cx * m.unit + (cell.dx || 0), y: cell.cy * (m.subH + m.gap), w: cell.cw * m.unit - m.gap,
                  h: cell.ch * (m.subH + m.gap) - m.gap});
    });
    var area = root.getBoundingClientRect(), places = orbPlaces();
    var reach = STAGE * CORNER_SCALE * clamp(places.fit, 0.8, 1) * 0.36 + 16;
    taken.push({x: window.innerWidth - CORNER_INSET - reach - area.left, y: window.innerHeight - CORNER_INSET - reach - area.top,
                w: m.w, h: m.h});
    if (sideBox()) {
      taken.push(sideBox());                   // part 5B: never under the side tile
    }
    function free(x, y) {
      return x >= 0 && y >= 0 && x + width <= m.w + 0.5 && y + height <= m.h + 0.5 && taken.every(function (t) {
        var g = m.gap - 0.5;                   // (half a pixel: the grid's own places are not whole numbers)
        return x + width + g <= t.x || t.x + t.w + g <= x || y + height + g <= t.y || t.y + t.h + g <= y;
      });
    }
    var was = placed.get(el);
    if (was && el.classList.contains('working') && !el.classList.contains('free') && free(was.x, was.y)) {
      return {x: was.x, y: was.y, w: width, h: 0};       // where it is: it stays
    }
    var step = m.subH + m.gap;
    for (var cy = Math.floor((m.h - height) / step); cy >= 0; cy -= 1) {
      for (var cx = GRID_COLS - 1; cx >= 0; cx -= 1) {
        var x = Math.round(cx * m.unit), y = Math.round(cy * step);
        if (free(x, y)) {
          return {x: x, y: y, w: width, h: 0};
        }
      }
    }
    return null;
  }

  function applyPack(found, list) {
    var m = found.m;
    lay.over = 0;
    root.classList.toggle('tight', m.tight);
    list.forEach(function (rec) {
      var el = rec.el, cell = found.cells.get(el);
      if (!cell) {
        el.classList.add('over');              // (counted: board.layout().over)
        lay.over += 1;
        return;
      }
      el.classList.remove('over');
      ensureFx(rec);
      var tile = cell.kind === 'tile', held = el.contains(document.activeElement), wasSat = rec.sat;
      rec.fold = tile && !rec.closed;          // (a closed frame's row is no tile: brought back, it is whole)
      rec.sat = rec.fold && (wasSat || !(rec.booting || el.classList.contains('lap')));   // a frame drawing in or in its changed
                                                        // light is not folded under it: it folds when that ends (the timers pack again)
      el.classList.toggle('sat', rec.sat);
      el.classList.toggle('wide', !tile && cell.cw > m.span);
      el.tabIndex = rec.sat || rec.closed ? -1 : 0;
      rec.satButton.tabIndex = rec.sat ? 0 : -1;
      if (!rec.sat) {
        rec.satButton.setAttribute('aria-expanded', rec.expanded ? 'true' : 'false');
      }
      putAt(el, cellBox(cell, m), rec.wantBoot || rec.wantOut);
      if (held && wasSat !== rec.sat && !rec.closed) {
        target(rec).focus({preventScroll: true});     // a frame that folded or opened keeps the keyboard
      }
    });
    groups.forEach(function (group) {
      var under = found.heads.get(group.id), cell = under ? found.cells.get(under) : null;
      if (!cell) {
        if (group.head) {
          group.head.el.classList.add('away');
        }
        return;
      }
      var head = group.head || (group.head = makeHead('head'));
      var fresh = !head.el.isConnected;
      if (fresh) {
        root.appendChild(head.el);
      }
      head.el.classList.remove('away');
      syncHead(group);
      var over = cellBox(cell, m);
      putAt(head.el, {x: over.x, y: over.y - (cell.top || 0), w: cell.headCols ? colsPx(cell.headCols, m) : over.w,
                      h: HEAD_H}, fresh);      // (the resting group's: over its whole first row)
      fitHead(head);                           // its counts against the width it has now
      if (fresh && K > 0 && head.el.animate) {
        head.el.animate([{opacity: 0}, {opacity: 1}], {duration: 220 * K, easing: easeOut});
      }
    });
    if (card) {
      var arriving = !placed.get(card.el);
      var spot = list.length ? cardGridBox(found) : null;
      putAt(card.el, spot || cardFreeBox(), arriving);
      card.el.classList.toggle('free', !spot);
      if (arriving && K > 0 && card.el.animate) {
        card.el.animate([{opacity: 0, transform: 'translateY(10px)'}, {opacity: 1, transform: 'none'}],
                        {duration: 260 * K, easing: easeOut});
      }
    }
    lay.cells = found.cells;
    lay.heads = found.heads;
    lay.m = m;
    lay.rest = !!found.rest;                   // (the resting group in its even rows: the probes read it)
    list.forEach(function (rec) {              // a body its place cuts says so (Enter opens it big: all of it)
      var body = rec.body, rows = body ? body.querySelector(':scope > .rs-rows') : null;   // (a resting frame's rows
      rec.el.classList.toggle('cut', !rec.sat && !rec.closed && !!body                    // give way to its button)
        && (body.scrollHeight > body.clientHeight + 1 || (!!rows && rows.scrollHeight > rows.clientHeight + 1)));
    });
    bootPending(list);
    letOut(list);
    scheduleMaths();
    scheduleLayout();
  }

  // ---- the boot of an arriving frame --------------------------------------------------------------------------------

  function bootPending(list) {
    var index = 0;
    var base = BOOT.first + (lay.adopted && performance.now() - lay.adopted < 200 ? SHRINK_MS * 0.5 * K : 0);
    list.forEach(function (rec) {
      if (!rec.wantBoot) {
        return;
      }
      if (K > 0 && document.hidden && !rec.el.classList.contains('over')) {
        return;                                // nobody sees it: it stays pending and draws in when the page is shown
      }                                        // (showPending), its sounds with it; motion off: there at once, as ever
      rec.wantBoot = false;
      if (K === 0 || index >= BOOT.max || rec.el.classList.contains('over')) {
        landed(rec, 'done');                   // there at once
        return;
      }
      boot(rec, base + index * BOOT.stagger * K);
      index += 1;
    });
  }

  function showPending() {                     // the page is shown: frames that came while it was not draw in now
    if (canvas && root && !document.hidden) {
      bootPending(packItems());
      if (retraceAsked && performance.now() - retraceAsked < 1500) {
        retrace();                             // asked a moment ago, while it still thought itself hidden
      }
      retraceAsked = 0;
    }
  }

  // ---- Home comes back: the frames' outlines re-trace (part C) ------------------------------------------------------
  // The app sends "retrace" when the owner returns to Home from another screen (the other screens assemble; the canvas used to
  // show nothing). Each frame that is shown has its outline drawn again, a few frames staggered (the boot's own outline, with
  // no ground, no scan, no rise, no decode and no count-up: nothing moves or reflows, ~450 ms in all), then it relaxes. Motion
  // off: nothing at all (the frames are there); calm: the same, 1.6x slower.

  var RETRACE = {stagger: 30, spread: 4, total: 400}, retraceAsked = 0;

  function retrace() {
    if (!canvas || !root || K === 0) {
      return;
    }
    if (document.hidden) {                     // (Home is being shown: the page hears of it a moment after the app's message)
      retraceAsked = performance.now();
      return;
    }
    retraceAsked = 0;
    var view = root.getBoundingClientRect();
    var list = packItems().filter(function (rec) {
      var cell = lay.cells && lay.cells.get(rec.el), box = rec.el.getBoundingClientRect();
      return !rec.booting && !rec.closed && !!cell && !rec.el.classList.contains('over') && !rec.el.classList.contains('unplaced')
        && box.width > 0 && box.bottom > view.top && box.top < view.bottom;
    });
    list.forEach(function (rec) {
      rec.el.classList.remove('retrace');
    });
    void root.offsetWidth;                     // (one reflow for all: the animations start anew)
    list.forEach(function (rec, index) {
      var el = rec.el;
      el.style.setProperty('--rd', Math.round(Math.min(index, RETRACE.spread - 1) * RETRACE.stagger * K) + 'ms');
      el.classList.add('retrace');
      clearTimeout(rec.retraceTimer);
      rec.retraceTimer = setTimeout(function () {
        el.classList.remove('retrace');
        el.style.removeProperty('--rd');
      }, ((RETRACE.spread - 1) * RETRACE.stagger + RETRACE.total) * K + 400);   // (a busy page delivers an animation's end late: the class waits)
    });
  }

  function boot(rec, delay) {
    var el = rec.el;
    el.style.setProperty('--d', Math.round(delay) + 'ms');
    el.classList.remove('boot');
    void el.getBoundingClientRect();
    el.classList.add('boot');
    rec.booting = true;
    clearTimeout(rec.drawTimer);
    clearTimeout(rec.outlineTimer);
    rec.outlineTimer = setTimeout(function () { landed(rec, 'outline'); }, delay + BOOT.outline * K);
    rec.drawTimer = setTimeout(function () {
      el.classList.remove('boot');
      el.style.removeProperty('--d');
      rec.booting = false;
      landed(rec, 'done');
      if (canvas && rec.fold && !rec.sat && !rec.closed) {
        schedulePack('');                      // its place was a tile's, and it waited out its boot: it folds now
      }
    }, delay + BOOT.total * K + 150);          // (the corner ticks end 1080 ms in: the class stays until they have)
    if (motion === 'lively' && !rec.sat) {     // (calm: no decode, no count-up)
      decode(rec, delay + BOOT.content);
      Array.prototype.forEach.call(rec.body.querySelectorAll('.ch-v, .nb-fig'), function (node) {
        countUp(node, delay + BOOT.content + 60);
      });
    }
  }

  function decode(rec, delay) {                // the heading decodes into place: its letters settle left to right
    var heading = rec.heading, text = rec.data ? rec.data.title : '';
    if (!text) {
      return;
    }
    var over = make('span', 'd-fx');           // over the real words (which keep the heading's size and its name)
    over.setAttribute('aria-hidden', 'true');
    heading.classList.add('decoding');
    heading.appendChild(over);
    var began = performance.now() + delay, last = 0;
    (function tick(now) {
      if (!over.isConnected) {
        heading.classList.remove('decoding');  // (the frame was filled again meanwhile)
        return;
      }
      var at = (now - began) / BOOT.decode;
      if (at >= 1) {
        over.remove();
        heading.classList.remove('decoding');
        return;
      }
      if (at >= 0 && now - last > 30) {
        last = now;
        var done = Math.floor(at * text.length), shown = text.slice(0, done);
        for (var index = done; index < Math.min(text.length, done + 4); index += 1) {
          shown += text.charAt(index) === ' ' ? ' '
            : DECODE_GLYPHS.charAt(Math.floor(Math.random() * DECODE_GLYPHS.length));
        }
        over.textContent = shown;
      }
      requestAnimationFrame(tick);
    })(performance.now());
  }

  function countUp(node, delay) {              // a number counts up to its words (which stand again at the end)
    var text = node.textContent, parts = COUNT_TEXT.exec(text);
    if (!parts) {
      return;
    }
    var grouped = parts[2].indexOf(',') >= 0, places = parts[3] ? parts[3].length - 1 : 0;
    var value = parseFloat(parts[2].replace(/,/g, '') + (parts[3] || ''));
    var began = performance.now() + delay, last = 0;
    node.textContent = parts[1] + (0).toFixed(places) + parts[4];
    (function tick(now) {
      if (!node.isConnected) {
        return;
      }
      var at = (now - began) / BOOT.count;
      if (at >= 1) {
        node.textContent = text;
        return;
      }
      if (at >= 0 && now - last > 30) {
        last = now;
        var words = (value * easeOutCubic(at)).toFixed(places);
        if (grouped) {
          var dot = words.indexOf('.'), head = dot < 0 ? words : words.slice(0, dot);
          words = head.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (dot < 0 ? '' : words.slice(dot));
        }
        node.textContent = parts[1] + words + parts[4];
      }
      requestAnimationFrame(tick);
    })(performance.now());
  }

  // ---- a group's head tile and the task card (one element: the card shrinks to the head) ---------------------------

  function clockWords(seconds) {
    var whole = Math.max(0, Math.floor(seconds));
    var minutes = Math.floor(whole / 60), rest = whole % 60;
    return (minutes < 10 ? '0' : '') + minutes + ':' + (rest < 10 ? '0' : '') + rest;
  }

  function makeHead(cls) {
    lay.heads_made += 1;
    var el = make('section', 'task ' + cls);
    var title = make('h2', 't-h');
    title.id = 'task-' + lay.heads_made;
    el.setAttribute('aria-labelledby', title.id);
    var time = make('span', 't-time c-mono');
    var top = make('div', 't-hd');
    top.append(title, time);
    var doing = make('div', 't-words c-mono');
    doing.setAttribute('aria-live', 'polite');
    var blocks = make('div', 't-blocks');
    blocks.setAttribute('aria-hidden', 'true');
    var cells = [];
    for (var index = 0; index < TASK_BLOCKS; index += 1) {
      var block = make('i', '');
      cells.push(block);
      blocks.appendChild(block);
    }
    var counts = make('span', 't-counts c-mono');
    var stop = button('c-btn', '', function () { post('go', {to: 'stop'}); });
    stop.textContent = TASK_WORDS.stop;
    var foot = make('div', 't-ft');
    foot.append(counts, stop);
    el.append(top, doing, blocks, foot);
    return {el: el, title: title, time: time, doing: doing, blocks: cells, counts: counts, stop: stop,
            base: 0, at: 0, timer: 0, sources: 0, took: 0};
  }

  function countWords(count, one, many) {
    return count + (count === 1 ? one : many);
  }

  function syncHead(group) {                   // the head tile's words: the topic, the time, what the answer holds
    var head = group.head;
    if (!head) {
      return;
    }
    var first = null, count = 0;
    Array.prototype.forEach.call(group.list.children, function (node) {
      var rec = records.get(node);
      if (current(rec) && rec.data) {
        first = first || rec;
        count += rec.away || rec.closed ? 0 : 1;
      }
    });
    head.title.textContent = group.topic.textContent || (first ? first.data.title : '');
    head.time.textContent = group.time.textContent;
    var parts = [countWords(count, WORDS.frame, WORDS.frames)];
    if (head.sources) {
      parts.push(countWords(head.sources, TASK_WORDS.source, TASK_WORDS.sources));
    }
    if (head.took) {
      parts.push(clockWords(head.took));
    }
    head.counts.textContent = '';              // one span a count, so a narrow head drops whole counts (fitHead)
    parts.forEach(function (part, index) {
      var span = make('span', '');
      span.textContent = (index ? ' ' + WORDS.dot + ' ' : '') + part;
      head.counts.appendChild(span);
    });
    fitHead(head);
  }

  function fitHead(head) {                     // the title before the counts: on a narrow head the time it took goes
    var box = placed.get(head.el);             // first, then the sources; the frames' count always stays
    var spans = head.counts.children;
    Array.prototype.forEach.call(spans, function (span) { span.hidden = false; });
    if (!box || !box.w || !head.el.classList.contains('head') || head.el.classList.contains('away')) {
      return;
    }
    var look = getComputedStyle(head.el), top = getComputedStyle(head.title.parentNode);
    var room = box.w - (parseFloat(look.paddingLeft) || 0) - (parseFloat(look.paddingRight) || 0)
      - (parseFloat(look.borderLeftWidth) || 0) - (parseFloat(look.borderRightWidth) || 0)
      - (parseFloat(look.columnGap) || 0) - (parseFloat(top.columnGap) || 0) - head.time.offsetWidth;
    var title = head.title.scrollWidth;        // whole widths, whatever the box is doing now (it may still shrink)
    for (var last = spans.length - 1; last > 0 && title + head.counts.scrollWidth > room; last -= 1) {
      spans[last].hidden = true;
    }
  }

  function dropHead(group) {
    if (group && group.head) {
      group.head.el.remove();
      group.head = null;
    }
    if (group) {
      lay.heads.delete(group.id);
    }
  }

  function tickCard() {
    if (card) {
      var words = clockWords(card.base + (performance.now() - card.at) / 1000);
      if (words !== card.time.textContent) {   // (drawn again only when it reads otherwise)
        card.time.textContent = words;
      }
    }
  }

  function leaveCard(gone) {                   // the card goes (stopped, or an answer with nothing for the canvas)
    var el = gone.el;
    clearInterval(gone.timer);
    lay.cells.delete(el);
    if (K === 0 || !el.animate) {
      el.remove();
      return;
    }
    el.classList.add('leaving');
    after(el.animate([{opacity: 1}, {opacity: 0}], {duration: FADE_MS * K, easing: easeOut, fill: 'forwards'}),
          function () { el.remove(); });
  }

  // The task card: what Jarvis is doing while he works, in the app's own words (never the owner's), the time, the
  // counts so far, blocks that fill as steps finish, and Stop (the app's own). "done" with the answer's group: the
  // card becomes that group's head tile - it shrinks to the head's place and its heading is the answer's topic.
  HANDLERS.task = function (message) {
    if (!onlyKeys(message, ['type', 'state', 'title', 'words', 'seconds', 'steps', 'sources', 'frames', 'group', 'stop'])
        || TASK_STATES.indexOf(message.state) < 0 || !words(message.title, TASK_CAPS.title)
        || !words(message.words, TASK_CAPS.words) || !whole(message.seconds, 0, TASK_CAPS.seconds)
        || !whole(message.steps, 0, TASK_CAPS.count) || !whole(message.sources, 0, TASK_CAPS.count)
        || !whole(message.frames, 0, MAX_FRAMES) || typeof message.group !== 'string'
        || (message.group !== '' && !groups.has(message.group)) || typeof message.stop !== 'boolean') {
      return drop('shape');
    }
    if (!canvas) {
      return true;                             // (a board beside a conversation shows no card)
    }
    if (message.state === 'working') {
      var fresh = !card;
      if (fresh) {
        card = makeHead('working unplaced');
        root.appendChild(card.el);
        card.timer = setInterval(tickCard, 250);
      }
      card.title.textContent = message.title;
      card.doing.textContent = message.words;
      card.base = message.seconds;
      card.at = performance.now();
      card.sources = message.sources;
      tickCard();
      var parts = [];
      if (message.steps) {
        parts.push(countWords(message.steps, TASK_WORDS.step, TASK_WORDS.steps));
      }
      if (message.sources) {
        parts.push(countWords(message.sources, TASK_WORDS.source, TASK_WORDS.sources));
      }
      if (message.frames) {
        parts.push(countWords(message.frames, WORDS.frame, WORDS.frames));
      }
      card.counts.textContent = parts.join(' ' + WORDS.dot + ' ');
      var lit = Math.min(TASK_BLOCKS - 1, message.steps * 2);
      card.blocks.forEach(function (block, index) {
        block.className = index < lit ? 'on' : (index === lit ? 'next' : '');
      });
      card.stop.hidden = !message.stop;
      if (fresh) {
        schedulePack('');
      }
      return true;
    }
    if (!card) {
      return true;
    }
    var mine = card;
    card = null;
    clearInterval(mine.timer);
    var group = message.state === 'done' && message.group ? groups.get(message.group) : null;
    if (!group || group.parked) {
      leaveCard(mine);
      schedulePack('');
      return true;
    }
    if (group.head && group.head !== mine) {
      group.head.el.remove();
    }
    lay.cells.delete(mine.el);
    group.head = mine;
    mine.sources = message.sources;
    mine.took = mine.base + (performance.now() - mine.at) / 1000;
    mine.blocks.forEach(function (block) { block.className = 'on'; });
    mine.el.classList.remove('working', 'free', 'unplaced');
    mine.el.classList.add('head');
    lay.adopted = performance.now();           // its frames boot once it has shrunk to their head
    syncHead(group);
    schedulePack('full');
    return true;
  };

  // ---- Tidy, the keyboard, Clear view --------------------------------------------------------------------------------

  function tidy() {                            // every frame back in its place: what the owner opened folds again
    var held = !!canvas && document.activeElement === canvas.tidy;
    frames.forEach(function (rec) {
      if (rec.expanded) {
        rec.expanded = false;
        rec.satButton.setAttribute('aria-expanded', 'false');
      }
    });
    packCanvas('full');
    post('go', {to: 'tidy'});
    if (held) {
      focusBoard();                            // its button is gone with the mess: the keyboard goes to the frames
    }
  }

  function apart(low, high, from, to) {        // how far two spans are from overlapping (0: they overlap)
    return Math.max(0, from - high, low - to);
  }

  function nextOnCanvas(rec, key) {            // the arrows: the nearest frame that way, by where they are on screen
    var all = boardFrames().filter(function (item) { return !item.el.classList.contains('over'); });
    if (key === 'Home' || key === 'End') {
      var ordered = all.map(function (item) { return {rec: item, cell: lay.cells.get(item.el) || {cx: 0, cy: 0}}; })
        .sort(function (a, b) { return a.cell.cy - b.cell.cy || a.cell.cx - b.cell.cx; });     // reading order
      var edge = ordered[key === 'Home' ? 0 : ordered.length - 1];
      return edge ? edge.rec : null;
    }
    var from = rec.el.getBoundingClientRect(), best = null, least = Infinity;
    all.forEach(function (item) {
      if (item === rec) {
        return;
      }
      var to = item.el.getBoundingClientRect(), ahead = 0, off = 0, skew = 0;
      if (key === 'ArrowRight' || key === 'ArrowLeft') {
        ahead = key === 'ArrowRight' ? to.left - from.right : from.left - to.right;
        off = apart(from.top, from.bottom, to.top, to.bottom);
        skew = Math.abs(to.top - from.top);
      } else {
        ahead = key === 'ArrowDown' ? to.top - from.bottom : from.top - to.bottom;
        off = apart(from.left, from.right, to.left, to.right);
        skew = Math.abs(to.left - from.left);
      }
      if (ahead < -1) {
        return;                                // not that way
      }
      var cost = ahead + off * 4 + skew * 0.01;
      if (cost < least) {
        least = cost;
        best = item;
      }
    });
    return best;
  }

  function orbCornerAt() {                     // the orb's place in its corner, in the board's own box
    var box = root.getBoundingClientRect();
    return {x: window.innerWidth - CORNER_INSET - box.left, y: window.innerHeight - CORNER_INSET - box.top};
  }

  function lineFor(rec, box) {
    var line = make('i', 'fx-line' + (rec.el.classList.contains('waits') ? ' amber' : ''));
    line.setAttribute('aria-hidden', 'true');
    line.style.left = box.x + 'px';
    line.style.top = Math.round(box.y + box.h / 2 - 1) + 'px';
    line.style.width = box.w + 'px';
    root.appendChild(line);
    return line;
  }

  function intoOrb(box) {                      // a line's last transform: at the orb's centre, almost a point
    var to = orbCornerAt();
    return 'translate(' + (to.x - (box.x + box.w / 2)).toFixed(1) + 'px, ' + (to.y - (box.y + box.h / 2)).toFixed(1)
      + 'px) scaleX(0.02)';
  }

  function drawIntoOrb(recs) {                 // Clear view: each frame folds to a bright line the orb draws in
    if (!canvas || K === 0 || !recs.length || !root.animate) {
      return;
    }
    var lively = motion === 'lively', longest = 0;
    recs.forEach(function (rec, index) {
      var el = rec.el, box = placed.get(el);
      if (!box || !box.h || el.classList.contains('over') || el.classList.contains('away')) {
        return;
      }
      var delay = (lively ? index * LINE_STAGGER : 0) * K;
      rec.folding = true;
      el.classList.add('folding');
      var fold = el.animate([{transform: 'none', opacity: 1}, {transform: 'scaleY(0.015)', opacity: 1, offset: 0.85},
                             {transform: 'scaleY(0.015)', opacity: 0}],
                            {duration: FOLD_MS * K, delay: delay, easing: 'cubic-bezier(0.5, 0, 0.75, 0.3)',
                             fill: 'forwards'});
      var line = lineFor(rec, box), end = intoOrb(box);
      var fly = line.animate([{transform: 'none', opacity: 0}, {transform: 'none', opacity: 1, offset: 0.18},
                              {transform: end, opacity: 1, offset: 0.94}, {transform: end, opacity: 0}],
                             {duration: LINE_MS * K, delay: delay + FOLD_MS * 0.7 * K,
                              easing: 'cubic-bezier(0.6, 0, 0.9, 0.55)', fill: 'both'});
      longest = Math.max(longest, delay + FOLD_MS * 0.7 * K + LINE_MS * K);
      after(fly, function () {
        line.remove();
        fold.cancel();
        rec.folding = false;
        el.classList.remove('folding');
        el.classList.toggle('away', rec.away);
      });
    });
    lay.hold = performance.now() + longest + 90;      // the orb keeps its corner until the last line is in
    setTimeout(function () {
      if (ORB && ORB.flatTo && lively) {
        ORB.click = performance.now();         // ... and takes them with one small beat
        wake();
      }
    }, Math.max(0, longest - 60));
  }

  function drawOutOfOrb(recs) {                // Bring back: they come out again once they have their places
    if (!canvas || K === 0 || !recs.length) {
      return;
    }
    recs.forEach(function (rec) {
      rec.wantOut = true;
      rec.el.classList.add('unplaced');
    });
  }

  function letOut(list) {                      // the lines out of the orb to their places, then each unfolds
    var out = list.filter(function (rec) { return rec.wantOut; });
    if (!out.length) {
      return;
    }
    var lively = motion === 'lively', now = performance.now();
    var base = ORB && ORB.trip ? Math.max(0, ORB.trip.began + ORB.trip.ms * 0.8 - now) : 0;     // the orb is on its
    out.forEach(function (rec, index) {                                                         // way to the corner
      var el = rec.el, box = placed.get(el);
      rec.wantOut = false;
      if (K === 0 || !box || !box.h || !el.animate || el.classList.contains('over')) {
        return;
      }
      var delay = base + (lively ? index * LINE_STAGGER : 0) * K;
      var line = lineFor(rec, box), start = intoOrb(box);
      after(line.animate([{transform: start, opacity: 0}, {transform: start, opacity: 1, offset: 0.08},
                          {transform: 'none', opacity: 1, offset: 0.9}, {transform: 'none', opacity: 0}],
                         {duration: LINE_MS * K, delay: delay, easing: 'cubic-bezier(0.1, 0.6, 0.3, 1)', fill: 'both'}),
            function () { line.remove(); });
      el.animate([{transform: 'scaleY(0.015)', opacity: 0}, {transform: 'scaleY(0.015)', opacity: 1, offset: 0.05},
                  {transform: lively ? 'scaleY(1.04)' : 'none', opacity: 1, offset: 0.75},
                  {transform: 'none', opacity: 1}],
                 {duration: FOLD_MS * 1.3 * K, delay: delay + LINE_MS * 0.85 * K, easing: easeOut, fill: 'backwards'});
    });
  }

  function setFormSoon(form) {                 // the orb leaves its corner only once Clear view's last line is in
    clearTimeout(lay.formTimer);
    var wait = lay.hold - performance.now();
    if (wait > 0 && ORB.form === 'corner' && form !== 'corner') {
      lay.formTimer = setTimeout(function () { setForm(form); }, wait);
      return;
    }
    setForm(form);
  }

  function layoutLook() {                      // the canvas's layout now, in numbers (the probes' own word on it)
    var m = lay.m, area = root.getBoundingClientRect();
    function box(el) {
      var r = el.getBoundingClientRect();
      return [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)];
    }
    var items = [];
    frames.forEach(function (rec) {
      var cell = lay.cells.get(rec.el);
      items.push({id: rec.id, kind: cell ? cell.kind : '', shown: !!cell && !rec.away && !parked(rec), sat: rec.sat,
                  closed: rec.closed, pinned: rec.pinned, group: rec.group, box: box(rec.el),
                  cell: cell ? [cell.cx, cell.cy, cell.cw, cell.ch] : null,
                  cut: rec.el.classList.contains('cut'), wide: rec.el.classList.contains('wide'),
                  boot: rec.el.classList.contains('boot'), over: rec.el.classList.contains('over')});
    });
    var heads = [];
    groups.forEach(function (group) {
      if (group.head && group.head.el.isConnected && !group.head.el.classList.contains('away')) {
        heads.push({group: group.id, box: box(group.head.el), title: group.head.title.textContent,
                    counts: group.head.counts.textContent, time: group.head.time.textContent,
                    shown: Array.prototype.filter.call(group.head.counts.children, function (span) {
                      return !span.hidden;
                    }).map(function (span) { return span.textContent; }).join(''),
                    title_cut: group.head.title.scrollWidth > group.head.title.clientWidth + 1});
      }
    });
    var places = orbPlaces();
    var reach = STAGE * CORNER_SCALE * clamp(places.fit, 0.8, 1) * 0.36 + 16;
    return {
      area: [Math.round(area.left), Math.round(area.top), Math.round(area.width), Math.round(area.height)],
      win: [window.innerWidth, window.innerHeight],
      grid: m ? {span: m.span, rows: m.rows, sub: m.sub, tile: m.tile, tight: m.tight, gap: m.gap} : null,
      orb: [Math.round(window.innerWidth - CORNER_INSET - reach), Math.round(window.innerHeight - CORNER_INSET - reach)],
      items: items, heads: heads, rest: !!lay.rest, untidy: lay.untidy, over: lay.over, packs: lay.packs,
      filter: filter,
      settled: !lay.timer && !!lay.packedAt && lay.packedAt[0] === root.clientWidth
        && lay.packedAt[1] === root.clientHeight,       // part 5A: no pack waits and the last was for this room
      top: canvas ? {row: box(canvas.tr), tl: box(canvas.tl), folded: canvas.folded.slice(), more: !canvas.more.hidden,
                     menu: canvas.menu && !canvas.menu.hidden ? box(canvas.menu) : null,
                     twins: Array.from(canvas.twins.values()).filter(function (twin) { return !twin.hidden; })
                       .map(function (twin) { return twin.textContent; })} : null,
      card: card ? {box: box(card.el), title: card.title.textContent, words: card.doing.textContent,
                    time: card.time.textContent, counts: card.counts.textContent, stop: !card.stop.hidden,
                    blocks: card.blocks.filter(function (block) { return block.className === 'on'; }).length,
                    free: card.el.classList.contains('free')} : null,
      lines: root.querySelectorAll('.fx-line').length
    };
  }

  // ---- the CODE screen (coder part 4; PLAN-coder sections 2, 3, 5 and 6; the owner-approved mock B2) --------------------
  // One frame kind, "code", is a whole screen: the canvas's own orb (a little smaller) with the step ring round it, the
  // job's task, "Now" and log panels on the left, the latest change and the newest files on beams on the right, and - on
  // the right too - the amber card that asks, or the end card once the job ended; before the job, the project picker. The
  // page keeps no frame of it on the board (the board's frames are out of sight meanwhile) and says every label itself;
  // a press asks the app ("code": the frame, a word of CODE_ACTS or "pick:<key>", and with allow or deny the id of the
  // card answered) and changes nothing here until the app's next frame. Only a real click or key presses: a script's
  // click (event.isTrusted false) is dropped, and voice never has a button. Everything is made with createElement and set
  // with textContent. Motion is the settings card's house: transform and opacity, x --k, nothing infinite on a hidden page,
  // and with motion off every state rests in its final look with nothing hidden or moving (board.css, "the CODE screen").
  var CODE_STATES = ['pick', 'working', 'waits', 'done', 'stopped', 'scrapped', 'backtracked', 'capped', 'failed'];
  var CODE_ENDED = ['done', 'stopped', 'scrapped', 'backtracked', 'capped', 'failed'];
  var CODE_RING = ['', 'done', 'live', 'wait'];
  var CODE_VERBS = ['READ', 'SEARCH', 'EDIT', 'WRITE', 'RUN', 'HAND', 'ASK', 'DENIED', 'REFUSED', 'NOTE'];
  var CODE_AGENTS = ['lead', 'coder', 'checker', 'helper'];
  var CODE_TONES = ['', 'ask', 'bad', 'good'];
  var CODE_TAG_TONES = ['', 'ok', 'warn'];
  var CODE_ASK_KINDS = ['install', 'network', 'push', 'delete', 'outside', 'protected', 'command', 'secret', 'unknown', 'pr'];
  var CODE_REASONS = ['', 'turns', 'time', 'start', 'error'];
  var CODE_TESTS = ['', 'ok', 'bad'];
  var CODE_ACTS = ['allow', 'allow_job', 'allow_installs', 'deny', 'stop', 'open_project', 'see_changes', 'open_pr', 'no_remote', 'undo', 'close', 'cancel'];
  var CODE_CAPS = {line: 160, now: 90, path: 80, files: 8, diff: 8, log: 8, cands: 4, tags: 4, detail: 300, reason: 200,
                   count: 99999, turns: 999, seconds: 86400, blocks: 30, steps: 5, acts: 4, words: 160};
  // The picture of the screen (B2's, in px at 1440 x 900 and scaled by the orb's own fit): the ring round the orb, its
  // tick marks, its labels; the orb is drawn a little smaller on this screen so the ring and the labels fit between the columns.
  var CODE_RIG = {ring: 178, label: 44, tickFrom: 12, tick: 4, tickLong: 10, sweep: 28, orbScale: 0.584, pickScale: 0.68, gap: 4};
  var CODE_ORB_MS = 520, CODE_TYPE_MS = 28, CODE_HOLD_MS = 3000, CODE_SHOCK_MS = 1100, CODE_SHOCKS = 6;
  var CODE_GUARD_MS = 700;                     // a card that has just come keeps its buttons off this long (a fixed 700 ms, not
                                               // x --k, motion off too): a card must not be answered by a click aimed at the last
  var CODE_WORDS = {
    screen: 'Code', where: 'Code // ', active: 'Code // Active', now: 'Now', log: 'What Claude Code did',
    latest: 'Latest change', steps: ['Read', 'Plan', 'Change', 'Test', 'Check'],
    model: {opus: 'Opus', sonnet: 'Sonnet'},
    states: {pick: 'New job', working: 'Working', waits: 'Needs your OK', done: 'Done', stopped: 'Stopped',
             scrapped: 'Scrapped', backtracked: 'Backed up', capped: 'At its limit', failed: 'Didn’t finish'},
    lines: {pick: '', working: 'Claude Code working', waits: 'Paused for your OK', done: 'Done', stopped: 'Stopped',
            scrapped: 'Scrapped', backtracked: 'Backed up one change', capped: 'Stopped at its limit',
            failed: 'Didn’t finish'},
    file: [' file', ' files'], ask: [' ask', ' asks'], turns: 'Turns ', of: ' / ',
    changed: 'Changed', newFile: 'New file', slash: ' / ', noChange: 'Nothing changed yet.',
    needs: 'Needs your OK // ', another: 'Another request · ', wants: 'Claude Code wants to ', claudeSays: 'Claude Code says', changes: 'Changes',
    noVoice: 'Voice can’t approve. Click to decide.', timeout: 'No answer in 10 minutes counts as Deny.',
    stamps: {allow: 'Allowed once', allow_job: 'Allowed for this job', allow_installs: 'Allowed for this job', deny: 'Denied',
             stop: 'Stopping the job'},
    kinds: {push: 'Jarvis only pushes through “Open a PR…” once the job is done.'},
    pr: {head: 'Open a PR', allow: 'Push and open the PR', deny: 'Cancel',
         stamps: {allow: 'Pushing', deny: 'Cancelled'}},
    acts: {allow: 'Allow once', allow_job: 'Allow for this job', allow_installs: 'Allow installs for this job', deny: 'Deny',
           stop: 'Stop the job', open_project: 'Open the project',
           see_changes: 'See what changed', open_pr: 'Open a PR…', no_remote: 'No GitHub remote',
           undo: 'Undo the changes', close: 'Close', cancel: 'Never mind', pick: 'Use this one'},
    actLabels: {open_pr: 'Open a pull request', no_remote: 'No GitHub remote, so no pull request'},
    best: 'Best match', also: 'Also found', heard: 'You said',
    tests: 'Tests', changedFacts: 'Changed', noTests: 'None run', filesWord: [' file', ' files'], isNew: 'New',
    doneIn: 'Done in ', minutes: 'm ', seconds: 's', after: ' · ',
    ends: {done: 'Done', stopped: 'Stopped', scrapped: 'Scrapped', backtracked: 'Backed up one change',
           capped: 'Stopped at its limit', failed: 'Didn’t finish'},
    lead: {stopped: 'Stopped. Nothing is pushed.', scrapped: 'Scrapped. Every change was put back. Nothing is pushed.',
           backtracked: 'Went back one change. The earlier work is kept. Nothing is pushed.',
           capped: {turns: 'It reached the turn limit and stopped. Nothing is pushed.',
                    time: 'It reached the time limit and stopped. Nothing is pushed.'},
           failed: {start: 'Claude Code didn’t start the way Jarvis expects, so nothing ran.',
                    error: 'Claude Code stopped before it finished. Nothing is pushed.'}},
    branch: ['On a new branch, ', '. Nothing pushed. Undo goes back to the checkpoint from before the job.'],
    noGit: 'This folder has no git, so Undo isn’t possible. Nothing pushed.',
    unchanged: ' Nothing was changed, so you’re back on your own branch.',
    kept: ['Kept on ', '.'],
    testsWords: {ok: 'tests pass', bad: 'tests failed'}
  };
  var codeScreen = null;                       // {id, el, p: its parts, data, ...}; null: the board, as before
  var codeOrbNow = 1, codeOrbTo = 1, codeEase = null;      // the orb's size on this screen: its scale (1: whole), eased
  var codeOrbAt = {x: 0, y: 0}, codeOrbToAt = {x: 0, y: 0};   // ... and (the MEETING screen) where: px from its resting place

  function codeCands(items) {
    var seen = {};
    return some(items, CODE_CAPS.cands) && items.every(function (item) {
      var fine = exactKeys(item, ['key', 'name', 'where', 'tags', 'best']) && typeof item.key === 'string'
        && ID.test(item.key) && !seen[item.key] && words(item.name, CAPS.title) && item.name !== ''
        && words(item.where, CODE_CAPS.path) && list(item.tags, CODE_CAPS.tags) && typeof item.best === 'boolean'
        && item.tags.every(function (tag) {
          return exactKeys(tag, ['words', 'tone']) && words(tag.words, CAPS.meta) && tag.words !== ''
            && CODE_TAG_TONES.indexOf(tag.tone) >= 0;
        });
      seen[item.key] = true;
      return fine;
    }) && items.filter(function (item) { return item.best; }).length <= 1;
  }

  function checkCode(d) {                      // the body as board.protocol._code_body checks it; false: not shown
    var keys = ['state', 'title', 'project', 'model', 'ring', 'blocks', 'seconds', 'turns', 'max_turns', 'asks',
                'files_total', 'now', 'log', 'files', 'diff', 'ask', 'end', 'pick', 'reason', 'acts'];
    if (!exactKeys(d, keys) || CODE_STATES.indexOf(d.state) < 0 || !words(d.title, CAPS.title)
        || !words(d.project, CAPS.meta) || !words(d.model, CAPS.meta) || !list(d.ring, CODE_CAPS.steps)
        || d.ring.length !== CODE_CAPS.steps
        || !d.ring.every(function (step) { return CODE_RING.indexOf(step) >= 0; })
        || !whole(d.blocks, 0, CODE_CAPS.blocks) || !whole(d.seconds, 0, CODE_CAPS.seconds)
        || !whole(d.turns, 0, CODE_CAPS.turns) || !whole(d.max_turns, 0, CODE_CAPS.turns)
        || !whole(d.asks, 0, CODE_CAPS.count) || !whole(d.files_total, 0, CODE_CAPS.count)
        || !words(d.now, CODE_CAPS.now) || CODE_REASONS.indexOf(d.reason) < 0 || !list(d.log, CODE_CAPS.log)
        || !list(d.files, CODE_CAPS.files) || !list(d.acts, CODE_CAPS.acts)) {
      return false;
    }
    var ask = d.ask, end = d.end, pick = d.pick;
    if ((ask === null) !== (d.state !== 'waits') || (pick === null) !== (d.state !== 'pick')
        || (end === null) !== (CODE_ENDED.indexOf(d.state) < 0)) {
      return false;
    }
    var diff = d.diff;
    var acts = {};
    return d.log.every(function (row) {
      return exactKeys(row, ['verb', 'text', 'agent', 'tone']) && CODE_VERBS.indexOf(row.verb) >= 0
        && words(row.text, CODE_CAPS.line) && CODE_AGENTS.indexOf(row.agent) >= 0 && CODE_TONES.indexOf(row.tone) >= 0;
    }) && d.files.every(function (file) {
      return exactKeys(file, ['name', 'added', 'removed', 'new']) && words(file.name, CODE_CAPS.path) && file.name !== ''
        && whole(file.added, 0, CODE_CAPS.count) && whole(file.removed, 0, CODE_CAPS.count)
        && typeof file.new === 'boolean';
    }) && exactKeys(diff, ['file', 'lines']) && words(diff.file, CODE_CAPS.path) && list(diff.lines, CODE_CAPS.diff)
      && diff.lines.every(function (line) {
        return exactKeys(line, ['sign', 'text']) && (line.sign === '+' || line.sign === '-')
          && words(line.text, CODE_CAPS.line);
      }) && d.acts.every(function (act) {
        var fine = exactKeys(act, ['key', 'disabled']) && CODE_ACTS.indexOf(act.key) >= 0 && !acts[act.key]
          && typeof act.disabled === 'boolean';
        acts[act.key] = true;
        return fine;
      }) && (ask === null || (exactKeys(ask, ['id', 'what', 'detail', 'changes', 'reason', 'kind', 'agent'])
        && typeof ask.id === 'string' && ID.test(ask.id) && words(ask.what, CAPS.title) && ask.what !== ''
        && words(ask.detail, CODE_CAPS.detail) && words(ask.changes, CODE_CAPS.words)
        && words(ask.reason, CODE_CAPS.reason) && CODE_ASK_KINDS.indexOf(ask.kind) >= 0
        && CODE_AGENTS.indexOf(ask.agent) >= 0))
      && (end === null || (exactKeys(end, ['title', 'summary', 'tests', 'ran', 'passed', 'failed', 'branch', 'git'])
        && words(end.title, CAPS.title) && words(end.summary, CAPS.text) && CODE_TESTS.indexOf(end.tests) >= 0
        && whole(end.ran, 0, CODE_CAPS.count) && whole(end.passed, 0, end.ran) && whole(end.failed, 0, end.ran)
        && !(end.tests === '' && end.ran > 0) && words(end.branch, CODE_CAPS.path) && typeof end.git === 'boolean'))
      && (pick === null || (exactKeys(pick, ['question', 'heard', 'candidates']) && words(pick.question, CAPS.title)
        && words(pick.heard, CODE_CAPS.words) && codeCands(pick.candidates)));
  }

  KINDS.code = function (body, frame) {       // (the screen is drawn by codeFrame, a layer of its own: a "code" frame is
    if (!checkCode(frame.body)) {              // never a card on the board - this only keeps the board's kinds list whole)
      throw new TypeError('code');
    }
  };

  function lowerFirst(text) {
    return text.charAt(0).toLowerCase() + text.slice(1);
  }

  function countOf(count, forms) {
    return count + (count === 1 ? forms[0] : forms[1]);
  }

  function minutes(seconds) {
    var total = Math.max(0, Math.floor(seconds));
    return Math.floor(total / 60) + CODE_WORDS.minutes + (total % 60) + CODE_WORDS.seconds;
  }

  function ext(name) {                         // a file's kind chip: its extension, 4 letters at most
    var dot = name.lastIndexOf('.');
    var found = dot > 0 && dot < name.length - 1 ? name.slice(dot + 1).toLowerCase() : '';
    return /^[a-z0-9]{1,4}$/.test(found) ? found : 'file';
  }

  function svgNode(tag, cls) {
    var node = document.createElementNS(SVG, tag);
    if (cls) {
      node.setAttribute('class', cls);
    }
    return node;
  }

  function codePanel(cls, head) {              // a panel: the mock's block - its scan lines, a head, the words under it
    var el = make('section', 'cd-fr ' + cls);
    var scan = make('div', 'cd-scan');
    scan.setAttribute('aria-hidden', 'true');
    el.appendChild(scan);
    var hd = make('div', 'cd-hd');
    var title = make('span', 'c-mono cd-hd-t', head);
    hd.appendChild(title);
    el.appendChild(hd);
    return {el: el, hd: hd, title: title};
  }

  function makeCode(id) {
    var el = make('div', 'cd');
    el.id = 'code';
    el.setAttribute('role', 'region');
    el.setAttribute('aria-label', CODE_WORDS.screen);
    var p = {};
    // the header band: where, the five steps' bars, the turns, the clock and Stop
    p.strip = make('div', 'cd-strip');
    p.where = make('span', 'c-mono cd-where');
    p.whereHead = make('span', '', '');
    p.whereProject = make('span', 'cd-project');
    p.whereState = make('em', '');
    p.where.setAttribute('aria-live', 'polite');
    p.where.append(p.whereHead, p.whereProject, document.createTextNode(' // '), p.whereState);
    p.segs = make('div', 'cd-segs');
    p.segs.setAttribute('aria-hidden', 'true');
    p.seg = [];
    CODE_WORDS.steps.forEach(function (name) {
      var seg = make('div', 'cd-seg');
      var bar = make('span', 'cd-p');
      bar.appendChild(make('i'));
      seg.append(make('span', 'cd-t', name), bar);
      p.segs.appendChild(seg);
      p.seg.push(seg);
    });
    p.run = make('span', 'c-mono cd-run');
    p.clock = make('span', 'cd-clock');
    p.strip.append(p.where, p.segs, p.run, p.clock);
    // the ring, the beams and the shockwaves
    p.rig = svgNode('svg', 'cd-rig');
    p.rig.setAttribute('aria-hidden', 'true');
    p.rig.setAttribute('focusable', 'false');
    p.rigRing = svgNode('g', 'cd-rb');
    p.ticks = [];
    for (var t = 0; t < 60; t += 1) {
      var tick = svgNode('line', 'cd-tick');
      p.ticks.push(tick);
      p.rigRing.appendChild(tick);
    }
    p.sweep = svgNode('path', 'cd-sweep');
    p.rigRing.appendChild(p.sweep);
    p.tracks = [];
    p.glows = [];
    p.arcs = [];
    p.labels = [];
    CODE_WORDS.steps.forEach(function (name) {
      var track = svgNode('path', 'cd-trk'), arc = svgNode('path', 'cd-arc'), label = svgNode('text', '');
      var glow = svgNode('path', 'cd-glow');
      arc.setAttribute('pathLength', '100');
      glow.setAttribute('pathLength', '100');
      label.textContent = name;
      p.rigRing.append(track, glow, arc, label);
      p.glows.push(glow);
      p.tracks.push(track);
      p.arcs.push(arc);
      p.labels.push(label);
    });
    p.rig.appendChild(p.rigRing);
    p.beams = [];
    p.pulses = [];
    for (var b = 0; b < 8; b += 1) {           // three files, the card, four projects
      var beam = svgNode('line', 'cd-beam'), pulse = svgNode('circle', 'cd-pulse');
      beam.setAttribute('pathLength', '100');
      pulse.setAttribute('r', '3.2');
      p.rig.append(beam, pulse);
      p.beams.push(beam);
      p.pulses.push(pulse);
    }
    p.fx = make('div', 'cd-fx');
    p.fx.setAttribute('aria-hidden', 'true');
    // before the job: which project
    p.pick = make('div', 'cd-pick');
    p.pickQ = make('h2', 'cd-q');
    p.pickYou = make('p', 'cd-you');
    var wave = make('span', 'cd-wv');
    wave.setAttribute('aria-hidden', 'true');
    for (var w = 0; w < 4; w += 1) {
      wave.appendChild(make('i'));
    }
    p.pickHeard = make('span', 'cd-heard');
    p.pickYou.append(wave, p.pickHeard);
    p.pickCards = make('div', 'cd-cards');
    p.pickBack = make('div', 'cd-pickbar');
    p.pick.append(p.pickQ, p.pickYou, p.pickCards, p.pickBack);
    // the left column: the task, Now, what Claude Code did
    p.left = make('div', 'cd-col cd-left');
    var task = codePanel('cd-task', CODE_WORDS.active);
    p.task = task.el;
    p.model = make('span', 'c-mono cd-model');
    task.hd.appendChild(p.model);
    p.taskTitle = make('h2', 'cd-h');
    p.titleProject = make('span', '');
    p.stat = make('div', 'cd-stat');
    p.stat.setAttribute('role', 'status');
    p.blocks = make('div', 'cd-blocks');
    p.blocks.setAttribute('aria-hidden', 'true');
    p.block = [];
    for (var k = 0; k < CODE_CAPS.blocks; k += 1) {
      var block = make('i');
      p.blocks.appendChild(block);
      p.block.push(block);
    }
    var foot = make('div', 'cd-tf');
    p.counts = make('span', 'c-mono');
    p.clock2 = make('span', 'cd-clock');
    foot.append(p.counts, p.clock2);
    task.el.append(p.taskTitle, p.stat, p.blocks, foot);
    var now = codePanel('cd-now', CODE_WORDS.now);
    p.nowPanel = now.el;
    p.now = make('p', 'cd-nowt');
    now.el.appendChild(p.now);
    var log = codePanel('cd-log', CODE_WORDS.log);
    p.logPanel = log.el;
    p.log = make('div', 'cd-lines');
    log.el.appendChild(p.log);
    p.left.append(task.el, now.el, log.el);
    // the right column: the latest change, the newest files, the card, the end card
    p.right = make('div', 'cd-col cd-right');
    var diff = codePanel('cd-diff', CODE_WORDS.latest);
    p.diffPanel = diff.el;
    p.diffFile = make('span', 'c-mono cd-dfile');
    diff.hd.appendChild(p.diffFile);
    p.diff = make('div', 'cd-code');
    p.diffNone = make('p', 'cd-none', CODE_WORDS.noChange);
    diff.el.append(p.diff, p.diffNone);
    p.chips = make('div', 'cd-chips');
    p.chip = [];
    for (var c = 0; c < 3; c += 1) {
      var chip = make('div', 'cd-chip');
      var top = make('div', 'cd-chip-a'), bottom = make('div', 'cd-chip-b');
      var name = make('span', 'cd-fn'), counts = make('span', ''), added = make('span', 'cd-add'), removed = make('span', 'cd-del');
      counts.append(added, removed);
      var what = make('span', 'cd-st'), kind = make('span', 'cd-st');
      top.append(name, counts);
      bottom.append(what, kind);
      chip.append(top, bottom, make('span', 'cd-bar'));
      p.chips.appendChild(chip);
      p.chip.push({el: chip, name: name, added: added, removed: removed, what: what, kind: kind, key: ''});
    }
    p.right.append(diff.el, p.chips);
    // the amber card
    var ask = codePanel('cd-ask', '');
    p.askPanel = ask.el;
    p.askPanel.setAttribute('role', 'alertdialog');
    p.askHead = ask.title;
    p.askModel = make('span', 'c-mono cd-model');
    ask.hd.appendChild(p.askModel);
    p.stamp = make('span', 'cd-stamp');
    p.stamp.setAttribute('aria-hidden', 'true');
    p.askTitle = make('h2', 'cd-h cd-ah');
    p.askTitle.id = 'cd-ask-title';
    p.askPanel.setAttribute('aria-labelledby', p.askTitle.id);
    p.cmd = make('div', 'cd-cmd');
    p.cmdText = make('span', 'cd-cmdt');
    p.cmd.appendChild(p.cmdText);
    p.why = make('div', 'cd-why');
    p.whyLabel = make('span', 'c-mono', CODE_WORDS.claudeSays);
    p.whyText = make('p', 'cd-claude');
    p.changesLabel = make('span', 'c-mono', CODE_WORDS.changes);
    p.changesText = make('p', '');
    p.why.append(p.whyLabel, p.whyText, p.changesLabel, p.changesText);
    p.kindNote = make('p', 'cd-kindnote');
    p.askActs = make('div', 'cd-acts');
    p.noVoice = make('p', 'cd-novoice', CODE_WORDS.noVoice);
    p.timeout = make('p', 'cd-timeout', CODE_WORDS.timeout);
    ask.el.append(p.stamp, p.askTitle, p.cmd, p.why, p.kindNote, p.askActs, p.noVoice, p.timeout);
    // the end card
    var end = codePanel('cd-end', '');
    p.endPanel = end.el;
    p.endPanel.setAttribute('aria-live', 'polite');
    p.endHead = end.title;
    p.endModel = make('span', 'c-mono cd-model');
    end.hd.appendChild(p.endModel);
    p.endTitle = make('h2', 'cd-h cd-eh');
    p.sum = make('p', 'cd-sum');
    p.facts = make('div', 'cd-facts');
    var tests = make('div', 'cd-fact'), changed = make('div', 'cd-fact');
    p.factTests = tests;
    p.factTestsV = make('div', 'cd-v');
    p.nTests = make('span', '');
    p.nRan = make('span', '');
    p.testsSlash = make('span', 'cd-vs', CODE_WORDS.slash);
    p.testsNone = make('span', 'cd-vn', CODE_WORDS.noTests);
    p.factTestsV.append(p.nTests, p.testsSlash, p.nRan, p.testsNone);
    tests.append(make('span', 'c-mono', CODE_WORDS.tests), p.factTestsV);
    var changedV = make('div', 'cd-v');
    p.nFiles = make('span', '');
    p.filesWord = make('span', 'cd-vs');
    changedV.append(p.nFiles, p.filesWord);
    changed.append(make('span', 'c-mono', CODE_WORDS.changedFacts), changedV);
    p.facts.append(tests, changed);
    p.flist = make('ul', 'cd-flist');
    p.undoNote = make('p', 'cd-undonote');
    p.endActs = make('div', 'cd-acts cd-donebtns');
    end.el.append(p.endTitle, p.sum, p.facts, p.flist, p.undoNote, p.endActs);
    p.right.append(ask.el, end.el);
    el.append(p.strip, p.rig, p.fx, p.pick, p.left, p.right);
    // every button, once (kept between frames: the keyboard stays on the one it has), put where its state wants it
    p.btn = {};
    CODE_ACTS.forEach(function (key) {
      var node = button('cd-btn ' + key, '', function (event) { codePress(key, event); });
      node.textContent = CODE_WORDS.acts[key];
      if (CODE_WORDS.actLabels[key]) {
        node.setAttribute('aria-label', CODE_WORDS.actLabels[key]);
      }
      p.btn[key] = node;
    });
    p.card = {};                               // the pick cards' buttons (rebuilt with the candidates)
    return {id: id, el: el, p: p, data: null, shown: null, held: null, holdTimer: 0, typeTimer: 0, tickTimer: 0,
            base: 0, at: 0, ring: null, logSig: '', now: '', fileSig: '', diffSig: '', pickSig: '', tips: 0,
            counted: false, shocks: 0, beamTo: [], guardUntil: 0, guardTimer: 0, another: false};
  }

  function codeAnswers(key) {                  // a button that answers the card shown (and so names it)
    return key === 'allow' || key === 'allow_job' || key === 'allow_installs' || key === 'deny';
  }

  function codePress(key, event) {             // a real click or key only; the app decides (it may refuse a stale one)
    var cd = codeScreen, data = cd && cd.data;
    if (!cd || !data || (event && event.isTrusted === false)) {
      return;
    }
    var payload = {id: cd.id, key: key};
    if (codeGuarded(cd) && (codeAnswers(key) || key === 'stop')) {
      return;                                  // a card that has only just come: this press was aimed at the last one
    }
    if (codeAnswers(key)) {
      if (!data.ask) {
        return;
      }
      payload.ask = data.ask.id;               // the card answered: a press on one that is gone does nothing
    }
    post('code', payload);
    holdCode(cd, key);
  }

  function codeGuarded(cd) {                   // a card's first CODE_GUARD_MS: its Allow, Deny and Stop are off
    return !!cd.data && cd.data.state === 'waits' && performance.now() < cd.guardUntil;
  }

  function holdCode(cd, key) {                 // the press stands until the app's frame answers (or CODE_HOLD_MS)
    var p = cd.p;
    cd.held = key;
    clearTimeout(cd.holdTimer);
    var asking = codeAnswers(key) || (key === 'stop' && cd.data.state === 'waits');
    if (asking && CODE_WORDS.stamps[key]) {
      var prCard = cd.data.ask && cd.data.ask.kind === 'pr';
      p.stamp.textContent = prCard && CODE_WORDS.pr.stamps[key] ? CODE_WORDS.pr.stamps[key] : CODE_WORDS.stamps[key];
      p.askPanel.classList.toggle('deny', key === 'deny' || key === 'stop');
      p.askPanel.classList.add('answered');
    }
    cd.holdTimer = setTimeout(function () {
      cd.held = null;
      p.askPanel.classList.remove('answered');
      if (cd.data) {
        syncCodeActs(cd, cd.data);
      }
    }, CODE_HOLD_MS);
    syncCodeActs(cd, cd.data);
  }

  function codeActHost(cd, key, data) {        // where a button goes in this state (null: not drawn)
    var p = cd.p, state = data.state;
    if (state === 'waits') {
      return codeAnswers(key) || key === 'stop' ? p.askActs : null;
    }
    if (state === 'pick') {
      return key === 'cancel' ? p.pickBack : null;
    }
    if (state === 'working') {
      return key === 'stop' ? p.strip : null;
    }
    return CODE_ENDED.indexOf(state) >= 0 ? p.endActs : null;
  }

  function syncCodeActs(cd, data) {            // each button in the place its state gives it (and in the app's order)
    var p = cd.p, mine = new Map(), keys = [];
    [p.askActs, p.endActs, p.pickBack, p.strip].forEach(function (host) { mine.set(host, []); });
    data.acts.forEach(function (act) {
      var host = codeActHost(cd, act.key, data);
      if (!host) {
        return;
      }
      var node = p.btn[act.key];
      var holding = cd.held !== null && (host === p.askActs || act.key === cd.held);
      node.disabled = act.disabled || holding || (host === p.askActs && codeGuarded(cd));
      node.classList.toggle('held', holding && act.key === cd.held);
      mine.get(host).push(node);
      keys.push(act.key);
    });
    mine.forEach(function (nodes, host) {
      if (host === p.strip) {                  // the strip has other children: only Stop is ours
        if (nodes[0] && nodes[0].parentNode !== host) {
          host.appendChild(nodes[0]);
        }
        return;
      }
      placeIn(host, nodes);
    });
    CODE_ACTS.forEach(function (key) {         // a button this state does not draw leaves its place
      if (keys.indexOf(key) < 0 && p.btn[key].parentNode) {
        p.btn[key].remove();
      }
    });
  }

  // ---- what the frame says, in place ------------------------------------------------------------------------------

  function setText(node, text) {
    if (node.textContent !== text) {
      node.textContent = text;
    }
  }

  function typeNow(cd, text) {                 // the lead's words typed in (lively and calm); off: whole at once
    var node = cd.p.now;
    clearInterval(cd.typeTimer);
    if (K === 0 || document.hidden || !text) {
      setText(node, text);
      return;
    }
    var at = 0;
    node.textContent = '';
    cd.typeTimer = setInterval(function () {
      at += 1;
      node.textContent = text.slice(0, at);
      if (at >= text.length) {
        clearInterval(cd.typeTimer);
      }
    }, CODE_TYPE_MS * K);
  }

  function codeShock(cd, kind, times) {        // a ring leaves the orb when a step ends (not while motion is off)
    if (K === 0 || document.hidden) {
      return;
    }
    for (var index = 0; index < times; index += 1) {
      setTimeout(function () {
        if (!codeScreen || codeScreen !== cd || cd.shocks >= CODE_SHOCKS || K === 0) {
          return;
        }
        cd.shocks += 1;
        var ring = make('div', 'cd-shock' + (kind ? ' ' + kind : ''));
        var places = orbPlaces();
        var rect = cd.el.getBoundingClientRect();
        var size = 260 * places.fit;
        ring.style.width = ring.style.height = size + 'px';
        ring.style.left = (places.rest.x - rect.left - size / 2) + 'px';
        ring.style.top = (places.rest.y - rect.top - size / 2) + 'px';
        cd.p.fx.appendChild(ring);
        setTimeout(function () {
          cd.shocks -= 1;
          ring.remove();
        }, CODE_SHOCK_MS * K + 100);
      }, index * 220 * K);
    }
  }

  function setLog(cd, rows) {
    var p = cd.p, sig = JSON.stringify(rows);
    if (sig === cd.logSig) {
      return;
    }
    var before = {};
    (cd.logRows || []).forEach(function (row) {
      var key = row.verb + '|' + row.agent + '|' + row.text;
      before[key] = (before[key] || 0) + 1;
    });
    cd.logRows = rows;
    cd.logSig = sig;
    var fresh = 0;
    var nodes = rows.map(function (row) {
      var key = row.verb + '|' + row.agent + '|' + row.text;
      var line = make('div', 'cd-row' + (row.tone ? ' ' + row.tone : ''));
      if (before[key]) {
        before[key] -= 1;
      } else {
        line.classList.add('new');
        line.style.setProperty('--si', String(fresh));
        fresh += 1;
      }
      line.append(make('b', '', row.verb), make('span', 'cd-rt', row.text));
      if (row.agent !== 'lead') {
        line.appendChild(make('i', 'cd-who', row.agent));
      }
      return line;
    });
    p.log.replaceChildren.apply(p.log, nodes);
    p.log.scrollTop = p.log.scrollHeight;      // (a short panel keeps the newest rows in sight)
  }

  function setDiff(cd, diff) {
    var p = cd.p, sig = JSON.stringify(diff);
    if (sig === cd.diffSig) {
      return;
    }
    cd.diffSig = sig;
    setText(p.diffFile, diff.file);
    var lines = diff.lines.map(function (line, index) {
      var row = make('div', line.sign === '+' ? 'a' : 'r');
      row.style.setProperty('--ci', String(index));
      row.append(make('span', 'n', line.sign), document.createTextNode(line.text));
      return row;
    });
    p.diff.replaceChildren.apply(p.diff, lines);
    p.diffNone.hidden = lines.length > 0;
    p.diffFile.hidden = lines.length === 0;
  }

  function setChips(cd, data) {                // the newest three files; the newest is the one the beam goes to
    var p = cd.p, files = data.files.slice(-3);
    var working = data.state === 'working' || data.state === 'waits';
    p.chips.hidden = !working || files.length === 0;        // (the end card lists the files itself)
    p.chip.forEach(function (chip, index) {
      var file = files[index];
      var was = chip.key;
      chip.key = file ? file.name : '';
      chip.el.classList.toggle('in', !!file && data.state !== 'pick' && CODE_ENDED.indexOf(data.state) < 0);
      chip.el.classList.toggle('cur', !!file && working && index === files.length - 1 && data.state === 'working');
      if (!file) {
        return;
      }
      setText(chip.name, file.name);
      setText(chip.added, '+' + file.added);
      setText(chip.removed, file.removed ? MINUS + file.removed : '');
      setText(chip.what, file.new ? CODE_WORDS.newFile : CODE_WORDS.changed);
      setText(chip.kind, ext(file.name));
      if (chip.key !== was && was !== '' && K > 0) {
        chip.el.classList.remove('hit');
        void chip.el.offsetWidth;
        chip.el.classList.add('hit');
      } else if (was === '' && K > 0) {
        chip.el.classList.remove('hit');
        void chip.el.offsetWidth;
        chip.el.classList.add('hit');
      }
    });
  }

  function setRing(cd, ring, state) {
    var p = cd.p, before = cd.ring;
    ring.forEach(function (step, index) {
      var live = step === 'live' || step === 'wait';
      p.arcs[index].setAttribute('class', 'cd-arc' + (step ? ' ' + step : ''));
      p.glows[index].setAttribute('class', 'cd-glow' + (step ? ' ' + step : ''));
      p.labels[index].setAttribute('class', step ? 'on' + (step === 'wait' ? ' wait' : '') : '');
      p.seg[index].className = 'cd-seg' + (step ? ' ' + step : '');
      p.seg[index].classList.toggle('now', live);
    });
    if (before) {
      var finished = ring.some(function (step, index) { return step === 'done' && before[index] !== 'done'; });
      if (state === 'done' && cd.state !== 'done') {
        codeShock(cd, 'ok', 3);
      } else if (finished && state !== 'done') {
        codeShock(cd, '', 1);
      }
    }
    cd.ring = ring.slice();
  }

  function setPick(cd, pick) {
    var p = cd.p, sig = JSON.stringify(pick);
    if (sig === cd.pickSig) {
      return;
    }
    cd.pickSig = sig;
    setText(p.pickQ, pick.question);
    setText(p.pickHeard, pick.heard ? '“' + pick.heard + '”' : '');
    p.pickYou.hidden = !pick.heard;
    var cards = pick.candidates.map(function (item) {
      var el = make('div', 'cd-cand' + (item.best ? ' best' : ''));
      var name = make('b', 'cd-cn', item.name);
      name.id = 'cd-c-' + item.key;
      el.setAttribute('role', 'group');
      el.setAttribute('aria-labelledby', name.id);
      var tags = make('div', 'cd-tags');
      item.tags.forEach(function (tag) {
        tags.appendChild(make('span', 'cd-tag' + (tag.tone ? ' ' + tag.tone : ''), tag.words));
      });
      var use = button('cd-btn pick' + (item.best ? ' on' : ''), '', function (event) { codePickPress(item.key, event); });
      use.textContent = CODE_WORDS.acts.pick;
      use.setAttribute('aria-describedby', name.id);
      el.append(make('span', 'c-mono cd-kick', item.best ? CODE_WORDS.best : CODE_WORDS.also), name,
                make('span', 'cd-path', item.where), tags, use);
      return el;
    });
    p.pickCards.replaceChildren.apply(p.pickCards, cards);
    p.pickCards.setAttribute('data-count', String(cards.length));
  }

  function codePickPress(key, event) {
    var cd = codeScreen;
    if (!cd || !cd.data || cd.data.state !== 'pick' || (event && event.isTrusted === false)) {
      return;
    }
    post('code', {id: cd.id, key: 'pick:' + key});
    Array.prototype.forEach.call(cd.p.pickCards.querySelectorAll('button'), function (node) { node.disabled = true; });
    clearTimeout(cd.holdTimer);
    cd.holdTimer = setTimeout(function () {    // the app did not take it: the cards work again
      Array.prototype.forEach.call(cd.p.pickCards.querySelectorAll('button'), function (node) { node.disabled = false; });
    }, CODE_HOLD_MS);
  }

  function setAsk(cd, ask, same) {
    var p = cd.p;
    var pr = ask.kind === 'pr';                // Jarvis's own "Open a PR…" confirm card: Jarvis asks, not Claude Code
    setText(p.askHead, CODE_WORDS.needs + (cd.another ? CODE_WORDS.another : '') + (pr ? CODE_WORDS.pr.head
      : ask.what + (ask.agent === 'lead' ? '' : CODE_WORDS.after + ask.agent)));
    setText(p.askTitle, pr ? ask.what : CODE_WORDS.wants + lowerFirst(ask.what));
    p.btn.allow.textContent = pr ? CODE_WORDS.pr.allow : CODE_WORDS.acts.allow;
    p.btn.deny.textContent = pr ? CODE_WORDS.pr.deny : CODE_WORDS.acts.deny;
    p.timeout.hidden = pr;                     // the confirm card never times out (nothing waits on it)
    setText(p.cmdText, ask.detail);
    p.cmd.hidden = !ask.detail;
    setText(p.whyText, ask.reason);
    p.whyLabel.hidden = p.whyText.hidden = !ask.reason;
    setText(p.changesText, ask.changes);
    p.changesLabel.hidden = p.changesText.hidden = !ask.changes;
    p.why.hidden = !ask.reason && !ask.changes;
    setText(p.kindNote, CODE_WORDS.kinds[ask.kind] || '');
    p.kindNote.hidden = !CODE_WORDS.kinds[ask.kind];
    p.askPanel.classList.toggle('push', ask.kind === 'push');
    if (!same) {
      p.askPanel.classList.remove('answered');
    }
  }

  function setEnd(cd, data) {
    var p = cd.p, end = data.end, state = data.state;
    var lead;
    if (state === 'done') {
      lead = end.summary;
    } else if (state === 'capped' || state === 'failed') {
      lead = CODE_WORDS.lead[state][data.reason || (state === 'capped' ? 'turns' : 'error')];
    } else {
      lead = CODE_WORDS.lead[state];
    }
    if (state !== 'done' && lead && end.git && !end.branch) {     // (git and no branch: nothing changed, the owner is back
      lead += CODE_WORDS.unchanged;                               // on their own branch; the app sends it so)
    }
    setText(p.endHead, state === 'done' ? CODE_WORDS.doneIn + minutes(data.seconds)
      : CODE_WORDS.ends[state] + CODE_WORDS.after + minutes(data.seconds));
    setText(p.endTitle, state === 'done' ? (end.title || data.title) : CODE_WORDS.ends[state]);
    setText(p.sum, lead);
    p.sum.hidden = !lead;
    var ok = end.tests === 'ok', bad = end.tests === 'bad';
    p.factTests.className = 'cd-fact' + (ok ? ' ok' : (bad ? ' bad' : ''));
    p.testsNone.hidden = end.ran > 0;
    p.nTests.hidden = p.testsSlash.hidden = p.nRan.hidden = end.ran === 0;
    if (!cd.counted || cd.endSig !== JSON.stringify([end.passed, end.ran, data.files_total, state])) {
      cd.endSig = JSON.stringify([end.passed, end.ran, data.files_total, state]);
      cd.counted = true;
      setText(p.nTests, String(end.passed));
      setText(p.nRan, String(end.ran));
      setText(p.nFiles, String(data.files_total));
      if (state === 'done') {
        countCode(cd, p.nTests, end.passed, 1100);
        countCode(cd, p.nFiles, data.files_total, 700);
      }
    }
    setText(p.filesWord, ' ' + (data.files_total === 1 ? CODE_WORDS.filesWord[0] : CODE_WORDS.filesWord[1]).trim());
    var rows = data.files.map(function (file, index) {
      var item = make('li', 'in');
      item.style.setProperty('--i', String(index));
      var name = make('span', 'cd-fn', file.name);
      if (file.new) {
        name.appendChild(make('span', 'cd-new', CODE_WORDS.isNew));
      }
      item.append(make('span', 'cd-fi', ext(file.name)), name, make('span', 'cd-add', '+' + file.added),
                  make('span', 'cd-del', file.removed ? MINUS + file.removed : ''));
      return item;
    });
    p.flist.replaceChildren.apply(p.flist, rows);
    p.flist.hidden = !rows.length;
    var undoable = data.files_total > 0 && state !== 'scrapped';     // (nothing to undo: no changes, or put back already)
    var note = !undoable ? '' : (end.git ? (end.branch ? CODE_WORDS.branch[0] + end.branch + CODE_WORDS.branch[1] : '')
                                          : CODE_WORDS.noGit);
    setText(p.undoNote, note);
    p.undoNote.hidden = !note;
    p.endPanel.classList.toggle('ok', state === 'done' && end.tests !== 'bad');
    p.endPanel.classList.toggle('bad', state === 'failed');
  }

  function countCode(cd, node, to, ms) {       // numbers count up on the done card (calm: as lively; off: whole at once)
    if (K === 0 || document.hidden || to === 0) {
      return;
    }
    var began = performance.now();
    (function step(now) {
      if (!node.isConnected || codeScreen !== cd) {
        return;
      }
      var at = Math.min(1, (now - began) / (ms * K));
      node.textContent = String(Math.round(to * easeOutCubic(at)));
      if (at < 1) {
        requestAnimationFrame(step);
      }
    })(began);
  }

  function setTime(cd) {                       // the clock runs on from the app's seconds (working and waiting)
    var data = cd.data, p = cd.p;
    var running = data.state === 'working' || data.state === 'waits';
    var seconds = data.seconds + (running ? Math.floor((performance.now() - cd.at) / 1000) : 0);
    setText(p.clock, clockWords(seconds));
    setText(p.clock2, clockWords(seconds));
  }

  function fillCode(cd, data) {
    var p = cd.p, was = cd.data, state = data.state;
    var same = !!was && !!was.ask && !!data.ask && was.ask.id === data.ask.id;
    var fresh = !!was && !!was.ask && !!data.ask && was.ask.id !== data.ask.id;   // a new card: no stale hold
    if (was && (was.state !== state || fresh)) {
      cd.held = null;
      clearTimeout(cd.holdTimer);
      p.askPanel.classList.remove('answered');
    }
    if (data.ask && !same) {                    // a card that has just come (a new id): its buttons stay off for a moment, so
      cd.another = fresh;                       // a click aimed at the last card cannot answer it; one that replaced a card
      cd.guardUntil = performance.now() + CODE_GUARD_MS;     // at once says it is another request
      clearTimeout(cd.guardTimer);
      cd.guardTimer = setTimeout(function () {
        if (codeScreen === cd && cd.data) {
          syncCodeActs(cd, cd.data);
        }
      }, CODE_GUARD_MS + 20);
    } else if (!data.ask) {
      cd.another = false;
      cd.guardUntil = 0;
      clearTimeout(cd.guardTimer);
    }
    cd.data = data;
    cd.base = data.seconds;
    cd.at = performance.now();
    var ended = CODE_ENDED.indexOf(state) >= 0;
    cd.el.className = 'cd s-' + state + (data.end && data.end.tests === 'bad' ? ' tests-bad' : '')
      + (cd.el.classList.contains('entering') ? ' entering' : '');
    // the header band
    setText(p.whereHead, CODE_WORDS.where);
    setText(p.whereProject, data.project.toUpperCase());
    setText(p.whereState, CODE_WORDS.states[state]);
    setText(p.run, data.turns || data.max_turns
      ? CODE_WORDS.turns + data.turns + (data.max_turns ? CODE_WORDS.of + data.max_turns : '') : '');
    p.run.hidden = !(data.turns || data.max_turns);
    // the task
    setText(p.model, data.model);
    setText(p.askModel, data.model);
    setText(p.endModel, data.model);
    p.taskTitle.replaceChildren(document.createTextNode(data.title), p.titleProject);
    setText(p.titleProject, data.project);
    var line = CODE_WORDS.lines[state];
    if (state === 'done' && data.end && CODE_WORDS.testsWords[data.end.tests]) {
      line += ' · ' + CODE_WORDS.testsWords[data.end.tests];
    }
    setText(p.stat, line);
    p.block.forEach(function (block, index) {
      block.classList.toggle('f', index < data.blocks);
    });
    setText(p.counts, countOf(data.files_total, CODE_WORDS.file) + CODE_WORDS.slash + countOf(data.asks, CODE_WORDS.ask));
    setTime(cd);
    // now, the log, the latest change, the files
    var nowText = data.now;
    if (nowText !== cd.now) {
      cd.now = nowText;
      typeNow(cd, nowText);
    }
    setLog(cd, data.log);
    setDiff(cd, data.diff);
    setChips(cd, data);
    setRing(cd, data.ring, state);
    // the card, the end card, the question
    if (data.ask) {
      setAsk(cd, data.ask, same);
    }
    if (ended) {
      setEnd(cd, data);
    }
    if (data.pick) {
      setPick(cd, data.pick);
    }
    var asked = !!data.ask;
    if (asked && !(was && was.ask)) {
      codeShock(cd, 'am', 2);
    }
    p.askPanel.hidden = !asked;
    p.endPanel.hidden = !ended;
    cd.state = state;
    setCodeOrb(state === 'pick' ? CODE_RIG.pickScale : CODE_RIG.orbScale);
    syncCodeActs(cd, data);
    codeEnter(cd, state, asked, ended);
    clearInterval(cd.tickTimer);
    if (state === 'working' || state === 'waits') {
      cd.tickTimer = setInterval(function () { setTime(cd); }, 1000);
    }
    placeCode();
  }

  function codeEnter(cd, state, asked, ended) { // the panels that open now boot in; the rest are as they were
    var p = cd.p;
    var open = {task: state !== 'pick', nowPanel: state !== 'pick', logPanel: state !== 'pick',
                diffPanel: state === 'working' || state === 'waits', askPanel: asked, endPanel: ended};
    cd.opened = cd.opened || {};
    Object.keys(open).forEach(function (name) {
      var node = p[name], on = open[name];
      node.classList.toggle('open', on);
      if (on && !cd.opened[name] && K > 0) {
        node.classList.remove('boot');
        void node.offsetWidth;
        node.classList.add('boot');
        setTimeout(function () { node.classList.remove('boot'); }, 1300 * K);
      }
      cd.opened[name] = on;
    });
    p.pick.classList.toggle('open', state === 'pick');
    p.pickQ.hidden = state !== 'pick';
    p.strip.classList.toggle('open', state !== 'pick');
    cd.p.rigRing.classList.toggle('open', state !== 'pick');
    p.left.classList.toggle('cd-dim', asked);
    p.diffPanel.classList.toggle('cd-dim', asked);
    p.chips.classList.toggle('cd-dim', asked);
  }

  // ---- where everything is (the ring and the beams follow the orb; they are placed again on each resize) ------------

  function placeCode() {
    var cd = codeScreen;
    if (!cd || !canvas || !cd.data) {
      return;
    }
    var p = cd.p, box = cd.el.getBoundingClientRect();
    if (box.width < 2) {
      return;
    }
    var places = orbPlaces(), fit = places.fit;
    var cx = places.rest.x - box.left, cy = places.rest.y - box.top;
    var R = CODE_RIG.ring * fit, LAB = CODE_RIG.label * fit;
    cd.el.style.setProperty('--cd-ring', (R + LAB).toFixed(1) + 'px');     // (the columns keep out of the ring's labels)
    p.rig.setAttribute('width', String(Math.round(box.width)));
    p.rig.setAttribute('height', String(Math.round(box.height)));
    p.rig.setAttribute('viewBox', '0 0 ' + Math.round(box.width) + ' ' + Math.round(box.height));
    p.rigRing.style.setProperty('--cx', cx.toFixed(1) + 'px');
    p.rigRing.style.setProperty('--cy', cy.toFixed(1) + 'px');
    var at = function (radius, degrees) {
      var rad = degrees * Math.PI / 180;
      return [cx + radius * Math.cos(rad), cy + radius * Math.sin(rad)];
    };
    p.ticks.forEach(function (tick, index) {
      var angle = index * 6;
      var from = at(R + CODE_RIG.tickFrom * fit, angle);
      var to = at(R + (index % 5 ? CODE_RIG.tickFrom + CODE_RIG.tick : CODE_RIG.tickFrom + CODE_RIG.tickLong) * fit, angle);
      tick.setAttribute('x1', from[0].toFixed(1));
      tick.setAttribute('y1', from[1].toFixed(1));
      tick.setAttribute('x2', to[0].toFixed(1));
      tick.setAttribute('y2', to[1].toFixed(1));
    });
    var s0 = at(R + CODE_RIG.sweep * fit, -90), s1 = at(R + CODE_RIG.sweep * fit, -10);
    p.sweep.setAttribute('d', 'M' + s0[0].toFixed(1) + ' ' + s0[1].toFixed(1) + ' A' + (R + CODE_RIG.sweep * fit).toFixed(1)
      + ' ' + (R + CODE_RIG.sweep * fit).toFixed(1) + ' 0 0 1 ' + s1[0].toFixed(1) + ' ' + s1[1].toFixed(1));
    p.sweep.style.transformOrigin = cx.toFixed(1) + 'px ' + cy.toFixed(1) + 'px';
    for (var i = 0; i < CODE_WORDS.steps.length; i += 1) {
      var a0 = -90 + i * 72 + CODE_RIG.gap, a1 = -90 + (i + 1) * 72 - CODE_RIG.gap;
      var from0 = at(R, a0), to0 = at(R, a1), mid = at(R + LAB, (a0 + a1) / 2);
      var d = 'M' + from0[0].toFixed(1) + ' ' + from0[1].toFixed(1) + ' A' + R.toFixed(1) + ' ' + R.toFixed(1) + ' 0 0 1 '
        + to0[0].toFixed(1) + ' ' + to0[1].toFixed(1);
      p.tracks[i].setAttribute('d', d);
      p.arcs[i].setAttribute('d', d);
      p.glows[i].setAttribute('d', d);
      p.labels[i].setAttribute('x', mid[0].toFixed(1));
      p.labels[i].setAttribute('y', (mid[1] + 3).toFixed(1));
      p.labels[i].setAttribute('text-anchor', 'middle');
    }
    // the beams: from the orb's middle to where each is going
    var targets = [], state = cd.data.state;
    var rel = function (node, side) {
      var r = node.getBoundingClientRect();
      return [(side === 'right' ? r.right : r.left) - box.left, r.top + r.height / 2 - box.top];
    };
    p.chip.forEach(function (chip, index) {
      var on = chip.el.classList.contains('cur');
      targets[index] = on ? rel(chip.el, 'left') : null;
    });
    targets[3] = state === 'waits' && !p.askPanel.hidden ? rel(p.askPanel, 'left') : null;
    var cards = Array.prototype.slice.call(p.pickCards.children);
    for (var c = 0; c < 4; c += 1) {
      var card = state === 'pick' ? cards[c] : null;
      if (!card) {
        targets[4 + c] = null;
        continue;
      }
      var cardBox = card.getBoundingClientRect();
      var left = cardBox.left + cardBox.width / 2 < places.rest.x;
      targets[4 + c] = [(left ? cardBox.right : cardBox.left) - box.left, cardBox.top + cardBox.height / 2 - box.top];
    }
    targets.forEach(function (target, index) {
      var beam = p.beams[index], pulse = p.pulses[index];
      var on = !!target, amber = index === 3;
      beam.classList.toggle('on', on);
      beam.classList.toggle('am', amber);
      pulse.classList.toggle('on', on);
      pulse.classList.toggle('am', amber);
      if (on) {
        beam.setAttribute('x1', cx.toFixed(1));
        beam.setAttribute('y1', cy.toFixed(1));
        beam.setAttribute('x2', target[0].toFixed(1));
        beam.setAttribute('y2', target[1].toFixed(1));
        pulse.setAttribute('cx', cx.toFixed(1));
        pulse.setAttribute('cy', cy.toFixed(1));
        pulse.style.setProperty('--dx', (target[0] - cx).toFixed(1) + 'px');
        pulse.style.setProperty('--dy', (target[1] - cy).toFixed(1) + 'px');
      }
    });
  }

  function codeShown() {
    return !!codeScreen && !!codeScreen.data;
  }

  function setCodeOrb(scale, at, snap) {       // the orb is smaller while this screen shows (eased): its scale, 1 at rest
    at = at || {x: 0, y: 0};                   // (the MEETING screen also moves it: ``at``, px from its resting place;
    if (codeEase && codeEase.to === scale && codeEase.toAt.x === at.x && codeEase.toAt.y === at.y) {     // ``snap``: at once)
      return;                                  // (already on its way)
    }
    codeOrbTo = scale;
    codeOrbToAt = {x: at.x, y: at.y};
    if (!canvas || !ORB || (codeOrbNow === codeOrbTo && codeOrbAt.x === at.x && codeOrbAt.y === at.y)) {
      return;
    }
    if (K === 0 || document.hidden || snap) {
      codeOrbNow = codeOrbTo;
      codeOrbAt = {x: at.x, y: at.y};
      codeEase = null;
      placeCanvas();
      return;
    }
    codeEase = {from: codeOrbNow, to: codeOrbTo, fromAt: {x: codeOrbAt.x, y: codeOrbAt.y}, toAt: {x: at.x, y: at.y},
                began: performance.now(), ms: CODE_ORB_MS * K};
    placeCanvas();
    if (!ORB.trip) {                           // (its canvas is as large as the orb at full size, at both ends of the ease)
      var places = orbPlaces();
      setOrbBox(boxAround([{x: places.rest.x + codeEase.fromAt.x, y: places.rest.y + codeEase.fromAt.y, s: 1},
                           {x: places.rest.x + at.x, y: places.rest.y + at.y, s: 1}], ORB.fit));
    }
    wake();
  }

  function stepCodeOrb(now) {                  // (in the orb's own frame) the size moves along its ease
    var o = ORB;
    if (!codeEase) {
      return;
    }
    var own = clamp((now - codeEase.began) / codeEase.ms, 0, 1), eased = easeOutCubic(own);
    codeOrbNow = codeEase.from + (codeEase.to - codeEase.from) * eased;
    codeOrbAt = {x: codeEase.fromAt.x + (codeEase.toAt.x - codeEase.fromAt.x) * eased,
                 y: codeEase.fromAt.y + (codeEase.toAt.y - codeEase.fromAt.y) * eased};
    if (!o.trip) {
      var moved = orbPlace(o.form);
      o.s = moved.s;
      o.x = moved.x;
      o.y = moved.y;
    }
    if (own >= 1) {
      codeOrbNow = codeEase.to;
      codeOrbAt = {x: codeEase.toAt.x, y: codeEase.toAt.y};
      codeEase = null;
      placeCanvas();
    }
    placeCode();
    placeMeeting();
  }

  function codeFrame(message) {                // a "code" frame: this screen (made at the first one), in place after
    if (!onlyKeys(message, FRAME_FIELDS) || typeof message.id !== 'string' || !ID.test(message.id)
        || !words(message.title, CAPS.title) || !words(message.meta, CAPS.meta)
        || !words(message.status_text, CAPS.status_text) || !words(message.status_meta, CAPS.status_meta)
        || !words(message.waits, CAPS.waits) || STATUSES.indexOf(message.status) < 0
        || typeof message.changed !== 'boolean' || typeof message.pinned !== 'boolean'
        || typeof message.closed !== 'boolean' || message.group !== undefined || message.fact !== undefined
        || (message.retry !== undefined && message.retry !== false) || !checkCode(message.body)) {
      return drop('shape');
    }
    if ((codeScreen && codeScreen.id !== message.id) || meetScreen) {
      return drop('shape');                    // one screen at a time: its id stays (and the MEETING screen's goes first)
    }
    dropWeek();                                // (the CALENDAR screen gives way to this one)
    var c = makeCanvas();
    var fresh = !codeScreen;
    if (fresh) {
      codeScreen = makeCode(message.id);
      c.el.appendChild(codeScreen.el);
      document.documentElement.classList.add('code-on');
    }
    fillCode(codeScreen, message.body);
    if (fresh) {
      codeScreen.el.classList.add('entering');
      setTimeout(function () { if (codeScreen) { codeScreen.el.classList.remove('entering'); } }, 900 * K + 60);
      placeCode();
    }
    return true;
  }

  function removeCode() {                      // the app took the screen away: the board and the orb as they were
    var cd = codeScreen;
    if (!cd) {
      return;
    }
    clearInterval(cd.typeTimer);
    clearInterval(cd.tickTimer);
    clearTimeout(cd.holdTimer);
    clearTimeout(cd.guardTimer);
    codeScreen = null;
    cd.el.remove();
    document.documentElement.classList.remove('code-on');
    setCodeOrb(1);
    schedulePack('full');
  }

  function codeLook() {                        // the screen as it is now, in numbers and words (the probes' own word on it)
    var cd = codeScreen;
    if (!cd) {
      return null;
    }
    var p = cd.p, box = function (node) {
      var r = node.getBoundingClientRect();
      return [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)];
    };
    var shown = function (node) { return !node.hidden && node.getClientRects().length > 0; };
    var places = orbPlaces();
    return {
      state: cd.data ? cd.data.state : '', id: cd.id, orb: [Math.round(places.rest.x), Math.round(places.rest.y)],
      orb_scale: Math.round(orbPlace(ORB.form).s * 1000) / 1000, fit: Math.round(places.fit * 1000) / 1000,
      where: p.where.textContent, run: p.run.textContent, clock: p.clock.textContent, stat: p.stat.textContent,
      title: p.taskTitle.textContent, model: p.model.textContent, counts: p.counts.textContent, now: p.now.textContent,
      blocks: p.block.filter(function (node) { return node.classList.contains('f'); }).length,
      ring: p.arcs.map(function (node) { return node.getAttribute('class').replace('cd-arc', '').trim(); }),
      labels: p.labels.map(function (node) { return node.textContent; }),
      log: Array.prototype.map.call(p.log.children, function (row) { return row.textContent; }),
      log_classes: Array.prototype.map.call(p.log.children, function (row) { return row.className; }),
      diff_file: p.diffFile.textContent,
      diff: Array.prototype.map.call(p.diff.children, function (row) { return [row.className, row.textContent]; }),
      chips: p.chip.map(function (chip) {
        return {on: chip.el.classList.contains('in'), cur: chip.el.classList.contains('cur'), name: chip.name.textContent,
                add: chip.added.textContent, del: chip.removed.textContent, what: chip.what.textContent,
                kind: chip.kind.textContent, box: box(chip.el)};
      }),
      beams: p.beams.map(function (beam) { return beam.classList.contains('on') ? beam.getAttribute('class') : ''; }),
      ask: shown(p.askPanel) ? {head: p.askHead.textContent, title: p.askTitle.textContent, cmd: p.cmdText.textContent,
        why: p.whyText.textContent, why_shown: !p.whyText.hidden, changes: p.changesText.textContent,
        note: p.kindNote.textContent, cls: p.askPanel.className, box: box(p.askPanel),
        acts: Array.prototype.map.call(p.askActs.children, function (node) {
          return {key: node.className.split(' ')[1], text: node.textContent, disabled: node.disabled, box: box(node)};
        }), novoice: p.noVoice.textContent, stamp: p.stamp.textContent} : null,
      end: shown(p.endPanel) ? {head: p.endHead.textContent, title: p.endTitle.textContent, sum: p.sum.textContent,
        tests: p.factTestsV.innerText, tests_cls: p.factTests.className, files: p.nFiles.textContent + p.filesWord.textContent,
        rows: Array.prototype.map.call(p.flist.children, function (row) { return row.textContent; }),
        note: p.undoNote.textContent, cls: p.endPanel.className, box: box(p.endPanel),
        acts: Array.prototype.map.call(p.endActs.children, function (node) {
          return {key: node.className.split(' ')[1], text: node.textContent, disabled: node.disabled, box: box(node)};
        })} : null,
      pick: shown(p.pick) && p.pick.classList.contains('open') ? {
        question: p.pickQ.textContent, heard: p.pickHeard.textContent, heard_shown: !p.pickYou.hidden,
        cards: Array.prototype.map.call(p.pickCards.children, function (card) {
          return {cls: card.className, kick: card.children[0].textContent, name: card.children[1].textContent,
                  path: card.children[2].textContent, tags: Array.prototype.map.call(card.children[3].children, function (tag) {
                    return [tag.className, tag.textContent];
                  }), button: card.children[4].textContent, box: box(card), button_box: box(card.children[4])};
        }), back: Array.prototype.map.call(p.pickBack.children, function (node) { return node.textContent; })} : null,
      stop: p.btn.stop.parentNode && shown(p.btn.stop) ? {where: p.btn.stop.parentNode.className, box: box(p.btn.stop)} : null,
      panels: {task: box(p.task), now: box(p.nowPanel), log: box(p.logPanel), diff: box(p.diffPanel), strip: box(p.strip)},
      shocks: p.fx.children.length, held: cd.held
    };
  }

  // ---- the MEETING screen (live meeting helper part 4; PLAN-meeting; the owner-approved "full flow" mock) ----------------
  // One frame kind, "meeting", is a whole screen, like "code": a layer of its own over the canvas, the board's frames out
  // of sight meanwhile. Live: the captions on the left (lines rise in, the newest has its cursor, a line a card came from is
  // flagged), the canvas's own orb at the top of the middle with a ring of bars round it (its left half the microphone, its
  // right half the call), the running notes under it, and on the right the cards: the amber NEEDS YOUR OK card of a
  // to-do, a calendar slot or (at the end) a follow-up email, which glitches in, keeps its buttons off for 700 ms, and turns
  // green when the owner keeps it. After End call the summary replaces the captions and the notes and writes itself in word
  // by word; then the list of meetings on this PC (the new one slides in). The page says every label itself and sets every
  // word with textContent; a press asks the app ("meeting": the frame, a key, and with a card's key the card's id) and
  // changes nothing here until the app's next frame (the invite tick shows at once and is the app's to confirm). Only a real
  // click or key: a script's click is dropped, voice never has a button, and nothing here ever takes the focus. Motion is the
  // CODE screen's house: every duration x --k, only under motion on, nothing endless on a hidden page; with motion off every
  // state rests in its final look with nothing hidden and no timer or frame request running for the looks.
  var MT = {
    phases: ['idle', 'live', 'ending', 'done', 'saved'], listening: ['starting', 'listening', 'speech_missing', 'failing'],
    devices: ['gpu', 'cpu'], who: ['you', 'others', 'room'], flags: ['', 'todo', 'calendar', 'email'],
    kinds: ['todo', 'calendar', 'email'], statuses: ['waiting', 'kept', 'not this', 'undone', 'failed'],
    markKinds: ['todo', 'calendar', 'email', 'notes'], markStatuses: ['', 'waiting', 'kept'],
    mailTags: ['', 'emailed_before', 'new_recipient'], actionTags: ['', 'todo', 'calendar', 'waiting'], tones: ['', 'ok', 'am'],
    acts: ['end_call', 'stop_listening', 'open_transcript', 'keep_transcript', 'delete_transcript', 'open_meetings', 'start']
  };
  var MT_CAPS = {lines: 12, line: 240, n: 999999, cards: 6, detail: 80, quote: 160, note: 160, busy: 6, guest: 24, to: 80,
                 subject: 120, body: 500, markers: 16, notes: 6, noteText: 120, overview: 900, item: 140, actions: 6,
                 action: 80, actionMeta: 60, recent: 6, rowTags: 5, tag: 24, date: 16, lag: 60000, ms: 600000,
                 version: 99999, minutes: 1440, seconds: 86400, level: 100, day: 1440, when: 24};
  var MT_GUARD_MS = 700;                       // a card that has just come keeps its buttons off this long (a fixed 700 ms,
                                               // not x --k, motion off too): a click meant for the call must not land on it
  var MT_WHY_MAX = 200;                        // the optional reason beside Not this (board.protocol.WHY_CAP)
  var MT_HOLD_MS = 3000, MT_WORD_MS = 55, MT_ITEM_MS = 560, MT_SHOCK_MS = 1100, MT_SHOCKS = 6, MT_FLY_MS = 700;
  var MT_BARS = 84, MT_BAR_MS = 90, MT_BEAM_MS = 2600, MT_CHUNKS = 11;
  var MT_WORDS = {
    screen: 'Meeting', where: 'Meeting // ', untitled: 'Meeting', minutes: ' min booked',
    states: {idle: 'No call', live: 'Listening', ending: 'Call ended', done: 'Call ended', saved: 'Saved'},
    listening: {starting: 'Starting', listening: 'Listening', speech_missing: 'Speech add-on missing',
                failing: 'Not hearing the call'},
    captions: 'Live captions', pc: 'This PC’s audio', device: {gpu: 'GPU', cpu: 'CPU'},
    who: {you: 'You', others: 'Others', room: 'Room'}, flags: {todo: 'To-do', calendar: 'Calendar', email: 'Email'},
    noAudio: 'No audio file. Words stay on this PC.', audio: 'Audio kept 7 days. Words stay on this PC.',
    mic: 'Mic', call: 'Call', lag: 'Lag ', found: 'Found ', textOnly: 'Text only during a call',
    notes: 'Running notes', upto: 'Up to ', starts: 'Starts after 3 min',
    notesWait: 'Notes build in pieces while you talk, so the summary is mostly written before the call ends.',
    groups: {topics: 'Topics', decided: 'Decided', todos: 'To do', open: 'Open'}, inTodos: 'In to-dos',
    agreed: 'Agreed in this call', fromCall: 'From this call', waiting: ' waiting',
    idle: 'Listening for things you agree on.', kinds: {todo: 'To-do', calendar: 'Calendar', email: 'Follow-up email'},
    noClick: 'Nothing happens without your click',
    needs: 'Needs your OK // ', kept: 'Kept // ', sent: 'Sent // ', undone: 'Undone // ', at: 'at ', fromSummary: 'from the summary',
    stamp: 'Added', due: 'Due', goesTo: 'Goes to', notion: 'Notion · To-do’s', youSaid: 'You said', due2: ' · due ',
    free: 'you’re free then', clash: 'clashes with ', invite: 'Invite ', inviteToo: ' too',
    inviteNote: 'Google emails the invite. Tick to allow it.', to: 'To', before: 'Emailed before', newOne: 'New recipient',
    mini: {todo: 'To-do added', calendar: 'On your calendar', email: 'Sent to '}, undone2: 'Undone',
    noVoice: 'Voice can’t approve. Click to decide.', sendNote: 'Sends only on your click, with Undo for a few seconds.',
    keep: {todo: 'Add to my to-dos', calendar: 'Add to my calendar', email: 'Send'}, send: 'Send to ',
    edit: 'Edit', notThis: 'Not this', undo: 'Undo', why: "Why? I'll remember",
    sum: 'Summary // Call ended · ', min: ' min', since: 'End call to summary', writing: 'Writing', done: 'Done', secs: 's',
    decided: 'Decided', open: 'Still open', actions: 'Action items',
    tags: {todo: 'In your to-dos', calendar: 'On your calendar', waiting: 'Waiting for your click'},
    foot: 'Finished from the running notes and the last two minutes. Nothing was written down twice.',
    list: 'Meetings // on this PC', weeks: 'Last 2 weeks', none: 'No meetings on this PC yet.',
    openRow: 'Open', saved: 'Saved in briefing-reader\\meetings on this PC: transcript, notes, summary and cards. ',
    noAudio2: 'No audio. ', audio2: 'Audio kept 7 days. ', deletes: 'Deletes itself on ', unless: ' unless you keep it.',
    keptOn: 'Kept until you delete it.', idleFoot: 'Nothing is recorded until you start a meeting and everyone knows.',
    mins: ' min', acts: {end_call: 'End call', stop_listening: 'Stop listening', open_transcript: 'Open transcript',
                          keep_transcript: 'Keep it', delete_transcript: 'Delete it now', open_meetings: 'All meetings',
                          start: 'Start a meeting'},
    keptBtn: 'Kept'
  };
  var meetScreen = null;                       // {id, el, p: its parts, data, ...}; null: no MEETING screen

  function mtLine(row) {                       // one caption line, as board.protocol._meeting_line checks it
    return exactKeys(row, ['n', 'who', 'text', 'at', 'flag', 'partial']) && whole(row.n, 0, MT_CAPS.n)
      && MT.who.indexOf(row.who) >= 0 && words(row.text, MT_CAPS.line) && whole(row.at, 0, MT_CAPS.seconds)
      && MT.flags.indexOf(row.flag) >= 0 && typeof row.partial === 'boolean';
  }

  function mtCal(cal) {
    if (!exactKeys(cal, ['day', 'start', 'end', 'from', 'to', 'busy', 'clash', 'guest', 'invite'])
        || !words(cal.day, MT_CAPS.when) || !whole(cal.from, 0, MT_CAPS.day) || !whole(cal.to, cal.from + 1, MT_CAPS.day)
        || !whole(cal.start, 0, MT_CAPS.day) || !whole(cal.end, cal.start, MT_CAPS.day) || !list(cal.busy, MT_CAPS.busy)
        || !words(cal.clash, CAPS.title) || !words(cal.guest, MT_CAPS.guest) || typeof cal.invite !== 'boolean'
        || (cal.invite && cal.guest === '')) {
      return false;
    }
    return cal.busy.every(function (item) {
      return exactKeys(item, ['start', 'end']) && whole(item.start, cal.from, cal.to) && whole(item.end, item.start, cal.to);
    });
  }

  function mtMail(mail) {
    return exactKeys(mail, ['to', 'tag', 'subject', 'body', 'name']) && words(mail.to, MT_CAPS.to)
      && MT.mailTags.indexOf(mail.tag) >= 0 && words(mail.subject, MT_CAPS.subject) && words(mail.body, MT_CAPS.body)
      && words(mail.name, MT_CAPS.guest);
  }

  function mtCard(card) {
    var keys = ['id', 'kind', 'status', 'title', 'detail', 'quote', 'line', 'at', 'undo', 'note', 'cal', 'mail'];
    return exactKeys(card, keys) && typeof card.id === 'string' && ID.test(card.id) && MT.kinds.indexOf(card.kind) >= 0
      && MT.statuses.indexOf(card.status) >= 0 && words(card.title, CAPS.title) && card.title !== ''
      && words(card.detail, MT_CAPS.detail) && words(card.quote, MT_CAPS.quote) && whole(card.line, -1, MT_CAPS.n)
      && whole(card.at, 0, MT_CAPS.seconds) && typeof card.undo === 'boolean' && words(card.note, MT_CAPS.note)
      && (card.cal === null) === (card.kind !== 'calendar') && (card.mail === null) === (card.kind !== 'email')
      && (card.cal === null || mtCal(card.cal)) && (card.mail === null || mtMail(card.mail));
  }

  function mtWordList(value, cap) {
    return list(value, MT_CAPS.notes) && value.every(function (item) { return words(item, cap); });
  }

  function mtSummary(sum) {
    var keys = ['overview', 'overview_done', 'decided', 'decided_done', 'actions', 'actions_done', 'open', 'open_done',
                'since_ms', 'first_ms', 'full_ms'];
    return exactKeys(sum, keys) && words(sum.overview, MT_CAPS.overview) && typeof sum.overview_done === 'boolean'
      && mtWordList(sum.decided, MT_CAPS.item) && typeof sum.decided_done === 'boolean' && list(sum.actions, MT_CAPS.actions)
      && sum.actions.every(function (item) {
        return exactKeys(item, ['text', 'meta', 'tag']) && words(item.text, MT_CAPS.action)
          && words(item.meta, MT_CAPS.actionMeta) && MT.actionTags.indexOf(item.tag) >= 0;
      }) && typeof sum.actions_done === 'boolean' && mtWordList(sum.open, MT_CAPS.item) && typeof sum.open_done === 'boolean'
      && whole(sum.since_ms, 0, MT_CAPS.ms) && whole(sum.first_ms, 0, MT_CAPS.ms) && whole(sum.full_ms, 0, MT_CAPS.ms);
  }

  function checkMeeting(d) {                   // the body as board.protocol._meeting_body checks it; false: not shown
    var keys = ['phase', 'meeting', 'title', 'seconds', 'booked', 'listening', 'lag_ms', 'mic', 'call', 'device',
                'audio_kept', 'lines', 'cards', 'markers', 'notes', 'summary', 'kept', 'delete_on', 'recent', 'acts'];
    if (!exactKeys(d, keys) || MT.phases.indexOf(d.phase) < 0
        || !(d.meeting === '' || (typeof d.meeting === 'string' && ID.test(d.meeting))) || !words(d.title, CAPS.title)
        || !whole(d.seconds, 0, MT_CAPS.seconds) || !whole(d.booked, 0, MT_CAPS.seconds)
        || MT.listening.indexOf(d.listening) < 0 || !whole(d.lag_ms, 0, MT_CAPS.lag) || !whole(d.mic, 0, MT_CAPS.level)
        || !whole(d.call, 0, MT_CAPS.level) || MT.devices.indexOf(d.device) < 0 || typeof d.audio_kept !== 'boolean'
        || !list(d.lines, MT_CAPS.lines) || !list(d.cards, MT_CAPS.cards) || !list(d.markers, MT_CAPS.markers)
        || !list(d.recent, MT_CAPS.recent) || !list(d.acts, MT.acts.length) || typeof d.kept !== 'boolean'
        || !words(d.delete_on, MT_CAPS.date)
        || (d.summary === null) !== (d.phase !== 'ending' && d.phase !== 'done')) {
      return false;
    }
    var before = -1, ids = {}, rows = {}, acts = {}, news = 0;
    var notes = d.notes;
    return d.lines.every(function (row) {
      var fine = mtLine(row) && row.n > before;
      before = row.n;
      return fine;
    }) && d.cards.every(function (card) {
      var fine = mtCard(card) && !ids[card.id];
      ids[card.id] = true;
      return fine;
    }) && d.markers.every(function (mark) {
      return exactKeys(mark, ['at', 'kind', 'status']) && whole(mark.at, 0, MT_CAPS.seconds)
        && MT.markKinds.indexOf(mark.kind) >= 0 && MT.markStatuses.indexOf(mark.status) >= 0;
    }) && exactKeys(notes, ['topics', 'decided', 'todos', 'open', 'upto', 'version']) && mtWordList(notes.topics, MT_CAPS.noteText)
      && mtWordList(notes.decided, MT_CAPS.noteText) && mtWordList(notes.open, MT_CAPS.noteText) && list(notes.todos, MT_CAPS.notes)
      && notes.todos.every(function (item) {
        return exactKeys(item, ['text', 'kept']) && words(item.text, MT_CAPS.noteText) && typeof item.kept === 'boolean';
      }) && whole(notes.upto, 0, MT_CAPS.seconds) && whole(notes.version, 0, MT_CAPS.version)
      && (d.summary === null || mtSummary(d.summary)) && d.recent.every(function (row) {
        var fine = exactKeys(row, ['id', 'day', 'time', 'title', 'minutes', 'tags', 'new']) && typeof row.id === 'string'
          && ID.test(row.id) && !rows[row.id] && words(row.day, MT_CAPS.date) && words(row.time, MT_CAPS.date)
          && words(row.title, CAPS.title) && whole(row.minutes, 0, MT_CAPS.minutes) && list(row.tags, MT_CAPS.rowTags)
          && typeof row.new === 'boolean' && row.tags.every(function (tag) {
            return exactKeys(tag, ['words', 'tone']) && words(tag.words, MT_CAPS.tag) && tag.words !== ''
              && MT.tones.indexOf(tag.tone) >= 0;
          });
        rows[row.id] = true;
        news += row.new ? 1 : 0;
        return fine;
      }) && news <= 1 && d.acts.every(function (act) {
        var fine = exactKeys(act, ['key', 'disabled']) && MT.acts.indexOf(act.key) >= 0 && !acts[act.key]
          && typeof act.disabled === 'boolean';
        acts[act.key] = true;
        return fine;
      });
  }

  KINDS.meeting = function (body, frame) {    // (the screen is drawn by meetingFrame, a layer of its own: a "meeting" frame is
    if (!checkMeeting(frame.body)) {           // never a card on the board - this only keeps the board's kinds list whole)
      throw new TypeError('meeting');
    }
  };

  // ---- small things the screen needs ----------------------------------------------------------------------------------

  function mtGeom() {                          // where the columns and the orb are (the CSS says the same, in board.css)
    var w = window.innerWidth, h = window.innerHeight;
    var left = clamp(w * 0.299, 300, 430), right = clamp(w * 0.321, 320, 462);
    var colH = Math.max(200, h - 116 - 186);
    var notes = clamp(colH * 0.4582, 150, 274);
    var area = colH - notes;
    var gap = Math.max(200, w - 56 - left - right - 40);
    return {w: w, h: h, left: left, right: right, colH: colH, notes: notes,
            cx: (w + left - right) / 2, cy: 116 + area * 0.475, u: clamp(Math.min(area / 324, gap / 452), 0.5, 1.2)};
  }

  function mtTime(minute) {                    // 15 * 60 -> "3:00 PM"
    var hour = Math.floor(minute / 60) % 24, rest = minute % 60;
    return (hour % 12 === 0 ? 12 : hour % 12) + ':' + (rest < 10 ? '0' : '') + rest + (hour < 12 ? ' AM' : ' PM');
  }

  function mtRange(start, end) {               // "3:00 to 3:30 PM" ("11:30 AM to 12:30 PM" across noon)
    var a = mtTime(start), b = mtTime(end);
    return (a.slice(-2) === b.slice(-2) ? a.slice(0, -3) : a) + ' to ' + b;
  }

  function mtHour(minute) {
    var hour = Math.floor(minute / 60) % 24;
    return (hour % 12 === 0 ? 12 : hour % 12) + (hour < 12 ? ' AM' : ' PM');
  }

  function mtButton(key, label, cls, press) {  // the CODE screen's own button look (one place for the look)
    var node = button('cd-btn mt-btn ' + cls, '', press);
    node.textContent = label;
    node.dataset.key = key;
    return node;
  }

  function mtAfter(ms, delay, fn) {            // a timer of the screen: gone with it
    var id = setTimeout(function () {
      var at = ms.timers.indexOf(id);
      if (at >= 0) {
        ms.timers.splice(at, 1);
      }
      if (meetScreen === ms) {
        fn();
      }
    }, delay);
    ms.timers.push(id);
    return id;
  }

  function mtGuarded(ms) {                     // a card's first MT_GUARD_MS: every card button is off
    return performance.now() < ms.guardUntil;
  }

  function mtRect(ms, node) {                  // a node's box in the screen's own px
    var box = ms.el.getBoundingClientRect(), r = node.getBoundingClientRect();
    return {x: r.left - box.left, y: r.top - box.top, w: r.width, h: r.height};
  }

  function mtPanel(cls, head) {                // the CODE screen's panel: scan lines, a head, brackets
    var panel = codePanel('mt-fr ' + cls, head);
    return panel;
  }

  // ---- making it ------------------------------------------------------------------------------------------------------

  function makeMeeting(id) {
    var el = make('div', 'cd mt');
    el.id = 'meeting';
    el.setAttribute('role', 'region');
    el.setAttribute('aria-label', MT_WORDS.screen);
    var p = {};
    var ms = {id: id, el: el, p: p, data: null, timers: [], guardUntil: 0, guardTimer: 0, held: {}, lineRecs: new Map(),
              cardRecs: new Map(), markRecs: new Map(), rowRecs: new Map(), noteRecs: {}, ovWords: [], shown: {},
              phase: '', cards: {}, notesVersion: -1, barTimer: 0, swTimer: 0, clockTimer: 0, base: 0, at: 0, levels: {mic: 0, call: 0},
              tick: 0, beamD: ['', '', '', ''], beamKey: ['', '', '', ''], ghosts: 0, shocks: 0, raf: 0, sumSig: {},
              revealAt: 0, newNotes: [], notesBeam: 0, pressed: null, geom: null, waiting: 0, visible: 0};
    // the strip: where, the call's timeline, the clock, End call
    p.strip = make('div', 'mt-strip');
    p.where = make('span', 'c-mono mt-where');
    p.where.setAttribute('aria-live', 'polite');
    p.rec = make('i', 'mt-rec');
    p.whereHead = make('span', '', MT_WORDS.where);
    p.whereTitle = make('span', 'mt-title');
    p.whereState = make('em', '');
    p.where.append(p.rec, p.whereHead, p.whereTitle, p.whereState);
    p.tl = make('div', 'mt-tl');
    p.tl.setAttribute('aria-hidden', 'true');
    p.trk = make('div', 'mt-trk');
    p.fill = make('div', 'mt-fill');
    p.head = make('div', 'mt-head');
    p.ticks = make('div', 'mt-ticks');
    p.marks = make('div', 'mt-marks');
    p.tl.append(p.trk, p.fill, p.ticks, p.marks, p.head);
    p.clock = make('span', 'mt-clock');
    p.booked = make('span', 'c-mono mt-booked');
    p.strip.append(p.where, p.tl, p.clock, p.booked);
    // the ring round the orb, the beams, the pulses and the shock rings
    p.rig = svgNode('svg', 'mt-rig');
    p.rig.setAttribute('aria-hidden', 'true');
    p.rig.setAttribute('focusable', 'false');
    p.ring0 = svgNode('circle', 'mt-ring0');
    p.ring1 = svgNode('circle', 'mt-ring0 dash');
    p.rig.append(p.ring0, p.ring1);
    p.bars = [];
    for (var b = 0; b < MT_BARS; b += 1) {
      var angle = b * 360 / MT_BARS - 90, side = angle > 90 && angle < 270 ? 'y' : 't';
      var bar = svgNode('line', 'mt-bar ' + side);
      p.rig.appendChild(bar);
      p.bars.push({node: bar, c: Math.cos(angle * Math.PI / 180), s: Math.sin(angle * Math.PI / 180), side: side});
    }
    p.lblMic = svgNode('text', 'mt-lbl');
    p.lblMic.textContent = MT_WORDS.mic;
    p.lblCall = svgNode('text', 'mt-lbl');
    p.lblCall.textContent = MT_WORDS.call;
    p.rig.append(p.lblMic, p.lblCall);
    p.beams = svgNode('svg', 'mt-beams');
    p.beams.setAttribute('aria-hidden', 'true');
    p.beams.setAttribute('focusable', 'false');
    p.beam = [];
    for (var m = 0; m < 4; m += 1) {           // amber: line to the orb, orb to the card; cyan: the same for the notes
      var path = svgNode('path', 'mt-beam' + (m > 1 ? ' cy' : ''));
      path.setAttribute('pathLength', '100');
      p.beams.appendChild(path);
      p.beam.push(path);
    }
    p.pulse = [make('i', 'mt-pulse'), make('i', 'mt-pulse'), make('i', 'mt-pulse cy'), make('i', 'mt-pulse cy')];
    p.fx = make('div', 'mt-fx');
    p.fx.setAttribute('aria-hidden', 'true');
    p.lag = make('span', 'c-mono mt-chip mt-lag');
    p.found = make('span', 'c-mono mt-chip mt-found');
    p.sayTag = make('p', 'c-mono mt-saytag');
    p.sayTag.append(make('i', ''), document.createTextNode(MT_WORDS.textOnly));
    // the captions
    var cap = mtPanel('mt-cap', MT_WORDS.captions);
    p.cap = cap.el;
    p.capTags = make('span', 'mt-tags');
    p.pc = make('span', 'mt-tag', MT_WORDS.pc);
    p.device = make('span', 'mt-tag');
    p.capTags.append(p.pc, p.device);
    cap.hd.appendChild(p.capTags);
    cap.title.classList.add('mt-live');
    p.lines = make('div', 'mt-lines');
    p.lines.setAttribute('role', 'log');
    p.lines.setAttribute('aria-live', 'off');
    p.capFoot = make('div', 'mt-foot');
    p.capText = make('span', 'mt-foottext');
    p.capFoot.appendChild(p.capText);
    cap.el.append(p.lines, p.capFoot);
    // the running notes
    var notes = mtPanel('mt-notes', MT_WORDS.notes);
    p.notes = notes.el;
    p.reach = make('span', 'c-mono');
    notes.hd.appendChild(p.reach);
    notes.title.classList.add('mt-live');
    p.chunks = make('div', 'mt-chunks');
    p.chunks.setAttribute('aria-hidden', 'true');
    p.chunk = [];
    for (var k = 0; k < MT_CHUNKS; k += 1) {
      var chunk = make('i');
      p.chunks.appendChild(chunk);
      p.chunk.push(chunk);
    }
    p.nl = make('div', 'mt-nl');
    p.group = {};
    ['topics', 'decided', 'todos', 'open'].forEach(function (name) {
      var row = make('div', 'mt-ng');
      var ul = make('ul');
      row.append(make('span', 'c-mono', MT_WORDS.groups[name]), ul);
      row.hidden = true;
      p.nl.appendChild(row);
      p.group[name] = {row: row, ul: ul};
    });
    p.nwait = make('p', 'mt-nwait', MT_WORDS.notesWait);
    notes.el.append(p.chunks, p.nl, p.nwait);
    // the summary (after End call)
    var sum = mtPanel('mt-sum', '');
    p.sum = sum.el;
    p.sumHead = sum.title;
    p.sw = make('div', 'mt-sw');
    p.swNum = make('span', '');
    p.swUnit = make('small', '', MT_WORDS.secs);
    var swT = make('div', 't');
    swT.append(p.swNum, p.swUnit);
    p.swState = make('div', 'st');
    p.sw.append(make('span', 'c-mono', MT_WORDS.since), swT, p.swState);
    p.sumTitle = make('h2', 'cd-h mt-sh');
    p.ov = make('p', 'mt-ov');
    p.cols = make('div', 'mt-cols');
    var left = make('div'), right = make('div');
    p.blk = {};
    [['decided', left], ['open', left], ['actions', right]].forEach(function (pair) {
      var block = make('div', 'mt-blk');
      var holder = pair[0] === 'actions' ? make('div', 'mt-ais') : make('ul');
      block.append(make('span', 'c-mono', MT_WORDS[pair[0]]), holder);
      pair[1].appendChild(block);
      p.blk[pair[0]] = {el: block, list: holder};
    });
    p.cols.append(left, right);
    p.sumFoot = make('div', 'mt-sumfoot');
    p.sumFoot.appendChild(make('p', '', MT_WORDS.foot));
    sum.el.append(p.sw, p.sumTitle, p.ov, p.cols, p.sumFoot);
    // the list of meetings (saved, and before any call)
    var listing = mtPanel('mt-list', MT_WORDS.list);
    p.list = listing.el;
    p.listHead = listing.hd;
    p.weeks = make('span', 'c-mono', MT_WORDS.weeks);
    listing.hd.appendChild(p.weeks);
    p.rows = make('div', 'mt-rows');
    p.none = make('p', 'mt-none', MT_WORDS.none);
    p.listFoot = make('div', 'mt-where');
    p.listText = make('p', '');
    p.listFoot.appendChild(p.listText);
    listing.el.append(p.rows, p.none, p.listFoot);
    // the cards' column
    p.col = make('div', 'mt-col');
    p.colHead = make('div', 'mt-colh');
    p.colTitle = make('span', 'c-mono');
    p.colCount = make('span', 'c-mono mt-n');
    p.colHead.append(p.colTitle, p.colCount);
    p.idle = make('div', 'mt-idle');
    p.idle.append(make('p', '', MT_WORDS.idle));
    var kinds = make('div', 'mt-kinds');
    MT.kinds.forEach(function (kind) { kinds.appendChild(make('span', 'mt-tag', MT_WORDS.kinds[kind])); });
    p.idle.append(kinds, make('span', 'c-mono', MT_WORDS.noClick));
    p.cards = make('div', 'mt-cards');
    p.cards.setAttribute('aria-live', 'polite');
    p.col.append(p.colHead, p.idle, p.cards);
    el.append(p.strip, p.rig, p.beams, p.fx, p.cap, p.notes, p.sum, p.list, p.col, p.lag, p.found, p.sayTag);
    p.pulse.forEach(function (node) { p.fx.appendChild(node); });
    // the page's buttons (kept between frames: the keyboard stays on the one it has), put where the phase wants them
    p.btn = {};
    var cls = {end_call: 'deny', stop_listening: 'stop', open_transcript: '', keep_transcript: '', delete_transcript: 'deny',
               open_meetings: 'stop', start: 'open_project'};
    MT.acts.forEach(function (key) {
      p.btn[key] = mtButton(key, MT_WORDS.acts[key], cls[key], function (event) { meetPress(key, '', event); });
    });
    return ms;
  }

  // ---- presses ---------------------------------------------------------------------------------------------------------

  function meetPress(key, card, event, why) { // a real click or key only; the app decides (it may refuse a stale one)
    var ms = meetScreen;
    if (!ms || !ms.data || (event && event.isTrusted === false)) {
      return;
    }
    if (event && event.currentTarget) {
      ms.pressed = event.currentTarget;
    }
    var payload = {id: ms.id, key: key};
    if (card) {
      if (mtGuarded(ms) || ms.held[card]) {
        return;                                // a card that has only just come: this press was aimed at the call
      }
      payload.card = card;
    } else if (key.indexOf('open:') !== 0 && ms.held[key]) {
      return;
    }
    if (key === 'not_this' && why) {
      payload.why = why;                       // the owner's own words with the press; the app keeps them as the card's Why does
    }
    post('meeting', payload);
    holdMeeting(ms, card || key, key);
  }

  function holdMeeting(ms, name, key) {        // the press stands until the app's frame answers (or MT_HOLD_MS)
    ms.held[name] = key;
    mtAfter(ms, MT_HOLD_MS, function () {
      delete ms.held[name];
      if (ms.data) {
        syncMeetButtons(ms);
      }
    });
    var node = ms.pressed;
    if (node && K > 0) {
      node.classList.remove('press');
      void node.offsetWidth;
      node.classList.add('press');
    }
    syncMeetButtons(ms);
  }

  function cardPress(rec, key, event) {
    var ms = meetScreen;
    if (!ms || !ms.data) {
      return;
    }
    if (key === 'invite:on' || key === 'invite:off') {      // the tick shows at once; the app's next frame confirms it
      if (mtGuarded(ms) || ms.held[rec.id] || !event || event.isTrusted === false) {
        return;
      }
      rec.invite = key === 'invite:on';
      rec.inviteUntil = performance.now() + MT_HOLD_MS;
      setInvite(rec, true);
      post('meeting', {id: ms.id, key: key, card: rec.id});     // (a tick holds no button: the owner may go on to Add)
      return;
    }
    var reason = key === 'not_this' && rec.reason ? rec.reason.value.split(/\s+/).join(' ').trim() : '';
    meetPress(key, rec.id, event, reason.slice(0, MT_WHY_MAX));
  }

  function syncMeetButtons(ms) {               // each card's buttons: off while guarded or held
    var off = mtGuarded(ms);
    ms.cardRecs.forEach(function (rec) {
      var disabled = off || !!ms.held[rec.id];
      Array.prototype.forEach.call(rec.el.querySelectorAll('button'), function (node) {
        node.disabled = disabled;
        node.classList.toggle('held', !!ms.held[rec.id] && node === ms.pressed);
      });
    });
    var data = ms.data, p = ms.p;
    if (!data) {
      return;
    }
    var keys = [];
    data.acts.forEach(function (act) {
      var node = p.btn[act.key];
      var host = {end_call: p.strip, stop_listening: p.capFoot, open_transcript: p.sumFoot, delete_transcript: p.sumFoot,
                  keep_transcript: p.listFoot, open_meetings: p.listHead, start: p.listFoot}[act.key];
      keys.push(act.key);
      node.disabled = act.disabled || !!ms.held[act.key] || (act.key === 'keep_transcript' && data.kept);
      node.textContent = act.key === 'keep_transcript' && data.kept ? MT_WORDS.keptBtn : MT_WORDS.acts[act.key];
      if (node.parentNode !== host) {
        host.appendChild(node);
      }
    });
    MT.acts.forEach(function (key) {
      if (keys.indexOf(key) < 0 && p.btn[key].parentNode) {
        p.btn[key].remove();
      }
    });
    p.strip.classList.toggle('has-end', keys.indexOf('end_call') >= 0);
  }

  // ---- the parts, in place ---------------------------------------------------------------------------------------------

  function mtRestart(node, cls) {              // a class's animation plays again (motion on only)
    if (K === 0) {
      return;
    }
    node.classList.remove(cls);
    void node.offsetWidth;
    node.classList.add(cls);
  }

  function mtWordsIn(rec, text, animate) {     // a line's words: the ones already there stay, the rest fade in one by one
    var parts = text.split(' ').filter(function (part) { return part !== ''; });
    var old = rec.words;
    var same = old.length <= parts.length && old.every(function (node, index) { return node.textContent === parts[index]; });
    if (!same) {
      rec.p.textContent = '';
      old = rec.words = [];
      animate = false;
    }
    var fresh = 0;
    for (var index = old.length; index < parts.length; index += 1) {
      var node = make('span', 'w', parts[index]);
      if (animate && K > 0) {
        node.style.setProperty('--wi', String(fresh));
        node.classList.add('in');
      }
      fresh += 1;
      if (index > 0) {
        rec.p.appendChild(document.createTextNode(' '));
      }
      rec.p.appendChild(node);
      old.push(node);
    }
    if (rec.fl && rec.fl.parentNode === rec.p) {
      rec.p.appendChild(rec.fl);               // (the chip stays last)
    }
  }

  function setCaptions(ms, data) {
    var p = ms.p, rows = data.lines, live = data.phase === 'live';
    var last = rows.length ? rows[rows.length - 1].n : -1;
    var byLine = {};
    data.cards.forEach(function (card) {
      if (card.line >= 0 && card.status !== 'not this') {
        byLine[card.line] = card;
      }
    });
    var seen = {}, nodes = [];
    rows.forEach(function (row) {
      var rec = ms.lineRecs.get(row.n);
      var isNew = !rec;
      if (!rec) {
        var el = make('div', 'mt-ln');
        var who = make('span', 'who');
        var text = make('p', '');
        el.append(who, text);
        rec = {n: row.n, el: el, who: who, p: text, words: [], fl: null, flag: ''};
        ms.lineRecs.set(row.n, rec);
        if (ms.linesSeen && K > 0) {
          el.classList.add('new');
        }
      }
      seen[row.n] = true;
      nodes.push(rec.el);
      var card = byLine[row.n];
      var flag = row.flag || (card ? card.kind : '');
      rec.el.classList.toggle('me', row.who === 'you');
      setText(rec.who, MT_WORDS.who[row.who]);
      mtWordsIn(rec, row.text, !isNew || ms.linesSeen);
      var flagged = flag !== '';
      var kept = !!card && card.status === 'kept';
      rec.el.classList.toggle('flag', flagged);
      rec.el.classList.toggle('kept', flagged && kept);
      rec.el.classList.toggle('cur', live && row.n === last);
      rec.el.classList.toggle('old', row.n !== last && !flagged);
      rec.el.classList.toggle('partial', row.partial);
      if (flagged && !rec.fl) {
        rec.fl = make('span', 'fl');
        rec.p.appendChild(rec.fl);
      }
      if (rec.fl) {
        rec.fl.hidden = !flagged;
        if (flagged) {
          rec.fl.className = 'fl ' + flag;
          setText(rec.fl, MT_WORDS.flags[flag]);
        }
      }
      rec.flag = flag;
    });
    ms.lineRecs.forEach(function (rec, key) {
      if (!seen[key]) {
        ms.lineRecs.delete(key);
      }
    });
    placeIn(p.lines, nodes);
    ms.linesSeen = true;
    setText(p.capText, data.audio_kept ? MT_WORDS.audio : MT_WORDS.noAudio);
    setText(p.device, MT_WORDS.device[data.device]);
  }

  function noteItem(ms, name, item, key) {     // one line of the notes: new ones type in, the latest is bright
    var recs = ms.noteRecs[name];
    var rec = recs.get(key);
    if (!rec) {
      var li = make('li', 'nw' + (ms.notesSeen && K > 0 ? ' typed' : ''));
      var text = make('span', '', item.text);
      li.appendChild(text);
      rec = {el: li, ck: null};
      recs.set(key, rec);
      ms.newNotes.push(li);
    }
    var kept = item.kept === true;
    if (kept && !rec.ck) {
      rec.ck = make('span', 'ck', MT_WORDS.inTodos);
      rec.el.appendChild(rec.ck);
    } else if (!kept && rec.ck) {
      rec.ck.remove();
      rec.ck = null;
    }
    return rec;
  }

  function setNotes(ms, data) {
    var p = ms.p, notes = data.notes, groups = {topics: notes.topics.map(function (text) { return {text: text, kept: false}; }),
                                                 decided: notes.decided.map(function (text) { return {text: text, kept: false}; }),
                                                 todos: notes.todos, open: notes.open.map(function (text) { return {text: text, kept: false}; })};
    var fresh = notes.version !== ms.notesVersion;
    ms.newNotes = [];
    var total = 0;
    ['topics', 'decided', 'todos', 'open'].forEach(function (name) {
      var recs = ms.noteRecs[name] || (ms.noteRecs[name] = new Map());
      var items = groups[name], counts = {}, keep = {}, nodes = [];
      items.forEach(function (item) {
        counts[item.text] = (counts[item.text] || 0) + 1;
        var key = item.text + '#' + counts[item.text];
        keep[key] = true;
        nodes.push(noteItem(ms, name, item, key).el);
      });
      recs.forEach(function (rec, key) {
        if (!keep[key]) {
          recs.delete(key);
        }
      });
      placeIn(p.group[name].ul, nodes);
      p.group[name].row.hidden = nodes.length === 0;
      total += nodes.length;
    });
    if (fresh && ms.newNotes.length) {         // the latest update is the bright one; the older ones go back to plain
      Array.prototype.forEach.call(p.nl.querySelectorAll('li.nw'), function (li) {
        if (ms.newNotes.indexOf(li) < 0) {
          li.classList.remove('nw');
        }
      });
    }
    p.nwait.hidden = total > 0;
    var span = mtSpan(data);
    var filled = data.phase === 'live' ? Math.min(MT_CHUNKS, Math.floor(notes.upto / span * MT_CHUNKS)) : MT_CHUNKS;
    p.chunk.forEach(function (chunk, index) { chunk.classList.toggle('f', index < filled); });
    setText(p.reach, total > 0 || notes.version > 0 ? MT_WORDS.upto + clockWords(notes.upto) : MT_WORDS.starts);
    if (fresh && ms.notesSeen && data.phase === 'live') {
      ms.notesBeam = performance.now() + MT_BEAM_MS * K;
      mtShock(ms, 'cy', 1);
      mtAfter(ms, MT_BEAM_MS * K + 60, function () { placeMeeting(); });
    }
    ms.notesVersion = notes.version;
    ms.notesSeen = true;
  }

  function mtSpan(data) {                      // the timeline's length in seconds: the booked time, or a call without one
    if (data.booked > 0) {
      return Math.max(60, data.booked);
    }
    return Math.max(1800, Math.ceil(Math.max(1, data.seconds) / 300) * 300);
  }

  function setStrip(ms, data) {
    var p = ms.p, phase = data.phase, live = phase === 'live';
    setText(p.whereTitle, phase === 'idle' ? '' : (data.title || MT_WORDS.untitled).toUpperCase() + ' // ');
    setText(p.whereState, live ? MT_WORDS.listening[data.listening] : MT_WORDS.states[phase]);
    var span = mtSpan(data), sig = String(span);
    if (ms.spanSig !== sig) {                  // the minute ticks again
      ms.spanSig = sig;
      var step = span <= 3600 ? 300 : (span <= 7200 ? 600 : 1800);
      var nodes = [];
      for (var at = step; at < span; at += step) {
        var tick = make('span', 'tk', String(at / 60));
        tick.style.left = (at / span * 100).toFixed(3) + '%';
        nodes.push(tick);
      }
      p.ticks.replaceChildren.apply(p.ticks, nodes);
      ms.markRecs.forEach(function (rec) { rec.el.style.left = (Math.min(rec.at, span) / span * 100).toFixed(3) + '%'; });
    }
    p.tl.hidden = phase === 'idle';
    p.clock.hidden = phase === 'idle';
    p.booked.hidden = phase === 'idle' || data.booked <= 0;
    setText(p.booked, '/ ' + Math.round(data.booked / 60) + MT_WORDS.minutes);
    setClock(ms);
    // the markers: a diamond where something was found (amber waits, green kept), a small dot where the notes changed
    var seen = {};
    data.markers.forEach(function (mark) {
      var key = mark.at + '|' + mark.kind;
      seen[key] = true;
      var rec = ms.markRecs.get(key);
      if (!rec) {
        var el = make('div', 'mt-mk');
        el.style.left = (Math.min(mark.at, span) / span * 100).toFixed(3) + '%';
        p.marks.appendChild(el);
        rec = {el: el, at: mark.at};
        ms.markRecs.set(key, rec);
        if (K > 0 && ms.marksSeen) {
          requestMeetFrame(ms, function () { el.classList.add('in'); });
        } else {
          el.classList.add('in');
        }
      }
      rec.el.classList.toggle('n', mark.kind === 'notes');
      rec.el.classList.toggle('ok', mark.status === 'kept');
      rec.el.classList.toggle('wait', mark.status === 'waiting');
    });
    ms.markRecs.forEach(function (rec, key) {
      if (!seen[key]) {
        rec.el.remove();
        ms.markRecs.delete(key);
      }
    });
    ms.marksSeen = true;
  }

  function requestMeetFrame(ms, fn) {          // (a marker's pop: the class goes on a frame later, so the transition plays)
    ms.raf += 1;
    requestAnimationFrame(function () {
      requestAnimationFrame(function () {
        if (meetScreen === ms) {
          fn();
        }
      });
    });
  }

  function setClock(ms) {                      // the call's clock runs on from the app's seconds (only while live)
    var data = ms.data, p = ms.p;
    if (!data) {
      return;
    }
    var seconds = data.seconds + (data.phase === 'live' ? Math.floor((performance.now() - ms.at) / 1000) : 0);
    var span = mtSpan(data), f = Math.max(0, Math.min(1, seconds / span));
    setText(p.clock, clockWords(seconds));
    p.fill.style.transform = 'scaleX(' + f.toFixed(4) + ')';
    p.head.style.left = (f * 100).toFixed(3) + '%';
  }

  // ---- the cards ----------------------------------------------------------------------------------------------------

  function makeCard(ms, c) {
    var el = make('section', 'cd-fr mt-card open ' + c.kind);
    el.setAttribute('role', 'group');
    var scan = make('div', 'cd-scan');
    scan.setAttribute('aria-hidden', 'true');
    var stamp = make('span', 'cd-stamp mt-stamp', MT_WORDS.stamp);
    stamp.setAttribute('aria-hidden', 'true');
    var hd = make('div', 'cd-hd');
    var head = make('span', 'c-mono cd-hd-t'), at = make('span', 'c-mono mt-at');
    hd.append(head, at);
    var rec = {id: c.id, kind: c.kind, el: el, status: '', head: head, at: at, stamp: stamp, invite: false, inviteUntil: 0,
               sig: '', mailSig: '', daySig: '', cal: null};
    // kept: the small row (a tick, the title, Undo)
    var mini = make('div', 'mt-fold mt-mini'), miniIn = make('div'), mrow = make('div', 'mt-mrow');
    var tick = make('span', 'mt-tick');
    tick.setAttribute('aria-hidden', 'true');
    rec.miniTitle = make('b', '');
    rec.miniSmall = make('small', '');
    var mt = make('span', 'mt-mt');
    mt.append(rec.miniTitle, rec.miniSmall);
    rec.undo = mtButton('undo', MT_WORDS.undo, 'undo', function (event) { cardPress(rec, 'undo', event); });
    mrow.append(tick, mt, rec.undo);
    miniIn.appendChild(mrow);
    mini.appendChild(miniIn);
    // waiting: the whole card
    var full = make('div', 'mt-fold mt-full'), fullIn = make('div');
    rec.heading = make('h2', 'cd-h mt-ch');
    fullIn.appendChild(rec.heading);
    if (c.kind === 'todo') {
      var why = make('div', 'mt-why');
      rec.due = make('p', '');
      rec.quote = make('p', 'quote');
      rec.dueLabel = make('span', 'c-mono', MT_WORDS.due);
      rec.quoteLabel = make('span', 'c-mono', MT_WORDS.youSaid);
      why.append(rec.dueLabel, rec.due, make('span', 'c-mono', MT_WORDS.goesTo), make('p', '', MT_WORDS.notion),
                 rec.quoteLabel, rec.quote);
      fullIn.appendChild(why);
    } else if (c.kind === 'calendar') {
      rec.day = make('div', 'mt-day');
      rec.free = make('div', 'mt-free');
      rec.chk = button('mt-chk', '', function (event) { cardPress(rec, rec.invite ? 'invite:off' : 'invite:on', event); });
      rec.chk.setAttribute('role', 'checkbox');
      rec.chk.setAttribute('aria-checked', 'false');
      rec.chkBox = make('i', '');
      rec.chkText = make('span', '');
      rec.chkName = make('b', '');
      rec.chkNote = make('small', '', MT_WORDS.inviteNote);
      rec.chkText.append(rec.chkName, rec.chkNote);
      rec.chk.append(rec.chkBox, rec.chkText);
      fullIn.append(rec.day, rec.free, rec.chk);
    } else {
      var to = make('div', 'mt-to');
      rec.toName = make('span', 'who');
      rec.toTag = make('span', 'mt-tag');
      to.append(make('span', 'c-mono', MT_WORDS.to), rec.toName, rec.toTag);
      rec.mail = make('div', 'mt-mail');
      fullIn.append(to, rec.mail);
    }
    rec.note = make('p', 'mt-cnote');
    fullIn.appendChild(rec.note);
    // The optional reason beside Not this (the Approvals card's own "Why? I'll remember"): sent with that press only.
    rec.reason = make('input', 'mt-reason');
    rec.reason.type = 'text';
    rec.reason.maxLength = MT_WHY_MAX;
    rec.reason.placeholder = MT_WORDS.why;
    rec.reason.setAttribute('aria-label', MT_WORDS.why);
    rec.reason.autocomplete = 'off';
    rec.reason.spellcheck = false;
    rec.reason.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') {            // Esc puts the words away (the board's own Esc is for the ask bar)
        rec.reason.value = '';
        event.stopPropagation();
        event.preventDefault();
      } else if (event.key !== 'Tab') {
        event.stopPropagation();               // typing is the field's: no board key (P, Delete, arrows) takes it
      }
    });
    fullIn.appendChild(rec.reason);
    var acts = make('div', 'cd-acts mt-acts');
    var primary = c.kind === 'email' ? 'send' : 'keep';
    rec.keep = mtButton(primary, '', 'allow', function (event) { cardPress(rec, primary, event); });
    rec.edit = mtButton('edit', MT_WORDS.edit, 'deny', function (event) { cardPress(rec, 'edit', event); });
    rec.not = mtButton('not_this', MT_WORDS.notThis, 'stop', function (event) { cardPress(rec, 'not_this', event); });
    if (c.kind === 'email') {                  // only the email card has an editor (the approval card's own)
      acts.append(rec.keep, rec.edit, rec.not);
    } else {
      acts.append(rec.keep, rec.not);
    }
    rec.novoice = make('p', 'cd-novoice mt-novoice', c.kind === 'email' ? MT_WORDS.sendNote : MT_WORDS.noVoice);
    fullIn.append(acts, rec.novoice);
    full.appendChild(fullIn);
    el.append(scan, stamp, hd, mini, full);
    return rec;
  }

  function setInvite(rec, pop) {               // the tick as the app says it, or as the owner just pressed it
    if (!rec.chk) {
      return;
    }
    var now = performance.now();
    var value = now < rec.inviteUntil ? rec.invite : !!(rec.cal && rec.cal.invite);
    if (now >= rec.inviteUntil) {
      rec.invite = value;
    }
    rec.chk.setAttribute('aria-checked', value ? 'true' : 'false');
    rec.chk.classList.toggle('on', value);
    if (pop) {
      mtRestart(rec.chk, 'pop');
    }
  }

  function setDay(rec, cal) {                  // the afternoon: hours, busy times hatched, the new slot
    var sig = JSON.stringify([cal.from, cal.to, cal.start, cal.end, cal.busy]);
    if (sig === rec.daySig) {
      return;
    }
    rec.daySig = sig;
    var span = cal.to - cal.from, pct = function (minute) { return ((minute - cal.from) / span * 100).toFixed(3) + '%'; };
    var nodes = [];
    for (var hour = Math.ceil(cal.from / 60) * 60; hour < cal.to; hour += 60) {
      var line = make('div', 'hr');
      line.style.left = pct(hour);
      line.appendChild(make('span', '', mtHour(hour)));
      nodes.push(line);
    }
    cal.busy.forEach(function (item) {
      var box = make('div', 'busy');
      box.style.left = pct(item.start);
      box.style.width = ((item.end - item.start) / span * 100).toFixed(3) + '%';
      nodes.push(box);
    });
    var slot = make('div', 'new');
    slot.style.left = pct(cal.start);
    slot.style.width = Math.max(1.5, (cal.end - cal.start) / span * 100).toFixed(3) + '%';
    nodes.push(slot);
    rec.day.replaceChildren.apply(rec.day, nodes);
  }

  function setMail(rec, mail) {                // the letter, typed in line by line (new or changed lines only)
    var sig = JSON.stringify([mail.subject, mail.body]);
    if (sig === rec.mailSig) {
      return;
    }
    var first = rec.mailSig === '';
    rec.mailSig = sig;
    var rows = ['Subject: ' + mail.subject].concat(mail.body.split(' ↵ ').filter(function (part) { return part !== ''; }));
    var nodes = rows.map(function (text, index) {
      var row = make('span', 'ml', text);
      if (K > 0 && first) {
        row.classList.add('typed');
        row.style.setProperty('--li', String(index));
      }
      return row;
    });
    rec.mail.replaceChildren.apply(rec.mail, nodes);
  }

  function fillMtCard(ms, rec, c) {
    var kept = c.status === 'kept', undone = c.status === 'undone', failed = c.status === 'failed';
    var kind = MT_WORDS.kinds[c.kind];
    rec.el.classList.toggle('kept', kept);
    rec.el.classList.toggle('undone', undone);
    rec.el.classList.toggle('failed', failed);
    rec.el.classList.toggle('waiting', c.status === 'waiting' || failed);
    setText(rec.head, (kept ? (c.kind === 'email' ? MT_WORDS.sent : MT_WORDS.kept) : (undone ? MT_WORDS.undone : MT_WORDS.needs))
      + kind);
    setText(rec.at, c.kind === 'email' && c.at === 0 ? MT_WORDS.fromSummary : MT_WORDS.at + clockWords(c.at));
    setText(rec.heading, c.kind === 'calendar' && c.cal && c.cal.day ? c.title + ' · ' + c.cal.day : c.title);
    setText(rec.miniTitle, c.title);
    var small = '';
    if (undone) {
      small = MT_WORDS.undone2;
    } else if (c.kind === 'todo') {
      small = MT_WORDS.mini.todo + (c.detail ? MT_WORDS.due2 + c.detail : '');
    } else if (c.kind === 'calendar' && c.cal) {
      small = MT_WORDS.mini.calendar + (c.cal.day ? ' · ' + c.cal.day : '') + ' · ' + mtTime(c.cal.start);
    } else if (c.mail) {
      small = MT_WORDS.mini.email + (c.mail.to || c.mail.name);
    }
    setText(rec.miniSmall, small);
    rec.undo.hidden = !(kept && c.undo);
    var noteWords = c.note;
    setText(rec.note, noteWords);
    rec.note.hidden = noteWords === '';
    if (c.kind === 'todo') {
      setText(rec.due, c.detail);
      setText(rec.quote, c.quote ? '“' + c.quote + '”' : '');
      rec.dueLabel.hidden = rec.due.hidden = c.detail === '';
      rec.quoteLabel.hidden = rec.quote.hidden = c.quote === '';
      setText(rec.keep, MT_WORDS.keep.todo);
    } else if (c.kind === 'calendar') {
      rec.cal = c.cal;
      setDay(rec, c.cal);
      var when = mtRange(c.cal.start, c.cal.end);
      setText(rec.free, when + ' · ' + (c.cal.clash ? MT_WORDS.clash + c.cal.clash : MT_WORDS.free));
      rec.free.classList.toggle('clash', c.cal.clash !== '');
      rec.chk.hidden = c.cal.guest === '';
      setText(rec.chkName, MT_WORDS.invite + c.cal.guest + MT_WORDS.inviteToo);
      setInvite(rec, false);
      setText(rec.keep, MT_WORDS.keep.calendar);
    } else if (c.mail) {
      setText(rec.toName, c.mail.to);
      rec.toTag.hidden = c.mail.tag === '';
      rec.toTag.className = 'mt-tag' + (c.mail.tag === 'emailed_before' ? ' ok' : ' am');
      setText(rec.toTag, c.mail.tag === 'emailed_before' ? MT_WORDS.before : MT_WORDS.newOne);
      setMail(rec, c.mail);
      setText(rec.keep, c.mail.name ? MT_WORDS.send + c.mail.name : MT_WORDS.keep.email);
    }
  }

  function setCards(ms, data) {
    var p = ms.p, live = data.phase === 'live', shown = data.cards.filter(function (card) { return card.status !== 'not this'; });
    var seen = {}, nodes = [], waiting = 0, born = 0, keptNow = [];
    shown.forEach(function (c) {
      seen[c.id] = true;
      var rec = ms.cardRecs.get(c.id);
      var isNew = !rec;
      if (!rec) {
        rec = makeCard(ms, c);
        ms.cardRecs.set(c.id, rec);
      }
      var open = c.status === 'waiting' || c.status === 'failed';
      waiting += open ? 1 : 0;
      fillMtCard(ms, rec, c);
      if (isNew && open && ms.cardsSeen) {     // a card that has just come: its buttons are off, it glitches in
        born += 1;
        if (K > 0) {
          rec.el.classList.add('boot');
          mtAfter(ms, 650 * K, function () { rec.el.classList.remove('boot'); });
        }
      } else if (isNew && open) {
        born += 1;                             // (the first frame's cards: the same guard, no glitch)
      }
      if (rec.status !== '' && rec.status !== c.status) {
        delete ms.held[c.id];                  // the app answered: the card's buttons are free again
        if (c.status === 'kept') {
          keptNow.push(rec);
        }
      }
      rec.status = c.status;
      nodes.push(rec.el);
    });
    ms.cardRecs.forEach(function (rec, key) {
      if (seen[key]) {
        return;
      }
      ms.cardRecs.delete(key);
      if (K > 0 && rec.el.isConnected) {       // gone: it fades, then leaves
        rec.el.classList.add('leaving');
        mtAfter(ms, 320 * K, function () { rec.el.remove(); });
        nodes.push(rec.el);
      }
    });
    placeIn(p.cards, nodes);
    if (born > 0) {                            // every card button is off for a moment, the old cards' too (the list moved)
      ms.guardUntil = performance.now() + MT_GUARD_MS;
      clearTimeout(ms.guardTimer);
      ms.guardTimer = setTimeout(function () { if (meetScreen === ms) { syncMeetButtons(ms); } }, MT_GUARD_MS + 20);
      if (live && ms.cardsSeen) {
        mtShock(ms, 'am', 2);
      }
      var newest = nodes[nodes.length - 1];
      if (newest && newest.scrollIntoView && ms.cardsSeen) {
        newest.scrollIntoView({block: 'nearest'});      // (the list shows it; nothing takes the focus)
      }
    }
    keptNow.forEach(function (rec) {
      if (live) {
        mtShock(ms, 'ok', 1);
        mtStamp(ms, rec);
        if (rec.kind === 'todo') {
          mtFly(ms, rec.el, p.group.todos.row.hidden ? p.notes : p.group.todos.ul, true);
        }
      }
    });
    ms.cardsSeen = true;
    ms.waiting = waiting;
    ms.visible = shown.length;
    var show = data.phase !== 'idle' && (live || shown.length > 0);
    p.col.hidden = !show;
    setText(p.colTitle, live ? MT_WORDS.agreed : MT_WORDS.fromCall);
    setText(p.colCount, waiting + MT_WORDS.waiting);
    p.colCount.classList.toggle('am', waiting > 0);
    p.idle.hidden = !(live && shown.length === 0);
    setText(p.found, MT_WORDS.found + shown.length);
    p.found.hidden = !(live && shown.length > 0);
    p.found.classList.toggle('am', waiting > 0);
    return shown;
  }

  function mtStamp(ms, rec) {                  // "Added" stamped on a card the owner kept
    if (K === 0) {
      return;
    }
    rec.stamp.classList.remove('on');
    void rec.stamp.offsetWidth;
    rec.stamp.classList.add('on');
    mtAfter(ms, 1100 * K, function () { rec.stamp.classList.remove('on'); });
  }

  function mtShock(ms, kind, times) {          // a ring leaves the orb (not while motion is off)
    if (K === 0 || document.hidden || !ms.geom) {
      return;
    }
    for (var index = 0; index < times; index += 1) {
      mtAfter(ms, index * 220 * K, function () {
        if (ms.shocks >= MT_SHOCKS || K === 0 || !ms.geom) {
          return;
        }
        ms.shocks += 1;
        var ring = make('div', 'mt-shock' + (kind ? ' ' + kind : ''));
        var size = 200 * ms.geom.u;
        ring.style.width = ring.style.height = size + 'px';
        ring.style.left = (ms.geom.ox - size / 2) + 'px';
        ring.style.top = (ms.geom.oy - size / 2) + 'px';
        ms.p.fx.appendChild(ring);
        setTimeout(function () {
          ms.shocks -= 1;
          ring.remove();
        }, MT_SHOCK_MS * K + 100);
      });
    }
  }

  function mtFly(ms, from, to, ok) {           // a glowing box flies from one place to another and fades
    if (K === 0 || document.hidden || !from || !to || ms.ghosts >= 3 || !ms.el.animate) {
      return;
    }
    var a = from.nodeType ? mtRect(ms, from) : from, b = mtRect(ms, to);
    if (a.w < 2 || b.w < 2) {
      return;
    }
    ms.ghosts += 1;
    var ghost = make('div', 'mt-ghost' + (ok ? ' ok' : ''));
    ghost.setAttribute('aria-hidden', 'true');
    Object.assign(ghost.style, {left: a.x + 'px', top: a.y + 'px', width: a.w + 'px', height: a.h + 'px'});
    ms.el.appendChild(ghost);
    var move = ghost.animate([
      {transform: 'none', opacity: 0.9},
      {transform: 'translate(' + (b.x - a.x) + 'px,' + (b.y - a.y) + 'px) scale(' + (b.w / a.w) + ',' + (b.h / a.h) + ')',
       opacity: 0.15}], {duration: MT_FLY_MS * K, easing: easeOut, fill: 'forwards'});
    after(move, function () {
      ms.ghosts -= 1;
      ghost.remove();
    });
  }

  // ---- the summary, the list of meetings ---------------------------------------------------------------------------------

  function paintStopwatch(ms) {                // the stopwatch: counting while the summary is written, still when it is done
    var data = ms.data;
    if (!data || !data.summary) {
      return;
    }
    var value = ms.swBase + (data.phase === 'done' || K === 0 ? 0 : performance.now() - ms.swAt);
    setText(ms.p.swNum, (value / 1000).toFixed(1));
  }

  function sumItems(ms, name, items, done, make1) {     // a part of the summary once it is whole: its items come up one by one
    var blk = ms.p.blk[name], sig = JSON.stringify(items);
    blk.el.hidden = done && items.length === 0;
    if (!done || sig === ms.sumSig[name]) {
      return;
    }
    var first = ms.sumSig[name] === undefined;
    ms.sumSig[name] = sig;
    var nodes = items.map(function (item) {
      var node = make1(item);
      node.classList.add('si');
      return node;
    });
    placeIn(blk.list, nodes);
    nodes.forEach(function (node) {
      if (K === 0 || !first) {
        node.classList.add('on');
        return;
      }
      var at = Math.max(ms.revealAt, performance.now()) + MT_ITEM_MS * K;
      ms.revealAt = at;
      mtAfter(ms, at - performance.now(), function () { node.classList.add('on'); });
    });
  }

  function setSummary(ms, data) {
    var p = ms.p, sum = data.summary;
    if (!sum) {
      return;
    }
    setText(p.sumHead, MT_WORDS.sum + Math.max(1, Math.round(data.seconds / 60)) + MT_WORDS.min);
    setText(p.sumTitle, data.title || MT_WORDS.untitled);
    var parts = sum.overview.split(' ').filter(function (part) { return part !== ''; });
    var old = ms.ovWords;
    var same = old.length <= parts.length && old.every(function (node, index) { return node.textContent === parts[index]; });
    if (!same) {
      p.ov.textContent = '';
      old = ms.ovWords = [];
    }
    var fresh = 0;
    for (var index = old.length; index < parts.length; index += 1) {   // the overview streams in word by word
      var node = make('span', 'w', parts[index]);
      if (K > 0 && ms.sumSeen) {
        node.style.setProperty('--wi', String(fresh));
        node.classList.add('in');
      }
      fresh += 1;
      if (index > 0) {
        p.ov.appendChild(document.createTextNode(' '));
      }
      p.ov.appendChild(node);
      old.push(node);
    }
    ms.sumSeen = true;
    sumItems(ms, 'decided', sum.decided, sum.decided_done, function (text) { return make('li', '', text); });
    sumItems(ms, 'actions', sum.actions, sum.actions_done, function (item) {
      var row = make('div', 'mt-ai'), what = make('span', '');
      what.append(make('b', '', item.text), make('small', '', item.meta));
      row.appendChild(what);
      if (item.tag) {
        row.appendChild(make('span', 'mt-chipt' + (item.tag === 'waiting' ? ' am' : ''), MT_WORDS.tags[item.tag]));
      }
      return row;
    });
    sumItems(ms, 'open', sum.open, sum.open_done, function (text) { return make('li', 'q', text); });
    var done = data.phase === 'done';
    ms.swBase = done && sum.full_ms > 0 ? sum.full_ms : sum.since_ms;
    ms.swAt = performance.now();
    p.sw.classList.toggle('done', done);
    setText(p.swState, done ? MT_WORDS.done : MT_WORDS.writing);
    paintStopwatch(ms);
  }

  function setList(ms, data) {
    var p = ms.p, rows = data.recent, seen = {}, nodes = [], news = false;
    rows.forEach(function (row) {
      seen[row.id] = true;
      var rec = ms.rowRecs.get(row.id);
      if (!rec) {
        var el = make('div', 'mt-row'), when = make('span', 'd'), day = make('span', ''), time = make('span', '');
        when.append(day, time);
        var mid = make('span', ''), title = make('b', ''), tags = make('span', 'mt-rtags');
        mid.append(title, tags);
        var id = row.id;
        var open = mtButton('open:' + id, MT_WORDS.openRow, '', function (event) { meetPress('open:' + id, '', event); });
        el.append(when, mid, open);
        rec = {el: el, day: day, time: time, title: title, tags: tags, open: open, fresh: false};
        ms.rowRecs.set(row.id, rec);
        if (row.new && K > 0 && ms.listSeen) {
          el.classList.add('slide');
        }
      }
      setText(rec.day, row.day);
      setText(rec.time, row.time);
      setText(rec.title, row.title);
      rec.open.setAttribute('aria-label', MT_WORDS.openRow + ' ' + row.title);
      var sig = JSON.stringify(row.tags.concat([row.minutes]));
      if (rec.sig !== sig) {
        rec.sig = sig;
        var chips = [make('span', 'mt-tag', row.minutes + MT_WORDS.mins)];
        row.tags.forEach(function (tag) { chips.push(make('span', 'mt-tag' + (tag.tone ? ' ' + tag.tone : ''), tag.words)); });
        rec.tags.replaceChildren.apply(rec.tags, chips);
      }
      rec.el.classList.toggle('newr', row.new);
      news = news || row.new;
      nodes.push(rec.el);
    });
    ms.rowRecs.forEach(function (rec, key) {
      if (!seen[key]) {
        rec.el.remove();
        ms.rowRecs.delete(key);
      }
    });
    placeIn(p.rows, nodes);
    p.rows.classList.toggle('has-new', news);
    p.none.hidden = rows.length > 0;
    ms.listSeen = true;
    var foot = '';
    if (data.phase === 'saved') {
      foot = MT_WORDS.saved + (data.audio_kept ? MT_WORDS.audio2 : MT_WORDS.noAudio2)
        + (data.kept ? MT_WORDS.keptOn : (data.delete_on ? MT_WORDS.deletes + data.delete_on + MT_WORDS.unless : ''));
    } else if (data.phase === 'idle') {
      foot = MT_WORDS.idleFoot;
    }
    setText(p.listText, foot);
    p.listFoot.hidden = foot === '' && data.acts.length === 0;
  }

  function mtOpen(ms, data) {                  // the panels this phase shows open (booting in once); the rest are shut
    var p = ms.p, phase = data.phase;
    var open = {cap: phase === 'live', notes: phase === 'live', sum: phase === 'ending' || phase === 'done',
                list: phase === 'idle' || phase === 'saved'};
    ms.opened = ms.opened || {};
    Object.keys(open).forEach(function (name) {
      var node = p[name], on = open[name];
      node.classList.toggle('open', on);
      if (on && !ms.opened[name] && K > 0) {
        node.classList.remove('boot');
        void node.offsetWidth;
        node.classList.add('boot');
        setTimeout(function () { node.classList.remove('boot'); }, 1300 * K);
      }
      ms.opened[name] = on;
    });
  }

  function syncTimers(ms) {                    // the clock runs while live; the bars and the stopwatch only with motion on
    var data = ms.data, live = data.phase === 'live';
    if (live && !ms.clockTimer) {
      ms.clockTimer = setInterval(function () { setClock(ms); }, 1000);
    } else if (!live && ms.clockTimer) {
      clearInterval(ms.clockTimer);
      ms.clockTimer = 0;
    }
    var bars = live && K > 0;
    if (bars && !ms.barTimer) {
      ms.barTimer = setInterval(function () {
        if (!document.hidden) {
          ms.tick += 1;
          drawBars(ms);
        }
      }, MT_BAR_MS);
    } else if (!bars && ms.barTimer) {
      clearInterval(ms.barTimer);
      ms.barTimer = 0;
    }
    var watch = data.phase === 'ending' && K > 0;
    if (watch && !ms.swTimer) {
      ms.swTimer = setInterval(function () {
        if (!document.hidden) {
          paintStopwatch(ms);
        }
      }, 100);
    } else if (!watch && ms.swTimer) {
      clearInterval(ms.swTimer);
      ms.swTimer = 0;
    }
  }

  // ---- the orb's ring, the beams, the chips (placed again on each resize) ---------------------------------------------

  function drawBars(ms) {                      // 84 short bars round the orb: the left half the mic, the right half the call
    var g = ms.geom, p = ms.p;
    if (!g || ms.data.phase !== 'live') {
      return;
    }
    var R = 112 * g.u, lively = K > 0;
    p.bars.forEach(function (bar, index) {
      var level = bar.side === 'y' ? ms.levels.mic : ms.levels.call;
      var len = 2 + (lively ? Math.random() * 2 : 0);
      if (level > 0.03) {
        len += lively ? 4 + 22 * level * Math.random() * Math.abs(Math.sin(index * 0.4 + ms.tick * 0.5)) : 3 + 14 * level;
      }
      len *= g.u;
      bar.node.setAttribute('x1', (g.ox + R * bar.c).toFixed(1));
      bar.node.setAttribute('y1', (g.oy + R * bar.s).toFixed(1));
      bar.node.setAttribute('x2', (g.ox + (R + len) * bar.c).toFixed(1));
      bar.node.setAttribute('y2', (g.oy + (R + len) * bar.s).toFixed(1));
    });
    p.lblMic.classList.toggle('on', ms.levels.mic > 0.15);
    p.lblCall.classList.toggle('on', ms.levels.call > 0.15);
  }

  function setBeam(ms, index, d, key) {       // a beam (d: its path, '' none) drawn in once for what it is about (``key``:
    var p = ms.p, path = p.beam[index], pulse = p.pulse[index];       // the card or the notes' update): it follows the
    if (!d) {                                                         // lines as they rise without being drawn again
      path.classList.remove('on', 'go');
      pulse.classList.remove('on');
      ms.beamKey[index] = '';
      return;
    }
    path.setAttribute('d', d);
    path.classList.add('on');
    pulse.style.offsetPath = "path('" + d + "')";
    if (ms.beamKey[index] !== key) {
      ms.beamKey[index] = key;
      path.classList.remove('go');
      void path.getBoundingClientRect();
      path.classList.add('go');
    }
    pulse.classList.toggle('on', K > 0);
  }

  function placeMeeting() {
    var ms = meetScreen;
    if (!ms || !canvas || !ms.data) {
      return;
    }
    var p = ms.p, box = ms.el.getBoundingClientRect(), data = ms.data;
    if (box.width < 2) {
      return;
    }
    var g = mtGeom(), live = data.phase === 'live';
    g.ox = g.cx - box.left;
    g.oy = g.cy - box.top;
    ms.geom = g;
    ms.el.style.setProperty('--mt-l', g.left.toFixed(1) + 'px');
    ms.el.style.setProperty('--mt-r', g.right.toFixed(1) + 'px');
    ms.el.style.setProperty('--mt-nh', g.notes.toFixed(1) + 'px');
    [p.rig, p.beams].forEach(function (svg) {
      svg.setAttribute('width', String(Math.round(box.width)));
      svg.setAttribute('height', String(Math.round(box.height)));
      svg.setAttribute('viewBox', '0 0 ' + Math.round(box.width) + ' ' + Math.round(box.height));
    });
    var R = 112 * g.u;
    p.ring0.setAttribute('cx', g.ox.toFixed(1));
    p.ring0.setAttribute('cy', g.oy.toFixed(1));
    p.ring0.setAttribute('r', (R - 5 * g.u).toFixed(1));
    p.ring1.setAttribute('cx', g.ox.toFixed(1));
    p.ring1.setAttribute('cy', g.oy.toFixed(1));
    p.ring1.setAttribute('r', (R + 38 * g.u).toFixed(1));
    p.lblMic.setAttribute('x', (g.ox - R - 48 * g.u).toFixed(1));
    p.lblMic.setAttribute('y', (g.oy + 4).toFixed(1));
    p.lblMic.setAttribute('text-anchor', 'end');
    p.lblCall.setAttribute('x', (g.ox + R + 48 * g.u).toFixed(1));
    p.lblCall.setAttribute('y', (g.oy + 4).toFixed(1));
    drawBars(ms);
    var chipTop = (g.oy + R + 18 * g.u).toFixed(1) + 'px';
    p.lag.style.top = p.found.style.top = chipTop;
    p.lag.style.left = (g.ox - 8).toFixed(1) + 'px';
    p.found.style.left = (g.ox + 8).toFixed(1) + 'px';
    // the beams: an amber one from the line a card came from, through the orb, to the card; a cyan one to the notes
    var lineRect = function (n) {
      var rec = ms.lineRecs.get(n);
      if (!rec || !rec.el.isConnected) {
        return null;
      }
      var r = mtRect(ms, rec.el), lines = mtRect(ms, p.lines);
      return r.y >= lines.y - 10 && r.y + r.h <= lines.y + lines.h + 10 ? r : null;       // (a line rising in is 8 px low)
    };
    var card = null;
    for (var index = data.cards.length - 1; index >= 0 && !card; index -= 1) {
      if (data.cards[index].status === 'waiting') {
        card = data.cards[index];
      }
    }
    var cardRec = card ? ms.cardRecs.get(card.id) : null;
    var wait = !!cardRec && live && !p.col.hidden && cardRec.el.isConnected;
    var amber = null, cyan = null;
    if (wait) {
      var cb = mtRect(ms, cardRec.el), lr = card.line >= 0 ? lineRect(card.line) : null;
      var x2 = cb.x, y2 = cb.y + Math.min(cb.h / 2, 56), x0 = g.ox + R, dx = x2 - x0;
      amber = [lr ? 'M' + (lr.x + lr.w) + ' ' + (lr.y + lr.h / 2) + ' C' + (lr.x + lr.w + 82) + ' ' + (lr.y + lr.h / 2) + ' '
        + (lr.x + lr.w + 102) + ' ' + g.oy + ' ' + (g.ox - R) + ' ' + g.oy : '',
        'M' + x0 + ' ' + g.oy + ' C' + (x0 + dx * 0.4) + ' ' + g.oy + ' ' + (x2 - dx * 0.4) + ' ' + y2 + ' ' + x2 + ' ' + y2];
    }
    if (live && ms.notesBeam && performance.now() < ms.notesBeam && data.lines.length) {
      var newest = lineRect(data.lines[data.lines.length - 1].n), nr = mtRect(ms, p.notes);
      if (newest) {
        var ny = newest.y + newest.h / 2;
        cyan = ['M' + (newest.x + newest.w) + ' ' + ny + ' C' + (newest.x + newest.w + 62) + ' ' + ny + ' '
          + (newest.x + newest.w + 102) + ' ' + (g.oy + 40 * g.u) + ' ' + (g.ox - R + 10) + ' ' + (g.oy + 40 * g.u),
          'M' + g.ox + ' ' + (g.oy + R) + ' L' + g.ox + ' ' + nr.y];
      }
    }
    var amberKey = card ? card.id + ':' + card.line : '', cyanKey = 'n' + data.notes.version;
    setBeam(ms, 0, amber ? amber[0] : '', amberKey);
    setBeam(ms, 1, amber ? amber[1] : '', amberKey);
    setBeam(ms, 2, cyan ? cyan[0] : '', cyanKey);
    setBeam(ms, 3, cyan ? cyan[1] : '', cyanKey);
  }

  function revealMeeting() {                   // the window changed: the card that asks stays in view in its list
    var ms = meetScreen, last = null;
    if (!ms || !ms.data) {
      return;
    }
    ms.cardRecs.forEach(function (rec) {
      if (rec.status === 'waiting' || rec.status === 'failed') {
        last = rec;
      }
    });
    if (last && last.el.isConnected && last.el.scrollIntoView) {
      last.el.scrollIntoView({block: 'nearest'});       // (nothing takes the focus)
    }
  }

  function orbMeeting(snap) {                  // the orb: up in the middle while the call is live, in its corner after
    var ms = meetScreen;
    if (!ms || !ms.data || !canvas || !ORB) {
      return;
    }
    var places = orbPlaces(), g = mtGeom();
    if (ms.data.phase === 'live') {
      setCodeOrb(0.42 * g.u / places.fit, {x: g.cx - places.rest.x, y: g.cy - places.rest.y}, snap);
    } else {
      setCodeOrb(places.corner.s, {x: places.corner.x, y: places.corner.y}, snap);
    }
  }

  // ---- the frame ---------------------------------------------------------------------------------------------------------

  function fillMeeting(ms, data) {
    var p = ms.p, was = ms.data, phase = data.phase;
    var changed = !!was && was.phase !== phase;
    var flyFrom = null, flyTo = null;
    if (changed && K > 0 && !document.hidden) {          // the panel that goes flies to the one that comes
      var gone = was.phase === 'live' ? p.notes : (was.phase === 'ending' || was.phase === 'done' ? p.sum : null);
      flyFrom = gone ? mtRect(ms, gone) : null;
    }
    ms.data = data;
    ms.base = data.seconds;
    ms.at = performance.now();
    if (changed) {
      ms.held = {};                            // (a press on the old phase's buttons is answered by this one)
    }
    var entering = ms.el.classList.contains('entering');
    ms.el.className = 'cd mt m-' + phase + (phase === 'live' && data.listening !== 'listening' ? ' m-trouble' : '')
      + (entering ? ' entering' : '');
    setStrip(ms, data);
    ms.levels = {mic: data.mic / 100, call: data.call / 100};
    setCards(ms, data);
    setCaptions(ms, data);
    setNotes(ms, data);
    setSummary(ms, data);
    setList(ms, data);
    mtOpen(ms, data);
    var live = phase === 'live';
    p.sayTag.hidden = !live;
    p.lag.hidden = !(live && data.lag_ms > 0);
    setText(p.lag, MT_WORDS.lag + (data.lag_ms / 1000).toFixed(1) + ' s');
    syncMeetButtons(ms);
    orbMeeting(false);
    placeMeeting();
    syncTimers(ms);
    if (flyFrom) {
      flyTo = phase === 'ending' || phase === 'done' ? p.sum : (phase === 'saved' || phase === 'idle' ? p.list : null);
      if (flyTo && flyFrom.w > 2) {
        mtFly(ms, flyFrom, flyTo, true);
      }
    }
    if (changed && (phase === 'ending' || phase === 'saved')) {
      mtShock(ms, 'ok', 1);
    }
    ms.phase = phase;
  }

  function meetingFrame(message) {             // a "meeting" frame: this screen (made at the first one), in place after
    if (!onlyKeys(message, FRAME_FIELDS) || typeof message.id !== 'string' || !ID.test(message.id)
        || !words(message.title, CAPS.title) || !words(message.meta, CAPS.meta)
        || !words(message.status_text, CAPS.status_text) || !words(message.status_meta, CAPS.status_meta)
        || !words(message.waits, CAPS.waits) || STATUSES.indexOf(message.status) < 0
        || typeof message.changed !== 'boolean' || typeof message.pinned !== 'boolean'
        || typeof message.closed !== 'boolean' || message.group !== undefined || message.fact !== undefined
        || (message.retry !== undefined && message.retry !== false) || !checkMeeting(message.body)) {
      return drop('shape');
    }
    if ((meetScreen && meetScreen.id !== message.id) || codeScreen) {
      return drop('shape');                    // one screen at a time: its id stays (and the CODE screen's goes first)
    }
    dropWeek();                                // (the CALENDAR screen gives way to this one)
    var c = makeCanvas();
    var fresh = !meetScreen;
    if (fresh) {
      meetScreen = makeMeeting(message.id);
      c.el.appendChild(meetScreen.el);
      document.documentElement.classList.add('meeting-on');
    }
    fillMeeting(meetScreen, message.body);
    if (fresh) {
      meetScreen.el.classList.add('entering');
      var ms = meetScreen;
      setTimeout(function () { if (meetScreen === ms) { ms.el.classList.remove('entering'); } }, 900 * K + 60);
      placeMeeting();
    }
    return true;
  }

  function removeMeeting() {                   // the app took the screen away: the board and the orb as they were
    var ms = meetScreen;
    if (!ms) {
      return;
    }
    ms.timers.forEach(clearTimeout);
    ms.timers = [];
    clearInterval(ms.clockTimer);
    clearInterval(ms.barTimer);
    clearInterval(ms.swTimer);
    clearTimeout(ms.guardTimer);
    meetScreen = null;
    ms.el.remove();
    document.documentElement.classList.remove('meeting-on');
    setCodeOrb(1);
    schedulePack('full');
  }

  function meetingLook() {                     // the screen as it is now, in numbers and words (the probes' own word on it)
    var ms = meetScreen;
    if (!ms) {
      return null;
    }
    var p = ms.p, data = ms.data;
    var box = function (node) {
      var r = node.getBoundingClientRect();
      return [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)];
    };
    var shown = function (node) {
      return !node.hidden && node.getClientRects().length > 0 && getComputedStyle(node).visibility !== 'hidden';
    };
    var buttons = function (host) {
      return Array.prototype.map.call(host.querySelectorAll('button'), function (node) {
        return {key: node.dataset.key || '', text: node.textContent, disabled: node.disabled, hidden: !shown(node),
                cls: node.className, box: box(node)};
      });
    };
    var places = orbPlaces();
    return {
      phase: data ? data.phase : '', id: ms.id, root: ms.el.className, orb: [Math.round(places.rest.x), Math.round(places.rest.y)],
      orb_place: orbPlace(ORB.form), fit: Math.round(places.fit * 1000) / 1000,
      where: p.where.textContent, clock: p.clock.textContent, booked: p.booked.textContent, tl_hidden: p.tl.hidden,
      ticks: Array.prototype.map.call(p.ticks.children, function (n) { return n.textContent; }),
      marks: Array.prototype.map.call(p.marks.children, function (n) { return [n.className, n.style.left]; }),
      fill: p.fill.style.transform, head: p.head.style.left, strip: box(p.strip),
      cap: {open: p.cap.classList.contains('open'), box: box(p.cap), device: p.device.textContent, foot: p.capText.textContent,
            lines: Array.prototype.map.call(p.lines.children, function (n) {
              return {cls: n.className, who: n.children[0].textContent, text: n.children[1].textContent};
            })},
      notes: {open: p.notes.classList.contains('open'), box: box(p.notes), reach: p.reach.textContent,
              chunks: p.chunk.filter(function (n) { return n.classList.contains('f'); }).length, wait: !p.nwait.hidden,
              groups: Object.keys(p.group).reduce(function (all, name) {
                all[name] = p.group[name].row.hidden ? null : Array.prototype.map.call(p.group[name].ul.children, function (n) {
                  return {text: n.textContent, cls: n.className};
                });
                return all;
              }, {})},
      col: {hidden: p.col.hidden, title: p.colTitle.textContent, count: p.colCount.textContent, idle: shown(p.idle),
            box: box(p.col)},
      cards: Array.prototype.map.call(p.cards.children, function (n) {
        var rec = null;
        ms.cardRecs.forEach(function (r) { if (r.el === n) { rec = r; } });
        return {id: rec ? rec.id : '', cls: n.className, head: n.querySelector('.cd-hd-t').textContent,
                at: n.querySelector('.mt-at').textContent, title: n.querySelector('.mt-ch').textContent, box: box(n),
                mini: n.querySelector('.mt-mt').textContent, buttons: buttons(n), free: rec && rec.free ? rec.free.textContent : '',
                chk: rec && rec.chk ? {on: rec.chk.classList.contains('on'), checked: rec.chk.getAttribute('aria-checked'),
                                       hidden: rec.chk.hidden, text: rec.chkName.textContent} : null,
                mail: rec && rec.mail ? Array.prototype.map.call(rec.mail.children, function (r) { return r.textContent; }) : null,
                to: rec && rec.toName ? rec.toName.textContent + '|' + rec.toTag.textContent + '|' + rec.toTag.hidden : null,
                why: n.querySelector('.mt-why') ? n.querySelector('.mt-why').textContent : '',
                note: rec ? rec.note.textContent : '', stamp: rec ? rec.stamp.className : ''};
      }),
      sum: {open: p.sum.classList.contains('open'), box: box(p.sum), head: p.sumHead.textContent, title: p.sumTitle.textContent,
            ov: p.ov.textContent, sw: p.swNum.textContent, state: p.swState.textContent, done: p.sw.classList.contains('done'),
            decided: Array.prototype.map.call(p.blk.decided.list.children, function (n) { return [n.textContent, n.className]; }),
            open_q: Array.prototype.map.call(p.blk.open.list.children, function (n) { return [n.textContent, n.className]; }),
            actions: Array.prototype.map.call(p.blk.actions.list.children, function (n) { return [n.textContent, n.className]; }),
            blocks: Object.keys(p.blk).map(function (name) { return [name, p.blk[name].el.hidden]; })},
      list: {open: p.list.classList.contains('open'), box: box(p.list), foot: p.listText.textContent, none: !p.none.hidden,
             rows: Array.prototype.map.call(p.rows.children, function (n) {
               return {cls: n.className, d: n.children[0].textContent, text: n.children[1].textContent};
             })},
      buttons: buttons(ms.el), say: shown(p.sayTag), lag: shown(p.lag) ? p.lag.textContent : '', found: shown(p.found) ? p.found.textContent : '',
      beams: p.beam.map(function (n) { return n.classList.contains('on') ? n.getAttribute('class') : ''; }),
      pulses: p.pulse.map(function (n) { return n.className; }), shocks: p.fx.querySelectorAll('.mt-shock').length,
      running: {bars: !!ms.barTimer, stopwatch: !!ms.swTimer, clock: !!ms.clockTimer, raf: ms.raf, timers: ms.timers.length},
      guarded: mtGuarded(ms), bar_lengths: p.bars.slice(0, 40).map(function (b) {
        return Math.round(Math.hypot(+b.node.getAttribute('x2') - +b.node.getAttribute('x1'),
                                     +b.node.getAttribute('y2') - +b.node.getAttribute('y1')));
      })
    };
  }

  function apply(text) {
    try {
      if (typeof text !== 'string' || text.length > MESSAGE_CAP + PICTURE_CAP) {
        return drop('size');
      }
      var message = JSON.parse(text);
      if (!message || typeof message !== 'object' || Array.isArray(message) || typeof message.type !== 'string') {
        return drop('shape');
      }
      var handle = HANDLERS[message.type];
      if (!handle) {
        return drop('type');
      }
      var picture = (message.type === 'picture' || message.type === 'backdrop') && typeof message.src === 'string'
        ? message.src.length : 0;
      if (text.length - picture > (message.type === 'frame' && message.kind === 'todos' ? TODOS_MESSAGE_CAP : MESSAGE_CAP)) {
        return drop('size');
      }
      return handle(message) !== false;
    } catch (error) {
      return drop('error');
    }
  }

  // ---- start ----------------------------------------------------------------------------------------------------------

  function fontsLoaded(done) {                 // the frames' text is measured in the right faces from the first one
    var finished = false;
    function finish() {
      if (!finished) {
        finished = true;
        done();
      }
    }
    setTimeout(finish, FONT_WAIT_MS);
    try {
      var display = token('--font-display'), body = token('--font-body'), mono = token('--font-mono');
      Promise.all(['500 15px ' + display, '600 15px ' + display, '400 13px ' + body, '500 10px ' + mono]
        .map(function (spec) { return document.fonts.load(spec); })).then(finish, finish);
    } catch (ignored) {
      finish();
    }
  }

  // ---- the CALENDAR screen (the "Next up" plan, part 5; the owner-approved week mock) -----------------------------------------
  // One frame kind, "week", is a whole screen like "code" and "meeting": a layer of its own over the canvas, the board's frames out
  // of sight meanwhile (week-on). The week from today: seven day columns on 7 AM to 11 PM rows, the owner's events solid (a click
  // opens one in Google Calendar through its Go token), all-day titles in a band, what is due as small amber chips at the top of
  // their day (each with its Go), the blocks he already asked for (dashed while they wait on his OK) and Jarvis's suggested blocks
  // dashed with a Keep each - and Keep all suggested at the top. Overlapping events share lanes (the app says how many, so no two
  // collide), one name per block, clipped by the block. The page says every label itself and sets every word with textContent; the
  // page never sends a time, a title or a link: Keep names refs ("week"), Go names a token ("go_item"). Only a real click or key:
  // a script's click is dropped. The screen's way back is its Close and the CALENDAR button again ("week" close). Motion is the
  // house's: every duration x --k, nothing endless; motion off: everything at rest, nothing hidden.
  var WEEK = {days: 7, ticks: 17, events: 14, blocks: 6, chips: 3, allday: 3, lanes: 3, more: 99, keep: 5, name: 8, note: 160,
              hour: 60};
  var WEEK_KEYS = ['first', 'last', 'now_min', 'ticks', 'note', 'days'];
  var WEEK_DAY_KEYS = ['date', 'name', 'num', 'today', 'allday', 'more', 'chips', 'chips_more', 'events', 'blocks'];
  var WEEK_EVENT_KEYS = ['start', 'end', 'title', 'time', 'lane', 'lanes', 'state', 'go'];
  var WEEK_BLOCK_KEYS = ['ref', 'at', 'start', 'end', 'title', 'time', 'lane', 'lanes', 'state'];
  var WEEK_WORDS = {
    screen: 'Calendar: the week from today', grid: 'The week, hour by hour', event: 'Event', suggests: 'Jarvis suggests', due: 'Due',
    allDay: 'All day', keep: 'Keep', keepAll: 'Keep all suggested', close: 'Close', now: 'Now', more: ' more',
    suggested: 'suggested', onCalendar: 'on your calendar', waitsOk: 'waits for your OK', opens: 'opens in Google Calendar',
    dueGo: 'due, opens where it is done', dueOnly: 'due', hours: 'Hours', moreEvents: ' more events not shown',
    moreDue: ' more due'
  };
  var weekScreen = null;                       // {id, el, p: its parts, data, sig, ...}; null: no CALENDAR screen

  function weekEventOk(event, first, last) {
    return onlyKeys(event, WEEK_EVENT_KEYS) && WEEK_EVENT_KEYS.every(function (key) { return key === 'go' || key in event; })
      && whole(event.start, first, last) && whole(event.end, event.start + 1, last) && words(event.title, CAPS.title)
      && words(event.time, CAPS.meta) && whole(event.lanes, 1, WEEK.lanes) && whole(event.lane, 0, event.lanes - 1)
      && STRIP.eventStates.indexOf(event.state) >= 0
      && (event.go === undefined || (typeof event.go === 'string' && GO_TOKEN.test(event.go)));
  }

  function weekBlockOk(block, first, last, date) {
    return exactKeys(block, WEEK_BLOCK_KEYS) && todoKey(block.ref) && typeof block.at === 'string' && MOMENT.test(block.at)
      && block.at.slice(0, 10) === date && whole(block.start, first, last) && whole(block.end, block.start + 1, last)
      && words(block.title, CAPS.title) && words(block.time, CAPS.meta) && whole(block.lanes, 1, WEEK.lanes)
      && whole(block.lane, 0, block.lanes - 1) && STRIP.blockStates.indexOf(block.state) >= 0
      && (block.state !== 'suggest' || (block.lane === 0 && block.lanes === 1))
      && Number(block.at.slice(11, 13)) * 60 + Number(block.at.slice(14)) === block.start;
  }

  function checkWeek(d) {                      // exactly what board.protocol._week_body lets through, and the page draws
    if (!exactKeys(d, WEEK_KEYS) || !whole(d.first, 0, DAY_MINUTES) || !whole(d.last, d.first + 1, DAY_MINUTES)
        || !whole(d.now_min, -1, DAY_MINUTES) || (d.now_min !== -1 && (d.now_min < d.first || d.now_min > d.last))
        || !list(d.ticks, WEEK.ticks) || !words(d.note, CAPS.status_text) || !list(d.days, WEEK.days)
        || d.days.length !== WEEK.days) {
      return false;
    }
    var first = d.first, last = d.last, refs = [], suggested = 0;
    if (!d.ticks.every(function (tick) {
      return exactKeys(tick, ['at', 'text']) && whole(tick.at, first, last) && words(tick.text, CAPS.tick);
    })) {
      return false;
    }
    var fine = d.days.every(function (day, index) {
      if (!exactKeys(day, WEEK_DAY_KEYS) || typeof day.date !== 'string' || !PICK_DAY.test(day.date)
          || !words(day.name, WEEK.name) || !whole(day.num, 1, 31) || typeof day.today !== 'boolean'
          || (day.today && index > 0) || !list(day.allday, WEEK.allday) || !whole(day.more, 0, WEEK.more)
          || !list(day.chips, WEEK.chips) || !whole(day.chips_more, 0, WEEK.more) || !list(day.events, WEEK.events)
          || !list(day.blocks, WEEK.blocks)) {
        return false;
      }
      day.blocks.forEach(function (block) {
        refs.push(block.ref);
        suggested += block.state === 'suggest' ? 1 : 0;
      });
      return day.allday.every(function (title) { return words(title, CAPS.title); })
        && day.chips.every(function (chip) {
          return onlyKeys(chip, ['title', 'go']) && 'title' in chip && words(chip.title, CAPS.title)
            && (chip.go === undefined || (typeof chip.go === 'string' && GO_TOKEN.test(chip.go)));
        })
        && day.events.every(function (event) { return weekEventOk(event, first, last); })
        && day.blocks.every(function (block) { return weekBlockOk(block, first, last, day.date); });
    });
    return fine && new Set(refs).size === refs.length && suggested <= WEEK.keep && (d.now_min === -1 || d.days[0].today);
  }

  KINDS.week = function (body, frame) {        // (the screen is drawn by weekFrame, a layer of its own: a "week" frame is never a
    if (!checkWeek(frame.body)) {              // card on the board - this only keeps the board's kinds list whole)
      throw new TypeError('week');
    }
  };

  function weekGeom(d) {                       // a minute's place in the rows, in fractions of them
    var span = d.last - d.first;
    return function (minute) { return Math.max(0, Math.min(1, (minute - d.first) / span)); };
  }

  function weekPress(event) {                  // only a real click or key: a script's click is dropped
    return !!event && event.isTrusted !== false;
  }

  function weekKeep(ws, refs, nodes) {         // Keep: the app is asked once; the buttons stay (and keep the keyboard) but do nothing meanwhile
    if (!refs.length || nodes.some(function (node) { return node.getAttribute('aria-disabled') === 'true'; })) {
      return;
    }
    nodes.forEach(function (node) { node.setAttribute('aria-disabled', 'true'); });
    post('week', {id: ws.id, key: 'keep', refs: refs});
    setTimeout(function () {
      nodes.forEach(function (node) { node.removeAttribute('aria-disabled'); });
    }, KEEP_HOLD_MS);
  }

  function weekBlock(ws, item, d, at, kind, day) {   // an event or a block on its day's column: its name (clipped) and, tall enough, its time
    var press = kind === 'suggest' || (kind === 'event' && item.go);
    var node = make(press ? 'button' : 'div', 'wk-b ' + (kind === 'event' ? 'ev' + (item.state ? ' ' + item.state : '') : kind)
                    + (kind === 'event' && item.go ? ' opens' : ''));
    if (press) {
      node.type = 'button';
    }
    node.style.setProperty('--top', (at(item.start) * 100).toFixed(3) + '%');
    node.style.setProperty('--hgt', ((at(item.end) - at(item.start)) * 100).toFixed(3) + '%');
    node.style.setProperty('--lane', String(item.lane));
    node.style.setProperty('--lanes', String(item.lanes));
    if (item.end - item.start >= WEEK.hour) {
      node.classList.add('tall');
    }
    var word = kind === 'suggest' ? WEEK_WORDS.suggested : kind === 'waits' ? WEEK_WORDS.waitsOk
      : kind === 'kept' ? WEEK_WORDS.onCalendar : kind === 'event' && item.go ? WEEK_WORDS.opens : '';
    var tip = make('span', 'wk-tip', item.title + ' · ' + item.time);   // the whole name and the time, on hover or focus
    tip.setAttribute('aria-hidden', 'true');
    node.append(make('span', 'wk-bt', item.title), make('span', 'wk-bm', item.time),
                make('span', 'cal-sr', ', ' + day.name + ' ' + day.num + ', ' + item.time + (word ? ', ' + word : '')), tip);
    if (kind === 'suggest') {
      node.appendChild(make('i', 'wk-keep-tag', WEEK_WORDS.keep));
      node.dataset.fk = 'sg:' + item.ref;
      node.setAttribute('aria-label', WEEK_WORDS.keep + ': ' + item.title + ', ' + day.name + ' ' + day.num + ', ' + item.time);
      node.addEventListener('click', function (event) {
        event.stopPropagation();
        if (weekPress(event)) {
          weekKeep(ws, [item.ref], [node, ws.p.keepAll]);
        }
      });
    } else if (kind === 'event' && item.go) {
      node.dataset.fk = 'ev:' + day.date + ':' + item.start + ':' + item.lane;
      node.addEventListener('click', function (event) {
        event.stopPropagation();
        if (weekPress(event)) {
          post('go_item', {id: ws.id, token: item.go});
        }
      });
    }
    return node;
  }

  function weekChip(ws, chip, day, index) {    // what is due: a small amber chip, its title clipped, with its Go
    var press = !!chip.go;
    var node = make(press ? 'button' : 'span', 'wk-chip' + (press ? ' opens' : ''));
    if (press) {
      node.type = 'button';
      node.dataset.fk = 'chip:' + day.date + ':' + index;
    }
    var tip = make('span', 'wk-tip', chip.title);
    tip.setAttribute('aria-hidden', 'true');
    node.append(make('span', 'wk-ct', chip.title), make('span', 'cal-sr', ', ' + day.name + ' ' + day.num + ', '
                + (press ? WEEK_WORDS.dueGo : WEEK_WORDS.dueOnly)), tip);
    if (press) {
      var arrow = make('i', 'wk-go', '↗');
      arrow.setAttribute('aria-hidden', 'true');
      node.appendChild(arrow);
      node.addEventListener('click', function (event) {
        event.stopPropagation();
        if (weekPress(event)) {
          post('go_item', {id: ws.id, token: chip.go});
        }
      });
    }
    return node;
  }

  function makeWeek(id) {
    var el = make('div', 'cd wk');
    el.id = 'week';
    el.setAttribute('role', 'region');
    el.setAttribute('aria-label', WEEK_WORDS.screen);
    var p = {};
    p.panel = make('section', 'cd-fr open wk-panel');
    var scan = make('div', 'cd-scan');
    scan.setAttribute('aria-hidden', 'true');
    p.head = make('div', 'wk-head');
    p.heading = make('h2', 'wk-title');
    p.legend = make('p', 'c-mono wk-legend');
    [['ev', WEEK_WORDS.event], ['sg', WEEK_WORDS.suggests], ['du', WEEK_WORDS.due]].forEach(function (item) {
      var key = make('span', 'wk-lg');
      var swatch = make('i', 'wk-sw ' + item[0]);
      swatch.setAttribute('aria-hidden', 'true');
      key.append(swatch, document.createTextNode(item[1]));
      p.legend.appendChild(key);
    });
    p.note = make('p', 'wk-note');
    p.note.setAttribute('aria-live', 'polite');
    p.keepAll = make('button', 'cd-btn wk-keepall');
    p.keepAll.type = 'button';
    p.keepAll.dataset.fk = 'keepall';
    p.close = make('button', 'cd-btn close wk-close', WEEK_WORDS.close);
    p.close.type = 'button';
    p.close.dataset.fk = 'close';
    var actions = make('div', 'wk-actions');
    actions.append(p.keepAll, p.close);
    p.head.append(p.heading, p.legend, p.note, actions);
    p.scroll = make('div', 'wk-scroll');
    p.scroll.tabIndex = 0;
    p.scroll.setAttribute('role', 'group');
    p.scroll.setAttribute('aria-label', WEEK_WORDS.grid);
    p.panel.append(scan, p.head, p.scroll);
    el.appendChild(p.panel);
    var ws = {id: id, el: el, p: p, data: null, sig: '', open: false};
    p.keepAll.addEventListener('click', function (event) {
      event.stopPropagation();
      var refs = ws.data ? weekSuggested(ws.data) : [];
      if (weekPress(event) && refs.length) {
        weekKeep(ws, refs, [p.keepAll].concat(Array.prototype.slice.call(p.scroll.querySelectorAll('.wk-b.suggest'))));
      }
    });
    p.close.addEventListener('click', function (event) {
      event.stopPropagation();
      if (weekPress(event)) {
        post('week', {id: ws.id, key: 'close'});
      }
    });
    return ws;
  }

  function weekSuggested(d) {                  // the refs of the blocks the screen suggests, in the week's order
    var refs = [];
    d.days.forEach(function (day) {
      day.blocks.forEach(function (block) {
        if (block.state === 'suggest') {
          refs.push(block.ref);
        }
      });
    });
    return refs;
  }

  function fillWeek(ws, message) {
    var d = message.body, p = ws.p, at = weekGeom(d);
    var scrollTop = p.scroll.scrollTop, focusKey = document.activeElement && document.activeElement.dataset
      ? document.activeElement.dataset.fk : '';
    ws.data = d;
    p.heading.textContent = message.title;
    p.note.textContent = d.note;
    p.note.hidden = !d.note;
    var refs = weekSuggested(d);
    p.keepAll.textContent = WEEK_WORDS.keepAll + (refs.length > 1 ? ' · ' + refs.length : '');
    p.keepAll.setAttribute('aria-label', WEEK_WORDS.keepAll + (refs.length ? ', ' + refs.length : ''));
    p.keepAll.hidden = !refs.length;
    p.scroll.textContent = '';
    var top = make('div', 'wk-top');
    var corner = make('div', 'wk-corner');
    top.appendChild(corner);
    d.days.forEach(function (day) {
      var head = make('div', 'wk-dh' + (day.today ? ' today' : ''));
      head.append(make('span', 'c-mono wk-dn', day.name), make('span', 'wk-dd', String(day.num)));
      if (day.more) {
        var more = make('span', 'c-mono wk-more', '+' + day.more);
        more.appendChild(make('span', 'cal-sr', WEEK_WORDS.moreEvents));
        head.appendChild(more);
      }
      top.appendChild(head);
    });
    top.appendChild(make('div', 'c-mono wk-bl', WEEK_WORDS.due));
    d.days.forEach(function (day) {
      var band = make('div', 'wk-band');
      day.allday.forEach(function (title) {
        var line = make('span', 'wk-ad');
        line.append(make('i', 'c-mono wk-adw', WEEK_WORDS.allDay), make('span', 'wk-adt', title));
        band.appendChild(line);
      });
      day.chips.forEach(function (chip, index) { band.appendChild(weekChip(ws, chip, day, index)); });
      if (day.chips_more) {
        band.appendChild(make('span', 'c-mono wk-chips-more', '+' + day.chips_more + WEEK_WORDS.moreDue));
      }
      top.appendChild(band);
    });
    var body = make('div', 'wk-body');
    var axis = make('div', 'wk-axis');
    axis.setAttribute('aria-hidden', 'true');
    d.ticks.forEach(function (tick) {
      var label = make('span', 'c-mono', tick.text);
      label.style.setProperty('--top', (at(tick.at) * 100).toFixed(3) + '%');
      axis.appendChild(label);
    });
    body.appendChild(axis);
    d.days.forEach(function (day) {
      var col = make('div', 'wk-col' + (day.today ? ' today' : ''));
      day.events.forEach(function (event) { col.appendChild(weekBlock(ws, event, d, at, 'event', day)); });
      day.blocks.forEach(function (block) { col.appendChild(weekBlock(ws, block, d, at, block.state, day)); });
      if (day.today && d.now_min >= 0) {
        var line = make('i', 'wk-now');
        line.setAttribute('aria-hidden', 'true');
        line.style.setProperty('--top', (at(d.now_min) * 100).toFixed(3) + '%');
        col.appendChild(line);
      }
      body.appendChild(col);
    });
    p.scroll.append(top, body);
    if (!ws.open) {                            // the first time: the hours that matter - from an hour or two before now
      ws.open = true;
      var fraction = d.now_min >= 0 ? Math.max(0, at(d.now_min) - 0.12) : 0;
      scrollTop = Math.round(body.getBoundingClientRect().height * fraction);
    }
    p.scroll.scrollTop = scrollTop;
    if (focusKey) {                            // the keyboard stays where it was (the screen is drawn again after a Keep or a read)
      var back = Array.prototype.filter.call(ws.el.querySelectorAll('[data-fk]'), function (node) {
        return node.dataset.fk === focusKey;
      })[0] || p.close;
      back.focus({preventScroll: true});
    }
  }

  function orbWeek(snap) {                     // the orb in its corner while the screen shows
    if (!weekScreen || !canvas || !ORB) {
      return;
    }
    var places = orbPlaces();
    setCodeOrb(places.corner.s, {x: places.corner.x, y: places.corner.y}, snap);
  }

  function weekButton(on) {                    // the CALENDAR button of the top row lights while the screen is up
    var c = canvas;
    if (!c || !c.buttons || !c.buttons.calendar) {
      return;
    }
    c.buttons.calendar.classList.toggle('on', on);
    c.buttons.calendar.setAttribute('aria-pressed', on ? 'true' : 'false');
    fitTopRow();
  }

  function weekFrame(message) {                // a "week" frame: this screen (made at the first one), in place after
    if (!onlyKeys(message, FRAME_FIELDS) || typeof message.id !== 'string' || !ID.test(message.id)
        || !words(message.title, CAPS.title) || !words(message.meta, CAPS.meta)
        || !words(message.status_text, CAPS.status_text) || !words(message.status_meta, CAPS.status_meta)
        || !words(message.waits, CAPS.waits) || STATUSES.indexOf(message.status) < 0
        || typeof message.changed !== 'boolean' || typeof message.pinned !== 'boolean'
        || typeof message.closed !== 'boolean' || message.group !== undefined || message.fact !== undefined
        || (message.retry !== undefined && message.retry !== false) || !checkWeek(message.body)) {
      return drop('shape');
    }
    if ((weekScreen && weekScreen.id !== message.id) || codeScreen || meetScreen) {
      post('week', {id: message.id, key: 'close'});      // one screen at a time: the CODE and MEETING screens come first
      return drop('shape');
    }
    var c = makeCanvas();
    var sig = JSON.stringify(message);
    if (weekScreen && weekScreen.sig === sig) {
      return true;                             // nothing changed: the screen is not drawn again
    }
    var fresh = !weekScreen;
    if (fresh) {
      weekScreen = makeWeek(message.id);
      c.el.appendChild(weekScreen.el);
      document.documentElement.classList.add('week-on');
    }
    weekScreen.sig = sig;
    fillWeek(weekScreen, message);
    if (fresh) {
      weekScreen.el.classList.add('entering');
      var ws = weekScreen;
      setTimeout(function () { if (weekScreen === ws) { ws.el.classList.remove('entering'); } }, 600 * K + 60);
      weekButton(true);
    }
    orbWeek(fresh);
    return true;
  }

  function dropWeek() {                        // another screen takes the page: the CALENDAR screen goes and the app is told
    if (weekScreen) {
      var gone = weekScreen.id;
      removeWeek();
      post('week', {id: gone, key: 'close'});
    }
  }

  function removeWeek() {                      // the app took the screen away: the board and the orb as they were
    var ws = weekScreen;
    if (!ws) {
      return;
    }
    weekScreen = null;
    ws.el.remove();
    document.documentElement.classList.remove('week-on');
    weekButton(false);
    setCodeOrb(1);
    schedulePack('full');
  }

  function weekLook() {                        // the screen as it is now, in numbers and words (the probes' own word on it)
    var ws = weekScreen;
    if (!ws || !ws.data) {
      return null;
    }
    var p = ws.p, d = ws.data;
    var box = function (node) {
      var r = node.getBoundingClientRect();
      return [Math.round(r.left * 10) / 10, Math.round(r.top * 10) / 10, Math.round(r.width * 10) / 10,
              Math.round(r.height * 10) / 10];
    };
    var shown = function (node) { return !node.hidden && node.getClientRects().length > 0; };
    var cols = Array.prototype.slice.call(p.scroll.querySelectorAll('.wk-col'));
    var heads = Array.prototype.slice.call(p.scroll.querySelectorAll('.wk-dh'));
    var bands = Array.prototype.slice.call(p.scroll.querySelectorAll('.wk-band'));
    var view = p.scroll.getBoundingClientRect();
    var texts = [];                            // every name the screen draws, as the box of the part of it that shows
    Array.prototype.forEach.call(ws.el.querySelectorAll('.wk-bt, .wk-ct, .wk-adt, .wk-title, .wk-dn, .wk-dd, .wk-more, .wk-keep-tag'), function (node) {
      if (!shown(node)) {
        return;
      }
      var r = node.getBoundingClientRect(), owner = node.closest('.wk-b, .wk-chip, .wk-ad') || node;
      var o = owner.getBoundingClientRect();
      var l = Math.max(r.left, o.left), t = Math.max(r.top, o.top, view.top), rr = Math.min(r.right, o.right),
        b = Math.min(r.bottom, o.bottom, view.bottom);
      var sticky = !!node.closest('.wk-top, .wk-head');
      if (!sticky && (t >= view.bottom || b <= view.top)) {
        return;
      }
      texts.push({cls: node.className, text: node.textContent, box: [Math.round(l * 10) / 10, Math.round(t * 10) / 10,
                  Math.round((rr - l) * 10) / 10, Math.round((b - t) * 10) / 10], clipped: node.scrollWidth > node.clientWidth});
    });
    return {
      id: ws.id, root: ws.el.className, title: p.heading.textContent, note: p.note.hidden ? '' : p.note.textContent,
      keep_all: {hidden: p.keepAll.hidden, text: p.keepAll.textContent, label: p.keepAll.getAttribute('aria-label'),
                 disabled: p.keepAll.getAttribute('aria-disabled') === 'true', box: box(p.keepAll)},
      close: {text: p.close.textContent, box: box(p.close)}, panel: box(p.panel), scroll: box(p.scroll),
      scrolled: p.scroll.scrollTop, scroll_height: p.scroll.scrollHeight, client_height: p.scroll.clientHeight,
      ticks: Array.prototype.map.call(ws.el.querySelectorAll('.wk-axis span'), function (n) { return n.textContent; }),
      days: d.days.map(function (day, index) {
        var col = cols[index], head = heads[index], band = bands[index];
        return {
          date: day.date, today: head.classList.contains('today'), name: head.querySelector('.wk-dn').textContent,
          num: head.querySelector('.wk-dd').textContent, more: head.querySelector('.wk-more') ? head.querySelector('.wk-more').textContent : '',
          head: box(head), col: box(col), band: box(band),
          allday: Array.prototype.map.call(band.querySelectorAll('.wk-adt'), function (n) { return n.textContent; }),
          chips: Array.prototype.map.call(band.querySelectorAll('.wk-chip'), function (n) {
            return {text: n.querySelector('.wk-ct').textContent, go: n.tagName === 'BUTTON', box: box(n), fk: n.dataset.fk || ''};
          }),
          chips_more: band.querySelector('.wk-chips-more') ? band.querySelector('.wk-chips-more').textContent : '',
          blocks: Array.prototype.map.call(col.querySelectorAll('.wk-b'), function (n) {
            return {cls: n.className, tag: n.tagName, text: n.querySelector('.wk-bt').textContent,
                    time: n.querySelector('.wk-bm').textContent, box: box(n), fk: n.dataset.fk || '',
                    time_shown: getComputedStyle(n.querySelector('.wk-bm')).display !== 'none',
                    keep_tag: !!n.querySelector('.wk-keep-tag')};
          }),
          now: col.querySelector('.wk-now') ? box(col.querySelector('.wk-now')) : null
        };
      }),
      texts: texts,
      focusables: Array.prototype.filter.call(ws.el.querySelectorAll('button, [tabindex]'), function (n) {
        return !n.hidden && n.getClientRects().length > 0 && n.tabIndex >= 0;
      }).map(function (n) { return n.dataset.fk || (n === p.scroll ? 'scroll' : n.textContent); }),
      orb: [Math.round(orbPlaces().rest.x), Math.round(orbPlaces().rest.y)],
      buttons: canvas && canvas.buttons.calendar ? {on: canvas.buttons.calendar.classList.contains('on'),
                                                    pressed: canvas.buttons.calendar.getAttribute('aria-pressed')} : null
    };
  }

  function connect() {
    var transport = window.qt && window.qt.webChannelTransport;
    if (typeof QWebChannel !== 'function' || !transport) {
      return;                                  // no channel: the app's time limit says the board can't start
    }
    new QWebChannel(transport, function (channel) {
      bridge = channel.objects.bridge || null;
      fontsLoaded(function () {
        if (!readySent) {
          readySent = true;
          post('ready', {v: 1});
        }
      });
    });
  }

  function start() {
    root = document.getElementById('board');
    if (!root) {
      return;
    }
    clearedRow = makeCleared();
    root.appendChild(clearedRow.el);
    stripParts = makeStrip();
    document.addEventListener('keydown', onKey);
    root.addEventListener('focusin', onFocusIn);
    root.addEventListener('focusout', onFocusOut);
    root.addEventListener('scroll', onScroll, {passive: true});
    document.addEventListener('animationend', entranceOver);
    document.addEventListener('visibilitychange', syncHidden);   // an endless loop (a waiting frame's breath) runs only while seen
    syncHidden();
    document.addEventListener('dragstart', function (event) { event.preventDefault(); });   // nothing leaves the page
    window.addEventListener('resize', function () {
      placeBig();                              // first: the board keeps its own box in a wide view (open big)
      placeCanvas();                           // the canvas: the orb's place and size, the board's top
      placeCode();                             // the CODE screen: its ring and beams follow the orb
      orbMeeting(true);                        // the MEETING screen: the orb to its place at once, then its ring and beams
      orbWeek(true);                           // the CALENDAR screen: the orb in its corner
      placeMeeting();
      revealMeeting();
      var settling = document.hidden || performance.now() - lay.shownAt < SHOWN_QUIET_MS;
      lay.snap = lay.snap || settling;         // the page just came back: its frames take their places, they do not glide there
      schedulePack('full', settling ? SETTLE_MS : 0);    // ... and its frames packed for the new size
      measureWidth();
      scheduleView();
      scheduleLayout();
      scheduleMaths();
    });
    watchReading();
    watchHolds();
    easeOut = token('--ease-out') || easeOut;
    setMotion(motion);
    connect();
  }

  Object.defineProperty(window, 'board', {
    value: Object.freeze({
      apply: apply,
      counts: function () {
        return Object.assign({frames: frames.size, groups: groups.size, big: big ? big.state : '', lit: lit,
                              canvas: canvas ? canvas.form : '', orb: canvas ? canvas.orbState : '',
                              task: card ? 'working' : ''}, dropped);
      },
      orb: function () {                       // the orb as it is drawn now, in numbers (null: no canvas)
        return canvas ? orbLook() : null;
      },
      layout: function () {                    // the canvas's layout as it is now, in numbers (null: no canvas)
        return canvas ? layoutLook() : null;
      },
      chrome: function () {                    // the window brief: the top band as the page reports it (null: none)
        return chromeLook();
      },
      code: function () {                      // the CODE screen as it is now, in numbers and words (null: not showing)
        return codeLook();
      },
      meeting: function () {                   // the MEETING screen as it is now, in numbers and words (null: not showing)
        return meetingLook();
      },
      week: function () {                      // the CALENDAR screen as it is now, in numbers and words (null: not showing)
        return weekLook();
      }
    }),
    writable: false, configurable: false, enumerable: false
  });
  start();
}());
