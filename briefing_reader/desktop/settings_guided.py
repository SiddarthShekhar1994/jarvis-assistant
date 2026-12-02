"""Guided settings pages, the "not in the library" answer and the off-limits answer (plan "Jarvis changes Windows
settings", part 6; hard rules 3, 6 and 12; no Qt, no OS).

Some settings Jarvis can't change for the owner (Windows gives apps no supported way to flip them) and some it has no
recipe for yet. For those it answers with plain steps and, where a page is on the fixed list ``guard.SETTINGS_PAGES``, an
"Open that page" button. Nothing opens until the owner clicks it, and what a click opens is decided here, in code - a
page id from this module's own tables, never anything a plan, a card or the page carries.

* ``GUIDED`` recipes (kind "guided"; nothing Jarvis changes, so no journal row and no Undo): ``SOUND_OUTPUT`` (the Sound
  page), ``NIGHT_LIGHT`` (the Night light page; nothing is read back), ``DO_NOT_DISTURB`` (the Notifications page: the
  app reads the state back after the click and says it) and ``DEFAULT_APPS`` ("open PDFs in Edge": the Default apps page).
* ``LIBRARY``: a fixed table of KINDS of settings asks that no recipe covers (display, bluetooth, mouse, power ...), each
  with its steps and, for most, a page.
* ``OFF_LIMITS_ASKS``: asks that name an off-limits area (guard.OFF_LIMITS_SETTINGS: a firewall, a Wi-Fi password, a
  payment ...). They get an answer with no button but Close, nothing opened, nothing offered.

``guided_request(text)`` is the pure local route (ask.routes ROUTE_SETTING through settings_recipes.settings_request): a
case-insensitive FULL match of the whitespace-collapsed text, with an optional leading "jarvis," / "please" / "can you" /
"how do I", an optional trailing "please" and a trailing ".", "!" or "?". Anything vaguer is None and goes to a normal Ask.
It returns (route id, value): the route id is a guided recipe's id, ``NOT_IN_LIBRARY`` (value: the kind) or
``OFF_LIMITS`` (value: the area id).

``AskTally`` keeps how often each KIND was asked - the kind's name only, never the owner's words - in a small JSON file
({"v": 1, "kinds": {kind: n}}), written atomically. A kind is a ``LIBRARY`` key or "off_limits:<area>".

Logs carry kinds, counts and ids only.

Public API
==========
``GuidedWords``, ``LibraryKind``, ``GUIDED_RECIPES``, ``LIBRARY``, ``OFF_LIMITS_ASKS``, ``ROUTE_IDS``, ``guided_request``,
``guided_words(recipe_id, value)``, ``library_kind(kind)``, ``off_limits_words(area)``, ``tally_kind(route_id, value)``,
``AskTally(path)`` (``count(kind)``, ``counts()``), ``tally_path(data_dir)``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import guard

logger = logging.getLogger(__name__)

SOUND_OUTPUT, NIGHT_LIGHT, DO_NOT_DISTURB, DEFAULT_APPS = "sound_output", "night_light", "do_not_disturb", "default_apps"
NOT_IN_LIBRARY, OFF_LIMITS = "not_in_library", "off_limits"
GUIDED_IDS = (SOUND_OUTPUT, NIGHT_LIGHT, DO_NOT_DISTURB, DEFAULT_APPS)
ROUTE_IDS = GUIDED_IDS + (NOT_IN_LIBRARY, OFF_LIMITS)
OPEN_LABEL = "Open that page"
COUNTS_FILE = "settings_asks.json"
MAX_KINDS = 64                                       # a tally never holds more kinds than the tables have
MAX_COUNT = 1_000_000


# ---- the guided recipes ----------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class GuidedWords:
    """One value of a guided recipe: the card's ``title``, its ``lead`` line, the numbered ``steps`` in plain words, the
    ``page`` (an id of guard.SETTINGS_PAGES) its one button opens, and whether the app ``read_back``s the state after the
    click (Do Not Disturb)."""

    title: str
    lead: str
    steps: tuple[str, ...]
    page: str
    read_back: bool = False


def _words(title: str, lead: str, steps: tuple[str, ...], page: str, read_back: bool = False) -> GuidedWords:
    return GuidedWords(title, lead, steps, page, read_back)


_SOUND_LEAD = "Windows doesn't let apps switch the output. I'll open the Sound page; you pick."
GUIDED_RECIPES: dict[str, dict[str, GuidedWords]] = {
    SOUND_OUTPUT: {
        "headphones": _words("Headphones: you pick this one", _SOUND_LEAD,
                             ("I open Settings at Sound.", "Under Output, pick your headphones."), "sound"),
        "speakers": _words("Speakers: you pick this one", _SOUND_LEAD,
                           ("I open Settings at Sound.", "Under Output, pick your speakers."), "sound"),
        "output": _words("Sound output: you pick this one", _SOUND_LEAD,
                         ("I open Settings at Sound.", "Under Output, pick the device you want."), "sound"),
    },
    NIGHT_LIGHT: {
        "on": _words("Night light: you flip this one",
                     "Windows has no switch for apps here. I'll open the Night light page; you flip it.",
                     ("I open Settings at Night light.", "Flip Night light on."), "nightlight"),
        "off": _words("Night light: you flip this one",
                      "Windows has no switch for apps here. I'll open the Night light page; you flip it.",
                      ("I open Settings at Night light.", "Flip Night light off."), "nightlight"),
    },
    DO_NOT_DISTURB: {
        "on": _words("Do not disturb: you flip this one",
                     "The switch stays yours. I'll open the page and read it back after.",
                     ("I open Settings at Notifications.", "Flip Do not disturb on.", "I check it took."),
                     "notifications", True),
        "off": _words("Do not disturb: you flip this one",
                      "The switch stays yours. I'll open the page and read it back after.",
                      ("I open Settings at Notifications.", "Flip Do not disturb off.", "I check it took."),
                      "notifications", True),
    },
    DEFAULT_APPS: {
        "pdf_edge": _words("PDFs in Edge: you pick this one",
                           "Windows blocks apps from setting defaults. I'll open Default apps; you pick.",
                           ("I open Settings at Default apps.", "Find .pdf in the list.",
                            "Choose Microsoft Edge for .pdf."), "defaultapps"),
        "browser": _words("Default browser: you pick this one",
                          "Windows blocks apps from setting defaults. I'll open Default apps; you pick.",
                          ("I open Settings at Default apps.", "Pick the browser you want.",
                           "Choose Set default."), "defaultapps"),
        "apps": _words("Default apps: you pick these",
                       "Windows blocks apps from setting defaults. I'll open Default apps; you pick.",
                       ("I open Settings at Default apps.", "Pick the app, then the file type it should open."),
                       "defaultapps"),
    },
}
READ_BACK_DONE = "Windows doesn't let me read this one back. Tell me if it didn't take."


def guided_words(recipe_id: Any, value: Any) -> GuidedWords | None:
    """The words of guided recipe ``recipe_id`` for ``value``; None for anything that is not one of them."""
    values = GUIDED_RECIPES.get(recipe_id) if isinstance(recipe_id, str) else None
    return values.get(value) if values is not None and isinstance(value, str) else None


# ---- the "not in the library" answers --------------------------------------------------------------------------------

@dataclass(frozen=True)
class LibraryKind:
    """A KIND of settings ask no recipe covers: its card's ``title``, the plain ``steps`` and the ``page`` (an id of
    guard.SETTINGS_PAGES, "" for none: the answer is then the steps alone)."""

    title: str
    steps: tuple[str, ...]
    page: str = ""


LIBRARY: dict[str, LibraryKind] = {
    "display": LibraryKind("Display settings", (
        "Settings, System, Display.", "Pick Display resolution, Scale or Refresh rate there."), "display"),
    "bluetooth": LibraryKind("Bluetooth", (
        "Settings, Bluetooth & devices.", "Flip Bluetooth on or off, or choose Add device."), "bluetooth"),
    "mouse": LibraryKind("Mouse settings", (
        "Settings, Bluetooth & devices, Mouse.", "Change the pointer speed, the buttons or scrolling there."),
        "mousetouchpad"),
    "pointer": LibraryKind("Mouse pointer size", (
        "Settings, Accessibility, Mouse pointer and touch.", "Drag Size to the right until it suits you."),
        "mousepointer"),
    "keyboard": LibraryKind("Keyboard and typing", (
        "Settings, Time & language, Typing.", "Change autocorrect and the typing options there."), "typing"),
    "power": LibraryKind("Power and sleep", (
        "Settings, System, Power (Power & battery on a laptop).", "Under Screen and sleep, pick how long to wait."),
        "powersleep"),
    "storage": LibraryKind("Storage", (
        "Settings, System, Storage.", "See what takes the space, or turn on Storage Sense."), "storagesense"),
    "wallpaper": LibraryKind("Desktop background", (
        "Settings, Personalization, Background.", "Choose a picture, a colour or a slideshow."), "background"),
    "taskbar": LibraryKind("Taskbar", (
        "Settings, Personalization, Taskbar.", "Pick the icons, the alignment and the behaviours you want."),
        "taskbar"),
    "date_time": LibraryKind("Date and time", (
        "Settings, Time & language, Date & time.", "Turn on Set time automatically, or pick your Time zone."),
        "dateandtime"),
    "language": LibraryKind("Language and region", (
        "Settings, Time & language, Language & region.", "Add a language or change your region there."),
        "regionlanguage"),
    "printers": LibraryKind("Printers", (
        "Settings, Bluetooth & devices, Printers & scanners.", "Choose Add device, or pick your default printer."),
        "printers"),
    "app_volume": LibraryKind("Volume for one app", (
        "Settings, System, Sound, Volume mixer.", "Move the slider next to the app."), "appvolume"),
    "sound": LibraryKind("Sound settings", (
        "Settings, System, Sound.", "Change the output, the input or the volume there."), "sound"),
    "screen_saver": LibraryKind("Screen saver", (       # Windows has no page of its own for it: steps only
        "Settings, Personalization, Lock screen.", "Choose Screen saver, near the bottom.",
        "Pick one and how long to wait."), ""),
}


def library_kind(kind: Any) -> LibraryKind | None:
    return LIBRARY.get(kind) if isinstance(kind, str) else None


# ---- the off-limits answers ------------------------------------------------------------------------------------------

# Area id -> (the card's title, where the owner would find it themselves). The areas are guard.OFF_LIMITS_SETTINGS' own.
_OFF_LIMITS_WORDS: dict[str, tuple[str, str]] = {
    "security.defender": ("Windows Security", "If you need it, it lives in Windows Security."),
    "security.firewall": ("Firewall", "If you need it, it lives in Windows Security, Firewall and network protection."),
    "security.uac": ("User Account Control", "If you need it, it lives in Windows Security, App and browser control."),
    "security.smartscreen": ("SmartScreen", "If you need it, it lives in Windows Security, App and browser control."),
    "security.bitlocker": ("Drive encryption", "If you need it, it lives in Settings, Privacy & security, Device encryption."),
    "security.windows_update": ("Windows Update", "If you need it, it lives in Settings, Windows Update."),
    "security.core_isolation": ("Core isolation", "If you need it, it lives in Windows Security, Device security."),
    "security.developer_mode": ("Developer mode", "If you need it, it lives in Settings, System, For developers."),
    "security.execution_policy": ("Script settings", "That one is set from an administrator's own console."),
    "security.remote_hosting": ("Remote Desktop", "If you need it, it lives in Settings, System, Remote Desktop."),
    "security.remote_assistance": ("Remote assistance", "If you need it, it lives in Settings, System."),
    "accounts.sign_in_options": ("Sign-in options", "If you need it, it lives in Settings, Accounts, Sign-in options."),
    "accounts.passwords": ("Passwords", "If you need it, it lives in Settings, Accounts, Sign-in options."),
    "accounts.pins": ("PIN", "If you need it, it lives in Settings, Accounts, Sign-in options."),
    "accounts.windows_hello": ("Windows Hello", "If you need it, it lives in Settings, Accounts, Sign-in options."),
    "accounts.users_family": ("Users and family", "If you need it, it lives in Settings, Accounts."),
    "accounts.linked_accounts": ("Linked accounts", "If you need it, it lives in Settings, Accounts."),
    "privacy.camera": ("Camera access", "If you need it, it lives in Settings, Privacy & security, Camera."),
    "privacy.microphone": ("Microphone access", "If you need it, it lives in Settings, Privacy & security, Microphone."),
    "privacy.location": ("Location access", "If you need it, it lives in Settings, Privacy & security, Location."),
    "privacy.screen_capture": ("Screen capture access", "If you need it, it lives in Settings, Privacy & security."),
    "network.wifi_passwords": ("Wi-Fi", "Windows keeps it under Settings, Network & internet, Wi-Fi."),
    "network.vpn": ("VPN", "If you need it, it lives in Settings, Network & internet, VPN."),
    "network.proxy": ("Proxy", "If you need it, it lives in Settings, Network & internet, Proxy."),
    "network.dns": ("DNS", "If you need it, it lives in Settings, Network & internet, under your connection."),
    "network.sharing": ("Network sharing", "If you need it, it lives in Settings, Network & internet, Advanced settings."),
    "financial.payment": ("Payment details", "If you need it, it lives in your Microsoft account, in a browser."),
    "financial.store_purchases": ("Store purchases", "If you need it, it lives in your Microsoft account, in a browser."),
    "financial.wallets": ("Wallet", "If you need it, it lives in your Microsoft account, in a browser."),
    "admin.admin_only": ("Administrator settings", "Those need an administrator, so they stay out of my reach."),
}
OFF_LIMITS_LEAD = ("That one's off limits for me, and a click on a card won't change that. You'd change it yourself in "
                   "Settings.")
OFF_LIMITS_NOTE = "No page and no button for it, and asking again won't unlock it."


def off_limits_words(area: Any) -> tuple[str, str] | None:
    """(title, where the owner finds it) of off-limits area ``area``; None for anything that is not one of
    guard.OFF_LIMITS_SETTINGS' areas."""
    return _OFF_LIMITS_WORDS.get(area) if isinstance(area, str) and area in guard.OFF_LIMITS_SETTINGS else None




