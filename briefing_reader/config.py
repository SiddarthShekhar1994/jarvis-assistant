"""Configuration, application paths and logging for briefing-reader.

Settings come from four places:

* ``.env`` in the project folder, loaded into the process environment without
  overriding variables that are already set: ``NOTION_TOKEN`` and
  ``BRIEFING_PAGE_ID`` (both required; there is no default page);
* the environment itself;
* ``config.toml`` in the project root for voice, prompt, polling, section,
  Google Calendar, proposed-action (heading names, the extra hosts a card's
  Open may open, the hidden Undo hold after Send / Cancel event, the recipient domains that need
  no extra confirmation), account (``[accounts.<alias>]``: which service acts for
  "work" / "personal" and what it may do), schedule, hotkey,
  agenda, display, Ask Jarvis (``[ask]``, off by default), assistant (``[assistant]``: how
  Jarvis speaks on his own), LIVE view (``[live]``: the tab that shows every step Jarvis
  takes, on screen only), screen (``[ui]``: how much the hologram moves), other AI apps (``[mcp]``: the
  read-only ``--mcp`` mode, off by default) and Outlook (``[microsoft]``: the client id of the owner's own app
  registration, for ``[accounts.<alias>]`` tables with ``backend = "microsoft"``; empty by default) and the short
  briefing rundown (``[briefing]``: rundown.py) options. Which
  Google or Microsoft account an alias is never goes here: the sign-ins live in %LOCALAPPDATA%\\briefing-reader;
* ``settings.json`` in that data folder (overrides.py): the comfort settings changed in the app's Settings, merged
  into config.toml's values before the parsers run (config.toml < settings.json; never an ``enabled``).

A bad setting never stops the app: invalid values are logged as warnings and
replaced by their defaults. The Notion token is never logged. As soon as it is
read it is registered with :class:`RedactingFilter`, which is attached to every
handler that :func:`setup_logging` installs.

This module is Qt-free and needs only the standard library and python-dotenv.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import math
import os
import re
import sys
import tempfile
import threading
import time
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType, TracebackType
from typing import Any
from urllib.parse import urlsplit

from . import APP_NAME
from .desktop.backend import ROOT_FOLDERS as DESKTOP_FOLDERS
from .hotkey import DEFAULT_COMBO, normalize_combo
from .runstate import DEFAULT_SLOTS, parse_time_of_day

logger = logging.getLogger(__name__)

# No built-in page: BRIEFING_PAGE_ID must be set. "" means missing (or not a page id),
# and the app then says so instead of fetching anything.
DEFAULT_PAGE_ID = ""
DEFAULT_NOTION_VERSION = "2022-06-28"
PROJECT_ROOT = Path(__file__).resolve().parent.parent

CONFIG_FILE_NAME = "config.toml"
ENV_FILE_NAME = ".env"
LOG_FILE_NAME = "briefing-reader.log"
LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s [%(threadName)s] %(message)s"
# Quick fixes 2026-12-06: one file a day (briefing-reader-YYYY-MM-DD.log), never renamed, kept LOG_KEEP_DAYS. The old
# 1 MB x 6 rotation lost its backups when ~300 process starts a day each tried to rename the same open file, and it
# kept only ~55 h. Past LOG_DAY_MAX_BYTES in one day (a runaway) only warnings and errors are still written.
LOG_KEEP_DAYS = 14
LOG_DAY_MAX_BYTES = 25_000_000
_FILE_APPEND_DATA = 0x0004                          # Windows access: append only (DailyFileHandler._open)
_FILE_SHARE_ALL = 0x0001 | 0x0002 | 0x0004          # share read, write, delete: no process ever blocks another
_OPEN_ALWAYS = 4
_FILE_ATTRIBUTE_NORMAL = 0x80
REDACTED = "[REDACTED]"

# Edge neural voices accept roughly half to double speed; SAPI clamps on its own.
RATE_RANGE = (-50, 100)
VOLUME_RANGE = (-100, 100)

# Jarvis's voice (owner decision 2026-11-12): "local" = made on this PC (Kokoro-82M, local_voice.py), with the Windows
# voice when it can't run - never Microsoft's online voice; "online" = edge-tts with the Windows voice as before.
VOICE_ENGINE_LOCAL, VOICE_ENGINE_ONLINE = "local", "online"
VOICE_ENGINES = (VOICE_ENGINE_LOCAL, VOICE_ENGINE_ONLINE)
# The local voice's English voices (Kokoro-82M v1.0: a = American, b = British; f = female, m = male).
LOCAL_VOICES = ("af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica", "af_kore", "af_nicole", "af_nova",
                "af_river", "af_sarah", "af_sky", "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam",
                "am_michael", "am_onyx", "am_puck", "am_santa", "bf_alice", "bf_emma", "bf_isabella", "bf_lily",
                "bm_daniel", "bm_fable", "bm_george", "bm_lewis")
DEFAULT_LOCAL_VOICE = "bm_george"     # owner's pick 2026-11-12: British male
KEEP_WARM_RANGE = (0, 1440)           # minutes the local voice stays loaded after he last spoke; 0 = while Jarvis runs

DEFAULT_CLIENT_SECRET = "google_client_secret.json"
DEFAULT_ACTIONS_HEADING = "Proposed actions"
DEFAULT_DEADLINE_KEYWORDS = ("due", "deadline", "exam", "midterm", "final", "quiz", "submit",
                             "submission", "assignment", "lab report", "application")
CLOCK_12H = "12h"
CLOCK_24H = "24h"
MOTION_LIVELY = "lively"       # [ui] motion: screen changes wipe and assemble, the start-up plays
MOTION_CALM = "calm"           # slower, fewer effects (fades only)
MOTION_OFF = "off"             # no entrance or transition effects
MOTION_CHOICES = (MOTION_LIVELY, MOTION_CALM, MOTION_OFF)
SOUNDS_SOFT = "soft"           # [look] sounds: Jarvis's soft sounds made in code (sounds.py)
SOUNDS_OFF = "off"             # none of them ("Hey Jarvis"'s chime keeps its own rules)
SOUNDS_CHOICES = (SOUNDS_SOFT, SOUNDS_OFF)
# What an account may do (google_auth.FEATURE_SCOPES has the scopes of each): "calendar" answers
# invitations and moves or cancels events; "gmail_send" sends the replies and emails you approve;
# "gmail_read" lets Ask Jarvis read the Gmail threads your request is about (read only; never used
# to send, and nothing it reads is saved or logged); with the productivity bundle it also covers the
# follow-up list's header scan (headers only, last 14 days), meeting prep reads and nudge drafts.
# gmail_tidy: a standing rule may star, label or archive the mail it matched (its own sign-in per account).
ACCOUNT_FEATURES = ("calendar", "gmail_send", "gmail_read", "gmail_tidy")
BACKEND_GOOGLE = "google"
BACKEND_COMPOSIO = "composio"     # accepted, but not built into this version
BACKEND_MICROSOFT = "microsoft"   # an Outlook / Microsoft account (ms_auth, outlook, outlook_actions)
ACCOUNT_BACKENDS = (BACKEND_GOOGLE, BACKEND_COMPOSIO, BACKEND_MICROSOFT)
# What a Microsoft account may do: "calendar" puts its events in the Day view beside the personal Google calendar's and
# lets its calendar cards change it on the owner's click; "mail_read" lets Jarvis read its inbox's headers and snippets
# (outlook.OutlookMailReader). Both by default. Its Reply / Email cards send on Send whatever the features say (its
# sign-in asks for Mail.Send).
MICROSOFT_FEATURES = ("calendar", "mail_read")
MICROSOFT_TENANTS = ("common", "consumers", "organizations")
_GUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
DEFAULT_ACCOUNT = "personal"
UNDO_SECONDS_RANGE = (3, 30)

_MISSING = object()
_KNOWN_TABLES = ("voice", "prompt", "polling", "sections", "notion", "calendar", "actions",
                 "accounts", "schedule", "hotkey", "agenda", "display", "ask", "research", "assistant", "live",
                 "productivity", "ui", "meetings", "desktop", "agent", "talk", "instant", "standing", "look",
                 "docs", "wake", "mcp", "microsoft", "local_model", "briefing", "todo", "coder", "autonomy", "review")
# Library loggers kept at WARNING, also under --debug. The Google sign-in libraries log the
# authorization code, the access token and the refresh token at DEBUG (requests_oauthlib),
# before Jarvis could register them for redaction, so they never get DEBUG here.
_QUIET_LOGGERS = ("urllib3", "asyncio", "aiohttp", "comtypes", "charset_normalizer",
                  "requests_oauthlib", "oauthlib", "google_auth_oauthlib", "google.auth",
                  "google_auth_httplib2", "google.oauth2", "httplib2")
# Silenced (only CRITICAL): googleapiclient logs request URLs (calendar ids, which can be an
# address, and event ids) in its retry warnings and response bodies in its errors; gcal.py
# logs its own safe line for every failure.
_SILENT_LOGGERS = ("googleapiclient",)
_HANDLER_TAG = "_briefing_reader_handler"
_MIN_SECRET_LEN = 8


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class VoiceConfig:
    voice: str = "en-GB-RyanNeural"   # the online voice (engine = "online")
    rate: str = "+0%"             # validated ^[+-]\d+%$, else default + warning
    volume: str = "+0%"           # same validation
    offline_voice: str = ""       # substring of a SAPI voice name (any case); "" = system default
    section_gap_ms: int = 600     # silence between sections
    divider_pause_ms: int = 900   # silence for a divider
    engine: str = VOICE_ENGINE_LOCAL          # VOICE_ENGINES: "local" (this PC) or "online" (Microsoft's edge-tts)
    local_voice: str = DEFAULT_LOCAL_VOICE    # one of LOCAL_VOICES
    keep_warm_minutes: int = 0                # the local voice is let go after this many quiet minutes; 0 = never
    quiet_in_calls: bool = True               # captions only while another app uses the microphone (calls.py)


@dataclass(frozen=True)
class PromptConfig:
    later_short_minutes: int = 10
    later_long_minutes: int = 30
    ignore_after_seconds: int = 120
    refocus_on_reprompt: bool = False   # re-prompts after Later stay on top, no focus steal


@dataclass(frozen=True)
class PollingConfig:
    interval_seconds: int = 60
    timeout_minutes: int = 15


def _empty_mapping() -> Mapping[str, str]:
    return MappingProxyType({})


@dataclass(frozen=True)
class SectionsConfig:
    ignore: tuple[str, ...] = ("Ignore",)   # heading names skipped unless "Read everything"
    # Heading -> spoken name. Keys keep the user's spelling; look them up
    # case-insensitively. hash=False keeps the frozen dataclass hashable.
    announce: Mapping[str, str] = field(default_factory=_empty_mapping, hash=False)

    def __post_init__(self) -> None:
        if not isinstance(self.ignore, tuple):
            object.__setattr__(self, "ignore", tuple(self.ignore))
        if not isinstance(self.announce, MappingProxyType):
            object.__setattr__(self, "announce", MappingProxyType(dict(self.announce)))


@dataclass(frozen=True)
class CalendarConfig:
    enabled: bool = True
    # load_config resolves a relative path against the project root.
    client_secret_path: Path = Path(DEFAULT_CLIENT_SECRET)
    calendar_id: str = "primary"


@dataclass(frozen=True)
class ActionsConfig:
    headings: tuple[str, ...] = (DEFAULT_ACTIONS_HEADING,)   # "Proposed actions" heading names
    # Extra https hosts a card's Open may open, besides actions.BUILTIN_LINK_HOSTS:
    # "name.tld" exactly or "*.name.tld" for every subdomain (casefolded).
    link_hosts: tuple[str, ...] = ()
    # Seconds a Send (Reply / Email) or Cancel event is held after the click before the call to Google:
    # the card shows "Sent" / "Cancelled" with Undo at once (no number anywhere); Undo during the hold
    # sends nothing. Calendar changes (Approve, Add block, Accept / Decline / Maybe, Move) act at once
    # and their Undo reverses them for 10 minutes instead.
    undo_seconds: int = 5
    # Recipient domains whose addresses never need the NEW RECIPIENT confirmation ("example.edu"
    # covers its subdomains too); casefolded. Empty by default.
    trusted_domains: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for name in ("headings", "link_hosts", "trusted_domains"):
            value = getattr(self, name)
            if not isinstance(value, tuple):
                object.__setattr__(self, name, tuple(value))


@dataclass(frozen=True)
class AccountConfig:
    """One ``[accounts.<alias>]`` table: which service acts for the alias and what it may do."""

    alias: str
    backend: str = BACKEND_GOOGLE                     # "google"; "microsoft" (Outlook); "composio" is not built yet
    features: tuple[str, ...] = ("calendar",)         # ACCOUNT_FEATURES (MICROSOFT_FEATURES for "microsoft")

    def __post_init__(self) -> None:
        if not isinstance(self.features, tuple):
            object.__setattr__(self, "features", tuple(self.features))


def _default_accounts() -> Mapping[str, AccountConfig]:
    return MappingProxyType({DEFAULT_ACCOUNT: AccountConfig(DEFAULT_ACCOUNT)})


@dataclass(frozen=True)
class ScheduleConfig:
    # When the AM / PM tasks run, 24-hour "HH:MM". The tasks pass their own times
    # with --slots; these are the fallback (manual starts, older tasks).
    am: str = DEFAULT_SLOTS["AM"]
    pm: str = DEFAULT_SLOTS["PM"]

    @property
    def slots(self) -> dict[str, str]:
        """{"AM": "10:12", "PM": "23:42"}, as runstate.slot_for takes them."""
        return {"AM": self.am, "PM": self.pm}


@dataclass(frozen=True)
class HotkeyConfig:
    enabled: bool = True
    combo: str = DEFAULT_COMBO     # canonical spelling, e.g. "ctrl+alt+j"


@dataclass(frozen=True)
class AgendaConfig:
    evening_from_hour: int = 18                                # from then on TODAY shows tomorrow
    deadline_days: int = 14                                    # how far ahead DEADLINES looks
    calendars: tuple[str, ...] = ("primary",)                  # calendar ids listed in TODAY
    deadline_keywords: tuple[str, ...] = DEFAULT_DEADLINE_KEYWORDS   # calendar titles that are deadlines

    def __post_init__(self) -> None:
        for name in ("calendars", "deadline_keywords"):
            value = getattr(self, name)
            if not isinstance(value, tuple):
                object.__setattr__(self, name, tuple(value))


@dataclass(frozen=True)
class DisplayConfig:
    clock: str = CLOCK_12H     # times on screen: "12h" (1:05 PM) or "24h" (13:05); speech stays 12-hour

    @property
    def hour24(self) -> bool:
        return self.clock == CLOCK_24H


@dataclass(frozen=True)
class UiConfig:
    """``[ui]``: how the hologram moves. ``motion`` is "lively" (screen changes wipe and assemble, the
    start-up plays), "calm" (slower, fewer effects) or "off" (no entrance or transition effects; Windows'
    "Show animations in Windows" off counts as off too). true / false are read as "lively" / "off"."""

    motion: str = MOTION_LIVELY


@dataclass(frozen=True)
class LookConfig:
    """``[look]``: the new look's switches. ``sounds`` is "soft" (the few soft sounds made in code, silent whenever
    quiet is wanted) or "off" (true / false read as "soft" / "off"); Settings > Look can also turn them off on this
    PC. ``board`` false keeps Home as it was (no board beside the conversation). ``second_screen`` true shows Jarvis
    on a second monitor (also Settings > Look)."""

    sounds: str = SOUNDS_SOFT
    board: bool = True
    second_screen: bool = False


# Ask Jarvis ([ask]): the planner is your own signed-in Claude Code CLI on your claude.ai plan.
# "sonnet", "haiku", "opus" or a full model name; never anything that starts with "-".
_MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\[\]-]{0,79}")
ASK_RANGES = {"timeout_seconds": (30, 300), "max_turns": (1, 8), "max_per_hour": (0, 120),
              "max_per_day": (0, 500), "days_back": (0, 7), "days_ahead": (1, 60), "max_cards": (1, 8)}


@dataclass(frozen=True)
class AskConfig:
    """``[ask]``: Ask Jarvis, off by default. Bad values become the default with a warning."""

    enabled: bool = False          # opt-in; needs your own signed-in Claude Code (claude.ai plan)
    model: str = "sonnet"          # "haiku" uses less of your plan
    timeout_seconds: int = 90      # one planner run (30..300)
    max_turns: int = 4             # 1..8
    max_per_hour: int = 0          # planner runs an hour (an Ask that reads mail is two runs), 0..120; 0 = no limit
    max_per_day: int = 0           # planner runs a day, 0..500; 0 = no limit
    days_back: int = 1             # calendar context: from this many days back (0..7) ...
    days_ahead: int = 14           # ... to this many days ahead (1..60)
    calendars: tuple[str, ...] = ("primary",)   # the calendar ids read for each account
    max_cards: int = 8             # proposals shown per Ask (1..8)
    hardened_flags: bool = True    # add --safe-mode --restricted when this Claude Code has them
    read_mail: bool = True         # read the Gmail threads a request is about (accounts with gmail_read)

    def __post_init__(self) -> None:
        if not isinstance(self.calendars, tuple):
            object.__setattr__(self, "calendars", tuple(self.calendars))


# Web research ([research]): a separate run of the same Claude Code whose only tools are web search
# and web fetch, given only the owner's words and today's date (briefing_reader.ask.research).
RESEARCH_RANGES = {"timeout_seconds": (30, 300), "max_searches": (1, 8), "max_fetches": (0, 8),
                   "max_per_hour": (1, 30), "max_per_day": (1, 100), "max_sources": (1, 6)}


@dataclass(frozen=True)
class ResearchConfig:
    """``[research]``: web research (part of Ask; needs [ask] enabled). Bad values become the default
    with a warning."""

    enabled: bool = True           # needs [ask] enabled
    planner_may_ask: bool = True   # the Ask planner may hand a request to web research
    model: str = "sonnet"
    timeout_seconds: int = 120     # one research run (30..300)
    max_searches: int = 4          # web searches per run (1..8)
    max_fetches: int = 4           # page reads per run (0..8); 0 = search only (WebFetch not offered)
    max_per_hour: int = 6          # research runs (each also counts as an Ask planner run), 1..30
    max_per_day: int = 20          # 1..100
    max_sources: int = 5           # sources shown as Open cards (1..6)

    @property
    def max_turns(self) -> int:
        """The run's --max-turns: every allowed search and page read, the answer and one spare."""
        return self.max_searches + self.max_fetches + 2


