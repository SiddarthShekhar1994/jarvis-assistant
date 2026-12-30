"""The canvas's resting group "Now" (PLAN-canvas part 3, "the mix"; brief part 3B item 9).

``NowController(canvas)`` is made by canvas_ui.CanvasController. Once the board's page is ready it puts up one group,
topic "Now", built only from what the app already holds (no read, no run, no model, no network):

* the day (``day``): today as the Day view knows it - the agenda Jarvis last read (``host._agenda_events``; None
  while the calendar is not signed in or not read: then no day frame, never one about an account that is not
  signed in), drawn as a day plan with no proposed blocks (pictures.plan_picture, board.frames.from_picture), with the
  Today strip over its rows (day_strip, the "Next up" plan part 4): the hours from now to 11 PM, the owner's events, and up
  to two suggested blocks for the top NEXT UP rows that are due soon, which Keep books through NextUp.schedule (``suggestion``);
* "NEXT UP" (``todos``, the "Next up" plan part 2): the one list of what to do - the to-do cards, deadlines, the Notion
  to-dos (below) and the briefing's top items, each task once (board.frames.from_todos: a briefing item that is a row
  is that row), only while there are some; the Briefing group does not draw again what it lists (``_publish_next_up``); the box of each open or done row ticks (the board's "todo" request: desk_ui, ui's
  on_todo_tick), and a deadline the owner ticked (todo_done) stays a done row; its meta ends with "as of <time>",
  when the page and the calendar were last read (todo_rescan). With ``[todo] notion_database`` set and read (or cached),
  the owner's Notion to-do database is the list instead of the page's and the calendar's deadlines (todo_notion; the
  cards stay), and a note under it says when Notion could not be reached or the database is not shared;
* "HACKATHONS" (``hackathons``, the "Next up" plan part 6): up to four open hackathons from the Hackathons radar's sheet (rows with
  Status New and an apply-by day of today or later, or none; the soonest first; those put off with Later left out), each a card with
  Apply, Details, Later and Not for me (hackathons.Hackathons, board.frames.from_hackathons), only while there are some; the sheet is
  read again when it changed (a radar run, a press here) and not otherwise;
* "WEEK IN REVIEW" (``review``, weekly review part 3): the review the app holds (``host.weekly_review_shown``, a weekly_review.Review; part 4
  builds it and says when) as one frame at the top - the four numbers, the slipped to-dos with Carry to Mon / Schedule / Go, next
  week's blocks with Keep and Open next week (board.frames.from_review) - only while the app holds one; its Close puts it away
  (``host.close_weekly_review``: the ledger notes it, so that week's review is not shown again). The frame never ticks a to-do and
  never writes Notion;
* the settings card (``settings``): a change of the owner's Windows settings by recipe (settings_ui.SettingsUi.view:
  asking for the owner's OK, being made, done with its Undo, put back, or Windows switching animations off again),
  first because it waits on the owner; only while the app holds one (board.frames.from_settings). A new card (the
  controller's ``changed`` signal with a new card) brings the group up at once and, if the owner had closed the frame,
  puts it up again;
* "waits for your OK" (``approvals``): the Approvals screen's waiting cards (board.resting), only while some wait;
* the meeting prep (``prep``, chief of staff E6): "Prep · 2:00 PM <meeting>" - who is coming and what is open - from the
  brief Jarvis made on his own ahead of a meeting (``host._prep_ahead``, prep_ahead.PrepAhead), only while that meeting
  is ahead or under way; the soonest one. The frame's Close puts the brief away (it is not offered again);
* Agents (``agents``): the standing agents (standing_ui.StandingController.agent_lines), only while the owner has one;
* mail (``mail-<account>``): one "Unread · <account>" frame per account whose unread mail the app holds - today the
  connected Outlook accounts' (``host._outlook_unread``: read with the agenda by the calendar worker, headers and
  snippet only, memory only; board.frames.from_unread shows the sender, subject and age, never the snippet). The app
  holds no unread list for a Google account (the briefing's mail is spoken words, follow-ups are waiting / owed
  threads), so a Google account has no such frame.

While the group is on the canvas it is kept current (every SYNC_MS): a frame whose source says something else is sent
again with the changed light (board.feed's ``again``; its sound is kept quiet), a source that has something new adds
its frame, one with nothing left takes its frame away, and a frame the owner closed stays away. Clear view clears it
like any other group; while it is not on the canvas (cleared, closed, made room for) and something could be in it,
``can_show()`` says the corner's "Now" button can work, and ``show()`` (its ``go now``) brings it back. A group made
while answers are on the board goes under them (feed ``below``): it never takes an answer's best places; an answer
that comes later is the newest, and the Now group's frames fold as any older group's do. Its group is sent as the
resting group (feed ``rest``): the canvas lays its frames out in even rows - as many across as the width gives room,
never a lone frame on a row of its own, a row's frames equally tall, the group's head over the whole first row (on a
small window where those rows would fold a frame, its frames at their own heights instead while that keeps all whole).

Canvas part 5B: an answer that shows today's calendar (same kind, same day) takes the group's day frame away while
it is on the canvas (the walk's 6: Today twice) - it comes back once that answer's frame is gone; the group goes up
as soon as something is there when it was never up this session (the resilience review's M2); its timer rests while
the window is not up (``rest``; the review's L3).

The group's head has no time (it is always now; the top bar has the clock).

Logs: counts and kinds only.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

import shiboken6
from PySide6.QtCore import QObject, QTimer

from . import day_strip, go_links, pictures, todo_done, todo_notion, todo_rescan, week_view
from .board import frames as board_frames
from .board import protocol as board_protocol
from .board import resting

logger = logging.getLogger(__name__)

SYNC_MS = 1500                    # the group is compared with what the app holds this often while it is up
AGENTS_FRESH_S = 30.0             # the agents' lines are read again this often (and whenever the standing agents change)
TOPIC = "Now"
DAY_TITLE = "Today"
SOURCES = ("settings", "review", "approvals", "prep", "day", "todos", "hackathons", "agents")     # the group's order (Settings when asked, the weekly review,
#                                                                              then what waits on the owner first)


NOTHING_BOOKED = "Nothing booked today"


def quiet_day(built: Any, frame_id: str) -> Any:
    """Today with no event (only free time, or nothing at all): a short frame that says so - its date as its meta, the
    words NOTHING_BOOKED - never a bare day bar with "0 events". A day with events is left as it is."""
    frame = built.frame if built is not None else None
    if not frame or frame.get("status", "ok") != "ok" or frame.get("kind") != "calendar":
        return built
    rows = (frame.get("body") or {}).get("rows") or []
    if any(row.get("state") != "free" for row in rows if isinstance(row, dict)):
        return built
    date_words = str(frame.get("meta", "")).split(board_frames.DOT)[0]
    return board_frames.Built((board_frames._frame(  # noqa: SLF001 - the builders' own frame shape
        frame_id, "calendar", str(frame.get("title", DAY_TITLE)), meta=date_words, status="empty",
        status_text=NOTHING_BOOKED),))


def _day_words(frame: dict[str, Any]) -> str:
    """A calendar frame's day: its meta's first part ("MON NOV 23"), as the builders word it; "" none."""
    return str(frame.get("meta", "")).split(board_frames.DOT)[0].strip().casefold()


def _rows_of(built: Any) -> list[dict[str, Any]]:
    """A built frame's body rows (dicts only)."""
    rows = ((getattr(built, "frame", None) or {}).get("body") or {}).get("rows") or []
    return [row for row in rows if isinstance(row, dict)]


