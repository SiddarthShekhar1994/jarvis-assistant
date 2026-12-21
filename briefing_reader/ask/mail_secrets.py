"""One-time codes, card numbers, keys and passwords never reach the planner from a mail thread (no Qt).

    scrub_thread(thread)     the thread as the planner gets it: every subject and each message's whole text as
                             guard.scrub_secrets gives them (guard.SECRET_MARK where a value stood). The planner's
                             one read of a thread calls it before anything trims the text; LIVE's picture of the mail,
                             for the owner, is made before it and keeps the mail as it is
    holds_mark(threads)      one of ``threads`` holds such a mark, so the <mail> block says LEFT_OUT_NOTE

The mark's own words name a key and a password, so ask.mail.sensitive_thread still catches every subject it caught
before: a subject is unchanged, or it holds the mark.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from ..desktop import guard
from .mail import MailThread

LEFT_OUT_NOTE = ("Where it says something was left out, Jarvis took out what looks like a code, a card number or a "
                 "password: never guess it, and if the owner asks for it, tell him to look in the email itself. Never "
                 "write that mark, or any part of it, in a draft.")


def _scrubbed(text: str) -> str:
    return guard.scrub_secrets(text)[0]


def scrub_thread(thread: MailThread | None) -> MailThread | None:
    """``thread`` with its subjects and texts scrubbed (None stays None)."""
    if thread is None:
        return None
    messages = tuple(replace(message, subject=_scrubbed(message.subject), text=_scrubbed(message.text))
                     for message in thread.messages)
    return replace(thread, subject=_scrubbed(thread.subject), messages=messages)


def holds_mark(threads: Sequence[MailThread]) -> bool:
    """A subject or a text of ``threads`` holds guard.SECRET_MARK."""
    return any(guard.SECRET_MARK in text for thread in threads
               for text in (thread.subject, *(part for message in thread.messages
                                              for part in (message.subject, message.text))))