# How Jarvis addresses the owner: a letter, then letters, spaces, . ' - (20 characters at most).
ADDRESS_RE = re.compile(r"[A-Za-z][A-Za-z .'-]{0,19}")


@dataclass(frozen=True)
class AssistantConfig:
    """``[assistant]``: how Jarvis talks on his own. Bad values become the default with a warning."""

    speak: bool = True             # false: never speaks on his own (the briefing still plays on Play)
    address: str = "sir"           # "Good morning, sir."; "" for no form of address
    greet: bool = True             # a short random greeting each time Jarvis is opened
    greeting_context: bool = True  # the greeting may add one safe fact (proposals waiting, next event)
    speak_replies: bool = True     # speak Ask's answers (and "One moment, sir" while it plans)
    speak_results: bool = True     # speak what happened after an approved card was carried out
    scheduled_prompt: bool = False   # true: scheduled runs show the classic "Hear it now?" prompt


LIVE_OPEN_TAB = "tab"
LIVE_OPEN_WINDOW = "window"
LIVE_OPEN_OFF = "off"
LIVE_OPEN_CHOICES = (LIVE_OPEN_TAB, LIVE_OPEN_WINDOW, LIVE_OPEN_OFF)


@dataclass(frozen=True)
class LiveConfig:
    """``[live]``: the LIVE tab (every step Jarvis takes, on screen only; never saved or logged).
    Bad values become the default with a warning."""

    enabled: bool = True           # the LIVE tab and its stream (false: no tab, nothing recorded)
    auto_open: str = LIVE_OPEN_TAB   # "tab" | "window" | "off" (true -> "tab", false -> "off" accepted)
    background: bool = True        # the rolling "Background reads" row (agenda, event checks, sign-ins...)
    text: bool = True              # keep the text blocks (false: only their sizes)
    pictures: bool = True          # email, calendar and web search pictures in LIVE, drawn on this PC
    # pictures of the pages a web research read or cites: the only part that uses the network
    page_snapshots: bool = True


# The productivity bundle ([productivity]): plan my day, meeting prep, follow-ups and memory. Off in
# the public config.toml; JARVIS_PRODUCTIVITY_ENABLED (e.g. in the gitignored .env) turns it on per PC.
PRODUCTIVITY_RANGES = {"max_memory": (10, 200), "plan_max_blocks": (1, 8), "plan_min_free_minutes": (30, 240),
                       "prep_lead_minutes": (5, 60), "prep_offers_per_day": (0, 20), "prep_max_offer_guests": (1, 50),
                       "prep_max_guests": (1, 10), "prep_lookback_days": (3, 14), "scan_days": (3, 14),
                       "scan_every_minutes": (15, 240), "scan_max_threads": (20, 300), "waiting_after_hours": (1, 72),
                       "owed_after_days": (1, 13), "followups_shown": (1, 20), "max_runs_per_day": (1, 60),
                       "reserve_ask_runs": (0, 10)}
PRODUCTIVITY_TIMES = ("plan_offer_until", "day_start", "day_end", "quiet_from", "quiet_until")
DEFAULT_PREP_SKIP_WORDS = ("focus", "lunch", "commute", "gym", "break", "hold", "ooo", "out of office")


@dataclass(frozen=True)
class ProductivityConfig:
    """``[productivity]``: off by default; inert unless [ask] is on too. Bad values become the
    default with a warning. Times are 24-hour "HH:MM"."""

    enabled: bool = False
    memory: bool = True                # the MEMORY tab, "remember that ...", notes given to the planner
    memory_suggestions: bool = True    # Jarvis may suggest a note; kept only when you click
    max_memory: int = 100              # notes kept (10..200)
    plan_offer: bool = True            # "Shall I plan your day, sir?" after the AM briefing
    plan_offer_until: str = "13:30"    # no plan offer after this time
    day_start: str = "08:00"           # plan blocks only between these times
    day_end: str = "22:00"
    plan_max_blocks: int = 5           # 1..8
    plan_min_free_minutes: int = 60    # 30..240
    prep_offers: bool = True           # offer a brief before a meeting with guests
    prep_lead_minutes: int = 15        # 5..60
    prep_offers_per_day: int = 8       # 0..20
    prep_max_offer_guests: int = 8     # 1..50
    prep_max_guests: int = 5           # 1..10
    prep_lookback_days: int = 14       # 3..14, never past scan_days
    prep_other_accounts: bool = False
    prep_skip_words: tuple[str, ...] = DEFAULT_PREP_SKIP_WORDS   # casefolded
    prep_speak_minimized: bool = True
    minimized_check: bool = True
    followups: bool = True
    scan_days: int = 14                # 3..14
    scan_every_minutes: int = 30       # 15..240
    scan_max_threads: int = 150        # 20..300; the normal limit: when there are more, read on up to 300
    waiting_after_hours: int = 20      # 1..72
    owed_after_days: int = 3           # 1..13
    followups_shown: int = 6           # 1..20
    quiet_from: str = "22:00"
    quiet_until: str = "08:00"
    max_runs_per_day: int = 20         # 1..60
    reserve_ask_runs: int = 3          # 0..10

    def __post_init__(self) -> None:
        if not isinstance(self.prep_skip_words, tuple):
            object.__setattr__(self, "prep_skip_words", tuple(self.prep_skip_words))


@dataclass(frozen=True)
class MeetingsConfig:
    """``[meetings]``: meeting recording (off by default; JARVIS_MEETINGS_ENABLED overrides ``enabled``).
    Recording starts only from the owner's click after the consent tick; the devices are picked in
    Settings > Meetings (the Windows defaults are followed otherwise)."""

    enabled: bool = False
    device: str = "auto"            # writing a meeting down: one of SPEECH_DEVICES
    live: bool = False              # the live meeting helper (meeting_live): off until the owner turns it on
    live_model: str = "distil-large-v3"   # its speech model (one of TALK_MODELS)
    live_claude: bool = True        # live checks and running notes may use Claude (False: local only)


DEFAULT_HUD_KEY = "ctrl+alt+h"     # owner decision D1: the HUD key, separate from the window key ([hotkey] combo)
UNDO_DAYS_RANGE = (1, 30)


@dataclass(frozen=True)
class DesktopConfig:
    """``[desktop]``: Jarvis on your desktop (off by default; JARVIS_DESKTOP_ENABLED overrides ``enabled``). Off means
    no Desktop slot, no HUD, no hooks and no new key; on, nothing works until the owner accepts the first-run card.
    ``hud_key`` is never the window key ([hotkey] combo): that combo is refused at load with a warning."""

    enabled: bool = False
    folders: tuple[str, ...] = DESKTOP_FOLDERS     # the known folders Jarvis may look in (owner decision D2)
    extra_folders: tuple[str, ...] = field(default=(), repr=False)   # absolute folders under your user folder
    hide_from_capture: bool = True                 # the HUD is left out of screenshots and screen sharing (D7)
    screenshots_dir: str = field(default="", repr=False)   # "" = Jarvis\Screenshots in your user folder (D8)
    undo_days: int = 7                             # how long Undo is offered, 1..30 days (D9)
    hud_key: str = DEFAULT_HUD_KEY                 # canonical spelling; "" = no HUD key (the Dock still switches)
    apps: bool = False                             # work inside apps (Phase 3)

    def __post_init__(self) -> None:
        for name in ("folders", "extra_folders"):
            value = getattr(self, name)
            if not isinstance(value, tuple):
                object.__setattr__(self, name, tuple(value))


# Jarvis, a true agent ([agent]): a task worked out step by step by the owner's Claude Code over Jarvis's own tools.
AGENT_RANGES = {"max_turns": (5, 1000), "max_minutes": (1, 240), "tasks_per_day": (1, 200),
                "max_pages": (5, 400), "max_actions": (10, 1000), "max_sends": (1, 50)}
AGENT_EFFORTS = ("", "low", "medium", "high", "xhigh", "max")      # "" = Claude Code's default
AGENT_SEARCH_ENGINES = ("duckduckgo", "bing", "google")
# What a task may read of the owner's things ([agent] private): an entry that is none of these grants nothing.
AGENT_PRIVATE = ("calendar", "contacts", "memory", "mail", "files")


@dataclass(frozen=True)
class AgentConfig:
    """``[agent]``: Jarvis working through a task (off by default; JARVIS_AGENT_ENABLED overrides ``enabled``; it also
    needs [desktop] and [ask] on: agent.policy.agent_on). Off means no endpoint, nothing started and no new word in any
    prompt or schema. Bad values become the default with a warning, but for ``private``: one that is not a list grants
    nothing. The workspace's warnings never name its value."""

    enabled: bool = False
    model: str = "opus"            # judgement matters more than speed in a task; quick replies stay on [ask] model
    effort: str = ""               # one of AGENT_EFFORTS
    max_turns: int = 150           # a task's budget: reaching it asks "Keep going?" (5..1000)
    max_minutes: int = 45          # ... and so does this, in minutes of work (1..240)
    tasks_per_day: int = 20        # tasks started in the last 24 hours (1..200)
    search_engine: str = "duckduckgo"              # where web_search goes first; then the others (agent.web)
    workspace: str = field(default="", repr=False)   # "" = Jarvis\Workspace in your user folder; never under OneDrive
    private: tuple[str, ...] = AGENT_PRIVATE         # what a task may read of the owner's things (AGENT_PRIVATE)
    speak_private: bool = False    # true: a line that may hold something private is said too (agent_ui.spoken: off)
    # Filling in pages (build plan item 7): only once the owner's Turn on covers it (consent version 4, desktop_ui).
    drive: bool = True             # false: a task never types into a page, whatever the owner's OK
    max_pages: int = 80            # pages a task opens before "Keep going?" (5..400)
    max_actions: int = 300         # ... page actions: typing, choosing, clicking, scrolling, tabs (10..1000)
    max_sends: int = 5             # ... Send cards (1..50)
    chrome_extension: bool = True  # false: no link to the Jarvis Chrome extension (no server, no working copy)


# Standing agents and rules ([standing], owner answers 2026-11-12): jobs that wake on their own and only propose.
STANDING_RANGES = {"max_runs_per_day": (1, 200), "agent_runs_per_day": (1, 48), "rule_batch": (1, 8),
                   "rule_checks_per_day": (1, 200), "tidy_per_day": (0, 200), "poll_minutes": (5, 60),
                   "min_every_minutes": (30, 1440), "max_mail_per_run": (1, 50), "mail_chars": (500, 12000),
                   "keep_days": (1, 30), "catch_up_hours": (0, 12), "timeout_seconds": (30, 600)}