# ---- the owner's words (the local routes) ----------------------------------------------------------------------------

_PRE = (r"(?:jarvis[,:]?\s+)?(?:please\s+)?(?:(?:can|could|would)\s+you\s+(?:please\s+)?"
        r"|how\s+(?:do|can|would|should)\s+i\s+)?")
_POST = r"(?:\s+please)?[.!?]?"
_DET = r"(?:(?:the|my|your|a)\s+)?"
_PLACE = r"(?:\s+(?:settings?|page|options))?"
_ON_OFF = r"(?:on|off)"
_LIBRARY_VERB_LIST = (r"turn\s+" + _ON_OFF + r"|switch\s+" + _ON_OFF + r"|enable|disable|change|adjust|set|show(?:\s+me)?|open")
_LIBRARY_VERBS = "(?:" + _LIBRARY_VERB_LIST + ")"
_OFF_LIMITS_VERBS = ("(?:turn\\s+" + _ON_OFF + "|switch\\s+" + _ON_OFF + "|enable|disable|change|show(?:\\s+me)?|reveal|see|view|"
                     "find|get|check|reset|set(?:\\s+up)?|open|edit|stop|pause|update|remove|delete|add|create|clear)")
# For the apps' permissions (camera, microphone, location, screen capture) only a verb that changes them: "open the
# camera" is the Camera app, which the desktop route's own never-open list answers.
_PERMISSION_VERBS = (r"(?:turn\s+" + _ON_OFF + r"|switch\s+" + _ON_OFF + r"|enable|disable|change|reset|set|edit|stop|pause|"
                     r"remove|clear)")


