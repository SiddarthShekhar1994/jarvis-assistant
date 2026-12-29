"""The board's messages, both ways (the new look, part 3; PLAN section 3, DESIGN-SPEC section 8). Qt-free and pure: no
file, no log, no network; nothing here raises but Refused.

In (app -> page): check_message(message, known, groups=()) -> Checked
    A message is a dict of known fields of the right types, rebuilt here field by field (never the caller's object), and
    its JSON (json.dumps, ASCII only, no NaN or Infinity) is at most MESSAGE_CAP bytes. A "picture" message may also carry
    ONE image: a data:image/jpeg;base64 URL of at most PICTURE_CAP bytes that decodes to a JPEG of at most PICTURE_BYTES.
    Strings are kept exactly as given, control and bidi characters too: the page sets every one as text (textContent),
    never as markup. A string's cap counts what the page counts (JavaScript's length: UTF-16 code units, so a character
    outside the BMP counts two). The types:
        frame    {"id", "kind", "title", "meta", "body", "status", "status_text", "status_meta", "waits", "changed",
                  "pinned", "closed"}: adds a frame (it draws in) or updates the one with that id in place. "body" is the
                  kind's own (KINDS: one checker per kind, as the page has one renderer per kind); "status" ok / failed
                  (status_text says what failed: its warning) / empty (status_text, status_meta "Checked
                  9:44 AM"); "waits" the words of its amber chip ("" = it waits on nothing). "retry" (only when
                  given; true only on a failed frame, else refused): the page offers Try again, whose retry request
                  the app takes only for such a frame (a page picture that failed for a passing reason, not tried
                  again yet); a failed frame without it shows its warning and no button.
                  The bodies (DESIGN-SPEC 3.3; every string capped, every list at most ROWS_CAP rows, no other key):
                    text         {"text", "rows"?: [{"lead", "text", "meta"}]}        (rows only when given)
                    calendar     {"first", "last" (the day bar's minutes after midnight; equal: no bar), "now_min" (its
                                  now tick, -1 none), "ticks": [{"at", "text"}], "spans": [{"start", "end", "kind" busy /
                                  next / free}], "now" (the horizon's pill, "" none), "rows": [{"time", "title", "meta",
                                  "state" CALENDAR_STATES}], "strip"?: the Today strip (below)}
                                  The Today strip (the "Next up" plan, part 4), only on the Now group's day frame, drawn in
                                  place of the day bar: {"day" ("YYYY-MM-DD"), "first", "last" (the hours it shows, minutes after
                                  midnight), "label" ("" or "TOMORROW": after 10 PM it shows tomorrow), "now_min" (-1 none),
                                  "ticks": [{"at", "text"}] (hour marks), "events": [{"start", "end", "title", "time", "lane"
                                  (0 to STRIP_LANES - 1: overlapping ones stack), "state" STRIP_EVENT_STATES, "go"?: a Go token
                                  that opens the event in Google Calendar}], "allday": [titles], "blocks": [{"ref", "at"
                                  ("YYYY-MM-DDTHH:MM"), "start", "end", "title", "time", "lane", "state" STRIP_BLOCK_STATES}]}
                                  - a "suggest" block is dashed, on lane 0, never over an event or another block, and its
                                  "ref" is what a keep_block press may name; a "kept" or "waits" one is a block already asked for
                    mail_thread  {"sender", "time", "text"}       (the text clamped to 3 lines by the page's style only)
                    mail_list    {"rows": [{"sender", "time", "subject", "meta", "unread", "ref"?}]}
                                  ("ref": a follow-up row's opaque id, FOLLOWUP_REF_LEN lowercase hex - a row with one
                                  can be pressed: the "followup" request)
                    todos        {"rows": [{"text", "meta", "state" open / waits / done, "key"?, "unsaved"?, "summary"?,
                                  "go"?, "host"?, "acts"?, "act_token"?}], "note"?}
                                  ("key": the row's id for its tick - a Todo card's action id, a deadline's
                                  agenda.deadline_key or a Notion row's "nt-" and its page's 32 hex characters, 1 to
                                  TODO_KEY_CAP letters, digits, "-" or "_"; "" or absent: no box to press - a WAITS row
                                  and the "+N MORE" row never have one; "meta" is the row's due words in every state;
                                  "unsaved": true only on a done row with a key - its change is kept on this PC, not in
                                  Notion yet, so its badge says NOT SAVED in amber; "note": a code of TODO_NOTES - the
                                  page's own words under the list: "unsaved" (Notion did not answer, the changes are
                                  kept and sent at the next rescan) or "share" (the to-do database is not shared with
                                  Jarvis); "" or absent: none. No word of the data is ever a note.
                                  "summary": one line under the words (SUMMARY_CAP), only on a row with words; "go": the
                                  row's Go token (GO_TOKEN_RE), never on a done row - the app keeps the link, the page
                                  only asks for it by the token: the "go_item" request; "host": the host that Go opens
                                  (BRIEFING_HOST_CAP, with the IDN warning for an "xn--" host), shown next to it - only on a row
                                  with a Go, and only when the host is not one of Jarvis's own sites; "acts": a row that is also a
                                  briefing item has its buttons - up to BRIEFING_ROW_ACTS_CAP distinct words of
                                  BRIEFING_ROW_ACTS, never on a done or "+N MORE" row - and "act_token" (the briefing
                                  row's token, BRIEFING_TOKEN_RE) that a press sends back as the "briefing" request
                                  with this frame and the row's place; "ref" (TODO_KEY_CAP) - the NEXT UP frame's open rows
                                  have it, the stable name a Later or Schedule press is about (the row's key, or "ti-" and a hash
                                  of its words) - with "slots": up to SLOTS_CAP free times the app offers for Schedule ({"at":
                                  "YYYY-MM-DDTHH:MM", "text"}), "back": true (it came back from Later: BACK FROM LATER) and
                                  "sched" (the words of its time on Google Calendar, "✓ Sat 10 AM", shown in place of its due
                                  words) with "sched_wait": true while that block still waits on the owner's OK; "ref" is
                                  needed by each of those and they are only on an open row with words)
                                  The body has "later" (up to LATER_CAP choices {"word": one of LATER_WORDS, "text"}) and "pick"
                                  ({"days": up to PICK_DAYS of {"day": "YYYY-MM-DD", "text", "from": "HH:MM" - the first
                                  start that day}, "h24"}) beside "rows" and "note" on the NEXT UP frame: what the Later and
                                  Schedule popovers offer - nothing else is ever a time the page may send
                                  "rest" (the NEXT UP frame, only when its list is longer than the rows shown: up to TODO_REST_CAP rows
                                  of the same shape, the last one possibly a "+N MORE" row for what even it leaves out): the rows
                                  past those the board's own frame shows, which open big puts in place of its "+N MORE" row so its
                                  body scrolls through the whole list (the board-size frame never draws them; the frame's JSON may
                                  then be TODOS_MESSAGE_CAP bytes)
                    capture     {"rows": [{"text", "meta", "state" CAPTURE_STATES, "detail"}], "note"}   (build plan
                                  item 3: what a capture found - each item WAITS, ON YOUR CALENDAR, DECIDED, PAST or
                                  CAN'T ADD; "meta" its day and time, "detail" a second line (WORDS_CAP: a series' repeat
                                  words, a can't-add row's reason; never on the "+N MORE" row); "note" WORDS_CAP, ""
                                  none ("Not checked against your calendar"); every key present in every row)
                    picture      {"caption"}                      (its JPEG comes in its own picture message)
                  Part 6, Ask's typed frames (board.ask_frames; every key present, every list 1 to its cap, every
                  number finite and under NUMBER_LIMIT, never a boolean):
                    table        {"columns" (1-6), "rows" (1-12, each as many cells as columns: words), "unit",
                                  "changed" (a row, -1 none), "change", "source"}
                    chart        {"bars" (1-8: {"label", "value", "text" (its words: "3.4k")}), "unit", "changed" (a bar,
                                  -1 none), "was" (its old value, null none), "change" (the delta line)}
                    timeline     {"nodes" (1-8: {"when", "words", "state" NODE_STATES}), "today" (-1 none, 0 to the
                                  number of nodes: the TODAY marker stands before that node)}
                                 A table or a timeline may also have "marks" (part 7 of the "Next up" plan: the items that are an
                                 open NEXT UP row, each place once: {"at" (the row's or node's place), "ref" (the NEXT UP row's, with
                                 "slots", "sched", "sched_wait" as on its row) and/or "go" (its token, with "host")}), and with a ref
                                 in any mark "later" and "pick" as on the NEXT UP frame; a press on one is the NEXT UP row's own
                    maths        {"steps" (1-8: {"name", "expr"}), "answer" ({"name", "expr"})}: an expression is
                                  ["num", words], ["name", 1-12 letters] or [op, expression, ...] (MATHS_OPS), at most
                                  MATHS_DEPTH levels and MATHS_NODES nodes in the frame - built by the page with
                                  createElement from this tree, never from markup
                  A row whose main words are empty (a text row's lead and text, a calendar row's time and title, a mail
                  row's sender and subject, a to-do's text) is the "+N MORE" row: only its meta shows.
                  "group" (part 5a, only when given): the group (one answer) the frame belongs to - a group the app sent
                  (``groups``); the page puts the frame in that group's place on the board.
                  "fact" (part 5b, only when given; at most FACT_CAP): the one line a satellite row shows ("REPLY
                  WAITS", "3 EVENTS · NEXT 10:00 AM"), made by the app from the frame's data (board.facts).
                  "pinned" / "closed": the app's own flags (it is the source of truth: it sends them again whenever
                  the page's own optimistic change and its decision differ).
        lit      {"id"}: the frame Jarvis is talking about ("" = none)
        remove   {"id"}; clear {}
        motion   {"level": lively / calm / off}
        picture  {"id", "src"}: the frame's one picture
      Part 5a, the board on Home (DESIGN-SPEC 3.1, 3.5):
        group    {"id", "time", "topic", "frames", "older"}: one answer's group - its header (the time, "9:41 AM", and
                 the topic, at most TOPIC_CAP), its frames in board order (ids the app sent), "older" (INK_4) for every
                 group but the newest. A new group goes on top of the board; past MAX_GROUPS it is refused
        remove_group {"id"}: a group the app sent leaves whole, with its frames
        bar      {"frames", "waits", "pinned", "compact"}: the board bar's counts ("9 FRAMES", "1 WAITS", "Pinned 1");
                 "compact" (the folded Dock's narrow column) drops the frames count
        desk     {"state": enter / leave}: the desk formed (the board fades and slides in) or folded
        reveal   {"group"}: the board scrolls to that group (a conversation turn's "4 frames on the board")
        retrace  {}: motion fixes part C - Home is shown again (the owner came back from another screen): the canvas frames'
                 outlines draw once more, staggered, ~450 ms (nothing when motion is off; not queued before the page is up)
        todo_refused {"id", "key"}: the to-do tick - the app did not take the box's press (a frame it sent, the row's
                 key as that frame has it): the page lets go of the owner's tick for that row and shows the frame as the
                 app last sent it, so the row is as it was
        toast    {"text", "undo"}: the app's one line about what a Later or Schedule press did ("Later: Tonight 7 PM"), at
                 most TITLE_CAP characters, with the token of its Undo (NEXT_UNDO_RE; "" none: no button). The page shows it
                 for a few seconds; an Undo press sends it back as "next_undo" and nothing else
      Part 5b, the board's ways (DESIGN-SPEC 3.1, 3.3, 3.5, 3.6):
        group    + "parked" (only when given): the answer came while the owner was reading the board - the page keeps
                 it out of sight with the pill "New answer above · Show" and its dashed entries on top of the index
                 strip, and the scroll position holds; the same group without it lands (on top, the others older)
        cleared  {"frames"}: the frames the bar's Clear took away (ids the app sent; out of sight, with the row "Board
                 cleared · 8 FRAMES · Bring back"); [] none (the row goes)
        focus_part {"part": board / strip / next / prev}: F6's cycle - the keyboard focus to the frames or the index
                 strip; next / prev from where it is (past the strip the page asks for focus_out "ask", before the
                 frames for focus_out "conversation")
      Part 5c, the lit frame and open big (DESIGN-SPEC 3.4, 3.5, 8):
        lit      + "cue" (only when given): the app draws the cue line's native part to this frame, so the page draws
                 its 15 px stub (from the view's left edge to the frame, a 2.5 px dot 6 px from it); false or absent:
                 the brackets only
        backdrop {"src"}: the conversation column as the app grabbed it, ONE JPEG data: URL under the picture's caps
                 (at most PICTURE_CAP characters, PICTURE_BYTES of JPEG): the page paints it where the column was
                 while the view is wide for open big
        big      {"state": open / close, "id", "x", "y", "w", "h"}: open - that frame grows to the whole view; the view
                 is wide now and the board keeps its own box in it (x, y, w, h: px, BIG_LIMIT at most); close - it
                 goes back to its place ("id" "" or the frame's; no box)
      The canvas, part 1 (PLAN-canvas 3: Home is the board's page, the orb is drawn in it):
        orb      {"state", "form", "muted", "offline", "dim", "away", "level", "voice"}: the orb's state word
                 (ORB_STATES), its form (ORB_FORMS: rings, the badge, the corner), the two modifiers the native ring
                 has (muted, offline voice), "dim" (quiet hours), "away" (Jarvis's window is not the one the owner works
                 in: at rest the orb is drawn 10 times a second, not 30) and two levels, whole numbers 0 to LEVEL_MAX:
                 the microphone's (listening) and Jarvis's voice's (speaking). Nothing else of the app's state goes
                 to the orb
        canvas   {"clock", "word", "tone", "approvals", "buttons", "briefing_new", "hold", "rec", "wake", "meter"}: the
                 corners' words - the date and time, the state word and its tone (CANVAS_TONES), how many cards wait
                 on Approvals, which of the page's own buttons show (CANVAS_BUTTONS, each once: a button is there only
                 while pressing it works), "Briefing ready", a Send's hold word ("Sent": its Undo shows), REC's words
                 (its Stop shows), "Hey Jarvis"'s badge and whether the microphone's meter shows. Every label of a
                 button is the page's own; none comes from here. Part 3B: "now" - the resting group "Now" can come
                 back (its corner button shows only while the group is not on the canvas). The window brief: + "hear"
                 (HEAR_STATES: "Hey Jarvis" listening, paused, can't hear you, "other" - its few words in "wake" -
                 or "" off), "deaf" (Jarvis can't hear the owner: the note "Jarvis can't hear you" with what to do)
                 and "mic" (the microphone's name for that note, at most MIC_CAP; shown on screen, never logged); the
                 button "mic_settings" (the note's one button: Settings > Talk, where a microphone is picked).
                 Canvas part 5B: + "side" ([width, height] in px, each 0 to SIDE_MAX: the offer's or the error's tile
                 at the top left of the frames' area - the page keeps every frame, the task card and every group's
                 head clear of it; [0, 0] none) and the HEY JARVIS state "hearing" (a talk "Hey Jarvis" started is
                 listening: the page's own words "Hearing you")
        chrome   {"hover"}: the window brief - the pointer is on the maximise button, which Windows hit-tests as its
                 own (HTMAXBUTTON: Snap Layouts), so the page lights it as if it were hovered
      The canvas, part 2 (frames across the screen):
        frame    + the kind "number" {"figure", "text", "source"}: a big number the app builds from a chart's or a
                 table's change - the figure large ("+500": NUMBER_TEXT_CAP at most, a signed number's words), what it
                 was and is (at most CHANGE_CAP) and where it comes from (at most SOURCE_CAP)
        task     {"state", "title", "words", "seconds", "steps", "sources", "frames", "group", "stop"}: the task card
                 - "working" (what Jarvis is doing in the app's own words, never the owner's: "title" at most
                 TOPIC_CAP, "words" at most TASK_WORDS_CAP; the seconds it has run, the steps finished, the sources
                 read and the frames put up so far, each a whole number; "stop": the app's Stop works now), "done" (the
                 answer arrived: "group" is the group it heads - one the app sent - and the card shrinks to that
                 group's head tile; "" none: it goes) or "gone" (stopped, or it failed: the card goes)
      The canvas, part 3 (the resting frames; board.resting builds them from what the app already holds):
        frame    + the kind "approvals" {"count", "rows": [{"kind", "title"}], "send"?}: the "waits for your OK" frame - how
                 many cards wait on Approvals (1 to APPROVALS_MAX: it is there only while something waits) and the first
                 few, each its kind label and title as the Approvals screen words them; amber; its button (the page's own
                 words) asks go "approvals". "send" (only when given, 2 to "count"): how many Reply / Email cards the
                 Approvals screen's "Send these N" would send now - the page then also offers that one button, whose press
                 asks the "send_these" request (one click by the owner; never an approve, an undo or anything automatic)
        group    + "below" (only when given): a new group goes under the groups the page has, never on top (the
                 resting group "Now": it never takes an answer's best places)
        group    + "rest" (only when given): the resting group "Now" - on the canvas its frames go in even rows (as
                 many across as the width gives room, no row with a lone frame, a row's frames equally tall; placed
                 one by one instead on a small window where only that shows every frame whole)
        frame    + the kind "agents" {"rows": [{"name", "state", "last", "came", "next", "waits"}], "more", "waits"}:
                 the owner's standing agents (1 to ROWS_CAP rows; "more": agents past them) - each its name, its state
                 (AGENT_STATES), when it last ran ("" never) and what came of it (its proposals; -1 not known),
                 when it runs next ("" not planned) and how many of its proposals wait; "waits" all of them that wait
                 (at least the rows' sum). Its one button (the page's own words) asks go "agents"
      The settings card (plan "Jarvis changes Windows settings", part 3; settings_ui builds it from what the app holds):
        frame    + the kind "settings" {"state", "lead", "rows": [{"n", "what", "from", "to", "state", "why"}], "note",
                 "acts": [{"key", "words", "style", "disabled"}]}: a change of the owner's Windows settings by recipe -
                 "state" SETTING_STATES (waits: asks for the owner's OK; running; done; partial: a row did not stick;
                 undone; undo_waits: an Undo that needs the owner's OK for a row Windows moved since; flip: Windows
                 switched animations off again), a "lead" line (TEXT_CAP, "" none), 0 to ROWS_CAP rows - "n" the row's
                 number on the card (1 to SETTING_N_MAX: a row whose box the owner can press; 0: no box to press),
                 "what" (SETTING_WORDS_CAP) and the change as words, "from" and "to" (SETTING_WORDS_CAP each; "to" ""
                 for a row that is only said), the row's "state" SETTING_ROW_STATES (ticked / unticked: the box; already:
                 nothing to do; checking / done / failed: while it is made and after; back: put back; step: a numbered
                 line of plain words, up to WORDS_CAP, no box), "why" (WORDS_CAP:
                 why it failed, "" none) - a "note" under them (TEXT_CAP; **bold** words as the page's own bold) and up
                 to SETTING_ACTS_CAP buttons: its "key" one of SETTING_ACTS, its "words" (SETTING_ACT_CAP), its "style"
                 SETTING_STYLES, "disabled". Every key present. The frame is amber (waits) in the states that ask or
                 run, else plain. Only the app changes anything: the page's buttons ask the "setting" request.
                 Part 6: "guided" (the owner's click on open_page opens a Settings page from the app's own fixed list;
                 amber), "opened", "info" (a kind of ask with no recipe: steps, a page when it has one) and "off_limits"
                 (red; its one button closes it): the rows are "step" lines, and no state here changes a setting
      The CALENDAR screen (the "Next up" plan, part 5; week_view builds it from the calendar read and the NEXT UP rows):
        frame    + the kind "week" {"first", "last" (the rows' minutes after midnight, WEEK_FIRST_MIN to WEEK_LAST_MIN), "now_min"
                 (the now-line on the first day, -1 none), "ticks": [{"at", "text"}] (hour marks), "note" (WORDS_CAP: what the
                 week could not show, "" none), "days": exactly WEEK_DAYS days from today on, each {"date" ("YYYY-MM-DD"), "name"
                 ("THU"), "num" (the day of the month), "today", "allday": [titles], "more" (events left out for lack of
                 lanes), "chips": [{"title", "go"?}] (what is due that day: a NEXT UP row or deadline; "go": its Go token),
                 "chips_more" (chips left out), "events": [{"start", "end", "title", "time", "lane", "lanes" (the lanes its
                 overlapping group shares, 1 to WEEK_LANES), "state" STRIP_EVENT_STATES, "go"?: a Go token that opens the event
                 in Google Calendar}], "blocks": [{"ref", "at" ("YYYY-MM-DDTHH:MM" on that day), "start", "end", "title", "time",
                 "lane", "lanes", "state" STRIP_BLOCK_STATES}]}. A screen of its own over the canvas, like "code" and "meeting":
                 never a card on the board. A "suggest" block is dashed, alone in its lane, never over an event or another block,
                 and its "ref" (each once in the week, at most WEEK_KEEP_CAP) is what a week press may name; a "kept" or "waits"
                 one is a block already asked for, laid in the lanes with the events (no two in one lane overlap)

      The Hackathons frame (the "Next up" plan, part 6; board.frames.from_hackathons builds it from the radar's sheet):
        frame    + the kind "hackathons" {"rows": [{"ref", "name", "org", "by", "summary"?, "apply"?, "details"?, "host"?}], "later",
                 "pick"}: 1 to HACK_CAP cards of open hackathons, the soonest apply-by first - "ref" (the card's stable name, as a
                 to-do key: the app maps it to the sheet's row, the page never has a place in the sheet), the name (TITLE_CAP), the
                 organizer (META_CAP, "" none), "by" (the apply-by day as words, "Fri Jan 9" / "today" / "tomorrow"; "" none - the
                 page puts its own "Apply by" before it), "summary" (HACK_SUMMARY_CAP, only when there is one), "apply" and
                 "details" (Go tokens, GO_TOKEN_RE: the app holds the links, public https only; Details only when its link is not
                 Apply's) and "host" (the host Apply opens, BRIEFING_HOST_CAP, only with "apply"); "later" and "pick" are the
                 Later popover's words, as on the NEXT UP frame. Every card has Later and Not for me; a press asks the "later"
                 request (the same as a NEXT UP row's, about this frame's refs) or "hackathon"; Apply and Details ask "go_item"

      The weekly review frame (weekly review part 3; board.frames.from_review builds it from weekly_review.Review; title REVIEW_TITLE):
        frame    + the kind "review" {"stats", "slipped", "next"}: "stats" is the strip, exactly one each of REVIEW_STATS in that
                 order ({"key", "figure", "unit", "note", "bars", "lines"}, every key present: the figure as words, a time stat's split by
                 kind ("name", "text", "pct") and a stat's lines ("n", "text"); an unread number has no figure and says so in "note"); "slipped" {"rows", "more", "note",
                 "pick"?}: up to REVIEW_SLIPPED_CAP to-do rows (a NEXT UP row's fields plus "career"; "later" only on a row already
                 carried to Monday - then no slots) and the picker's days for Schedule; "next" {"note", "lines", "blocks"}: up to
                 REVIEW_BLOCKS_CAP suggested blocks, each "suggest" (dashed: Keep takes it), "kept" or "waits". The rows' refs map
                 to the app's held review: a "later" request about one is refused by the app (the frame has its own Carry), a
                 "schedule" or "go_item" about one is taken as on NEXT UP

      The CODE screen (coder part 4, PLAN-coder sections 2, 3, 5 and 6; coder.frames builds it from the job's state):
        frame    + the kind "code" {"state", "title", "project", "model", "ring", "blocks", "seconds", "turns", "max_turns",
                 "asks", "files_total", "now", "log", "files", "diff", "ask", "end", "pick", "reason", "acts"}: the whole
                 screen of a job Jarvis drives on the owner's Claude Code - the page lays it out round the canvas's own
                 orb (it takes the stage: the board's other frames are out of sight meanwhile) and says every label
                 itself. "state" CODE_STATES: pick (which project: "pick" holds the question and the candidates),
                 working, waits (the amber card: "ask"), done / stopped / scrapped / backtracked / capped / failed (the
                 end card: "end"). "title" (TITLE_CAP: the job's short title), "project" (the folder's name, META_CAP),
                 "model" (META_CAP: "Opus leads · Sonnet codes"), "ring" (the 5 steps READ PLAN CHANGE TEST CHECK, each
                 of CODE_RING), "blocks" (0 to CODE_BLOCKS: how many of the progress blocks are lit), "seconds" (the
                 clock), "turns" / "max_turns" (0 to CODE_TURNS_MAX), "asks" and "files_total" (0 to CODE_COUNT_MAX),
                 "now" (CODE_NOW_CAP: the lead's latest words), "log" (up to CODE_LOG_CAP rows {"verb" CODE_VERBS, "text"
                 CODE_LINE_CAP, "agent" CODE_AGENTS, "tone" CODE_TONES}, oldest first), "files" (up to CODE_FILES_CAP
                 {"name" CODE_PATH_CAP, "added", "removed", "new"}, oldest first: the page shows the newest 3 on beams
                 and, on the end card, all), "diff" ({"file", "lines": up to CODE_DIFF_CAP {"sign" "+" or "-", "text"
                 CODE_LINE_CAP}}: the latest change), "ask" (null, or while "waits" {"id", "what", "detail" CODE_DETAIL_CAP,
                 "changes", "reason" CODE_REASON_CAP, "kind" CODE_ASK_KINDS, "agent"}: "reason" is Claude's own words,
                 which the page labels as Claude's), "end" (null, or on an end state {"title", "summary" (TEXT_CAP), "tests"
                 CODE_TESTS, "ran" / "passed" / "failed", "branch" (CODE_PATH_CAP), "git"}), "pick" (null, or on "pick"
                 {"question" (TITLE_CAP), "heard" (WORDS_CAP: the owner's own words), "candidates": 1 to
                 CODE_CANDIDATES_CAP {"key", "name", "where", "tags": up to CODE_TAGS_CAP {"words" (META_CAP), "tone"
                 CODE_TAG_TONES}, "best"}, at most one "best"}), "reason" (CODE_REASONS: why a capped or failed job ended)
                 and "acts" (up to CODE_ACTS_CAP {"key" CODE_ACTS, "disabled"}, each key once: the page's own words say
                 what each does). Every key present; ask is there only in "waits", pick only in "pick", end only in an
                 end state. Only the app changes anything: a press asks the "code" request; no word of the job is a link
      The MEETING screen (live meeting helper part 4, PLAN-meeting "The cards" and "During the call"; meeting_frames builds it):
        frame    + the kind "meeting" {"phase", "meeting", "title", "seconds", "booked", "listening", "lag_ms", "mic",
                 "call", "device", "audio_kept", "lines", "cards", "markers", "notes", "summary", "kept", "delete_on",
                 "recent", "acts"}: the whole screen of a call, laid out by the page round the canvas's own orb (the board's
                 other frames are out of sight meanwhile) with every label its own. "phase" MEETING_PHASES: idle (the list of
                 meetings and "Start a meeting"), live (captions, orb ring, running notes, the cards), ending / done (the
                 summary streaming in, then whole: "summary"), saved (the list, the new row sliding in). "meeting" (the
                 call's id, "" when none), "title" (TITLE_CAP), "seconds" / "booked" (the clock and the booked length),
                 "listening" MEETING_LISTENING, "lag_ms", "mic" / "call" (levels, 0 to LEVEL_MAX), "device" gpu / cpu,
                 "audio_kept" (the footer's words), "lines" (up to MEETING_LINES_CAP newest, oldest first, each once:
                 {"n" its number, "who" you / others / room, "text" MEETING_LINE_CAP, "at" (call seconds), "flag" the kind
                 of card it came from, "partial": still being said}), "cards" (up to MEETING_CARDS_CAP, each id once:
                 {"id", "kind" todo / calendar / email, "status" MEETING_STATUSES, "title", "detail", "quote" (the words it
                 came from), "line" (its source line's number, -1 none), "at", "undo" (Undo is open), "note" (the plain words
                 of a problem), "cal" ({"day", "start", "end", "from", "to" (minutes of the day: the strip's range),
                 "busy": [{"start", "end"}], "clash" ("" free), "guest" (first name: the invite tick), "invite"}: only on a
                 calendar card), "mail" ({"to", "tag", "subject", "body", "name"}: only on an email card)}), "markers" (up to
                 MEETING_MARKERS_CAP on the timeline: {"at", "kind", "status"}), "notes" ({"topics", "decided", "todos":
                 [{"text", "kept"}], "open", "upto", "version"}), "summary" (null, or while ending / done {"overview" (the
                 words so far), "decided", "actions": [{"text", "meta", "tag"}], "open", a "..._done" flag for each part,
                 "since_ms", "first_ms", "full_ms"}), "kept" and "delete_on" (the transcript's keep state), "recent" (up to
                 MEETING_RECENT_CAP: {"id", "day", "time", "title", "minutes", "tags": [{"words", "tone"}], "new"}, at most
                 one new) and "acts" ({"key" MEETING_ACTS, "disabled"}, each key once). Every key present. Only the app
                 changes anything: a press asks the "meeting" request; no word of the call is a link
      The briefing rundown (PLAN-briefing part 3: the board's Briefing group; rundown_ui builds it):
        frame    + the kind "briefing" {"style", "rows": [{"chip", "due", "title", "text", "lines", "acts", "waits",
                 "token", "host"}], "foot"}: "style" BRIEFING_STYLES (items - the top items; questions - the quick
                 "is this important?" questions, amber all through; opportunities), 1 to ROWS_CAP rows - a kind chip and a due chip
                 (META_CAP each, "" none), the title (BRIEFING_TITLE_CAP), one line under it (BRIEFING_TEXT_CAP: the
                 why, or a drafted reply's opening words), up to BRIEFING_LINES_CAP lines of BRIEFING_LINE_CAP (a
                 packed day's meetings), its buttons ("acts": up to BRIEFING_ROW_ACTS_CAP distinct words of
                 BRIEFING_ROW_ACTS) and "waits" (a drafted reply waits on Approvals: its amber mark), "token" (the
                 row's BRIEFING_TOKEN_LEN lowercase hex characters, "" none: a short hash of what the row is about) and
                 "host" (BRIEFING_HOST_CAP: the host its Open opens, with the IDN warning when the host is an "xn--"
                 one; "" none) - and "foot" (up to two distinct words of BRIEFING_FOOT_ACTS: Open all). Every
                 button's label is the page's own; a press asks the app "briefing" with the frame, the row, the row's
                 token and the word: never a send, an approve or an add
    The ids of lit, remove and picture must be frames the app sent (``known``), and a group's those of groups it sent
    (``groups``); a new frame past MAX_FRAMES is refused.

Out (page -> app): check_request(kind, payload, known, retryable=(), meetings=None) -> Request
    kind one of REQUEST_KINDS; payload a small JSON object (at most PAYLOAD_CAP characters, no NaN or Infinity) of that
    kind's fields only; every frame id one the app sent (``known``):
        ready {"v"?} | layout {"frames": [{"id", "top", "height"}, ...], "scrolling"} | pin {"id", "on"}
        | focus, open, close, bring_back, go_approvals {"id"}
        | send_these {"id"}   the "Send these N" button of an "approvals" frame (one the app sent): the app sends nothing
                          unless that frame offers it now and the Approvals screen's own group is exactly the N it showed
        | retry {"id"}    a failed frame's Try again: the id must also be one the app sent with "retry" and has not
                          had a Try again of since (``retryable``); anything else is refused (R_ID)
        | hold {"id", "on"}   a closed frame's row has the pointer over it or the keyboard focus in it (on: its Bring
                          back stays offered, the app holds its leaving) or has neither any more (off: its CLOSE_S
                          starts again, on the page and in the app)
      Part 5b:
        clear {}          the bar's Clear (the app takes every unpinned frame away, for CLEAR_S with Bring back)
        restore {}        the cleared row's Bring back
        show_new {}       the pill's Show: a parked answer lands now
        reading {"pointer", "focus"}   the owner is at the board: the pointer over it, the focus in it (both bools);
                          sent when either changes and on a wheel, a key or a press in the page (a sign of reading)
        focus_out {"to": ask / conversation}   Esc, or F6 past the board: the keyboard focus to the ask bar or the
                          conversation
      Part 5c:
        landed {"id", "step": outline / done}   a frame drawing in: its outline is complete (a frame lands), then its
                          whole draw-in is done (at once when nothing animates) - the board's sounds
        big {"step": back / laid / shut}        open big: the owner asked to go back (Esc, a click beside the big
                          frame), the page is laid out at the view's new size, the frame's scale-down has finished
      The canvas, part 1:
        go {"to": one of GO_WORDS}              a corner button of the page: a screen, History, the Day view, the
                          switch to the desktop HUD, the window's minimise / maximise / close / drag, Mute, a hold's
                          Undo, REC's Stop, the folded board back. A word that is not on the list is refused
      The canvas, part 2:
        go {"to": "tidy"}                       the corner's Tidy: the page packed its frames again (counted)
        go {"to": "stop"}                       the task card's Stop: the app's own Stop of the running request
      The briefing rundown:
        briefing {"id", "row", "token", "act"}  a button of a "briefing" frame: the frame (one the app sent), its row
                          (0 to ROWS_CAP - 1; a foot button's row is 0), that row's token as the page was sent it
                          (BRIEFING_TOKEN_LEN lowercase hex; a foot button sends row 0's) and the button's word
                          (BRIEFING_ACTS). The app looks the row up in its own table of that frame and does nothing
                          when the token is not the row's now (a double press, or a press before the frame was drawn
                          again); nothing of the row's words comes back
      A follow-up's row:
        followup {"id", "ref"}  a press on a row of the FOLLOW-UPS "mail_list" frame (a click, Enter, Space or the menu
                          key): the frame (one the app sent) and the row's ref (FOLLOWUP_REF_LEN lowercase hex). The app
                          looks the ref up in that frame's rows and shows the menu of its own follow-up with that id;
                          nothing of the row's words comes back
      The to-do tick:
        todo {"id", "key", "done"}  the box of a "todos" frame's row: the frame (one the app sent), the row's key as the
                          page was sent it (1 to TODO_KEY_CAP letters, digits, "-" or "_") and whether the owner
                          ticked it (true) or un-ticked it (false). The app looks the key up in that frame's rows and
                          in its own to-dos and does nothing when it is not a row it sent that can be ticked; nothing
                          of the row's words comes back
      The Go of a to-do row:
        go_item {"id", "token"}  the Go button of a "todos" frame's row: the frame (one the app sent) and the row's token
                          ("g" and 20 lowercase hex characters) as the page was sent it. The app looks the token up in that
                          frame's rows and in its own table of links and opens the link it holds - only a public https one -
                          in the owner's browser; a token it does not know (or no longer has) does nothing. The page never
                          has the link; nothing of the row's words comes back
      Later and Schedule on the NEXT UP frame:
        later    {"id", "ref", "when" | "at"}  a Later press: the frame (one the app sent as NEXT UP), the row's ref as that
                          frame has it and either one of LATER_WORDS (a choice the frame offered) or a time of the picker
                          ("YYYY-MM-DDTHH:MM", on the hour or half hour, 7:00 to 23:00). The app checks the day (the next 7)
                          and that the time is still to come; nothing of the row's words comes back
        schedule {"id", "ref", "slot" | "at"}  a Schedule press: the frame, the row's ref and either the index (0 to the
                          number of slots that row was sent less one) of a slot the app offered or a picker time as above.
                          The app makes the Google Calendar block through its own cards (its own rules and Undo hold); the page
                          never has the link and never sends a title
        keep_block {"id", "refs"}  Keep on the Today strip's suggested blocks (Keep both: two refs): the frame (one the app sent
                          with a strip) and the refs (1 to STRIP_KEEP_CAP, each once) of blocks that frame's strip suggests. The
                          app asks for each block exactly as a Schedule press on an offered slot does; the page never sends a
                          time, a title or a link
        week {"id", "key", "refs"?}  a press on the CALENDAR screen ("week" frame): the frame (one the app sent) and the key -
                          "keep" (with "refs": 1 to WEEK_KEEP_CAP of the blocks that frame suggests, each once: Keep, or Keep all
                          suggested) or "close" (its way back; no refs). The app asks for each block exactly as a Schedule press on
                          an offered slot does; the page never sends a time, a title or a link
        hackathon {"id", "ref", "key"}  a press on a card of the Hackathons frame: the frame (one the app sent as that frame), the card's
                          ref as that frame has it and the key - "skip" (Not for me: the app sets that row's Status to Skipped
                          in the owner's sheet, on this click only, and says so in a toast with an Undo). A later press about
                          this frame's refs is the "later" request above. The page never sends a link, a name or a place in the
                          sheet
        review {"id", "key", "ref"?, "refs"?}  a press on the "review" frame: the frame (one the app sent as that frame) and the key
                          (REVIEW_ACTS) - "carry" (with "ref": a slipped row not yet carried: it is put off to Monday 9 AM, the same
                          Later, with a toast and an Undo), "carry_all" (no ref: every slipped row, one toast, one Undo), "keep"
                          (with "refs": 1 to REVIEW_BLOCKS_CAP of the frame's still-suggested blocks, each once) or "open_week"
                          (no ref: the CALENDAR screen from next Monday). Nothing is ticked and nothing is written to Notion; the
                          page never sends a time, a title or a link
        next_undo {"token"}   the toast's Undo: a token (NEXT_UNDO_RE) the app put in a toast; an unknown or old one does nothing
      The settings card:
        setting {"id", "key", "on"?}  a press on a "settings" frame: the frame (one the app sent) and the key - a button's
                          own word (SETTING_ACTS) or "tick:<n>" (a row's box, n 1 to SETTING_N_MAX; "on": whether the
                          owner ticked it, required with a tick and refused with a button). The app looks the card up
                          in its own state and does nothing when the press is not one that card can take now (a stale
                          press); nothing of the card's words comes back. The page never changes a setting itself
      The CODE screen:
        code {"id", "key", "ask"?}  a press on a "code" frame: the frame (one the app sent) and the key - a button's own word
                          (CODE_ACTS) or "pick:<candidate key>" (a project's "Use this one"). "ask" - the id of the card
                          the owner answered - is required with allow, allow_job, allow_installs and deny (a press on a card that has been answered
                          or replaced since is stale: the app does nothing) and refused with any other key. The page never
                          starts, allows, pushes or undoes anything itself; voice never sends this request
      The MEETING screen:
        meeting {"id", "key", "card"?, "why"?}  a press on a "meeting" frame: the frame (one the app sent) and the key - a button's
                          word (MEETING_ACTS), a card's key (MEETING_CARD_KEYS: keep, undo, not_this, edit, invite:on,
                          invite:off, send: "card" names the card, which must be one of that frame's - a press on a card that
                          is gone is stale and the app does nothing) or "open:<meeting id>" (a row of that frame's list).
                          "card" is refused with any other key. "why" (only with not_this, at most WHY_CAP characters; the
                          owner's optional reason, "Why? I'll remember": the app keeps it as a rule or a note exactly as the
                          Approvals card's own field does, after the card is declined; its words are never logged). The page
                          never adds, sends, undoes or deletes anything itself; voice never sends this request
      The window brief:
        chrome {"w", "bar", "holes", "max"}     where the page's top band is, for Windows' hit-test: the view's width
                          the page measured, the band's height, the boxes in it that are the page's own controls
                          ([x, y, w, h] each, at most CHROME_HOLES) and the maximise button's box ([] none)
    Anything else is refused. A log line may carry kind_word(kind) and the reason word, never the payload.
"""