@dataclass(frozen=True)
class StandingConfig:
    """``[standing]``: standing agents and rules (off by default; JARVIS_STANDING_ENABLED overrides ``enabled``; they
    also need [ask] on, for the owner's Claude Code). Each run is a planner mode with no tools: Jarvis reads the job's
    sources himself, the run only proposes cards and writes a report, and a rule may star, label or archive the mail it
    matched (the owner's choice of 2026-11-12, with an Undo receipt each). ``max_runs_per_day`` caps every Claude run of
    every job together, by local date; ``agent_runs_per_day`` is each agent's own default cap; a rule checks at most
    ``rule_batch`` mails in one run and ``rule_checks_per_day`` mails a day, and tidies at most ``tidy_per_day``. New
    mail is looked for every ``poll_minutes`` (headers only), an interval job runs at most every
    ``min_every_minutes``; a run missed by up to ``catch_up_hours`` runs once at wake. Reports, receipts and waiting
    cards are kept ``keep_days`` on this PC. Between ``quiet_from`` and ``quiet_until`` nothing is said and Jarvis
    never opens by himself; ``open_when_closed`` false keeps him closed at any time (the items wait for the next open).
    """

    enabled: bool = False
    model: str = "sonnet"            # an agent's runs
    rule_model: str = "haiku"        # a rule's checks (one yes/no and typed values per mail)
    max_runs_per_day: int = 30
    agent_runs_per_day: int = 6
    rule_batch: int = 8
    rule_checks_per_day: int = 40
    tidy_per_day: int = 40
    poll_minutes: int = 5
    min_every_minutes: int = 30
    max_mail_per_run: int = 20
    mail_chars: int = 4000
    keep_days: int = 7
    catch_up_hours: int = 3
    quiet_from: str = "22:00"
    quiet_until: str = "08:00"
    open_when_closed: bool = True
    timeout_seconds: int = 120


DEFAULT_TALK_KEY = "ctrl+alt+space"   # owner decision 2026-11-09: tap it, speak, and a short quiet ends the talk
TALK_MODELS = ("small.en", "base.en", "medium.en", "distil-large-v3")   # faster-whisper models (default: small.en)
SPEECH_DEVICES = ("auto", "cpu")     # "auto": an NVIDIA GPU when it works (gpu.py), else the CPU; "cpu": never the GPU
# Live captions while the owner talks (talk.CaptionPump): "auto" while the speech process runs on the GPU, "on", "off"
LIVE_CAPTIONS = ("auto", "on", "off")
TALK_RANGES = {"keep_warm_minutes": (1, 120), "quiet_ms": (300, 2000)}
TALK_HINTS_MAX = 20                  # names the speech model should expect ("Jarvis" is always one)
TALK_HINT_CHARS = 40


INSTANT_TEMPERATURES = ("auto", "celsius", "fahrenheit")
INSTANT_TOWN_RE = re.compile(r"[^\x00-\x1f\x7f]{1,60}")


@dataclass(frozen=True)
class InstantConfig:
    """``[instant]``: everyday questions Jarvis answers himself, typed or spoken, in well under a second and without
    the Claude plan (owner decision 2026-11-10; on by default; JARVIS_INSTANT_ENABLED overrides ``enabled``). The
    time, dates, sums, conversions and timers never leave this PC; ``weather`` sends only a town's name to Open-Meteo
    and ``currency`` only two currency codes to Frankfurter. ``town`` ("" = none): the weather's town when a request
    names none (never logged; a town set by voice or typing wins). ``temperature``: "auto" follows the Windows region
    (the US: Fahrenheit). Round 2 (2026-11-11): ``calendar`` answers "what's my next meeting" and "am I free at 3" from
    every account's main calendar ([calendar] on), saying times and counts but never titles."""

    enabled: bool = True
    weather: bool = True
    currency: bool = True
    town: str = field(default="", repr=False)
    temperature: str = "auto"       # one of INSTANT_TEMPERATURES
    calendar: bool = True


@dataclass(frozen=True)
class TalkConfig:
    """``[talk]``: talking to Jarvis (off by default; JARVIS_TALK_ENABLED overrides ``enabled``). The talk key
    opens the microphone for one request: it closes after ``quiet_ms`` of quiet, a second tap or Esc, and what
    was heard goes in as if typed (cards still need a click: voice never undoes, and approves only what [wake] approve_by_voice allows). Speech is turned
    into text on this PC (``model``, downloaded only on the owner's click); audio is never written to disk and no
    log holds what was said. ``key`` is never the window key ([hotkey] combo) nor the HUD key ([desktop] hud_key):
    such a key is refused at load with a warning."""

    enabled: bool = False
    key: str = DEFAULT_TALK_KEY     # canonical spelling; "" = no talk key
    model: str = "small.en"         # one of TALK_MODELS
    device: str = "auto"            # one of SPEECH_DEVICES
    keep_warm_minutes: int = 10     # the speech model stays loaded this long after the last talk (1..120)
    warm_at_open: bool = True       # load it in the background as Jarvis opens and keep it while he is open
    quiet_ms: int = 500             # this much quiet after speech ends a talk (300..2000 ms)
    hints: tuple[str, ...] = ()     # names the speech model should expect, besides "Jarvis" (at most 20)
    live_captions: str = "auto"     # one of LIVE_CAPTIONS: partial words on screen while the owner talks


@dataclass(frozen=True)
class WakeConfig:
    """``[wake]``: "Hey Jarvis" (turned on in Settings > Talk, kept in wake.json, never here). ``only_my_voice``: once
    the owner's voice is recorded (Settings > Talk > Recognise my voice: voiceprint_ui), only a voice that sounds like
    it wakes Jarvis with "Hey Jarvis" - the default; it does nothing without that recording. It only filters wakes:
    the talk key is never checked. ``approve_by_voice`` (less friction part D1, owner decision 2026-12-03): a spoken
    "yes" approves the ONE card that waits when the voiceprint matches the owner and the card only touches the owner's
    own things and can be undone (voice_approve.py); never a message, an invitation to guests, a Cancel, an Unsubscribe,
    a share, a form, the coder's cards or the recording consent. False: voice never approves anything. Changing it in
    Settings > On and off takes effect at once (``set_live``)."""

    only_my_voice: bool = True
    approve_by_voice: bool = True

    def set_live(self, name: str, value: bool) -> None:
        """Settings > On and off (settings_switches.py): ``approve_by_voice`` changed in the running app; the same value
        is written to config.toml first, so the next start agrees."""
        if name not in WAKE_FLAGS or not isinstance(value, bool):
            raise ValueError("not a [wake] switch")
        object.__setattr__(self, name, value)


WAKE_FLAGS = ("approve_by_voice",)


REVIEW_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass(frozen=True)
class ReviewConfig:
    """``[review]``: the weekly review (weekly_review_ui.py; the table may be absent from config.toml: these defaults hold). On
    ``day`` (a 3-letter weekday: "sun") from ``time`` ("18:00", the calendar's clock) the "Week in review" frame comes up on its own,
    once a week (a catch-up the next open that day or the next); ``speak``: Jarvis also says one short line about it once, when audio
    is allowed (the daily career line's holds). ``enabled`` False: nothing comes up on its own ("weekly review" typed or said still
    answers). Changing ``enabled`` or ``speak`` in Settings > On and off takes effect at once (``set_live``)."""

    enabled: bool = True
    day: str = "sun"
    time: str = "18:00"
    speak: bool = True

    def set_live(self, name: str, value: bool) -> None:
        """Settings > On and off (settings_switches.py): one switch changed in the running app; the same value is written to
        config.toml first, so the next start agrees."""
        if name not in REVIEW_FLAGS or not isinstance(value, bool):
            raise ValueError("not a [review] switch")
        object.__setattr__(self, name, value)


REVIEW_FLAGS = ("enabled", "speak")


@dataclass(frozen=True)
class DocsConfig:
    """``[docs]``: documents and datasheets kept on this PC (build plan item 5; on by default; the table may be absent
    from config.toml: these defaults hold). What the owner types is written at once; what Jarvis writes (an Ask, a
    standing agent's run) waits as a change to Keep. ``export_folder`` ("" = Jarvis\\Exports in the user folder) is
    only where an export's file picker starts; a folder OneDrive syncs is asked about first."""

    enabled: bool = True
    export_folder: str = field(default="", repr=False)


@dataclass(frozen=True)
class McpConfig:
    """``[mcp]``: other AI apps on this PC reading the board through ``py -3.13 -m briefing_reader --mcp`` (mcp_server;
    off by default, set only in config.toml: never from Settings' Change or .env). On, an app the owner set up with
    that command can read what Jarvis keeps on this PC - the cards that wait, the to-dos, captures, documents, the
    agents and rules with their reports, the last day's conversation - and nothing else: no tool sends, changes or
    signs in to anything. Off, the command answers but offers no tools."""

    enabled: bool = False


@dataclass(frozen=True)
class MicrosoftConfig:
    """``[microsoft]``: Outlook / Microsoft accounts (``[accounts.<alias>]`` with ``backend = "microsoft"``). ``client_id``
    is the Application (client) id of the owner's own free app registration (README "Microsoft / Outlook accounts");
    "" (the default) means none yet: Connect then says so. ``tenant``: which accounts may sign in - "common" (work,
    school and personal), "consumers" (personal outlook.com ones only), "organizations", or a directory id. Never a
    secret: a public client has none."""

    client_id: str = ""
    tenant: str = "common"


@dataclass(frozen=True)
class LocalModelConfig:
    """``[local_model]``: plain answers made on this PC by a simpler model (owner decision 2026-11-28; on by default;
    the table may be absent from config.toml: these defaults hold). ``fallback``: when Ask can't use Claude (Claude
    Code missing or signed out, a limit, offline, a failed run), a model is installed in Ollama (``ollama pull
    qwen3.5:9b`` / ``qwen3.5:2b``, run by the owner) and Ollama is open, it answers instead; "local: ..." asks it
    directly either way. It only answers in words: never cards, mail search, web research or actions. ``max_tokens``
    caps one answer, ``timeout_seconds`` its time, and ``idle_minutes`` how long Ollama keeps the model loaded after
    its last answer (then its memory goes back to the voice models)."""

    enabled: bool = True
    fallback: bool = True
    max_tokens: int = 512             # 64..1024
    timeout_seconds: int = 90         # 15..300
    idle_minutes: int = 5             # 1..120


# [briefing] ranges (rundown.py): how many top items and quick questions a rundown keeps, and one Claude run's time.
BRIEFING_RANGES = {"max_items": (1, 5), "max_questions": (0, 3), "timeout_s": (30, 300)}


@dataclass(frozen=True)
class BriefingConfig:
    """``[briefing]``: the short spoken rundown of the Notion briefing (owner decision 2026-11-29; the table may be
    absent from config.toml: these defaults hold). ``rundown``: Jarvis says only the top few things (rundown.py: one
    Claude run per new page, or a plain ranking of his own when Claude can't run) and puts the rest on the board;
    false reads the whole page as before. ``max_items`` top items (1..5), ``max_questions`` quick "is this important?"
    questions (0..3; default 1: a briefing run asks at most one, the rest are decided from the owner's earlier answers
    or left unasked; 0 never asks) and ``timeout_s`` one rundown run's time (30..300 s)."""

    rundown: bool = True
    max_items: int = 5
    max_questions: int = 1
    timeout_s: int = 90


# [todo] rescan_hours (todo_rescan.py): 0 turns the quiet rescan off; otherwise inside these hours.
TODO_RESCAN_RANGE = (0.5, 24.0)


@dataclass(frozen=True)
class TodoConfig:
    """``[todo]``: the To-dos frame's quiet rescan (todo_rescan.py; the table may be absent from config.toml: these
    defaults hold). While Jarvis runs he reads the briefing page and the calendar again every ``rescan_hours`` (0.5 to
    24; 0 turns it off): free reads only, nothing said or shown, no Claude run. The owner's own "rescan my to-dos"
    works with it off.

    ``notion_database``: the id of the Notion to-do database (todo_notion.py; 32 hex characters, or the database's URL;
    "" = off: the list is the briefing page's and the calendar's, as before). It is not a secret, but the repo is public:
    the owner's own id is set in the installed config.toml only."""

    rescan_hours: float = 3.0
    notion_database: str = ""


@dataclass(frozen=True)
class AutonomyConfig:
    """``[autonomy]``: what Jarvis does at once and says so, with an Undo (autonomy.py; the table may be absent from
    config.toml: these defaults hold). The rule: anything that touches only the owner's own things and can be undone is
    done without a card. ``enabled`` is the master switch (false: every kind below behaves as before, as a card that
    waits for a click); ``todos``: a to-do goes into the Notion to-do database at once (todo_auto.py; needs
    ``[todo] notion_database``); ``calendar``: a Calendar event, a to-do's block, a day plan's block and a Move of an event
    with no other guests, from Ask or the briefing, are carried out at once (calendar_auto.py); ``rsvp``: an RSVP answer,
    from Ask or the briefing, is sent at once; ``settings``: a Windows setting asked for in words is changed at once (not
    Startup apps or Clear Temp) and animations Windows switched off again are turned back on (settings_ui.py);
    ``meetings``: a call's to-dos and own-calendar holds are kept as they are found, the start card remembers its three
    ticks and has one "Everyone knows - start" button, and a summary's Add block is one step (meeting_cards.py);
    ``capture``: a dropped file or text is read at once and its own-calendar events are added (capture_ui.py);
    ``docs``: a change Jarvis proposes in a document or sheet is kept at once, after a version is saved, with Restore
    (docs_ui.py); ``trust``: after five approvals in a row of a kind that still waits for a click, Jarvis asks once whether
    to do those on its own, and stops suggesting a kind the owner keeps declining (trust.py); ``web_sites``: a task's web
    card that asks only where a call goes offers "Allow this site" (the rest of the task) and "Always allow this site"
    (listed in Approvals, with Stop); false: every call asks as before and saved sites are ignored (agent/sites.py);
    ``followups``: the oldest waiting follow-up is drafted before the owner opens it (followup_drafts.py); false: none
    is."""

    enabled: bool = True
    todos: bool = True
    calendar: bool = True
    rsvp: bool = True
    settings: bool = True
    meetings: bool = True
    capture: bool = True
    docs: bool = True
    trust: bool = True
    web_sites: bool = True
    followups: bool = True               # false: follow-ups are not drafted before the owner opens them (followup_drafts.py)
    # The chief-of-staff build (part E). ``rules``: a sentence like "never book my mornings" becomes a saved rule at once
    # (owner_rules.py); ``digest`` / ``digest_times``: the one "needs you" digest, at these times (1..6 "HH:MM"); ``prep`` /
    # ``prep_ahead_minutes`` / ``prep_ahead_per_day``: a meeting's prep is made this long before it, at most this many a
    # day; ``inbox`` / ``inbox_file`` / ``inbox_drafts`` / ``inbox_time`` / ``inbox_max_file``: the morning inbox run, its
    # filing, its reply drafts, its time, and the most it files in one run; ``defaults`` / ``defaults_at``: a card nobody
    # answered is settled at that time, for owner-only cards.
    rules: bool = True
    digest: bool = True
    digest_times: tuple[str, ...] = ("09:00", "13:00", "17:30")
    prep: bool = True
    prep_ahead_minutes: int = 120        # 60..240
    prep_ahead_per_day: int = 4          # 0..10
    inbox: bool = True
    inbox_file: bool = True
    inbox_drafts: bool = True
    inbox_time: str = "05:00"
    inbox_max_file: int = 60             # 0..200
    defaults: bool = True
    defaults_at: str = "17:00"

    def set_live(self, name: str, value: bool) -> None:
        """Settings > On and off (settings_switches.py): one switch changed in the running app, so the next decision of
        every part that asks ``autonomy.allowed`` (or reads this table) sees it without a restart. This is the one place
        the table changes after load; the same value is written to config.toml first, so the next start agrees."""
        if name not in AUTONOMY_FLAGS or not isinstance(value, bool):
            raise ValueError("not an [autonomy] switch")
        object.__setattr__(self, name, value)