def _compile(core: str) -> re.Pattern[str]:
    return re.compile(_PRE + "(?:" + core + ")" + _POST, re.IGNORECASE)


def _asks(objects: tuple[str, ...], verbs: str, *extra: str) -> tuple[re.Pattern[str], ...]:
    """The shapes of an ask about one of ``objects`` (regex pieces for the thing named): "<verb> the <thing> (settings)",
    "turn the <thing> on" and each ``extra`` core as written. Whole-text matches only."""
    thing = "(?:" + "|".join(objects) + ")"
    cores = [verbs + r"\s+" + _DET + thing + _PLACE, r"turn\s+" + _DET + thing + r"\s+" + _ON_OFF, *extra]
    return tuple(_compile(core) for core in cores)


_DND = r"do(?:\s+not|n['’]?t)\s+disturb"
_NIGHT = r"night\s*light"


def _on_off_asks(thing: str, on: str, off: str) -> tuple[tuple[re.Pattern[str], str], ...]:
    """The asks that turn ``thing`` on or off, as (pattern, "on" | "off")."""
    return tuple((_compile(core), value) for core, value in (
        (rf"(?:turn\s+on|{on}|switch\s+on)\s+(?:the\s+)?{thing}(?:\s+mode)?", "on"),
        (rf"turn\s+(?:the\s+)?{thing}(?:\s+mode)?\s+on", "on"), (rf"{thing}\s+on", "on"),
        (rf"(?:turn\s+off|{off}|switch\s+off)\s+(?:the\s+)?{thing}(?:\s+mode)?", "off"),
        (rf"turn\s+(?:the\s+)?{thing}(?:\s+mode)?\s+off", "off"), (rf"{thing}\s+off", "off")))


