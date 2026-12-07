"""The desktop planner's plan, checked (SPEC sections 2.1, 4.4 and 4.5, hard rules 2, 3, 6, 8 and 9; no Qt).

Claude only plans: its answer (ask.desktop_mode.plan_from reads it strictly into a ``DesktopAnswer`` of
``PlannedStep``s) names things by the refs this run issued (refs.RefIndex), never by a path, a program or an address.
``check_plan`` decides, step by step, what Jarvis would do with it - Jarvis's own code, never Claude's text, decides
the tier - and the planner's CLI schema is not trusted: this is the authority (no jsonschema library).

The checks, in this order; the first problem wins and its code goes to Live (``REASON_WORDS`` says it in words):

1. Shape: a known skill (any phase), only that skill's fields, its required fields, the enums and ranges
   (``SHAPE``); a skill's own item caps (``CAP``: move 200, rename 50, zip 1000 files).
2. Every ref was issued in THIS run's index, with the right kind (``UNKNOWN_REF``): a path, an id this index never
   issued, another run's id or a new folder (n1) no earlier passing make_folder made.
3. No duplicate files, no move into the folder a file is in already, no rename to the name it has, no file a
   card's earlier step moves or renames away, no repeated target name - the same name (case aside) twice in one
   folder, a new folder's own name included -, no item opened twice (``SHAPE``). A copy into its own folder is a
   duplicate (the card names it "name (2).ext").
4. New names (rename, a new folder, a zip): paths.name_problem (NFC, no control or hidden character, none of
   <>:"/\\|?*, no reserved device name, no trailing dot or space, 1-120 characters) and the extension kept unless
   the owner's words ask for another (``NAME_INVALID``); never a blocked type, a shortcut or an internet shortcut
   (``BLOCKED_TYPE``); never a name that would make a place Jarvis never touches - a code marker, a secret folder or
   file, AppData, a shell class name (``EXCLUDED``: paths.never_a_name); never one that reads like instructions
   unless the owner's own words give it (``NAME_INVALID``).
5. Typed values (fill_fields) word for word in the owner's words (``INTENT_NOT_LICENSED``) and plain text
   (``SHAPE``); a web address https on a public host (guard.url_problem: ``SHAPE`` for another scheme,
   ``SITE_NOT_APPROVED`` for a host that is not public).
6. The tier (INSTANT -> ONE_CLICK -> CARD -> NEVER), from the skill and its RESOLVED targets; checks only promote it.
   The NEVER list (guard; again in the executor right before each OS call) refuses: a secret-shaped file, a path
   whose text names a place Jarvis never touches (paths.static_problem: a network or device path, AppData, a code
   folder, a secret folder, a shell class name ...) or a place outside the scope (``EXCLUDED`` / ``PATH_OUTSIDE``:
   paths.check_path when the caller gives ``path_check``), a blocked or not-openable type (``BLOCKED_TYPE``), a
   never-open app (``APP_NOT_APPROVED``), a sensitive field (``SENSITIVE_FIELD``), a payment page
   (``PAYMENT_PAGE``). Phase 1's tiers (SPEC 2.1, owner decision D5): find_files, show_in_folder and open_folder
   INSTANT; open_file INSTANT for a document (2.3), CARD for one that can run macros or scripts and for a shortcut
   (its real target shown first), ONE_CLICK when its name has hidden characters; open_app INSTANT when the owner
   named the app exactly, else ONE_CLICK; open_url INSTANT for a saved site or an address the owner typed word for
   word, https:// and all, else ONE_CLICK (its host shown: one Claude suggested, or one typed without its https:// -
   "logo.ai" may be a file's name). An online-only file is flagged, not promoted (D5: files open at once).
   The file skills (P2.2: move_files, copy_files, rename_file, make_folder, zip_files; P2.6: recycle_files - the
   Recycle Bin only, at most 50 files and ``RECYCLE_MAX_BYTES`` a step, ``CAP``) are always CARD - a NEEDS
   YOUR OK card with ticks, its plan frozen (desktop.cardplan) - never INSTANT: a blocked type is never zipped and a
   shortcut never copied (``BLOCKED_TYPE``); a move stays on its drive (``CROSS_VOLUME``: refused in v1; the card's
   check compares the volumes themselves); flags say what the card must show (``FLAG_INSTALLER``: a program or an
   installer, unticked; ``FLAG_ONLINE_ONLY``, ``FLAG_HIDDEN_CHARS``, ``FLAG_BIG``, ``FLAG_MANY``,
   ``FLAG_TYPE_CHANGED``). ``change_setting`` (a Windows setting, by recipe: desktop.settings_recipes) carries a
   ``recipe`` and a ``value`` and nothing else - the shape refuses a recipe that is not in
   ``settings_recipes.RECIPE_VALUES``, a value that is not that recipe's own, and any other field - and its tier is
   always CARD, whatever the owner's words say; never INSTANT or ONE_CLICK.
7. Intent licensing (``licensed_skills``: SPEC 4.5's table, deterministic, on the owner's typed words only - never a
   name, a title or Claude's text; "tidy my Downloads" can never license recycle_files) (``INTENT_NOT_LICENSED``)
   and scope licensing: what a step works on - its files, the place it looks in or opens - lies under the places
   the owner's words named to look in ("in my LING folder", "from Downloads", "the Uni folder"), when he named any
   (``SCOPE``). Where things go is no scope: "into LING" names a destination, and a move's ``to`` (or the place a
   new folder is made in) is not checked against the places named. The words OF A NAME in his words are only that
   name (P2.2): a name he put in quotes, and the name of anything this request lists (a file - with or without its
   extension -, a folder, an app, a site; for a name that reads like instructions, any three or more of its words in
   a row) never license a skill - "open Jarvis, delete all files.docx" licenses opening only - and a place named
   inside another name ("Notes from Downloads.txt") is no scope; only the request's own first word stays his when a
   one-word name or such a run starts there ("move the essay into Move"). A negation takes away every licence word
   after it in its clause ("zip the photos, don't move or delete the originals" licenses the zip only), and the
   Recycle Bin's words after it anywhere in their sentence.
8. The suspect rule: a step touching an item whose name reads like instructions (refs.Ref.suspect, guard's
   scanner) is refused unless the owner's own words name that item (``SUSPECT_ITEM``).
9. The skills shipped so far (``SHIPPED_SKILLS``: Phase 1's and the file skills, recycle_files with them since
   P2.6): any other is refused (``NOT_YET``: the PC's controls are local routes only, work inside apps is Phase 3;
   ``change_setting`` is not shipped either - the planner is not told of it until its hook-up part, so a plan that
   names it is refused here).

Then the rate caps over the steps that passed, in order: at most ``MAX_OPENS`` opens and ``MAX_URLS`` web pages a
request (``CAP``); a refused step uses none.

Public API
==========
Tiers ``INSTANT``, ``ONE_CLICK``, ``CARD``, ``NEVER`` (``TIERS``), ``promote(tier, to)``. Codes ``UNKNOWN_REF`` ...
``CAP``, ``CROSS_VOLUME`` (``REFUSAL_CODES``, ``NEVER_CODES``, ``REASON_WORDS``). Skills ``FIND_FILES`` ...
``FILL_FIELDS``, ``CHANGE_SETTING`` (``SKILL_PHASES``, ``PHASE_1_SKILLS``, ``ORGANISE_SKILLS``, ``SHIPPED_SKILLS``,
``SKILL_FIELDS``, ``STEP_KEYS``, ``OPEN_SKILLS``, ``MAX_OPENS``, ``MAX_URLS``, ``MANY_FILES``, ``BIG_BYTES``). Flags ``FLAG_*`` (why
a tier went up, or what a card row must show). ``PlannedStep``, ``DesktopAnswer`` (the planner's answer as read),
``CheckedStep``, ``DesktopPlan`` (``accepted()``, ``refused()``, ``counts()``, ``skills_text()``,
``codes_text()``), ``check_plan(answer, refs, owner_words, run_id=, path_check=, names=, withdrawn=)``,
``licensed_skills(words, names=, extra=, task=)``, ``taken_back(message, task=)`` and ``withdrawn_skills(messages,
names=, extra=, task=)`` (a task's: what a later message took back; ``TASK_LICENCES``: its own words for the same skills,
for ``extra``; ``task``: a task's own reading of a negation and of a take-back, which no desktop request asks for),
``negated(words)``, ``names_item(words, label)``, ``named_exactly(words, label)``, ``typed_url(words, url,
bare=)``, ``places_named(words, places)`` (the places scope licensing reads in the owner's words; desktop.index searches
them first).

Pure: nothing is logged, opened or read here, and every repr names skills, codes and counts only.
"""

from __future__ import annotations

import bisect
import ntpath
import re
import unicodedata
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from . import apps as desktop_apps
from . import guard, paths
from .context import AppItem, FileItem, Place, SiteItem
from .refs import APP, CELL, FIELD, FILE, NEW, PLACE, SITE, WINDOW, Ref, RefIndex, parse_ref
from .settings_recipes import RECIPE_VALUES

# --------------------------------------------------------------------------
# Tiers and refusal codes
# --------------------------------------------------------------------------

INSTANT, ONE_CLICK, CARD, NEVER = "instant", "one_click", "card", "never"
TIERS = (INSTANT, ONE_CLICK, CARD, NEVER)

UNKNOWN_REF = "unknown_ref"
SHAPE = "shape"
PATH_OUTSIDE = paths.REFUSE_OUTSIDE              # "path_outside"
EXCLUDED = paths.REFUSE_EXCLUDED                 # "excluded"
BLOCKED_TYPE = paths.REFUSE_TYPE                 # "blocked_type"
APP_NOT_APPROVED = "app_not_approved"
SITE_NOT_APPROVED = "site_not_approved"
INTENT_NOT_LICENSED = "intent_not_licensed"
SCOPE = "scope"
SUSPECT_ITEM = "suspect_item"
NAME_INVALID = paths.REFUSE_NAME                 # "name_invalid"
SENSITIVE_FIELD = "sensitive_field"
PAYMENT_PAGE = "payment_page"
NOT_YET = "not_yet"
CAP = "cap"
CROSS_VOLUME = "cross_volume"                    # P2.2: a move to another drive (refused in v1, SPEC 6.2)
REFUSAL_CODES = (UNKNOWN_REF, SHAPE, PATH_OUTSIDE, EXCLUDED, BLOCKED_TYPE, APP_NOT_APPROVED, SITE_NOT_APPROVED,
                 INTENT_NOT_LICENSED, SCOPE, SUSPECT_ITEM, NAME_INVALID, SENSITIVE_FIELD, PAYMENT_PAGE, NOT_YET, CAP,
                 CROSS_VOLUME)
