"""Typed shortcuts in the command bar that are not an Ask: "remember that ...", "forget that ...",
"what do you remember?" (the productivity bundle's memory), "plan my day" (its day plan) and "prep
me for my 2 PM" (its meeting prep) and "any follow-ups?" (its follow-up list).

    route(text, flags) -> Route     ROUTE_NONE (a normal Ask) or the shortcut and its words

Every pattern is a case-insensitive full match of the whitespace-collapsed text, with an optional
leading "jarvis," / "please" and an optional trailing "." or "!". A shortcut whose flag is off is
ROUTE_NONE. "remember to ...", "remember when ...?" and every other question stay normal Asks; so
does any plan request with more than the plan's own words ("plan my day and email Ana"). The
caller lets "web:" win before routing (ask.research.forced_question).

PLAN: "plan my day", "plan today", "plan the rest of my day", "plan tomorrow", "plan my day
tomorrow", "plan my morning|afternoon|evening", with an optional "please" / "for me" and the
owner's own extra words after "," ":" or ";" ("plan my day, keep the afternoon free"): Route.part
is the part of the day (ask.dayplan.PART_*), Route.payload the extra words.

PREP: "prep me", "prepare me", "meeting prep", "prep me for <meeting>" / "prepare me for ..." / "...
on ..." (any words after "for" / "on": a time, "my next meeting", title words), "brief me on my next
meeting" / "brief me for the call" / "brief me on my 2 PM (meeting)": Route.payload is the target
words ("" for the next meeting). They only pick the meeting (ask.prep.resolve_meeting) and are never
sent to Claude. "prepare the report" and "brief me on the news" stay Asks; a prep route never falls
through to an Ask.

BRIEFING (part B of the briefing blocks): a request to show or read the briefing and nothing else - "pull up my briefing",
"open|show (me) the briefing", "read (me|out) my briefing", "play my briefing", "brief me" (also "today's briefing", "my morning
briefing", a trailing "please" or "now"). The app starts the rundown reading and shows its blocks: in a column over the desktop
when Jarvis is on the HUD, on the BRIEFING screen otherwise. Anything with more words stays as it was: "open the briefing
folder", "brief me on my next meeting" (PREP), "show my downloads", "summarise the briefing".

FOLLOWUPS: "follow-ups", "my follow-ups", "show me my follow-ups", "any follow-ups?", "what's waiting
on me?", "what am I waiting on / for?", "who owes me (a reply / an answer)?", "who am I (still) waiting on (a reply
from)?", "who hasn't replied (to me)?", "who haven't I replied to?", "who do I owe a reply (to)?", "what replies am I
waiting for?", "anyone I need to get back to?", "what follow-ups do I have?": the app answers from its follow-up list
at once (no planner run, nothing read). After the question only a time phrase ("... from the last 3 weeks", "since
Monday", "this week", "today") and "check my sent emails" filler may follow (followup_window gives the days); any
other words ("draft a follow-up email to Ana", "send a follow-up to Sam", "follow-ups with Ana") stay a normal Ask.
Right after such a question a time alone ("what about the last 3 weeks?", "and since Monday?") is that question again
for the new time (RouteFlags.followups_before, ``followups_again``); at any other moment it is a normal Ask.
Questions about what the owner owes are the same route, and ``asks_what_i_owe`` tells them apart (the app answers
those with the people waiting on the owner): "do I owe anyone an email / a reply?", "who do I (still) need to reply
to?", "whom do I need to reply to?", "who do I owe a reply (to)?", "who haven't I replied to (yet)?", "anyone I still
need to get back to?", "do I need to reply to anyone?", "any emails I need to reply to?", "what emails do I need to
reply to?", each with "right now" too. A named person ("do I owe Sam money", "do I owe Sam an email") is never
taken.

DESKTOP (Jarvis on your desktop, only while [desktop] is enabled: RouteFlags.desktop): clear desktop
verbs only (desktop.routes.desktop_request) - "open|launch|start <something>" that is not Jarvis's own
(mail, calendar, briefing, a screen ...), "find|where is|look for|show me <a file, folder or place>",
and the local routes' later shapes ("volume 30", "pause", "timer 10 minutes", "screenshot", "focus mode
for 45 minutes"). Route.payload is the text as typed. The app takes it onto the HUD (the window's bar)
and there to a local route or the desktop planner (ask.modes.MODE_DESKTOP). Everything else stays a
normal Ask; the other shortcuts keep their words ("show me my follow-ups" is FOLLOWUPS).

SETTING (a Windows setting by recipe; always on, not gated on [desktop]; checked before DESKTOP): "turn animations back
on", "turn on the animation effects", "enable animations", "put the animations back on", "fix the animations", and the
owner's own "Windows keeps disabling animation effects" / "my animations keep turning off"
(desktop.settings_recipes.settings_request: whole-text matches only, so "turn the volume up" and "open my animations
folder" are not taken). The same route takes "dark mode" / "light mode" ("turn on dark mode", "turn off light mode"),
"show / hide file extensions", "show / hide hidden files" and "keep the pc awake" ("... for 3 hours", at most 12;
"let the pc sleep again"). Route.payload is the recipe id, Route.part its value; the app shows the recipe's card.

STANDING (standing agents and rules, only while [standing] is on: RouteFlags.standing): "agent: <sentence>" and
"rule: <sentence>" set a standing job up from the owner's own sentence (Route.part "agent" / "rule", Route.payload
the sentence as typed after the colon); "run <name>" with the exact name of one of ``RouteFlags.standing_names``
(the live agents, compared without case) is that agent's Run now (Route.part "run", Route.payload the name as the app
knows it). Any other "run ..." stays a normal Ask.

CODE ("Jarvis codes for you"; always on, not gated on [desktop]): "code: <task>" (the words after the colon are the
task) and "<verb> ... in|to|on my <name> (app|project|repo|site|website)" with a verb of VERBS_CODE ("add dark mode to my
planner app", "fix the login bug in my planner project"), alone or followed by a "," ";" ":" or "." and more words.
Route.payload is the task as typed, Route.part the project's name words ("planner" in the examples; "" when the task names
none). The app shows its project picker and starts nothing until the owner's click; nothing here reads a folder.
"add milk to my shopping list" and "put it on my calendar" are not coding (no app, project, repo, site or website).

RULE (chief of staff part E1; only while ``[autonomy] rules`` is on: RouteFlags.rules): a sentence owner_rules.parse reads as a
rule or a refusal - "never book my mornings", "always file mail from Shopfast", "don't suggest gym blocks", "always reply yes
to Sam" (refused). Route.payload is the sentence as typed. Questions, "never mind" and every sentence parse() returns None
for stay normal Asks.

Pure; nothing is logged (Route's repr names its kind only).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

ROUTE_NONE, ROUTE_MEMORY_SAVE, ROUTE_MEMORY_FORGET, ROUTE_MEMORY_SHOW, ROUTE_PLAN, ROUTE_PREP, ROUTE_FOLLOWUPS = (
    "none", "memory_save", "memory_forget", "memory_show", "plan", "prep", "followups")
ROUTE_DESKTOP = "desktop"
# A Windows setting by recipe ("turn animations back on"): Route.payload is the recipe id, Route.part its value
# (desktop.settings_recipes.settings_request). Always on - not gated on [desktop] - and checked before the desktop route.
ROUTE_SETTING = "setting"
ROUTE_BRIEFING = "briefing"
ROUTE_STANDING = "standing"
# Build plan item 3: "capture: <text>" - the text as a capture (the app reads it as soon as it is typed: the Enter
# is the click). Route.payload is the text after the colon. Always on (a capture needs Ask on, as every Claude run).
ROUTE_CAPTURE = "capture"
# "Jarvis codes for you": Route.payload is the task as typed, Route.part the project's name words ("" none).
ROUTE_CODE = "code"
VERBS_CODE = ("add", "fix", "change", "make", "build", "update", "write", "refactor", "rename", "remove", "implement",
              "create")
STANDING_AGENT, STANDING_RULE, STANDING_RUN = "agent", "rule", "run"
# Chief of staff part E1: a sentence that teaches Jarvis a rule ("never book my mornings"); Route.payload is the sentence as
# typed. The app parses it again (owner_rules.parse is deterministic) and says what it understood, with Undo. It is taken
# through the same signal as the memory shortcuts (ask_ui's ``memoryRequested``): a rule is kept in the app, never asked.
ROUTE_RULE = "rule"
MEMORY_ROUTES = frozenset({ROUTE_MEMORY_SAVE, ROUTE_MEMORY_FORGET, ROUTE_MEMORY_SHOW, ROUTE_RULE})
# The parts of a day a plan route names (the same words as ask.dayplan.PART_*).
PART_DAY, PART_MORNING, PART_AFTERNOON, PART_EVENING, PART_TOMORROW = (
    "day", "morning", "afternoon", "evening", "tomorrow")


@dataclass(frozen=True)
class RouteFlags:
    memory: bool = False
    plan: bool = False
    prep: bool = False
    followups: bool = False
    followups_before: str = ""  # the follow-up question typed just before this one ("" when it was something else)
    desktop: bool = False      # [desktop] enabled: clear desktop verbs go to the desktop pipeline
    standing: bool = False     # [standing] enabled: "agent:" / "rule:" set a job up, "run <name>" runs one
    standing_names: tuple[str, ...] = ()   # the live agents' names ("run <name>")
    briefing: bool = False     # "pull up my briefing" and its kin start the rundown reading with its blocks
    rules: bool = False        # [autonomy] rules: "never book my mornings" and its kin are rules (owner_rules.parse)


@dataclass(frozen=True)
class Route:
    kind: str
    payload: str = ""        # note / forget words / plan extra words / prep target words
    part: str = ""           # plan: dayplan.PART_*

    def __repr__(self) -> str:   # never the owner's words
        return f"Route({self.kind})"


NO_ROUTE = Route(ROUTE_NONE)
_PREFIX = r"(?:jarvis[,:]?\s+)?(?:please\s+)?"
_SUFFIX = r"[.!]?"
_NOT_A_NOTE = r"(?:to|when|if|whether|what|who|how|why|where|which)\b"


def _pattern(core: str) -> re.Pattern[str]:
    return re.compile(_PREFIX + "(?:" + core + ")" + _SUFFIX, re.IGNORECASE | re.DOTALL)


_MEMORY_SAVE_RE = _pattern(r"remember(?:\s+that\s+|\s*:\s*|,\s*|\s+(?!" + _NOT_A_NOTE + r"))(?P<note>\S.*)")
_MEMORY_FORGET_RE = _pattern(r"forget(?:\s+that\s+|\s+about\s+|\s*:\s*)(?P<words>\S.*)")
_MEMORY_SHOW_RE = _pattern(r"what\s+do\s+you\s+remember\??|show\s+(?:me\s+)?(?:my\s+)?memory|open\s+memory")
_PLAN_RE = _pattern(r"plan\s+(?P<what>my\s+day\s+tomorrow|my\s+day|today|tomorrow|the\s+rest\s+of\s+"
                    r"(?:my\s+day|today)|my\s+morning|my\s+afternoon|my\s+evening)(?:\s+(?:please|for\s+me))?"
                    r"(?:\s*[,:;]\s*(?P<extra>\S.*))?")
_PREP_RE = _pattern(r"(?:prep|prepare)\s+me(?:\s+(?:for|on)\s+(?P<target>\S.*))?"
                    r"|brief\s+me\s+(?:for|on)\s+(?P<target2>(?:my|the)\s+(?:next\s+)?(?:meeting|call)"
                    r"|my\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?(?:\s+(?:meeting|call))?)"
                    r"|meeting\s+prep")
_BRIEFING_THE = (r"(?:(?:my|the|today'?s|my\s+(?:daily|morning)|the\s+(?:daily|morning)|this\s+morning'?s)\s+)?"
                 r"(?:daily\s+|morning\s+)?briefing")
_BRIEFING_RE = _pattern(
    r"(?:pull\s+up|open|show(?:\s+me)?|play|start|give\s+me|read(?:\s+out)?(?:\s+to\s+me|\s+me)?)\s+" + _BRIEFING_THE
    + r"(?:\s+(?:to\s+me|for\s+today|today|please|now))*"
    r"|brief\s+me(?:\s+(?:please|now|today))*")
_STANDING_RE = _pattern(r"(?P<kind>agent|rule)\s*:\s*(?P<words>\S.*)")
_CAPTURE_RE = re.compile(r"capture\s*:\s*(?P<words>\S.*)", re.IGNORECASE | re.DOTALL)
_CODE_WHERE = (r"(?:in|to|on)\s+my\s+(?P<name>[A-Za-z0-9][\w.'-]*(?:\s+[\w.'-]+){0,3}?)\s+"
               r"(?:app|project|repo|repository|site|website)\b")
_CODE_COLON_RE = _pattern(r"code\s*:\s*(?P<task>\S.*)")
_CODE_VERB_RE = _pattern(r"(?P<task>(?:" + "|".join(VERBS_CODE) + r")\b\s*\S.*?\s+" + _CODE_WHERE
                         + r"(?:\s+(?:please|now))*(?:\s*[,;:.]\s*\S.*)?)")
_CODE_NAME_RE = re.compile(r"\b" + _CODE_WHERE, re.IGNORECASE)
_RUN_RE = _pattern(r"run\s+(?:my\s+|the\s+)?(?P<name>\S.*?)(?:\s+now)?")
_REPLY = r"(?:repl(?:y|ies)|responses?|answers?)"
_NEVER = r"(?:n't|nt|\s+not)"
_OWED_THING = r"(?:repl(?:y|ies)|responses?|answers?|e-?mails?|messages?)"
_ANYONE = r"(?:anyone|anybody|someone|somebody)"
_TO_ANSWER = r"(?:get\s+back|reply|respond|answer|write\s+back)"
_ANSWERED = r"(?:replied|responded|answered|written\s+back|emailed\s+back|got(?:ten)?\s+back)"
# What the owner owes a reply on: the follow-up list's WAITING ON YOU rows.
_I_OWE_CORES = (
    # "do I owe anyone an email?", "do I still owe anybody a reply?", "do I owe any emails?"
    r"do\s+i\s+(?:still\s+)?owe\s+" + _ANYONE + r"\s+(?:(?:a|an|any)\s+)?" + _OWED_THING + r"\??",
    r"do\s+i\s+(?:still\s+)?owe\s+any\s+" + _OWED_THING + r"(?:\s+to\s+" + _ANYONE + r")?\??",
    # "who do I owe a reply (to)", "who do I still owe an answer"
    r"whom?\s+do\s+i\s+(?:still\s+)?owe\s+(?:a\s+|an\s+)?" + _OWED_THING + r"(?:\s+to)?\??",
    r"what\s+" + _REPLY + r"\s+do\s+i\s+(?:still\s+)?owe\??",
    # "who do I need to reply to", "who should I write back to", "who do I have to email back"
    r"whom?\s+(?:do\s+i\s+(?:still\s+)?(?:need|have)\s+to|should\s+i)\s+"
    r"(?:(?:get\s+back|reply|respond)\s+to|write\s+back(?:\s+to)?|email\s+back)\??",
    # "who haven't I replied to (yet)", "who have I not got back to"
    r"who\s+(?:(?:haven't|havent|have\s+not)\s+i|have\s+i\s+not)\s+" + _ANSWERED + r"(?:\s+to)?(?:\s+yet)?\??",
    # "any emails I need to reply to?", "what emails do I need to reply to?"
    r"(?:(?:are\s+there\s+)?any|what|which)\s+(?:e-?mails?|messages?)\s+(?:do\s+)?i\s+(?:still\s+)?(?:need|have)\s+to\s+"
    r"(?:(?:reply|respond|get\s+back)\s+to|answer)\??",
    # "do I need to reply to anyone?"
    r"do\s+i\s+(?:still\s+)?(?:need|have)\s+to\s+(?:get\s+back|reply|respond|write\s+back)\s+to\s+" + _ANYONE + r"\??",
    # "anyone I need to get back to", "is there anyone I owe a reply", "anyone I haven't replied to"
    r"(?:is\s+there\s+)?anyone\s+(?:i\s+(?:still\s+)?(?:need|have|ought)\s+to\s+" + _TO_ANSWER + r"(?:\s+to)?"
    r"|i\s+(?:still\s+)?owe\s+(?:a\s+|an\s+)?" + _OWED_THING + r"(?:\s+to)?"
    r"|i\s+(?:haven't|havent|have\s+not)\s+" + _ANSWERED + r"\s+to(?:\s+yet)?)\??",
)
_FOLLOWUP_CORES = (
    r"(?:show\s+(?:me\s+)?)?(?:my\s+)?follow[- ]?ups?\??",
    r"any\s+follow[- ]?ups\??",
    r"what\s+follow[- ]?ups\s+do\s+i\s+have\??",
    r"do\s+i\s+have\s+any\s+follow[- ]?ups\??",
    r"what(?:'s|\s+is)\s+waiting\s+on\s+me\??",
    r"what\s+am\s+i\s+waiting\s+(?:on|for)\??",
    # "who am I (still) waiting on (a reply from)", "who am I waiting on for a reply"
    r"who\s+am\s+i\s+(?:still\s+)?waiting\s+(?:on|for)(?:\s+(?:(?:a|an|for\s+a|for\s+an|for)\s+)?" + _REPLY
    + r"(?:\s+from)?)?\??",
    # "who hasn't replied (to me)", "who haven't replied to me"
    r"who\s+(?:has|have)" + _NEVER + r"\s+(?:replied|responded|answered|got(?:ten)?\s+back)(?:\s+to\s+me)?\??",
    r"what\s+" + _REPLY + r"\s+(?:am\s+i|do\s+i)\s+(?:still\s+)?waiting\s+(?:on|for)\??",
    r"who\s+(?:still\s+)?owes\s+me(?:\s+(?:a\s+|an\s+)?" + _REPLY + r")?\??",
    # "anyone waiting on me", "anyone I'm waiting on"
    r"(?:is\s+there\s+)?anyone\s+(?:waiting\s+on\s+me|i'?m\s+waiting\s+on)\??",
) + _I_OWE_CORES
# The core, then (when anything follows) only a time phrase and "check my sent emails" filler: see _followups_tail_ok.
_TAIL = r"(?P<tail>(?:[\s,.;:?!]+\S.*)?)"
_FOLLOWUPS_RE = _pattern(r"(?:" + "|".join(_FOLLOWUP_CORES) + r")" + _TAIL)
_I_OWE_RE = _pattern(r"(?:" + "|".join(_I_OWE_CORES) + r")" + _TAIL)


def _followups_tail_ok(tail: str) -> bool:
    """What follows a follow-up question may only be a time phrase ("from the last 3 weeks") with filler words, or
    "please" / "now": "my follow-ups with Ana" and "follow-up email to Ana" are not the list (they stay Asks)."""
    from ..followup_window import only_filler, split_window

    words = re.sub(r"\bright\s+now\b", "now", (tail or "").strip(" \t,.;:?!"), flags=re.IGNORECASE)
    if not words:
        return True
    days, rest = split_window(words)
    return only_filler(rest) if days is not None else only_filler(words, polite_only=True)


_AGAIN_WORDS = frozenset({"and", "ok", "okay", "so", "but", "then", "well", "or", "what", "how", "about", "for", "from",
                          "since", "just", "only", "instead", "please", "sir", "jarvis"})    # never "thanks for today"


def followups_again(text: str, before: str, now: datetime | None = None) -> str:
    """``before`` (the follow-up question typed just before) asked again for the time ``text`` names, when a time is all
    it names ("what about the last 3 weeks?"); "" otherwise."""
    from ..followup_window import split_window

    days, rest = split_window(text, now)
    if not before or days is None or not _AGAIN_WORDS.issuperset(re.findall(r"[^\s,.;:?!]+", rest.casefold())):
        return ""
    return f"{split_window(before, now)[1].strip(' ,.;:?!')}, last {days} days"


_ASKED_OWED_RE = re.compile(
    r"\b(?:am\s+i\s+(?:still\s+)?waiting|i'?m\s+(?:still\s+)?waiting|owes\s+me"
    r"|(?:has|have)" + _NEVER + r"\s+(?:replied|responded|answered|got(?:ten)?\s+back))\b", re.IGNORECASE)
_ASKED_WAITING_RE = re.compile(
    r"\b(?:do\s+i\s+(?:still\s+)?owe|(?:haven't|havent|have\s+not)\s+i|waiting\s+on\s+me"
    r"|i\s+(?:still\s+)?(?:need|have|ought)\s+to)\b", re.IGNORECASE)


def followups_asked(text: str) -> str:
    """Which side of the follow-up list a typed question asks about: followups.OWED (a reply the owner waits for),
    followups.WAITING (one the owner owes), "" for the list as a whole."""
    from ..followups import OWED, WAITING

    words = " ".join(str(text or "").replace("\u2019", "'").split())
    if _ASKED_OWED_RE.search(words):
        return OWED
    return WAITING if _ASKED_WAITING_RE.search(words) else ""


def asks_what_i_owe(text: str) -> bool:
    """``text`` is a follow-up question about what the owner owes ("do I owe anyone an email?"), not the whole list."""
    match = _I_OWE_RE.fullmatch(" ".join(str(text or "").split()).replace("\u2019", "'"))
    return bool(match) and _followups_tail_ok(match.group("tail"))


def _plan_part(what: str) -> str:
    words = " ".join(what.casefold().split())
    if words.endswith("tomorrow"):
        return PART_TOMORROW
    for part in (PART_MORNING, PART_AFTERNOON, PART_EVENING):
        if words == f"my {part}":
            return part
    return PART_DAY


def route(text: str, flags: RouteFlags) -> Route:
    """The shortcut ``text`` asks for (NO_ROUTE: a normal Ask)."""
    text = " ".join(str(text or "").split())
    if not text:
        return NO_ROUTE
    followups_match = _FOLLOWUPS_RE.fullmatch(text.replace("\u2019", "'")) if flags.followups else None
    match = _CAPTURE_RE.fullmatch(text)
    if match:
        return Route(ROUTE_CAPTURE, match.group("words").strip())
    match = _CODE_COLON_RE.fullmatch(text)
    if match:
        return _code_route(match.group("task"))
    if flags.standing:
        found = _standing_route(text, flags.standing_names)
        if found is not NO_ROUTE:
            return found
    if flags.memory:
        found = _memory_route(text)
        if found is not NO_ROUTE:
            return found
    if flags.rules:
        from .. import owner_rules

        if owner_rules.parse(text) is not None:     # a rule, or a refusal to make one; anything else goes on to Ask
            return Route(ROUTE_RULE, text)
    if flags.plan:
        match = _PLAN_RE.fullmatch(text)
        if match:
            extra = (match.group("extra") or "").strip()
            return Route(ROUTE_PLAN, extra, _plan_part(match.group("what")))
    if flags.prep:
        match = _PREP_RE.fullmatch(text)
        if match:
            target = (match.group("target") or match.group("target2") or "").strip()
            return Route(ROUTE_PREP, target.rstrip(".!?").strip())
    if followups_match and _followups_tail_ok(followups_match.group("tail")):
        return Route(ROUTE_FOLLOWUPS)
    if flags.followups and followups_again(text, flags.followups_before):
        return Route(ROUTE_FOLLOWUPS)
    if flags.briefing and _BRIEFING_RE.fullmatch(text):
        return Route(ROUTE_BRIEFING)
    from ..desktop.settings_recipes import settings_request

    asked = settings_request(text)
    if asked is not None:                     # not gated on flags.desktop: settings work with [desktop] off
        return Route(ROUTE_SETTING, asked[0], asked[1])
    match = _CODE_VERB_RE.fullmatch(text)
    if match:
        return _code_route(match.group("task"))
    from ..desktop.settings_pick import PICK, sounds_like_setting

    if sounds_like_setting(text):             # "my screen is too bright": Claude picks a recipe id; only a card follows
        return Route(ROUTE_SETTING, PICK, "")
    if flags.desktop:
        from ..desktop.routes import desktop_request

        if desktop_request(text):
            return Route(ROUTE_DESKTOP, text)
    return NO_ROUTE


def _code_route(task: str) -> Route:
    """A coding request: the task as typed, and the project's name words when it names one ("in my planner app")."""
    task = task.strip().rstrip(".!").rstrip()
    named = _CODE_NAME_RE.search(task)
    return Route(ROUTE_CODE, task, " ".join(named.group("name").split()) if named else "")