def _guided(recipe_id: str, value: str, *cores: str) -> list[tuple[re.Pattern[str], str, str]]:
    return [(_compile(core), recipe_id, value) for core in cores]


_GUIDED_ASKS: tuple[tuple[re.Pattern[str], str, str], ...] = tuple(
    _guided(SOUND_OUTPUT, "headphones",
            r"(?:switch|change|go|swap)\s+(?:over\s+)?to\s+(?:my\s+|the\s+)?headphones", r"use\s+(?:my\s+|the\s+)?headphones")
    + _guided(SOUND_OUTPUT, "speakers",
              r"(?:switch|change|go|swap)\s+(?:over\s+)?to\s+(?:my\s+|the\s+)?speakers", r"use\s+(?:my\s+|the\s+)?speakers")
    + _guided(SOUND_OUTPUT, "output",
              r"(?:change|switch|set|pick|choose)\s+(?:my\s+|the\s+)?(?:sound|audio)\s+(?:output|device)(?:\s+device)?",
              r"change\s+where\s+(?:the\s+)?(?:sound|audio)\s+plays")
    + [(pattern, NIGHT_LIGHT, value) for pattern, value in _on_off_asks(_NIGHT, "enable", "disable")]
    + [(pattern, DO_NOT_DISTURB, value) for pattern, value in _on_off_asks(_DND, "enable", "disable")]
    + _guided(DEFAULT_APPS, "pdf_edge",
              r"open\s+(?:my\s+)?pdfs?(?:\s+files)?\s+(?:in|with)\s+(?:microsoft\s+)?edge",
              r"(?:make|set)\s+(?:microsoft\s+)?edge\s+(?:open\s+|the\s+default\s+(?:app\s+)?for\s+)(?:my\s+)?pdfs?(?:\s+files)?")
    + _guided(DEFAULT_APPS, "browser",
              r"(?:change|switch|set|pick|choose)\s+(?:my\s+|the\s+)?default\s+browser",
              r"make\s+[a-z]{2,20}\s+my\s+default\s+browser")
    + _guided(DEFAULT_APPS, "apps",
              r"(?:change|set|open|show(?:\s+me)?)\s+(?:my\s+|the\s+)?default\s+apps(?:\s+settings)?"))