from __future__ import annotations

import base64
import binascii
import datetime
import json
import math
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Any

MESSAGE_CAP = 32 * 1024          # bytes of JSON in one message (a picture's image apart)
PICTURE_CAP = 410 * 1024         # bytes of the one data: URL a picture message may carry
PICTURE_BYTES = 300 * 1024       # bytes of the JPEG in it (the app re-encodes to at most this)
PICTURE_PREFIX = "data:image/jpeg;base64,"
PAYLOAD_CAP = 4096               # characters of a request's payload
MAX_FRAMES = 24                  # frames on the board at once (DESIGN-SPEC 3.5)
MAX_GROUPS = 8                   # groups (one answer each) on the board at once (DESIGN-SPEC 3.5)
MAX_PINS = 6                     # pinned frames at most (DESIGN-SPEC 3.5; the app refuses a 7th)
TOPIC_CAP = 40                   # a group's topic (DESIGN-SPEC 3.1)
TIME_CAP = 16                    # a group's time ("9:41 AM", "13:05")
ID_CAP = 40
TITLE_CAP = 60                   # characters (DESIGN-SPEC 3.5: title 60, text 400)
META_CAP = 40
SUMMARY_CAP = 100                # a to-do row's one-line summary (go_links.SUMMARY_CAP)
FACT_CAP = META_CAP              # a satellite's one fact: a meta's length (the page checks it as a meta)
TEXT_CAP = 400
WORDS_CAP = 160                  # what failed, or what is empty
WAITS_CAP = 60
ROWS_CAP = 8                     # rows of a frame's body (DESIGN-SPEC 3.5)
SPANS_CAP = 32                   # a calendar's day bar: its events and free gaps ...
TICKS_CAP = 13                   # ... its hour labels (every two hours of a whole day) ...
TICK_CAP = 8                     # ... each at most this long ("12")
PILL_CAP = 16                    # the calendar's now pill ("9:41")
DAY_MINUTES = 24 * 60
STRIP_LABELS = ("", "TOMORROW")  # the Today strip's own label ("" is today: the frame's title says it)
STRIP_EVENT_STATES = ("", "past", "now")
STRIP_BLOCK_STATES = ("suggest", "kept", "waits")
STRIP_EVENTS_CAP = 16            # the Today strip: events, ...
STRIP_BLOCKS_CAP = 6             # ... blocks (the suggested and the owner's own), ...
STRIP_ALLDAY_CAP = 3             # ... all-day titles ...
STRIP_TICKS_CAP = 16             # ... hour marks ...
STRIP_LANES = 3                  # ... and lanes (overlapping events stack one under another)
STRIP_KEEP_CAP = 2               # blocks one Keep press names (Keep both)
# The CALENDAR screen (the "Next up" plan, part 5): the week from today, drawn in the page like MEETING and CODE.
WEEK_DAYS = 7                    # the days it shows: today and the next 6
WEEK_FIRST_MIN, WEEK_LAST_MIN = 7 * 60, 23 * 60     # its rows: 7 AM to 11 PM
WEEK_TICKS_CAP = 17              # hour marks (every hour of those rows)
WEEK_EVENTS_CAP = 14             # a day's events ...
WEEK_BLOCKS_CAP = 6              # ... its blocks (the suggested and the owner's own) ...
WEEK_CHIPS_CAP = 3               # ... its due chips ...
WEEK_ALLDAY_CAP = 3              # ... its all-day titles ...
WEEK_LANES = 3                   # ... and the lanes overlapping ones share
WEEK_MORE_MAX = 99               # the count of what a day left out
WEEK_KEEP_CAP = 5                # blocks one Keep press names (Keep all suggested)
WEEK_NAME_CAP = 8                # a day's short name ("THU")
WEEK_ACTS = ("keep", "close")    # the screen's presses: Keep (refs) and its way back
PLACE_LIMIT = 1_000_000          # px: a layout's top / height beyond this is not a place
BIG_LIMIT = 100_000              # px: the board's box in the wide view (open big) is at most this
# Part 6, Ask's typed frames (DESIGN-SPEC 3.3; 3.5: a table 6 x 12). board.ask_frames checks the model's own fields
# against the same caps first.
TABLE_COLUMNS_CAP = 6
TABLE_ROWS_CAP = 12
COLUMN_CAP = 24                  # a table's header words
CELL_CAP = 40
UNIT_CAP = 12                    # a table's or a chart's unit ("USD"): its meta
CHANGE_CAP = 80                  # a changed row's or bar's words: the delta line ("+500 Software · was 2.9k on Friday")
SOURCE_CAP = 60                  # a table's source footer
BARS_CAP = 8
LABEL_CAP = 24
NUMBER_TEXT_CAP = 24             # a number's words ("1,234,567.5", "3.4k")
NODES_CAP = 8
WHEN_CAP = 24
NODE_WORDS_CAP = 40
NODE_STATES = ("done", "next", "due", "")
STEPS_CAP = 8
STEP_NAME_CAP = 24
NAME_LETTERS = 12                # a maths name: 1 to 12 letters
MATHS_DEPTH = 6                  # levels in one expression
MATHS_NODES = 64                 # nodes in one frame's expressions
NUMBER_LIMIT = 10 ** 15          # a number on the board: under this (and finite)
# A maths op and how many arguments it takes: + and × 2 to 8, − 1 (negation) or 2, ÷ / frac / power 2, a root 1 or 2
# (the radicand, then its index), brackets 1, = and "or" 2 to 4.
MATHS_OPS = {"+": (2, 8), "-": (1, 2), "*": (2, 8), "/": (2, 2), "=": (2, 4), "frac": (2, 2), "pow": (2, 2),
             "root": (1, 2), "()": (1, 1), "or": (2, 4)}