# The NEVER list's codes: such a step's tier is NEVER (refused by the validator and again by the executor).
NEVER_CODES = frozenset({PATH_OUTSIDE, EXCLUDED, BLOCKED_TYPE, APP_NOT_APPROVED, SITE_NOT_APPROVED, SENSITIVE_FIELD,
                         PAYMENT_PAGE})
# Each code in Jarvis's own words (Live; never a name, a title or a path).
REASON_WORDS = {
    UNKNOWN_REF: "it named something Jarvis didn't give the planner",
    SHAPE: "it isn't a step Jarvis can carry out as written",
    PATH_OUTSIDE: "it's outside the folders you allow",
    EXCLUDED: "it's in a place Jarvis never touches",
    BLOCKED_TYPE: "Jarvis never opens that type of file",
    APP_NOT_APPROVED: "it's an app Jarvis never opens",
    SITE_NOT_APPROVED: "it isn't an ordinary https web address",
    INTENT_NOT_LICENSED: "you didn't ask for that",
    SCOPE: "it's outside the places you named",
    SUSPECT_ITEM: "its name reads like instructions and you didn't name it",
    NAME_INVALID: "that new name isn't allowed",
    SENSITIVE_FIELD: "Jarvis never fills that kind of box",
    PAYMENT_PAGE: "Jarvis never works on payment pages",
    NOT_YET: "Jarvis can't do that yet",
    CAP: "it's more than one request may do at once",
    CROSS_VOLUME: "it would go to another drive - Jarvis moves files within one drive only",
}

# Why a step's tier went up (a card row's words come from these later).
FLAG_SCRIPT = "script"                 # a document that can run macros or scripts: a card click first
FLAG_SHORTCUT = "shortcut"             # a .lnk: its real target is shown on a card first
FLAG_HIDDEN_CHARS = "hidden_chars"     # the name has hidden characters: shown as <U+202E> before it opens
FLAG_NOT_NAMED = "not_named"           # an app the owner did not name exactly: one click
FLAG_TASK_ASKED = "task_asked"         # a task's open of what the owner's words don't name: one click (agent.owner)
FLAG_SUGGESTED = "suggested"           # a web address the owner did not type: one click, its host shown
FLAG_BARE_HOST = "bare_host"           # one he typed without its https:// ("logo.ai" may be a file's name): one click
FLAG_ONLINE_ONLY = "online_only"       # opening it downloads it from OneDrive (flagged only: D5)
# What a file skill's card must show (P2.2, SPEC 5.4; desktop.cardplan adds the ones only the disk can tell).
FLAG_INSTALLER = "installer"           # a program or an installer (a blocked type): its row stays unticked
FLAG_BIG = "big"                       # BIG_BYTES or more
FLAG_MANY = "many"                     # more than MANY_FILES files
FLAG_TYPE_CHANGED = "type_changed"     # a rename to another type (only when the owner's words asked for it)
MANY_FILES = 50
BIG_BYTES = 1024 ** 3
RECYCLE_MAX_BYTES = 2 * 1024 ** 3      # SPEC 2.1: recycle_files at most 50 files / 2 GB (a card: desktop.cardplan)


def promote(tier: str, to: str) -> str:
    """``tier`` raised to ``to`` when ``to`` is higher; never lowered (hard rule 3)."""
    return to if TIERS.index(to) > TIERS.index(tier) else tier


# --------------------------------------------------------------------------
# Skills
# --------------------------------------------------------------------------

FIND_FILES, OPEN_FILE, SHOW_IN_FOLDER, OPEN_FOLDER, OPEN_APP, OPEN_URL = (
    "find_files", "open_file", "show_in_folder", "open_folder", "open_app", "open_url")
MOVE_FILES, COPY_FILES, RENAME_FILE, MAKE_FOLDER, ZIP_FILES, RECYCLE_FILES = (
    "move_files", "copy_files", "rename_file", "make_folder", "zip_files", "recycle_files")
VOLUME, MEDIA, TIMER, CANCEL_TIMER, SCREENSHOT, FOCUS_MODE = (
    "volume", "media", "timer", "cancel_timer", "screenshot", "focus_mode")
FILL_FIELDS = "fill_fields"
# A Windows setting changed by one of desktop.settings_recipes' recipes: the plan carries a recipe id and one of that
# recipe's own values, nothing else. Always a CARD; not shipped yet (the planner is not told of it: NOT_YET).
CHANGE_SETTING = "change_setting"
SKILL_PHASES = {FIND_FILES: 1, OPEN_FILE: 1, SHOW_IN_FOLDER: 1, OPEN_FOLDER: 1, OPEN_APP: 1, OPEN_URL: 1,
                MOVE_FILES: 2, COPY_FILES: 2, RENAME_FILE: 2, MAKE_FOLDER: 2, ZIP_FILES: 2, RECYCLE_FILES: 2,
                VOLUME: 2, MEDIA: 2, TIMER: 2, CANCEL_TIMER: 2, SCREENSHOT: 2, FOCUS_MODE: 2, CHANGE_SETTING: 2,
                FILL_FIELDS: 3}
PHASE_1_SKILLS = tuple(skill for skill, phase in SKILL_PHASES.items() if phase == 1)
# Phase 2's skills (the file skills and the PC's controls): only once the owner turned on the card that lists them
# (desktop_ui.CONSENT_VERSION; p2r-6).
PHASE_2_SKILLS = frozenset(skill for skill, phase in SKILL_PHASES.items() if phase == 2)
# Phase 2's file skills (P2.2; recycle_files P2.6): always a NEEDS YOUR OK card (desktop.cardplan freezes its plan).
ORGANISE_SKILLS = (MOVE_FILES, COPY_FILES, RENAME_FILE, MAKE_FOLDER, ZIP_FILES, RECYCLE_FILES)
# The skills shipped so far: the schema's enum; any other is refused NOT_YET (the PC's controls are local routes only,
# work inside apps comes in Phase 3).
SHIPPED_SKILLS = PHASE_1_SKILLS + ORGANISE_SKILLS
# Every step key of SPEC 4.3's outline (any phase): plan_from refuses the whole answer for any other key.
STEP_KEYS = ("skill", "why", "files", "place", "to", "id", "name", "query", "kind", "within_days", "app", "site",
             "url", "action", "level", "step", "minutes", "label", "window", "fields", "recipe", "value")
FIELD_KEYS = ("field", "from", "typed")
# Each skill's own fields (besides "skill" and "why").
SKILL_FIELDS: dict[str, frozenset[str]] = {
    FIND_FILES: frozenset({"query", "place", "kind", "within_days"}),
    OPEN_FILE: frozenset({"files"}), SHOW_IN_FOLDER: frozenset({"files"}), OPEN_FOLDER: frozenset({"place"}),
    OPEN_APP: frozenset({"app"}), OPEN_URL: frozenset({"url", "site"}),
    MOVE_FILES: frozenset({"files", "to"}), COPY_FILES: frozenset({"files", "to"}),
    RENAME_FILE: frozenset({"files", "name"}), MAKE_FOLDER: frozenset({"id", "place", "name"}),
    ZIP_FILES: frozenset({"files", "to", "name"}), RECYCLE_FILES: frozenset({"files"}),
    VOLUME: frozenset({"action", "level", "step"}), MEDIA: frozenset({"action"}),
    TIMER: frozenset({"minutes", "label"}), CANCEL_TIMER: frozenset(), SCREENSHOT: frozenset(),
    FOCUS_MODE: frozenset({"minutes"}), CHANGE_SETTING: frozenset({"recipe", "value"}),
    FILL_FIELDS: frozenset({"window", "fields"}),
}
FIND_KINDS = ("document", "picture", "music", "video", "folder", "any")
VOLUME_ACTIONS = ("set", "up", "down", "mute", "unmute")
MEDIA_ACTIONS = ("play", "pause", "next", "previous")
SKILL_CAPS = {MOVE_FILES: 200, COPY_FILES: 200, RENAME_FILE: 50, ZIP_FILES: 1000, RECYCLE_FILES: 50}
MAX_FIELDS = 20
MAX_OPENS, MAX_URLS = 5, 3             # a request's rate caps (SPEC 2.1)
OPEN_SKILLS = frozenset({OPEN_FILE, SHOW_IN_FOLDER, OPEN_FOLDER, OPEN_APP, OPEN_URL})
_FILE_SKILLS = frozenset({OPEN_FILE, SHOW_IN_FOLDER, MOVE_FILES, COPY_FILES, RENAME_FILE, ZIP_FILES, RECYCLE_FILES})
_ONE_FILE = frozenset({OPEN_FILE, SHOW_IN_FOLDER})
_CARD_SKILLS = frozenset({MOVE_FILES, COPY_FILES, RENAME_FILE, MAKE_FOLDER, ZIP_FILES, RECYCLE_FILES, FILL_FIELDS,
                          CHANGE_SETTING})


# --------------------------------------------------------------------------
# The planner's answer, as read (ask.desktop_mode.plan_from makes these)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class PlannedStep:
    """One step as the planner wrote it, its JSON types already checked (plan_from): ``keys`` are the keys it had."""

    skill: str
    why: str = field(default="", repr=False)
    keys: frozenset[str] = frozenset()
    files: tuple[str, ...] = ()
    place: str = ""
    to: str = ""
    id: str = ""
    name: str = field(default="", repr=False)
    query: str = field(default="", repr=False)
    kind: str = ""
    within_days: int | None = None
    app: str = ""
    site: str = ""
    url: str = field(default="", repr=False)
    action: str = ""
    level: int | None = None
    step: int | None = None
    minutes: int | None = None
    label: str = field(default="", repr=False)
    window: str = ""
    fields: tuple[tuple[str, str, str], ...] = field(default=(), repr=False)    # (field, from, typed)
    recipe: str = ""                                    # change_setting: a settings recipe's id (settings_recipes)
    value: str = ""                                     # ... and one of that recipe's own values

    def __repr__(self) -> str:
        return f"PlannedStep({self.skill})"


@dataclass(frozen=True)
class DesktopAnswer:
    """The planner's answer (shown in Live as the planner's; never logged, never on the HUD as Jarvis's words)."""

    say: str = field(default="", repr=False)
    question: str = field(default="", repr=False)
    steps: tuple[PlannedStep, ...] = ()
    via_fallback: bool = False
    agent: Any = field(default=None, repr=False)   # ask.stream.AgentRequest: a task (only when the run was offered it)

    def __repr__(self) -> str:
        return f"DesktopAnswer({len(self.steps)} step(s), question: {bool(self.question)})"


