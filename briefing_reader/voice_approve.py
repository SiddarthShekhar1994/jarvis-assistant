"""A voiceprint-matched "yes" approves a card that touches only the owner's own things (the "less friction" work, part D1;
no Qt, standard library + Jarvis's own modules; owner decision 2026-12-03).

Until now voice never approved anything. This is the one exception, and it is narrow:

* the owner says "yes" (the words settings_ui already treats as yes) while exactly ONE thing waits for a click;
* the voiceprint says the voice is the owner's (``voiceprint.MATCH``, its own threshold). No match, a clip too short to
  tell, no voice recorded, "Only my voice" switched off, a model that will not run: none of them approves, and Jarvis says
  the card still waits for a click;
* the card only touches the owner's own things and can be undone (``card_ok``): a Calendar event or a to-do's block, a Move
  of an event (the app still checks that no guest is on it), an RSVP answer; a PC setting from the library (never Startup
  apps or Clear Temp); a change in a document or sheet. The approval goes through the very path of a click, so the result
  shows the same Undo;
* ``[wake] approve_by_voice`` is on (Settings > On and off; read at each decision).

Never by voice, whatever the voice: a Reply, an Email, "Send these N", a Cancel, an Unsubscribe, a share, a guest
invitation, a form, the coder's cards and its pull request, the agent's firewall card, a delete, Startup apps, Clear Temp,
the recording consent, the earned-trust question. Jarvis says ``NEEDS_CLICK``. With more than one thing waiting Jarvis
cannot tell which one the "yes" is for and says so (``SEVERAL``); nothing is approved.

The ui.py glue (``AppController._spoken_yes``) asks the questions here; talk_ui hands it the voiceprint's verdict on the
clip of that very "yes" (memory only, never written). Logs hold the card's kind, matched yes / no and a score bucket:
never the words, a title or an address.
"""

from __future__ import annotations

from typing import Any

from . import actions, voiceprint

NEEDS_CLICK = "That one needs your click."
STILL_WAITS = "That card still waits for your click."
SEVERAL = "More than one card waits. Click the one you mean."

# Score buckets for the log (the score itself is rounded to 2 places by voiceprint.check; no exact number is kept).
BUCKET_NONE, BUCKET_LOW, BUCKET_MATCH, BUCKET_HIGH = "none", "low", "match", "high"
_HIGH = 0.70

# What a waiting thing is, for the decision.
KIND_CARD = "card"            # an approval card (actions.ProposedAction)
KIND_SETTING = "setting"      # the PC settings card
KIND_DOCS = "docs"            # changes waiting in a document or sheet
KIND_TRUST = "trust"          # the earned-trust question
KIND_OTHER = "other"          # anything else that waits for a click


def is_yes(text: str) -> bool:
    """The words only say yes (settings_ui's yes words: "yes", "do it", "go ahead" ...)."""
    from . import settings_ui

    return bool(settings_ui._YES.fullmatch(" ".join(str(text or "").split())))  # noqa: SLF001 - the one list of yes words


def enabled(config: Any) -> bool:
    """``[wake] approve_by_voice`` (on when the config has no such table: a stub config is the defaults)."""
    return bool(getattr(getattr(config, "wake", None), "approve_by_voice", True))


def matched(verdict: Any) -> bool:
    """The voiceprint says it is the owner. Anything else (a mismatch, unchecked for any reason, no verdict) is not."""
    return getattr(verdict, "kind", "") == voiceprint.MATCH


def bucket(verdict: Any) -> str:
    score = getattr(verdict, "score", None)
    if score is None:
        return BUCKET_NONE
    if score >= _HIGH:
        return BUCKET_HIGH
    return BUCKET_MATCH if score >= voiceprint.THRESHOLD else BUCKET_LOW


def card_ok(action: Any) -> bool:
    """The card touches only the owner's own things and can be undone: a Calendar event, a to-do's block, an RSVP answer
    or a Move (``UNDO_KINDS``), that Jarvis carries out with no message, no hold and nothing flagged on its line. A Reply,
    Email, Cancel, Unsubscribe, Share, Slack, Open, a plain to-do (nothing to carry out), a web card and a card with an
    error or a warning are never here."""
    if getattr(action, "web", False) or getattr(action, "error", "") or getattr(action, "warnings", ()):
        return False
    if not action.decidable or not action.actionable or action.held or action.sends_mail:
        return False
    if action.kind not in actions.UNDO_KINDS:
        return False
    return action.kind != actions.TODO or action.block_event() is not None
