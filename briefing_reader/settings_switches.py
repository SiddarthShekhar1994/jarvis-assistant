"""The On / Off switches of Settings > On and off (no Qt; the screen is settings_view.SettingsStage).

``SWITCHES``
    One ``Switch`` per line: its label, its config.toml table and key, the environment variable that can force it
    (``JARVIS_MEETINGS_ENABLED`` ...: shown as ".env decides", never written) and whether the running app picks a change
    up at once (``live``: the [autonomy] lines, through ``AutonomyConfig.set_live``, and "Approve by voice", through
    ``WakeConfig.set_live``) or on its next open.

``state(config, switch, environ=None)``
    ``SwitchState``: ``on`` (what the switch shows: the environment's value when it forces one, else config.toml's value,
    else the code default), ``forced`` (the environment decides: the switch is greyed), ``writable`` (a config.toml to
    write), ``pending`` (config.toml and the running app differ: used on the next open).

``flip(config, switch, value)``
    Writes ``value`` to config.toml (config_edit.set_bool) and, for a live line, to the running config. False when
    nothing was written (then nothing changed anywhere).

``words(on)``, ``accessible_name(label, on)``
    "On" / "Off", and "Meetings, on".

Nothing here reads the .env file: the environment variable is read from ``os.environ`` (which holds what .env gave), as
config.load_config does. Logs hold names only.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import config as cfg
from . import config_edit

NEXT_OPEN = "Applies on next open"
ENV_DECIDES = ".env decides"
SAVE_FAILED = "That could not be saved; nothing changed."


@dataclass(frozen=True)
class Switch:
    label: str
    table: str
    key: str
    env: str = ""              # the environment variable that forces it ("" = none)
    live: bool = False         # the running app follows a change at once

    @property
    def name(self) -> str:
        return f"{self.table}.{self.key}"


@dataclass(frozen=True)
class SwitchState:
    on: bool
    forced: bool = False
    writable: bool = True
    pending: bool = False


def _own(label: str, key: str) -> Switch:
    return Switch(label, "autonomy", key, live=True)


SWITCHES: tuple[Switch, ...] = (
    Switch("Meetings", "meetings", "enabled", cfg.MEETINGS_ENABLED_ENV),
    Switch("Live meeting helper", "meetings", "live"),
    Switch("Desktop", "desktop", "enabled", cfg.DESKTOP_ENABLED_ENV),
    Switch("Agent", "agent", "enabled", cfg.AGENT_ENABLED_ENV),
    Switch("Standing agents", "standing", "enabled", cfg.STANDING_ENABLED_ENV),
    Switch("Talk", "talk", "enabled", cfg.TALK_ENABLED_ENV),
    Switch("Approve by voice", "wake", "approve_by_voice", live=True),     # (part D1: the voice path reads it each time)
    Switch("Weekly review", "review", "enabled", live=True),                # (weekly review part 4: the Sunday frame)
    Switch("Weekly review said out loud", "review", "speak", live=True),
    _own("Everything on its own", "enabled"),
    _own("To-dos on their own", "todos"),
    _own("Calendar on its own", "calendar"),
    _own("Invitation answers on their own", "rsvp"),
    _own("PC settings on their own", "settings"),
    _own("Meeting to-dos and holds", "meetings"),
    _own("Capture on its own", "capture"),
    _own("Documents on their own", "docs"),
    _own("Earned trust", "trust"),
    _own("Follow-up drafts", "followups"),
    _own("Remembered sites", "web_sites"),
    _own("Your own rules", "rules"),                       # (part E1: owner_rules.py)
    _own("Needs-you digest", "digest"),
    _own("Meeting prep ahead", "prep"),
    _own("Morning inbox run", "inbox"),
    _own("Morning filing", "inbox_file"),
    _own("Morning reply drafts", "inbox_drafts"),
    _own("Answers by default", "defaults"),
)
_DEFAULTS: dict[str, type] = {"meetings": cfg.MeetingsConfig, "desktop": cfg.DesktopConfig, "agent": cfg.AgentConfig,
                              "standing": cfg.StandingConfig, "talk": cfg.TalkConfig, "autonomy": cfg.AutonomyConfig,
                              "wake": cfg.WakeConfig, "review": cfg.ReviewConfig}


def by_label(label: str) -> Switch | None:
    return next((item for item in SWITCHES if item.label == label), None)


def words(on: bool) -> str:
    return "On" if on else "Off"


def accessible_name(label: str, on: bool) -> str:
    return f"{label}, {'on' if on else 'off'}"


def config_path(config: Any) -> Path | None:
    """The config.toml the loaded ``config`` came from (None for a config that does not say)."""
    path = getattr(config, "config_path", None)
    if path is None:
        root = getattr(config, "project_root", None)
        path = Path(root) / cfg.CONFIG_FILE_NAME if root is not None else None
    return Path(path) if path else None


def in_use(config: Any, switch: Switch) -> bool | None:
    """The value the running app has (None for a config without that table)."""
    value = getattr(getattr(config, switch.table, None), switch.key, None)
    return value if isinstance(value, bool) else None


def state(config: Any, switch: Switch, environ: Mapping[str, str] | None = None) -> SwitchState:
    """See the module docstring."""
    running = in_use(config, switch)
    forced = cfg.env_enabled(switch.env, environ) if switch.env else None
    if forced is not None:
        return SwitchState(on=forced, forced=True, writable=False)
    path = config_path(config)
    stored = config_edit.read_bool(path, switch.table, switch.key) if path is not None else None
    on = stored if stored is not None else getattr(_DEFAULTS[switch.table](), switch.key)
    writable = path is not None and path.is_file()
    return SwitchState(on=on, writable=writable, pending=running is not None and running != on)


def flip(config: Any, switch: Switch, value: bool) -> bool:
    """See the module docstring."""
    path = config_path(config)
    if path is None:
        return False
    if switch.env and cfg.env_enabled(switch.env) is not None:
        return False                                  # .env decides: never written
    if not config_edit.set_bool(path, switch.table, switch.key, bool(value)):
        return False
    if switch.live:
        table = getattr(config, switch.table, None)
        setter = getattr(table, "set_live", None)
        if setter is not None:
            setter(switch.key, bool(value))
    return True