_LIBRARY_ASKS: dict[str, tuple[re.Pattern[str], ...]] = {
    "display": _asks((r"(?:screen|display|monitor)\s+(?:resolution|scaling|scale|orientation|refresh\s+rate|size|settings?)",
                      r"resolution", r"refresh\s+rate"), _LIBRARY_VERBS),
    "bluetooth": _asks((r"bluetooth(?:\s+devices?)?",), _LIBRARY_VERBS),
    "mouse": _asks((r"mouse\s+(?:speed|sensitivity|buttons?|scrolling|settings?)", r"(?:pointer|cursor)\s+speed",
                    r"touchpad"), _LIBRARY_VERBS),
    "pointer": _asks((r"(?:mouse\s+)?(?:pointer|cursor)\s+size",), _LIBRARY_VERBS,
                     r"make\s+" + _DET + r"(?:mouse\s+)?(?:pointer|cursor)\s+(?:bigger|larger|smaller)"),
    "keyboard": _asks((r"keyboard\s+(?:settings?|layout)", r"typing\s+settings?", r"autocorrect"), _LIBRARY_VERBS),
    "power": _asks((r"(?:power|sleep|battery)\s+(?:plan|mode|settings?)", r"power\s+(?:and|&)\s+sleep",
                    r"sleep\s+timeout", r"screen\s+timeout"), _LIBRARY_VERBS,
                   r"change\s+(?:when|how\s+long)\s+(?:the|my)\s+(?:pc|computer|laptop)\s+(?:goes\s+to\s+sleep|sleeps)"),
    "storage": _asks((r"storage(?:\s+sense)?", r"disk\s+space"), _LIBRARY_VERBS, r"free\s+up\s+(?:disk\s+)?space"),
    "wallpaper": _asks((r"wallpaper", r"desktop\s+(?:background|picture|image)"), _LIBRARY_VERBS),
    "taskbar": _asks((r"taskbar(?:\s+(?:size|position|icons|alignment))?",),
                     "(?:" + _LIBRARY_VERB_LIST + r"|hide|auto[- ]hide)",
                     r"move\s+(?:the|my)\s+taskbar\s+(?:to\s+(?:the\s+)?)?(?:left|right|top|bottom|centre|center)"),
    "date_time": _asks((r"date\s+and\s+time", r"time\s*zone", r"clock"), _LIBRARY_VERBS),
    "language": _asks((r"(?:(?:display|system|input|windows)\s+)?language", r"region(?:al)?"), _LIBRARY_VERBS),
    "printers": _asks((r"printers?", r"default\s+printer"), _LIBRARY_VERBS,
                      r"(?:add|set\s+up)\s+(?:a|my|the)\s+(?:new\s+)?printer"),
    "app_volume": _asks((r"(?:per[- ]?app|individual\s+app|app)\s+volumes?(?:\s+mixer)?", r"volume\s+mixer"),
                        _LIBRARY_VERBS),
    "sound": _asks((r"sound\s+settings?", r"audio\s+settings?"), _LIBRARY_VERBS),
    "screen_saver": _asks((r"screen\s*saver",), _LIBRARY_VERBS),
}