def _standing_route(text: str, names: tuple[str, ...]) -> Route:
    match = _STANDING_RE.fullmatch(text)
    if match:
        return Route(ROUTE_STANDING, match.group("words").strip(), match.group("kind").casefold())
    match = _RUN_RE.fullmatch(text)
    if match:
        wanted = match.group("name").strip().rstrip(".!").casefold()
        for name in names:
            if " ".join(name.split()).casefold() == wanted:
                return Route(ROUTE_STANDING, name, STANDING_RUN)
    return NO_ROUTE


def _memory_route(text: str) -> Route:
    if _MEMORY_SHOW_RE.fullmatch(text):
        return Route(ROUTE_MEMORY_SHOW)
    match = _MEMORY_SAVE_RE.fullmatch(text)
    if match:
        note = match.group("note").strip()
        # A question is never a note ("remember that meeting we had?"); the "that" form always wins,
        # so a note never starts with "that " (and "remember that" alone is no note).
        if note.endswith("?") or note.casefold() == "that":
            return NO_ROUTE
        return Route(ROUTE_MEMORY_SAVE, note)
    match = _MEMORY_FORGET_RE.fullmatch(text)
    if match:
        return Route(ROUTE_MEMORY_FORGET, match.group("words").strip())
    return NO_ROUTE
