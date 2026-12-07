"""The desktop's local routes: simple requests handled on this PC with no planner run (SPEC section 2.2; no Qt).

A request typed on the HUD's bar that ask.routes calls a desktop request (ROUTE_DESKTOP) comes here first; only what
no route below takes goes to the planner (MODE_DESKTOP). Every pattern is a case-insensitive FULL match of the
whitespace-collapsed text, in the style of ask.routes (an optional leading "jarvis," / "please", an optional trailing
"." or "!"):

* Phase 1 (``route`` returns the step it stands for; the tier is INSTANT - the owner named the thing exactly - but
  for a bare web address):
  - "open|start|launch <app name>": an app of the context's Start-menu list whose name the words give exactly
    (case and spacing aside), never one on the never-open list (desktop.apps.never_item: by its name, id and exe);
  - "open|show (me) (my|the) <known folder> (folder)": Desktop, Documents, Downloads, Pictures, Music or Videos (the
    place is the context's when it lists that root);
  - "open <https address>" typed word for word, on a public host (guard.url_problem), or "open <saved site name>" (a
    context site's title exactly);
  - a bare web address with a common web ending ("open youtube.com"; https added, a public host) never opens at
    once (SPEC 2.1: only an https address typed word for word or a saved site does): a file of that very name in the
    folders allowed is found instead ("open logo.ai": the Illustrator file - its name never goes to the web), else
    the web page waits on a card for the owner's click, its host shown (ONE_CLICK, validate.FLAG_BARE_HOST);
  - "find|where is|where's <words>": when the local search (``search``: desktop.index on the desktop thread) finds
    at least one file with every word in its name.
* Phase 2, part 4 (the PC's controls, INSTANT, needing no candidates; the route's ``target`` is a desktop.pcctl
  PcAsk that desktop.pcctl carries out): "volume <n>|up|down|mute|unmute", "louder", "quieter", "mute", "unmute",
  "turn it|the volume up|down"; "pause|play|resume|next|skip|previous" (also "... the music" / "next song");
  "(set|start a) timer (for) <n> minutes ..." and "remind me in <n> minutes ..." (the label is the rest); "cancel|
  stop|end the timer(s)" (cancel_timer: the only way to one before P2.5's chips); "(take a) screenshot" and "...
  screenshot of the (active) window".
* Phase 2, part 5: "(start) focus (mode) for <n> minutes" (also "... for 2 hours", "... for an hour", "... for half
  an hour"): focus mode (desktop.pcctl.PcControl.focus; 1 to 240 minutes - a longer one is refused there, said).
* P2.R (p2r-3, D9's 7-day Undo): "undo", "undo that", "undo it", "undo the last change" / "... my last change" /
  "... the last one" (``undo_request``): the newest change within [desktop] undo_days comes back as its stamped card,
  rebuilt from its journal (desktop.service.recall_undo) - nothing is put back but by the owner's click on its Undo.

The app carries a Phase 1 route out on the desktop thread (desktop.service, desktop.executor: re-checked right before
its OS call) and says what came of it (desktop.executor.run_words); a PC control likewise (desktop.pcctl through
desktop.executor). ``route_words(found, address)`` is Jarvis's own sentence for a route as understood - what it
would do, and that nothing was opened (or changed) yet (the --desktop-dry-run's words) - or that it can't be done
yet (the HUD's caption for a later phase's request). Never a name: an app's, a site's or a file's name is other
people's text; only the known folders' own labels are said (and never a timer's label).

``desktop_request(text)`` is ask.routes' ROUTE_DESKTOP test (clear desktop verbs only): the shapes above, an opening
verb about something that is not Jarvis's own (mail, calendar, briefing, a screen), or a finding verb with a word that
says file, folder or place ("find my budget spreadsheet"; "find a time for lunch" stays an Ask).

Public API
==========
``LocalRoute(kind, tier, code, target, hits, words, folder)``; ``route(text, context=None, search=None)``;
``route_words(found, address="sir")``; ``desktop_request(text)``; ``pc_request(text)`` (the PC control the text
asks for, or None: pure); ``pc_what(asked)``; ``undo_request(text)``; ``KNOWN_FOLDER_WORDS``; ``WEB_ENDINGS``;
``NOT_YET_KINDS``.

Pure: nothing is logged here; LocalRoute's repr names its kind only.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..persona import with_address
from . import apps as desktop_apps
from . import guard, pcctl
from . import validate as dv
from .context import DesktopContext, Place
from .paths import ROOT_LABELS

# The known folders by the words the owner uses for them (paths.ROOT_LABELS' keys are the [desktop] folders names).
KNOWN_FOLDER_WORDS = {label.casefold(): key for key, label in ROOT_LABELS.items()}
# The web endings a bare address may have ("open youtube.com"); the document types (.md, .pdf ...: SPEC 2.3) and
# other file types that are also endings (.py, .sh, .ps ...) are not among them, so "open notes.md" stays a file. Some
# here are file types too (.ai, .ly, .it ...): that is why a bare address never opens at once - a file of that very
# name is found instead, else the web page waits for the owner's click.
WEB_ENDINGS = frozenset({"com", "org", "net", "edu", "gov", "uk", "io", "co", "us", "ca", "au", "nz", "ie", "eu",
                         "de", "fr", "nl", "es", "it", "jp", "in", "info", "app", "dev", "ai", "me", "tv", "ly",
                         "gg", "fm", "news", "online", "site", "tech", "blog"})
NOT_YET_KINDS: frozenset[str] = frozenset()        # P2.5 brought focus mode: no local route waits for a later part

_PREFIX = r"(?:jarvis[,:]?\s+)?(?:please\s+)?"
_SUFFIX = r"[.!]?"


def _pattern(core: str) -> re.Pattern[str]:
    return re.compile(_PREFIX + "(?:" + core + ")" + _SUFFIX, re.IGNORECASE | re.DOTALL)


_OPEN_APP_RE = _pattern(r"(?:open|start|launch)\s+(?:the\s+)?(?P<name>\S.*?)(?:\s+app)?")
_OPEN_FOLDER_RE = _pattern(r"(?:open\s+|show\s+(?:me\s+)?)(?:my\s+|the\s+)?"
                           r"(?P<folder>desktop|documents|downloads|pictures|music|videos)(?:\s+folder)?")
_OPEN_URL_RE = _pattern(r"open\s+(?P<url>https://\S+)")
_OPEN_HOST_RE = _pattern(r"open\s+(?P<host>(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?P<end>[a-z]{2,6}))"
                         r"(?P<path>/\S*)?")
_OPEN_SITE_RE = _pattern(r"open\s+(?:the\s+|my\s+)?(?P<site>\S.*)")
_FIND_RE = _pattern(r"(?:find|where\s+is|where's|where\s+are)\s+(?:my\s+|the\s+)?(?P<words>\S.*?)\??")
# P2.4: the PC's controls (desktop.pcctl), each a full match that needs no candidates.
_PC = (
    (dv.VOLUME, _pattern(r"volume\s+(?:(?P<level>\d{1,3})\s*%?|(?P<action>up|down|mute|unmute))"
                         r"|(?P<word>louder|quieter|mute|unmute)"
                         r"|turn\s+(?:it|the\s+volume)\s+(?P<turn>up|down)")),
    (dv.MEDIA, _pattern(r"(?P<action>pause|play|resume|next|skip|previous)"
                        r"(?:\s+(?:the\s+)?(?:music|song|track|video))?"
                        r"|(?P<which>next|previous)\s+(?:song|track)")),
    (dv.TIMER, _pattern(r"(?:(?:set|start)\s+a\s+)?timer\s+(?:for\s+)?(?P<minutes>\d{1,3})\s*(?:minutes?|mins?)"
                        r"(?:\s+(?P<label>\S.*?))?"
                        r"|remind\s+me\s+in\s+(?P<minutes2>\d{1,3})\s*(?:minutes?|mins?)(?:\s+(?P<label2>\S.*?))?")),
    (dv.CANCEL_TIMER, _pattern(r"(?:cancel|stop|end)\s+(?:the\s+|my\s+|all\s+(?:the\s+|my\s+)?)?timers?")),
    (dv.SCREENSHOT, _pattern(r"(?:take\s+a\s+)?(?:screen\s*shot|screen\s+grab)"
                             r"(?:\s+(?:of\s+)?(?:the\s+|this\s+|my\s+)?(?P<window>(?:active\s+)?window))?")),
    # P2.5: focus mode for a number of minutes or hours ("an hour", "half an hour").
    (dv.FOCUS_MODE, _pattern(r"(?:start\s+)?focus(?:\s+mode)?\s+for\s+(?:(?P<minutes>\d{1,3})\s*(?:minutes?|mins?)"
                             r"|(?P<hours>\d{1,2})\s*(?:hours?|hrs?)|(?P<half>half\s+an)\s+hour"
                             r"|(?P<one>an?|one)\s+hour)")),
)
_NOT_YET: tuple[tuple[str, re.Pattern[str]], ...] = ()
# p2r-3: the owner's own "undo" - the last change's card comes back (its Undo is still his click).
_UNDO_RE = _pattern(r"undo(?:\s+(?:that|it|the\s+last\s+(?:change|one)|my\s+last\s+change))?")

# ROUTE_DESKTOP's "clear desktop verbs" (ask.routes): opening ("open|launch|start <something>") unless it is about
# Jarvis's own things, and finding ("find|locate|where is|look for|show me ...") only with a word that says file,
# folder or place - "find a time for lunch" and "where is my next meeting?" stay Asks.
_OPENING_RE = _pattern(r"(?:open|launch|start)\s+(?P<what>\S.*?)\??")
_FINDING_RE = _pattern(r"(?:find|locate|look\s+for|where\s+(?:is|are|did\s+i\s+(?:put|save|leave))|where's"
                       r"|show\s+(?:me\s+)?)\s*(?P<what>\S.*?)\??")
# P2.3: organising (SPEC 4.5's verbs of the file skills: tidy / organise / sort / file / move / put, rename, zip /
# compress, copy / duplicate; P2.6: delete / remove / bin / trash / get rid of - the Recycle Bin) only with a word that
# says file, folder or place - "move my Project sync to Friday", "copy Ana's email" and "delete the meeting" stay Asks.
_ORGANISING_RE = _pattern(r"(?:tidy(?:\s+up)?|organi[sz]e|sort(?:\s+out)?|file(?:\s+away)?|move|put|rename|"
                          r"zip(?:\s+up)?|compress|copy|duplicate|delete|remove|bin|trash|get\s+rid\s+of)"
                          r"\s+(?P<what>\S.*?)[.!?]?")
# Google's own web apps by the names the owner calls them ("open my gmail inbox", "open google calendar"): they open at
# once in his own browser (the Chrome switch, round 2, 2026-12-06), even with a Jarvis word in them - "open my calendar"
# or "open my inbox" without "gmail" / "google" stays Jarvis's own. Chrome's first signed-in account (/u/0) is shown.
GOOGLE_APPS = {"gmail": "https://mail.google.com/mail/u/0/#inbox", "mail": "https://mail.google.com/mail/u/0/#inbox",
               "calendar": "https://calendar.google.com/", "drive": "https://drive.google.com/",
               "docs": "https://docs.google.com/document/", "sheets": "https://docs.google.com/spreadsheets/",
               "slides": "https://docs.google.com/presentation/", "maps": "https://www.google.com/maps",
               "meet": "https://meet.google.com/", "photos": "https://photos.google.com/"}
_OPEN_GOOGLE_RE = _pattern(r"(?:open|launch|go\s+to|pull\s+up|bring\s+up)\s+(?:up\s+)?(?:my\s+|the\s+)?"
                           r"(?:(?P<gmail>gmail)|google\s+(?P<app>mail|calendar|drive|docs|sheets|slides|maps|meet|photos))"
                           r"(?:\s+(?:inbox|calendar))?(?:\s+(?:site|website|page|tab|in\s+chrome))?")


def google_app(text: Any) -> str:
    """The https address of the Google web app ``text`` asks to open ("open my gmail inbox"), or ""."""
    match = _OPEN_GOOGLE_RE.fullmatch(" ".join(str(text or "").split()))
    if not match:
        return ""
    return GOOGLE_APPS["gmail" if match.group("gmail") else match.group("app").casefold()]


# Jarvis's own things and screens: never a desktop request.
_JARVIS_THINGS_RE = re.compile(
    r"\b(?:e-?mails?|g?mail|inbox|messages?|threads?|repl(?:y|ies)|calendar|events?|meetings?|invites?|"
    r"invitations?|appointments?|briefings?|approvals?|follow[- ]?ups?|to-?dos?|proposals?|cards?|memory|"
    r"transcripts?|agenda|schedule)\b", re.IGNORECASE)
_SCREENS_RE = re.compile(r"(?:the\s+|my\s+)?(?:home|live|settings|meetings|memory|briefing|approvals|follow[- ]?ups)"
                         r"(?:\s+(?:screen|tab|page))?", re.IGNORECASE)
_NOT_STARTED_RE = re.compile(r"(?:over|again|(?:a\s+|the\s+)?recording|my\s+day|reading)\b.*", re.IGNORECASE)
# Words that say file, folder or place (a finding request needs one), or a file's type ("essay.docx").
_DESKTOP_NOUNS_RE = re.compile(
    r"\b(?:files?|folders?|documents?|docs?|pdfs?|spreadsheets?|sheets?|workbooks?|presentations?|slides?|decks?|"
    r"essays?|reports?|notes|photos?|pictures?|images?|screenshots?|videos?|songs?|music|tracks?|downloads?|"
    r"desktop|scans?|assignments?|coursework|homework|drafts?|cv|resume|letters?|invoices?|receipts?|statements?|"
    r"worksheets?|readings?|lectures?|templates?|zips?|apps?|programs?|shortcuts?)\b|\.[a-z0-9]{2,5}\b",
    re.IGNORECASE)


def desktop_request(text: Any) -> bool:
    """Whether ``text`` is clearly a desktop request (ask.routes' ROUTE_DESKTOP): one of the local routes' Phase 2
    shapes, an opening verb about something that is not Jarvis's own (mail, calendar, briefing, a screen ...), or a
    finding or organising verb (P2.3: tidy, move, rename, zip, copy ...) with a word that says file, folder or place.
    Anything else is a normal Ask."""
    text = " ".join(str(text or "").split())
    if not text:
        return False
    if any(pattern.fullmatch(text) for _kind, pattern in _PC + _NOT_YET) or _UNDO_RE.fullmatch(text):
        return True
    if google_app(text):
        return True
    match = _OPENING_RE.fullmatch(text)
    if match:
        what = match.group("what").strip(" .!?")
        verb = text.casefold().split()
        started = "start" in verb[:3] and "open" not in verb[:3] and "launch" not in verb[:3]
        return not (_JARVIS_THINGS_RE.search(what) or _SCREENS_RE.fullmatch(what)
                    or (started and _NOT_STARTED_RE.fullmatch(what)))
    for pattern in (_FINDING_RE, _ORGANISING_RE):
        match = pattern.fullmatch(text)
        if match:
            what = match.group("what").strip(" .!?")
            if _DESKTOP_NOUNS_RE.search(what) and not _JARVIS_THINGS_RE.search(what) \
                    and not _SCREENS_RE.fullmatch(what):
                return True
    return False


@dataclass(frozen=True)
class LocalRoute:
    """A request handled on this PC: the skill it stands for (``kind``), its tier (INSTANT, ONE_CLICK for a bare web
    address; "" for a NOT_YET one), its refusal code ("" or NOT_YET), what it is about (an AppItem, a Place - None
    when the context does not list that root -, an https address, a SiteItem) and, for a find, the files found
    (``hits``) and the words looked for; ``flags``: why its tier went up (validate.FLAG_BARE_HOST). Memory only."""

    kind: str
    tier: str = ""
    code: str = ""
    target: Any = field(default=None, repr=False)
    hits: tuple[Any, ...] = field(default=(), repr=False)
    words: str = field(default="", repr=False)
    folder: str = ""                                # a known folder's key ("downloads") for open_folder
    flags: frozenset[str] = frozenset()

    def __repr__(self) -> str:
        return f"LocalRoute({self.kind}{', ' + self.code if self.code else ''})"


def pc_request(text: Any) -> pcctl.PcAsk | None:
    """The PC control ``text`` asks for (P2.4: volume, music, a timer, cancelling the timers, a screenshot; P2.5:
    focus mode), or None.
    Pure: the app asks it on the GUI thread too (a screenshot's HUD windows are handed over with the request)."""
    text = " ".join(str(text or "").split())
    for kind, pattern in _PC:
        match = pattern.fullmatch(text)
        if match is None:
            continue
        groups = {key: (value or "") for key, value in match.groupdict().items()}
        if kind == dv.VOLUME:
            if groups["level"]:
                return pcctl.PcAsk(kind, "set", level=int(groups["level"]))
            word = (groups["action"] or groups["word"] or groups["turn"]).casefold()
            action = {"louder": "up", "quieter": "down"}.get(word, word)
            return pcctl.PcAsk(kind, action, step=pcctl.VOLUME_STEP if action in ("up", "down") else None)
        if kind == dv.MEDIA:
            word = (groups["action"] or groups["which"]).casefold()
            return pcctl.PcAsk(kind, {"resume": "play", "skip": "next"}.get(word, word))
        if kind == dv.TIMER:
            minutes = int(groups["minutes"] or groups["minutes2"])
            return pcctl.PcAsk(kind, pcctl.SET, minutes=minutes,
                               label=pcctl.clean_label(groups["label"] or groups["label2"]))
        if kind == dv.CANCEL_TIMER:
            return pcctl.PcAsk(kind, pcctl.CANCEL)
        if kind == dv.FOCUS_MODE:
            minutes = (int(groups["minutes"]) if groups["minutes"] else int(groups["hours"]) * 60 if groups["hours"]
                       else 30 if groups["half"] else 60)
            return pcctl.PcAsk(kind, pcctl.SET, minutes=minutes)
        return pcctl.PcAsk(kind, pcctl.ACTIVE_WINDOW if groups["window"] else pcctl.SCREEN)
    return None


def undo_request(text: Any) -> bool:
    """``text`` is the owner's "undo" (p2r-3): "undo", "undo that", "undo it", "undo the last change" ... Pure."""
    return _UNDO_RE.fullmatch(" ".join(str(text or "").split())) is not None


def _same(a: str, b: str) -> bool:
    return " ".join(a.casefold().split()) == " ".join(b.casefold().split())


def _root_place(context: DesktopContext | None, label: str) -> Place | None:
    if context is None:
        return None
    return next((place for place in context.places if len(place.parts) == 1 and _same(place.parts[0], label)), None)


def _named_files(name: str, search: Callable[[Sequence[str]], Sequence[Any]] | None) -> tuple[Any, ...]:
    """The files the local search finds whose whole name is ``name`` (case aside): "logo.ai" in Documents."""
    words = [word for word in guard.words(name, camel=False) if word]
    if search is None or not words:
        return ()
    try:
        found = list(search(words))
    except Exception:  # noqa: BLE001 - no file found: the web page then, on the owner's click
        return ()
    return tuple(item for item in found if _same(str(getattr(item, "name", "")), name))


def route(text: Any, context: DesktopContext | None = None, *,
          search: Callable[[Sequence[str]], Sequence[Any]] | None = None) -> LocalRoute | None:
    """The local route ``text`` asks for, or None (the planner then). ``context``: the apps, places and saved sites
    the request may name; ``search(words)``: the local search (files whose names hold every word)."""
    text = " ".join(str(text or "").split())
    if not text:
        return None
    asked = pc_request(text)
    if asked is not None:
        return LocalRoute(asked.kind, dv.INSTANT, target=asked)
    for kind, pattern in _NOT_YET:
        if pattern.fullmatch(text):
            return LocalRoute(kind, code=dv.NOT_YET)
    match = _OPEN_FOLDER_RE.fullmatch(text)
    if match:
        key = KNOWN_FOLDER_WORDS[match.group("folder").casefold()]
        return LocalRoute(dv.OPEN_FOLDER, dv.INSTANT, target=_root_place(context, ROOT_LABELS[key]), folder=key)
    match = _OPEN_URL_RE.fullmatch(text)
    if match and not guard.url_problem(match.group("url")):
        return LocalRoute(dv.OPEN_URL, dv.INSTANT, target=match.group("url"))      # typed word for word
    url = google_app(text)
    if url:                                             # "open my gmail inbox": at once, in his own browser
        return LocalRoute(dv.OPEN_URL, dv.INSTANT, target=url)
    match = _OPEN_HOST_RE.fullmatch(text)
    if match and match.group("end").casefold() in WEB_ENDINGS:
        url = "https://" + match.group("host") + (match.group("path") or "")
        if not guard.url_problem(url):
            host = match.group("host")
            named = () if match.group("path") else _named_files(host, search)
            if named:                                   # a file of that very name: the file, never the web (D5)
                return LocalRoute(dv.FIND_FILES, dv.INSTANT, hits=named,
                                  words=" ".join(guard.words(host, camel=False)))
            return LocalRoute(dv.OPEN_URL, dv.ONE_CLICK, target=url, flags=frozenset({dv.FLAG_BARE_HOST}))
    if context is not None:
        match = _OPEN_APP_RE.fullmatch(text)
        if match:
            name = match.group("name")
            app = next((app for app in context.apps if _same(app.name, name)), None)
            if app is not None and not desktop_apps.never_item(app):
                return LocalRoute(dv.OPEN_APP, dv.INSTANT, target=app)
        match = _OPEN_SITE_RE.fullmatch(text)
        if match:
            site = next((site for site in context.sites if _same(site.title, match.group("site"))), None)
            if site is not None and not guard.url_problem(site.url):
                return LocalRoute(dv.OPEN_URL, dv.INSTANT, target=site)
    match = _FIND_RE.fullmatch(text)
    if match and search is not None:
        words = [word for word in guard.words(match.group("words"), camel=False) if word]
        if words:
            try:
                found = list(search(words))
            except Exception:  # noqa: BLE001 - no local answer: the planner then
                found = []
            hits = tuple(item for item in found
                         if all(word in " ".join(guard.words(getattr(item, "name", ""), camel=False)) for word in words))
            if hits:
                return LocalRoute(dv.FIND_FILES, dv.INSTANT, hits=hits, words=" ".join(words))
    return None


# --------------------------------------------------------------------------
# Jarvis's own words for a route (the HUD's caption)
# --------------------------------------------------------------------------

UNDERSTOOD = "Understood: {what}. Nothing was opened yet, {sir}."
UNDERSTOOD_PC = "Understood: {what}. Nothing was changed yet, {sir}."
NOT_YET_WORDS: dict[str, str] = {}
NOT_YET = "I can't {what} yet, {sir} - nothing was changed."
_PC_WHAT = {(dv.VOLUME, "up"): "turn the volume up", (dv.VOLUME, "down"): "turn the volume down",
            (dv.VOLUME, "mute"): "mute the sound", (dv.VOLUME, "unmute"): "turn the sound back on",
            (dv.MEDIA, "play"): "play the music", (dv.MEDIA, "pause"): "pause the music",
            (dv.MEDIA, "next"): "skip to the next track", (dv.MEDIA, "previous"): "go back a track",
            (dv.CANCEL_TIMER, pcctl.CANCEL): "cancel your timers",
            (dv.SCREENSHOT, pcctl.SCREEN): "take a screenshot",
            (dv.SCREENSHOT, pcctl.ACTIVE_WINDOW): "take a screenshot of the active window"}


def _pc_what(asked: pcctl.PcAsk) -> str:
    if asked.kind == dv.VOLUME and asked.action == "set":
        return f"set the volume to {asked.level}"
    if asked.kind in (dv.TIMER, dv.FOCUS_MODE):
        minutes = asked.minutes or 0
        what = "set a timer" if asked.kind == dv.TIMER else "start focus mode"
        return f"{what} for {minutes} minute{'' if minutes == 1 else 's'}"
    return _PC_WHAT.get((asked.kind, asked.action), "that")


def pc_what(asked: pcctl.PcAsk) -> str:
    """A PC control in Jarvis's own words, to follow "I'll" or "Jarvis wants to": "set the volume to 40". Never a
    label."""
    return _pc_what(asked)


def route_words(found: LocalRoute, address: str = "sir") -> str:
    """Jarvis's sentence for a local route: what was understood and that nothing was opened (or changed) yet, or
    that it can't be done yet. Only a known folder's own label is named; never an app's, a site's or a file's name,
    never a timer's label."""
    if found.code == dv.NOT_YET:
        return with_address(NOT_YET.format(what=NOT_YET_WORDS.get(found.kind, "do that"), sir="{sir}"), address)
    if isinstance(found.target, pcctl.PcAsk):
        return with_address(UNDERSTOOD_PC.format(what=_pc_what(found.target), sir="{sir}"), address)
    if found.kind == dv.OPEN_FOLDER:
        what = f"open your {ROOT_LABELS.get(found.folder, 'folder')} folder"
    elif found.kind == dv.OPEN_APP:
        what = "open an app"
    elif found.kind == dv.OPEN_URL:
        what = "open a web page"
    elif found.kind == dv.FIND_FILES:
        count = len(found.hits)
        what = f"look for files - {count} match{'es' if count != 1 else ''}"
    else:
        what = "that"
    return with_address(UNDERSTOOD.format(what=what, sir="{sir}"), address)