# Area id -> what an ask about it is called (regex pieces; ordered: Wi-Fi before passwords). A few areas also take
# "what's my <thing>?" (a secret asked for).
_OFF_LIMITS_THINGS: dict[str, tuple[str, ...]] = {
    "network.wifi_passwords": (r"wi[- ]?fi(?:\s+(?:password|key|network))?", r"wireless\s+(?:password|key|network)"),
    "security.defender": (r"(?:windows\s+)?defender", r"windows\s+security", r"(?:real[- ]time|virus)\s+protection",
                          r"antivirus", r"tamper\s+protection"),
    "security.firewall": (r"(?:windows\s+)?(?:defender\s+)?firewall",),
    "security.uac": (r"uac", r"user\s+account\s+control"),
    "security.smartscreen": (r"smart\s*screen",),
    "security.bitlocker": (r"bit\s*locker", r"(?:drive|device)\s+encryption"),
    "security.windows_update": (r"windows\s+updates?", r"automatic\s+updates?", r"auto[- ]?updates?"),
    "security.core_isolation": (r"core\s+isolation", r"memory\s+integrity"),
    "security.developer_mode": (r"developer\s+mode",),
    "security.execution_policy": (r"(?:power\s?shell\s+)?execution\s+policy",),
    "security.remote_hosting": (r"remote\s+desktop(?:\s+(?:access|connections))?", r"remote\s+connections"),
    "security.remote_assistance": (r"remote\s+assistance", r"quick\s+assist"),
    "accounts.sign_in_options": (r"(?:sign|log)[- ]?in\s+(?:options|settings)",),
    "accounts.passwords": (r"(?:(?:windows|computer|pc|laptop|login|log[- ]?in|microsoft|account|saved|user)\s+)*"
                           r"pass(?:words?|codes?)",),
    "accounts.pins": (r"(?:windows\s+)?pin(?:\s+code)?",),
    "accounts.windows_hello": (r"windows\s+hello", r"fingerprint(?:\s+(?:sign[- ]?in|login|reader))?",
                               r"face\s+(?:sign[- ]?in|recognition|unlock)"),
    "accounts.users_family": (r"family\s+(?:safety|settings|group)", r"parental\s+controls", r"user\s+accounts?",
                              r"other\s+users"),
    "accounts.linked_accounts": (r"microsoft\s+account", r"linked\s+accounts?", r"work\s+or\s+school\s+accounts?"),
    "privacy.camera": (r"(?:camera|webcam)(?:\s+(?:access|permissions?|privacy))?",),
    "privacy.microphone": (r"microphone(?:\s+(?:access|permissions?|privacy))?",),
    "privacy.location": (r"location(?:\s+(?:services|access|permissions?|privacy|tracking))?",),
    "privacy.screen_capture": (r"screen\s+(?:capture|recording)(?:\s+(?:access|permissions?))?",),
    "network.vpn": (r"vpn(?:\s+connection)?",),
    "network.proxy": (r"proxy(?:\s+(?:server|settings))?",),
    "network.dns": (r"dns(?:\s+(?:servers?|settings))?",),
    "network.sharing": (r"(?:file|network|printer)\s+sharing", r"network\s+discovery"),
    "financial.payment": (r"payment\s+(?:methods?|info|information|details)", r"(?:credit|debit)\s+cards?",
                          r"billing(?:\s+(?:info|details|address))?"),
    "financial.store_purchases": (r"(?:microsoft\s+)?store\s+purchases", r"in[- ]app\s+purchases"),
    "financial.wallets": (r"(?:digital\s+|microsoft\s+)?wallet", r"microsoft\s+pay"),
    "admin.admin_only": (r"group\s+policy", r"administrator\s+(?:account|rights|privileges)", r"admin\s+(?:account|rights)"),
}
_WHAT_IS = frozenset({"network.wifi_passwords", "accounts.passwords", "accounts.pins"})
OFF_LIMITS_ASKS: dict[str, tuple[re.Pattern[str], ...]] = {
    area: _asks(things, _PERMISSION_VERBS if area.startswith("privacy.") else _OFF_LIMITS_VERBS,
                *((r"what(?:['’]s|\s+is)\s+" + _DET + "(?:" + "|".join(things) + ")",) if area in _WHAT_IS else ()))
    for area, things in _OFF_LIMITS_THINGS.items()}


