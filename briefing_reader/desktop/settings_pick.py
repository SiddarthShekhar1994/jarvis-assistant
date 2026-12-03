"""Loosely worded settings asks: Claude picks a recipe id from the library, and nothing else (plan "Jarvis changes
Windows settings", the planner hook-up; C:\\Jarvis-move\\work\\pc-settings\\PLAN-fuzzy-asks.md).

"my screen is too bright", "make it stop going to sleep", "I can't see file types": the strict routes
(settings_recipes.settings_request, settings_guided.guided_request) miss them. ``sounds_like_setting(text)`` is the
narrow gate (pure): a short ask with a settings word, a change or complaint word, and none of the words of the app's
other work (mail, calendar, reminders, code, music, search ...). ask.routes then sends ``PICK`` as the route's recipe id
and settings_ui runs ``SettingsPicker.pick(words)`` on its worker.

The pick is the owner's own Claude Code, locked down as Ask's planner is (no tools, no MCP, the deny-all settings, an
empty work folder of its own, nothing saved, a turn cap, the sign-in checked first), with ``--json-schema`` whose
"pick" is an ENUM of the library's ids (``PICK_IDS``) and "none". ``read_pick`` checks the answer again strictly: an
id outside the tables, a value that is not that id's own, or any other field is "none". Off-limits areas are never in
the enum. The answer is only ever a card: settings_ui shows the recipe's NEEDS YOUR OK card, a guided card or the
not-in-library card, and only the owner's click on it changes anything. Voice never approves.

Logs hold the outcome's kind and seconds only: never the owner's words, the pick or its value.

Public API
==========
``PICK``, ``NONE``, ``PICK_IDS``, ``sounds_like_setting(text)``, ``schema_text()``, ``read_pick(data)``,
``SettingsPicker(ask_config, data_dir, runner=, environ=, locate=, timeout_s=)`` (``pick(words) -> (id, value)``),
``PROMPT_FILE``, ``WORK_FOLDER``, ``TIMEOUT_S``.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ..ask import cli
from . import settings_guided as sg
from . import settings_recipes as sr

logger = logging.getLogger(__name__)

PICK = "pick"                     # the route's recipe id: "ask the picker" (never a recipe of its own)
NONE = "none"                     # the picker found nothing that fits
PROMPT_FILE = cli.ASSETS / "settings_pick_prompt.md"
WORK_FOLDER = "settings-pick"     # its own empty folder, never Ask's
TIMEOUT_S = 40.0
MAX_TURNS = 3                     # the answer, a schema retry and one spare
MAX_CHARS = 120

# The ids Claude may name: the recipes, the guided pages and the kinds with steps only - nothing else, ever.
PICK_IDS: tuple[str, ...] = tuple(sr.RECIPE_VALUES) + tuple(sg.GUIDED_RECIPES) + tuple(sg.LIBRARY)

_TOPIC = re.compile(
    r"\b(screen|display|monitor|brightness|bright|brighter|dim|dimmer|dark mode|dark theme|light mode|light theme|"
    r"sleep|sleeps|sleeping|asleep|awake|animations?|animated|file ?types?|file extensions?|file endings?|"
    r"hidden files?|startup apps?|start ?up programs?|apps? that starts?|starts? with windows|on boot|at boot|"
    r"temp files?|temporary files?|junk files?|disk space|space on|sound|audio|speakers?|headphones?|night light|"
    r"blue light|do not disturb|notifications?|default (?:apps?|browser|pdf|player)|mouse|pointer|cursor|wallpaper|"
    r"desktop background|resolution|text size|bluetooth|taskbar|printers?|screen ?saver|time zone|keyboard)\b", re.I)
_ASKING = re.compile(
    r"\b(make|turn|switch|set|change|stop|keep|let|enable|disable|show|hide|see|can'?t|cannot|won'?t|doesn'?t|"
    r"too|more|less|lower|raise|increase|decrease|reduce|fix|put|free|clear|clean|bump|brighter|darker|dimmer|"
    r"bigger|smaller|keeps|kept|annoying|hurts?|want|need|stays?)\b", re.I)
_OTHER_WORK = re.compile(
    r"\b(remind\w*|calendar|meetings?|events?|e-?mails?|mails?|inbox|messages?|texts?|send|reply|schedule|book|"
    r"todo|to-do|notes?|code|repo|pull request|search|google|look up|research|news|weather|spotify|play|songs?|"
    r"music|videos?|youtube|open|draft|agent|rule|radar|briefing|remember\w*|forget|delete|erase|remove|move|copy|"
    r"rename|zip|recycle|invoices?|name|tomorrow|tonight|later|every|daily|weekly|at \d|in \d+ (?:minutes?|hours?))\b",
    re.I)


def sounds_like_setting(text: Any) -> bool:
    """A short ask that reads like a Windows setting the strict routes missed (pure; see the module doc)."""
    if not isinstance(text, str):
        return False
    words = " ".join(text.split())
    if not 4 <= len(words) <= MAX_CHARS or ":" in words:
        return False
    return bool(_TOPIC.search(words) and _ASKING.search(words) and not _OTHER_WORK.search(words))


def schema_text() -> str:
    """The --json-schema: "pick" one of ``PICK_IDS`` or "none", "value" a short string, nothing else."""
    return cli.compact_json({
        "type": "object",
        "properties": {"pick": {"type": "string", "enum": [*PICK_IDS, NONE]},
                       "value": {"type": "string", "maxLength": 16}},
        "required": ["pick", "value"],
        "additionalProperties": False,
    })


def read_pick(data: Any) -> tuple[str, str]:
    """The picker's answer checked again: (recipe id, value), (guided id, value), (settings_guided.NOT_IN_LIBRARY,
    kind) or (``NONE``, "") for anything else."""
    if not isinstance(data, Mapping) or set(data) != {"pick", "value"}:
        return NONE, ""
    pick, value = data.get("pick"), data.get("value")
    if not isinstance(pick, str) or not isinstance(value, str):
        return NONE, ""
    if pick in sr.RECIPE_VALUES:
        return (pick, value) if value in sr.RECIPE_VALUES[pick] else (NONE, "")
    if pick in sg.GUIDED_RECIPES:
        return (pick, value) if value in sg.GUIDED_RECIPES[pick] else (NONE, "")
    if pick in sg.LIBRARY:
        return sg.NOT_IN_LIBRARY, pick
    return NONE, ""


def _prompt(words: str) -> str:
    clean = " ".join(words.split())[:MAX_CHARS].replace("<", "(").replace(">", ")")
    return f"<request>{clean}</request>"


class SettingsPicker:
    """``pick(words)`` on a worker thread: the owner's Claude Code picks from the library (see the module doc).
    ``ask_config``: the app's [ask] (its model); ``data_dir``: where its empty work folder goes."""

    def __init__(self, ask_config: Any, data_dir: str | Path, *, runner: cli.Runner | None = None,
                 environ: Mapping[str, str] | None = None,
                 locate: Callable[[Mapping[str, str]], cli.ClaudeExe | None] = cli.locate_claude,
                 timeout_s: float = TIMEOUT_S) -> None:
        from ..ask.planner import ClaudeEngine

        self.claude = ClaudeEngine(ask_config, Path(data_dir), runner=runner, environ=environ, locate=locate)
        self.claude.work_folder = Path(data_dir) / WORK_FOLDER
        self._ask = ask_config
        self._environ = environ
        self._timeout_s = float(timeout_s)

    def __repr__(self) -> str:
        return "SettingsPicker()"

    def pick(self, words: str, cancel: threading.Event | None = None) -> tuple[str, str]:
        """(id, value) as ``read_pick`` gives it; (``NONE``, "") when the run could not be made or failed."""
        from ..ask import stream

        ready, refused = self.claude.preflight()
        if refused is not None:
            logger.info("Settings: the picker did not run (%s)", refused.kind)
            return NONE, ""
        assert ready.exe is not None
        argv = cli.build_argv(ready.exe.path, model=str(getattr(self._ask, "model", "sonnet") or "sonnet"),
                              max_turns=MAX_TURNS, schema=schema_text(), hardened=ready.hardened,
                              prompt_file=PROMPT_FILE, settings_file=cli.SETTINGS_FILE, streaming=False)
        env = {**cli.clean_env(self._environ), **cli.PRIVATE_RUN_ENV}

        def read(event: Mapping[str, Any], init: Any) -> Any:
            found = stream.result_failure(event, init)
            if found is not None:
                return found
            data = event.get("structured_output")
            return data if isinstance(data, dict) else stream.failure(stream.GARBLED, "no_structured_output")

        result = stream.run_cli(self.claude.runner, argv, _prompt(words), env=env, cwd=self.claude.work_folder,
                                timeout_s=self._timeout_s, read=read, cancel=cancel)
        if result.failure is not None:
            if result.failure.kind != stream.CANCELLED:
                self.claude.forget()
            logger.info("Settings: the picker %s in %.1f s", result.failure.kind, result.stats.duration_ms / 1000)
            return NONE, ""
        picked = read_pick(result.answer)
        kind = ("none" if picked[0] == NONE else "steps" if picked[0] == sg.NOT_IN_LIBRARY
                else "guided" if picked[0] in sg.GUIDED_RECIPES else "recipe")
        logger.info("Settings: the picker chose a %s in %.1f s (%d turn(s))", kind, result.stats.duration_ms / 1000,
                    result.stats.turns)
        return picked


__all__ = ["MAX_CHARS", "NONE", "PICK", "PICK_IDS", "PROMPT_FILE", "SettingsPicker", "TIMEOUT_S", "WORK_FOLDER",
           "read_pick", "schema_text", "sounds_like_setting"]