AUTONOMY_FLAGS = ("enabled", "todos", "calendar", "rsvp", "settings", "meetings", "capture", "docs", "trust",
                  "web_sites", "followups", "rules", "digest", "prep", "inbox", "inbox_file", "inbox_drafts",
                  "defaults")
AUTONOMY_DIGEST_TIMES = (1, 6)                  # how many "HH:MM" times digest_times may hold
AUTONOMY_PREP_MINUTES = (60, 240)
AUTONOMY_PREP_PER_DAY = (0, 10)
AUTONOMY_INBOX_MAX_FILE = (0, 200)


CODER_MODELS = ("opus", "sonnet", "haiku")
CODER_TURNS_RANGE = (5, 200)
DEFAULT_CODER_ROOTS = ("C:\\Projects",)


@dataclass(frozen=True)
class CoderConfig:
    """``[coder]``: "Jarvis codes for you" (coder/, coder_ui.py; the table may be absent from config.toml: these defaults
    hold). ``model`` leads a job and ``sub_model`` writes and checks the code (the owner's pick: Opus leads, Sonnet
    codes); ``max_turns`` is the job's turn cap; ``roots`` are the folders whose sub-folders a project is looked for in
    (one level deep). It needs [ask] on, for the owner's own Claude Code; every step it needs the owner for is a card
    that only a click answers."""

    model: str = "opus"
    sub_model: str = "sonnet"
    max_turns: int = 40
    roots: tuple[str, ...] = DEFAULT_CODER_ROOTS


@dataclass(frozen=True)
class Config:
    notion_token: str = field(repr=False)   # "" when missing; NEVER logged
    page_id: str                            # normalized 32-hex, no dashes; "" when missing or invalid
    notion_version: str
    voice: VoiceConfig
    prompt: PromptConfig
    polling: PollingConfig
    sections: SectionsConfig
    project_root: Path
    config_path: Path
    data_dir: Path
    log_dir: Path
    audio_root: Path
    calendar: CalendarConfig = field(default_factory=CalendarConfig)
    actions: ActionsConfig = field(default_factory=ActionsConfig)
    # alias -> AccountConfig; without an [accounts] table just "personal". hash=False keeps the
    # frozen dataclass hashable.
    accounts: Mapping[str, AccountConfig] = field(default_factory=_default_accounts, hash=False)
    schedule: ScheduleConfig = field(default_factory=ScheduleConfig)
    hotkey: HotkeyConfig = field(default_factory=HotkeyConfig)
    agenda: AgendaConfig = field(default_factory=AgendaConfig)
    display: DisplayConfig = field(default_factory=DisplayConfig)
    ask: AskConfig = field(default_factory=AskConfig)
    assistant: AssistantConfig = field(default_factory=AssistantConfig)
    live: LiveConfig = field(default_factory=LiveConfig)
    research: ResearchConfig = field(default_factory=ResearchConfig)
    productivity: ProductivityConfig = field(default_factory=ProductivityConfig)
    ui: UiConfig = field(default_factory=UiConfig)
    meetings: MeetingsConfig = field(default_factory=MeetingsConfig)
    desktop: DesktopConfig = field(default_factory=DesktopConfig)
    agent: AgentConfig = field(default_factory=AgentConfig)
    talk: TalkConfig = field(default_factory=TalkConfig)
    instant: InstantConfig = field(default_factory=InstantConfig)
    standing: StandingConfig = field(default_factory=StandingConfig)
    look: LookConfig = field(default_factory=LookConfig)
    docs: DocsConfig = field(default_factory=DocsConfig)
    mcp: McpConfig = field(default_factory=McpConfig)
    wake: WakeConfig = field(default_factory=WakeConfig)
    microsoft: MicrosoftConfig = field(default_factory=MicrosoftConfig)
    local_model: LocalModelConfig = field(default_factory=LocalModelConfig)
    briefing: BriefingConfig = field(default_factory=BriefingConfig)
    todo: TodoConfig = field(default_factory=TodoConfig)
    coder: CoderConfig = field(default_factory=CoderConfig)
    autonomy: AutonomyConfig = field(default_factory=AutonomyConfig)
    review: ReviewConfig = field(default_factory=ReviewConfig)
    # Settings changed in the app (overrides.py: settings.json in the data folder, merged before the parsers): the
    # "table.key" names in use here, and what config.toml alone gives each of them. hash=False keeps Config hashable.
    overridden: frozenset[str] = frozenset()
    toml_values: Mapping[str, Any] = field(default_factory=_empty_mapping, hash=False)

    @property
    def notion_url(self) -> str:
        return f"https://www.notion.so/{self.page_id}"


# --------------------------------------------------------------------------
# Page ids
# --------------------------------------------------------------------------

_HEX32 = r"[0-9a-f]{32}"
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_ID_RE = re.compile(rf"{_HEX32}|{_UUID}", re.IGNORECASE)
# The last path segment of a page URL is "<title-slug>-<id>" or just "<id>".
_URL_ID_RE = re.compile(rf"(?:^|-)({_HEX32}|{_UUID})$", re.IGNORECASE)
_NOTION_HOSTS = ("notion.so", "notion.site", "notion.com")


def normalize_page_id(raw: str) -> str:
    """Return the page id in ``raw`` as 32 lowercase hex characters.

    Accepts a bare 32-hex id, a dashed UUID, or a Notion page URL whose last
    path segment ends in the id. Raises ValueError for anything else. The
    error message never echoes the input, in case a secret was pasted there.
    """
    if not isinstance(raw, str):
        raise ValueError("a Notion page id must be text")
    text = raw.strip()
    if _ID_RE.fullmatch(text):
        return _compact_id(text)
    page_id = _id_from_url(text)
    if page_id is None:
        raise ValueError("not a Notion page id or Notion page URL")
    return page_id


def _compact_id(text: str) -> str:
    return text.replace("-", "").lower()


def _id_from_url(text: str) -> str | None:
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if not any(host == name or host.endswith("." + name) for name in _NOTION_HOSTS):
        return None
    segments = [segment for segment in parts.path.split("/") if segment]
    if not segments:
        return None
    match = _URL_ID_RE.search(segments[-1])
    return _compact_id(match.group(1)) if match else None


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------

def default_data_dir() -> Path:
    """%LOCALAPPDATA%\\briefing-reader (or ~/AppData/Local/briefing-reader)."""
    return _data_dir_from(os.environ)


def _data_dir_from(environ: Mapping[str, str]) -> Path:
    base = (environ.get("LOCALAPPDATA") or "").strip()
    root = Path(base) if base else Path.home() / "AppData" / "Local"
    return root / APP_NAME


def load_config(project_root: Path | None = None, *,
                environ: Mapping[str, str] | None = None) -> Config:
    """Load settings; never raises because of a bad value.

    With ``environ=None`` the project's ``.env`` is loaded into ``os.environ``
    (existing variables win) and ``os.environ`` is read. When ``environ`` is
    given, neither ``.env`` nor ``os.environ`` is touched.
    """
    root = Path(project_root) if project_root is not None else PROJECT_ROOT
    if environ is None:
        _load_dotenv(root / ENV_FILE_NAME)
        environ = os.environ

    token = _clean_value(environ.get("NOTION_TOKEN"))
    register_secret(token)
    if not token:
        logger.info("NOTION_TOKEN is not set (expected in %s or the environment)",
                    root / ENV_FILE_NAME)

    config_path = root / CONFIG_FILE_NAME
    doc = _read_toml(config_path)
    for name in doc:
        if name not in _KNOWN_TABLES:
            logger.warning("config.toml: unknown setting %r ignored", name)

    data_dir = _data_dir_from(environ)
    # Settings changed in the app win over config.toml (never over .env's JARVIS_*_ENABLED: no enabled is editable);
    # merged here, before the parsers, so they pass the same checks. A bad value was left out by overrides.load.
    from . import overrides

    try:
        changed_here = overrides.load(overrides.settings_file(data_dir))
    except Exception as exc:  # noqa: BLE001 - load handles the file's own errors; nothing here may stop a start
        logger.warning("Settings: settings.json was not used (%s); config.toml as it is", type(exc).__name__)
        changed_here = {}
    doc, overridden, toml_values = overrides.apply(doc, changed_here)
    if overridden:
        logger.info("Settings: %d value(s) changed here", len(overridden))
    hotkey = _parse_hotkey(doc)
    desktop = _parse_desktop(doc, environ, hotkey.combo)
    return Config(
        notion_token=token,
        page_id=_page_id_from_env(environ.get("BRIEFING_PAGE_ID"), root / ENV_FILE_NAME),
        notion_version=_parse_notion_version(doc),
        voice=_parse_voice(doc),
        prompt=_parse_prompt(doc),
        polling=_parse_polling(doc),
        sections=_parse_sections(doc),
        project_root=root,
        config_path=config_path,
        data_dir=data_dir,
        log_dir=data_dir / "logs",
        audio_root=Path(tempfile.gettempdir()) / APP_NAME,
        calendar=_parse_calendar(doc, root),
        actions=_parse_actions(doc),
        accounts=_parse_accounts(doc),
        schedule=_parse_schedule(doc),
        hotkey=hotkey,
        agenda=_parse_agenda(doc),
        display=_parse_display(doc),
        ask=_parse_ask(doc, environ),
        assistant=_parse_assistant(doc),
        live=_parse_live(doc),
        research=_parse_research(doc, environ),
        productivity=_parse_productivity(doc, environ),
        ui=_parse_ui(doc),
        meetings=_parse_meetings(doc, environ),
        desktop=desktop,
        agent=_parse_agent(doc, environ),
        talk=_parse_talk(doc, environ, hotkey.combo, desktop.hud_key),
        instant=_parse_instant(doc, environ),
        standing=_parse_standing(doc, environ),
        look=_parse_look(doc),
        docs=_parse_docs(doc),
        mcp=_parse_mcp(doc),
        wake=_parse_wake(doc),
        microsoft=_parse_microsoft(doc),
        local_model=_parse_local_model(doc),
        briefing=_parse_briefing(doc),
        todo=_parse_todo(doc),
        coder=_parse_coder(doc),
        autonomy=_parse_autonomy(doc),
        review=_parse_review(doc),
        overridden=overridden,
        toml_values=MappingProxyType(toml_values),
    )


def _clean_value(raw: object) -> str:
    """Strip whitespace and surrounding quotes from an environment value."""
    if not isinstance(raw, str):
        return ""
    return raw.strip().strip("\"'").strip()


def _page_id_from_env(raw: str | None, env_path: Path) -> str:
    """The normalized page id from BRIEFING_PAGE_ID, or "" (missing or unusable).

    There is no fallback page: the app reports the missing id instead of
    reading someone else's page. The value is never logged when it is bad, in
    case a secret was pasted there by mistake.
    """
    text = _clean_value(raw)
    if not text:
        logger.info("BRIEFING_PAGE_ID is not set (expected in %s or the environment)", env_path)
        return DEFAULT_PAGE_ID
    try:
        return normalize_page_id(text)
    except ValueError:
        logger.warning("BRIEFING_PAGE_ID is not a Notion page id or page URL; ignoring it "
                       "(the app reports the page id as missing)")
        return DEFAULT_PAGE_ID


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:
        logger.warning("python-dotenv is not installed; %s was not read", path)
        return
    try:
        load_dotenv(path, override=False, encoding=_sniff_text_encoding(path))
    except (OSError, UnicodeError) as exc:
        # Only the exception type: decode errors can quote file bytes.
        logger.warning("Could not read %s (%s); using the environment only",
                       path, type(exc).__name__)


def _sniff_text_encoding(path: Path) -> str:
    # PowerShell 5.1 writes UTF-16 for ">" and UTF-8 *with BOM* for
    # "Set-Content -Encoding UTF8"; a BOM read as UTF-8 would corrupt the first key.
    with path.open("rb") as fh:
        head = fh.read(2)
    if head in (b"\xff\xfe", b"\xfe\xff"):
        return "utf-16"
    return "utf-8-sig"


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        logger.info("No %s; using default settings", path)
        return {}
    except OSError as exc:
        logger.warning("Could not read %s (%s); using default settings",
                       path, exc.strerror or type(exc).__name__)
        return {}
    try:
        return tomllib.loads(data.decode("utf-8-sig"))
    except UnicodeDecodeError:
        logger.warning("%s is not UTF-8 text; using default settings", path)
    except tomllib.TOMLDecodeError as exc:
        logger.warning("%s is not valid TOML (%s); using default settings", path, exc)
    return {}