def guided_request(text: Any) -> tuple[str, str] | None:
    """The (route id, value) a typed or said settings ask names, or None: a guided recipe (its id and value), a KIND of
    ask no recipe covers (``NOT_IN_LIBRARY`` and the kind) or an off-limits area (``OFF_LIMITS`` and the area id). A
    case-insensitive full match of the whitespace-collapsed text (see the module doc); pure."""
    if not isinstance(text, str):
        return None
    words = " ".join(text.split())
    if not words or len(words) > 120:
        return None
    for pattern, recipe_id, value in _GUIDED_ASKS:
        if pattern.fullmatch(words):
            return recipe_id, value
    for kind, patterns in _LIBRARY_ASKS.items():
        if any(pattern.fullmatch(words) for pattern in patterns):
            return NOT_IN_LIBRARY, kind
    for area, patterns in OFF_LIMITS_ASKS.items():
        if any(pattern.fullmatch(words) for pattern in patterns):
            return OFF_LIMITS, area
    return None


# ---- the tally: which KINDS of ask had no recipe -------------------------------------------------------------------

def tally_kind(route_id: Any, value: Any) -> str:
    """The kind a "not in the library" or an off-limits ask is counted as ("pointer", "off_limits:network.vpn"); "" for
    anything else - a guided recipe has a card of its own, and what is not one of the tables' kinds is never counted."""
    if route_id == NOT_IN_LIBRARY and isinstance(value, str) and value in LIBRARY:
        return value
    if route_id == OFF_LIMITS and isinstance(value, str) and value in guard.OFF_LIMITS_SETTINGS:
        return f"{OFF_LIMITS}:{value}"
    return ""