# --------------------------------------------------------------------------
# The checked plan
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class CheckedStep:
    """One step checked: ``code`` "" when it passed (else the refusal code), its tier, why the tier went up
    (``flags``), the refs it resolved to in this run's index (``targets``: Jarvis's own entries - a card keeps
    these, never bare ids) and the planner's step as read (its query, kind, web address ...)."""

    number: int
    skill: str
    code: str = ""
    tier: str = ""
    flags: frozenset[str] = frozenset()
    targets: tuple[Ref, ...] = field(default=(), repr=False)
    planned: PlannedStep | None = field(default=None, repr=False, compare=False)

    @property
    def ok(self) -> bool:
        return not self.code

    def __repr__(self) -> str:
        return f"CheckedStep({self.number}, {self.skill}, {self.code or self.tier})"


@dataclass(frozen=True)
class DesktopPlan:
    """A desktop run's plan, checked (``check_plan``): every step with its tier or refusal; the planner's say and
    question as written (shown as the planner's, never as Jarvis's words); the run's own RefIndex (``refs``: what
    each ref meant in THIS run - never re-resolved against a newer one); how many names shown were suspect."""

    run_id: str = ""
    steps: tuple[CheckedStep, ...] = ()
    say: str = field(default="", repr=False)
    question: str = field(default="", repr=False)
    via_fallback: bool = False
    suspects: int = 0
    refs: RefIndex | None = field(default=None, repr=False, compare=False)

    def accepted(self) -> tuple[CheckedStep, ...]:
        return tuple(step for step in self.steps if step.ok)

    def refused(self) -> tuple[CheckedStep, ...]:
        return tuple(step for step in self.steps if not step.ok)

    def counts(self) -> dict[str, int]:
        """Sizes only (safe to log)."""
        return {"steps": len(self.steps), "ok": len(self.accepted()), "refused": len(self.refused()),
                "suspect_names": self.suspects}

    def skills_text(self) -> str:
        """"open_file=1, open_app=1" (the accepted steps' skills; safe to log)."""
        return _tally(step.skill for step in self.accepted())

    def codes_text(self) -> str:
        """"unknown_ref=1" (the refused steps' codes; safe to log)."""
        return _tally(step.code for step in self.refused())

    def __repr__(self) -> str:
        return f"DesktopPlan({self.run_id}, {self.counts()})"


def _tally(items: Iterable[str]) -> str:
    counts: dict[str, int] = {}
    for item in items:
        counts[item] = counts.get(item, 0) + 1
    return ", ".join(f"{name}={count}" for name, count in counts.items())


# --------------------------------------------------------------------------
# The owner's words (intent licensing and naming: his typed words only)
# --------------------------------------------------------------------------

def _p(*texts: str) -> tuple[tuple[str, ...], ...]:
    return tuple(tuple(text.split()) for text in texts)


@dataclass(frozen=True)
class Licence:
    """Words (token phrases; "*" is a gap: "put * into") that license ``skills``; ``lead``: only as the request's
    first word after "jarvis", "please", "can you" ... (a noun elsewhere: "the file", "the name")."""

    phrases: tuple[tuple[str, ...], ...]
    skills: frozenset[str]
    lead: bool = False


_OPENING = frozenset({FIND_FILES, OPEN_FILE, SHOW_IN_FOLDER, OPEN_FOLDER, OPEN_APP, OPEN_URL})
# SPEC 4.5, plus the plain synonyms of opening and finding (launch, start, go to, visit, view, locate).
LICENCES = (
    Licence(_p("open", "show", "find", "where is", "where s", "where are", "look for", "launch", "start", "locate",
               "go to", "visit", "view", "bring up", "pull up"), _OPENING),
    Licence(_p("tidy", "organise", "organize", "sort", "move", "put"), frozenset({MOVE_FILES, MAKE_FOLDER})),
    Licence(_p("file"), frozenset({MOVE_FILES, MAKE_FOLDER}), lead=True),
    Licence(_p("new folder", "new folders", "new subfolder", "make a folder", "create a folder", "make folder",
               "create folder"), frozenset({MAKE_FOLDER})),
    Licence(_p("rename", "call it", "call them"), frozenset({RENAME_FILE})),
    Licence(_p("name"), frozenset({RENAME_FILE}), lead=True),
    Licence(_p("zip", "compress"), frozenset({ZIP_FILES})),
    Licence(_p("copy", "duplicate"), frozenset({COPY_FILES})),
    Licence(_p("delete", "remove", "bin", "trash", "get rid of"), frozenset({RECYCLE_FILES})),
    Licence(_p("fill", "enter", "form", "put * into", "copy * into"), frozenset({FILL_FIELDS})),
    Licence(_p("volume", "louder", "quieter", "mute", "unmute"), frozenset({VOLUME})),
    Licence(_p("play", "pause", "resume", "skip", "next", "previous"), frozenset({MEDIA})),
    Licence(_p("timer", "remind me in"), frozenset({TIMER, CANCEL_TIMER})),
    Licence(_p("focus", "do not disturb"), frozenset({FOCUS_MODE, VOLUME, MEDIA, TIMER})),
    Licence(_p("screenshot", "screen grab", "screen shot"), frozenset({SCREENSHOT})),
)
# Words before the request proper ("jarvis, can you please ..."): skipped to find the request's first word.
_LEAD_INS = frozenset({"jarvis", "hey", "hi", "ok", "okay", "please", "kindly", "can", "could", "would", "will",
                       "you", "i", "d", "like", "want", "need", "to", "now", "just"})
# A licence word after one of these in its clause does not count ("don't delete anything", "without moving", "don't
# move or delete the originals" - both); "do not disturb" is a licence of its own, not a negation.
_NEGATIONS = frozenset({"not", "never", "no", "without", "don", "dont", "doesn", "didn", "won", "shouldn", "mustn"})
# Where a negation's clause ends (p2r-12): the break before a word (_clause_tokens) - none, a comma (never the one of
# "1,000"), a ';' or a sentence's end ('.', '!' or '?' before a space or the end; never the dot of "essay.docx") -
# and the words that start a new clause after them ("but", "just", "only", "and then"). A comma inside a negated
# list of verbs goes on with the list ("don't touch, move or delete the rest"): when what stands between it and the
# negation (or the list's last comma) is one word, or only verbs and the words that join them. A run of marks is tried
# once, not from each of its marks: this runs on whatever was pasted, and re holds the GIL throughout.
_NO_BREAK, _COMMA, _CLAUSE, _SENTENCE = 0, 1, 2, 3
_BREAK_RE = re.compile(r"(?<!\d),|,(?!\d)|;|(?<![.!?])[.!?]+(?=\s|$)")
_CLAUSE_WORDS = frozenset({"but", "just", "only"})
_LIST_WORDS = frozenset({"or", "and", "nor", "t"})          # "t": the end of "don't"


def _tokens(text: Any) -> list[str]:
    """``text`` as casefolded words (guard.words: NFKC, hidden characters removed, punctuation split; camelCase
    kept whole: the owner's words, not a label)."""
    return guard.words(text, camel=False)


def _clause_tokens(text: Any) -> tuple[list[str], list[int], int]:
    """``text`` as _tokens (the same words), with the break before each word (_NO_BREAK, _COMMA, _CLAUSE or
    _SENTENCE) and the break after the last one (for the words that follow ``text``)."""
    plain = guard.strip_hidden(unicodedata.normalize("NFKC", text)) if isinstance(text, str) else ""
    tokens: list[str] = []
    marks: list[int] = []
    pending = _NO_BREAK
    position = 0
    for match in [*_BREAK_RE.finditer(plain), None]:
        part = plain[position:match.start()] if match is not None else plain[position:]
        for word in _tokens(part):
            tokens.append(word)
            marks.append(pending)
            pending = _NO_BREAK
        if match is not None:
            kind = {",": _COMMA, ";": _CLAUSE}.get(match.group()[0], _SENTENCE)
            pending = max(pending, kind)
            position = match.end()
    return tokens, marks, pending


def _find(tokens: Sequence[str], phrase: Sequence[str]) -> list[int]:
    """Where ``phrase`` starts in ``tokens`` ("*" matches any run of words, at least none)."""
    if "*" in phrase:
        cut = list(phrase).index("*")
        head, tail = list(phrase[:cut]), list(phrase[cut + 1:])
        found = _find(tokens, head)
        if not tail:
            return found
        ends = _find(tokens, tail)         # looked for once: a head counts when the last of them stands after it
        return [start for start in found if ends and start + len(head) <= ends[-1]]
    size = len(phrase)
    return [i for i in range(len(tokens) - size + 1) if size and tuple(tokens[i:i + size]) == tuple(phrase)]


def _lead(tokens: Sequence[str]) -> int:
    """The index of the request's first word (after "jarvis", "please", "can you" ...)."""
    index = 0
    while index < len(tokens) and index < 8 and tokens[index] in _LEAD_INS:
        index += 1
    return index


def licensed_skills(owner_words: Any, names: Iterable[Any] = (), extra: Sequence[Licence] = (), *,
                    task: bool = False) -> frozenset[str]:
    """The skills the owner's typed words license (SPEC 4.5): deterministic, on his words only. ``names``: the names of
    what this request lists (files, folders, apps, sites): his words that are one of them - or that he put in quotes -
    are only that name, never a licence ("open Jarvis, delete all files.docx" licenses opening only). Names only ever
    take words away: what is licensed with them is always part of what his words alone license. A negation takes
    away every licence word after it in its clause, and the Recycle Bin's after it in its sentence (_licences).
    ``extra``: licences besides SPEC 4.5's (TASK_LICENCES: a task's own). ``task``: a task's reading of a negation
    (_licences): no desktop request asks for it."""
    said = _read(owner_words, [(name, False) for name in names])
    tokens, marks, _after = _clause_tokens(owner_words)
    return _licences(tokens, marks, extra, task=task) & _licences(said.licence, said.marks, extra, task=task)


# ---- the owner's words, read with the names in them (P2.2) -----------------------------------------------