class _TableReader:
    """Reads typed values from one TOML table, replacing bad ones with defaults."""

    def __init__(self, doc: Mapping[str, Any], name: str, known: Sequence[str], *, echo: bool = True) -> None:
        """``echo=False``: a value given instead of the table is not shown in the warning (it may be a folder
        path)."""
        self.name = name
        table = doc.get(name, {})
        if not isinstance(table, dict):
            shown = f" = {_short_repr(table)}" if echo else ""
            logger.warning("config.toml: %s%s should be a [%s] table; using defaults", name, shown, name)
            table = {}
        self.table: dict[str, Any] = table
        for key in table:
            if key not in known:
                logger.warning("config.toml: unknown setting %s.%s ignored", name, key)

    def _get(self, key: str) -> Any:
        return self.table.get(key, _MISSING)

    def _invalid(self, key: str, value: Any, problem: str, default: Any) -> None:
        logger.warning("config.toml: %s.%s = %s %s; using %r",
                       self.name, key, _short_repr(value), problem, default)

    def integer(self, key: str, default: int, low: int, high: int) -> int:
        value = self._get(key)
        if value is _MISSING:
            return default
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            self._invalid(key, value, "is not a number", default)
            return default
        if isinstance(value, float) and not math.isfinite(value):
            self._invalid(key, value, "is not a number", default)
            return default
        number = round(value)
        if number < 0:
            self._invalid(key, value, "must not be negative", default)
            return default
        clamped = min(max(number, low), high)
        if clamped != number:
            self._invalid(key, value, f"is outside {low}..{high}", clamped)
        return clamped

    def hours(self, key: str, default: float, low: float, high: float) -> float:
        """A number of hours: 0 is kept (off), a smaller one than ``low`` or a larger one than ``high`` is brought
        inside them."""
        value = self._get(key)
        if value is _MISSING:
            return default
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            self._invalid(key, value, "is not a number", default)
            return default
        if value < 0:
            self._invalid(key, value, "must not be negative", default)
            return default
        if value == 0:
            return 0.0
        clamped = min(max(float(value), low), high)
        if clamped != value:
            self._invalid(key, value, f"is outside {low:g}..{high:g}", clamped)
        return clamped

    def boolean(self, key: str, default: bool) -> bool:
        value = self._get(key)
        if value is _MISSING:
            return default
        if not isinstance(value, bool):
            self._invalid(key, value, "is not true or false", default)
            return default
        return value

    def string(self, key: str, default: str, *, allow_empty: bool = False,
               pattern: re.Pattern[str] | None = None) -> str:
        value = self._get(key)
        if value is _MISSING:
            return default
        if not isinstance(value, str):
            self._invalid(key, value, "is not a text value", default)
            return default
        text = value.strip()
        if not text and not allow_empty:
            self._invalid(key, value, "is empty", default)
            return default
        if text and pattern is not None and not pattern.fullmatch(text):
            self._invalid(key, value, "is not in the expected format", default)
            return default
        return text

    def choice(self, key: str, default: str, choices: Sequence[str]) -> str:
        """One of ``choices``, matched ignoring case and surrounding spaces ("24H " -> "24h")."""
        value = self._get(key)
        if value is _MISSING:
            return default
        text = value.strip().casefold() if isinstance(value, str) else None
        for option in choices:
            if text == option.casefold():
                return option
        self._invalid(key, value, "is not " + " or ".join(f'"{option}"' for option in choices), default)
        return default

    def percent(self, key: str, default: str, low: int, high: int) -> str:
        value = self._get(key)
        if value is _MISSING:
            return default
        match = _PERCENT_RE.fullmatch(value.strip()) if isinstance(value, str) else None
        if match is None:
            self._invalid(key, value, 'is not a percentage like "+10%" or "-10%"', default)
            return default
        number = int(match.group(2)) * (-1 if match.group(1) == "-" else 1)
        clamped = min(max(number, low), high)
        result = f"{clamped:+d}%"
        if clamped != number:
            self._invalid(key, value, f"is outside {low:+d}%..{high:+d}%", result)
        return result

    def names(self, key: str, default: tuple[str, ...], *,
              allow_empty: bool = True) -> tuple[str, ...]:
        value = self._get(key)
        if value is _MISSING:
            return default
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            self._invalid(key, value, "is not a list of names", default)
            return default
        result: list[str] = []
        for item in value:
            if not isinstance(item, str) or not item.strip():
                logger.warning("config.toml: %s.%s entry %s is not a name; skipped",
                               self.name, key, _short_repr(item))
                continue
            name = item.strip()
            if name.casefold() not in (seen.casefold() for seen in result):
                result.append(name)
        if not result and not allow_empty:
            self._invalid(key, value, "names nothing", default)
            return default
        return tuple(result)

    def time_of_day(self, key: str, default: str) -> str:
        """A 24-hour "HH:MM" time, normalized ("9:05" -> "09:05")."""
        value = self._get(key)
        if value is _MISSING:
            return default
        try:
            return parse_time_of_day(value).strftime("%H:%M")
        except ValueError:
            self._invalid(key, value, "is not a 24-hour time like 10:12", default)
            return default

    def times(self, key: str, default: tuple[str, ...], low: int, high: int) -> tuple[str, ...]:
        """``low``..``high`` 24-hour "HH:MM" times, normalized, sorted and without repeats. An entry that is not a time
        is skipped; none left, or not a list: ``default``; more than ``high``: the first ``high``."""
        value = self._get(key)
        if value is _MISSING:
            return default
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            self._invalid(key, value, "is not a list of 24-hour times", default)
            return default
        found: set[str] = set()
        for item in value:
            try:
                found.add(parse_time_of_day(item).strftime("%H:%M"))
            except (ValueError, TypeError, AttributeError):
                logger.warning("config.toml: %s.%s entry %s is not a 24-hour time like 10:12; skipped",
                               self.name, key, _short_repr(item))
        result = tuple(sorted(found))
        if len(result) < low:
            self._invalid(key, value, f"holds fewer than {low} valid time(s)", default)
            return default
        if len(result) > high:
            self._invalid(key, value, f"holds more than {high} times", result[:high])
            return result[:high]
        return result

    def combo(self, key: str, default: str) -> str:
        """A hotkey such as "ctrl+alt+j", in its canonical spelling."""
        value = self._get(key)
        if value is _MISSING:
            return default
        if not isinstance(value, str):
            self._invalid(key, value, "is not a text value", default)
            return default
        try:
            return normalize_combo(value)
        except ValueError as exc:
            self._invalid(key, value, f"is not a hotkey ({exc})", default)
            return default

    def path(self, key: str, default: Path, root: Path) -> Path:
        """A file path; a relative one is resolved against ``root``."""
        text = self.string(key, str(default), pattern=_PATH_RE)
        path = Path(text)
        return path if path.is_absolute() else root / path

    def name_map(self, key: str) -> Mapping[str, str]:
        value = self._get(key)
        if value is _MISSING:
            return _empty_mapping()
        if not isinstance(value, dict):
            self._invalid(key, value, "is not a table", {})
            return _empty_mapping()
        result: dict[str, str] = {}
        for name, spoken in value.items():
            if not name.strip() or not isinstance(spoken, str) or not spoken.strip():
                logger.warning("config.toml: %s.%s entry %s = %s is not a name; skipped",
                               self.name, key, _short_repr(name), _short_repr(spoken))
                continue
            result[name.strip()] = spoken.strip()
        return MappingProxyType(result)


_PERCENT_RE = re.compile(r"([+-]?)(\d{1,4})%")
_NOTION_VERSION_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_PATH_RE = re.compile(r"[^\x00-\x1f]+")
_CALENDAR_ID_RE = re.compile(r"\S{1,256}")


def _short_repr(value: Any, limit: int = 60) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _field_names(cls: type) -> tuple[str, ...]:
    return tuple(f.name for f in dataclasses.fields(cls))


def _parse_voice(doc: Mapping[str, Any]) -> VoiceConfig:
    d = VoiceConfig()
    r = _TableReader(doc, "voice", _field_names(VoiceConfig))
    return VoiceConfig(
        voice=r.string("voice", d.voice),
        rate=r.percent("rate", d.rate, *RATE_RANGE),
        volume=r.percent("volume", d.volume, *VOLUME_RANGE),
        offline_voice=r.string("offline_voice", d.offline_voice, allow_empty=True),
        section_gap_ms=r.integer("section_gap_ms", d.section_gap_ms, 0, 10_000),
        divider_pause_ms=r.integer("divider_pause_ms", d.divider_pause_ms, 0, 10_000),
        engine=r.choice("engine", d.engine, VOICE_ENGINES),
        local_voice=r.choice("local_voice", d.local_voice, LOCAL_VOICES),
        keep_warm_minutes=r.integer("keep_warm_minutes", d.keep_warm_minutes, *KEEP_WARM_RANGE),
        quiet_in_calls=r.boolean("quiet_in_calls", d.quiet_in_calls),
    )


def _parse_prompt(doc: Mapping[str, Any]) -> PromptConfig:
    d = PromptConfig()
    r = _TableReader(doc, "prompt", _field_names(PromptConfig))
    return PromptConfig(
        later_short_minutes=r.integer("later_short_minutes", d.later_short_minutes, 1, 1440),
        later_long_minutes=r.integer("later_long_minutes", d.later_long_minutes, 1, 1440),
        ignore_after_seconds=r.integer("ignore_after_seconds", d.ignore_after_seconds, 10, 3600),
        refocus_on_reprompt=r.boolean("refocus_on_reprompt", d.refocus_on_reprompt),
    )


def _parse_polling(doc: Mapping[str, Any]) -> PollingConfig:
    d = PollingConfig()
    r = _TableReader(doc, "polling", _field_names(PollingConfig))
    return PollingConfig(
        interval_seconds=r.integer("interval_seconds", d.interval_seconds, 10, 3600),
        timeout_minutes=r.integer("timeout_minutes", d.timeout_minutes, 1, 720),
    )


def _parse_sections(doc: Mapping[str, Any]) -> SectionsConfig:
    d = SectionsConfig()
    r = _TableReader(doc, "sections", _field_names(SectionsConfig))
    return SectionsConfig(ignore=r.names("ignore", d.ignore), announce=r.name_map("announce"))


def _parse_calendar(doc: Mapping[str, Any], root: Path) -> CalendarConfig:
    d = CalendarConfig()
    r = _TableReader(doc, "calendar", ("enabled", "client_secret", "calendar_id"))
    return CalendarConfig(
        enabled=r.boolean("enabled", d.enabled),
        client_secret_path=r.path("client_secret", d.client_secret_path, root),
        calendar_id=r.string("calendar_id", d.calendar_id, pattern=_CALENDAR_ID_RE),
    )


def _parse_actions(doc: Mapping[str, Any]) -> ActionsConfig:
    d = ActionsConfig()
    r = _TableReader(doc, "actions", ("heading", "link_hosts", "undo_seconds", "trusted_domains"))
    return ActionsConfig(headings=r.names("heading", d.headings, allow_empty=False),
                         link_hosts=_link_hosts(r.names("link_hosts", d.link_hosts)),
                         undo_seconds=r.integer("undo_seconds", d.undo_seconds, *UNDO_SECONDS_RANGE),
                         trusted_domains=_trusted_domains(r.names("trusted_domains", d.trusted_domains)))


_ALIAS_RE = re.compile(r"[a-z][a-z0-9_-]{0,23}")


def _parse_accounts(doc: Mapping[str, Any]) -> Mapping[str, AccountConfig]:
    """[accounts.<alias>] tables; without an [accounts] table just "personal" (Google, calendar).

    An alias is lowercase letters, digits, - or _ (24 at most); a bad alias, backend or feature
    is skipped with a warning. A table that names no usable account falls back to the default.
    """
    table = doc.get("accounts", _MISSING)
    if table is _MISSING:
        return _default_accounts()
    if not isinstance(table, dict):
        logger.warning("config.toml: accounts = %s should be a table of [accounts.<name>] tables; "
                       "using the personal account", _short_repr(table))
        return _default_accounts()
    accounts: dict[str, AccountConfig] = {}
    for name, value in table.items():
        alias = name.strip().casefold() if isinstance(name, str) else ""
        if not _ALIAS_RE.fullmatch(alias):
            logger.warning("config.toml: [accounts.%s] is not an account name (lowercase letters, digits, "
                           "- or _); skipped", _short_repr(name, 30))
            continue
        if alias in accounts:
            logger.warning("config.toml: [accounts.%s] repeats the account name %s; skipped",
                           _short_repr(name, 30), alias)
            continue
        if not isinstance(value, dict):
            logger.warning("config.toml: accounts.%s should be a table; skipped", alias)
            continue
        d = AccountConfig(alias)
        key = f"accounts.{alias}"
        r = _TableReader({key: value}, key, ("backend", "features"))
        backend = r.choice("backend", d.backend, ACCOUNT_BACKENDS)
        if backend == BACKEND_MICROSOFT and alias == DEFAULT_ACCOUNT:
            logger.warning("config.toml: accounts.%s is always the Google account (its calendar is the agenda's); "
                           "give the Outlook account another name; using google", alias)
            backend = BACKEND_GOOGLE
        # A Microsoft account reads only: its own features (both by default); the Google ones never apply to it.
        known, default = ((MICROSOFT_FEATURES, MICROSOFT_FEATURES) if backend == BACKEND_MICROSOFT
                          else (ACCOUNT_FEATURES, d.features))
        features = []
        for feature in r.names("features", default):
            if feature.casefold() not in known:
                logger.warning("config.toml: accounts.%s.features entry %s is not one of %s; skipped",
                               alias, _short_repr(feature), ", ".join(known))
            elif feature.casefold() not in features:
                features.append(feature.casefold())
        accounts[alias] = AccountConfig(alias, backend=backend, features=tuple(features))
    if not accounts:
        logger.warning("config.toml: [accounts] names no usable account; using the personal account")
        return _default_accounts()
    return MappingProxyType(accounts)


_LINK_HOST_RE = re.compile(
    r"(?:\*\.)?[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+")


def _link_hosts(names: Sequence[str]) -> tuple[str, ...]:
    """[actions] link_hosts: "name.tld" or "*.name.tld", casefolded; bad entries skipped, repeats dropped."""
    hosts: list[str] = []
    for name in names:
        host = name.strip().casefold()
        if not _LINK_HOST_RE.fullmatch(host):
            logger.warning('config.toml: actions.link_hosts entry %s is not a host name like '
                           '"example.edu" or "*.example.edu"; skipped', _short_repr(name))
            continue
        if host not in hosts:
            hosts.append(host)
    return tuple(hosts)


