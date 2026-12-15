"""The answer ``policy.decide`` gives, and the fixed words it is made of (PLAN-full-access sections 3 and 8).

There are exactly two verdicts: REFUSE (no card, no way) and CARD (the owner is asked, and only a click runs it). There is no
third one: nothing a PC job does runs without a card, so the word "allow" exists nowhere in this package's verdicts.

``Decision.kind`` is a fixed word and the only thing a log may hold about a decision. ``what`` is Jarvis's own plain line
(built from the parse, never from Claude's words), ``detail`` the exact command, ``tell`` the fixed sentence Claude gets back.
The repr shows no contents.
"""

from __future__ import annotations

from dataclasses import dataclass, field

CARD, REFUSE = "card", "refuse"
VERDICTS = (CARD, REFUSE)

K_CARD = "card"
K_LIMIT1, K_LIMIT2, K_LIMIT3 = "refused_limit1", "refused_limit2", "refused_limit3"
K_UNREADABLE, K_OFF_LIMITS, K_RUNS_LATER = "refused_unreadable", "off_limits", "runs_later"
K_SELF, K_ADMIN, K_INPUT, K_TOOL = "jarvis_self", "needs_admin", "refused_input", "refused_tool"
KINDS = (K_CARD, K_LIMIT1, K_LIMIT2, K_LIMIT3, K_UNREADABLE, K_OFF_LIMITS, K_RUNS_LATER, K_SELF, K_ADMIN, K_INPUT, K_TOOL)
LIMIT_KINDS = {1: K_LIMIT1, 2: K_LIMIT2, 3: K_LIMIT3}

RISK_PLAIN, RISK_UNCHECKED, RISK_INSTALL = "plain", "unchecked", "install"
RISKS = (RISK_PLAIN, RISK_UNCHECKED, RISK_INSTALL)

# The undo shapes of section 5 (the row names). "" for a command that has none: its card says "Can't be undone".
U_REGISTRY_SET, U_REGISTRY_REMOVE, U_FILE_WRITE, U_NEW_ITEM = "set_registry_value", "remove_registry_value", "write_file", "new_item"
U_MOVE, U_SERVICE, U_POWERCFG, U_RECYCLE = "move_item", "service", "powercfg", "recycle"
U_COPY = "copy_item"        # undo = the copy goes to the Recycle Bin, the source is not touched
UNDO_SHAPES = ("", U_REGISTRY_SET, U_REGISTRY_REMOVE, U_FILE_WRITE, U_NEW_ITEM, U_MOVE, U_COPY, U_SERVICE, U_POWERCFG, U_RECYCLE)

# What Claude is told, per kind (fixed sentences: no part of the command is in them).
TELL = {
    K_CARD: "Jarvis is asking the owner. Wait for the answer.",
    K_LIMIT1: "That is outside what Jarvis may ever do (passwords, typing for the owner, anything to do with money). Don't try "
              "another way.",
    K_LIMIT2: "That is outside what Jarvis may ever do (turning off the antivirus, the firewall or UAC). Don't try another way.",
    K_LIMIT3: "That is outside what Jarvis may ever do (a permanent delete or overwrite: files go to the Recycle Bin through "
              "Jarvis). Don't try another way.",
    K_UNREADABLE: "Jarvis couldn't read that command. Write it plainly: one step, constant names and values, full paths.",
    K_OFF_LIMITS: "That part of Windows is closed to Jarvis (network, accounts, privacy permissions, updates, remote access). "
                  "Don't try another way.",
    K_RUNS_LATER: "Jarvis doesn't run commands that make something start later or on its own. Don't try another way.",
    K_SELF: "That would touch Jarvis or Claude Code itself, which a PC job never does.",
    K_ADMIN: "That needs administrator rights, which a PC job doesn't have.",
    K_INPUT: "Jarvis didn't understand that request. Send one PowerShell command with an optional description.",
    K_TOOL: "Only the PowerShell tool is available in a PC job.",
}
# The grey line the owner sees for a refused step (Jarvis's words).
LINE = {
    K_CARD: "",
    K_LIMIT1: "Refused: passwords or money (a hard limit)",
    K_LIMIT2: "Refused: antivirus, firewall or UAC (a hard limit)",
    K_LIMIT3: "Refused: a permanent delete or overwrite (a hard limit)",
    K_UNREADABLE: "Refused: Jarvis couldn't read that command",
    K_OFF_LIMITS: "Refused: that part of Windows is closed to Jarvis",
    K_RUNS_LATER: "Refused: it would make something run later",
    K_SELF: "Refused: it would touch Jarvis or Claude Code",
    K_ADMIN: "Refused: it needs administrator rights",
    K_INPUT: "Refused: that request was not understood",
    K_TOOL: "Refused: that tool is not available",
}


@dataclass(frozen=True)
class Decision:
    verdict: str
    kind: str
    risk: str = RISK_PLAIN
    what: str = field(default="", repr=False)
    detail: str = field(default="", repr=False)
    undo_shape: str = ""
    targets: tuple[str, ...] = field(default=(), repr=False)
    tell: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        if self.verdict not in VERDICTS or self.kind not in KINDS or self.risk not in RISKS or self.undo_shape not in UNDO_SHAPES:
            raise ValueError("not a decision")
        if (self.verdict == CARD) != (self.kind == K_CARD):
            raise ValueError("a card has kind 'card' and nothing else does")

    @property
    def is_card(self) -> bool:
        return self.verdict == CARD


# A command that WAS read but that Jarvis simply does not allow (kind refused_unreadable all the same): the words must not say
# "couldn't read it", which would send Claude off to rewrite a command that can never be accepted.
LINE_NOT_ALLOWED = "Refused: Jarvis doesn't allow that command"
TELL_NOT_ALLOWED = ("Jarvis doesn't allow that command in a PC job (it was read, it is just not on the list of things a PC job "
                    "does). Don't try another way.")


class Refused(Exception):
    """A rule refused the command. ``kind`` is one of KINDS (not K_CARD). ``not_allowed`` is True for a command that was read
    but is not allowed (only for K_UNREADABLE: it changes the words, not the kind)."""

    not_allowed = False

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


class NotAllowed(Refused):
    """The command was read, and Jarvis does not allow it."""

    not_allowed = True

    def __init__(self) -> None:
        super().__init__(K_UNREADABLE)


def refusal(kind: str, detail: str = "", *, not_allowed: bool = False) -> Decision:
    if not_allowed and kind == K_UNREADABLE:
        return Decision(verdict=REFUSE, kind=kind, what=LINE_NOT_ALLOWED, detail=detail, tell=TELL_NOT_ALLOWED)
    return Decision(verdict=REFUSE, kind=kind, what=LINE[kind], detail=detail, tell=TELL[kind])


def limit_refusal(limit: int, detail: str = "") -> Decision:
    return refusal(LIMIT_KINDS[limit], detail)