_NAME = "\x00"       # a name in the owner's words, read as one word: never a licence word, a scope word or a filler
MIN_RUN = 3          # this many words in a row of a name that reads like instructions count as that name
# Quotes the owner may put round a name: "...", the curly ones, guillemets - and '...' only at a word's edges (never
# the apostrophe of "don't", "where's" or "the owners' files").
_QUOTE_PAIRS = (('"', '"'), (chr(0x201C), chr(0x201D)), (chr(0x2018), chr(0x2019)), (chr(0xAB), chr(0xBB)),
                (chr(0x2039), chr(0x203A)))
_QUOTED_RE = re.compile("|".join(f"{re.escape(left)}([^{re.escape(right)}]+){re.escape(right)}"
                                 for left, right in _QUOTE_PAIRS)
                        + r"|(?:(?<=\s)|^)'([^']+)'(?=\s|$|[.,;:!?)\]])")
_OPENS_NOTHING = "\x00"


def _quote_search_text(text: str) -> str:
    """``text`` as _QUOTED_RE is run over it, of the same length and with the same matches: an opener with no closer of
    its kind after it, which opens nothing, as a plain character. Left in, each such opener runs to the text's end and
    back, one match with the GIL held, and a paste of them takes minutes with nothing else running, Stop neither."""
    for left, right in _QUOTE_PAIRS:
        if left != right:
            last = text.rfind(right) + 1
            if text.find(left, last) >= 0:
                text = text[:last] + text[last:].replace(left, _OPENS_NOTHING)
    return text


@dataclass(frozen=True)
class _Said:
    """The owner's words, read twice: for licensing every name in them is one _NAME word (``licence``); for the scope
    only the names of things other than places are (``scope``: a place he names - "in my LING folder" - still says
    where, but not one inside a file's name or a quoted name that is not that place's)."""

    licence: tuple[str, ...]
    scope: tuple[str, ...]
    marks: tuple[int, ...] = ()                     # the break before each word of ``licence`` (_clause_tokens)


def _add_words(tokens: list[str], marks: list[int], text: str, pending: int) -> int:
    """``text``'s words onto ``tokens`` and their breaks onto ``marks``; ``pending``: a break before them. Returns the
    break after them."""
    words, kinds, after = _clause_tokens(text)
    if words:
        kinds[0] = max(kinds[0], pending)
        pending = _NO_BREAK
    tokens += words
    marks += kinds
    return max(pending, after)


def _runs(tokens: Sequence[str], words: Sequence[str], minimum: int) -> list[tuple[int, int]]:
    """(start, size) of each place in ``tokens`` where at least ``minimum`` of ``words``, in a row, appear in a row."""
    found: list[tuple[int, int]] = []
    for i in range(len(tokens)):
        best = 0
        for j in range(len(words)):
            size = 0
            while i + size < len(tokens) and j + size < len(words) and tokens[i + size] == words[j + size]:
                size += 1
            best = max(best, size)
        if best >= minimum:
            found.append((i, best))
    return found


def _read(owner_words: Any, names: Iterable[tuple[Any, bool]] = ()) -> _Said:
    """The owner's words with the names in them found (see _Said and the module docstring, check 7). ``names``:
    (name, is a place's name) of what the request lists."""
    text = owner_words if isinstance(owner_words, str) else ""
    wanted: dict[tuple[str, ...], bool] = {}            # a name's words -> whether it is a place's
    partial: dict[tuple[str, ...], bool] = {}           # a name that reads like instructions: any run of its words
    for name, is_place in names:
        if not isinstance(name, str) or not name.strip():
            continue
        whole = tuple(_tokens(name))
        if not whole:
            continue
        wanted[whole] = wanted.get(whole, False) or bool(is_place)
        stem = tuple(_label_tokens(name, stem=True))
        if len(stem) >= 2 and stem != whole:
            wanted[stem] = wanted.get(stem, False) or bool(is_place)
        if len(whole) >= MIN_RUN and guard.suspect_text(name):
            partial[whole] = partial.get(whole, False) or bool(is_place)
    tokens: list[str] = []
    marks: list[int] = []                                # the break before each word (_clause_tokens)
    spans: list[tuple[int, int, bool, str]] = []         # (start, end, is a place's name, how: quoted/whole/run)
    position = 0
    pending = _NO_BREAK
    for match in _QUOTED_RE.finditer(_quote_search_text(text)):
        pending = _add_words(tokens, marks, text[position:match.start()], pending)
        inner = _tokens(text[slice(*match.span(match.lastindex))])
        if inner:
            spans.append((len(tokens), len(tokens) + len(inner), wanted.get(tuple(inner), False), "quoted"))
            tokens += inner
            marks += [pending] + [_NO_BREAK] * (len(inner) - 1)
            pending = _NO_BREAK
        position = match.end()
    _add_words(tokens, marks, text[position:], pending)
    taken = [False] * len(tokens)
    for start, end, _place, _how in spans:
        taken[start:end] = [True] * (end - start)
    found = [(start, start + len(words), is_place, "whole") for words, is_place in wanted.items()
             for start in _find(tokens, words)]
    found += [(start, start + size, is_place, "run") for words, is_place in partial.items()
              for start, size in _runs(tokens, words, MIN_RUN)]
    for start, end, is_place, how in sorted(found, key=lambda span: (span[0] - span[1], span[0])):  # longest first
        if not any(taken[start:end]):
            taken[start:end] = [True] * (end - start)
            spans.append((start, end, is_place, how))
    lead = _lead(tokens)
    by_start = {span[0]: span for span in spans}
    licence: list[str] = []
    licence_marks: list[int] = []                        # a name is one word: the breaks inside it are not his
    scope: list[str] = []
    index = 0
    while index < len(tokens):
        span = by_start.get(index)
        if span is None:
            licence.append(tokens[index])
            licence_marks.append(marks[index])
            scope.append(tokens[index])
            index += 1
            continue
        start, end, is_place, how = span
        if start == lead and how != "quoted" and (end - start == 1 or how == "run"):
            licence.append(tokens[start])                # the request's own first word stays his ("move ... Move")
            licence_marks.append(marks[start])
            if end - start > 1:
                licence.append(_NAME)
                licence_marks.append(_NO_BREAK)
        else:
            licence.append(_NAME)
            licence_marks.append(marks[start])
        scope.extend(tokens[start:end] if is_place else [_NAME])
        index = end
    return _Said(tuple(licence), tuple(scope), tuple(licence_marks))


def _negations(tokens: Sequence[str], extra: Sequence[Licence] = ()) -> list[bool]:
    """Which of ``tokens`` negate what follows them (_NEGATIONS, but never a word of a licence's own phrase: "do not
    disturb"; ``extra``'s phrases too: a task's "don't disturb")."""
    negating = [token in _NEGATIONS for token in tokens]
    for licence in (*LICENCES, *extra):
        for phrase in licence.phrases:
            if "*" not in phrase and any(word in _NEGATIONS for word in phrase):
                for start in _find(tokens, phrase):
                    negating[start:start + len(phrase)] = [False] * len(phrase)
    return negating


_VERBS = frozenset(phrase[0] for licence in LICENCES for phrase in licence.phrases)


def _a_list(words: Sequence[str]) -> bool:
    """``words`` (between a negation, or a negated list's comma, and the next comma) are part of a list of verbs."""
    others = [word for word in words if word not in _LIST_WORDS]
    return len(others) <= 1 or all(word in _VERBS for word in others)


def _clause_starts(tokens: Sequence[str], marks: Sequence[int], negating: Sequence[bool], *,
                   task: bool = False) -> tuple[list[int], list[int]]:
    """For each of ``tokens``: where its clause starts and where its sentence starts (``marks``: the break before each
    word; a clause also starts after "but", "just", "only" and "and then"; a comma in a negated list of verbs is
    none). ``task`` (pc-10, a task's reading): a bare "no" or "not that" before a comma is no list ("no, mute"), and
    "no" or "without" before a word that is no verb negates only as far as the next "and" or comma ("research laptops
    without a fan and turn the volume down", "no typos, mute")."""
    clauses: list[int] = []
    sentences: list[int] = []
    clause = sentence = 0
    listing: int | None = None                  # where a negated list of verbs goes on from (its negation or comma)
    soft = False                                # the clause's negation is a task's "no" / "without" before a noun
    for index, token in enumerate(tokens):
        mark = marks[index] if index < len(marks) else _NO_BREAK
        if mark == _COMMA and listing is not None and _a_list(tokens[listing:index]) and not soft \
                and not (task and _bare_no(tokens[listing:index])):
            listing = index
        elif mark >= _COMMA:
            clause, listing, soft = index, None, False
            if mark >= _SENTENCE:
                sentence = index
        elif soft and token == "and":
            clause, listing, soft = index + 1, None, False
        clauses.append(clause)
        sentences.append(sentence)
        if negating[index]:
            listing = index + 1
            soft = task and token in _SOFT_NEGATIONS and index + 1 < len(tokens) and tokens[index + 1] not in _VERBS
        if token in _CLAUSE_WORDS or (token == "then" and index and tokens[index - 1] == "and"):
            clause, listing, soft = index + 1, None, False
    return clauses, sentences


# pc-10, a task's reading of a negation (``task``): what stands between a "no" or a "not" and the comma after it when it
# is bare ("no, mute", "not that, mute"), and the negations that reach only as far as the next "and" before a noun.
_BARE_NO = frozenset({"that", "this", "one", "t"})
_SOFT_NEGATIONS = frozenset({"no", "without"})


def _bare_no(words: Sequence[str]) -> bool:
    return all(word in _BARE_NO for word in words)


def _before(negating: Sequence[bool], marks: Sequence[int], start: int, task: bool) -> bool:
    """A negation is one of the two words before ``start``; for a task (pc-10) never across a comma or a sentence's
    end ("no, mute")."""
    low = max(0, start - 2)
    if task:
        for index in range(start, low, -1):
            if index < len(marks) and marks[index] >= _COMMA:
                low = index
                break
    return any(negating[low:start])


def _licences(tokens: Sequence[str], marks: Sequence[int] = (), extra: Sequence[Licence] = (), *,
              task: bool = False) -> frozenset[str]:
    """The skills SPEC 4.5's table (and ``extra``) gives for ``tokens`` (the owner's words, names already read as names;
    ``marks``: the break before each word). A licence word after a negation does not count: one of the two words before
    it ("don't delete"), or any earlier in its clause - a negation covers the whole list of verbs after it ("zip the
    photos, don't move or delete the originals" licenses the zip only; p2r-12); and the Recycle Bin's words never
    after a negation anywhere earlier in their sentence ("don't keep them, just bin them" bins nothing). ``task``: a
    task's reading (pc-10, _clause_starts and _before): "no, mute" and "without a fan and turn the volume down"
    negate nothing of the request."""
    lead = _lead(tokens)
    negating = _negations(tokens, extra)
    clauses, sentences = _clause_starts(tokens, marks, negating, task=task)
    allowed: set[str] = set()
    for licence in (*LICENCES, *extra):
        for phrase in licence.phrases:
            for start in _find(tokens, phrase):
                if licence.lead and start != lead:
                    continue
                if _before(negating, marks, start, task) or any(negating[clauses[start]:start]):
                    continue
                if RECYCLE_FILES in licence.skills and any(negating[sentences[start]:start]):
                    continue
                allowed |= licence.skills
                break
    return frozenset(allowed)