# A mail domain: dot-separated labels ending in a 2-63 letter top-level domain (as in addresses).
_MAIL_DOMAIN_RE = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def _trusted_domains(names: Sequence[str]) -> tuple[str, ...]:
    """[actions] trusted_domains: "example.edu" (covers its subdomains too), casefolded; a leading
    "@" is dropped; bad entries (wildcards, addresses, URLs) skipped, repeats dropped."""
    domains: list[str] = []
    for name in names:
        domain = name.strip().casefold().removeprefix("@")
        if len(domain) > 253 or not _MAIL_DOMAIN_RE.fullmatch(domain):
            logger.warning('config.toml: actions.trusted_domains entry %s is not a domain like '
                           '"example.edu"; skipped', _short_repr(name))
            continue
        if domain not in domains:
            domains.append(domain)
    return tuple(domains)


def _parse_schedule(doc: Mapping[str, Any]) -> ScheduleConfig:
    d = ScheduleConfig()
    r = _TableReader(doc, "schedule", _field_names(ScheduleConfig))
    return ScheduleConfig(am=r.time_of_day("am", d.am), pm=r.time_of_day("pm", d.pm))


def _parse_hotkey(doc: Mapping[str, Any]) -> HotkeyConfig:
    d = HotkeyConfig()
    r = _TableReader(doc, "hotkey", _field_names(HotkeyConfig))
    return HotkeyConfig(enabled=r.boolean("enabled", d.enabled), combo=r.combo("combo", d.combo))


def _parse_agenda(doc: Mapping[str, Any]) -> AgendaConfig:
    d = AgendaConfig()
    r = _TableReader(doc, "agenda", _field_names(AgendaConfig))
    calendars = tuple(name for name in r.names("calendars", d.calendars, allow_empty=False)
                      if _calendar_id_ok(name))
    return AgendaConfig(
        evening_from_hour=r.integer("evening_from_hour", d.evening_from_hour, 0, 24),
        deadline_days=r.integer("deadline_days", d.deadline_days, 1, 60),
        calendars=calendars or d.calendars,
        deadline_keywords=r.names("deadline_keywords", d.deadline_keywords),
    )


def _calendar_id_ok(name: str) -> bool:
    if _CALENDAR_ID_RE.fullmatch(name):
        return True
    logger.warning("config.toml: agenda.calendars entry %s is not a calendar id; skipped",
                   _short_repr(name))
    return False


def _parse_display(doc: Mapping[str, Any]) -> DisplayConfig:
    d = DisplayConfig()
    r = _TableReader(doc, "display", _field_names(DisplayConfig))
    return DisplayConfig(clock=r.choice("clock", d.clock, (CLOCK_12H, CLOCK_24H)))


def _parse_ui(doc: Mapping[str, Any]) -> UiConfig:
    """``[ui]``: ``motion`` (any case; true -> "lively", false -> "off"); anything else is the default."""
    d = UiConfig()
    r = _TableReader(doc, "ui", _field_names(UiConfig))
    raw = r._get("motion")
    if isinstance(raw, bool):
        return UiConfig(motion=MOTION_LIVELY if raw else MOTION_OFF)
    return UiConfig(motion=r.choice("motion", d.motion, MOTION_CHOICES))


def _parse_look(doc: Mapping[str, Any]) -> LookConfig:
    """``[look]``: ``sounds`` (any case; true -> "soft", false -> "off"), ``board`` and ``second_screen``
    (booleans); anything else is the default."""
    d = LookConfig()
    r = _TableReader(doc, "look", _field_names(LookConfig))
    raw = r._get("sounds")
    if isinstance(raw, bool):
        sounds = SOUNDS_SOFT if raw else SOUNDS_OFF
    else:
        sounds = r.choice("sounds", d.sounds, SOUNDS_CHOICES)
    return LookConfig(sounds=sounds, board=r.boolean("board", d.board),
                      second_screen=r.boolean("second_screen", d.second_screen))


ASK_ENABLED_ENV = "JARVIS_ASK_ENABLED"
_ENV_TRUE = frozenset({"1", "true", "yes", "on"})
_ENV_FALSE = frozenset({"0", "false", "no", "off"})


def _enabled_override(enabled: bool, environ: Mapping[str, str] | None, name: str, setting: str) -> bool:
    """``enabled`` unless the environment variable ``name`` says true or false (a bad value is
    reported and the config.toml value kept)."""
    override = _clean_value((environ or {}).get(name)).lower()
    if override in _ENV_TRUE or override in _ENV_FALSE:
        return override in _ENV_TRUE
    if override:
        logger.warning("%s should be true or false; using config.toml %s", name, setting)
    return enabled


def env_enabled(name: str, environ: Mapping[str, str] | None = None) -> bool | None:
    """What the environment variable ``name`` (JARVIS_MEETINGS_ENABLED ...) forces: True, False, or None when it is not
    set (or is not true / false), as ``_enabled_override`` reads it. Reads ``environ`` (default ``os.environ``, which
    already holds what .env gave); never the .env file itself."""
    override = _clean_value((os.environ if environ is None else environ).get(name)).lower()
    if override in _ENV_TRUE:
        return True
    return False if override in _ENV_FALSE else None


def _parse_ask(doc: Mapping[str, Any], environ: Mapping[str, str] | None = None) -> AskConfig:
    """``[ask]`` from config.toml; ``JARVIS_ASK_ENABLED`` (e.g. in the gitignored ``.env``)
    overrides ``enabled`` so a personal setting never has to change the tracked file."""
    d = AskConfig()
    r = _TableReader(doc, "ask", _field_names(AskConfig))
    numbers = {key: r.integer(key, getattr(d, key), low, high) for key, (low, high) in ASK_RANGES.items()}
    calendars = []
    for name in r.names("calendars", d.calendars, allow_empty=False):
        if _CALENDAR_ID_RE.fullmatch(name) and not name.startswith("-"):
            calendars.append(name)
        else:
            logger.warning("config.toml: ask.calendars entry %s is not a calendar id; skipped", _short_repr(name))
    enabled = _enabled_override(r.boolean("enabled", d.enabled), environ, ASK_ENABLED_ENV, "ask.enabled")
    return AskConfig(
        enabled=enabled,
        model=r.string("model", d.model, pattern=_MODEL_RE),
        calendars=tuple(calendars) or d.calendars,
        hardened_flags=r.boolean("hardened_flags", d.hardened_flags),
        read_mail=r.boolean("read_mail", d.read_mail),
        **numbers,
    )


RESEARCH_ENABLED_ENV = "JARVIS_RESEARCH_ENABLED"


def _parse_research(doc: Mapping[str, Any], environ: Mapping[str, str] | None = None) -> ResearchConfig:
    """``[research]`` from config.toml; ``JARVIS_RESEARCH_ENABLED`` (e.g. in the gitignored ``.env``)
    overrides ``enabled`` both ways, like JARVIS_ASK_ENABLED."""
    d = ResearchConfig()
    r = _TableReader(doc, "research", _field_names(ResearchConfig))
    numbers = {key: r.integer(key, getattr(d, key), low, high) for key, (low, high) in RESEARCH_RANGES.items()}
    enabled = _enabled_override(r.boolean("enabled", d.enabled), environ, RESEARCH_ENABLED_ENV, "research.enabled")
    return ResearchConfig(
        enabled=enabled,
        planner_may_ask=r.boolean("planner_may_ask", d.planner_may_ask),
        model=r.string("model", d.model, pattern=_MODEL_RE),
        **numbers,
    )


PRODUCTIVITY_ENABLED_ENV = "JARVIS_PRODUCTIVITY_ENABLED"
_MIN_DAY_MINUTES = 60   # day_end must be more than this after day_start


def _minutes(text: str) -> int:
    hours, _, minutes = text.partition(":")
    return int(hours) * 60 + int(minutes)


def _parse_productivity(doc: Mapping[str, Any], environ: Mapping[str, str] | None = None) -> ProductivityConfig:
    """``[productivity]`` from config.toml; ``JARVIS_PRODUCTIVITY_ENABLED`` (e.g. in the gitignored
    ``.env``) overrides ``enabled`` both ways, like JARVIS_ASK_ENABLED."""
    d = ProductivityConfig()
    r = _TableReader(doc, "productivity", _field_names(ProductivityConfig))
    numbers = {key: r.integer(key, getattr(d, key), low, high) for key, (low, high) in PRODUCTIVITY_RANGES.items()}
    times = {key: r.time_of_day(key, getattr(d, key)) for key in PRODUCTIVITY_TIMES}
    flags = {key: r.boolean(key, getattr(d, key))
             for key in ("memory", "memory_suggestions", "plan_offer", "prep_offers", "prep_other_accounts",
                         "prep_speak_minimized", "minimized_check", "followups")}
    enabled = _enabled_override(r.boolean("enabled", d.enabled), environ, PRODUCTIVITY_ENABLED_ENV,
                                "productivity.enabled")
    skip: list[str] = []
    for word in r.names("prep_skip_words", d.prep_skip_words):
        folded = " ".join(word.casefold().split())
        if folded and folded not in skip:
            skip.append(folded)
    if _minutes(times["day_end"]) <= _minutes(times["day_start"]) + _MIN_DAY_MINUTES:
        logger.warning("config.toml: productivity.day_end (%s) must be more than an hour after day_start (%s); "
                       "using %s-%s", times["day_end"], times["day_start"], d.day_start, d.day_end)
        times["day_start"], times["day_end"] = d.day_start, d.day_end
    if numbers["prep_lookback_days"] > numbers["scan_days"]:
        logger.warning("config.toml: productivity.prep_lookback_days = %d is more than scan_days; using %d",
                       numbers["prep_lookback_days"], numbers["scan_days"])
        numbers["prep_lookback_days"] = numbers["scan_days"]
    return ProductivityConfig(enabled=enabled, prep_skip_words=tuple(skip), **flags, **times, **numbers)


MEETINGS_ENABLED_ENV = "JARVIS_MEETINGS_ENABLED"


def _parse_meetings(doc: Mapping[str, Any], environ: Mapping[str, str] | None = None) -> MeetingsConfig:
    """``[meetings]`` from config.toml; ``JARVIS_MEETINGS_ENABLED`` (e.g. in the gitignored ``.env``)
    overrides ``enabled`` both ways, like JARVIS_PRODUCTIVITY_ENABLED."""
    d = MeetingsConfig()
    r = _TableReader(doc, "meetings", _field_names(MeetingsConfig))
    enabled = _enabled_override(r.boolean("enabled", d.enabled), environ, MEETINGS_ENABLED_ENV, "meetings.enabled")
    return MeetingsConfig(enabled=enabled, device=r.choice("device", d.device, SPEECH_DEVICES),
                          live=r.boolean("live", d.live), live_model=r.choice("live_model", d.live_model, TALK_MODELS),
                          live_claude=r.boolean("live_claude", d.live_claude))


DESKTOP_ENABLED_ENV = "JARVIS_DESKTOP_ENABLED"


def _absolute_folder(text: str) -> bool:
    """A drive-rooted folder such as C:\\Users\\you\\Uni (never a network or relative path)."""
    return (len(text) >= 3 and text[0].isascii() and text[0].isalpha() and text[1] == ":" and text[2] in "\\/"
            and not any(ord(char) < 0x20 for char in text))


def _desktop_texts(r: _TableReader, key: str, default: tuple[str, ...]) -> list[tuple[int, str]]:
    """``desktop.<key>``, a list of texts (one text counts as a list of one), as (entry number from 1, text) pairs.
    Its warnings name the setting and an entry's number, never a value: an entry may be a folder path."""
    value = r._get(key)
    if value is _MISSING:
        return list(enumerate(default, 1))
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        logger.warning("config.toml: desktop.%s is not a list; using the default", key)
        return list(enumerate(default, 1))
    texts: list[tuple[int, str]] = []
    for number, item in enumerate(value, 1):
        if isinstance(item, str) and item.strip():
            texts.append((number, item.strip()))
        else:
            logger.warning("config.toml: desktop.%s entry %d is %s; skipped", key, number,
                           "empty" if isinstance(item, str) else "not a text value")
    return texts


def _parse_desktop(doc: Mapping[str, Any], environ: Mapping[str, str] | None = None,
                   window_combo: str = DEFAULT_COMBO) -> DesktopConfig:
    """``[desktop]`` from config.toml; ``JARVIS_DESKTOP_ENABLED`` (e.g. in the gitignored ``.env``) overrides
    ``enabled`` both ways, like JARVIS_MEETINGS_ENABLED. A folder name Jarvis does not know, an extra folder that is
    not an absolute local folder and a HUD key that is the window key (``window_combo``) are refused with a warning.
    The warnings about folders, extra_folders and screenshots_dir (and a [desktop] that is not a table) name the
    setting and an entry's number only, never a value: it may be one of your folder paths. Whether an extra folder
    lies under your user folder is checked when the desktop feature starts (desktop.paths)."""
    d = DesktopConfig()
    r = _TableReader(doc, "desktop", _field_names(DesktopConfig), echo=False)
    enabled = _enabled_override(r.boolean("enabled", d.enabled), environ, DESKTOP_ENABLED_ENV, "desktop.enabled")
    folders: list[str] = []
    for number, name in _desktop_texts(r, "folders", d.folders):
        folded = name.casefold()
        if folded not in DESKTOP_FOLDERS:
            logger.warning("config.toml: desktop.folders entry %d is not one of %s; skipped", number,
                           ", ".join(DESKTOP_FOLDERS))
        elif folded not in folders:
            folders.append(folded)
    extra: list[str] = []
    for number, path in _desktop_texts(r, "extra_folders", d.extra_folders):
        if not _absolute_folder(path):
            logger.warning("config.toml: desktop.extra_folders entry %d is not a full folder path such as "
                           "C:\\Users\\you\\Uni; skipped", number)
        elif path.casefold() not in (seen.casefold() for seen in extra):
            extra.append(path)
    shots = r._get("screenshots_dir")
    screenshots = d.screenshots_dir
    if isinstance(shots, str) and (not shots.strip() or _absolute_folder(shots.strip())):
        screenshots = shots.strip()
    elif shots is not _MISSING:
        logger.warning("config.toml: desktop.screenshots_dir is not a full folder path; using the default "
                       "(Jarvis\\Screenshots in your user folder)")
    hud_key = r.combo("hud_key", d.hud_key)
    if hud_key == window_combo:
        fallback = d.hud_key if d.hud_key != window_combo else ""
        logger.warning("config.toml: desktop.hud_key %s is the window key ([hotkey] combo); %s", hud_key,
                       f"using {fallback}" if fallback else "no HUD key (the Dock's Desktop still switches)")
        hud_key = fallback
    return DesktopConfig(enabled=enabled, folders=tuple(folders), extra_folders=tuple(extra),
                         hide_from_capture=r.boolean("hide_from_capture", d.hide_from_capture),
                         screenshots_dir=screenshots, undo_days=r.integer("undo_days", d.undo_days, *UNDO_DAYS_RANGE),
                         hud_key=hud_key, apps=r.boolean("apps", d.apps))