MESSAGE_TYPES = ("frame", "lit", "remove", "clear", "motion", "picture", "group", "remove_group", "bar", "desk",
                 "reveal", "cleared", "focus_part", "backdrop", "big", "orb", "canvas", "task", "chrome", "retrace",
                 "todo_refused", "toast")
# The canvas, part 1: the orb's states (the native ring's looks: orb.IDLE ...), its three forms, its levels' range, the
# corners' words' caps and tones, the page's own buttons the app may show, and the words a button may send back.
ORB_STATES = ("idle", "listening", "thinking", "speaking", "needs", "waiting")
ORB_FORMS = ("rings", "badge", "corner")
LEVEL_MAX = 100
CLOCK_CAP = 40                   # "Tue 17 Nov · 9:41 AM"
STATE_WORD_CAP = 40              # "QUIET HOURS UNTIL 8:00 AM"
HOLD_CAP = 24                    # "Sent" / "Cancelled"
REC_CAP = 40                     # "REC 12:03 · No call audio"
WAKE_CAP = 32                    # "Not listening: add-on missing" (wake_ui.SHORT_CAP: its few words, whole)
APPROVALS_MAX = 999
CANVAS_TONES = ("holo", "amber", "steel")
CANVAS_BUTTONS = ("history", "board", "briefing", "calendar", "approvals", "followups", "meetings", "agents", "documents",
                  "code", "meeting", "live", "memory", "settings", "desktop", "minimize", "maximize", "close", "mute", "day",
                  "now", "mic_settings")
# The window brief: "Hey Jarvis" on the canvas (wake_ui.WakeController.hearing) and the can't-hear note's microphone.
HEAR_STATES = ("", "listening", "paused", "cant_hear", "other", "hearing")
SIDE_MAX = 4000                  # px: the side tile's box at most (canvas part 5B)
MIC_CAP = 60                     # a microphone's name ("Microphone (Steam Streaming Microphone)")
# The window brief: the page's top band for Windows' hit-test (its controls' boxes, the maximise button's).
CHROME_HOLES = 40
CHROME_BAR_MAX = 400             # px: the band's height at most
GO_WORDS = (*CANVAS_BUTTONS, "undo", "stop_rec", "drag", "tidy", "stop")
# The canvas, part 2: the task card's states, its words' caps and its counts' range.
TASK_STATES = ("working", "done", "gone")
TASK_WORDS_CAP = 60              # "Reading your calendar"
TASK_SECONDS_MAX = 86_400
TASK_COUNT_MAX = 99
# The canvas, part 3: the resting frames' states and counts.
AGENT_STATES = ("on", "paused", "off")              # an agent on its frame: on, paused, or not on yet (a draft)
RESTING_COUNT_MAX = 999                             # an agent's proposals, the agents past the rows
BIG_STATES = ("open", "close")                      # big's "state"
LANDED_STEPS = ("outline", "done")                  # landed's "step"
BIG_STEPS = ("back", "laid", "shut")                # the big request's "step"
STATUSES = ("ok", "failed", "empty")
DESK_STATES = ("enter", "leave")
FOCUS_PARTS = ("board", "strip", "next", "prev", "controls")   # focus_part (F6's cycle; the canvas's buttons)
FOCUS_OUT = ("ask", "conversation")                  # focus_out's "to"
# A calendar row: past (dim), now (on now), next (the next event: its meta "IN 19 MIN"), free (a dashed gap), new (what
# a card adds or moves to), struck (where it was, or what is cancelled), today (a week's row for today).
CALENDAR_STATES = ("", "past", "now", "next", "free", "new", "struck", "today")
SPAN_KINDS = ("busy", "next", "free")
TODO_STATES = ("open", "waits", "done")
TODO_KEY_CAP = 40                # a to-do row's key: an action id (16 hex), agenda.deadline_key ("dl-" and 12 hex) or a
                                 # Notion row's ("nt-" and 32 hex = 35)
NEXT_UP_TITLE = "NEXT UP"        # the Now group's to-dos frame (board.frames.NEXT_UP_TITLE): the only frame with Later / Schedule
LATER_WORDS = ("tonight", "tomorrow", "weekend")      # a Later choice (next_up_time.LATER_WORDS says the same)
LATER_CAP = len(LATER_WORDS)
HACKATHONS_TITLE = "HACKATHONS"  # the Now group's Hackathons frame (board.frames.HACKATHONS_TITLE)
HACK_CAP = 4                     # cards on it (hackathons.CAP)
HACK_SUMMARY_CAP = 140           # a card's one-line summary
HACK_ACTS = ("skip",)            # the "hackathon" request's keys
REVIEW_TITLE = "WEEK IN REVIEW"  # the Now group's weekly review frame (board.frames.REVIEW_TITLE)
REVIEW_STATS = ("time", "done", "slipped", "next")     # its stat strip, in this order, each once
REVIEW_FIGURE_CAP = 8            # a stat's big number ("29", "4.5") ...
REVIEW_UNIT_CAP = 12             # ... and its unit ("h", "events")
REVIEW_BARS_CAP = 4              # the time stat's split by kind ...
REVIEW_LINES_CAP = 4             # ... a stat's lines of words
REVIEW_NOTE_CAP = 80             # ... and its one short note
REVIEW_SLIPPED_CAP = 6           # slipped rows shown ("more": those past them)
REVIEW_BLOCKS_CAP = 5            # next week's suggested blocks (WEEK_KEEP_CAP)
REVIEW_BLOCK_STATES = ("suggest", "kept", "waits")     # a suggested block: dashed, on the calendar, waiting for the owner
REVIEW_ACTS = ("carry", "carry_all", "keep", "open_week")   # the "review" request's keys
SLOTS_CAP = 3                    # the free times a row's Schedule offers
TODO_REST_CAP = 300              # the rows of a to-do frame's "rest": what open big shows past the board's own rows (and one "+N MORE")
TODOS_MESSAGE_CAP = 256 * 1024   # bytes of JSON in a to-do frame (the "rest" makes it long; every other message keeps MESSAGE_CAP)
PICK_DAYS = 7                    # the picker's days (the next 7)
PICK_FIRST_MIN, PICK_LAST_MIN, PICK_STEP_MIN = 7 * 60, 23 * 60, 30     # the picker's times: 7:00 to 23:00, every half hour
PICK_DAY_CAP = 16                # a picker day's words
NEXT_UNDO_RE = re.compile(r"u[0-9a-f]{12}")       # a toast's Undo token (the app holds what it undoes)
_MOMENT = re.compile(r"(20[0-9]{2})-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):([03]0)")   # a picker time
_DAY = re.compile(r"(20[0-9]{2})-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])")
_CLOCK = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")
TODO_NOTES = ("", "unsaved", "share")    # the line under a to-do list, by code ("" none): the page holds the words
CAPTURE_STATES = ("waits", "on_calendar", "decided", "past", "cant_add")
MOTION_LEVELS = ("lively", "calm", "off")
# The briefing rundown (PLAN-briefing part 3): its frames' styles, caps and button words.
BRIEFING_STYLES = ("items", "questions", "opportunities")
BRIEFING_ROW_ACTS = ("send", "edit", "review", "open", "plan_tomorrow", "done", "not_important", "yes",
                     "already_done")
BRIEFING_FOOT_ACTS = ("open_all",)
BRIEFING_ACTS = (*BRIEFING_ROW_ACTS, *BRIEFING_FOOT_ACTS)
BRIEFING_TITLE_CAP = 90
BRIEFING_TEXT_CAP = 200
BRIEFING_LINE_CAP = 80
BRIEFING_LINES_CAP = 4
BRIEFING_ROW_ACTS_CAP = 4
BRIEFING_TOKEN_LEN = 8           # a row's token: this many lowercase hex characters
BRIEFING_HOST_CAP = 120          # the host an Open opens (and the IDN warning)
BRIEFING_TOKEN_RE = re.compile(r"[0-9a-f]{%d}" % BRIEFING_TOKEN_LEN)
GO_TOKEN_RE = re.compile(r"g[0-9a-f]{20}")        # a to-do row's Go token (go_links.TOKEN_RE): the app holds the link
# The settings card (plan "Jarvis changes Windows settings", part 3): its states, its rows' states, its buttons.
# Part 6 (guided pages): guided (asks the owner to click Open that page), opened, info (a kind of ask with no recipe: steps
# and maybe a page), off_limits (red, no button but Close); a "step" row is a numbered line of plain words (WORDS_CAP).
SETTING_STATES = ("waits", "running", "done", "partial", "undone", "undo_waits", "flip",
                  "guided", "opened", "info", "off_limits")
SETTING_ROW_STATES = ("ticked", "unticked", "already", "checking", "done", "failed", "back", "step")
SETTING_STYLES = ("go", "quiet", "plain")
SETTING_ACTS = ("go", "not_now", "undo", "undo_force", "leave", "retry", "turn_on", "open_page", "check", "close")
SETTING_N_MAX = 99               # a row's number on the card (0: no box to press)
SETTING_WORDS_CAP = 60           # a row's words and its from / to
SETTING_ACT_CAP = 40             # a button's words
SETTING_ACTS_CAP = 3
SETTING_TICK_RE = re.compile(r"tick:([1-9][0-9]?)")
# The CODE screen (coder part 4): its states, its ring's steps, the log's words, the card's kinds, its buttons and caps.
CODE_STATES = ("pick", "working", "waits", "done", "stopped", "scrapped", "backtracked", "capped", "failed")
CODE_ENDED = ("done", "stopped", "scrapped", "backtracked", "capped", "failed")
CODE_RING = ("", "done", "live", "wait")           # a step of the ring: not yet, passed, going on, waiting for the owner
CODE_STEPS = 5                                     # READ PLAN CHANGE TEST CHECK (the page's own words)
CODE_BLOCKS = 30                                   # the progress blocks
CODE_VERBS = ("READ", "SEARCH", "EDIT", "WRITE", "RUN", "HAND", "ASK", "DENIED", "REFUSED", "NOTE")
CODE_AGENTS = ("lead", "coder", "checker", "helper")
CODE_TONES = ("", "ask", "bad", "good")
CODE_TAG_TONES = ("", "ok", "warn")                # a project's tag: plain, good (git: undo works), a warning (no git)
CODE_ASK_KINDS = ("install", "network", "push", "delete", "outside", "protected", "command", "secret", "unknown", "pr")
CODE_REASONS = ("", "turns", "time", "start", "error")      # why a capped or failed job ended (the page's words)
CODE_TESTS = ("", "ok", "bad")                     # none ran, all passed, some failed
CODE_ACTS = ("allow", "allow_job", "allow_installs", "deny", "stop", "open_project", "see_changes", "open_pr", "no_remote", "undo", "close", "cancel")
CODE_ACTS_CAP = 4
CODE_ASK_ACTS = ("allow", "allow_job", "allow_installs", "deny")   # the ones that answer a card: they carry its id
CODE_LOG_CAP = 8
CODE_LINE_CAP = 160
CODE_NOW_CAP = 90
CODE_PATH_CAP = 80
CODE_FILES_CAP = ROWS_CAP
CODE_DIFF_CAP = 8
CODE_CANDIDATES_CAP = 4
CODE_TAGS_CAP = 4
CODE_DETAIL_CAP = 300                              # the exact command or path of a card (the page cuts it long)
CODE_REASON_CAP = 200                              # Claude's own words on a card
CODE_COUNT_MAX = 99_999                            # files, asks, tests
CODE_TURNS_MAX = 999
CODE_PICK_RE = re.compile(r"pick:([A-Za-z0-9_-]{1,%d})" % ID_CAP)
# The MEETING screen (live meeting helper part 4): its phases, words and caps.
MEETING_PHASES = ("idle", "live", "ending", "done", "saved")
MEETING_SUMMARY_PHASES = ("ending", "done")        # the summary frame replaces the captions and the notes
MEETING_LISTENING = ("starting", "listening", "speech_missing", "failing")
MEETING_DEVICES = ("gpu", "cpu")
MEETING_WHO = ("you", "others", "room")
MEETING_FLAGS = ("", "todo", "calendar", "email")  # a caption line a card came from
MEETING_CARD_KINDS = ("todo", "calendar", "email")
MEETING_STATUSES = ("waiting", "kept", "not this", "undone", "failed")     # meeting_cards.STATUSES, word for word
MEETING_MARK_KINDS = ("todo", "calendar", "email", "notes")
MEETING_MARK_STATUSES = ("", "waiting", "kept")
MEETING_MAIL_TAGS = ("", "emailed_before", "new_recipient")
MEETING_ACTION_TAGS = ("", "todo", "calendar", "waiting")      # a summary action item: in the to-dos, on the calendar, a card waits
MEETING_TAG_TONES = ("", "ok", "am")
MEETING_ACTS = ("end_call", "stop_listening", "open_transcript", "keep_transcript", "delete_transcript",
                "open_meetings", "start")
MEETING_CARD_KEYS = ("keep", "undo", "not_this", "edit", "invite:on", "invite:off", "send")   # these name a card
WHY_CAP = 200                                      # the optional reason with a not_this (hud.WHY_MAX, characters)
MEETING_OPEN_RE = re.compile(r"open:([A-Za-z0-9_-]{1,%d})" % ID_CAP)
MEETING_LINES_CAP = 12                             # the newest caption lines the page shows
MEETING_LINE_CAP = 240
MEETING_LINE_N_MAX = 999_999
MEETING_CARDS_CAP = 6
MEETING_DETAIL_CAP = 80
MEETING_QUOTE_CAP = 160
MEETING_NOTE_CAP = 160                             # a card's plain words of the last problem
MEETING_BUSY_CAP = 6
MEETING_GUEST_CAP = 24                             # a guest's first name
MEETING_MAIL_TO_CAP = 80
MEETING_MAIL_SUBJECT_CAP = 120
MEETING_MAIL_BODY_CAP = 500
MEETING_MARKERS_CAP = 16
MEETING_NOTES_CAP = 6                              # notes of each kind the frame shows
MEETING_NOTE_TEXT_CAP = 120
MEETING_OVERVIEW_CAP = 900
MEETING_ITEM_CAP = 140                             # a decided or open item
MEETING_ACTIONS_CAP = 6
MEETING_ACTION_CAP = 80
MEETING_ACTION_META_CAP = 60
MEETING_RECENT_CAP = 6
MEETING_ROW_TAGS_CAP = 5
MEETING_TAG_CAP = 24
MEETING_DATE_CAP = 16
MEETING_ACTS_CAP = len(MEETING_ACTS)
MEETING_LAG_MAX = 60_000
MEETING_MS_MAX = 600_000
MEETING_VERSION_MAX = 99_999
MEETING_MINUTES_MAX = 1_440
REQUEST_KINDS = ("ready", "layout", "focus", "open", "close", "pin", "bring_back", "go_approvals",
                 "clear", "restore", "show_new", "reading", "focus_out", "landed", "big", "go", "chrome", "hold",
                 "retry", "briefing", "todo", "setting", "code", "meeting", "send_these", "go_item",
                 "later", "schedule", "next_undo", "keep_block", "week", "hackathon", "review", "followup")
_ID_KINDS = frozenset({"focus", "open", "close", "bring_back", "go_approvals", "send_these"})
_BARE_KINDS = frozenset({"clear", "restore", "show_new"})     # a payload of no field at all
_ID = re.compile(r"[A-Za-z0-9_-]{1,%d}" % ID_CAP)
_TODO_KEY = re.compile(r"[A-Za-z0-9_-]{1,%d}" % TODO_KEY_CAP)
_NOTION_KEY = re.compile(r"nt-[0-9a-f]{32}")      # a Notion row's key (todo_notion.KEY_PREFIX): exactly this, or not a key
FOLLOWUP_REF_LEN = 16                             # followups.row_id_of's characters
_FOLLOWUP_REF = re.compile(r"[0-9a-f]{%d}" % FOLLOWUP_REF_LEN)
_BASE64 = re.compile(r"[A-Za-z0-9+/]*={0,2}")
_JPEG = b"\xff\xd8\xff"
# A number's words as board.ask_frames writes them ("3,400", "0.25", "−4"; a chart's value also "3.4k") and a maths name.
_NUMBER_TEXT = re.compile(r"−?(?:0|[1-9][0-9]{0,2}(?:,[0-9]{3})*)(?:\.[0-9]+)?")
_VALUE_TEXT = re.compile(r"−?(?:0|[1-9][0-9]{0,2}(?:,[0-9]{3})*)(?:\.[0-9]+)?[kMBT]?")
_FIGURE_TEXT = re.compile(r"[+\-−]?[$€£]?[0-9][0-9,.]*[kMBT%]?")     # a big number's figure ("+500", "−1.2k")
_MATHS_NAME = re.compile(r"[A-Za-zΑ-ΡΣ-Ωα-ω]{1,%d}" % NAME_LETTERS)