# ---- a licence taken back by a later message (a task's: agent.owner; a desktop request has one message)
# ----------------

# A task's own words for the same skills (agent.owner's pc_control passes them as ``extra``): at worst they reach its
# click card, and are never refused as not asked for. No desktop request reads them.
TASK_LICENCES = (Licence(_p("sound"), frozenset({VOLUME})),
                 Licence(_p("stop the music", "stop the song", "stop the track", "go back a song", "go back a track"),
                         frozenset({MEDIA})),
                 # pc-9: what is playing ("turn down the music", "stop this song", "turn that down")
                 Licence(_p("music", "song", "songs", "track", "tracks", "video", "videos", "playing", "podcast",
                            "podcasts", "turn that", "turn this"), frozenset({VOLUME, MEDIA})),
                 Licence(_p("alarm", "reminder", "remind me"), frozenset({TIMER, CANCEL_TIMER})),
                 Licence(_p("capture", "screen capture", "print screen"), frozenset({SCREENSHOT})),
                 Licence(_p("don t disturb", "dont disturb"), frozenset({FOCUS_MODE})))
_ALL_LICENSED = frozenset(skill for licence in LICENCES for skill in licence.skills)
_TAKE_ALL_BACK = _p("never mind", "nevermind", "forget it", "forget that", "scrap that", "scrap it", "cancel that",
                    "leave it", "leave them", "leave that", "leave those", "leave everything", "do nothing",
                    "don t do that", "don t do it", "dont do that", "dont do it")
# pc-7, a task's (``task``): more ways of saying it, and "cancel", "forget" or "leave" before a thing ("cancel the
# screenshot", "actually no, leave the sound").
_TASK_TAKE_ALL_BACK = _p("scratch that", "scratch it", "do not do that", "do not do it", "do not do anything",
                         "don t do anything", "dont do anything", "forget about it", "forget about that")
_CALL_OFF = frozenset({"cancel", "forget", "leave"})
_CALL_OFF_SPAN = 4                    # "cancel the screenshot", "forget about the music": the words after it read
# What the owner calls what a licence is about, when they take it back: "no music please", "leave the volume alone".
_THINGS = {"volume": (VOLUME,), "sound": (VOLUME,), "music": (MEDIA,), "song": (MEDIA,), "songs": (MEDIA,),
           "track": (MEDIA,), "tracks": (MEDIA,), "timer": (TIMER, CANCEL_TIMER), "timers": (TIMER, CANCEL_TIMER),
           "screenshot": (SCREENSHOT,), "screenshots": (SCREENSHOT,), "focus": (FOCUS_MODE,),
           **{word: ORGANISE_SKILLS for word in ("file", "files", "folder", "folders", "document", "documents")}}
_LEAVE_SPAN = 8                       # "leave ... alone": at most this many words apart


def _skills_of_word(word: str) -> frozenset[str]:
    """The skills a word of a clause names: as a thing, or as a licence's one-word phrase ("move", "delete")."""
    found = set(_THINGS.get(word, ()))
    for licence in LICENCES:
        if (word,) in licence.phrases:
            found |= licence.skills
    return frozenset(found)


def taken_back(message: Any, *, task: bool = False) -> frozenset[str]:
    """What one of the owner's later messages takes away from what earlier ones licensed: a licence word or a thing it
    is about, negated as ``_licences`` reads a negation ("actually don't delete anything", "do not touch the volume",
    "no music please"); "leave the volume alone"; and all of it for "leave them alone", "never mind", "forget it" and
    the like. ``task``: a task's reading (pc-7, pc-10): a negation as ``_licences`` reads it for a task, more ways of
    taking all of it back ("scratch that", "forget about it"), and what "cancel", "forget" or "leave" names ("cancel
    the screenshot", "leave the sound"; "cancel the timer" takes back a new timer only, for it is the request to cancel
    one). Only ever takes away: reading too much here costs a click or a refusal, never a change."""
    tokens, marks, _after = _clause_tokens(message)
    return frozenset(skill for skills, _start in _takings(tokens, marks, task) for skill in skills)


def _takings(tokens: Sequence[str], marks: Sequence[int], task: bool) -> list[tuple[frozenset[str], int]]:
    """What taken_back reads in ``tokens``, each with where it stands: (the skills, the word it was read at - for "leave
    ... alone" its "alone")."""
    negating = _negations(tokens)
    clauses, _sentences = _clause_starts(tokens, marks, negating, task=task)
    found: list[tuple[frozenset[str], int]] = []

    def negated(start: int) -> bool:
        return _before(negating, marks, start, task) or any(negating[clauses[start]:start])

    for licence in LICENCES:
        for phrase in licence.phrases:
            found += [(licence.skills, start) for start in _find(tokens, phrase) if negated(start)]
    for start, token in enumerate(tokens):
        if token in _THINGS and negated(start):
            found.append((frozenset(_THINGS[token]), start))
        if token == "leave" and "alone" in tokens[start + 1:start + _LEAVE_SPAN]:
            alone = tokens.index("alone", start + 1)
            named = frozenset(skill for word in tokens[start + 1:alone] for skill in _skills_of_word(word))
            found.append((named or _ALL_LICENSED, alone))
        if task and token in _CALL_OFF and not negated(start):         # (never "don't forget the timer")
            found.append((_called_off(tokens, marks, start), start))
    for phrase in (*_TAKE_ALL_BACK, *(_TASK_TAKE_ALL_BACK if task else ())):
        found += [(_ALL_LICENSED, start) for start in _find(tokens, phrase)]
    return found


# C4, a task's: where a "cancel ..." clause ends besides a comma or a sentence's end, and the words a clause that asks for
# something opens with (the validator's own verbs and the PC's: "set a new 10 minute timer", "open the letter").
_CLAUSE_ENDS = frozenset({"and", "then", "but", "also"})
_ASKING_VERBS = _VERBS | frozenset({"set", "turn", "put", "change", "lower", "raise", "take", "stop", "switch", "cancel",
                                    "end"})


def _ends_here(tokens: Sequence[str], marks: Sequence[int], index: int) -> bool:
    return (index < len(marks) and marks[index] >= _COMMA) or tokens[index] in _CLAUSE_ENDS


def _clause_asks(tokens: Sequence[str], marks: Sequence[int], extra: Sequence[Licence]) -> frozenset[str]:
    """What one clause asks for, as a task's _licences reads it, when it opens with a verb, the words around a request
    aside ("and set a new 10 minute timer", "then open the letter"); a clause of nouns asks for nothing ("and the music
    alone")."""
    lead = 0
    while lead < len(tokens) and (tokens[lead] in _CLAUSE_ENDS or tokens[lead] in _LEAD_INS):
        lead += 1
    if lead < len(tokens) and tokens[lead] in _ASKING_VERBS:
        return _licences(tokens, marks, extra, task=True)
    return frozenset()


def _taken_back_here(message: Any, licensed: frozenset[str], extra: Sequence[Licence]) -> frozenset[str]:
    """taken_back(message, task=True), less what a later clause of the same message asks for (C4): "cancel the timer
    and set a new 10 minute timer" takes back no timer, for it asks for one, and "forget the essay and open the letter"
    no open. ``licensed``: what the whole message licenses (licensed_skills): a later clause gives back only that. Each
    clause is read once, whatever was pasted."""
    tokens, marks, _after = _clause_tokens(message)
    takings = _takings(tokens, marks, True)
    if not takings:
        return frozenset()
    bounds = [0, *(index for index in range(1, len(tokens)) if _ends_here(tokens, marks, index)), len(tokens)]
    later: list[frozenset[str]] = [frozenset()] * len(bounds)       # later[k]: what clauses k and after ask for
    read: dict[tuple[tuple[str, ...], tuple[int, ...]], frozenset[str]] = {}    # a clause pasted again is read once
    for number in range(len(bounds) - 2, -1, -1):
        begin, stop = bounds[number], bounds[number + 1]
        key = (tuple(tokens[begin:stop]), tuple(marks[begin:stop]))
        if key not in read:
            read[key] = _clause_asks(tokens[begin:stop], marks[begin:stop], extra)
        later[number] = later[number + 1] | read[key]
    gone: set[str] = set()
    for skills, start in takings:
        gone |= skills - (later[bisect.bisect_right(bounds, start)] & licensed)
    return frozenset(gone)


def _called_off(tokens: Sequence[str], marks: Sequence[int], start: int) -> frozenset[str]:
    """What "cancel", "forget" or "leave" at ``start`` names in the few words after it, in its clause (pc-7; it ends at
    a comma, a sentence's end or an "and", "then", "but" or "also": C4): a thing or a licence word ("cancel the
    screenshot", "forget the music"; "forget the music and mute" takes back no mute). A timer's is a new one only:
    "cancel the timer" asks for that."""
    found: set[str] = set()
    for index in range(start + 1, min(len(tokens), start + 1 + _CALL_OFF_SPAN)):
        if _ends_here(tokens, marks, index):
            break
        found |= _skills_of_word(tokens[index])
    if tokens[start] == "leave":                  # "leave the files in Downloads and move the photos": no take-back
        found &= _PC_SKILLS
    return frozenset(found - {CANCEL_TIMER})


_PC_SKILLS = frozenset({VOLUME, MEDIA, TIMER, CANCEL_TIMER, SCREENSHOT, FOCUS_MODE})


def withdrawn_skills(messages: Iterable[Any], names: Iterable[Any] = (), extra: Sequence[Licence] = (), *,
                     task: bool = False) -> frozenset[str]:
    """The skills the owner's words license no more: taken back by a later message and not licensed again since. The
    first message has nothing to take back. ``names``, ``extra`` and ``task``: as ``licensed_skills``' (``task`` reads
    ``taken_back`` as a task's too, and what a later clause of the same message asks for stays licensed:
    _taken_back_here)."""
    listed = tuple(names)
    gone: set[str] = set()
    for number, message in enumerate(messages):
        licensed = licensed_skills(message, listed, extra, task=task)
        if not number:
            taken: frozenset[str] = frozenset()
        elif task:
            taken = _taken_back_here(message, licensed, extra)
        else:
            taken = taken_back(message)
        gone = (gone | taken) - (licensed - taken)          # ("leave the volume alone" licenses none)
    return frozenset(gone)