def _kind_ok(kind: Any) -> bool:
    return isinstance(kind, str) and (kind in LIBRARY or (kind.startswith(OFF_LIMITS + ":")
                                                          and kind[len(OFF_LIMITS) + 1:] in guard.OFF_LIMITS_SETTINGS))


def tally_path(data_dir: str | Path) -> Path:
    """The app's tally file inside its data folder (the caller never passes the real one in a test)."""
    return Path(data_dir) / "desktop" / COUNTS_FILE


class AskTally:
    """How often each KIND of settings ask had no recipe, kept in the JSON file ``path`` names ({"v": 1, "kinds": {kind:
    n}}) and nothing else: never a word the owner said. A kind that is not one of the tables' is not counted."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()
        self._kinds = self._load()

    def __repr__(self) -> str:                         # the file is the owner's; never in a log
        return f"AskTally(kinds={len(self._kinds)})"

    def counts(self) -> dict[str, int]:
        """A copy of the counts, kind -> how many times."""
        with self._lock:
            return dict(self._kinds)

    def count(self, kind: Any) -> int:
        """One more ask of ``kind``; its new count (0 when ``kind`` is not one of the tables' kinds; when the file can't
        be written the count in memory still goes up). Logged as the kind and the count only."""
        if not _kind_ok(kind):
            return 0
        with self._lock:
            self._kinds[kind] = min(self._kinds.get(kind, 0) + 1, MAX_COUNT)
            number = self._kinds[kind]
            self._save()
        logger.info("settings: an ask with no recipe, kind=%s count=%d", kind, number)
        return number

    def _load(self) -> dict[str, int]:
        try:
            value = json.loads(self._path.read_text(encoding="ascii"))
        except (OSError, ValueError, UnicodeDecodeError, RecursionError):
            return {}
        kinds = value.get("kinds") if isinstance(value, dict) else None
        if not isinstance(kinds, dict):
            return {}
        return {kind: number for kind, number in list(kinds.items())[:MAX_KINDS]
                if _kind_ok(kind) and isinstance(number, int) and not isinstance(number, bool) and 0 < number <= MAX_COUNT}

    def _save(self) -> None:
        data = json.dumps({"v": 1, "kinds": dict(sorted(self._kinds.items()))}, separators=(",", ":")) + "\n"
        temporary = self._path.with_name(f"{self._path.name}.{secrets.token_hex(3)}.tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(temporary, "w", encoding="ascii", newline="\n") as handle:
                handle.write(data)
            os.replace(temporary, self._path)
        except OSError as exc:
            logger.warning("settings: the ask tally was not saved (%s)", type(exc).__name__)
            try:
                temporary.unlink()
            except OSError:
                pass


__all__ = ["AskTally", "COUNTS_FILE", "DEFAULT_APPS", "DO_NOT_DISTURB", "GUIDED_IDS", "GUIDED_RECIPES", "GuidedWords",
           "LIBRARY", "LibraryKind", "NIGHT_LIGHT", "NOT_IN_LIBRARY", "OFF_LIMITS", "OFF_LIMITS_ASKS", "OFF_LIMITS_LEAD",
           "OFF_LIMITS_NOTE", "OPEN_LABEL", "READ_BACK_DONE", "ROUTE_IDS", "SOUND_OUTPUT", "guided_request",
           "guided_words", "library_kind", "off_limits_words", "tally_kind", "tally_path"]