AGENT_ENABLED_ENV = "JARVIS_AGENT_ENABLED"


def _parse_agent(doc: Mapping[str, Any], environ: Mapping[str, str] | None = None) -> AgentConfig:
    """``[agent]`` from config.toml; ``JARVIS_AGENT_ENABLED`` (e.g. in the gitignored ``.env``) overrides ``enabled``
    both ways, like JARVIS_DESKTOP_ENABLED. Bad values fall back to the defaults, but a ``private`` that is no list
    grants nothing: whoever writes one means to narrow it. A workspace that is not a full local
    folder is refused here; whether it lies under OneDrive is checked when a task starts (agent.workspace). The
    warnings about the workspace (and a [agent] that is not a table) name the setting only: it may be a folder path."""
    d = AgentConfig()
    r = _TableReader(doc, "agent", _field_names(AgentConfig), echo=False)
    enabled = _enabled_override(r.boolean("enabled", d.enabled), environ, AGENT_ENABLED_ENV, "agent.enabled")
    raw = r._get("workspace")
    workspace = d.workspace
    if isinstance(raw, str) and (not raw.strip() or _absolute_folder(raw.strip())):
        workspace = raw.strip()
    elif raw is not _MISSING:
        logger.warning("config.toml: agent.workspace is not a full folder path; using the default (Jarvis\\Workspace "
                       "in your user folder)")
    private = d.private
    listed = r._get("private")
    if isinstance(listed, list):
        names = [item.strip().casefold() for item in listed if isinstance(item, str)]
        private = tuple(name for name in AGENT_PRIVATE if name in names)
        if len(names) != len(listed) or any(name not in AGENT_PRIVATE for name in names):
            logger.warning("config.toml: agent.private has an entry that is none of %s; it grants nothing",
                           ", ".join(AGENT_PRIVATE))
    elif listed is not _MISSING:
        private = ()              # the owner meant to narrow it: nothing rather than everything
        logger.warning("config.toml: agent.private is not a list; it grants nothing (a list of %s does)",
                       ", ".join(AGENT_PRIVATE))
    return AgentConfig(enabled=enabled, model=r.string("model", d.model, pattern=_MODEL_RE),
                       effort=r.choice("effort", d.effort, AGENT_EFFORTS),
                       max_turns=r.integer("max_turns", d.max_turns, *AGENT_RANGES["max_turns"]),
                       max_minutes=r.integer("max_minutes", d.max_minutes, *AGENT_RANGES["max_minutes"]),
                       tasks_per_day=r.integer("tasks_per_day", d.tasks_per_day, *AGENT_RANGES["tasks_per_day"]),
                       search_engine=r.choice("search_engine", d.search_engine, AGENT_SEARCH_ENGINES),
                       workspace=workspace, private=private,
                       speak_private=r.boolean("speak_private", d.speak_private),
                       drive=r.boolean("drive", d.drive),
                       max_pages=r.integer("max_pages", d.max_pages, *AGENT_RANGES["max_pages"]),
                       max_actions=r.integer("max_actions", d.max_actions, *AGENT_RANGES["max_actions"]),
                       max_sends=r.integer("max_sends", d.max_sends, *AGENT_RANGES["max_sends"]),
                       chrome_extension=r.boolean("chrome_extension", d.chrome_extension))


TALK_ENABLED_ENV = "JARVIS_TALK_ENABLED"


def _parse_talk(doc: Mapping[str, Any], environ: Mapping[str, str] | None = None,
                window_combo: str = DEFAULT_COMBO, hud_combo: str = DEFAULT_HUD_KEY) -> TalkConfig:
    """``[talk]`` from config.toml; ``JARVIS_TALK_ENABLED`` (e.g. in the gitignored ``.env``) overrides ``enabled``
    both ways, like JARVIS_AGENT_ENABLED. A talk key that is the window key or the HUD key is refused with a
    warning (the default, unless that is the clash too: then no talk key). ``hints`` keeps up to TALK_HINTS_MAX
    short texts; its warnings name an entry's number, never its text."""
    d = TalkConfig()
    r = _TableReader(doc, "talk", _field_names(TalkConfig))
    enabled = _enabled_override(r.boolean("enabled", d.enabled), environ, TALK_ENABLED_ENV, "talk.enabled")
    key = r.combo("key", d.key)
    taken = {combo for combo in (window_combo, hud_combo) if combo}
    if key in taken:
        fallback = d.key if d.key not in taken else ""
        logger.warning("config.toml: talk.key %s is already %s; %s", key,
                       "the window key ([hotkey] combo)" if key == window_combo else "the HUD key ([desktop] hud_key)",
                       f"using {fallback}" if fallback else "no talk key")
        key = fallback
    hints: list[str] = []
    listed = r._get("hints")
    if isinstance(listed, list):
        for number, item in enumerate(listed, 1):
            text = " ".join(item.split()) if isinstance(item, str) else ""
            if not text or len(text) > TALK_HINT_CHARS or any(ord(char) < 0x20 for char in text):
                logger.warning("config.toml: talk.hints entry %d is not a short name; left out", number)
            elif len(hints) < TALK_HINTS_MAX and text.casefold() not in {hint.casefold() for hint in hints}:
                hints.append(text)
        if len(listed) > TALK_HINTS_MAX:
            logger.warning("config.toml: talk.hints has more than %d names; the first %d are used",
                           TALK_HINTS_MAX, TALK_HINTS_MAX)
    elif listed is not _MISSING:
        logger.warning("config.toml: talk.hints is not a list of names; none are used")
    return TalkConfig(enabled=enabled, key=key, model=r.choice("model", d.model, TALK_MODELS),
                      device=r.choice("device", d.device, SPEECH_DEVICES),
                      keep_warm_minutes=r.integer("keep_warm_minutes", d.keep_warm_minutes,
                                                  *TALK_RANGES["keep_warm_minutes"]),
                      warm_at_open=r.boolean("warm_at_open", d.warm_at_open),
                      quiet_ms=r.integer("quiet_ms", d.quiet_ms, *TALK_RANGES["quiet_ms"]),
                      hints=tuple(hints), live_captions=r.choice("live_captions", d.live_captions, LIVE_CAPTIONS))


INSTANT_ENABLED_ENV = "JARVIS_INSTANT_ENABLED"


def _parse_instant(doc: Mapping[str, Any], environ: Mapping[str, str] | None = None) -> InstantConfig:
    """``[instant]`` from config.toml; ``JARVIS_INSTANT_ENABLED`` (e.g. in the gitignored ``.env``) overrides
    ``enabled`` both ways, like JARVIS_TALK_ENABLED. A town that is not a short line of text is left out with a warning
    that never quotes it."""
    d = InstantConfig()
    r = _TableReader(doc, "instant", _field_names(InstantConfig))
    enabled = _enabled_override(r.boolean("enabled", d.enabled), environ, INSTANT_ENABLED_ENV, "instant.enabled")
    town = doc.get("instant", {}).get("town", "") if isinstance(doc.get("instant"), Mapping) else ""
    if not isinstance(town, str) or (town.strip() and not INSTANT_TOWN_RE.fullmatch(town.strip())):
        logger.warning("config.toml: instant.town is not a short town name; none is used")
        town = ""
    return InstantConfig(enabled=enabled, weather=r.boolean("weather", d.weather),
                         currency=r.boolean("currency", d.currency), town=" ".join(town.split()),
                         temperature=r.choice("temperature", d.temperature, INSTANT_TEMPERATURES),
                         calendar=r.boolean("calendar", d.calendar))


STANDING_ENABLED_ENV = "JARVIS_STANDING_ENABLED"


def _parse_standing(doc: Mapping[str, Any], environ: Mapping[str, str] | None = None) -> StandingConfig:
    """``[standing]`` from config.toml; ``JARVIS_STANDING_ENABLED`` (e.g. in the gitignored ``.env``) overrides
    ``enabled`` both ways, like JARVIS_AGENT_ENABLED. Bad values fall back to the defaults with a warning."""
    d = StandingConfig()
    r = _TableReader(doc, "standing", _field_names(StandingConfig))
    enabled = _enabled_override(r.boolean("enabled", d.enabled), environ, STANDING_ENABLED_ENV, "standing.enabled")
    numbers = {key: r.integer(key, getattr(d, key), low, high) for key, (low, high) in STANDING_RANGES.items()}
    return StandingConfig(enabled=enabled, model=r.string("model", d.model, pattern=_MODEL_RE),
                          rule_model=r.string("rule_model", d.rule_model, pattern=_MODEL_RE),
                          quiet_from=r.time_of_day("quiet_from", d.quiet_from),
                          quiet_until=r.time_of_day("quiet_until", d.quiet_until),
                          open_when_closed=r.boolean("open_when_closed", d.open_when_closed), **numbers)


def _parse_wake(doc: Mapping[str, Any]) -> WakeConfig:
    """``[wake]`` from config.toml, or the defaults when the table is absent (the repo's config.toml has none)."""
    d = WakeConfig()
    r = _TableReader(doc, "wake", _field_names(WakeConfig))
    return WakeConfig(only_my_voice=r.boolean("only_my_voice", d.only_my_voice),
                      approve_by_voice=r.boolean("approve_by_voice", d.approve_by_voice))


def _parse_local_model(doc: Mapping[str, Any]) -> LocalModelConfig:
    """``[local_model]`` from config.toml, or the defaults when the table is absent (the repo's config.toml has none)."""
    d = LocalModelConfig()
    r = _TableReader(doc, "local_model", _field_names(LocalModelConfig))
    return LocalModelConfig(enabled=r.boolean("enabled", d.enabled), fallback=r.boolean("fallback", d.fallback),
                            max_tokens=r.integer("max_tokens", d.max_tokens, 64, 1024),
                            timeout_seconds=r.integer("timeout_seconds", d.timeout_seconds, 15, 300),
                            idle_minutes=r.integer("idle_minutes", d.idle_minutes, 1, 120))


def _parse_briefing(doc: Mapping[str, Any]) -> BriefingConfig:
    """``[briefing]`` from config.toml, or the defaults when the table is absent (the repo's config.toml has none)."""
    d = BriefingConfig()
    r = _TableReader(doc, "briefing", _field_names(BriefingConfig))
    numbers = {name: r.integer(name, getattr(d, name), low, high) for name, (low, high) in BRIEFING_RANGES.items()}
    return BriefingConfig(rundown=r.boolean("rundown", d.rundown), **numbers)


def _parse_todo(doc: Mapping[str, Any]) -> TodoConfig:
    """``[todo]`` from config.toml, or the defaults when the table is absent."""
    d = TodoConfig()
    r = _TableReader(doc, "todo", _field_names(TodoConfig))
    return TodoConfig(rescan_hours=r.hours("rescan_hours", d.rescan_hours, *TODO_RESCAN_RANGE),
                      notion_database=_database_id(r.table.get("notion_database", "")))


def _parse_autonomy(doc: Mapping[str, Any]) -> AutonomyConfig:
    """``[autonomy]`` from config.toml, or the defaults (everything on) when the table is absent."""
    d = AutonomyConfig()
    r = _TableReader(doc, "autonomy", _field_names(AutonomyConfig))
    return AutonomyConfig(enabled=r.boolean("enabled", d.enabled), todos=r.boolean("todos", d.todos),
                          calendar=r.boolean("calendar", d.calendar), rsvp=r.boolean("rsvp", d.rsvp),
                          settings=r.boolean("settings", d.settings), meetings=r.boolean("meetings", d.meetings),
                          capture=r.boolean("capture", d.capture), docs=r.boolean("docs", d.docs),
                          trust=r.boolean("trust", d.trust), web_sites=r.boolean("web_sites", d.web_sites),
                          followups=r.boolean("followups", d.followups), rules=r.boolean("rules", d.rules),
                          digest=r.boolean("digest", d.digest),
                          digest_times=r.times("digest_times", d.digest_times, *AUTONOMY_DIGEST_TIMES),
                          prep=r.boolean("prep", d.prep),
                          prep_ahead_minutes=r.integer("prep_ahead_minutes", d.prep_ahead_minutes,
                                                       *AUTONOMY_PREP_MINUTES),
                          prep_ahead_per_day=r.integer("prep_ahead_per_day", d.prep_ahead_per_day,
                                                       *AUTONOMY_PREP_PER_DAY),
                          inbox=r.boolean("inbox", d.inbox), inbox_file=r.boolean("inbox_file", d.inbox_file),
                          inbox_drafts=r.boolean("inbox_drafts", d.inbox_drafts),
                          inbox_time=r.time_of_day("inbox_time", d.inbox_time),
                          inbox_max_file=r.integer("inbox_max_file", d.inbox_max_file, *AUTONOMY_INBOX_MAX_FILE),
                          defaults=r.boolean("defaults", d.defaults),
                          defaults_at=r.time_of_day("defaults_at", d.defaults_at))


def _parse_review(doc: Mapping[str, Any]) -> ReviewConfig:
    """``[review]`` from config.toml, or the defaults (on, Sunday 18:00, spoken) when the table is absent."""
    d = ReviewConfig()
    r = _TableReader(doc, "review", _field_names(ReviewConfig))
    return ReviewConfig(enabled=r.boolean("enabled", d.enabled), day=r.choice("day", d.day, REVIEW_DAYS),
                        time=r.time_of_day("time", d.time), speak=r.boolean("speak", d.speak))


def _parse_coder(doc: Mapping[str, Any]) -> CoderConfig:
    """``[coder]`` from config.toml, or the defaults when the table is absent. Bad values fall back with a warning."""
    d = CoderConfig()
    r = _TableReader(doc, "coder", _field_names(CoderConfig), echo=False)
    return CoderConfig(model=r.choice("model", d.model, CODER_MODELS),
                       sub_model=r.choice("sub_model", d.sub_model, CODER_MODELS),
                       max_turns=r.integer("max_turns", d.max_turns, *CODER_TURNS_RANGE),
                       roots=r.names("roots", d.roots, allow_empty=False))