def _alive(item: Any) -> bool:
    try:
        return item is not None and shiboken6.isValid(item)
    except Exception:  # noqa: BLE001
        return False


class NowController(QObject):
    """See the module doc."""

    def __init__(self, canvas: Any) -> None:
        super().__init__(canvas)
        self.canvas = canvas
        self.desk = canvas.desk
        self.host = canvas.host
        self.reading = canvas.reading
        self._round = 0                                 # each time the group is made: a new answer key
        self._answer: str = ""
        self._ids: dict[str, str] = {}                  # source -> the frame id put up for it (this round)
        self._closed: set[str] = set()                  # sources whose frame the owner closed (this round)
        self._started = False
        self.counts: dict[str, int] = {}
        self._clock = time.monotonic
        self._agents_at: float | None = None            # the agents' lines as last read, and when
        self._agent_lines: list[Any] = []
        self._has_at: float | None = None               # whether anything could be in the group, and when it was asked
        self._has = False
        self._prep_key = ""                             # the stored brief the prep frame shows (its Close drops it)
        self._listed: frozenset[str] = frozenset()      # the titles the NEXT UP frame lists, as it was last built
        self._plan_seen: Any = None                     # the next_up_time.Plan of the last NEXT UP build (its due days, its blocks)
        self._suggested: dict[str, day_strip.Suggestion] = {}   # the blocks the day frame suggests as last built (ref -> block)
        standing = getattr(self.host, "standing", None)
        if standing is not None and hasattr(standing, "changed"):
            standing.changed.connect(self._agents_changed)
        settings = getattr(self.host, "settings_ui", None)
        if settings is not None and hasattr(settings, "changed"):
            settings.changed.connect(self.settings_changed)
        self._timer = QTimer(self)
        self._timer.setInterval(SYNC_MS)
        self._timer.timeout.connect(self.refresh)

    # ---- what the group holds ---------------------------------------------------------------------------------------

    def _now(self) -> Any:
        return self.desk._now()  # noqa: SLF001 - the desk's own clock (the app's)

    def _hour24(self) -> bool:
        return bool(self.desk._hour24())  # noqa: SLF001

    def entries(self) -> dict[str, Callable[[str], Any]]:
        """source -> build(frame_id) -> Built | None, for each source that has something to show now."""
        found: dict[str, Callable[[str], Any]] = {}
        builders = {"review": self._review, "settings": self._settings, "approvals": self._approvals, "prep": self._prep, "day": self._day,
                    "todos": self._todos, "hackathons": self._hackathons, "agents": self._agents}
        for source in SOURCES:
            try:
                build = builders[source]()
            except Exception as exc:  # noqa: BLE001 - one source that can't be read never stops the others
                logger.debug("Now: %s was not read (%s)", source, type(exc).__name__)
                build = None
            if build is not None:
                found[source] = build
        for source, build in self.mail_entries().items():
            found[source] = build
        return found

    def mail_entries(self) -> dict[str, Callable[[str], Any]]:
        """Mail, only while the app holds unread mail for a signed-in account (see the module doc): source
        "mail-<account>" -> its "Unread" frame; nothing for an account with none."""
        held = getattr(self.host, "_outlook_unread", None) or {}
        found: dict[str, Callable[[str], Any]] = {}
        now = self._now()
        for alias, messages in dict(held).items():
            messages = [message for message in messages or () if isinstance(message, dict)]
            if not messages:
                continue
            found[f"mail-{alias}"] = (lambda frame_id, alias=alias, messages=messages:
                                      board_frames.from_unread(alias, messages, frame_id=frame_id, now=now))
        return found

    def _review(self) -> Callable[[str], Any] | None:
        """The weekly review the app holds (``host.weekly_review_shown``); None while it holds none. Pure reads: nothing is sent."""
        review = getattr(self.host, "weekly_review_shown", None)
        if review is None:
            return None
        events = getattr(self.host, "weekly_review_events", None)
        links = getattr(getattr(self, "desk", None), "go_links", None)
        plan = None
        controller = getattr(self.host, "next_up", None)
        if controller is not None:
            try:
                plan = controller.plan(self._hour24())
            except Exception as exc:  # noqa: BLE001 - the review without the marks of Later and Schedule
                logger.debug("Now: Later and Schedule were not read for the review (%s)", type(exc).__name__)
        wall, zone = self._wall_zone(plan, self._now())
        own = getattr(plan, "own", ()) if plan is not None else ()
        return lambda frame_id: board_frames.from_review(
            review, wall, frame_id=frame_id, plan=plan, events=events, hour24=self._hour24(), zone=zone, own=own,
            token=links.token_for if links is not None else None)

    def review_changed(self) -> None:
        """The app holds a review (host.show_weekly_review): the group is brought up if it is not on the canvas and the frame is put up
        (or sent again) at once, not at the next sync; a frame of an earlier review the owner closed is taken away first, so this one
        is a new frame, not a closed one revived."""
        if not self._started or self.canvas.fallen() or self._feed().clearing():
            return
        feed = self._feed()
        if self._answer:
            frame_id = feed.frame_id(self._answer, "review")
            if "review" in self._closed or (frame_id in feed.frame_ids() and feed.flags(frame_id).get("closed")):
                self._closed.discard("review")
                self._ids.pop("review", None)
                if frame_id in feed.frame_ids():
                    messages = feed.remove(frame_id)
                    if messages:
                        self.desk._send(messages)  # noqa: SLF001 - the desk's own send
        if not self._answer or not self.on_canvas():
            self.show()
        else:
            self.refresh()

    def _settings(self) -> Callable[[str], Any] | None:
        """The settings card, while the app holds one (settings_ui.SettingsUi.view: plain data; None when nothing shows)."""
        controller = getattr(self.host, "settings_ui", None)
        view = controller.view() if controller is not None else None
        if not view:
            return None
        return lambda frame_id: board_frames.from_settings(view, frame_id=frame_id)

    def settings_changed(self, fresh: bool = False) -> None:
        """The settings card changed (settings_ui's ``changed``): the group is brought up if it is not on the canvas and
        the card is put up (or sent again) at once, not at the next sync. ``fresh``: a new card - a frame of the old one
        the owner closed is taken away first, so the new one is a new frame, not a closed one revived."""
        if not self._started or self.canvas.fallen() or self._feed().clearing():
            return
        feed = self._feed()
        if fresh and self._answer:
            frame_id = feed.frame_id(self._answer, "settings")
            if "settings" in self._closed or (frame_id in feed.frame_ids() and feed.flags(frame_id).get("closed")):
                self._closed.discard("settings")
                self._ids.pop("settings", None)
                if frame_id in feed.frame_ids():
                    messages = feed.remove(frame_id)
                    if messages:
                        self.desk._send(messages)  # noqa: SLF001 - the desk's own send
        if not self._answer or not self.on_canvas():
            self.show()
        else:
            self.refresh()

    def _approvals(self) -> Callable[[str], Any] | None:
        from .approvals_view import WAITING

        reading = self.reading
        count = int(reading.needs_ok_count())
        if count <= 0:
            return None
        rows = resting.approval_rows(reading.approvals.cards(), WAITING)
        titled = getattr(self.host, "digest_title", None)       # E7: "Needs you · 1 PM" for the hour after the digest
        title = titled() if callable(titled) else ""
        counted = getattr(self.host, "send_these_count", None)     # the Approvals bar's "Send these N", on the board too
        send = int(counted()) if callable(counted) else 0
        return lambda frame_id: resting.from_approvals(count, rows, frame_id=frame_id, title=title, send=send)

    def _prep(self) -> Callable[[str], Any] | None:
        """The soonest stored meeting brief (prep_ahead.PrepAhead.ready_list: only meetings not over); None when there is
        none or the app makes no prep ahead."""
        from .persona import clock_text

        prep = getattr(self.host, "_prep_ahead", None)
        briefs = list(prep.ready_list()) if prep is not None else []
        if not briefs:
            self._prep_key = ""
            return None
        brief = briefs[0]
        self._prep_key = brief.key
        when = clock_text(brief.start, self._hour24()) if brief.start is not None else ""
        return lambda frame_id: resting.from_prep(when, brief.title, brief.who, brief.open, brief.threads, brief.points,
                                                  frame_id=frame_id, note=brief.note)

    def _drop_prep(self) -> None:
        """The owner closed the prep frame: its brief is put away (not offered again, not shown again)."""
        prep = getattr(self.host, "_prep_ahead", None)
        key, self._prep_key = self._prep_key, ""
        if prep is not None and key:
            prep.drop(key)
            logger.info("Now: a prep frame was put away")

    def _day(self) -> Callable[[str], Any] | None:
        from .config import DEFAULT_ACCOUNT

        events = getattr(self.host, "_agenda_events", None)
        if events is None:                              # not read, or not signed in: no frame about it
            return None
        now = self._now()
        hour24 = self._hour24()
        events = list(events)

        def base(frame_id: str) -> Any:
            picture = pictures.plan_picture({DEFAULT_ACCOUNT: events}, (), day=now.date(), now=now, hour24=hour24)
            return board_frames.from_picture(picture, frame_id=frame_id, now=now, hour24=hour24, title=DAY_TITLE)

        def build(frame_id: str) -> Any:
            built = base(frame_id)
            try:
                return self._with_strip(built, frame_id, events, now, hour24)
            except Exception as exc:  # noqa: BLE001 - the day as it was, with no strip
                logger.debug("Now: the Today strip was not made (%s)", type(exc).__name__)
                self._suggested = {}
                return quiet_day(built, frame_id)

        if self._answer_shows_day(base("now-day")):
            return None                                 # part 5B: an answer shows today already - never twice
        return build

    def _with_strip(self, built: Any, frame_id: str, events: list[Any], now: Any, hour24: bool) -> Any:
        """The day frame with the Today strip (day_strip): the strip takes the place of the day bar, the rows stay under it. A day
        with nothing in the strip's hours and no row is the short "Nothing booked today" frame, as before."""
        frame = built.frame if built is not None else None
        if not frame or frame.get("status", "ok") != "ok" or frame.get("kind") != "calendar":
            self._suggested = {}
            return built
        candidates = self._candidates()
        plan = self._plan_seen
        wall, zone = self._wall_zone(plan, now)
        links = getattr(getattr(self, "desk", None), "go_links", None)
        titles = dict(getattr(plan, "titles", None) or {})        # (a row's words by ref: also the rows that have a block)
        made = day_strip.build(events, wall, zone=zone, hour24=hour24, plan=plan, candidates=candidates, titles=titles,
                               token=(links.token_for if links is not None else (lambda _link: "")),
                               plan_events=plan.events if plan is not None else None)
        self._suggested = {item.ref: item for item in made.suggestions}
        rows = (frame.get("body") or {}).get("rows") or []
        none_today = all(row.get("state") == "free" for row in rows if isinstance(row, dict))
        if made.empty and none_today:
            self._suggested = {}
            return quiet_day(built, frame_id)
        body = dict(frame["body"])
        body.update(first=0, last=0, now_min=-1, ticks=[], spans=[], strip=made.strip)     # (the strip is the day bar now)
        meta = str(frame.get("meta", ""))
        if none_today:
            meta = meta.split(board_frames.DOT)[0]                  # (a day with no event: its date, never "0 events")
        if made.count:
            meta = board_frames.DOT.join(part for part in (meta, f"{made.count} suggested") if part)
        shown = dict(frame, body=body, meta=board_frames.cut(meta, board_protocol.META_CAP))
        return board_frames.Built((shown, *built.messages[1:]), built.refused, built.not_ready)

    def _wall_zone(self, plan: Any, now: Any) -> tuple[Any, str]:
        """Now as a naive wall time in the calendar's zone, and that zone ("" this PC's): the plan's, else the app's own."""
        if plan is not None and getattr(plan, "now", None) is not None:
            return plan.now, str(getattr(plan, "zone", "") or "")
        wall = getattr(self.host, "_plan_now_wall", None)
        try:
            return (wall() if callable(wall) else board_frames._wall(now)), ""  # noqa: SLF001
        except Exception:  # noqa: BLE001 - this PC's clock
            return board_frames._wall(now), ""  # noqa: SLF001

    def _candidates(self) -> list[day_strip.Candidate]:
        """The open NEXT UP rows as they would be drawn now, most pressing first, that carry no calendar mark - what the Today strip
        may suggest a block for (day_strip.suggest decides which are due soon). Pure reads, as ``next_up_rows``."""
        built = self._todos(probe=True)
        plan = self._plan_seen
        links = getattr(getattr(self, "desk", None), "go_links", None)
        found: list[day_strip.Candidate] = []
        for row in _rows_of(built) if built is not None else []:
            ref = row.get("ref")
            if row.get("state") != "open" or not ref or not row.get("text") or row.get("sched"):
                continue
            day, late = plan.due.get(ref, (None, False)) if plan is not None else (None, False)
            token = row.get("go")
            found.append(day_strip.Candidate(ref, str(row["text"]), str(row.get("summary", "")),
                                             links.resolve(token) if links is not None and token else "", day, late))
        return found

    def week_rows(self) -> list[week_view.Due]:
        """The open NEXT UP rows as they would be drawn now, most pressing first - what the CALENDAR screen puts on its days as due chips
        and may suggest a block for (week_view decides which are due in the week): each with its Go token and link, the day its due
        words name, whether it is overdue and whether a block was already asked for it (its mark). Pure reads, as ``next_up_rows``."""
        built = self._todos(probe=True)
        plan = self._plan_seen
        links = getattr(getattr(self, "desk", None), "go_links", None)
        found: list[week_view.Due] = []
        for row in _rows_of(built) if built is not None else []:
            ref = row.get("ref")
            if row.get("state") != "open" or not ref or not row.get("text"):
                continue
            day, late = plan.due.get(ref, (None, False)) if plan is not None else (None, False)
            token = str(row.get("go") or "")
            found.append(week_view.Due(ref, str(row["text"]), str(row.get("summary", "")),
                                       links.resolve(token) if links is not None and token else "", token, day, late,
                                       bool(row.get("sched"))))
        return found

    def suggestion(self, ref: str) -> day_strip.Suggestion | None:
        """The block the day frame last suggested for the row ``ref`` (what a Keep press books), or None."""
        return self._suggested.get(ref)

    def _answer_shows_day(self, built: Any) -> bool:
        """An answer's frame on the canvas is the same kind and the same day as the group's day frame (its date words,
        the meta's first part): the group's copy goes while that one shows."""
        frame = built.frame if built is not None else None
        if not frame or frame.get("kind") != "calendar":
            return False
        day = _day_words(frame)
        if not day:
            return False
        feed = self._feed()
        mine = self._group()
        for frame_id in feed.frame_ids():
            group = feed.group_of(frame_id)
            if not group or group == mine or feed.is_parked(group):
                continue
            flags = feed.flags(frame_id)
            if flags.get("closed") or flags.get("cleared"):
                continue
            other = feed.frame_message(frame_id) or {}
            if other.get("kind") == "calendar" and _day_words(other) == day:
                return True
        return False

    def next_up_marks(self) -> tuple[list[dict[str, Any]], Any, Any, Any]:
        """What an Ask answer's table or timeline needs to give an item that is a NEXT UP row that row's buttons (board.answer_match):
        (the open rows as the frame has them now - {"text", "day", "ref", "go", "host", "slots", "sched", "sched_wait"} -, the Later
        popover's choices, its picker, and today), the app's own words, never the answer's. ([], None, None, today) while there is no
        list. Pure reads: nothing is sent, the frame is not touched."""
        built = self._todos(probe=True)
        plan = self._plan_seen
        body = (getattr(built, "frame", None) or {}).get("body") or {}
        today = plan.now.date() if plan is not None and getattr(plan, "now", None) is not None else self._now().date()
        found: list[dict[str, Any]] = []
        for row in _rows_of(built) if built is not None else []:
            ref = row.get("ref")
            if row.get("state") != "open" or not row.get("text") or not (ref or row.get("go")):
                continue
            day = plan.due.get(ref, (None, False))[0] if plan is not None and ref else None
            mark = {key: row[key] for key in ("ref", "go", "host", "slots", "sched", "sched_wait") if row.get(key)}
            found.append(dict(mark, text=row["text"], day=day))
        return found, body.get("later"), body.get("pick"), today

    def next_up_rows(self) -> list[dict[str, Any]]:
        """The open rows of the NEXT UP list as it would be drawn now, for typed or said Later and Schedule (next_up_ui.NextUp.say):
        {"ref", "text", "summary", "link"} - the link is the row's Go as the desk's table has it ("" none). Pure reads: nothing
        is sent, the frame is not touched."""
        built = self._todos(probe=True)
        links = getattr(getattr(self, "desk", None), "go_links", None)
        found: list[dict[str, Any]] = []
        for row in _rows_of(built) if built is not None else []:
            if row.get("state") != "open" or not row.get("ref") or not row.get("text"):
                continue
            token = row.get("go")
            found.append({"ref": row["ref"], "text": row["text"], "summary": row.get("summary", ""),
                          "link": links.resolve(token) if links is not None and token else ""})
        return found

    def _todos(self, probe: bool = False) -> Any:
        from . import actions

        host = self.host
        todos = [action for action in getattr(host, "_actions", ()) or () if action.kind == actions.TODO]
        deadlines = list(getattr(host, "_merged_deadlines", ()) or ())
        mine = todo_notion.view_of(host)                # the owner's Notion to-do database, when it is on and read (part 2)
        if mine is not None and mine.replaces:
            deadlines = []                              # (the DEADLINES panel, the day plan and Ask keep their own inputs)
        notion, note = (mine.rows, mine.note) if mine is not None else ((), "")
        store = getattr(host, "_store", None)
        statuses = {}
        for action in todos:
            record = store.get(action.id) if store is not None else None
            if record:
                statuses[action.id] = str(record.get("status", ""))
        now = self._now()
        ticked = todo_done.done_keys(host)              # the deadlines the owner ticked on the board
        read_at = todo_rescan.as_of(host)               # when the sources were last read: "as of 2:10 PM" (part 3)
        hour24 = self._hour24()
        links = getattr(getattr(self, "desk", None), "go_links", None)
        go = go_links.todo_go(host, links) if links is not None else None     # (Go: the desk's own table of links)
        rundown = getattr(host, "rundown", None)
        made = rundown.current(getattr(host, "_briefing", None)) if rundown is not None else None
        top = rundown.next_up_items(made) if made is not None and hasattr(rundown, "next_up_items") else []
        plan = None                                     # Later and Schedule (part 3a): what the app keeps and the free times
        controller = getattr(host, "next_up", None)
        if controller is not None:
            try:
                plan = controller.plan(hour24)
            except Exception as exc:  # noqa: BLE001 - the list without Later and Schedule
                logger.debug("Now: Later and Schedule were not read (%s)", type(exc).__name__)
        built = board_frames.from_todos(todos, deadlines, frame_id="now-todos", now=now, statuses=statuses,
                                        done_keys=ticked, as_of=read_at, hour24=hour24, notion=notion, note=note, go=go,
                                        briefing=top, next_up=True, plan=plan)
        self._plan_seen = plan
        if (built.frame or {}).get("status") != "ok":
            return None                                 # nothing to do: no frame at rest
        if probe:
            return built                                # (the rows as they are now: nothing is noted, nothing sent)

        def build(frame_id: str) -> Any:
            made_now = board_frames.from_todos(todos, deadlines, frame_id=frame_id, now=now, statuses=statuses,
                                               done_keys=ticked, as_of=read_at, hour24=hour24, notion=notion, note=note,
                                               go=go, briefing=top, next_up=True, plan=plan)
            hidden = frozenset(plan.hidden_titles) if plan is not None else frozenset()   # (put off to later: not drawn again)
            self._listed = (frozenset(go_links.title_key(row.get("text", "")) for row in _rows_of(made_now)) | hidden) - {""}
            if top and hasattr(rundown, "note_next_up"):
                rundown.note_next_up(frame_id, top, made_now)      # (a press on a row's own buttons finds its item)
            return made_now

        return build

    def _hackathons(self) -> Callable[[str], Any] | None:
        """The Hackathons frame (hackathons.Hackathons.view: the radar's open rows that are not put off to later, at most 4); None
        while there is none, Documents are off or the sheet is not there. Pure reads of what the app holds; nothing is sent."""
        controller = getattr(self.host, "hackathons", None)
        if controller is None:
            return None
        plan = None
        later = getattr(self.host, "next_up", None)
        if later is not None:
            try:
                plan = later.plan(self._hour24())
            except Exception as exc:  # noqa: BLE001 - no Later's words: no card could offer it, so no frame
                logger.debug("Now: Later's words were not read for the hackathons (%s)", type(exc).__name__)
        if plan is None:
            return None
        today = plan.now.date()
        view = controller.view(plan, today)
        links = getattr(getattr(self, "desk", None), "go_links", None)
        if not view.cards or links is None:
            return None
        return lambda frame_id: board_frames.from_hackathons(view.cards, total=view.total, later=view.later, frame_id=frame_id,
                                                             today=today, plan=plan, token=links.token_for)

    def _agents_changed(self) -> None:
        self._agents_at = None
        hacks = getattr(self.host, "hackathons", None)       # (a radar run may have landed rows: the sheet is read again)
        if hacks is not None and hasattr(hacks, "invalidate"):
            hacks.invalidate()

    def _agents(self) -> Callable[[str], Any] | None:
        standing = getattr(self.host, "standing", None)
        if standing is None:
            return None
        now = self._clock()
        if self._agents_at is None or now - self._agents_at >= AGENTS_FRESH_S:
            self._agent_lines, self._agents_at = list(standing.agent_lines()), now
        lines = list(self._agent_lines)
        if not lines:
            return None
        return lambda frame_id: resting.from_agents(lines, frame_id=frame_id)

    # ---- the group on the canvas -------------------------------------------------------------------------------------

    def _feed(self) -> Any:
        return self.desk.feed

    def _group(self) -> str:
        return self._feed().group_for(self._answer) if self._answer else ""

    def on_canvas(self) -> bool:
        """The group is on the canvas: there, landed, and at least one of its frames neither closed nor cleared."""
        feed = self._feed()
        group = self._group()
        if not group or feed.is_parked(group):
            return False
        return any(not feed.flags(frame_id).get("closed") and not feed.flags(frame_id).get("cleared")
                   for frame_id in feed.group_order(group))

    def can_show(self) -> bool:
        """The corner's "Now" button can work: the page is up, the group is not on the canvas, no Clear's Bring back
        is offered (that brings it back), and something could be in it."""
        if not self._started or self.canvas.fallen() or self.on_canvas() or self._feed().clearing():
            return False
        now = self._clock()
        if self._has_at is None or now - self._has_at >= SYNC_MS / 1000:    # (the corners ask twice a second)
            self._has, self._has_at = bool(self.entries()), now
        return self._has

    def start(self) -> None:
        """The page is ready (the first time): the group goes up, then is kept current."""
        if self._started:
            return
        self._started = True
        self.show()
        self._timer.start()

    def show(self) -> bool:
        """The group, made again (a new round: a frame the owner closed comes back too). False: nothing to show."""
        entries = self.entries()
        if not entries or self.on_canvas():
            return False
        self._round += 1
        self._answer = f"now:{self._round}"
        self._ids, self._closed = {}, set()
        self.counts["shown"] = self.counts.get("shown", 0) + 1
        self._put(entries, first=True)
        logger.info("Now: up with %d frame(s)", len(self._ids))
        self._publish_next_up()
        return bool(self._ids)

    def rest(self, resting: bool) -> None:
        """The window is not up (True): the timer rests; up again: it runs, with a refresh at once."""
        if not self._started:
            return
        if resting:
            self._timer.stop()
        elif not self._timer.isActive():
            self._timer.start()
            self.refresh()

    def refresh(self) -> None:
        """The group kept current (see ``_refresh``), then the Briefing group told what the NEXT UP frame lists."""
        self._refresh()
        self._publish_next_up()

    def _publish_next_up(self) -> None:
        """While the NEXT UP frame is up on the canvas, the app (``host._next_up_keys``) is told the titles it lists, so the
        Briefing group does not draw them again; when it is not up (cleared, closed, made room for) the app is told none, so
        the Briefing group shows them all. The Briefing group is drawn again only when that changes."""
        host = self.host
        up = self._started and "todos" in self._ids and self.on_canvas()
        keys = self._listed if up else None
        if getattr(host, "_next_up_keys", None) == keys or not hasattr(host, "_next_up_keys"):
            return
        host._next_up_keys = keys
        rundown = getattr(host, "rundown", None)
        try:
            if rundown is not None:
                rundown.post_board(getattr(host, "_briefing", None))
        except Exception as exc:  # noqa: BLE001 - the Briefing group stays as it was
            logger.debug("Now: the Briefing group was not redrawn (%s)", type(exc).__name__)

    def _refresh(self) -> None:
        """While the group is on the canvas: each source as it is now (see the module doc). Never up yet this session
        (nothing was there when the page came up): it goes up as soon as something is (the resilience review's M2)."""
        if not self._started or self.canvas.fallen() or self._feed().clearing():
            return
        if not self._answer:
            self.show()
            return
        if not self.on_canvas():
            return
        feed = self._feed()
        on_board = set(feed.frame_ids())
        for source, frame_id in list(self._ids.items()):
            if frame_id not in on_board or feed.flags(frame_id).get("closed"):
                # the owner closed it (or it left for room): it stays away until the group comes back
                if source == "prep" and feed.flags(frame_id).get("closed"):
                    self._drop_prep()                           # his Close on a prep frame puts that brief away
                if source == "review" and feed.flags(frame_id).get("closed") and hasattr(self.host, "close_weekly_review"):
                    self.host.close_weekly_review(refresh=False)  # his Close on the review: it is not held (nor shown for that week) again
                self._closed.add(source)
                del self._ids[source]
        entries = {source: build for source, build in self.entries().items() if source not in self._closed}
        messages: list[dict[str, Any]] = []
        for source in [source for source in self._ids if source not in entries]:
            messages += feed.remove(self._ids.pop(source))     # nothing left to say: its frame goes
        if messages:
            self.desk._send(messages)  # noqa: SLF001 - the desk's own send (its counts, the canvas, the wall)
        if self.on_canvas():
            self._put(entries, first=False)

    def _put(self, entries: dict[str, Callable[[str], Any]], *, first: bool) -> None:
        desk, feed = self.desk, self._feed()
        if desk.ensure_board() is None:
            return
        # No time on the group's head (the walkthrough of 2026-11-28: "NOW 3:40 AM" was when the app started, read as
        # stale while every frame was current): the group is always now, and the top bar has the clock.
        when = ""
        below = first and bool(feed.groups())
        messages: list[dict[str, Any]] = []
        for rank, source in enumerate(SOURCES + tuple(source for source in entries if source not in SOURCES)):
            build = entries.get(source)
            if build is None:
                continue
            frame_id = feed.frame_id(self._answer, source)
            try:
                built = build(frame_id)
            except Exception as exc:  # noqa: BLE001 - one frame that can't be built never stops the others
                logger.debug("Now: a frame was not built (%s)", type(exc).__name__)
                continue
            if built is None or not built.messages:
                continue
            put = feed.put(self._answer, source, built.messages, when=when, topic=TOPIC, rank=float(rank),
                           again=not first, below=below, rest=True)
            if frame_id in feed.frame_ids():
                self._ids[source] = frame_id
            messages += put
        feed.quiet_changed(self._ids.values())          # the changed light, never its sound
        group = self._group()
        if group:
            desk.quiet_groups.add(group)                # nor the landing sounds of a group nobody asked for
        if messages:
            desk._send(messages)  # noqa: SLF001

    def shutdown(self) -> None:
        self._timer.stop()


__all__ = ["DAY_TITLE", "NowController", "SOURCES", "SYNC_MS", "TOPIC"]