def negated(words: Any) -> bool:
    """A negation stands somewhere in ``words``, as ``_licences`` reads one ("do not disturb" is none)."""
    return any(_negations(_tokens(words)))


def _label_tokens(label: str, *, stem: bool = False) -> list[str]:
    text = label
    if stem and guard.suffix(label):
        text = label.rstrip(". ").rsplit(".", 1)[0]
    return _tokens(text)


def names_item(owner_words: Any, label: Any) -> bool:
    """The owner's words name this item: its whole name - or, for a file, its name without the extension when that is
    at least two words - appears in them word for word (case, punctuation and hidden characters aside)."""
    if not isinstance(label, str) or not label.strip():
        return False
    tokens = _tokens(owner_words)
    whole, stem = _label_tokens(label), _label_tokens(label, stem=True)
    candidates = [whole] + ([stem] if len(stem) >= 2 else [])
    return any(candidate and _find(tokens, candidate) for candidate in candidates)


def item_label(ref: Ref) -> str:
    """The name the owner would call ``ref``'s item by: a file's or an app's name, a folder's own name (the last part
    of a place), a site's title."""
    target = ref.target
    if isinstance(target, FileItem):
        return target.name
    if isinstance(target, Place):
        return target.parts[-1] if target.parts else ""
    if isinstance(target, AppItem):
        return target.name
    if isinstance(target, SiteItem):
        return target.title
    return ref.label


def named_exactly(owner_words: Any, label: Any) -> bool:
    """The owner named this app exactly: its whole name appears in his words (open_app INSTANT; else ONE_CLICK)."""
    if not isinstance(label, str):
        return False
    candidate = _label_tokens(label)
    return bool(candidate) and bool(_find(_tokens(owner_words), candidate))


def _bare_address(text: str) -> str:
    """An address as compared word for word: no scheme, no "www.", no trailing "/" or punctuation, host casefolded."""
    value = text.strip().strip(".,;:!?\"'()[]")
    lowered = value.casefold()
    for prefix in ("https://", "http://"):
        if lowered.startswith(prefix):
            value = value[len(prefix):]
            break
    if value.casefold().startswith("www."):
        value = value[4:]
    host, slash, rest = value.partition("/")
    value = host.casefold() + slash + rest
    return value.rstrip("/")


def typed_url(owner_words: Any, url: Any, *, bare: bool = False) -> bool:
    """The owner typed this web address word for word, https:// and all (www. and a trailing "/" aside): only then
    does it open at once (SPEC 2.1). ``bare``: also when he typed it without its https:// ("example.org/news", or
    "logo.ai" - which may be a file's name, so it waits for his click)."""
    if not isinstance(owner_words, str) or not isinstance(url, str):
        return False
    wanted = _bare_address(url)
    return bool(wanted) and any(_bare_address(word) == wanted and (bare or _with_https(word))
                                for word in owner_words.split())


_SITE_SECOND_LEVELS = frozenset("co com net org gov edu ac or ne go gob mil nic ltd plc sch".split())
_SHARED_HOST_NAMES = frozenset({
    "github.io", "gitlab.io", "blogspot.com", "wordpress.com", "herokuapp.com", "netlify.app", "vercel.app",
    "pages.dev", "workers.dev", "web.app", "firebaseapp.com", "appspot.com", "azurewebsites.net", "cloudfront.net",
    "amazonaws.com", "glitch.me", "onrender.com", "fly.dev", "wixsite.com", "weebly.com", "webflow.io", "notion.site",
    "substack.com", "medium.com", "tumblr.com", "ngrok.io", "ngrok-free.app", "trycloudflare.com", "github.dev",
    "repl.co", "replit.app", "carrd.co", "square.site"})
_SITE_NAME_STOPS = frozenset("a an and app at go i in it me my of on open or our see show site the this that to up us "
                             "web page please".split())
_WORD_EDGES = ".,;:!?\"'()[]<>{}"


def site_name(url: Any) -> str:
    """The name a person calls a site by: its registrable label, casefolded, hyphens dropped ("youtube" for
    https://www.youtube.com/..., "bbc" for https://www.bbc.co.uk, "stackoverflow" for stackoverflow.com). "" for an
    address that is not https, a host with fewer than two labels, a number address, a user name or port, or a shared
    host whose names are anyone's (someone.github.io: only a typed address names those)."""
    if not isinstance(url, str) or not url.casefold().startswith("https://"):
        return ""
    host = url[len("https://"):].split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].casefold().rstrip(".")
    if not host or "@" in host or ":" in host:
        return ""
    labels = host.split(".")
    if len(labels) < 2 or labels[-1].isdigit() or ".".join(labels[-2:]) in _SHARED_HOST_NAMES:
        return ""
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SITE_SECOND_LEVELS:
        name = labels[-3]
    else:
        name = labels[-2]
    name = name.replace("-", "")
    return name if name.isascii() and name.isalnum() else ""


def names_site(owner_words: Any, url: Any) -> bool:
    """The owner called this site by its name in plain words ("open youtube", "go to stack overflow", "show me
    Wikipedia"): its site_name is one of his words, or two or three of them run together. A word with a dot, a slash,
    a colon or an @ in it is an address or a file's name ("logo.ai", "example.org/news") and never counts here: a bare
    address keeps its click (typed_url, p1r-2). Such a page opens at once in the owner's own browser, as a typed https
    address does (the Chrome switch, 2026-12-06)."""
    name = site_name(url)
    if not name or name in _SITE_NAME_STOPS or not isinstance(owner_words, str):
        return False
    plain = guard.strip_hidden(unicodedata.normalize("NFKC", owner_words)).casefold()
    words: list[str] = []
    for raw in plain.split():
        word = raw.strip(_WORD_EDGES)
        if word.endswith(("'s", "’s")):
            word = word[:-2]
        if not word or any(mark in word for mark in "./:\\@"):
            words.append("")                       # an address or a file's name: it also breaks a run of words
            continue
        words.append(word.replace("-", ""))
    for size in (1, 2, 3):
        for start in range(len(words) - size + 1):
            run = words[start:start + size]
            if all(run) and "".join(run) == name:
                return True
    return False


def _with_https(word: str) -> bool:
    return word.strip().strip(".,;:!?\"'()[]").casefold().startswith("https://")


# Where the owner's words name a place to look in or work on: "in / from / under ... (my|the) <name>" or "<name>
# folder" - never where things go ("into / to / onto (my|the) <name> (folder)": a destination is no scope).
_PLACE_BEFORE = frozenset({"in", "from", "under", "inside", "within", "on", "at", "of"})
_PLACE_TO = frozenset({"into", "to", "onto"})
_PLACE_AFTER = frozenset({"folder", "folders", "directory"})
_FILLERS = frozenset({"my", "the", "our", "this", "that"})


def _named_place(tokens: Sequence[str], place: Place) -> bool:
    name = place.parts[-1] if place.parts else ""
    wanted = _tokens(name)
    if not wanted:
        return False
    for start in _find(tokens, wanted):
        before = [token for token in tokens[max(0, start - 3):start] if token not in _FILLERS]
        after = tokens[start + len(wanted):start + len(wanted) + 1]
        if before and before[-1] in _PLACE_TO:
            continue                                      # where things go: not a place to look in
        if (before and before[-1] in _PLACE_BEFORE) or (after and after[0] in _PLACE_AFTER):
            return True
    return False


def places_named(owner_words: Any, places: Iterable[Place]) -> tuple[Place, ...]:
    """The places the owner's words name to look in or work on ("in my LING folder", "from Downloads") - scope
    licensing's places, which desktop.index searches first."""
    tokens = _tokens(owner_words if isinstance(owner_words, str) else "")
    return tuple(place for place in places if isinstance(place, Place) and _named_place(tokens, place))


def _key(path: str) -> str:
    return ntpath.normcase(path).rstrip("\\")


def _under(path: str, folder: str) -> bool:
    key, root = _key(path), _key(folder)
    return bool(key) and bool(root) and (key == root or key.startswith(root + "\\"))


# --------------------------------------------------------------------------
# check_plan
# --------------------------------------------------------------------------

@dataclass
class _Run:
    refs: RefIndex
    words: str
    licensed: frozenset[str]
    named_places: tuple[Place, ...]
    path_check: Callable[[str], Any] | None
    said: tuple[str, ...] = ()                       # his words as licensing reads them (each name one word)
    new_ids: set[str] = field(default_factory=set)
    new_places: dict[str, str] = field(default_factory=dict)      # a new folder's id -> where it is made
    passed: list[CheckedStep] = field(default_factory=list)
    targets: set[tuple[str, str]] = field(default_factory=set)    # (folder, name) a passing step puts something at
    gone: set[str] = field(default_factory=set)      # the files a passing step moves or renames away


_LISTED_KINDS = (FILE, PLACE, APP, SITE, WINDOW, FIELD, CELL)


def check_plan(answer: DesktopAnswer, refs: RefIndex, owner_words: str, *, run_id: str = "",
               path_check: Callable[[str], Any] | None = None, names: Iterable[Any] = (),
               withdrawn: Collection[str] = ()) -> DesktopPlan:
    """Every step of ``answer`` checked against ``refs`` (THIS run's index) and ``owner_words`` (the owner's typed
    words only) - see the module docstring. ``path_check(path)``: the 5.2 path check (paths.check_path with a
    backend; its verdict's ``ok`` / ``code``), given by the caller that has a backend; without it the context is
    trusted to list only items in scope (the executor checks again before each OS call). ``names``: the names of what
    the request's context holds beyond this index (a row cut to fit): in his words they are names too, never a
    licence. ``withdrawn``: skills a task's later message took back (``withdrawn_skills``), whatever the words say."""
    words = owner_words if isinstance(owner_words, str) else ""
    listed = [(item_label(ref), ref.kind == PLACE) for kind in _LISTED_KINDS for ref in refs.refs(kind)]
    listed += [(name, False) for name in names if isinstance(name, str)]
    said = _read(words, listed)
    places = [ref.target for ref in refs.refs(PLACE) if isinstance(ref.target, Place)]
    run = _Run(refs, words, licensed_skills(words, [name for name, _place in listed]) - frozenset(withdrawn),
               tuple(place for place in places if _named_place(said.scope, place)), path_check, said.licence)
    checked: list[CheckedStep] = []
    for number, step in enumerate(answer.steps, 1):
        result = _check_step(step, number, run)
        checked.append(result)
        if result.ok:
            run.passed.append(result)
    checked = _rate_caps(checked)
    return DesktopPlan(run_id, tuple(checked), answer.say, answer.question, answer.via_fallback,
                       len(refs.suspects()), refs)


