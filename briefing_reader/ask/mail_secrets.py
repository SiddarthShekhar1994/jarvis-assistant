"""One-time codes, card numbers, keys and passwords never reach the planner from a mail thread (no Qt).

    scrub_thread(thread)     the thread as the planner gets it: every subject and each message's whole text as
                             guard.scrub_secrets gives them (guard.SECRET_MARK where a value stood). The planner's
                             one read of a thread calls it before anything trims the text; LIVE's picture of the mail,
                             for the owner, is made before it and keeps the mail as it is
    holds_mark(threads)      one of ``threads`` holds such a mark, so the <mail> block says LEFT_OUT_NOTE

For the send of a Reply whose subject holds that mark (executor), with the thread as Gmail gives it just then:

    same_subject(card, real) the card's subject is the thread's own as the planner was given it
    thread_mailboxes(data)   the mailboxes of the thread's From, Reply-To, To and Cc addresses

The mark's own words name a key and a password, so ask.mail.sensitive_thread still catches every subject it caught
before: a subject is unchanged, or it holds the mark.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from email.utils import getaddresses
from typing import Any

from ..actions import email_address
from ..desktop import guard
from ..recipients import mailbox_key
from .mail import MailThread

_ADDRESS_HEADERS = frozenset({"from", "reply-to", "to", "cc"})
_LEFT_ASIDE = frozenset({"DRAFT", "SPAM", "TRASH"})   # messages ask.mail.thread_from_api does not read either
_CUT_STEM = 90     # a card's subject cut by a cap ("...") is the thread's if this much of it is: caps are 100 and more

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


def _subject_words(subject: str) -> str:
    """A subject as two are compared: as data() writes it for the planner, any case, without its "Re:"s."""
    from .context import data   # here: context imports this module
    words = data(subject).casefold()
    while words.startswith("re:"):
        words = words[3:].lstrip()
    return words


def same_subject(card: str, real: str) -> bool:
    """A Reply card's subject ``card`` is the thread's own ``real`` as the planner was given it: scrubbed, "Re:" and
    spacing aside, whole or cut by a length cap. So the owner was shown what is left out, and no model's own words
    carry another thread's secret out."""
    shown, wanted = _subject_words(guard.scrub_secrets(real)[0]), _subject_words(card)
    if wanted == shown:
        return True
    stem = wanted.removesuffix("...").rstrip()
    if not (wanted.endswith("...") and len(stem) >= _CUT_STEM and shown.startswith(stem)):
        return False
    mark = _subject_words(guard.SECRET_MARK)
    return mark not in shown[len(stem) - len(mark) + 1:]   # nothing left out, whole or in part, past what is shown


def thread_mailboxes(data: Any) -> frozenset[str]:
    """recipients.mailbox_key of every From, Reply-To, To and Cc address of the Gmail thread ``data``
    (users.threads.get), drafts, spam and trash aside."""
    found: set[str] = set()
    for message in (data.get("messages") or ()) if isinstance(data, dict) else ():
        if not isinstance(message, dict) or _LEFT_ASIDE.intersection(message.get("labelIds") or ()):
            continue
        for header in (message.get("payload") or {}).get("headers") or ():
            if str(header.get("name", "")).casefold() in _ADDRESS_HEADERS:
                found.update(mailbox_key(email_address(address))
                             for _name, address in getaddresses([str(header.get("value") or "")]))
    return frozenset(found - {""})