def _database_id(raw: object) -> str:
    """``[todo] notion_database`` as 32 lowercase hex characters ("" = off). A value that is not an id or a Notion URL is
    off with a warning that does not repeat it."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return ""
    try:
        return normalize_page_id(raw)       # type: ignore[arg-type]
    except ValueError:
        logger.warning("config.toml: todo.notion_database is not a Notion database id or URL; the Notion to-do list is off")
        return ""


def _parse_docs(doc: Mapping[str, Any]) -> DocsConfig:
    """``[docs]`` from config.toml, or the defaults when the table is absent (the repo's config.toml has none: the
    installed copy keeps its own). A bad export_folder (not a full folder path) is the default; the warning names the
    setting only (it may be a folder path)."""
    d = DocsConfig()
    r = _TableReader(doc, "docs", _field_names(DocsConfig), echo=False)
    raw = r._get("export_folder")
    folder = d.export_folder
    if isinstance(raw, str) and (not raw.strip() or _absolute_folder(raw.strip())):
        folder = raw.strip()
    elif raw is not _MISSING:
        logger.warning("config.toml: docs.export_folder is not a full folder path; using the default (Jarvis\\Exports "
                       "in your user folder)")
    return DocsConfig(enabled=r.boolean("enabled", d.enabled), export_folder=folder)


def _parse_microsoft(doc: Mapping[str, Any]) -> MicrosoftConfig:
    """``[microsoft]``, or the defaults (no client id, tenant "common") when the table is absent. A client id that is
    not a GUID is left out with a warning that does not repeat it; a tenant that is neither one of MICROSOFT_TENANTS
    nor a directory id is "common"."""
    d = MicrosoftConfig()
    r = _TableReader(doc, "microsoft", _field_names(MicrosoftConfig))
    raw = r.table.get("client_id", "")
    client_id = raw.strip() if isinstance(raw, str) else ""
    if client_id and not _GUID_RE.fullmatch(client_id):
        logger.warning("config.toml: microsoft.client_id is not an Application (client) id like "
                       "00000000-0000-0000-0000-000000000000; Outlook accounts stay unconnected")
        client_id = ""
    elif not isinstance(raw, str):
        logger.warning("config.toml: microsoft.client_id should be a text value; Outlook accounts stay unconnected")
    tenant = r.string("tenant", d.tenant)
    if tenant.casefold() in MICROSOFT_TENANTS:
        tenant = tenant.casefold()
    elif not _GUID_RE.fullmatch(tenant):
        logger.warning("config.toml: microsoft.tenant should be common, consumers, organizations or a directory id; "
                       "using common")
        tenant = d.tenant
    return MicrosoftConfig(client_id=client_id, tenant=tenant)


def _parse_mcp(doc: Mapping[str, Any]) -> McpConfig:
    """``[mcp]`` from config.toml, or the defaults (off) when the table is absent (the repo's config.toml has none)."""
    d = McpConfig()
    r = _TableReader(doc, "mcp", _field_names(McpConfig))
    return McpConfig(enabled=r.boolean("enabled", d.enabled))


def _parse_assistant(doc: Mapping[str, Any]) -> AssistantConfig:
    """``[assistant]``: Jarvis's own voice (greeting, "ready to view", answers, results)."""
    d = AssistantConfig()
    r = _TableReader(doc, "assistant", _field_names(AssistantConfig))
    flags = {key: r.boolean(key, getattr(d, key))
             for key in ("speak", "greet", "greeting_context", "speak_replies", "speak_results",
                         "scheduled_prompt")}
    return AssistantConfig(address=r.string("address", d.address, allow_empty=True, pattern=ADDRESS_RE),
                           **flags)


def _parse_live(doc: Mapping[str, Any]) -> LiveConfig:
    """``[live]``: the LIVE tab. ``auto_open`` also takes true ("tab") and false ("off")."""
    d = LiveConfig()
    r = _TableReader(doc, "live", _field_names(LiveConfig))
    raw = r._get("auto_open")
    if isinstance(raw, bool):
        auto_open = LIVE_OPEN_TAB if raw else LIVE_OPEN_OFF
    else:
        auto_open = r.choice("auto_open", d.auto_open, LIVE_OPEN_CHOICES)
    return LiveConfig(enabled=r.boolean("enabled", d.enabled), auto_open=auto_open,
                      background=r.boolean("background", d.background), text=r.boolean("text", d.text),
                      pictures=r.boolean("pictures", d.pictures),
                      page_snapshots=r.boolean("page_snapshots", d.page_snapshots))


def _parse_notion_version(doc: Mapping[str, Any]) -> str:
    r = _TableReader(doc, "notion", ("version",))
    return r.string("version", DEFAULT_NOTION_VERSION, pattern=_NOTION_VERSION_RE)


# --------------------------------------------------------------------------
# Secret redaction
# --------------------------------------------------------------------------

_TOKEN_SHAPE_RE = re.compile(r"\b(?:secret_|ntn_)[A-Za-z0-9]{20,}")
_secrets_lock = threading.Lock()
_secrets: tuple[str, ...] = ()   # replaced, never mutated; longest first


def register_secret(secret: str) -> None:
    """Make RedactingFilter mask ``secret``. Empty or short values are ignored."""
    global _secrets
    if not isinstance(secret, str):
        return
    secret = secret.strip()
    if len(secret) < _MIN_SECRET_LEN:
        return
    with _secrets_lock:
        merged = set(_secrets) | _escaped_forms(secret)
        # Longest first so a secret that contains another is masked whole.
        _secrets = tuple(sorted(merged, key=lambda s: (-len(s), s)))


def _escaped_forms(secret: str) -> set[str]:
    # A value with control characters or quotes shows up escaped when an
    # exception quotes it with repr() (requests' InvalidHeader does) or as JSON.
    return {secret, repr(secret)[1:-1], json.dumps(secret)[1:-1]}


def redact(text: str) -> str:
    """Replace registered secrets and token-shaped strings with [REDACTED]."""
    for secret in _secrets:
        if secret in text:
            text = text.replace(secret, REDACTED)
    return _TOKEN_SHAPE_RE.sub(REDACTED, text)


_exception_formatter = logging.Formatter()


class RedactingFilter(logging.Filter):
    """Handler filter that masks secrets in the message and the traceback.

    The message is formatted here (``msg % args``) and stored back with
    ``args = None`` so no later formatter can reintroduce a secret from the
    arguments. The traceback text is rendered into ``exc_text``, which
    ``logging.Formatter`` uses instead of re-rendering ``exc_info``.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(_render_message(record))
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = _exception_formatter.formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        return True


def _render_message(record: logging.LogRecord) -> str:
    try:
        return record.getMessage()
    except Exception:
        # Mismatched %-args: keep the line (still redacted) instead of losing it.
        return f"{record.msg!s} (args: {record.args!r})"


# --------------------------------------------------------------------------
# Logging setup
# --------------------------------------------------------------------------

def setup_logging(log_dir: Path | None = None, *, debug: bool = False,
                  keep_open: bool = True) -> Path:
    """Log to today's file (and stderr when there is one). Idempotent.

    Returns the path of today's log file (``DailyFileHandler``). If ``log_dir``
    cannot be created the log goes to %TEMP%\\briefing-reader\\logs instead.
    ``keep_open=False`` opens the file only while writing a record: for a
    process that runs all day (the hotkey agent). Files older than
    LOG_KEEP_DAYS are deleted here (whatever can't be is left for next time).
    """
    root = logging.getLogger()
    _remove_own_handlers(root)

    wanted = Path(log_dir) if log_dir is not None else default_data_dir() / "logs"
    fallback = Path(tempfile.gettempdir()) / APP_NAME / "logs"
    file_handler, used_dir = _open_log_file((wanted, fallback), keep_open=keep_open)
    if used_dir is not None:
        prune_logs(used_dir)

    handlers: list[logging.Handler] = [] if file_handler is None else [file_handler]
    if sys.stderr is not None:   # None under pythonw
        handlers.append(logging.StreamHandler(sys.stderr))
    formatter = logging.Formatter(LOG_FORMAT)
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(RedactingFilter())
        setattr(handler, _HANDLER_TAG, True)
        root.addHandler(handler)

    root.setLevel(logging.DEBUG if debug else logging.INFO)
    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    for name in _SILENT_LOGGERS:
        logging.getLogger(name).setLevel(logging.CRITICAL)
    _install_excepthooks()

    if file_handler is None:
        logger.error("Could not open a log file in %s or %s", wanted, fallback)
        return wanted / LOG_FILE_NAME
    if used_dir != wanted:
        logger.warning("Could not use the log folder %s; logging to %s instead", wanted, used_dir)
    return Path(file_handler.baseFilename)


def _remove_own_handlers(root: logging.Logger) -> None:
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_TAG, False):
            root.removeHandler(handler)
            handler.close()


def open_for_append(path: str | Path, *, encoding: str = "utf-8", errors: str | None = None) -> Any:
    """A text file opened to append, safe for several processes at once (the log, traces.py).

    Python's "a" mode on Windows seeks to the end and then writes, so two
    processes writing at once can overwrite each other's lines. A handle with
    only FILE_APPEND_DATA access makes Windows itself put every write at the
    end, so no line is lost (each flush is one write). Shared for read, write
    and delete, so it never blocks another process either."""
    if os.name != "nt":
        return open(path, "a", encoding=encoding, errors=errors)  # noqa: SIM115 - the caller closes it
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel32.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                       wintypes.DWORD, wintypes.HANDLE)
    create.restype = ctypes.c_void_p
    handle = create(str(path), _FILE_APPEND_DATA, _FILE_SHARE_ALL, None, _OPEN_ALWAYS, _FILE_ATTRIBUTE_NORMAL, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_WRONLY | getattr(os, "O_BINARY", 0))
    except OSError:
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        raise
    return open(fd, "a", encoding=encoding, errors=errors)  # noqa: SIM115 - the caller closes it


def log_file_for(directory: Path, day: str) -> Path:
    """The log file of one day ("YYYY-MM-DD", local time): briefing-reader-2026-12-06.log."""
    stem, suffix = os.path.splitext(LOG_FILE_NAME)
    return Path(directory) / f"{stem}-{day}{suffix}"


class DailyFileHandler(logging.FileHandler):
    """Appends each record to its day's file (log_file_for), opened in append mode and never renamed, so any number
    of processes can write side by side: none can lose another's lines the way renaming rotation did on Windows.
    ``keep_open=False`` closes the file after every record (a process that runs all day). Past LOG_DAY_MAX_BYTES in a
    day only WARNING and above are written."""

    def __init__(self, directory: Path, *, keep_open: bool = True, encoding: str = "utf-8",
                 day: Callable[[float], str] | None = None) -> None:
        self.directory = Path(directory)
        self._day_of = day or (lambda created: time.strftime("%Y-%m-%d", time.localtime(created)))
        self.day = self._day_of(time.time())
        self.keep_open = keep_open
        super().__init__(log_file_for(self.directory, self.day), mode="a", encoding=encoding)  # proves the folder
        if not keep_open:
            self._close_stream()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            day = self._day_of(record.created)
            if day != self.day:                          # past midnight: the next day's file
                self._close_stream()
                self.day = day
                self.baseFilename = os.path.abspath(log_file_for(self.directory, day))
            if record.levelno < logging.WARNING and self._size() > LOG_DAY_MAX_BYTES:
                return
            super().emit(record)
        finally:
            if not self.keep_open:
                self._close_stream()

    def _open(self) -> Any:
        return open_for_append(self.baseFilename, encoding=self.encoding or "utf-8", errors=self.errors)

    def _size(self) -> int:
        stream = self.stream
        try:
            if stream is not None:
                stream.flush()
            return os.path.getsize(self.baseFilename)
        except (OSError, ValueError):
            return 0

    def _close_stream(self) -> None:
        stream, self.stream = self.stream, None
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass


def prune_logs(directory: Path, *, keep_days: int = LOG_KEEP_DAYS, now: float | None = None) -> int:
    """Deletes this app's log files (briefing-reader*.log*, the old rotation's names too) last written more than
    ``keep_days`` ago. Returns how many went; a file another process holds is left for next time."""
    stem = os.path.splitext(LOG_FILE_NAME)[0]
    cutoff = (time.time() if now is None else now) - keep_days * 86400.0
    gone = 0
    try:
        entries = list(Path(directory).glob(f"{stem}*.log*"))
    except OSError:
        return 0
    for path in entries:
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
                gone += 1
        except OSError:
            continue
    return gone


def _open_log_file(directories: Sequence[Path], *, keep_open: bool = True,
                   ) -> tuple[DailyFileHandler | None, Path | None]:
    for directory in directories:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            handler = DailyFileHandler(directory, keep_open=keep_open)
        except OSError:
            continue
        return handler, directory
    return None, None


# --------------------------------------------------------------------------
# Uncaught exceptions
# --------------------------------------------------------------------------

_previous_excepthook: Any = None
_previous_threading_excepthook: Any = None


def _install_excepthooks() -> None:
    global _previous_excepthook, _previous_threading_excepthook
    if sys.excepthook is not _log_uncaught_exception:
        _previous_excepthook = sys.excepthook
        sys.excepthook = _log_uncaught_exception
    if threading.excepthook is not _log_uncaught_thread_exception:
        _previous_threading_excepthook = threading.excepthook
        threading.excepthook = _log_uncaught_thread_exception


def _log_uncaught_exception(exc_type: type[BaseException], exc_value: BaseException | None,
                            exc_tb: TracebackType | None) -> None:
    """sys.excepthook: log with traceback (redacted) instead of printing raw.

    Ctrl+C goes to the previous hook untouched; the interpreter still exits
    with the usual KeyboardInterrupt status. Other exceptions are not passed
    on, because the default hook would print an unredacted traceback.
    """
    if exc_type is not None and issubclass(exc_type, KeyboardInterrupt):
        (_previous_excepthook or sys.__excepthook__)(exc_type, exc_value, exc_tb)
        return
    try:
        logger.critical("Uncaught exception", exc_info=(exc_type, exc_value, exc_tb))
    except Exception:
        sys.__excepthook__(exc_type, exc_value, exc_tb)


def _log_uncaught_thread_exception(args: threading.ExceptHookArgs) -> None:
    """threading.excepthook: same policy as the main thread; SystemExit is silent."""
    exc_type = args.exc_type
    if exc_type is not None and issubclass(exc_type, SystemExit):
        return
    if exc_type is not None and issubclass(exc_type, KeyboardInterrupt):
        (_previous_threading_excepthook or threading.__excepthook__)(args)
        return
    thread_name = args.thread.name if args.thread is not None else "unknown"
    try:
        logger.critical("Uncaught exception in thread %s", thread_name,
                        exc_info=(exc_type, args.exc_value, args.exc_traceback))
    except Exception:
        threading.__excepthook__(args)