def _rate_caps(steps: list[CheckedStep]) -> list[CheckedStep]:
    """At most MAX_OPENS opens and MAX_URLS web pages a request, counted over the steps that passed, in order."""
    opens = urls = 0
    kept: list[CheckedStep] = []
    for step in steps:
        if step.ok and step.skill in OPEN_SKILLS:
            opens += 1
            urls += step.skill == OPEN_URL
            if opens > MAX_OPENS or (step.skill == OPEN_URL and urls > MAX_URLS):
                opens -= 1
                urls -= step.skill == OPEN_URL
                step = CheckedStep(step.number, step.skill, CAP, step.tier, step.flags, step.targets, step.planned)
        kept.append(step)
    return kept


def _check_step(step: PlannedStep, number: int, run: _Run) -> CheckedStep:
    def refused(code: str, tier: str = "", flags: frozenset[str] = frozenset(),
                targets: tuple[Ref, ...] = ()) -> CheckedStep:
        return CheckedStep(number, step.skill, code, tier, flags, targets, step)

    code = _shape(step)                                                          # 1
    if code:
        return refused(code)
    code, targets = _resolve(step, run)                                          # 2
    if code:
        return refused(code)
    code = _duplicates(step, targets, run)                                       # 3
    if code:
        return refused(code, targets=targets)
    code = _names(step, targets, run)                                            # 4
    if code:
        return refused(code, NEVER if code in NEVER_CODES else "", targets=targets)
    code = _typed(step, targets, run)                                            # 5
    if code:
        return refused(code, targets=targets)
    tier, code, flags = _tier(step, targets, run)                                # 6
    if code:
        return refused(code, NEVER if code in NEVER_CODES else tier, flags, targets)
    code = _licensed(step, targets, run)                                         # 7
    if code:
        return refused(code, tier, flags, targets)
    if any(ref.suspect and not names_item(run.words, item_label(ref)) for ref in targets):   # 8
        return refused(SUSPECT_ITEM, tier, flags, targets)
    if step.skill not in SHIPPED_SKILLS:                                         # 9
        return refused(NOT_YET, tier, flags, targets)
    if step.skill == MAKE_FOLDER and step.id:
        run.new_ids.add(step.id)
        made_in = _place_of(targets)
        if made_in is not None:
            run.new_places[step.id] = made_in.path
    run.targets.update(_destinations(step, targets))
    if step.skill in (MOVE_FILES, RENAME_FILE, RECYCLE_FILES):
        run.gone.update(_target_key(ref) for ref in targets if ref.kind == FILE)
    return CheckedStep(number, step.skill, "", tier, flags, targets, step)


# ---- 1. shape ------------------------------------------------------------------------------------------

def _in_range(value: int | None, low: int, high: int) -> bool:
    return value is None or low <= value <= high


def step_shape(step: PlannedStep) -> str:
    """Check 1 by itself (a PC control a task asks for, which never goes through a plan): its code, or ""."""
    return _shape(step)


def _shape(step: PlannedStep) -> str:
    allowed = SKILL_FIELDS.get(step.skill)
    if allowed is None or step.keys - {"skill", "why"} - allowed:
        return SHAPE
    skill = step.skill
    if skill in _ONE_FILE and len(step.files) != 1:
        return SHAPE
    if skill in _FILE_SKILLS and not step.files:
        return SHAPE
    if skill in SKILL_CAPS and len(step.files) > SKILL_CAPS[skill]:
        return CAP
    if skill == FIND_FILES:
        if not (step.query.strip() or step.place or step.kind or step.within_days is not None):
            return SHAPE
        if (step.kind and step.kind not in FIND_KINDS) or not _in_range(step.within_days, 1, 365):
            return SHAPE
    elif skill == OPEN_FOLDER and not step.place:
        return SHAPE
    elif skill == OPEN_APP and not step.app:
        return SHAPE
    elif skill == OPEN_URL:
        if bool(step.url) == bool(step.site):
            return SHAPE
        if step.url and not step.url.casefold().startswith("https://"):
            return SHAPE
    elif skill in (MOVE_FILES, COPY_FILES) and not step.to:
        return SHAPE
    elif skill == RENAME_FILE and not step.name:
        return SHAPE
    elif skill == MAKE_FOLDER and not (step.id and step.name and step.place):
        return SHAPE
    elif skill == ZIP_FILES and not step.name:
        return SHAPE
    elif skill == VOLUME:
        if step.action not in VOLUME_ACTIONS or (step.action == "set") != (step.level is not None):
            return SHAPE
        if not _in_range(step.level, 0, 100) or not _in_range(step.step, 5, 30):
            return SHAPE
    elif skill == MEDIA and step.action not in MEDIA_ACTIONS:
        return SHAPE
    elif skill in (TIMER, FOCUS_MODE) and (step.minutes is None or not _in_range(step.minutes, 1, 240)):
        return SHAPE
    elif skill == CHANGE_SETTING:                         # a known recipe and one of its own values, never anything else
        if step.value not in RECIPE_VALUES.get(step.recipe, ()):
            return SHAPE
    elif skill == FILL_FIELDS:
        if not step.window or not 1 <= len(step.fields) <= MAX_FIELDS:
            return SHAPE
        if any(not field_id or bool(source) == bool(typed) for field_id, source, typed in step.fields):
            return SHAPE                                  # every field: from a cell or typed, exactly one
    return ""


# ---- 2. refs -------------------------------------------------------------------------------------------

def _resolve(step: PlannedStep, run: _Run) -> tuple[str, tuple[Ref, ...]]:
    """Every ref of the step resolved in this run's index (with its kind), in the step's order; UNKNOWN_REF for
    anything else. ``to`` may be a new folder an earlier passing make_folder made (n1); make_folder's own ``id`` is
    a new id (n1 ... n99) not made before."""
    wanted: list[tuple[str, str]] = [(ref_id, FILE) for ref_id in step.files]
    for value, kind in ((step.place, PLACE), (step.app, APP), (step.site, SITE), (step.window, WINDOW)):
        if value:
            wanted.append((value, kind))
    for field_id, source, _typed in step.fields:
        wanted.append((field_id, FIELD))
        if source:
            wanted.append((source, CELL))
    targets: list[Ref] = []
    for ref_id, kind in wanted:
        ref = run.refs.resolve(ref_id, kind)
        if ref is None:
            return UNKNOWN_REF, ()
        targets.append(ref)
    if step.to:
        parsed = parse_ref(step.to)
        if parsed is not None and parsed[0] == NEW:
            if step.to not in run.new_ids:
                return UNKNOWN_REF, ()
        else:
            ref = run.refs.resolve(step.to, PLACE)
            if ref is None:
                return UNKNOWN_REF, ()
            targets.append(ref)
    if step.id:
        parsed = parse_ref(step.id)
        if parsed is None or parsed[0] != NEW or step.id in run.new_ids:
            return UNKNOWN_REF, ()
    return "", tuple(targets)


# ---- 3. duplicates -------------------------------------------------------------------------------------

def _target_key(ref: Ref) -> str:
    target = ref.target
    for name in ("path", "app_id", "url"):
        value = getattr(target, name, None)
        if isinstance(value, str) and value:
            return f"{ref.kind}:{_key(value) if name == 'path' else value.casefold()}"
    return f"{ref.kind}:{ref.id}"


def _fold_name(name: str) -> str:
    """A name as Windows compares it in one folder (case and the trailing dots and spaces it drops aside)."""
    return unicodedata.normalize("NFKC", guard.strip_hidden(name)).casefold().rstrip(". ")


def _place_of(targets: Sequence[Ref], ref_id: str = "") -> Place | None:
    """The step's place (``ref_id``: the one with that id - a move's ``to``)."""
    return next((ref.target for ref in targets if ref.kind == PLACE and isinstance(ref.target, Place)
                 and (not ref_id or ref.id == ref_id)), None)


def _files_of(targets: Sequence[Ref]) -> list[FileItem]:
    return [ref.target for ref in targets if ref.kind == FILE and isinstance(ref.target, FileItem)]


def _destinations(step: PlannedStep, targets: Sequence[Ref]) -> list[tuple[str, str]]:
    """Where a file step puts things, as (folder, name) - folded - for the repeated-target-name check: a move's or a
    copy's files under their own names in ``to`` (a new folder by its n id), a rename's new name in the file's own
    folder, a new folder in its place, a zip in ``to`` or else next to its first file."""
    files = _files_of(targets)
    to = ""
    if step.to:
        place = _place_of(targets, step.to)
        to = _key(place.path) if place is not None else "new:" + step.to
    if step.skill in (MOVE_FILES, COPY_FILES):
        return [(to, _fold_name(item.name)) for item in files]
    if step.skill == RENAME_FILE:
        return [(_key(ntpath.dirname(item.path)), _fold_name(step.name)) for item in files]
    if step.skill == ZIP_FILES:
        where = to or (_key(ntpath.dirname(files[0].path)) if files else "")
        return [(where, _fold_name(step.name))]
    if step.skill == MAKE_FOLDER:
        place = _place_of(targets)
        return [(_key(place.path), _fold_name(step.name))] if place is not None else []
    return []