# Reason words (a log line may carry them; never a value).
R_SHAPE = "shape"                # not a dict / not the right type of field
R_FIELD = "field"                # a field the type does not have, or one it needs is missing
R_TYPE = "type"                  # an unknown message type
R_KIND = "kind"                  # an unknown frame kind / request kind
R_ID = "id"                      # not an id, or not a frame the app sent
R_TOO_LONG = "too_long"          # a string over its cap
R_SIZE = "size"                  # the JSON over MESSAGE_CAP / the payload over PAYLOAD_CAP
R_PICTURE = "picture"            # not one JPEG data: URL within the caps
R_JSON = "json"                  # a payload that is not plain JSON
R_FULL = "full"                  # a new frame past MAX_FRAMES


class Refused(ValueError):
    """A message or request that does not pass; ``reason`` is one of the R_* words."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Checked:
    """A message that passed: its type, the JSON text the page gets, the frame id it is about ("" = none) and the group
    it names ("" = none: a frame without a group; a group, remove_group or reveal message's own)."""

    type: str
    text: str
    frame_id: str = ""
    group_id: str = ""

    def __repr__(self) -> str:   # never the text
        return f"Checked(type={self.type!r}, bytes={len(self.text)}, id={self.frame_id!r}, group={self.group_id!r})"


@dataclass(frozen=True)
class Request:
    """A request of the page that passed. ``places``: a layout's (id, top, height) per frame, in the view's px;
    ``pointer`` / ``focused``: a reading request's flags; ``to``: where focus_out sends the keyboard focus; ``step``:
    a landed or big request's step."""

    kind: str
    frame_id: str = ""
    on: bool = False
    places: tuple[tuple[str, int, int], ...] = ()
    scrolling: bool = False
    pointer: bool = False
    focused: bool = False
    to: str = ""
    step: str = ""
    width: int = 0                                   # chrome: the view's width the page measured (px) ...
    bar: int = 0                                     # ... its top band's height ...
    holes: tuple[tuple[int, int, int, int], ...] = ()     # ... its own controls' boxes there ...
    maximize: tuple[int, ...] = ()                   # ... and the maximise button's box (() none)
    row: int = 0                                     # briefing: the row of the frame its button is on ...
    act: str = ""                                    # ... the button's word (BRIEFING_ACTS) ...
    token: str = ""                                  # ... and the row's token as the page had it (go_item: the row's Go token)
    key: str = ""                                    # todo: the row's key as the page had it (``on``: ticked or not);
                                                     # setting: a button's word or "tick:<n>" (``on``: ticked or not);
                                                     # code: a button's word or "pick:<candidate key>"
    ask: str = ""                                    # code: the id of the card an allow or deny answers
    card: str = ""                                   # meeting: the id of the card a press is about ("" for a bare key);
                                                     # meeting: key is a button's word, a card's key (MEETING_CARD_KEYS)
                                                     # or "open:<meeting id>"
    why: str = field(default="", repr=False)         # meeting: the owner's reason with a not_this ("" none; never in a repr)
    ref: str = ""                                    # later / schedule: the NEXT UP row's ref as the frame had it
    when: str = ""                                   # later: a choice of LATER_WORDS ("" none) ...
    at: str = ""                                     # ... or a picker time ("YYYY-MM-DDTHH:MM"; also schedule's) ("" none)
    slot: int = -1                                   # schedule: the index of an offered slot (-1 none)
    refs: tuple[str, ...] = ()                       # keep_block: the refs of the suggested blocks kept


def kind_word(kind: Any) -> str:
    """What a log line may say a request was: its kind when it is on the list, else "unknown"."""
    return kind if isinstance(kind, str) and kind in REQUEST_KINDS else "unknown"


def units(text: str) -> int:
    """The length of ``text`` as the page counts it (JavaScript's String length: UTF-16 code units; a character outside
    the Basic Multilingual Plane counts two)."""
    return len(text) + sum(1 for char in text if ord(char) > 0xFFFF)


def is_todo_key(value: Any) -> bool:
    """A to-do row's key: 1 to TODO_KEY_CAP letters, digits, "-" or "_" (the builder's caller gives it); one that begins
    "nt-" is a Notion row's: "nt-" and exactly 32 lowercase hex characters."""
    return type(value) is str and _TODO_KEY.fullmatch(value) is not None and (
        not value.startswith("nt-") or _NOTION_KEY.fullmatch(value) is not None)


def is_frame_id(value: Any) -> bool:
    """A frame id: 1 to ID_CAP letters, digits, "-" or "_" (a builder's caller gives it; never the page's words)."""
    return type(value) is str and _ID.fullmatch(value) is not None


# --------------------------------------------------------------------------
# Fields
# --------------------------------------------------------------------------

def _fields(value: Any, allowed: Collection[str], required: Collection[str] = ()) -> dict[str, Any]:
    if type(value) is not dict:
        raise Refused(R_SHAPE)
    for key in value:
        if type(key) is not str or key not in allowed:
            raise Refused(R_FIELD)
    if any(key not in value for key in required):
        raise Refused(R_FIELD)
    return value


def _text(value: Any, cap: int) -> str:
    if type(value) is not str:
        raise Refused(R_SHAPE)
    if len(value) > cap or units(value) > cap:     # the first test first: a huge string is never walked
        raise Refused(R_TOO_LONG)
    return value


def _list(value: Any, cap: int) -> list[Any]:
    if type(value) is not list:
        raise Refused(R_SHAPE)
    if len(value) > cap:
        raise Refused(R_TOO_LONG)
    return value


def _number(value: Any, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:     # a bool is not a number here; nor is 1.0
        raise Refused(R_SHAPE)
    return value


def _flag(value: Any) -> bool:
    if type(value) is not bool:
        raise Refused(R_SHAPE)
    return value


def _choice(value: Any, choices: Collection[str]) -> str:
    if type(value) is not str or value not in choices:
        raise Refused(R_FIELD)
    return value


def _frame_id(value: Any) -> str:
    if type(value) is not str or not _ID.fullmatch(value):
        raise Refused(R_ID)
    return value


def _known_id(value: Any, known: Collection[str]) -> str:
    frame_id = _frame_id(value)
    if frame_id not in known:
        raise Refused(R_ID)
    return frame_id


# --------------------------------------------------------------------------
# The kinds: one body checker per kind (the page has one renderer per kind)
# --------------------------------------------------------------------------

def _rows(value: Any, row: Callable[[Any], dict[str, Any]]) -> list[dict[str, Any]]:
    return [row(item) for item in _list(value, ROWS_CAP)]


def _text_row(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("lead", "text", "meta"))
    return {"lead": _text(fields.get("lead", ""), META_CAP), "text": _text(fields.get("text", ""), TITLE_CAP),
            "meta": _text(fields.get("meta", ""), META_CAP)}


def _text_body(body: Any) -> dict[str, Any]:
    """The generic kind: a frame of plain text (title and meta are the frame's own), and rows of a lead, words and a
    meta when it has them (a research answer's sources, a web search's results: the host as words, never a link)."""
    fields = _fields(body, ("text", "rows"))
    clean: dict[str, Any] = {"text": _text(fields.get("text", ""), TEXT_CAP)}
    if "rows" in fields:
        clean["rows"] = _rows(fields["rows"], _text_row)
    return clean


def _tick(value: Any, first: int, last: int) -> dict[str, Any]:
    fields = _fields(value, ("at", "text"), ("at", "text"))
    return {"at": _number(fields["at"], first, last), "text": _text(fields["text"], TICK_CAP)}


def _span(value: Any, first: int, last: int) -> dict[str, Any]:
    fields = _fields(value, ("start", "end", "kind"), ("start", "end", "kind"))
    start = _number(fields["start"], first, last)
    return {"start": start, "end": _number(fields["end"], start, last), "kind": _choice(fields["kind"], SPAN_KINDS)}


def _calendar_row(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("time", "title", "meta", "state"))
    return {"time": _text(fields.get("time", ""), META_CAP), "title": _text(fields.get("title", ""), TITLE_CAP),
            "meta": _text(fields.get("meta", ""), META_CAP),
            "state": _choice(fields.get("state", ""), CALENDAR_STATES)}


def _strip_event(value: Any, first: int, last: int) -> dict[str, Any]:
    fields = _fields(value, ("start", "end", "title", "time", "lane", "state", "go"),
                     ("start", "end", "title", "time", "lane", "state"))
    start = _number(fields["start"], first, last)
    event = {"start": start, "end": _number(fields["end"], start, last), "title": _text(fields["title"], TITLE_CAP),
             "time": _text(fields["time"], META_CAP), "lane": _number(fields["lane"], 0, STRIP_LANES - 1),
             "state": _choice(fields["state"], STRIP_EVENT_STATES)}
    if "go" in fields:
        event["go"] = _go_token(fields["go"])
    return event


def _strip_block(value: Any, first: int, last: int) -> dict[str, Any]:
    fields = _fields(value, ("ref", "at", "start", "end", "title", "time", "lane", "state"),
                     ("ref", "at", "start", "end", "title", "time", "lane", "state"))
    start = _number(fields["start"], first, last)
    block = {"ref": _todo_key(fields["ref"]), "at": _moment(fields["at"]), "start": start,
             "end": _number(fields["end"], start, last), "title": _text(fields["title"], TITLE_CAP),
             "time": _text(fields["time"], META_CAP), "lane": _number(fields["lane"], 0, STRIP_LANES - 1),
             "state": _choice(fields["state"], STRIP_BLOCK_STATES)}
    if block["state"] == "suggest" and block["lane"] != 0:
        raise Refused(R_SHAPE)                      # a suggestion is never over anything: it has the first lane
    return block


def _strip(value: Any) -> dict[str, Any]:
    """The Today strip of the Now group's day frame (see the module doc): the hours it shows, the hour marks, the events
    and the blocks, each inside those hours; at most STRIP_KEEP_CAP blocks are suggested and each ref is one block's."""
    keys = ("day", "first", "last", "label", "now_min", "ticks", "events", "allday", "blocks")
    fields = _fields(value, keys, keys)
    day = _text(fields["day"], 10)
    if _DAY.fullmatch(day) is None:
        raise Refused(R_FIELD)
    first = _number(fields["first"], 0, DAY_MINUTES)
    last = _number(fields["last"], first + 1, DAY_MINUTES)
    now_min = fields["now_min"]
    if not (type(now_min) is int and (now_min == -1 or first <= now_min <= last)):
        raise Refused(R_SHAPE)
    blocks = [_strip_block(item, first, last) for item in _list(fields["blocks"], STRIP_BLOCKS_CAP)]
    refs = [block["ref"] for block in blocks]
    if len(set(refs)) != len(refs) or sum(1 for block in blocks if block["state"] == "suggest") > STRIP_KEEP_CAP:
        raise Refused(R_SHAPE)
    return {"day": day, "first": first, "last": last, "label": _choice(fields["label"], STRIP_LABELS), "now_min": now_min,
            "ticks": [_tick(item, first, last) for item in _list(fields["ticks"], STRIP_TICKS_CAP)],
            "events": [_strip_event(item, first, last) for item in _list(fields["events"], STRIP_EVENTS_CAP)],
            "allday": [_text(item, TITLE_CAP) for item in _list(fields["allday"], STRIP_ALLDAY_CAP)], "blocks": blocks}


def strip_refs(message: Any) -> tuple[str, ...]:
    """The refs of the blocks a checked calendar frame's Today strip suggests (what a keep_block press may name); () for any
    other frame."""
    if not isinstance(message, dict) or message.get("kind") != "calendar":
        return ()
    body = message.get("body")
    strip = body.get("strip") if isinstance(body, dict) else None
    blocks = strip.get("blocks") if isinstance(strip, dict) else None
    return tuple(block["ref"] for block in blocks or () if isinstance(block, dict) and block.get("state") == "suggest"
                 and isinstance(block.get("ref"), str))


def _calendar_body(body: Any) -> dict[str, Any]:
    """A day (its bar from the first to the last hour, the now tick, the now-line horizon, rows with time running down)
    or a week (rows only: one per day); the Now group's day frame may also carry the Today strip."""
    fields = _fields(body, ("first", "last", "now_min", "ticks", "spans", "now", "rows", "strip"))
    first = _number(fields.get("first", 0), 0, DAY_MINUTES)
    last = _number(fields.get("last", 0), first, DAY_MINUTES)
    ticks = [_tick(item, first, last) for item in _list(fields.get("ticks", []), TICKS_CAP)]
    spans = [_span(item, first, last) for item in _list(fields.get("spans", []), SPANS_CAP)]
    now_min = fields.get("now_min", -1)
    if not (type(now_min) is int and (now_min == -1 or (last > first and first <= now_min <= last))):
        raise Refused(R_SHAPE)
    if last == first and (ticks or spans):         # no bar: nothing on it
        raise Refused(R_SHAPE)
    clean = {"first": first, "last": last, "now_min": now_min, "ticks": ticks, "spans": spans,
             "now": _text(fields.get("now", ""), PILL_CAP), "rows": _rows(fields.get("rows", []), _calendar_row)}
    if "strip" in fields:
        clean["strip"] = _strip(fields["strip"])
    return clean


def _mail_thread_body(body: Any) -> dict[str, Any]:
    """A mail: who (600), when, and its plain text (the page clamps it to 3 lines with its style; never cut in the
    page's words). A reply that waits on Approvals is the frame's own "waits"."""
    fields = _fields(body, ("sender", "time", "text"))
    return {"sender": _text(fields.get("sender", ""), TITLE_CAP), "time": _text(fields.get("time", ""), META_CAP),
            "text": _text(fields.get("text", ""), TEXT_CAP)}


def _mail_row(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("sender", "time", "subject", "meta", "unread", "ref"))
    row = {"sender": _text(fields.get("sender", ""), TITLE_CAP), "time": _text(fields.get("time", ""), META_CAP),
           "subject": _text(fields.get("subject", ""), TITLE_CAP), "meta": _text(fields.get("meta", ""), META_CAP),
           "unread": _flag(fields.get("unread", False))}
    if "ref" in fields:
        row["ref"] = _followup_ref(fields["ref"])
    return row


def is_followup_ref(value: Any) -> bool:
    return type(value) is str and _FOLLOWUP_REF.fullmatch(value) is not None


def _followup_ref(value: Any) -> str:
    if type(value) is not str:
        raise Refused(R_SHAPE)
    if not is_followup_ref(value):
        raise Refused(R_ID)
    return value


def _mail_list_body(body: Any) -> dict[str, Any]:
    """Mails, one row each: an unread dot, the sender, the time at the right and the subject below."""
    fields = _fields(body, ("rows",))
    return {"rows": _rows(fields.get("rows", []), _mail_row)}


def _todo_key(value: Any) -> str:
    """A to-do row's key: 1 to TODO_KEY_CAP letters, digits, "-" or "_" (what a frame id is, with its own cap)."""
    if type(value) is not str:
        raise Refused(R_SHAPE)
    if not is_todo_key(value):
        raise Refused(R_ID)
    return value


def _go_token(value: Any) -> str:
    """A to-do row's Go token: "g" and 20 lowercase hex characters (the app holds the link, the page never has it)."""
    if type(value) is not str:
        raise Refused(R_SHAPE)
    if not GO_TOKEN_RE.fullmatch(value):
        raise Refused(R_FIELD)
    return value


def _todo_row(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("text", "meta", "state", "key", "unsaved", "summary", "go", "host", "acts", "act_token",
                             "ref", "slots", "back", "sched", "sched_wait"))
    state = _choice(fields.get("state", "open"), TODO_STATES)
    text = _text(fields.get("text", ""), TITLE_CAP)
    key = fields.get("key", "")
    if key != "":
        _todo_key(key)
        if state == "waits" or not text:     # a WAITS row and the "+N MORE" row have no box to press
            raise Refused(R_SHAPE)
    clean = {"text": text, "meta": _text(fields.get("meta", ""), META_CAP), "state": state, "key": key}
    if "unsaved" in fields:
        if not _flag(fields["unsaved"]) or state != "done" or key == "":   # only a done row with a box is "not saved"
            raise Refused(R_SHAPE)
        clean["unsaved"] = True
    if "summary" in fields:                  # one line under the words; only a row with words has one
        summary = _text(fields["summary"], SUMMARY_CAP)
        if not summary or not text:
            raise Refused(R_SHAPE)
        clean["summary"] = summary
    if "go" in fields:                       # a row with words that is not done has a Go (the app holds its link)
        if not text or state == "done":
            raise Refused(R_SHAPE)
        clean["go"] = _go_token(fields["go"])
    if "host" in fields:                     # the host a Go opens: only on a row that has a Go
        host = _text(fields["host"], BRIEFING_HOST_CAP)
        if not host or "go" not in clean:
            raise Refused(R_SHAPE)
        clean["host"] = host
    if "acts" in fields or "act_token" in fields:      # buttons of a briefing item: a row with words, not done, with its token
        acts = _briefing_acts(fields.get("acts", []), BRIEFING_ROW_ACTS, BRIEFING_ROW_ACTS_CAP)
        token = _briefing_token(fields.get("act_token", ""), empty=False)
        if not acts or not text or state == "done":
            raise Refused(R_SHAPE)
        clean["acts"], clean["act_token"] = acts, token
    later = [name for name in ("slots", "back", "sched", "sched_wait") if name in fields]
    if "ref" in fields or later:             # the NEXT UP frame's open rows: the name Later and Schedule are about
        ref = _todo_key(fields.get("ref", ""))
        if state != "open" or not text:
            raise Refused(R_SHAPE)
        clean["ref"] = ref
        if "slots" in fields:
            slots = _list(fields["slots"], SLOTS_CAP)
            if not slots:
                raise Refused(R_SHAPE)
            clean["slots"] = [_slot(item) for item in slots]
        if "back" in fields:
            if not _flag(fields["back"]):
                raise Refused(R_SHAPE)
            clean["back"] = True
        if "sched" in fields:
            sched = _text(fields["sched"], META_CAP)
            if not sched:
                raise Refused(R_SHAPE)
            clean["sched"] = sched
        if "sched_wait" in fields:
            if not _flag(fields["sched_wait"]) or "sched" not in clean:
                raise Refused(R_SHAPE)
            clean["sched_wait"] = True
    return clean


def _slot(value: Any) -> dict[str, Any]:
    """A free time the app offers a row's Schedule: when it starts (a picker time's shape) and its words."""
    fields = _fields(value, ("at", "text"), ("at", "text"))
    text = _text(fields["text"], META_CAP)
    if not text or type(fields["at"]) is not str or _MOMENT.fullmatch(fields["at"]) is None:
        raise Refused(R_SHAPE)
    return {"at": fields["at"], "text": text}


def _later_choice(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("word", "text"), ("word", "text"))
    text = _text(fields["text"], META_CAP)
    if not text:
        raise Refused(R_SHAPE)
    return {"word": _choice(fields["word"], LATER_WORDS), "text": text}


def _pick_day(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("day", "text", "from"), ("day", "text", "from"))
    text = _text(fields["text"], PICK_DAY_CAP)
    first = fields["from"]
    if (not text or type(fields["day"]) is not str or _DAY.fullmatch(fields["day"]) is None
            or type(first) is not str or _CLOCK.fullmatch(first) is None):
        raise Refused(R_SHAPE)
    minutes = int(first[:2]) * 60 + int(first[3:])
    if minutes % PICK_STEP_MIN or not PICK_FIRST_MIN <= minutes <= PICK_LAST_MIN:
        raise Refused(R_SHAPE)
    return {"day": fields["day"], "text": text, "from": first}


def _pick(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("days", "h24"), ("days", "h24"))
    days = _list(fields["days"], PICK_DAYS)
    if not days:
        raise Refused(R_SHAPE)
    return {"days": [_pick_day(item) for item in days], "h24": _flag(fields["h24"])}


def _todos_body(body: Any) -> dict[str, Any]:
    """To-dos: a box each; one that waits on the owner's OK an amber diamond and WAITS; a done one a check and DONE;
    an open or done one with a key is a box the owner can press (the "todo" request)."""
    fields = _fields(body, ("rows", "note", "later", "pick", "rest"))
    clean: dict[str, Any] = {"rows": _rows(fields.get("rows", []), _todo_row)}
    if "rest" in fields:                     # the rows past the board's own: only open big draws them
        rest = [_todo_row(item) for item in _list(fields["rest"], TODO_REST_CAP)]
        if not rest or any(not item["text"] for item in rest[:-1]):      # (a "+N MORE" row may only end it)
            raise Refused(R_SHAPE)
        clean["rest"] = rest
    note = _choice(fields.get("note", ""), TODO_NOTES)
    if note:
        clean["note"] = note
    if "later" in fields:                    # what a Later press may choose (the app offers these words only)
        later = [_later_choice(item) for item in _list(fields["later"], LATER_CAP)]
        if len({item["word"] for item in later}) != len(later):
            raise Refused(R_SHAPE)
        clean["later"] = later
    if "pick" in fields:
        clean["pick"] = _pick(fields["pick"])
    return clean


def _hack_row(value: Any) -> dict[str, Any]:
    keys = ("ref", "name", "org", "by", "summary", "apply", "details", "host")
    fields = _fields(value, keys, ("ref", "name", "org", "by"))
    name = _text(fields["name"], TITLE_CAP)
    if not name:
        raise Refused(R_SHAPE)
    clean = {"ref": _todo_key(fields["ref"]), "name": name, "org": _text(fields["org"], META_CAP),
             "by": _text(fields["by"], META_CAP)}
    if "summary" in fields:                  # only when there is one
        summary = _text(fields["summary"], HACK_SUMMARY_CAP)
        if not summary:
            raise Refused(R_SHAPE)
        clean["summary"] = summary
    for key in ("apply", "details"):         # the links stay in the app: a token each
        if key in fields:
            clean[key] = _go_token(fields[key])
    if "details" in clean and clean.get("apply") == clean["details"]:
        raise Refused(R_SHAPE)               # Details is only there when it goes somewhere Apply does not
    if "host" in fields:
        host = _text(fields["host"], BRIEFING_HOST_CAP)
        if not host or "apply" not in clean:
            raise Refused(R_SHAPE)
        clean["host"] = host
    return clean


def _hackathons_body(body: Any) -> dict[str, Any]:
    """The Hackathons frame: 1 to HACK_CAP cards of an open hackathon each, and the Later popover's words (the NEXT UP frame's)."""
    fields = _fields(body, ("rows", "later", "pick"), ("rows", "later", "pick"))
    rows = [_hack_row(item) for item in _list(fields["rows"], HACK_CAP)]
    if not rows or len({row["ref"] for row in rows}) != len(rows):
        raise Refused(R_SHAPE)
    later = [_later_choice(item) for item in _list(fields["later"], LATER_CAP)]
    if len({item["word"] for item in later}) != len(later):
        raise Refused(R_SHAPE)
    return {"rows": rows, "later": later, "pick": _pick(fields["pick"])}


def hackathon_refs(message: Any) -> tuple[str, ...]:
    """The refs of a checked Hackathons frame's cards (what a Later or Not for me press may be about); () for any other frame."""
    if not isinstance(message, dict) or message.get("kind") != "hackathons":
        return ()
    body = message.get("body")
    rows = body.get("rows") if isinstance(body, dict) else None
    return tuple(row["ref"] for row in rows or () if isinstance(row, dict) and isinstance(row.get("ref"), str))


def _review_stat(value: Any) -> dict[str, Any]:
    keys = ("key", "figure", "unit", "note", "bars", "lines")
    fields = _fields(value, keys, keys)
    figure = _text(fields["figure"], REVIEW_FIGURE_CAP)
    note = _text(fields["note"], REVIEW_NOTE_CAP)
    bars = []
    for item in _list(fields["bars"], REVIEW_BARS_CAP):
        part = _fields(item, ("name", "text", "pct"), ("name", "text", "pct"))
        name = _text(part["name"], META_CAP)
        if not name:
            raise Refused(R_SHAPE)
        bars.append({"name": name, "text": _text(part["text"], REVIEW_UNIT_CAP), "pct": _number(part["pct"], 0, 100)})
    lines = []
    for item in _list(fields["lines"], REVIEW_LINES_CAP):
        part = _fields(item, ("n", "text"), ("n", "text"))
        text = _text(part["text"], META_CAP)
        if not text:
            raise Refused(R_SHAPE)
        lines.append({"n": _text(part["n"], REVIEW_FIGURE_CAP), "text": text})
    if not figure and (bars or lines or not note):       # a number that could not be read says why, in a note, and shows nothing else
        raise Refused(R_SHAPE)
    return {"key": _choice(fields["key"], REVIEW_STATS), "figure": figure, "unit": _text(fields["unit"], REVIEW_UNIT_CAP),
            "note": note, "bars": bars, "lines": lines}


def _review_row(value: Any) -> dict[str, Any]:
    """A slipped to-do of the review frame: a NEXT UP row's fields (ref, words, meta "Was Fri", summary, Go and its host, free times,
    the block already asked for) with no box (the review never ticks), no briefing buttons and no key, and its own ``career`` mark and
    ``later`` (words of the Monday it was carried to)."""
    if type(value) is not dict:
        raise Refused(R_SHAPE)
    plain = {key: item for key, item in value.items() if key not in ("career", "later")}
    if any(key in plain for key in ("key", "unsaved", "acts", "act_token", "back")):
        raise Refused(R_FIELD)
    clean = _todo_row(plain)
    if "ref" not in clean or not clean["text"]:
        raise Refused(R_SHAPE)
    del clean["key"]                           # (a to-do's tick key: this row has no box)
    if "career" in value:
        if not _flag(value["career"]):
            raise Refused(R_SHAPE)
        clean["career"] = True
    if "later" in value:                       # carried: its words ("Mon 9 AM"); it has no Schedule or free times then
        later = _text(value["later"], META_CAP)
        if not later or "slots" in clean or "sched" in clean:
            raise Refused(R_SHAPE)
        clean["later"] = later
    return clean


def _review_block(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("ref", "text", "when", "state"), ("ref", "text", "when", "state"))
    text = _text(fields["text"], TITLE_CAP)
    if not text:
        raise Refused(R_SHAPE)
    return {"ref": _todo_key(fields["ref"]), "text": text, "when": _text(fields["when"], META_CAP),
            "state": _choice(fields["state"], REVIEW_BLOCK_STATES)}


def _review_body(body: Any) -> dict[str, Any]:
    """The weekly review frame (weekly review part 3; board.frames.from_review builds it from weekly_review.Review): the stat strip
    (the four numbers, each in its own words; a number that could not be read says so in its note), the slipped list (rows, how many
    more, a note, the picker's days for Schedule) and next week (lines, up to REVIEW_BLOCKS_CAP suggested blocks). Every key present."""
    fields = _fields(body, ("stats", "slipped", "next"), ("stats", "slipped", "next"))
    stats = [_review_stat(item) for item in _list(fields["stats"], len(REVIEW_STATS))]
    if [stat["key"] for stat in stats] != list(REVIEW_STATS):
        raise Refused(R_SHAPE)
    slipped = _fields(fields["slipped"], ("rows", "more", "note", "pick"), ("rows", "more", "note"))
    rows = [_review_row(item) for item in _list(slipped["rows"], REVIEW_SLIPPED_CAP)]
    if len({row["ref"] for row in rows}) != len(rows):
        raise Refused(R_SHAPE)
    clean_slipped: dict[str, Any] = {"rows": rows, "more": _number(slipped["more"], 0, 999),
                                     "note": _text(slipped["note"], REVIEW_NOTE_CAP)}
    if "pick" in slipped:
        clean_slipped["pick"] = _pick(slipped["pick"])
    ahead = _fields(fields["next"], ("note", "lines", "blocks"), ("note", "lines", "blocks"))
    lines = []
    for item in _list(ahead["lines"], REVIEW_LINES_CAP):
        part = _fields(item, ("n", "text"), ("n", "text"))
        text = _text(part["text"], META_CAP)
        if not text:
            raise Refused(R_SHAPE)
        lines.append({"n": _text(part["n"], REVIEW_FIGURE_CAP), "text": text})
    blocks = [_review_block(item) for item in _list(ahead["blocks"], REVIEW_BLOCKS_CAP)]
    if len({block["ref"] for block in blocks}) != len(blocks):
        raise Refused(R_SHAPE)
    return {"stats": stats, "slipped": clean_slipped,
            "next": {"note": _text(ahead["note"], REVIEW_NOTE_CAP), "lines": lines, "blocks": blocks}}


def review_refs(message: Any) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(the refs of a checked review frame's slipped rows that Carry may name, the refs of the next week blocks that Keep may name -
    those still "suggest"); ((), ()) for any other frame."""
    if not isinstance(message, dict) or message.get("kind") != "review":
        return (), ()
    body = message.get("body")
    if not isinstance(body, dict):
        return (), ()
    slipped = body.get("slipped")
    rows = slipped.get("rows") if isinstance(slipped, dict) else None
    ahead = body.get("next")
    blocks = ahead.get("blocks") if isinstance(ahead, dict) else None
    return (tuple(row["ref"] for row in rows or () if isinstance(row, dict) and isinstance(row.get("ref"), str)
                  and "later" not in row),
            tuple(block["ref"] for block in blocks or () if isinstance(block, dict) and block.get("state") == "suggest"
                  and isinstance(block.get("ref"), str)))


def _capture_row(value: Any) -> dict[str, Any]:
    keys = ("text", "meta", "state", "detail")
    fields = _fields(value, keys, keys)
    state = _choice(fields["state"], CAPTURE_STATES)
    detail = _text(fields["detail"], WORDS_CAP)
    text = _text(fields["text"], TITLE_CAP)
    if detail and not text:
        raise Refused(R_SHAPE)
    return {"text": text, "meta": _text(fields["meta"], META_CAP), "state": state, "detail": detail}


def _capture_body(body: Any) -> dict[str, Any]:
    """What a capture found (build plan item 3): a row per item with its state, a can't-add row's reason, the note."""
    fields = _fields(body, ("rows", "note"), ("rows", "note"))
    return {"rows": _rows(fields["rows"], _capture_row), "note": _text(fields["note"], WORDS_CAP)}


def _picture_body(body: Any) -> dict[str, Any]:
    """A page picture: its caption (the host, as words) under the JPEG of its own picture message; it never navigates."""
    fields = _fields(body, ("caption",))
    return {"caption": _text(fields.get("caption", ""), TITLE_CAP)}


# Part 6, Ask's typed frames (board.ask_frames builds them from the model's own, already checked): every key present,
# every list non-empty and within its cap, every number finite and within the board's range, never a boolean.

def _some(value: Any, cap: int) -> list[Any]:
    found = _list(value, cap)
    if not found:
        raise Refused(R_SHAPE)
    return found


def _value(value: Any) -> int | float:
    """A finite number of the board's range (an int is compared as it is: a huge one is never made a float)."""
    if type(value) is int:
        if -NUMBER_LIMIT < value < NUMBER_LIMIT:
            return value
    elif type(value) is float and math.isfinite(value) and abs(value) < NUMBER_LIMIT:
        return value
    raise Refused(R_SHAPE)


def _pattern(value: Any, cap: int, pattern: re.Pattern[str]) -> str:
    text = _text(value, cap)
    if not pattern.fullmatch(text):
        raise Refused(R_SHAPE)
    return text


_MARK_KEYS = ("marks", "later", "pick")


def _mark(value: Any, count: int) -> dict[str, Any]:
    """One mark of a table's row or a timeline's node that is an open NEXT UP row (the "Next up" plan, part 7): ``at`` its place, and
    the row's own buttons as a NEXT UP row has them - a Go token (and the host it opens), and a ref with the free times, the block's
    mark: what Later and Schedule are about. Never a link, a name or a time of the page's own."""
    fields = _fields(value, ("at", "ref", "go", "host", "slots", "sched", "sched_wait"), ("at",))
    clean: dict[str, Any] = {"at": _number(fields["at"], 0, count - 1)}
    if "ref" not in fields and "go" not in fields:
        raise Refused(R_SHAPE)                       # a mark with no button is none
    if "ref" in fields:
        clean["ref"] = _todo_key(fields["ref"])
    elif any(key in fields for key in ("slots", "sched", "sched_wait")):
        raise Refused(R_SHAPE)                       # free times and a block's mark are about a ref
    if "go" in fields:
        clean["go"] = _go_token(fields["go"])
    if "host" in fields:
        host = _text(fields["host"], BRIEFING_HOST_CAP)
        if not host or "go" not in clean:
            raise Refused(R_SHAPE)
        clean["host"] = host
    if "slots" in fields:
        slots = _list(fields["slots"], SLOTS_CAP)
        if not slots:
            raise Refused(R_SHAPE)
        clean["slots"] = [_slot(item) for item in slots]
    if "sched" in fields:
        sched = _text(fields["sched"], META_CAP)
        if not sched:
            raise Refused(R_SHAPE)
        clean["sched"] = sched
    if "sched_wait" in fields:
        if not _flag(fields["sched_wait"]) or "sched" not in clean:
            raise Refused(R_SHAPE)
        clean["sched_wait"] = True
    return clean


def _marks(fields: dict[str, Any], count: int) -> dict[str, Any]:
    """The optional "marks" of a table or a timeline: each place at most once, each ref at most once, and with a ref in any of them the
    Later popover's "later" and "pick" (the NEXT UP frame's words); with none of them neither."""
    if "marks" not in fields:
        if "later" in fields or "pick" in fields:
            raise Refused(R_SHAPE)
        return {}
    marks = [_mark(item, count) for item in _list(fields["marks"], count)]
    refs = [mark["ref"] for mark in marks if "ref" in mark]
    if not marks or len({mark["at"] for mark in marks}) != len(marks) or len(set(refs)) != len(refs):
        raise Refused(R_SHAPE)
    clean: dict[str, Any] = {"marks": marks}
    if refs:
        if "later" not in fields or "pick" not in fields:
            raise Refused(R_FIELD)
        later = [_later_choice(item) for item in _list(fields["later"], LATER_CAP)]
        if len({item["word"] for item in later}) != len(later):
            raise Refused(R_SHAPE)
        clean["later"], clean["pick"] = later, _pick(fields["pick"])
    elif "later" in fields or "pick" in fields:
        raise Refused(R_SHAPE)
    return clean


def _table_body(body: Any) -> dict[str, Any]:
    """A table: Mono caps headers, rows of cells (every row as many as there are headers: words, a number's words
    included), the changed row (-1 none) and its words, a unit (the meta) and a source footer. Never paired."""
    keys = ("columns", "rows", "unit", "changed", "change", "source")
    fields = _fields(body, keys + _MARK_KEYS, keys)
    columns = [_text(item, COLUMN_CAP) for item in _some(fields["columns"], TABLE_COLUMNS_CAP)]
    rows = []
    for row in _some(fields["rows"], TABLE_ROWS_CAP):
        cells = [_text(cell, CELL_CAP) for cell in _list(row, TABLE_COLUMNS_CAP)]
        if len(cells) != len(columns):
            raise Refused(R_SHAPE)
        rows.append(cells)
    return {"columns": columns, "rows": rows, "unit": _text(fields["unit"], UNIT_CAP),
            "changed": _number(fields["changed"], -1, len(rows) - 1), "change": _text(fields["change"], CHANGE_CAP),
            "source": _text(fields["source"], SOURCE_CAP), **_marks(fields, len(rows))}


def _chart_bar(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("label", "value", "text"), ("label", "value", "text"))
    return {"label": _text(fields["label"], LABEL_CAP), "value": _value(fields["value"]),
            "text": _pattern(fields["text"], NUMBER_TEXT_CAP, _VALUE_TEXT)}


def _chart_body(body: Any) -> dict[str, Any]:
    """Bars (a label, a value and its words), the changed bar (-1 none) with its old value (the ghost tick; null none)
    and its delta line, and a unit (the meta)."""
    keys = ("bars", "unit", "changed", "was", "change")
    fields = _fields(body, keys, keys)
    bars = [_chart_bar(item) for item in _some(fields["bars"], BARS_CAP)]
    changed = _number(fields["changed"], -1, len(bars) - 1)
    was = fields["was"]
    if was is not None:
        was = _value(was)
        if changed < 0:
            raise Refused(R_SHAPE)
    return {"bars": bars, "unit": _text(fields["unit"], UNIT_CAP), "changed": changed, "was": was,
            "change": _text(fields["change"], CHANGE_CAP)}


def _node(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("when", "words", "state"), ("when", "words", "state"))
    return {"when": _text(fields["when"], WHEN_CAP), "words": _text(fields["words"], NODE_WORDS_CAP),
            "state": _choice(fields["state"], NODE_STATES)}


def _timeline_body(body: Any) -> dict[str, Any]:
    """Nodes (when, words, and done / next / due / "" - the state's word is its non-colour cue) and where the TODAY
    marker stands: before that node, 0 to the number of nodes (-1 none)."""
    fields = _fields(body, ("nodes", "today") + _MARK_KEYS, ("nodes", "today"))
    nodes = [_node(item) for item in _some(fields["nodes"], NODES_CAP)]
    return {"nodes": nodes, "today": _number(fields["today"], -1, len(nodes)), **_marks(fields, len(nodes))}


def _expr(value: Any, depth: int, budget: list[int]) -> list[Any]:
    """One checked maths expression: ["num", words], ["name", letters] or [op, expression, ...] (MATHS_OPS and their
    arguments); at most MATHS_DEPTH levels, and the frame's MATHS_NODES nodes counted in ``budget``."""
    if depth > MATHS_DEPTH:
        raise Refused(R_SHAPE)
    budget[0] -= 1
    if budget[0] < 0:
        raise Refused(R_TOO_LONG)
    if type(value) is not list or not value or type(value[0]) is not str:
        raise Refused(R_SHAPE)
    head = value[0]
    if head in ("num", "name"):
        if len(value) != 2:
            raise Refused(R_SHAPE)
        if head == "num":
            return ["num", _pattern(value[1], NUMBER_TEXT_CAP, _NUMBER_TEXT)]
        return ["name", _pattern(value[1], NAME_LETTERS, _MATHS_NAME)]
    arity = MATHS_OPS.get(head)
    if arity is None or not arity[0] <= len(value) - 1 <= arity[1]:
        raise Refused(R_SHAPE)
    return [head, *(_expr(item, depth + 1, budget) for item in value[1:])]


def _step(value: Any, budget: list[int]) -> dict[str, Any]:
    fields = _fields(value, ("name", "expr"), ("name", "expr"))
    return {"name": _text(fields["name"], STEP_NAME_CAP), "expr": _expr(fields["expr"], 1, budget)}


def _maths_body(body: Any) -> dict[str, Any]:
    """Numbered steps (a name and an expression) and the answer (boxed): expressions from the restricted tree only."""
    fields = _fields(body, ("steps", "answer"), ("steps", "answer"))
    budget = [MATHS_NODES]
    steps = [_step(item, budget) for item in _some(fields["steps"], STEPS_CAP)]
    return {"steps": steps, "answer": _step(fields["answer"], budget)}


def _number_body(body: Any) -> dict[str, Any]:
    """A big number (the canvas, part 2; the app builds it from a chart's or a table's change): the figure - a signed
    number's words -, what it was and is, and where it comes from. Every key present."""
    keys = ("figure", "text", "source")
    fields = _fields(body, keys, keys)
    return {"figure": _pattern(fields["figure"], NUMBER_TEXT_CAP, _FIGURE_TEXT),
            "text": _text(fields["text"], CHANGE_CAP), "source": _text(fields["source"], SOURCE_CAP)}


def _approval_row(value: Any) -> dict[str, Any]:
    keys = ("kind", "title")
    fields = _fields(value, keys, keys)
    return {"kind": _text(fields["kind"], META_CAP), "title": _text(fields["title"], TITLE_CAP)}


def _approvals_body(body: Any) -> dict[str, Any]:
    """The "waits for your OK" frame (the canvas, part 3): how many cards wait (at least one, and at least its rows)
    and the first few, each its kind label and title. Every key present."""
    keys = ("count", "rows")
    fields = _fields(body, keys + ("send",), keys)
    rows = [_approval_row(item) for item in _list(fields["rows"], ROWS_CAP)]
    count = _number(fields["count"], max(1, len(rows)), APPROVALS_MAX)
    found = {"count": count, "rows": rows}
    if "send" in fields:                               # "Send these N": 2 or more, never more than what waits
        found["send"] = _number(fields["send"], 2, count)
    return found


def _agent_row(value: Any) -> dict[str, Any]:
    keys = ("name", "state", "last", "came", "next", "waits")
    fields = _fields(value, keys, keys)
    return {"name": _text(fields["name"], TITLE_CAP), "state": _choice(fields["state"], AGENT_STATES),
            "last": _text(fields["last"], WHEN_CAP), "came": _number(fields["came"], -1, RESTING_COUNT_MAX),
            "next": _text(fields["next"], WHEN_CAP), "waits": _number(fields["waits"], 0, RESTING_COUNT_MAX)}


def _agents_body(body: Any) -> dict[str, Any]:
    """The Agents frame (the canvas, part 3): one row per standing agent (1 to ROWS_CAP), the agents past them, and how
    many of their proposals wait in all. Every key present."""
    keys = ("rows", "more", "waits")
    fields = _fields(body, keys, keys)
    rows = [_agent_row(item) for item in _some(fields["rows"], ROWS_CAP)]
    return {"rows": rows, "more": _number(fields["more"], 0, RESTING_COUNT_MAX),
            "waits": _number(fields["waits"], min(RESTING_COUNT_MAX, sum(row["waits"] for row in rows)),
                             RESTING_COUNT_MAX)}


def _briefing_acts(value: Any, allowed: Collection[str], cap: int) -> list[str]:
    acts = [_choice(item, allowed) for item in _list(value, cap)]
    if len(set(acts)) != len(acts):
        raise Refused(R_SHAPE)
    return acts


def _briefing_token(value: Any, *, empty: bool) -> str:
    """A row's token: BRIEFING_TOKEN_LEN lowercase hex characters ("" too when ``empty``)."""
    if type(value) is not str:
        raise Refused(R_SHAPE)
    if value == "" and empty:
        return value
    if not BRIEFING_TOKEN_RE.fullmatch(value):
        raise Refused(R_FIELD)
    return value


def _briefing_row(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("chip", "due", "title", "text", "lines", "acts", "waits", "token", "host"), ("title",))
    return {"chip": _text(fields.get("chip", ""), META_CAP), "due": _text(fields.get("due", ""), META_CAP),
            "title": _text(fields["title"], BRIEFING_TITLE_CAP),
            "text": _text(fields.get("text", ""), BRIEFING_TEXT_CAP),
            "lines": [_text(line, BRIEFING_LINE_CAP) for line in _list(fields.get("lines", []), BRIEFING_LINES_CAP)],
            "acts": _briefing_acts(fields.get("acts", []), BRIEFING_ROW_ACTS, BRIEFING_ROW_ACTS_CAP),
            "waits": _flag(fields.get("waits", False)),
            "token": _briefing_token(fields.get("token", ""), empty=True),
            "host": _text(fields.get("host", ""), BRIEFING_HOST_CAP)}


def _briefing_body(body: Any) -> dict[str, Any]:
    fields = _fields(body, ("style", "rows", "foot"), ("style", "rows"))
    return {"style": _choice(fields["style"], BRIEFING_STYLES),
            "rows": [_briefing_row(item) for item in _some(fields["rows"], ROWS_CAP)],
            "foot": _briefing_acts(fields.get("foot", []), BRIEFING_FOOT_ACTS, 2)}


def _setting_row(value: Any) -> dict[str, Any]:
    keys = ("n", "what", "from", "to", "state", "why")
    fields = _fields(value, keys, keys)
    state = _choice(fields["state"], SETTING_ROW_STATES)
    number = _number(fields["n"], 0, SETTING_N_MAX)
    if number and state not in ("ticked", "unticked"):      # only a box can be pressed
        raise Refused(R_SHAPE)
    what = _text(fields["what"], WORDS_CAP if state == "step" else SETTING_WORDS_CAP)     # a step is a sentence
    if not what:
        raise Refused(R_SHAPE)
    return {"n": number, "what": what, "from": _text(fields["from"], SETTING_WORDS_CAP),
            "to": _text(fields["to"], SETTING_WORDS_CAP), "state": state, "why": _text(fields["why"], WORDS_CAP)}


def _setting_act(value: Any) -> dict[str, Any]:
    keys = ("key", "words", "style", "disabled")
    fields = _fields(value, keys, keys)
    words = _text(fields["words"], SETTING_ACT_CAP)
    if not words:
        raise Refused(R_SHAPE)
    return {"key": _choice(fields["key"], SETTING_ACTS), "words": words,
            "style": _choice(fields["style"], SETTING_STYLES), "disabled": _flag(fields["disabled"])}


def _settings_body(body: Any) -> dict[str, Any]:
    """The settings card (see the module doc): its state, its lead, up to ROWS_CAP rows (the numbers of the ones with a
    box each once), its note and up to SETTING_ACTS_CAP buttons (each key once). Every key present."""
    keys = ("state", "lead", "rows", "note", "acts")
    fields = _fields(body, keys, keys)
    rows = [_setting_row(item) for item in _list(fields["rows"], ROWS_CAP)]
    numbers = [row["n"] for row in rows if row["n"]]
    acts = [_setting_act(item) for item in _list(fields["acts"], SETTING_ACTS_CAP)]
    if len(set(numbers)) != len(numbers) or len({act["key"] for act in acts}) != len(acts):
        raise Refused(R_SHAPE)
    return {"state": _choice(fields["state"], SETTING_STATES), "lead": _text(fields["lead"], TEXT_CAP), "rows": rows,
            "note": _text(fields["note"], TEXT_CAP), "acts": acts}


def _code_id(value: Any) -> str:
    """A card's or a candidate's id: 1 to ID_CAP letters, digits, "-" or "_"."""
    if type(value) is not str or not _ID.fullmatch(value):
        raise Refused(R_ID)
    return value


def _code_log_row(value: Any) -> dict[str, Any]:
    keys = ("verb", "text", "agent", "tone")
    fields = _fields(value, keys, keys)
    return {"verb": _choice(fields["verb"], CODE_VERBS), "text": _text(fields["text"], CODE_LINE_CAP),
            "agent": _choice(fields["agent"], CODE_AGENTS), "tone": _choice(fields["tone"], CODE_TONES)}


def _code_file(value: Any) -> dict[str, Any]:
    keys = ("name", "added", "removed", "new")
    fields = _fields(value, keys, keys)
    name = _text(fields["name"], CODE_PATH_CAP)
    if not name:
        raise Refused(R_SHAPE)
    return {"name": name, "added": _number(fields["added"], 0, CODE_COUNT_MAX),
            "removed": _number(fields["removed"], 0, CODE_COUNT_MAX), "new": _flag(fields["new"])}


def _code_diff(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("file", "lines"), ("file", "lines"))
    lines = []
    for item in _list(fields["lines"], CODE_DIFF_CAP):
        line = _fields(item, ("sign", "text"), ("sign", "text"))
        lines.append({"sign": _choice(line["sign"], ("+", "-")), "text": _text(line["text"], CODE_LINE_CAP)})
    return {"file": _text(fields["file"], CODE_PATH_CAP), "lines": lines}


def _code_ask(value: Any) -> dict[str, Any]:
    keys = ("id", "what", "detail", "changes", "reason", "kind", "agent")
    fields = _fields(value, keys, keys)
    what = _text(fields["what"], TITLE_CAP)
    if not what:
        raise Refused(R_SHAPE)
    return {"id": _code_id(fields["id"]), "what": what, "detail": _text(fields["detail"], CODE_DETAIL_CAP),
            "changes": _text(fields["changes"], WORDS_CAP), "reason": _text(fields["reason"], CODE_REASON_CAP),
            "kind": _choice(fields["kind"], CODE_ASK_KINDS), "agent": _choice(fields["agent"], CODE_AGENTS)}


def _code_end(value: Any) -> dict[str, Any]:
    keys = ("title", "summary", "tests", "ran", "passed", "failed", "branch", "git")
    fields = _fields(value, keys, keys)
    ran = _number(fields["ran"], 0, CODE_COUNT_MAX)
    passed = _number(fields["passed"], 0, CODE_COUNT_MAX)
    failed = _number(fields["failed"], 0, CODE_COUNT_MAX)
    tests = _choice(fields["tests"], CODE_TESTS)
    if passed > ran or failed > ran or (tests == "" and ran):
        raise Refused(R_SHAPE)
    return {"title": _text(fields["title"], TITLE_CAP), "summary": _text(fields["summary"], TEXT_CAP), "tests": tests,
            "ran": ran, "passed": passed, "failed": failed, "branch": _text(fields["branch"], CODE_PATH_CAP),
            "git": _flag(fields["git"])}


def _code_tag(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("words", "tone"), ("words", "tone"))
    words = _text(fields["words"], META_CAP)
    if not words:
        raise Refused(R_SHAPE)
    return {"words": words, "tone": _choice(fields["tone"], CODE_TAG_TONES)}


def _code_candidate(value: Any) -> dict[str, Any]:
    keys = ("key", "name", "where", "tags", "best")
    fields = _fields(value, keys, keys)
    name = _text(fields["name"], TITLE_CAP)
    if not name:
        raise Refused(R_SHAPE)
    return {"key": _code_id(fields["key"]), "name": name, "where": _text(fields["where"], CODE_PATH_CAP),
            "tags": [_code_tag(item) for item in _list(fields["tags"], CODE_TAGS_CAP)], "best": _flag(fields["best"])}


def _code_pick(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("question", "heard", "candidates"), ("question", "heard", "candidates"))
    candidates = [_code_candidate(item) for item in _some(fields["candidates"], CODE_CANDIDATES_CAP)]
    keys = [item["key"] for item in candidates]
    if len(set(keys)) != len(keys) or sum(1 for item in candidates if item["best"]) > 1:
        raise Refused(R_SHAPE)
    return {"question": _text(fields["question"], TITLE_CAP), "heard": _text(fields["heard"], WORDS_CAP),
            "candidates": candidates}


def _code_act(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("key", "disabled"), ("key", "disabled"))
    return {"key": _choice(fields["key"], CODE_ACTS), "disabled": _flag(fields["disabled"])}


def _code_body(body: Any) -> dict[str, Any]:
    """The CODE screen (see the module doc): every key present; the card only while it waits, the project question only
    while one is asked, the end card only once the job ended; the ring's five steps; each button's key once."""
    keys = ("state", "title", "project", "model", "ring", "blocks", "seconds", "turns", "max_turns", "asks",
            "files_total", "now", "log", "files", "diff", "ask", "end", "pick", "reason", "acts")
    fields = _fields(body, keys, keys)
    state = _choice(fields["state"], CODE_STATES)
    ring = _list(fields["ring"], CODE_STEPS)
    if len(ring) != CODE_STEPS:
        raise Refused(R_SHAPE)
    acts = [_code_act(item) for item in _list(fields["acts"], CODE_ACTS_CAP)]
    if len({act["key"] for act in acts}) != len(acts):
        raise Refused(R_SHAPE)
    if ((fields["ask"] is None) != (state != "waits") or (fields["pick"] is None) != (state != "pick")
            or (fields["end"] is None) != (state not in CODE_ENDED)):
        raise Refused(R_SHAPE)
    return {"state": state, "title": _text(fields["title"], TITLE_CAP), "project": _text(fields["project"], META_CAP),
            "model": _text(fields["model"], META_CAP), "ring": [_choice(item, CODE_RING) for item in ring],
            "blocks": _number(fields["blocks"], 0, CODE_BLOCKS),
            "seconds": _number(fields["seconds"], 0, TASK_SECONDS_MAX),
            "turns": _number(fields["turns"], 0, CODE_TURNS_MAX),
            "max_turns": _number(fields["max_turns"], 0, CODE_TURNS_MAX),
            "asks": _number(fields["asks"], 0, CODE_COUNT_MAX),
            "files_total": _number(fields["files_total"], 0, CODE_COUNT_MAX), "now": _text(fields["now"], CODE_NOW_CAP),
            "log": [_code_log_row(item) for item in _list(fields["log"], CODE_LOG_CAP)],
            "files": [_code_file(item) for item in _list(fields["files"], CODE_FILES_CAP)],
            "diff": _code_diff(fields["diff"]),
            "ask": None if fields["ask"] is None else _code_ask(fields["ask"]),
            "end": None if fields["end"] is None else _code_end(fields["end"]),
            "pick": None if fields["pick"] is None else _code_pick(fields["pick"]),
            "reason": _choice(fields["reason"], CODE_REASONS), "acts": acts}


def _meeting_id(value: Any, empty: bool = True) -> str:
    """A meeting's id: 1 to ID_CAP letters, digits, "-" or "_" ("" when none yet and ``empty``)."""
    if type(value) is str and value == "" and empty:
        return ""
    if type(value) is not str or not _ID.fullmatch(value):
        raise Refused(R_ID)
    return value


def _meeting_line(value: Any) -> dict[str, Any]:
    keys = ("n", "who", "text", "at", "flag", "partial")
    fields = _fields(value, keys, keys)
    return {"n": _number(fields["n"], 0, MEETING_LINE_N_MAX), "who": _choice(fields["who"], MEETING_WHO),
            "text": _text(fields["text"], MEETING_LINE_CAP), "at": _number(fields["at"], 0, TASK_SECONDS_MAX),
            "flag": _choice(fields["flag"], MEETING_FLAGS), "partial": _flag(fields["partial"])}


def _meeting_busy(value: Any, first: int, last: int) -> dict[str, Any]:
    fields = _fields(value, ("start", "end"), ("start", "end"))
    start = _number(fields["start"], first, last)
    return {"start": start, "end": _number(fields["end"], start, last)}


def _meeting_cal(value: Any) -> dict[str, Any]:
    """A calendar card's part: the day's words, its slot, the afternoon strip (``from`` to ``to``, minutes of the day, with
    the busy times on it), what it clashes with ("" when the owner is free then) and the invite tick (a guest's first name)."""
    keys = ("day", "start", "end", "from", "to", "busy", "clash", "guest", "invite")
    fields = _fields(value, keys, keys)
    first = _number(fields["from"], 0, DAY_MINUTES)
    last = _number(fields["to"], first + 1, DAY_MINUTES)
    start = _number(fields["start"], 0, DAY_MINUTES)
    end = _number(fields["end"], start, DAY_MINUTES)
    guest = _text(fields["guest"], MEETING_GUEST_CAP)
    invite = _flag(fields["invite"])
    if invite and not guest:
        raise Refused(R_SHAPE)                       # a tick that is on with nobody to invite
    return {"day": _text(fields["day"], WHEN_CAP), "start": start, "end": end, "from": first, "to": last,
            "busy": [_meeting_busy(item, first, last) for item in _list(fields["busy"], MEETING_BUSY_CAP)],
            "clash": _text(fields["clash"], TITLE_CAP), "guest": guest, "invite": invite}


def _meeting_mail(value: Any) -> dict[str, Any]:
    keys = ("to", "tag", "subject", "body", "name")
    fields = _fields(value, keys, keys)
    return {"to": _text(fields["to"], MEETING_MAIL_TO_CAP), "tag": _choice(fields["tag"], MEETING_MAIL_TAGS),
            "subject": _text(fields["subject"], MEETING_MAIL_SUBJECT_CAP),
            "body": _text(fields["body"], MEETING_MAIL_BODY_CAP), "name": _text(fields["name"], MEETING_GUEST_CAP)}


def _meeting_card(value: Any) -> dict[str, Any]:
    keys = ("id", "kind", "status", "title", "detail", "quote", "line", "at", "undo", "note", "cal", "mail")
    fields = _fields(value, keys, keys)
    kind = _choice(fields["kind"], MEETING_CARD_KINDS)
    cal, mail = fields["cal"], fields["mail"]
    if (cal is None) != (kind != "calendar") or (mail is None) != (kind != "email"):
        raise Refused(R_SHAPE)                       # a calendar card's strip and an email's letter come with their kind
    title = _text(fields["title"], TITLE_CAP)
    if not title:
        raise Refused(R_SHAPE)
    return {"id": _meeting_id(fields["id"], False), "kind": kind, "status": _choice(fields["status"], MEETING_STATUSES),
            "title": title, "detail": _text(fields["detail"], MEETING_DETAIL_CAP),
            "quote": _text(fields["quote"], MEETING_QUOTE_CAP), "line": _number(fields["line"], -1, MEETING_LINE_N_MAX),
            "at": _number(fields["at"], 0, TASK_SECONDS_MAX), "undo": _flag(fields["undo"]),
            "note": _text(fields["note"], MEETING_NOTE_CAP),
            "cal": None if cal is None else _meeting_cal(cal), "mail": None if mail is None else _meeting_mail(mail)}


def _meeting_marker(value: Any) -> dict[str, Any]:
    keys = ("at", "kind", "status")
    fields = _fields(value, keys, keys)
    return {"at": _number(fields["at"], 0, TASK_SECONDS_MAX), "kind": _choice(fields["kind"], MEETING_MARK_KINDS),
            "status": _choice(fields["status"], MEETING_MARK_STATUSES)}


def _meeting_words(value: Any, cap: int, size: int) -> list[str]:
    return [_text(item, cap) for item in _list(value, size)]


def _meeting_notes(value: Any) -> dict[str, Any]:
    keys = ("topics", "decided", "todos", "open", "upto", "version")
    fields = _fields(value, keys, keys)
    todos = []
    for item in _list(fields["todos"], MEETING_NOTES_CAP):
        todo = _fields(item, ("text", "kept"), ("text", "kept"))
        todos.append({"text": _text(todo["text"], MEETING_NOTE_TEXT_CAP), "kept": _flag(todo["kept"])})
    return {"topics": _meeting_words(fields["topics"], MEETING_NOTE_TEXT_CAP, MEETING_NOTES_CAP),
            "decided": _meeting_words(fields["decided"], MEETING_NOTE_TEXT_CAP, MEETING_NOTES_CAP), "todos": todos,
            "open": _meeting_words(fields["open"], MEETING_NOTE_TEXT_CAP, MEETING_NOTES_CAP),
            "upto": _number(fields["upto"], 0, TASK_SECONDS_MAX), "version": _number(fields["version"], 0, MEETING_VERSION_MAX)}


def _meeting_action(value: Any) -> dict[str, Any]:
    keys = ("text", "meta", "tag")
    fields = _fields(value, keys, keys)
    return {"text": _text(fields["text"], MEETING_ACTION_CAP), "meta": _text(fields["meta"], MEETING_ACTION_META_CAP),
            "tag": _choice(fields["tag"], MEETING_ACTION_TAGS)}


def _meeting_summary(value: Any) -> dict[str, Any]:
    """The recap as it streams in: the overview's words so far, each other part once it is whole (the flags say so), and
    the stopwatch's numbers (ms since End call; 0 until the first words / the whole summary came)."""
    keys = ("overview", "overview_done", "decided", "decided_done", "actions", "actions_done", "open", "open_done",
            "since_ms", "first_ms", "full_ms")
    fields = _fields(value, keys, keys)
    return {"overview": _text(fields["overview"], MEETING_OVERVIEW_CAP), "overview_done": _flag(fields["overview_done"]),
            "decided": _meeting_words(fields["decided"], MEETING_ITEM_CAP, MEETING_NOTES_CAP),
            "decided_done": _flag(fields["decided_done"]),
            "actions": [_meeting_action(item) for item in _list(fields["actions"], MEETING_ACTIONS_CAP)],
            "actions_done": _flag(fields["actions_done"]),
            "open": _meeting_words(fields["open"], MEETING_ITEM_CAP, MEETING_NOTES_CAP),
            "open_done": _flag(fields["open_done"]),
            "since_ms": _number(fields["since_ms"], 0, MEETING_MS_MAX), "first_ms": _number(fields["first_ms"], 0, MEETING_MS_MAX),
            "full_ms": _number(fields["full_ms"], 0, MEETING_MS_MAX)}


def _meeting_recent(value: Any) -> dict[str, Any]:
    keys = ("id", "day", "time", "title", "minutes", "tags", "new")
    fields = _fields(value, keys, keys)
    tags = []
    for item in _list(fields["tags"], MEETING_ROW_TAGS_CAP):
        tag = _fields(item, ("words", "tone"), ("words", "tone"))
        words = _text(tag["words"], MEETING_TAG_CAP)
        if not words:
            raise Refused(R_SHAPE)
        tags.append({"words": words, "tone": _choice(tag["tone"], MEETING_TAG_TONES)})
    return {"id": _meeting_id(fields["id"], False), "day": _text(fields["day"], MEETING_DATE_CAP),
            "time": _text(fields["time"], MEETING_DATE_CAP), "title": _text(fields["title"], TITLE_CAP),
            "minutes": _number(fields["minutes"], 0, MEETING_MINUTES_MAX), "tags": tags, "new": _flag(fields["new"])}


def _meeting_act(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("key", "disabled"), ("key", "disabled"))
    return {"key": _choice(fields["key"], MEETING_ACTS), "disabled": _flag(fields["disabled"])}


def _meeting_body(body: Any) -> dict[str, Any]:
    """The MEETING screen (see the module doc): every key present; the summary only while the call is ending or done;
    caption lines, cards, markers and rows each with their own id once; each button's key once."""
    keys = ("phase", "meeting", "title", "seconds", "booked", "listening", "lag_ms", "mic", "call", "device",
            "audio_kept", "lines", "cards", "markers", "notes", "summary", "kept", "delete_on", "recent", "acts")
    fields = _fields(body, keys, keys)
    phase = _choice(fields["phase"], MEETING_PHASES)
    if (fields["summary"] is None) != (phase not in MEETING_SUMMARY_PHASES):
        raise Refused(R_SHAPE)
    lines = [_meeting_line(item) for item in _list(fields["lines"], MEETING_LINES_CAP)]
    numbers = [line["n"] for line in lines]
    if numbers != sorted(set(numbers)):
        raise Refused(R_SHAPE)                       # oldest first, each once (the page tells a new line by its number)
    cards = [_meeting_card(item) for item in _list(fields["cards"], MEETING_CARDS_CAP)]
    if len({card["id"] for card in cards}) != len(cards):
        raise Refused(R_SHAPE)
    recent = [_meeting_recent(item) for item in _list(fields["recent"], MEETING_RECENT_CAP)]
    if len({row["id"] for row in recent}) != len(recent) or sum(1 for row in recent if row["new"]) > 1:
        raise Refused(R_SHAPE)
    acts = [_meeting_act(item) for item in _list(fields["acts"], MEETING_ACTS_CAP)]
    if len({act["key"] for act in acts}) != len(acts):
        raise Refused(R_SHAPE)
    return {"phase": phase, "meeting": _meeting_id(fields["meeting"]), "title": _text(fields["title"], TITLE_CAP),
            "seconds": _number(fields["seconds"], 0, TASK_SECONDS_MAX), "booked": _number(fields["booked"], 0, TASK_SECONDS_MAX),
            "listening": _choice(fields["listening"], MEETING_LISTENING),
            "lag_ms": _number(fields["lag_ms"], 0, MEETING_LAG_MAX), "mic": _number(fields["mic"], 0, LEVEL_MAX),
            "call": _number(fields["call"], 0, LEVEL_MAX), "device": _choice(fields["device"], MEETING_DEVICES),
            "audio_kept": _flag(fields["audio_kept"]), "lines": lines, "cards": cards,
            "markers": [_meeting_marker(item) for item in _list(fields["markers"], MEETING_MARKERS_CAP)],
            "notes": _meeting_notes(fields["notes"]),
            "summary": None if fields["summary"] is None else _meeting_summary(fields["summary"]),
            "kept": _flag(fields["kept"]), "delete_on": _text(fields["delete_on"], MEETING_DATE_CAP), "recent": recent,
            "acts": acts}


def _week_lanes(items: list[dict[str, Any]]) -> None:
    """No two items of one lane overlap, and a lane is inside the lanes its item says it shares."""
    for index, one in enumerate(items):
        for other in items[:index]:
            if one["lane"] == other["lane"] and one["start"] < other["end"] and other["start"] < one["end"]:
                raise Refused(R_SHAPE)


def _week_event(value: Any, first: int, last: int) -> dict[str, Any]:
    keys = ("start", "end", "title", "time", "lane", "lanes", "state", "go")
    fields = _fields(value, keys, keys[:-1])
    start = _number(fields["start"], first, last)
    lanes = _number(fields["lanes"], 1, WEEK_LANES)
    event = {"start": start, "end": _number(fields["end"], start + 1, last), "title": _text(fields["title"], TITLE_CAP),
             "time": _text(fields["time"], META_CAP), "lane": _number(fields["lane"], 0, lanes - 1), "lanes": lanes,
             "state": _choice(fields["state"], STRIP_EVENT_STATES)}
    if "go" in fields:
        event["go"] = _go_token(fields["go"])
    return event


def _week_block(value: Any, first: int, last: int, day: str) -> dict[str, Any]:
    keys = ("ref", "at", "start", "end", "title", "time", "lane", "lanes", "state")
    fields = _fields(value, keys, keys)
    start = _number(fields["start"], first, last)
    lanes = _number(fields["lanes"], 1, WEEK_LANES)
    block = {"ref": _todo_key(fields["ref"]), "at": _moment(fields["at"]), "start": start,
             "end": _number(fields["end"], start + 1, last), "title": _text(fields["title"], TITLE_CAP),
             "time": _text(fields["time"], META_CAP), "lane": _number(fields["lane"], 0, lanes - 1), "lanes": lanes,
             "state": _choice(fields["state"], STRIP_BLOCK_STATES)}
    if block["at"][:10] != day or int(block["at"][11:13]) * 60 + int(block["at"][14:]) != start:
        raise Refused(R_SHAPE)                       # its time is that day's, and where it is drawn
    if block["state"] == "suggest" and (block["lane"] != 0 or lanes != 1):
        raise Refused(R_SHAPE)                       # a suggestion is never over anything: it has a lane to itself
    return block


def _week_chip(value: Any) -> dict[str, Any]:
    fields = _fields(value, ("title", "go"), ("title",))
    chip = {"title": _text(fields["title"], TITLE_CAP)}
    if "go" in fields:
        chip["go"] = _go_token(fields["go"])
    return chip


def _week_day(value: Any, first: int, last: int) -> dict[str, Any]:
    keys = ("date", "name", "num", "today", "allday", "more", "chips", "chips_more", "events", "blocks")
    fields = _fields(value, keys, keys)
    day = _text(fields["date"], 10)
    if _DAY.fullmatch(day) is None:
        raise Refused(R_FIELD)
    events = [_week_event(item, first, last) for item in _list(fields["events"], WEEK_EVENTS_CAP)]
    blocks = [_week_block(item, first, last, day) for item in _list(fields["blocks"], WEEK_BLOCKS_CAP)]
    _week_lanes(events + [block for block in blocks if block["state"] != "suggest"])
    return {"date": day, "name": _text(fields["name"], WEEK_NAME_CAP), "num": _number(fields["num"], 1, 31),
            "today": _flag(fields["today"]),
            "allday": [_text(item, TITLE_CAP) for item in _list(fields["allday"], WEEK_ALLDAY_CAP)],
            "more": _number(fields["more"], 0, WEEK_MORE_MAX),
            "chips": [_week_chip(item) for item in _list(fields["chips"], WEEK_CHIPS_CAP)],
            "chips_more": _number(fields["chips_more"], 0, WEEK_MORE_MAX), "events": events, "blocks": blocks}


def _week_body(body: Any) -> dict[str, Any]:
    """The CALENDAR screen (see the module doc): seven consecutive days from today, the rows' hours and the now-line; every
    suggested block named once, at most WEEK_KEEP_CAP of them."""
    keys = ("first", "last", "now_min", "ticks", "note", "days")
    fields = _fields(body, keys, keys)
    first = _number(fields["first"], 0, DAY_MINUTES)
    last = _number(fields["last"], first + 1, DAY_MINUTES)
    now_min = fields["now_min"]
    if not (type(now_min) is int and (now_min == -1 or first <= now_min <= last)):
        raise Refused(R_SHAPE)
    days = [_week_day(item, first, last) for item in _list(fields["days"], WEEK_DAYS)]
    if len(days) != WEEK_DAYS:
        raise Refused(R_SHAPE)
    try:
        dates = [datetime.date.fromisoformat(day["date"]) for day in days]
    except ValueError:
        raise Refused(R_FIELD) from None             # (a day that is not on the calendar: "2026-02-31")
    if any(dates[index + 1] - dates[index] != datetime.timedelta(days=1) for index in range(WEEK_DAYS - 1)):
        raise Refused(R_SHAPE)                       # the days follow one another
    if any(day["today"] for day in days[1:]) or (now_min >= 0 and not days[0]["today"]):
        raise Refused(R_SHAPE)                       # only the first day can be today, and it has the now-line
    refs = [block["ref"] for day in days for block in day["blocks"]]
    if len(set(refs)) != len(refs) or sum(1 for day in days for block in day["blocks"]
                                          if block["state"] == "suggest") > WEEK_KEEP_CAP:
        raise Refused(R_SHAPE)
    return {"first": first, "last": last, "now_min": now_min,
            "ticks": [_tick(item, first, last) for item in _list(fields["ticks"], WEEK_TICKS_CAP)],
            "note": _text(fields["note"], WORDS_CAP), "days": days}


def week_refs(message: Any) -> tuple[str, ...]:
    """The refs of the blocks a checked "week" frame suggests (what a week press may name); () for any other frame."""
    if not isinstance(message, dict) or message.get("kind") != "week":
        return ()
    body = message.get("body")
    return tuple(block["ref"] for day in (body.get("days") if isinstance(body, dict) else None) or ()
                 for block in day.get("blocks") or () if isinstance(block, dict) and block.get("state") == "suggest"
                 and isinstance(block.get("ref"), str))


KINDS: dict[str, Callable[[Any], dict[str, Any]]] = {
    "text": _text_body, "calendar": _calendar_body, "mail_thread": _mail_thread_body, "mail_list": _mail_list_body,
    "todos": _todos_body, "picture": _picture_body, "capture": _capture_body,
    "table": _table_body, "chart": _chart_body, "timeline": _timeline_body, "maths": _maths_body,
    "number": _number_body,
    "approvals": _approvals_body, "agents": _agents_body,
    "briefing": _briefing_body, "settings": _settings_body, "code": _code_body, "meeting": _meeting_body,
    "week": _week_body, "hackathons": _hackathons_body, "review": _review_body,
}


# --------------------------------------------------------------------------
# In: the app's messages
# --------------------------------------------------------------------------

_FRAME_FIELDS = ("type", "id", "kind", "title", "meta", "body", "status", "status_text", "status_meta", "waits",
                 "changed", "pinned", "closed", "fact", "group", "retry")


def _frame(value: dict[str, Any], known: Collection[str], groups: Collection[str]) -> tuple[dict[str, Any], str, str]:
    fields = _fields(value, _FRAME_FIELDS, ("type", "id", "kind", "title"))
    frame_id = _frame_id(fields["id"])
    if frame_id not in known and len(known) >= MAX_FRAMES:
        raise Refused(R_FULL)
    kind = fields["kind"]
    if type(kind) is not str or kind not in KINDS:
        raise Refused(R_KIND)
    clean = {
        "type": "frame", "id": frame_id, "kind": kind,
        "title": _text(fields["title"], TITLE_CAP),
        "meta": _text(fields.get("meta", ""), META_CAP),
        "body": KINDS[kind](fields.get("body", {})),
        "status": _choice(fields.get("status", "ok"), STATUSES),
        "status_text": _text(fields.get("status_text", ""), WORDS_CAP),
        "status_meta": _text(fields.get("status_meta", ""), META_CAP),
        "waits": _text(fields.get("waits", ""), WAITS_CAP),
        "changed": _flag(fields.get("changed", False)),
        "pinned": _flag(fields.get("pinned", False)),
        "closed": _flag(fields.get("closed", False)),
    }
    if "fact" in fields:        # part 5b: a satellite's one fact (only when given)
        clean["fact"] = _text(fields["fact"], FACT_CAP)
    if "retry" in fields:       # the page's Try again (only when given; true only on a failed frame)
        retry = _flag(fields["retry"])
        if retry and clean["status"] != "failed":
            raise Refused(R_FIELD)
        clean["retry"] = retry
    group_id = ""
    if "group" in fields:       # part 5a: the answer it belongs to (only when given: a group the app sent)
        group_id = clean["group"] = _known_id(fields["group"], groups)
    return clean, frame_id, group_id


def _group(value: dict[str, Any], known: Collection[str], groups: Collection[str]) -> tuple[dict[str, Any], str]:
    """One answer's group: its header's time and topic, its frames in board order, whether it is older than the
    newest (its header in INK_4) and, when given, whether it is parked (part 5b: out of sight until it lands)."""
    fields = _fields(value, ("type", "id", "time", "topic", "frames", "older", "parked", "below", "rest"),
                     ("type", "id", "time", "topic", "frames"))
    group_id = _frame_id(fields["id"])
    if group_id not in groups and len(groups) >= MAX_GROUPS:
        raise Refused(R_FULL)
    order = [_known_id(item, known) for item in _list(fields["frames"], MAX_FRAMES)]
    if len(set(order)) != len(order):
        raise Refused(R_ID)
    clean = {"type": "group", "id": group_id, "time": _text(fields["time"], TIME_CAP),
             "topic": _text(fields["topic"], TOPIC_CAP), "frames": order,
             "older": _flag(fields.get("older", False))}
    if "parked" in fields:
        clean["parked"] = _flag(fields["parked"])
    if "below" in fields:       # part 3B: a new group goes under the groups the page has (the resting group)
        clean["below"] = _flag(fields["below"])
    if "rest" in fields:        # the resting group "Now": its frames in even rows on the canvas
        clean["rest"] = _flag(fields["rest"])
    return clean, group_id


def _cleared(value: dict[str, Any], known: Collection[str]) -> dict[str, Any]:
    """The frames the bar's Clear took away (out of sight while Bring back is offered): ids the app sent, each once."""
    fields = _fields(value, ("type", "frames"), ("type", "frames"))
    ids = [_known_id(item, known) for item in _list(fields["frames"], MAX_FRAMES)]
    if len(set(ids)) != len(ids):
        raise Refused(R_ID)
    return {"type": "cleared", "frames": ids}


def _bar(value: dict[str, Any]) -> dict[str, Any]:
    """The board bar's counts: frames (at most MAX_FRAMES), how many wait on the owner and how many are pinned."""
    fields = _fields(value, ("type", "frames", "waits", "pinned", "compact"), ("type", "frames"))
    frames = _number(fields["frames"], 0, MAX_FRAMES)
    return {"type": "bar", "frames": frames, "waits": _number(fields.get("waits", 0), 0, frames),
            "pinned": _number(fields.get("pinned", 0), 0, frames), "compact": _flag(fields.get("compact", False))}


def jpeg_src(src: Any) -> str:
    """``src`` when it is ONE JPEG as a data:image/jpeg;base64 URL within the picture's caps (at most PICTURE_CAP
    characters, a JPEG of at most PICTURE_BYTES), else Refused(R_PICTURE). A picture's and a backdrop's."""
    if type(src) is not str or len(src) > PICTURE_CAP or not src.startswith(PICTURE_PREFIX):
        raise Refused(R_PICTURE)
    data = src[len(PICTURE_PREFIX):]
    if not data or len(data) % 4 or not _BASE64.fullmatch(data):
        raise Refused(R_PICTURE)
    try:
        jpeg = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise Refused(R_PICTURE) from None
    if len(jpeg) > PICTURE_BYTES or not jpeg.startswith(_JPEG):
        raise Refused(R_PICTURE)
    return src


def _picture(value: dict[str, Any], known: Collection[str]) -> tuple[dict[str, Any], str]:
    fields = _fields(value, ("type", "id", "src"), ("type", "id", "src"))
    frame_id = _known_id(fields["id"], known)
    return {"type": "picture", "id": frame_id, "src": jpeg_src(fields["src"])}, frame_id


def _lit(value: dict[str, Any], known: Collection[str]) -> tuple[dict[str, Any], str]:
    """The frame Jarvis speaks of ("" none) and, when given, whether the app draws the cue line's native part to it
    (the page then draws its 15 px stub)."""
    fields = _fields(value, ("type", "id", "cue"), ("type", "id"))
    clean: dict[str, Any] = {"type": "lit", "id": ""}
    frame_id = ""
    if fields["id"] != "":
        frame_id = clean["id"] = _known_id(fields["id"], known)
    if "cue" in fields:
        clean["cue"] = _flag(fields["cue"]) and bool(frame_id)
    return clean, frame_id


def _big(value: dict[str, Any], known: Collection[str]) -> tuple[dict[str, Any], str]:
    """Open big (DESIGN-SPEC 3.5): open - the frame (one the app sent) and the board's own box in the wide view;
    close - back to the board (its "id" "" or the frame's, no box)."""
    state = value.get("state") if type(value) is dict else None
    if state == "open":
        fields = _fields(value, ("type", "state", "id", "x", "y", "w", "h"), ("type", "state", "id", "x", "y", "w", "h"))
        frame_id = _known_id(fields["id"], known)
        box = {name: _number(fields[name], 0, BIG_LIMIT) for name in ("x", "y", "w", "h")}
        if box["w"] < 1 or box["h"] < 1:
            raise Refused(R_SHAPE)
        return {"type": "big", "state": "open", "id": frame_id, **box}, frame_id
    fields = _fields(value, ("type", "state", "id"), ("type", "state"))
    _choice(fields["state"], BIG_STATES)
    frame_id = ""
    if fields.get("id", "") != "":
        frame_id = _known_id(fields["id"], known)
    return {"type": "big", "state": "close", "id": frame_id}, frame_id


def _orb(value: dict[str, Any]) -> dict[str, Any]:
    """The orb (the canvas, part 1): a state word, a form, the native ring's two modifiers, quiet hours' dim and the
    two levels - whole numbers from 0 to LEVEL_MAX, never a boolean, never a fraction."""
    fields = _fields(value, ("type", "state", "form", "muted", "offline", "dim", "away", "level", "voice"),
                     ("type", "state", "form"))
    return {"type": "orb", "state": _choice(fields["state"], ORB_STATES), "form": _choice(fields["form"], ORB_FORMS),
            "muted": _flag(fields.get("muted", False)), "offline": _flag(fields.get("offline", False)),
            "dim": _flag(fields.get("dim", False)), "away": _flag(fields.get("away", False)),
            "level": _number(fields.get("level", 0), 0, LEVEL_MAX),
            "voice": _number(fields.get("voice", 0), 0, LEVEL_MAX)}


def _canvas(value: dict[str, Any]) -> dict[str, Any]:
    """The canvas's corners (part 1): words the page sets as text, a count, and which of its own buttons show (words
    of CANVAS_BUTTONS, each once). A button's label is never among them."""
    fields = _fields(value, ("type", "clock", "word", "tone", "approvals", "buttons", "briefing_new", "hold", "rec",
                             "wake", "meter", "hear", "deaf", "mic", "side"), ("type", "buttons"))
    buttons = [_choice(item, CANVAS_BUTTONS) for item in _list(fields["buttons"], len(CANVAS_BUTTONS))]
    if len(set(buttons)) != len(buttons):
        raise Refused(R_FIELD)
    clean = {"type": "canvas", "clock": _text(fields.get("clock", ""), CLOCK_CAP),
            "word": _text(fields.get("word", ""), STATE_WORD_CAP),
            "tone": _choice(fields.get("tone", "holo"), CANVAS_TONES),
            "approvals": _number(fields.get("approvals", 0), 0, APPROVALS_MAX), "buttons": buttons,
            "briefing_new": _flag(fields.get("briefing_new", False)),
            "hold": _text(fields.get("hold", ""), HOLD_CAP), "rec": _text(fields.get("rec", ""), REC_CAP),
            "wake": _text(fields.get("wake", ""), WAKE_CAP), "meter": _flag(fields.get("meter", False)),
            "hear": _choice(fields.get("hear", ""), HEAR_STATES), "deaf": _flag(fields.get("deaf", False)),
            "mic": _text(fields.get("mic", ""), MIC_CAP)}
    if "side" in fields:
        clean["side"] = _side(fields["side"])
    return clean


def _side(value: Any) -> list[int]:
    """The side tile's box (canvas part 5B): [width, height], whole numbers 0 to SIDE_MAX."""
    pair = _list(value, 2)
    if len(pair) != 2:
        raise Refused(R_SHAPE)
    return [_number(pair[0], 0, SIDE_MAX), _number(pair[1], 0, SIDE_MAX)]


def _task(value: dict[str, Any], groups: Collection[str]) -> tuple[dict[str, Any], str]:
    """The task card (the canvas, part 2): its state, the app's own words for what Jarvis is doing, the seconds and
    the counts so far, the group it heads once done (one the app sent; "" none) and whether Stop works now."""
    fields = _fields(value, ("type", "state", "title", "words", "seconds", "steps", "sources", "frames", "group",
                             "stop"), ("type", "state"))
    group = fields.get("group", "")
    group_id = _known_id(group, groups) if group != "" else ""
    return {"type": "task", "state": _choice(fields["state"], TASK_STATES),
            "title": _text(fields.get("title", ""), TOPIC_CAP), "words": _text(fields.get("words", ""), TASK_WORDS_CAP),
            "seconds": _number(fields.get("seconds", 0), 0, TASK_SECONDS_MAX),
            "steps": _number(fields.get("steps", 0), 0, TASK_COUNT_MAX),
            "sources": _number(fields.get("sources", 0), 0, TASK_COUNT_MAX),
            "frames": _number(fields.get("frames", 0), 0, MAX_FRAMES), "group": group_id,
            "stop": _flag(fields.get("stop", False))}, group_id


def check_message(message: Any, known: Collection[str] = (), groups: Collection[str] = ()) -> Checked:
    """``message`` as the page gets it (see the module doc), or Refused. ``known``: the ids of the frames the app sent;
    ``groups``: those of the groups it sent."""
    if type(message) is not dict:
        raise Refused(R_SHAPE)
    kind = message.get("type")
    if type(kind) is not str or kind not in MESSAGE_TYPES:
        raise Refused(R_TYPE)
    image = 0
    frame_id = group_id = ""
    if kind == "frame":
        clean, frame_id, group_id = _frame(message, known, groups)
    elif kind == "group":
        clean, group_id = _group(message, known, groups)
    elif kind == "remove_group":
        fields = _fields(message, ("type", "id"), ("type", "id"))
        group_id = _known_id(fields["id"], groups)
        clean = {"type": "remove_group", "id": group_id}
    elif kind == "reveal":
        fields = _fields(message, ("type", "group"), ("type", "group"))
        group_id = _known_id(fields["group"], groups)
        clean = {"type": "reveal", "group": group_id}
    elif kind == "bar":
        clean = _bar(message)
    elif kind == "desk":
        fields = _fields(message, ("type", "state"), ("type", "state"))
        clean = {"type": "desk", "state": _choice(fields["state"], DESK_STATES)}
    elif kind == "cleared":
        clean = _cleared(message, known)
    elif kind == "focus_part":
        fields = _fields(message, ("type", "part"), ("type", "part"))
        clean = {"type": "focus_part", "part": _choice(fields["part"], FOCUS_PARTS)}
    elif kind == "picture":
        clean, frame_id = _picture(message, known)
        image = len(clean["src"])
    elif kind == "backdrop":
        fields = _fields(message, ("type", "src"), ("type", "src"))
        clean = {"type": "backdrop", "src": jpeg_src(fields["src"])}
        image = len(clean["src"])
    elif kind == "big":
        clean, frame_id = _big(message, known)
    elif kind == "lit":
        clean, frame_id = _lit(message, known)
    elif kind == "remove":
        fields = _fields(message, ("type", "id"), ("type", "id"))
        frame_id = _known_id(fields["id"], known)
        clean = {"type": kind, "id": frame_id}
    elif kind == "clear":
        _fields(message, ("type",))
        clean = {"type": "clear"}
    elif kind == "orb":
        clean = _orb(message)
    elif kind == "canvas":
        clean = _canvas(message)
    elif kind == "task":
        clean, group_id = _task(message, groups)
    elif kind == "chrome":
        fields = _fields(message, ("type", "hover"), ("type", "hover"))
        clean = {"type": "chrome", "hover": _flag(fields["hover"])}
    elif kind == "retrace":
        _fields(message, ("type",))
        clean = {"type": "retrace"}
    elif kind == "toast":
        fields = _fields(message, ("type", "text", "undo"), ("type", "text", "undo"))
        text = _text(fields["text"], TITLE_CAP)
        undo = fields["undo"]
        if not text or type(undo) is not str or (undo != "" and NEXT_UNDO_RE.fullmatch(undo) is None):
            raise Refused(R_SHAPE)
        clean = {"type": "toast", "text": text, "undo": undo}
    elif kind == "todo_refused":
        fields = _fields(message, ("type", "id", "key"), ("type", "id", "key"))
        frame_id = _known_id(fields["id"], known)
        clean = {"type": "todo_refused", "id": frame_id, "key": _todo_key(fields["key"])}
    else:   # motion
        fields = _fields(message, ("type", "level"), ("type", "level"))
        clean = {"type": "motion", "level": _choice(fields["level"], MOTION_LEVELS)}
    try:
        text = json.dumps(clean, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError):
        raise Refused(R_SHAPE) from None
    limit = TODOS_MESSAGE_CAP if kind == "frame" and clean.get("kind") == "todos" else MESSAGE_CAP
    if len(text) - image > limit:
        raise Refused(R_SIZE)
    return Checked(kind, text, frame_id, group_id)


# --------------------------------------------------------------------------
# Out: the page's requests
# --------------------------------------------------------------------------

def _no_constants(name: str) -> Any:
    raise Refused(R_JSON)   # NaN, Infinity, -Infinity: not JSON


def _place(value: Any, low: int) -> int:
    if type(value) is not int or not low <= value <= PLACE_LIMIT:
        raise Refused(R_SHAPE)
    return value


def _box(value: Any) -> tuple[int, int, int, int]:
    """[x, y, w, h]: whole px, the place inside BIG_LIMIT and a size of at least 0."""
    if type(value) is not list or len(value) != 4:
        raise Refused(R_SHAPE)
    for item in value:
        if type(item) is not int or not 0 <= item <= BIG_LIMIT:
            raise Refused(R_SHAPE)
    return value[0], value[1], value[2], value[3]


def _chrome_request(value: Any) -> Request:
    """The page's top band for Windows' hit-test (the window brief): the width it measured, the band's height, its
    controls' boxes (at most CHROME_HOLES) and the maximise button's box ([] none)."""
    fields = _fields(value, ("w", "bar", "holes", "max"), ("w", "bar", "holes", "max"))
    width, bar = fields["w"], fields["bar"]
    if type(width) is not int or not 0 <= width <= BIG_LIMIT or type(bar) is not int or not 0 <= bar <= CHROME_BAR_MAX:
        raise Refused(R_SHAPE)
    holes = fields["holes"]
    if type(holes) is not list or len(holes) > CHROME_HOLES:
        raise Refused(R_SHAPE)
    box = fields["max"]
    maximize: tuple[int, ...] = () if box == [] else _box(box)
    return Request("chrome", width=width, bar=bar, holes=tuple(_box(item) for item in holes), maximize=maximize)


def meeting_ids(body: Any) -> tuple[frozenset[str], frozenset[str]]:
    """The ids a checked "meeting" body names: its cards' and its recent meetings' (what a press may be about)."""
    if not isinstance(body, dict):
        return frozenset(), frozenset()
    cards = frozenset(card["id"] for card in body.get("cards") or () if isinstance(card, dict) and "id" in card)
    rows = frozenset(row["id"] for row in body.get("recent") or () if isinstance(row, dict) and "id" in row)
    return cards, rows


def _meeting_request(value: Any, known: Collection[str],
                     meetings: Mapping[str, tuple[Collection[str], Collection[str]]] | None) -> Request:
    fields = _fields(value, ("id", "key", "card", "why"), ("id", "key"))
    key = fields["key"]
    if type(key) is not str:
        raise Refused(R_SHAPE)
    why = ""
    if "why" in fields:
        if key != "not_this":
            raise Refused(R_FIELD)                   # a reason goes with a Not this only
        why = _text(fields["why"], WHY_CAP)
    frame_id = _known_id(fields["id"], known)
    cards, rows = (meetings or {}).get(frame_id, ((), ()))
    card = ""
    if key in MEETING_CARD_KEYS:
        card = _meeting_id(fields.get("card", ""), False)
        if card not in cards:
            raise Refused(R_ID)                      # a card the app did not put in that frame
    elif "card" in fields:
        raise Refused(R_FIELD)
    elif key in MEETING_ACTS:
        pass
    else:
        found = MEETING_OPEN_RE.fullmatch(key)
        if found is None:
            raise Refused(R_FIELD)
        if found.group(1) not in rows:
            raise Refused(R_ID)                      # a meeting that is not a row of that frame's list
    return Request("meeting", frame_id, key=key, card=card, why=why)


def next_up_rows(message: Any) -> dict[str, int]:
    """The refs of a checked NEXT UP frame's open rows (what a Later or Schedule press may be about) and how many slots each
    was sent; the same for the marks of an Ask answer's table or timeline (a row that is a NEXT UP row: part 7); {} for any other
    frame."""
    if isinstance(message, dict) and message.get("kind") in ("table", "timeline"):
        body = message.get("body")
        marks = body.get("marks") if isinstance(body, dict) else None
        return {mark["ref"]: len(mark.get("slots") or ()) for mark in marks or ()
                if isinstance(mark, dict) and isinstance(mark.get("ref"), str)}
    if isinstance(message, dict) and message.get("kind") == "review":     # the weekly review's slipped rows: Schedule's slots
        body = message.get("body")
        slipped = body.get("slipped") if isinstance(body, dict) else None
        return {row["ref"]: len(row.get("slots") or ()) for row in (slipped.get("rows") if isinstance(slipped, dict) else None) or ()
                if isinstance(row, dict) and isinstance(row.get("ref"), str) and "later" not in row}
    if not isinstance(message, dict) or message.get("kind") != "todos" or message.get("title") != NEXT_UP_TITLE:
        return {}
    body = message.get("body")
    rows = [*(body.get("rows") or ()), *(body.get("rest") or ())] if isinstance(body, dict) else None
    return {row["ref"]: len(row.get("slots") or ()) for row in rows or ()
            if isinstance(row, dict) and isinstance(row.get("ref"), str)}


def _no_slot() -> int:
    raise Refused(R_ID)                              # a row that was sent no slot has none to pick


def _moment(value: Any) -> str:
    """A picker time: "YYYY-MM-DDTHH:MM" on the hour or half hour, 7:00 to 23:00 (the day is the app's to check)."""
    if type(value) is not str or _MOMENT.fullmatch(value) is None:
        raise Refused(R_FIELD)
    minutes = int(value[11:13]) * 60 + int(value[14:])
    if not PICK_FIRST_MIN <= minutes <= PICK_LAST_MIN:
        raise Refused(R_FIELD)
    return value


def _next_up_press(fields: dict[str, Any], known: Collection[str],
                   next_up: Mapping[str, Mapping[str, int]] | None,
                   hacks: Mapping[str, Collection[str]] | None = None) -> tuple[str, str, int]:
    """(frame id, ref, the row's slot count) of a Later or Schedule press: a frame the app sent as NEXT UP and a ref one of
    its rows has. ``hacks`` (a Later press only): a Hackathons frame the app sent and a ref one of its cards has (no slots)."""
    frame_id = _known_id(fields["id"], known)
    ref = _todo_key(fields["ref"])
    rows = (next_up or {}).get(frame_id)
    if rows is None and hacks is not None and frame_id in hacks and ref in hacks[frame_id]:
        return frame_id, ref, 0
    if rows is None or ref not in rows:
        raise Refused(R_ID)
    return frame_id, ref, int(rows[ref])


def check_request(kind: Any, payload: Any, known: Collection[str], retryable: Collection[str] = (),
                  meetings: Mapping[str, tuple[Collection[str], Collection[str]]] | None = None,
                  next_up: Mapping[str, Mapping[str, int]] | None = None,
                  strips: Mapping[str, Collection[str]] | None = None,
                  weeks: Mapping[str, Collection[str]] | None = None,
                  hacks: Mapping[str, Collection[str]] | None = None,
                  reviews: Mapping[str, tuple[Collection[str], Collection[str]]] | None = None) -> Request:
    """The page's ``post(kind, payload)`` as a Request (see the module doc), or Refused. ``retryable``: the frames
    whose Try again the app takes now (a retry about any other frame is refused). ``meetings``: for each "meeting" frame
    the app sent, the ids of its cards and of its listed meetings (meeting_ids): a press about another is refused.
    ``next_up``: for each NEXT UP frame the app sent, the refs of its rows and how many slots each was sent
    (next_up_rows): a Later or Schedule press about another frame, row or slot is refused. ``strips``: for each calendar
    frame the app sent with a Today strip, the refs of the blocks it suggests (strip_refs): a keep_block press about another
    frame or ref is refused. ``weeks``: for each "week" frame the app sent, the refs of the blocks it suggests (week_refs): a week
    press about another frame, or a Keep of another ref, is refused. ``hacks``: for each Hackathons frame the app sent, the refs of
    its cards (hackathon_refs): a Later or hackathon press about another frame or ref is refused. ``reviews``: for each weekly review
    frame the app sent, the refs of its slipped rows and of its blocks that can still be kept (review_refs): a review press about
    another frame, row or block is refused."""
    if type(kind) is not str or kind not in REQUEST_KINDS:
        raise Refused(R_KIND)
    if type(payload) is not str:
        raise Refused(R_SHAPE)
    if len(payload) > PAYLOAD_CAP:
        raise Refused(R_SIZE)
    try:
        value = json.loads(payload, parse_constant=_no_constants)
    except Refused:
        raise
    except (ValueError, RecursionError):
        raise Refused(R_JSON) from None
    if kind == "ready":
        fields = _fields(value, ("v",))
        if "v" in fields and (type(fields["v"]) is not int or fields["v"] != 1):
            raise Refused(R_FIELD)
        return Request("ready")
    if kind == "layout":
        fields = _fields(value, ("frames", "scrolling"), ("frames",))
        frames = fields["frames"]
        if type(frames) is not list or len(frames) > MAX_FRAMES:
            raise Refused(R_SHAPE)
        places: list[tuple[str, int, int]] = []
        for item in frames:
            place = _fields(item, ("id", "top", "height"), ("id", "top", "height"))
            places.append((_known_id(place["id"], known), _place(place["top"], -PLACE_LIMIT),
                           _place(place["height"], 0)))
        if len({place[0] for place in places}) != len(places):
            raise Refused(R_ID)
        return Request("layout", places=tuple(places), scrolling=_flag(fields.get("scrolling", False)))
    if kind in ("pin", "hold"):
        fields = _fields(value, ("id", "on"), ("id", "on"))
        return Request(kind, _known_id(fields["id"], known), on=_flag(fields["on"]))
    if kind in _BARE_KINDS:
        _fields(value, ())
        return Request(kind)
    if kind == "reading":
        fields = _fields(value, ("pointer", "focus"), ("pointer", "focus"))
        return Request("reading", pointer=_flag(fields["pointer"]), focused=_flag(fields["focus"]))
    if kind == "focus_out":
        fields = _fields(value, ("to",), ("to",))
        return Request("focus_out", to=_choice(fields["to"], FOCUS_OUT))
    if kind == "landed":
        fields = _fields(value, ("id", "step"), ("id", "step"))
        return Request("landed", _known_id(fields["id"], known), step=_choice(fields["step"], LANDED_STEPS))
    if kind == "big":
        fields = _fields(value, ("step",), ("step",))
        return Request("big", step=_choice(fields["step"], BIG_STEPS))
    if kind == "go":
        fields = _fields(value, ("to",), ("to",))
        return Request("go", to=_choice(fields["to"], GO_WORDS))
    if kind == "chrome":
        return _chrome_request(value)
    if kind == "retry":
        fields = _fields(value, ("id",), ("id",))
        frame_id = _known_id(fields["id"], known)
        if frame_id not in retryable:
            raise Refused(R_ID)                  # a frame that offers no Try again (or had its one)
        return Request("retry", frame_id)
    if kind == "briefing":
        fields = _fields(value, ("id", "row", "token", "act"), ("id", "row", "token", "act"))
        return Request("briefing", _known_id(fields["id"], known), row=_number(fields["row"], 0, ROWS_CAP - 1),
                       act=_choice(fields["act"], BRIEFING_ACTS), token=_briefing_token(fields["token"], empty=False))
    if kind == "todo":
        fields = _fields(value, ("id", "key", "done"), ("id", "key", "done"))
        return Request("todo", _known_id(fields["id"], known), key=_todo_key(fields["key"]), on=_flag(fields["done"]))
    if kind == "go_item":
        fields = _fields(value, ("id", "token"), ("id", "token"))
        return Request("go_item", _known_id(fields["id"], known), token=_go_token(fields["token"]))
    if kind == "followup":
        fields = _fields(value, ("id", "ref"), ("id", "ref"))
        return Request("followup", _known_id(fields["id"], known), ref=_followup_ref(fields["ref"]))
    if kind == "later":
        fields = _fields(value, ("id", "ref", "when", "at"), ("id", "ref"))
        frame_id, ref, slots = _next_up_press(fields, known, next_up, hacks)
        if ("when" in fields) == ("at" in fields):
            raise Refused(R_FIELD)                   # one of them, never both and never neither
        if "when" in fields:
            return Request("later", frame_id, ref=ref, when=_choice(fields["when"], LATER_WORDS))
        return Request("later", frame_id, ref=ref, at=_moment(fields["at"]))
    if kind == "schedule":
        fields = _fields(value, ("id", "ref", "slot", "at"), ("id", "ref"))
        frame_id, ref, slots = _next_up_press(fields, known, next_up)
        if ("slot" in fields) == ("at" in fields):
            raise Refused(R_FIELD)
        if "slot" in fields:
            return Request("schedule", frame_id, ref=ref, slot=_number(fields["slot"], 0, slots - 1) if slots else _no_slot())
        return Request("schedule", frame_id, ref=ref, at=_moment(fields["at"]))
    if kind == "keep_block":
        fields = _fields(value, ("id", "refs"), ("id", "refs"))
        frame_id = _known_id(fields["id"], known)
        refs = [_todo_key(item) for item in _list(fields["refs"], STRIP_KEEP_CAP)]
        offered = (strips or {}).get(frame_id, ())
        if not refs or len(set(refs)) != len(refs) or any(ref not in offered for ref in refs):
            raise Refused(R_ID)                      # a block this frame's strip did not suggest (or none at all)
        return Request("keep_block", frame_id, refs=tuple(refs))
    if kind == "week":
        fields = _fields(value, ("id", "key", "refs"), ("id", "key"))
        frame_id = _known_id(fields["id"], known)
        if frame_id not in (weeks or {}):
            raise Refused(R_ID)                      # not a CALENDAR screen the app sent
        key = _choice(fields["key"], WEEK_ACTS)
        if key == "close":
            if "refs" in fields:
                raise Refused(R_FIELD)
            return Request("week", frame_id, key=key)
        if "refs" not in fields:
            raise Refused(R_FIELD)
        refs = [_todo_key(item) for item in _list(fields["refs"], WEEK_KEEP_CAP)]
        offered = weeks[frame_id]
        if not refs or len(set(refs)) != len(refs) or any(ref not in offered for ref in refs):
            raise Refused(R_ID)                      # a block this screen did not suggest (or none at all)
        return Request("week", frame_id, key=key, refs=tuple(refs))
    if kind == "hackathon":
        fields = _fields(value, ("id", "ref", "key"), ("id", "ref", "key"))
        frame_id = _known_id(fields["id"], known)
        ref = _todo_key(fields["ref"])
        if ref not in (hacks or {}).get(frame_id, ()):
            raise Refused(R_ID)                      # not a card of a Hackathons frame the app sent
        return Request("hackathon", frame_id, ref=ref, key=_choice(fields["key"], HACK_ACTS))
    if kind == "review":
        fields = _fields(value, ("id", "key", "ref", "refs"), ("id", "key"))
        frame_id = _known_id(fields["id"], known)
        if frame_id not in (reviews or {}):
            raise Refused(R_ID)                      # not a weekly review frame the app sent
        key = _choice(fields["key"], REVIEW_ACTS)
        rows, blocks = reviews[frame_id]
        if key == "carry":
            if "refs" in fields or "ref" not in fields:
                raise Refused(R_FIELD)
            ref = _todo_key(fields["ref"])
            if ref not in rows:
                raise Refused(R_ID)                  # not a slipped row of that frame (or one already carried)
            return Request("review", frame_id, key=key, ref=ref)
        if key == "keep":
            if "ref" in fields or "refs" not in fields:
                raise Refused(R_FIELD)
            refs = [_todo_key(item) for item in _list(fields["refs"], REVIEW_BLOCKS_CAP)]
            if not refs or len(set(refs)) != len(refs) or any(ref not in blocks for ref in refs):
                raise Refused(R_ID)                  # a block this frame did not offer (or none at all)
            return Request("review", frame_id, key=key, refs=tuple(refs))
        if "ref" in fields or "refs" in fields:
            raise Refused(R_FIELD)                   # carry_all and open_week name nothing: the app holds the review
        return Request("review", frame_id, key=key)
    if kind == "next_undo":
        fields = _fields(value, ("token",), ("token",))
        token = fields["token"]
        if type(token) is not str or NEXT_UNDO_RE.fullmatch(token) is None:
            raise Refused(R_FIELD)
        return Request("next_undo", token=token)
    if kind == "setting":
        fields = _fields(value, ("id", "key", "on"), ("id", "key"))
        key = fields["key"]
        if type(key) is not str:
            raise Refused(R_SHAPE)
        if SETTING_TICK_RE.fullmatch(key):
            if "on" not in fields:
                raise Refused(R_FIELD)
            on = _flag(fields["on"])
        elif key in SETTING_ACTS and "on" not in fields:
            on = False
        else:
            raise Refused(R_FIELD)
        return Request("setting", _known_id(fields["id"], known), key=key, on=on)
    if kind == "code":
        fields = _fields(value, ("id", "key", "ask"), ("id", "key"))
        key = fields["key"]
        if type(key) is not str:
            raise Refused(R_SHAPE)
        ask = ""
        if key in CODE_ASK_ACTS:
            ask = _code_id(fields.get("ask", ""))          # a press on a card names the card it answers
        elif "ask" in fields or not (key in CODE_ACTS or CODE_PICK_RE.fullmatch(key)):
            raise Refused(R_FIELD)
        return Request("code", _known_id(fields["id"], known), key=key, ask=ask)
    if kind == "meeting":
        return _meeting_request(value, known, meetings)
    if kind not in _ID_KINDS:
        raise Refused(R_KIND)
    fields = _fields(value, ("id",), ("id",))
    return Request(kind, _known_id(fields["id"], known))