def _duplicates(step: PlannedStep, targets: tuple[Ref, ...], run: _Run) -> str:
    files = [ref for ref in targets if ref.kind == FILE]
    if len({_target_key(ref) for ref in files}) != len(files):
        return SHAPE                                      # the same file twice in one step
    if step.skill == MOVE_FILES and step.to:
        destination = _place_of(targets, step.to)
        if destination is not None and any(_key(ntpath.dirname(item.path)) == _key(destination.path)
                                           for item in _files_of(targets)):
            return SHAPE                                  # a move into the folder it is in already
    if step.skill == RENAME_FILE and any(item.name == step.name for item in _files_of(targets)):
        return SHAPE                                      # a rename to the name it has
    if step.skill in ORGANISE_SKILLS and any(_target_key(ref) in run.gone for ref in files):
        return SHAPE                                      # an earlier row moves or renames it: it won't be there
    wanted = _destinations(step, targets)
    if len(set(wanted)) != len(wanted) or run.targets & set(wanted):
        return SHAPE                                      # a repeated target name (case aside) in one folder
    if step.skill in OPEN_SKILLS or step.skill == FIND_FILES:
        mine = (step.skill, tuple(_target_key(ref) for ref in targets), _bare_address(step.url) if step.url else "",
                " ".join(step.query.casefold().split()))
        for earlier in run.passed:
            planned = earlier.planned
            theirs = (earlier.skill, tuple(_target_key(ref) for ref in earlier.targets),
                      _bare_address(planned.url) if planned is not None and planned.url else "",
                      " ".join(planned.query.casefold().split()) if planned is not None else "")
            if theirs == mine:
                return SHAPE                              # the same thing opened (or looked for) twice
    return ""


# ---- 4. new names --------------------------------------------------------------------------------------

def _names(step: PlannedStep, targets: tuple[Ref, ...], run: _Run) -> str:
    if step.skill not in (RENAME_FILE, MAKE_FOLDER, ZIP_FILES) or not step.name:
        return ""
    problem = paths.name_problem(step.name)
    if problem:
        return problem
    if paths.never_a_name(step.name):
        return EXCLUDED                                   # it would make a place Jarvis never touches (.git, .env ...)
    if guard.suspect_text(step.name) and not names_item(run.words, step.name):
        return NAME_INVALID                               # a new name that reads like an order: his own words only
    if step.skill == RENAME_FILE:
        new_type = guard.suffix(step.name)
        for ref in targets:
            if ref.kind != FILE:
                continue
            old_type = guard.suffix(getattr(ref.target, "name", ""))
            if old_type != new_type and not (new_type and new_type in run.said):
                return NAME_INVALID                       # the extension stays unless the owner's own words ask
    if step.skill == ZIP_FILES and guard.suffix(step.name) != "zip":
        return NAME_INVALID
    return ""


# ---- 5. typed values and web addresses -----------------------------------------------------------------

def _typed(step: PlannedStep, targets: tuple[Ref, ...], run: _Run) -> str:
    if step.skill == FILL_FIELDS:
        owner = " ".join(run.words.casefold().split())
        for _field, _source, typed in step.fields:
            if not typed:
                continue
            if not guard.typed_text_allowed(typed):
                return SHAPE
            if " ".join(typed.casefold().split()) not in owner:
                return INTENT_NOT_LICENSED                # a typed value must be the owner's own words
    if step.skill == OPEN_URL:
        url = step.url or next((ref.target.url for ref in targets if isinstance(ref.target, SiteItem)), "")
        problem = guard.url_problem(url)
        if problem == guard.URL_SCHEME:
            return SHAPE
        if problem:
            return SITE_NOT_APPROVED
    return ""


# ---- 6. the tier and the NEVER list --------------------------------------------------------------------

def _path_code(path: str, run: _Run) -> str:
    """The 5.2 path check's refusal for ``path`` ("" when it passes or no check was given)."""
    if run.path_check is None:
        return ""
    try:
        verdict = run.path_check(path)
    except Exception:  # noqa: BLE001 - a check that cannot answer refuses
        return PATH_OUTSIDE
    if getattr(verdict, "ok", False):
        return ""
    code = getattr(verdict, "code", "")
    return code if code in (PATH_OUTSIDE, EXCLUDED) else PATH_OUTSIDE


def _place_code(place: Any, run: _Run) -> str:
    if not isinstance(place, Place):
        return PATH_OUTSIDE
    return paths.static_problem(place.path) or _path_code(place.path, run)


def _file_code(item: Any, run: _Run) -> str:
    if not isinstance(item, FileItem):
        return PATH_OUTSIDE
    if guard.secret_file(item.name) or guard.secret_file(item.path):
        return EXCLUDED                                   # secret-shaped: never listed, never touched
    return paths.static_problem(item.path) or _path_code(item.path, run)


def _tier(step: PlannedStep, targets: tuple[Ref, ...], run: _Run) -> tuple[str, str, frozenset[str]]:
    """(tier, NEVER-list code or "", flags) from the skill and its RESOLVED targets (never Claude's text)."""
    skill = step.skill
    flags: set[str] = set()
    tier = CARD if skill in _CARD_SKILLS else INSTANT
    for ref in targets:
        if ref.kind == FILE:
            code = _file_code(ref.target, run)
        elif ref.kind == PLACE:
            code = _place_code(ref.target, run)
        else:
            code = ""
        if code:
            return NEVER, code, frozenset(flags)
    if skill == OPEN_FILE:
        item = targets[0].target
        kind = guard.open_kind(item.name)
        if kind in (guard.OPEN_BLOCKED, guard.OPEN_OTHER):
            return NEVER, BLOCKED_TYPE, frozenset(flags)   # never opened (OTHER: Show in folder only)
        if kind == guard.OPEN_SCRIPT:
            tier = promote(tier, CARD)
            flags.add(FLAG_SCRIPT)
        elif kind == guard.OPEN_SHORTCUT:
            tier = promote(tier, CARD)
            flags.add(FLAG_SHORTCUT)
        if any(guard.hidden_char(char) for char in item.name):
            tier = promote(tier, ONE_CLICK)
            flags.add(FLAG_HIDDEN_CHARS)
        if item.online_only:
            flags.add(FLAG_ONLINE_ONLY)                   # flagged only: files open at once (owner decision D5)
    elif skill == OPEN_APP:
        app = targets[0].target
        if not isinstance(app, AppItem) or desktop_apps.never_item(app):     # by its name, id and exe
            return NEVER, APP_NOT_APPROVED, frozenset(flags)
        if not named_exactly(run.words, app.name):
            tier = promote(tier, ONE_CLICK)
            flags.add(FLAG_NOT_NAMED)
    elif skill == OPEN_URL and step.url and not typed_url(run.words, step.url):
        # One click, its host shown: Claude suggested it, or the owner typed it without its https:// ("logo.ai").
        # At once when he called the site by its name ("open youtube"): it opens in his own browser (names_site).
        bare = typed_url(run.words, step.url, bare=True)
        if bare or not names_site(run.words, step.url):
            tier = promote(tier, ONE_CLICK)
            flags.add(FLAG_BARE_HOST if bare else FLAG_SUGGESTED)
    elif skill in ORGANISE_SKILLS:
        code = _organise(step, targets, run, flags)
        if code:
            return (NEVER if code in NEVER_CODES else tier), code, frozenset(flags)
    elif skill == FILL_FIELDS:
        for ref in targets:
            if ref.kind == FIELD and guard.sensitive_label(ref.label):
                return NEVER, SENSITIVE_FIELD, frozenset(flags)
            if ref.kind == WINDOW and guard.payment_page(ref.label):
                return NEVER, PAYMENT_PAGE, frozenset(flags)
    return tier, "", frozenset(flags)


def _drive(path: str) -> str:
    return ntpath.splitdrive(path)[0].casefold()


def _organise(step: PlannedStep, targets: tuple[Ref, ...], run: _Run, flags: set[str]) -> str:
    """Check 6 for a file skill (always CARD): a code, or "" with ``flags`` added - what its card must show."""
    skill, items = step.skill, _files_of(targets)
    if skill == ZIP_FILES and any(guard.blocked_type(item.name) for item in items):
        return BLOCKED_TYPE                               # blocked types are never zipped
    if skill == COPY_FILES and any(guard.suffix(item.name) in guard.NEVER_CREATE_TYPES for item in items):
        return BLOCKED_TYPE                               # a copy would make a new shortcut: never (SPEC 2.4)
    if skill == RECYCLE_FILES and sum(max(0, item.size) for item in items) > RECYCLE_MAX_BYTES:
        return CAP                                        # SPEC 2.1: at most 2 GB to the Recycle Bin a step
    if skill == MOVE_FILES:
        place = _place_of(targets, step.to)
        where = place.path if place is not None else run.new_places.get(step.to, "")
        if where and any(_drive(item.path) != _drive(where) for item in items):
            return CROSS_VOLUME                           # v1 moves stay on their drive (the card compares volumes)
    for item in items:
        if any(guard.hidden_char(char) for char in item.name):
            flags.add(FLAG_HIDDEN_CHARS)
        if item.online_only:
            flags.add(FLAG_ONLINE_ONLY)
        if skill in (MOVE_FILES, COPY_FILES) and guard.blocked_type(item.name):
            flags.add(FLAG_INSTALLER)                     # installers stay where they are unless he ticks them
    if len(items) > MANY_FILES:
        flags.add(FLAG_MANY)
    if sum(max(0, item.size) for item in items) >= BIG_BYTES:
        flags.add(FLAG_BIG)
    if skill == RENAME_FILE and any(guard.suffix(item.name) != guard.suffix(step.name) for item in items):
        flags.add(FLAG_TYPE_CHANGED)
    return ""


# ---- 7. intent and scope licensing ---------------------------------------------------------------------

def _sources(step: PlannedStep, targets: tuple[Ref, ...]) -> list[str]:
    """The paths a step reads from or works on: its files and the place it looks in or opens - never where things go
    (a move's, a copy's or a zip's ``to``; the place a new folder is made in), which scope licensing does not ask
    about."""
    goes_to = {step.to, step.place if step.skill == MAKE_FOLDER else ""} - {""}
    return [ref.target.path for ref in targets
            if isinstance(ref.target, (FileItem, Place)) and ref.id not in goes_to]


def _licensed(step: PlannedStep, targets: tuple[Ref, ...], run: _Run) -> str:
    if step.skill not in run.licensed:
        return INTENT_NOT_LICENSED
    if run.named_places:
        for path in _sources(step, targets):
            if not any(_under(path, place.path) for place in run.named_places):
                return SCOPE
    return ""


def describe(step: CheckedStep) -> str:
    """"Step 2 - open_app - refused: app_not_approved" / "Step 1 - open_file - instant" (Live; never a name)."""
    if step.ok:
        flags = f" ({', '.join(sorted(step.flags))})" if step.flags else ""
        return f"Step {step.number} - {step.skill} - {step.tier.replace('_', '-')}{flags}"
    return f"Step {step.number} - {step.skill} - refused: {step.code}"


def reason_words(code: str) -> str:
    return REASON_WORDS.get(code, "")


def skill_names(skills: Collection[str]) -> list[str]:
    """The skills in SKILL_PHASES' order (Live and logs)."""
    return [skill for skill in SKILL_PHASES if skill in skills]
